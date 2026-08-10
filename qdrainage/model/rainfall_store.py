"""The rainfall persistence shape: how :mod:`qdrainage.hydrology.idf` and
:mod:`qdrainage.hydrology.storms` objects map onto the model GeoPackage.

Task 2.1 left ``idf_curves`` and ``storm_profiles`` as generic
``(id, name, kind, source/timestep_min, data_json)`` tables and deliberately
deferred their detailed ``data_json`` payload shape to this task (5.1). This
module *is* that shape -- encode/decode functions between
:class:`~qdrainage.hydrology.idf.IDFCurve` / a resolved storm profile and the
plain dict :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_idf_curve` /
:meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_storm_profile` accept --
plus thin read/write wrappers so a caller can hand over or get back the real
dataclass instead of a raw dict, and a helper for the ``design_events`` table
(schema 4) that a stored return-period set, duration and **climate uplift
multiplier** live in.

**No climate uplift is ever written into an IDF curve's payload.** Uplift is
a :class:`~qdrainage.hydrology.scenario.DesignEvent` field, stored only in
``design_events.climate_uplift``; :func:`encode_idf_curve` never even
receives one. See :mod:`qdrainage.hydrology.scenario`'s module docstring.

Two IDF payload shapes (``kind`` column):

* ``"tabulated"`` -- a :class:`~qdrainage.hydrology.idf.TabulatedIDF` grid:
  ``durations_min``, ``return_periods_yr``, ``intensities_mm_per_hr``.
* ``"coefficient"`` -- a :class:`~qdrainage.hydrology.idf.CoefficientIDF`:
  ``form``, ``valid_duration_range_min``, and one ``coefficients`` entry per
  return period (``return_period_yr``, ``a``, ``b``, ``c``,
  ``rmse_mm_per_hr``).

One storm-profile payload shape (``kind`` column already names the family --
``alternating_block``, ``scs_type_i`` .. ``scs_type_iii``, ``uniform`` or
``user_csv``), reused for both cases the acceptance criteria distinguish
rather than inventing a second serialisation format:

* ``parameters`` -- a small dict of the family's own parameters (e.g.
  ``peak_position`` for alternating block); ``{}`` when the family needs
  none (the four SCS curves, uniform).
* ``ordinates`` -- ``{"time_fraction": [...], "cumulative_fraction": [...]}``
  for a user CSV, read once at import time so the stored model never depends
  on the original file still being at that path; ``None`` for a built-in
  family, whose ordinates are shipped code/data, not something to duplicate
  into every model file.

Standard library only, plus :mod:`qdrainage.hydrology` and this package's own
:mod:`~qdrainage.model.gpkg`. No QGIS, no Qt, no NumPy -- exercised directly
by ``tests/test_rainfall_store.py`` without QGIS, exactly like
:mod:`qdrainage.model.gpkg` itself (``tests/test_no_qgis_imports.py``
enforces it for this whole package).
"""

from __future__ import annotations

import csv
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from ..hydrology.errors import DataFormatError
from ..hydrology.idf import (
    CoefficientIDF,
    IDFCoefficients,
    IDFCurve,
    IDFForm,
    TabulatedIDF,
)
from ..hydrology.scenario import DesignEvent, make_design_events
from ..hydrology.storms import (
    SCS_CURVE_KINDS,
    StormProfile,
    StormProfileKind,
    profile_from_cumulative_curve,
    scs_type_curve_profile,
    uniform_profile,
)
from .gpkg import ModelError, ModelGeoPackage

__all__ = [
    "IDF_KIND_TABULATED",
    "IDF_KIND_COEFFICIENT",
    "encode_idf_curve",
    "decode_idf_curve",
    "write_idf_curve",
    "read_idf_curve",
    "encode_builtin_storm_profile",
    "encode_user_csv_storm_profile",
    "read_ordinate_csv",
    "write_builtin_storm_profile",
    "write_user_csv_storm_profile",
    "resolve_storm_profile",
    "write_design_event_set",
    "read_design_event_set",
]

IDF_KIND_TABULATED = "tabulated"
"""``idf_curves.kind`` for a :class:`~qdrainage.hydrology.idf.TabulatedIDF`."""

IDF_KIND_COEFFICIENT = "coefficient"
"""``idf_curves.kind`` for a :class:`~qdrainage.hydrology.idf.CoefficientIDF`."""


# ---------------------------------------------------------------------------
# IDF curves
# ---------------------------------------------------------------------------


def encode_idf_curve(curve: IDFCurve) -> Tuple[str, Dict[str, Any]]:
    """Encode an :class:`~qdrainage.hydrology.idf.IDFCurve` for storage.

    Args:
        curve: A :class:`~qdrainage.hydrology.idf.TabulatedIDF` or
            :class:`~qdrainage.hydrology.idf.CoefficientIDF`. No climate
            uplift is read from or written into the result -- an
            :class:`~qdrainage.hydrology.idf.IDFCurve` never carries one.

    Returns:
        ``(kind, data)`` ready for
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_idf_curve`.

    Raises:
        ModelError: If ``curve`` is neither known concrete type.
    """
    if isinstance(curve, TabulatedIDF):
        return IDF_KIND_TABULATED, {
            "durations_min": list(curve.durations_min),
            "return_periods_yr": list(curve.return_periods_yr),
            "intensities_mm_per_hr": [
                list(row) for row in curve.intensities_mm_per_hr
            ],
        }
    if isinstance(curve, CoefficientIDF):
        return IDF_KIND_COEFFICIENT, {
            "form": curve.form.value,
            "valid_duration_range_min": list(curve.valid_duration_range_min),
            "coefficients": [
                {
                    "return_period_yr": coeff.return_period_yr,
                    "a": coeff.a,
                    "b": coeff.b,
                    "c": coeff.c,
                    "rmse_mm_per_hr": coeff.rmse_mm_per_hr,
                }
                for coeff in curve.coefficients
            ],
        }
    raise ModelError(
        "encode_idf_curve: unsupported IDFCurve type {0!r} -- expected "
        "TabulatedIDF or CoefficientIDF".format(type(curve).__name__)
    )


def decode_idf_curve(row: Mapping[str, Any]) -> IDFCurve:
    """Decode a row from
    :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_idf_curve` back into an
    :class:`~qdrainage.hydrology.idf.IDFCurve`.

    Args:
        row: The dict :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_idf_curve`
            returns (``id``, ``name``, ``kind``, ``source``, ``data``).

    Returns:
        A :class:`~qdrainage.hydrology.idf.TabulatedIDF` or
        :class:`~qdrainage.hydrology.idf.CoefficientIDF`, matching what
        :func:`encode_idf_curve` was given -- interpolation behaviour
        (including raising :class:`~qdrainage.hydrology.errors.IDFRangeError`
        outside the covered range) is unchanged by the round trip, since
        both are plain frozen dataclasses reconstructed from the same field
        values.

    Raises:
        ModelError: If ``row["kind"]`` is not one this module wrote.
    """
    kind = row["kind"]
    data = row["data"]
    name = row.get("name", "")
    source = row.get("source", "")

    if kind == IDF_KIND_TABULATED:
        return TabulatedIDF(
            durations_min=tuple(data["durations_min"]),
            return_periods_yr=tuple(data["return_periods_yr"]),
            intensities_mm_per_hr=tuple(
                tuple(r) for r in data["intensities_mm_per_hr"]
            ),
            name=name,
            source=source,
        )
    if kind == IDF_KIND_COEFFICIENT:
        form = IDFForm(data["form"])
        coefficients = tuple(
            IDFCoefficients(
                return_period_yr=entry["return_period_yr"],
                form=form,
                a=entry["a"],
                b=entry.get("b", 0.0),
                c=entry.get("c", 1.0),
                rmse_mm_per_hr=entry.get("rmse_mm_per_hr"),
            )
            for entry in data["coefficients"]
        )
        return CoefficientIDF(
            coefficients=coefficients,
            valid_duration_range_min=tuple(data["valid_duration_range_min"]),
            name=name,
            source=source,
        )
    raise ModelError(
        "decode_idf_curve: unrecognised idf_curves.kind {0!r}".format(kind)
    )


def write_idf_curve(model: ModelGeoPackage, curve_id: str, curve: IDFCurve) -> None:
    """Encode and write one :class:`~qdrainage.hydrology.idf.IDFCurve`.

    Args:
        model: The open model.
        curve_id: Unique identifier for the new ``idf_curves`` row.
        curve: The curve to store; its own :attr:`~qdrainage.hydrology.idf.IDFCurve.name`
            and :attr:`~qdrainage.hydrology.idf.IDFCurve.source` are used.
    """
    kind, data = encode_idf_curve(curve)
    model.write_idf_curve(curve_id, curve.name, kind, curve.source, data)


def read_idf_curve(model: ModelGeoPackage, curve_id: str) -> IDFCurve:
    """Read and decode one stored :class:`~qdrainage.hydrology.idf.IDFCurve`.

    Raises:
        KeyError: If no curve has this id.
        ModelError: If the stored ``kind`` is not one this module recognises.
    """
    return decode_idf_curve(model.read_idf_curve(curve_id))


# ---------------------------------------------------------------------------
# Storm profiles
# ---------------------------------------------------------------------------


def encode_builtin_storm_profile(
    peak_position: Optional[float] = None,
) -> Dict[str, Any]:
    """Encode a built-in storm-profile family's own parameters.

    Args:
        peak_position: Alternating-block peak position (0-1); omitted (or
            ``None``) for every other built-in kind, which needs no
            parameters of its own -- the kind plus a duration and timestep
            fully determine it.

    Returns:
        A payload dict for
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_storm_profile`,
        with ``ordinates`` left ``None`` -- a built-in family's shape is
        shipped code/data, not duplicated into the model file.
    """
    parameters: Dict[str, Any] = {}
    if peak_position is not None:
        parameters["peak_position"] = peak_position
    return {"parameters": parameters, "ordinates": None}


def read_ordinate_csv(
    path: Any, delimiter: str = ","
) -> Tuple[Tuple[float, ...], Tuple[float, ...]]:
    """Read a two-column ``time_fraction, cumulative_fraction`` CSV.

    Deliberately a plain read with no validation, resampling or
    interpolation -- it exists only to capture a user CSV's raw ordinates for
    storage (see :func:`encode_user_csv_storm_profile`), as distinct from
    :func:`qdrainage.hydrology.storms.profile_from_csv`, which additionally
    validates and resamples the curve onto a computational timestep; that
    remains the one place a stored profile is turned into something a run
    can consume (see :func:`resolve_storm_profile`).

    Args:
        path: CSV file path.
        delimiter: Field delimiter.

    Returns:
        ``(time_fraction, cumulative_fraction)``, both as read (not
        necessarily monotonic or bounded -- that is checked when the profile
        is later resolved, not here).

    Raises:
        DataFormatError: If the file cannot be read, has fewer than two data
            rows, or a cell is not a number.
    """
    try:
        with open(path, "r", newline="", encoding="utf-8") as handle:
            reader = csv.reader(handle, delimiter=delimiter)
            rows = [row for row in reader if row and any(cell.strip() for cell in row)]
    except OSError as exc:
        raise DataFormatError(
            "read_ordinate_csv: could not read {0!r}: {1}".format(path, exc)
        )

    if not rows:
        raise DataFormatError("read_ordinate_csv: {0!r} has no data rows".format(path))

    first_cell = rows[0][0].strip()
    try:
        float(first_cell)
    except ValueError:
        rows = rows[1:]

    if len(rows) < 2:
        raise DataFormatError(
            "read_ordinate_csv: {0!r} needs at least two data rows".format(path)
        )

    time_fraction: List[float] = []
    cumulative_fraction: List[float] = []
    for row in rows:
        if len(row) < 2:
            raise DataFormatError(
                "read_ordinate_csv: row {0!r} of {1!r} needs two columns".format(
                    row, path
                )
            )
        try:
            time_fraction.append(float(row[0]))
            cumulative_fraction.append(float(row[1]))
        except ValueError as exc:
            raise DataFormatError(
                "read_ordinate_csv: could not parse row {0!r} of {1!r}: "
                "{2}".format(row, path, exc)
            )
    return tuple(time_fraction), tuple(cumulative_fraction)


def encode_user_csv_storm_profile(
    time_fraction: Sequence[float], cumulative_fraction: Sequence[float]
) -> Dict[str, Any]:
    """Encode a user CSV mass curve's raw ordinates for storage.

    Args:
        time_fraction: Ordinate x-values, typically from :func:`read_ordinate_csv`.
        cumulative_fraction: Ordinate y-values, matching ``time_fraction``.

    Returns:
        A payload dict for
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_storm_profile`,
        with ``parameters`` left ``{}`` -- the same shape
        :func:`encode_builtin_storm_profile` returns, just with the other
        field populated, so storage never needed a second format.
    """
    return {
        "parameters": {},
        "ordinates": {
            "time_fraction": list(time_fraction),
            "cumulative_fraction": list(cumulative_fraction),
        },
    }


def write_builtin_storm_profile(
    model: ModelGeoPackage,
    profile_id: str,
    name: str,
    kind: StormProfileKind,
    timestep_min: Optional[float] = None,
    peak_position: Optional[float] = None,
) -> None:
    """Store one built-in storm-profile selection (kind + parameters only).

    Args:
        model: The open model.
        profile_id: Unique identifier for the new ``storm_profiles`` row.
        name: User-facing label.
        kind: Any :class:`~qdrainage.hydrology.storms.StormProfileKind`
            other than :attr:`~qdrainage.hydrology.storms.StormProfileKind.USER_CSV`.
        timestep_min: The intended computational timestep, minutes, if
            already known; may be left ``None`` and chosen later per
            catchment (see :attr:`~qdrainage.hydrology.scenario.Scenario.timestep_min`).
        peak_position: Alternating-block peak position (0-1); ignored for
            every other kind.

    Raises:
        ModelError: If ``kind`` is
            :attr:`~qdrainage.hydrology.storms.StormProfileKind.USER_CSV`
            (use :func:`write_user_csv_storm_profile` instead).
    """
    if kind == StormProfileKind.USER_CSV:
        raise ModelError(
            "write_builtin_storm_profile: kind is USER_CSV -- use "
            "write_user_csv_storm_profile instead"
        )
    data = encode_builtin_storm_profile(peak_position=peak_position)
    model.write_storm_profile(profile_id, name, kind.value, timestep_min, data)


def write_user_csv_storm_profile(
    model: ModelGeoPackage,
    profile_id: str,
    name: str,
    csv_path: Any,
    timestep_min: Optional[float] = None,
    delimiter: str = ",",
) -> None:
    """Read a user mass-curve CSV and store its raw ordinates.

    Args:
        model: The open model.
        profile_id: Unique identifier for the new ``storm_profiles`` row.
        name: User-facing label.
        csv_path: Path to a two-column ``time_fraction, cumulative_fraction``
            CSV (see :func:`read_ordinate_csv`).
        timestep_min: The intended computational timestep, minutes, if
            already known.
        delimiter: Field delimiter.

    Raises:
        DataFormatError: If the CSV cannot be read or parsed.
    """
    time_fraction, cumulative_fraction = read_ordinate_csv(csv_path, delimiter=delimiter)
    data = encode_user_csv_storm_profile(time_fraction, cumulative_fraction)
    model.write_storm_profile(
        profile_id, name, StormProfileKind.USER_CSV.value, timestep_min, data
    )


def resolve_storm_profile(
    row: Mapping[str, Any], timestep_min: float, duration_min: float
) -> StormProfile:
    """Turn a stored storm-profile row into a usable
    :class:`~qdrainage.hydrology.storms.StormProfile`.

    Dispatches on ``row["kind"]``: the four SCS curves and uniform are
    rebuilt from shipped code/data (:func:`~qdrainage.hydrology.storms.scs_type_curve_profile`,
    :func:`~qdrainage.hydrology.storms.uniform_profile`); a user CSV is
    rebuilt from its stored ordinates
    (:func:`~qdrainage.hydrology.storms.profile_from_cumulative_curve`).
    Alternating block additionally needs an
    :class:`~qdrainage.hydrology.idf.IDFCurve` and a return period, which are
    per-run inputs rather than anything stored on the profile row itself --
    build it with :func:`qdrainage.hydrology.scenario.build_storm_profile`
    instead, which is what a run (task 5.2) uses.

    Args:
        row: A dict from
            :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_storm_profile`.
        timestep_min: Output timestep, minutes; must divide ``duration_min``.
        duration_min: Storm duration, minutes.

    Returns:
        A :class:`~qdrainage.hydrology.storms.StormProfile` whose fractions
        sum to 1.

    Raises:
        ModelError: If ``row["kind"]`` is ``alternating_block`` (needs an
            IDF curve, see above) or not otherwise recognised.
    """
    kind = StormProfileKind(row["kind"])
    data = row["data"]

    if kind in SCS_CURVE_KINDS:
        return scs_type_curve_profile(kind, timestep_min, duration_min)
    if kind == StormProfileKind.UNIFORM:
        return uniform_profile(duration_min, timestep_min)
    if kind == StormProfileKind.USER_CSV:
        ordinates = data["ordinates"]
        return profile_from_cumulative_curve(
            tuple(ordinates["time_fraction"]),
            tuple(ordinates["cumulative_fraction"]),
            timestep_min,
            duration_min,
            kind=kind,
            name=row.get("name", ""),
            source="stored user CSV ordinates",
        )
    if kind == StormProfileKind.ALTERNATING_BLOCK:
        raise ModelError(
            "resolve_storm_profile: alternating_block needs an IDF curve "
            "and return period -- use "
            "qdrainage.hydrology.scenario.build_storm_profile instead"
        )
    raise ModelError(
        "resolve_storm_profile: unrecognised storm_profiles.kind {0!r}".format(kind)
    )


# ---------------------------------------------------------------------------
# Design events (schema 4)
# ---------------------------------------------------------------------------


def write_design_event_set(
    model: ModelGeoPackage,
    event_id: str,
    name: str,
    idf_id: str,
    return_periods_yr: Sequence[float],
    duration_min: float,
    climate_uplift: float = 1.0,
    created_at_utc: str = "",
) -> None:
    """Store one design-event definition.

    Thin wrapper around
    :meth:`~qdrainage.model.gpkg.ModelGeoPackage.write_design_event` --
    kept here so the rainfall panel and the Processing algorithm share one
    call site with the rest of this module's persistence helpers.
    """
    model.write_design_event(
        event_id,
        name,
        idf_id,
        return_periods_yr,
        duration_min,
        climate_uplift=climate_uplift,
        created_at_utc=created_at_utc,
    )


def read_design_event_set(
    model: ModelGeoPackage, event_id: str
) -> Tuple[Dict[str, Any], Tuple[DesignEvent, ...]]:
    """Read one stored design-event definition and expand it to events.

    Args:
        model: The open model.
        event_id: Id of the ``design_events`` row.

    Returns:
        ``(row, events)`` -- the raw stored row (as
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_design_event`
        returns it, uplift included) and one
        :class:`~qdrainage.hydrology.scenario.DesignEvent` per return
        period, built via
        :func:`~qdrainage.hydrology.scenario.make_design_events` so the
        expansion logic is not duplicated here.

    Raises:
        KeyError: If no design event has this id.
    """
    row = model.read_design_event(event_id)
    events = make_design_events(
        row["return_periods_yr"], row["duration_min"], row["climate_uplift"]
    )
    return row, events
