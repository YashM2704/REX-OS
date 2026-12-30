"""What takes the most space on a drive or in a folder? Reads only. It cannot delete.

One file can have several names in different folders (hard links). It takes space once,
and the space is free again only when the last name is gone. So for each folder REX
shows its size, and how much of that is shared: also has a name outside the folder.
Deleting the folder would free only the rest. A few of Windows' own open files do not
say how many names they have. REX counts those as shared, so it never promises too much.

Run:  python -m rex.space D:              the biggest folders, files and programs
      python -m rex.space D: --no-names   sizes and counts only
"""
import ctypes
import heapq
import os
import shutil
import sys
import time
from collections import Counter

from rex import files
from rex.files import NAME_SURROGATE, NoAnswer, full_path, long_path

MOST = 10
FOLDER = 0x10
ONLINE_ONLY = 0x400000          # the file is in the cloud and takes no space here
SMALL = 4096                    # Windows does not compress files this small

_disk_size = ctypes.WinDLL("kernel32", use_last_error=True).GetCompressedFileSizeW
_disk_size.argtypes = [ctypes.c_wchar_p, ctypes.POINTER(ctypes.c_ulong)]
_disk_size.restype = ctypes.c_ulong


def size_on_disk(path, info):
    """The file's size, or the smaller space it really uses if it is compressed or sparse.

    Windows does not mark every compressed file, so every file is asked, not only marked ones.
    """
    if info.st_size > SMALL:
        high = ctypes.c_ulong()
        ctypes.set_last_error(0)
        low = _disk_size(path, ctypes.byref(high))
        if low != 0xFFFFFFFF or ctypes.get_last_error() == 0:
            return min(info.st_size, (high.value << 32) + low)
    return info.st_size


class Tree:
    """Every folder under root, with the space inside it.

    known: folders we know by name. Windows does not list some folders, such as the one for
    Store apps, but does let us open the known folders inside them.
    """

    def __init__(self, root, report, known=()):
        self.paths, self.parents = [root], [-1]
        self.bytes, self.files, self.shared, self.missed = [0], [0], [0], [0]
        self.big_files = []             # (size, path, how many names)
        self.unreadable, self.online_only, self.names, self.links_unknown = [], 0, 0, 0
        linked = {}                     # file ID: [size, number of names, folders]
        last, i = time.monotonic(), 0
        while i < len(self.paths):      # the list grows while we read it
            try:
                entries = os.listdir(self.paths[i])
            except OSError as error:
                if i == 0:
                    raise NoAnswer(f"I can't open {short(root)}: {error.strerror}")
                self._miss(i, self.paths[i])
                entries = []
                for folder in outermost(known, short(self.paths[i])):
                    try:
                        info = os.lstat(long_path(folder))
                        usable = (info.st_file_attributes & FOLDER
                                  and not info.st_reparse_tag & NAME_SURROGATE)
                    except FileNotFoundError:
                        usable = False  # it is not there any more
                    except OSError:
                        usable = True   # it is there; reading it will show if we may
                    if usable:
                        self._add_folder(long_path(folder), i)
            for name in entries:
                path = os.path.join(self.paths[i], name)
                try:
                    info = os.lstat(path)
                except OSError:
                    self._miss(i, path)
                    continue
                if info.st_reparse_tag & NAME_SURROGATE:
                    continue
                if info.st_file_attributes & FOLDER:
                    self._add_folder(path, i)
                    continue
                if info.st_file_attributes & ONLINE_ONLY:
                    self.online_only += 1
                    continue
                self.names += 1
                if info.st_nlink > 1:
                    entry = linked.get((info.st_dev, info.st_ino))
                    if entry:
                        entry[2].append(i)
                        continue
                    size = size_on_disk(path, info)
                    linked[info.st_dev, info.st_ino] = [size, info.st_nlink, [i]]
                else:
                    size = size_on_disk(path, info)
                    self.bytes[i] += size
                    self.files[i] += 1
                    if info.st_nlink == 0:  # Windows did not say, so do not promise it back
                        self.shared[i] += size
                        self.links_unknown += 1
                file = (size, short(path), info.st_nlink)
                if len(self.big_files) < MOST:
                    heapq.heappush(self.big_files, file)
                else:
                    heapq.heappushpop(self.big_files, file)
            i += 1
            if time.monotonic() - last >= files.PROGRESS_SECONDS:
                last = time.monotonic()
                report(files=self.names)
        self._add_up(linked)

    def _add_folder(self, path, parent):
        self.paths.append(path)
        self.parents.append(parent)
        for column in (self.bytes, self.files, self.shared, self.missed):
            column.append(0)

    def _miss(self, i, path):
        self.unreadable.append(short(path))
        self.missed[i] += 1

    def _add_up(self, linked):
        for i in range(len(self.paths) - 1, 0, -1):  # children come after their parents
            for column in (self.bytes, self.files, self.shared, self.missed):
                column[self.parents[i]] += column[i]
        for size, links, folders in linked.values():
            names_inside = Counter()
            for i in folders:
                while i != -1:
                    names_inside[i] += 1
                    i = self.parents[i]
            for i, count in names_inside.items():
                self.bytes[i] += size
                self.files[i] += 1
                if count < links:
                    self.shared[i] += size

    def item(self, i):
        return {"path": short(self.paths[i]), "bytes": self.bytes[i], "files": self.files[i],
                "shared": self.shared[i], "missed": self.missed[i]}


def short(path):
    return path.removeprefix("\\\\?\\")


def outermost(folders, parent):
    """The folders somewhere below parent, without those inside another one of them."""
    kept = []
    for folder in sorted(folders, key=len):
        lower = os.path.normcase(folder)
        if lower.startswith(os.path.normcase(parent).rstrip("\\") + "\\") and not any(
                (lower + "\\").startswith(os.path.normcase(k) + "\\") for k in kept):
            kept.append(folder)
    return kept


def largest_items(db, task_input, report):
    root = task_input["folder"]
    if not os.path.isabs(root):
        raise NoAnswer("I need the full path, starting with the drive letter")
    root = os.path.realpath(root)  # a link or a short name leads to the same real folder
    # An installer may leave a value that is not a full path. That can't be used.
    # realpath gives the full name for short forms such as C:\PROGRA~1.
    installed = [(name, os.path.realpath(full), part) for name, folder, part in db.execute(
        "SELECT name, install_path, is_component FROM program WHERE install_path <> ''")
        if os.path.isabs(full := os.path.expandvars(folder))]
    scanned = db.execute("SELECT count(*) FROM program").fetchone()[0] > 0
    tree = Tree(long_path(root), report, {folder for _, folder, _ in installed})
    top = [i for i, parent in enumerate(tree.parents) if parent == 0]
    top.sort(key=lambda i: tree.bytes[i], reverse=True)

    # Follow the biggest folder down for as long as one folder inside holds most of it.
    children, inside, here = {}, [], top[0] if top else None
    for i, parent in enumerate(tree.parents):
        children.setdefault(parent, []).append(i)
    while here in children:
        biggest = max(children[here], key=lambda i: tree.bytes[i])
        if tree.bytes[biggest] * 2 <= tree.bytes[here]:
            break
        inside.append(tree.item(biggest))
        here = biggest

    where = {os.path.normcase(short(path)): i for i, path in enumerate(tree.paths)}
    programs, not_found = {}, 0
    inside_root = os.path.normcase(root).rstrip("\\") + "\\"
    for name, folder, part in installed:
        i = where.get(os.path.normcase(folder))
        if part:
            continue
        if i is not None:
            programs.setdefault(i, []).append(name)
        elif os.path.normcase(folder).startswith(inside_root):
            not_found += 1
    apps = [{"names": sorted(names), **tree.item(i)} for i, names in programs.items()]
    apps.sort(key=lambda app: app["bytes"], reverse=True)

    drive = os.path.splitdrive(root)[0] + "\\"
    whole = os.path.normcase(os.path.normpath(root)) == os.path.normcase(drive)
    return {"folder": root, "total": tree.item(0), "names": tree.names,
            "used": shutil.disk_usage(drive).used if whole else None,
            "folders": [tree.item(i) for i in top[:MOST]], "folder_count": len(top),
            "inside": inside, "scanned": scanned,
            "programs": apps[:MOST], "program_count": len(apps),
            "programs_not_found": not_found,
            "files": [{"bytes": b, "path": p, "names": n}
                      for b, p, n in sorted(tree.big_files, reverse=True)],
            "unreadable": tree.unreadable, "online_only": tree.online_only,
            "links_unknown": tree.links_unknown}


def gb(size):
    return f"{size / 2**30:,.2f} GB" if size >= 2**30 else f"{size / 2**20:,.1f} MB"


def show(r, names=True):
    def table(title, rows, label):
        print(f"\n{title}")
        for number, row in enumerate(rows, 1):
            text = label(row) if names else f"number {number}"
            if row["missed"]:
                text += f"  (at least: {row['missed']:,} items not readable)"
            print(f"  {gb(row['bytes']):>11}  {gb(row['shared']):>11}"
                  f"  {gb(row['bytes'] - row['shared']):>11}  {row['files']:>9,}  {text}")

    total = r["total"]
    least = "at least " if total["missed"] else ""
    print(f"{r['folder']}  {least}{gb(total['bytes'])} in {total['files']:,} files"
          f" ({r['names']:,} names)")
    print("\n         Size       Shared   Would free      Files")
    table(f"Folders directly inside ({r['folder_count']:,} in all)", r["folders"],
          lambda x: x["path"])
    if r["inside"]:
        table("Most of the biggest one is in", r["inside"], lambda x: x["path"])
    if not r["scanned"]:
        print("\nPrograms: I have not scanned this computer yet. Run: python -m rex.store")
    elif r["programs"]:
        table(f"Installed programs here ({r['program_count']:,} in all)", r["programs"],
              lambda x: f"{', '.join(x['names'])}: {x['path']}")
    else:
        print("\nNo program has registered an install folder here")
    if r["programs_not_found"]:
        print(f"  Registered here, but I did not find the folder: {r['programs_not_found']:,}"
              " (it may have been removed or moved)")
    print("\nBiggest files")
    for number, f in enumerate(r["files"], 1):
        more = ("" if f["names"] == 1 else
                f"  ({f['names']} names: free only when all are deleted)" if f["names"] else
                "  (Windows did not say how many names it has, so deleting it may free nothing)")
        print(f"  {gb(f['bytes']):>11}  {f['path'] if names else f'number {number}'}{more}")

    print("\nShared: the same files also have a name outside that folder, so deleting the"
          " folder\ndoes not free them.")
    if r["online_only"]:
        print(f"Left out: {r['online_only']:,} files that are only in the cloud")
    if r["unreadable"]:
        print(f"Items Windows did not let me read: {len(r['unreadable']):,}"
              + (" (" + ", ".join(r["unreadable"][:5]) + ")" if names else ""))
    if r["links_unknown"]:
        print(f"Counted as shared, because Windows did not say how many names they have:"
              f" {r['links_unknown']:,} files.\nA file like that with several names is counted"
              " once for each name.")
    if r["used"] is not None and r["used"] < total["bytes"]:
        print(f"Windows says {gb(r['used'])} is in use, {gb(total['bytes'] - r['used'])} less than"
              " I counted. Files may have been\ndeleted while I was reading, or counted more than"
              " once.")
    elif r["used"] is not None:
        print(f"Windows says {gb(r['used'])} is in use, {gb(r['used'] - total['bytes'])} more than"
              " I counted. That is what I could not\nread, plus the space Windows needs to store"
              " the files. I can't measure the two apart.")
    print("Tier 1. Nothing was deleted or saved.")


def main():
    from rex import store, worker  # here, because the worker itself imports this file

    sys.stdout.reconfigure(encoding="utf-8", errors="backslashreplace")
    words = [a for a in sys.argv[1:] if a != "--no-names"]
    if not words:
        sys.exit(__doc__)
    store.connect().close()
    job = worker.start("largest_items", {"folder": full_path(" ".join(words))}, store.database())
    for status in worker.statuses(job):
        if status["status"] == "progress" and sys.stderr.isatty():
            print(f"\r  {status['files']:,} file names read", end="", file=sys.stderr)
    if sys.stderr.isatty():
        print("\r" + " " * 40 + "\r", end="", file=sys.stderr)
    if status["status"] != "done":
        sys.exit(status["reason"])
    show(status["result"], names="--no-names" not in sys.argv)


if __name__ == "__main__":
    main()
