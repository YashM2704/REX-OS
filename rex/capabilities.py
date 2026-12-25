"""The capability registry: every job REX can do, with its input and its risk tier.

A model may only pick a name from CAPABILITIES. It never writes a command.
The risk is declared here. The worker enforces it: see rex/worker.py.
"""
import os
from dataclasses import dataclass
from typing import Callable

from rex import files, recent, space
from rex.files import NoAnswer, measure_folder

RISKS = ("read", "write", "destructive")
DAY = {"type": "string", "description": "year-month-day, for example 2026-12-14"}
PATH_INPUT = {"type": "object", "properties": {"path": {"type": "string"}},
              "required": ["path"], "additionalProperties": False}


@dataclass(frozen=True)
class Change:
    """One change, worked out but not made yet. The worker shows lines, then calls apply.

    Rule: every apply must read the result back afterwards, and raise an error if it is not
    exactly what the lines said. The first real change of a setting counts as its test, so
    without this check a change that did nothing would be recorded as passed.
    """
    lines: tuple        # exactly what will change, in words the user can check
    apply: Callable     # makes the change, checks it and returns the result. Takes no input
    paths: tuple = ()   # every file it will touch


@dataclass(frozen=True)
class Capability:
    name: str
    description: str
    input_schema: dict
    risk: str
    tier: int       # 1 direct command, 2 buttons and text boxes, 3 screenshots
    run: Callable   # run(db, input, report) raises NoAnswer, or returns:
                    #   for risk "read", the result; for the others, a Change
    files_only: bool = False    # a "write" that touches only the files it names, so it
                                # can be tested in a throwaway folder without a yes

    def __post_init__(self):
        if self.risk not in RISKS:
            raise ValueError(f"{self.name}: risk must be one of {RISKS}")
        if self.tier not in (1, 2, 3):
            raise ValueError(f"{self.name}: tier must be 1, 2 or 3")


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
        risk="read", tier=1,
        run=program_size),
    Capability(
        name="path_size",
        description="Measure how big a file or folder really is.",
        input_schema=PATH_INPUT, risk="read", tier=1, run=files.path_size),
    Capability(
        name="path_language",
        description="Say which programming languages a file or folder is written in.",
        input_schema=PATH_INPUT, risk="read", tier=1, run=files.path_language),
    Capability(
        name="file_structure",
        description="List the classes, functions, imported modules and awaits in a code file.",
        input_schema=PATH_INPUT, risk="read", tier=1, run=files.file_structure),
    Capability(
        name="recent_files",
        description="List files last opened or changed between two days, from Windows' own lists.",
        input_schema={"type": "object", "properties": {"first_day": DAY, "last_day": DAY},
                      "required": ["first_day", "last_day"], "additionalProperties": False},
        risk="read", tier=1, run=recent.recent_files),
    Capability(
        name="changed_files",
        description="List files in a folder or drive last changed between two days. Slow.",
        input_schema={"type": "object", "properties": {"folder": {"type": "string"},
                                                       "first_day": DAY, "last_day": DAY},
                      "required": ["folder", "first_day", "last_day"],
                      "additionalProperties": False},
        risk="read", tier=1, run=recent.changed_files),
    Capability(
        name="largest_items",
        description="Say which folders, files and programs take the most space. Deletes nothing.",
        input_schema={"type": "object", "properties": {"folder": {"type": "string"}},
                      "required": ["folder"], "additionalProperties": False},
        risk="read", tier=1, run=space.largest_items),
]}
