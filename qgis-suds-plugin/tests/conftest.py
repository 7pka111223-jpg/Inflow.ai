"""Pytest configuration shared by all test layers.

We deliberately keep this conftest lazy:

- Unit tests (no QGIS) must run even if QGIS is not installed.
- Integration tests (need QGIS) skip themselves if QGIS is absent.
- Reference problems are marked `reference` and select-by-marker.

Anything QGIS-coupled is imported *inside* a fixture, never at module
top-level. The pre-existing `core/` package already enforces no QGIS
imports; this conftest mirrors that rule for the test suite.
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

import pytest

# Make `src/` importable when pytest is run from the project root without an
# editable install. The pyproject.toml also declares `pythonpath = ["src"]`,
# but some environments (notably bare `pytest` invocations on Windows) still
# need this fallback.
_PROJECT_ROOT = Path(__file__).resolve().parent.parent
_SRC = _PROJECT_ROOT / "src"
if str(_SRC) not in sys.path:
    sys.path.insert(0, str(_SRC))


def pytest_configure(config: pytest.Config) -> None:
    """Add markers and set up a clean logging environment."""
    # Silence the stdlib logging during test runs unless SUDS_DEBUG=1.
    # Otherwise pytest's `-rN` caplog interferes with our ring buffer.
    if os.environ.get("SUDS_DEBUG", "").lower() not in ("1", "true"):
        import logging

        logging.getLogger("suds_plugin").setLevel(logging.WARNING)


# -------------------------------------------------- #
# Shared fixtures
# -------------------------------------------------- #


@pytest.fixture(scope="session")
def project_root() -> Path:
    """Return the absolute project root path."""
    return _PROJECT_ROOT


@pytest.fixture(scope="session")
def src_root() -> Path:
    """Return the absolute path to the `src/` directory."""
    return _SRC


@pytest.fixture(scope="session")
def plugin_root() -> Path:
    """Return the absolute path to `src/suds_plugin/`."""
    return _SRC / "suds_plugin"


@pytest.fixture(scope="session")
def data_root(plugin_root: Path) -> Path:
    """Return the absolute path to the bundled `data/` directory."""
    return plugin_root / "data"


@pytest.fixture(scope="session")
def fixtures_root() -> Path:
    """Return the absolute path to `tests/fixtures/`."""
    return _PROJECT_ROOT / "tests" / "fixtures"
