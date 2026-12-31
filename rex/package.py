"""Install one Python package from PyPI in its own test environment, a folder of its own.

It asks twice: before it reads the PyPI page, and before it downloads and installs. The
package is never imported, and the environment's Python is never started after the install.

Run:  python -m rex.package            which packages are installed there? Changes nothing
      python -m rex.package orthix     install orthix
"""
import email
import hashlib
import http.client
import importlib.util
import io
import json
import os
import re
import subprocess
import sys
import urllib.request
import venv
import zipfile

from rex import files, winget
from rex.files import Change, NoAnswer

PACKAGES = {"orthix": "0.4.0"}      # the only packages, each with its exact version
MISSING = "There is no test environment for {} yet"
NOT_CHECKED = ("The test environment for {} is there, but its install was not finished or not"
               " checked, so don't use it. It is in AppData\\Local\\REX\\test-envs. Delete it"
               " yourself to start again")
NOT_HERE = {text.format(name) for text in (MISSING, NOT_CHECKED) for name in PACKAGES}
PYPI, FILES = "https://pypi.org/", "https://files.pythonhosted.org/"
LARGEST_PAGE, LARGEST_WHEEL, LARGEST_UNPACKED = 10 * 2**20, 100 * 2**20, 500 * 2**20
SECONDS = 10 * 60
RUNS_AT_START = {"sitecustomize", "usercustomize"}  # Python imports these when it starts
CHECKED = "checked-by-rex.txt"     # REX writes this last, when every check was right
PIP_ADDS = {"INSTALLER", "REQUESTED", "RECORD", "direct_url.json"}


def _find(task_input):
    name = task_input["package"]
    if name not in PACKAGES:
        raise NoAnswer(f"I can only install: {', '.join(PACKAGES)}")
    return name, PACKAGES[name]


def _folder(name, version):
    return os.path.join(files.known_folder("LocalAppData"), "REX", "test-envs",
                        f"{name}-{version}")


def _site_packages(folder):
    return os.path.join(folder, "Lib", "site-packages")


# ---- Window 1: the PyPI page

class _NoRedirect(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, *args):
        return None     # so an answer from any other address is an error


def _get(url, largest):
    """Read one address over https. A redirect is refused."""
    opener = urllib.request.build_opener(_NoRedirect)
    try:
        with opener.open(url, timeout=30) as answer:
            data = answer.read(largest + 1)
    except (OSError, http.client.HTTPException) as error:
        raise NoAnswer(f"I could not read {url}: {error}. Nothing was installed")
    if len(data) > largest:
        raise NoAnswer(f"{url} is bigger than {largest // 2**20} MB, so I stopped. Nothing was"
                       " installed")
    return data


def _page(name, version):
    return f"{PYPI}pypi/{name}/{version}/json"


def _plain(text):
    """Words from the page, on one line and without control characters."""
    return " ".join("".join(c if c.isprintable() else " " for c in str(text or "")).split())


def look_up(name, version):
    """What PyPI's page says about exactly this version."""
    data = _get(_page(name, version), LARGEST_PAGE)
    try:
        page = json.loads(data)
        info = page["info"]
        if (info["name"].lower(), info["version"]) != (name, version):
            raise ValueError("it is about another package")
        found = {
            "author": ", ".join(filter(None, (_plain(info.get(field)) for field in (
                "author", "author_email", "maintainer", "maintainer_email")))) or "not given",
            "accounts": ", ".join(_plain(role["user"]) for role in (
                page.get("ownership") or {}).get("roles") or []) or "not given",
            "needs": [_plain(need) for need in info["requires_dist"] or []],
            "python": _plain(info["requires_python"]) or "not given",
            "files": [{"name": _plain(f["filename"]), "sha256": f["digests"]["sha256"],
                       "uploaded": _plain(f["upload_time_iso_8601"])[:19].replace("T", " "),
                       "bytes": int(f["size"]), "url": f["url"], "yanked": bool(f["yanked"])}
                      for f in page["urls"]]}
        for file in found["files"]:
            if not re.fullmatch("[0-9a-f]{64}", file["sha256"]):
                raise ValueError("a SHA-256 is not written as expected")
            if not re.fullmatch(re.escape(FILES) + r"[\w./+-]+", file["url"]):
                raise ValueError("a file has an address I don't expect")
    except (ValueError, KeyError, TypeError, AttributeError) as error:
        raise NoAnswer(f"I can't read PyPI's page about {name} {version}, so I stopped. Nothing"
                       f" was installed. {type(error).__name__}: {_plain(error)}")
    return found


def describe(name, version, found):
    """The whole page, for the terminal."""
    yield f"PyPI says about {name} {version}:"
    yield f"  author: {found['author']} (written by the uploader, not checked by PyPI)"
    yield f"  PyPI accounts that control it: {found['accounts']}"
    yield f"  needs Python: {found['python']}"
    for file in found["files"]:
        yield (f"  file: {file['name']}, {file['bytes']:,} bytes, uploaded {file['uploaded']}"
               f" UTC{', WITHDRAWN by the author' if file['yanked'] else ''}")
        yield f"    SHA-256: {file['sha256']}"
    for need in found["needs"]:
        yield f"  depends on: {need}"
    if not found["needs"]:
        yield "  depends on: nothing"


def _choose(name, version, found):
    """The one wheel that fits every computer. A wheel is a package ready to be unpacked."""
    fits = [f for f in found["files"] if re.fullmatch(
        rf"{re.escape(name)}-{re.escape(version)}-(py3|py2\.py3|py311)-none-any\.whl", f["name"])]
    if len(fits) != 1:
        raise NoAnswer(f"PyPI has {len(fits)} wheels of {name} {version} that I can use, and I"
                       " need exactly one. Nothing was installed")
    if fits[0]["yanked"]:
        raise NoAnswer(f"The author withdrew {name} {version} from PyPI, so I installed nothing")
    return fits[0]


# ---- Window 2: download, look inside, install

def _commands(text):
    """The commands that pip will make. Only the plainest way to write this list is accepted,
    so that pip can't read a command in it that REX does not see."""
    section, commands = None, []
    for line in text.splitlines():
        if not line.strip() or line.startswith("#"):
            continue
        if header := re.fullmatch(r"\[([\w.-]+)\]", line):
            section = header[1]
        elif (entry := re.fullmatch(r"([^\s=\[#][^=\[]*?) ?= ?[^\s=].*", line)) and section:
            if section in ("console_scripts", "gui_scripts"):
                commands.append(entry[1])
        else:
            raise ValueError(f"its list of commands has a line I don't know: {line[:80]!r}")
    return commands


def look_inside(name, version, wheel):
    """Check the wheel in memory, before anything is written. Return the commands it adds."""
    own = f"{name}-{version}.dist-info"
    try:
        with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
            entries = archive.infolist()
            names = [entry.filename for entry in entries]
            if sum(entry.file_size for entry in entries) > LARGEST_UNPACKED:
                raise NoAnswer("The wheel is too big when unpacked. Nothing was installed")
            if archive.testzip():
                raise ValueError("a file in it is damaged")
            commands = [command for path in names if path.lower() == f"{own}/entry_points.txt"
                        for command in _commands(archive.read(path).decode("utf-8"))]
    except NoAnswer:
        raise
    except Exception as error:      # nothing is on the disk yet, whatever went wrong
        raise NoAnswer(f"I can't read the wheel, so nothing was installed: {_plain(error)}")

    problems = []
    for path in names:
        parts = path.rstrip("/").split("/")
        if re.search(r'[\\:*?"<>|\x00-\x1f]', path) or any(
                part in ("", ".", "..") or part[-1] in ". " for part in parts):
            problems.append(f"a file name that is not normal: {_plain(ascii(path))}")
        elif parts[-1].lower().endswith(".pth"):
            problems.append(f"a .pth file: {_plain(path)}")
        elif parts[-1].split(".")[0].lower() in RUNS_AT_START:
            problems.append(f"a file that Python runs when it starts: {_plain(path)}")
        elif parts[0] not in (name, own) or len(parts) == 1 and not path.endswith("/"):
            problems.append(f"another name at the top: {_plain(parts[0])}")
    if len({path.lower() for path in names}) != len(names):
        problems.append("the same file name twice")
    problems += [f"a command that could replace one of Python's own: {_plain(command)}"
                 for command in commands
                 if not re.fullmatch(r"[A-Za-z0-9][\w-]*", command)
                 or re.match("python|pip|activate|deactivate", command.lower())]
    if problems:
        problems = list(dict.fromkeys(problems))
        shown = problems[:10] + ([f"and {len(problems) - 10} more"] if problems[10:] else [])
        raise NoAnswer("I looked inside the wheel and stopped. Nothing was installed, and the"
                       " wheel was not saved. It has:\n  " + "\n  ".join(shown))
    return commands


def pip_command(folder):
    return [sys.executable, "-I", "-m", "pip", "--python", folder, "install", "--isolated",
            "--index-url", f"{PYPI}simple", "--only-binary", ":all:", "--no-deps",
            "--require-hashes", "--no-input", "--disable-pip-version-check", "--no-cache-dir",
            "-r", os.path.join(folder, "requirements.txt")]


def _run_pip(folder, still_working):
    # --isolated still reads a pip.ini for the whole computer. This variable stops that too.
    return winget.install(pip_command(folder), "pip", SECONDS, still_working,
                          {"PIP_CONFIG_FILE": os.devnull})


def _version(name, version):
    """The version written in the installed package's METADATA. Nothing is imported or run."""
    folder = _folder(name, version)
    own = os.path.join(_site_packages(folder), f"{name}-{version}.dist-info", "METADATA")
    try:
        with open(own, encoding="utf-8") as file:
            metadata = email.message_from_file(file)
    except OSError:
        raise NoAnswer(f"The folder {folder} is there, but {name} {version} is not in it")
    if (metadata["Name"] or "").lower() != name:
        raise NoAnswer(f"{own} is about another package")
    return metadata["Version"]


def _outside(folder):
    """Every file of the environment that is not an installed package, with its SHA-256."""
    found, site = {}, _site_packages(folder)
    for current, folders, names in os.walk(folder):
        if current == site:
            folders.clear()
            continue
        for name in names:
            path = os.path.join(current, name)
            with open(path, "rb") as file:
                found[os.path.relpath(path, folder)] = hashlib.file_digest(
                    file, "sha256").hexdigest()
    return found


def _check_installed(folder, wheel, before, commands):
    """Every file from the wheel is there, byte for byte, with its commands and no others.

    before: _outside() from before pip ran. pip must add the commands there, nothing else.
    """
    after = _outside(folder)
    added = {os.path.join("Scripts", f"{command}.exe") for command in commands}
    for path in before.keys() | after.keys():
        if before.get(path) != after.get(path) and (path in before or path not in added):
            raise OSError(f"a file changed that should not: {path}")
    for path in sorted(added - after.keys()):
        raise OSError(f"pip did not make a command that I announced: {path}")
    site = _site_packages(folder)
    with zipfile.ZipFile(io.BytesIO(wheel)) as archive:
        expected = {e.filename for e in archive.infolist() if not e.is_dir()}
        for path in expected:
            if path.endswith(".dist-info/RECORD"):
                continue    # pip writes its own list
            with open(os.path.join(site, *path.split("/")), "rb") as file:
                if file.read() != archive.read(path):
                    raise OSError(f"{path} is not the same as in the wheel")
    for current, _, names in os.walk(site):
        for file in names:
            path = os.path.relpath(os.path.join(current, file), site).replace(os.sep, "/")
            parts = path.split("/")
            if not (path in expected or parts[-2:-1] == ["__pycache__"] and len(parts) > 2
                    or len(parts) == 2 and parts[0].endswith(".dist-info")
                    and parts[1] in PIP_ADDS):
                raise OSError(f"there is a file that was not in the wheel: {path}")


def _mark(name, version):
    """As bytes, so that it is written and compared with one ending: in text mode a mark that
    lost its last byte, the \\n of \\r\\n, would still read back the same."""
    return f"REX checked this install of {name} {version}\n".encode("ascii")


def _checked(folder, name, version):
    """Only a mark in exactly REX's words counts: not an empty file that a power cut left."""
    mark = _mark(name, version)
    try:
        with open(os.path.join(folder, CHECKED), "rb") as file:
            read = file.read(len(mark) + 2)
    except OSError:
        return False
    return read in (mark, mark.replace(b"\n", b"\r\n"))    # an older REX wrote \r\n


def package_version(db, task_input, report):
    name, version = _find(task_input)
    folder = _folder(name, version)
    if not os.path.lexists(folder):
        raise NoAnswer(MISSING.format(name))
    if not _checked(folder, name, version):
        raise NoAnswer(NOT_CHECKED.format(name))
    return {"name": name, "version": _version(name, version), "folder": folder}


def package_install(db, task_input, report):
    name, version = _find(task_input)
    folder = _folder(name, version)

    def refuse_if_not_possible():
        if sys.version_info[:2] != (3, 11):
            raise NoAnswer("REX must run on Python 3.11 for this. Nothing was installed")
        if importlib.util.find_spec("pip") is None:
            raise NoAnswer("This Python has no pip. Nothing was installed")
        if os.path.normcase(os.path.realpath(folder)) != os.path.normcase(folder):
            raise NoAnswer(f"{folder} leads to another place, so I installed nothing")
        if os.path.lexists(folder):
            raise NoAnswer(f"{folder} exists already. I never replace it. To start again,"
                           " delete that folder yourself. Nothing was installed")

    def tell(message):
        try:
            report(message=message)
        except OSError:
            pass    # nobody is listening any more. That must not disturb the install

    def read_page():
        found = look_up(name, version)
        for line in describe(name, version, found):
            tell(line)
        return found

    def plan_install(found):
        refuse_if_not_possible()
        file = _choose(name, version, found)
        needs = [need for need in found["needs"] if "extra ==" not in need]
        extra = len(found["needs"]) - len(needs)

        def install():
            refuse_if_not_possible()
            tell("Downloading the wheel to look inside. Nothing is installed yet.")
            wheel = _get(file["url"], LARGEST_WHEEL)
            if hashlib.sha256(wheel).hexdigest() != file["sha256"]:
                raise NoAnswer("The downloaded wheel does not have the SHA-256 that I showed."
                               " Nothing was installed")
            commands = look_inside(name, version, wheel)
            tell("Looked inside: no .pth file, no sitecustomize.py or usercustomize.py, and no"
                 f" top-level name other than {name} and its own {name}-{version}.dist-info."
                 f" Commands it adds: {', '.join(commands) or 'none'}.")
            try:
                os.makedirs(os.path.dirname(folder), exist_ok=True)
                os.mkdir(folder)
            except OSError as error:
                raise NoAnswer(f"I could not make the folder, so nothing was installed: {error}")
            try:
                return fill(wheel, commands)
            except winget.StillRunning as error:
                raise OSError(f"{error}. When it has ended, delete {folder} to undo it. Only"
                              " that folder was changed")
            except Exception as error:      # from here on there is something on the disk
                raise OSError(f"The install did not finish as shown. Only {folder} was"
                              f" changed. Delete that folder to undo it. {error}")

        def fill(wheel, commands):
            venv.create(folder, with_pip=False)
            with open(os.path.join(folder, "requirements.txt"), "x", encoding="ascii") as list_:
                list_.write(f"{name}=={version} --hash=sha256:{file['sha256']}\n")
            before = _outside(folder)
            tell("pip is installing...")
            code, text = _run_pip(folder, lambda: tell("Still working..."))
            if code:
                raise OSError(f"pip ended with code {code}. pip said:\n\n{text}")
            _check_installed(folder, wheel, before, commands)
            now = _version(name, version)
            if now != version:
                raise OSError(f"The metadata says version {now}, not {version}")
            checked = os.path.join(folder, CHECKED)
            writing = checked + ".new"      # the mark gets its name only once it reads back right
            marked = _mark(name, version)
            with open(writing, "xb") as mark:
                mark.write(marked)
                mark.flush()
                os.fsync(mark.fileno())     # on the disk, not only in Windows' memory
            with open(writing, "rb") as mark:       # every write is followed by a read
                read = mark.read()
            if read != marked:
                raise OSError(f"{CHECKED} did not read back as it was written")
            os.rename(writing, checked)     # on Windows this never replaces a file that is there
            return {"name": name, "version": now, "folder": folder, "commands": commands}

        return Change((
            f"Install {name} {version} in a new test environment: {folder}",
            f"Author, as the uploader wrote it: {found['author']}. PyPI accounts that control"
            f" it: {found['accounts']}",
            f"Wheel: {file['name']}, {file['bytes']:,} bytes, uploaded {file['uploaded']} UTC,"
            f" from {file['url']}",
            f"SHA-256, from the PyPI page: {file['sha256']}",
            f"It depends on: {', '.join(needs) or 'nothing'}"
            + (f" (and {extra} optional)" if extra else "") + ". I will NOT install these",
            "First I look inside. If it has a .pth file, sitecustomize.py, usercustomize.py or"
            f" a top-level name other than {name}, I install nothing",
            "Command: " + subprocess.list2cmdline(pip_command(folder)),
            "To undo it, delete that folder"), install)

    refuse_if_not_possible()
    return Change((
        f"Read the PyPI page about {name} {version}. This step installs nothing",
        f"Address: {_page(name, version)}",
        "It shows the author, upload date, files, SHA-256 and what it depends on",
        "PyPI is on the internet. No package is downloaded in this step"),
        read_page, then=plan_install)


def show(r):
    if "commands" not in r:
        print(f"{r['name']} {r['version']} is installed in {r['folder']}")
        return
    print(f"Read back from its metadata: {r['name']} {r['version']}\n"
          f"  folder: {r['folder']}\n"
          "I compared every file with the wheel. I did not import it, and I did not start\n"
          "that environment's Python after the install. To undo it, delete that folder.")


def main():
    from rex import worker  # here, because the worker itself imports this file

    if len(sys.argv) == 1:
        for package in PACKAGES:
            show(worker.run("package_version", {"package": package}))
    elif len(sys.argv) == 2 and sys.argv[1] in PACKAGES:
        show(worker.run("package_install", {"package": sys.argv[1]}))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
