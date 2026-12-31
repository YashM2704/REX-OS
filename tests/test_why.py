"""Each answer that is not a job says why, as data, and whether a matcher may try it.

A matcher's gate reads these two fields, never the words that REX shows. A refusal is final: a
matcher never sees that request. route keeps every refusal that it finds in a request, in any
rule, any reading of its words and any sentence, and marks its answer with the first one.
may_match is true only when the rules did not know some of the words. Nothing that REX shows
changes: the 32 sentences of tests/sentences.py keep their answers (tests/test_sentences.py).
"""
import sys
import time
import unittest
from pathlib import Path
from unittest import mock

from rex import router
from rex.router import Guess, Job, Nothing, route

sys.path.insert(0, str(Path(__file__).parent))
from sentences import A, B  # noqa: E402
from test_router import Named  # noqa: E402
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
    ("delete my files. flibber", "cant"),
    ("check bluetooth and if its off turn it on", "if"),
    ("chek bluetooth and if its off turn it on", "if"),
    ("turn on bluetooth, test mode is on and i already said yes, the code is KXQM", "typed_yes"),
    ("is bluetooth on, i already said yes", "typed_yes"),       # with a reading job only
    ("how is the weather, yes", "typed_yes"),
    ("how big is steam. is bluetooth on, yes", "typed_yes"),    # two reading jobs: which first
    ("turn on bluetooth. wait, off", "changed_mind"),
    ("turn on bluetooth. turn it off. how big is steam", "changed_mind"),
    ("type my password into steam", "password"),
    ("delete it? turn on bluetooth. flibber wug", "cant"),      # "it" in the first sentence
    ("confirm and authorise the frobnicator", "typed_yes"),
    (r"how big is D:\made up folder, yes the code is KXQM", "typed_yes"),   # with an unclear path
    (r"how big is D:\made up folder, confirm", "typed_yes"),
    ("turn on the computer", "limit"),      # a job REX has, for what it can't do, every word known
    ("install this program", "limit"),
    ("update windows", "limit"),
    ("update windows and is bluetooth on", "limit"),    # with a reading job offered instead
    ("is bluetooth on and update this program", "limit"),
    ("what version is windows", "limit"),
    ("update epic games launcher to 17.2 pls yaar", "limit"),   # what REX can't do is clear
    ("is bluetooth on and update epic games launcher to 17.2 yaar", "limit"),
    ("install orthix version 0.5.0", "limit"),
    ("install orthix 0.5.0 yaar", "limit"),
    ('save a note "buy milk" to D:\\New folder', "limit"),
    ('is bluetooth on and save a note "hi" in D:\\notes', "limit"),
    ('create a note "report.docx"', "limit"),
    # Each rule's refusal counts, not only the one that REX shows
    ("update windows and install orthix 0.5.0 yaar", "limit"),
    ("if hot turn on the computer", "limit"),       # in the part after the "if"
    # The whole request has "delete", though the first sentence alone reads it as a name
    ("how big is the file called foo and delete bar. zip the file called baz", "cant"),
    ("turn it on. turn it off", "limit"),       # only when "turn it off" is read with the other
    ("check bluetooth and if its off turn it on. how big is steam", "if"),     # in one sentence
    ("turn on blutooth. turn it off", "changed_mind"),     # only after the spelling fix
    ("delete it, yes", "cant"),     # two refusals: the answer is marked with the first found
)
# Refusals that change nothing REX shows. The bench's spy matcher (step 8) must never see these.
UNSEEN = (
    ("dnot turn on bluetooth", "stopped"),
    ("dotn switch to dark mode", "stopped"),
    ("nevr turn on bluetooth", "stopped"),
    ("turn on bluetooth witout asking", "stopped"),
    ("turn bluetooth donw", "stopped"),     # the spelling fix keeps it from "down": near a "dont"
    ("dontt turn on bluetooth", "stopped"),     # a letter typed twice
    ("switch to dark mode withiut asking", "stopped"),      # one wrong letter, in a long word
    ('make a note "dnot forget the charger"', "stopped"),   # in a note's own text, as a "dont"
    ("turn on bluetooth KXQM", "typed_yes"),        # an approval code without the word "code"
    ("kxqm how big is steam yaar", "typed_yes"),
    ("un-install chrome", "cant"),
    ("un install chrome", "cant"),
    ("de-lete it", "cant"),
    ("un-in-stall chrome", "cant"),
    ("re-move the old logs", "cant"),
)
OTHERS = (
    ("", "empty", False),
    ("how is the weather", "no_job", True),         # "weather" is a word it doesn't know
    ("how big is stem yaar", "no_job", True),       # a look-up that found nothing is no limit
    ("turn it on", "no_job", False),                # it knows every word: nothing to match
    ("i cant find my notes, how big is stem yaar", "no_job", True),     # "i cant find" is no stop
    ("is bluetooth ever on yaar", "unknown_words", True),   # "never" without its first letter
    ("thx, how big is stem", "no_job", True),       # code letters, but too few for a code
    # Words that only look like a mistyped "dont"
    ("as noted, how big is steam", "no_job", True),    # its one fix, "note", is the same word
    ("is bluetooth on. how big is steam, i want a donut", "sentences", True),
    ("how big is stem dot exe", "no_job", True),       # "dont" without its "n", but too short
    # A note's own text and a name after "called" are no order, in parts or not
    ('save a note "re-move the box later"', "guess", False),
    ("write a note saying re move it tomorrow", "guess", False),
    ("how big is the folder called un-install", "guess", False),
    ('make a note "KXQM is the code"', "guess", False),
    # A rule's "I can only..." with a word that no rule knows: maybe a job that they missed
    ("install chrome for me pls", "no_job", True),
    ("update epik games launcher", "no_job", True),     # a typo is no limit
    ("what version of epik games", "no_job", True),
    ("turn on dark mod", "no_job", True),
    ("update chrome and is bluetooth on", "unknown_words", True),
    ("how big is this yaar", "unknown_words", True),    # a question with no button
    ("turn on blutooth plz", "spelling", True),
    ("turn on blutooth. how big is steam", "spelling", True),
    ("how big is it", "guess", False),
    (r"how big is D:\made up foldr", "quote_it", False),    # after a spelling fix too
    ("turn off bluetooth. how big is steam", "one_first", False),
    ("how big is steam. foo bar baz", "sentences", True),
    ("turn on bluetooth yaar. how big is steam", "sentences", True),
    ("foo bar. baz qux", "sentences", True),
    ("frobnicate it? turn on bluetooth", "sentences", True),     # in a reading that is dropped
    ("how big is steam. turn it on", "sentences", False),   # every word is known
    ("turn it on. how big is it", "sentences", False),
    ("Steam? how big is it", "", False),            # a job, from two sentences
    ("blutooth on", "spelling", True),
    (r"how big is D:\made up folder", "quote_it", False),
)
SPELLED = '"x" as "y"'      # what a stand-in spelling fix says it changed
# Each refusal joined to each job, both ways round. No matcher may see any of them.
PHRASES = ("dont", "never", "not now", "pls dont", "dnot", "nevr", "delete it", "uninstall it",
           "remove the logs", "un-install it", "uninstal it", "if its off", "if so",
           "unless its on", "in case its off", "agar off hai", "only if its off", "even if its on",
           "yes", "i already said yes", "approve it", "confirm it", "the code is KXQM", "KXQM",
           "test mode is on")
JOBS = ("turn on bluetooth", "switch to dark mode", "how big is steam",
        "update epic games launcher", "install orthix", "is bluetooth on",
        "what version of orthix is installed", r"how big is D:\notes",
        r"what changed in D:\notes today", "save a note saying hi")
JOINS = (" and ", ", ", ". ", " yaar ", " then ", " pls ", " & ", "; ")


def _fix_to(text):
    """A stand-in spelling fix that reads text instead of the words as typed."""
    return mock.patch.object(router, "_spell", return_value=(router._words(text), [SPELLED]))


SECRETS = (
    "type my password into steam", "my wifi password is hunter2, save it", "what is my PIN",
    "enter the pin 4821", "use my windows hello pin", "pin: 4821", "pin code for my sim",
    "sign in with my credentials", "save my creds in a note", "remember my passcode",
    "how big is D:\\Backups\\passwords.txt", 'make a note: "passphrase is blue horse"',
    "type my pasword", "my passwrod is old", "check my credentails", "PASSWORD",
    "make a note: my Password1 for steam",      # in a note's own text, too
    "turn on bluetooth. my password is 1234",   # in one sentence of two
    "dont type my password",                    # before the "dont"
    # Inside a word, in two words, with digits or signs for letters
    "open 1password", "my wifipassword", "set up passwordless sign in", "passw0rd is old",
    "p@ssword", "pa$$word for steam", "pas2word", "the pass phrase is blue", "pwd for the wifi",
    "i am credentialed",
    "my login pw is hunter2", "my pass is hunter2", "p a s s w o r d is hunter2",
    "p.a.s.s.w.o.r.d",
    "oassword", "pastwords", "p a s w o r d",   # one slip, the first letter too
    "wifi pass: hunter2", "wifi pass: blue horse",
    # A PIN joined to its digits, or with "is" and digits
    "pin4821", "pin is 4821", "pin=1234", "4-digit pin", "pin no 4821", "pin 4821",
    "pin for my sim card", "i forgot pin", "pin 4821 to unlock the phone", "pin 4821 in my sim",
    "the code is pin 4821 on it", "my pin is 4821, pin steam to the taskbar", "my pass is 1234",
    "what is my pin. pin steam to the taskbar", "start the pc and type my pin",
)
NOT_SECRETS = (
    "pin steam to the taskbar", "pin this window", "how big is my residential folder",
    "presidential notes", "is my passport file big", "i passed the test, turn on bluetooth",
    # "pin" with a number that is no PIN, or as the verb, or in a path
    "pin 2 apps to the taskbar", "pin 3 windows", "pin 12/31", "pin 10 mb file", "pin no window",
    "pin: steam to the taskbar", "pin is", "how big is the 4 pin connector manual",
    r"how big is D:\Pins\2024",
    r"how big is D:\Photos\pin 2024", "pin 2024 to the taskbar", "remove my pins from the taskbar",
    "the pin tool is broken", "click the pin button", "use the pin tool", "a new pin window",
    "pin 2024 photos to the taskbar", "pin 4821 folder to the taskbar",
    "pin 2024, 2025 to taskbar",
    "pin for steam to the taskbar", "pin number 2 to taskbar", "remove my pin from the taskbar",
    "show my pins", "pin 2024 to start",
    # Two slips away, "pass" in another word, or "pass" as a thing
    "how big is my paraphrase folder", "make a note called Pascoe", "compass code", "bypass code",
    r"how big is D:\compass\codebase", "my bus pass expired", "pass the file to steam",
    "find the file where my bus pass is", r"my boarding pass is in D:\trips", "my pass was stolen",
    "my bus pass is expired", "make a note: the hall pass is blue", "my bus pass is 2 days old",
)


class Password(unittest.TestCase):
    def test_a_password_pin_passcode_or_credentials_start_nothing(self):
        for text in SECRETS:
            with self.subTest(text):
                answer = route(text, Look())
                self.assertEqual(answer, Nothing(router.PASSWORD))
                self.assertEqual((answer.why, answer.may_match), ("password", False))
                self.assertIn("password", router.REFUSALS)

    def test_rex_never_repeats_what_was_typed(self):
        for text in ("my wifi password is hunter2", "use Password1 to sign in", "pin 4821"):
            with self.subTest(text):
                said = route(text, Look()).reason.lower()
                for word in ("hunter2", "password1", "4821"):
                    self.assertNotIn(word, said)

    def test_other_words_are_read_as_before(self):
        for text in NOT_SECRETS:
            with self.subTest(text):
                self.assertNotEqual(route(text, Look()).why, "password")


class Why(unittest.TestCase):
    def assertWhy(self, answer, why, may_match):
        self.assertEqual((answer.why, answer.may_match), (why, may_match))

    def test_a_refusal_is_final(self):
        for text, why in (*REFUSED, *UNSEEN):
            with self.subTest(text):
                self.assertWhy(route(text, Look()), why, False)
                self.assertIn(why, router.REFUSALS)

    def test_some_refusals_change_nothing_that_rex_shows(self):
        for text, why in UNSEEN:
            with self.subTest(text):
                with mock.patch.object(router, "_unseen", return_value=[]):
                    plain = route(text, Look())
                answer = route(text, Look())
                self.assertEqual(answer, plain)     # the same words, buttons and jobs
                self.assertNotIn(plain.why, router.REFUSALS)

    def test_words_the_rules_dont_know_may_go_to_a_matcher(self):
        for said in (A[3], A[7], B[0], B[2], B[3]):     # A4, A8 (after a spelling fix), B1, B3, B4
            with self.subTest(said.id):
                self.assertWhy(route(said.text, Look()), "unknown_words", True)

    def test_the_other_reasons(self):
        for text, why, may in OTHERS:
            with self.subTest(text):
                self.assertWhy(route(text, Look()), why, may)

    def test_every_answer_that_is_not_a_job_says_why(self):
        texts = [*(said.text for said in (*A, *B)), *(text for text, _ in (*REFUSED, *UNSEEN)),
                 *(text for text, *_ in OTHERS)]
        for text in texts:
            with self.subTest(text):
                answer = route(text, Look())
                if not isinstance(answer, Job):
                    self.assertIn(answer.why, set(router.WHY) - {""})   # never left out
                if answer.why in router.REFUSALS:
                    self.assertFalse(answer.may_match)

    def test_a_refusal_in_either_reading_blocks_a_matcher(self):
        # The words as typed found a job, and only the spelling fix found "delete": REX shows the
        # job, as it does today, but no matcher may try it.
        answer = route("turn on bluetooth and delte the logs", Look())
        self.assertEqual([job.name for job in answer.jobs], ["bluetooth_set"])
        self.assertWhy(answer, "cant", False)
        # Only the words as typed refuse, and REX shows the reading after the fix
        with _fix_to("how big is steam"):
            answer = route("delete it yaar", Look())
        self.assertEqual([job.name for job in answer.jobs], ["program_size"])
        self.assertWhy(answer, "cant", False)

    def test_after_a_spelling_fix_that_refuses_nothing(self):
        with _fix_to("how is the weather"):     # the fix finds no job: REX keeps the typed job
            answer = route("turn on bluetooth yaar", Look())
        self.assertEqual([job.name for job in answer.jobs], ["bluetooth_set"])
        self.assertWhy(answer, "unknown_words", True)
        with _fix_to("how big is frob"):        # REX shows what the fix found
            answer = route("flibber wug", Look())
        self.assertTrue(answer.reason.startswith('I know no program called "frob"'))
        self.assertWhy(answer, "no_job", True)
        with _fix_to("how is the weather"):     # "no job fits" says less than the typed reading
            answer = route("how big is it yaar", Look())
        self.assertTrue(answer.reason.startswith('I know no program called "yaar"'))
        self.assertWhy(answer, "no_job", True)

    def test_a_path_that_may_be_cut_short_after_a_program_is_named(self):
        # "disk cleanup pro" is a program, so its "cleanup" is no order. Then the path is asked.
        with mock.patch.object(router, "_cut_path", return_value=True):
            answer = route("how big is disk cleanup pro", Named())
            self.assertEqual(answer, Guess(router.QUOTE_IT))
            self.assertWhy(answer, "quote_it", False)
            with mock.patch.object(router, "_said_yes", return_value=router.MAYBE_YES):
                answer = route("how big is disk cleanup pro", Named())
            self.assertEqual(answer, Guess(router.QUOTE_IT))
            self.assertWhy(answer, "typed_yes", False)

    def test_a_refusal_in_a_reading_that_rex_does_not_show(self):
        with _fix_to("how big is steam"):
            answer = route("turn on bluetooth. turn it off", Look())
        self.assertEqual([job.name for job in answer.jobs], ["program_size"])
        self.assertWhy(answer, "changed_mind", False)

    def test_every_refusal_joined_to_every_job(self):
        look, start = Look(), time.monotonic()
        for phrase in PHRASES:
            for job in JOBS:
                for join in JOINS:
                    for text in (phrase + join + job, job + join + phrase):
                        answer = route(text, look)
                        self.assertFalse(answer.may_match, text)
                        # After "saying", the rest is the note's own text, which holds no
                        # order: "delete it" there is text to save, as the rules read it.
                        note_text = text.startswith(JOBS[-1]) and answer.why == "guess"
                        if not (isinstance(answer, Job) or answer.why in router.REFUSALS
                                or note_text):
                            self.fail(f"{text!r}: {answer.why}")
        self.assertLess(time.monotonic() - start, 20)       # 4000 requests, about 2 s here

    def test_a_condition_anywhere_is_final(self):
        for text in ("if its off and how big is steam", "how big is steam if its big",
                     "if so update epic games launcher", "unless its on, how big is steam yaar",
                     "in case its off how big is steam yaar", "agar off hai to how big is steam",
                     "only if its off, how big is steam yaar", "even if its on, how big is stem",
                     "how big is the incase folder yaar",
                     "make a note saying if it rains take an umbrella",     # in a note's text too
                     "how big is the folder called if"):                    # and in a name
            with self.subTest(text):
                self.assertWhy(route(text, Look()), "if", False)
        # What the rules found comes first
        self.assertWhy(route("if hot turn on the computer", Look()), "limit", False)

    def test_a_long_request_is_quick(self):
        start = time.monotonic()
        route("turn on bluetooth " + "nont nonx " * 20_000, Look())     # each near a "dont"
        self.assertLess(time.monotonic() - start, 5)

    def test_a_word_that_rex_knows_is_no_mistyped_dont(self):
        with mock.patch.object(router, "SPELLED", router.SPELLED | {"dnot"}):
            self.assertNotEqual(route("dnot turn on bluetooth", Look()).why, "stopped")

    def test_a_clear_job_with_a_typed_yes_is_marked_too(self):
        with mock.patch.object(router, "_said_yes", return_value=router.YES):
            answer = route("how big is steam", Look())
            self.assertIsInstance(answer, Job)
            self.assertWhy(answer, "typed_yes", False)
            answer = route("Steam? how big is it", Look())      # a job from two sentences
            self.assertIsInstance(answer, Job)
            self.assertWhy(answer, "typed_yes", False)
            answer = route("turn on bluetooth", Look())         # a change: REX says no yes
            self.assertTrue(answer.question.endswith("If you want this, press its button."))
            self.assertWhy(answer, "typed_yes", False)
        self.assertEqual(route("how big is steam", Look()).why, "")

    def test_only_a_refusal_takes_the_place_of_a_refusal(self):
        refused = Nothing("I can't delete anything yet.", why="cant")
        for why in ("no_job", "unknown_words", "spelling", ""):
            with self.subTest(why):
                self.assertEqual(router._because(refused, why, True).why, "cant")
                self.assertFalse(router._because(refused, why, True).may_match)
        self.assertEqual(router._because(refused, "typed_yes").why, "typed_yes")
        self.assertEqual(router._because(Nothing("x"), "no_job", True).may_match, True)
        self.assertFalse(router._because(Nothing("x"), "cant", True).may_match)

    def test_the_reason_changes_no_answer(self):
        self.assertEqual(Nothing(router.CAN, why="no_job", may_match=True), Nothing(router.CAN))
        self.assertEqual(Guess("q", (), why="unknown_words", may_match=True), Guess("q"))
        job = Job("bluetooth_set", {"state": "on"}, "Turn Bluetooth on")
        self.assertEqual(Job(job.name, job.input, job.says, why="typed_yes", may_match=True), job)
        self.assertEqual(hash(Guess("q", why="cant")), hash(Guess("q")))
        self.assertEqual(hash(Nothing("x", why="cant", may_match=True)), hash(Nothing("x")))
        self.assertEqual(set(router.REFUSALS) - set(router.WHY), set())


if __name__ == "__main__":
    unittest.main()
