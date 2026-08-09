"""Tests for :mod:`qdrainage.gui.workflow` -- the pure workflow state
machine behind the QDrainage dock. No QGIS, no Qt: every prerequisite rule
described in the module's docstring is exercised directly here.
"""

from __future__ import annotations

from qdrainage.gui.workflow import (
    WORKFLOW_STEPS,
    BlockedReason,
    ModelState,
    WorkflowStep,
    compute_step_statuses,
    first_incomplete_step,
    status_for,
)


def _status_map(state: ModelState):
    return {status.step: status for status in compute_step_statuses(state)}


# ---------------------------------------------------------------------------
# Structural: one status per step, in order
# ---------------------------------------------------------------------------


def test_compute_step_statuses_covers_every_step_in_order():
    statuses = compute_step_statuses(ModelState())
    assert tuple(s.step for s in statuses) == WORKFLOW_STEPS


# ---------------------------------------------------------------------------
# Fresh, empty model
# ---------------------------------------------------------------------------


def test_fresh_model_only_register_dem_enabled():
    statuses = _status_map(ModelState())

    assert statuses[WorkflowStep.REGISTER_DEM].enabled is True
    assert statuses[WorkflowStep.REGISTER_DEM].complete is False
    assert statuses[WorkflowStep.REGISTER_DEM].blocked_reason is None

    for step in (
        WorkflowStep.DERIVE_TERRAIN,
        WorkflowStep.DEFINE_CATCHMENTS,
        WorkflowStep.ASSIGN_PARAMETERS,
        WorkflowStep.ASSIGN_RAINFALL,
        WorkflowStep.RUN,
        WorkflowStep.RESULTS,
    ):
        assert statuses[step].enabled is False
        assert statuses[step].complete is False


def test_fresh_model_blocked_reasons_name_the_dem():
    statuses = _status_map(ModelState())
    assert statuses[WorkflowStep.DERIVE_TERRAIN].blocked_reason == BlockedReason.NEEDS_DEM
    assert statuses[WorkflowStep.DEFINE_CATCHMENTS].blocked_reason == BlockedReason.NEEDS_DEM


# ---------------------------------------------------------------------------
# DEM registered
# ---------------------------------------------------------------------------


def test_dem_registered_unlocks_terrain_and_catchments():
    state = ModelState(dem_registered=True)
    statuses = _status_map(state)

    assert statuses[WorkflowStep.DERIVE_TERRAIN].enabled is True
    assert statuses[WorkflowStep.DEFINE_CATCHMENTS].enabled is True
    # Neither is complete yet.
    assert statuses[WorkflowStep.DERIVE_TERRAIN].complete is False
    assert statuses[WorkflowStep.DEFINE_CATCHMENTS].complete is False
    # Downstream steps remain locked.
    assert statuses[WorkflowStep.ASSIGN_PARAMETERS].enabled is False
    assert statuses[WorkflowStep.ASSIGN_PARAMETERS].blocked_reason == (
        BlockedReason.NEEDS_CATCHMENTS
    )


def test_define_catchments_does_not_require_terrain_derivation():
    """Manual drawing is the primary path: catchments must be definable
    with a DEM registered but terrain *not* derived."""
    state = ModelState(dem_registered=True, terrain_derived=False)
    status = status_for(WorkflowStep.DEFINE_CATCHMENTS, state)
    assert status.enabled is True


def test_register_dem_stays_enabled_once_complete():
    """Re-registering a (different) DEM must remain possible."""
    state = ModelState(dem_registered=True)
    status = status_for(WorkflowStep.REGISTER_DEM, state)
    assert status.enabled is True
    assert status.complete is True


# ---------------------------------------------------------------------------
# Catchments defined
# ---------------------------------------------------------------------------


def test_catchments_unlock_parameters_and_rainfall_independently():
    state = ModelState(dem_registered=True, has_catchments=True)
    statuses = _status_map(state)

    assert statuses[WorkflowStep.ASSIGN_PARAMETERS].enabled is True
    assert statuses[WorkflowStep.ASSIGN_RAINFALL].enabled is True
    # Neither requires the other to be complete first.
    assert statuses[WorkflowStep.ASSIGN_PARAMETERS].complete is False
    assert statuses[WorkflowStep.ASSIGN_RAINFALL].complete is False
    assert statuses[WorkflowStep.RUN].enabled is False


def test_rainfall_can_be_assigned_before_parameters():
    state = ModelState(
        dem_registered=True,
        has_catchments=True,
        rainfall_assigned=True,
        parameters_assigned=False,
    )
    status = status_for(WorkflowStep.ASSIGN_RAINFALL, state)
    assert status.complete is True
    # Run is still blocked on parameters alone.
    run_status = status_for(WorkflowStep.RUN, state)
    assert run_status.enabled is False
    assert run_status.blocked_reason == BlockedReason.NEEDS_PARAMETERS


def test_parameters_can_be_assigned_before_rainfall():
    state = ModelState(
        dem_registered=True,
        has_catchments=True,
        parameters_assigned=True,
        rainfall_assigned=False,
    )
    run_status = status_for(WorkflowStep.RUN, state)
    assert run_status.enabled is False
    assert run_status.blocked_reason == BlockedReason.NEEDS_RAINFALL


# ---------------------------------------------------------------------------
# Run gating: both prerequisites required
# ---------------------------------------------------------------------------


def test_run_blocked_when_neither_prerequisite_met():
    state = ModelState(dem_registered=True, has_catchments=True)
    status = status_for(WorkflowStep.RUN, state)
    assert status.enabled is False
    assert status.blocked_reason == BlockedReason.NEEDS_PARAMETERS_AND_RAINFALL


def test_run_enabled_once_parameters_and_rainfall_assigned():
    state = ModelState(
        dem_registered=True,
        has_catchments=True,
        parameters_assigned=True,
        rainfall_assigned=True,
    )
    status = status_for(WorkflowStep.RUN, state)
    assert status.enabled is True
    assert status.complete is False
    assert status.blocked_reason is None


# ---------------------------------------------------------------------------
# Results
# ---------------------------------------------------------------------------


def test_results_blocked_until_a_run_exists():
    state = ModelState(
        dem_registered=True,
        has_catchments=True,
        parameters_assigned=True,
        rainfall_assigned=True,
    )
    status = status_for(WorkflowStep.RESULTS, state)
    assert status.enabled is False
    assert status.blocked_reason == BlockedReason.NEEDS_RUN


def test_results_enabled_and_complete_once_run():
    state = ModelState(
        dem_registered=True,
        has_catchments=True,
        parameters_assigned=True,
        rainfall_assigned=True,
        has_run=True,
    )
    status = status_for(WorkflowStep.RESULTS, state)
    assert status.enabled is True
    assert status.complete is True


def test_fully_complete_model_every_step_enabled_and_complete():
    state = ModelState(
        dem_registered=True,
        terrain_derived=True,
        has_catchments=True,
        parameters_assigned=True,
        rainfall_assigned=True,
        has_run=True,
    )
    statuses = compute_step_statuses(state)
    assert all(s.enabled for s in statuses)
    assert all(s.complete for s in statuses)
    assert all(s.blocked_reason is None for s in statuses)


# ---------------------------------------------------------------------------
# status_for / first_incomplete_step
# ---------------------------------------------------------------------------


def test_status_for_matches_compute_step_statuses():
    state = ModelState(dem_registered=True)
    all_statuses = {s.step: s for s in compute_step_statuses(state)}
    for step in WORKFLOW_STEPS:
        assert status_for(step, state) == all_statuses[step]


def test_first_incomplete_step_fresh_model():
    assert first_incomplete_step(ModelState()) == WorkflowStep.REGISTER_DEM


def test_first_incomplete_step_advances_as_state_progresses():
    assert first_incomplete_step(ModelState(dem_registered=True)) == WorkflowStep.DERIVE_TERRAIN
    assert (
        first_incomplete_step(ModelState(dem_registered=True, terrain_derived=True))
        == WorkflowStep.DEFINE_CATCHMENTS
    )


def test_first_incomplete_step_none_when_all_complete():
    state = ModelState(
        dem_registered=True,
        terrain_derived=True,
        has_catchments=True,
        parameters_assigned=True,
        rainfall_assigned=True,
        has_run=True,
    )
    assert first_incomplete_step(state) is None
