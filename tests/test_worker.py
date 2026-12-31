"""Run:  python -m unittest discover tests

These start real worker processes on throwaway folders.
"""
import _winapi
import io
import json
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from rex import files, size, store, worker
from rex.capabilities import CAPABILITIES, Capability
from rex.files import measure_folder
from rex.discover import Program


WRITES = ("desktop_note", "bluetooth_set", "theme_set", "program_update",
          "package_install")


class Worker(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / "test.db"
        self.app = self.root / "app"
        (self.app / "sub").mkdir(parents=True)
        (self.app / "a.bin").write_bytes(b"x" * 1000)
        (self.app / "sub" / "नमस्ते.bin").write_bytes(b"x" * 234)

    def programs(self, **folders):
        with closing(store.connect(self.db)) as db:
            store.save(db, [Program("HKLM", n, n, "1", "", str(f), False)
                            for n, f in folders.items()], {}, [])

    def ask(self, name):
        with closing(store.connect(self.db)) as db:
            (program_id, _), = size.find(db, name)
        return list(worker.statuses(worker.start("program_size", {"program_id": program_id},
                                                 self.db)))

    def test_measures_and_reports_status(self):
        self.programs(App=self.app)
        first, *_, last = self.ask("App")
        self.assertEqual((first["status"], first["risk"]), ("started", "read"))
        self.assertEqual(last["status"], "done")
        self.assertEqual((last["result"]["bytes"], last["result"]["files"]), (1234, 2))

    def test_says_it_does_not_know(self):
        self.programs(Lost="", Gone=self.root / "gone")
        self.assertEqual(self.ask("Lost")[-1], {
            "status": "no_answer", "reason": "I don't know where this is installed"})
        self.assertIn("does not exist", self.ask("Gone")[-1]["reason"])

    def test_names_other_programs_in_the_same_folder(self):
        self.programs(App=self.app, Inside=self.app / "sub", Similar=str(self.app) + "2")
        self.assertEqual(self.ask("App")[-1]["result"]["shared_with"], ["Inside"])
        self.assertEqual(self.ask("Inside")[-1]["result"]["shared_with"], [])

    def test_killed_worker_is_reported_as_crashed(self):
        # A stand-in that says "started" and then waits, so it cannot finish before the kill.
        process = subprocess.Popen(
            [sys.executable, "-c", "import time; print('{\"status\": \"started\"}', flush=True);"
             " time.sleep(60)"], stdout=subprocess.PIPE, encoding="utf-8")
        reports = worker.statuses(process)
        self.assertEqual(next(reports)["status"], "started")
        process.kill()
        self.assertEqual([r["status"] for r in reports], ["crashed"])

    def test_the_worker_sees_only_rex_and_python_itself(self):
        """A sitecustomize.py on PYTHONPATH would run as the worker starts, before any guard."""
        planted = self.root / "planted"
        planted.mkdir()
        mark = planted / "ran.txt"
        (planted / "sitecustomize.py").write_text(f"open({str(mark)!r}, 'w').close()\n")
        store.connect(self.db).close()
        with mock.patch.dict(os.environ, {"PYTHONPATH": str(planted)}):
            last = list(worker.statuses(worker.start("path_size", {"path": str(self.app)},
                                                     self.db)))[-1]
        self.assertEqual(last["status"], "done", last)     # it still finds REX and pywin32
        self.assertFalse(mark.exists())

    def test_bad_tasks_fail_with_a_reason(self):
        self.programs(App=self.app)
        for name, task_input in [("format_disk", {}), ("program_size", {"program_id": "1"}),
                                 ("program_size", {"program_id": 1, "folder": "C:\\"})]:
            last = list(worker.statuses(worker.start(name, task_input, self.db)))[-1]
            self.assertEqual(last["status"], "failed")

    def test_links_and_long_paths(self):
        os.link(self.app / "a.bin", self.app / "same file.bin")
        outside = self.root / "outside"
        outside.mkdir()
        (outside / "big.bin").write_bytes(b"x" * 9999)
        _winapi.CreateJunction(str(outside), str(self.app / "junction"))
        deep = "\\\\?\\" + str(self.app) + ("\\" + "d" * 100) * 3
        os.makedirs(deep)
        with open(deep + "\\deep.bin", "wb") as f:
            f.write(b"x" * 10)
        reports = []
        with mock.patch.object(files, "PROGRESS_SECONDS", 0):
            result = measure_folder(str(self.app), lambda **f: reports.append(f))
        self.assertEqual((result["bytes"], result["files"]), (1244, 3))
        self.assertEqual(len(reports), 3)

    def test_every_capability_declares_its_risk(self):
        with self.assertRaises(ValueError):
            Capability("x", "", {}, "", 1, None)
        with closing(store.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT name, risk FROM capability ORDER BY name").fetchall(),
                             [(name, "write" if name in WRITES else "read")
                              for name in sorted(CAPABILITIES)])
            with self.assertRaises(sqlite3.IntegrityError):
                db.execute("INSERT INTO capability VALUES ('x', '', '{}', NULL, 1)")

    def test_each_change_has_its_approval_level(self):
        self.assertEqual({n: c.level for n, c in CAPABILITIES.items() if c.risk != "read"},
                         {"bluetooth_set": 1, "theme_set": 1, "desktop_note": 2,
                          "program_update": 2, "package_install": 2})
        self.assertEqual(Capability("x", "", {}, "write", 1, None).level, 3)  # a new job
        back = {"undo": lambda result: {}}
        for wrong in [{"level": 0}, {"level": 4}, {"level": 1}, {"level": 2, **back},
                      {"level": 1, "files_only": True, **back}]:
            with self.assertRaises(ValueError):
                Capability("x", "", {}, "write", 1, None, **wrong)
        for level in (1, 2):    # destructive stays at level 3, and so does a reading job
            for risk in ("destructive", "read"):
                with self.assertRaises(ValueError):
                    Capability("x", "", {}, risk, 1, None, level=level, **back)

    def test_level_1_puts_back_the_state_it_read_first(self):
        """Only if the setting is still as REX's change left it: if_still."""
        for name, result, back in [
                ("bluetooth_set", {"old": "On", "new": "Off"}, {"state": "on", "if_still": "off"}),
                ("bluetooth_set", {"old": "Off", "new": "On"}, {"state": "off", "if_still": "on"}),
                ("theme_set", {"old": {"apps": "light", "windows": "dark"},
                               "new": {"apps": "dark", "windows": "dark"}},
                 {"apps": "light", "windows": "dark",
                  "if_still": {"apps": "dark", "windows": "dark"}})]:
            capability = CAPABILITIES[name]
            self.assertEqual(capability.undo(result), back)
            worker.check_input(capability.input_schema, back)

    def test_the_worker_hears_typed_only_for_true(self):
        """What start sends the worker. Nothing is started."""
        sent = []

        class Popen:
            def __init__(self, args, **options):
                self.stdin = io.StringIO()
                self.stdin.close = lambda: sent.append(self.stdin.getvalue())
        with mock.patch.object(worker.subprocess, "Popen", Popen):
            for typed, heard in ((True, True), (False, False), ("yes", False), (1, False)):
                worker.start("bluetooth_set", {"state": "on"}, "rex.db", typed)
                self.assertIs(json.loads(sent[-1])["typed"], heard, typed)

    def test_an_input_may_leave_out_only_what_is_not_required(self):
        schema = CAPABILITIES["theme_set"].input_schema
        worker.check_input(schema, {"apps": "dark", "windows": "dark"})
        for wrong in ({"apps": "dark"}, {"apps": "dark", "windows": "dark", "colour": "red"},
                      {"apps": "dark", "windows": "dark", "if_still": "dark"}, ["apps"]):
            with self.assertRaises(ValueError, msg=wrong):
                worker.check_input(schema, wrong)

    def test_size_is_saved_and_checked(self):
        self.programs(App=self.app)
        size.save_size(self.db, 1, 1234)
        with closing(store.connect(self.db)) as db:
            self.assertEqual(db.execute("SELECT measured_bytes FROM program").fetchone(), (1234,))


if __name__ == "__main__":
    unittest.main()
