"""Run:  python -m unittest discover tests

No test here runs winget, contacts the internet or installs anything. winget's answers are
made up, with the labels from Microsoft's own source code.
"""
import subprocess
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from rex import approve, passed, sandbox, store, update, winget, worker
from rex.capabilities import CAPABILITIES
from rex.files import NoAnswer

EPIC = update.PROGRAMS["epic"]
URL, SHA = "https://example.com/Epic-1.3.210.0.msi", "ab" * 32
SHOW = f"""\
   -\r   \\\r   |\r
  \u2588\u2588\u2588\u2588\u2592\u2592  1024 KB / 2.5 MB\r
Found Epic Games Launcher [EpicGames.EpicGamesLauncher]
Version: 1.3.210.0
Publisher: Epic Games, Inc.
Release Notes: Version: 9.9.9
Installer:
  Installer Type: wix
  Installer Url: {URL}
  Installer SHA256: {SHA.upper()}
"""
OLD = {"package": "1.3.128.0", "launcher": "20.1.3"}
NEW = {"package": "1.3.210.0", "launcher": "20.1.3"}


class Process:
    """A made-up winget process."""
    def __init__(self, output, code=0, slow=0):
        self.output, self.returncode, self.slow, self.killed = output, code, slow, False

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def communicate(self, timeout=None):
        if self.slow and not self.killed:
            self.slow -= 1
            raise subprocess.TimeoutExpired("winget", timeout)
        return self.output.encode(), None

    def wait(self, timeout=None):       # for an installer, which writes to a file
        self.file.write(self.communicate(timeout)[0])

    def kill(self):
        self.killed = True


class Update(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "rex.db"
        store.connect(self.database).close()
        self.windows, self.commands, self.messages = [], [], []
        self.now, self.running = dict(OLD), []
        self.show = lambda: Process(SHOW)
        self.upgrade = self.installs

        def start(command, name="winget", output=None, variables={}):
            self.commands.append(command)
            process = self.show() if command[1] == "show" else self.upgrade()
            process.file = output
            return process
        for patch in (mock.patch.object(passed, "DATABASE", self.database),
                      mock.patch.object(winget, "_start", start),
                      mock.patch.object(winget, "path", lambda: r"C:\W\winget.exe"),
                      mock.patch.object(update, "installed", lambda program: dict(self.now)),
                      mock.patch.object(update.win32ts, "WTSEnumerateProcesses", lambda: [
                          (1, 1, name, None) for name in self.running])):
            patch.start()
            self.addCleanup(patch.stop)

    def installs(self):
        self.now = dict(NEW)
        return Process("Successfully installed")

    def run_update(self, answers=(True, True), while_asking=lambda window: None):
        answers = iter(answers)

        def ask(lines, tested, level):
            self.assertEqual(level, 2)     # the quick yes, in each window
            self.windows.append("\n".join(lines))
            while_asking(len(self.windows))
            return next(answers)
        with mock.patch.object(approve, "ask", ask):
            return worker.change(CAPABILITIES["program_update"], None, {"program": "epic"},
                                 lambda status, **f: self.messages.append(f.get("message")))

    def verbs(self):
        return [command[1] for command in self.commands]

    def passed(self):
        with closing(store.connect(self.database)) as db:
            return passed.has_passed(db, "program_update")

    def test_two_windows_and_two_codes(self):
        result = self.run_update()
        self.assertEqual((result["old"], result["new"]), (OLD, NEW))
        self.assertEqual(self.verbs(), ["show", "show", "upgrade"])
        first, second = self.windows
        for part in ("installs nothing", "1.3.128.0", "20.1.3", "contacts the internet"):
            self.assertIn(part, first)
        for part in ("1.3.128.0 now, 1.3.210.0 after", "20.1.3 now", URL, SHA, "upgrade",
                     "may also replace the launcher itself", "may update itself again", "can't undo"):
            self.assertIn(part, second)
        self.assertTrue(self.passed())

    def test_commands(self):
        self.run_update()
        for command in self.commands:
            text = " ".join(command)
            self.assertIn("--id EpicGames.EpicGamesLauncher --exact --source winget", text)
            self.assertIn("--disable-interactivity", command)
            self.assertNotIn("--accept", text)
        self.assertNotIn("--version", self.commands[0])
        for command in self.commands[1:]:
            self.assertEqual(command[command.index("--version") + 1], "1.3.210.0")

    def test_a_no_at_either_window(self):
        for answers, verbs in (((False,), []), ((True, False), ["show"])):
            with self.subTest(answers):
                self.windows, self.commands = [], []
                with self.assertRaisesRegex(NoAnswer, "did not approve"):
                    self.run_update(answers)
                self.assertEqual(self.verbs(), verbs)
                with closing(store.connect(self.database)) as db:
                    self.assertIsNone(passed.saved(db, "program_update"))

    def test_epic_is_running(self):
        for start_at in (0, 1, 2):
            with self.subTest(start_at):
                self.windows, self.commands = [], []
                self.running = ["EpicGamesLauncher.exe"] if start_at == 0 else ["other.exe"]

                def epic_starts(window):
                    if window == start_at:
                        self.running = ["EpicWebHelper.exe"]
                with self.assertRaisesRegex(NoAnswer, "running. Please close it yourself"):
                    self.run_update(while_asking=epic_starts)
                self.assertNotIn("upgrade", self.verbs())

    def test_epic_starts_during_the_last_look_up(self):
        def show():
            if len(self.windows) == 2:
                self.running = ["EpicGamesLauncher.exe"]
            return Process(SHOW)
        self.show = show
        with self.assertRaisesRegex(NoAnswer, "is running"):
            self.run_update()
        self.assertEqual(self.verbs(), ["show", "show"])

    def test_the_same_version_written_shorter(self):
        self.show = lambda: Process(SHOW.replace("Version: 1.3.210.0", "Version: 1.3.210"))
        self.assertEqual(self.run_update()["new"], NEW)

    def test_a_launcher_that_is_gone(self):
        self.upgrade = lambda: self.now.update(NEW, launcher="not found") or Process("ok")
        with self.assertRaisesRegex(worker.PartlyMade, "itself is not found"):
            self.run_update()
        self.assertFalse(self.passed())
        self.now, self.commands = {**OLD, "launcher": "not found"}, []
        with self.assertRaisesRegex(NoAnswer, "could not check"):
            self.run_update()
        self.assertEqual(self.commands, [])

    def test_a_problem_before_the_second_code_leaves_the_saved_result_alone(self):
        row = ("program_update", "old code", 1, None, "2026-01-01 00:00:00")
        with closing(store.connect(self.database)) as db:
            passed.restore(db, "program_update", row)

        def broken(window):
            limits, sandbox._limits = sandbox._limits, None     # the test itself may look
            with closing(store.connect(self.database)) as db:
                self.assertEqual(passed.saved(db, "program_update"), row)
            sandbox._limits = limits
            if window == 2:
                raise ValueError("too long to show")
        with self.assertRaisesRegex(ValueError, "too long"):
            self.run_update(while_asking=broken)
        with closing(store.connect(self.database)) as db:
            self.assertEqual(passed.saved(db, "program_update"), row)

    def test_a_result_is_told_even_if_the_test_can_not_be_saved(self):
        with mock.patch.object(passed, "fingerprint", side_effect=["code", PermissionError()]):
            self.assertEqual(self.run_update()["new"], NEW)
        self.assertIn("did not save this", self.messages[-1])
        with closing(store.connect(self.database)) as db:   # and no false "it failed" either
            self.assertIsNone(passed.saved(db, "program_update"))

    def test_terms_are_shown_and_never_accepted(self):
        for code in winget.TERMS:
            for step in ("show", "upgrade"):
                with self.subTest(step, code=code):
                    self.windows, self.commands = [], []
                    terms = Process("Terms of Transaction: https://example.com/terms", code)
                    self.show = (lambda: terms) if step == "show" else (lambda: Process(SHOW))
                    self.upgrade = lambda: terms
                    with self.assertRaises(NoAnswer) as caught:
                        self.run_update()
                    text = str(caught.exception)
                    self.assertIn("https://example.com/terms", text)
                    self.assertIn(f"winget {step} --id EpicGames.EpicGamesLauncher", text)
                    self.assertNotIn("--accept", text)
                    self.assertNotIn("--disable-interactivity", text)
        self.show = lambda: Process(SHOW + "Agreements:\n  License: read me\n")
        with self.assertRaisesRegex(NoAnswer, "terms(.|\n)*read me(.|\n)*winget upgrade --id"):
            self.run_update()

    def test_an_answer_it_does_not_know(self):
        for text in ("", SHOW.replace("[EpicGames.EpicGamesLauncher]", "[Epic.Other]"),
                     SHOW.replace("Version: 1.3.210.0", "Version: 1.3 --accept"),
                     SHOW.replace(SHA.upper(), "abc"), SHOW.replace("https:", "http:"),
                     SHOW + "Version: 1.4.0.0\n", SHOW.replace("Installer Url", "Adresse")):
            with self.subTest(text[-60:]):
                self.windows, self.show = [], lambda: Process(text)
                with self.assertRaisesRegex(NoAnswer, "can't tell what winget would install"):
                    self.run_update()
                self.assertEqual(len(self.windows), 1)

    def test_nothing_to_update(self):
        for version in ("1.3.128.0", "1.3.99.0"):
            self.show = lambda: Process(SHOW.replace("1.3.210.0", version))
            with self.assertRaisesRegex(NoAnswer, "nothing to update"):
                self.run_update()
        self.assertNotIn("upgrade", self.verbs())

    def test_another_file_after_the_second_code(self):
        def swapped(window):
            if window == 2:
                self.show = lambda: Process(SHOW.replace(SHA.upper(), "cd" * 32))
        with self.assertRaisesRegex(NoAnswer, "changed while I was asking"):
            self.run_update(while_asking=swapped)
        self.assertNotIn("upgrade", self.verbs())

    def test_winget_did_nothing(self):
        for code, words in winget.NOTHING_DONE.items():
            self.upgrade = lambda: Process("", code)
            with self.assertRaisesRegex(NoAnswer, words):
                self.run_update()

    def test_an_installer_that_did_not_do_what_was_shown(self):
        for code, version in ((0, "1.3.128.0"), (0, "1.3.200.0"), (1603, "1.3.128.0"),
                              (1603, "1.3.210.0"), (0x8A15010C, "1.3.210.0")):
            with self.subTest(code=code, version=version):
                self.now = dict(OLD)

                def upgrade():
                    self.now["package"] = version
                    return Process("it went wrong", code)
                self.upgrade = upgrade
                with self.assertRaisesRegex(worker.PartlyMade,
                                            f"may be made(.|\n)*is {version}(.|\n)*went wrong"):
                    self.run_update()
                self.assertFalse(self.passed())

    def test_time_limits(self):
        self.show = lambda: Process(SHOW, slow=1)
        with self.assertRaisesRegex(NoAnswer, "did not answer in time"):
            self.run_update()
        self.show = lambda: Process(SHOW)
        slow = Process("ok", slow=3)
        self.upgrade = lambda: self.now.update(NEW) or slow
        self.run_update()
        self.assertEqual(self.messages.count("Still working..."), 3)
        self.now, slow.slow = dict(OLD), 3
        with mock.patch.object(winget, "UPDATE_SECONDS", -1):
            with self.assertRaisesRegex(worker.PartlyMade, "did not stop winget"):
                self.run_update()
        self.assertFalse(slow.killed)       # an installer is never stopped halfway

    def test_only_known_programs(self):
        with self.assertRaisesRegex(NoAnswer, "only update: epic"):
            update.find({"program": "other --force"})


class Real(unittest.TestCase):
    """The parts that only read this computer, or do not start."""

    def test_winget_can_not_start_while_planning(self):
        with sandbox.planning(), mock.patch.object(winget, "path", lambda: r"C:\no\winget.exe"):
            with self.assertRaises(PermissionError):
                winget.look_up(EPIC.package)

    def test_winget_can_not_be_started(self):
        with mock.patch.object(winget, "path", lambda: r"C:\no\winget.exe"):
            with self.assertRaisesRegex(NoAnswer, "could not be started"):
                winget.look_up(EPIC.package)

    def test_environment_is_fixed(self):
        with mock.patch.dict("os.environ", COR_PROFILER_PATH="x", TEMP="C:\\x"):
            environment = winget.environment()
        self.assertNotIn("COR_PROFILER_PATH", environment)
        self.assertRegex(environment["SystemDrive"], "^[A-Z]:$")
        for name in ("SystemRoot", "ProgramData", "ProgramFiles", "ProgramFiles(x86)",
                     "LOCALAPPDATA", "APPDATA", "USERPROFILE", "TEMP", "ComSpec"):
            self.assertTrue(Path(environment[name]).exists(), name)
        self.assertNotEqual(environment["TEMP"], "C:\\x")

    def test_version_of_a_program_file(self):
        self.assertRegex(update.file_version(r"C:\Windows\System32\cmd.exe"), r"^\d+\.\d+")
        self.assertEqual(update.file_version(r"C:\no\such.exe"), "not found")


if __name__ == "__main__":
    unittest.main()
