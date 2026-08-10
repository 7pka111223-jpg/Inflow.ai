# QDrainage

A QGIS plugin for SuDS design and urban drainage modelling. QDrainage provides tools for flow direction analysis, catchment delineation, and computation of peak flows and hydrographs using Rational and SCS-CN methods.

## Features

- Flow direction computation with D8 terrain analysis
- Automated catchment delineation from pour points
- Rational and SCS Unit Hydrograph peak flow methods
- IDF curve fitting and design event generation
- Stormwater control storage sizing (TR-55 Section 6)
- PDF report generation with assumptions tracking
- CSV export for results and hydrographs
- Configurable CN and C value lookup tables

## Requirements

- QGIS 3.40 or later
- Python 3.9+
- matplotlib (optional, for plot generation)

## Installation

For first-time installation:

1. Download the latest `qdrainage-X.Y.Z.zip` from [GitHub Releases](https://github.com/7pka111223-jpg/Inflow.ai/releases)
2. In QGIS, go to **Plugins** → **Manage and Install Plugins** → **Install from ZIP**
3. Select the downloaded ZIP file
4. After successful installation, enable QDrainage from the Plugins menu

For updates: Simply repeat the installation process with the new version's ZIP file.

## License

QDrainage is released under the GNU General Public License v3.0. See [LICENSE](LICENSE) for full details.

## Professional Use Statement

**QDrainage is a calculation aid, not a design authority. All results must be reviewed and verified by a qualified engineer against the applicable local drainage standard.**

This statement reflects the role of QDrainage as an analysis tool to support engineering decisions, not to replace professional judgment or regulatory compliance requirements.

## Documentation

- [Getting Started](docs/index.md) — Quick start with the example dataset
- [Installation](docs/installation.md) — Detailed installation and troubleshooting
- [Validation](docs/validation.md) — Hydrological method validation and test results
- [Lookup Tables](docs/lookup-tables.md) — CN and C value tables and guidance
- [Releasing](docs/releasing.md) — How to build and publish new versions
- [Manual Verification](docs/manual-verification.md) — **Pre-release checklist of build assumptions that only a human at a QGIS session can confirm**

## Contributing

Contributions are welcome. Please submit issues and pull requests on the [GitHub repository](https://github.com/7pka111223-jpg/Inflow.ai).
