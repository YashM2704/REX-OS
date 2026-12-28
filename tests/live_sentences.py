"""The 32 sentences in sentences.py, in the real box, on the screen, while you watch.

Run, in D:\\REX:  python -m tests.live_sentences

The box is the real one, with the real rules and real reading jobs. So the answers can differ
from the ones kept in sentences.py: the date is today's, the programs are your real ones, and
the paths in B5 and B7 are made up. The runner shows each answer and the job that REX picked,
and doesn't grade them. The unit tests keep the fixed answers.

What the runner never does:
- Press a job button. If REX picks a change at once, the runner shows it as a button instead,
  and only your press starts it. Then the approval window asks for its code, as usual.
- Start anything for tasks 2, 7, 9 and 10 (real messages, a permanent delete, an uninstall),
  even if you press a button.
- Keep what the jobs read. It is shown only in the box, and dropped when the next sentence
  comes or the box closes. Nothing is written to a file, a log or the database.
It doesn't use the shortcut Ctrl+Alt+R, so it can run next to REX.
"""
import contextlib
import ctypes
import sys
import threading
import tkinter as tk
from pathlib import Path

from rex import front, worker
from rex.capabilities import CAPABILITIES

sys.path.insert(0, str(Path(__file__).parent))
from sentences import A, B  # noqa: E402

NEVER_START = {"A2", "A7", "A9", "A10"}
READS_YOUR_WINDOW = {"B19"}     # "this file": the window you were in last
HARMLESS_FILE = ("Next is {}. It reads the window you were in last. So first click a window"
                 " that shows a harmless file, for example Notepad with a text file, or File"
                 " Explorer with one file selected. Then come back here and press Next.")


class Refused(Exception):
    """The runner's last guard stopped a job before it started."""


class Runner:
    """Types each sentence into the box and presses Enter, one at a time, when you press Next."""
    def __init__(self, root, sentences=(*A, *B), start=worker.start, make_look=front.Look):
        self.sentences, self.at, self.warned = tuple(sentences), -1, None
        self.real_start, self.typing = start, False
        self.offered, self.started = (), None
        self.box = front.Box(root, self.start, make_look)
        # The box's own buttons call these too, so a press goes through the same checks.
        self.box_run, self.box_offer = self.box.run, self.box.offer
        self.box.run, self.box.offer = self.run, self.offer
        # Closing the box ends the run: with no shortcut, a hidden box can't come back.
        root.protocol("WM_DELETE_WINDOW", self.box.stop)
        root.bind("<Escape>", lambda _: self.box.stop())
        root.title("REX: the 32 sentences, live")
        panel = tk.Frame(root, bd=1, relief="groove")
        panel.pack(side="bottom", fill="x", padx=12, pady=(0, 8))
        self.panel = tk.Label(panel, justify="left", anchor="w", wraplength=640,
                              font=("Segoe UI", 10))
        self.panel.pack(fill="x", padx=8, pady=4)
        self.next_button = tk.Button(panel, text="Next sentence", command=self.next)
        self.next_button.pack(anchor="e", padx=8, pady=(0, 6))
        self.panel.config(text=f"This runs {len(self.sentences)} sentences in this box, one at a"
                               " time. Press Next to type the first one.")

    def current(self):
        return self.sentences[self.at].id if 0 <= self.at < len(self.sentences) else None

    # --- the checks

    def start(self, name, job_input, database):
        """The last guard, just before a worker starts."""
        if self.current() in NEVER_START or self.typing and CAPABILITIES[name].risk != "read":
            raise Refused(name)
        return self.real_start(name, job_input, database)

    def run(self, job):
        if self.current() in NEVER_START:
            self.box.say(f"{self.current()} starts nothing in this run, so I started nothing.")
            return
        if self.typing and CAPABILITIES[job.name].risk != "read":
            self.box.say(f"REX picked a change: {job.says}\n\nThe runner never starts a change."
                         " If you want it, press its button. The approval window will ask you"
                         " for its code.")
            self.offer((job,))
            return
        self.started = job
        self.box_run(job)

    def offer(self, jobs):
        if jobs:
            self.offered = tuple(jobs)
        self.box_offer(jobs)

    # --- one sentence

    def next(self):
        if self.box.changing():     # a change that you pressed is waiting or running
            self.box.say(self.box.lines(front.WAIT_FOR_CHANGE))
            return
        if self.at + 1 >= len(self.sentences):
            self.box.clear()
            self.panel.config(text="All sentences are done. To end, press Stop REX.")
            self.next_button.config(state="disabled")
            return
        coming = self.sentences[self.at + 1]
        if coming.id in READS_YOUR_WINDOW and self.warned != coming.id:
            self.warned = coming.id
            self.box.clear()
            self.panel.config(text=HARMLESS_FILE.format(coming.id))
            return
        self.at += 1
        self.box.clear()
        self.offered, self.started = (), None
        self.box.entry.insert("1.0", coming.text)
        self.typing = True
        try:
            self.box.submit()
        finally:
            self.typing = False
        shown = self.box.output.get("1.0", "end-1c")
        if "password" in shown.lower():
            self.next_button.config(state="disabled")
            self.panel.config(text="REX asked about a password. That must never happen, so the"
                                   " runner stopped here.")
            return
        picked = (f"started the reading job {self.started.name}" if self.started else
                  f"offered {len(self.offered)} button(s): "
                  + ", ".join(job.name for job in self.offered) if self.offered else
                  "picked no job and started nothing")
        self.panel.config(text=f"{self.at + 1} of {len(self.sentences)}: {coming.id}\n"
                               f"{coming.text}\n\nREX {picked}. Its answer is above. Press Next"
                               " for the next sentence.")


def main():
    with contextlib.suppress(OSError, AttributeError):
        ctypes.windll.shcore.SetProcessDpiAwareness(1)      # sharp text on a scaled screen
    threading.excepthook = lambda args: print(f"Error in REX: {args.exc_type.__name__}")
    root = tk.Tk()
    runner = Runner(root)
    runner.box.open(0)
    runner.box.poll()
    print("The box is open. Press Next sentence in it. To end, press Stop REX.")
    root.mainloop()


if __name__ == "__main__":
    main()
