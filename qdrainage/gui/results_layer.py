"""Results-to-layer join: pure logic (task 4.4).

A run's peak flows are projected back onto the ``catchments`` layer as one
column per return period, so the map itself becomes the most persuasive
output this plugin produces. Everything in this module is plain Python
operating on :class:`~qdrainage.hydrology.results.RunResult` -- no
``qgis``, no ``PyQt`` -- so the column-naming convention and the
results-to-row mapping can be genuinely unit tested in an environment with
no QGIS installed. The half that actually writes to a ``QgsVectorLayer``
lives in :mod:`qdrainage.gui.results_join` and is *not* exercised by this
repository's test suite; see that module's docstring.

Column naming
--------------
:func:`q_field_name` is the one place this convention is decided, so no
other code should re-derive it:

* An integer-valued return period formats with no decimal point:
  ``2 -> "Q_2"``, ``5 -> "Q_5"``, ``10 -> "Q_10"``, ``100 -> "Q_100"``.
* A non-integer return period has its decimal point replaced with an
  underscore, because ``.`` is not a valid field-name character in every
  format QDrainage might ever target (notably shapefile/DBF, even though
  v1 only ever writes GeoPackage): ``1.5 -> "Q_1_5"``.

This plugin's only supported model format is GeoPackage
(:mod:`qdrainage.model.gpkg`), whose SQLite column names have no practical
length limit, so field names are written in full, untruncated. The classic
10-character shapefile/DBF field-name limit is **not** enforced anywhere in
this module -- :data:`SHAPEFILE_FIELD_NAME_LIMIT` and
:func:`fits_field_name_limit` exist only so a *future* shapefile export
path (out of scope here) can be told which of a run's field names would
need truncating before it invents its own truncation/collision scheme.

Overwrite policy
------------------
Runs are versioned and never overwritten in the model GeoPackage (see
:mod:`qdrainage.hydrology.results`): a new run always gets a new
``run_id``, and nothing rewrites an old one's stored results. The
*catchments layer's* ``Q_*`` columns are a different thing: a projection of
whichever single run was most recently joined onto the map, not a stored
result. So when ``Q_2`` already exists on the layer from an earlier join,
:func:`plan_join_fields` puts it in ``fields_to_overwrite`` and the join
overwrites it in place -- this is a correct, intentional refresh of the
map's projection, not data loss, precisely because the underlying run data
it was drawn from is still safe and unaffected in the model GeoPackage.
Every *other* existing layer column -- ``name``, ``area_m2``, a ``Q_*`` for
a return period this run does not include, or anything else a user or
another tool put there -- is left completely untouched; this module never
even inspects those values, let alone reports or changes them.

Imports: :mod:`qdrainage.hydrology.results` only. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, Tuple

from ..hydrology.results import RunResult

__all__ = [
    "Q_FIELD_PREFIX",
    "SHAPEFILE_FIELD_NAME_LIMIT",
    "QML_FIELD_PLACEHOLDER",
    "q_field_name",
    "fits_field_name_limit",
    "JoinField",
    "join_fields_for_run",
    "build_peak_flow_rows",
    "FieldPlan",
    "plan_join_fields",
    "substitute_qml_field",
]

Q_FIELD_PREFIX = "Q_"
"""Prefix every peak-flow join column carries, before the return period."""

SHAPEFILE_FIELD_NAME_LIMIT = 10
"""The classic DBF/shapefile attribute-name length limit, characters.

Informational only -- see the module docstring's "Column naming" section.
GeoPackage, the only format this module ever writes to, has no such limit.
"""

QML_FIELD_PLACEHOLDER = "__Q_FIELD__"
"""Placeholder attribute name inside ``peak_flow.qml``.

The shipped style is graduated on this token rather than on a real field
name, because which return period's column the user wants rendered is only
known at *apply* time, after a run has produced its ``Q_*`` columns --
never at ship time. :func:`substitute_qml_field` performs the swap.
"""


def q_field_name(return_period_yr: float) -> str:
    """The catchments-layer column name for one return period's peak flow.

    See the module docstring's "Column naming" section for the convention
    this pins: an integer-valued return period gives e.g. ``"Q_2"``, a
    non-integer one gives e.g. ``"Q_1_5"`` (``1.5 -> "Q_1_5"``).

    Args:
        return_period_yr: Return period, years. Must be positive -- a
            design event's return period is never zero or negative (see
            :func:`~qdrainage.hydrology.scenario.make_design_events`, which
            already rejects that upstream).

    Returns:
        A field name such as ``"Q_2"``, ``"Q_100"`` or ``"Q_1_5"``.

    Raises:
        ValueError: If ``return_period_yr`` is not positive.
    """
    if return_period_yr <= 0:
        raise ValueError(
            "q_field_name: return_period_yr must be positive, got "
            "{0!r}".format(return_period_yr)
        )
    # "%g" drops a trailing ".0" for integer-valued floats (2.0 -> "2") and
    # otherwise gives the shortest round-tripping decimal representation
    # (1.5 -> "1.5"), which is exactly the "integer vs non-integer" split
    # the naming convention wants. The dot (and, defensively, a minus sign
    # that should never reach here -- see the positivity check above) are
    # then replaced, since a field name cannot contain either in every
    # format this convention is written to be portable to.
    label = "{0:g}".format(return_period_yr)
    label = label.replace(".", "_").replace("-", "_")
    return Q_FIELD_PREFIX + label


def fits_field_name_limit(field_name: str, limit: int = SHAPEFILE_FIELD_NAME_LIMIT) -> bool:
    """Whether ``field_name`` would survive a shapefile's field-name length
    limit unmodified.

    Informational only -- see :data:`SHAPEFILE_FIELD_NAME_LIMIT`. GeoPackage,
    this plugin's only target, is never checked against this limit.
    """
    return len(field_name) <= limit


@dataclass(frozen=True)
class JoinField:
    """One column a join writes: which return period, and its field name."""

    return_period_yr: float
    """Return period this column reports, years."""

    field_name: str
    """The catchments-layer column name, from :func:`q_field_name`."""


def join_fields_for_run(run_result: RunResult) -> Tuple[JoinField, ...]:
    """The ordered set of ``Q_*`` columns one run's join would write.

    Args:
        run_result: The run supplying the return periods.

    Returns:
        One :class:`JoinField` per distinct return period in
        ``run_result.return_periods_yr``, in that tuple's order (already
        ascending -- see :class:`~qdrainage.hydrology.results.RunResult`).
    """
    return tuple(
        JoinField(return_period_yr=return_period_yr, field_name=q_field_name(return_period_yr))
        for return_period_yr in run_result.return_periods_yr
    )


def build_peak_flow_rows(run_result: RunResult) -> Dict[str, Dict[str, float]]:
    """Map every catchment in the run to its ``{field_name: peak_cumecs}`` row.

    This is the pure half of the results-to-layer join: exactly the values
    a QGIS-facing writer (:mod:`qdrainage.gui.results_join`) needs to set
    on each catchment feature, with no ``QgsFeature``/``QgsVectorLayer``
    involved, so the mapping can be checked directly against a hand-built
    :class:`~qdrainage.hydrology.results.RunResult`.

    Args:
        run_result: The run supplying peaks, in long format.

    Returns:
        ``catchment_id -> {field_name: peak_cumecs}``, one entry per
        catchment in ``run_result.catchment_ids`` (present even if that
        catchment has no computed results at all, as an empty dict -- the
        writer then leaves every ``Q_*`` value untouched/NULL for it rather
        than defaulting to zero, which would misrepresent "not computed" as
        "computed as zero flow"). Only field names for return periods
        actually present in the run appear in any row.
    """
    fields_by_return_period = {
        join_field.return_period_yr: join_field.field_name
        for join_field in join_fields_for_run(run_result)
    }
    rows: Dict[str, Dict[str, float]] = {
        catchment_id: {} for catchment_id in run_result.catchment_ids
    }
    for result in run_result.catchment_results:
        field_name = fields_by_return_period[result.return_period_yr]
        rows.setdefault(result.catchment_id, {})[field_name] = result.peak_cumecs
    return rows


@dataclass(frozen=True)
class FieldPlan:
    """Which of a run's join fields are new columns versus already on the layer.

    See the module docstring's "Overwrite policy" section: fields not
    belonging to this run are never named in either list here, however
    they came to exist on the layer.
    """

    fields_to_add: Tuple[str, ...]
    """This run's field names not already present on the layer, in the
    run's field order."""

    fields_to_overwrite: Tuple[str, ...]
    """This run's field names already present on the layer -- typically a
    ``Q_*`` column left by an earlier join of the same return period(s) --
    which the join overwrites in place rather than duplicating."""


def plan_join_fields(existing_field_names: Iterable[str], run_result: RunResult) -> FieldPlan:
    """Decide which of a run's ``Q_*`` columns to add versus overwrite.

    Args:
        existing_field_names: Field names already on the target layer.
        run_result: The run about to be joined.

    Returns:
        A :class:`FieldPlan` naming exactly the run's own field names, split
        into "not on the layer yet" and "already there, will be overwritten
        in place". Never mentions a field the run does not produce.
    """
    existing = set(existing_field_names)
    run_field_names = tuple(join_field.field_name for join_field in join_fields_for_run(run_result))
    fields_to_add = tuple(name for name in run_field_names if name not in existing)
    fields_to_overwrite = tuple(name for name in run_field_names if name in existing)
    return FieldPlan(fields_to_add=fields_to_add, fields_to_overwrite=fields_to_overwrite)


def substitute_qml_field(qml_text: str, field_name: str) -> str:
    """Substitute the chosen ``Q_*`` field into the ``peak_flow.qml`` template.

    The shipped style (``qdrainage/resources/styles/peak_flow.qml``) is
    graduated on :data:`QML_FIELD_PLACEHOLDER` rather than a real field
    name -- see that constant's docstring for why. This performs the swap
    on the raw QML text before it is handed to
    ``QgsVectorLayer.importNamedStyle``/``loadNamedStyle``, which is a
    QGIS-facing call this module deliberately does not make (see
    :mod:`qdrainage.gui.results_join`); the substitution itself is plain
    text and is exactly what this function tests.

    Args:
        qml_text: The template file's contents, unmodified.
        field_name: The real ``Q_*`` field name to classify on, normally one
            produced by :func:`q_field_name`.

    Returns:
        ``qml_text`` with every occurrence of the placeholder replaced by
        ``field_name``.

    Raises:
        ValueError: If ``qml_text`` does not contain the placeholder --
            substituting into the wrong template silently would be worse
            than refusing.
    """
    if QML_FIELD_PLACEHOLDER not in qml_text:
        raise ValueError(
            "substitute_qml_field: template does not contain the "
            "placeholder {0!r}".format(QML_FIELD_PLACEHOLDER)
        )
    return qml_text.replace(QML_FIELD_PLACEHOLDER, field_name)
