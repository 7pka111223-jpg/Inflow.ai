"""The whole terrain derivation in one call.

:func:`analyse_dem` runs conditioning, flow direction and flow accumulation in
the only order that is correct -- fill, then route, then accumulate -- and
carries the nodata mask between the stages, which is the step easiest to
forget when wiring the three functions up by hand. The Processing algorithms
of task 3.2 can call the individual functions when a user asks for one product
in isolation, and this when they ask for the set.

Imports NumPy and the sibling modules only. No QGIS, no Qt.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional

import numpy as np

from ._common import CancelledCallback, ProgressCallback, Reporter
from .accumulation import flow_accumulation
from .d8 import flow_direction
from .fill import DEFAULT_EPSILON, fill_depressions

__all__ = ["TerrainAnalysis", "analyse_dem"]


@dataclass(frozen=True)
class TerrainAnalysis:
    """Everything :func:`analyse_dem` derives from a DEM.

    Attributes:
        filled: ``float32`` conditioned surface, NaN at nodata.
        depression_mask: Boolean, ``True`` where conditioning raised the
            surface.
        direction: ``uint8`` D8 codes.
        accumulation: ``float64`` inclusive upstream cell count (or weighted
            total), NaN at nodata.
        nodata_mask: Boolean, ``True`` where there is no data, or ``None`` if
            the DEM has none.
        epsilon: The fill increment used, in metres.
    """

    filled: np.ndarray
    depression_mask: np.ndarray
    direction: np.ndarray
    accumulation: np.ndarray
    nodata_mask: Optional[np.ndarray]
    epsilon: float


def analyse_dem(
    dem,
    cellsize_x: float = 1.0,
    cellsize_y: Optional[float] = None,
    nodata: Optional[float] = None,
    nodata_mask=None,
    epsilon: float = DEFAULT_EPSILON,
    include_self: bool = True,
    progress: Optional[ProgressCallback] = None,
    is_cancelled: Optional[CancelledCallback] = None,
) -> TerrainAnalysis:
    """Fill, route and accumulate a DEM in one pass.

    Arguments carry the meanings they have in
    :func:`qdrainage.terrain.fill.fill_depressions`,
    :func:`qdrainage.terrain.d8.flow_direction` and
    :func:`qdrainage.terrain.accumulation.flow_accumulation`.

    Progress is split roughly in proportion to the cost of the three stages:
    the priority flood dominates.

    Returns:
        A :class:`TerrainAnalysis`.

    Raises:
        TerrainCancelledError: If ``is_cancelled`` returned ``True`` at any
            stage. Nothing partial is returned.
    """
    reporter = Reporter(progress, is_cancelled)

    fill_progress, cancel = reporter.sub(0.0, 0.6).as_callbacks()
    filled = fill_depressions(
        dem,
        nodata=nodata,
        nodata_mask=nodata_mask,
        epsilon=epsilon,
        progress=fill_progress,
        is_cancelled=cancel,
    )

    voids = np.isnan(filled.filled)
    if not bool(voids.any()):
        voids = None

    direction_progress, cancel = reporter.sub(0.6, 0.15).as_callbacks()
    direction = flow_direction(
        filled.filled,
        cellsize_x=cellsize_x,
        cellsize_y=cellsize_y,
        nodata_mask=voids,
        progress=direction_progress,
        is_cancelled=cancel,
    )

    accumulation_progress, cancel = reporter.sub(0.75, 0.25).as_callbacks()
    accumulated = flow_accumulation(
        direction,
        nodata_mask=voids,
        include_self=include_self,
        progress=accumulation_progress,
        is_cancelled=cancel,
    )

    return TerrainAnalysis(
        filled=filled.filled,
        depression_mask=filled.depression_mask,
        direction=direction,
        accumulation=accumulated,
        nodata_mask=voids,
        epsilon=filled.epsilon,
    )
