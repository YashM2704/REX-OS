"""Run:  python -m unittest discover tests

No test here contacts the internet, runs pip or uses the real test-envs folder. The page, the
wheel and pip are made up, and the environment is made in a throwaway folder.
"""
import hashlib
import io
import json
import os
import tempfile
import unittest
import warnings
import zipfile
from contextlib import closing
from pathlib import Path
from unittest import mock

from rex import approve, files, package, passed, sandbox, store, worker
from rex.capabilities import CAPABILITIES
from rex.files import NoAnswer

INFO = "orthix-0.4.0.dist-info/"
WHEEL_NAME = "orthix-0.4.0-py3-none-any.whl"
URL = package.FILES + "packages/aa/bb/" + WHEEL_NAME
GOOD = {"orthix/__init__.py": "raise SystemExit('imported!')\n", "orthix/sub/a.py": "x = 1\n",
        INFO + "METADATA": "Metadata-Version: 2.1\nName: orthix\nVersion: 0.4.0\n",
        INFO + "entry_points.txt": "[console_scripts]\northix = orthix:main\n",
        INFO + "RECORD": "the author's list\n"}


def make_wheel(contents):
    data = io.BytesIO()
    with zipfile.ZipFile(data, "w") as archive, warnings.catch_warnings():
        warnings.simplefilter("ignore")
        for name, text in contents.items() if isinstance(contents, dict) else contents:
            archive.writestr(name, text)
    return data.getvalue()


class Pip:
    """A made-up pip: it unpacks the wheel as the real one does."""
    def __init__(self, test, code=0, changes=None):
        self.test, self.returncode, self.changes = test, code, changes or {}

    def wait(self, timeout=None):
        site = Path(self.test.folder) / "Lib" / "site-packages"
        unpacked = {**GOOD, INFO + "RECORD": "pip's list", INFO + "INSTALLER": "pip",
                    "orthix/__pycache__/a.pyc": "",
                    "../../Scripts/orthix.exe": "made by pip", **self.changes}
        for name, text in unpacked.items():
            if text is not None:
                (site / name).parent.mkdir(parents=True, exist_ok=True)
                (site / name).write_bytes(text.encode())
        self.output.write(b"pip's words")


class Package(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.folder = str(self.root / "REX" / "test-envs" / "orthix-0.4.0")
        self.database = self.root / "rex.db"
        (self.root / "Temp").mkdir()
        store.connect(self.database).close()
        self.windows, self.messages, self.got, self.commands = [], [], [], []
        self.wheel = make_wheel(GOOD)
        self.pip = Pip(self)
        self.page = {
            "info": {"name": "orthix", "version": "0.4.0", "author": "Some\x1b[2J One\u202e",
                     "author_email": None, "requires_python": ">=3.10",
                     "requires_dist": ["numpy>=1", 'pytest; extra == "dev"']},
            "ownership": {"roles": [{"role": "Owner", "user": "someone"}]},
            "urls": [self.file(WHEEL_NAME, URL), self.file(
                "orthix-0.4.0.tar.gz", package.FILES + "packages/cc/orthix-0.4.0.tar.gz")]}

        def get(url, largest):
            self.got.append(url)
            return self.wheel if url == URL else json.dumps(self.page).encode()

        def start(command, name, output, variables):
            self.commands.append(command)
            self.requirements = Path(command[-1]).read_text()
            self.pip.output = output
            return self.pip
        for patch in (mock.patch.object(passed, "DATABASE", self.database),
                      mock.patch.object(files, "known_folder", lambda name: str(self.root)),
                      mock.patch.object(package, "_get", get),
                      mock.patch.object(package.winget, "_start", start)):
            patch.start()
            self.addCleanup(patch.stop)

    def file(self, name, url):
        return {"filename": name, "url": url, "size": len(self.wheel), "yanked": False,
                "digests": {"sha256": hashlib.sha256(self.wheel).hexdigest()},
                "upload_time_iso_8601": "2025-06-14T14:38:05.875222Z"}

    def use(self, contents):
        self.wheel = make_wheel(contents)
        self.page["urls"][0] = self.file(WHEEL_NAME, URL)

    def install(self, answers=(True, True), while_asking=lambda window: None):
        self.windows, answers = [], iter(answers)

        def ask(lines, tested, level):
            self.assertEqual(level, 2)     # the quick yes, in each window
            self.windows.append("\n".join(lines))
            while_asking(len(self.windows))
            return next(answers)
        with mock.patch.object(approve, "ask", ask):
            return worker.change(CAPABILITIES["package_install"], None, {"package": "orthix"},
                                 lambda status, **f: self.messages.append(f.get("message")))

    def passed(self):
        with closing(store.connect(self.database)) as db:
            return passed.has_passed(db, "package_install")

    def test_two_windows_then_an_install_that_is_read_back(self):
        result = self.install()
        self.assertEqual((result["version"], result["folder"], result["commands"]),
                         ("0.4.0", self.folder, ["orthix"]))
        first, second = self.windows
        for part in ("installs nothing", "https://pypi.org/pypi/orthix/0.4.0/json"):
            self.assertIn(part, first)
        sha = hashlib.sha256(self.wheel).hexdigest()
        for part in (self.folder, "Some [2J One", "someone", "2025-06-14 14:38:05", URL, sha,
                     "numpy>=1 (and 1 optional). I will NOT install",
                     "--require-hashes", "delete that folder"):
            self.assertIn(part, second)
        self.assertNotIn("\x1b", second + "".join(map(str, self.messages)))
        self.assertIn("orthix-0.4.0.tar.gz", "".join(map(str, self.messages)))
        self.assertIn('  depends on: pytest; extra == "dev"', self.messages)
        self.assertEqual(self.requirements, f"orthix==0.4.0 --hash=sha256:{sha}\n")
        self.assertTrue(self.passed())
        self.assertEqual(package.package_version(None, {"package": "orthix"}, None)["version"],
                         "0.4.0")

    def test_the_pip_command(self):
        self.install()
        (command,), text = self.commands, " ".join(self.commands[0])
        for part in ("-I -m pip --python " + self.folder, "--isolated", "--no-deps",
                     "--index-url https://pypi.org/simple", "--only-binary :all:",
                     "--require-hashes", "--no-input", "--disable-pip-version-check"):
            self.assertIn(part, text)
        self.assertNotIn("extra-index", text)

    def test_nothing_happens_without_each_code(self):
        for answers, got in (((False,), 0), ((True, False), 1)):
            with self.subTest(answers):
                self.got.clear()
                with self.assertRaisesRegex(NoAnswer, "did not approve"):
                    self.install(answers)
                self.assertEqual(len(self.got), got)
                self.assertFalse((self.root / "REX").exists())
                self.assertEqual(self.commands, [])
        self.assertIn("PyPI says about orthix 0.4.0:", self.messages)   # the page is still shown

    def test_what_it_finds_inside(self):
        for name, words in {
                "orthix.pth": "a .pth file", "orthix/deep/X.PTH": "a .pth file",
                "sitecustomize.py": "runs when it starts",
                "usercustomize/__init__.py": "another name at the top",
                "orthix/UserCustomize.pyc": "runs when it starts",
                "tests/a.py": "another name at the top: tests",
                "orthix.py": "another name at the top", "orthix": "another name at the top",
                "Orthix/a.py": "another name at the top",
                "orthix-0.4.0.data/data/pyvenv.cfg": "another name at the top",
                "orthix/../../../x.py": "not normal", "/x.py": "not normal",
                "orthix/a:b": "not normal", "orthix./a.py": "not normal",
                "ORTHIX-0.4.0.DIST-INFO/METADATA": "same file name twice"}.items():
            with self.subTest(name):
                self.use({**GOOD, name: "x"})
                with self.assertRaisesRegex(NoAnswer, f"Nothing was installed(.|\n)*{words}"):
                    self.install()
                self.assertFalse((self.root / "REX").exists())
        self.assertEqual(self.commands, [])

    def test_commands_that_could_replace_python(self):
        for command in ("python", "Python3", "pip", "activate", r"..\x", "a.exe"):
            with self.subTest(command):
                self.use({**GOOD, INFO + "entry_points.txt":
                          f"[gui_scripts]\n{command} = orthix:x\n"})
                with self.assertRaisesRegex(NoAnswer, "replace one of Python's own"):
                    self.install()

    def test_a_list_of_commands_that_pip_reads_differently(self):
        plain = "[console_scripts]\northix = orthix:main\n"
        for text in (plain + "  python = orthix:x\n", "[[gui_scripts]]\npython = orthix:x\n",
                     plain + "[gui_scripts] \npython = orthix:x\n", "a = b\n",
                     plain + "x\x0bpython = orthix:x\n", plain + "[gui_scripts]\x85python = o:x"):
            with self.subTest(text):
                self.use({**GOOD, INFO + "entry_points.txt": text})
                with self.assertRaisesRegex(NoAnswer, "a line I don't know|Python's own"):
                    self.install()
        self.assertEqual(package._commands(plain + "\n# note\n[orthix.plugins]\na = b:c\n"
                                           "[gui_scripts]\nwin=orthix:w\n"), ["orthix", "win"])
        self.assertEqual(self.commands, [])

    def test_a_damaged_wheel(self):
        data = io.BytesIO()
        with zipfile.ZipFile(data, "w", zipfile.ZIP_DEFLATED) as archive:
            for name, text in GOOD.items():
                archive.writestr(name, text * 50)
            offset = archive.getinfo(INFO + "entry_points.txt").header_offset
        wheel = bytearray(data.getvalue())
        start = offset + 30 + len(INFO + "entry_points.txt")
        wheel[start:start + 4] = b"\xff" * 4
        self.wheel = bytes(wheel)
        self.page["urls"][0] = self.file(WHEEL_NAME, URL)
        with self.assertRaisesRegex(NoAnswer, "can't read the wheel"):
            self.install()

    def test_pip_takes_too_long(self):
        with mock.patch.object(package.winget, "install",
                               side_effect=package.winget.StillRunning("pip is still running")):
            with self.assertRaisesRegex(worker.PartlyMade, "When it has ended, delete"):
                self.install()

    def test_a_wheel_that_is_not_the_one_shown(self):
        def swapped(window):
            if window == 2:
                self.wheel += b"x"
        with self.assertRaisesRegex(NoAnswer, "does not have the SHA-256 that I showed"):
            self.install(while_asking=swapped)
        self.wheel = b"not a zip"
        self.page["urls"][0] = self.file(WHEEL_NAME, URL)
        with self.assertRaisesRegex(NoAnswer, "can't read the wheel"):
            self.install()
        self.assertFalse((self.root / "REX").exists())

    def test_a_page_it_does_not_trust(self):
        file = self.page["urls"][0]
        for change, words in (({"url": "http://files.pythonhosted.org/x"}, "can't read PyPI"),
                              ({"url": "https://example.com/" + WHEEL_NAME}, "can't read PyPI"),
                              ({"url": package.FILES + "a b"}, "can't read PyPI"),
                              ({"digests": {"sha256": "abc"}}, "can't read PyPI"),
                              ({"digests": {}}, "can't read PyPI"),
                              ({"yanked": True}, "withdrew"),
                              ({"filename": "orthix-0.4.0-cp311-cp311-win_amd64.whl"}, "0 wheels"),
                              ({"filename": "orthix-0.4.1-py3-none-any.whl"}, "0 wheels")):
            with self.subTest(change):
                self.page["urls"][0] = {**file, **change}
                with self.assertRaisesRegex(NoAnswer, words):
                    self.install()
        self.page["info"]["name"] = "other"
        with self.assertRaisesRegex(NoAnswer, "another package"):
            self.install()
        self.assertEqual(self.commands, [])

    def test_a_folder_that_exists_is_never_replaced(self):
        def appears(window):
            if window == 2:     # another program makes it, so REX's limits are off
                with mock.patch.object(sandbox, "_limits", None):
                    os.makedirs(self.folder)
        with self.assertRaisesRegex(NoAnswer, "never replace it"):
            self.install(while_asking=appears)
        with self.assertRaisesRegex(NoAnswer, "never replace it"):
            self.install()
        self.assertEqual((self.windows, os.listdir(self.folder)), ([], []))

    def test_an_install_that_is_not_as_shown(self):
        for pip, words in ((Pip(self, code=1), "pip's words"),
                           (Pip(self, changes={"orthix/sub/a.py": "x = 2"}), "not the same"),
                           (Pip(self, changes={"orthix/sub/a.py": None}), "No such file"),
                           (Pip(self, changes={"evil.pth": "import x"}), "not in the wheel"),
                           (Pip(self, changes={"../../Scripts/orthix.exe": None}), "did not make"),
                           (Pip(self, changes={"../../Scripts/python.exe": "x"}), "should not"),
                           (Pip(self, changes={"../../Scripts/more.exe": "x"}), "should not"),
                           (Pip(self, changes={"../../pyvenv.cfg": "x"}), "should not"),
                           (Pip(self, changes={"__pycache__/x.pyc": ""}), "not in the wheel")):
            with self.subTest(words):
                self.pip = pip
                with self.assertRaisesRegex(worker.PartlyMade, f"Delete that folder(.|\n)*{words}"):
                    self.install()
                self.assertFalse(self.passed())
                with self.assertRaisesRegex(NoAnswer, "not finished or not checked"):
                    package.package_version(None, {"package": "orthix"}, None)
                os.rename(self.folder, self.folder + words[:5] + str(id(pip)))

    def test_the_mark_of_a_checked_install_is_read_back(self):
        """A mark that did not read back right, or could not be read, never counts as checked."""
        real = open

        def unreadable():
            raise UnicodeDecodeError("ascii", b"\xff", 0, 1, "not ascii")

        def locked(path, mode):
            raise PermissionError(13, "another program has it open", path)

        def short(file):        # the disk keeps only part of the mark
            write = file.write
            file.write = lambda text: write(text[:5])

        def cut(path):          # the disk loses only the mark's last byte
            os.truncate(path, os.path.getsize(path) - 1)
        for how, words, writing, reading in (("short", "did not read back", short, None),
                                             ("last byte", "did not read back", None, cut),
                                             ("locked", "another program", None, locked),
                                             ("not ascii", "not ascii", None, unreadable)):
            def changed(path, mode="r", *args, **kwargs):
                mark = isinstance(path, str) and os.path.basename(path).startswith(package.CHECKED)
                if mark and reading is locked and "x" not in mode:
                    locked(path, mode)
                if mark and reading is cut and "x" not in mode:
                    cut(path)
                file = real(path, mode, *args, **kwargs)
                if mark and writing and "x" in mode:
                    writing(file)
                if mark and reading is unreadable and "x" not in mode:
                    file.read = unreadable
                return file
            with self.subTest(how):
                try:
                    with mock.patch.object(package, "open", changed, create=True), \
                            self.assertRaisesRegex(worker.PartlyMade,
                                                   f"Delete that folder(.|\n)*{words}"):
                        self.install()
                    self.assertFalse(os.path.exists(os.path.join(self.folder, package.CHECKED)))
                    self.assertFalse(self.passed())
                    with self.assertRaisesRegex(NoAnswer, "not finished or not checked"):
                        package.package_version(None, {"package": "orthix"}, None)
                finally:            # so that the next case starts with no folder
                    if os.path.exists(self.folder):
                        os.rename(self.folder, self.folder + how)

    def test_only_a_mark_in_rexs_own_words_counts(self):
        """Not an empty file that a power cut left, one that lost only its last byte, a mark for
        another version, or bytes that are not text. A mark from an older REX ends in \\r\\n."""
        self.install()
        mark = os.path.join(self.folder, package.CHECKED)
        with open(mark, "rb") as file:
            good = file.read()
        older = good.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")
        for how, data in (("empty", b""), ("part", good[:5]), ("not text", b"\xff\xfe"),
                          ("all but the last byte", good[:-1]),
                          ("older, all but the last byte", older[:-1]), ("more", good + b"x"),
                          ("another version", good.replace(b"0.4.0", b"0.4.1")),
                          ("folder", None)):
            with self.subTest(how):
                if os.path.isfile(mark):
                    os.remove(mark)
                if data is None:
                    os.mkdir(mark)
                else:
                    with open(mark, "wb") as file:
                        file.write(data)
                with self.assertRaisesRegex(NoAnswer, "not finished or not checked"):
                    package.package_version(None, {"package": "orthix"}, None)
        os.rmdir(mark)
        for mine in (good, older):
            with open(mark, "wb") as file:
                file.write(mine)
            self.assertEqual(
                package.package_version(None, {"package": "orthix"}, None)["version"], "0.4.0")
        self.assertEqual(good, b"REX checked this install of orthix 0.4.0\n")  # one ending

    def test_the_mark_is_on_the_disk_before_it_gets_its_name(self):
        done, fsync, rename, real = [], os.fsync, os.rename, open

        def flushed(path, mode="r", *args, **kwargs):
            file = real(path, mode, *args, **kwargs)
            if isinstance(path, str) and os.path.basename(path).startswith(package.CHECKED):
                flush = file.flush
                file.flush = lambda: (done.append("flushed"), flush())
            return file

        def on_disk(number):
            done.append("on the disk")
            fsync(number)

        def named(old, new):
            done.append(os.path.basename(new))
            rename(old, new)
        with mock.patch.object(package.os, "fsync", on_disk), \
                mock.patch.object(package.os, "rename", named), \
                mock.patch.object(package, "open", flushed, create=True):
            self.install()
        self.assertLess(done.index("flushed"), done.index("on the disk"))   # closing flushes too
        self.assertLess(done.index("on the disk"), done.index(package.CHECKED))
        self.assertEqual(done[-1], package.CHECKED)

    def test_the_environment_and_its_python_are_not_started(self):
        with mock.patch("subprocess.Popen", side_effect=AssertionError("started a program")):
            self.install()

    def test_only_known_packages(self):
        with self.assertRaisesRegex(NoAnswer, "only install: orthix"):
            package._find({"package": "orthix --pre"})


class Real(unittest.TestCase):
    """The parts that do not need the internet."""

    def test_no_internet_while_planning(self):
        with sandbox.planning(), self.assertRaises((PermissionError, NoAnswer)):
            package._get("https://127.0.0.1:9/", 10)

    def test_a_redirect_is_refused(self):
        self.assertIsNone(package._NoRedirect().redirect_request(None, None, 302, "", {}, "x"))

    def test_pip_gets_no_settings_from_outside(self):
        with mock.patch.dict(os.environ, PIP_INDEX_URL="https://example.com"), \
                mock.patch("subprocess.Popen") as popen:
            popen.return_value.returncode = 0
            package._run_pip(r"C:\no\such", None)
        environment = popen.call_args.kwargs["env"]
        self.assertEqual([name for name in environment if name.startswith("PIP")],
                         ["PIP_CONFIG_FILE"])
        self.assertEqual(environment["PIP_CONFIG_FILE"], "nul")


if __name__ == "__main__":
    unittest.main()
