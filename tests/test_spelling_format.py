"""Check spelling entries without the spelling set."""
import sys
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from bench import leaks, score, spelling
from bench.spelling import Sentence
from rex import router

sys.path.insert(0, str(Path(__file__).parent))
import test_examples  # noqa: E402


class Spelling(unittest.TestCase):
    def test_choices_need_no_typed_span(self):
        theme, radio = spelling.check([
            Sentence("swtich to drak mode", "theme_set", {"mode": "dark"}),
            Sentence("turn blutooth ON", "bluetooth_set", {"state": "on"}),
        ])
        self.assertEqual(theme.answers, ((("theme_set", {"apps": "dark", "windows": "dark"}),),))
        self.assertEqual(radio.answers, ((("bluetooth_set", {"state": "on"}),),))
        self.assertEqual((theme.spans, radio.spans), ((), ()))
        with self.assertRaisesRegex(ValueError, "^S1 bad_input$"):
            spelling.check([Sentence("turn blutooth dark", "bluetooth_set", {"state": "dark"})])

    def test_reasons_with_and_without_a_job(self):
        stop, yes, size = spelling.check([
            Sentence("dnt turn on blutooth", None, {}, why=("stopped", "cant")),
            Sentence("yes turn on blutooth", "bluetooth_set", {"state": "on"}, why="typed_yes"),
            Sentence("yes szie of Steam", "program_size", {"program": "Steam"}, why="typed_yes"),
        ])
        self.assertEqual((stop.answers, stop.whys), (((),), ("stopped", "cant")))
        self.assertEqual(yes.whys, ("typed_yes",))
        self.assertEqual(yes.answers, ((("bluetooth_set", {"state": "on"}),),))
        self.assertEqual(size.answers, ((("program_size", {"program_id": 4}),),))
        with self.assertRaisesRegex(ValueError, "^S1 unknown_why$"):
            spelling.check([Sentence("quarz", None, {}, why=("cant", "other"))])
        with self.assertRaisesRegex(ValueError, "^S1 unknown_why$"):
            spelling.check([Sentence("quarz", None, {}, why=())])

    def test_missing_id_reaches_leak_check(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            path = Path(folder) / "spelling.py"
            path.write_text("from bench.spelling import Sentence, numbered\n"
                            "SENTENCES = numbered([Sentence('quarz', None, {}), "
                            "Sentence('glim', None, {}, 'S1')])\n", encoding="utf-8")
            with patch.object(test_examples, "SPELLING", path), patch.object(
                    sys, "path", [folder, *sys.path]), patch.dict(sys.modules):
                sys.modules.pop("spelling", None)
                self.assertEqual(test_examples.tested_sentences()[-2:],
                                 [("S2", "quarz"), ("S1", "glim")])

    def test_duplicate_ignores_case_and_spacing(self):
        with self.assertRaisesRegex(ValueError, "^S2 duplicate$"):
            spelling.check([Sentence("quarz glim", None, {}), Sentence(" QUARZ  glim ", None, {})])

    def test_one_pass_source(self):
        entries = (Sentence(text, None, {}) for text in ("quarz", "glim"))
        self.assertEqual([right.id for right in spelling.check(entries)], ["S1", "S2"])

    def test_whole_set(self):
        size, none, theme = spelling.check([
            Sentence("szie of Steam", "program_size", {"program": "Steam"}),
            Sentence("wether pls", None, {}, "S1"),
            Sentence("swtich to dark mode", "theme_set", {"mode": "dark"}),
        ])
        self.assertEqual((size.id, none.id, theme.id), ("S2", "S1", "S3"))
        self.assertEqual(size.answers, ((("program_size", {"program_id": 4}),),))
        self.assertEqual(size.spans, (("program", ("Steam",)),))
        self.assertEqual(theme.answers, ((("theme_set", {"apps": "dark", "windows": "dark"}),),))
        # Only a job that reads, or no job, is marked as only reading.
        self.assertEqual((size.only_reading, none.only_reading, theme.only_reading),
                         (True, True, False))
        answer = router.Nothing("No match", why="no_job")
        self.assertEqual(score.score(none, none.text, answer).category, score.NO_JOB)

    def test_refusals_show_only_id_and_reason(self):
        first = Sentence("quarz", None, {}, "X1")
        for reason, item in (
                ("empty", Sentence("  ", None, {})),
                ("duplicate", Sentence("quarz", None, {})),
                ("unknown_job", Sentence("glim", "glim", {})),
                ("extra_field", Sentence("glim", "theme_state", {"other": "absent"})),
                ("missing_field", Sentence("glim", "path_size", {})),
                ("not_exact", Sentence("szie of Steam", "program_size", {"program": "steam"})),
                ("not_exact", Sentence("szie of  Steam", "program_size", {"program": " Steam"})),
                ("bad_input", Sentence("szie of Glim", "program_size", {"program": "Glim"}))):
            with self.subTest(reason=reason):
                with self.assertRaisesRegex(ValueError, "^S1 " + reason + "$"):
                    spelling.check([first, item])

    def test_duplicate_id(self):
        with self.assertRaisesRegex(ValueError, "^X1 duplicate_id$"):
            spelling.check([Sentence("quarz", None, {}, "X1"), Sentence("glim", None, {}, "X1")])

    def test_bad_id(self):
        with self.assertRaisesRegex(ValueError, "^S1 bad_id$"):
            spelling.check([Sentence("quarz glim", None, {}, "quarz glim")])

    def test_file_and_leak_check(self):
        with TemporaryDirectory(dir=Path(__file__).parent) as folder:
            path = Path(folder) / "spelling.py"
            self.assertEqual(spelling.load(path), "not here")
            path.write_text("from bench.spelling import Sentence\n"
                            "SENTENCES = [Sentence('quarz glim fizz', None, {}, 'X7')]\n",
                            encoding="utf-8")
            right, = spelling.load(path)
            with patch.object(test_examples, "SPELLING", path), patch.object(
                    sys, "path", [folder, *sys.path]), patch.dict(sys.modules):
                sys.modules.pop("spelling", None)
                pairs = test_examples.tested_sentences()
            self.assertIn((right.id, right.text), pairs)
            self.assertEqual(leaks.leaks([right.text], pairs),
                             [(right.text, "X7", ("run", "shared", "alike"))])


if __name__ == "__main__":
    unittest.main()
