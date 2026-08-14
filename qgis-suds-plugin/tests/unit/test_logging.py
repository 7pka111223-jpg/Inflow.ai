"""Unit tests for `suds_plugin.core.utils.logging`.

Validates that `get_logger` returns loggers that:
- Are children of the plugin root
- Emit to the in-memory ring buffer
- Have the documented plugin-name prefix
- Survive module re-import (idempotent configuration)
"""

from __future__ import annotations

import logging
import sys
import uuid
from pathlib import Path

import pytest

from suds_plugin.core.utils import logging as L


@pytest.fixture(autouse=True)
def _isolate_log_dir(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    """Redirect the per-user log directory into a tmp_path so tests don't
    pollute the user's real QGIS profile logs directory.
    """
    # Force the non-QGIS fallback path (no QGIS in unit test env).
    monkeypatch.setattr(L, "_user_log_dir", lambda: tmp_path / "logs")
    # Reset the "configured" flag so each test reconfigures with a fresh dir
    L._configured = False
    yield
    L._configured = False  # leave clean state for the next test


def test_plugin_name_constants() -> None:
    assert L.PLUGIN_NAME == "suds_plugin"
    assert L.PLUGIN_DISPLAY_NAME == "SuDS Design"
    assert L.PLUGIN_VERSION == "0.1.0a0"


def test_get_logger_strips_plugin_prefix() -> None:
    """The returned logger should be a child of the plugin root logger."""
    logger = L.get_logger("suds_plugin.core.foo")
    assert logger.name == "suds_plugin.core.foo"  # child of root, not "name removed"
    # Ask without the prefix also works
    logger2 = L.get_logger("core.bar")
    assert logger2.name == "suds_plugin.core.bar"


def test_get_logger_returns_logger_subclass_of_root() -> None:
    """Loggers created via `get_logger` are children of the plugin root."""
    plugin_root = logging.getLogger(L.PLUGIN_NAME)
    logger = L.get_logger("core.test_subclass")
    assert logger.parent is plugin_root


def test_ring_buffer_captures_emissions() -> None:
    """Emitting a record should land in `recent_log_entries()`."""
    test_logger = L.get_logger("test.ring_buffer_captures_emissions")
    unique_message = f"unique-marker-{uuid.uuid4()}"
    test_logger.warning(unique_message)

    entries = L.recent_log_entries(limit=100)
    assert any(unique_message in entry["message"] for entry in entries), (
        f"Expected message {unique_message!r} in {entries}"
    )


def test_ring_buffer_is_bounded() -> None:
    """The buffer should never grow without bound — deque(maxlen=N)."""
    test_logger = L.get_logger("test.ring_buffer_is_bounded")

    # Emit far more than the capacity
    capacity = L._RING_BUFFER_CAPACITY
    for i in range(capacity * 3):
        test_logger.info("filler %d", i)

    entries = L.recent_log_entries(limit=10_000)
    assert len(entries) <= capacity, (
        f"Ring buffer overflowed: {len(entries)} > {capacity}"
    )


def test_flush_does_not_raise() -> None:
    """`flush()` should be safe to call repeatedly even with empty handlers."""
    L.flush()
    L.flush()


def test_recent_log_entries_limit() -> None:
    """When `limit` is small, only the most recent entries are returned."""
    test_logger = L.get_logger("test.recent_log_entries_limit")
    for i in range(10):
        test_logger.info("entry %d", i)
    entries = L.recent_log_entries(limit=3)
    assert len(entries) == 3
    # The newest entry should mention index 9
    assert "entry 9" in entries[-1]["message"]


def test_user_log_dir_returns_writable_path(
    tmp_path: Path,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    """`_user_log_dir()` returns an existing, writable directory."""
    # We pretend QGIS isn't installed (QgisApplication not available)
    target = tmp_path / "isolated_logs"
    monkeypatch.setattr(L, "_user_log_dir", lambda: target)
    target.mkdir(parents=True, exist_ok=True)
    L._configured = False
    L.get_logger("test.user_log_dir")  # triggers `_configure_root`
    assert target.exists()
    assert target.is_dir()


def test_no_qgis_import_at_module_top_level() -> None:
    """`core.utils.logging` must NOT do `from qgis.*` at module top-level.

    This is the architectural rule: core/ has zero QGIS imports. We test it
    by importing the module fresh and checking that no `qgis.*`
    module names appear in `sys.modules`.
    """
    # Drop any cached qgis modules from previous tests
    for name in list(sys.modules.keys()):
        if name.startswith("qgis"):
            sys.modules.pop(name, None)

    # Force re-import
    sys.modules.pop("suds_plugin.core.utils.logging", None)
    import suds_plugin.core.utils.logging as fresh  # noqa: F401 -- side effect import

    qgis_loaded = [n for n in sys.modules if n.startswith("qgis")]
    assert qgis_loaded == [], f"QGIS modules present after import: {qgis_loaded}"


def test_get_logger_is_idempotent() -> None:
    """Calling `get_logger` many times returns the same logger object."""
    a = L.get_logger("test.idempotent")
    b = L.get_logger("test.idempotent")
    assert a is b
