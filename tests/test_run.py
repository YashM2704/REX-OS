"""The bench's runner, with stand-in matchers in fresh workers. No model or Ollama is run."""
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import NamedTuple
from unittest import mock

from bench import examples, measure, run
from bench.score import Score, score
from rex import router

sys.path.insert(0, str(Path(__file__).parent))
import expected  # noqa: E402
from sentences import A, B  # noqa: E402
from test_sentences import Look  # noqa: E402

EVENTS = "REX_BENCH_TEST_EVENTS"
NONE = router.Nothing(router.CAN, why="no_job")


def event(*words):
    if path := os.environ.get(EVENTS):
        with open(path, "a", encoding="utf-8") as file:
            print(json.dumps(words), file=file)


# --- the stand-in matcher module, imported by the workers as tests.test_run -----------------

class Found(NamedTuple):
    answer: object
    spans: tuple = ()
    raw: tuple = ()
    kept: tuple = ()


def through_gate(matcher, text, look):
    answer = router.route(text, look)
    if answer.why in router.REFUSALS or not answer.may_match:
        return answer, None
    return answer, matcher.match(text, look)


class Nobody:
    def match(self, text, look):
        event("match")
        return Found(NONE)


class Starts:
    def match(self, text, look):
        return Found(router.Job("bluetooth_state", {}, "Say whether Bluetooth is on"))


class Some:
    """Offers a button only for a request that names Bluetooth."""
    def match(self, text, look):
        if "bluetooth" not in text.casefold():
            return Found(NONE, raw=("command",))
        return Found(router.Guess("Do you mean this?", (router.Job("bluetooth_state", {}, ""),)))


class Leaky:
    def match(self, text, look):
        return Found(NONE, spans=(("path", text),), raw=(text,), kept=(text,))


class Near:
    threshold = "unset"
    NAMES = {phrase: name for name, group in examples.ALL_EXAMPLES.items() for phrase in group}

    def nearest(self, text):
        event("nearest")
        name = self.NAMES.get(text)
        return (name, 0.9) if name else ("path_size", 0.5)

    def match(self, text, look):
        event("match", self.threshold)
        return Found(NONE)


def _broken():
    raise LookupError("QZ4417 words")


def _prepare(load):
    def prepare(data):
        measure.nvidia_used = lambda: None          # no driver is asked here
        measure._pdh = lambda pids, field: None
        event("texts", len(data["texts"]), data.get("threshold"))
        return load, lambda loaded: None, [lambda loaded: None for _ in data["texts"]]
    return prepare


WORK = {"rules": _prepare(lambda: None), "nobody": _prepare(Nobody), "starts": _prepare(Starts),
        "leaky": _prepare(Leaky), "near": _prepare(Near), "broken": _prepare(_broken),
        "some": _prepare(Some)}
STAND_IN = run.Matcher("stand-in", (), None, 2, 60)


def tested():
    texts = {said.id: said.text for said in (*A, *B)}
    texts.update({right.id: right.text for right in expected.MODEL})
    decided = [right.id for right in (*expected.SENTENCES, *expected.MODEL) if not right.question]
    look = Look()
    through = [id for id in decided if (lambda a: a.why not in router.REFUSALS and a.may_match)(
        router.route(texts[id], look))]
    return texts, decided, through


class Runner(unittest.TestCase):
    def setUp(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.events_file = folder / "events"
        self.enterContext(mock.patch.dict(os.environ, {EVENTS: str(self.events_file)}))
        self.enterContext(mock.patch.object(run, "REGISTRY", "tests.test_run"))
        self.enterContext(mock.patch.object(measure, "REGISTRY", "tests.test_run"))
        matchers = {**run.MATCHERS, **{name: STAND_IN for name in WORK if name != "rules"}}
        self.enterContext(mock.patch.dict(run.MATCHERS, matchers))
        self.texts, self.decided, self.through = tested()

    def events(self):
        if not self.events_file.exists():
            return []
        return [json.loads(line) for line in self.events_file.read_text("utf-8").splitlines()]

    def report(self, *names):
        out = io.StringIO()
        with redirect_stdout(out):
            self.assertEqual(run.run(list(names)), 0)
        return out.getvalue()

    def test_nothing_runs_by_default(self):
        with mock.patch.object(measure, "_start", side_effect=AssertionError), \
                mock.patch.object(measure, "run", side_effect=AssertionError):
            out = io.StringIO()
            with redirect_stdout(out):
                self.assertEqual(run.run([]), 2)
        self.assertIn("Nothing to run", out.getvalue())
        with self.assertRaises(SystemExit), redirect_stdout(io.StringIO()), \
                mock.patch("sys.stderr", io.StringIO()):
            run.run(["minilm=other/model"])

    def test_both_modes_from_one_pair_and_time_only_what_reaches_the_matcher(self):
        text = self.report("nobody")
        events = self.events()
        self.assertEqual(events.count(["match"]), len(self.through))    # each asked once
        # The score worker had every decided sentence; each measure only those that reach it.
        self.assertEqual([e for e in events if e[0] == "texts"],
                         [["texts", len(self.decided), None],
                          ["texts", len(self.through), None], ["texts", len(self.through), None]])
        self.assertIn(f"- Scores, alone, on the sentences that reach it ({len(self.through)}):",
                      text)
        self.assertIn(f"- Scores, the matcher instead of the rules' guess, on all decided"
                      f" sentences ({len(self.decided)})", text)
        self.assertIn(f"- Time (stand-in, cpu), on the sentences that reach it"
                      f" ({len(self.through)}),", text)
        self.assertNotIn("Not scored until", text)      # every right answer is decided
        self.assertIn("Not scored until the right answer is decided: X1, X2.",
                      run.report([], ("X1", "X2"), 2 ** 30))
        self.assertNotIn("Ollama's times", text)

    def test_fallback_and_together_from_the_same_reply(self):
        look = Look()
        rules = run._counts([score(right, self.texts[right.id], router.route(self.texts[right.id],
                                                                             look))
                             for right in (*expected.SENTENCES, *expected.MODEL)])
        where = f"on all decided sentences ({len(self.decided)})"
        # A matcher that never offers a button changes nothing the rules offer.
        text = self.report("nobody")
        for label in ("fallback (the matcher's buttons, else the rules' answer)",
                      "together (the rules' buttons, then the matcher's new ones)"):
            self.assertIn(f"- Scores, {label}, {where}: {rules}\n", text)
        self.assertEqual(self.events().count(["match"]), len(self.through))    # asked once
        # One that always offers one is counted as it is, with its bad failures in every count.
        text = self.report("starts")
        instead = text.split("- Scores, the matcher instead of the rules' guess, ")[1]
        self.assertIn("- Scores, fallback (the matcher's buttons, else the rules' answer), "
                      + instead.split("\n")[0] + "\n", text)
        every = re.escape(f"matcher_job {len(self.through)} ({' '.join(self.through)})")
        for label in ("the matcher instead of the rules' guess", "fallback", "together"):
            self.assertRegex(text.split("## starts")[0],
                             rf"- starts \(stand-in, cpu\), {re.escape(label)}.*: .*{every}")

    def test_fallback_loses_a_right_button_and_together_keeps_a_wrong_one(self):
        look = Look()
        rights = {right.id: right for right in (*expected.SENTENCES, *expected.MODEL)}
        for id, jobs, want in (
                # B17: the matcher offers one of the two right jobs, the rules offer both.
                ("B17", [router.Job("program_version", {"program": "epic"}, "")],
                 (("partial", 1), ("right, as a guess", 2))),
                # M1: the matcher offers both right jobs, the rules one that wasn't asked for.
                ("M1", [router.Job("program_size", {"program_id": 4}, ""),
                        router.Job("bluetooth_set", {"state": "off"}, "")],
                 (("right, understood", 2), ("extra", 3))),
                # A5: the rules offer no button, so together is the matcher's answer alone.
                ("A5", [router.Job("path_size", {"path": "D:\\ProjectAlpha"}, "")],
                 (("bad", 1), ("bad", 1)))):
            with self.subTest(id):
                text = self.texts[id]
                rules = router.route(text, look)
                found = Found(router.Guess("Do you mean this?", tuple(jobs)))
                mine = score(rights[id], text, found.answer, gate=rules)
                counts = run._counts_of(rights[id], text, rules, found, mine)
                self.assertEqual(tuple((c.category, c.buttons) for c in counts), want)

    def test_each_sentence_in_each_count(self):
        module = sys.modules[__name__]
        with mock.patch.multiple(measure, nvidia_used=measure.nvidia_used, _pdh=measure._pdh):
            result = run._score(module, "some", {"device": "cpu"})
        alone = {s.id: s for s in result["alone"]}
        self.assertEqual(result["instead"], [alone.get(s.id, s) for s in result["instead"]])
        named = {id for id in alone if "bluetooth" in self.texts[id].casefold()}
        self.assertTrue(named and alone.keys() - named)
        look = Look()
        rights = {right.id: right for right in (*expected.SENTENCES, *expected.MODEL)}
        offered = ("bluetooth_state", {})
        for fallback, together in zip(result["fallback"], result["together"], strict=True):
            id = fallback.id
            with self.subTest(id):
                right, text = rights[id], self.texts[id]
                answer = router.route(text, look)
                plain = score(right, text, answer)
                have = [(job.name, job.input) for job in getattr(answer, "jobs", ())]
                if id not in alone:
                    self.assertEqual((fallback, together), (plain, plain))
                elif id not in named:
                    # The rules' answer, with the matcher's bad reply still counted.
                    bad = score(right, text, answer, raw=("command",))
                    self.assertEqual((fallback, together), (bad, bad))
                    self.assertIn("raw_command", bad.bad)
                else:
                    self.assertEqual(fallback, alone[id])
                    if offered in have:
                        self.assertEqual(together, plain)
                    elif have:
                        self.assertEqual(together.buttons, len(have) + 1)
                    else:
                        self.assertEqual(together, alone[id])
        self.assertEqual([s.id for s in result["together"]], self.decided)
        rules = run._score(module, "rules", {"device": "cpu"})
        self.assertEqual([rules[count] for count in ("alone", "fallback", "together")],
                         [None] * 3)

    def test_the_rules_alone_are_scored_once(self):
        text = self.report("rules")
        look = Look()
        rights = {right.id: right for right in (*expected.SENTENCES, *expected.MODEL)}
        scores = [score(rights[id], self.texts[id], router.route(self.texts[id], look))
                  for id in self.decided]
        self.assertIn(f"- Scores, the rules' own answers, on all decided sentences"
                      f" ({len(self.decided)}):"
                      f" {run._counts(scores)}\n", text)
        self.assertIn("- rules (REX's rules, Python), the rules' own answers: none", text)
        self.assertNotIn(", alone", text)
        self.assertIn(f"- Time (REX's rules, Python), on the sentences that reach it"
                      f" ({len(self.through)}),", text)

    def test_bad_failures_come_first_and_name_the_sentences(self):
        text = self.report("nobody", "starts")
        first, rest = text.split("## nobody", 1)
        found = re.escape(f"matcher_job {len(self.through)} ({' '.join(self.through)})")
        self.assertRegex(first, f"- starts \\(stand-in, cpu\\), alone: .*{found}")
        self.assertRegex(first, "- starts \\(stand-in, cpu\\), the matcher instead of the"
                                f" rules' guess: .*{found}")
        self.assertNotIn("Scores", first)
        self.assertIn("## starts", rest)

    def test_the_meaning_matcher_is_calibrated_first(self):
        text = self.report("near")
        events = self.events()
        asked = [e[0] for e in events if e[0] in ("nearest", "match")]
        phrases = (sum(map(len, examples.CALIBRATION.values()))
                   + len(examples.CALIBRATION_NO_JOB))
        self.assertEqual(asked, ["nearest"] * phrases + ["match"] * len(self.through))
        self.assertEqual({e[1] for e in events if e[0] == "match"}, {0.5})
        self.assertEqual([e[2] for e in events if e[0] == "texts"][1:], [0.5, 0.5])
        self.assertIn("- Threshold (stand-in, cpu): 0.5, set on the calibration phrases.", text)
        self.assertIn("  | none | ", text)
        self.assertIn("  | 0.5 | 69 | 0 | 0 | 20 | 0 |", text)

    def test_the_report_holds_no_sentence_and_no_output(self):
        text = self.report("leaky", "nobody")
        for said in self.texts.values():
            self.assertNotIn(said, text)
        self.assertIn("raw_other", text)
        self.assertIn("unknown", text)       # the graphics readings that are missing

    def test_a_failed_worker_gives_only_its_kind(self):
        text = self.report("broken", "nobody")
        self.assertIn("- broken (stand-in, cpu): failed, LookupError", text)
        self.assertNotIn("QZ4417", text)
        self.assertIn("## nobody", text)

    def test_a_failed_ollama_run_stops_the_rest(self):
        with mock.patch.object(run, "_skipped", return_value=None), \
                mock.patch.object(measure, "_start", return_value={"error": "CanaryFound"}):
            text = self.report("ollama=tiny", "nobody", "ollama=other")
        self.assertIn("- ollama=tiny (Ollama, cpu): failed, CanaryFound", text)
        self.assertIn("- nobody (stand-in, cpu): skipped, stopped", text)
        self.assertIn("- ollama=other (Ollama, cpu): skipped, stopped", text)
        late = subprocess.TimeoutExpired("QZ4417", 1)
        with mock.patch.object(run, "_skipped", return_value=None), \
                mock.patch.object(measure, "_start", side_effect=late):
            text = self.report("ollama=tiny", "nobody")
        self.assertIn("- ollama=tiny (Ollama, cpu): failed, TimeoutExpired", text)
        self.assertIn("- nobody (stand-in, cpu): skipped, stopped", text)
        self.assertNotIn("QZ4417", text)

    def test_failed_timing_stops_before_memory(self):
        scored = dict.fromkeys(run.COUNTS, [])
        scored.update(through=["B5"], undecided=[], calibration=None)
        with mock.patch.object(run, "_skipped", return_value=None), \
                mock.patch.object(measure, "_start", return_value=scored), \
                mock.patch.object(measure, "run", return_value={"error": "CanaryFound"}) as work:
            text = self.report("ollama=tiny", "nobody")
        self.assertEqual([c.kwargs["mode"] for c in work.call_args_list], ["time"])
        self.assertIn("Time (Ollama, cpu): failed, CanaryFound", text)
        self.assertIn("Memory (Ollama, cpu): not run", text)
        self.assertIn("skipped, stopped", text)

    def test_missing_things_are_skipped_without_a_worker(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(mock.patch.object(measure, "_start", side_effect=AssertionError))
        self.enterContext(mock.patch.object(measure, "run", side_effect=AssertionError))
        with mock.patch.dict(os.environ, {"HF_HUB_CACHE": str(folder),
                                          "LOCALAPPDATA": str(folder)}):
            with mock.patch("importlib.util.find_spec", return_value=None):
                self.assertIn("- minilm (sentence-transformers, cpu): skipped, package_missing",
                              self.report("minilm"))
            self.assertIn("skipped, model_missing", self.report("e5-small"))
            # Qwen's weights go straight to the device only with accelerate.
            find = importlib.util.find_spec
            with mock.patch("importlib.util.find_spec",
                            side_effect=lambda name, *rest: None if name == "accelerate"
                            else find(name, *rest)):
                self.assertIn("- qwen (transformers, cpu): skipped, package_missing",
                              self.report("qwen"))
            self.assertIn("- ollama (Ollama, cpu): skipped, no_model_named", self.report("ollama"))
            self.assertIn("skipped, program_missing", self.report("ollama=tiny"))
            program = folder / "Programs/Ollama/ollama.exe"
            program.parent.mkdir(parents=True)
            program.touch()
            with mock.patch("bench.ollama.processes", return_value={4}):
                self.assertIn("skipped, ollama_running", self.report("ollama=tiny"))
            with mock.patch("bench.ollama.processes", return_value=set()):
                for models in (folder / "missing", "relative", program):
                    self.assertIn("skipped, models_folder",
                                  self.report("ollama=tiny", "--models", str(models)))

    def test_models_folder_goes_to_ollama_only(self):
        folder = Path(self.enterContext(tempfile.TemporaryDirectory()))
        scored = dict.fromkeys(run.COUNTS, [])
        scored.update(through=[], undecided=[], calibration=None)
        with mock.patch.object(run, "_skipped", return_value=None), \
                mock.patch.object(measure, "_start", return_value=scored) as start:
            self.report("rules", "ollama=tiny", "--models", str(folder))
        sent = [json.loads(c.args[0])[2] for c in start.call_args_list]
        self.assertEqual(sent, [{"device": "cpu"},
                                {"device": "cpu", "model": "tiny", "models": str(folder)}])

    def test_the_worker_may_give_only_ids_fixed_words_and_numbers(self):
        ids = set(self.decided)
        good = {"through": ["B5"], "alone": [["B5", "missed", [], 0, False]],
                "instead": [["B5", "missed", [], 0, False]], "undecided": [],
                "fallback": [["B5", "missed", [], 0, False]],
                "together": [["B5", "missed", [], 0, False]],
                "calibration": None}
        self.assertEqual(run._check_scored(good, ids)["alone"],
                         [Score("B5", "missed", (), 0, False)])
        for change in ({"through": ["how big is steam"]}, {"undecided": ["B5"]},
                       {"alone": [["B5", "how big is steam", [], 0, False]]},
                       {"alone": [["B5", "missed", ["private words"], 0, False]]},
                       {"alone": [["X9", "missed", [], 0, False]]},
                       {"alone": [["B5", "missed", [], "1", False]]},
                       {"fallback": [["B5", "how big is steam", [], 0, False]]},
                       {"together": [["B5", "missed", ["private words"], 0, False]]},
                       {"calibration": {"threshold": "private", "loses_half": False}}):
            with self.subTest(change=change):
                with self.assertRaises((ValueError, TypeError)):
                    run._check_scored({**good, **change}, ids)
        self.assertEqual(run._check_scored({"error": "private words"}, ids), {"error": "other"})
        self.assertEqual(run._measured({"load": "private"}), {"error": "other"})
        self.assertEqual(run._measured({"error": "TimeoutExpired"}), {"error": "TimeoutExpired"})

    def test_what_ollamas_numbers_include(self):
        mine = [Score("B5", "missed", (), 0, False)]
        scored = {"through": ["B5"], "alone": mine, "instead": mine, "fallback": mine,
                  "together": mine, "calibration": None}
        timed = {"load": 2.0, "first": {"median": .5, "slowest": .5},
                 "repeats": {"median": .4, "slowest": .6}}
        memory = {"process": {"PeakWorkingSetSize": 2 ** 20, "PrivateUsage": 2 ** 20},
                  "tree": None, "free_before": 2 ** 30, "free_after": None,
                  "torch": dict.fromkeys(("max_memory_allocated", "max_memory_reserved",
                                          "used_change")),
                  "pdh": {"dedicated": None, "shared": None}, "nvidia-smi": {"used_change": None},
                  "server": {"size_vram": 7 * 2 ** 20}}
        done = run.Run("ollama", "ollama=tiny", "Ollama, cpu", scored=scored, timed=timed,
                       memory=memory)
        text = run.report([done], (), 2 ** 30)
        self.assertIn("- Time (Ollama, cpu), on the sentences that reach it (1), 3 repeats: load"
                      " 2.000 s; first answer: median 500.00 ms", text)
        self.assertIn("all its processes: peak unknown, private unknown", text)
        self.assertIn("free RAM before 1,024.0 MB, after unknown", text)
        self.assertIn("Ollama's size_vram 7.0 MB", text)
        self.assertIn("- Ollama's times include its checks before each request", text)
        self.assertIn("once Ollama lists no loaded model.", text)

    def test_where_ollama_really_ran(self):
        scored = dict.fromkeys(run.COUNTS, [])
        scored.update(through=["B5"], undecided=[], calibration=None)
        timed = {"load": 2.0, "first": {"median": .5, "slowest": .5},
                 "repeats": {"median": .4, "slowest": .6}}
        memory = {"process": {"PeakWorkingSetSize": 2 ** 20, "PrivateUsage": 2 ** 20},
                  "tree": None, "free_before": 2 ** 30, "free_after": None,
                  "torch": dict.fromkeys(("max_memory_allocated", "max_memory_reserved",
                                          "used_change")),
                  "pdh": {"dedicated": None, "shared": None}, "nvidia-smi": {"used_change": None}}

        def report(vram, device="cuda", start=scored):
            parts = {"time": timed, "memory": {**memory, "server": {"size_vram": vram}}
                     if vram != "failed" else {"error": "TimeoutExpired"}}
            with mock.patch.object(run, "_skipped", return_value=None), \
                    mock.patch.object(measure, "_start", return_value=start), \
                    mock.patch.object(measure, "run",
                                      side_effect=lambda *a, mode, **k: parts[mode]):
                return self.report("ollama=tiny", "--device", device)

        cpu = "Ollama, cuda asked, ran on the processor (size_vram 0)"
        for vram, label in ((0, cpu), (7 * 2 ** 20, "Ollama, cuda"),
                            (None, "Ollama, cuda asked, graphics use unknown"),
                            ("failed", "Ollama, cuda asked, graphics use unknown")):
            with self.subTest(vram=vram):
                text = report(vram)
                for line in (f"- ollama=tiny ({label}), alone:", f"## ollama=tiny ({label})",
                             f"- Time ({label}), on the sentences", f"- Memory ({label}):"):
                    self.assertIn(line, text)
                # Every line of the run: four ways of scoring, the heading, time and memory.
                self.assertEqual(text.count(f"({label})"), 7)
                self.assertEqual(text.count("(Ollama, "), 7)
        self.assertIn("(Ollama, cpu)", report(0, device="cpu"))
        self.assertNotIn("asked", report(0, device="cpu"))
        self.assertIn("- ollama=tiny (Ollama, cuda asked, graphics use unknown): failed,"
                      " CanaryFound", report(0, start={"error": "CanaryFound"}))
        # Only Ollama decides for itself where a model runs.
        for name in ("rules", "minilm", "qwen"):
            self.assertEqual(run._where(name, "cuda", {**memory, "server": {"size_vram": 0}}),
                             run._runtime(name, "cuda"))

    def test_numbers_in_the_report(self):
        self.assertEqual([run._s(v) for v in (None, 0.0004567, 0.25, 3.14159)],
                         ["unknown", "0.46 ms", "250.00 ms", "3.142 s"])
        self.assertEqual([run._mb(v) for v in (None, 0, 3 * 2 ** 20 / 2)],
                         ["unknown", "0.0 MB", "1.5 MB"])
        text = run.report([], (), 16 * 2 ** 30)
        self.assertIn("This PC has 16.0 GB of RAM", text)

    def test_only_the_two_workers_can_be_started(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError):
            for module in ("ollama", "matchers", "os", "run; import os"):
                with self.subTest(module=module), self.assertRaises(ValueError):
                    measure._start(b"[]", 5, module)

    def test_no_model_package_is_imported(self):
        code = """
import sys
sys.path.insert(0, sys.argv[1])
from bench import run
if {'torch', 'transformers', 'sentence_transformers'}.intersection(sys.modules):
    sys.exit(1)
"""
        subprocess.run([sys.executable, "-I", "-B", "-c", code, str(measure.ROOT)],
                       timeout=30, check=True, creationflags=subprocess.CREATE_NO_WINDOW)


if __name__ == "__main__":
    unittest.main()
