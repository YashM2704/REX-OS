"""Run winget, Windows' own package manager, without ever accepting terms for the user.

There are two commands, look up and update. The package ID comes from a table in REX's code,
and the version from winget's own answer. No option that accepts agreements is ever used.
Exit codes: Microsoft's list, returnCodes.md in github.com/microsoft/winget-cli
"""
import ctypes
import os
import re
import subprocess
import tempfile
import time
from ctypes import wintypes

from rex import files
from rex.files import NoAnswer

LOOK_UP_SECONDS = 120
CHECK_SECONDS = 30          # how often REX looks if an installer has ended
UPDATE_SECONDS = 30 * 60    # after this REX stops waiting. It never stops an installer halfway
FAMILY = "Microsoft.DesktopAppInstaller_8wekyb3d8bbwe"

TERMS = {0x8A150041, 0x8A150046}        # the package's or the source's terms, not accepted
RESTART_TO_FINISH = 0x8A150109
# winget stopped before the installer did anything:
NOTHING_DONE = {
    0x8A150010: "no installer fits this computer",
    0x8A150011: "the downloaded file did not have the right SHA-256",
    0x8A15002B: "winget found no update for the installed version",
    0x8A15010C: "you cancelled the installation",
}

_kernel32 = ctypes.WinDLL("kernel32")
_find = _kernel32.GetPackagesByPackageFamily
_find.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.UINT),
                  ctypes.POINTER(wintypes.LPWSTR), ctypes.POINTER(wintypes.UINT),
                  wintypes.LPWSTR]
_folder = _kernel32.GetPackagePathByFullName
_folder.argtypes = [wintypes.LPCWSTR, ctypes.POINTER(wintypes.UINT), wintypes.LPWSTR]


def path():
    """winget.exe in its own protected folder, as Windows gives it. No PATH search."""
    count, size = wintypes.UINT(0), wintypes.UINT(0)
    _find(FAMILY, ctypes.byref(count), None, ctypes.byref(size), None)
    if count.value:
        names, text = (wintypes.LPWSTR * count.value)(), ctypes.create_unicode_buffer(size.value)
        if _find(FAMILY, ctypes.byref(count), names, ctypes.byref(size), text) == 0:
            length = wintypes.UINT(0)
            _folder(names[0], ctypes.byref(length), None)
            folder = ctypes.create_unicode_buffer(length.value)
            if _folder(names[0], ctypes.byref(length), folder) == 0:
                program = os.path.join(folder.value, "winget.exe")
                if os.path.isfile(program):
                    return program
    raise NoAnswer("winget is not on this computer")


def environment():
    """Fixed names with the folders Windows gives. Nothing comes from REX's own environment.

    Without SystemDrive, Windows writes a folder really named "%SystemDrive%".
    """
    folder = files.known_folder
    windows, system, local = folder("Windows"), folder("System"), folder("LocalAppData")
    temp = os.path.join(local, "Temp")
    return {"SystemRoot": windows, "windir": windows,
            "SystemDrive": os.path.splitdrive(windows)[0],
            "ComSpec": os.path.join(system, "cmd.exe"), "PATH": f"{system};{windows}",
            "ProgramData": folder("ProgramData"), "ALLUSERSPROFILE": folder("ProgramData"),
            "ProgramFiles": folder("ProgramFiles"), "ProgramW6432": folder("ProgramFiles"),
            "ProgramFiles(x86)": folder("ProgramFilesX86"), "PUBLIC": folder("Public"),
            "LOCALAPPDATA": local, "APPDATA": folder("RoamingAppData"),
            "USERPROFILE": folder("Profile"), "TEMP": temp, "TMP": temp}


def look_up_command(package, version=None):
    return [path(), "show", "--id", package, "--exact", "--source", "winget",
            *(["--version", version] if version else []), "--disable-interactivity"]


def update_command(package, version=None):
    return [path(), "upgrade", "--id", package, "--exact", "--source", "winget",
            *(["--version", version] if version else []), "--disable-interactivity"]


def _start(command, name="winget", output=subprocess.PIPE, variables={}):
    try:
        return subprocess.Popen(
            command, executable=command[0], env={**environment(), **variables},
            cwd=files.known_folder("System"), stdin=subprocess.DEVNULL,
            stdout=output, stderr=subprocess.STDOUT,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except OSError as error:
        if error.winerror is None:      # not from Windows: REX's own guard said no
            raise
        raise NoAnswer(f"{name} could not be started, so nothing was installed: {error}")


def _clean(output):
    """winget's words, without its progress bars."""
    lines = re.split(r"[\r\n]+", output.decode("utf-8", "replace"))
    return "\n".join(line.rstrip() for line in lines
                     if line.strip(" -\\|/") and not re.search("[\u2580-\u259f]", line))


def terms_needed(text, command):
    """What to tell the user when winget wants terms accepted."""
    yours = subprocess.list2cmdline(["winget", *(a for a in command[1:]
                                                 if a != "--disable-interactivity")])
    return NoAnswer("winget needs you to accept terms first. I did not accept anything, and"
                    f" nothing was installed. winget said:\n\n{text}\n\n"
                    f"To read them and decide yourself, run:\n  {yours}")


def look_up(package, version=None):
    """What winget would install: {"version", "url", "sha256"}. Installs nothing."""
    command = look_up_command(package, version)
    with _start(command) as process:
        try:
            output, _ = process.communicate(timeout=LOOK_UP_SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            raise NoAnswer("winget did not answer in time. Nothing was installed")
    text, code = _clean(output), process.returncode & 0xFFFFFFFF
    if code in TERMS:
        raise terms_needed(text, command)
    if code:
        raise NoAnswer(f"winget could not look it up (code 0x{code:08X}). Nothing was"
                       f" installed. winget said:\n\n{text}")
    return read_answer(text, package, version)


def read_answer(text, package, version):
    """Only winget's English labels are known. Anything unexpected means "I can't tell"."""
    if re.search(r"^\s*Agreements:", text, re.M):
        raise terms_needed(text, update_command(package, version))

    def one(pattern):
        found = re.findall(pattern, text, re.M)
        return found[0] if len(found) == 1 else None
    answer = {"version": one(r"^Version: (\d+(?:\.\d+){1,3})$"),
              "url": one(r"^\s*Installer Url: (https://\S+)$"),
              "sha256": one(r"^\s*Installer SHA256: ([0-9a-fA-F]{64})$")}
    if one(r"^Found .+ \[(.+)\]$") != package or None in answer.values():
        raise NoAnswer("I can't tell what winget would install, so I stopped. Nothing was"
                       f" installed. winget said:\n\n{text}")
    return {**answer, "sha256": answer["sha256"].lower()}


def update(package, version, still_working):
    """Download and install exactly this version. Return (exit code, winget's words)."""
    return install(update_command(package, version), "winget", UPDATE_SECONDS, still_working)


class StillRunning(OSError):
    """REX stopped waiting, but the installer goes on."""


def install(command, name, seconds, still_working, variables={}):
    """Run an installer and never stop it halfway. Return (exit code, its words).

    It writes its words to a file, not to a pipe. A pipe closes when REX ends, and an
    installer that is still writing would break off. Windows deletes the file when both REX
    and the installer have closed it.
    """
    try:
        output = tempfile.TemporaryFile(dir=environment()["TEMP"])
    except OSError as error:
        raise NoAnswer(f"{name} could not be started, so nothing was installed: {error}")
    with output:
        process = _start(command, name, output, variables)
        end = time.monotonic() + seconds
        while True:
            try:
                process.wait(timeout=CHECK_SECONDS)
                break
            except subprocess.TimeoutExpired:
                if time.monotonic() > end:
                    raise StillRunning(f"{name} is still running after {seconds // 60} minutes."
                                       f" I stopped waiting, but I did not stop {name}")
                still_working()
        output.seek(0)
        return process.returncode & 0xFFFFFFFF, _clean(output.read())
