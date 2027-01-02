"""Exercise the real pipes, jobs and loopback connections with a stand-in only."""
import ctypes
import json
import os
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import _winapi
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path
from unittest import mock

import win32api
import win32con
import win32event
import win32job
import win32process


def stand_in(mode):
    root = Path(os.environ["USERPROFILE"])
    home = root / ".ollama"
    logs = Path(os.environ["LOCALAPPDATA"]) / "Ollama"
    host, port = os.environ["OLLAMA_HOST"].split(":")

    def record(event):
        with (root / "events").open("a") as file:
            print(event, file=file)

    if mode == "foreign":
        print("Ollama cloud disabled: true", flush=True)
        time.sleep(60)
        return
    if mode == "child":
        child = subprocess.Popen([sys.executable, "-I", "-B", __file__, "normal"],
                                 stdout=sys.stdout, stderr=sys.stderr,
                                 creationflags=subprocess.DETACHED_PROCESS)
        child.wait()
        return
    if mode != "outsider":
        subprocess.Popen([sys.executable, "-I", "-B", "-c", "import time; time.sleep(60)"],
                         creationflags=subprocess.DETACHED_PROCESS)

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args):
            pass

        def do_GET(self):
            record(self.path)
            if self.path == "/api/version":
                self.answer({"version": "test"})
            elif self.path == "/api/tags":
                names = ["tiny:latest", "other", "tiny:cloud", "cloud:latest", "tiny:7b-cloud",
                         "tiny:CLOUD", "example.org/tiny", "host:80/tiny", "x/y/z",
                         "ns/tiny:q4", "ns.x/tiny", "a/b/tiny", "NS/tiny"]
                if (root / "removed").exists():
                    names = []
                self.answer({"models": [{"name": name} for name in names] +
                             [{"name": "remote", "remote_host": "elsewhere"},
                              {"name": "far", "remote_model": "elsewhere"}]})
            elif self.path == "/api/ps":
                rows = []
                if self.server.loaded:
                    rows = [{"name": "tiny:latest", "size_vram": self.server.size}]
                    if self.server.unloading and mode != "stuck":
                        self.server.loaded = False
                self.answer({"models": rows})
            else:
                self.send_error(404)

        def do_POST(self):
            if self.path != "/api/chat":
                self.send_error(404)
                return
            data = json.loads(self.rfile.read(int(self.headers["Content-Length"])))
            formatted = "format" in data and data["messages"][-1:] == self.server.marker
            record("formatted canary" if formatted else self.path)
            if data["stream"] is not False or data["model"] != "tiny":
                self.send_error(400)
                return
            if not data["messages"]:
                if data["keep_alive"] == 0:
                    self.server.unloading = True
                else:
                    self.server.loaded = True
                    self.server.size = data.get("options", {}).get("size")
            elif self.server.first:
                self.server.first = False
                self.server.marker = data["messages"]
                record(f"first {data.get('options')}")
                text = data["messages"][0]["content"]
                word, path = text.split()
                if (len(word) < 20 or "\\" not in path or data["keep_alive"] != 0
                        or len(data["messages"]) != 1):
                    self.send_error(400)
                    return
                escaped = json.dumps(path)[1:-1]
                if mode == "stdout":
                    print(word, flush=True)
                if mode == "stderr":
                    sys.stderr.buffer.write(escaped.encode("utf-16-le") + b"x" * (2 << 20))
                    sys.stderr.flush()
                if mode == "split":
                    print(path[:9], end="", flush=True)
                    time.sleep(.06)
                    print(path[9:], flush=True)
                if mode == "log":
                    (logs / "old.log").write_bytes(b"x" * 65530 + escaped.encode())
                if mode == "history":
                    (home / "history").write_bytes(path.encode("utf-16-le"))
                if mode == "manifest":
                    (home / "models/manifest").write_bytes(word.encode("utf-16-be"))
                if mode == "blobs":
                    (home / "models/blobs/data").write_bytes(text.encode())
                if mode == "moved":
                    (Path(os.environ["OLLAMA_MODELS"]) / "manifests/x").write_bytes(word.encode())
                if mode == "moved-blobs":
                    (Path(os.environ["OLLAMA_MODELS"]) / "blobs/data").write_bytes(text.encode())
                if mode in ("late", "later"):
                    self.server.word = word
                if mode == "lingers":       # still listed at the next look after the reply
                    self.server.loaded = self.server.unloading = True
                    self.server.size = 0
            elif formatted:
                if mode == "formatted":
                    (logs / "chat.log").write_text(data["messages"][-1]["content"])
            else:
                if data["messages"] != MESSAGES:
                    self.send_error(400)
                    return
                if mode == "redirect":
                    self.send_response(302)
                    self.send_header("Location", "/unexpected")
                    self.end_headers()
                    return
                if mode == "hang":
                    time.sleep(60)
                if mode == "slow":
                    self.send_response(200)
                    self.end_headers()
                    for _ in range(100):
                        self.wfile.write(b" ")
                        time.sleep(.1)
                if mode == "large":
                    self.answer({"done": True, "message": {"content": "z" * (2 << 20)}})
                    return
                if mode == "unbounded":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"done":true,"message":{"content":"ok"}}')
                    self.wfile.write(b" " * (2 << 20))
                    return
                if mode == "broken":
                    self.send_response(200)
                    self.end_headers()
                    self.wfile.write(b'{"private answer": "private prompt"')
                    return
                if mode == "late":
                    print(self.server.word, flush=True)
                    time.sleep(.2)
                if mode == "removed":
                    (root / "removed").touch()
                if mode == "later":
                    (logs / "later.log").write_text(self.server.word)
                self.server.loaded = bool(data["keep_alive"])
                self.server.size = data.get("options", {}).get("size")
                if data.get("format") == {"type": "string"}:
                    record("schema")
                if "think" in data:
                    record(f"think {data['think']}")
            self.answer({"done": True, "message": {"content": "reply"}})

        def answer(self, body):
            data = json.dumps(body).encode()
            self.send_response(200)
            self.send_header("Content-Length", str(len(data)))
            self.end_headers()
            self.wfile.write(data)

    with HTTPServer((host, int(port)), Handler) as server:
        server.first = True
        server.marker = None
        server.loaded = server.unloading = False
        keys = {key for key in os.environ if key.startswith("OLLAMA_")
                or key.endswith("_PROXY") or key == "PROXY"}
        expected = {"OLLAMA_HOST", "OLLAMA_NO_CLOUD", "OLLAMA_NOHISTORY",
                    "OLLAMA_MAX_LOADED_MODELS"}
        if (keys - {"OLLAMA_MODELS"} == expected and host == "127.0.0.1"
                and all(os.environ[k] == "1" for k in expected - {"OLLAMA_HOST"})):
            record("clean")
        if "OLLAMA_MODELS" in keys:
            record("models " + os.environ["OLLAMA_MODELS"])
        if mode == "noisy":
            for pipe in (sys.stdout, sys.stderr):
                print("z" * (2 << 20), file=pipe, flush=True)
        if mode == "silent":
            print("Ollama cloud disabled: trueish", flush=True)
        else:
            print('msg="Ollama cloud disabled: true"', file=sys.stderr, flush=True)
        server.serve_forever()


MESSAGES = [{"role": "user", "content": "private prompt"}]

if __name__ == "__main__":
    stand_in(sys.argv[1])
    sys.exit()

from bench import ollama  # noqa: E402


class LocalServer(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        local = self.root / "local"
        (local / "Ollama").mkdir(parents=True)
        (self.root / ".ollama/models/blobs").mkdir(parents=True)
        self.enterContext(mock.patch.dict(os.environ, {
            "LOCALAPPDATA": str(local), "USERPROFILE": str(self.root),
            "Ollama_debug": "1", "OLLAMA_DEBUG_LOG_REQUESTS": "1",
            "OLLAMA_REMOTES": "bad", "oLlAmA_unknown": "bad", "OLLAMA_HOST": "bad",
            "OLLAMA_MODELS": "bad",
            "HTTP_PROXY": "bad", "https_proxy": "bad", "ALL_PROXY": "bad", "NO_PROXY": "*",
            "PROXY": "bad"}))
        self.program = local / "Programs/Ollama/ollama.exe"
        self.handles = []

    def events(self):
        path = self.root / "events"
        return path.read_text().splitlines() if path.exists() else []

    def server(self, mode="normal", timeout=5, models=None):
        command = [sys.executable, "-I", "-B", __file__, mode]
        self.enterContext(mock.patch.object(ollama, "_command", return_value=command))
        return ollama.Server(program=self.program, timeout=timeout, models=models)

    def capture(self, job):
        for pid in win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList):
            handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
            self.addCleanup(handle.Close)
            self.handles.append(handle)

    def ended(self, count=2):
        self.assertEqual(len(self.handles), count)
        for handle in self.handles:
            self.assertEqual(win32event.WaitForSingleObject(handle, 2000),
                             win32event.WAIT_OBJECT_0)

    def test_only_serve(self):
        self.assertEqual(ollama._command(None), [str(self.program), "serve"])
        self.assertEqual(ollama._command(self.program), [str(self.program), "serve"])
        for bad in ("ollama.exe", self.program.with_name("ollama app.exe"),
                    self.root / "ollama.exe"):
            with self.assertRaises(ValueError):
                ollama._command(bad)

    def test_environment_and_child_listener(self):
        with self.server("child") as server:
            self.capture(server.job)
            self.assertEqual(self.events(), ["clean", "/api/version"])
            self.assertEqual(server.canary("tiny"), "not found")
            answer = server.ask("tiny", MESSAGES, {"type": "string"}, {"size": 12}, "1m")
            self.assertEqual(answer, "reply")
            self.assertIn("schema", self.events())
            self.assertEqual(server.graphics("tiny"), 12)
            self.assertIsNone(server.graphics("other"))
            server.unload("tiny")
            self.assertEqual(self.events()[-2:], ["/api/ps", "/api/ps"])
            self.assertIsNone(server.graphics("tiny"))
        self.ended(3)

    def test_start_suspended_in_kill_on_close_job(self):
        create = win32process.CreateProcess
        flags = []

        def observe(*args):
            flags.append(args[5])
            return create(*args)

        with mock.patch.object(win32process, "CreateProcess", observe), self.server() as server:
            self.assertTrue(flags[0] & win32con.CREATE_SUSPENDED)
            limits = win32job.QueryInformationJobObject(
                server.job, win32job.JobObjectExtendedLimitInformation)
            self.assertTrue(limits["BasicLimitInformation"]["LimitFlags"]
                            & win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE)

    def test_outer_job_sees_the_whole_tree(self):
        outer = win32job.CreateJobObject(None, "")
        self.addCleanup(outer.Close)
        assign = win32job.AssignProcessToJobObject

        def nest(job, process):
            assign(outer, process)
            assign(job, process)

        with mock.patch.object(win32job, "AssignProcessToJobObject", nest), self.server():
            self.capture(outer)
        self.ended()

    def test_failed_assignment_ends_suspended_process(self):
        def refuse(job, process):
            pid = win32process.GetProcessId(process)
            handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
            self.addCleanup(handle.Close)
            self.handles.append(handle)
            raise PermissionError

        with mock.patch.object(win32job, "AssignProcessToJobObject", refuse):
            with self.assertRaisesRegex(RuntimeError, "PermissionError"):
                with self.server():
                    self.fail()
        self.ended(1)
        self.assertEqual(self.events(), [])

    def test_full_pipes(self):
        with self.server("noisy") as server:
            self.assertEqual(server.canary("tiny"), "not found")
            for output in server.outputs:
                self.assertLessEqual(len(output.tail), 1024)

    def test_zero_and_unknown(self):
        with self.server() as server:
            self.assertEqual(server.canary("tiny"), "not found")
            for value in (0, -1, True, None, "0"):
                server.ask("tiny", MESSAGES, options={"size": value}, keep_alive=10)
                self.assertEqual(server.graphics("tiny"), 0 if value == 0 else None)
            server.ask("tiny", MESSAGES)
            self.assertIsNone(server.graphics("tiny"))

    def test_before_canary(self):
        with self.server() as server:
            before = self.events()
            with self.assertRaises(RuntimeError):
                server.ask("tiny", MESSAGES)
            self.assertEqual(self.events(), before)

    def test_canary_is_for_one_model(self):
        with self.server() as server:
            server.canary("tiny")
            with self.assertRaises(RuntimeError):
                server.ask("other", MESSAGES)
            self.assertEqual(self.events().count("/api/chat"), 1)

    def test_local_names_only(self):
        for bad in ("tiny:cloud", "cloud:latest", "tiny:7b-cloud", "tiny:CLOUD",
                    "example.org/tiny", "host:80/tiny", "x/y/z", "remote", "far", "missing"):
            with self.subTest(model=bad), self.server() as server:
                with self.assertRaises(RuntimeError):
                    server.canary(bad)
                self.assertNotIn("/api/chat", self.events())

    def test_one_namespace(self):
        with self.server() as server:
            server.deadline = time.monotonic() + 5
            self.assertIsNone(server._local("ns/tiny:q4"))
            for bad in ("ns.x/tiny", "a/b/tiny", "NS/tiny"):       # all of them are listed
                with self.subTest(model=bad), self.assertRaises(ValueError):
                    server._local(bad)

    def test_a_models_folder_of_its_own(self):
        models = self.root / "D models"
        (models / "manifests").mkdir(parents=True)
        (models / "blobs").mkdir()
        # The model folder is checked too, apart from its blobs, and so is Ollama's own.
        for mode, result in (("moved", "found"), ("moved-blobs", "not found"),
                             ("blobs", "not found"), ("manifest", "found")):
            with self.subTest(mode=mode), self.server(mode, models=models) as server:
                self.assertEqual(server.canary("tiny"), result)
        self.assertEqual(self.events().count(f"models {models}"), 4)
        self.assertEqual(self.events().count("clean"), 4)

    def test_models_folder_rules(self):
        good = self.root / "models"
        good.mkdir()
        (self.root / "file").touch()
        link = self.root / "link"
        _winapi.CreateJunction(str(good), str(link))
        self.addCleanup(os.rmdir, link)         # the link only, not the folder it leads to
        for bad in ("models", self.root / "missing", self.root / "file", link,
                    r"\\server\share\models", good / ".." / "models"):
            with self.subTest(folder=bad), self.assertRaises(ValueError):
                ollama.Server(models=bad)
        with mock.patch.object(ollama.win32file, "GetDriveType",
                               return_value=ollama.win32file.DRIVE_REMOTE):
            with self.assertRaises(ValueError):
                ollama.Server(models=good)
        # A network path is refused before anything looks at it.
        with mock.patch.object(ollama.win32file, "GetDriveType", side_effect=AssertionError), \
                mock.patch.object(Path, "is_dir", side_effect=AssertionError):
            for bad in (r"\\server\share\models", "models"):
                with self.subTest(folder=bad), self.assertRaises(ValueError):
                    ollama.Server(models=bad)
        self.assertEqual(ollama.Server(models=good).models, good)

    def test_removed_after_canary(self):
        with self.server("removed") as server:
            server.canary("tiny")
            server.ask("tiny", MESSAGES)
            with self.assertRaises(RuntimeError):
                server.ask("tiny", MESSAGES)
            self.assertEqual(self.events().count("/api/chat"), 2)

    def test_markers(self):
        for mode in ("stdout", "stderr", "split", "log", "history", "manifest"):
            with self.subTest(mode=mode), self.server(mode) as server:
                self.handles.clear()
                self.capture(server.job)
                self.assertEqual(server.canary("tiny"), "found")
                self.ended()
                with self.assertRaises(RuntimeError):
                    server.ask("tiny", MESSAGES)
                if mode in ("log", "history", "manifest"):     # found before the second
                    self.assertNotIn("formatted canary", self.events())

    def test_formatted_canary_checks_the_same_markers(self):
        from bench.matchers import PROMPT, SCHEMA
        options = {"temperature": 0, "seed": 42, "num_gpu": 0}
        with self.server("formatted") as server:
            with mock.patch.object(server, "_request", wraps=server._request) as request:
                self.assertEqual(server.canary("tiny", options), "found")
            plain, formatted = [c.args[1] for c in request.call_args_list
                                if c.args[0] == "/api/chat"]
            self.assertNotIn("format", plain)
            self.assertEqual(formatted["messages"], [{"role": "system", "content": PROMPT},
                                                     *plain["messages"]])
            self.assertEqual(formatted["format"], SCHEMA)
            self.assertEqual(formatted["options"], options)
            self.assertIs(formatted["think"], False)
            self.assertIsNone(server.checked)

    def test_late_output(self):
        with self.server("late") as server:
            self.capture(server.job)
            self.assertEqual(server.canary("tiny"), "not found")
            with self.assertRaises(RuntimeError):
                server.ask("tiny", MESSAGES)
        self.ended()

    def test_the_canary_waits_for_the_unload(self):
        # So the readings before loading are taken with the model unloaded.
        with self.server("lingers") as server:
            self.assertEqual(server.canary("tiny"), "not found")
            self.assertIsNone(server.graphics("tiny"))

    def test_the_words_once_more_at_the_end(self):
        with self.server() as server:
            with self.assertRaises(RuntimeError):
                server.check_again()
        with self.server() as server:
            server.canary("tiny")
            server.ask("tiny", MESSAGES)
            # Both pipes are read to the end, for bytes the watchers haven't read yet. The
            # watchers go on reading meanwhile, so only this thread's reads count.
            drain, here, drained = ollama._Output.drain, threading.get_ident(), []

            def read(output):
                if threading.get_ident() == here:
                    drained.append(output)
                return drain(output)

            with mock.patch.object(ollama._Output, "drain", read):
                self.assertEqual(server.check_again(), "not found")
            self.assertEqual(drained, server.outputs)
            server.ask("tiny", MESSAGES)
        with self.server() as server:
            self.capture(server.job)
            server.canary("tiny")
            server.ask("tiny", MESSAGES)
            server.found.set()          # as a pipe watcher does when it sees the words
            self.assertEqual(server.check_again(), "found")
            self.ended()
        with self.server("later") as server:
            self.handles.clear()
            self.capture(server.job)
            self.assertEqual(server.canary("tiny"), "not found")
            server.ask("tiny", MESSAGES)        # only now is the word written to a log
            self.assertEqual(server.check_again(), "found")
            self.ended()
            with self.assertRaises(RuntimeError):
                server.ask("tiny", MESSAGES)

    def test_an_ollama_outside_the_job(self):
        # One that stays is refused, after a short wait, with a word of its own.
        start = time.monotonic()
        with mock.patch.object(ollama, "START", .3), \
                mock.patch.object(ollama, "processes", return_value={4}):
            with self.assertRaises(ollama.OllamaRunning) as caught:
                with self.server():
                    self.fail()
        self.assertGreaterEqual(time.monotonic() - start, .3)
        self.assertLess(time.monotonic() - start, 3)
        self.assertEqual(str(caught.exception), "OllamaRunning")
        self.assertIsNone(caught.exception.__context__)
        self.assertEqual(self.events(), [])         # nothing was started
        inside = ollama.processes

        def started(prefix="ollama"):       # as if "ollama serve" had started the app too
            return inside(prefix) | ({4} if self.handles else set())

        query = win32job.QueryInformationJobObject

        def observe(job, kind):
            found = query(job, kind)
            if kind == win32job.JobObjectBasicProcessIdList and not self.handles:
                for pid in found:
                    handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
                    self.addCleanup(handle.Close)
                    self.handles.append(handle)
            return found

        with mock.patch.object(ollama, "processes", started), \
                mock.patch.object(win32job, "QueryInformationJobObject", observe):
            with self.assertRaisesRegex(RuntimeError, "PermissionError"):
                with self.server():
                    self.fail()
        self.ended()

    def test_an_ollama_that_goes_in_time(self):
        # As after a worker that ended hard: its job was closed, and its server is going.
        looks = iter([{4}, {4}, {4}])
        with mock.patch.object(ollama, "processes", lambda: next(looks, set())), \
                self.server() as server:
            self.assertEqual(server.canary("tiny"), "not found")
        self.assertEqual(self.events()[0], "clean")

    def test_close_waits_until_the_processes_have_ended(self):
        terminate, query = win32job.TerminateJobObject, win32job.QueryInformationJobObject
        count, listed = (win32job.JobObjectBasicAccountingInformation,
                         win32job.JobObjectBasicProcessIdList)

        def late(job, code):        # as Ollama after a model was on the graphics card
            threading.Timer(.5, terminate, (job, code)).start()

        # The job's count drops a moment before a process has ended. A process can start after
        # the list is read. A listed number can belong to another process by then.
        for case, change in (("count", lambda kind, found: {**found, "ActiveProcesses": 0}
                              if kind == count else found),
                             ("list", lambda kind, found: [] if kind == listed else found),
                             ("number", lambda kind, found: [*found, os.getpid()]
                              if kind == listed else found)):
            with self.subTest(case=case):
                self.handles.clear()
                with self.server() as server:
                    self.capture(server.job)
                    self.assertEqual(server.canary("tiny"), "not found")
                    start = time.monotonic()
                    with mock.patch.object(win32job, "TerminateJobObject", late), \
                            mock.patch.object(win32job, "QueryInformationJobObject",
                                              lambda job, kind: change(kind, query(job, kind))):
                        server.close()
                self.assertGreaterEqual(time.monotonic() - start, .45)
                self.assertLess(time.monotonic() - start, 3)
                self.assertEqual(len(self.handles), 2)
                # Already gone, with no wait. Not listed, only the count: a moment after.
                wait = 200 if case == "list" else 0
                for handle in self.handles:
                    self.assertEqual(win32event.WaitForSingleObject(handle, wait),
                                     win32event.WAIT_OBJECT_0)
                self.assertFalse(server.stack._exit_callbacks)

    def test_processes_that_never_end(self):
        self.enterContext(mock.patch.object(ollama, "END", .5))
        self.enterContext(mock.patch.object(win32job, "TerminateJobObject", lambda job, code: 0))
        with self.assertRaises(ollama.NotEnded):
            with self.server() as server:
                self.capture(server.job)
                start = time.monotonic()
        self.assertGreaterEqual(time.monotonic() - start, .5)
        self.assertLess(time.monotonic() - start, 3)
        self.ended()        # the job's own handle, closed at last, ends them
        # One that started after the list was read is waited for too, as long.
        query = win32job.QueryInformationJobObject
        with self.server() as server:
            unlisted = (lambda job, kind: [] if kind == win32job.JobObjectBasicProcessIdList
                        else query(job, kind))
            start = time.monotonic()
            with mock.patch.object(win32job, "QueryInformationJobObject", unlisted), \
                    self.assertRaises(ollama.NotEnded):
                server.close()
            self.assertLess(time.monotonic() - start, 3)
        # An error on its way out keeps its own word.
        with self.assertRaises(LookupError), self.server():
            raise LookupError
        with self.server("hang") as server:
            server.canary("tiny")
            server.timeout = .6
            with self.assertRaises(RuntimeError) as caught:
                server.ask("tiny", MESSAGES)
            self.assertIs(type(caught.exception), RuntimeError)
            self.assertIsNone(caught.exception.__context__)
        # The canary found on disk stays found.
        with self.server("log") as server:
            self.assertEqual(server.canary("tiny"), "found")
        with self.server("normal") as server:
            self.assertEqual(server.canary("tiny"), "not found")
            (self.root / "local/Ollama/late.log").write_text(server.markers[0])
            self.assertEqual(server.check_again(), "found")

    def test_only_refusals_keep_their_own_class(self):
        with self.server() as server:
            server.canary("tiny")
            broken = RecursionError("private prompt")
            with mock.patch.object(server, "_chat", side_effect=broken), \
                    self.assertRaises(RuntimeError) as caught:
                server.ask("tiny", MESSAGES)
        self.assertIs(type(caught.exception), RuntimeError)
        self.assertEqual(str(caught.exception), "RecursionError")
        self.assertIsNone(caught.exception.__context__)

    def test_processes_by_name(self):
        self.assertIn(os.getpid(), ollama.processes("python"))
        self.assertIn(os.getpid(), ollama.processes("PYTHON"))
        self.assertEqual(ollama.processes("no such program"), set())

    def test_load_and_think(self):
        with self.server() as server:
            with self.assertRaises(RuntimeError):
                server.load("tiny", "1m")
            self.assertNotIn("/api/chat", self.events())
        with self.server() as server:
            server.canary("tiny")
            self.assertIn("first None", self.events())
            server.load("tiny", "1m", {"size": 7})
            self.assertEqual(server.graphics("tiny"), 7)
            server.ask("tiny", MESSAGES, think=False)
            self.assertEqual([e for e in self.events() if "think" in e], ["think False"])

    def test_the_first_request_uses_the_same_options(self):
        # Else a run on the processor alone would first load the model on the graphics card.
        with self.server() as server:
            self.assertEqual(server.canary("tiny", {"num_gpu": 0}), "not found")
            self.assertIn("first {'num_gpu': 0}", self.events())

    def test_clean_files_pass(self):
        (self.root / "local/Ollama/server.log").write_bytes(b"x" * 200_000)
        (self.root / ".ollama/history").write_text("an old line")
        with self.server() as server:
            self.assertEqual(server.canary("tiny"), "not found")

    def test_a_link_is_unknown(self):
        # A junction needs no special rights. Its target could hold anything.
        elsewhere = self.root / "elsewhere"
        elsewhere.mkdir()
        for link in (self.root / "local/Ollama/link", self.root / ".ollama/models/blobs"):
            if link.exists():
                link.rmdir()
            _winapi.CreateJunction(str(elsewhere), str(link))
            with self.subTest(link=link.name), self.server() as server:
                with self.assertRaisesRegex(RuntimeError, "unknown"):
                    server.canary("tiny")
            link.rmdir()

    def test_an_interrupted_close_ends_the_rest(self):
        server = self.server()
        with server:
            self.capture(server.job)
            handle = server.job
            with mock.patch.object(server.stack, "close", side_effect=KeyboardInterrupt):
                with self.assertRaises(KeyboardInterrupt):
                    server.close()
            self.assertTrue(handle.handle)
            server.close()
            self.assertFalse(handle.handle)
        self.ended()

    def test_skip_blobs_only(self):
        with self.server("blobs") as server:
            self.assertEqual(server.canary("tiny"), "not found")

    def test_unreadable_is_unknown(self):
        (self.root / ".ollama/history").touch()
        with self.server() as server:
            with mock.patch.object(Path, "open", side_effect=PermissionError("private prompt")):
                with self.assertRaisesRegex(RuntimeError, "unknown"):
                    server.canary("tiny")
            with self.assertRaises(RuntimeError):
                server.ask("tiny", MESSAGES)
            self.assertEqual(self.events().count("/api/chat"), 1)

    def test_no_cloud_confirmation(self):
        terminate = win32job.TerminateJobObject

        def observe(job, code):
            self.capture(job)
            terminate(job, code)

        with mock.patch.object(win32job, "TerminateJobObject", observe):
            with self.assertRaisesRegex(RuntimeError, "TimeoutError"):
                with self.server("silent", timeout=1):
                    self.fail()
        self.assertEqual(self.events(), ["clean"])
        self.ended()

    def test_wildcard_listener_even_alongside_our_loopback(self):
        server = ollama.Server()
        server.port = 12345
        server.offline.set()
        server.deadline = time.monotonic() + 5
        local = int.from_bytes(socket.inet_aton(ollama.HOST), "little")

        def table(data, size, *args):
            rows = b"".join(struct.pack("<6I", 2, addr, socket.htons(server.port), 0, 0, pid)
                            for addr, pid in listeners)
            size._obj.value = len(rows) + 4
            if len(data) < len(rows) + 4:
                return 122
            data.raw = struct.pack("<I", len(listeners)) + rows
            return 0

        with mock.patch.object(ctypes.windll.iphlpapi, "GetExtendedTcpTable", table), \
                mock.patch.object(win32job, "QueryInformationJobObject", return_value=[7]):
            listeners = [(local, 7)]
            server._check()
            for listeners in ([(0, 7)], [(local, 7), (0, 7)], [(local, 7), (0, 8)]):
                with self.subTest(listeners=listeners), self.assertRaises(PermissionError):
                    server._check()

    def test_our_connection_must_come_from_loopback(self):
        server = ollama.Server()
        server.port, client = 12345, 23456
        server.offline.set()
        server.deadline = time.monotonic() + 5
        local = int.from_bytes(socket.inet_aton(ollama.HOST), "little")
        other = int.from_bytes(socket.inet_aton("10.0.0.5"), "little")

        def table(data, size, *args):
            rows = b"".join(struct.pack("<6I", 5, local, socket.htons(server.port), remote,
                                        socket.htons(client), 7) for remote in remotes)
            size._obj.value = len(rows) + 4
            if len(data) < len(rows) + 4:
                return 122
            data.raw = struct.pack("<I", len(remotes)) + rows
            return 0

        with mock.patch.object(ctypes.windll.iphlpapi, "GetExtendedTcpTable", table), \
                mock.patch.object(win32job, "QueryInformationJobObject", return_value=[7]):
            remotes = [local]
            server._check(client)
            remotes = [other]
            with self.assertRaises(PermissionError):
                server._check(client)

    def test_foreign_listener(self):
        start = ollama._start

        def occupy(job, command, port, stack, **options):
            other = subprocess.Popen([sys.executable, "-I", "-B", __file__, "outsider"],
                                     env=ollama._environment(port), stderr=subprocess.PIPE,
                                     creationflags=subprocess.CREATE_NO_WINDOW)
            self.addCleanup(other.stderr.close)
            self.addCleanup(other.wait, 5)
            self.addCleanup(other.kill)
            self.assertTrue(other.stderr.readline())
            return start(job, command, port, stack, **options)

        with mock.patch.object(ollama, "_start", occupy):
            with self.assertRaisesRegex(RuntimeError, "PermissionError"):
                with self.server("foreign"):
                    self.fail()
        self.assertEqual(self.events(), ["clean"])

    def test_recheck_connected_socket(self):
        owners = ollama._owners
        with self.server() as server:
            def wrong(port, client=0):
                return {os.getpid()} if client else owners(port)

            with mock.patch.object(ollama, "_owners", wrong):
                with self.assertRaises(RuntimeError):
                    server.canary("tiny")
            self.assertEqual(self.events(), ["clean", "/api/version"])

    def test_paths_and_proxy(self):
        with mock.patch.object(ollama.urllib.request, "getproxies", side_effect=AssertionError):
            with self.server() as server:
                for name in ("pull", "push", "create", "copy", "delete", "chat?x"):
                    with self.assertRaises(ValueError):
                        server._request("/api/" + name)
                self.assertEqual(self.events(), ["clean", "/api/version"])

    def test_bad_replies_stop_tree_and_stay_private(self):
        for mode in ("redirect", "large", "unbounded", "broken", "hang", "slow"):
            with self.subTest(mode=mode):
                self.handles.clear()
                with self.server(mode) as server:
                    self.capture(server.job)
                    server.canary("tiny")
                    server.timeout = .6
                    chats = self.events().count("/api/chat")
                    start = time.monotonic()
                    with self.assertRaises(RuntimeError) as caught:
                        server.ask("tiny", MESSAGES)
                    self.assertLess(time.monotonic() - start, 3)
                    self.assertEqual(self.events().count("/api/chat"), chats + 1)
                    error = caught.exception
                    self.assertIsNone(error.__context__)
                    self.assertRegex(str(error), r"^[A-Za-z]+$")
                    for secret in ("private", "reply", *server.markers):
                        self.assertNotIn(secret, repr(error) + repr(server))
                    self.assertNotIn("/unexpected", self.events())
                self.ended()

    def test_unload_timeout(self):
        with self.server("stuck") as server:
            self.capture(server.job)
            server.canary("tiny")
            server.ask("tiny", MESSAGES, keep_alive=30)
            server.timeout = .5
            with self.assertRaises(RuntimeError):
                server.unload("tiny")
        self.ended()

    def test_caller_error(self):
        with self.assertRaises(LookupError):
            with self.server() as server:
                self.capture(server.job)
                raise LookupError
        self.ended()
