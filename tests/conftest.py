"""Shared pytest infrastructure for the QDrainage hydrology test suite.

Provides the ``validation_case`` marker and the ``record_validation`` fixture
used to retrofit worked-example and formula-derived ("analytic") checks so
they can be mechanically extracted into ``docs/validation.md`` by
``scripts/build_validation_doc.py``.

How it works
------------
``expected`` (and the value handed to ``record_validation``) is normally a
single float, but may instead be a tuple of floats when a worked example
pins several ordinates at once (e.g. a tabulated curve) -- the generated
document then reports the largest absolute difference across the tuple
instead of a single relative deviation.

A test that stands in for a "validation case" is decorated with::

    @pytest.mark.validation_case(
        method="...",        # short name of the method/formula under test
        kind="published",    # or "analytic" -- see module docstring below
        source="...",        # citation (published) or formula reference (analytic)
        expected=<float>,    # the reference value, as a module-level constant
        tolerance="...",     # human-readable tolerance, matching the assertion
        note="...",          # optional: explains a residual, rounding, etc.
    )

and, inside the test body, calls the ``record_validation`` fixture with the
value it already obtained from the implementation under test, e.g.::

    def test_foo(record_validation):
        result = some_module.some_function(...)
        record_validation(result)
        assert result == pytest.approx(expected, rel=0.01)

``record_validation`` does not assert anything -- it only reports a value the
test already computed via the real implementation, so the generated document
cannot drift from what the test suite actually exercises. The ``expected``
value on the marker must be a module-level constant, not re-derived inside
the decorator, and the test body should reference that same constant rather
than recomputing it, so there is exactly one place each reference value is
written down.

Only tests whose expected value is a genuine external or hand-derived
reference are decorated. Structural tests (round-trips, error-raising,
monotonicity, volume-conservation invariants) are not validation cases and
are left undecorated.

Kind values
-----------
``"published"``
    The expected value is taken from a named publication's worked example.
``"analytic"``
    The expected value was derived by hand from the published *formula*,
    independently of the implementation, but is not itself traceable to a
    printed worked example.

Output
------
Normal test runs (``pytest tests/``) do not write anything -- the collection
hook only emits a file when the ``QDRAINAGE_VALIDATION_OUTPUT`` environment
variable names a path, which ``scripts/build_validation_doc.py`` sets before
invoking pytest as a subprocess.
"""

from __future__ import annotations

import json
import os

import pytest

_VALIDATION_OUTPUT_ENV_VAR = "QDRAINAGE_VALIDATION_OUTPUT"

_records = []


@pytest.fixture
def record_validation(request):
    """Return a callable for reporting an already-computed value.

    Usage: ``record_validation(result)``, where ``result`` is the value the
    test obtained by calling the implementation under test. Stores the value
    on the pytest item so the ``pytest_runtest_makereport`` hook below can
    pick it up once the test has finished running.
    """

    def _record(computed_value):
        if isinstance(computed_value, (list, tuple)):
            request.node._qdrainage_computed = tuple(float(v) for v in computed_value)
        else:
            request.node._qdrainage_computed = float(computed_value)

    return _record


def pytest_runtest_makereport(item, call):
    if call.when != "call":
        return

    marker = item.get_closest_marker("validation_case")
    if marker is None:
        return

    kwargs = marker.kwargs
    computed = getattr(item, "_qdrainage_computed", None)
    passed = call.excinfo is None

    _records.append(
        {
            "nodeid": item.nodeid,
            "method": kwargs["method"],
            "kind": kwargs["kind"],
            "source": kwargs["source"],
            "expected": kwargs["expected"],
            "computed": computed,
            "tolerance": kwargs["tolerance"],
            "note": kwargs.get("note", ""),
            "passed": passed,
        }
    )


def pytest_sessionfinish(session, exitstatus):
    output_path = os.environ.get(_VALIDATION_OUTPUT_ENV_VAR)
    if not output_path:
        return
    with open(output_path, "w", encoding="utf-8") as handle:
        json.dump(_records, handle)
