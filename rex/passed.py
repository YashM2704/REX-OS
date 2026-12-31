"""Which capabilities passed their test on this computer, with exactly the code of today.

A failed change saves only fixed words as its reason, never the error's own text: that can hold
the setting from before, and the old state is kept in memory only.
"""
import hashlib
import importlib.metadata
import os
import re
import sys
import winreg
from datetime import datetime
from pathlib import Path

import win32api

DATABASE = Path(__file__).resolve().parent.parent / "knowledge" / "rex.db"
STOPPED = "the change did not finish"     # saved before a change, in case REX stops inside it
FAILED = "it failed after the yes"        # then the kind of error, such as (OSError)


def pywin32_version():
    """From the folder that win32api is loaded from. rex.sandbox checks when it is imported
    that this is Python's own site-packages, which a Python started with -I finds too. Not the
    first pywin32 record on this process's path: that may be an old one elsewhere."""
    folder = os.path.dirname(os.path.dirname(win32api.__file__))
    found = [found.version
             for found in importlib.metadata.distributions(name="pywin32", path=[folder])]
    if len(found) != 1 or not found[0]:
        raise importlib.metadata.PackageNotFoundError(
            f"pywin32 needs one record with a version in {folder}, and has {found}")
    return found[0]


def windows_version():
    """The full version. The last number (UBR) goes up with every monthly update."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        return f"{sys.getwindowsversion()[:3]} {winreg.QueryValueEx(key, 'UBR')[0]}"


def fingerprint(folder=Path(__file__).parent):
    """All of REX's code, not only one capability's file, because they use each other."""
    digest = hashlib.sha256(
        f"{sys.version} | {windows_version()} | pywin32 {pywin32_version()}".encode())
    for path in sorted(Path(folder).glob("*.py")):
        code = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f"{path.name} {len(code)} ".encode() + code)
    return digest.hexdigest()


def record(db, name, code, reason):
    """Save a pass (reason None) or a failure."""
    with db:
        db.execute("INSERT OR REPLACE INTO test_result VALUES (?, ?, ?, ?, ?)", (
            name, code, reason is None, reason, datetime.now().isoformat(" ", "seconds")))


def saved(db, name):
    """The saved result as it is, to put it back with restore()."""
    return db.execute("SELECT * FROM test_result WHERE capability = ?", (name,)).fetchone()


def failed(kind):
    """The reason saved for a change that failed after the yes, with this kind of error."""
    return f"{FAILED} ({kind})"


def fixed(reason):
    """Is this one of the reasons that a change saves now, with no setting in it?"""
    return reason == STOPPED or re.fullmatch(re.escape(FAILED) + r"( \(\w+\))?", reason)


def clean(db, names):
    """An older REX saved the error's text as the reason of a failed change, and it could hold
    the setting from before. These changes keep only fixed words. Writes only if one did not."""
    old = [(name, reason) for name, reason in db.execute(
        "SELECT capability, reason FROM test_result WHERE NOT passed AND reason IS NOT NULL")
        if name in names and not fixed(reason)]
    if old:     # only the row that was read: another REX may have saved a new one since
        with db:
            db.executemany("UPDATE test_result SET reason = ? WHERE capability = ?"
                           " AND NOT passed AND reason = ?",
                           [(FAILED, name, reason) for name, reason in old])


def restore(db, name, row):
    """Put back a saved result, with only fixed words in a failure's reason."""
    if row and not row[2] and row[3] is not None and not fixed(row[3]):
        row = (*row[:3], FAILED, *row[4:])
    with db:
        db.execute("DELETE FROM test_result WHERE capability = ?", (name,))
        if row:
            db.execute("INSERT INTO test_result VALUES (?, ?, ?, ?, ?)", row)


def has_passed(db, name, code=None):
    """True only if this capability passed with exactly this code (by default, REX's now)."""
    return db.execute("SELECT 1 FROM test_result WHERE capability = ? AND fingerprint = ?"
                      " AND passed = 1", (name, code or fingerprint())).fetchone() is not None
