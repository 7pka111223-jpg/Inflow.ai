"""Tests for :mod:`qdrainage.gui.lookup` -- CN/C CSV loading and
area-weighted assignment -- plus the ``catchments.cn_note`` /
``runoff_coefficient_note`` write path in :mod:`qdrainage.model.gpkg`.

No QGIS, no Qt: every test here exercises plain Python arithmetic (via
:mod:`qdrainage.gui.geometry`'s polygon clipping) and the standard-library
:mod:`sqlite3`-backed model layer, against hand-checked expected values.
"""

from __future__ import annotations

import sqlite3

import pytest

from qdrainage.gui.geometry import polygon_area
from qdrainage.gui.lookup import (
    C_TABLE_FILENAME,
    CN_TABLE_FILENAME,
    MANUAL_ENTRY_NOTE,
    LookupTableError,
    OverlayPolygon,
    area_weighted_c,
    area_weighted_cn,
    default_c_table_path,
    default_cn_table_path,
    load_c_table,
    load_cn_table,
    lookup_tables_about_text,
    manual_entry_note,
)
from qdrainage.hydrology.catchment import Catchment
from qdrainage.model.gpkg import CURRENT_SCHEMA_VERSION, ModelGeoPackage

# ---------------------------------------------------------------------------
# Shipped CSV loading
# ---------------------------------------------------------------------------


def test_load_cn_table_loads_shipped_csv_and_covers_all_four_soil_groups():
    table = load_cn_table()
    soil_groups = {key[1] for key in table}
    assert soil_groups == {"A", "B", "C", "D"}
    # A land use every reproduction of TR-55 Table 2-2a agrees on: impervious
    # surfaces are CN 98 in every hydrologic soil group.
    impervious_rows = {
        key: value
        for key, value in table.items()
        if key[0].startswith("Impervious areas")
    }
    assert len(impervious_rows) == 4
    assert set(impervious_rows.values()) == {98.0}


def test_load_cn_table_default_path_is_the_shipped_resource():
    assert default_cn_table_path().endswith(CN_TABLE_FILENAME)
    table = load_cn_table(default_cn_table_path())
    assert load_cn_table() == table


def test_load_c_table_loads_shipped_csv():
    table = load_c_table()
    assert table["Roofs"] == pytest.approx(0.90)
    assert all(0.0 <= value <= 1.0 for value in table.values())


def test_load_c_table_default_path_is_the_shipped_resource():
    assert default_c_table_path().endswith(C_TABLE_FILENAME)


def _header_text(path):
    """Every leading '#' comment line, un-wrapped into one whitespace-joined
    string so a phrase that happens to wrap across two lines in the CSV can
    still be matched as a contiguous substring."""
    with open(path, "r", encoding="utf-8") as handle:
        comment_lines = [line[1:].strip() for line in handle if line.startswith("#")]
    return " ".join(comment_lines)


def test_cn_tr55_csv_header_cites_tr55_precisely():
    header_text = _header_text(default_cn_table_path())
    assert "TR-55" in header_text
    assert "Table 2-2a" in header_text
    assert "1986" in header_text
    assert "TRANSCRIBED" in header_text


def test_c_values_csv_header_says_indicative_and_points_to_local_standard():
    header_text = _header_text(default_c_table_path())
    assert "indicative" in header_text.lower()
    assert "not" in header_text.lower() and "single" in header_text.lower()
    assert "local drainage standard" in header_text


# ---------------------------------------------------------------------------
# CSV loading: tolerant of user edits, and honest about malformed input
# ---------------------------------------------------------------------------


def test_load_c_table_tolerates_a_user_added_row_with_no_code_change(tmp_path):
    path = tmp_path / "c_values_custom.csv"
    path.write_text(
        "land_use,runoff_coefficient\n"
        "Roofs,0.90\n"
        "Permeable paving,0.30\n",  # not in the shipped file
        encoding="utf-8",
    )
    table = load_c_table(str(path))
    assert table["Permeable paving"] == pytest.approx(0.30)
    assert table["Roofs"] == pytest.approx(0.90)


def test_load_cn_table_tolerates_a_subset_of_soil_groups(tmp_path):
    path = tmp_path / "cn_custom.csv"
    path.write_text(
        "land_use,hydrologic_soil_group,curve_number\n"
        "Custom land use,A,50\n"
        "Custom land use,B,65\n",
        encoding="utf-8",
    )
    table = load_cn_table(str(path))
    assert table == {("Custom land use", "A"): 50.0, ("Custom land use", "B"): 65.0}


def test_load_c_table_missing_required_column_raises(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("land_use,c\nRoofs,0.9\n", encoding="utf-8")
    with pytest.raises(LookupTableError):
        load_c_table(str(path))


def test_load_c_table_out_of_range_value_raises(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text("land_use,runoff_coefficient\nRoofs,1.5\n", encoding="utf-8")
    with pytest.raises(LookupTableError):
        load_c_table(str(path))


def test_load_cn_table_invalid_soil_group_raises(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text(
        "land_use,hydrologic_soil_group,curve_number\nRoofs,Z,98\n", encoding="utf-8"
    )
    with pytest.raises(LookupTableError):
        load_cn_table(str(path))


def test_load_cn_table_conflicting_duplicate_raises(tmp_path):
    path = tmp_path / "bad.csv"
    path.write_text(
        "land_use,hydrologic_soil_group,curve_number\n"
        "Roofs,A,98\n"
        "Roofs,A,50\n",
        encoding="utf-8",
    )
    with pytest.raises(LookupTableError):
        load_cn_table(str(path))


def test_load_c_table_missing_file_raises():
    with pytest.raises(LookupTableError):
        load_c_table("/no/such/file/here.csv")


# ---------------------------------------------------------------------------
# area_weighted_c: two-polygon landuse layer, hand-computed
# ---------------------------------------------------------------------------


def _rect(x0, y0, x1, y1):
    return [(x0, y0), (x1, y0), (x1, y1), (x0, y1)]


def test_area_weighted_c_two_polygons_fully_covering_hand_computed():
    # Catchment: 20m x 10m rectangle, area 200 m2.
    catchment = _rect(0.0, 0.0, 20.0, 10.0)
    # Split exactly down the middle: two 10x10 squares, area 100 m2 each.
    roofs = OverlayPolygon(ring=_rect(0.0, 0.0, 10.0, 10.0), attributes={"land_use": "Roofs"})
    asphalt = OverlayPolygon(
        ring=_rect(10.0, 0.0, 20.0, 10.0), attributes={"land_use": "Asphalt pavement"}
    )
    c_table = {"Roofs": 0.90, "Asphalt pavement": 0.85}

    result = area_weighted_c(catchment, [roofs, asphalt], c_table, source_layer_name="landuse")

    # By hand: (100*0.90 + 100*0.85) / 200 = 0.875
    assert result.value == pytest.approx(0.875)
    assert result.catchment_area_m2 == pytest.approx(200.0)
    assert result.covered_area_m2 == pytest.approx(200.0)
    assert result.covered_fraction == pytest.approx(1.0)
    assert result.is_fully_covered is True
    assert len(result.fragments) == 2
    assert "landuse" in result.note
    assert "NOT covered" not in result.note


def test_area_weighted_c_two_polygons_uneven_split_hand_computed():
    # Catchment: 10m x 10m square, area 100 m2.
    catchment = _rect(0.0, 0.0, 10.0, 10.0)
    # 60% roofs (60 m2), 40% grass (40 m2).
    roofs = OverlayPolygon(ring=_rect(0.0, 0.0, 6.0, 10.0), attributes={"land_use": "Roofs"})
    grass = OverlayPolygon(
        ring=_rect(6.0, 0.0, 10.0, 10.0),
        attributes={"land_use": "Grass, flat slope (0-2%)"},
    )
    c_table = {"Roofs": 0.90, "Grass, flat slope (0-2%)": 0.10}

    result = area_weighted_c(catchment, [roofs, grass], c_table)

    # By hand: (60*0.90 + 40*0.10) / 100 = (54 + 4) / 100 = 0.58
    assert result.value == pytest.approx(0.58)
    assert result.covered_fraction == pytest.approx(1.0)


# ---------------------------------------------------------------------------
# area_weighted_cn: two-dimensional (land use x hydrologic soil group)
# ---------------------------------------------------------------------------


def test_area_weighted_cn_two_polygons_hand_computed():
    catchment = _rect(0.0, 0.0, 10.0, 10.0)  # 100 m2
    residential = OverlayPolygon(
        ring=_rect(0.0, 0.0, 4.0, 10.0),  # 40 m2
        attributes={"land_use": "Residential", "hydrologic_soil_group": "B"},
    )
    open_space = OverlayPolygon(
        ring=_rect(4.0, 0.0, 10.0, 10.0),  # 60 m2
        attributes={"land_use": "Open space", "hydrologic_soil_group": "b"},  # lower-case
    )
    cn_table = {
        ("Residential", "B"): 75.0,
        ("Open space", "B"): 61.0,
    }

    result = area_weighted_cn(catchment, [residential, open_space], cn_table, source_layer_name="landuse+soil")

    # By hand: (40*75 + 60*61) / 100 = (3000 + 3660) / 100 = 66.6
    assert result.value == pytest.approx(66.6)
    assert result.covered_fraction == pytest.approx(1.0)
    assert {fragment.key for fragment in result.fragments} == {
        ("Residential", "B"),
        ("Open space", "B"),
    }


def test_area_weighted_cn_unmatched_land_use_soil_group_raises():
    catchment = _rect(0.0, 0.0, 10.0, 10.0)
    overlay = OverlayPolygon(
        ring=_rect(0.0, 0.0, 10.0, 10.0),
        attributes={"land_use": "Nonexistent", "hydrologic_soil_group": "A"},
    )
    with pytest.raises(LookupTableError):
        area_weighted_cn(catchment, [overlay], {("Residential", "A"): 61.0})


# ---------------------------------------------------------------------------
# The uncovered-gap rule -- the "genuinely required" dangerous-failure test
# ---------------------------------------------------------------------------


def test_partial_coverage_reports_gap_rather_than_silently_weighting_covered_only():
    # Catchment: 10m x 10m square, area 100 m2.
    catchment = _rect(0.0, 0.0, 10.0, 10.0)
    # Landuse layer only covers the left 60% (60 m2); the right 40% (40 m2)
    # has no polygon at all.
    roofs = OverlayPolygon(ring=_rect(0.0, 0.0, 6.0, 10.0), attributes={"land_use": "Roofs"})
    c_table = {"Roofs": 0.90}

    result = area_weighted_c(catchment, [roofs], c_table, source_layer_name="partial-landuse")

    # The value is the weighted mean of the *covered* fragments only -- there
    # is nothing else it could sensibly be -- but the gap must be visible,
    # not silently absorbed into an implicit "100% covered" value.
    assert result.value == pytest.approx(0.90)
    assert result.catchment_area_m2 == pytest.approx(100.0)
    assert result.covered_area_m2 == pytest.approx(60.0)
    assert result.covered_fraction == pytest.approx(0.6)
    assert result.is_fully_covered is False

    # The dangerous failure this test guards against: a caller that only
    # looks at `.value` and the note must still be told the catchment was
    # not fully covered.
    assert "40.0%" in result.note
    assert "NOT covered" in result.note
    assert "partial-landuse" in result.note


def test_fully_covered_and_partially_covered_results_are_distinguishable():
    catchment = _rect(0.0, 0.0, 10.0, 10.0)
    c_table = {"Roofs": 0.90}

    full = area_weighted_c(
        catchment,
        [OverlayPolygon(ring=_rect(0.0, 0.0, 10.0, 10.0), attributes={"land_use": "Roofs"})],
        c_table,
    )
    partial = area_weighted_c(
        catchment,
        [OverlayPolygon(ring=_rect(0.0, 0.0, 6.0, 10.0), attributes={"land_use": "Roofs"})],
        c_table,
    )

    # Same land use, same C value, but coverage must not be conflated.
    assert full.value == pytest.approx(partial.value)
    assert full.covered_fraction != partial.covered_fraction
    assert full.is_fully_covered is True
    assert partial.is_fully_covered is False
    assert full.note != partial.note


def test_no_overlap_at_all_raises_rather_than_returning_a_misleading_value():
    catchment = _rect(0.0, 0.0, 10.0, 10.0)
    elsewhere = OverlayPolygon(
        ring=_rect(1000.0, 1000.0, 1010.0, 1010.0), attributes={"land_use": "Roofs"}
    )
    with pytest.raises(LookupTableError):
        area_weighted_c(catchment, [elsewhere], {"Roofs": 0.90})


def test_area_weighted_c_degenerate_catchment_raises():
    with pytest.raises(LookupTableError):
        area_weighted_c([(0.0, 0.0), (1.0, 1.0)], [], {"Roofs": 0.90})


# ---------------------------------------------------------------------------
# Manual entry
# ---------------------------------------------------------------------------


def test_manual_entry_note_names_the_value():
    note = manual_entry_note(0.75, label="C-01")
    assert "C-01" in note
    assert "0.75" in note
    assert "Manually entered" in note
    assert note != MANUAL_ENTRY_NOTE  # the parameterised form is more specific


def test_manual_entry_note_without_label():
    note = manual_entry_note(85.0)
    assert note.startswith("Manually entered value")


# ---------------------------------------------------------------------------
# About-dialog text
# ---------------------------------------------------------------------------


def test_about_text_names_both_tables_as_user_inputs():
    text = lookup_tables_about_text()
    assert "user-verifiable inputs" in text
    assert "cn_tr55.csv" in text
    assert "c_values.csv" in text
    assert "CIRIA C753" in text
    assert "not software outputs" in text


# ---------------------------------------------------------------------------
# ModelGeoPackage: write_cn_assignment / write_c_assignment
# ---------------------------------------------------------------------------


@pytest.fixture
def gpkg_path(tmp_path):
    return str(tmp_path / "model.gpkg")


@pytest.fixture
def model(gpkg_path):
    m = ModelGeoPackage.create(gpkg_path, crs="EPSG:27700")
    yield m
    m.close()


def _square_ring():
    return ((0.0, 0.0), (100.0, 0.0), (100.0, 100.0), (0.0, 100.0), (0.0, 0.0))


def test_write_cn_assignment_round_trips_value_and_note(model):
    catchment = Catchment(id="C-01", name="test", area_m2=10_000.0)
    model.write_catchment(catchment, (_square_ring(),))

    note = "Area-weighted CN from 'landuse': 100.0% covered."
    model.write_cn_assignment("C-01", 78.5, note)

    read_back, _rings = model.read_catchment("C-01")
    assert read_back.cn == pytest.approx(78.5)
    assert read_back.cn_note == note
    assert read_back.name == "test"  # untouched


def test_write_c_assignment_round_trips_value_and_note(model):
    catchment = Catchment(id="C-01", name="test", area_m2=10_000.0)
    model.write_catchment(catchment, (_square_ring(),))

    note = manual_entry_note(0.65)
    model.write_c_assignment("C-01", 0.65, note)

    read_back, _rings = model.read_catchment("C-01")
    assert read_back.runoff_coefficient == pytest.approx(0.65)
    assert read_back.runoff_coefficient_note == note


def test_write_cn_assignment_unknown_id_raises_key_error(model):
    with pytest.raises(KeyError):
        model.write_cn_assignment("nope", 80.0, "note")


def test_write_c_assignment_unknown_id_raises_key_error(model):
    with pytest.raises(KeyError):
        model.write_c_assignment("nope", 0.5, "note")


def test_catchment_cn_note_and_c_note_round_trip_via_write_catchment(model):
    catchment = Catchment(
        id="C-01",
        name="test",
        area_m2=10_000.0,
        cn=82.0,
        cn_note="Area-weighted from 'landuse' (100.0% covered).",
        runoff_coefficient=0.6,
        runoff_coefficient_note=MANUAL_ENTRY_NOTE,
    )
    model.write_catchment(catchment, (_square_ring(),))
    read_back, _rings = model.read_catchment("C-01")
    assert read_back == catchment


# ---------------------------------------------------------------------------
# Schema migration: a real schema-2 file (no cn_note/runoff_coefficient_note
# columns) opens, migrates to schema 3, and the new columns are usable.
# ---------------------------------------------------------------------------


def test_schema_2_file_migrates_to_schema_3_and_gains_note_columns(gpkg_path):
    # Build a genuine schema-3 file, then mechanically revert it to the
    # schema-2 shape (drop the two new columns, roll schema_version back)
    # so ModelGeoPackage.open exercises the real registered 2 -> 3
    # migration, not a synthetic stand-in.
    ModelGeoPackage.create(gpkg_path, crs="EPSG:27700").close()

    conn = sqlite3.connect(gpkg_path)
    conn.execute("ALTER TABLE catchments DROP COLUMN cn_note")
    conn.execute("ALTER TABLE catchments DROP COLUMN runoff_coefficient_note")
    # design_events (task 5.1's 3 -> 4 migration) does not exist yet either
    # at schema 2 -- drop it and its gpkg_contents registration so the real
    # 3 -> 4 migration has something to do when this file is re-opened.
    conn.execute("DROP TABLE design_events")
    conn.execute("DELETE FROM gpkg_contents WHERE table_name = 'design_events'")
    # Same for catchment_results (task 5.6's 4 -> 5 migration).
    conn.execute("DROP TABLE catchment_results")
    conn.execute("DELETE FROM gpkg_contents WHERE table_name = 'catchment_results'")
    conn.execute("UPDATE meta SET schema_version = 2 WHERE id = 1")
    conn.commit()
    columns_before = {row[1] for row in conn.execute("PRAGMA table_info(catchments)")}
    conn.close()
    assert "cn_note" not in columns_before
    assert "runoff_coefficient_note" not in columns_before

    model = ModelGeoPackage.open(gpkg_path)
    try:
        assert model.read_meta()["schema_version"] == CURRENT_SCHEMA_VERSION
        catchment = Catchment(id="C-01", name="migrated", area_m2=5_000.0)
        model.write_catchment(catchment, (_square_ring(),))
        model.write_cn_assignment("C-01", 70.0, "note after migration")
        read_back, _rings = model.read_catchment("C-01")
        assert read_back.cn == pytest.approx(70.0)
        assert read_back.cn_note == "note after migration"
    finally:
        model.close()


# ---------------------------------------------------------------------------
# Sanity: the two synthetic squares used above really do have the areas the
# hand computations assume (guards against a typo in the fixtures themselves).
# ---------------------------------------------------------------------------


def test_fixture_rectangles_have_the_areas_the_hand_computations_assume():
    assert polygon_area(_rect(0.0, 0.0, 20.0, 10.0)) == pytest.approx(200.0)
    assert polygon_area(_rect(0.0, 0.0, 10.0, 10.0)) == pytest.approx(100.0)
    assert polygon_area(_rect(0.0, 0.0, 6.0, 10.0)) == pytest.approx(60.0)
