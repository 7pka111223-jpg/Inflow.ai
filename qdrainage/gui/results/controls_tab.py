"""The Controls tab (task 5.4): inflow summation per control, plus storage.

**Scope fence (see the task): this tab does not compute anything.** Control
connectivity, per-control inflow summation and TR-55 Section 6 storage
sizing are task 6.1's job, not this one's. Until that task lands, every
control (and the "no controls at all" case) renders an explicit,
clearly-marked placeholder line -- **never** a number, and never literally
``"0 m3"`` for storage, which would read as a computed answer ("this
control needs no storage") rather than the true state ("storage has not
been implemented yet"). See the task's scope fence and acceptance notes.

**Not exercised by this repository's test suite** -- this module imports
``qgis.PyQt.QtWidgets`` at module level and so cannot be imported in the
QGIS-free environment this task was built in.
"""

from __future__ import annotations

from typing import Optional

from qgis.PyQt.QtWidgets import QLabel, QVBoxLayout, QWidget

from ...hydrology.results import RunResult

__all__ = ["ControlsTabWidget"]


class ControlsTabWidget(QWidget):
    """Placeholder Controls tab: no stormwater controls exist in this build.

    Public surface mirrors the other two tabs (:meth:`set_run_result`,
    :meth:`clear`) purely so the container can treat all three uniformly;
    neither method changes what is displayed, since there is nothing
    computed here yet regardless of which run is selected.
    """

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)

        layout = QVBoxLayout(self)

        message = QLabel(
            self.tr(
                "No stormwater controls defined yet. Connectivity, "
                "per-control inflow summation and storage sizing (TR-55 "
                "Section 6) arrive with controls in a later release -- this "
                "tab intentionally shows no numbers until that lands."
            ),
            self,
        )
        message.setWordWrap(True)
        layout.addWidget(message)
        layout.addStretch(1)

    def set_run_result(self, run_result: Optional[RunResult]) -> None:
        """No-op: this tab has nothing to compute from a run yet -- see the
        module docstring's scope fence."""
        del run_result  # unused: the placeholder does not vary with the run

    def clear(self) -> None:
        """No-op, for the same reason as :meth:`set_run_result`."""
