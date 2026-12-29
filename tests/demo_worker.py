"""The real worker with made-up capabilities only. Used by test_approve.py.

REX's real capabilities are removed first, and the made-up ones write only in the temp
folder. So this file can't be used to make a real change without a yes.

    python demo_worker.py DATABASE window SECONDS     the real window, but no key counts
    python demo_worker.py DATABASE no|yes|swap        no window; the answer is given here
"""
import os
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path

from rex import approve, passed, sandbox, worker
from rex.approve import Typed
from rex.capabilities import CAPABILITIES, Capability
from rex.files import Change

# Found now, because Python looks for it by writing a file, and planning may not write.
TEMP = os.path.realpath(tempfile.gettempdir())
SCHEMA = {"type": "object", "properties": {"path": {"type": "string"}}, "required": ["path"],
          "additionalProperties": False}


def note(db, task_input, report):
    path = task_input["path"]
    if not sandbox.inside(path, TEMP):
        raise PermissionError("this demo writes only in the temp folder")

    def write():
        with open(path, "x") as f:
            f.write("changed")
        return {"path": path}
    return Change((f"Create the file {path}", "This is only a test of REX. Please don't type."),
                  write, (path,))


def early(db, task_input, report):
    note(db, task_input, report).apply()  # wrong: it writes while it is only planning


def attach(db, task_input, report):
    db.execute("ATTACH ? AS other", (task_input["path"],))


def program(db, task_input, report):
    subprocess.run(["cmd", "/c", "exit"])


def thread(db, task_input, report):
    threading.Thread(target=time.sleep, args=(1,)).start()
    return note(db, task_input, report)


def two_files(db, task_input, report):
    planned = note(db, task_input, report)

    def write():
        planned.apply()
        open(task_input["path"] + ".bak", "x").close()  # the window did not show this one
    return Change(planned.lines, write, planned.paths)


def dies(db, task_input, report):
    planned = note(db, task_input, report)

    def write():
        planned.apply()
        os._exit(3)
    return Change(planned.lines, write, planned.paths)


def leaves(db, task_input, report):
    return Change(("x",), lambda: sys.exit(0), (task_input["path"],))


def breaks(db, task_input, report):
    planned = note(db, task_input, report)

    def write():
        planned.apply()
        return {"path": Path(task_input["path"])}  # can't be sent back as JSON
    return Change(planned.lines, write, planned.paths)


NOTE = Capability("demo_note", "", SCHEMA, "write", 1, note, files_only=True)
DEMO = [NOTE, Capability("demo_setting", "", SCHEMA, "write", 1, note),
        Capability("demo_delete", "", SCHEMA, "destructive", 1, note),
        Capability("demo_early", "", SCHEMA, "write", 1, early),
        Capability("demo_silent", "", SCHEMA, "write", 1,
                   lambda *a: Change((" ",), note(*a).apply, (a[1]["path"],))),
        Capability("demo_hides_path", "", SCHEMA, "write", 1,
                   lambda *a: Change(("Create a file",), note(*a).apply, (a[1]["path"],))),
        Capability("demo_breaks", "", SCHEMA, "write", 1, breaks),
        Capability("demo_attach", "", SCHEMA, "write", 1, attach),
        Capability("demo_program", "", SCHEMA, "write", 1, program),
        Capability("demo_thread", "", SCHEMA, "write", 1, thread),
        Capability("demo_dies", "", SCHEMA, "write", 1, dies),
        Capability("demo_leaves", "", SCHEMA, "write", 1, leaves),
        Capability("demo_two_files", "", SCHEMA, "write", 1, two_files, files_only=True),
        Capability("demo_no_paths", "", SCHEMA, "write", 1,
                   lambda *a: Change(("x",), note(*a).apply), files_only=True),
        Capability("demo_short_path", "", SCHEMA, "write", 1,
                   lambda *a: Change(("x",), note(*a).apply, ("note.txt",))),
        Capability("demo_read_writes", "", SCHEMA, "read", 1, early),
        Capability("demo_quick", "", SCHEMA, "write", 1, note, level=2),
        Capability("demo_switch", "", SCHEMA, "write", 1, note, level=1,
                   undo=lambda result: {"path": result["path"]})]

CODE = "KQZM"       # known here, so the attacks in test_approve.py can send the right code


class NoKeyCounts(Typed):
    """Refuses every key, real ones too, so nobody can approve a test by mistake.

    It counts what the real rule would have said, but not which keys they were.
    """
    program = real = 0

    def key(self, keyboard, code, down, known):
        accepted = bool(keyboard) and keyboard in known
        self.real += down and accepted
        self.program += down and not accepted
        super().key(None, code, down, known)


if __name__ == "__main__":
    CAPABILITIES.clear()
    passed.DATABASE = Path(sys.argv[1])
    CAPABILITIES.update({c.name: c for c in DEMO})
    if sys.argv[2] == "window":
        approve.SECONDS = float(sys.argv[3])

        approve.new_code, approve.Typed = lambda: CODE, NoKeyCounts
        run = approve._Window.run

        def run_and_report(window):
            answer = run(window)
            print(f"keys from a program: {window.typed.program}, from a keyboard:"
                  f" {window.typed.real}, approved: {answer}", file=sys.stderr, flush=True)
            return answer
        approve._Window.run = run_and_report
    else:
        def ask(lines, tested, level):
            print(f"tested: {tested}, level: {level}", file=sys.stderr, flush=True)
            if sys.argv[2] == "swap":  # another program puts a file there before the yes
                limits, sandbox._limits = sandbox._limits, None
                Path(lines[0].removeprefix("Create the file ")).write_text("not mine")
                sandbox._limits = limits
            return sys.argv[2] in ("yes", "swap")
        approve.ask = ask
    worker.main()
