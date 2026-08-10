"""Per-control inflow: connectivity + superposition (task 6.1).

A stormwater control's **inflow** is the time-aligned sum of every
catchment's hydrograph that a ``connections`` row points at it -- nothing
more. v1 does not route that sum through the control (no level-pool/Puls
routing, no orifice/weir outlet hydraulics -- see
:mod:`qdrainage.hydrology.storage`'s module docstring for the v2 seam), so
the number this module produces is the control's **inflow only**, and every
caller of it (the Controls tab, in particular) must say so rather than
imply attenuation happened.

This module owns exactly one thing :mod:`qdrainage.hydrology.results` and
:mod:`qdrainage.hydrology.hydrographs` cannot do without importing SQLite:
turning ``connections``/``sw_controls`` rows (:mod:`qdrainage.model.gpkg`)
into the set of catchment hydrographs feeding one control, then handing
that set to :func:`~qdrainage.hydrology.hydrographs.superpose`, which
already does the time alignment and zero-padding -- this module does not
reimplement any of that summation.

A catchment can be connected to a control without the selected run having
computed a hydrograph for it: a :attr:`~qdrainage.hydrology.scenario.HydrographMethod.RATIONAL`
run stores a peak only (see :meth:`~qdrainage.hydrology.results.RunResult.hydrograph`'s
``KeyError``), and a catchment can be connected after a run has already been
saved. :func:`compute_control_inflow` never raises for that case -- it
drops the catchment from the sum and reports its id on
:attr:`ControlInflow.missing_catchment_ids` instead, so a partial
connectivity graph degrades to "these catchments are not represented in
this total" rather than a crash. It *does* raise when a control has no
catchments connected at all, or when every connected catchment is missing a
hydrograph for the requested return period -- there is no meaningful
"inflow" to report in either case.

Standard library only, plus :mod:`qdrainage.hydrology` and this package's
own :mod:`~qdrainage.model.gpkg`. No QGIS, no Qt, no NumPy -- exercised
directly against a real :class:`~qdrainage.model.gpkg.ModelGeoPackage` with
no QGIS installed, like :mod:`qdrainage.model.run_orchestration`.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Tuple

from ..hydrology.errors import InsufficientDataError
from ..hydrology.hydrographs import Hydrograph, superpose
from ..hydrology.results import RunResult
from .gpkg import ModelGeoPackage

__all__ = ["ControlInflow", "compute_control_inflow"]


@dataclass(frozen=True)
class ControlInflow:
    """The superposed inflow at one stormwater control, for one return period.

    **Inflow only** -- see the module docstring. Nothing here is a routed or
    attenuated result.
    """

    control_id: str
    """The control's id."""

    return_period_yr: float
    """Return period this inflow was computed for, years."""

    catchment_ids: Tuple[str, ...]
    """Catchments actually included in :attr:`hydrograph`, in connection order."""

    missing_catchment_ids: Tuple[str, ...]
    """Catchments connected to the control but with no hydrograph in this
    run for :attr:`return_period_yr` (typically a Rational-method run, which
    stores a peak only) -- excluded from :attr:`hydrograph`, not silently
    treated as zero."""

    hydrograph: Hydrograph
    """The time-aligned sum of every included catchment's hydrograph, basis
    :attr:`~qdrainage.hydrology.hydrographs.HydrographBasis.SUPERPOSED`."""

    peak_cumecs: float
    """Peak of :attr:`hydrograph`, cubic metres per second."""

    volume_m3: float
    """Volume under :attr:`hydrograph`, cubic metres."""


def compute_control_inflow(
    model: ModelGeoPackage,
    run_result: RunResult,
    control_id: str,
    return_period_yr: float,
) -> ControlInflow:
    """Superpose every connected catchment's inflow hydrograph at one control.

    Args:
        model: The open model, read for ``connections``/``sw_controls`` only
            -- the run's numbers themselves come from ``run_result``, never
            re-read from ``model``, so this always reflects the run the
            caller selected rather than whichever run was most recently
            saved.
        run_result: A run already computed for this model, as returned by
            :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run_result` or
            :func:`~qdrainage.model.run_orchestration.run_and_save`.
        control_id: The control's id.
        return_period_yr: Which of ``run_result``'s return periods to sum.

    Returns:
        A :class:`ControlInflow`.

    Raises:
        InsufficientDataError: If no catchment is connected to
            ``control_id``, or every connected catchment has no hydrograph
            in ``run_result`` for ``return_period_yr``.
    """
    connected_catchment_ids = model.catchment_ids_feeding_control(control_id)
    if not connected_catchment_ids:
        raise InsufficientDataError(
            "compute_control_inflow: no catchment is connected to control "
            "{0!r} -- link at least one catchment before computing its "
            "inflow".format(control_id)
        )

    included_ids = []
    missing_ids = []
    hydrographs = []
    for catchment_id in connected_catchment_ids:
        try:
            hydrographs.append(run_result.hydrograph(catchment_id, return_period_yr))
        except KeyError:
            missing_ids.append(catchment_id)
        else:
            included_ids.append(catchment_id)

    if not hydrographs:
        raise InsufficientDataError(
            "compute_control_inflow: none of the catchments connected to "
            "control {0!r} ({1}) has a hydrograph for {2!r} yr in run "
            "{3!r} -- this is expected for a Rational-method run, which "
            "stores a peak flow only, not a hydrograph; the Modified "
            "Rational or SCS unit hydrograph methods are needed to "
            "superpose inflow at a control".format(
                control_id, connected_catchment_ids, return_period_yr, run_result.run_id
            )
        )

    combined = superpose(hydrographs, label=control_id)

    return ControlInflow(
        control_id=control_id,
        return_period_yr=return_period_yr,
        catchment_ids=tuple(included_ids),
        missing_catchment_ids=tuple(missing_ids),
        hydrograph=combined,
        peak_cumecs=combined.peak_cumecs,
        volume_m3=combined.volume_m3,
    )
