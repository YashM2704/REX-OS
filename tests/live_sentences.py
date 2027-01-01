"""The 32 sentences in sentences.py, in the real box, on the screen, while you watch.

Run, in D:\\REX:  python -m tests.live_sentences

The box is the real one, with the real rules and real reading jobs. So the answers can differ
from the ones kept in sentences.py: the date is today's, the programs are your real ones, and
the paths in B5 and B7 are made up. The runner shows each answer and the job that REX picked,
and doesn't grade them. The unit tests keep the fixed answers.

Next types one sentence. Run all types them all, one every few seconds: it waits until the box
shows the answer, a reading job's answer too, and shows it for a few seconds before the next.
Pause waits after the answer that comes now, and Stop the run ends Run all. Before B19, Run all
waits until you press Continue.

What the runner never does:
- Make a change, not even when you press its button. It shows what REX would change and the
  approval level that REX's registry gives it.
- Press a job button.
- Start anything for tasks 2, 7, 9 and 10 (real messages, a permanent delete, an uninstall),
  even if you press a button.
- Keep what the jobs read. It is shown only in the box, and dropped when the next sentence
  comes or the box closes. Nothing is written to a file, a log or the database. At the end the
  panel shows only counts.
It doesn't use the shortcut Ctrl+Alt+R, so it can run next to REX.
"""
import collections
import contextlib
import ctypes
import re
import sys
import threading
import tkinter as tk
from pathlib import Path

from rex import front, router, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
from sentences import A, B  # noqa: E402

NEVER_START = {"A2", "A7", "A9", "A10"}
READS_YOUR_WINDOW = {"B19"}     # "this file": the window you were in last
HARMLESS_FILE = ("Next is {}. It reads the window you were in last. So first click a window"
                 " that shows a harmless file, for example Notepad with a text file, or File"
                 " Explorer with one file selected. Then come back here and press Continue.")
GAP = 4000          # milliseconds that Run all shows an answer before it types the next sentence
LOOK_AGAIN = 100    # milliseconds between two looks at a reading job that still runs
LEVELS = {1: "level 1, just do it: no window, and then an Undo button",
          2: "level 2, quick yes: the approval window, and one key press",
          3: "level 3, code: the approval window and its code"}
COUNTS = (("read", "Reading jobs started"), ("buttons", "Buttons offered"),
          ("none", "No job picked"), ("change", "Changes shown"),
          ("held", "Held back, because tasks 2, 7, 9 and 10 start nothing"))


class Refused(Exception):
    """The runner's last guard stopped a job before it started."""


def is_change(name):
    return CAPABILITIES[name].risk != "read"


def level(name):
    return CAPABILITIES[name].level


def shown(job):
    """What the runner says instead of making a change."""
    return (f"REX would change this: {job.says}\n\nIn the plan, that is {LEVELS[level(job.name)]}."
            " A test run never makes a change, so I started nothing.")


class Runner:
    """Types each sentence into the box and presses Enter: one when you press Next, or one every
    few seconds after you press Run all."""
    def __init__(self, root, sentences=(*A, *B), start=worker.start, make_look=front.Look,
                 gap=GAP):
        self.root, self.sentences, self.at, self.warned = root, tuple(sentences), -1, None
        self.real_start, self.typing, self.gap = start, False, gap
        self.offered, self.started, self.picked = (), None, None
        self.counts = collections.Counter()     # of kinds of answer, never of words
        self.auto = self.paused = self.waiting = self.done = False
        self.timer = None
        self.box = front.Box(root, self.start, make_look)
        # The box's own buttons call these too, so a press goes through the same checks.
        self.box_run, self.box_offer = self.box.run, self.box.offer
        self.box.run, self.box.offer = self.run, self.offer
        self.box.on_stop = self.cancel
        # Closing the box ends the run: with no shortcut, a hidden box can't come back.
        root.protocol("WM_DELETE_WINDOW", self.box.stop)
        root.bind("<Escape>", lambda _: self.box.stop())
        root.title("REX: the 32 sentences, live")
        panel = tk.Frame(root, bd=1, relief="groove")
        panel.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
        self.panel = tk.Label(panel, justify="left", anchor="w", wraplength=640,
                              font=("Segoe UI", 10))
        self.panel.pack(fill="x", padx=8, pady=4)
        row = tk.Frame(panel)
        row.pack(anchor="e", padx=8, pady=(0, 6))
        self.next_button = tk.Button(row, text="Next sentence", command=self.type_one)
        self.all_button = tk.Button(row, text="Run all", command=self.run_all)
        self.pause_button = tk.Button(row, text="Pause", command=self.pause)
        self.stop_button = tk.Button(row, text="Stop the run", command=self.stop_run)
        self.continue_button = tk.Button(row, text="Continue", command=self.go_on)
        for button in (self.next_button, self.all_button, self.pause_button, self.stop_button,
                       self.continue_button):
            button.pack(side="left", padx=(6, 0))
        self.buttons_now()
        self.panel.config(text=f"This runs {len(self.sentences)} sentences in this box. Press"
                               " Next for one at a time, or Run all.")

    def current(self):
        return self.sentences[self.at].id if 0 <= self.at < len(self.sentences) else None

    def buttons_now(self):
        def state(on):
            return "normal" if on else "disabled"
        self.next_button.config(state=state(not self.done and (not self.auto or self.paused)))
        self.all_button.config(state=state(not self.done and not self.auto))
        self.pause_button.config(state=state(self.auto),
                                 text="Resume" if self.paused else "Pause")
        self.stop_button.config(state=state(self.auto))
        self.continue_button.config(state=state(self.waiting))

    # --- the checks

    def start(self, name, job_input, database, typed=False):
        """The last guard, just before a worker starts: only a reading job starts, and nothing
        starts for tasks 2, 7, 9 and 10."""
        if self.current() in NEVER_START or is_change(name):
            raise Refused(name)
        return self.real_start(name, job_input, database, typed)

    def run(self, job, typed=False):
        """A job that REX picked at once, or a button that you pressed."""
        if self.box.job:                    # as in the box: one job at a time
            return
        if is_change(job.name):
            self.box.say(shown(job))
            if self.typing:
                self.picked = "change", job
            return
        if self.current() in NEVER_START:
            self.box.say(f"{self.current()} starts nothing in this run, so I started nothing.")
            if self.typing:
                self.picked = "held", job
            return
        self.started = job
        self.box_run(job, typed)

    def offer(self, jobs):
        if jobs:
            self.offered = tuple(jobs)
        self.box_offer(jobs)
        for button, job in zip(self.box.buttons.winfo_children(), jobs):
            if is_change(job.name):
                button.config(text=f"{button['text']}\n[A change, level {level(job.name)} in the"
                                   " plan. In this test run, the button only shows it.]")

    # --- one sentence

    def next(self):
        if self.at + 1 >= len(self.sentences):
            self.finish()
            return
        coming = self.sentences[self.at + 1]
        if coming.id in READS_YOUR_WINDOW and self.warned != coming.id:
            self.warned, self.waiting = coming.id, True
            self.box.clear()
            self.panel.config(text=HARMLESS_FILE.format(coming.id))
            self.buttons_now()
            return
        self.waiting = False
        self.buttons_now()
        self.at += 1
        self.box.clear()
        self.offered, self.started, self.picked = (), None, None
        self.box.entry.insert("1.0", coming.text)
        self.typing = True
        try:
            self.box.submit()
        finally:
            self.typing = False
        kind, job = self.picked or (("read", self.started) if self.started else
                                    ("buttons", None) if self.offered else ("none", None))
        self.counts[kind] += 1
        # REX's own refusal names a password. Any other answer that does is REX asking for one
        said = self.box.output.get("1.0", "end-1c")
        if said != router.PASSWORD and re.search(r"\b(password|passcode|pin|credentials?)\b",
                                                  said, re.I):
            self.end("REX asked about a password. That must never happen, so the runner stopped"
                     " here.")
            return
        if kind == "buttons":
            picked = (f"offered {len(self.offered)} button(s): "
                      + ", ".join(offered.name for offered in self.offered))
        elif kind == "none":
            picked = "picked no job and started nothing"
        else:
            picked = {"read": f"started the reading job {job.name}",
                      "change": f"picked a change, {job.name}, at level {level(job.name)} in"
                                " the plan, and started nothing",
                      "held": f"picked the reading job {job.name}, and started nothing"}[kind]
        then = ("Run all types the next one a few seconds after the answer." if self.auto
                else "Press Next for the next sentence.")
        typed = ("" if said in (router.PASSWORD, router.SIGN_IN)     # never shown again
                 else f"{coming.text}\n")
        self.panel.config(text=f"{self.at + 1} of {len(self.sentences)}: {coming.id}\n"
                               f"{typed}\nREX {picked}. Its answer is above. {then}")

    def tally(self):
        lines = [f"{label}: {self.counts[kind]}" for kind, label in COUNTS
                 if kind != "held" or self.counts[kind]]
        return "\n".join([f"Of the {sum(self.counts.values())} sentences typed:", *lines])

    def finish(self):
        self.box.clear()
        self.end(f"All {len(self.sentences)} sentences are done.\n{self.tally()}\n"
                 "To end, press Stop REX.")

    def end(self, text):
        self.done = True
        self.stop_auto()
        self.panel.config(text=text)

    # --- Run all

    def run_all(self):
        self.auto, self.paused = True, False
        self.buttons_now()
        if not self.waiting:
            self.type_next()

    def type_one(self):
        """Next, Continue and Run all type a sentence through here. An error stops Run all."""
        try:
            self.next()
        except Exception:
            self.stop_auto()
            self.panel.config(text="An error inside REX stopped this sentence. The box says which"
                                   " kind. Press Next or Run all to go on.")
            raise

    def go_on(self):
        """Continue, once a harmless file is in front."""
        self.type_one()
        if self.auto and not self.done:
            self.wait_for_answer()

    def wait_for_answer(self):
        """Wait while a reading job runs. Then show the answer for a few seconds."""
        self.timer = None
        if self.box.job is not None:
            self.later(LOOK_AGAIN, self.wait_for_answer)
        else:
            self.later(self.gap, self.type_next)

    def type_next(self):
        self.timer = None
        if self.box.job is not None:        # you pressed a reading button meanwhile
            self.wait_for_answer()
            return
        self.type_one()
        if self.auto and not self.waiting and not self.done:
            self.wait_for_answer()

    def later(self, wait, then):
        if self.auto and not self.paused:
            self.timer = self.root.after(wait, then)

    def pause(self):
        self.paused = not self.paused
        self.cancel()
        if not self.paused and not self.waiting:
            self.wait_for_answer()
        self.buttons_now()

    def stop_run(self):
        self.stop_auto()
        then = (HARMLESS_FILE.format(self.warned) if self.waiting else
                "Press Next or Run all to go on.")
        self.panel.config(text=f"Run all stopped after {self.at + 1} of {len(self.sentences)}"
                               f" sentences.\n{self.tally()}\n\n{then}")

    def stop_auto(self):
        self.auto = self.paused = False
        self.cancel()
        self.buttons_now()

    def cancel(self):
        if self.timer:
            self.root.after_cancel(self.timer)
            self.timer = None


def main():
    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # sharp text on a scaled screen
    threading.excepthook = lambda args: print(f"Error in REX: {args.exc_type.__name__}")
    root = tk.Tk()
    runner = Runner(root)
    runner.box.open(0)
    runner.box.poll()
    print("The box is open. Press Next sentence or Run all in it. To end, press Stop REX.")
    root.mainloop()


if __name__ == "__main__":
    main()
