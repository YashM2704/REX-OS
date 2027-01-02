"""A worker: a separate short-lived process that does one job and reports on it.

The task arrives as one line of JSON. Every status goes back as one line of JSON:
    started, then progress (any number), then one of: done, no_answer, failed.
A change also sends "waiting" while the approval window is open, and "approved" just before it
is made: after a yes, or at once for a level 1 change (see _change). Only this file calls
Change.apply for a real change. Tests go through sandbox.py,
which can't reach the user's files.
If the process dies without a last status, the caller sees "crashed". REX does not
restart a crashed worker, so a crash cannot repeat in a loop.
"""
import hashlib
import json
import os
import sqlite3
import subprocess
import sys
import threading
from contextlib import closing
from pathlib import Path

from rex import approve, note, passed, sandbox
from rex.capabilities import CAPABILITIES, NoAnswer

FINAL = ("done", "no_answer", "failed", "crashed")
MAYBE = "The change may be made, or partly made."
TYPES = {"integer": int, "string": str, "object": dict}


def start(capability, task_input, database, typed=False):
    """Start a job and return at once. Read its progress with statuses().

    typed: the box's word that the request was typed on a keyboard that Windows names. It
    counts only for a level 1 change (see _change)."""
    process = subprocess.Popen(
        [*sandbox.python("from rex import worker; worker.main()"), str(Path(database).resolve())],
        stdin=subprocess.PIPE, stdout=subprocess.PIPE, encoding="utf-8",
        cwd=sandbox.ROOT, creationflags=subprocess.CREATE_NO_WINDOW)
    process.stdin.write(json.dumps({"capability": capability, "input": task_input,
                                    "typed": typed is True}) + "\n")
    process.stdin.close()
    return process


def statuses(process):
    """Yield each status as it arrives. The last one is always one of FINAL."""
    status, approved = {}, False
    with process.stdout:
        for line in process.stdout:
            status = json.loads(line)
            approved |= status["status"] == "approved"
            yield status
    code = process.wait()
    if status.get("status") not in FINAL:
        warning = f". {MAYBE}" if approved else ""
        yield {"status": "crashed",
               "reason": f"the worker stopped with exit code {code}{warning}"}


def run(capability, task_input):
    """For the commands people type: do one job, and return its result or stop with a reason."""
    from rex import store  # here, because the worker process itself does not need it

    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    store.connect().close()  # makes sure the database exists
    for status in statuses(start(capability, task_input, store.database())):
        if status["status"] == "waiting":
            print("REX is asking you in its own window.", flush=True)
        elif "message" in status:
            print(status["message"])
    if status["status"] != "done":
        sys.exit(status["reason"])
    return status["result"]


def check_input(schema, task_input):
    """Every required field, and no field that the schema does not list."""
    if "oneOf" in schema:
        matches = 0
        for form in schema["oneOf"]:
            try:
                check_input(form, task_input)
                matches += 1
            except ValueError:
                continue
        if matches != 1:
            raise ValueError("input must match one of the listed forms")
        return
    if not isinstance(task_input, dict) or not (
            set(schema["required"]) <= set(task_input) <= set(schema["properties"])):
        raise ValueError(f"input must have these fields: {schema['required']}, and may have"
                         f" only these: {sorted(schema['properties'])}")
    for name, value in task_input.items():
        if type(value) is not TYPES[schema["properties"][name]["type"]]:
            raise ValueError(f"{name} must be of type {schema['properties'][name]['type']}")


class PartlyMade(Exception):
    """Something went wrong after the yes, so the change may be made, or half made. Its text
    is shown, but only `saved`, fixed words with the kind of error, goes in the database."""

    def __init__(self, text, kind):
        super().__init__(text)
        self.saved = passed.failed(kind)


def _identity(path):
    """Where a path really leads, and which file is there. None if there is no file yet."""
    def look(p):
        try:
            info = os.stat(p)
        except FileNotFoundError:
            return None
        return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns
    folder = look(os.path.dirname(path))
    return os.path.realpath(path), look(path), folder and folder[:2]


def _file_lines(paths):
    """REX lists the files itself, so a capability can't leave one out of its own text."""
    for path in paths:
        if not os.path.isabs(path) or os.path.normpath(path) != path:
            raise ValueError("this change does not give the full path of every file")
        real = os.path.realpath(path)
        leads = "" if os.path.normcase(real) == os.path.normcase(path) else (
            f" (this path leads to {real})")
        yield f"File: {path}{leads}"


def save_test(name, code, failure):
    with closing(sqlite3.connect(passed.DATABASE)) as records:
        passed.record(records, name, code, failure)


def change(capability, db, task_input, send, typed=False):
    """Show one change, wait for the yes of its level, then make exactly that change."""
    # One at a time, from the plan to the saved result, so two can't mix up their results.
    database = os.path.normcase(os.path.realpath(passed.DATABASE))
    with approve.only_one("REX change " + hashlib.sha256(database.encode()).hexdigest()):
        return _change(capability, db, task_input, send, typed)


def _change(capability, db, task_input, send, typed):
    if capability.risk != "write":
        raise NoAnswer("I can't do anything destructive yet. That needs Windows Hello, which"
                       " is not built")
    code = passed.fingerprint()  # now, because the files may change while the window is open
    # The record of tests comes from REX's own database, not from the one named by the caller.
    with closing(sqlite3.connect(passed.DATABASE.as_uri() + "?mode=ro", uri=True)) as records:
        tested = passed.has_passed(records, capability.name, code)
        old_result = passed.saved(records, capability.name)
    if capability.files_only and not tested:
        raise NoAnswer("This has not passed its test on this computer, so I won't use it on"
                       " your files. Run: python -m rex.probe")

    def plan():
        return capability.run(db, task_input, lambda **f: send("progress", **f))
    # The level comes from this registry, never from whoever started the worker. The box's
    # word "typed" counts only for a level 1 change that passed with this code: then it is
    # made at once. Otherwise level 1 gets the quick yes. The first change after REX or
    # Windows was updated is checked in the window, and so records the pass again. The word
    # is whoever started this worker's: see rex/capabilities.py for why that is enough here.
    level = 1 if capability.level == 1 and typed is True and tested else max(capability.level, 2)
    try:
        while True:     # usually once. Each step has its own window and its own yes
            planned, result = _one_step(capability, plan, code, tested, send, level)
            if not planned.then:
                break
            _restore(capability, old_result, send)  # the last step is the real change

            def plan(planned=planned, result=result):
                return planned.then(result)
    except NoAnswer:    # it changed nothing, so the saved result stays as it was
        _restore(capability, old_result, send)
        raise
    except PartlyMade as error:
        _save_test(capability, code, error.saved, send)  # the text may hold the old setting
        raise
    try:                # its real changes, each checked by apply, are its tests
        same = passed.fingerprint() == code
    except Exception:   # the change itself worked, so its result must still be told
        same = False
    if same:
        _save_test(capability, code, None, send)
    elif not capability.files_only:
        _restore(capability, old_result, send)
        send("progress", message="It worked, but REX's own files changed meanwhile or can't be"
                                 " read, so I did not save this as a passed test")
    return result


def _restore(capability, old_result, send):
    if capability.files_only:
        return
    try:
        with closing(sqlite3.connect(passed.DATABASE)) as records:
            if passed.saved(records, capability.name) != old_result:
                passed.restore(records, capability.name, old_result)
    except sqlite3.Error as error:
        send("progress", message=f"I could not save the test result: {error}")


def _save_test(capability, code, failure, send):
    if capability.files_only:
        return          # rex.probe tests these
    try:
        save_test(capability.name, code, failure)
    except sqlite3.Error as error:
        send("progress", message=f"I could not save the test result: {error}")


def _one_step(capability, plan, code, tested, send, level):
    """Plan, show, wait for the yes of this level, and make one change. Return it and its
    result."""
    threads = threading.active_count()
    failure = None
    with sandbox.planning():  # the limits stay on until the code has been typed
        planned = plan()
        if threading.active_count() > threads:
            raise ValueError("this change left something running while it was only planning")
        if not planned.lines or not all(line.strip() for line in planned.lines):
            raise ValueError("this change does not say what it will do")
        if capability.files_only and not planned.paths:
            raise ValueError("this change does not say which files it will touch")
        if capability.files_only and planned.then:
            raise ValueError("a change to files can have only one step")
        lines = (*planned.lines, *_file_lines(planned.paths))
        if planned.notepad:
            if len(planned.paths) != 1:
                raise ValueError("Notepad can open only one file")
            notepad = note.notepad_path()
            lines += (f"Then open this file in Notepad: {notepad}",)
        before = [_identity(path) for path in planned.paths]
        if level == 1 and planned.warns:
            level = 2       # a warning is always shown before the change
        if level != 1:      # level 1 is never a change to files: see rex/capabilities.py
            send("waiting", lines=lines, level=level)
            if not approve.ask(lines, tested, level):
                raise NoAnswer("You did not approve it, so I changed nothing")
        after = [_identity(path) for path in planned.paths]
        for path, old, new in zip(planned.paths, before, after):
            if old[1] is None and new[1] is not None:
                raise NoAnswer(f"{path} appeared while I was asking, so I changed nothing")
        if after != before:
            raise NoAnswer("The file or its folder changed while I was asking, so I changed"
                           " nothing")
        send("approved")  # if REX itself has gone away, this fails and nothing is changed
        with sandbox.making(capability, [real for real, *_ in before]):
            if not capability.files_only:
                try:    # saved first, so a crash in the middle does not leave an old pass
                    save_test(capability.name, code, passed.STOPPED)
                except sqlite3.Error as error:
                    raise NoAnswer(f"I could not use my database, so I changed nothing: {error}")
            try:
                result = json.loads(json.dumps(planned.apply()))
            except NoAnswer:
                raise           # it changed nothing, and says why
            except BaseException as error:
                failure, kind = f"{type(error).__name__}: {error}", type(error).__name__
    if failure:
        where = f" Look at: {', '.join(planned.paths)}." if planned.paths else ""
        raise PartlyMade(f"{MAYBE}{where} {failure}", kind)
    if planned.notepad:         # only now: the file was read back and is right
        result["notepad"] = note.open_in_notepad(notepad, planned.paths[0])
    return planned, result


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
        # A capability gets the database read-only (mode=ro), and may not open another file
        # through it (ATTACH). The worker itself writes to the database in one case only:
        # change() saves whether a real change of a setting worked, because that is its test.
        with closing(sqlite3.connect(Path(sys.argv[1]).as_uri() + "?mode=ro", uri=True)) as db:
            db.set_authorizer(lambda action, *_: sqlite3.SQLITE_DENY
                              if action == sqlite3.SQLITE_ATTACH else sqlite3.SQLITE_OK)
            if capability.risk == "read":
                with sandbox.reading():
                    result = capability.run(db, task["input"],
                                            lambda **f: send("progress", **f))
            else:
                result = change(capability, db, task["input"], send, task.get("typed") is True)
        send("done", result=result)
    except NoAnswer as answer:
        send("no_answer", reason=str(answer))
    except PartlyMade as error:
        send("failed", reason=str(error))
    except Exception as error:
        send("failed", reason=f"{type(error).__name__}: {error}")


if __name__ == "__main__":
    main()
