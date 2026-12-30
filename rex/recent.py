"""Find files by when they were last opened or changed. Reads live, saves nothing.

Windows already keeps two lists, and REX only reads them:
  - the Recent folder: one shortcut for each file you opened
  - Windows Search: when files were last changed, for the folders it covers

Run:  python -m rex.recent                         last week, Monday to Sunday
      python -m rex.recent last-7-days             today and the 6 days before it
      python -m rex.recent last-week --search D:   read a whole folder or drive instead
Add --all to show every file in the answer, not only the newest 30. One answer holds at most
500 files, the newest. The total is always reported.
"""
import os
import sys
import time as clock
from collections import Counter
from datetime import date, datetime, time, timedelta, timezone
from pathlib import Path

import pythoncom
import win32file
from win32com.client import Dispatch
from win32com.shell import shell

from rex import files
from rex.files import NAME_SURROGATE, NoAnswer, full_path, long_path

# Tests set REX_SANDBOX_RECENT. Then only that folder is read, and Windows Search is not.
SANDBOX = "REX_SANDBOX_RECENT"
# Folders that programs fill by themselves. Nobody "worked on" these files by hand.
MACHINE_MADE = {"node_modules", ".git", "__pycache__", ".venv", "venv", "$recycle.bin",
                "system volume information"}
MOST = 500  # the most files one answer carries; the total is always reported


def period(name, today):
    """Return (first day, last day). Both days count."""
    if name == "last-week":
        monday = today - timedelta(days=today.weekday() + 7)
        return monday, monday + timedelta(days=6)
    if name == "last-7-days":
        return today - timedelta(days=6), today
    raise ValueError(name)


def _limits(task_input):
    """The first moment inside the period, and the first moment after it."""
    try:
        first, last = (date.fromisoformat(task_input[k]) for k in ("first_day", "last_day"))
    except ValueError:
        raise NoAnswer("I need both dates as year-month-day, like 2026-12-14")
    if last < first:
        raise NoAnswer("The last day is before the first day")
    return (datetime.combine(first, time()), datetime.combine(last + timedelta(days=1), time()))


def _on_network(path):
    return path.startswith("\\\\") or win32file.GetDriveType(path[:3]) == win32file.DRIVE_REMOTE


def opened_files(folder):
    """Yield (path, when it was last opened) from the shortcuts in the Recent folder."""
    for shortcut in Path(folder).glob("*.lnk"):
        link = pythoncom.CoCreateInstance(shell.CLSID_ShellLink, None,
                                          pythoncom.CLSCTX_INPROC_SERVER, shell.IID_IShellLink)
        try:
            opened = datetime.fromtimestamp(shortcut.stat().st_mtime)
            link.QueryInterface(pythoncom.IID_IPersistFile).Load(str(shortcut))
            path = os.path.expandvars(link.GetPath(shell.SLGP_RAWPATH)[0])
        except (OSError, pythoncom.com_error):
            continue  # removed or damaged while we were reading
        if path:  # some shortcuts point to settings pages and the like, not to files
            yield path, opened


def indexed_files(start, end):
    """Paths that Windows Search says were changed in this period."""
    start, end = (t.astimezone(timezone.utc).strftime("%Y-%m-%d %H:%M:%S") for t in (start, end))
    connection = Dispatch("ADODB.Connection")
    connection.Open("Provider=Search.CollatorDSO;Extended Properties='Application=Windows';")
    try:
        rows = connection.Execute(
            "SELECT System.ItemPathDisplay FROM SystemIndex WHERE SCOPE='file:'"
            f" AND System.DateModified >= '{start}' AND System.DateModified < '{end}'")[0]
        while not rows.EOF:
            if rows.Fields[0].Value:
                yield rows.Fields[0].Value
            rows.MoveNext()
    finally:
        connection.Close()


def _answer(found, **more):
    """found: {path: {"opened": datetime, "changed": datetime}}. Newest first."""
    ordered = sorted(found.items(), key=lambda f: max(f[1].values()), reverse=True)
    return {"total": len(ordered), **more, "files": [
        {"path": path, **{k: t.isoformat(" ", "minutes") for k, t in when.items()}}
        for path, when in ordered[:MOST]]}


def recent_files(db, task_input, report):
    start, end = _limits(task_input)
    sandbox = os.environ.get(SANDBOX)
    folder = sandbox or os.path.expandvars(r"%APPDATA%\Microsoft\Windows\Recent")
    found, names, skipped, notes = {}, {}, Counter(), []

    def add(path, what, when=None):
        """Check the file itself before it goes in the answer."""
        if _on_network(path):
            skipped["on a network, not checked"] += 1
            return
        if not os.path.isfile(path):
            skipped["folder" if os.path.isdir(path) else "no longer there"] += 1
            return
        when = when or datetime.fromtimestamp(os.path.getmtime(path))
        if when >= end:
            skipped["changed again since"] += 1
        elif when < start:
            skipped["now has an older date"] += 1
        else:
            path = names.setdefault(os.path.normcase(path), path)
            found.setdefault(path, {})[what] = when

    for path, opened in opened_files(folder):
        if start <= opened < end:
            add(path, "opened", opened)
    if not sandbox:
        try:
            for path in indexed_files(start, end):
                add(path, "changed")
        except pythoncom.com_error:
            notes.append("Windows Search did not answer, so only opened files are listed")
    return _answer(found, skipped=dict(skipped), notes=notes)


def changed_files(db, task_input, report):
    start, end = _limits(task_input)
    if not os.path.isabs(task_input["folder"]):
        raise NoAnswer("I need the full path of the folder, starting with the drive letter")
    low, high = start.timestamp(), end.timestamp()
    root = long_path(task_input["folder"])
    found, skipped, seen, waiting = {}, Counter(), set(), [root]
    read, last = 0, clock.monotonic()
    while waiting:
        folder = waiting.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError as error:
            if folder == root:
                raise NoAnswer(f"I can't open the folder {task_input['folder']}: {error.strerror}")
            skipped["not readable"] += 1
            continue
        for entry in entries:
            # The folder listing already holds the date, so most files need no second look.
            listed = entry.stat(follow_symlinks=False)
            if listed.st_reparse_tag & NAME_SURROGATE:
                continue
            if entry.is_dir(follow_symlinks=False):
                if entry.name.lower() in MACHINE_MADE:
                    skipped["folders that programs fill"] += 1
                else:
                    waiting.append(entry.path)
                continue
            read += 1
            if low <= listed.st_mtime < high:
                try:
                    info = os.lstat(entry.path)
                except OSError:
                    skipped["not readable"] += 1
                    continue
                if info.st_nlink > 1:  # one file with several names is listed once
                    if (info.st_dev, info.st_ino) in seen:
                        continue
                    seen.add((info.st_dev, info.st_ino))
                if low <= info.st_mtime < high:
                    found[entry.path.removeprefix("\\\\?\\")] = {
                        "changed": datetime.fromtimestamp(info.st_mtime)}
        if clock.monotonic() - last >= files.PROGRESS_SECONDS:
            last = clock.monotonic()
            report(files=read)
    return _answer(found, skipped=dict(skipped), notes=[], searched=task_input["folder"])


def show(r, everything=False):
    if "searched" in r:
        print(f"Searched: {r['searched']}")
    shown = r["files"] if everything else r["files"][:30]
    for f in shown:
        when = ", ".join(f"{what} {f[what]}" for what in ("opened", "changed") if what in f)
        print(f"  {when}\n      {f['path']}")
    print(f"Files found: {r['total']:,}. Shown: {len(shown):,}. Tier 1, nothing saved.")
    for what, count in r["skipped"].items():
        print(f"  Left out, {what}: {count:,}")
    for note in r["notes"]:
        print(f"  {note}")


def main():
    from rex import store, worker  # here, because the worker itself imports this file

    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    words = [a for a in sys.argv[1:] if a != "--all"]
    folder = None
    if "--search" in words:
        i = words.index("--search")
        if not words[i + 1:]:
            sys.exit(__doc__)
        folder = full_path(" ".join(words[i + 1:]))
        words = words[:i]
    name = words[0] if words else "last-week"
    if name not in ("last-week", "last-7-days"):
        sys.exit(__doc__)
    first, last = period(name, date.today())
    print(f"{name.replace('-', ' ').capitalize()}: {first:%a %d %b %Y} to {last:%a %d %b %Y}")

    task = {"first_day": first.isoformat(), "last_day": last.isoformat()}
    if folder:
        task["folder"] = folder
    store.connect().close()  # makes sure the database exists; nothing about files goes in
    for status in worker.statuses(worker.start("changed_files" if folder else "recent_files",
                                               task, store.database())):
        if status["status"] == "progress":
            print(f"  {status['files']:,} files read so far")
    if status["status"] != "done":
        sys.exit(status["reason"])
    show(status["result"], everything="--all" in sys.argv)
    if not folder:
        other = "last-7-days" if name == "last-week" else "last-week"
        a, b = period(other, date.today())
        print("Windows keeps only the last time a file was opened or changed. If you used it"
              " again later, look there:")
        print(f"  {a:%d %b} to {b:%d %b}:  python -m rex.recent {other}")
        print("Windows Search may not cover every drive. To read all of D: (about a second):\n"
              f"  python -m rex.recent {name} --search D:")


if __name__ == "__main__":
    main()
