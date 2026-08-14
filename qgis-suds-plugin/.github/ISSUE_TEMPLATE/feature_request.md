---
name: Feature request
about: Propose a new feature or enhancement
title: "[FEATURE] "
labels: ["enhancement", "needs-triage"]
assignees: []
---

## Summary

<!-- One-paragraph description of the feature -->

## Motivation

<!-- What problem does this solve? What user pain point? -->

## Proposed solution

<!-- How should this work? -->

## Alternatives considered

<!-- What other approaches did you consider, and why is this one better? -->

## Standards / references

<!-- Does this implement or reference a published standard?
     USDA TR-55, CIRIA C753, FHWA HEC-22, USACE HEC-HMS, etc.? -->

## Acceptance criteria

<!-- How do we know the feature is done? -->
- [ ]
- [ ]
- [ ]

## Affected components

- [ ] `core/dem.py` — DEM processing
- [ ] `core/catchment.py` — Catchment parameter generation
- [ ] `core/rainfall.py` — Rainfall assignment + hyetographs
- [ ] `core/hydrograph.py` — Hydrograph synthesis
- [ ] `core/swmm_serializer.py` — `.inp` generation
- [ ] `core/swmm_reader.py` — `.out` parsing
- [ ] `core/compliance.py` — Compliance + suggestion engine
- [ ] `ui/` — QGIS dock widgets, map tools, dialogs
- [ ] `processing/` — QGIS Processing provider
- [ ] `reports/` — PDF report generator
- [ ] `data/lookup_tables/` — Bundled parameter tables
- [ ] Documentation

## Out of scope (per locked plan)

- Pipe networks (v2.0)
- 2D overland flow (v3.0)
- Continuous simulation (v2.0)
- Tile-based DEM processing (v3.0)
