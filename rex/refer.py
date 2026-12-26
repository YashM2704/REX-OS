"""Work out which file the user means by "this file". Never guess.

Order: the focused window, then the File Explorer selection, then ask.

Only a source that gives a full path can answer: the Explorer selection, or the program
itself. A file name in a window title is a hint. It can turn an answer into a question,
but it can never be the answer. Like look.py, this keeps no history.

Run:  python -m rex.refer --wait 5     switch to another window within 5 seconds
"""
import ctypes
import os
import re
import sys
import time
from dataclasses import dataclass

import pythoncom
import win32gui
from win32com.client import Dispatch

from rex import look

FOLDER_SELECTED = "A folder is selected, not a file. Do you mean this folder?"
OBJID_NATIVEOM = 0xFFFFFFF0  # "give me the program's own object for this window"

# program: (class of the inner window that holds the document, how to reach the document)
OFFICE = {
    "winword.exe": ("_WwG", lambda window: window.Document),
    "excel.exe": ("EXCEL7", lambda window: window.Parent),
    "powerpnt.exe": ("mdiClass", lambda window: window.Presentation),
}


@dataclass(frozen=True)
class Answer:
    path: str
    source: str


@dataclass(frozen=True)
class Ask:
    question: str
    options: tuple = ()  # full paths the user can pick from


def _native_object(hwnd):
    pointer = ctypes.c_void_p()
    iid = (ctypes.c_byte * 16).from_buffer_copy(bytes(pythoncom.IID_IDispatch))
    result = ctypes.windll.oleacc.AccessibleObjectFromWindow(
        ctypes.c_void_p(hwnd), ctypes.c_ulong(OBJID_NATIVEOM), iid, ctypes.byref(pointer))
    if result != 0 or not pointer:
        return None
    try:
        return Dispatch(pythoncom.ObjectFromAddress(pointer.value, pythoncom.IID_IDispatch))
    finally:  # ObjectFromAddress took its own reference, so give this one back
        table = ctypes.cast(pointer, ctypes.POINTER(ctypes.POINTER(ctypes.c_void_p)))
        ctypes.WINFUNCTYPE(ctypes.c_ulong, ctypes.c_void_p)(table[0][2])(pointer)


def office_document(window):
    """What Office says is open in exactly this window. "" if it does not say."""
    inner_class, get_document = OFFICE[os.path.basename(window.program).lower()]
    inner = []
    try:
        win32gui.EnumChildWindows(window.hwnd, lambda h, _: inner.append(h), None)
    except win32gui.error:
        return ""
    for hwnd in inner:
        try:
            if win32gui.GetClassName(hwnd) == inner_class:
                native = _native_object(hwnd)
                if native is not None:
                    return get_document(native).FullName
        except (pythoncom.com_error, win32gui.error, AttributeError):
            continue  # this pane has no document, or a dialog is open in the program
    return ""


def name_in_title(title):
    """A file name that a window title seems to show, or "". Only ever a hint."""
    for part in re.split(r"\s+[-–—|]\s+", title):
        part = part.strip(" *●•")
        if re.fullmatch(r'[^\\/:*?"<>|]+\.[A-Za-z][A-Za-z0-9]{0,4}', part):
            return part
    return ""


def this_file(now, tabs, ask_office=office_document):
    """Return an Answer or an Ask, from look.window() and look.explorer_tabs()."""
    program = os.path.basename(now.program).lower() if now else ""

    if program in OFFICE:
        path = ask_office(now)
        if os.path.isabs(path) and os.path.isfile(path):
            return Answer(path, "the program in the focused window")
        if path.lower().startswith("http"):
            return Ask(f"This document is online, at {path}. Which file on this computer?")
        if path:
            return Ask(f"{path} has no file on this computer. Save it first, or name a file.")
        return Ask("The program did not tell me which document is open. Which file do you mean?")

    chosen = [t for t in tabs if t.is_showing and t.selected]
    # A focused Explorer window wins. Old selections in windows behind it do not count.
    chosen = [t for t in chosen if now and t.hwnd == now.hwnd] or chosen
    options = tuple(path for t in chosen for path in t.selected)
    if len(chosen) > 1:
        return Ask("More than one File Explorer window has a selection. Which file?", options)
    if len(options) > 1:
        return Ask(f"You have {len(options)} items selected. Which one?", options)

    hint = name_in_title(now.title) if now and program != "explorer.exe" else ""
    if not options:
        if hint:
            return Ask(f"The window title says {hint}. Is that the file? If so, where is it?")
        return Ask("Which file do you mean? Nothing is selected in File Explorer.")

    path = options[0]
    if program == "explorer.exe" and now.hwnd != chosen[0].hwnd:
        return Ask("Nothing I can read is selected in the focused window. Do you mean this one?",
                   options)
    if hint and hint.lower() != os.path.basename(path).lower():
        return Ask(f"The window title says {hint}, but File Explorer has another file selected."
                   " Which one?", options)
    if win32gui.IsIconic(chosen[0].hwnd):
        return Ask("The selection is in a minimised window. Do you mean this one?", options)
    if os.path.isdir(path):
        return Ask(FOLDER_SELECTED, options)
    if not (os.path.isabs(path) and os.path.isfile(path)):
        return Ask("The selected item is not a normal file on this computer. Which file?")
    return Answer(path, "the File Explorer selection")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if "--wait" in sys.argv:
        time.sleep(float(sys.argv[sys.argv.index("--wait") + 1]))
    result = this_file(look.window(), look.explorer_tabs())
    if isinstance(result, Answer):
        print(f"This file: {result.path}\nHow I know: {result.source}")
        return
    print(result.question)
    for number, path in enumerate(result.options, 1):
        print(f"  {number}. {path}")


if __name__ == "__main__":
    main()
