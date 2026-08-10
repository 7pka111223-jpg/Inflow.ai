"""Tests for :mod:`qdrainage.hydrology.storage`.

Two kinds of check, kept deliberately separate:

* the TR-55 chapter 6 ``Vs/Vr`` regression itself, validated against a
  published worked example (see :func:`test_required_storage_matches_tr55_worked_example`
  for the citation) to within 5%, as the task requires;
* structural/analytic checks on the domain guard, the error conditions and
  the two v2-seam curve classes, which do not need an external citation
  because they are checked against their own definitions.

The "linking three catchments to one pond" superposition acceptance
criterion lives in ``tests/test_control_inflow.py`` alongside the
connectivity code it exercises, not here -- this file is
:mod:`qdrainage.hydrology.storage` only.
"""

from __future__ import annotations

import pytest

from qdrainage.hydrology import storage
from qdrainage.hydrology.errors import InvalidParameterError, OutOfRangeError
from qdrainage.hydrology.hydrographs import Hydrograph, HydrographBasis
from qdrainage.hydrology.storms import SCS_CURVE_KINDS, StormProfileKind

CFS_TO_CUMECS = 0.028316846592
ACRE_FT_TO_M3 = 1233.48183754752


# ---------------------------------------------------------------------------
# TR55_STORAGE_COEFFICIENTS: coverage
# ---------------------------------------------------------------------------


def test_coefficients_cover_every_scs_curve_kind():
    # storage_ratio()/required_storage() are only meaningful for the SCS
    # rainfall types the regression was fit against; every one of them must
    # have a coefficient set (see the module's transcription comment for
    # which two curves Figure 6-1 actually draws).
    assert set(storage.TR55_STORAGE_COEFFICIENTS) == set(SCS_CURVE_KINDS)
    for coefficients in storage.TR55_STORAGE_COEFFICIENTS.values():
        assert len(coefficients) == 4
        assert all(isinstance(c, float) for c in coefficients)


def test_types_i_and_ia_share_a_curve_and_ii_and_iii_share_a_curve():
    # TR-55 Figure 6-1 draws two curves, not four -- see the module comment.
    assert (
        storage.TR55_STORAGE_COEFFICIENTS[StormProfileKind.SCS_TYPE_I]
        == storage.TR55_STORAGE_COEFFICIENTS[StormProfileKind.SCS_TYPE_IA]
    )
    assert (
        storage.TR55_STORAGE_COEFFICIENTS[StormProfileKind.SCS_TYPE_II]
        == storage.TR55_STORAGE_COEFFICIENTS[StormProfileKind.SCS_TYPE_III]
    )
    assert (
        storage.TR55_STORAGE_COEFFICIENTS[StormProfileKind.SCS_TYPE_I]
        != storage.TR55_STORAGE_COEFFICIENTS[StormProfileKind.SCS_TYPE_II]
    )


# ---------------------------------------------------------------------------
# storage_ratio(): the regression itself
# ---------------------------------------------------------------------------


def test_storage_ratio_type_ii_matches_hand_evaluated_polynomial():
    # Direct evaluation of the cited cubic at qo/qi = 0.3, cross-checked by
    # hand: 0.682 - 1.43*0.3 + 1.64*0.09 - 0.804*0.027
    x = 0.3
    expected = 0.682 - 1.43 * x + 1.64 * x**2 - 0.804 * x**3
    got = storage.storage_ratio(x, StormProfileKind.SCS_TYPE_II)
    assert got == pytest.approx(expected, abs=1e-12)


def test_storage_ratio_decreases_as_outflow_ratio_increases():
    # A larger allowable outflow (relative to inflow) needs less storage --
    # the qualitative behaviour any correct fit of Figure 6-1 must show
    # across the validated domain.
    ratios = [storage.storage_ratio(x, StormProfileKind.SCS_TYPE_II) for x in (0.1, 0.3, 0.5, 0.7, 0.8)]
    assert ratios == sorted(ratios, reverse=True)


def test_storage_ratio_rejects_non_scs_rainfall_type():
    with pytest.raises(InvalidParameterError):
        storage.storage_ratio(0.3, StormProfileKind.UNIFORM)
    with pytest.raises(InvalidParameterError):
        storage.storage_ratio(0.3, StormProfileKind.ALTERNATING_BLOCK)


def test_storage_ratio_rejects_ratio_outside_0_1_exclusive():
    with pytest.raises(InvalidParameterError):
        storage.storage_ratio(0.0, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.storage_ratio(1.0, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.storage_ratio(-0.1, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.storage_ratio(1.1, StormProfileKind.SCS_TYPE_II)


# ---------------------------------------------------------------------------
# runoff_volume_from_depth_m3()
# ---------------------------------------------------------------------------


def test_runoff_volume_from_depth_m3():
    # 10 mm over 1000 m2 = 0.01 m * 1000 m2 = 10 m3.
    assert storage.runoff_volume_from_depth_m3(10.0, 1000.0) == pytest.approx(10.0)


def test_runoff_volume_from_depth_m3_rejects_negatives():
    with pytest.raises(InvalidParameterError):
        storage.runoff_volume_from_depth_m3(-1.0, 1000.0)
    with pytest.raises(InvalidParameterError):
        storage.runoff_volume_from_depth_m3(10.0, -1.0)


# ---------------------------------------------------------------------------
# required_storage(): the published TR-55 worked example
# ---------------------------------------------------------------------------


def test_required_storage_matches_tr55_worked_example():
    """Cross-checked against a published TR-55-chapter-6 worked example.

    Source: a state/municipal stormwater-design "Design Example" that walks
    a 10-acre Type II site through TR-55 chapter 6 end to end
    (https://www.stormwatercenter.net/Manual_Builder/Sizing_Criteria/Design%20Example%201/example%201.htm,
    retrieved via web search -- this build's environment cannot fetch the
    page directly to quote it verbatim, so the published numbers below are
    transcribed from the search result text, not read from the page).

    Reported inputs/outputs: qi = 6.0 cfs, qo = 0.67 cfs, Vr = 0.6 acre-ft;
    qo/qi = 0.11 (their rounding of 0.67/6.0); Vs/Vr = 0.54 *read graphically
    off TR-55 Figure 6-1* (not from the polynomial); Vs = 0.324 acre-ft
    (0.54 * 0.6).

    This test recomputes qo/qi from the unrounded qo/qi = 0.67/6.0 and
    compares this module's *polynomial* Vs/Vr against the *graphically
    read* 0.54 -- two independent readings of the same TR-55 curve -- and
    the resulting Vs against the published 0.324 acre-ft, both to within
    the 5% the task sets, not exact equality (the graphical reading has its
    own rounding, and the published example itself already rounds qo/qi to
    two decimal places).
    """
    qi_cumecs = 6.0 * CFS_TO_CUMECS
    qo_cumecs = 0.67 * CFS_TO_CUMECS
    vr_m3 = 0.6 * ACRE_FT_TO_M3
    published_vs_m3 = 0.324 * ACRE_FT_TO_M3
    published_storage_ratio = 0.54

    estimate = storage.required_storage(
        qi_cumecs, qo_cumecs, vr_m3, StormProfileKind.SCS_TYPE_II
    )

    assert estimate.discharge_ratio == pytest.approx(0.67 / 6.0, rel=1e-9)
    assert estimate.storage_ratio == pytest.approx(published_storage_ratio, rel=0.05)
    assert estimate.required_storage_m3 == pytest.approx(published_vs_m3, rel=0.05)
    assert estimate.preliminary is True
    assert estimate.method == "TR-55 chapter 6 ratio method"
    assert estimate.warnings == ()  # 0.1117 is inside the validated 0.1-0.8 band


def test_required_storage_carries_the_preliminary_label():
    # Task 6.6 checks this reaches the UI/report: the field must exist and
    # be True on every v1 result, not just documented in a docstring.
    estimate = storage.required_storage(1.0, 0.3, 100.0, StormProfileKind.SCS_TYPE_II)
    assert estimate.preliminary is True
    assert "TR-55" in estimate.method


def test_required_storage_rejects_qo_greater_or_equal_to_qi():
    with pytest.raises(InvalidParameterError):
        storage.required_storage(1.0, 1.0, 100.0, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.required_storage(1.0, 1.5, 100.0, StormProfileKind.SCS_TYPE_II)


def test_required_storage_rejects_non_positive_arguments():
    with pytest.raises(InvalidParameterError):
        storage.required_storage(0.0, 0.3, 100.0, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.required_storage(1.0, 0.0, 100.0, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.required_storage(1.0, 0.3, 0.0, StormProfileKind.SCS_TYPE_II)
    with pytest.raises(InvalidParameterError):
        storage.required_storage(1.0, 0.3, -5.0, StormProfileKind.SCS_TYPE_II)


# ---------------------------------------------------------------------------
# Out-of-domain qo/qi: chosen behaviour is compute-with-a-warning, never a
# silent extrapolation and never a raise (see the module docstring).
# ---------------------------------------------------------------------------


def test_required_storage_warns_below_the_validated_ratio_band():
    estimate = storage.required_storage(1.0, 0.05, 100.0, StormProfileKind.SCS_TYPE_II)
    assert estimate.discharge_ratio == pytest.approx(0.05)
    assert len(estimate.warnings) == 1
    assert "0.1" in estimate.warnings[0] and "0.8" in estimate.warnings[0]


def test_required_storage_warns_above_the_validated_ratio_band():
    estimate = storage.required_storage(1.0, 0.9, 100.0, StormProfileKind.SCS_TYPE_II)
    assert estimate.discharge_ratio == pytest.approx(0.9)
    assert len(estimate.warnings) == 1


def test_required_storage_no_warning_inside_the_validated_band():
    estimate = storage.required_storage(1.0, 0.5, 100.0, StormProfileKind.SCS_TYPE_II)
    assert estimate.warnings == ()


def test_ratio_band_constants_match_tr55():
    assert storage.TR55_RATIO_MIN == 0.1
    assert storage.TR55_RATIO_MAX == 0.8


# ---------------------------------------------------------------------------
# required_storage_from_hydrograph()
# ---------------------------------------------------------------------------


def _hydrograph(basis: HydrographBasis) -> Hydrograph:
    # Triangle: 0, 1, 2, 1, 0 m3/s at 60 s steps. Peak = 2 m3/s.
    # Volume (trapezoidal) = 60 * (0.5+1+1.5+1.5+1+0.5) = 60*6 = 360 m3.
    return Hydrograph(
        timestep_s=60.0,
        ordinates_cumecs=(0.0, 1.0, 2.0, 1.0, 0.0),
        basis=basis,
    )


def test_required_storage_from_hydrograph_reads_peak_and_volume():
    hydrograph = _hydrograph(HydrographBasis.CONVOLVED)
    estimate = storage.required_storage_from_hydrograph(
        hydrograph, 0.5, StormProfileKind.SCS_TYPE_II
    )
    assert estimate.inflow_peak_cumecs == pytest.approx(2.0)
    assert estimate.runoff_volume_m3 == pytest.approx(hydrograph.volume_m3)
    assert estimate.outflow_peak_cumecs == pytest.approx(0.5)


def test_required_storage_from_hydrograph_flags_shape_approximation():
    approx_hydrograph = _hydrograph(HydrographBasis.SHAPE_APPROXIMATION)
    estimate = storage.required_storage_from_hydrograph(
        approx_hydrograph, 0.5, StormProfileKind.SCS_TYPE_II
    )
    assert any("SHAPE_APPROXIMATION" in w for w in estimate.warnings)


def test_required_storage_from_hydrograph_no_shape_warning_for_convolved():
    hydrograph = _hydrograph(HydrographBasis.CONVOLVED)
    estimate = storage.required_storage_from_hydrograph(
        hydrograph, 0.5, StormProfileKind.SCS_TYPE_II
    )
    assert not any("SHAPE_APPROXIMATION" in w for w in estimate.warnings)


# ---------------------------------------------------------------------------
# StageStorageCurve: v2 seam, minimal implementation
# ---------------------------------------------------------------------------


def test_stage_storage_curve_derives_volume_from_areas_trapezoidally():
    # depths 0, 1, 2 m; areas 100, 200, 200 m2.
    # cumulative volume: 0, avg(100,200)*1=150, 150+avg(200,200)*1=350.
    curve = storage.StageStorageCurve(depths_m=(0.0, 1.0, 2.0), areas_m2=(100.0, 200.0, 200.0))
    assert curve.volume_at_m3(0.0) == pytest.approx(0.0)
    assert curve.volume_at_m3(1.0) == pytest.approx(150.0)
    assert curve.volume_at_m3(2.0) == pytest.approx(350.0)
    assert curve.total_volume_m3() == pytest.approx(350.0)


def test_stage_storage_curve_interpolates_between_grid_points():
    curve = storage.StageStorageCurve(depths_m=(0.0, 1.0, 2.0), areas_m2=(100.0, 200.0, 200.0))
    # Halfway between depth 0 (vol 0) and depth 1 (vol 150) -> 75.
    assert curve.volume_at_m3(0.5) == pytest.approx(75.0)


def test_stage_storage_curve_uses_explicit_volumes_when_given():
    curve = storage.StageStorageCurve(
        depths_m=(0.0, 1.0, 2.0),
        areas_m2=(100.0, 200.0, 200.0),
        volumes_m3=(0.0, 120.0, 400.0),
    )
    assert curve.volume_at_m3(1.0) == pytest.approx(120.0)
    assert curve.total_volume_m3() == pytest.approx(400.0)


def test_stage_storage_curve_rejects_depth_above_the_top():
    curve = storage.StageStorageCurve(depths_m=(0.0, 1.0), areas_m2=(100.0, 200.0))
    with pytest.raises(OutOfRangeError):
        curve.volume_at_m3(5.0)


def test_stage_storage_curve_rejects_depth_below_the_bottom():
    curve = storage.StageStorageCurve(depths_m=(0.0, 1.0), areas_m2=(100.0, 200.0))
    with pytest.raises(OutOfRangeError):
        curve.volume_at_m3(-0.1)


# ---------------------------------------------------------------------------
# StageDischargeCurve: v2 seam, minimal implementation
# ---------------------------------------------------------------------------


def test_stage_discharge_curve_interpolates():
    curve = storage.StageDischargeCurve(depths_m=(0.0, 1.0, 2.0), discharges_cumecs=(0.0, 0.5, 2.0))
    assert curve.discharge_at_cumecs(0.0) == pytest.approx(0.0)
    assert curve.discharge_at_cumecs(1.0) == pytest.approx(0.5)
    assert curve.discharge_at_cumecs(2.0) == pytest.approx(2.0)
    assert curve.discharge_at_cumecs(1.5) == pytest.approx(1.25)


def test_stage_discharge_curve_rejects_depth_out_of_range():
    curve = storage.StageDischargeCurve(depths_m=(0.0, 1.0), discharges_cumecs=(0.0, 3.0))
    with pytest.raises(OutOfRangeError):
        curve.discharge_at_cumecs(2.0)
    with pytest.raises(OutOfRangeError):
        curve.discharge_at_cumecs(-1.0)
