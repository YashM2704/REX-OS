"""The knowledge store: a local SQLite database of programs and their commands.

Scanning again updates the rows but keeps what REX measured or tested itself.

Run:  python -m rex.store        scan this computer, save, then check what was saved
"""
import json
import sqlite3
import sys
import time
from contextlib import closing

from rex import discover, passed, typelibs
from rex.capabilities import CAPABILITIES

SCHEMA = """
CREATE TABLE IF NOT EXISTS program (
    id INTEGER PRIMARY KEY,
    source TEXT NOT NULL, key TEXT NOT NULL,
    name TEXT NOT NULL, version TEXT NOT NULL, publisher TEXT NOT NULL,
    install_path TEXT NOT NULL,         -- '' when the installer recorded none
    is_component INTEGER NOT NULL,
    measured_bytes INTEGER,             -- NULL until REX has measured it
    seen INTEGER NOT NULL,
    UNIQUE (source, key));

CREATE TABLE IF NOT EXISTS library (
    id INTEGER PRIMARY KEY,
    guid TEXT NOT NULL, version TEXT NOT NULL, lcid TEXT NOT NULL,
    name TEXT NOT NULL, path TEXT NOT NULL,
    owner TEXT NOT NULL CHECK (owner IN ('program', 'windows', 'unknown')),
    program_id INTEGER REFERENCES program (id) ON DELETE SET NULL,
    error TEXT,                         -- why it did not load; NULL when it did
    seen INTEGER NOT NULL,
    UNIQUE (guid, version, lcid));

-- risk 'undeclared' means nobody has judged this command, so REX must not run it.
CREATE TABLE IF NOT EXISTS command (
    library_id INTEGER NOT NULL REFERENCES library (id) ON DELETE CASCADE,
    object TEXT NOT NULL, name TEXT NOT NULL, kind TEXT NOT NULL,
    risk TEXT NOT NULL DEFAULT 'undeclared'
        CHECK (risk IN ('undeclared', 'read', 'write', 'destructive')),
    works INTEGER CHECK (works IN (0, 1)),  -- NULL until a probe has tried it
    seen INTEGER NOT NULL,
    PRIMARY KEY (library_id, object, name, kind)) WITHOUT ROWID;

-- What REX itself can do: a copy of the list in capabilities.py. No default for risk.
CREATE TABLE IF NOT EXISTS capability (
    name TEXT PRIMARY KEY,
    description TEXT NOT NULL,
    input_schema TEXT NOT NULL,
    risk TEXT NOT NULL CHECK (risk IN ('read', 'write', 'destructive')),
    tier INTEGER NOT NULL CHECK (tier IN (1, 2, 3)));

-- Did each capability pass its test on this computer? Only for the code in fingerprint.
CREATE TABLE IF NOT EXISTS test_result (
    capability TEXT PRIMARY KEY,
    fingerprint TEXT NOT NULL,
    passed INTEGER NOT NULL CHECK (passed IN (0, 1)),
    reason TEXT,                        -- why it failed
    tested_at TEXT NOT NULL);
"""

# A new version or folder makes the old measurement wrong, so it is cleared.
SAVE_PROGRAM = """
INSERT INTO program (source, key, name, version, publisher, install_path, is_component, seen)
VALUES (?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (source, key) DO UPDATE SET
    measured_bytes = CASE WHEN version = excluded.version
        AND install_path = excluded.install_path THEN measured_bytes END,
    name = excluded.name, version = excluded.version, publisher = excluded.publisher,
    install_path = excluded.install_path, is_component = excluded.is_component,
    seen = excluded.seen
"""

SAVE_LIBRARY = """
INSERT INTO library (guid, version, lcid, name, path, owner, program_id, error, seen)
VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
ON CONFLICT (guid, version, lcid) DO UPDATE SET
    name = excluded.name, path = excluded.path, owner = excluded.owner,
    program_id = excluded.program_id, error = excluded.error, seen = excluded.seen
RETURNING id
"""

SAVE_COMMAND = """
INSERT INTO command (library_id, object, name, kind, seen) VALUES (?, ?, ?, ?, ?)
ON CONFLICT DO UPDATE SET seen = excluded.seen
"""


def database():
    """Where REX's database is: what passed.DATABASE names at this moment. It is the only
    name for it, so a test that points it at a throwaway file never reaches the real one."""
    return passed.DATABASE


def connect(path=None):
    """Open REX's database: by default the one that database() names."""
    path = database() if path is None else path
    path.parent.mkdir(exist_ok=True)
    db = sqlite3.connect(path)
    db.execute("PRAGMA foreign_keys = ON")
    columns = [row[1] for row in db.execute("PRAGMA table_info(capability)")]
    if columns and "tier" not in columns:  # an older REX made it; it is only a copy
        db.execute("DROP TABLE capability")
    db.executescript(SCHEMA)
    passed.clean(db, {c.name for c in CAPABILITIES.values()
                      if c.risk == "write" and not c.files_only})
    current = {(c.name, c.description, json.dumps(c.input_schema), c.risk, c.tier)
               for c in CAPABILITIES.values()}
    if current != set(db.execute("SELECT * FROM capability")):  # no write when nothing changed
        with db:
            db.execute("DELETE FROM capability")
            db.executemany("INSERT INTO capability VALUES (?, ?, ?, ?, ?)", current)
    return db


def _owner(library, programs):
    """Who owns a library: 'program', 'windows' or 'unknown', and for a program its source and
    key, else None and None."""
    who = typelibs.owner(library, programs)
    if who == "Windows":
        return "windows", None, None
    return ("program", who.source, who.key) if who else ("unknown", None, None)


def save(db, programs, loaded, failed):
    """Write one scan. All of it is saved, or none of it."""
    with db:
        scan = db.execute("SELECT coalesce(max(seen), 0) + 1 FROM program").fetchone()[0]
        db.executemany(SAVE_PROGRAM, [
            (p.source, p.key, p.name, p.version, p.publisher, p.install_path, p.is_component, scan)
            for p in programs])
        ids = {(source, key): i for i, source, key in
               db.execute("SELECT id, source, key FROM program")}
        for lib, error in [*((lib, None) for lib in loaded), *failed]:
            owner, source, key = _owner(lib, programs)
            program_id = ids[source, key] if owner == "program" else None
            library_id = db.execute(SAVE_LIBRARY, (
                lib.guid, lib.version, lib.lcid, lib.name, lib.path, owner, program_id, error,
                scan)).fetchone()[0]
            db.executemany(SAVE_COMMAND, [(library_id, c.object, c.name, c.kind, scan)
                                          for c in loaded.get(lib, ())])
        for table in ("command", "library", "program"):  # no longer on this computer
            db.execute(f"DELETE FROM {table} WHERE seen < ?", (scan,))


def differences(db, programs, loaded, failed):
    """Read everything back. Return {table: number of rows that differ from the scan}."""
    saved_programs = {discover.Program(*row[:6], bool(row[6])) for row in db.execute(
        "SELECT source, key, name, version, publisher, install_path, is_component FROM program")}
    saved_libraries = set(db.execute(
        "SELECT guid, l.version, lcid, l.name, path, owner, p.source, p.key, error"
        " FROM library l LEFT JOIN program p ON p.id = program_id"))
    saved_commands = set(db.execute(
        "SELECT guid, l.version, lcid, object, c.name, kind"
        " FROM command c JOIN library l ON l.id = library_id"))
    libraries = {(x.guid, x.version, x.lcid, x.name, x.path, *_owner(x, programs), error)
                 for x, error in [*((x, None) for x in loaded), *failed]}
    commands = {(x.guid, x.version, x.lcid, c.object, c.name, c.kind)
                for x, found in loaded.items() for c in found}
    return {"program": len(saved_programs ^ set(programs)),
            "library": len(saved_libraries ^ libraries),
            "command": len(saved_commands ^ commands)}


def main():
    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    start = time.perf_counter()
    desktop, _, missing = discover.desktop_programs()
    programs = desktop + discover.store_apps()
    loaded, failed, _, _ = typelibs.scan()
    scanned = time.perf_counter()
    with closing(connect()) as db:
        save(db, programs, loaded, failed)
    saved = time.perf_counter()

    for label, reason in missing:
        print(f"LOCATION NOT READ: {label}: {reason}")
    with closing(connect()) as db:  # a new connection, so this reads the file itself
        wrong = differences(db, programs, loaded, failed)
        for table, count in wrong.items():
            rows = db.execute(f"SELECT count(*) FROM {table}").fetchone()[0]
            print(f"{table:<10}{rows:>6} rows   {count} differ from the scan")
        rows = db.execute("SELECT count(*) FROM capability").fetchone()[0]
        print(f"{'capability':<10}{rows:>6} rows   (what REX itself can do)")
        measured = db.execute("SELECT count(measured_bytes) FROM program").fetchone()[0]
        tested = db.execute("SELECT count(works) FROM command").fetchone()[0]
    print(f"Programs measured: {measured}. Commands tested: {tested}.")
    print(f"Scan {scanned - start:.1f}s, save {saved - scanned:.1f}s, "
          f"{database().stat().st_size / 2**20:.1f} MB, {database()}")
    if any(wrong.values()):
        sys.exit("SAVE FAILED: the database does not match the scan")


if __name__ == "__main__":
    main()
