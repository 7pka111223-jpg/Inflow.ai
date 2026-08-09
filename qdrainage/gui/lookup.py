"""CN/C lookup-table loading and area-weighted assignment.

Ships two editable CSVs under ``qdrainage/resources/lookup/`` --
``cn_tr55.csv`` (SCS/NRCS curve numbers, land use x hydrologic soil group)
and ``c_values.csv`` (Rational-method runoff coefficients, land use only) --
and the arithmetic that turns a catchment polygon plus a user-supplied
landuse (and, for CN, soil-group) polygon layer into one area-weighted
value and a derivation note recording how it was produced.

Both CSVs are **user inputs the engineer must verify, not software
outputs** -- see each file's header and ``docs/lookup-tables.md``. The CN
table is a public-domain USDA/NRCS table, transcribed and cited; the C
table is a short indicative starter set the header directs the user to
replace with values from their local drainage standard. Neither claim is
made by this module -- it only loads whatever CSV it is given and weights
whatever polygons it is given, so an edited or entirely different CSV
works with no code change (the acceptance requirement that both loaders
stay "tolerant of user edits").

Everything in this module is plain Python operating on coordinate lists,
plain dicts and CSV text -- no ``qgis``, no ``PyQt``, no NumPy, no Shapely.
That mirrors :mod:`qdrainage.gui.geometry`'s own scope and for the same
reason: this arithmetic is the part of task 4.5 most likely to hide a bug,
and the part easiest to prove correct with a plain unit test in an
environment that has no QGIS install at all. Area is computed exclusively
through :func:`qdrainage.gui.geometry.polygon_area` and
:func:`qdrainage.gui.geometry.polygon_intersection_area` -- this module
deliberately does not implement a second polygon-clipping routine. The
QGIS-facing half (reading a ``QgsVectorLayer``'s features into
:class:`OverlayPolygon`, and writing an :class:`AreaWeightedAssignment`
back through
:meth:`qdrainage.model.gpkg.ModelGeoPackage.write_cn_assignment` /
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_c_assignment`) lives in
:mod:`qdrainage.gui.dock` and is, necessarily, not exercised by this
module's own test suite in a QGIS-free environment.

Manual entry
-------------
A typed-in CN or C is a legitimate alternative to the area-weighted path,
not a lesser one -- :data:`MANUAL_ENTRY_NOTE` / :func:`manual_entry_note`
give the dock a consistent note to record for that case, so
``Catchment.cn_note`` / ``Catchment.runoff_coefficient_note`` always say
*something* about where the number came from, whichever path was used.

The uncovered-gap rule
------------------------
A catchment only partially covered by the landuse layer must never look
identical to a fully-covered one: :class:`AreaWeightedAssignment` always
carries ``covered_fraction`` and ``covered_area_m2`` alongside the value,
and :func:`area_weighted_cn` / :func:`area_weighted_c` always name the gap
in the returned ``note`` when one exists, in plain language, rather than
silently averaging over the covered polygons alone and saying nothing
about the rest of the catchment. The *value* itself is still the weighted
mean of the covered fragments only (there is nothing else it could
sensibly be), but nothing about that computation is allowed to be
invisible to whoever reads the note afterwards.
"""

from __future__ import annotations

import csv
import os
from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple, Union

from .geometry import Polygon, polygon_area, polygon_intersection_area

__all__ = [
    "LOOKUP_RESOURCE_DIR",
    "CN_TABLE_FILENAME",
    "C_TABLE_FILENAME",
    "DEFAULT_COVERAGE_EPSILON_M2",
    "MANUAL_ENTRY_NOTE",
    "LookupTableError",
    "OverlayPolygon",
    "LookupFragment",
    "AreaWeightedAssignment",
    "default_cn_table_path",
    "default_c_table_path",
    "load_cn_table",
    "load_c_table",
    "area_weighted_cn",
    "area_weighted_c",
    "manual_entry_note",
    "lookup_tables_about_text",
]

PathLike = Union[str, "os.PathLike[str]"]

LOOKUP_RESOURCE_DIR = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "resources", "lookup"
)
"""Directory the two shipped CSVs live in: ``qdrainage/resources/lookup/``."""

CN_TABLE_FILENAME = "cn_tr55.csv"
"""Filename of the shipped, TR-55-cited curve-number table."""

C_TABLE_FILENAME = "c_values.csv"
"""Filename of the shipped, indicative runoff-coefficient starter table."""

#: Below this intersection area (square metres), an overlay polygon is
#: treated as not contributing -- the same role as
#: :data:`qdrainage.gui.geometry.DEFAULT_OVERLAP_EPSILON_M2`, and the same
#: value, for the same reason (floating-point noise from polygons that only
#: touch along a shared edge or vertex).
DEFAULT_COVERAGE_EPSILON_M2 = 1e-6

MANUAL_ENTRY_NOTE = "Manually entered value -- not derived from an area-weighted lookup."
"""Derivation note for a directly typed-in CN or C. See :func:`manual_entry_note`
for the parameterised form that also names the value."""

_HYDROLOGIC_SOIL_GROUPS = ("A", "B", "C", "D")


class LookupTableError(Exception):
    """A lookup CSV could not be parsed, or an area-weighted assignment
    could not be completed (a polygon's attributes matched no row of the
    table, or the catchment does not overlap the supplied layer at all).

    Not part of :class:`qdrainage.hydrology.errors.HydrologyError`'s
    hierarchy -- this module lives outside ``qdrainage.hydrology``, the
    same boundary reasoning as
    :class:`qdrainage.model.gpkg.ModelError`.
    """


# ---------------------------------------------------------------------------
# Overlay geometry / result types
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class OverlayPolygon:
    """One polygon of a user-supplied landuse (and, for CN, soil-group)
    layer, in the model CRS.

    Attributes:
        ring: Vertices in order (either winding), per
            :data:`qdrainage.gui.geometry.Polygon`.
        attributes: The feature's attributes as strings, keyed by field
            name. :func:`area_weighted_c` reads ``"land_use"``;
            :func:`area_weighted_cn` reads ``"land_use"`` and
            ``"hydrologic_soil_group"``. Extra keys are ignored, so the
            same feature list can carry whatever else the source layer
            has.
    """

    ring: Polygon
    attributes: Mapping[str, str]


@dataclass(frozen=True)
class LookupFragment:
    """One overlay polygon's contribution to an :class:`AreaWeightedAssignment`."""

    key: Tuple[str, ...]
    """The resolved lookup key that matched this fragment -- ``(land_use,)``
    for C, ``(land_use, hydrologic_soil_group)`` for CN."""

    area_m2: float
    """Intersection area between the catchment and this overlay polygon."""

    value: float
    """The looked-up CN or C for :attr:`key`."""


@dataclass(frozen=True)
class AreaWeightedAssignment:
    """The result of one area-weighted CN or C assignment, with everything
    a reviewer needs to see where the number came from.
    """

    value: float
    """The area-weighted CN or C, over the *covered* fragments only."""

    catchment_area_m2: float
    """The catchment polygon's own area (via
    :func:`qdrainage.gui.geometry.polygon_area`)."""

    covered_area_m2: float
    """Total area of the catchment actually intersected by the overlay
    layer -- always ``<= catchment_area_m2``."""

    covered_fraction: float
    """``covered_area_m2 / catchment_area_m2``, 0-1. **Always populated**,
    including when it is less than 1 -- see the module docstring's
    "uncovered-gap rule". Never silently dropped in favour of just the
    covered-portion average."""

    fragments: Tuple[LookupFragment, ...]
    """Every overlay polygon that contributed, for a detailed audit trail."""

    note: str
    """Untranslated derivation note: source layer, weighting method, and
    the covered fraction (with an explicit gap sentence when
    ``covered_fraction < 1``). The GUI wraps this in ``tr()`` before
    display; it is stored as-is on ``Catchment.cn_note`` /
    ``Catchment.runoff_coefficient_note`` and in ``catchments.cn_note`` /
    ``catchments.runoff_coefficient_note``."""

    @property
    def is_fully_covered(self) -> bool:
        """``True`` when the overlay layer covers the whole catchment
        (within :data:`DEFAULT_COVERAGE_EPSILON_M2`'s tolerance)."""
        return self.covered_fraction >= 1.0 - 1e-9


# ---------------------------------------------------------------------------
# CSV loading
# ---------------------------------------------------------------------------


def default_cn_table_path() -> str:
    """Path to the shipped ``cn_tr55.csv``."""
    return os.path.join(LOOKUP_RESOURCE_DIR, CN_TABLE_FILENAME)


def default_c_table_path() -> str:
    """Path to the shipped ``c_values.csv``."""
    return os.path.join(LOOKUP_RESOURCE_DIR, C_TABLE_FILENAME)


def _read_csv_rows(path: PathLike, caller: str) -> List[List[str]]:
    """Shared CSV reading: strip ``#``-comment lines and blank rows, same
    convention as
    :func:`qdrainage.hydrology.storms.load_scs_dimensionless_curve` and
    :meth:`qdrainage.hydrology.idf.TabulatedIDF.from_csv`.
    """
    try:
        with open(path, "r", newline="", encoding="utf-8") as handle:
            lines = [line for line in handle if not line.lstrip().startswith("#")]
            reader = csv.reader(lines)
            rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    except OSError as exc:
        raise LookupTableError("{0}: could not read {1!r}: {2}".format(caller, path, exc))

    if len(rows) < 2:
        raise LookupTableError("{0}: {1!r} has no data rows".format(caller, path))
    return rows


def load_cn_table(path: Optional[PathLike] = None) -> Dict[Tuple[str, str], float]:
    """Load a two-dimensional CN table: ``(land_use, hydrologic_soil_group) -> cn``.

    Tolerant of user edits: any header order, any set of land-use rows, a
    subset of hydrologic soil groups -- the only requirement is a
    ``land_use``, a ``hydrologic_soil_group`` and a ``curve_number``
    column, by name. Adding a row to the shipped CSV (or pointing this at
    an entirely different file with the same three columns) needs no code
    change.

    Args:
        path: CSV file path. Defaults to the shipped ``cn_tr55.csv``
            (:func:`default_cn_table_path`).

    Returns:
        ``{(land_use, hydrologic_soil_group): curve_number}``, soil group
        upper-cased and both strings stripped of surrounding whitespace.

    Raises:
        LookupTableError: If the file is missing/unreadable, lacks the
            required columns, a row cannot be parsed, a curve number is
            outside 0-100, a soil group is not one of A/B/C/D, or the same
            ``(land_use, hydrologic_soil_group)`` key appears twice with
            different values.
    """
    resolved_path = path if path is not None else default_cn_table_path()
    rows = _read_csv_rows(resolved_path, "load_cn_table")
    header, data_rows = rows[0], rows[1:]

    try:
        land_use_index = header.index("land_use")
        hsg_index = header.index("hydrologic_soil_group")
        cn_index = header.index("curve_number")
    except ValueError as exc:
        raise LookupTableError(
            "load_cn_table: {0!r} must have 'land_use', "
            "'hydrologic_soil_group' and 'curve_number' columns, got header "
            "{1!r}: {2}".format(resolved_path, header, exc)
        )

    table: Dict[Tuple[str, str], float] = {}
    for row in data_rows:
        try:
            land_use = row[land_use_index].strip()
            hsg = row[hsg_index].strip().upper()
            cn = float(row[cn_index])
        except (IndexError, ValueError) as exc:
            raise LookupTableError(
                "load_cn_table: could not parse row {0!r} of {1!r}: "
                "{2}".format(row, resolved_path, exc)
            )
        if hsg not in _HYDROLOGIC_SOIL_GROUPS:
            raise LookupTableError(
                "load_cn_table: row {0!r} of {1!r} has "
                "hydrologic_soil_group {2!r}, expected one of "
                "{3}".format(row, resolved_path, hsg, _HYDROLOGIC_SOIL_GROUPS)
            )
        if not (0.0 <= cn <= 100.0):
            raise LookupTableError(
                "load_cn_table: row {0!r} of {1!r} has curve_number {2!r}, "
                "expected 0-100".format(row, resolved_path, cn)
            )
        key = (land_use, hsg)
        if key in table and table[key] != cn:
            raise LookupTableError(
                "load_cn_table: {0!r} has conflicting curve numbers for "
                "{1!r}: {2!r} and {3!r}".format(resolved_path, key, table[key], cn)
            )
        table[key] = cn

    if not table:
        raise LookupTableError("load_cn_table: {0!r} has no usable data rows".format(resolved_path))
    return table


def load_c_table(path: Optional[PathLike] = None) -> Dict[str, float]:
    """Load a one-dimensional C table: ``land_use -> runoff_coefficient``.

    Tolerant of user edits in the same sense as :func:`load_cn_table`: any
    header order, any set of rows, only ``land_use`` and
    ``runoff_coefficient`` are required by name.

    Args:
        path: CSV file path. Defaults to the shipped ``c_values.csv``
            (:func:`default_c_table_path`).

    Returns:
        ``{land_use: runoff_coefficient}``, land use stripped of
        surrounding whitespace.

    Raises:
        LookupTableError: If the file is missing/unreadable, lacks the
            required columns, a row cannot be parsed, a coefficient is
            outside 0-1, or the same land use appears twice with different
            values.
    """
    resolved_path = path if path is not None else default_c_table_path()
    rows = _read_csv_rows(resolved_path, "load_c_table")
    header, data_rows = rows[0], rows[1:]

    try:
        land_use_index = header.index("land_use")
        c_index = header.index("runoff_coefficient")
    except ValueError as exc:
        raise LookupTableError(
            "load_c_table: {0!r} must have 'land_use' and "
            "'runoff_coefficient' columns, got header {1!r}: "
            "{2}".format(resolved_path, header, exc)
        )

    table: Dict[str, float] = {}
    for row in data_rows:
        try:
            land_use = row[land_use_index].strip()
            c = float(row[c_index])
        except (IndexError, ValueError) as exc:
            raise LookupTableError(
                "load_c_table: could not parse row {0!r} of {1!r}: "
                "{2}".format(row, resolved_path, exc)
            )
        if not (0.0 <= c <= 1.0):
            raise LookupTableError(
                "load_c_table: row {0!r} of {1!r} has runoff_coefficient "
                "{2!r}, expected 0-1".format(row, resolved_path, c)
            )
        if land_use in table and table[land_use] != c:
            raise LookupTableError(
                "load_c_table: {0!r} has conflicting runoff coefficients "
                "for {1!r}: {2!r} and {3!r}".format(
                    resolved_path, land_use, table[land_use], c
                )
            )
        table[land_use] = c

    if not table:
        raise LookupTableError("load_c_table: {0!r} has no usable data rows".format(resolved_path))
    return table


# ---------------------------------------------------------------------------
# Area-weighted assignment
# ---------------------------------------------------------------------------


def _format_note(
    value_label: str,
    source_layer_name: str,
    covered_area_m2: float,
    catchment_area_m2: float,
    covered_fraction: float,
    fragments: Sequence[LookupFragment],
) -> str:
    layer_text = source_layer_name.strip() if source_layer_name and source_layer_name.strip() else "the supplied layer"
    fragment_text = "; ".join(
        "{0} = {1:g} over {2:.1f} m2".format(" / ".join(fragment.key), fragment.value, fragment.area_m2)
        for fragment in fragments
    )
    parts = [
        "Area-weighted {0} from '{1}': {2:.1f} m2 of {3:.1f} m2 catchment "
        "area covered ({4:.1f}%).".format(
            value_label, layer_text, covered_area_m2, catchment_area_m2, covered_fraction * 100.0
        ),
        "Contributing polygons: {0}.".format(fragment_text if fragment_text else "none"),
    ]
    gap_fraction = 1.0 - covered_fraction
    if gap_fraction > 1e-9:
        parts.append(
            "{0:.1f}% of the catchment ({1:.1f} m2) is NOT covered by '{2}' "
            "and was excluded from the weighted average -- the value above "
            "reflects only the covered portion; assign the remainder "
            "manually or extend the layer.".format(
                gap_fraction * 100.0, catchment_area_m2 - covered_area_m2, layer_text
            )
        )
    return " ".join(parts)


def _area_weighted(
    catchment_ring: Polygon,
    overlay_polygons: Sequence[OverlayPolygon],
    lookup: Mapping[Any, float],
    key_fn: Callable[[OverlayPolygon], Any],
    key_label_fn: Callable[[Any], str],
    value_label: str,
    source_layer_name: str,
    epsilon_m2: float,
) -> AreaWeightedAssignment:
    catchment_area = polygon_area(catchment_ring)
    if catchment_area <= 0.0:
        raise LookupTableError(
            "area-weighted {0} assignment: catchment polygon has zero or "
            "negative area".format(value_label)
        )

    fragments: List[LookupFragment] = []
    weighted_sum = 0.0
    covered_area = 0.0
    unmatched: List[str] = []

    for overlay in overlay_polygons:
        area = polygon_intersection_area(catchment_ring, overlay.ring)
        if area <= epsilon_m2:
            continue
        key = key_fn(overlay)
        if key not in lookup:
            unmatched.append(key_label_fn(key))
            continue
        value = lookup[key]
        key_tuple = key if isinstance(key, tuple) else (key,)
        fragments.append(LookupFragment(key=key_tuple, area_m2=area, value=value))
        weighted_sum += area * value
        covered_area += area

    if unmatched:
        raise LookupTableError(
            "area-weighted {0} assignment: no lookup-table entry for "
            "{1} -- add a row to the lookup CSV or fix the layer's "
            "attribute values".format(value_label, "; ".join(sorted(set(unmatched))))
        )

    if covered_area <= 0.0:
        raise LookupTableError(
            "area-weighted {0} assignment: the catchment does not overlap "
            "'{1}' at all -- no {0} could be assigned".format(
                value_label, source_layer_name or "the supplied layer"
            )
        )

    covered_fraction = covered_area / catchment_area
    value = weighted_sum / covered_area

    note = _format_note(
        value_label, source_layer_name, covered_area, catchment_area, covered_fraction, fragments
    )

    return AreaWeightedAssignment(
        value=value,
        catchment_area_m2=catchment_area,
        covered_area_m2=covered_area,
        covered_fraction=covered_fraction,
        fragments=tuple(fragments),
        note=note,
    )


def area_weighted_cn(
    catchment_ring: Polygon,
    overlay_polygons: Sequence[OverlayPolygon],
    cn_table: Mapping[Tuple[str, str], float],
    source_layer_name: str = "",
    epsilon_m2: float = DEFAULT_COVERAGE_EPSILON_M2,
) -> AreaWeightedAssignment:
    """Area-weighted curve number from a combined landuse/soil-group overlay.

    Each :class:`OverlayPolygon` must carry both a ``"land_use"`` and a
    ``"hydrologic_soil_group"`` attribute (A/B/C/D, case-insensitive) --
    QDrainage does not derive soil group from a raster (out of scope for
    v1; see task 4.5's scope fence), so the user's landuse layer must
    already carry it, whether as its own attribute on a combined layer or
    pre-intersected with a separate soil-group layer in QGIS before being
    passed in here.

    Args:
        catchment_ring: The catchment's exterior ring.
        overlay_polygons: The landuse/soil-group layer's polygons
            intersecting (or near) the catchment.
        cn_table: As returned by :func:`load_cn_table`.
        source_layer_name: Layer name, recorded on the result's ``note``.
        epsilon_m2: Intersection areas at or below this do not count as
            coverage; see :data:`DEFAULT_COVERAGE_EPSILON_M2`.

    Returns:
        The weighted CN plus full provenance -- see
        :class:`AreaWeightedAssignment`.

    Raises:
        LookupTableError: If the catchment polygon is degenerate, an
            overlay polygon's ``(land_use, hydrologic_soil_group)`` has no
            entry in ``cn_table``, or the catchment does not overlap the
            layer at all.
    """

    def key_fn(overlay: OverlayPolygon) -> Tuple[str, str]:
        land_use = str(overlay.attributes.get("land_use", "")).strip()
        hsg = str(overlay.attributes.get("hydrologic_soil_group", "")).strip().upper()
        return (land_use, hsg)

    def key_label_fn(key: Tuple[str, str]) -> str:
        return "land_use={0!r}, hydrologic_soil_group={1!r}".format(key[0], key[1])

    return _area_weighted(
        catchment_ring,
        overlay_polygons,
        cn_table,
        key_fn,
        key_label_fn,
        "curve number (CN)",
        source_layer_name,
        epsilon_m2,
    )


def area_weighted_c(
    catchment_ring: Polygon,
    overlay_polygons: Sequence[OverlayPolygon],
    c_table: Mapping[str, float],
    source_layer_name: str = "",
    epsilon_m2: float = DEFAULT_COVERAGE_EPSILON_M2,
) -> AreaWeightedAssignment:
    """Area-weighted Rational-method runoff coefficient from a landuse overlay.

    One-dimensional counterpart of :func:`area_weighted_cn`: each
    :class:`OverlayPolygon` need only carry a ``"land_use"`` attribute.

    Args:
        catchment_ring: The catchment's exterior ring.
        overlay_polygons: The landuse layer's polygons intersecting (or
            near) the catchment.
        c_table: As returned by :func:`load_c_table`.
        source_layer_name: Layer name, recorded on the result's ``note``.
        epsilon_m2: Intersection areas at or below this do not count as
            coverage; see :data:`DEFAULT_COVERAGE_EPSILON_M2`.

    Returns:
        The weighted C plus full provenance -- see
        :class:`AreaWeightedAssignment`.

    Raises:
        LookupTableError: If the catchment polygon is degenerate, an
            overlay polygon's ``land_use`` has no entry in ``c_table``, or
            the catchment does not overlap the layer at all.
    """

    def key_fn(overlay: OverlayPolygon) -> str:
        return str(overlay.attributes.get("land_use", "")).strip()

    def key_label_fn(key: str) -> str:
        return "land_use={0!r}".format(key)

    return _area_weighted(
        catchment_ring,
        overlay_polygons,
        c_table,
        key_fn,
        key_label_fn,
        "runoff coefficient (C)",
        source_layer_name,
        epsilon_m2,
    )


# ---------------------------------------------------------------------------
# Manual entry
# ---------------------------------------------------------------------------


def manual_entry_note(value: float, label: str = "") -> str:
    """Derivation note for a CN or C typed in directly rather than
    area-weighted.

    Args:
        value: The value the user typed in.
        label: Optional prefix (e.g. the catchment name), otherwise the
            note starts directly with "Manually entered value ...".

    Returns:
        An untranslated one-line note, the manual-entry counterpart of
        what :func:`area_weighted_cn` / :func:`area_weighted_c` write.
    """
    body = "Manually entered value {0!r} -- not derived from an area-weighted lookup.".format(value)
    if label:
        return "{0}: {1}".format(label, body)
    return body


# ---------------------------------------------------------------------------
# About-dialog text
# ---------------------------------------------------------------------------


def lookup_tables_about_text() -> str:
    """Text for the plugin's About dialog naming both lookup tables as
    user-verifiable inputs, not software outputs.

    Returned untranslated, as one block; :mod:`qdrainage.gui.about_dialog`
    wraps it in ``tr()`` before display.
    """
    return (
        "Curve numbers (CN) and Rational-method runoff coefficients (C) "
        "assigned in QDrainage -- whether area-weighted from the shipped "
        "lookup tables or typed in by hand -- are user-verifiable inputs, "
        "not software outputs. The shipped cn_tr55.csv is transcribed from "
        "USDA/NRCS Technical Release 55, Table 2-2a, a public-domain "
        "reference table; verify it still matches your own printed or PDF "
        "copy before relying on it for a design that will be submitted to "
        "a regulator. The shipped c_values.csv is only a short indicative "
        "starter set, not an authoritative table -- replace it with values "
        "from your local drainage standard (in the UK, CIRIA C753, The "
        "SuDS Manual, is the usual reference) before using it for anything "
        "that will be reviewed by a client or a regulator. QDrainage does "
        "not verify either table's content on your behalf; that "
        "responsibility stays with the engineer of record. See "
        "docs/lookup-tables.md for the full provenance of both files."
    )
