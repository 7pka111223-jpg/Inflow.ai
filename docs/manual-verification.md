# Manual verification checklist

Everything in QDrainage that touches QGIS was written and statically
checked in a build environment with no QGIS installed (task 6.3's own
reporting contract explains why, and what its integration test suite could
and could not run there). The tests under `tests/integration/` close most
of that gap once they run in a real QGIS install (the
`qgis/qgis:release-3_40` Docker image, via the `integration` CI job), but a
small number of things can only be confirmed by a human looking at a
rendered map. This file is that list. Nothing here is optional polish --
each item is a named, load-bearing assumption from the build.

## 1. Flow-arrow marker orientation

**Status: not yet verified. Verify before the first release.**

`qdrainage/resources/styles/flow_arrows.qml` binds a marker's rotation
angle directly to the `rotation` field the "Flow direction arrows"
algorithm writes (`qdrainage/provider/flow_arrows.py`,
`qdrainage/provider/arrow_common.py`), which is degrees clockwise from
north, on the assumption that QGIS's built-in "Arrow" simple-marker shape
is drawn **pointing north (up) at `angle = 0`**.

`tests/integration/test_flow_arrow_rotation.py` proves the *data* is
correct: every possible D8 code produces exactly the `rotation` value
`qdrainage.terrain.rotation_degrees` predicts, and the shipped style loads
onto the output layer without error. Neither of those checks can tell you
which way the marker itself is actually drawn on screen. If the marker's
neutral orientation is not north, every arrow in every QDrainage project
is systematically rotated by a fixed, wrong offset and would still look
*plausible* on a real DEM (arrows still track terrain contours in a
rotated coordinate frame) -- exactly the kind of bug a screenshot from a
rushed check would miss.

**How to check:**

1. Open QGIS 3.40+.
2. Run "D8 flow direction" on `qdrainage/resources/example/example_dem.asc`
   (or any DEM), then "Flow direction arrows" on that output, with the
   default arrow spacing.
3. Confirm the shipped style applied automatically (arrows should already
   be rotated, not all pointing the same way).
4. Compare the arrows against the DEM's hillshade or contours: **every
   arrow must point downhill, following the valley it sits in.**
5. If arrows instead point uphill (180 degrees off) or are mirrored
   left/right, the marker's neutral orientation is not what
   `flow_arrows.qml`'s header comment assumes -- fix the QML's `angle`
   data-defined expression (a `+ 180`, or a sign flip) rather than
   `qdrainage.terrain.D8_ROTATION_DEGREES` itself, which is independently
   pinned by name (east/south/west/north etc.) and by the published ESRI
   D8 convention.

## 2. Print Layout report's rendered output

**Status: not yet verified.**

`qdrainage/io/report.py`'s `generate_report` builds a `QgsPrintLayout` from
`qdrainage/resources/layouts/*.qpt` and exports it to PDF. The `.qpt` is
XML this repository's build environment cannot validate by loading it into
a real `QgsPrintLayout`; `tests/test_report.py` checks everything below
the QGIS boundary (assumption text, table rows, storage qualifiers) without
QGIS, but the actual page layout, map extent, attribute-table binding and
hydrograph picture placement have never been rendered.

**How to check:** generate a report against the example dataset (or any
model with a completed run) and open the resulting PDF. Confirm the map
shows the catchments styled by peak flow, the attribute table lists every
catchment with sane values, and the hydrograph image (or its
`plot_omitted_note` fallback, if matplotlib is absent) is present and
legible.

## 3. `postProcessAlgorithm`'s style application (partially covered)

`tests/integration/test_flow_arrow_rotation.py::test_post_process_algorithm_applies_the_shipped_style_without_warning`
already exercises `context.getMapLayer(dest_id)` and `loadNamedStyle`
against a real output layer and asserts no warning was raised -- once that
test has actually run (see item 1's status), this item is closed. It is
listed here only because, like the rest of this document, it was an
unverified assumption at build time.

## Qt6 migration: unscoped enum members

Nine attribute accesses still name unscoped Qt enum members, which PyQt5
accepts and **PyQt6 removed**. They work on QGIS 3.40 (Qt5) and will raise
`AttributeError` on a Qt6 build:

| File | Line | Access | Qt6 form |
| --- | --- | --- | --- |
| `qdrainage/gui/results/hydrographs_tab.py` | 182, 199 | `Qt.UserRole` | `Qt.ItemDataRole.UserRole` |
| `qdrainage/gui/tools/draw_catchment.py` | 66 | `Qt.CrossCursor` | `Qt.CursorShape.CrossCursor` |
| `qdrainage/gui/tools/draw_catchment.py` | 71, 75 | `Qt.LeftButton`, `Qt.RightButton` | `Qt.MouseButton.*` |
| `qdrainage/gui/tools/draw_catchment.py` | 82 | `Qt.Key_Escape` | `Qt.Key.Key_Escape` |
| `qdrainage/gui/tools/pour_point.py` | 70, 75 | `Qt.CrossCursor`, `Qt.LeftButton` | as above |
| `qdrainage/plugin.py` | 73 | `Qt.RightDockWidgetArea` | `Qt.DockWidgetArea.RightDockWidgetArea` |

Not a defect on the supported target (QGIS 3.40 is Qt5), but it must be
resolved before QGIS 4.x. The scoped forms shown above work on **both**
PyQt5 and PyQt6, so the migration can be done at any time without a
compatibility shim. Regenerate this list with:

    python3 -c "import ast,pathlib;print('\n'.join(f'{p}:{n.lineno} Qt.{n.attr}' for p in sorted(pathlib.Path('qdrainage').rglob('*.py')) for n in ast.walk(ast.parse(p.read_text())) if isinstance(n,ast.Attribute) and isinstance(n.value,ast.Name) and n.value.id=='Qt'))"
