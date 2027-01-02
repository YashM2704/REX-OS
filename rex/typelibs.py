"""Discovery stage 2: find what each program can be told to do.

A type library is a file in which a program lists the commands that other
programs may send it. Windows keeps a list of them under HKEY_CLASSES_ROOT\\TypeLib.
This reads the lists only. It starts no program and calls no command, so every
command found here is CLAIMED, not tested.

Run:  python -m rex.typelibs                 totals, and commands per program
      python -m rex.typelibs --failed        also list the libraries that did not load
      python -m rex.typelibs --show Range    also list the commands of one object
"""
import os
import re
import sys
import time
import winreg
from collections import Counter
from dataclasses import dataclass

import pythoncom

from rex.discover import desktop_programs

# Constants from Windows' oaidl.h
TKIND_DISPATCH, TKIND_COCLASS = 4, 5    # an object scripts can use; a creatable class
FUNCFLAG_RESTRICTED = 1                 # internal plumbing that scripts may not call
IMPLTYPEFLAG_SOURCE = 2                 # an event list: the program calls us, not we it
KINDS = {1: "method", 2: "get", 4: "set", 8: "set"}


@dataclass(frozen=True)
class Library:
    guid: str
    version: str    # hexadecimal, as Windows stores it: "2.c" means 2.12
    lcid: str       # language code, "0" for neutral
    name: str
    path: str


@dataclass(frozen=True)
class Command:
    object: str     # for example Range
    name: str       # for example AutoFit
    kind: str       # method, get or set


def _subkeys(key):
    return [winreg.EnumKey(key, i) for i in range(winreg.QueryInfoKey(key)[0])]


def _default(key, subkey):
    """The unnamed value of a subkey, or "" if there is none."""
    try:
        with winreg.OpenKey(key, subkey) as k:
            return os.path.expandvars(str(winreg.QueryValueEx(k, "")[0]))
    except FileNotFoundError:
        return ""


def registered_libraries():
    """Return (libraries, no_file). no_file lists the IDs that name no library file."""
    libraries, no_file = [], []
    with winreg.OpenKey(winreg.HKEY_CLASSES_ROOT, "TypeLib") as root:
        for guid in _subkeys(root):
            found = []
            with winreg.OpenKey(root, guid) as guid_key:
                for version in _subkeys(guid_key):
                    if not re.fullmatch(r"[0-9a-fA-F]+\.[0-9a-fA-F]+", version):
                        continue
                    with winreg.OpenKey(guid_key, version) as version_key:
                        for lcid in _subkeys(version_key):
                            path = (_default(version_key, lcid + r"\win64")
                                    or _default(version_key, lcid + r"\win32"))
                            if path and re.fullmatch(r"[0-9a-fA-F]+", lcid):
                                found.append(Library(guid, version, lcid,
                                                     _default(guid_key, version), path.strip('"')))
            libraries += found
            if not found:
                no_file.append(guid)
    return libraries, no_file


def read_commands(library):
    """Return (commands, unreadable count). Raises pythoncom.com_error if it will not load."""
    major, minor = (int(part, 16) for part in library.version.split("."))
    lib = pythoncom.LoadRegTypeLib(library.guid, major, minor, int(library.lcid, 16))
    count = lib.GetTypeInfoCount()

    events = set()
    for i in range(count):
        if lib.GetTypeInfoType(i) == TKIND_COCLASS:
            info = lib.GetTypeInfo(i)
            for j in range(info.GetTypeAttr().cImplTypes):
                if info.GetImplTypeFlags(j) & IMPLTYPEFLAG_SOURCE:
                    try:
                        source = info.GetRefTypeInfo(info.GetRefTypeOfImplType(j))
                        events.add(source.GetDocumentation(-1)[0])
                    except pythoncom.com_error:
                        pass  # the event list lives in a library that is not installed

    commands, unreadable = set(), 0
    for i in range(count):
        name = lib.GetDocumentation(i)[0]
        if lib.GetTypeInfoType(i) != TKIND_DISPATCH or name in events:
            continue
        info = lib.GetTypeInfo(i)
        attr = info.GetTypeAttr()
        for j in range(attr.cFuncs):
            try:
                func = info.GetFuncDesc(j)
                if not func.wFuncFlags & FUNCFLAG_RESTRICTED:
                    commands.add(Command(name, info.GetNames(func.memid)[0], KINDS[func.invkind]))
            except pythoncom.com_error:
                unreadable += 1
        for j in range(attr.cVars):
            commands.add(Command(name, info.GetNames(info.GetVarDesc(j).memid)[0], "get"))
    return commands, unreadable


def owner(library, programs):
    """The program whose install folder holds this library, "Windows", or None if unknown."""
    path = os.path.normcase(os.path.normpath(library.path))
    if path.startswith(os.path.normcase(os.environ["SystemRoot"]) + os.sep):
        return "Windows"
    best = None
    for p in programs:
        folder = os.path.normcase(os.path.normpath(p.install_path)) if p.install_path else ""
        if len(folder) > 3 and path.startswith(folder + os.sep):  # over 3: not a bare "C:\"
            rank = (len(folder), not p.is_component)
            if best is None or rank > best[0]:
                best = (rank, p)
    return best[1] if best else None


def scan():
    """Read every library. Return (loaded, failed, no_file, unreadable)."""
    libraries, no_file = registered_libraries()
    loaded, failed, unreadable = {}, [], 0
    for library in libraries:
        try:
            loaded[library], bad = read_commands(library)
            unreadable += bad
        except pythoncom.com_error as error:
            # A path may end in a resource number, as in "updater.exe\6".
            file = re.sub(r"\\\d+$", "", library.path)
            failed.append((library, error.strerror if os.path.exists(file) else "file is missing"))
    return loaded, failed, no_file, unreadable


def main():
    wanted = None
    if "--show" in sys.argv:
        i = sys.argv.index("--show") + 1
        if i == len(sys.argv) or sys.argv[i].startswith("--") or not sys.argv[i].strip():
            print("Give an object name, for example python -m rex.typelibs --show Range")
            return
        wanted = sys.argv[i].lower()
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    start = time.perf_counter()
    programs = desktop_programs()[0]
    loaded, failed, no_file, unreadable = scan()
    seconds = time.perf_counter() - start

    guids = {x.guid for x in loaded} | {x.guid for x, _ in failed}
    print(f"Registered library IDs   {len(guids) + len(no_file):>7}")
    print(f"  with no library file   {len(no_file):>7}")
    print(f"Library versions found   {len(loaded) + len(failed):>7}")
    print(f"  loaded                 {len(loaded):>7}")
    print(f"  did not load           {len(failed):>7}")
    for reason, n in Counter(reason for _, reason in failed).most_common():
        print(f"      {n:>3}  {reason}")
    print(f"Commands claimed         {sum(map(len, loaded.values())):>7}   (none tested yet)")
    print(f"  could not be read      {unreadable:>7}")
    print(f"Time                     {seconds:>6.1f}s\n")

    totals = {}
    for library, commands in loaded.items():
        who = owner(library, programs)
        label = who if isinstance(who, str) else who.name if who else "(owner not known)"
        libs, n = totals.get(label, (0, 0))
        totals[label] = (libs + 1, n + len(commands))
    print(f"{'libraries':>9}{'commands':>10}  program")
    for label, (libs, n) in sorted(totals.items(), key=lambda t: -t[1][1]):
        print(f"{libs:>9}{n:>10}  {label}")

    if "--failed" in sys.argv:
        for library, reason in failed:
            print(f"{reason} | {library.name} | {library.path}")
    if wanted:
        for library, commands in loaded.items():
            for c in sorted(commands, key=lambda c: (c.name, c.kind)):
                if c.object.lower() == wanted:
                    print(f"{library.name}: {c.object}.{c.name} ({c.kind})")


if __name__ == "__main__":
    main()
