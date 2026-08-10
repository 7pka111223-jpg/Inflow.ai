"""The results tabs package (task 5.4): Summary, Hydrographs and Controls.

Split into one module per tab plus a container widget, rather than growing
:mod:`qdrainage.gui.dock` further -- see that module's docstring, "the dock
is getting large".

Pure vs Qt
-----------
This ``__init__`` deliberately imports nothing, so the pure submodules
(:mod:`~qdrainage.gui.results.summary_matrix`,
:mod:`~qdrainage.gui.results.scenario_selector`) can be imported directly in
a QGIS-free environment -- exactly the same pattern
:mod:`qdrainage.gui` itself uses (its ``__init__.py`` is empty for the same
reason). The Qt-backed tab widgets
(:mod:`~qdrainage.gui.results.summary_tab`,
:mod:`~qdrainage.gui.results.hydrographs_tab`,
:mod:`~qdrainage.gui.results.controls_tab`,
:mod:`~qdrainage.gui.results.container`) import ``qgis.PyQt.QtWidgets`` at
module level and so cannot be imported outside QGIS; they are not imported
here for that reason too. Import the specific submodule you need.
"""

from __future__ import annotations
