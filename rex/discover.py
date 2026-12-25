"""Discovery stage 1: list the programs installed on this computer.

Reads only. Two sources:
  - the registry "Uninstall" keys (desktop programs)
  - Get-AppxPackage (Microsoft Store apps)

Run:  python -m rex.discover          totals
      python -m rex.discover --list   totals, then every program
"""
import json
import subprocess
import sys
import winreg
from dataclasses import dataclass

UNINSTALL = r"SOFTWARE\Microsoft\Windows\CurrentVersion\Uninstall"

# (label, hive, view). The 32-bit view is what Windows stores under WOW6432Node.
HIVES = [
    ("HKLM", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_64KEY),
    ("HKLM-32bit", winreg.HKEY_LOCAL_MACHINE, winreg.KEY_WOW64_32KEY),
    ("HKCU", winreg.HKEY_CURRENT_USER, 0),
]

# SignatureKind is turned into text here, because ConvertTo-Json writes it as a number.
APPX_COMMAND = (
    "$ErrorActionPreference = 'Stop';"
    "[Console]::OutputEncoding = [Text.Encoding]::UTF8;"
    "ConvertTo-Json -Compress @(Get-AppxPackage | Select-Object Name, Version, Publisher,"
    " InstallLocation, PackageFullName, IsFramework,"
    " @{n='Kind'; e={[string]$_.SignatureKind}})"
)


@dataclass(frozen=True)
class Program:
    source: str         # HKLM, HKLM-32bit, HKCU or Store
    key: str            # the entry's own ID; (source, key) is unique
    name: str
    version: str
    publisher: str
    install_path: str   # empty when the installer did not record one
    is_component: bool  # Windows or the installer marks it as a part, not a program


def _values(key):
    count = winreg.QueryInfoKey(key)[1]
    return {name: data for name, data, _ in (winreg.EnumValue(key, i) for i in range(count))}


def desktop_programs():
    """Return (programs, skipped, missing).

    skipped: entries that have no name or cannot be read.
    missing: whole locations that do not exist or cannot be opened on this computer.
    """
    programs, skipped, missing = [], [], []
    for label, hive, view in HIVES:
        try:
            root = winreg.OpenKey(hive, UNINSTALL, 0, winreg.KEY_READ | view)
        except OSError as error:
            missing.append((label, str(error)))
            continue
        with root:
            for i in range(winreg.QueryInfoKey(root)[0]):
                key = winreg.EnumKey(root, i)
                try:
                    with winreg.OpenKey(root, key) as entry:
                        v = _values(entry)
                except OSError as error:
                    skipped.append((label, key, str(error)))
                    continue

                def text(field):
                    return str(v.get(field) or "").strip()

                if not text("DisplayName"):
                    skipped.append((label, key, "no name"))
                    continue
                programs.append(Program(
                    label, key, text("DisplayName"), text("DisplayVersion"), text("Publisher"),
                    text("InstallLocation").strip('"'),
                    v.get("SystemComponent") == 1 or bool(v.get("ParentKeyName"))))
    return programs, skipped, missing


def store_apps():
    result = subprocess.run(
        ["powershell.exe", "-NoProfile", "-NonInteractive", "-Command", APPX_COMMAND],
        capture_output=True, encoding="utf-8", timeout=60)
    if result.returncode != 0:
        raise RuntimeError(f"Get-AppxPackage failed: {result.stderr.strip()}")
    return [Program("Store", a["PackageFullName"], a["Name"], a["Version"], a["Publisher"],
                    a["InstallLocation"] or "", a["IsFramework"] or a["Kind"] == "System")
            for a in json.loads(result.stdout)]


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    desktop, skipped, missing = desktop_programs()
    store = store_apps()
    print(f"{'source':<12}{'entries':>8}{'names':>8}{'programs':>10}{'parts':>7}{'has path':>10}")
    for label, rows in [*((h[0], [p for p in desktop if p.source == h[0]]) for h in HIVES),
                        ("All desktop", desktop), ("Store", store)]:
        parts = sum(p.is_component for p in rows)
        print(f"{label:<12}{len(rows):>8}{len({p.name for p in rows}):>8}{len(rows) - parts:>10}"
              f"{parts:>7}{sum(bool(p.install_path) for p in rows):>10}")
    unreadable = [s for s in skipped if s[2] != "no name"]
    print(f"\nSkipped: {len(skipped) - len(unreadable)} without a name, {len(unreadable)} unreadable")
    for row in unreadable:
        print("  ", *row)
    for label, reason in missing:
        print(f"LOCATION NOT READ: {label}: {reason}")
    if "--list" in sys.argv:
        for p in sorted(desktop + store, key=lambda p: p.name.lower()):
            print(f"{'part' if p.is_component else 'program':<8} {p.source:<11} {p.name} | "
                  f"{p.version} | {p.install_path or '(no path)'}")


if __name__ == "__main__":
    main()
