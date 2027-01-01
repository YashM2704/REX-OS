"""Fill one fixed phrase and let the router supply the job's inputs. Run nothing."""
import re
import unicodedata

from rex import router


PHRASES = {
    "program_size": ("how big is {program}",),
    "path_size": ("how big is {path}",),
    "path_language": ("programming language of {path}",),
    "file_structure": ("structure of {path}",),
    "recent_files": ("files opened {when}",),
    "changed_files": ("files changed in {folder} {when}",),
    "largest_items": ("biggest files in {folder}",),
    # Without a name the router offers its default on one button.
    "desktop_note": ("write a note called {name} saying {text}", "write a note saying {text}"),
    "bluetooth_state": ("bluetooth status",),
    "bluetooth_set": ("turn bluetooth {state}",),
    "theme_state": ("which theme is on",),
    "theme_set": ("switch to {mode} mode",),
    "program_version": ("version of {program}",),
    "program_update": ("update {program}",),
    "package_version": ("version of {package}",),
    "package_install": ("install {package}",),
}
VALUES = {"state": ("on", "off"), "mode": ("light", "dark")}
DAY_LINKS = {"before", "until", "till", "after", "or", "except"}
DAY = rf"(?:{router._DATE}|{'|'.join(router.DAYS)})"
# Every two days with a link between them, overlapping ones too: in "10 April to 14 April to
# 16 April", both "10 April to 14 April" and "14 April to 16 April".
RANGES = re.compile(rf"(?=(\b(?:{DAY}|{router._NUMBER}) (?:to|and|until|till|-) {DAY}\b))".replace(
    " ", r"\s+"), re.I)
SWITCH_WORDS = {"on": router.ON, "off": router.OFF, "light": ("light",), "dark": ("dark",)}
# Read only when the text has neither "light" nor "dark": "this white screen, make it dark".
COLOUR_WORDS = {"light": ("white",), "dark": ("black",)}
REASONS = ("unknown_job", "wrong_type", "missing_blank", "extra_blank", "bad_value",
           "not_exact", "separator", "second_order", "quotes", "refused", "no_job",
           "many_jobs", "wrong_job", "unread_target", "conflict")

# Only the body of a note can contain another order.
ORDERS = {phrase.split()[0] for phrases in (
    router.ORDERS, router.UPDATE, router.WRITE, router.INSTALL, router.QUESTION, router.CANT,
    router.STRUCTURE, router.VERSION, router.SIZE, router.MOST, router.LANGUAGE, router.RECENT,
    ("bluetooth", "bt", "dark", "light", "theme", "changed", "opened", "files", "show", "list",
     "find", "check", "tell", "give", "get", "open", "send", "run", "download", "copy", "move",
     "close", "launch")) for phrase in phrases}


def _second_order(value):
    """Allow lists and day ranges such as 'Monday and Wednesday'."""
    # Compare only. The phrase gets the original characters.
    words = re.findall(r"[^\W_]+", unicodedata.normalize("NFKC", value).casefold())
    return "and" in words and not ORDERS.isdisjoint(words[words.index("and") + 1:])


def _standalone(value, text):
    before = r"""(?:^|[\s"'“”‘’(\[{])"""
    # A dot in a filename or the colon in a drive path is not sentence punctuation.
    after = r"""(?=$|[\s"'“”‘’)\]}!?;,]|[.:](?=$|[\s"'“”‘’)\]}!?;,]))"""
    return re.search(before + re.escape(value) + after, text)


def _check(blank, value, text):
    if blank in VALUES:
        return "" if value in VALUES[blank] else "bad_value"
    if not value.strip() or not value.isprintable() or not _standalone(value, text):
        return "not_exact"
    if blank == "text":
        return ""
    # A final mark or a dot within a name or version does not separate two orders.
    if re.search(r"[?!;].|\.\s", value.rstrip()):
        return "separator"
    return "second_order" if _second_order(value) else ""


def _fill(phrase, spans):
    """Quote literal text and paths with spaces. Leave 'D drive' for the drive rule."""
    words = spans.copy()
    for blank, value in spans.items():
        path = blank in ("folder", "path") and re.match(r"(?:[A-Za-z]:[\\/]|\\\\)", value)
        if blank in ("name", "text") or path and " " in value:
            if '"' not in value:
                words[blank] = f'"{value}"'
            elif "”" not in value:
                words[blank] = f"“{value}”"
            else:
                return None
    return phrase.format_map(words)


def _one(answer, job):
    """A refusal can be attached even to a job or a single button."""
    if answer.why in router.REFUSALS:
        return None, "refused"
    if isinstance(answer, router.Guess):
        if len(answer.jobs) > 1:
            return None, "many_jobs"
        if not answer.jobs:
            return None, "no_job"
        answer = answer.jobs[0]
        if answer.why in router.REFUSALS:
            return None, "refused"
    if not isinstance(answer, router.Job):
        return None, "no_job"
    if answer.name != job:
        return None, "wrong_job"
    return answer, ""


def resolve(job, spans, text, look, *, routed=None):
    """Return (router job, '') or (None, fixed reason). Share routes only within one request."""
    if type(job) is not str or type(spans) is not dict or type(text) is not str or any(
            type(k) is not str or type(v) is not str for k, v in spans.items()):
        return None, "wrong_type"
    if job not in PHRASES:
        return None, "unknown_job"
    mismatch = "extra_blank"
    for phrase in PHRASES[job]:
        blanks = set(re.findall(r"{(\w+)}", phrase))
        if blanks == spans.keys():
            break
        if spans.keys() < blanks:
            mismatch = "missing_blank"
    else:
        return None, mismatch
    if not text.strip():
        return None, "not_exact"
    for blank, value in spans.items():
        if reason := _check(blank, value, text):
            return None, reason
    filled = _fill(phrase, spans)
    if filled is None:
        return None, "quotes"

    # Dropping words must not drop a refusal. Quoting a span can hide 'yes' or 'delete'.
    def route(words):
        if routed is None:
            return router.route(words, look)
        if words not in routed:
            routed[words] = router.route(words, look)
        return routed[words]

    typed = route(text)
    if typed.why in router.REFUSALS:
        return None, "refused"
    for blank, value in spans.items():
        if blank not in VALUES and route(value).why in router.REFUSALS:
            return None, "refused"
    answer = route(filled)
    if "when" in spans:
        when = spans["when"]
        match = _standalone(when, text)
        start, end = match.end() - len(when), match.end()
        for pair in RANGES.finditer(text):
            first, last = pair.span(1)
            if first < start < last or first < end < last:
                return None, "unread_target"
    found, reason = _one(answer, job)
    if not found:
        return None, reason
    if "when" in spans:
        # A shorter span must not hide a modifier immediately beside it.
        before = text[:start].split()
        after = text[end:].split()
        if any(w.casefold() in DAY_LINKS for w in before[-1:] + after[:1]):
            return None, "unread_target"
        # The displayed question can omit words. Check what the day rule consumed.
        days = router._Rest(router._words(when))
        router._period(days, look.today())
        if any(w.low in DAY_LINKS for w in days.words):
            return None, "unread_target"
        if isinstance(answer, router.Guess):
            unread = answer.question.partition("I did not understand:")[2]
            if any(c.isdigit() for c in unread):
                return None, "unread_target"
    if spans.keys() & {"path", "folder", "program", "package"}:
        # A single button can drop part of a target. Isolate the folder from time words.
        if job == "changed_files":
            answer = route(_fill(phrase, {**spans, "when": "today"}))
            plain, reason = _one(answer, job)
            if reason == "refused":
                return None, reason
            if not plain or plain.input["folder"] != found.input["folder"]:
                return None, "unread_target"
        if isinstance(answer, router.Guess) and "I did not understand:" in answer.question:
            return None, "unread_target"
    # A note saying "update Epic" must not become an update, even on a single button.
    offered = (typed,) if isinstance(typed, router.Job) else getattr(typed, "jobs", ())
    if not typed.may_match and found not in offered:
        return None, "conflict"
    if job in ("bluetooth_set", "theme_set"):
        if any(other.name == job and other.input != found.input for other in offered):
            return None, "conflict"
        blank, picked = next(iter(spans.items()))
        other = next(value for value in VALUES[blank] if value != picked)
        words = {w.low for w in router._words(text) if w.kind == "word"}
        for side in (SWITCH_WORDS, COLOUR_WORDS):
            mine, theirs = side.get(picked, ()), side.get(other, ())
            if not words.isdisjoint((*mine, *theirs)):
                if words.isdisjoint(mine):
                    return None, "conflict"
                break
    return found, ""
