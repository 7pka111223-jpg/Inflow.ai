"""The QDrainage Processing provider.

Registers every QDrainage algorithm under one "QDrainage" entry in the
Processing Toolbox. This module imports ``qgis.core`` and ``qgis.PyQt`` at
module level and is therefore only ever imported from
:mod:`qdrainage.plugin`, which itself is only imported lazily from
``classFactory`` -- see ``qdrainage/__init__.py``.
"""

from __future__ import annotations

import os
from typing import List

from qgis.core import QgsProcessingAlgorithm, QgsProcessingProvider
from qgis.PyQt.QtCore import QCoreApplication
from qgis.PyQt.QtGui import QIcon

from .catchment_params import DeriveCatchmentParametersAlgorithm
from .csv_export import ExportRunAsCSVAlgorithm
from .depression_mask import DepressionMaskAlgorithm
from .fill_depressions import FillDepressionsAlgorithm
from .flow_accumulation import D8FlowAccumulationAlgorithm
from .flow_arrows import FlowArrowsAlgorithm
from .flow_direction import D8FlowDirectionAlgorithm
from .idf_import import ImportIDFCurveAlgorithm
from .rational_peak import RationalPeakFlowAlgorithm
from .run_analysis import RunAnalysisAlgorithm

__all__ = ["QDrainageProvider"]

PROVIDER_ID = "qdrainage"
"""Stable internal id of the provider; must never change once released, as
it is part of every algorithm's fully-qualified id (``qdrainage:...``)."""


class QDrainageProvider(QgsProcessingProvider):
    """Groups every QDrainage algorithm under one Processing Toolbox entry."""

    def id(self) -> str:  # noqa: A003 - QGIS API name
        """Stable internal provider id used to build algorithm ids."""
        return PROVIDER_ID

    def name(self) -> str:
        """Short, user-facing provider name shown in the Processing Toolbox."""
        return self.tr("QDrainage")

    def longName(self) -> str:
        """Longer provider name shown in the Processing Toolbox's tooltip."""
        return self.tr("QDrainage - SuDS design and urban drainage modelling")

    def icon(self) -> QIcon:
        """Provider icon: the plugin's shipped icon, falling back to the
        default Processing provider icon when no icon file has been added
        yet (the plugin skeleton currently ships an empty icons directory)."""
        icon_path = os.path.join(
            os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
            "resources",
            "icons",
            "qdrainage.png",
        )
        if os.path.isfile(icon_path):
            return QIcon(icon_path)
        return super().icon()

    def loadAlgorithms(self) -> None:
        """Register every QDrainage algorithm with this provider.

        Task 2.2 added :class:`RationalPeakFlowAlgorithm`. Task 3.2 appends
        the four terrain algorithms. Task 3.3 appends
        :class:`FlowArrowsAlgorithm`, which consumes the D8 direction
        raster those algorithms produce. Task 4.3 appends
        :class:`DeriveCatchmentParametersAlgorithm`. Task 5.1 appends
        :class:`ImportIDFCurveAlgorithm`. Task 5.2 appends
        :class:`RunAnalysisAlgorithm`. Task 5.5 appends
        :class:`ExportRunAsCSVAlgorithm`. Later tasks append their algorithms
        here without changing anything above this method.
        """
        algorithms: List[QgsProcessingAlgorithm] = [
            RationalPeakFlowAlgorithm(),
            FillDepressionsAlgorithm(),
            D8FlowDirectionAlgorithm(),
            D8FlowAccumulationAlgorithm(),
            DepressionMaskAlgorithm(),
            FlowArrowsAlgorithm(),
            DeriveCatchmentParametersAlgorithm(),
            ImportIDFCurveAlgorithm(),
            RunAnalysisAlgorithm(),
            ExportRunAsCSVAlgorithm(),
        ]
        for algorithm in algorithms:
            self.addAlgorithm(algorithm)

    def tr(self, message: str) -> str:
        """Translate a user-facing string in the ``QDrainageProvider`` context."""
        return QCoreApplication.translate("QDrainageProvider", message)
