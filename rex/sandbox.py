"""Limits on what a capability's code may do: while it only reads, while it plans a change,
while it makes one, and while the change is tested.

A Python guard stops writes, programs and network use that go through Python. It is there to
catch mistakes. It does not see calls made through pywin32 or through ctypes functions that
were loaded earlier, and it can't stop code written on purpose to get around it.

A test also runs in its own process, which Windows holds at "low integrity": it can write
only where a folder is marked for that, and it may not start another program. It can't take
these limits back. The throwaway folder is marked, but so are a few others, such as
AppData\\LocalLow. So a pywin32 call in a test could still write there, or use the network.
"""
import importlib
import json
import os
import site
import subprocess
import sys
import tempfile
import threading
from contextlib import contextmanager
from pathlib import Path

import win32api
import win32con
import win32job
import win32security

from rex import files, powershell


def pywin32_for_python_itself(module_file, site_folders):
    """REX starts its worker and its test with -I. That Python sees only Python's own
    site-packages: not your own packages, PYTHONPATH or a folder made with pip --target. So say
    what is wrong here, not later that a job could not import pywin32."""
    folder = os.path.dirname(os.path.dirname(module_file))  # site-packages\win32\win32api.pyd
    if os.path.normcase(os.path.realpath(folder)) not in {
            os.path.normcase(os.path.realpath(own)) for own in site_folders}:
        raise ImportError(
            f"REX needs pywin32 in Python's own site-packages folder, but it is in {folder}."
            " REX starts each job's Python with -I, which sees only Python's own folders. pip"
            " puts packages in your own folder by itself when it can't write to Python's: run"
            " pip from an administrator prompt, or use a virtual environment.")


pywin32_for_python_itself(win32api.__file__, site.getsitepackages())

SECONDS = 60            # a test that takes longer has failed
LABEL = 0x10            # LABEL_SECURITY_INFORMATION
INTEGRITY = 25          # TokenIntegrityLevel
ROOT = Path(__file__).resolve().parent.parent   # the folder that holds rex
_FILE_EVENTS = {"os.mkdir": 1, "os.remove": 1, "os.rmdir": 1, "os.truncate": 1, "os.utime": 1,
                "os.chmod": 1, "os.rename": 2, "os.link": 2, "os.symlink": 2,
                "sqlite3.connect": 1}
_FORBIDDEN = ("winreg.CreateKey", "winreg.SetValue", "winreg.Delete", "winreg.SaveKey",
              "winreg.LoadKey", "subprocess.", "os.system", "os.startfile", "os.exec",
              "os.spawn", "socket.", "_winapi.CreateProcess", "_winapi.CreateFile",
              "_winapi.CreateJunction")
_LOADING = ("ctypes.dlopen", "ctypes.dlsym")
_OPEN_WRITES = 0x1 | 0x2 | 0x8 | 0x40 | 0x100 | 0x200  # 0x40: deleted when closed

_limits = None          # None, or (a function: may this path be written?, forbidden events,
                        #           may the one command that reads the radio state run?)
_starting = threading.local()   # .ok: this thread just passed the check below


def _real(path):
    return os.path.normcase(os.path.realpath(os.fsdecode(path)))


def inside(path, folder):
    """Is this path inside the folder, after following every link?"""
    return _real(path).startswith(os.path.normcase(folder) + os.sep)


def _is_state_read(event, args):
    """Is this the fixed command that reads the radio state, word for word, and with the
    fixed environment?

    Python reports the whole command line only for subprocess.Popen. The step below it,
    _winapi.CreateProcess, reports it wrongly, so that one is allowed only right after.
    """
    if event == "subprocess.Popen":
        program, line, folder, environment = args
        _starting.ok = (program == powershell.PATH and line == powershell.READ_LINE
                        and folder is None
                        and environment == dict(powershell.ENVIRONMENT))
        return _starting.ok
    if event == "_winapi.CreateProcess":
        ok, _starting.ok = getattr(_starting, "ok", False), False
        return ok and args[0] == powershell.PATH
    return False


def _guard(event, args):
    if _limits is None:
        return
    may_write, forbidden, may_read_state = _limits
    if may_read_state and _is_state_read(event, args):
        return
    if event == "open":
        mode, flags = args[1], args[2] or 0
        writes = set(mode) & set("wax+") if mode else flags & _OPEN_WRITES
        paths = args[:1] if writes and not isinstance(args[0], int) else ()
    elif event in _FILE_EVENTS:
        paths = args[:_FILE_EVENTS[event]]
    elif event.startswith(forbidden):
        raise PermissionError(f"not allowed here: {event}")
    else:
        return
    if not all(may_write(path) for path in paths):
        raise PermissionError(f"not allowed here: {event} on a file that was not declared")


@contextmanager
def _limited(limits):
    global _limits
    if not getattr(_limited, "ready", False):
        sys.addaudithook(_guard)  # Python can't remove it again; _limits switches it
        _limited.ready = True
    sys.dont_write_bytecode = True
    before, _limits = _limits, limits
    try:
        yield
    finally:
        _limits = before


def reading():
    """For a job that only reads: no writes, and no program except the radio state read."""
    return _limited((lambda path: False, _FORBIDDEN, True))


def planning():
    """While a change is planned and shown: the same, and nothing may be loaded either."""
    return _limited((lambda path: False, _FORBIDDEN + _LOADING, True))


def making(capability, real_paths):
    """While a change is made: a change to files may write only the files it declared.

    real_paths: where they led when the window showed them. They are not looked up again,
    because a link may have been changed since.
    """
    if not capability.files_only:
        return _limited(None)
    declared = {os.path.normcase(path) for path in real_paths}
    return _limited((lambda path: _real(path) in declared, _FORBIDDEN + _LOADING, False))


def _label_low(folder):
    """Tell Windows that a low integrity process may write in this folder."""
    label = win32security.ConvertStringSecurityDescriptorToSecurityDescriptor(
        "S:(ML;OICI;NW;;;LW)", 1).GetSecurityDescriptorSacl()
    win32security.SetNamedSecurityInfo(folder, win32security.SE_FILE_OBJECT, LABEL,
                                       None, None, None, label)


def _give_up_rights():
    """From now on this process writes only where Windows allows low integrity, and can't
    start a program."""
    job = win32job.CreateJobObject(None, "")
    limits = win32job.QueryInformationJobObject(job, win32job.JobObjectExtendedLimitInformation)
    limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_ACTIVE_PROCESS
    limits["BasicLimitInformation"]["ActiveProcessLimit"] = 1
    win32job.SetInformationJobObject(job, win32job.JobObjectExtendedLimitInformation, limits)
    win32job.AssignProcessToJobObject(job, win32api.GetCurrentProcess())
    token = win32security.OpenProcessToken(
        win32api.GetCurrentProcess(), win32con.TOKEN_ADJUST_DEFAULT | win32con.TOKEN_QUERY)
    low = win32security.ConvertStringSidToSid("S-1-16-4096")
    win32security.SetTokenInformation(token, INTEGRITY, (low, 0x20))
    level = win32security.GetTokenInformation(token, INTEGRITY)[0]
    if level != low:
        raise PermissionError("Windows did not limit the test process")


def module_root(module):
    """The folder that holds a module's top package, so that a new Python can import it."""
    depth = module.__name__.count(".") + hasattr(module, "__path__")   # a package: __init__.py
    return str(Path(module.__file__).resolve().parents[depth])


def python(code):
    """The command line for a new Python that runs code. With -I it ignores PYTHON* variables
    such as PYTHONPATH, your own packages and the current folder, so none of them can change
    what it imports. REX's folder goes first on its import path instead."""
    return [sys.executable, "-I", "-c",
            f"import sys; sys.path.insert(0, sys.argv.pop(1)); {code}", str(ROOT)]


def _child():
    """Runs in the test's own process. The limits stay on until the process ends."""
    sys.stdin.reconfigure(encoding="utf-8")
    sys.stdout.reconfigure(encoding="utf-8")
    answers, sys.stdout = sys.stdout, sys.stderr  # what the capability prints goes nowhere

    def send(step, value):
        print(json.dumps([step, value]), file=answers, flush=True)
    try:
        task = json.loads(sys.stdin.readline())
        _give_up_rights()
        if task["module_root"] not in sys.path:     # where the job's module is found
            sys.path.append(task["module_root"])
        files.known_folder = lambda name: task["folder"]  # so a test never finds the real ones
        run = getattr(importlib.import_module(task["module"]), task["function"])
        with planning():
            planned = run(None, task["input"], lambda **f: None)
            paths = [str(path) for path in planned.paths]
            if not paths or not all(inside(path, task["folder"]) for path in paths):
                raise PermissionError("the change would touch a file outside the throwaway folder")
            send("planned", paths)
            sys.stdin.readline()
            declared = {_real(path) for path in paths}
            with _limited((lambda path: _real(path) in declared, _FORBIDDEN + _LOADING, False)):
                send("done", json.loads(json.dumps(planned.apply())))
                threading.Event().wait()  # stay limited until the parent ends this process
    except BaseException as error:
        send("failed", f"{type(error).__name__}: {error}")


def _contents(folder):
    return {os.path.normcase(p): p.read_bytes() if p.is_file() else None
            for p in Path(folder).rglob("*")}


def test_change(capability, make_input, is_right):
    """Try a change without a yes, in a throwaway folder made here. Only rex.probe calls this.

    The caller can't choose the folder. Return None if it passed, or else the reason.
    """
    if capability.risk != "write" or not capability.files_only:
        raise PermissionError("only a change to files can be tested without a yes")
    with tempfile.TemporaryDirectory(prefix="REX sandbox ") as temp:
        folder = os.path.realpath(temp)
        _label_low(folder)
        module = sys.modules[capability.run.__module__]
        task = {"module": module.__name__, "function": capability.run.__qualname__,
                "input": make_input(Path(folder)), "folder": folder,
                "module_root": module_root(module)}    # REX's folder, for REX's own jobs
        before = _contents(folder)
        # Plain JSON through pipes: the test process gets no handle to this process, and
        # nothing it sends back is run here.
        process = subprocess.Popen(
            python("from rex.sandbox import _child; _child()"),
            stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
            encoding="utf-8", cwd=ROOT,
            creationflags=subprocess.CREATE_NO_WINDOW)
        late = threading.Event()
        timer = threading.Timer(SECONDS, lambda: (late.set(), process.kill()))
        timer.start()

        def ask(message):
            try:
                process.stdin.write(message + "\n")
                process.stdin.flush()
            except OSError:
                pass  # it has ended already; the empty answer below says so
            answer = process.stdout.readline()
            if answer:
                return json.loads(answer)
            code = process.wait()
            return "failed", ("it took too long" if late.is_set()
                              else f"the test stopped with exit code {code}")
        try:
            step, value = ask(json.dumps(task))
            if step != "planned":
                return value
            declared = {_real(path) for path in value}
            if _contents(folder) != before:
                return "it changed something before it was allowed to"
            step, value = ask("go")
            if step != "done":
                return value
            after = _contents(folder)
            changed = {p for p in before.keys() | after.keys()
                       if p not in before or p not in after or before[p] != after[p]}
            if not changed <= declared:
                return "it changed a file that it did not declare"
            return None if is_right(Path(folder), value) else "it gave a wrong answer"
        finally:
            timer.cancel()
            process.kill()
            process.wait()
            process.stdout.close()
            try:
                process.stdin.close()
            except OSError:
                pass
