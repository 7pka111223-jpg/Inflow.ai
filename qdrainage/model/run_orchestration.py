"""Run orchestration (task 5.2): compute a run, then persist it atomically.

A **run** is every catchment crossed with a set of return periods, computed
under one :class:`~qdrainage.hydrology.scenario.Scenario` -- see
:mod:`qdrainage.hydrology.results`'s module docstring. That module already
owns the per-catchment x per-return-period arithmetic
(:func:`~qdrainage.hydrology.results.run_scenario`, which dispatches to the
Rational, Modified Rational or SCS-CN path per
:attr:`~qdrainage.hydrology.scenario.Scenario.method`); this module does not
reimplement any of it. What this module adds is the one thing
:mod:`qdrainage.hydrology.results` cannot do without importing SQLite: tie
that pure computation to :meth:`~qdrainage.model.gpkg.ModelGeoPackage.persist_run`
so a run is computed and saved as a single logical operation, with
cancellation honoured *before* anything is written.

Cancellation and the "no partial run" guarantee
-------------------------------------------------
:func:`run_and_save` calls :func:`~qdrainage.hydrology.results.run_scenario`
first, entirely in memory -- it touches the database not at all. If
``is_cancelled`` trips at any point during that computation,
``run_scenario`` raises
:class:`~qdrainage.hydrology.errors.RunCancelledError` *before* returning
anything, so :func:`run_and_save` never reaches
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.persist_run` at all -- no
``scenarios`` row, no ``runs`` row, no ``hydrographs`` rows are ever
written. ``is_cancelled`` is checked once more immediately after
computation completes and before persistence begins, so a cancellation that
arrives in the (typically very short) gap between "computation finished"
and "write started" is still honoured. Persistence itself
(:meth:`~qdrainage.model.gpkg.ModelGeoPackage.persist_run`) is one SQL
transaction: scenario deduplication, the run row and every hydrograph row
either all commit together or, on any error, all roll back together, so
there is no window in which a partially-written run could be observed by
another reader of the same GeoPackage.

Progress and cancellation are plain callables
-----------------------------------------------
Exactly the convention :mod:`qdrainage.terrain` and
:mod:`qdrainage.hydrology.results` already use:
``progress(fraction_0_to_1, message)`` and ``is_cancelled() -> bool``, both
optional and free of any QGIS type. A Processing algorithm binds these to
``feedback.setProgress``/``feedback.isCanceled``; a dock action bound to a
``QgsTask`` binds them to ``task.setProgress``/``task.isCanceled``. Neither
QGIS type appears in this module, which is what lets the whole thing --
including the cancellation-leaves-no-partial-row guarantee -- be exercised
directly against a real :class:`~qdrainage.model.gpkg.ModelGeoPackage` with
no QGIS installed.

Standard library only, plus :mod:`qdrainage.hydrology` and this package's own
:mod:`~qdrainage.model.gpkg`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from typing import Optional, Sequence

from ..hydrology.catchment import Catchment
from ..hydrology.errors import RunCancelledError
from ..hydrology.idf import IDFCurve
from ..hydrology.results import (
    CancelledCallback,
    ProgressCallback,
    RunResult,
    run_scenario,
)
from ..hydrology.scenario import DesignEvent, Scenario
from .gpkg import ModelGeoPackage

__all__ = ["run_and_save"]


def run_and_save(
    model: ModelGeoPackage,
    catchments: Sequence[Catchment],
    scenario: Scenario,
    idf: IDFCurve,
    events: Sequence[DesignEvent],
    run_id: Optional[str] = None,
    progress: Optional[ProgressCallback] = None,
    is_cancelled: Optional[CancelledCallback] = None,
) -> RunResult:
    """Compute a run and persist it to ``model``, as one logical operation.

    See the module docstring for the cancellation and atomicity guarantees.
    This is the single entry point a Processing algorithm or a dock action
    should call for task 5.2 -- neither should call
    :func:`~qdrainage.hydrology.results.run_scenario` and
    :meth:`~qdrainage.model.gpkg.ModelGeoPackage.persist_run` separately,
    since the ``is_cancelled`` recheck between them is what closes the gap
    between "computed" and "about to write".

    Args:
        model: The open model GeoPackage to persist into.
        catchments: Catchments to compute, as
            :func:`~qdrainage.hydrology.results.run_scenario` expects.
        scenario: Every modelling choice for this run; captured into a
            ``scenarios`` row (reusing an existing one if its fingerprint
            already matches, per
            :meth:`~qdrainage.model.gpkg.ModelGeoPackage.persist_run`).
        idf: Rainfall source, no uplift baked in.
        events: Design events, normally one per return period.
        run_id: Identifier for the run; ``None`` mints one via
            :func:`~qdrainage.hydrology.results.new_run_id`.
        progress: Optional progress reporter, ``(fraction_0_to_1, message)``.
        is_cancelled: Optional cancellation probe, polled by
            ``run_scenario`` between catchments and once more by this
            function before persistence begins.

    Returns:
        The :class:`~qdrainage.hydrology.results.RunResult` that was
        computed and persisted.

    Raises:
        RunCancelledError: If ``is_cancelled`` returned ``True`` at any
            point up to and including the recheck before persistence --
            nothing is written to ``model`` in that case.
        InsufficientDataError: If a catchment is missing a parameter the
            scenario's method needs.
        IDFRangeError: If a required duration or return period is outside
            the IDF's coverage.
    """
    result = run_scenario(
        catchments,
        scenario,
        idf,
        events,
        run_id=run_id,
        store_hydrographs=True,
        progress=progress,
        is_cancelled=is_cancelled,
    )

    if is_cancelled is not None and is_cancelled():
        raise RunCancelledError(
            "run_and_save: cancelled after computation completed but "
            "before persistence began; nothing was written to the model"
        )

    model.persist_run(result)
    return result
