"""Run:  python -m unittest discover tests

The tests in RealWindow open the approval window and attack it. They are skipped unless you
set REX_DESKTOP_TESTS=1. Don't type while they run: one of them sends real key events, and
it stops at once if its own window is not in front.
"""
import _winapi
import contextlib
import ctypes
import functools
import io
import json
import os
import site
import subprocess
import sys
import tempfile
import time
import types
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

import win32api
import win32con
import win32gui
import win32process

import rex
from rex import approve, look, passed, rawinput, sandbox, store, worker
from rex.approve import Typed
from rex.capabilities import Capability

sys.path.insert(0, str(Path(__file__).parent))
import demo_worker  # noqa: E402
import desktop  # noqa: E402
import sandbox_acts  # noqa: E402
from demo_worker import CODE, NoKeyCounts  # noqa: E402

Y, E, S, N, ENTER, ESC, BACK, SHIFT = 0x59, 0x45, 0x53, 0x4E, 13, 27, 8, 16
KEYBOARD, MOUSE = 7, 8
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

    def test_a_key_dropped_as_too_soon_stays_held_until_it_is_let_go(self):
        """Windows waits up to about a second before a held key repeats. That first repeat is
        still the same press, not a new one, even after the second has passed."""
        clock, known, view = [100.0], [{KEYBOARD, 9}], [True]
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "keyboards", lambda: known[0]), \
             mock.patch.object(approve, "_queued", lambda: 0.0), \
             mock.patch.object(approve, "_key_down", lambda key: False), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None):
            for level, key in ((2, Y), (3, K)):
                window = approve._Window(("x",), True, level=level)
                window.hwnd, window.in_full_view = 5, lambda: view[0]
                window.window_above = lambda: False

                def press(down, wait, keyboard=KEYBOARD):
                    clock[0] += wait
                    with mock.patch.object(approve, "read_key", lambda _: (keyboard, key, down)):
                        window._input(5, 0)

                def nothing_yet():
                    self.assertEqual((window.typed.answer, window.typed.text), (None, ""), level)
                press(True, 0.1)                # too soon: dropped
                press(True, 1.2)                # its first repeat, after the second
                press(False, 0.1, keyboard=9)   # the same key let go on another keyboard
                press(True, 0.1)
                nothing_yet()
                press(False, 0.1)               # let go
                view[0] = False                 # dropped: the window is not fully visible
                press(True, 1.1)
                view[0] = True
                press(True, 1.2)
                nothing_yet()
                press(False, 0.1)
                known[0] = set()                # Windows' list of keyboards failed just then
                press(True, 1.1)
                known[0] = {KEYBOARD, 9}
                press(True, 1.2)
                nothing_yet()
                press(False, 0.1)
                press(True, 1.1)                # a new press counts
                self.assertEqual((window.typed.answer, window.typed.text),
                                 (True, "") if level == 2 else (None, "K"), level)

    def test_a_y_down_already_as_the_window_comes_up_counts_only_after_it_is_let_go(self):
        """Y held in another window: its repeats come about a second later at most, maybe
        after the window's first second. Windows says that Y is down, but not on which
        keyboard, so only a release of Y from a keyboard that Windows names ends it."""
        clock, down_now = [100.0], [True]
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "keyboards", lambda: {KEYBOARD}), \
             mock.patch.object(approve, "_queued", lambda: 0.0), \
             mock.patch.object(approve, "_key_down", lambda key: down_now[0] and key == Y), \
             mock.patch.object(approve, "_pointer_now", lambda: (0, 0)), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None,
                                 ScreenToClient=lambda hwnd, point: point):
            window = approve._Window(("x",), True, level=2)
            window.hwnd, window.in_full_view = 5, lambda: True
            window.came_to_front(clock[0])

            def press(down, wait, keyboard=KEYBOARD):
                clock[0] += wait
                with mock.patch.object(approve, "read_key", lambda _: (keyboard, Y, down)):
                    window._input(5, 0)
            press(True, 1.2)                    # its first repeat
            down_now[0] = False
            press(False, 0.1, keyboard=None)    # a program says that Y was let go
            press(True, 0.1)
            self.assertIsNone(window.typed.answer)
            press(False, 0.1)                   # let go on the keyboard
            press(True, 1.1)
            self.assertIs(window.typed.answer, True)

    def test_y_held_on_one_keyboard_is_not_ended_by_another_keyboard(self):
        """Y held on one keyboard repeats in the window's first second, so that repeat is
        dropped and held. A tap of Y on another keyboard then does not end it. Left open: if
        the first repeat comes only after the first second, the tap could end it. That needs
        the slowest repeat delay and Y pressed just before the window came up."""
        clock, other = [100.0], KEYBOARD + 1
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "keyboards", lambda: {KEYBOARD, other}), \
             mock.patch.object(approve, "_queued", lambda: 0.0), \
             mock.patch.object(approve, "_key_down", lambda key: key == Y), \
             mock.patch.object(approve, "_pointer_now", lambda: (0, 0)), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None,
                                 ScreenToClient=lambda hwnd, point: point):
            window = approve._Window(("x",), True, level=2)
            window.hwnd, window.in_full_view = 5, lambda: True
            window.came_to_front(clock[0])      # Y is held on the first keyboard

            def press(down, wait, keyboard=KEYBOARD):
                clock[0] += wait
                with mock.patch.object(approve, "read_key", lambda _: (keyboard, Y, down)):
                    window._input(5, 0)
            press(True, 0.3)                    # its repeat in the first second
            press(True, 1.2, keyboard=other)    # a tap of Y on the other keyboard
            press(False, 0.1, keyboard=other)
            press(True, 0.1)                    # the first keyboard's Y still repeats
            self.assertIsNone(window.typed.answer)
            press(False, 0.1)                   # let go
            press(True, 1.1)
            self.assertIs(window.typed.answer, True)

    def test_the_window_says_how_to_answer(self):
        quick, code = approve._Window(("x",), True, level=2), approve._Window(("x",), True)
        self.assertIn("press Y or click Yes", quick.how())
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


class Clicks(unittest.TestCase):
    """The window's own code with a made-up clock, mouse and pointer. No window opens, and
    the real mouse is never moved."""

    def test_how_long_a_message_waited_is_right_when_the_clock_starts_again(self):
        for tick, made, waited in ((5000, 4000, 1.0), (5, -10, 0.015),     # -10 is 2**32 - 10
                                   (2**31 + 5, 2**31 + 1, 0.004)):         # past the sign
            made = made - 2**32 if made >= 2**31 else made                 # a LONG, as given
            with mock.patch.object(rawinput, "_GetTickCount", lambda: tick), \
                 mock.patch.object(rawinput._user32, "GetMessageTime", lambda: made):
                self.assertAlmostEqual(rawinput.waited(), waited)
        self.assertIs(approve._queued, rawinput.waited)     # one clock for both

    def test_a_click_record_is_read_as_windows_lays_it_out(self):
        self.assertEqual(rawinput._RawMouse.buttons.offset, rawinput.HEADER + 4)
        self.assertEqual(ctypes.sizeof(rawinput._RawMouse), rawinput.HEADER + 24)
        record = rawinput._RawMouse(type=rawinput.MOUSE, device=9, buttons=rawinput.LEFT_DOWN)

        def get(lparam, command, buffer, size, header):
            ctypes.memmove(buffer, ctypes.byref(record), ctypes.sizeof(record))
            return ctypes.sizeof(record)
        with mock.patch.object(rawinput._user32, "GetRawInputData", get), \
             mock.patch.object(rawinput, "_swapped", lambda: False):   # not this PC's setting
            self.assertEqual(rawinput.read_mouse(1), (9, True, False, rawinput.LEFT))
            self.assertIsNone(rawinput.read_key(1))         # a click is no key
            record.buttons = rawinput.LEFT_UP
            self.assertEqual(rawinput.read_mouse(1), (9, False, True, rawinput.LEFT))
            record.buttons = 0                              # it only moved
            self.assertEqual(rawinput.read_mouse(1), (9, False, False, rawinput.LEFT))
            record.type, record.buttons = rawinput.KEYBOARD, rawinput.LEFT_DOWN
            self.assertIsNone(rawinput.read_mouse(1))
            # With the buttons swapped in Windows' settings, the right one is the main one.
            record.type = rawinput.MOUSE
            with mock.patch.object(rawinput, "_swapped", lambda: True):
                self.assertEqual(rawinput.read_mouse(1), (9, False, False, rawinput.RIGHT))
                record.buttons = rawinput.RIGHT_DOWN
                self.assertEqual(rawinput.read_mouse(1), (9, True, False, rawinput.RIGHT))

    def test_raw_input_works_inside_the_limits_of_a_change(self):
        with sandbox.planning():    # the window is open while these limits are on
            self.assertIsNone(rawinput.read_mouse(0))
            self.assertIsNone(rawinput.read_key(0))
            self.assertIsInstance(rawinput.mice(), set)
            self.assertIsInstance(rawinput.keyboards(), set)
            self.assertIsInstance(approve._queued(), float)
            self.assertIsInstance(rawinput._swapped(), bool)
            self.assertIsInstance(approve._key_down(approve.YES_KEY), bool)
            self.assertEqual(len(approve._pointer()), 2)

    def test_the_window_hears_the_mouse_only_for_the_quick_yes(self):
        seen = []

        def register(wanted, count, size):
            seen.append([(d.page, d.usage, d.flags, d.hwnd) for d in wanted[:count]])
            return 1
        with mock.patch.object(rawinput._user32, "RegisterRawInputDevices", register):
            for level in (2, 3):
                window = approve._Window(("x",), True, level=level)
                window.hwnd = 5
                window._listen(True)
                window._listen(False)
        # No "background" flag (0x100), so Windows sends it only while the window is in front.
        self.assertEqual(seen, [[(1, 6, 0, 5), (1, 2, 0, 5)], [(1, 6, 1, None), (1, 2, 1, None)],
                                [(1, 6, 0, 5)], [(1, 6, 1, None)]])

    def test_only_a_real_click_on_yes_is_a_yes(self):
        clock, pointer, known, parked = [100.0], [(30, 30)], {MOUSE}, [(200, 200)]
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "_key_down", lambda key: False), \
             mock.patch.object(approve, "_pointer_now", lambda: parked[0]), \
             mock.patch.object(approve, "mice", lambda: known), \
             mock.patch.object(approve, "_queued", lambda: 0.0), \
             mock.patch.object(approve, "read_key", lambda _: None), \
             mock.patch.object(approve, "_pointer", lambda: pointer[0]), \
             mock.patch.object(win32api, "GetCursorPos",
                               side_effect=AssertionError("where the pointer is now")), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None, DefWindowProc=lambda *a: 0,
                                 ScreenToClient=lambda hwnd, point: point):
            def window(level=2):
                made = approve._Window(("x",), True, level=level)
                made.hwnd, made.in_full_view = 5, lambda: True
                made.yes_box, made.no_box = (10, 10, 50, 50), (60, 10, 100, 50)
                made.came_to_front()
                return made

            def move(on, to, device=MOUSE):
                pointer[0] = to
                with mock.patch.object(approve, "read_mouse",
                                       lambda _: (device, False, False, rawinput.LEFT)):
                    on._input(5, 0)

            def click(on, at=(30, 30), device=MOUSE, wait=1.1, up_at=None):
                clock[0] += wait
                for down, place in ((True, at), (False, up_at or at)):
                    pointer[0] = place
                    with mock.patch.object(approve, "read_mouse",
                                           lambda _: (device, down, not down, rawinput.LEFT)):
                        on._input(5, 0)
                return on.typed.answer

            asks = window()
            self.assertIsNone(click(asks, wait=0.5))            # in the first second
            self.assertEqual(asks.note, approve.TOO_SOON_QUICK)
            self.assertIsNone(click(asks, device=None, wait=0.1))   # sent by a program, then
            self.assertEqual(asks.note, approve.TOO_SOON_QUICK)
            self.assertNotIn("Y", approve.NOT_A_MOUSE)          # it never tells you to say yes
            for words in ("no device that Windows names", "A laptop touchpad can look like that",
                          "Use a mouse, or the keyboard"):
                self.assertIn(words, approve.NOT_A_MOUSE)
            clock[0] += 0.9         # a program can't make you wait: the second counts on
            for device in (None, 0, 99):                        # sent by a program, or unknown
                self.assertIsNone(click(asks, device=device))
                self.assertEqual(asks.note, approve.NOT_A_MOUSE)
            self.assertIsNone(click(asks, up_at=(200, 200)))    # let go somewhere else
            self.assertIsNone(click(asks, at=(200, 200), up_at=(30, 30)))
            asks.in_full_view = lambda: False                   # something is over it
            self.assertIsNone(click(asks))
            asks.in_full_view = lambda: True
            for message in (win32con.WM_LBUTTONDOWN, win32con.WM_LBUTTONUP):    # posted to it
                asks.message(5, message, win32con.MK_LBUTTON, (30 << 16) | 30)
            self.assertIsNone(asks.typed.answer)
            asks.message(5, win32con.WM_ACTIVATE, 1, 0)         # the click that brings it
            self.assertIsNone(click(asks, wait=0.3))            # to the front is not a yes
            self.assertIs(click(asks), True)
            self.assertEqual(asks.clicks, {"counted": 1, "too soon": 3, "no device": 3,
                                           "not fully visible": 1})

            # A no, and then the release of a button held on Yes, in the same moment.
            asks = window()
            clock[0] += 1.1
            pointer[0] = (30, 30)
            with mock.patch.object(approve, "read_mouse",
                                   lambda _: (MOUSE, True, False, rawinput.LEFT)):
                asks._input(5, 0)
            asks.message(5, win32con.WM_CLOSE, 0, 0)
            with mock.patch.object(approve, "read_mouse",
                                   lambda _: (MOUSE, False, True, rawinput.LEFT)):
                asks._input(5, 0)
            self.assertIs(asks.typed.answer, False)

            # The pointer was on Yes when the window came up. A click there without a move
            # was meant for what was there before, so it is not a yes.
            parked[0] = (30, 30)
            asks = window()
            self.assertIsNone(click(asks))
            self.assertEqual(asks.note, approve.ALREADY_THERE)
            self.assertNotIn("Y", approve.ALREADY_THERE)    # it never tells you to say yes
            move(asks, (200, 200), device=None)     # a move sent by a program does not count
            move(asks, (30, 30), device=None)
            self.assertIsNone(click(asks))
            move(asks, (200, 200))                  # off Yes and back, with the real mouse
            move(asks, (30, 30))
            self.assertIs(click(asks), True)
            self.assertEqual(asks.clicks, {"counted": 1, "already there": 2})

            # Clicking that went on from before the window came up, anywhere in it, starts
            # the second again, as an early key does.
            parked[0] = (200, 200)
            asks = window()
            self.assertIsNone(click(asks, at=(200, 200), wait=0.5))
            self.assertIsNone(click(asks, wait=0.6))
            self.assertEqual(asks.note, approve.TOO_SOON_QUICK)
            self.assertIs(click(asks), True)

            # The button under the pointer is lit, so you see which one a click would hit,
            # even if a program changed how the pointer looks. Only a change is drawn again.
            asks = window()
            drawn = []
            with mock.patch.object(win32gui, "InvalidateRect", lambda *a: drawn.append(1)):
                move(asks, (30, 30))
                self.assertEqual(asks.hover, "yes")
                move(asks, (31, 31))
                move(asks, (80, 30))
                self.assertEqual(asks.hover, "no")
                move(asks, (200, 200), device=None)     # where the pointer is, whoever moved it
                self.assertIsNone(asks.hover)
            self.assertEqual(len(drawn), 3)

            asks = window()                                     # No is a no at any time
            self.assertIs(click(asks, at=(80, 30), device=None, wait=0.1), False)
            self.assertIn("clicked No", asks.typed.reason)
            self.assertIsNone(click(window(level=3)))           # a code has no Yes to click

    def test_a_click_is_one_button_of_one_mouse_going_down_and_up(self):
        clock, pointer, queued, parked = [100.0], [(30, 30)], [0.0], [(200, 200)]
        yes, no, off = (30, 30), (80, 30), (200, 200)
        left, right = rawinput.LEFT, rawinput.RIGHT
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
             mock.patch.object(approve, "_key_down", lambda key: False), \
             mock.patch.object(approve, "_pointer_now", lambda: parked[0]), \
             mock.patch.object(approve, "mice", lambda: {MOUSE}), \
             mock.patch.object(approve, "_queued", lambda: queued[0]), \
             mock.patch.object(approve, "read_key", lambda _: None), \
             mock.patch.object(approve, "_pointer", lambda: pointer[0]), \
             mock.patch.multiple(win32gui, GetForegroundWindow=lambda: 5,
                                 InvalidateRect=lambda *a: None,
                                 ScreenToClient=lambda hwnd, point: point):
            def window():
                made = approve._Window(("x",), True, level=2)
                made.hwnd, made.in_full_view = 5, lambda: True
                made.yes_box, made.no_box = (10, 10, 50, 50), (60, 10, 100, 50)
                made.came_to_front()
                return made

            def record(on, at, down=False, up=False, device=MOUSE, button=left, wait=0.0):
                clock[0] += wait
                pointer[0] = at
                with mock.patch.object(approve, "read_mouse",
                                       lambda _: (device, down, up, button)):
                    on._input(5, 0)
                return on.typed.answer

            # A press on No is not undone by another device or button, nor by a program.
            asks = window()
            record(asks, no, down=True, wait=1.1)
            record(asks, off, down=True, device=None)
            for device, button in ((None, left), (99, left), (MOUSE, right)):
                record(asks, no, up=True, device=device, button=button)
            self.assertIsNone(asks.typed.answer)
            self.assertIs(record(asks, no, up=True), False)

            # The buttons swapped between the press and the release: the other button's
            # release is no click.
            asks = window()
            record(asks, yes, down=True, wait=1.1)
            self.assertIsNone(record(asks, yes, up=True, button=right))
            self.assertIs(record(asks, yes, down=True, up=True, wait=0.1), True)

            # The pointer was on Yes as the window came up. A move made before that, but
            # handled after it, does not count as the mouse taking the pointer off Yes.
            parked[0] = yes
            asks = window()
            queued[0] = 0.5
            record(asks, off, wait=0.2)
            queued[0] = 0.0
            self.assertIsNone(record(asks, yes, down=True, up=True, wait=1.1))
            self.assertEqual(asks.note, approve.ALREADY_THERE)
            record(asks, off)
            self.assertIs(record(asks, yes, down=True, up=True), True)

            # An early press starts the second again. A move made after the window came up,
            # though before that new start, is still the mouse taking the pointer off Yes.
            asks = window()
            record(asks, yes, down=True, up=True, wait=0.5)
            queued[0] = 0.3
            record(asks, off, wait=0.2)
            queued[0] = 0.0
            self.assertIs(record(asks, yes, down=True, up=True, wait=1.1), True)

            # A no made before the window came up still counts: a no is always safe.
            asks = window()
            queued[0] = 0.5
            self.assertIs(record(asks, no, down=True, up=True, wait=0.2), False)
            queued[0] = 0.0
            parked[0] = off

            # Coming to the front again forgets a press, so its release alone is no click.
            asks = window()
            record(asks, yes, down=True, wait=1.1)
            asks.came_to_front()
            self.assertIsNone(record(asks, yes, up=True, wait=1.1))

            # A release off Yes ends the press: a later release on Yes, with no new press,
            # is no click.
            asks = window()
            record(asks, yes, down=True, wait=1.1)
            record(asks, off, up=True)
            self.assertIsNone(record(asks, yes, up=True))

            # Windows could not say where the pointer was: that is no move off Yes.
            parked[0] = yes
            asks = window()
            with mock.patch.object(win32gui, "ScreenToClient",
                                   side_effect=win32gui.error(0, "ScreenToClient", "")):
                record(asks, off)
            self.assertIsNone(record(asks, yes, down=True, up=True, wait=1.1))
            self.assertEqual(asks.note, approve.ALREADY_THERE)

            # Windows' list of mice is asked for at a move only until the mouse has taken
            # the pointer off Yes, not at every move after that.
            asked = []
            with mock.patch.object(approve, "mice", lambda: asked.append(1) or {MOUSE}):
                asks = window()
                record(asks, off)
                for at in (yes, off, yes, off):
                    record(asks, at)
            self.assertEqual(len(asked), 1)

    def test_the_window_is_drawn_light_whatever_the_theme(self):
        """Its text is dark, so its background must be light, even in a dark contrast theme,
        or you could see Yes and No and not the change."""
        window = approve._Window(("Turn Bluetooth on.",), True, level=2)
        window.scale, window.width = 1, 420
        window.make_fonts()
        self.addCleanup(lambda: [win32gui.DeleteObject(font) for font in window.fonts])
        screen = win32gui.GetDC(0)
        dc = win32gui.CreateCompatibleDC(screen)
        bitmap = win32gui.CreateCompatibleBitmap(screen, 420, 700)
        win32gui.ReleaseDC(0, screen)
        before = win32gui.SelectObject(dc, bitmap)
        try:
            win32gui.FillRect(dc, (0, 0, 420, 700), win32gui.GetStockObject(win32con.BLACK_BRUSH))
            window.hover = "yes"
            window.draw(dc)
            inside = lambda box: win32gui.GetPixel(dc, box[0] + 4, box[1] + 4)
            self.assertEqual(win32gui.GetPixel(dc, 3, 3), 0xFFFFFF)
            self.assertEqual(inside(window.yes_box), approve.LIT)
            self.assertEqual(inside(window.no_box), 0xFFFFFF)
        finally:
            win32gui.SelectObject(dc, before)
            win32gui.DeleteObject(bitmap)
            win32gui.DeleteDC(dc)

    def test_the_try_out_says_only_counts(self):
        def run(window):
            window.clicks.update({"counted": 1, "no device": 2})
            return True
        with mock.patch.object(approve._Window, "run", run), \
             mock.patch.object(sys, "argv", ["x", "quick"]), \
             contextlib.redirect_stdout(io.StringIO()) as said:
            approve.main()
        self.assertIn("That was a yes", said.getvalue())
        self.assertIn("counted: 1", said.getvalue())
        self.assertIn("no mouse or touchpad that Windows names: 2", said.getvalue())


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

    def start(self, name, *how, typed=None):
        task = {"capability": name, "input": {"path": str(self.file)}}
        if typed is not None:
            task["typed"] = typed       # the box's word that the request was typed
        process = subprocess.Popen(
            [sys.executable, str(Path(__file__).with_name("demo_worker.py")), str(self.db), *how],
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            encoding="utf-8", creationflags=subprocess.CREATE_NO_WINDOW,
            env={**os.environ, "PYTHONPATH": str(Path(rex.__path__[0]).parent)})
        process.stdin.write(json.dumps(task))
        process.stdin.close()
        self.addCleanup(process.stderr.close)
        return process


class Gate(Base):
    """The window is replaced by a fixed answer here, in tests/demo_worker.py."""

    def ask(self, name, answer, typed=None):
        process = self.start(name, answer, typed=typed)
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

    def test_level_1_runs_at_once_only_if_typed_and_passed_with_this_code(self):
        # Not passed with this code yet: the quick yes, even for a typed request.
        steps, _, said = self.ask("demo_switch", "no", typed=True)
        self.assertEqual(steps, ["started", "waiting", "no_answer"])
        self.assertIn("level: 2", said)
        # That checked change records the pass.
        self.assertEqual(self.ask("demo_switch", "yes", typed=True)[0],
                         ["started", "waiting", "approved", "done"])
        self.file.unlink()
        # Now a typed request makes it at once, with no window.
        steps, last, said = self.ask("demo_switch", "no", typed=True)
        self.assertEqual(steps, ["started", "approved", "done"])
        self.assertNotIn("level:", said)
        self.assertEqual(last["result"], {"path": str(self.file)})
        self.file.unlink()
        # Not typed, or anything but true: the quick yes.
        for typed in (None, False, 1, "yes"):
            steps, _, said = self.ask("demo_switch", "no", typed=typed)
            self.assertEqual(steps, ["started", "waiting", "no_answer"], typed)
            self.assertIn("level: 2", said)
        # The word "typed" never skips the window of a job that the registry puts higher.
        for name, level in (("demo_quick", 2), ("demo_setting", 3)):
            self.set_passed(name)
            self.assertIn(f"level: {level}", self.ask(name, "no", typed=True)[2], name)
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

    def plant(self):
        """A sitecustomize.py on PYTHONPATH. A Python started without -I runs it as it starts,
        before any of REX's guards, and here it leaves a mark."""
        planted = self.root / "planted"
        planted.mkdir()
        mark = planted / "ran.txt"
        (planted / "sitecustomize.py").write_text(f"open({str(mark)!r}, 'w').close()\n")
        return planted, mark

    def assertOnlyRex(self, path, *absent):
        """REX's folder first, and none of these, nor the current folder ("")."""
        self.assertEqual(path[0], str(sandbox.ROOT))
        self.assertNotIn("", path)
        seen = {os.path.normcase(os.path.realpath(entry)) for entry in path}
        for entry in absent:
            self.assertNotIn(os.path.normcase(os.path.realpath(entry)), seen, entry)

    def test_the_python_that_rex_starts_sees_only_rex_and_python_itself(self):
        planted, mark = self.plant()
        here = self.root / "here"
        here.mkdir()
        shown = subprocess.run(
            sandbox.python("import json, sys; print(json.dumps([sys.path, sys.flags.isolated]))"),
            cwd=here, env={**os.environ, "PYTHONPATH": str(planted)}, capture_output=True,
            text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(shown.returncode, 0, shown.stderr[-300:])
        path, isolated = json.loads(shown.stdout)
        self.assertEqual(isolated, 1)
        self.assertOnlyRex(path, here, planted, site.getusersitepackages())
        self.assertFalse(mark.exists())

    def test_rex_says_if_pywin32_is_not_in_pythons_own_folder(self):
        """The Python that REX starts would not find it anywhere else, so every job would fail."""
        own = [r"C:\Python311", r"C:\Python311\Lib\site-packages"]
        sandbox.pywin32_for_python_itself(own[1] + r"\win32\win32api.pyd", own)
        for elsewhere in (r"C:\Users\x\AppData\Roaming\Python\Python311\site-packages",
                          r"D:\libs", own[1] + "-old"):
            with self.subTest(elsewhere), \
                    self.assertRaisesRegex(ImportError, "(?s)in Python's own.*administrator"):
                sandbox.pywin32_for_python_itself(elsewhere + r"\win32\win32api.pyd", own)
        source = Path(sandbox.__file__).read_text("utf-8")      # and it is checked at import
        self.assertIn("\npywin32_for_python_itself(win32api.__file__, site.getsitepackages())",
                      source)

    def test_rex_and_the_python_it_starts_agree_on_the_fingerprint(self):
        """An old pywin32 record earlier on this process's path, as in your own packages, must
        not change the version that the fingerprint names, or no pass would ever count."""
        old = self.root / "old" / "pywin32-1.dist-info"
        old.mkdir(parents=True)
        (old / "METADATA").write_text("Metadata-Version: 2.1\nName: pywin32\nVersion: 1\n")
        with mock.patch.object(sys, "path", [str(old.parent), *sys.path]):
            here = passed.fingerprint()
        there = subprocess.run(
            sandbox.python("from rex import passed; print(passed.fingerprint())"),
            capture_output=True, text=True, timeout=60, creationflags=subprocess.CREATE_NO_WINDOW)
        self.assertEqual(here, there.stdout.strip(), there.stderr[-300:])

    def test_no_pywin32_record_is_an_error_not_a_version(self):
        """Or "not found" would stay the same when pywin32 changes, and old passes would count.
        So are a record with no version, and two records."""
        for how, records in (("one", {"pywin32-7": "Version: 7\n"}), ("none", {}),
                             ("no version", {"pywin32-1": ""}),
                             ("two", {"pywin32-1": "Version: 1\n", "pywin32-2": "Version: 2\n"})):
            folder = self.root / how
            for record, version in records.items():
                (folder / f"{record}.dist-info").mkdir(parents=True)
                (folder / f"{record}.dist-info" / "METADATA").write_text(
                    f"Metadata-Version: 2.1\nName: pywin32\n{version}")
            loaded = types.SimpleNamespace(__file__=str(folder / "win32" / "win32api.pyd"))
            with self.subTest(how), mock.patch.object(passed, "win32api", loaded):
                if how == "one":
                    self.assertEqual(passed.pywin32_version(), "7")
                else:
                    with self.assertRaises(passed.importlib.metadata.PackageNotFoundError):
                        passed.pywin32_version()

    def test_the_folder_that_holds_a_jobs_module(self):
        for name, file, package, root in (("rex.note", r"C:\R\rex\note.py", False, r"C:\R"),
                                          ("acts", r"C:\T\acts.py", False, r"C:\T"),
                                          ("mine", r"C:\E\mine\__init__.py", True, r"C:\E"),
                                          ("a.b", r"C:\E\a\b\__init__.py", True, r"C:\E")):
            module = types.SimpleNamespace(__name__=name, __file__=file,
                                           **({"__path__": [file]} if package else {}))
            self.assertEqual(sandbox.module_root(module), root, name)

    def test_the_test_process_sees_only_rex_and_python_itself(self):
        planted, mark = self.plant()
        outside, seen = self.root / "outside", []
        outside.mkdir()
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(planted)}):
            reason = sandbox.test_change(
                Capability("x", "", {}, "write", 1, sandbox_acts.shows_its_path, True),
                lambda folder: {"folder": str(folder), "outside": str(outside)},
                lambda folder, result: seen.append(result) or True)
        self.assertIsNone(reason)
        self.assertFalse(mark.exists())
        (result,) = seen
        self.assertEqual(result["isolated"], 1)
        self.assertOnlyRex(result["path"], planted, site.getusersitepackages())
        # and the folder of the job's own module, last, so that it can be found
        self.assertEqual(result["path"][-1], str(Path(sandbox_acts.__file__).resolve().parent))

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


@unittest.skipUnless(desktop.ON, "opens the approval window")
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
