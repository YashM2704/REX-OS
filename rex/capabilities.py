"""The capability registry: every job REX can do, with its input and its risk tier.

A model may only pick a name from CAPABILITIES. It never writes a command.
The tier is declared here. The gate that will enforce it is not built yet.
"""
import os
from dataclasses import dataclass
from typing import Callable

from rex import files
from rex.files import NoAnswer, measure_folder

RISKS = ("read", "write", "destructive")
PATH_INPUT = {"type": "object", "properties": {"path": {"type": "string"}},
              "required": ["path"], "additionalProperties": False}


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
    Capability(
        name="path_size",
        description="Measure how big a file or folder really is.",
        input_schema=PATH_INPUT, risk="read", run=files.path_size),
    Capability(
        name="path_language",
        description="Say which programming languages a file or folder is written in.",
        input_schema=PATH_INPUT, risk="read", run=files.path_language),
    Capability(
        name="file_structure",
        description="List the classes, functions, imported modules and awaits in a code file.",
        input_schema=PATH_INPUT, risk="read", run=files.file_structure),
]}
