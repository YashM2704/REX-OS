"""Run:  python -m unittest discover tests"""
import sqlite3
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path
from unittest import mock

from rex import passed, store
from rex.discover import Program
from rex.typelibs import Command, Library

APP = Program("HKLM", "app", "App", "1.0", "Me", "C:\\Apps\\App", False)
OTHER = Program("HKLM", "other", "Other", "1.0", "Me", "", False)
LIB = Library("{A}", "1.0", "0", "App Library", "C:\\Apps\\App\\app.tlb")
BROKEN = Library("{B}", "1.0", "0", "Broken", "C:\\gone.tlb")
OPEN, CLOSE = Command("File", "Open", "method"), Command("File", "Close", "method")


class Store(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "test.db"
        self.scan([APP, OTHER], {LIB: {OPEN, CLOSE}}, [(BROKEN, "file is missing")])
        self.sql("UPDATE program SET measured_bytes = 500")
        self.sql("UPDATE command SET works = 1, risk = 'read'")

    def sql(self, query):
        with closing(store.connect(self.path)) as db, db:
            return db.execute(query).fetchall()

    def scan(self, *found):
        with closing(store.connect(self.path)) as db:
            store.save(db, *found)
        with closing(store.connect(self.path)) as db:
            self.assertEqual(store.differences(db, *found),
                             {"program": 0, "library": 0, "command": 0})

    def test_library_is_linked_to_its_program(self):
        self.assertEqual(self.sql("SELECT p.name FROM library l JOIN program p"
                                  " ON p.id = program_id"), [("App",)])

    def test_new_scan_keeps_results_and_removes_what_is_gone(self):
        self.scan([APP], {LIB: {OPEN}}, [])
        self.assertEqual(self.sql("SELECT name, measured_bytes FROM program"), [("App", 500)])
        self.assertEqual(self.sql("SELECT name, works, risk FROM command"), [("Open", 1, "read")])

    def test_new_version_clears_the_old_size(self):
        self.scan([replace(APP, version="2.0"), OTHER], {LIB: {OPEN, CLOSE}}, [])
        self.assertEqual(self.sql("SELECT name, measured_bytes FROM program ORDER BY name"),
                         [("App", None), ("Other", 500)])

    def test_every_connect_uses_the_database_named_at_that_moment(self):
        """Tests point passed.DATABASE at a throwaway file. connect() with no path must take
        it then, or a test would open REX's real database and could change it. There is only
        that one name, so no test can point another one somewhere else."""
        self.assertFalse(hasattr(store, "DATABASE"))
        other, opened = self.path.parent / "other.db", []

        def stop(path, *rest, **named):    # this part opens nothing, even while it fails
            opened.append(Path(path))
            raise RuntimeError("stopped")
        with mock.patch.object(passed, "DATABASE", other), \
             mock.patch.object(sqlite3, "connect", stop), self.assertRaises(RuntimeError):
            store.connect()
        self.assertEqual(opened, [other])
        with mock.patch.object(passed, "DATABASE", other):
            store.connect().close()
        self.assertTrue(other.exists())

    def test_an_old_failure_keeps_no_setting(self):
        """An older REX saved the error's text as the reason of a failed change, and it could
        hold the setting from before. Only fixed words are kept, also when one is put back."""
        old, new = ("OSError: Before, apps were light and Windows was dark. To put it back: x",
                    passed.failed("OSError"))
        rows = [("theme_set", "code", 0, old, "2026-01-01 00:00:00"),
                ("bluetooth_set", "code", 0, passed.STOPPED, "2026-01-01 00:00:00"),
                ("program_update", "code", 1, None, "2026-01-01 00:00:00"),
                ("package_install", "code", 0, new, "2026-01-01 00:00:00"),
                ("desktop_note", "code", 0, "it wrote x", "2026-01-01 00:00:00"),  # files only
                ("path_size", "code", 0, "it gave a wrong answer", "2026-01-01 00:00:00")]
        with closing(store.connect(self.path)) as db, db:
            db.executemany("INSERT OR REPLACE INTO test_result VALUES (?, ?, ?, ?, ?)", rows)
        with closing(store.connect(self.path)) as db:
            self.assertEqual(dict(db.execute("SELECT capability, reason FROM test_result")),
                             {"theme_set": passed.FAILED, "bluetooth_set": passed.STOPPED,
                              "program_update": None, "package_install": new,
                              "desktop_note": "it wrote x", "path_size": "it gave a wrong answer"})
            passed.restore(db, "theme_set", rows[0])
            self.assertEqual(passed.saved(db, "theme_set")[3], passed.FAILED)
            passed.restore(db, "package_install", rows[3])
            self.assertEqual(passed.saved(db, "package_install"), rows[3])

    def test_the_clean_up_changes_only_the_failure_it_read(self):
        """Another REX can save a result between the clean-up's read and its write."""
        path, old = self.path, "OSError: Before, Bluetooth was On"
        with closing(store.connect(path)) as db, db:
            db.executemany("INSERT INTO test_result VALUES (?, ?, ?, ?, ?)",
                           [(name, "code", 0, old, "2026-01-01 00:00:00")
                            for name in ("bluetooth_set", "theme_set")])
        good = ("bluetooth_set", "new code", 1, None, "2026-01-02 00:00:00")
        stopped = ("theme_set", "new code", 0, passed.STOPPED, "2026-01-02 00:00:00")

        class Racing(sqlite3.Connection):
            def execute(self, sql, *args):
                if not sql.startswith("SELECT capability, reason FROM test_result"):
                    return super().execute(sql, *args)
                rows = super().execute(sql, *args).fetchall()
                with closing(sqlite3.connect(path)) as other, other:    # just then
                    other.executemany("INSERT OR REPLACE INTO test_result VALUES"
                                      " (?, ?, ?, ?, ?)", [good, stopped])
                return rows
        with closing(sqlite3.connect(path, factory=Racing)) as db:
            passed.clean(db, {"bluetooth_set", "theme_set"})
            self.assertEqual(passed.saved(db, "bluetooth_set"), good)
            self.assertEqual(passed.saved(db, "theme_set"), stopped)

    def test_differences_notices_a_wrong_row(self):
        self.sql("UPDATE command SET name = 'Wrong' WHERE name = 'Open'")
        with closing(store.connect(self.path)) as db:
            wrong = store.differences(db, [APP, OTHER], {LIB: {OPEN, CLOSE}},
                                      [(BROKEN, "file is missing")])
        self.assertEqual(wrong, {"program": 0, "library": 0, "command": 2})

    def test_differences_notices_a_library_with_the_wrong_owner(self):
        """Who owns a library is saved too, so it is read back too: the kind of owner, and
        which program by its source and key."""
        mine = Program("HKCU", "app", "App", "1.0", "Me", "", False)    # the same key as APP
        found = [APP, OTHER, mine], {LIB: {OPEN, CLOSE}}, [(BROKEN, "file is missing")]
        to = ("UPDATE library SET program_id = (SELECT id FROM program WHERE {})"
              " WHERE guid = '{{A}}'")
        for wrong in (to.format("key = 'other'"), to.format("source = 'HKCU'"),
                      "UPDATE library SET owner = 'unknown', program_id = NULL WHERE guid = '{A}'",
                      "UPDATE library SET owner = 'windows' WHERE guid = '{B}'"):
            self.scan(*found)
            self.sql(wrong)
            with closing(store.connect(self.path)) as db:
                self.assertEqual(store.differences(db, *found)["library"], 2, wrong)


if __name__ == "__main__":
    unittest.main()
