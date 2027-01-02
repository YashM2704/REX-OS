"""The box where you type a request to REX. A keyboard shortcut opens it.

It runs only while you keep it running, and nothing here makes it start with Windows. Windows
tells REX about the shortcut only, and REX does not see keys meant for other programs.

While the box is open and in front, it also reads Raw Input for its own window (see RealKeys
below and rex/rawinput.py), to tell keys typed on a keyboard that Windows names from keys that
a program sent, and real clicks from clicks that a program made: a real click on a button goes
down and up with the pointer on that button, from a mouse that Windows names. A request counts
as typed only if every key of it, and the Enter that sent it, came from such a keyboard, and no
words were pasted or put in another way. Words from an input method (IME) count as not typed.

Every change is made by a worker, a separate process that takes only the job from this box,
and one word: whether the request was typed (for a button: typed, and the button pressed with
a real click). The worker uses that word only for a level 1 change (see rex/capabilities.py)
whose test went well with today's code: then it makes the change at once, with no window.
Every other change opens the approval window. After a level 1 change, the box offers Undo,
with the same checks. What Undo puts back is kept in memory only, until the box closes.

Your words are dropped when the box closes and never written anywhere, except text that you
ask REX to save in a file.

Run:  python -m rex.front       then press Ctrl+Alt+R in any program
      python -m rex.front keys  try the check of typed requests. It starts no job.
"""
import collections
import contextlib
import ctypes
import io
import os
import queue
import re
import sqlite3
import sys
import threading
import time
import tkinter as tk
from contextlib import closing
from ctypes import wintypes
from datetime import datetime

import win32con
import win32gui

from rex import (about, bluetooth, files, look, note, package, rawinput, recent, refer, router,
                 size, space, store, theme, update, worker)
from rex.capabilities import CAPABILITIES

SHORTCUT = "Ctrl+Alt+R", win32con.MOD_CONTROL | win32con.MOD_ALT, ord("R")
NO_REPEAT = 0x4000              # holding the keys down counts once
TAKEN = 1409                    # Windows' error code: another program has this shortcut
MOST_BUTTONS = router.BUTTONS
# The taskbar, Alt+Tab and the Start menu. They come to the front on the way back to the box.
SHELL = {"Shell_TrayWnd", "Shell_SecondaryTrayWnd", "XamlExplorerHostIslandWindow",
         "MultitaskingViewFrame", "TaskSwitcherWnd", "ForegroundStaging",
         "Windows.UI.Core.CoreWindow"}
ASKING = {2: "I am asking you in the approval window. Only Y pressed there, or a click on its"
             " Yes, is a yes.",
          3: "I am asking you in the approval window. Only the code that you type there is a"
             " yes."}
WAIT_FOR_CHANGE = ("A change is still waiting or running, so I stay open to tell you how it ends."
                   " To say no, use the approval window.")

SHOW = {"path_size": lambda r: about.show("size", r),
        "path_language": lambda r: about.show("language", r),
        "file_structure": lambda r: about.show("structure", r),
        "program_size": lambda r: size.show(r["name"], r),
        "recent_files": recent.show, "changed_files": recent.show, "largest_items": space.show,
        "desktop_note": note.show, "bluetooth_state": bluetooth.show,
        "bluetooth_set": bluetooth.show, "theme_state": theme.show, "theme_set": theme.show,
        "program_version": update.show, "program_update": update.show,
        "package_version": package.show, "package_install": package.show}


def need_64_bit(pointer_size):
    """The box puts its own procedure in front of Tk's with SetWindowLongPtrW, which 32-bit
    Windows does not have under that name. So say what is wrong, not that a name is missing."""
    if pointer_size != 8:
        raise ImportError("REX needs 64-bit Python, and this Python is 32-bit")


need_64_bit(ctypes.sizeof(ctypes.c_void_p))
_user32 = ctypes.WinDLL("user32", use_last_error=True)
_user32.RegisterHotKey.argtypes = [wintypes.HWND, ctypes.c_int, wintypes.UINT, wintypes.UINT]
_user32.GetMessageW.argtypes = [ctypes.POINTER(wintypes.MSG), wintypes.HWND, wintypes.UINT,
                                wintypes.UINT]
_user32.PeekMessageW.argtypes = [*_user32.GetMessageW.argtypes, wintypes.UINT]
_user32.PostThreadMessageW.argtypes = [wintypes.DWORD, wintypes.UINT, wintypes.WPARAM,
                                       wintypes.LPARAM]
_user32.SetWindowLongPtrW.restype = ctypes.c_void_p
_user32.SetWindowLongPtrW.argtypes = [wintypes.HWND, ctypes.c_int, ctypes.c_void_p]
_user32.CallWindowProcW.restype = ctypes.c_ssize_t
_user32.CallWindowProcW.argtypes = [ctypes.c_void_p, wintypes.HWND, wintypes.UINT,
                                    wintypes.WPARAM, wintypes.LPARAM]
_user32.GetMessagePos.restype = wintypes.DWORD
_WINDOW_PROCEDURE = ctypes.WINFUNCTYPE(ctypes.c_ssize_t, wintypes.HWND, wintypes.UINT,
                                       wintypes.WPARAM, wintypes.LPARAM)
_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.GetDriveTypeW.argtypes = [wintypes.LPCWSTR]
_kernel32.GetDriveTypeW.restype = wintypes.UINT
_kernel32.QueryDosDeviceW.argtypes = [wintypes.LPCWSTR, wintypes.LPWSTR, wintypes.DWORD]
_kernel32.QueryDosDeviceW.restype = wintypes.DWORD
DRIVE_UNKNOWN, DRIVE_REMOTE = 0, 4      # what GetDriveTypeW says
NAME_LINK = 0x20000000      # in a reparse tag: this entry stands for another name (a link)
MOST_LINKS = 63             # Windows too stops after 63 links in one path
KEY_FIRST, KEY_LAST = "REXKeyFirst", "REXKeyLast"   # the box's checks before and after Tk's
MATCH_SECONDS = 0.5     # a key's record comes just before Tk hears the key, never this long
GWLP_WNDPROC = -4
SHIFT, CONTROL = 0x1, 0x4       # in a Tk key's state
# A keypad digit or dot, as Tk names it with NumLock on, and as Raw Input may name it anyway.
KEYPAD = {0x60: 0x2D, 0x61: 0x23, 0x62: 0x28, 0x63: 0x22, 0x64: 0x25, 0x65: 0x0C, 0x66: 0x27,
          0x67: 0x24, 0x68: 0x26, 0x69: 0x21, 0x6E: 0x2E}
TYPED = "Typed: every key, and the Enter, came from a keyboard that Windows names."
NOT_TYPED = ("Not typed: a key came from no keyboard that Windows names, or words were pasted or"
             " put in another way.")
TRY_OUT = ("Type a request and press Enter. The box says only whether it was typed, and starts"
           " no job. Esc ends the try-out.")
FILE_SELECTED = "A file is selected, not a folder. Do you mean the folder that it is in?"
IN_ITS_FOLDER = " For a file, I offer the folder that it is in."


def _drive_type(root):
    """What kind of drive "D:\\" is, as Windows reports it."""
    return _kernel32.GetDriveTypeW(root)


def _device(drive):
    """What a drive letter ("D:") stands for: "\\Device\\HarddiskVolume3" for a disk, or
    "\\??\\C:\\folder" for a drive made with subst. "" if Windows does not say."""
    text = ctypes.create_unicode_buffer(1024)
    return text.value if _kernel32.QueryDosDeviceW(drive, text, len(text)) else ""


def _on_this_computer(path):
    """False for a network path, and for a drive that Windows says is a network drive (Z: mapped
    to \\\\server\\share). Looking at those would reach another computer."""
    drive = os.path.splitdrive(path)[0]
    return bool(drive) and drive[0] not in "\\/" and _drive_type(drive + "\\") not in (
        DRIVE_UNKNOWN, DRIVE_REMOTE)


def _here(path, links=None):
    """The same path with each link in it (a junction, a symbolic link, or a drive made with
    subst) replaced by where it points, or None if a part of it is on another computer, or REX can't tell. Each part is
    looked at alone with lstat, which does not follow a link, and a link's target is read from
    the link itself. So no link is followed before REX knows that it stays on this computer."""
    links = [0] if links is None else links
    path = os.path.normpath(path)
    if not _on_this_computer(path):
        return None
    drive, rest = os.path.splitdrive(path)
    parts = [part for part in rest.split(os.sep) if part]
    if any(":" in part or part.endswith((".", " ")) for part in parts):
        # "z:foo" would be read as drive Z:, and "foo.." as "foo" by some calls but not others
        return None
    if (device := _device(drive)).startswith("\\??\\"):
        # A drive made with subst stands for a folder, and the folder may hold a link. Windows
        # says it is a disk, so it is looked through like a link.
        links[0] += 1
        folder = device[4:]
        if links[0] > MOST_LINKS or not re.match(r"[a-zA-Z]:\\", folder):
            return None
        return _here(os.sep.join([folder.rstrip(os.sep), *parts]), links)
    here = drive + os.sep
    for i, part in enumerate(parts):
        here = here.rstrip(os.sep) + os.sep + part
        try:
            tag = os.lstat(files.long_path(here)).st_reparse_tag
        except (FileNotFoundError, NotADirectoryError):
            return os.sep.join([here, *parts[i + 1:]])     # not there, so there is no more link
        except (OSError, ValueError):
            return None         # REX may not read it, so it can't tell what is behind it
        if not tag & NAME_LINK:
            continue
        links[0] += 1
        if links[0] > MOST_LINKS:
            return None
        try:
            target = os.readlink(files.long_path(here))
        except (OSError, ValueError):       # ValueError: a link that Windows can't read, from WSL
            return None
        if target.startswith(("\\\\?\\", "\\??\\")):
            target = target[4:]
            if not re.match(r"[a-zA-Z]:\\", target):    # UNC\server\share, or Volume{...}
                return None
        here = _here(os.path.join(os.path.dirname(here), target), links)
        if here is None:
            return None
    return here


def _is_folder(path):
    """Is this a folder? None, without looking, if it is not on this computer."""
    here = _here(path)
    return None if here is None else os.path.isdir(files.long_path(here))


# What Undo will do, from the state that it puts back. So an Undo of an Undo says it plainly
# too. One for each level 1 change.
UNDO_SAYS = {
    "bluetooth_set": lambda task: f"Undo: turn Bluetooth {task['state']}",
    "theme_set": lambda task: (f"Undo: switch to {task['apps']} mode"
                               if task["apps"] == task["windows"] else
                               f"Undo: apps {task['apps']}, Windows {task['windows']}"),
}


def result_text(name, result, undo=True):
    """The same words that the terminal command prints. undo: whether the box offers Undo, so
    that the words may point to it."""
    with contextlib.redirect_stdout(io.StringIO()) as text:
        SHOW[name](result)
    press = "press Undo above, or " if undo else ""
    if name == "bluetooth_set":
        print_back = f"turn bluetooth {result['old'].lower()}"
    elif name == "theme_set" and result["old"]["apps"] == result["old"]["windows"]:
        print_back = f"switch to {result['old']['apps']} mode"
    elif name == "theme_set":
        old = result["old"]
        return (f"{text.getvalue()}Keep it, or put it back? Apps and Windows were different, so"
                f" to put it back, {press}use the terminal:\n"
                f"  python -m rex.theme {old['apps']} {old['windows']}")
    else:
        return text.getvalue().rstrip()
    return (f"{text.getvalue()}Keep it, or put it back? To put it back, {press}type:\n"
            f"  {print_back}")


def done_text(name, result, undo):
    """The result's words. If they can't be made, the job is done all the same: say that much,
    because for a change it means that the change was made and read back."""
    try:
        return result_text(name, result, undo)
    except Exception as error:      # Tk's own handler would say only that something went wrong
        return f"It is done, but I can't show its result ({type(error).__name__})."


class Look:
    """The look-ups for one request. hwnd: the last window you were in, other than the box."""
    def __init__(self, hwnd):
        self.hwnd, self.found = hwnd, None

    def today(self):
        return datetime.now()

    def folder(self, name):
        return files.known_folder(name)

    def exists(self, path):
        """Is this path there? Only for a path typed without quotation marks and more words.
        None, without looking, for a network path, for a drive that Windows says is a
        network drive (Z: mapped to \\\\server\\share), and for a path through a link that leads
        to another computer, so that typing one never reaches another computer. See _here."""
        here = _here(path)
        return None if here is None else os.path.exists(files.long_path(here))

    def programs(self, name):
        with closing(store.connect()) as db:
            if not db.execute("SELECT 1 FROM program").fetchone():
                raise router.Unsure("I have not scanned this computer yet, so I don't know its"
                                    " programs. Run: python -m rex.store")
            return size.find(db, name)

    def program_names(self):
        """Names for a spelling check. Opening the store normally can change its tables."""
        uri = store.database().as_uri() + "?mode=ro"
        with closing(sqlite3.connect(uri, uri=True)) as db:
            return db.execute("SELECT id, name FROM program WHERE NOT is_component"
                              " ORDER BY name, id").fetchall()

    def this(self, folder, only_folders=False):
        """What "this file" or "this folder" means. Read only when a request says it.
        only_folders: the job needs a folder, so a selected file stands for its folder."""
        if self.found is None:
            now = look.window(self.hwnd) if self.hwnd else None
            self.found = refer.this_file(now, look.explorer_tabs())
        if isinstance(self.found, refer.Ask):
            if folder and self.found.question == refer.FOLDER_SELECTED:
                return self.found.options[0]        # you said "folder", so that is answered
            options = self.found.options
            if only_folders:
                options = tuple(dict.fromkeys(path if _is_folder(path) is not False else
                                              os.path.dirname(path) for path in options))
            more = IN_ITS_FOLDER if options != self.found.options else ""
            raise router.Unsure(self.found.question + more, options)
        if only_folders:
            raise router.Unsure(FILE_SELECTED, (os.path.dirname(self.found.path),))
        if folder:
            raise router.Unsure("A file is selected, not a folder. Do you mean this file?",
                                (self.found.path,))
        return self.found.path


class Shortcut(threading.Thread):
    """Asks Windows for one shortcut and waits for it. on_press gets the window in front."""
    def __init__(self, on_press, shortcut=SHORTCUT):
        super().__init__(daemon=True)
        self.on_press, self.shortcut = on_press, shortcut
        self.error, self.ready = None, threading.Event()

    def begin(self):
        """Raise OSError if Windows does not give the shortcut."""
        self.start()
        self.ready.wait()
        if self.error:
            name = self.shortcut[0]
            raise OSError(f"Another program has the shortcut {name}. It may be REX itself, if you"
                          " started it twice" if self.error == TAKEN else
                          f"Windows did not give REX the shortcut {name} (error {self.error})")

    def run(self):
        name, keys, key = self.shortcut
        message = wintypes.MSG()
        _user32.PeekMessageW(ctypes.byref(message), None, 0, 0, 0)  # makes the message queue
        if not _user32.RegisterHotKey(None, 1, keys | NO_REPEAT, key):
            self.error = ctypes.get_last_error()
            self.ready.set()
            return
        self.ready.set()
        try:
            while _user32.GetMessageW(ctypes.byref(message), None, 0, 0) > 0:
                if message.message == win32con.WM_HOTKEY:
                    self.on_press(win32gui.GetForegroundWindow())
        finally:
            _user32.UnregisterHotKey(None, 1)

    def stop(self):
        if self.is_alive():
            _user32.PostThreadMessageW(self.native_id, win32con.WM_QUIT, 0, 0)
            self.join(5)


def _message_place():
    """Where the pointer was when the message handled now was made, on the screen."""
    both = _user32.GetMessagePos()
    return ctypes.c_short(both & 0xFFFF).value, ctypes.c_short(both >> 16).value


def _window_at(point):
    """The top window at this point on the screen, as Windows sees it now."""
    return win32gui.GetAncestor(win32gui.WindowFromPoint(point), win32con.GA_ROOT)


def screen_box(widget):
    """Where a widget is on the screen: left, top, right, bottom."""
    left, top = widget.winfo_rootx(), widget.winfo_rooty()
    return left, top, left + widget.winfo_width(), top + widget.winfo_height()


class RealKeys:
    """Which keys in the box came from a keyboard that Windows names.

    While the box is open, its window asks Windows for Raw Input. Windows sends it only while
    the box is in front: one record for each key, naming the keyboard that the key came from,
    just before Tk hears the key. A key that a program sent names no keyboard, and one that a
    program posted to the box has no record at all. Tk's window passes the records on to Tk
    through the procedure below. They stay in memory for about half a second: poll() drops
    older ones every 50 milliseconds, even when no key or click comes. They are never saved.
    """

    def __init__(self):
        self.records = collections.deque(maxlen=64)     # (when, keyboard, key)
        # (when it was made, mouse, down, up, which button, x, y on the screen)
        self.clicks = collections.deque(maxlen=16)
        self.focused = False    # do the box's words have the keyboard? Only then keys count
        self.since = 0.0        # when the buttons that are there now were put there
        self.hwnd = self.tk_procedure = None
        self.procedure = _WINDOW_PROCEDURE(self._message)   # kept: Windows calls it
        self.hook = ctypes.cast(self.procedure, ctypes.c_void_p).value

    def begin(self, hwnd):
        """Put this procedure in front of Tk's for the box's window, and ask for Raw Input. If
        either fails, no key matches, so no request counts as typed."""
        if hwnd == self.hwnd:
            return
        self.end()
        if self.hwnd is not None:   # Tk did not get its window back: never hook again
            return
        tk_procedure = _user32.SetWindowLongPtrW(hwnd, GWLP_WNDPROC, self.hook)
        if tk_procedure and tk_procedure != self.hook:  # never call itself as Tk's procedure
            self.hwnd, self.tk_procedure = hwnd, tk_procedure
            rawinput.listen(hwnd, (rawinput.KEYBOARD, rawinput.MOUSE), True)

    def end(self):
        """Stop the Raw Input, and give Tk its window back. If Windows refuses that, Tk's
        window still runs through this procedure, which then keeps what it needs for it."""
        if self.hwnd is None:
            return
        rawinput.listen(self.hwnd, (rawinput.KEYBOARD, rawinput.MOUSE), False)
        self.records.clear()
        self.clicks.clear()
        self.focused = False
        if win32gui.IsWindow(self.hwnd) and not _user32.SetWindowLongPtrW(
                self.hwnd, GWLP_WNDPROC, self.tk_procedure):
            return
        self.hwnd = self.tk_procedure = None

    def prune(self):
        """Drop the records that are too old to count."""
        now = time.monotonic()
        for records in (self.records, self.clicks):
            while records and now - records[0][0] > MATCH_SECONDS:
                records.popleft()

    def focus(self, on):
        """The box's words got the keyboard, or lost it to a button or another window. A key
        record is kept only while they have it, so a key typed elsewhere can't count for them."""
        self.focused = on
        if not on:
            self.records.clear()

    def _message(self, hwnd, message, wparam, lparam):
        if message == rawinput.WM_INPUT:
            with contextlib.suppress(Exception):    # a record that can't be read matches no key
                key = rawinput.read_key(lparam)
                mouse = None if key else rawinput.read_mouse(lparam)
                if key and key[2] and self.focused:
                    self.records.append((time.monotonic(), key[0], key[1]))
                elif mouse and (mouse[1] or mouse[2]):     # a move is no click
                    place = _message_place()
                    if _window_at(place) == self.hwnd:  # not a click on a window over the box
                        made = time.monotonic() - rawinput.waited()
                        self.clicks.append((made, *mouse, *place))
        elif message == win32con.WM_ACTIVATE and wparam & 0xFFFF == win32con.WA_INACTIVE:
            self.focus(False)               # another window is the active one now
            self.clicks.clear()
        return _user32.CallWindowProcW(self.tk_procedure, hwnd, message, wparam, lparam)

    def real(self, key):
        """Did this key, as Tk heard it, come from a keyboard that Windows names? Each record
        counts once. The records before its own are for keys that went elsewhere: dropped. A
        key with no record of its own leaves the others for the keys after it."""
        self.prune()
        for place, (_, keyboard, code) in enumerate(self.records):
            if code in (key, KEYPAD.get(key)):
                for _ in range(place + 1):
                    self.records.popleft()
                return keyboard in rawinput.keyboards()
        return False

    def click(self, down, box):
        """The mouse and button whose main button went down (or up) just now inside this box on
        the screen, if Windows names the mouse, else None. A record somewhere else, from a real
        click elsewhere, does not count here. Each record counts once."""
        self.prune()
        left, top, right, bottom = box
        for place, (made, mouse, went_down, went_up, button, x, y) in enumerate(self.clicks):
            if made <= self.since:  # made before the buttons that are there now. The
                continue            # clock moves in steps of about 16 ms: equal is before
            if (went_down if down else went_up) and left <= x < right and top <= y < bottom:
                for _ in range(place + 1):
                    self.clicks.popleft()
                return (mouse, button) if mouse and mouse in rawinput.mice() else None
        return None


class Box:
    def __init__(self, root, start=worker.start, make_look=Look):
        self.root, self.start, self.make_look = root, start, make_look
        self.events = queue.Queue()     # from the shortcut and from the worker's thread
        self.process = self.job = None
        self.last_window = 0            # its number, not its title. Dropped when the box closes
        self.number = 0                 # of the job that runs now. Older ones are ignored
        self.on_stop, self.timer = lambda: None, None
        self.keys = RealKeys()
        self.untyped = False    # was a key of the words in the box not real, or were words
                                # pasted or put in another way?
        self.key_real = False
        self.length = 0         # of the words, just before the key that Tk handles now
        self.typed = False      # the request sent last: was it typed?
        self.asked_typed = False    # the request that the buttons now are for: was it typed?
        # A real click on a button: (button, (mouse, which button)), then (button, when).
        self.pressed = self.clicked = None
        self.trying, self.sent = False, collections.Counter()   # the try-out, counts only
        root.title("REX")
        root.report_callback_exception = self.error
        root.protocol("WM_DELETE_WINDOW", self.close)
        root.bind("<Escape>", lambda _: self.close())
        tk.Label(root, text="What should I do? Press Enter to send, Esc to close.",
                 font=("Segoe UI", 10), anchor="w").pack(fill="x", padx=12, pady=(10, 2))
        self.entry = tk.Text(root, height=3, width=80, wrap="word", font=("Segoe UI", 12),
                             undo=False)
        self.entry.pack(fill="x", padx=12)
        self.entry.bind("<Return>", self.submit)    # Shift+Enter starts a new line
        self.entry.bind("<Shift-Return>", lambda _: None)
        tags = list(self.entry.bindtags())
        tags.insert(tags.index("Text") + 1, KEY_LAST)
        self.entry.bindtags((KEY_FIRST, *tags))     # every key goes through both checks
        root.bind_class(KEY_FIRST, "<KeyPress>", self.key_first)
        root.bind_class(KEY_LAST, "<KeyPress>", self.key_last)
        for paste in ("<<Paste>>", "<<PasteSelection>>", "<Insert>"):   # Insert puts in
            self.entry.bind(paste, self.pasted)                         # what is selected
        self.entry.bind("<Tab>", self.tab)
        self.entry.bind("<FocusIn>", self.focus_in)
        self.entry.bind("<FocusOut>", self.focus_out)
        self.buttons = tk.Frame(root)
        self.buttons.pack(fill="x", padx=12, pady=4)
        frame = tk.Frame(root)
        frame.pack(fill="both", expand=True, padx=12)
        bar = tk.Scrollbar(frame)
        bar.pack(side="right", fill="y")
        self.output = tk.Text(frame, height=16, width=80, wrap="word", font=("Consolas", 10),
                              state="disabled", yscrollcommand=bar.set)
        self.output.pack(fill="both", expand=True)
        bar.config(command=self.output.yview)
        tk.Button(root, text="Stop REX", command=self.stop).pack(anchor="e", padx=12, pady=8)
        root.withdraw()

    # --- what is on the screen

    def say(self, text):
        self.output.config(state="normal")
        self.output.delete("1.0", "end")
        self.output.insert("1.0", text)
        self.output.config(state="disabled")

    def say_more(self, line):
        """Add a line under what the box shows."""
        self.output.config(state="normal")
        self.output.insert("end", "\n" + line)
        self.output.see("end")
        self.output.config(state="disabled")

    def offer(self, jobs):
        try:
            for button in self.buttons.winfo_children():
                button.destroy()
            self.buttons.config(height=1)       # an empty frame does not shrink by itself
            for job in jobs:
                says = job.says if len(job.says) <= 300 else job.says[:300] + "..."
                button = tk.Button(self.buttons, text=says, anchor="w", justify="left",
                                   wraplength=640)
                button.config(command=lambda job=job, button=button: self.press(job, button))
                button.bind("<ButtonPress-1>", self.click_down)
                button.bind("<ButtonRelease-1>", self.click_up)
                button.pack(fill="x", pady=1)
            self.buttons.update_idletasks()     # the buttons are where they will be clicked
        except BaseException:
            for button in self.buttons.winfo_children():    # no half-made row of buttons
                button.destroy()
            raise
        finally:
            # A click, or a press, made before these buttons were there is not for them,
            # even if making them failed partway.
            self.keys.clicks.clear()
            self.keys.since = time.monotonic()
            self.pressed = self.clicked = None

    def click_down(self, event):
        mouse = self.keys.click(True, screen_box(event.widget))
        self.pressed, self.clicked = (event.widget, mouse) if mouse else None, None

    def click_up(self, event):
        """Before the button's command: was this a real click, down and up on this button, with
        the same button of the same mouse?"""
        mouse = self.keys.click(False, screen_box(event.widget))
        pressed, self.pressed = self.pressed, None
        if mouse and pressed == (event.widget, mouse):
            self.clicked = event.widget, time.monotonic()
            # Only for the command that Tk runs now, if you let go on the button. Not for a key
            # that presses it later.
            self.root.after_idle(self.forget_click)

    def forget_click(self):
        self.clicked = None

    def press(self, job, button):
        """A button was pressed: with a real click, or with a key, or by a program."""
        clicked, self.clicked = self.clicked, None
        real = (clicked is not None and clicked[0] is button
                and time.monotonic() - clicked[1] <= MATCH_SECONDS)
        self.run(job, typed=self.asked_typed and real)

    def lines(self, text):
        return f"I understood: {self.job.says}\n{text}"

    # --- opening and closing

    def open(self, hwnd):
        self.remember(hwnd)
        self.root.deiconify()
        self.root.lift()
        self.root.focus_force()
        self.entry.focus_set()
        self.root.update_idletasks()        # so Tk's own window exists
        self.keys.begin(self._own_window())

    def remember(self, hwnd):
        """The last window you were in. Only its number is kept, and only until the box closes."""
        try:
            if hwnd and hwnd != self._own_window() and win32gui.GetClassName(hwnd) not in SHELL:
                self.last_window = hwnd
        except win32gui.error:
            pass    # it closed just now

    def _own_window(self):
        return win32gui.GetAncestor(self.root.winfo_id(), win32con.GA_ROOT)

    def changing(self):
        return self.job is not None and CAPABILITIES[self.job.name].risk != "read"

    def close(self):
        """Drop your words and the answer. A job that only reads is stopped."""
        if self.changing():
            self.say(self.lines(WAIT_FOR_CHANGE))
            return False
        self.clear()
        self.last_window = 0
        self.keys.end()
        self.root.withdraw()
        return True

    def clear(self):
        """Drop your words and the answer, and stop a job that only reads. Not while a change
        is waiting or running: see changing()."""
        self.drop_job()
        self.entry.delete("1.0", "end")
        self.say("")
        self.offer(())

    def drop_job(self):
        """Stop a job that only reads, and don't show what it says after this."""
        if self.process and self.process.poll() is None:
            self.process.kill()     # REX started it, and it only reads
        self.number += 1
        self.process = self.job = None
        self.unlock()

    def stop(self):
        if self.close():
            self.on_stop()
            if self.timer:
                self.root.after_cancel(self.timer)
            self.root.update_idletasks()    # or Tk complains about work that it still had
            self.root.destroy()

    def error(self, kind, value, trace):
        """Say what kind of error it was. Its text could hold your words, so it is not shown."""
        if issubclass(kind, KeyboardInterrupt):
            self.stop()
            return
        self.say(f"Something went wrong inside REX: {kind.__name__}")
        # It may have stopped a check halfway: what it had found does not count.
        self.pressed = self.clicked = None
        self.key_real, self.untyped = False, True
        if not self.changing():
            self.drop_job()

    # --- one request

    def unlock(self):
        self.entry.config(state="normal")

    def key_first(self, event):
        """Before Tk handles a key in the box: was it real, and did anything else change the
        words since the last key? Untrusted until the check has worked: if it raises, Tk
        still goes on with the key."""
        self.key_real = False
        if self.entry.cget("state") != "normal":
            # A locked box takes no words, so no key matches. A real key still uses up its
            # record, or a program's key of the same code could get it after the unlock.
            self.keys.real(event.keycode)
            return
        untyped, self.untyped = self.untyped, True     # until the check has worked
        words = self.entry.get("1.0", "end-1c")
        # New words: nothing of the old ones is left.
        before = bool(words) and (untyped or self.entry.edit_modified())
        self.length = len(words)
        real = self.keys.real(event.keycode)
        self.key_real, self.untyped = real, before or not real

    def key_last(self, event):
        """After Tk handled a key: what it changed came from that key, unless it put in more
        than the key's own character."""
        if len(self.entry.get("1.0", "end-1c")) - self.length > len(event.char):
            self.untyped = True
        self.entry.edit_modified(False)

    def tab(self, event):
        """Tk's own Tab puts in a tab and then ends the checks of the key, so the box does both
        itself. Only for a plain Tab in a box you can type in: Shift+Tab, Ctrl+Tab and Tab in a
        locked box are Tk's, and change no words."""
        if event.state & (SHIFT | CONTROL) or self.entry.cget("state") != "normal":
            return None
        self.entry.tk.call("tk::TextInsert", self.entry, "\t")
        self.key_last(event)
        return "break"

    def pasted(self, event=None):
        self.untyped = True

    def focus_in(self, event=None):
        self.keys.focus(True)

    def focus_out(self, event=None):
        self.keys.focus(False)

    def tally(self):
        """For the try-out: counts only, never the words."""
        return (f"Requests sent: {sum(self.sent.values())}. Typed: {self.sent['typed']}."
                f" Not typed: {self.sent['not typed']}.")

    def submit(self, event=None):
        if self.entry.edit_modified():
            self.untyped = True
        # The Enter was checked first, and that check counts for this one sending only.
        self.typed = event is not None and self.key_real and not self.untyped
        self.key_real = False
        if self.trying:
            self.sent["typed" if self.typed else "not typed"] += 1
            self.say(TYPED if self.typed else NOT_TYPED)
            self.entry.delete("1.0", "end")
            return "break"
        if not self.job:
            self.asked_typed = self.typed
            self.offer(())
            # A new Look for each request, so "this file" is what is selected now.
            answer = router.route(self.entry.get("1.0", "end-1c"), self.make_look(self.last_window))
            if answer.why in ("password", "sign_in"):   # first, so no one sees it on the screen
                self.entry.delete("1.0", "end")
            if isinstance(answer, router.Job):
                self.run(answer, typed=self.typed)
            elif isinstance(answer, router.Guess):
                more = len(answer.jobs) - MOST_BUTTONS
                self.say(answer.question
                         + (f"\n\nThere are {more:,} more. For one of those, type its full path."
                            if more > 0 else "")
                         + ("\n\nPress a button above, or change your words."
                            if answer.jobs else ""))
                self.offer(answer.jobs[:MOST_BUTTONS])
            else:
                self.say(answer.reason)
        return "break"          # so Enter does not also start a new line

    def run(self, job, typed=False):
        """Start the worker. For a change, the worker asks you in the approval window, except
        for a level 1 change of a typed request (see the top of this file)."""
        if self.job:
            return
        self.offer(())
        self.number += 1
        store.connect().close()         # makes sure the database exists. Nothing goes in
        self.process = self.start(job.name, job.input, store.database(), typed)
        self.job = job
        self.entry.config(state="disabled")     # keys typed from now on go nowhere
        self.say(self.lines("Working..."))
        _user32.AllowSetForegroundWindow(self.process.pid)  # so the approval window can come up
        threading.Thread(target=_read, args=(self.events, self.process, self.number),
                         daemon=True).start()

    def poll(self):
        """Handle what the shortcut and the worker sent. Runs again every 50 milliseconds."""
        try:
            self.keys.prune()
            while not self.events.empty():
                number, event = self.events.get()
                if number is None:
                    self.open(event)
                elif number == self.number:
                    self.status(event)
            if self.root.winfo_viewable() and not self.job:
                self.remember(win32gui.GetForegroundWindow())   # you may come back from it
        finally:
            self.timer = self.root.after(50, self.poll)

    def status(self, status):
        kind = status["status"]
        if kind == "waiting":
            self.say(self.lines(ASKING[2 if status.get("level") == 2 else 3]))
        elif kind == "progress" and "message" in status:
            self.say_more(status["message"])
        elif kind == "progress" and "files" in status:
            self.say(self.lines(f"{status['files']:,} files read so far"))
        elif kind in worker.FINAL:
            job, self.job, self.process = self.job, None, None
            self.unlock()       # first, so an error below can't leave the box locked
            undo = None
            if kind == "done":
                undo = CAPABILITIES[job.name].undo      # level 1 only
                text = done_text(job.name, status["result"], undo is not None)
            elif kind == "no_answer":
                text = status["reason"]
            else:
                text = f"The job {kind}. {status['reason']}"
            self.say(f"I understood: {job.says}\n\n{text}")
            if undo:    # after the result, so nothing here can hide that the change was made
                try:
                    task = undo(status["result"])
                    self.offer((router.Job(job.name, task, UNDO_SAYS[job.name](task)),))
                except Exception as error:      # Tk's own handler would replace the result
                    text = done_text(job.name, status["result"], False)     # no "press Undo"
                    self.say(f"I understood: {job.says}\n\n{text}\n"
                             f"Undo can't be offered ({type(error).__name__})")


def _read(events, process, number):
    """Pass on what the worker says. Not a method of the box: a thread that held the box's last
    use would free Tk in that thread, and Tcl stops the whole program when that happens."""
    try:
        for status in worker.statuses(process):
            events.put((number, status))
    except Exception as error:      # its text could hold your words
        events.put((number, {"status": "failed", "reason": type(error).__name__}))


def main():
    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # sharp text on a scaled screen
    threading.excepthook = lambda args: print(f"Error in REX: {args.exc_type.__name__}")
    root = tk.Tk()
    box = Box(root)
    if sys.argv[1:] == ["keys"]:
        box.trying = True
        root.protocol("WM_DELETE_WINDOW", box.stop)
        root.bind("<Escape>", lambda _: box.stop())
        print(TRY_OUT)
        box.poll()
        box.open(0)
        try:
            root.mainloop()
        finally:
            print(box.tally())
        return
    events = box.events     # the shortcut's thread holds this, not the box: see _read
    shortcut = Shortcut(lambda hwnd: events.put((None, hwnd)))
    try:
        shortcut.begin()
    except OSError as error:
        root.destroy()
        sys.exit(str(error))
    box.on_stop = shortcut.stop
    print(f"REX is running. Press {SHORTCUT[0]} to open the box. To stop: the button in the box.")
    box.poll()
    try:
        root.mainloop()
    finally:
        shortcut.stop()


if __name__ == "__main__":
    main()
