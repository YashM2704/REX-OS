"""One local server per worker. Use it from one thread, inside a with statement."""
import ctypes
import http.client
import json
import math
import os
import re
import secrets
import socket
import stat
import subprocess
import threading
import time
import urllib.request
from contextlib import ExitStack
from functools import wraps
from pathlib import Path

import win32api
import win32con
import win32event
import win32file
import win32job
import win32pipe
import win32process

HOST = "127.0.0.1"
LOOPBACK = int.from_bytes(socket.inet_aton(HOST), "little")
LIMIT = 1 << 20
BLOCK = 64 << 10
OFFLINE = re.compile(rb'Ollama cloud disabled: true"?\r?\n')
END = 15        # seconds for the server's processes to end once it is stopped
START = 5       # seconds for an Ollama process that was just ended to go, before refusing


def _command(program):
    expected = Path(os.environ["LOCALAPPDATA"]) / "Programs/Ollama/ollama.exe"
    if not expected.is_absolute() or (program is not None and Path(program) != expected):
        raise ValueError
    return [str(expected), "serve"]


def _folder(models):
    """A folder for the models instead of Ollama's own: on a local drive, already there, and
    reached without a link."""
    if models is None:
        return None
    path = Path(models)
    if (not re.fullmatch(r"[a-zA-Z]:\\", path.anchor)
            or win32file.GetDriveType(path.anchor) != win32file.DRIVE_FIXED
            or not path.is_dir() or path.resolve(strict=True) != path):
        raise ValueError
    return path


def _environment(port, models=None):
    env = {k: v for k, v in os.environ.items()
           if not k.upper().startswith("OLLAMA_") and not k.upper().endswith("_PROXY")
           and k.upper() != "PROXY"}
    env = dict(env, OLLAMA_HOST=f"{HOST}:{port}", OLLAMA_NO_CLOUD="1",
               OLLAMA_NOHISTORY="1", OLLAMA_MAX_LOADED_MODELS="1")
    if models is not None:
        env["OLLAMA_MODELS"] = str(models)
    return env


def _start(job, command, port, stack, models=None):
    # A running server could start a child before the job gets it. Start suspended.
    with ExitStack() as ends:
        def pipe(stdin=False):
            read, write = win32pipe.CreatePipe(None, 0)
            parent, child = (write, read) if stdin else (read, write)
            (ends if stdin else stack).callback(parent.Close)
            ends.callback(child.Close)
            win32api.SetHandleInformation(child, win32con.HANDLE_FLAG_INHERIT, 1)
            return parent, child

        info = win32process.STARTUPINFO()
        info.dwFlags = win32con.STARTF_USESTDHANDLES
        _, info.hStdInput = pipe(stdin=True)
        out, info.hStdOutput = pipe()
        err, info.hStdError = pipe()
        flags = (win32con.CREATE_SUSPENDED | subprocess.DETACHED_PROCESS
                 | win32con.CREATE_UNICODE_ENVIRONMENT)
        process, thread, _, _ = win32process.CreateProcess(
            command[0], subprocess.list2cmdline(command), None, None, True, flags,
            _environment(port, models), None, info)
        ends.callback(process.Close)
        ends.callback(thread.Close)
        try:
            win32job.AssignProcessToJobObject(job, process)
            win32process.ResumeThread(thread)
        except BaseException:
            win32api.TerminateProcess(process, 1)
            raise
    return out, err


def _owners(port, client=0):
    """Windows TCP rows for the listener, or the server end of this connection."""
    size = ctypes.c_ulong()
    table = ctypes.windll.iphlpapi.GetExtendedTcpTable
    # TCP_TABLE_OWNER_PID_ALL. The number of sockets can change between calls.
    for _ in range(5):
        data = ctypes.create_string_buffer(size.value)
        result = table(data, ctypes.byref(size), False, socket.AF_INET, 5, 0)
        if result == 0:
            break
        if result != 122:  # ERROR_INSUFFICIENT_BUFFER
            raise OSError
    else:
        raise OSError
    count = ctypes.c_ulong.from_buffer(data).value
    rows = ((ctypes.c_ulong * 6) * count).from_buffer(data, 4)
    state = 5 if client else 2  # ESTABLISHED or LISTEN
    return {(pid, address) for status, address, number, remote, other, pid in rows
            if status == state and number & 0xffff == socket.htons(port)
            and (not client or (remote == LOOPBACK and other & 0xffff == socket.htons(client)))}


class _Local(urllib.request.HTTPHandler):
    def __init__(self, check):
        super().__init__()
        self.check = check

    def http_open(self, request):
        class Connection(http.client.HTTPConnection):
            def connect(connection):
                super().connect()
                # A different listener could win the port between the check and connect.
                self.check(connection.sock.getsockname()[1])

        return self.do_open(Connection, request)


class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None


def _patterns(markers):
    return {form.encode(codec) for marker in markers
            for form in (marker, json.dumps(marker)[1:-1])
            for codec in ("utf-8", "utf-16-le", "utf-16-be")}


class _Output:
    def __init__(self, pipe, server):
        self.pipe = pipe
        self.server = server
        self.tail = b""
        self.lock = threading.Lock()

    def drain(self):
        # A final drain after the reply also sees bytes the thread hasn't read yet.
        with self.lock:
            left = win32pipe.PeekNamedPipe(self.pipe, 0)[1]
            if not left:
                return False
            while left:
                _, chunk = win32file.ReadFile(self.pipe, min(BLOCK, left))
                left -= len(chunk)
                data = self.tail + chunk
                if OFFLINE.search(data):
                    self.server.offline.set()
                if any(pattern in data for pattern in self.server.patterns):
                    self.server.found.set()
                    win32job.TerminateJobObject(self.server.job, 1)
                    return
                self.tail = data[-self.server.overlap:]
            return True

    def run(self):
        try:
            while not self.server.stop.is_set():
                if not self.drain():
                    self.server.stop.wait(.005)
        except Exception:
            self.server.failed.set()


class _Entry(ctypes.Structure):
    _fields_ = [("size", ctypes.c_ulong), ("usage", ctypes.c_ulong), ("pid", ctypes.c_ulong),
                ("heap", ctypes.c_size_t), ("module", ctypes.c_ulong), ("threads", ctypes.c_ulong),
                ("parent", ctypes.c_ulong), ("priority", ctypes.c_long), ("flags", ctypes.c_ulong),
                ("name", ctypes.c_wchar * 260)]


def processes(prefix="ollama"):
    """The ids of the running processes whose program name starts with prefix. Only the
    snapshot's names are read: no process is opened."""
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.CreateToolhelp32Snapshot.restype = ctypes.c_void_p
    snapshot = kernel.CreateToolhelp32Snapshot(2, 0)      # TH32CS_SNAPPROCESS
    if snapshot in (None, ctypes.c_void_p(-1).value):
        raise OSError
    try:
        entry = _Entry()
        entry.size = ctypes.sizeof(entry)
        found = set()
        more = kernel.Process32FirstW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        while more:
            if entry.name.casefold().startswith(prefix.casefold()):
                found.add(entry.pid)
            more = kernel.Process32NextW(ctypes.c_void_p(snapshot), ctypes.byref(entry))
        if ctypes.get_last_error() != 18:                  # ERROR_NO_MORE_FILES
            raise OSError
        return found
    finally:
        kernel.CloseHandle(ctypes.c_void_p(snapshot))


def _others():
    """The Ollama processes still there after up to START seconds. One whose job was closed as
    its worker ended hard can take a moment to go. One that stays is refused."""
    until = time.monotonic() + START
    while (found := processes()) and time.monotonic() < until:
        time.sleep(.05)
    return found


def _stop(job):
    """End the job's processes and wait until they are gone, at most END seconds. Ollama
    and its runners can take a moment to end, longer after a model was on the graphics card.
    The job's count drops a moment before a process has ended, so wait on the processes."""
    handles = []
    try:
        for pid in win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList):
            try:
                handle = win32api.OpenProcess(
                    win32con.SYNCHRONIZE | win32con.PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
            except win32api.error:
                continue        # gone already
            handles.append(handle)
            if not win32job.IsProcessInJob(handle, job):       # the number was used again
                handles.pop().Close()
        win32job.TerminateJobObject(job, 1)
        until = time.monotonic() + END
        for handle in handles:
            left = max(0, round((until - time.monotonic()) * 1000))
            if win32event.WaitForSingleObject(handle, left) != win32event.WAIT_OBJECT_0:
                return False
        # One started after the list was read: only the job's count, which drops a moment
        # early. The next start's short wait covers that moment.
        while win32job.QueryInformationJobObject(
                job, win32job.JobObjectBasicAccountingInformation)["ActiveProcesses"]:
            if time.monotonic() >= until:
                return False
            time.sleep(.02)
        return True
    finally:
        for handle in handles:
            handle.Close()


def _files(folder, skip):
    """Every file under folder, except in the folders named in skip."""
    # A walk that silently drops an unreadable directory could give a false pass.
    if folder.lstat().st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError
    for path in folder.iterdir():
        info = path.lstat()
        if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
            raise OSError
        if stat.S_ISDIR(info.st_mode) and path in skip:
            continue
        if stat.S_ISDIR(info.st_mode):
            yield from _files(path, skip)
        else:
            yield path


def _operation(method):
    # Do not chain exceptions. Even a JSON error can hold the entire answer.
    @wraps(method)
    def run(self, *args, **kwargs):
        self.deadline = time.monotonic() + self.timeout
        try:
            return method(self, *args, **kwargs)
        except BaseException as error:
            try:
                self.close()
            except NotEnded:
                pass        # the first failure is the one named; the next start still refuses
            if not isinstance(error, Exception):
                raise
            if method.__name__ in ("canary", "check_again") and self.found.is_set():
                return "found"
            kind = "unknown" if isinstance(error, Unknown) else type(error).__name__
            word = type(error) if isinstance(error, Refused) else RuntimeError
        raise word(kind)
    return run


class Server:
    def __init__(self, program=None, timeout=60, models=None):
        """models: a folder for the models instead of Ollama's own (OLLAMA_MODELS)."""
        if not math.isfinite(timeout) or timeout <= 0:
            raise ValueError
        self.timeout = timeout
        self.program = program
        self.models = _folder(models)
        self.stack = ExitStack()
        self.stop = threading.Event()
        self.failed = threading.Event()
        self.offline = threading.Event()
        self.found = threading.Event()
        self.markers = ("qz" + secrets.token_hex(16), rf"C:\{secrets.token_hex(12)}\sample.txt")
        self.patterns = _patterns(self.markers)
        self.overlap = max(128, max(map(len, self.patterns)))
        self.checked = None
        self.job = None

    @_operation
    def __enter__(self):
        if self.job is not None or self.stop.is_set():
            raise RuntimeError
        self.job = win32job.CreateJobObject(None, "")
        self.stack.callback(self.job.Close)
        info = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(self.job, info)
        limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(self.job, info, limits)
        with socket.socket() as sock:
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            sock.bind((HOST, 0))
            self.port = sock.getsockname()[1]
        if _others():           # the app or a server of yours: never share its folders
            raise OllamaRunning
        self.logs = Path(os.environ["LOCALAPPDATA"]) / "Ollama"
        self.home = Path(os.environ["USERPROFILE"]) / ".ollama"
        pipes = _start(self.job, _command(self.program), self.port, self.stack,
                       models=self.models)
        self.outputs = [_Output(pipe, self) for pipe in pipes]
        for output in self.outputs:
            thread = threading.Thread(target=output.run, daemon=True)
            thread.start()
            self.stack.callback(thread.join)
        self.opener = urllib.request.build_opener(
            urllib.request.ProxyHandler({}), _NoRedirect, _Local(self._check))
        while not self.offline.is_set() or not _owners(self.port):
            self._remaining()
            time.sleep(.02)
        if not self._request("/api/version")["version"]:
            raise ValueError
        # "ollama serve" must start nothing outside the job, such as the Ollama app.
        if not processes() <= set(win32job.QueryInformationJobObject(
                self.job, win32job.JobObjectBasicProcessIdList)):
            raise PermissionError
        return self

    def close(self):
        """Stop the server and wait until its processes have ended, so that the next server
        finds none of them. Raise NotEnded if some are still there after END seconds."""
        # A Ctrl+C can cut this short. Called again, it still ends the rest: the stack gives
        # each callback once, and the job's own handle is the last one.
        self.checked = None
        ended = True
        try:
            if not self.stop.is_set():
                self.stop.set()
                if self.job is not None:
                    ended = _stop(self.job)
        finally:
            self.stack.close()
        if not ended:
            raise NotEnded

    def __exit__(self, kind, *args):
        try:
            self.close()
        except NotEnded:
            if kind is None:        # else the error on its way out is the one named
                raise

    def _remaining(self):
        if self.stop.is_set() or self.failed.is_set() or self.found.is_set():
            raise RuntimeError
        left = self.deadline - time.monotonic()
        if left <= 0:
            raise TimeoutError
        return left

    def _check(self, client=0):
        self._remaining()
        owners = _owners(self.port, client)
        members = win32job.QueryInformationJobObject(
            self.job, win32job.JobObjectBasicProcessIdList)
        allowed = {(pid, LOOPBACK) for pid in members}
        if not self.offline.is_set() or not owners or not owners.issubset(allowed):
            raise PermissionError

    def _request(self, path, body=None):
        if path not in ("/api/version", "/api/tags", "/api/chat", "/api/ps"):
            raise ValueError
        self._check()
        data = None if body is None else json.dumps(body, allow_nan=False).encode("ascii")
        request = urllib.request.Request(f"http://{HOST}:{self.port}{path}", data,
                                         {"Content-Type": "application/json"})
        # A socket timeout alone lets a slow trickle of bytes keep the job alive.
        timer = threading.Timer(self._remaining(), win32job.TerminateJobObject, (self.job, 1))
        try:
            timer.start()
            with self.opener.open(request, timeout=self._remaining()) as reply:
                if reply.status != 200 or (reply.length is not None and reply.length > LIMIT):
                    raise ValueError
                raw = reply.read(LIMIT + 1)
                if len(raw) > LIMIT or reply.length:
                    raise ValueError
        finally:
            timer.cancel()
            if timer.ident is not None:
                timer.join()
        self._remaining()
        return json.loads(raw)

    def _local(self, model):
        # Plain names, or one namespace without a dot or a colon. Two slashes, a dot or a port
        # could introduce a registry host.
        if (not re.fullmatch(r"(?:[a-z0-9][a-z0-9_-]*/)?[a-zA-Z0-9][\w.-]*(?::[\w.-]+)?", model,
                             re.ASCII)
                or re.search(r"(^|[:._-])cloud($|[:._-])", model, re.I)):
            raise ValueError
        for item in self._request("/api/tags")["models"]:
            if item["name"] in (model, model + ":latest"):
                if item.get("remote_host") or item.get("remote_model"):
                    break
                return
        raise ValueError

    def _chat(self, model, messages, schema=None, options=None, keep_alive=0, think=None):
        body = dict(model=model, messages=messages, stream=False, keep_alive=keep_alive)
        if think is not None:
            body["think"] = think
        if schema is not None:
            body["format"] = schema
        if options is not None:
            body["options"] = options
        answer = self._request("/api/chat", body)
        if answer.get("done") is not True:
            raise ValueError
        return answer

    def _empty(self):
        while self._request("/api/ps")["models"] != []:
            time.sleep(min(.05, self._remaining()))

    @_operation
    def canary(self, model, options=None):
        """Check both output pipes and Ollama's folders, skipping only the model blobs.

        Return 'found' or 'not found'. An unreadable file raises an error (unknown).
        """
        from bench.matchers import PROMPT, SCHEMA
        self.checked = None
        user = {"role": "user", "content": " ".join(self.markers)}
        system = {"role": "system", "content": PROMPT}
        self._empty()
        for messages, schema, think in (([user], None, None), ([system, user], SCHEMA, False)):
            self._local(model)
            self._chat(model, messages, schema, options, think=think)
            self._empty()
            if self._on_disk():
                self.found.set()
                self.close()
                return "found"
            for output in self.outputs:
                output.drain()
            self._remaining()
        self.checked = model
        return "not found"

    @_operation
    def check_again(self):
        """At the end, before the server stops: the canary's words once more, in both pipes and
        both folders, since a clean canary shows only what was written by then."""
        if not self.checked:
            raise PermissionError
        for output in self.outputs:
            output.drain()
        if self._on_disk():
            self.found.set()
            self.close()
            return "found"
        self._remaining()
        return "not found"

    def _on_disk(self):
        roots, skip = [self.logs, self.home], {self.home / "models/blobs"}
        if self.models is not None:
            roots.append(self.models)
            skip.add(self.models / "blobs")
        try:
            for root in roots:
                for path in _files(root, skip):
                    self._remaining()
                    with path.open("rb") as file:
                        tail = b""
                        while chunk := file.read(BLOCK):
                            self._remaining()
                            data = tail + chunk
                            if any(pattern in data for pattern in self.patterns):
                                return True
                            tail = data[-self.overlap:]
        except TimeoutError:
            raise
        except OSError:
            raise Unknown
        return False

    @_operation
    def ask(self, model, messages, schema=None, options=None, keep_alive=0, think=None):
        if not self.checked or self.checked != model:
            raise PermissionError
        self._local(model)
        answer = self._chat(model, messages, schema, options, keep_alive, think)
        text = answer["message"]["content"]
        if not isinstance(text, str):
            raise ValueError
        return text

    @_operation
    def load(self, model, keep_alive, options=None):
        """Load it without a word to answer, so that loading can be timed apart."""
        if not self.checked or self.checked != model:
            raise PermissionError
        self._local(model)
        self._chat(model, [], options=options, keep_alive=keep_alive)

    @_operation
    def graphics(self, model):
        for item in self._request("/api/ps")["models"]:
            if item["name"] in (model, model + ":latest"):
                value = item.get("size_vram")
                if type(value) is int and value >= 0:
                    return value
        return None

    @_operation
    def unload(self, model):
        if not self.checked or self.checked != model:
            raise PermissionError
        self._local(model)
        self._chat(model, [])
        self._empty()


class Unknown(Exception):
    """The files could not all be checked."""


class Refused(RuntimeError):
    """A failure with a word of its own: a worker's report gives the class name."""


class OllamaRunning(Refused):
    """An Ollama process that this server did not start is there: the app, or another
    server."""


class NotEnded(Refused):
    """The server's processes had not all ended END seconds after it was stopped."""
