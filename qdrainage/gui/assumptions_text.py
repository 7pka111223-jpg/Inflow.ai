"""Assumptions strip text generation: pure logic (task 4.4).

Tc method, ``Ia`` ratio, AMC state, peak rate factor, climate uplift and
storm profile/timestep are all choices that silently change every computed
number (see :mod:`qdrainage.hydrology.scenario`'s module docstring). The
assumptions strip exists so the user always sees which are active;
:func:`~qdrainage.hydrology.scenario.Scenario.describe` already renders
that summary and is reused here verbatim -- **this module does not
implement a second summary function**, it only adds the one thing
``describe()`` cannot know about: which catchments in the active run had
their Tc clamped to the floor (:attr:`~qdrainage.hydrology.tc.TcResult.floored`,
carried onto :attr:`~qdrainage.hydrology.results.CatchmentEventResult.tc_floored`).

Everything here is plain Python operating on
:class:`~qdrainage.hydrology.scenario.Scenario` and
:class:`~qdrainage.hydrology.results.RunResult` -- no ``qgis``, no
``PyQt`` -- so the text these functions produce, including the "nothing
was clamped" case, can be genuinely unit tested. The QWidget that renders
this text lives in :mod:`qdrainage.gui.assumptions_strip` and is not
exercised by this repository's test suite; see that module's docstring.

An empty clamp list must never read as missing information
-------------------------------------------------------------
If no catchment was clamped, :func:`clamped_catchments_line` says so
explicitly (:data:`NO_CLAMPED_CATCHMENTS_TEXT`) rather than contributing an
empty line -- an empty area in the strip would look like the clamp check
was never run, not like it ran and found nothing.

Imports: :mod:`qdrainage.hydrology.results`,
:mod:`qdrainage.hydrology.scenario`. No QGIS, no Qt, no NumPy.
"""

from __future__ import annotations

from typing import List, Sequence, Tuple

from ..hydrology.results import RunResult
from ..hydrology.scenario import Scenario

__all__ = [
    "NO_CLAMPED_CATCHMENTS_TEXT",
    "CLAMPED_CATCHMENTS_PREFIX",
    "clamped_catchment_names",
    "clamped_catchments_line",
    "assumptions_strip_lines",
    "assumptions_strip_text",
]

NO_CLAMPED_CATCHMENTS_TEXT = "Tc floor: no catchments clamped"
"""Rendered when the active run clamped no catchment's Tc to the floor.

Deliberately an explicit statement, not an empty string -- see the module
docstring's "An empty clamp list must never read as missing information".
"""

CLAMPED_CATCHMENTS_PREFIX = "Tc floor clamped: "
"""Prefix for the comma-joined list of clamped catchment names."""


def clamped_catchment_names(run_result: RunResult) -> Tuple[str, ...]:
    """Names of every catchment whose Tc was clamped to the floor in a run.

    Args:
        run_result: The active run.

    Returns:
        Catchment names (not ids) in first-seen order, de-duplicated -- the
        same catchment appears once per return period in
        ``run_result.catchment_results``, but a name must not be repeated
        in the strip just because more than one return period clamped it.
        Empty if nothing in the run was clamped.
    """
    seen = set()
    names: List[str] = []
    for result in run_result.catchment_results:
        if result.tc_floored and result.catchment_name not in seen:
            seen.add(result.catchment_name)
            names.append(result.catchment_name)
    return tuple(names)


def clamped_catchments_line(clamped_names: Sequence[str]) -> str:
    """One line naming every clamped catchment, or saying explicitly none were.

    Args:
        clamped_names: Catchment names, normally from
            :func:`clamped_catchment_names`.

    Returns:
        :data:`NO_CLAMPED_CATCHMENTS_TEXT` if ``clamped_names`` is empty,
        otherwise :data:`CLAMPED_CATCHMENTS_PREFIX` followed by the names
        joined with ``", "``, in the order given.
    """
    if not clamped_names:
        return NO_CLAMPED_CATCHMENTS_TEXT
    return CLAMPED_CATCHMENTS_PREFIX + ", ".join(clamped_names)


def assumptions_strip_lines(
    scenario: Scenario, clamped_names: Sequence[str] = ()
) -> Tuple[str, ...]:
    """Every line the assumptions strip renders for one scenario.

    :meth:`Scenario.describe` supplies the Tc method (with its floor),
    ``Ia`` ratio, AMC state, peak rate factor, climate uplift, storm
    profile and timestep lines; this appends exactly one further line
    naming any catchments clamped to the Tc floor in the active run (see
    :func:`clamped_catchments_line`). This is the **only** place that
    composes the strip's full text -- the module docstring's rule against
    a second summary function applies to callers too: build the strip from
    this, not by re-deriving lines elsewhere.

    Args:
        scenario: The active scenario.
        clamped_names: Catchment names clamped to the Tc floor in the
            active run, normally from :func:`clamped_catchment_names`.
            Defaults to empty, e.g. before any run has been made, in which
            case the strip still explicitly reports "no catchments
            clamped" rather than nothing.

    Returns:
        Untranslated lines; the GUI wraps each in ``tr()`` per
        :meth:`Scenario.describe`'s own convention. Changing any one field
        of ``scenario`` -- or the clamp list -- changes at least one line
        of this output; see ``tests/test_assumptions_text.py``.
    """
    return tuple(scenario.describe()) + (clamped_catchments_line(clamped_names),)


def assumptions_strip_text(
    scenario: Scenario, clamped_names: Sequence[str] = (), separator: str = "\n"
) -> str:
    """Render :func:`assumptions_strip_lines` as one string.

    Args:
        scenario: The active scenario.
        clamped_names: As :func:`assumptions_strip_lines`.
        separator: Joiner between lines; defaults to a newline, suited to a
            word-wrapped ``QLabel``.

    Returns:
        The joined text.
    """
    return separator.join(assumptions_strip_lines(scenario, clamped_names))
