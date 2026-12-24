"""A worker: a separate short-lived process that does one job and reports on it.

The task arrives as one line of JSON. Every status goes back as one line of JSON:
    started, then progress (any number), then one of: done, no_answer, failed.
If the process dies without a last status, the caller sees "crashed". REX does not
restart a crashed worker, so a crash cannot repeat in a loop.
"""
import json
import sqlite3
import subprocess
import sys
from contextlib import closing
from pathlib import Path

from rex.capabilities import CAPABILITIES, NoAnswer

FINAL = ("done", "no_answer", "failed", "crashed")
TYPES = {"integer": int, "string": str}


def start(capability, task_input, database):
    """Start a job and return at once. Read its progress with statuses()."""
    process = subprocess.Popen(
        [sys.executable, "-m", "rex.worker", str(Path(database).resolve())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
        cwd=Path(__file__).resolve().parent.parent, creationflags=subprocess.CREATE_NO_WINDOW)
    process.stdin.write(json.dumps({"capability": capability, "input": task_input}) + "\n")
    process.stdin.close()
    return process


def statuses(process):
    """Yield each status as it arrives. The last one is always one of FINAL."""
    status = {}
    with process.stdout:
        for line in process.stdout:
            status = json.loads(line)
            yield status
    code = process.wait()
    if status.get("status") not in FINAL:
        yield {"status": "crashed", "reason": f"the worker stopped with exit code {code}"}


def check_input(schema, task_input):
    if not isinstance(task_input, dict) or set(task_input) != set(schema["required"]):
        raise ValueError(f"input must have exactly these fields: {schema['required']}")
    for name, value in task_input.items():
        if type(value) is not TYPES[schema["properties"][name]["type"]]:
            raise ValueError(f"{name} must be of type {schema['properties'][name]['type']}")


def main():
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")

    def send(status, **fields):
        print(json.dumps({"status": status, **fields}), flush=True)

    try:
        task = json.loads(sys.stdin.readline())
        capability = CAPABILITIES[task["capability"]]
        check_input(capability.input_schema, task["input"])
        send("started", capability=capability.name, risk=capability.risk)
        # mode=ro: SQLite refuses any write, so only the main process changes the database.
        with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True)) as db:
            result = capability.run(db, task["input"], lambda **f: send("progress", **f))
        send("done", result=result)
    except NoAnswer as answer:
        send("no_answer", reason=str(answer))
    except Exception as error:
        send("failed", reason=f"{type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
