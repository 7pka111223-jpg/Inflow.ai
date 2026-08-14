## Summary

<!-- One-paragraph description of what this PR does -->

## Linked issues

Closes #<!-- issue number -->
Refs #<!-- issue number -->

## Type of change

- [ ] Bug fix (non-breaking change that fixes an issue)
- [ ] New feature (non-breaking change that adds functionality)
- [ ] Breaking change (fix or feature that would cause existing functionality to change)
- [ ] Documentation update
- [ ] Refactor (no functional change)
- [ ] Test addition or improvement
- [ ] CI / build / dependency update

## Component affected

<!-- Check all that apply -->
- [ ] `core/dem.py`
- [ ] `core/catchment.py`
- [ ] `core/rainfall.py`
- [ ] `core/hydrograph.py`
- [ ] `core/swmm_serializer.py`
- [ ] `core/swmm_reader.py`
- [ ] `core/compliance.py`
- [ ] `ui/` — QGIS dock widgets, map tools, dialogs
- [ ] `processing/`
- [ ] `reports/`
- [ ] `data/lookup_tables/`
- [ ] Tests
- [ ] Documentation
- [ ] CI / tooling

## Numerical / correctness impact

<!-- Required if PR touches core/ numerical code -->
- [ ] No numerical impact (UI / docs / tooling only)
- [ ] Numerical impact — new reference problem fixture included (`tests/reference_problems/`)
- [ ] Numerical impact — no new fixture needed, rationale: <!-- explain -->

## Test plan

- [ ] Unit tests added or updated
- [ ] Integration tests added or updated
- [ ] Reference problem fixture added (if applicable)
- [ ] Local pre-flight:
  ```bash
  uv run ruff format .
  uv run ruff check .
  uv run mypy src/suds_plugin
  uv run pytest tests/unit -v
  ```

## Checklist

- [ ] My code follows the project's style guidelines (see `CONTRIBUTING.md`)
- [ ] I have added type hints (project uses `mypy --strict`)
- [ ] I have added docstrings (Google style)
- [ ] I have updated the CHANGELOG (under "Unreleased")
- [ ] For new dependencies: I have verified license compatibility (GPL-compatible)
- [ ] I have read and understood the **Architectural rule: `core/` has zero QGIS imports**
- [ ] If the PR adds user-facing strings, I have used the i18n system (`tr()` function)

## Screenshots / recordings

<!-- For UI changes, attach before/after screenshots or short recordings -->

## Reviewer notes

<!-- Anything specific you want the reviewer to focus on, or known limitations of this PR -->
