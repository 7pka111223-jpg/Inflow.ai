"""Tests for :mod:`qdrainage.model.control_inflow` (task 6.1).

No QGIS, no Qt, no mocking of ``qgis``/``PyQt`` -- exercised directly
against a real :class:`~qdrainage.model.gpkg.ModelGeoPackage` backed by a
real SQLite file on disk, exactly like ``tests/test_run_orchestration.py``.

This is the genuinely testable acceptance criterion from the task: "linking
three catchments to one pond produces a summed inflow hydrograph whose peak
is <= the sum of the individual peaks and whose volume equals their sum
within 1%".
"""

from __future__ import annotations

import pytest

from qdrainage.hydrology.catchment import Catchment
from qdrainage.hydrology.errors import InsufficientDataError
from qdrainage.hydrology.idf import TabulatedIDF
from qdrainage.hydrology.scenario import HydrographMethod, Scenario, make_design_events
from qdrainage.hydrology.tc import TcMethod
from qdrainage.model.control_inflow import compute_control_inflow
from qdrainage.model.gpkg import ConnectionEndpointType, ControlType, ModelGeoPackage
from qdrainage.model.run_orchestration import run_and_save

# ---------------------------------------------------------------------------
# fixtures / helpers -- same shape as tests/test_run_orchestration.py's
# ---------------------------------------------------------------------------


@pytest.fixture
def model(tmp_path):
    m = ModelGeoPackage.create(str(tmp_path / "model.gpkg"), crs="EPSG:27700")
    yield m
    m.close()


def _square_ring(x0=0.0, y0=0.0, size=100.0):
    return (
        (x0, y0),
        (x0 + size, y0),
        (x0 + size, y0 + size),
        (x0, y0 + size),
        (x0, y0),
    )


def _make_idf() -> TabulatedIDF:
    """Made-up but internally consistent IDF table -- same shape as
    tests/test_run_orchestration.py's fixture, not a published curve."""
    return TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0, 120.0, 360.0, 1440.0),
        return_periods_yr=(2.0, 10.0, 100.0),
        intensities_mm_per_hr=(
            (120.0, 160.0, 200.0),
            (100.0, 140.0, 180.0),
            (60.0, 90.0, 120.0),
            (40.0, 60.0, 85.0),
            (25.0, 38.0, 55.0),
            (10.0, 16.0, 24.0),
            (3.0, 5.0, 8.0),
        ),
        name="test-idf",
    )


def _scs_catchment(catchment_id: str, area_m2: float, cn: float) -> Catchment:
    return Catchment(
        id=catchment_id,
        name="scs-{0}".format(catchment_id),
        area_m2=area_m2,
        cn=cn,
        longest_flow_path_m=2200.0,
        path_slope=0.01,
    )


def _scenario(method=HydrographMethod.SCS_UNIT_HYDROGRAPH, **overrides):
    kwargs = dict(
        id="S-01",
        name="Baseline",
        method=method,
        tc_method=TcMethod.KIRPICH,
        idf_id="idf-1",
    )
    kwargs.update(overrides)
    return Scenario(**kwargs)


def _connect(model, catchment_id, control_id, connection_id=None):
    model.write_connection(
        connection_id or "CX-{0}-{1}".format(catchment_id, control_id),
        [(0.0, 0.0), (500.0, 500.0)],
        ConnectionEndpointType.CATCHMENT,
        catchment_id,
        ConnectionEndpointType.CONTROL,
        control_id,
    )


# ---------------------------------------------------------------------------
# Acceptance: 3 catchments -> 1 pond; peak <= sum of peaks, volume matches
# the sum within 1%.
# ---------------------------------------------------------------------------


def test_three_catchments_to_one_pond_peak_and_volume(model):
    idf = _make_idf()
    catchments = [
        _scs_catchment("C1", 40_000.0, 72.0),
        _scs_catchment("C2", 60_000.0, 80.0),
        _scs_catchment("C3", 25_000.0, 68.0),
    ]
    for catchment in catchments:
        model.write_catchment(catchment, (_square_ring(),))
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(600.0, 600.0))
    for catchment in catchments:
        _connect(model, catchment.id, "SW-01")

    events = make_design_events([10.0], duration_min=120.0)
    result = run_and_save(model, catchments, _scenario(), idf, events)

    inflow = compute_control_inflow(model, result, "SW-01", 10.0)

    assert inflow.catchment_ids == ("C1", "C2", "C3")
    assert inflow.missing_catchment_ids == ()

    individual_hydrographs = [result.hydrograph(c.id, 10.0) for c in catchments]
    individual_peaks = [h.peak_cumecs for h in individual_hydrographs]
    individual_volumes = [h.volume_m3 for h in individual_hydrographs]

    # Peak of the time-aligned sum is never more than the naive sum of the
    # individual peaks (equality only if every hydrograph peaked at exactly
    # the same instant; these catchments differ in area/CN so they don't).
    assert inflow.peak_cumecs <= sum(individual_peaks) + 1e-9
    # But summation with real (non-degenerate) shapes must still show some
    # attenuation-by-non-coincidence -- otherwise the alignment logic isn't
    # being exercised at all.
    assert inflow.peak_cumecs < sum(individual_peaks)

    # Volume is conserved (same unit-hydrograph timestep grid across all
    # three catchments -- the compatible-grid case hydrographs.superpose's
    # docstring calls out as exact within resampling tolerance).
    summed_volume = sum(individual_volumes)
    assert inflow.volume_m3 == pytest.approx(summed_volume, rel=0.01)


def test_compute_control_inflow_raises_for_unconnected_control(model):
    catchment = _scs_catchment("C1", 40_000.0, 72.0)
    model.write_catchment(catchment, (_square_ring(),))
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(600.0, 600.0))
    idf = _make_idf()
    events = make_design_events([10.0], duration_min=120.0)
    result = run_and_save(model, [catchment], _scenario(), idf, events)

    with pytest.raises(InsufficientDataError):
        compute_control_inflow(model, result, "SW-01", 10.0)


def test_compute_control_inflow_reports_catchments_missing_a_hydrograph(model):
    # C1's hydrograph is in the run; C2 is connected to the same pond but
    # was never part of the run at all (e.g. added after the run was saved)
    # -- it must be reported as missing, not silently dropped or crashed on.
    c1 = _scs_catchment("C1", 40_000.0, 72.0)
    c2 = _scs_catchment("C2", 30_000.0, 70.0)
    model.write_catchment(c1, (_square_ring(),))
    model.write_catchment(c2, (_square_ring(x0=200.0),))
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(600.0, 600.0))
    _connect(model, "C1", "SW-01")
    _connect(model, "C2", "SW-01")

    idf = _make_idf()
    events = make_design_events([10.0], duration_min=120.0)
    result = run_and_save(model, [c1], _scenario(), idf, events)  # C2 not run

    inflow = compute_control_inflow(model, result, "SW-01", 10.0)
    assert inflow.catchment_ids == ("C1",)
    assert inflow.missing_catchment_ids == ("C2",)
    assert inflow.hydrograph.peak_cumecs == pytest.approx(result.hydrograph("C1", 10.0).peak_cumecs)


def test_compute_control_inflow_raises_for_rational_only_run(model):
    # HydrographMethod.RATIONAL stores a peak only -- no hydrograph rows are
    # persisted, so there is nothing to superpose.
    catchment = Catchment(
        id="C1",
        name="rational-1",
        area_m2=40_000.0,
        runoff_coefficient=0.6,
        longest_flow_path_m=200.0,
        path_slope=0.02,
    )
    model.write_catchment(catchment, (_square_ring(),))
    model.write_control("SW-01", "Pond 1", ControlType.POND, point=(600.0, 600.0))
    _connect(model, "C1", "SW-01")

    idf = _make_idf()
    events = make_design_events([10.0], duration_min=120.0)
    result = run_and_save(
        model, [catchment], _scenario(method=HydrographMethod.RATIONAL), idf, events
    )

    with pytest.raises(InsufficientDataError):
        compute_control_inflow(model, result, "SW-01", 10.0)
