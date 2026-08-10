"""The QDrainage dock's workflow state machine, kept free of QGIS and Qt.

The dock renders one fixed sequence of steps:

    register DEM -> derive terrain -> define catchments -> assign
    parameters -> assign rainfall -> run -> results

Each step is enabled only once its prerequisites are met -- the dock must
not let a user, say, run a scenario before rainfall is assigned, or draw a
catchment before a DEM exists to draw it against. That gating logic is the
part of task 4.1 most likely to grow a bug and, unlike anything Qt-facing,
is trivial to test in a bare interpreter, so it lives here as pure
functions over a plain :class:`ModelState` snapshot rather than inside the
dock widget itself. :mod:`qdrainage.gui.dock` calls
:func:`compute_step_statuses` to decide what to render and leave enabled;
it does not duplicate any of this reasoning.

One prerequisite is deliberately *not* the naive "previous step complete"
chain: :data:`WorkflowStep.DEFINE_CATCHMENTS` depends on a DEM being
registered, not on terrain having been derived. Urban catchments are drawn
by hand from kerbs, roofs and gully positions (see the dock's module
docstring) -- manual drawing is the primary path, not something gated
behind an optional terrain-derivation step a practitioner may never run.

This module never renders anything and never picks translated text -- see
:class:`BlockedReason`, an enum rather than a formatted string, precisely
so :mod:`qdrainage.gui.dock` can map each member to its own literal
``self.tr(...)`` call rather than translating a string built at runtime.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Optional, Tuple

__all__ = [
    "WorkflowStep",
    "BlockedReason",
    "WORKFLOW_STEPS",
    "ModelState",
    "StepStatus",
    "compute_step_statuses",
    "status_for",
    "first_incomplete_step",
]


class WorkflowStep(str, Enum):
    """The dock's seven fixed workflow steps, in their canonical order."""

    REGISTER_DEM = "register_dem"
    DERIVE_TERRAIN = "derive_terrain"
    DEFINE_CATCHMENTS = "define_catchments"
    ASSIGN_PARAMETERS = "assign_parameters"
    ASSIGN_RAINFALL = "assign_rainfall"
    RUN = "run"
    RESULTS = "results"


WORKFLOW_STEPS: Tuple[WorkflowStep, ...] = (
    WorkflowStep.REGISTER_DEM,
    WorkflowStep.DERIVE_TERRAIN,
    WorkflowStep.DEFINE_CATCHMENTS,
    WorkflowStep.ASSIGN_PARAMETERS,
    WorkflowStep.ASSIGN_RAINFALL,
    WorkflowStep.RUN,
    WorkflowStep.RESULTS,
)
"""Every step, in the fixed display/prerequisite order. Kept as a single
tuple so both this module and the dock iterate in exactly one order."""


class BlockedReason(str, Enum):
    """Why a step is currently disabled, as a stable identifier rather than
    a message -- see the module docstring for why."""

    NEEDS_DEM = "needs_dem"
    NEEDS_CATCHMENTS = "needs_catchments"
    NEEDS_PARAMETERS = "needs_parameters"
    NEEDS_RAINFALL = "needs_rainfall"
    NEEDS_PARAMETERS_AND_RAINFALL = "needs_parameters_and_rainfall"
    NEEDS_RUN = "needs_run"


@dataclass(frozen=True)
class ModelState:
    """A snapshot of the facts the workflow gating depends on.

    Every field defaults to ``False`` (a brand-new, empty model), so
    ``ModelState()`` is always a valid "nothing done yet" starting point.
    The dock builds this from the open :class:`~qdrainage.model.gpkg.ModelGeoPackage`
    (and its own in-memory bookkeeping for the steps that are still
    placeholders, see the dock's module docstring) each time it needs to
    refresh the workflow display -- this dataclass is not itself stored
    anywhere, just derived and thrown away.
    """

    dem_registered: bool = False
    """``meta.dem_path`` is set on the open model."""

    terrain_derived: bool = False
    """Flow direction/accumulation has been derived from the registered DEM.

    Not tracked by the v1 model schema; the dock currently always passes
    ``False`` here, since terrain derivation is only informational in the
    workflow display and gates nothing else (see the module docstring on
    why catchment definition does not depend on it).
    """

    has_catchments: bool = False
    """``catchments`` has at least one row."""

    parameters_assigned: bool = False
    """Every catchment has the parameters a run needs (CN/C, Tc, ...).

    Placeholder for task 4.3 (catchment parameter derivation); the dock
    always passes ``False`` until that task lands.
    """

    rainfall_assigned: bool = False
    """A design event (return-period set, duration, climate uplift) has
    been saved.

    Set by the dock (task 5.1, :mod:`qdrainage.gui.rainfall_panel`) from
    whether the model's ``design_events`` table has at least one row --
    see :meth:`qdrainage.gui.dock.QDrainageDock._current_model_state`.
    """

    has_run: bool = False
    """At least one run has been produced.

    Placeholder for task 5.2 (the run action); the dock always passes
    ``False`` until that task lands.
    """


@dataclass(frozen=True)
class StepStatus:
    """The computed state of one workflow step.

    Attributes:
        step: Which step this is.
        enabled: Whether its prerequisites are currently met -- the dock
            should let the user act on this step (e.g. enable its button)
            exactly when this is ``True``.
        complete: Whether the step has already been done. A step can be
            both ``enabled`` and ``complete`` (e.g. a DEM is registered, and
            registering a different one is still allowed).
        blocked_reason: Why ``enabled`` is ``False``, or ``None`` when
            ``enabled`` is ``True``.
    """

    step: WorkflowStep
    enabled: bool
    complete: bool
    blocked_reason: Optional[BlockedReason] = None


def compute_step_statuses(state: ModelState) -> Tuple[StepStatus, ...]:
    """Compute every step's status from one :class:`ModelState` snapshot.

    Returns:
        One :class:`StepStatus` per member of :data:`WORKFLOW_STEPS`, in
        that order.
    """
    statuses = []

    # 1. Register DEM -- the entry point; always available.
    statuses.append(
        StepStatus(step=WorkflowStep.REGISTER_DEM, enabled=True, complete=state.dem_registered)
    )

    # 2. Derive terrain -- needs a DEM to run flow direction/accumulation on.
    if state.dem_registered:
        statuses.append(
            StepStatus(
                step=WorkflowStep.DERIVE_TERRAIN, enabled=True, complete=state.terrain_derived
            )
        )
    else:
        statuses.append(
            StepStatus(
                step=WorkflowStep.DERIVE_TERRAIN,
                enabled=False,
                complete=False,
                blocked_reason=BlockedReason.NEEDS_DEM,
            )
        )

    # 3. Define catchments -- manual drawing is the primary path (see the
    #    module docstring), so this depends only on the DEM being
    #    registered, never on terrain having been derived.
    if state.dem_registered:
        statuses.append(
            StepStatus(
                step=WorkflowStep.DEFINE_CATCHMENTS, enabled=True, complete=state.has_catchments
            )
        )
    else:
        statuses.append(
            StepStatus(
                step=WorkflowStep.DEFINE_CATCHMENTS,
                enabled=False,
                complete=False,
                blocked_reason=BlockedReason.NEEDS_DEM,
            )
        )

    # 4. Assign parameters -- needs at least one catchment to assign to.
    if state.has_catchments:
        statuses.append(
            StepStatus(
                step=WorkflowStep.ASSIGN_PARAMETERS,
                enabled=True,
                complete=state.parameters_assigned,
            )
        )
    else:
        statuses.append(
            StepStatus(
                step=WorkflowStep.ASSIGN_PARAMETERS,
                enabled=False,
                complete=False,
                blocked_reason=BlockedReason.NEEDS_CATCHMENTS,
            )
        )

    # 5. Assign rainfall -- an IDF curve / storm profile selection is
    #    independent of any one catchment's own parameters, so this needs
    #    only that catchments exist (something to eventually run against),
    #    not that step 4 has finished first -- the two may proceed in
    #    either order.
    if state.has_catchments:
        statuses.append(
            StepStatus(
                step=WorkflowStep.ASSIGN_RAINFALL, enabled=True, complete=state.rainfall_assigned
            )
        )
    else:
        statuses.append(
            StepStatus(
                step=WorkflowStep.ASSIGN_RAINFALL,
                enabled=False,
                complete=False,
                blocked_reason=BlockedReason.NEEDS_CATCHMENTS,
            )
        )

    # 6. Run -- the one step with two independent prerequisites.
    if state.parameters_assigned and state.rainfall_assigned:
        statuses.append(StepStatus(step=WorkflowStep.RUN, enabled=True, complete=state.has_run))
    else:
        if not state.parameters_assigned and not state.rainfall_assigned:
            reason = BlockedReason.NEEDS_PARAMETERS_AND_RAINFALL
        elif not state.parameters_assigned:
            reason = BlockedReason.NEEDS_PARAMETERS
        else:
            reason = BlockedReason.NEEDS_RAINFALL
        statuses.append(
            StepStatus(step=WorkflowStep.RUN, enabled=False, complete=False, blocked_reason=reason)
        )

    # 7. Results -- needs a completed run. Once available it is always both
    #    enabled and complete: there is nothing further to "do" for this
    #    step short of running again (step 6), which does not un-complete it.
    if state.has_run:
        statuses.append(StepStatus(step=WorkflowStep.RESULTS, enabled=True, complete=True))
    else:
        statuses.append(
            StepStatus(
                step=WorkflowStep.RESULTS,
                enabled=False,
                complete=False,
                blocked_reason=BlockedReason.NEEDS_RUN,
            )
        )

    return tuple(statuses)


def status_for(step: WorkflowStep, state: ModelState) -> StepStatus:
    """Convenience: the single :class:`StepStatus` for one step.

    Equivalent to filtering :func:`compute_step_statuses`, for a caller
    that only cares about one step (e.g. the dock deciding whether to
    enable just the "Draw catchment" button).
    """
    for status in compute_step_statuses(state):
        if status.step == step:
            return status
    raise ValueError("status_for: unknown step {0!r}".format(step))  # pragma: no cover


def first_incomplete_step(state: ModelState) -> Optional[WorkflowStep]:
    """The first step, in :data:`WORKFLOW_STEPS` order, that is not
    complete -- what the dock should point the user at next.

    Returns:
        The step, or ``None`` if every step is complete.
    """
    for status in compute_step_statuses(state):
        if not status.complete:
            return status.step
    return None
