"""The main QGIS plugin class.

QGIS Plugin Manager calls `suds_plugin.classFactory(iface)`, which
returns a `SuDSPlugin` instance. This class is responsible for:

- Setting up the menu entry and toolbar button
- Loading the bundled SWMM binary (verifying one-click install works)
- Mounting the dock widgets and custom map tools (M1+)
- Registering the Processing provider (M2+)
- Tearing everything down cleanly on plugin unload

This module IS QGIS-coupled — it lives outside `core/` on purpose.
`core/` modules do all numerical work; this file is glue.
"""

from __future__ import annotations

from functools import partial
from typing import TYPE_CHECKING

from suds_plugin.core.utils.logging import (
    PLUGIN_DISPLAY_NAME,
    PLUGIN_VERSION,
    get_logger,
)

if TYPE_CHECKING:
    from qgis.core import QgsApplication  # noqa: F401
    from qgis.gui import QgisInterface  # noqa: F401


_logger = get_logger(__name__)


class SuDSPlugin:
    """The QGIS plugin instance.

    Lifecycle:

    1. QGIS calls `classFactory(iface)` (in `__init__.py`)
    2. `__init__` stores the iface; no heavy work here
    3. `initGui()` builds the menu / toolbar / dock widgets
    4. `unload()` tears them all down

    Heavy work (binary detection, dock widget creation) happens in
    `initGui()` — not the constructor — because QGIS calls `initGui`
    after the Qt event loop is ready.
    """

    def __init__(self, iface: "QgisInterface") -> None:
        self.iface = iface
        # Hold keeps refs so Qt doesn't garbage-collect our widgets.
        self._actions: list = []
        self._dock_widgets: list = []
        self._menu_added = False
        self._toolbar_button = None
        self._swmm_info = None

    # ----------------------------------------------------------------- #
    # QGIS lifecycle hooks
    # ----------------------------------------------------------------- #

    def initGui(self) -> None:
        """Called by QGIS when the plugin is loaded via Plugin Manager.

        Creates the menu item, toolbar button, and (in later milestones)
        the dock widgets + Processing provider. Heavy work goes here
        rather than `__init__` so the Qt event loop is up first.
        """
        _logger.info(
            "Initializing %s v%s",
            PLUGIN_DISPLAY_NAME,
            PLUGIN_VERSION,
        )
        self._verify_swmm_binary()
        self._add_menu_action()
        _logger.info("%s initialized successfully", PLUGIN_DISPLAY_NAME)

    def unload(self) -> None:
        """Called by QGIS when the plugin is unloaded.

        Removes everything `initGui` created. The order matters: dock
        widgets first (so they don't hold refs to deleted menu entries),
        then menu / toolbar.
        """
        _logger.info("Unloading %s", PLUGIN_DISPLAY_NAME)

        # Close dock widgets
        for dock in self._dock_widgets:
            try:
                dock.close()
                dock.deleteLater()
            except Exception:  # pragma: no cover -- defensive teardown
                _logger.exception("Error closing dock widget")
        self._dock_widgets.clear()

        # Remove menu + toolbar actions
        for action in self._actions:
            try:
                self.iface.removePluginMenu(PLUGIN_DISPLAY_NAME, action)
                if self._toolbar_button is not None:
                    self.iface.removeToolBarIcon(self._toolbar_button)
            except Exception:  # pragma: no cover -- defensive teardown
                _logger.exception("Error removing plugin action")
        self._actions.clear()
        self._toolbar_button = None
        self._menu_added = False

        _logger.info("%s unloaded", PLUGIN_DISPLAY_NAME)

    # ----------------------------------------------------------------- #
    # Internal helpers
    # ----------------------------------------------------------------- #

    def _verify_swmm_binary(self) -> None:
        """Verify the bundled SWMM binary loads on the current platform.

        We log success/failure to the plugin logger. We do NOT raise on
        failure at M0 — a missing binary is a deployment-level issue that
        the engineer should still be able to trigger via "show me the
        error". M1+ will surface this in a dock widget banner.
        """
        from suds_plugin.core.utils.swmm_binary import (
            Platform,
            resolve_swmm_binary,
        )
        from suds_plugin.core.utils.errors import SwmmBinaryError

        try:
            # strict=False so we don't crash if binary is absent at M0
            info = resolve_swmm_binary(strict=False)
            if info is None:
                _logger.warning(
                    "Bundled SWMM binary not found for platform=%s. "
                    "Hydraulics will not work until a binary is available. "
                    "See docs/developer_guide for instructions.",
                    Platform.current().value,
                )
            else:
                _logger.info(
                    "Bundled SWMM binary verified: %s v%s at %s",
                    info.platform.value,
                    info.version,
                    info.path,
                )
                self._swmm_info = info
        except SwmmBinaryError as exc:
            _logger.error("Bundled SWMM binary verification failed: %s", exc)
        except Exception:  # pragma: no cover -- defensive catch-all
            _logger.exception("Unexpected error during SWMM binary verification")

    def _add_menu_action(self) -> None:
        """Create the Plugins → SuDS Design menu entry + toolbar button.

        At M0 the menu action shows an About dialog so engineers can
        confirm the plugin loaded correctly. M1+ will add Run / Settings
        actions here.
        """
        from qgis.PyQt.QtGui import QIcon
        from qgis.PyQt.QtWidgets import QAction

        icon = QIcon()  # We don't ship an icon yet — M0 ships empty
        action = QAction(icon, PLUGIN_DISPLAY_NAME, self.iface.mainWindow())
        action.setWhatsThis(
            f"{PLUGIN_DISPLAY_NAME} v{PLUGIN_VERSION} — "
            "QGIS plugin for SuDS design and modeling. "
            "Pre-alpha (M0). See plans/PLAN-qgis-suds-plugin.md.",
        )
        action.triggered.connect(partial(self._on_about_clicked))
        self.iface.addPluginToMenu(PLUGIN_DISPLAY_NAME, action)
        self._toolbar_button = self.iface.addToolBarIcon(action)
        self._actions.append(action)
        self._menu_added = True

    def _on_about_clicked(self) -> None:  # pragma: no cover -- UI popup
        """Show the About dialog when the engineer clicks the menu item."""
        from qgis.PyQt.QtWidgets import QMessageBox

        msg = (
            f"<h3>{PLUGIN_DISPLAY_NAME}</h3>"
            f"<p><b>Version:</b> {PLUGIN_VERSION}<br>"
            f"<b>Status:</b> Pre-alpha (M0 — Foundation)</p>"
            f"<p>A QGIS plugin for Sustainable Urban Drainage System "
            f"(SuDS) design and modeling, powered by EPA SWMM.</p>"
            f"<p><b>Bundled SWMM:</b> "
            f"{self._swmm_info.version if self._swmm_info else 'NOT FOUND'}"
            f"<br><b>Platform:</b> "
            f"{self._swmm_info.platform.value if self._swmm_info else 'unknown'}"
            f"</p>"
            f"<p><b>Source:</b> "
            f"<a href='https://github.com/7pka111223-jpg/Inflow.ai/tree/"
            f"OpenCode-QGIS-Pulgin'>GitHub</a><br>"
            f"<b>License:</b> GPL v2 or later</p>"
            f"<p>See the plan: <code>plans/PLAN-qgis-suds-plugin.md</code></p>"
        )
        QMessageBox.information(
            self.iface.mainWindow(),
            f"About {PLUGIN_DISPLAY_NAME}",
            msg,
        )
