"""Measure one named piece of work per process. Times are seconds, memory is bytes.

bench.matchers.WORK maps names to functions of the input data. Each prepares load(),
warm_up(loaded) and a non-empty list of answer(loaded) functions, one per sentence.
Use a different prompt to warm up. Start a server such as Ollama during preparation,
before load(), so startup is outside load time. It counts in the process tree and
ends with the worker because both are in the same Windows job.
For torch on a graphics card, import it during preparation and pass cuda.synchronize fourth.
Optionally pass reading(loaded) fifth for server graphics bytes, with None fourth if unused.
Keep the loaded objects alive until the last reading. No answer goes back to the caller.
"""
import ctypes
import importlib
import json
import math
import os
import re
import statistics
import subprocess
import sys
import time
from contextlib import closing
from pathlib import Path

import win32api
import win32con
import win32job
import win32pdh
import win32process

ROOT = Path(__file__).resolve().parent.parent
REGISTRY = "bench.matchers"


def run(name, data, *, mode, timeout, repeats=3):
    """Run in 'time' or 'memory' mode. Only the caller chooses the registry and name."""
    try:
        if mode not in ("time", "memory") or not math.isfinite(timeout) or timeout <= 0:
            raise ValueError
        if type(repeats) is not int or repeats < 1:
            raise ValueError
        request = json.dumps([REGISTRY, name, data, mode, repeats], allow_nan=False)
        return _start(request.encode("ascii"), timeout)
    except Exception as error:
        return {"error": type(error).__name__}


def _start(request, timeout, module="measure"):
    """Run bench.<module>.main() in a fresh isolated process, held in a Windows job."""
    if module not in ("measure", "run"):
        raise ValueError
    # The worker waits for stdin. Put it in the job before it can start any work.
    command = [sys.executable, "-I", "-B", "-c",
               f"import sys; sys.path.insert(0, sys.argv[1]); from bench import {module};"
               f" {module}.main()", str(ROOT)]
    # DETACHED_PROCESS avoids charging a new console host to the worker.
    with subprocess.Popen(command, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                          stderr=subprocess.DEVNULL, cwd=ROOT,
                          creationflags=subprocess.DETACHED_PROCESS) as process, \
            closing(win32job.CreateJobObject(None, "")) as job:
        info = win32job.JobObjectExtendedLimitInformation
        limits = win32job.QueryInformationJobObject(job, info)
        limits["BasicLimitInformation"]["LimitFlags"] = win32job.JOB_OBJECT_LIMIT_KILL_ON_JOB_CLOSE
        win32job.SetInformationJobObject(job, info, limits)
        rights = win32con.PROCESS_SET_QUOTA | win32con.PROCESS_TERMINATE
        with closing(win32api.OpenProcess(rights, False, process.pid)) as handle:
            win32job.AssignProcessToJobObject(job, handle)
        try:
            reply, _ = process.communicate(request, timeout=timeout)
        except subprocess.TimeoutExpired:
            win32job.TerminateJobObject(job, 1)
            process.communicate()
            raise
        if process.returncode:
            raise ChildProcessError
        return json.loads(reply)


def main():
    """Keep prints from the work, including native libraries, off the result pipe."""
    with os.fdopen(os.dup(1), "wb") as pipe:
        os.dup2(2, 1)
        sys.stdout.reconfigure(encoding="utf-8")
        try:
            registry, name, data, mode, repeats = json.load(sys.stdin.buffer)
            prepare = importlib.import_module(registry).WORK[name]
            work = prepare(data)
            if mode == "time":
                result = timing(*work, repeats=repeats)
            else:
                result = memory(*work)
        except BaseException as error:
            result = {"error": type(error).__name__}
        pipe.write(json.dumps(result, allow_nan=False).encode("ascii"))


def timing(load, warm_up, answers, synchronize=None, reading=None, *, repeats):
    """Pool individual repeats across sentences, excluding each first run."""
    if not isinstance(answers, list) or not answers:
        raise ValueError

    def summary(times):
        return {"median": statistics.median(times), "slowest": max(times)}

    def timed(call, *args):
        if synchronize is not None:
            synchronize()
        start = time.perf_counter()
        value = call(*args)
        if synchronize is not None:
            synchronize()
        return time.perf_counter() - start, value

    seconds, loaded = timed(load)
    warm_up(loaded)
    rows, firsts, all_runs = [], [], []
    for answer in answers:
        first = timed(answer, loaded)[0]
        runs = [timed(answer, loaded)[0] for _ in range(repeats)]
        rows.append({"first": first, **summary(runs)})
        firsts.append(first)
        all_runs.extend(runs)
    return {"load": seconds, "answers": rows, "first": summary(firsts),
            "repeats": summary(all_runs)}


class _MemoryCounters(ctypes.Structure):
    # PROCESS_MEMORY_COUNTERS_EX adds PrivateUsage to the fields returned by pywin32.
    _fields_ = [("cb", ctypes.c_ulong), ("PageFaultCount", ctypes.c_ulong),
                ("sizes", ctypes.c_size_t * 8), ("PrivateUsage", ctypes.c_size_t)]


def _ram(pid):
    rights = win32con.PROCESS_QUERY_INFORMATION | win32con.PROCESS_VM_READ
    with closing(win32api.OpenProcess(rights, False, pid)) as handle:
        info = win32process.GetProcessMemoryInfo(handle)
        if "PrivateUsage" not in info:
            counters = _MemoryCounters()
            counters.cb = ctypes.sizeof(counters)
            if not ctypes.windll.kernel32.K32GetProcessMemoryInfo(
                    ctypes.c_void_p(int(handle)), ctypes.byref(counters), counters.cb):
                raise ctypes.WinError()
            info["PrivateUsage"] = counters.PrivateUsage
        return {key: info[key] for key in ("PeakWorkingSetSize", "PrivateUsage")}


def _tree_ram(pids):
    """Sum the living processes' own peaks. They need not peak at the same time."""
    own = _ram(os.getpid())
    total = own.copy()
    for pid in set(pids) - {os.getpid()}:
        try:
            child = _ram(pid)
        except (win32api.error, OSError):
            return own, None  # a partial sum would look like a smaller server
        for key in total:
            total[key] += child[key]
    return own, total


def _pdh(pids, field):
    try:
        query = win32pdh.OpenQuery()
        try:
            path = rf"\GPU Process Memory(*)\{field}"
            counter = win32pdh.AddEnglishCounter(query, path)
            win32pdh.CollectQueryData(query)
            flags = win32pdh.PDH_FMT_LARGE | win32pdh.PDH_FMT_NOSCALE
            values = win32pdh.GetFormattedCounterArray(counter, flags)
        finally:
            win32pdh.CloseQuery(query)
    except (win32pdh.error, win32pdh.counter_status_error):
        return None
    # One process can have several entries, one for each adapter.
    readings = []
    for instance, value in values.items():
        match = re.match(r"pid_(\d+)_", instance)
        if match and int(match[1]) in pids:
            if type(value) is not int or value < 0:
                return None
            readings.append(value)
    return sum(readings) if readings else None


def nvidia_used():
    """Sum whole-card readings. One missing card makes the total unknown."""
    program = Path(win32api.GetSystemDirectory()) / "nvidia-smi.exe"
    try:
        output = subprocess.check_output(
            [str(program), "--query-gpu=memory.used", "--format=csv,noheader,nounits"],
            stdin=subprocess.DEVNULL, stderr=subprocess.DEVNULL, timeout=5,
            creationflags=subprocess.CREATE_NO_WINDOW)
        rows = output.splitlines()
        if rows and all(row.strip().isdigit() for row in rows):
            return sum(int(row) for row in rows) * 1024 * 1024
    except (OSError, subprocess.SubprocessError, ValueError):
        pass
    return None


def _torch_read(method):
    try:
        cuda = sys.modules["torch"].cuda
        if method == "mem_get_info":
            return cuda.mem_get_info()[0]
        if method == "reset_peak_memory_stats":
            cuda.reset_peak_memory_stats()
            return True
        return getattr(cuda, method)()
    except Exception:  # absent, CPU build, or the driver cannot give this reading
        return None


def _change(before, after):
    if before is not None and after is not None:
        return after - before
    return None


def _server_bytes(reading, loaded):
    if reading is None:
        return None
    try:
        value = reading(loaded)
    except Exception:
        return None
    return value if type(value) is int and value >= 0 else None


def memory(load, warm_up, answers, synchronize=None, reading=None):
    """Take the second readings while the model and any server are still loaded."""
    if not isinstance(answers, list) or not answers:
        raise ValueError
    free = win32api.GlobalMemoryStatusEx()["AvailPhys"]
    # The nvidia-smi change includes CUDA startup, torch's used_change excludes it.
    # Both measure whole-card changes, so other programs count too.
    idle = nvidia_used()
    # Asking for free graphics memory can itself start CUDA in a CPU-only run.
    graphics = synchronize is not None or _torch_read("is_initialized")
    cuda_free = _torch_read("mem_get_info") if graphics else None
    reset = graphics and _torch_read("reset_peak_memory_stats")
    loaded = load()
    warm_up(loaded)
    for answer in answers:
        answer(loaded)
    if synchronize is not None:
        synchronize()
    remaining = _torch_read("mem_get_info") if cuda_free is not None else None
    pids = set(win32job.QueryInformationJobObject(None, win32job.JobObjectBasicProcessIdList))
    own, tree = _tree_ram(pids)
    return {
        "process": own, "tree": tree,
        "free_before": free, "free_after": win32api.GlobalMemoryStatusEx()["AvailPhys"],
        "torch": {"max_memory_allocated": _torch_read("max_memory_allocated") if reset else None,
                  "max_memory_reserved": _torch_read("max_memory_reserved") if reset else None,
                  "used_change": _change(remaining, cuda_free)},
        "pdh": {"dedicated": _pdh(pids, "Dedicated Usage"),
                "shared": _pdh(pids, "Shared Usage")},
        "nvidia-smi": {"used_change": _change(idle, nvidia_used())},
        "server": {"size_vram": _server_bytes(reading, loaded)},
    }
