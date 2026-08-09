"""Tests for :mod:`qdrainage.hydrology.storms`.

As in ``test_idf.py`` and ``test_tc.py``, every "worked example" states its
source and tolerance in a comment above the assertion.

Two kinds of numeric fixture appear here:

* **Synthetic IDF tables** built so the resulting block depths are exact,
  hand-computed round numbers -- these test the *alternating-block placement
  algorithm* against the construction rule stated in the ``storms.py``
  module docstring and the task's implementation notes (largest block at the
  peak position, second-largest immediately after, third immediately before,
  alternating outward and spilling to whichever side still has room). The
  expected placement for each fixture is worked out by hand in the comment
  immediately above the test, following that rule -- not by calling the
  function under test and asserting its own output.
* **The shipped SCS 24-hour distribution CSV**
  (``qdrainage/resources/scs_24hr_distributions.csv``), cited there as
  USDA-SCS TR-55 (2nd ed., 1986) Appendix B / NEH Part 630 Ch. 4. That file's
  header also carries an explicit provenance caveat: the implementing task
  could not reach the primary NRCS publication from this environment
  (outbound fetches were blocked; web search returned citations, not the
  tabulated digits), so the ordinates are a best-effort reconstruction from
  reference familiarity rather than a byte-for-byte transcription -- Type II
  carries the highest confidence of the four. The tests below check the
  *structural* properties every mass curve must have (monotonic, 0 at t=0, 1
  at t=24) plus the one specific ordinate (Type II, hour 12 -> 0.663) that is
  actually shipped in the CSV, so a future re-verification against the
  primary source has a concrete regression test to run against.
"""

from __future__ import annotations

import os
import tempfile

import pytest

from qdrainage.hydrology import idf, storms
from qdrainage.hydrology.errors import (
    DataFormatError,
    HydrologyError,
    InsufficientDataError,
    InvalidParameterError,
)

# ---------------------------------------------------------------------------
# Validation-case reference values -- see tests/conftest.py.
# ---------------------------------------------------------------------------

_EXPECTED_UNIFORM_PROFILE_FRACTION = 1.0 / 6.0

# ---------------------------------------------------------------------------
# Fixtures: synthetic IDF tables with exact, hand-computable block depths
# ---------------------------------------------------------------------------


def _idf_for_depths(durations_min, cumulative_depths_mm, return_period_yr=10.0):
    """Build a TabulatedIDF whose depth_mm(d, rp) is exactly the requested value.

    ``intensity = depth * 60 / duration``, so ``depth_mm(d, rp) == depth``
    exactly (up to float rounding) for every ``d`` in ``durations_min``. Used
    to give the alternating-block tests exact, hand-checkable block depths
    (the successive differences of ``cumulative_depths_mm``) instead of
    depths derived from an arbitrary formula.
    """
    intensities = tuple(
        (depth * 60.0 / duration,) for duration, depth in zip(durations_min, cumulative_depths_mm)
    )
    return idf.TabulatedIDF(
        durations_min=tuple(durations_min),
        return_periods_yr=(return_period_yr,),
        intensities_mm_per_hr=intensities,
        name="synthetic block-depth fixture",
    )


# ---------------------------------------------------------------------------
# Acceptance criterion: every generator's depths sum to the event total
# within 1e-9
# ---------------------------------------------------------------------------


def _all_profiles_for_sum_check(tmp_path):
    """One profile per family, for the sum-to-total acceptance test."""
    table = _idf_for_depths((10.0, 20.0, 30.0, 40.0), (10.0, 18.0, 24.0, 28.0))
    profiles = [storms.alternating_block_profile(table, 40.0, 10.0, 10.0)]
    for kind in storms.SCS_CURVE_KINDS:
        profiles.append(storms.scs_type_curve_profile(kind, 60.0))
    profiles.append(storms.uniform_profile(90.0, 15.0))

    csv_path = tmp_path / "user_curve.csv"
    csv_path.write_text(
        "time_fraction,cumulative_depth_fraction\n"
        "0.0,0.0\n0.25,0.15\n0.5,0.55\n0.75,0.85\n1.0,1.0\n"
    )
    profiles.append(storms.profile_from_csv(str(csv_path), timestep_min=15.0, duration_min=90.0))
    return profiles


@pytest.mark.parametrize("total_depth_mm", [1.0, 47.3, 250.0])
def test_every_profile_fractions_and_depths_sum_to_total(tmp_path, total_depth_mm):
    """Acceptance criterion: incremental depths sum to the total within 1e-9."""
    for profile in _all_profiles_for_sum_check(tmp_path):
        assert abs(sum(profile.fractions) - 1.0) <= storms.PROFILE_SUM_TOLERANCE
        depths = profile.depths_mm(total_depth_mm)
        assert abs(sum(depths) - total_depth_mm) <= 1e-9 * max(total_depth_mm, 1.0)
        # cumulative_depths_mm must also land exactly on the total at the end
        assert profile.cumulative_depths_mm(total_depth_mm)[-1] == pytest.approx(
            total_depth_mm, abs=1e-6
        )


def test_every_profile_passes_validate_profile(tmp_path):
    for profile in _all_profiles_for_sum_check(tmp_path):
        storms.validate_profile(profile)  # must not raise


# ---------------------------------------------------------------------------
# Alternating block: peak placement, worked by hand from the construction
# rule in the module docstring / task implementation notes.
# ---------------------------------------------------------------------------


def test_alternating_block_peak_centred_default():
    """Analytic check: peak-centred (default) placement.

    Durations 10/20/30/40 min, cumulative depths 10/18/24/28 mm ->
    block depths (successive differences) = [10, 8, 6, 4] mm.
    Sorted descending: [10, 8, 6, 4].

    n=4, peak_position=0.5 -> peak_index = round(0.5*3) = round(1.5) = 2
    (Python's round-half-to-even: 2 is the even neighbour of 1.5).
    right_slots = [3], left_slots = [1, 0].

    Placing largest-first, alternating right/left starting right:
        idx2 (peak)  = 10   (largest)
        idx3 (right) =  8   (2nd largest, immediately after the peak)
        idx1 (left)  =  6   (3rd largest, immediately before the peak)
        idx0 (left, spill: right_slots exhausted) = 4   (4th largest)

    Expected block order: [4, 6, 10, 8]; total = 28 mm; fractions =
    [4/28, 6/28, 10/28, 8/28].
    """
    table = _idf_for_depths((10.0, 20.0, 30.0, 40.0), (10.0, 18.0, 24.0, 28.0))
    profile = storms.alternating_block_profile(table, 40.0, 10.0, 10.0)

    expected = (4.0 / 28.0, 6.0 / 28.0, 10.0 / 28.0, 8.0 / 28.0)
    for actual, exp in zip(profile.fractions, expected):
        assert actual == pytest.approx(exp, abs=1e-9)
    assert profile.peak_position == pytest.approx(0.5)
    # The peak block (largest fraction) must sit at index 2.
    assert profile.fractions.index(max(profile.fractions)) == 2


def test_alternating_block_front_loaded_forces_full_spill():
    """Analytic check: peak_position=0.0 (front-loaded) forces every block to
    spill to the right, since there is no room to the left of index 0.

    Durations 10/20/30/40/50 min, cumulative depths 10/18/24/28/31 mm ->
    block depths = [10, 8, 6, 4, 3]. These are already sorted descending, so
    with the peak forced to index 0 and left_slots empty, every remaining
    block spills right in strictly descending order:

        idx0 (peak) = 10, idx1 = 8, idx2 = 6, idx3 = 4, idx4 = 3

    i.e. the chronological block order equals the sorted-descending order.
    """
    table = _idf_for_depths(
        (10.0, 20.0, 30.0, 40.0, 50.0), (10.0, 18.0, 24.0, 28.0, 31.0)
    )
    profile = storms.alternating_block_profile(table, 50.0, 10.0, 10.0, peak_position=0.0)

    total = 31.0
    expected = (10.0 / total, 8.0 / total, 6.0 / total, 4.0 / total, 3.0 / total)
    for actual, exp in zip(profile.fractions, expected):
        assert actual == pytest.approx(exp, abs=1e-9)


def test_alternating_block_off_centre_partial_spill():
    """Analytic check: peak near the left edge, forcing a partial spill once
    the single left slot is used up.

    6 blocks in chronological order with depths [5, 7, 9, 12, 15, 21] mm
    (cumulative 5, 12, 21, 33, 48, 69). Sorted descending: [21, 15, 12, 9, 7, 5].

    n=6, peak_position = 1/5 = 0.2 -> peak_index = round(0.2*5) = round(1.0) = 1.
    left_slots = [0] (one slot only), right_slots = [2, 3, 4, 5].

    Placing largest-first, alternating right/left starting right, spilling
    right once the single left slot is used:
        idx1 (peak)          = 21  (largest)
        idx2 (right)         = 15  (2nd largest)
        idx0 (left)          = 12  (3rd largest -- last left slot)
        idx3 (right)         =  9  (4th largest)
        idx4 (right, spill: left_slots exhausted) = 7  (5th largest)
        idx5 (right)         =  5  (6th largest, smallest)

    Expected chronological block order: [12, 21, 15, 9, 7, 5].
    """
    table = _idf_for_depths(
        (10.0, 20.0, 30.0, 40.0, 50.0, 60.0),
        (5.0, 12.0, 21.0, 33.0, 48.0, 69.0),
    )
    profile = storms.alternating_block_profile(table, 60.0, 10.0, 10.0, peak_position=0.2)

    total = 69.0
    expected = tuple(v / total for v in (12.0, 21.0, 15.0, 9.0, 7.0, 5.0))
    for actual, exp in zip(profile.fractions, expected):
        assert actual == pytest.approx(exp, abs=1e-9)
    assert profile.fractions.index(max(profile.fractions)) == 1


def test_alternating_block_end_loaded():
    """Analytic check: peak_position=1.0 mirrors the front-loaded case."""
    table = _idf_for_depths(
        (10.0, 20.0, 30.0, 40.0, 50.0), (10.0, 18.0, 24.0, 28.0, 31.0)
    )
    profile = storms.alternating_block_profile(table, 50.0, 10.0, 10.0, peak_position=1.0)

    total = 31.0
    expected = (3.0 / total, 4.0 / total, 6.0 / total, 8.0 / total, 10.0 / total)
    for actual, exp in zip(profile.fractions, expected):
        assert actual == pytest.approx(exp, abs=1e-9)


def test_alternating_block_peak_position_out_of_range_raises():
    table = _idf_for_depths((10.0, 20.0), (5.0, 9.0))
    with pytest.raises(InvalidParameterError):
        storms.alternating_block_profile(table, 20.0, 10.0, 10.0, peak_position=1.5)
    with pytest.raises(InvalidParameterError):
        storms.alternating_block_profile(table, 20.0, 10.0, 10.0, peak_position=-0.1)


def test_alternating_block_propagates_idf_range_error():
    """Out-of-range IDF coverage must propagate, not silently truncate."""
    table = _idf_for_depths((10.0, 20.0), (5.0, 9.0))
    with pytest.raises(Exception) as excinfo:
        storms.alternating_block_profile(table, 200.0, 10.0, 10.0)
    from qdrainage.hydrology.errors import IDFRangeError

    assert isinstance(excinfo.value, IDFRangeError)


# ---------------------------------------------------------------------------
# SCS Type I/IA/II/III: structural checks + one cited ordinate
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("kind", storms.SCS_CURVE_KINDS)
def test_scs_curve_is_monotonic_and_bounded(kind):
    """Every shipped SCS curve must start at 0, end at 1, and never decrease."""
    time_fraction, cumulative_fraction = storms.load_scs_dimensionless_curve(kind)

    assert time_fraction[0] == pytest.approx(0.0, abs=1e-9)
    assert time_fraction[-1] == pytest.approx(1.0, abs=1e-9)
    assert cumulative_fraction[0] == pytest.approx(0.0, abs=1e-9)
    assert cumulative_fraction[-1] == pytest.approx(1.0, abs=1e-9)

    for i in range(1, len(cumulative_fraction)):
        assert cumulative_fraction[i] >= cumulative_fraction[i - 1] - 1e-12
    for i in range(1, len(time_fraction)):
        assert time_fraction[i] > time_fraction[i - 1]


def test_scs_type_ii_hour_12_matches_shipped_value():
    """Cited value: USDA-SCS TR-55 (2nd ed., 1986), Appendix B -- the Type II
    24-hour distribution's cumulative fraction at hour 12 (storm midpoint) is
    the well-known ~0.66-0.67, reflecting the sharp mid-storm rise that
    dominates that distribution. This test pins the exact value shipped in
    ``qdrainage/resources/scs_24hr_distributions.csv`` (0.663 at time_hr=12.0,
    matching the CSV's own header citation) as a regression check, per the
    provenance caveat in that file and in this module's docstring.

    Tolerance: exact match to the shipped CSV value (this is a regression
    test against our own shipped data file, not an independent re-derivation).
    """
    time_fraction, cumulative_fraction = storms.load_scs_dimensionless_curve(
        storms.StormProfileKind.SCS_TYPE_II
    )
    index_at_hour_12 = time_fraction.index(pytest.approx(0.5, abs=1e-9))
    assert cumulative_fraction[index_at_hour_12] == pytest.approx(0.663, abs=1e-9)


def test_scs_type_curve_profile_rejects_non_scs_kind():
    with pytest.raises(InvalidParameterError):
        storms.scs_type_curve_profile(storms.StormProfileKind.UNIFORM, 60.0)


def test_load_scs_dimensionless_curve_rejects_non_scs_kind():
    with pytest.raises(InvalidParameterError):
        storms.load_scs_dimensionless_curve(storms.StormProfileKind.USER_CSV)


def test_scs_type_curve_profile_default_24h_has_48_half_hour_steps():
    profile = storms.scs_type_curve_profile(storms.StormProfileKind.SCS_TYPE_II, 30.0)
    assert profile.timestep_min == 30.0
    assert profile.n_steps == 48
    assert profile.duration_min == pytest.approx(storms.SCS_24H_DURATION_MIN)


# ---------------------------------------------------------------------------
# Uniform profile
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="Uniform Storm Profile",
    kind="analytic",
    source="Definitional: block fraction = timestep / duration",
    expected=_EXPECTED_UNIFORM_PROFILE_FRACTION,
    tolerance="abs 1e-9 (exact arithmetic)",
)
def test_uniform_profile_analytic_check(record_validation):
    """Analytic check: every fraction equals timestep/duration exactly.

    duration=90 min, timestep=15 min -> 6 blocks, each fraction = 15/90 =
    1/6.
    """
    profile = storms.uniform_profile(90.0, 15.0)
    record_validation(profile.fractions[0])
    assert profile.n_steps == 6
    for fraction in profile.fractions:
        assert fraction == pytest.approx(_EXPECTED_UNIFORM_PROFILE_FRACTION)
    assert profile.hyetograph_mm_per_hr(60.0) == pytest.approx((40.0,) * 6)


# ---------------------------------------------------------------------------
# User CSV: round trip and malformed-input rejection
# ---------------------------------------------------------------------------


def test_profile_from_csv_round_trip(tmp_path):
    path = tmp_path / "mass_curve.csv"
    path.write_text(
        "time_fraction,cumulative_depth_fraction\n"
        "0.0,0.0\n0.25,0.10\n0.5,0.60\n0.75,0.90\n1.0,1.0\n"
    )
    profile = storms.profile_from_csv(str(path), timestep_min=15.0, duration_min=60.0)

    assert profile.kind == storms.StormProfileKind.USER_CSV
    assert profile.n_steps == 4
    assert sum(profile.fractions) == pytest.approx(1.0, abs=1e-9)
    # Cumulative fraction at each output timestep must match the input curve
    # at those exact time fractions (0.25, 0.5, 0.75, 1.0), since the output
    # grid coincides with the input ordinates here.
    cumulative = profile.cumulative_fractions()
    assert cumulative[0] == pytest.approx(0.10)
    assert cumulative[1] == pytest.approx(0.60)
    assert cumulative[2] == pytest.approx(0.90)
    assert cumulative[3] == pytest.approx(1.0)


def test_profile_from_csv_skips_non_numeric_header():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "no_header.csv")
        with open(path, "w") as handle:
            handle.write("0.0,0.0\n0.5,0.5\n1.0,1.0\n")
        profile = storms.profile_from_csv(path, timestep_min=30.0, duration_min=60.0)
        assert sum(profile.fractions) == pytest.approx(1.0, abs=1e-9)


def test_profile_from_csv_requires_duration():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "curve.csv")
        with open(path, "w") as handle:
            handle.write("0.0,0.0\n1.0,1.0\n")
        with pytest.raises(InsufficientDataError):
            storms.profile_from_csv(path, timestep_min=15.0, duration_min=None)


def test_profile_from_csv_rejects_non_monotonic_cumulative_fraction(tmp_path):
    """Malformed input: cumulative fraction decreases partway through."""
    path = tmp_path / "bad_monotonic.csv"
    path.write_text("0.0,0.0\n0.3,0.30\n0.6,0.20\n1.0,1.0\n")
    with pytest.raises(HydrologyError):
        storms.profile_from_csv(str(path), timestep_min=15.0, duration_min=60.0)


def test_profile_from_csv_rejects_final_value_not_one(tmp_path):
    """Malformed input: the mass curve must end at cumulative fraction 1.0."""
    path = tmp_path / "bad_end.csv"
    path.write_text("0.0,0.0\n0.5,0.5\n1.0,0.9\n")
    with pytest.raises(HydrologyError):
        storms.profile_from_csv(str(path), timestep_min=15.0, duration_min=60.0)


def test_profile_from_csv_rejects_fraction_outside_0_1(tmp_path):
    """Malformed input: a cumulative fraction above 1.0 partway through.

    The implementation does not special-case an explicit "must be within
    0-1" bound; a value like 1.2 followed by the required final value of 1.0
    is caught instead as a monotonicity violation (1.0 < 1.2), which is the
    documented behaviour of :func:`~qdrainage.hydrology.storms.profile_from_cumulative_curve`.
    """
    path = tmp_path / "bad_range.csv"
    path.write_text("0.0,0.0\n0.5,1.2\n1.0,1.0\n")
    with pytest.raises(HydrologyError):
        storms.profile_from_csv(str(path), timestep_min=15.0, duration_min=60.0)


def test_profile_from_csv_rejects_unparseable_cell(tmp_path):
    path = tmp_path / "bad_cell.csv"
    path.write_text("0.0,0.0\n0.5,not_a_number\n1.0,1.0\n")
    with pytest.raises(DataFormatError):
        storms.profile_from_csv(str(path), timestep_min=15.0, duration_min=60.0)


def test_profile_from_cumulative_curve_rejects_start_not_zero():
    with pytest.raises(DataFormatError):
        storms.profile_from_cumulative_curve(
            (0.1, 0.5, 1.0), (0.1, 0.5, 1.0), 15.0, 60.0
        )


def test_profile_from_cumulative_curve_rejects_mismatched_lengths():
    with pytest.raises(DataFormatError):
        storms.profile_from_cumulative_curve((0.0, 1.0), (0.0, 0.5, 1.0), 15.0, 60.0)


# ---------------------------------------------------------------------------
# Degenerate cases
# ---------------------------------------------------------------------------


def test_single_block_uniform_profile():
    """Degenerate case: one block spanning the whole duration."""
    profile = storms.uniform_profile(15.0, 15.0)
    assert profile.n_steps == 1
    assert profile.fractions == (1.0,)
    storms.validate_profile(profile)


def test_single_block_alternating_block_profile():
    """Degenerate case: a single-block alternating-block storm is just the
    whole-duration depth as one block (there is nothing to rearrange)."""
    table = _idf_for_depths((15.0,), (10.0,))
    profile = storms.alternating_block_profile(table, 15.0, 10.0, 15.0)
    assert profile.n_steps == 1
    assert profile.fractions == pytest.approx((1.0,))
    assert profile.peak_position == pytest.approx(0.5)


def test_single_block_scs_profile_whole_24h():
    """Degenerate case: a single 1440-minute block covering the whole storm."""
    profile = storms.scs_type_curve_profile(
        storms.StormProfileKind.SCS_TYPE_II, storms.SCS_24H_DURATION_MIN
    )
    assert profile.n_steps == 1
    assert profile.fractions == pytest.approx((1.0,), abs=1e-9)


def test_duration_not_exact_multiple_of_timestep_raises():
    """Documented behaviour: a timestep that does not evenly divide the
    duration raises rather than being silently rounded."""
    with pytest.raises(InvalidParameterError):
        storms.uniform_profile(50.0, 15.0)
    with pytest.raises(InvalidParameterError):
        storms.scs_type_curve_profile(storms.StormProfileKind.SCS_TYPE_I, timestep_min=17.0)

    table = _idf_for_depths((10.0, 20.0), (5.0, 9.0))
    with pytest.raises(InvalidParameterError):
        storms.alternating_block_profile(table, 20.0, 10.0, 7.0)


# ---------------------------------------------------------------------------
# validate_profile
# ---------------------------------------------------------------------------


def test_validate_profile_rejects_bad_sum():
    bad = storms.StormProfile(
        kind=storms.StormProfileKind.UNIFORM,
        timestep_min=10.0,
        fractions=(0.5, 0.4),
    )
    with pytest.raises(DataFormatError):
        storms.validate_profile(bad)


def test_validate_profile_rejects_negative_fraction():
    bad = storms.StormProfile(
        kind=storms.StormProfileKind.UNIFORM,
        timestep_min=10.0,
        fractions=(1.2, -0.2),
    )
    with pytest.raises(DataFormatError):
        storms.validate_profile(bad)


def test_validate_profile_rejects_bad_peak_position():
    bad = storms.StormProfile(
        kind=storms.StormProfileKind.ALTERNATING_BLOCK,
        timestep_min=10.0,
        fractions=(0.5, 0.5),
        peak_position=1.5,
    )
    with pytest.raises(DataFormatError):
        storms.validate_profile(bad)


def test_validate_profile_rejects_empty_profile():
    bad = storms.StormProfile(
        kind=storms.StormProfileKind.UNIFORM, timestep_min=10.0, fractions=()
    )
    with pytest.raises(DataFormatError):
        storms.validate_profile(bad)


# ---------------------------------------------------------------------------
# resample
# ---------------------------------------------------------------------------


def test_resample_preserves_sum_and_duration():
    profile = storms.uniform_profile(60.0, 10.0)
    resampled = profile.resample(20.0)
    assert resampled.n_steps == 3
    assert resampled.duration_min == pytest.approx(profile.duration_min)
    assert sum(resampled.fractions) == pytest.approx(1.0, abs=1e-9)


def test_resample_preserves_peak_position():
    table = _idf_for_depths((10.0, 20.0, 30.0, 40.0), (10.0, 18.0, 24.0, 28.0))
    profile = storms.alternating_block_profile(table, 40.0, 10.0, 10.0, peak_position=0.5)
    resampled = profile.resample(20.0)
    assert resampled.peak_position == pytest.approx(0.5)
    assert sum(resampled.fractions) == pytest.approx(1.0, abs=1e-9)


def test_resample_rejects_non_dividing_timestep():
    profile = storms.uniform_profile(60.0, 10.0)
    with pytest.raises(InvalidParameterError):
        profile.resample(7.0)
