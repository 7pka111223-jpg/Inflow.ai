"""Structured logging with file rotation.

Provides a single `get_logger` entry point so all plugin modules emit logs
to a consistent location with a consistent format. The logger writes to:

- An in-memory ring buffer (for QGIS dock widget display)
- A rotating file under the user's QGIS profile logs directory
- Python's `logging` (so legacy `~/.cache` loggers also work)

This module grabs the QGIS profile directory lazily so `core/` stays
importable without QGIS (it falls back to a standard cache dir in that
case). All QGIS imports are deferred to call time inside helper functions.
"""

from __future__ import annotations

import logging
import logging.handlers
import platform
import sys
import threading
from collections import deque
from pathlib import Path
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from collections.abc import Iterable


# Plugin-wide constants — single source of truth referenced by other modules.
PLUGIN_NAME = "suds_plugin"
PLUGIN_DISPLAY_NAME = "SuDS Design"
PLUGIN_VERSION = "0.1.0a0"

# Default log format. ISO-8601 timestamps + level + module:line + message.
_DEFAULT_FORMAT = "%(asctime)s | %(levelname)-8s | %(name)s:%(lineno)d | %(message)s"
_DEFAULT_DATEFMT = "%Y-%m-%dT%H:%M:%S%z"

# In-memory ring buffer size — enough for a recent activity panel in the
# QGIS dock widget without growing user QGIS profile memory unboundedly.
_RING_BUFFER_CAPACITY = 500


class RingBufferHandler(logging.Handler):
    """Thread-safe in-memory handler with a bounded ring buffer.

    Used by the QGIS dock widget to show recent log entries without
    reading the file. The buffer is a deque of formatted `LogRecord`
    dicts (not the raw records, which hold references to args).
    """

    def __init__(self, capacity: int = _RING_BUFFER_CAPACITY) -> None:
        super().__init__()
        self._records: deque[dict[str, str]] = deque(maxlen=capacity)
        self._lock = threading.Lock()

    def emit(self, record: logging.LogRecord) -> None:
        try:
            entry = {
                "timestamp": self.format(record),
                "level": record.levelname,
                "logger": record.name,
                "message": record.getMessage(),
            }
            with self._lock:
                self._records.append(entry)
        except Exception:  # pragma: no cover -- logging should never raise
            self.handleError(record)

    def snapshot(self) -> list[dict[str, str]]:
        """Return a copy of the buffer's contents (newest last)."""
        with self._lock:
            return list(self._records)


# Module-level ring buffer handler — shared across all plugin loggers.
_ring_handler = RingBufferHandler()
_ring_handler.setFormatter(logging.Formatter(_DEFAULT_FORMAT, datefmt=_DEFAULT_DATEFMT))


def _user_log_dir() -> Path:
    """Return the directory where the plugin writes its log file.

    Uses a non-QGIS-aware cache directory by design. The QGIS-coupled UI
    layer (in `ui/`, which is allowed to import QGIS) can override the
    directory at plugin initialization time via `set_log_directory(...)`.

    This default path lives under:
        - Windows: `%LOCALAPPDATA%\\suds_plugin\\logs`
        - macOS / Linux: `~/.cache/suds_plugin/logs`

    The two reasons `core/` does *not* probe QGIS here:

    1. **Architectural rule: `core/` has zero QGIS imports.**
       AST scan in `tests/unit/test_package_smoke.py` enforces this.
    2. **Log dir should be CI-friendly** (no QGIS available during
       pytest runs).

    Returns the path; creates it if missing.
    """
    if _override_log_dir is not None:
        _override_log_dir.mkdir(parents=True, exist_ok=True)
        return _override_log_dir
    if platform.system() == "Windows":
        base = Path.home() / "AppData" / "Local" / PLUGIN_NAME / "logs"
    else:
        base = Path.home() / ".cache" / PLUGIN_NAME / "logs"
    base.mkdir(parents=True, exist_ok=True)
    return base


def set_log_directory(path: Path | str) -> None:
    """Override the per-user log directory.

    Called by `ui/plugin_init.py` (QGIS-coupled code) at plugin startup
    with the QGIS profile's logs directory. Triggers a reconfiguration
    so subsequent writes go to the new location.

    Args:
        path: New log directory. Created if missing.
    """
    global _configured, _override_log_dir
    _override_log_dir = Path(path)
    _override_log_dir.mkdir(parents=True, exist_ok=True)
    # Reset so the next `get_logger` call re-runs `_configure_root`
    # which will consult `_override_log_dir` via `set_log_directory isn't None`.
    _configured = False


def _file_handler() -> logging.Handler:
    """Rotating file handler under the user's plugin log directory."""
    log_dir = _user_log_dir()
    log_path = log_dir / f"{PLUGIN_NAME}.log"
    handler = logging.handlers.RotatingFileHandler(
        log_path,
        maxBytes=2 * 1024 * 1024,  # 2 MB per file
        backupCount=5,
        encoding="utf-8",
        delay=True,  # Don't open until first emit; nice for tests.
    )
    handler.setFormatter(logging.Formatter(_DEFAULT_FORMAT, datefmt=_DEFAULT_DATEFMT))
    return handler


# Module-level flag so we set up handlers exactly once.
_configured = False
_config_lock = threading.Lock()

# Optional override of the log directory, set by the UI layer at plugin
# startup so logs end up inside the active QGIS profile's logs folder.
_override_log_dir: Path | None = None


def _configure_root() -> logging.Logger:
    """Configure the plugin root logger once.

    Idempotent: safe to call multiple times across module imports.
    """
    global _configured
    root = logging.getLogger(PLUGIN_NAME)

    with _config_lock:
        if _configured:
            return root

        root.setLevel(logging.INFO)
        # Remove inherited handlers — we want our own setup, not the
        # QGIS root logger's file destination (wrong path).
        root.propagate = False

        # Attach the in-memory ring buffer once.
        if _ring_handler not in root.handlers:
            root.addHandler(_ring_handler)

        # Attach the rotating file handler. Wrapped in try because
        # the user's QGIS profile dir may be read-only in restricted
        # installations — we still want in-memory logging to work.
        try:
            root.addHandler(_file_handler())
        except Exception:
            # Can't write logs to disk; emit a one-line warning to
            # stderr so the engineer at least sees it.
            print(
                f"[{PLUGIN_NAME}] WARNING: cannot write log file; "
                f"falling back to in-memory only.",
                file=sys.stderr,
            )

        # Attach a stderr handler at DEBUG for development runs.
        # Controlled by SUDS_DEBUG=1 env var so production installs don't
        # get noisy terminal output.
        if _debug_enabled():
            stderr_handler = logging.StreamHandler(sys.stderr)
            stderr_handler.setLevel(logging.DEBUG)
            stderr_handler.setFormatter(
                logging.Formatter(_DEFAULT_FORMAT, datefmt=_DEFAULT_DATEFMT),
            )
            root.addHandler(stderr_handler)
            root.setLevel(logging.DEBUG)

        _configured = True
    return root


def _debug_enabled() -> bool:
    """True if SUDS_DEBUG=1 (or any truthy value) is set in the environment."""
    import os

    return os.environ.get("SUDS_DEBUG", "").lower() not in ("", "0", "false")


def get_logger(name: str) -> logging.Logger:
    """Return a child logger under the plugin root.

    Args:
        name: Dotted module name (e.g., "core.dem", "ui.dock_widgets").
            Calling code should pass `__name__` directly.

    Returns:
        A `logging.Logger` configured with our handlers. Children inherit
        the root logger's handlers (file + ring buffer) automatically.
    """
    root = _configure_root()
    # Strip the leading "suds_plugin." if present, so logger names are
    # short ("core.dem" not "suds_plugin.core.dem").
    short = name.removeprefix(f"{PLUGIN_NAME}.")
    return root.getChild(short)


def recent_log_entries(limit: int = 100) -> list[dict[str, str]]:
    """Return the most recent log entries for the QGIS dock widget.

    Args:
        limit: Maximum entries to return. Newest are last.

    Returns:
        A list of dicts with keys: timestamp, level, logger, message.
    """
    snapshot = _ring_handler.snapshot()
    if limit <= 0 or limit >= len(snapshot):
        return snapshot
    return snapshot[-limit:]


def flush() -> None:
    """Flush all handlers. Useful before subprocess runs."""
    root = logging.getLogger(PLUGIN_NAME)
    for h in root.handlers:
        h.flush()


__all__ = [
    "PLUGIN_DISPLAY_NAME",
    "PLUGIN_NAME",
    "PLUGIN_VERSION",
    "flush",
    "get_logger",
    "recent_log_entries",
    "set_log_directory",
]
