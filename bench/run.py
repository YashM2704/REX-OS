"""Run the named matchers on the test sentences and print one report. Nothing runs by default.

    python -m bench.run rules minilm e5-small qwen ollama=<model> [--device cpu|cuda]
                        [--models <folder>]

For each matcher, three fresh workers, one after the other: one scores, one times and one
reads the memory. Each is a fresh "python -I" in a Windows job (bench/measure.py). Only ids,
fixed words and numbers come back: never a sentence, an input or a model's output.

A matcher whose package, model or program is missing is skipped, with a fixed word for why. The
bench never downloads. --models names a folder on a local drive for Ollama's models instead of
its own, as OLLAMA_MODELS. A failed Ollama run stops the whole run, because the canary's words may
have been written somewhere.
"""
import argparse
import importlib
import importlib.util
import json
import math
import os
import sys
from dataclasses import replace
from pathlib import Path
from typing import NamedTuple

import win32api

from bench import measure, ollama, threshold
from bench.score import BAD, CATEGORIES, REASONS, Score, score, total
from rex import router

ROOT = measure.ROOT
REGISTRY = "bench.matchers"


class Matcher(NamedTuple):
    runtime: str
    packages: tuple
    model: str | None
    repeats: int
    timeout: int


TORCH = ("torch", "sentence_transformers")
MATCHERS = {
    "rules": Matcher("REX's rules, Python", (), None, 10, 300),
    "minilm": Matcher("sentence-transformers", TORCH, "sentence-transformers/all-MiniLM-L6-v2",
                      5, 1800),
    "e5-small": Matcher("sentence-transformers", TORCH, "intfloat/multilingual-e5-small", 5, 1800),
    "qwen": Matcher("transformers", ("torch", "transformers", "accelerate"),
                    "Qwen/Qwen2.5-1.5B-Instruct", 3, 3600),
    "ollama": Matcher("Ollama", (), None, 3, 3600),
}


def _tested():
    """(right answer, text) for each decided sentence, and the ids not decided yet."""
    paths = sys.path[:]
    try:
        sys.path.insert(0, str(ROOT / "tests"))
        import expected
        import sentences
        from test_sentences import Look
    finally:
        sys.path[:] = paths
    texts = {said.id: said.text for said in (*sentences.A, *sentences.B)}
    texts.update({right.id: right.text for right in expected.MODEL})
    rights = (*expected.SENTENCES, *expected.MODEL)
    decided = [(right, texts[right.id]) for right in rights if not right.question]
    return decided, tuple(right.id for right in rights if right.question), Look


# --- the score worker: it alone sees the answers, and it keeps them --------------------------

class _Asked:
    """For the rules alone: says only whether the gate let the sentence through."""
    def match(self, text, look, *prior):
        return True


def _calibrate(matcher):
    from bench import examples
    scored = []
    for right, phrases in (*examples.CALIBRATION.items(), (None, examples.CALIBRATION_NO_JOB)):
        for phrase in phrases:
            name, value = matcher.nearest(phrase)
            scored.append((float(value), name, right))
    chosen = threshold.choose(scored)
    matcher.threshold = chosen["threshold"]
    return chosen


# A matcher's own bad failures stay in every count, whatever REX then shows.
OWN = ("sent_to_matcher", "matcher_job", "too_many", "wrong_span")


def _with_own(base, mine):
    own = {word for word in mine.bad if word in OWN or word.startswith(("raw_", "kept_"))}
    if not own:
        return base
    return base._replace(category=BAD, bad=tuple(w for w in REASONS if w in {*base.bad, *own}))


def _counts_of(right, text, rules, found, mine):
    """(fallback, together) from one reply. Fallback: the matcher's buttons if it offers any,
    else the rules' answer. Together: the rules' buttons, then the matcher's new ones."""
    answer = found.answer
    offered = (answer,) if isinstance(answer, router.Job) else getattr(answer, "jobs", ())
    have = getattr(rules, "jobs", ())
    new = tuple(job for job in offered
                if (job.name, job.input) not in [(old.name, old.input) for old in have])
    plain = _with_own(score(right, text, rules), mine)
    fallback = mine if offered else plain
    if not new:
        together = plain
    elif have:
        together = _with_own(score(right, text, replace(rules, jobs=(*have, *new))), mine)
    else:
        together = mine
    return fallback, together


def _score(registry, name, data):
    decided, undecided, Look = _tested()
    look = Look()
    matcher = registry.WORK[name](dict(data, texts=[text for _, text in decided]))[0]()
    calibration = _calibrate(matcher) if hasattr(matcher, "nearest") else None
    through, alone, instead, fallback, together = [], [], [], [], []
    for right, text in decided:
        # One pair for every count: nothing is asked twice.
        rules, found = registry.through_gate(_Asked() if matcher is None else matcher, text,
                                             look)
        if found is not None:
            through.append(right.id)
        if found is None or matcher is None:
            for count in (instead, fallback, together):
                count.append(score(right, text, rules))
            continue
        mine = score(right, text, found.answer, gate=rules, spans=found.spans, raw=found.raw,
                     kept=found.kept)
        alone.append(mine)
        instead.append(mine)
        for count, result in zip((fallback, together), _counts_of(right, text, rules, found,
                                                                  mine)):
            count.append(result)
    if matcher is None:
        alone = fallback = together = None
    return {"through": through, "alone": alone, "instead": instead, "fallback": fallback,
            "together": together, "undecided": undecided, "calibration": calibration}


def main():
    """The score worker. Keep prints from the work, native libraries too, off the result."""
    with os.fdopen(os.dup(1), "wb") as pipe:
        os.dup2(2, 1)
        sys.stdout.reconfigure(encoding="utf-8")
        try:
            registry, name, data = json.load(sys.stdin.buffer)
            result = _score(importlib.import_module(registry), name, data)
        except BaseException as error:
            result = {"error": type(error).__name__}
        pipe.write(json.dumps(result, allow_nan=False).encode("ascii"))


# --- the parent: it sees only ids, fixed words and numbers -----------------------------------

def _scores(rows, ids):
    if rows is None:
        return None
    found = []
    for row in rows:
        id, category, bad, buttons, started = row
        if (id not in ids or category not in CATEGORIES or not set(bad) <= set(REASONS)
                or type(buttons) is not int or type(started) is not bool):
            raise ValueError
        found.append(Score(id, category, tuple(bad), buttons, started))
    return found


def _numbers(value):
    """Keep a measure result only if it holds nothing but fixed keys and numbers."""
    if isinstance(value, dict):
        return all(type(key) is str and key.isascii() and len(key) < 40 and _numbers(item)
                   for key, item in value.items())
    if isinstance(value, list):
        return all(_numbers(item) for item in value)
    return (value is None or type(value) is bool
            or type(value) in (int, float) and math.isfinite(value))


def _curve(chosen):
    if chosen is None:
        return None
    if not _numbers(chosen) or type(chosen["loses_half"]) is not bool:
        raise ValueError
    return chosen


def _check_scored(result, ids):
    if "error" in result:
        return {"error": _kind(result["error"])}
    if not set(result["through"]) <= ids or not set(result["undecided"]).isdisjoint(ids):
        raise ValueError
    return {"through": list(result["through"]),
            **{count: _scores(result[count], ids) for count in COUNTS},
            "calibration": _curve(result["calibration"])}


def _kind(word):
    return word if type(word) is str and word.isidentifier() and len(word) < 40 else "other"


def _hub():
    if os.environ.get("HF_HUB_CACHE"):
        return Path(os.environ["HF_HUB_CACHE"])
    return Path(os.environ.get("HF_HOME") or Path.home() / ".cache/huggingface") / "hub"


def _skipped(name, model, models=None):
    """A fixed word for why a matcher can't run here, or None. Nothing is imported or started."""
    matcher = MATCHERS[name]
    if any(importlib.util.find_spec(package) is None for package in matcher.packages):
        return "package_missing"
    if matcher.model:
        snapshots = _hub() / ("models--" + matcher.model.replace("/", "--")) / "snapshots"
        if not snapshots.is_dir() or not any(snapshots.iterdir()):
            return "model_missing"
    if name == "ollama":
        if not model:
            return "no_model_named"
        if not Path(ollama._command(None)[0]).is_file():
            return "program_missing"
        if ollama.processes():
            return "ollama_running"
        try:
            ollama._folder(models)
        except (ValueError, OSError):
            return "models_folder"
    return None


class Run(NamedTuple):
    name: str
    label: str
    runtime: str
    skipped: str | None = None
    scored: dict | None = None
    timed: dict | None = None
    memory: dict | None = None


def _runtime(name, device):
    return MATCHERS[name].runtime if name == "rules" else f"{MATCHERS[name].runtime}, {device}"


def _where(name, device, memory):
    """Ollama decides for itself where a model runs. With cuda asked, the memory run's reading
    of its size_vram says where it really was: 0 is the processor."""
    runtime = _runtime(name, device)
    if name != "ollama" or device != "cuda":
        return runtime
    # A failed memory run holds only its error, and a reading of None is unknown too.
    vram = ((memory or {}).get("server") or {}).get("size_vram")
    if vram is None:
        return f"{MATCHERS[name].runtime}, cuda asked, graphics use unknown"
    if vram == 0:
        return f"{MATCHERS[name].runtime}, cuda asked, ran on the processor (size_vram 0)"
    return runtime


def _label(name, model):
    return f"{name}={model}" if model else name


def _measured(part):
    if "error" in part:
        return {"error": _kind(part["error"])}
    return part if _numbers(part) else {"error": "other"}


def _one(name, model, device, texts, ids, models=None):
    matcher = MATCHERS[name]
    runtime, label = _runtime(name, device), _label(name, model)
    if reason := _skipped(name, model, models):
        return Run(name, label, runtime, skipped=reason)
    data = {"device": device, **({"model": model} if model else {})}
    if name == "ollama" and models is not None:
        data["models"] = str(models)
    request = json.dumps([REGISTRY, name, data], allow_nan=False).encode("ascii")
    try:
        scored = _check_scored(measure._start(request, matcher.timeout, "run"), ids)
    except Exception as error:
        scored = {"error": type(error).__name__}
    if "error" in scored:
        return Run(name, label, _where(name, device, None), scored=scored)
    timed = memory = None
    if scored["through"]:
        # Only the sentences that reach the matcher: the others take milliseconds.
        data = dict(data, texts=[texts[id] for id in scored["through"]])
        if scored["calibration"] is not None:
            data["threshold"] = scored["calibration"]["threshold"]
        timed = _measured(measure.run(name, data, mode="time", timeout=matcher.timeout,
                                      repeats=matcher.repeats))
        if "error" not in timed:
            memory = _measured(measure.run(name, data, mode="memory", timeout=matcher.timeout))
    return Run(name, label, _where(name, device, memory), scored=scored, timed=timed,
               memory=memory)


# --- the report ------------------------------------------------------------------------------

def _mb(value):
    return "unknown" if value is None else f"{value / 2 ** 20:,.1f} MB"


def _s(value):
    if value is None:
        return "unknown"
    return f"{value * 1000:.2f} ms" if value < 1 else f"{value:.3f} s"


def _counts(scores):
    report = total(scores)
    parts = [f"{category} {count}" for category, count in report["categories"].items()]
    return "; ".join(parts) + f"; buttons {report['buttons']}; started {report['started']}"


def _bad(scores):
    bad = total(scores)["bad"]
    return "; ".join(f"{word} {item['count']} ({' '.join(item['ids'])})"
                     for word, item in bad.items()) or "none"


COUNTS = {"alone": "alone",
          "instead": "the matcher instead of the rules' guess",
          "fallback": "fallback (the matcher's buttons, else the rules' answer)",
          "together": "together (the rules' buttons, then the matcher's new ones)"}


def _modes(run):
    scored = run.scored
    if scored["alone"] is None:
        return [("the rules' own answers", scored["instead"])]
    return [(label, scored[count]) for count, label in COUNTS.items()]


def _failed(part):
    return part is None or "error" in part


def _threshold(runtime, chosen):
    lost = (" More than half are lost: reported as it is, not loosened."
            if chosen["loses_half"] else "")
    lines = [f"- Threshold ({runtime}): {chosen['threshold']}, set on the calibration phrases."
             f" It keeps {chosen['right']} of {chosen['right_with_no_threshold']} right ones and"
             f" loses {chosen['lost']}.{lost}", "",
             "  | threshold | right | wrong | missed | no job kept | no job given a job |",
             "  | --- | --- | --- | --- | --- | --- |"]
    keys = ("right", "wrong", "missed", "no_job_kept", "no_job_given_a_job")
    for row in chosen["curve"]:
        cells = ["none" if row["threshold"] is None else str(row["threshold"]),
                 *(str(row[key]) for key in keys)]
        lines.append("  | " + " | ".join(cells) + " |")
    return lines + [""]


def _memory(m):
    tree = m["tree"] or {"PeakWorkingSetSize": None, "PrivateUsage": None}
    torch, pdh = m["torch"], m["pdh"]
    return [f"this process: peak {_mb(m['process']['PeakWorkingSetSize'])},"
            f" private {_mb(m['process']['PrivateUsage'])}",
            f"all its processes: peak {_mb(tree['PeakWorkingSetSize'])},"
            f" private {_mb(tree['PrivateUsage'])}",
            f"free RAM before {_mb(m['free_before'])}, after {_mb(m['free_after'])}",
            f"graphics: torch peak allocated {_mb(torch['max_memory_allocated'])}, peak reserved"
            f" {_mb(torch['max_memory_reserved'])}, change {_mb(torch['used_change'])}",
            f"Windows counters: dedicated {_mb(pdh['dedicated'])}, shared {_mb(pdh['shared'])}",
            f"nvidia-smi change {_mb(m['nvidia-smi']['used_change'])}",
            f"Ollama's size_vram {_mb(m['server']['size_vram'])}"]


def report(runs, undecided, ram):
    lines = ["# Bench report", ""]
    if undecided:
        lines += [f"Not scored until the right answer is decided: {', '.join(undecided)}.", ""]
    lines += ["## Bad failures, first", ""]
    for run in runs:
        if run.skipped or _failed(run.scored):
            state = (f"skipped, {run.skipped}" if run.skipped
                     else f"failed, {run.scored['error']}" if run.scored else "not run")
            lines.append(f"- {run.label} ({run.runtime}): {state}")
            continue
        for mode, scores in _modes(run):
            lines.append(f"- {run.label} ({run.runtime}), {mode}: {_bad(scores)}")
    for run in runs:
        if run.skipped or _failed(run.scored):
            continue
        scored = run.scored
        lines += ["", f"## {run.label} ({run.runtime})", ""]
        through = len(scored["through"])
        for mode, scores in _modes(run):
            where = (f"the sentences that reach it ({through})" if mode == "alone"
                     else f"all decided sentences ({len(scores)})")
            lines.append(f"- Scores, {mode}, on {where}: {_counts(scores)}")
        if chosen := scored["calibration"]:
            lines += _threshold(run.runtime, chosen)
        if not through:
            lines.append("- Time and memory: not measured, no sentence reaches it")
            continue
        repeats = MATCHERS[run.name].repeats
        if _failed(run.timed):
            lines.append(f"- Time ({run.runtime}): failed, {run.timed['error']}")
        else:
            t = run.timed
            lines.append(f"- Time ({run.runtime}), on the sentences that reach it ({through}),"
                         f" {repeats} repeats: load {_s(t['load'])}; first answer: median"
                         f" {_s(t['first']['median'])}, slowest {_s(t['first']['slowest'])};"
                         f" repeats: median {_s(t['repeats']['median'])}, slowest"
                         f" {_s(t['repeats']['slowest'])}")
        if run.memory is None:
            lines.append(f"- Memory ({run.runtime}): not run")
        elif _failed(run.memory):
            lines.append(f"- Memory ({run.runtime}): failed, {run.memory['error']}")
        else:
            lines.append(f"- Memory ({run.runtime}): " + "; ".join(_memory(run.memory)))
        if run.name == "ollama":
            lines.append("- Ollama's times include its checks before each request: its list of"
                         " local models, and that the server's processes are all its own. The"
                         " readings before loading come after the canary, once Ollama lists no"
                         " loaded model.")
    lines += ["", "## Notes", "",
              f"- This PC has {ram / 2 ** 30:.1f} GB of RAM, read now. These runs don't show how"
              " an 8 GB PC would do.",
              "- Speed and memory compare only within one runtime, named beside each number."]
    return "\n".join(lines) + "\n"


def _names(value):
    name, _, model = value.partition("=")
    if name not in MATCHERS or (model and name != "ollama"):
        raise argparse.ArgumentTypeError("unknown matcher")
    return name, model


def run(argv=None):
    parser = argparse.ArgumentParser(prog="python -m bench.run",
                                     description=__doc__.split("\n")[0])
    parser.add_argument("matchers", nargs="*", type=_names,
                        help="rules, minilm, e5-small, qwen, ollama=<model>")
    parser.add_argument("--device", choices=("cpu", "cuda"), default="cpu")
    parser.add_argument("--models", help="a folder for Ollama's models instead of its own")
    args = parser.parse_args(argv)
    if not args.matchers:
        print("Nothing to run. Name the matchers: " + ", ".join(MATCHERS) + ".")
        return 2
    decided, undecided, _ = _tested()
    texts = {right.id: text for right, text in decided}
    runs, stopped = [], False
    for name, model in args.matchers:
        if stopped:
            runs.append(Run(name, _label(name, model), _runtime(name, args.device),
                            skipped="stopped"))
            continue
        done = _one(name, model, args.device, texts, set(texts), args.models)
        runs.append(done)
        # The canary's words may have been written: nothing more runs.
        stopped = name == "ollama" and any(part is not None and "error" in part
                                           for part in (done.scored, done.timed, done.memory))
    print(report(runs, undecided, win32api.GlobalMemoryStatusEx()["TotalPhys"]), end="")
    return 0


if __name__ == "__main__":
    sys.exit(run())
