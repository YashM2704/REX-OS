"""Run:  python -m unittest discover tests

The box is made, but never shown. No test reads your real foreground window, your Explorer
selection or your keys, and none uses the real shortcut. The worker is a stand-in, except in
the "nothing saved" test, where a real worker looks for a file that does not exist.
"""
import ast
import os
import secrets
import sys
import tempfile
import threading
import time
import tkinter as tk
import unittest
from pathlib import Path
from unittest import mock

import win32con
import win32gui

from rex import approve, files, front, refer, router, store, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
from test_router import Look  # noqa: E402
from typed_requests import CLEAR, NO_JOB, UNSURE  # noqa: E402

ROOT = Path(__file__).resolve().parent.parent
TEST_SHORTCUT = ("Ctrl+Alt+Shift+F23",
                 win32con.MOD_CONTROL | win32con.MOD_ALT | win32con.MOD_SHIFT, win32con.VK_F23)


class Process:
    """A stand-in worker. The test decides what it says and when."""
    pid = 0

    def __init__(self):
        self.killed, self.says, self.go = False, [], threading.Event()

    def poll(self):
        return 1 if self.killed else None

    def kill(self):
        self.killed = True
        self.go.set()


def statuses(process):
    process.go.wait(10)
    yield from process.says


class Boxed(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = tk.Tk()
        self.addCleanup(self.end)
        self.root.withdraw()
        self.shown = False
        self.started = []

        def show():
            self.shown = True
        for patch in (mock.patch.object(store, "DATABASE", Path(temp.name) / "rex.db"),
                      mock.patch.object(self.root, "deiconify", show),
                      mock.patch.object(self.root, "lift", lambda: None),
                      mock.patch.object(self.root, "focus_force", lambda: None),
                      mock.patch.object(self.root, "winfo_viewable", lambda: self.shown),
                      mock.patch.object(win32gui, "GetForegroundWindow", lambda: self.in_front),
                      mock.patch.object(win32gui, "GetClassName", lambda hwnd: "x"),
                      mock.patch.object(front.look, "window",
                                        side_effect=AssertionError("read a real window")),
                      mock.patch.object(front.look, "explorer_tabs",
                                        side_effect=AssertionError("read Explorer")),
                      mock.patch.object(front._user32, "AllowSetForegroundWindow", create=True)):
            patch.start()
            self.addCleanup(patch.stop)
        self.in_front, self.looks = 5, []

        def make_look(hwnd):
            self.looks.append(hwnd)
            return Look()
        self.box = front.Box(self.root, self.start, make_look)
        self.box.open(5)

    def end(self):
        if self.alive():
            self.root.update_idletasks()
            if self.box.timer:
                self.root.after_cancel(self.box.timer)
            self.root.destroy()

    def alive(self):
        try:
            return self.root.winfo_exists()
        except tk.TclError:
            return False

    def start(self, name, job_input, database):
        self.started.append((name, job_input))
        self.process = Process()
        self.addCleanup(self.process.go.set)    # so its thread ends with the test
        return self.process

    def type(self, text):
        self.box.entry.insert("1.0", text)

    def send(self, text):
        self.box.entry.delete("1.0", "end")
        self.type(text)
        self.box.submit()

    def answer(self, *says):
        """The stand-in worker says this and ends."""
        with mock.patch.object(worker, "statuses", statuses):
            self.process.says = says
            self.process.go.set()
            for thread in threading.enumerate():
                if thread.name.endswith("(_read)"):
                    thread.join(10)
        while not self.box.events.empty():
            number, status = self.box.events.get()
            if number == self.box.number:
                self.box.status(status)

    def output(self):
        return self.box.output.get("1.0", "end-1c")

    def words(self):
        return self.box.entry.get("1.0", "end-1c")


class InTheBox(Boxed):
    def setUp(self):
        patch = mock.patch.object(worker, "statuses", statuses)
        patch.start()
        self.addCleanup(patch.stop)
        super().setUp()

    def test_a_clear_request_starts_one_job(self):
        self.send("is bluetooth on")
        self.assertEqual(self.started, [("bluetooth_state", {})])
        self.assertIn("I understood: Say whether Bluetooth is on", self.output())
        self.answer({"status": "started"}, {"status": "done", "result": {"state": "Off"}})
        self.assertIn("Bluetooth: Off", self.output())
        self.send("is dark mode on")            # the box is free again
        self.assertEqual(len(self.started), 2)

    def test_what_starts_nothing(self):
        for text in (*UNSURE, *NO_JOB, *(f"dont {text}" for text in CLEAR)):
            self.send(text)
            self.assertTrue(self.output(), text)
        self.assertEqual(self.started, [])

    def test_a_guess_starts_only_when_you_press_it(self):
        self.send("turn on bluetooth tomorrow")
        self.box.submit()                       # Enter again is not an answer
        self.assertEqual(self.started, [])
        button, = self.box.buttons.winfo_children()
        self.assertEqual(button["text"], "Turn Bluetooth on")
        button.invoke()
        self.assertEqual(self.started, [("bluetooth_set", {"state": "on"})])
        self.assertEqual(self.box.buttons.winfo_children(), [])

    def test_many_choices_fit_on_the_screen(self):
        jobs = tuple(router.Job("path_size", {"path": str(i)}, str(i)) for i in range(300))
        with mock.patch.object(router, "route", return_value=router.Guess("Which one?", jobs)):
            self.send("how big is this file")
        self.assertEqual(len(self.box.buttons.winfo_children()), 8)
        self.assertIn("292 more", self.output())

    def test_words_typed_during_a_change_are_never_a_yes(self):
        self.send("turn on bluetooth")
        self.box.status({"status": "waiting", "lines": ["x"]})
        self.assertIn("Only the code that you type there is a yes", self.output())
        self.type("KXQM\n")                     # the box takes no keys now
        self.box.submit()
        self.assertEqual(self.words(), "turn on bluetooth")
        self.assertEqual(len(self.started), 1)

    def test_the_box_stays_open_until_a_change_has_ended(self):
        self.send("update epic")
        self.box.stop()
        self.assertTrue(self.alive())
        self.assertFalse(self.process.killed)
        self.assertIn("still waiting or running", self.output())
        self.answer({"status": "no_answer", "reason": "You pressed Esc, so I changed nothing"})
        self.assertIn("You pressed Esc", self.output())
        stopped = []
        self.box.on_stop = lambda: stopped.append(1)
        self.box.stop()
        self.assertEqual((stopped, self.alive()), ([1], False))

    def test_closing_drops_the_words_and_stops_a_reading_job(self):
        self.send("what takes the most space on D:")
        self.box.close()
        self.assertTrue(self.process.killed)
        self.assertEqual((self.words(), self.output(), self.box.last_window, self.box.job),
                         ("", "", 0, None))
        self.answer({"status": "done", "result": {}})   # too late, so it is not shown
        self.assertEqual(self.output(), "")
        self.box.open(5)
        self.send("is bluetooth on")
        self.assertEqual(len(self.started), 2)

    def test_the_last_window_you_were_in_counts(self):
        self.send("yes")
        # You click a window, then the taskbar, then the box.
        with mock.patch.object(win32gui, "GetClassName",
                               lambda hwnd: "Shell_TrayWnd" if hwnd == 7 else "x"):
            for self.in_front in (6, 7, self.box._own_window()):
                self.box.poll()
                self.root.after_cancel(self.box.timer)
        self.send("yes")
        self.assertEqual(self.looks, [5, 6])

    def test_the_box_says_if_a_folder_holds_other_programs(self):
        text = front.result_text("program_size", {
            "name": "A", "folder": "C:\\x", "bytes": 1, "files": 1, "unreadable": 0,
            "shared_with": ["B"]})
        self.assertIn("also holds B", text)

    def test_an_error_does_not_show_your_words_or_lock_the_box(self):
        self.send("is bluetooth on")
        self.process.says = [{"status": "done", "result": {}}]
        self.process.go.set()
        self.root.after(1, self.box.poll)
        end = time.monotonic() + 5
        while "went wrong" not in self.output() and time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.assertIn("Something went wrong inside REX: KeyError", self.output())
        self.assertEqual(self.box.entry["state"], "normal")
        self.assertIsNone(self.box.job)

    def test_after_an_error_a_reading_job_is_stopped_and_not_heard_again(self):
        self.send("is bluetooth on")
        process, number = self.process, self.box.number
        self.box.error(ValueError, ValueError(), None)
        self.assertTrue(process.killed)
        self.assertNotEqual(self.box.number, number)    # its last words are not shown
        self.assertIsNone(self.box.job)
        self.assertIn("Something went wrong inside REX: ValueError", self.output())

    def test_every_job_has_a_text_for_its_answer(self):
        self.assertEqual(set(front.SHOW), set(CAPABILITIES))
        text = front.result_text("theme_set", {"old": {"apps": "dark", "windows": "dark"},
                                               "new": {"apps": "light", "windows": "light"}})
        back = text.splitlines()[-1].strip()
        self.assertEqual(router.route(back, Look()).input, {"apps": "dark", "windows": "dark"})
        text = front.result_text("bluetooth_set", {"old": "Off", "new": "On"})
        back = text.splitlines()[-1].strip()
        self.assertEqual(router.route(back, Look()).input, {"state": "off"})


class ApprovalOpens(unittest.TestCase):
    def test_keys_meant_for_the_box_do_not_count_as_the_code(self):
        """The approval window's own code, with a made-up clock and keyboard. You are typing in
        the box, and the approval window comes to the front in the middle of that."""
        clock, keyboard, front_window, box, window = [100.0], 7, [1], 1, 5
        code = "KQZM"
        with mock.patch.object(approve.time, "monotonic", lambda: clock[0]), \
                mock.patch.object(approve, "keyboards", lambda: {keyboard}), \
                mock.patch.multiple(win32gui, GetForegroundWindow=lambda: front_window[0],
                                    InvalidateRect=lambda *a: None):
            asks = approve._Window(("x",), True)
            asks.hwnd, asks.typed, asks.in_full_view = window, approve.Typed(code), lambda: True

            def press(keys, wait, ways=(True, False)):
                for key in keys:
                    clock[0] += wait
                    for down in ways:
                        with mock.patch.object(approve, "read_key", lambda _: (keyboard, key, down)):
                            asks._input(window, 0)
            keys = [ord(letter) for letter in code]
            press([*keys, win32con.VK_RETURN], 0.2)     # while the box is in front
            self.assertEqual((asks.typed.text, asks.typed.answer), ("", None))
            press(keys[:1], 0.1, ways=(True,))          # held down while the window opens
            front_window[0] = window
            asks.message(window, win32con.WM_ACTIVATE, 1, 0)
            press(keys[:1], 0.1, ways=(True,) * 5 + (False,))
            press([*keys, win32con.VK_RETURN] * 3, 0.2)     # and the typing goes on
            self.assertEqual((asks.typed.text, asks.typed.answer), ("", None))
            self.assertEqual(asks.note, approve.TOO_SOON)
            press([*keys, win32con.VK_RETURN], 1.1)     # after a pause, the code counts
            self.assertIs(asks.typed.answer, True)


class NothingSaved(Boxed):
    def test_your_words_are_not_on_the_disk(self):
        begin = time.time() - 2
        word = "zq" + secrets.token_hex(8)              # new, so no older file can hold it
        real, processes = worker.start, []

        def start(name, job_input, database):
            self.assertEqual(name, "path_size")         # it only reads
            processes.append(real(name, job_input, database))
            return processes[-1]
        self.box.start = start
        for text in (word, f"turn on bluetooth {word}", f"how big is {word}",
                     f"write {word} in a.txt", f"dont {word}", rf"how big is C:\{word}"):
            self.send(text)
        self.root.after(1, self.box.poll)
        end = time.monotonic() + 20
        while self.box.job and time.monotonic() < end:
            self.root.update()
            time.sleep(0.01)
        self.assertEqual(len(processes), 1)
        self.assertIn(f"C:\\{word}", self.output())

        folders = [ROOT, Path(files.known_folder("LocalAppData")) / "REX",
                   Path(tempfile.gettempdir())]
        self.assertEqual(self.search(folders, word, begin), [], "while the box is open")
        self.box.close()
        self.assertEqual(self.search(folders, word, begin), [], "after it closed")
        with tempfile.TemporaryDirectory() as made:     # and the search does find such a word
            for name, data in (("a.db", b"x" * 99 + word.encode()),
                               ("b.log", word.upper().encode("utf-16-le")), (word, b"")):
                Path(made, name).write_bytes(data)
            self.assertEqual(len(self.search(folders, word, begin)), 3)

    def search(self, folders, word, begin):
        """Every file name, and the contents of every file. In the temp folder, only of files
        changed since the test began."""
        found, looks = [], (word.encode(), word.encode("utf-16-le"))
        for folder in folders:
            for current, names, more in os.walk(folder):
                found += [os.path.join(current, n) for n in names if word in n.lower()]
                for name in more:
                    path = os.path.join(current, name)
                    try:
                        info = os.stat(path)
                        new = max(info.st_mtime, info.st_ctime) >= begin
                        data = (Path(path).read_bytes().lower()
                                if new or folder != folders[-1] else b"")
                    except OSError:     # gone already, or another program holds it
                        data = b""
                    if word in name.lower() or any(look in data for look in looks):
                        found.append(path)
        return found


class LookUps(unittest.TestCase):
    def this(self, answer, folder, only_folders=False):
        look = front.Look(5)
        with mock.patch.object(front.look, "window", return_value="the window") as window, \
                mock.patch.object(front.look, "explorer_tabs", return_value=[]), \
                mock.patch.object(refer, "this_file", return_value=answer):
            try:
                result = look.this(folder, only_folders)
            except router.Unsure as unsure:
                result = unsure.question, unsure.options
            look.found or self.fail()
        window.assert_called_once_with(5)       # the window from before the box opened
        return result

    def test_this_file_and_this_folder(self):
        folder = refer.Ask(refer.FOLDER_SELECTED, (r"C:\a",))
        other = refer.Ask("The selection is in a minimised window. Do you mean this one?",
                          (r"C:\a",))
        file = refer.Answer(r"C:\a.txt", "x")
        self.assertEqual(self.this(file, False), r"C:\a.txt")
        self.assertEqual(self.this(folder, True), r"C:\a")
        self.assertEqual(self.this(folder, False), (folder.question, folder.options))
        # "this folder" with a file selected: "how big", "which language" and "the classes"
        # can read the file, so REX asks about it.
        self.assertEqual(self.this(file, True),
                         ("A file is selected, not a folder. Do you mean this file?", (file.path,)))
        # A job that needs a folder: the folder that the file is in.
        self.assertEqual(self.this(file, True, True), (front.FILE_SELECTED, ("C:\\",)))
        several = refer.Ask("You have 2 items selected. Which one?", (r"C:\a\b.txt", r"C:\c"))
        with mock.patch.object(front, "_is_folder", lambda path: path in (r"C:\a", r"C:\c")):
            self.assertEqual(self.this(other, True, True), (other.question, other.options))
            self.assertEqual(self.this(several, True, True),
                             (several.question + front.IN_ITS_FOLDER, (r"C:\a", r"C:\c")))
            self.assertEqual(self.this(several, True), (several.question, several.options))
            self.assertEqual(self.this(several, False), (several.question, several.options))
        with mock.patch.object(front, "_is_folder", return_value=None):     # another computer
            self.assertEqual(self.this(several, True, True), (several.question, several.options))

    def test_a_path_on_another_computer_is_never_looked_at(self):
        """No drive is touched: the drive type and the look are stand-ins."""
        kinds = {"Z:\\": front.DRIVE_REMOTE, "Y:\\": front.DRIVE_UNKNOWN, "D:\\": 3}
        looked = []
        with mock.patch.object(front, "_drive_type", side_effect=kinds.get), \
                mock.patch.object(front.os.path, "exists", side_effect=looked.append):
            for path in (r"Z:\shared folder", r"Y:\x folder", r"\\server\share\x folder",
                         "//server/share/x folder"):
                self.assertIsNone(front.Look(5).exists(path), path)
            self.assertEqual(looked, [])
            front.Look(5).exists(r"D:\New folder")
        self.assertEqual(looked, [r"D:\New folder"])


class TheShortcut(unittest.TestCase):
    def test_it_is_given_back_and_only_one_can_have_it(self):
        pressed = []
        with mock.patch.object(front.win32gui, "GetForegroundWindow", lambda: 5):
            first = front.Shortcut(pressed.append, TEST_SHORTCUT)
            first.begin()
            try:
                with self.assertRaisesRegex(OSError, "Another program has the shortcut"):
                    front.Shortcut(pressed.append, TEST_SHORTCUT).begin()
                # What Windows sends when the keys are pressed. No key is pressed here.
                front._user32.PostThreadMessageW(first.native_id, win32con.WM_HOTKEY, 1, 0)
                end = time.monotonic() + 5
                while not pressed and time.monotonic() < end:
                    time.sleep(0.01)
            finally:
                first.stop()
        self.assertEqual(pressed, [5])
        again = front.Shortcut(pressed.append, TEST_SHORTCUT)
        again.begin()
        again.stop()
        self.assertFalse(again.is_alive())


class Rules(unittest.TestCase):
    def test_the_box_can_not_make_a_change_or_start_test_mode(self):
        for name in ("front.py", "router.py"):
            code = (ROOT / "rex" / name).read_text("utf-8")
            for word in ("sandbox", "probe", "passed", ".apply", "test_change", "save_size",
                         "logging", "open(\"", "winreg"):
                self.assertNotIn(word, code, name)
            # router.py lists "approve" as a word that is never a yes. So the test for it is
            # that no code imports or names the approval window, or the other words.
            names = set()
            for node in ast.walk(ast.parse(code)):
                if isinstance(node, ast.Name):
                    names.add(node.id)
                elif isinstance(node, ast.Attribute):
                    names.add(node.attr)
                elif isinstance(node, ast.alias):
                    names |= {node.name.split(".")[-1], node.asname}
                elif isinstance(node, ast.ImportFrom):
                    names.add((node.module or "").split(".")[-1])
            self.assertEqual({"approve", "sandbox", "probe", "passed", "test_change"} & names,
                             set(), name)


if __name__ == "__main__":
    unittest.main()
