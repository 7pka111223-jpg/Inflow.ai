"""Run results, in long format.

A **run** is every catchment crossed with a set of return periods, computed
under one :class:`~qdrainage.hydrology.scenario.Scenario`. Runs are versioned
and never overwritten, so a :class:`RunResult` carries the whole scenario and
its fingerprint, not a reference that could later be edited underneath it.

Everything is **long format**, matching the GeoPackage tables one for one:

* one :class:`CatchmentEventResult` per (catchment, return period);
* one :class:`HydrographRow` per (run, catchment, return period, timestep) --
  ``(run_id, catchment_id, return_period_yr, t_seconds, q_cumecs)``.

Wide-format pivots are a presentation concern and belong in the GUI, not here.

Imports: :mod:`errors`, :mod:`catchment`, :mod:`hydrographs`, :mod:`idf`,
:mod:`losses`, :mod:`scenario`, :mod:`tc`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

import datetime
import uuid
from dataclasses import dataclass, field
from typing import Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .catchment import Catchment
from .errors import DataFormatError, InvalidParameterError, RunCancelledError
from .hydrographs import Hydrograph, HydrographBasis
from .idf import IDFCurve
from .losses import AMCCondition, IaFormulation, incremental_excess
from .rational import modified_rational_hydrograph, rational_peak_flow
from .scenario import (
    FINGERPRINT_FIELDS,
    DesignEvent,
    HydrographMethod,
    Scenario,
    build_storm_profile,
    total_rainfall_depth_mm,
)
from .scs import scs_hydrograph, select_timestep_min
from .tc import TcMethod, time_of_concentration

__all__ = [
    "HydrographRow",
    "CatchmentEventResult",
    "RunResult",
    "RunComparisonRow",
    "ProgressCallback",
    "CancelledCallback",
    "new_run_id",
    "run_scenario",
    "compute_catchment_event",
    "hydrograph_to_rows",
    "rows_to_hydrograph",
    "compare_runs",
]

ProgressCallback = Callable[[float, str], None]
"""Progress reporter: ``(fraction_complete_0_to_1, untranslated_message)``.

Lets a QGIS ``QgsTask`` or ``QgsProcessingFeedback`` drive a progress bar
without this package importing QGIS.
"""

CancelledCallback = Callable[[], bool]
"""Cancellation probe: returns ``True`` when the caller wants the run stopped.

Polled between catchments and between events; a cancelled run raises rather
than returning a half-populated :class:`RunResult`.
"""


@dataclass(frozen=True)
class HydrographRow:
    """One ordinate of one hydrograph, in long format.

    Maps directly onto a row of the GeoPackage ``hydrographs`` table.
    """

    run_id: str
    """Identifier of the run that produced this ordinate."""

    catchment_id: str
    """Catchment the ordinate belongs to."""

    return_period_yr: float
    """Return period of the design event, years."""

    t_seconds: float
    """Time from the start of the storm, seconds."""

    q_cumecs: float
    """Discharge at that time, cubic metres per second."""


@dataclass(frozen=True)
class CatchmentEventResult:
    """The scalar results for one catchment under one design event.

    Every assumption that moved a number is repeated here rather than left
    implicit in the scenario, so a single row of the results table is
    self-explaining and a CSV export is self-contained.
    """

    run_id: str
    """Identifier of the run."""

    catchment_id: str
    """Catchment identifier."""

    catchment_name: str
    """Catchment label at run time; snapshotted, since the user may rename it."""

    return_period_yr: float
    """Return period, years."""

    duration_min: float
    """Storm duration used, minutes (equals Tc for the Rational method)."""

    method: HydrographMethod
    """Peak-flow / hydrograph method used."""

    area_m2: float
    """Contributing area, square metres."""

    peak_cumecs: float
    """Peak discharge, cubic metres per second."""

    # --- time of concentration -------------------------------------------
    tc_minutes: float
    """Time of concentration used, minutes, after the floor."""

    tc_method: TcMethod
    """Method that produced :attr:`tc_minutes`."""

    tc_raw_minutes: float
    """Tc before the floor was applied, minutes."""

    tc_floored: bool
    """``True`` when the minimum-Tc floor clamped the value. Displayed as a flag
    in the results table; never swallowed."""

    tc_by_method: Mapping[TcMethod, Optional[float]] = field(default_factory=dict)
    """Every method's unclamped Tc in minutes, for the side-by-side display."""

    # --- rainfall ---------------------------------------------------------
    rainfall_depth_mm: Optional[float] = None
    """Total design-storm depth, millimetres, uplift applied."""

    intensity_mm_per_hr: Optional[float] = None
    """Design intensity, millimetres per hour, uplift applied (Rational)."""

    climate_uplift: float = 1.0
    """Uplift multiplier applied, dimensionless."""

    idf_name: str = ""
    """Label of the IDF curve used."""

    # --- losses / runoff --------------------------------------------------
    runoff_coefficient: Optional[float] = None
    """Rational ``C`` used, dimensionless; ``None`` for SCS runs."""

    curve_number_input: Optional[float] = None
    """The catchment's stored AMC II curve number, dimensionless."""

    curve_number_used: Optional[float] = None
    """The curve number actually used after any AMC conversion, dimensionless."""

    ia_formulation: Optional[IaFormulation] = None
    """Initial-abstraction formulation in force; ``None`` for Rational runs."""

    amc: Optional[AMCCondition] = None
    """Antecedent moisture condition recorded; ``None`` for Rational runs."""

    amc_conversion_applied: Optional[bool] = None
    """Whether the AMC conversion actually changed the curve number."""

    runoff_depth_mm: Optional[float] = None
    """Direct runoff depth, millimetres; ``None`` for Rational runs."""

    # --- hydrograph -------------------------------------------------------
    runoff_volume_m3: Optional[float] = None
    """Volume under the hydrograph, cubic metres."""

    time_to_peak_s: Optional[float] = None
    """Time of the hydrograph peak, seconds from the start of the storm."""

    timestep_s: Optional[float] = None
    """Hydrograph timestep, seconds."""

    peak_rate_factor: Optional[float] = None
    """SCS peak rate factor used, dimensionless; ``None`` for Rational runs."""

    hydrograph_basis: Optional[HydrographBasis] = None
    """How the hydrograph was produced."""

    hydrograph_is_approximate: bool = False
    """``True`` for the Modified Rational trapezoid.

    Mirrors :attr:`~qdrainage.hydrology.hydrographs.Hydrograph.is_approximate`
    so the results table can flag the row without loading the ordinates.
    """

    warnings: Tuple[str, ...] = ()
    """Untranslated diagnostics accumulated while computing this row."""


@dataclass(frozen=True)
class RunResult:
    """One complete run: all catchments x a set of return periods.

    Immutable and self-contained. A new run gets a new :attr:`run_id`; nothing
    ever edits an existing one.
    """

    run_id: str
    """Identifier of this run, unique within the model."""

    scenario: Scenario
    """The full scenario snapshot used, not a reference to a mutable record."""

    scenario_fingerprint: str
    """:meth:`~qdrainage.hydrology.scenario.Scenario.fingerprint` at run time.

    Two runs with the same fingerprint used the same assumptions; the results
    panel compares on this rather than on the scenario name.
    """

    created_at_utc: str
    """ISO-8601 UTC timestamp of the run."""

    return_periods_yr: Tuple[float, ...]
    """Return periods computed, years, ascending."""

    catchment_ids: Tuple[str, ...]
    """Catchments computed, in input order."""

    events: Tuple[DesignEvent, ...] = ()
    """The design events, one per return period, including their uplift."""

    idf_name: str = ""
    """Label of the IDF curve used."""

    catchment_results: Tuple[CatchmentEventResult, ...] = ()
    """Long format: one entry per (catchment, return period)."""

    hydrograph_rows: Tuple[HydrographRow, ...] = ()
    """Long format: one entry per (catchment, return period, timestep)."""

    warnings: Tuple[str, ...] = ()
    """Run-level untranslated diagnostics."""

    def result_for(
        self, catchment_id: str, return_period_yr: float
    ) -> CatchmentEventResult:
        """Look up one scalar result.

        Args:
            catchment_id: Catchment identifier.
            return_period_yr: Return period, years.

        Returns:
            The matching :class:`CatchmentEventResult`.

        Raises:
            KeyError: If the run holds no such combination.
        """
        for result in self.catchment_results:
            if result.catchment_id == catchment_id and result.return_period_yr == return_period_yr:
                return result
        raise KeyError((catchment_id, return_period_yr))

    def hydrograph(self, catchment_id: str, return_period_yr: float) -> Hydrograph:
        """Rebuild one hydrograph from the long-format rows.

        Args:
            catchment_id: Catchment identifier.
            return_period_yr: Return period, years.

        Returns:
            A :class:`~qdrainage.hydrology.hydrographs.Hydrograph` in m3/s on a
            uniform timestep in seconds.

        Raises:
            KeyError: If the run holds no rows for that combination.
        """
        rows = [
            row
            for row in self.hydrograph_rows
            if row.catchment_id == catchment_id and row.return_period_yr == return_period_yr
        ]
        if not rows:
            raise KeyError((catchment_id, return_period_yr))

        basis = HydrographBasis.CONVOLVED
        try:
            scalar_result = self.result_for(catchment_id, return_period_yr)
            if scalar_result.hydrograph_basis is not None:
                basis = scalar_result.hydrograph_basis
        except KeyError:
            pass

        return rows_to_hydrograph(rows, basis=basis)

    def peak_flows_cumecs(self) -> Mapping[Tuple[str, float], float]:
        """Every peak in the run.

        Returns:
            A mapping of ``(catchment_id, return_period_yr)`` to peak discharge
            in cubic metres per second.
        """
        return {
            (result.catchment_id, result.return_period_yr): result.peak_cumecs
            for result in self.catchment_results
        }

    def total_peak_cumecs(self, return_period_yr: float) -> float:
        """Sum of catchment peaks for one return period.

        A naive sum with no time alignment -- an upper bound, not a routed
        total. Use
        :func:`~qdrainage.hydrology.hydrographs.superpose` on the hydrographs
        when the timing matters.

        Args:
            return_period_yr: Return period, years.

        Returns:
            Sum of peak discharges in cubic metres per second.
        """
        return sum(
            result.peak_cumecs
            for result in self.catchment_results
            if result.return_period_yr == return_period_yr
        )


@dataclass(frozen=True)
class RunComparisonRow:
    """One row of a side-by-side comparison of two runs."""

    catchment_id: str
    """Catchment identifier present in both runs."""

    return_period_yr: float
    """Return period, years."""

    baseline_peak_cumecs: float
    """Peak from the baseline run, cubic metres per second."""

    comparison_peak_cumecs: float
    """Peak from the comparison run, cubic metres per second."""

    delta_cumecs: float
    """``comparison - baseline``, cubic metres per second."""

    delta_percent: float
    """``100 * delta / baseline``, percent; ``0`` when the baseline peak is 0."""

    differing_assumptions: Tuple[str, ...] = ()
    """Untranslated names of the scenario fields that differ between the runs,
    e.g. ``("peak_rate_factor", "default_climate_uplift")``."""


def new_run_id() -> str:
    """Mint a run identifier.

    Returns:
        A short, unique, sortable string (UTC timestamp plus a random suffix).
        Runs are never overwritten, so this must not collide.
    """
    timestamp = datetime.datetime.now(datetime.timezone.utc).strftime("%Y%m%dT%H%M%S%f")
    suffix = uuid.uuid4().hex[:8]
    return "run-{0}-{1}".format(timestamp, suffix)


def run_scenario(
    catchments: Sequence[Catchment],
    scenario: Scenario,
    idf: IDFCurve,
    events: Sequence[DesignEvent],
    run_id: Optional[str] = None,
    store_hydrographs: bool = True,
    progress: Optional[ProgressCallback] = None,
    is_cancelled: Optional[CancelledCallback] = None,
) -> RunResult:
    """Compute a whole run: every catchment crossed with every design event.

    This is the single entry point the Processing algorithms and the dock widget
    call; neither reimplements the loop.

    Args:
        catchments: Catchments to compute, each with the parameters the
            scenario's method requires.
        scenario: Every modelling choice, snapshotted into the result.
        idf: Rainfall source, no uplift baked in.
        events: Design events, normally one per return period.
        run_id: Identifier for the run; ``None`` mints one via
            :func:`new_run_id`.
        store_hydrographs: When ``False`` only
            :attr:`RunResult.catchment_results` is populated, which is what a
            peak-flow-only Processing algorithm wants.
        progress: Optional progress reporter, called with a fraction 0-1.
        is_cancelled: Optional cancellation probe, polled between catchments.

    Returns:
        A :class:`RunResult` in long format.

    Raises:
        InsufficientDataError: If a catchment is missing a parameter the
            scenario's method needs; the message names the catchment and field.
        IDFRangeError: If a required duration or return period is outside the
            IDF's coverage.
        RunCancelledError: If ``is_cancelled`` returned ``True`` -- a cancelled
            run never returns partial results.
    """
    resolved_run_id = run_id if run_id is not None else new_run_id()

    catchment_results: List[CatchmentEventResult] = []
    hydrograph_rows: List[HydrographRow] = []

    total_cells = max(len(catchments) * len(events), 1)
    completed_cells = 0

    for catchment in catchments:
        if is_cancelled is not None and is_cancelled():
            raise RunCancelledError(
                "run_scenario: cancelled before catchment {0!r} was "
                "computed".format(catchment.id)
            )

        for event in events:
            result, hydrograph = compute_catchment_event(
                catchment, scenario, idf, event, resolved_run_id
            )
            catchment_results.append(result)
            if store_hydrographs and hydrograph is not None:
                hydrograph_rows.extend(
                    hydrograph_to_rows(
                        hydrograph, resolved_run_id, catchment.id, event.return_period_yr
                    )
                )

            completed_cells += 1
            if progress is not None:
                progress(
                    completed_cells / total_cells,
                    "computed catchment {0!r} @ {1!r} yr".format(
                        catchment.id, event.return_period_yr
                    ),
                )

    return_periods_yr = tuple(
        sorted({event.return_period_yr for event in events})
    )
    catchment_ids = tuple(catchment.id for catchment in catchments)

    return RunResult(
        run_id=resolved_run_id,
        scenario=scenario,
        scenario_fingerprint=scenario.fingerprint(),
        created_at_utc=datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z"),
        return_periods_yr=return_periods_yr,
        catchment_ids=catchment_ids,
        events=tuple(events),
        idf_name=idf.name,
        catchment_results=tuple(catchment_results),
        hydrograph_rows=tuple(hydrograph_rows),
        warnings=(),
    )


def compute_catchment_event(
    catchment: Catchment,
    scenario: Scenario,
    idf: IDFCurve,
    event: DesignEvent,
    run_id: str,
) -> Tuple[CatchmentEventResult, Optional[Hydrograph]]:
    """Compute one cell of the run grid.

    Dispatches on :attr:`~qdrainage.hydrology.scenario.Scenario.method` to the
    Rational, Modified Rational or SCS path, and records every assumption on the
    returned result.

    Args:
        catchment: The catchment.
        scenario: The scenario.
        idf: Rainfall source.
        event: The design event.
        run_id: Identifier stamped onto the result.

    Returns:
        ``(result, hydrograph)`` -- the scalar result and the hydrograph in
        m3/s, or ``None`` for
        :attr:`~qdrainage.hydrology.scenario.HydrographMethod.RATIONAL`, which
        produces a peak only.
    """
    catchment_name = catchment.name
    area_m2 = catchment.area_m2

    if scenario.method in (HydrographMethod.RATIONAL, HydrographMethod.MODIFIED_RATIONAL):
        # The Rational peak is defined at the storm duration equal to Tc (the
        # method's steady-state assumption -- see rational.py's module
        # docstring). The Modified Rational trapezoid instead needs an actual
        # storm duration D >= Tc to build its plateau; v1 deliberately does
        # not sweep a range of critical durations to find the worst case
        # (README: "v1 computes the durations the user asks for"), so that D
        # is exactly the design event's own duration_min.
        duration_override = (
            None
            if scenario.method == HydrographMethod.RATIONAL
            else event.duration_min
        )
        rational_result = rational_peak_flow(
            catchment, idf, event, scenario, duration_min=duration_override
        )
        tc_result = rational_result.tc_result
        tc_by_method = tc_result.by_method if tc_result is not None else {}

        hydrograph: Optional[Hydrograph] = None
        runoff_volume_m3: Optional[float] = None
        time_to_peak_s: Optional[float] = None
        hydrograph_basis: Optional[HydrographBasis] = None
        hydrograph_is_approximate = False
        timestep_s: Optional[float] = None

        if scenario.method == HydrographMethod.MODIFIED_RATIONAL:
            hydrograph = modified_rational_hydrograph(
                rational_result.peak_cumecs,
                rational_result.tc_minutes,
                duration_min=event.duration_min,
                catchment_id=catchment.id,
                return_period_yr=event.return_period_yr,
            )
            runoff_volume_m3 = hydrograph.volume_m3
            time_to_peak_s = hydrograph.time_to_peak_s
            hydrograph_basis = hydrograph.basis
            hydrograph_is_approximate = hydrograph.is_approximate
            timestep_s = hydrograph.timestep_s

        result = CatchmentEventResult(
            run_id=run_id,
            catchment_id=catchment.id,
            catchment_name=catchment_name,
            return_period_yr=event.return_period_yr,
            duration_min=rational_result.duration_min,
            method=scenario.method,
            area_m2=area_m2,
            peak_cumecs=rational_result.peak_cumecs,
            tc_minutes=rational_result.tc_minutes,
            tc_method=scenario.tc_method,
            tc_raw_minutes=(
                tc_result.raw_tc_minutes
                if tc_result is not None
                else rational_result.tc_minutes
            ),
            tc_floored=rational_result.tc_floored,
            tc_by_method=tc_by_method,
            rainfall_depth_mm=rational_result.intensity_mm_per_hr
            * rational_result.duration_min
            / 60.0,
            intensity_mm_per_hr=rational_result.intensity_mm_per_hr,
            climate_uplift=rational_result.climate_uplift,
            idf_name=idf.name,
            runoff_coefficient=rational_result.runoff_coefficient,
            runoff_volume_m3=runoff_volume_m3,
            time_to_peak_s=time_to_peak_s,
            timestep_s=timestep_s,
            hydrograph_basis=hydrograph_basis,
            hydrograph_is_approximate=hydrograph_is_approximate,
            warnings=rational_result.warnings,
        )
        return result, hydrograph

    if scenario.method == HydrographMethod.SCS_UNIT_HYDROGRAPH:
        catchment.require("cn")

        tc_result = time_of_concentration(
            method=scenario.tc_method,
            longest_flow_path_m=catchment.longest_flow_path_m,
            path_slope=catchment.path_slope,
            cn=catchment.cn,
            tr55_flow_path=catchment.tr55_flow_path,
            user_tc_minutes=catchment.tc_minutes,
            min_tc_minutes=scenario.min_tc_minutes,
        )
        tc_minutes = tc_result.tc_minutes

        timestep_min, timestep_overridden = select_timestep_min(
            tc_minutes, scenario.timestep_fraction, scenario.timestep_min
        )

        storm_profile = build_storm_profile(scenario, event, idf, timestep_min)
        total_depth_mm = total_rainfall_depth_mm(event, idf)
        cumulative_depths_mm = storm_profile.cumulative_depths_mm(total_depth_mm)

        excess = incremental_excess(
            cumulative_depths_mm,
            timestep_min,
            catchment.cn,
            scenario.ia_formulation,
            scenario.amc,
            scenario.apply_amc_conversion,
        )

        hydrograph = scs_hydrograph(
            area_m2,
            tc_minutes,
            excess,
            scenario.peak_rate_factor,
            catchment_id=catchment.id,
            return_period_yr=event.return_period_yr,
        )

        loss = excess.loss
        warnings = tuple(loss.warnings) + tuple(tc_result.notes)

        result = CatchmentEventResult(
            run_id=run_id,
            catchment_id=catchment.id,
            catchment_name=catchment_name,
            return_period_yr=event.return_period_yr,
            duration_min=event.duration_min,
            method=scenario.method,
            area_m2=area_m2,
            peak_cumecs=hydrograph.peak_cumecs,
            tc_minutes=tc_minutes,
            tc_method=scenario.tc_method,
            tc_raw_minutes=tc_result.raw_tc_minutes,
            tc_floored=tc_result.floored,
            tc_by_method=tc_result.by_method,
            rainfall_depth_mm=total_depth_mm,
            intensity_mm_per_hr=None,
            climate_uplift=event.climate_uplift,
            idf_name=idf.name,
            runoff_coefficient=None,
            curve_number_input=loss.cn_input,
            curve_number_used=loss.cn_used,
            ia_formulation=loss.ia_formulation,
            amc=loss.amc,
            amc_conversion_applied=loss.amc_conversion_applied,
            runoff_depth_mm=loss.runoff_depth_mm,
            runoff_volume_m3=hydrograph.volume_m3,
            time_to_peak_s=hydrograph.time_to_peak_s,
            timestep_s=timestep_min * 60.0,
            peak_rate_factor=scenario.peak_rate_factor,
            hydrograph_basis=hydrograph.basis,
            hydrograph_is_approximate=hydrograph.is_approximate,
            warnings=warnings,
        )
        return result, hydrograph

    raise InvalidParameterError(
        "compute_catchment_event: unrecognised HydrographMethod {0!r}".format(
            scenario.method
        )
    )


def hydrograph_to_rows(
    hydrograph: Hydrograph,
    run_id: str,
    catchment_id: str,
    return_period_yr: float,
) -> Tuple[HydrographRow, ...]:
    """Flatten a hydrograph into long-format rows.

    Args:
        hydrograph: The series, ordinates in m3/s.
        run_id: Run identifier.
        catchment_id: Catchment identifier.
        return_period_yr: Return period, years.

    Returns:
        One :class:`HydrographRow` per ordinate, ``t_seconds`` ascending.
    """
    return tuple(
        HydrographRow(
            run_id=run_id,
            catchment_id=catchment_id,
            return_period_yr=return_period_yr,
            t_seconds=t_seconds,
            q_cumecs=q_cumecs,
        )
        for t_seconds, q_cumecs in hydrograph.as_pairs()
    )


def rows_to_hydrograph(
    rows: Sequence[HydrographRow],
    basis: HydrographBasis = HydrographBasis.CONVOLVED,
) -> Hydrograph:
    """Rebuild a hydrograph from long-format rows.

    Args:
        rows: Rows for one (run, catchment, return period), any order.
        basis: Basis to stamp on the rebuilt series, since the rows do not carry
            it.

    Returns:
        A :class:`~qdrainage.hydrology.hydrographs.Hydrograph` in m3/s.

    Raises:
        DataFormatError: If the rows are not on a uniform timestep, are empty,
            or mix catchments or return periods.
    """
    if not rows:
        raise DataFormatError("rows_to_hydrograph: rows must not be empty")

    catchment_ids = {row.catchment_id for row in rows}
    if len(catchment_ids) != 1:
        raise DataFormatError(
            "rows_to_hydrograph: rows mix more than one catchment_id: "
            "{0}".format(sorted(catchment_ids))
        )
    return_periods = {row.return_period_yr for row in rows}
    if len(return_periods) != 1:
        raise DataFormatError(
            "rows_to_hydrograph: rows mix more than one return_period_yr: "
            "{0}".format(sorted(return_periods))
        )
    run_ids = {row.run_id for row in rows}
    if len(run_ids) != 1:
        raise DataFormatError(
            "rows_to_hydrograph: rows mix more than one run_id: "
            "{0}".format(sorted(run_ids))
        )

    sorted_rows = sorted(rows, key=lambda row: row.t_seconds)

    if len(sorted_rows) < 2:
        raise DataFormatError(
            "rows_to_hydrograph: need at least two rows to infer a "
            "uniform timestep, got {0}".format(len(sorted_rows))
        )

    times = [row.t_seconds for row in sorted_rows]
    timestep_s = times[1] - times[0]
    if timestep_s <= 0:
        raise DataFormatError(
            "rows_to_hydrograph: rows must have strictly increasing, "
            "distinct t_seconds values"
        )
    tolerance_s = 1e-6 * max(abs(timestep_s), 1.0)
    for i in range(2, len(times)):
        step = times[i] - times[i - 1]
        if abs(step - timestep_s) > tolerance_s:
            raise DataFormatError(
                "rows_to_hydrograph: rows are not on a uniform timestep; "
                "step {0!r} at index {1} does not match the leading step "
                "{2!r}".format(step, i, timestep_s)
            )

    return Hydrograph(
        timestep_s=timestep_s,
        ordinates_cumecs=tuple(row.q_cumecs for row in sorted_rows),
        basis=basis,
        start_time_s=times[0],
        catchment_id=sorted_rows[0].catchment_id,
        return_period_yr=sorted_rows[0].return_period_yr,
    )


def compare_runs(
    baseline: RunResult, comparison: RunResult
) -> Tuple[RunComparisonRow, ...]:
    """Compare two runs peak by peak.

    Args:
        baseline: The reference run.
        comparison: The run being assessed against it.

    Returns:
        One :class:`RunComparisonRow` per (catchment, return period) present in
        **both** runs, ordered by catchment then return period, each naming the
        scenario fields that differ.
    """
    baseline_by_key: Dict[Tuple[str, float], CatchmentEventResult] = {
        (result.catchment_id, result.return_period_yr): result
        for result in baseline.catchment_results
    }
    comparison_by_key: Dict[Tuple[str, float], CatchmentEventResult] = {
        (result.catchment_id, result.return_period_yr): result
        for result in comparison.catchment_results
    }

    common_keys = sorted(
        set(baseline_by_key) & set(comparison_by_key),
        key=lambda key: (key[0], key[1]),
    )

    differing_assumptions = tuple(
        field_name
        for field_name in FINGERPRINT_FIELDS
        if getattr(baseline.scenario, field_name) != getattr(comparison.scenario, field_name)
    )

    rows: List[RunComparisonRow] = []
    for key in common_keys:
        baseline_result = baseline_by_key[key]
        comparison_result = comparison_by_key[key]
        delta_cumecs = comparison_result.peak_cumecs - baseline_result.peak_cumecs
        if baseline_result.peak_cumecs == 0:
            delta_percent = 0.0
        else:
            delta_percent = 100.0 * delta_cumecs / baseline_result.peak_cumecs

        rows.append(
            RunComparisonRow(
                catchment_id=key[0],
                return_period_yr=key[1],
                baseline_peak_cumecs=baseline_result.peak_cumecs,
                comparison_peak_cumecs=comparison_result.peak_cumecs,
                delta_cumecs=delta_cumecs,
                delta_percent=delta_percent,
                differing_assumptions=differing_assumptions,
            )
        )

    return tuple(rows)
