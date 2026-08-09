"""Shared Processing-provider helpers: the projected-CRS guard.

Every QDrainage Processing algorithm that derives area, slope or length from
a layer's geometry must enforce the same rule: a geographic CRS (degrees)
makes those computations meaningless, so QDrainage refuses to run rather
than warning and continuing. Tasks 3.2, 4.3 and 5.2 all need this identical
check, which is why it lives here instead of being copied into each
algorithm, and task 6.6 verifies it fires on every entry point.

:func:`crs_block_message` is the check's actual decision logic, and it is
deliberately pure Python with **no QGIS import at all**, at module level or
otherwise -- it is *given* the one boolean (``QgsCoordinateReferenceSystem
.isGeographic()``) rather than deriving it, precisely so it can be exercised
by a plain unit test in an environment with no QGIS installed. This module as
a whole therefore stays importable in a bare Python interpreter too:
:func:`require_projected_crs`, the QGIS-facing half, imports ``qgis.core``
lazily inside its own body rather than at the top of the file.
"""

from __future__ import annotations

from typing import Any, Optional

__all__ = ["crs_block_message", "require_projected_crs"]


def crs_block_message(layer_name: str, is_geographic: bool) -> Optional[str]:
    """Decide whether a layer's CRS blocks a QDrainage algorithm.

    Pure decision logic: no QGIS object is touched here. The caller has
    already reduced a ``QgsCoordinateReferenceSystem`` down to the one
    boolean that matters (``isGeographic()``), which is what makes this
    function testable without QGIS installed.

    Args:
        layer_name: Name of the offending layer, for the message.
        is_geographic: Whether the layer's CRS is geographic (angular units,
            degrees) rather than projected (linear units, e.g. metres).

    Returns:
        ``None`` when the CRS is fine (projected) and the algorithm may
        proceed. Otherwise, the exact message :func:`require_projected_crs`
        raises ``QgsProcessingException`` with: it names ``layer_name`` and
        explains that area, slope and length computations are meaningless in
        degrees and that the layer must be reprojected first.
    """
    if not is_geographic:
        return None
    return (
        "Layer '{0}' is in a geographic coordinate reference system "
        "(its units are degrees). Area, slope and length computations are "
        "meaningless in degrees, so this algorithm cannot run on it. "
        "Reproject the layer to a projected CRS (for example a UTM zone or "
        "a national grid) and try again.".format(layer_name)
    )


def require_projected_crs(crs: Any, layer_name: str, feedback: Any = None) -> None:
    """Raise if ``crs`` is geographic -- the hard CRS block.

    Every QDrainage Processing algorithm that computes area, slope or length
    from a layer's geometry must call this before doing any geometry work.
    It never warns and continues: a geographic CRS makes the numbers wrong,
    not merely imprecise, so the algorithm must not proceed at all.

    Args:
        crs: A ``QgsCoordinateReferenceSystem`` -- typically
            ``layer.crs()`` for a map layer or ``source.sourceCrs()`` for a
            ``QgsProcessingFeatureSource``. Only ``isGeographic()`` is used.
        layer_name: Name of the layer being checked, for the message --
            typically ``layer.name()`` or ``source.sourceName()``.
        feedback: Optional ``QgsProcessingFeedback``. When supplied, the
            message is also pushed to it as an error before the exception is
            raised, so it appears in the Processing log even for callers that
            only surface the exception's short form.

    Raises:
        QgsProcessingException: If ``crs.isGeographic()`` is ``True``. The
            message names ``layer_name`` and explains why.
    """
    from qgis.core import QgsProcessingException

    message = crs_block_message(layer_name, crs.isGeographic())
    if message is None:
        return
    if feedback is not None:
        feedback.reportError(message, fatalError=True)
    raise QgsProcessingException(message)
