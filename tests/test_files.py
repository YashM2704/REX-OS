"""Run:  python -m unittest discover tests

These start real worker processes on throwaway files.
"""
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

from rex import store, worker

PYTHON = '''
import os, json as j
from .near import thing
class A:
    """class NotReal: await nothing"""
    async def go(self):
        await x()  # await y()
        class Inner: pass
def f(): return "await z"
'''
JAVASCRIPT = r'''
import fs from "node:fs"; import "./side.js";
const p = require('path'); // require("no") class No {}
/* await no; class No {} */
class A extends B { async go() { await x(); } }
const C = class { m() { return /["'`] class Q {/.test("class No { await q }"); } };
function f<T>(a) { return `await no ${await y()}`; }
const s = "from" || t === "nope";
for await (const z of y) {}
const o = { class: 1, await: 2 }; o.await; o.class;
'''


class Files(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.db = self.root / "rex.db"
        store.connect(self.db).close()
        self.code = self.root / "code"
        self.code.mkdir()

    def file(self, name, text):
        path = self.code / name
        path.write_bytes(text.encode() if isinstance(text, str) else text)
        return str(path)

    def ask(self, capability, path):
        first, *_, last = worker.statuses(worker.start(capability, {"path": str(path)}, self.db))
        self.assertIn(last["status"], ("done", "no_answer"), last)
        return last.get("result") or last["reason"]

    def test_size_of_a_file_and_a_folder(self):
        one = self.file("नमस्ते one.txt", b"x" * 700)
        self.file("two.bin", b"x" * 34)
        self.assertEqual(self.ask("path_size", one)["bytes"], 700)
        self.assertEqual(self.ask("path_size", self.code)["bytes"], 734)

    def test_language(self):
        one = self.file("a.PY", b"x" * 10)
        self.file("b.js", b"x" * 30)
        self.file("c.xyz", b"x")
        self.assertEqual(list(self.ask("path_language", one)["languages"]), ["Python"])
        result = self.ask("path_language", self.code)
        self.assertEqual(result["languages"], {"JavaScript": {"bytes": 30, "files": 1},
                                               "Python": {"bytes": 10, "files": 1}})
        self.assertEqual(result["other_files"], 1)
        self.assertIn("no source code", self.ask("path_language", self.file("d.exe", b"MZ")))

    def test_python_structure(self):
        r = self.ask("file_structure", self.file("a.py", PYTHON))
        self.assertEqual((r["classes"], r["functions"], r["modules"], r["awaits"], r["exact"]),
                         (["A", "Inner"], ["go", "f"], [".near", "json", "os"], 1, True))

    def test_javascript_structure(self):
        r = self.ask("file_structure", self.file("a.js", JAVASCRIPT))
        self.assertEqual((r["classes"], r["functions"], r["modules"], r["awaits"], r["exact"]),
                         (["A", "(no name)"], ["f"], ["./side.js", "node:fs", "path"], 3, False))

    def test_says_when_it_cannot_answer(self):
        self.assertIn("not valid Python", self.ask("file_structure", self.file("b.py", "def (")))
        self.assertIn("only read", self.ask("file_structure", self.file("a.rs", "fn main(){}")))
        self.assertIn("folder", self.ask("file_structure", self.code))
        self.assertIn("nothing at", self.ask("path_size", self.root / "gone.txt"))
        self.assertIn("full path", self.ask("path_size", "a.py"))

    def test_saves_nothing(self):
        path = self.file("private.py", PYTHON)
        before = {p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}
        for capability in ("path_size", "path_language", "file_structure"):
            self.ask(capability, path)
        self.assertEqual({p: p.read_bytes() for p in self.root.rglob("*") if p.is_file()}, before)


if __name__ == "__main__":
    unittest.main()
