"""Run:  python -m unittest discover tests

What happens when REX stops waiting for a slow installer. The installer is a stand-in: a
small Python script in a throwaway folder. Nothing is installed and winget and pip don't run.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

from rex import package, winget
from rex.files import NoAnswer

ROOT = Path(__file__).resolve().parent.parent

# It waits for the file "go", then prints, and makes the file "finished" as its last act.
INSTALLER = """
import pathlib, sys, time
folder = pathlib.Path(sys.argv[1])
(folder / "started").touch()
end = time.monotonic() + 30
while not (folder / "go").exists() and time.monotonic() < end:
    time.sleep(0.02)
for number in range(2000):
    print("installing part", number, flush=True)
(folder / "finished").touch()
"""

# Like REX's worker: it runs the installer, stops waiting almost at once, and ends.
WORKER = """
import pathlib, sys
from rex import package, winget
which, script, folder = sys.argv[1:]
command = [sys.executable, "-I", script, folder]
winget.CHECK_SECONDS, winget.UPDATE_SECONDS, package.SECONDS = 0.2, 1, 1
winget.update_command = lambda *args: command
package.pip_command = lambda folder: command
real = winget.environment
winget.environment = lambda: {**real(), "TEMP": folder + r"\\temp"}
try:
    if which == "winget":
        winget.update("x", "1", lambda: None)
    else:
        package._run_pip("x", lambda: None)
except winget.StillRunning as error:
    (pathlib.Path(folder) / "said").write_text(str(error))
"""


class SlowInstaller(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.script = self.folder / "installer.py"
        self.script.write_text(INSTALLER)

    def appears(self, name, seconds=20):
        end = time.monotonic() + seconds
        while not (self.folder / name).exists() and time.monotonic() < end:
            time.sleep(0.05)
        return (self.folder / name).exists()

    def test_it_can_finish_after_rex_has_gone(self):
        for which in ("winget", "pip"):
            with self.subTest(which):
                for name in ("started", "go", "finished", "said"):
                    (self.folder / name).unlink(missing_ok=True)
                output = self.folder / "temp"
                output.mkdir(exist_ok=True)
                subprocess.run(
                    [sys.executable, "-c", WORKER, which, str(self.script), str(self.folder)],
                    cwd=ROOT, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL, timeout=30, check=True)
                self.assertIn(f"did not stop {which}", (self.folder / "said").read_text())
                self.assertTrue(self.appears("started"))
                self.assertFalse((self.folder / "finished").exists())
                (self.folder / "go").touch()
                self.assertTrue(self.appears("finished", 8), "the installer was broken off")
                end = time.monotonic() + 5      # the file with its words goes away by itself
                while os.listdir(output) and time.monotonic() < end:
                    time.sleep(0.05)
                self.assertEqual(os.listdir(output), [])

    def test_its_words_and_its_code(self):
        self.script.write_text("import sys; print('some words'); sys.stderr.write('an error');"
                               " sys.exit(3)")
        command = [sys.executable, "-I", str(self.script)]
        with mock.patch.object(winget, "update_command", lambda *args: command), \
                mock.patch.object(package, "pip_command", lambda folder: command):
            for code, text in (winget.update("x", "1", None), package._run_pip("x", None)):
                self.assertEqual(code, 3)
                self.assertIn("some words", text)
                self.assertIn("an error", text)

    def test_no_place_for_its_words(self):
        """Then no installer has started, and REX must say so."""
        temp = {**winget.environment(), "TEMP": str(self.folder / "missing")}
        with mock.patch.object(winget, "environment", lambda: temp), \
                mock.patch.object(winget, "path", lambda: "winget.exe"), \
                mock.patch.object(winget, "_start") as start:
            with self.assertRaisesRegex(NoAnswer, "nothing was installed"):
                winget.update("x", "1", None)
        start.assert_not_called()


if __name__ == "__main__":
    unittest.main()
