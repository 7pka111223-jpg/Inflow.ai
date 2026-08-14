"""Bundled SWMM binary detection.

EPA SWMM is distributed as a C library via the `swmm-toolkit` Python package.
We bundle pre-built binaries inside the plugin so that engineers get a
one-click install with no manual `pip install` step.

This module locates the right binary for the user's platform and verifies it
is loadable. It has zero QGIS imports so it can be unit-tested without a
QGIS instance.

Typical use:

    >>> from suds_plugin.core.utils.swmm_binary import resolve_swmm_binary
    >>> info = resolve_swmm_binary()
    >>> info.path
    PosixPath('/usr/share/qgis/python/plugins/suds_plugin/data/swmm_bin/linux/libswmm5.so')
    >>> info.version
    '5.2.4'

Or, in SWMM code:

    >>> from swmm.toolkit import swmm5
    >>> swmm5.swmm_init(info.path.as_posix())
"""

from __future__ import annotations

import platform
import sys
from dataclasses import dataclass
from enum import Enum
from pathlib import Path

from suds_plugin.core.utils.errors import SwmmBinaryError


class Platform(str, Enum):
    """Supported runtime platforms.

    Each member maps to a subdirectory under
    `src/suds_plugin/data/swmm_bin/<value>/`.
    """

    WINDOWS = "windows"
    MACOS_X86 = "macos"  # Intel + Apple Silicon (universal2 when possible)
    LINUX = "linux"

    @classmethod
    def current(cls) -> Platform:
        """Detect the current runtime platform.

        Returns the platform we ship binaries for. Raises SwmmBinaryError if
        the host platform is not supported (e.g., BSD, Solaris).
        """
        system = platform.system().lower()
        machine = platform.machine().lower()

        if system == "windows":
            return cls.WINDOWS
        if system == "darwin":
            # Apple Silicon and Intel share the macOS bundle (universal2
            # wheels are the norm for swmm-toolkit). We don't differentiate.
            _ = machine  # accepted: arm64, x86_64
            return cls.MACOS_X86
        if system == "linux":
            return cls.LINUX

        msg = f"Unsupported platform: {system} ({machine}). "
        msg += "Supported: Windows, macOS, Linux."
        raise SwmmBinaryError(msg)


@dataclass(frozen=True)
class BinaryInfo:
    """Resolved SWMM binary information.

    Attributes:
        path: Absolute path to the loadable binary file.
        platform: Platform enum value this binary was built for.
        version: SWMM engine version string (e.g., "5.2.4").
        swmm_toolkit_version: Version of the swmm-toolkit wheel expected.
    """

    path: Path
    platform: Platform
    version: str
    swmm_toolkit_version: str


# Per-platform expected filenames. These match the `swmm-toolkit` wheel
# distribution conventions so the bundled file can be loaded by the
# library directly (without renaming or symlink tricks).
_PLATFORM_BINARY_NAMES: dict[Platform, str] = {
    Platform.WINDOWS: "swmm5.dll",
    Platform.MACOS_X86: "libswmm5.dylib",
    Platform.LINUX: "libswmm5.so",
}

# Locked engine + toolkit versions per the locked plan (§4).
_TARGET_SWMM_VERSION = "5.2.4"
_TARGET_SWMM_TOOLKIT_VERSION = "0.13.0"


def _plugin_data_dir() -> Path:
    """Return the absolute path to the plugin's bundled `data/` directory.

    Resolves relative to this module so it works whether the plugin is
    installed in the user's QGIS profile, in a development symlink, or in
    a frozen distribution.
    """
    return Path(__file__).resolve().parents[2] / "data"


def _binary_path_for(platform_: Platform) -> Path:
    """Return the expected bundled binary path for the given platform."""
    binary_name = _PLATFORM_BINARY_NAMES[platform_]
    return _plugin_data_dir() / "swmm_bin" / platform_.value / binary_name


def find_bundled_binary(platform_: Platform | None = None) -> Path | None:
    """Locate the bundled SWMM binary, returning None if absent.

    Args:
        platform_: Platform to look up. Defaults to the current runtime
            platform.

    Returns:
        Absolute path to the binary if it exists, otherwise None.
        Callers should treat None as "fall back to system SWMM".
    """
    plat = platform_ or Platform.current()
    candidate = _binary_path_for(plat)
    return candidate if candidate.is_file() else None


def verify_binary_loadable(path: Path) -> None:
    """Confirm that the bundled binary can be loaded by the OS loader.

    Tries a minimal `ctypes.CDLL` load. Catches platform-specific loader
    errors and re-raises as SwmmBinaryError with an actionable message.

    Args:
        path: Path to the binary file.

    Raises:
        SwmmBinaryError: If the binary cannot be loaded.
    """
    if not path.is_file():
        msg = f"SWMM binary not found at {path}"
        raise SwmmBinaryError(msg)

    try:
        import ctypes
    except ImportError as exc:  # pragma: no cover -- ctypes is in stdlib
        msg = "ctypes unavailable; cannot verify SWMM binary"
        raise SwmmBinaryError(msg) from exc

    try:
        ctypes.CDLL(str(path))
    except OSError as exc:
        msg = (
            f"Found SWMM binary at {path} but the OS loader cannot load it. "
            f"This usually means a platform/arch mismatch "
            f"(e.g., Linux x86_64 binary on an ARM machine, or "
            f"missing system C libraries like libgfortran). "
            f"Underlying error: {exc}"
        )
        raise SwmmBinaryError(msg) from exc


def resolve_swmm_binary(*, strict: bool = True) -> BinaryInfo:
    """Resolve, verify, and return the bundled SWMM binary.

    This is the canonical entry point for the rest of the plugin. By
    default it raises on any failure; pass `strict=False` to return None
    instead and let the caller fall back to a system SWMM installation.

    Args:
        strict: If True (default), raise SwmmBinaryError when no bundled
            binary is available. If False, return None.

    Returns:
        BinaryInfo describing the resolved binary, or None if strict=False
        and no binary is available.

    Raises:
        SwmmBinaryError: If strict=True and no bundled binary is found,
            or if the binary fails the loadability check.
    """
    plat = Platform.current()
    binary_path = find_bundled_binary(plat)

    if binary_path is None:
        if not strict:
            return None  # type: ignore[return-value]
        msg = (
            f"No bundled SWMM binary for {plat.value}. "
            f"Expected file at {_binary_path_for(plat)}. "
            f"Either install the plugin from an official release, "
            f"or install swmm-toolkit manually via pip and set "
            f"strict=False in this call."
        )
        raise SwmmBinaryError(msg)

    verify_binary_loadable(binary_path)

    return BinaryInfo(
        path=binary_path,
        platform=plat,
        version=_TARGET_SWMM_VERSION,
        swmm_toolkit_version=_TARGET_SWMM_TOOLKIT_VERSION,
    )


__all__ = [
    "BinaryInfo",
    "Platform",
    "find_bundled_binary",
    "resolve_swmm_binary",
    "verify_binary_loadable",
]


# Allow `python -m suds_plugin.core.utils.swmm_binary` for quick CLI checks
if __name__ == "__main__":  # pragma: no cover
    try:
        info = resolve_swmm_binary()
        print(f"OK: SWMM {info.version} binary at {info.path}")
    except SwmmBinaryError as exc:
        print(f"FAIL: {exc}", file=sys.stderr)
        sys.exit(1)
