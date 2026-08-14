# HANDOFF — QGIS SuDS Plugin (M0 complete, M1 next)

> **Who should read this:** the engineer picking up the SuDS QGIS plugin project after the M0 scaffold was built. This document explains what exists, why, and the first concrete work item to start M1.

---

## 1. What is this project?

A QGIS plugin for **Sustainable Urban Drainage System (SuDS) design and modeling** that competes with InfoDrainage in the source-control SuDS segment. Locked design lives in [`plans/PLAN-qgis-suds-plugin.md`](./plans/PLAN-qgis-suds-plugin.md) — 25 strategic forks resolved. Read that plan first; this hand-off assumes you have.

**Scope at a glance (v1.0):**

- Engine: EPA SWMM via `pyswmm` (bundled binary, event-based design-storm simulations)
- DEM: `pysheds` + GDAL (single GeoTIFF, projected CRS required, ≤50M cells)
- Catchment delineation: manual polygons + auto-delineate from pour point
- Catchment parameters: built-in lookup tables (TR-55 CN, CIRIA C, FHWA C, EPA Manning's N) + optional land-use overlay
- Rainfall: user-entered design storms (SCS Type II, Chicago hyetograph) + DSS/HMS file import
- Return periods: USACE/FEMA (1, 2, 5, 10, 25, 50, 100, 200, 500 yr)
- Peak flow methods: Rational + SCS (engineer selects per catchment)
- Hydrograph synthesis per catchment
- Multi-process parallel SWMM execution (1–100 catchments, swmm-toolkit subprocesses)
- SuDS components: SWMM LID module (6 standard types)
- Compliance check + **design-suggestion engine** (option C — originally v2.0, expanded into v1.0; this is the most expensive piece, ~3–6 months)
- Outputs: styled PDF report, GeoPackage layer exports, CSV time series
- Project format: QGIS-native (`.qgz`) + sidecar SQLite/GeoPackage for time series
- License: GPL v2+
- Platforms: Windows + macOS + Linux
- QGIS: 3.34+ LTR
- Dependency manager: `uv`
- Repo: https://github.com/7pka111223-jpg/Inflow.ai, branch: `OpenCode-QGIS-Pulgin`

**Out of scope (v2.0+):** pipe networks, 2D overland flow, continuous simulation, regional rainfall library integrations, DXF/IFC/BIM export, watershed-scale projects.

---

## 2. What was built in M0

Per the plan, M0 = "Foundation" with these exit criteria, all met:

- [x] Repo scaffold (`pyproject.toml`, `uv.lock` produced by `uv sync`, README, LICENSE, CONTRIBUTING, .gitignore)
- [x] QGIS plugin skeleton loads (empty `SuDSPlugin` class, `metadata.txt`, Plugin Manager entry point)
- [x] Bundled SWMM binary detection on each platform (Windows/macOS/Linux)
- [x] Logging + error handling primitives
- [x] Issue templates + PR template + conventional commits config
- [x] GitHub Actions CI matrix (Ubuntu / Windows / macOS × Python 3.11 / 3.12)
- [x] Reference-problem nightly workflow scaffold (no fixtures yet)

### Directory layout that exists

```
qgis-suds-plugin/
├── pyproject.toml                 # uv + hatch + pytest + ruff + mypy config
├── LICENSE                        # GPL v2+
├── README.md
├── CONTRIBUTING.md                # Architecture rules + dev workflow + governance
├── CHANGELOG.md
├── .gitignore
├── .pre-commit-config.yaml        # ruff, mypy, prettier, secret detection
├── plans/
│   └── PLAN-qgis-suds-plugin.md   # The full 25-fork locked design
├── .github/
│   ├── workflows/
│   │   ├── ci.yml                 # lint + test matrix + reference-problem nightly
│   │   └── release.yml            # platform-tagged GitHub Release builds
│   ├── ISSUE_TEMPLATE/
│   │   ├── bug_report.md
│   │   └── feature_request.md
│   └── pull_request_template.md
├── src/
│   └── suds_plugin/
│       ├── __init__.py            # Exports PLUGIN_NAME, classFactory(iface)
│       ├── plugin.py              # SuDSPlugin — menu + toolbar + binary verify (M0 UI)
│       ├── metadata.txt           # QGIS Plugin Manager discovery
│       ├── core/                  # Engine code, ZERO QGIS imports
│       │   ├── __init__.py
│       │   └── utils/
│       │       ├── __init__.py    # Re-exports the public API
│       │       ├── errors.py      # SuDSError hierarchy (12 exception classes)
│       │       ├── logging.py     # ring buffer + rotating file + ring buffer handler
│       │       └── swmm_binary.py # Platform detection + bundled binary lookup + loadability
│       ├── ui/                    # QGIS-coupled UI (empty; M1+ lands here)
│       ├── processing/            # QGIS Processing provider (empty; M2+)
│       ├── reports/                # PDF / CSV / GeoPackage writers (empty; M6)
│       ├── utils/                 # Top-level plugin utilities (empty)
│       └── data/
│           ├── lookup_tables/     # TR-55, CIRIA, FHWA, EPA tables (empty; M3)
│           ├── swmm_bin/          # Bundled SWMM binaries per platform
│           │   ├── windows/       # .gitkeep (real .dll goes here at release)
│           │   ├── macos/         # .gitkeep (real .dylib goes here at release)
│           │   └── linux/         # .gitkeep (real .so goes here at release)
│           └── qml_styles/        # Result layer styles (empty; M2)
├── tests/
│   ├── conftest.py                # sys.path bootstrap + fixtures
│   ├── unit/
│   │   ├── test_errors.py         # 6 tests covering exception hierarchy
│   │   ├── test_logging.py        # 9 tests covering ring buffer + log dir
│   │   ├── test_swmm_binary.py    # 11 tests covering platform + path lookup
│   │   └── test_package_smoke.py  # 8 tests covering API + AST scan (core=0 QGIS)
│   ├── integration/              # Empty — needs QGIS headless (M1 adds first)
│   ├── reference_problems/        # Empty — populated in M2+M5
│   └── fixtures/                  # Sample DEM, sample polygons (added in M1)
└── docs/
    ├── user_guide/README.md       # Placeholder — content lands M6
    ├── developer_guide/README.md  # Placeholder — content lands M1
    └── reference_problems/README.md  # Placeholder — content lands M2
```

---

## 3. Architectural rules locked in by M0

There are three non-negotiable rules baked into the scaffold. Violations break CI. Don't undo them.

### Rule 1: `core/` has zero QGIS/PyQt imports

- Enforced by `tests/unit/test_package_smoke.py::test_no_core_module_imports_qgis_at_top_level`
- AST-scans every `.py` under `core/`
- The only exception is `if TYPE_CHECKING:` blocks (erased at runtime)
- Rationale: lets us unit-test the engine without a QGIS install. The engine is the binary correctness layer; we will never compromise this.

### Rule 2: One logger, one place

- All engine modules call `get_logger(__name__)` from `suds_plugin.core.utils.logging`
- Loggers auto-strip the `suds_plugin.` prefix for short names (`core.dem` not `suds_plugin.core.dem`)
- Two handlers attached to the root plugin logger:
  1. In-memory ring buffer (500 entries) — drives `recent_log_entries()` for the QGIS dock widget
  2. Rotating file (2 MB × 5 files) under `~/.cache/suds_plugin/logs/` (or QGIS profile)
- A stderr handler attaches under `SUDS_DEBUG=1`

### Rule 3: Exception hierarchy catches at one place

- All plugin-raised exceptions derive from `SuDSError`
- The UI catches `SuDSError` once; specific subclasses describe the failure mode (binary missing, DEM CRS wrong, SWMM run failed, DSS parse failed, etc.)
- Engine modules can be tested without depending on QGIS message boxes — they just raise

---

## 4. How to run tests

The plugin ships with a working CI configuration. Local dev workflow:

```bash
# 1. Install Python 3.11 or 3.12 and uv (https://github.com/astral-sh/uv)
uv python install 3.12

# 2. Install dependencies
cd qgis-suds-plugin
uv sync --all-extras

# 3. Run all unit tests (CI runs these on every commit)
uv run pytest tests/unit -v

# 4. Run a specific test
uv run pytest tests/unit/test_swmm_binary.py::test_platform_current_matches_actual_system -v

# 5. With coverage
uv run pytest tests/unit --cov=suds_plugin --cov-report=term-missing

# 6. Lint + type check
uv run ruff check .
uv run ruff format .
uv run mypy src/suds_plugin

# 7. Integration tests need QGIS — skip from unit tests
uv run pytest tests/integration -v -m integration
```

### What tests exist and what they cover

| Test file | Tests | Purpose |
|---|---|---|
| `test_errors.py` | 6 | Exception hierarchy: subclassing, base-class catch, message passthrough |
| `test_logging.py` | 9 | Constants, logger name stripping, ring buffer behavior, idempotency, no-QGIS-import check |
| `test_swmm_binary.py` | 11 | Platform enum, path naming, find/resolve (strict/non-strict), binary loadability with a compiled stub |
| `test_package_smoke.py` | 8 | Package public API, metadata.txt presence + version sync, directory layout, AST scan of `core/` for QGIS imports |

The "core-no-QGIS" AST scan test is the most important guard. It fails CI loudly if anything drifts.

---

## 5. Verifying the plugin loads in QGIS

To manually verify the M0 scaffold:

```bash
# macOS/Linux
ln -s "$(pwd)/src/suds_plugin" \
  "$HOME/.local/share/QGIS/QGIS3/profiles/default/python/plugins/suds_plugin"

# Windows (PowerShell, run as admin)
New-Item -ItemType SymbolicLink -Path `
  "$env:APPDATA\QGIS\QGIS3\profiles\default\python\plugins\suds_plugin" `
  -Target "$(Resolve-Path src\suds_plugin)"
```

Then in QGIS:

1. Restart QGIS
2. **Plugins → Manage and Install Plugins → Installed**
3. Find "SuDS Design" — checkbox to enable
4. Click the toolbar icon (Plugins menu → SuDS Design)
5. About dialog should pop up showing:
   - Version: 0.1.0a0
   - Bundled SWMM: **NOT FOUND** (expected — no real binaries are bundled yet; see §7)
   - Platform: matches your OS

The About dialog "NOT FOUND" is the expected M0 state. M1+ will bundle real SWMM binaries and show the actual version.

---

## 6. The M0 → M1 transition: which file do I open first?

Open `src/suds_plugin/core/dem.py` and start writing it.

The plan's M1 milestone (Months 3–5) maps to:

- `core/dem.py` — DEM loading + CRS validation + reprojection + slope/aspect/longest-flow-path via pysheds
- `core/catchment.py` — polygon-in-DEM zonal stats; calls into `dem.py`
- `core/hydrograph.py` — Rational triangular + SCS dimensionless unit hydrograph
- `core/swmm_serializer.py` — write a one-subcatchment SWMM `.inp`
- `core/swmm_reader.py` — parse a single-run `.out`
- `ui/map_tools.py` — first custom map tool: `sdDrawCatchmentTool`
- `ui/dock_widgets.py` — Catchment Properties dock widget

### Recommended order for M1

1. **`core/dem.py`** — start here. Take a GeoTIFF (use `tests/fixtures/sample_dem.tif` — generate a small synthetic one to start). Implement `load_dem(path) -> DemGrid` that:
   - Calls GDAL to read the array + transform + CRS
   - Validates CRS is projected (raise `DemCrsError` if EPSG:4326)
   - Validates size ≤ 50M cells (raise `DemSizeError` if larger)
   - Hands back a `DemGrid` dataclass with `.array`, `.transform`, `.crs`, `.shape`
   - Has comprehensive unit tests (mock GDAL or use `rasterio.open` on a synthetic GeoTIFF)
2. **`core/catchment.py`** — write `compute_polygon_stats(dem: DemGrid, polygon: shapely.Polygon) -> CatchmentStats` returning area, average slope, longest flow path. Pure numpy/shapely.
3. **`core/hydrograph.py`** — Rational triangular hydrograph given (Q_peak, T_base) and SCS dimensionless UH given (Q_peak, Tc, area, unit_hydrograph_table).
4. **`core/swmm_serializer.py`** — minimal one-subcatchment `.inp` writer. Single outfall, single subcatchment. Return the file path.
5. **`core/swmm_reader.py`** — parse the resulting `.out` for one node's hydrograph.
6. **`ui/map_tools.py`** — `sdDrawCatchmentTool` lets engineer digitize a polygon on a loaded raster DEM.
7. **`ui/dock_widgets.py`** — Catchment Properties dock widget (read-only display of area + slope for now; editable form comes M3).

### Acceptance criteria for M1

A single integration test:

```python
# tests/integration/test_single_catchment_end_to_end.py
def test_draw_catchment_run_swmm_see_hydrograph():
    # 1. Load a synthetic DEM fixture
    # 2. Compute stats for a hand-defined 1 km2 polygon
    # 3. Serialize to a single-subcatchment .inp with a 24-hr design storm
    # 4. Run SWMM via swmm-toolkit subprocess
    # 5. Parse the .out for the outfall hydrograph
    # 6. Assert peak flow > 0
    # 7. Cross-check peak flow against hand application of Rational Method
    #    (tolerance 5%)
```

The cross-check is the test that buys us credibility. Make it pass before moving on.

---

## 7. Open items from the plan (sec 13 of PLAN-qgis-suds-plugin.md)

These detail-level decisions are deferred. They resurface at specific milestones; resolve them when you start the relevant milestone:

| # | Item | Resolves at | Why deferred |
|---|---|---|---|
| 1 | Which compliance standards ship in v1.0 (UK EA / US MS4 generic / specific state) | M5 start | Need pilot firm input |
| 2 | Exact CIRIA / FHWA / EPA CSV contents in `data/lookup_tables/` | M3 | Curate as part of writing `core/lookup_tables.py` |
| 3 | Which 5–10 reference projects become fixtures | M2 | Pick while writing SWMM cross-check harness |
| 4 | HEC-HMS `.hms` parser scope (full parsing vs precip only) | M4 | Decide when writing `core/rainfall.py` DSS/HMS branch |
| 5 | PDF report visual style | M6 | Design pass during report integration |
| 6 | Poetry vs uv — **resolved (uv)** | — | Locked in M0 |
| 7 | Plugin metadata for QGIS Plugin Repository | M6 release | Marketing pass before submission |
| 8 | QGIS 4 migration plan | Post-M6 | Cometized after v1.0 ships |
| 9 | Governance model — **resolved (single maintainer → co-maintainers after v1.0)** | M0 | Locked in CONTRIBUTING.md |

---

## 8. Real SWMM binary bundling — what to do at first release

The scaffold ships with **empty** `data/swmm_bin/<platform>/` directories holding only `.gitkeep` files. To get an actual working v0.1.0 release, run this build step before zipping the plugin:

```bash
# 1. Build swmm-toolkit wheels for each platform
# (run on the matching OS — wheels are notarized-build-friendly)
uv pip install swmm-toolkit==0.13.0 --target dist/swmm-binaries-windows

# 2. Locate the actual .dll/.dylib/.so inside each installed wheel
# and copy/symlink it into src/suds_plugin/data/swmm_bin/<platform>/
# with the expected name from _PLATFORM_BINARY_NAMES:
#   windows/swmm5.dll
#   macos/libswmm5.dylib
#   linux/libswmm5.so

# 3. Pack the plugin zip:
#   cd src && zip -r ../dist/suds_plugin-0.1.0-windows.zip suds_plugin/
```

CI (`release.yml`) does steps 1–3 per platform automatically via runners. For local one-platform testing, copy the binary out of the installed wheel by hand. The `swmm_binary.py` module's `find_bundled_binary()` will pick it up once it's in the right directory.

A plugin zip without real binaries is fine for M1+ development — the loader returns "NOT FOUND" gracefully when `strict=False`. The plugin still initializes; only simulation runs fail with an actionable `SwmmBinaryError`.

---

## 9. Known gotchas

- **Pre-existing directories in the workspace.** When you clone `Inflow.ai` you will see `QGIS Plugin/`, `watershed_delineator/`, and `tripleonebars/` in the OpenCode root. These are **untracked** and **not part of this project**. Don't merge them into `qgis-suds-plugin/` without explicit user direction. They may represent prior exploratory work that the user may or may not want to incorporate later.
- **Security:** The user pasted a GitHub PAT in chat during the original M0 build. It was used via `git credential-store` with a temp file under `C:\Users\DELL\AppData\Local\Temp\opencode\git-cred` and **not** committed. The user should still rotate that token at https://github.com/settings/tokens as a routine hygiene step.
- **Branch naming:** the user's requested branch is `OpenCode-QGIS-Pulgin` (note the typo: "Pulgin" not "Plugin"). Keep that exact spelling; CI workflows and project URLs reference it.
- **`metadata.txt` `version` must match `PLUGIN_VERSION`.** The smoke test pins this. Bump both together.
- **mypy is strict** in this project (`strict = true`). Don't try to relax it selectively; write real type hints. If a third-party package has no stubs, add it to the `[[tool.mypy.overrides]]` block in `pyproject.toml` with `ignore_missing_imports = true` — but only if you can't ship a stub package.
- **`.gitignore` excludes the real SWMM binaries** in `data/swmm_bin/`. This is intentional — we don't want 50 MB+ platform trackers desync'd in git. CI downloads them into the zip per-platform at build time. Locally, treat the binary dir as ephemeral.

---

## 10. The gate for shipping v1.0 (from plan §9.4)

Don't forget — when you eventually tag a release, this checklist is locked:

- [ ] All unit + integration tests pass on all 6 OS/Python combinations
- [ ] All reference problems pass within tolerance
- [ ] SWMM cross-check passes for ≥ 20 fixtures
- [ ] `ruff` clean, `mypy` clean, `pytest --cov` ≥ 80%
- [ ] Documentation built and published
- [ ] CHANGELOG entry written
- [ ] Two-person review on every PR merged since last release

(M0 scaffold has not yet met these — there are no reference problems, no integration tests, and no PR review process active. That's fine for M0; the gate activates as we hit later milestones.)

---

## 11. Where the plan lives

[`plans/PLAN-qgis-suds-plugin.md`](./plans/PLAN-qgis-suds-plugin.md)

Read sections 10 (Implementation Milestones) and 11 (Release Plan). The exact M1 acceptance criteria are there. Don't re-derive scope from this hand-off — the plan is the source of truth.

---

## 12. Final advice

1. **Start with `core/dem.py` and its tests.** Productive first day = one passing test that loads a synthetic GeoTIFF and asserts `DemGrid.shape`.
2. **Don't write any UI code in M1 until the engine works end-to-end.** The first UI should consume a working engine, not the other way around.
3. **Use `pytest -k <pattern>` heavily** — the test suite will grow into hundreds of tests per milestone; narrow, fast iterations matter.
4. **Add a `tests/fixtures/sample_dem.tif` early.** It's reused across many tests; generating a 100×100 synthetic DEM in `conftest.py` once per session avoids the disk penalty.
5. **When in doubt, check `plans/PLAN-qgis-suds-plugin.md`** — every architectural decision is locked there with a recommendation. If something looks wrong, the plan said why we chose it.

Good luck.
