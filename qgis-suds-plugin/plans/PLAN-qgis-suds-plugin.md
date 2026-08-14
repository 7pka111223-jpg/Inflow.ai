# QGIS SuDS Design Plugin — Technical Plan (v1.0)

**Status:** Locked design (post-grilling). All 25 strategic forks resolved.
**Repo:** TBD — owner has offered GitHub access; awaiting repo name.
**License:** GPL v2+
**Target QGIS version:** 3.34+ LTR
**Target platforms:** Windows + macOS + Linux
**Estimated build window:** 18–24 months with a 2–3 person team (option C moved compliance + design suggestions into v1.0, expanding the original 12–18 month estimate).

---

## 1. Executive Summary

A QGIS plugin for **Sustainable Urban Drainage System (SuDS) design and modeling** that competes with InfoDrainage in the source-control SuDS segment. Engineers load a DEM, delineate catchments, assign rainfall and land-cover parameters, place SuDS components, and run event-based SWMM simulations directly from the QGIS canvas. The plugin produces defensible, regulator-ready PDF reports, GeoPackage layer exports, and CSV time series.

The architecture treats **EPA SWMM as the hydraulic engine** (via `pyswmm` / `swmm-toolkit`), **`pysheds` + GDAL** for DEM processing, and **standard QGIS vector layers with a documented attribute schema** as the project format. Engineers interact through a hybrid UX: native QGIS canvas editing + a docked property widget + a simulation dialog. Validation is a three-layer test pyramid with SWMM cross-check and published reference problems.

The plugin is **open source (GPL v2+)**, **bundles the SWMM binary per platform**, and is distributed through the official **QGIS Plugin Repository** with CI-built releases on GitHub.

---

## 2. Goals & Non-Goals

### In scope (v1.0)

- DEM loading, projected-CRS enforcement, depression filling, flow-direction visualization (Deluge-style arrow overlay)
- Catchment polygons drawn manually or auto-delineated from a pour point
- Catchment parameter generation: area, average slope, longest flow path, time of concentration (user-selectable method, Kerby default)
- Rainfall assignment: user-entered design storms (depth + duration + return period), SCS Type II 24-hr and Chicago hyetograph synthesis, IDF curve entry for Rational Method, **DSS time series import** (pydsstools) and **HEC-HMS `.hms` file parsing**
- USACE/FEMA return periods: 1, 2, 5, 10, 25, 50, 100, 200, 500 yr
- Peak flow estimation: Rational Method and SCS CN method (user-selectable per catchment)
- Hydrograph synthesis per catchment (Rational → triangular; SCS → dimensionless unit hydrograph)
- SWMM event-based simulation per design event, multi-process parallel execution
- SuDS components via the SWMM LID module: Bio-Retention Cell, Rain Garden, Green Roof, Permeable Pavement, Rain Barrel, Vegetative Swale
- Built-in lookup tables: USDA TR-55 CN, CIRIA C values, FHWA C values, EPA SWMM Manning's N defaults
- Optional land-use vector overlay for area-weighted parameter derivation
- Compliance check + design-suggestion engine (option C — originally v2.0, moved to v1.0)
- Built-in lookup tables indexed by land-use class; engineer override per field
- Outputs: styled PDF report, GeoPackage layer exports, CSV time series, hydrograph charts in QGIS
- Project persistence: QGIS-native (`.qgz`) + sidecar SQLite/GeoPackage for simulation time series
- Project-level unit setting: metric or imperial

### Out of scope (v1.0 — deferred to v2.0+)

- 1D pipe networks (manholes, conduits, junctions, diversions, pump stations)
- 2D overland flow
- Continuous simulation with multi-year historical rainfall
- DXF / IFC / BIM export
- Regional rainfall library integrations (UK FEH, US NOAA Atlas 14, AU ARR) — design interface ready, no providers in v1.0
- Tile-based processing for DEMs > 50M cells
- Watershed-scale projects (>100 catchments)
- Sub-catchment auto-splitting along linear features
- Cloud / distributed SWMM execution

---

## 3. Architecture Overview

```
┌─────────────────────────────────────────────────────────────────────┐
│                         QGIS 3.34+ Desktop                          │
│                                                                     │
│  ┌──────────────────────┐  ┌────────────────────────────────────┐  │
│  │  Canvas              │  │  Dock Widget: Catchment Properties  │  │
│  │  (digitizing, flow   │  │  - Area, slope, Tc                  │  │
│  │   arrow overlay,     │  │  - CN / C / Manning's N             │  │
│  │   SuDS placement)    │  │  - Land use class                   │  │
│  └──────────┬───────────┘  │  - Outlet, target SuDS              │  │
│             │              └────────────────────────────────────┘  │
│             │              ┌────────────────────────────────────┐  │
│             │              │  Dock Widget: SuDS Properties      │  │
│             │              │  - LID type, area, layers           │  │
│             │              │  - Underdrain, overflow, vegetation │  │
│             │              └────────────────────────────────────┘  │
│             │              ┌────────────────────────────────────┐  │
│             │              │  Dialog: Run Simulation            │  │
│             │              │  - Rainfall selection               │  │
│             │              │  - Return periods (multi-select)    │  │
│             │              │  - Compliance standard               │  │
│             │              │  - Output paths                     │  │
│             └──────────────┴────────────────────────────────────┘  │
│                              │                                       │
│  ┌───────────────────────────▼───────────────────────────────────┐ │
│  │              SuDS Plugin Core (this codebase)                  │ │
│  │                                                                 │ │
│  │  ┌────────────┐  ┌────────────┐  ┌────────────┐  ┌──────────┐ │ │
│  │  │ DEM        │  │ Catchment  │  │ Rainfall   │  │ SuDS     │ │ │
│  │  │ Processor  │  │ Engine     │  │ Engine     │  │ Library  │ │ │
│  │  │ (pysheds)  │  │ (param gen,│  │ (synth,    │  │ (SWMM    │ │ │
│  │  │            │  │  Tc, Rational│ │ DSS/HMS,   │ │ LID types│ │ │
│  │  │            │  │  /SCS peak)│  │ IDF lookup)│ │ + CIRIA  │ │ │
│  │  └────────────┘  └────────────┘  └────────────┘  └──────────┘ │ │
│  │  ┌────────────┐  ┌────────────┐  ┌────────────────────────────┐│ │
│  │  │ SWMM       │  │ Result     │  │ Compliance + Suggestion    ││ │
│  │  │ Serializer │  │ Reader     │  │ Engine (option C)          ││ │
│  │  │ (.inp)     │  │ (.out)     │  │                            ││ │
│  │  └────────────┘  └────────────┘  └────────────────────────────┘│ │
│  │  ┌────────────┐  ┌────────────┐  ┌────────────────────────────┐│ │
│  │  │ Lookup     │  │ Report     │  │ Job Runner                 ││ │
│  │  │ Tables     │  │ Generator  │  │ (ProcessPoolExecutor)      ││ │
│  │  │ (TR-55,    │  │ (ReportLab │  │                            ││ │
│  │  │ CIRIA)     │  │ + matplotlib)                            ││ │
│  │  └────────────┘  └────────────┘  └────────────────────────────┘│ │
│  └─────────────────────────┬───────────────────────────────────────┘ │
│                            │                                         │
│  ┌─────────────────────────▼───────────────────────────────────────┐ │
│  │     swmm-toolkit (C library, bundled binary per platform)      │ │
│  └─────────────────────────────────────────────────────────────────┘ │
│                                                                     │
│  ┌─────────────────────────────────────────────────────────────────┐│
│  │  Project Storage                                                ││
│  │  - <project>.qgz       (QGIS project + plugin layers)           ││
│  │  - <project>_results.gpkg  (simulation time series, SQLite)     ││
│  │  - <project>.inp       (derived, regenerated on every run)      ││
│  │  - <project>.out       (SWMM output, archived per run)          ││
│  └─────────────────────────────────────────────────────────────────┘│
└─────────────────────────────────────────────────────────────────────┘
```

**Data flow for a single simulation:**

1. Engineer digitizes or auto-delineates catchments; places SuDS components.
2. Dock widget hydrates catchment parameters from DEM (slope, longest flow path, area), land-use layer (impervious %, Manning's N), and lookup tables (CN, C).
3. Engineer assigns rainfall (design storm depth/duration + return period, DSS/HMS file, or IDF curve).
4. Run Simulation dialog → plugin serializes project state into a SWMM `.inp` file.
5. `swmm-toolkit` runs the simulation (one subprocess per design event × return period).
6. `.out` file parsed → results written to `<project>_results.gpkg` sidecar and rendered as new QGIS layers.
7. PDF report generated with methodology, inputs, results, hydrographs, compliance verdict, design suggestions.

---

## 4. Tech Stack & Pinned Dependencies

### Core dependencies (Python 3.11+)

| Package | Version | Purpose | Bundling |
|---|---|---|---|
| `pyswmm` | ≥1.2.0 | Python SWMM binding | pip + bundled binary |
| `swmm-toolkit` | ≥0.13.0 | SWMM 5.2.4 C engine | **Bundled binary per platform** |
| `pysheds` | ≥0.4.0 | DEM flow direction / delineation | pip (pure Python) |
| `GDAL` | 3.8.x (QGIS-bundled) | Raster IO, slope/aspect | Use QGIS-provided |
| `numpy` | ≥1.26 | Array math | pip |
| `scipy` | ≥1.11 | Numerical methods (curve fitting, optimization for design suggestions) | pip |
| `pandas` | ≥2.1 | Time series manipulation | pip |
| `geopandas` | ≥0.14 | Vector layer IO | pip |
| `shapely` | ≥2.0 | Geometry ops | pip |
| `rasterio` | ≥1.3 | Raster IO (alternative to GDAL Python bindings) | pip |
| `pyproj` | ≥3.6 | CRS transforms | pip |
| `pyqtgraph` | ≥0.13 | Fast time-series plotting in dock widgets | pip |
| `reportlab` | ≥4.0 | PDF report generation | pip |
| `matplotlib` | ≥3.8 | Static charts (hydrographs) in PDF | pip |
| `jinja2` | ≥3.1 | PDF report templating | pip |
| `pydsstools` | ≥1.0 | HEC-DSS binary read/write | pip |
| `Pillow` | ≥10.0 | Image handling in UI | pip |

### QGIS integration

- **PyQGIS** (from QGIS 3.34+): layer management, map canvas interaction, custom map tools, processing provider registration.
- **Qt**: PyQt5 (QGIS 3.x) — no PyQt6 migration in v1.0.

### Development & CI

- **Python**: 3.11 minimum, 3.12 preferred.
- **Test framework**: `pytest` + `pytest-qt` + `pytest-cov`.
- **Lint/format**: `ruff` (lint + format), `mypy --strict` (typing).
- **CI**: GitHub Actions with matrix: `{windows-latest, macos-latest, ubuntu-latest}` × `{python 3.11, 3.12}`.
- **Pre-commit**: `ruff`, `mypy`, conventional commit linter.

### Dependency pinning policy

- All runtime deps pinned to a minor version (e.g., `pyswmm~=1.2.0`).
- Dev deps pinned exactly.
- Lock file (`uv.lock` or `poetry.lock`) checked into the repo.
- Quarterly dependency audit; security patches applied within 7 days of CVE publication.

---

## 5. Data Model

### 5.1 QGIS layers (in the `.qgz` project file)

The plugin creates and manages six standard QGIS vector layers with documented attribute schemas. All attribute names are namespaced with a `sd_` prefix (SuDS Design) to avoid collisions.

#### Layer: `sd_subcatchments` (polygon)

| Field | Type | Description | Source |
|---|---|---|---|
| `sd_id` | UUID | Primary key | Auto |
| `sd_name` | string | Display name (engineer-editable) | Engineer |
| `sd_outlet_id` | UUID (FK) | Links to `sd_outlets.id` (or SuDS `sd_lid_usage.id`) | Engineer / digitizing |
| `sd_area_m2` | float | Auto-computed from polygon geometry | Plugin |
| `sd_avg_slope` | float | m/m, auto from DEM zonal stats | Plugin |
| `sd_longest_flow_path_m` | float | Auto from DEM + polygon | Plugin |
| `sd_tc_method` | enum | `kerby`, `kirpich`, `scs_lag`, `faa`, `user` | Engineer |
| `sd_tc_minutes` | float | Computed Tc | Plugin |
| `sd_land_use_class` | string | FK into lookup table | Engineer / land-use overlay |
| `sd_pct_impervious` | float 0–100 | From lookup or land-use overlay | Plugin |
| `sd_manning_n_impervious` | float | From lookup | Plugin |
| `sd_manning_n_pervious` | float | From lookup | Plugin |
| `sd_depression_storage_impervious_mm` | float | From lookup | Plugin |
| `sd_depression_storage_pervious_mm` | float | From lookup | Plugin |
| `sd_cn` | int | SCS curve number (from TR-55 table × HSG) | Plugin |
| `sd_c_value` | float | Rational Method C (from CIRIA or FHWA table) | Plugin |
| `sd_width_m` | float | SWMM overland-flow width | Engineer / plugin (default = sqrt(area)) |
| `sd_method` | enum | `rational` or `scs` — which peak-flow method is authoritative | Engineer |
| `sd_notes` | text | Free-form designer notes | Engineer |

#### Layer: `sd_outlets` (point)

| Field | Type | Description |
|---|---|---|
| `sd_id` | UUID | Primary key |
| `sd_name` | string | Display name |
| `sd_type` | enum | `outfall`, `junction` (junction reserved for v2.0) |
| `sd_connected_catchments` | string list | UUIDs of contributing subcatchments |
| `sd_invert_elevation_m` | float | Auto from DEM at point |
| `sd_ground_elevation_m` | float | Auto from DEM at point |

#### Layer: `sd_lid_usage` (polygon, 1:1 with `sd_subcatchments`)

| Field | Type | Description |
|---|---|---|
| `sd_id` | UUID | Primary key |
| `sd_subcatchment_id` | UUID (FK) | The subcatchment this LID is assigned to |
| `sd_lid_type` | enum | `bio_retention`, `rain_garden`, `green_roof`, `permeable_pavement`, `rain_barrel`, `vegetative_swale` |
| `sd_area_m2` | float | LID footprint area |
| `sd_number_of_units` | int | For repeated units (e.g., rain barrels) |
| `sd_surface_layer` | JSON | LID layer params (varies by type) |
| `sd_soil_layer` | JSON | |
| `sd_storage_layer` | JSON | |
| `sd_drain_layer` | JSON | |
| `sd_vegetation_volume_fraction` | float | |

The four LID layer fields are JSON blobs whose schema depends on `sd_lid_type`. Validated against a per-type schema on edit.

#### Layer: `sd_rain_gages` (point)

| Field | Type | Description |
|---|---|---|
| `sd_id` | UUID | Primary key |
| `sd_name` | string | Display name |
| `sd_source_type` | enum | `timeseries`, `synthetic_scs_type_ii`, `synthetic_chicago`, `idf_curve` |
| `sd_source_path` | string | Path to DSS/HMS/CSV if external |
| `sd_interval_minutes` | int | Recording interval |
| `sd_associated_catchments` | string list | UUIDs |

#### Layer: `sd_compliance_standards` (single-row table, stored as memory layer)

| Field | Type | Description |
|---|---|---|
| `sd_standard_id` | enum | `uk_ea`, `us_ms4_state_x`, etc. |
| `sd_post_dev_runoff_coef_max` | float | |
| `sd_post_dev_peak_flow_max_m3s` | float | |
| `sd_long_term_storage_volume_m3` | float | |
| `sd_quality_treatment_volume_m3` | float | |

#### Layer: `sd_simulation_runs` (memory layer; persisted as `<project>_results.gpkg`)

| Field | Type | Description |
|---|---|---|
| `sd_run_id` | UUID | |
| `sd_run_timestamp` | datetime | |
| `sd_return_period_yr` | int | |
| `sd_rainfall_source` | string | |
| `sd_status` | enum | `pending`, `running`, `complete`, `failed` |
| `sd_inp_path` | string | |
| `sd_out_path` | string | |

### 5.2 Sidecar SQLite / GeoPackage: `<project>_results.gpkg`

Spatial tables for result layers (peak flow per catchment, peak depth per LID, surcharge maps). Non-spatial table `sd_timeseries`:

| Field | Type |
|---|---|
| `sd_run_id` | UUID (FK) |
| `sd_variable` | string (e.g., `outlet.Q`, `lid.storage_depth`) |
| `sd_location_id` | UUID (FK to outlet/LID/catchment) |
| `sd_timestep_seconds` | float |
| `sd_value` | float |

Indexed on `(sd_run_id, sd_variable, sd_location_id)` for fast time-series extraction.

---

## 6. Module Structure

```
qgis-suds-plugin/
├── pyproject.toml                  # Poetry / uv project + deps
├── LICENSE                         # GPL v2+
├── README.md
├── CONTRIBUTING.md
├── .github/
│   ├── workflows/
│   │   ├── ci.yml                  # lint + test matrix
│   │   ├── release.yml             # tag-triggered release artifacts
│   │   └── docs.yml                # build + deploy docs
│   └── ISSUE_TEMPLATE/
├── plans/
│   └── PLAN-qgis-suds-plugin.md    # this document
├── src/
│   └── suds_plugin/
│       ├── __init__.py             # QGIS plugin entry point
│       ├── plugin.py               # main QGIS plugin class
│       ├── metadata.txt            # QGIS plugin metadata
│       ├── core/                   # engine code, QGIS-independent
│       │   ├── __init__.py
│       │   ├── dem.py              # pysheds wrapper, slope/aspect
│       │   ├── catchment.py        # polygon processing, Tc, peak flow
│       │   ├── rainfall.py         # design storm synth, DSS/HMS reader
│       │   ├── hydrograph.py       # Rational triangular, SCS dim. UH
│       │   ├── lookup_tables.py    # TR-55, CIRIA, FHWA, Manning's N
│       │   ├── swmm_serializer.py  # .inp generation
│       │   ├── swmm_runner.py      # subprocess + ProcessPoolExecutor
│       │   ├── swmm_reader.py      # .out parsing
│       │   ├── results.py          # results.gpkg writer
│       │   ├── compliance.py       # option C: standards + suggestions
│       │   └── units.py            # metric/imperial conversion
│       ├── ui/                     # QGIS-coupled UI code
│       │   ├── __init__.py
│       │   ├── dock_widgets.py
│       │   ├── map_tools.py        # pour point, snap-to-flow, SuDS place
│       │   ├── dialogs.py          # Run Simulation, Settings
│       │   ├── layer_styles.py     # QML files for result layers
│       │   └── icons.py
│       ├── data/                   # bundled static data
│       │   ├── lookup_tables/
│       │   │   ├── tr55_cn.csv
│       │   │   ├── ciria_c_values.csv
│       │   │   ├── fhwa_c_values.csv
│       │   │   ├── mannings_n.csv
│       │   │   └── swmm_defaults.csv
│       │   ├── swmm_bin/           # platform-specific bundled binaries
│       │   │   ├── windows/
│       │   │   ├── macos/
│       │   │   └── linux/
│       │   └── qml_styles/
│       ├── processing/             # QGIS Processing provider
│       │   ├── __init__.py
│       │   └── algorithms/
│       ├── reports/
│       │   ├── templates/
│       │   │   └── report.html.j2
│       │   └── generator.py
│       └── utils/
│           ├── logging.py
│           └── packaging.py        # binary bundling helpers
├── tests/
│   ├── unit/                       # pytest unit tests (no QGIS needed)
│   │   ├── test_dem.py
│   │   ├── test_catchment.py
│   │   ├── test_rainfall.py
│   │   ├── test_hydrograph.py
│   │   ├── test_lookup_tables.py
│   │   ├── test_swmm_serializer.py
│   │   ├── test_swmm_reader.py
│   │   ├── test_compliance.py
│   │   └── test_units.py
│   ├── integration/                # end-to-end plugin tests (QGIS headless)
│   │   ├── test_single_catchment.py
│   │   ├── test_multi_catchment.py
│   │   └── test_suds_components.py
│   ├── reference_problems/         # SWMM cross-check fixtures
│   │   ├── tr55_example_1/
│   │   ├── hec_hms_example_3/
│   │   └── ciria_suds_manual_ex3/
│   └── fixtures/
│       └── sample_dem.tif
└── docs/
    ├── user_guide/
    ├── developer_guide/
    └── reference_problems/
```

**Design principle:** `core/` has **zero QGIS imports** so it can be unit-tested without a QGIS instance and so the engine logic is portable. `ui/` is the only QGIS-coupled layer. `processing/` exposes core operations through QGIS's Processing framework.

---

## 7. SWMM Integration

### 7.1 Serialization (`core/swmm_serializer.py`)

The plugin serializes the project state to a SWMM `.inp` file. Mapping:

| QGIS layer / field | SWMM `.inp` section |
|---|---|
| `sd_subcatchments` | `[SUBCATCHMENTS]`, `[SUBAREAS]`, `[INFILTRATION]` |
| `sd_outlets` | `[OUTFALLS]` (v1.0; `[JUNCTIONS]` reserved for v2.0) |
| `sd_lid_usage` | `[LID_CONTROLS]`, `[LID_USAGE]` |
| `sd_rain_gages` | `[RAINGAGES]`, `[TIMESERIES]` |
| `sd_simulation_runs` (each row) | `[TIMESERIES]` (rainfall), `[CONTROLS]` |
| Compliance thresholds | (not in `.inp`; checked post-simulation) |

**Infiltration model:** Horton (default), Green-Ampt, or SCS CN — selectable per project. Default to **Horton** for v1.0 because it maps cleanly from the CN values the engineer already specified.

**Routing model:** kinematic wave (event-based) — sufficient for v1.0 since no pipe networks.

**Reporting:** SWMM writes a `.rpt` file; we parse the report + `.out` binary to extract hydrographs and summary tables.

### 7.2 Execution (`core/swmm_runner.py`)

```python
class SwmmJob:
    inp_path: Path
    out_path: Path
    rpt_path: Path
    return_period_yr: int

class SwmmRunner:
    def __init__(self, max_workers: int = None):  # None → cpu_count
        self.executor = ProcessPoolExecutor(max_workers)
    
    def run_batch(self, jobs: list[SwmmJob], progress_cb=None) -> list[RunResult]:
        # Submits all jobs to executor, collects results in order.
        # progress_cb(completed, total) called as futures complete.
```

- One SWMM subprocess per `(return period × simulation run)` job.
- `max_workers` defaults to `os.cpu_count() - 1`; configurable in plugin settings.
- Cancellation: SIGTERM the subprocess pool on user request; partial results preserved.
- Errors: `.rpt` + stderr captured and surfaced in the UI; partial run considered "failed" if any job fails.

### 7.3 Output reading (`core/swmm_reader.py`)

Uses the `swmm-toolkit` output API for binary `.out` extraction:

- Per-catchment hydrograph (total runoff, total inflow to outfall)
- Per-LID hydrograph (storage depth, surface runoff, underdrain flow)
- Summary report tables

Results are written to `<project>_results.gpkg` and indexed for fast retrieval.

---

## 8. UI / UX Design

### 8.1 Workspace layout

```
┌────────────────────────────────────────────────────────────────────┐
│  QGIS Menu Bar:  [SuDS Plugin ▼]                                   │
├─────────────┬──────────────────────────────────────┬───────────────┤
│ Layers      │                                      │ SuDS Dock    │
│ Panel       │                                      │ ┌───────────┐ │
│             │                                      │ │ Catchments│ │
│ - DEM       │                                      │ │  - Catch1 │ │
│ - Catchments│            Map Canvas                │ │    Area   │ │
│ - LID Usage │            (with Deluge-style        │ │    Slope  │ │
│ - Outfalls  │             flow arrows overlay)     │ │    CN     │ │
│ - Rain Gages│                                      │ │  ──────── │ │
│ - Results   │                                      │ │  Catch2  │ │
│   (turn on  │                                      │ │    ...   │ │
│    layers   │                                      │ └───────────┘ │
│    to view) │                                      │ ┌───────────┐ │
│             │                                      │ │ SuDS      │ │
│             │                                      │ │ Library   │ │
│             │                                      │ │ (palette  │ │
│             │                                      │ │  of 6     │ │
│             │                                      │ │  types)   │ │
│             │                                      │ └───────────┘ │
├─────────────┴──────────────────────────────────────┴───────────────┤
│  Status Bar:   [Run Simulation]  [Last run: 14m 22s, 8 events]      │
└────────────────────────────────────────────────────────────────────┘
```

### 8.2 Map tools (custom QGIS map tools)

- **`sdDrawCatchmentTool`**: polygon digitizing with snap-to-flow-accumulation; auto-computes area + longest flow path + slope as the polygon closes.
- **`sdDelineatePourPointTool`**: click a point on the canvas; runs pysheds delineation; previews the upstream polygon in semi-transparent highlight; engineer accepts, edits, or redraws.
- **`sdPlaceLidTool`**: pick a LID type from the dock, click the target catchment, set area.
- **`sdPlaceOutletTool`**: click to place an outfall node at a point.
- **`sdShowFlowArrowsTool`**: toggle a vector overlay of D8 flow-direction arrows (Deluge-style); density slider controls how many arrows render.

### 8.3 Dock widgets

- **Catchments panel**: tree view of all catchments + LID assignments; selecting a row scrolls the canvas to the feature and opens its property form.
- **SuDS library panel**: drag-and-drop palette of the 6 LID types.
- **Results panel**: tree of completed simulation runs; clicking a run toggles its result layers (peak flow, surcharge, hydrographs).

### 8.4 Dialogs

- **Run Simulation**: rainfall source picker, return-period checkboxes, compliance-standard picker, output directory, parallelism slider. Live preview of estimated runtime.
- **Project Settings**: project-level units (metric/imperial), infiltration model choice, default Tc method, lookup-table editor.
- **Rainfall Editor**: editor for IDF curves, design storm entry, DSS/HMS importer wizard.

### 8.5 Reports

The PDF report is a single file with:

1. **Cover page** — project name, date, engineer, drainage standard
2. **Methodology** — DEM source, rainfall source, peak-flow method, Tc method, infiltration model, simulation duration
3. **Catchment parameters table** — booktabs styling, sortable by ID
4. **Rainfall summary** — design storm depths/durations per return period; hyetograph plots
5. **Peak flow results** — table per return period; comparison plot
6. **Hydrographs** — one plot per catchment per return period, faceted
7. **SuDS sizing summary** — area, depth, storage, drawdown time per component
8. **Compliance verdict** — pass/fail per chosen standard, with specific exceedances highlighted
9. **Design suggestions** — actionable recommendations ("increase LID-A storage by X m³", "add permeable pavement to lot Y") with sensitivity rationale

ReportLab + matplotlib + Jinja2 template. PDF rendered in a background thread; progress reported via a non-blocking dialog.

---

## 9. Validation Strategy

### 9.1 Test pyramid

```
              ┌──────────────────────────┐
              │  Reference Problems      │  (~5–10 published)
              │  TR-55, HEC-HMS, CIRIA   │
              │  + InfoDrainage cross-   │
              │    check (if available)  │
              └────────────┬─────────────┘
                           │
              ┌────────────▼─────────────┐
              │  SWMM Cross-Check        │  (~20–30 fixtures)
              │  Identical .inp files    │
              │  produce identical       │
              │  hydrographs vs SWMM GUI │
              └────────────┬─────────────┘
                           │
              ┌────────────▼─────────────┐
              │  Integration Tests       │  (~20–30 fixtures)
              │  Headless QGIS           │
              │  End-to-end workflows    │
              └────────────┬─────────────┘
                           │
              ┌────────────▼─────────────┐
              │  Unit Tests              │  (~300+ tests)
              │  core/ has zero QGIS     │
              │  imports; pure pytest    │
              │  80%+ coverage target    │
              └──────────────────────────┘
```

### 9.2 Test fixtures (reference problems to curate)

| Reference | Source | Validates |
|---|---|---|
| TR-55 Example 1 | USDA TR-55 Chapter 5 | SCS peak flow + dimensionless UH |
| TR-55 Example 2 | USDA TR-55 Chapter 5 | Multi-catchment aggregation |
| HEC-HMS Example 3 | USACE HEC-HMS manual | SCS peak + design storm |
| CIRIA SuDS Manual Worked Example | CIRIA C753 | SuDS sizing math |
| Kirpich Tc worked example | Civil engineering textbooks | Tc calculation |
| Kerby Tc worked example | Civil engineering textbooks | Tc calculation |
| Chicago hyetograph worked example | Keifer & Chu 1957 | Hyetograph synthesis |

Each reference problem becomes:
1. A documented expected-result fixture (markdown file with hand-computed expected values).
2. An automated test that runs the plugin against the fixture inputs and asserts tolerance vs the hand-computed expected values (typically ±2% for peak flow, ±5% for volumes).

### 9.3 SWMM cross-check protocol

For each integration test:

1. Engineer (or test author) builds the same model in EPA SWMM GUI by hand.
2. Save the hand-built `.inp`.
3. Run plugin: produce plugin-built `.inp`.
4. Diff `.inp` files: any difference must be a documented intentional mapping choice.
5. Run both `.inp` files through `swmm-toolkit` with identical settings.
6. Assert hydrographs match within tolerance (typically ±1% on peak, ±0.5% on volume).

### 9.4 CI (GitHub Actions)

- Every PR: `ruff check`, `ruff format --check`, `mypy src/`, `pytest tests/unit tests/integration` on all 6 OS/Python combinations.
- Nightly: full test suite including reference problems (~30 min wall time).
- Tag-triggered release: builds plugin zips for all 3 platforms, uploads to GitHub Release, opens QGIS Plugin Repository submission via their web API.

### 9.5 Pre-release gate

A release is blocked unless:

- [ ] All unit + integration tests pass on all 6 OS/Python combinations.
- [ ] All reference problems pass within tolerance.
- [ ] SWMM cross-check passes for ≥ 20 fixtures.
- [ ] `ruff` clean, `mypy` clean, `pytest --cov` ≥ 80%.
- [ ] Documentation built and published.
- [ ] CHANGELOG entry written.
- [ ] Two-person review on every PR merged since last release.

---

## 10. Implementation Milestones

> **Team size assumption:** 2–3 person team (1 lead engineer, 1 GIS/QGIS specialist, 1 part-time hydraulics validator).
> **Calendar:** Month numbers are from project kickoff.

### Milestone M0 — Foundation (Months 1–2)

- [ ] Repo scaffold (`pyproject.toml`, `uv.lock`, README, LICENSE, CONTRIBUTING, .gitignore, GitHub Actions CI)
- [ ] QGIS plugin skeleton loads in QGIS 3.34+ (empty dock widget, menu entry)
- [ ] Bundled SWMM binary detection on each platform (Windows/macOS/Linux)
- [ ] Logging + error handling primitives
- [ ] Issue templates, PR template, conventional commit enforcement

**Exit criteria:** Empty plugin installs and runs on all 3 platforms via QGIS Plugin Manager.

### Milestone M1 — Single-catchment end-to-end (Months 3–5)

- [ ] DEM loader with CRS validation + reprojection
- [ ] Slope, aspect, longest-flow-path computation (core/dem.py + core/catchment.py)
- [ ] Manual catchment polygon digitizing with live parameter preview
- [ ] Single-catchment `.inp` serializer (no LID yet)
- [ ] SWMM subprocess execution + `.out` reading
- [ ] Result rendered as a single result layer + hydrograph panel
- [ ] Unit tests for all of the above; integration test for end-to-end single catchment

**Exit criteria:** Engineer can draw one polygon on a DEM, click Run, see a hydrograph.

### Milestone M2 — Multi-catchment + multi-return-period (Months 6–8)

- [ ] All USACE/FEMA return periods configurable
- [ ] `SwmmRunner` with `ProcessPoolExecutor`; progress reporting in dialog
- [ ] `<project>_results.gpkg` sidecar with `sd_timeseries` table
- [ ] Result layers styled with QML; hydrograph chart panel in dock widget
- [ ] PDF report generator v0.1 (cover + methodology + peak-flow table)
- [ ] SWMM cross-check fixtures (5 reference projects)

**Exit criteria:** 50-catchment × 9-return-period project runs in <30 min on 4-core machine; PDF report generated; SWMM cross-check passes.

### Milestone M3 — Auto-delineation + land-use (Months 9–11)

- [ ] `sdDelineatePourPointTool` with pysheds watershed delineation
- [ ] Depression filling, flow-accumulation threshold for stream definition
- [ ] Built-in lookup tables bundled (TR-55 CN, CIRIA C, FHWA C, Manning's N)
- [ ] Optional land-use vector overlay; area-weighted parameter derivation
- [ ] Tc method selection (Kerby default)
- [ ] Rational + SCS peak flow methods (compute both, engineer picks authoritative)

**Exit criteria:** Engineer can click pour point → catchment auto-delineates → parameters auto-populate from lookup or land-use layer → peak flow shown for both methods.

### Milestone M4 — Rainfall + DSS/HMS (Months 12–14)

- [ ] Design storm entry dialog (depth, duration, return period)
- [ ] SCS Type II 24-hr synthetic hyetograph synthesis
- [ ] Chicago hyetograph synthesis (variable duration)
- [ ] IDF curve editor + Rational Method intensity lookup
- [ ] DSS import via `pydsstools`; HMS file parser
- [ ] Rainfall assignment workflow (per-catchment or per-project)

**Exit criteria:** Engineer can assign an imported DSS time series OR a synthetic design storm to a project; hydrographs reflect the rainfall.

### Milestone M5 — SuDS components + compliance (Months 15–18)

- [ ] All 6 SWMM LID types exposed in the SuDS library dock widget
- [ ] LID placement tool; per-type parameter forms
- [ ] `.inp` serialization of LID_CONTROLS + LID_USAGE sections verified by SWMM cross-check
- [ ] Built-in compliance standards (UK EA, US MS4 — initial standards TBD with pilot firm)
- [ ] Compliance verdict table in PDF report
- [ ] **Design-suggestion engine** (option C, the v2.0 feature moved to v1.0):
  - Sensitivity analysis: re-run with adjusted LID storage / area; find minimum change to achieve compliance
  - Suggestion generator: translate sensitivity results into actionable recommendations
  - Standards rules library: per-standard rules encoded as Python predicates + adjustment recipes
- [ ] All compliance tests on reference problems

**Exit criteria:** A non-compliant design, when loaded, surfaces a clear pass/fail verdict plus ≥ 1 actionable suggestion; the suggestion, when applied, brings the design into compliance on re-run.

### Milestone M6 — Polish + release (Months 19–22)

- [ ] Full PDF report template (all 9 sections)
- [ ] GeoPackage layer export wizard
- [ ] Hydrograph faceting in PDF (one chart per catchment per return period)
- [ ] Documentation: user guide, developer guide, 3 tutorial projects
- [ ] QGIS Processing provider integration (so core operations appear in Processing Toolbox)
- [ ] Performance budget enforcement (catchment parameter gen < 2 s for 100 catchments; SWMM run < 30 s per event on a 50-catchment project)
- [ ] QGIS Plugin Repository submission
- [ ] v1.0.0 release tag, GitHub Release, announcement

**Exit criteria:** Plugin downloadable from QGIS Plugin Manager on all 3 platforms; user guide complete; first external pilot firm completes a real SuDS design end-to-end.

### Milestone M7 — Post-launch (Months 23+, on demand)

- [ ] Issue triage, bug fixes, doc fixes
- [ ] Adopt a maintenance cadence (point releases every 4–6 weeks)
- [ ] Begin scoping v2.0: pipe networks, additional regional rainfall libraries, sub-catchment splitting

---

## 11. Release Plan

### 11.1 Versioning

Semantic versioning: `MAJOR.MINOR.PATCH`.

- **MAJOR** (1.0, 2.0): breaking changes — `.qgz` schema migration, `.inp` schema migration, SWMM version upgrade.
- **MINOR** (1.1, 1.2): new features, new catchment methods, new compliance standards — backward-compatible.
- **PATCH** (1.0.1): bug fixes, doc fixes, dependency patches.

### 11.2 Cadence

- **v1.0** at M6 completion.
- **Point releases** every 4–6 weeks for the first 6 months post-launch.
- **Minor releases** quarterly, driven by user demand and pilot feedback.
- **Major releases** when SWMM, QGIS, or pysheds reach a breaking-change boundary.

### 11.3 Distribution channels

- **Primary:** QGIS Plugin Repository (https://plugins.qgis.org/) — auto-built by CI on tag push.
- **GitHub Releases:** pre-built `.zip` per platform, for users who want to install from disk.
- **Source:** `pip install` from GitHub for headless/CI users.

### 11.4 Compatibility matrix

| Plugin version | QGIS version | Python | SWMM | pysheds |
|---|---|---|---|---|
| 1.0.x | 3.34 – 3.99 | 3.11, 3.12 | 5.2.4 | 0.4.x |
| (future) 1.x | + QGIS 4.x when stable | + 3.13 | (TBD) | (TBD) |

---

## 12. Risk Register

| # | Risk | Likelihood | Impact | Mitigation |
|---|---|---|---|---|
| R1 | **SWMM `.inp` schema drift** — swmm-toolkit or SWMM version change breaks our serializer | Medium | High | Lock swmm-toolkit pin; SWMM cross-check fixtures detect drift within 1 release cycle; CI runs fixtures on every PR |
| R2 | **DSS binary parsing fails on some platforms** — pydsstools has known macOS/Linux quirks | High | Medium | Bundle a tested DSS reader; ship DSS import as "experimental" badge initially; document workarounds for known platform issues |
| R3 | **pysheds OOM on large DEMs** | High | Medium | Strict DEM size guardrail at load time (warn at 50M cells, refuse at 100M); document alternative workflow (pre-tile in QGIS) |
| R4 | **QGIS 3 → 4 transition breaks the plugin** | High | Medium | Pin QGIS 3.34+ LTR for v1.0; track QGIS 4 milestones; v1.5 adds QGIS 4 support behind a flag |
| R5 | **SWMM cross-check fails for non-trivial reasons** (e.g., Horton vs Green-Ampt difference) | Medium | High | Tolerance bands per variable; document mapping decisions in `.inp` schema doc; engineer review of every SWMM cross-check diff |
| R6 | **Design-suggestion engine produces unsafe recommendations** (option C scope expansion) | Medium | High | Conservative defaults: never suggest reductions in storage, always suggest with rationale; "review required" flag on all suggestions; extensive review with pilot engineers before v1.0 ships |
| R7 | **macOS notarization / signing pain** | Medium | Medium | Use GitHub Actions macOS runner; budget extra 1–2 weeks for signing infrastructure; document workarounds for unsigned installs |
| R8 | **Volunteer maintainer burnout** | High | Medium | Code is well-documented and tested (so others can pick it up); governance transition path defined in CONTRIBUTING.md |
| R9 | **Pilot firms request scope changes mid-build** | High | Medium | Strict M0–M6 milestone gate; changes absorbed into v1.x or v2.0; "no scope creep into v1.0" rule enforced |
| R10 | **Regulatory regime changes** (e.g., UK Schedule 3 revision) | Low | Medium | Compliance rules library versioned and decoupled from core; updates ship as minor releases |
| R11 | **Pysheds unmaintained** | Low | Medium | Pure-Python terrain analysis; fork-and-maintain is feasible; alternative libs (`richdem`, `whitebox`) evaluated quarterly |
| R12 | **CIRIA / FHWA / TR-55 table reproduction rights** | Low | Low | USDA TR-55 is US public domain; CIRIA tables compiled from first principles + citations; FHWA tables US public domain |

---

## 13. Open Items (to resolve during build)

These are intentionally deferred from the grilling session because they require implementation context to resolve:

1. **Compliance standards in v1.0** — which subset of {UK EA, US MS4 generic, US state-specific, AU ARR} ships first. TBD with pilot firm.
2. **Land-use lookup table sources** — exact CSV row data for CIRIA C values, FHWA C values, EPA Manning's N defaults. Curated during M3; published under CC-BY-4.0.
3. **Reference projects to curate** — which 5–10 published worked examples become fixtures. Decision during M2.
4. **HEC-HMS `.hms` parser scope** — full file format coverage vs. extracting just the met/precipitation elements. Decision during M4.
5. **PDF report visual style** — typography, color palette, page layout. Design pass during M6.
6. **Code organization decision: Poetry vs uv** — both viable; pick during M0 based on team preference.
7. **Plugin metadata for QGIS Plugin Repository** — name, description, tags, icon, screenshots. Marketing pass during M6.
8. **QGIS 4 migration plan** — concrete porting steps documented as part of M6 retro.
9. **Governance model** — single-maintainer-now / co-maintainers-after-launch / foundation-sponsorship-later. Discussed in CONTRIBUTING.md during M0.

---

## 14. References

- **EPA SWMM 5.2 User's Manual** — https://www.epa.gov/water-research/storm-water-management-model-swmm
- **pyswmm** — https://pyswmm.readthedocs.io/
- **USDA TR-55** — Urban Hydrology for Small Watersheds (1986)
- **CIRIA C753** — The SuDS Manual (2015)
- **CIRIA C609** — Sustainable Drainage Systems: Hydraulic, Structural and Water Quality Advice (2004)
- **FHWA HEC-22** — Urban Drainage Design Manual
- **HEC-HMS Technical Reference Manual** — US Army Corps of Engineers
- **HEC-DSS Documentation** — https://www.hec.usace.army.mil/confluence/dssvuedocs
- **QGIS Plugin Documentation** — https://docs.qgis.org/latest/en/docs/pyqgis_developer_cookbook/plugins/index.html
- **InfoDrainage** — https://www.innovyze.com/en-us/products/infodrainage (competitor reference)
- **Deluge QGIS Plugin** — https://plugins.qgis.org/plugins/deluge_tool/ (precedent for DEM flow-direction visualization)

---

**End of plan.** Ready to begin M0 on owner signal and GitHub repo provisioning.
