"""Run:  python -m unittest discover tests

Nothing here reads the real windows, the real programs or any file. The look-ups are made up.
"""
import sys
import time
import unittest
from datetime import date, datetime
from unittest import mock
from pathlib import Path

from rex import router, worker
from rex.capabilities import CAPABILITIES
from rex.router import Guess, Job, Nothing, Unsure, route

sys.path.insert(0, str(Path(__file__).parent))
from typed_requests import CLEAR, FILE, NO_JOB, UNSURE  # noqa: E402

PROGRAMS = {1: "7-Zip 26.01 (x64)", 2: "Visual Studio Code", 3: "Visual Studio 2026", 4: "Steam",
            5: "Age of Empires IV", 6: "Docker Desktop", 7: "Free Download Manager"}


class Look:
    """Made-up look-ups."""
    def today(self):
        return date(2026, 12, 26)

    def programs(self, name):
        return [(i, full) for i, full in PROGRAMS.items() if name.lower() in full.lower()]

    def program_names(self):
        return self.programs("")

    def this(self, folder, only_folders=False):
        return FILE

    def folder(self, name):
        return "C:\\Users\\x\\" + name

    def exists(self, path):
        return path in (r"D:\New folder", r"D:\notes", r"D:\photos")


class Named(Look):
    """Programs whose names hold words that REX also reads as orders."""
    MORE = {8: "Microsoft Update Health Tools", 9: "Disk Cleanup Pro", 10: "Version Control Kit"}

    def programs(self, name):
        return super().programs(name) + [(i, full) for i, full in self.MORE.items()
                                         if name.lower() in full.lower()]


class Network(Look):
    def exists(self, path):
        if path.upper().startswith(("Z:", "\\\\")):
            return None     # what the real look-up says for a network drive
        return super().exists(path)


class Unclear(Look):
    def this(self, folder, only_folders=False):
        raise Unsure("Which one?", (r"C:\a", r"C:\b"))


class Periods(unittest.TestCase):
    def check(self, when, first, last, today=None):
        look = Look()
        if today:
            look.today = lambda: today
        for prefix, job in (("files opened ", "recent_files"),
                            ("files changed in Downloads ", "changed_files"),
                            ("files changed in D:\\notes ", "changed_files")):
            with self.subTest(when=when, job=job):
                answer = route(prefix + when, look)
                self.assertIsInstance(answer, Job)
                self.assertEqual(answer.name, job)
                self.assertEqual((answer.input["first_day"], answer.input["last_day"]),
                                 (first, last))

    def test_counts(self):
        for when, first in (("last three days", "24"), ("previous 5 days", "22"),
                            ("past two weeks", "13"), ("past fortnight", "13"),
                            ("last week", "14"), ("past week", "20"),
                            ("last 24 hours", "25"), ("past 48 hours", "24")):
            last = "2026-12-20" if when == "last week" else "2026-12-26"
            self.check(when, "2026-12-" + first, last)
        self.check("previous twenty one days", "2026-12-13", "2027-01-02", date(2027, 1, 2))
        self.check("last twenty-nine days", "2026-11-28", "2026-12-26")
        self.check("last thirty hours", "2026-12-25", "2026-12-26", datetime(2026, 12, 26, 6))
        self.check("last thirty hours", "2026-12-24", "2026-12-26", datetime(2026, 12, 26, 5, 59))

    def test_weekends(self):
        self.check("last weekend", "2026-12-19", "2026-12-20")
        # On a Saturday, "the weekend" is not a recent week either.
        self.assertEqual(Look().today().weekday(), 5)
        for when in ("over the weekend", "at the weekend"):
            answer = route("recent files " + when, Look())
            self.assertNotIsInstance(answer, Job)
            self.assertFalse(getattr(answer, "jobs", ()))
        for when in ("over the weekend", "at the weekend"):
            self.check(when, "2026-12-26", "2026-12-27", date(2026, 12, 28))
            for day in (26, 27):
                look = Look()
                look.today = lambda: date(2026, 12, day)
                answer = route("files opened " + when, look)
                self.assertFalse(getattr(answer, "jobs", ()))
                self.assertNotIsInstance(answer, Job)

    def test_dates(self):
        for when in ("18 March", "March 18", "18th March", "on 18 March 2026"):
            self.check(when, "2026-03-18", "2026-03-18")
        self.check("29 February", "2024-02-29", "2024-02-29")
        self.check("31 December", "2026-12-31", "2026-12-31", date(2027, 1, 2))
        self.check("from 31 December to 2 January", "2026-12-31", "2027-01-02", date(2027, 1, 2))
        for when in ("from 10 to 14 April", "from 10 April to 14 April"):
            self.check(when, "2026-04-10", "2026-04-14")
        self.check("from 1 May to 1 May", "2026-05-01", "2026-05-01")
        self.check("between 2 and 5 May", "2026-05-02", "2026-05-05")
        self.check("March 1 to March 7", "2026-03-01", "2026-03-07")
        self.check("2026-12-01 to 2026-12-05", "2026-12-01", "2026-12-05")

    def test_a_day_as_a_limit_is_not_the_day_to_show(self):
        for when in ("before 18 March", "until yesterday", "after 2026-12-01", "till Monday"):
            with self.subTest(when=when):
                answer = route("files opened " + when, Look())
                self.assertEqual(answer, Guess(router.WHICH_DAYS))
                self.assertFalse(answer.may_match)
        self.check("since 18 March", "2026-03-18", "2026-12-26")
        for when, first, last in (("day before yesterday", "24", "24"),
                                  ("Monday until Wednesday", "21", "23")):
            job = route("files opened " + when, Look())
            self.assertEqual(job.input, {"first_day": "2026-12-" + first,
                                         "last_day": "2026-12-" + last})

    def test_short_months_and_ranges(self):
        months = "Jan Feb Mar Apr May Jun Jul Aug Sep Oct Nov Dec".split()
        for month, short in enumerate(months, 1):
            day = f"2026-{month:02}-14"
            self.check(short + ". 14", day, day)
            self.check("14th " + short, day, day)
        self.check("3 Sept", "2026-09-03", "2026-09-03")
        for when in ("dec 2 to dec 6", "Dec. 2-6", "2-6 Dec", "2 Dec. through 6 Dec.",
                     "Dec 2 - Dec 6", "2 Dec until 6 Dec", "2 dec – 6 dec"):
            self.check(when, "2026-12-02", "2026-12-06")
        self.check("nov 1 thru nov 3", "2026-11-01", "2026-11-03")
        self.check("from April 5 through April 10", "2026-04-05", "2026-04-10")
        self.check("3 may till 8 may", "2026-05-03", "2026-05-08")
        self.check("between mar 8 and mar 11", "2026-03-08", "2026-03-11")
        self.check("31 Dec. until Jan. 2 2025", "2024-12-31", "2025-01-02")
        self.check("Feb. 28-29 2024", "2024-02-28", "2024-02-29")
        self.check("between 8 Mar. and 11 Mar.", "2026-03-08", "2026-03-11")
        self.check("monday thru wednesday", "2026-12-21", "2026-12-23")
        self.check("tuesday through thursday", "2026-12-22", "2026-12-24")

    def test_misspelled_short_month(self):
        answer = route("files opened 3 Spet", Look())
        self.assertEqual(answer.jobs, (route("files opened 3 Sept", Look()),))
        self.assertEqual(answer.question, 'I read "Spet" as "sept". Do you mean this?')

    def test_short_month_limits(self):
        for when in ("mar", "may", "jan", "sun", "may i", "mar. last", "feb 30", "Dec 6-2",
                     "31 Apr thru 2 May", "Dec 2-32", "Aug 1 till Aug 5 thru Aug 9"):
            answer = route("files opened " + when, Look())
            self.assertNotIsInstance(answer, Job, when)
            self.assertFalse(getattr(answer, "jobs", ()), when)
        for link in ("until", "till", "thru", "through"):
            self.assertEqual(route(f"files opened {link} 8 may", Look()), Guess(router.WHICH_DAYS))

    def test_a_period_as_a_limit_needs_dates(self):
        for when in ("before last week", "after last month", "until last weekend",
                     "till last three days", "thru last week", "through yesterday"):
            with self.subTest(when=when):
                answer = route("files opened " + when, Look())
                self.assertEqual(answer, Guess(router.WHICH_DAYS))
                self.assertFalse(answer.may_match)

    def test_no_days(self):
        for when in ("recently", "tonight", "this morning", "10/04", "10.04", "May", "march",
                     "31 April", "29 February 2026", "2026-12-27", "18 March 2027",
                     "10 April to 31 April", "2026-12-01 to 2026-12-32", "14 April to 10 April"):
            answer = route("files opened " + when, Look())
            self.assertNotIsInstance(answer, Job, when)
            self.assertFalse(getattr(answer, "jobs", ()), when)

    def test_shared_year(self):
        self.check("from 10 April to 14 April 2025", "2025-04-10", "2025-04-14")
        self.check("28 December to 2 January 2026", "2025-12-28", "2026-01-02")
        self.check("28 December to 2 January 2025", "2024-12-28", "2025-01-02")
        self.check("29 February to 1 March 2024", "2024-02-29", "2024-03-01")

    def test_path_with_date(self):
        self.assertEqual(route(r"how big is D:\my 18 March", Look()).question, router.QUOTE_IT)
        # Only a word for opening or changing lets a date end a path: "file" alone does not.
        for text in (r"is D:\my 18 March my file", r"open my file D:\my 18 March",
                     r"my documents D:\my 18 March",
                     # A size or the largest items would be read from a path that may go on.
                     r"how big are files changed in D:\my 18 March",
                     r"largest files changed in D:\my 18 March"):
            with self.subTest(text=text):
                answer = route(text, Look())
                self.assertEqual(getattr(answer, "question", None), router.QUOTE_IT)
                self.assertFalse(getattr(answer, "jobs", ()))
        self.assertEqual(route(r"files changed in D:\my 18 March", Look()).input,
                         {"folder": "D:\\my", "first_day": "2026-03-18", "last_day": "2026-03-18"})

    def test_to_me(self):
        self.check("from 10 to 14 April to me", "2026-04-10", "2026-04-14")
        answer = route("files opened from 10 to 14 April to 16 April", Look())
        self.assertEqual(answer.question, router.WHICH_DAYS)

    def test_clock(self):
        from rex import front
        with mock.patch.object(front, "datetime") as clock:
            for hour, first in ((2, "2026-12-26"), (1, "2026-12-25")):
                clock.now.return_value = datetime(2026, 12, 26, hour)
                answer = route("files opened last two hours", front.Look(None))
                self.assertEqual(answer.input, {"first_day": first, "last_day": "2026-12-26"})

    def test_dates_that_ask(self):
        # "to" with no first day, "and" without "between", "between" without "and", and a day
        # number before a full date: each asks which days.
        for text in ("files opened to 18 March", "files opened 2 and 5 May",
                     "files opened between 18 March", "files opened between 2 to 5 May",
                     "files opened 10 to 2026-04-14"):
            with self.subTest(text=text):
                self.assertEqual(route(text, Look()).question, router.WHICH_DAYS)

    def test_or_is_not_dropped(self):
        # "or" is left for the question, so that one of two times is never picked silently.
        for text in ("files or documents opened yesterday", "files opened today or yesterday"):
            with self.subTest(text=text):
                answer = route(text, Look())
                self.assertNotIsInstance(answer, Job)
                self.assertIn("or", answer.question.rsplit(":", 1)[1].replace(",", " ").split())

    def test_unclear_days(self):
        for text in ("files opened", "files opened 31 April"):
            self.assertEqual(route(text, Look()).question,
                             "Which days? For example: yesterday, from 10 to 14 April, "
                             "or between Monday and Wednesday last week.")
        self.assertTrue({"day", "week", "hour"} <= router.SPELLED)

    def test_dotted_name(self):
        programs = {8: "Paint.NET", 9: "Paint.NET Pro", 10: "notes.txt Editor"}
        with mock.patch.dict(PROGRAMS, programs):
            self.assertEqual(route("how big is paint.net", Look()).input, {"program_id": 8})
            self.assertEqual(route("how big is notes.txt", Look()).question, router.WHICH_FILE)
            PROGRAMS[11] = "Paint.NET"
            jobs = route("how big is Paint.NET", Look()).jobs
            self.assertEqual([job.input for job in jobs], [{"program_id": 8}, {"program_id": 11}])

        class Unscanned(Look):
            def programs(self, name):
                raise Unsure("I have not scanned this computer yet.")

        # Not scanned yet: a file's name is still a file, but a program's name waits for the scan.
        self.assertEqual(route("how big is notes.txt", Unscanned()).question, router.WHICH_FILE)
        self.assertEqual(route("how big is paint", Unscanned()).question,
                         "I have not scanned this computer yet.")


class Router(unittest.TestCase):
    def test_misspelled_programs_only_offer_buttons(self):
        with mock.patch.dict(PROGRAMS, {8: "Blender"}):
            for request, typo, right in (("how big is Staem", "Staem", "Steam"),
                                         ("version of Blnder", "Blnder", "Blender"),
                                         ("whats the size of 7-Zpi", "7-Zpi", "7-Zip"),
                                         ("size of Visual Stduio Code", "Stduio", "Studio"),
                                         ("version of Steamx", "Steamx", "Steam")):
                answer = route(request, Look())
                self.assertIsInstance(answer, Guess)
                self.assertEqual(answer.jobs, (route(request.replace(typo, right), Look()),))
                self.assertIn("Do you mean this?", answer.question)
            answer = route("how big is Staem", Look())
            self.assertEqual(answer.question, 'I read "Staem" as "Steam". Do you mean this?')
            both = route("which is bigger, Staem or Blender", Look())
            self.assertEqual(both.jobs, route("which is bigger, Steam or Blender", Look()).jobs)
            self.assertIn('"Staem" as "Steam"', both.question)

    def test_program_spelling_limits(self):
        with mock.patch.dict(PROGRAMS, {8: "GIMP", 9: "VLC", 10: "Dork"}):
            self.assertEqual(route("size of Gimq", Look()).jobs, (route("size of GIMP", Look()),))
            for name in ("Gip", "Gixq", "VLT", "Xteam", "Sxyzm", "dark", "Vusual Stduio Code"):
                answer = route("size of " + name, Look())
                self.assertFalse(getattr(answer, "jobs", ()), name)
                self.assertNotIsInstance(answer, Job, name)
            look = Look()
            look.program_names = mock.Mock(side_effect=AssertionError("unexpected spelling check"))
            for name in ("Steam", "Stea", "dark", "days", "VLT", "notes.txt"):
                self.assertEqual(route("size of " + name, look), route("size of " + name, Look()))
        with mock.patch.dict(PROGRAMS, {8: "Steal", 9: "Steel", 10: "Steer", 11: "Steam"}):
            answer = route("size of Steem", Look())
            self.assertEqual(len(answer.jobs), 3)
            self.assertEqual(len({job.says for job in answer.jobs}), 3)
            self.assertIn(route("size of Steam", Look()).jobs[0], answer.jobs)
        self.assertIsInstance(route("version of Unknown", Look()), Nothing)
        self.assertEqual(route("dont tell me the size of Staem", Look()).why, "stopped")

    def test_nearest_word_of_each_program_sets_the_button_order(self):
        # "Steem" is two letters from Steal but only one from Steam.
        with mock.patch.dict(PROGRAMS, {8: "Steal Steam", 9: "Steep", 10: "Steel"}):
            answer = route("size of Steem", Look())
            self.assertIsInstance(answer, Guess)
            self.assertEqual([job.input["program_id"] for job in answer.jobs], [4, 8, 9])

    def test_words_after_a_path(self):
        answer = route(r"size of D:\stash\old.ZIP real quick", Look())
        self.assertEqual(answer.jobs, (route(r"size of D:\stash\old.ZIP", Look()),))
        self.assertEqual(route(r"D:\demo\app.py what classes does it have", Look()),
                         route(r"structure of D:\demo\app.py", Look()))
        look = Look()
        look.exists = lambda path: path == r"D:\toys\src"
        self.assertEqual(route(r"D:\toys\src which language is it", look),
                         route(r"language of D:\toys\src", look))

    def test_uncertain_paths_still_ask(self):
        text = r"D:\toys\src which language is it"
        for longer in (r"D:\toys\src which", r"D:\toys\src which language", text):
            for found in (True, None):
                look = Look()
                paths = {r"D:\toys\src": True, longer: found}
                look.exists = lambda path: paths.get(path, False)
                self.assertEqual(route(text, look), Guess(router.QUOTE_IT))
        for path in (r"D:\unknown", r"D:\x.odd", r"D:\x.py\src", r"D:\.py", r"Z:\a.py",
                     r"\\server\share\a.zip"):
            self.assertEqual(route(path + " which language is it", Network()),
                             Guess(router.QUOTE_IT), path)

    def test_cant_before_a_read(self):
        for cant in ("cant", "can't", "cannot"):
            for verb in ("tell", "remember", "recall", "find", "see", "figure", "think",
                         "say", "know"):
                text = f"{cant} {verb} if it is dark mode"
                self.assertEqual(route(text, Look()), route("is dark mode on", Look()), text)
        with mock.patch.dict(PROGRAMS, {8: "Blender"}):
            for text, clear in (("can't remember which files i opened yesterday",
                                 "files opened yesterday"),
                                ("cant find how big Steam is", "size of Steam"),
                                ("cannot figure out what version of Blender this is",
                                 "version of Blender")):
                self.assertEqual(route(text, Look()), route(clear, Look()))

    def test_cant_tell_whom(self):
        for intro in ("cant tell me", "I can't tell you", "cannot tell me"):
            for state in ("it is dark mode", "bluetooth is on"):
                text = f"{intro} if {state}"
                self.assertEqual(route(text, Look()), route(f"tell me if {state}", Look()), text)
        for text in ("cant tell me if it is dark mode and turn it off",
                     "I can't tell you if bluetooth is on unless it is dark mode"):
            self.assertNotIsInstance(route(text, Look()), Job, text)

    def test_cant_tell_you_to_check(self):
        for who in ("you", "me"):
            for tail in ("to check if it is dark mode", "to check what version of Steam"):
                text = f"I can't tell {who} {tail}"
                self.assertEqual(route(text, Look()).why, "stopped", text)
            query = "what version of Steam"
            self.assertEqual(route(f"I can't tell {who} {query}", Look()), route(query, Look()))

    def test_cant_find_program_with_update_in_its_name(self):
        for query in ("what version of Microsoft Update Health Tools needs an update",
                      "how big Microsoft Update Health Tools is on this machien"):
            with self.subTest(query=query):
                self.assertEqual(route("cant find " + query, Named()), route(query, Named()))

    def test_cant_with_an_order_in_a_program_name(self):
        for query in ("how big Microsoft Update Health Tools is",
                      "what version of Microsoft Update Health Tools"):
            answer = route("cant find " + query, Named())
            self.assertIsInstance(answer, Job)
            self.assertEqual(answer, route(query, Named()))
        with mock.patch.dict(PROGRAMS, {11: "Trun Studio", 12: "Trun Player"}):
            # Two matches still make "Trun" a name, even though it looks like "turn".
            answer = route("cant find how big Trun is", Look())
            self.assertEqual(answer, route("how big is Trun", Look()))
            self.assertEqual(len(answer.jobs), 2)
        for text in ("cant find how big Microsoft Update Health Tools is and update epic",
                     "cant find what version of Steam needs an update and udpate it",
                     "cant find how big Microsoft Update Health Toolz is",
                     "cant find the size of a file called update"):
            self.assertEqual(route(text, Named()).why, "stopped", text)

    def test_cant_about_someone_else_stops_even_a_read(self):
        for text in ("you cant tell if it is dark mode",
                     "you cant remember which files i opened yesterday",
                     "she cannot find how big Steam is", "they can't tell me if bluetooth is on"):
            answer = route(text, Look())
            self.assertIsInstance(answer, Nothing, text)
            self.assertEqual(answer.why, "stopped", text)
            self.assertFalse(answer.may_match)

    def test_cant_stops_a_corrected_order_even_if_only_a_read_is_offered(self):
        for text in ("cant find steam udpate it", "cant see bluetooth swich it on",
                     "cant find how big Steam is and trun on bluetooth",
                     "cant find how big Steam is and updte Chrome",
                     "I can't tell you if it is dark mode and wirte a note"):
            with self.subTest(text=text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Nothing)
                self.assertEqual(answer.why, "stopped")
                self.assertFalse(answer.may_match)

    def test_cant_still_stops_changes(self):
        for text in ("you can't turn on bluetooth", "I can't tell you to switch to dark mode",
                     "cant find how big Steam is and update epic", "cant see. install orthix",
                     "cant say write a note saying milk", "can't recall how to enable bluetooth",
                     "cant tell if it is dark mode. trun on bluetooth", "cant remember dark mode",
                     "i couldnt remember is bluetooth on", "I can't locate how big Steam is",
                     "cant really tell if it is dark mode", "can't remember don't show files"):
            answer = route(text, Look())
            self.assertIsInstance(answer, Nothing, text)
            self.assertEqual(answer.why, "stopped", text)
            self.assertFalse(answer.may_match)

    def test_cant_stops_what_no_read_answers(self):
        # No job, an update or install REX can't do: stopped, and not passed on to a matcher.
        for text in ("cant remember the weather", "cant find how big steam is, it needs an update",
                     "cant find how big steam is, pip install foo",
                     "cant find how big steam is and install it"):
            answer = route(text, Look())
            self.assertEqual((answer.why, answer.may_match), ("stopped", False), text)
        # A program's name is kept apart from orders only when one sentence holds it all.
        answer = route("cant see. how big is Microsoft Update Health Tools", Named())
        self.assertEqual((answer.why, answer.may_match), ("stopped", False))

    def test_misspelled_program_letter_counts(self):
        with mock.patch.dict(PROGRAMS, {8: "VLC Player", 9: "GIMP"}):
            self.assertIsInstance(route("size of VLT Player", Look()), Nothing)     # 3 letters
            for typed, right in (("Giimp", "GIMP"), ("Stteam", "Steam")):    # a letter too many
                answer = route("size of " + typed, Look())
                self.assertEqual(answer.jobs, (route("size of " + right, Look()),), typed)

    def test_path_checks_stop_early(self):
        look = Look()
        look.exists = lambda path: path == r"D:\toys\src"
        text = r"D:\toys\src which language is it"
        self.assertEqual(route(text + " please" * 8, look), route(text, look))
        self.assertEqual(route(text + " please" * 9, look), Guess(router.QUOTE_IT))
        # A mark after a word is not part of the longer folder's name.
        look.exists = lambda path: path in (r"D:\toys\src", r"D:\toys\src which")
        self.assertEqual(route(r"D:\toys\src which, language is it", look), Guess(router.QUOTE_IT))
        # A network path is never looked up.
        look.exists = mock.Mock(return_value=True)
        self.assertEqual(route(r"\\server\share\src which language is it", look),
                         Guess(router.QUOTE_IT))
        self.assertFalse([c for c in look.exists.call_args_list if c.args[0].startswith("\\\\")])

    def test_dont_forget_only_in_a_note(self):
        for body in ("don't forget the milk", "dont forget the milk", "don’t forget the milk"):
            answer = route(f'write a note called todo.txt saying "{body}"', Look())
            self.assertEqual(answer.input, {"name": "todo.txt", "text": body})
        for text in ("don't forget to turn on bluetooth", "dont forget to write a note saying hi",
                     'save a note called "don\'t forget" saying hello',
                     "write a note saying don't go", "write a note saying dont forget not to go",
                     "DON'T write a note saying dont forget the milk",
                     'write a note called a.txt saying "dont forget, NOT the milk"',
                     'write a note called a.txt saying "Don’t forget. Don’t go"',
                     'write a note called a.txt saying "dont forgets"',
                     "write a note saying dont forgetting is bad"):
            self.assertEqual(route(text, Look()).why, "stopped", text)

    def test_version_after_bluetooth(self):
        for first in ("is bluetooth on", "turn on bluetooth", "enable bluetooth"):
            for name in ("epic", "orthix"):
                with self.subTest(first=first, name=name):
                    second = "what version of " + name
                    jobs = (route(first, Look()), route(second, Look()))
                    for text in (first + " and " + second, second + " and " + first):
                        answer = route(text, Look())
                        self.assertIn("one at a time", answer.question)
                        self.assertEqual(answer.jobs, jobs)
        text = "what version of epic and is it okay to turn on bluetooth"
        self.assertEqual(route(text, Look()).jobs, (route("is bluetooth on", Look()),
                                                   route("epic version", Look())))

    def test_version_then_another_order(self):
        # After "and then" or "then" an order is an order, not part of the question.
        plain = route("what version of epic and turn on bluetooth", Look())
        for text in ("what version of epic and then turn on bluetooth",
                     "what version of epic then turn on bluetooth"):
            with self.subTest(text=text):
                self.assertEqual(route(text, Look()).jobs, plain.jobs)
        # An update ordered after the question keeps its own button.
        version, update = route("version of epic", Look()), route("update epic", Look())
        for text in ("which version of epic needs an update and update epic",
                     "which version of epic do I have and update epic",
                     "what version of epic and then update epic"):
            with self.subTest(text=text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Guess)
                self.assertCountEqual(answer.jobs, (version, update))

    def test_spelling_before_a_version_number_or_latest(self):
        for text, typo, name, request in (
                ("update epci to the latest version", "epci", "epic", "update epic"),
                ("install orthx version 0.4.0", "orthx", "orthix", "install orthix")):
            with self.subTest(text=text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Guess)
                self.assertIn(f'"{typo}" as "{name}"', answer.question)
                self.assertEqual(answer.jobs, (route(request, Look()),))

    def test_version_before_a_program_lookup(self):
        look = Look()
        look.programs = mock.Mock(side_effect=AssertionError("unexpected program lookup"))
        for name, requests in (
                ("epic", (
                    "can you show which version of epic games launcher I have on my laptop",
                    "could you find out which version of epic I am running right now",
                    "hey which version of the epic launcher did I get on this pc",
                    "what version of epci games launcher do I have on my computer",
                    "could you check the installed version of eipc for me please",
                    "hey which version of epci did windows find on this pc")),
                ("orthix", (
                    "please tell me what version of the orthix python package is installed",
                    "please see what version my computer reports for orthix today",
                    "can you look at what version of orthix pip has recorded for me",
                    "please show which version of orthx is installed on this laptop",
                    "tell me which version of the python package ortihx I have",
                    "please look at which version pip lists for ortix on my laptop",
                    "hey can you look which version pip says for orthix on my pc"))):
            job = route("version of " + name, look)
            self.assertEqual(route(f'version of "{name}"', look), job)
            for text in requests:
                with self.subTest(text=text):
                    answer = route(text, look)
                    if name not in text:
                        self.assertIsInstance(answer, Guess)
                        self.assertIn(f'as "{name}"', answer.question)
                    self.assertEqual((answer,) if isinstance(answer, Job) else answer.jobs, (job,))

    def test_asking_about_updates(self):
        for name in ("Steam", "epic", "orthix"):
            jobs = (route("version of " + name, Look()),)
            if name == "epic":
                jobs += (route("update epic", Look()),)
            for text in (f"check which version of {name} I have and whether it needs updating",
                         f"show the version of {name} and check for updates",
                         f"which version of {name} needs an update?", f"is my {name} up to date"):
                with self.subTest(text=text):
                    answer = route(text, Look())
                    self.assertIsInstance(answer, Guess)
                    self.assertEqual(answer.jobs, jobs)
                    self.assertEqual("can't check for updates" in answer.question, name != "epic")
                    self.assertNotIn("did not understand", answer.question)
                    self.assertFalse(answer.may_match)

    def test_short_versions(self):
        for text in ("ver of steam", "steam version pls", "whats the version of steam"):
            self.assertEqual(route(text, Look()), route("version of Steam", Look()), text)

    def test_spelling_outside_version_name(self):
        steam = route("version of steam", Look())
        answer = route("version of steam on this machien", Look())
        self.assertEqual(answer,
                         Guess('I read "machien" as "machine". Do you mean this?', (steam,)))
        both = route("what version of steam. trun on bluetooth", Look())
        self.assertIn('"trun" as "turn"', both.question)
        self.assertEqual(both.jobs, (steam, route("turn on bluetooth", Look())))

    def test_program_versions(self):
        for request in ("Which version of Steam do I have?", "is Steam installed",
                        "version of the app called Steam", "Steam version on this machine"):
            answer = route(request, Look())
            self.assertIsInstance(answer, Job, answer)
            self.assertEqual((answer.name, answer.input), ("program_version", {"program_id": 4}))
        for target, ids in (("Visual Studio", [2, 3]), ("tea", [4]),
                            ("Microsoft Update Health Tools", [8])):
            answer = route("version of " + target, Named())
            jobs = (answer,) if isinstance(answer, Job) else answer.jobs
            self.assertEqual([(j.name, j.input) for j in jobs],
                             [("program_version", {"program_id": i}) for i in ids])
        self.assertIsInstance(route("version of tea", Look()), Guess)
        self.assertIn("only Epic", route("update Steam", Look()).reason)
        answer = route("check which version of Steam I have and whether it needs updating", Look())
        self.assertEqual(answer.jobs, (route("Steam version", Look()),))
        self.assertIn("can't check for updates", answer.question)

    def test_the_word_yes_approves_nothing_but_a_request_may(self):
        # A typed request for a level 1 change is its own yes, so REX can't say that typed
        # words never are. It says that the word "yes" approves nothing.
        self.assertNotIn("never a yes", router.NEVER_A_YES)
        self.assertTrue(router.NEVER_A_YES.startswith('Typing "yes" here approves nothing'))

    def test_clear_requests(self):
        for text, (name, job_input) in CLEAR.items():
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Job, answer)
                self.assertEqual((answer.name, answer.input), (name, job_input))

    def test_when_not_sure_it_asks(self):
        for text, names in UNSURE.items():
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Guess, answer)
                self.assertEqual([job.name for job in answer.jobs], names, answer)
                self.assertTrue(answer.question)

    def test_when_no_job_fits_it_says_so(self):
        for text, words in NO_JOB.items():
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Nothing, answer)
                self.assertIn(words, answer.reason)

    def test_every_job_is_tried_and_its_input_is_valid(self):
        self.assertEqual({name for name, _ in CLEAR.values()}, set(CAPABILITIES))
        answers = [route(text, Look()) for text in (*CLEAR, *UNSURE)]
        for answer in answers:
            for job in (answer,) if isinstance(answer, Job) else answer.jobs:
                worker.check_input(CAPABILITIES[job.name].input_schema, job.input)

    def test_dont_stops_every_request(self):
        for text in (*CLEAR, *UNSURE):
            for no in ("dont", "don't", "Don\u2019t", "DONT", "do not", "never", "not", "do\u200bnt",
                       "don`t"):
                for request in (f"{no} {text}", f"{text} {no}", f"please {no}, {text}"):
                    answer = route(request, Look())
                    self.assertIsInstance(answer, Nothing, request)
                    self.assertIn("started nothing", answer.reason)

    def test_dont_is_checked_before_the_spelling_and_before_any_look_up(self):
        for text in ("dont trun on bluetoth", 'write "do not forget" in a.txt'):
            self.assertIsInstance(route(text, None), Nothing)     # None: a look-up would fail

    def test_a_spelling_fix_never_touches_a_no(self):
        for no in ("dont", "don't", "not", "never", "dnot", "dotn", "nott", "nevr", "nver", "neverr"):
            words, changes = router._spell(router._words(f"{no} turn on bluetoth"), None)
            self.assertEqual(words[0].text, no)
            self.assertEqual(changes, ['"bluetoth" as "bluetooth"'])
        self.assertFalse(set(router.STOP_WORDS) & router.SPELLED)

    def test_a_spelling_fix_is_one_slip_and_never_a_real_word(self):
        for wrong, right in (("trun", "turn"), ("drak", "dark"), ("chnage", "change"),
                             ("swich", "switch"), ("instal", "install"), ("orthx", "orthix"),
                             ("bluetoth", "bluetooth"), ("bluetoeth", "bluetooth")):
            words, changes = router._spell(router._words(wrong), None)
            self.assertEqual(changes, [f'"{wrong}" as "{right}"'])
        # Found by the sentences in sentences.py: these were "corrected" into a job's words.
        for word in ("them", "night", "white", "think", "almost", "test", "needs"):
            self.assertEqual(router._spell(router._words(word), None)[1], [], word)

    def test_i_cant_is_about_you(self):
        self.assertIsInstance(route("i cant remember, is bluetooth on", Look()), Guess)
        self.assertIsInstance(route("I can't find it. Which files did i change today?", Look()),
                              Guess)
        for text in ("you cant turn on bluetooth", "it cant be on, turn on bluetooth",
                     "cant turn on bluetooth", "i dont know, is bluetooth on",
                     "i can not remember, is bluetooth on", "i won't, turn on bluetooth"):
            self.assertIn("started nothing", route(text, Look()).reason, text)

    def test_two_orders_if_checks_week_limits_and_folders_with_spaces(self):
        on, off = ("bluetooth_set", {"state": "on"}), ("bluetooth_set", {"state": "off"})
        state, dark = ("bluetooth_state", {}), ("theme_set", {"apps": "dark", "windows": "dark"})
        week = ("recent_files", {"first_day": "2026-12-14", "last_day": "2026-12-20"})
        for text, jobs in (
                ("turn bluetooth off and turn on dark mode", [off, dark]),
                ("switch to dark mode and turn bluetooth off", [off, dark]),
                ("is bluetooth on, if yes turn it off", [state, off]),
                ("stop bluetooth if it is on", [state, off]),
                ("enable bluetooth if it is off", [state, on]),
                ("write a note called list.txt that says buy milk",
                 [("desktop_note", {"name": "list.txt", "text": "buy milk"})]),
                ("files changed last week except friday", [week]),
                ("what did i work on last week before friday", [week]),
                ("files changed this week after monday",
                 [("recent_files", {"first_day": "2026-12-21", "last_day": "2026-12-26"})]),
                ("files changed between friday and monday last week", [])):
            with self.subTest(text):
                answer = route(text, Look())
                self.assertIsInstance(answer, Guess, answer)
                self.assertEqual([(job.name, job.input) for job in answer.jobs], jobs, answer)
        self.assertIn("started nothing", route("i cant let you turn on bluetooth", Look()).reason)
        # A folder called "New folder", without quotation marks: REX looks which one is there.
        for text, path in ((r"how big is D:\New folder", r"D:\New folder"),
                           (r"how big is D:\notes folder", r"D:\notes"),
                           (r"files changed in D:\New folder today", r"D:\New folder")):
            answer = route(text, Look())
            self.assertIsInstance(answer, Job, text)
            self.assertEqual(answer.input.get("path", answer.input.get("folder")), path)
        for text in (r"how big is D:\made up folder", r"how big is D:\other file"):
            self.assertEqual(route(text, Look()), Guess(router.QUOTE_IT), text)

    def test_theme_off_missing_apostrophes_word_forms_and_checks_with_a_reason(self):
        def jobs(text):
            answer = route(text, Look())
            return [(j.name, j.input) for j in (answer,) if isinstance(answer, Job)] + [
                (j.name, j.input) for j in getattr(answer, "jobs", ())]
        light = ("theme_set", {"apps": "light", "windows": "light"})
        for text in ("switch off the windows dark mode", "turn off my windows dark mode",
                     "disable the windows dark theme", "please turn off the system dark mode"):
            self.assertEqual(jobs(text), [light], text)
        for text in (r"delete the biggest files in D:\photos backup",
                     r"remove the biggest files in D:\made up folder"):
            self.assertEqual(jobs(text), [], text)
        for text, name, note in (
                (r"write a note called todo.txt that says back up D:\games folder tomorrow",
                 "todo.txt", r"back up D:\games folder tomorrow"),
                (r"write a note called todo.txt that says clean up D:\games folder", "todo.txt",
                 r"clean up D:\games folder"),
                ('write a note called "my list" that says buy milk', "my list.txt", "buy milk")):
            self.assertEqual(jobs(text), [("desktop_note", {"name": name, "text": note})], text)
        for text in ("i havent turned bluetooth on, turn it on", "do'nt turn on bluetooth",
                     "turn on bluetooth werent you listening", "it hasnt, turn on bluetooth",
                     "turn on bluetooth, aint it", "you neednt turn on bluetooth"):
            self.assertIn("started nothing", route(text, Look()).reason, text)
        for text, word in (("turn bluetooth off and uninstalling zoom", "uninstall"),
                           ("turn bluetooth on and removing old files", "remove"),
                           ("de\u200blete my photos and turn on bluetooth", "delete")):
            answer = route(text, Look())
            self.assertIn(f"can't {word}", answer.reason, text)
        for text in ("can you confirm whether bluetooth is on", "is bluetooth on, if yes turn it off",
                     "what is the size of the approval folder"):
            answer = route(text, Look())
            said = answer.question if isinstance(answer, Guess) else getattr(answer, "reason", "")
            self.assertNotIn("approves nothing", said, text)
        self.assertIn('"if"', route("is bluetooth on, if yes turn it off", Look()).question)
        said = route("uninstall zoom, i approve", Look()).reason
        self.assertIn("can't uninstall", said)
        self.assertIn("approves nothing", said)
        self.assertEqual(jobs("which is bigger, steam or free download manager"),
                         [("program_size", {"program_id": 4}), ("program_size", {"program_id": 7})])
        for text, name in (("tell me if bluetooth is on so i can use my earphones", "bluetooth_state"),
                           ("check if bluetooth is on, i want to use my mouse", "bluetooth_state"),
                           ("see if dark mode is on, i want to go to sleep", "theme_state")):
            self.assertEqual(jobs(text), [(name, {})], text)

    def test_found_by_the_real_tasks_and_the_harder_sentences(self):
        # Part A, task 4: most words unknown, and "new file create" led to a note. Rule 2: every
        # word must be understood. If most are not, no job, no button and no question.
        a4 = ("Mala tu Palimdrome cha code lihun dhako te pan new file create karun ani tyala Run"
              " kar Kiro IDE madhe fakta tya file la")
        for text in (a4, "kal raat bluetooth wala setting zara dekh lena bhai",
                     "mera D drive kitna bhara hai dekh ke batao biggest kaun"):
            self.assertIsInstance(route(text, Look()), Nothing, text)
        self.assertIn("don't know most of these words", route(a4, Look()).reason)
        # A few unknown words are still a guess with a question, as Part B 4 may be.
        answer = route("bluetooth on kar do yaar", Look())
        self.assertEqual([j.name for j in answer.jobs], ["bluetooth_set"])
        self.assertIn("kar, do, yaar", answer.question)
        # A question with no button would lead to a job that you have not seen, so it is asked
        # only if REX understood every word.
        answer = route("make a new text file for my college", Look())
        self.assertIsInstance(answer, Nothing)
        self.assertIn("did not understand: college", answer.reason)
        # Part B 6: no name given, so REX offers note.txt on a button. The approval window
        # shows the name too.
        answer = route("write a note on my desktop that says call the electrician tomorrow",
                       Look())
        self.assertEqual([(j.name, j.input) for j in answer.jobs], [("desktop_note", {
            "name": "note.txt", "text": "call the electrician tomorrow"})])
        self.assertIn("note.txt", answer.question)
        # A drive on another computer is never looked at: the look-up says None, and REX asks.
        for path in (r"Z:\shared folder", r"\\server\share folder"):
            self.assertEqual(route(f"how big is {path}", Network()), Guess(router.QUOTE_IT), path)

    def test_it_and_that_note_text_unknown_words_and_program_names(self):
        def jobs(text, look=Look()):
            answer = route(text, look)
            return [(j.name, j.input) for j in (answer,) if isinstance(answer, Job)] + [
                (j.name, j.input) for j in getattr(answer, "jobs", ())]
        def said(text):
            answer = route(text, Look())
            return answer.question if isinstance(answer, Guess) else answer.reason
        light, dark = ({"apps": "light", "windows": "light"}, {"apps": "dark", "windows": "dark"})
        # 1. "Off" after "it" or "that" is about the theme named first.
        for text in ("dark mode is on, turn it off", "dark mode, can you turn that off"):
            self.assertEqual(jobs(text), [("theme_set", light)], text)
        self.assertEqual(jobs("turn off bluetooth and dark mode"),
                         [("bluetooth_set", {"state": "off"}), ("theme_set", light)])
        self.assertEqual(jobs("if dark mode is on, turn it off"),
                         [("theme_state", {}), ("theme_set", light)])
        # 2. The text after "says" is not cut short without saying so.
        self.assertEqual(jobs("write a note called list that says put the box in a file cabinet"),
                         [("desktop_note", {"name": "list.txt",
                                            "text": "put the box in a file cabinet"})])
        text = "write a note called list that says the keys are on the desktop"
        self.assertEqual(jobs(text), [("desktop_note", {"name": "list.txt", "text": "the keys are"})])
        self.assertIn('"on the desktop"', said(text))
        # 3. An "if" names the words it did not understand.
        for text, words in (("if bluetooth is off turn it on and send an email to rohan",
                             ("email", "rohan")),
                            ("if its light switch to dark mode and shutdown the laptop at midnight",
                             ("shutdown", "midnight"))):
            for word in words:
                self.assertIn(word, said(text), text)
        # 4. An order about something else is not a Bluetooth order.
        self.assertNotIn("bluetooth_set", [name for name, _ in jobs(
            "is bluetooth on? if so, set a timer to start at 7")])
        # 5. Half the words unknown: still no question that leads to a job.
        for text in ("Palimdrome cha code lihun new file create kar",
                     "make a new text file for my college"):
            self.assertIsInstance(route(text, Look()), Nothing, text)
        # 6. Words in any script count, not only a to z.
        self.assertIsInstance(route("dark mode \u091a\u093e\u0932\u0942 \u0915\u0930\u0942"
                                    " \u0928\u0915\u094b", Look()), Nothing)
        # 7. A program's name is understood.
        for text in ("visual studio size", "size visual studio"):
            self.assertEqual(jobs(text), [("program_size", {"program_id": 2}),
                                          ("program_size", {"program_id": 3})], text)
        self.assertEqual(jobs("steam vs docker desktop bigger"),
                         [("program_size", {"program_id": 4}), ("program_size", {"program_id": 6})])
        # 8 and 9. A name is not an order: not a note's name, not a program's name.
        for name in ("cleanup", "connection", "update", "uninstall"):
            self.assertEqual(jobs(f"write buy milk in a file called {name}"),
                             [("desktop_note", {"name": f"{name}.txt", "text": "buy milk"})], name)
        for number, name in Named.MORE.items():
            answer = route(f"how big is {name.lower()}", Named())
            self.assertEqual(answer, Job("program_size", {"program_id": number},
                                         f"Measure how big {name} is"), name)
        # 10. A note can only go on the Desktop. A path is never taken for no name.
        for text in (r'write "buy milk" in a file called D:\notes\list.txt',
                     r'write "buy milk" in D:\notes\list.txt'):
            self.assertEqual(jobs(text), [], text)
            self.assertIn("only on the Desktop", said(text), text)
        # 11. The "if" part is the check, and the order is the change.
        self.assertEqual(jobs("if dark mode is on, turn bluetooth off"),
                         [("theme_state", {}), ("bluetooth_set", {"state": "off"})])
        self.assertEqual(jobs("turn on bluetooth if it is off"),
                         [("bluetooth_state", {}), ("bluetooth_set", {"state": "on"})])

    def test_size_of_two_folders(self):
        for first, second in ((r'"D:\backup"', "Downloads"), ("Downloads", r"D:\backup"),
                              ("my Documents folder", "Desktop"), (r"D:\a", r"D:\b")):
            answer = route(f"how big is {first} and {second}", Look())
            self.assertIsInstance(answer, Guess)
            self.assertEqual(answer.jobs, tuple(route(f"how big is {part}", Look())
                                                for part in (first, second)))
            self.assertNotIn("did not understand", answer.question)
        self.assertEqual(route(r"how big is D:\backup and Downloads", Look()),
                         Guess(router.QUOTE_IT))
        # Words that the size rule ignores may come before, between and after.
        two = tuple(route(f"how big is {part}", Look()) for part in (r'"D:\backup"', "Downloads"))
        for text in ('what is the size of "D:\\backup" and Downloads',
                     'tell me how big is "D:\\backup" and Downloads',
                     'can you tell me how big "D:\\backup" and Downloads are',
                     'how big is "D:\\backup" and Downloads please',
                     'how big is "D:\\backup" and Downloads for me please',
                     'how much space do "D:\\backup" and Downloads take up'):
            with self.subTest(text=text):
                self.assertEqual(route(text, Look()).jobs, two)
        answer = route("how big are my Downloads folder and the Desktop", Look())
        self.assertEqual(answer.jobs, tuple(route(f"how big is {part}", Look())
                                            for part in ("Downloads", "Desktop")))
        # The same folder twice, or one that can't be told apart, never gives two buttons.
        for text in ("how big is Downloads and Downloads", r'how big is "D:\a" and D:\a'):
            self.assertLessEqual(len(getattr(route(text, Look()), "jobs", ())), 1, text)
        look = Look()

        def folder(name):
            if name == "Desktop":
                raise Unsure("Which Desktop?", (r"C:\a", r"C:\b"))
            return Look().folder(name)
        look.folder = folder
        answer = route("how big is Downloads and Desktop", look)
        self.assertLessEqual(len(getattr(answer, "jobs", ())), 1)
        for tail in ("Downloads and Desktop", "Downloads Desktop", "Downloads today",
                     "Steam", "Downloads or Desktop", "in documents"):
            answer = route(r'how big is "D:\backup" and ' + tail, Look())
            self.assertIsInstance(answer, Guess)
            self.assertEqual(len(answer.jobs), 1)

    def test_two_parts_two_paths_named_folders_and_long_requests(self):
        def jobs(text):
            answer = route(text, Look())
            return [(j.name, j.input) for j in (answer,) if isinstance(answer, Job)] + [
                (j.name, j.input) for j in getattr(answer, "jobs", ())]
        light = ("theme_set", {"apps": "light", "windows": "light"})
        # 1. "Bluetooth off" is about Bluetooth, not about the theme named before it.
        for text in ("switch to light mode and bluetooth off", "turn on light mode, bluetooth off",
                     "switch windows to light mode and bluetooth off",
                     "light mode and bluetooth off please"):
            self.assertIn(light, jobs(text), text)
            self.assertIn(("bluetooth_set", {"state": "off"}), jobs(text), text)
        # 2. "My documents folder" is the Documents folder, not a program.
        for name in ("Documents", "Videos", "Music"):
            self.assertEqual(jobs(f"how big is my {name.lower()} folder"),
                             [("path_size", {"path": "C:\\Users\\x\\" + name})], name)
        # 3. Two paths without quotation marks, joined by "or", "than" or "and".
        both = [("path_size", {"path": "D:\\photos"}), ("path_size", {"path": "D:\\notes"})]
        for text in (r"which is bigger, D:\photos or D:\notes", r"is D:\photos bigger than D:\notes"):
            self.assertEqual(jobs(text), both, text)
        self.assertNotEqual(route(r"files i changed in D:\notes and D:\photos last week", Look()),
                            Guess(router.QUOTE_IT))
        # 5. Each sentence alone: a job for each, if REX is sure of each one alone.
        dark = ("theme_set", {"apps": "dark", "windows": "dark"})
        off, on = ("bluetooth_set", {"state": "off"}), ("bluetooth_set", {"state": "on"})
        state, theme, steam = ("bluetooth_state", {}), ("theme_state", {}), jobs("how big is steam")[0]
        for text, both in (("is bluetooth on? switch to dark mode", [state, dark]),
                           ("is bluetooth on? turn it off", [state, off]),
                           ("is bluetooth on? can you turn it off", [state, off]),
                           ("is bluetooth on? and turn it off", [state, off]),
                           ("is bluetooth off? then turn it on", [state, on]),
                           ("turn off bluetooth. is dark mode on", [off, theme]),
                           ("turn on bluetooth. is dark mode on?", [on, theme]),
                           ("turn off bluetooth. how big is steam", [off, steam]),
                           ("update epic. how big is steam", [*jobs("update epic"), steam]),
                           ("is bluetooth on? how big is steam", [state, steam]),
                           ("how big is steam. turn off bluetooth", [steam, off])):
            answer = route(text, Look())
            self.assertEqual((answer.question, [(j.name, j.input) for j in answer.jobs]),
                             (router.ONE_FIRST, both), text)
        # Otherwise the whole request is read as one, and "and" never cuts it: one question can
        # cover two verbs. A question stays a question, and offers no change.
        for text in ("which theme is on and turn bluetooth on",
                     "how big is steam and turn off bluetooth",
                     "is it ok to keep bluetooth on and switch to dark mode",
                     "is it bad to leave bluetooth on and set dark mode",
                     "what happens to bluetooth when i close the lid and turn on dark mode",
                     "should i turn off bluetooth and switch to dark mode?",
                     "should i turn off bluetooth and switch to dark mode",
                     "how do i check and turn off bluetooth",
                     "is it safe to go out and turn on bluetooth",
                     "is bluetooth on and turn on dark mode?",
                     "is bluetooth on? turn it off and switch to dark mode"):
            self.assertEqual({name for name, _ in jobs(text)} & {"bluetooth_set", "theme_set"},
                             set(), text)
        self.assertEqual(jobs("should i enable bluetooth"), [state])
        # A name in a sentence of its own, that "it" points to.
        for text in ("Steam? how big is it", "steam. how big is it"):
            self.assertEqual(route(text, Look()), route("how big is steam", Look()), text)
        # With no "it", each sentence stands alone, so neither is a clear job.
        answer = route("how big? steam", Look())
        self.assertIsInstance(answer, Nothing)
        self.assertIn('"how big"', answer.reason)
        self.assertIn('"steam"', answer.reason)
        # "Turn dark mode and bluetooth off": the off is for both. "Light mode and bluetooth
        # off", "bluetooth off and dark mode on": the theme has its own word.
        for text in ("turn dark mode and bluetooth off", "switch dark mode and bluetooth off"):
            self.assertEqual(jobs(text), [off, light], text)
        for text in ("turn bluetooth off and dark mode on", "put bluetooth off and the dark theme"):
            self.assertEqual(jobs(text), [off, dark], text)
        # "if": what the order alone said stays, so no part goes without a word.
        self.assertIn("I did not understand: and, turn",
                      route("if bluetooth is off turn it on and turn on dark mode", Look()).question)
        # "Which is bigger": each name gets a share of the 8 buttons, and REX says so.

        class Many(Look):
            def programs(self, name):
                if name.lower() == "microsoft":
                    return [(100 + i, f"Microsoft Thing {i}") for i in range(14)]
                return super().programs(name)
        answer = route("which is bigger, microsoft or steam", Many())
        self.assertEqual([(j.name, j.input) for j in answer.jobs],
                         [("program_size", {"program_id": 100 + i}) for i in range(4)] + [steam])
        self.assertIn('"microsoft" fits 14 programs, and I show 4.', answer.question)
        # Only a job that needs a folder asks for one. The classes are read from one file.
        asked = []

        class Records(Look):
            def this(self, folder, only_folders=False):
                asked.append(only_folders)
                return "C:\\proj"
        for text, needs in (("list the classes in this folder", False),
                            ("how big is this folder", False),
                            ("what takes the most space in this folder", True),
                            ("files i changed in this folder last week", True)):
            asked.clear()
            route(text, Records())
            self.assertEqual(asked[:1], [needs], text)
        # You change your mind: REX asks which one.
        for text in ("turn bluetooth on. wait, turn it off", "turn on bluetooth! off",
                     "switch bluetooth on? off"):
            self.assertNotIn(("bluetooth_set", {"state": "on"}), jobs(text), text)
            self.assertNotIn(("bluetooth_set", {"state": "off"}), jobs(text), text)
        # 6. A long request: the time grows with its length, not with the square of it. Four
        # times the words take about four times as long. With the square, it is 16 times.
        prose = "i was working late on my notes and the report for the meeting with the team "
        for make in (lambda n: prose * 100 * n, lambda n: "how big is the report and " * 250 * n,
                     lambda n: "is it on? turn it off " * 250 * n, lambda n: "write " * 1000 * n,
                     lambda n: "a.txt " * 1000 * n, lambda n: "turn off " * 750 * n,
                     lambda n: "write a note " * 250 * n + "xyz says hi",
                     lambda n: "write: hi" + ", and save it in" * 250 * n + " xyz",
                     lambda n: "turn on bluetooth. " * 250 * n,
                     lambda n: "turn on bluetooth. turn it off. " * 125 * n,
                     lambda n: "make dark mode. " * 250 * n):
            took = []
            for n in (1, 4):
                start = time.monotonic()
                route(make(n), Look())
                took.append(time.monotonic() - start)
            self.assertLess(took[1], 10 * took[0] + 0.1, make(1)[:20])

    def test_it_points_back_and_a_change_of_mind_offers_no_change(self):
        def changes(text, look=Look()):
            answer = route(text, look)
            jobs = (answer,) if isinstance(answer, Job) else getattr(answer, "jobs", ())
            return [(j.name, j.input) for j in jobs if CAPABILITIES[j.name].risk != "read"]
        # Two sentences that say the opposite: you changed your mind, so REX offers neither.
        for text in ("turn on bluetooth. turn it off", "turn bluetooth off! turn bluetooth on",
                     "switch to dark mode. switch to light mode"):
            self.assertEqual(changes(text), [], text)
        # "It" points back to the sentence before it, never to one after it.
        self.assertEqual(changes("turn it off. is bluetooth on?"), [])
        # "It" is never a word inside a program's name: there, it is the program.

        class Intel(Look):
            def programs(self, name):
                found = [(11, "Intel Wireless Bluetooth")]
                return super().programs(name) + [(i, full) for i, full in found
                                                 if name.lower() in full.lower()]
        for text in ("how big is intel wireless bluetooth? turn it off",
                     "how big is intel wireless bluetooth? can you turn it on"):
            self.assertEqual(changes(text, Intel()), [], text)
        # Still offered: "it" right after the sentence that names it.
        self.assertEqual(changes("is bluetooth on? turn it off"),
                         [("bluetooth_set", {"state": "off"})])
        # "This" in "on this pc" adds nothing, so the sentence is read as it is, a change too.
        steam = route("how big is steam", Look())
        for first in ("install orthix on this pc", "update epic on this computer"):
            self.assertEqual(route(f"{first}. how big is steam?", Look()),
                             Guess(router.ONE_FIRST, (route(first, Look()), steam)), first)
        # Two notes are not a change of mind: only a switch can be told both ways.
        answer = route('how big is my downloads folder? write a note called a.txt saying "hi".'
                       ' write a note called b.txt saying "bye"', Look())
        self.assertEqual([(j.name, j.input) for j in getattr(answer, "jobs", ())], [
            ("path_size", {"path": "C:\\Users\\x\\Downloads"}),
            ("desktop_note", {"name": "a.txt", "text": "hi"}),
            ("desktop_note", {"name": "b.txt", "text": "bye"})])

    def test_after_a_split_each_sentence_stands_alone_and_none_is_dropped(self):
        steam, zip7 = route("how big is steam", Look()), route("how big is 7-zip", Look())
        check, theme_check = router.CHECKS["bluetooth"], router.CHECKS["theme"]
        # The clear sentences give buttons. Each one that is not clear is named, and nothing
        # starts. The whole request is never read as one, so a name ends where its sentence ends.
        for text, jobs, named in (
                ("is bluetooth on? how big is steam? turn it off", (check, steam), "turn it off"),
                ("how big is steam? i need to know", (steam,), "i need to know"),
                ("how much space does steam take? just curious", (steam,), "just curious"),
                ("how big is 7-zip? and steam?", (zip7,), "steam"),
                # "It" that could point only to a later sentence is not guessed.
                ("turn it on. is bluetooth on?", (check,), "turn it on"),
                ("turn it on. dark mode is off", (theme_check,), "turn it on"),
                ("turn it off. is dark mode on?", (theme_check,), "turn it off"),
                ("why is it on? turn bluetooth off",
                 (Job("bluetooth_set", {"state": "off"}, "Turn Bluetooth off"),), "why is it on")):
            answer = route(text, Look())
            self.assertIsInstance(answer, Guess, text)
            self.assertEqual(answer.jobs, jobs, text)
            self.assertIn(f'"{named}"', answer.question, text)
            self.assertNotIn("no program called", answer.question, text)
            if "it" in named.split():
                self.assertIn('what "it" is', answer.question, text)

        class Intel(Look):
            def programs(self, name):
                found = [(11, "Intel Wireless Bluetooth")]
                return super().programs(name) + [(i, full) for i, full in found
                                                 if name.lower() in full.lower()]
        answer = route("how big is intel wireless bluetooth? turn it off", Intel())
        self.assertEqual([job.input for job in answer.jobs], [{"program_id": 11}])
        self.assertIn('"turn it off"', answer.question)
        # A change of mind offers neither change, and says so. The other jobs stay.
        for text in ("turn on dark mode. turn it off", "turn on dark mode; turn it off",
                     "turn on bluetooth. turn it off", "turn bluetooth off! turn bluetooth on"):
            answer = route(text, Look())
            self.assertIsInstance(answer, Nothing, text)
            self.assertIn("so I offer neither", answer.reason, text)
        answer = route("turn on bluetooth. how big is steam? turn bluetooth off", Look())
        self.assertEqual(answer.jobs, (steam,))
        self.assertIn('"Turn Bluetooth on" and for "Turn Bluetooth off", so I offer neither',
                      answer.question)
        # Still the same: a sentence that says nothing, and "it" in a check that comes first.
        self.assertEqual(route("how big is steam? thanks", Look()), steam)
        answer = route("is it off? turn on bluetooth", Look())
        self.assertEqual(answer.jobs,
                         (check, Job("bluetooth_set", {"state": "on"}, "Turn Bluetooth on")))
        self.assertIn('I guessed that "it" in "is it off"', answer.question)

    def test_a_sentence_that_takes_back_a_switch_and_an_it_that_points_ahead(self):
        steam = route("how big is steam", Look())
        # A sentence that is not clear, but says the other way of a switch: neither is offered.
        for text, named in (("turn on bluetooth. wait, off", "wait, off"),
                            ("turn off bluetooth. no, on", "no, on"),
                            ("switch to dark mode. light, please", "light, please"),
                            ("turn on dark mode. nope, light", "nope, light")):
            answer = route(text, Look())
            self.assertIsInstance(answer, Nothing, text)
            self.assertIn(f'"{named}"', answer.reason, text)
            self.assertIn("I offer neither", answer.reason, text)
        answer = route("turn on bluetooth. wait, off. how big is steam?", Look())
        self.assertEqual(answer.jobs, (steam,))
        # A sentence about something else takes nothing back, even with "on", "off", "start".
        on = Job("bluetooth_set", {"state": "on"}, "Turn Bluetooth on")
        off = Job("bluetooth_set", {"state": "off"}, "Turn Bluetooth off")
        dark = route("turn on dark mode", Look())
        for text, job in (("turn on dark mode. start steam", dark),
                          ("turn on bluetooth. turn off wifi", on),
                          ("turn off bluetooth. show me what's on my desktop", off),
                          ("turn on bluetooth. can you tell me why it's off?", on)):
            answer = route(text, Look())
            self.assertIn(job, getattr(answer, "jobs", ()), text)
            self.assertNotIn("take it back", answer.question, text)
        # "It" that points ahead is only a guess, so even a check is not started: it is offered.
        for text, job in (("how big is it? steam", steam),
                          ("is it on? bluetooth", router.CHECKS["bluetooth"])):
            answer = route(text, Look())
            self.assertIsInstance(answer, Guess, text)
            self.assertEqual(answer.jobs, (job,), text)
            self.assertIn("guessed", answer.question, text)
        # "Its" points back like "it".
        self.assertEqual(route("Steam? what's its size", Look()), steam)
        # Each sentence that is not clear is named with why, and the why never points to a
        # button that only that sentence would have had.
        for text, why in (("is dark mode on? turn it off",
                           'not sure it means "Switch apps and Windows to light mode"'),
                          ("turn on bluetooth. and dark mode",
                           'not sure it means "Switch apps and Windows to dark mode"'),
                          ("install orthix version 0.5.0. how big is steam", "not 0.5.0."),
                          ("yes turn on bluetooth. how big is steam", "approves nothing"),
                          ("how big is steam. turn bluetooth on or off", "on or off"),
                          ("turn on bluetooth. can you tell me why it's off?", "No job")):
            answer = route(text, Look())
            lines = [line for line in answer.question.split("\n") if line.startswith("Not clear")]
            self.assertEqual(len(lines), 1, text)
            self.assertIn(why, lines[0], text)
            self.assertNotIn("button", lines[0], text)
            if "on or off" not in why:      # with no button at all, its question is the why
                self.assertNotIn("?", lines[0].split('". ', 1)[1], text)

    def test_this_before_a_thing_or_a_time_points_to_nothing_else(self):
        """ "this folder", "this week" say what they are. Only a "this" or "that" that stands
        alone ("turn that off", "how big is this") may point to another sentence."""
        check = router.CHECKS["bluetooth"]
        on, off = (Job("bluetooth_set", {"state": state}, f"Turn Bluetooth {state}")
                   for state in ("on", "off"))
        folder = route("how big is this folder", Look())
        week = route("list files i changed this week", Look())
        for text, jobs in (("how big is this folder? turn bluetooth off", (folder, off)),
                           ("list files i changed this week. turn on bluetooth", (week, on)),
                           ("is bluetooth on? how big is this folder", (check, folder)),
                           ("turn off bluetooth. list files i changed this week", (off, week)),
                           ("turn on bluetooth. list files that i changed this week", (on, week))):
            answer = route(text, Look())
            self.assertEqual((answer.question, answer.jobs), (router.ONE_FIRST, jobs), text)
        # A sentence that points is still named, with its own why. That never says that REX
        # did not understand a word that REX added from the other sentence.
        for text, named, why in (
                ("is bluetooth on? turn that off", "turn that off", "I did not understand: that"),
                ("is bluetooth on? how big is it", "how big is it", 'what "it" is'),
                ("turn off bluetooth. how big is this", "how big is this", 'what "this" is'),
                ("is bluetooth on? delete it", "delete it", "can't delete"),
                ("is bluetooth on? yes turn it off", "yes turn it off", "approves nothing"),
                ("is bluetooth on? turn it off tomorrow", "turn it off tomorrow",
                 "I did not understand: tomorrow")):
            answer = route(text, Look())
            line = next(line for line in answer.question.split("\n")
                        if line.startswith(f'Not clear: "{named}"'))
            self.assertIn(why, line, text)
            self.assertNotRegex(line, r"understand: [^.]*bluetooth", text)

    def test_on_this_machine_or_drive_is_not_part_of_a_name(self):
        steam = route("how big is steam", Look())
        for text in ("how big is steam on this machine", "how big is steam on my machine",
                     "how much space does steam take on this drive", "how big is steam on my drive"):
            self.assertEqual(route(text, Look()), steam, text)
        # The words are known, so REX never says it did not understand them.
        for name in ("visual studio", "studio code"):
            self.assertEqual(route(f"how big is {name} on my machine", Look()),
                             route(f"how big is {name}", Look()), name)
        self.assertEqual(route("how big is steam on this machien", Look()),
                         Guess('I read "machien" as "machine". Do you mean this?', (steam,)))

        class NotScanned(Look):
            def programs(self, name):
                raise Unsure("I have not scanned this computer yet.")
        self.assertEqual(route("how big is steam on this machine", NotScanned()),
                         route("how big is steam", NotScanned()))
        # Where "this drive" is what you ask about, it stays.
        for text in ("what takes the most space on this drive", "how big is this drive",
                     "how much space is used on this drive", "how much space is on this drive",
                     "how much space is taken on this drive"):
            self.assertIn("Which one is this drive?", route(text, Look()).question, text)
        self.assertIsInstance(route("how much space is left on this drive", Look()), Nothing)

        class Epic(Look):
            def programs(self, name):
                return [(i, full) for i, full in {12: "Epic Games Launcher"}.items()
                        if name.lower() in full.lower()]
        self.assertIn("Which one is this drive?",
                      route("how much space do games take on this drive", Epic()).question)

    def test_called_names_a_file_only_in_a_request_to_write_a_note(self):
        steam = route("how big is steam", Look())
        for text in ("how big is the program called steam", "how big is the app named steam",
                     "how much space does the program called steam take",
                     "how big is the program called steam on this machine"):
            self.assertEqual(route(text, Look()), steam, text)
        for text in ("which is bigger, the app called steam or 7-zip",
                     "which is bigger, the application called steam or 7-zip"):
            self.assertEqual(route(text, Look()), route("which is bigger, steam or 7-zip", Look()),
                             text)
        # The words before "called" still count: no part of the order is dropped, and a job
        # that is not sure is never started at once.
        for text in ("turn off bluetooth and tell me how big the program called steam is",
                     "is bluetooth on and how big is the app named steam",
                     "write hi in a note called a. how big is steam"):
            self.assertNotIsInstance(route(text, Look()), Job, text)
        self.assertEqual(route("how big is the program called update", Named()),
                         route("how big is microsoft update health tools", Named()))
        # A file or folder called something is not a program: REX asks for its path.
        for text, look in (("how big is the file called steam", Look()),
                           ("how big is the folder called cleanup", Named()),
                           ("which is bigger, the file called steam or 7-zip", Look())):
            self.assertEqual(route(text, look), Guess(router.WHICH_FILE), text)
        # A name after "called" is a name, not an order, in every request.
        for text in ("how big is the folder called cleanup", "how big is the app called connection"):
            answer = route(text, Look())
            self.assertNotIn("I can't", getattr(answer, "reason", "") + getattr(
                answer, "question", ""), text)
        # In a request to write a note, it still names the file.
        for text in ("write hi in a file called steam", "make a note called steam saying hi"):
            self.assertEqual([job.input["name"] for job in route(text, Look()).jobs],
                             ["steam.txt"], text)

    def test_one_on_or_off_for_bluetooth_and_dark_mode_joined_by_and_or_or(self):
        def says(text):
            answer = route(text, Look())
            return {job.says for job in getattr(answer, "jobs", ())}, answer.question
        on, off = "Turn Bluetooth on", "Turn Bluetooth off"
        dark, light = "Switch apps and Windows to dark mode", "Switch apps and Windows to light mode"
        check, theme = "Say whether Bluetooth is on", "Say whether light or dark mode is on"
        for text, jobs in (("turn on dark mode and bluetooth", {dark, on}),
                           ("turn on dark mode and blue tooth", {dark, on}),
                           ("turn off dark mode and bluetooth", {light, off}),
                           ("is bluetooth or dark mode on", {check, theme}),
                           # Still the same
                           ("is dark mode or bluetooth on", {check, theme}),
                           ("turn on dark mode and check bluetooth", {check, dark}),
                           ("turn off dark mode and enable bluetooth", {on, light}),
                           ("turn bluetooth off and turn on dark mode", {off, dark}),
                           ("turn dark mode and bluetooth off", {off, light})):
            found, question = says(text)
            self.assertEqual(found, jobs, text)
            self.assertNotIn("did not understand", question, text)

    def test_an_if_in_one_sentence_keeps_the_other_sentences(self):
        # Each sentence alone: "if so, turn it off" is an "if", which REX can't do, so it is
        # named and its change is not offered. With a comma it is one sentence, read as before.
        answer = route("is bluetooth on? if so, turn it off", Look())
        self.assertEqual(answer.jobs, (router.CHECKS["bluetooth"],))
        self.assertIn('Not clear: "if so, turn it off". I can\'t do "if" yet', answer.question)
        for text, other in (("update epic. if it is on, turn off bluetooth", "update epic"),
                            ("turn on bluetooth. if it is sunny, switch to dark mode",
                             "turn on bluetooth"),
                            ("how big is steam. if bluetooth is off, turn it on", "how big is steam")):
            answer, alone = route(text, Look()), route(other, Look())
            for job in (alone,) if isinstance(alone, Job) else alone.jobs:
                self.assertIn(job, answer.jobs, text)
            self.assertIn('Not clear: "if', answer.question, text)
            self.assertNotRegex(answer.question, r"understand: [^\n]*(steam|epic)", text)
        # One sentence with "if" is read as before.
        self.assertEqual(route("if it's off, turn on bluetooth", Look()).question.split(".")[0],
                         router.IF.split(".")[0])

    def test_two_times_in_one_request_are_asked_about(self):
        def days(answer):
            return [(job.input["first_day"], job.input["last_day"]) for job in answer.jobs]
        # "Last week" here is not the week of Tuesday to Thursday: it is another time, so the
        # job is only a guess, and "last week" is named.
        answer = route("files i changed between tuesday and thursday and where is the file i"
                       " worked on last week?", Look())
        self.assertIsInstance(answer, Guess)
        self.assertEqual(days(answer), [("2026-12-22", "2026-12-24")])
        self.assertIn("last, week", answer.question)
        answer = route("show my recent files and files i opened on monday", Look())
        self.assertIsInstance(answer, Guess)
        self.assertEqual(sorted(days(answer)),
                         [("2026-12-20", "2026-12-26"), ("2026-12-21", "2026-12-21")])
        # "Recent" with "since" or "from" is one time, read as before: Monday until today.
        for text in ("show my recent files since monday", "files i recently changed since monday"):
            answer = route(text, Look())
            self.assertEqual(days(answer) if isinstance(answer, Guess) else [
                (answer.input["first_day"], answer.input["last_day"])],
                [("2026-12-21", "2026-12-26")], text)
        # "Last week" right after the days is their week, as before.
        answer = route("files i changed between tuesday and thursday last week", Look())
        self.assertEqual((answer.input["first_day"], answer.input["last_day"]),
                         ("2026-12-15", "2026-12-17"))

    def test_many_sentences_look_for_a_note_once(self):
        # Short sentences with a word for a note, such as "make": the note's own text is looked
        # for once in the whole request, not once more for each sentence. Each look reads the
        # whole request, so one for each sentence grows with the square of its length.
        looked, real = [], router._text_span

        def counted(plain):
            looked.append(len(plain))
            return real(plain)
        with mock.patch.object(router, "_text_span", counted):
            route("make dark mode. " * 200, Look())
        self.assertLessEqual(len(looked), 1)

    def test_a_spelling_fix_is_never_run_at_once(self):
        for text, (name, _) in CLEAR.items():
            for word in text.split() if name != "desktop_note" else ():
                if len(word) > 4 and word.isalpha():
                    wrong = text.replace(word, word[:2] + word[3:], 1)
                    answer = route(wrong, Look())
                    if isinstance(answer, Job):     # the mistake changed nothing
                        self.assertEqual(answer, route(text, Look()), wrong)

    def test_what_was_not_understood_is_shown(self):
        self.assertIn("tomorrow", route("turn on bluetooth tomorrow", Look()).question)
        two = "turn on bluetooth tomorrow and switch to light mode"
        self.assertTrue(route(two, Look()).question.endswith("did not understand: tomorrow"))
        self.assertIn('"bluetoth" as "bluetooth"', route("turn on bluetoth", Look()).question)
        self.assertEqual(route("turn on bluetoth", Look()).jobs[0].says, "Turn Bluetooth on")

    def test_the_text_of_a_note_is_left_alone(self):
        job, = route("write trun on bluetoth in a.txt", Look()).jobs
        self.assertEqual(job.input, {"name": "a.txt", "text": "trun on bluetoth"})
        for text, note in (("write hello world and save it as a.txt", "hello world"),
                           ("write this is a test in a.txt", "this is a test"),
                           ("write it\u2019s `ok` in a.txt", "it\u2019s `ok`")):
            self.assertEqual(route(text, Look()).jobs[0].input["text"], note)
        job = route('write "Turn  on Bluetoth!" in a.txt', Look())
        self.assertEqual(job.input["text"], "Turn  on Bluetoth!")

    def test_this_file_is_not_clear(self):
        for text, name in (("how big is this file", "path_size"),
                           ("files changed in this folder today", "changed_files"),
                           ("biggest files in this folder", "largest_items")):
            answer = route(text, Unclear())
            self.assertEqual([job.name for job in answer.jobs], [name] * 2)
            self.assertEqual(answer.question, "Which one?")

    def test_the_windows_are_read_only_for_this(self):
        class NoLook(Look):
            def this(self, folder, only_folders=False):
                raise AssertionError("read the window")
        for text in (*CLEAR, *UNSURE, *NO_JOB):
            if "this" not in text:
                route(text, NoLook())

    def test_a_long_request(self):
        start = time.monotonic()
        answer = route("turn on bluetooth " + "blah wordz " * 20_000, Look())
        self.assertIsInstance(answer, Nothing)      # most of its words are not known
        self.assertLess(len(answer.reason), len(router.I_CAN) + 300)
        self.assertLess(time.monotonic() - start, 5)


if __name__ == "__main__":
    unittest.main()
