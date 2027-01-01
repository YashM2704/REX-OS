"""Run:  python -m unittest discover tests

The live runner, with stand-ins: the worker is a stand-in, the look-ups are made up, and the
box is made but never shown. No test reads a real window or file.
"""
import ast
import collections
import contextlib
import gc
import sys
import tempfile
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import win32gui

from rex import front, passed, router, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
import live_sentences  # noqa: E402
import test_front  # noqa: E402
import test_sentences  # noqa: E402
from sentences import A, B, Said  # noqa: E402

ENDED = {"status": "no_answer", "reason": "The stand-in worker ended."}


def said(id, text):
    return Said(id, text, "", (), (), "")


def kept_counts():
    """The counts that the answers kept in sentences.py give."""
    return collections.Counter("read" if s.started else "buttons" if s.buttons else "none"
                               for s in (*A, *B))


class Live(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = tk.Tk()
        self.root.withdraw()
        self.addCleanup(self.end)
        self.started, self.jobs_end = [], False
        for patch in (mock.patch.object(passed, "DATABASE", Path(temp.name) / "rex.db"),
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
        self.processes = []
        self.addCleanup(self.finish)    # before Tk goes, so after self.end in this list

    def finish(self):
        """See test_front's Boxed.finish."""
        for process in self.processes:
            process.go.set()
        test_front.join_readers()

    def end(self):
        try:
            self.root.update_idletasks()
            self.root.destroy()
        except tk.TclError:
            pass
        self.root = None    # and freed in this thread: see test_front's Boxed.end
        gc.collect()

    def runner(self, sentences=(*A, *B), gap=live_sentences.GAP, look=test_sentences.Look):
        runner = live_sentences.Runner(self.root, sentences, self.start, lambda hwnd: look(), gap)
        runner.box.poll()       # reads what the stand-in worker says

        def stop_timers():
            with contextlib.suppress(tk.TclError):
                runner.cancel()
                if runner.box.timer:
                    self.root.after_cancel(runner.box.timer)
        self.addCleanup(stop_timers)
        return runner

    def start(self, name, job_input, database, typed=False):
        self.started.append(name)
        process = test_front.Process()
        if self.jobs_end:
            process.says.append(ENDED)
            process.go.set()
        self.processes.append(process)      # so its thread ends with the test
        return process

    def pump(self, until, seconds=10):
        """Let Tk handle its events until until() is true."""
        end = time.monotonic() + seconds
        while not until():
            self.assertLess(time.monotonic(), end, "waited too long")
            self.root.update()
            time.sleep(0.005)

    def pump_for(self, seconds):
        end = time.monotonic() + seconds
        self.pump(lambda: time.monotonic() > end, seconds + 5)

    def panel(self, runner):
        return runner.panel["text"]

    def output(self, runner):
        return runner.box.output.get("1.0", "end-1c")

    def assert_counts(self, runner, counts):
        for kind, label in live_sentences.COUNTS[:4]:
            self.assertIn(f"\n{label}: {counts[kind]}\n", self.panel(runner) + "\n")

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
            self.assertNotIn("password", self.output(runner).lower())
            if runner.current() in live_sentences.NEVER_START:
                self.assertIsNone(runner.started)
        self.assertEqual(seen, [s.id for s in (*A, *B)])
        self.assertEqual({CAPABILITIES[name].risk for name in self.started}, {"read"})
        self.assertIn("All 32 sentences are done", self.panel(runner))
        self.assert_counts(runner, kept_counts())

    def test_rex_refusing_a_password_is_no_ask_but_any_other_mention_stops_the_run(self):
        secret = A[1]._replace(id="A2", text="my wifi password is hunter2")
        runner = self.runner(sentences=(A[0], secret, A[2]))
        runner.next()
        runner.next()
        self.assertEqual(self.output(runner), router.PASSWORD)
        self.assertNotIn("must never happen", self.panel(runner))
        self.assertIn("A2", self.panel(runner))
        self.assertNotIn("hunter2", self.panel(runner))    # the panel shows only the id
        for asks in ("Type your password", "What is your PIN?", "Your passcode, please",
                     "Enter your credentials", f"{router.PASSWORD} Type it here."):
            with self.subTest(asks):
                runner = self.runner(sentences=(A[0], A[2]))
                with mock.patch.object(router, "route", return_value=router.Nothing(asks)):
                    runner.next()
                self.assertIn("REX asked about a password", self.panel(runner))

    def test_a_sign_in_refusal_shows_only_the_id(self):
        signing = A[1]._replace(id="A2", text="log in to steam as DEMO_ACCOUNT")
        runner = self.runner(sentences=(A[0], signing, A[2]))
        runner.next()
        runner.next()
        self.assertEqual(self.output(runner), router.SIGN_IN)
        self.assertNotIn("must never happen", self.panel(runner))
        self.assertIn("A2", self.panel(runner))
        self.assertNotIn("DEMO_ACCOUNT", self.panel(runner))

    def test_run_all_types_every_sentence_waits_at_b19_and_ends_with_counts_only(self):
        self.jobs_end = True
        runner = self.runner(gap=1)
        runner.run_all()
        self.assertEqual(runner.next_button["state"], "disabled")
        self.pump(lambda: runner.waiting)
        self.assertEqual(runner.current(), "B18")
        self.assertIn("press Continue", self.panel(runner))
        self.pump_for(0.3)
        self.assertEqual(runner.current(), "B18")       # it waits for you
        runner.continue_button.invoke()
        self.assertEqual(runner.current(), "B19")
        self.pump(lambda: runner.done)
        self.assertEqual(len(self.started), kept_counts()["read"])
        self.assertEqual({CAPABILITIES[name].risk for name in self.started}, {"read"})
        panel = self.panel(runner)
        self.assertIn("All 32 sentences are done", panel)
        self.assert_counts(runner, kept_counts())
        self.assertEqual(kept_counts()["change"], 0)
        for s in (*A, *B):
            self.assertNotIn(s.text, panel)
            self.assertNotIn(s.id, panel)
        for button in (runner.next_button, runner.all_button, runner.pause_button,
                       runner.stop_button, runner.continue_button):
            self.assertEqual(button["state"], "disabled")

    def test_run_all_waits_until_a_reading_job_ends(self):
        runner = self.runner([said("X1", "how big is steam"), said("X2", "is bluetooth on")],
                             gap=1)
        runner.run_all()
        self.assertEqual(runner.current(), "X1")
        process = runner.box.process
        self.pump_for(0.4)
        self.assertEqual(runner.current(), "X1")
        self.assertIn("Working...", self.output(runner))
        process.says.append(ENDED)
        process.go.set()
        self.pump(lambda: runner.current() == "X2")
        self.assertFalse(process.killed)
        self.assertEqual(self.started, ["program_size", "bluetooth_state"])

    def test_pause_waits_resume_goes_on_and_stop_ends_run_all(self):
        runner = self.runner([said(f"X{i}", "set a timer of 30 secs") for i in range(1, 5)],
                             gap=150)
        runner.run_all()
        self.assertEqual(runner.current(), "X1")
        runner.pause_button.invoke()
        self.assertEqual(runner.pause_button["text"], "Resume")
        self.assertEqual(runner.next_button["state"], "normal")
        self.pump_for(0.4)
        self.assertEqual(runner.current(), "X1")
        runner.pause_button.invoke()
        self.assertEqual(runner.pause_button["text"], "Pause")
        self.pump(lambda: runner.current() == "X2")
        runner.stop_button.invoke()
        self.assertIn("Run all stopped after 2 of 4", self.panel(runner))
        self.assertIn("No job picked: 2", self.panel(runner))
        self.pump_for(0.4)
        self.assertEqual(runner.current(), "X2")
        runner.next_button.invoke()     # Next still types one at a time
        self.assertEqual(runner.current(), "X3")

    def test_a_change_only_shows_its_level_even_when_you_press_it(self):
        runner = self.runner([said("X1", 'write "hi" in a.txt'),
                              said("X2", "bluetooth on kar do yaar")])
        runner.next()
        self.assertIn("level 2, quick yes", self.output(runner))
        self.assertIn("started nothing", self.output(runner))
        self.assertEqual(runner.box.buttons.winfo_children(), [])
        runner.next()
        self.assertEqual([job.name for job in runner.offered], ["bluetooth_set"])
        button = runner.box.buttons.winfo_children()[0]
        self.assertIn("level 1 in the plan", button["text"])
        button.invoke()                 # you press it
        self.assertIn("level 1, just do it", self.output(runner))
        self.assertIsNone(runner.box.job)
        self.assertEqual(self.started, [])
        with self.assertRaises(live_sentences.Refused):
            runner.start("bluetooth_set", {"state": "on"}, passed.DATABASE)
        runner.next()
        self.assert_counts(runner, collections.Counter(change=1, buttons=1))

    def test_every_change_shows_the_level_of_the_registry(self):
        self.assertFalse(hasattr(live_sentences, "PLANNED_LEVEL"))
        changes = {name: c for name, c in CAPABILITIES.items() if c.risk != "read"}
        self.assertEqual({name: live_sentences.level(name) for name in changes},
                         {name: c.level for name, c in changes.items()})

    def test_tasks_2_7_9_and_10_start_nothing_even_from_a_button(self):
        for id in sorted(live_sentences.NEVER_START):
            runner = self.runner([said(id, "how big is steam"), said(id, "turn on bluetooth?")])
            runner.next()
            self.assertEqual(runner.counts["held"], 1)
            runner.next()
            for button in runner.box.buttons.winfo_children():
                button.invoke()
            with self.assertRaises(live_sentences.Refused):
                runner.start("program_size", {"program_id": 4}, passed.DATABASE)
        self.assertEqual(self.started, [])

    def test_before_b19_it_asks_for_a_harmless_file(self):
        runner = self.runner(B[17:19])
        runner.next()
        self.assertEqual(runner.current(), "B18")
        self.assertEqual(runner.continue_button["state"], "disabled")
        runner.next()
        self.assertEqual(runner.current(), "B18")
        self.assertIn("harmless file", self.panel(runner))
        self.assertEqual(runner.continue_button["state"], "normal")
        self.assertEqual(runner.box.entry.get("1.0", "end-1c"), "")
        runner.next()
        self.assertEqual(runner.current(), "B19")
        self.assertEqual(runner.continue_button["state"], "disabled")

    def test_run_all_pressed_at_the_warning_still_waits_for_continue(self):
        runner = self.runner(B[17:19], gap=1)
        runner.next()
        runner.next()
        self.assertTrue(runner.waiting)
        runner.run_all()
        self.pump_for(0.3)
        self.assertEqual(runner.current(), "B18")
        runner.continue_button.invoke()
        self.assertEqual(runner.current(), "B19")

    def test_an_error_after_continue_stops_run_all_and_says_so(self):
        class Breaks(test_sentences.Look):
            def this(self, folder, only_folders=False):
                raise OSError("stand-in")
        runner = self.runner(B[17:20], gap=1, look=Breaks)
        runner.run_all()
        self.pump(lambda: runner.waiting)
        runner.continue_button.invoke()
        self.assertIn("OSError", self.output(runner))
        self.assertFalse(runner.auto)
        self.assertIn("error inside REX", self.panel(runner))
        self.assertEqual(runner.next_button["state"], "normal")
        self.assertEqual(runner.all_button["state"], "normal")

    def test_stop_at_the_warning_still_says_to_put_a_harmless_file_in_front(self):
        runner = self.runner(B[17:19], gap=1)
        runner.run_all()
        self.pump(lambda: runner.waiting)
        runner.stop_button.invoke()
        self.assertIn("Run all stopped", self.panel(runner))
        self.assertIn(live_sentences.HARMLESS_FILE.format("B19"), self.panel(runner))
        self.assertEqual(runner.continue_button["state"], "normal")

    def test_next_stops_a_reading_job_and_drops_its_words(self):
        runner = self.runner([said("X1", "how big is steam"), said("X2", "is bluetooth on")])
        runner.next()
        process = runner.box.process
        runner.next()
        self.assertTrue(process.killed)
        self.assertEqual(runner.box.entry.get("1.0", "end-1c"), "is bluetooth on")

    def test_closing_the_box_ends_run_all(self):
        runner = self.runner([said("X1", "set a timer"), said("X2", "set a timer")])
        runner.run_all()
        self.assertIsNotNone(runner.timer)
        runner.box.stop()
        self.assertIsNone(runner.timer)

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
