"""SuDS plugin `core.utils` package.

Logging, error types, and packaging helpers.
"""
from __future__ import annotations

from suds_plugin.core.utils.errors import (
    CatchmentError,
    ComplianceError,
    ConfigError,
    DemCrsError,
    DemError,
    DemSizeError,
    DssReadError,
    RainfallError,
    SuDSError,
    SwmmBinaryError,
    SwmmError,
    SwmmParseError,
    SwmmRunError,
)
from suds_plugin.core.utils.logging import (
    PLUGIN_DISPLAY_NAME,
    PLUGIN_NAME,
    PLUGIN_VERSION,
    flush,
    get_logger,
    recent_log_entries,
    set_log_directory,
)

__all__ = [
    "CatchmentError",
    "ComplianceError",
    "ConfigError",
    "DemCrsError",
    "DemError",
    "DemSizeError",
    "DssReadError",
    "PLUGIN_DISPLAY_NAME",
    "PLUGIN_NAME",
    "PLUGIN_VERSION",
    "RainfallError",
    "SuDSError",
    "SwmmBinaryError",
    "SwmmError",
    "SwmmParseError",
    "SwmmRunError",
    "flush",
    "get_logger",
    "recent_log_entries",
    "set_log_directory",
]
