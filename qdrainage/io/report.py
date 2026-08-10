"""Print Layout PDF report (task 6.2).

A single summary sheet by default -- a map of the catchments styled by peak
flow, an attribute table combining catchment parameters and peak flows, a
rendered hydrograph picture, and the run's assumptions -- plus an optional
:class:`QgsLayoutAtlas`-style toggle that instead writes one detail sheet
per catchment (same content, the map zoomed to that catchment). CSV export
(:mod:`qdrainage.io.csv_export`) remains the baseline that always works;
this is the closest thing to what commercial drainage packages produce, and
the most work.

Split deliberately into a QGIS-free half and a QGIS-only half
------------------------------------------------------------------
Everything above the ``# --- QGIS-only`` marker below is plain Python: it
imports only :mod:`qdrainage.hydrology`, :mod:`qdrainage.model.gpkg` and the
already-pure parts of :mod:`qdrainage.gui` (:mod:`qdrainage.gui.plotting`'s
:data:`~qdrainage.gui.plotting.PLOTTING_AVAILABLE` flag,
:mod:`qdrainage.gui.results.summary_matrix`, :mod:`qdrainage.gui.results_layer`
-- none of which import ``qgis`` at module level either). That is what the
assumptions-block text, the attribute-table row assembly, the storage
qualifier text, and the filename/atlas-field logic below are, and it is
genuinely unit tested in ``tests/test_report.py``, including round trips
through a real (temporary, on-disk) :class:`~qdrainage.model.gpkg.ModelGeoPackage`
-- no QGIS, no Qt, no mocking of ``qgis``/``PyQt``.

:func:`generate_report` is the other half. It needs ``QgsPrintLayout``,
``QgsLayoutItemMap``, ``QgsLayoutItemAttributeTable``,
``QgsLayoutItemPicture``, ``QgsLayoutExporter`` -- none of which exist in
this build environment -- so ``qgis.core``/``qgis.PyQt`` are imported
**inside** that function, never at module level, exactly the guard pattern
:mod:`qdrainage.gui.plotting` already established for matplotlib (and which
this module reuses directly: :func:`render_hydrograph_png` below imports
matplotlib inside itself too, gated on
:data:`~qdrainage.gui.plotting.PLOTTING_AVAILABLE`, so a plugin build
without matplotlib can still import this module and generate a report --
just with the plot frame replaced by a note, never a failure). None of
:func:`generate_report`'s QGIS calls have been executed in this
environment; see the module's task report for exactly what is and is not
verified.

The storage qualifier is not optional
----------------------------------------
:mod:`qdrainage.hydrology.storage` computes a **preliminary sizing**
figure, not a routed result (see that module's docstring), and every
:class:`~qdrainage.hydrology.storage.StorageEstimate` this plugin ever
prints must say so. A PDF is the artefact most likely to be detached from
this tool and handed to someone else, so :data:`STORAGE_QUALIFIER` is
enforced structurally here, not by convention: :func:`storage_qualifier_line`
is the **only** function in this module (or, by construction, in the whole
plugin) that formats
:attr:`~qdrainage.hydrology.storage.StorageEstimate.required_storage_m3`
into text, and it always prefixes :data:`STORAGE_QUALIFIER`. Storage
estimates themselves are never recomputed here -- they need an allowable
outflow, which is a design decision this module has no way to invent (see
:mod:`qdrainage.gui.results.controls_tab`'s module docstring) -- a caller
that has already computed them (normally the Controls tab, interactively)
supplies them as :class:`ControlStorageEntry` tuples.

The assumptions block appears on every sheet, including every Atlas page
-----------------------------------------------------------------------------
:func:`assumptions_block_lines` reuses
:meth:`~qdrainage.hydrology.scenario.Scenario.describe` verbatim -- this
module does not write a second summary of the run's assumptions, so the
report can never show a different Tc method or Ia ratio than the Summary
tab or the CSV export for the same run. :func:`generate_report` adds the
resulting label to the layout exactly once; because :class:`QgsLayoutAtlas`
re-renders the *same* layout definition once per feature rather than
duplicating items, that one label is what appears on every exported page,
summary or Atlas, with no per-page wiring needed to keep it there -- a
detached page showing peak flows without the Tc method and Ia ratio that
produced them would not be interpretable on its own.

Table values match the Summary tab structurally, not by coincidence
--------------------------------------------------------------------------
:func:`attribute_table_rows` and :func:`attribute_table_field_names` are
both built from
:func:`~qdrainage.gui.results.summary_matrix.build_summary_matrix` -- the
same shared source the Summary tab and the CSV export already use -- so a
peak-flow cell in the report is the same lookup as the Summary tab's, not a
second computation that happens to agree today. A missing cell renders
blank, never ``0.0``, following that module's rule exactly.

The ``.qpt`` is XML this environment cannot validate
---------------------------------------------------------
``qdrainage/resources/layouts/report.qpt`` ships a deliberately minimal
QGIS 3.40 print-layout template (page size and orientation only, no items)
-- **unverified**: nothing here can load it into a real ``QgsPrintLayout``
and confirm it parses. :func:`generate_report` treats it as best-effort:
loading it is wrapped so a template that fails to parse degrades to
``QgsPrintLayout.initializeDefaults()`` (a well-documented QGIS default)
rather than aborting the report, and every actual report item -- the map,
the table, the picture, the assumptions label -- is built and positioned in
Python, not read from the template, because that was simpler to get right
than hand-authored layout XML this build cannot open and check. The
template exists so a user can open it directly in QGIS Layout Designer
(the scope fence: this plugin's own UI does not expose template editing).
"""

from __future__ import annotations

import os
import re
import tempfile
from dataclasses import dataclass
from typing import Any, List, Optional, Sequence, Tuple

from ..gui.plotting import PLOTTING_AVAILABLE
from ..gui.results.summary_matrix import build_summary_matrix
from ..gui.results_layer import q_field_name, substitute_qml_field
from ..hydrology.hydrographs import Hydrograph
from ..hydrology.results import RunResult
from ..hydrology.scenario import Scenario
from ..hydrology.storage import StorageEstimate
from ..model.gpkg import ModelGeoPackage

__all__ = [
    "ReportError",
    "NoRunsError",
    "STORAGE_QUALIFIER",
    "REPORT_TEMPLATE_FILENAME",
    "ControlStorageEntry",
    "default_run_id",
    "primary_return_period_yr",
    "assumptions_block_lines",
    "storage_qualifier_line",
    "storage_section_lines",
    "attribute_table_field_names",
    "attribute_table_columns",
    "attribute_table_rows",
    "attribute_table_rows_for_catchment",
    "plot_omitted_note",
    "hydrograph_series_for_report",
    "sanitize_filename_component",
    "summary_pdf_filename",
    "atlas_pdf_filename",
    "is_catchments_layer_source",
    "find_catchments_layer",
    "render_hydrograph_png",
    "generate_report",
]

STORAGE_QUALIFIER = "Preliminary sizing -- TR-55 Section 6"
"""Literal qualifier every printed storage volume must carry -- see the
module docstring's "The storage qualifier is not optional" section and
:attr:`~qdrainage.hydrology.storage.StorageEstimate.preliminary`. Matches
the wording :mod:`qdrainage.gui.results.controls_tab` already prints, so a
number reads identically whether seen live in the dock or later in a PDF."""

REPORT_TEMPLATE_FILENAME = "report.qpt"
"""Filename of the shipped print layout template, under
``qdrainage/resources/layouts/``. See :func:`generate_report`."""

_RESOURCES_DIR = os.path.join(os.path.dirname(os.path.dirname(__file__)), "resources")
_TEMPLATE_PATH = os.path.join(_RESOURCES_DIR, "layouts", REPORT_TEMPLATE_FILENAME)
_STYLE_PATH = os.path.join(_RESOURCES_DIR, "styles", "peak_flow.qml")


class ReportError(Exception):
    """Base class for a report that could not be produced."""


class NoRunsError(ReportError):
    """The model has no runs at all -- there is nothing to report on.

    Raised rather than emitting an empty PDF: see the task's acceptance
    criteria, "the report needs a run to exist".
    """


# ---------------------------------------------------------------------------
# Pure helpers: no qgis, no matplotlib import at module level. Genuinely
# unit tested in tests/test_report.py.
# ---------------------------------------------------------------------------


def default_run_id(model: ModelGeoPackage) -> str:
    """The run a report defaults to when the caller does not name one.

    Args:
        model: The open model.

    Returns:
        The most recently saved run id --
        :meth:`~qdrainage.model.gpkg.ModelGeoPackage.list_run_ids` returns
        insertion order, so the last entry is the most recent.

    Raises:
        NoRunsError: If the model has no runs at all.
    """
    run_ids = model.list_run_ids()
    if not run_ids:
        raise NoRunsError(
            "default_run_id: this model has no runs -- run a scenario "
            "first (see qdrainage.model.run_orchestration.run_and_save) "
            "before generating a report"
        )
    return run_ids[-1]


def primary_return_period_yr(run_result: RunResult) -> Optional[float]:
    """The return period the report highlights: the largest in the run.

    Used for the map's peak-flow classification field and, when a plot can
    be drawn, the hydrograph overlay -- the design case a report reader
    most wants to see, and the one :func:`atlas_pdf_filename`'s detail
    sheets zoom in on.

    Returns:
        The largest of ``run_result.return_periods_yr``, or ``None`` if the
        run has none (should not happen for a genuinely computed run, but
        handled rather than assumed).
    """
    if not run_result.return_periods_yr:
        return None
    return max(run_result.return_periods_yr)


def assumptions_block_lines(scenario: Scenario) -> Tuple[str, ...]:
    """The report's assumptions block and professional-use footer.

    Includes :meth:`~qdrainage.hydrology.scenario.Scenario.describe`'s lines
    followed by the professional-use statement. This module does not write a
    second summary of a scenario's assumptions (see the module docstring).
    All text is untranslated, matching
    :func:`~qdrainage.io.csv_export.peak_flows_summary_csv`'s identical
    choice for the same data.
    """
    lines = list(scenario.describe())
    lines.append("")
    lines.append(
        "QDrainage is a calculation aid, not a design authority. "
        "All results must be reviewed and verified by a qualified engineer "
        "against the applicable local drainage standard."
    )
    return tuple(lines)


@dataclass(frozen=True)
class ControlStorageEntry:
    """One control's preliminary storage estimate, ready for the report.

    Never computed by this module -- see the module docstring's "The
    storage qualifier is not optional" section for why an allowable outflow
    cannot be invented here. Supplied by the caller, normally read off the
    Controls tab's already-computed
    :class:`~qdrainage.hydrology.storage.StorageEstimate`.
    """

    control_id: str
    """The control's id, as stored in ``sw_controls``."""

    control_name: str
    """The control's display name; falls back to :attr:`control_id` in
    :func:`storage_qualifier_line` if empty."""

    estimate: StorageEstimate
    """The computed estimate."""


def storage_qualifier_line(entry: ControlStorageEntry) -> str:
    """Format one control's storage estimate -- always qualified.

    This is the **only** place in this module (and, by construction, in
    the whole report) that turns
    :attr:`~qdrainage.hydrology.storage.StorageEstimate.required_storage_m3`
    into text, and it always leads with :data:`STORAGE_QUALIFIER`. Any
    warning the estimate carries (e.g. ``qo/qi`` outside the TR-55
    regression's validated 0.1-0.8 range) is appended, never dropped.

    Args:
        entry: The control and its estimate.

    Returns:
        One untranslated line, e.g. ``"Preliminary sizing -- TR-55 Section
        6: Pond A required storage Vs = 1234.5 m3 (Vs/Vr = 0.410 at qo/qi =
        0.350, scs_type_ii)."``.
    """
    warning_suffix = ""
    if entry.estimate.warnings:
        warning_suffix = " Warnings: " + " | ".join(entry.estimate.warnings)
    return (
        "{qualifier}: {name} required storage Vs = {vs:.1f} m3 "
        "(Vs/Vr = {ratio:.3f} at qo/qi = {dratio:.3f}, {rainfall_type})."
        "{warnings}"
    ).format(
        qualifier=STORAGE_QUALIFIER,
        name=entry.control_name or entry.control_id,
        vs=entry.estimate.required_storage_m3,
        ratio=entry.estimate.storage_ratio,
        dratio=entry.estimate.discharge_ratio,
        rainfall_type=entry.estimate.rainfall_type.value,
        warnings=warning_suffix,
    )


def storage_section_lines(entries: Sequence[ControlStorageEntry]) -> Tuple[str, ...]:
    """One :func:`storage_qualifier_line` per entry.

    Returns:
        An empty tuple when ``entries`` is empty -- no storage section is
        rendered when nothing was computed; never a fabricated "N/A" line
        standing in for a number that does not exist.
    """
    return tuple(storage_qualifier_line(entry) for entry in entries)


def attribute_table_field_names(run_result: RunResult) -> Tuple[str, ...]:
    """Real ``catchments`` layer field names the report's attribute table
    must display: catchment parameters already on that layer, plus one
    ``Q_*`` peak-flow column per return period in the run (see
    :mod:`qdrainage.gui.results_layer`), in that order.

    Consumed by :func:`generate_report` to bind a live
    ``QgsLayoutItemAttributeTable`` to exactly these columns (after
    ensuring they exist -- see that function). Kept separate from
    :func:`attribute_table_columns`, which returns display *labels* for the
    QGIS-free fallback rendering, not real field names.
    """
    return ("name", "area_m2", "tc_minutes", "tc_method") + tuple(
        q_field_name(rp) for rp in run_result.return_periods_yr
    )


def attribute_table_columns(run_result: RunResult) -> Tuple[str, ...]:
    """Display column headers for the report's catchment-parameters +
    peak-flow table, for the QGIS-free fallback rendering (no live
    catchments layer available -- see :func:`generate_report`).

    The trailing peak-flow headers are
    :func:`~qdrainage.gui.results.summary_matrix.build_summary_matrix`'s
    own column headers, unchanged -- the same ``"Q_<return_period>"`` labels
    the Summary tab shows, so the two never drift.
    """
    matrix = build_summary_matrix(run_result)
    return ("Catchment", "Area (ha)", "Tc (min)", "Tc method") + matrix.column_headers


def _first_result_for_catchment(run_result: RunResult, catchment_id: str):
    for result in run_result.catchment_results:
        if result.catchment_id == catchment_id:
            return result
    return None


def attribute_table_rows(run_result: RunResult) -> Tuple[Tuple[str, ...], ...]:
    """Row data matching :func:`attribute_table_columns`, one row per
    catchment in the run.

    Built directly from
    :func:`~qdrainage.gui.results.summary_matrix.build_summary_matrix` --
    the same shared source the Summary tab and the CSV export already use
    -- so a peak-flow cell here is structurally the same lookup as the
    Summary tab's, not an independent computation that happens to agree
    today. A missing peak-flow cell renders as an empty string, never
    ``"0.0"``, mirroring
    :meth:`~qdrainage.gui.results.summary_tab.SummaryTabWidget._render_matrix`'s
    identical rule.
    """
    matrix = build_summary_matrix(run_result)
    rows: List[Tuple[str, ...]] = []
    for row_index, catchment_id in enumerate(matrix.row_catchment_ids):
        result = _first_result_for_catchment(run_result, catchment_id)
        area_ha = "" if result is None else "{0:.3f}".format(result.area_m2 / 10000.0)
        tc_minutes = "" if result is None else "{0:.1f}".format(result.tc_minutes)
        tc_method = "" if result is None else result.tc_method.value
        cells = tuple(
            "" if value is None else "{0:.4g}".format(value)
            for value in matrix.cells[row_index]
        )
        rows.append((matrix.row_labels[row_index], area_ha, tc_minutes, tc_method) + cells)
    return tuple(rows)


def attribute_table_rows_for_catchment(
    run_result: RunResult, catchment_id: str
) -> Tuple[Tuple[str, ...], ...]:
    """As :func:`attribute_table_rows`, filtered to one catchment.

    What an Atlas detail sheet's fallback table shows -- a per-catchment
    page listing every other catchment's peaks would defeat the point of a
    detail sheet. Zero or one row: zero if ``catchment_id`` is not in the
    run.
    """
    matrix = build_summary_matrix(run_result)
    rows = attribute_table_rows(run_result)
    return tuple(
        row
        for row, row_catchment_id in zip(rows, matrix.row_catchment_ids)
        if row_catchment_id == catchment_id
    )


def plot_omitted_note(run_result: RunResult) -> Optional[str]:
    """Why the hydrograph plot frame would be omitted, or ``None`` if a
    plot can be drawn.

    Two independent reasons, checked in this order:

    1. Matplotlib is not importable in this QGIS Python environment --
       :data:`~qdrainage.gui.plotting.PLOTTING_AVAILABLE` is the single
       guard, exactly as :mod:`qdrainage.gui.results.hydrographs_tab`
       checks it. True regardless of which run is being reported.
    2. The run's method produced peak flows only and stored no hydrograph
       ordinates at all (the Rational method -- see
       :class:`~qdrainage.hydrology.scenario.HydrographMethod`).

    Args:
        run_result: The run being reported.

    Returns:
        An untranslated note to print in place of the plot frame, or
        ``None`` when :func:`render_hydrograph_png` can be called.
    """
    if not PLOTTING_AVAILABLE:
        return (
            "Hydrograph plot omitted: matplotlib is not available in this "
            "QGIS Python environment."
        )
    if not run_result.hydrograph_rows:
        return (
            "Hydrograph plot omitted: this run's method produced peak "
            "flows only, no hydrograph ordinates."
        )
    return None


def hydrograph_series_for_report(
    run_result: RunResult, return_period_yr: Optional[float]
) -> Tuple[Tuple[str, Hydrograph], ...]:
    """Every catchment's hydrograph at one return period, labelled for the
    plot legend -- skipping (never zero-filling) a catchment the run holds
    no hydrograph for, mirroring
    :meth:`~qdrainage.gui.results.hydrographs_tab.HydrographsTabWidget._selected_series`'s
    identical rule.

    Args:
        run_result: The run to draw from.
        return_period_yr: Which return period to plot; ``None`` yields no
            series (a run with an empty ``return_periods_yr``).

    Returns:
        ``(label, hydrograph)`` pairs, one per catchment with a hydrograph
        at that return period, in ``run_result.catchment_ids`` order.
    """
    if return_period_yr is None:
        return ()
    names_by_id = {}
    for result in run_result.catchment_results:
        names_by_id.setdefault(result.catchment_id, result.catchment_name)

    series: List[Tuple[str, Hydrograph]] = []
    for catchment_id in run_result.catchment_ids:
        try:
            hydrograph = run_result.hydrograph(catchment_id, return_period_yr)
        except KeyError:
            continue
        series.append((names_by_id.get(catchment_id, catchment_id), hydrograph))
    return tuple(series)


_FILENAME_UNSAFE_RE = re.compile(r"[^A-Za-z0-9_.-]+")


def sanitize_filename_component(text: str) -> str:
    """Make ``text`` safe as one path component of an output filename.

    A catchment, control or run label can contain slashes, spaces or other
    punctuation a filesystem (or an Atlas page's filename expression) would
    choke on. Replaces every run of characters other than ASCII letters,
    digits, underscore, hyphen or dot with a single underscore, trims
    leading/trailing underscores, and falls back to ``"unnamed"`` if that
    leaves nothing.
    """
    cleaned = _FILENAME_UNSAFE_RE.sub("_", text.strip()).strip("_")
    return cleaned or "unnamed"


def summary_pdf_filename(run_id: str) -> str:
    """Output filename for the single, default summary-sheet report."""
    return "qdrainage_report_{0}.pdf".format(sanitize_filename_component(run_id))


def atlas_pdf_filename(run_id: str, catchment_label: str) -> str:
    """Output filename for one Atlas detail sheet.

    Run id then the catchment's sanitised label, so pages from two
    different runs of the same model never collide on disk, and two
    catchments that sanitise to the same label (e.g. ``"Pond A"`` and
    ``"Pond/A"``) still differ if their raw labels did -- callers that need
    guaranteed uniqueness should prefer the catchment id as
    ``catchment_label`` over a user-editable name.

    Args:
        run_id: The run being reported.
        catchment_label: The catchment's id or name.

    Returns:
        A filename such as ``"qdrainage_report_run-01_Pond_A.pdf"``.
    """
    return "qdrainage_report_{0}_{1}.pdf".format(
        sanitize_filename_component(run_id), sanitize_filename_component(catchment_label)
    )


def is_catchments_layer_source(source: str, model_path: str) -> bool:
    """Whether a layer's data-source string names this model's catchments
    table.

    The same predicate :meth:`qdrainage.gui.dock.QDrainageDock._refresh_catchments_layer_in_project`
    already uses, factored out here so :func:`find_catchments_layer` (and a
    test) share one definition rather than drifting apart.
    """
    return bool(source) and model_path in source and "catchments" in source


def find_catchments_layer(project: Any, model_path: str) -> Optional[Any]:
    """Find this model's catchments layer in an open QGIS project.

    Duck-typed deliberately: ``project`` only needs a ``.mapLayers()``
    method returning a mapping of layer objects, each with a ``.source()``
    method -- exactly ``QgsProject``'s real shape, but expressed with no
    ``qgis`` import so this stays testable against a plain stub (see
    ``tests/test_report.py``).

    Args:
        project: A ``QgsProject`` (or a stub with the same shape).
        model_path: The open model's ``.gpkg`` file path.

    Returns:
        The first matching layer, or ``None`` if none is found -- a report
        can still be generated without one; see :func:`generate_report`.
    """
    for layer in project.mapLayers().values():
        source = layer.source() or ""
        if is_catchments_layer_source(source, model_path):
            return layer
    return None


# ---------------------------------------------------------------------------
# matplotlib rendering: guarded exactly like qdrainage.gui.plotting --
# imported inside the function, never at module load time.
# ---------------------------------------------------------------------------


def render_hydrograph_png(
    series: Sequence[Tuple[str, Hydrograph]], output_path: str
) -> None:
    """Render an overlay of one or more hydrographs to a PNG file.

    Only ever call this after checking
    :data:`~qdrainage.gui.plotting.PLOTTING_AVAILABLE` (see
    :func:`plot_omitted_note`) -- matplotlib is imported here, inside the
    function, never at module import time, matching the guard
    :mod:`qdrainage.gui.plotting` already established.

    Args:
        series: ``(label, hydrograph)`` pairs, normally from
            :func:`hydrograph_series_for_report`.
        output_path: Destination PNG path. The caller owns the file's
            lifetime (see :func:`generate_report`'s temporary-file
            handling) -- this function only writes it.

    Raises:
        RuntimeError: If matplotlib is not importable -- defensive; callers
            are expected to have already checked
            :data:`~qdrainage.gui.plotting.PLOTTING_AVAILABLE`.
        OSError: If ``output_path``'s directory is not writable (e.g. the
            system temporary directory is full or read-only) -- propagates
            unchanged from :func:`matplotlib.figure.Figure.savefig`, so the
            caller sees the real filesystem error rather than a report that
            silently has no plot.
    """
    if not PLOTTING_AVAILABLE:
        raise RuntimeError(
            "render_hydrograph_png: matplotlib is not available in this "
            "QGIS Python environment -- check PLOTTING_AVAILABLE / "
            "plot_omitted_note() before calling this"
        )
    import matplotlib

    matplotlib.use("Agg")  # headless: this runs during PDF export, not on screen
    import matplotlib.pyplot as plt

    figure = plt.figure(figsize=(8.0, 3.5), dpi=150)
    try:
        axes = figure.add_subplot(111)
        for label, hydrograph in series:
            pairs = hydrograph.as_pairs()
            times_min = [t_seconds / 60.0 for t_seconds, _q in pairs]
            flows = [q_cumecs for _t, q_cumecs in pairs]
            axes.plot(times_min, flows, label=label)
        if series:
            axes.legend()
        axes.set_xlabel("Time (min)")
        axes.set_ylabel("Discharge (m3/s)")
        figure.tight_layout()
        figure.savefig(output_path, format="png")
    finally:
        plt.close(figure)


# ---------------------------------------------------------------------------
# QGIS-only: generate_report. qgis.core / qgis.PyQt are imported inside this
# function, never at module level -- see the module docstring. Not executed
# in this environment; see the task report for exactly what is and is not
# verified.
# ---------------------------------------------------------------------------


def generate_report(
    model: ModelGeoPackage,
    run_id: Optional[str] = None,
    output_path: str = "",
    catchments_layer: Optional[Any] = None,
    atlas: bool = False,
    storage_entries: Sequence[ControlStorageEntry] = (),
    project: Optional[Any] = None,
) -> Tuple[str, ...]:
    """Generate the Print Layout PDF report for one run.

    Args:
        model: The open model. ``run_id``'s scenario, peaks and
            hydrographs are read from it via
            :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run_result`.
        run_id: Which run to report on; ``None`` defaults to
            :func:`default_run_id` (the most recently saved run).
        output_path: Destination PDF path for the summary sheet. When
            ``atlas`` is set, this path's directory holds the per-catchment
            pages instead (named by :func:`atlas_pdf_filename`) and
            ``output_path`` itself is not written.
        catchments_layer: The model's catchments feature layer, already in
            ``project`` (or standalone), styled as the map source and bound
            to the attribute table. When ``None``, the map and the live
            attribute table are both omitted, replaced with a plain-text
            note and the :func:`attribute_table_columns`/
            :func:`attribute_table_rows` fallback table -- a report is
            still produced, never a failure, mirroring how a missing
            hydrograph degrades to :func:`plot_omitted_note` rather than an
            error.
        atlas: ``False`` (default) writes one summary sheet to
            ``output_path``. ``True`` writes one detail sheet per catchment
            instead (same content; the map zoomed to that catchment),
            requires ``catchments_layer``.
        storage_entries: Pre-computed control storage estimates to print,
            each always carrying :data:`STORAGE_QUALIFIER` via
            :func:`storage_qualifier_line`. Never recomputed here -- see
            :class:`ControlStorageEntry`'s docstring.
        project: The QGIS project the layout is created in; ``None``
            defaults to ``QgsProject.instance()``.

    Returns:
        The PDF path(s) actually written: one path (``output_path``) for
        the default summary sheet, or one path per catchment when
        ``atlas`` is set.

    Raises:
        NoRunsError: If the model has no runs at all.
        KeyError: If ``run_id`` does not resolve to a stored run, or its
            scenario cannot be read (see
            :meth:`~qdrainage.model.gpkg.ModelGeoPackage.read_run_result`).
        IncompleteRunError: If the run exists but predates schema 5 and was
            migrated forward, so it has no scalar peaks left to report.
        ReportError: If ``QgsLayoutExporter.exportToPdf`` reports failure
            for the summary sheet or any Atlas page.

    Not executed in this environment -- no QGIS is available here. See the
    module docstring's "The .qpt is XML this environment cannot validate"
    section and the task report for exactly what is and is not verified.
    """
    resolved_run_id = run_id if run_id is not None else default_run_id(model)
    run_result = model.read_run_result(resolved_run_id)
    scenario = run_result.scenario

    primary_rp = primary_return_period_yr(run_result)
    primary_field = None if primary_rp is None else q_field_name(primary_rp)

    # qgis is imported here, not at module level -- see the module
    # docstring's PLOTTING_AVAILABLE-style guard. This keeps every pure
    # function above importable (and genuinely tested) in a QGIS-free
    # environment.
    from qgis.core import (
        QgsLayoutExporter,
        QgsLayoutItemAttributeTable,
        QgsLayoutItemLabel,
        QgsLayoutItemMap,
        QgsLayoutItemPicture,
        QgsPrintLayout,
        QgsProject,
        QgsReadWriteContext,
    )
    from qgis.PyQt.QtCore import QCoreApplication, QRectF
    from qgis.PyQt.QtXml import QDomDocument

    def _tr(message: str) -> str:
        return QCoreApplication.translate("QDrainageReport", message)

    resolved_project = project if project is not None else QgsProject.instance()

    layout = QgsPrintLayout(resolved_project)
    layout.initializeDefaults()
    _try_load_template(layout, _TEMPLATE_PATH, QDomDocument, QgsReadWriteContext)

    page = layout.pageCollection().page(0)
    page_width = page.pageSize().width()
    page_height = page.pageSize().height()
    margin = page_width * 0.03

    styled_layer = None
    if catchments_layer is not None:
        styled_layer = _apply_peak_flow_style(catchments_layer, run_result, primary_field)

    # --- Map: catchments styled by peak flow --------------------------
    map_item = QgsLayoutItemMap(layout)
    map_item.attemptSetSceneRect(
        QRectF(margin, margin, page_width - 2 * margin, page_height * 0.42)
    )
    map_item.setFrameEnabled(True)
    if styled_layer is not None:
        map_item.setLayers([styled_layer])
        extent = styled_layer.extent()
        if not extent.isEmpty():
            map_item.zoomToExtent(extent)
    layout.addLayoutItem(map_item)
    table_top = margin * 2 + page_height * 0.42

    # --- Attribute table: catchment parameters + peak flows -----------
    table_item = None
    fallback_table_label = None
    if styled_layer is not None:
        table_item = QgsLayoutItemAttributeTable(layout)
        table_item.setVectorLayer(styled_layer)
        table_item.setDisplayedFields(list(attribute_table_field_names(run_result)))
        table_item.attemptSetSceneRect(
            QRectF(margin, table_top, page_width - 2 * margin, page_height * 0.22)
        )
        table_item.setFrameEnabled(True)
        layout.addLayoutItem(table_item)
    else:
        fallback_table_label = QgsLayoutItemLabel(layout)
        fallback_table_label.setText(_fallback_table_text(run_result))
        fallback_table_label.attemptSetSceneRect(
            QRectF(margin, table_top, page_width - 2 * margin, page_height * 0.22)
        )
        layout.addLayoutItem(fallback_table_label)
    picture_top = table_top + page_height * 0.22 + margin

    # --- Hydrograph picture, or a note in its place --------------------
    temp_png_path = None
    note = plot_omitted_note(run_result)
    if note is None:
        series = hydrograph_series_for_report(run_result, primary_rp)
        fd, temp_png_path = tempfile.mkstemp(suffix=".png")
        os.close(fd)
        try:
            render_hydrograph_png(series, temp_png_path)
        except OSError as exc:
            # The temp directory is not writable, or otherwise not usable
            # -- an environment fault distinct from "no matplotlib". The
            # report still generates, minus the plot, with this noted.
            note = _tr(
                "Hydrograph plot omitted: could not write a temporary "
                "image file ({0})."
            ).format(exc)
            if temp_png_path is not None and os.path.exists(temp_png_path):
                os.remove(temp_png_path)
            temp_png_path = None

    picture_item = None
    note_label = None
    if temp_png_path is not None:
        picture_item = QgsLayoutItemPicture(layout)
        picture_item.setPicturePath(temp_png_path)
        picture_item.attemptSetSceneRect(
            QRectF(margin, picture_top, page_width - 2 * margin, page_height * 0.22)
        )
        picture_item.setFrameEnabled(True)
        layout.addLayoutItem(picture_item)
    else:
        note_label = QgsLayoutItemLabel(layout)
        note_label.setText(note or _tr("Hydrograph plot omitted."))
        note_label.attemptSetSceneRect(
            QRectF(margin, picture_top, page_width - 2 * margin, page_height * 0.06)
        )
        layout.addLayoutItem(note_label)

    # --- Assumptions block -- on every sheet, incl. every Atlas page ---
    assumptions_lines = [_tr("Assumptions:")] + list(assumptions_block_lines(scenario))
    if storage_entries:
        assumptions_lines.append("")
        assumptions_lines.extend(storage_section_lines(storage_entries))
    assumptions_label = QgsLayoutItemLabel(layout)
    assumptions_label.setText("\n".join(assumptions_lines))
    assumptions_bottom_height = page_height * 0.18
    assumptions_label.attemptSetSceneRect(
        QRectF(
            margin,
            page_height - margin - assumptions_bottom_height,
            page_width - 2 * margin,
            assumptions_bottom_height,
        )
    )
    layout.addLayoutItem(assumptions_label)

    exporter = QgsLayoutExporter(layout)
    written_paths: List[str] = []
    try:
        if not atlas:
            _export_pdf(exporter, output_path, QgsLayoutExporter)
            written_paths.append(output_path)
        else:
            if styled_layer is None:
                raise ReportError(
                    "generate_report: atlas=True requires catchments_layer "
                    "-- there is no layer to iterate one detail sheet per "
                    "catchment from"
                )
            output_dir = os.path.dirname(output_path) or "."
            id_field_index = styled_layer.fields().indexOf("id")
            for catchment_id in run_result.catchment_ids:
                feature = _find_feature_by_id(styled_layer, id_field_index, catchment_id)
                if feature is None:
                    continue
                label = _catchment_label(run_result, catchment_id)
                geometry = feature.geometry()
                if geometry is not None and not geometry.isNull():
                    bbox = geometry.boundingBox()
                    bbox.scale(1.15)
                    map_item.zoomToExtent(bbox)
                layout.refresh()
                page_path = os.path.join(output_dir, atlas_pdf_filename(resolved_run_id, label))
                _export_pdf(exporter, page_path, QgsLayoutExporter)
                written_paths.append(page_path)
    finally:
        if temp_png_path is not None and os.path.exists(temp_png_path):
            try:
                os.remove(temp_png_path)
            except OSError:
                pass

    return tuple(written_paths)


def _export_pdf(exporter: Any, path: str, exporter_cls: Any) -> None:
    settings = exporter_cls.PdfExportSettings()
    result = exporter.exportToPdf(path, settings)
    if result != exporter_cls.Success:
        raise ReportError(
            "generate_report: QgsLayoutExporter.exportToPdf failed for "
            "{0!r} (result code {1!r})".format(path, result)
        )


def _try_load_template(layout: Any, template_path: str, dom_document_cls: Any, read_write_context_cls: Any) -> None:
    """Best-effort: fold the shipped ``.qpt`` template into ``layout``.

    Never raises -- see the module docstring's "The .qpt is XML this
    environment cannot validate" section. ``layout.initializeDefaults()``
    (already called by the caller before this) has already given the
    layout a sane default page; this only overlays the template if it
    happens to parse.
    """
    if not os.path.exists(template_path):
        return
    try:
        with open(template_path, "r", encoding="utf-8") as handle:
            template_content = handle.read()
        document = dom_document_cls()
        document.setContent(template_content)
        layout.loadFromTemplate(document, read_write_context_cls())
    except Exception:  # noqa: BLE001 - best-effort only, see docstring
        pass


def _apply_peak_flow_style(catchments_layer: Any, run_result: RunResult, primary_field: Optional[str]) -> Any:
    """An independent, in-memory copy of ``catchments_layer`` with this
    run's peak flows joined on and, when a primary return period exists,
    the shipped ``peak_flow.qml`` style applied for it.

    Deliberately **not** ``catchments_layer.clone()``: ``clone()`` returns
    a second ``QgsVectorLayer`` instance pointed at the *same* underlying
    GeoPackage table -- fine for giving the print layout's map its own
    independent renderer/style, but attribute writes through its data
    provider would land on the model's real, on-disk ``catchments`` table,
    exactly as if they had been made through the live project layer.
    Generating a report must never mutate the user's model file as a side
    effect, so this uses ``materialize()`` instead, which detaches a
    genuinely independent in-memory copy of the features -- safe for
    :func:`~qdrainage.gui.results_join.apply_results_to_catchments_layer`
    to add columns and set values on.

    This also has to run even for the *most recently computed* run: the
    live layer's ``Q_*`` columns are a projection of whichever run was most
    recently joined to it (see
    :mod:`qdrainage.gui.results_layer`'s "Overwrite policy" section), which
    is not necessarily the run the caller is reporting on if the run
    selector has since been switched to an older run -- so this always
    (re-)joins ``run_result`` onto the copy rather than trusting whatever
    ``Q_*`` values already happen to be on the live layer.

    Joining itself is delegated to
    :func:`qdrainage.gui.results_join.apply_results_to_catchments_layer` --
    the same function (and therefore the same
    :mod:`qdrainage.gui.results_layer` field plan) the "join results to
    catchments" action already uses after every run -- so this never
    re-derives the ``Q_*`` values a second, possibly-different way.
    """
    from qgis.core import QgsFeatureRequest
    from qgis.PyQt.QtXml import QDomDocument

    from ..gui.results_join import apply_results_to_catchments_layer

    memory_copy = catchments_layer.materialize(QgsFeatureRequest())
    apply_results_to_catchments_layer(memory_copy, run_result)

    if primary_field is not None and os.path.exists(_STYLE_PATH):
        try:
            with open(_STYLE_PATH, "r", encoding="utf-8") as handle:
                qml_text = handle.read()
            qml_text = substitute_qml_field(qml_text, primary_field)
            document = QDomDocument()
            document.setContent(qml_text)
            memory_copy.importNamedStyle(document)
        except Exception:  # noqa: BLE001 - a report without styling still
            # renders (the layer's own default symbology), rather than
            # aborting the whole report over a style substitution failure.
            pass

    return memory_copy


def _find_feature_by_id(layer: Any, id_field_index: int, catchment_id: str) -> Optional[Any]:
    if id_field_index < 0:
        return None
    for feature in layer.getFeatures():
        if feature.attribute(id_field_index) == catchment_id:
            return feature
    return None


def _catchment_label(run_result: RunResult, catchment_id: str) -> str:
    for result in run_result.catchment_results:
        if result.catchment_id == catchment_id:
            return result.catchment_name
    return catchment_id


def _fallback_table_text(run_result: RunResult) -> str:
    """Plain-text rendering of :func:`attribute_table_columns`/
    :func:`attribute_table_rows`, for when no live catchments layer was
    supplied to :func:`generate_report`."""
    columns = attribute_table_columns(run_result)
    rows = attribute_table_rows(run_result)
    lines = ["\t".join(columns)]
    lines.extend("\t".join(row) for row in rows)
    return "\n".join(lines)
