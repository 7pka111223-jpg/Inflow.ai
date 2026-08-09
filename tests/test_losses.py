"""Tests for :mod:`qdrainage.hydrology.losses`.

Every test whose expected value stands in for a "worked example" states its
source and tolerance in a comment immediately above the assertion, so a later
task (1.6) can extract it mechanically for a validation document, following
the convention set in ``tests/test_tc.py``.

**Published-example checks**: :func:`test_runoff_depth_tr55_example_2_1`,
reproducing TR-55 (1986) Example 2-1 (CN = 75, P = 5.0 in).

**Analytic checks**: everything else. Expected values are derived directly
and independently from the published formula (SCS-CN runoff equation;
Chow/NEH-4 AMC conversion relations) using round test inputs, computed by
hand in the comment rather than by re-calling the implementation under test.
Labelled "Analytic check" per instructions: do not fabricate a citation for a
number that cannot be confidently verified against a primary source.
"""

from __future__ import annotations

import pytest

from qdrainage.hydrology import losses, units
from qdrainage.hydrology.errors import DataFormatError, InvalidParameterError

# ---------------------------------------------------------------------------
# Validation-case reference values -- see tests/conftest.py.
# ---------------------------------------------------------------------------

_EXPECTED_POTENTIAL_RETENTION_MM = 63.5
_EXPECTED_INITIAL_ABSTRACTION_MM = 12.7
_EXPECTED_RUNOFF_DEPTH_IN = 2.4493
_EXPECTED_CN_I = 4.2 * 80.0 / (10.0 - 0.058 * 80.0)
_EXPECTED_CN_III = 23.0 * 80.0 / (10.0 + 0.13 * 80.0)
_EXPECTED_COMPOSITE_CN = 82.5

# ---------------------------------------------------------------------------
# Potential retention / curve number
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS-CN Potential Retention (S)",
    kind="analytic",
    source="SCS-CN equation, S = 25400/CN - 254 (mm)",
    expected=_EXPECTED_POTENTIAL_RETENTION_MM,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_potential_retention_mm_analytic_check(record_validation):
    """S = 25400/CN - 254 (mm). Analytic check, CN = 80.

    S = 25400/80 - 254 = 317.5 - 254 = 63.5 mm. Tolerance: exact (simple
    arithmetic, no iteration involved).
    """
    result = losses.potential_retention_mm(80.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_POTENTIAL_RETENTION_MM, rel=1e-9)


def test_potential_retention_mm_rejects_out_of_range_cn():
    with pytest.raises(InvalidParameterError):
        losses.potential_retention_mm(20.0)
    with pytest.raises(InvalidParameterError):
        losses.potential_retention_mm(150.0)


def test_curve_number_from_retention_is_inverse_of_potential_retention():
    """CN = 25400/(S+254) is the algebraic inverse of S = 25400/CN - 254.

    Analytic check (round-trip identity, not an independent source).
    """
    for cn in (30.0, 55.0, 75.0, 98.0):
        s_mm = losses.potential_retention_mm(cn)
        assert losses.curve_number_from_retention(s_mm) == pytest.approx(cn, rel=1e-9)


def test_curve_number_from_retention_rejects_negative_s():
    with pytest.raises(InvalidParameterError):
        losses.curve_number_from_retention(-1.0)


# ---------------------------------------------------------------------------
# Initial abstraction: 0.2S is the default; 0.05S is a distinct formulation
# ---------------------------------------------------------------------------


def test_ia_ratio_values():
    assert losses.ia_ratio(losses.IaFormulation.STANDARD_0_20) == pytest.approx(0.20)
    assert losses.ia_ratio(losses.IaFormulation.REVISED_0_05) == pytest.approx(0.05)


@pytest.mark.validation_case(
    method="SCS-CN Initial Abstraction (Ia=0.2S)",
    kind="analytic",
    source="SCS-CN equation, Ia = 0.2S (standard formulation)",
    expected=_EXPECTED_INITIAL_ABSTRACTION_MM,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_initial_abstraction_mm_standard_default(record_validation):
    """Ia = 0.2S, CN=80 -> S=63.5mm -> Ia=12.7mm. Analytic check, exact arithmetic."""
    s_mm = losses.potential_retention_mm(80.0)
    ia_mm = losses.initial_abstraction_mm(s_mm)
    record_validation(ia_mm)
    assert ia_mm == pytest.approx(0.2 * s_mm, rel=1e-9)
    assert ia_mm == pytest.approx(_EXPECTED_INITIAL_ABSTRACTION_MM, rel=1e-9)


def test_initial_abstraction_0_05_is_a_distinct_formulation_not_a_silent_swap():
    """Ia=0.05S must differ from Ia=0.2S for the same S, and be labelled.

    This is the acceptance-criterion test: selecting the 0.05S formulation
    must produce a genuinely different, documented result, not silently equal
    the 0.2S default.
    """
    s_mm = losses.potential_retention_mm(80.0)
    ia_standard = losses.initial_abstraction_mm(s_mm, losses.IaFormulation.STANDARD_0_20)
    ia_revised = losses.initial_abstraction_mm(s_mm, losses.IaFormulation.REVISED_0_05)

    assert ia_standard == pytest.approx(0.2 * s_mm, rel=1e-9)
    assert ia_revised == pytest.approx(0.05 * s_mm, rel=1e-9)
    assert ia_revised != pytest.approx(ia_standard, rel=1e-6)
    assert ia_revised < ia_standard


# ---------------------------------------------------------------------------
# Runoff depth: the published worked example
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="SCS-CN Runoff Depth (Q)",
    kind="published",
    source="USDA-SCS, Technical Release 55 (TR-55), 2nd ed., June 1986, Example 2-1 "
    "(CN=75, P=5.0 in)",
    expected=_EXPECTED_RUNOFF_DEPTH_IN,
    tolerance="rel 1% vs. unrounded re-derivation; rel 2% vs. TR-55's own rounded 2.47 in",
    note="The ~0.7% gap between the unrounded 2.4493 in and TR-55's own "
    "rounded 2.47 in is TR-55's intermediate rounding of S and Ia to two "
    "decimals, not an implementation discrepancy.",
)
def test_runoff_depth_tr55_example_2_1(record_validation):
    """TR-55 (1986) Example 2-1: CN = 75, P = 5.0 in (127 mm).

    Published worked example. Reported result (as widely reproduced,
    e.g. university hydrology course materials summarising TR-55 Example
    2-1): S = 3.33 in, Ia = 0.67 in, Q ~= 2.47 in.

    Independent analytic re-derivation from the unrounded published formula
    (not via the implementation under test):

        S  = 1000/75 - 10 = 3.3333... in
        Ia = 0.2 * S = 0.66667 in
        Q  = (5 - 0.66667)**2 / (5 - 0.66667 + 3.3333) = 2.4493 in

    The ~0.7% gap between the unrounded 2.4493 in and TR-55's own rounded
    2.47 in is TR-55's intermediate rounding of S and Ia to two decimals, not
    a implementation discrepancy. Tolerance: 2% (per the acceptance
    criterion, and the source's own rounding).
    """
    rainfall_mm = units.in_to_mm(5.0)
    cn = 75.0

    result = losses.runoff_depth_mm(rainfall_mm, cn)
    q_in = units.mm_to_in(result.runoff_depth_mm)
    record_validation(q_in)

    # Against the unrounded analytic re-derivation:
    assert q_in == pytest.approx(_EXPECTED_RUNOFF_DEPTH_IN, rel=0.01)
    # Against TR-55's own rounded published figure:
    assert q_in == pytest.approx(2.47, rel=0.02)

    assert result.potential_retention_mm == pytest.approx(units.in_to_mm(3.3333), rel=0.01)
    assert result.initial_abstraction_mm == pytest.approx(units.in_to_mm(0.66667), rel=0.01)
    assert result.cn_input == pytest.approx(75.0)
    assert result.cn_used == pytest.approx(75.0)
    assert result.amc == losses.AMCCondition.AMC_II
    assert result.amc_conversion_applied is False
    assert result.ia_formulation == losses.IaFormulation.STANDARD_0_20


def test_runoff_depth_zero_when_rainfall_below_ia():
    """P <= Ia gives Q = 0 by definition. Analytic check (definitional)."""
    result = losses.runoff_depth_mm(1.0, 80.0)  # Ia = 12.7 mm > 1 mm of rain
    assert result.runoff_depth_mm == 0.0
    assert result.runoff_ratio == 0.0


def test_runoff_depth_0_05_formulation_gives_different_documented_result():
    """Ia=0.05S must give a different Q than the 0.2S default, with a warning.

    Acceptance criterion: "a test asserts Ia=0.05S produces a different,
    documented result rather than silently equalling 0.2S."
    """
    rainfall_mm = 100.0
    cn = 75.0

    standard = losses.runoff_depth_mm(rainfall_mm, cn)
    revised = losses.runoff_depth_mm(
        rainfall_mm, cn, ia_formulation=losses.IaFormulation.REVISED_0_05
    )

    assert standard.ia_formulation == losses.IaFormulation.STANDARD_0_20
    assert revised.ia_formulation == losses.IaFormulation.REVISED_0_05
    assert revised.runoff_depth_mm != pytest.approx(standard.runoff_depth_mm, rel=1e-6)
    assert revised.runoff_depth_mm > standard.runoff_depth_mm
    assert standard.warnings == ()
    assert len(revised.warnings) == 1
    assert "0.05" in revised.warnings[0]


def test_runoff_depth_rejects_negative_rainfall():
    with pytest.raises(InvalidParameterError):
        losses.runoff_depth_mm(-1.0, 80.0)


def test_runoff_depth_rejects_out_of_range_cn():
    with pytest.raises(InvalidParameterError):
        losses.runoff_depth_mm(50.0, 200.0)


# ---------------------------------------------------------------------------
# AMC conversion: default off, Chow/NEH-4 relations when applied
# ---------------------------------------------------------------------------


def test_convert_cn_for_amc_ii_is_identity():
    assert losses.convert_cn_for_amc(75.0, losses.AMCCondition.AMC_II) == pytest.approx(75.0)


@pytest.mark.validation_case(
    method="AMC Conversion (CN_I)",
    kind="analytic",
    source="NEH-4 / Chow, Maidment & Mays, CN_I = 4.2*CN_II / (10 - 0.058*CN_II)",
    expected=_EXPECTED_CN_I,
    tolerance="1% relative",
)
def test_convert_cn_for_amc_i_analytic_check(record_validation):
    """CN_I = 4.2*CN_II / (10 - 0.058*CN_II), NEH-4/Chow. CN_II=80.

    Analytic check: CN_I = 4.2*80 / (10 - 0.058*80) = 336 / 5.36 = 62.6866...
    Tolerance: 1%.
    """
    result = losses.convert_cn_for_amc(80.0, losses.AMCCondition.AMC_I)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_CN_I, rel=0.01)
    assert result == pytest.approx(62.6866, rel=0.01)
    assert result < 80.0  # dry condition -> lower CN -> more retention


@pytest.mark.validation_case(
    method="AMC Conversion (CN_III)",
    kind="analytic",
    source="NEH-4 / Chow, Maidment & Mays, CN_III = 23*CN_II / (10 + 0.13*CN_II)",
    expected=_EXPECTED_CN_III,
    tolerance="1% relative",
)
def test_convert_cn_for_amc_iii_analytic_check(record_validation):
    """CN_III = 23*CN_II / (10 + 0.13*CN_II), NEH-4/Chow. CN_II=80.

    Analytic check: CN_III = 23*80 / (10 + 0.13*80) = 1840 / 20.4 = 90.1961...
    Tolerance: 1%.
    """
    result = losses.convert_cn_for_amc(80.0, losses.AMCCondition.AMC_III)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_CN_III, rel=0.01)
    assert result == pytest.approx(90.1961, rel=0.01)
    assert result > 80.0  # wet condition -> higher CN -> less retention


def test_convert_cn_for_amc_rejects_out_of_range():
    with pytest.raises(InvalidParameterError):
        losses.convert_cn_for_amc(10.0, losses.AMCCondition.AMC_I)


def test_runoff_depth_amc_conversion_defaults_off_and_records_state():
    """AMC III selected but not applied must differ from AMC III applied.

    Acceptance / design-rule check: "AMC III selected but not applied" is
    distinguishable from "AMC III selected and applied" on the result.
    """
    rainfall_mm = 100.0
    cn = 80.0

    not_applied = losses.runoff_depth_mm(
        rainfall_mm, cn, amc=losses.AMCCondition.AMC_III, apply_amc_conversion=False
    )
    applied = losses.runoff_depth_mm(
        rainfall_mm, cn, amc=losses.AMCCondition.AMC_III, apply_amc_conversion=True
    )

    assert not_applied.amc == losses.AMCCondition.AMC_III
    assert not_applied.amc_conversion_applied is False
    assert not_applied.cn_used == pytest.approx(cn)

    assert applied.amc == losses.AMCCondition.AMC_III
    assert applied.amc_conversion_applied is True
    assert applied.cn_used == pytest.approx(losses.convert_cn_for_amc(cn, losses.AMCCondition.AMC_III))
    assert applied.cn_used != pytest.approx(not_applied.cn_used, rel=1e-6)
    assert applied.runoff_depth_mm != pytest.approx(not_applied.runoff_depth_mm, rel=1e-6)


# ---------------------------------------------------------------------------
# Incremental excess: applied to the cumulative curve, not block by block
# ---------------------------------------------------------------------------


def test_incremental_excess_sums_to_runoff_depth():
    """Acceptance criterion: incremental_excess_mm sums to loss.runoff_depth_mm."""
    cumulative = [10.0, 25.0, 45.0, 70.0, 90.0, 100.0]
    excess = losses.incremental_excess(cumulative, timestep_min=10.0, cn=80.0)

    assert excess.total_excess_mm == pytest.approx(excess.loss.runoff_depth_mm, rel=1e-9)
    assert sum(excess.incremental_excess_mm) == pytest.approx(
        excess.loss.runoff_depth_mm, rel=1e-9
    )
    assert excess.duration_min == pytest.approx(60.0)
    assert excess.cumulative_excess_mm[-1] == pytest.approx(excess.loss.runoff_depth_mm, rel=1e-9)


def test_incremental_excess_matches_direct_runoff_depth_at_each_step():
    """Each cumulative-excess ordinate must equal runoff_depth_mm applied to
    the cumulative rainfall up to that point (the "apply to cumulative curve,
    not block by block" design rule). Analytic check via direct comparison to
    :func:`runoff_depth_mm`."""
    cumulative = [5.0, 20.0, 50.0, 80.0]
    cn = 70.0
    excess = losses.incremental_excess(cumulative, timestep_min=15.0, cn=cn)

    for i, p in enumerate(cumulative):
        expected = losses.runoff_depth_mm(p, cn).runoff_depth_mm
        assert excess.cumulative_excess_mm[i] == pytest.approx(expected, rel=1e-9)


def test_incremental_excess_rejects_decreasing_cumulative_series():
    with pytest.raises(DataFormatError):
        losses.incremental_excess([10.0, 20.0, 15.0], timestep_min=10.0, cn=80.0)


def test_incremental_excess_rejects_nonpositive_timestep():
    with pytest.raises(InvalidParameterError):
        losses.incremental_excess([10.0, 20.0], timestep_min=0.0, cn=80.0)


def test_incremental_excess_rejects_empty_series():
    with pytest.raises(InvalidParameterError):
        losses.incremental_excess([], timestep_min=10.0, cn=80.0)


# ---------------------------------------------------------------------------
# Composite curve number
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="Composite Curve Number",
    kind="analytic",
    source="Area-weighted arithmetic mean of CN (standard SCS composite-CN practice)",
    expected=_EXPECTED_COMPOSITE_CN,
    tolerance="rel 1e-9 (exact arithmetic)",
)
def test_composite_curve_number_area_weighted_analytic_check(record_validation):
    """Weighted arithmetic mean of CN, weighted by area. Analytic check.

    Two sub-areas: CN=90 over 3 ha, CN=60 over 1 ha.
    Composite = (90*3 + 60*1) / 4 = (270+60)/4 = 82.5.
    """
    result = losses.composite_curve_number([90.0, 60.0], [30000.0, 10000.0])
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_COMPOSITE_CN, rel=1e-9)


def test_composite_curve_number_equal_cn_returns_that_cn():
    result = losses.composite_curve_number([75.0, 75.0, 75.0], [100.0, 200.0, 50.0])
    assert result == pytest.approx(75.0, rel=1e-9)


def test_composite_curve_number_rejects_mismatched_lengths():
    with pytest.raises(InvalidParameterError):
        losses.composite_curve_number([80.0, 90.0], [100.0])


def test_composite_curve_number_rejects_empty():
    with pytest.raises(InvalidParameterError):
        losses.composite_curve_number([], [])


def test_composite_curve_number_rejects_nonpositive_total_area():
    with pytest.raises(InvalidParameterError):
        losses.composite_curve_number([80.0, 90.0], [0.0, 0.0])
