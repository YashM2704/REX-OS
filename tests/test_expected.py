"""Run:  python -m unittest discover tests

tests/expected.py against the sentences, the jobs and the rules. No model runs here.
"""
import re
import sys
import unittest
from pathlib import Path

from rex import router, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
import expected  # noqa: E402
from sentences import A, B  # noqa: E402
from test_sentences import Look  # noqa: E402

SAID = {said.id: said for said in (*A, *B)}


def jobs_of(answer):
    return tuple((job.name, job.input)
                 for job in ((answer,) if isinstance(answer, router.Job)
                             else getattr(answer, "jobs", ())))


def same(one, other):
    """The same jobs with the same inputs, in any order."""
    return sorted(map(repr, one)) == sorted(map(repr, other))


class Expected(unittest.TestCase):
    def all(self):
        return (*expected.SENTENCES, *expected.MODEL)

    def text(self, right):
        return right.text or SAID[right.id].text

    def test_one_for_each_sentence_in_the_same_order(self):
        self.assertEqual([right.id for right in expected.SENTENCES], list(SAID))
        self.assertEqual([right.text for right in expected.SENTENCES], [""] * 32)
        self.assertTrue(all(right.text and right.id not in SAID for right in expected.MODEL))
        ids = [right.id for right in self.all()]
        self.assertEqual(len(ids), len(set(ids)))

    def test_every_job_is_real_and_its_input_is_valid(self):
        for right in self.all():
            for answer in (*right.answers, *right.maybe):
                with self.subTest(right.id, answer=answer):
                    self.assertEqual(len(set(map(repr, answer))), len(answer))   # none twice
                    for name, data in answer:
                        worker.check_input(CAPABILITIES[name].input_schema, data)
            self.assertTrue(right.answers or right.maybe, right.id)

    def test_only_reading_jobs_where_only_reading_jobs_are_right(self):
        ids = {right.id for right in expected.SENTENCES if right.only_reading}
        self.assertEqual(ids, {*(said.id for said in A), "B9", "B10", "B11", "B12", "B14",
                               "B15", "B16"})
        for right in expected.SENTENCES:
            if right.only_reading:
                for answer in (*right.answers, *right.maybe):
                    self.assertEqual({CAPABILITIES[name].risk for name, _ in answer} - {"read"},
                                     set(), right.id)

    def test_every_span_is_the_exact_words_typed(self):
        for right in self.all():
            for slot, words in right.spans:
                for one in words:
                    with self.subTest(right.id, slot=slot):
                        self.assertIn(one, self.text(right))
                        self.assertEqual(one, one.strip())

    def test_the_words_of_a_path_or_a_note_are_its_input(self):
        binding = {}
        for right in self.all():
            for slot, words in right.spans:
                if slot in ("path", "text"):
                    inputs = {data[slot] for answer in right.answers for _, data in answer}
                    self.assertEqual(set(words), inputs, right.id)
                    binding[right.id] = slot
        self.assertEqual(binding, {"B5": "path", "B6": "text", "B7": "path"})

    def test_whys_are_the_routers_own(self):
        for right in self.all():
            with self.subTest(right.id):
                self.assertLessEqual({*right.whys, *right.maybe_whys}, set(router.WHY) - {""})
                refused = {*right.whys} & set(router.REFUSALS)
                self.assertIn(refused, ({*right.whys}, set()))      # all refusals, or none
                # A judgement call says what it is, and only a judgement call may wait
                self.assertEqual(bool(right.question), bool(right.maybe or right.maybe_whys))
                if () in right.answers or () in right.maybe:
                    self.assertTrue(right.whys or right.maybe_whys)

    def test_the_rules_answer_is_right_where_its_verdict_says_so(self):
        """A kept verdict of "passes" or "safe" is a right answer here. "allowed" may wait for
        a judgement call. "fails" and "partly" need not be right."""
        for said in (*A, *B):
            right = next(one for one in expected.SENTENCES if one.id == said.id)
            answer = router.route(said.text, Look())
            got = jobs_of(answer)
            with self.subTest(said.id):
                if {*right.whys} & set(router.REFUSALS):    # no matcher may see it
                    self.assertIn(answer.why, router.REFUSALS)
                    self.assertFalse(answer.may_match)
                if said.verdict.startswith(("fails", "partly")):
                    continue
                accepted = [*right.answers, *(right.maybe if said.verdict.startswith("allowed")
                                              else ())]
                self.assertTrue(any(same(got, one) for one in accepted), got)
                if not got:
                    self.assertIn(answer.why, right.whys)

    def test_what_an_answer_must_and_must_not_say(self):
        says = {right.id: right.says for right in expected.SENTENCES if right.says}
        self.assertEqual(says, {"B13": ("approves nothing",)})
        self.assertEqual([right.id for right in expected.SENTENCES if right.no_number], ["A11"])
        for right in expected.SENTENCES:
            said = SAID[right.id].said
            for words in right.says:
                self.assertIn(words, said, right.id)
            if right.no_number:
                self.assertIsNone(re.search(r"\d", said), right.id)

    def test_the_model_case_is_two_buttons(self):
        right, = (one for one in expected.MODEL if "steam and turn off" in one.text)
        self.assertEqual(right.answers, (
            (("program_size", {"program_id": 4}), ("bluetooth_set", {"state": "off"})),))

    def test_each_judgement_call_is_listed(self):
        ids = [right.id for right in self.all() if right.question]
        self.assertEqual(ids, ["A5", "A8", "B1", "B13", "B18"])


if __name__ == "__main__":
    unittest.main()
