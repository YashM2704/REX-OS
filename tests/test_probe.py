"""Run:  python -m unittest discover tests      Uses throwaway folders only."""
import shutil
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest import mock

from rex import passed, probe, store
from rex.capabilities import CAPABILITIES


class Probe(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)

    def test_every_capability_has_a_test(self):
        # their first real change is their test:
        settings = {"bluetooth_set", "theme_set", "program_update", "package_install"}
        self.assertEqual(set(probe.PROBES), set(CAPABILITIES) - settings)
        for name in settings:
            self.assertEqual((CAPABILITIES[name].risk, CAPABILITIES[name].files_only),
                             ("write", False))

    def test_a_change_passes_its_real_test(self):
        self.assertIsNone(probe.test("desktop_note"))
        with mock.patch.dict(probe.PROBES, desktop_note=(
                probe.PROBES["desktop_note"][0], lambda folder, r: False)):
            self.assertIn("wrong answer", probe.test("desktop_note"))

    def test_a_computer_without_bluetooth(self):
        for reason, right in (("Windows shows no Bluetooth on this computer", True),
                              ("I can't tell whether Bluetooth is on", False)):
            answer = [{"status": "no_answer", "reason": reason}]
            with mock.patch.object(probe.worker, "start"), \
                 mock.patch.object(probe.worker, "statuses", lambda process: iter(answer)):
                self.assertEqual(probe.test("bluetooth_state") is None, right, reason)

    def test_right_wrong_and_missing(self):
        self.assertIsNone(probe.test("path_size"))
        make_input, _ = probe.PROBES["path_size"]
        with mock.patch.dict(probe.PROBES, path_size=(make_input, lambda r: False)):
            self.assertIn("wrong answer", probe.test("path_size"))
        with mock.patch.dict(probe.PROBES, path_size=(lambda app: {"path": "gone"}, bool)):
            self.assertIn("no_answer", probe.test("path_size"))
        with mock.patch.dict(probe.PROBES, path_size=(make_input, lambda r: r["files"][0])):
            self.assertIn("the test stopped", probe.test("path_size"))
        with mock.patch.dict(probe.PROBES, clear=True):
            self.assertIn("no test", probe.test("path_size"))

    def test_folder_name_in_any_script(self):
        folder = self.root / "नमस्ते 世界"
        folder.mkdir()
        with mock.patch.object(tempfile, "tempdir", str(folder)):
            self.assertIsNone(probe.test("recent_files"))

    def test_a_windows_update_cancels_a_pass(self):
        before = probe.fingerprint()
        with mock.patch.object(passed, "windows_version", return_value="next month"):
            self.assertNotEqual(probe.fingerprint(), before)

    def test_a_pass_counts_only_for_the_same_code(self):
        with closing(store.connect(self.root / "rex.db")) as db:
            self.assertFalse(probe.has_passed(db, "path_size"))
            probe.record(db, "path_size", probe.fingerprint(), None)
            self.assertTrue(probe.has_passed(db, "path_size"))
            self.assertFalse(probe.has_passed(db, "program_size"))
            with mock.patch.object(passed, "fingerprint", return_value="new code"):
                self.assertFalse(probe.has_passed(db, "path_size"))
            probe.record(db, "path_size", probe.fingerprint(), "it gave a wrong answer")
            self.assertFalse(probe.has_passed(db, "path_size"))

    def test_fingerprint_notices_any_change_in_the_code(self):
        code = self.root / "rex"
        shutil.copytree(Path(probe.__file__).parent, code,
                        ignore=shutil.ignore_patterns("__pycache__"))
        self.assertEqual(probe.fingerprint(code), probe.fingerprint())
        changes = [lambda: (code / "files.py").write_bytes(
                       (code / "files.py").read_bytes() + b"#"),
                   lambda: (code / "size.py").unlink(),
                   lambda: (code / "new.py").write_bytes(b"")]
        seen = {probe.fingerprint(code)}
        for change in changes:
            change()
            seen.add(probe.fingerprint(code))
        self.assertEqual(len(seen), 4)
        # Git may store other line endings. That is not a change in the code.
        path = code / "look.py"
        before = probe.fingerprint(code)
        path.write_bytes(path.read_bytes().replace(b"\r\n", b"\n").replace(b"\n", b"\r\n"))
        self.assertEqual(probe.fingerprint(code), before)


if __name__ == "__main__":
    unittest.main()
