"""Run:  python -m unittest discover tests

The box is made, but never shown. No test reads your real foreground window, your Explorer
selection or your keys, and none uses the real shortcut. The worker is a stand-in, except in
the "nothing saved" test, where a real worker looks for a file that does not exist.
"""
import _winapi
import ast
import ctypes
import gc
import os
import secrets
import sqlite3
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

import win32con
import win32gui

from rex import approve, files, front, passed, refer, router, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
from test_router import Look  # noqa: E402
from typed_requests import CLEAR, NO_JOB, UNSURE  # noqa: E402
import desktop  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEST_SHORTCUT = ("Ctrl+Alt+Shift+F23",
                 win32con.MOD_CONTROL | win32con.MOD_ALT | win32con.MOD_SHIFT, win32con.VK_F23)


class Process:
    """A stand-in worker. The test decides what it says and when."""
    pid = 0

    def __init__(self):
        self.killed, self.says, self.go = False, [], threading.Event()

    def poll(self):
        return 1 if self.killed else None

    def kill(self):
        self.killed = True
        self.go.set()


def statuses(process):
    process.go.wait(10)
    yield from process.says


def join_readers(seconds=10):
    """Wait for the box's reader threads to end. One that doesn't is a failure, not a wait that
    every later test would make again."""
    for thread in threading.enumerate():
        if thread.name.endswith("(_read)"):
            thread.join(seconds)
            if thread.is_alive():
                raise AssertionError(f"{thread.name} did not end")


class Boxed(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = tk.Tk()
        self.addCleanup(self.end)
        self.root.withdraw()
        self.shown = False
        self.started = []

        def show():
            self.shown = True
        self.database, self.databases = Path(temp.name) / "rex.db", []
        for patch in (mock.patch.object(passed, "DATABASE", self.database),
                      mock.patch.object(self.root, "deiconify", show),
                      mock.patch.object(self.root, "lift", lambda: None),
                      mock.patch.object(self.root, "focus_force", lambda: None),
                      mock.patch.object(self.root, "winfo_viewable", lambda: self.shown),
                      mock.patch.object(win32gui, "GetForegroundWindow", lambda: self.in_front),
                      mock.patch.object(win32gui, "GetClassName", lambda hwnd: "x"),
                      mock.patch.object(front.look, "window",
                                        side_effect=AssertionError("read a real window")),
                      mock.patch.object(front.look, "explorer_tabs",
                                        side_effect=AssertionError("read Explorer")),
                      mock.patch.object(front._user32, "AllowSetForegroundWindow", create=True),
                      mock.patch.object(front.rawinput, "listen", self.listen)):
            patch.start()
            self.addCleanup(patch.stop)
        self.in_front, self.looks, self.listening, self.flags = 5, [], [], []

        def make_look(hwnd):
            self.looks.append(hwnd)
            return Look()
        self.box = front.Box(self.root, self.start, make_look)
        self.box.open(5)
        self.box.focus_in()     # what Tk does when the box has the keyboard. Not here: hidden
        self.processes = []
        self.addCleanup(self.finish)    # before Tk goes, so after self.end in this list

    def end(self):
        if self.alive():
            self.root.update_idletasks()
            if self.box.timer:
                self.root.after_cancel(self.box.timer)
            self.root.destroy()
        # Tk must be freed in this thread. If a garbage collection in another one, such as a
        # later test's reader, frees it, Tcl stops the whole run.
        self.box = self.root = None
        gc.collect()

    def alive(self):
        try:
            return self.root.winfo_exists()
        except tk.TclError:
            return False

    def listen(self, hwnd, kinds, on):
        """No test asks Windows for Raw Input: it is only noted."""
        self.listening.append((hwnd, kinds, on))
        return True

    def start(self, name, job_input, database, typed=False):
        self.started.append((name, job_input))
        self.flags.append(typed)
        self.databases.append(database)
        self.process = Process()
        self.processes.append(self.process)
        return self.process

    def finish(self):
        """Every reader ends with the test, before Tk goes, so no garbage collection in its
        thread frees Tk. All are told to end first, so no join waits for one not told yet. A
        real worker that a test started itself ends by itself, and its reader with it."""
        for process in self.processes:
            process.go.set()
        join_readers()

    def type(self, text):
        self.box.entry.insert("1.0", text)

    def send(self, text):
        self.box.entry.delete("1.0", "end")
        self.type(text)
        self.box.submit()

    def ended(self, *says):
        """The stand-in worker says this and ends."""
        with mock.patch.object(worker, "statuses", statuses):
            self.process.says = says
            self.process.go.set()
            join_readers()

    def answer(self, *says):
        self.ended(*says)
        while not self.box.events.empty():
            number, status = self.box.events.get()
            if number == self.box.number:
                self.box.status(status)

    def through_tk(self, *says):
        """The same, but the box hears it in poll, called by Tk as in the real box. So an error
        there goes to Tk's own handler."""
        self.ended(*says)
        before = self.box.timer
        self.root.after(0, self.box.poll)
        end = time.monotonic() + 5
        while self.box.timer == before and time.monotonic() < end:
            self.root.update()
        self.assertNotEqual(self.box.timer, before, "poll did not run")
        self.root.after_cancel(self.box.timer)

    def output(self):
        return self.box.output.get("1.0", "end-1c")

    def words(self):
        return self.box.entry.get("1.0", "end-1c")


class InTheBox(Boxed):
    def setUp(self):
        patch = mock.patch.object(worker, "statuses", statuses)
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()

    def test_a_clear_request_starts_one_job(self):
        self.send("is bluetooth on")
        self.assertEqual(self.started, [("bluetooth_state", {})])
        self.assertIn("I understood: Say whether Bluetooth is on", self.output())
        self.answer({"status": "started"}, {"status": "done", "result": {"state": "Off"}})
        self.assertIn("Bluetooth: Off", self.output())
        self.send("is dark mode on")            # the box is free again
        self.assertEqual(len(self.started), 2)

    def test_a_reader_holds_no_box(self):
        """If a reader held the box's last use, Tk would be freed in the reader's thread. Tcl
        stops the whole program when Tk is freed outside the thread that made it."""
        self.send("is bluetooth on")
        thread, = (t for t in threading.enumerate()
                   if t.name.endswith("(_read)") and self.box.process in t._args)
        held = [getattr(thing, "__self__", thing) for thing in (thread._target, *thread._args)]
        self.assertFalse([thing for thing in held if thing is self.box])

    def test_what_starts_nothing(self):
        for text in (*UNSURE, *NO_JOB, *(f"dont {text}" for text in CLEAR)):
            self.send(text)
            self.assertTrue(self.output(), text)
        self.assertEqual(self.started, [])

    def test_a_request_about_a_password_is_taken_off_the_screen(self):
        self.send("my wifi password is hunter2")
        self.assertEqual(self.output(), router.PASSWORD)
        self.assertEqual(self.words(), "")
        self.assertEqual(self.started, [])
        self.send("how big is steam yaar")      # any other words stay, so you can change them
        self.assertEqual(self.words(), "how big is steam yaar")

    def test_a_request_to_sign_in_is_taken_off_the_screen_too(self):
        self.send("log in to steam as DEMO_ACCOUNT")
        self.assertEqual(self.output(), router.SIGN_IN)
        self.assertEqual(self.words(), "")
        self.assertEqual(self.started, [])

    def test_the_words_of_a_password_are_gone_before_any_answer_shows(self):
        seen, say, offer = [], self.box.say, self.box.offer
        with mock.patch.object(self.box, "say", lambda text: (seen.append(self.words()),
                                                              say(text))), \
                mock.patch.object(self.box, "offer", lambda jobs: (seen.append(self.words()),
                                                                   offer(jobs))):
            self.send("my wifi password is hunter2")
            self.assertEqual(seen[1:], [""])       # offer(()) clears the buttons first
            seen.clear()
            self.send("dont turn on bluetooth")     # any other refusal keeps the words
        self.assertEqual(seen[1:], ["dont turn on bluetooth"])
        self.assertEqual(self.words(), "dont turn on bluetooth")

    def test_a_guess_starts_only_when_you_press_it(self):
        self.send("turn on bluetooth tomorrow")
        self.box.submit()                       # Enter again is not an answer
        self.assertEqual(self.started, [])
        button, = self.box.buttons.winfo_children()
        self.assertEqual(button["text"], "Turn Bluetooth on")
        button.invoke()
        self.assertEqual(self.started, [("bluetooth_set", {"state": "on"})])
        self.assertEqual(self.box.buttons.winfo_children(), [])

    def test_many_choices_fit_on_the_screen(self):
        jobs = tuple(router.Job("path_size", {"path": str(i)}, str(i)) for i in range(300))
        with mock.patch.object(router, "route", return_value=router.Guess("Which one?", jobs)):
            self.send("how big is this file")
        self.assertEqual(len(self.box.buttons.winfo_children()), 8)
        self.assertIn("292 more", self.output())

    def test_words_typed_during_a_change_are_never_a_yes(self):
        self.send("turn on bluetooth")
        self.box.status({"status": "waiting", "lines": ["x"]})
        self.assertIn("Only the code that you type there is a yes", self.output())
        self.type("KXQM\n")                     # the box takes no keys now
        self.box.submit()
        self.assertEqual(self.words(), "turn on bluetooth")
        self.assertEqual(len(self.started), 1)

    def test_the_box_says_how_the_window_asks(self):
        self.send("update epic")
        self.box.status({"status": "waiting", "lines": ["x"], "level": 2})
        self.assertIn("Only Y pressed there, or a click on its Yes, is a yes", self.output())
        self.box.status({"status": "waiting", "lines": ["x"], "level": 3})
        self.assertIn("Only the code that you type there is a yes", self.output())

    def test_the_box_stays_open_until_a_change_has_ended(self):
        self.send("update epic")
        self.box.stop()
        self.assertTrue(self.alive())
        self.assertFalse(self.process.killed)
        self.assertIn("still waiting or running", self.output())
        self.answer({"status": "no_answer", "reason": "You pressed Esc, so I changed nothing"})
        self.assertIn("You pressed Esc", self.output())
        stopped = []
        self.box.on_stop = lambda: stopped.append(1)
        self.box.stop()
        self.assertEqual((stopped, self.alive()), ([1], False))

    def test_closing_drops_the_words_and_stops_a_reading_job(self):
        self.send("what takes the most space on D:")
        self.box.close()
        self.assertTrue(self.process.killed)
        self.assertEqual((self.words(), self.output(), self.box.last_window, self.box.job),
                         ("", "", 0, None))
        self.answer({"status": "done", "result": {}})   # too late, so it is not shown
        self.assertEqual(self.output(), "")
        self.box.open(5)
        self.send("is bluetooth on")
        self.assertEqual(len(self.started), 2)

    def test_the_last_window_you_were_in_counts(self):
        self.send("yes")
        # You click a window, then the taskbar, then the box.
        with mock.patch.object(win32gui, "GetClassName",
                               lambda hwnd: "Shell_TrayWnd" if hwnd == 7 else "x"):
            for self.in_front in (6, 7, self.box._own_window()):
                self.box.poll()
                self.root.after_cancel(self.box.timer)
        self.send("yes")
        self.assertEqual(self.looks, [5, 6])

    def test_the_box_says_if_a_folder_holds_other_programs(self):
        text = front.result_text("program_size", {
            "name": "A", "folder": "C:\\x", "bytes": 1, "files": 1, "unreadable": 0,
            "shared_with": ["B"]})
        self.assertIn("also holds B", text)

    def test_an_error_does_not_show_your_words_or_lock_the_box(self):
        self.send("is bluetooth on")
        self.process.says = [{"status": "progress", "files": "many"}]   # not a number
        self.process.go.set()
        self.root.after(1, self.box.poll)
        end = time.monotonic() + 5
        while "went wrong" not in self.output() and time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.assertIn("Something went wrong inside REX: ValueError", self.output())
        self.assertEqual(self.box.entry["state"], "normal")
        self.assertIsNone(self.box.job)

    def test_after_an_error_a_reading_job_is_stopped_and_not_heard_again(self):
        self.send("is bluetooth on")
        process, number = self.process, self.box.number
        self.box.error(ValueError, ValueError(), None)
        self.assertTrue(process.killed)
        self.assertNotEqual(self.box.number, number)    # its last words are not shown
        self.assertIsNone(self.box.job)
        self.assertIn("Something went wrong inside REX: ValueError", self.output())

    def test_every_job_has_a_text_for_its_answer(self):
        self.assertEqual(set(front.SHOW), set(CAPABILITIES))
        text = front.result_text("theme_set", {"old": {"apps": "dark", "windows": "dark"},
                                               "new": {"apps": "light", "windows": "light"}})
        back = text.splitlines()[-1].strip()
        self.assertEqual(router.route(back, Look()).input, {"apps": "dark", "windows": "dark"})
        text = front.result_text("bluetooth_set", {"old": "Off", "new": "On"})
        back = text.splitlines()[-1].strip()
        self.assertEqual(router.route(back, Look()).input, {"state": "off"})
        self.assertNotIn("code", text)  # putting it back asks at its own level
        self.assertIn("press Undo above, or type:", text)
        text = front.result_text("theme_set", {"old": {"apps": "dark", "windows": "light"},
                                               "new": {"apps": "dark", "windows": "dark"}})
        self.assertIn("press Undo above, or use the terminal:", text)
        self.assertIn("python -m rex.theme dark light", text)
        text = front.result_text("theme_set", {"old": {"apps": "dark", "windows": "light"},
                                               "new": {"apps": "dark", "windows": "dark"}},
                                 undo=False)            # when Undo can't be offered
        self.assertIn("to put it back, use the terminal:", text)
        self.assertNotIn("Undo", text)


KEYBOARD, ENTER, TAB, INSERT = 7, 0x0D, 0x09, 0x2D   # a keyboard that Windows names, here
MOUSE = 8                                           # and a mouse


class RealKeys(Boxed):
    """A request counts as typed only if every key of it, and the Enter that sent it, came from
    a keyboard that Windows names, and nothing was pasted or put in another way."""

    def setUp(self):
        patch = mock.patch.object(worker, "statuses", statuses)     # answer() says them
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()
        for patch in (mock.patch.object(front.rawinput, "keyboards", lambda: {KEYBOARD}),
                      mock.patch.object(front.rawinput, "mice", lambda: {MOUSE})):
            patch.start()
            self.addCleanup(patch.stop)

    def click(self, button, real=True, mouse=MOUSE, at=None, up_at=None, then=True):
        """A click on a button: Raw Input's records if it is real, where the pointer was (by
        default inside the button), then Tk's press, release and the button's own command."""
        left, top, *_ = front.screen_box(button)
        at = at or (left, top)
        if real:
            self.mouse(True, at, mouse)
            self.mouse(False, up_at or at, mouse)
        event = mock.Mock(widget=button)
        self.box.click_down(event)
        self.box.click_up(event)
        if then:
            button.invoke()

    def mouse(self, down, at, mouse=MOUSE, button=front.rawinput.LEFT):
        """Raw Input's record of the main button, and where the pointer was. Made after the
        buttons were there, as a person's click is: here it can be the same tick of the clock."""
        made = max(time.monotonic(), self.box.keys.since + 0.001)
        self.box.keys.clicks.append((made, mouse, down, not down, button, *at))

    def test_a_real_click_is_one_button_going_down_and_up(self):
        self.write("turn on bluetooth tomorrow")
        self.enter()
        button, = self.box.buttons.winfo_children()
        at = front.screen_box(button)[:2]
        self.mouse(True, at)
        self.mouse(False, at, button=front.rawinput.RIGHT)  # the buttons were swapped between
        self.click(button, real=False)
        self.assertIs(self.flags[-1], False)
        self.answer({"status": "no_answer", "reason": "x"})
        self.write("turn on bluetooth tomorrow")
        self.enter()
        button, = self.box.buttons.winfo_children()
        self.click(button)
        self.assertIs(self.flags[-1], True)

    def test_a_click_counts_only_where_the_pointer_was_on_the_button(self):
        self.write("turn on bluetooth tomorrow")
        self.enter()
        button, = self.box.buttons.winfo_children()
        left, top, right, bottom = front.screen_box(button)
        outside = (right + 50, bottom + 50)
        # A real click somewhere else in the box, then a program's click on the button.
        self.mouse(True, outside)
        self.mouse(False, outside)
        self.click(button, real=False)
        self.assertIs(self.flags[-1], False)
        self.answer({"status": "no_answer", "reason": "x"})
        # Pressed on the button and let go outside it: the command does not run. Then the
        # button pressed with a key, or by a program.
        self.write("turn on bluetooth tomorrow")
        self.enter()
        button, = self.box.buttons.winfo_children()
        self.click(button, up_at=outside, then=False)
        button.invoke()
        self.assertIs(self.flags[-1], False)
        self.answer({"status": "no_answer", "reason": "x"})
        # A real click that Tk has finished with is not kept for a later key.
        self.write("turn on bluetooth tomorrow")
        self.enter()
        button, = self.box.buttons.winfo_children()
        self.click(button, then=False)
        self.root.update_idletasks()
        button.invoke()
        self.assertIs(self.flags[-1], False)

    def test_a_key_check_that_breaks_counts_as_not_typed(self):
        """If the check of a key raises, Tk reports it and still runs the key's other
        bindings: the key goes into the box, and an Enter is still sent."""
        def breaks():
            return mock.patch.object(self.box.keys, "real", side_effect=OSError("no list"))
        self.write("turn bluetooth o")
        self.heard(ord("N"))
        event = mock.Mock(keycode=ord("N"), char="n")
        with breaks(), self.assertRaises(OSError):
            self.box.key_first(event)
        self.box.entry.insert("insert", "n")        # Tk goes on with the key all the same
        self.box.key_last(event)
        self.assertIs(self.enter(), False)
        self.answer({"status": "no_answer", "reason": "x"})
        self.box.clear()
        self.write("turn bluetooth on")             # now the Enter's own check breaks
        self.heard(ENTER)
        event = mock.Mock(keycode=ENTER, char="\r")
        with breaks(), self.assertRaises(OSError):
            self.box.key_first(event)
        self.box.submit(event)
        self.assertIs(self.box.typed, False)
        self.answer({"status": "no_answer", "reason": "x"})
        self.box.clear()
        self.write("turn bluetooth on")             # an Enter's check counts once
        self.assertIs(self.enter(), True)
        self.answer({"status": "no_answer", "reason": "x"})
        self.box.submit(mock.Mock(keycode=ENTER, char="\r"))
        self.assertIs(self.box.typed, False)

    def test_a_key_counts_as_not_typed_if_the_words_can_not_be_read(self):
        self.write("turn bluetooth on")
        self.assertIs(self.box.untyped, False)
        with mock.patch.object(self.box.entry, "get", side_effect=tk.TclError("x")), \
                self.assertRaises(tk.TclError):
            self.box.key_first(mock.Mock(keycode=ENTER, char="\r"))
        self.assertIs(self.box.untyped, True)

    def test_an_error_forgets_the_checks_at_hand(self):
        self.box.pressed, self.box.clicked, self.box.key_real = (1, 2), (1, 2), True
        self.box.error(ValueError, ValueError("x"), None)
        self.assertEqual((self.box.pressed, self.box.clicked, self.box.key_real,
                          self.box.untyped), (None, None, False, True))

    def test_keys_count_only_while_the_words_have_the_keyboard(self):
        keys, hwnd = self.box.keys, self.box.keys.hwnd
        self.assertIn("focus_in", self.box.entry.bind("<FocusIn>"))
        self.assertIn("focus_out", self.box.entry.bind("<FocusOut>"))
        with mock.patch.object(front.rawinput, "read_key", lambda _: (KEYBOARD, 0x41, True)):
            self.box.focus_out()                    # a button in the box has the keyboard
            win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
            self.root.update()
            self.assertEqual(len(keys.records), 0)
            self.box.focus_in()
            win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
            self.root.update()
            self.assertEqual(len(keys.records), 1)
        self.mouse(True, (0, 0))
        self.box.focus_out()                        # key records go, clicks stay
        self.assertEqual((len(keys.records), len(keys.clicks)), (0, 1))
        self.box.focus_in()
        self.heard(0x41)
        with mock.patch.object(front._user32, "CallWindowProcW", lambda *a: 0):
            # Another window is active now. Tk does not hear it here, or its own FocusOut
            # could do what the box's code must do.
            keys._message(hwnd, win32con.WM_ACTIVATE, win32con.WA_INACTIVE, 0)
        self.assertEqual((len(keys.records), len(keys.clicks), keys.focused), (0, 0, False))
        self.box.focus_in()
        self.box.entry.config(state="disabled")     # while a job runs, no key matches
        self.box.key_real = True                    # nor counts a check from before
        self.heard(ENTER)
        self.box.key_first(mock.Mock(keycode=ENTER, char="\r"))
        self.assertIs(self.box.key_real, False)
        self.box.unlock()       # the real Enter's record went with it: no other key gets it
        self.box.key_first(mock.Mock(keycode=ENTER, char="\r"))
        self.assertIs(self.box.key_real, False)

    def test_a_click_made_before_the_buttons_were_there_does_not_count(self):
        made = time.monotonic()         # a click made before these buttons were there,
        for before in (True, False):    # or in the same tick of the clock as them
            self.write("turn on bluetooth tomorrow")
            self.enter()
            button, = self.box.buttons.winfo_children()
            at = front.screen_box(button)[:2]
            when = made if before else self.box.keys.since
            for down in (True, False):  # and handled after them: young, but not counted
                self.box.keys.clicks.append((when, MOUSE, down, not down,
                                             front.rawinput.LEFT, *at))
            self.click(button, real=False)
            self.assertIs(self.flags[-1], False)
            self.answer({"status": "no_answer", "reason": "x"})
        ticks, built = iter(range(1000, 2000)), []      # while the buttons are being made
        pack, drawn = tk.Button.pack, self.box.buttons.update_idletasks
        with mock.patch.object(front.time, "monotonic", lambda: next(ticks)), \
                mock.patch.object(tk.Button, "pack",
                                  lambda *a, **k: (built.append(time.monotonic()), pack(*a, **k))), \
                mock.patch.object(self.box.buttons, "update_idletasks",
                                  lambda: (drawn(), built.append(time.monotonic()))):
            self.box.offer((router.Job("bluetooth_set", {"state": "on"}, "Turn Bluetooth on"),))
        self.assertEqual(len(built), 2)                 # one button, then drawn
        self.assertGreater(self.box.keys.since, max(built))
        self.box.pressed, self.box.clicked = (button, (MOUSE, 1)), (button, time.monotonic())
        self.mouse(True, at)
        self.box.offer(())                          # new buttons: what was at hand goes
        self.assertEqual((self.box.pressed, self.box.clicked, len(self.box.keys.clicks)),
                         (None, None, 0))
        hwnd = self.box.keys.hwnd                   # a record keeps when it was made
        with mock.patch.object(front.rawinput, "read_key", lambda _: None), \
                mock.patch.object(front.rawinput, "read_mouse",
                                  lambda _: (MOUSE, True, False, front.rawinput.LEFT)), \
                mock.patch.object(front.rawinput, "waited", lambda: 0.3), \
                mock.patch.object(front, "_window_at", lambda point: hwnd):
            now = time.monotonic()
            win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
            self.root.update()
        self.assertLess(self.box.keys.clicks[-1][0], now - 0.25)

    def test_the_result_shows_even_if_undo_can_not_be_offered(self):
        """The change is made: you must hear of it, whatever goes wrong with its Undo. Tk's own
        handler would put "Something went wrong" in the result's place."""
        offered = []
        broken = replace(CAPABILITIES["bluetooth_set"], undo=lambda result: 1 / 0)
        for part, failing in (
                ("what it puts back", mock.patch.dict(front.CAPABILITIES, bluetooth_set=broken)),
                ("its button", mock.patch.object(self.box, "offer",
                                                 lambda jobs: offered.append(jobs) or 1 / 0)),
                ("its words", mock.patch.dict(front.UNDO_SAYS,
                                              bluetooth_set=lambda task: 1 / 0))):
            with self.subTest(part):
                self.box.entry.delete("1.0", "end")         # the words stay after a job
                self.write("turn bluetooth on")
                self.enter()
                with failing:
                    self.through_tk({"status": "done", "result": {"old": "Off", "new": "On"}})
                self.assertIn("Read back: it is On now", self.output())
                self.assertTrue(self.output().endswith(
                    "\nUndo can't be offered (ZeroDivisionError)"), self.output())
                self.assertNotIn("Undo above", self.output())   # it isn't there
                self.assertIn("To put it back, type:\n  turn bluetooth off", self.output())
                self.assertIsNone(self.box.job)                 # the box is free again
                self.assertEqual(self.box.buttons.winfo_children(), [])
        self.assertEqual(len(offered), 1)                       # it tried

    def test_a_done_change_says_so_even_if_its_result_can_not_be_shown(self):
        self.write("turn bluetooth on")
        self.enter()
        with mock.patch.dict(front.SHOW, bluetooth_set=lambda result: 1 / 0):
            self.through_tk({"status": "done", "result": {"old": "Off", "new": "On"}})
        self.assertEqual(self.output(), "I understood: Turn Bluetooth on\n\n"
                         "It is done, but I can't show its result (ZeroDivisionError).")
        button, = self.box.buttons.winfo_children()
        self.assertEqual(button["text"], "Undo: turn Bluetooth off")

    def test_ctrl_c_still_stops_rex_while_a_result_is_shown(self):
        """Only a failure is caught there, while the result or Undo is made. Ctrl+C in the
        terminal still stops REX."""
        stopped = []
        for part, interrupted in (
                ("the result", mock.patch.dict(front.SHOW, bluetooth_set=mock.Mock(
                    side_effect=KeyboardInterrupt))),
                ("Undo", mock.patch.object(self.box, "offer", side_effect=KeyboardInterrupt))):
            with self.subTest(part):
                self.box.entry.delete("1.0", "end")
                self.write("turn bluetooth on")
                self.enter()
                stop = mock.patch.object(self.box, "stop", lambda: stopped.append(part))
                with interrupted, stop:
                    self.through_tk({"status": "done", "result": {"old": "Off", "new": "On"}})
        self.assertEqual(stopped, ["the result", "Undo"])

    def test_old_records_go_even_when_no_key_or_click_comes(self):
        keys, old = self.box.keys, time.monotonic() - 1
        keys.records.append((old, KEYBOARD, 0x41))
        self.heard(0x42)
        keys.clicks.append((old, MOUSE, True, False, front.rawinput.LEFT, 0, 0))
        self.mouse(True, (0, 0))
        self.box.poll()
        self.root.after_cancel(self.box.timer)
        self.assertEqual([record[2] for record in keys.records], [0x42])
        self.assertEqual(len(keys.clicks), 1)

    def test_a_click_counts_only_inside_the_button(self):
        """Each edge, for the press and the release apart. Right and bottom are outside."""
        self.write("turn on bluetooth tomorrow")
        self.enter()
        button, = self.box.buttons.winfo_children()
        left, top, right, bottom = front.screen_box(button)
        inside = (right - 1, bottom - 1)
        for outside in ((left - 1, top), (right, top), (left, top - 1), (left, bottom)):
            for at, up_at in ((outside, inside), (inside, outside)):
                self.box.keys.clicks.clear()
                self.click(button, at=at, up_at=up_at, then=False)
                self.assertIsNone(self.box.clicked, (at, up_at))
        self.click(button, at=(left, top), up_at=inside, then=False)
        self.assertIsNotNone(self.box.clicked)

    def test_the_enter_checks_the_words_again(self):
        """A second guard behind the key checks: words changed since the last key."""
        self.write("turn bluetooth on")
        self.box.key_real, self.box.untyped = True, False
        self.box.entry.edit_modified(True)
        self.box.submit(mock.Mock(keycode=ENTER, char="\r"))
        self.assertIs(self.box.typed, False)

    def test_new_buttons_forget_the_clicks_before_them_even_if_making_them_fails(self):
        self.mouse(True, (0, 0))
        self.box.pressed = self.box.clicked = (1, 2)
        later = self.box.keys.since + 1
        with mock.patch.object(front.time, "monotonic", lambda: later), \
                mock.patch.object(front.tk, "Button", side_effect=tk.TclError("x")), \
                self.assertRaises(tk.TclError):
            self.box.offer((router.Job("bluetooth_set", {"state": "on"}, "Turn Bluetooth on"),))
        self.assertEqual((self.box.keys.since, len(self.box.keys.clicks), self.box.pressed,
                          self.box.clicked), (later, 0, None, None))
        made, button = [], tk.Button

        def second_fails(*args, **options):
            if made:
                raise tk.TclError("x")
            made.append(button(*args, **options))
            return made[-1]
        jobs = [router.Job("bluetooth_set", {"state": state}, f"Turn Bluetooth {state}")
                for state in ("on", "off")]
        with mock.patch.object(front.tk, "Button", second_fails), self.assertRaises(tk.TclError):
            self.box.offer(jobs)
        self.assertEqual(self.box.buttons.winfo_children(), [])    # no half-made row

    def test_if_tk_can_not_get_its_window_back_nothing_is_hooked_again(self):
        keys, hwnd = self.box.keys, self.box.keys.hwnd
        tk_procedure, calls = keys.tk_procedure, []
        self.addCleanup(keys.end)       # the real one, so Tk gets its window back
        self.mouse(True, (0, 0))

        def refused(window, index, procedure):
            calls.append(procedure)
            return 0
        self.heard(0x41)
        with mock.patch.object(front._user32, "SetWindowLongPtrW", refused):
            keys.end()
            self.assertEqual((keys.hwnd, keys.tk_procedure, len(keys.records),
                              len(keys.clicks), keys.focused), (hwnd, tk_procedure, 0, 0, False))
            keys.begin(hwnd + 1)        # another window, or the same one again
            keys.begin(hwnd)
        self.assertNotIn(keys.hook, calls)
        keys.end()
        self.assertEqual((keys.hwnd, keys.tk_procedure), (None, None))
        with mock.patch.object(front._user32, "SetWindowLongPtrW", lambda *a: keys.hook):
            keys.begin(hwnd)            # it says the window runs through this hook already
        self.assertEqual((keys.hwnd, keys.tk_procedure), (None, None))

    def test_the_worker_gets_the_database_that_the_test_named(self):
        self.write("turn bluetooth on")
        self.enter()
        self.assertEqual(self.databases, [self.database])   # a throwaway file, not REX's own

    def test_the_worker_hears_whether_the_request_was_typed(self):
        self.write("turn bluetooth on")
        self.enter()
        self.assertEqual(self.started, [("bluetooth_set", {"state": "on"})])
        self.answer({"status": "no_answer", "reason": "x"})
        self.send("turn bluetooth on")          # no key at all
        self.assertEqual(self.flags, [True, False])

    def test_a_button_counts_as_typed_only_with_a_real_click(self):
        for how, typed in (({}, True), ({"real": False}, False), ({"mouse": None}, False),
                           ({"mouse": 99}, False)):     # 99: a mouse Windows does not name
            self.box.clear()
            self.write("turn on bluetooth tomorrow")
            self.enter()
            button, = self.box.buttons.winfo_children()
            self.assertTrue(button.bind("<ButtonPress-1>") and button.bind("<ButtonRelease-1>"))
            self.click(button, **how)
            self.assertIs(self.flags[-1], typed, how)
            self.answer({"status": "no_answer", "reason": "x"})
        self.send("turn on bluetooth tomorrow")     # a real click, for words not typed
        button, = self.box.buttons.winfo_children()
        self.click(button)
        self.assertIs(self.flags[-1], False)

    def test_after_a_level_1_change_the_box_offers_undo(self):
        self.write("turn bluetooth on")
        self.enter()
        self.answer({"status": "done", "result": {"old": "Off", "new": "On"}})
        undo, = self.box.buttons.winfo_children()
        self.assertEqual(undo["text"], "Undo: turn Bluetooth off")
        self.click(undo)
        self.assertEqual(self.started[-1], ("bluetooth_set", {"state": "off", "if_still": "on"}))
        self.assertIs(self.flags[-1], True)     # Undo has the same checks
        self.answer({"status": "done", "result": {"old": "On", "new": "Off"}})
        undo, = self.box.buttons.winfo_children()
        self.assertEqual(undo["text"], "Undo: turn Bluetooth on")   # what it does, every time
        undo.invoke()                           # pressed with no real click
        self.assertIs(self.flags[-1], False)
        self.answer({"status": "done", "result": {"old": "Off", "new": "On"}})
        self.box.close()                        # Undo is kept in memory only, until then
        self.box.open(5)
        self.assertEqual(self.box.buttons.winfo_children(), [])
        self.write("switch to dark mode")
        self.enter()
        self.answer({"status": "done", "result": {"old": {"apps": "dark", "windows": "light"},
                                                  "new": {"apps": "dark", "windows": "dark"}}})
        undo, = self.box.buttons.winfo_children()
        self.assertEqual(undo["text"], "Undo: apps dark, Windows light")
        self.assertEqual(front.UNDO_SAYS["theme_set"]({"apps": "light", "windows": "light"}),
                         "Undo: switch to light mode")
        self.assertEqual(set(front.UNDO_SAYS),
                         {name for name, job in CAPABILITIES.items() if job.level == 1})
        self.click(undo)
        self.assertEqual(self.started[-1], ("theme_set", {
            "apps": "dark", "windows": "light", "if_still": {"apps": "dark", "windows": "dark"}}))

    def heard(self, code, keyboard=KEYBOARD, age=0.0):
        """Windows' Raw Input record for a key, as the box's window hears it."""
        self.box.keys.records.append((time.monotonic() - age, keyboard, code))

    def press(self, code, char="", real=True, raw=None, put_in=None, **record):
        """A key in the box: its record if it is real, then the box's checks around Tk's own
        handling of the key, as the box's bindings run them.

        raw: the key as Raw Input names it, if not as Tk does. put_in: what Tk's handling of
        the key put in the box, if not the key's own character."""
        if real:
            self.heard(code if raw is None else raw, **record)
        event = mock.Mock(keycode=code, char=char)
        self.box.key_first(event)
        self.box.entry.insert("insert", char if put_in is None else put_in)
        self.box.key_last(event)

    def write(self, text, **how):
        for char in text:
            self.press(ord(char.upper()), char, **how)

    def enter(self, real=True):
        if real:
            self.heard(ENTER)
        event = mock.Mock(keycode=ENTER, char="\r")
        self.box.key_first(event)
        self.box.submit(event)
        return self.box.typed

    def test_a_key_that_puts_in_more_than_itself_is_a_paste(self):
        self.write("hi ")
        self.press(INSERT, put_in="words selected in REX's answer")     # what Insert does
        self.assertIs(self.enter(), False)

    def test_a_real_tab_is_typed(self):
        self.write("a")
        self.heard(TAB)
        event = mock.Mock(keycode=TAB, char="\t", state=0)
        self.box.key_first(event)
        self.assertEqual(self.box.tab(event), "break")  # Tk's own Tab would end the checks
        self.write("b")
        self.assertEqual(self.words(), "a\tb")
        self.assertIs(self.enter(), True)
        # Shift+Tab, Ctrl+Tab, and Tab while a job runs, are left to Tk: no tab is put in,
        # and Ctrl+Tab, or Tab in a locked box, moves on to the next button.
        for state in (0x1, 0x4, 0x5):
            self.assertIsNone(self.box.tab(mock.Mock(keycode=TAB, char="\t", state=state)))
        self.box.entry.config(state="disabled")
        self.assertIsNone(self.box.tab(event))
        self.assertEqual(self.words(), "a\tb")

    def test_keypad_digits_match_with_numlock_or_without(self):
        self.write("show ")
        self.press(0x63, "3", raw=0x22)     # Raw Input may name keypad 3 as Page Down
        self.press(0x61, "1")               # or as itself
        self.assertIs(self.enter(), True)

    def test_keys_from_a_named_keyboard_make_a_typed_request(self):
        self.write("hi")
        self.assertIs(self.enter(), True)
        self.assertEqual(self.started, [])

    def test_one_key_that_is_not_real_is_enough(self):
        for how in ({"real": False}, {"keyboard": None}, {"keyboard": 99}, {"age": 1.0}):
            self.box.clear()
            self.write("h")
            self.write("i", **how)
            self.assertIs(self.enter(), False, how)

    def test_the_enter_that_sends_it_must_be_real(self):
        self.write("hi")
        self.assertIs(self.enter(real=False), False)
        self.assertIs(self.enter(), False)      # the words are the same, and stay not typed

    def test_pasted_words_are_not_typed_until_the_box_is_empty_again(self):
        self.write("hi")
        self.box.pasted()
        self.assertIs(self.enter(), False)
        self.box.entry.delete("1.0", "end")     # as Backspace would
        self.write("ok")
        self.assertIs(self.enter(), True)

    def test_words_put_in_without_a_key_are_not_typed(self):
        self.write("hi")
        self.box.entry.insert("end", "x")       # no key: a program, or anything else
        self.write("!")
        self.assertIs(self.enter(), False)
        self.send("is dark mode on")            # no key at all
        self.assertIs(self.box.typed, False)

    def test_each_record_counts_once_and_in_order(self):
        keys = front.RealKeys()
        with mock.patch.object(front.rawinput, "keyboards", lambda: {KEYBOARD}):
            now = time.monotonic()
            keys.records.extend([(now, KEYBOARD, 0x41), (now, KEYBOARD, 0x42)])
            self.assertIs(keys.real(0x42), True)    # the one before it went elsewhere
            self.assertIs(keys.real(0x41), False)
            self.assertIs(keys.real(0x42), False)
            keys.records.append((now, KEYBOARD, 0x43))
            self.assertIs(keys.real(0x44), False)   # a key with no record of its own
            self.assertIs(keys.real(0x43), True)    # does not take the next key's record

    def test_the_box_checks_every_key_before_and_after_tk(self):
        tags = self.box.entry.bindtags()
        self.assertEqual(tags[0], front.KEY_FIRST)
        self.assertEqual(tags[tags.index("Text") + 1], front.KEY_LAST)
        for tag in (front.KEY_FIRST, front.KEY_LAST):
            self.assertTrue(self.root.bind_class(tag, "<KeyPress>"), tag)
        for paste in ("<<Paste>>", "<<PasteSelection>>", "<Insert>", "<Tab>"):
            self.assertTrue(self.box.entry.bind(paste), paste)

    def test_the_box_hears_raw_input_on_its_own_window_only_while_open(self):
        hwnd = self.box.keys.hwnd
        self.assertEqual(hwnd, self.box._own_window())
        both = (front.rawinput.KEYBOARD, front.rawinput.MOUSE)
        self.assertEqual(self.listening, [(hwnd, both, True)])
        everywhere = (-10 ** 6, -10 ** 6, 10 ** 6, 10 ** 6)
        with mock.patch.object(front.rawinput, "read_key", lambda _: None), \
                mock.patch.object(front.rawinput, "read_mouse",
                                  lambda _: (MOUSE, True, False, front.rawinput.LEFT)):
            # A click on another program's window, even one over the box, is not kept.
            with mock.patch.object(front, "_window_at", lambda point: hwnd + 1):
                win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
                self.root.update()
            self.assertIsNone(self.box.keys.click(True, everywhere))
            with mock.patch.object(front, "_window_at", lambda point: hwnd):
                win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
                self.root.update()
            self.assertEqual(self.box.keys.click(True, everywhere),
                             (MOUSE, front.rawinput.LEFT))
        with mock.patch.object(front.rawinput, "read_key", lambda _: None), \
                mock.patch.object(front.rawinput, "read_mouse",
                                  lambda _: (MOUSE, False, False, front.rawinput.LEFT)), \
                mock.patch.object(front, "_window_at", lambda point: hwnd):
            win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)    # it only moved
            self.root.update()
            self.assertEqual(len(self.box.keys.clicks), 0)
        with mock.patch.object(front.rawinput, "read_key", lambda _: (KEYBOARD, 0x41, True)):
            win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
            self.root.update()
            self.assertIs(self.box.keys.real(0x41), True)
            hooked = self.box.keys.hook
            self.box.close()
            self.assertEqual(self.listening[-1], (hwnd, both, False))
            self.assertNotEqual(_procedure(hwnd), hooked)   # Tk's own again
            win32gui.PostMessage(hwnd, front.rawinput.WM_INPUT, 0, 0)
            self.root.update()
            self.assertEqual(len(self.box.keys.records), 0)
        self.box.open(5)
        self.assertEqual(_procedure(hwnd), self.box.keys.hook)

    def test_the_try_out_only_says_whether_it_was_typed(self):
        self.box.trying = True
        with mock.patch.object(router, "route", side_effect=AssertionError("routed")):
            self.write("turn bluetooth on")
            self.enter()
            self.assertIn(front.TYPED, self.output())
            self.assertEqual(self.box.entry.get("1.0", "end-1c"), "")  # ready for the next
            self.write("x", real=False)
            self.enter()
            self.assertIn(front.NOT_TYPED, self.output())
            self.assertEqual(self.box.entry.get("1.0", "end-1c"), "")
        self.assertEqual(self.started, [])
        self.assertEqual(self.box.tally(), "Requests sent: 2. Typed: 1. Not typed: 1.")


_GetWindowLongPtrW = ctypes.WinDLL("user32").GetWindowLongPtrW
_GetWindowLongPtrW.restype = ctypes.c_void_p
_GetWindowLongPtrW.argtypes = [ctypes.c_void_p, ctypes.c_int]


def _procedure(hwnd):
    return _GetWindowLongPtrW(hwnd, -4)


class ApprovalOpens(unittest.TestCase):
    def test_keys_meant_for_the_box_do_not_count_as_the_code(self):
        """The approval window's own code, with a made-up clock and keyboard. You are typing in
        the box, and the approval window comes to the front in the middle of that."""
        clock, keyboard, front_window, box, window = [100.0], 7, [1], 1, 5
        code = "KQZM"
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(approve, "keyboards", lambda: {keyboard}), \
                mock.patch.object(approve, "_queued", lambda: 0.0), \
                mock.patch.multiple(win32gui, GetForegroundWindow=lambda: front_window[0],
                                    InvalidateRect=lambda *a: None):
            asks = approve._Window(("x",), True)
            asks.hwnd, asks.typed, asks.in_full_view = window, approve.Typed(code), lambda: True

            def press(keys, wait, ways=(True, False)):
                for key in keys:
                    clock[0] += wait
                    for down in ways:
                        with mock.patch.object(approve, "read_key", lambda _: (keyboard, key, down)):
                            asks._input(window, 0)
            keys = [ord(letter) for letter in code]
            press([*keys, win32con.VK_RETURN], 0.2)     # while the box is in front
            self.assertEqual((asks.typed.text, asks.typed.answer), ("", None))
            press(keys[:1], 0.1, ways=(True,))          # held down while the window opens
            front_window[0] = window
            asks.message(window, win32con.WM_ACTIVATE, 1, 0)
            press(keys[:1], 0.1, ways=(True,) * 5 + (False,))
            press([*keys, win32con.VK_RETURN] * 3, 0.2)     # and the typing goes on
            self.assertEqual((asks.typed.text, asks.typed.answer), ("", None))
            self.assertEqual(asks.note, approve.TOO_SOON)
            press([*keys, win32con.VK_RETURN], 1.1)     # after a pause, the code counts
            self.assertIs(asks.typed.answer, True)


class NothingSaved(Boxed):
    def test_your_words_are_not_on_the_disk(self):
        begin = time.time() - 2
        word = "zq" + secrets.token_hex(8)              # new, so no older file can hold it
        real, processes = worker.start, []

        def stop(process):
            if process.poll() is None:
                process.kill()
            process.wait(10)

        def start(name, job_input, database, typed=False):
            self.assertEqual(name, "path_size")         # it only reads
            processes.append(real(name, job_input, database, typed))
            self.addCleanup(stop, processes[-1])        # also if the test fails before close()
            return processes[-1]
        self.box.start = start
        for text in (word, f"turn on bluetooth {word}", f"how big is {word}",
                     f"write {word} in a.txt", f"dont {word}", rf"how big is C:\{word}"):
            self.send(text)
        self.root.after(1, self.box.poll)
        end = time.monotonic() + 20
        while self.box.job and time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.assertIsNone(self.box.job, "the job did not end")     # so the search comes after it
        self.assertEqual(len(processes), 1)
        self.assertIn(f"C:\\{word}", self.output())

        folders = [ROOT, Path(files.known_folder("LocalAppData")) / "REX",
                   Path(tempfile.gettempdir())]
        self.assertEqual(self.search(folders, word, begin), [], "while the box is open")
        self.box.close()
        self.assertEqual(self.search(folders, word, begin), [], "after it closed")
        with tempfile.TemporaryDirectory() as made:     # and the search does find such a word
            for name, data in (("a.db", b"x" * 99 + word.encode()),
                               ("b.log", word.upper().encode("utf-16-le")), (word, b"")):
                Path(made, name).write_bytes(data)
            self.assertEqual(len(self.search(folders, word, begin)), 3)

    def search(self, folders, word, begin):
        """Every file name, and the contents of every file. In the temp folder, only of files
        changed since the test began."""
        found, looks = [], (word.encode(), word.encode("utf-16-le"))
        for folder in folders:
            for current, names, more in os.walk(folder):
                found += [os.path.join(current, n) for n in names if word in n.lower()]
                for name in more:
                    path = os.path.join(current, name)
                    try:
                        info = os.stat(path)
                        new = max(info.st_mtime, info.st_ctime) >= begin
                        data = (Path(path).read_bytes().lower()
                                if new or folder != folders[-1] else b"")
                    except OSError:     # gone already, or another program holds it
                        data = b""
                    if word in name.lower() or any(look in data for look in looks):
                        found.append(path)
        return found


class LookUps(unittest.TestCase):
    def test_program_names_only_reads_the_scan(self):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "test names.db"
            db = sqlite3.connect(path)
            with db:
                db.execute("CREATE TABLE program(id, name, is_component)")
                db.execute("INSERT INTO program VALUES (1, 'Steam', 0), (2, 'Steam helper', 1)")
            db.close()
            with mock.patch.object(passed, "DATABASE", path), \
                    mock.patch.object(sqlite3, "connect", wraps=sqlite3.connect) as connect:
                self.assertEqual(front.Look(None).program_names(), [(1, "Steam")])
                connect.assert_called_once_with(path.as_uri() + "?mode=ro", uri=True)

    def this(self, answer, folder, only_folders=False):
        look = front.Look(5)
        with mock.patch.object(front.look, "window", return_value="the window") as window, \
                mock.patch.object(front.look, "explorer_tabs", return_value=[]), \
                mock.patch.object(refer, "this_file", return_value=answer):
            try:
                result = look.this(folder, only_folders)
            except router.Unsure as unsure:
                result = unsure.question, unsure.options
            look.found or self.fail()
        window.assert_called_once_with(5)       # the window from before the box opened
        return result

    def test_this_file_and_this_folder(self):
        folder = refer.Ask(refer.FOLDER_SELECTED, (r"C:\a",))
        other = refer.Ask("The selection is in a minimised window. Do you mean this one?",
                          (r"C:\a",))
        file = refer.Answer(r"C:\a.txt", "x")
        self.assertEqual(self.this(file, False), r"C:\a.txt")
        self.assertEqual(self.this(folder, True), r"C:\a")
        self.assertEqual(self.this(folder, False), (folder.question, folder.options))
        # "this folder" with a file selected: "how big", "which language" and "the classes"
        # can read the file, so REX asks about it.
        self.assertEqual(self.this(file, True),
                         ("A file is selected, not a folder. Do you mean this file?", (file.path,)))
        # A job that needs a folder: the folder that the file is in.
        self.assertEqual(self.this(file, True, True), (front.FILE_SELECTED, ("C:\\",)))
        several = refer.Ask("You have 2 items selected. Which one?", (r"C:\a\b.txt", r"C:\c"))
        with mock.patch.object(front, "_is_folder", lambda path: path in (r"C:\a", r"C:\c")):
            self.assertEqual(self.this(other, True, True), (other.question, other.options))
            self.assertEqual(self.this(several, True, True),
                             (several.question + front.IN_ITS_FOLDER, (r"C:\a", r"C:\c")))
            self.assertEqual(self.this(several, True), (several.question, several.options))
            self.assertEqual(self.this(several, False), (several.question, several.options))
        with mock.patch.object(front, "_is_folder", return_value=None):     # another computer
            self.assertEqual(self.this(several, True, True), (several.question, several.options))

    def test_a_path_on_another_computer_is_never_looked_at(self):
        """No drive is touched: the drive type and the look are stand-ins."""
        kinds = {"Z:\\": front.DRIVE_REMOTE, "Y:\\": front.DRIVE_UNKNOWN, "D:\\": 3}
        looked = []
        with mock.patch.object(front, "_drive_type", side_effect=kinds.get), \
                mock.patch.object(front.os, "lstat", side_effect=FileNotFoundError), \
                mock.patch.object(front.os.path, "exists", side_effect=looked.append):
            for path in (r"Z:\shared folder", r"Y:\x folder", r"\\server\share\x folder",
                         "//server/share/x folder"):
                self.assertIsNone(front.Look(5).exists(path), path)
            self.assertEqual(looked, [])
            front.Look(5).exists(r"D:\New folder")
        self.assertEqual([plain(path) for path in looked], [r"d:\new folder"])


def plain(path):
    """A path as the tests compare it: without \\\\?\\, which lets Windows open a long path."""
    return os.path.normcase(path.removeprefix("\\\\?\\"))


class Links(unittest.TestCase):
    """The guard itself, on real links (junctions) in a throwaway folder. A link to another
    computer is made up: only what reading the link says is changed, so nothing reaches one."""
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.target = os.path.join(temp.name, "target")
        os.makedirs(os.path.join(self.target, "inside"))
        self.link = self.junction(os.path.join(temp.name, "link"), self.target)

    def junction(self, link, target):
        _winapi.CreateJunction(target, link)
        self.addCleanup(os.rmdir, link)     # takes away the link, not what it points to
        return link

    def far(self, *links):
        """os.readlink, but these links say that they point to another computer."""
        real, far = os.readlink, {os.path.normcase(link) for link in links}
        return lambda path: (r"\\?\UNC\server\share" if plain(path) in far else real(path))

    def test_a_link_on_this_computer_is_looked_through(self):
        inside = os.path.join(self.link, "inside")
        self.assertTrue(front._is_folder(self.link))
        self.assertTrue(front._is_folder(inside))
        self.assertTrue(front.Look(5).exists(inside))
        self.assertFalse(front.Look(5).exists(os.path.join(self.link, "missing")))
        self.assertFalse(front._is_folder(os.path.join(self.link, "missing")))

    def test_a_link_to_another_computer_is_never_followed(self):
        deeper = self.junction(os.path.join(self.target, "deeper"), os.path.join(self.target,
                                                                                 "inside"))
        looked, lstat = [], os.lstat

        def counted(path, *args, **kwargs):
            looked.append(plain(path))
            return lstat(path, *args, **kwargs)
        cases = {self.link: (self.link, os.path.join(self.link, "inside", "x")),
                 deeper: (deeper, os.path.join(self.link, "deeper", "x"))}
        for link, paths in cases.items():
            with mock.patch.object(front.os, "readlink", self.far(link)), \
                    mock.patch.object(front.os, "lstat", counted), \
                    mock.patch.object(front.os.path, "isdir", side_effect=AssertionError), \
                    mock.patch.object(front.os.path, "exists", side_effect=AssertionError):
                for path in paths:
                    self.assertIsNone(front._is_folder(path), path)
                    self.assertIsNone(front.Look(5).exists(path), path)
            beyond = os.path.normcase(link) + os.sep
            self.assertEqual([p for p in looked if p.startswith(beyond)], [], link)

    def test_a_part_that_names_a_drive_or_can_not_be_read_stops_the_look(self):
        looked, lstat = [], os.lstat

        def counted(path, *args, **kwargs):
            looked.append(plain(path))
            if plain(path).startswith("z:"):
                raise FileNotFoundError(path)       # never sent to a real drive Z:
            if plain(path) == os.path.normcase(self.link):
                raise PermissionError(path)
            return lstat(path, *args, **kwargs)
        with mock.patch.object(front.os, "lstat", counted), \
                mock.patch.object(front.os.path, "isdir", side_effect=AssertionError), \
                mock.patch.object(front.os.path, "exists", side_effect=AssertionError):
            # "z:foo" is a part, not drive Z:, which may be on another computer.
            for path in (self.target + "\\z:foo", os.path.join(self.link, "x")):
                self.assertIsNone(front._is_folder(path), path)
                self.assertIsNone(front.Look(5).exists(path), path)
        self.assertFalse([p for p in looked if p.startswith("z:")])

    def test_a_drive_made_with_subst_is_looked_through(self):
        """X: made with subst stands for a folder. Windows reports it as a disk, so only what
        the letter stands for tells where it leads. X: is made up: nothing is added to Windows."""
        looked, lstat = [], os.lstat

        def counted(path, *args, **kwargs):
            looked.append(plain(path))
            return lstat(path, *args, **kwargs)
        for folder, inside in ((self.target, True), (self.link, None)):
            looked.clear()
            with mock.patch.object(front, "_device",
                                   lambda drive: "\\??\\" + folder if drive == "X:" else ""), \
                    mock.patch.object(front, "_drive_type", return_value=3), \
                    mock.patch.object(front.os, "lstat", counted), \
                    mock.patch.object(front.os, "readlink", self.far(self.link)):
                self.assertEqual(front._is_folder("X:\\inside"), inside, folder)
                self.assertEqual(front.Look(5).exists("X:\\inside"), inside, folder)
            self.assertFalse([p for p in looked if p.startswith("x:")], folder)

    def test_a_part_that_ends_in_a_dot_or_a_space_stops_the_look(self):
        """Windows reads "foo.." as "foo" in some calls and not in others. So the part that was
        looked at could be another part than the one that is opened."""
        with mock.patch.object(front.os.path, "isdir", side_effect=AssertionError), \
                mock.patch.object(front.os.path, "exists", side_effect=AssertionError):
            for part in ("foo..", "foo.", "foo "):
                path = os.path.join(self.target, part, "bar")
                self.assertIsNone(front._is_folder(path), part)
                self.assertIsNone(front.Look(5).exists(path), part)

    def test_a_link_that_can_not_be_read_stops_the_look(self):
        def wsl(path):      # what os.readlink says for a WSL link
            raise ValueError("not a symbolic link")
        with mock.patch.object(front.os, "readlink", wsl):
            self.assertIsNone(front._is_folder(os.path.join(self.link, "inside")))
            self.assertIsNone(front.Look(5).exists(os.path.join(self.link, "inside")))

    def test_a_long_path_through_a_link_is_found(self):
        """As if long paths were off in Windows: a path of more than 260 characters opens
        only with \\\\?\\ before it."""
        deep = files.long_path(os.path.join(self.target, *["d" * 50] * 5))
        os.makedirs(os.path.join(deep, "inside"))
        link = self.junction(os.path.join(os.path.dirname(self.target), "deep"),
                             deep.removeprefix("\\\\?\\"))
        real = {name: getattr(os, name) for name in ("lstat", "readlink")}
        real["isdir"], real["exists"] = os.path.isdir, os.path.exists

        def short_only(name):
            def call(path, *args, **kwargs):
                if len(path) > 259 and not path.startswith("\\\\?\\"):
                    raise FileNotFoundError(path)
                return real[name](path, *args, **kwargs)
            return call
        with mock.patch.object(front.os, "lstat", short_only("lstat")), \
                mock.patch.object(front.os, "readlink", short_only("readlink")), \
                mock.patch.object(front.os.path, "isdir", short_only("isdir")), \
                mock.patch.object(front.os.path, "exists", short_only("exists")):
            self.assertTrue(front._is_folder(os.path.join(link, "inside")))
            self.assertTrue(front.Look(5).exists(os.path.join(link, "inside")))

    def test_links_that_go_round_in_a_circle_end(self):
        real = os.readlink
        with mock.patch.object(front.os, "readlink",
                               lambda path: self.link if plain(path) == os.path.normcase(
                                   self.link) else real(path)):
            self.assertIsNone(front._is_folder(self.link))
            self.assertIsNone(front.Look(5).exists(os.path.join(self.link, "inside")))


class TheShortcut(unittest.TestCase):
    def test_it_is_given_back_and_only_one_can_have_it(self):
        pressed = []
        with mock.patch.object(front.win32gui, "GetForegroundWindow", lambda: 5):
            first = front.Shortcut(pressed.append, TEST_SHORTCUT)
            first.begin()
            try:
                with self.assertRaisesRegex(OSError, "Another program has the shortcut"):
                    front.Shortcut(pressed.append, TEST_SHORTCUT).begin()
                # What Windows sends when the keys are pressed. No key is pressed here.
                front._user32.PostThreadMessageW(first.native_id, win32con.WM_HOTKEY, 1, 0)
                end = time.monotonic() + 5
                while not pressed and time.monotonic() < end:
                    time.sleep(0.01)
            finally:
                first.stop()
        self.assertEqual(pressed, [5])
        again = front.Shortcut(pressed.append, TEST_SHORTCUT)
        again.begin()
        again.stop()
        self.assertFalse(again.is_alive())


class Rules(unittest.TestCase):
    def test_rex_says_plainly_that_it_needs_64_bit_python(self):
        front.need_64_bit(8)
        with self.assertRaisesRegex(ImportError, "needs 64-bit Python"):
            front.need_64_bit(4)
        code = (ROOT / "rex" / "front.py").read_text("utf-8")
        self.assertLess(code.index("need_64_bit(ctypes.sizeof(ctypes.c_void_p))"),
                        code.index("_user32.SetWindowLongPtrW"))    # before its first use

    def test_the_box_can_not_make_a_change_or_start_test_mode(self):
        for name in ("front.py", "router.py"):
            code = (ROOT / "rex" / name).read_text("utf-8")
            for word in ("sandbox", "probe", "passed", ".apply", "test_change", "save_size",
                         "logging", "open(\"", "winreg"):
                self.assertNotIn(word, code, name)
            # router.py lists "approve" as a word that is never a yes. So the test for it is
            # that no code imports or names the approval window, or the other words.
            names = set()
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, ast.Attribute):
                    names.add(node.attr)
                elif isinstance(node, ast.alias):
                    names |= {node.name.split(".")[-1], node.asname}
                elif isinstance(node, ast.ImportFrom):
                    names.add((node.module or "").split(".")[-1])
            self.assertEqual({"approve", "sandbox", "probe", "passed", "test_change"} & names,
                             set(), name)



class Threads(unittest.TestCase):
    def test_the_shortcut_holds_no_box(self):
        """Its thread may live on for a moment after main() ends. If it held the box's last
        use, Tk would be freed in that thread: see front._read. Here the shortcut is never
        asked for, so main() stops at once, as when Windows refuses it."""
        self.addCleanup(gc.collect)     # Tk is freed in this thread
        made = []

        class Shortcut:
            def __init__(self, on_press):
                made.append(on_press)

            def begin(self):
                raise OSError("the shortcut is taken")
        with mock.patch.object(front, "Shortcut", Shortcut), \
                mock.patch.object(sys, "argv", ["rex.front"]), \
                mock.patch.object(threading, "excepthook", threading.excepthook), \
                mock.patch.object(ctypes.windll, "shcore", mock.Mock()), \
                self.assertRaises(SystemExit):
            front.main()
        on_press, = made
        held = [cell.cell_contents for cell in on_press.__closure__ or ()]
        self.assertFalse([thing for thing in held if isinstance(thing, front.Box)])
        events, = held
        on_press(7)
        self.assertEqual(events.get_nowait(), (None, 7))

    def test_a_reader_that_does_not_end_fails_the_test(self):
        go = threading.Event()
        stuck = threading.Thread(target=go.wait, args=(10,), name="Thread-0 (_read)")
        stuck.start()
        self.addCleanup(stuck.join, 10)
        self.addCleanup(go.set)
        with self.assertRaises(AssertionError):
            join_readers(0.05)


@unittest.skipUnless(desktop.ON, "opens the box and gives it the keyboard")
class RealFocus(unittest.TestCase):
    """The box on the screen. It takes the keyboard for a moment: don't type while it runs."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        database = mock.patch.object(passed, "DATABASE", Path(temp.name) / "rex.db")
        database.start()        # an Enter pressed by mistake opens a throwaway file
        self.addCleanup(database.stop)
        self.root = tk.Tk()
        self.addCleanup(self.end)
        self.box = front.Box(self.root, start=lambda *a: self.fail("a job started"))
        self.addCleanup(self.box.keys.end)
        self.box.open(0)
        end = time.monotonic() + 5
        while not self.box.keys.focused and time.monotonic() < end:
            self.root.update()
            time.sleep(0.02)

    def end(self):
        """Tk is freed in this thread: see Boxed.end."""
        self.root.destroy()
        self.box = self.root = None
        gc.collect()

    def test_the_words_get_the_keyboard_when_the_box_opens(self):
        self.assertTrue(self.box.keys.focused)

    def test_a_key_goes_through_the_checks_before_and_after_tk(self):
        """Through the real bindings, with event_generate: no key is sent to Windows."""
        box = self.box
        self.assertTrue(box.keys.focused)       # else this would test nothing
        self.assertTrue(box.entry.winfo_ismapped())
        checked = []
        with mock.patch.object(box.keys, "real", lambda key: checked.append(key) or False):
            box.entry.event_generate("<KeyPress>", keysym="a", keycode=0x41, when="now")
            self.root.update()
        self.assertEqual(checked, [0x41])                       # before Tk: it arrived
        self.assertEqual(box.entry.get("1.0", "end-1c"), "a")  # Tk put it in
        self.assertFalse(box.entry.edit_modified())             # after Tk
        self.assertIs(box.untyped, True)                        # no keyboard named it


if __name__ == "__main__":
    unittest.main()
