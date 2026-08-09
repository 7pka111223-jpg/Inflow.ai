"""QDrainage: SuDS design and urban drainage modelling for QGIS.

This is the plugin package QGIS loads by ``qdrainage.metadata.txt``. Only
:func:`classFactory` is defined at module level, and it imports the real
plugin class lazily, inside the function body -- so plain ``import
qdrainage`` (which is exactly what Python does first when anything runs
``import qdrainage.hydrology``, ``import qdrainage.terrain`` or ``import
qdrainage.model``) never touches ``qgis`` or ``PyQt`` and stays legal in the
bare-interpreter environment ``tests/test_no_qgis_imports.py`` exercises.
Everything under those three packages depends on that guarantee holding.
"""

from __future__ import annotations

from typing import Any


def classFactory(iface: Any) -> Any:
    """QGIS plugin entry point, called once when QGIS loads the plugin.

    Args:
        iface: The running ``QgisInterface``, supplied by QGIS.

    Returns:
        A :class:`qdrainage.plugin.QDrainagePlugin` instance. The import of
        ``qdrainage.plugin`` (and, through it, ``qgis.core`` /
        ``qgis.PyQt``) happens here rather than at module level, precisely so
        that importing the ``qdrainage`` package itself never requires QGIS
        to be installed.
    """
    from .plugin import QDrainagePlugin

    return QDrainagePlugin(iface)
