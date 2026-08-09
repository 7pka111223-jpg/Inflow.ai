# `qdrainage.hydrology`

Pure-Python rainfall–runoff calculation for QDrainage. Everything in this
package is signatures, dataclasses and docstrings at this stage; the algorithm
bodies land in later tasks and currently `raise NotImplementedError`.

## Boundaries

**No QGIS, no Qt, no Processing.** Nothing under this directory may import
`qgis`, `PyQt5`, `PyQt6` or `processing`. `tests/test_no_qgis_imports.py`
enforces it two ways: a bare-interpreter subprocess import, and an AST walk over
every `.py` file here. The point is that the numerical core stays testable in a
plain Python process, in CI, without a QGIS install.

**No geometry, no I/O beyond plain files.** Polygons, rasters, CRSs and layers
stay on the QGIS side. The only spatial value that crosses the boundary is
`Point2D` (a catchment outlet, in the model's projected CRS). The only files
this package reads are CSVs — IDF tables, user storm profiles, and the shipped
SCS curves under `qdrainage/resources/` — all with the standard library.

**No NumPy either, in practice.** Hydrology works on series of tens to hundreds
of ordinates, so plain tuples are fast enough and keep the package importable in
an environment with nothing installed. (NumPy is permitted by the project rules;
`qdrainage.terrain` is where it earns its place.)

**Python 3.9 floor.** No `match`, no PEP 604 `X | Y` unions evaluated at
runtime. Every module starts with `from __future__ import annotations` and uses
`typing.Optional` / `typing.Union` / `typing.Tuple`.

**Nothing translated.** Every string this package produces — warnings, method
labels, assumption lines — is untranslated English. The GUI wraps them in
`tr()`. This package must never import a translation mechanism.

## The SI-internal rule

Internally, **everything is SI**:

| quantity | internal unit |
| --- | --- |
| length | metres (`*_m`) |
| area | square metres (`area_m2`) |
| depth (rainfall, runoff) | millimetres (`*_mm`) |
| intensity | millimetres per hour (`*_mm_per_hr`) |
| discharge | cubic metres per second (`*_cumecs`) |
| volume | cubic metres (`*_m3`) |
| time (hydrograph ordinates) | seconds (`*_s`) |
| time (Tc, storm duration, timestep) | minutes (`*_minutes` / `*_min`) |
| slope | dimensionless rise over run (m/m) |

Every field and parameter name carries its unit, and every docstring names the
unit again. Where a formula is conventionally written in another unit — the SCS
peak equation wants km² and hours, the Rational equation wants hectares — the
conversion happens *inside* the function, and the public signature stays SI
(`area_m2`) wherever there is a choice.

Imperial appears in exactly two places:

1. **Inside imperial-native formula bodies.** Kirpich, SCS lag and the TR-55
   segment equations are published in feet, inches and percent slope. They are
   implemented in that published form, converting SI inputs at the top of the
   function and the answer back before returning — transcribing a pre-converted
   metric constant instead is the classic silent bug this rule exists to
   prevent.
2. **At the UI boundary.** `units.to_display` / `units.from_display` /
   `units.unit_label`, driven by `UnitSystem` and `Dimension`, convert for
   presentation and for user input. Nothing else in the package may hold an
   imperial value in a variable that outlives one expression.

## Module map

Dependencies point strictly downwards; there are no cycles.

| module | holds | depends on |
| --- | --- | --- |
| `errors.py` | the whole exception hierarchy, rooted at `HydrologyError` | — |
| `units.py` | conversion constants and functions; `UnitSystem`, `Dimension`, `to_display`/`from_display` | `errors` |
| `catchment.py` | `Point2D`, `Catchment` — the plain mirror of one GeoPackage catchment row | `tc` |
| `tc.py` | `TcMethod`, Kirpich / SCS lag / TR-55 segments, the dispatcher, the minimum-Tc floor, `TcResult` | `units`, `errors` |
| `idf.py` | `IDFCurve` interface, `TabulatedIDF` (primary), `CoefficientIDF` (Talbot / Sherman / Bernard), the least-squares fitter | `units`, `errors` |
| `storms.py` | `StormProfile` and the alternating-block, SCS Type I/IA/II/III, uniform and user-CSV generators | `idf`, `errors` |
| `losses.py` | SCS-CN losses: `S`, `Ia`, `Q`, AMC conversion, `LossResult`, `ExcessRainfall` | `errors` |
| `scs.py` | dimensionless unit hydrograph, peak rate factor, timestep selection, `scs_hydrograph` | `losses`, `hydrographs`, `units` |
| `rational.py` | the Rational equation and the Modified Rational trapezoid | `catchment`, `idf`, `scenario`, `hydrographs`, `tc` |
| `hydrographs.py` | `Hydrograph`, `HydrographBasis`, convolution, superposition, resample, shift, align | `errors` |
| `storage.py` | TR-55 §6 ratio method (`StorageEstimate`), plus the v2 seams `StageStorageCurve` / `StageDischargeCurve` | `hydrographs`, `storms`, `errors` |
| `scenario.py` | `DesignEvent`, `Scenario`, `HydrographMethod`, design-storm construction | `tc`, `losses`, `storms`, `scs`, `idf` |
| `results.py` | `CatchmentEventResult`, `HydrographRow`, `RunResult`, `run_scenario`, `compare_runs` | `catchment`, `scenario`, `hydrographs`, `losses`, `idf`, `tc` |

`__init__.py` re-exports the whole public surface, so downstream code writes
`from qdrainage.hydrology import Catchment, Scenario, run_scenario` and is
insulated from any later reshuffling.

## Design rules encoded in the API

These came out of the requirements interview and are not re-decidable by an
implementing task:

- **Tc is never silently chosen.** `time_of_concentration` computes every method
  it has inputs for and returns them all in `TcResult.by_method` alongside the
  selected one, because the UI shows them side by side. The **minimum-Tc floor
  (default 5 min)** is applied *after* selection, and when it clamps,
  `TcResult.floored` is `True` and the unclamped value survives in
  `raw_tc_minutes`. That flag rides all the way to
  `CatchmentEventResult.tc_floored`.
- **`Ia = 0.2 S` is the default; `Ia = 0.05 S` is a distinct formulation**, not a
  tuning knob — it was calibrated against a different CN population. It is an
  enum member with its own label, recorded on every `LossResult`.
- **AMC conversion defaults off.** Curve numbers are tabulated for AMC II.
  `LossResult` records `cn_input`, `cn_used`, `amc` and
  `amc_conversion_applied`, so "AMC III selected but not applied" is
  distinguishable from "AMC II".
- **The peak rate factor is data, not a constant.** 484 is the default and it is
  user-editable; `metric_peak_constant` scales the metric 2.08 with it, and
  `dimensionless_unit_hydrograph` takes it as an argument because it changes the
  curve's shape, not just its peak.
- **The Modified Rational trapezoid is flagged.** Its `Hydrograph.basis` is
  `HydrographBasis.SHAPE_APPROXIMATION` and `Hydrograph.is_approximate` is the
  machine-readable check the UI uses to label it "approximate shape, not a
  routed result". Downstream code must treat that flag as load-bearing.
- **IDF curves never extrapolate.** Out-of-range durations or return periods
  raise `IDFRangeError` naming the request and the coverage.
- **Climate uplift is never baked into an IDF curve.** It is a field on
  `DesignEvent` and is applied in `total_rainfall_depth_mm` /
  `design_intensity_mm_per_hr`, so one curve serves the baseline and the
  climate-adjusted run and the uplift stays visible on the result.
- **`Scenario` captures every choice that changes a number** — Tc method and
  floor, Ia formulation, AMC state and whether it is applied, PRF, storm profile
  kind and peak position, timestep and its auto-selection fraction, uplift, and
  the IDF used. `Scenario.fingerprint()` hashes exactly that set (excluding id,
  name, timestamp and notes), which is how a run is traced back to its
  assumptions and how two scenarios are compared.
- **Results are long format.** One `CatchmentEventResult` per (catchment, return
  period); one `HydrographRow` per (run, catchment, return period, `t_seconds`,
  `q_cumecs`). Wide pivots are a GUI concern.

## What is deliberately not here (v2)

- **Level-pool / modified Puls routing.** `storage.py` v1 has the TR-55 §6 ratio
  method only, and every `StorageEstimate` carries `preliminary=True`. The seams
  for v2 already exist: `StageStorageCurve`, `StageDischargeCurve`,
  `HydrographBasis.ROUTED`, and `hydrographs.align` / `resample` / `shift`. v2
  adds a routing function that consumes an inflow `Hydrograph` plus the two
  curves and returns a routed one — without changing anything defined here.
- **Critical-duration sweep.** v1 computes the durations the user asks for.
- **Breaching / carving** and other terrain conditioning — a `qdrainage.terrain`
  concern, and v2 at that.
