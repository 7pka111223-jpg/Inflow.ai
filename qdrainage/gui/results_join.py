"""Results-to-layer join: the QGIS-facing half (task 4.4).

Applies :mod:`qdrainage.gui.results_layer`'s pure column plan to a real
``QgsVectorLayer`` -- normally the model's own ``catchments`` feature
layer, opened in QGIS from the model GeoPackage
(:mod:`qdrainage.model.gpkg`). One ``Q_<return_period>`` column is added or
overwritten per return period in the run (see
:func:`~qdrainage.gui.results_layer.q_field_name` /
:func:`~qdrainage.gui.results_layer.plan_join_fields` for the naming
convention and overwrite policy this follows exactly).

Catchments are matched to run rows by the layer's ``id`` attribute, which
is the same primary key :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_catchment`
writes -- so this only ever needs to be called against a layer opened from
the same model GeoPackage the run was computed against.

**Not exercised by this repository's test suite** -- this module imports
``qgis.core`` and ``qgis.PyQt`` at module level and so cannot be imported
in the QGIS-free environment this task was built in. Every piece of logic
that can be tested without QGIS -- the field-naming convention, the
results-to-row mapping, and the add-vs-overwrite field plan -- already
lives in, and is genuinely unit tested in,
:mod:`qdrainage.gui.results_layer` / ``tests/test_results_layer.py``; this
module is intentionally thin glue on top of it: ``QgsField`` creation via
``QgsVectorDataProvider.addAttributes``, and a bulk
``changeAttributeValues`` call rather than an edit-buffer session, so the
join is one provider-level transaction. See the task's reporting contract
for exactly what was and was not verified -- this has never been run
against a real QGIS layer.
"""

from __future__ import annotations

from typing import Any, Dict

from qgis.core import QgsField, QgsVectorLayer
from qgis.PyQt.QtCore import QVariant

from ..hydrology.results import RunResult
from .results_layer import build_peak_flow_rows, join_fields_for_run, plan_join_fields

__all__ = ["DEFAULT_ID_FIELD_NAME", "apply_results_to_catchments_layer"]

DEFAULT_ID_FIELD_NAME = "id"
"""The catchments layer's primary-key attribute, matching
``qdrainage.model.gpkg``'s ``catchments.id`` column."""


def apply_results_to_catchments_layer(
    layer: QgsVectorLayer,
    run_result: RunResult,
    id_field_name: str = DEFAULT_ID_FIELD_NAME,
) -> None:
    """Write one run's per-return-period peak flows onto ``layer``.

    Adds one ``Q_<return_period>`` column per return period in the run that
    is not already present, overwrites one that is (see the module
    docstring and :mod:`qdrainage.gui.results_layer`'s "Overwrite policy"),
    and never touches any other column.

    Args:
        layer: The catchments vector layer, normally opened from the same
            model GeoPackage the run was computed against.
        run_result: The run to project onto the layer.
        id_field_name: Name of the layer's catchment-id attribute; defaults
            to :data:`DEFAULT_ID_FIELD_NAME`.

    Raises:
        ValueError: If ``layer`` has no attribute named ``id_field_name``.

    This has **not** been exercised against a real QGIS layer in this
    environment -- see the module docstring.
    """
    field_names_on_layer = tuple(field.name() for field in layer.fields())
    plan = plan_join_fields(field_names_on_layer, run_result)
    join_fields = join_fields_for_run(run_result)
    rows = build_peak_flow_rows(run_result)

    provider = layer.dataProvider()

    if plan.fields_to_add:
        provider.addAttributes(
            [QgsField(field_name, QVariant.Double) for field_name in plan.fields_to_add]
        )
        layer.updateFields()

    id_index = layer.fields().indexOf(id_field_name)
    if id_index < 0:
        raise ValueError(
            "apply_results_to_catchments_layer: layer has no {0!r} "
            "field".format(id_field_name)
        )

    field_index_by_name = {
        join_field.field_name: layer.fields().indexOf(join_field.field_name)
        for join_field in join_fields
    }

    changes: Dict[int, Dict[int, Any]] = {}
    for feature in layer.getFeatures():
        catchment_id = feature.attribute(id_index)
        row = rows.get(catchment_id)
        if not row:
            continue
        changes[feature.id()] = {
            field_index_by_name[field_name]: value for field_name, value in row.items()
        }

    if changes:
        provider.changeAttributeValues(changes)

    layer.triggerRepaint()
