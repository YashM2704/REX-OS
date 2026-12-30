"""Run:  python -m unittest discover tests

The Office tests start Word, Excel and PowerPoint. They are skipped unless you set
REX_DESKTOP_TESTS=1, and skipped for any of the three that is already running.
"""
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest import mock

import win32gui
from win32com.client import DispatchEx

from rex import refer
from rex.look import ExplorerTab, Window
from rex.refer import Answer, Ask, this_file

sys.path.insert(0, str(Path(__file__).parent))
import desktop  # noqa: E402

TERMINAL = Window(1, "Command Prompt", 1, "C:\\Windows\\cmd.exe")
EXPLORER = Window(10, "Folder - File Explorer", 1, "C:\\Windows\\explorer.exe")
WORD = Window(2, "secret.docx - Word", 1, "C:\\Office\\WINWORD.EXE")


class ThisFile(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.folder = Path(temp.name).resolve()
        self.a, self.b = str(self.folder / "a.txt"), str(self.folder / "b.txt")
        for path in (self.a, self.b):
            Path(path).write_text("x")

    def tab(self, *selected, hwnd=10, showing=True):
        return ExplorerTab(hwnd, str(self.folder), selected, showing)

    def asks(self, result, *options):
        self.assertIsInstance(result, Ask)
        self.assertEqual(result.options, options)

    def test_one_selected_file_is_the_answer(self):
        for focused in (EXPLORER, TERMINAL, None):
            self.assertEqual(this_file(focused, [self.tab(self.a)]),
                             Answer(self.a, "the File Explorer selection"))

    def test_two_windows_with_a_selection(self):
        tabs = [self.tab(self.b, hwnd=20), self.tab(self.a, hwnd=10)]
        self.asks(this_file(TERMINAL, tabs), self.b, self.a)
        self.asks(this_file(None, tabs), self.b, self.a)
        self.assertEqual(this_file(EXPLORER, tabs).path, self.a)  # the focused one wins
        several = [self.tab(self.b, hwnd=20), self.tab(self.a, self.b, hwnd=10)]
        self.asks(this_file(EXPLORER, several), self.a, self.b)

    def test_hidden_tab_never_counts(self):
        hidden = self.tab(self.b, showing=False)
        self.asks(this_file(EXPLORER, [hidden]))
        self.assertEqual(this_file(EXPLORER, [hidden, self.tab(self.a)]).path, self.a)

    def test_several_items_selected_asks_which(self):
        self.asks(this_file(EXPLORER, [self.tab(self.a, self.b)]), self.a, self.b)

    def test_name_in_a_title_is_never_the_answer(self):
        editor = Window(3, "● a.txt - Notes - Editor", 1, "C:\\editor.exe")
        result = this_file(editor, [])
        self.asks(result)
        self.assertIn("a.txt", result.question)
        # The title names another file than the selection, so REX must not pick one.
        self.asks(this_file(editor, [self.tab(self.b)]), self.b)
        # The selection gives the full path and the title agrees with it.
        self.assertEqual(this_file(editor, [self.tab(self.a)]).path, self.a)

    def test_focused_explorer_window_without_a_selection_asks(self):
        self.asks(this_file(EXPLORER, [self.tab(), self.tab(self.a, hwnd=20)]), self.a)

    def test_minimised_window_folder_and_missing_file_ask(self):
        with mock.patch.object(win32gui, "IsIconic", return_value=True):
            self.asks(this_file(TERMINAL, [self.tab(self.a)]), self.a)
        self.asks(this_file(EXPLORER, [self.tab(str(self.folder))]), str(self.folder))
        self.asks(this_file(EXPLORER, [self.tab(str(self.folder / "gone.txt"))]))

    def test_office_answers_only_with_a_real_full_path(self):
        tabs = [self.tab(self.b)]
        self.assertEqual(this_file(WORD, tabs, lambda w: self.a).path, self.a)
        for reply in ("", "Document1", "https://example.com/a.docx", str(self.folder / "no.docx")):
            self.asks(this_file(WORD, tabs, lambda w: reply))  # and never the Explorer file


@unittest.skipUnless(desktop.ON, "starts Office")
class RealOffice(unittest.TestCase):
    def check(self, exe, prog_id, create, hwnd_of, file_name):
        running = subprocess.run(["tasklist", "/FI", f"IMAGENAME eq {exe}"],
                                 capture_output=True, text=True).stdout
        if exe.lower() in running.lower():
            self.skipTest(f"{exe} is already running")
        with tempfile.TemporaryDirectory() as temp:
            path = str(Path(temp).resolve() / file_name)
            app = DispatchEx(prog_id)
            try:
                document = create(app)
                window = Window(hwnd_of(app), "", 0, f"C:\\{exe}")
                unsaved = this_file(window, [])
                document.SaveAs(path)
                saved = this_file(window, [])
                document.Close()
            finally:
                app.Quit()
                del app
        self.assertIsInstance(unsaved, Ask)
        self.assertIn("Save it first", unsaved.question)
        self.assertEqual(saved, Answer(path, "the program in the focused window"))

    def test_word(self):
        self.check("WINWORD.EXE", "Word.Application", lambda app: app.Documents.Add(),
                   lambda app: app.ActiveWindow.Hwnd, "test.docx")

    def test_excel(self):
        self.check("EXCEL.EXE", "Excel.Application", lambda app: app.Workbooks.Add(),
                   lambda app: app.Hwnd, "test.xlsx")

    def test_powerpoint(self):
        self.check("POWERPNT.EXE", "PowerPoint.Application",
                   lambda app: app.Presentations.Add(),
                   lambda app: win32gui.FindWindow("PPTFrameClass", None), "test.pptx")


if __name__ == "__main__":
    unittest.main()
