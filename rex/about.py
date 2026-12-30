"""Ask about a file or folder: how big, which language, how is the code structured?

Run:  python -m rex.about size C:\\path\\to\\file.py
      python -m rex.about language C:\\path\\to\\folder
      python -m rex.about structure --wait 5      about "this file": switch window first
Add --raw to see each status the worker sends. The answer is shown and not saved.
"""
import sys
import time

from rex import files, look, refer, store, worker

QUESTIONS = {"size": "path_size", "language": "path_language", "structure": "file_structure"}


def readable(size):
    return f"{size / 2**20:,.1f} MB" if size >= 2**20 else f"{size / 2**10:,.1f} KB"


def show(question, r):
    print(r["path"])
    if r.get("unreadable"):
        print(f"  At least. Windows did not let me read {r['unreadable']} items")
    if question == "size":
        print(f"  {r['bytes']:,} bytes ({readable(r['bytes'])}), files: {r['files']:,}")
    elif question == "language":
        print("  Source files found here:")
        for name, x in r["languages"].items():
            print(f"    {name:<16}{readable(x['bytes']):>12}   files: {x['files']:,}")
        print(f"  Other files: {r['other_files']:,}. Judged by file extension")
    else:
        how = "exact" if r["exact"] else "close, not exact: found by text patterns"
        print(f"  {r['language']}, {r['lines']:,} lines ({how})")
        for part in ("classes", "functions", "modules"):
            names = r[part]
            more = f" and {len(names) - 8:,} more" if len(names) > 8 else ""
            print(f"  {part.capitalize():<10}{len(names):>6,}  {', '.join(names[:8])}{more}")
        print(f"  {'Awaits':<10}{r['awaits']:>6,}")


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    words = [a for a in sys.argv[1:] if a != "--raw"]
    if not words or words[0] not in QUESTIONS:
        sys.exit(__doc__)
    question, rest = words[0], words[1:]
    if rest and rest[0] != "--wait":
        path = files.full_path(" ".join(rest))
    else:
        time.sleep(float(rest[1]) if len(rest) > 1 else 0)
        found = refer.this_file(look.window(), look.explorer_tabs())
        if isinstance(found, refer.Ask):
            sys.exit("\n".join([found.question, *(f"  {p}" for p in found.options)]))
        path = found.path
    store.connect().close()  # makes sure the database exists; nothing about the file goes in
    for status in worker.statuses(worker.start(QUESTIONS[question], {"path": path},
                                               store.database())):
        if "--raw" in sys.argv:
            print(status)
    if status["status"] == "done":
        show(question, status["result"])
    elif status["status"] == "no_answer":
        print(status["reason"])
    else:
        sys.exit(f"The job {status['status']}. {status['reason']}")


if __name__ == "__main__":
    main()
