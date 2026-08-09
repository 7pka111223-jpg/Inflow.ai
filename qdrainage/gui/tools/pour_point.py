"""``QgsMapTool`` for picking a pour point on the canvas.

A single left-click reports one point (in the canvas's CRS) through the
``on_picked`` callback and the tool stays active -- unlike
:class:`~qdrainage.gui.tools.draw_catchment.DrawCatchmentTool`'s
multi-vertex-then-finish shape, delineating a catchment from a pour point is
a one-click operation, so the natural interaction is "click again to
delineate another catchment" without having to re-toggle the dock's button
each time. Escape and right-click do nothing (there is no in-progress state
to cancel); deactivation always drops the point marker, matching
``DrawCatchmentTool``'s "never leave stray feedback on the canvas" rule.

This tool has no knowledge of the model GeoPackage, the DEM, or the terrain
rasters -- exactly like ``DrawCatchmentTool``, it only reports a clicked
point and hands the rest (converting to a grid cell, snapping via
:func:`qdrainage.terrain.watershed.snap_pour_point`, delineating via
:func:`~qdrainage.terrain.watershed.upstream_mask`, polygonising via
:func:`~qdrainage.terrain.watershed.polygonize_mask`, and writing the result)
to the caller. That split keeps this module -- like ``draw_catchment.py`` --
free of any dependency on how the dock reads its terrain rasters.

Cannot be imported or instantiated outside a running QGIS session (this
module imports ``qgis.core``/``qgis.gui``/``qgis.PyQt`` at module level), so
none of it is exercised by this repository's test suite -- see the task's
reporting contract for what was and was not verified.
"""

from __future__ import annotations

from typing import Callable, Optional

from qgis.core import QgsPointXY
from qgis.gui import QgsMapCanvas, QgsMapTool, QgsVertexMarker
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

__all__ = ["PourPointTool"]


class PourPointTool(QgsMapTool):
    """Click-to-pick-a-pour-point map tool for terrain-derived delineation."""

    def __init__(
        self,
        canvas: QgsMapCanvas,
        on_picked: Callable[[QgsPointXY], None],
        on_deactivated: Optional[Callable[[], None]] = None,
    ) -> None:
        """
        Args:
            canvas: The map canvas to pick on.
            on_picked: Called with the clicked point, in the canvas's CRS,
                on every left-click. The tool remains active afterwards --
                the caller decides whether one pick is enough or the user
                may pick again.
            on_deactivated: Called whenever this tool is deactivated, for
                any reason, so the dock can keep its toggle button state in
                sync -- see ``DrawCatchmentTool``'s identically-named
                parameter.
        """
        super().__init__(canvas)
        self._on_picked = on_picked
        self._on_deactivated = on_deactivated
        self._marker = QgsVertexMarker(canvas)
        self._marker.setColor(QColor(30, 144, 255))
        self._marker.setIconType(QgsVertexMarker.ICON_CROSS)
        self._marker.setIconSize(12)
        self._marker.setPenWidth(2)
        self._marker.hide()
        self.setCursor(Qt.CrossCursor)

    # -- QgsMapTool overrides --------------------------------------------

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802 - QGIS API name
        if event.button() != Qt.LeftButton:
            return
        point = QgsPointXY(self.toMapCoordinates(event.pos()))
        self._marker.setCenter(point)
        self._marker.show()
        self._on_picked(point)

    def deactivate(self) -> None:
        # Same rationale as DrawCatchmentTool.deactivate(): always drop
        # feedback and always tell the dock, regardless of what triggered
        # deactivation.
        self._marker.hide()
        super().deactivate()
        if self._on_deactivated is not None:
            self._on_deactivated()
