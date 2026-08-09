"""The QDrainage plugin object QGIS instantiates via ``classFactory``.

Imports ``qgis.core`` and ``qgis.PyQt`` at module level, which is exactly why
this module is never imported until :func:`qdrainage.classFactory` is
actually called by QGIS with a real ``iface`` -- see that function's
docstring for why the import has to be deferred that far. Nothing under
:mod:`qdrainage.hydrology`, :mod:`qdrainage.terrain` or :mod:`qdrainage.model`
may depend on this module.
"""

from __future__ import annotations

from typing import Any, Optional

from qgis.core import QgsApplication
from qgis.PyQt.QtCore import QCoreApplication

from .provider.provider import QDrainageProvider


class QDrainagePlugin:
    """QGIS plugin entry point: registers the QDrainage Processing provider.

    This task (2.2) adds Processing plumbing only -- no toolbar action, no
    dock widget, no map tool yet (those land in later tasks). ``initGui`` and
    ``unload`` therefore only manage the provider's registration.
    """

    def __init__(self, iface: Any) -> None:
        self.iface = iface
        self.provider: Optional[QDrainageProvider] = None

    def initGui(self) -> None:
        """Called by QGIS once the plugin is loaded into the running session."""
        self.initProcessing()

    def initProcessing(self) -> None:
        """Create and register :class:`QDrainageProvider`.

        Called from :meth:`initGui`, and kept as its own method so a test
        harness (or a future re-init path) can register Processing support
        without going through the full GUI startup sequence.
        """
        self.provider = QDrainageProvider()
        QgsApplication.processingRegistry().addProvider(self.provider)

    def unload(self) -> None:
        """Called by QGIS when the plugin is disabled, unloaded or reloaded.

        Removes exactly the provider instance :meth:`initProcessing`
        registered. Skipping this step is the classic cause of duplicate
        Processing Toolbox entries after a plugin reload: QGIS would
        otherwise accumulate one ``QDrainageProvider`` per reload, since each
        reload creates a fresh instance without this call ever clearing out
        the previous one.
        """
        if self.provider is not None:
            QgsApplication.processingRegistry().removeProvider(self.provider)
            self.provider = None

    def tr(self, message: str) -> str:
        """Translate a user-facing string in the ``QDrainagePlugin`` context."""
        return QCoreApplication.translate("QDrainagePlugin", message)
