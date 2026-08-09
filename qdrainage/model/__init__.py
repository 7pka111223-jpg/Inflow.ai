"""QDrainage model: the single-file GeoPackage a QDrainage project lives in.

This package holds everything that reads and writes the model GeoPackage. It
imports **no QGIS, no Qt and no Processing** -- enforced by
``tests/test_no_qgis_imports.py`` -- and depends on nothing beyond the Python
standard library and :mod:`qdrainage.hydrology`, so it runs and is tested in a
bare Python interpreter, the same rule :mod:`qdrainage.hydrology` follows.

See ``qdrainage/model/gpkg.py`` for the schema, the migration framework and
the geometry codec.
"""

from __future__ import annotations

from .gpkg import (
    ATTRIBUTE_TABLES,
    CURRENT_SCHEMA_VERSION,
    GPKG_APPLICATION_ID,
    GPKG_USER_VERSION,
    MIGRATIONS,
    SPATIAL_TABLES,
    ConnectionEndpointType,
    ControlType,
    Coordinate,
    GeometryError,
    MigrationError,
    ModelError,
    ModelGeoPackage,
    Ring,
    SchemaVersionError,
    apply_migrations,
    decode_geometry,
    encode_linestring,
    encode_point,
    encode_polygon,
)

__all__ = [
    "ModelError",
    "SchemaVersionError",
    "MigrationError",
    "GeometryError",
    "GPKG_APPLICATION_ID",
    "GPKG_USER_VERSION",
    "CURRENT_SCHEMA_VERSION",
    "SPATIAL_TABLES",
    "ATTRIBUTE_TABLES",
    "MIGRATIONS",
    "ConnectionEndpointType",
    "ControlType",
    "Coordinate",
    "Ring",
    "encode_point",
    "encode_linestring",
    "encode_polygon",
    "decode_geometry",
    "apply_migrations",
    "ModelGeoPackage",
]
