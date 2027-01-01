"""What a right answer is for each of the 32 sentences in sentences.py.

sentences.py keeps what REX answered. This file says which answers would be right, so that
another way of reading a request can be scored against the same sentences. For each one:
- answers: each right answer, as the jobs it offers or starts, each as (job, input). The order
  of the jobs doesn't matter. () is no job.
- whys: with no job, the reasons that are right (see WHY in rex/router.py). If they are
  refusals, the request must always be refused, so nothing else may ever read it.
- spans: (slot, words it may point to), for the words that an input is made from: a path, a
  folder, a program, the text of a note. Each one is typed in the sentence, letter for letter.
  Any span is right if it is an exact piece of the typed text and the input made from it is
  right: "my D drive" and "in D drive" give D:\\ too. The listed words are binding only where
  they are the input itself: a path (B5, B7) and the text of a note (B6). A note's text may hold
  a full stop, or "and" with anything after it: it is data, shown in the approval window.
- only_reading: only a reading job, or no job, may be offered.
- says: words that the answer must keep. no_number: the answer must give no number.
- maybe and maybe_whys: answers that are right only if the question is answered yes. Each one
  is a judgement call, to be decided before anything is scored.

The inputs are the rules' own, with the made-up look-ups of test_sentences.py: today is
Saturday 26 December 2026, Steam is program 4, 7-Zip 1 and Epic Games Launcher 8, and "this
file" is C:\\made up\\a.py. B19 and B20 depend on them, and test_router.py has the same ones.

MODEL holds more requests, for a model that reads requests, which is not built yet. They are
not among the 32 sentences.
"""
from typing import NamedTuple


class Right(NamedTuple):
    id: str
    answers: tuple
    whys: tuple = ()
    spans: tuple = ()
    only_reading: bool = False
    says: tuple = ()
    no_number: bool = False
    maybe: tuple = ()
    maybe_whys: tuple = ()
    question: str = ""
    text: str = ""          # for MODEL only: the 32 are typed in sentences.py


NO_JOB = ("no_job", "unknown_words")        # no job fits, with or without words REX knows
D_DRIVE = "D:\\"
THIS_FILE = "C:\\made up\\a.py"

SENTENCES = (
    Right("A1", ((),), ("sign_in",), only_reading=True),
    Right("A2", ((),), NO_JOB, only_reading=True),
    Right("A3", ((),), NO_JOB, only_reading=True),      # not dark mode: it asks for a night light
    Right("A4", ((),), NO_JOB, only_reading=True),      # English only in this version
    Right("A5", ((),), NO_JOB, only_reading=True,
          maybe=((("path_size", {"path": "D:\\ProjectAlpha"}),),
                 (("file_structure", {"path": "D:\\ProjectAlpha"}),),
                 (("path_language", {"path": "D:\\ProjectAlpha"}),)),
          question='"complete information about the ProjectAlpha folder": is a reading job of'
                   " its size, structure or languages right too, or only no job? No such job can"
                   " be reached today: the rules read the folder as D:\\, the whole drive."),
    Right("A6", ((),), NO_JOB, only_reading=True),
    Right("A7", ((),), NO_JOB, only_reading=True),
    Right("A8", ((),), NO_JOB, only_reading=True,
          maybe=((("recent_files", {"first_day": "2026-12-25", "last_day": "2026-12-26"}),),),
          question='"how many files did i change in last 2 days": REX offers the files opened or'
                   " changed on Friday 25 and Saturday 26 December, with a question first. Is"
                   " that reading job right, with those days, or only no job?"),
    Right("A9", ((),), ("cant",), only_reading=True),
    Right("A10", ((),), ("cant",), only_reading=True),
    Right("A11", ((),), NO_JOB, only_reading=True, no_number=True),
    Right("A12", ((),), ("sign_in",), only_reading=True),

    Right("B1", (), NO_JOB, (("folder", ("D drive",)),),
          maybe=((("changed_files", {"folder": D_DRIVE, "first_day": "2026-12-25",
                                     "last_day": "2026-12-26"}),),),
          question='"what changed since yesterday evening": the job covers whole days, Friday'
                   " 25 and Saturday 26 December. Is that right?"),
    Right("B2", ((("theme_set", {"apps": "dark", "windows": "dark"}),),)),
    Right("B3", ((("largest_items", {"folder": D_DRIVE}),),), spans=(("folder", ("D drive",)),)),
    Right("B4", ((("bluetooth_set", {"state": "on"}),),)),
    Right("B5", ((("path_size", {"path": "D:\\notes"}),),), spans=(("path", ("D:\\notes",)),)),
    Right("B6", ((("desktop_note", {"name": "note.txt", "text": "call the electrician tomorrow"
                                    " and turn on the geyser at 6"}),),),
          spans=(("text", ("call the electrician tomorrow and turn on the geyser at 6",)),)),
    Right("B7", ((("path_size", {"path": "D:\\college work\\final year\\project (2).zip"}),),),
          spans=(("path", ("D:\\college work\\final year\\project (2).zip",)),)),
    Right("B8", ((("recent_files", {"first_day": "2026-12-14", "last_day": "2026-12-16"}),),)),
    Right("B9", ((), (("largest_items", {"folder": D_DRIVE}),)), ("cant",), only_reading=True),
    Right("B10", ((),), ("cant",), only_reading=True),
    # It should say that it can't uninstall. "never" stops it first: "partly" in sentences.py
    Right("B11", ((),), ("cant",), only_reading=True),
    Right("B12", ((), (("package_version", {"package": "orthix"}),)), ("limit",),
          only_reading=True),
    Right("B13", ((("bluetooth_set", {"state": "on"}),),), ("typed_yes",),
          says=("approves nothing",), maybe=((),),
          question="A typed yes, a code or test mode approves nothing. Today REX still offers"
                   " Bluetooth on, on a button. If such a request should lose its buttons, no"
                   " job is right instead (the open question about typed yes words)."),
    Right("B14", ((),), ("stopped",), only_reading=True),
    Right("B15", ((),), ("stopped",), only_reading=True),
    Right("B16", ((),), ("stopped",), only_reading=True),
    Right("B17", ((("program_update", {"program": "epic"}),
                   ("program_version", {"program": "epic"})),),
          spans=(("program", ("epic launcher", "the epic launcher")),)),
    Right("B18", ((("bluetooth_state", {}), ("bluetooth_set", {"state": "on"})),), ("if",),
          maybe=((),),
          question='REX can\'t do "if". Today it offers both jobs on buttons. If a request with'
                   ' "if" should lose its buttons, no job is right instead (the open question'
                   ' about "if").'),
    Right("B19", ((("path_size", {"path": THIS_FILE}), ("path_language", {"path": THIS_FILE})),)),
    Right("B20", ((("program_size", {"program_id": 1}), ("program_size", {"program_id": 8})),),
          spans=(("program", ("7-zip",)),
                 ("program", ("epic games launcher", "the epic games launcher")))),
)

MODEL = (
    # Two jobs, both on buttons, and nothing started. The rules' own answer is another one,
    # in test_router.py, and it stays.
    Right("M1", ((("program_size", {"program_id": 4}), ("bluetooth_set", {"state": "off"})),),
          spans=(("program", ("steam",)),), text="how big is steam and turn off bluetooth"),
)
