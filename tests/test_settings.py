"""Run:  python -m unittest discover tests

No test here changes a Windows setting. Only the command that reads the radio state really
runs. Everything that would change something gets made-up answers.
"""
import _winapi
import contextlib
import io
import os
import sqlite3
import subprocess
import sys
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from rex import approve, bluetooth, passed, powershell, sandbox, store, theme, worker
from rex.capabilities import CAPABILITIES
from rex.files import NoAnswer

ANSWERS = ("On", "Off", "Disabled", "Unknown", "none", "several")
READ = powershell.COMMANDS["read"]


class PowerShell(unittest.TestCase):
    def test_commands_are_fixed_and_differ_only_in_one_word(self):
        self.assertEqual(set(powershell.COMMANDS), {"read", "On", "Off"})
        on, off = powershell.COMMANDS["On"][-1], powershell.COMMANDS["Off"][-1]
        self.assertEqual(on.replace("RadioState]::On)", "RadioState]::Off)"), off)
        self.assertNotIn("SetStateAsync", READ[-1])
        self.assertNotIn("RequestAccess", READ[-1])
        for command in powershell.COMMANDS.values():
            self.assertEqual(command[1:5],
                             ("-NoProfile", "-NonInteractive", "-NoLogo", "-Command"))
            self.assertTrue(os.path.isabs(command[0]) and os.path.isfile(command[0]))
        with self.assertRaises(KeyError):
            powershell.run("Get-Date")

    def test_the_read_works_under_the_guard(self):
        for limits in (sandbox.planning, sandbox.reading):
            with limits():
                self.assertIn(powershell.run("read"), ANSWERS)

    def test_nothing_else_may_start_under_the_guard(self):
        right = dict(powershell.ENVIRONMENT)
        self.assertEqual(set(right), {"SystemRoot"})

        def refused(program, args, folder=None, env=right):
            """Ask the guard only, so a mistake here could not start anything."""
            with sandbox.planning():
                with self.assertRaises(PermissionError):
                    sandbox._guard("subprocess.Popen", (
                        program, subprocess.list2cmdline(args), folder, env))
                with self.assertRaises(PermissionError):
                    sandbox._guard("_winapi.CreateProcess", (powershell.PATH, "", None))
        path = powershell.PATH
        with sandbox.planning():    # exactly right: allowed, once
            sandbox._guard("subprocess.Popen", (path, powershell.READ_LINE, None, dict(right)))
            sandbox._guard("_winapi.CreateProcess", (path, "", None))
        for env in (None, {}, {**right, "COR_ENABLE_PROFILING": "1"},
                    {**right, "COR_PROFILER_PATH": "C:\\x.dll"}, {"SystemRoot": "C:\\x"}):
            refused(path, READ, env=env)
        refused(path, READ + ("-x",))
        refused(path, READ[:-1])
        refused(path, READ[:1] + READ[2:])
        refused(path, READ[:-1] + (READ[-1] + "; exit",))
        refused(path, READ[:-1] + (READ[-1].replace("'none'", "'On'"),))
        refused(path, powershell.COMMANDS["On"])
        refused(path, powershell.COMMANDS["Off"])
        refused(path, READ, "C:\\")
        refused(None, READ)
        refused("powershell.exe", READ)
        refused(path.replace("powershell.exe", "pwsh.exe"), READ)
        refused(path.replace("system32", "elsewhere"), READ)
        with sandbox.planning(), self.assertRaises(PermissionError):
            _winapi.CreateProcess(path, "powershell -Command exit", None, None, False, 0,
                                  None, None, subprocess.STARTUPINFO())

    def test_not_even_the_read_while_files_are_written(self):
        with sandbox.making(CAPABILITIES["desktop_note"], []), \
             self.assertRaises(PermissionError):
            powershell.run("read")

    def test_it_starts_with_only_the_fixed_environment(self):
        with mock.patch.dict(os.environ, COR_ENABLE_PROFILING="1", PSModulePath="C:\\x"), \
             mock.patch.object(subprocess, "Popen", side_effect=FileNotFoundError) as popen:
            for name in powershell.COMMANDS:
                self.assertIsNone(powershell.run(name))
                self.assertEqual(popen.call_args.kwargs["env"], dict(powershell.ENVIRONMENT))

    def test_it_is_stopped_after_the_time_limit(self):
        started, real = [], subprocess.Popen

        def popen(*args, **kwargs):
            started.append(real(*args, **kwargs))
            return started[-1]
        with mock.patch.object(powershell, "SECONDS", 0.01), \
             mock.patch.object(subprocess, "Popen", popen):
            self.assertIsNone(powershell.run("read"))
        self.assertIsNotNone(started[0].poll())


class Setting(unittest.TestCase):
    """Runs the worker's own steps, with a made-up answer from the approval window."""

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.database = Path(temp.name) / "rex.db"
        store.connect(self.database).close()
        self.patch(passed, "DATABASE", self.database)
        self.shown = self.tested = None

    def patch(self, *args):
        patch = mock.patch.object(*args)
        patch.start()
        self.addCleanup(patch.stop)

    def change(self, name, task, yes=True, while_asking=lambda: None, typed=False):
        def ask(lines, tested, level):
            self.assertEqual(level, 2)     # level 1 gets the quick yes when it has a window
            self.shown, self.tested = lines, tested
            while_asking()
            return yes
        with mock.patch.object(approve, "ask", ask):
            return worker.change(CAPABILITIES[name], None, task, lambda *a, **k: None, typed)

    def passed(self, name):
        with closing(store.connect(self.database)) as db:
            return passed.has_passed(db, name)


class Bluetooth(Setting):
    def setUp(self):
        super().setUp()
        self.state, self.says, self.works, self.ran = "Off", "set", True, []

        def run(name):
            self.ran.append(name)
            if name == "read":
                return self.state
            if self.works:
                self.state = name
            return self.says
        self.patch(powershell, "run", run)
        self.patch(bluetooth, "apps_may_control", lambda: True)
        self.patch(bluetooth.time, "sleep", lambda seconds: None)

    def switch(self, state="on", **options):
        return self.change("bluetooth_set", {"state": state}, **options)

    def test_a_typed_switch_is_made_at_once_unless_it_warns(self):
        self.switch()                       # checked in the window, so it records the pass
        self.shown = None
        self.assertEqual(self.switch("off", typed=True), {"old": "On", "new": "Off"})
        self.assertIn("Everything that uses Bluetooth stops working, also a Bluetooth keyboard"
                      " or mouse", self.shown)  # so it still asks: maybe nothing is left to undo
        self.shown = None
        self.assertEqual(self.switch("on", typed=True), {"old": "Off", "new": "On"})
        self.assertIsNone(self.shown)       # no window

    def test_a_pass_with_other_code_is_no_pass_for_a_change_at_once(self):
        with closing(store.connect(self.database)) as db:
            passed.restore(db, "bluetooth_set",
                           ("bluetooth_set", "other code", 1, None, "2026-01-01 00:00:00"))
        self.switch("on", typed=True)
        self.assertIsNotNone(self.shown)    # it asked first

    def test_on_and_back(self):
        self.assertEqual(self.switch(), {"old": "Off", "new": "On"})
        self.assertEqual(self.shown, ("Turn Bluetooth on", "Bluetooth: Off now, On after"))
        self.assertFalse(self.tested)
        self.assertTrue(self.passed("bluetooth_set"))
        self.assertEqual(self.switch("off"), {"old": "On", "new": "Off"})
        self.assertTrue(self.tested)
        self.assertIn("Bluetooth keyboard", self.shown[-1])

    def test_nothing_changes(self):
        def switched():
            self.state = "On"
        for reason, state, options, before in [
                ("did not approve", "on", {"yes": False}, {}),
                ("already Off", "off", {}, {}),
                ("only be on or off", "On; exit", {}, {}),
                ("while I was asking", "on", {"while_asking": switched}, {}),
                ("can't tell", "on", {}, {"state": None}),
                ("can't tell", "on", {}, {"state": "Unknown"}),
                ("can't tell", "on", {}, {"state": "On\r\nOff"}),
                ("no Bluetooth", "on", {}, {"state": "none"}),
                ("more than one", "on", {}, {"state": "several"}),
                ("disabled", "on", {}, {"state": "Disabled"})]:
            with self.subTest(reason):
                self.state, self.ran = "Off", []
                vars(self).update(before)
                with self.assertRaisesRegex(NoAnswer, reason):
                    self.switch(state, **options)
                self.assertEqual(set(self.ran) - {"read"}, set())

    def test_undo_changes_nothing_if_bluetooth_was_switched_since(self):
        undo = CAPABILITIES["bluetooth_set"].undo(self.switch())    # REX turned it on
        self.state, self.ran = "Off", []                            # and you turned it off
        with self.assertRaisesRegex(NoAnswer, "switched after my change, so Undo changed"
                                              " nothing. It is Off now"):
            self.change("bluetooth_set", undo)
        self.state = "On"           # switched while the window was open
        with self.assertRaisesRegex(NoAnswer, "while I was asking"):
            self.change("bluetooth_set", undo, while_asking=lambda: vars(self).update(state="Off"))
        self.assertEqual(set(self.ran) - {"read"}, set())
        self.state = "On"           # as REX left it
        self.assertEqual(self.change("bluetooth_set", undo), {"old": "On", "new": "Off"})
        with self.assertRaisesRegex(NoAnswer, "only be on or off"):
            self.change("bluetooth_set", {"state": "on", "if_still": "maybe"})

    def test_windows_does_not_let_apps_control_it(self):
        with mock.patch.object(bluetooth, "apps_may_control", lambda: False):
            with self.assertRaisesRegex(NoAnswer, "does not let apps"):
                self.switch()
        self.assertEqual(self.ran, [])
        self.works = False
        for self.says, reason in (("denied", "does not let apps"),
                                  ("refused", "don't know why. It is still Off"),
                                  ("other", "don't know why. It is still Off")):
            with self.assertRaisesRegex(NoAnswer, reason):
                self.switch()
        self.assertFalse(self.passed("bluetooth_set"))

    def test_a_change_that_did_nothing_is_a_failure(self):
        self.switch()
        self.works = False
        for self.says in ("set", None):
            with self.assertRaisesRegex(worker.PartlyMade,
                                        "should be Off, but Windows still says On$"):
                self.switch("off")
            self.assertEqual(self.saved()[3], f"{passed.FAILED} (OSError)")  # not the setting
            self.assertFalse(self.passed("bluetooth_set"))  # after: this cleans the row

    def test_a_state_it_can_not_read_afterwards(self):
        real = powershell.run

        def run(name):
            answer = real(name)
            return None if name == "read" and "On" in self.ran else answer
        with mock.patch.object(powershell, "run", run):
            with self.assertRaisesRegex(worker.PartlyMade, "can't tell.*rex.bluetooth off"):
                self.switch()
        self.assertEqual(self.saved()[3], f"{passed.FAILED} (OSError)")

    def test_only_one_change_at_a_time(self):
        def second():
            with self.assertRaisesRegex(RuntimeError, "Finish that first"):
                worker.change(CAPABILITIES["bluetooth_set"], None, {"state": "on"}, print)
        self.assertEqual(self.switch(while_asking=second)["new"], "On")
        self.assertTrue(self.passed("bluetooth_set"))

    def saved(self):
        """The row as the worker wrote it: read straight, not through store.connect, which
        would clean it first."""
        with closing(sqlite3.connect(self.database)) as db:
            return passed.saved(db, "bluetooth_set")

    def test_no_answer_after_the_yes_leaves_the_saved_result_alone(self):
        old = ("bluetooth_set", "old code", 0, passed.STOPPED, "2026-01-01 00:00:00")
        good = ("bluetooth_set", passed.fingerprint(), 1, None, "2026-01-01 00:00:00")
        for row in (None, old, good):
            with closing(store.connect(self.database)) as db:
                passed.restore(db, "bluetooth_set", row)
            self.state = "Off"
            with self.assertRaisesRegex(NoAnswer, "while I was asking"):
                self.switch(while_asking=lambda: vars(self).update(state="On"))
            self.assertEqual(self.saved(), row)

    def test_a_locked_database_does_not_hide_the_reason(self):
        self.works, self.says = False, "denied"
        with mock.patch.object(passed, "saved", side_effect=[None, "changed"]), \
             mock.patch.object(passed, "restore", side_effect=sqlite3.OperationalError("locked")):
            with self.assertRaisesRegex(NoAnswer, "does not let apps"):
                self.switch()

    def test_privacy_setting(self):
        for value, allowed in (("Allow", True), ("Deny", False)):
            registry = Registry({"Value": (value, 1)})
            with mock.patch.object(bluetooth, "winreg", registry):
                self.assertIs(REAL_CHECK(), allowed)
            self.assertEqual(registry.written, [])


REAL_CHECK = bluetooth.apps_may_control


class Registry:
    """A made-up registry key, so no test touches the real one."""
    HKEY_LOCAL_MACHINE = HKEY_CURRENT_USER = KEY_SET_VALUE = 0
    REG_DWORD = 4

    def __init__(self, values):
        self.values, self.written, self.stuck = values, [], ()

    def OpenKey(self, *args):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *args):
        pass

    def QueryValueEx(self, key, name):
        if name not in self.values:
            raise FileNotFoundError(name)
        return self.values[name]

    def SetValueEx(self, key, name, _, kind, value):
        self.written.append((name, value))
        if name not in self.stuck:
            self.values[name] = (value, kind)


APPS, WINDOWS = theme.NAMES.values()


class Theme(Setting):
    def setUp(self):
        super().setUp()
        self.registry = Registry({APPS: (0, 4), WINDOWS: (0, 4)})
        self.told = []
        self.patch(theme, "winreg", self.registry)
        self.patch(theme, "tell_windows", lambda: self.told.append(1))

    def switch(self, apps="light", windows="light", **options):
        return self.change("theme_set", {"apps": apps, "windows": windows}, **options)

    def test_light_and_back(self):
        r = self.switch()
        self.assertEqual((r["old"], r["new"]), ({"apps": "dark", "windows": "dark"},
                                                {"apps": "light", "windows": "light"}))
        self.assertEqual(self.registry.values, {APPS: (1, 4), WINDOWS: (1, 4)})
        self.assertEqual(self.shown[1:], (f"{APPS}: 0 (dark) now, 1 (light) after",
                                          f"{WINDOWS}: 0 (dark) now, 1 (light) after"))
        self.assertEqual(self.told, [1])
        self.assertTrue(self.passed("theme_set"))
        self.switch("dark", "dark")
        self.assertEqual(self.registry.values, {APPS: (0, 4), WINDOWS: (0, 4)})

    def test_mixed_values_can_be_put_back(self):
        self.registry.values[WINDOWS] = (1, 4)
        old = self.switch()["old"]
        self.switch(**old)
        self.assertEqual(self.registry.values, {APPS: (0, 4), WINDOWS: (1, 4)})

    def test_nothing_changes(self):
        def switched():
            self.registry.values[APPS] = (1, 4)
        for reason, task, options, values in [
                ("did not approve", {}, {"yes": False}, {}),
                ("already", {"apps": "dark", "windows": "dark"}, {}, {}),
                ("only be light or dark", {"apps": "blue"}, {}, {}),
                ("while I was asking", {}, {"while_asking": switched}, {}),
                ("can't tell", {}, {}, {APPS: (7, 4)}),
                ("can't tell", {}, {}, {WINDOWS: ("1", 1)}),
                ("can't tell", {}, {}, None)]:
            with self.subTest(reason):
                self.registry.values = {} if values is None else {
                    APPS: (0, 4), WINDOWS: (0, 4), **values}
                with self.assertRaisesRegex(NoAnswer, reason):
                    self.switch(**task, **options)
                self.assertEqual((self.registry.written, self.told), ([], []))

    def test_a_value_that_does_not_stick_is_a_failure(self):
        self.registry.stuck = (WINDOWS,)
        with self.assertRaisesRegex(worker.PartlyMade, "may be made.*should be.*rex.theme dark dark"):
            self.switch()          # all of it is shown, but only fixed words are saved
        with closing(sqlite3.connect(self.database)) as db:    # as the worker wrote it
            self.assertEqual(passed.saved(db, "theme_set")[3], f"{passed.FAILED} (OSError)")
        self.assertFalse(self.passed("theme_set"))      # after: this cleans the row

    def test_undo_changes_nothing_if_a_value_was_changed_since(self):
        self.registry.values[WINDOWS] = (1, 4)                      # apps dark, Windows light
        undo = CAPABILITIES["theme_set"].undo(self.switch("dark", "dark"))
        for since in ({WINDOWS: (1, 4)}, {APPS: (1, 4)},                  # one,
                      {APPS: (1, 4), WINDOWS: (1, 4)}):                    # or both
            self.registry.values, self.registry.written = {APPS: (0, 4), WINDOWS: (0, 4),
                                                           **since}, []
            with self.assertRaisesRegex(NoAnswer, "changed after my change, so Undo changed"
                                                  " nothing"):
                self.change("theme_set", undo)
            self.assertEqual(self.registry.written, [])
        self.registry.values = {APPS: (0, 4), WINDOWS: (0, 4)}      # as REX left it
        self.change("theme_set", undo)
        self.assertEqual(self.registry.values, {APPS: (0, 4), WINDOWS: (1, 4)})
        for still in ({"apps": "dark"}, {"apps": "dark", "windows": "blue"}):
            with self.assertRaisesRegex(NoAnswer, "light or dark"):
                self.change("theme_set", {"apps": "dark", "windows": "light", "if_still": still})


class PutBack(unittest.TestCase):
    def test_the_command_to_put_it_back_does_not_promise_a_code(self):
        for module, argv, result in [
                (bluetooth, ["on"], {"old": "Off", "new": "On"}),
                (theme, ["light"], {"old": {"apps": "dark", "windows": "dark"},
                                    "new": {"apps": "light", "windows": "light"}})]:
            with mock.patch.object(sys, "argv", ["x", *argv]), \
                 mock.patch.object(worker, "run", return_value=result), \
                 contextlib.redirect_stdout(io.StringIO()) as said:
                module.main()
            self.assertIn("put it back", said.getvalue())
            self.assertNotIn("code", said.getvalue())


if __name__ == "__main__":
    unittest.main()
