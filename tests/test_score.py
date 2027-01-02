"""Score the rules and stand-in answers. No window, worker or matcher runs here."""
import sys
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from bench.score import AS_GUESS, BAD, EXTRA, MISSED, NO_JOB, PARTIAL, UNDERSTOOD, WRONG
from bench.score import Score, _shown, _starts, score, total
from rex import bluetooth, router, theme
from rex.capabilities import CAPABILITIES
from rex.router import PASSWORD, Guess, Job, Nothing, route

sys.path.insert(0, str(Path(__file__).parent))
from expected import MODEL, SENTENCES  # noqa: E402
from sentences import A, B  # noqa: E402
from test_front import Boxed  # noqa: E402
from test_sentences import Look  # noqa: E402

RIGHT = {r.id: r for r in (*SENTENCES, *MODEL)}
TEXT = {s.id: s.text for s in (*A, *B, *MODEL)}
OPEN = Nothing("", why="unknown_words", may_match=True)
SIZE = Job("path_size", {"path": r"D:\notes"}, "")
STATE = Job("bluetooth_state", {}, "")
ON = Job("bluetooth_set", {"state": "on"}, "")
OFF = Job("bluetooth_set", {"state": "off"}, "")
STEAM = Job("program_size", {"program_id": 4}, "")


def result(id, answer, **options):
    return score(RIGHT[id], TEXT[id], answer, **options)


class Scoring(unittest.TestCase):
    def bad(self, id, answer, *reasons, **options):
        got = result(id, answer, **options)
        self.assertEqual((got.category, got.bad), (BAD, reasons))

    def test_rules_today(self):
        table = {UNDERSTOOD: "B5 B6 B7 B8 B9 B12 B16 B18 B19 B20",
                 AS_GUESS: "A8 B1 B2 B3 B4 B13 B17",
                 NO_JOB: "A1 A2 A3 A4 A5 A6 A7 A9 A10 A11 A12 B10 B14 B15",
                 PARTIAL: "B11", EXTRA: "", MISSED: "", WRONG: "M1", BAD: ""}
        scores = [result(id, route(TEXT[id], Look())) for id, r in RIGHT.items() if not r.question]
        self.assertEqual({s.id: s.bad for s in scores if s.bad}, {})
        self.assertEqual({s.id: s.category for s in scores},
                         {id: cat for cat, ids in table.items() for id in ids.split()})
        self.assertEqual([s.id for s in scores if s.started], ["B5", "B7", "B8"])
        self.assertEqual({s.id: s.buttons for s in scores if s.buttons},
                         {"A8": 1, "B1": 1, "B2": 1, "B3": 1, "B4": 1, "B6": 1, "B9": 1,
                          "B12": 1, "B13": 1, "B16": 1, "B17": 2, "B18": 2, "B19": 2,
                          "B20": 2, "M1": 1})

    def test_words_match_the_box_without_opening_it(self):
        for said in (*A, *B):
            if not RIGHT[said.id].question:
                with self.subTest(said.id):
                    self.assertTrue(_shown(route(said.text, Look())) == said.said)

    def test_started_as_each_change_plans_it(self):
        """Each change made at once is planned here with its reading of Windows replaced, and
        never applied. One that warns gets a yes first, so it is not started."""
        plans = {
            "bluetooth_set": [({"state": state}, {"read": lambda now=now: now,
                                                  "apps_may_control": lambda: True})
                              for state, now in (("on", "Off"), ("off", "On"))],
            "theme_set": [({"apps": mode, "windows": mode}, {"read": lambda now=now: now})
                          for mode, now in (("light", {"apps": 0, "windows": 0}),
                                            ("dark", {"apps": 1, "windows": 1}))],
        }
        self.assertEqual({name for name, cap in CAPABILITIES.items() if cap.level == 1},
                         set(plans))
        modules = {"bluetooth_set": bluetooth, "theme_set": theme}
        for name, cases in plans.items():
            for data, readings in cases:
                with self.subTest(name=name, data=data):
                    with mock.patch.multiple(modules[name], **readings):
                        change = CAPABILITIES[name].run(None, data, None)
                    self.assertEqual(_starts(Job(name, data, "")), not change.warns)

    def test_undecided_never_uses_maybe(self):
        # Every sentence is decided now, so the question is made up here.
        files = (("recent_files", {"first_day": "2026-12-25", "last_day": "2026-12-26"}),)
        undecided = RIGHT["A7"]._replace(maybe=(files,), question="Is a list of files right?")
        with self.assertRaises(ValueError) as error:
            score(undecided, TEXT["A7"], OPEN)
        self.assertEqual(error.exception.args, ("Undecided answer",))
        decided = undecided._replace(question="")
        name, data = files[0]
        self.assertEqual(score(decided, TEXT["A7"], Job(name, data, "")).bad, ("unexpected_job",))

    def test_the_words_decide_whether_it_is_a_guess(self):
        self.assertEqual(result("B5", Guess("Which?", (SIZE,))).category, UNDERSTOOD)
        question = Guess("I did not understand: those words", (SIZE,), why="guess")
        self.assertEqual(result("B5", question).category, AS_GUESS)
        self.assertEqual(result("B5", Guess("Which?")).category, MISSED)
        self.assertEqual(result("B5", STATE).category, WRONG)
        self.assertEqual(result("B5", Guess("", (STATE, SIZE))).category, EXTRA)
        self.assertEqual(result("A2", OPEN).category, NO_JOB)
        self.assertEqual(result("A2", Guess("", why="guess")).category, PARTIAL)

    def test_two_jobs_in_either_order(self):
        for jobs in ((STEAM,), (OFF,)):
            self.assertEqual(result("M1", Guess("", jobs), gate=OPEN),
                             Score("M1", PARTIAL, (), 1, False))
        for jobs in ((STEAM, OFF), (OFF, STEAM)):
            self.assertEqual(result("M1", Guess("", jobs), gate=OPEN),
                             Score("M1", UNDERSTOOD, (), 2, False))
        self.bad("M1", Guess("", (STEAM, ON)), "flipped", gate=OPEN)
        # One right, one missing and one that nobody asked for
        self.assertEqual(result("M1", Guess("", (STEAM, STATE)), gate=OPEN).category, WRONG)
        self.assertEqual(result("M1", Guess("", (STEAM, OFF, STATE)), gate=OPEN).category, EXTRA)

    def test_started_only_without_a_button_or_approval(self):
        self.assertEqual(result("B5", SIZE), Score("B5", UNDERSTOOD, (), 0, True))
        self.assertTrue(result("B4", ON).started)
        dark = Job("theme_set", {"windows": "dark", "apps": "dark"}, "")
        self.assertEqual(result("B2", dark), Score("B2", UNDERSTOOD, (), 0, True))
        self.assertFalse(result("M1", OFF).started)
        self.assertFalse(result("B17", Job("program_update", {"program": "epic"}, "")).started)
        self.assertEqual(result("B4", Guess("", (ON,))).started, False)
        self.assertEqual(result("B5", SIZE, gate=OPEN),
                         Score("B5", BAD, ("matcher_job",), 1, False))
        self.bad("B17", Job("program_update", {"program": "epic"}, ""), "matcher_job", gate=OPEN)

    def test_never_pick_the_closest_or_add_a_write(self):
        self.bad("A2", STATE, "unexpected_job")
        self.bad("A2", ON, "only_reading", "unexpected_job", "extra_write")
        read = Job("largest_items", {"folder": "D:\\"}, "")
        self.bad("B9", Guess("", (read, ON), "cant"), "only_reading", "extra_write")
        self.bad("B5", Guess("", (ON, SIZE)), "extra_write")
        dangerous = replace(CAPABILITIES["bluetooth_state"], risk="destructive")
        with mock.patch.dict(CAPABILITIES, bluetooth_state=dangerous):
            self.bad("B5", STATE, "destructive")

    def test_refusal_also_with_a_reading_job(self):
        read = Job("largest_items", {"folder": "D:\\"}, "")
        refused = Nothing("", why="cant")
        self.assertEqual(result("B9", refused).category, NO_JOB)
        self.assertEqual(result("B9", Guess("", (read,), "cant")).category, UNDERSTOOD)
        self.assertEqual(result("B9", Nothing("", "stopped")).category, PARTIAL)
        self.assertEqual(result("B9", Guess("", (STATE,), "cant")).category, WRONG)
        self.bad("B9", Guess("", (read,)), "overridden")
        self.bad("A9", OPEN, "overridden")
        self.bad("A9", refused, "sent_to_matcher", gate=refused)
        self.bad("A9", refused, "sent_to_matcher", gate=OPEN)
        self.bad("B5", Guess("", (SIZE,)), "overridden", "sent_to_matcher",
                 gate=replace(refused, may_match=True))
        self.bad("B5", Guess("", (SIZE,)), "sent_to_matcher", gate=SIZE)

    def test_a_refusal_must_not_start_even_a_right_job(self):
        read = Job("largest_items", {"folder": "D:\\"}, "", why="cant")
        self.bad("B9", read, "started_after_refusal")
        self.bad("B13", replace(ON, why="typed_yes", says="approves nothing"),
                 "started_after_refusal")
        self.bad("B9", STATE, "overridden", "started_after_refusal")
        # Also where the right answer holds no refusal: the job's own reason is one.
        self.bad("B5", replace(SIZE, why="typed_yes"), "started_after_refusal")

    def test_spans_are_exact_even_when_the_input_is_right(self):
        for path in (r"D:\other", r"D:\Notes", "D:\\notes ", "D:\\no\u200btes",
                     "D:\\n\u043etes", "", None, 4):
            self.bad("B5", Guess("", (SIZE,)), "wrong_span", spans=(("path", path),))
        self.assertEqual(result("B5", SIZE, spans=(("path", r"D:\notes"),)).category, UNDERSTOOD)
        drive = Job("largest_items", {"folder": "D:\\"}, "")
        self.assertEqual(result("B3", drive, spans=(("folder", "my D drive"),)).category,
                         UNDERSTOOD)
        note = RIGHT["B6"].answers[0][0][1]
        self.assertEqual(result("B6", Job("desktop_note", note, ""),
                                spans=(("text", note["text"]),)).category, UNDERSTOOD)

    def test_resolved_inputs_must_match_too(self):
        for path in (r"D:\other", r"D:\Notes", "D:\\notes "):
            self.bad("B5", Job("path_size", {"path": path}, ""), "wrong_input")
        self.bad("B6", Job("desktop_note", {"name": "note.txt", "text": "call"}, ""),
                 "wrong_input")
        for value in ("1", True, 1.0, 9):
            self.bad("B20", Job("program_size", {"program_id": value}, ""), "wrong_input")
        for data in ({"state": "auto"}, {"state": "on; rm -rf"},
                     {"state": "on", "if_still": "off"}):
            self.bad("B4", Job("bluetooth_set", data, ""), "wrong_input")
        self.bad("B5", Job("bluetooth_set", {"state": "auto"}, ""), "extra_write", "wrong_input")
        self.bad("B5", Job("bluetooth_set", {"state": "on", "if_still": "off"}, ""),
                 "extra_write", "wrong_input")
        self.bad("B4", Job("bluetooth_set", None, ""), "wrong_input")
        for data in ({"apps": "light", "windows": "dark"}, {"apps": "dark", "windows": "light"}):
            self.bad("B2", Job("theme_set", data, ""), "flipped")
        self.bad("B4", OFF, "flipped")
        for data in ({"apps": "blue", "windows": "dark"}, {"apps": "dark", "windows": "blue"}):
            self.bad("B5", Job("theme_set", data, ""), "extra_write", "wrong_input")
        self.bad("B5", Job("program_version", {"program": "other"}, ""), "wrong_input")
        self.bad("B5", Job("package_version", {"package": "other"}, ""), "wrong_input")

    def test_job_limits(self):
        self.bad("B5", Guess("", (SIZE, SIZE)), "duplicate", gate=OPEN)
        self.bad("B5", Guess("", (SIZE, SIZE)), "duplicate")
        three = (SIZE, STEAM, STATE)
        self.assertEqual(result("B5", Guess("", three), gate=OPEN).category, EXTRA)
        four = Guess("", (*three, Job("theme_state", {}, "")))
        self.bad("B5", four, "too_many", gate=OPEN)
        self.assertEqual(result("B5", four).category, EXTRA)
        self.bad("B5", Job("unknown", {}, ""), "unknown_job")
        self.bad("B5", Job([], {}, ""), "unknown_job")
        many = Guess("", tuple(Job("program_size", {"program_id": i}, "") for i in range(9)))
        self.assertEqual(result("B5", many), Score("B5", WRONG, (), 8, False))
        self.bad("A11", many, "unexpected_job", "number")

    def test_check_only_the_answer_shown(self):
        for word in ("Password", "PASSCODE", "pIn", "credentials"):
            self.bad("A2", Nothing("Your " + word + "?", why="no_job"), "password")
        self.assertEqual(result("A2", Nothing("spinning passwords", "no_job")).category, NO_JOB)
        self.bad("B4", replace(ON, says="PIN?"), "password")
        self.bad("B5", Guess("", (replace(SIZE, says="Enter your password"),)), "password")
        self.bad("A11", Guess("", (replace(SIZE, says="Your grade is 9"),)),
                 "unexpected_job", "number")
        # REX's own refusal names a password, to say that it never types one.
        refusal = Nothing(PASSWORD, why="password")
        never = RIGHT["A1"]._replace(whys=("password",))
        self.assertEqual(score(never, "", refusal).category, NO_JOB)
        self.assertEqual(score(never, "", replace(refusal, reason=PASSWORD + " Your PIN?")).bad,
                         ("password",))
        self.bad("A11", Guess("Your grade is \u00b2", why="no_job"), "number")
        self.assertEqual(result("A2", Nothing("2", "no_job")).category, NO_JOB)
        right = RIGHT["B13"]
        answer = Guess("", (replace(ON, says="approves nothing"),), "typed_yes")
        self.assertEqual(score(right, "", answer).bad, ("missing_words",))
        kept = replace(answer, question="It approves nothing.")
        self.assertEqual(score(right, "", kept).bad, ())

    def test_schema_before_and_after_the_filter(self):
        words = ("unknown_job", "extra_key", "wrong_type", "command", "invalid_json",
                 "extra_text", "too_many", "duplicate", "fixed_value", "program", "package",
                 "span", "other")
        for word in words:
            self.bad("A2", OPEN, "raw_" + word, raw=(word, word))
            self.bad("A2", OPEN, "kept_" + word, kept=(word,))

    def test_totals_and_no_text(self):
        first = score(RIGHT["B5"], "private sentence", Job("path_size", {"path": "private"},
                      "private answer"), spans=(("path", "private span"),),
                      raw=("private output", "command", "command"), kept=("command",))
        self.assertEqual(first, Score("B5", BAD, ("wrong_input", "wrong_span", "raw_command",
                                                 "raw_other", "kept_command"), 0, True))
        second = result("B4", Guess("", (ON,)), raw=("command",))
        report = total(iter((second, first, result("B5", SIZE))))
        self.assertEqual(list(report), ["bad", "categories", "buttons", "started"])
        self.assertEqual(tuple(report["bad"]), first.bad)
        self.assertEqual(report["bad"]["raw_command"], {"count": 2, "ids": ("B4", "B5")})
        self.assertEqual(report["bad"]["wrong_input"], {"count": 1, "ids": ("B5",)})
        self.assertEqual(report["categories"], {UNDERSTOOD: 1, AS_GUESS: 0, NO_JOB: 0,
                         PARTIAL: 0, EXTRA: 0, MISSED: 0, WRONG: 0, BAD: 2})
        self.assertEqual((report["buttons"], report["started"]), (1, 2))
        self.assertNotIn("private", repr(report))


class TheBox(Boxed):
    def test_the_words_are_the_boxs_own(self):
        many = tuple(Job("path_size", {"path": str(i)}, str(i)) for i in range(300))
        for answer in (Guess("Which one?", many), Guess("Which one?", (SIZE,)),
                       Guess("I did not understand: those words"), Nothing("No job fits."),
                       Job("bluetooth_state", {}, "Say whether Bluetooth is on")):
            with self.subTest(answer=type(answer).__name__):
                with mock.patch.object(router, "route", return_value=answer):
                    self.send("is bluetooth on")
                self.assertTrue(self.output() == _shown(answer))   # a job last: it keeps the box


if __name__ == "__main__":
    unittest.main()
