"""Run:  python -m unittest discover tests

One test opens a real File Explorer window for a moment. It is skipped unless you set
REX_DESKTOP_TESTS=1.
"""
import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

import win32gui
from win32com.client import Dispatch

from rex import look

NO_WRITES = """
import sys
from rex import look, refer
def stop_writes(event, args):
    if event == "open" and (set(str(args[1] or "")) & set("wax+") or (args[2] or 0) & 3):
        raise SystemExit(f"tried to write: {args}")
    if event in ("sqlite3.connect", "os.mkdir", "os.rename", "winreg.SetValue"):
        raise SystemExit(f"not allowed: {event}")
sys.addaudithook(stop_writes)
if "--break-the-rule" in sys.argv:
    open("history.txt", "w")
look.window(); look.explorer_tabs(); look.idle_seconds(); look.interrupt_state()
refer.this_file(look.window(), look.explorer_tabs())
"""


class Look(unittest.TestCase):
    def test_window_title_and_program(self):
        hwnd = win32gui.CreateWindow("Static", "REX परीक्षा", 0, 0, 0, 10, 10, 0, 0, 0, None)
        self.addCleanup(win32gui.DestroyWindow, hwnd)
        seen = look.window(hwnd)
        self.assertEqual((seen.title, seen.pid), ("REX परीक्षा", os.getpid()))
        self.assertTrue(os.path.samefile(seen.program, getattr(sys, "_base_executable", sys.executable)))

    def test_no_focused_window(self):
        with mock.patch.object(win32gui, "GetForegroundWindow", return_value=0):
            self.assertIsNone(look.window())

    def test_idle_survives_the_clock_restart(self):
        with mock.patch.object(look.win32api, "GetTickCount", return_value=500), \
             mock.patch.object(look.win32api, "GetLastInputInfo", return_value=2**32 - 1500):
            self.assertEqual(look.idle_seconds(), 2.0)

    def test_keeps_no_history(self):
        root = Path(look.__file__).resolve().parent.parent
        for extra, works in [([], True), (["--break-the-rule"], False)]:
            with tempfile.TemporaryDirectory() as folder:
                run = subprocess.run([sys.executable, "-c", NO_WRITES, *extra], cwd=folder,
                                     env={**os.environ, "PYTHONPATH": str(root)},
                                     capture_output=True, text=True)
                self.assertEqual(run.returncode == 0, works, run.stderr)
                self.assertEqual(os.listdir(folder), [])

    @unittest.skipUnless(os.environ.get("REX_DESKTOP_TESTS"), "opens a window")
    def test_explorer_selection(self):
        with tempfile.TemporaryDirectory() as temp:
            folder = Path(temp).resolve()
            file = folder / "chosen file.txt"
            file.write_text("x")
            (folder / "other.txt").write_text("x")
            subprocess.run(f'explorer.exe /select,"{file}"')
            try:
                end, mine = time.monotonic() + 15, []
                while time.monotonic() < end and not (mine and mine[0].selected):
                    time.sleep(0.2)
                    mine = [t for t in look.explorer_tabs() if t.folder == str(folder)]
                self.assertEqual([t.selected for t in mine], [(str(file),)])
                self.assertTrue(mine[0].is_showing)
            finally:
                for w in Dispatch("Shell.Application").Windows():
                    if w.Document.Folder.Self.Path == str(folder):
                        w.Quit()
                        break
                time.sleep(1)


if __name__ == "__main__":
    unittest.main()
