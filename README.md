# REX

A Windows desktop assistant that answers questions about your own computer, and
operates your programs when you ask it to.

**The idea in one line: it looks instead of guessing.**

Windows already publishes almost everything about itself — the registry lists every
installed program, COM type libraries list what those programs can be told to do,
the NTFS index lists every file on the disk. REX reads that, tests it, and reports
it. A language model is involved only where judgement is genuinely needed, which
turns out to be a small part of the job.

## Status

**Early build. Discovery works. The rest is specified, not built.**

What runs today is the first part of Phase 0. These commands only read from
Windows. The only file they write is REX's own database:

- `python -m rex.discover` lists the installed programs and Store apps.
- `python -m rex.typelibs` lists the commands those programs say they accept, and
  which program each one belongs to. These commands are claimed by the programs.
  REX has not tested them yet.
- `python -m rex.store` saves both lists in a local SQLite database, then reads the
  file back and compares every row with the scan. The database stays on your
  computer.

Tests: `python -m unittest discover tests`

Nothing else described below exists yet: no assistant, no model, no character and no
voice. That is stated plainly rather than hidden, because a project
whose claim is "it tells you the truth about your computer" cannot start by
overselling itself.

Every number below was produced by running something on a real Windows 11 machine,
not estimated:

| What | Measured |
| --- | --- |
| Installed software | 391 registry entries, 340 distinct names, 96 programs, plus 186 Store packages (88 not framework or system) |
| COM type libraries registered | 393 |
| What Excel, Word and PowerPoint can be told to do | 22,358 commands a script can call (methods plus property reads and writes) |
| Time to identify the focused window and its process | 0.16 ms |
| Walking and summing a 395.9 MB program (1,777 files) | 448 ms |
| How wrong Windows' own reported program size was | 527,781 bytes |
| Compression from raw source file to structural summary | roughly 3,600 : 1 |

That sixth row is why REX measures instead of asking: the size field Windows shows
you is self-reported by the installer, and it was wrong.

## Design rules

1. **Deterministic first, model last.** If a question has an exact answer available
   by looking it up, REX looks it up. Three of the four common questions about a
   file — its size, its language, its structure — need no AI at all.
2. **Try the reliable method first.** Native APIs and COM automation, then the
   accessibility tree, then screenshots and synthetic input as a last resort. Most
   agent projects start at the last one because it demos well.
3. **The model never writes commands.** It selects from a registry of typed
   functions, each with a declared risk tier. The worst a bad model output can do
   is pick the wrong safe function.
4. **Every write is followed by a read.** Success is verified against actual state,
   never assumed because a call returned without an error.
5. **Windows enforces the sandbox, not REX.** A program that polices its own
   permissions is trusting the thing being policed.
6. **No general knowledge.** Every phone already answers trivia, free and better. A
   small local model would be confidently wrong, and one confident wrong answer
   teaches people to distrust the answers that are actually exact.

## Architecture

Six parts. A request passes through them in this order.

| | Part | What it does |
| --- | --- | --- |
| 1 | Front | Always running. Shows the character, holds no logic |
| 2 | Knowledge store | Local database: every program, what it can do, the file index |
| 3 | Router | Lookup, calculation, or model? Most questions stop here |
| 4 | Capability registry | Typed functions with declared risk tiers. The model selects; it never writes |
| 5 | Workers | Short-lived processes, one per job, reporting status back |
| 6 | Gate | Nothing changes the machine without approval; destructive actions need Windows Hello |

## Next step

**The rest of Phase 0** — one capability, "how big is this program, really", written
as a worker process rather than a blocking function.

That last detail is the one architectural decision that cannot be retrofitted: if
the first capability is a blocking function, adding concurrency later is a rewrite.
If it is a worker, adding concurrency later is just a scheduler.

## Platform

Windows 11. Python 3.11, pywin32.

The design depends on what Windows publishes about itself — the registry, COM, UI
Automation, the NTFS change journal — so it would not port cleanly to another
operating system. That is a deliberate trade.
