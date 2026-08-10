# QDrainage pre-release cross-cutting review (task 6.6)

Reviewed at commit `2aba7e9` on branch `claude/qgis-suds-drainage-plugin-cx5zp1`.

This plugin outputs design flows and preliminary storage volumes that someone
may size real drainage from. Its failure mode is not a crash — it is a
plausible number that is wrong. This review is ordered by that criterion:
findings that change a number and leave no visible symptom come first.

## What this review could and could not execute

**QGIS, Qt, GDAL and matplotlib are all absent from the review environment.**
NumPy and `pyflakes` are present.

| Executed | Not executed |
| --- | --- |
| The full unit suite: **872 passed, 1 skipped** (`tests/integration/` skips as a unit) | Anything importing `qgis.core`, `qgis.PyQt`, `osgeo` or `matplotlib` — roughly half the plugin |
| `pyflakes` over `qdrainage/`, `scripts/`, `tests/` — clean in `qdrainage/` and `scripts/` | `qdrainage/gui/` (except the pure modules), `qdrainage/provider/`, the QGIS half of `qdrainage/io/report.py` |
| `python3 scripts/build_validation_doc.py` — no diff | The `integration` CI job (`qgis/qgis:release-3_40`), which has still never run |
| `ast`-based whole-tree import, `tr()` and parameter-description audits | Any rendered map, dialog, layout or Processing dialog |
| Independent hand-arithmetic re-derivation of the SCS peak constant, the Rational constant, Kirpich, SCS lag and the TR-55 §6 storage ratio | — |

**No QGIS behaviour was observed anywhere in this review.** Every statement
below about QGIS-facing code is a statement about the source, not about
anything that ran. Where a finding's confidence depends on that, it says so.

Mocking `qgis`/`PyQt` to manufacture a green result was explicitly out of
scope and was not done.

## Findings by severity

### S1 — changes a number, no visible symptom

#### S1-1 The geographic-CRS block does not fire on the dock's catchment-creating paths — **FIXED**

`qdrainage/gui/dock.py`. Before this review, `_on_new_model_clicked`
(dock.py:1423 at review start) accepted **any** EPSG project CRS as the model
CRS, geographic included. `_on_polygon_finished` and `_delineate_from_point`
then stored `area_m2=geom.area()` and `perimeter_m=geom.length()` computed in
that CRS. `QgsGeometry.area()` returns squared CRS units and carries no unit
awareness at all, so a model created in, say, EPSG:4326 stores **square
degrees** in a column named `area_m2` — which
`qdrainage/hydrology/rational.py` and `qdrainage/hydrology/scs.py` then
consume as square metres. At mid-latitudes that is an area error of roughly
ten orders of magnitude, and nothing on screen says so.

Every *Processing* entry point was correctly guarded
(`qdrainage/provider/common.py:58` `require_projected_crs`, called from
`rational_peak.py:164`, `catchment_params.py:233`, and via
`raster_io.py:256` `load_dem` for all four terrain algorithms). The dock —
the primary path a user actually takes — had exactly one call, on the filled
DEM in `_run_derive_parameters`, and none on the model CRS itself.

**Fixed** by adding the block at the point the model CRS is chosen and at
every entry point that computes and stores an area, perimeter or length:

- `qdrainage/gui/dock.py:1461` — blocks a geographic project CRS at model creation.
- `qdrainage/gui/dock.py:1683` — `_model_crs_is_projected()`, which re-checks the CRS actually recorded in the file (a model can arrive from an older build or a colleague, not only from `_on_new_model_clicked`).
- `qdrainage/gui/dock.py:1650` — manual catchment drawing.
- `qdrainage/gui/dock.py:2027` — pour-point delineation.
- `qdrainage/gui/dock.py:2262` — derive/recompute parameters (which rewrites area and perimeter from the stored ring in the model CRS; the pre-existing DEM check at dock.py:2253 only covered the slope side).

The guard reuses `require_projected_crs`, whose message-producing half
(`crs_block_message`) is pure and unit-tested in
`tests/test_provider_common.py`. **The dock code paths themselves have never
been executed** — see the environment table.

#### S1-2 The DEM vertical-unit setting was ignored on the dock's derive-parameters path — **FIXED**

`qdrainage/gui/dock.py`. Every terrain Processing algorithm exposes a "DEM
vertical unit" enum and routes the raster through
`qdrainage/provider/raster_io.py:229` `load_dem`, which converts to metres
exactly once via `raster_common.prepare_elevation_metres`. The dock's
"Derive Parameters" button did not: `_read_raster_array` returned raw band
values and handed them straight to `derive_catchment_parameters`, silently
assuming metres.

Consequence for a DEM in feet, computed independently in this review:

- slope over-estimated by a factor of 3.2808
- Kirpich `Tc ∝ S^-0.385` → `3.2808^-0.385 = 0.633`, i.e. **Tc 37% too short**
- a shorter Tc reads a higher intensity off the IDF curve, so the peak flow
  is over-estimated — with no other visible symptom, since the *shape* of
  every derived catchment is unchanged.

**Fixed** by giving the dock the same setting and the same single conversion
point:

- `qdrainage/gui/dock.py:661` — a "DEM vertical unit" combo built from `raster_common.VERTICAL_UNIT_LABELS`, defaulting to metres, next to the filled-DEM browser.
- `qdrainage/gui/dock.py:2271` — the elevation array is multiplied by `raster_common.vertical_unit_factor(index)` before any slope is taken. NaN nodata survives the multiply unchanged.

`vertical_unit_factor` is pure and already unit-tested
(`tests/test_provider_raster_common.py`). **The widget has never been
instantiated** — no Qt in this environment. It follows the same construction
pattern as the ~10 other combos in the same file.

Note the remaining, *documented* asymmetry that this fix does not change and
should not: horizontal cell size comes from the geotransform in the CRS's own
linear unit and is never converted
(`qdrainage/provider/raster_common.py:170` `cellsize_from_geotransform`,
`raster_common.py:274` `non_metric_map_unit_warning`). That is deliberate and
correctly warned about; it is a separate axis from the vertical unit.

### S2 — a caveat that exists in the code does not reach the person reading the number

#### S2-1 The unverified-SCS-ordinate caveat reaches no user-facing surface — **HANDED BACK**

The declaration itself is accurate and in three places
(`qdrainage/resources/scs_24hr_distributions.csv:3`, `docs/validation.md:7`,
`scripts/build_validation_doc.py:45`) — see the carried-issue table below.
But a user who picks "SCS Type II" in the rainfall panel
(`qdrainage/gui/rainfall_panel.py:101-104`) sees four plain labels, and a PDF
report or CSV export of a run built on those ordinates carries no note that
the storm shape is a reconstruction. The caveat currently lives only where a
developer looks.

Handed back because the fix is a placement decision: the natural home is
either the storm-profile combo labels, `Scenario.describe()` (which would put
it in the assumptions strip, the PDF assumptions block and the CSV header in
one move), or a one-off warning on selection. `Scenario.describe()` is the
strongest option and is the one I would recommend, but it changes a
documented public return value and its tests, so it is a design call rather
than a defect fix.

#### S2-2 The Modified Rational approximation flag reaches nothing — **HANDED BACK**

`qdrainage/hydrology/hydrographs.py:111` documents `is_approximate` as *"the
single machine-readable check the GUI uses to decide whether to show the
'approximate shape' badge."* It is computed correctly
(`qdrainage/hydrology/results.py:542`), persisted correctly
(`qdrainage/model/gpkg.py:838` column, `:2239` write, `:2286` read), and then
**nothing reads it**. A case-insensitive search for `approx` across
`qdrainage/gui/`, `qdrainage/io/` and `qdrainage/provider/` returns one
unrelated hit in `qdrainage/gui/geometry.py:31`. There is no badge in the
Hydrographs tab, no column in the summary, no line in the PDF, no field in
the CSV.

So a Modified Rational hydrograph — a trapezoid, whose volume is a shape
assumption and not a routed volume — is presented beside SCS hydrographs with
nothing distinguishing them. Persistence: **pass**. Reaching the UI:
**fail**. Handed back for the same reason as S2-1: where the badge goes is a
UI decision, and the natural surfaces (`hydrographs_tab.py`,
`summary_tab.py`, `report.py`, `csv_export.py`) are four separate calls.

#### S2-3 The storage rainfall type is chosen independently of the storm that produced the inflow — **HANDED BACK**

`qdrainage/gui/results/controls_tab.py:146`. The "SCS rainfall type" combo is
populated from `SCS_CURVE_KINDS` and defaults to its first entry (Type I).
The scenario's actual `storm_profile_kind` is never consulted, and there is
no warning when the two disagree.

Two failure shapes follow:

1. A run built on SCS Type II, with the combo left alone, sizes storage from
   the Type I/IA coefficient set — a different curve
   (`qdrainage/hydrology/storage.py:88` vs `:90`), silently.
2. The `Scenario` default profile is `ALTERNATING_BLOCK`
   (`qdrainage/hydrology/scenario.py`), for which TR-55 Figure 6-1 offers
   **no** curve at all. The UI still returns a number.

The arithmetic is right (`storage_ratio(0.4, TYPE_II) = 0.3209`, consistent
with the published figure) — the input selection is the problem. Handed back:
whether to slave the combo to the scenario, default it to the scenario and
let the user override, or warn on mismatch is a design decision with real
trade-offs (a user may legitimately want to test another rainfall type).

### S3 — process and documentation defects that let a known blocker ship

#### S3-1 The release runbook did not mention either release blocker — **FIXED**

`docs/releasing.md` was a pure mechanics document: bump version, tag, push,
upload. It named neither the unverified SCS ordinates nor
`docs/manual-verification.md`, and did not require the `integration` job to
have passed. Someone following it end to end published the plugin with two
recorded, unresolved blockers.

**Fixed**: `docs/releasing.md` now opens with a "Pre-release gate" section
listing the three blockers (SCS ordinates, unchecked manual-verification
items, never-run `integration` job), the missing icon file, and the
`experimental=True` condition, ahead of any tagging instruction.

#### S3-2 `metric_peak_constant`'s docstring still quoted the 10x-wrong "2.08" — **FIXED**

`qdrainage/hydrology/scs.py:164`. The *code* correctly used
`METRIC_PEAK_CONSTANT_484 = 5/24` (scs.py:66) — the corrected value is in
place and has not been reverted, verified independently below. But the
function's own docstring read ``constant = 2.08 * PRF / 484``, i.e. the
centimetre form, sitting one line above the correct implementation. That is
precisely the shape of note that gets a future maintainer to "fix" working
code into a 10x error.

**Fixed**: the docstring now states `(5/24) * PRF / 484` and explains
explicitly why 2.08 is wrong here.

#### S3-3 Both doc indexes mischaracterised `docs/manual-verification.md` — **FIXED**

`README.md:50` described it as "Procedures for field verification" and
`docs/index.md:21` as "Field methods to verify modeled outputs". The document
is neither: it is a pre-release checklist of build assumptions no automated
test can confirm, currently headed by an unverified flow-arrow orientation
that would rotate every arrow in every project. The wrong link text is how a
release-critical checklist gets read as optional field guidance and skipped.
**Fixed** in both files.

### S4 — informational; verified correct but worth recording

#### S4-1 The Rational constant is the published rounding, not exactly `1/360`

`qdrainage/hydrology/rational.py:52` sets `RATIONAL_METRIC_CONSTANT = 0.00278`
against a settled design that specifies `1/360 = 0.0027778`. The docstring
records this as deliberate ("the published value is used as-is so results
match textbook worked examples to the digit"). Measured effect: **+0.080%**
on every Rational peak flow. That is far inside any Rational-method
uncertainty and the choice is defensible and documented — but it is a
deviation from the literal design statement, so it is recorded rather than
silently accepted. **No change made**; switching to `1/360` would move every
published-worked-example test and is a call for a human.

#### S4-2 `params_stale` is not set when CN is reassigned

`qdrainage/model/gpkg.py:1408` `write_cn_assignment` updates `cn` and
`cn_note` without touching `params_stale`, although the stored `tc_minutes`
may have been derived by SCS lag, which depends on CN.

This is **not** a wrong-number defect: `time_of_concentration`
(`qdrainage/hydrology/tc.py:571`) is called live at run time with the
*current* `catchment.cn` (`qdrainage/hydrology/results.py:583`), so the run's
Tc is always fresh. Only the displayed parameter-table value can go stale.
Recorded, not fixed: extending `params_stale` from "terrain-derived" to
"anything derived" is a semantic change to a documented three-path
invalidation contract (`gpkg.py:1478`), which is a design decision.

#### S4-3 `metadata.txt` declares an icon that does not exist

`qdrainage/metadata.txt` sets `icon=resources/icons/qdrainage.png`;
`qdrainage/resources/icons/` contains only `.gitkeep`. The code degrades
gracefully (`qdrainage/plugin.py:76` and `qdrainage/provider/provider.py:62`
both `os.path.isfile`-guard), so this is cosmetic — a blank icon in the
plugin-manager listing. Not fixed: producing artwork is not a correctness
fix. Now flagged in `docs/releasing.md`.

#### S4-4 `qdrainage/io/csv_export.py` imports from `qdrainage/gui/`

`csv_export.py:21` does `from qdrainage.gui.results_layer import
q_field_name`. It is deliberate (the CSV column names must not drift from the
layer's `Q_*` fields) and harmless in practice —
`qdrainage/gui/results_layer.py` is verified QGIS-free — but it is an
`io → gui` dependency that a future QGIS import in `results_layer.py` would
turn into an import failure for the pure CSV path. Recorded only.

#### S4-5 One compiled `.pyc` was committed despite `.gitignore` — **FIXED**

`.gitignore` correctly lists `__pycache__/` and `*.py[cod]`, but
`tests/__pycache__/test_no_qgis_imports.cpython-311-pytest-9.1.1.pyc` was
tracked anyway (committed before the ignore rule, or force-added). Stale
bytecode in a repository is a small but real hazard — it can shadow a source
change under some import paths. Untracked with `git rm --cached`; the file
stays on disk and is now correctly ignored.

#### S4-6 `storage_ratio`'s error message says "verified coefficient set"

`qdrainage/hydrology/storage.py:347` raises with the phrase *"TR-55 chapter
6's Vs/Vr regression has a verified coefficient set only for SCS rainfall
types"*. The surrounding provenance comment (`storage.py:71`) is more
careful: the coefficients were cross-checked against several secondary
reproductions, not the primary NRCS publication, and the Type II/III constant
term appeared as both 0.682 and 0.683. "Verified" overstates that by a
degree. Wording only; recorded, not changed, because the sentence is
distinguishing *SCS types* from *non-SCS types*, not making a provenance
claim.

## The eleven-item verification list

| # | Item | Verdict | Evidence |
| --- | --- | --- | --- |
| 1 | SCS distribution ordinates release blocker still accurately declared | **PASS** (blocker still open) | `qdrainage/resources/scs_24hr_distributions.csv:3` — third line of the file reads `*** UNVERIFIED ORDINATES -- NOT A TRANSCRIPTION OF THE SOURCE TABLE. ***`, with a full provenance note at `:20`. Restated in `docs/validation.md:7` and generated from `scripts/build_validation_doc.py:45`. Nothing has come to depend on the ordinates as verified: the only consumer is `qdrainage/hydrology/storms.py:424` (profile shape); the TR-55 §6 storage coefficients are a separate, independently sourced table (`qdrainage/hydrology/storage.py:88`) selected by rainfall *type*, not by these ordinates; and `docs/validation.md:7` states explicitly that no validation case uses them as a published reference. See **S2-1** for the one gap: the caveat reaches no user-facing surface. |
| 2 | No QGIS import in `hydrology/`, `terrain/`, `model/` | **PASS** | Whole-tree `ast` walk of all 30 files: the only third-party import anywhere in the three packages is `numpy` (in `terrain/` only). `qdrainage/model/gpkg.py` uses stdlib `sqlite3`, not `ogr`. Enforced by `tests/test_no_qgis_imports.py:26`, which uses `ast.walk` and so catches function-level imports too. **Strengthened** in this review: the forbidden set now also covers `osgeo`, `gdal`, `ogr`, `matplotlib` and `PyQt4` (`tests/test_no_qgis_imports.py:35`). |
| 3 | Imperial-native formulas convert at the function boundary; SCS metric constant is `5/24`, not `2.08` | **PASS** | `METRIC_PEAK_CONSTANT_484 = 5.0 / 24.0` at `qdrainage/hydrology/scs.py:66` — **the corrected value is in place and has not been restored to `2.08`**. Re-derived independently here: `peak_discharge_cumecs(1 km², 25.4 mm, 1 hr) = 5.2917 m³/s`, exactly matching `484 × 0.386102 mi² × 1 in / 1 hr = 186.9 cfs = 5.2917 m³/s` (ratio 1.00000). Boundary conversions: Kirpich `tc.py:267` (`m_to_ft` then `0.0078 L^0.77 S^-0.385`), SCS lag `tc.py:311-317` (feet + percent slope, hours→minutes), TR-55 sheet flow `tc.py:378-390` (`m_to_ft`, `mm_to_in`), TR-55 shallow-concentrated `tc.py:419-423` (imperial ft/s constants, `ft_per_s_to_m_per_s` on return). `tc.py:481` correctly uses Manning's **SI** form (coefficient 1.0, not 1.49) because its inputs are already metric. Kirpich and SCS lag both reproduced by hand to 4 decimal places. Rational constant: see **S4-1**. |
| 4 | Geographic-CRS block fires on every entry point computing area, slope or length | **WAS FAIL → now PASS** | Processing side was already complete: `qdrainage/provider/common.py:58`, called at `rational_peak.py:164`, `catchment_params.py:233`, and `raster_io.py:256` for `fill_depressions`, `flow_direction`, `flow_accumulation`, `depression_mask`. Dock side was missing entirely — see **S1-1**. Now guarded at `dock.py:1461`, `:1650`, `:2027`, `:2262` via `dock.py:1683`. (`flow_arrows.py:188` bypasses `load_dem` deliberately, using `open_dataset` on a direction raster; it derives no area, slope or length, so it is correctly out of scope.) |
| 5 | DEM vertical unit honoured everywhere slope is derived | **WAS FAIL → now PASS** | Processing side already correct: `VERTICAL_UNIT` parameter in `catchment_params.py:171`, `flow_direction.py:119`, `depression_mask.py:103`, `flow_accumulation.py`, all converting once at `raster_common.py:157` `prepare_elevation_metres`. The dock path ignored it — see **S1-2**. Now `dock.py:661` (setting) and `dock.py:2271` (conversion). |
| 6 | `params_stale` set on every path that invalidates derived parameters | **PASS** for the three documented paths | (a) geometry edit — SQL trigger `trg_catchments_geom_edit_marks_stale`, `gpkg.py:685` for new files and `gpkg.py:925` for migrated ones, with `IS NOT` on the BLOB so a same-geometry upsert does not spuriously flag; (b) DEM change — `gpkg.py:1303` `set_dem_and_check_stale`, called from `dock.py:1537`; (c) cleared only by a successful derive, `gpkg.py:1518`. Trigger firing after migration is now proven end to end (`tests/test_gpkg.py::test_geometry_edit_trigger_works_after_migration`). CN reassignment is a fourth candidate path — see **S4-2**; it does not affect any computed number. |
| 7 | `Ia` ratio, AMC state and PRF flow from the scenario, not from a default | **PASS** | `qdrainage/hydrology/results.py:600-607` passes `scenario.ia_formulation`, `scenario.amc`, `scenario.apply_amc_conversion` positionally into `incremental_excess` (signature `losses.py:388`, whose defaults are therefore never reached), and `scenario.peak_rate_factor` into `scs_hydrograph` (`results.py:614`, signature `scs.py:608`). Positional order checked against both signatures. Upstream: the GUI builds the `Scenario` from live widgets at `qdrainage/gui/run_panel.py:394-407`; the Processing algorithm at `qdrainage/provider/run_analysis.py:344-346, 392-394`. Downstream the *actual used* values are echoed back onto the result from the loss object, not the scenario (`results.py:643-646`), so an AMC conversion that changed CN is recorded as what happened rather than what was asked for. |
| 8 | `float32` / `uint8` / `float64` survive the GDAL round trip | **PASS by construction; not executed** | `qdrainage/provider/raster_io.py:58` `gdal_dtype_for` is the single mapping and is deliberately narrow — `float32→GDT_Float32`, `float64→GDT_Float64`, `uint8→GDT_Byte`, and **`ValueError` for anything else** rather than a silent widening. `write_raster` (`raster_io.py:174`) derives the GDAL type from `array.dtype` at every call, so a dtype drift upstream raises instead of writing the wrong band type. Read side: `raster_common.py:157` casts to `float32` exactly once via `ascontiguousarray`, and `build_nodata_mask` (`raster_common.py:119`) compares against the sentinel **rounded to `float32`**, which is the correct order — masking before the cast would miss cells. `terrain/` fixes its own dtypes at source. **No GDAL in this environment, so no round trip was actually performed**; `tests/integration/test_gpkg_ogr_roundtrip.py` and the `integration` job are where this becomes evidence. |
| 9 | No `.qrc` or `pyrcc` usage anywhere | **PASS** | Repo-wide search for `qrc`, `pyrcc`, `rcc`, `resources_rc`, `QResource` returns only prose (`plans/`, `qdrainage/gui/dock.py:119`) and the `.qml` *style* files, which are unrelated QGIS layer styles. No `.qrc` file, no `resources.py`, no build step in `.github/workflows/*.yml`, `pyproject.toml` or `qdrainage/metadata.txt`. Icons are loaded from disk with `os.path.join` (`qdrainage/plugin.py:25`). |
| 10 | Every user-facing string is `tr()`-wrapped | **PASS** | `ast` audit of every call to 19 user-facing Qt sinks (`setText`, `setToolTip`, `setTitle`, `setPlaceholderText`, `addTab`, `addItem`, `pushMessage`, the `QMessageBox` family, widget constructors, …) across `gui/`, `provider/`, `io/`: **one** unwrapped literal, `setPlaceholderText("2, 10, 100")` at `rainfall_panel.py:293`, now wrapped (`rainfall_panel.py:295` — the separator is locale-dependent). Separately audited: every `QgsProcessingParameter*` description argument — **0 unwrapped** across all 10 algorithms; every `displayName`/`group`/`shortHelpString` — all `tr()`-wrapped; `QgsProcessingProvider.name()` correctly `tr()`-wrapped (it is the display name) while each algorithm's `name()` correctly returns a bare identifier. Non-user-facing strings left unwrapped as intended: algorithm ids, GeoPackage table and field names, and the untranslated diagnostic notes in `hydrology/` (which the GUI wraps at the boundary — see `Scenario.describe()`'s docstring at `scenario.py:367`). |
| 11 | `scripts/build_validation_doc.py` regenerates `docs/validation.md` with no diff | **PASS** | Ran; `git status` clean afterwards. Enforced in CI at `.github/workflows/test.yml:31` with `git diff --exit-code`. |

## Additional checks

| Check | Verdict | Evidence |
| --- | --- | --- |
| Storage qualifier reaches the Controls tab | **PASS** | `qdrainage/gui/results/controls_tab.py:332` — the literal `"Preliminary sizing -- TR-55 Section 6: ..."` is the only formatter for `required_storage_m3` in that widget. |
| Storage qualifier reaches the PDF report | **PASS**, structurally enforced | `qdrainage/io/report.py:142` `STORAGE_QUALIFIER`; `report.py:260` `storage_qualifier_line` is the **only** function that turns `required_storage_m3` into text and it always prefixes the qualifier (`report.py:282`); `storage_section_lines` (`:296`) is the only bulk path and delegates to it. The module docstring at `report.py:41` states the invariant explicitly. |
| Storage qualifier reaches the CSV | **PASS (vacuously)** | `qdrainage/io/csv_export.py` exports peak-flow matrices and hydrograph ordinates only — no storage number appears in any CSV, so there is nothing to qualify. Worth knowing rather than assuming. |
| Modified Rational approximation flag survives persistence | **PASS** | `qdrainage/model/gpkg.py:838` (column, `NOT NULL DEFAULT 0`), `:2239` (write), `:2286` (read back through `_int_to_bool`). Round-tripped in `tests/test_run_result_persistence.py`. |
| …and reaches the UI | **FAIL** | See **S2-2**. |
| Professional-use statement in README | **PASS** | `README.md:37-41`. |
| …in the About dialog | **PASS** | `qdrainage/gui/about_dialog.py:47-56`. |
| …in the PDF footer | **PASS** | `qdrainage/io/report.py:232`, inside the assumptions/footer block (`report.py:219`). |
| …in CSV headers | **PASS** | `qdrainage/io/csv_export.py:44-48` — first comment line of **every** export, emitted by the shared `_assumption_header_lines`. |
| Assumptions strip reflects every scenario field that changes a number | **PASS** | `Scenario.describe()` at `qdrainage/hydrology/scenario.py:367`. Cross-checked field by field against `dataclasses.fields(Scenario)`: every one of `method`, `tc_method`, `min_tc_minutes`, `ia_formulation`, `amc`, `apply_amc_conversion`, `peak_rate_factor`, `idf_id`, `storm_profile_kind`, `peak_position`, `user_profile_path`, `default_climate_uplift`, `timestep_min`, `timestep_fraction` appears. Only `id`, `name`, `created_at_utc`, `notes` and `extras` are omitted, and none of them is read by any computation (`extras` is persisted at `gpkg.py:1980` and never consulted). **The mid-build correction has not regressed**: `"method: {0}"` is still the leading line (`scenario.py:400`), with the comment at `scenario.py:396` recording why. Locked by `tests/test_assumptions_text.py`. |
| Schema at version 5 with migrations 1→2→3→4→5 all registered | **PASS** | `CURRENT_SCHEMA_VERSION = 5` (`gpkg.py:203`); `MIGRATIONS = {1: _migrate_1_to_2, 2: _migrate_2_to_3, 3: _migrate_3_to_4, 4: _migrate_4_to_5}` (`gpkg.py:1045`). |
| A v1 database migrates cleanly to v5 | **WAS UNTESTED → now PASS, executed** | Before this review the only migration test was a *synthetic* v0→v1 (`tests/test_gpkg.py:656`), which proves the machinery but never ran the four real migrations in sequence. Four tests added and passing: `test_downgrade_helper_really_produces_schema_1`, `test_v1_database_migrates_cleanly_to_current_schema`, `test_migrated_v1_database_matches_a_freshly_created_one`, `test_geometry_edit_trigger_works_after_migration` (end of `tests/test_gpkg.py`). Together they assert that a genuine schema-1 file holding a pre-migration catchment row opens at version 5 with every added column and table present, both new tables registered in `gpkg_contents` (without which OGR would not see them), the geometry trigger present **and firing**, the pre-existing row still readable with the added columns honestly `None`, and the migrated file structurally identical to a freshly created one. All stdlib `sqlite3` — no QGIS or OGR needed. |

## Carried issues — status

| # | Carried issue | Status |
| --- | --- | --- |
| 1 | SCS 24-hour distribution ordinates are an unverified reconstruction | **Still open, still honestly declared.** `qdrainage/resources/scs_24hr_distributions.csv:3`, `docs/validation.md:7`. Nothing depends on them as though verified. Now also gated in `docs/releasing.md`. The one gap is **S2-1**: the caveat never reaches a user. |
| 2 | Arrow marker orientation unverified | **Note exists and is thorough** — `docs/manual-verification.md:13-55`, with the failure mode ("systematically rotated and will still look plausible") and a step-by-step check. Discoverable from `README.md:50` and `docs/index.md:21`, though both link texts mischaracterised it — **fixed** (S3-3). Now also a named release blocker in `docs/releasing.md`. |
| 3 | The QGIS Docker CI job has never run | **Still true.** `.github/workflows/test.yml:39` defines the `integration` job against `qgis/qgis:release-3_40` with `QT_QPA_PLATFORM=offscreen` and a `--system-site-packages` venv; `tests/integration/conftest.py`'s `pytest.importorskip("qgis")` means the suite skips silently anywhere else, including here (the 1 skip in the run above). The job is written but unproven, and it is the only place any QGIS-facing code in this plugin executes. Now a named release blocker in `docs/releasing.md`. |

## What must happen before a non-experimental release

1. Transcribe the SCS ordinates from the primary NRCS publication (blocker).
2. Confirm flow-arrow orientation by eye in QGIS (blocker,
   `docs/manual-verification.md` §1).
3. Get one green `integration` CI run (blocker) — and note that this run
   would also be the first execution of the dock changes made in **S1-1** and
   **S1-2**.
4. Decide S2-1, S2-2 and S2-3.
5. Only then consider `experimental=False`.
