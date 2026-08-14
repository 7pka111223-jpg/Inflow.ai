# QGIS SuDS Plugin

A QGIS plugin for **Sustainable Urban Drainage System (SuDS) design and modeling** that competes with InfoDrainage in the source-control SuDS segment.

Engineers load a DEM, delineate catchments, assign rainfall and land-cover parameters, place SuDS components, and run event-based EPA SWMM simulations directly from the QGIS canvas. The plugin produces defensible, regulator-ready PDF reports, GeoPackage layer exports, and CSV time series.

> **Status:** Pre-alpha (M0 — Foundation). See [`plans/PLAN-qgis-suds-plugin.md`](./plans/PLAN-qgis-suds-plugin.md) for the full design and roadmap.

---

## Features (target v1.0)

- DEM flow-direction visualization (Deluge-style arrow overlay)
- Catchment polygons drawn manually or auto-delineated from a pour point
- Catchment parameter generation: area, slope, longest flow path, time of concentration
- Rainfall assignment: design storms (SCS Type II, Chicago hyetograph), DSS time series import, HEC-HMS file parsing
- USACE/FEMA return periods: 1, 2, 5, 10, 25, 50, 100, 200, 500 yr
- Peak flow estimation: Rational Method and SCS CN method
- Hydrograph synthesis per catchment
- SWMM event-based simulation, multi-process parallel execution
- SuDS components via SWMM LID module (6 standard types)
- Built-in lookup tables: USDA TR-55 CN, CIRIA C, FHWA C, EPA Manning's N
- Compliance check + design-suggestion engine
- Styled PDF report, GeoPackage layer exports, CSV time series

## Tech Stack

- **Engine:** EPA SWMM 5.2.4 via `pyswmm` / `swmm-toolkit`
- **DEM processing:** `pysheds` + GDAL
- **GUI:** QGIS 3.34+ LTR (PyQt5)
- **Package manager:** `uv`
- **License:** GPL v2 or later

## Installation (planned for v1.0)

Once published to the QGIS Plugin Repository, install via QGIS:

```
Plugins → Manage and Install Plugins → Search "SuDS Design" → Install
```

For development installation from this branch, see [CONTRIBUTING.md](./CONTRIBUTING.md).

## Project Structure

```
qgis-suds-plugin/
├── src/suds_plugin/         # Plugin source
│   ├── core/                # QGIS-independent engine code
│   ├── ui/                  # QGIS-coupled UI code
│   ├── data/                # Bundled lookup tables, SWMM binaries, QML
│   ├── processing/          # QGIS Processing provider
│   ├── reports/             # PDF report generator
│   └── utils/               # Logging, packaging
├── tests/                   # pytest, fixtures, reference problems
├── docs/                    # User + developer guides
├── plans/                   # Locked design documents
└── .github/                 # CI workflows, issue templates
```

## License

This project is licensed under the **GNU General Public License v2 or later** (GPL-2.0-or-later). See [LICENSE](./LICENSE) for the full text.

This license is required because the plugin depends on QGIS (GPL) and the SWMM engine (US EPA public domain, distributed under GPL-compatible terms via `swmm-toolkit`).

## Contributing

See [CONTRIBUTING.md](./CONTRIBUTING.md) for development setup, coding standards, and the PR process.

## Acknowledgments

- **EPA SWMM** — the public-domain urban drainage engine that powers our hydraulics
- **QGIS** — the open-source GIS platform
- **USDA, CIRIA, FHWA, USACE** — the standards and reference projects that validate our design calculations
