"""Run:  python -m unittest discover tests

The live runner, with stand-ins: the worker is a stand-in, the look-ups are made up, and the
box is made but never shown. No test reads a real window or file.
"""
import ast
import sys
import tempfile
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import win32gui

from rex import front, store, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
import live_sentences  # noqa: E402
import test_front  # noqa: E402
import test_sentences  # noqa: E402
from sentences import A, B, Said  # noqa: E402


def said(id, text):
    return Said(id, text, "", (), (), "")


class Live(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.end)
        self.started = []
        for patch in (mock.patch.object(store, "DATABASE", Path(temp.name) / "rex.db"),
                      mock.patch.object(self.root, "deiconify", lambda: None),
                      mock.patch.object(win32gui, "GetForegroundWindow", lambda: 5),
                      mock.patch.object(front.look, "window",
                                        side_effect=AssertionError("read a real window")),
                      mock.patch.object(front.look, "explorer_tabs",
                                        side_effect=AssertionError("read Explorer")),
                      mock.patch.object(worker, "statuses", test_front.statuses),
                      mock.patch.object(front._user32, "AllowSetForegroundWindow", create=True)):
            patch.start()
            self.addCleanup(patch.stop)

    def end(self):
        try:
            self.root.update_idletasks()
            self.root.destroy()
        except tk.TclError:
            pass

    def runner(self, sentences=(*A, *B)):
        return live_sentences.Runner(self.root, sentences, self.start,
                                     lambda hwnd: test_sentences.Look())

    def start(self, name, job_input, database):
        self.started.append(name)
        process = test_front.Process()
        self.addCleanup(process.go.set)     # so its thread ends with the test
        return process

    def panel(self, runner):
        return runner.panel["text"]

    def test_all_32_run_and_the_runner_starts_no_change(self):
        runner = self.runner()
        seen = []
        while runner.next_button["state"] != "disabled":
            before = runner.at
            runner.next()
            if runner.at == before:     # the warning before B19, or the end
                continue
            seen.append(runner.current())
            self.assertIn(runner.current(), self.panel(runner))
            self.assertNotIn("password", runner.box.output.get("1.0", "end-1c").lower())
            if runner.current() in live_sentences.NEVER_START:
                self.assertIsNone(runner.started)
        self.assertEqual(seen, [s.id for s in (*A, *B)])
        self.assertEqual({CAPABILITIES[name].risk for name in self.started}, {"read"})
        self.assertIn("All sentences are done", self.panel(runner))

    def test_a_change_is_only_a_button_and_only_your_press_starts_it(self):
        runner = self.runner([said("X1", 'write "hi" in a.txt')])
        runner.next()
        self.assertEqual(self.started, [])
        self.assertIn("never starts a change", runner.box.output.get("1.0", "end-1c"))
        self.assertEqual([j.name for j in runner.offered], ["desktop_note"])
        runner.box.buttons.winfo_children()[0].invoke()     # you press it
        self.assertEqual(self.started, ["desktop_note"])

    def test_tasks_2_7_9_and_10_start_nothing_even_from_a_button(self):
        for id in sorted(live_sentences.NEVER_START):
            runner = self.runner([said(id, "how big is steam"), said(id, "turn on bluetooth?")])
            runner.next()
            runner.next()
            for button in runner.box.buttons.winfo_children():
                button.invoke()
            with self.assertRaises(live_sentences.Refused):
                runner.start("program_size", {"program_id": 4}, store.DATABASE)
        self.assertEqual(self.started, [])

    def test_before_b19_it_asks_for_a_harmless_file(self):
        runner = self.runner(B[17:19])
        runner.next()
        self.assertEqual(runner.current(), "B18")
        runner.next()
        self.assertEqual(runner.current(), "B18")
        self.assertIn("harmless file", self.panel(runner))
        self.assertEqual(runner.box.entry.get("1.0", "end-1c"), "")
        runner.next()
        self.assertEqual(runner.current(), "B19")

    def test_next_stops_a_reading_job_and_drops_its_words(self):
        runner = self.runner([said("X1", "how big is steam"), said("X2", "is bluetooth on")])
        runner.next()
        process = runner.box.process
        runner.next()
        self.assertTrue(process.killed)
        self.assertEqual(runner.box.entry.get("1.0", "end-1c"), "is bluetooth on")

    def test_next_waits_while_a_change_that_you_pressed_is_open(self):
        runner = self.runner([said("X1", 'write "hi" in a.txt'), said("X2", "is bluetooth on")])
        runner.next()
        runner.box.buttons.winfo_children()[0].invoke()
        runner.next()
        self.assertEqual(runner.current(), "X1")
        self.assertIn(front.WAIT_FOR_CHANGE, runner.box.output.get("1.0", "end-1c"))

    def test_the_runner_keeps_nothing(self):
        """No file, log or database is written, and only fixed words are printed."""
        tree = ast.parse(Path(live_sentences.__file__).read_text("utf-8"))
        names = {alias.name for node in ast.walk(tree)
                 if isinstance(node, (ast.Import, ast.ImportFrom)) for alias in node.names}
        modules = {node.module for node in ast.walk(tree) if isinstance(node, ast.ImportFrom)}
        self.assertFalse({"logging", "sqlite3", "json", "pickle", "shelve", "csv", "open",
                          "store"} & (names | modules))
        for node in ast.walk(tree):
            if isinstance(node, ast.Call):
                called = getattr(node.func, "id", None) or getattr(node.func, "attr", None)
                if isinstance(node.func, ast.Name):     # box.open() opens the box, not a file
                    self.assertNotIn(called, ("open", "exec", "eval"))
                self.assertNotIn(called, ("write", "write_text", "write_bytes", "dump",
                                          "connect", "execute"))
                if called == "print":
                    self.assertTrue(all(isinstance(a, (ast.Constant, ast.JoinedStr))
                                        for a in node.args))


if __name__ == "__main__":
    unittest.main()
