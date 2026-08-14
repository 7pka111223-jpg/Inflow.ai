---
name: Bug report
about: Report incorrect behavior or unexpected output
title: "[BUG] "
labels: ["bug", "needs-triage"]
assignees: []
---

## Summary

<!-- One-paragraph description of the bug -->

## Environment

- **QGIS version**: <!-- e.g., 3.34.1 LTR -->
- **Operating system**: <!-- Windows 11 / macOS 14 / Ubuntu 22.04 -->
- **Plugin version**: <!-- e.g., 0.1.0a0 -->
- **Python version** (check QGIS → About → Providers): <!-- e.g., 3.12.4 -->

## Steps to reproduce

1.
2.
3.

## Expected behavior

<!-- What should have happened -->

## Actual behavior

<!-- What actually happened -->

## Inputs (if applicable)

- DEM source: <!-- e.g., USGS 3DEP, 1 m LiDAR -->
- Catchment count:
- Return periods tested:
- Rainfall source:
- SuDS components involved:

## Logs / screenshots

<!-- Paste relevant Plugin Manager logs or attach screenshots -->

To capture logs: **QGIS → Settings → Logging → Enable** → reproduce → attach the log file from `~/.local/share/QGIS/QGIS3/profiles/default/logs/`.

## Severity

- [ ] Blocks all work — cannot complete any design
- [ ] Major — incorrect numerical results for some configurations
- [ ] Minor — wrong display, wrong label, but calculations correct
- [ ] Cosmetic — typo, icon issue, styling
