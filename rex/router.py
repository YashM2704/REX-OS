"""Turn a typed request into one job from the registry. Fixed rules, no model.

It only decides. It runs nothing and saves nothing. The answer is one of:
    Job      every word was understood, and exactly one job fits
    Guess    REX is not sure: a question, with the jobs it could be (maybe none)
    Nothing  no job is started, and why

Each rule needs its action and its object, such as "turn on" and "Bluetooth". A word that no
rule knows makes it a guess, so "turn on Bluetooth tomorrow" is a question and not a job.
"""
import difflib
import re
import unicodedata
from dataclasses import dataclass
from datetime import date, timedelta

from rex.files import full_path

# Checked before anything else, on the words as typed. The spelling fix never sees these.
STOP = re.compile(r"\b(?:not|never|without|cannot|donot|dnt|\w+n't"
                  r"|(?:do|does|did|ca|wo|is|are|was|should|would|could|must)nt)\b")
STOP_WORDS = "not", "dont", "don't", "never", "cannot", "without"
STOPPED = 'Your request has "{}" in it, so I started nothing. Say only what I should do.'

FILLER = """a an the my me i we you u your it its please pls plz kindly can could would will want need
 like to for hey hi hello ok okay rex now just thanks thank tell so there of also""".split()
GREETING = "please", "pls", "plz", "hey", "hi", "hello", "ok", "okay", "rex"
FILLER_PHRASES = ("on this computer", "on my computer", "on my pc", "on this pc", "on my laptop",
                  "on this laptop", "right now", "for me", "thank you")

BLUETOOTH = "bluetooth", "blue tooth", "bt"
SWITCH = "turn", "switch", "put", "set", "make", "change", "use", "go"
ON, OFF = ("on", "enable", "activate", "start"), ("off", "disable", "deactivate", "stop")
ASKS = ("is", "am", "are", "was", "were", "do", "does", "did", "have", "has", "check", "status",
        "state", "whether", "enabled", "disabled", "if", "or", "which", "what", "whats", "what's", "how", "show", "list",
        "find", "see", "where", "wheres", "where's", "give", "get", "all", "that", "in", "on",
        "any", "turned", "switched")
QUESTION = ("is", "are", "was", "did", "does", "has", "which", "what", "whats", "what's", "when",
            "why", "how")
MAY = "can", "could", "will", "would", "should", "shall", "may"   # a question, unless "you"
# The only question words that "is it on?" and "which version?" can answer.
STATE = ("is", "are", "am", "check", "status", "state", "whether", "if", "or", "enabled",
         "disabled", "turned", "switched", "see", "in", "that")
VERSION_ASKS = ("is", "are", "which", "what", "whats", "what's", "show", "check", "do", "does",
                "have", "see", "that")
MODES = "mode", "theme", "colours", "colors"
SYSTEM = "apps and windows", "windows and apps", "windows", "system", "computer", "laptop", "pc"
EPIC = "epic games launcher", "epic game launcher", "epic launcher", "epic games", "epic"
ORTHIX = ("orthix",)
UPDATE = "update", "upgrade"
NEWEST = "latest version", "newest version", "latest", "newest"
INSTALL = "pip install", "install"
PACKAGE = ("python package", "pip package", "package", "python", "library", "module", "with pip",
           "using pip", "from pypi")
VERSION = "version", "installed"
SIZE = ("how big", "how large", "size", "how much disk space", "how much space",
        "how much storage", "measure")
SIZE_WORDS = ("take up", "takes up", "take", "takes", "taking", "use", "uses", "using",
              "folder", "file", "program", "app", "application")
FREE = "free", "left", "available", "remaining"
LANGUAGE = ("programming languages", "programming language", "language", "languages")
WRITTEN = "written", "coded", "code", "program", "file", "folder", "project"
STRUCTURE = "structure", "classes", "functions", "class", "function", "imports", "modules"
INSIDE = "inside", "and", "many", "code", "file"
FILES = "files", "file", "documents", "document", "docs"
USED = ("worked on", "working on", "work on", "opened", "changed", "edited", "modified", "used",
        "touched", "worked with", "did i open", "did i change", "did i edit", "did i use",
        "did i work on")
OPENED = "opened", "used", "touched", "did i open", "did i use"
RECENT = "recently", "recent"
MOST = ("most disk space", "most space", "most storage", "biggest", "largest")
THINGS = ("files", "file", "folders", "folder", "programs", "program", "applications",
          "application", "apps", "app", "things", "thing", "items", "or", "and", "disk", "space",
          "drive", "inside")
WRITE = "write", "type", "save", "create", "make", "note down"
NOTE = "text file", "notepad", "note", "txt", "file"
NOTE_WORDS = ("open", "and", "save", "in", "into", "new", "as", "on", "with", "saying", "says",
              "that", "text", "called", "named", "name", "desktop", "file", "note", "notepad",
              "then", "write", "create", "make")
CAPITALS = ("in all capitals", "in capital letters", "in capitals", "in capital", "in all caps",
            "in caps", "in uppercase")
THIS = ("this file", "that file", "selected file", "current file", "this folder", "that folder",
        "selected folder", "current folder", "this")
THIS_FOLDER = tuple(words for words in THIS if "folder" in words)
PLACES = {"downloads folder": "Downloads", "downloads": "Downloads", "desktop folder": "Desktop",
          "desktop": "Desktop", "documents folder": "Documents", "pictures folder": "Pictures",
          "pictures": "Pictures", "videos folder": "Videos", "music folder": "Music",
          # Only after "in": these are also words for kinds of files.
          "in documents": "Documents", "in my documents": "Documents", "in videos": "Videos",
          "in my videos": "Videos", "in music": "Music", "in my music": "Music"}
# What may follow a path that has no quotation marks. Any other word may be a part of the path.
AFTER_PATH = {*"today yesterday last past this on from since in is was written take takes use uses"
              " please pls plz for right now thanks thank changed edited modified".split()}
QUOTE_IT = "Is that the whole path? If it has a space in it, put the path in quotation marks."
DAYS = "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
PERIODS = ("day before yesterday", "today", "yesterday", "this week", "last week", "past week",
           "this month", "last month")
SPELLED = {word for phrases in (
    FILLER, BLUETOOTH, SWITCH, ON, OFF, ASKS, MODES, SYSTEM, EPIC, ORTHIX, UPDATE, NEWEST, INSTALL,
    PACKAGE, VERSION, SIZE, SIZE_WORDS, FREE, LANGUAGE, WRITTEN, STRUCTURE, INSIDE, FILES, USED,
    RECENT, MOST, THINGS, WRITE, NOTE, NOTE_WORDS, CAPITALS, THIS, PLACES, DAYS, PERIODS,
    ("light", "dark", "last", "past", "days"),
    # Known, so that they are never "corrected" into a job. REX can't do any of these.
    ("uninstall", "reinstall", "remove", "delete", "downgrade", "unchanged", "unused", "untitled",
     "inactive", "disabled", "enabled")) for phrase in phrases for word in phrase.split()}
MOST_SPELLING = 40      # more unknown words than this are not typing mistakes

CAN = """No job I have fits that, so I started nothing. I can:
  - turn Bluetooth on or off, or switch light and dark mode
  - list files you opened or changed, for example last week
  - say how big a file, folder or program is, and what takes the most space
  - say which programming language a file is in, and what its structure is
  - save a text file on the Desktop
  - update Epic Games Launcher, or install the Python package orthix"""


@dataclass(frozen=True)
class Job:
    name: str       # a name from CAPABILITIES
    input: dict
    says: str       # what REX understood, in plain words


@dataclass(frozen=True)
class Guess:
    question: str
    jobs: tuple = ()


@dataclass(frozen=True)
class Nothing:
    reason: str


class Unsure(Exception):
    """A look-up can't give one answer: Unsure(question, full paths to choose from)."""
    def __init__(self, question, options=()):
        super().__init__(question)
        self.question, self.options = question, options


@dataclass(frozen=True)
class _Found:
    job: Job
    left: tuple         # words that this rule did not understand
    sure: bool = True


@dataclass(frozen=True)
class _Word:
    text: str
    low: str
    kind: str           # word, quote or path
    start: int          # where text is in the request
    end: int
    quoted: bool = False


_TOKENS = re.compile(r'"(?P<quote>[^"]*)"|\u201c(?P<curly>[^\u201d]*)\u201d'
                     r'|(?P<drive>\b[c-hj-z]:? drive\b|\bdrive (?:[c-hj-z]\b:?|i:))'
                     r'|(?P<path>(?:\b[a-z]:(?![^\s\\/".,;!?)])|\\\\)[^\s"]*)|(?P<word>[^\s(]\S*)', re.I)


def _plain(text):
    """The same text, letter for letter, with one kind of apostrophe."""
    return re.sub("[\u2018\u2019\u02bc\u2032\u00b4`]", "'", text)


def _words(text):
    words = []
    for match in _TOKENS.finditer(_plain(text)):
        kind = match.lastgroup
        start, end = match.span(kind)
        found, quoted = text[start:end], kind in ("quote", "curly")
        if quoted:
            kind = "path" if re.match(r"[a-zA-Z]:($|[\\/])|\\\\", found) else "quote"
        elif kind == "drive":
            kind, found = "path", re.search(r"\b[c-z]\b", found, re.I)[0].upper() + ":"
        elif kind == "path":
            found = found.rstrip(".,;!?")
            while found.endswith(")") and found.count(")") > found.count("("):
                found = found[:-1].rstrip(".,;!?")
        else:
            left = found.lstrip(",;:!?()\"\u201c\u201d")      # not a dot: ".env" is a name
            start += len(found) - len(left)
            found = left.rstrip(".,;:!?()\"\u201c\u201d")
        if found or quoted:
            words.append(_Word(found, _plain(found).lower(), kind, start,
                               end if quoted else start + len(found), quoted))
    return words


def _cut_path(words):
    """Is there a path without quotation marks that may go on after a space?"""
    return any(a.kind == "path" and not a.quoted and len(a.text) > 3 and b.kind == "word"
               and b.low not in AFTER_PATH and not re.fullmatch(r"\d{4}-\d\d-\d\d", b.low)
               for a, b in zip(words, words[1:]))


class _Rest:
    """The words of a request that a rule has not used yet."""
    def __init__(self, words):
        self.words = list(words)
        low = [w.low for w in self.words if w.low not in GREETING] + ["", ""]
        self.asking = low[0] in QUESTION or low[0] in MAY and low[1] not in ("you", "u")
        self.any = {w.low for w in self.words}      # to skip most phrases quickly

    def take(self, *phrases):
        """Remove the first of these phrases that is there, longest first. Return it."""
        for phrase in sorted(phrases, key=lambda p: -len(p.split())):
            parts = phrase.split()
            if parts[0] not in self.any:
                continue
            for i in range(len(self.words) - len(parts) + 1):
                here = self.words[i:i + len(parts)]
                if all(w.kind == "word" and w.low == p for w, p in zip(here, parts)):
                    self.words[i:i + len(parts)] = [None]   # keeps the gap, so words on both
                    self.words = [w or _GAP for w in self.words]    # sides don't join up
                    return phrase
        return None

    def drop(self, *phrases):
        taken = []
        while phrase := self.take(*phrases):
            taken.append(phrase)
        return taken

    def path(self):
        for i, word in enumerate(self.words):
            if word.kind == "path":
                self.words[i] = _GAP
                return full_path(word.text)
        return None

    def this_what(self):
        """The word after "this", if REX can't tell what it is: "this program", for example."""
        for word, after in zip(self.words, self.words[1:]):
            if (word.low == "this" and after.kind == "word"
                    and after.low not in {"file", "folder", *AFTER_PATH, *FILLER}):
                return after.low
        return None

    def has_path(self):
        return any(w.kind == "path" for w in self.words)

    def left(self):
        return tuple(w.text for w in self.words if w is not _GAP and (
            w.kind != "word" or w.low not in FILLER))


_GAP = _Word("", "", "gap", -1, -1)


def _day(day):
    return f"{day:%a} {day.day} {day:%b %Y}"


def _bluetooth(rest, look):
    if not rest.take(*BLUETOOTH):
        return None
    switch = rest.take(*SWITCH)
    on, off = rest.take(*ON), rest.take(*OFF)
    switch = switch or (on or off) not in (None, "on", "off")   # "enable" says it all
    if switch and rest.asking:      # a question is never an order
        rest.drop(*STATE)
        return _Found(Job("bluetooth_state", {}, "Say whether Bluetooth is on"), rest.left(), False)
    asks = rest.drop(*STATE) if not switch else ()
    if set(asks) & {"status", "state"}:
        rest.drop("what", "whats", "what's", "show")
    if set(asks) - {"in", "or", "that", "see", *(() if on or off else ("is", "are", "am"))}:
        return _Found(Job("bluetooth_state", {}, "Say whether Bluetooth is on"), rest.left())
    if bool(on) == bool(off):
        return Guess("Should Bluetooth be on or off?") if switch or on else None
    state = "on" if on else "off"
    return _Found(Job("bluetooth_set", {"state": state}, f"Turn Bluetooth {state}"), rest.left(),
                  bool(switch))


def _theme(rest, look):
    light, dark = rest.take("light"), rest.take("dark")
    mode = rest.take(*MODES)
    apps = (light or dark) and not mode and rest.take("apps", "app")   # REX sets both, so ask
    system = (light or dark) and not mode and not apps and rest.take(*SYSTEM)
    if not mode and not apps and not system:
        return None
    clear = mode or system and "windows" in system      # "the laptop light" may be a lamp
    if mode == "mode" and not light and not dark:
        return None         # airplane mode, for example
    switch, off = rest.take(*SWITCH, *ON), rest.take(*OFF)
    rest.drop(*SYSTEM)
    asks = () if switch and switch != "on" else rest.drop(*STATE)
    if set(asks) - {"in", "or", "that", "see"}:
        if not light and not dark:
            rest.drop("which", "what", "whats", "what's")
        return _Found(Job("theme_state", {}, "Say whether light or dark mode is on"), rest.left())
    if switch and switch != "on":
        rest.drop("on")
        if rest.asking:
            rest.drop(*STATE)
            return _Found(Job("theme_state", {}, "Say whether light or dark mode is on"),
                          rest.left(), False)
    if not light and not dark:
        return Guess("Which one, light mode or dark mode?") if (
            switch and not rest.left()) else None
    if light and dark:
        return Guess("Which one, light mode or dark mode? I set apps and Windows together.")
    want = "light" if bool(light) != bool(off) else "dark"
    return _Found(Job("theme_set", {"apps": want, "windows": want},
                      f"Switch apps and Windows to {want} mode"), rest.left(),
                  bool(switch) and switch != "on" and not off and bool(clear))


def _other_switch(rest, look):
    switch, state = rest.take("turn", "switch"), rest.take("on", "off")
    enable = rest.take("enable", "disable", "activate", "deactivate")
    if not (switch and state or enable) or not rest.left():
        return None
    return Nothing("The only things I can switch so far are Bluetooth, and light or dark mode."
                   " I started nothing.")


def _update(rest, look):
    if not rest.take(*UPDATE):
        return None
    if rest.take(*EPIC):
        rest.take(*NEWEST)
        return _Found(Job("program_update", {"program": "epic"}, "Update Epic Games Launcher"),
                      rest.left(), not rest.asking)
    return Nothing("I can update only Epic Games Launcher so far. I started nothing.")


def _install(rest, look):
    if not rest.take(*INSTALL):
        return None
    if rest.take(*ORTHIX):
        rest.drop(*PACKAGE)
        return _Found(Job("package_install", {"package": "orthix"},
                          "Install the Python package orthix in its own test environment"),
                      rest.left(), not rest.asking)
    return Nothing("I can install only orthix so far. I started nothing.")


def _version(rest, look):
    if not rest.take(*VERSION):
        return None
    epic, orthix = rest.take(*EPIC), rest.take(*ORTHIX)
    rest.drop(*VERSION_ASKS, *VERSION, *PACKAGE)
    if epic:
        return _Found(Job("program_version", {"program": "epic"},
                          "Say which version of Epic Games Launcher is installed"),
                      rest.left() + ((orthix,) if orthix else ()))
    if orthix:
        return _Found(Job("package_version", {"package": "orthix"},
                          "Say which version of orthix is installed"), rest.left())
    return Nothing("I can say the version of only Epic Games Launcher and orthix so far."
                   " I started nothing.")


def _place(rest, look, this=THIS):
    """The full path the user means, or None. "this file" asks look, which may be unsure."""
    if path := rest.path():
        return path
    if "this" in this and (noun := rest.this_what()):
        raise Unsure(f"Which one is this {noun}? I know only this file and this folder.")
    if words := rest.take(*this):
        return look.this(folder="folder" in words)
    if (name := rest.take(*PLACES)):
        rest.take("folder")
        return look.folder(PLACES[name])
    return None


def _about_path(rest, look, name, says):
    """A job about one file or folder. rest: the action has been taken already."""
    try:
        path = _place(rest, look)
    except Unsure as unsure:
        return Guess(unsure.question, tuple(
            Job(name, {"path": path}, says.format(path)) for path in unsure.options))
    if path:
        return _Found(Job(name, {"path": path}, says.format(path)), rest.left())
    return None


WHICH_FILE = ('Which file? Type its full path, in quotation marks if it has spaces. Or select it in'
              ' File Explorer, press the shortcut again and type "this file".')


def _ask_which(rest):
    """Ask only if nothing else was named, or something that looks like a file name."""
    left = rest.left()
    if not left or len(left) == 1 and re.search(r"\w\.\w{1,5}$", left[0]):
        return Guess(WHICH_FILE)
    return None


def _size(rest, look):
    if not rest.take(*SIZE):
        return None
    if rest.take("this program", "this app", "this application"):
        return Guess("Which program? Type its name.")
    words = [w for w in rest.words if w is not _GAP]
    small = {*FILLER, *SIZE_WORDS, "what's", "whats", "what", "is", "are", "does", "do", "check",
             "show", "up"}
    while words and words[0].low in small:
        words.pop(0)
    while words and words[-1].low in small:
        words.pop()
    name = " ".join(w.text for w in words)      # small words inside a name stay
    if rest.has_path() or name.lower() in PLACES or _Rest(rest.words).take(*THIS):
        if rest.take(*FREE, *MOST):
            return None
        rest.drop(*(small - {*FILLER, *SIZE_WORDS}), "take up", "takes up")
        found = _about_path(rest, look, "path_size", "Measure how big this is: {}")
        if isinstance(found, _Found):
            rest.drop(*SIZE_WORDS)
            return _Found(found.job, rest.left())
        return found
    if not name or len(words) == 1 and re.search(r"\w\.\w{1,5}$", name):
        return Guess(WHICH_FILE)
    if name.lower() in (*FREE, *MOST):
        return None
    try:
        programs = look.programs(name)
    except Unsure as unsure:
        return Guess(unsure.question)
    jobs = tuple(Job("program_size", {"program_id": number}, f"Measure how big {full} is")
                 for number, full in programs[:8])
    if not jobs and rest.take(*FREE, *MOST):
        return None
    if not jobs:
        return Nothing(f'I know no program called "{name}". For a file or folder, type its full'
                       " path. I started nothing.")
    whole = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", programs[0][1], re.I)
    if len(programs) == 1 and whole:
        return _Found(jobs[0], ())
    more = f" There are {len(programs) - 8} more." if len(programs) > 8 else ""
    return Guess(f"Which program do you mean?{more}", jobs)


def _language(rest, look):
    if not rest.take(*LANGUAGE):
        return None
    found = _about_path(rest, look, "path_language", "Say which programming language this is in: {}")
    rest.drop(*(set(ASKS) - {"how", "where", "wheres", "where's"}), *WRITTEN)
    if isinstance(found, _Found):
        return _Found(found.job, rest.left())
    return found or _ask_which(rest)


def _structure(rest, look):
    if not rest.drop(*STRUCTURE):
        return None
    found = _about_path(rest, look, "file_structure",
                        "List the classes, functions and modules in this file: {}")
    rest.drop(*ASKS, *INSIDE)
    if isinstance(found, _Found):
        return _Found(found.job, rest.left())
    return found or _ask_which(rest)


def _period(rest, today):
    """(first day, last day) that the words name, or None. Both days count."""
    for i in range(len(rest.words) - 2):
        a, n, b = rest.words[i:i + 3]
        if a.low in ("last", "past") and re.fullmatch(r"[1-9]\d{0,2}", n.low) and b.low == "days":
            rest.words[i:i + 3] = [_GAP]
            return today - timedelta(days=int(n.low) - 1), today
    for i, word in enumerate(rest.words):
        if re.fullmatch(r"\d{4}-\d\d-\d\d", word.low):
            try:
                day = date.fromisoformat(word.low)
            except ValueError:
                return None
            rest.words[i] = _GAP
            return day, day
    name = rest.take(*PERIODS)
    this = rest.take(*(f"this {day}" for day in DAYS)) if not name else None
    if this:
        day = today + timedelta(days=DAYS.index(this[5:]) - today.weekday())
        return (day, day) if day <= today else None
    if not name:
        name = rest.take(*(f"last {day}" for day in DAYS), *DAYS)
        if not name:
            return None
        back = (today.weekday() - DAYS.index(name.split()[-1])) % 7 or 7
        return (today - timedelta(days=back),) * 2
    monday, first = today - timedelta(days=today.weekday()), today.replace(day=1)
    before = first - timedelta(days=1)
    return {"today": (today, today),
            "yesterday": (today - timedelta(days=1),) * 2,
            "day before yesterday": (today - timedelta(days=2),) * 2,
            "this week": (monday, today),
            "last week": (monday - timedelta(days=7), monday - timedelta(days=1)),
            "past week": (today - timedelta(days=6), today),
            "this month": (first, today),
            "last month": (before.replace(day=1), before)}[name]


def _recent(rest, look):
    today = look.today()
    used, recent = rest.take(*USED), rest.take(*RECENT)
    start = rest.take("since", "from")
    period = _period(rest, today)
    if not period and recent:
        period = today - timedelta(days=6), today
    if not period:
        noun = rest.take(*FILES)
        rest.drop(*ASKS, *USED, "last")
        ask = noun and used and not rest.has_path() and not rest.left()
        return Guess("From when? For example: today, last week, last 7 days, or 2026-12-14."
                     ) if ask else None
    folders, question = (None,), None
    copy = _Rest(rest.words)
    if copy.path() or copy.take(*FILES) or used:    # so it is about files
        try:
            folders = (_place(rest, look, THIS_FOLDER),)
        except Unsure as unsure:
            folders, question = unsure.options, unsure.question
    if not (rest.take(*FILES) or used):
        return None
    rest.drop(*ASKS, *USED, *FILES, "folder", "during", "and")
    periods = [period]
    if start and period[1] < today:
        until_now = period[0], today
        if start == "since":
            periods = [until_now]
        elif period[0] == period[1]:        # "from Monday": only Monday, or since then?
            periods, question = [period, until_now], question or "Only that day, or until today?"
    jobs = tuple(_files_job(folder, *each) for folder in folders for each in periods)
    if question:
        return Guess(question + _not_understood(rest.left()), jobs)
    if folders[0] and used in OPENED:
        return Guess("I can't tell which files were opened in one folder, only which were changed"
                     f" there. Do you want that?{_not_understood(rest.left())}", jobs)
    return _Found(jobs[0], rest.left())


def _files_job(folder, first, last):
    days = _day(first) if first == last else f"{_day(first)} to {_day(last)}"
    dates = {"first_day": first.isoformat(), "last_day": last.isoformat()}
    if folder:
        return Job("changed_files", {"folder": folder, **dates},
                   f"List files changed in {folder}: {days}")
    return Job("recent_files", dates, f"List files opened or changed: {days}")


def _largest(rest, look):
    if not rest.take(*MOST):
        return None
    says = "Show what takes the most space in {}"
    try:
        place = _place(rest, look)
    except Unsure as unsure:
        return Guess(unsure.question, tuple(
            Job("largest_items", {"folder": path}, says.format(path)) for path in unsure.options))
    rest.drop(*ASKS, *THINGS, "take up", "takes up", "take", "takes", "taking", "use", "uses",
              "using", "up")
    if place:
        return _Found(Job("largest_items", {"folder": place}, says.format(place)), rest.left())
    return None if rest.left() else Guess("Which drive or folder? For example: D:")


_TEXT = re.compile(     # text without quotation marks: from "write" to "in a file", for example
    r"\b(?:write|type|saying|says)\s+(.+?)(?=,?\s+(?:and\s+|then\s+)+save\s+(?:it|this|that|the|as|to"
    r"|in|on)\b|,?\s+(?:and\s+)?(?:then\s+)?(?:in|into|to|on|as|save|called|named)\s+"
    r"(?:(?:a|an|the|my|it|new|all|to)\s+)*(?:note|notepad|text file|file|desktop"
    r"|capitals?|caps|uppercase|called|named|\"?\S+\.txt)\b|$)", re.I | re.S)


def _note_name(words):
    """The word or quote that names the file, None, or a Guess if two could be the name."""
    for before, after in zip(words, words[1:]):
        if before.low in ("called", "named") and before.kind == "word" and after.kind != "path":
            return after
    files = [w for w in words if w.kind != "path" and w.low.endswith(".txt")]
    for i, word in enumerate(words):
        if word in files:
            back = i - 1
            while back >= 0 and words[back].low in ("a", "the", "my", "new", "text", "file", "note"):
                back -= 1
            if back >= 0 and words[back].low in ("in", "into", "to", "as"):
                return word
    files = [w for w in files if not re.search(r"\s", w.text)]
    if len(files) > 1:
        return Guess("Which one is the file's name? Say, for example: called hello.txt")
    return files[0] if files else None


def _note(rest, look, text):
    """Return (result, where the note's own text is), because other rules must not read it."""
    words = [w for w in rest.words if w is not _GAP]
    name = _note_name(words)
    verb = rest.take(*WRITE)
    if not verb:
        return None, None
    if isinstance(name, Guess):
        return name, None
    quotes, span = [w for w in words if w.quoted and w is not name], None
    if len(quotes) == 1:
        span = quotes[0].start, quotes[0].end
    elif not quotes and (found := _TEXT.search(_plain(text))):
        span = found.span(1)
        if name and span[0] <= name.start < span[1]:
            span = None
    rest.words = [w for w in rest.words
                  if w is not name and not (span and span[0] <= w.start and w.end <= span[1])]
    if any(w.low in ("folder", "this") for w in rest.words) or not name and not rest.take(*NOTE):
        return None, None
    if len(quotes) > 1:
        return Guess("Which part is the text? Put only the text in quotation marks."), None
    if verb in ("save", "create", "make") and quotes and (
            quotes[0].kind == "path" or re.search(r"^\S.*\.\w{1,5}$", quotes[0].text)):
        return Nothing("I can't copy or save a file that exists already. I can only save new text"
                       " in a new .txt file. I started nothing."), span
    content = text[slice(*span)] if span else ""
    if not content.strip():
        return Guess("What should I write in it? Put the text in quotation marks."), None
    if not name:
        return Guess("What should the file be called? Add, for example: called hello.txt"), span
    file = name.text if name.low.endswith(".txt") else f"{name.text}.txt"
    content = content.upper() if rest.take(*CAPITALS) else content
    rest.drop(*NOTE_WORDS)
    job = Job("desktop_note", {"name": file, "text": content},
              f"Save a new text file on the Desktop, called {file}, with exactly this text:"
              f" {content}")
    if file != name.text and re.search(r"\.\w{1,5}$", name.text):
        return Guess(f'I can save only .txt files. Do you mean the name "{file}"?'
                     f"{_not_understood(rest.left())}", (job,)), span
    return _Found(job, rest.left(), sure=bool(quotes)), span


RULES = (_bluetooth, _theme, _update, _install, _version, _size, _language, _structure, _recent,
         _largest, _other_switch)


def _not_understood(words):
    more = " and more" if len(words) > 8 else ""
    return f" I did not understand: {', '.join(words[:8])}{more}" if words else ""


def _match(words, look, text):
    def fresh(span=None):
        rest = _Rest(w for w in words if not (span and span[0] <= w.start and w.end <= span[1]))
        for phrase in FILLER_PHRASES:
            rest.take(phrase)
        return rest
    note, span = _note(fresh(), look, text)
    if _cut_path(fresh(span).words):
        return Guess(QUOTE_IT)
    results = [note] + [rule(fresh(span), look) for rule in RULES]
    found = [r for r in results if isinstance(r, _Found)]
    clean = [r for r in found if r.sure and not r.left]
    if len(clean) == 1:
        return clean[0].job
    if len(clean or found) > 1:
        lost = [w for w in found[0].left if all(w in r.left for r in found)
                and w.lower() not in ("and", *SWITCH)]      # the other job explains these
        return Guess("I'm not sure, or you asked for more than one job. I do one at a time. Which"
                     f" one?{_not_understood(lost)}", tuple(r.job for r in clean or found))
    if found:
        return Guess(f"Do you mean this?{_not_understood(found[0].left)}", (found[0].job,))
    for kind in (Guess, Nothing):
        for result in results:
            if isinstance(result, kind):
                return result
    return Nothing(CAN)


def _near(word, words, cutoff):
    swapped = [w for w in sorted(words) if sorted(w) == sorted(word)]   # "trun" for "turn"
    return swapped or difflib.get_close_matches(word, sorted(words), 1, cutoff)


def _spell(words, skip):
    """Fix typing mistakes. Return (words, what was changed). The result is only ever a guess.

    skip: where the text of a note is. That is the user's own text, so it stays as it is.
    """
    unknown = [w for w in words if w.kind == "word" and len(w.low) >= 4 and w.low.isalpha()
               and w.low not in SPELLED
               and not (skip and skip[0] <= w.start and w.end <= skip[1])]
    if len(unknown) > MOST_SPELLING:
        return words, []
    fixes = {}
    for word in unknown:
        near = _near(word.low, SPELLED, 0.8)
        if near and not _near(word.low, STOP_WORDS, 0.7):   # it may be a mistyped "dont"
            fixes[word] = near[0]
    return ([_Word(fixes[w], fixes[w], "word", w.start, w.end) if w in fixes else w for w in words],
            [f'"{w.text}" as "{right}"' for w, right in fixes.items()])


def route(text, look):
    """What REX should do with this request. look: the look-ups, see Look in rex/front.py."""
    typed = "".join(c for c in unicodedata.normalize("NFKC", _plain(text))
                    if unicodedata.category(c) != "Cf").lower()
    if stop := STOP.search(typed):
        return Nothing(STOPPED.format(stop[0]))
    words = _words(text)
    if not words:
        return Nothing("You typed nothing.")
    answer = _match(words, look, text)
    if isinstance(answer, Job):
        return answer
    fixed, changes = _spell(words, _note(_Rest(words), look, text)[1])
    if changes:
        second = _match(fixed, look, text)
        read = f"I read {', '.join(changes)}."
        if isinstance(second, Job):
            return Guess(f"{read} Do you mean this?", (second,))
        if isinstance(second, Guess):
            return Guess(f"{read} {second.question}", second.jobs)
        if second != Nothing(CAN):
            return second
    return answer
