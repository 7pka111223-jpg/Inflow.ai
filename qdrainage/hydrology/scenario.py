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

import hashlib
import json
from dataclasses import dataclass, field, fields as dataclass_fields
from enum import Enum
from typing import Any, Dict, Mapping, Optional, Sequence, Tuple

from .errors import DataFormatError, InvalidParameterError
from .idf import IDFCurve
from .losses import AMCCondition, IaFormulation, ia_ratio
from .scs import DEFAULT_PEAK_RATE_FACTOR, DEFAULT_TIMESTEP_FRACTION
from .storms import (
    SCS_CURVE_KINDS,
    DEFAULT_PEAK_POSITION,
    StormProfile,
    StormProfileKind,
    alternating_block_profile,
    profile_from_csv,
    scs_type_curve_profile,
    uniform_profile,
)
from .tc import AUTO_TC_AREA_THRESHOLD_KM2, DEFAULT_MIN_TC_MINUTES, TcMethod
from .units import minutes_to_hours

__all__ = [
    "NO_UPLIFT",
    "FINGERPRINT_FIELDS",
    "HydrographMethod",
    "DesignEvent",
    "Scenario",
    "make_design_events",
    "total_rainfall_depth_mm",
    "design_intensity_mm_per_hr",
    "build_storm_profile",
    "design_storm_depths_mm",
]

FINGERPRINT_FIELDS: Tuple[str, ...] = (
    "method",
    "tc_method",
    "auto_tc_threshold_km2",
    "min_tc_minutes",
    "ia_formulation",
    "amc",
    "apply_amc_conversion",
    "peak_rate_factor",
    "idf_id",
    "storm_profile_kind",
    "peak_position",
    "user_profile_path",
    "default_climate_uplift",
    "timestep_min",
    "timestep_fraction",
    "extras",
)
"""The :class:`Scenario` fields :meth:`Scenario.fingerprint` hashes.

Exported so :func:`~qdrainage.hydrology.results.compare_runs` can name exactly
the same fields when reporting which assumptions differ between two runs, and
so a test can walk this list to assert every one of them moves the
fingerprint. ``id``, ``name``, ``created_at_utc`` and ``notes`` are
deliberately excluded -- they are provenance, not assumptions.
"""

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


def _canonical_repr(value: Any) -> str:
    """Deterministic, process- and hash-seed-independent text for one value.

    Used only by :meth:`Scenario.fingerprint`. Deliberately **not** built on
    :func:`hash` (salted per interpreter run by ``PYTHONHASHSEED``) or on
    :func:`repr` of a ``dict``/``set`` (insertion- or hash-order dependent);
    every container here is walked and its keys sorted explicitly instead.

    Floats are the one case that needs care beyond ``repr``: ``repr`` alone is
    already round-trip-stable and process-independent for a given float
    *value*, but ``-0.0`` and ``0.0`` are equal (``-0.0 == 0.0``) while their
    ``repr`` differs (``'-0.0'`` vs ``'0.0'``), which would let two scenarios
    that are numerically identical fingerprint differently. That case is
    normalised away below; integer-valued floats (``5.0``) are left as
    ``repr`` produces them (``'5.0'``), which is already consistent between
    processes.
    """
    if value is None:
        return "null"
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, Enum):
        return _canonical_repr(value.value)
    if isinstance(value, float):
        if value == 0.0:
            value = 0.0  # collapse -0.0 to 0.0 before repr()
        return repr(value)
    if isinstance(value, int):
        return repr(value)
    if isinstance(value, str):
        return json.dumps(value, sort_keys=True)
    if isinstance(value, Mapping):
        items = sorted(value.items(), key=lambda kv: str(kv[0]))
        return "{" + ",".join(
            "{0}:{1}".format(json.dumps(str(k), sort_keys=True), _canonical_repr(v))
            for k, v in items
        ) + "}"
    if isinstance(value, (list, tuple)):
        return "[" + ",".join(_canonical_repr(v) for v in value) + "]"
    return json.dumps(str(value), sort_keys=True)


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
        return minutes_to_hours(self.duration_min)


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
    """Which Tc method is selected. Every method is still computed and shown.

    :attr:`TcMethod.AUTO_BY_AREA` selects per catchment by area rather than
    naming one formula; the concrete method that ran is recorded on each
    catchment, never the word "auto".
    """

    auto_tc_threshold_km2: float = AUTO_TC_AREA_THRESHOLD_KM2
    """Area at which :attr:`TcMethod.AUTO_BY_AREA` switches to SCS lag, km2.

    Fingerprinted, because moving it moves every peak flow on catchments
    that straddle it. Ignored when :attr:`tc_method` is not AUTO_BY_AREA.
    """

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
        # Field participation: exactly FINGERPRINT_FIELDS, in that fixed
        # order -- see its docstring for why id/name/created_at_utc/notes are
        # excluded. _canonical_repr sorts every dict by key itself, so the
        # dict literal's own insertion order below is not load-bearing; the
        # explicit field list is what keeps this reproducible if a field is
        # ever reordered on the dataclass.
        payload = {
            field_name: getattr(self, field_name) for field_name in FINGERPRINT_FIELDS
        }
        canonical = _canonical_repr(payload)
        return hashlib.sha256(canonical.encode("utf-8")).hexdigest()

    def to_dict(self) -> Dict[str, Any]:
        """Flat, JSON-serialisable representation for the GeoPackage.

        Returns:
            A mapping of field name to primitive value; enums become their
            string values, ``None`` stays ``None``. Units are unchanged --
            minutes stay minutes.
        """
        result: Dict[str, Any] = {}
        for f in dataclass_fields(self):
            value = getattr(self, f.name)
            if isinstance(value, Enum):
                value = value.value
            elif f.name == "extras":
                value = dict(value)
            result[f.name] = value
        return result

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
        enum_fields: Dict[str, type] = {
            "method": HydrographMethod,
            "tc_method": TcMethod,
            "ia_formulation": IaFormulation,
            "amc": AMCCondition,
            "storm_profile_kind": StormProfileKind,
        }

        for required_field in ("id", "name"):
            if required_field not in data:
                raise DataFormatError(
                    "Scenario.from_dict: missing required key {0!r}".format(
                        required_field
                    )
                )

        kwargs: Dict[str, Any] = {}
        for f in dataclass_fields(cls):
            if f.name not in data:
                continue
            value = data[f.name]
            if f.name in enum_fields and value is not None:
                enum_cls = enum_fields[f.name]
                try:
                    value = enum_cls(value)
                except ValueError:
                    raise DataFormatError(
                        "Scenario.from_dict: unrecognised value {0!r} for "
                        "field {1!r}".format(value, f.name)
                    )
            elif f.name == "extras" and value is not None:
                value = dict(value)
            kwargs[f.name] = value

        try:
            return cls(**kwargs)
        except TypeError as exc:
            raise DataFormatError("Scenario.from_dict: {0}".format(exc))

    def describe(self) -> Tuple[str, ...]:
        """One-line assumption strings for the UI's assumptions strip.

        Returns:
            Untranslated lines such as ``"Tc: kirpich (floor 5 min)"``,
            ``"Ia = 0.20 S"``, ``"AMC II (no conversion)"``, ``"PRF 484"``,
            ``"uplift x1.00"``. The GUI wraps each in ``tr()``.
        """
        amc_labels = {
            AMCCondition.AMC_I: "AMC I",
            AMCCondition.AMC_II: "AMC II",
            AMCCondition.AMC_III: "AMC III",
        }
        conversion = "converted" if self.apply_amc_conversion else "no conversion"
        timestep_label = (
            "auto (<= {0:.3f} x Tc)".format(self.timestep_fraction)
            if self.timestep_min is None
            else "{0:g} min".format(self.timestep_min)
        )

        profile_label = self.storm_profile_kind.value
        if self.storm_profile_kind is StormProfileKind.ALTERNATING_BLOCK:
            profile_label += " (peak at {0:.2f} of duration)".format(
                self.peak_position
            )
        elif self.storm_profile_kind is StormProfileKind.USER_CSV:
            profile_label += " ({0})".format(self.user_profile_path or "no file set")

        lines = [
            # The calculation method leads, because it changes every number
            # produced while changing nothing else on screen. Omitting it was
            # a real defect: a user switching Rational to SCS saw an identical
            # assumptions strip beside completely different peak flows.
            "method: {0}".format(self.method.value),
            # An automatic Tc choice spells out its rule rather than showing
            # the bare word "auto". The strip exists so a reader can tell
            # which assumptions produced the numbers beside it, and "auto"
            # alone says nothing about which formula ran on which catchment.
            "Tc: {0} (floor {1:g} min)".format(
                (
                    "auto by area (Kirpich < {0:g} km2, SCS lag >= {0:g} km2)".format(
                        self.auto_tc_threshold_km2
                    )
                    if self.tc_method is TcMethod.AUTO_BY_AREA
                    else self.tc_method.value
                ),
                self.min_tc_minutes,
            ),
            "Ia = {0:.2f} S".format(ia_ratio(self.ia_formulation)),
            "{0} ({1})".format(amc_labels[self.amc], conversion),
            "PRF {0:g}".format(self.peak_rate_factor),
            "uplift x{0:.2f}".format(self.default_climate_uplift),
            "storm profile: {0}".format(profile_label),
            "timestep: {0}".format(timestep_label),
        ]
        if self.idf_id:
            lines.append("IDF: {0}".format(self.idf_id))
        return tuple(lines)

    def validate(self) -> None:
        """Check every field against its valid range.

        Checks: ``min_tc_minutes >= 0``; ``peak_rate_factor > 0``;
        ``0 <= peak_position <= 1``; ``default_climate_uplift > 0``;
        ``timestep_min`` positive when set; ``0 < timestep_fraction <= 1``;
        a ``user_profile_path`` present when the profile kind is USER_CSV.

        Raises:
            InvalidParameterError: On the first field that fails.
        """
        if self.min_tc_minutes < 0:
            raise InvalidParameterError(
                "Scenario.validate: min_tc_minutes must be non-negative, "
                "got {0!r}".format(self.min_tc_minutes)
            )
        if self.peak_rate_factor <= 0:
            raise InvalidParameterError(
                "Scenario.validate: peak_rate_factor must be positive, got "
                "{0!r}".format(self.peak_rate_factor)
            )
        if not (0.0 <= self.peak_position <= 1.0):
            raise InvalidParameterError(
                "Scenario.validate: peak_position must be between 0 and 1, "
                "got {0!r}".format(self.peak_position)
            )
        if self.default_climate_uplift <= 0:
            raise InvalidParameterError(
                "Scenario.validate: default_climate_uplift must be "
                "positive, got {0!r}".format(self.default_climate_uplift)
            )
        if self.timestep_min is not None and self.timestep_min <= 0:
            raise InvalidParameterError(
                "Scenario.validate: timestep_min must be positive when "
                "set, got {0!r}".format(self.timestep_min)
            )
        if not (0.0 < self.timestep_fraction <= 1.0):
            raise InvalidParameterError(
                "Scenario.validate: timestep_fraction must be between 0 "
                "(exclusive) and 1 (inclusive), got {0!r}".format(
                    self.timestep_fraction
                )
            )
        if self.storm_profile_kind == StormProfileKind.USER_CSV and not self.user_profile_path:
            raise InvalidParameterError(
                "Scenario.validate: storm_profile_kind is USER_CSV but "
                "user_profile_path is not set"
            )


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
    if len(return_periods_yr) == 0:
        raise InvalidParameterError(
            "make_design_events: return_periods_yr must not be empty"
        )
    if climate_uplift <= 0:
        raise InvalidParameterError(
            "make_design_events: climate_uplift must be positive, got "
            "{0!r}".format(climate_uplift)
        )
    for return_period_yr in return_periods_yr:
        if return_period_yr <= 0:
            raise InvalidParameterError(
                "make_design_events: return periods must be positive, got "
                "{0!r}".format(return_period_yr)
            )

    return tuple(
        DesignEvent(
            return_period_yr=return_period_yr,
            duration_min=duration_min,
            climate_uplift=climate_uplift,
            name=_design_event_name(return_period_yr, duration_min, climate_uplift),
        )
        for return_period_yr in return_periods_yr
    )


def _design_event_name(
    return_period_yr: float, duration_min: float, climate_uplift: float
) -> str:
    """Untranslated label for a design event, e.g. ``"100-yr, 6 hr, +20%"``."""
    if duration_min > 0 and duration_min % 60.0 == 0.0:
        duration_label = "{0:g} hr".format(duration_min / 60.0)
    else:
        duration_label = "{0:g} min".format(duration_min)

    label = "{0:g}-yr, {1}".format(return_period_yr, duration_label)
    if abs(climate_uplift - NO_UPLIFT) > 1e-9:
        label += ", {0:+.0f}%".format((climate_uplift - NO_UPLIFT) * 100.0)
    return label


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
    duration = event.duration_min if duration_min is None else duration_min
    return idf.depth_mm(duration, event.return_period_yr) * event.climate_uplift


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
    duration = event.duration_min if duration_min is None else duration_min
    return idf.intensity(duration, event.return_period_yr) * event.climate_uplift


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
    kind = scenario.storm_profile_kind

    if kind == StormProfileKind.ALTERNATING_BLOCK:
        return alternating_block_profile(
            idf,
            event.duration_min,
            event.return_period_yr,
            timestep_min,
            peak_position=scenario.peak_position,
        )

    if kind in SCS_CURVE_KINDS:
        return scs_type_curve_profile(kind, timestep_min, event.duration_min)

    if kind == StormProfileKind.UNIFORM:
        return uniform_profile(event.duration_min, timestep_min)

    if kind == StormProfileKind.USER_CSV:
        if not scenario.user_profile_path:
            raise InvalidParameterError(
                "build_storm_profile: storm_profile_kind is USER_CSV but "
                "scenario.user_profile_path is not set"
            )
        return profile_from_csv(
            scenario.user_profile_path, timestep_min, event.duration_min
        )

    raise InvalidParameterError(
        "build_storm_profile: unrecognised storm_profile_kind {0!r}".format(kind)
    )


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
    profile = build_storm_profile(scenario, event, idf, timestep_min)
    total_depth_mm = total_rainfall_depth_mm(event, idf)
    return profile.depths_mm(total_depth_mm)
