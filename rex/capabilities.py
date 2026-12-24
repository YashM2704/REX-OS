"""The capability registry: every job REX can do, with its input and its risk tier.

A model may only pick a name from CAPABILITIES. It never writes a command.
The tier is declared here. The gate that will enforce it is not built yet.
"""
import os
import stat
import time
from dataclasses import dataclass
from typing import Callable

RISKS = ("read", "write", "destructive")
PROGRESS_SECONDS = 0.5
NAME_SURROGATE = 0x20000000  # set on links that point to another place


class NoAnswer(Exception):
    """REX looked and does not know. The message is what the user is told."""


@dataclass(frozen=True)
class Capability:
    name: str
    description: str
    input_schema: dict
    risk: str
    run: Callable  # run(db, input, report) returns a result, or raises NoAnswer

    def __post_init__(self):
        if self.risk not in RISKS:
            raise ValueError(f"{self.name}: risk must be one of {RISKS}")


def measure_folder(folder, report):
    """Add up the real size of every file. Links are not followed.

    A file with several names (hard links) is counted once.
    """
    root = os.path.abspath(folder)
    if not root.startswith("\\\\"):
        root = "\\\\?\\" + root  # lets Windows open paths longer than 260 characters
    total = files = folders = unreadable = 0
    seen, waiting, last = set(), [root], time.monotonic()
    while waiting:
        current = waiting.pop()
        try:
            names = os.listdir(current)
        except OSError as error:
            if current == root:
                raise NoAnswer(f"I can't open its folder, {folder}: {error.strerror}")
            unreadable += 1
            continue
        for name in names:
            path = os.path.join(current, name)
            try:
                info = os.lstat(path)
            except OSError:
                unreadable += 1
                continue
            if info.st_reparse_tag & NAME_SURROGATE:
                continue
            if stat.S_ISDIR(info.st_mode):
                folders += 1
                waiting.append(path)
                continue
            if info.st_nlink > 1:
                if (info.st_dev, info.st_ino) in seen:
                    continue
                seen.add((info.st_dev, info.st_ino))
            files += 1
            total += info.st_size
            if time.monotonic() - last >= PROGRESS_SECONDS:
                last = time.monotonic()
                report(bytes=total, files=files)
    return {"bytes": total, "files": files, "folders": folders, "unreadable": unreadable}


def program_size(db, task_input, report):
    row = db.execute("SELECT name, install_path FROM program WHERE id = ?",
                     (task_input["program_id"],)).fetchone()
    if row is None:
        raise NoAnswer("I have no program with that number")
    name, folder = row
    if not folder:
        raise NoAnswer("I don't know where this is installed")
    if not os.path.isdir(folder):
        raise NoAnswer(f"Windows says it is in {folder}, but that folder does not exist")

    def normal(path):
        return os.path.normcase(os.path.normpath(path))

    shared = [other for other, path in db.execute(
        "SELECT name, install_path FROM program"
        " WHERE id <> ? AND install_path <> '' AND NOT is_component", (task_input["program_id"],))
        if (normal(path) + os.sep).startswith(normal(folder) + os.sep)]
    return {"name": name, "folder": folder, **measure_folder(folder, report),
            "shared_with": shared}


CAPABILITIES = {c.name: c for c in [
    Capability(
        name="program_size",
        description="Measure how big an installed program's folder really is.",
        input_schema={"type": "object", "properties": {"program_id": {"type": "integer"}},
                      "required": ["program_id"], "additionalProperties": False},
        risk="read",
        run=program_size),
]}
