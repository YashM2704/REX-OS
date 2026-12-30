"""Run:  python -m unittest discover tests"""
import ast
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
        """Only desktop.py reads the variable, so no test turns itself on in another way:
        os.getenv, os.environ[...], or other quotes. A docstring that says REX_DESKTOP_TESTS=1
        is no such name."""
        for path in Path(__file__).parent.glob("*.py"):
            if path.name in ("desktop.py", Path(__file__).name):  # these name it, to read it
                continue
            names = [node.value for node in ast.walk(ast.parse(path.read_text("utf-8")))
                     if isinstance(node, ast.Constant) and node.value == "REX_DESKTOP_TESTS"]
            self.assertEqual(names, [], path.name)


if __name__ == "__main__":
    unittest.main()
