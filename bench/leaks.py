"""Keep the meaning matcher's examples apart from the sentences REX is tested on, so that a score
measures understanding, not recall.

Each example is compared with each test sentence in three ways, after lower case and without
punctuation. The limits are fixed: an example over one is rewritten, and a limit is never
loosened to let an example pass.
"""
import difflib
import re

RUN = 3             # no run of this many words in both
MOST_SHARED = 0.5   # at most this part of all the content words of the two is in both
MOST_ALIKE = 0.6    # difflib's ratio of the two, either way round, at most this
LIMITS = ("run", "shared", "alike")

# Words that say little about what is asked. Every other word is a content word.
SMALL_WORDS = frozenset("""
    a an the this that these those it its i me my mine you your we our us he him his she her
    they them their am is are was were be been being do does did have has had will would can
    could shall should may might must to of in on at by for from with about into onto over under
    up down out off and or but if then so than as not no nor too very just also please what
    which who whom whose when where why how there here all any each every some
""".split())


def words(text):
    return re.findall(r"[^\W_]+", text.casefold())


def content_words(text):
    return set(words(text)) - SMALL_WORDS


def _runs(found):
    return {tuple(found[i:i + RUN]) for i in range(len(found) - RUN + 1)}


def broken(example, sentence):
    """The limits that the two break, as fixed words in the order of LIMITS."""
    first, second = words(example), words(sentence)
    found = []
    if _runs(first) & _runs(second):
        found.append("run")
    mine, theirs = content_words(example), content_words(sentence)
    if mine | theirs and len(mine & theirs) / len(mine | theirs) > MOST_SHARED:
        found.append("shared")
    one, other = " ".join(first), " ".join(second)
    if max(difflib.SequenceMatcher(None, one, other).ratio(),
           difflib.SequenceMatcher(None, other, one).ratio()) > MOST_ALIKE:
        found.append("alike")
    return tuple(found)


def leaks(examples, sentences):
    """(example, sentence id, limits) for each pair over a limit. sentences: (id, text) pairs."""
    return [(example, id, found) for example in examples for id, text in sentences
            if (found := broken(example, text))]
