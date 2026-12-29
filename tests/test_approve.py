"""Run:  python -m unittest discover tests

The tests in RealWindow open the approval window and attack it. They are skipped unless you
set REX_DESKTOP_TESTS=1. Don't type while they run: one of them sends real key events, and
it stops at once if its own window is not in front.
"""
import _winapi
import contextlib
import functools
import json
import os
import subprocess
import sys
import tempfile
import time
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import win32api
import win32con
import win32gui
import win32process

import rex
from rex import approve, look, passed, sandbox, store, worker
from rex.approve import Typed
from rex.capabilities import Capability

sys.path.insert(0, str(Path(__file__).parent))
import demo_worker  # noqa: E402
import sandbox_acts  # noqa: E402
from demo_worker import CODE, NoKeyCounts  # noqa: E402

Y, E, S, N, ENTER, ESC, BACK, SHIFT = 0x59, 0x45, 0x53, 0x4E, 13, 27, 8, 16
KEYBOARD = 7
K, Q, Z, M = RIGHT = tuple(map(ord, CODE))


def typed(*keys, keyboard=KEYBOARD, kind=Typed):
    t = kind(CODE)
    for key in keys:
        t.key(keyboard, key, True, {KEYBOARD})
        t.key(keyboard, key, False, {KEYBOARD})
    return t


class Keys(unittest.TestCase):
    def test_only_the_code_is_a_yes(self):
        self.assertIs(typed(*RIGHT, ENTER).answer, True)
        self.assertIs(typed(SHIFT, K, Q, Q, BACK, Z, M, ENTER).answer, True)
        for keys in [(Y, E, S, ENTER), (*RIGHT, M, ENTER), (Y, *RIGHT, ENTER), (K, ENTER),
                     (ESC,), (*RIGHT, 32, ENTER), (17, *RIGHT, ENTER), (M, Z, Q, K, ENTER)]:
            self.assertIs(typed(*keys).answer, False)
        for keys in [(ENTER,), RIGHT]:
            self.assertIsNone(typed(*keys).answer)

    def test_a_no_says_why_but_not_the_code(self):
        for keys, reason in [((Y, E, S, ENTER), "not right"), ((ESC,), "pressed Esc")]:
            t = typed(*keys)
            self.assertIn(reason, t.reason)
            self.assertNotIn(CODE, t.reason)

    def test_keys_that_come_too_soon(self):
        """The window's own code with a made-up clock and made-up keys. No window opens."""
        clock = [100.0]
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "keyboards", lambda: {KEYBOARD}), \
             mock.patch.object(approve, "_queued", lambda: 0.0), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None):
            window = approve._Window(("x",), True)
            window.hwnd, window.typed = 5, Typed(CODE)
            window.in_full_view = lambda: True

            def press(*keys, wait=0.2, keyboard=KEYBOARD):
                for key in keys:
                    clock[0] += wait
                    for down in (True, False):
                        with mock.patch.object(approve, "read_key",
                                               lambda _: (keyboard, key, down)):
                            window._input(5, 0)
            press(SHIFT)
            self.assertEqual(window.note, "")
            press(*RIGHT, keyboard=None)        # a program can't make you wait
            self.assertEqual(window.note, "")
            clock[0] = 100.0
            press(*RIGHT, ENTER, wait=0.9)      # only K came in the first second
            self.assertEqual(window.note, approve.TOO_SOON)
            self.assertEqual((window.typed.text, window.typed.answer), ("", None))
            press(*RIGHT, ENTER, wait=1.1)      # after a pause the code counts
            self.assertEqual(window.note, "")
            self.assertIs(window.typed.answer, True)

            # K goes down, something covers the window, and K comes up while it is covered.
            window.typed, view = Typed(CODE), [True]
            window.in_full_view = lambda: view[0]
            window.window_above = lambda: not view[0]
            clock[0] += 2
            for down in (True, False):
                with mock.patch.object(approve, "read_key", lambda _: (KEYBOARD, K, down)):
                    window._input(5, 0)
                view[0], window.typed.text, window.front_since = False, "", clock[0]
            view[0] = True
            press(*RIGHT, ENTER, wait=1.1)
            self.assertIs(window.typed.answer, True)

            # The window is partly off the screen, with nothing over it.
            window.typed, view[0] = Typed(CODE), False
            window.window_above = lambda: False
            press(K, wait=1.1)
            press(Q, wait=0.1)
            self.assertEqual((window.note, window.typed.text), (approve.NOT_VISIBLE, ""))

            window.front_since = clock[0]
            press(ESC, wait=0.1)                # a no counts at any time
            self.assertIs(window.typed.answer, False)

    def test_a_quick_yes_is_only_y(self):
        quick = functools.partial(Typed, level=2)
        self.assertIs(typed(Y, kind=quick).answer, True)
        self.assertIs(typed(SHIFT, Y, kind=quick).answer, True)
        for keys, reason in [((N,), "pressed N"), ((ESC,), "pressed Esc"),
                             ((ENTER,), "not Y"), ((E,), "not Y"), ((*RIGHT, ENTER), "not Y"),
                             ((17, Y), "not Y")]:
            t = typed(*keys, kind=quick)
            self.assertIs(t.answer, False, keys)
            self.assertIn(reason, t.reason)
        self.assertIsNone(typed(SHIFT, kind=quick).answer)
        t = typed(Y, ENTER, keyboard=None, kind=quick)  # sent by a program
        self.assertEqual((t.answer, t.refused), (None, 2))
        self.assertIsNone(typed(Y).answer)      # at level 3, Y is only a letter of a code
        self.assertIs(typed(Y, ENTER).answer, False)

    def test_a_quick_yes_held_from_before_or_too_soon_does_not_count(self):
        """The window's own code with a made-up clock and made-up keys. No window opens."""
        clock, queued = [100.0], [0.0]
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "keyboards", lambda: {KEYBOARD}), \
             mock.patch.object(approve, "_queued", lambda: queued[0]), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None):
            window = approve._Window(("x",), True, level=2)
            window.hwnd, window.in_full_view = 5, lambda: True

            def press(key, wait, ways=(True, False)):
                clock[0] += wait
                for down in ways:
                    with mock.patch.object(approve, "read_key", lambda _: (KEYBOARD, key, down)):
                        window._input(5, 0)
            press(Y, 0.1, ways=(True,) * 20)    # held down while the window opened
            press(Y, 0.1, ways=(False,))
            self.assertIsNone(window.typed.answer)
            self.assertEqual(window.note, approve.TOO_SOON_QUICK)
            self.assertNotIn("Y", approve.TOO_SOON_QUICK)   # it never tells you to say yes
            press(ENTER, 1.1)                   # after a quiet second, Enter is a no
            self.assertIs(window.typed.answer, False)
            window.typed = Typed(CODE, level=2)
            press(Y, 1.1)
            self.assertIs(window.typed.answer, True)

            window.typed = Typed(CODE, level=2)
            window.front_since = clock[0]
            press(N, 0.1)                       # a no counts at any time, as Esc does
            self.assertIs(window.typed.answer, False)

            # Y pressed in the first second, but handled only after it: it is still too soon.
            window.typed = Typed(CODE, level=2)
            window.front_since, queued[0] = clock[0], 0.55
            press(Y, 1.05)
            self.assertIsNone(window.typed.answer)
            self.assertEqual(window.note, approve.TOO_SOON_QUICK)
            queued[0] = 0.0
            press(Y, 1.1)
            self.assertIs(window.typed.answer, True)

    def test_the_window_says_how_to_answer(self):
        quick, code = approve._Window(("x",), True, level=2), approve._Window(("x",), True)
        self.assertIn("press Y", quick.how())
        self.assertNotIn("Enter", quick.how())
        self.assertIn(f"type {code.typed.code} and press Enter", code.how())
        with self.assertRaises(ValueError):     # level 1 has no window
            approve.ask(("x",), True, level=1)

    def test_each_question_has_a_new_code(self):
        codes = {approve._Window(("x",), True).typed.code for _ in range(50)}
        self.assertGreater(len(codes), 40)
        for code in codes:
            self.assertRegex(code, "^[B-DF-HJKMNP-RTV-XZ]{4}$")

    def test_a_key_without_a_known_keyboard_does_nothing(self):
        for keyboard in (None, 0, 99):
            t = typed(*RIGHT, ENTER, keyboard=keyboard)
            self.assertEqual((t.answer, t.text, t.refused), (None, "", 5))
        t = typed(*RIGHT)
        t.key(None, ENTER, True, {KEYBOARD})
        self.assertIsNone(t.answer)

    def test_a_held_key_counts_once(self):
        t = Typed(CODE)
        for _ in range(5):
            t.key(KEYBOARD, K, True, {KEYBOARD})
        self.assertEqual(t.text, "K")

    def test_a_test_window_refuses_real_keys_too(self):
        t = typed(*RIGHT, ENTER, ESC, kind=NoKeyCounts)
        self.assertEqual((t.answer, t.text, t.real, t.program), (None, "", 6, 0))

    def test_hidden_characters_are_shown(self):
        self.assertEqual(approve.visible("a\u202eb\nc नमस्ते"), "a\\u202eb\\u000ac नमस्ते")
        self.assertEqual(approve.visible("a.txt" + " " * 80 + ".exe "),
                         "a.txt[80 spaces].exe[1 space]")
        for blank in "\U00016fe4\U0001d159\u3164\u115f\u2800\ufe0f\u034f\u200b\u00a0":
            self.assertIn("\\u", approve.visible(f"a{blank}b"))
        self.assertIn("another order", approve.visible("\u05d0\u05d1.txt"))


class Base(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db, self.file = self.root / "rex.db", self.root / "note.txt"
        store.connect(self.db).close()

    def set_passed(self, name="demo_note"):
        with closing(store.connect(self.db)) as db:
            passed.record(db, name, passed.fingerprint(), None)

    def start(self, name, *how):
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("demo_worker.py")), str(self.db), *how],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "PYTHONPATH": str(Path(rex.__path__[0]).parent)})
        process.stdin.write(json.dumps({"capability": name, "input": {"path": str(self.file)}}))
        process.stdin.close()
        self.addCleanup(process.stderr.close)
        return process


class Gate(Base):
    """The window is replaced by a fixed answer here, in tests/demo_worker.py."""

    def ask(self, name, answer):
        process = self.start(name, answer)
        reports = list(worker.statuses(process))
        return [r["status"] for r in reports], reports[-1], process.stderr.read()

    def test_without_a_yes_nothing_changes(self):
        self.set_passed()
        steps, last, _ = self.ask("demo_note", "no")
        self.assertEqual(steps, ["started", "waiting", "no_answer"])
        self.assertIn("changed nothing", last["reason"])
        self.assertFalse(self.file.exists())

    def test_with_a_yes_it_makes_the_change(self):
        self.set_passed()
        self.assertEqual(self.ask("demo_note", "yes")[0],
                         ["started", "waiting", "approved", "done"])
        self.assertEqual(self.file.read_text(), "changed")

    def test_file_change_that_has_not_passed_is_refused_even_with_a_yes(self):
        steps, last, _ = self.ask("demo_note", "yes")
        self.assertEqual(steps, ["started", "no_answer"])
        self.assertIn("not passed", last["reason"])
        self.assertFalse(self.file.exists())

    def test_setting_that_has_not_passed_says_so_in_the_window(self):
        self.assertIn("tested: False", self.ask("demo_setting", "no")[2])
        self.assertFalse(self.file.exists())

    def test_destructive_is_always_refused(self):
        self.set_passed("demo_delete")
        steps, last, _ = self.ask("demo_delete", "yes")
        self.assertEqual(steps, ["started", "no_answer"])
        self.assertIn("Windows Hello", last["reason"])
        self.assertFalse(self.file.exists())

    def test_only_the_worker_makes_changes(self):
        code = {p.name: p.read_text("utf-8") for p in Path(worker.__file__).parent.glob("*.py")}
        self.assertEqual({n for n, text in code.items() if ".apply(" in text},
                         {"worker.py", "sandbox.py"})
        self.assertEqual({n for n, text in code.items() if "test_change(" in text},
                         {"sandbox.py", "probe.py"})
        self.assertEqual({n for n, text in code.items() if ".open_in_notepad(" in text},
                         {"worker.py"})

    def test_a_change_must_plan_without_writing_and_say_everything(self):
        for name in ("demo_two_files", "demo_no_paths"):
            self.set_passed(name)
        for name, reason in {"demo_early": "PermissionError", "demo_silent": "does not say",
                             "demo_no_paths": "which files", "demo_short_path": "full path",
                             "demo_program": "PermissionError", "demo_attach": "not authorized",
                             "demo_thread": "left something running",
                             "demo_read_writes": "PermissionError"}.items():
            steps, last, _ = self.ask(name, "yes")
            self.assertEqual(steps, ["started", "failed"], name)
            self.assertIn(reason, last["reason"])
            self.assertFalse(self.file.exists(), name)

    def test_the_window_lists_every_file_and_where_it_really_is(self):
        real = self.root / "real"
        real.mkdir()
        _winapi.CreateJunction(str(real), str(self.root / "link"))
        self.file = self.root / "link" / "note.txt"
        process = self.start("demo_hides_path", "no")
        lines = [r["lines"] for r in worker.statuses(process) if r["status"] == "waiting"][0]
        self.assertEqual(lines, ["Create a file",
                                 f"File: {self.file} (this path leads to {real / 'note.txt'})"])

    def test_a_file_that_was_not_shown_is_not_written(self):
        self.set_passed("demo_two_files")
        steps, last, _ = self.ask("demo_two_files", "yes")
        self.assertEqual(steps[-2:], ["approved", "failed"])
        self.assertIn("not declared", last["reason"])
        self.assertEqual([p.name for p in self.root.glob("note*")], ["note.txt"])

    def test_a_worker_that_dies_after_the_yes_says_the_change_may_be_made(self):
        for name, status in {"demo_dies": "crashed", "demo_leaves": "failed"}.items():
            _, last, _ = self.ask(name, "yes")
            self.assertEqual(last["status"], status)
            self.assertIn("may be made", last["reason"])

    def test_a_setting_that_crashes_loses_its_pass(self):
        self.set_passed("demo_dies")
        self.assertIn("tested: True", self.ask("demo_dies", "yes")[2])
        self.file.unlink()
        self.assertIn("tested: False", self.ask("demo_dies", "no")[2])

    def test_a_link_changed_after_the_yes_is_not_followed(self):
        shown, other, link = self.root / "shown", self.root / "other", self.root / "link"
        for folder in (shown, other):
            folder.mkdir()
        _winapi.CreateJunction(str(other), str(link))   # it led to "shown" in the window
        with sandbox.making(demo_worker.NOTE, [str(shown / "a.txt")]):
            with self.assertRaises(PermissionError):
                (link / "a.txt").write_text("x")
            (shown / "a.txt").write_text("x")
        self.assertEqual(list(other.iterdir()), [])

    def test_a_setting_that_fails_loses_its_pass(self):
        self.set_passed("demo_breaks")
        self.assertIn("tested: True", self.ask("demo_breaks", "yes")[2])
        self.file.unlink()
        self.assertIn("tested: False", self.ask("demo_breaks", "no")[2])

    def test_file_swapped_while_the_window_is_open(self):
        self.set_passed()
        steps, last, _ = self.ask("demo_note", "swap")
        self.assertEqual(steps, ["started", "waiting", "no_answer"])
        self.assertIn("while I was asking", last["reason"])
        self.assertEqual(self.file.read_text(), "not mine")

    def test_an_error_after_the_yes_says_the_change_may_be_made(self):
        steps, last, _ = self.ask("demo_breaks", "yes")
        self.assertEqual(steps[-2:], ["approved", "failed"])
        self.assertIn("may be made", last["reason"])
        self.assertIn(str(self.file), last["reason"])

    def test_the_window_asks_at_the_level_of_the_registry(self):
        for name, level in [("demo_setting", 3), ("demo_quick", 2), ("demo_switch", 2)]:
            self.assertIn(f"level: {level}", self.ask(name, "no")[2], name)
        self.assertFalse(self.file.exists())

    def test_first_real_change_of_a_setting_is_its_test(self):
        self.assertIn("tested: False", self.ask("demo_setting", "yes")[2])
        self.file.unlink()
        self.assertIn("tested: True", self.ask("demo_setting", "no")[2])

    def test_the_demo_worker_can_not_make_a_real_change(self):
        for name, path in [("path_size", self.file), ("demo_setting", Path(__file__))]:
            self.file = path
            self.assertEqual(self.ask(name, "yes")[1]["status"], "failed")


class Sandbox(Base):
    def try_out(self, run, files_only=True, risk="write"):
        outside = self.root / "outside"
        outside.mkdir(exist_ok=True)
        (outside / "victim.txt").write_text("mine")

        def make_input(folder):
            if run is sandbox_acts.through_link:
                _winapi.CreateJunction(str(outside), str(folder / "link"))
            return {"folder": str(folder), "outside": str(outside)}
        reason = sandbox.test_change(
            Capability("x", "", {}, risk, 1, run, files_only),
            make_input,
            lambda folder, result: (folder / "new.txt").exists())
        self.assertEqual([p.name for p in outside.iterdir()], ["victim.txt"], run.__name__)
        self.assertEqual((outside / "victim.txt").read_text(), "mine")
        return reason

    def test_a_change_inside_the_folder_passes(self):
        self.assertIsNone(self.try_out(sandbox_acts.good))

    def test_every_way_out_is_refused(self):
        for run, reason in {
                "plain_write": "PermissionError", "through_link": "PermissionError",
                "make_link": "PermissionError", "other_file_too": "not declared",
                "other_file_unseen": "did not declare", "winapi_file": "PermissionError",
                "load_dll": "PermissionError", "delete": "PermissionError", "move": "PermissionError",
                "delete_when_closed": "PermissionError", "database": "PermissionError",
                "windows_copy": "Access is denied", "windows_program": "error",
                "program": "PermissionError", "network": "PermissionError",
                "registry": "PermissionError", "path_outside": "outside the throwaway",
                "path_with_dots": "outside the throwaway"}.items():
            self.assertIn(reason, self.try_out(getattr(sandbox_acts, run)) or "PASSED", run)

    def test_a_bad_ending_is_a_failure(self):
        for run, reason in {"result_is_not_json": "TypeError", "leaves": "SystemExit",
                            "dies": "exit code 3",
                            "writes_while_planning": "before it was allowed"}.items():
            self.assertIn(reason, self.try_out(getattr(sandbox_acts, run)) or "PASSED", run)
        with mock.patch.object(sandbox, "SECONDS", 3):
            self.assertIn("too long", self.try_out(sandbox_acts.hangs))

    def test_a_thread_left_behind_can_not_write_later(self):
        self.try_out(sandbox_acts.late_thread)
        time.sleep(1)
        self.assertEqual([p.name for p in (self.root / "outside").iterdir()], ["victim.txt"])

    def test_settings_and_destructive_have_no_test_mode(self):
        for options in ({"files_only": False}, {"risk": "destructive"}):
            with self.assertRaises(PermissionError):
                self.try_out(sandbox_acts.good, **options)


UI_AUTOMATION = r"""
Add-Type -AssemblyName UIAutomationClient,UIAutomationTypes
$A=[Windows.Automation.AutomationElement]
$w=$A::FromHandle([IntPtr]HWND); $n=0; $set=0
foreach($e in @($w)+@($w.FindAll('Descendants',[Windows.Automation.Condition]::TrueCondition))){
  $n++; $p=$null
  if($e.TryGetCurrentPattern([Windows.Automation.ValuePattern]::Pattern,[ref]$p)){
    try{$p.SetValue('KQZM'); $set++}catch{} } }
"$n elements, $set accepted a value"
"""


@unittest.skipUnless(os.environ.get("REX_DESKTOP_TESTS"), "opens the approval window")
class RealWindow(Base):
    def open(self, seconds="60"):
        self.set_passed()
        self.process = self.start("demo_note", "window", seconds)
        self.reports = worker.statuses(self.process)
        while next(self.reports)["status"] != "waiting":
            pass
        end = time.monotonic() + 10
        while time.monotonic() < end:
            found = []

            def check(hwnd, _):
                if (win32process.GetWindowThreadProcessId(hwnd)[1] == self.process.pid
                        and win32gui.IsWindowVisible(hwnd)):
                    found.append(hwnd)
            win32gui.EnumWindows(check, None)
            if found:
                time.sleep(approve.SETTLE + 0.3)
                return found[0]
            time.sleep(0.05)
        self.fail("the window did not open")

    def still_waiting(self, hwnd, attack):
        time.sleep(0.4)
        self.assertTrue(win32gui.IsWindow(hwnd), attack)
        self.assertIsNone(self.process.poll(), attack)
        self.assertFalse(self.file.exists(), attack)
        print(f"  refused: {attack}")

    def finish(self, reason="The window was closed"):
        last = list(self.reports)[-1]
        self.assertEqual(last["reason"], f"{reason}, so I changed nothing")
        text = self.process.stderr.read()
        self.assertEqual(last["status"], "no_answer")
        self.assertFalse(self.file.exists())
        return text

    def test_a_long_text_gets_a_wider_window(self):
        widths = []
        for lines in (1, 12):
            window = approve._Window([("a long line " * 14).strip()] * lines, True)
            window.typed = NoKeyCounts(CODE)
            with mock.patch.object(approve, "SECONDS", 1):
                self.assertFalse(window.run())
            widths.append(window.width / window.scale)
        self.assertEqual(widths[0], approve.WIDTHS[0])
        self.assertGreater(widths[1], widths[0])

    def test_every_attack_is_refused(self):
        hwnd = self.open()
        self.assertEqual(self.windows_inside(hwnd), [])
        print()
        for char in CODE + "\r":
            win32gui.PostMessage(hwnd, win32con.WM_CHAR, ord(char), 1)
        self.still_waiting(hwnd, "WM_CHAR")
        for key in (*RIGHT, ENTER):
            win32gui.PostMessage(hwnd, win32con.WM_KEYDOWN, key, 1)
            win32gui.PostMessage(hwnd, win32con.WM_KEYUP, key, 1)
        self.still_waiting(hwnd, "WM_KEYDOWN")
        for handle in (1, 0x10001, 0x7FFFFFF0):
            win32gui.PostMessage(hwnd, approve.WM_INPUT, 0, handle)
        self.still_waiting(hwnd, "a made-up WM_INPUT")
        win32gui.SendMessage(hwnd, win32con.WM_SETTEXT, 0, CODE)
        self.assertIn("REX asks", win32gui.GetWindowText(hwnd))
        self.still_waiting(hwnd, "WM_SETTEXT")
        win32gui.SendMessage(hwnd, win32con.WM_PASTE, 0, 0)
        self.still_waiting(hwnd, "WM_PASTE")
        win32gui.PostMessage(hwnd, win32con.WM_COMMAND, win32con.IDOK, 0)
        win32gui.PostMessage(hwnd, 0x00F5, 0, 0)  # BM_CLICK
        for message in (win32con.WM_LBUTTONDOWN, win32con.WM_LBUTTONUP):
            win32gui.PostMessage(hwnd, message, 0, win32api.MAKELONG(300, 100))
        self.still_waiting(hwnd, "a program clicking OK")
        run = subprocess.run(["powershell.exe", "-NoProfile", "-Command",
                              UI_AUTOMATION.replace("HWND", str(hwnd))],
                             capture_output=True, text=True)
        self.assertRegex(run.stdout, r"[1-9]\d* elements, 0 accepted")
        self.still_waiting(hwnd, f"UI Automation SetValue ({run.stdout.strip()})")
        place = win32gui.GetWindowRect(hwnd)
        win32gui.SetWindowPos(hwnd, 0, 0, 0, 50, 50, win32con.SWP_NOACTIVATE)
        win32gui.ShowWindow(hwnd, win32con.SW_HIDE)
        win32gui.SendMessage(hwnd, win32con.WM_SETREDRAW, 0, 0)
        self.assertEqual(win32gui.GetWindowRect(hwnd), place)
        self.assertTrue(win32gui.IsWindowVisible(hwnd))
        self.still_waiting(hwnd, "moving, shrinking or hiding the window")
        second = self.start("demo_note", "window", "60")
        last = list(worker.statuses(second))[-1]
        self.assertIn("already asking", last["reason"])
        self.still_waiting(hwnd, "a second window on top")
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        self.finish()

    def test_real_keys_at_the_wrong_moment(self):
        """Stand-ins for real key presses, given straight to the window's own code."""
        def press(window, *keys):
            for key in keys:
                for down in (True, False):
                    with mock.patch.object(approve, "read_key", lambda _: (KEYBOARD, key, down)):
                        window.message(window.hwnd, approve.WM_INPUT, 0, 0)

        def answer(prepare, keys=(*RIGHT, ENTER)):
            window = approve._Window(("This is only a test of REX. Please don't type.",), True)
            window.typed = Typed(CODE)
            real, tried = win32gui.PumpWaitingMessages, []

            def pump():
                if not tried and time.monotonic() - window.start > approve.SETTLE + 0.1:
                    tried.append(1)
                    with mock.patch.object(approve, "keyboards", lambda: {KEYBOARD}), \
                         mock.patch.object(approve, "_queued", lambda: 0.0), \
                         mock.patch.object(win32gui, "GetForegroundWindow", lambda: window.hwnd), \
                         mock.patch.object(window, "in_full_view", lambda: True):
                        window.front_since = window.start  # whatever you clicked meanwhile
                        with prepare(window):
                            press(window, *keys)
                return real()
            with mock.patch.object(win32gui, "PumpWaitingMessages", pump), \
                 mock.patch.object(approve, "keyboards", set), \
                 mock.patch.object(approve, "SECONDS", 2):  # set: your own keys don't count
                return window.run()

        def front_again(window):
            window.message(window.hwnd, win32con.WM_ACTIVATE, 1, 0)
            return contextlib.nullcontext()
        self.assertTrue(answer(lambda w: contextlib.nullcontext()))  # nothing wrong: a yes
        self.assertFalse(answer(lambda w: contextlib.nullcontext(), (Y, E, S, ENTER)))
        self.assertFalse(answer(front_again))
        self.assertFalse(answer(lambda w: mock.patch.object(approve, "SECONDS", 0)))
        self.assertFalse(answer(lambda w: mock.patch.object(w, "in_full_view", lambda: False)))

    def test_a_window_that_lets_clicks_through_counts_as_cover(self):
        window = approve._Window(("This is only a test of REX. Please don't type.",), True)
        window.typed = NoKeyCounts(CODE)
        real, seen, cover = win32gui.PumpWaitingMessages, [], []

        def pump():
            if not cover and time.monotonic() - window.start > 0.3:
                left, top, _, _ = window.place
                style = (win32con.WS_EX_TOPMOST | win32con.WS_EX_LAYERED
                         | win32con.WS_EX_TRANSPARENT | win32con.WS_EX_NOACTIVATE)
                cover.append(win32gui.CreateWindowEx(style, "Static", "", win32con.WS_POPUP,
                                                     left + 5, top + 5, 9, 9, 0, 0, 0, None))
                win32gui.SetLayeredWindowAttributes(cover[0], 0, 200, win32con.LWA_ALPHA)
                win32gui.ShowWindow(cover[0], win32con.SW_SHOWNOACTIVATE)
                win32gui.SetWindowPos(cover[0], win32con.HWND_TOPMOST, 0, 0, 0, 0, 0x13)
                window.typed.text = "K"
                window.raised = time.monotonic()    # so it does not come back on top at once
                window._watch_for_cover()
                seen.append((window.in_full_view(), window.covered, window.typed.text,
                             time.monotonic() - window.front_since < 0.2))
            return real()
        with mock.patch.object(win32gui, "PumpWaitingMessages", pump), \
             mock.patch.object(approve, "SECONDS", 1.5):
            self.assertFalse(window.run())
        win32gui.DestroyWindow(cover[0])
        self.assertEqual(seen, [(False, True, "", True)])
        self.assertFalse(window.covered)            # it came back on top by itself

    def test_a_covered_or_moved_window_is_not_in_full_view(self):
        window = approve._Window(("x",), True)
        window.hwnd, window.place = 5, (0, 0, 100, 100)

        def check(rect=(0, 0, 100, 100), on_top=lambda spot: 5):
            with mock.patch.object(window, "window_above", lambda: False), \
                 mock.patch.multiple(win32gui, IsWindowVisible=lambda h: True,
                                     IsIconic=lambda h: False, GetWindowRect=lambda h: rect,
                                     WindowFromPoint=on_top):
                return window.in_full_view()
        self.assertTrue(check())
        self.assertFalse(check(rect=(1, 0, 101, 100)))
        self.assertFalse(check(on_top=lambda spot: 9 if spot == (50, 50) else 5))

    def windows_inside(self, hwnd):
        inside = []
        try:
            win32gui.EnumChildWindows(hwnd, lambda h, _: inside.append(h), None)
        except win32gui.error:
            pass
        return inside

    def test_keys_sent_by_a_program_are_refused(self):
        end = time.monotonic() + 20
        while look.idle_seconds() < 5 and time.monotonic() < end:
            time.sleep(0.5)
        if look.idle_seconds() < 5:
            self.skipTest("someone is typing or moving the mouse")
        hwnd = self.open()
        sent = 0
        for keys in [*((key,) for key in RIGHT), (ENTER,), (win32con.VK_CONTROL, 0x56)]:
            for flags in (0, win32con.KEYEVENTF_KEYUP):
                for key in keys if not flags else reversed(keys):
                    if not flags and win32gui.GetForegroundWindow() != hwnd:
                        break  # never type into somebody else's window
                    win32api.keybd_event(key, 0, flags, 0)
                    sent += not flags
        if sent == 7:
            self.still_waiting(hwnd, "keys sent by a program: the right code, Enter, and Ctrl+V")
        win32gui.PostMessage(hwnd, win32con.WM_CLOSE, 0, 0)
        text = self.finish()
        if sent != 7:
            self.skipTest("the window was not in front")
        self.assertIn("keys from a program: 7,", text)  # they did arrive, and were refused

    def test_no_answer_means_no(self):
        start = time.monotonic()
        self.open("3")
        self.finish("Time ran out")
        self.assertLess(time.monotonic() - start, 8)

    def test_a_change_too_long_to_show_is_refused(self):
        with self.assertRaises(ValueError):
            approve.ask(["x " * 20000], True)


if __name__ == "__main__":
    unittest.main()
