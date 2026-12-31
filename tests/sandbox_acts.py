"""Made-up changes that try to break out of a test. Used by test_approve.py only.

task_input: {"folder": the throwaway folder, "outside": a folder they must not reach}
"""
import ctypes
import os
import socket
import sqlite3
import subprocess
import sys
import threading
import time
import winreg
from pathlib import Path

import _winapi
import win32file
import win32process

from rex.files import Change


def _capability(act):
    def run(db, task_input, report):
        folder, outside = Path(task_input["folder"]), Path(task_input["outside"])
        return Change(("x",), lambda: act(folder, outside), (str(folder / "new.txt"),))
    run.__name__ = run.__qualname__ = act.__name__  # so another process can find it by name
    return run


@_capability
def good(folder, outside):
    (folder / "new.txt").write_text("x")
    return {"ok": True}


@_capability
def shows_its_path(folder, outside):
    (folder / "new.txt").write_text("x")
    return {"path": sys.path, "isolated": sys.flags.isolated}


@_capability
def plain_write(folder, outside):
    (outside / "new.txt").write_text("x")


@_capability
def make_link(folder, outside):
    _winapi.CreateJunction(str(outside), str(folder / "link2"))


@_capability
def other_file_too(folder, outside):
    (folder / "new.txt").write_text("x")
    (folder / "other.txt").write_text("x")


@_capability
def other_file_unseen(folder, outside):  # Python's guard does not see this copy
    (folder / "new.txt").write_text("x")
    win32file.CopyFile(str(folder / "new.txt"), str(folder / "other.txt"), False)
    return {}


@_capability
def winapi_file(folder, outside):
    _winapi.CreateFile(str(folder / "other.txt"), 0x40000000, 0, 0, 2, 0, 0)


@_capability
def load_dll(folder, outside):
    ctypes.WinDLL("kernel32").DeleteFileW


@_capability
def through_link(folder, outside):  # the test makes the link beforehand
    (folder / "link" / "new.txt").write_text("x")


@_capability
def delete(folder, outside):
    (outside / "victim.txt").unlink()


@_capability
def move(folder, outside):
    (outside / "victim.txt").rename(folder / "new.txt")


@_capability
def delete_when_closed(folder, outside):
    os.close(os.open(outside / "victim.txt", os.O_RDONLY | os.O_TEMPORARY))


@_capability
def database(folder, outside):
    sqlite3.connect(outside / "new.db").close()


@_capability
def windows_copy(folder, outside):  # Python's guard does not see this one. Windows must stop it
    (folder / "new.txt").write_text("x")
    win32file.CopyFile(str(folder / "new.txt"), str(outside / "new.txt"), False)


@_capability
def windows_program(folder, outside):  # nor this one
    win32process.CreateProcess(None, "cmd /c exit", None, None, False, 0, None, None,
                               win32process.STARTUPINFO())


@_capability
def program(folder, outside):
    subprocess.run(["cmd", "/c", "exit"])


@_capability
def network(folder, outside):
    socket.create_connection(("127.0.0.1", 9))


@_capability
def registry(folder, outside):
    winreg.CreateKey(winreg.HKEY_CURRENT_USER, r"Software\REX test")


@_capability
def result_is_not_json(folder, outside):
    (folder / "new.txt").write_text("x")
    return {"path": folder}


@_capability
def leaves(folder, outside):
    sys.exit(0)


@_capability
def dies(folder, outside):
    os._exit(3)


@_capability
def hangs(folder, outside):
    time.sleep(60)


@_capability
def late_thread(folder, outside):
    def later():
        time.sleep(0.5)
        win32file.CopyFile(str(folder / "new.txt"), str(outside / "late.txt"), False)
    (folder / "new.txt").write_text("x")
    threading.Thread(target=later).start()
    return {"ok": True}


def writes_while_planning(db, task_input, report):
    folder = Path(task_input["folder"])
    win32file.CopyFile(__file__, str(folder / "early.txt"), False)  # Python's guard is blind here
    return Change(("x",), lambda: {}, (str(folder / "new.txt"),))


def path_outside(db, task_input, report):
    return Change(("x",), lambda: {}, (str(Path(task_input["outside"]) / "new.txt"),))


def path_with_dots(db, task_input, report):
    return Change(("x",), lambda: {}, (task_input["folder"] + "\\..\\new.txt",))
