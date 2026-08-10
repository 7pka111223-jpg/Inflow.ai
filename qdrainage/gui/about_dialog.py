"""The QDrainage "About" dialog.

Minimal by design: task 4.5 needs an About dialog that names the two
lookup tables (:mod:`qdrainage.gui.lookup`) as user-verifiable inputs, not
software outputs (see :func:`qdrainage.gui.lookup.lookup_tables_about_text`
for the actual text and why it is a plain function rather than a literal
in this module -- that keeps it testable without QGIS). A later task
(6.5, the professional-use statement) adds a second paragraph to this same
dialog; nothing here should need to change shape to accommodate that, only
gain another ``QLabel``.

Not exercised by this repository's test suite -- this module imports
``qgis.PyQt`` at module level, the same boundary as the rest of
:mod:`qdrainage.gui.dock`. :func:`qdrainage.gui.lookup.lookup_tables_about_text`,
which supplies every word this dialog displays, *is* tested in
``tests/test_lookup.py``.
"""

from __future__ import annotations

from qgis.PyQt.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QWidget
from typing import Optional

from .lookup import lookup_tables_about_text

__all__ = ["QDrainageAboutDialog"]


class QDrainageAboutDialog(QDialog):
    """A small modal dialog showing what QDrainage is and, in particular,
    that the shipped CN/C lookup tables are inputs the user must verify."""

    def __init__(self, parent: Optional[QWidget] = None) -> None:
        super().__init__(parent)
        self.setWindowTitle(self.tr("About QDrainage"))

        layout = QVBoxLayout(self)

        heading = QLabel(self.tr("QDrainage"), self)
        heading.setWordWrap(True)
        layout.addWidget(heading)

        lookup_text = QLabel(self.tr(lookup_tables_about_text()), self)
        lookup_text.setWordWrap(True)
        layout.addWidget(lookup_text)

        professional_statement = QLabel(
            self.tr(
                "QDrainage is a calculation aid, not a design authority. "
                "All results must be reviewed and verified by a qualified "
                "engineer against the applicable local drainage standard."
            ),
            self,
        )
        professional_statement.setWordWrap(True)
        layout.addWidget(professional_statement)

        close_button = QPushButton(self.tr("Close"), self)
        close_button.clicked.connect(self.accept)
        layout.addWidget(close_button)
