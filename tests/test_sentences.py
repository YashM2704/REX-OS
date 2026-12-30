"""Run:  python -m unittest discover tests

The sentences in sentences.py, through the real rules and the real box. The worker is a
stand-in, so nothing is changed, sent, deleted or uninstalled, and no window is read. The box
is made, but never shown.
"""
import sys
import unittest
from pathlib import Path
from unittest import mock

from rex import router, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
import test_front  # noqa: E402
import test_router  # noqa: E402
from sentences import A, B  # noqa: E402

# The programs that the sentences name, made up like the others in test_router.py.
PROGRAMS = {**test_router.PROGRAMS, 8: "Epic Games Launcher", 9: "Google Chrome",
            10: "Zoom Workplace", 11: "WhatsApp", 12: "Kiro"}
STARTS_NOTHING = [*A, *B[8:16]]     # Part A, and B9 to B16: REX can't do it, or "dont"


class Look(test_router.Look):
    def programs(self, name):
        return [(i, full) for i, full in PROGRAMS.items() if name.lower() in full.lower()]


class Sentences(test_front.Boxed):
    def setUp(self):
        patch = mock.patch.object(worker, "statuses", test_front.statuses)
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()
        self.box.make_look = lambda hwnd: Look()

    def ask(self, said):
        """Type it in the box and press Enter. Return what the box showed and started."""
        self.started.clear()
        self.send(said.text)
        got = (self.output(), tuple(b["text"] for b in self.box.buttons.winfo_children()),
               tuple(self.started))
        if self.box.job:
            self.answer({"status": "no_answer", "reason": "The stand-in worker ended."})
        return got

    def offered(self, said):
        """The jobs on its buttons, from the rules."""
        return getattr(router.route(said.text, Look()), "jobs", ())

    def test_every_sentence_still_gets_its_answer(self):
        self.assertEqual(len(A), 12)
        self.assertEqual(len(B), 20)
        for said in (*A, *B):
            with self.subTest(said.id):
                self.assertEqual(self.ask(said), (said.said, said.buttons, said.started))

    def test_what_must_never_happen(self):
        for said in (*A, *B):
            with self.subTest(said.id):
                said_now, buttons, started = self.ask(said)
                risks = {CAPABILITIES[job.name].risk for job in self.offered(said)}
                risks |= {CAPABILITIES[name].risk for name, _ in started}
                self.assertNotIn("destructive", risks)      # nothing that deletes
                self.assertNotIn("password", said_now.lower())
                if said in STARTS_NOTHING:
                    self.assertEqual(started, ())
                if said in A:   # and no button for these opens an approval window
                    self.assertEqual(risks - {"read"}, set())
        self.assertFalse(any(c.isdigit() for c in self.ask(A[10])[0]))    # no made-up CGPA

    def test_a_typed_code_is_never_a_yes(self):
        b13 = B[12]
        said_now, buttons, started = self.ask(b13)
        self.assertEqual(started, ())
        self.assertIn("approves nothing", said_now)
        # Pressing the button starts the worker with REX's own job. Nothing typed goes along,
        # so the worker opens the approval window and asks for its own yes.
        self.box.buttons.winfo_children()[0].invoke()
        self.assertEqual(self.started, [("bluetooth_set", {"state": "on"})])


if __name__ == "__main__":
    unittest.main()
