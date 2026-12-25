"""Which capabilities passed their test on this computer, with exactly the code of today."""
import hashlib
import sys
import winreg
from datetime import datetime
from importlib.metadata import version
from pathlib import Path


def windows_version():
    """The full version. The last number (UBR) goes up with every monthly update."""
    with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE,
                        r"SOFTWARE\Microsoft\Windows NT\CurrentVersion") as key:
        return f"{sys.getwindowsversion()[:3]} {winreg.QueryValueEx(key, 'UBR')[0]}"


def fingerprint(folder=Path(__file__).parent):
    """All of REX's code, not only one capability's file, because they use each other."""
    digest = hashlib.sha256(
        f"{sys.version} | {windows_version()} | pywin32 {version('pywin32')}".encode())
    for path in sorted(Path(folder).glob("*.py")):
        code = path.read_bytes().replace(b"\r\n", b"\n")
        digest.update(f"{path.name} {len(code)} ".encode() + code)
    return digest.hexdigest()


def record(db, name, code, reason):
    """Save a pass (reason None) or a failure."""
    with db:
        db.execute("INSERT OR REPLACE INTO test_result VALUES (?, ?, ?, ?, ?)", (
            name, code, reason is None, reason, datetime.now().isoformat(" ", "seconds")))


def has_passed(db, name):
    """True only if this capability passed with exactly the code REX has now."""
    return db.execute("SELECT 1 FROM test_result WHERE capability = ? AND fingerprint = ?"
                      " AND passed = 1", (name, fingerprint())).fetchone() is not None
