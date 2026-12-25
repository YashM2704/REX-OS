"""Perception: what the user is looking at right now. The mouse is never touched.

Everything is read live and returned to the caller. Nothing here is written to disk,
to the database or to a log. Keeping a history is an open decision (Appendix C, 1),
so do not add one here.

Run:  python -m rex.look             show what REX sees now
      python -m rex.look --wait 5    wait 5 seconds first, so you can switch window
"""
import ctypes
import os
import sys
import time
from ctypes import wintypes
from dataclasses import dataclass

import pythoncom
import win32api
import win32gui
import win32process
from win32com.client import Dispatch
from win32com.shell import shell

PROCESS_QUERY_LIMITED_INFORMATION = 0x1000

# Windows' own answer to "may a program interrupt now?" Only state 5 means yes.
# The meanings come from Microsoft's page on QUERY_USER_NOTIFICATION_STATE.
# Two things it does not report: a video in a normal window, and Do Not Disturb
# (tested: with Do Not Disturb on, Windows still answers 5).
INTERRUPT_STATES = {
    1: "the screen is locked or nobody is signed in",
    2: "a full-screen program is running",
    3: "a full-screen game is running",
    4: "presentation mode is on",
    5: "free to speak",
    6: "Windows is new here: first hour after a first sign-in, an upgrade or an install",
    7: "a Store app is running",
}

_kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
_kernel32.OpenProcess.restype = wintypes.HANDLE
_kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
_kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
_kernel32.QueryFullProcessImageNameW.argtypes = [
    wintypes.HANDLE, wintypes.DWORD, wintypes.LPWSTR, ctypes.POINTER(wintypes.DWORD)]


@dataclass(frozen=True)
class Window:
    hwnd: int       # the number Windows gives this window
    title: str
    pid: int        # the number of the process that owns it
    program: str    # full path of the program, "" if Windows refused to say


@dataclass(frozen=True)
class ExplorerTab:
    hwnd: int
    folder: str         # may be a Windows ID instead of a path, for places like This PC
    selected: tuple     # full paths of the selected items
    is_showing: bool    # False for a tab hidden behind another tab


def _program_path(pid):
    handle = _kernel32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not handle:
        return ""
    try:
        size = wintypes.DWORD(32768)
        path = ctypes.create_unicode_buffer(size.value)
        ok = _kernel32.QueryFullProcessImageNameW(handle, 0, path, ctypes.byref(size))
        return path.value if ok else ""
    finally:
        _kernel32.CloseHandle(handle)


def window(hwnd=None):
    """The focused window, or the one given. None if nothing has the focus."""
    hwnd = hwnd or win32gui.GetForegroundWindow()
    if not hwnd or not win32gui.IsWindow(hwnd):
        return None
    pid = win32process.GetWindowThreadProcessId(hwnd)[1]
    program = _program_path(pid)
    if os.path.basename(program).lower() == "applicationframehost.exe":
        # Store apps are drawn inside a Windows frame. The real app owns a window inside it.
        child = win32gui.FindWindowEx(hwnd, 0, "Windows.UI.Core.CoreWindow", None)
        if child:
            pid = win32process.GetWindowThreadProcessId(child)[1]
            program = _program_path(pid)
    return Window(hwnd, win32gui.GetWindowText(hwnd), pid, program)


def explorer_tabs():
    """Every open File Explorer tab, with its folder and selected items."""
    tabs = []
    for w in Dispatch("Shell.Application").Windows():
        try:
            hwnd, view = w.HWND, w.Document
            folder = view.Folder.Self.Path
            selected = tuple(item.Path for item in view.SelectedItems())
            # All tabs of one window share its hwnd. Windows keeps the visible tab first.
            browser = w._oleobj_.QueryInterface(pythoncom.IID_IServiceProvider).QueryService(
                shell.SID_STopLevelBrowser, shell.IID_IShellBrowser)
            showing = win32gui.FindWindowEx(hwnd, 0, "ShellTabWindowClass", None)
            tabs.append(ExplorerTab(hwnd, folder, selected, browser.GetWindow() == showing))
        except (pythoncom.com_error, win32gui.error, AttributeError):
            continue  # not a folder window, or it closed while we were reading it
    return tabs


def idle_seconds():
    """Seconds since the user last touched the keyboard or mouse."""
    # The Windows clock used here restarts from 0 every 49.7 days; the mask handles that.
    return ((win32api.GetTickCount() - win32api.GetLastInputInfo()) & 0xFFFFFFFF) / 1000


def interrupt_state():
    """Return (may REX speak now, the reason)."""
    state = ctypes.c_int()
    result = ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(state))
    if result != 0:
        return False, "Windows did not answer, so REX stays silent"
    return state.value == 5, INTERRUPT_STATES.get(state.value, f"unknown state {state.value}")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if "--wait" in sys.argv:
        time.sleep(float(sys.argv[sys.argv.index("--wait") + 1]))
    # Read everything first, so printing does not change what REX sees.
    now, tabs, idle, (may_speak, reason) = (
        window(), explorer_tabs(), idle_seconds(), interrupt_state())
    if now:
        print(f"Focused window  {now.title or '(no title)'}")
        print(f"Program         {now.program or '(Windows did not say)'}")
    else:
        print("Focused window  none")
    for tab in tabs:
        focus = "focused" if now and tab.is_showing and tab.hwnd == now.hwnd else (
            "showing" if tab.is_showing else "hidden tab")
        print(f"File Explorer   {tab.folder} ({focus}), {len(tab.selected)} selected")
        for path in tab.selected:
            print(f"                  {path}")
    print(f"Last input      {idle:.1f} seconds ago")
    print(f"May speak       {'yes' if may_speak else 'no'}: {reason}")


if __name__ == "__main__":
    main()
