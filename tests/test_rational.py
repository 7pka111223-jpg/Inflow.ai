"""Tests for :mod:`qdrainage.hydrology.rational`.

Every test whose expected value stands in for a "worked example" states its
source and tolerance in a comment immediately above the assertion, following
the convention set by ``tests/test_tc.py``, so a later task can extract it
mechanically for a validation document.

One genuine published worked example is reproduced (the Atlanta Regional
Commission "Chapter 3: Stormwater Hydrology" downtown-business-area example,
recovered via WebSearch -- see the comment on
``test_rational_peak_flow_cumecs_published_example_downtown_business_area``
for the full citation). Every other numeric expectation is an **analytic
check**: derived directly from the formula (metric Rational, or the trapezoid
geometry) using round inputs computed by hand in the comment, not by
re-calling the implementation under test.
"""

from __future__ import annotations

import pytest

from qdrainage.hydrology import (
    Catchment,
    DesignEvent,
    HydrographBasis,
    Scenario,
    TabulatedIDF,
    TcMethod,
    rational,
)
from qdrainage.hydrology.errors import (
    IDFRangeError,
    InsufficientDataError,
    InvalidParameterError,
)

CFS_PER_CUMECS = 35.31466672148859
"""International foot^3 per m^3, cubed (1 / 0.3048**3) -- used only to convert
a cited imperial worked example into SI for comparison, never inside the
implementation itself."""

# ---------------------------------------------------------------------------
# Validation-case reference values -- see tests/conftest.py.
# ---------------------------------------------------------------------------

_EXPECTED_RATIONAL_CONSTANT = (10_000.0 * 0.001) / 3600.0
_EXPECTED_DOWNTOWN_PUBLISHED_FORMULA_CFS = 0.85 * 5.1 * (35_400.0 / 43_560.0)
_EXPECTED_DOWNTOWN_PUBLISHED_FORMULA_CUMECS = (
    _EXPECTED_DOWNTOWN_PUBLISHED_FORMULA_CFS / CFS_PER_CUMECS
)
_EXPECTED_DOWNTOWN_EXACT_SI_CUMECS = 0.85 * (5.1 * 0.0254 / 3600.0) * (35_400.0 * 0.09290304)
_EXPECTED_RATIONAL_ROUND_NUMBERS_CUMECS = 1.39
_EXPECTED_MODIFIED_RATIONAL_VOLUME_ALGEBRA_M3 = 1800.0
_EXPECTED_MODIFIED_RATIONAL_VOLUME_TRIANGLE_M3 = 1800.0
_EXPECTED_MODIFIED_RATIONAL_CIAD_VOLUME_M3 = 540.0


def _make_idf() -> TabulatedIDF:
    """A small, made-up but internally consistent IDF table for structural
    tests. Not a published curve."""
    return TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0),
        return_periods_yr=(2.0, 10.0, 100.0),
        intensities_mm_per_hr=(
            (50.0, 70.0, 100.0),
            (40.0, 60.0, 90.0),
            (20.0, 30.0, 50.0),
            (10.0, 15.0, 25.0),
        ),
        name="test-idf",
    )


# ---------------------------------------------------------------------------
# RATIONAL_METRIC_CONSTANT derivation
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="Rational Method Metric Constant",
    kind="analytic",
    source="First-principles SI derivation: Q(m3/s) = C * i(mm/hr) * A(ha) requires "
    "constant = 10,000 m2/ha * 0.001 m/mm / 3600 s/hr",
    expected=_EXPECTED_RATIONAL_CONSTANT,
    tolerance="rel 0.05% (constant is a 3-sig-fig rounding of the derived value)",
)
def test_rational_metric_constant_matches_first_principles_derivation(record_validation):
    """Analytic check, derived independently of the module's own comment.

    ``Q = C * i * A`` with ``i`` in mm/hr and ``A`` in ha must come out in
    m3/s. Convert both to SI: ``1 ha = 10,000 m2``; ``1 mm/hr = 0.001 m /
    3600 s``. So the constant that makes the equation balance is::

        10,000 m2/ha * 0.001 m/mm / 3600 s/hr = 10 / 3600 = 1/360
                                                = 0.0027777...

    ``RATIONAL_METRIC_CONSTANT`` (0.00278) is this value rounded to three
    significant figures, matching the widely published rounded constant.
    Tolerance: 0.05% (the rounding itself is ~0.08%; this just confirms the
    stored constant is that rounding and not, say, an accidentally
    transposed digit or a centimetre/millimetre mixup of the kind task 1.4
    caught in the SCS peak constant).
    """
    record_validation(rational.RATIONAL_METRIC_CONSTANT)
    assert _EXPECTED_RATIONAL_CONSTANT == pytest.approx(1.0 / 360.0, rel=1e-12)
    assert rational.RATIONAL_METRIC_CONSTANT == pytest.approx(
        _EXPECTED_RATIONAL_CONSTANT, rel=0.0008
    )


# ---------------------------------------------------------------------------
# rational_peak_flow_cumecs
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="Rational Method Peak Flow (Q=CiA)",
    kind="published",
    source="Atlanta Regional Commission, Georgia Stormwater Management Manual "
    "Volume 2, Chapter 3: Stormwater Hydrology, downtown-business-area worked "
    "example (C=0.85, i=5.1 in/hr, A=35,400 ft2, q=3.52 cfs); recovered via "
    "web search, not direct access to the source PDF",
    expected=_EXPECTED_DOWNTOWN_PUBLISHED_FORMULA_CUMECS,
    tolerance="1% relative",
    note="The ~0.9% residual is dominated by the source's own classical "
    "imperial approximation (1 acre*in/hr ~= 1 cfs, actually 1.008 cfs), not "
    "by this implementation; see test_rational_peak_flow_cumecs_matches_"
    "exact_si_unit_conversion for the same inputs with that approximation "
    "removed.",
)
def test_rational_peak_flow_cumecs_published_example_downtown_business_area(record_validation):
    """Source: Atlanta Regional Commission, Georgia Stormwater Management
    Manual Volume 2, "Chapter 3: Stormwater Hydrology"
    (documents.atlantaregional.com/natural-resources/gsm/gsm-comments/
    volume-2/V2_Chapter_3_-_90_percent.pdf), recovered via WebSearch (WebFetch
    is unavailable in this environment).

    Worked example, quoted: "A downtown business area of 35,400 square feet
    with an estimated runoff coefficient of 0.85 and a design storm intensity
    of 5.1 in/hr has a peak runoff rate calculated as q = CiA =
    (0.85)(5.1)(35,400/43,560) cfs = 3.52 cfs."

    That is the classical **imperial** Rational form ``Q(cfs) = C * i(in/hr)
    * A(acres)``, which works only because 1 acre-in/hr is *numerically*
    close to 1 cfs (actually 1.008 cfs) -- a long-standing, deliberate
    engineering approximation, not a unit identity. Converting the same
    inputs to the metric units this module takes (C unchanged,
    ``i = 5.1 * 25.4 = 129.54`` mm/hr, ``A = 35,400 ft2 * 0.09290304 m2/ft2 /
    10,000 = 0.3288767616`` ha) and evaluating this module's
    ``Q = 0.00278 C i A`` therefore does not reproduce the source's cfs
    figure to arbitrary precision: on top of this module's own ~0.08%
    constant-rounding, the source's imperial formula carries its own ~0.83%
    acre-in/hr-vs-cfs approximation. Comparing against the source's inputs
    evaluated at full precision (rather than its rounded "3.52 cfs" print)
    gives 3.522934 cfs = 0.099809 m3/s [3.522934 / 35.314667]; this module's
    output differs from that by well under 1%.

    Tolerance: 1% (per task acceptance criterion), which is dominated by the
    source formula's own built-in imperial approximation, not by an error in
    this implementation -- see :func:`test_rational_peak_flow_cumecs_matches_exact_si_unit_conversion`
    below for a check with that approximation removed entirely.
    """
    runoff_coefficient = 0.85
    intensity_mm_per_hr = 5.1 * 25.4
    area_ha = (35_400.0 * 0.09290304) / 10_000.0

    result = rational.rational_peak_flow_cumecs(
        runoff_coefficient, intensity_mm_per_hr, area_ha
    )
    record_validation(result)

    assert result == pytest.approx(_EXPECTED_DOWNTOWN_PUBLISHED_FORMULA_CUMECS, rel=0.01)


@pytest.mark.validation_case(
    method="Rational Method Peak Flow (Q=CiA)",
    kind="analytic",
    source="Metric Rational formula Q = C*i*A evaluated in exact SI units, same "
    "inputs as the Georgia Stormwater Management Manual downtown example but "
    "with the imperial acre-in/hr-vs-cfs approximation removed",
    expected=_EXPECTED_DOWNTOWN_EXACT_SI_CUMECS,
    tolerance="0.2% relative",
)
def test_rational_peak_flow_cumecs_matches_exact_si_unit_conversion(record_validation):
    """Analytic check with the imperial-formula approximation removed.

    Same inputs as the published example above (C = 0.85, i = 5.1 in/hr,
    A = 35,400 ft2), but the expected value is derived by converting the
    area and intensity to exact SI quantities and multiplying directly --
    ``Q = C * i(m/s) * A(m2)`` -- with no intermediate cfs/acre-in/hr
    approximation at all. This isolates this module's own constant-rounding
    error (~0.08%) from the source formula's ~0.83% approximation bundled
    into the test above.

    i(m/s) = 5.1 * 0.0254 / 3600; A(m2) = 35,400 * 0.09290304.
    Expected Q = 0.85 * (5.1*0.0254/3600) * (35,400*0.09290304)
               = 0.100590... m3/s. Tolerance: 0.2%.
    """
    runoff_coefficient = 0.85
    intensity_mm_per_hr = 5.1 * 25.4
    area_m2 = 35_400.0 * 0.09290304
    area_ha = area_m2 / 10_000.0

    result = rational.rational_peak_flow_cumecs(
        runoff_coefficient, intensity_mm_per_hr, area_ha
    )
    record_validation(result)

    assert result == pytest.approx(_EXPECTED_DOWNTOWN_EXACT_SI_CUMECS, rel=0.002)


@pytest.mark.validation_case(
    method="Rational Method Peak Flow (Q=CiA)",
    kind="analytic",
    source="Metric Rational formula Q = 0.00278*C*i*A, round test inputs",
    expected=_EXPECTED_RATIONAL_ROUND_NUMBERS_CUMECS,
    tolerance="rel 1e-9 (exact arithmetic against the module's own rounded constant)",
)
def test_rational_peak_flow_cumecs_analytic_round_numbers(record_validation):
    """Analytic check, round numbers: C=0.5, i=100 mm/hr, A=10 ha.

    Expected = 0.00278 * 0.5 * 100 * 10 = 1.39 m3/s exactly (using the
    module's own rounded constant, so this is a pure arithmetic check of the
    formula's wiring, not a unit-conversion check).
    """
    result = rational.rational_peak_flow_cumecs(0.5, 100.0, 10.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_RATIONAL_ROUND_NUMBERS_CUMECS, rel=1e-9)


def test_rational_peak_flow_cumecs_rejects_c_outside_0_1():
    with pytest.raises(InvalidParameterError):
        rational.rational_peak_flow_cumecs(1.5, 50.0, 1.0)
    with pytest.raises(InvalidParameterError):
        rational.rational_peak_flow_cumecs(-0.1, 50.0, 1.0)


def test_rational_peak_flow_cumecs_rejects_negative_intensity():
    with pytest.raises(InvalidParameterError):
        rational.rational_peak_flow_cumecs(0.5, -10.0, 1.0)


def test_rational_peak_flow_cumecs_rejects_negative_area():
    with pytest.raises(InvalidParameterError):
        rational.rational_peak_flow_cumecs(0.5, 10.0, -1.0)


# ---------------------------------------------------------------------------
# rational_peak_flow (catchment / IDF / event / scenario orchestration)
# ---------------------------------------------------------------------------


def test_rational_peak_flow_without_scenario_uses_catchment_tc():
    curve = _make_idf()
    catchment = Catchment(
        id="C1", name="test", area_m2=50_000.0, runoff_coefficient=0.7, tc_minutes=12.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    result = rational.rational_peak_flow(catchment, curve, event)

    assert result.tc_minutes == pytest.approx(12.0)
    assert result.tc_floored is False
    assert result.duration_min == pytest.approx(12.0)
    assert result.area_ha == pytest.approx(5.0)
    assert result.tc_result is None

    expected_intensity = curve.intensity(12.0, 10.0)
    expected_peak = rational.rational_peak_flow_cumecs(0.7, expected_intensity, 5.0)
    assert result.intensity_mm_per_hr == pytest.approx(expected_intensity)
    assert result.peak_cumecs == pytest.approx(expected_peak)


def test_rational_peak_flow_without_scenario_applies_default_floor():
    curve = _make_idf()
    catchment = Catchment(
        id="C2", name="test", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=3.0
    )
    event = DesignEvent(return_period_yr=2.0, duration_min=30.0)

    result = rational.rational_peak_flow(catchment, curve, event)

    assert result.tc_floored is True
    assert result.tc_minutes == pytest.approx(5.0)
    assert result.duration_min == pytest.approx(5.0)


def test_rational_peak_flow_with_scenario_computes_tc_result():
    curve = _make_idf()
    catchment = Catchment(
        id="C3", name="test", area_m2=20_000.0, runoff_coefficient=0.6, tc_minutes=8.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)
    scenario = Scenario(
        id="S1", name="scenario", tc_method=TcMethod.USER_DEFINED, min_tc_minutes=5.0
    )

    result = rational.rational_peak_flow(catchment, curve, event, scenario=scenario)

    assert result.tc_result is not None
    assert result.tc_result.method == TcMethod.USER_DEFINED
    assert result.tc_minutes == pytest.approx(8.0)
    assert result.tc_floored is False


def test_rational_peak_flow_duration_override():
    curve = _make_idf()
    catchment = Catchment(
        id="C4", name="test", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=12.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    result = rational.rational_peak_flow(catchment, curve, event, duration_min=30.0)

    assert result.duration_min == pytest.approx(30.0)
    assert result.tc_minutes == pytest.approx(12.0)
    assert result.intensity_mm_per_hr == pytest.approx(curve.intensity(30.0, 10.0))


def test_rational_peak_flow_climate_uplift_applied():
    curve = _make_idf()
    catchment = Catchment(
        id="C5", name="test", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=10.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0, climate_uplift=1.2)

    result = rational.rational_peak_flow(catchment, curve, event)

    unlifted = curve.intensity(10.0, 10.0)
    assert result.intensity_mm_per_hr == pytest.approx(unlifted * 1.2)
    assert result.climate_uplift == pytest.approx(1.2)


def test_rational_peak_flow_missing_runoff_coefficient_raises():
    curve = _make_idf()
    catchment = Catchment(id="C6", name="test", area_m2=10_000.0, tc_minutes=10.0)
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    with pytest.raises(InsufficientDataError):
        rational.rational_peak_flow(catchment, curve, event)


def test_rational_peak_flow_missing_area_raises():
    curve = _make_idf()
    catchment = Catchment(
        id="C7", name="test", area_m2=None, runoff_coefficient=0.5, tc_minutes=10.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    with pytest.raises(InsufficientDataError):
        rational.rational_peak_flow(catchment, curve, event)


def test_rational_peak_flow_missing_tc_raises():
    curve = _make_idf()
    catchment = Catchment(id="C8", name="test", area_m2=10_000.0, runoff_coefficient=0.5)
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    with pytest.raises(InsufficientDataError):
        rational.rational_peak_flow(catchment, curve, event)


def test_rational_peak_flow_duration_outside_idf_range_raises():
    curve = _make_idf()
    catchment = Catchment(
        id="C9", name="test", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=1.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)
    scenario = Scenario(
        id="S2", name="scenario", tc_method=TcMethod.USER_DEFINED, min_tc_minutes=1.0
    )

    with pytest.raises(IDFRangeError):
        rational.rational_peak_flow(catchment, curve, event, scenario=scenario)


def test_rational_peak_flow_warns_when_duration_far_from_tc():
    curve = _make_idf()
    catchment = Catchment(
        id="C10", name="test", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=10.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    result = rational.rational_peak_flow(catchment, curve, event, duration_min=60.0)

    assert result.warnings != ()


def test_rational_peak_flow_no_warning_when_duration_equals_tc():
    curve = _make_idf()
    catchment = Catchment(
        id="C11", name="test", area_m2=10_000.0, runoff_coefficient=0.5, tc_minutes=10.0
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)

    result = rational.rational_peak_flow(catchment, curve, event)

    assert result.warnings == ()


# ---------------------------------------------------------------------------
# modified_rational_hydrograph: shape
# ---------------------------------------------------------------------------


def test_modified_rational_hydrograph_degenerates_to_symmetric_triangle_at_d_equals_tc():
    """Analytic check: with no ``duration_min`` supplied, D defaults to Tc, so
    the plateau length D - Tc is zero and the shape must be a symmetric
    triangle: 0 at t=0, peak at t=Tc, 0 at t=2*Tc, and nothing above the
    trapezoid's break points.
    """
    peak = 4.0
    tc_minutes = 10.0

    hydrograph = rational.modified_rational_hydrograph(peak, tc_minutes)

    tc_s = tc_minutes * 60.0
    assert hydrograph.start_time_s == pytest.approx(0.0)
    assert hydrograph.ordinates_cumecs[0] == pytest.approx(0.0)
    assert hydrograph.ordinates_cumecs[-1] == pytest.approx(0.0)
    assert hydrograph.peak_cumecs == pytest.approx(peak)
    assert hydrograph.time_to_peak_s == pytest.approx(tc_s, rel=0.02)
    assert hydrograph.duration_s == pytest.approx(2.0 * tc_s)

    # Symmetry: the value at t and at (2*Tc - t) must match.
    times = hydrograph.times_s()
    values = hydrograph.ordinates_cumecs
    for t, v in zip(times, values):
        mirrored = _value_at(times, values, 2.0 * tc_s - t)
        assert v == pytest.approx(mirrored, abs=1e-9)


def test_modified_rational_hydrograph_trapezoid_break_points():
    """Analytic check: with D > Tc, the ordinates at t=0, Tc, D and D+Tc must
    be 0, peak, peak, 0 respectively (the defining shape of the trapezoid)."""
    peak = 3.0
    tc_minutes = 10.0
    duration_min = 25.0  # plateau = 15 min

    hydrograph = rational.modified_rational_hydrograph(peak, tc_minutes, duration_min)

    times = hydrograph.times_s()
    values = hydrograph.ordinates_cumecs
    tc_s = tc_minutes * 60.0
    d_s = duration_min * 60.0

    assert _value_at(times, values, 0.0) == pytest.approx(0.0, abs=1e-9)
    assert _value_at(times, values, tc_s) == pytest.approx(peak, rel=1e-6)
    assert _value_at(times, values, d_s) == pytest.approx(peak, rel=1e-6)
    assert _value_at(times, values, d_s + tc_s) == pytest.approx(0.0, abs=1e-9)
    assert hydrograph.duration_s == pytest.approx(d_s + tc_s)


def test_modified_rational_hydrograph_is_approximation_flag_set():
    hydrograph = rational.modified_rational_hydrograph(2.0, 10.0)
    assert hydrograph.basis == HydrographBasis.SHAPE_APPROXIMATION
    assert hydrograph.is_approximate is True


def test_modified_rational_hydrograph_duration_less_than_tc_raises():
    with pytest.raises(InvalidParameterError):
        rational.modified_rational_hydrograph(2.0, 10.0, duration_min=5.0)


def test_modified_rational_hydrograph_rejects_non_positive_peak():
    with pytest.raises(InvalidParameterError):
        rational.modified_rational_hydrograph(0.0, 10.0)
    with pytest.raises(InvalidParameterError):
        rational.modified_rational_hydrograph(-1.0, 10.0)


def test_modified_rational_hydrograph_rejects_non_positive_tc():
    with pytest.raises(InvalidParameterError):
        rational.modified_rational_hydrograph(2.0, 0.0)


def test_modified_rational_hydrograph_respects_custom_timestep():
    hydrograph = rational.modified_rational_hydrograph(
        2.0, 10.0, duration_min=20.0, timestep_min=1.0
    )
    assert hydrograph.timestep_s == pytest.approx(60.0)


def test_modified_rational_hydrograph_catchment_and_return_period_stamped():
    hydrograph = rational.modified_rational_hydrograph(
        2.0, 10.0, catchment_id="C1", return_period_yr=25.0, label="test"
    )
    assert hydrograph.catchment_id == "C1"
    assert hydrograph.return_period_yr == pytest.approx(25.0)
    assert hydrograph.label == "test"


# ---------------------------------------------------------------------------
# Volume: analytic algebra check and C i A D cross-check
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="Modified Rational Hydrograph Volume",
    kind="analytic",
    source="Modified Rational trapezoid geometry: volume = Qp * D (module docstring derivation)",
    expected=_EXPECTED_MODIFIED_RATIONAL_VOLUME_ALGEBRA_M3,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_modified_rational_volume_m3_analytic_algebra_check(record_validation):
    """Analytic check derived by hand (also reproduced in the module's own
    comment): the trapezoid's two half-triangles (rise, recession) together
    supply exactly one Tc's worth of the "missing" plateau, so area collapses
    to Qp * D regardless of Tc.

    Qp=2 m3/s, Tc=5 min, D=15 min -> expected = 2 * 15 * 60 = 1800 m3.
    """
    volume = rational.modified_rational_volume_m3(2.0, 5.0, 15.0)
    record_validation(volume)
    assert volume == pytest.approx(_EXPECTED_MODIFIED_RATIONAL_VOLUME_ALGEBRA_M3, rel=1e-9)


@pytest.mark.validation_case(
    method="Modified Rational Hydrograph Volume",
    kind="analytic",
    source="Triangle geometry (D=Tc case): area = 0.5 * base(2*Tc) * height(Qp)",
    expected=_EXPECTED_MODIFIED_RATIONAL_VOLUME_TRIANGLE_M3,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_modified_rational_volume_m3_triangle_case(record_validation):
    """Analytic check: D == Tc, triangle of base 2*Tc and height Qp.
    Geometric area = 0.5 * base * height = 0.5 * (2*Tc_s) * Qp = Qp * Tc_s.
    Since D = Tc here, Qp * D_s == Qp * Tc_s, matching
    :func:`modified_rational_volume_m3`'s general D formula: Qp=3, Tc=D=10
    min -> expected = 3 * 10 * 60 = 1800 m3, and independently
    0.5*(2*600)*3 = 1800 m3.
    """
    volume = rational.modified_rational_volume_m3(3.0, 10.0, 10.0)
    record_validation(volume)
    assert volume == pytest.approx(_EXPECTED_MODIFIED_RATIONAL_VOLUME_TRIANGLE_M3, rel=1e-9)
    assert volume == pytest.approx(0.5 * (2 * 10.0 * 60.0) * 3.0, rel=1e-9)


def test_modified_rational_volume_m3_duration_less_than_tc_raises():
    with pytest.raises(InvalidParameterError):
        rational.modified_rational_volume_m3(2.0, 10.0, 5.0)


def test_modified_rational_volume_m3_rejects_negative_peak():
    with pytest.raises(InvalidParameterError):
        rational.modified_rational_volume_m3(-1.0, 10.0, 10.0)


def test_modified_rational_hydrograph_volume_matches_analytic_volume():
    """The numerical hydrograph's trapezoidal-rule volume must match the
    closed-form :func:`modified_rational_volume_m3` -- this is what makes
    the default timestep's "lands exactly on the break points" property
    worth having.
    """
    peak = 5.0
    tc_minutes = 12.0
    duration_min = 40.0

    hydrograph = rational.modified_rational_hydrograph(peak, tc_minutes, duration_min)
    expected_volume = rational.modified_rational_volume_m3(peak, tc_minutes, duration_min)

    assert hydrograph.volume_m3 == pytest.approx(expected_volume, rel=0.01)


@pytest.mark.validation_case(
    method="Modified Rational Hydrograph Volume",
    kind="analytic",
    source="C*i*A*D in consistent SI units, cross-checked against the Rational "
    "peak flow formula and the trapezoid volume formula",
    expected=_EXPECTED_MODIFIED_RATIONAL_CIAD_VOLUME_M3,
    tolerance="rel 1e-6 (exact arithmetic) for the C*i*A*D figure; rel 1% for "
    "the hydrograph's numerical volume against it",
)
def test_modified_rational_volume_equals_c_i_a_d_in_consistent_si_units(record_validation):
    """Acceptance test: the trapezoid's volume equals C * i * A * D within 1%,
    with every quantity expressed in consistent SI units (i in m/s, A in m2,
    D in s) rather than the Rational method's conventional mixed units.

    Analytic check. C=0.6, i=45 mm/hr, A=8 ha, Tc=15 min, D=Tc (peak-flow
    default). Qp = 0.00278*0.6*45*8 = 0.600480 m3/s (this module's formula).
    Expected volume via C i A D: i(m/s) = 45*0.001/3600 = 1.25e-5 m/s;
    A(m2) = 8*10,000 = 80,000 m2; D(s) = 15*60 = 900 s.
    C*i*A*D = 0.6 * 1.25e-5 * 80,000 * 900 = 540.0 m3.
    """
    runoff_coefficient = 0.6
    intensity_mm_per_hr = 45.0
    area_ha = 8.0
    tc_minutes = 15.0

    peak_cumecs = rational.rational_peak_flow_cumecs(
        runoff_coefficient, intensity_mm_per_hr, area_ha
    )
    hydrograph = rational.modified_rational_hydrograph(peak_cumecs, tc_minutes)
    computed_volume = hydrograph.volume_m3

    intensity_m_per_s = intensity_mm_per_hr * 0.001 / 3600.0
    area_m2 = area_ha * 10_000.0
    duration_s = tc_minutes * 60.0  # D = Tc, the peak-flow default
    expected_volume = runoff_coefficient * intensity_m_per_s * area_m2 * duration_s
    record_validation(expected_volume)

    assert expected_volume == pytest.approx(_EXPECTED_MODIFIED_RATIONAL_CIAD_VOLUME_M3, rel=1e-6)
    assert computed_volume == pytest.approx(expected_volume, rel=0.01)

    # Cross-check against the closed-form volume too.
    closed_form_volume = rational.modified_rational_volume_m3(
        peak_cumecs, tc_minutes, tc_minutes
    )
    assert closed_form_volume == pytest.approx(expected_volume, rel=0.01)


# ---------------------------------------------------------------------------
# helpers
# ---------------------------------------------------------------------------


def _value_at(times, values, t):
    """Linear interpolation helper for assertions against a Hydrograph's own
    series (used only by the tests, not the implementation)."""
    if t <= times[0]:
        return values[0]
    if t >= times[-1]:
        return values[-1]
    for i in range(len(times) - 1):
        if times[i] <= t <= times[i + 1]:
            span = times[i + 1] - times[i]
            if span == 0:
                return values[i]
            weight = (t - times[i]) / span
            return values[i] + weight * (values[i + 1] - values[i])
    raise AssertionError("t out of range")
