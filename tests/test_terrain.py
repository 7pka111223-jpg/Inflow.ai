"""Tests for :mod:`qdrainage.terrain`.

These tests are written on the assumption that **a naive implementation
passes a naive test**. A wrong D8 routine does not crash: it produces
plausible arrows and plausible catchments, and every catchment area, slope,
longest flow path and therefore every peak flow downstream of it is quietly
wrong. So the suite is built around the failure modes that produce
*plausible* output:

* **Raw drop instead of slope.** Two tests place a diagonal neighbour whose
  drop is larger but whose gradient is smaller (and vice versa); an
  implementation that forgets to divide the diagonals by the true diagonal
  spacing picks the wrong one in exactly one of them.
* **Tie-breaking by loop order.** Ties are set up between directions whose
  canonical order differs from the order a row-major neighbour loop would
  visit them in, so "first found wins" gives a different, equally plausible
  answer. The reference implementation used for the cross-checks deliberately
  visits neighbours in a scrambled order and takes the tie-break from the code
  table, so agreeing with it means the tie-break really is a property of the
  table.
* **Memory-layout dependence.** Determinism is checked across a C-ordered
  array, a Fortran-ordered array and a strided view of the same values, not
  merely by running twice in one process.
* **Epsilon that rounds away.** The strict-descent property is asserted at
  3000 m, where a float32 ULP is 2.4e-4 and a too-small increment silently
  does nothing.
* **Nodata treated as elevation zero, or as a wall.** One test gives a cell a
  nodata neighbour and a real descent, and asserts it takes the real descent
  (a zero-elevation void would look like a 10 m drop); another leaves a cell
  no escape but the void and asserts it drains into it.
* **Independent references.** Depression filling is cross-checked against an
  iterative relaxation fill -- a completely different algorithm -- and D8 and
  accumulation against brute-force per-cell implementations, on grids
  quantised to half-metres so exact ties are everywhere.
"""

from __future__ import annotations

import math
import time

import numpy as np
import pytest

from qdrainage.terrain import (
    DEFAULT_EPSILON,
    D8_CANONICAL_ORDER,
    D8_OFFSETS,
    D8_ROTATION_DEGREES,
    EAST,
    InvalidGridError,
    InvalidParameterError,
    NO_FLOW,
    NORTH,
    NORTHEAST,
    NORTHWEST,
    SOUTH,
    SOUTHEAST,
    SOUTHWEST,
    TerrainCancelledError,
    WEST,
    analyse_dem,
    canonical_index,
    fill_depressions,
    flow_accumulation,
    flow_direction,
    flow_receivers,
    offset_for_code,
    rotation_degrees,
)
from qdrainage.terrain.fill import _keys_from_float32

# ---------------------------------------------------------------------------
# Independent reference implementations
#
# None of these share code with the package under test. They are slow,
# obvious, and written to a different shape on purpose.
# ---------------------------------------------------------------------------

# A deliberately scrambled neighbour visiting order. Any implementation whose
# tie-break comes from its loop order rather than from the canonical code
# table disagrees with this reference.
_SCRAMBLED_ORDER = (5, 2, 7, 0, 4, 1, 6, 3)


def reference_flow_direction(dem, cellsize_x=1.0, cellsize_y=None):
    """Brute-force D8, one Python loop per cell, float32 arithmetic throughout.

    Implements the documented rules directly: steepest descent per unit
    distance; ties to the lowest canonical index; an undecided edge cell
    drains along its outward normal (north over south and west over east on a
    one-cell-thick grid); an undecided interior cell drains into its
    lowest-index nodata neighbour; otherwise code 0.
    """
    grid = np.ascontiguousarray(dem, dtype=np.float32)
    rows, cols = grid.shape
    size_x = np.float32(cellsize_x)
    size_y = np.float32(cellsize_x if cellsize_y is None else cellsize_y)
    diagonal = np.float32(math.hypot(float(size_x), float(size_y)))
    distances = (
        size_x,
        diagonal,
        size_y,
        diagonal,
        size_x,
        diagonal,
        size_y,
        diagonal,
    )
    voids = np.isnan(grid)
    out = np.zeros((rows, cols), dtype=np.uint8)

    for row in range(rows):
        for col in range(cols):
            if voids[row, col]:
                continue
            best_slope = None
            best_index = None
            for index in _SCRAMBLED_ORDER:
                dr, dc = D8_OFFSETS[index]
                nr, nc = row + dr, col + dc
                if not (0 <= nr < rows and 0 <= nc < cols):
                    continue
                if voids[nr, nc]:
                    continue
                slope = (grid[row, col] - grid[nr, nc]) / distances[index]
                if not slope > np.float32(0.0):
                    continue
                if (
                    best_slope is None
                    or slope > best_slope
                    or (slope == best_slope and index < best_index)
                ):
                    best_slope, best_index = slope, index
            if best_index is not None:
                out[row, col] = D8_CANONICAL_ORDER[best_index]
                continue

            # No descent. Edge first, along the outward normal.
            dr = -1 if row == 0 else (1 if row == rows - 1 else 0)
            dc = -1 if col == 0 else (1 if col == cols - 1 else 0)
            if (dr, dc) != (0, 0):
                out[row, col] = D8_CANONICAL_ORDER[D8_OFFSETS.index((dr, dc))]
                continue

            # Then into the lowest-index nodata neighbour, if any.
            for index in _SCRAMBLED_ORDER:
                ndr, ndc = D8_OFFSETS[index]
                nr, nc = row + ndr, col + ndc
                if not (0 <= nr < rows and 0 <= nc < cols):
                    continue
                if not voids[nr, nc]:
                    continue
                code = D8_CANONICAL_ORDER[index]
                if out[row, col] == 0 or index < canonical_index(out[row, col]):
                    out[row, col] = code
    return out


def reference_flow_accumulation(direction, nodata_mask=None):
    """Brute-force accumulation: walk downstream from every cell, adding one.

    Quadratic and recursion-free, so it agrees with the real implementation
    only if the real one really is a correct topological accumulation.
    """
    codes = np.asarray(direction, dtype=np.uint8)
    rows, cols = codes.shape
    voids = (
        np.zeros((rows, cols), dtype=bool)
        if nodata_mask is None
        else np.asarray(nodata_mask, dtype=bool)
    )
    out = np.zeros((rows, cols), dtype=np.float64)
    for row in range(rows):
        for col in range(cols):
            if voids[row, col]:
                continue
            r, c = row, col
            for _ in range(rows * cols + 1):
                out[r, c] += 1.0
                code = int(codes[r, c])
                if code == NO_FLOW:
                    break
                dr, dc = offset_for_code(code)
                nr, nc = r + dr, c + dc
                if not (0 <= nr < rows and 0 <= nc < cols):
                    break
                if voids[nr, nc]:
                    break
                r, c = nr, nc
            else:  # pragma: no cover - only reachable if a cycle exists
                raise AssertionError("reference walk did not terminate")
    out[voids] = np.nan
    return out


def reference_classic_fill(dem):
    """Classic (non-epsilon) depression fill by iterative relaxation.

    A completely different algorithm from priority flooding: start every
    interior cell at ``+inf`` with the grid edge pinned to its own elevation,
    then repeatedly set each cell to ``max(z, min(neighbours))`` until nothing
    changes. The fixed point is the classic filled surface -- flat ponds, no
    epsilon -- which bounds what the epsilon fill is allowed to produce.
    """
    grid = np.asarray(dem, dtype=np.float64)
    rows, cols = grid.shape
    water = np.full((rows, cols), np.inf)
    water[0, :] = grid[0, :]
    water[rows - 1, :] = grid[rows - 1, :]
    water[:, 0] = grid[:, 0]
    water[:, cols - 1] = grid[:, cols - 1]

    changed = True
    while changed:
        changed = False
        for row in range(1, rows - 1):
            for col in range(1, cols - 1):
                lowest = min(
                    water[row + dr, col + dc] for dr, dc in D8_OFFSETS
                )
                value = max(grid[row, col], lowest)
                if value < water[row, col]:
                    water[row, col] = value
                    changed = True
    return water


# ---------------------------------------------------------------------------
# The hand-worked 5x5 case
#
# A plane descending to the south-east in steps of 2 m, with a single pit
# gouged out of the middle: (2, 2) should be 22 on the plane and is 5.
# ---------------------------------------------------------------------------

PIT_DEM = np.array(
    [
        [30.0, 28.0, 26.0, 24.0, 22.0],
        [28.0, 26.0, 24.0, 22.0, 20.0],
        [26.0, 24.0, 5.0, 20.0, 18.0],
        [24.0, 22.0, 20.0, 18.0, 16.0],
        [22.0, 20.0, 18.0, 16.0, 14.0],
    ],
    dtype=np.float32,
)


def test_five_by_five_filled_surface_is_exact():
    """The pit fills to one epsilon above the cell the flood reached it from.

    Worked by hand. Every boundary cell is a seed at its own elevation. The
    flood reaches the pit at (2, 2) from (3, 3), whose elevation is 18 and
    which is itself never raised, so the pit becomes ``float32(18 + 1e-3)``
    and nothing else moves: (2, 2) is the only cell in the grid with no
    strictly lower neighbour, and every other interior cell already sits above
    the level the flood arrives at.
    """
    result = fill_depressions(PIT_DEM)

    expected = PIT_DEM.copy()
    expected[2, 2] = np.float32(18.001)

    np.testing.assert_array_equal(result.filled, expected)

    expected_mask = np.zeros((5, 5), dtype=bool)
    expected_mask[2, 2] = True
    np.testing.assert_array_equal(result.depression_mask, expected_mask)
    assert result.epsilon == DEFAULT_EPSILON


def test_five_by_five_direction_codes_are_exact():
    """The exact D8 code array of the conditioned 5x5, worked by hand.

    On a plane falling 2 m per cell south and east, the south-east diagonal
    wins everywhere it exists: its drop is 4 m over 1.4142 m (slope 2.83)
    against 2 m over 1 m (slope 2.00) for the cardinals. The exceptions are
    the two cells feeding the pit -- (1, 2) drops 5.999 m due south into it
    and (2, 1) drops 5.999 m due east into it, both beating any diagonal --
    the pit itself, which escapes south-east down the 1 mm epsilon gradient to
    (3, 3), the last column and last row, which have no south-east neighbour,
    and the bottom-right corner, which has no descent at all and so drains off
    the map along its outward diagonal.
    """
    filled = fill_depressions(PIT_DEM).filled
    direction = flow_direction(filled, 1.0)

    expected = np.array(
        [
            [SOUTHEAST, SOUTHEAST, SOUTHEAST, SOUTHEAST, SOUTH],
            [SOUTHEAST, SOUTHEAST, SOUTH, SOUTHEAST, SOUTH],
            [SOUTHEAST, EAST, SOUTHEAST, SOUTHEAST, SOUTH],
            [SOUTHEAST, SOUTHEAST, SOUTHEAST, SOUTHEAST, SOUTH],
            [EAST, EAST, EAST, EAST, SOUTHEAST],
        ],
        dtype=np.uint8,
    )
    np.testing.assert_array_equal(direction, expected)


def test_five_by_five_accumulation_is_exact():
    """Inclusive upstream cell counts for the same grid, added up by hand.

    Everything converges on the bottom-right corner, so it carries all 25
    cells; the pit at (2, 2) carries itself plus (1, 1), (1, 2) and (2, 1)
    with their own upstream cells, which is 7.
    """
    filled = fill_depressions(PIT_DEM).filled
    direction = flow_direction(filled, 1.0)
    accumulated = flow_accumulation(direction)

    expected = np.array(
        [
            [1, 1, 1, 1, 1],
            [1, 2, 2, 2, 3],
            [1, 2, 7, 1, 6],
            [1, 2, 1, 8, 8],
            [1, 3, 6, 8, 25],
        ],
        dtype=np.float64,
    )
    np.testing.assert_array_equal(accumulated, expected)


def test_five_by_five_accumulation_excluding_self_matches_esri():
    """``include_self=False`` is uniformly one less: ESRI's convention."""
    filled = fill_depressions(PIT_DEM).filled
    direction = flow_direction(filled, 1.0)
    inclusive = flow_accumulation(direction)
    exclusive = flow_accumulation(direction, include_self=False)
    np.testing.assert_array_equal(exclusive, inclusive - 1.0)


# ---------------------------------------------------------------------------
# Dtypes
# ---------------------------------------------------------------------------


def test_dtypes_are_float32_uint8_and_bool():
    result = fill_depressions(PIT_DEM)
    direction = flow_direction(result.filled)
    accumulated = flow_accumulation(direction)

    assert result.filled.dtype == np.float32
    assert result.depression_mask.dtype == np.bool_
    assert direction.dtype == np.uint8
    # Accumulation is float64 on purpose: float32 stops counting exactly at
    # 16.7 million cells, which a 20-million-cell DEM reaches at its outlet.
    assert accumulated.dtype == np.float64


def test_float64_and_integer_inputs_are_narrowed_to_float32():
    for dtype in (np.float64, np.int32, np.int16):
        result = fill_depressions(PIT_DEM.astype(dtype))
        assert result.filled.dtype == np.float32
        assert flow_direction(result.filled).dtype == np.uint8


def test_analyse_dem_returns_the_same_dtypes():
    analysis = analyse_dem(PIT_DEM, 1.0)
    assert analysis.filled.dtype == np.float32
    assert analysis.direction.dtype == np.uint8
    assert analysis.accumulation.dtype == np.float64
    assert analysis.depression_mask.dtype == np.bool_


def test_inputs_are_never_modified():
    original = PIT_DEM.copy()
    with_sentinel = PIT_DEM.copy()
    with_sentinel[0, 0] = -9999.0
    sentinel_copy = with_sentinel.copy()

    analyse_dem(PIT_DEM, 1.0)
    analyse_dem(with_sentinel, 1.0, nodata=-9999.0)

    np.testing.assert_array_equal(PIT_DEM, original)
    np.testing.assert_array_equal(with_sentinel, sentinel_copy)


# ---------------------------------------------------------------------------
# Tie-breaking
# ---------------------------------------------------------------------------


def test_tie_between_north_and_east_picks_east():
    """Equal descent north and east resolves to east: canonical index 0 < 6.

    This is the discriminating case. A neighbour loop written in row-major
    order visits north-west, north, north-east, west, east, ... so "first
    found wins" answers north, which is just as plausible on a map and just as
    wrong. The canonical order is E, SE, S, SW, W, NW, N, NE, so east wins.
    """
    dem = np.array(
        [
            [20.0, 9.0, 20.0],
            [20.0, 10.0, 9.0],
            [20.0, 20.0, 20.0],
        ],
        dtype=np.float32,
    )
    direction = flow_direction(dem, 1.0)
    assert direction[1, 1] == EAST
    assert direction[1, 1] != NORTH


def test_tie_between_southeast_and_northeast_picks_southeast():
    """Equal diagonal descent resolves to south-east: canonical index 1 < 7."""
    dem = np.array(
        [
            [20.0, 20.0, 9.0],
            [20.0, 10.0, 20.0],
            [20.0, 20.0, 9.0],
        ],
        dtype=np.float32,
    )
    direction = flow_direction(dem, 1.0)
    assert direction[1, 1] == SOUTHEAST
    assert direction[1, 1] != NORTHEAST


def test_four_way_tie_on_a_plateau_picks_the_lowest_canonical_index():
    """A cell equidistant above four cardinal neighbours drains east.

    A flat DEM conditioned by the epsilon fill leaves exactly this: the last
    cell raised sits 1 mm above all four of its cardinal neighbours and
    0.7 mm per metre above the diagonals, so the cardinals tie four ways and
    the lowest canonical index -- east -- takes it.
    """
    flat = np.full((5, 5), 100.0, dtype=np.float32)
    filled = fill_depressions(flat).filled
    direction = flow_direction(filled, 1.0)

    # The centre is the last cell the flood reaches, one epsilon above all of
    # its neighbours' 100.001.
    assert filled[2, 2] > filled[1, 2]
    assert filled[1, 2] == filled[2, 1] == filled[2, 3] == filled[3, 2]
    assert direction[2, 2] == EAST


def test_tie_break_is_independent_of_which_pair_of_directions_ties():
    """Every pairwise tie resolves to the lower canonical index.

    Built one pair at a time: a centre cell one metre above exactly two
    neighbours at the same distance, everything else high. Only same-distance
    pairs can tie, so cardinals are paired with cardinals and diagonals with
    diagonals.
    """
    cardinals = [0, 2, 4, 6]
    diagonals = [1, 3, 5, 7]
    for family in (cardinals, diagonals):
        for first in family:
            for second in family:
                if first >= second:
                    continue
                dem = np.full((3, 3), 20.0, dtype=np.float32)
                dem[1, 1] = 10.0
                for index in (first, second):
                    dr, dc = D8_OFFSETS[index]
                    dem[1 + dr, 1 + dc] = 9.0
                direction = flow_direction(dem, 1.0)
                assert direction[1, 1] == D8_CANONICAL_ORDER[first], (
                    "tie between canonical {0} and {1} did not resolve to "
                    "{0}".format(first, second)
                )


# ---------------------------------------------------------------------------
# Slope, not drop
# ---------------------------------------------------------------------------


def test_bigger_diagonal_drop_can_still_lose_to_a_cardinal():
    """A 1.2 m diagonal drop loses to a 1.0 m cardinal drop.

    1.2 / sqrt(2) = 0.849 is less than 1.0 / 1 = 1.0. An implementation that
    compares raw drops picks south-east here, and biases every flow path in
    every DEM toward the diagonals.
    """
    dem = np.array(
        [
            [20.0, 20.0, 20.0],
            [20.0, 10.0, 9.0],
            [20.0, 20.0, 8.8],
        ],
        dtype=np.float32,
    )
    assert flow_direction(dem, 1.0)[1, 1] == EAST


def test_bigger_diagonal_drop_wins_when_the_gradient_really_is_steeper():
    """The mirror image: 1.5 / sqrt(2) = 1.061 does beat 1.0.

    Paired with the previous test so that neither "always cardinal" nor
    "always diagonal" can pass both.
    """
    dem = np.array(
        [
            [20.0, 20.0, 20.0],
            [20.0, 10.0, 9.0],
            [20.0, 20.0, 8.5],
        ],
        dtype=np.float32,
    )
    assert flow_direction(dem, 1.0)[1, 1] == SOUTHEAST


def test_non_square_cells_use_the_axis_and_diagonal_spacings():
    """With 10 m tall cells, a 2 m drop north loses to a 0.5 m drop east.

    Slopes are 2/10 = 0.2 north against 0.5/1 = 0.5 east. Swapping the cell
    sizes swaps the answer (2/1 = 2.0 against 0.5/10 = 0.05). An
    implementation that uses one cell size for both axes gets one of the two
    wrong.
    """
    dem = np.array(
        [
            [20.0, 8.0, 20.0],
            [20.0, 10.0, 9.5],
            [20.0, 20.0, 20.0],
        ],
        dtype=np.float32,
    )
    assert flow_direction(dem, cellsize_x=1.0, cellsize_y=10.0)[1, 1] == EAST
    assert flow_direction(dem, cellsize_x=10.0, cellsize_y=1.0)[1, 1] == NORTH


def test_non_square_diagonal_uses_the_true_diagonal_spacing():
    """The diagonal spacing is sqrt(dx**2 + dy**2), not dx * sqrt(2).

    With 1 m by 4 m cells the diagonal is 4.123 m. A 4.1 m drop north-east is
    a gradient of 0.9944, just under the 1.0 of a 1 m drop east; using
    sqrt(2) * 1 m = 1.414 m instead would score it 2.9 and pick north-east.
    """
    dem = np.array(
        [
            [20.0, 20.0, 5.9],
            [20.0, 10.0, 9.0],
            [20.0, 20.0, 20.0],
        ],
        dtype=np.float32,
    )
    assert math.hypot(1.0, 4.0) == pytest.approx(4.1231, abs=1e-4)
    assert flow_direction(dem, cellsize_x=1.0, cellsize_y=4.0)[1, 1] == EAST


# ---------------------------------------------------------------------------
# Determinism, including across memory layouts
# ---------------------------------------------------------------------------


def _rough_dem(rows=41, cols=37, seed=7, quantum=0.5, relief=12.0):
    """A quantised random surface: ties everywhere, plenty of depressions."""
    rng = np.random.default_rng(seed)
    ramp = np.add.outer(
        np.linspace(0.0, relief, rows), np.linspace(0.0, relief * 0.4, cols)
    )
    noise = rng.random((rows, cols)) * relief * 0.6
    surface = np.round((ramp + noise) / quantum) * quantum
    return surface.astype(np.float32)


def test_repeated_runs_are_byte_identical():
    dem = _rough_dem()
    first = analyse_dem(dem, 2.0, 3.0)
    second = analyse_dem(dem, 2.0, 3.0)
    assert first.direction.tobytes() == second.direction.tobytes()
    assert first.filled.tobytes() == second.filled.tobytes()
    assert first.accumulation.tobytes() == second.accumulation.tobytes()


def test_results_do_not_depend_on_memory_layout():
    """C order, Fortran order and a strided view give byte-identical output.

    Running twice in one process cannot expose an iteration-order dependency,
    because the iteration order is the same both times. Changing the memory
    layout is what would.
    """
    dem = _rough_dem()
    fortran = np.asfortranarray(dem)
    padded = np.zeros((dem.shape[0] * 2, dem.shape[1] * 2), dtype=np.float32)
    padded[::2, ::2] = dem
    strided = padded[::2, ::2]

    assert not fortran.flags["C_CONTIGUOUS"]
    assert not strided.flags["C_CONTIGUOUS"]
    np.testing.assert_array_equal(fortran, dem)
    np.testing.assert_array_equal(strided, dem)

    reference = analyse_dem(dem, 2.0, 3.0)
    for variant in (fortran, strided):
        other = analyse_dem(variant, 2.0, 3.0)
        assert other.direction.tobytes() == reference.direction.tobytes()
        assert other.filled.tobytes() == reference.filled.tobytes()
        assert other.accumulation.tobytes() == reference.accumulation.tobytes()
        assert (
            other.depression_mask.tobytes() == reference.depression_mask.tobytes()
        )


# ---------------------------------------------------------------------------
# Cross-checks against the independent references
# ---------------------------------------------------------------------------


def test_direction_matches_the_brute_force_reference_on_a_tie_rich_grid():
    """Quantised elevations make exact ties common; the two agree everywhere."""
    dem = _rough_dem(rows=25, cols=23, seed=11)
    filled = fill_depressions(dem).filled
    for cellsize_x, cellsize_y in ((1.0, 1.0), (2.0, 5.0), (5.0, 2.0)):
        produced = flow_direction(filled, cellsize_x, cellsize_y)
        expected = reference_flow_direction(filled, cellsize_x, cellsize_y)
        np.testing.assert_array_equal(produced, expected)


def test_direction_matches_the_reference_with_nodata():
    dem = _rough_dem(rows=21, cols=19, seed=13)
    dem[8:12, 5:9] = np.nan
    dem[0, 0] = np.nan
    filled = fill_depressions(dem).filled
    produced = flow_direction(filled, 2.0, 3.0)
    expected = reference_flow_direction(filled, 2.0, 3.0)
    np.testing.assert_array_equal(produced, expected)


def test_accumulation_matches_the_brute_force_reference():
    dem = _rough_dem(rows=25, cols=23, seed=17)
    filled = fill_depressions(dem).filled
    direction = flow_direction(filled, 1.0)
    np.testing.assert_array_equal(
        flow_accumulation(direction), reference_flow_accumulation(direction)
    )


def test_accumulation_matches_the_reference_with_nodata():
    dem = _rough_dem(rows=19, cols=21, seed=19)
    voids = np.zeros(dem.shape, dtype=bool)
    voids[7:11, 4:8] = True
    voids[0, :3] = True
    dem[voids] = np.nan
    filled = fill_depressions(dem).filled
    direction = flow_direction(filled, 1.0)
    produced = flow_accumulation(direction, nodata_mask=voids)
    expected = reference_flow_accumulation(direction, nodata_mask=voids)
    np.testing.assert_array_equal(
        np.nan_to_num(produced, nan=-1.0), np.nan_to_num(expected, nan=-1.0)
    )


def test_fill_is_bounded_by_the_classic_relaxation_fill():
    """The epsilon fill sits between the original surface and classic + n*eps.

    Cross-checked against an iterative relaxation fill, which shares no code
    and no data structure with priority flooding. Every cell the classic fill
    has to raise must also be flagged in the depression mask.
    """
    dem = _rough_dem(rows=20, cols=18, seed=23)
    result = fill_depressions(dem)
    classic = reference_classic_fill(dem)

    filled = result.filled.astype(np.float64)
    assert np.all(filled >= dem.astype(np.float64) - 1e-6)
    assert np.all(filled >= classic - 1e-6)
    assert np.all(filled <= classic + DEFAULT_EPSILON * dem.size + 1e-6)

    raised_by_classic = classic > dem.astype(np.float64) + 1e-9
    assert np.all(result.depression_mask[raised_by_classic])


# ---------------------------------------------------------------------------
# Strict monotonic descent -- the property the no-flat-resolution design rests on
# ---------------------------------------------------------------------------


def _assert_strictly_descending(filled, direction, nodata_mask=None):
    """Every cell with a receiver is strictly above it, and no path cycles."""
    rows, cols = filled.shape
    receivers = flow_receivers(direction, nodata_mask).reshape(rows, cols)
    flat = filled.reshape(-1)

    for row in range(rows):
        for col in range(cols):
            target = int(receivers[row, col])
            if target < 0:
                continue
            assert flat[row * cols + col] > flat[target], (
                "cell ({0}, {1}) at {2!r} does not descend strictly to its "
                "receiver at {3!r}".format(
                    row, col, float(flat[row * cols + col]), float(flat[target])
                )
            )

    # Independently of elevation: every path terminates within n steps.
    limit = rows * cols
    for start in range(rows * cols):
        cell = start
        for _ in range(limit + 1):
            nxt = int(receivers.reshape(-1)[cell])
            if nxt < 0:
                break
            cell = nxt
        else:  # pragma: no cover - only reachable on a cycle
            raise AssertionError("flow path from cell {0} cycles".format(start))


def test_filled_surface_descends_strictly_along_every_flow_path():
    dem = _rough_dem(rows=30, cols=28, seed=29, quantum=1.0)
    result = fill_depressions(dem)
    direction = flow_direction(result.filled, 2.0, 2.0)
    _assert_strictly_descending(result.filled, direction)


def test_strict_descent_survives_large_flats():
    """A DEM that is one enormous flat is the worst case for the fill."""
    dem = np.full((25, 25), 42.0, dtype=np.float32)
    result = fill_depressions(dem)
    direction = flow_direction(result.filled, 1.0)
    _assert_strictly_descending(result.filled, direction)
    # Every interior cell had to be lifted; the edge is the outlet and stays.
    assert np.all(result.depression_mask[1:-1, 1:-1])
    assert not np.any(result.depression_mask[0, :])


def test_strict_descent_at_three_thousand_metres():
    """At 3000 m a float32 ULP is 2.4e-4, so a too-small epsilon vanishes.

    The default 1 mm increment is four times the ULP here and survives. This
    test is the reason the default is 1e-3 rather than, say, 1e-5.
    """
    assert float(np.spacing(np.float32(3000.0))) == pytest.approx(2.44e-4, rel=0.05)
    dem = np.full((20, 20), 3000.0, dtype=np.float32)
    dem[5:15, 5:15] = 2999.0  # a wide, deep, perfectly flat-bottomed pit
    result = fill_depressions(dem)
    direction = flow_direction(result.filled, 1.0)
    _assert_strictly_descending(result.filled, direction)


def test_a_ridiculously_small_epsilon_still_descends_strictly():
    """The nextafter floor is what makes the guarantee unconditional.

    1e-12 m at 3000 m rounds clean away in float32. The increment falls back
    to one unit in the last place, which is tiny but still strictly greater,
    so no flat is reintroduced.
    """
    dem = np.full((16, 16), 3000.0, dtype=np.float32)
    dem[4:12, 4:12] = 2999.5
    result = fill_depressions(dem, epsilon=1e-12)
    direction = flow_direction(result.filled, 1.0)
    _assert_strictly_descending(result.filled, direction)


def test_zero_epsilon_is_the_smallest_representable_step():
    dem = np.full((10, 10), 500.0, dtype=np.float32)
    result = fill_depressions(dem, epsilon=0.0)
    direction = flow_direction(result.filled, 1.0)
    _assert_strictly_descending(result.filled, direction)
    lifted = result.filled[1:-1, 1:-1]
    assert np.all(lifted > np.float32(500.0))
    assert np.all(lifted < np.float32(500.0) + np.float32(1e-3))


def test_epsilon_is_applied_once_per_step_not_once_per_cell():
    """A 1 m by 3 m flat channel gains one epsilon per cell of path length.

    Pins the distortion the epsilon variant introduces so a later change that
    starts adding epsilon per *visit* rather than per *step* is caught.
    """
    dem = np.full((3, 12), 50.0, dtype=np.float32)
    dem[1, 0] = 49.0  # the only outlet, on the western edge
    filled = fill_depressions(dem).filled
    # Distance from the outlet grows one cell at a time along the channel, and
    # so does the lift: never more than eps * (path length in cells).
    lift = filled[1, 1:].astype(np.float64) - 50.0
    assert np.all(lift >= 0.0)
    assert np.all(lift <= DEFAULT_EPSILON * dem.shape[1] + 1e-9)
    assert np.all(np.diff(lift) <= DEFAULT_EPSILON + 1e-9)


# ---------------------------------------------------------------------------
# Edges
# ---------------------------------------------------------------------------


def test_flat_grid_edges_drain_outward_along_their_normal():
    """The documented edge rule, cell by cell, on a grid with no gradient."""
    flat = np.full((5, 6), 100.0, dtype=np.float32)
    filled = fill_depressions(flat).filled
    direction = flow_direction(filled, 1.0)

    assert direction[0, 0] == NORTHWEST
    assert direction[0, -1] == NORTHEAST
    assert direction[-1, 0] == SOUTHWEST
    assert direction[-1, -1] == SOUTHEAST
    assert np.all(direction[0, 1:-1] == NORTH)
    assert np.all(direction[-1, 1:-1] == SOUTH)
    assert np.all(direction[1:-1, 0] == WEST)
    assert np.all(direction[1:-1, -1] == EAST)


def test_an_edge_cell_with_a_lower_neighbour_flows_to_it_not_off_the_map():
    """The outward normal is a fallback, not a rule for all edge cells."""
    dem = np.array(
        [
            [10.0, 10.0, 10.0],
            [10.0, 1.0, 10.0],
            [10.0, 10.0, 10.0],
        ],
        dtype=np.float32,
    )
    # No filling: the centre is a pit but every edge cell is a seed, and the
    # centre is what everything drains into.
    direction = flow_direction(dem, 1.0)
    assert direction[0, 1] == SOUTH
    assert direction[1, 0] == EAST
    # The pit itself has nowhere to go on an unconditioned DEM.
    assert direction[1, 1] == NO_FLOW


def test_one_cell_grid_is_degenerate_but_defined():
    dem = np.array([[5.0]], dtype=np.float32)
    result = fill_depressions(dem)
    np.testing.assert_array_equal(result.filled, dem)
    direction = flow_direction(result.filled, 1.0)
    # North beats south and west beats east on a one-cell-thick grid, so the
    # outward normal is north-west.
    assert direction[0, 0] == NORTHWEST
    np.testing.assert_array_equal(flow_accumulation(direction), [[1.0]])


def test_single_row_and_single_column_grids():
    row = np.array([[5.0, 4.0, 3.0, 2.0, 1.0]], dtype=np.float32)
    direction = flow_direction(fill_depressions(row).filled, 1.0)
    np.testing.assert_array_equal(
        direction, np.array([[EAST, EAST, EAST, EAST, NORTHEAST]], dtype=np.uint8)
    )
    np.testing.assert_array_equal(
        flow_accumulation(direction), np.array([[1.0, 2.0, 3.0, 4.0, 5.0]])
    )

    column = row.reshape(5, 1)
    direction = flow_direction(fill_depressions(column).filled, 1.0)
    np.testing.assert_array_equal(
        direction,
        np.array([[SOUTH], [SOUTH], [SOUTH], [SOUTH], [SOUTHWEST]], dtype=np.uint8),
    )
    np.testing.assert_array_equal(
        flow_accumulation(direction), np.array([[1.0], [2.0], [3.0], [4.0], [5.0]])
    )


# ---------------------------------------------------------------------------
# Accumulation on a simple slope
# ---------------------------------------------------------------------------


def test_accumulation_on_a_simple_slope_counts_upstream_cells():
    """A plane falling due east: row r, column c carries exactly c + 1 cells."""
    rows, cols = 6, 9
    dem = np.tile(np.arange(cols, 0, -1, dtype=np.float32), (rows, 1)) * 2.0
    filled = fill_depressions(dem).filled
    np.testing.assert_array_equal(filled, dem)

    direction = flow_direction(filled, 1.0)
    assert np.all(direction[:, :-1] == EAST)

    accumulated = flow_accumulation(direction)
    expected = np.tile(np.arange(1, cols + 1, dtype=np.float64), (rows, 1))
    np.testing.assert_array_equal(accumulated, expected)


def test_accumulation_on_a_slope_falling_south():
    rows, cols = 8, 5
    dem = np.tile(
        np.arange(rows, 0, -1, dtype=np.float32).reshape(rows, 1), (1, cols)
    )
    direction = flow_direction(fill_depressions(dem).filled, 1.0)
    assert np.all(direction[:-1, :] == SOUTH)
    accumulated = flow_accumulation(direction)
    expected = np.tile(
        np.arange(1, rows + 1, dtype=np.float64).reshape(rows, 1), (1, cols)
    )
    np.testing.assert_array_equal(accumulated, expected)


def test_accumulation_conserves_the_cell_count():
    """What leaves the grid equals what was on it -- nothing is lost or doubled."""
    dem = _rough_dem(rows=30, cols=26, seed=31)
    analysis = analyse_dem(dem, 1.0)
    receivers = flow_receivers(analysis.direction).reshape(dem.shape)
    outflow = float(analysis.accumulation[receivers < 0].sum())
    assert outflow == pytest.approx(float(dem.size))


def test_accumulation_conserves_the_cell_count_with_voids():
    dem = _rough_dem(rows=24, cols=22, seed=37)
    voids = np.zeros(dem.shape, dtype=bool)
    voids[9:13, 6:10] = True
    dem[voids] = np.nan
    analysis = analyse_dem(dem, 1.0)
    receivers = flow_receivers(analysis.direction, analysis.nodata_mask)
    terminal = (receivers.reshape(dem.shape) < 0) & ~voids
    assert float(analysis.accumulation[terminal].sum()) == pytest.approx(
        float((~voids).sum())
    )


def test_weighted_accumulation_scales():
    dem = _rough_dem(rows=15, cols=14, seed=41)
    direction = flow_direction(fill_depressions(dem).filled, 1.0)
    unweighted = flow_accumulation(direction)
    weighted = flow_accumulation(direction, weights=np.full(dem.shape, 2.5))
    np.testing.assert_allclose(weighted, unweighted * 2.5)


def test_accumulation_does_not_recurse_on_a_forty_thousand_cell_chain():
    """One unbroken flow path through every cell of a 200x200 grid.

    A recursive accumulation overflows the interpreter stack around a
    thousand cells; a naive "walk downstream from each cell" is quadratic and
    would take minutes here. Both failures are invisible on a 5x5 test grid.
    """
    rows, cols = 200, 200
    direction = np.zeros((rows, cols), dtype=np.uint8)
    for row in range(rows):
        if row % 2 == 0:
            direction[row, :-1] = EAST
            direction[row, -1] = SOUTH
        else:
            direction[row, 1:] = WEST
            direction[row, 0] = SOUTH
    # The last row's turn-around cell drains off the grid instead of south.
    last = rows - 1
    direction[last, -1 if last % 2 == 0 else 0] = SOUTH

    started = time.perf_counter()
    accumulated = flow_accumulation(direction)
    elapsed = time.perf_counter() - started

    assert accumulated.max() == float(rows * cols)
    assert accumulated.sum() == float(rows * cols) * (rows * cols + 1) / 2.0
    assert elapsed < 20.0


# ---------------------------------------------------------------------------
# Nodata
# ---------------------------------------------------------------------------


def test_nodata_is_not_treated_as_elevation_zero():
    """A cell with a real descent ignores the void next door.

    If nodata were read as 0 m, the void would look like a 10 m drop over one
    metre and beat every real neighbour. The two 1 m drops to the north-east
    and south-east tie, so the answer is the lower canonical index of the two,
    south-east.
    """
    dem = np.array(
        [
            [10.0, 9.0, 8.0],
            [10.0, -9999.0, 8.0],
            [10.0, 9.0, 8.0],
        ],
        dtype=np.float32,
    )
    direction = flow_direction(dem, 1.0, nodata=-9999.0)
    assert direction[1, 0] == SOUTHEAST
    assert direction[1, 0] != EAST


def test_nodata_is_not_treated_as_a_wall():
    """A cell with no other escape drains into the void, and flow stops there."""
    dem = np.array(
        [
            [10.0, 10.0, 10.0, 10.0],
            [10.0, 5.0, np.nan, 10.0],
            [10.0, 10.0, 10.0, 10.0],
        ],
        dtype=np.float32,
    )
    result = fill_depressions(dem)
    # (1, 1) touches the void, so it is an outlet and is never filled.
    assert not result.depression_mask.any()
    assert result.filled[1, 1] == np.float32(5.0)

    direction = flow_direction(result.filled, 1.0)
    assert direction[1, 1] == EAST  # straight into the void
    assert direction[1, 2] == NO_FLOW  # the void itself never flows

    voids = np.isnan(result.filled)
    accumulated = flow_accumulation(direction, nodata_mask=voids)
    assert np.isnan(accumulated[1, 2])
    # The eight cells west of the void drain through (1, 1) and stop there;
    # the three east of it have no descent at all and leave over the edge.
    assert accumulated[1, 1] == 8.0
    receivers = flow_receivers(direction, voids).reshape(dem.shape)
    terminal = (receivers < 0) & ~voids
    assert float(accumulated[terminal].sum()) == float((~voids).sum())


def test_nodata_cells_are_nan_and_zero_coded_everywhere():
    dem = _rough_dem(rows=18, cols=16, seed=43)
    voids = np.zeros(dem.shape, dtype=bool)
    voids[6:10, 5:9] = True
    voids[0, 0] = True
    dem[voids] = -32768.0

    analysis = analyse_dem(dem, 1.0, nodata=-32768.0)
    assert np.all(np.isnan(analysis.filled[voids]))
    assert not np.any(np.isnan(analysis.filled[~voids]))
    assert np.all(analysis.direction[voids] == NO_FLOW)
    assert np.all(np.isnan(analysis.accumulation[voids]))
    assert not np.any(analysis.depression_mask[voids])
    np.testing.assert_array_equal(analysis.nodata_mask, voids)


def test_the_three_ways_of_declaring_nodata_agree():
    dem = _rough_dem(rows=14, cols=13, seed=47)
    voids = np.zeros(dem.shape, dtype=bool)
    voids[5:8, 4:7] = True

    with_sentinel = dem.copy()
    with_sentinel[voids] = -9999.0
    with_nan = dem.copy()
    with_nan[voids] = np.nan

    by_value = analyse_dem(with_sentinel, 1.0, nodata=-9999.0)
    by_nan = analyse_dem(with_nan, 1.0)
    by_mask = analyse_dem(with_sentinel, 1.0, nodata_mask=voids)

    for other in (by_nan, by_mask):
        assert other.direction.tobytes() == by_value.direction.tobytes()
        assert other.filled.tobytes() == by_value.filled.tobytes()
        assert other.accumulation.tobytes() == by_value.accumulation.tobytes()


def test_a_depression_touching_a_void_is_not_filled_to_a_distant_rim():
    """The void is an outlet. Filling to the outer rim would be catastrophic.

    The pit at (2, 2) is 5 m below a 20 m rim but sits next to a void. It
    drains into the void, so nothing is filled; treating the void as an
    obstacle would raise the pit by 15 m and invent a lake.
    """
    dem = np.full((5, 5), 20.0, dtype=np.float32)
    dem[2, 2] = 5.0
    dem[2, 3] = np.nan
    result = fill_depressions(dem)
    assert not result.depression_mask.any()
    assert result.filled[2, 2] == np.float32(5.0)
    assert flow_direction(result.filled, 1.0)[2, 2] == EAST


def test_accumulation_without_a_nodata_mask_treats_voids_as_sinks():
    """Documented, and different: the void keeps what drains into it."""
    dem = np.array(
        [
            [10.0, 10.0, 10.0, 10.0],
            [10.0, 5.0, np.nan, 10.0],
            [10.0, 10.0, 10.0, 10.0],
        ],
        dtype=np.float32,
    )
    direction = flow_direction(fill_depressions(dem).filled, 1.0)
    without_mask = flow_accumulation(direction)
    assert not np.isnan(without_mask[1, 2])
    assert without_mask[1, 2] == pytest.approx(without_mask[1, 1] + 1.0)


# ---------------------------------------------------------------------------
# The code table itself -- task 3.3 renders arrows from it
# ---------------------------------------------------------------------------


def test_codes_are_the_esri_convention():
    assert (EAST, SOUTHEAST, SOUTH, SOUTHWEST) == (1, 2, 4, 8)
    assert (WEST, NORTHWEST, NORTH, NORTHEAST) == (16, 32, 64, 128)
    assert NO_FLOW == 0
    for index, code in enumerate(D8_CANONICAL_ORDER):
        assert code == 1 << index
        assert canonical_index(code) == index


def test_rotation_matches_the_offset_it_encodes():
    """Rotation is degrees clockwise from north, derived from the offset.

    Computed here from the offset with atan2 rather than copied from the
    table, so an arrow that would point upslope or across the flow fails.
    """
    for code, (dr, dc) in ((code, offset_for_code(code)) for code in D8_CANONICAL_ORDER):
        expected = math.degrees(math.atan2(dc, -dr)) % 360.0
        assert rotation_degrees(code) == pytest.approx(expected, abs=1e-9)
        assert D8_ROTATION_DEGREES[code] == rotation_degrees(code)


def test_ordered_key_mapping_preserves_float_order():
    """The priority queue's integer keys must sort exactly like the floats."""
    values = np.array(
        [
            -3.4e38,
            -1000.5,
            -1.0,
            -1e-30,
            -0.0,
            0.0,
            1e-30,
            2.44e-4,
            1.0,
            3000.0,
            3000.000244,
            65504.0,
            3.4e38,
        ],
        dtype=np.float32,
    )
    keys = np.empty(values.shape, dtype=np.uint32)
    _keys_from_float32(values, keys)
    assert np.all(np.diff(keys.astype(np.int64)) >= 0)
    strictly_increasing = np.diff(values) > 0
    assert np.all(np.diff(keys.astype(np.int64))[strictly_increasing] > 0)


# ---------------------------------------------------------------------------
# Progress and cancellation
# ---------------------------------------------------------------------------


def test_progress_is_monotonic_and_ends_at_one():
    dem = _rough_dem(rows=60, cols=60, seed=53)
    for call in (
        lambda hook: fill_depressions(dem, progress=hook),
        lambda hook: flow_direction(dem, 1.0, progress=hook),
        lambda hook: analyse_dem(dem, 1.0, progress=hook),
    ):
        seen = []
        call(seen.append)
        assert seen, "no progress was reported"
        assert all(0.0 <= value <= 1.0 for value in seen)
        assert seen == sorted(seen)
        assert seen[-1] == pytest.approx(1.0)

    seen = []
    direction = flow_direction(fill_depressions(dem).filled, 1.0)
    flow_accumulation(direction, progress=seen.append)
    assert seen and seen == sorted(seen) and seen[-1] == pytest.approx(1.0)


def test_cancelling_immediately_raises_rather_than_returning_a_partial_result():
    dem = _rough_dem(rows=40, cols=40, seed=59)
    direction = flow_direction(fill_depressions(dem).filled, 1.0)

    for call in (
        lambda: fill_depressions(dem, is_cancelled=lambda: True),
        lambda: flow_direction(dem, 1.0, is_cancelled=lambda: True),
        lambda: flow_accumulation(direction, is_cancelled=lambda: True),
        lambda: analyse_dem(dem, 1.0, is_cancelled=lambda: True),
    ):
        with pytest.raises(TerrainCancelledError):
            call()


def test_cancelling_part_way_through_still_raises():
    dem = _rough_dem(rows=120, cols=120, seed=61)

    class After:
        def __init__(self, count):
            self.count = count

        def __call__(self):
            self.count -= 1
            return self.count <= 0

    with pytest.raises(TerrainCancelledError):
        fill_depressions(dem, is_cancelled=After(3))

    direction = flow_direction(fill_depressions(dem).filled, 1.0)
    with pytest.raises(TerrainCancelledError):
        flow_accumulation(direction, is_cancelled=After(3))


# ---------------------------------------------------------------------------
# Argument validation
# ---------------------------------------------------------------------------


def test_rejects_bad_grids():
    with pytest.raises(InvalidGridError):
        fill_depressions(np.array([1.0, 2.0], dtype=np.float32))
    with pytest.raises(InvalidGridError):
        fill_depressions(np.zeros((0, 4), dtype=np.float32))
    with pytest.raises(InvalidGridError):
        fill_depressions(np.array([[1.0, np.inf]], dtype=np.float32))
    with pytest.raises(InvalidGridError):
        fill_depressions(PIT_DEM, nodata_mask=np.zeros((2, 2), dtype=bool))


def test_rejects_bad_parameters():
    with pytest.raises(InvalidParameterError):
        fill_depressions(PIT_DEM, epsilon=-1.0)
    with pytest.raises(InvalidParameterError):
        fill_depressions(PIT_DEM, epsilon=float("nan"))
    for bad in (0.0, -1.0, float("inf")):
        with pytest.raises(InvalidParameterError):
            flow_direction(PIT_DEM, cellsize_x=bad)
        with pytest.raises(InvalidParameterError):
            flow_direction(PIT_DEM, 1.0, cellsize_y=bad)


def test_rejects_values_that_are_not_d8_codes():
    with pytest.raises(InvalidGridError):
        flow_accumulation(np.array([[3, 1], [1, 4]], dtype=np.uint8))


def test_detects_a_cycle_in_a_hand_built_direction_array():
    """Two cells pointing at each other is a cycle, and is reported as one."""
    with pytest.raises(InvalidGridError):
        flow_accumulation(np.array([[EAST, WEST]], dtype=np.uint8))


def test_flow_receivers_marks_every_way_flow_can_end():
    direction = np.array(
        [
            [NO_FLOW, NO_FLOW],
            [EAST, NORTH],
        ],
        dtype=np.uint8,
    )
    voids = np.array([[False, True], [False, False]], dtype=bool)
    receivers = flow_receivers(direction, voids).reshape(2, 2)
    assert receivers[0, 0] == -1  # code 0: an unresolved sink
    assert receivers[0, 1] == -1  # the void itself
    assert receivers[1, 0] == 3  # east, into (1, 1)
    assert receivers[1, 1] == -1  # north would land in the void

    off_the_edge = np.array([[WEST]], dtype=np.uint8)
    assert flow_receivers(off_the_edge)[0] == -1
