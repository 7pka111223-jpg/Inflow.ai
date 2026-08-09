"""Tests for :mod:`qdrainage.hydrology.scs`.

Following the convention in ``tests/test_tc.py`` / ``tests/test_losses.py``:
every "worked example" states its source and tolerance in a comment above the
assertion.

**Published-example check**: :func:`test_dimensionless_unit_hydrograph_matches_neh4_table`
reproduces selected ordinates of the SCS/NRCS NEH-4 curvilinear dimensionless
unit hydrograph (PRF 484), the standard tabulation reproduced across
hydrology references (Chow/Maidment/Mays *Applied Hydrology* Table 7-8;
university course notes).

**Analytic checks**: everything else, including the peak-discharge and
time-to-peak numbers. These are derived directly and independently from the
published SCS formulas (metric peak equation, ``Tp = D/2 + 0.6 Tc``) using
round test inputs, computed by hand in the comment rather than by re-calling
the implementation under test -- per instructions, no citation is fabricated
for a number that could not be confidently reproduced digit-for-digit from a
primary source.

A note on the metric peak constant: this module corrects
``METRIC_PEAK_CONSTANT_484`` from the commonly misquoted "2.08" to
``5/24 (~0.208333)`` for ``Q`` in **millimetres** (this package's SI-internal
depth unit) -- "2.08" is the same physical constant with ``Q`` in
**centimetres**. See the derivation comment on
:data:`qdrainage.hydrology.scs.METRIC_PEAK_CONSTANT_484`. Every analytic
check below that involves the peak equation carries the derivation with the
corrected constant, so the expected values are self-consistent with that
correction, not with the frozen (incorrect-for-mm) task-1.1 docstring value.
"""

from __future__ import annotations

import math

import pytest

from qdrainage.hydrology import losses, scs, units
from qdrainage.hydrology.errors import InvalidParameterError
from qdrainage.hydrology.hydrographs import HydrographBasis

# ---------------------------------------------------------------------------
# Validation-case reference values -- see tests/conftest.py.
# ---------------------------------------------------------------------------

_EXPECTED_METRIC_PEAK_CONSTANT_484 = 5.0 / 24.0
_EXPECTED_TIMESTEP_MIN = 5.0
_EXPECTED_TIME_TO_PEAK_HOURS = 0.5
_EXPECTED_PEAK_DISCHARGE_CUMECS = (5.0 / 24.0) * 2.5 * 25.0 / 0.5
_EXPECTED_UH_AREA_4_OVER_3 = 4.0 / 3.0
_EXPECTED_UH_SPEC_TIME_TO_PEAK_HR = 29.5 / 60.0
_EXPECTED_NEH4_UH_T_OVER_TP = (0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0)
_EXPECTED_NEH4_UH_Q_OVER_QP = (0.000, 0.470, 1.000, 0.680, 0.280, 0.055, 0.000)

# ---------------------------------------------------------------------------
# Metric peak constant
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS Unit Hydrograph Peak Constant (PRF 484)",
    kind="analytic",
    source="SCS/NRCS NEH-4 curvilinear UH, Tb=(8/3)Tp with Q in millimetres",
    expected=_EXPECTED_METRIC_PEAK_CONSTANT_484,
    tolerance="rel 1e-9 (exact arithmetic)",
    note="This module corrects the commonly misquoted metric constant "
    "\"2.08\" (which is the same physical constant with Q in centimetres) "
    "to 5/24 for Q in millimetres, this package's SI-internal depth unit.",
)
def test_metric_peak_constant_484_is_5_over_24(record_validation):
    """Analytic check: derived from Tb=(8/3)Tp with Q in millimetres.

    qp = 2V/Tb, V(m3) = 1000*A(km2)*Q(mm), Tb(s) = (8/3)*Tp(hr)*3600
       => constant = 2*1000 / ((8/3)*3600) = 2000/9600 = 5/24 = 0.208333...
    """
    result = scs.metric_peak_constant(484.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_METRIC_PEAK_CONSTANT_484, rel=1e-9)
    assert scs.metric_peak_constant() == pytest.approx(0.208333, rel=1e-4)


def test_metric_peak_constant_scales_linearly_with_prf():
    """constant(PRF) = constant(484) * PRF/484. Analytic check (definitional)."""
    base = scs.metric_peak_constant(484.0)
    assert scs.metric_peak_constant(242.0) == pytest.approx(base * 0.5, rel=1e-9)
    assert scs.metric_peak_constant(968.0) == pytest.approx(base * 2.0, rel=1e-9)


def test_metric_peak_constant_rejects_nonpositive_prf():
    with pytest.raises(InvalidParameterError):
        scs.metric_peak_constant(0.0)
    with pytest.raises(InvalidParameterError):
        scs.metric_peak_constant(-10.0)


# ---------------------------------------------------------------------------
# Timestep selection
# ---------------------------------------------------------------------------


def test_select_timestep_min_auto_never_exceeds_fraction_of_tc():
    """D <= 0.133*Tc always, and D is never rounded up past that limit."""
    for tc in (7.0, 23.0, 45.0, 100.0, 731.0):
        d_min, overridden = scs.select_timestep_min(tc)
        assert overridden is False
        assert d_min <= scs.DEFAULT_TIMESTEP_FRACTION * tc + 1e-9
        assert d_min > 0.0


@pytest.mark.validation_case(
    method="SCS Unit Hydrograph Timestep Selection",
    kind="analytic",
    source="Auto-selection rule (module docstring): D <= 0.133*Tc, largest "
    "convenient value not exceeding the raw limit",
    expected=_EXPECTED_TIMESTEP_MIN,
    tolerance="exact",
)
def test_select_timestep_min_analytic_check_round_number(record_validation):
    """Tc=45 min, fraction=0.133 -> raw D = 5.985 min; rounds down to 5.0 min
    (the largest convenient value not exceeding the raw limit). Analytic
    check against the auto-selection rule as specified (round down, never
    up)."""
    d_min, overridden = scs.select_timestep_min(45.0)
    record_validation(d_min)
    raw = scs.DEFAULT_TIMESTEP_FRACTION * 45.0
    assert raw == pytest.approx(5.985)
    assert d_min <= raw
    assert d_min == pytest.approx(_EXPECTED_TIMESTEP_MIN)
    assert overridden is False


def test_select_timestep_min_override_used_verbatim():
    d_min, overridden = scs.select_timestep_min(45.0, override_min=4.0)
    assert d_min == pytest.approx(4.0)
    assert overridden is True


def test_select_timestep_min_override_exceeding_limit_warns_but_is_used():
    with pytest.warns(UserWarning):
        d_min, overridden = scs.select_timestep_min(10.0, override_min=50.0)
    assert d_min == pytest.approx(50.0)
    assert overridden is True


def test_select_timestep_min_rejects_nonpositive_tc():
    with pytest.raises(InvalidParameterError):
        scs.select_timestep_min(0.0)


def test_select_timestep_min_rejects_nonpositive_override():
    with pytest.raises(InvalidParameterError):
        scs.select_timestep_min(45.0, override_min=0.0)


# ---------------------------------------------------------------------------
# Time to peak
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS Unit Hydrograph Time to Peak",
    kind="analytic",
    source="SCS/NRCS NEH-4, Tp = D/2 + 0.6*Tc",
    expected=_EXPECTED_TIME_TO_PEAK_HOURS,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_time_to_peak_hours_analytic_check(record_validation):
    """Tp = D/2 + 0.6*Tc. D=6 min, Tc=45 min.

    Tp = 6/2 + 0.6*45 = 3 + 27 = 30 min = 0.5 hr. Tolerance: exact.
    """
    result = scs.time_to_peak_hours(6.0, 45.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_TIME_TO_PEAK_HOURS, rel=1e-9)


def test_time_to_peak_hours_rejects_nonpositive_inputs():
    with pytest.raises(InvalidParameterError):
        scs.time_to_peak_hours(0.0, 45.0)
    with pytest.raises(InvalidParameterError):
        scs.time_to_peak_hours(6.0, 0.0)


# ---------------------------------------------------------------------------
# Peak discharge
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS Unit Hydrograph Peak Discharge",
    kind="analytic",
    source="SCS/NRCS NEH-4 metric peak equation, qp = (5/24) A(km2) Q(mm) / Tp(hr)",
    expected=_EXPECTED_PEAK_DISCHARGE_CUMECS,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_peak_discharge_cumecs_analytic_check_prf_484(record_validation):
    """qp = (5/24) * A(km2) * Q(mm) / Tp(hr). A=2.5 km2, Q=25 mm, Tp=0.5 hr.

    Analytic check (derived from the corrected metric constant, see module
    docstring): qp = (5/24) * 2.5 * 25 / 0.5 = (5/24)*125 = 26.041666... m3/s.
    """
    result = scs.peak_discharge_cumecs(2.5, 25.0, 0.5)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_PEAK_DISCHARGE_CUMECS, rel=1e-9)
    assert result == pytest.approx(26.0417, rel=1e-3)


def test_peak_discharge_cumecs_scales_linearly_with_prf():
    base = scs.peak_discharge_cumecs(2.5, 25.0, 0.5, peak_rate_factor=484.0)
    doubled = scs.peak_discharge_cumecs(2.5, 25.0, 0.5, peak_rate_factor=968.0)
    assert doubled == pytest.approx(base * 2.0, rel=1e-9)


def test_peak_discharge_cumecs_rejects_nonpositive_inputs():
    with pytest.raises(InvalidParameterError):
        scs.peak_discharge_cumecs(0.0, 25.0, 0.5)
    with pytest.raises(InvalidParameterError):
        scs.peak_discharge_cumecs(2.5, 0.0, 0.5)
    with pytest.raises(InvalidParameterError):
        scs.peak_discharge_cumecs(2.5, 25.0, 0.0)


# ---------------------------------------------------------------------------
# Dimensionless unit hydrograph: the published NEH-4 curve
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS Dimensionless Unit Hydrograph (NEH-4)",
    kind="published",
    source="SCS/NRCS National Engineering Handbook, Part 630, Chapter 16 (NEH-4), "
    "curvilinear dimensionless unit hydrograph at PRF 484, as tabulated in "
    "Chow, Maidment & Mays, Applied Hydrology, Table 7-8, at t/Tp = "
    "0.0, 0.5, 1.0, 1.5, 2.0, 3.0, 5.0",
    expected=_EXPECTED_NEH4_UH_Q_OVER_QP,
    tolerance="abs 1e-9 (values transcribed directly)",
)
def test_dimensionless_unit_hydrograph_matches_neh4_table(record_validation):
    """Published worked example: SCS/NRCS NEH-4 curvilinear dimensionless
    unit hydrograph, PRF 484 -- the standard tabulation reproduced in
    hydrology references (Chow/Maidment/Mays *Applied Hydrology* Table 7-8
    and widely used course materials). Selected ordinates, tolerance exact
    (these are the source values transcribed directly)."""
    t_over_tp, q_over_qp = scs.dimensionless_unit_hydrograph(484.0)

    published = dict(zip(_EXPECTED_NEH4_UH_T_OVER_TP, _EXPECTED_NEH4_UH_Q_OVER_QP))
    table = dict(zip(t_over_tp, q_over_qp))
    record_validation(tuple(table[x] for x in _EXPECTED_NEH4_UH_T_OVER_TP))
    for x, y in published.items():
        assert table[x] == pytest.approx(y, abs=1e-9)

    assert t_over_tp[0] == 0.0
    assert q_over_qp[0] == 0.0
    assert max(q_over_qp) == pytest.approx(1.0)
    peak_index = q_over_qp.index(max(q_over_qp))
    assert t_over_tp[peak_index] == pytest.approx(1.0)


@pytest.mark.validation_case(
    method="SCS Dimensionless Unit Hydrograph (NEH-4)",
    kind="analytic",
    source="Derived from Tb=(8/3)Tp: area under the dimensionless UH must equal 4/3",
    expected=_EXPECTED_UH_AREA_4_OVER_3,
    tolerance="1% relative (trapezoidal discretisation error)",
    note="Not itself a published number -- a consistency check between the "
    "published table and the peak-constant derivation.",
)
def test_dimensionless_unit_hydrograph_table_area_matches_analytic_4_over_3(record_validation):
    """Trapezoidal-integrating the published PRF-484 ordinates should recover
    the analytic area 4/3 implied by Tb=(8/3)Tp, within discretisation error.

    Analytic cross-check (not itself a published number, but a consistency
    check between the published table and the constant's derivation).
    Tolerance: 1%.
    """
    t_over_tp, q_over_qp = scs.dimensionless_unit_hydrograph(484.0)
    area = sum(
        0.5 * (q_over_qp[i] + q_over_qp[i + 1]) * (t_over_tp[i + 1] - t_over_tp[i])
        for i in range(len(t_over_tp) - 1)
    )
    record_validation(area)
    assert area == pytest.approx(_EXPECTED_UH_AREA_4_OVER_3, rel=0.01)


def test_dimensionless_unit_hydrograph_other_prf_peaks_at_one_one():
    for prf in (300.0, 600.0, 1000.0):
        t_over_tp, q_over_qp = scs.dimensionless_unit_hydrograph(prf)
        assert t_over_tp[0] == 0.0
        assert q_over_qp[0] == 0.0
        peak_index = q_over_qp.index(max(q_over_qp))
        assert t_over_tp[peak_index] == pytest.approx(1.0, abs=0.03)
        assert q_over_qp[peak_index] == pytest.approx(1.0, abs=1e-6)


def test_dimensionless_unit_hydrograph_other_prf_area_matches_scaling_relation():
    """Area(PRF) = (4/3)*(484/PRF), the relation that keeps qp*Tp*Area(x)
    equal to the same 1mm x area volume for any PRF. Analytic cross-check,
    tolerance 1% (trapezoidal discretisation)."""
    for prf in (300.0, 600.0, 1000.0):
        t_over_tp, q_over_qp = scs.dimensionless_unit_hydrograph(prf)
        area = sum(
            0.5 * (q_over_qp[i] + q_over_qp[i + 1]) * (t_over_tp[i + 1] - t_over_tp[i])
            for i in range(len(t_over_tp) - 1)
        )
        expected_area = (4.0 / 3.0) * (484.0 / prf)
        assert area == pytest.approx(expected_area, rel=0.01)


def test_dimensionless_unit_hydrograph_rejects_nonpositive_prf():
    with pytest.raises(InvalidParameterError):
        scs.dimensionless_unit_hydrograph(0.0)


# ---------------------------------------------------------------------------
# Unit hydrograph spec and the dimensional unit hydrograph
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS Unit Hydrograph Spec (D, Tp, qp)",
    kind="analytic",
    source="Chained SCS/NRCS NEH-4 formulas: timestep selection, Tp = D/2 + 0.6*Tc, "
    "qp = (5/24) A Q / Tp",
    expected=_EXPECTED_UH_SPEC_TIME_TO_PEAK_HR,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_unit_hydrograph_spec_analytic_check(record_validation):
    """area=2.5 km2, tc=45 min. Analytic check chaining the formulas above.

    D auto-selects to 5.0 min (see test_select_timestep_min_analytic_check),
    Tp = 5/2 + 0.6*45 = 2.5+27 = 29.5 min = 0.491666... hr,
    qp(1mm) = (5/24)*2.5*1/0.491666... = 0.529661... m3/s per mm.
    """
    area_m2 = 2.5 * units.M2_PER_KM2
    spec = scs.unit_hydrograph_spec(area_m2, 45.0)
    record_validation(spec.time_to_peak_hr)

    assert spec.timestep_min == pytest.approx(5.0)
    assert spec.timestep_overridden is False
    assert spec.time_to_peak_hr == pytest.approx(_EXPECTED_UH_SPEC_TIME_TO_PEAK_HR, rel=1e-9)

    expected_qp = (5.0 / 24.0) * 2.5 * 1.0 / (29.5 / 60.0)
    assert spec.peak_cumecs_per_mm == pytest.approx(expected_qp, rel=1e-6)
    assert spec.area_km2 == pytest.approx(2.5)
    assert spec.peak_rate_factor == pytest.approx(scs.DEFAULT_PEAK_RATE_FACTOR)


def test_unit_hydrograph_spec_rejects_nonpositive_area_or_tc():
    with pytest.raises(InvalidParameterError):
        scs.unit_hydrograph_spec(0.0, 45.0)
    with pytest.raises(InvalidParameterError):
        scs.unit_hydrograph_spec(1000.0, 0.0)


def test_unit_hydrograph_volume_equals_1mm_times_area():
    """Acceptance criterion: the unit hydrograph's volume equals 1mm x area
    within the sampling tolerance."""
    area_m2 = 1.5 * units.M2_PER_KM2
    spec = scs.unit_hydrograph_spec(area_m2, 60.0)
    uh = scs.unit_hydrograph(spec)

    expected_volume_m3 = area_m2 * 0.001  # 1 mm depth over the area
    assert uh.volume_m3 == pytest.approx(expected_volume_m3, rel=1e-6)
    assert uh.basis == HydrographBasis.CONVOLVED
    assert uh.timestep_s == pytest.approx(spec.timestep_min * 60.0)
    assert uh.peak_cumecs > 0.0
    assert min(uh.ordinates_cumecs) >= 0.0
    assert uh.ordinates_cumecs[0] == pytest.approx(0.0, abs=1e-9)


def test_unit_hydrograph_volume_conserved_for_non_default_prf():
    area_m2 = 3.0 * units.M2_PER_KM2
    for prf in (300.0, 600.0):
        spec = scs.unit_hydrograph_spec(area_m2, 30.0, peak_rate_factor=prf)
        uh = scs.unit_hydrograph(spec)
        expected_volume_m3 = area_m2 * 0.001
        assert uh.volume_m3 == pytest.approx(expected_volume_m3, rel=1e-6)


# ---------------------------------------------------------------------------
# Full SCS storm hydrograph: unit hydrograph convolved with rainfall excess
# ---------------------------------------------------------------------------


def test_scs_hydrograph_volume_equals_total_excess_times_area():
    """Acceptance criterion (the key invariant): hydrograph volume equals
    total runoff depth x area, within 1%."""
    area_m2 = 4.0 * units.M2_PER_KM2
    tc_minutes = 60.0

    d_min, _ = scs.select_timestep_min(tc_minutes)
    cumulative_rainfall = [d * 4.0 for d in range(1, 13)]  # 12 steps, ramp up
    excess = losses.incremental_excess(cumulative_rainfall, d_min, cn=78.0)

    hydrograph = scs.scs_hydrograph(area_m2, tc_minutes, excess)

    expected_volume_m3 = excess.total_excess_mm * area_m2 * 0.001
    assert hydrograph.volume_m3 == pytest.approx(expected_volume_m3, rel=0.01)
    # In practice this holds to far tighter than 1% -- see the module
    # docstring's note on exact convolution volume-conservation.
    assert hydrograph.volume_m3 == pytest.approx(expected_volume_m3, rel=1e-6)
    assert hydrograph.basis == HydrographBasis.CONVOLVED
    assert hydrograph.n_ordinates > 0
    assert min(hydrograph.ordinates_cumecs) >= 0.0


def test_scs_hydrograph_stamps_catchment_and_return_period():
    area_m2 = 1.0 * units.M2_PER_KM2
    tc_minutes = 30.0
    d_min, _ = scs.select_timestep_min(tc_minutes)
    cumulative_rainfall = [10.0, 25.0, 45.0, 60.0]
    excess = losses.incremental_excess(cumulative_rainfall, d_min, cn=85.0)

    hydrograph = scs.scs_hydrograph(
        area_m2, tc_minutes, excess, catchment_id="cat-1", return_period_yr=10.0
    )

    assert hydrograph.catchment_id == "cat-1"
    assert hydrograph.return_period_yr == pytest.approx(10.0)
    assert "cat-1" in hydrograph.label
    assert "10" in hydrograph.label


def test_scs_hydrograph_rejects_nonpositive_area_tc_or_prf():
    tc_minutes = 30.0
    d_min, _ = scs.select_timestep_min(tc_minutes)
    excess = losses.incremental_excess([10.0, 20.0, 30.0], d_min, cn=80.0)

    with pytest.raises(InvalidParameterError):
        scs.scs_hydrograph(0.0, tc_minutes, excess)
    with pytest.raises(InvalidParameterError):
        scs.scs_hydrograph(1000.0, 0.0, excess)
    with pytest.raises(InvalidParameterError):
        scs.scs_hydrograph(1000.0, tc_minutes, excess, peak_rate_factor=0.0)


def test_scs_hydrograph_zero_excess_gives_zero_flow():
    tc_minutes = 30.0
    d_min, _ = scs.select_timestep_min(tc_minutes)
    # Rainfall entirely below Ia -> all-zero excess series.
    excess = losses.incremental_excess([0.1, 0.2, 0.3], d_min, cn=60.0)
    assert excess.total_excess_mm == pytest.approx(0.0, abs=1e-9)

    hydrograph = scs.scs_hydrograph(1.0 * units.M2_PER_KM2, tc_minutes, excess)
    assert max(hydrograph.ordinates_cumecs) == pytest.approx(0.0, abs=1e-9)
