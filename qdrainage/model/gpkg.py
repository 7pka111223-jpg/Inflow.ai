"""The model GeoPackage: creation, migration and row-level access.

A QDrainage model lives in a single ``.gpkg`` file so it is inspectable in
QGIS, editable, versionable and shareable. This module owns that file end to
end: it lays down the OGC GeoPackage container tables
(``gpkg_spatial_ref_sys``, ``gpkg_contents``, ``gpkg_geometry_columns``), the
application tables listed below, a small binary geometry codec, and a
migration framework keyed on ``meta.schema_version``.

Application tables
-------------------

* ``meta`` -- one row: ``schema_version``, ``dem_path``, ``dem_hash``,
  ``created_at``, ``crs``.
* ``catchments`` (polygon) -- geometry-derived and user-assigned parameters,
  the plain mirror of :class:`~qdrainage.hydrology.catchment.Catchment`,
  including ``tc_by_method_json`` (schema 2, task 4.3): every Tc method's
  unclamped value, for the side-by-side comparison the results UI shows,
  alongside the single selected ``tc_minutes``/``tc_method`` pair.
* ``connections`` (line) -- ``from_type``/``from_id`` to ``to_type``/``to_id``,
  a polymorphic edge between a catchment and a stormwater control.
* ``sw_controls`` (point) -- ``control_type`` plus a depth-area table as JSON.
* ``idf_curves``, ``storm_profiles`` -- generic JSON-payload rainfall tables
  (``id``, ``name``, ``kind``, ``source``/``timestep_min``, ``data_json``);
  task 5.1 owns their detailed shape, which lives in
  :mod:`qdrainage.model.rainfall_store` rather than in this module's DDL --
  ``data_json`` stays an opaque payload here on purpose, so a new IDF or
  storm-profile representation never needs another schema migration.
* ``design_events`` (schema 4, task 5.1) -- one row per design-event
  definition: a return-period set, a duration and a **climate uplift
  multiplier**, referencing an ``idf_curves`` row by id. The uplift lives
  only here, never inside ``idf_curves.data_json`` -- see
  :mod:`qdrainage.hydrology.scenario`'s module docstring on why climate
  uplift is a first-class field and is never baked into a rainfall value.
* ``scenarios`` -- one row per
  :class:`~qdrainage.hydrology.scenario.Scenario`, its ``to_dict()`` fields as
  columns plus a stored ``fingerprint``.
* ``runs`` -- one row per :class:`~qdrainage.hydrology.results.RunResult`.
* ``hydrographs`` (long format) -- one row per
  :class:`~qdrainage.hydrology.results.HydrographRow`.
* ``catchment_results`` (schema 5, task 5.6) -- one row per
  :class:`~qdrainage.hydrology.results.CatchmentEventResult`: the scalar
  peak and every per-event assumption/derived value that
  :meth:`ModelGeoPackage.read_run_result` needs to rebuild a full
  :class:`~qdrainage.hydrology.results.RunResult` from disk, so a run
  survives closing and reopening the model, not just the current session.
  Written inside :meth:`ModelGeoPackage.persist_run`'s existing single
  transaction, alongside ``runs`` and ``hydrographs`` -- a cancelled run
  leaves none of the three behind.

Boundaries
----------

**Standard library only.** ``sqlite3``, ``json``, ``hashlib``, ``struct``,
``datetime``, ``re``. No QGIS, no Qt, no OGR/GDAL, no NumPy -- this module
must import in a bare interpreter exactly like ``qdrainage.hydrology``.
``tests/test_no_qgis_imports.py`` enforces it.

**No geometry library.** Point, LineString and Polygon are encoded by hand as
GeoPackage binary geometry (a small header wrapping a WKB payload) --
:func:`encode_point`, :func:`encode_linestring`, :func:`encode_polygon` and
:func:`decode_geometry`.

**Environment note.** This module was written and verified with
:mod:`sqlite3` alone -- the execution environment that built it has no QGIS,
GDAL/OGR or fiona. The acceptance criteria therefore check GeoPackage
*structural* conformance directly against the SQLite tables (application_id,
user_version, the three ``gpkg_*`` tables, ``gpkg_contents`` /
``gpkg_geometry_columns`` registration) rather than an ``ogrinfo`` or
``fiona`` round-trip. That external-tool round-trip is deferred to task
6.3's ``qgis/qgis:release-3_40`` Docker CI job.

**CRS.** v1 accepts only ``"EPSG:<code>"`` strings, since deriving a full WKT
definition needs a CRS library this package deliberately does not depend on.
``gpkg_spatial_ref_sys.definition`` is written as the literal ``"undefined"``
for that entry; QGIS resolves the real definition from the EPSG code when it
opens the file. The two spec-mandated rows (srs_id -1 and 0) are always
present.
"""

from __future__ import annotations

import datetime
import json
import os
import re
import sqlite3
import struct
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ..hydrology.catchment import Catchment, Point2D
from ..hydrology.hydrographs import HydrographBasis
from ..hydrology.losses import AMCCondition, IaFormulation
from ..hydrology.results import CatchmentEventResult, HydrographRow, RunResult
from ..hydrology.scenario import HydrographMethod, Scenario
from ..hydrology.tc import TcMethod

__all__ = [
    # errors
    "ModelError",
    "SchemaVersionError",
    "MigrationError",
    "GeometryError",
    "IncompleteRunError",
    # constants
    "GPKG_APPLICATION_ID",
    "GPKG_USER_VERSION",
    "CURRENT_SCHEMA_VERSION",
    "SPATIAL_TABLES",
    "ATTRIBUTE_TABLES",
    "MIGRATIONS",
    # enums
    "ConnectionEndpointType",
    "ControlType",
    # geometry codec
    "Coordinate",
    "Ring",
    "encode_point",
    "encode_linestring",
    "encode_polygon",
    "decode_geometry",
    # migration machinery
    "apply_migrations",
    # main entry point
    "ModelGeoPackage",
]

# ---------------------------------------------------------------------------
# Task 5.2 note on ATTRIBUTE_TABLES above: no schema change was needed for
# run persistence -- scenarios/runs/hydrographs (schema 4) already carry
# every column task 5.2's atomic write needs. See
# ModelGeoPackage.persist_run's docstring below for the versioned,
# never-overwritten, transactional write path.


# ---------------------------------------------------------------------------
# Errors
# ---------------------------------------------------------------------------
#
# This module lives outside qdrainage.hydrology, so its errors are not forced
# into HydrologyError's hierarchy -- a model-file problem (a corrupt
# GeoPackage, an unreadable schema version, a malformed geometry blob) is a
# different kind of failure than a hydrology calculation being asked for a
# physically invalid input. All of them derive from ModelError so a caller can
# catch one class, the same shape as HydrologyError in
# qdrainage.hydrology.errors.


class ModelError(Exception):
    """Base class for every error raised by :mod:`qdrainage.model.gpkg`."""


class SchemaVersionError(ModelError):
    """The file's ``meta.schema_version`` cannot be opened by this build.

    Raised for a version newer than :data:`CURRENT_SCHEMA_VERSION` (a newer
    QDrainage wrote this file) or for a version older than
    :data:`CURRENT_SCHEMA_VERSION` with no migration path registered to reach
    it. Never raised after partially rewriting the file -- the version check
    happens before any migration is attempted.
    """


class MigrationError(ModelError):
    """A registered migration failed to apply.

    The migration ran inside a transaction that is rolled back before this is
    raised, so the file's ``schema_version`` is left exactly as it was found.
    """


class GeometryError(ModelError):
    """A geometry blob is not valid GeoPackage binary geometry."""


class IncompleteRunError(ModelError):
    """:meth:`ModelGeoPackage.read_run_result` was asked for a run whose
    ``catchment_results`` rows do not exist.

    This happens for exactly one reason: the ``runs`` row was written by a
    build older than schema 5 (task 5.6), before ``catchment_results``
    existed, and the file was then migrated forward -- migration only adds
    the empty table, it cannot retroactively invent the scalar peaks an
    older write never recorded (see :func:`_migrate_4_to_5`). Raised rather
    than returning a silently empty :class:`~qdrainage.hydrology.results.RunResult`,
    since a reader that got an empty-but-valid result back would have no way
    to distinguish "this run genuinely computed nothing" from "this run's
    peaks were lost before this schema existed".
    """


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

GPKG_APPLICATION_ID = 0x47504B47
"""SQLite ``application_id`` mandated for a GeoPackage: the ASCII bytes
``GPKG`` read as a big-endian 32-bit integer."""

GPKG_USER_VERSION = 10300
"""SQLite ``user_version`` encoding GeoPackage version 1.3.0 as ``MMmmPP``."""

CURRENT_SCHEMA_VERSION = 5
"""The ``meta.schema_version`` this build writes and expects to open.

Version 2 (task 4.3) adds ``catchments.tc_by_method_json`` -- every Tc
method's unclamped value, for the side-by-side comparison the results UI
shows -- via the ``1 -> 2`` entry in :data:`MIGRATIONS`. A file written by
schema 1 opens and migrates automatically through
:meth:`ModelGeoPackage.open`; nothing about a schema-1 file's other columns
changes.

Version 3 (task 4.5) adds ``catchments.cn_note`` and
``catchments.runoff_coefficient_note`` -- the derivation note recorded
alongside an area-weighted (or manually typed) CN/C assignment, via the
``2 -> 3`` entry in :data:`MIGRATIONS`. See
:mod:`qdrainage.gui.lookup`.

Version 4 (task 5.1) adds the whole ``design_events`` table -- a return-period
set, a duration and a climate uplift multiplier per design event, kept
strictly separate from any ``idf_curves`` row -- via the ``3 -> 4`` entry in
:data:`MIGRATIONS`. ``idf_curves`` and ``storm_profiles`` themselves keep
their schema-1 DDL unchanged: their detailed payload shape is owned by
:mod:`qdrainage.model.rainfall_store`, which reads and writes it through the
existing generic ``data_json`` column rather than needing new columns.

Version 5 (task 5.6) adds the whole ``catchment_results`` table -- the scalar
per-(catchment, return period) peak and every other
:class:`~qdrainage.hydrology.results.CatchmentEventResult` field, so
:meth:`ModelGeoPackage.read_run_result` can rebuild a complete
:class:`~qdrainage.hydrology.results.RunResult` from disk -- via the
``4 -> 5`` entry in :data:`MIGRATIONS`. Before this, only ``hydrographs``
(long-format ordinates) was persisted per run; a Rational-method run, which
produces no hydrograph at all, left nothing durable behind. A file migrated
from an older schema has a ``runs`` row with zero matching
``catchment_results`` rows for any run written before the migration --
:meth:`ModelGeoPackage.read_run_result` raises :class:`IncompleteRunError`
for such a run rather than fabricating an empty result. Nothing about
``hydrographs``' shape or the calculations that produce a run change.
"""

_GEOMETRY_MAGIC = b"GP"

_UNDEFINED_CARTESIAN_SRS_ID = -1
_UNDEFINED_GEOGRAPHIC_SRS_ID = 0

SPATIAL_TABLES = ("catchments", "connections", "sw_controls")
"""Feature tables -- registered in ``gpkg_contents`` with
``data_type='features'`` and in ``gpkg_geometry_columns``."""

ATTRIBUTE_TABLES = (
    "meta",
    "idf_curves",
    "storm_profiles",
    "design_events",
    "scenarios",
    "runs",
    "hydrographs",
    "catchment_results",
)
"""Non-spatial tables -- registered in ``gpkg_contents`` with
``data_type='attributes'``."""


class ConnectionEndpointType:
    """String constants for ``connections.from_type`` / ``to_type``.

    Not an :class:`enum.Enum` on purpose: these values gate which of two
    tables (``catchments`` or ``sw_controls``) a polymorphic foreign key
    points into, and are used directly as SQL literals in the trigger bodies
    built by :func:`_schema_sql`.
    """

    CATCHMENT = "catchment"
    CONTROL = "control"

    ALL = (CATCHMENT, CONTROL)


from enum import Enum


class ControlType(str, Enum):
    """Stormwater control kinds recorded on ``sw_controls.control_type``.

    v1's set; task 6.1 (stormwater controls, connectivity, TR-55 storage) may
    extend it but should not remove a value already written to a file.
    """

    POND = "pond"
    SWALE = "swale"
    SOAKAWAY = "soakaway"
    TANK = "tank"
    PERMEABLE_PAVEMENT = "permeable_pavement"
    BIORETENTION = "bioretention"
    OTHER = "other"


# ---------------------------------------------------------------------------
# Small helpers
# ---------------------------------------------------------------------------


def _now_iso() -> str:
    """Current UTC time as an ISO-8601 string, matching
    :func:`qdrainage.hydrology.results.new_run_id`'s timestamp convention."""
    return (
        datetime.datetime.now(datetime.timezone.utc)
        .isoformat(timespec="seconds")
        .replace("+00:00", "Z")
    )


def _parse_epsg(crs: str) -> int:
    """Extract the numeric code from an ``"EPSG:<code>"`` string.

    Raises:
        ModelError: If ``crs`` is not in that exact form.
    """
    match = re.fullmatch(r"EPSG:(\d+)", crs.strip(), re.IGNORECASE)
    if not match:
        raise ModelError(
            "only 'EPSG:<code>' CRS strings are supported in v1, got "
            "{0!r}".format(crs)
        )
    return int(match.group(1))


def _bool_to_int(value: bool) -> int:
    return 1 if value else 0


def _int_to_bool(value: Optional[int]) -> bool:
    return bool(value)


def _bool_to_int_or_none(value: Optional[bool]) -> Optional[int]:
    """As :func:`_bool_to_int`, but ``None`` stays ``None`` -- for the
    tri-state ``Optional[bool]`` fields :class:`CatchmentEventResult` carries
    (e.g. ``amc_conversion_applied``, which is ``None`` for a Rational-method
    row rather than either ``True`` or ``False``)."""
    return None if value is None else _bool_to_int(value)


def _int_to_bool_or_none(value: Optional[int]) -> Optional[bool]:
    """Inverse of :func:`_bool_to_int_or_none`."""
    return None if value is None else bool(value)


def _tc_by_method_to_json(tc_by_method: Mapping[TcMethod, Optional[float]]) -> str:
    """Serialise :attr:`CatchmentEventResult.tc_by_method` (enum keys) to
    JSON (string keys) -- the same shape as ``catchments.tc_by_method_json``,
    which already stores this mapping by string key."""
    return json.dumps(
        {
            (key.value if isinstance(key, TcMethod) else key): value
            for key, value in tc_by_method.items()
        }
    )


def _tc_by_method_from_json(data: str) -> Dict[TcMethod, Optional[float]]:
    """Inverse of :func:`_tc_by_method_to_json`."""
    return {TcMethod(key): value for key, value in json.loads(data).items()}


# ---------------------------------------------------------------------------
# Geometry codec: GeoPackage binary geometry (a header) around WKB (the body)
# ---------------------------------------------------------------------------
#
# Header layout (little-endian throughout, per the flags byte we always
# write):
#   bytes 0-1   magic "GP"
#   byte  2     version (0)
#   byte  3     flags: bit0=1 (little-endian header fields),
#               bits1-3 = envelope indicator (0 = none, 1 = minx,maxx,miny,maxy)
#   bytes 4-7   srs_id, int32
#   [bytes 8-39 envelope, 4 doubles, only when the indicator is 1]
# followed immediately by a standard ISO WKB payload (byte-order marker,
# geometry type, coordinates) for POINT (1), LINESTRING (2) or POLYGON (3).
# Z/M and multi-part geometries are out of scope for v1 -- QDrainage only
# ever stores 2D single-part features.

Coordinate = Tuple[float, float]
Ring = Sequence[Coordinate]

_WKB_POINT = 1
_WKB_LINESTRING = 2
_WKB_POLYGON = 3

_ENVELOPE_BYTE_LENGTH = {0: 0, 1: 32, 2: 48, 3: 48, 4: 64}


def _ring_bounds(coords: Iterable[Coordinate]) -> Tuple[float, float, float, float]:
    xs = [c[0] for c in coords]
    ys = [c[1] for c in coords]
    return min(xs), max(xs), min(ys), max(ys)


def _pack_header(srs_id: int, envelope: Optional[Tuple[float, float, float, float]]) -> bytes:
    flags = 0b00000001  # little-endian header fields
    if envelope is not None:
        flags |= 0b00000010  # envelope indicator = 1
    header = bytearray()
    header += _GEOMETRY_MAGIC
    header += bytes([0])  # version
    header += bytes([flags])
    header += struct.pack("<i", srs_id)
    if envelope is not None:
        header += struct.pack("<4d", *envelope)
    return bytes(header)


def _pack_point_wkb(x: float, y: float) -> bytes:
    return struct.pack("<BIdd", 1, _WKB_POINT, x, y)


def _pack_linestring_wkb(coords: Sequence[Coordinate]) -> bytes:
    body = bytearray(struct.pack("<BII", 1, _WKB_LINESTRING, len(coords)))
    for x, y in coords:
        body += struct.pack("<dd", x, y)
    return bytes(body)


def _pack_polygon_wkb(rings: Sequence[Ring]) -> bytes:
    body = bytearray(struct.pack("<BII", 1, _WKB_POLYGON, len(rings)))
    for ring in rings:
        body += struct.pack("<I", len(ring))
        for x, y in ring:
            body += struct.pack("<dd", x, y)
    return bytes(body)


def encode_point(x: float, y: float, srs_id: int) -> bytes:
    """Encode one coordinate pair as a GeoPackage Point geometry blob."""
    return _pack_header(srs_id, None) + _pack_point_wkb(x, y)


def encode_linestring(coords: Sequence[Coordinate], srs_id: int) -> bytes:
    """Encode a vertex sequence as a GeoPackage LineString geometry blob.

    Raises:
        GeometryError: If fewer than two vertices are given.
    """
    if len(coords) < 2:
        raise GeometryError(
            "encode_linestring: a line needs at least 2 vertices, got "
            "{0}".format(len(coords))
        )
    envelope = _ring_bounds(coords)
    return _pack_header(srs_id, envelope) + _pack_linestring_wkb(coords)


def encode_polygon(rings: Sequence[Ring], srs_id: int) -> bytes:
    """Encode a ring sequence as a GeoPackage Polygon geometry blob.

    Args:
        rings: The exterior ring first, then any interior (hole) rings. Each
            ring is a sequence of ``(x, y)`` vertices; QDrainage does not
            require the closing vertex to be repeated or omitted consistently
            -- whatever is passed in is what round-trips back out.
        srs_id: The GeoPackage spatial reference id to stamp on the header.

    Raises:
        GeometryError: If ``rings`` is empty or a ring has fewer than 3
            vertices.
    """
    if not rings:
        raise GeometryError("encode_polygon: a polygon needs at least one ring")
    for ring in rings:
        if len(ring) < 3:
            raise GeometryError(
                "encode_polygon: a ring needs at least 3 vertices, got "
                "{0}".format(len(ring))
            )
    envelope = _ring_bounds(rings[0])
    return _pack_header(srs_id, envelope) + _pack_polygon_wkb(rings)


def decode_geometry(blob: bytes) -> Tuple[str, Any, int]:
    """Decode a GeoPackage binary geometry blob.

    Args:
        blob: Bytes read from a geometry column.

    Returns:
        ``(kind, value, srs_id)`` where ``kind`` is ``"POINT"``,
        ``"LINESTRING"`` or ``"POLYGON"`` and ``value`` is, respectively, an
        ``(x, y)`` tuple, a list of ``(x, y)`` tuples, or a list of rings
        (each a list of ``(x, y)`` tuples).

    Raises:
        GeometryError: If the blob is too short, the magic bytes are wrong,
            or the WKB geometry type is not one of the three v1 supports.
    """
    if len(blob) < 8 or blob[0:2] != _GEOMETRY_MAGIC:
        raise GeometryError("decode_geometry: missing GeoPackage geometry magic 'GP'")

    flags = blob[3]
    header_little_endian = bool(flags & 0b1)
    header_endian = "<" if header_little_endian else ">"
    envelope_indicator = (flags >> 1) & 0b111
    if envelope_indicator not in _ENVELOPE_BYTE_LENGTH:
        raise GeometryError(
            "decode_geometry: unrecognised envelope indicator "
            "{0}".format(envelope_indicator)
        )

    srs_id = struct.unpack_from(header_endian + "i", blob, 4)[0]
    offset = 8 + _ENVELOPE_BYTE_LENGTH[envelope_indicator]

    kind, value = _unpack_wkb(blob, offset)
    return kind, value, srs_id


def _unpack_wkb(data: bytes, offset: int) -> Tuple[str, Any]:
    byte_order = data[offset]
    endian = "<" if byte_order == 1 else ">"
    geom_type = struct.unpack_from(endian + "I", data, offset + 1)[0]
    cursor = offset + 5

    if geom_type == _WKB_POINT:
        x, y = struct.unpack_from(endian + "dd", data, cursor)
        return "POINT", (x, y)

    if geom_type == _WKB_LINESTRING:
        count = struct.unpack_from(endian + "I", data, cursor)[0]
        cursor += 4
        coords = []
        for _ in range(count):
            x, y = struct.unpack_from(endian + "dd", data, cursor)
            coords.append((x, y))
            cursor += 16
        return "LINESTRING", coords

    if geom_type == _WKB_POLYGON:
        ring_count = struct.unpack_from(endian + "I", data, cursor)[0]
        cursor += 4
        rings = []
        for _ in range(ring_count):
            vertex_count = struct.unpack_from(endian + "I", data, cursor)[0]
            cursor += 4
            ring = []
            for _ in range(vertex_count):
                x, y = struct.unpack_from(endian + "dd", data, cursor)
                ring.append((x, y))
                cursor += 16
            rings.append(ring)
        return "POLYGON", rings

    raise GeometryError(
        "decode_geometry: unsupported WKB geometry type {0} (v1 supports "
        "Point=1, LineString=2, Polygon=3)".format(geom_type)
    )


# ---------------------------------------------------------------------------
# Schema DDL
# ---------------------------------------------------------------------------


def _schema_sql(srs_id: int) -> str:
    """The full DDL for a freshly created model GeoPackage at schema v1."""
    connection_endpoint_checks = "', '".join(ConnectionEndpointType.ALL)

    trigger_bodies = []
    for column, other in (("from", "to"), ("to", "from")):
        for endpoint_type, table in (
            (ConnectionEndpointType.CATCHMENT, "catchments"),
            (ConnectionEndpointType.CONTROL, "sw_controls"),
        ):
            for verb in ("INSERT", "UPDATE"):
                trigger_bodies.append(
                    """
                    CREATE TRIGGER trg_connections_{column}_{endpoint_type}_{verb_lower}
                    BEFORE {verb} ON connections
                    WHEN NEW.{column}_type = '{endpoint_type}'
                    BEGIN
                        SELECT RAISE(ABORT, 'connections.{column}_id references a nonexistent {endpoint_type}')
                        WHERE NOT EXISTS (SELECT 1 FROM {table} WHERE id = NEW.{column}_id);
                    END;
                    """.format(
                        column=column,
                        endpoint_type=endpoint_type,
                        table=table,
                        verb=verb,
                        verb_lower=verb.lower(),
                    )
                )
    connection_triggers = "\n".join(trigger_bodies)

    return """
    -- ------------------------------------------------------------------
    -- GeoPackage container tables (OGC GeoPackage 1.3, clause 1.1.2)
    -- ------------------------------------------------------------------
    CREATE TABLE gpkg_spatial_ref_sys (
        srs_name TEXT NOT NULL,
        srs_id INTEGER NOT NULL PRIMARY KEY,
        organization TEXT NOT NULL,
        organization_coordsys_id INTEGER NOT NULL,
        definition TEXT NOT NULL,
        description TEXT
    );

    CREATE TABLE gpkg_contents (
        table_name TEXT NOT NULL PRIMARY KEY,
        data_type TEXT NOT NULL,
        identifier TEXT UNIQUE,
        description TEXT DEFAULT '',
        last_change TEXT NOT NULL,
        min_x DOUBLE,
        min_y DOUBLE,
        max_x DOUBLE,
        max_y DOUBLE,
        srs_id INTEGER,
        CONSTRAINT fk_gc_r_srs_id FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
    );

    CREATE TABLE gpkg_geometry_columns (
        table_name TEXT NOT NULL,
        column_name TEXT NOT NULL,
        geometry_type_name TEXT NOT NULL,
        srs_id INTEGER NOT NULL,
        z TINYINT NOT NULL,
        m TINYINT NOT NULL,
        CONSTRAINT pk_geom_cols PRIMARY KEY (table_name, column_name),
        CONSTRAINT uk_gc_table_name UNIQUE (table_name),
        CONSTRAINT fk_gc_tn FOREIGN KEY (table_name) REFERENCES gpkg_contents(table_name),
        CONSTRAINT fk_gc_srs FOREIGN KEY (srs_id) REFERENCES gpkg_spatial_ref_sys(srs_id)
    );

    -- ------------------------------------------------------------------
    -- meta: one singleton row
    -- ------------------------------------------------------------------
    CREATE TABLE meta (
        id INTEGER PRIMARY KEY CHECK (id = 1),
        schema_version INTEGER NOT NULL,
        dem_path TEXT,
        dem_hash TEXT,
        created_at TEXT NOT NULL,
        crs TEXT NOT NULL
    );

    -- ------------------------------------------------------------------
    -- catchments (polygon)
    -- ------------------------------------------------------------------
    CREATE TABLE catchments (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        geom BLOB NOT NULL,
        area_m2 REAL,
        perimeter_m REAL,
        centroid_x REAL,
        centroid_y REAL,
        mean_elev REAL,
        mean_slope REAL,
        longest_flow_path_m REAL,
        path_slope_1085 REAL,
        tc_minutes REAL,
        tc_method TEXT,
        tc_by_method_json TEXT,
        cn REAL,
        cn_note TEXT,
        runoff_coefficient REAL,
        runoff_coefficient_note TEXT,
        outlet_x REAL,
        outlet_y REAL,
        params_stale INTEGER NOT NULL DEFAULT 0
    );

    -- Any genuine change to catchments.geom -- whether written through
    -- ModelGeoPackage.write_catchment (a re-drawn or re-delineated polygon)
    -- or through a native edit of the catchments feature layer in QGIS
    -- (this table is a real registered GeoPackage feature table, so QGIS's
    -- own vector editing tools can write to it directly, bypassing this
    -- module entirely) -- invalidates every terrain/Tc parameter derived
    -- from the old shape. `IS NOT` on a BLOB column is a byte-for-byte
    -- comparison, so re-writing the *same* geometry (an upsert that only
    -- touches other columns, e.g. task 4.3's parameter recompute) does not
    -- spuriously mark the row stale. See task 4.3's params_stale
    -- invalidation-path enumeration (this module's docstring / the task's
    -- reporting contract) -- this trigger is one of three paths.
    CREATE TRIGGER trg_catchments_geom_edit_marks_stale
    AFTER UPDATE OF geom ON catchments
    WHEN NEW.geom IS NOT OLD.geom
    BEGIN
        UPDATE catchments SET params_stale = 1 WHERE id = NEW.id;
    END;

    -- ------------------------------------------------------------------
    -- connections (line): polymorphic edge, catchment <-> control
    -- ------------------------------------------------------------------
    CREATE TABLE connections (
        id TEXT PRIMARY KEY,
        geom BLOB NOT NULL,
        from_type TEXT NOT NULL CHECK (from_type IN ('{connection_endpoint_checks}')),
        from_id TEXT NOT NULL,
        to_type TEXT NOT NULL CHECK (to_type IN ('{connection_endpoint_checks}')),
        to_id TEXT NOT NULL
    );

    {connection_triggers}

    -- ------------------------------------------------------------------
    -- sw_controls (point)
    -- ------------------------------------------------------------------
    CREATE TABLE sw_controls (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        geom BLOB NOT NULL,
        control_type TEXT NOT NULL,
        depth_area_table_json TEXT NOT NULL DEFAULT '[]'
    );

    -- ------------------------------------------------------------------
    -- idf_curves / storm_profiles: generic JSON-payload tables
    -- ------------------------------------------------------------------
    CREATE TABLE idf_curves (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        source TEXT NOT NULL DEFAULT '',
        data_json TEXT NOT NULL
    );

    CREATE TABLE storm_profiles (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        kind TEXT NOT NULL,
        timestep_min REAL,
        data_json TEXT NOT NULL
    );

    -- ------------------------------------------------------------------
    -- design_events: return-period set + duration + climate uplift,
    -- referencing an idf_curves row. The uplift lives only here -- never
    -- in idf_curves.data_json -- see this module's docstring.
    -- ------------------------------------------------------------------
    CREATE TABLE design_events (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        idf_id TEXT NOT NULL,
        return_periods_json TEXT NOT NULL,
        duration_min REAL NOT NULL,
        climate_uplift REAL NOT NULL DEFAULT 1.0,
        created_at_utc TEXT NOT NULL DEFAULT '',
        FOREIGN KEY (idf_id) REFERENCES idf_curves(id)
    );

    -- ------------------------------------------------------------------
    -- scenarios: Scenario.to_dict() fields as columns, plus fingerprint
    -- ------------------------------------------------------------------
    CREATE TABLE scenarios (
        id TEXT PRIMARY KEY,
        name TEXT NOT NULL,
        method TEXT NOT NULL,
        tc_method TEXT NOT NULL,
        min_tc_minutes REAL NOT NULL,
        ia_formulation TEXT NOT NULL,
        amc TEXT NOT NULL,
        apply_amc_conversion INTEGER NOT NULL,
        peak_rate_factor REAL NOT NULL,
        idf_id TEXT NOT NULL,
        storm_profile_kind TEXT NOT NULL,
        peak_position REAL NOT NULL,
        user_profile_path TEXT,
        default_climate_uplift REAL NOT NULL,
        timestep_min REAL,
        timestep_fraction REAL NOT NULL,
        created_at_utc TEXT NOT NULL DEFAULT '',
        notes TEXT NOT NULL DEFAULT '',
        extras_json TEXT NOT NULL DEFAULT '{{}}',
        fingerprint TEXT NOT NULL
    );

    -- ------------------------------------------------------------------
    -- runs
    -- ------------------------------------------------------------------
    CREATE TABLE runs (
        id TEXT PRIMARY KEY,
        scenario_id TEXT NOT NULL,
        created_at TEXT NOT NULL,
        return_periods_json TEXT NOT NULL,
        idf_name TEXT NOT NULL DEFAULT '',
        warnings_json TEXT NOT NULL DEFAULT '[]',
        FOREIGN KEY (scenario_id) REFERENCES scenarios(id)
    );

    -- ------------------------------------------------------------------
    -- hydrographs (long format)
    -- ------------------------------------------------------------------
    CREATE TABLE hydrographs (
        run_id TEXT NOT NULL,
        catchment_id TEXT NOT NULL,
        return_period_yr REAL NOT NULL,
        t_seconds REAL NOT NULL,
        q_cumecs REAL NOT NULL,
        FOREIGN KEY (run_id) REFERENCES runs(id),
        UNIQUE (run_id, catchment_id, return_period_yr, t_seconds)
    );

    -- ------------------------------------------------------------------
    -- catchment_results (schema 5, task 5.6): one row per
    -- CatchmentEventResult -- the scalar peak plus every per-event
    -- assumption/derived value, so a run's peaks (not just its
    -- hydrographs) survive closing and reopening the model.
    -- ------------------------------------------------------------------
    CREATE TABLE catchment_results (
        run_id TEXT NOT NULL,
        catchment_id TEXT NOT NULL,
        catchment_name TEXT NOT NULL,
        return_period_yr REAL NOT NULL,
        duration_min REAL NOT NULL,
        method TEXT NOT NULL,
        area_m2 REAL NOT NULL,
        peak_cumecs REAL NOT NULL,
        tc_minutes REAL NOT NULL,
        tc_method TEXT NOT NULL,
        tc_raw_minutes REAL NOT NULL,
        tc_floored INTEGER NOT NULL,
        tc_by_method_json TEXT NOT NULL DEFAULT '{{}}',
        rainfall_depth_mm REAL,
        intensity_mm_per_hr REAL,
        climate_uplift REAL NOT NULL DEFAULT 1.0,
        idf_name TEXT NOT NULL DEFAULT '',
        runoff_coefficient REAL,
        curve_number_input REAL,
        curve_number_used REAL,
        ia_formulation TEXT,
        amc TEXT,
        amc_conversion_applied INTEGER,
        runoff_depth_mm REAL,
        runoff_volume_m3 REAL,
        time_to_peak_s REAL,
        timestep_s REAL,
        peak_rate_factor REAL,
        hydrograph_basis TEXT,
        hydrograph_is_approximate INTEGER NOT NULL DEFAULT 0,
        warnings_json TEXT NOT NULL DEFAULT '[]',
        FOREIGN KEY (run_id) REFERENCES runs(id),
        UNIQUE (run_id, catchment_id, return_period_yr)
    );

    -- ------------------------------------------------------------------
    -- gpkg_spatial_ref_sys: the two mandated rows plus the model's own
    -- ------------------------------------------------------------------
    INSERT INTO gpkg_spatial_ref_sys
        (srs_name, srs_id, organization, organization_coordsys_id, definition, description)
    VALUES
        ('Undefined cartesian SRS', -1, 'NONE', -1, 'undefined', 'Undefined cartesian coordinate reference system'),
        ('Undefined geographic SRS', 0, 'NONE', 0, 'undefined', 'Undefined geographic coordinate reference system');

    INSERT INTO gpkg_spatial_ref_sys
        (srs_name, srs_id, organization, organization_coordsys_id, definition, description)
    VALUES
        ('{srs_name}', {srs_id}, 'EPSG', {srs_id}, 'undefined', 'Model CRS; resolved by EPSG code');

    -- ------------------------------------------------------------------
    -- gpkg_contents / gpkg_geometry_columns registration
    -- ------------------------------------------------------------------
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change, srs_id)
    VALUES ('catchments', 'features', 'catchments', '{now}', {srs_id});
    INSERT INTO gpkg_geometry_columns (table_name, column_name, geometry_type_name, srs_id, z, m)
    VALUES ('catchments', 'geom', 'POLYGON', {srs_id}, 0, 0);

    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change, srs_id)
    VALUES ('connections', 'features', 'connections', '{now}', {srs_id});
    INSERT INTO gpkg_geometry_columns (table_name, column_name, geometry_type_name, srs_id, z, m)
    VALUES ('connections', 'geom', 'LINESTRING', {srs_id}, 0, 0);

    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change, srs_id)
    VALUES ('sw_controls', 'features', 'sw_controls', '{now}', {srs_id});
    INSERT INTO gpkg_geometry_columns (table_name, column_name, geometry_type_name, srs_id, z, m)
    VALUES ('sw_controls', 'geom', 'POINT', {srs_id}, 0, 0);

    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('meta', 'attributes', 'meta', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('idf_curves', 'attributes', 'idf_curves', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('storm_profiles', 'attributes', 'storm_profiles', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('design_events', 'attributes', 'design_events', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('scenarios', 'attributes', 'scenarios', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('runs', 'attributes', 'runs', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('hydrographs', 'attributes', 'hydrographs', '{now}');
    INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
    VALUES ('catchment_results', 'attributes', 'catchment_results', '{now}');
    """.format(
        connection_endpoint_checks=connection_endpoint_checks,
        connection_triggers=connection_triggers,
        srs_id=srs_id,
        srs_name="EPSG:{0}".format(srs_id),
        now=_now_iso(),
    )


# ---------------------------------------------------------------------------
# Migration framework
# ---------------------------------------------------------------------------

MigrationFunc = Callable[[sqlite3.Connection], None]


def _migrate_1_to_2(conn: sqlite3.Connection) -> None:
    """Schema 1 -> 2 (task 4.3): add ``catchments.tc_by_method_json``.

    A schema-1 ``catchments`` table has no ``tc_by_method_json`` column and
    no geometry-edit trigger. ``ALTER TABLE ... ADD COLUMN`` is the
    standard SQLite-safe way to widen an existing table without rebuilding
    it; the new column is nullable with no default, so every existing row
    reads back ``tc_by_method`` as ``None`` until parameters are next
    derived. The trigger is schema-neutral DDL (it does not read or write
    the new column) but is only present on a table created fresh at schema
    2 -- add it here too, so a migrated file gets the same
    geometry-edit-invalidates-parameters guarantee a freshly created one
    has.
    """
    conn.execute("ALTER TABLE catchments ADD COLUMN tc_by_method_json TEXT")
    conn.execute(
        """
        CREATE TRIGGER trg_catchments_geom_edit_marks_stale
        AFTER UPDATE OF geom ON catchments
        WHEN NEW.geom IS NOT OLD.geom
        BEGIN
            UPDATE catchments SET params_stale = 1 WHERE id = NEW.id;
        END;
        """
    )


def _migrate_2_to_3(conn: sqlite3.Connection) -> None:
    """Schema 2 -> 3 (task 4.5): add ``catchments.cn_note`` and
    ``catchments.runoff_coefficient_note``.

    Both are nullable free-text columns with no default, so every existing
    row reads back both notes as ``None`` -- an existing CN/C value that
    predates this migration simply has no recorded derivation, which is the
    honest state (its provenance genuinely was not tracked before this).
    """
    conn.execute("ALTER TABLE catchments ADD COLUMN cn_note TEXT")
    conn.execute("ALTER TABLE catchments ADD COLUMN runoff_coefficient_note TEXT")


def _migrate_3_to_4(conn: sqlite3.Connection) -> None:
    """Schema 3 -> 4 (task 5.1): add the whole ``design_events`` table.

    A schema-3 database has no ``design_events`` table at all, so this is a
    plain ``CREATE TABLE`` (unlike the two ``ALTER TABLE`` migrations above)
    plus the matching ``gpkg_contents`` registration row every attribute
    table needs -- see :func:`_schema_sql`'s identical DDL for a freshly
    created database. No existing table's rows are touched.
    """
    conn.execute(
        """
        CREATE TABLE design_events (
            id TEXT PRIMARY KEY,
            name TEXT NOT NULL,
            idf_id TEXT NOT NULL,
            return_periods_json TEXT NOT NULL,
            duration_min REAL NOT NULL,
            climate_uplift REAL NOT NULL DEFAULT 1.0,
            created_at_utc TEXT NOT NULL DEFAULT '',
            FOREIGN KEY (idf_id) REFERENCES idf_curves(id)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
        VALUES ('design_events', 'attributes', 'design_events', ?)
        """,
        (_now_iso(),),
    )


def _migrate_4_to_5(conn: sqlite3.Connection) -> None:
    """Schema 4 -> 5 (task 5.6): add the whole ``catchment_results`` table.

    A schema-4 database has no ``catchment_results`` table at all, so this
    is a plain ``CREATE TABLE`` (unlike the two ``ALTER TABLE`` migrations
    above) plus the matching ``gpkg_contents`` registration row every
    attribute table needs -- see :func:`_schema_sql`'s identical DDL for a
    freshly created database. No existing table's rows are touched.

    Any ``runs`` row already in the file predates this table, so it ends up
    with zero matching ``catchment_results`` rows after this migration --
    that run's scalar peaks were never recorded and cannot be recovered by
    a schema migration (they would have to be recomputed, which is outside
    what a migration does). :meth:`ModelGeoPackage.read_run_result` raises
    :class:`IncompleteRunError` for such a run rather than fabricating an
    empty result -- see that method's docstring.
    """
    conn.execute(
        """
        CREATE TABLE catchment_results (
            run_id TEXT NOT NULL,
            catchment_id TEXT NOT NULL,
            catchment_name TEXT NOT NULL,
            return_period_yr REAL NOT NULL,
            duration_min REAL NOT NULL,
            method TEXT NOT NULL,
            area_m2 REAL NOT NULL,
            peak_cumecs REAL NOT NULL,
            tc_minutes REAL NOT NULL,
            tc_method TEXT NOT NULL,
            tc_raw_minutes REAL NOT NULL,
            tc_floored INTEGER NOT NULL,
            tc_by_method_json TEXT NOT NULL DEFAULT '{}',
            rainfall_depth_mm REAL,
            intensity_mm_per_hr REAL,
            climate_uplift REAL NOT NULL DEFAULT 1.0,
            idf_name TEXT NOT NULL DEFAULT '',
            runoff_coefficient REAL,
            curve_number_input REAL,
            curve_number_used REAL,
            ia_formulation TEXT,
            amc TEXT,
            amc_conversion_applied INTEGER,
            runoff_depth_mm REAL,
            runoff_volume_m3 REAL,
            time_to_peak_s REAL,
            timestep_s REAL,
            peak_rate_factor REAL,
            hydrograph_basis TEXT,
            hydrograph_is_approximate INTEGER NOT NULL DEFAULT 0,
            warnings_json TEXT NOT NULL DEFAULT '[]',
            FOREIGN KEY (run_id) REFERENCES runs(id),
            UNIQUE (run_id, catchment_id, return_period_yr)
        )
        """
    )
    conn.execute(
        """
        INSERT INTO gpkg_contents (table_name, data_type, identifier, last_change)
        VALUES ('catchment_results', 'attributes', 'catchment_results', ?)
        """,
        (_now_iso(),),
    )


MIGRATIONS: Dict[int, MigrationFunc] = {
    1: _migrate_1_to_2,
    2: _migrate_2_to_3,
    3: _migrate_3_to_4,
    4: _migrate_4_to_5,
}
"""Registry of ``from_version -> migration function``.

A migration function receives an open connection whose
``meta.schema_version`` still reads ``from_version`` and must leave the
database in valid ``from_version + 1`` shape; it must not touch
``meta.schema_version`` itself -- :func:`apply_migrations` bumps it after
the function returns successfully. ``tests/test_gpkg.py`` additionally
proves the machinery itself with a synthetic ``0 -> 1`` migration registered
locally, independent of this real registry.
"""


def apply_migrations(
    conn: sqlite3.Connection,
    target_version: int,
    migrations: Mapping[int, MigrationFunc] = MIGRATIONS,
) -> int:
    """Bring a database from its current ``schema_version`` up to ``target_version``.

    Applies each migration in order inside its own transaction, bumping
    ``meta.schema_version`` only after that migration's function returns
    without raising. Idempotent when the database is already at
    ``target_version``.

    Args:
        conn: Open connection, ``PRAGMA foreign_keys`` already set.
        target_version: The schema version to reach.
        migrations: Mapping of ``from_version -> function``; defaults to the
            module registry, overridable so tests can exercise the mechanism
            without a real historical version.

    Returns:
        The schema version after migration (equal to ``target_version`` on
        success).

    Raises:
        MigrationError: If no migration is registered for the current version
            and it is still below ``target_version``, or if a migration
            function raises -- in which case its transaction is rolled back
            and ``schema_version`` is left unchanged.
    """
    version = _get_schema_version(conn)
    while version < target_version:
        migration = migrations.get(version)
        if migration is None:
            raise MigrationError(
                "apply_migrations: no migration registered to advance "
                "schema_version {0} towards {1}".format(version, target_version)
            )
        conn.execute("BEGIN")
        try:
            migration(conn)
            next_version = version + 1
            conn.execute(
                "UPDATE meta SET schema_version = ? WHERE id = 1", (next_version,)
            )
            conn.commit()
        except Exception as exc:
            conn.rollback()
            raise MigrationError(
                "apply_migrations: migration from schema_version {0} failed: "
                "{1}".format(version, exc)
            )
        version = next_version
    return version


def _get_schema_version(conn: sqlite3.Connection) -> int:
    row = conn.execute("SELECT schema_version FROM meta WHERE id = 1").fetchone()
    if row is None:
        raise ModelError("_get_schema_version: meta table has no row")
    return int(row[0])


def _validate_and_migrate(conn: sqlite3.Connection) -> None:
    """Refuse a future schema; migrate an older one up.

    Raises:
        SchemaVersionError: If the stored version is newer than this build
            understands, or older with no migration path to reach it.
    """
    version = _get_schema_version(conn)
    if version == CURRENT_SCHEMA_VERSION:
        return
    if version > CURRENT_SCHEMA_VERSION:
        raise SchemaVersionError(
            "cannot open model GeoPackage: schema_version {0} is newer than "
            "this QDrainage build supports (max {1}); upgrade QDrainage to "
            "open this file".format(version, CURRENT_SCHEMA_VERSION)
        )
    try:
        apply_migrations(conn, CURRENT_SCHEMA_VERSION)
    except MigrationError as exc:
        raise SchemaVersionError(
            "cannot open model GeoPackage: schema_version {0} is older than "
            "this build's {1} and could not be migrated forward: "
            "{2}".format(version, CURRENT_SCHEMA_VERSION, exc)
        )


# ---------------------------------------------------------------------------
# ModelGeoPackage: the main entry point
# ---------------------------------------------------------------------------


class ModelGeoPackage:
    """An open connection to one QDrainage model GeoPackage.

    Construct with :meth:`create` or :meth:`open`, not directly. Usable as a
    context manager, which closes the underlying connection on exit::

        with ModelGeoPackage.create(path, crs="EPSG:27700") as model:
            model.write_catchment(catchment, polygon_rings)
    """

    def __init__(self, path: str, conn: sqlite3.Connection, srs_id: int):
        self.path = path
        self._conn = conn
        self._srs_id = srs_id

    # -- lifecycle ----------------------------------------------------

    @property
    def connection(self) -> sqlite3.Connection:
        """The underlying :class:`sqlite3.Connection`, for read-only ad hoc
        queries (e.g. from a test)."""
        return self._conn

    @property
    def srs_id(self) -> int:
        """The model's spatial reference id, as stored in
        ``gpkg_spatial_ref_sys`` and used on every geometry this instance
        writes."""
        return self._srs_id

    def close(self) -> None:
        self._conn.close()

    def __enter__(self) -> "ModelGeoPackage":
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.close()

    @classmethod
    def create(
        cls,
        path: str,
        crs: str,
        dem_path: Optional[str] = None,
        dem_hash: Optional[str] = None,
    ) -> "ModelGeoPackage":
        """Create a new model GeoPackage.

        Args:
            path: Destination file path; must not already exist.
            crs: The model's CRS, as ``"EPSG:<code>"``.
            dem_path: Path to the registered DEM, if any yet.
            dem_hash: Content hash of the registered DEM, if any yet.

        Returns:
            An open :class:`ModelGeoPackage` at :data:`CURRENT_SCHEMA_VERSION`.

        Raises:
            ModelError: If ``path`` already exists or ``crs`` is not a valid
                ``"EPSG:<code>"`` string.
        """
        if os.path.exists(path):
            raise ModelError("create: {0!r} already exists".format(path))

        srs_id = _parse_epsg(crs)

        conn = sqlite3.connect(path)
        try:
            conn.execute("PRAGMA application_id = {0}".format(GPKG_APPLICATION_ID))
            conn.execute("PRAGMA user_version = {0}".format(GPKG_USER_VERSION))
            conn.executescript(_schema_sql(srs_id))
            conn.execute(
                """
                INSERT INTO meta (id, schema_version, dem_path, dem_hash, created_at, crs)
                VALUES (1, ?, ?, ?, ?, ?)
                """,
                (CURRENT_SCHEMA_VERSION, dem_path, dem_hash, _now_iso(), crs),
            )
            conn.commit()
        except Exception:
            conn.close()
            if os.path.exists(path):
                os.remove(path)
            raise
        conn.execute("PRAGMA foreign_keys = ON")
        return cls(path, conn, srs_id)

    @classmethod
    def open(cls, path: str) -> "ModelGeoPackage":
        """Open an existing model GeoPackage.

        Validates the SQLite ``application_id`` and migrates or refuses the
        file based on ``meta.schema_version`` before returning it -- an
        unknown future version is refused, never silently opened.

        Args:
            path: Path to an existing ``.gpkg`` file.

        Returns:
            An open :class:`ModelGeoPackage` at :data:`CURRENT_SCHEMA_VERSION`.

        Raises:
            ModelError: If the file does not exist or is not a GeoPackage
                (wrong ``application_id``).
            SchemaVersionError: If ``meta.schema_version`` is newer than this
                build supports, or older with no migration path to reach it.
        """
        if not os.path.exists(path):
            raise ModelError("open: {0!r} does not exist".format(path))

        conn = sqlite3.connect(path)
        conn.execute("PRAGMA foreign_keys = ON")

        application_id = conn.execute("PRAGMA application_id").fetchone()[0]
        if application_id != GPKG_APPLICATION_ID:
            conn.close()
            raise ModelError(
                "open: {0!r} is not a GeoPackage (application_id {1:#x}, "
                "expected {2:#x})".format(path, application_id, GPKG_APPLICATION_ID)
            )

        try:
            _validate_and_migrate(conn)
        except SchemaVersionError:
            conn.close()
            raise

        row = conn.execute("SELECT crs FROM meta WHERE id = 1").fetchone()
        srs_id = _parse_epsg(row[0])
        return cls(path, conn, srs_id)

    # -- meta -----------------------------------------------------------

    def read_meta(self) -> Dict[str, Any]:
        """Return the ``meta`` row as a dict."""
        row = self._conn.execute(
            "SELECT schema_version, dem_path, dem_hash, created_at, crs FROM meta WHERE id = 1"
        ).fetchone()
        return {
            "schema_version": row[0],
            "dem_path": row[1],
            "dem_hash": row[2],
            "created_at": row[3],
            "crs": row[4],
        }

    def set_dem_and_check_stale(
        self, dem_path: Optional[str], dem_hash: Optional[str]
    ) -> Tuple[str, ...]:
        """Register a (re-)derived DEM and flag catchments whose parameters
        are now out of date.

        Compares ``dem_hash`` against the stored ``meta.dem_hash``. When they
        differ *and* a previous hash was already on file, every row of
        ``catchments`` gets ``params_stale = 1`` -- derived parameters
        (slope, flow path, Tc, ...) are stored columns, not recomputed live,
        so this is how the model records that they no longer match the
        terrain. A first-time DEM registration (no previous hash) does not
        mark anything stale, since there is nothing to be stale relative to.

        Args:
            dem_path: New DEM path.
            dem_hash: New DEM content hash.

        Returns:
            The ids of catchments marked stale by this call (empty if the
            hash is unchanged or this is the first DEM registered).

        Called by task 4.3 whenever the DEM is (re-)registered or edited.
        """
        previous = self.read_meta()
        stale_ids: Tuple[str, ...] = ()

        if previous["dem_hash"] is not None and previous["dem_hash"] != dem_hash:
            rows = self._conn.execute("SELECT id FROM catchments").fetchall()
            stale_ids = tuple(row[0] for row in rows)
            self._conn.execute("UPDATE catchments SET params_stale = 1")

        self._conn.execute(
            "UPDATE meta SET dem_path = ?, dem_hash = ? WHERE id = 1",
            (dem_path, dem_hash),
        )
        self._conn.commit()
        return stale_ids

    # -- catchments -------------------------------------------------------

    def write_catchment(self, catchment: Catchment, polygon: Sequence[Ring]) -> None:
        """Insert or replace one catchment row.

        Args:
            catchment: The dataclass; :attr:`Catchment.tr55_flow_path` is not
                persisted (see its docstring -- v1's schema does not carry
                it).
            polygon: Exterior ring first, then any holes, in the model CRS.
        """
        geom = encode_polygon(polygon, self._srs_id)
        centroid = catchment.centroid
        outlet = catchment.outlet
        self._conn.execute(
            """
            INSERT INTO catchments (
                id, name, geom, area_m2, perimeter_m, centroid_x, centroid_y,
                mean_elev, mean_slope, longest_flow_path_m, path_slope_1085,
                tc_minutes, tc_method, tc_by_method_json, cn, cn_note,
                runoff_coefficient, runoff_coefficient_note,
                outlet_x, outlet_y, params_stale
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ON CONFLICT(id) DO UPDATE SET
                name=excluded.name, geom=excluded.geom, area_m2=excluded.area_m2,
                perimeter_m=excluded.perimeter_m, centroid_x=excluded.centroid_x,
                centroid_y=excluded.centroid_y, mean_elev=excluded.mean_elev,
                mean_slope=excluded.mean_slope,
                longest_flow_path_m=excluded.longest_flow_path_m,
                path_slope_1085=excluded.path_slope_1085,
                tc_minutes=excluded.tc_minutes, tc_method=excluded.tc_method,
                tc_by_method_json=excluded.tc_by_method_json,
                cn=excluded.cn, cn_note=excluded.cn_note,
                runoff_coefficient=excluded.runoff_coefficient,
                runoff_coefficient_note=excluded.runoff_coefficient_note,
                outlet_x=excluded.outlet_x, outlet_y=excluded.outlet_y,
                params_stale=excluded.params_stale
            """,
            (
                catchment.id,
                catchment.name,
                geom,
                catchment.area_m2,
                catchment.perimeter_m,
                centroid.x if centroid is not None else None,
                centroid.y if centroid is not None else None,
                catchment.mean_elevation_m,
                catchment.mean_slope,
                catchment.longest_flow_path_m,
                catchment.path_slope,
                catchment.tc_minutes,
                catchment.tc_method.value if catchment.tc_method is not None else None,
                json.dumps(dict(catchment.tc_by_method))
                if catchment.tc_by_method is not None
                else None,
                catchment.cn,
                catchment.cn_note,
                catchment.runoff_coefficient,
                catchment.runoff_coefficient_note,
                outlet.x if outlet is not None else None,
                outlet.y if outlet is not None else None,
                _bool_to_int(catchment.params_stale),
            ),
        )
        self._conn.commit()

    def write_cn_assignment(self, catchment_id: str, cn: Optional[float], note: Optional[str]) -> None:
        """Write an area-weighted (or manually entered) curve number and its
        derivation note, without touching any other column.

        The counterpart write for the Rational-method side is
        :meth:`write_c_assignment`. Both are the narrow writes
        :mod:`qdrainage.gui.lookup`'s dock action uses -- as distinct from
        :meth:`write_catchment`'s full upsert, which also (re)writes the
        polygon and can create a new row.

        Args:
            catchment_id: Id of an existing catchment row.
            cn: The curve number to store, or ``None`` to clear it.
            note: Untranslated derivation note (source layer, weighting,
                covered fraction) or ``None`` to clear it. Set together with
                ``cn`` so a value is never left paired with a stale note.

        Raises:
            KeyError: If no catchment has this id.
        """
        cursor = self._conn.execute(
            "UPDATE catchments SET cn = ?, cn_note = ? WHERE id = ?",
            (cn, note, catchment_id),
        )
        if cursor.rowcount == 0:
            raise KeyError(catchment_id)
        self._conn.commit()

    def write_c_assignment(
        self, catchment_id: str, runoff_coefficient: Optional[float], note: Optional[str]
    ) -> None:
        """Write an area-weighted (or manually entered) runoff coefficient
        and its derivation note, without touching any other column.

        See :meth:`write_cn_assignment` for the CN-side counterpart and the
        rest of this docstring's notes -- identical shape, other table.

        Raises:
            KeyError: If no catchment has this id.
        """
        cursor = self._conn.execute(
            "UPDATE catchments SET runoff_coefficient = ?, runoff_coefficient_note = ? WHERE id = ?",
            (runoff_coefficient, note, catchment_id),
        )
        if cursor.rowcount == 0:
            raise KeyError(catchment_id)
        self._conn.commit()

    def write_catchment_parameters(
        self,
        catchment_id: str,
        area_m2: Optional[float],
        perimeter_m: Optional[float],
        centroid: Optional[Point2D],
        mean_elevation_m: Optional[float],
        mean_slope: Optional[float],
        longest_flow_path_m: Optional[float],
        path_slope_1085: Optional[float],
        outlet: Optional[Point2D],
        tc_minutes: Optional[float],
        tc_method: Optional[TcMethod],
        tc_by_method: Optional[Mapping[str, Optional[float]]],
    ) -> None:
        """Write derived geometry/terrain/Tc parameters for one existing
        catchment, without touching its geometry, name, or user-assigned
        ``cn``/``runoff_coefficient`` -- the write task 4.3's "Derive
        parameters" and "Recompute parameters" actions use, as distinct
        from :meth:`write_catchment`'s full upsert (which also (re)writes
        the polygon and can create a new row).

        Always clears ``params_stale`` (writes ``0``): a successful
        derive/recompute is the one operation in this module that is
        allowed to clear the flag once it has been set. See the module
        docstring's ``params_stale`` invalidation-path enumeration -- this
        is the third path, the one that resolves the other two.

        Args:
            catchment_id: Id of an existing catchment row.
            area_m2: Re-derived planimetric area, square metres.
            perimeter_m: Re-derived perimeter, metres.
            centroid: Re-derived centroid in the model CRS.
            mean_elevation_m: Area-mean DEM elevation, metres.
            mean_slope: Area-mean terrain slope, dimensionless (m/m).
            longest_flow_path_m: Hydraulic length of the longest flow
                path, metres.
            path_slope_1085: 10-85 slope along that path, dimensionless
                (m/m).
            outlet: The outlet cell used to trace the flow path, in the
                model CRS (only set here if it was not already known --
                callers that already have an explicit outlet should pass
                it through unchanged).
            tc_minutes: The selected Tc method's value, minutes, after the
                floor.
            tc_method: The selected Tc method.
            tc_by_method: Every Tc method's unclamped value, minutes,
                keyed by :class:`~qdrainage.hydrology.tc.TcMethod` string
                value (``None`` where a method's inputs were missing) --
                stored as JSON in ``tc_by_method_json`` for the
                side-by-side comparison the results UI shows.

        Raises:
            KeyError: If no catchment has this id.
        """
        cursor = self._conn.execute(
            """
            UPDATE catchments SET
                area_m2 = ?, perimeter_m = ?, centroid_x = ?, centroid_y = ?,
                mean_elev = ?, mean_slope = ?, longest_flow_path_m = ?,
                path_slope_1085 = ?, outlet_x = ?, outlet_y = ?,
                tc_minutes = ?, tc_method = ?, tc_by_method_json = ?,
                params_stale = 0
            WHERE id = ?
            """,
            (
                area_m2,
                perimeter_m,
                centroid.x if centroid is not None else None,
                centroid.y if centroid is not None else None,
                mean_elevation_m,
                mean_slope,
                longest_flow_path_m,
                path_slope_1085,
                outlet.x if outlet is not None else None,
                outlet.y if outlet is not None else None,
                tc_minutes,
                tc_method.value if tc_method is not None else None,
                json.dumps(dict(tc_by_method)) if tc_by_method is not None else None,
                catchment_id,
            ),
        )
        if cursor.rowcount == 0:
            raise KeyError(catchment_id)
        self._conn.commit()

    def read_catchment(self, catchment_id: str) -> Tuple[Catchment, Tuple[Ring, ...]]:
        """Read back one catchment and its polygon.

        Returns:
            ``(catchment, rings)`` -- the reconstructed dataclass and the
            polygon as ``(exterior, *holes)``, each a tuple of ``(x, y)``.

        Raises:
            KeyError: If no catchment has this id.
        """
        row = self._conn.execute(
            """
            SELECT id, name, geom, area_m2, perimeter_m, centroid_x, centroid_y,
                   mean_elev, mean_slope, longest_flow_path_m, path_slope_1085,
                   tc_minutes, tc_method, tc_by_method_json, cn, cn_note,
                   runoff_coefficient, runoff_coefficient_note,
                   outlet_x, outlet_y, params_stale
            FROM catchments WHERE id = ?
            """,
            (catchment_id,),
        ).fetchone()
        if row is None:
            raise KeyError(catchment_id)

        (
            id_, name, geom, area_m2, perimeter_m, centroid_x, centroid_y,
            mean_elev, mean_slope, longest_flow_path_m, path_slope_1085,
            tc_minutes, tc_method, tc_by_method_json, cn, cn_note,
            runoff_coefficient, runoff_coefficient_note,
            outlet_x, outlet_y, params_stale,
        ) = row

        kind, rings, _srs_id = decode_geometry(geom)
        if kind != "POLYGON":
            raise GeometryError(
                "read_catchment: catchments.geom for {0!r} is not a "
                "POLYGON (got {1})".format(catchment_id, kind)
            )

        centroid = Point2D(centroid_x, centroid_y) if centroid_x is not None else None
        outlet = Point2D(outlet_x, outlet_y) if outlet_x is not None else None

        catchment = Catchment(
            id=id_,
            name=name,
            area_m2=area_m2,
            perimeter_m=perimeter_m,
            centroid=centroid,
            mean_elevation_m=mean_elev,
            mean_slope=mean_slope,
            longest_flow_path_m=longest_flow_path_m,
            path_slope=path_slope_1085,
            outlet=outlet,
            cn=cn,
            cn_note=cn_note,
            runoff_coefficient=runoff_coefficient,
            runoff_coefficient_note=runoff_coefficient_note,
            tc_minutes=tc_minutes,
            tc_method=TcMethod(tc_method) if tc_method is not None else None,
            tc_by_method=json.loads(tc_by_method_json) if tc_by_method_json is not None else None,
            params_stale=_int_to_bool(params_stale),
        )
        return catchment, tuple(tuple(ring) for ring in rings)

    def list_catchment_ids(self) -> Tuple[str, ...]:
        """All catchment ids, insertion order."""
        rows = self._conn.execute("SELECT id FROM catchments ORDER BY rowid").fetchall()
        return tuple(row[0] for row in rows)

    # -- connections --------------------------------------------------

    def write_connection(
        self,
        connection_id: str,
        line: Sequence[Coordinate],
        from_type: str,
        from_id: str,
        to_type: str,
        to_id: str,
    ) -> None:
        """Insert one connection edge.

        Args:
            connection_id: Unique identifier.
            line: Vertices of the connecting line, in the model CRS.
            from_type: :data:`ConnectionEndpointType.CATCHMENT` or ``.CONTROL``.
            from_id: Id of the row in the table ``from_type`` names.
            to_type: As ``from_type``, for the downstream end.
            to_id: Id of the row in the table ``to_type`` names.

        Raises:
            sqlite3.IntegrityError: If ``from_id``/``to_id`` does not exist in
                the table its type names -- enforced by ``BEFORE INSERT``
                triggers, since SQLite has no native polymorphic foreign key.
        """
        geom = encode_linestring(line, self._srs_id)
        self._conn.execute(
            """
            INSERT INTO connections (id, geom, from_type, from_id, to_type, to_id)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (connection_id, geom, from_type, from_id, to_type, to_id),
        )
        self._conn.commit()

    def read_connection(self, connection_id: str) -> Dict[str, Any]:
        """Read back one connection.

        Raises:
            KeyError: If no connection has this id.
        """
        row = self._conn.execute(
            "SELECT id, geom, from_type, from_id, to_type, to_id FROM connections WHERE id = ?",
            (connection_id,),
        ).fetchone()
        if row is None:
            raise KeyError(connection_id)
        _kind, coords, _srs_id = decode_geometry(row[1])
        return {
            "id": row[0],
            "line": tuple(coords),
            "from_type": row[2],
            "from_id": row[3],
            "to_type": row[4],
            "to_id": row[5],
        }

    # -- stormwater controls -------------------------------------------

    def write_control(
        self,
        control_id: str,
        name: str,
        control_type: ControlType,
        point: Coordinate,
        depth_area_table: Sequence[Tuple[float, float]] = (),
    ) -> None:
        """Insert one stormwater control.

        Args:
            control_id: Unique identifier.
            name: User-facing label.
            control_type: One of :class:`ControlType`.
            point: The control's location in the model CRS.
            depth_area_table: ``(depth_m, area_m2)`` pairs, stored as JSON.
                Stage-storage geometry beyond this table is out of scope for
                v1 (task 6.1 owns level-pool routing).
        """
        geom = encode_point(point[0], point[1], self._srs_id)
        self._conn.execute(
            """
            INSERT INTO sw_controls (id, name, geom, control_type, depth_area_table_json)
            VALUES (?, ?, ?, ?, ?)
            """,
            (
                control_id,
                name,
                geom,
                control_type.value if isinstance(control_type, ControlType) else control_type,
                json.dumps([list(pair) for pair in depth_area_table]),
            ),
        )
        self._conn.commit()

    def read_control(self, control_id: str) -> Dict[str, Any]:
        """Read back one stormwater control.

        Raises:
            KeyError: If no control has this id.
        """
        row = self._conn.execute(
            "SELECT id, name, geom, control_type, depth_area_table_json FROM sw_controls WHERE id = ?",
            (control_id,),
        ).fetchone()
        if row is None:
            raise KeyError(control_id)
        _kind, (x, y), _srs_id = decode_geometry(row[2])
        return {
            "id": row[0],
            "name": row[1],
            "point": (x, y),
            "control_type": ControlType(row[3]),
            "depth_area_table": tuple(tuple(pair) for pair in json.loads(row[4])),
        }

    def list_control_ids(self) -> Tuple[str, ...]:
        """All stormwater control ids, insertion order.

        Mirrors :meth:`list_catchment_ids` -- task 6.1's Controls tab uses
        this to enumerate every control in the model without tracking a
        separate in-memory list.
        """
        rows = self._conn.execute("SELECT id FROM sw_controls ORDER BY rowid").fetchall()
        return tuple(row[0] for row in rows)

    def list_connection_ids(self) -> Tuple[str, ...]:
        """All connection ids, insertion order."""
        rows = self._conn.execute("SELECT id FROM connections ORDER BY rowid").fetchall()
        return tuple(row[0] for row in rows)

    def catchment_ids_feeding_control(self, control_id: str) -> Tuple[str, ...]:
        """Catchments connected to one control as an inflow.

        Only edges shaped ``catchment -> control`` count -- a control
        connected *from* another control (not modelled in v1; the schema
        does not forbid it) is not a catchment and contributes nothing to
        :func:`qdrainage.model.control_inflow.control_inflow_hydrograph`.

        Args:
            control_id: The control's id.

        Returns:
            Catchment ids, in the order their ``connections`` rows were
            inserted. Empty when nothing is connected yet.
        """
        rows = self._conn.execute(
            """
            SELECT from_id FROM connections
            WHERE to_type = ? AND to_id = ? AND from_type = ?
            ORDER BY rowid
            """,
            (ConnectionEndpointType.CONTROL, control_id, ConnectionEndpointType.CATCHMENT),
        ).fetchall()
        return tuple(row[0] for row in rows)

    # -- idf curves / storm profiles (generic JSON payload) --------------

    def write_idf_curve(
        self, curve_id: str, name: str, kind: str, source: str, data: Mapping[str, Any]
    ) -> None:
        """Insert one IDF curve as an opaque JSON payload.

        The payload shape is owned by task 5.1 (rainfall panel); this layer
        only guarantees it round-trips through JSON.
        """
        self._conn.execute(
            "INSERT INTO idf_curves (id, name, kind, source, data_json) VALUES (?, ?, ?, ?, ?)",
            (curve_id, name, kind, source, json.dumps(dict(data))),
        )
        self._conn.commit()

    def read_idf_curve(self, curve_id: str) -> Dict[str, Any]:
        """Raises: KeyError -- if no curve has this id."""
        row = self._conn.execute(
            "SELECT id, name, kind, source, data_json FROM idf_curves WHERE id = ?",
            (curve_id,),
        ).fetchone()
        if row is None:
            raise KeyError(curve_id)
        return {
            "id": row[0],
            "name": row[1],
            "kind": row[2],
            "source": row[3],
            "data": json.loads(row[4]),
        }

    def write_storm_profile(
        self,
        profile_id: str,
        name: str,
        kind: str,
        timestep_min: Optional[float],
        data: Mapping[str, Any],
    ) -> None:
        """Insert one storm profile as an opaque JSON payload."""
        self._conn.execute(
            "INSERT INTO storm_profiles (id, name, kind, timestep_min, data_json) VALUES (?, ?, ?, ?, ?)",
            (profile_id, name, kind, timestep_min, json.dumps(dict(data))),
        )
        self._conn.commit()

    def read_storm_profile(self, profile_id: str) -> Dict[str, Any]:
        """Raises: KeyError -- if no profile has this id."""
        row = self._conn.execute(
            "SELECT id, name, kind, timestep_min, data_json FROM storm_profiles WHERE id = ?",
            (profile_id,),
        ).fetchone()
        if row is None:
            raise KeyError(profile_id)
        return {
            "id": row[0],
            "name": row[1],
            "kind": row[2],
            "timestep_min": row[3],
            "data": json.loads(row[4]),
        }

    # -- design events (schema 4, task 5.1) -------------------------------

    def write_design_event(
        self,
        event_id: str,
        name: str,
        idf_id: str,
        return_periods_yr: Sequence[float],
        duration_min: float,
        climate_uplift: float = 1.0,
        created_at_utc: str = "",
    ) -> None:
        """Insert one design-event definition.

        A design event is a return-period set, a duration and a **climate
        uplift multiplier**, referencing one ``idf_curves`` row by id. The
        uplift is stored here and nowhere else: it is never written into
        ``idf_curves.data_json``, so the same stored IDF curve serves any
        number of design events at different uplifts, and storing an event
        with a non-1.0 uplift never changes the ``idf_curves`` row it
        references -- see :mod:`qdrainage.hydrology.scenario`'s module
        docstring on why uplift is a first-class field, never baked into a
        rainfall value.

        Args:
            event_id: Unique identifier.
            name: User-facing label.
            idf_id: Id of the row in ``idf_curves`` this event samples.
            return_periods_yr: Return periods, years.
            duration_min: Storm duration, minutes, shared by every return
                period in the set.
            climate_uplift: Uplift multiplier, dimensionless (1.0 = none).
            created_at_utc: ISO-8601 UTC timestamp; informational.

        Raises:
            sqlite3.IntegrityError: If ``idf_id`` does not exist.
        """
        self._conn.execute(
            """
            INSERT INTO design_events (
                id, name, idf_id, return_periods_json, duration_min,
                climate_uplift, created_at_utc
            ) VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                event_id,
                name,
                idf_id,
                json.dumps(list(return_periods_yr)),
                duration_min,
                climate_uplift,
                created_at_utc,
            ),
        )
        self._conn.commit()

    def read_design_event(self, event_id: str) -> Dict[str, Any]:
        """Read back one design-event definition.

        Raises:
            KeyError: If no design event has this id.
        """
        row = self._conn.execute(
            """
            SELECT id, name, idf_id, return_periods_json, duration_min,
                   climate_uplift, created_at_utc
            FROM design_events WHERE id = ?
            """,
            (event_id,),
        ).fetchone()
        if row is None:
            raise KeyError(event_id)
        return {
            "id": row[0],
            "name": row[1],
            "idf_id": row[2],
            "return_periods_yr": tuple(json.loads(row[3])),
            "duration_min": row[4],
            "climate_uplift": row[5],
            "created_at_utc": row[6],
        }

    def list_design_event_ids(self) -> Tuple[str, ...]:
        """All design-event ids, insertion order."""
        rows = self._conn.execute(
            "SELECT id FROM design_events ORDER BY rowid"
        ).fetchall()
        return tuple(row[0] for row in rows)

    # -- scenarios ------------------------------------------------------

    def write_scenario(self, scenario: Scenario) -> None:
        """Insert one scenario using :meth:`Scenario.to_dict` as the sole
        serialisation, plus its computed fingerprint.

        The flat columns (``tc_method``, ``ia_formulation``, ``amc``, ...)
        are a projection of ``to_dict()`` for browsability in the QGIS
        attribute table -- ``to_dict()``/``from_dict()`` remain the one
        format that round-trips a :class:`Scenario`, per the module's
        boundary rules.

        Always inserts a new row, even if a scenario with the same
        fingerprint already exists -- deduplication is a decision
        :meth:`persist_run` makes, not this low-level write. Use
        :meth:`find_scenario_id_by_fingerprint` first if that matters to the
        caller.

        Raises:
            sqlite3.IntegrityError: If ``scenario.id`` already exists.
        """
        self._insert_scenario_row(scenario)
        self._conn.commit()

    def _insert_scenario_row(self, scenario: Scenario) -> None:
        """``INSERT`` one scenario row without committing.

        Shared by :meth:`write_scenario` (commits immediately) and
        :meth:`persist_run` (commits as part of one larger transaction).
        """
        data = scenario.to_dict()
        fingerprint = scenario.fingerprint()
        self._conn.execute(
            """
            INSERT INTO scenarios (
                id, name, method, tc_method, min_tc_minutes, ia_formulation,
                amc, apply_amc_conversion, peak_rate_factor, idf_id,
                storm_profile_kind, peak_position, user_profile_path,
                default_climate_uplift, timestep_min, timestep_fraction,
                created_at_utc, notes, extras_json, fingerprint
            ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (
                data["id"],
                data["name"],
                data["method"],
                data["tc_method"],
                data["min_tc_minutes"],
                data["ia_formulation"],
                data["amc"],
                _bool_to_int(data["apply_amc_conversion"]),
                data["peak_rate_factor"],
                data["idf_id"],
                data["storm_profile_kind"],
                data["peak_position"],
                data["user_profile_path"],
                data["default_climate_uplift"],
                data["timestep_min"],
                data["timestep_fraction"],
                data["created_at_utc"],
                data["notes"],
                json.dumps(data["extras"]),
                fingerprint,
            ),
        )

    def find_scenario_id_by_fingerprint(self, fingerprint: str) -> Optional[str]:
        """Look up a stored scenario by its fingerprint.

        The fingerprint is process-stable (see
        :meth:`~qdrainage.hydrology.scenario.Scenario.fingerprint`), so this
        is what lets :meth:`persist_run` recognise "the same assumptions as
        an earlier run" across sessions, not just within one.

        Args:
            fingerprint: A fingerprint as :meth:`Scenario.fingerprint`
                produces.

        Returns:
            The ``id`` of the first-inserted scenario row with this
            fingerprint (insertion order, via ``rowid``), or ``None`` if no
            stored scenario matches.
        """
        row = self._conn.execute(
            "SELECT id FROM scenarios WHERE fingerprint = ? ORDER BY rowid LIMIT 1",
            (fingerprint,),
        ).fetchone()
        return row[0] if row is not None else None

    def read_scenario(self, scenario_id: str) -> Tuple[Scenario, str]:
        """Read back one scenario.

        Returns:
            ``(scenario, stored_fingerprint)`` -- the rebuilt
            :class:`Scenario` (via :meth:`Scenario.from_dict`) and the
            fingerprint that was stored alongside it, so a caller can compare
            it against a freshly computed one.

        Raises:
            KeyError: If no scenario has this id.
        """
        row = self._conn.execute(
            """
            SELECT id, name, method, tc_method, min_tc_minutes, ia_formulation,
                   amc, apply_amc_conversion, peak_rate_factor, idf_id,
                   storm_profile_kind, peak_position, user_profile_path,
                   default_climate_uplift, timestep_min, timestep_fraction,
                   created_at_utc, notes, extras_json, fingerprint
            FROM scenarios WHERE id = ?
            """,
            (scenario_id,),
        ).fetchone()
        if row is None:
            raise KeyError(scenario_id)

        data = {
            "id": row[0],
            "name": row[1],
            "method": row[2],
            "tc_method": row[3],
            "min_tc_minutes": row[4],
            "ia_formulation": row[5],
            "amc": row[6],
            "apply_amc_conversion": _int_to_bool(row[7]),
            "peak_rate_factor": row[8],
            "idf_id": row[9],
            "storm_profile_kind": row[10],
            "peak_position": row[11],
            "user_profile_path": row[12],
            "default_climate_uplift": row[13],
            "timestep_min": row[14],
            "timestep_fraction": row[15],
            "created_at_utc": row[16],
            "notes": row[17],
            "extras": json.loads(row[18]),
        }
        stored_fingerprint = row[19]
        return Scenario.from_dict(data), stored_fingerprint

    # -- runs / hydrographs ----------------------------------------------

    def write_run(
        self,
        run_id: str,
        scenario_id: str,
        created_at: str,
        return_periods_yr: Sequence[float],
        idf_name: str = "",
        warnings: Sequence[str] = (),
    ) -> None:
        """Insert one run header.

        Runs are versioned and never overwritten (see :meth:`persist_run`'s
        docstring): this always inserts a new row and never updates an
        existing one.

        Raises:
            sqlite3.IntegrityError: If ``scenario_id`` does not exist, or
                ``run_id`` already exists.
        """
        self._insert_run_row(run_id, scenario_id, created_at, return_periods_yr, idf_name, warnings)
        self._conn.commit()

    def _insert_run_row(
        self,
        run_id: str,
        scenario_id: str,
        created_at: str,
        return_periods_yr: Sequence[float],
        idf_name: str,
        warnings: Sequence[str],
    ) -> None:
        """``INSERT`` one run header without committing. See :meth:`write_run`."""
        self._conn.execute(
            """
            INSERT INTO runs (id, scenario_id, created_at, return_periods_json, idf_name, warnings_json)
            VALUES (?, ?, ?, ?, ?, ?)
            """,
            (
                run_id,
                scenario_id,
                created_at,
                json.dumps(list(return_periods_yr)),
                idf_name,
                json.dumps(list(warnings)),
            ),
        )

    def read_run(self, run_id: str) -> Dict[str, Any]:
        """Raises: KeyError -- if no run has this id."""
        row = self._conn.execute(
            "SELECT id, scenario_id, created_at, return_periods_json, idf_name, warnings_json FROM runs WHERE id = ?",
            (run_id,),
        ).fetchone()
        if row is None:
            raise KeyError(run_id)
        return {
            "id": row[0],
            "scenario_id": row[1],
            "created_at": row[2],
            "return_periods_yr": tuple(json.loads(row[3])),
            "idf_name": row[4],
            "warnings": tuple(json.loads(row[5])),
        }

    def list_run_ids(self) -> Tuple[str, ...]:
        """All run ids, insertion order.

        Mirrors :meth:`list_catchment_ids` / :meth:`list_design_event_ids` --
        the dock uses this to compute
        :attr:`~qdrainage.gui.workflow.ModelState.has_run` (true once at
        least one run has been saved) without tracking a separate flag.
        """
        rows = self._conn.execute("SELECT id FROM runs ORDER BY rowid").fetchall()
        return tuple(row[0] for row in rows)

    def write_hydrograph_rows(self, rows: Sequence[HydrographRow]) -> None:
        """Insert long-format hydrograph ordinates.

        A single ``executemany`` -- a run's hydrographs are thousands of
        rows (catchments x return periods x timesteps), so this is never a
        row-by-row loop of individual ``INSERT`` statements.

        Raises:
            sqlite3.IntegrityError: If a row's ``run_id`` does not exist, or
                a ``(run_id, catchment_id, return_period_yr, t_seconds)``
                tuple is already present (the table's ``UNIQUE`` constraint).
        """
        self._insert_hydrograph_rows(rows)
        self._conn.commit()

    def _insert_hydrograph_rows(self, rows: Sequence[HydrographRow]) -> None:
        """``executemany`` insert of hydrograph rows without committing.

        See :meth:`write_hydrograph_rows`.
        """
        self._conn.executemany(
            """
            INSERT INTO hydrographs (run_id, catchment_id, return_period_yr, t_seconds, q_cumecs)
            VALUES (?, ?, ?, ?, ?)
            """,
            [
                (row.run_id, row.catchment_id, row.return_period_yr, row.t_seconds, row.q_cumecs)
                for row in rows
            ],
        )

    # -- catchment_results (schema 5, task 5.6) --------------------------

    _CATCHMENT_RESULT_COLUMNS = (
        "run_id", "catchment_id", "catchment_name", "return_period_yr",
        "duration_min", "method", "area_m2", "peak_cumecs",
        "tc_minutes", "tc_method", "tc_raw_minutes", "tc_floored",
        "tc_by_method_json", "rainfall_depth_mm", "intensity_mm_per_hr",
        "climate_uplift", "idf_name", "runoff_coefficient",
        "curve_number_input", "curve_number_used", "ia_formulation", "amc",
        "amc_conversion_applied", "runoff_depth_mm", "runoff_volume_m3",
        "time_to_peak_s", "timestep_s", "peak_rate_factor",
        "hydrograph_basis", "hydrograph_is_approximate", "warnings_json",
    )

    def write_catchment_result_rows(self, results: Sequence[CatchmentEventResult]) -> None:
        """Insert scalar per-catchment-event results.

        The counterpart write for hydrograph ordinates is
        :meth:`write_hydrograph_rows`; both are a single ``executemany`` --
        a run's ``catchment_results`` is catchments x return periods, never
        a row-by-row loop.

        Raises:
            sqlite3.IntegrityError: If a row's ``run_id`` does not exist, or
                a ``(run_id, catchment_id, return_period_yr)`` tuple is
                already present (the table's ``UNIQUE`` constraint).
        """
        self._insert_catchment_result_rows(results)
        self._conn.commit()

    def _insert_catchment_result_rows(self, results: Sequence[CatchmentEventResult]) -> None:
        """``executemany`` insert of catchment-result rows without
        committing. See :meth:`write_catchment_result_rows`."""
        placeholders = ", ".join("?" for _ in self._CATCHMENT_RESULT_COLUMNS)
        self._conn.executemany(
            "INSERT INTO catchment_results ({0}) VALUES ({1})".format(
                ", ".join(self._CATCHMENT_RESULT_COLUMNS), placeholders
            ),
            [self._catchment_result_to_row(result) for result in results],
        )

    @staticmethod
    def _catchment_result_to_row(result: CatchmentEventResult) -> Tuple[Any, ...]:
        return (
            result.run_id,
            result.catchment_id,
            result.catchment_name,
            result.return_period_yr,
            result.duration_min,
            result.method.value,
            result.area_m2,
            result.peak_cumecs,
            result.tc_minutes,
            result.tc_method.value,
            result.tc_raw_minutes,
            _bool_to_int(result.tc_floored),
            _tc_by_method_to_json(result.tc_by_method),
            result.rainfall_depth_mm,
            result.intensity_mm_per_hr,
            result.climate_uplift,
            result.idf_name,
            result.runoff_coefficient,
            result.curve_number_input,
            result.curve_number_used,
            result.ia_formulation.value if result.ia_formulation is not None else None,
            result.amc.value if result.amc is not None else None,
            _bool_to_int_or_none(result.amc_conversion_applied),
            result.runoff_depth_mm,
            result.runoff_volume_m3,
            result.time_to_peak_s,
            result.timestep_s,
            result.peak_rate_factor,
            result.hydrograph_basis.value if result.hydrograph_basis is not None else None,
            _bool_to_int(result.hydrograph_is_approximate),
            json.dumps(list(result.warnings)),
        )

    @staticmethod
    def _row_to_catchment_result(row: Sequence[Any]) -> CatchmentEventResult:
        (
            run_id, catchment_id, catchment_name, return_period_yr,
            duration_min, method, area_m2, peak_cumecs,
            tc_minutes, tc_method, tc_raw_minutes, tc_floored,
            tc_by_method_json, rainfall_depth_mm, intensity_mm_per_hr,
            climate_uplift, idf_name, runoff_coefficient,
            curve_number_input, curve_number_used, ia_formulation, amc,
            amc_conversion_applied, runoff_depth_mm, runoff_volume_m3,
            time_to_peak_s, timestep_s, peak_rate_factor,
            hydrograph_basis, hydrograph_is_approximate, warnings_json,
        ) = row
        return CatchmentEventResult(
            run_id=run_id,
            catchment_id=catchment_id,
            catchment_name=catchment_name,
            return_period_yr=return_period_yr,
            duration_min=duration_min,
            method=HydrographMethod(method),
            area_m2=area_m2,
            peak_cumecs=peak_cumecs,
            tc_minutes=tc_minutes,
            tc_method=TcMethod(tc_method),
            tc_raw_minutes=tc_raw_minutes,
            tc_floored=_int_to_bool(tc_floored),
            tc_by_method=_tc_by_method_from_json(tc_by_method_json),
            rainfall_depth_mm=rainfall_depth_mm,
            intensity_mm_per_hr=intensity_mm_per_hr,
            climate_uplift=climate_uplift,
            idf_name=idf_name,
            runoff_coefficient=runoff_coefficient,
            curve_number_input=curve_number_input,
            curve_number_used=curve_number_used,
            ia_formulation=IaFormulation(ia_formulation) if ia_formulation is not None else None,
            amc=AMCCondition(amc) if amc is not None else None,
            amc_conversion_applied=_int_to_bool_or_none(amc_conversion_applied),
            runoff_depth_mm=runoff_depth_mm,
            runoff_volume_m3=runoff_volume_m3,
            time_to_peak_s=time_to_peak_s,
            timestep_s=timestep_s,
            peak_rate_factor=peak_rate_factor,
            hydrograph_basis=HydrographBasis(hydrograph_basis) if hydrograph_basis is not None else None,
            hydrograph_is_approximate=_int_to_bool(hydrograph_is_approximate),
            warnings=tuple(json.loads(warnings_json)),
        )

    def read_catchment_result_rows(self, run_id: str) -> Tuple[CatchmentEventResult, ...]:
        """Read back every scalar result for one run.

        Args:
            run_id: The run to read.

        Returns:
            One :class:`~qdrainage.hydrology.results.CatchmentEventResult`
            per stored row, in insertion order (the same catchment x
            return-period order :func:`~qdrainage.hydrology.results.run_scenario`
            computed them in). Empty if the run has no rows -- either a run
            that genuinely has none, or one written before schema 5 and
            migrated forward; see :meth:`read_run_result`, which is explicit
            about telling the two apart.
        """
        rows = self._conn.execute(
            "SELECT {0} FROM catchment_results WHERE run_id = ? ORDER BY rowid".format(
                ", ".join(self._CATCHMENT_RESULT_COLUMNS)
            ),
            (run_id,),
        ).fetchall()
        return tuple(self._row_to_catchment_result(row) for row in rows)

    def read_all_hydrograph_rows(self, run_id: str) -> Tuple[HydrographRow, ...]:
        """Read back every hydrograph ordinate for one run.

        Unlike :meth:`read_hydrograph_rows` (one catchment, one return
        period), this is every ordinate the run wrote, in
        ``(catchment_id, return_period_yr, t_seconds)`` order -- what
        :meth:`read_run_result` needs to rebuild
        :attr:`~qdrainage.hydrology.results.RunResult.hydrograph_rows`
        whole.
        """
        rows = self._conn.execute(
            """
            SELECT run_id, catchment_id, return_period_yr, t_seconds, q_cumecs
            FROM hydrographs
            WHERE run_id = ?
            ORDER BY catchment_id, return_period_yr, t_seconds
            """,
            (run_id,),
        ).fetchall()
        return tuple(
            HydrographRow(
                run_id=row[0],
                catchment_id=row[1],
                return_period_yr=row[2],
                t_seconds=row[3],
                q_cumecs=row[4],
            )
            for row in rows
        )

    def read_run_result(self, run_id: str) -> RunResult:
        """Rebuild a complete :class:`~qdrainage.hydrology.results.RunResult`
        from disk.

        This is what lets a run survive closing and reopening the model: a
        fresh :class:`ModelGeoPackage` opened on the same file can hand this
        method a ``run_id`` from :meth:`list_run_ids` and get back a
        ``RunResult`` whose peaks
        (:meth:`~qdrainage.hydrology.results.RunResult.peak_flows_cumecs`)
        and hydrographs
        (:meth:`~qdrainage.hydrology.results.RunResult.hydrograph`) equal
        what :func:`~qdrainage.hydrology.results.run_scenario` originally
        computed, in a different process, with no in-memory cache involved.

        Args:
            run_id: A run id, as returned by :meth:`list_run_ids`.

        Returns:
            The rebuilt :class:`~qdrainage.hydrology.results.RunResult`.
            :attr:`~qdrainage.hydrology.results.RunResult.events` is always
            empty -- design events are not stored per run (nothing in this
            codebase reads that field back from a persisted run; see this
            method's implementation note) -- and
            :attr:`~qdrainage.hydrology.results.RunResult.scenario_fingerprint`
            is the fingerprint stored alongside the scenario row, not a
            freshly recomputed one, though the two are equal by construction
            (see :meth:`persist_run`).

        Raises:
            KeyError: If no run has this id, or its ``scenario_id`` no
                longer resolves to a stored scenario (should not happen for
                a file this module wrote).
            IncompleteRunError: If the run exists but has zero
                ``catchment_results`` rows -- a run written before schema 5
                (task 5.6) and then migrated forward. Its scalar peaks were
                never recorded and cannot be recovered from the file; see
                :class:`IncompleteRunError`.
        """
        run = self.read_run(run_id)
        scenario, stored_fingerprint = self.read_scenario(run["scenario_id"])

        catchment_results = self.read_catchment_result_rows(run_id)
        if not catchment_results:
            raise IncompleteRunError(
                "read_run_result: run {0!r} has no catchment_results rows "
                "-- it was written before schema 5 (task 5.6) added that "
                "table and its scalar peaks were never recorded; only its "
                "hydrograph ordinates (if any) survive".format(run_id)
            )

        catchment_ids: List[str] = []
        seen_catchment_ids = set()
        for result in catchment_results:
            if result.catchment_id not in seen_catchment_ids:
                seen_catchment_ids.add(result.catchment_id)
                catchment_ids.append(result.catchment_id)

        hydrograph_rows = self.read_all_hydrograph_rows(run_id)

        return RunResult(
            run_id=run["id"],
            scenario=scenario,
            scenario_fingerprint=stored_fingerprint,
            created_at_utc=run["created_at"],
            return_periods_yr=run["return_periods_yr"],
            catchment_ids=tuple(catchment_ids),
            events=(),
            idf_name=run["idf_name"],
            catchment_results=catchment_results,
            hydrograph_rows=hydrograph_rows,
            warnings=run["warnings"],
        )

    # -- run persistence: versioned, atomic, deduplicated (task 5.2) -----

    def persist_run(self, result: RunResult) -> str:
        """Persist one already-computed run as a single atomic transaction.

        This is the write half of task 5.2's run orchestration -- the
        compute half is :func:`qdrainage.hydrology.results.run_scenario`,
        which is pure and produces the :class:`RunResult` this method is
        given; see :mod:`qdrainage.model.run_orchestration` for the module
        that calls both in the right order and is what a Processing
        algorithm or a dock action should call, rather than this method
        directly, so cancellation during the (potentially long) compute
        phase is handled before persistence ever starts.

        Three things happen, all inside one SQL transaction (``BEGIN`` ...
        ``COMMIT``/``ROLLBACK``, the same pattern
        :func:`apply_migrations` uses):

        1. **Scenario deduplication.** If a stored scenario already has
           ``result.scenario``'s fingerprint (via
           :meth:`find_scenario_id_by_fingerprint`), that row's id is reused
           -- no duplicate scenario is written. Otherwise
           ``result.scenario`` is inserted as a new row and its own id is
           used. Two runs built from a :class:`Scenario` that differs in
           even one fingerprinted field always get distinct scenario rows;
           two runs built from field-for-field identical scenarios (however
           they were constructed, in this session or a past one) always
           share one.
        2. **The run row.** Always a plain ``INSERT`` -- runs are versioned
           and never overwritten, so re-running (even with the exact same
           scenario) always adds a new, independent ``runs`` row and leaves
           every earlier run's row, and its hydrographs, untouched.
        3. **Hydrograph rows.** ``result.hydrograph_rows``, batched via
           :meth:`_insert_hydrograph_rows`.
        4. **Catchment-result rows** (schema 5, task 5.6). ``result.catchment_results``,
           batched via :meth:`_insert_catchment_result_rows` -- the scalar
           peak and every other :class:`~qdrainage.hydrology.results.CatchmentEventResult`
           field, so :meth:`read_run_result` can rebuild this exact
           ``RunResult`` from disk after the model is closed and reopened,
           not just the hydrograph ordinates a Rational-method run (which
           produces no hydrograph at all) would otherwise leave behind.

        If anything raises -- an integrity error, a caller-injected fault, a
        cancellation the caller detected right at this boundary and
        surfaced as an exception -- the whole transaction is rolled back
        before the exception propagates: no scenario row (not even a
        deduplicated pre-existing one is *touched*, since dedup never
        writes), no run row, no hydrograph rows and no catchment-result rows
        are left behind. A cancelled run is exactly as if :meth:`persist_run`
        was never called.

        Args:
            result: A complete :class:`RunResult` from
                :func:`~qdrainage.hydrology.results.run_scenario`.

        Returns:
            The ``scenarios.id`` actually used -- ``result.scenario.id`` for
            a newly inserted scenario, or the id of the pre-existing row it
            was deduplicated against.

        Raises:
            sqlite3.IntegrityError: If ``result.run_id`` already exists (a
                run id collision -- see
                :func:`~qdrainage.hydrology.results.new_run_id`) or a
                hydrograph or catchment-result row violates its table's
                uniqueness constraint. Rolled back before re-raising.
        """
        self._conn.execute("BEGIN")
        try:
            scenario_id = self._get_or_insert_scenario(result.scenario)
            self._insert_run_row(
                result.run_id,
                scenario_id,
                result.created_at_utc,
                result.return_periods_yr,
                result.idf_name,
                result.warnings,
            )
            self._insert_hydrograph_rows(result.hydrograph_rows)
            self._insert_catchment_result_rows(result.catchment_results)
            self._conn.commit()
        except Exception:
            self._conn.rollback()
            raise
        return scenario_id

    def _get_or_insert_scenario(self, scenario: Scenario) -> str:
        """Return an existing scenario's id by fingerprint, or insert
        ``scenario`` and return its own id. No commit -- see
        :meth:`persist_run`, the only caller."""
        existing_id = self.find_scenario_id_by_fingerprint(scenario.fingerprint())
        if existing_id is not None:
            return existing_id
        self._insert_scenario_row(scenario)
        return scenario.id

    def read_hydrograph_rows(
        self, run_id: str, catchment_id: str, return_period_yr: float
    ) -> Tuple[HydrographRow, ...]:
        """Read back one hydrograph's ordinates, ``t_seconds`` ascending."""
        rows = self._conn.execute(
            """
            SELECT run_id, catchment_id, return_period_yr, t_seconds, q_cumecs
            FROM hydrographs
            WHERE run_id = ? AND catchment_id = ? AND return_period_yr = ?
            ORDER BY t_seconds
            """,
            (run_id, catchment_id, return_period_yr),
        ).fetchall()
        return tuple(
            HydrographRow(
                run_id=row[0],
                catchment_id=row[1],
                return_period_yr=row[2],
                t_seconds=row[3],
                q_cumecs=row[4],
            )
            for row in rows
        )
