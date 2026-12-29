"""Run:  python -m unittest discover tests

No test here opens Notepad or writes on the real Desktop.
"""
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from rex import approve, files, note, passed, sandbox, store, worker
from rex.capabilities import CAPABILITIES
from rex.files import NoAnswer

NOTE = {"name": "WHO ARE YOU.txt", "text": "WHO ARE YOU"}
REAL_FOLDER = files.known_folder


class Note(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.desktop = self.root / "Desktop"
        self.desktop.mkdir()
        self.file = self.desktop / NOTE["name"]
        self.steps, self.opened, self.shown = [], [], None
        store.connect(self.root / "rex.db").close()

        def open_in_notepad(notepad, path):
            self.opened.append((notepad, path, Path(path).read_bytes()))
            return "Notepad opened the file."
        for patch in (
                mock.patch.object(files, "known_folder", lambda name: str(self.desktop)
                                  if name == "Desktop" else REAL_FOLDER(name)),
                mock.patch.object(passed, "DATABASE", self.root / "rex.db"),
                mock.patch.object(note, "open_in_notepad", open_in_notepad)):
            patch.start()
            self.addCleanup(patch.stop)
        with closing(store.connect(self.root / "rex.db")) as db:
            passed.record(db, "desktop_note", passed.fingerprint(), None)

    def other_program_saves(self):
        """What another program could do: REX's own guard does not hold it back."""
        limits, sandbox._limits = sandbox._limits, None
        self.file.write_text("mine")
        sandbox._limits = limits

    def change(self, task=NOTE, yes=True, while_asking=None, after_yes=None):
        def ask(lines, tested, level):
            self.assertEqual(level, 2)     # the quick yes
            self.shown = lines
            if while_asking:
                while_asking()
            return yes

        def send(status, **fields):
            self.steps.append(status)
            if status == "approved" and after_yes:
                after_yes()
        with mock.patch.object(approve, "ask", ask):
            return worker.change(CAPABILITIES["desktop_note"], None, task, send)

    def test_one_code_saves_the_file_and_then_opens_notepad(self):
        result = self.change()
        self.assertEqual(self.file.read_bytes(), b"WHO ARE YOU")
        self.assertEqual((result["path"], result["bytes"], result["notepad"]),
                         (str(self.file), 11, "Notepad opened the file."))
        notepad = REAL_FOLDER("Windows") + "\\notepad.exe"
        self.assertEqual(self.opened, [(notepad, str(self.file), b"WHO ARE YOU")])
        text = "\n".join(self.shown)
        for part in ("exactly this text (11 bytes): WHO ARE YOU", f"File: {self.file}",
                     f"Then open this file in Notepad: {notepad}"):
            self.assertIn(part, text)

    def test_no_means_no_file_and_no_notepad(self):
        with self.assertRaisesRegex(NoAnswer, "changed nothing"):
            self.change(yes=False)
        self.assertEqual((list(self.desktop.iterdir()), self.opened), ([], []))

    def test_a_file_is_never_replaced(self):
        moments = {"before": {}, "while asking": {"while_asking": self.other_program_saves},
                   "after the code": {"after_yes": self.other_program_saves}}
        for moment, when in moments.items():
            with self.subTest(moment):
                self.file.unlink(missing_ok=True)
                if not when:
                    self.other_program_saves()
                with self.assertRaisesRegex(NoAnswer, "changed nothing") as caught:
                    self.change(**when)
                self.assertRegex(str(caught.exception), "already exists|appeared")
                self.assertEqual(self.file.read_text(), "mine")
                self.assertEqual(self.opened, [])

    def test_a_wrong_read_back_does_not_open_notepad(self):
        def wrong(path, mode):
            file = real(path, mode)
            if mode == "rb":
                file.read()     # the next read gives nothing
            return file
        real = open
        with mock.patch.object(note, "open", wrong, create=True):
            with self.assertRaisesRegex(worker.PartlyMade, "may be made.*what I wrote"):
                self.change()
        self.assertEqual(self.opened, [])

    def test_only_plain_txt_names(self):
        for name in ("..\\x.txt", "C:\\x.txt", "a/b.txt", "x.exe", ".txt", "x.txt:y.txt",
                     "CON.txt", "nul.txt", "x .txt", " x.txt", "x\n.txt", "x.txt ", "?.txt"):
            with self.subTest(name), self.assertRaises(NoAnswer):
                self.change({**NOTE, "name": name})
        self.assertIsNone(self.shown)

    def test_text_keeps_every_byte(self):
        text = "नमस्ते\n世界\r\n"
        self.assertEqual(self.change({"name": "x.txt", "text": text})["bytes"],
                         len(text.encode()))
        self.assertEqual((self.desktop / "x.txt").read_bytes(), text.encode())


class Notepad(unittest.TestCase):
    def open(self, windows, exit_code=None, error=None):
        process = mock.Mock(returncode=exit_code)
        process.poll.return_value = exit_code
        with mock.patch.object(note.subprocess, "Popen", return_value=process,
                               side_effect=error) as popen, \
             mock.patch.object(note, "_windows_showing", side_effect=windows), \
             mock.patch.object(note, "SECONDS", 0.3):
            answer = note.open_in_notepad(r"C:\W\notepad.exe", r"C:\D\a b.txt")
        self.assertEqual(popen.call_args.args, ([r"C:\W\notepad.exe", r"C:\D\a b.txt"],))
        self.assertNotIn("shell", popen.call_args.kwargs)
        return answer

    def test_says_whether_notepad_opened(self):
        self.assertIn("one of its windows now has", self.open([set(), set(), {5}]))
        self.assertIn("did not open", self.open([set()], error=OSError("no")))
        self.assertIn("exit code 1", self.open([set(), set()], exit_code=1))
        self.assertIn("did not see", self.open([set()] * 9, exit_code=0))
        self.assertIn("can't tell", self.open([{5}] * 9, exit_code=0))

    def test_which_titles_count(self):
        def showing(title, name="U.txt", kind="Notepad"):
            with mock.patch.multiple(
                    note.win32gui, EnumWindows=lambda check, extra: check(5, extra),
                    IsWindowVisible=lambda h: True, GetClassName=lambda h: kind,
                    GetWindowText=lambda h: title):
                return bool(note._windows_showing(name))
        for title in ("U.txt - Notepad", "U - Notepad", "*U.txt - Notepad"):
            self.assertTrue(showing(title), title)
        for title in ("Untitled - Notepad", "U.txt.bak - Notepad", "Notepad"):
            self.assertFalse(showing(title), title)
        self.assertFalse(showing("U.txt - Notepad", kind="Other"))


if __name__ == "__main__":
    unittest.main()
