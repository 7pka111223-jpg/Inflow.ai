"""Tests for :mod:`qdrainage.gui.results.scenario_selector` -- the pure
run/scenario selection logic behind the results tabs' selector (task 5.4).
"""

from __future__ import annotations

from qdrainage.gui.results.scenario_selector import RunOption, SelectedRun, select_run
from qdrainage.hydrology.scenario import HydrographMethod, Scenario


def _scenario(name: str, method: HydrographMethod = HydrographMethod.SCS_UNIT_HYDROGRAPH) -> Scenario:
    return Scenario(id="scn-{0}".format(name), name=name, method=method)


# ---------------------------------------------------------------------------
# Empty options
# ---------------------------------------------------------------------------


def test_no_runs_is_not_found() -> None:
    result = select_run([], selected_run_id=None)
    assert result == SelectedRun(run_id=None, scenario=None, found=False)


def test_no_runs_with_a_selected_id_is_still_not_found() -> None:
    result = select_run([], selected_run_id="run-1")
    assert result.found is False
    assert result.run_id is None
    assert result.scenario is None


# ---------------------------------------------------------------------------
# Default selection (selected_run_id=None)
# ---------------------------------------------------------------------------


def test_none_selected_defaults_to_first_option() -> None:
    scenario_a = _scenario("A")
    scenario_b = _scenario("B")
    options = [("run-1", scenario_a), ("run-2", scenario_b)]

    result = select_run(options, selected_run_id=None)

    assert result.found is True
    assert result.run_id == "run-1"
    assert result.scenario is scenario_a


# ---------------------------------------------------------------------------
# Selecting a different run changes the result
# ---------------------------------------------------------------------------


def test_selecting_a_different_run_changes_the_result() -> None:
    scenario_a = _scenario("A", HydrographMethod.RATIONAL)
    scenario_b = _scenario("B", HydrographMethod.SCS_UNIT_HYDROGRAPH)
    options = [("run-1", scenario_a), ("run-2", scenario_b)]

    first = select_run(options, selected_run_id="run-1")
    second = select_run(options, selected_run_id="run-2")

    assert first.run_id == "run-1"
    assert first.scenario is scenario_a
    assert second.run_id == "run-2"
    assert second.scenario is scenario_b
    # The two selections genuinely differ.
    assert first.run_id != second.run_id
    assert first.scenario.method != second.scenario.method


def test_selecting_the_only_run_by_id_matches_the_default() -> None:
    scenario_a = _scenario("A")
    options = [("run-1", scenario_a)]

    by_default = select_run(options, selected_run_id=None)
    by_explicit_id = select_run(options, selected_run_id="run-1")

    assert by_default == by_explicit_id


# ---------------------------------------------------------------------------
# Unknown id
# ---------------------------------------------------------------------------


def test_unknown_run_id_is_not_found() -> None:
    options = [("run-1", _scenario("A")), ("run-2", _scenario("B"))]

    result = select_run(options, selected_run_id="run-does-not-exist")

    assert result.found is False
    assert result.run_id is None
    assert result.scenario is None


def test_unknown_run_id_does_not_fall_back_to_first_option() -> None:
    """An unknown id is a stale-selection error, not the same as 'no
    selection yet' -- it must not silently keep showing options[0]."""
    scenario_a = _scenario("A")
    options = [("run-1", scenario_a)]

    result = select_run(options, selected_run_id="run-stale")

    assert result.found is False
    assert result.run_id != "run-1"


# ---------------------------------------------------------------------------
# RunOption is a plain usable pairing (construction sanity)
# ---------------------------------------------------------------------------


def test_run_option_pairs_id_and_scenario() -> None:
    scenario_a = _scenario("A")
    option = RunOption(run_id="run-1", scenario=scenario_a)
    assert option.run_id == "run-1"
    assert option.scenario is scenario_a
