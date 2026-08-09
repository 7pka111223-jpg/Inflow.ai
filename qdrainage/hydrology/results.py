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

from dataclasses import dataclass, field
from typing import Callable, Mapping, Optional, Sequence, Tuple

from .catchment import Catchment
from .hydrographs import Hydrograph, HydrographBasis
from .idf import IDFCurve
from .losses import AMCCondition, IaFormulation
from .scenario import DesignEvent, HydrographMethod, Scenario
from .tc import TcMethod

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
        raise NotImplementedError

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
        raise NotImplementedError

    def peak_flows_cumecs(self) -> Mapping[Tuple[str, float], float]:
        """Every peak in the run.

        Returns:
            A mapping of ``(catchment_id, return_period_yr)`` to peak discharge
            in cubic metres per second.
        """
        raise NotImplementedError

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
        raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError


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
    raise NotImplementedError
