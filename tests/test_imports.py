"""Every N-V module must import (catches syntax errors in code the unit tests don't exercise, e.g. the voice loop)."""
import importlib
import pkgutil

import pytest

import nv

SKIP = {"nv.__main__", "nv.voice.__main__", "nv.vision.snip"}   # entry points that start GUIs/servers on import
MODULES = sorted(m.name for m in pkgutil.walk_packages(nv.__path__, "nv.") if m.name not in SKIP)


@pytest.mark.parametrize("name", MODULES)
def test_import(name):
    importlib.import_module(name)
