# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

### Added
- M0 foundation: project scaffold, CI, bundled binary detection, QGIS plugin skeleton
- Pre-commit hooks (ruff, mypy, prettier, secret detection)
- GitHub Actions CI matrix: Ubuntu / Windows / macOS × Python 3.11 / 3.12
- Reference-problem validation nightly workflow
- Issue templates (bug report, feature request) and PR template
- Documentation plan (`plans/PLAN-qgis-suds-plugin.md`)
- Dependency manager: `uv`
- License: GPL-2.0-or-later

### Changed
- (none)

### Deprecated
- (none)

### Removed
- (none)

### Fixed
- (none)

### Security
- (none)

## [0.1.0a0] — 2026-XX-XX (M0)

Initial pre-alpha scaffold. Empty plugin loads in QGIS; bundled SWMM binary detection works on all three target platforms.

### Added
- Project skeleton (`src/suds_plugin/`)
- `metadata.txt` for QGIS Plugin Manager discovery
- `core/utils/logging.py` — structured logging with file rotation
- `core/utils/swmm_binary.py` — platform-aware bundled-binary detection
- `core/utils/errors.py` — exception hierarchy
- Unit test infrastructure (`tests/unit/`)
- CI workflows (`.github/workflows/ci.yml`, `release.yml`)
- Plans documentation (`plans/PLAN-qgis-suds-plugin.md`)
- `HANDOFF.md` — M0 architecture hand-off document for next engineer

[Unreleased]: https://github.com/7pka111223-jpg/Inflow.ai/compare/OpenCode-QGIS-Pulgin...HEAD
[0.1.0a0]: https://github.com/7pka111223-jpg/Inflow.ai/releases/tag/v0.1.0a0
