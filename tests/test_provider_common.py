"""Tests for :mod:`qdrainage.provider.common`.

Only :func:`crs_block_message` is exercised here -- the pure, boolean-driven
half of the hard CRS block. It takes no QGIS object at all, so this test
genuinely runs in this repository's bare-interpreter environment (no QGIS
installed). :func:`~qdrainage.provider.common.require_projected_crs`, the
QGIS-facing half that calls this function with a real
``QgsCoordinateReferenceSystem``, cannot be exercised here and is not stubbed
out to pretend otherwise -- see ``tests/integration/`` for where a real QGIS
install would cover it.
"""

from __future__ import annotations

from qdrainage.provider.common import crs_block_message


def test_projected_crs_is_not_blocked():
    assert crs_block_message("Catchments", is_geographic=False) is None


def test_geographic_crs_is_blocked():
    message = crs_block_message("Catchments", is_geographic=True)
    assert message is not None


def test_geographic_crs_message_names_the_layer():
    message = crs_block_message("My Catchment Layer", is_geographic=True)
    assert "My Catchment Layer" in message


def test_geographic_crs_message_explains_why():
    message = crs_block_message("Catchments", is_geographic=True)
    assert "degrees" in message.lower()
    assert "area" in message.lower()


def test_geographic_crs_message_suggests_reprojecting():
    message = crs_block_message("Catchments", is_geographic=True)
    assert "reproject" in message.lower()


def test_message_differs_for_different_layer_names():
    a = crs_block_message("Layer A", is_geographic=True)
    b = crs_block_message("Layer B", is_geographic=True)
    assert a != b
    assert "Layer A" in a
    assert "Layer B" in b
