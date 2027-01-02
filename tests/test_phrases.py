"""Check the phrases against the real rules with made-up look-ups."""
import sys
import unittest
from pathlib import Path
from unittest.mock import patch

from bench.phrases import PHRASES, REASONS, resolve
from rex import router
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
from test_sentences import Look  # noqa: E402


TODAY = {"first_day": "2026-12-26", "last_day": "2026-12-26"}
CASES = (
    ("program_size", {"program": "Google Chrome"}, "how big is Google Chrome",
     {"program_id": 9}),
    ("path_size", {"path": r"D:\a.b"}, r"measure D:\a.b", {"path": r"D:\a.b"}),
    ("path_language", {"path": r"D:\app.py"}, r"what language is D:\app.py",
     {"path": r"D:\app.py"}),
    ("file_structure", {"path": "this file"}, "show functions in this file",
     {"path": r"C:\made up\a.py"}),
    ("recent_files", {"when": "today"}, "what did I work on today", TODAY),
    ("changed_files", {"folder": "D drive", "when": "today"}, "files changed in D drive today",
     {"folder": "D:\\", **TODAY}),
    ("largest_items", {"folder": "Downloads"}, "largest files in Downloads",
     {"folder": r"C:\Users\x\Downloads"}),
    ("desktop_note", {"name": "notes.txt", "text": "Buy two eggs"},
     'write "Buy two eggs" in notes.txt', {"name": "notes.txt", "text": "Buy two eggs"}),
    ("bluetooth_state", {}, "is bluetooth on", {}),
    ("bluetooth_set", {"state": "off"}, "disable bluetooth", {"state": "off"}),
    ("theme_state", {}, "is dark mode on", {}),
    ("theme_set", {"mode": "light"}, "switch to light mode",
     {"apps": "light", "windows": "light"}),
    ("program_version", {"program": "Epic Games Launcher"}, "Epic Games Launcher version",
     {"program": "epic"}),
    ("program_update", {"program": "Epic"}, "upgrade Epic", {"program": "epic"}),
    ("package_version", {"package": "orthix"}, "is orthix installed", {"package": "orthix"}),
    ("package_install", {"package": "orthix"}, "pip install orthix", {"package": "orthix"}),
)


class Phrases(unittest.TestCase):
    def check(self, name, spans, text, expected):
        job, reason = resolve(name, spans, text, Look())
        self.assertEqual(reason, "")
        self.assertIsInstance(job, router.Job)
        self.assertEqual((job.name, job.input), (name, expected))

    def refused(self, name, spans, text, expected=None):
        job, reason = resolve(name, spans, text, Look())
        self.assertIsNone(job)
        self.assertIn(reason, REASONS)
        if expected:
            self.assertEqual(reason, expected)

    def test_every_job_and_its_input(self):
        self.assertEqual(set(PHRASES), set(CAPABILITIES))
        self.assertEqual({case[0] for case in CASES}, set(CAPABILITIES))
        for case in CASES:
            with self.subTest(job=case[0]):
                self.check(*case)

    def test_drive_with_and_without_in(self):
        for folder in ("D drive", "in D drive"):
            with self.subTest(folder=folder):
                self.check("changed_files", {"folder": folder, "when": "today"},
                           "files changed in D drive today", {"folder": "D:\\", **TODAY})

    def test_unread_target_words(self):
        folder = "the ProjectAlpha folder in D drive"
        self.refused("path_size", {"path": folder},
                     f"I want to know complete Information about {folder}", "unread_target")
        self.refused("largest_items", {"folder": folder}, f"biggest files in {folder}",
                     "unread_target")
        self.refused("changed_files", {"folder": folder, "when": "since yesterday evening"},
                     f"files changed in {folder} since yesterday evening", "unread_target")
        self.refused("program_update", {"program": "Epic ProjectAlpha"},
                     "update Epic ProjectAlpha", "unread_target")
        self.refused("package_install", {"package": "orthix ProjectAlpha"},
                     "install orthix ProjectAlpha", "unread_target")

    def test_unread_time_of_day_keeps_whole_days(self):
        when = "since yesterday evening"
        days = {**TODAY, "first_day": "2026-12-25"}
        self.check("recent_files", {"when": when}, f"files opened {when}", days)
        self.check("changed_files", {"folder": "D drive", "when": when},
                   f"files changed in D drive {when}", {"folder": "D:\\", **days})

    def test_unread_day_modifiers(self):
        for when in ("before yesterday", "until monday", "till monday", "after monday",
                     "today or yesterday", "last week except Friday"):
            with self.subTest(when=when):
                self.refused("recent_files", {"when": when}, f"files opened {when}",
                             "unread_target")
                self.refused("changed_files", {"folder": "Downloads", "when": when},
                             f"files changed in Downloads {when}", "unread_target")
        for when in ("between monday and wednesday", "monday until wednesday"):
            self.check("recent_files", {"when": when}, f"files opened {when}",
                       {"first_day": "2026-12-21", "last_day": "2026-12-23"})

    def test_unread_digits_in_the_span(self):
        # The rules read the date but not the hour, so the span holds more than the job.
        for when in ("18 March 5pm", "yesterday 3"):
            with self.subTest(when=when):
                self.refused("recent_files", {"when": when}, f"files opened {when}",
                             "unread_target")

    def test_day_limit_inside_or_beside_the_span(self):
        for when in ("monday", "after monday"):
            with self.subTest(when=when), patch.object(router, "route") as route:
                self.refused("recent_files", {"when": when}, "files opened after monday",
                             "unread_target")
                route.assert_not_called()

    def test_day_limits(self):
        for when in ("before last three days", "until 18 March", "after last weekend",
                     "past fortnight or today", "previous two weeks except Monday",
                     "last 48 hours or yesterday", "before March 1 to March 7"):
            with self.subTest(when=when):
                self.refused("recent_files", {"when": when}, f"files opened {when}",
                             "unread_target")

    def test_partial_range(self):
        for when, first, last in (("2026-12-01 to 2026-12-05", "2026-12-01", "2026-12-05"),
                                  ("Nov. 1 thru Nov. 3", "Nov. 1", "Nov. 3"),
                                  ("3 May through 8 May", "3 May", "8 May"),
                                  ("Dec 2 - 6", "Dec 2", "6"),
                                  ("from 10 April to 14 April", "10 April", "14 April"),
                                  ("between 2 and 5 May", "2", "5 May"),
                                  ("between Monday and Wednesday", "Monday", "Wednesday"),
                                  ("Monday to Wednesday", "Monday", "Wednesday")):
            text = f"files opened {when} xyzzy"
            for end in (first, last):
                with self.subTest(when=when, end=end):
                    self.refused("recent_files", {"when": end}, text, "unread_target")
            self.assertEqual(resolve("recent_files", {"when": when}, text, Look())[1], "")

    def test_a_link_or_a_year_left_beside_the_days(self):
        for spans, text in (({"when": "8 May"}, "files opened thru 8 May"),
                            ({"when": "last week"}, "files opened through last week"),
                            ({"when": "Dec. 2"}, "files opened Dec. 2 to Dec. 6"),
                            ({"when": "Dec 2-6"}, "files opened Dec 2-6 2025")):
            with self.subTest(text=text):
                self.refused("recent_files", spans, text, "unread_target")
        self.check("recent_files", {"when": "Dec 2-6 2025"}, "files opened Dec 2-6 2025",
                   {"first_day": "2025-12-02", "last_day": "2025-12-06"})
        # Only a day's month may have a dot before a space.
        self.refused("path_size", {"path": r"D:\Jan. notes"}, r'weigh "D:\Jan. notes"',
                     "separator")

    def test_chained_dates(self):
        # A span must not end at a date that one more link carries on from, or start at one.
        text = "files opened 10 April to 14 April to 16 April xyzzy"
        for when in ("10 April to 14 April", "14 April to 16 April", "14 April", "16 April"):
            with self.subTest(when=when):
                self.refused("recent_files", {"when": when}, text, "unread_target")
        self.check("recent_files", {"when": "from 10 to 14 April"},
                   "files opened from 10 to 14 April to me",
                   {"first_day": "2026-04-10", "last_day": "2026-04-14"})

    def test_unread_second_date(self):
        for job, prefix, spans in (
                ("recent_files", "files opened", {}),
                ("changed_files", "files changed in D drive", {"folder": "D drive"})):
            with self.subTest(job=job):
                when = "2026-12-01 to 2026-12-05"
                days = {"first_day": "2026-12-01", "last_day": "2026-12-05"}
                if spans:
                    days["folder"] = "D:\\"
                self.check(job, {**spans, "when": when}, f"{prefix} {when} xyzzy", days)
                when = "monday to wednesday"
                days = {"first_day": "2026-12-21", "last_day": "2026-12-23"}
                if spans:
                    days["folder"] = "D:\\"
                self.check(job, {**spans, "when": when}, f"{prefix} {when}", days)

    def test_days_cannot_replace_the_folder(self):
        self.refused("changed_files", {"folder": "Downloads", "when": "D drive today"},
                     "files changed in Downloads D drive today", "unread_target")

    def test_drive_alone_gives_no_days(self):
        for folder in ("D drive", "in D drive"):
            with self.subTest(folder=folder):
                text = f"files changed in {folder}"
                answer = router.route(text, Look())
                self.assertIsInstance(answer, router.Nothing)
                self.refused("changed_files", {"folder": folder}, text, "missing_blank")

    def test_path_with_a_space(self):
        path = r"D:\Lab work\app.v2"
        for span in (path, f'"{path}"'):
            with self.subTest(span=span):
                self.check("changed_files", {"folder": span, "when": "today"},
                           f'files changed in "{path}" today', {"folder": path, **TODAY})
        self.check("largest_items", {"folder": path}, f'largest files in "{path}"',
                   {"folder": path})
        self.refused("largest_items", {"folder": path}, f"largest files in {path}", "conflict")

    def test_several_ways_to_say_days(self):
        for when, first, last in (
                ("yesterday", "25", "25"), ("last 3 days", "24", "26"),
                ("since Monday", "21", "26"), ("2026-12-01", "01", "01"),
                ("between Monday and Wednesday last week", "14", "16")):
            with self.subTest(when=when):
                self.check("recent_files", {"when": when}, f"files opened {when}",
                           {"first_day": "2026-12-" + first, "last_day": "2026-12-" + last})

    def test_note_preserves_spaces_case_and_punctuation(self):
        content = "Milk  and eggs, see notes.txt"
        self.check("desktop_note", {"name": "Trip list", "text": content},
                   f'write a note called "Trip list" saying "{content}"',
                   {"name": "Trip list.txt", "text": content})

    def test_one_button_for_the_default_note_name(self):
        self.check("desktop_note", {"text": "Call Priya"}, "write a note saying Call Priya",
                   {"name": "note.txt", "text": "Call Priya"})

    def test_note_quotes_do_not_change_the_content(self):
        self.check("desktop_note", {"text": 'Say "Hello"!'}, 'write a note saying “Say "Hello"!”',
                   {"name": "note.txt", "text": 'Say "Hello"!'})
        self.refused("desktop_note", {"text": 'a"b”c'}, 'a"b”c', "quotes")

    def test_both_switches(self):
        self.check("bluetooth_set", {"state": "on"}, "enable bluetooth", {"state": "on"})
        self.check("theme_set", {"mode": "dark"}, "use dark theme",
                   {"apps": "dark", "windows": "dark"})
        self.refused("bluetooth_set", {"state": "on"}, "turn bluetooth off", "conflict")
        self.refused("theme_set", {"mode": "dark"}, "switch to light mode", "conflict")

    def test_white_and_black_count_only_without_light_or_dark(self):
        for text, mode, other in (("switch to white theme", "light", "dark"),
                                  ("i want black mode", "dark", "light"),
                                  ("make it white ProjectAlpha", "light", "dark")):
            with self.subTest(text=text):
                self.check("theme_set", {"mode": mode}, text, {"apps": mode, "windows": mode})
                self.refused("theme_set", {"mode": other}, text, "conflict")
        for text in ("my eyes hurt at night with this white screen, can you make windows dark",
                     "this white screen hurts my eyes, make it dark ProjectAlpha"):
            with self.subTest(text=text):
                self.check("theme_set", {"mode": "dark"}, text,
                           {"apps": "dark", "windows": "dark"})
                self.refused("theme_set", {"mode": "light"}, text, "conflict")

    def test_bad_inputs_never_reach_the_rules(self):
        cases = (
            ("unknown", {}, "unknown_job"),
            ("program_size", {"other": "Steam"}, "extra_blank"),
            ("program_size", {}, "missing_blank"),
            ("desktop_note", {"name": "Steam"}, "missing_blank"),
            ("program_size", {"program": "Steam", "path": "Steam"}, "extra_blank"),
            ("bluetooth_set", {"state": "on", "if_still": "off"}, "extra_blank"),
            ("theme_set", {"mode": "light", "if_still": {}}, "wrong_type"),
            ("theme_state", {"mode": "light"}, "extra_blank"),
            ([], {}, "wrong_type"), ("theme_state", [], "wrong_type"),
            ("program_size", {42: "Steam"}, "wrong_type"),
            ("program_size", {"program": 4}, "wrong_type"),
            ("program_size", {"program": ""}, "not_exact"),
            ("bluetooth_set", {"state": "ON"}, "bad_value"),
            ("theme_set", {"mode": "blue"}, "bad_value"),
        )
        with patch.object(router, "route") as route:
            for job, spans, reason in cases:
                with self.subTest(job=job, spans=spans):
                    self.refused(job, spans, "Steam", reason)
            self.refused("bluetooth_state", {}, None, "wrong_type")
            self.refused("theme_state", {}, "", "not_exact")
            route.assert_not_called()

    def test_spans_are_literal(self):
        for program in ("Chrome", "steam", "Steam ", "St eam", "St\u200beam", "Ste\u0430m"):
            with self.subTest(program=program):
                self.refused("program_size", {"program": program}, "size of Steam", "not_exact")
        self.refused("desktop_note", {"text": "a\u200bb"}, "write a\u200bb", "not_exact")

    def test_spans_must_stand_alone(self):
        for folder, typed in (("Downloads", r"D:\Downloads"), ("D:\\", r"D:\notes"),
                              ("Downloads", "MyDownloads"), ("Downloads", "DownloadsOld"),
                              ("Downloads", "Downloads.zip"), ("D", r"D:\notes")):
            with self.subTest(typed=typed):
                self.refused("changed_files", {"folder": folder, "when": "today"},
                             f"files changed in {typed} today ProjectAlpha", "not_exact")

    def test_a_path_or_file_name_cannot_supply_a_shorter_target(self):
        for text in (r'weigh "D:\My Downloads"', r"weigh D:\My Downloads",
                     r"weigh D:\data(Downloads).zip", "weigh (Downloads).zip",
                     'weigh "My Downloads backup.zip"', "weigh My Downloads backup.zip",
                     "weigh Downloads!old.zip", "weigh Downloads;copy.zip",
                     r"weigh D:\data\old (Downloads)", r"weigh D:\my(Downloads)\x"):
            with self.subTest(text=text):
                self.refused("path_size", {"path": "Downloads"}, text, "not_exact")
        self.refused("path_size", {"path": r"D:\My"}, r"weigh D:\My,old", "not_exact")
        self.refused("package_install", {"package": "orthix"},
                     r'fetch "D:\My orthix files"', "not_exact")
        self.refused("recent_files", {"when": "today"},
                     r'retrace "D:\My today folder"', "not_exact")

    def test_a_day_or_a_separate_target_after_a_path(self):
        # A day may follow a path directly. "and" or a comma before a bare file name keeps a
        # target apart from it, but with only a space the target may be the name's start.
        self.check("changed_files", {"folder": "D:\\notes", "when": "today"},
                   r"files changed in D:\notes today",
                   {"folder": "D:\\notes", "first_day": "2026-12-26", "last_day": "2026-12-26"})
        for gap in (" and ", ", see "):
            with self.subTest(gap=gap):
                self.check("program_update", {"program": "Epic"}, f"patch Epic{gap}notes.txt",
                           {"program": "epic"})
        self.refused("program_update", {"program": "Epic"}, "patch Epic notes.txt", "not_exact")

    def test_a_separate_target_can_repeat_part_of_a_path(self):
        self.check("program_update", {"program": "Epic"},
                   r'patch "D:\My Epic games\startup.exe" and Epic', {"program": "epic"})
        path = r"D:\My Downloads"
        self.check("path_size", {"path": path}, f'weigh "{path}"', {"path": path})

    def test_separators_and_second_orders_never_reach_the_rules(self):
        with patch.object(router, "route") as route:
            for separator in ("? ", ". ", "! ", ";", " AND ", " and then please "):
                with self.subTest(separator=separator):
                    value = f"milk{separator}turn on bluetooth"
                    self.refused("desktop_note", {"name": value, "text": "eggs"},
                                 f'write a note called "{value}" saying eggs',
                                 "second_order" if "and" in separator.lower() else "separator")
            route.assert_not_called()

    def test_other_orders_after_and(self):
        for order in ("install orthix", "also give the size of Steam", "biggest files on D:",
                      "then maybe switch to light mode", "is bluetooth on", "open a window",
                      "note down a message", "files today", "turn on the geyser at 6"):
            with self.subTest(order=order):
                value = f"milk and {order}"
                self.refused("program_size", {"program": value}, value, "second_order")

    def test_note_text_can_contain_sentences_and_orders(self):
        for value in ("call the electrician tomorrow and turn on the geyser at 6",
                      "Call now? Wait. Try later; ring again! Then stop."):
            with self.subTest(value=value):
                self.check("desktop_note", {"text": value}, f"write a note saying {value}",
                           {"name": "note.txt", "text": value})
        for value in ("milk and dont turn on bluetooth", "milk; delete it", "milk. my password"):
            with self.subTest(value=value):
                self.refused("desktop_note", {"text": value}, f'write a note saying "{value}"',
                             "refused")

    def test_quotes_do_not_hide_a_refusal(self):
        for value in ("not", "delete", "if its off", "yes", "my password", "log in", "dnot"):
            with self.subTest(value=value):
                self.refused("desktop_note", {"text": value}, f'write a note saying "{value}"',
                             "refused")
                self.refused("desktop_note", {"name": value, "text": "milk"},
                             f'write a note called "{value}" saying "milk"', "refused")

    def test_words_outside_the_span_can_stop_the_job(self):
        self.refused("program_update", {"program": "Epic"}, "do not update Epic", "refused")
        self.refused("package_install", {"package": "orthix"}, "install orthix 0.5.0", "refused")

    def test_another_job_is_allowed_when_rules_allow_matching(self):
        text = "how big is steam and turn off bluetooth"
        self.check("program_size", {"program": "steam"}, text, {"program_id": 4})
        self.check("bluetooth_set", {"state": "off"}, text, {"state": "off"})

    def test_a_protected_note_and_opposite_switch_still_conflict(self):
        self.refused("program_update", {"program": "Epic"}, 'write a note saying "update Epic"',
                     "conflict")
        self.refused("bluetooth_set", {"state": "on"}, "bluetooth off", "conflict")

    def test_opposite_switch_even_when_matching_is_allowed(self):
        for job, spans, text in (
                ("bluetooth_set", {"state": "off"}, "turn bluetooth on ProjectAlpha"),
                # Both words are typed, so only the rules' own button decides.
                ("bluetooth_set", {"state": "off"},
                 "the light is off in my room, turn on bluetooth"),
                ("theme_set", {"mode": "light"}, "switch to dark mode ProjectAlpha")):
            with self.subTest(job=job):
                answer = router.route(text, Look())
                self.assertTrue(answer.may_match)
                self.assertEqual(answer.jobs[0].name, job)
                self.refused(job, spans, text, "conflict")

    def test_opposite_switch_without_a_button(self):
        noise = "ProjectAlpha foobar bazqux quux"
        for word, state in (("off", "on"), ("DISABLE", "on"), ("activate", "off")):
            with self.subTest(word=word):
                self.refused("bluetooth_set", {"state": state},
                             f"turn bluetooth {word} {noise}", "conflict")
        self.refused("theme_set", {"mode": "light"},
                     "mala laptop cha theme dark kar na bhau please", "conflict")
        self.check("bluetooth_set", {"state": "on"}, f'{noise} "off"', {"state": "on"})

    def test_the_filled_phrase_must_give_only_the_picked_job(self):
        self.refused("program_size", {"program": "Visual Studio"}, "Visual Studio", "many_jobs")
        self.refused("program_size", {"program": "D drive"}, "D drive", "wrong_job")
        self.refused("path_size", {"path": "notes.txt"}, "notes.txt", "no_job")
        self.refused("recent_files", {"when": "from Monday"}, "from Monday", "many_jobs")
        self.refused("program_update", {"program": "Epic"}, "what version of Epic", "conflict")

    def test_a_version_is_kept_with_the_package(self):
        self.check("package_install", {"package": "orthix 0.4.0"}, "install orthix 0.4.0",
                   {"package": "orthix"})
        self.refused("package_install", {"package": "orthix 0.5.0"}, "orthix 0.5.0", "refused")

    def test_a_refusal_on_the_filled_phrase_beats_a_matching_job(self):
        job = router.Job("bluetooth_state", {}, "check", why="typed_yes")
        with patch.object(router, "route", side_effect=[router.Nothing("unknown"), job]):
            self.refused("bluetooth_state", {}, "check the radio", "refused")

    def test_refusal_on_the_only_button(self):
        button = router.Job("bluetooth_state", {}, "check", why="typed_yes")
        guess = router.Guess("Check?", (button,), may_match=True)
        with patch.object(router, "route", return_value=guess):
            self.refused("bluetooth_state", {}, "check the radio", "refused")

    def test_refusal_on_the_today_button(self):
        route = router.route

        def answer(text, look):
            if text == "files changed in D drive today":
                button = router.Job("changed_files", {"folder": "D:\\", **TODAY}, "list",
                                    why="typed_yes")
                return router.Guess("List?", (button,))
            return route(text, look)

        with patch.object(router, "route", side_effect=answer):
            self.refused("changed_files", {"folder": "D drive", "when": "yesterday"},
                         "files changed in D drive yesterday", "refused")

    def test_reasons_never_repeat_input_or_router_messages(self):
        private = "PrivateWords731"
        for job, spans in ((private, {}), ("program_size", {private: private}),
                           ("program_size", {"program": private})):
            with self.subTest(job=job):
                result, reason = resolve(job, spans, private, Look())
                self.assertIsNone(result)
                self.assertIn(reason, REASONS)
                self.assertNotIn(private, reason)
