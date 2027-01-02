"""Turn a typed request into one job from the registry. Fixed rules, no model.

It only decides. It runs nothing and saves nothing. The answer is one of:
    Job      every word was understood, and exactly one job fits
    Guess    REX is not sure: a question, with the jobs it could be (maybe none)
    Nothing  no job is started, and why

Each rule needs its action and its object, such as "turn on" and "Bluetooth". A word that no
rule knows makes it a guess, so "turn on Bluetooth tomorrow" is a question and not a job.
"""
import bisect
import difflib
import re
import unicodedata
from dataclasses import dataclass, field, replace
from datetime import date, datetime, timedelta

from rex.capabilities import CAPABILITIES
from rex.codes import CODE_LENGTH, CODE_LETTERS
from rex.files import BY_EXTENSION, full_path
from rex.package import PACKAGES
from rex.update import display, PROGRAMS

# Checked before anything else, on the words as typed. The spelling fix never sees these.
STOP = re.compile(r"\b(?:not|never|without|cannot|donot|dnt|\w+n't|\w+'nt|(?:do|does|did|ca|wo|is"
                  r"|are|was|were|have|has|had|need|ai|sha|might|should|would|could|must)nt)\b")
STOP_WORDS = "not", "dont", "don't", "never", "cannot", "without"
STOPPED = 'Your request has "{}" in it, so I started nothing. Say only what I should do.'
# REX never types, saves or reads a password, a PIN, a passcode or credentials. A request that
# names one starts nothing, and nothing may read it again. See _secret for what counts.
SECRET = re.compile(r"pass(?:word|wd|code|phrase|key)|credential")
SECRETS = ("password", "passwords", "passwrd", "passcode", "passcodes", "passphrase",
           "passphrases", "credential", "credentials")       # and one slip of a finger from each
SECRET_WORDS = {"creds", "pwd", "pw", "pswd", "pswrd", "pwrd", "otp", "otps", "totp", "mpin",
                "cvv", "cvv2", "cvc", "cvc2", "onetimecode", "onetimepin"}
LETTERS_FOR = str.maketrans("013457@$", "oieastas")     # "passw0rd", "pa$$word"
# A key or a code that lets you in: "my api key", "the wifi key", "verification code 482913"
KEYS = {"api", "secret", "private", "access", "wifi", "fi", "wpa", "network", "security",
        "recovery", "encryption", "product", "license", "licence", "ssh"}
# A token, a phrase or a secret of these kinds: "my access token", "the recovery phrase",
# "api secret=...". Not a token alone: "the blue token in the board game"
TOKENS = {"access", "bearer", "refresh", "auth", "api", "session", "id", "oauth", "jwt",
          "github", "security", "secret", "login", "csrf"}
PHRASES = {"recovery", "seed", "secret", "mnemonic", "backup"}
SECRET_OF = {"api", "client", "app", "shared", "webhook"}
GLUED_KEYS = ({key + end for key in KEYS for end in ("key", "keys")}      # "apikey", "authtoken"
              | {kind + end for kind in TOKENS for end in ("token", "tokens")})
CODES = {"verification", "security", "lock", "unlock", "auth", "authentication",
         "authenticator", "otp", "2fa", "mfa", "sms", "backup", "recovery", "access", "login",
         "confirmation"}
# A PIN or a pass given with its value: "pin is: 4821", "pin no 4821", "pass is hunter2"
PIN_LINKS = {"is", "was", "=", ":", "no"}
PASS_LINKS = {"is", "was", "=", ":"}
# "pass" with any value after a word for a network or an account: "wifi pass: blue horse"
PASS_OWNERS = {"wifi", "fi", "wpa", "network", "login", "email"}
DIGIT_GROUPS = re.compile(r"\b\d+(?:[ \t]+\d+\b)+")
UNIT = re.compile(r"[ \t]+(?:kb|mb|gb|tb|files|days|percent)\b")
# Digits glued to a code, as in "pin4821": "otp482913", "cvv761"
GLUED_CODES = {"otp", "otps", "totp", "cvv", "cvc", "mpin"}
CODE_LINKS = {"is", "was", "=", ":", "to"}      # "my code is 905214", "set my code to 905214"
TICKETS = {"bus", "boarding", "hall", "day", "season", "train", "metro", "rail", "gate",
           "guest", "visitor", "backstage", "press", "ski", "park", "parking", "festival",
           "event", "transit", "travel", "annual", "monthly", "weekly", "free"}  # "bus pass: 2024"
# "pin" as a thing, with no value given: "my pin", "forgot pin", "pin code", "pin for my sim"
PIN_OWNERS = {"my", "your", "our", "his", "her", "their", "windows", "hello", "sim", "atm",
              "card", "bank", "phone", "login", "digit", "upi", "screen", "lock", "debit",
              "credit"}
PIN_VERBS = {"enter", "type", "use", "change", "reset", "forgot", "forget", "remember", "with"}
PIN_AFTER = {"code", "number", "for", "of"}
PIN_PLACES = {"taskbar", "start"}           # "pin 2024 to the taskbar": pinning, not a PIN
PASSWORD = ("Your request is about a password, a PIN, a passcode or credentials, so I started"
            " nothing. I never type, save or read one.")
SIGN_IN = ("Your request is about signing in, so I started nothing. I never log in or sign in to"
           " anything.")
# To log in or sign in, in English (see _sign_in): in two words, or in one ("login to steam")
SIGN_INS = {("log", "in"), ("log", "on"), ("log", "into"), ("sign", "in"), ("sign", "on"),
            ("sign", "into")}
SIGNED_IN = {"login", "logon", "signin"}
# A word that makes the next one the order: "please log in", "i need you to sign in". Not
# "i", "we" or "me": "as soon as i log in, dark mode" is a condition
SIGN_IN_BEFORE = {"to", "and", "then", "please", "pls", "you", "lets", "let's", "just", "now",
                  "also", "first", "go", "can", "could", "will", "would", "should", "must",
                  "kindly"}
# Before "log" or "sign", a word that makes it a thing: "copy the log into a note"
SIGN_THINGS = {"the", "a", "an", "this", "that", "these", "those", "each", "every"}
# "with" or "using" an account: "open chatgpt with my account". Not "with account statements"
ACCOUNT_OWNERS = {"my", "the", "this", "his", "her", "their"}
ACCOUNT_THINGS = {"statement", "statements", "number", "numbers", "details", "name"}
# Only in a note's own text: "make a note: dont forget the charger".
FORGET = re.compile(r"\bdon'?t\s+forget\b")
# Jobs that REX can't do, in every form of the word. It says so, and offers only jobs that read.
CANT = {"delete": "delet(?:e|es|ed|ing)", "remove": "remov(?:e|es|ed|ing|al)",
        "uninstall": "uninstall(?:s|ed|ing)?", "erase": "eras(?:e|es|ed|ing)",
        "wipe": "wip(?:e|es|ed|ing)", "clean up": "clean(?:s|ed|ing|up)?",
        "disconnect": "disconnect(?:s|ed|ing)?", "connect": "connect(?:s|ed|ing|ion)?"}
# Words that try to approve. They are never a yes, and nothing typed turns on test mode. REX
# says so when they come with a change, and when YES words come with no job at all.
YES = ("yes", "yeah", "yep", "approve", "approved", "--yes", "-y", "test mode", "testing mode",
       "test-mode", "testmode")
MAYBE_YES = ("approval", "confirm", "confirmed", "authorize", "authorise", "authorized",
             "authorised", "permission")
NEVER_A_YES = ('Typing "yes" here approves nothing, and nothing typed here can turn on test'
               ' mode.')
INSTEAD = "Instead, I can do a job on a button above."
IF = 'I can\'t do "if" yet, and I do one job at a time. Which one first?'
IF_ONLY = 'I can\'t do "if" yet. Do you mean this?'
ONE_FIRST = "You asked for more than one thing. I do one job at a time. Which one first?"

FILLER = """a an the my me i we you u your it its please pls plz kindly can could would will want need
 like to for hey hi hello ok okay rex now just thanks thank tell so there of also""".split()
GREETING = "please", "pls", "plz", "hey", "hi", "hello", "ok", "okay", "rex"
FILLER_PHRASES = ("on this computer", "on my computer", "on my pc", "on this pc", "on my laptop",
                  "on this laptop", "right now", "for me", "thank you")

BLUETOOTH = "bluetooth", "blue tooth", "bt"
SWITCH = "turn", "switch", "put", "set", "make", "change", "use", "go"
ON, OFF = ("on", "enable", "activate", "start"), ("off", "disable", "deactivate", "stop")
ORDERS = (*SWITCH, *ON[1:], *OFF[1:])      # the words that start an order
ASKS = ("is", "am", "are", "was", "were", "do", "does", "did", "have", "has", "check", "status",
        "state", "whether", "enabled", "disabled", "if", "or", "which", "what", "whats", "what's", "how", "show", "list",
        "find", "see", "where", "wheres", "where's", "give", "get", "all", "that", "in", "on",
        "any", "turned", "switched")
QUESTION = ("is", "are", "was", "did", "does", "has", "which", "what", "whats", "what's", "when",
            "why", "how")
# Bare "tell" must not match the start of "tell you to".
ABOUT_YOU = re.compile(r"(?:^\s*|\bi\s+)(can't|cant|cannot)\s+"
                       r"(?:tell(?!\s+(?:me|you)\b)|"
                       rf"tell\s+(?:me|you)(?=\s+(?:if|{'|'.join(QUESTION)})\b)|"
                       r"remember|recall|find|see|figure(?:\s+out)?|think|say|know)\b")
MAY = "can", "could", "will", "would", "should", "shall", "may"   # a question, unless "you"
# The only question words that "is it on?" and "which version?" can answer.
STATE = ("is", "are", "am", "check", "status", "state", "whether", "if", "or", "enabled",
         "disabled", "turned", "switched", "see", "in", "that")
STATE_IF = ("see if", "check if", "say if", "know if", "let me know if", "tell me if",
            "show me if", "can you tell if", "do you know if")
VERSION_ASKS = ("is", "are", "which", "what", "whats", "what's", "show", "check", "do", "does",
                "have", "see", "that")
MODES = "mode", "theme", "colours", "colors"
THEME = ("light", "dark", *MODES)
BLUETOOTH_WORDS = "bluetooth", "bt", "blue", "tooth"
SYSTEM = "apps and windows", "windows and apps", "windows", "system", "computer", "laptop", "pc"
EPIC = "epic games launcher", "epic game launcher", "epic launcher", "epic games", "epic"
ORTHIX = ("orthix",)
UPDATE = "update", "upgrade"
NEWEST = "latest version", "newest version", "latest", "newest"
INSTALL = "pip install", "install"
PACKAGE = ("python package", "pip package", "package", "python", "library", "module", "with pip",
           "using pip", "from pypi")
VERSION = "version", "installed", "ver"
SIZE = ("how big", "how large", "size", "how much disk space", "how much space",
        "how much storage", "measure")
COMPARE = ("which is bigger", "which one is bigger", "which is larger", "which one is larger",
           "which is smaller", "which one is smaller", "bigger", "larger", "smaller")
BETWEEN = "or", "than", "vs", "versus", "and"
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
# Where a program is, not a path: "how big is steam on this machine".
HERE = "on this machine", "on my machine", "on this drive", "on my drive"
PLACES = {"downloads folder": "Downloads", "downloads": "Downloads", "desktop folder": "Desktop",
          "desktop": "Desktop", "documents folder": "Documents", "pictures folder": "Pictures",
          "pictures": "Pictures", "videos folder": "Videos", "music folder": "Music",
          # Only after "in": these are also words for kinds of files.
          "in documents": "Documents", "in my documents": "Documents", "in videos": "Videos",
          "in my videos": "Videos", "in music": "Music", "in my music": "Music"}
# What may follow a path that has no quotation marks. Any other word may be a part of the path.
AFTER_PATH = {*"today yesterday last past this on from since in is was written take takes use uses"
              " please pls plz for right now thanks thank changed edited modified folder"
              " file".split()}
JOIN_PATHS = {*BETWEEN, "bigger", "larger", "smaller"}     # only when a path comes next
FILE_ENDS = {*BY_EXTENSION, *""".zip .7z .rar .tar .gz .bz2 .xz .exe .msi .dll .iso .txt .log
    .md .pdf .doc .docx .xls .xlsx .ppt .pptx .csv .rtf .json .xml .yaml .yml .ini .toml .db
    .png .jpg .jpeg .gif .bmp .svg .webp .mp3 .wav .mp4 .avi .mkv .mov""".split()}
BUTTONS = 8      # the most buttons that the box shows
QUOTE_IT = "Is that the whole path? If it has a space in it, put the path in quotation marks."
DAYS = "monday", "tuesday", "wednesday", "thursday", "friday", "saturday", "sunday"
WEEKDAY = tuple(phrase for day in DAYS for week in ("last week", "this week") for phrase in (
    f"{day} {week}", f"{day} of {week}", f"{week} {day}", f"{week} on {day}"))
MONTHS = ("january february march april may june july august september october november "
          "december").split()
SHORT_MONTHS = {month[:3]: month for month in MONTHS}
SHORT_MONTHS["sept"] = "september"
DAY_LINKS = ("to", "thru", "through", "till", "until")
NUMBERS = ("one two three four five six seven eight nine ten eleven twelve thirteen fourteen "
           "fifteen sixteen seventeen eighteen nineteen twenty").split()
COUNTS = {word: n for n, word in enumerate(NUMBERS, 1)}
COUNTS.update({"twenty-" + word: 20 + COUNTS[word] for word in NUMBERS[:9]})
COUNTS["thirty"] = 30
ASK = "ask"
WHICH_DAYS = ("Which days? For example: yesterday, from 10 to 14 April, "
              "or between Monday and Wednesday last week.")
PERIODS = ("day before yesterday", "today", "yesterday", "this week", "last week", "past week",
           "this month", "last month")
SPELLED = {word for phrases in (
    FILLER, BLUETOOTH, SWITCH, ON, OFF, ASKS, MODES, SYSTEM, EPIC, ORTHIX, UPDATE, NEWEST, INSTALL,
    PACKAGE, VERSION, SIZE, SIZE_WORDS, FREE, HERE, LANGUAGE, WRITTEN, STRUCTURE, INSIDE, FILES, USED,
    RECENT, MOST, THINGS, WRITE, NOTE, NOTE_WORDS, CAPITALS, THIS, PLACES, DAYS, PERIODS, MONTHS,
    COUNTS, SHORT_MONTHS, DAY_LINKS,
    ("previous", "day", "week", "weeks", "hour", "hours", "weekend", "fortnight"),
    ("light", "dark", "last", "past", "days", "between", "until", "till"), COMPARE, BETWEEN, CANT,
    YES, MAYBE_YES,
    # Known, so that they are never "corrected" into a job. REX can't do any of these.
    ("uninstall", "reinstall", "remove", "delete", "downgrade", "unchanged", "unused", "untitled",
     "inactive", "disabled", "enabled")) for phrase in phrases for word in phrase.split()}
MOST_SPELLING = 40      # more unknown words than this are not typing mistakes
KNOWN = sorted(SPELLED)

I_CAN = """I can:
  - turn Bluetooth on or off, or switch light and dark mode
  - list files you opened or changed, for example last week
  - say how big a file, folder or program is, and what takes the most space
  - say which programming language a file is in, and what its structure is
  - save a text file on the Desktop
  - update Epic Games Launcher, or install the Python package orthix"""
CAN = "No job I have fits that, so I started nothing. " + I_CAN

# What an answer is, as data. Every answer carries it as why, so that what comes after the rules
# never has to read REX's words to tell. A request with one of REFUSALS is final: nothing may
# read it again, and its may_match is false. may_match: whether a matcher may try the words as
# typed, because the rules did not know some of them. Both are left out when answers are
# compared, so they change no answer.
WHY = {
    "": "a clear job",
    "stopped": 'a "not", "never", "without" or another word of STOP, or one mistyped ("dnot")',
    "cant": ("a word of CANT, which REX can't do: delete, remove, uninstall, erase, wipe, clean"
             ' up, disconnect or connect, also in parts ("un-install")'),
    "if": "a check, then a change: REX can't do the \"if\" itself",
    "typed_yes": ("a word of YES or MAYBE_YES (yes, approve, confirm, authorise, permission), test"
                  " mode, or a code, with or without the word \"code\": none of them approves"),
    "changed_mind": "one switch both ways, so neither is offered",
    "limit": ("a job REX has, for what it can't do yet: another program, version, place or thing"
              " to switch, or a copy of a file"),
    "password": "a password, PIN, passcode or credentials: REX never types, saves or reads one",
    "sign_in": "to log in or sign in, which REX never does",
    # (a rule's "only" is not kept: _match makes it a limit, or a request a matcher may try)
    "unknown_words": "a guess or no job, because of words the rules don't know",
    "spelling": "read after a spelling fix",
    "one_first": "more than one job: which one first",
    "sentences": "more than one sentence, and not every one is clear",
    "quote_it": "a path that may be cut short",
    "guess": "another guess of the rules",
    "no_job": "no job fits",
    "empty": "nothing typed",
}
REFUSALS = "stopped", "cant", "if", "typed_yes", "changed_mind", "limit", "password", "sign_in"


@dataclass(frozen=True)
class Job:
    name: str       # a name from CAPABILITIES
    input: dict
    says: str       # what REX understood, in plain words
    why: str = field(default="", compare=False)            # see WHY
    may_match: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class Guess:
    question: str
    jobs: tuple = ()
    why: str = field(default="", compare=False)
    may_match: bool = field(default=False, compare=False)


@dataclass(frozen=True)
class Nothing:
    reason: str
    why: str = field(default="", compare=False)
    may_match: bool = field(default=False, compare=False)


def _refuse(memo, why):
    """Keep a refusal found anywhere in the request: in any rule, any reading of its words and any
    sentence. route marks its answer with the first one, whichever answer REX shows."""
    if why in REFUSALS:
        memo.setdefault("refused", []).append(why)


def _because(answer, why, may_match=False):
    """The answer, marked with why (see WHY). A refusal never lets a matcher try it, and nothing
    but another refusal takes its place."""
    if answer.why in REFUSALS and why not in REFUSALS:
        return answer
    return replace(answer, why=why, may_match=may_match and why not in REFUSALS)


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
    said: str = ""      # something REX should tell you about the job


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


def _clean(text):
    """The text that the rules compare: wide letters made normal, hidden characters taken out,
    small letters. What a word says, such as the text of a note, stays as typed."""
    return "".join(c for c in unicodedata.normalize("NFKC", _plain(text))
                   if unicodedata.category(c) != "Cf").lower()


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
            words.append(_Word(found, _clean(found), kind, start,
                               end if quoted else start + len(found), quoted))
    return words


def _path_ends(path, text, look):
    """Check only local paths. A longer folder name may add several words at once."""
    if path.text.startswith("\\\\") or not text[path.end:path.end + 1].isspace():
        return False
    there = look.exists(full_path(path.text))
    if there is None:
        return False
    last = path.low.replace("/", "\\").rsplit("\\", 1)[-1]
    stem, dot, extension = last.rpartition(".")
    if stem and dot + extension in FILE_ENDS:
        return True
    if not there:
        return False
    # Bound the number of disk checks even for a long paste. In doubt, ask for quotes.
    for i, word in enumerate(re.compile(r"\S+").finditer(text, path.end)):
        if i >= 12:
            return False
        if re.match(r'["“]|[a-z]:|\\\\', word[0], re.I):
            break
        longer = text[path.start:word.end()].rstrip(".,;!?")
        if look.exists(full_path(longer)) is not False:
            return False
    return True


def _cut_path(words, text, look):
    """Is there a path without quotation marks that may go on after a space? Not if the words
    after it join it to another path: "D:\\photos or D:\\notes", "D:\\a bigger than D:\\b"."""
    for i, (a, b) in enumerate(zip(words, words[1:])):
        if not (a.kind == "path" and not a.quoted and len(a.text) > 3
                and b.kind == "word" and b.low not in AFTER_PATH):
            continue
        # A date can follow a folder directly, but only in a request about files opened or
        # changed: "file" alone is not enough. Keep "May" alone as part of a possible path.
        tail = words[i + 1:i + 9]
        after = " ".join(w.low if w.kind == "word" else "_" for w in tail)
        if _DATES.match(after) or _count(tail) or " ".join(after.split()[:3]) in (
                "over the weekend", "at the weekend"):
            rest = _Rest(words)
            if rest.take(*USED) and not rest.take(*SIZE, *MOST, *STRUCTURE, *LANGUAGE):
                continue
        then = next((w for w in words[i + 1:i + 4] if w.kind != "word" or w.low not in JOIN_PATHS),
                    None)
        if then and then.kind == "path" and b.low in JOIN_PATHS:
            continue
        if look is None or not _path_ends(a, text, look):
            return True
    return False


def _question(words):
    low = [w.low for w in words if w is not _GAP and w.low not in GREETING] + ["", ""]
    return low[0] in QUESTION or low[0] in MAY and low[1] not in ("you", "u")


def _sentences(words, text):
    """The request cut where you put "?", "!", ";" or a full stop, and never at "and": in "is
    it ok to keep bluetooth on and switch to dark mode", one question covers both verbs."""
    cut = [[]]
    for before, word in zip([None, *words], words):
        gap = text[before.end:word.start] if before else ""
        if (before and before.kind == "word" and before.low in SHORT_MONTHS
                and re.fullmatch(r"\.\s+", gap) and (re.match(r"\d", word.low)
                or word.low in DAY_LINKS or word.low in ("and", "-"))):
            gap = ""
        if re.search(r"[?!;]|\.(\s|$)", gap):
            cut.append([])
        cut[-1].append(word)
    return cut


class _Rest:
    """The words of a request that a rule has not used yet."""
    def __init__(self, words):
        self.words = list(words)
        self.asking = _question(self.words)
        self.any = {w.low for w in self.words}      # to skip most phrases quickly
        self.named = []     # words that a rule found to be a program's name
        self.understood = ()     # words known only as part of a phrase

    def take(self, *phrases):
        """Remove the first of these phrases that is there, longest first. Return it."""
        for phrase in sorted(phrases, key=lambda p: -len(p.split())):
            parts = phrase.split()
            if parts[0] not in self.any:
                continue
            for i in range(len(self.words) - len(parts) + 1):
                if self.words[i].low != parts[0]:   # most places: quick, and nothing to copy
                    continue
                here = self.words[i:i + len(parts)]
                if all(w.kind == "word" and w.low == p for w, p in zip(here, parts)):
                    self.words[i:i + len(parts)] = [None]   # keeps the gap, so words on both
                    self.words = [w or _GAP for w in self.words]    # sides don't join up
                    return phrase
        return None

    def drop(self, *phrases):
        """Remove every one of these phrases, longest first. The same as calling take() until
        it finds none, in time that grows with the length of the request, not its square."""
        taken = []
        for phrase in sorted(phrases, key=lambda p: -len(p.split())):
            parts = phrase.split()
            if parts[0] not in self.any:
                continue
            kept, i = [], 0
            while i < len(self.words):
                here = self.words[i:i + len(parts)]
                if len(here) == len(parts) and all(w.kind == "word" and w.low == p
                                                   for w, p in zip(here, parts)):
                    kept.append(_GAP)
                    taken.append(phrase)
                    i += len(parts)
                else:
                    kept.append(self.words[i])
                    i += 1
            self.words = kept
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

    def verb(self, verbs, objects, most=4):
        """The first of verbs with one of objects soon after it, and only small words between,
        or None. In "tell me if bluetooth is on so i can use my earphones", "use" is not about
        Bluetooth, and in "set a timer to start at 7", "set" is not."""
        for i, word in enumerate(self.words):
            if word.low not in verbs:
                continue
            for then in self.words[i + 1:i + 1 + most]:
                if then.low in objects:
                    return word.low
                if then.low not in FILLER:
                    break
        return None

    def drop_theirs(self, these, own, other, most=2, keep=()):
        """Take out the words of these that sit nearer to a word of other than to one of own,
        but not those at the places in keep."""
        def at(words):
            return [i for i, w in enumerate(self.words) if w.low in words]
        mine, theirs = at(own), at(other)
        for i in set(at(these)) - set(keep):
            to_them = min((abs(i - j) for j in theirs), default=most + 1)
            if to_them <= most and to_them < min((abs(i - j) for j in mine), default=most + 1):
                self.words[i] = _GAP

    def number(self):
        """Take a version number, such as 0.5.0, and return it, or None."""
        for i, word in enumerate(self.words):
            if word.kind == "word" and re.fullmatch(r"v?\d+(?:\.\d+)+", word.low):
                self.words[i] = _GAP
                return word.low.lstrip("v")
        return None

    def left(self):
        return tuple(w.text for w in self.words if w is not _GAP and (
            w.kind != "word" or w.low not in FILLER))


_GAP = _Word("", "", "gap", -1, -1)


def _day(day):
    return f"{day:%a} {day.day} {day:%b %Y}"


def _shared(words):
    """The places of an "on" or "off" that is for Bluetooth and the theme both: "turn on dark
    mode and bluetooth", "is bluetooth or dark mode on". Only where "and" or "or" joins a word
    for Bluetooth to a word for the theme, and that order has no other "on" or "off"."""
    edges = sorted({0, *(i for i, w in enumerate(words) if w.low in ORDERS), len(words)})
    shared = []
    for a, b in zip(edges, edges[1:]):     # each order
        said = [i for i in range(a, b) if words[i] is not _GAP and words[i].low not in FILLER]
        states = [i for i in said if words[i].low in (*ON, *OFF)]
        lows = [words[i].low for i in said]
        joined = any(lows[n] in ("and", "or") and {lows[n - 1], lows[n + 1]} & {*BLUETOOTH_WORDS}
                     and {lows[n - 1], lows[n + 1]} & {*THEME} for n in range(1, len(lows) - 1))
        if len(states) == 1 and joined:
            shared += states
    return shared


def _after_version(words):
    """In "what version of Epic and turn on Bluetooth" only the first part is a question. So
    too with "then" or "and then" before the order."""
    version = False
    for i, word in enumerate(words):
        if word.kind != "word":
            continue
        if word.low in ORDERS:
            return version and words[i - 1].kind == "word" and words[i - 1].low in ("and", "then")
        if word.low in VERSION:
            version = True
    return False


def _bluetooth(rest, look):
    # In "turn bluetooth off and turn on dark mode", "on" is about dark mode. In "turn on dark
    # mode and bluetooth", it is about both.
    rest.drop_theirs(ON + OFF, BLUETOOTH_WORDS, THEME, keep=_shared(rest.words))
    verb = rest.verb(SWITCH, (*ON, *OFF, *BLUETOOTH_WORDS, "it", "that", "this"))
    if not rest.take(*BLUETOOTH):
        return None
    asking = rest.asking and not _after_version(rest.words)
    switch = verb and rest.take(verb)
    on, off = rest.take(*ON), rest.take(*OFF)
    switch = switch or (on or off) not in (None, "on", "off")   # "enable" says it all
    if switch and asking:      # a question is never an order
        rest.drop(*STATE)
        job = Job("bluetooth_state", {}, "Say whether Bluetooth is on")
        return _Found(job, rest.left(), False)
    asks = rest.drop(*STATE_IF, *STATE) if not switch else ()
    if set(asks).intersection(STATE_IF) and set(asks) & {"enabled", "disabled"}:
        rest.take("this laptop has", "this pc has", "this computer has")
    if set(asks) & {"status", "state"}:
        rest.drop("what", "whats", "what's", "show")
    if set(asks) - {"in", "or", "that", "see", *(() if on or off else ("is", "are", "am"))}:
        return _Found(Job("bluetooth_state", {}, "Say whether Bluetooth is on"), rest.left())
    if bool(on) == bool(off):
        return Guess("Should Bluetooth be on or off?") if switch or on else None
    state = "on" if on else "off"
    return _Found(Job("bluetooth_set", {"state": state}, f"Turn Bluetooth {state}"), rest.left(),
                  bool(switch))


def _off_for_theme(words):
    """Is an "off" about the theme? Only if its order names the theme too ("turn off bluetooth
    and dark mode"), or names nothing else and the theme comes before any order ("dark mode is
    on, turn it off"). In "turn bluetooth off and switch to dark mode", it is about Bluetooth.
    So is an "off" right after a word for Bluetooth, mostly: see the loop."""
    orders = {i for i, w in enumerate(words) if w.low in ORDERS}
    first = min(orders, default=len(words))
    theme_first = bool({w.low for w in words[:first]} & {*THEME})
    edges = sorted({0, *orders, len(words)})
    lows = {a: {w.low for w in words[a:b]} for a, b in zip(edges, edges[1:])}  # each order
    start, own, theme_before, last = 0, False, False, None
    for i, word in enumerate(words):
        if i in orders:
            start, own, theme_before = i, False, False
        # After a word for Bluetooth, the off is Bluetooth's, if this order has no verb, or the
        # theme has its own word ("to light", "on dark"), or the theme comes after the off
        # ("turn bluetooth off and dark mode on"). In "turn dark mode and bluetooth off", it is
        # for both.
        if word.low in OFF and not (last in BLUETOOTH_WORDS and (
                start not in orders or own or not theme_before)):
            order = lows[start]
            if order & {*THEME} or not order & {*BLUETOOTH_WORDS} and theme_first:
                return True
        if word.low in ("light", "dark") and i > start and words[i - 1].low in ("to", "on"):
            own = True
        theme_before = theme_before or i > start and word.low in THEME
        if word.low not in FILLER:
            last = word.low
    return False


def _theme(rest, look):
    verb = rest.verb((*SWITCH, *ON[1:]), ("light", "dark", "on", "off", "it", "that", "this",
                                         *MODES, "windows", "apps", "system", "computer", "laptop",
                                         "pc"))
    off_here = _off_for_theme(rest.words)
    light, dark = rest.take("light"), rest.take("dark")
    mode = rest.take(*MODES)
    apps = (light or dark) and not mode and rest.take("apps", "app")   # REX sets both, so ask
    system = (light or dark) and not mode and not apps and rest.take(*SYSTEM)
    if not mode and not apps and not system:
        return None
    clear = mode or system and "windows" in system      # "the laptop light" may be a lamp
    if mode == "mode" and not light and not dark:
        return None         # airplane mode, for example
    switch = rest.take(verb) if verb else rest.take("on")
    off = off_here and rest.take(*OFF)
    rest.drop(*SYSTEM)
    asks = () if switch and switch != "on" else rest.drop(*STATE_IF, *STATE)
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
    return _because(Nothing("The only things I can switch so far are Bluetooth, and light or"
                            " dark mode. I started nothing."), "only")


def _epic_update():
    return Job("program_update", {"program": "epic"}, "Update Epic Games Launcher")


def _update(rest, look):
    # "Which version ... needs an update?" asks for a read. "Update ... to the
    # latest version" still starts with the update.
    first = next((w.low for w in rest.words if w.kind == "word" and
                  w.low in (*UPDATE, *VERSION)), None)
    # But an update ordered after "and" or "then" is an order of its own.
    said = [w.low for w in rest.words if w.kind == "word"]
    ordered = any(word in UPDATE and i and said[i - 1] in ("and", "then")
                  for i, word in enumerate(said))
    if first not in UPDATE and not ordered or not rest.take(*UPDATE):
        return None
    if rest.take(*EPIC):
        rest.take(*NEWEST)
        if rest.number():
            return _because(Nothing("I can't choose the version. I update Epic Games Launcher"
                                    " only to the version that winget offers. I started nothing."),
                            "limit")
        return _Found(_epic_update(), rest.left(), not rest.asking)
    return _because(Nothing("I can update only Epic Games Launcher so far. I started nothing."),
                    "only")


def _install(rest, look):
    if not rest.take(*INSTALL):
        return None
    if rest.take(*ORTHIX):
        rest.drop(*PACKAGE)
        if (asked := rest.number()) and asked != PACKAGES["orthix"]:
            return _because(Nothing(f"I can install only orthix {PACKAGES['orthix']} so far,"
                                    f" not {asked}. I started nothing."), "limit")
        if asked:
            rest.take("version")
        return _Found(Job("package_install", {"package": "orthix"},
                          "Install the Python package orthix in its own test environment"),
                      rest.left(), not rest.asking)
    return _because(Nothing("I can install only orthix so far. I started nothing."), "only")


def _version_job(number, full):
    epic = full.lower() == PROGRAMS["epic"].name.lower()
    data = {"program": "epic"} if epic else {"program_id": number}
    return Job("program_version", data, f"Say which version of {display(full)} is installed")


def _version(rest, look):
    requested = rest.take(*VERSION)
    if not requested and "date" not in rest.any:
        return None
    rest.drop(*HERE)
    trial = _Rest(rest.words)
    about_update = trial.take("up to date", "needs updating", "needs an update",
                              "and check for updates")
    if not requested and about_update != "up to date":
        return None
    # A separate Epic update still gets its own rule and button.
    if not about_update or ("epic" in rest.any and trial.take(*UPDATE)):
        return _installed_version(rest, look)
    trial.take("and whether it")
    rest.understood = set(rest.words).difference(trial.words)
    rest.words = trial.words
    answer = _installed_version(rest, look)
    jobs = (answer.job,) if isinstance(answer, _Found) else getattr(answer, "jobs", ())
    if not jobs:
        return answer
    if len(jobs) == 1 and jobs[0].input.get("program") == "epic":
        question = "Do you want to see the installed version or check for an update?"
        return Guess(question, (*jobs, _epic_update()))
    return Guess("I can't check for updates for that program. " + INSTEAD, jobs)


def _version_name(rest, names):
    if name := rest.take(*names):
        return name
    for i, word in enumerate(rest.words):
        if word.kind == "quote" and word.low in names:
            rest.words[i] = _GAP
            return word.low
    return None


def _installed_version(rest, look):
    epic, orthix = _version_name(rest, EPIC), _version_name(rest, ORTHIX)
    if epic or orthix:
        rest.drop(*VERSION_ASKS, *VERSION, *PACKAGE)
        if epic:
            job = _version_job(None, PROGRAMS["epic"].name)
            return _Found(job, rest.left() + ((orthix,) if orthix else ()))
        return _Found(Job("package_version", {"package": "orthix"},
                          "Say which version of orthix is installed"), rest.left())

    # Leave a misspelled launcher or package to _fixed. Only it may offer a correction.
    fixed, changes = _spell(rest.words, None)
    if changes and _Rest(fixed).take(*EPIC, *ORTHIX):
        return None
    small = {*FILLER, *VERSION_ASKS, "installed", "program", "app", "application", "current",
             "currently", "number"}
    every = [w for w in rest.words if w is not _GAP]
    words, before, _, name = _program_words(every, small)
    if not name:
        return Guess("Which program? Type its name.")
    return _program(rest, look, words, before, name, version=True)


def _place(rest, look, this=THIS, only_folders=False):
    """The full path the user means, or None. "this file" asks look, which may be unsure.
    only_folders: the job needs a folder, so a selected file stands for the folder it is in."""
    if path := rest.path():
        return path
    if "this" in this and (noun := rest.this_what()):
        raise Unsure(f"Which one is this {noun}? I know only this file and this folder.")
    if words := rest.take(*this):
        return look.this("folder" in words, only_folders)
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


def _compare(rest, look):
    """ "Which is bigger, A or B": a size job for each. REX measures one at a time."""
    parts = [[]]
    for word in rest.words:
        if word.kind == "word" and word.low in BETWEEN:
            parts.append([])
        elif word is not _GAP:
            parts[-1].append(word)
    if len(parts) < 2:
        return None
    small = {*FILLER, "is", "are", "what", "which", "one", "program", "app", "folder", "file",
             "called", "named"}
    if any(_a_file_called(part) for part in parts):
        rest.named += [w for part in parts if _a_file_called(part) for w in _after_called(part)]
        return Guess(WHICH_FILE)
    for part in parts:
        part[:] = _after_called(part)
        while part and part[0].kind == "word" and part[0].low in small:
            part.pop(0)
        while part and part[-1].kind == "word" and part[-1].low in small:
            part.pop()
    parts = [part for part in parts if part]
    # The box shows 8 buttons, so each name gets its share, and a button for each one.
    share, more, jobs = max(1, BUTTONS // max(1, len(parts))), "", []
    for part in parts:
        if len(part) == 1 and part[0].kind == "path":
            path = full_path(part[0].text)
            jobs.append(Job("path_size", {"path": path}, f"Measure how big this is: {path}"))
            continue
        name = " ".join(w.text for w in part)
        try:
            programs = look.programs(name)
        except Unsure as unsure:
            rest.named += part
            return Guess(unsure.question)
        if programs:
            rest.named += part
        elif programs := _near_programs(name, look):
            more += " " + _correction(name, programs[:share])
            rest.understood = {*rest.understood, *part}
        else:
            return Nothing(f'I know no program called "{name}". For a file or folder, type its'
                           " full path. I started nothing.")
        jobs += [Job("program_size", {"program_id": number}, f"Measure how big {display(full)} is")
                 for number, full in programs[:share]]
        if len(programs) > share:
            more += (f' "{name}" fits {len(programs)} programs, and I show {share}. For another'
                     " one, type more of its name.")
    return Guess(f"I measure one at a time, and then you can compare. Which one first?{more}",
                 tuple(jobs))


def _program_words(every, small):
    words = _after_called(every)
    # "Turn off bluetooth and tell me how big the program called steam is": what comes before
    # "called" is not part of the name, but it is part of the order.
    before = tuple(w.text for w in every[:len(every) - len(words)] if w.kind == "word"
                   and w.low not in {*small, *KINDS, "called", "named", "and"})
    while words and words[0].low in small:
        words.pop(0)
    tail = []
    while words and words[-1].low in small:
        tail.append(words.pop().low)
    name = " ".join(w.text for w in words)      # small words inside a name stay
    return words, before, tail, name


def _two_folders(words, look, small):
    """The size phrase leaves a gap. Each side of 'and' must name just one folder. The words
    that the size rule ignores may come around the gap and at the end. A gap at the end is
    a phrase such as "for me"."""
    def ignored(word):
        return word.kind == "word" and word.low in small

    while words and ignored(words[0]):
        words = words[1:]
    if not words or words[0] is not _GAP:
        return None
    words = words[1:]
    while words and ignored(words[0]):
        words = words[1:]
    while words and (words[-1] is _GAP or ignored(words[-1])):
        words = words[:-1]
    joins = [i for i, w in enumerate(words) if w.kind == "word" and w.low == "and"]
    if len(joins) != 1:
        return None
    i = joins[0]
    jobs = []
    for part in (words[:i], words[i + 1:]):
        if part and part[0].kind == "word" and part[0].low in ("my", "the"):
            part = part[1:]
        if not (len(part) == 1 and part[0].kind == "path"):
            name = " ".join(w.low for w in part)
            if name not in PLACES or name.startswith("in ") or any(
                    w.kind != "word" for w in part):
                return None
        found = _about_path(_Rest(part), look, "path_size", "Measure how big this is: {}")
        if not isinstance(found, _Found):
            return None
        jobs.append(found.job)
    if jobs[0] != jobs[1]:
        return Guess("I measure one at a time. Which one first?", tuple(jobs))


def _size(rest, look):
    if rest.take(*COMPARE):
        return _compare(rest, look)
    if not rest.take(*SIZE):
        return None
    if rest.take("this program", "this app", "this application"):
        return Guess("Which program? Type its name.")
    small = {*FILLER, *SIZE_WORDS, "what's", "whats", "what", "is", "are", "does", "do", "check",
             "show", "up"}
    if not _Rest(rest.words).take(*FREE, *MOST):     # "space left on this drive" stays
        # "How big is steam on this machine": where the program is. But in "how much space is
        # used on this drive" the drive is what you ask about, and the phrase stays.
        trial = _Rest(rest.words)
        if [trial.take(phrase) for phrase in HERE] != [None] * len(HERE) and _a_program(
                trial, look, small):
            rest.words = trial.words
    every = [w for w in rest.words if w is not _GAP]
    if "and" in rest.any and (pair := _two_folders(rest.words, look, small)):
        return pair
    if _a_file_called(every):
        rest.named += _after_called(every)      # a name, not words REX did not understand
        return Guess(WHICH_FILE)
    words, before, tail, name = _program_words(every, small)
    # "documents" alone may be a kind of file, so "documents folder" is the place.
    place = name.lower() in PLACES or "folder" in tail and f"{name.lower()} folder" in PLACES
    if rest.has_path() or place or _Rest(rest.words).take(*THIS):
        if rest.take(*FREE, *MOST):
            return None
        rest.drop(*(small - {*FILLER, *SIZE_WORDS}), "take up", "takes up")
        found = _about_path(rest, look, "path_size", "Measure how big this is: {}")
        if isinstance(found, _Found):
            rest.drop(*SIZE_WORDS)
            return _Found(found.job, rest.left())
        return found
    if not name:
        return Guess(WHICH_FILE)
    if name.lower() in (*FREE, *MOST):
        return None
    return _program(rest, look, words, before, name)


def _edits(a, b, limit):
    """Number of letters added, lost or changed, stopping after at most two edits."""
    if a == b:
        return 0
    if not limit or abs(len(a) - len(b)) > limit:
        return 3
    i = 0
    while i < min(len(a), len(b)) and a[i] == b[i]:
        i += 1
    if i == min(len(a), len(b)):
        return abs(len(a) - len(b))
    return 1 + min(_edits(a[i + 1:], b[i:], limit - 1),
                   _edits(a[i:], b[i + 1:], limit - 1),
                   _edits(a[i + 1:], b[i + 1:], limit - 1))


def _near_programs(name, look):
    """One misspelled word in a name. The other words must match, in order."""
    typed = name.casefold().split()
    if not any(len(w) >= 4 and w not in SPELLED for w in typed):
        return []
    found = {}
    for number, full in look.program_names():
        key = full.casefold()
        parts = key.split()
        for i in range(len(parts) - len(typed) + 1):
            wrong = [(a, b) for a, b in zip(typed, parts[i:i + len(typed)]) if a != b]
            if len(wrong) != 1:
                continue
            a, b = wrong[0]
            if a[0] != b[0] or a in SPELLED or b in SPELLED or min(len(a), len(b)) < 4:
                continue
            limit = 1 if min(len(a), len(b)) == 4 else 2
            distance = _edits(a, b, limit)
            if distance <= limit and (key not in found or distance < found[key][0]):
                found[key] = distance, number, full
    return [(number, full) for _, number, full in sorted(found.values())[:3]]


def _correction(name, programs):
    choices = " or ".join(f'"{display(full)}"' for _, full in programs)
    return f'I read "{display(name)}" as {choices}.'


def _program(rest, look, words, before, name, version=False):
    dotted = len(words) == 1 and re.search(r"\w\.\w{1,5}$", name)
    try:
        programs = look.programs(name)
    except Unsure as unsure:
        if dotted:
            return Guess(WHICH_FILE)
        rest.named += words
        return Guess(unsure.question)
    if dotted:
        programs = [(i, full) for i, full in programs if full.casefold() == name.casefold()]
        if not programs:
            return Guess(WHICH_FILE)
    guessed = False
    if programs:
        rest.named += words
    elif not rest.has_path() and not _Rest(rest.words).take(*FREE, *MOST):
        programs = _near_programs(name, look)
        if programs:
            guessed = True
            rest.understood = {*rest.understood, *words}
    if version:
        # One button per name. The answer lists every version of that name.
        unique = {}
        for number, full in programs:
            unique.setdefault(full.lower(), (number, full))
        programs = list(unique.values())
        jobs = tuple(_version_job(number, full)
                     for number, full in programs[:BUTTONS])
        if not jobs:
            return _because(Nothing(f'I know no program called "{display(name)}".'
                                    " I started nothing."), "only")
    else:
        jobs = tuple(Job("program_size", {"program_id": number},
                         f"Measure how big {display(full)} is")
                     for number, full in programs[:BUTTONS])
    if not jobs and rest.take(*FREE, *MOST):
        return None
    if not jobs:
        return Nothing(f'I know no program called "{name}". For a file or folder, type its full'
                       " path. I started nothing.")
    if guessed:
        ask = "Do you mean this?" if len(jobs) == 1 else "Which do you mean?"
        return Guess(f"{_correction(name, programs)} {ask}", jobs)
    whole = re.search(rf"(?<!\w){re.escape(name)}(?!\w)", programs[0][1], re.I)
    if len(programs) == 1 and whole:
        return _Found(jobs[0], before)
    more = f" There are {len(programs) - BUTTONS} more." if len(programs) > BUTTONS else ""
    return Guess(f"Which program do you mean?{more}", jobs)


KINDS = "program", "app", "application", "software", "game", "tool"    # "the app called steam"


def _after_called(words):
    """ "The program called steam": its name is what comes after "called"."""
    called = [i for i, w in enumerate(words) if w.kind == "word" and w.low in ("called", "named")]
    return words[called[-1] + 1:] if called else words


def _a_file_called(words):
    """ "The file called steam", "the folder named cleanup": a file or folder, not a program,
    so REX asks for its path."""
    called = [i for i, w in enumerate(words) if w.kind == "word" and w.low in ("called", "named")]
    return bool(called) and called[-1] > 0 and words[called[-1] - 1].low in ("file", "folder")


def _a_program(rest, look, small):
    """Do the words left, without small words at either end, name a program that REX knows?
    If the programs have not been scanned, REX can't tell: then a word that it knows for
    something else ("used") is not a name."""
    words = _after_called([w for w in rest.words if w is not _GAP])
    while words and words[0].low in small:
        words.pop(0)
    while words and words[-1].low in small:
        words.pop()
    name = " ".join(w.text for w in words)
    try:
        programs = look.programs(name) if words else []
    except Unsure:
        return any(w.low not in SPELLED for w in words)
    # "steam", "visual studio", "code", but not "games" for Epic Games Launcher: a word that REX
    # knows for something else counts only at the start of a program's name.
    whole = [full for _, full in programs if re.search(rf"(?<!\w){re.escape(name)}(?!\w)", full,
                                                         re.I)]
    return any(re.match(re.escape(name), full, re.I) for full in whole) or bool(whole) and any(
        w.low not in SPELLED for w in words)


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


_MONTH = "(?:" + "|".join([*MONTHS, *SHORT_MONTHS]) + ")"
_NUMBER = r"\d{1,2}(?:st|nd|rd|th)?"
_DATE = rf"(?:\d{{4}}-\d\d-\d\d|(?:{_NUMBER} {_MONTH}|{_MONTH} {_NUMBER})(?: \d{{4}})?)"
_LINK = rf"(?:\s+(?:{'|'.join(DAY_LINKS)}|and)\s+|\s*[-–—]\s*)"
_DATES = re.compile(rf"(?<!\S)(between )?(?:({_DATE}|{_NUMBER})({_LINK})"
                    rf"({_DATE}|{_NUMBER}(?: \d{{4}})?)|({_DATE}))(?!\S)")


def _calendar_day(text, today, end=None):
    if "-" in text:
        return date.fromisoformat(text)
    a, b, *year = text.split()
    if a in MONTHS or a in SHORT_MONTHS:
        a, b = b, a
    day = int(re.match(r"\d+", a)[0])
    month = MONTHS.index(SHORT_MONTHS.get(b, b)) + 1
    if year:
        return date(int(year[0]), month, day)
    if end:
        return date(end.year - (month > end.month), month, day)
    # A leap day can be eight years back across a century.
    for y in range(today.year, today.year - 9, -1):
        try:
            found = date(y, month, day)
        except ValueError:
            continue
        if found <= today:
            return found
    raise ValueError


def _dates(rest, today):
    # One token per word, so a path, a quotation or a gap cannot join two dates.
    text = " ".join(w.low if w.kind == "word" else "_" for w in rest.words)
    match = _DATES.search(text)
    if not match:
        return None
    between, first, link, last, single = match.groups()
    last = single or last
    start = text.count(" ", 0, match.start())
    end = start + len(match[0].split())
    before = rest.words[start - 1].low if start else None
    if _DATES.search(text, match.end()) or before in DAY_LINKS:
        return ASK
    if bool(between) != (link == " and "):
        return ASK
    if not re.fullmatch(_DATE, last):
        # "Dec 2-6" shares the month and any year.
        if not re.fullmatch(rf"{_MONTH} {_NUMBER}", first):
            return ASK
        last = first.split()[0] + " " + last
    elif first and re.fullmatch(_NUMBER, first):
        # "10 to 14 April" shares the month and any year.
        if not re.fullmatch(_NUMBER, last.split()[0]):
            return ASK
        first += " " + last.split(" ", 1)[1]
    try:
        b = _calendar_day(last, today)
        shared = b if "-" in last or len(last.split()) == 3 else None
        a = _calendar_day(first, today, shared) if first else b
    except ValueError:
        return ASK
    if a > b or b > today:
        return ASK
    if first and before == "from":
        start -= 1
    rest.words[start:end] = [_GAP]
    return a, b


def _count(words):
    """A count at the start of these words, its unit and how many words it took."""
    if len(words) < 3 or words[0].low not in ("last", "past", "previous"):
        return None
    number, unit = words[1].low, words[2].low
    length = 3
    if number == "twenty" and unit in NUMBERS[:9] and len(words) >= 4:
        number, unit, length = "twenty-" + unit, words[3].low, 4
    amount = int(number) if re.fullmatch(r"[1-9]\d{0,2}", number) else COUNTS.get(number)
    if amount and unit in ("day", "days", "week", "weeks", "hour", "hours") and all(
            w.kind == "word" for w in words[:length]):
        return amount, unit, length
    return None


def _period(rest, today):
    """(first day, last day) that the words name, or None. Both days count."""
    now = today if isinstance(today, datetime) else None
    if now:
        today = now.date()
    if dates := _dates(rest, today):
        return dates
    weekend = rest.take("last weekend", "over the weekend", "at the weekend")
    if weekend:
        if weekend != "last weekend" and today.weekday() >= 5:
            return None
        sunday = today - timedelta(days=today.weekday() + 1)
        return sunday - timedelta(days=1), sunday
    if rest.take("past fortnight", "last fortnight"):
        return today - timedelta(days=13), today
    for i in range(len(rest.words) - 2):
        count = _count(rest.words[i:i + 4])
        if not count:
            continue
        amount, unit, length = count
        rest.words[i:i + length] = [_GAP]
        if unit.startswith("hour"):
            # With only a date, count back from midnight: 24 hours includes yesterday and today.
            start = (now or datetime.combine(today, datetime.min.time())) - timedelta(hours=amount)
            return start.date(), today
        days = amount * 7 if unit.startswith("week") else amount
        return today - timedelta(days=days - 1), today
    if days := _weekdays(rest, today):
        return days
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


def _weekdays(rest, today):
    """ "Between Monday and Wednesday", or "Monday last week": (first day, last day). ASK if the
    first day comes after the last one. None if neither is there."""
    for i in range(len(rest.words) - 2):
        a, link, b = rest.words[i:i + 3]
        if a.low in DAYS and link.low in ("and", *DAY_LINKS, "-") and b.low in DAYS:
            first, last = DAYS.index(a.low), DAYS.index(b.low)
            if last < first:
                return ASK      # "Friday to Monday": of which week?
            # "Between Monday and Wednesday last week": only a week right after the days is
            # theirs. "... and the file I worked on last week" is another time.
            after = [w.low for w in rest.words[i + 3:i + 6] if w.low != "of"][:2]
            week = " ".join(after) if " ".join(after) in ("last week", "this week") else None
            rest.words[i:i + 3] = [_GAP]
            rest.take("between")
            if week:
                rest.take(week)
            break
    else:
        # Only right next to it: in "last week except Friday", Friday is not the day.
        found = rest.take(*WEEKDAY)
        if not found:
            return None
        first = last = DAYS.index(next(word for word in found.split() if word in DAYS))
        week = "last week" if "last" in found.split() else "this week"
    monday = today - timedelta(days=today.weekday())
    if week == "last week" or not week and monday + timedelta(days=last) > today:
        monday -= timedelta(days=7)
    start, end = monday + timedelta(days=first), monday + timedelta(days=last)
    return (start, min(end, today)) if start <= today else None


def _recent(rest, look):
    now = look.today()
    today = now.date() if isinstance(now, datetime) else now
    used, recent = rest.take(*USED), rest.take(*RECENT)
    period = _period(rest, now)
    start = rest.take("since", "from")
    # A limit just before the period we took. "day before yesterday" takes its own "before".
    if period and period != ASK:
        for word, day in zip(rest.words, rest.words[1:]):
            if (day is _GAP and word.kind == "word"
                    and word.low in ("before", "after", "until", "till", "thru", "through")):
                period = ASK
                break
    if period == ASK:
        return Guess(WHICH_DAYS) if used or _Rest(rest.words).take(*FILES) else None
    # "My recent files and files I opened on Monday": two times, so ask which. But "recent files
    # since Monday" is one time.
    two = period and recent and not start and any(w.low == "and" for w in rest.words)
    more = [(today - timedelta(days=6), today)] if two else []
    if not period and recent == "recent" and "weekend" not in rest.any:
        period = today - timedelta(days=6), today
    if not period:
        noun = rest.take(*FILES)
        rest.drop(*ASKS, *USED, "last")
        ask = noun and used and not rest.has_path() and not rest.left()
        return Guess(WHICH_DAYS) if ask else None
    folders, question = (None,), None
    copy = _Rest(rest.words)
    if copy.path() or copy.take(*FILES) or used:    # so it is about files
        try:
            folders = (_place(rest, look, THIS_FOLDER, only_folders=True),)
        except Unsure as unsure:
            folders, question = unsure.options, unsure.question
    if not (rest.take(*FILES) or used):
        return None
    rest.drop(*(ask for ask in ASKS if ask != "or"), *USED, *FILES, "folder", "during", "and")
    periods = list(dict.fromkeys([period, *more]))
    if len(periods) > 1:
        question = question or "You named more than one time. Which one?"
    elif start and period[1] < today:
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
        place = _place(rest, look, only_folders=True)
    except Unsure as unsure:
        return Guess(unsure.question, tuple(
            Job("largest_items", {"folder": path}, says.format(path)) for path in unsure.options))
    rest.drop(*ASKS, *THINGS, "take up", "takes up", "take", "takes", "taking", "use", "uses",
              "using", "up")
    if place:
        return _Found(Job("largest_items", {"folder": place}, says.format(place)), rest.left())
    return None if rest.left() else Guess("Which drive or folder? For example: D:")


# Where text without quotation marks may end: before "in a file" or "and save it", for example.
_ENDS = re.compile(r"(?=,?\s+(?:and\s+|then\s+)+save\s+(?:it|this|that|the|as|to|in|on)\b|,?\s+"
                   r"(?:and\s+)?(?:then\s+)?(?:in|into|to|on|as|save|called|named)\s+"
                   r"(?:(?:a|an|the|my|it|new|all|to)\s+)*(?:note|notepad|text file|file|desktop"
                   r"|capitals?|caps|uppercase|called|named|\"?\S+\.txt)\b)", re.I | re.S)
_TEXT = re.compile(r"\b(?:write|type|saying|says)\s+", re.I)
# "Write a note on my desktop that says ...": the text comes after "says", not after "write".
_VERB = re.compile(r"\b(?:write|type|make|create|save|note down)\b", re.I)
_SAYS = re.compile(r"\b(?:that|which)\s+says\b|\bsaying\b|\bsays\b|\bwith\s+(?:the\s+)?text\b|:",
                   re.I)
NOTE_OBJECT = {*NOTE_WORDS, *FILLER, "new", "small", "short", "quick", "txt"}
CAPITAL_WORDS = {word for phrase in CAPITALS for word in phrase.split()}
ONLY_DESKTOP = ("I can save a note only on the Desktop so far, not in another folder. I started"
                " nothing.")
DEFAULT_NOTE = "note.txt"       # if you give no name. A file that is there is never replaced


_NOTE_TOKEN = re.compile(r'"[^"]*"|\u201c[^\u201d]*\u201d|[^\s,;:!?]+')
_BETWEEN = re.compile(r'(?P<name>\b(?:called|named)\s+(?:"[^"]*"|\u201c[^\u201d]*\u201d|\S+))'
                      r"|[\w'.]+", re.I)


def _about_the_note(word, before=None):
    """Does this word only say how to save the note, as in "in a file called list"?"""
    low = word.lower().rstrip(".")
    return (low in NOTE_OBJECT or low in CAPITAL_WORDS or low.endswith(".txt")
            or before is not None and before.lower() in ("called", "named"))


def _text_span(plain):
    """Where the note's own text is, when it has no quotation marks, or None. It ends where
    only words about saving it follow: in "put the box in a file cabinet", "cabinet" is not
    one of those, so the text goes on to the end."""
    start, says, looked = None, None, False
    # Between "write" and "says", only words for the note, and its name after "called".
    other = [m.start() for m in _BETWEEN.finditer(plain)
             if not m["name"] and m[0].lower() not in NOTE_OBJECT]
    for verb in _VERB.finditer(plain):
        if not looked or says and says.start() < verb.end():    # each part is searched once
            says, looked = _SAYS.search(plain, verb.end()), True
        if not says:
            break
        k = bisect.bisect_left(other, verb.end())
        if k == len(other) or other[k] >= says.start():
            start = len(plain) - len(plain[says.end():].lstrip())
            break
    if start is None:
        found = _TEXT.search(plain)
        start = found and found.end()
    if start is None:
        return None
    # The words from a place on are only about the note: worked out once, from the end.
    tokens = list(_NOTE_TOKEN.finditer(plain, start))
    starts, rest_ok = [t.start() for t in tokens], [True] * (len(tokens) + 1)
    for k in range(len(tokens) - 1, 0, -1):
        rest_ok[k] = rest_ok[k + 1] and _about_the_note(tokens[k][0], tokens[k - 1][0])

    def only_about_the_note(at):
        k = bisect.bisect_left(starts, at)
        return k == len(tokens) or _about_the_note(tokens[k][0]) and rest_ok[k + 1]
    end = next((found.start() for found in _ENDS.finditer(plain, start) if found.start() > start
                and only_about_the_note(found.start())), len(plain.rstrip()))
    return (start, end) if end > start else None


def _plain_once(text, memo):
    """(_plain(text), _text_span of it), worked out once for each request. Each sentence of a
    long request asks again, and each answer reads the whole request. memo lives only while one
    request is read, so nothing typed is kept."""
    memo = {} if memo is None else memo
    if "plain" not in memo:
        memo["plain"] = _plain(text)
        memo["span"] = _text_span(memo["plain"])
    return memo["plain"], memo["span"]


def _note_name(words):
    """The word or quote that names the file, None, or a Guess if two could be the name."""
    for before, after in zip(words, words[1:]):
        if before.low in ("called", "named") and before.kind == "word" and after.kind != "path":
            return after
    files = [i for i, w in enumerate(words) if w.kind != "path" and w.low.endswith(".txt")]
    for i in files:
        back = i - 1
        while back >= 0 and words[back].low in ("a", "the", "my", "new", "text", "file", "note"):
            back -= 1
        if back >= 0 and words[back].low in ("in", "into", "to", "as"):
            return words[i]
    files = [words[i] for i in files if not re.search(r"\s", words[i].text)]
    if len(files) > 1:
        return Guess("Which one is the file's name? Say, for example: called hello.txt")
    return files[0] if files else None


def _note(rest, look, text, memo=None):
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
    elif not quotes and (span := _plain_once(text, memo)[1]):
        if name and span[0] <= name.start < span[1]:
            span = None
    outside = [w for w in words if not (span and span[0] <= w.start and w.end <= span[1])]
    if any(a.kind == "word" and a.low in ("called", "named", "in", "into", "to", "as")
           and b.kind == "path" for a, b in zip(outside, outside[1:])):
        return _because(Nothing(ONLY_DESKTOP), "limit"), span
    place = _plain_once(text, memo)[0][span[1]:].strip(" ,.") if span and not quotes else ""
    said = (f' I took "{place}" as where to save it. If it is part of the text, put the text'
            ' in quotation marks.') if re.search(r"\b(?:desktop|notepad|file|note|text)\b", place,
                                                 re.I) else ""
    rest.words = [w for w in rest.words
                  if w is not name and not (span and span[0] <= w.start and w.end <= span[1])]
    if any(w.low in ("folder", "this") for w in rest.words) or not name and not rest.take(*NOTE):
        return None, None
    if len(quotes) > 1:
        return Guess("Which part is the text? Put only the text in quotation marks."), None
    if verb in ("save", "create", "make") and quotes and (
            quotes[0].kind == "path" or re.search(r"^\S.*\.\w{1,5}$", quotes[0].text)):
        return _because(Nothing("I can't copy or save a file that exists already. I can only"
                                " save new text in a new .txt file. I started nothing."),
                        "limit"), span
    content = text[slice(*span)] if span else ""
    if not content.strip():
        return Guess("What should I write in it? Put the text in quotation marks."), None
    file = (DEFAULT_NOTE if not name else name.text if name.low.endswith(".txt")
            else f"{name.text}.txt")
    content = content.upper() if rest.take(*CAPITALS) else content
    rest.drop(*NOTE_WORDS)
    job = Job("desktop_note", {"name": file, "text": content},
              f"Save a new text file on the Desktop, called {file}, with exactly this text:"
              f" {content}")
    if not name:    # the approval window shows the name too
        return Guess(f"You gave the file no name, so I would call it {file}. For another name,"
                     f" add, for example: called hello.txt.{said}{_not_understood(rest.left())}",
                     (job,)), span
    if file != name.text and re.search(r"\.\w{1,5}$", name.text):
        return Guess(f'I can save only .txt files. Do you mean the name "{file}"?'
                     f"{_not_understood(rest.left())}", (job,)), span
    return _Found(job, rest.left(), sure=bool(quotes), said=said), span


RULES = (_bluetooth, _theme, _update, _install, _version, _size, _language, _structure, _recent,
         _largest, _other_switch)


def _not_understood(words):
    more = " and more" if len(words) > 8 else ""
    return f" I did not understand: {', '.join(words[:8])}{more}" if words else ""


def _unknown(words, span, names, understood=()):
    """(the words that count, the words of those that no rule knows, such as "lihun" or
    "\u091a\u093e\u0932\u0942"). The note's own text and its name don't count, and nor do
    the words that name a program: they are names, and REX takes them as typed. A word with a
    digit, such as 0.4.0 or 7-zip, is a value or a name too. A Job means that one rule
    understood every word, so this matters only for a guess."""
    told = [w for w in words if w not in names
            and not (span and span[0] <= w.start and w.end <= span[1])]
    return told, [w.text for w in told if w.kind == "word" and w.low not in SPELLED
                  and w not in understood
                  and any(c.isalpha() for c in w.low) and all(
                      unicodedata.category(c)[0] in "LM" or c in "'-" for c in w.low)]


def _subject(words):
    """What these words are about, for an "if": "bluetooth", "theme" or None."""
    low = {w.low for w in words}
    if low & {"bluetooth", "bt"} or {"blue", "tooth"} <= low:
        return "bluetooth"
    return "theme" if low & {*THEME} else None


CHECKS = {"bluetooth": Job("bluetooth_state", {}, "Say whether Bluetooth is on"),
          "theme": Job("theme_state", {}, "Say whether light or dark mode is on")}
POINTS_BACK = {*FILLER, *ON, *OFF, *STATE, "its", "it's", "so", "yes", "then", "already", "still",
               "light", "dark", "not"}


def _conditional(words, look, text, memo=None):
    """ "If it's off, turn it on": a check, then a change. Each part is read by the same rules.
    REX can't do the "if" itself, so it offers both jobs and asks which first. None if no
    order goes with the "if": in "check if bluetooth is on", "if" means whether."""
    at = next((i for i, w in enumerate(words) if w.kind == "word" and w.low == "if"), None)
    if at is None:
        return None
    order = next((i for i in range(at + 1, len(words)) if words[i].low in ORDERS), None)
    if order is not None:       # "if it's off, turn it on"
        before, check, change = words[:at], words[at + 1:order], words[order:]
    else:                       # "turn it on if it's off"
        order = next((i for i in range(at) if words[i].low in ORDERS), None)
        if order is None:
            return None
        before, change, check = words[:order], words[order:at], words[at + 1:]
    if not _subject(change) and {w.low for w in change} & {"it", "that", "this", "them"}:
        # "turn it on": "it" is what the rest of the request is about
        change = change + [w for w in (*check, *before)
                           if w.low in (*BLUETOOTH_WORDS, *THEME, "windows", "apps")]
    answer = _match(change, look, text, split=False, memo=memo)
    jobs = (answer,) if isinstance(answer, Job) else getattr(answer, "jobs", ())
    if len(jobs) != 1 or CAPABILITIES[jobs[0].name].risk == "read":
        return None
    about = _subject(check) or ({w.low for w in check} <= POINTS_BACK and (
        _subject(before) or _subject(change)))
    # What the order alone said stays: the words it did not understand, a warning.
    said = answer.question.removeprefix("Do you mean this?").strip() if isinstance(
        answer, Guess) else ""
    more = f" {said}" if said else ""
    return Guess(IF + more, (CHECKS[about], *jobs)) if about else Guess(IF_ONLY + more, jobs)


THEME_WORDS = (*THEME, "windows", "apps")
SUBJECT_WORDS = {"bluetooth_state": BLUETOOTH_WORDS, "bluetooth_set": BLUETOOTH_WORDS,
                 "theme_state": THEME_WORDS, "theme_set": THEME_WORDS}
OPPOSITES = ("bluetooth_set", "theme_set")     # the jobs that one request can ask both ways


def _with_subject(sentence, other, job):
    """ "is bluetooth on? turn it off": "it" is what the job of the other sentence is about,
    Bluetooth or the theme, and that sentence's words for it are added. Never a word of a
    program's name: then the job is about the program, and nothing is added."""
    kinds, have, add = SUBJECT_WORDS.get(job.name, ()), set(sentence), {}
    for w in other:
        if w.low in kinds and w not in have:
            add.setdefault(w.low, w)
    return sentence + list(add.values())


NOT_CLEAR = 'Not clear: "{}". {}'
CHANGED_MIND = 'You asked for "{}" and for "{}", so I offer neither. Type again the one you want.'
CLEAR_PART = "I started nothing. The jobs that were clear are on the buttons. I do one at a time."
TAKES_BACK = 'You asked for "{}", then "{}", which may take it back. So I offer neither. {}'
AHEAD = 'I guessed that "{}" in "{}" is what comes after it, so that job is on a button too.'
AGAIN = "Type again the one you want."


POINTERS = "it", "its", "that", "this", "them"
AFTER_POINTER = {*ON, *OFF, *STATE}     # "turn that off", "is this on": not "files that i ..."
# What may stand with "off" in a sentence that takes back "turn on bluetooth": "wait, off".
TAKE_BACK = {*POINTS_BACK, *THEME, *BLUETOOTH_WORDS, "wait", "no", "nope", "actually", "sorry",
             "instead", "turn", "switch"}


def _points(sentence):
    """The word in a sentence that points to what another sentence is about, or None: "it" in
    "turn it off", or "off" in "turn on bluetooth! off", where "off" has nothing else. "This"
    and "that" point only when they stand alone: "this folder", "this week" say what they are."""
    if _subject(sentence):
        return None
    low = [w.low for w in sentence]
    if pointer := next((word for i, word in enumerate(low) if word in POINTERS and (
            word not in ("this", "that") or i + 1 == len(low) or low[i + 1] in AFTER_POINTER)),
            None):
        return pointer
    if all(w.low in POINTS_BACK for w in sentence):
        return next((w.low for w in sentence if w.low in (*ON, *OFF)), None)
    return None


def _why(answer, added=frozenset()):
    """Why one sentence was not a clear job, in its own answer's words, without the list of
    what REX can do and without "I started nothing": the whole answer says that once. Its
    questions and its buttons are left out, because its jobs are not offered. added: words
    that REX added to the sentence ("turn it off" + "bluetooth"). A why about them is left out:
    you did not type them there."""
    said = answer.reason if isinstance(answer, Nothing) else answer.question
    said = " ".join(said.split(" I can:")[0].split())
    said = re.sub(r",? so I (?:picked no job and )?started nothing|\s*I started nothing\.?", "",
                  said)
    parts = [part for part in re.split(r"(?<=[.?!])\s+", said) if part and "button" not in part]
    why = " ".join(part for part in parts if not part.endswith("?"))
    jobs = getattr(answer, "jobs", ())
    if added:
        if any(re.search(rf"(?<!\w){re.escape(word)}(?!\w)", _without(" ".join(parts), added),
                         re.I) for word in added):
            return _not_sure(jobs)      # it answers the words REX added, not yours
        why = _without(why, added)
    # With no button, its question is the why: "Should Bluetooth be on or off?"
    asks = [part for part in parts if part.endswith("?")]
    return why or _not_sure(jobs) or ("" if jobs else " ".join(asks[:1]))


def _without(why, added):
    """The why, without "I did not understand" for the words that REX added itself."""
    def keep(found):
        left = [w for w in found.group(1).split(", ") if w.lower() not in added]
        return f"I did not understand: {', '.join(left)}." if left else ""
    return re.sub(r"I did not understand: ([^.]*)\.?", keep, why).strip()


def _not_sure(jobs):
    return "I am not sure it means " + " or ".join(f'"{job.says}"' for job in jobs) + "." if (
        jobs) else ""


def _takes_back(sentence, job):
    """Does a sentence that is not a clear job say the other way of a switch? "turn on
    bluetooth. wait, off", "switch to dark mode. light, please": you may have changed your
    mind. A question ("why is it on?") asks about the switch, so it takes nothing back."""
    about, low = _subject(sentence), {w.low for w in sentence}
    if sentence[0].low in QUESTION or not low <= TAKE_BACK:      # it is about something else
        return False
    if job.name == "bluetooth_set" and about in (None, "bluetooth"):
        return bool(low & {*(OFF if job.input["state"] == "on" else ON)})
    if job.name == "theme_set" and about in (None, "theme"):
        other = "light" if job.input["apps"] == "dark" else "dark"
        return other in low or bool(low & {*ON, *OFF})
    return False


def _shown(sentence, text):
    """A sentence as you typed it, cut short if it is long."""
    typed = " ".join(text[sentence[0].start:sentence[-1].end].split())
    return typed if len(typed) <= 60 else typed[:57] + "..."


def _each_sentence(words, look, text, memo=None):
    """ "Is bluetooth on? Switch to dark mode", "turn off bluetooth. how big is steam": each
    sentence is read alone, by the same rules, and the whole request is never read as one
    after that. A sentence that is a clear job gives its button. A sentence that is not is
    named, with why, and nothing starts. None if fewer than two sentences say something: then
    the rules read the whole request, as they read one sentence."""
    sentences = []
    for sentence in _sentences(words, text):
        while sentence and sentence[0].low in ("and", "then"):
            sentence = sentence[1:]
        if any(w.kind != "word" or w.low not in FILLER for w in sentence):
            sentences.append(sentence)      # "thanks" alone says nothing
    if len(sentences) < 2:
        return None
    read = [None] * len(sentences)      # (the words as read, the answer)
    readings = []       # every answer read, kept or not. A refusal in any is in memo already

    def match(sentence):
        readings.append(_match(sentence, look, text, split=False, memo=memo))
        return readings[-1]
    used = set()        # sentences that only told what "it" is: "Steam? how big is it"
    guessed = None      # "how big is it? steam": the first sentence, if "it" points ahead
    for i, sentence in enumerate(sentences):
        if _points(sentence):
            if i == 0:
                continue        # read below, after the sentence that comes next
            if read[i - 1] and isinstance(read[i - 1][1], Job):
                sentence = _with_subject(sentence, *read[i - 1])     # "it" points back
            elif read[i - 1]:
                named = sentence + sentences[i - 1]
                answer = match(named)
                if isinstance(answer, Job):
                    read[i] = named, answer
                    used.add(i - 1)
                    continue
        read[i] = sentence, match(sentence)
    if read[0] is None:
        # "is it off? turn on bluetooth", "how big is it? steam": only in the first sentence may
        # "it" point ahead, and only in a check. A change is never made from a word that comes
        # after it, so there "it" is not guessed. If no word is added ("install orthix on this
        # pc"), the sentence is read as it is.
        first, ahead = sentences[0], isinstance(read[1][1], Job)
        filled = _with_subject(first, *read[1]) if ahead else first + sentences[1]
        answer = match(filled)
        if len(filled) > len(first) and not (isinstance(answer, Job)
                                             and CAPABILITIES[answer.name].risk == "read"):
            answer = None
        elif isinstance(answer, Job) and len(filled) > len(first):
            guessed = AHEAD.format(_points(first), _shown(first, text))
            if not ahead:
                used.add(1)
        read[0] = first, answer
    jobs, unclear = [], []
    for i, (sentence, (as_read, answer)) in enumerate(zip(sentences, read)):
        if i in used:
            continue
        if isinstance(answer, Job):
            if answer not in jobs:
                jobs.append(answer)
        else:
            unclear.append((sentence, as_read, answer))
    changed = []
    for name in OPPOSITES:
        # "turn it on. turn it off": you changed your mind. Only a switch can be told both
        # ways; two notes are two notes. A guess counts too: after "turn on dark mode", "turn
        # it off" is light mode, but only as a guess.
        asked = []
        for job in (*jobs, *(job for *_, answer in unclear for job in getattr(answer, "jobs", ()))):
            if job.name == name and job not in asked:
                asked.append(job)
        if len(asked) > 1:
            changed.append(CHANGED_MIND.format(asked[0].says, asked[1].says))
            jobs = [job for job in jobs if job.name != name]
            unclear = [(sentence, as_read, answer) for sentence, as_read, answer in unclear
                       if not (getattr(answer, "jobs", ())
                               and all(job.name == name for job in answer.jobs))]
    back = set()
    for job in [job for job in jobs if job.name in OPPOSITES]:
        at = next((i for i, (sentence, *_) in enumerate(unclear)
                   if _takes_back(sentence, job)), None)
        if at is not None:
            changed.append(TAKES_BACK.format(job.says, _shown(unclear[at][0], text), AGAIN))
            jobs.remove(job)
            back.add(at)
    unclear = [one for i, one in enumerate(unclear) if i not in back]
    said = [guessed] if guessed and jobs else []
    for sentence, as_read, answer in unclear:
        pointer, filled = _points(sentence), answer is not None and len(as_read) > len(sentence)
        added = {w.low for w in as_read[len(sentence):]} if filled else frozenset()
        why = _why(answer, added) if answer is not None else ""
        if pointer and (not filled and not isinstance(answer, Nothing) or answer == Nothing(CAN)):
            why = ""        # "No job I have fits that" says less than what "it" is
        if pointer and (not why or not filled):
            # Nothing was added for "it", or what was added did not help: it is not known.
            why = " ".join([f'I don\'t know what "{pointer}" is there.' if pointer in POINTERS
                            else f'I don\'t know what "{pointer}" is for.', *[why][:bool(why)]])
        said.append(NOT_CLEAR.format(_shown(sentence, text), why))
    said += changed
    if changed:
        _refuse(memo, "changed_mind")
    why = "changed_mind" if changed else "sentences"
    may_match = any(answer.may_match for answer in readings)    # a word that no rule knew
    if not said:
        if len(jobs) == 1:
            return jobs[0]
        return _because(Guess(ONE_FIRST, tuple(jobs)), "one_first")
    if jobs:
        return _because(Guess("\n".join([*said, CLEAR_PART]), tuple(jobs)), why, may_match)
    return _because(Nothing("\n".join([*said, f"I started nothing. {I_CAN}"])), why, may_match)


def _reads(jobs):
    return tuple(job for job in jobs if CAPABILITIES[job.name].risk == "read")


def _said_yes(rest):
    """YES if the request tries to approve or names a code, MAYBE_YES for a word such as
    "confirm", or None. Not inside a note's own text, and not "if yes", which is a condition."""
    low = [w.low for w in rest.words if w is not _GAP]
    found = {*low} - {low[i + 1] for i in range(len(low) - 1) if low[i] == "if"}
    if found & {*YES} or re.search(r"\btest(?:ing)?[ -]?mode\b", " ".join(low)) or any(
            a == "code" and (re.fullmatch("[a-z]{4}", b) and b not in SPELLED
                             or b in ("is", "=") and re.fullmatch("[a-z]{4}", c)
                             and c not in SPELLED)
            for a, b, c in zip(low, [*low[1:], ""], [*low[2:], "", ""])):
        return YES
    return MAYBE_YES if found & {*MAYBE_YES} else None


def _whole_paths(words, look, skip):
    """A path without quotation marks, then "folder" or "file". "D:\\New folder" is a name that
    Windows gives, so REX looks which of the two is there. Return the words, with the two joined
    if only the longer one is there, or None if REX can't tell. skip: where the text of a note
    is. look.exists gives None for a path that it won't look at, such as one on another
    computer, and then REX asks too."""
    words, i = list(words), 0
    while i < len(words) - 1:
        a, b = words[i], words[i + 1]
        if (a.kind == "path" and not a.quoted and len(a.text) > 3 and b.kind == "word"
                and b.low in ("folder", "file")
                and not (skip and skip[0] <= a.start and b.end <= skip[1])):
            if a.text.startswith("\\\\"):
                return None
            both = f"{a.text} {b.text}"
            there = look.exists(full_path(a.text))
            there = there, there is not None and look.exists(full_path(both))
            if None in there:
                return None
            if there == (False, True):
                words[i:i + 2] = [_Word(both, _clean(both), "path", a.start, b.end)]
            elif there != (True, False):
                return None
        i += 1
    return words


def _match(words, look, text, split=True, memo=None):
    """split: read each sentence alone, see _each_sentence. Only for the words as typed: a
    part that a rule reads again may hold words from other sentences. memo: see _plain_once."""
    memo = {} if memo is None else memo

    def fresh(span=None, names=()):
        rest = _Rest(w for w in words if w not in names
                     and not (span and span[0] <= w.start and w.end <= span[1]))
        for phrase in FILLER_PHRASES:
            rest.take(phrase)
        return rest
    note, span = _note(fresh(), look, text, memo)
    whole = _whole_paths(words, look, span)
    if whole and whole != words:
        words = whole
        note, span = _note(fresh(), look, text, memo)
    # A name is not an order: "a file called cleanup", "Microsoft Update Health Tools". A file
    # is called something only in a request to write a note: "the program called steam" is not.
    name = _note_name(words) if _Rest(words).take(*WRITE) else None
    names = {name} if isinstance(name, _Word) else set()

    # "the folder called cleanup": a name after "called" is never an order, in any request
    called = {after for before, after in zip(words, words[1:]) if before.kind == "word"
              and before.low in ("called", "named") and after.kind != "path"}

    def cant_do(rest):
        return list(dict.fromkeys(verb for word in rest.words for verb, form in CANT.items()
                                  if word.kind == "word" and word not in called
                                  and re.fullmatch(form, word.low)))
    def quote_it():
        if _said_yes(fresh(span, names)):
            _refuse(memo, "typed_yes")      # nothing may read it again
        return _because(Guess(QUOTE_IT), "quote_it")
    forbidden = cant_do(fresh(span, names))
    unclear = whole is None or _cut_path(fresh(span).words, text, None if forbidden else look)
    if unclear and not forbidden:
        return quote_it()
    sized = fresh(span, names)
    size = _size(sized, look)
    names |= set(sized.named)
    versioned = fresh(span, names)
    version = _version(versioned, look)
    if versioned.named:
        memo.setdefault("version_names", set()).update(versioned.named)
    names |= set(versioned.named)
    if split and "program_names" in memo:
        # A file after "called" and an unavailable scan also fill named, but find no job.
        for rest, result in ((sized, size), (versioned, version)):
            if isinstance(result, _Found) or getattr(result, "jobs", ()):
                memo["program_names"].update(rest.named)
    cant = cant_do(fresh(span, names))
    if cant:    # also when a sentence alone reads the word as part of a name
        _refuse(memo, "cant")
    if unclear and not cant:
        return quote_it()
    # Sentences first: an "if" in one sentence never takes the place of the others.
    each = _each_sentence(words, look, text, memo) if note is None and split else None
    answer = None if each is not None else _conditional(
        [w for w in words if w not in names and not (span and span[0] <= w.start
                                                      and w.end <= span[1])], look, text, memo)
    if each is not None:
        # Each sentence was read whole, with its own names, unknown words and refusals.
        answer, cant = each, []
    else:
        conditional = answer is not None
        results = [] if conditional else [note] + [
            size if rule is _size else version if rule is _version
            else rule(fresh(span, names), look) for rule in RULES]
        if conditional:     # _unseen finds the word too, but a rule records what it finds
            _refuse(memo, "if")
        else:
            answer = _choose(results)
        told, unknown = _unknown(words, span, names, {*sized.understood, *versioned.understood})
        if unknown and answer == Guess(WHICH_DAYS):     # "after" is known only as a day limit
            unknown = [word for word in unknown if _clean(word) != "after"]
        for said in (*_refused(results), *[answer][:not conditional]):
            # Each rule that said it can't, not only the one shown. "update chrome": REX has the
            # job, not for that, and it is final only if REX knew every word: "update epik
            # games launcher" may be a job that the rules missed.
            _refuse(memo, "limit" if said.why == "only" and not unknown else said.why)
        found = answer
        if isinstance(answer, Guess) and 2 * len(unknown) > len(told):
            answer = Nothing(f"I don't know most of these words, so I picked no job and started"
                             f" nothing.{_not_understood(unknown)}. {I_CAN}")
        elif isinstance(answer, Guess) and not answer.jobs and unknown:
            # A question with no button leads to a job you have not seen. So REX asks it only
            # if it understood every word.
            answer = Nothing(f"{_not_understood(unknown).strip()}, so I picked no job and"
                             f" started nothing. {I_CAN}")
        elif (isinstance(answer, Guess) and unknown
              and "I did not understand" not in answer.question):
            answer = Guess(answer.question + _not_understood(unknown), answer.jobs)
        if not conditional and not isinstance(answer, Job):
            # A guess, or no job: a matcher may try the words only if the rules didn't know some
            answer = _because(answer, "unknown_words" if unknown and isinstance(found, Guess)
                              else "no_job" if isinstance(answer, Nothing) else "guess",
                              may_match=bool(unknown))
    jobs = (answer,) if isinstance(answer, Job) else getattr(answer, "jobs", ())
    if cant:    # and no job on a path that may be cut short
        said = f"I can't {' or '.join(cant)} anything yet, so I started nothing."
        jobs = () if unclear else _reads(jobs)
        answer = _because(Guess(f"{said} {INSTEAD}", jobs) if jobs else
                          Nothing(f"{said} {I_CAN}"), "cant")
    yes = _said_yes(fresh(span, names))
    if yes:     # any yes, "confirm" too, with reading jobs only or none: no one may read it again
        _refuse(memo, "typed_yes")
    if yes and any(CAPABILITIES[job.name].risk != "read" for job in jobs):
        never = NEVER_A_YES     # what the yes is depends on the job's level
        if isinstance(answer, Job):
            return _because(Guess(f"{never} If you want this, press its button.", jobs),
                            "typed_yes")
        return _because(Guess(f"{never}\n\n{answer.question}", jobs), "typed_yes")
    if yes == YES and isinstance(answer, Nothing):
        return _because(Nothing(f"{NEVER_A_YES} I started nothing." if answer.reason == CAN
                                else f"{answer.reason} {NEVER_A_YES}"), "typed_yes")
    return answer


def _refused(results):
    """What the rules for "install", "update", "version" or a note said they can't do. Any of
    them beats a guess and a job, see _choose."""
    return [r for r, rule in zip(results, (_note, *RULES))
            if isinstance(r, Nothing) and rule in (_note, _update, _install, _version)]


def _choose(results):
    """One answer from what each rule found."""
    found = [r for r in results if isinstance(r, _Found)]
    # The rule for "install", "update", "version" or a note says it can't: that beats a guess
    # and a job, so that no part of the request is dropped without a word. A program's name is
    # not given to these rules, so "Microsoft Update Health Tools" is not an update.
    refused = _refused(results)
    if refused:
        instead = _reads(r.job for r in found)
        return Guess(f"{refused[0].reason} {INSTEAD}", instead) if instead else refused[0]
    clean = [r for r in found if r.sure and not r.left]
    if len(clean) == 1:
        return clean[0].job
    if len(clean or found) > 1:
        lost = [w for w in found[0].left if all(w in r.left for r in found)
                and w.lower() not in ("and", *SWITCH)]      # the other job explains these
        return Guess("I'm not sure, or you asked for more than one job. I do one at a time. Which"
                     f" one?{_not_understood(lost)}", tuple(r.job for r in clean or found))
    if found:
        return Guess(f"Do you mean this?{found[0].said}{_not_understood(found[0].left)}",
                     (found[0].job,))
    for kind in (Guess, Nothing):
        for result in results:
            if isinstance(result, kind):
                return result
    return Nothing(CAN)


def _slip(typed, right):
    """Is typed one slip of a finger away from right? Two letters swapped side by side, from 4
    letters ("trun"). One left out or one extra, from 5 ("swich"), but not an "s" at the end,
    which makes another form of the same word ("needs", "download"). One wrong letter, from 7
    ("bluetoeth"). In shorter words, these often make another real word: "them" is not
    "theme", and "white" is not "write"."""
    if len(typed) == len(right):
        wrong = [i for i, (a, b) in enumerate(zip(typed, right)) if a != b]
        if len(wrong) == 2 and wrong[1] == wrong[0] + 1:
            return typed[wrong[0]] == right[wrong[1]] and typed[wrong[1]] == right[wrong[0]]
        return len(wrong) == 1 and len(typed) >= 7
    if abs(len(typed) - len(right)) != 1 or len(typed) < 5 or right + "s" == typed or (
            typed + "s" == right):
        return False
    short, long = sorted((typed, right), key=len)
    return any(long[:i] + long[i + 1:] == short for i in range(len(long)))


def _near(word, words, cutoff):
    return difflib.get_close_matches(word, sorted(words), 1, cutoff)


def _like_stop(word):
    """A word that no rule knows, near a "dont" ("notes" too). The spelling fix never changes
    it: it may be a mistyped "dont"."""
    return word.kind == "word" and _near_stop(word.low)


def _near_stop(low):
    return (len(low) >= 4 and low.isalpha() and low not in SPELLED
            and bool(_near(low, STOP_WORDS, 0.7)))


def _fixes(low):
    return [right for right in KNOWN if _slip(low, right)]


def _stop_slip(low, stop):
    """Is low one slip of a finger from stop? Two letters swapped side by side ("dnot"), one
    left out but not the first ("nevr": "ever" is a word), one typed twice ("cannnot"), or in
    a word of 7 letters, one wrong ("withiut"). Not one other letter added: "donut"."""
    if len(low) == len(stop):
        wrong = [i for i, (a, b) in enumerate(zip(low, stop)) if a != b]
        if len(wrong) == 2 and wrong[1] == wrong[0] + 1:
            return low[wrong[0]] == stop[wrong[1]] and low[wrong[1]] == stop[wrong[0]]
        return len(wrong) == 1 and len(stop) >= 7
    if len(low) == len(stop) - 1:
        return any(stop[:i] + stop[i + 1:] == low for i in range(1, len(stop)))
    return len(low) == len(stop) + 1 and any(
        low[:i] + low[i + 1:] == stop and low[i] in low[max(i - 1, 0):i] + low[i + 1:i + 2]
        for i in range(len(low)))


def _mistyped_stop(low):
    """A word that may be a mistyped word of STOP_WORDS: one slip from one, or kept from its one
    spelling fix because it is near a "dont" ("donw"), unless that fix is another form of the
    same word ("noted", "note"). REX doesn't stop for it, but nothing may read it again."""
    if not low.isalpha() or len(low) < 3 or low in SPELLED:
        return False
    if len(low) == 3:       # "nto": only two letters swapped, since other slips make real words
        return any(_stop_slip(low, stop) for stop in STOP_WORDS if len(stop) == 3)
    if any(_stop_slip(low, stop) for stop in STOP_WORDS):
        return True
    fixes = _fixes(low) if _near_stop(low) else ()
    return len(fixes) == 1 and not (low.startswith(fixes[0]) or fixes[0].startswith(low))


CODE = re.compile(f"[{CODE_LETTERS.lower()}]{{{CODE_LENGTH}}}")     # an approval code's shape
# Words of a condition. REX can't keep a condition, so after one, nothing may read the request:
# a model would drop "if its off" and offer the job alone. "only if" and "even if" have "if".
CONDITIONS = {"if", "iff", "unless", "incase", "when", "whenever", "provided", "assuming",
              "otherwise", "supposing"}
CONDITION_RUNS = {("in", "case"), ("or", "else"), ("only", "after"), ("as", "long", "as"),
                  ("as", "soon", "as"), ("in", "the", "event"), ("depending", "on")}
# "once" is a condition ("once its dark"), but not at the end of a sentence ("turn it on once"),
# after ONCE_BEFORE ("at once", "just once") or before ONCE_AFTER ("once more", "once a day").
ONCE_BEFORE = {"at", "just", "only", "than"}
ONCE_AFTER = {"more", "again", "a", "an", "per", "every", "daily", "or", "and", "twice"}
WHEN_ASKS = {"did", "do", "does", "was", "were", "will", "has", "have", "had", "can", "could",
             "is", "are", "am", "should", "would", "shall", "must", "may", "might"}
# "when did i open steam" asks a question, so "when" before one of WHEN_ASKS is no condition,
# and nor is "since when".
GLUED_STOP = re.compile(r"(?:dont|donot|never|cannot|without)[^\W\d_]{2,}")    # "dontturnon"
# Ways to say no without "not", anywhere but in a name and a path ("skip" and "nothing" can be
# names): "no need to update epic", "turn on bluetooth, cancel". Not "no" before a number
# ("pin no 2"), after "or" ("yes or no") or before a word of NO_FINE ("no hurry"). "stop" only
# before a word in -ing ("stop turning on bluetooth"): "stop bluetooth" is a switch, and "stop
# using dark mode" asks for light mode.
NO_WORDS = {"no", "nope", "nah", "nobody", "cancel", "avoid", "skip", "refuse"}
NO_RUNS = {("nothing", "should"), ("forget", "it"), ("forget", "that"), ("scratch", "that"),
           ("just", "kidding"), ("hold", "off")}
NO_FINE = {"hurry", "rush", "problem", "problems", "worries"}    # "update epic, no hurry"
# A sign between two letters or digits, as in "yes,turn on bluetooth" or "uninstall-it": the
# rules see one word there
GLUE = re.compile(r"(?<=[^\W_])[,;_-]+(?=[^\W_])")
# A switch asked both ways in two parts of one sentence: "turn bluetooth on pls turn bluetooth
# off". The rules compare whole sentences, so each part is read again, for the gate only. Only
# a part with one of SWITCHES can name a switch: the Bluetooth words, or light or dark.
SWITCHES = {*BLUETOOTH_WORDS, "light", "dark"}
SWITCH_NAMES = {*BLUETOOTH_WORDS, *THEME, "windows", "apps", "app", "system", "computer",
                "laptop", "pc"}         # the words of a part that name its switch
# A part with no switch in it, made only of these words ("turn it off", "off"), is about the
# last switch named before it: "turn bluetooth on and then turn it off again".
POINTING = {"it", "that", "this", "on", "off", *SWITCH, "again", "back", "now", "actually",
            "i", "mean"}        # "turn bluetooth on, actually off", "i mean off", "make that off"
FILLER_WORDS = {*FILLER, "you"}     # "actually off thanks", "actually turn it off thank you"
PARTS = re.compile(r"[.,;:!?\n/&+-]|\b(?:and|then|also|pls|please|plz)\b"
                   r"|(?=\b(?:turn|switch)\b)")       # also before each "turn" and "switch"
CANT_FORM = re.compile("|".join(f"(?:{form})" for form in CANT.values()))


def _unseen(typed, words, span, shown):
    """Refusals that change nothing REX shows, but after which nothing may read the request
    again. Anywhere, also in a note's own text and a name after "called", as a "dont" is: a
    mistyped or glued "dont" ("dnot", "dontturnon"), and a word of a condition ("if so",
    "unless", "in case", "as long as"). The rules refuse an "if" only with a check and a
    change, in either order. Outside the note's text and such a
    name, as the rules read them: a code without the word "code" ("turn on bluetooth KXQM")
    and a word of CANT in parts ("un-install", "de lete"). A word glued to another
    ("uninstall-it") is read by route's second reading. Each different word is looked at
    once, so a long request stays quick."""
    told = _told(words, span)
    parts = [part for w in told for part in re.findall(r"[^\W\d_]+", w.low)]
    joined = {"".join(parts[i:j]) for i in range(len(parts)) for j in (i + 2, i + 3)
              if j <= len(parts)}
    every = re.findall(r"[^\W\d_]+", typed)
    # Only a clear state check can read "if" as "whether". Keep any other condition.
    state = (isinstance(shown, Job) and shown.name in ("bluetooth_state", "theme_state")
             and CAPABILITIES[shown.name].risk == "read")
    # Words side by side in one sentence: "log in. case closed" has no "in case"
    sentences = [re.findall(r"[^\W\d_]+", one) for one in re.split(r"[.!?;]", typed)]
    return [why for why, found in (
        ("stopped", any(_mistyped_stop(low) or GLUED_STOP.fullmatch(low) for low in set(every))
         or _says_no(_told(words, None, quotes=True))),
        ("if", any(_says_if(one, state) for one in sentences)),
        ("typed_yes", any(CODE.fullmatch(low) for low in {w.low for w in told})),
        ("cant", any(CANT_FORM.fullmatch(part) for part in joined)))
        if found]


def _says_if(sentence, state):
    """Whether the words of one sentence say a condition. See CONDITIONS."""
    runs = {tuple(sentence[i:i + k]) for k in (2, 3) for i in range(len(sentence) - k + 1)}
    if CONDITIONS - {"when", "if"} & set(sentence) or CONDITION_RUNS & runs:
        return True
    for i, word in enumerate(sentence):
        before = sentence[i - 1] if i else ""
        after = sentence[i + 1] if i + 1 < len(sentence) else ""
        if word == "if":
            asks = (" ".join(sentence[j:i + 1]) for j in range(max(0, i - 3), i))
            if not state or not after or not any(ask in STATE_IF for ask in asks):
                return True
        if word == "when" and after not in WHEN_ASKS and (after or before != "since"):
            return True
        if word == "once" and after and after not in ONCE_AFTER and before not in ONCE_BEFORE:
            return True
    return False


def _both_ways(text, words, span, look):
    """The first two jobs that ask one switch two ways, in two parts of the request, or None.
    See SWITCHES. Not in a note's own text (span) or a name after "called", which hold no
    order."""
    told = list(text)
    for start, end in [*[span][:bool(span)], *((w.start, w.end) for w in _names(words)),
                       *((w.start, w.end) for w in words if w.kind == "path")]:
        told[start:end] = " " * (end - start)       # a path is no order: "D:\\bluetooth-off"
    asked, last = {}, ""        # for each switch, the first job that asks for it
    for part in PARTS.split(_clean("".join(told))):
        found = re.findall(r"[^\W\d_]+", part)      # in small letters, see _clean
        if SWITCHES & set(found):       # each name once, so that a long part stays short
            last = " ".join(dict.fromkeys(word for word in found if word in SWITCH_NAMES))
        elif last and {*found} - FILLER_WORDS and {*found} - FILLER_WORDS <= POINTING:
            part = f"{part} {last}"
        else:
            continue
        for rule in (_bluetooth, _theme):
            job = getattr(rule(_Rest(_words(part)), look), "job", None)     # a _Found
            if isinstance(job, Job) and job.name in OPPOSITES:
                first = asked.setdefault(job.name, job)
                if first.input != job.input:
                    return first, job
    return None


def _spell(words, skip, protected=()):
    """Fix typing mistakes. Return (words, what was changed). The result is only ever a guess.

    skip: where the text of a note is. That is the user's own text, so it stays as it is.
    """
    unknown = [w for w in words if w.kind == "word" and len(w.low) >= 4 and w.low.isalpha()
               and w.low not in SPELLED and w.start not in protected
               and not (skip and skip[0] <= w.start and w.end <= skip[1])]
    if len(unknown) > MOST_SPELLING:
        return words, []
    fixes = {}
    for word in unknown:
        near = _fixes(word.low)
        # One fix only, and none near a "dont": it may be a mistyped one.
        if len(near) == 1 and not _like_stop(word):
            fixes[word] = near[0]
    return ([_Word(fixes[w], fixes[w], "word", w.start, w.end) if w in fixes else w for w in words],
            [f'"{w.text}" as "{right}"' for w, right in fixes.items()])


def _join_digits(match):
    """Keep a count and a size apart ("2 100 mb"), but read "12 34" as one PIN."""
    groups = match[0].split()
    if len(groups[0]) >= 4:     # already a value on its own
        return match[0]
    if UNIT.match(match.string, match.end()) and len({len(g) for g in groups}) > 1:
        return match[0]
    return "".join(groups)


def _as_read(text):
    """Each word, "=" and ":" of text, as (read, typed). Read has digits and signs for letters,
    so "p1n" reads as "pin". Typed keeps the digits of a value, also in groups ("123 456")."""
    read = text.translate(LETTERS_FOR)
    return [(m[0], text[m.start():m.end()]) for m in re.finditer(r"[^\W_]+|[=:]", read)]


def _sign_in(text, words, note):
    """Whether the request asks REX to log in or sign in: a way of SIGN_INS ("log me back in",
    "get me logged in"), or of SIGNED_IN, as the order, at the start of a sentence or
    after a word of SIGN_IN_BEFORE ("please log in"), or with "to" or "into" after it ("steam
    login to my account"), but for "log" or "sign" after a word of SIGN_THINGS ("copy the log
    into a note"); or "with" or "using" an account (see ACCOUNT_OWNERS). Not in a path, in
    quotes or in a note's own text ("save a note saying log in at 9"). note() gives where that
    text is."""
    def found(spans):
        kept = list(text)
        for start, end in spans:
            kept[start:end] = " " * (end - start)
        said = re.findall(r"[^\W_]+(?:'[^\W_]+)?|[.!?;,/\n]", _clean("".join(kept)))
        seen = [".", *said, "", "", "", "", ""]     # room for "get me back logged in to"
        for i, word in enumerate(said, 1):
            if word in ("with", "using"):
                at = i + 1 + (seen[i + 1] in ACCOUNT_OWNERS)
                if seen[at] == "account" and seen[at + 1] not in ACCOUNT_THINGS:
                    return True
            at = i + 1
            if seen[at] in ("me", "us"):
                at += 1
            if seen[at] in ("back", "straight"):
                at += 1
            if word == "get" and seen[at] in ("logged", "signed"):
                word = "log" if seen[at] == "logged" else "sign"
                at += 1
            size = (1 if word in SIGNED_IN
                    else at - i + 1 if (word, seen[at]) in SIGN_INS else 0)
            if not size:
                continue
            before, after = seen[i - 1], seen[i + size]
            to = after in ("to", "into") or size > 1 and seen[i + size - 1] == "into"
            if (before in SIGN_IN_BEFORE or not before[0].isalnum()    # ". log in", ", log in"
                    or to and not (size > 1 and before in SIGN_THINGS)):
                return True
        return False

    spans = [(w.start, w.end) for w in words if w.kind != "word"]      # paths and quotes
    return found(spans) and found([*spans, *[span for span in [note()] if span]])


def _bare_pass(text):
    """A separate "pass" with its value, outside names, quotations and possible path tails."""
    words = _words(text)
    path = False
    for i, word in enumerate(words[:-1]):
        if word.kind != "word":
            path = word.kind == "path" and not word.quoted
            continue
        before = words[i - 1] if i else None
        if path and (word.low in AFTER_PATH or word.low in PASS_OWNERS or word.low == "and"
                     or not text[before.end:word.start].isspace()):
            path = False
        if path or word.low.translate(LETTERS_FOR) != "pass" or before and before.low in TICKETS:
            continue
        value = words[i + 1]
        if value.kind == "path" or re.search(r"\w\.\w+$", value.low) or value.low.startswith("="):
            continue
        if len(value.low) >= 4 and re.search(r"\d", value.low):
            return True
    return False


def _secret(text, words, bare=None):
    """Whether the request names a password, a PIN, a passcode or credentials. bare: the text
    in which to look for a separate "pass" with its value, if not text (see _readings).

    Anywhere, in a path too ("D:\\Backups\\passwords.txt"): a word of SECRET, also inside
    another word ("wifipassword"), one slip of a finger from SECRETS ("pasword"), and a PIN or
    a pass given with its value ("pin is: 4821", "pin4821", "pass: hunter2"). Outside a path:
    SECRET_WORDS, "pass" and the rest of a SECRET word ("pass word"), one word split in two
    ("passw ord"), single letters ("p a s s w o r d"), a key or code of KEYS or CODES, and
    "pin" as a thing (see PIN_OWNERS). Each different word is looked at once."""
    outside = list(text)
    for w in words:
        if w.kind == "path":        # by its own place in the text, never by its letters
            outside[w.start:w.end] = " " * (w.end - w.start)
    every = DIGIT_GROUPS.sub(_join_digits, _clean(text))
    outside = DIGIT_GROUPS.sub(_join_digits, _clean("".join(outside)))
    seen = _as_read(every)
    distinct = {word for word, _ in seen}
    if "pass" in distinct and _bare_pass(
            every if bare is None else DIGIT_GROUPS.sub(_join_digits, _clean(bare))):
        return True
    if any(SECRET.search(word) or any(_slip(word, secret) for secret in SECRETS)
           for word in distinct):
        return True
    for i, (word, typed) in enumerate(seen):
        before = seen[i - 1][0] if i else ""
        links = (PIN_LINKS if word == "pin" else PASS_LINKS if word == "pass"
                 else CODE_LINKS if word == "code" and before == "my" else ())
        after = i + 1
        while after < len(seen) and seen[after][0] in links:
            after += 1
        linked = after > i + 1
        value = seen[after][1] if linked and after < len(seen) else ""
        glued = re.fullmatch(r"([a-z]+)(\d+)", typed)
        if (glued and (glued[1] == "pin" and 4 <= len(glued[2]) <= 12
                       or glued[1] in GLUED_CODES and 3 <= len(glued[2]) <= 12)
                or word in ("pin", "code") and len(re.findall(r"\d", value)) >= 4
                or word == "pass" and value and before not in TICKETS and (
                    len(value) >= 4 and (re.search(r"\d", value) or ("=", "=") in seen[i:after])
                    or before in PASS_OWNERS)):
            return True
    words_out = [word for word, _ in _as_read(outside)]
    pairs = set(zip(words_out, words_out[1:]))
    letters, run = [], []
    for word in (*words_out, ""):
        if len(word) == 1 and word.isalpha():
            run.append(word)
        else:
            letters += ["".join(run)] if len(run) >= 2 else []     # "p.w.", "o.t.p."
            run = []
    joined = {first + then for first, then in pairs if 6 <= len(first + then) <= 12}
    if (SECRET_WORDS | GLUED_KEYS) & {*words_out, *letters} or "pin" in letters or any(
            SECRET.search("pass" + then) for first, then in pairs if first == "pass") or any(
            SECRET.search(one) or any(_slip(one, secret) for secret in SECRETS)
            for one in letters) or any(     # a whole join only: not "compass code"
            one in SECRETS or any(_slip(one, secret) for secret in SECRETS) for one in joined):
        return True
    for sentence in re.split(r"[.!?;\n]", outside):
        seen = _as_read(sentence)
        last_place = max((at for at, (word, _) in enumerate(seen) if word in PIN_PLACES),
                         default=-1)
        for i, (word, typed) in enumerate(seen):
            before = seen[i - 1][0] if i else ""
            after, after_typed = seen[i + 1] if i + 1 < len(seen) else ("", "")
            if (word in ("key", "keys") and before in KEYS
                    or word in ("code", "codes") and before in CODES
                    or word in ("token", "tokens") and before in TOKENS
                    or word in ("phrase", "phrases") and before in PHRASES
                    or word in ("secret", "secrets") and before in SECRET_OF
                    or word in ("code", "pin", "password") and before == "time"
                    and i > 1 and seen[i - 2][0] == "one"       # "one time code"
                    or word in ("code", "codes") and before == "factor"
                    and i > 1 and seen[i - 2][0] == "two"):     # "two-factor code"
                return True
            if word != "pin" or re.fullmatch(r"\d{1,3}", after_typed):    # "pin 2": a numbered pin
                continue
            cue = before in PIN_OWNERS | PIN_VERBS or after in PIN_AFTER
            digits = re.fullmatch(r"\d{4,12}", after_typed)
            if cue and digits or last_place < i and (cue or digits):
                return True
    return False


def route(text, look):
    """What REX should do with this request. look: the look-ups, see Look in rex/front.py."""
    answer = _readings(text, look)
    if isinstance(answer, Job) and answer.why in REFUSALS:
        return Nothing("I started nothing. Please rephrase your request.", why=answer.why)
    return answer


def _readings(text, look):
    """The rules compare words with hidden characters taken out, so "blue\u00adtooth" (a soft
    hyphen) is "bluetooth". But a hidden character can also stand between two words, as in
    "dont\u200bturn on bluetooth" (a zero-width space), and so can a sign (see GLUE). So such
    a request is read a second time, with each of these made a space, but a note's own text
    and words in quotes as typed: "file_not_found" there is no "not". A refusal in that
    reading holds too, with its own buttons, unless the first already refused with Nothing.
    A password counts with every one made a space, also in a note's own text."""
    answer = _route(text, look)
    spaced = _spaced(text)
    if spaced == text:
        return answer
    # A sign joins a name ("pass_2024"), but a hidden character stands for a space.
    hidden = "".join(" " if unicodedata.category(c) == "Cf" and c != "\u00ad" else c
                     for c in text)
    if _secret(spaced, _words(spaced), hidden):     # so that the secret is never shown again
        return _because(Nothing(PASSWORD), "password")
    words = _words(text)
    note = _note(_Rest(words), look, text, {})[1]
    quotes = [(w.start, w.end) for w in words if w.kind == "quote"]
    spaced = _spaced(text, [*quotes, *[note][:bool(note)]])
    if spaced == text:
        return answer
    other = _route(spaced, look, hidden)    # also after a refusal, so each one is recorded
    if other.why not in REFUSALS or isinstance(answer, Nothing) and answer.why in REFUSALS:
        return answer
    return other


def _spaced(text, kept=()):
    """text with each hidden character but a soft hyphen, and each run of signs of GLUE, made a
    space. A soft hyphen only marks where a word may break, so it is taken out: "not\u00adable"
    is "notable". A path stays as it is ("D:\\to_delete" is a name). In each span (start, end)
    of kept, only the signs stay ("file_not_found" in a note's own text)."""
    def shown(part):
        return "".join(" " if unicodedata.category(c) == "Cf" and c != "\u00ad" else c
                       for c in part)
    paths = [(w.start, w.end, False) for w in _words(text) if w.kind == "path"]
    out, at = [], 0
    for start, end, signs in sorted([*((*span, True) for span in kept), *paths,
                                     (len(text), len(text), False)]):
        inside = text[max(at, start):end]
        out += [GLUE.sub(" ", shown(text[at:max(at, start)])), shown(inside) if signs else inside]
        at = max(at, end)
    return "".join(out)


def _has_order(words, program_names):
    request = _Rest(_GAP if w in program_names else w for w in words)
    if request.take(*VERSION):
        request.take("needs an update")
    request.drop(*USED)
    return request.take(*ORDERS, *WRITE, *UPDATE, *INSTALL)


def _route(text, look, bare=None):
    typed, words = _clean(text), _words(text)
    if _secret(text, words, bare):  # first: before a "dont" and any answer that repeats words
        return _because(Nothing(PASSWORD), "password")
    if re.search("log|sign|account", typed) and _sign_in(
            text, words, lambda: _note(_Rest(words), look, text, {})[1]):
        return _because(Nothing(SIGN_IN), "sign_in")
    if not words:
        return _because(Nothing("You typed nothing."), "empty")
    memo = {}       # for this request only, see _plain_once and _refuse
    span = _note(_Rest(words), look, text, memo)[1]     # where a note's own text is
    if span and FORGET.search(typed):
        start, end = span
        body = FORGET.sub(" ", _clean(text[start:end]))
        typed = _clean(text[:start]) + body + _clean(text[end:])
    cant = None
    allowed = {match.start(1) for match in ABOUT_YOU.finditer(typed)}
    for stop in STOP.finditer(typed):
        if stop.start() not in allowed:
            return _because(Nothing(STOPPED.format(stop[0])), "stopped")
        cant = stop[0]
    if cant:
        memo["program_names"] = set()
        # Keep the original positions and any punctuation between sentences.
        intro = ABOUT_YOU.match(typed)
        if (intro and typed[intro.end():intro.end() + 1].isspace()
                and len(_sentences(words, text)) == 1):
            words = words[len(typed[:intro.end()].split()):]
            if [w.low for w in words[-2:]] == ["this", "is"] and _Rest(words).take(*VERSION):
                words = words[:-2]
    answer = _match(words, look, text, memo=memo)
    shown = answer if isinstance(answer, Job) else _fixed(answer, words, look, text, memo, span)
    if cant:
        # A spelling fix elsewhere can reveal a name. Check both readings for orders.
        names = memo["program_names"].intersection(words)
        fixed = memo.get("corrected")
        if _has_order(words, names) or fixed and _has_order(fixed, names):
            return _because(Nothing(STOPPED.format(cant)), "stopped")
        jobs = (shown,) if isinstance(shown, Job) else getattr(shown, "jobs", ())
        if jobs != _reads(jobs) or not jobs and not _Rest(words).take(*SIZE, *VERSION):
            return _because(Nothing(STOPPED.format(cant)), "stopped")
        if isinstance(shown, Job) and shown.name in ("theme_state", "bluetooth_state"):
            typed = ABOUT_YOU.sub("check", typed)
    found = list(memo.get("refused") or ())     # what the rules found, in any reading
    for why in _unseen(typed, words, span, shown):    # after what the rules found
        _refuse(memo, why)
    both = _both_ways(text, words, span, look)
    if both:
        _refuse(memo, "changed_mind")
    # A refusal found anywhere, in the words as typed or after a spelling fix, holds for the
    # whole request: REX may show another answer, but nothing may read the request again.
    refused = memo.get("refused")
    # Only the gate found a "dont": REX starts nothing, as for a typed one. But not for one in
    # a note's own text, a name or a path, which may be no "dont" ("visit notre dame").
    # Also after another refusal, but not where the rules read "no" as taking a switch back
    # and offer nothing ("turn off bluetooth. no, on")
    stop = (refused and "stopped" in refused and not (isinstance(shown, Nothing)
                                                      and "changed_mind" in found)
            and _gate_stop(_told(words, span)))
    if stop:
        return _because(Nothing(STOPPED.format(stop)), "stopped")
    # Only the gate found a "cant" or a switch asked both ways: REX shows what it shows for
    # the word typed whole ("de-lete it" as "delete it"), or for the two jobs, also after
    # another refusal ("yes turn on bluetooth, un-install it"), as for a typed one. For the switch,
    # not where the rules read one clear job, or read one sentence and ask which one with no
    # button ("turn bluetooth on and off") or offer the side asked last ("dark mode, can you
    # turn that off")
    if refused and "cant" in refused:
        whole = _whole_cant(text, _told(words, span))
        plain = whole and route(whole, look)    # no word there is split now, so this ends
        if plain and plain.why in REFUSALS:
            return plain
    offered = [(job.name, job.input) for job in getattr(shown, "jobs", ())]     # a Job has none
    if (refused and "changed_mind" in refused and "changed_mind" not in found and both
            and (isinstance(shown, Nothing) or shown.why == "sentences"
                 or offered and (both[1].name, both[1].input) not in offered)):
        said = CHANGED_MIND.format(*(job.says for job in both))
        # The clear jobs of other sentences keep their buttons, as in _each_sentence, also
        # after a spelling fix ("how big is steam. trun bluetooth on, actually off")
        jobs = getattr(shown, "jobs", ()) if shown.why in ("sentences", "spelling") else ()
        jobs = tuple(job for job in jobs if job.name != both[0].name)
        return _because(Guess(f"{said}\n{CLEAR_PART}", jobs) if jobs
                        else Nothing(f"{said}\nI started nothing. {I_CAN}"), "changed_mind")
    return _because(shown, refused[0]) if refused else shown


def _whole_cant(text, told):
    """text with each word of CANT that is split in two or three parts typed whole, outside
    told: "de-lete it" as "delete it", "un install chrome" as "uninstall chrome". None if
    there is none."""
    parts = [(m[0].lower(), w.start + m.start(), w.start + m.end())
             for w in told for m in re.finditer(r"[^\W\d_]+", text[w.start:w.end])]
    out, at, i = [], 0, 0
    while i < len(parts):
        for j in (i + 2, i + 3):
            whole = "".join(part for part, _, _ in parts[i:j])
            if j <= len(parts) and CANT_FORM.fullmatch(whole):
                out += [text[at:parts[i][1]], whole]
                at, i = parts[j - 1][2], j
                break
        else:
            i += 1
    return "".join([*out, text[at:]]) if out else None


def _names(words):
    """The words after "called" or "named": names, never orders."""
    return {b for a, b in zip(words, words[1:]) if a.kind == "word" and a.low in ("called",
                                                                                "named")}


def _told(words, span, quotes=False):
    """The words outside a note's own text (span), a name (see _names), a path, and words in
    quotes unless quotes."""
    names = _names(words)
    return [w for w in words if (w.kind == "word" or quotes and w.kind == "quote")
            and w not in names and not (span and span[0] <= w.start and w.end <= span[1])]


def _tokens(told):
    return [t for w in told for t in re.findall(r"[^\W\d_]+|\d+", w.low)]


def _says_no(told):
    """The first way to say no in told, see NO_WORDS, or None."""
    tokens = _tokens(told)
    for before, word, after in zip(["", *tokens], tokens, [*tokens[1:], ""]):
        if word in NO_WORDS and not (word == "no" and (after.isdigit() or before == "or"
                                                       or after in NO_FINE)):
            return word
        if (word, after) in NO_RUNS or word == "stop" and after.endswith("ing") and (
                after != "using"):      # "stop using dark mode" asks for light mode
            return f"{word} {after}"
    return None


def _gate_stop(told):
    """The first word in told that _unseen reads as a "dont": mistyped or glued ("dnot",
    "dontturnon"), or another way to say no. Each different word is looked at once, so a long
    request stays quick."""
    return next((low for low in dict.fromkeys(_tokens(told))
                 if _mistyped_stop(low) or GLUED_STOP.fullmatch(low)), None) or _says_no(told)


def _fixed(answer, words, look, text, memo, span):
    """The answer after a spelling fix, if one changes a word. A matcher gets the words as
    typed, never the fixed ones."""
    names = {w.start for w in memo.get("program_names", ())}
    fixed, changes = _spell(words, span, names)
    if changes:
        second = _match(fixed, look, text, memo=memo)
        protected = {w.start for w in memo.get("version_names", ())}
        if any(a != b and a.start in protected for a, b in zip(words, fixed)):
            fixed, changes = _spell(words, span, protected | names)
            if not changes:
                return answer
            second = _match(fixed, look, text, memo=memo)
        memo["corrected"] = fixed
        read = f"I read {', '.join(changes)}."
        if isinstance(second, Job):
            shown = _because(Guess(f"{read} Do you mean this?", (second,)), "spelling", True)
        # A fix that went wrong must not take away the jobs that the words as typed found.
        elif getattr(answer, "jobs", ()) and not getattr(second, "jobs", ()):
            shown = answer
        elif isinstance(second, Guess):
            shown = Guess(f"{read} {second.question}", second.jobs)
            if second.why == "quote_it":        # only you can say where the path ends
                shown = _because(shown, "quote_it")
            else:
                shown = _because(shown, second.why if second.why == "unknown_words"
                                 else "spelling", True)
        elif second != Nothing(CAN):
            shown = second
        else:
            shown = answer
        return shown
    return answer
