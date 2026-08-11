"""Tests for :mod:`qdrainage.gui.assumptions_text` -- the pure half of
task 4.4's assumptions strip: the clamped-catchment listing and the
composed strip text, including that a scenario differing in any one field
produces different text.
"""

from __future__ import annotations

import pytest

from qdrainage.gui.assumptions_text import (
    CLAMPED_CATCHMENTS_PREFIX,
    NO_CLAMPED_CATCHMENTS_TEXT,
    assumptions_strip_lines,
    assumptions_strip_text,
    clamped_catchment_names,
    clamped_catchments_line,
)
from qdrainage.hydrology.losses import AMCCondition, IaFormulation
from qdrainage.hydrology.results import CatchmentEventResult, RunResult
from qdrainage.hydrology.scenario import FINGERPRINT_FIELDS, HydrographMethod, Scenario
from qdrainage.hydrology.storms import StormProfileKind
from qdrainage.hydrology.tc import TcMethod


def _scenario(**overrides) -> Scenario:
    defaults = dict(id="s1", name="baseline", method=HydrographMethod.SCS_UNIT_HYDROGRAPH)
    defaults.update(overrides)
    return Scenario(**defaults)


def _catchment_result(
    catchment_id: str, catchment_name: str, return_period_yr: float, tc_floored: bool
) -> CatchmentEventResult:
    return CatchmentEventResult(
        run_id="run-1",
        catchment_id=catchment_id,
        catchment_name=catchment_name,
        return_period_yr=return_period_yr,
        duration_min=60.0,
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        area_m2=10000.0,
        peak_cumecs=1.0,
        tc_minutes=5.0 if tc_floored else 12.0,
        tc_method=TcMethod.KIRPICH,
        tc_raw_minutes=2.0 if tc_floored else 12.0,
        tc_floored=tc_floored,
    )


def _run_result(catchment_results, scenario=None) -> RunResult:
    scenario = scenario or _scenario()
    return_periods_yr = tuple(sorted({r.return_period_yr for r in catchment_results})) or (2.0,)
    catchment_ids = tuple(dict.fromkeys(r.catchment_id for r in catchment_results)) or ("c1",)
    return RunResult(
        run_id="run-1",
        scenario=scenario,
        scenario_fingerprint=scenario.fingerprint(),
        created_at_utc="2026-01-01T00:00:00Z",
        return_periods_yr=return_periods_yr,
        catchment_ids=catchment_ids,
        catchment_results=tuple(catchment_results),
    )


# ---------------------------------------------------------------------------
# clamped_catchment_names
# ---------------------------------------------------------------------------


def test_clamped_catchment_names_lists_only_floored_catchments():
    run_result = _run_result(
        [
            _catchment_result("c1", "Roof A", 2.0, tc_floored=True),
            _catchment_result("c2", "Roof B", 2.0, tc_floored=False),
        ]
    )
    assert clamped_catchment_names(run_result) == ("Roof A",)


def test_clamped_catchment_names_deduplicates_across_return_periods():
    run_result = _run_result(
        [
            _catchment_result("c1", "Roof A", 2.0, tc_floored=True),
            _catchment_result("c1", "Roof A", 100.0, tc_floored=True),
        ]
    )
    assert clamped_catchment_names(run_result) == ("Roof A",)


def test_clamped_catchment_names_empty_when_nothing_clamped():
    run_result = _run_result([_catchment_result("c1", "Roof A", 2.0, tc_floored=False)])
    assert clamped_catchment_names(run_result) == ()


def test_clamped_catchment_names_preserves_first_seen_order():
    run_result = _run_result(
        [
            _catchment_result("c2", "Second", 2.0, tc_floored=True),
            _catchment_result("c1", "First", 2.0, tc_floored=True),
        ]
    )
    assert clamped_catchment_names(run_result) == ("Second", "First")


# ---------------------------------------------------------------------------
# clamped_catchments_line -- an empty result must never read as missing info
# ---------------------------------------------------------------------------


def test_clamped_catchments_line_explicit_when_none_clamped():
    line = clamped_catchments_line(())
    assert line == NO_CLAMPED_CATCHMENTS_TEXT
    assert line != ""


def test_clamped_catchments_line_names_every_clamped_catchment():
    line = clamped_catchments_line(("Roof A", "Roof B"))
    assert line == CLAMPED_CATCHMENTS_PREFIX + "Roof A, Roof B"
    assert "Roof A" in line
    assert "Roof B" in line


# ---------------------------------------------------------------------------
# assumptions_strip_lines / assumptions_strip_text
# ---------------------------------------------------------------------------


def test_assumptions_strip_lines_equals_describe_plus_clamp_line():
    scenario = _scenario()
    lines = assumptions_strip_lines(scenario, ("Roof A",))
    assert lines[:-1] == tuple(scenario.describe())
    assert lines[-1] == clamped_catchments_line(("Roof A",))


def test_assumptions_strip_lines_defaults_to_no_clamps():
    scenario = _scenario()
    lines = assumptions_strip_lines(scenario)
    assert lines[-1] == NO_CLAMPED_CATCHMENTS_TEXT


def test_assumptions_strip_text_joins_lines_with_separator():
    scenario = _scenario()
    text = assumptions_strip_text(scenario, (), separator=" | ")
    assert text == " | ".join(assumptions_strip_lines(scenario, ()))
    assert "\n" not in text


def test_assumptions_strip_text_default_separator_is_newline():
    scenario = _scenario()
    text = assumptions_strip_text(scenario)
    assert text.count("\n") == len(assumptions_strip_lines(scenario)) - 1


def test_assumptions_strip_lines_changes_when_clamp_list_changes():
    scenario = _scenario()
    unclamped = assumptions_strip_text(scenario, ())
    clamped = assumptions_strip_text(scenario, ("Roof A",))
    assert unclamped != clamped


# ---------------------------------------------------------------------------
# Every scenario field that both participates in the fingerprint AND has a
# describe() line must be able to move the strip text -- the acceptance
# criterion "a scenario differing in any one field produces different strip
# text". This module renders exactly what Scenario.describe() produces
# (plus the clamp line) and deliberately does not add a second summary --
# see the module docstring -- so a fingerprinted field with no describe()
# line (``method``, ``idf_id``, ``peak_position``, ``user_profile_path``,
# ``extras``) cannot move this text either; that is describe()'s existing
# shape, not something this task changes, and is recorded explicitly below
# rather than silently skipped.
# ---------------------------------------------------------------------------

_FIELD_OVERRIDES = {
    "tc_method": TcMethod.SCS_LAG,
    "min_tc_minutes": 15.0,
    "ia_formulation": IaFormulation.REVISED_0_05,
    "amc": AMCCondition.AMC_III,
    "apply_amc_conversion": True,
    "peak_rate_factor": 300.0,
    "storm_profile_kind": StormProfileKind.UNIFORM,
    "default_climate_uplift": 1.3,
    "timestep_min": 2.0,
    "timestep_fraction": 0.05,
    # These four were originally in the "no describe() line" list below,
    # which meant the assumptions strip stayed identical while the numbers
    # changed underneath it. `method` was the serious one: switching
    # Rational to SCS changes every peak flow. describe() now covers them.
    "method": HydrographMethod.RATIONAL,
    "idf_id": "different-idf",
    "peak_position": 0.9,
}

# `user_profile_path` only reaches describe() when the profile kind is
# USER_CSV -- on any other kind it genuinely cannot move the text, which is
# correct rather than a gap. `extras` is a free-form bag with no defined
# rendering. Both still change the fingerprint, so a run made with either
# one different is still stored as a distinct scenario.
_FINGERPRINT_FIELDS_WITH_NO_DESCRIBE_LINE = (
    "user_profile_path",
    "extras",
    # Rendered only when tc_method is AUTO_BY_AREA -- on this baseline
    # (a named method) the threshold is genuinely inert, so it cannot move
    # the text. That it *does* appear under AUTO_BY_AREA is pinned
    # separately by test_auto_tc_threshold_appears_in_the_strip_under_auto.
    "auto_tc_threshold_km2",
)


@pytest.mark.parametrize("field_name", sorted(_FIELD_OVERRIDES))
def test_changing_one_scenario_field_changes_the_strip_text(field_name):
    baseline = _scenario()
    changed = _scenario(**{field_name: _FIELD_OVERRIDES[field_name]})

    baseline_text = assumptions_strip_text(baseline)
    changed_text = assumptions_strip_text(changed)

    assert baseline_text != changed_text, (
        "changing Scenario.{0!r} did not change the assumptions strip "
        "text".format(field_name)
    )


@pytest.mark.parametrize("field_name", _FINGERPRINT_FIELDS_WITH_NO_DESCRIBE_LINE)
def test_fingerprinted_fields_with_no_describe_line_do_not_move_the_strip(field_name):
    """The two remaining fields that change a scenario's fingerprint without
    moving the strip text, and why that is correct rather than a gap:
    ``user_profile_path`` is rendered only when the profile kind is
    USER_CSV (this baseline is not), and ``extras`` is a free-form bag with
    no defined rendering. Both still distinguish stored scenarios."""
    baseline = _scenario()
    overrides = {
        "user_profile_path": "/tmp/profile.csv",
        "extras": {"note": "differs"},
        "auto_tc_threshold_km2": 2.5,
    }
    changed = _scenario(**{field_name: overrides[field_name]})

    assert baseline.fingerprint() != changed.fingerprint()
    assert assumptions_strip_text(baseline) == assumptions_strip_text(changed)


def test_every_fingerprint_field_is_accounted_for():
    """Guards that the tested set plus the documented gap together cover
    every field :data:`FINGERPRINT_FIELDS` names, so a newly added field is
    never silently left out of both."""
    covered = set(_FIELD_OVERRIDES) | set(_FINGERPRINT_FIELDS_WITH_NO_DESCRIBE_LINE)
    assert covered == set(FINGERPRINT_FIELDS)


def test_auto_tc_threshold_appears_in_the_strip_under_auto():
    """Under AUTO_BY_AREA the strip must spell the rule out, not say "auto".

    The strip's whole purpose is letting a reader see which assumptions
    produced the numbers beside it. "Tc: auto" would say nothing about
    which formula ran on which catchment, so describe() renders the rule
    and the threshold, and a changed threshold changes the text.
    """
    auto = _scenario(tc_method=TcMethod.AUTO_BY_AREA)
    text = assumptions_strip_text(auto)

    assert "auto by area" in text
    assert "Kirpich" in text and "SCS lag" in text
    assert "0.8 km2" in text

    moved = _scenario(tc_method=TcMethod.AUTO_BY_AREA, auto_tc_threshold_km2=2.5)
    assert assumptions_strip_text(moved) != text
    assert "2.5 km2" in assumptions_strip_text(moved)
