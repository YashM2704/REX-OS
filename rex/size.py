"""How big is this program, really?

Run:  python -m rex.size 7-zip          the answer
      python -m rex.size 7-zip --raw    also show each status the worker sends
"""
import sys
from contextlib import closing

from rex import store, worker


def find(db, words):
    """Programs whose name is exactly the words, or else contains them. Parts are left out."""
    rows = db.execute("SELECT id, name FROM program WHERE NOT is_component ORDER BY name").fetchall()
    exact = [r for r in rows if r[1].lower() == words.lower()]
    return exact or [r for r in rows if words.lower() in r[1].lower()]


def save_size(path, program_id, size):
    """Save a measured size, then read it back with a new connection."""
    with closing(store.connect(path)) as db, db:
        db.execute("UPDATE program SET measured_bytes = ? WHERE id = ?", (size, program_id))
    with closing(store.connect(path)) as db:
        saved = db.execute("SELECT measured_bytes FROM program WHERE id = ?",
                           (program_id,)).fetchone()
    if saved != (size,):
        sys.exit(f"SAVE FAILED: wrote {size}, read back {saved}")


def show(name, r):
    least = "at least " if r["unreadable"] else ""
    print(f"{name}: {least}{r['bytes']:,} bytes ({r['bytes'] / 2**20:,.1f} MB)"
          f" in {r['files']:,} files\n  Folder: {r['folder']}")
    if r["shared_with"]:
        print(f"  This folder also holds {', '.join(r['shared_with'])}, so their size is in it")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    words = " ".join(a for a in sys.argv[1:] if a != "--raw")
    if not words:
        sys.exit(__doc__)
    with closing(store.connect()) as db:
        if not db.execute("SELECT 1 FROM program").fetchone():
            sys.exit("I have not scanned this computer yet. Run: python -m rex.store")
        matches = find(db, words)
    if not matches:
        sys.exit(f"I found no program called {words!r}")
    if len(matches) > 1:
        sys.exit("Which one do you mean?\n" + "\n".join(f"  {name}" for _, name in matches))

    program_id, name = matches[0]
    for status in worker.statuses(worker.start("program_size", {"program_id": program_id},
                                               store.database())):
        if "--raw" in sys.argv:
            print(status)
    if status["status"] == "no_answer":
        print(f"{name}: {status['reason']}")
    elif status["status"] != "done":
        sys.exit(f"{name}: the job {status['status']}. {status['reason']}")
    else:
        r = status["result"]
        show(name, r)
        if r["unreadable"]:
            print(f"  Not saved: Windows did not let me read {r['unreadable']} items")
        elif r["shared_with"]:
            print("  Not saved, because the folder holds more than this program")
        else:
            save_size(store.database(), program_id, r["bytes"])
            print("  Saved and checked")


if __name__ == "__main__":
    main()
