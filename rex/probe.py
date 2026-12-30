"""Test the capabilities that can be tested on this computer, and remember which passed.

It tests the 11 jobs that read and the one change that touches only files, 12 of the 16.
Seven of the reading jobs, and the note, get a throwaway folder with a known answer. The other
four read this computer as it is, and change nothing: Bluetooth, light or dark mode, and the
installed versions of Epic and orthix. No other file or window of yours is used. The four other
changes are never tested here: their first real change, made with your yes, is their test.

A pass is tied to a fingerprint of REX's code and the versions of Python, pywin32 and
Windows, including its monthly updates. If any of them changes, the pass no longer counts.

Run:  python -m rex.probe           test the 12 and save the results
      python -m rex.probe --show    only show what is saved
"""
import os
import sys
import tempfile
from contextlib import closing
from datetime import datetime
from pathlib import Path
from unittest import mock

import pythoncom
from win32com.shell import shell

from rex import bluetooth, package, recent, sandbox, store, theme, update, worker
from rex.capabilities import CAPABILITIES
from rex.discover import Program
from rex.passed import fingerprint, has_passed, record

WEEK = {"first_day": "2020-01-06", "last_day": "2020-01-12"}
INSIDE = datetime(2020, 1, 8, 12).timestamp()


def make_sandbox(root):
    """A folder "app" with 3 files: 300 + 40 bytes, and code.py. Returns the database path."""
    app = root / "app"
    (app / "sub").mkdir(parents=True)
    (app / "big.bin").write_bytes(b"x" * 300)
    (app / "sub" / "small.bin").write_bytes(b"x" * 40)
    (app / "code.py").write_bytes(b"import os\nclass A:\n    async def f(self): await g()\n")
    os.utime(app / "big.bin", (INSIDE, INSIDE))
    (root / "Recent").mkdir()
    link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                      pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
    link.SetPath(str(app / "big.bin"))
    link.QueryInterface(pythoncom.IID_IPersistFile).Save(str(root / "Recent" / "big.lnk"), True)
    os.utime(root / "Recent" / "big.lnk", (INSIDE, INSIDE))
    with closing(store.connect(root / "test.db")) as db:
        store.save(db, [Program("test", "app", "App", "1", "", str(app), False)], {}, [])
    return root / "test.db"


CODE = len(b"import os\nclass A:\n    async def f(self): await g()\n")

# capability: (its input, given the app folder; is this result right?)
# For a change to files: (its input, given a new empty folder; is this folder and result right?)
PROBES = {
    "program_size": (lambda app: {"program_id": 1},
                     lambda r: (r["bytes"], r["files"]) == (340 + CODE, 3)),
    "path_size": (lambda app: {"path": str(app)},
                  lambda r: (r["bytes"], r["files"]) == (340 + CODE, 3)),
    "path_language": (lambda app: {"path": str(app)},
                      lambda r: r["languages"] == {"Python": {"bytes": CODE, "files": 1}}),
    "file_structure": (lambda app: {"path": str(app / "code.py")},
                       lambda r: (r["classes"], r["functions"], r["modules"], r["awaits"])
                       == (["A"], ["f"], ["os"], 1)),
    "recent_files": (lambda app: WEEK,
                     lambda r: [Path(f["path"]).name for f in r["files"]] == ["big.bin"]),
    "changed_files": (lambda app: {"folder": str(app), **WEEK},
                      lambda r: [Path(f["path"]).name for f in r["files"]] == ["big.bin"]),
    "largest_items": (lambda app: {"folder": str(app)},
                      lambda r: (r["total"]["bytes"], r["files"][0]["bytes"],
                                 r["folders"][0]["bytes"]) == (340 + CODE, 300, 40)),
    # The test never opens Notepad: only worker.change does that, after your yes.
    "desktop_note": (lambda folder: {"name": "WHO ARE YOU.txt", "text": "WHO ARE YOU"},
                     lambda folder, r: [(p.name, p.read_bytes()) for p in folder.iterdir()]
                     == [("WHO ARE YOU.txt", b"WHO ARE YOU")] and r["bytes"] == 11),
    # These four read the real state and change nothing. REX can't know the right answer, only
    # that it is one of the expected words.
    "bluetooth_state": (lambda app: {}, lambda r: r["state"] in ("On", "Off")),
    "theme_state": (lambda app: {}, lambda r: set(r) == {"apps", "windows"}
                    and set(r.values()) <= {"light", "dark"}),
    "program_version": (lambda app: {"program": "epic"},
                        lambda r: r["package"][:1].isdigit() and r["launcher"][:1].isdigit()),
    "package_version": (lambda app: {"package": "orthix"},
                        lambda r: r["version"] == package.PACKAGES["orthix"]),
}

# Not every computer has these. Then saying so is the right answer, and REX's test passes.
NOT_HERE = {"bluetooth_state": set(bluetooth.NOT_HERE.values()), "theme_state": {theme.NOT_SET},
            "program_version": update.NOT_HERE, "package_version": package.NOT_HERE}


def test(name):
    """Return None if the capability passed on this computer, or else the reason."""
    if name not in PROBES:
        return "it has no test"
    try:
        return _test(name)
    except Exception as error:  # a test that breaks is a failure, never an old pass
        return f"the test stopped: {type(error).__name__}: {error}"


def _test(name):
    make_input, is_right = PROBES[name]
    if CAPABILITIES[name].risk != "read":
        return sandbox.test_change(CAPABILITIES[name], make_input, is_right)
    with tempfile.TemporaryDirectory(prefix="REX test ") as temp:
        root = Path(temp).resolve()
        database = make_sandbox(root)
        with mock.patch.dict(os.environ, {recent.SANDBOX: str(root / "Recent")}):
            *_, last = worker.statuses(worker.start(name, make_input(root / "app"), database))
        if last["status"] == "no_answer" and last["reason"] in NOT_HERE.get(name, ()):
            return None
        if last["status"] != "done":
            return f"{last['status']}: {last['reason']}"
        return None if is_right(last["result"]) else "it gave a wrong answer"


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    if "--show" not in sys.argv:
        code = fingerprint()
        # A setting or an install is not tested here. Its first real change, made with a
        # yes, is its test, and the worker records that.
        results = {name: test(name) for name, c in CAPABILITIES.items()
                   if c.risk == "read" or c.files_only}
        if fingerprint() != code:
            sys.exit("REX's code changed during the test. Nothing was saved. Run it again.")
        with closing(store.connect()) as db:
            for name, reason in results.items():
                record(db, name, code, reason)
    failed = 0
    with closing(store.connect()) as db:  # a new connection, so this reads the file itself
        for name, capability in CAPABILITIES.items():
            row = db.execute("SELECT passed, reason, tested_at FROM test_result"
                             " WHERE capability = ?", (name,)).fetchone()
            waits = capability.risk != "read" and not capability.files_only
            if has_passed(db, name):
                text = f"passed on {row[2]}"
            elif row is None:
                text = "not tested"
            elif row[0]:
                text = f"not tested since something changed (last pass {row[2]})"
            else:
                text = f"FAILED on {row[2]}: {row[1]}"
            if waits and (row is None or row[0]) and not has_passed(db, name):
                text += ". Its first real change is its test"
            else:
                failed += not has_passed(db, name)
            print(f"{name:<16}{capability.risk:<13}tier {capability.tier}   {text}")
    sys.exit(1 if failed else 0)


if __name__ == "__main__":
    main()
