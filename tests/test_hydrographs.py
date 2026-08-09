"""Tests for :mod:`qdrainage.hydrology.hydrographs`.

These are structural/numerical-invariant tests (convolution mechanics,
volume conservation, alignment) rather than reproductions of a published
worked example, so every expected value here is an **analytic check**:
derived directly from the definitions (discrete convolution, trapezoidal
integration) using small hand-constructed series where the correct answer
can be verified by inspection, not attributed to an external source. The
SCS-specific worked examples (which exercise :func:`convolve` end to end
through real unit hydrographs and rainfall excess) live in
``tests/test_scs.py``.
"""

from __future__ import annotations

import pytest

from qdrainage.hydrology import hydrographs as hg
from qdrainage.hydrology.errors import InvalidParameterError


def _make(ordinates, timestep_s=60.0, start_time_s=0.0, basis=hg.HydrographBasis.CONVOLVED):
    return hg.Hydrograph(
        timestep_s=timestep_s,
        ordinates_cumecs=tuple(ordinates),
        basis=basis,
        start_time_s=start_time_s,
    )


# ---------------------------------------------------------------------------
# Hydrograph properties
# ---------------------------------------------------------------------------


def test_is_approximate_flag():
    convolved = _make([0.0, 1.0, 0.0], basis=hg.HydrographBasis.CONVOLVED)
    approx = _make([0.0, 1.0, 0.0], basis=hg.HydrographBasis.SHAPE_APPROXIMATION)
    assert convolved.is_approximate is False
    assert approx.is_approximate is True


def test_n_ordinates_and_duration():
    h = _make([0.0, 1.0, 2.0, 1.0, 0.0], timestep_s=60.0)
    assert h.n_ordinates == 5
    assert h.duration_s == pytest.approx(240.0)
    assert h.end_time_s == pytest.approx(240.0)


def test_peak_cumecs_and_time_to_peak_first_occurrence_wins():
    """Analytic check: ties resolve to the earliest ordinate (per docstring)."""
    h = _make([0.0, 3.0, 3.0, 1.0], timestep_s=60.0)
    assert h.peak_cumecs == pytest.approx(3.0)
    assert h.time_to_peak_s == pytest.approx(60.0)  # index 1, not index 2


def test_volume_m3_trapezoidal_analytic_check():
    """Triangle 0,2,0 on a 100s step: area = 0.5*base*height = 0.5*200*2 = 200 m3."""
    h = _make([0.0, 2.0, 0.0], timestep_s=100.0)
    assert h.volume_m3 == pytest.approx(200.0)


def test_volume_m3_single_ordinate_is_zero():
    h = _make([5.0], timestep_s=60.0)
    assert h.volume_m3 == pytest.approx(0.0)


def test_times_s_and_as_pairs():
    h = _make([0.0, 1.0, 2.0], timestep_s=30.0, start_time_s=10.0)
    assert h.times_s() == (10.0, 40.0, 70.0)
    assert h.as_pairs() == ((10.0, 0.0), (40.0, 1.0), (70.0, 2.0))


def test_validate_accepts_well_formed_series():
    _make([0.0, 1.0, 0.0]).validate()  # must not raise


def test_validate_rejects_nonpositive_timestep():
    with pytest.raises(InvalidParameterError):
        _make([0.0, 1.0], timestep_s=0.0).validate()


def test_validate_rejects_empty_series():
    with pytest.raises(InvalidParameterError):
        hg.Hydrograph(timestep_s=60.0, ordinates_cumecs=(), basis=hg.HydrographBasis.CONVOLVED).validate()


def test_validate_rejects_negative_ordinate():
    with pytest.raises(InvalidParameterError):
        _make([0.0, -1.0, 0.0]).validate()


def test_validate_rejects_nan_ordinate():
    with pytest.raises(InvalidParameterError):
        _make([0.0, float("nan"), 0.0]).validate()


# ---------------------------------------------------------------------------
# Convolution
# ---------------------------------------------------------------------------


def test_convolve_analytic_check_hand_computed():
    """Discrete convolution Q[k] = sum_j P[j]*U[k-j]. Analytic check.

    U = [0, 1, 0.5] (unit hydrograph, m3/s per mm), P = [2, 1] mm excess.
    k=0: P[0]*U[0] = 2*0 = 0
    k=1: P[0]*U[1] + P[1]*U[0] = 2*1 + 1*0 = 2
    k=2: P[0]*U[2] + P[1]*U[1] = 2*0.5 + 1*1 = 2
    k=3: P[1]*U[2] = 1*0.5 = 0.5
    Expected: [0, 2, 2, 0.5], length 3+2-1=4.
    """
    unit_hydrograph = _make([0.0, 1.0, 0.5], timestep_s=300.0)
    result = hg.convolve(unit_hydrograph, [2.0, 1.0], excess_timestep_min=5.0)

    assert result.n_ordinates == 4
    assert result.ordinates_cumecs == pytest.approx((0.0, 2.0, 2.0, 0.5))
    assert result.basis == hg.HydrographBasis.CONVOLVED
    assert result.timestep_s == pytest.approx(300.0)


def test_convolve_volume_equals_sum_excess_times_unit_hydrograph_volume():
    """Volume-conservation invariant: trapz(convolution) = sum(P) * trapz(U)
    exactly (both series share a grid; no interpolation is involved).
    Analytic check via direct trapezoidal comparison."""
    unit_hydrograph = _make([0.0, 4.0, 2.0, 0.0], timestep_s=60.0)
    excess_mm = [3.0, 1.0, 2.0]

    result = hg.convolve(unit_hydrograph, excess_mm, excess_timestep_min=1.0)

    expected_volume = sum(excess_mm) * unit_hydrograph.volume_m3
    assert result.volume_m3 == pytest.approx(expected_volume, rel=1e-9)


def test_convolve_rejects_empty_series():
    unit_hydrograph = _make([0.0, 1.0, 0.0], timestep_s=60.0)
    with pytest.raises(InvalidParameterError):
        hg.convolve(unit_hydrograph, [], excess_timestep_min=1.0)
    empty_uh = hg.Hydrograph(timestep_s=60.0, ordinates_cumecs=(), basis=hg.HydrographBasis.CONVOLVED)
    with pytest.raises(InvalidParameterError):
        hg.convolve(empty_uh, [1.0], excess_timestep_min=1.0)


def test_convolve_rejects_mismatched_timestep():
    unit_hydrograph = _make([0.0, 1.0, 0.0], timestep_s=300.0)  # 5 min
    with pytest.raises(InvalidParameterError):
        hg.convolve(unit_hydrograph, [1.0, 2.0], excess_timestep_min=10.0)


def test_convolve_does_not_silently_resample():
    """The whole point of the timestep check: a near-miss must still raise,
    not be quietly accepted."""
    unit_hydrograph = _make([0.0, 1.0, 0.0], timestep_s=300.0)
    with pytest.raises(InvalidParameterError):
        hg.convolve(unit_hydrograph, [1.0, 2.0], excess_timestep_min=5.5)


# ---------------------------------------------------------------------------
# Volume-conservation invariant for the SCS pipeline as a whole
# ---------------------------------------------------------------------------


def test_hydrograph_volume_conservation_matches_area_times_depth_within_1pct():
    """Acceptance criterion, phrased directly against a hand-built unit
    hydrograph and excess series standing in for '1 mm over an area': build a
    triangular unit hydrograph whose own volume is deliberately set to
    area_m2 * 0.001 (1 mm depth over the area), convolve with an excess
    series, and check the convolution volume equals total_excess_mm *
    area_m2 * 0.001 within 1%."""
    area_m2 = 2_000_000.0  # 2 km2
    target_unit_volume_m3 = area_m2 * 0.001  # 1 mm over the area

    # Triangular UH: rise 0->qp over 1 step, fall qp->0 over 1 step (base=2
    # steps of 60s). Trapezoidal volume = 0.5*qp*(2*60) = 60*qp. Solve qp.
    timestep_s = 60.0
    qp = target_unit_volume_m3 / (60.0)
    unit_hydrograph = _make([0.0, qp, 0.0], timestep_s=timestep_s)
    assert unit_hydrograph.volume_m3 == pytest.approx(target_unit_volume_m3, rel=1e-9)

    excess_mm = [5.0, 12.0, 3.0]
    total_excess_mm = sum(excess_mm)
    result = hg.convolve(unit_hydrograph, excess_mm, excess_timestep_min=1.0)

    expected_volume_m3 = total_excess_mm * area_m2 * 0.001
    assert result.volume_m3 == pytest.approx(expected_volume_m3, rel=0.01)
    assert result.volume_m3 == pytest.approx(expected_volume_m3, rel=1e-9)


# ---------------------------------------------------------------------------
# Resample
# ---------------------------------------------------------------------------


def test_resample_preserves_volume_for_piecewise_linear_series():
    """Piecewise-linear interpolation + trapezoidal rule is exact for a
    piecewise-linear source series at any resampling density. Analytic
    check."""
    original = _make([0.0, 4.0, 8.0, 4.0, 0.0], timestep_s=100.0)
    finer = hg.resample(original, 25.0)
    coarser = hg.resample(original, 50.0)

    assert finer.volume_m3 == pytest.approx(original.volume_m3, rel=1e-9)
    assert coarser.volume_m3 == pytest.approx(original.volume_m3, rel=1e-9)
    assert finer.timestep_s == pytest.approx(25.0)
    assert finer.basis == original.basis


def test_resample_endpoints_match_original():
    original = _make([0.0, 2.0, 0.0], timestep_s=60.0, start_time_s=30.0)
    resampled = hg.resample(original, 20.0)
    assert resampled.ordinates_cumecs[0] == pytest.approx(0.0)
    assert resampled.start_time_s == pytest.approx(30.0)


def test_resample_rejects_nonpositive_timestep():
    original = _make([0.0, 1.0, 0.0])
    with pytest.raises(InvalidParameterError):
        hg.resample(original, 0.0)


# ---------------------------------------------------------------------------
# Shift
# ---------------------------------------------------------------------------


def test_shift_moves_start_time_and_preserves_ordinates():
    original = _make([0.0, 1.0, 0.0], timestep_s=60.0, start_time_s=0.0)
    shifted = hg.shift(original, 300.0)
    assert shifted.start_time_s == pytest.approx(300.0)
    assert shifted.ordinates_cumecs == original.ordinates_cumecs
    assert shifted.timestep_s == original.timestep_s


def test_shift_negative_delay_advances_series():
    original = _make([0.0, 1.0, 0.0], timestep_s=60.0, start_time_s=300.0)
    shifted = hg.shift(original, -100.0)
    assert shifted.start_time_s == pytest.approx(200.0)


# ---------------------------------------------------------------------------
# Align and superpose: time alignment at a common node
# ---------------------------------------------------------------------------


def test_align_pads_to_common_span_and_timestep():
    h1 = _make([0.0, 2.0, 0.0], timestep_s=60.0, start_time_s=0.0)
    h2 = _make([0.0, 3.0, 0.0], timestep_s=60.0, start_time_s=120.0)

    aligned = hg.align([h1, h2])

    assert len(aligned) == 2
    assert aligned[0].start_time_s == pytest.approx(0.0)
    assert aligned[1].start_time_s == pytest.approx(0.0)
    assert aligned[0].n_ordinates == aligned[1].n_ordinates
    assert aligned[0].timestep_s == pytest.approx(aligned[1].timestep_s)
    # h2 had no signal before t=120s -> zero-padded, not extrapolated.
    assert aligned[1].ordinates_cumecs[0] == pytest.approx(0.0)
    assert aligned[1].ordinates_cumecs[1] == pytest.approx(0.0)


def test_align_rejects_empty_input():
    with pytest.raises(InvalidParameterError):
        hg.align([])


def test_superpose_sums_time_aligned_hydrographs_analytic_check():
    """Two triangular hydrographs offset by one common-grid step. Analytic
    check computed by hand."""
    h1 = _make([0.0, 2.0, 0.0], timestep_s=60.0, start_time_s=0.0)
    h2 = _make([0.0, 3.0, 0.0], timestep_s=60.0, start_time_s=60.0)

    result = hg.superpose([h1, h2])

    # Common grid at t=0,60,120,180s: h1=[0,2,0,0], h2 shifted=[0,0,3,0]
    assert result.ordinates_cumecs == pytest.approx((0.0, 2.0, 3.0, 0.0))
    assert result.basis == hg.HydrographBasis.SUPERPOSED
    assert result.start_time_s == pytest.approx(0.0)


def test_superpose_conserves_total_volume_exactly_for_compatible_grids():
    """Acceptance criterion: 'Volume must be conserved exactly' for
    superposition. This holds bit-exactly when every input's timestep already
    matches (or evenly divides, phase-aligned) the common grid *and* each
    input starts and ends at zero -- true of every hydrograph this package
    produces (unit-hydrograph convolution, the Modified Rational trapezoid),
    which is what makes zero-padding lossless. Three catchments run through
    the same scenario share the unit-hydrograph timestep ``D``; only their
    start times differ (a real upstream/downstream lag). Analytic check:
    hand-verified by inspection that alignment here is pure zero-padding, no
    interpolation."""
    h1 = _make([0.0, 5.0, 3.0, 0.0], timestep_s=60.0, start_time_s=0.0)
    h2 = _make([0.0, 2.0, 4.0, 1.0, 0.0], timestep_s=60.0, start_time_s=120.0)
    h3 = _make([0.0, 1.0, 2.0, 0.5, 0.0], timestep_s=60.0, start_time_s=180.0)

    result = hg.superpose([h1, h2, h3])

    expected_volume = h1.volume_m3 + h2.volume_m3 + h3.volume_m3
    assert result.volume_m3 == pytest.approx(expected_volume, rel=1e-12)


def test_superpose_conserves_total_volume_within_tolerance_for_mixed_timesteps():
    """When inputs carry timesteps that do not evenly divide one another (a
    genuinely mixed-resolution case), resampling onto a common grid can miss
    a breakpoint between two of the new grid's sample points, so volume is
    conserved only to within a small interpolation error, not bit-exactly --
    see the derivation in :func:`hydrographs._interp_series`. Analytic check:
    tolerance loose enough to accommodate that error but still tight (2%)."""
    h1 = _make([0.0, 5.0, 3.0, 0.0], timestep_s=90.0, start_time_s=0.0)
    h2 = _make([0.0, 2.0, 4.0, 1.0, 0.0], timestep_s=60.0, start_time_s=45.0)
    h3 = _make([0.0, 1.0, 2.0, 0.5, 0.0], timestep_s=120.0, start_time_s=200.0)

    result = hg.superpose([h1, h2, h3])

    expected_volume = h1.volume_m3 + h2.volume_m3 + h3.volume_m3
    assert result.volume_m3 == pytest.approx(expected_volume, rel=0.02)


def test_superpose_rejects_empty_input():
    with pytest.raises(InvalidParameterError):
        hg.superpose([])


def test_superpose_uses_smallest_input_timestep_by_default():
    h1 = _make([0.0, 1.0, 0.0], timestep_s=60.0)
    h2 = _make([0.0, 1.0, 1.0, 0.0], timestep_s=30.0)
    result = hg.superpose([h1, h2])
    assert result.timestep_s == pytest.approx(30.0)


# ---------------------------------------------------------------------------
# Module-level convenience wrappers
# ---------------------------------------------------------------------------


def test_peak_flow_time_to_peak_and_volume_wrappers_match_properties():
    h = _make([0.0, 3.0, 1.0, 0.0], timestep_s=60.0)
    assert hg.peak_flow_cumecs(h) == pytest.approx(h.peak_cumecs)
    assert hg.time_to_peak_s(h) == pytest.approx(h.time_to_peak_s)
    assert hg.runoff_volume_m3(h) == pytest.approx(h.volume_m3)


def test_trim_trailing_zeros_drops_only_the_tail():
    h = _make([1.0, 2.0, 0.0, 0.0, 0.0], timestep_s=60.0)
    trimmed = hg.trim_trailing_zeros(h)
    assert trimmed.ordinates_cumecs == (1.0, 2.0)


def test_trim_trailing_zeros_keeps_at_least_one_ordinate():
    h = _make([0.0, 0.0, 0.0], timestep_s=60.0)
    trimmed = hg.trim_trailing_zeros(h)
    assert trimmed.ordinates_cumecs == (0.0,)


def test_trim_trailing_zeros_respects_tolerance():
    h = _make([1.0, 0.02, 0.001, 0.0], timestep_s=60.0)
    trimmed = hg.trim_trailing_zeros(h, tolerance_cumecs=0.05)
    assert trimmed.ordinates_cumecs == (1.0,)
