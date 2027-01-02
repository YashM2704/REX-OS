"""The meaning matcher's examples, the leak check and the threshold. No model is loaded here."""
import re
import sys
import unittest
from pathlib import Path

from bench import examples, leaks, threshold
from bench.score import SECRET
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
import expected  # noqa: E402
from sentences import A, B  # noqa: E402

SPELLING = Path(__file__).with_name("spelling.py")


def tested_sentences():
    """(id, text) for every sentence REX is tested on, the spelling set too once it is here."""
    found = [(said.id, said.text) for said in (*A, *B)]
    found += [(right.id, right.text) for right in expected.MODEL]
    if SPELLING.exists():
        import spelling
        for i, item in enumerate(spelling.SENTENCES):
            text = item if isinstance(item, str) else item.text
            found.append((getattr(item, "id", f"spelling {i + 1}"), text))
    return found


def every_phrase():
    return [*(p for ps in examples.ALL_EXAMPLES.values() for p in ps), *examples.ALL_NO_JOB]


class Examples(unittest.TestCase):
    def test_every_job_has_examples(self):
        self.assertEqual(set(examples.ALL_EXAMPLES), set(CAPABILITIES))
        for name, phrases in examples.ALL_EXAMPLES.items():
            self.assertGreaterEqual(len(phrases), 10, name)
        self.assertGreaterEqual(len(examples.ALL_NO_JOB), 40)

    def test_every_fourth_is_kept_apart_to_set_the_threshold(self):
        pairs = [(examples.ALL_EXAMPLES[name], examples.EXAMPLES[name],
                  examples.CALIBRATION[name]) for name in CAPABILITIES]
        pairs.append((examples.ALL_NO_JOB, examples.NO_JOB, examples.CALIBRATION_NO_JOB))
        self.assertEqual(set(examples.EXAMPLES), set(CAPABILITIES))
        self.assertEqual(set(examples.CALIBRATION), set(CAPABILITIES))
        apart = 0
        for every, used, kept in pairs:
            self.assertEqual(kept, every[3::4])
            self.assertEqual(used, tuple(p for i, p in enumerate(every) if i % 4 != 3))
            self.assertFalse(set(used) & set(kept))
            self.assertTrue(used and kept)
            apart += len(kept)
        self.assertTrue(0.2 < apart / len(every_phrase()) < 0.3, apart)

    def test_each_phrase_is_plain_english_and_names_no_secret(self):
        seen = set()
        for phrase in every_phrase():
            with self.subTest(phrase=phrase):
                self.assertIsInstance(phrase, str)
                self.assertTrue(phrase.isascii() and phrase.isprintable())
                self.assertTrue(3 <= len(phrase.split()) <= 15)
                self.assertIsNone(SECRET.search(phrase))
                self.assertIsNone(re.search(r"(?i)\b(account|log ?in|sign ?in)\b", phrase))
                words = " ".join(leaks.words(phrase))
                self.assertNotIn(words, seen)
                seen.add(words)


class Leaks(unittest.TestCase):
    def test_the_limits_are_fixed(self):
        self.assertEqual((leaks.RUN, leaks.MOST_SHARED, leaks.MOST_ALIKE), (3, 0.5, 0.6))
        self.assertEqual(leaks.LIMITS, ("run", "shared", "alike"))

    def test_each_limit_alone(self):
        for example, sentence, broken in (
                ("How BIG is Steam, really?", "tell me how big, is it", ("run",)),
                ("size steam check", "check the size of steam", ("shared",)),
                ("turn in blue tooth", "turn on bluetooth", ("alike",)),
                ("How big is Steam?", "how big is steam", ("run", "shared", "alike")),
                ("What is the weather tomorrow?", "turn on bluetooth", ())):
            with self.subTest(example=example):
                self.assertEqual(leaks.broken(example, sentence), broken)

    def test_a_pair_at_a_limit_passes(self):
        self.assertEqual(leaks.broken("steam", "stein"), ())    # a ratio of 0.6
        self.assertEqual(leaks.broken("measure steam", "is steam there"), ())  # half shared

    def test_small_words_are_not_content(self):
        self.assertEqual(leaks.content_words("Is it ON for the Steam app, or off?"),
                         {"steam", "app"})
        self.assertEqual(leaks.broken("for you it is", "is it for you"), ())  # all are small
        self.assertEqual(leaks.words("D:\\Old_logs\\app.v2, it's"),
                         ["d", "old", "logs", "app", "v2", "it", "s"])

    def test_the_report_holds_the_example_and_the_sentence_id(self):
        found = leaks.leaks(["how big is steam", "weather"], [("X1", "How big is Steam?")])
        self.assertEqual(found, [("how big is steam", "X1", ("run", "shared", "alike"))])

    def test_the_examples_keep_apart_from_the_test_sentences(self):
        sentences = tested_sentences()
        self.assertGreaterEqual(len(sentences), 33)
        self.assertEqual(leaks.leaks(every_phrase(), sentences), [])


def rows(*counts):
    keys = ("threshold", "right", "wrong", "missed", "no_job_kept", "no_job_given_a_job")
    return [dict(zip(keys, row)) for row in counts]


class Threshold(unittest.TestCase):
    SCORED = ((0.9, "path_size", "path_size"), (0.8, "path_size", "path_size"),
              (0.7, "bluetooth_state", "path_size"), (0.5, None, "program_size"),
              (0.6, "theme_state", None), (0.4, "path_size", None), (0.3, None, None))

    def test_the_whole_curve_and_the_lowest_threshold_that_keeps_no_job_out(self):
        chosen = threshold.choose(self.SCORED)
        self.assertEqual(chosen["curve"], rows(
            (None, 2, 1, 1, 1, 2), (0.4, 2, 1, 1, 2, 1), (0.6, 2, 1, 1, 3, 0),
            (0.7, 2, 0, 2, 3, 0), (0.8, 1, 0, 3, 3, 0), (0.9, 0, 0, 4, 3, 0)))
        self.assertEqual({key: chosen[key] for key in chosen if key != "curve"},
                         {"threshold": 0.6, "right": 2, "right_with_no_threshold": 2,
                          "lost": 0, "loses_half": False})

    def test_a_right_one_at_the_threshold_is_lost(self):
        chosen = threshold.choose(((0.6, "path_size", "path_size"), (0.6, "path_size", None)))
        self.assertEqual((chosen["threshold"], chosen["right"], chosen["lost"]), (0.6, 0, 1))

    def test_losing_more_than_half_is_reported_and_not_loosened(self):
        chosen = threshold.choose(((0.9, "path_size", "path_size"),
                                   (0.5, "path_size", "path_size"),
                                   (0.4, "path_size", "path_size"), (0.8, "path_size", None)))
        self.assertEqual({key: chosen[key] for key in chosen if key != "curve"},
                         {"threshold": 0.8, "right": 1, "right_with_no_threshold": 3,
                          "lost": 2, "loses_half": True})
        half = threshold.choose(((0.9, "path_size", "path_size"),
                                 (0.5, "path_size", "path_size"), (0.8, "path_size", None)))
        self.assertEqual((half["lost"], half["loses_half"]), (1, False))

    def test_no_threshold_when_no_no_job_phrase_gets_a_job(self):
        chosen = threshold.choose(((0.2, "path_size", "path_size"), (0.9, None, None)))
        self.assertEqual((chosen["threshold"], chosen["right"], chosen["lost"]), (None, 1, 0))
        self.assertEqual(chosen["curve"][0]["threshold"], None)

    def test_bad_input(self):
        for scored in (
                [(True, "path_size", "path_size"), (0.1, None, None)],
                [(float("nan"), "path_size", "path_size"), (0.1, None, None)],
                [(float("inf"), "path_size", "path_size"), (0.1, None, None)],
                [("0.5", "path_size", "path_size"), (0.1, None, None)],
                [(0.5, "unknown", "path_size"), (0.1, None, None)],
                [(0.5, "path_size", "unknown"), (0.1, None, None)],
                [(0.5, "path_size", "path_size", 1), (0.1, None, None)],
                [(0.5, "path_size", "path_size")], [(0.1, None, None)], []):
            with self.subTest(scored=scored):
                with self.assertRaises(ValueError):
                    threshold.choose(scored)


if __name__ == "__main__":
    unittest.main()
