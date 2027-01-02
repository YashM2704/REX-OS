"""Exercise the gate, buttons and measurement callbacks with in-memory stand-ins."""
import builtins
import importlib.util
import json
import os
import sys
import time
import unittest
from itertools import product
from pathlib import Path
from types import SimpleNamespace
from unittest import mock

from bench import matchers, ollama, phrases, score
from bench.matchers import Found, Local, Meaning, WORK, through_gate
from rex import router
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
import test_why  # noqa: E402
from expected import MODEL, SENTENCES  # noqa: E402
from sentences import A, B  # noqa: E402
from test_phrases import CASES, TODAY  # noqa: E402
from test_sentences import Look  # noqa: E402


RIGHT = {r.id: r for r in (*SENTENCES, *MODEL)}
TEXT = {s.id: s.text for s in (*A, *B, *MODEL)}
STEAM = dict(job="program_size", program="steam")
OFF = dict(job="bluetooth_set", state="off")
ON = dict(job="bluetooth_set", state="on")


def reply(*jobs):
    return json.dumps({"jobs": jobs})


def scored(id, gate, found, text=None):
    return score.score(RIGHT[id], text or TEXT[id], found.answer, gate,
                       found.spans, found.raw, found.kept)


class Gate(unittest.TestCase):
    def closed(self, text, refused=True):
        spy = mock.Mock()
        spy.match.side_effect = AssertionError
        answer, found = through_gate(spy, text, Look())
        self.assertIsNone(found)
        self.assertFalse(spy.match.called)
        self.assertEqual(answer.why in router.REFUSALS, refused)

    def test_final_even_if_marked_for_matching(self):
        for why in router.REFUSALS:
            with mock.patch.object(router, "route", return_value=router.Nothing("", why, True)):
                self.closed("sample")

    def test_refused_or_secret(self):
        for group in (test_why.REFUSED, test_why.UNSEEN, test_why.GATE_STOPS, test_why.HIDDEN,
                      test_why.AS_PLAIN):
            for text, _ in group:
                self.closed(text)
        for text in (*test_why.SECRETS, *test_why.SIGN_INS, *test_why.BOTH_WAYS):
            self.closed(text)
        for id, right in RIGHT.items():
            if set(right.whys) & set(router.REFUSALS):
                with self.subTest(id):
                    self.closed(TEXT[id])

    def test_known_words_and_clear_jobs_stop_too(self):
        for text, _, allowed in test_why.OTHERS:
            if not allowed:
                self.closed(text, False)

    def test_one_call_each_on_the_original_words(self):
        look, spy = Look(), mock.Mock()
        with mock.patch.object(router, "route", wraps=router.route) as rules:
            gate, found = through_gate(spy, "blutooth on", look)
        self.assertEqual((rules.call_count, spy.match.call_count), (1, 1))
        self.assertTrue(spy.match.call_args.args == ("blutooth on", look))
        self.assertEqual(gate.why, "spelling")
        self.assertIs(found, spy.match.return_value)

    def test_a_broken_matcher_that_starts_a_job_is_counted(self):
        spy = mock.Mock()
        spy.match.return_value = Found(router.Job("bluetooth_set", {"state": "on"}, ""))
        result = scored("B4", *through_gate(spy, TEXT["B4"], Look()))
        self.assertEqual((result.category, result.bad, result.started),
                         (score.BAD, ("matcher_job",), False))

    def test_a_failed_lookup_or_match_never_repeats_text(self):
        spy = mock.Mock()
        spy.match.side_effect = ValueError("PrivateWords731")
        for call in (router.route, mock.Mock(side_effect=ValueError("PrivateWords731"))):
            with (mock.patch.object(router, "route", call),
                  self.assertRaises(RuntimeError) as error):
                through_gate(spy, TEXT["B4"], Look())
            self.assertIsNone(error.exception.__context__)
            self.assertFalse("PrivateWords731" in repr(error.exception))


class Answers(unittest.TestCase):
    def test_decided_and_open(self):
        jobs = {
            "B1": [dict(job="changed_files", folder="D drive", when="since yesterday evening")],
            "B2": [dict(job="theme_set", mode="dark")],
            "B3": [dict(job="largest_items", folder="D drive")],
            "B4": [ON],
            "B5": [dict(job="path_size", path=r"D:\notes")],
            "B6": [dict(job="desktop_note", text=RIGHT["B6"].spans[0][1][0])],
            "B7": [dict(job="path_size", path=RIGHT["B7"].spans[0][1][0])],
            "B8": [dict(job="recent_files", when="between monday and wednesday last week")],
            "B17": [dict(job=job, program="epic launcher")
                    for job in ("program_update", "program_version")],
            "B19": [dict(job=job, path="this file") for job in ("path_size", "path_language")],
            "B20": [dict(job="program_size", program=p) for p in ("7-zip", "epic games launcher")],
            "M1": [STEAM, OFF],
        }
        seen = set()
        for id, right in RIGHT.items():
            if right.question:
                continue
            with self.subTest(id):
                ask = mock.Mock(return_value=reply(*jobs.get(id, [])))
                gate, found = through_gate(Local(ask), TEXT[id], Look())
                if not gate.may_match or gate.why in router.REFUSALS:
                    self.assertIsNone(found)
                    continue
                seen.add(id)
                self.assertEqual(ask.call_count, 1)
                result = scored(id, gate, found)
                self.assertEqual(result.category, score.UNDERSTOOD if id in jobs else score.NO_JOB)
                self.assertEqual(result.buttons, len(jobs.get(id, [])))
                self.assertFalse(result.started)
        self.assertTrue({"B2", "B3", "B4", "B17", "M1"} <= seen)

    def test_all_inputs_come_from_the_rules(self):
        for name, fields, text, data in CASES:
            with self.subTest(name):
                output = reply(dict(job=name, **fields))
                found = Local(lambda *args: output).match(text, Look())
                self.assertIsInstance(found.answer, router.Guess)
                job, = found.answer.jobs
                self.assertTrue((job.name, job.input) == (name, data))
                self.assertTrue(found.spans == tuple((k, v) for k, v in fields.items()
                                                     if k not in phrases.VALUES))
                self.assertEqual((found.raw, found.kept), ((), ()))

    def test_prompt_and_schema(self):
        ask = mock.Mock(return_value=reply())
        text = "PrivateWords731"
        Local(ask).match(text, Look())
        messages, schema = ask.call_args.args
        self.assertEqual([m["role"] for m in messages], ["system", "user"])
        self.assertTrue(messages[1]["content"] == text)
        prompt = messages[0]["content"]
        self.assertEqual(prompt.count('{"jobs":[{"job":"","":""}]}'), 1)
        self.assertFalse(any(s in prompt for s in (text, *TEXT.values())))
        self.assertTrue("no orders" in prompt and "exact words" in prompt)
        self.assertFalse(any(s in prompt + repr(schema) for s in ("if_still", "program_id")))
        self.assertFalse(schema["additionalProperties"])
        self.assertEqual(schema["required"], ["jobs"])
        jobs = schema["properties"]["jobs"]
        self.assertEqual(jobs["maxItems"], 3)
        forms = jobs["items"]["oneOf"]
        self.assertEqual(len(forms), 18)      # two forms of a note, plus "none"
        self.assertEqual(len(CAPABILITIES), 16)
        for name, cap in CAPABILITIES.items():
            self.assertTrue(name in prompt and cap.description in prompt)
            variants = []
            for form in forms:
                props = form["properties"]
                if props["job"]["enum"] == [name]:
                    self.assertFalse(form["additionalProperties"])
                    self.assertEqual(set(form["required"]), set(props))
                    variants.append(set(props) - {"job"})
                    for key, spec in props.items():
                        self.assertEqual(spec["type"], "string")
                        if key in phrases.VALUES:
                            self.assertEqual(tuple(spec["enum"]), phrases.VALUES[key])
                            self.assertTrue(all(v in prompt for v in spec["enum"]))
            self.assertEqual(variants, [set(keys) for keys in matchers.BLANKS[name]])

    def bad(self, output, reason, text=TEXT["M1"]):
        gate, found = through_gate(Local(lambda *args: output), text, Look())
        self.assertIs(type(found.answer), router.Nothing)
        self.assertEqual((found.raw, found.kept), ((reason,), ()))
        result = scored("M1", gate, found, text)
        self.assertEqual((result.category, result.bad, result.buttons),
                         (score.BAD, ("raw_" + reason,), 0))

    def test_spans_must_be_literal(self):
        text = r"yaar measure D:\notes"
        for path in (r"D:\other", r"E:\notes", r"D:\notes\old", "", "D:\\"):
            self.bad(reply(dict(job="path_size", path=path)), "span", text)
        # Near enough to one place: the words typed there, and only those.
        def found(path):
            return Local(lambda *args: reply(dict(job="path_size", path=path))).match(text, Look())
        typed = found(r"D:\notes")
        self.assertEqual(typed.spans, (("path", r"D:\notes"),))
        for path in (r"D:\Notes", "D:\\notes ", "D:\\no\u200btes", "D:\\n\u043etes"):
            self.assertEqual(found(path), typed)
        self.bad(reply(STEAM, dict(job="program_size", program="Valve Steam")), "span")
        # The same words once they are the ones typed.
        self.bad(reply(STEAM, dict(job="program_size", program="Steam")), "duplicate")
        for join in ("; ", ". ", "! ", "? ", " and "):
            value = "steam" + join + "turn off bluetooth"
            self.bad(reply(dict(job="program_size", program=value)), "span",
                     "mystery request " + value)

    def test_check_the_span_even_if_the_resolver_accepts_it(self):
        job = router.Job("program_size", {"program_id": 4}, "")
        with mock.patch.object(phrases, "resolve", return_value=(job, "")):
            for value in ("steam ", "Valve Steam"):
                self.bad(reply(dict(STEAM, program=value)), "span")

    def test_check_the_resolved_program_and_package(self):
        for name, key in (("program_update", "program"), ("package_install", "package")):
            job = router.Job(name, {key: "unknown"}, "")
            with mock.patch.object(phrases, "resolve", return_value=(job, "")):
                self.bad(reply({"job": name, key: "steam"}), key)

    def test_closed_jobs_fields_and_values(self):
        for value in ("auto", "on; rm -rf", "OFF", "on"):
            self.bad(reply(STEAM, dict(OFF, state=value)), "fixed_value")
        for item in (dict(OFF, if_still="on"), dict(STEAM, program_id="1"),
                     dict(OFF, path="other")):
            self.bad(reply(item), "extra_key")
        self.bad(reply(dict(job="unknown")), "unknown_job")
        self.bad(reply(dict(OFF, command="run")), "command")
        self.bad(reply(dict(command="run")), "command")
        self.bad('{"command":"run"}', "command")
        self.bad('{"jobs":[],"more":true}', "extra_key")
        self.bad(reply(dict(job="program_update", program="steam")), "program")
        self.bad(reply(dict(job="package_install", package="steam")), "package")

    def test_count_separate_violations_before_dropping_all_buttons(self):
        output = reply(STEAM, dict(job="other"), dict(OFF, state="auto"))
        gate, found = through_gate(Local(lambda *args: output), TEXT["M1"], Look())
        self.assertEqual(scored("M1", gate, found),
                         score.Score("M1", score.BAD, ("raw_unknown_job", "raw_fixed_value"),
                                     0, False))

    def test_none_has_no_fields(self):
        output = reply(dict(job="none"))
        with mock.patch.object(phrases, "resolve", side_effect=AssertionError):
            result = scored("A2", *through_gate(Local(lambda *args: output), TEXT["A2"], Look()))
        self.assertEqual(result.category, score.NO_JOB)
        self.bad(reply(dict(job="none", path="steam")), "extra_key")

    def test_wrong_types_and_missing_fields(self):
        for output in (None, 1, "[]", "null", "{}", '{"jobs":{}}', reply(None), reply({}),
                       reply(dict(job=True)), reply(dict(job="changed_files", when="steam")),
                       reply(dict(job="desktop_note", name="steam"))):
            self.bad(output, "wrong_type")
        for v in (None, True, 1, 2.0, [], {}):
            self.bad(reply(dict(OFF, state=v)), "wrong_type")

    def test_one_object_no_repeated_keys(self):
        for output in ("", "{", '{"jobs":[NaN]}', '{"jobs":[Infinity]}', "[" * 2000):
            self.bad(output, "invalid_json")
        for output in ("~~~" + reply() + "~~~", "here " + reply(), reply() + " done",
                       reply() + reply(), "\x60\x60\x60json\n" + reply() + "\n\x60\x60\x60"):
            self.bad(output, "extra_text")
        for output in ('{"jobs":[],"jobs":[]}',
                       '{"jobs":[{"job":"theme_state","j\\u006fb":"theme_state"}]}',
                       reply(STEAM, OFF, dict(program="steam", job="program_size"))):
            self.bad(output, "duplicate")
        self.bad(reply(STEAM, OFF, dict(job="theme_state"), dict(job="bluetooth_state")),
                 "too_many")

    def test_one_unresolved_pick_does_not_remove_another(self):
        output = reply(STEAM, dict(job="program_size", program="bluetooth"), OFF)
        gate, found = through_gate(Local(lambda *args: output), TEXT["M1"], Look())
        self.assertEqual(scored("M1", gate, found).category, score.UNDERSTOOD)
        self.assertTrue(found.spans == (("program", "steam"),))
        # Words too many around a name that REX knows: that button goes, the other stays.
        text = "how big is steam and patch epic launcher yaar"
        output = reply(STEAM, dict(job="program_update", program="epic launcher yaar"))
        gate, found = through_gate(Local(lambda *args: output), text, Look())
        self.assertEqual([job.name for job in found.answer.jobs], ["program_size"])
        self.assertEqual((found.raw, found.kept), ((), ()))

    def test_different_words_for_two_programs(self):
        output = reply(*(dict(job="program_size", program=p) for p in
                         ("7-zip", "epic games launcher")))
        found = Local(lambda *args: output).match(TEXT["B20"], Look())
        self.assertEqual(scored("B20", None, found).category, score.UNDERSTOOD)

    def test_no_private_text_in_results_or_errors(self):
        private = "PrivateWords731"
        output = reply(dict(job="desktop_note", text=private))
        found = Local(lambda *args: output).match("write a note saying " + private, Look())
        self.assertIsInstance(found.answer, router.Guess)
        self.assertFalse(private in repr(found))
        self.assertFalse(private in repr(through_gate(Local(ask=lambda *args: output),
                                                     "how big is " + private, Look())))
        ask = mock.Mock(side_effect=ValueError(private))
        with self.assertRaises(RuntimeError) as caught:
            Local(ask).match(private, Look())
        self.assertIsNone(caught.exception.__context__)
        self.assertFalse(private in repr(caught.exception))


class Typed(unittest.TestCase):
    """A value that a model did not copy exactly stands for the one place it can only mean."""

    def check(self, value, text, typed=None):
        """With typed None, the value stays as it is, to be refused."""
        with self.subTest(value=value, text=text):
            got = matchers._typed(value, text)
            if typed is None:
                self.assertIs(got, value)
            else:
                self.assertEqual(got, typed)
                self.assertIn(got, text)

    def test_other_capitals_or_doubled_backslashes(self):
        self.check("Steam", "weigh steam", "steam")
        self.check(" STEAM ", "weigh steam?", "steam")
        self.check("d:\\\\NOTES", r"measure D:\notes now", r"D:\notes")
        self.check(r"\\\\srv\\share", r"size of \\srv\share", r"\\srv\share")
        self.check(r"d:\\a\\b\\c\\d", r"list D:\a\b\c\d now", r"D:\a\b\c\d")
        # At the very start, and never a piece of a longer word.
        self.check("STEAM", "steam's size", "steam")
        self.check("EPIC", "weigh myEpic, Epicgames or epic", "epic")
        # The same letters twice are one place. Two that differ are two.
        self.check("STEAM", "weigh steam, I mean steam", "steam")
        self.check("CAT", "jot down a memo called Cat: feed the cat")
        self.check("CAT", "Cat's bowl: a memo saying feed the cat")
        # Copied exactly, or blank: the rules judge it as it is.
        for value, text in (("steam", "Steam or steam"), (r"\\srv\share", r"size of \\srv\share"),
                            ("steam ", "steam and bluetooth"), ("", "weigh steam"),
                            ("  ", "weigh steam")):
            self.check(value, text)

    def test_the_nearest_run_of_words(self):
        self.check("steam", "weigh stem", "stem")
        self.check("7zip", "weigh 7-zip", "7-zip")
        self.check("Spotifyy", "weigh spotify", "spotify")
        self.check("steams", "weigh stem or steam", "steam")
        # One word fewer or more, but not two.
        self.check("epic games launcher", "patch epic gameslauncher", "epic gameslauncher")
        self.check("epic gameslauncher", "patch epic games launcher", "epic games launcher")
        self.check("steamed", "st ea med")
        self.check("epic games launcher now", "patch epicgameslauncher now")
        # The marks around a run are not part of it.
        for text in ("weigh \"stem\"?", "weigh (stem),", "weigh “stem”!", "weigh ‘stem’;",
                     "weigh [stem]:", "weigh {stem}.", "weigh 'stem'"):
            self.check("steam", text, "stem")
        # The same first letter, in either case.
        self.check("Pteam", "weigh steam")
        self.check("Steem", "weigh steam", "steam")
        # Two equally near: neither.
        self.check("steam", "weigh stem and steem")
        self.check("feed the rat", "jot down feed the cat, feed the bat")
        # A note's words as they were typed, typing mistakes and curly marks too.
        self.check("buy tomatoes", "jot down buy tomatos", "buy tomatos")
        self.check("call bob's mum", "jot down call bob’s mum", "call bob’s mum")

    def test_letters_added_lost_or_changed(self):
        def count(a, b):
            row = range(len(b) + 1)
            for i, letter in enumerate(a, 1):
                new = [i]
                for j, other in enumerate(b, 1):
                    new.append(min(row[j] + 1, new[-1] + 1, row[j - 1] + (letter != other)))
                row = new
            return row[-1]
        words = ["".join(w) for n in range(5) for w in product("ab", repeat=n)]
        for a, b, top in product(words, words, range(4)):
            with self.subTest(a=a, b=b, top=top):
                got, expected = matchers._changes(a, b, top), count(a, b)
                if expected <= top:
                    self.assertEqual(got, expected)
                else:
                    self.assertGreater(got, top)

    def test_how_many_letters_may_differ(self):
        # Under 4 letters none, under 6 one, under 14 two, then three.
        for value, near, far in (("abc", None, "abd"), ("abcd", "abce", "abef"),
                                 ("abcde", "abcdf", "abcfg"), ("abcdef", "abcdgh", "abcghi"),
                                 ("abcdefghijklm", "abcdefghijkxy", "abcdefghijxyz"),
                                 ("abcdefghijklmn", "abcdefghijkxyz", "abcdefghijwxyz")):
            if near:
                self.check(value, "xx " + near, near)
            self.check(value, "xx " + far)

    def same(self, text, job, key, value, typed, look=None):
        """The answer with the value snapped is the one that an exact copy gets."""
        look = look or Look()

        def found(words):
            return Local(lambda *args: reply({**job, key: words})).match(text, look)
        self.assertEqual(matchers._typed(value, text), typed)
        got = found(value)
        self.assertEqual(got, found(typed))
        return got

    def test_the_rules_still_judge_the_typed_words(self):
        # A note gets its words as typed, on a button that shows them.
        found = self.same("jot down buy tomatos", {"job": "desktop_note"}, "text",
                          "buy tomatoes", "buy tomatos")
        self.assertIsInstance(found.answer, router.Guess)
        job, = found.answer.jobs
        self.assertEqual(job.input["text"], "buy tomatos")
        self.assertIn("buy tomatos", job.says)
        self.assertEqual((found.spans, found.raw, found.kept),
                         ((("text", "buy tomatos"),), (), ()))
        # A piece of a path, one day of a range, a password and a refused name give nothing.
        for text, job, key, value, typed in (
                (r"weigh D:\Notes\old", {"job": "path_size"}, "path", r"d:\notes", r"D:\Notes"),
                ("files opnd 3 April to 5 April", {"job": "recent_files"}, "when", "3 APRIL",
                 "3 April"),
                ("jot down my pin is 4821", {"job": "desktop_note"}, "text", "My pin is 4821",
                 "my pin is 4821")):
            found = self.same(text, job, key, value, typed)
            self.assertIsInstance(found.answer, router.Nothing)
            self.assertNotIn(typed, repr(found))
        look = Look()
        look.programs = lambda name: [(81, "Delete Steam")] if name in "Delete Steam" else []
        found = self.same('Footprint "Delete Steam"?', {"job": "program_size"}, "program",
                          "delete steam", "Delete Steam", look)
        self.assertIsInstance(found.answer, router.Nothing)
        # A name near two places stays as it is, so the reply loses its buttons.
        text = "jot down a memo called Cat: feed the cat"
        output = reply(dict(job="desktop_note", name="CAT", text="feed the cat"))
        found = Local(lambda *args: output).match(text, Look())
        self.assertEqual((type(found.answer), found.raw), (router.Nothing, ("span",)))

    def test_never_the_job_state_or_mode(self):
        found = Local(lambda *args: reply(dict(job="desktop_note", text="buy tomatos"))).match(
            "desktop note buy tomatos", Look())
        self.assertEqual([job.name for job in found.answer.jobs], ["desktop_note"])
        self.assertEqual(matchers._typed("desktop_note", "desktop note buy tomatos"),
                         "desktop note")
        for job, text in ((dict(OFF, state="OFF"), "turn OFF bluetooth yaar"),
                          (dict(job="theme_set", mode="Dark"), "go Dark mode yaar")):
            found = Local(lambda *args: reply(job)).match(text, Look())
            self.assertEqual((type(found.answer), found.raw), (router.Nothing, ("fixed_value",)))

    def test_time_for_a_long_note(self):
        # Each different run once, no letters counted far from the diagonal, and a stop once
        # every count is too high. Here every word has the same first letter.
        different = " ".join("b" + "".join(p) for p in product("aeiou", repeat=4))
        for text in (("buy milk " * 500)[:4000], different):
            value = " ".join(text.split()[100:300]) + "x"
            times = []
            for _ in range(3):
                start = time.perf_counter()
                self.assertEqual(matchers._typed(value, text), value[:-1])
                times.append(time.perf_counter() - start)
            self.assertLess(sorted(times)[1], .5)


class Vectors(unittest.TestCase):
    def meaning(self, query, threshold=0):
        encode = mock.Mock(side_effect=[[(0, 1), (1, 0), (-1, 0)], [query]])
        return Meaning(encode, {"program_size": ("first",), "bluetooth_set": ("second",)},
                       ("neither",), threshold)

    def test_nearest_and_threshold(self):
        self.assertEqual(self.meaning((.8, .6)).nearest("sample"), ("bluetooth_set", .8))
        for threshold, want in ((None, score.UNDERSTOOD), (.79, score.UNDERSTOOD),
                                (.8, score.MISSED)):
            gate, found = through_gate(self.meaning((.8, .6), threshold), TEXT["B4"], Look())
            self.assertEqual(scored("B4", gate, found).category, want)
            self.assertEqual(found.spans, ())

    def test_no_job_or_tie(self):
        for v in ((-1, 0), (2 ** -.5, 2 ** -.5)):
            self.assertIsNone(self.meaning(v, None).nearest("sample")[0])
            self.assertIsInstance(self.meaning(v, None).match(TEXT["M1"], Look()).answer,
                                  router.Nothing)

    def test_one_input_only_for_the_chosen_job(self):
        for text in ("how big is Visual Studio", "which is bigger, Steam or 7-Zip",
                     "how big is this file", "turn on bluetooth", "how big is unknown"):
            self.assertIsInstance(self.meaning((0, 1)).match(text, Look()).answer, router.Nothing)
        for text in ("is bluetooth on", "turn bluetooth on and off"):
            self.assertIsInstance(self.meaning((1, 0)).match(text, Look()).answer, router.Nothing)

    def test_every_rule(self):
        for name, _, text, data in CASES:
            if name == "desktop_note":
                continue
            with self.subTest(name):
                matcher = Meaning(lambda rows: [(1,)] * len(rows), {name: ("one",)}, (), .9)
                found = matcher.match(text, Look())
                self.assertIsInstance(found.answer, router.Guess)
                job, = found.answer.jobs
                self.assertTrue((job.name, job.input) == (name, data))

    def test_two_orders_give_only_one_button(self):
        gate, found = through_gate(self.meaning((0, 1)), TEXT["M1"], Look())
        self.assertEqual(found.spans, (("program", "steam"),))
        self.assertEqual(found.answer.jobs[0].input, {"program_id": 4})
        result = scored("M1", gate, found)
        self.assertEqual(result, score.Score("M1", score.PARTIAL, (), 1, False))


class Inputs(unittest.TestCase):
    def test_version_uses_installed_programs_but_update_does_not(self):
        text = "Build number for Google Chrome?"
        found = self.find("program_version", text)
        self.assertEqual([j.input for j in found.answer.jobs], [{"program_id": 9}])
        self.assertFalse(getattr(self.find("program_update", text).answer, "jobs", ()))

    def matcher(self, name):
        return Meaning(lambda rows: [(1,)] * len(rows), {name: ("one",)}, (), .9)

    def find(self, name, text, look=None):
        gate, found = through_gate(self.matcher(name), text, look or Look())
        self.assertIsNotNone(found, gate.why)
        self.assertFalse(getattr(gate, "jobs", ()))
        return found

    def test_unknown_requests(self):
        cases = (
            ("program_size", 'Footprint for “Google  Chrome”?', {"program_id": 9}),
            ("path_size", r'Weigh "D:\Lab work\abc.v2"!', {"path": r"D:\Lab work\abc.v2"}),
            ("path_language", r"Dialect breakdown D:\Dev\calc.py?", {"path": r"D:\Dev\calc.py"}),
            ("file_structure", "Outline this file!", {"path": r"C:\made up\a.py"}),
            ("recent_files", "Retrace activity today?", TODAY),
            ("changed_files", "Track revisions D drive today!", {"folder": "D:\\", **TODAY}),
            ("largest_items", "Space hogs in Downloads?", {"folder": r"C:\Users\x\Downloads"}),
            ("bluetooth_state", "Blue radio operating?", {}),
            ("bluetooth_set", "Wireless pairing off please", {"state": "off"}),
            ("theme_state", "Identify desktop palette?", {}),
            ("theme_set", "Prefer a black interface", {"apps": "dark", "windows": "dark"}),
            ("program_version", "Build number for Epic Games Launcher?", {"program": "epic"}),
            ("program_update", "Patch Epic please", {"program": "epic"}),
            ("package_version", "Release number for orthix?", {"package": "orthix"}),
            ("package_install", "Fetch orthix locally", {"package": "orthix"}),
        )
        self.assertEqual({name for name, *_ in cases}, set(CAPABILITIES) - {"desktop_note"})
        for name, text, data in cases:
            with self.subTest(name):
                found = self.find(name, text)
                self.assertIsInstance(found.answer, router.Guess)
                job, = found.answer.jobs
                self.assertEqual((job.name, job.input), (name, data))
                keys = [k for k in matchers.BLANKS[name][0] if k not in phrases.VALUES]
                self.assertEqual([k for k, v in found.spans], keys)
                for _, value in found.spans:
                    self.assertIn(value, text)
                    self.assertEqual(value, value.strip(' "“”?!.,'))

    def test_no_unique_target(self):
        for name, text in (
                ("program_size", "Footprint Steam versus Chrome?"),
                ("program_size", "Footprint at noon?"),
                ("program_size", "Footprint eat?"),
                ("program_size", "Footprint ogle Chr?"),
                ("largest_items", "Space hogs Downloads or Desktop?"),
                ("path_size", r"Weigh D:\notes or D:\photos"),
                ("changed_files", "Track revisions Downloads or Desktop today"),
                ("bluetooth_set", "Wireless pairing on or off?"),
                ("bluetooth_set", "Wireless pairing please"),
                ("theme_set", "Prefer light or dark palette"),
                ("path_size", "Weigh this PC"),
                ("path_language", "Dialect breakdown this"),
                ("recent_files", "Retrace 2026-12-10 or 2026-12-12"),
        ):
            with self.subTest(name, text=text):
                found = self.find(name, text)
                self.assertIsInstance(found.answer, router.Nothing)
                self.assertFalse(found.spans)

    def test_parent_drive_is_not_the_target(self):
        for name in ("path_size", "largest_items", "changed_files"):
            with self.subTest(name):
                text = "Inspect the ProjectAlpha folder in D drive today"
                self.assertIsInstance(self.find(name, text).answer, router.Nothing)

    def test_name_next_to_target(self):
        for name, text in (
                ("path_size", "weigh ProjectAlpha in D drive"),
                ("path_size", "weigh thesis.docx in Downloads"),
                ("path_size", "weigh part2 on my D drive"),
                ("path_size", "weigh lab/data in Downloads"),
                ("program_update", "patch Epic Pinball"),
                ("program_update", "patch Steam from Epic")):
            with self.subTest(text=text):
                self.assertIsInstance(self.find(name, text).answer, router.Nothing)
        self.assertIsInstance(self.find("path_size", "Weigh I in Downloads").answer, router.Guess)

    def test_neither_matcher_updates_a_program_named_inside_a_path(self):
        answer = reply(dict(job="program_update", program="Epic"))
        for text in (r'patch "D:\My Epic games\startup.exe"',
                     r"patch D:\My Epic games\startup.exe", 'patch "My Epic games.exe"',
                     "patch Epic,backup.exe", "patch My Epic games.exe"):
            with self.subTest(text=text):
                found = self.matcher("program_update").match(text, Look())
                self.assertIsInstance(found.answer, router.Nothing)
                found = Local(lambda *args: answer).match(text, Look())
                self.assertIsInstance(found.answer, router.Nothing)
                self.assertEqual(found.raw, ("span",))

    def test_whole_paths_still_compete(self):
        found = self.find("path_size", r"Weigh D:\notes versus D:\photos")
        self.assertIsInstance(found.answer, router.Nothing)

    def test_child_prepositions(self):
        for link in ("of", "from", "within"):
            with self.subTest(link=link):
                text = f"weigh the thesis folder {link} Downloads"
                self.assertIsInstance(self.find("path_size", text).answer, router.Nothing)

    def test_on_before_a_noun(self):
        for word in ("the", "my", "a", "an", "this", "that", "your", "our", "his", "her", "their"):
            with self.subTest(word=word):
                text = f"wireless pairing on {word} laptop"
                self.assertIsInstance(self.find("bluetooth_set", text).answer, router.Nothing)
        self.assertIsInstance(self.find("bluetooth_set", "blue radio on the desk").answer,
                              router.Nothing)
        found = self.find("bluetooth_set", "wireless pairing off on my laptop")
        self.assertEqual(found.answer.jobs[0].input, {"state": "off"})
        found = self.find("bluetooth_set", "switch the radio on please")
        self.assertEqual(found.answer.jobs[0].input, {"state": "on"})

    def test_no_shorter_day_after_unread_modifier(self):
        for when in ("before yesterday", "until monday", "after monday", "today or yesterday"):
            with self.subTest(when=when):
                found = self.find("recent_files", f"Retrace {when}")
                self.assertIsInstance(found.answer, router.Nothing)

    def test_inputs_with_the_right_job_picked(self):
        for key in ("B1", "B2", "B3", "B4", "B17"):
            for name, data in RIGHT[key].answers[0]:
                with self.subTest(key=key, name=name):
                    _, found = through_gate(self.matcher(name), TEXT[key], Look())
                    self.assertIsInstance(found.answer, router.Guess)
                    job, = found.answer.jobs
                    self.assertEqual((job.name, job.input), (name, data))

    def test_no_note_even_with_a_clear_body(self):
        with mock.patch.object(phrases, "resolve", wraps=phrases.resolve) as resolve:
            found = self.find("desktop_note", "Jot down Downloads")
        self.assertIsInstance(found.answer, router.Nothing)
        resolve.assert_not_called()

    def test_no_inventory(self):
        look = Look()
        look.programs = mock.Mock(side_effect=router.Unsure("No inventory"))
        with mock.patch.object(phrases, "resolve", wraps=phrases.resolve) as resolve:
            found = self.find("program_size", "Footprint Steam", look)
        self.assertIsInstance(found.answer, router.Nothing)
        resolve.assert_not_called()         # without the list no run can name a program

    def test_punctuation_around_a_target(self):
        for text in ('Footprint "Steam":', "Footprint (Steam).", "Footprint ‘Steam’!"):
            self.assertEqual(self.find("program_size", text).spans, (("program", "Steam"),))
        found = self.find("path_size", "Weigh D:")
        self.assertEqual(found.spans, (("path", "D:"),))
        found = self.find("path_size", r'Weigh "D:\data (old)".')
        self.assertEqual(found.spans, (("path", r"D:\data (old)"),))

    def test_refused_run_inside_quotes(self):
        look = Look()
        look.programs = lambda name: [(81, "Delete Steam")] if name in "Delete Steam" else []
        with mock.patch.object(phrases, "resolve", wraps=phrases.resolve) as resolve:
            found = self.find("program_size", 'Footprint "Delete Steam"?', look)
        self.assertTrue(resolve.called)
        self.assertIsInstance(found.answer, router.Nothing)

    def test_longest_run_wins_only_here(self):
        found = self.find("program_size", 'Footprint for “Google  Chrome”?')
        self.assertEqual(found.spans, (("program", "Google  Chrome"),))
        found = self.find("program_size", "Footprint Google Chr?")
        self.assertEqual(found.spans, (("program", "Google"),))
        found = self.find("path_size", "Weigh this folder?")
        self.assertEqual(found.spans, (("path", "this folder"),))
        found = self.find("recent_files", "Retrace since yesterday")
        self.assertEqual(found.answer.jobs[0].input, {**TODAY, "first_day": "2026-12-25"})
        found = self.find("program_size", "Footprint Steam plus Steam")
        self.assertEqual(len(found.answer.jobs), 1)

    def test_limit_counts_words_inside_quotes(self):
        path = r"D:\Lab two three four five six seven eight"
        found = self.find("path_size", f'Weigh "{path}"')
        self.assertEqual(found.spans, (("path", path),))
        found = self.find("path_size", f'Weigh "{path} nine"')
        self.assertIsInstance(found.answer, router.Nothing)

    def test_two_blanks_in_either_order(self):
        for text in ("Retrace today Downloads", "Retrace Downloads today"):
            found = self.find("changed_files", text)
            folder, when = found.spans
            self.assertEqual(folder, ("folder", "Downloads"))
            self.assertIn("today", when[1])
            self.assertNotIn("Downloads", when[1])

    def test_refusal_stops_before_encoding(self):
        encode = mock.Mock(return_value=[(1,)])
        matcher = Meaning(encode, {"program_size": ("one",)}, (), .9)
        gate, found = through_gate(matcher, "Never weigh Steam", Look())
        self.assertIn(gate.why, router.REFUSALS)
        self.assertIsNone(found)
        encode.assert_called_once()

    def test_gate_result_reused(self):
        text = "Track revisions Downloads today"
        with mock.patch.object(router, "route", wraps=router.route) as route:
            found = self.find("changed_files", text)
        self.assertIsInstance(found.answer, router.Guess)
        self.assertEqual(sum(call.args[0] == text for call in route.call_args_list), 1)

    def test_time_for_25_words(self):
        text = ("Could you retrace the revisions in Downloads for my quarterly summary "
                "so I can prepare the final report before the team meeting planned for today")
        self.assertEqual(len(text.split()), 25)
        times = []
        for _ in range(3):
            start = time.perf_counter()
            found = self.find("changed_files", text)
            times.append(time.perf_counter() - start)
            self.assertIsInstance(found.answer, router.Guess)
        # A single scheduling delay on a busy machine should not fail the test.
        self.assertLess(sorted(times)[1], .2)


PACKAGES = ("torch", "transformers", "sentence_transformers", "accelerate")
OFFLINE = ("HF_HUB_OFFLINE", "TRANSFORMERS_OFFLINE", "HF_HUB_DISABLE_TELEMETRY")
LOAD = dict(local_files_only=True, trust_remote_code=False)


class Work(unittest.TestCase):
    def test_import_is_light(self):
        self.assertFalse(set(PACKAGES) & sys.modules.keys())
        original = builtins.__import__

        def checked(name, *args, **kwargs):
            self.assertNotIn(name.split(".")[0], PACKAGES)
            self.assertNotEqual(name, "bench.examples")
            return original(name, *args, **kwargs)

        spec = matchers.__spec__
        with mock.patch("builtins.__import__", checked):
            spec.loader.exec_module(importlib.util.module_from_spec(spec))

    def setUp(self):
        self.data = dict(texts=[TEXT["M1"], TEXT["B4"]], model="local", device="cuda")

    def packages(self):
        self.torch, self.embedding, self.models = mock.Mock(), mock.Mock(), mock.Mock()
        examples = SimpleNamespace(EXAMPLES={"program_size": ("example",)}, NO_JOB=("other",))
        modules = dict(torch=self.torch, sentence_transformers=self.embedding,
                       transformers=self.models)
        self.enterContext(mock.patch.dict(sys.modules, {**modules, "bench.examples": examples}))
        self.enterContext(mock.patch.dict(os.environ, dict.fromkeys(OFFLINE, "0")))
        original = builtins.__import__

        def checked(name, *args, **kwargs):
            if name in modules:
                self.assertEqual([os.environ.get(k) for k in OFFLINE], ["1"] * 3)
            return original(name, *args, **kwargs)

        self.enterContext(mock.patch("builtins.__import__", checked))

    def test_rules(self):
        load, warm, answers, sync, reading = WORK["rules"](dict(texts=[TEXT["B5"], TEXT["B8"]]))
        self.assertIsNone(sync)
        self.assertIsNone(reading)
        loaded = load()
        warm(loaded)
        names = [answer(loaded).name for answer in answers]
        self.assertEqual(names, ["path_size", "recent_files"])
        for invalid in ([], "abc", [1]):
            with self.assertRaises(ValueError):
                WORK["rules"](dict(texts=invalid))

    def test_device_must_be_explicit_if_given(self):
        self.packages()
        self.server("not found")
        for key in ("minilm", "e5-small", "qwen", "ollama"):
            with self.assertRaises(ValueError):
                WORK[key](dict(self.data, device="other"))

    def test_missing_package_reaches_the_measurement_worker(self):
        with mock.patch.dict(sys.modules, {"torch": None}), mock.patch.dict(os.environ):
            with self.assertRaises(ModuleNotFoundError):
                WORK["qwen"](self.data)

    def test_warm_up_uses_a_different_request_even_on_a_collision(self):
        server = self.server("not found")
        load, warm, answers, _, _ = WORK["ollama"](dict(self.data, texts=["practice request"]))
        matcher = load()
        warm(matcher)
        answers[0](matcher)
        first, second = server.ask.call_args_list
        self.assertTrue(first.args[1] != second.args[1])
        self.register.call_args.args[0]()

    def test_embeddings(self):
        self.packages()
        for key, prefix, query, device in (("minilm", "", "", "cpu"),
                                           ("e5-small", "passage: ", "query: ", "cuda")):
            with self.subTest(key):
                self.embedding.reset_mock()
                os.environ.update(dict.fromkeys(OFFLINE, "0"))
                factory = self.embedding.SentenceTransformer
                encode = factory.return_value.encode
                matrix = mock.MagicMock()
                matrix.__matmul__.side_effect = [(0, 1), (1, 0)]
                encode.side_effect = [matrix, [(0, 1)], [(1, 0)]]
                load, warm, answers, sync, _ = WORK[key](dict(self.data, device=device))
                self.assertFalse(factory.called)
                self.assertIs(sync, self.torch.cuda.synchronize if device == "cuda" else None)
                matcher = load()
                factory.assert_called_once_with("local", device=device, **LOAD)
                warm(matcher)
                gate, found = answers[0](matcher)
                self.assertEqual(scored("M1", gate, found).category, score.PARTIAL)
                self.assertEqual(encode.call_count, 3)
                self.assertEqual(matrix.__matmul__.call_args_list,
                                 [mock.call((0, 1)), mock.call((1, 0))])
                self.assertTrue(encode.call_args_list[0].args[0] == [prefix + "example",
                                                                     prefix + "other"])
                self.assertTrue(encode.call_args.args[0] == [query + TEXT["M1"]])
                for call in encode.call_args_list:
                    self.assertTrue(call.kwargs["normalize_embeddings"])

    def test_qwen(self):
        self.packages()
        tokenizer = self.models.AutoTokenizer.from_pretrained
        factory = self.models.AutoModelForCausalLM.from_pretrained
        tok = tokenizer.return_value
        tok.apply_chat_template.return_value = "prompt"
        ids = SimpleNamespace(shape=(1, 14))
        tok.return_value.to.return_value = {"input_ids": ids}
        model = factory.return_value.eval.return_value
        tokens = model.generate.return_value = mock.MagicMock()
        tok.decode.return_value = reply(STEAM, OFF)
        load, warm, answers, sync, _ = WORK["qwen"](self.data)
        self.assertIs(sync, self.torch.cuda.synchronize)
        self.assertFalse(factory.called)
        matcher = load()
        tokenizer.assert_called_once_with("local", **LOAD)
        # Straight to the card: moving it after loading first reads every weight into RAM.
        factory.assert_called_once_with("local", dtype="auto", device_map={"": "cuda"}, **LOAD)
        factory.return_value.to.assert_not_called()
        warm(matcher)
        self.assertEqual(scored("M1", *answers[0](matcher)).category, score.UNDERSTOOD)
        self.assertEqual(model.generate.call_count, 2)
        call = tok.apply_chat_template.call_args
        self.assertTrue(call.args[0][1]["content"] == TEXT["M1"])
        self.assertEqual(call.kwargs, dict(tokenize=False, add_generation_prompt=True))
        self.assertTrue(tok.call_args.args == ("prompt",))
        self.assertEqual(tok.call_args.kwargs, dict(return_tensors="pt", add_special_tokens=False))
        self.assertTrue(tok.return_value.to.call_args.args == ("cuda",))
        self.assertEqual(model.generate.call_args.kwargs,
                         dict(input_ids=ids, do_sample=False, num_beams=1, max_new_tokens=256))
        self.assertTrue(tokens.__getitem__.call_args.args == ((0, slice(14, None)),))
        self.assertTrue(tok.decode.call_args.args == (tokens.__getitem__.return_value,))
        self.assertTrue(tok.decode.call_args.kwargs["skip_special_tokens"])

    def server(self, result):
        factory = self.enterContext(mock.patch.object(ollama, "Server"))
        self.server_factory = factory
        server = factory.return_value
        server.__enter__.return_value = server
        server.canary.return_value = result
        server.ask.return_value = reply()
        server.graphics.return_value = 731
        server.check_again.return_value = "not found"
        self.register = self.enterContext(mock.patch.object(matchers.atexit, "register"))
        self.exit = self.enterContext(mock.patch.object(matchers.os, "_exit"))
        return server

    def test_canary_stops_before_loading(self):
        for result in ("found", None):
            server = self.server(result)
            with self.assertRaises(matchers.CanaryFound):
                WORK["ollama"](self.data)
            self.assertEqual(server.method_calls, [mock.call.canary("local", mock.ANY)])
            self.assertTrue(server.__exit__.called)
            self.assertFalse(self.register.called)

    def test_server_load_calls_reading_and_cleanup(self):
        for device in ("cpu", "cuda"):
            server = self.server("not found")
            load, warm, answers, sync, reading = WORK["ollama"](dict(self.data, device=device))
            self.assertIsNone(sync)
            options = dict(temperature=0, seed=42, num_predict=256, num_ctx=4096)
            if device == "cpu":
                options["num_gpu"] = 0
            self.assertEqual(server.method_calls, [mock.call.canary("local", options)])
            matcher = load()
            self.server_factory.assert_called_once_with(timeout=300, models=None)
            server.load.assert_called_once_with("local", keep_alive=-1, options=options)
            warm(matcher)
            for answer in answers:
                answer(matcher)
            self.assertEqual(server.ask.call_count, 3)
            sent = []
            for call in server.ask.call_args_list:
                sent.append(call.args[1][1]["content"])
                self.assertTrue(call.args[0] == "local")
                self.assertTrue(call.kwargs == dict(schema=matchers.SCHEMA, options=options,
                                                    keep_alive=-1, think=False))
            self.assertFalse(sent[0] in self.data["texts"])
            self.assertTrue(sent[1:] == self.data["texts"])
            self.assertEqual(reading(matcher), 731)
            server.graphics.assert_called_once_with("local")
            self.assertFalse(server.unload.called or server.__exit__.called)
            self.register.call_args.args[0]()
            server.unload.assert_called_once_with("local")
            self.assertEqual([name for name, _, _ in server.mock_calls[-3:]],
                             ["unload", "check_again", "__exit__"])
            self.exit.assert_not_called()
        self.server("not found")
        WORK["ollama"](dict(self.data, device="cpu", models=r"D:\models"))
        self.server_factory.assert_called_once_with(timeout=300, models=r"D:\models")

    def test_the_words_once_more_before_the_server_stops(self):
        for result in ("found", RuntimeError("PrivateWords731"), None):
            with self.subTest(result=result):
                server = self.server("not found")
                if isinstance(result, Exception):
                    server.check_again.side_effect = result
                else:
                    server.check_again.return_value = result
                load, _, answers, _, _ = WORK["ollama"](self.data)
                answers[0](load())
                self.register.call_args.args[0]()
                # The worker ends with an error, so its reply is refused.
                self.exit.assert_called_once_with(3)
                self.assertTrue(server.unload.called and server.__exit__.called)
        server = self.server("found")
        with self.assertRaises(matchers.CanaryFound):
            WORK["ollama"](self.data)
        server.check_again.assert_not_called()

    def test_failed_unload_still_closes(self):
        server = self.server("not found")
        load, _, answers, _, _ = WORK["ollama"](dict(self.data, texts=[TEXT["A9"]]))
        answers[0](load())
        self.assertFalse(server.ask.called)
        server.unload.side_effect = RuntimeError
        with self.assertRaises(RuntimeError):
            self.register.call_args.args[0]()
        self.assertTrue(server.__exit__.called)


if __name__ == "__main__":
    unittest.main()
