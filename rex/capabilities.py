"""The capability registry: every job REX can do, with its input and its risk tier.

A model may only pick a name from CAPABILITIES. It never writes a command.
The risk is declared here. The worker enforces it: see rex/worker.py.

Each change also has its approval level, which says how much of a yes it needs:
  1  made at once, then the box offers Undo. Only for a change that REX can undo itself, only
     for a request typed on a keyboard that Windows names (a button: also a real click), and
     only once the change has passed its test with today's code (see rex/worker.py).
     Otherwise it gets the quick yes, and so does a change whose plan warns of something
     (as Bluetooth off, which may cut a Bluetooth keyboard or mouse)
  2  a quick yes in the approval window
  3  the approval window's code. A new job starts here until it is moved
The worker takes the level from here, never from whoever started it. But whether the request
was typed is the word of whoever started the worker, normally the box, and a program that
starts the worker itself can say it too. So level 1 is only for a change that any program of
yours could make anyway, without REX (as switching Bluetooth, or light or dark mode for your
own account), and that REX can undo.
"""
import os
from dataclasses import dataclass
from typing import Callable

from rex import bluetooth, files, note, package, recent, space, theme, update
from rex.files import NoAnswer, measure_folder

RISKS = ("read", "write", "destructive")
LEVELS = (1, 2, 3)
DAY = {"type": "string", "description": "year-month-day, for example 2026-12-14"}
NO_INPUT = {"type": "object", "properties": {}, "required": [],
            "additionalProperties": False}
PROGRAM_ID = {"type": "object", "properties": {"program_id": {"type": "integer"}},
              "required": ["program_id"], "additionalProperties": False}
PROGRAM_INPUT = {"type": "object", "properties": {
                     "program": {"type": "string",
                                 "description": f"one of: {', '.join(update.PROGRAMS)}"}},
                 "required": ["program"], "additionalProperties": False}
PACKAGE_INPUT = {"type": "object", "properties": {
                     "package": {"type": "string",
                                 "description": f"one of: {', '.join(package.PACKAGES)}"}},
                 "required": ["package"], "additionalProperties": False}
PATH_INPUT = {"type": "object", "properties": {"path": {"type": "string"}},
              "required": ["path"], "additionalProperties": False}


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
    level: int = 3              # the approval level of a change. See the top of this file
    undo: Callable = None       # level 1 only: undo(result) is the input that puts back the
                                # state that the change read first, if_still the setting is
                                # as the change left it. Else it changes nothing

    def __post_init__(self):
        if self.risk not in RISKS:
            raise ValueError(f"{self.name}: risk must be one of {RISKS}")
        if self.tier not in (1, 2, 3):
            raise ValueError(f"{self.name}: tier must be 1, 2 or 3")
        if self.level not in LEVELS:
            raise ValueError(f"{self.name}: level must be one of {LEVELS}")
        if self.level != 3 and self.risk != "write":
            raise ValueError(f"{self.name}: only a change that is not destructive can have"
                             " level 1 or 2")
        if (self.level == 1) != (self.undo is not None):
            raise ValueError(f"{self.name}: level 1, and only level 1, has an undo")
        if self.level == 1 and self.files_only:
            raise ValueError(f"{self.name}: a change to files can't be level 1")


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
        input_schema=PROGRAM_ID,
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
    Capability(
        name="desktop_note",
        description="Save a new text file on the Desktop and open it in Notepad."
                    " Never replaces a file.",
        input_schema={"type": "object", "properties": {
                          "name": {"type": "string", "description": "a file name ending in .txt"},
                          "text": {"type": "string"}},
                      "required": ["name", "text"], "additionalProperties": False},
        risk="write", tier=1, run=note.desktop_note, files_only=True, level=2),
    Capability(
        name="bluetooth_state",
        description="Say whether Bluetooth is on.",
        input_schema=NO_INPUT, risk="read", tier=1, run=bluetooth.bluetooth_state),
    Capability(
        name="bluetooth_set",
        description="Turn Bluetooth on or off.",
        input_schema={"type": "object", "properties": {
                          "state": {"type": "string", "description": "on or off"},
                          "if_still": {"type": "string", "description":
                                       "for Undo: change nothing unless it is still this"}},
                      "required": ["state"], "additionalProperties": False},
        risk="write", tier=1, run=bluetooth.bluetooth_set, level=1,
        undo=lambda result: {"state": result["old"].lower(),
                             "if_still": result["new"].lower()}),
    Capability(
        name="theme_state",
        description="Say whether apps and Windows use light or dark mode.",
        input_schema=NO_INPUT, risk="read", tier=1, run=theme.theme_state),
    Capability(
        name="theme_set",
        description="Switch apps and Windows to light or dark mode.",
        input_schema={"type": "object", "properties": {
                          "apps": {"type": "string", "description": "light or dark"},
                          "windows": {"type": "string", "description": "light or dark"},
                          "if_still": {"type": "object", "description":
                                       "for Undo: change nothing unless both are still this"}},
                      "required": ["apps", "windows"], "additionalProperties": False},
        risk="write", tier=1, run=theme.theme_set, level=1,
        undo=lambda result: {**result["old"], "if_still": dict(result["new"])}),
    Capability(
        name="program_version",
        description="Say which version of a program is installed.",
        input_schema={"oneOf": [PROGRAM_INPUT, PROGRAM_ID]},
        risk="read", tier=1, run=update.program_version),
    Capability(
        name="program_update",
        description="Update a program with winget.",
        input_schema=PROGRAM_INPUT, risk="write", tier=1, run=update.program_update, level=2),
    Capability(
        name="package_version",
        description="Say which version of a Python package is in its test environment.",
        input_schema=PACKAGE_INPUT, risk="read", tier=1, run=package.package_version),
    Capability(
        name="package_install",
        description="Install a Python package from PyPI in its own test environment.",
        input_schema=PACKAGE_INPUT, risk="write", tier=1, run=package.package_install, level=2),
]}
