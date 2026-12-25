"""Run:  python -m unittest discover tests      Uses throwaway folders only."""
import _winapi
import os
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from io import StringIO
from pathlib import Path
from unittest import mock

from rex import space, store, worker
from rex.discover import Program


class Space(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.base = Path(temp.name).resolve()
        self.db = self.base / "rex.db"
        self.root = self.base / "drive"
        #   big/deep/one.bin 5000    big/linked.bin 700 = small/linked.bin (two folders)
        #   small/a.bin 100          small/twin.bin 40 = small/sub/twin.bin (one folder)
        #   away/out.bin 60 = a name outside the drive folder
        for name, size in {"big/deep/one.bin": 5000, "big/linked.bin": 700, "small/a.bin": 100,
                           "small/twin.bin": 40, "small/sub/x.bin": 1, "away/out.bin": 60}.items():
            path = self.root / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"x" * size)
        os.link(self.root / "big/linked.bin", self.root / "small/linked.bin")
        os.link(self.root / "small/twin.bin", self.root / "small/sub/twin.bin")
        os.link(self.root / "away/out.bin", self.base / "outside.bin")
        _winapi.CreateJunction(str(self.root / "big"), str(self.root / "junction"))
        with closing(store.connect(self.db)) as db:
            store.save(db, [Program("HKLM", "s", "Small App", "1", "", str(self.root / "small"),
                                    False)], {}, [])

    def ask(self, folder=None):
        *_, last = worker.statuses(worker.start(
            "largest_items", {"folder": str(folder or self.root)}, self.db))
        self.assertIn(last["status"], ("done", "no_answer"), last)
        return last.get("result") or last["reason"]

    def test_sizes_and_what_is_shared(self):
        r = self.ask()
        self.assertEqual([(Path(f["path"]).name, f["bytes"], f["shared"], f["files"])
                          for f in r["folders"]],
                         [("big", 5700, 700, 2), ("small", 841, 700, 4), ("away", 60, 60, 1)])
        # Each file counts once in the total. Only out.bin has a name outside the drive folder.
        self.assertEqual((r["total"]["bytes"], r["total"]["shared"], r["total"]["files"]),
                         (5901, 60, 6))
        self.assertEqual(r["names"], 8)
        self.assertEqual([Path(f["path"]).name for f in r["inside"]], ["deep"])
        self.assertIsNone(r["used"])

    def test_biggest_files_and_programs(self):
        r = self.ask()
        self.assertEqual([(f["bytes"], f["names"]) for f in r["files"][:3]],
                         [(5000, 1), (700, 2), (100, 1)])
        self.assertEqual([(p["names"], p["bytes"]) for p in r["programs"]], [(["Small App"], 841)])
        # The same when the folder you ask about is the program's own folder.
        self.assertEqual([p["names"] for p in self.ask(self.root / "small")["programs"]],
                         [["Small App"]])

    def test_deleting_lowers_the_count_by_what_it_said(self):
        # This compares two counts by REX. It does not measure Windows' free space.
        before = self.ask()
        small = next(f for f in before["folders"] if f["path"].endswith("small"))
        for path in sorted((self.root / "small").rglob("*"), reverse=True):
            path.unlink() if path.is_file() else path.rmdir()
        freed = before["total"]["bytes"] - self.ask()["total"]["bytes"]
        self.assertEqual(freed, small["bytes"] - small["shared"])

    def test_sparse_file_counts_the_space_it_uses(self):
        path = self.root / "sparse.bin"
        path.write_bytes(b"")
        subprocess.run(["fsutil", "sparse", "setflag", str(path)], check=True, capture_output=True)
        with open(path, "r+b") as f:
            # Not truncate(): Python fills the file with zeros, which reach the disk later.
            f.seek(50 * 2**20 - 1)
            f.write(b"x")
            f.flush()
            os.fsync(f.fileno())
        self.assertEqual(os.path.getsize(path), 50 * 2**20)
        self.assertLess(self.ask()["total"]["bytes"], 2**20)

    def test_compressed_program_that_windows_does_not_mark(self):
        path = self.root / "program.bin"
        path.write_bytes(b"x" * 5_000_000)
        subprocess.run(["compact", "/c", "/exe:xpress4k", str(path)], check=True,
                       capture_output=True)
        self.assertFalse(os.stat(path).st_file_attributes & 0x800)
        self.assertLess(self.ask()["total"]["bytes"], 2_000_000)

    def here(self, **patches):
        """Ask without a worker, so that Windows' answers can be replaced."""
        with closing(store.connect(self.db)) as db, mock.patch.multiple(space.os, **patches):
            return space.largest_items(db, {"folder": str(self.root)}, lambda **f: None)

    def test_folder_that_windows_does_not_list(self):
        real, blocked = os.listdir, "\\\\?\\" + str(self.root / "big")

        def listdir(path):
            if path == blocked:
                raise PermissionError(13, "Access is denied")
            return real(path)
        # "deep" is a known install folder, so REX opens it directly. "linked.bin" is missed.
        # "moved" is only a link to another folder, and "gone" was removed after the scan.
        _winapi.CreateJunction(str(self.root / "small"), str(self.root / "big/moved"))
        with closing(store.connect(self.db)) as db:
            store.save(db, [Program("Store", n, n, "1", "", str(self.root / "big" / n), False)
                            for n in ("deep", "moved", "gone")], {}, [])
        r = self.here(listdir=listdir)
        big = r["folders"][0]
        self.assertEqual((big["bytes"], big["missed"], r["total"]["missed"]), (5000, 1, 1))
        self.assertEqual({p["names"][0]: p["bytes"] for p in r["programs"]},
                         {"deep": 5000, "moved": 841})  # "moved" really lives in "small"
        self.assertEqual(r["programs_not_found"], 1)
        self.assertEqual(r["total"]["bytes"], 5901)
        self.assertEqual([f["missed"] for f in r["folders"][1:]], [0, 0])
        text = StringIO()
        with redirect_stdout(text):
            space.show(r)
        self.assertEqual(text.getvalue().count("at least"), 2)

    def test_file_that_does_not_say_how_many_names_it_has(self):
        real = os.lstat

        def lstat(path):
            info = real(path)
            if path.endswith("one.bin"):
                return mock.Mock(st_nlink=0, st_ino=0, st_size=5000, st_reparse_tag=0,
                                 st_file_attributes=0x20)
            return info
        r = self.here(lstat=lstat)
        big = r["folders"][0]
        self.assertEqual((big["bytes"], big["shared"], r["links_unknown"]), (5700, 5700, 1))
        text = StringIO()
        with redirect_stdout(text):
            space.show(r)
        self.assertIn("may free nothing", text.getvalue())

    def test_asked_through_a_link_and_install_paths_that_are_no_use(self):
        _winapi.CreateJunction(str(self.root), str(self.base / "link"))
        with closing(store.connect(self.db)) as db:
            store.save(db, [Program("HKLM", n, n, "1", "", path, False) for n, path in [
                ("good", str(self.root / "small")), ("drive only", str(self.root)[:2]),
                ("relative", "app")]], {}, [])
        r = self.ask(self.base / "link")
        self.assertEqual([p["names"] for p in r["programs"]], [["good"]])
        self.assertEqual(r["programs_not_found"], 0)

    def test_install_path_that_is_a_file(self):
        real, blocked = os.listdir, "\\\\?\\" + str(self.root / "big")

        def listdir(path):
            if path == blocked:
                raise PermissionError(13, "Access is denied")
            return real(path)
        with closing(store.connect(self.db)) as db:
            store.save(db, [Program("HKLM", "f", "f", "1", "",
                                    str(self.root / "big/linked.bin"), False)], {}, [])
        r = self.here(listdir=listdir)
        self.assertEqual((r["programs"], r["total"]["missed"]), ([], 1))

    def test_words_when_windows_counts_less_and_before_the_first_scan(self):
        with closing(store.connect(self.db)) as db, db:
            db.execute("DELETE FROM program")
        r = self.ask() | {"used": 1}
        text = StringIO()
        with redirect_stdout(text):
            space.show(r)
        self.assertIn("less than I counted", text.getvalue())
        self.assertNotIn("-", text.getvalue().split("Windows says")[1])
        self.assertIn("have not scanned", text.getvalue())
        self.assertNotIn("No program has registered", text.getvalue())

    def test_folder_that_does_not_exist(self):
        self.assertIn("can't open", self.ask(self.base / "gone"))
        self.assertIn("full path", self.ask("gone"))

    def test_no_write_anywhere(self):
        guard = Path(__file__).with_name("no_writes.py")
        env = {**os.environ, "PYTHONPATH": str(Path(space.__file__).resolve().parent.parent)}
        run = subprocess.run(
            [sys.executable, "-B", guard, "import sqlite3; from rex import space;"
             f"db = sqlite3.connect({self.db.as_uri() + '?mode=ro'!r}, uri=True)",
             f"r = space.largest_items(db, {{'folder': {str(self.root)!r}}}, lambda **f: None);"
             "assert r['total']['bytes'] == 5901"], env=env, capture_output=True, text=True)
        self.assertEqual(run.returncode, 0, run.stderr)


if __name__ == "__main__":
    unittest.main()
