"""QDrainage hydrology: pure-Python rainfall-runoff calculation.

This package holds every number-producing routine in QDrainage that is not
terrain analysis. It imports **no QGIS, no Qt and no Processing** -- enforced by
``tests/test_no_qgis_imports.py`` -- so it runs and is tested in a bare Python
interpreter, and it works in **SI units internally** with imperial only at the
UI boundary (see :mod:`qdrainage.hydrology.units`).

Everything public is re-exported here, so downstream code writes
``from qdrainage.hydrology import Catchment, Scenario, run_scenario`` and stays
insulated from any later reshuffling of the submodules.

See ``README.md`` in this directory for the module map and the boundary rules.
"""

from __future__ import annotations

from .catchment import Catchment, Point2D
from .errors import (
    DataFormatError,
    FitError,
    HydrologyError,
    IDFRangeError,
    InsufficientDataError,
    InvalidParameterError,
    OutOfRangeError,
    RunCancelledError,
    UnitConversionError,
)
from .hydrographs import (
    Hydrograph,
    HydrographBasis,
    align,
    convolve,
    peak_flow_cumecs,
    resample,
    runoff_volume_m3,
    shift,
    superpose,
    time_to_peak_s,
    trim_trailing_zeros,
)
from .idf import (
    CoefficientIDF,
    IDFCoefficients,
    IDFCurve,
    IDFForm,
    TabulatedIDF,
    fit_coefficient_idf,
    load_idf_csv,
    write_idf_csv,
)
from .losses import (
    AMCCondition,
    ExcessRainfall,
    IaFormulation,
    LossResult,
    composite_curve_number,
    convert_cn_for_amc,
    incremental_excess,
    initial_abstraction_mm,
    potential_retention_mm,
    runoff_depth_mm,
)
from .rational import (
    RATIONAL_METRIC_CONSTANT,
    RationalResult,
    modified_rational_hydrograph,
    modified_rational_volume_m3,
    rational_peak_flow,
    rational_peak_flow_cumecs,
)
from .results import (
    CatchmentEventResult,
    HydrographRow,
    RunComparisonRow,
    RunResult,
    compare_runs,
    compute_catchment_event,
    hydrograph_to_rows,
    new_run_id,
    rows_to_hydrograph,
    run_scenario,
)
from .scenario import (
    DesignEvent,
    HydrographMethod,
    Scenario,
    build_storm_profile,
    design_intensity_mm_per_hr,
    design_storm_depths_mm,
    make_design_events,
    total_rainfall_depth_mm,
)
from .scs import (
    DEFAULT_PEAK_RATE_FACTOR,
    DEFAULT_TIMESTEP_FRACTION,
    UnitHydrographSpec,
    dimensionless_unit_hydrograph,
    peak_discharge_cumecs,
    scs_hydrograph,
    select_timestep_min,
    time_to_peak_hours,
    unit_hydrograph,
    unit_hydrograph_spec,
)
from .storage import (
    StageDischargeCurve,
    StageStorageCurve,
    StorageEstimate,
    required_storage,
    required_storage_from_hydrograph,
    runoff_volume_from_depth_m3,
    storage_ratio,
)
from .storms import (
    DEFAULT_PEAK_POSITION,
    SCS_CURVE_KINDS,
    StormProfile,
    StormProfileKind,
    alternating_block_profile,
    profile_from_csv,
    scs_type_curve_profile,
    uniform_profile,
    validate_profile,
)
from .tc import (
    AUTO_TC_AREA_THRESHOLD_KM2,
    DEFAULT_MIN_TC_MINUTES,
    ChannelSegment,
    ShallowConcentratedSegment,
    ShallowFlowSurface,
    SheetFlowSegment,
    TR55FlowPath,
    TcMethod,
    TcResult,
    apply_min_tc_floor,
    kirpich_tc_minutes,
    scs_lag_tc_minutes,
    resolve_tc_method_by_area,
    time_of_concentration,
    tr55_tc_minutes,
)
from .units import Dimension, UnitSystem, from_display, to_display, unit_label

__all__ = [
    # errors
    "HydrologyError",
    "InvalidParameterError",
    "OutOfRangeError",
    "IDFRangeError",
    "DataFormatError",
    "UnitConversionError",
    "FitError",
    "InsufficientDataError",
    "RunCancelledError",
    # units
    "UnitSystem",
    "Dimension",
    "to_display",
    "from_display",
    "unit_label",
    # catchment
    "Catchment",
    "Point2D",
    # time of concentration
    "TcMethod",
    "resolve_tc_method_by_area",
    "TcResult",
    "TR55FlowPath",
    "SheetFlowSegment",
    "ShallowConcentratedSegment",
    "ShallowFlowSurface",
    "ChannelSegment",
    "AUTO_TC_AREA_THRESHOLD_KM2",
    "DEFAULT_MIN_TC_MINUTES",
    "time_of_concentration",
    "kirpich_tc_minutes",
    "scs_lag_tc_minutes",
    "tr55_tc_minutes",
    "apply_min_tc_floor",
    # rainfall
    "IDFCurve",
    "TabulatedIDF",
    "CoefficientIDF",
    "IDFCoefficients",
    "IDFForm",
    "fit_coefficient_idf",
    "load_idf_csv",
    "write_idf_csv",
    # storms
    "StormProfile",
    "StormProfileKind",
    "SCS_CURVE_KINDS",
    "DEFAULT_PEAK_POSITION",
    "alternating_block_profile",
    "scs_type_curve_profile",
    "uniform_profile",
    "profile_from_csv",
    "validate_profile",
    # losses
    "IaFormulation",
    "AMCCondition",
    "LossResult",
    "ExcessRainfall",
    "potential_retention_mm",
    "initial_abstraction_mm",
    "convert_cn_for_amc",
    "runoff_depth_mm",
    "incremental_excess",
    "composite_curve_number",
    # hydrographs
    "Hydrograph",
    "HydrographBasis",
    "convolve",
    "superpose",
    "resample",
    "shift",
    "align",
    "peak_flow_cumecs",
    "time_to_peak_s",
    "runoff_volume_m3",
    "trim_trailing_zeros",
    # SCS
    "UnitHydrographSpec",
    "DEFAULT_PEAK_RATE_FACTOR",
    "DEFAULT_TIMESTEP_FRACTION",
    "select_timestep_min",
    "time_to_peak_hours",
    "peak_discharge_cumecs",
    "dimensionless_unit_hydrograph",
    "unit_hydrograph_spec",
    "unit_hydrograph",
    "scs_hydrograph",
    # rational
    "RATIONAL_METRIC_CONSTANT",
    "RationalResult",
    "rational_peak_flow_cumecs",
    "rational_peak_flow",
    "modified_rational_hydrograph",
    "modified_rational_volume_m3",
    # storage
    "StorageEstimate",
    "StageStorageCurve",
    "StageDischargeCurve",
    "storage_ratio",
    "runoff_volume_from_depth_m3",
    "required_storage",
    "required_storage_from_hydrograph",
    # scenario
    "Scenario",
    "DesignEvent",
    "HydrographMethod",
    "make_design_events",
    "total_rainfall_depth_mm",
    "design_intensity_mm_per_hr",
    "build_storm_profile",
    "design_storm_depths_mm",
    # results
    "RunResult",
    "CatchmentEventResult",
    "HydrographRow",
    "RunComparisonRow",
    "new_run_id",
    "run_scenario",
    "compute_catchment_event",
    "hydrograph_to_rows",
    "rows_to_hydrograph",
    "compare_runs",
]
