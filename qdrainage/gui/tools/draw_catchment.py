"""``QgsMapTool`` for drawing one catchment polygon by hand on the canvas.

Left-click adds a vertex; right-click or double-click finishes the polygon
(needs at least 3 vertices -- fewer are silently discarded, there being
nothing useful to warn about); Escape cancels the polygon in progress. Live
feedback is a :class:`~qgis.gui.QgsRubberBand`.

This tool has no knowledge of :class:`~qdrainage.model.gpkg.ModelGeoPackage`
and never touches it -- it only collects vertices, in the map canvas's CRS,
and hands them to the ``on_finished`` callback supplied by the caller. That
split matters: :mod:`qdrainage.gui.dock` is the one place that writes the
finished polygon into the model GeoPackage (rather than through a
``QgsVectorLayer`` edit buffer), keeping the GeoPackage the single source of
truth per the dock's module docstring. Any ``QgsVectorLayer`` already
displaying that GeoPackage's ``catchments`` table is not updated by that
write and must be reloaded/refreshed afterwards to show the new feature --
:meth:`~qdrainage.gui.dock.QDrainageDock._on_polygon_finished` is where that
refresh is attempted.

Cannot be imported or instantiated outside a running QGIS session (this
module imports ``qgis.core``/``qgis.gui``/``qgis.PyQt`` at module level), so
none of it is exercised by this repository's test suite -- see the task's
reporting contract for what was and was not verified.
"""

from __future__ import annotations

from typing import Callable, List, Optional

from qgis.core import QgsPointXY, QgsWkbTypes
from qgis.gui import QgsMapCanvas, QgsMapTool, QgsRubberBand
from qgis.PyQt.QtCore import Qt
from qgis.PyQt.QtGui import QColor

__all__ = ["DrawCatchmentTool"]


class DrawCatchmentTool(QgsMapTool):
    """Click-to-draw-a-polygon map tool for manual catchment digitising."""

    def __init__(
        self,
        canvas: QgsMapCanvas,
        on_finished: Callable[[List[QgsPointXY]], None],
        on_deactivated: Optional[Callable[[], None]] = None,
    ) -> None:
        """
        Args:
            canvas: The map canvas to draw on.
            on_finished: Called with the collected vertices (>= 3, in the
                canvas's CRS) once the user finishes the polygon. Never
                called for a polygon abandoned with fewer than 3 vertices.
            on_deactivated: Called whenever this tool is deactivated, for
                any reason -- the dock's "Draw catchment" button being
                toggled off, the user picking a different map tool, or the
                dock being closed/unloaded. Lets the dock keep its button
                state in sync regardless of which of those triggered it.
        """
        super().__init__(canvas)
        self._on_finished = on_finished
        self._on_deactivated = on_deactivated
        self._vertices: List[QgsPointXY] = []
        self._rubber_band = QgsRubberBand(canvas, QgsWkbTypes.PolygonGeometry)
        self._rubber_band.setColor(QColor(255, 140, 0, 150))
        self._rubber_band.setWidth(2)
        self.setCursor(Qt.CrossCursor)

    # -- QgsMapTool overrides --------------------------------------------

    def canvasReleaseEvent(self, event) -> None:  # noqa: N802 - QGIS API name
        if event.button() == Qt.LeftButton:
            point = self.toMapCoordinates(event.pos())
            self._vertices.append(QgsPointXY(point))
            self._update_rubber_band()
        elif event.button() == Qt.RightButton:
            self._finish()

    def canvasDoubleClickEvent(self, event) -> None:  # noqa: N802 - QGIS API name
        self._finish()

    def keyPressEvent(self, event) -> None:  # noqa: N802 - QGIS API name
        if event.key() == Qt.Key_Escape:
            self._cancel()
        else:
            super().keyPressEvent(event)

    def deactivate(self) -> None:
        # Deactivation happens whenever QGIS hands the canvas to a
        # different tool (including this one being replaced by itself on
        # re-activation) -- always drop any half-drawn rubber band rather
        # than leaving stray feedback on the canvas, and always tell the
        # dock so its button state cannot drift out of sync with reality.
        self._reset()
        super().deactivate()
        if self._on_deactivated is not None:
            self._on_deactivated()

    # -- internals ----------------------------------------------------

    def _update_rubber_band(self) -> None:
        self._rubber_band.reset(QgsWkbTypes.PolygonGeometry)
        for vertex in self._vertices:
            # True: update/repaint after each point. The vertex count of a
            # hand-drawn catchment is small enough (tens, not thousands)
            # that redrawing on every click is not worth the uncertainty of
            # deferring it through an API this task could not verify
            # against a running QGIS instance.
            self._rubber_band.addPoint(vertex, True)

    def _finish(self) -> None:
        vertices = list(self._vertices)
        self._reset()
        if len(vertices) >= 3:
            self._on_finished(vertices)

    def _cancel(self) -> None:
        self._reset()

    def _reset(self) -> None:
        self._vertices = []
        self._rubber_band.reset(QgsWkbTypes.PolygonGeometry)
