"""Save a small text file on the Desktop, then open it in Notepad.

It can never replace a file: Windows itself refuses to create one that exists already.

Run:  python -m rex.note "NAME.txt" "TEXT"
"""
import os
import subprocess
import sys
import time
from pathlib import PureWindowsPath

import win32gui

from rex import files
from rex.files import Change, NoAnswer

SECONDS = 10        # how long to look for Notepad's window


def check_name(name):
    """A plain file name that ends in .txt, with nothing that Windows treats specially."""
    stem = name[:-4]
    if (not name.lower().endswith(".txt") or not stem or stem != stem.strip(" .")
            or any(c in '<>:"/\\|?*' or not c.isprintable() for c in name)
            or PureWindowsPath(name).is_reserved()):
        raise NoAnswer("The name must be a plain file name that ends in .txt")


def desktop_note(db, task_input, report):
    name, text = task_input["name"], task_input["text"]
    check_name(name)
    if not text:
        raise NoAnswer("There is no text to save")
    data = text.encode("utf-8")
    path = os.path.join(files.known_folder("Desktop"), name)
    exists = NoAnswer(f"{path} already exists, so I changed nothing")
    if os.path.lexists(path):
        raise exists

    def create():
        try:
            file = open(path, "xb")     # x: fail if the file exists. Nothing is ever replaced
        except FileExistsError:
            raise exists
        with file:
            file.write(data)
            file.flush()
            os.fsync(file.fileno())
        with open(path, "rb") as file:
            if file.read() != data:
                raise OSError("the file does not hold what I wrote")
        return {"path": path, "bytes": len(data)}

    return Change((f"Create a new text file on the Desktop: {name}",
                   f"It will hold exactly this text ({len(data)} bytes): {text}"),
                  create, (path,), notepad=True)


def notepad_path():
    """Notepad in the Windows folder. No search, and not the program set for .txt files."""
    path = os.path.join(files.known_folder("Windows"), "notepad.exe")
    if not os.path.isfile(path):
        raise NoAnswer("Notepad is not in the Windows folder, so I changed nothing")
    return path


def _windows_showing(name):
    """Notepad windows titled "NAME.txt - ..." or "NAME - ...". The titles are not kept."""
    found = set()
    starts = (f"{name} - ", f"{name[:-4]} - ")  # Windows can hide the .txt

    def check(hwnd, _):
        if (win32gui.IsWindowVisible(hwnd) and win32gui.GetClassName(hwnd) == "Notepad"
                and win32gui.GetWindowText(hwnd).lstrip("*").startswith(starts)):
            found.add(hwnd)
    try:
        win32gui.EnumWindows(check, None)
    except win32gui.error:
        pass  # a window closed just now
    return found


def open_in_notepad(notepad, path):
    """Start Notepad and look for its window, but never touch it. Return what happened."""
    name = os.path.basename(path)
    before = _windows_showing(name)
    try:
        process = subprocess.Popen([notepad, path], cwd=os.path.dirname(notepad))
    except OSError as error:
        return f"Notepad did not open: {error}. The file is saved."
    end = time.monotonic() + SECONDS
    while time.monotonic() < end:
        if _windows_showing(name) - before:
            return "Notepad started, and a new window has this file's name in its title."
        if process.poll():
            return f"Notepad did not open: it stopped with exit code {process.returncode}." \
                   " The file is saved."
        time.sleep(0.2)
    if before:
        return ("I started Notepad. A window with this name was open already, so I can't tell"
                " whether the new file opened too. The file is saved.")
    return "I started Notepad, but I did not see a window with this file. The file is saved."


def main():
    from rex import store, worker  # here, because the worker itself imports this file

    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if len(sys.argv) != 3:
        sys.exit(__doc__)
    store.connect().close()  # makes sure the database exists; nothing about files goes in
    task = {"name": sys.argv[1], "text": sys.argv[2]}
    for status in worker.statuses(worker.start("desktop_note", task, store.DATABASE)):
        if status["status"] == "waiting":
            print("REX is asking you in its own window.")
    if status["status"] != "done":
        sys.exit(status["reason"])
    r = status["result"]
    print(f"Saved: {r['path']}\nRead back: {r['bytes']} bytes, all correct.\n{r['notepad']}")


if __name__ == "__main__":
    main()
