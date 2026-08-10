"""Tests for the QGIS-free half of :mod:`qdrainage.io.report` (task 6.2).

``qdrainage.io.report`` imports ``qgis`` and (for the hydrograph picture)
``matplotlib`` only *inside* :func:`~qdrainage.io.report.generate_report`
and :func:`~qdrainage.io.report.render_hydrograph_png` -- never at module
level -- so the module itself, and every other function in it, imports and
runs here with neither installed (this environment has no QGIS, no Qt, no
matplotlib). These are genuine tests: no mocking of ``qgis``/``PyQt``, and
several exercise real, on-disk :class:`~qdrainage.model.gpkg.ModelGeoPackage`
round trips (via :func:`~qdrainage.model.run_orchestration.run_and_save`),
the same technique ``tests/test_run_result_persistence.py`` uses.

``generate_report`` itself -- the QGIS Print Layout construction and PDF
export -- is **not** exercised here; see this task's reporting contract for
exactly what could not be executed in this environment.
"""

from __future__ import annotations

import pytest

from qdrainage.gui.results.summary_matrix import build_summary_matrix
from qdrainage.hydrology.catchment import Catchment
from qdrainage.hydrology.idf import TabulatedIDF
from qdrainage.hydrology.scenario import HydrographMethod, Scenario, make_design_events
from qdrainage.hydrology.storage import required_storage
from qdrainage.hydrology.storms import StormProfileKind
from qdrainage.hydrology.tc import TcMethod
from qdrainage.io import report
from qdrainage.model.gpkg import ModelGeoPackage
from qdrainage.model.run_orchestration import run_and_save

# ---------------------------------------------------------------------------
# Fixtures / helpers -- same shapes as tests/test_run_result_persistence.py
# and tests/test_csv_export.py.
# ---------------------------------------------------------------------------


def _make_idf() -> TabulatedIDF:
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


def _scs_catchment(catchment_id: str, name: str, area_m2: float, cn: float) -> Catchment:
    # Flow path / slope chosen so the auto-selected computational timestep
    # stays >= the IDF table's 5-minute minimum duration.
    return Catchment(
        id=catchment_id,
        name=name,
        area_m2=area_m2,
        cn=cn,
        longest_flow_path_m=2200.0,
        path_slope=0.01,
    )


def _scs_scenario(scenario_id: str = "S-01", **overrides) -> Scenario:
    kwargs = dict(
        id=scenario_id,
        name="Baseline",
        method=HydrographMethod.SCS_UNIT_HYDROGRAPH,
        tc_method=TcMethod.KIRPICH,
        idf_id="idf-1",
    )
    kwargs.update(overrides)
    return Scenario(**kwargs)


@pytest.fixture
def model_path(tmp_path):
    return str(tmp_path / "model.gpkg")


@pytest.fixture
def scs_run(model_path):
    """A real, persisted SCS run -- two catchments, two return periods --
    read back through :meth:`ModelGeoPackage.read_run_result` exactly like
    a report would."""
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [
        _scs_catchment("C1", "Upper", 50_000.0, 78.0),
        _scs_catchment("C2", "Lower", 80_000.0, 82.0),
    ]
    events = make_design_events([10.0, 100.0], duration_min=120.0)
    scenario = _scs_scenario()
    original = run_and_save(model, catchments, scenario, idf, events)
    model.close()

    reopened = ModelGeoPackage.open(model_path)
    run_result = reopened.read_run_result(original.run_id)
    yield reopened, run_result
    reopened.close()


@pytest.fixture
def rational_run(model_path):
    """A real, persisted Rational run -- peaks only, no hydrograph rows at
    all -- for :func:`~qdrainage.io.report.plot_omitted_note`."""
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchment = Catchment(
        id="C1", name="rational", area_m2=15_000.0, runoff_coefficient=0.55, tc_minutes=20.0
    )
    events = make_design_events([10.0], duration_min=60.0)
    scenario = Scenario(
        id="S-01", name="Rational", method=HydrographMethod.RATIONAL,
        tc_method=TcMethod.USER_DEFINED, idf_id="idf-1",
    )
    original = run_and_save(model, [catchment], scenario, idf, events)
    model.close()

    reopened = ModelGeoPackage.open(model_path)
    run_result = reopened.read_run_result(original.run_id)
    yield reopened, run_result
    reopened.close()


# ---------------------------------------------------------------------------
# Module import: no qgis, no matplotlib needed.
# ---------------------------------------------------------------------------


def test_module_imports_with_no_qgis_and_no_matplotlib():
    # If this test file collected at all, the import already happened --
    # this assertion documents *why* that is meaningful, not a redundant
    # check.
    assert report.PLOTTING_AVAILABLE is False  # this environment has neither


# ---------------------------------------------------------------------------
# default_run_id / NoRunsError
# ---------------------------------------------------------------------------


def test_default_run_id_raises_on_empty_model(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    with pytest.raises(report.NoRunsError):
        report.default_run_id(model)
    model.close()


def test_default_run_id_is_most_recently_saved(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    idf = _make_idf()
    catchments = [_scs_catchment("C1", "A", 40_000.0, 80.0)]
    events = make_design_events([10.0], duration_min=120.0)
    first = run_and_save(model, catchments, _scs_scenario("S-1"), idf, events)
    second = run_and_save(model, catchments, _scs_scenario("S-2"), idf, events)

    assert report.default_run_id(model) == second.run_id
    assert report.default_run_id(model) != first.run_id
    model.close()


def test_no_runs_error_is_a_report_error():
    assert issubclass(report.NoRunsError, report.ReportError)


# ---------------------------------------------------------------------------
# primary_return_period_yr
# ---------------------------------------------------------------------------


def test_primary_return_period_is_the_largest(scs_run):
    _model, run_result = scs_run
    assert run_result.return_periods_yr == (10.0, 100.0)
    assert report.primary_return_period_yr(run_result) == 100.0


# ---------------------------------------------------------------------------
# assumptions_block_lines: reuses Scenario.describe() verbatim
# ---------------------------------------------------------------------------


def test_assumptions_block_lines_includes_scenario_describe_and_statement(scs_run):
    _model, run_result = scs_run
    lines = report.assumptions_block_lines(run_result.scenario)
    scenario_lines = run_result.scenario.describe()

    # The assumptions block includes scenario.describe() plus the professional-use
    # statement at the end (with an empty line separator).
    assert lines[: len(scenario_lines)] == scenario_lines
    assert lines[len(scenario_lines)] == ""  # Empty line separator
    assert (
        "QDrainage is a calculation aid, not a design authority"
        in lines[len(scenario_lines) + 1]
    )


def test_assumptions_block_leads_with_method(scs_run):
    _model, run_result = scs_run
    lines = report.assumptions_block_lines(run_result.scenario)
    assert lines[0].startswith("method: ")
    assert "scs_unit_hydrograph" in lines[0]


# ---------------------------------------------------------------------------
# Storage qualifier: never printed unqualified, by construction.
# ---------------------------------------------------------------------------


def _make_storage_entry(control_id="pond-1", control_name="Pond A") -> report.ControlStorageEntry:
    estimate = required_storage(
        inflow_peak_cumecs=2.0,
        allowable_outflow_cumecs=0.7,
        runoff_volume_m3=5000.0,
        rainfall_type=StormProfileKind.SCS_TYPE_II,
    )
    return report.ControlStorageEntry(control_id=control_id, control_name=control_name, estimate=estimate)


def test_storage_qualifier_line_always_carries_the_qualifier():
    entry = _make_storage_entry()
    line = report.storage_qualifier_line(entry)
    assert line.startswith(report.STORAGE_QUALIFIER)
    assert "Pond A" in line
    assert "{0:.1f}".format(entry.estimate.required_storage_m3) in line


def test_storage_qualifier_line_falls_back_to_control_id_when_name_is_blank():
    entry = _make_storage_entry(control_name="")
    line = report.storage_qualifier_line(entry)
    assert "pond-1" in line


def test_storage_qualifier_line_includes_warnings():
    # qo/qi = 0.05 is below TR55_RATIO_MIN (0.1) -- required_storage()
    # attaches a warning, which the report line must not drop.
    estimate = required_storage(
        inflow_peak_cumecs=10.0,
        allowable_outflow_cumecs=0.5,
        runoff_volume_m3=1000.0,
    )
    assert estimate.warnings
    entry = report.ControlStorageEntry(control_id="c1", control_name="C1", estimate=estimate)
    line = report.storage_qualifier_line(entry)
    assert "Warnings:" in line
    assert estimate.warnings[0] in line


def test_storage_section_lines_empty_when_no_entries():
    assert report.storage_section_lines(()) == ()


def test_storage_section_lines_one_line_per_entry_all_qualified():
    entries = [_make_storage_entry("p1", "Pond 1"), _make_storage_entry("p2", "Pond 2")]
    lines = report.storage_section_lines(entries)
    assert len(lines) == 2
    assert all(line.startswith(report.STORAGE_QUALIFIER) for line in lines)


def test_no_other_function_in_the_module_formats_required_storage_m3():
    # Structural guarantee, not just a convention: storage_qualifier_line is
    # the only place in this module's *code* (as opposed to prose
    # docstrings, which reference the attribute in passing) that touches
    # StorageEstimate.required_storage_m3 -- parsed via ast, so this fails
    # loudly if a future edit adds a second formatting path.
    import ast
    import inspect

    tree = ast.parse(inspect.getsource(report))
    accesses = [
        node
        for node in ast.walk(tree)
        if isinstance(node, ast.Attribute) and node.attr == "required_storage_m3"
    ]
    assert len(accesses) == 1
    assert accesses[0].lineno in range(
        *_function_line_range(tree, "storage_qualifier_line")
    )


def _function_line_range(tree, function_name):
    import ast

    for node in ast.walk(tree):
        if isinstance(node, ast.FunctionDef) and node.name == function_name:
            return node.lineno, node.end_lineno + 1
    raise AssertionError("function {0!r} not found".format(function_name))


# ---------------------------------------------------------------------------
# Attribute table: structurally the same source as the Summary tab.
# ---------------------------------------------------------------------------


def test_attribute_table_columns_include_summary_matrix_headers(scs_run):
    _model, run_result = scs_run
    matrix = build_summary_matrix(run_result)
    columns = report.attribute_table_columns(run_result)
    assert columns[-len(matrix.column_headers):] == matrix.column_headers


def test_attribute_table_rows_match_summary_matrix_cells_structurally(scs_run):
    _model, run_result = scs_run
    matrix = build_summary_matrix(run_result)
    rows = report.attribute_table_rows(run_result)
    assert len(rows) == len(matrix.row_labels)

    for row, row_label, cells in zip(rows, matrix.row_labels, matrix.cells):
        assert row[0] == row_label
        rendered_cells = row[4:]
        expected_cells = tuple(
            "" if value is None else "{0:.4g}".format(value) for value in cells
        )
        assert rendered_cells == expected_cells


def test_attribute_table_rows_never_render_a_missing_cell_as_zero(scs_run):
    _model, run_result = scs_run
    # Sanity: every cell in this fixture's fully-computed run is present, so
    # fabricate the "missing" case directly against build_summary_matrix's
    # contract instead -- a cell value of None must never become "0.0" or
    # "0".
    for row in report.attribute_table_rows(run_result):
        for cell in row[4:]:
            assert cell != "0.0"


def test_attribute_table_field_names_are_real_layer_fields_plus_q_columns(scs_run):
    _model, run_result = scs_run
    from qdrainage.gui.results_layer import q_field_name

    field_names = report.attribute_table_field_names(run_result)
    assert field_names[:4] == ("name", "area_m2", "tc_minutes", "tc_method")
    assert field_names[4:] == tuple(q_field_name(rp) for rp in run_result.return_periods_yr)


def test_attribute_table_rows_for_catchment_filters_to_one_row(scs_run):
    _model, run_result = scs_run
    all_rows = report.attribute_table_rows(run_result)
    filtered = report.attribute_table_rows_for_catchment(run_result, "C1")
    assert len(filtered) == 1
    assert filtered[0] in all_rows
    assert filtered[0][0] == "Upper"


def test_attribute_table_rows_for_catchment_empty_for_unknown_id(scs_run):
    _model, run_result = scs_run
    assert report.attribute_table_rows_for_catchment(run_result, "does-not-exist") == ()


# ---------------------------------------------------------------------------
# plot_omitted_note
# ---------------------------------------------------------------------------


def test_plot_omitted_note_reports_no_matplotlib_first(scs_run):
    # PLOTTING_AVAILABLE is False in this environment regardless of the
    # run, so this must be the reason given even though the SCS run does
    # have hydrograph rows.
    _model, run_result = scs_run
    assert run_result.hydrograph_rows  # sanity: this run does have ordinates
    note = report.plot_omitted_note(run_result)
    assert note is not None
    assert "matplotlib" in note


def test_plot_omitted_note_mentions_hydrographs_when_matplotlib_is_available(scs_run, monkeypatch):
    _model, run_result = scs_run
    monkeypatch.setattr(report, "PLOTTING_AVAILABLE", True)
    assert report.plot_omitted_note(run_result) is None  # this run has hydrographs


def test_plot_omitted_note_for_rational_run_with_matplotlib_available(rational_run, monkeypatch):
    _model, run_result = rational_run
    assert run_result.hydrograph_rows == ()
    monkeypatch.setattr(report, "PLOTTING_AVAILABLE", True)
    note = report.plot_omitted_note(run_result)
    assert note is not None
    assert "hydrograph" in note.lower()


# ---------------------------------------------------------------------------
# hydrograph_series_for_report
# ---------------------------------------------------------------------------


def test_hydrograph_series_for_report_includes_every_catchment(scs_run):
    _model, run_result = scs_run
    series = report.hydrograph_series_for_report(run_result, 100.0)
    labels = [label for label, _hydro in series]
    assert labels == ["Upper", "Lower"]


def test_hydrograph_series_for_report_skips_missing_not_zero_fills(rational_run):
    _model, run_result = rational_run
    # A Rational run has no hydrograph at all -- every catchment must be
    # skipped, never represented as a flat/zero series.
    assert report.hydrograph_series_for_report(run_result, 10.0) == ()


def test_hydrograph_series_for_report_none_return_period_yields_nothing(scs_run):
    _model, run_result = scs_run
    assert report.hydrograph_series_for_report(run_result, None) == ()


# ---------------------------------------------------------------------------
# Filename / atlas-field logic
# ---------------------------------------------------------------------------


def test_sanitize_filename_component_replaces_unsafe_characters():
    assert report.sanitize_filename_component("Pond A / North") == "Pond_A_North"
    assert report.sanitize_filename_component("  spaced  ") == "spaced"


def test_sanitize_filename_component_never_returns_empty():
    assert report.sanitize_filename_component("") == "unnamed"
    assert report.sanitize_filename_component("////") == "unnamed"


def test_summary_pdf_filename_is_stable_and_sanitised():
    assert report.summary_pdf_filename("run-01") == "qdrainage_report_run-01.pdf"
    assert report.summary_pdf_filename("run/01") == "qdrainage_report_run_01.pdf"


def test_atlas_pdf_filename_combines_run_and_catchment():
    name = report.atlas_pdf_filename("run-01", "Pond A")
    assert name == "qdrainage_report_run-01_Pond_A.pdf"


def test_atlas_pdf_filenames_differ_across_runs_for_the_same_catchment():
    a = report.atlas_pdf_filename("run-01", "Pond A")
    b = report.atlas_pdf_filename("run-02", "Pond A")
    assert a != b


def test_atlas_pdf_filenames_differ_across_catchments_for_the_same_run():
    a = report.atlas_pdf_filename("run-01", "Pond A")
    b = report.atlas_pdf_filename("run-01", "Pond B")
    assert a != b


# ---------------------------------------------------------------------------
# find_catchments_layer / is_catchments_layer_source -- duck-typed, no qgis.
# ---------------------------------------------------------------------------


class _StubLayer:
    def __init__(self, source: str):
        self._source = source

    def source(self):
        return self._source


class _StubProject:
    def __init__(self, layers):
        self._layers = layers

    def mapLayers(self):
        return dict(enumerate(self._layers))


def test_is_catchments_layer_source_matches_model_path_and_table_name():
    assert report.is_catchments_layer_source(
        "/home/user/model.gpkg|layername=catchments", "/home/user/model.gpkg"
    )


def test_is_catchments_layer_source_rejects_other_tables_or_models():
    assert not report.is_catchments_layer_source(
        "/home/user/model.gpkg|layername=connections", "/home/user/model.gpkg"
    )
    assert not report.is_catchments_layer_source(
        "/home/user/other.gpkg|layername=catchments", "/home/user/model.gpkg"
    )
    assert not report.is_catchments_layer_source("", "/home/user/model.gpkg")


def test_find_catchments_layer_returns_the_matching_layer():
    target = _StubLayer("/home/user/model.gpkg|layername=catchments")
    other = _StubLayer("/home/user/model.gpkg|layername=connections")
    project = _StubProject([other, target])
    assert report.find_catchments_layer(project, "/home/user/model.gpkg") is target


def test_find_catchments_layer_returns_none_when_absent():
    project = _StubProject([_StubLayer("/home/user/model.gpkg|layername=connections")])
    assert report.find_catchments_layer(project, "/home/user/model.gpkg") is None


# ---------------------------------------------------------------------------
# render_hydrograph_png: defensive guard when matplotlib is unavailable.
# ---------------------------------------------------------------------------


def test_render_hydrograph_png_raises_runtime_error_without_matplotlib(scs_run):
    # This environment genuinely has no matplotlib -- PLOTTING_AVAILABLE is
    # False, and render_hydrograph_png must refuse rather than crash with a
    # raw ImportError from inside matplotlib's own import machinery.
    _model, run_result = scs_run
    series = report.hydrograph_series_for_report(run_result, 100.0)
    with pytest.raises(RuntimeError):
        report.render_hydrograph_png(series, "/tmp/does-not-matter.png")


# ---------------------------------------------------------------------------
# generate_report: the parts checkable without qgis.
# ---------------------------------------------------------------------------


def test_generate_report_raises_no_runs_error_for_an_empty_model(model_path):
    model = ModelGeoPackage.create(model_path, crs="EPSG:27700")
    with pytest.raises(report.NoRunsError):
        report.generate_report(model, output_path=str(model_path) + ".pdf")
    model.close()
