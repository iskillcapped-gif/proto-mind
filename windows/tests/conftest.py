"""Keep the core's optional pytest pass usable on a Mac without the Windows UI stack."""

import sys
from importlib.util import find_spec

import pytest

if sys.platform != "win32":
    for package in ("PySide6", "av"):
        if find_spec(package) is None:
            pytest.skip(
                f"Windows desktop checks require {package}. See windows/TESTING.md.",
                allow_module_level=True,
            )
