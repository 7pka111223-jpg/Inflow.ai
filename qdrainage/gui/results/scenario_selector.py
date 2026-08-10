"""Scenario/run selection logic backing the results tabs' selector: pure
logic (task 5.4).

A model can hold many runs (:meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids`),
each against its own :class:`~qdrainage.hydrology.scenario.Scenario`
snapshot. The results tabs let the user pick which run's numbers are on
screen via a combo box, so two runs can be compared by switching between
them and reading the Summary/Hydrographs/Controls tabs and the assumptions
strip for each in turn. This module is the pure "which run is selected"
decision -- given the runs on offer and a chosen id, which one (if any) to
display -- factored out so it can be genuinely unit tested without a
``QComboBox`` in the loop (see :mod:`qdrainage.gui.results`'s package
docstring).

The run's full numeric results (its :class:`~qdrainage.hydrology.results.RunResult`)
are not looked up here -- this module only ever sees the lightweight
``(run_id, scenario)`` pairs a caller already has in hand (e.g. from a
session cache of completed runs, or from
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_scenario` per
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run`). Handing back a
whole ``RunResult`` here would tie this module to
:mod:`qdrainage.model.gpkg`/SQLite for no benefit; the container widget
looks the selected id up in its own cache once this module has decided which
id that is.

Imports: :mod:`qdrainage.hydrology.scenario`. No QGIS, no Qt, no NumPy, no
SQLite.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

from ...hydrology.scenario import Scenario

__all__ = ["RunOption", "SelectedRun", "select_run"]


@dataclass(frozen=True)
class RunOption:
    """One entry offered by the scenario selector."""

    run_id: str
    """The run's identifier."""

    scenario: Scenario
    """The scenario snapshot that run was computed under."""


@dataclass(frozen=True)
class SelectedRun:
    """The result of resolving a selector choice against the runs on offer."""

    run_id: Optional[str]
    """The resolved run id, or ``None`` if nothing could be resolved (no
    runs on offer, or ``selected_run_id`` names a run not in the list)."""

    scenario: Optional[Scenario]
    """The resolved run's scenario, or ``None`` alongside ``run_id is None``."""

    found: bool
    """``True`` iff a run was actually resolved. ``False`` means the caller
    asked for an id not present in ``options`` -- typically because the
    model was switched, or the previously selected run's row no longer
    exists -- and the widget should fall back to its own placeholder rather
    than silently keep showing the last-displayed numbers."""


def select_run(
    options: Sequence[Tuple[str, Scenario]], selected_run_id: Optional[str]
) -> SelectedRun:
    """Resolve a scenario-selector choice against the runs on offer.

    Args:
        options: ``(run_id, scenario)`` pairs, in the order they are offered
            to the user (normally most-recently-completed first -- see the
            container widget, which builds this list). May be empty (no
            runs yet).
        selected_run_id: The id the selector currently has chosen, or
            ``None`` to mean "no explicit choice yet" -- in which case the
            first entry of ``options`` is selected by default, since that is
            what a freshly populated combo box shows. This is deliberately
            different from "an id that used to be valid and no longer is"
            (see :attr:`SelectedRun.found`): a genuinely absent choice must
            not read as an error.

    Returns:
        A :class:`SelectedRun`. ``options`` empty always yields
        ``found=False``, ``run_id=None``, ``scenario=None`` -- there is
        nothing to select. ``selected_run_id`` naming a run present in
        ``options`` yields that run, ``found=True``. ``selected_run_id``
        naming a run *not* present in ``options`` (a stale id) yields
        ``found=False``, ``run_id=None``, ``scenario=None`` -- the caller
        must not keep displaying numbers for a run it can no longer name.
    """
    if not options:
        return SelectedRun(run_id=None, scenario=None, found=False)

    if selected_run_id is None:
        default_run_id, default_scenario = options[0]
        return SelectedRun(run_id=default_run_id, scenario=default_scenario, found=True)

    for run_id, scenario in options:
        if run_id == selected_run_id:
            return SelectedRun(run_id=run_id, scenario=scenario, found=True)

    return SelectedRun(run_id=None, scenario=None, found=False)
