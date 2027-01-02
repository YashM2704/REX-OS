"""Installed version reads with a scan and Windows lists held in memory."""
import sqlite3
import unittest
from datetime import date
from unittest.mock import patch

from rex import discover, sandbox, size, update, worker
from rex.capabilities import CAPABILITIES
from rex.files import NoAnswer
from rex.router import Guess, Job, route

store_apps = discover.store_apps


class Versions(unittest.TestCase):
    def setUp(self):
        self.db = sqlite3.connect(":memory:")
        self.addCleanup(self.db.close)
        self.db.execute("CREATE TABLE program(id INTEGER PRIMARY KEY, source, name, version,"
                        " is_component)")
        self.desktop = self.enterContext(patch.object(discover, "desktop_programs",
                                                      return_value=([], [], [])))
        self.store = self.enterContext(patch.object(discover, "store_apps", return_value=[]))
        self.registry = self.enterContext(patch.object(update, "winreg"))
        self.registry.QueryInfoKey.return_value = (1, 0, 0)
        self.registry.EnumKey.return_value = "Photos_1_x64__publisher"
        self.enterContext(patch.object(update, "installed", return_value={
            "package": "1", "launcher": "2"}))

    def today(self):
        return date(2026, 12, 26)

    def programs(self, name):
        return size.find(self.db, name)

    def program_names(self):
        return size.find(self.db, "")

    def add(self, name="GIMP", version="3", source="HKCU", component=False):
        i = self.db.execute("INSERT INTO program VALUES(NULL, ?, ?, 'stale', ?)",
                            (source, name, component)).lastrowid
        rows = self.store.return_value if source == "Store" else self.desktop.return_value[0]
        rows.append(discover.Program(source, str(i), name, version, "", "", component))

    def read(self, text):
        job = route(text, self)
        self.assertIsInstance(job, Job, job)
        self.assertEqual(job.name, "program_version")
        cap = CAPABILITIES[job.name]
        worker.check_input(cap.input_schema, job.input)
        return cap.run(self.db, job.input, None)

    def test_read_again_and_keep_distinct_versions(self):
        self.add()
        self.add(version="2", source="HKLM-32bit")
        self.add(version="3")
        self.add(version="part", component=True)
        self.add("GIMP Tools")
        self.assertEqual(self.read("Which version of GIMP do I have?")["versions"], ["3", "2"])
        self.desktop.return_value[0].clear()
        with self.assertRaisesRegex(NoAnswer, "couldn't find GIMP"):
            self.read("GIMP version")
        self.store.assert_not_called()

    def test_store(self):
        self.add("Photos", "1", "Store")
        self.assertEqual(self.read("version of Photos")["versions"], ["1"])
        self.desktop.assert_not_called()

    @patch.object(discover, "store_apps", store_apps)
    def test_store_in_reading_job(self):
        self.add("Photos", "old", "Store")
        with sandbox.reading():
            self.assertEqual(self.read("Photos version")["versions"], ["1"])
            self.registry.EnumKey.return_value = "PhotosPro_2_x64__publisher"
            with self.assertRaisesRegex(NoAnswer, "couldn't find Photos"):
                self.read("Photos version")

    def test_partial_list(self):
        self.add()
        self.add(source="HKLM")
        entries, _, missing = self.desktop.return_value
        entries.pop()
        missing.append(("HKLM", "access denied"))
        with self.assertRaisesRegex(NoAnswer, "couldn't read"):
            self.read("GIMP version")

    def test_long_versions(self):
        for end in "121":
            self.add(version="x" * 120 + end)
        versions = self.read("GIMP version")["versions"]
        self.assertEqual(len(set(versions)), 2)
        self.assertEqual(len(versions), 2)

    def test_update_questions_offer_only_the_version(self):
        self.add()
        for text in ("which version of GIMP needs an update?", "is my GIMP up to date"):
            answer = route(text, self)
            self.assertEqual(answer.jobs, (route("version of GIMP", self),))
            self.assertIn("can't check for updates", answer.question)

    def test_unlisted_version(self):
        self.add(version="")
        with patch("builtins.print") as say:
            update.show(self.read("GIMP version"))
        say.assert_called_once_with("Windows lists no version for GIMP.")

    def test_name_and_version_are_bounded_text(self):
        self.add("GIMP\n\x1b\u202e" + "x" * 500, "3\n\x1b" + "x" * 500)
        job = route("GIMP version", self)
        result = self.read("GIMP version")
        for text in (job.says, result["name"], result["versions"][0]):
            self.assertLess(len(text), 170)
            self.assertTrue(text.isprintable())

    def test_ambiguous_and_missing(self):
        self.add("GIMP Studio")
        self.add("GIMP Pro")
        answer = route("version of GIMP", self)
        self.assertIsInstance(answer, Guess)
        self.assertEqual([j.input for j in answer.jobs], [{"program_id": 2}, {"program_id": 1}])
        guessed = route("version of GIMQ", self)
        self.assertIsInstance(guessed, Guess)
        self.assertCountEqual(guessed.jobs, answer.jobs)
        self.assertIn("no program", route("version of GXYZ", self).reason)
        self.assertIn("no program", route("version of epik", self).reason)
        answer = route("version of Epic Studio", self)
        self.assertEqual(answer.jobs, (route("version of Epic", self),))
        self.assertIn("Studio", answer.question)

    def test_update_is_separate(self):
        self.add()
        self.assertIn("only Epic", route("update GIMP", self).reason)
        for ending in ("needs updating", "needs an update"):
            answer = route("check which version of GIMP I have and whether it " + ending, self)
            self.assertEqual(answer.jobs, (route("version of GIMP", self),))
            self.assertIn("can't check for updates", answer.question)
        answer = route("which version of Epic needs an update?", self)
        self.assertEqual(answer.jobs, (route("version of Epic", self), route("update Epic", self)))
        self.assertNotIn("can't check for updates", answer.question)
        with self.assertRaises(ValueError):
            worker.check_input(CAPABILITIES["program_update"].input_schema, {"program_id": 1})

    def test_epic_keeps_both_versions(self):
        self.add("Epic Games Launcher")
        for name in ("epic", "Epic Games Launcher", "Launcher"):
            self.assertEqual(self.read("version of " + name),
                             {"name": "Epic Games Launcher", "package": "1", "launcher": "2"})

    def test_reject_bad_inputs(self):
        for data in ({}, {"program_id": True}, {"program_id": "1"},
                     {"program_id": 1, "program": "epic"}):
            with self.assertRaises(ValueError):
                worker.check_input(CAPABILITIES["program_version"].input_schema, data)
        # An input must fit exactly one of the forms.
        form = {"type": "object", "properties": {"a": {"type": "integer"}}, "required": [],
                "additionalProperties": False}
        worker.check_input({"oneOf": [form]}, {})
        with self.assertRaises(ValueError):
            worker.check_input({"oneOf": [form, form]}, {})

    def test_a_part_is_not_a_program(self):
        self.add("GIMP Helper", component=True)
        with self.assertRaisesRegex(NoAnswer, "no program with that number"):
            CAPABILITIES["program_version"].run(self.db, {"program_id": 1}, None)

    def test_only_the_whole_name_counts(self):
        self.add()
        self.add("GIMP Tools", "9")
        self.assertEqual(self.read("Which version of GIMP do I have?")["versions"], ["3"])

    def test_store_keys_and_errors(self):
        self.add("Photos", "1", "Store")
        self.registry.EnumKey.return_value = "Photos_1_x64"      # not a whole package name
        with self.assertRaisesRegex(NoAnswer, "couldn't find Photos"):
            self.read("Photos version")
        self.registry.OpenKey.side_effect = OSError
        with self.assertRaisesRegex(NoAnswer, "list of Store apps"):
            self.read("Photos version")
