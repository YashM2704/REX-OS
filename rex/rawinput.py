"""Raw Input: key presses and clicks as Windows reads them from a keyboard, mouse or touchpad.

REX asks Windows for Raw Input only for its own window, and only while that window is in front
(there is no "background" flag). So REX never sees keys or clicks meant for other programs.

Each record names the device it came from. A key or click that a program sends (SendInput)
names no device, and a message that a program posts to a window is no Raw Input at all. So a
record from a device that Windows lists was made by a person, unless a driver imitates a
device. A touchpad's records may name no device too; then its clicks don't count, like a
program's. On a laptop measured on 30 December 2026, the touchpad's taps and presses gave no
click that names a device, so none of them counted; the external mouse's clicks did. Nothing
here is saved.
"""
import ctypes
from ctypes import wintypes

RID_INPUT = 0x10000003
WM_INPUT = 0x00FF               # the message that brings a window a Raw Input record
MOUSE, KEYBOARD = 0, 1          # Raw Input's kinds of device
USAGE = {MOUSE: 2, KEYBOARD: 6}     # in the generic desktop page (1)
REMOVE = 0x00000001
LEFT_DOWN, LEFT_UP = 0x0001, 0x0002     # what the left button did
RIGHT_DOWN, RIGHT_UP = 0x0004, 0x0008
LEFT, RIGHT = "left", "right"     # which physical button is the main one
SM_SWAPBUTTON = 23

_user32 = ctypes.WinDLL("user32", use_last_error=True)


class _Device(ctypes.Structure):
    _fields_ = [("page", wintypes.USHORT), ("usage", wintypes.USHORT),
                ("flags", wintypes.DWORD), ("hwnd", wintypes.HWND)]


_HEAD = [("type", wintypes.DWORD), ("size", wintypes.DWORD), ("device", wintypes.HANDLE),
         ("wparam", wintypes.WPARAM)]


class _RawKey(ctypes.Structure):
    _fields_ = [*_HEAD, ("scan", wintypes.USHORT), ("flags", wintypes.USHORT),
                ("reserved", wintypes.USHORT), ("key", wintypes.USHORT),
                ("message", wintypes.UINT), ("extra", wintypes.ULONG)]


class _RawMouse(ctypes.Structure):
    # Windows puts the button flags after a gap, at the start of a 4-byte union.
    _fields_ = [*_HEAD, ("flags", wintypes.USHORT), ("gap", wintypes.USHORT),
                ("buttons", wintypes.USHORT), ("wheel", wintypes.USHORT),
                ("raw_buttons", wintypes.ULONG), ("x", wintypes.LONG), ("y", wintypes.LONG),
                ("extra", wintypes.ULONG)]


class _Listed(ctypes.Structure):
    _fields_ = [("device", wintypes.HANDLE), ("type", wintypes.DWORD)]


HEADER = _RawKey.scan.offset
_SIZE = max(ctypes.sizeof(_RawKey), ctypes.sizeof(_RawMouse))
_user32.GetRawInputData.argtypes = [wintypes.LPARAM, wintypes.UINT, wintypes.LPVOID,
                                    ctypes.POINTER(wintypes.UINT), wintypes.UINT]
_user32.GetRawInputData.restype = wintypes.UINT
_user32.GetRawInputDeviceList.argtypes = [wintypes.LPVOID, ctypes.POINTER(wintypes.UINT),
                                          wintypes.UINT]
_user32.GetRawInputDeviceList.restype = wintypes.UINT
_user32.RegisterRawInputDevices.argtypes = [ctypes.POINTER(_Device), wintypes.UINT,
                                            wintypes.UINT]
_GetSystemMetrics = _user32.GetSystemMetrics
_user32.GetMessageTime.restype = wintypes.LONG
_GetTickCount = ctypes.WinDLL("kernel32").GetTickCount
_GetTickCount.restype = wintypes.DWORD


def waited():
    """How long the message handled now waited, in seconds, from when Windows made it. Both
    clocks are milliseconds that start again after 49.7 days, so only their difference counts."""
    return ((_GetTickCount() - _user32.GetMessageTime()) & 0xFFFFFFFF) / 1000


def _swapped():
    """Has the user swapped the mouse buttons in Windows' settings? Raw Input does not."""
    return bool(_GetSystemMetrics(SM_SWAPBUTTON))


def devices(kind):
    """The devices of this kind that Windows says are connected now."""
    count = wintypes.UINT(0)
    size = ctypes.sizeof(_Listed)
    _user32.GetRawInputDeviceList(None, ctypes.byref(count), size)
    listed = (_Listed * (count.value + 8))()
    count = wintypes.UINT(len(listed))
    found = _user32.GetRawInputDeviceList(listed, ctypes.byref(count), size)
    if found == 0xFFFFFFFF:
        return set()
    return {d.device for d in listed[:found] if d.type == kind and d.device}


def keyboards():
    return devices(KEYBOARD)


def mice():
    return devices(MOUSE)


def _read(lparam, kind, record):
    buffer = (ctypes.c_byte * _SIZE)()
    size = wintypes.UINT(_SIZE)
    got = _user32.GetRawInputData(lparam, RID_INPUT, buffer, ctypes.byref(size), HEADER)
    if got == 0xFFFFFFFF or got < HEADER:
        return None
    raw = record.from_buffer(buffer)
    return raw if raw.type == kind and got >= ctypes.sizeof(record) else None


def read_key(lparam):
    """Return (keyboard or None, key code, is it going down), or None if it is no key."""
    raw = _read(lparam, KEYBOARD, _RawKey)
    return None if raw is None else (raw.device, raw.key, not raw.flags & 1)


def read_mouse(lparam):
    """Return (mouse or None, main button went down, main button went up, which button is the
    main one: LEFT or RIGHT), or None if this is no mouse record. Both are False when it only
    moved. The main button is the left one, unless Windows' settings swap them. A click needs
    the same button to go down and come up, in case the settings change in between."""
    raw = _read(lparam, MOUSE, _RawMouse)
    if raw is None:
        return None
    swapped = _swapped()
    down, up = (RIGHT_DOWN, RIGHT_UP) if swapped else (LEFT_DOWN, LEFT_UP)
    return (raw.device, bool(raw.buttons & down), bool(raw.buttons & up),
            RIGHT if swapped else LEFT)


def listen(hwnd, kinds, on):
    """Ask for Raw Input of these kinds for this window, or stop it. Windows then sends it only
    while this window is in front."""
    wanted = (_Device * len(kinds))(*(_Device(1, USAGE[kind], 0 if on else REMOVE,
                                              hwnd if on else None) for kind in kinds))
    return bool(_user32.RegisterRawInputDevices(wanted, len(kinds), ctypes.sizeof(_Device)))
