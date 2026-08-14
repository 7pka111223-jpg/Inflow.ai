"""Unit tests for `suds_plugin.core.utils.swmm_binary`.

Confirms platform detection, binary lookup paths, and the
strict-vs-non-strict resolution behavior. We do NOT touch the real
SWMM binary in unit tests — that's done in integration tests when a
real binary is bundled. Here we mock the filesystem as needed.
"""

from __future__ import annotations

import platform
import sys
from pathlib import Path
from unittest import mock

import pytest

from suds_plugin.core.utils import swmm_binary as SB
from suds_plugin.core.utils.errors import SwmmBinaryError


# ------------------------------------------------- #
# Platform detection
# ------------------------------------------------- #


def test_platform_current_matches_actual_system() -> None:
    """`Platform.current()` returns the enum member for the actual OS."""
    system = platform.system().lower()
    expected: SB.Platform
    if system == "windows":
        expected = SB.Platform.WINDOWS
    elif system == "darwin":
        expected = SB.Platform.MACOS_X86
    elif system == "linux":
        expected = SB.Platform.LINUX
    else:
        pytest.skip(f"Test not supported on {system}")
    assert SB.Platform.current() == expected


def test_platform_enum_values_are_strings() -> None:
    """The string values are stable — they ship in path names."""
    assert SB.Platform.WINDOWS.value == "windows"
    assert SB.Platform.MACOS_X86.value == "macos"
    assert SB.Platform.LINUX.value == "linux"


def test_platform_current_raises_on_unsupported() -> None:
    """If `platform.system()` returns something weird, we raise."""
    with mock.patch.object(SB.platform, "system", return_value="Plan9"):
        with pytest.raises(SwmmBinaryError, match="Unsupported platform"):
            SB.Platform.current()


# ------------------------------------------------- #
# Path lookup
# ------------------------------------------------- #


@pytest.mark.parametrize(
    "plat,binary_name",
    [
        (SB.Platform.WINDOWS, "swmm5.dll"),
        (SB.Platform.MACOS_X86, "libswmm5.dylib"),
        (SB.Platform.LINUX, "libswmm5.so"),
    ],
)
def test_binary_path_naming_convention(
    plugin_root: Path,
    plat: SB.Platform,
    binary_name: str,
) -> None:
    """Bundled binaries follow the platform-specific filename convention."""
    expected = plugin_root / "data" / "swmm_bin" / plat.value / binary_name
    assert SB._binary_path_for(plat) == expected


def test_find_bundled_binary_returns_none_when_missing(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """If the file doesn't exist, `find_bundled_binary()` returns None."""
    # Redirect the plugin data dir to a tmp_path with nothing in it.
    monkeypatch.setattr(SB, "_plugin_data_dir", lambda: tmp_path / "absent")
    monkeypatch.setattr(SB, "Platform", SB.Platform)  # keep enum

    result = SB.find_bundled_binary(SB.Platform.LINUX)
    assert result is None


def test_find_bundled_binary_returns_path_when_present(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """When the binary exists, `find_bundled_binary()` returns its Path."""
    binary_dir = tmp_path / "swmm_bin" / "linux"
    binary_dir.mkdir(parents=True)
    binary_path = binary_dir / "libswmm5.so"
    binary_path.write_bytes(b"placeholder")  # real loadability isn't checked here

    monkeypatch.setattr(SB, "_plugin_data_dir", lambda: tmp_path)

    result = SB.find_bundled_binary(SB.Platform.LINUX)
    assert result is not None
    assert result.name == "libswmm5.so"
    assert result.parent == binary_dir


# ------------------------------------------------- #
# Strict vs non-strict resolution
# ------------------------------------------------- #


def test_resolve_swmm_binary_non_strict_when_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`strict=False` returns None instead of raising when no binary found."""
    monkeypatch.setattr(SB, "_plugin_data_dir", lambda: tmp_path)
    monkeypatch.setattr(SB.Platform, "current", staticmethod(lambda: SB.Platform.LINUX))

    info = SB.resolve_swmm_binary(strict=False)
    assert info is None


def test_resolve_swmm_binary_strict_raises_when_absent(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`strict=True` raises SwmmBinaryError with an actionable message."""
    monkeypatch.setattr(SB, "_plugin_data_dir", lambda: tmp_path)
    monkeypatch.setattr(SB.Platform, "current", staticmethod(lambda: SB.Platform.LINUX))

    with pytest.raises(SwmmBinaryError, match="No bundled SWMM binary"):
        SB.resolve_swmm_binary(strict=True)


# ------------------------------------------------- #
# Verify loadability
# ------------------------------------------------- #


def test_verify_binary_loadable_raises_when_missing(tmp_path: Path) -> None:
    """A missing file should raise SwmmBinaryError, not a FileNotFoundError."""
    with pytest.raises(SwmmBinaryError, match="SWMM binary not found"):
        SB.verify_binary_loadable(tmp_path / "absent.so")


def test_verify_binary_loadable_with_real_shared_object(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """Loading a real (well-formed) shared object should succeed.

    We compile a tiny stub C library on the fly to confirm ctypes loading
    works. If the compiler isn't available (Windows without MSVC, etc.),
    we skip rather than fail.
    """
    if not _can_compile_c():
        pytest.skip("No C compiler available — skipping shared-object load test")

    source_path = tmp_path / "stub.c"
    source_path.write_text("int suds_plugin_stub(void) { return 42; }\n")

    if sys.platform == "win32":
        out_path = tmp_path / "stub.dll"
        cc_cmd = ["cl", "/LD", str(source_path), "/Fe:" + str(out_path)]
    else:
        out_path = tmp_path / "libstub.so"
        cc_cmd = ["cc", "-shared", "-fPIC", str(source_path), "-o", str(out_path)]

    import subprocess

    try:
        subprocess.run(cc_cmd, check=True, capture_output=True)
    except (FileNotFoundError, subprocess.CalledProcessError):
        pytest.skip(f"Could not compile stub with command: {cc_cmd}")

    SB.verify_binary_loadable(out_path)


def _can_compile_c() -> bool:
    """True if a C compiler is available on PATH. Used to skip if needed."""
    import shutil

    return shutil.which("cc") is not None or shutil.which("cl") is not None


# ------------------------------------------------- #
# Module sanity
# ------------------------------------------------- #


def test_swmm_version_pinned() -> None:
    """The SWMM engine version is locked at the planned major.minor.patch."""
    assert SB._TARGET_SWMM_VERSION == "5.2.4"


def test_swmm_toolkit_version_pinned() -> None:
    """The swmm-toolkit wheel version is locked per plan §4."""
    assert SB._TARGET_SWMM_TOOLKIT_VERSION == "0.13.0"


def test_platform_binary_name_map_covers_all_members() -> None:
    """Every Platform enum member must have an expected binary filename."""
    for member in SB.Platform:
        assert member in SB._PLATFORM_BINARY_NAMES
