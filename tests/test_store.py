"""Run:  python -m unittest discover tests"""
import tempfile
import unittest
from contextlib import closing
from dataclasses import replace
from pathlib import Path

from rex import store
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

    def test_differences_notices_a_wrong_row(self):
        self.sql("UPDATE command SET name = 'Wrong' WHERE name = 'Open'")
        with closing(store.connect(self.path)) as db:
            wrong = store.differences(db, [APP, OTHER], {LIB: {OPEN, CLOSE}},
                                      [(BROKEN, "file is missing")])
        self.assertEqual(wrong, {"program": 0, "library": 0, "command": 2})


if __name__ == "__main__":
    unittest.main()
