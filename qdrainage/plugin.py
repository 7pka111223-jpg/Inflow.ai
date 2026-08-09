"""The QDrainage plugin object QGIS instantiates via ``classFactory``.

Imports ``qgis.core`` and ``qgis.PyQt`` at module level, which is exactly why
this module is never imported until :func:`qdrainage.classFactory` is
actually called by QGIS with a real ``iface`` -- see that function's
docstring for why the import has to be deferred that far. Nothing under
:mod:`qdrainage.hydrology`, :mod:`qdrainage.terrain` or :mod:`qdrainage.model`
may depend on this module.
"""

from __future__ import annotations

import os
from typing import Any, Optional

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import QCoreApplication, Qt
from qgis.PyQt.QtGui import QIcon
from qgis.PyQt.QtWidgets import QAction

from .gui.about_dialog import QDrainageAboutDialog
from .gui.dock import QDrainageDock
from .provider.provider import QDrainageProvider

_ICON_PATH = os.path.join(os.path.dirname(__file__), "resources", "icons", "qdrainage.png")


class QDrainagePlugin:
    """QGIS plugin entry point: the Processing provider, the toolbar action
    and the QDrainage dock.

    ``initGui`` registers the Processing provider (task 2.2), then builds
    the dock (task 4.1) and a checkable toolbar/menu action that shows or
    hides it. ``unload`` tears down exactly what ``initGui`` built, in the
    reverse order, and removes rather than merely hides the dock and
    action -- leaving either behind is the classic cause of duplicated UI
    after a plugin reload.
    """

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.provider: Optional[QDrainageProvider] = None
        self.dock: Optional[QDrainageDock] = None
        self.toolbar_action: Optional[QAction] = None
        self.about_action: Optional[QAction] = None

    def initGui(self) -> None:
        """Called by QGIS once the plugin is loaded into the running session."""
        self.initProcessing()
        self._init_dock()
        self._init_about_action()

    def initProcessing(self) -> None:
        """Create and register :class:`QDrainageProvider`.

        Called from :meth:`initGui`, and kept as its own method so a test
        harness (or a future re-init path) can register Processing support
        without going through the full GUI startup sequence.
        """
        self.provider = QDrainageProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def _init_dock(self) -> None:
        """Build the QDrainage dock and its toolbar/menu toggle action.

        The dock starts hidden -- it becomes visible when the user opens it
        via the toolbar action, not automatically on plugin load. The
        action and the dock's own visibility are kept in sync in both
        directions: toggling the action shows/hides the dock, and closing
        the dock (its own 'X' button) unchecks the action.
        """
        self.dock = QDrainageDock(self.iface, parent=self.iface.mainWindow())
        self.iface.addDockWidget(Qt.RightDockWidgetArea, self.dock)
        self.dock.setVisible(False)

        icon = QIcon(_ICON_PATH) if os.path.isfile(_ICON_PATH) else QIcon()
        action = QAction(icon, self.tr("QDrainage"), self.iface.mainWindow())
        action.setToolTip(self.tr("Open the QDrainage dock"))
        action.setCheckable(True)
        action.toggled.connect(self.dock.setVisible)
        self.dock.visibilityChanged.connect(action.setChecked)

        self.iface.addToolBarIcon(action)
        self.iface.addPluginToMenu(self.tr("QDrainage"), action)
        self.toolbar_action = action

    def _init_about_action(self) -> None:
        """Add the "About QDrainage" menu action.

        Task 4.5 requires the About dialog to name the shipped CN/C lookup
        tables as user-verifiable inputs, not software outputs -- see
        :class:`~qdrainage.gui.about_dialog.QDrainageAboutDialog` and
        :func:`qdrainage.gui.lookup.lookup_tables_about_text`. Toolbar-icon
        free by design: this is a menu-only entry, not a toggle a user
        needs quick access to on every session.
        """
        action = QAction(self.tr("About QDrainage..."), self.iface.mainWindow())
        action.triggered.connect(self._show_about_dialog)
        self.iface.addPluginToMenu(self.tr("QDrainage"), action)
        self.about_action = action

    def _show_about_dialog(self) -> None:
        dialog = QDrainageAboutDialog(parent=self.iface.mainWindow())
        dialog.exec_()

    def unload(self) -> None:
        """Called by QGIS when the plugin is disabled, unloaded or reloaded.

        Removes exactly what :meth:`initGui` added: the toolbar/menu
        action, the dock (after telling it to deactivate its map tool and
        close its model file, via
        :meth:`~qdrainage.gui.dock.QDrainageDock.prepare_for_unload`, in
        case it was never explicitly closed first), and the Processing
        provider instance :meth:`initProcessing` registered. Skipping any
        one of these is how a plugin reload ends up with duplicate toolbar
        icons, duplicate dock widgets or duplicate Processing Toolbox
        entries, since each reload would otherwise create a fresh instance
        without this call ever clearing out the previous one.
        """
        if self.toolbar_action is not None:
            self.iface.removeToolBarIcon(self.toolbar_action)
            self.iface.removePluginMenu(self.tr("QDrainage"), self.toolbar_action)
            self.toolbar_action = None

        if self.about_action is not None:
            self.iface.removePluginMenu(self.tr("QDrainage"), self.about_action)
            self.about_action = None

        if self.dock is not None:
            self.dock.prepare_for_unload()
            self.iface.removeDockWidget(self.dock)
            self.dock.deleteLater()
            self.dock = None

        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

    def tr(self, message: str) -> str:
        """Translate a user-facing string in the ``QDrainagePlugin`` context."""
        return QCoreApplication.translate("QDrainagePlugin", message)
