"""SuDS Design QGIS Plugin — public package.

A QGIS plugin for Sustainable Urban Drainage System (SuDS) design and
modeling, powered by EPA SWMM. See `plans/PLAN-qgis-suds-plugin.md`
for the locked design and roadmap.

Architecture rule: any module under `core/` has zero QGIS imports.
All QGIS-coupled code lives in `ui/`, `processing/`, or top-level
`plugin.py`. This lets us unit-test the engine without a QGIS instance.
"""

from __future__ import annotations

from suds_plugin.core.utils.logging import (
    PLUGIN_DISPLAY_NAME,
    PLUGIN_NAME,
    PLUGIN_VERSION,
)

__version__ = PLUGIN_VERSION
__all__ = ["PLUGIN_DISPLAY_NAME", "PLUGIN_NAME", "PLUGIN_VERSION", "__version__"]


def classFactory(iface):  # type: ignore[no-untyped-def]  # noqa: ANN001
    """QGIS Plugin Manager entry point.

    QGIS calls this function once per plugin load and expects a plugin
    instance returned. We defer the import to keep this module importable
    without QGIS (so tests can import the package).
    """
    from suds_plugin.plugin import SuDSPlugin

    return SuDSPlugin(iface)
