"""Tests for :mod:`qdrainage.hydrology.tc` and :mod:`qdrainage.hydrology.units`.

Every test whose expected value stands in for a "worked example" states its
source and tolerance in a comment immediately above the assertion, so a later
task can extract it mechanically for a validation document.

Where a genuinely published worked example could not be reproduced from
memory with confidence in every digit, the expected value is instead derived
directly and independently from the *published formula* (Kirpich 1940;
SCS/NRCS National Engineering Handbook, Part 630, Chapter 15 ("NEH-4"); TR-55,
USDA-NRCS 1986) using round test inputs, computed by hand in the comment
rather than by re-calling the implementation under test. These are labelled
"Analytic check" rather than attributed to a specific reproduced textbook
example, per instructions: do not fabricate a citation for a number that
cannot be confidently verified.

One genuine published worked example *is* reproduced in full: TR-55 (1986)
Example 3-1 (the Dyer County, Tennessee watershed), covering all three
TR-55 segment types plus their sum -- see the "TR-55 Example 3-1" section
below, where each test cites the source and states its tolerance relative to
the source's own rounding precision.
"""

from __future__ import annotations

import math

import pytest

from qdrainage.hydrology import tc, units
from qdrainage.hydrology.errors import InsufficientDataError, InvalidParameterError

# ---------------------------------------------------------------------------
# Kirpich
# ---------------------------------------------------------------------------


def test_kirpich_analytic_check():
    """Kirpich (1940): Tc = 0.0078 L^0.77 S^-0.385, L in ft, Tc in minutes.

    Analytic check (formula: Kirpich 1940, as reproduced in the module
    docstring and countless textbooks in this exact imperial form). Inputs:
    L = 1000 ft (304.8 m), S = 0.01 (1%). Expected value computed
    independently from the published imperial equation, not via the SI
    conversion path under test:

        Tc = 0.0078 * 1000**0.77 * 0.01**-0.385 = 9.377662... min

    Tolerance: 1%.
    """
    length_m = units.ft_to_m(1000.0)
    slope = 0.01

    expected_minutes = 0.0078 * 1000.0 ** 0.77 * 0.01 ** -0.385

    result = tc.kirpich_tc_minutes(length_m, slope)

    assert result == pytest.approx(expected_minutes, rel=0.01)
    assert result == pytest.approx(9.3777, rel=0.01)


def test_kirpich_rejects_nonpositive_length():
    with pytest.raises(InvalidParameterError):
        tc.kirpich_tc_minutes(0.0, 0.01)


def test_kirpich_rejects_nonpositive_slope():
    with pytest.raises(InvalidParameterError):
        tc.kirpich_tc_minutes(300.0, 0.0)
    with pytest.raises(InvalidParameterError):
        tc.kirpich_tc_minutes(300.0, -0.01)


# ---------------------------------------------------------------------------
# SCS lag
# ---------------------------------------------------------------------------


def test_scs_lag_minutes_analytic_check():
    """SCS (NRCS) lag equation, NEH-4:

        Tlag = L^0.8 (S + 1)^0.7 / (1900 Y^0.5)   (hours)
        S    = 1000 / CN - 10                     (inches)

    Analytic check (formula: SCS National Engineering Handbook, Part 630,
    Chapter 15). Inputs: L = 1000 ft (304.8 m), Y = 2% (slope = 0.02),
    CN = 80. Expected value computed independently from the published
    imperial/percent equation:

        S = 1000/80 - 10 = 2.5
        Tlag = 1000**0.8 * (2.5 + 1)**0.7 / (1900 * 2**0.5)
             = 0.224687... hours = 13.481254... minutes

    Tolerance: 1%.
    """
    length_m = units.ft_to_m(1000.0)
    slope = units.percent_to_slope_fraction(2.0)
    cn = 80.0

    potential_retention_in = 1000.0 / cn - 10.0
    expected_lag_hours = (
        1000.0 ** 0.8 * (potential_retention_in + 1.0) ** 0.7 / (1900.0 * 2.0 ** 0.5)
    )
    expected_lag_minutes = expected_lag_hours * 60.0

    result = tc.scs_lag_minutes(length_m, slope, cn)

    assert result == pytest.approx(expected_lag_minutes, rel=0.01)
    assert result == pytest.approx(13.4813, rel=0.01)


def test_scs_lag_tc_minutes_analytic_check():
    """Tc = Tlag / 0.6 (NEH-4), same inputs as test_scs_lag_minutes_analytic_check.

    Analytic check. Expected: 13.481254 / 0.6 = 22.468757 minutes. Tolerance: 1%.
    """
    length_m = units.ft_to_m(1000.0)
    slope = units.percent_to_slope_fraction(2.0)
    cn = 80.0

    expected_tc_minutes = 22.468757

    result = tc.scs_lag_tc_minutes(length_m, slope, cn)

    assert result == pytest.approx(expected_tc_minutes, rel=0.01)


def test_scs_lag_rejects_cn_out_of_range():
    with pytest.raises(InvalidParameterError):
        tc.scs_lag_minutes(300.0, 0.02, 29.9)
    with pytest.raises(InvalidParameterError):
        tc.scs_lag_minutes(300.0, 0.02, 100.1)


def test_scs_lag_rejects_nonpositive_length_or_slope():
    with pytest.raises(InvalidParameterError):
        tc.scs_lag_minutes(0.0, 0.02, 80.0)
    with pytest.raises(InvalidParameterError):
        tc.scs_lag_minutes(300.0, 0.0, 80.0)


# ---------------------------------------------------------------------------
# TR-55 sheet flow
# ---------------------------------------------------------------------------


def test_tr55_sheet_flow_analytic_check():
    """TR-55 sheet flow: Tt = 0.007 (n L)^0.8 / (P2^0.5 s^0.4), L in ft, P2 in in.

    Analytic check (formula: TR-55, USDA-NRCS, 1986, chapter 3). Inputs:
    n = 0.15, L = 100 ft (30.48 m), P2 = 3.6 in (91.44 mm), slope = 0.01.
    Expected value computed independently from the published imperial
    equation:

        Tt = 0.007 * (0.15*100)**0.8 / (3.6**0.5 * 0.01**0.4)
           = 0.203151... hours = 12.189083... minutes

    Tolerance: 1%.
    """
    segment = tc.SheetFlowSegment(
        length_m=units.ft_to_m(100.0),
        slope=0.01,
        mannings_n=0.15,
        p2_24h_mm=units.in_to_mm(3.6),
    )

    expected_hours = 0.007 * (0.15 * 100.0) ** 0.8 / (3.6 ** 0.5 * 0.01 ** 0.4)
    expected_minutes = expected_hours * 60.0

    result = tc.tr55_sheet_flow_minutes(segment)

    assert result == pytest.approx(expected_minutes, rel=0.01)
    assert result == pytest.approx(12.1891, rel=0.01)


def test_tr55_sheet_flow_caps_length_at_100ft_and_warns():
    """TR-55 limits sheet flow to the first 100 ft; longer lengths are capped
    (with a warning) rather than blocked, per the module docstring."""
    long_segment = tc.SheetFlowSegment(
        length_m=units.ft_to_m(500.0),
        slope=0.01,
        mannings_n=0.15,
        p2_24h_mm=units.in_to_mm(3.6),
    )
    capped_segment = tc.SheetFlowSegment(
        length_m=units.ft_to_m(100.0),
        slope=0.01,
        mannings_n=0.15,
        p2_24h_mm=units.in_to_mm(3.6),
    )

    with pytest.warns(UserWarning):
        long_result = tc.tr55_sheet_flow_minutes(long_segment)

    capped_result = tc.tr55_sheet_flow_minutes(capped_segment)

    assert long_result == pytest.approx(capped_result, rel=1e-9)


def test_tr55_sheet_flow_rejects_nonpositive_inputs():
    base = dict(length_m=30.48, slope=0.01, mannings_n=0.15, p2_24h_mm=91.44)

    with pytest.raises(InvalidParameterError):
        tc.tr55_sheet_flow_minutes(tc.SheetFlowSegment(**{**base, "length_m": 0.0}))
    with pytest.raises(InvalidParameterError):
        tc.tr55_sheet_flow_minutes(tc.SheetFlowSegment(**{**base, "slope": 0.0}))
    with pytest.raises(InvalidParameterError):
        tc.tr55_sheet_flow_minutes(tc.SheetFlowSegment(**{**base, "mannings_n": 0.0}))
    with pytest.raises(InvalidParameterError):
        tc.tr55_sheet_flow_minutes(tc.SheetFlowSegment(**{**base, "p2_24h_mm": 0.0}))


# ---------------------------------------------------------------------------
# TR-55 shallow concentrated flow
# ---------------------------------------------------------------------------


def test_tr55_shallow_concentrated_velocity_unpaved_analytic_check():
    """TR-55 figure 3-1, unpaved: V = 16.1345 * sqrt(slope), ft/s.

    Analytic check (formula: TR-55, USDA-NRCS, 1986, figure 3-1). Input:
    slope = 0.01. Expected: V = 16.1345 * sqrt(0.01) = 1.61345 ft/s
    = 0.491821... m/s. Tolerance: 1%.
    """
    expected_ft_per_s = 16.1345 * 0.01 ** 0.5
    expected_m_per_s = units.ft_per_s_to_m_per_s(expected_ft_per_s)

    result = tc.tr55_shallow_concentrated_velocity_m_per_s(0.01, tc.ShallowFlowSurface.UNPAVED)

    assert result == pytest.approx(expected_m_per_s, rel=0.01)


def test_tr55_shallow_concentrated_velocity_paved_analytic_check():
    """TR-55 figure 3-1, paved: V = 20.3282 * sqrt(slope), ft/s.

    Analytic check. Input: slope = 0.01. Expected: V = 20.3282 * sqrt(0.01)
    = 2.03282 ft/s. Tolerance: 1%.
    """
    expected_ft_per_s = 20.3282 * 0.01 ** 0.5
    expected_m_per_s = units.ft_per_s_to_m_per_s(expected_ft_per_s)

    result = tc.tr55_shallow_concentrated_velocity_m_per_s(0.01, tc.ShallowFlowSurface.PAVED)

    assert result == pytest.approx(expected_m_per_s, rel=0.01)


def test_tr55_shallow_concentrated_minutes_analytic_check():
    """Travel time Tt = L / V for a shallow-concentrated reach.

    Analytic check. Inputs: L = 1000 ft (304.8 m), unpaved, slope = 0.01.
    Expected: V = 1.61345 ft/s, Tt = 1000 / 1.61345 / 60 = 10.329832 min.
    Tolerance: 1%.
    """
    segment = tc.ShallowConcentratedSegment(
        length_m=units.ft_to_m(1000.0),
        slope=0.01,
        surface=tc.ShallowFlowSurface.UNPAVED,
    )

    expected_velocity_ft_per_s = 16.1345 * 0.01 ** 0.5
    expected_minutes = 1000.0 / expected_velocity_ft_per_s / 60.0

    result = tc.tr55_shallow_concentrated_minutes(segment)

    assert result == pytest.approx(expected_minutes, rel=0.01)
    assert result == pytest.approx(10.3298, rel=0.01)


def test_tr55_shallow_concentrated_velocity_rejects_nonpositive_slope():
    with pytest.raises(InvalidParameterError):
        tc.tr55_shallow_concentrated_velocity_m_per_s(0.0, tc.ShallowFlowSurface.PAVED)


# ---------------------------------------------------------------------------
# TR-55 channel flow (Manning)
# ---------------------------------------------------------------------------


def test_tr55_channel_velocity_analytic_check():
    """Manning's equation, SI form: V = (1/n) R^(2/3) s^(1/2), R in metres.

    Analytic check (formula: Manning's equation, standard SI form -- no
    imperial 1.49 coefficient is needed because R is already metric).
    Inputs: R = 0.5 m, slope = 0.01, n = 0.035. Expected:

        V = (1/0.035) * 0.5**(2/3) * 0.01**0.5 = 1.799887... m/s

    Tolerance: 1%.
    """
    expected_m_per_s = (1.0 / 0.035) * 0.5 ** (2.0 / 3.0) * 0.01 ** 0.5

    result = tc.tr55_channel_velocity_m_per_s(0.5, 0.01, 0.035)

    assert result == pytest.approx(expected_m_per_s, rel=0.01)
    assert result == pytest.approx(1.7999, rel=0.01)


def test_tr55_channel_flow_minutes_analytic_check():
    """Travel time Tt = L / V for a channel reach.

    Analytic check. Inputs: L = 500 m, R = 0.5 m, slope = 0.01, n = 0.035.
    Expected: V = 1.799887 m/s, Tt = 500 / 1.799887 / 60 = 4.629920 min.
    Tolerance: 1%.
    """
    segment = tc.ChannelSegment(
        length_m=500.0, slope=0.01, mannings_n=0.035, hydraulic_radius_m=0.5
    )

    expected_velocity = (1.0 / 0.035) * 0.5 ** (2.0 / 3.0) * 0.01 ** 0.5
    expected_minutes = 500.0 / expected_velocity / 60.0

    result = tc.tr55_channel_flow_minutes(segment)

    assert result == pytest.approx(expected_minutes, rel=0.01)
    assert result == pytest.approx(4.6299, rel=0.01)


def test_tr55_channel_velocity_rejects_nonpositive_inputs():
    with pytest.raises(InvalidParameterError):
        tc.tr55_channel_velocity_m_per_s(0.0, 0.01, 0.035)
    with pytest.raises(InvalidParameterError):
        tc.tr55_channel_velocity_m_per_s(0.5, 0.0, 0.035)
    with pytest.raises(InvalidParameterError):
        tc.tr55_channel_velocity_m_per_s(0.5, 0.01, 0.0)


# ---------------------------------------------------------------------------
# TR-55 three-segment total
# ---------------------------------------------------------------------------


def test_tr55_tc_minutes_sums_all_segments():
    """TR-55 Tc is the sum of every segment's travel time (TR-55 chapter 3).

    Analytic check: combines the sheet, shallow-concentrated and channel
    segments used in the individual segment tests above; the expected total
    is their independently computed sum (12.189083 + 10.329832 + 4.629920
    = 27.148835 minutes). Tolerance: 1%.
    """
    flow_path = tc.TR55FlowPath(
        sheet=(
            tc.SheetFlowSegment(
                length_m=units.ft_to_m(100.0),
                slope=0.01,
                mannings_n=0.15,
                p2_24h_mm=units.in_to_mm(3.6),
            ),
        ),
        shallow=(
            tc.ShallowConcentratedSegment(
                length_m=units.ft_to_m(1000.0),
                slope=0.01,
                surface=tc.ShallowFlowSurface.UNPAVED,
            ),
        ),
        channel=(
            tc.ChannelSegment(
                length_m=500.0, slope=0.01, mannings_n=0.035, hydraulic_radius_m=0.5
            ),
        ),
    )

    expected_total_minutes = 12.189083 + 10.329832 + 4.629920

    result = tc.tr55_tc_minutes(flow_path)

    assert result == pytest.approx(expected_total_minutes, rel=0.01)


def test_tr55_tc_minutes_rejects_empty_flow_path():
    with pytest.raises(InsufficientDataError):
        tc.tr55_tc_minutes(tc.TR55FlowPath())


def test_tr55_flow_path_total_length_m():
    flow_path = tc.TR55FlowPath(
        sheet=(tc.SheetFlowSegment(length_m=30.0, slope=0.01, mannings_n=0.15, p2_24h_mm=90.0),),
        shallow=(
            tc.ShallowConcentratedSegment(
                length_m=100.0, slope=0.01, surface=tc.ShallowFlowSurface.PAVED
            ),
        ),
        channel=(
            tc.ChannelSegment(length_m=200.0, slope=0.01, mannings_n=0.03, hydraulic_radius_m=0.4),
        ),
    )

    assert flow_path.total_length_m == pytest.approx(330.0)


# ---------------------------------------------------------------------------
# TR-55 Example 3-1 -- genuine published worked example
#
# Source: USDA Soil Conservation Service (now NRCS), "Urban Hydrology for
# Small Watersheds", Technical Release 55 (TR-55), 2nd ed., June 1986,
# Chapter 3, Example 3-1. A watershed in Dyer County, northwestern Tennessee;
# Tc is computed to outlet point D along path A-B-C-D.
#
# Published worksheet values (Tt, hours):
#   AB  sheet flow,              n=0.24, L=100 ft,  s=0.01,  P2=3.6 in -> 0.30
#   BC  shallow concentrated,    unpaved, L=1400 ft, s=0.01           -> 0.24
#   CD  channel (Manning),       n=0.05, area=27 ft2, wp=28.2 ft,
#                                 s=0.005, L=7300 ft                  -> 0.99
#   Total Tc                                                          -> 1.53
#
# Inputs are converted from the published imperial units to SI at the test
# boundary (ft_to_m, in_to_mm) -- exactly the conversion path a user's data
# takes through the GUI -- and passed to the SI-signature functions under
# test.
#
# Tolerance: the published Tt values are rounded to two decimal places in
# hours, so each carries roughly +/-0.005 hr of inherent rounding. A strict
# 1% relative band is *tighter* than that rounding for the two shorter
# segments (1% of 0.30 hr = 0.003 hr; 1% of 0.24 hr = 0.0024 hr), so those
# two assertions use an absolute tolerance of 0.005 hr instead, per the
# published precision, rather than silently loosening a "1%" label to mean
# something else. The channel segment and the total are asserted at a strict
# relative 1%, which is already looser than their rounding.
# ---------------------------------------------------------------------------


def test_tr55_example_3_1_sheet_flow_segment_ab():
    """TR-55 (1986) Example 3-1, segment AB (sheet flow). Published Tt = 0.30 hr.

    Computed value (0.2959 hr) differs from the published, rounded figure by
    about 1.37% -- entirely explained by the print rounding of "0.30" to two
    decimal places (+/-0.005 hr = +/-1.67% of 0.30 hr) -- so this assertion
    uses that absolute tolerance rather than a strict 1% relative one.
    """
    segment = tc.SheetFlowSegment(
        length_m=units.ft_to_m(100.0),
        slope=0.01,
        mannings_n=0.24,
        p2_24h_mm=units.in_to_mm(3.6),
    )

    published_hours = 0.30
    result_hours = tc.tr55_sheet_flow_minutes(segment) / 60.0

    assert result_hours == pytest.approx(published_hours, abs=0.005)


def test_tr55_example_3_1_shallow_concentrated_segment_bc():
    """TR-55 (1986) Example 3-1, segment BC (shallow concentrated, unpaved).

    Published Tt = 0.24 hr. Computed value differs by about 0.43%, within a
    strict 1% relative band.
    """
    segment = tc.ShallowConcentratedSegment(
        length_m=units.ft_to_m(1400.0),
        slope=0.01,
        surface=tc.ShallowFlowSurface.UNPAVED,
    )

    published_hours = 0.24
    result_hours = tc.tr55_shallow_concentrated_minutes(segment) / 60.0

    assert result_hours == pytest.approx(published_hours, rel=0.01)


def test_tr55_example_3_1_channel_segment_cd():
    """TR-55 (1986) Example 3-1, segment CD (channel, Manning).

    Published Tt = 0.99 hr, from R = area / wetted perimeter = 27 / 28.2 ft.
    The published worksheet uses the imperial Manning form with the rounded
    1.49 coefficient; this implementation uses the exact SI form (no
    coefficient, R in metres, mathematically equivalent up to the rounding of
    1.49 itself, since the true conversion factor is (ft/m)^(1/3) =
    1.485904...). Computed value differs from the published figure by about
    0.34%, within a strict 1% relative band.
    """
    hydraulic_radius_ft = 27.0 / 28.2
    segment = tc.ChannelSegment(
        length_m=units.ft_to_m(7300.0),
        slope=0.005,
        mannings_n=0.05,
        hydraulic_radius_m=units.ft_to_m(hydraulic_radius_ft),
    )

    published_hours = 0.99
    result_hours = tc.tr55_channel_flow_minutes(segment) / 60.0

    assert result_hours == pytest.approx(published_hours, rel=0.01)


def test_tr55_example_3_1_total_tc():
    """TR-55 (1986) Example 3-1, full three-segment path A-B-C-D.

    Published total Tc = 0.30 + 0.24 + 0.99 = 1.53 hr. Computed value
    (1.5303 hr) differs by about 0.017%, well within a strict 1% relative
    band -- the per-segment rounding partially cancels in the sum.
    """
    hydraulic_radius_ft = 27.0 / 28.2
    flow_path = tc.TR55FlowPath(
        sheet=(
            tc.SheetFlowSegment(
                length_m=units.ft_to_m(100.0),
                slope=0.01,
                mannings_n=0.24,
                p2_24h_mm=units.in_to_mm(3.6),
            ),
        ),
        shallow=(
            tc.ShallowConcentratedSegment(
                length_m=units.ft_to_m(1400.0),
                slope=0.01,
                surface=tc.ShallowFlowSurface.UNPAVED,
            ),
        ),
        channel=(
            tc.ChannelSegment(
                length_m=units.ft_to_m(7300.0),
                slope=0.005,
                mannings_n=0.05,
                hydraulic_radius_m=units.ft_to_m(hydraulic_radius_ft),
            ),
        ),
    )

    published_hours = 1.53
    result_hours = tc.tr55_tc_minutes(flow_path) / 60.0

    assert result_hours == pytest.approx(published_hours, rel=0.01)


# ---------------------------------------------------------------------------
# Minimum Tc floor
# ---------------------------------------------------------------------------


def test_apply_min_tc_floor_clamps_and_flags():
    """The 5-minute default floor clamps a short Kirpich Tc and sets the flag."""
    length_m = units.ft_to_m(50.0)
    slope = 0.5

    raw = tc.kirpich_tc_minutes(length_m, slope)
    assert raw < tc.DEFAULT_MIN_TC_MINUTES  # sanity: this case really is below the floor

    clamped, floored = tc.apply_min_tc_floor(raw)

    assert floored is True
    assert clamped == pytest.approx(tc.DEFAULT_MIN_TC_MINUTES)


def test_apply_min_tc_floor_does_not_clamp_above_floor():
    clamped, floored = tc.apply_min_tc_floor(12.0)

    assert floored is False
    assert clamped == pytest.approx(12.0)


def test_apply_min_tc_floor_custom_floor():
    clamped, floored = tc.apply_min_tc_floor(3.0, min_tc_minutes=10.0)

    assert floored is True
    assert clamped == pytest.approx(10.0)


# ---------------------------------------------------------------------------
# Dispatcher: time_of_concentration / tc_by_all_methods / summarise_tc_methods
# ---------------------------------------------------------------------------


def test_time_of_concentration_selects_method_and_reports_others():
    length_m = units.ft_to_m(1000.0)
    slope = 0.01
    cn = 80.0

    result = tc.time_of_concentration(
        method=tc.TcMethod.KIRPICH,
        longest_flow_path_m=length_m,
        path_slope=slope,
        cn=cn,
    )

    assert result.method == tc.TcMethod.KIRPICH
    assert result.raw_tc_minutes == pytest.approx(tc.kirpich_tc_minutes(length_m, slope))
    assert result.tc_minutes == pytest.approx(result.raw_tc_minutes)
    assert result.floored is False
    assert result.by_method[tc.TcMethod.KIRPICH] == pytest.approx(result.raw_tc_minutes)
    assert result.by_method[tc.TcMethod.SCS_LAG] == pytest.approx(
        tc.scs_lag_tc_minutes(length_m, slope, cn)
    )
    # TR-55 and user-defined had no inputs supplied.
    assert result.by_method[tc.TcMethod.TR55_SEGMENTS] is None
    assert result.by_method[tc.TcMethod.USER_DEFINED] is None
    assert len(result.notes) == 2


def test_time_of_concentration_applies_floor_after_selection():
    length_m = units.ft_to_m(50.0)
    slope = 0.5

    result = tc.time_of_concentration(
        method=tc.TcMethod.KIRPICH,
        longest_flow_path_m=length_m,
        path_slope=slope,
    )

    assert result.floored is True
    assert result.tc_minutes == pytest.approx(tc.DEFAULT_MIN_TC_MINUTES)
    assert result.raw_tc_minutes < tc.DEFAULT_MIN_TC_MINUTES


def test_time_of_concentration_user_defined():
    result = tc.time_of_concentration(method=tc.TcMethod.USER_DEFINED, user_tc_minutes=15.0)

    assert result.method == tc.TcMethod.USER_DEFINED
    assert result.tc_minutes == pytest.approx(15.0)
    assert result.floored is False


def test_time_of_concentration_raises_when_selected_method_missing_inputs():
    with pytest.raises(InsufficientDataError):
        tc.time_of_concentration(method=tc.TcMethod.KIRPICH)


def test_tc_by_all_methods_returns_every_method():
    values = tc.tc_by_all_methods(
        longest_flow_path_m=units.ft_to_m(1000.0), path_slope=0.01, cn=80.0
    )

    assert set(values.keys()) == {
        tc.TcMethod.KIRPICH,
        tc.TcMethod.SCS_LAG,
        tc.TcMethod.TR55_SEGMENTS,
        tc.TcMethod.USER_DEFINED,
    }
    assert values[tc.TcMethod.KIRPICH] is not None
    assert values[tc.TcMethod.SCS_LAG] is not None
    assert values[tc.TcMethod.TR55_SEGMENTS] is None
    assert values[tc.TcMethod.USER_DEFINED] is None


def test_summarise_tc_methods_formats_all_and_missing():
    by_method = tc.tc_by_all_methods(
        longest_flow_path_m=units.ft_to_m(1000.0), path_slope=0.01, cn=80.0
    )

    lines = tc.summarise_tc_methods(by_method)

    assert any(line.startswith("kirpich:") for line in lines)
    assert any(line.startswith("scs_lag:") for line in lines)
    assert any("tr55_segments: n/a" == line for line in lines)
    assert any("user_defined: n/a" == line for line in lines)


def test_lag_time_minutes():
    assert tc.lag_time_minutes(10.0) == pytest.approx(6.0)


# ---------------------------------------------------------------------------
# units.py -- round trips and boundary conversions
# ---------------------------------------------------------------------------


@pytest.mark.parametrize("value", [0.0, 1.0, 0.3048, 100.0, 12345.6789, 1e-6])
def test_length_round_trip(value):
    assert units.ft_to_m(units.m_to_ft(value)) == pytest.approx(value)
    assert units.m_to_ft(units.ft_to_m(value)) == pytest.approx(value)


@pytest.mark.parametrize("value", [0.0, 1.0, 500.0, 987654.321])
def test_area_round_trip(value):
    assert units.ha_to_m2(units.m2_to_ha(value)) == pytest.approx(value)
    assert units.acre_to_m2(units.m2_to_acre(value)) == pytest.approx(value)
    assert units.km2_to_m2(units.m2_to_km2(value)) == pytest.approx(value)


@pytest.mark.parametrize("value", [0.0, 1.0, 25.4, 300.0])
def test_depth_and_intensity_round_trip(value):
    assert units.in_to_mm(units.mm_to_in(value)) == pytest.approx(value)
    assert units.in_per_hr_to_mm_per_hr(units.mm_per_hr_to_in_per_hr(value)) == pytest.approx(
        value
    )


@pytest.mark.parametrize("value", [0.0, 1.0, 2.5, 1000.0])
def test_flow_and_volume_round_trip(value):
    assert units.cfs_to_cumecs(units.cumecs_to_cfs(value)) == pytest.approx(value)
    assert units.ft3_to_m3(units.m3_to_ft3(value)) == pytest.approx(value)
    assert units.ft_per_s_to_m_per_s(units.m_per_s_to_ft_per_s(value)) == pytest.approx(value)


@pytest.mark.parametrize("value", [0.0, 1.0, 60.0, 1440.0])
def test_time_round_trip(value):
    assert units.hours_to_minutes(units.minutes_to_hours(value)) == pytest.approx(value)
    assert units.seconds_to_minutes(units.minutes_to_seconds(value)) == pytest.approx(value)


def test_m_to_ft_known_value():
    """1 m = 3.280839895... ft (exact, by definition of the international foot)."""
    assert units.m_to_ft(1.0) == pytest.approx(3.280839895, rel=1e-9)


def test_ft_to_m_known_value():
    """1 ft = 0.3048 m (exact, by definition of the international foot)."""
    assert units.ft_to_m(1.0) == pytest.approx(0.3048, rel=1e-9)


def test_slope_percent_round_trip():
    for slope in (0.0, 0.001, 0.01, 0.5, 1.0):
        assert units.percent_to_slope_fraction(
            units.slope_fraction_to_percent(slope)
        ) == pytest.approx(slope)
    assert units.slope_fraction_to_percent(0.01) == pytest.approx(1.0)


def test_to_display_and_from_display_round_trip_si():
    value_m2 = 12345.0
    displayed = units.to_display(value_m2, units.Dimension.AREA, units.UnitSystem.SI)
    assert displayed == pytest.approx(1.2345)
    assert units.from_display(
        displayed, units.Dimension.AREA, units.UnitSystem.SI
    ) == pytest.approx(value_m2)


def test_to_display_and_from_display_round_trip_imperial():
    value_m = 100.0
    displayed = units.to_display(value_m, units.Dimension.LENGTH, units.UnitSystem.IMPERIAL)
    assert displayed == pytest.approx(units.m_to_ft(value_m))
    assert units.from_display(
        displayed, units.Dimension.LENGTH, units.UnitSystem.IMPERIAL
    ) == pytest.approx(value_m)


def test_unit_label_si_and_imperial():
    assert units.unit_label(units.Dimension.AREA, units.UnitSystem.SI) == "ha"
    assert units.unit_label(units.Dimension.AREA, units.UnitSystem.IMPERIAL) == "acre"
    assert units.unit_label(units.Dimension.TIME, units.UnitSystem.SI) == "min"
    assert units.unit_label(units.Dimension.TIME, units.UnitSystem.IMPERIAL) == "min"
