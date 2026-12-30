"""The window that asks before REX changes anything.

It asks at the change's approval level (see rex/capabilities.py):
- Level 3 shows a new random code for each question, and only typing that code and Enter is a
  yes. So a "yes" typed for another program, just as this window opens, approves nothing.
- Level 2, the quick yes: Y is a yes. N, Esc and every other key are a no. Enter is a no too,
  because it is the key people press most to send a message.

Only real key presses and clicks count. The window reads the keyboard, and at level 2 the
mouse, through Raw Input (see rex/rawinput.py): Windows sends it only to the window in front,
and it names the device that a key or click came from. A key or click sent by a program names
no device. There is no text box and no button control, so a message from a program can't fill
in or press anything: the window draws its Yes and No itself, and a click on them counts only
through Raw Input. A click on Yes counts only a second after the window came to the front, and
only once the mouse has taken the pointer off Yes since then: a click where the pointer already
was was meant for whatever was there before. The keys and clicks are never saved.

The window is always drawn dark on light, whatever the Windows theme, and the button under the
pointer is lit, so you see which one a click would hit.

Limit: another program can still paint over the window, imitate a keyboard or mouse with a
driver, move the pointer onto Yes just as you click, or change how the pointer looks so that it
seems to point somewhere else (the lit button still shows where it points). Only Windows Hello
protects against that.

Run:  python -m rex.approve          try the window with a code. It changes nothing.
      python -m rex.approve quick    try the quick yes. It changes nothing.
"""
import collections
import ctypes
import os
import re
import secrets
import sys
import time
import unicodedata
from contextlib import contextmanager
from ctypes import wintypes

import win32api
import win32con
import win32event
import win32gui
import winerror

from rex.files import NoAnswer
from rex.rawinput import (KEYBOARD, MOUSE, WM_INPUT, keyboards, listen, mice, read_key,
                          read_mouse)

SECONDS = 300       # no answer in this time means no
SETTLE = 1.0        # keys in the first second don't count: they were meant for another window.
                    # After such a key, none counts until the keyboard was quiet this long
TOO_SOON = "Too soon. Wait a second, then type the code again."
TOO_SOON_QUICK = "Too soon. Wait a second before you answer."   # it never names the yes
YES_KEY, NO_KEY = ord("Y"), ord("N")     # the quick yes, and its no
NOT_VISIBLE = ("This window is not fully visible, so your keys don't count. Press Esc and start"
               " again.")
CLICK_NOT_VISIBLE = "This window is not fully visible, so your click doesn't count."
NOT_A_MOUSE = ("That click came from no device that Windows names, so it doesn't count. A"
               " laptop touchpad can look like that. Use a mouse, or the keyboard.")
               # like TOO_SOON_QUICK, it never names the yes
LIT = 0xF7E4CC          # the light blue of the button under the pointer, as Windows writes it
ALREADY_THERE = ("The pointer was already there when this window came up, so that click"
                 " doesn't count.")     # and nor does this one
BUTTONS = object()      # where the window draws Yes and No, at level 2
CODE_LETTERS = "BCDFGHJKMNPQRTVWXZ"    # no vowels, so a code is never a word. No L, S or Y,
                                        # which look like other characters
WIDTHS = 620, 900, 1200     # it uses the first in which everything fits on the screen. In
                            # units of 1/96 inch, like all sizes here

# Everything is looked up here, once: the guard in sandbox.py is on while the window is open.
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_GetWindow = _user32.GetWindow
_GetWindow.argtypes, _GetWindow.restype = [wintypes.HWND, wintypes.UINT], wintypes.HWND
_GetDpiForWindow = _user32.GetDpiForWindow
_GetDpiForWindow.argtypes = [wintypes.HWND]
_SetThreadDpiAwarenessContext = _user32.SetThreadDpiAwarenessContext
_SetThreadDpiAwarenessContext.argtypes = [ctypes.c_void_p]
_SetThreadDpiAwarenessContext.restype = ctypes.c_void_p
_AdjustWindowRectEx = _user32.AdjustWindowRectEx
_DwmGetWindowAttribute = ctypes.WinDLL("dwmapi").DwmGetWindowAttribute
_DwmGetWindowAttribute.argtypes = [wintypes.HWND, wintypes.DWORD, wintypes.LPVOID,
                                   wintypes.DWORD]
DWMWA_CLOAKED = 14
_user32.GetMessageTime.restype = wintypes.LONG
_user32.GetMessagePos.restype = wintypes.DWORD
_GetTickCount = ctypes.WinDLL("kernel32").GetTickCount
_GetTickCount.restype = wintypes.DWORD


def _queued():
    """How long the message handled now waited for this window, in seconds. So a key counts
    from when it was pressed, not from when the window got to it."""
    return ((_GetTickCount() - _user32.GetMessageTime()) & 0xFFFFFFFF) / 1000


def _pointer():
    """Where the pointer was when the message handled now was made, on the screen."""
    both = _user32.GetMessagePos()
    return ctypes.c_short(both & 0xFFFF).value, ctypes.c_short(both >> 16).value


def _pointer_now():
    """Where the pointer is now, on the screen."""
    return win32api.GetCursorPos()


def _key_down(key):
    """Is this key down now, as Windows says? It names no keyboard, and a key that a program
    sent counts too. So it may only hold back a yes, never give one."""
    return bool(win32api.GetAsyncKeyState(key) & 0x8000)


def new_code():
    return "".join(secrets.choice(CODE_LETTERS) for _ in range(4))


class Typed:
    """Turns key presses into an answer: None while undecided, then True or False."""

    IGNORED = {win32con.VK_SHIFT, win32con.VK_LSHIFT, win32con.VK_RSHIFT, win32con.VK_CAPITAL}

    def __init__(self, code, level=3):
        self.code, self.level = code, level
        self.text, self.answer, self.refused = "", None, 0
        self.held = set()           # (keyboard, key): went down, and not up yet
        self.down_before = set()    # keys that Windows said were down as the window came up
        self.reason = "The window was closed"   # why it was a no. Never the code or the keys

    def key(self, keyboard, code, down, known):
        which, named = (keyboard, code), bool(keyboard) and keyboard in known
        if not down:
            self.held.discard(which)
            if named:       # a program's release does not end a key held from before
                self.down_before.discard(code)
            return
        if not named:
            self.refused += 1
            if keyboard:    # Windows' list of keyboards may have failed just then
                self.held.add(which)
            return
        if self.answer is not None or which in self.held or code in self.down_before:
            return          # a held key repeats; count it once
        self.held.add(which)
        if code == win32con.VK_ESCAPE:
            self.answer, self.reason = False, "You pressed Esc"
        elif self.level == 2:
            if code not in self.IGNORED:
                self.answer = code == YES_KEY
                self.reason = ("You pressed N" if code == NO_KEY
                               else "You pressed a key that is not Y")
        elif code == win32con.VK_RETURN:
            if self.text:
                self.answer, self.reason = self.text == self.code, "The code was not right"
        elif code == win32con.VK_BACK:
            self.text = self.text[:-1]
        elif code not in self.IGNORED:
            self.text += chr(code) if ord("A") <= code <= ord("Z") else "?"


# Python calls these printable, but they are blank or invisible on the screen.
_BLANK = {0x034F, 0x115F, 0x1160, 0x17B4, 0x17B5, 0x2800, 0x3164, 0xFFA0, 0x16FE4, 0x1D159,
          *range(0x180B, 0x1810), *range(0xFE00, 0xFE10), *range(0xE0100, 0xE01F0)}


def visible(text):
    """Show hidden characters as codes. Some can make a path look like another path."""
    shown = "".join(c if c.isprintable() and ord(c) not in _BLANK else f"\\u{ord(c):04x}"
                    for c in text)
    # A long run of spaces could push the end of a file name out of sight.
    shown = re.sub("^ +| +$|  +", lambda run: f"[{len(run[0])} space{'s' * (len(run[0]) > 1)}]", shown)
    if any(unicodedata.bidirectional(c) in ("R", "AL", "AN") for c in shown):
        shown += "\n(It has right-to-left letters, so parts may appear in another order.)"
    return shown


class _WindowPos(ctypes.Structure):
    _fields_ = [("hwnd", wintypes.HWND), ("after", wintypes.HWND), ("x", ctypes.c_int),
                ("y", ctypes.c_int), ("width", ctypes.c_int), ("height", ctypes.c_int),
                ("flags", wintypes.UINT)]


class _Window:
    def __init__(self, lines, tested, level=3):
        self.typed = Typed(new_code(), level)
        self.start = self.front_since = time.monotonic()
        self.covered = False    # is another window over this one?
        self.note = ""          # why the last key did not count, if it did not
        self.raised = 0
        self.place = None       # where the window is; it can't be moved after that
        self.change = "\n\n".join(visible(line) for line in lines)
        self.warning = "" if tested else (
            "This has NOT passed a test on this computer yet.")
        self.fonts = []
        self.hwnd = None
        self.yes_box = self.no_box = None   # where Yes and No are, in the window's own pixels
        self.pressed = {}       # (mouse, button): Yes or No, where that button went down
        self.came_up = self.start   # when the window last came to the front
        self.away = False       # has the pointer been off Yes since the window came up?
        self.hover = None       # "yes", "no" or None: the button under the pointer, lit
        self.clicks = collections.Counter()     # counted or why not. Never where

    def run(self):
        _SetThreadDpiAwarenessContext(-4)
        window_class = win32gui.WNDCLASS()
        window_class.lpszClassName = f"REX approval {os.getpid()} {id(self)}"
        window_class.hInstance = win32api.GetModuleHandle(None)
        window_class.hCursor = win32gui.LoadCursor(0, win32con.IDC_ARROW)
        window_class.hbrBackground = win32gui.GetStockObject(win32con.WHITE_BRUSH)
        window_class.lpfnWndProc = self.message
        atom = win32gui.RegisterClass(window_class)
        style = win32con.WS_CAPTION | win32con.WS_SYSMENU
        try:
            self.hwnd = win32gui.CreateWindowEx(
                win32con.WS_EX_TOPMOST, atom, "REX asks before it changes something", style,
                0, 0, 100, 100, 0, 0, window_class.hInstance, None)
            try:
                return self._ask(style)
            finally:
                self._listen(False)
                self.typed.text = ""
                if win32gui.IsWindow(self.hwnd):
                    win32gui.DestroyWindow(self.hwnd)
                for font in self.fonts:
                    win32gui.DeleteObject(font)
        finally:
            win32gui.UnregisterClass(atom, window_class.hInstance)

    def make_fonts(self):
        for size, weight in ((15, 400), (15, 700)):
            font = win32gui.LOGFONT()
            font.lfFaceName, font.lfWeight = "Segoe UI", weight
            font.lfHeight = -round(size * self.scale)
            self.fonts.append(win32gui.CreateFontIndirect(font))

    def _ask(self, style):
        self.scale = _GetDpiForWindow(self.hwnd) / 96
        self.make_fonts()
        screen = win32api.MonitorFromPoint((0, 0), win32con.MONITOR_DEFAULTTOPRIMARY)
        left, top, right, bottom = win32api.GetMonitorInfo(screen)["Work"]
        for units in WIDTHS:
            self.width = round(units * self.scale)
            dc = win32gui.GetDC(self.hwnd)
            height = self.draw(dc, only_measure=True)
            win32gui.ReleaseDC(self.hwnd, dc)
            box = wintypes.RECT(0, 0, self.width, height)
            _AdjustWindowRectEx(ctypes.byref(box), style, False, 0)
            width, height = box.right - box.left, box.bottom - box.top
            if height <= bottom - top and width <= right - left:
                break
        else:
            raise ValueError("the change is too long to show in full, so REX can't ask about it")
        win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOPMOST, (left + right - width) // 2,
                              (top + bottom - height) // 3, width, height,
                              win32con.SWP_SHOWWINDOW)
        self.place = win32gui.GetWindowRect(self.hwnd)
        if not self._listen(True):
            raise OSError("Windows did not let REX read the keyboard")
        try:
            win32gui.SetForegroundWindow(self.hwnd)
        except win32gui.error:
            win32gui.FlashWindow(self.hwnd, True)  # the user has to click the window first
        self.start = time.monotonic()
        self.came_to_front(self.start)
        shown = None
        while self.typed.answer is None and time.monotonic() - self.start < SECONDS:
            if win32gui.PumpWaitingMessages():
                return False
            if not win32gui.IsWindow(self.hwnd):
                return False
            self._watch_for_cover()
            now = int(time.monotonic() - self.start)
            if now != shown:
                shown = now
                win32gui.InvalidateRect(self.hwnd, None, True)
            time.sleep(0.01)
        if self.typed.answer is None:
            self.typed.reason = "Time ran out"
        return self.typed.answer is True

    def _listen(self, on):
        return listen(self.hwnd, (KEYBOARD, MOUSE) if self.typed.level == 2 else (KEYBOARD,), on)

    def message(self, hwnd, message, wparam, lparam):
        if message == WM_INPUT:
            self._input(hwnd, lparam)
        elif message == win32con.WM_ACTIVATE:
            self.typed.text = ""            # start again after a switch to another window
            self.typed.held.clear()
            self.came_to_front()
        elif message == win32con.WM_WINDOWPOSCHANGING and self.place:
            # Nobody may move, shrink or hide the window while it asks.
            position = ctypes.cast(lparam, ctypes.POINTER(_WindowPos))[0]
            position.flags = (position.flags | win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                              ) & ~win32con.SWP_HIDEWINDOW
            return 0
        elif message in (win32con.WM_SETREDRAW, win32con.WM_SETTEXT):
            return 0                        # nor stop it painting, nor change its title
        elif message == win32con.WM_CLOSE:
            self.typed.answer, self.typed.reason = False, "The window was closed"
            return 0
        elif message == win32con.WM_PAINT:
            dc, paint = win32gui.BeginPaint(hwnd)
            self.draw(dc)
            win32gui.EndPaint(hwnd, paint)
            return 0
        return win32gui.DefWindowProc(hwnd, message, wparam, lparam)

    def _input(self, hwnd, lparam):
        key = read_key(lparam)
        click = read_mouse(lparam) if key is None and self.typed.level == 2 else None
        if (key is None and click is None) or win32gui.GetForegroundWindow() != hwnd:
            return
        if self.typed.answer is not None:   # an answer is final: a click can't undo a no
            return
        now = time.monotonic()
        if now - self.start >= SECONDS:
            self.typed.answer, self.typed.reason = False, "Time ran out"
            return
        made = now - _queued()      # when the key or click was made
        early = made - self.front_since < SETTLE
        if click:
            before = self.note, self.hover, self.typed.answer
            self._click(*click, now, early, made < self.came_up)
            if (self.note, self.hover, self.typed.answer) != before:  # not at every move
                win32gui.InvalidateRect(hwnd, None, True)
            return
        known = keyboards()
        keyboard, code, down = key
        hidden = down and not self.in_full_view()
        # A release always counts, or the key would seem to be held down. So do Esc and, at
        # level 2, N: a no is always safe.
        says_no = code == win32con.VK_ESCAPE or (self.typed.level == 2 and code == NO_KEY)
        if down and not says_no and keyboard in known and (early or hidden):
            # Held until it is let go: Windows may wait up to about a second before the key
            # repeats, and that repeat is the same press, not a new one.
            self.typed.held.add((keyboard, code))
            if code not in Typed.IGNORED:
                # Drop the rest of this typing too, or a code without its first letter
                # would look like a wrong one.
                self.typed.text, self.front_since = "", now
                self.note = (NOT_VISIBLE if hidden and not self.window_above()
                             else TOO_SOON_QUICK if self.typed.level == 2 else TOO_SOON)
                win32gui.InvalidateRect(hwnd, None, True)
            return
        self.typed.key(*key, known)
        if self.typed.text:
            self.note = ""
        win32gui.InvalidateRect(hwnd, None, True)

    def _click(self, mouse, down, up, button, now, early, before_front=False):
        """The main button went down or up, as Raw Input says. A yes needs both on Yes, from a
        mouse or touchpad that Windows names, a second after the window came to the front.
        Each mouse and button has its own press: another one's release does not end it.
        before_front: the record was made before the window last came to the front."""
        try:    # where the pointer was when the button moved, not where it is now
            where, placed = self.area(win32gui.ScreenToClient(self.hwnd, _pointer())), True
        except win32gui.error:
            where, placed = None, False     # not known, so no evidence for a yes
        self.hover = where
        if (placed and where != "yes" and not self.away and not before_front
                and mouse and mouse in mice()):     # the list only until this is True
            self.away = True    # the mouse took the pointer off Yes
        which = mouse, button
        if down:
            self.pressed.pop(which, None)
            named = bool(mouse) and mouse in mice()
            if early and named:     # clicking went on from before: wait a second again. Not
                self.front_since = now  # for a program's click, or it could make you wait
            if where == "no":
                self.pressed[which] = where     # a no is always safe
            elif where == "yes":
                if early:
                    self.note, why = TOO_SOON_QUICK, "too soon"
                elif not named:
                    self.note, why = NOT_A_MOUSE, "no device"
                elif not self.away:
                    self.note, why = ALREADY_THERE, "already there"
                elif not self.in_full_view():
                    self.note, why = CLICK_NOT_VISIBLE, "not fully visible"
                else:
                    self.pressed[which], why = where, None
                if why:
                    self.clicks[why] += 1
        if up:
            pressed = self.pressed.pop(which, None)
            if pressed is None or pressed != where:
                return
            if where == "no":
                self.typed.answer, self.typed.reason = False, "You clicked No"
            elif self.in_full_view():
                self.typed.answer = True
                self.clicks["counted"] += 1

    def came_to_front(self, now=None):
        """The window came to the front, or something was over it. A click on Yes counts
        only once the mouse has taken the pointer off Yes since then: a click where it
        already was was meant for whatever was there before."""
        self.front_since = self.came_up = time.monotonic() if now is None else now
        self.pressed = {}
        # A Y held down in another window would repeat here, maybe after the first second.
        # Windows says only that it is down, not on which keyboard.
        self.typed.down_before = ({YES_KEY} if self.typed.level == 2 and _key_down(YES_KEY)
                                  else set())
        try:
            point = win32gui.ScreenToClient(self.hwnd, _pointer_now())
        except win32gui.error:
            point = None
        self.hover = self.area(point) if point is not None else None
        self.away = point is not None and self.hover != "yes"

    def area(self, point):
        """Is this point, in the window's own pixels, on Yes, on No, or on neither?"""
        x, y = point
        for name, box in (("yes", self.yes_box), ("no", self.no_box)):
            if box and box[0] <= x < box[2] and box[1] <= y < box[3]:
                return name
        return None

    def tally(self):
        """For the try-out: counts only, never where you clicked."""
        return (f"Clicks on Yes that counted: {self.clicks['counted']}. That did not count, from"
                f" no mouse or touchpad that Windows names: {self.clicks['no device']}, too soon:"
                f" {self.clicks['too soon']}, where the pointer already was when the window"
                f" came up: {self.clicks['already there']}, while the window was not fully"
                f" visible: {self.clicks['not fully visible']}.")

    def _watch_for_cover(self):
        """While another window is over this one, no key counts. Try to come back on top."""
        now, covered = time.monotonic(), self.window_above()
        if covered:
            self.typed.text = ""
            self.came_to_front(now)         # and none for a moment after it has gone
            if now - self.raised > 0.5:
                self.raised = now
                win32gui.SetWindowPos(self.hwnd, win32con.HWND_TOPMOST, 0, 0, 0, 0,
                                      win32con.SWP_NOMOVE | win32con.SWP_NOSIZE
                                      | win32con.SWP_NOACTIVATE)
        if covered != self.covered:
            self.covered = covered
            win32gui.InvalidateRect(self.hwnd, None, True)

    def window_above(self):
        """Is any visible window over this one, even one that lets clicks through?"""
        left, top, right, bottom = self.place
        hwnd = self.hwnd
        while hwnd := _GetWindow(hwnd, win32con.GW_HWNDPREV):
            cloaked = wintypes.DWORD(0)     # Windows' word for open but not drawn
            _DwmGetWindowAttribute(hwnd, DWMWA_CLOAKED, ctypes.byref(cloaked), 4)
            try:
                if (not win32gui.IsWindowVisible(hwnd) or win32gui.IsIconic(hwnd)
                        or cloaked.value):
                    continue
                a, b, c, d = win32gui.GetWindowRect(hwnd)
            except win32gui.error:
                continue                    # it closed just now
            if max(a, left) < min(c, right) and max(b, top) < min(d, bottom):
                return True
        return False

    def in_full_view(self):
        """Is the whole window where REX put it, with no other window over it?"""
        if not win32gui.IsWindowVisible(self.hwnd) or win32gui.IsIconic(self.hwnd):
            return False
        left, top, right, bottom = box = win32gui.GetWindowRect(self.hwnd)
        if box != self.place or self.window_above():
            return False
        spots = [(left + (right - left) * i // 10, top + (bottom - top) * j // 10)
                 for i in range(1, 10) for j in range(1, 10)]
        return all(win32gui.WindowFromPoint(spot) == self.hwnd for spot in spots)

    def how(self):
        """How to answer, at this window's level."""
        if self.typed.level == 2:
            return ("To allow this one change, press Y or click Yes.\n"
                    "Press N or Esc, click No, close the window or press any other key to say"
                    " no.")
        return (f"To allow this one change, type {self.typed.code} and press Enter.\n"
                "Press Esc, close the window or type anything else to say no.")

    def draw(self, dc, only_measure=False):
        """Paint from this process's memory. There is no text that a message could replace."""
        margin = round(20 * self.scale)
        y, right = margin, self.width - margin
        left_time = max(0, SECONDS - int(time.monotonic() - self.start))
        flags = win32con.DT_WORDBREAK | win32con.DT_EDITCONTROL | win32con.DT_NOPREFIX
        if not only_measure:    # dark text on light, whatever the theme's background
            win32gui.FillRect(dc, (0, 0, self.width, 0x7FFF),
                              win32gui.GetStockObject(win32con.WHITE_BRUSH))
        win32gui.SetBkMode(dc, win32con.TRANSPARENT)
        for text, font, color in (
                ("REX wants to make this change:", 0, 0x404040),
                (self.change, 1, 0x000000),
                (self.warning, 1, 0x0000C0),
                (self.how(), 0, 0x404040),
                (BUTTONS if self.typed.level == 2 else "", 0, 0),
                ("Another window is over this one, so your keys don't count." if self.covered
                 else self.note or (f"You typed: {self.typed.text.lower()}"
                                    if self.typed.level == 3 else "Waiting for your answer."),
                 1, 0x000000),
                (f"Time left: {left_time // 60}:{left_time % 60:02}. No answer means no.", 0,
                 0x404040)):
            if text is BUTTONS:
                y = self._buttons(dc, y, margin, only_measure)
                continue
            if not text:
                continue
            win32gui.SelectObject(dc, self.fonts[font])
            win32gui.SetTextColor(dc, color)
            _, box = win32gui.DrawText(dc, text, -1, (margin, y, right, y),
                                       flags | win32con.DT_CALCRECT)
            if box[2] > right:
                raise ValueError("the change does not fit in the window, so REX can't ask")
            if not only_measure:
                win32gui.DrawText(dc, text, -1, (margin, y, right, box[3]), flags)
            y = box[3] + round(14 * self.scale)
        return y + margin

    def _buttons(self, dc, y, left, only_measure):
        """Draw Yes and No, the one under the pointer lit, remember where they are, and
        return where the next line goes."""
        width, height, gap = (round(size * self.scale) for size in (120, 40, 16))
        self.yes_box = (left, y, left + width, y + height)
        self.no_box = (left + width + gap, y, left + 2 * width + gap, y + height)
        if not only_measure:
            win32gui.SelectObject(dc, self.fonts[1])
            win32gui.SetTextColor(dc, 0x000000)
            lit = win32gui.CreateSolidBrush(LIT)
            before = win32gui.SelectObject(dc, win32gui.GetStockObject(win32con.WHITE_BRUSH))
            try:
                for name, box, label in (("yes", self.yes_box, "Yes"),
                                         ("no", self.no_box, "No")):
                    win32gui.SelectObject(dc, lit if name == self.hover else
                                          win32gui.GetStockObject(win32con.WHITE_BRUSH))
                    win32gui.Rectangle(dc, *box)
                    win32gui.DrawText(dc, label, -1, box,
                                      win32con.DT_CENTER | win32con.DT_VCENTER
                                      | win32con.DT_SINGLELINE | win32con.DT_NOPREFIX)
            finally:
                win32gui.SelectObject(dc, before)
                win32gui.DeleteObject(lit)
        return y + height + round(14 * self.scale)


def ask(lines, tested, level=3):
    """Show exactly what will change and wait. True only if the yes of this level (the code,
    or Y or a click on Yes) comes from a keyboard or mouse.

    Every other ending raises NoAnswer, which says why it was a no.
    """
    if level not in (2, 3):
        raise ValueError("only levels 2 and 3 have a window")
    with only_one("REX approval window"):
        window = _Window(lines, tested, level)
        if window.run():
            return True
        raise NoAnswer(f"{window.typed.reason}, so I changed nothing")


@contextmanager
def only_one(name):
    """Two windows at once could make you say yes to the wrong one."""
    lock = win32event.CreateMutex(None, False, f"Local\\{name}")
    try:
        if win32api.GetLastError() == winerror.ERROR_ALREADY_EXISTS:
            raise RuntimeError("REX is already asking about or making another change. Finish"
                               " that first")
        yield
    finally:
        win32api.CloseHandle(lock)


def main():
    if sys.argv[1:] not in ([], ["quick"]):
        sys.exit(__doc__)
    quick = sys.argv[1:] == ["quick"]
    with only_one("REX approval window"):
        window = _Window(["Nothing. This is only a try-out of the window.",
                          r"File: C:\made up\example.txt"], tested=False, level=2 if quick else 3)
        yes = window.run()
    if yes:
        print(("That was a yes." if quick else "That was the right code.")
              + " This try-out changes nothing.")
    else:
        print(f"{window.typed.reason}, so I changed nothing.")
    if quick:
        print(window.tally())


if __name__ == "__main__":
    sys.exit(main())
