"""Tests for :mod:`qdrainage.hydrology.catchment`.

These are structural/data-shape tests, not numerical worked examples -- there
is no formula here to cite, per the task notes for this module.
"""

from __future__ import annotations

import pytest

from qdrainage.hydrology import Catchment, Point2D
from qdrainage.hydrology.errors import InsufficientDataError, InvalidParameterError

# ---------------------------------------------------------------------------
# area_ha / area_km2
# ---------------------------------------------------------------------------


def test_area_ha_converts_from_square_metres():
    catchment = Catchment(id="C1", name="test", area_m2=50_000.0)
    assert catchment.area_ha == pytest.approx(5.0)


def test_area_km2_converts_from_square_metres():
    catchment = Catchment(id="C1", name="test", area_m2=2_500_000.0)
    assert catchment.area_km2 == pytest.approx(2.5)


def test_area_conversions_are_consistent_with_each_other():
    catchment = Catchment(id="C1", name="test", area_m2=1_234_567.0)
    # 1 km2 = 100 ha, exactly, regardless of the m2 value chosen.
    assert catchment.area_km2 * 100.0 == pytest.approx(catchment.area_ha)


# ---------------------------------------------------------------------------
# Point2D
# ---------------------------------------------------------------------------


def test_point2d_is_a_plain_immutable_coordinate_pair():
    point = Point2D(x=123.4, y=567.8)
    assert point.x == 123.4
    assert point.y == 567.8
    with pytest.raises(Exception):
        point.x = 0.0  # frozen dataclass


# ---------------------------------------------------------------------------
# require()
# ---------------------------------------------------------------------------


def test_require_passes_when_every_named_field_is_set():
    catchment = Catchment(
        id="C1", name="test", area_m2=10_000.0, cn=80.0, tc_minutes=10.0
    )
    catchment.require("cn", "tc_minutes")  # must not raise


def test_require_raises_insufficient_data_error_naming_catchment_and_field():
    catchment = Catchment(id="C-03", name="test", area_m2=10_000.0)

    with pytest.raises(InsufficientDataError) as excinfo:
        catchment.require("cn")

    message = str(excinfo.value)
    assert "C-03" in message
    assert "cn" in message


def test_require_reports_the_first_missing_field_in_call_order():
    catchment = Catchment(id="C1", name="test", area_m2=10_000.0, cn=80.0)

    with pytest.raises(InsufficientDataError) as excinfo:
        catchment.require("cn", "runoff_coefficient", "tc_minutes")

    # cn is set; runoff_coefficient (the first missing one in call order)
    # should be the field named.
    assert "runoff_coefficient" in str(excinfo.value)
    assert "tc_minutes" not in str(excinfo.value)


def test_require_with_no_field_names_never_raises():
    catchment = Catchment(id="C1", name="test", area_m2=10_000.0)
    catchment.require()  # must not raise


# ---------------------------------------------------------------------------
# validate()
# ---------------------------------------------------------------------------


def _valid_catchment(**overrides) -> Catchment:
    fields = dict(
        id="C1",
        name="test",
        area_m2=10_000.0,
        runoff_coefficient=0.6,
        cn=75.0,
        mean_slope=0.02,
        path_slope=0.015,
        longest_flow_path_m=250.0,
        tc_minutes=12.0,
    )
    fields.update(overrides)
    return Catchment(**fields)


def test_validate_passes_for_a_fully_populated_valid_catchment():
    _valid_catchment().validate()  # must not raise


def test_validate_passes_when_optional_fields_are_left_none():
    Catchment(id="C1", name="test", area_m2=10_000.0).validate()  # must not raise


def test_validate_rejects_non_positive_area():
    with pytest.raises(InvalidParameterError):
        _valid_catchment(area_m2=0.0).validate()
    with pytest.raises(InvalidParameterError):
        _valid_catchment(area_m2=-5.0).validate()


@pytest.mark.parametrize("bad_value", [-0.1, 1.1])
def test_validate_rejects_runoff_coefficient_outside_0_1(bad_value):
    with pytest.raises(InvalidParameterError):
        _valid_catchment(runoff_coefficient=bad_value).validate()


@pytest.mark.parametrize("bad_value", [29.9, 100.1])
def test_validate_rejects_cn_outside_30_100(bad_value):
    with pytest.raises(InvalidParameterError):
        _valid_catchment(cn=bad_value).validate()


def test_validate_rejects_non_positive_mean_slope():
    with pytest.raises(InvalidParameterError):
        _valid_catchment(mean_slope=0.0).validate()


def test_validate_rejects_non_positive_path_slope():
    with pytest.raises(InvalidParameterError):
        _valid_catchment(path_slope=-0.01).validate()


def test_validate_rejects_non_positive_longest_flow_path():
    with pytest.raises(InvalidParameterError):
        _valid_catchment(longest_flow_path_m=0.0).validate()


def test_validate_rejects_non_positive_tc_minutes():
    with pytest.raises(InvalidParameterError):
        _valid_catchment(tc_minutes=0.0).validate()


def test_catchment_is_mutable_by_design():
    catchment = Catchment(id="C1", name="test", area_m2=10_000.0)
    catchment.cn = 80.0  # must not raise -- Catchment is a plain mutable dataclass
    assert catchment.cn == 80.0
