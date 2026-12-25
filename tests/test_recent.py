"""Run:  python -m unittest discover tests

Everything here is a sandbox: a made-up Recent folder and throwaway files. Your real
Recent list and Windows Search are not read.
"""
import os
import subprocess
import sys
import tempfile
import unittest
from datetime import date, datetime
from pathlib import Path
from unittest import mock

from win32com.client import Dispatch

from rex import files, recent, store, worker

WEEK = {"first_day": "2026-12-14", "last_day": "2026-12-20"}


class Period(unittest.TestCase):
    def test_last_week_is_the_monday_to_sunday_before_this_week(self):
        for today in (date(2026, 12, 21), date(2026, 12, 25), date(2026, 12, 27)):
            self.assertEqual(recent.period("last-week", today),
                             (date(2026, 12, 14), date(2026, 12, 20)))
        self.assertEqual(recent.period("last-7-days", date(2026, 12, 25)),
                         (date(2026, 12, 19), date(2026, 12, 25)))


class Recent(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.links, self.work = self.root / "Recent", self.root / "work"
        self.links.mkdir()
        self.work.mkdir()
        self.db = self.root / "rex.db"
        store.connect(self.db).close()
        patch = mock.patch.dict(os.environ, {recent.SANDBOX: str(self.links)})
        patch.start()
        self.addCleanup(patch.stop)

    def file(self, name, changed="2020-01-01 12:00"):
        path = self.work / name
        path.parent.mkdir(exist_ok=True)
        path.write_text("x")
        self.set_time(path, changed)
        return str(path)

    def set_time(self, path, when):
        os.utime(path, (datetime.fromisoformat(when).timestamp(),) * 2)

    def opened(self, target, when):
        link = self.links / (Path(target).name + ".lnk")
        shortcut = Dispatch("WScript.Shell").CreateShortcut(str(link))
        shortcut.TargetPath = str(target)
        shortcut.Save()
        self.set_time(link, when)

    def ask(self, capability="recent_files", **task):
        *_, last = worker.statuses(worker.start(capability, WEEK | task, self.db))
        self.assertIn(last["status"], ("done", "no_answer"), last)
        return last.get("result") or last["reason"]

    def test_opened_files_inside_the_week_newest_first(self):
        for name, when in [("before.txt", "2026-12-13 23:59"), ("first.txt", "2026-12-14 00:00"),
                           ("last.txt", "2026-12-20 23:59"), ("after.txt", "2026-12-21 00:00")]:
            self.opened(self.file(name), when)
        result = self.ask()
        self.assertEqual([(Path(f["path"]).name, f["opened"]) for f in result["files"]],
                         [("last.txt", "2026-12-20 23:59"), ("first.txt", "2026-12-14 00:00")])

    def test_missing_files_folders_and_network_paths_are_left_out_and_counted(self):
        gone = self.file("gone.txt")
        self.opened(gone, "2026-12-15 10:00")
        os.remove(gone)
        self.opened(self.work, "2026-12-15 10:00")
        with mock.patch.object(recent, "opened_files", return_value=[
                *recent.opened_files(self.links),
                ("\\\\server\\share\\a.txt", datetime(2026, 12, 15))]):
            result = recent.recent_files(None, WEEK, None)
        self.assertEqual(result["total"], 0)
        self.assertEqual(result["skipped"], {"no longer there": 1, "folder": 1,
                                             "on a network, not checked": 1})

    def test_windows_search_results_are_checked_against_the_file(self):
        right, older = self.file("right.txt", "2026-12-16 09:00"), self.file("older.txt")
        later = self.file("later.txt", "2026-12-24 09:00")
        self.opened(right, "2026-12-17 09:00")
        with mock.patch.dict(os.environ), \
             mock.patch.object(recent, "opened_files",
                               return_value=list(recent.opened_files(self.links))), \
             mock.patch.object(recent, "indexed_files", 
                               return_value=[right.upper(), older, later]):
            del os.environ[recent.SANDBOX]
            result = recent.recent_files(None, WEEK, None)
        self.assertEqual(result["files"], [{"path": right, "opened": "2026-12-17 09:00",
                                            "changed": "2026-12-16 09:00"}])
        self.assertEqual(result["skipped"], {"changed again since": 1, "now has an older date": 1})

    def test_search_a_folder(self):
        self.file("yes.txt", "2026-12-18 08:30")
        self.file("no.txt", "2026-12-22 08:30")
        os.link(self.work / "yes.txt", self.work / "zz same file.txt")
        self.file("node_modules/made by a program.js", "2026-12-18 08:30")
        result = self.ask("changed_files", folder=str(self.work))
        self.assertEqual([f["changed"] for f in result["files"]], ["2026-12-18 08:30"])
        self.assertEqual(result["searched"], str(self.work))
        self.assertEqual(result["skipped"], {"folders that programs fill": 1})

    def test_bad_dates(self):
        self.assertIn("year-month-day", self.ask(first_day="last week"))
        self.assertIn("before", self.ask(first_day="2026-12-30"))

    def test_saves_nothing(self):
        self.opened(self.file("private.txt"), "2026-12-15 10:00")
        def everything():
            return {p: (p.stat().st_mtime, p.read_bytes()) for p in self.root.rglob("*")
                    if p.is_file()}
        before = everything()
        self.assertEqual(self.ask()["total"], 1)
        self.assertEqual(self.ask("changed_files", folder=str(self.work))["total"], 0)
        self.assertEqual(everything(), before)


    def test_no_write_anywhere(self):
        self.opened(self.file("private.txt"), "2026-12-15 10:00")
        self.file("changed.txt", "2026-12-15 10:00")
        ask = (f"r = recent.recent_files(None, {WEEK}, None);"
               f"c = recent.changed_files(None, {WEEK | {'folder': str(self.work)}}, lambda **f: None);"
               "assert (r['total'], c['total']) == (1, 1)")
        guard = Path(__file__).with_name("no_writes.py")
        env = {**os.environ, "PYTHONPATH": str(Path(recent.__file__).resolve().parent.parent)}
        outside = self.root / "outside.txt"
        for code, works in [(ask, True), (f"{ask}; open({str(outside)!r}, 'a')", False)]:
            run = subprocess.run([sys.executable, "-B", guard, "from rex import recent", code],
                                 env=env, capture_output=True, text=True)
            self.assertEqual(run.returncode == 0, works, run.stderr)
        self.assertFalse(outside.exists())


class FullPath(unittest.TestCase):
    def test_a_bare_drive_letter_means_the_whole_drive(self):
        for typed in ("d:", "D:", ' "D:" ', "D:\\"):
            self.assertEqual(files.full_path(typed), "D:\\")
        self.assertEqual(files.full_path("D:\\a\\..\\b"), "D:\\b")


if __name__ == "__main__":
    unittest.main()
