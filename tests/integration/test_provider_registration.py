"""The provider registers, and lists exactly the algorithms it should.

Never executed in this repository's build environment (no QGIS) -- see the
package-level reporting contract in the task this file was built under.

The expected id set is written out explicitly, one literal per algorithm,
rather than derived by counting ``qdrainage/provider/provider.py``'s own
``algorithms`` list or importing anything from it beyond the provider class
and its id -- so silently deleting (or renaming) an algorithm from
``QDrainageProvider.loadAlgorithms`` makes :func:`test_provider_registers_and_lists_every_algorithm`
fail on a set mismatch, not silently pass because both sides shrank
together.
"""

from __future__ import annotations

from qgis.core import QgsApplication

from qdrainage.provider.provider import PROVIDER_ID, QDrainageProvider

EXPECTED_ALGORITHM_NAMES = (
    "rational_peak_flow",
    "fill_depressions",
    "d8_flow_direction",
    "d8_flow_accumulation",
    "depression_mask",
    "flow_direction_arrows",
    "derive_catchment_parameters",
    "import_idf_curve",
    "run_analysis",
    "export_run_csv",
)

EXPECTED_ALGORITHM_IDS = frozenset(
    "{0}:{1}".format(PROVIDER_ID, name) for name in EXPECTED_ALGORITHM_NAMES
)


def test_provider_registers_and_lists_every_algorithm(qgis_app):
    registry = QgsApplication.processingRegistry()
    provider = QDrainageProvider()
    assert registry.addProvider(provider), "QDrainageProvider failed to register"
    try:
        actual_ids = frozenset(algorithm.id() for algorithm in provider.algorithms())
        missing = EXPECTED_ALGORITHM_IDS - actual_ids
        unexpected = actual_ids - EXPECTED_ALGORITHM_IDS
        assert not missing, "algorithm(s) missing from the provider: {0}".format(sorted(missing))
        assert not unexpected, "unexpected algorithm(s) on the provider: {0}".format(
            sorted(unexpected)
        )
        assert len(actual_ids) == len(EXPECTED_ALGORITHM_NAMES), (
            "duplicate algorithm id(s) registered -- two algorithms share a name()"
        )
    finally:
        registry.removeProvider(provider)


def test_provider_metadata_is_sane(qgis_app):
    provider = QDrainageProvider()
    assert provider.id() == "qdrainage"
    assert provider.name()
    assert provider.longName()
    assert provider.icon() is not None


def test_every_algorithm_has_a_display_name_and_help(qgis_app):
    registry = QgsApplication.processingRegistry()
    provider = QDrainageProvider()
    assert registry.addProvider(provider)
    try:
        for algorithm in provider.algorithms():
            assert algorithm.displayName(), algorithm.id()
            assert algorithm.shortHelpString(), algorithm.id()
            assert algorithm.group(), algorithm.id()
    finally:
        registry.removeProvider(provider)
