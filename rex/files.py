"""Exact answers about files and folders: size, language and structure. No model.

These functions read only, and return what they find. They save nothing: a list of the
files you asked about is a history, and that is an open decision (Appendix C, 1).
"""
import ast
import os
import re
import stat
import time
import warnings
from collections import Counter
from dataclasses import dataclass
from typing import Callable

from win32com.shell import shell

PROGRESS_SECONDS = 0.5
NAME_SURROGATE = 0x20000000  # set on links that point to another place
LARGEST_SOURCE = 50 * 2**20  # a source file bigger than this is refused, to protect memory

LANGUAGES = {
    "Python": "py pyw pyi", "JavaScript": "js mjs cjs jsx", "TypeScript": "ts mts cts tsx",
    "C": "c", "C or C++ header": "h", "C++": "cpp cc cxx hpp hh hxx", "C#": "cs",
    "Java": "java", "Kotlin": "kt kts", "Go": "go", "Rust": "rs", "Ruby": "rb", "PHP": "php",
    "Swift": "swift", "Dart": "dart", "Lua": "lua", "Perl": "pl pm", "R": "r",
    "Visual Basic": "vb vbs bas", "PowerShell": "ps1 psm1 psd1", "Batch": "bat cmd",
    "Shell": "sh bash", "SQL": "sql", "HTML": "html htm", "CSS": "css scss less",
    "Vue": "vue", "Svelte": "svelte",
}
BY_EXTENSION = {"." + e: name for name, all_ in LANGUAGES.items() for e in all_.split()}


class NoAnswer(Exception):
    """REX looked and does not know. The message is what the user is told."""


@dataclass(frozen=True)
class Change:
    """One change, worked out but not made yet. The worker shows lines, then calls apply.

    Rule: every apply must read the result back afterwards, and raise an error if it is not
    exactly what the lines said. The first real change of a setting counts as its test, so
    without this check a change that did nothing would be recorded as passed.
    An apply may raise NoAnswer only if it has changed nothing.
    """
    lines: tuple        # exactly what will change, in words the user can check
    apply: Callable     # makes the change, checks it and returns the result. Takes no input
    paths: tuple = ()   # every file it will touch
    notepad: bool = False   # afterwards, open the one file in Notepad. The worker does it
    then: Callable = None   # then(result) plans the next Change, which gets its own window
                            # and code. Not for changes that are tested without a yes
    warns: bool = False     # its lines warn of something, so it is always shown and asked,
                            # with at least the quick yes, even at level 1


def full_path(text):
    """What the user typed, as a full path. "D:" means the whole drive.

    Windows itself reads "D:" as "the current folder on D:", which is not what people mean.
    """
    text = text.strip().strip('"')
    return text.upper() + "\\" if re.fullmatch("[A-Za-z]:", text) else os.path.abspath(text)


def known_folder(name):
    """Ask Windows where one of its own folders is, for example "Desktop". It can be moved."""
    return shell.SHGetKnownFolderPath(getattr(shell, f"FOLDERID_{name}"), 0, None)


def long_path(folder):
    """The same folder, written so that Windows opens paths longer than 260 characters."""
    folder = os.path.abspath(folder)
    return folder if folder.startswith("\\\\") else "\\\\?\\" + folder


def walk(folder, counts):
    """Yield (name, info) for every file. Links are not followed.

    A file with several names (hard links) is given once. counts collects the number of
    folders and of items Windows would not let us read.
    """
    root = long_path(folder)
    seen, waiting = set(), [root]
    while waiting:
        current = waiting.pop()
        try:
            names = os.listdir(current)
        except OSError as error:
            if current == root:
                raise NoAnswer(f"I can't open the folder {folder}: {error.strerror}")
            counts["unreadable"] += 1
            continue
        for name in names:
            path = os.path.join(current, name)
            try:
                info = os.lstat(path)
            except OSError:
                counts["unreadable"] += 1
                continue
            if info.st_reparse_tag & NAME_SURROGATE:
                continue
            if stat.S_ISDIR(info.st_mode):
                counts["folders"] += 1
                waiting.append(path)
                continue
            if info.st_nlink > 1:
                if (info.st_dev, info.st_ino) in seen:
                    continue
                seen.add((info.st_dev, info.st_ino))
            yield name, info


def census(folder, report):
    """Return (bytes by extension, files by extension, counts) for a whole folder."""
    size, files, counts = Counter(), Counter(), Counter(folders=0, unreadable=0)
    last = time.monotonic()
    for name, info in walk(folder, counts):
        extension = os.path.splitext(name)[1].lower()
        size[extension] += info.st_size
        files[extension] += 1
        if time.monotonic() - last >= PROGRESS_SECONDS:
            last = time.monotonic()
            report(bytes=size.total(), files=files.total())
    return size, files, counts


def measure_folder(folder, report):
    size, files, counts = census(folder, report)
    return {"bytes": size.total(), "files": files.total(), **counts}


def _check(path):
    if not os.path.isabs(path):
        raise NoAnswer("I need the full path, starting with the drive letter")
    if not os.path.exists(path):
        raise NoAnswer(f"There is nothing at {path}")


def path_size(db, task_input, report):
    path = task_input["path"]
    _check(path)
    if os.path.isdir(path):
        return {"path": path, **measure_folder(path, report)}
    return {"path": path, "bytes": os.stat(path).st_size, "files": 1, "folders": 0,
            "unreadable": 0}


def path_language(db, task_input, report):
    """Which languages, by file extension. The contents are not read."""
    path = task_input["path"]
    _check(path)
    if os.path.isdir(path):
        size, files, counts = census(path, report)
    else:
        extension = os.path.splitext(path)[1].lower()
        size, files = Counter({extension: os.stat(path).st_size}), Counter({extension: 1})
        counts = {"folders": 0, "unreadable": 0}
    languages = {}
    for extension in files:
        if extension in BY_EXTENSION:
            entry = languages.setdefault(BY_EXTENSION[extension], {"bytes": 0, "files": 0})
            entry["bytes"] += size[extension]
            entry["files"] += files[extension]
    if not languages:
        raise NoAnswer("I found no source code here, going by the file extensions. A finished "
                       "program usually does not show which language it was written in")
    return {"path": path, "unreadable": counts["unreadable"],
            "languages": dict(sorted(languages.items(), key=lambda x: -x[1]["bytes"])),
            "other_files": files.total() - sum(x["files"] for x in languages.values())}


def python_structure(source):
    """Exact: Python's own parser reads the file. The code is never run."""
    try:
        with warnings.catch_warnings():
            warnings.simplefilter("ignore")
            tree = ast.parse(source)
    except (SyntaxError, ValueError) as error:
        raise NoAnswer(f"This is not valid Python 3.11, so I can't read its structure: {error}")
    classes, functions, modules, awaits = [], [], set(), 0
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef):
            classes.append((node.lineno, node.name))
        elif isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            functions.append((node.lineno, node.name))
        elif isinstance(node, ast.Import):
            modules.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            modules.add("." * node.level + (node.module or ""))
        elif isinstance(node, ast.Await):
            awaits += 1
    return {"exact": True, "classes": [name for _, name in sorted(classes)],
            "functions": [name for _, name in sorted(functions)],
            "modules": sorted(modules), "awaits": awaits}


# Comments, strings and /patterns/ can contain words that look like code.
JS_NOT_CODE = re.compile(r"""
    (?P<comment>//[^\n]*|/\*.*?\*/)
  | (?P<string>"(?:[^"\\\n]|\\.)*"|'(?:[^'\\\n]|\\.)*')
  | (?P<template>`(?:[^`\\]|\\.)*`)
  | (?P<pattern>(?:(?<=[=(,:\[!&|?{};\n])|(?<=\breturn))[ \t]*
        /(?![/*])(?:[^/\\\n\[]|\\.|\[(?:[^\]\\\n]|\\.)*\])+/[a-z]*)
""", re.VERBOSE | re.DOTALL)
JS_CLASS = re.compile(r"(?<![\w$.])class(?:\s+(?!extends\b)([\w$]+))?(?:\s+extends\b[^{;]*)?\s*\{")
JS_FUNCTION = re.compile(r"(?<![\w$.])function\s*\*?\s*([\w$]+)\s*[(<]")
JS_AWAIT = re.compile(r"(?<![\w$.])await(?![\w$]|\s*[:=,)])")
JS_MODULE = re.compile(r'(?<![\w$.])(?:require\s*\(|import\s*\(|import|from)\s*"(\d+)"')
JS_IN_TEMPLATE = re.compile(r"\$\{([^{}]*)\}")


def javascript_structure(source):
    """Close, not exact: found by text patterns, because there is no parser to hand."""
    strings = []

    def hide(match):
        """Replace a string by its number, so its words are not mistaken for code."""
        if match["string"]:
            strings.append(match[0][1:-1])
            return f'"{len(strings) - 1}"'
        if match["template"]:  # the parts inside ${ } are code
            return " ; ".join(["", *JS_IN_TEMPLATE.findall(match[0]), ""])
        return " "

    code = JS_NOT_CODE.sub(hide, source.decode("utf-8", errors="replace"))
    return {"exact": False,
            "classes": [m[1] or "(no name)" for m in JS_CLASS.finditer(code)],
            "functions": [m[1] for m in JS_FUNCTION.finditer(code)],
            "modules": sorted({strings[int(m[1])] for m in JS_MODULE.finditer(code)}),
            "awaits": len(JS_AWAIT.findall(code))}


READERS = {"Python": python_structure, "JavaScript": javascript_structure,
           "TypeScript": javascript_structure}


def file_structure(db, task_input, report):
    path = task_input["path"]
    _check(path)
    if os.path.isdir(path):
        raise NoAnswer("That is a folder. I can read the structure of one file at a time")
    language = BY_EXTENSION.get(os.path.splitext(path)[1].lower())
    if language not in READERS:
        raise NoAnswer(f"I can only read the structure of {', '.join(READERS)} files so far")
    if os.path.getsize(path) > LARGEST_SOURCE:
        raise NoAnswer(f"This file is over {LARGEST_SOURCE // 2**20} MB, too big for me to read")
    with open(path, "rb") as file:
        source = file.read()
    return {"path": path, "language": language, "bytes": len(source),
            "lines": len(source.splitlines()), **READERS[language](source)}
