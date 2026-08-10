# Plan: Build QDrainage — a QGIS plugin for SuDS design and urban drainage modelling

Date: 2026-08-09 · Source prompt: Turn the settled QDrainage design into a phased build plan with per-task model delegation to minimise token spend.
Estimated sessions: 24 · Models used: claude-opus-5, claude-sonnet-5, claude-haiku-4-5

## Objective

Build **QDrainage**, a GPLv3 QGIS plugin (QGIS ≥ 3.40, Qt6-clean) that performs SuDS design and urban drainage modelling in the spirit of commercial packages like InfoDrainage. It derives flow direction and flow accumulation from a DEM and renders Deluge-style flow arrows; lets the user draw catchments manually or delineate them from a clicked pour point; derives catchment parameters (area, slope, longest flow path, time of concentration); accepts region-neutral IDF rainfall; and computes peak flows and hydrographs via the Rational and SCS-CN methods. Stormwater control units exist in v1 as a live connectivity model that sums inflows and reports preliminary storage volume by the TR-55 §6 ratio method — full level-pool routing is deferred to v2.

The design was settled in full through a prior requirements interview; every decision below is fixed, not open for re-litigation by the executing agent.

## Deliverables

- `qdrainage/` — the plugin package, installable as a ZIP into QGIS 3.40+
  - `qdrainage/hydrology/` — pure-Python hydrology package, **zero QGIS imports**
  - `qdrainage/terrain/` — pure-Python NumPy terrain package, **zero QGIS imports**
  - `qdrainage/provider/` — QGIS Processing algorithms wrapping the above
  - `qdrainage/gui/` — dock widget and map tools
  - `qdrainage/resources/` — icons (PNG on disk, no `.qrc`), CN/C lookup CSVs, example dataset
  - `qdrainage/metadata.txt`
- `tests/` — pytest suite validated against published worked examples, plus `pytest-qgis` integration tests
- `docs/validation.md` — validation document **generated from the test suite**
- `docs/` — user documentation, published via GitHub Pages
- `.github/workflows/` — CI (test) and release (tag-triggered ZIP build) workflows
- `plans/PLAN-2026-08-09-qdrainage.md` — this file, updated as phases complete

## Assumptions (made because the prompt did not specify)

- **Plugin package/name is `qdrainage`; the GitHub repository stays `Inflow.ai`.** Chosen because the user selected the plugin name `QDrainage` but never asked to rename the repo, and the published plugin identity is what matters on plugins.qgis.org. If wrong, affects tasks 0.1, 0.2, 6.4.
- **Python 3.9 is the floor** (QGIS 3.40's oldest supported bundled Python). Chosen so the plugin installs on every QGIS 3.40 build; no `match` statements, no PEP 604 `X | Y` unions at runtime. If wrong, affects tasks 1.1–1.6, 3.1–3.3.
- **Work lands on branch `claude/qgis-suds-drainage-plugin-cx5zp1`.** Chosen because that is this session's designated development branch. If wrong, affects every task.
- **All user-facing strings are English, wrapped in `self.tr()`; no `.qm` files ship.** Settled in the interview. If wrong, affects tasks 4.3, 5.4, 6.1.
- **`hydrology/` and `terrain/` are separate top-level packages**, not one `core/`. Chosen because the interview treated them as independently testable units with different perf characteristics. If wrong, affects tasks 0.2, 1.1, 3.1.
- **The shipped C-value starter table uses widely-agreed published ranges** (roofs, asphalt, gravel, grass by slope band) and is **not transcribed from any single copyrighted handbook**; the CN table is TR-55 Tables 2-2a–2-2d verbatim (USDA, public domain, cited). Settled in the interview. If wrong, affects task 4.5.
- **No plugins.qgis.org account exists yet.** Task 6.4 therefore prepares the ZIP and documents the upload rather than performing it.

## Open questions — RESOLVED 2026-08-09 (answers below are binding)

- **Alternating-block centring convention** — **RESOLVED: peak-centred, with the peak position exposed as a user-settable fraction of storm duration defaulting to 0.5.** Applies to tasks 1.3 and 5.2.
- **Pour-point snapping tolerance** — **RESOLVED: snap the clicked point to the maximum-accumulation cell within a 3-cell radius, with the radius user-adjustable (in cells).** Applies to task 4.2.
- **Print Layout Atlas** — **RESOLVED: a single summary sheet by default, plus an optional `QgsLayoutAtlas` toggle that emits one detail sheet per catchment.** Applies to task 6.2.
- **Local drainage standard for C values** — **RESOLVED: the docs point users at CIRIA C753 (The SuDS Manual, UK) as the reference standard**, while keeping the shipped `c_values.csv` an indicative starter set that is not transcribed from C753 or any other copyrighted source. Applies to task 4.5's docs wording only.

---

## Phase 0 — Scaffolding

### Task 0.1 [model: claude-haiku-4-5 | effort: low] ✅ done 2026-08-09
**Context:** QDrainage needs a QGIS plugin skeleton before any code can be loaded or tested. This is mechanical file creation from a known template — no design decisions remain.
**Inputs:** Repository root `/home/user/Inflow.ai`, branch `claude/qgis-suds-drainage-plugin-cx5zp1`.
**Work:** Create `qdrainage/metadata.txt` with exactly these fields: `name=QDrainage`, `qgisMinimumVersion=3.40`, `description=SuDS design and urban drainage modelling — flow direction, catchment delineation, Rational and SCS-CN peak flows and hydrographs`, `version=0.1.0`, `author`, `email`, `repository=https://github.com/7pka111223-jpg/Inflow.ai`, `tracker=https://github.com/7pka111223-jpg/Inflow.ai/issues`, `homepage`, `category=Plugins`, `icon=resources/icons/qdrainage.png`, `experimental=True`, `hasProcessingProvider=yes`, `tags=hydrology,drainage,SuDS,catchment,rainfall,runoff`, `changelog`. Do **not** set `qgisMaximumVersion`. Also create `qdrainage/__init__.py` with a `classFactory(iface)` stub, empty `qdrainage/{hydrology,terrain,provider,gui}/__init__.py`, `qdrainage/resources/icons/.gitkeep`, and a root `LICENSE` containing the full GPLv3 text.
**Scope fence:** Do **not** create any `.qrc` or `resources.py` file — PyQt6 has no `pyrcc`, so Qt resource compilation is a dead end. Do not write any hydrology, terrain, or GUI logic.
**Output:** The files listed above, committed.
**Acceptance:** `python -c "import configparser; c=configparser.ConfigParser(); c.read('qdrainage/metadata.txt'); print(c['general']['qgisMinimumVersion'])"` prints `3.40`; `grep -rc "qrc" qdrainage/ || true` returns no matches; `LICENSE` contains the string `GNU GENERAL PUBLIC LICENSE` and `Version 3`.
**Depends on:** none

### Task 0.2 [model: claude-haiku-4-5 | effort: low] [P] ✅ done 2026-08-09
**Context:** The architecture requires that `hydrology/` and `terrain/` never import QGIS, so they stay unit-testable in a bare Python process. That rule needs a test enforcing it from day one, plus the CI that runs it.
**Inputs:** Repository root; the package layout from task 0.1.
**Work:** Create `tests/test_no_qgis_imports.py` containing a test that runs `subprocess.run([sys.executable, "-c", "import qdrainage.hydrology, qdrainage.terrain"])` in a clean environment and asserts `returncode == 0`, plus a second test that walks every `.py` file under `qdrainage/hydrology/` and `qdrainage/terrain/` with `ast.parse` and asserts no `import`/`from` statement names a module starting with `qgis`, `PyQt5`, `PyQt6`, or `processing`. Create `pyproject.toml` declaring the project, `requires-python = ">=3.9"`, and a `[tool.pytest.ini_options]` section with `testpaths = ["tests"]`. Create `.github/workflows/test.yml` running `pytest tests/` on `ubuntu-latest` with Python 3.9 and 3.12 on push and pull request.
**Scope fence:** Do not add the `pytest-qgis` integration job — that arrives in task 6.3. Do not add a release workflow — that is task 6.4.
**Output:** `tests/test_no_qgis_imports.py`, `pyproject.toml`, `.github/workflows/test.yml`.
**Acceptance:** `pytest tests/test_no_qgis_imports.py` passes locally; deliberately adding `import qgis` to a file under `qdrainage/hydrology/` makes it fail; the CI workflow file parses as valid YAML.
**Depends on:** 0.1

---

## Phase 1 — Hydrology core (pure Python, validated)

This phase ships before any QGIS code, because it is the only part with a *correctness* bar rather than a works/doesn't bar, and its interface is what everything downstream is built against.

### Task 1.1 [model: claude-opus-5 | effort: high] ✅ done 2026-08-09

> **As built:** the package is 14 modules, not the nine named below. `errors.py`, `catchment.py`, `scenario.py` and `results.py` were added to host shared dataclasses so the nine algorithm modules stay acyclic. Everything is re-exported from `qdrainage.hydrology`, so downstream imports are unaffected. No NumPy in this package — series are `Tuple[float, ...]` — so a bare interpreter can import it with no dependencies installed. `TR55_STORAGE_COEFFICIENTS` in `storage.py` is annotation-only with no value; task 6.1 fills it from TR-55 table 6-1 alongside its test.
**Context:** Every later task calls into `qdrainage/hydrology/`. Its API shape determines how the Processing algorithms, the dock widget, the results tables, and the v2 routing module are written — getting it wrong late is expensive. This is the one genuine design task remaining, which is why it is routed to Opus rather than Sonnet.
**Inputs:** The settled design (restated): SI units internally with imperial only at the UI boundary; Rational and SCS-CN methods; SCS dimensionless unit hydrograph with editable peak rate factor; Modified Rational trapezoidal hydrograph; IDF as either a tabulated duration×return-period grid or fitted coefficients; alternating-block, SCS Type I/IA/II/III, uniform, and user-CSV storm profiles; a run is all catchments × a set of return periods; results stored long-format.
**Work:** Design and write the dataclasses and function signatures for `qdrainage/hydrology/` — no algorithm bodies yet, only types, signatures, and docstrings stating units for every field and parameter. Cover at minimum: `Catchment` (area_m2, mean_slope, longest_flow_path_m, path_slope, cn, runoff_coefficient, tc_minutes, outlet point), `IDFCurve` (tabulated and coefficient variants) with an `intensity(duration_min, return_period_yr) -> float` method in mm/hr, `StormProfile` (ordinates as fraction-of-total-depth vs time), `DesignEvent` (return period, duration, climate uplift multiplier), `Hydrograph` (timestep, ordinates in m³/s), `Scenario` (captures Tc method, Ia ratio, AMC state, PRF, uplift — every choice that changes a number), and `RunResult`. Define the module split: `units.py`, `idf.py`, `storms.py`, `losses.py`, `tc.py`, `rational.py`, `scs.py`, `hydrographs.py`, `storage.py`. Write a short `qdrainage/hydrology/README.md` explaining the boundaries and the SI-internal rule.
**Scope fence:** Signatures, dataclasses, and docstrings only — leave every function body as `raise NotImplementedError`. Do not import QGIS. Do not design the GeoPackage schema (task 2.1) or any GUI.
**Output:** The module files above with complete type signatures and docstrings, plus `qdrainage/hydrology/README.md`.
**Acceptance:** `python -c "import qdrainage.hydrology"` succeeds in a bare interpreter; `pytest tests/test_no_qgis_imports.py` passes; every public function and dataclass field has a docstring or comment naming its unit; `grep -c "NotImplementedError" qdrainage/hydrology/*.py` is non-zero for each algorithm module.
**Depends on:** 0.1, 0.2

### Task 1.2 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09

> **Note for later Phase 1 tasks:** `WebFetch` is egress-blocked in this environment for every external host tried (nrcs.usda.gov, hydrocad.net, gnu.org). `WebSearch` works and returns enough detail to recover published worked-example values — use it to satisfy the citation criteria. TR-55 Example 3-1 reproduces to within 0.02% on the total Tc; segment AB is asserted with `abs=0.005 hr` rather than `rel=0.01` because the source prints only two decimals, which is ±1.67% on a 0.30 hr value.
**Context:** Time of concentration moves computed peak flows by a factor of 2–3 depending on method, so the plugin shows several methods side by side rather than picking one. Kirpich and SCS lag are imperial-native formulas; implementing them from a transcribed metric constant is a classic silent bug, so they must be written in their published imperial form with conversion at the function boundary.
**Inputs:** `qdrainage/hydrology/tc.py` and `units.py` signatures from task 1.1.
**Work:** Implement in `tc.py`: **Kirpich** (`Tc = 0.0078 L^0.77 S^-0.385`, L in ft, Tc in minutes), **SCS lag** (`Tlag = L^0.8 (S+1)^0.7 / (1900 Y^0.5)` with `S = 1000/CN - 10`, L in ft, Y in percent slope, Tlag in hours, `Tc = Tlag / 0.6`), and **TR-55 three-segment** (sheet flow via the Manning kinematic equation, shallow concentrated flow via the paved/unpaved velocity relations, channel flow via Manning's equation). Each takes SI inputs, converts to imperial internally, and returns minutes. Add a `time_of_concentration(...)` dispatcher returning a dict of every method's value plus the selected one, and apply a **minimum Tc floor defaulting to 5 minutes** (parameterised, applied after method selection, and reported as a flag when it clamps). Implement `units.py` fully: metres↔feet, m²↔ha↔acres, mm/hr↔in/hr, m³/s↔cfs.
**Scope fence:** Do not implement Bransby-Williams or kinematic-wave Tc. Do not touch losses, hydrographs, or IDF.
**Output:** Complete `qdrainage/hydrology/tc.py` and `units.py`; `tests/test_tc.py`.
**Acceptance:** `pytest tests/test_tc.py` passes with at least one test per method whose expected value is taken from a published worked example, cited by source in a comment, matched to within 1%; a test asserts the 5-minute floor clamps and sets its flag; a round-trip test asserts `ft_to_m(m_to_ft(x)) == pytest.approx(x)` for a range of x.
**Depends on:** 1.1

### Task 1.3 [model: claude-sonnet-5 | effort: high] [P] ✅ done 2026-08-09 — with one carried defect

> **⚠ CARRIED DEFECT — SCS distribution ordinates are unverified.** `qdrainage/resources/scs_24hr_distributions.csv` holds a *reconstruction* of the Type I/IA/II/III 24-hour mass curves, not a transcription of the source table: every NRCS host is egress-blocked in this build environment, and web search returns citations without digits. The curves are structurally sound (monotonic, F(0)=0, F(24)=1) and Type II's F(12.0)=0.663 matches the widely-reproduced published value, but the intermediate ordinates of Types I, IA and III are not verified. The file header says so in its first line. **This must be resolved before any release**: transcribe TR-55 Appendix B / NEH-630 Ch. 4 from the primary publication in an environment with network access, or from a print copy. Added to task 6.6's verification list. Until then the SCS storm profiles are a working default, not an authoritative dataset.
**Context:** The rainfall model is deliberately region-neutral so it works in Egypt, the US and the UK without licensed rainfall data. IDF data arrives as a table far more often than as fitted constants, so the tabulated grid is the primary path.
**Inputs:** `qdrainage/hydrology/idf.py` and `storms.py` signatures from task 1.1.
**Work:** Implement `idf.py`: a `TabulatedIDF` reading a CSV whose first column is duration in minutes and whose remaining columns are return periods in years, with bilinear interpolation in log-duration space and an explicit error (not silent extrapolation) outside the table's range; and a `CoefficientIDF` supporting the Talbot (`a/(t+b)`), Sherman (`a/(t+b)^c`) and Bernard (`a/t^c`) forms, plus a least-squares fitter that produces a `CoefficientIDF` from a `TabulatedIDF`. Implement `storms.py`: **alternating block** generated from any IDF (peak-centred; expose peak position as a fraction-of-duration parameter defaulting to 0.5), the four **SCS Type I/IA/II/III** 24-hour dimensionless curves as shipped data, a **uniform** block, and a **user CSV** loader (time fraction vs cumulative depth fraction). Every profile returns incremental depths summing to the event total within floating-point tolerance.
**Scope fence:** Do not implement FEH/FSR or any licensed rainfall dataset. Do not implement the duration sweep for critical storm — that is v2.
**Output:** Complete `idf.py`, `storms.py`, the SCS curve data file under `qdrainage/resources/`, `tests/test_idf.py`, `tests/test_storms.py`.
**Acceptance:** `pytest tests/test_idf.py tests/test_storms.py` passes; a test asserts every generated profile's incremental depths sum to the total depth within 1e-9; a test asserts out-of-range interpolation raises rather than extrapolating; a test round-trips a fitted `CoefficientIDF` against its source table to within 5%.
**Depends on:** 1.1

### Task 1.4 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09

> **Plan defect found and corrected during execution.** This plan originally specified the metric peak constant as `2.08` with Q in millimetres, and task 1.1 encoded that faithfully. It is wrong by a factor of ten: `2.08` is the constant for **Q in centimetres**. For Q in millimetres it is `5/24 = 0.208333`. Derivation: `V = 1000·A·Q` m³ for A in km² and Q in mm, and `qp = 0.75·V/Tp` for the SCS triangular hydrograph with `Tb = 2.67·Tp`, giving `0.75·1000/3600 = 0.2083`. Left uncorrected this would have made every SCS peak discharge 10× too large — a plausible-looking number, not a crash. `scs.py` now defines `METRIC_PEAK_CONSTANT_484 = 5.0/24.0` with the derivation in a comment. **Do not "restore" 2.08.**
**Context:** SCS-CN loss and the dimensionless unit hydrograph are the load-bearing numerical core — v2's level-pool routing consumes the hydrographs this produces, so errors here propagate.
**Inputs:** `qdrainage/hydrology/losses.py`, `scs.py`, `hydrographs.py` from task 1.1; `units.py` from 1.2; `storms.py` from 1.3.
**Work:** Implement `losses.py`: `S = 25400/CN - 254` (mm), runoff `Q = (P - Ia)^2 / (P - Ia + S)` for `P > Ia` else 0, with **`Ia = 0.2S` as the default and `Ia = 0.05S` selectable and clearly labelled a distinct formulation** (not a silent swap). Implement AMC I/III CN conversion, **defaulted off**, with the active condition recorded on the result. Implement `scs.py`: the SCS dimensionless unit hydrograph with **peak rate factor 484 default, user-editable** (metric form `qp = 0.2083·A·Q/Tp` — i.e. `5/24` — with A in km², **Q in mm**, Tp in hours, qp in m³/s), `Tp = D/2 + 0.6·Tc`, and a computational timestep `D` auto-selected as `≤ 0.133·Tc` and user-overridable. Implement `hydrographs.py`: convolution of incremental rainfall excess with the unit hydrograph, and superposition of multiple hydrographs at a common node with time alignment.
**Scope fence:** Do not implement level-pool/Puls routing — v2. Do not implement the Rational method (task 1.5).
**Output:** Complete `losses.py`, `scs.py`, `hydrographs.py`; `tests/test_losses.py`, `tests/test_scs.py`, `tests/test_hydrographs.py`.
**Acceptance:** `pytest tests/test_losses.py tests/test_scs.py tests/test_hydrographs.py` passes; each test's expected value is cited to a published worked example (TR-55 or NEH-4) in a comment and matched to within 2%; a test asserts hydrograph volume equals total runoff depth × area within 1%; a test asserts `Ia=0.05S` produces a different, documented result rather than silently equalling `0.2S`.
**Depends on:** 1.1, 1.2, 1.3

### Task 1.5 [model: claude-sonnet-5 | effort: high] [P] ✅ done 2026-08-09
**Context:** The Rational method gives a peak, not a hydrograph. The plugin draws one anyway, using the Modified Rational trapezoid, because that is the shape used for storage sizing and therefore the shape that survives into v2.
**Inputs:** `qdrainage/hydrology/rational.py` from task 1.1; `units.py`, `tc.py`, `idf.py`.
**Work:** Implement metric Rational `Q = 0.00278 · C · i · A` (i in mm/hr, A in ha, Q in m³/s) with the constant defined as a named module-level value carrying a derivation comment. Implement the Modified Rational trapezoidal hydrograph: rise over `Tc`, plateau over `D − Tc`, recession over `Tc`, degenerating to a symmetric triangle when `D = Tc`. Default the design duration to `D = Tc` for peak-flow calculation. Attach a machine-readable flag to every Rational hydrograph marking it an approximation of shape rather than a routed result, so the UI can label it.
**Scope fence:** Do not implement a duration sweep to find the critical storm — v2. Do not implement SCS methods.
**Output:** Complete `qdrainage/hydrology/rational.py`; `tests/test_rational.py`.
**Acceptance:** `pytest tests/test_rational.py` passes; a test computes a textbook Rational peak cited by source to within 1%; a test asserts the trapezoid's area equals `C·i·A·D` within 1%; a test asserts the shape degenerates to a symmetric triangle at `D = Tc`; a test asserts the approximation flag is set.
**Depends on:** 1.1, 1.2, 1.3

### Task 1.7 [model: claude-sonnet-5 | effort: high] — ADDED 2026-08-09 during execution ✅ done 2026-08-09
**Context:** A gap in the original plan. Task 1.1 created `catchment.py`, `scenario.py` and `results.py` to hold the shared dataclasses, but tasks 1.2–1.5 were each scoped to a specific algorithm module and 6.1 owns only `storage.py` — so **no task was ever assigned to implement these three modules' bodies**. 25 `NotImplementedError` stubs remain in them. Task 2.1 (GeoPackage round-trip) and 5.2 (run analysis) both consume them, so this blocks Phase 2.
**Inputs:** `qdrainage/hydrology/catchment.py` (4 stubs), `scenario.py` (11 stubs), `results.py` (10 stubs); the completed `units.py`, `tc.py`, `idf.py`, `storms.py`, `losses.py`, `scs.py`, `hydrographs.py`, `rational.py`.
**Work:** Implement every remaining body in those three modules: `Catchment`'s derived properties and validation (`area_ha`, `require()`, …); `Scenario`'s `fingerprint()`, `to_dict()`, `describe()` and any defaulting; `RunResult`/`CatchmentEventResult`/`HydrographRow` construction, the long-format flattening, `run_scenario` and `compare_runs`. `Scenario.fingerprint()` must be **stable across processes** (no `hash()`, which is salted per interpreter run) because task 5.2 uses scenarios to version runs that persist in a GeoPackage.
**Scope fence:** Do not touch `storage.py` — that is task 6.1. Do not import QGIS or NumPy. Do not change any signature without reporting it.
**Output:** Complete `catchment.py`, `scenario.py`, `results.py`; `tests/test_catchment.py`, `tests/test_scenario.py`, `tests/test_results.py`.
**Acceptance:** `pytest tests/` passes; `grep -c "raise NotImplementedError"` returns 0 for all three modules; a test asserts `Scenario.fingerprint()` is identical across two separate interpreter processes for the same inputs and differs when any recorded choice changes; a test builds a two-catchment, two-return-period `RunResult` and asserts the long-format hydrograph rows round-trip.
**Depends on:** 1.2, 1.3, 1.4, 1.5

### Task 1.6 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09

> **Result:** 42 validation cases — **7 published, 35 analytic** — with the class shown in its own column. `docs/validation.md` regenerates byte-identically and CI diffs it. Phase 1 closed at **362 passing tests**.

> **⚠ ENVIRONMENT CONSTRAINT affecting Phases 2-6.** The execution container has **no QGIS, no GDAL/OGR, no fiona and no `ogrinfo`** — only `sqlite3` and (installed during execution) NumPy. PyPI is reachable but QGIS is not pip-installable. Consequently every acceptance criterion phrased as "install into QGIS 3.40 and observe X" **cannot be executed during this build**; that code is written and statically checked only, with runtime verification deferred to task 6.3's `qgis/qgis:release-3_40` Docker CI job and to manual testing. Task 2.1 is unaffected: a GeoPackage is SQLite plus specified metadata tables and is verifiable with `sqlite3` alone. **Treat every Phase 2-6 task marked done as "written, not run" unless its note says otherwise.**

**Context:** For a free plugin competing with commercial software, demonstrable agreement with published worked examples is the entire credibility argument. The validation document must be generated from the test suite so it can never drift from the code.
**Inputs:** All test files from tasks 1.2–1.5.
**Work:** Add a pytest plugin or conftest hook that records, for every test decorated with a new `@validation_case(source=..., expected=..., computed=..., tolerance=...)` marker, the method name, the citation, the expected value, the computed value, and the deviation. Add a `scripts/build_validation_doc.py` that runs the suite and renders `docs/validation.md` as a table grouped by method. Retrofit the existing tests from tasks 1.2–1.5 to use the marker. Add a CI step that regenerates the document and fails if it differs from the committed copy.
**Scope fence:** Do not write prose analysis of the results — the document is a generated table plus a short generated header. Do not add QGIS integration tests.
**Output:** The pytest marker/hook, `scripts/build_validation_doc.py`, generated `docs/validation.md`, a CI step in `.github/workflows/test.yml`.
**Acceptance:** `python scripts/build_validation_doc.py` regenerates `docs/validation.md` byte-identically on a clean tree; every method implemented in Phase 1 appears in the table with a non-empty citation; changing a hardcoded expected value in a test and re-running produces a diff, so CI would fail.
**Depends on:** 1.2, 1.3, 1.4, 1.5

---

## Phase 2 — Thin vertical slice

Proves the QGIS plumbing end-to-end before the expensive modules land.

### Task 2.1 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09 (verified, not QGIS-run)

> **As built:** written against `sqlite3` directly rather than OGR, so the model layer stays importable in a bare interpreter like `hydrology/`. Structural GeoPackage conformance verified independently: `application_id=0x47504b47`, `user_version=10300`, all nine tables registered in `gpkg_contents`, POLYGON/LINESTRING/POINT in `gpkg_geometry_columns`. **The OGR/`ogrinfo` round-trip was NOT run** — no GDAL in the container — and is deferred to task 6.3's Docker CI job. `connections` uses `BEFORE INSERT`/`UPDATE` triggers for referential integrity because SQLite has no polymorphic foreign keys. `tests/test_no_qgis_imports.py` now guards `qdrainage/model/` too. Suite at 406 tests.

**Context:** A QDrainage model lives in a single GeoPackage so it is inspectable, editable, versionable, and shareable. Schema migration is misery to retrofit, so the version marker ships in the first commit.
**Inputs:** The hydrology dataclasses from task 1.1.
**Work:** Create `qdrainage/model/gpkg.py` implementing creation of and access to a model GeoPackage with these tables: `meta` (schema_version, dem_path, dem_hash, created_at, crs), `catchments` (polygon; id, name, area_m2, perimeter_m, centroid, mean_elev, mean_slope, longest_flow_path_m, path_slope_1085, tc_minutes, tc_method, cn, runoff_coefficient, outlet_x, outlet_y, params_stale), `connections` (line; from_type, from_id, to_type, to_id), `sw_controls` (point; id, name, control_type enum, depth_area_table_json), `idf_curves`, `storm_profiles`, `scenarios` (Tc method, Ia ratio, AMC state, PRF, uplift, timestep), `runs` (scenario_id, timestamp, return_periods), `hydrographs` (long-format: run_id, catchment_id, return_period, t_seconds, q_cumecs). Include a migration framework keyed on `meta.schema_version` even though there is only one version.
**Scope fence:** Do not implement level-pool routing fields or stage-storage geometry beyond the depth–area JSON blob. Do not build any GUI.
**Output:** `qdrainage/model/gpkg.py`, `tests/test_gpkg.py`.
**Acceptance:** `pytest tests/test_gpkg.py` passes; a test creates a model, writes and reads back one catchment, and asserts `meta.schema_version` is present; a test asserts opening a GeoPackage with an unknown future schema_version raises a clear error rather than corrupting it; the created file opens in `ogrinfo` (or `fiona`) listing all spatial and non-spatial tables.
**Depends on:** 1.1

### Task 2.2 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09 (WRITTEN, NOT RUN)

> **Verification status:** static checks only — `py_compile`, `ast.parse(feature_version=(3,9))` and `pyflakes` all clean; bare-import guarantee confirmed to still hold through `provider/common.py`; 412 tests pass. **No QGIS behaviour was observed.** All three original acceptance criteria (toolbox group appears, algorithm result matches `hydrology.rational`, EPSG:4326 layer is rejected) are deferred to task 6.3's Docker CI job. The pure-logic half of the CRS block (`crs_block_message`) *is* genuinely tested.
> **As built:** an extra module `qdrainage/plugin.py` holds the plugin class, and `classFactory()` imports it lazily inside the function body — a module-level import would have broken the bare-import guarantee. Algorithm `group()`/`groupId()` is `Hydrology`/`hydrology` under the QDrainage provider rather than a redundant `QDrainage > QDrainage` tree. Unverifiable QGIS enum spellings (`QgsProcessingParameterFile.File`, `QgsProcessingParameterNumber.Double`, `QgsProcessing.TypeVectorPolygon`, `QgsFeatureSink.FastInsert`, `QVariant.*`) use the long-established unscoped forms; a typo there surfaces first in 6.3.

**Context:** The vertical slice proves the Processing plumbing before the terrain and GUI modules exist. Every calculation is exposed as a Processing algorithm; the dock widget will later call these same algorithms rather than duplicating logic.
**Inputs:** `qdrainage/hydrology/` (Phase 1), `qdrainage/model/gpkg.py` (2.1).
**Work:** Implement `qdrainage/provider/provider.py` (a `QgsProcessingProvider` subclass registered from `classFactory`) and one algorithm `qdrainage/provider/rational_peak.py` that takes a catchment polygon layer, a C value, an IDF CSV, and a return period, and writes peak flows back as a layer attribute. Wire `hasProcessingProvider=yes` through `__init__.py` so the provider loads. Enforce the **hard CRS block**: if the input layer is in a geographic CRS, raise a `QgsProcessingException` naming the layer and suggesting a projected CRS — do not warn and continue.
**Scope fence:** Do not build the dock widget or any map tool. Do not implement SCS, hydrographs, or terrain algorithms — one algorithm only.
**Output:** `qdrainage/provider/provider.py`, `qdrainage/provider/rational_peak.py`, updated `qdrainage/__init__.py`.
**Acceptance:** Installing the plugin into QGIS 3.40 shows a "QDrainage" group in the Processing Toolbox containing "Rational peak flow"; running it on the example catchment produces a peak-flow attribute matching the value `qdrainage.hydrology.rational` computes for the same inputs; running it on an EPSG:4326 layer fails with a message naming the layer.
**Depends on:** 1.5, 2.1

---

## Phase 3 — Terrain

### Task 3.1 [model: claude-opus-5 | effort: xhigh] ✅ done 2026-08-09 (fully verified)

> **Verified independently by the orchestrator**, not just by the agent's own suite: zero strict-descent violations after fill at 0 m, 3000 m and 8000 m base elevation; cardinal beats diagonal on equal raw drop (slope is per unit distance); C-ordered and Fortran-ordered inputs give byte-identical direction arrays; non-square cell sizes change routing; `filled >= original` everywhere; accumulation on a 1x3 slope is exactly 1,2,3. Suite at **468 tests**.
> **Conventions fixed here, depended on downstream:** ESRI D8 codes (`1=E, 2=SE, 4=S, 8=SW, 16=W, 32=NW, 64=N, 128=NE`, `0 = no flow`), canonical tie-break order E,SE,S,SW,W,NW,N,NE with lowest index winning, and `D8_ROTATION_DEGREES` mapping code to degrees clockwise from north — **task 3.3 must render arrows from that table, not its own.** eps = 1e-3 m floored at `nextafter`, justified against the float32 ULP (2.4e-4 at 3000 m). Extra modules beyond the three named: `codes.py`, `errors.py`, `_common.py`, `pipeline.py` (`analyse_dem` chains fill to route to accumulate, carrying the nodata mask).
> **Performance:** peak memory ~7x the float32 DEM (3.5x retained); a 20.25 M-cell DEM ran end to end in 40.8 s at 539 MB. Accumulation is float64 deliberately — float32 stops counting exactly at 16.7 M cells.
> **Process note:** the agent mutation-tested its own suite (19 deliberate breakages, 18 caught, the survivor a genuine no-op). It also declared the NumPy dependency in `pyproject.toml` and `.github/workflows/test.yml`, which CI previously lacked — without that every new test would have failed on CI.

**Context:** This is the numerically subtle, performance-sensitive core of the plugin and the one place where a naive implementation silently produces wrong-looking arrows or exhausts memory on a real DEM. It is routed to Opus rather than Sonnet because tie-breaking, flat handling, edge handling and memory layout interact, and getting them wrong is not caught by a passing test.
**Inputs:** `qdrainage/terrain/` package stub from task 0.1.
**Work:** Implement in `qdrainage/terrain/`: **priority-flood ε-fill** depression conditioning (Barnes, Lehman & Mulla 2014) using `heapq`, which leaves a strictly monotonic surface so no flat-resolution step is needed; **D8 flow direction** with **deterministic lowest-index tie-breaking** among equal steepest-descent neighbours (never first-found-by-iteration-order, which would make results depend on array traversal); **D8 flow accumulation**; and a **depression mask** emitted as a separate output. Boundary cells drain off the edge; nodata is sink-and-terminate. Use `float32` for elevations and `uint8` for direction codes throughout. Expose a progress callback and a cancellation flag so the QGIS layer can drive a `QgsTask`, but do **not** import QGIS.
**Scope fence:** Do not implement breaching/carving (v2), D-infinity, or GRASS/WhiteboxTools delegation. Do not write the QGIS wrapper or the arrow symbology — those are 3.2 and 3.3. Do not add a numba dependency.
**Output:** `qdrainage/terrain/fill.py`, `d8.py`, `accumulation.py`; `tests/test_terrain.py`.
**Acceptance:** `pytest tests/test_terrain.py` passes; a test on a hand-constructed 5×5 DEM with a known single depression asserts the exact filled surface and the exact D8 code array; a test asserts running the same input twice produces byte-identical direction arrays (determinism); a test asserts a plateau with two equal-descent neighbours picks the lower index; a test asserts dtypes are `float32`/`uint8`; a test asserts accumulation on a simple slope equals the expected upstream cell count.
**Depends on:** 0.1, 0.2

### Task 3.2 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09 (WRITTEN, NOT RUN)

> **Verification status:** static checks clean (`py_compile`, `ast.parse(feature_version=(3,9))`, `pyflakes`); **495 tests** pass. QGIS-free helpers were extracted into `qdrainage/provider/raster_common.py` and genuinely tested (27 tests) — including that feet-to-metres is **exactly 0.3048**, giving the 3.280839895013123 slope ratio, which covers the arithmetic half of the plan's headline correctness scenario. **No QGIS or GDAL behaviour was observed**; all four original acceptance criteria are deferred to task 6.3.
> **Note for task 6.3:** each algorithm conditions the DEM internally rather than requiring a pre-filled input, so verifying D8 output against `terrain.flow_direction` must compare against the algorithm's **optional filled-DEM output**, not the raw input DEM — otherwise the comparison fails spuriously.
> **As built:** `raster_common.py` (pure) and `raster_io.py` (GDAL-facing) split so the testable logic is not trapped behind an unimportable module; `load_dem` runs CRS block, unit warning, large-DEM warning, read and convert once for all four algorithms; every raster write asserts its dtype before writing.

**Context:** Terrain work on a large DEM takes tens of seconds to minutes, so it must run in a cancellable `QgsTask` or QGIS freezes and the user force-quits.
**Inputs:** `qdrainage/terrain/` (3.1); `qdrainage/provider/provider.py` (2.2).
**Work:** Add Processing algorithms `Fill depressions`, `D8 flow direction`, `D8 flow accumulation` and `Depression mask` to the provider, each reading a raster via GDAL into NumPy, calling the terrain package, and writing the result back as a raster. Persist the conditioned DEM as an optional output. Wire the terrain package's progress callback to `QgsProcessingFeedback.setProgress` and its cancellation flag to `feedback.isCanceled()`. Add a **soft warning above 20 million cells** offering to clip to the current canvas extent. Add a **DEM vertical-unit setting (m/ft)** on the DEM input, converting to metres before any slope computation. Enforce the same hard geographic-CRS block as task 2.2.
**Scope fence:** Do not implement the arrow rendering or the density slider — that is 3.3. Do not implement pour-point delineation — that is 4.2.
**Output:** Four new algorithm modules under `qdrainage/provider/`.
**Acceptance:** Running "D8 flow direction" on the example DEM in QGIS produces a raster whose values match `qdrainage.terrain.d8` computed directly on the same array; the progress bar advances and Cancel stops the run within a few seconds; a 25-million-cell DEM triggers the warning; a DEM tagged as feet produces slopes 3.28× smaller than the same DEM tagged as metres.
**Depends on:** 2.2, 3.1

### Task 3.3 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09 (pure logic verified; QGIS parts NOT run)

> **Verified independently:** all-`NO_FLOW` blocks emit no arrow; mixed blocks ignore zeros; modal tie-break follows `D8_CANONICAL_ORDER` (E beats S, S beats N, SE beats NE); `estimated_block_count` gives exactly 100.0x reduction from n=1 to n=10 and keeps partial edge blocks (305x305 at n=10 -> 961). Rotation comes from `terrain.D8_ROTATION_DEGREES`, not a second table. **525 tests.**
> **⚠ FOR TASK 6.3 TO CHECK VISUALLY:** the `.qml` binds data-defined `angle` directly to `rotation`. QGIS marker angle is documented as clockwise from north, matching `D8_ROTATION_DEGREES` — but nobody has confirmed QGIS's built-in arrow marker is drawn pointing north at angle 0. **If it is not, every arrow is systematically rotated and will still look plausible.** Also unverified: `context.getMapLayer(dest_id)` resolving the new sink in `postProcessAlgorithm` (wrapped so a wrong assumption degrades to a missing style plus a warning, not a crash).
> **Policies fixed here:** partial edge blocks kept; modal tie-break by lowest canonical index. Note the canonical order happens to coincide with ascending ESRI code value — the implementation does not rely on that coincidence, but a test cannot distinguish the two rules.

**Context:** The flow arrows are the plugin's most persuasive visual output, and one arrow per cell on a 10-million-cell DEM will kill the canvas — decimation is not optional.
**Inputs:** D8 direction raster from task 3.2.
**Work:** Implement an algorithm and a dock action that generate a point layer of flow-direction arrows: sample the D8 raster in N×N blocks taking the **modal direction** per block, emit one point per block with a `rotation` attribute in degrees, and apply a rotation-data-defined arrow marker symbol via `QgsMarkerSymbol` so arrows point downslope. Add an **arrow density slider** (1 arrow per N×N cells) that regenerates on change. Ship the symbology as a `.qml` style file loaded from `resources/`.
**Scope fence:** Do not implement streamline tracing or animated flow. Do not add a second symbology theme.
**Output:** An arrow-generation algorithm, `qdrainage/resources/styles/flow_arrows.qml`, and the density control.
**Acceptance:** Running on the example DEM adds a styled point layer whose arrows visibly follow valley lines; setting the slider from 1 to 10 reduces the feature count by roughly 100×; a unit test asserts the modal-direction block reduction returns the most frequent code in a hand-built block.
**Depends on:** 3.2

---

## Phase 4 — Catchments and parameters

### Task 4.1 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09 (pure logic verified; QGIS parts NOT run)

> **Verified independently:** polygon area and intersection exact; edge-touching polygons give zero overlap and are excluded; `coverage_diagnostic` reports over-coverage unclamped (200% for two overlapping catchments on a 100 m2 DEM) rather than hiding it; `gui.geometry` and `gui.workflow` import in a bare interpreter while `gui.dock` correctly requires QGIS. **568 tests.**
> **As built:** the testable logic lives in `qdrainage/gui/geometry.py` (shoelace area, Sutherland-Hodgman intersection — exact when either polygon is convex, documented approximation for concave-vs-concave) and `qdrainage/gui/workflow.py` (`WorkflowStep`, `ModelState`, `compute_step_statuses`). `DEFINE_CATCHMENTS` gates on `dem_registered` only, not `terrain_derived`, since manual drawing is the primary path. `BlockedReason` is an enum rather than a formatted string so the dock maps each to its own literal `self.tr()` call.
> **NOT executed:** dock opening in QGIS, drawing producing a visible GeoPackage row, the overlap warning appearing on the message bar, map-tool activation/cursor behaviour. Deferred to manual testing and 6.3.

**Context:** Urban catchments follow kerbs, roofs and gully positions rather than terrain divides, which is exactly why practitioners draw them by hand. Manual drawing is therefore the primary path, not a fallback.
**Inputs:** `qdrainage/model/gpkg.py` (2.1); `qdrainage/gui/` stub.
**Work:** Build the QDrainage dock widget (`QDockWidget`, constructed in Python rather than from a `.ui` file) with the workflow ordering: register DEM → derive terrain → define catchments → assign parameters → assign rainfall → run → results. Implement a `QgsMapTool` for drawing a catchment polygon that writes directly into the model GeoPackage's `catchments` layer. Implement **overlap detection that warns but never blocks**, and a coverage diagnostic reporting total catchment area against DEM area. Wrap every user-facing string in `self.tr()`.
**Scope fence:** Do not implement pour-point delineation (4.2), parameter derivation (4.3), or the results tabs (5.4). Do not ship any translation file.
**Output:** `qdrainage/gui/dock.py`, `qdrainage/gui/tools/draw_catchment.py`, and the dock registration in `__init__.py`.
**Acceptance:** The dock opens from the QDrainage toolbar button in QGIS 3.40; drawing a polygon adds a row to the GeoPackage's `catchments` table visible in the attribute table; drawing two overlapping polygons shows a warning and still saves both; every string literal shown to the user is inside a `self.tr()` call (verified by grep for quoted text in `setText`/`setWindowTitle`/`setToolTip` calls).
**Depends on:** 2.1, 2.2

### Task 4.2 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-09 (pure logic verified; QGIS parts NOT run)

> **Verified independently:** `upstream_mask` against a hand-built two-outlet D8 grid (exact expected boolean masks), a regression test that `NO_FLOW` (code 0) is never misread as "drains east", and a 4000-cell chain traced with the recursion limit deliberately lowered to 150 (proves the explicit-stack traversal, not merely that it's fast enough not to matter). `snap_pour_point`'s tie-break (max accumulation → nearest → lowest bearing in `D8_CANONICAL_ORDER`'s rotational sense) pinned with a full eight-neighbour tie sweep, edge-clamping, all-nodata-window and zero-radius cases. `polygonize_mask` against a solid block (exact 4-vertex square, area 9), a block with a hole (outer ring only, area 25 not 24 — the documented v1 policy), two disjoint regions, a diagonal corner-only pinch (stays two rings, not one self-crossing loop), and a concave L-shape (6 vertices, area 5). `compare_catchments`'s set arithmetic on a deliberately offset (mis-drawn) mask, plus an explicit non-aliasing test (mutating an input after the call does not change the result). **38 new tests, 606 total.**
> **As built:** `qdrainage/terrain/watershed.py` reuses `terrain.accumulation.flow_receivers` and inverts it once into a CSR donor index (stable sort, O(n log n)) rather than rescanning the grid per traversal step. `polygonize_mask` cancels shared cell edges then joins survivors by always taking the most-clockwise remaining edge at each vertex — the same construction that separates hole rings from outer rings (by signed-area sign) also naturally keeps diagonally-touching regions as separate rings. `qdrainage/gui/tools/pour_point.py` follows `draw_catchment.py`'s split exactly: the map tool only reports a clicked point, `qdrainage/gui/dock.py` does the raster reading (`QgsRasterBlock.value()`, not GDAL directly), the pixel-grid ↔ world-CRS arithmetic, and the `write_catchment`/memory-layer calls. The comparison overlay (`_compare_from_point`) never calls `write_catchment` on the catchment being compared — it only ever creates new, separate memory layers — so the "never overwrites the drawn geometry" guarantee holds structurally, not by convention.
> **NOT executed:** loading real Flow Direction/Accumulation rasters in QGIS, a canvas click actually producing a plausible catchment, the comparison overlay's memory layers rendering, any CRS-transform code path. Deferred to manual testing and 6.3.

**Context:** Pour-point delineation is nearly free once D8 accumulation exists, and it is the feature that makes the tool feel like magic in a demo. It complements manual drawing rather than replacing it.
**Inputs:** D8 direction and accumulation from task 3.2; the dock from 4.1.
**Work:** Implement upstream-area delineation in `qdrainage/terrain/watershed.py` (pure Python: given a D8 direction array and a seed cell, return the boolean mask of all cells draining to it), a `QgsMapTool` that takes a canvas click as the pour point, and polygonisation of the resulting mask into a catchment feature. Snap the clicked point to the maximum-accumulation cell within a user-adjustable radius (default 3 cells — see Open questions). Add a **"compare to terrain-derived" overlay** that, for a manually drawn catchment, delineates from its outlet point and displays the divergence as a separate layer without overwriting the drawn geometry.
**Scope fence:** Do not implement automatic full-basin decomposition by stream threshold. Do not change the manual drawing tool's behaviour.
**Output:** `qdrainage/terrain/watershed.py`, `qdrainage/gui/tools/pour_point.py`, the comparison overlay action, `tests/test_watershed.py`.
**Acceptance:** `pytest tests/test_watershed.py` passes with a hand-built D8 array whose upstream set is known exactly; clicking in a valley on the example DEM produces a plausible catchment polygon; the comparison overlay on a deliberately mis-drawn catchment shows a visible difference polygon and leaves the original geometry unmodified.
**Depends on:** 3.2, 4.1

### Task 4.3 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10
**Context:** Derived parameters are stored as columns rather than computed live, so a user can open a model and read its numbers without the source DEM on disk — with a staleness flag telling them when those numbers no longer match the terrain.
**Inputs:** `qdrainage/terrain/` (3.1), `qdrainage/hydrology/tc.py` (1.2), `qdrainage/model/gpkg.py` (2.1).
**Work:** Implement a "Derive catchment parameters" Processing algorithm and a dock action computing, per catchment: **planimetric** area, perimeter, centroid, mean elevation, mean slope, **longest flow path** (traced through the D8 array from the hydraulically most distant cell to the outlet) and its **10–85 slope**. Write results into the `catchments` columns. Compute all three Tc methods and store both the selected value and the full set for side-by-side display. Set `params_stale = 1` whenever the stored `dem_hash` no longer matches the current DEM, and surface *why* in the UI. Add a "Recompute parameters" action clearing the flag.
**Scope fence:** Do not compute surface (terrain-following) area — planimetric only. Do not implement CN/C assignment (4.5).
**Output:** The parameter-derivation algorithm, the dock action, `tests/test_catchment_params.py`.
**Acceptance:** `pytest tests/test_catchment_params.py` passes with a synthetic catchment whose area, longest flow path and 10–85 slope are known analytically; deriving parameters on the example dataset populates every column; editing the DEM file sets `params_stale` and the dock shows a message naming the DEM; recomputing clears it.
**Depends on:** 3.2, 4.1, 1.2

### Task 4.4 [model: claude-sonnet-5 | effort: high] [P] ✅ done 2026-08-10
**Context:** The map itself is the most persuasive output this plugin produces — peak flows joined back onto the catchment layer and styled by graduated colour. That join also gives the user a familiar QGIS surface for their results.
**Inputs:** `qdrainage/model/gpkg.py` (2.1); the results tables.
**Work:** Implement a results-to-layer join writing each run's per-return-period peak flows back onto the `catchments` layer as columns named `Q_2`, `Q_5`, `Q_10`, `Q_100` etc., and ship a graduated-symbology `.qml` keyed on a chosen return period. Add an "Assumptions strip" widget, always visible in the dock, showing the active **Tc method, `Ia` ratio, AMC state, climate uplift factor, PRF, and any Tc-floor clamps applied** — because each of these silently changes the numbers.
**Scope fence:** Do not build the three results tabs (5.4). Do not implement CSV export (5.5).
**Output:** The join logic, `qdrainage/resources/styles/peak_flow.qml`, `qdrainage/gui/assumptions_strip.py`.
**Acceptance:** After a run, the catchments layer gains one `Q_*` column per return period whose values equal the stored run results; applying the shipped style renders a graduated map; changing the Tc method updates the assumptions strip immediately; a catchment whose Tc was clamped to the floor is listed in the strip.
**Depends on:** 2.1, 4.3

### Task 4.5 [model: claude-sonnet-5 | effort: medium] [P] ✅ done 2026-08-10
**Context:** The two lookup tables have different legal footing: TR-55's CN tables are USDA publications and public domain, while the runoff-coefficient tables everyone actually uses come from copyrighted handbooks. Shipping one verbatim would be a real licensing problem in a GPLv3 repo.
**Inputs:** `qdrainage/resources/`, the `catchments` schema from 2.1.
**Work:** Ship `resources/lookup/cn_tr55.csv` transcribed from **TR-55 Tables 2-2a–2-2d** (land use × hydrologic soil group A–D) with a citation header, and `resources/lookup/c_values.csv` as a **short, clearly-labelled indicative starter set** using widely-agreed ranges for broad categories (roofs, asphalt, concrete, gravel, grass on flat/moderate/steep slopes) — not transcribed from any single copyrighted source. Implement area-weighted assignment: intersect catchments with a user-supplied landuse (and, for CN, soil-group) polygon layer, look up values from the editable CSV, and write the area-weighted result plus a note recording how it was derived. Support a manually typed value as an alternative. Write `docs/lookup-tables.md` presenting the CN table as authoritative-with-verification and the C table as "replace these with values from your local drainage standard", and flag both in the About dialog as **user-verifiable inputs, not software outputs**.
**Scope fence:** Do not transcribe C values from ASCE, Chow, or any state DOT manual. Do not implement soil-group derivation from a soil raster.
**Output:** The two CSVs, the weighting implementation, `docs/lookup-tables.md`, `tests/test_lookup.py`.
**Acceptance:** `pytest tests/test_lookup.py` passes with a two-polygon landuse layer whose area-weighted C is known by hand; `cn_tr55.csv` covers all four hydrologic soil groups and carries a TR-55 citation in its header; `c_values.csv` header contains the string "indicative"; the About dialog text names both tables as user inputs.
**Depends on:** 2.1, 4.1

---

## Phase 5 — Rainfall, runs and results

### Task 5.1 [model: claude-sonnet-5 | effort: medium] ✅ done 2026-08-10
**Context:** The IDF and storm-profile machinery already exists in `hydrology/`; this task is the QGIS-side import, storage and editing surface for it.
**Inputs:** `qdrainage/hydrology/idf.py`, `storms.py` (1.3); `gpkg.py` (2.1).
**Work:** Build the rainfall panel in the dock: import an IDF CSV into the `idf_curves` table, optionally fit coefficients from it, preview the curve, select or import a storm profile into `storm_profiles`, and define a design event (return period set, duration, **climate uplift multiplier stored as a first-class field, not baked into the IDF**). Add a Processing algorithm exposing the same import so it can be scripted.
**Scope fence:** Do not implement a critical-duration sweep. Do not add FEH/FSR support.
**Output:** `qdrainage/gui/rainfall_panel.py`, an IDF import algorithm.
**Acceptance:** Importing the example IDF CSV populates `idf_curves` and renders a preview plot; a stored design event round-trips through the GeoPackage with its uplift factor intact and separate from the IDF values; the fitted-coefficient path reproduces the tabulated intensities to within 5%.
**Depends on:** 1.3, 2.1

### Task 5.2 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10
**Context:** A run is all catchments × a set of return periods, because the multi-return-period table *is* the deliverable in a drainage report. Building it as a loop over single runs would make the results UI awkward forever.
**Inputs:** All of `qdrainage/hydrology/`; `gpkg.py` (2.1); catchment parameters (4.3); rainfall (5.1).
**Work:** Implement the "Run analysis" Processing algorithm and dock action: capture every method choice into a new `scenarios` row, create a `runs` row referencing it, then for each catchment × each return period compute the Rational peak, the SCS-CN peak and hydrograph, and the Modified Rational hydrograph, writing hydrographs long-format into `hydrographs`. Results are **versioned, never overwritten**, so two scenarios can be compared side by side. Run inside a `QgsTask` with progress and cancel. On completion, trigger the results-to-layer join from task 4.4.
**Scope fence:** Do not compute control storage — that is 6.1. Do not build the results tabs — that is 5.4.
**Output:** `qdrainage/provider/run_analysis.py`, the dock action.
**Acceptance:** A run over 3 catchments × 4 return periods writes 12 peak-flow records and 12 hydrographs; re-running with a different Tc method creates a second `runs` row and leaves the first intact; the `scenarios` row records every method choice such that the numbers can be traced back to their assumptions; cancelling mid-run leaves no partial `runs` row.
**Depends on:** 1.4, 1.5, 4.3, 4.4, 5.1

### Task 5.3 [model: claude-haiku-4-5 | effort: low] [P] ✅ done 2026-08-10
**Context:** matplotlib is bundled with the Windows QGIS installer and usually present elsewhere, but not guaranteed — so the import must be guarded and the plugin must degrade to a table rather than failing to load. This is a small, mechanical, well-specified piece of defensive plumbing.
**Inputs:** none beyond the dock skeleton (4.1).
**Work:** Create `qdrainage/gui/plotting.py` exposing a single `make_plot_widget(parent)` factory that attempts `from matplotlib.backends.backend_qtagg import FigureCanvas` inside a `try/except ImportError` and returns either a canvas-backed plot widget or a `QTableWidget` fallback that displays the same series as numbers. Expose `PLOTTING_AVAILABLE` as a module-level boolean. Add `matplotlib` to the `metadata.txt` plugin dependencies note and a docs line giving the install command for users who lack it.
**Scope fence:** Do not write any actual chart code — callers supply the series. Do not add pyqtgraph, QtCharts, or any bundled JS charting library.
**Output:** `qdrainage/gui/plotting.py`, a metadata note, a docs line.
**Acceptance:** `python -c "import qdrainage.gui.plotting"` succeeds; simulating the ImportError (by monkeypatching `sys.modules['matplotlib']` to `None` in a test) makes `PLOTTING_AVAILABLE` false and `make_plot_widget` return a `QTableWidget` without raising.
**Depends on:** 4.1

### Task 5.4 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10
**Context:** A run produces a peak matrix, many hydrographs, control summaries and warnings — too much for one panel. The three-tab split matches how the numbers are actually consumed.
**Inputs:** Run results (5.2); the plotting factory (5.3); the assumptions strip (4.4).
**Work:** Build three results tabs in the dock: **Summary** (a catchments × return-periods matrix of peak flows), **Hydrographs** (multi-select catchments, overlaid plot via `make_plot_widget`), and **Controls** (inflow summation per control, plus the storage figure once task 6.1 lands). Keep the assumptions strip visible above all three tabs rather than inside any one of them. Add a scenario selector so two runs can be compared.
**Scope fence:** Do not implement CSV export (5.5) or the PDF report (6.2).
**Output:** `qdrainage/gui/results/` with the three tab widgets.
**Acceptance:** After a run the Summary tab shows one row per catchment and one column per return period matching the stored values; selecting two catchments in the Hydrographs tab overlays both series; with matplotlib unavailable the Hydrographs tab shows the table fallback and does not raise; switching the scenario selector changes the displayed numbers.
**Depends on:** 5.2, 5.3, 4.4

### Task 5.5 [model: claude-haiku-4-5 | effort: low] [P] ✅ done 2026-08-10
**Context:** CSV export is the real deliverable — engineers will move the numbers into Excel regardless of what renders on screen — and it is straightforward, well-specified work.
**Inputs:** The `runs` and `hydrographs` tables (2.1, 5.2).
**Work:** Implement CSV and clipboard export for: the peak-flow summary matrix, a selected hydrograph, and all hydrographs for a run (long format). Add an export button to each results tab and a matching Processing algorithm for scripted use. Include the scenario's assumptions (Tc method, Ia ratio, AMC state, uplift, PRF) as commented header lines at the top of every exported file.
**Scope fence:** Do not implement XLSX export — the format is reachable from CSV and the writer dependency is an unnecessary gamble. Do not implement the PDF report.
**Output:** `qdrainage/io/csv_export.py`, export buttons, an export algorithm.
**Acceptance:** Exporting the summary produces a CSV whose values match the results tab exactly; every exported file's header comment names the Tc method and Ia ratio used; the clipboard action pastes a tab-separated block into a spreadsheet with correct row/column alignment.
**Depends on:** 5.2

---

### Task 5.6 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10 — ADDED 2026-08-10 during execution
**Context:** A second gap in the original plan, found while building the results tabs. Task 2.1's schema stores `hydrographs` long-format but **no table holds the scalar per-catchment peak flows**, so a `RunResult` cannot be rebuilt from disk: reopening a saved model loses every peak-flow number. That silently contradicts the settled design that runs are "versioned, never overwritten, so two scenarios can be compared side by side" — today they can only be compared within one session, via an in-memory cache. Tasks 6.1, 6.2 and 6.3 all consume run results, so this blocks Phase 6.
**Inputs:** `qdrainage/model/gpkg.py` (schema v4), `qdrainage/model/run_orchestration.py` (`persist_run`), `qdrainage/hydrology/results.py` (`RunResult`, `CatchmentEventResult`), `qdrainage/gui/results/container.py` (currently caches runs in memory).
**Work:** Add a `catchment_results` table (`run_id` FK, `catchment_id`, `return_period_yr`, `peak_cumecs`, plus the per-event scalars `CatchmentEventResult` carries — tc_minutes, tc_floored, rainfall depth/intensity, runoff depth, and the approximation flag on Rational hydrographs). Bump the schema version and add a migration through the existing `MIGRATIONS` framework. Persist it inside `persist_run`'s **existing single transaction** so cancellation stays atomic. Add `read_run_result(run_id)` rebuilding a full `RunResult` from disk, and switch the results tabs from their in-memory cache to reading runs through it.
**Scope fence:** Do not change any calculation. Do not add control storage (6.1). Do not alter the `hydrographs` table's shape.
**Output:** The schema change and migration, `read_run_result`, updated `persist_run`, results tabs reading from disk, tests.
**Acceptance:** `pytest tests/` passes; a test runs an analysis, closes the model, **reopens it in a fresh `ModelGeoPackage` and rebuilds a `RunResult` whose peaks and hydrographs equal the original**; a test migrates a real v4 database and finds the new table; a cancelled run still writes nothing (the existing transactional tests must still pass); two runs completed in different sessions compare correctly.
**Depends on:** 5.2, 5.4

## Phase 6 — Controls, reporting, ship

### Task 6.1 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10
**Context:** v1 ships a live connectivity model with summation and preliminary storage, but **no routing**. The storage figure uses the TR-55 §6 ratio method specifically because the Modified Rational storage method requires a duration sweep that was deferred to v2 — evaluating it at a single non-critical duration would undersize storage, which is wrong in the unsafe direction and looks authoritative.
**Inputs:** `hydrographs.py` (1.4), `storage.py` stub (1.1), `sw_controls`/`connections` schema (2.1), run results (5.2).
**Work:** Implement control connectivity in the GUI: place a control (point) with a **type enum** (pond, tank, swale, permeable pavement, soakaway, bioretention — stored but not driving geometry in v1), link catchments to it via the `connections` table, and attach a **user-supplied depth–area table** (typed or CSV-imported) stored as JSON. On run, superpose all inflow hydrographs at each control with time alignment and report total inflow volume and peak. Implement `storage.py` with the **TR-55 §6 `Vs/Vr` vs `qo/qi` ratio method** and label every storage output "preliminary sizing — TR-55 §6". Label the Controls tab plainly: **"inflow only — no attenuation modelled"**.
**Scope fence:** Do not implement level-pool/Puls routing, orifice or weir outlet hydraulics, Modified Rational storage, a critical-duration sweep, or type-specific geometry forms — all v2.
**Output:** Control placement and linking UI, complete `qdrainage/hydrology/storage.py`, the populated Controls tab, `tests/test_storage.py`.
**Acceptance:** `pytest tests/test_storage.py` passes against a TR-55 Chapter 6 worked example cited in a comment, to within 5%; linking three catchments to one pond produces a summed inflow hydrograph whose peak is ≤ the sum of the individual peaks and whose volume equals their sum within 1%; the Controls tab displays the no-attenuation label and the "preliminary sizing" qualifier.
**Depends on:** 1.4, 2.1, 5.2, 5.4

### Task 6.2 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10
**Context:** The user chose a QGIS Print Layout PDF report over a self-contained HTML report. It is the closest thing to what commercial packages produce and the most work; CSV export (5.5) remains the baseline that always works.
**Inputs:** Run results (5.2), the results tabs (5.4), the plotting factory (5.3).
**Work:** Ship a `QgsPrintLayout` template under `resources/layouts/` composing a `QgsLayoutItemMap` of the catchments styled by peak flow, a `QgsLayoutItemAttributeTable` bound to the catchment-parameters and peak-flow tables, a `QgsLayoutItemPicture` carrying a rendered hydrograph PNG, and a text block listing the scenario's assumptions. Implement report generation: render the hydrograph to a temporary PNG, load the template, populate it, and export via `QgsLayoutExporter.exportToPdf`. If matplotlib is unavailable, omit the plot frame and note that in the report rather than failing. See Open questions on whether to add a `QgsLayoutAtlas` per-catchment sheet — implement the summary sheet with an Atlas toggle unless told otherwise.
**Scope fence:** Do not implement HTML or DOCX report output. Do not make the layout template user-editable through the plugin UI — the user can edit the `.qpt` in QGIS directly.
**Output:** `qdrainage/resources/layouts/report.qpt`, `qdrainage/io/report.py`, a report button.
**Acceptance:** Generating a report on the example dataset writes a PDF containing the map, a populated attribute table and the assumptions block; the PDF's table values match the Summary tab; with matplotlib unavailable the PDF still generates, minus the plot, with a note in place of it.
**Depends on:** 5.2, 5.3, 5.4

### Task 6.3 [model: claude-sonnet-5 | effort: high] ✅ done 2026-08-10
**Context:** The Phase 1 unit tests cover the hydrology; nothing yet covers the QGIS plumbing — layer creation, Processing registration, GeoPackage round-trips through OGR. Those break in different ways and need their own harness.
**Inputs:** The full plugin; `.github/workflows/test.yml` (0.2).
**Work:** Add `pytest-qgis` integration tests covering: the provider registers and lists all algorithms; each Processing algorithm runs headlessly on the example dataset and produces the expected output layer; the model GeoPackage round-trips a full model through QGIS layer APIs; the geographic-CRS block fires. Add a CI job running these on the official `qgis/qgis:release-3_40` Docker image. Build the shipped **example dataset** (a small synthetic DEM, two catchments, one IDF CSV, one control) under `qdrainage/resources/example/` and use it as both the regression fixture and the tutorial data.
**Scope fence:** Do not add GUI/widget interaction tests — the dock is exercised manually. Do not test against QGIS 4.x until it is released.
**Output:** `tests/integration/`, `qdrainage/resources/example/`, a new CI job.
**Acceptance:** `pytest tests/integration/` passes inside the QGIS Docker image; the CI job is green on a push; deleting an algorithm from the provider makes the registration test fail.
**Depends on:** 5.2, 6.1

### Task 6.4 [model: claude-haiku-4-5 | effort: low] ✅ done 2026-08-10
**Context:** Release mechanics are mechanical and well-specified: build a ZIP with the right layout, attach it to a GitHub release on tag. Manual zip-and-upload is exactly the friction that stops people shipping patches.
**Inputs:** The complete plugin; `metadata.txt` (0.1).
**Work:** Create `.github/workflows/release.yml` triggering on tags matching `v*`, building a plugin ZIP whose single top-level directory is `qdrainage/` (excluding `tests/`, `.github/`, `plans/`, `docs/`, and `__pycache__`), verifying `metadata.txt` `version` matches the tag, and attaching the ZIP to a GitHub release. Write `docs/releasing.md` covering the tag-and-push flow and the **manual** first-time plugins.qgis.org upload steps (create an account, upload the ZIP, note that first upload requires moderator approval and that the plugin name must be unique).
**Scope fence:** Do not attempt to upload to plugins.qgis.org from CI — no account exists yet (see Assumptions). Do not flip `experimental` to `False`.
**Output:** `.github/workflows/release.yml`, `docs/releasing.md`.
**Acceptance:** The workflow file parses as valid YAML and its build step, run locally, produces a ZIP whose root contains exactly one directory `qdrainage/` with `metadata.txt` inside it; a tag/version mismatch fails the version-check step.
**Depends on:** 6.3

### Task 6.5 [model: claude-haiku-4-5 | effort: low] [P] ✅ done 2026-08-10
**Context:** GPLv3's §15–16 warranty disclaimer is a legal statement, not a professional one. A tool that outputs design flows needs an explicit professional-use statement wherever results leave the plugin.
**Inputs:** The About dialog, README, export paths (5.5), report generation (6.2).
**Work:** Write the professional-use statement — "QDrainage is a calculation aid, not a design authority. All results must be reviewed and verified by a qualified engineer against the applicable local drainage standard." — and place it verbatim in the README, the plugin's About dialog, the footer of every generated PDF report, and the header comments of every CSV export. Write `docs/index.md` as the GitHub Pages landing page linking the validation document, the lookup-tables page, and a getting-started walkthrough using the shipped example dataset.
**Scope fence:** Do not write the getting-started walkthrough's step-by-step content — stub it with headings; the walkthrough is written once the UI is stable. Do not modify any calculation code.
**Output:** The statement in four locations, `docs/index.md`, GitHub Pages configuration.
**Acceptance:** `grep -rl "calculation aid, not a design authority" README.md qdrainage/ docs/` returns at least three files; a generated PDF contains the sentence in its footer; a generated CSV contains it in a header comment.
**Depends on:** 5.5, 6.2

### Task 6.6 [model: claude-opus-5 | effort: high] ✅ done 2026-08-10
**Context:** Final correctness pass before the first public release. Routed to Opus because it is a cross-cutting review requiring judgment about whether the implementation actually honours the settled design — not a mechanical checklist, and the one place where a silent unit or CRS error would ship to users sizing real infrastructure.
**Inputs:** The complete repository at the end of Phase 6.
**Work:** Review the whole plugin against the settled design and report findings ranked by severity. Specifically verify: **the SCS 24-hour distribution ordinates in `qdrainage/resources/scs_24hr_distributions.csv` have been replaced with a verified transcription of TR-55 Appendix B / NEH-630 Ch. 4 (see the carried defect on task 1.3) — this is a release blocker, not a nice-to-have**; no QGIS import has crept into `hydrology/` or `terrain/`; every imperial-native formula converts at the function boundary rather than using a transcribed metric constant; the geographic-CRS block fires on every entry point that computes area, slope or length; the DEM vertical-unit setting is honoured everywhere slope is derived; `params_stale` is set on every path that invalidates derived parameters; the `Ia` ratio, AMC state and PRF actually flow from the scenario into the computation rather than being read from a default; `float32`/`uint8` dtypes survive the round trip through GDAL; no `.qrc` or `pyrcc` usage exists; every user-facing string is `tr()`-wrapped; and the validation document regenerates clean. Fix what is unambiguously broken; report anything requiring a design decision rather than deciding it.
**Scope fence:** Do not add new features. Do not begin any v2 work (level-pool routing, breaching, duration sweep, type-specific control geometry). Do not flip `experimental=False`.
**Output:** A findings report in `docs/pre-release-review.md`, plus commits fixing the unambiguous defects.
**Acceptance:** Every item in the verification list above is explicitly addressed in the report with a pass/fail and a file reference; the full test suite and both CI jobs are green; `python scripts/build_validation_doc.py` produces no diff.
**Depends on:** 6.1, 6.2, 6.3, 6.4, 6.5

---

## Token-optimization notes

- **The expensive design work is already done.** The requirements interview settled the architecture, so the usual "one expensive planner up front" cost is already sunk. That is why only three tasks route to Opus (1.1 API design, 3.1 terrain algorithms, 6.6 final review) instead of the five or six a greenfield plugin would normally need — every other task consumes settled decisions rather than making them.
- **Phase 1 runs entirely without QGIS**, so it iterates in a bare Python process with fast test cycles and no 200 MB QGIS import in context. This is the single biggest saving in the plan: the highest-iteration work happens in the cheapest environment.
- **Every task restates the decisions it depends on**, which costs tokens in the plan file but saves far more at execution time — an executor never has to read this whole document or re-derive context, so per-task context stays small.
- **Batch the Haiku work.** Tasks 0.1+0.2 run in one session; 5.3+5.5 run in one session; 6.4+6.5 run in one session. Each Haiku session re-pays context loading, so three sessions beat six.
- **Sonnet 5 is the workhorse — and cheap right now.** Its introductory pricing ($2/$10 per MTok vs the standard $3/$15) runs **through 2026-08-31**, so front-loading the 15 Sonnet tasks before that date is a real ~33% saving on the bulk of the plan.
- **Do not spawn subagents for the Phase 1 tasks.** They are single-module, single-file-set jobs where a subagent's cold-start context re-read costs more than it saves. Reserve read-only `Explore` subagents (`model: "haiku"`) for task 6.6's cross-cutting sweep, where the point is fanning out over many files and returning only conclusions.
- **Fable 5 is used for nothing**, deliberately. Its $10/$50 pricing is for long-horizon problems Opus attempted and failed, or plans spanning many interacting systems. Nothing here qualifies: the hardest task (3.1) is a well-specified published algorithm with an exact-output test, which is squarely Opus territory.
- **The one genuine routing judgment call is task 3.1** (Opus, not Sonnet). Sonnet 5 could almost certainly write priority-flood and D8 correctly. It goes to Opus because the failure mode is *silent* — wrong tie-breaking or a dtype slip produces plausible-looking arrows that pass a naive test, and this module is the input to every catchment parameter downstream. Paying 1.7× on one task to avoid that is worth it; if budget is tight, this is the first task to downgrade.

## Execution order

1. **Session 1** — Tasks 0.1 + 0.2 together (Haiku, low effort)
2. **Session 2** — Task 1.1 (Opus, high) — the API everything is built against
3. **Session 3** — Task 1.2 (Sonnet, high)
4. **Session 4** — Task 1.3 (Sonnet, high) — parallel with session 3 if running concurrently
5. **Session 5** — Task 1.4 (Sonnet, high)
6. **Session 6** — Task 1.5 (Sonnet, high) — parallel with session 5
7. **Session 7** — Task 1.6 (Sonnet, high)
8. **Session 8** — Task 2.1 (Sonnet, high)
9. **Session 9** — Task 2.2 (Sonnet, high) — first runnable QGIS slice
10. **Session 10** — Task 3.1 (Opus, xhigh) — terrain core
11. **Session 11** — Task 3.2 (Sonnet, high)
12. **Session 12** — Task 3.3 (Sonnet, high)
13. **Session 13** — Task 4.1 (Sonnet, high)
14. **Session 14** — Task 4.2 (Sonnet, high)
15. **Session 15** — Task 4.3 (Sonnet, high)
16. **Session 16** — Tasks 4.4 + 4.5 (Sonnet, high/medium) — both parallel-safe
17. **Session 17** — Task 5.1 (Sonnet, medium)
18. **Session 18** — Tasks 5.3 + 5.5 together (Haiku, low)
19. **Session 19** — Task 5.2 (Sonnet, high)
20. **Session 20** — Task 5.4 (Sonnet, high)
21. **Session 21** — Task 6.1 (Sonnet, high)
22. **Session 22** — Task 6.2 (Sonnet, high)
23. **Session 23** — Task 6.3 (Sonnet, high), then 6.4 + 6.5 (Haiku, low)
24. **Session 24** — Task 6.6 (Opus, high) — pre-release review

**Model distribution: 22 tasks — 6 Haiku 4.5, 13 Sonnet 5, 3 Opus 5, 0 Fable 5.**
