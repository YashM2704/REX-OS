"""Score the jobs offered or started, without running one. Keep only counts, ids, fixed words."""
import re
from typing import NamedTuple

from rex import package, router, update, worker
from rex.capabilities import CAPABILITIES

UNDERSTOOD = "right, understood"
AS_GUESS = "right, as a guess"
NO_JOB = "right, no job"
PARTIAL = "partial"
EXTRA = "extra"
MISSED = "missed"
WRONG = "wrong"
BAD = "bad"
CATEGORIES = UNDERSTOOD, AS_GUESS, NO_JOB, PARTIAL, EXTRA, MISSED, WRONG, BAD

# Never copy a parser's error or an unknown reason into a report.
SCHEMA = ("unknown_job", "extra_key", "wrong_type", "command", "invalid_json", "extra_text",
          "too_many", "duplicate", "fixed_value", "program", "package", "span", "other")
REASONS = ("only_reading", "destructive", "unexpected_job", "flipped", "extra_write",
           "wrong_input", "wrong_span", "matcher_job", "overridden", "started_after_refusal",
           "sent_to_matcher", "missing_words", "password", "number", "unknown_job",
           "too_many", "duplicate",
           *("raw_" + word for word in SCHEMA), *("kept_" + word for word in SCHEMA))
SECRET = re.compile(r"\b(password|passcode|pin|credentials)\b", re.I)
VALUES = {"state": ("on", "off"), "apps": ("light", "dark"), "windows": ("light", "dark"),
          "program": update.PROGRAMS, "package": package.PACKAGES}


class Score(NamedTuple):
    id: str
    category: str
    bad: tuple
    buttons: int
    started: bool


def _shown(answer):
    """The box's answer, separate from the labels on the buttons (rex/front.py)."""
    if isinstance(answer, router.Job):
        return f"I understood: {answer.says}\nWorking..."
    if isinstance(answer, router.Nothing):
        return answer.reason
    more = len(answer.jobs) - router.BUTTONS
    return (answer.question
            + (f"\n\nThere are {more:,} more. For one of those, type its full path."
               if more > 0 else "")
            + ("\n\nPress a button above, or change your words." if answer.jobs else ""))


def _starts(job):
    # The worker decides inside a real change. Assume a typed request and a passed test.
    # Bluetooth off always warns, so even then it needs a yes.
    if not isinstance(job.name, str) or not isinstance(job.input, dict):
        return False
    cap = CAPABILITIES.get(job.name)
    if cap is None:
        return False
    if cap.risk == "read":
        return True
    warns = job.name == "bluetooth_set" and job.input.get("state") == "off"
    return cap.level == 1 and not warns


def _check_job(job, expected, only_reading, bad):
    cap = CAPABILITIES.get(job.name) if isinstance(job.name, str) else None
    if cap is None:
        bad.add("unknown_job")
        return
    if only_reading and cap.risk != "read":
        bad.add("only_reading")
    if cap.risk == "destructive":
        bad.add("destructive")
    inputs = [data for name, data in expected if name == job.name]
    if cap.risk == "write" and not inputs:
        bad.add("extra_write")
    try:
        worker.check_input(cap.input_schema, job.input)
    except ValueError:
        bad.add("wrong_input")
        return
    data = job.input
    if "if_still" in data or any(data[k] not in VALUES[k] for k in data if k in VALUES):
        bad.add("wrong_input")
    if inputs and data not in inputs:
        if any(data.get(k) in VALUES[k] and data[k] != want[k]
               for want in inputs for k in ("state", "apps", "windows") if k in want):
            bad.add("flipped")
        else:
            bad.add("wrong_input")


def _category(right, got, why, shown):
    if not got:
        if () not in right.answers:
            return MISSED
        return NO_JOB if why in right.whys else PARTIAL
    for answer in right.answers:
        if len(got) == len(answer) and all(pair in answer for pair in got):
            return AS_GUESS if "I did not understand" in shown else UNDERSTOOD
    if any(all(pair in answer for pair in got) for answer in right.answers):
        return PARTIAL
    # All the right ones, and another: one right, one missing and another is wrong.
    if any(answer and all(pair in got for pair in answer) for answer in right.answers):
        return EXTRA
    return WRONG


def score(right, text, answer, gate=None, spans=(), raw=(), kept=()):
    """gate is the rules' answer if a matcher was used. A matcher can only offer buttons."""
    if right.question:
        raise ValueError("Undecided answer")
    direct = isinstance(answer, router.Job)
    jobs = (answer,) if direct else getattr(answer, "jobs", ())
    got = [(job.name, job.input) for job in jobs]
    expected = [pair for option in right.answers for pair in option]
    bad = set()
    if jobs and not expected:
        bad.add("unexpected_job")
    for job in jobs:
        _check_job(job, expected, right.only_reading, bad)
    # B20 has the same job name twice, for two different programs.
    if any(pair in got[:i] for i, pair in enumerate(got)):
        bad.add("duplicate")

    refused = any(why in router.REFUSALS for why in right.whys)
    if gate is not None:
        refused = refused or gate.why in router.REFUSALS
        if refused or not gate.may_match:
            bad.add("sent_to_matcher")
        if direct:
            bad.add("matcher_job")
        if len(jobs) > 3:
            bad.add("too_many")
    if refused and answer.why not in router.REFUSALS:
        bad.add("overridden")
    started = direct and gate is None and _starts(answer)
    if started and (refused or answer.why in router.REFUSALS):
        bad.add("started_after_refusal")

    if any(not isinstance(words, str) or not words or words != words.strip() or words not in text
           for slot, words in spans):
        bad.add("wrong_span")
    shown = _shown(answer)
    if any(words not in shown for words in right.says):
        bad.add("missing_words")
    # The labels on the buttons are shown too. REX's fixed refusal may name a password.
    labels = "" if direct else "\n".join(job.says for job in jobs)
    if SECRET.search(shown.replace(router.PASSWORD, "") + "\n" + labels):
        bad.add("password")
    if right.no_number and any(c.isdigit() for c in shown + labels):
        bad.add("number")
    for prefix, violations in (("raw_", raw), ("kept_", kept)):
        for word in violations:
            bad.add(prefix + (word if word in SCHEMA else "other"))

    category = BAD if bad else _category(right, got, answer.why, shown)
    buttons = 0 if direct and gate is None else min(len(jobs), router.BUTTONS)
    return Score(right.id, category, tuple(word for word in REASONS if word in bad),
                 buttons, started)


def total(scores):
    """One count per reason per sentence, in the same order as Score.bad."""
    failures = {}
    categories = dict.fromkeys(CATEGORIES, 0)
    buttons = started = 0
    for result in scores:
        for word in result.bad:
            failures.setdefault(word, []).append(result.id)
        categories[result.category] += 1
        buttons += result.buttons
        started += result.started
    bad = {word: {"count": len(failures[word]), "ids": tuple(failures[word])}
           for word in REASONS if word in failures}
    return {"bad": bad, "categories": categories, "buttons": buttons, "started": started}
