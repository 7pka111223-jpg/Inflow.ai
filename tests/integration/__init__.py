"""Marks ``tests/integration`` as a package.

``tests/`` itself has no ``__init__.py`` (its existing modules are plain,
non-packaged pytest files) -- this file exists only so this subdirectory's
modules can use ordinary relative imports (``from .conftest import ...``)
between each other and their own ``conftest.py``, without changing how
pytest collects or imports anything under ``tests/`` directly.
"""

from __future__ import annotations
