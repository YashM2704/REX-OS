"""Run:  python -m unittest discover tests

Nothing here reads the real windows, the real programs or any file. The look-ups are made up.
"""
import sys
import time
import unittest
from datetime import date
from pathlib import Path

from rex import router, worker
from rex.capabilities import CAPABILITIES
from rex.router import Guess, Job, Nothing, Unsure, route

sys.path.insert(0, str(Path(__file__).parent))
from typed_requests import CLEAR, FILE, NO_JOB, UNSURE  # noqa: E402

PROGRAMS = {1: "7-Zip 26.01 (x64)", 2: "Visual Studio Code", 3: "Visual Studio 2026", 4: "Steam",
            5: "Age of Empires IV", 6: "Docker Desktop", 7: "Free Download Manager"}


class Look:
    """Made-up look-ups."""
    def today(self):
        return date(2026, 12, 26)

    def programs(self, name):
        return [(i, full) for i, full in PROGRAMS.items() if name.lower() in full.lower()]

    def this(self, folder):
        return FILE

    def folder(self, name):
        return "C:\\Users\\x\\" + name


class Unclear(Look):
    def this(self, folder):
        raise Unsure("Which one?", (r"C:\a", r"C:\b"))


class Router(unittest.TestCase):
    def test_clear_requests(self):
        for text, (name, job_input) in CLEAR.items():
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Job, answer)
                self.assertEqual((answer.name, answer.input), (name, job_input))

    def test_when_not_sure_it_asks(self):
        for text, names in UNSURE.items():
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Guess, answer)
                self.assertEqual([job.name for job in answer.jobs], names, answer)
                self.assertTrue(answer.question)

    def test_when_no_job_fits_it_says_so(self):
        for text, words in NO_JOB.items():
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Nothing, answer)
                self.assertIn(words, answer.reason)

    def test_every_job_is_tried_and_its_input_is_valid(self):
        self.assertEqual({name for name, _ in CLEAR.values()}, set(CAPABILITIES))
        answers = [route(text, Look()) for text in (*CLEAR, *UNSURE)]
        for answer in answers:
            for job in (answer,) if isinstance(answer, Job) else answer.jobs:
                worker.check_input(CAPABILITIES[job.name].input_schema, job.input)

    def test_dont_stops_every_request(self):
        for text in (*CLEAR, *UNSURE):
            for no in ("dont", "don't", "Don\u2019t", "DONT", "do not", "never", "not", "do\u200bnt",
                       "don`t"):
                for request in (f"{no} {text}", f"{text} {no}", f"please {no}, {text}"):
                    answer = route(request, Look())
                    self.assertIsInstance(answer, Nothing, request)
                    self.assertIn("started nothing", answer.reason)

    def test_dont_is_checked_before_the_spelling_and_before_any_look_up(self):
        for text in ("dont trun on bluetoth", 'write "do not forget" in a.txt'):
            self.assertIsInstance(route(text, None), Nothing)     # None: a look-up would fail

    def test_a_spelling_fix_never_touches_a_no(self):
        for no in ("dont", "don't", "not", "never", "dnot", "dotn", "nott", "nevr", "nver", "neverr"):
            words, changes = router._spell(router._words(f"{no} turn on bluetoth"), None)
            self.assertEqual(words[0].text, no)
            self.assertEqual(changes, ['"bluetoth" as "bluetooth"'])
        self.assertFalse(set(router.STOP_WORDS) & router.SPELLED)

    def test_a_spelling_fix_is_never_run_at_once(self):
        for text, (name, _) in CLEAR.items():
            for word in text.split() if name != "desktop_note" else ():
                if len(word) > 4 and word.isalpha():
                    wrong = text.replace(word, word[:2] + word[3:], 1)
                    answer = route(wrong, Look())
                    if isinstance(answer, Job):     # the mistake changed nothing
                        self.assertEqual(answer, route(text, Look()), wrong)

    def test_what_was_not_understood_is_shown(self):
        self.assertIn("tomorrow", route("turn on bluetooth tomorrow", Look()).question)
        two = "turn on bluetooth tomorrow and switch to light mode"
        self.assertTrue(route(two, Look()).question.endswith("did not understand: tomorrow"))
        self.assertIn('"bluetoth" as "bluetooth"', route("turn on bluetoth", Look()).question)
        self.assertEqual(route("turn on bluetoth", Look()).jobs[0].says, "Turn Bluetooth on")

    def test_the_text_of_a_note_is_left_alone(self):
        job, = route("write trun on bluetoth in a.txt", Look()).jobs
        self.assertEqual(job.input, {"name": "a.txt", "text": "trun on bluetoth"})
        for text, note in (("write hello world and save it as a.txt", "hello world"),
                           ("write this is a test in a.txt", "this is a test"),
                           ("write it\u2019s `ok` in a.txt", "it\u2019s `ok`")):
            self.assertEqual(route(text, Look()).jobs[0].input["text"], note)
        job = route('write "Turn  on Bluetoth!" in a.txt', Look())
        self.assertEqual(job.input["text"], "Turn  on Bluetoth!")

    def test_this_file_is_not_clear(self):
        for text, name in (("how big is this file", "path_size"),
                           ("files changed in this folder today", "changed_files"),
                           ("biggest files in this folder", "largest_items")):
            answer = route(text, Unclear())
            self.assertEqual([job.name for job in answer.jobs], [name] * 2)
            self.assertEqual(answer.question, "Which one?")

    def test_the_windows_are_read_only_for_this(self):
        class NoLook(Look):
            def this(self, folder):
                raise AssertionError("read the window")
        for text in (*CLEAR, *UNSURE, *NO_JOB):
            if "this" not in text:
                route(text, NoLook())

    def test_a_long_request(self):
        start = time.monotonic()
        answer = route("turn on bluetooth " + "blah wordz " * 20_000, Look())
        self.assertIsInstance(answer, Guess)
        self.assertLess(len(answer.question), 300)
        self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()
