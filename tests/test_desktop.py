"""Run:  python -m unittest discover tests"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).parent))
import desktop  # noqa: E402


class DesktopTests(unittest.TestCase):
    def test_they_run_only_for_1(self):
        for value, on in ((None, False), ("", False), ("0", False), ("no", False),
                          ("1", True)):
            environ = {} if value is None else {"REX_DESKTOP_TESTS": value}
            self.assertIs(desktop.wanted(environ), on, value)

    def test_every_desktop_test_asks_the_same_way(self):
        for path in Path(__file__).parent.glob("test_*.py"):
            if path.name == Path(__file__).name:    # this file names it, to look for it
                continue
            source = path.read_text("utf-8")
            self.assertFalse('environ.get("REX_DESKTOP_TESTS")' in source, path.name)


if __name__ == "__main__":
    unittest.main()
