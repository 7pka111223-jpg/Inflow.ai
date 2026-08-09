"""The assumptions strip widget (task 4.4).

A small, always-visible panel in the dock showing the active Tc method,
``Ia`` ratio, AMC state, peak rate factor, climate uplift and any
Tc-floor clamps -- because each of these silently changes the computed
numbers (see :mod:`qdrainage.gui.assumptions_text`'s module docstring).
This widget is deliberately thin: all text is produced by
:mod:`qdrainage.gui.assumptions_text`'s pure functions, wrapped here only
in ``tr()`` and set on a word-wrapped ``QLabel``, following the same
"wrap each already-composed line in ``tr()``" convention
:meth:`~qdrainage.hydrology.scenario.Scenario.describe` documents.

Wiring
-------
:class:`AssumptionsStripWidget` is instantiated once by
:mod:`qdrainage.gui.dock` and added to the dock's layout unconditionally,
so it is visible from the moment the dock is built -- there is no
workflow step that hides it. Before a scenario exists it shows a fixed
placeholder message rather than an empty box. Once task 5.1 (rainfall
panel / scenario editor) and 5.2 (run) exist, whichever code changes the
active scenario or produces a new :class:`~qdrainage.hydrology.results.RunResult`
is expected to call :meth:`set_scenario` or :meth:`set_run_result` so the
strip updates immediately -- that Qt signal wiring does not exist yet
(there is no scenario editor to connect to in this task's scope) and is
**not exercised by this repository's test suite**; only the pure text
this widget renders (:mod:`qdrainage.gui.assumptions_text`) is genuinely
unit tested. See the task's reporting contract.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in.
"""

from __future__ import annotations

from typing import Optional, Sequence

from qgis.PyQt.QtWidgets import QGroupBox, QLabel, QVBoxLayout, QWidget

from ..hydrology.results import RunResult
from ..hydrology.scenario import Scenario
from .assumptions_text import assumptions_strip_lines, clamped_catchment_names

__all__ = ["AssumptionsStripWidget"]


class AssumptionsStripWidget(QGroupBox):
    """Always-visible summary of the assumptions behind the active results.

    Public surface is deliberately small: :meth:`set_scenario`,
    :meth:`set_run_result` and :meth:`clear`. All text composition is
    delegated to :mod:`qdrainage.gui.assumptions_text`; nothing here
    re-derives what a line should say.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setTitle(self.tr("Assumptions"))

        layout = QVBoxLayout(self)
        self._label = QLabel(self)
        self._label.setWordWrap(True)
        layout.addWidget(self._label)

        self.clear()

    def set_scenario(
        self, scenario: Scenario, clamped_catchment_names: Sequence[str] = ()
    ) -> None:
        """Show one scenario's assumptions, plus any Tc-floor clamps.

        Args:
            scenario: The scenario to summarise.
            clamped_catchment_names: Catchment names clamped to the Tc
                floor, normally from
                :func:`~qdrainage.gui.assumptions_text.clamped_catchment_names`
                on the active run. Defaults to empty (e.g. a scenario shown
                before any run has been made), which still renders an
                explicit "no catchments clamped" line rather than nothing.
        """
        lines = assumptions_strip_lines(scenario, clamped_catchment_names)
        self._label.setText("\n".join(self.tr(line) for line in lines))

    def set_run_result(self, run_result: RunResult) -> None:
        """Show the scenario and Tc-floor clamps of a completed run.

        Convenience wrapper around :meth:`set_scenario` that derives the
        clamped-catchment list from the run itself via
        :func:`~qdrainage.gui.assumptions_text.clamped_catchment_names`, so
        a caller holding a :class:`~qdrainage.hydrology.results.RunResult`
        never has to compute that list by hand.
        """
        self.set_scenario(run_result.scenario, clamped_catchment_names(run_result))

    def clear(self) -> None:
        """Reset to the placeholder shown before any scenario is active."""
        self._label.setText(
            self.tr("No scenario active yet. Assumptions will appear here once a run is configured.")
        )
