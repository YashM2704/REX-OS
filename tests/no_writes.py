"""Run some code and stop it at the first attempt to write anything, anywhere.

Used by the tests as:  python -B no_writes.py "imports" "code to watch"
It sees everything Python itself does. It cannot see inside Windows' own components.
"""
import sys

STOPPED = {
    "os.mkdir", "os.rename", "os.remove", "os.rmdir", "os.link", "os.symlink", "os.truncate",
    "os.utime", "os.chmod", "sqlite3.connect", "subprocess.Popen", "tempfile.mkstemp",
    "winreg.CreateKey", "winreg.SetValue", "winreg.DeleteKey", "winreg.DeleteValue"}
OS_OPEN_WRITES = 0x1 | 0x2 | 0x8 | 0x100 | 0x200  # write, read-write, append, create, empty


def watch(event, args):
    if event == "open":
        mode, flags = args[1], args[2]
        writes = set(mode) & set("wax+") if mode else (flags or 0) & OS_OPEN_WRITES
        if writes:
            raise SystemExit(f"tried to write: {args[0]}")
    elif event in STOPPED:
        raise SystemExit(f"tried to write: {event}")


if __name__ == "__main__":
    space = {}
    exec(sys.argv[1], space)
    sys.addaudithook(watch)
    exec(sys.argv[2], space)
    print("finished without a write")
