"""Design events and scenarios -- the complete record of "what did we assume?".

Runs are versioned and never overwritten, and two scenarios get compared side by
side, so a :class:`Scenario` must capture **every choice that changes a number**:
the Tc method and its floor, the initial-abstraction formulation, the AMC state
and whether it is applied, the peak rate factor, the storm profile and its peak
position, the computational timestep, the climate uplift, and which IDF curve
was used. If a value can move a result, it belongs here -- and
:meth:`Scenario.fingerprint` hashes exactly that set, so a run can be shown to
be reproducible or shown to differ.

:class:`DesignEvent` is one storm: a return period, a duration, and a **climate
uplift multiplier**. Uplift is a first-class field here and is applied when the
design storm depth is computed; it is never baked into the IDF values, which
stay as published.

Imports: :mod:`errors`, :mod:`idf`, :mod:`losses`, :mod:`scs`, :mod:`storms`,
:mod:`tc`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .idf import IDFCurve
from .losses import AMCCondition, IaFormulation
from .scs import DEFAULT_PEAK_RATE_FACTOR, DEFAULT_TIMESTEP_FRACTION
from .storms import DEFAULT_PEAK_POSITION, StormProfile, StormProfileKind
from .tc import DEFAULT_MIN_TC_MINUTES, TcMethod

__all__ = [
    "NO_UPLIFT",
    "HydrographMethod",
    "DesignEvent",
    "Scenario",
    "make_design_events",
    "total_rainfall_depth_mm",
    "design_intensity_mm_per_hr",
    "build_storm_profile",
    "design_storm_depths_mm",
]

NO_UPLIFT = 1.0
"""Climate uplift multiplier meaning "no uplift", dimensionless."""


class HydrographMethod(str, Enum):
    """Which method a scenario uses to produce peaks and hydrographs.

    Serialises to its string value for the ``scenarios`` table.
    """

    RATIONAL = "rational"
    """Rational method: a peak flow only, no hydrograph."""

    MODIFIED_RATIONAL = "modified_rational"
    """Rational peak plus the trapezoidal shape approximation."""

    SCS_UNIT_HYDROGRAPH = "scs_unit_hydrograph"
    """SCS-CN losses convolved with the SCS dimensionless unit hydrograph."""


@dataclass(frozen=True)
class DesignEvent:
    """One design storm: return period, duration, and climate uplift."""

    return_period_yr: float
    """Return period, years."""

    duration_min: float
    """Storm duration, minutes.

    For the Rational method the duration defaults to Tc and is therefore
    catchment-specific; leave this at the scenario's nominal duration and let
    :mod:`qdrainage.hydrology.rational` override it per catchment.
    """

    climate_uplift: float = NO_UPLIFT
    """Multiplier applied to rainfall depth and intensity, dimensionless.

    1.0 = none, 1.2 = +20%. Applied when the design storm is built, **never**
    written into the IDF curve, so the same curve serves baseline and
    climate-adjusted runs and the uplift stays visible on the result.
    """

    name: str = ""
    """Human-readable label, e.g. "100-yr, 6 hr, +20%"; not translated."""

    @property
    def duration_hr(self) -> float:
        """Storm duration, hours."""
        raise NotImplementedError


@dataclass(frozen=True)
class Scenario:
    """Every modelling choice that changes a computed number.

    Immutable: editing a scenario in the GUI creates a new one with a new
    :attr:`id`, so a past run's assumptions can never be rewritten under it.
    """

    id: str
    """Stable identifier, unique within the model GeoPackage."""

    name: str
    """User-facing label; not translated."""

    method: HydrographMethod = HydrographMethod.SCS_UNIT_HYDROGRAPH
    """Peak-flow / hydrograph method."""

    # --- time of concentration -------------------------------------------
    tc_method: TcMethod = TcMethod.KIRPICH
    """Which Tc method is selected. Every method is still computed and shown."""

    min_tc_minutes: float = DEFAULT_MIN_TC_MINUTES
    """Minimum-Tc floor, minutes. Clamping is reported, never silent."""

    # --- SCS-CN losses ----------------------------------------------------
    ia_formulation: IaFormulation = IaFormulation.STANDARD_0_20
    """Initial-abstraction formulation. 0.2S is the default; 0.05S is a
    distinct formulation and is labelled as such on results."""

    amc: AMCCondition = AMCCondition.AMC_II
    """Antecedent moisture condition recorded for this scenario."""

    apply_amc_conversion: bool = False
    """Whether :attr:`amc` actually converts the curve number.

    **Defaults to off**: curve numbers are tabulated for AMC II and converting
    is an explicit choice.
    """

    peak_rate_factor: float = DEFAULT_PEAK_RATE_FACTOR
    """SCS peak rate factor, dimensionless. 484 is standard and editable."""

    # --- rainfall ---------------------------------------------------------
    idf_id: str = ""
    """Identifier of the IDF curve this scenario uses, as stored in the model."""

    storm_profile_kind: StormProfileKind = StormProfileKind.ALTERNATING_BLOCK
    """Which storm profile family to build."""

    peak_position: float = DEFAULT_PEAK_POSITION
    """Alternating-block peak position as a fraction of the duration,
    dimensionless 0-1. 0.5 = peak-centred."""

    user_profile_path: Optional[str] = None
    """Path to the user's mass-curve CSV, when
    :attr:`storm_profile_kind` is
    :attr:`~qdrainage.hydrology.storms.StormProfileKind.USER_CSV`."""

    default_climate_uplift: float = NO_UPLIFT
    """Uplift multiplier the UI seeds new events with, dimensionless.

    The authoritative value for any calculation is
    :attr:`DesignEvent.climate_uplift`; this field exists so the scenario's
    fingerprint and the assumptions strip show the uplift the user configured.
    """

    # --- computation ------------------------------------------------------
    timestep_min: Optional[float] = None
    """Computational timestep ``D``, minutes. ``None`` auto-selects per
    catchment as ``<= timestep_fraction * Tc``."""

    timestep_fraction: float = DEFAULT_TIMESTEP_FRACTION
    """Maximum ``D / Tc`` used by auto-selection, dimensionless (0.133)."""

    # --- provenance -------------------------------------------------------
    created_at_utc: str = ""
    """ISO-8601 UTC timestamp of creation; informational, excluded from the
    fingerprint."""

    notes: str = ""
    """Free text from the user; informational, excluded from the fingerprint."""

    extras: Mapping[str, Any] = field(default_factory=dict)
    """Forward-compatibility slot for values a later version adds.

    **Included** in the fingerprint: anything here is assumed to change numbers.
    """

    def fingerprint(self) -> str:
        """Stable hash over every numeric-affecting field.

        Covers :attr:`method`, the Tc method and floor, the Ia formulation, the
        AMC state and whether it is applied, the peak rate factor, the IDF id,
        the storm profile kind, peak position and user profile path, the default
        uplift, the timestep and timestep fraction, and :attr:`extras`. Excludes
        :attr:`id`, :attr:`name`, :attr:`created_at_utc` and :attr:`notes`.

        Returns:
            A short lowercase hex digest, stable across processes and Python
            versions (hashed from a canonical sorted representation, not from
            :func:`hash`), so two scenarios that differ only in name compare
            equal and a run can be matched to its assumptions.
        """
        raise NotImplementedError

    def to_dict(self) -> Dict[str, Any]:
        """Flat, JSON-serialisable representation for the GeoPackage.

        Returns:
            A mapping of field name to primitive value; enums become their
            string values, ``None`` stays ``None``. Units are unchanged --
            minutes stay minutes.
        """
        raise NotImplementedError

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "Scenario":
        """Rebuild a scenario from :meth:`to_dict` output.

        Args:
            data: Mapping produced by :meth:`to_dict`, or read from the
                ``scenarios`` table.

        Returns:
            The reconstructed :class:`Scenario`.

        Raises:
            DataFormatError: If a required key is missing or an enum value is
                unrecognised -- an unknown value is never coerced to a default,
                because that would silently change results.
        """
        raise NotImplementedError

    def describe(self) -> Tuple[str, ...]:
        """One-line assumption strings for the UI's assumptions strip.

        Returns:
            Untranslated lines such as ``"Tc: kirpich (floor 5 min)"``,
            ``"Ia = 0.20 S"``, ``"AMC II (no conversion)"``, ``"PRF 484"``,
            ``"uplift x1.00"``. The GUI wraps each in ``tr()``.
        """
        raise NotImplementedError

    def validate(self) -> None:
        """Check every field against its valid range.

        Checks: ``min_tc_minutes >= 0``; ``peak_rate_factor > 0``;
        ``0 <= peak_position <= 1``; ``default_climate_uplift > 0``;
        ``timestep_min`` positive when set; ``0 < timestep_fraction <= 1``;
        a ``user_profile_path`` present when the profile kind is USER_CSV.

        Raises:
            InvalidParameterError: On the first field that fails.
        """
        raise NotImplementedError


def make_design_events(
    return_periods_yr: Sequence[float],
    duration_min: float,
    climate_uplift: float = NO_UPLIFT,
) -> Tuple[DesignEvent, ...]:
    """Build the set of events for a run.

    A run is every catchment crossed with a set of return periods, so this is
    how the run's event axis is constructed.

    Args:
        return_periods_yr: Return periods, years.
        duration_min: Storm duration, minutes, shared by every event.
        climate_uplift: Uplift multiplier applied to every event, dimensionless.

    Returns:
        One :class:`DesignEvent` per return period, in input order.

    Raises:
        InvalidParameterError: If the sequence is empty, a return period is not
            positive, or the uplift is not positive.
    """
    raise NotImplementedError


def total_rainfall_depth_mm(
    event: DesignEvent, idf: IDFCurve, duration_min: Optional[float] = None
) -> float:
    """Design storm depth, uplift applied.

    ``depth = idf.depth_mm(duration, T) * event.climate_uplift``.

    Args:
        event: The design event supplying the return period and the uplift.
        idf: Rainfall source, holding published values with no uplift.
        duration_min: Override for the event's duration, minutes -- used by the
            Rational method, whose duration is Tc and therefore per-catchment.

    Returns:
        Total rainfall depth in millimetres, with uplift applied.

    Raises:
        IDFRangeError: If the duration or return period is outside the curve.
    """
    raise NotImplementedError


def design_intensity_mm_per_hr(
    event: DesignEvent, idf: IDFCurve, duration_min: Optional[float] = None
) -> float:
    """Design rainfall intensity, uplift applied.

    Args:
        event: The design event supplying the return period and the uplift.
        idf: Rainfall source, with no uplift baked in.
        duration_min: Override for the event's duration, minutes (the Rational
            method passes Tc here).

    Returns:
        Rainfall intensity in millimetres per hour, with uplift applied. This is
        the ``i`` of ``Q = 0.00278 C i A``.

    Raises:
        IDFRangeError: If the duration or return period is outside the curve.
    """
    raise NotImplementedError


def build_storm_profile(
    scenario: Scenario, event: DesignEvent, idf: IDFCurve, timestep_min: float
) -> StormProfile:
    """Build the storm profile a scenario calls for.

    Dispatches on :attr:`Scenario.storm_profile_kind` to the matching generator
    in :mod:`qdrainage.hydrology.storms`, passing
    :attr:`Scenario.peak_position` for alternating block and
    :attr:`Scenario.user_profile_path` for the CSV kind.

    Args:
        scenario: Supplies the profile kind and its parameters.
        event: Supplies the duration and return period; its uplift is **not**
            applied here, because the profile is dimensionless.
        idf: Rainfall source, needed only by the alternating-block kind.
        timestep_min: Profile timestep, minutes -- normally the computational
            timestep ``D`` chosen from the catchment's Tc.

    Returns:
        A :class:`~qdrainage.hydrology.storms.StormProfile` whose fractions sum
        to 1.

    Raises:
        InvalidParameterError: If the scenario's profile configuration is
            incomplete (e.g. USER_CSV with no path).
    """
    raise NotImplementedError


def design_storm_depths_mm(
    scenario: Scenario, event: DesignEvent, idf: IDFCurve, timestep_min: float
) -> Tuple[float, ...]:
    """Incremental design-storm depths, ready for the loss model.

    Combines :func:`build_storm_profile` with :func:`total_rainfall_depth_mm`,
    which is where the climate uplift enters.

    Args:
        scenario: Supplies the profile configuration.
        event: Supplies return period, duration and uplift.
        idf: Rainfall source.
        timestep_min: Timestep, minutes.

    Returns:
        Incremental rainfall depths in millimetres, one per timestep, summing to
        the uplifted total depth.
    """
    raise NotImplementedError
