"""Tests. `python3 -m unittest` runs the stdlib-only tests (tests/test_db_*.py, the `rdb` database tools).
The older tests are written for pytest (`pytest -q` runs everything); without pytest they are reported as skipped.
"""
import importlib
import re
import importlib.util
import sys
import unittest
from pathlib import Path

HERE = Path(__file__).resolve().parent
SRC = HERE.parent / "src"
if str(SRC) not in sys.path:
    sys.path.insert(0, str(SRC))


def load_tests(loader, standard_tests, pattern):
    have_pytest = importlib.util.find_spec("pytest") is not None
    suite = unittest.TestSuite()
    for f in sorted(HERE.glob(pattern or "test*.py")):
        src = f.read_text(encoding="utf-8")
        pytest_style = "import pytest" in src or "from .conftest" in src or (
            re.search(r"^def test_", src, re.M) and "unittest.TestCase" not in src)
        if not have_pytest and pytest_style:
            name = f.stem

            @unittest.skip(f"{name}: written for pytest, which is not installed (pip install -e '.[dev]'; pytest -q)")
            class Skipped(unittest.TestCase):
                def test_needs_pytest(self):
                    pass
            Skipped.__name__ = Skipped.__qualname__ = f"PytestOnly_{name}"
            suite.addTests(loader.loadTestsFromTestCase(Skipped))
            continue
        try:
            importlib.import_module(f"{__name__}.{f.stem}")
        except ModuleNotFoundError as e:
            if e.name not in ("pydantic", "pytest", "pypdf", "jinja2"):
                raise
            reason = f"{f.stem}: needs {e.name}, which is not installed (pip install -e '.[dev]')"

            @unittest.skip(reason)
            class Missing(unittest.TestCase):
                def test_needs_dependency(self):
                    pass
            Missing.__name__ = Missing.__qualname__ = f"NeedsDeps_{f.stem}"
            suite.addTests(loader.loadTestsFromTestCase(Missing))
            continue
        suite.addTests(loader.loadTestsFromName(f"{__name__}.{f.stem}"))
    return suite
