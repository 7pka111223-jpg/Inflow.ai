"""Unit tests for `suds_plugin.core.utils.errors`.

These tests verify the exception hierarchy is correctly laid out so
that callers can catch a base class and route everything correctly.
"""

from __future__ import annotations

import pytest

from suds_plugin.core.utils import errors as E


@pytest.mark.parametrize(
    ("child", "parent"),
    [
        (E.DemSizeError, E.DemError),
        (E.DemCrsError, E.DemError),
        (E.DemError, E.SuDSError),
        (E.DssReadError, E.RainfallError),
        (E.RainfallError, E.SuDSError),
        (E.SwmmBinaryError, E.SwmmError),
        (E.SwmmRunError, E.SwmmError),
        (E.SwmmParseError, E.SwmmError),
        (E.SwmmError, E.SuDSError),
        (E.CatchmentError, E.SuDSError),
        (E.ComplianceError, E.SuDSError),
        (E.ConfigError, E.SuDSError),
    ],
)
def test_exception_hierarchy(child: type[Exception], parent: type[Exception]) -> None:
    """Every plugin exception descends from SuDSError, with the right parents."""
    assert issubclass(child, parent)
    assert issubclass(child, E.SuDSError)
    assert issubclass(E.SuDSError, Exception)


def test_can_catch_all_with_base() -> None:
    """A bare `except SuDSError` clause must catch any plugin exception."""
    specific_exceptions = [
        E.ConfigError,
        E.DemError,
        E.DemSizeError,
        E.DemCrsError,
        E.CatchmentError,
        E.RainfallError,
        E.DssReadError,
        E.SwmmError,
        E.SwmmBinaryError,
        E.SwmmRunError,
        E.SwmmParseError,
        E.ComplianceError,
    ]
    for exc_class in specific_exceptions:
        with pytest.raises(E.SuDSError):
            raise exc_class("test raise")


def test_exception_message_preserved() -> None:
    """The error message should survive hierarchical construction."""
    msg = "DEM too large for in-memory processing"
    try:
        raise E.DemSizeError(msg)
    except E.SuDSError as exc:
        assert str(exc) == msg


def test_swmm_binary_error_caught_as_swmm_error() -> None:
    """`SwmmBinaryError` should be caught by either `SwmmError` or its base."""
    with pytest.raises(E.SwmmError):
        raise E.SwmmBinaryError("missing binary")
    with pytest.raises(E.SuDSError):
        raise E.SwmmBinaryError("missing binary")


def test_dss_read_error_caught_as_rainfall_error() -> None:
    """DSS errors should bubble as RainfallError too — the catch site cares."""
    with pytest.raises(E.RainfallError):
        raise E.DssReadError("invalid DSS file")


def test_all_exceptions_in_public_api() -> None:
    """Everything exported under `__all__` is a real SuDSError subclass."""
    for name in E.__all__:
        obj = getattr(E, name)
        assert isinstance(obj, type), f"{name} is not a class"
        if not name.endswith("Error"):
            continue
        assert issubclass(obj, E.SuDSError), f"{name} isn't a SuDSError"
