# HY-8 CSV Importer

A self-contained, offline browser tool that maps a culvert schedule into an
[HY-8](https://www.fhwa.dot.gov/engineering/hydraulics/software/hy8/) `.hy8`
project file, analyzes the results, and manages licensing/subscriptions —
all as a single HTML file with no install, no server, and no internet
connection required to run it.

> This branch documents the HY-8 CSV Importer tool. It is a separate
> product from this repository's QGIS drainage plugin on the default
> branch.

## What it does

Civil/hydraulic engineers typically hold a culvert schedule (station,
inverts, span/rise, cells, length) in a spreadsheet and need that data
inside an HY-8 project file to run the hydraulic analysis. This tool
automates that transfer, plus the review and reporting work around it:

1. **Import** — load a culvert schedule (CSV or Excel `.xlsx`, SI units)
   and an existing `.hy8` project file (US customary units), map rows to
   crossings, review every field that will change, and download an
   updated `.hy8`.
2. **Create** — build a brand-new `.hy8` project from a culvert list with
   no starting file at all, using a downloadable Excel template.
3. **Analyze** — run an approximate FHWA HDS-5 hydraulic analysis in the
   browser, or extract HY-8's own computed results from an analyzed file
   or its exported report, in SI units throughout.
4. **Check** — flag culverts whose cover, HW/D, or outlet velocity cross
   configurable review thresholds, with results exportable to Excel with
   conditional formatting.

No data ever leaves the browser for any of the above — files are read and
written entirely client-side.

## Features

### Import into an existing HY-8 file

- **Mapping modes**: match culverts by exact culvert name, or by nearest
  station within a configurable tolerance (default 15 m). Unmatched rows
  on either side are listed for manual review.
- **Station format**: chainages look like `X+YYY` (e.g. `12+727`). A minus
  sign immediately after the `+` (e.g. `0+-887`, `-2+-601`) marks the whole
  chainage negative — a quirk of the common source CSV export, not a typo.
- **What gets imported**: for every mapped pair, the inlet/outlet invert
  elevations, barrel span/rise (Manning's *n* is left untouched), number of
  barrels, channel invert elevation, and every tailwater rating-curve
  elevation are set from the schedule and converted to US units. The label
  from whichever mode wasn't used for matching is overwritten too (name
  mode updates the crossing's station label; station mode updates the
  culvert name).
- **Roadway data**: every imported crossing also gets a standard roadway —
  crest elevation = upstream invert + cell height + cover, crest length
  20 m, top width 8 m, "constant roadway elevation" profile, paved
  surface. Cover comes from the schedule's `Average Cover (m)` column when
  present, falling back to 2 m. Roadway fields that would change appear in
  the differences report like any other field.
- **Differences report**: before importing, every field that would change
  (tolerance ~0.003 m) is shown as schedule value vs. current HY-8 value,
  both in SI, side by side — exportable as a full CSV report.
- **Design flows**: paste `name, flow (m³/s)` pairs, or load a small
  CSV/Excel file, to set the discharge range and regenerate the 11-point
  design flow table. Design = the entered flow, max = design + 5 m³/s,
  min = 0.
- **Units**: the whole UI — labels, differences, summaries, exports — is
  SI throughout (meters, m³/s). The `.hy8` file itself always stores US
  customary units, since that's the format HY-8 expects; the tool converts
  on import and back to SI only for display, so a foot or cfs value never
  has to be read in the browser.

### Create a new HY-8 file

Builds a complete `.hy8` project from scratch out of a culvert list — no
starting HY-8 file needed:

- Download an Excel template with one row per culvert (SI units): name,
  design flow, cells, cell width and height, length, and the inverts.
- Give upstream/downstream invert elevations directly, **or** leave both
  blank and give a **slope (m/m)** instead — the downstream invert is then
  written as 0 and the upstream invert as slope × length.
- Fill it in (CSV also accepted), load it back, review the parsed preview
  — including each crossing's derived roadway crest — name the output
  file, and download.
- Every crossing is created as a concrete box culvert (square-edge
  headwall inlet) with a constant tailwater at the outlet invert, an
  11-point design flow table, and the same standard roadway as the import
  path. Rows with problems (missing inverts and no slope, only one
  invert, non-positive sizes, duplicate names) are listed and skipped
  rather than silently written.
- The created file opens directly in HY-8, and also loads straight back
  into the import tab for analysis.

### Culvert summary and analysis

A per-culvert summary — HW/D, normal depth, critical depth, headwater
elevation, and outlet velocity, all in SI — from three sources:

- **Compute (approx. HDS-5)**: runs an FHWA HDS-5 analysis in the browser
  on the imported geometry and design flows, following HY-8's method:
  inlet control from the Chart-8 nomograph equations, outlet control from
  a direct-step water-surface profile through the barrel, and outlet
  velocity from the profile's depth at the outlet. Assumes box culverts,
  a square-edge headwall inlet, and constant tailwater. Validated against
  HY-8's own summary tables — headwater elevations within 0.16 m, exact at
  the design flow. Roadway overtopping is not modeled.
- **Analyze all crossings**: runs the same analysis at every flow in each
  crossing's flow list (as HY-8's own "Analyze" does), producing a
  per-crossing performance table with the design-flow row highlighted,
  and a CSV export across all crossings and all flows.
- **Extract from loaded file**: reads HY-8's own computed rating-curve
  results from a `.hy8` file that HY-8 has already analyzed and saved,
  interpolated at the design flow. A file HY-8 hasn't analyzed yet is
  flagged per row rather than showing invented zeros.

### HY-8 report extraction (DOCX → Excel)

Attach an HY-8 "Culvert Analysis Report" (`.docx`) together with the
matching `.hy8` file, and the tool pulls each culvert's results at its
design flow from the report's per-culvert summary tables, matched by name.
Reports printed in either unit system are detected and converted.

HW/D is **not** taken from the report's printed column (HY-8's SI reports
mix units there); instead it's computed as the governing headwater depth —
max(inlet control depth, outlet control depth) ÷ rise — using the rise
from the loaded culvert schedule when available.

Results export as a two-sheet Excel workbook:

- **Hydraulic Results** — design flow, headwater elevation, HW/D, normal
  depth, inlet/outlet control depths, outlet velocity.
- **Geometric Data** — number of barrels, cell width and height, cover,
  slope, upstream/downstream invert elevations, culvert length, skew
  (always 0° — skew is not stored in the `.hy8` project format).

Cells that cross the review thresholds are highlighted red with real
Excel conditional formatting — HW/D and outlet velocity on the hydraulic
sheet, cover on the geometric sheet.

### Result checks

A dedicated tab flags every culvert against configurable thresholds:

| Check | Direction | Default |
|---|---|---|
| Cover | minimum | 1 m |
| HW/D | maximum | 1 |
| Outlet velocity | maximum | 4.5 m/s |

HW/D and outlet velocity come from the loaded HY-8 report when present,
otherwise the in-browser HDS-5 analysis (selectable). Cover comes from the
loaded culvert schedule's `Average Cover (m)` column, falling back to the
file's own roadway/invert geometry for culverts not in the schedule.
Failing values are shown in red and export to Excel with the same
conditional formatting. Editing a threshold re-runs the checks live.

## Licensing and subscriptions

The distributed tool is locked behind an offline license key, with an
optional online payment gate:

- **Machine-locked license keys**: on first open the tool shows a
  deterministic **Machine ID** fingerprint for that browser/installation.
  A license key is a compact RSA-2048-signed token binding the Machine ID
  and an expiry date. The page verifies the signature fully offline
  against an embedded public key, remembers a valid key locally, and
  re-verifies on every load — an expired key locks the tool again with an
  explanation. Wrong-machine keys and tampered keys are rejected; a key
  issued for machine `ANY` works everywhere (for floating/internal use).
- **Subscription plans**: **1 Month** and **1 Year** plans are offered on
  the lock screen with local-currency amounts.
- **Payment confirmation**: since the supported local instant-payment
  network has no public API, confirmation is vendor-in-the-loop by
  design — the customer transfers the plan amount with their Machine ID
  as the reference, then the tool registers the pending request with a
  small license server and polls it. The vendor approves the matching
  request from a one-click admin page once the transfer clears, the
  server signs a license key for the plan's period, and the customer's
  open tool activates itself automatically within seconds — no manual key
  copy-paste needed. Everything else in the tool stays fully offline; this
  polling step is its only network use.
- **Key generation** is available as a vendor-only offline tool (script,
  self-contained HTML app, or Windows executable, all producing
  byte-identical keys) that takes a Machine ID and a validity period and
  issues the signed key.

The private signing key never ships with the customer-facing tool — only
the public verification key is embedded in it.

## Try it

1. Open the built `hy8-importer.html` file by double-clicking it — no
   server or installation needed.
2. Load a culvert schedule (CSV or `.xlsx`) and an HY-8 project file.
   With the default "match by culvert name" mode, rows map automatically;
   unmatched rows on either side are listed for review.
3. Open the **Differences** panel and check a few rows before importing —
   every value is shown in SI. Export the full differences report if you
   want to review it outside the browser.
4. Optionally paste design flows, e.g. `CU-JSS-01, 10`.
5. Click **Import & download** and confirm the updated `.hy8` file
   downloads. Only the mapped crossings' data should have changed.
6. For the real acceptance test, open the downloaded file in HY-8 itself
   and spot-check a culvert's inverts, span/rise, length, barrels,
   tailwater, and design flow, then save.

## Notes

- The `.hy8` file format is plain text with fixed keyword lines; the
  importer edits values in place and preserves everything else
  byte-for-byte, so a diff against the original shows only the intended
  changes.
- The HDS-5 analysis in this tool is an approximation of HY-8's method for
  quick in-browser checks — it is not a replacement for running the
  official HY-8 software, and results should always be verified there
  before being used for design.
