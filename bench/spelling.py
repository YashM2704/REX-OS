"""Check tests/spelling.py and return Right entries for scoring.

Define SENTENCES = numbered(entries) with Sentence(text, job, words, id=None,
why=None) entries from bench.spelling. Map phrase fields to exact typed words
except state and mode, which take the intended choice. Use None and {} for
no job. Give a router.WHY word or tuple of words for why. Without why,
no job means no job fits. Ids use ASCII letters, digits,
underscores and hyphens. Missing ids take the first free S1, S2, ... in
order. load() returns "not here" if the file is absent.
"""
import re
import runpy
import sys
from pathlib import Path
from typing import NamedTuple

from bench import phrases
from bench.matchers import BLANKS
from rex import router
from rex.capabilities import CAPABILITIES

TESTS = Path(__file__).resolve().parents[1] / "tests"
_paths = sys.path[:]
try:
    sys.path.insert(0, str(TESTS))
    from expected import NO_JOB, Right
    from test_sentences import Look
finally:
    sys.path[:] = _paths


class Sentence(NamedTuple):
    text: str
    job: str | None
    words: dict
    id: str | None = None
    why: str | tuple[str, ...] | None = None


def _right(item, key):
    text, name, words = item.text, item.job, item.words
    whys = item.why
    if whys is None:
        whys = NO_JOB if name is None else ()
    else:
        if isinstance(whys, str):
            whys = (whys,)
        if not isinstance(whys, tuple) or not whys or any(
                type(w) is not str or not w or w not in router.WHY for w in whys):
            raise ValueError(key + " unknown_why")
    if name is not None and (type(name) is not str or name not in BLANKS):
        raise ValueError(key + " unknown_job")
    if type(words) is not dict:
        raise ValueError(key + " bad_input")
    if set(words).difference(*BLANKS.get(name, ())):
        raise ValueError(key + " extra_field")
    if name is None:
        return Right(key, ((),), whys, only_reading=True, text=text)
    for form, phrase in zip(BLANKS[name], phrases.PHRASES[name]):
        if words.keys() == set(form):
            break
    else:
        raise ValueError(key + " missing_field")
    if name in ("bluetooth_set", "theme_set"):
        field, = form
        value = words[field]
        if type(value) is not str or value not in phrases.VALUES[field]:
            raise ValueError(key + " bad_input")
        inputs = {"state": value} if field == "state" else {"apps": value, "windows": value}
        return Right(key, (((name, inputs),),), whys, text=text)
    for blank, value in words.items():
        if (type(value) is not str or not value or not value.isprintable()
                or value != value.strip() or not phrases._standalone(value, text, blank)):
            raise ValueError(key + " not_exact")
    try:
        # An expected refusal blocks resolution of the original request.
        source = phrases._fill(phrase, words) if set(whys).intersection(router.REFUSALS) else text
        job, _ = phrases.resolve(name, words, source, Look())
    except (ValueError, OverflowError):
        raise ValueError(key + " bad_input") from None
    if job is None:
        raise ValueError(key + " bad_input")
    spans = tuple((field, (value,)) for field, value in words.items())
    return Right(key, (((name, job.input),),), whys, spans=spans, text=text,
                 only_reading=CAPABILITIES[name].risk == "read")


def numbered(sentences):
    """Reserve explicit ids before assigning numbers for all readers."""
    sentences = list(sentences)
    used = set()
    for i, item in enumerate(sentences, 1):
        key = getattr(item, "id", None)
        if key is not None:
            if type(key) is not str or not re.fullmatch(r"[A-Za-z0-9_-]+", key):
                raise ValueError(f"S{i} bad_id")
            if key in used:
                raise ValueError(key + " duplicate_id")
            used.add(key)

    number = 1
    for i, item in enumerate(sentences):
        if item.id is None:
            while f"S{number}" in used:
                number += 1
            sentences[i] = item._replace(id=f"S{number}")
            number += 1
    return sentences


def check(sentences):
    seen, rights = set(), []
    for item in numbered(sentences):
        key = item.id
        if type(item.text) is not str or not item.text.strip():
            raise ValueError(key + " empty")
        normalized = " ".join(item.text.casefold().split())
        if normalized in seen:
            raise ValueError(key + " duplicate")
        seen.add(normalized)
        rights.append(_right(item, key))
    return tuple(rights)


def load(path=TESTS / "spelling.py"):
    if not path.exists():
        return "not here"
    return check(runpy.run_path(str(path))["SENTENCES"])
