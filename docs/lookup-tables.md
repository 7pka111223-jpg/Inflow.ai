# CN and C lookup tables

QDrainage ships two small CSV lookup tables under
`qdrainage/resources/lookup/` so a new project has something to click on
before typing or importing real values. **Both are user-verifiable
inputs, not software outputs.** QDrainage loads whatever is in the CSV,
area-weights it against whatever polygons you give it, and writes the
result back with a note describing how it got there
(`catchments.cn_note` / `catchments.runoff_coefficient_note`) -- it does
not, and cannot, verify that the numbers in either file are the right
numbers for your site. That verification is the responsibility of the
engineer of record, on every project, every time.

The two files have different legal footing, and this page treats them
differently on purpose.

## `cn_tr55.csv` -- authoritative, but still verify it

`qdrainage/resources/lookup/cn_tr55.csv` is transcribed from:

> USDA Soil Conservation Service (now NRCS), Technical Release 55,
> *Urban Hydrology for Small Watersheds*, 2nd edition, June 1986,
> Chapter 2, Table 2-2a, "Runoff curve numbers for urban areas".

This is a US-government public-domain data product (17 U.S.C. § 105), so
transcribing it verbatim into a GPLv3 repository is not a licensing
problem. Every row reproduces a printed row of that one table, for every
hydrologic soil group (A, B, C and D) TR-55 tabulates it for -- open
space at three cover conditions, impervious surfaces, four street/road
surface types, two western-desert landscaping types, commercial,
industrial, six residential lot-size bands, and newly graded areas.

**This is not the whole of TR-55's curve numbers.** TR-55 also publishes
Table 2-2b (cultivated agricultural lands), Table 2-2c (other
agricultural lands) and Table 2-2d (arid and semiarid rangelands); none
of those three is in the shipped file, because the digits could not be
verified with the same confidence in the environment that built it. A
short, honestly-labelled table beats a longer one with rows nobody
checked. If your project needs a land use from one of those tables, add
it yourself, transcribed from the primary NRCS PDF -- see "editing the
tables" below -- and treat that row with the same "verify it" caveat as
everything else on this page.

**"Authoritative" describes the source, not this copy of it.** Before
using a value from this file for a design that will be submitted to a
regulator:

1. Compare the row you are relying on against your own copy of TR-55
   Table 2-2a (or the equivalent table in your local drainage standard --
   TR-55 is a US publication; other jurisdictions publish their own CN
   tables and may expect those instead).
2. Confirm the file has not been hand-edited since your organisation
   last reviewed it (`git log` / `git diff` on `cn_tr55.csv` shows every
   change, since it lives in the plugin's own repository).
3. Confirm the hydrologic soil group you are intersecting against
   actually reflects your site's soil survey -- QDrainage does not derive
   soil group from a soil raster (out of scope for this release); the
   soil-group attribute on your landuse layer is exactly as good as
   whatever you or your GIS source put there.

## `c_values.csv` -- indicative starter set, not an authority

`qdrainage/resources/lookup/c_values.csv` is a **short, explicitly
indicative starter set**: seven broad categories (roofs, asphalt,
concrete, gravel, and grass at three slope bands) with a single
representative coefficient each. Its header says so in plain language,
including the word "indicative".

Unlike the CN table, the Rational-method runoff-coefficient tables
practitioners actually use day to day are copyrighted works -- ASCE
Manual of Practice 37, Chow's *Applied Hydrology*, the ASCE/WEF *Design
and Construction of Urban Stormwater Management Systems*, CIRIA C753
(*The SuDS Manual*, UK), and most state and local drainage manuals.
Reproducing any one of those tables verbatim in this GPLv3 repository
would be a real licensing problem, so `c_values.csv` deliberately is not
that: its seven values are round, widely-agreed midpoints of ranges that
appear (with minor variation) across many public references, not a
transcription of any single source.

**Replace these rows with values from your local drainage standard**
before relying on them for anything that will be reviewed by a client or
a regulator. If you are working to UK practice, **CIRIA C753 (The SuDS
Manual) is the reference most QDrainage users should turn to** for
runoff coefficients; other jurisdictions have their own (state/local DOT
drainage manuals in the US, national design codes elsewhere). QDrainage
does not ship any of those tables and does not point at a URL for them,
since they are not freely redistributable -- get your copy through your
organisation's usual channel and transcribe the rows you need yourself.

## Editing the tables

Both files are ordinary CSVs with a `#`-comment header and are meant to
be edited. `qdrainage.gui.lookup.load_cn_table` /
`.load_c_table` require only that the header row contain the expected
column names (`land_use`, `hydrologic_soil_group`, `curve_number` for
CN; `land_use`, `runoff_coefficient` for C) -- any other column order,
any set of rows, an added row, a renamed land use, or an entirely
different file with the same three (or two) columns all load with no
code change. A row is validated on load: a curve number must be 0-100
(and 30-100 once assigned to a catchment -- SCS-CN is not considered
applicable below CN 30, see `qdrainage.hydrology.losses`), a runoff
coefficient must be 0-1, and a hydrologic soil group must be one of A,
B, C or D.

You can point the dock's "CN / C Assignment" group at a different file
entirely (via "Browse CN Table..." / "Browse C Table...") without
touching the shipped copies at all, which is the better option for a
project-specific or client-specific override that should not live inside
the plugin's own repository.

## How area-weighted assignment works

Given a catchment polygon and a landuse polygon layer (plus, for CN, a
hydrologic-soil-group attribute on that same layer), QDrainage:

1. Intersects the catchment with every polygon of the landuse layer
   (`qdrainage.gui.geometry.polygon_intersection_area` -- the same
   polygon-clipping routine the dock's overlap/coverage diagnostics use;
   there is deliberately no second intersection implementation).
2. Looks up each intersecting polygon's land use (and, for CN, soil
   group) in the loaded CSV.
3. Computes the area-weighted mean: `value = sum(area_i * value_i) /
   sum(area_i)` over the intersecting fragments.
4. Writes the result to `catchments.cn` / `catchments.runoff_coefficient`
   together with a derivation note (`catchments.cn_note` /
   `catchments.runoff_coefficient_note`) naming the source layer, the
   weighting method, and the fraction of the catchment the layer
   actually covered.

**A catchment the landuse layer does not fully cover is reported, not
silently averaged over the covered part alone.** The weighted value can
only be computed from the fragments that were actually matched -- there
is no sensible alternative -- but the covered fraction is always part of
the result, and the derivation note says explicitly, in plain language,
what percentage of the catchment was left unassigned when that fraction
is less than 100%. A reviewer reading the note should never have to
wonder whether "the whole catchment" or "only the covered sliver" is
behind a reported CN or C.

## Manual entry is not a lesser option

A CN or C typed in directly -- via the dock's "Set Manual CN" / "Set
Manual C" controls -- is a legitimate alternative to area-weighted
assignment, not a fallback for when the lookup tables do not apply. It
is written through the exact same code path
(`ModelGeoPackage.write_cn_assignment` / `write_c_assignment`), so the
derivation note is always set, and always says "manually entered", never
left blank or stale from a previous assignment.

## Where this shows up in the plugin

The "About QDrainage" dialog names both tables as user-verifiable
inputs, not software outputs, and repeats the "replace c_values.csv with
your local standard" guidance above in short form. See
`qdrainage.gui.lookup.lookup_tables_about_text` for the exact wording (it
is a plain Python function so it can be unit tested without QGIS --
`tests/test_lookup.py` asserts it names both files).
