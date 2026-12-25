"""The only PowerShell commands REX can run. All of them are fixed text in this file.

run() takes a name from COMMANDS, never a command. Nothing from a task or a model goes into
the text. PowerShell is needed because Windows offers its radio switch only to WinRT, which
Python can't call without an extra package.
"""
import os
import subprocess

from rex import files

SECONDS = 20        # PowerShell is stopped if it takes longer. It normally needs under one
PATH = os.path.join(files.known_folder("System"), "WindowsPowerShell", "v1.0", "powershell.exe")

# All the environment variables PowerShell gets. It needs only this one. Others could change
# what it does: COR_ENABLE_PROFILING and COR_PROFILER_PATH, for example, make it load a DLL.
ENVIRONMENT = (("SystemRoot", files.known_folder("Windows")),)

# Answers one word: On, Off, Disabled or Unknown (Windows' own words), none or several.
_READ = (
    "$ErrorActionPreference = 'Stop'; "
    "[void][Reflection.Assembly]::LoadWithPartialName('System.Runtime.WindowsRuntime'); "
    "[void][Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime]; "
    "$asTask = @([WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
    "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
    "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
    "$list = $asTask.MakeGenericMethod([Collections.Generic.IReadOnlyList["
    "Windows.Devices.Radios.Radio]]).Invoke($null, "
    "@([Windows.Devices.Radios.Radio]::GetRadiosAsync())).Result; "
    "$found = @($list | Where-Object { $_.Kind -eq 'Bluetooth' }); "
    "if ($found.Count -eq 0) { 'none' } elseif ($found.Count -gt 1) { 'several' } "
    "else { [string]$found[0].State }")

# These two answer: set, denied (Windows does not let apps control radios), refused, or other.
_ON = (
    "$ErrorActionPreference = 'Stop'; "
    "[void][Reflection.Assembly]::LoadWithPartialName('System.Runtime.WindowsRuntime'); "
    "[void][Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime]; "
    "$asTask = @([WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
    "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
    "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
    "$status = $asTask.MakeGenericMethod([Windows.Devices.Radios.RadioAccessStatus]); "
    "if ($status.Invoke($null, @([Windows.Devices.Radios.Radio]::RequestAccessAsync())).Result "
    "-ne 'Allowed') { 'denied'; exit }; "
    "$list = $asTask.MakeGenericMethod([Collections.Generic.IReadOnlyList["
    "Windows.Devices.Radios.Radio]]).Invoke($null, "
    "@([Windows.Devices.Radios.Radio]::GetRadiosAsync())).Result; "
    "$found = @($list | Where-Object { $_.Kind -eq 'Bluetooth' }); "
    "if ($found.Count -ne 1) { 'other'; exit }; "
    "if ($status.Invoke($null, @($found[0].SetStateAsync("
    "[Windows.Devices.Radios.RadioState]::On))).Result "
    "-eq 'Allowed') { 'set' } else { 'refused' }")

_OFF = (
    "$ErrorActionPreference = 'Stop'; "
    "[void][Reflection.Assembly]::LoadWithPartialName('System.Runtime.WindowsRuntime'); "
    "[void][Windows.Devices.Radios.Radio, Windows.System.Devices, ContentType = WindowsRuntime]; "
    "$asTask = @([WindowsRuntimeSystemExtensions].GetMethods() | Where-Object { "
    "$_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and "
    "$_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]; "
    "$status = $asTask.MakeGenericMethod([Windows.Devices.Radios.RadioAccessStatus]); "
    "if ($status.Invoke($null, @([Windows.Devices.Radios.Radio]::RequestAccessAsync())).Result "
    "-ne 'Allowed') { 'denied'; exit }; "
    "$list = $asTask.MakeGenericMethod([Collections.Generic.IReadOnlyList["
    "Windows.Devices.Radios.Radio]]).Invoke($null, "
    "@([Windows.Devices.Radios.Radio]::GetRadiosAsync())).Result; "
    "$found = @($list | Where-Object { $_.Kind -eq 'Bluetooth' }); "
    "if ($found.Count -ne 1) { 'other'; exit }; "
    "if ($status.Invoke($null, @($found[0].SetStateAsync("
    "[Windows.Devices.Radios.RadioState]::Off))).Result "
    "-eq 'Allowed') { 'set' } else { 'refused' }")

COMMANDS = {
    "read": (PATH, "-NoProfile", "-NonInteractive", "-NoLogo", "-Command", _READ),
    "On": (PATH, "-NoProfile", "-NonInteractive", "-NoLogo", "-Command", _ON),
    "Off": (PATH, "-NoProfile", "-NonInteractive", "-NoLogo", "-Command", _OFF),
}
# The one command that the guard in sandbox.py lets through before a yes, as Windows gets it.
READ_LINE = subprocess.list2cmdline(COMMANDS["read"])


def run(name):
    """Run one of COMMANDS. Return the word it printed, or None if anything went wrong."""
    try:
        process = subprocess.Popen(
            COMMANDS[name], executable=PATH, env=dict(ENVIRONMENT), stdin=subprocess.PIPE,
            stdout=subprocess.PIPE, stderr=subprocess.PIPE,
            creationflags=subprocess.CREATE_NO_WINDOW)
    except FileNotFoundError:
        return None
    with process:
        try:
            out, _ = process.communicate(timeout=SECONDS)
        except subprocess.TimeoutExpired:
            process.kill()
            process.communicate()
            return None
    return out.decode("ascii", "replace").strip() if process.returncode == 0 else None
