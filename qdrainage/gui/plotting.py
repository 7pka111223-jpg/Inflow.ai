"""Guarded plotting factory — matplotlib canvas or QTableWidget fallback.

When matplotlib is available, :func:`make_plot_widget` returns a
``FigureCanvasQTAgg`` backed by a fresh figure. When matplotlib is not
installed, it falls back to a ``QTableWidget`` displaying the same series
as numerical data. This lets the plugin degrade gracefully on QGIS
installations that lack matplotlib, rather than crashing on import.

The guard is applied at module import time: :data:`PLOTTING_AVAILABLE`
is ``True`` if and only if matplotlib can be imported, regardless of Qt's
state (Qt is always present inside QGIS). The factory's responsibility is
purely to wire up the widget; callers supply the series data.

Imports: No QGIS, no Qt outside the fallback widget path. If matplotlib
cannot be imported, the fallback path is taken and Qt is used only in the
fallback widget constructor.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = [
    "PLOTTING_AVAILABLE",
    "make_plot_widget",
]

# Guard the matplotlib import: PLOTTING_AVAILABLE is decided by this alone.
# The imports themselves are not stored; we only use them to set the flag.
PLOTTING_AVAILABLE = True
try:
    __import__("matplotlib.backends.backend_qtagg")
    __import__("matplotlib.figure")
except ImportError:
    PLOTTING_AVAILABLE = False


def make_plot_widget(parent: Optional[Any] = None) -> Any:
    """Create a plot widget: canvas if matplotlib available, table fallback else.

    Args:
        parent: Optional parent widget for Qt ownership.

    Returns:
        A ``FigureCanvasQTAgg`` (matplotlib-backed) if matplotlib is available,
        else a ``QTableWidget`` (fallback). Both have the same interface for
        callers: a widget that can be added to a layout and filled with series.
        The ``FigureCanvasQTAgg`` comes with an empty figure; the ``QTableWidget``
        starts empty and is populated by the caller.

    Note:
        When matplotlib is available, the returned canvas has a fresh figure
        accessible via the ``figure`` attribute. Callers draw by interacting
        with that figure directly (e.g. ``canvas.figure.add_subplot(...)``)
        and call ``canvas.draw()`` after modifications.

        When matplotlib is not available, a ``QTableWidget`` is returned with
        no axes. Callers populate it by setting row/column counts and cell
        values directly, or use a custom subclass that wires up the data model.
    """
    if PLOTTING_AVAILABLE:
        # Import inside the branch to avoid importing at module load time.
        from matplotlib.backends.backend_qtagg import FigureCanvasQTAgg
        from matplotlib.figure import Figure

        # Create and return a matplotlib canvas with an empty figure.
        # Note: backend_qtagg is the Qt-version-agnostic backend name in modern
        # matplotlib (3.5+). The older name backend_qt5agg is deprecated and
        # ties the plugin to Qt5, which conflicts with QGIS's Qt6 commitment.
        figure = Figure()
        canvas = FigureCanvasQTAgg(figure)
        if parent is not None:
            canvas.setParent(parent)
        return canvas
    else:
        # Fall back to a table when matplotlib is unavailable.
        # Import Qt only in this path, so the module can load when Qt is absent
        # (during test discovery, for example).
        from qgis.PyQt.QtWidgets import QTableWidget

        table = QTableWidget(parent=parent)
        table.setColumnCount(0)
        table.setRowCount(0)
        return table
