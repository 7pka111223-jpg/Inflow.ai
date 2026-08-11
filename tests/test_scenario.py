"""Tests for :mod:`qdrainage.hydrology.scenario`.

These are structural/data-shape tests, not numerical worked examples -- there
is no formula to cite for a fingerprint hash or a dataclass dispatcher.
"""

from __future__ import annotations

import dataclasses
import os
import subprocess
import sys
from pathlib import Path

import pytest

from qdrainage.hydrology import (
    AMCCondition,
    DesignEvent,
    HydrographMethod,
    IaFormulation,
    Scenario,
    StormProfileKind,
    TabulatedIDF,
    TcMethod,
)
from qdrainage.hydrology.errors import DataFormatError, InvalidParameterError
from qdrainage.hydrology.scenario import (
    NO_UPLIFT,
    FINGERPRINT_FIELDS,
    build_storm_profile,
    design_intensity_mm_per_hr,
    design_storm_depths_mm,
    make_design_events,
    total_rainfall_depth_mm,
)

_REPO_ROOT = Path(__file__).resolve().parents[1]


def _make_idf() -> TabulatedIDF:
    """A small, made-up but internally consistent IDF table for structural
    tests. Not a published curve."""
    return TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0),
        return_periods_yr=(2.0, 10.0, 100.0),
        intensities_mm_per_hr=(
            (120.0, 160.0, 200.0),
            (100.0, 140.0, 180.0),
            (60.0, 90.0, 120.0),
            (40.0, 60.0, 85.0),
        ),
        name="test-idf",
    )


# ---------------------------------------------------------------------------
# DesignEvent.duration_hr
# ---------------------------------------------------------------------------


def test_design_event_duration_hr_converts_minutes():
    event = DesignEvent(return_period_yr=10.0, duration_min=90.0)
    assert event.duration_hr == pytest.approx(1.5)


# ---------------------------------------------------------------------------
# Scenario.fingerprint() -- field coverage
# ---------------------------------------------------------------------------


def test_fingerprint_is_a_stable_length_hex_digest():
    scenario = Scenario(id="s1", name="baseline")
    fingerprint = scenario.fingerprint()
    assert isinstance(fingerprint, str)
    assert fingerprint == fingerprint.lower()
    assert len(fingerprint) == 64  # sha256 hex digest
    int(fingerprint, 16)  # must parse as hex


def test_fingerprint_is_deterministic_for_repeated_calls():
    scenario = Scenario(id="s1", name="baseline")
    assert scenario.fingerprint() == scenario.fingerprint()


@pytest.mark.parametrize(
    ("excluded_field", "new_value"),
    [
        ("id", "a-different-id"),
        ("name", "a different name"),
        ("created_at_utc", "2026-01-01T00:00:00Z"),
        ("notes", "some free-text notes"),
    ],
)
def test_fingerprint_excludes_provenance_fields(excluded_field, new_value):
    baseline = Scenario(id="s1", name="baseline")
    changed = dataclasses.replace(baseline, **{excluded_field: new_value})
    assert baseline.fingerprint() == changed.fingerprint()


_FIELD_MUTATIONS = {
    "method": HydrographMethod.RATIONAL,
    "tc_method": TcMethod.SCS_LAG,
    "auto_tc_threshold_km2": 2.5,
    "min_tc_minutes": 10.0,
    "ia_formulation": IaFormulation.REVISED_0_05,
    "amc": AMCCondition.AMC_III,
    "apply_amc_conversion": True,
    "peak_rate_factor": 300.0,
    "idf_id": "idf-2",
    "storm_profile_kind": StormProfileKind.UNIFORM,
    "peak_position": 0.25,
    "user_profile_path": "/tmp/mass-curve.csv",
    "default_climate_uplift": 1.2,
    "timestep_min": 5.0,
    "timestep_fraction": 0.1,
    "extras": {"future_field": 42},
}


def test_every_fingerprint_field_is_covered_by_a_mutation_case():
    # Guards the parametrised test below against silently skipping a field
    # that was added to FINGERPRINT_FIELDS later without a mutation case.
    assert set(_FIELD_MUTATIONS) == set(FINGERPRINT_FIELDS)


@pytest.mark.parametrize("field_name", FINGERPRINT_FIELDS)
def test_fingerprint_changes_when_a_recorded_field_changes(field_name):
    baseline = Scenario(id="s1", name="baseline")
    changed = dataclasses.replace(baseline, **{field_name: _FIELD_MUTATIONS[field_name]})
    assert baseline.fingerprint() != changed.fingerprint(), (
        "mutating Scenario.{0} did not change the fingerprint".format(field_name)
    )


def test_fingerprint_is_insensitive_to_extras_key_order():
    a = Scenario(id="s1", name="n", extras={"a": 1, "b": 2})
    b = Scenario(id="s1", name="n", extras={"b": 2, "a": 1})
    assert a.fingerprint() == b.fingerprint()


def test_fingerprint_normalises_negative_zero_floats():
    a = Scenario(id="s1", name="n", peak_position=0.0)
    b = Scenario(id="s1", name="n", peak_position=-0.0)
    assert a.fingerprint() == b.fingerprint()


# ---------------------------------------------------------------------------
# Scenario.fingerprint() -- cross-process stability
# ---------------------------------------------------------------------------

_FINGERPRINT_SUBPROCESS_SCRIPT = (
    "from qdrainage.hydrology.scenario import Scenario\n"
    "scenario = Scenario(\n"
    "    id='s1', name='baseline', idf_id='idf-1',\n"
    "    extras={'z': 3, 'a': 1, 'm': 2},\n"
    ")\n"
    "print(scenario.fingerprint())\n"
)


def test_fingerprint_is_identical_across_processes_with_different_hash_seeds():
    """Guards against a fingerprint built on the salted builtin ``hash()``.

    ``PYTHONHASHSEED`` randomises ``hash()`` per interpreter run (for str,
    bytes and therefore ``dict``/``set`` iteration order); a fingerprint that
    relied on it, directly or indirectly (e.g. iterating a ``dict`` without
    sorting first), would differ between two runs of the same process with
    different seeds even though nothing about the scenario changed. Calling
    ``fingerprint()`` twice *within one process* would not catch that bug --
    both calls would share the one seed the interpreter picked at startup --
    so this spawns two real subprocesses, each pinned to a different
    ``PYTHONHASHSEED``, and compares their output.
    """
    env_seed_1 = dict(os.environ, PYTHONHASHSEED="1")
    env_seed_2 = dict(os.environ, PYTHONHASHSEED="98765")

    result_1 = subprocess.run(
        [sys.executable, "-c", _FINGERPRINT_SUBPROCESS_SCRIPT],
        cwd=str(_REPO_ROOT),
        env=env_seed_1,
        capture_output=True,
        text=True,
        check=True,
    )
    result_2 = subprocess.run(
        [sys.executable, "-c", _FINGERPRINT_SUBPROCESS_SCRIPT],
        cwd=str(_REPO_ROOT),
        env=env_seed_2,
        capture_output=True,
        text=True,
        check=True,
    )

    fingerprint_1 = result_1.stdout.strip()
    fingerprint_2 = result_2.stdout.strip()

    assert fingerprint_1, "subprocess produced no output: {0}".format(result_1.stderr)
    assert len(fingerprint_1) == 64
    assert fingerprint_1 == fingerprint_2

    # Sanity: confirm the two subprocesses really did run with different
    # hash seeds in effect (otherwise this test would pass even with the bug
    # this guards against, because both runs would coincidentally share a
    # seed). str hashing is what PYTHONHASHSEED salts.
    hash_seed_script = "print(hash('qdrainage-fingerprint-probe'))\n"
    hash_1 = subprocess.run(
        [sys.executable, "-c", hash_seed_script],
        cwd=str(_REPO_ROOT),
        env=env_seed_1,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    hash_2 = subprocess.run(
        [sys.executable, "-c", hash_seed_script],
        cwd=str(_REPO_ROOT),
        env=env_seed_2,
        capture_output=True,
        text=True,
        check=True,
    ).stdout.strip()
    assert hash_1 != hash_2, (
        "PYTHONHASHSEED=1 and PYTHONHASHSEED=98765 produced the same "
        "hash() value; this test environment cannot demonstrate hash-seed "
        "independence"
    )


# ---------------------------------------------------------------------------
# Scenario.to_dict() / from_dict()
# ---------------------------------------------------------------------------


def test_to_dict_returns_json_serialisable_primitives():
    import json

    scenario = Scenario(
        id="s1",
        name="baseline",
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        tc_method=TcMethod.KIRPICH,
        ia_formulation=IaFormulation.STANDARD_0_20,
        amc=AMCCondition.AMC_II,
        storm_profile_kind=StormProfileKind.ALTERNATING_BLOCK,
        extras={"a": 1},
    )
    data = scenario.to_dict()

    json.dumps(data)  # must not raise
    assert data["method"] == "scs_unit_hydrograph"
    assert data["tc_method"] == "kirpich"
    assert data["ia_formulation"] == "ia_0.20S"
    assert data["amc"] == "amc_ii"
    assert data["storm_profile_kind"] == "alternating_block"
    assert data["timestep_min"] is None
    assert data["extras"] == {"a": 1}


def test_from_dict_round_trips_to_dict():
    original = Scenario(
        id="s1",
        name="baseline",
        method=HydrographMethod.MODIFIED_RATIONAL,
        tc_method=TcMethod.TR55_SEGMENTS,
        min_tc_minutes=8.0,
        ia_formulation=IaFormulation.REVISED_0_05,
        amc=AMCCondition.AMC_I,
        apply_amc_conversion=True,
        peak_rate_factor=350.0,
        idf_id="idf-7",
        storm_profile_kind=StormProfileKind.SCS_TYPE_II,
        peak_position=0.4,
        default_climate_uplift=1.15,
        timestep_min=10.0,
        timestep_fraction=0.1,
        created_at_utc="2026-01-01T00:00:00Z",
        notes="test notes",
        extras={"k": "v"},
    )

    rebuilt = Scenario.from_dict(original.to_dict())

    assert rebuilt == original
    assert rebuilt.fingerprint() == original.fingerprint()


def test_from_dict_raises_data_format_error_on_missing_required_key():
    with pytest.raises(DataFormatError):
        Scenario.from_dict({"name": "no id"})
    with pytest.raises(DataFormatError):
        Scenario.from_dict({"id": "no-name"})


def test_from_dict_raises_data_format_error_on_unrecognised_enum_value():
    data = Scenario(id="s1", name="n").to_dict()
    data["tc_method"] = "not-a-real-method"
    with pytest.raises(DataFormatError):
        Scenario.from_dict(data)


def test_from_dict_applies_dataclass_defaults_for_missing_optional_keys():
    rebuilt = Scenario.from_dict({"id": "s1", "name": "n"})
    assert rebuilt == Scenario(id="s1", name="n")


# ---------------------------------------------------------------------------
# Scenario.describe()
# ---------------------------------------------------------------------------


def test_describe_names_tc_method_ia_ratio_amc_prf_and_uplift():
    scenario = Scenario(
        id="s1",
        name="n",
        tc_method=TcMethod.KIRPICH,
        min_tc_minutes=5.0,
        ia_formulation=IaFormulation.STANDARD_0_20,
        amc=AMCCondition.AMC_II,
        apply_amc_conversion=False,
        peak_rate_factor=484.0,
        default_climate_uplift=1.0,
    )
    lines = scenario.describe()

    assert isinstance(lines, tuple)
    joined = " | ".join(lines)
    assert "kirpich" in joined
    assert "5" in joined  # the floor, minutes
    assert "0.20" in joined  # Ia ratio
    assert "AMC II" in joined
    assert "no conversion" in joined
    assert "484" in joined
    assert "1.00" in joined  # uplift x1.00


def test_describe_reflects_amc_conversion_when_applied():
    scenario = Scenario(
        id="s1", name="n", amc=AMCCondition.AMC_III, apply_amc_conversion=True
    )
    joined = " | ".join(scenario.describe())
    assert "AMC III" in joined
    assert "converted" in joined


def test_describe_reflects_the_revised_ia_formulation():
    scenario = Scenario(id="s1", name="n", ia_formulation=IaFormulation.REVISED_0_05)
    joined = " | ".join(scenario.describe())
    assert "0.05" in joined


# ---------------------------------------------------------------------------
# Scenario.validate()
# ---------------------------------------------------------------------------


def test_validate_passes_for_the_default_scenario():
    Scenario(id="s1", name="n").validate()  # must not raise


def test_validate_rejects_negative_min_tc_minutes():
    with pytest.raises(InvalidParameterError):
        Scenario(id="s1", name="n", min_tc_minutes=-1.0).validate()


def test_validate_rejects_non_positive_peak_rate_factor():
    with pytest.raises(InvalidParameterError):
        Scenario(id="s1", name="n", peak_rate_factor=0.0).validate()


@pytest.mark.parametrize("bad_value", [-0.01, 1.01])
def test_validate_rejects_peak_position_outside_0_1(bad_value):
    with pytest.raises(InvalidParameterError):
        Scenario(id="s1", name="n", peak_position=bad_value).validate()


def test_validate_rejects_non_positive_default_climate_uplift():
    with pytest.raises(InvalidParameterError):
        Scenario(id="s1", name="n", default_climate_uplift=0.0).validate()


def test_validate_rejects_non_positive_timestep_min_when_set():
    with pytest.raises(InvalidParameterError):
        Scenario(id="s1", name="n", timestep_min=0.0).validate()


def test_validate_allows_timestep_min_none():
    Scenario(id="s1", name="n", timestep_min=None).validate()  # must not raise


@pytest.mark.parametrize("bad_value", [0.0, 1.01])
def test_validate_rejects_timestep_fraction_outside_0_1(bad_value):
    with pytest.raises(InvalidParameterError):
        Scenario(id="s1", name="n", timestep_fraction=bad_value).validate()


def test_validate_requires_user_profile_path_for_user_csv_kind():
    with pytest.raises(InvalidParameterError):
        Scenario(
            id="s1",
            name="n",
            storm_profile_kind=StormProfileKind.USER_CSV,
            user_profile_path=None,
        ).validate()

    Scenario(
        id="s1",
        name="n",
        storm_profile_kind=StormProfileKind.USER_CSV,
        user_profile_path="/tmp/mass-curve.csv",
    ).validate()  # must not raise


# ---------------------------------------------------------------------------
# make_design_events()
# ---------------------------------------------------------------------------


def test_make_design_events_builds_one_event_per_return_period_in_order():
    events = make_design_events([2.0, 10.0, 100.0], duration_min=60.0)
    assert [event.return_period_yr for event in events] == [2.0, 10.0, 100.0]
    assert all(event.duration_min == 60.0 for event in events)
    assert all(event.climate_uplift == NO_UPLIFT for event in events)


def test_make_design_events_applies_the_shared_uplift():
    events = make_design_events([10.0], duration_min=60.0, climate_uplift=1.2)
    assert events[0].climate_uplift == pytest.approx(1.2)


def test_make_design_events_rejects_empty_sequence():
    with pytest.raises(InvalidParameterError):
        make_design_events([], duration_min=60.0)


def test_make_design_events_rejects_non_positive_return_period():
    with pytest.raises(InvalidParameterError):
        make_design_events([10.0, 0.0], duration_min=60.0)


def test_make_design_events_rejects_non_positive_uplift():
    with pytest.raises(InvalidParameterError):
        make_design_events([10.0], duration_min=60.0, climate_uplift=0.0)


# ---------------------------------------------------------------------------
# total_rainfall_depth_mm / design_intensity_mm_per_hr
# ---------------------------------------------------------------------------


def test_total_rainfall_depth_mm_applies_uplift():
    idf = _make_idf()
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0, climate_uplift=1.0)
    uplifted_event = dataclasses.replace(event, climate_uplift=1.2)

    base_depth = total_rainfall_depth_mm(event, idf)
    uplifted_depth = total_rainfall_depth_mm(uplifted_event, idf)

    assert uplifted_depth == pytest.approx(base_depth * 1.2)


def test_total_rainfall_depth_mm_duration_override():
    idf = _make_idf()
    event = DesignEvent(return_period_yr=10.0, duration_min=999.0)
    # duration_min override replaces the event's own duration entirely.
    overridden = total_rainfall_depth_mm(event, idf, duration_min=60.0)
    direct = total_rainfall_depth_mm(
        DesignEvent(return_period_yr=10.0, duration_min=60.0), idf
    )
    assert overridden == pytest.approx(direct)


def test_design_intensity_mm_per_hr_applies_uplift():
    idf = _make_idf()
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0, climate_uplift=1.5)
    intensity = design_intensity_mm_per_hr(event, idf)
    no_uplift_intensity = idf.intensity(60.0, 10.0)
    assert intensity == pytest.approx(no_uplift_intensity * 1.5)


# ---------------------------------------------------------------------------
# build_storm_profile() dispatch
# ---------------------------------------------------------------------------


def test_build_storm_profile_dispatches_alternating_block():
    idf = _make_idf()
    scenario = Scenario(
        id="s1", name="n", storm_profile_kind=StormProfileKind.ALTERNATING_BLOCK
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)
    profile = build_storm_profile(scenario, event, idf, timestep_min=10.0)
    assert profile.kind == StormProfileKind.ALTERNATING_BLOCK
    assert sum(profile.fractions) == pytest.approx(1.0)


def test_build_storm_profile_dispatches_uniform():
    idf = _make_idf()
    scenario = Scenario(id="s1", name="n", storm_profile_kind=StormProfileKind.UNIFORM)
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)
    profile = build_storm_profile(scenario, event, idf, timestep_min=10.0)
    assert profile.kind == StormProfileKind.UNIFORM
    assert sum(profile.fractions) == pytest.approx(1.0)


def test_build_storm_profile_dispatches_scs_type_curve():
    idf = _make_idf()
    scenario = Scenario(
        id="s1", name="n", storm_profile_kind=StormProfileKind.SCS_TYPE_II
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=1440.0)
    profile = build_storm_profile(scenario, event, idf, timestep_min=60.0)
    assert profile.kind == StormProfileKind.SCS_TYPE_II
    assert sum(profile.fractions) == pytest.approx(1.0)


def test_build_storm_profile_user_csv_without_path_raises():
    idf = _make_idf()
    scenario = Scenario(
        id="s1",
        name="n",
        storm_profile_kind=StormProfileKind.USER_CSV,
        user_profile_path=None,
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)
    with pytest.raises(InvalidParameterError):
        build_storm_profile(scenario, event, idf, timestep_min=10.0)


def test_build_storm_profile_user_csv_loads_from_path(tmp_path):
    csv_path = tmp_path / "mass_curve.csv"
    csv_path.write_text(
        "time_fraction,cumulative_depth_fraction\n"
        "0.0,0.0\n"
        "0.5,0.6\n"
        "1.0,1.0\n"
    )
    idf = _make_idf()
    scenario = Scenario(
        id="s1",
        name="n",
        storm_profile_kind=StormProfileKind.USER_CSV,
        user_profile_path=str(csv_path),
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0)
    profile = build_storm_profile(scenario, event, idf, timestep_min=10.0)
    assert profile.kind == StormProfileKind.USER_CSV
    assert sum(profile.fractions) == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# design_storm_depths_mm()
# ---------------------------------------------------------------------------


def test_design_storm_depths_mm_sums_to_the_uplifted_total_depth():
    idf = _make_idf()
    scenario = Scenario(
        id="s1", name="n", storm_profile_kind=StormProfileKind.UNIFORM
    )
    event = DesignEvent(return_period_yr=10.0, duration_min=60.0, climate_uplift=1.3)

    depths = design_storm_depths_mm(scenario, event, idf, timestep_min=10.0)
    expected_total = total_rainfall_depth_mm(event, idf)

    assert sum(depths) == pytest.approx(expected_total)
