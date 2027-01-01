"""Measurements on stand-ins. No model, server installation or graphics card needed."""
import os
import subprocess
import sys
import time
import unittest
from contextlib import ExitStack, contextmanager
from unittest import mock

import win32api
import win32con
import win32event
import win32job

from bench import measure

MB = 1024 * 1024


def prepare(data):
    def load():
        if not sys.flags.isolated:
            raise RuntimeError
        return bytearray(data * MB)

    def answer(block):
        return len(block)

    return load, answer, [answer, answer]


def noisy(text):
    print(text, flush=True)
    os.write(1, text.encode())

    def fail(loaded):
        raise LookupError(text)

    return lambda: text, len, [fail]


# The server waits for its own child to touch all the pages before reporting ready.
SERVER = """
import subprocess, sys
work = "import time; held = bytearray(64 << 20); print('ready', flush=True); time.sleep(60)"
child = subprocess.Popen([sys.executable, '-I', '-B', '-c', work], stdout=subprocess.PIPE,
                         creationflags=subprocess.DETACHED_PROCESS)
print(child.stdout.readline().decode().strip(), flush=True)
child.wait()
"""


def server(hang):
    stub_drivers()

    process = subprocess.Popen(
        [sys.executable, "-I", "-B", "-c", SERVER], stdout=subprocess.PIPE,
        creationflags=subprocess.DETACHED_PROCESS)
    with process.stdout:
        if process.stdout.readline().strip() != b"ready":
            raise RuntimeError

    def answer(process):
        if hang:
            time.sleep(60)

    return lambda: process, lambda process: None, [answer], None, lambda p: 123


def time_only(data):
    def unexpected(*args):
        raise AssertionError

    measure.memory = unexpected
    measure.nvidia_used = unexpected
    measure._tree_ram = unexpected
    measure._pdh = unexpected
    return (*prepare(data), None, unexpected)


def memory_only(data):
    def unexpected(*args, **kwargs):
        raise AssertionError

    stub_drivers()
    measure.timing = unexpected
    return prepare(data)


def stub_drivers():
    measure.nvidia_used = lambda: None
    measure._pdh = lambda pids, field: None


WORK = {"block": memory_only, "time": time_only, "server": server, "error": noisy}


class Processes(unittest.TestCase):
    def setUp(self):
        self.enterContext(mock.patch.object(measure, "REGISTRY", "tests.test_measure"))

    def test_memory_of_the_worker(self):
        small = measure.run("block", 1, mode="memory", timeout=15)
        big = measure.run("block", 200, mode="memory", timeout=15)
        for result in (small, big):
            self.assertNotIn("error", result)
            self.assertEqual(result["process"], result["tree"])
            self.assertGreater(result["free_before"], 0)
            self.assertGreater(result["free_after"], 0)
            self.assertEqual(set(result["torch"].values()), {None})
            self.assertEqual(result["server"], {"size_vram": None})
            self.assertNotIn("first", result)
        for key in ("PeakWorkingSetSize", "PrivateUsage"):
            self.assertLess(small["process"][key], 80 * MB)
            difference = big["process"][key] - small["process"][key]
            self.assertTrue(175 * MB < difference < 225 * MB, (key, difference))

    def capture_processes(self, job):
        handles = []
        for pid in win32job.QueryInformationJobObject(job, win32job.JobObjectBasicProcessIdList):
            handle = win32api.OpenProcess(win32con.SYNCHRONIZE, False, pid)
            self.addCleanup(handle.Close)
            handles.append(handle)
        return handles

    def assert_ended(self, handles, count):
        self.assertEqual(len(handles), count)
        for handle in handles:
            status = win32event.WaitForSingleObject(handle, 2000)
            self.assertEqual(status, win32event.WAIT_OBJECT_0)

    def test_includes_the_servers_child(self):
        handles = []
        closing = measure.closing

        @contextmanager
        def observe(resource):
            with closing(resource):
                yield resource
                # Only the job closes after the worker exits.
                if resource is job.return_value:
                    handles.extend(self.capture_processes(resource))

        with mock.patch.object(win32job, "CreateJobObject",
                               return_value=win32job.CreateJobObject(None, "")) as job, \
                mock.patch.object(measure, "closing", observe):
            result = measure.run("server", False, mode="memory", timeout=15)
        self.assertNotIn("error", result)
        self.assert_ended(handles, 2)
        self.assertEqual(result["server"], {"size_vram": 123})
        for key in ("PeakWorkingSetSize", "PrivateUsage"):
            extra = result["tree"][key] - result["process"][key]
            self.assertTrue(64 * MB <= extra < 150 * MB, (key, extra))

    def test_timeout_ends_all_three_processes(self):
        handles = []
        terminate = win32job.TerminateJobObject

        def observe(job, code):
            try:
                handles.extend(self.capture_processes(job))
            finally:
                terminate(job, code)

        with mock.patch.object(win32job, "TerminateJobObject", observe):
            start = time.monotonic()
            result = measure.run("server", True, mode="time", timeout=6)
            self.assertLess(time.monotonic() - start, 14)
        self.assertEqual(result, {"error": "TimeoutExpired"})
        self.assert_ended(handles, 3)

    def test_time_alone(self):
        result = measure.run("time", 1, mode="time", timeout=10)
        self.assertEqual(set(result), {"load", "answers", "first", "repeats"}, result)
        self.assertEqual(len(result["answers"]), 2)

    def test_only_the_error_kind(self):
        result = measure.run("error", "private \u2603", mode="time", timeout=10)
        self.assertEqual(result, {"error": "LookupError"})

    def test_bad_request(self):
        for timeout in (0, -1, float("inf")):
            self.assertEqual(measure.run("time", 1, mode="time", timeout=timeout),
                             {"error": "ValueError"})
        for options in ({"mode": "both"}, {"mode": "time", "repeats": 0}):
            self.assertEqual(measure.run("block", 0, timeout=1, **options),
                             {"error": "ValueError"})

    def test_import_in_a_fresh_process(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from bench import measure
if {'torch', 'transformers', 'sentence_transformers'}.intersection(sys.modules):
    sys.exit(1)
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", code, str(measure.ROOT)],
                       timeout=10, check=True, creationflags=subprocess.CREATE_NO_WINDOW)


class Readings(unittest.TestCase):
    def test_server_reading(self):
        loaded = object()
        with mock.patch.object(measure, "nvidia_used", return_value=None), \
                mock.patch.object(measure, "_pdh", return_value=None), \
                mock.patch.object(win32job, "QueryInformationJobObject", return_value=[]):
            for value in (0, 42, True, -1, 1.5, "42", RuntimeError()):
                with self.subTest(value=value):
                    reading = mock.Mock(side_effect=[value])
                    result = measure.memory(lambda: loaded, bool, [bool, bool], None, reading)
                    reading.assert_called_once_with(loaded)
                    expected = value if value in (0, 42) else None
                    self.assertEqual(result["server"], {"size_vram": expected})

    def test_empty_answers(self):
        with self.assertRaises(ValueError):
            measure.timing(self.fail, self.fail, [], repeats=1)
        with self.assertRaises(ValueError):
            measure.memory(self.fail, self.fail, [])

    def test_times_and_waits(self):
        events = []
        durations = [11, 31, 7, 1, 5, 3, 21, 2, 8, 10, 12]
        clock = iter(t for i, d in enumerate(durations) for t in (100*i, 100*i + d))

        def tick():
            events.append("clock")
            return next(clock)

        def load():
            events.append("load")
            return "loaded"

        def answer(loaded, name):
            self.assertEqual(loaded, "loaded")
            events.append(name)
            return "private"

        answers = [lambda x: answer(x, "a"), lambda x: answer(x, "b")]
        with mock.patch.object(time, "perf_counter", tick):
            result = measure.timing(load, lambda loaded: events.append("warm"), answers,
                                    lambda: events.append("wait"), repeats=4)
        self.assertEqual(result, {
            "load": 11, "answers": [{"first": 31, "median": 4, "slowest": 7},
                                    {"first": 21, "median": 9, "slowest": 12}],
            "first": {"median": 26, "slowest": 31},
            "repeats": {"median": 6, "slowest": 12}})
        self.assertEqual(events, ["wait", "clock", "load", "wait", "clock", "warm"]
                         + ["wait", "clock", "a", "wait", "clock"] * 5
                         + ["wait", "clock", "b", "wait", "clock"] * 5)

    def test_card_readings(self):
        with mock.patch.object(subprocess, "check_output") as read:
            for raw in (b"N/A", b"", b"3\nN/A", b"-1", b"1.2", b"0 MiB", b"\xff"):
                read.return_value = raw
                self.assertIsNone(measure.nvidia_used(), raw)
            read.return_value = b"0\r\n"
            self.assertEqual(measure.nvidia_used(), 0)
            read.return_value = b" 12\n3\n"
            self.assertEqual(measure.nvidia_used(), 15 * MB)
            read.side_effect = FileNotFoundError
            self.assertIsNone(measure.nvidia_used())
            read.side_effect = subprocess.TimeoutExpired("nvidia-smi", 5)
            self.assertIsNone(measure.nvidia_used())

    def test_windows_counters(self):
        with mock.patch.object(measure, "win32pdh") as pdh:
            pdh.error = OSError
            pdh.counter_status_error = ValueError
            pdh.GetFormattedCounterArray.return_value = {
                "pid_12_a": 15, "pid_12_b": 23, "pid_123_c": 92, "pid_8_a": 0, "pid_9_a": 3}
            self.assertEqual(measure._pdh({12, 9}, "Shared Usage"), 41)
            pdh.AddEnglishCounter.assert_called_with(
                pdh.OpenQuery.return_value, r"\GPU Process Memory(*)\Shared Usage")
            self.assertEqual(measure._pdh({8}, "Dedicated Usage"), 0)
            self.assertIsNone(measure._pdh({1}, "Dedicated Usage"))
            pdh.GetFormattedCounterArray.side_effect = ValueError
            self.assertIsNone(measure._pdh({8}, "Shared Usage"))
            self.assertEqual(pdh.CloseQuery.call_count, 4)
            pdh.GetFormattedCounterArray.side_effect = None
            for value in (-1, 1.5):
                pdh.GetFormattedCounterArray.return_value = {"pid_8_a": 5, "pid_8_b": value}
                self.assertIsNone(measure._pdh({8}, "Shared Usage"))

    def test_peaks_and_changes_while_loaded(self):
        cuda = mock.Mock()
        cuda.mem_get_info.side_effect = [(1000, 2000), (600, 2000)]
        cuda.max_memory_allocated.return_value = 300
        cuda.max_memory_reserved.return_value = 350

        def load():
            cuda.reset_peak_memory_stats.assert_called_once_with()
            cuda.load()
            return "loaded"

        with ExitStack() as stack:
            stack.enter_context(mock.patch.dict(sys.modules, torch=mock.Mock(cuda=cuda)))
            stack.enter_context(mock.patch.object(measure, "nvidia_used", side_effect=[81, 80]))
            stack.enter_context(mock.patch.object(measure, "_pdh", return_value=None))
            stack.enter_context(mock.patch.object(measure, "_tree_ram", return_value=({}, {})))
            stack.enter_context(mock.patch.object(win32job, "QueryInformationJobObject",
                                                  return_value=(1,)))
            cuda.is_initialized.return_value = False
            cpu = measure.memory(lambda: 0, bool, [bool])
            cuda.mem_get_info.assert_not_called()
            cuda.reset_peak_memory_stats.assert_not_called()
            self.assertEqual(set(cpu["torch"].values()), {None})
            measure.nvidia_used.side_effect = [81, 80]
            result = measure.memory(load, cuda.warm, [cuda.a, cuda.b], cuda.synchronize)
            calls = list(cuda.mock_calls)
            measure.nvidia_used.side_effect = [81, 80]
            cuda.mem_get_info.side_effect = [(1000, 2000), RuntimeError()]
            failed = measure.memory(lambda: 0, bool, [bool], cuda.synchronize)
            self.assertEqual(cuda.mem_get_info.call_count, 4)
            self.assertIsNone(failed["torch"]["used_change"])
        self.assertEqual(calls, [
            mock.call.is_initialized(), mock.call.mem_get_info(),
            mock.call.reset_peak_memory_stats(), mock.call.load(), mock.call.warm("loaded"),
            mock.call.a("loaded"), mock.call.b("loaded"),
            mock.call.synchronize(), mock.call.mem_get_info(), mock.call.max_memory_allocated(),
            mock.call.max_memory_reserved()])
        self.assertEqual(result["torch"], {"max_memory_allocated": 300,
                                          "max_memory_reserved": 350, "used_change": 400})
        self.assertEqual(result["nvidia-smi"], {"used_change": -1})
        self.assertIsNone(measure._change(None, 1))
        self.assertIsNone(measure._change(1, None))
