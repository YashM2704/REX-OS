"""Update a program with winget. It asks twice: before looking, and before installing.

Run:  python -m rex.update            which version is installed? Changes nothing
      python -m rex.update epic       update Epic Games Launcher
"""
import os
import subprocess
import sys
import winreg
from dataclasses import dataclass

import win32api
import win32ts

from rex import discover, winget
from rex.files import Change, NoAnswer

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"
PACKAGES = (r"Software\Classes\Local Settings\Software\Microsoft\Windows"
            r"\CurrentVersion\AppModel\Repository\Packages")


@dataclass(frozen=True)
class Program:
    name: str           # exactly as Windows lists it
    package: str        # winget's ID
    launcher: str       # the program itself, inside the install folder
    processes: tuple    # none of these may run during an update


PROGRAMS = {
    "epic": Program("Epic Games Launcher", "EpicGames.EpicGamesLauncher",
                    r"Launcher\Portal\Binaries\Win64\EpicGamesLauncher.exe",
                    ("epicgameslauncher.exe", "epicwebhelper.exe")),
}
NOT_FOUND = "not found"
NOT_HERE = {f"Windows does not list {p.name} as installed" for p in PROGRAMS.values()}


def find(task_input):
    if task_input["program"] not in PROGRAMS:
        raise NoAnswer(f"I can only update: {', '.join(PROGRAMS)}")
    return PROGRAMS[task_input["program"]]


def _value(key, name):
    try:
        return winreg.QueryValueEx(key, name)[0]
    except FileNotFoundError:
        return ""


def installed(program):
    """{"package": what Windows lists, "launcher": the version of the program file itself}."""
    found = []
    for view in (winreg.KEY_WOW64_64KEY, winreg.KEY_WOW64_32KEY):
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, UNINSTALL, 0,
                            winreg.KEY_READ | view) as root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                with winreg.OpenKey(root, winreg.EnumKey(root, i)) as key:
                    if _value(key, "DisplayName") == program.name:
                        found.append((_value(key, "DisplayVersion"),
                                      _value(key, "InstallLocation")))
    if not found:
        raise NoAnswer(f"Windows does not list {program.name} as installed")
    if len(found) > 1:
        raise NoAnswer(f"Windows lists {program.name} more than once, so I can't tell which"
                       " one to update")
    version, folder = found[0]
    return {"package": version, "launcher": file_version(os.path.join(folder, program.launcher))}


def file_version(path):
    """The product version written in a program file, for example 20.1.3."""
    try:
        language = win32api.GetFileVersionInfo(path, r"\VarFileInfo\Translation")[0]
        text = win32api.GetFileVersionInfo(
            path, "\\StringFileInfo\\%04x%04x\\ProductVersion" % language)
        return text.split("-")[0].strip()
    except (win32api.error, IndexError, TypeError, AttributeError):
        return NOT_FOUND


def refuse_if_running(program):
    names = {name.lower() for _, _, name, _ in win32ts.WTSEnumerateProcesses()}
    if names & set(program.processes):
        raise NoAnswer(f"{program.name} is running. Please close it yourself, also its icon"
                       " next to the clock, and try again. I changed nothing")


def _numbers(version):
    try:
        numbers = [int(part) for part in version.split(".")]
    except ValueError:
        raise NoAnswer(f"I can't compare the version {version!r}, so I changed nothing")
    return numbers + [0] * (4 - len(numbers))


def display(value):
    text = "".join(c if c.isprintable() else " " for c in value[:120])
    return text.strip() + ("..." if len(value) > 120 else "")


def program_version(db, task_input, report):
    if "program" in task_input:
        program = find(task_input)
        return {"name": program.name, **installed(program)}

    row = db.execute("SELECT name FROM program WHERE id = ? AND NOT is_component",
                     (task_input["program_id"],)).fetchone()
    if not row:
        raise NoAnswer("I have no program with that number")
    name = row[0]
    sources = {source for source, full in db.execute(
        "SELECT source, name FROM program WHERE NOT is_component") if full.lower() == name.lower()}
    entries = []
    if sources - {"Store"}:
        entries, _, missing = discover.desktop_programs()
        if any(label in sources for label, _ in missing):
            raise NoAnswer("I couldn't read the Windows list of installed programs")
    versions = dict.fromkeys(p.version for p in entries
                             if not p.is_component and p.name.lower() == name.lower())
    if "Store" in sources:
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, PACKAGES) as key:
                for i in range(winreg.QueryInfoKey(key)[0]):
                    parts = winreg.EnumKey(key, i).split("_")
                    if len(parts) == 5 and parts[0].lower() == name.lower():
                        versions[parts[1]] = None
        except OSError:
            raise NoAnswer("I couldn't read the Windows list of Store apps")
    if not versions:
        raise NoAnswer(f"I couldn't find {display(name)} in the Windows list of installed"
                       " programs")
    shown = [display(v) for v in versions]
    if len(set(shown)) < len(shown):
        shown = [f"{v} (entry {i})" for i, v in enumerate(shown, 1)]
    return {"name": display(name), "versions": shown}


def program_update(db, task_input, report):
    program = find(task_input)
    refuse_if_running(program)
    before = installed(program)
    if before["launcher"] == NOT_FOUND:
        raise NoAnswer(f"I can't read the version of {program.name} itself, so I could not check"
                       " an update. I changed nothing")

    def tell(message):
        try:
            report(message=message)
        except OSError:
            pass    # nobody is listening any more. That must not disturb an installer

    def plan_update(found):
        refuse_if_running(program)
        old, new = before["package"], found["version"]
        if _numbers(new) <= _numbers(old):
            raise NoAnswer(f"winget's newest installer package is {new}, and you have {old}."
                           " There is nothing to update")

        def update():
            refuse_if_running(program)
            if installed(program) != before:
                raise NoAnswer("The installed version changed while I was asking, so I changed"
                               " nothing")
            if winget.look_up(program.package, new) != found:
                raise NoAnswer("winget's download address or SHA-256 changed while I was"
                               " asking, so I changed nothing")
            refuse_if_running(program)      # again: the look-up may have taken a while
            if installed(program) != before:
                raise NoAnswer("The installed version changed meanwhile, so I changed nothing")
            tell("winget is downloading and installing. Windows may ask for administrator"
                 " rights: only you can answer that.")
            code, text = winget.update(program.package, new, lambda: tell("Still working..."))
            return finish(code, text)

        def finish(code, text):
            try:
                after = installed(program)
                right = (_numbers(after["package"]) == _numbers(new)
                         and after["launcher"] != NOT_FOUND)
            except NoAnswer as answer:      # after an installer ran, this is an error
                raise OSError(f"{answer}. winget said:\n\n{text}")
            if after == before and code in winget.TERMS:
                raise winget.terms_needed(text, winget.update_command(program.package, new))
            if after == before and code in winget.NOTHING_DONE:
                raise NoAnswer(f"Nothing was installed: {winget.NOTHING_DONE[code]}")
            if not right or code not in (0, winget.RESTART_TO_FINISH):
                raise OSError(
                    f"winget ended with code 0x{code:08X}. The installer package is"
                    f" {after['package']} (it was {old}, and should be {new}). The launcher"
                    f" itself is {after['launcher']} (it was {before['launcher']})."
                    f" winget said:\n\n{text}")
            return {"name": program.name, "old": before, "new": after,
                    "restart": code == winget.RESTART_TO_FINISH}

        return Change((
            f"Update the installer package of {program.name}: {old} now, {new} after",
            f"The launcher itself is {before['launcher']} now. winget installs the new installer"
            " package, and it may also replace the launcher itself. The launcher may update"
            " itself again when it starts",
            f"winget downloads: {found['url']}",
            f"SHA-256 of that file, checked by winget: {found['sha256']}",
            "Command: " + subprocess.list2cmdline(
                winget.update_command(program.package, new)),
            "Windows may ask for administrator rights. I can't undo this update"), update)

    return Change((
        f"Look up the newest version of {program.name}. This step installs nothing",
        f"Now: installer package {before['package']}, launcher itself {before['launcher']}",
        "winget contacts the internet and downloads its package list",
        "Command: " + subprocess.list2cmdline(winget.look_up_command(program.package))),
        lambda: winget.look_up(program.package), then=plan_update)


def show(r):
    if "versions" in r:
        for version in r["versions"]:
            listed = f"version {version}" if version else "no version"
            print(f"Windows lists {listed} for {r['name']}.")
        return
    if "old" not in r:
        print(f"{r['name']}: installer package {r['package']}, launcher itself {r['launcher']}")
        return
    print(f"Read back, {r['name']}:\n"
          f"  installer package: {r['old']['package']} before, {r['new']['package']} now\n"
          f"  launcher itself:   {r['old']['launcher']} before, {r['new']['launcher']} now\n"
          "winget installs the new installer package, and it may also replace the launcher"
          " itself.\nThe launcher may update itself again when it starts.")
    if r["restart"]:
        print("Windows has to restart to finish. I did not restart it.")


def main():
    from rex import worker  # here, because the worker itself imports this file

    if len(sys.argv) == 1:
        for program in PROGRAMS:
            show(worker.run("program_version", {"program": program}))
    elif len(sys.argv) == 2 and sys.argv[1] in PROGRAMS:
        show(worker.run("program_update", {"program": sys.argv[1]}))
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
