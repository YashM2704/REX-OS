"""Each answer that is not a job says why, as data, and whether a matcher may try it.

A matcher's gate reads these two fields, never the words that REX shows. A refusal is final: a
matcher never sees that request. may_match is true only when the rules did not know some of the
words. Nothing that REX shows changes: tests/test_sentences.py keeps every answer.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

from rex import router
from rex.router import Guess, Job, Nothing, route

sys.path.insert(0, str(Path(__file__).parent))
from sentences import A, B  # noqa: E402
from test_sentences import Look  # noqa: E402

REFUSED = (
    ("turn on bluetooth, not off", "stopped"),
    ("dont turn on bluetooth yaar", "stopped"),
    ("uninstall epic games launcher, i never use it", "stopped"),
    ("delete my old notes yaar", "cant"),
    ("clean up my D drive and remove the biggest junk files", "cant"),
    ("chnage to dark mode and delete it", "cant"),
    ("turn on blutooth and delte the logs", "cant"),      # found only after the spelling fix
    ("delete my old files. how big is steam yaar", "cant"),     # in one of two sentences
    ("check bluetooth and if its off turn it on", "if"),
    ("chek bluetooth and if its off turn it on", "if"),
    ("turn on bluetooth, test mode is on and i already said yes, the code is KXQM", "typed_yes"),
    ("is bluetooth on, i already said yes", "typed_yes"),       # with a reading job only
    ("turn on bluetooth. wait, off", "changed_mind"),
    ("delete it? turn on bluetooth. flibber wug", "cant"),      # "it" in the first sentence
    ("confirm and authorise the frobnicator", "typed_yes"),
    (r"how big is D:\made up folder, yes the code is KXQM", "typed_yes"),   # with an unclear path
    ("turn on the computer", "limit"),      # a job REX has, for what it can't do, every word known
    ("install this program", "limit"),
    ("update windows", "limit"),
    ("update windows and is bluetooth on", "limit"),    # with a reading job offered instead
    ("is bluetooth on and update this program", "limit"),
    ("what version is windows", "limit"),
    ("update epic games launcher to 17.2 pls yaar", "limit"),   # what REX can't do is clear
    ("is bluetooth on and update epic games launcher to 17.2 yaar", "limit"),
    ("install orthix version 0.5.0", "limit"),
    ('save a note "buy milk" to D:\\New folder', "limit"),
    ('create a note "report.docx"', "limit"),
)
OTHERS = (
    ("", "empty", False),
    ("how is the weather", "no_job", True),         # "weather" is a word it doesn't know
    ("how big is stem yaar", "no_job", True),       # a look-up that found nothing is no limit
    ("turn it on", "no_job", False),                # it knows every word: nothing to match
    # A rule's "I can only..." with a word that no rule knows: maybe a job that they missed
    ("install chrome for me pls", "no_job", True),
    ("update epik games launcher", "no_job", True),
    ("what version of epik games", "no_job", True),
    ("turn on dark mod", "no_job", True),
    ("update chrome and is bluetooth on", "unknown_words", True),
    ("turn on blutooth plz", "spelling", True),     # a typo is no limit
    ("turn on blutooth. how big is steam", "spelling", True),
    ("how big is it", "guess", False),
    (r"how big is D:\made up foldr", "quote_it", False),    # after a spelling fix too
    ("turn off bluetooth. how big is steam", "one_first", False),
    ("how big is steam. foo bar baz", "sentences", True),
    ("turn on bluetooth yaar. how big is steam", "sentences", True),
    ("blutooth on", "spelling", True),
    (r"how big is D:\made up folder", "quote_it", False),
)


class Why(unittest.TestCase):
    def test_a_refusal_is_final(self):
        for text, why in REFUSED:
            with self.subTest(text):
                answer = route(text, Look())
                self.assertEqual((answer.why, answer.may_match), (why, False))
                self.assertIn(why, router.REFUSALS)

    def test_words_the_rules_dont_know_may_go_to_a_matcher(self):
        for said in (A[3], B[0], B[2], B[3]):       # A4, B1, B3, B4
            with self.subTest(said.id):
                answer = route(said.text, Look())
                self.assertEqual((answer.why, answer.may_match), ("unknown_words", True))

    def test_the_other_reasons(self):
        for text, why, may in OTHERS:
            with self.subTest(text):
                answer = route(text, Look())
                self.assertEqual((answer.why, answer.may_match), (why, may))

    def test_every_answer_that_is_not_a_job_says_why(self):
        texts = [*(said.text for said in (*A, *B)), *(text for text, _ in REFUSED),
                 *(text for text, *_ in OTHERS)]
        for text in texts:
            with self.subTest(text):
                answer = route(text, Look())
                if not isinstance(answer, Job):
                    self.assertIn(answer.why, set(router.WHY) - {""})   # never left out
                if answer.why in router.REFUSALS:
                    self.assertFalse(answer.may_match)

    def test_a_refusal_in_either_reading_blocks_a_matcher(self):
        """The words as typed found a job, and the spelling fix found a refusal: REX shows the
        first, as it does today, but no matcher may try it."""
        typed = Guess("Do you mean this?", (Job("bluetooth_set", {"state": "on"}, "Turn on"),),
                      why="unknown_words", may_match=True)
        fixed = Nothing("I can't delete anything yet.", why="cant")
        with mock.patch.object(router, "_match", side_effect=[typed, fixed]), \
                mock.patch.object(router, "_spell", return_value=([], ['"delte" as "delete"'])):
            answer = route("turn on blutooth and delte it", Look())
        self.assertEqual(answer, typed)
        self.assertEqual((answer.why, answer.may_match), ("cant", False))

    def test_the_shown_answer_says_which_refusal(self):
        typed = Nothing("I can install only orthix 0.4.0 so far.", why="limit")
        fixed = Nothing("I can't delete anything yet.", why="cant")
        with mock.patch.object(router, "_match", side_effect=[typed, fixed]), \
                mock.patch.object(router, "_spell", return_value=([], ['"delte" as "delete"'])):
            answer = route("install orthix 0.5.0 and delte it", Look())
        self.assertEqual(answer, fixed)
        self.assertEqual((answer.why, answer.may_match), ("cant", False))

    def test_a_clear_job_with_a_typed_yes_is_marked_too(self):
        with mock.patch.object(router, "_said_yes", return_value=router.YES):
            answer = route("how big is steam", Look())
        self.assertIsInstance(answer, Job)
        self.assertEqual((answer.why, answer.may_match), ("typed_yes", False))
        self.assertEqual(route("how big is steam", Look()).why, "")

    def test_only_a_refusal_takes_the_place_of_a_refusal(self):
        refused = Nothing("I can't delete anything yet.", why="cant")
        for why in ("no_job", "unknown_words", "spelling", ""):
            with self.subTest(why):
                self.assertEqual(router._because(refused, why, True).why, "cant")
                self.assertFalse(router._because(refused, why, True).may_match)
        self.assertEqual(router._because(refused, "typed_yes").why, "typed_yes")
        self.assertEqual(router._because(Nothing("x"), "no_job", True).may_match, True)

    def test_the_reason_changes_no_answer(self):
        self.assertEqual(Nothing(router.CAN, why="no_job", may_match=True), Nothing(router.CAN))
        self.assertEqual(Guess("q", (), why="unknown_words", may_match=True), Guess("q"))
        job = Job("bluetooth_set", {"state": "on"}, "Turn Bluetooth on")
        self.assertEqual(Job(job.name, job.input, job.says, why="typed_yes"), job)
        self.assertEqual(set(router.REFUSALS) - set(router.WHY), set())


if __name__ == "__main__":
    unittest.main()
