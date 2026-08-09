"""Tests for :mod:`qdrainage.hydrology.idf`.

As in ``test_tc.py``, every test whose expected value stands in for a "worked
example" states its source and tolerance in a comment above the assertion.

There is no universally-agreed single published IDF table (that is the whole
point of the module -- QDrainage is region-neutral and ships no rainfall
dataset), so every numeric fixture here is a synthetic table or hand-picked
coefficient set, and every expected value is derived directly and
independently from the *documented formula* -- bilinear interpolation in
log-duration space (module docstring), or the published Talbot / Sherman /
Bernard forms (``idf.py`` docstrings) -- computed by hand or with bare
``math`` calls in the test, never by re-calling the code under test. These are
labelled "Analytic check" throughout, per the same convention as
``test_tc.py``: an honest derivation from a formula, not a fabricated
citation to a table this environment could not verify.
"""

from __future__ import annotations

import math
import os
import tempfile

import pytest

from qdrainage.hydrology import idf
from qdrainage.hydrology.errors import (
    DataFormatError,
    IDFRangeError,
    InsufficientDataError,
    InvalidParameterError,
)
from qdrainage.hydrology.units import UnitSystem

# ---------------------------------------------------------------------------
# Validation-case reference values -- see tests/conftest.py.
# ---------------------------------------------------------------------------

_EXPECTED_BILINEAR_MM_PER_HR = 90.0
_EXPECTED_IMPERIAL_60MIN_MM_PER_HR = 25.4
_EXPECTED_TALBOT_MM_PER_HR = 1000.0 / (25.0 + 5.0)
_EXPECTED_SHERMAN_MM_PER_HR = 2000.0 / (40.0 ** 0.75)
_EXPECTED_BERNARD_MM_PER_HR = 1500.0 / (50.0 ** 0.8)

# ---------------------------------------------------------------------------
# depth/intensity round trip
# ---------------------------------------------------------------------------


def test_depth_intensity_round_trip():
    """Analytic check: depth = intensity * duration / 60, exact by definition."""
    depth = idf.depth_mm_from_intensity(30.0, 45.0)
    assert depth == pytest.approx(22.5)
    assert idf.intensity_from_depth_mm(depth, 45.0) == pytest.approx(30.0)


def test_intensity_from_depth_rejects_nonpositive_duration():
    with pytest.raises(InvalidParameterError):
        idf.intensity_from_depth_mm(10.0, 0.0)


# ---------------------------------------------------------------------------
# TabulatedIDF: bilinear interpolation in log-duration space
# ---------------------------------------------------------------------------


def _small_table() -> idf.TabulatedIDF:
    """A 2x2 grid chosen so the interpolation weights land on exact 0.5s.

    duration=10 -> ln(10); duration=100 -> ln(100). The geometric mean
    sqrt(10*100) = 10**1.5 sits at exactly t=0.5 in log-duration space:

        t = (ln(10**1.5) - ln(10)) / (ln(100) - ln(10))
          = (1.5*ln10 - ln10) / (2*ln10 - ln10) = 0.5*ln10 / ln10 = 0.5

    and return period 26 sits at exactly u=0.5 between 2 and 50:
    u = (26-2)/(50-2) = 24/48 = 0.5.
    """
    return idf.TabulatedIDF(
        durations_min=(10.0, 100.0),
        return_periods_yr=(2.0, 50.0),
        intensities_mm_per_hr=(
            (100.0, 200.0),
            (20.0, 40.0),
        ),
        name="synthetic 2x2",
    )


@pytest.mark.validation_case(
    method="IDF Bilinear Interpolation (log-duration)",
    kind="analytic",
    source="Bilinear interpolation, log-duration x linear-return-period (module docstring)",
    expected=_EXPECTED_BILINEAR_MM_PER_HR,
    tolerance="abs 1e-9 (weights are exact powers of 2 in binary)",
)
def test_tabulated_idf_bilinear_interpolation_analytic_check(record_validation):
    """Analytic check (bilinear interpolation, log-duration x linear-return-period).

    Table (mm/hr):
                 rp=2   rp=50
        d=10      100    200
        d=100      20     40

    Query at d = 10**1.5 = 31.622776601... min, rp = 26 yr, which sit at
    exactly t=0.5 (log-duration weight) and u=0.5 (return-period weight) --
    see :func:`_small_table` docstring. Hand-worked bilinear interpolation:

        value_at_rp2  = 100 + 0.5*(20 - 100)  = 60
        value_at_rp50 = 200 + 0.5*(40 - 200)  = 120
        result        = 60 + 0.5*(120 - 60)   = 90.0 mm/hr

    Tolerance: exact (all weights are exact powers of 2 in binary, no
    accumulated rounding is expected beyond float noise).
    """
    table = _small_table()
    duration_min = 10.0 ** 1.5
    result = table.intensity(duration_min, 26.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_BILINEAR_MM_PER_HR, abs=1e-9)


def test_tabulated_idf_exact_grid_point():
    """Querying exactly on a grid point returns that cell's value unmodified."""
    table = _small_table()
    assert table.intensity(10.0, 2.0) == pytest.approx(100.0)
    assert table.intensity(100.0, 50.0) == pytest.approx(40.0)


def test_tabulated_idf_depth_and_intensities_helpers():
    table = _small_table()
    # depth = intensity * duration / 60; at the exact grid point d=10, rp=2:
    # 100 mm/hr * 10 min / 60 = 16.666... mm.
    assert table.depth_mm(10.0, 2.0) == pytest.approx(100.0 * 10.0 / 60.0)
    values = table.intensities((10.0, 100.0), 2.0)
    assert values == (pytest.approx(100.0), pytest.approx(20.0))


def test_tabulated_idf_covers():
    table = _small_table()
    assert table.covers(50.0, 10.0) is True
    assert table.covers(500.0, 10.0) is False
    assert table.covers(50.0, 500.0) is False


def test_tabulated_idf_out_of_range_duration_raises_not_extrapolates():
    """No silent extrapolation: a duration outside the grid must raise."""
    table = _small_table()
    with pytest.raises(IDFRangeError):
        table.intensity(1000.0, 10.0)
    with pytest.raises(IDFRangeError):
        table.intensity(1.0, 10.0)


def test_tabulated_idf_out_of_range_return_period_raises_not_extrapolates():
    table = _small_table()
    with pytest.raises(IDFRangeError):
        table.intensity(50.0, 1000.0)
    with pytest.raises(IDFRangeError):
        table.intensity(50.0, 0.5)


def test_tabulated_idf_duration_and_return_period_ranges():
    table = _small_table()
    assert table.duration_range_min() == (10.0, 100.0)
    assert table.return_period_range_yr() == (2.0, 50.0)


# ---------------------------------------------------------------------------
# TabulatedIDF: validation
# ---------------------------------------------------------------------------


def test_tabulated_idf_validate_accepts_well_formed_table():
    _small_table().validate()  # must not raise


def test_tabulated_idf_validate_rejects_non_ascending_durations():
    table = idf.TabulatedIDF(
        durations_min=(10.0, 10.0),
        return_periods_yr=(2.0,),
        intensities_mm_per_hr=((100.0,), (90.0,)),
    )
    with pytest.raises(DataFormatError):
        table.validate()


def test_tabulated_idf_validate_rejects_ragged_matrix():
    table = idf.TabulatedIDF(
        durations_min=(10.0, 20.0),
        return_periods_yr=(2.0, 10.0),
        intensities_mm_per_hr=((100.0, 150.0), (80.0,)),
    )
    with pytest.raises(DataFormatError):
        table.validate()


def test_tabulated_idf_validate_rejects_negative_intensity():
    table = idf.TabulatedIDF(
        durations_min=(10.0,),
        return_periods_yr=(2.0,),
        intensities_mm_per_hr=((-1.0,),),
    )
    with pytest.raises(DataFormatError):
        table.validate()


# ---------------------------------------------------------------------------
# TabulatedIDF: CSV round trip
# ---------------------------------------------------------------------------


def test_tabulated_idf_csv_round_trip():
    table = _small_table()
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "idf.csv")
        table.to_csv(path)
        loaded = idf.TabulatedIDF.from_csv(path, name="reloaded")

        assert loaded.durations_min == table.durations_min
        assert loaded.return_periods_yr == table.return_periods_yr
        for row_a, row_b in zip(loaded.intensities_mm_per_hr, table.intensities_mm_per_hr):
            for a, b in zip(row_a, row_b):
                assert a == pytest.approx(b)


def test_load_idf_csv_and_write_idf_csv_aliases_match_methods():
    table = _small_table()
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "idf.csv")
        idf.write_idf_csv(table, path)
        loaded = idf.load_idf_csv(path)
        assert loaded.durations_min == table.durations_min


@pytest.mark.validation_case(
    method="IDF Imperial Unit Conversion (in/hr -> mm/hr)",
    kind="analytic",
    source="1 in = 25.4 mm, exact by definition of the international inch",
    expected=_EXPECTED_IMPERIAL_60MIN_MM_PER_HR,
    tolerance="abs 1e-9 (exact by definition)",
)
def test_tabulated_idf_from_csv_converts_imperial_units(record_validation):
    """Analytic check: 1 in/hr = 25.4 mm/hr (MM_PER_IN, exact by definition)."""
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "imperial.csv")
        with open(path, "w") as handle:
            handle.write("duration_min,10\n")
            handle.write("60,1.0\n")
            handle.write("120,0.5\n")

        table = idf.TabulatedIDF.from_csv(path, source_units=UnitSystem.IMPERIAL)
        result_60min = table.intensity(60.0, 10.0)
        record_validation(result_60min)
        assert result_60min == pytest.approx(_EXPECTED_IMPERIAL_60MIN_MM_PER_HR)
        assert table.intensity(120.0, 10.0) == pytest.approx(12.7)


def test_tabulated_idf_from_csv_rejects_non_numeric_header():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "bad.csv")
        with open(path, "w") as handle:
            handle.write("duration_min,two_year\n")
            handle.write("10,100\n")
        with pytest.raises(DataFormatError):
            idf.TabulatedIDF.from_csv(path)


def test_tabulated_idf_from_csv_rejects_ragged_row():
    with tempfile.TemporaryDirectory() as tmpdir:
        path = os.path.join(tmpdir, "ragged.csv")
        with open(path, "w") as handle:
            handle.write("duration_min,2,10\n")
            handle.write("10,100,150\n")
            handle.write("20,80\n")
        with pytest.raises(DataFormatError):
            idf.TabulatedIDF.from_csv(path)


def test_tabulated_idf_from_csv_missing_file_raises_data_format_error():
    with pytest.raises(DataFormatError):
        idf.TabulatedIDF.from_csv("/no/such/path/idf.csv")


# ---------------------------------------------------------------------------
# CoefficientIDF: analytical forms, evaluated against the published formula
# ---------------------------------------------------------------------------


@pytest.mark.validation_case(
    method="IDF Coefficient Form: Talbot",
    kind="analytic",
    source="Talbot IDF formula, i = a / (t + b)",
    expected=_EXPECTED_TALBOT_MM_PER_HR,
    tolerance="abs 1e-9 (exact arithmetic)",
)
def test_coefficient_idf_talbot_analytic_check(record_validation):
    """Analytic check: Talbot i = a / (t + b). a=1000, b=5, t=25 -> 1000/30."""
    curve = idf.CoefficientIDF.single(idf.IDFForm.TALBOT, a=1000.0, b=5.0, return_period_yr=10.0)
    result = curve.intensity(25.0, 10.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_TALBOT_MM_PER_HR)
    assert curve.form == idf.IDFForm.TALBOT


@pytest.mark.validation_case(
    method="IDF Coefficient Form: Sherman",
    kind="analytic",
    source="Sherman IDF formula, i = a / (t + b)^c",
    expected=_EXPECTED_SHERMAN_MM_PER_HR,
    tolerance="abs 1e-9 (exact arithmetic)",
)
def test_coefficient_idf_sherman_analytic_check(record_validation):
    """Analytic check: Sherman i = a / (t + b)**c. a=2000, b=10, c=0.75, t=30.

    Computed independently with bare ``math`` calls, not via the class under
    test:

        i = 2000 / (30 + 10) ** 0.75 = 2000 / 40**0.75
    """
    curve = idf.CoefficientIDF.single(
        idf.IDFForm.SHERMAN, a=2000.0, b=10.0, c=0.75, return_period_yr=10.0
    )
    result = curve.intensity(30.0, 10.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_SHERMAN_MM_PER_HR)


@pytest.mark.validation_case(
    method="IDF Coefficient Form: Bernard",
    kind="analytic",
    source="Bernard IDF formula, i = a / t^c",
    expected=_EXPECTED_BERNARD_MM_PER_HR,
    tolerance="abs 1e-9 (exact arithmetic)",
)
def test_coefficient_idf_bernard_analytic_check(record_validation):
    """Analytic check: Bernard i = a / t**c. a=1500, c=0.8, t=50 -> 1500/50**0.8."""
    curve = idf.CoefficientIDF.single(idf.IDFForm.BERNARD, a=1500.0, c=0.8, return_period_yr=10.0)
    result = curve.intensity(50.0, 10.0)
    record_validation(result)
    assert result == pytest.approx(_EXPECTED_BERNARD_MM_PER_HR)


def test_coefficient_idf_out_of_range_duration_raises():
    curve = idf.CoefficientIDF.single(
        idf.IDFForm.TALBOT, a=1000.0, b=5.0, return_period_yr=10.0,
        valid_duration_range_min=(5.0, 120.0),
    )
    with pytest.raises(IDFRangeError):
        curve.intensity(1000.0, 10.0)


def test_coefficient_idf_out_of_range_return_period_raises():
    curve = idf.CoefficientIDF.single(idf.IDFForm.TALBOT, a=1000.0, b=5.0, return_period_yr=10.0)
    with pytest.raises(IDFRangeError):
        curve.intensity(30.0, 999.0)


def test_coefficient_idf_interpolates_linearly_across_return_period():
    """Analytic check: two return periods, linear interpolation at the midpoint."""
    coeffs = (
        idf.IDFCoefficients(return_period_yr=2.0, form=idf.IDFForm.BERNARD, a=1000.0, c=0.8),
        idf.IDFCoefficients(return_period_yr=10.0, form=idf.IDFForm.BERNARD, a=1000.0, c=0.8),
    )
    # Same a/c at both return periods, so the interpolated intensity at any
    # return period between 2 and 10 must equal the (identical) evaluated
    # curve -- a degenerate but exact check of the interpolation machinery.
    curve = idf.CoefficientIDF(coefficients=coeffs, valid_duration_range_min=(5.0, 1440.0))
    expected = 1000.0 / (30.0 ** 0.8)
    assert curve.intensity(30.0, 6.0) == pytest.approx(expected)


def test_coefficient_idf_form_mismatch_raises():
    coeffs = (
        idf.IDFCoefficients(return_period_yr=2.0, form=idf.IDFForm.TALBOT, a=1000.0, b=5.0),
        idf.IDFCoefficients(return_period_yr=10.0, form=idf.IDFForm.BERNARD, a=1000.0, c=0.8),
    )
    curve = idf.CoefficientIDF(coefficients=coeffs)
    with pytest.raises(InvalidParameterError):
        _ = curve.form


# ---------------------------------------------------------------------------
# fit_coefficient_idf: least-squares fitting without NumPy
# ---------------------------------------------------------------------------


def _table_from_formula(form: idf.IDFForm, a: float, b: float, c: float, return_period_yr: float, durations):
    """Build a TabulatedIDF whose values are generated by an analytical form.

    Used to check that fitting recovers the generating curve -- the round-trip
    the acceptance criteria require.
    """
    source = idf.CoefficientIDF.single(form, a=a, b=b, c=c, return_period_yr=return_period_yr)
    row_values = [(d, source.intensity(d, return_period_yr)) for d in durations]
    return idf.TabulatedIDF(
        durations_min=tuple(d for d, _ in row_values),
        return_periods_yr=(return_period_yr,),
        intensities_mm_per_hr=tuple((v,) for _, v in row_values),
        name="synthetic {0}".format(form.value),
    )


@pytest.mark.parametrize(
    "form,a,b,c",
    [
        (idf.IDFForm.TALBOT, 800.0, 6.0, 1.0),
        (idf.IDFForm.BERNARD, 900.0, 0.0, 0.78),
        (idf.IDFForm.SHERMAN, 800.0, 8.0, 0.75),
    ],
)
def test_fit_coefficient_idf_round_trips_within_5_percent(form, a, b, c):
    """Acceptance criterion: a fitted CoefficientIDF round-trips its source
    table to within 5%.

    The source table is generated *from* the analytical form being fitted
    (Talbot-shaped data fit with Talbot, etc.), so a correct least-squares fit
    should recover intensities close to the generating curve -- this is an
    internal-consistency check of the fitting machinery, not a claim about
    real rainfall data.
    """
    durations = (5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 240.0)
    table = _table_from_formula(form, a, b, c, return_period_yr=10.0, durations=durations)

    fitted = idf.fit_coefficient_idf(table, form=form)

    for d in durations:
        original = table.intensity(d, 10.0)
        recovered = fitted.intensity(d, 10.0)
        assert recovered == pytest.approx(original, rel=0.05)

    rmse = fitted.coefficients[0].rmse_mm_per_hr
    assert rmse is not None
    assert rmse < 0.05 * max(table.intensity(d, 10.0) for d in durations)


def test_fit_coefficient_idf_records_rmse_and_range():
    durations = (5.0, 10.0, 30.0, 60.0, 120.0)
    table = _table_from_formula(
        idf.IDFForm.SHERMAN, 800.0, 8.0, 0.75, return_period_yr=10.0, durations=durations
    )
    fitted = idf.fit_coefficient_idf(table, form=idf.IDFForm.SHERMAN)
    assert fitted.valid_duration_range_min == (5.0, 120.0)
    assert fitted.coefficients[0].rmse_mm_per_hr is not None
    assert fitted.coefficients[0].rmse_mm_per_hr >= 0.0


def test_fit_coefficient_idf_insufficient_data_raises():
    """Sherman needs 3 free parameters; a 2-duration column is insufficient."""
    table = idf.TabulatedIDF(
        durations_min=(10.0, 20.0),
        return_periods_yr=(10.0,),
        intensities_mm_per_hr=((100.0,), (70.0,)),
    )
    with pytest.raises(InsufficientDataError):
        idf.fit_coefficient_idf(table, form=idf.IDFForm.SHERMAN)


def test_fit_coefficient_idf_respects_duration_range_restriction():
    durations = (5.0, 10.0, 15.0, 30.0, 60.0, 120.0, 240.0, 480.0)
    table = _table_from_formula(
        idf.IDFForm.TALBOT, 800.0, 6.0, 1.0, return_period_yr=10.0, durations=durations
    )
    fitted = idf.fit_coefficient_idf(table, form=idf.IDFForm.TALBOT, duration_range_min=(5.0, 60.0))
    assert fitted.valid_duration_range_min == (5.0, 60.0)


def test_fit_coefficient_idf_multiple_return_periods():
    table = idf.TabulatedIDF(
        durations_min=(5.0, 10.0, 30.0, 60.0, 120.0),
        return_periods_yr=(2.0, 10.0, 100.0),
        intensities_mm_per_hr=(
            (76.0, 110.0, 160.0),
            (60.0, 90.0, 130.0),
            (35.0, 55.0, 82.0),
            (22.0, 36.0, 55.0),
            (13.0, 22.0, 34.0),
        ),
        name="synthetic multi-rp",
    )
    fitted = idf.fit_coefficient_idf(table, form=idf.IDFForm.SHERMAN)
    assert len(fitted.coefficients) == 3
    assert fitted.return_period_range_yr() == (2.0, 100.0)
    for column, rp in enumerate(table.return_periods_yr):
        for row, d in enumerate(table.durations_min):
            original = table.intensities_mm_per_hr[row][column]
            recovered = fitted.intensity(d, rp)
            # A real (non-formula-generated) table cannot fit a 3-parameter
            # curve exactly; the acceptance bound is 5%.
            assert recovered == pytest.approx(original, rel=0.05)
