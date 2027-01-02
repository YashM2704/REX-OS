# REX

A Windows desktop assistant that answers questions about your own computer, and
operates your programs when you ask it to.

**The idea in one line: it looks instead of guessing.**

Windows already publishes almost everything about itself — the registry lists every
installed program, COM type libraries list what those programs can be told to do,
the NTFS index lists every file on the disk. The design is for REX to read that, test
it and report it, and to use a language model only where judgement is genuinely
needed, which should be a small part of the job. Today REX reads the registry, the type
libraries, the folders and files that you ask about, the Recent folder and Windows Search.
It does not read the NTFS index yet, and it uses no model.

## Status

**Early build. Phase 0, Phase 1, most of Phase 2 and the five tasks of Phase 3 work.
Task 3 has made one real update (Epic Games Launcher) and one real install (the Python
package orthix). Part 1 of Phase 3.5, the box where you type a request, is built and
tested, but has not made a real change yet. The rest is specified, not built.** The
Bluetooth and light mode switches were checked on screen, in both directions.

What runs today is below. Most of it only reads from Windows. Five commands can change
something, and from the terminal each one asks you first: `rex.note`, `rex.bluetooth`,
`rex.theme`, `rex.update` and `rex.package`. Apart from those changes, the only files REX
writes are its own database and throwaway test files. The box, `rex.front`, can start the
same five changes. From the box, a Bluetooth or light and dark switch that you typed can be
made at once, with Undo (see the approval levels below).

- `python -m rex.discover` counts the installed programs and Store apps. Add `--list` to
  list them.
- `python -m rex.typelibs` counts the commands those programs say they accept, for each
  program. Add `--show Range` to list the commands of one object, such as Range. Without a
  name after `--show`, it says so and reads nothing. These commands are claimed by the
  programs.
  REX has not tested them yet.
- `python -m rex.store` saves both lists in a local SQLite database, then reads the
  file back and compares every row with the scan, including which program owns each
  library. The database stays on your computer.
- `python -m rex.size 7-zip` measures how big a program's install folder really is.
  The job runs in its own worker process and reports its status. If REX does not know
  where a program is installed, it says so and does not guess. When every item could be
  read and the folder holds only that program, it saves the size in the database,
  `knowledge/rex.db`, and reads it back.
- `python -m rex.look --wait 5` shows what you are looking at after 5 seconds: the
  active window, its program, and the folder and selected files in File Explorer. It
  also shows how long you have been idle, and whether Windows says a program may
  interrupt you. It is read live, and nothing is recorded.
- `python -m rex.refer --wait 5` works out which file "this file" means. The focused
  window comes first, then the File Explorer selection. Only a source that gives a full
  path can answer: File Explorer, or Word, Excel and PowerPoint themselves. A file name
  in a window title is only a hint. If REX is not sure, it asks.
- `python -m rex.about size PATH` says how big a file or folder is.
- `python -m rex.about language PATH` lists the source files in a folder by language,
  judged by file extension. That does not prove what a finished program was written in.
- `python -m rex.about structure PATH` lists the classes, functions, imported modules and
  awaits in one Python, JavaScript or TypeScript file. The code is read, never run.
  With `--wait 5` instead of a path, each of the three answers about "this file".
- `python -m rex.recent last-week` lists the files you opened or changed last week, from
  two lists Windows already keeps: the Recent folder and Windows Search. `last-7-days`
  works too. Add `--search D:` to read a whole drive or folder instead. It shows the newest
  30; add `--all` for every file in the answer. One answer holds at most 500 files, the
  newest, and always says how many there were.
- `python -m rex.space D:` shows what takes the most space: folders, files and installed
  programs. For each folder it also shows how much is shared, which means the same file
  has another name outside that folder (a hard link). Deleting the folder would not free
  that part. REX has no way to delete anything here.
- `python -m rex.note "NAME.txt" "TEXT"` saves a small text file on your Desktop and then
  opens it in Notepad. It asks first, in the approval window. It can't replace a file: if
  the name exists already, nothing changes. REX reads the file back before it opens
  Notepad, and after that it never touches Notepad's window.
- `python -m rex.bluetooth` says whether Bluetooth is on. With `on` or `off` it switches
  it, after asking in the approval window, and then reads the state back.
- `python -m rex.theme` says whether apps and Windows use light or dark mode. With `light`
  or `dark` it switches both, after asking, and reads both values back.
- `python -m rex.update` says which version of Epic Games Launcher is installed. With
  `epic` it updates it through winget, Windows' package manager. It asks twice, each time in
  the approval window: before winget looks up the newest version, and before it downloads and
  installs anything.
- `python -m rex.package` says whether the Python package orthix is in its test environment,
  a folder of its own. With `orthix` it installs version 0.4.0 from PyPI, the public
  collection of Python packages. It asks twice, each time in the approval window: before it
  reads the PyPI page, and before it downloads the package, looks inside and installs it.
- `python -m rex.front` waits for Ctrl+Alt+R, which opens a small box. Type a request, such as
  "is Bluetooth on" or "how big is 7-zip", and fixed rules turn it into one of REX's jobs. No
  model is used. If REX isn't sure, it asks, and shows its best guesses if it has any. If no
  job fits, it says so. It runs only while you keep it running, and does not start with Windows.
  In the box, REX says the version of any installed program that `rex.store` has scanned
  ("which version of GIMP do I have"): the version that Windows lists for it right now, and
  for a Store app the version in its package's name. It still updates only Epic Games
  Launcher. Asked whether a program needs an update, it offers the version and says it can't
  check for updates; for Epic it offers both.
- `python -m rex.probe` tests the 11 jobs that read and the one change that touches only
  files, the note: 12 of the 16. The note and seven of the reading jobs get a throwaway
  folder. The other four read this computer as it is and change nothing: Bluetooth, light or
  dark mode, and two installed versions. It saves which ones passed. A pass counts only for
  the same REX code and the same versions of Python, pywin32 and Windows. After a change in
  any of these, the capability counts as not tested. The four other changes are never tested
  this way (see below).

Sixteen jobs are in the capability registry. Eleven have the risk tier `read`:
`program_size`, `path_size`, `path_language`, `file_structure`, `recent_files`,
`changed_files`, `largest_items`, `bluetooth_state`, `theme_state`, `program_version` and
`package_version`. Answers about files are shown and not saved. Five have the risk tier
`write`: `desktop_note`, `bluetooth_set`, `theme_set`, `program_update` and
`package_install`.

Each change has an approval level in the registry, `rex/capabilities.py`. The worker takes it
from there, never from whoever started the job.

- Level 3: REX opens a small window that shows exactly what will change and a random 4-letter
  code, new for each question. You type the code and press Enter for that one change. Enter
  with nothing typed does nothing; a wrong code or Esc is a no. No job is at level 3 today;
  a new job starts there.
- Level 2, the quick yes: the same window, with a Yes and a No button. Y, or a real click on
  Yes, is a yes. N, Esc, Enter and every other key are a no, except Shift and Caps Lock, which
  are ignored. In the first second it is different: see below. Enter is a no because it is
  the key people press most to send a message. A note on the Desktop, the Epic update and the
  orthix install are level 2.
- Level 1: Bluetooth on or off, and light or dark mode. From the box, such a change is made at
  once, with no window, and the box then offers Undo. Only when the request was typed on a
  keyboard that Windows names, with nothing put in another way (for a button: also pressed
  with a real click), and only once the change has passed its test with today's code.
  Otherwise it gets the quick yes. So does Bluetooth off, which may cut a Bluetooth keyboard
  or mouse, and so does every change started from the terminal. Undo has the same checks, so
  Undo of Bluetooth on asks with the quick yes. Undo puts back the state that REX read before its
  change, and only if the setting is still as REX left it: if you changed it since, Undo
  changes nothing and says so. What it puts back is kept in memory only. The Undo button
  goes when the box closes, and when you ask for something else.

In the window, a key from no keyboard that Windows names is refused: it is no answer at
all. No answer in 5 minutes means no, and nothing is remembered. REX says why it was a no.

In the first second after the window comes to the front, only a no counts: Esc, N in the
quick yes, or a click on No. Every other key from a keyboard that Windows names is dropped,
Enter too, and counts only once it is let go and pressed again. Such a key (but not Shift or
Caps Lock), or a press from a mouse that Windows names, starts the second again. The same
holds while another window is over the window (see below).

You can try the window with `python -m rex.approve` (the code) or `python -m rex.approve
quick` (the quick yes), and the box's check of typed requests with `python -m rex.front keys`.
None of them changes anything. Destructive jobs, such as deleting, are always refused until
Windows Hello is built.

Tests: `python -m unittest discover tests`

Not tested yet in `rex.look`:

- a File Explorer window with several tabs (REX is written to ignore hidden tabs)
- a Store app as the active window

Known limits of the approval window:

- It accepts only keys that Windows says came from a keyboard, not keys sent by a
  program. So people who use the on-screen keyboard can't approve yet. Programs that
  change what your keys do, and some remote-control programs, probably won't work either.
- A click on Yes counts only from a mouse that Windows names, with its press and release on
  Yes. If the pointer was already on Yes when the window came up, move it off Yes and back
  first: a click where it already was was meant for what was there before. On the laptop
  where this was measured, the touchpad's taps and presses named no device, so they don't
  count there. Y still works.
- A click on No needs its press and release on No, from any device, also in the first
  second: a no is always possible.
- Another program could move the pointer onto Yes just as you click, or change how the pointer
  looks. The button under the pointer is lit, so you can see which one a click would hit.
- It protects against a program, or an AI model, that uses REX. It can't stop a harmful
  program that runs under your account and changes REX itself, or that makes its own
  changes without REX. A special driver could also imitate a keyboard.
- Another program could paint on the window itself. While another window is over it, only a
  no counts: no key and no click is a yes, and it can't be moved. But REX can't see paint.
  Windows Hello would help here.
- REX checks for a window over it in every pass of its loop, which waits 10 milliseconds
  between passes, and again at each key and at each click on Yes. A window that comes and goes
  between two checks is not seen. Each check in the loop that sees a window over it clears a
  code typed so far and starts the first second again, so that second ends a second after the
  last such check. If the pointer is on Yes at that check, it must leave Yes before a click
  counts. A key pressed while the window is not fully in view, other than a no, is dropped and
  does the same, except for the pointer. A click on Yes then is only refused.
- A Y held down from before the window came up doesn't count until it is let go: Windows says
  that Y is down when the window comes up. It doesn't say on which keyboard, so letting go of
  Y on any keyboard that Windows names ends that. A repeat of the held Y that comes in the
  window's first second is held for its own keyboard, and that keeps it from counting after
  another keyboard lets go of Y. If no repeat of it comes in that second (one way: Windows'
  slowest repeat delay, with Y pressed just before the window came up), a tap of Y on a
  second keyboard could end the hold, and the first keyboard's next repeat would count as a
  yes.
- Automated tests show that fake key presses are refused. In the tests that send fake keys to
  the real window, it is set so that no key counts, real ones too. So a person has to test a
  real answer with `python -m rex.approve` and `python -m rex.approve quick`.

How a change to files is tested without a yes: `rex.probe` runs it on a throwaway folder,
in a separate process that can't start another program. Windows runs that process at "low
integrity", so it can't write to your normal files. It could still write where Windows
marks folders for such programs, for example `AppData\LocalLow`. For Python code, REX's own
guard blocks that too, but the guard does not see calls made through pywin32 or ctypes.
The guard is there to catch mistakes in REX's own code, not code written to get around it.
It blocks Python's network use, but not network use by a Windows component. REX starts this
test process and each job's worker with Python's `-I`, so environment variables such as
PYTHONPATH, your own packages and the current folder don't change what they import.

A change to a setting, Bluetooth or a program is never tested this way. Its first real
change, made with your yes and then read back, counts as its test. If it fails after your
yes, REX saves only fixed words and the kind of error, such as "it failed after the yes
(OSError)". It never saves the error's own text, which could hold the setting from before.
An older REX did. The next time REX opens its database, such a reason is replaced by the
fixed words alone, without the kind of error.

Known limits of `rex.note`: its test uses a throwaway folder and never opens Notepad. REX
starts `notepad.exe` from the Windows folder, but Windows 11 may pass that on to the
Notepad app from the Store. REX looks at window titles for a few seconds for one
with the file's name, and keeps none of them. A title is a good sign, not proof.

Known limits of `rex.bluetooth` and `rex.theme`:

- The tests use made-up answers, because a test may not change a setting. So a real change
  is tested only when you make one.
- Windows offers its Bluetooth switch only through WinRT, so REX starts Windows PowerShell
  for it. The commands are fixed text in `rex/powershell.py`. Before your approval only the
  one that reads the state may run, and the guard compares its whole command line and its
  environment, which is one fixed variable.
- With more than one Bluetooth adapter, REX says it can't tell and changes nothing.
- Undo reads the setting again just before it writes. A change made between that read and
  the write is not seen. Nor can Undo tell a setting that was changed and changed back from
  one that nobody touched.
- After a switch to light or dark, a program that ignores Windows' message keeps its old
  colours until it restarts.

Known limits of `rex.update`:

- One real update was made, on one computer (25 December 2026): the installer package went
  from 1.3.128.0 to 1.3.210.0 and the launcher from 20.1.3 to 20.3.3. The refusals and
  errors were only tested with made-up answers from winget.
- It never accepts terms for you. If winget needs that, REX stops, shows winget's text and
  gives you the command to run yourself.
- The installer package that Windows lists and the launcher itself have separate version
  numbers. The real update changed both. When the launcher was started afterwards, it
  updated itself again, to 20.3.13, and Windows still lists 1.3.210.0.
- Epic must not be running. REX asks you to close it and never closes it itself.
- REX can't undo an update. It reads winget's English answers only, and stops at anything
  it does not expect.

Known limits of `rex.package`:

- One real install was made, on one computer (26 December 2026): orthix 0.4.0. The refusals
  and errors were only tested with a made-up page and made-up packages.
- It installs one exact version of one package, without the packages it depends on. So the
  package may not work when you use it. REX never imports it to find out.
- The author's name on PyPI is text that the uploader typed. REX also shows which PyPI
  accounts control the package.
- Before the install, REX stops if the package has a `.pth` file, `sitecustomize.py`,
  `usercustomize.py` or another top-level name, because those can run code when Python
  starts. It does not judge the package's own code, which runs once you import it.
- pip runs on the environment's Python while that is still empty. REX does not start that
  Python after the install.
- To undo an install, delete the folder yourself. REX never replaces it.

Known limits of `rex.front`, the box:

- The rules know the sentences that REX's author thought of. A sentence said in another way
  becomes a question or "no job fits".
- For files opened or changed, the rules read today, yesterday, weekdays, weeks and months.
  For hours, days or weeks, use "last", "past" or "previous" with a number from 1 to 999
  in digits or from one to thirty in words.
  "Last two weeks" and "past fortnight" include today and the preceding 13 days. "Last week"
  means Monday through Sunday. "Past week" ends today. Hours include both whole days at
  the ends of the interval. With only a date to count from, "last 24 hours" includes
  yesterday and today. "Last weekend" means the last completed Saturday and Sunday.
  "Over the weekend" and "at the weekend" work only on weekdays. "Since" reads from the
  named day to today. With just one end of a range after "before", "after", "until",
  "till", "thru" or "through", REX asks which days, as in "files opened thru last week".
- Write "18 March", "March 18", "18th March", "18 March 2026" or "2026-03-18". Without a
  year, the latest matching date through today wins. You can use the first three letters
  of a month, or "Sept", with or without a dot, as in "Aug. 14" or "3 Sept". A month
  needs a day number. Write weekdays in full.
- Ranges include both dates. Join them with "to", "thru", "through", "till", "until" or a
  dash, as in "from 10 to 14 April", "3 May till 8 May" or "Dec 2-6". You can also write
  "between 2 and 5 May". A year on the second date applies to both, allowing for New Year.
  "28 December to 2 January 2026" starts in 2025.
- Put paths with spaces in quotation marks. Without quotes, REX can read words after a
  common file ending, as in `D:\demo\app.py what classes does it have`. For a folder like
  `D:\toys\src` followed by "which language is it", REX checks that the folder exists and
  that adding more words gives no other path. It won't check a network drive or follow
  a link to another computer. When unsure, it asks for quotes. For files opened or changed,
  a date can follow the path directly, as in `files changed in D:\notes 18 March`.
- For size or version, REX looks for a scanned program by name, then by part of its name.
  A name like "Paint.NET" must match in full. "Update" in a name REX finds, such as
  "Microsoft Update Health Tools", is part of the name.
- Two folders joined by "and", such as `how big is "D:\backup" and Downloads`, give two
  buttons, one for each folder. Each side must be a path or a folder such as Downloads or
  Desktop. REX measures one at a time and starts neither by itself. The same folder named
  twice gives no second button.
- If no name matches, REX can suggest up to three names for one misspelled word, as in
  "how big is Staem". The first letter must match. REX counts letters added, lost or
  changed. It allows two changes if both words have at least five letters, one if the
  shorter has four, and none below four. It skips words it knows from its rules. The
  closest matches come first. You choose a button before anything starts.
- Words such as "don't", "do not", "not", "never", "cannot" or "without" stop a request,
  even in the text of a note. "Don't forget" and "dont forget" are allowed in the note's text.
- When you only ask for information, "can't", "cant" or "cannot" can come first or just
  after "I". The next word must be tell, remember, recall, find, see, figure, think, say
  or know. "Cant tell me if it is dark mode" and "I can't tell you if it is dark mode"
  both ask which mode is on. "You cant tell if it is dark mode" and "I can't tell you
  to switch to dark mode" both stop.
- These start nothing too: a mistyped "don't", such as "dotn" or "nto"; one glued to the next
  word, such as "dontturnon" or "nevermind"; and other ways to say no: "no" (but not before
  a number, after "or", or in "no hurry", "no rush", "no problem" and "no worries"), nope,
  nah, nobody, cancel, avoid, skip, refuse, "nothing should", "forget it", "forget that",
  "scratch that", "just kidding", "hold off", and "stop" before a word that ends in -ing,
  as in "stop turning on bluetooth" (but "stop using dark mode" asks for light mode). In
  the text of a note, a name after "called" or a path, one of these may be no "don't"
  ("visit notre dame"), so REX still offers the job there.
- A condition starts nothing either: "if", "when", "unless", "otherwise", "in case", "as soon
  as", "provided" and the like. REX says it can't do "if" yet and offers the jobs it read as
  buttons, one at a time. For a single question about Bluetooth or light or dark mode,
  "if" can mean "whether" after "check", "see", "say", "know", "tell me", "show me",
  "let me know", "do you know", "can you tell" or the "can't" phrases above.
  "Check if bluetooth is on" says the state. "Check if bluetooth is on and turn it off"
  starts nothing.
- A request that REX refuses for any reason here never starts a job by itself, not even one
  that only reads.
- When REX looks for the words above, a hidden character between two words, such as a
  zero-width space in pasted text, counts as a space everywhere but in a path. If only that
  reading is refused, REX shows its answer, with its own buttons. Commas,
  semicolons, underscores and hyphens between two words ("uninstall-it") count as a space
  too, except in a path, a note's own text and words in quotes ("file_not_found"). This is
  not so when REX picks a job: "turn" and "on" with a zero-width space between them are
  not read as "turn on". A soft hyphen is never a space: it only marks where a word may
  break, so "notable" with one after "not" is still "notable".
- A word REX can't do yet, split in two or three parts ("de-lete it", "un install chrome"),
  gets the same answer as the word typed whole. One switch asked both ways in one sentence
  ("turn bluetooth on, actually off", "switch to dark mode then turn it off", also with
  "thanks" or "for now" after it) gets the answer for two sentences that say so: REX names
  both jobs and offers neither. Where the rules read both ways in the sentence themselves,
  REX still asks which one, as for "turn bluetooth on and off" and "turn bluetooth on then
  turn bluetooth off". It offers light mode for "dark mode, can you turn that off", where it
  reads "that" as dark mode. A path is never read as a switch ("D:\bluetooth-off").
- The rules read English only. A "don't" or an "if" in Hindi or Marathi, such as "mat karo"
  or "agar", is not caught: REX may offer a button for the job, and a button still needs a
  press. Reading other languages is left to a model, which is not built yet.
- A request that names a password, a PIN, a passcode or credentials starts nothing, even in
  the text of a note or in a path, and the answer doesn't repeat what you typed. The box
  clears what you typed before it shows the answer, so it is no longer on the screen. These
  count too: the word inside another word ("wifipassword", "passwordless"), after "pass"
  ("pass word"), with spaces or dots between the letters ("p a s s w o r d"), with digits or
  signs for letters ("passw0rd", "p@ssword"), and one slip of a finger away ("pasword").
  Outside a path, so do "pw", "pwd", "creds", a one-time or card code ("otp", "o.t.p.",
  "totp", "one time code", "cvv", "cvc2", "mpin"), "p.i.n." or "p.w." spelled out, a key
  such as "api key", "api_key", "apikey", "ssh key" or "wifi key", a code such as
  "verification code", "otp code" or "two-factor code", a token such as "access token",
  "bearer token" or "authToken", a recovery or seed phrase, and an "api secret" or a
  "client secret". A token alone is no secret, as in "the blue token in the board game".
  So "pass code to it" is refused too. "pass" counts before "is", "was", "=" or ":" with a
  value of four or more characters that has a digit, as in "my pass is hunter2"; after "="
  with any value of four or more characters, as in "pass=letmein" (so "pass = fail" too); and
  after a word for a network or an account, such as "wifi", "network" or "email", with any
  value, as in "wifi pass: blue horse". It does not count after a word for a ticket, as in
  "my bus pass: 2024", or in "pass: fail". "pass" right before a value of four or more
  characters with a digit counts too ("the pass hunter2", "wifi pass 482913"), but not in a
  path, in quotes, before a file name ("pass 2024.txt") or joined to it by "_" or "-"
  ("pass_2024"). Digits typed in groups are one value ("pin is 12 34", "my code is 123 456"),
  but not groups of different sizes before a unit ("pin 2 100 mb file"). A PIN given with
  "pin" always counts, as in "pin is 4821", "pin no 4821" or "pin4821", and so does a code
  given with its value:
  digits glued to a one-time or card code ("otp482913", "cvv761"), or "my code" with "is",
  "was", "=", ":" or "to" and four or more digits ("set my code to 905214"). Without a
  value, "pin" counts only as a thing, as in "my pin", "pin code", "pin for my sim" or
  "pin 4821", and not when "taskbar" or "start" comes later in the sentence, as in "pin
  2024 to the taskbar". It does not count before a number of one to three digits ("pin 2
  apps", "use pin 2 on the board"), in "the pin tool", "a new pin window" or "my pins", or
  in a path. The rule looks only at these words, so some requests that name a PIN without
  giving one, such as "enter the pin", are not caught, and nor is a secret named in other
  words.
- A request to log in or sign in starts nothing either, and the box clears it the same
  way. The rule looks for "log in", "login", "log on", "logon", "sign in", "signin" and
  "sign on", in English only, as the order: at the start of a sentence, or after a word
  such as "to", "and", "then", "please" or "you" ("i need you to log in"). "to" or "into"
  after it counts too ("steam login to my account"), but not after a word such as "the" or
  "a" in the two-word forms ("copy the log into a note"). The same holds with "me", "us",
  "back" or "straight" inside ("log me in", "log us back into", "sign me straight in"), and
  for "get me logged in" and "get signed in". "with" or "using" before
  "account" counts anywhere, also with "my", "the", "this", "his", "her" or "their"
  between ("open chatgpt with account Demo User"), but not before a word such as
  "statements", "number" or "details" ("the folder with account statements"). A path,
  words in quotes and a note's own text are not looked at, so "save a note saying log in
  at 9" offers its note. "the login screen", "login.css" and "the log in D drive" are read
  as before. Other words for it, such as "with your account", "sign up" or a mistyped
  "lgoin", are not caught.
- It does one job at a time.
- Your words are dropped when the box closes and never written anywhere, except text that you
  ask REX to save in a file. Python can't promise that the computer's memory is wiped.
- For a level 1 change, a request typed in the box is its own yes. The box tells keys from a
  keyboard that Windows names from keys that a program sent, through Raw Input. But a program
  that starts REX's worker itself can say that a request was typed. So level 1 is only for
  changes that any program of yours could make anyway, without REX, and that REX can undo.
- Words from an input method (IME), pasted words, and keys from the on-screen keyboard count as
  not typed, so such a change gets the quick yes. A key counts only while the box's words
  have the keyboard, and a key whose check goes wrong counts as not typed. A click made
  before the box's buttons appeared doesn't count for them. Whether every key of every
  keyboard is matched has not been measured: `python -m rex.front keys` shows it, and starts
  no job.

Known limits of `rex.probe`:

- Eight of its 12 tests use made-up files, and four read this computer as it is. Windows
  Search and your real Recent list are not part of it, so a pass does not prove that those two
  work.

Known limits of "recent files":

- Windows keeps only the last time a file was opened or changed. A file you used last
  week and again today is not listed under last week.
- Not every program adds to the Recent folder, and Windows Search does not cover every
  drive.
- `--search` skips folders that programs fill, such as `node_modules` and `.git`, and
  says how many it skipped. It trusts the dates in Windows' folder listings, which can be
  out of date for a file with several names on disk (hard links).

Known limits of "what takes the most space":

- "Would free" is REX's own calculation. A test deletes a sandbox folder and checks that
  REX's next count is lower by exactly that much. It does not measure whether Windows'
  free space grew by the same amount.
- Folders that Windows does not let REX read are marked "at least".
- A whole drive takes a while. A 447,385-file drive took between 34 and 57 seconds.

Known limits of "structure":

- Python is exact, because Python's own parser reads the file.
- JavaScript and TypeScript are close, not exact, because REX uses text patterns. Checked
  against TypeScript's own parser on 111 real files, the counts or names matched for
  classes in 109 files, modules in 108, functions in 108 and awaits in 106.

Known limits of "this file":

- When a document is in a folder synced by OneDrive, Office reports a web address
  instead of a path, so REX asks. This was tested with a made-up address only.
- A file selected on the desktop is not read, so REX asks.
- When REX asks, it lists the choices, if there are any. You can pick one only in the box.

Known limits of "may REX interrupt now":

- A video playing in a normal window is not detected. Windows reports full-screen
  programs only.
- Do Not Disturb is not detected. With it switched on, Windows still answers that
  programs may interrupt.

Nothing else described below exists yet: no assistant, no model, no character and no
voice. That is stated plainly rather than hidden, because a project whose claim is
"it tells you the truth about your computer" cannot start by overselling itself.

Every number below was produced by running something on a real Windows 11 machine,
not estimated:

| What | Measured |
| --- | --- |
| Installed software | 391 registry entries, 340 distinct names, 96 programs, plus 186 Store packages (88 not framework or system) |
| COM type libraries | 393 registered IDs; 329 of 401 versions load |
| What Excel, Word and PowerPoint can be told to do | 22,358 commands listed in their type libraries (methods plus property reads and writes) |
| Time to identify the focused window and its process | 0.16 ms |
| Walking and summing a 395.9 MB program (1,777 files) | 448 ms |
| How wrong Windows' own reported program size was | 527,781 bytes |
| A 5,139,912-byte JavaScript file against REX's structure answer about it | 94,029 bytes, about 55 : 1 |

That sixth row is why REX measures instead of asking: the size field Windows shows
you is self-reported by the installer, and it was wrong.

REX also counts a file once when it has several names on disk (hard links). A plain
PowerShell sum counts it once per name. MB here means 1,048,576 bytes, as in File
Explorer:

| Install folder | REX | PowerShell sum | Extra names |
| --- | --- | --- | --- |
| Git | 345.1 MB | 405.8 MB | 88 |
| Docker Desktop | 2,495.3 MB | 2,568.5 MB | 1 |
| Copilot | 2,549.0 MB | 2,938.6 MB | 872 |

## Design rules

1. **Deterministic first, model last.** If a question has an exact answer available
   by looking it up, REX looks it up. Three of the four common questions about a
   file — its size, its language, its structure — need no AI at all.
2. **Try the reliable method first.** Native APIs and COM automation, then the
   accessibility tree, then screenshots and synthetic input as a last resort. Most
   agent projects start at the last one because it demos well. Today REX uses Windows' own
   calls, COM and the registry. It also starts other programs: PowerShell and winget, to
   read and to change; pip, to install; and Notepad, to open a note. It uses no
   accessibility tree, no screenshots and no synthetic input.
3. **The model never writes commands.** It selects from a registry of typed
   functions, each with a declared risk tier. The worst a bad model output can do
   is pick the wrong safe function. Today there is no model: fixed rules pick the job.
4. **Every write is followed by a read.** Success is verified against actual state,
   never assumed because a call returned without an error. Today not every write is read
   back. For example, REX doesn't read back every test result that it saves in its own
   database.
5. **Windows enforces the sandbox, not REX.** A program that polices its own
   permissions is trusting the thing being policed. Today Windows holds only the tests
   that `rex.probe` runs at low integrity. While a job reads or plans a change, REX's own
   Python guard sets its limits, as described above. While a change is made, the guard
   limits only the note, to the files it declared. Bluetooth, light or dark mode, the
   update and the install are made with no such limit.
6. **No general knowledge.** Every phone already answers trivia, free and better. A
   small local model would be confidently wrong, and one confident wrong answer
   teaches people to distrust the answers that are actually exact.

## Architecture

This is the planned design: six parts, and a request will pass through them in this order.
The last column says what of each part is built today.

| | Part | What it is for | Built today |
| --- | --- | --- | --- |
| 1 | Front | Always running. Shows the character, holds no logic | The box, `rex.front`. It runs only while you start it, and has no character |
| 2 | Knowledge store | Local database: every program, what it can do, the file index | Programs, their type libraries and commands, the jobs and their test results. No file index |
| 3 | Router | Lookup, calculation, or model? Most questions stop here | Fixed rules, `rex/router.py`. No model |
| 4 | Capability registry | Typed functions with declared risk tiers. The model selects; it never writes | Sixteen jobs in `rex/capabilities.py`, each with a risk tier and, for a change, an approval level |
| 5 | Workers | Short-lived processes, one per job, reporting status back | `rex/worker.py`: one process for each job |
| 6 | Gate | Nothing changes the machine without approval; destructive actions need Windows Hello | The approval window and its levels. No Windows Hello, so destructive jobs are refused |

## Next step

**Phase 3.5, part 2: a small model that runs on your computer.** This is specified, not built.
It will be used only for sentences that the fixed rules don't understand. Models are tested
on the same sentences first, and three have been so far (see `bench/run.py` below).

Built so far for it, with no model built in:

- Each answer records why it was given.
- `tests/expected.py` lists the right answers for the 32 test sentences, and `bench/score.py`
  scores an answer against that list without starting a job. An answer that would start a job
  right away although the request was refused counts as bad, even when the job is right.
- `bench/measure.py` times a job and reads its memory in a fresh process.
- `bench/phrases.py` puts the words that a model points to into one fixed sentence for each
  job, so that the rules, not the model, give the job's input. A program, package, folder or
  day can't be a piece of a path or of a file name, so "weigh My Downloads backup.zip" does
  not weigh Downloads.
- `bench/examples.py` holds example requests for each job and for no job. `bench/leaks.py`
  keeps them apart from the test sentences. `bench/threshold.py` sets the threshold on a
  quarter of them, kept apart, by a rule fixed before any model is run.
- `bench/spelling.py` checks a set of misspelled requests, `tests/spelling.py`, and turns each
  one into its right answer for the score. The words of an answer must stand in the request
  exactly, and an answer that the rules can't read is refused. The leak check keeps the
  examples apart from the set too. The set is not in the repository yet, so nothing from it is
  scored.
- `bench/matchers.py` holds the two other ways of reading a request: the nearest example
  request, and a local language model asked for a fixed JSON shape. Through Ollama the shape
  is also sent as the reply's required format; through transformers it is only described in
  the prompt. A request that the rules refuse never reaches them, and every reply is checked
  before it becomes a button. When a value in a reply is not in the request exactly, the bench
  looks for the words that were typed: first the same letters in other capitals, or with
  doubled backslashes made single; then the nearest run of words with the same first letter
  and only a few letters added, lost or changed (none under 4 letters, 1 under 6, 2 under 14,
  then 3). It uses those words only if they are found in one form. Otherwise the value stays,
  and the reply loses its buttons. The rules then check the typed words as they would check an
  exact copy. On, off, light and dark are never changed. This has been tested only with
  written replies, not yet with a model.
- `bench/ollama.py` starts a server of its own for the bench, with Ollama's cloud features off.
  It first sends a made-up request and checks that it shows up neither in the server's output
  nor in Ollama's folders (apart from its model files, under `models/blobs`), and once more
  before the server stops. The first time it sends it twice: on its own, and then the way a
  real request goes, with the bench's instructions and the JSON shape as the required format.
  It talks to the server only while every process listening on its port is one it started,
  listening on 127.0.0.1 alone. It refuses to start while another Ollama process is there,
  after waiting up to 5 seconds for one that was just ended, and names that refusal
  OllamaRunning. When it stops its server, it waits up to 15 seconds until every process of
  the server has ended, so that the next start finds none of them. If some are still there,
  that is an error, named NotEnded. With `--models <folder>`, the server keeps its models in that
  folder instead of Ollama's own. The folder must already be there, on a local drive, and
  reached without a link. It is checked like Ollama's own folders, apart from its blobs. A
  model's name may have one namespace, such as `name/model:tag`, but never a host. It is
  tested only with a stand-in: the real Ollama has not been started.
- `bench/run.py` runs only the matchers named on its command line. Each one is scored, timed
  and measured in fresh processes of its own; if the timing fails, its memory is not measured
  and the report says "not run". The report holds counts, fixed words and the sentences' ids,
  never their text, with the runtime beside each number. Ollama decides for itself where a
  model runs. With `--device cuda`, if its reading of the model in graphics memory is 0, the
  runtime says that the model ran on the processor. With no reading, it says that graphics use
  is unknown. A matcher whose package or model is not on this PC is skipped, and nothing is
  downloaded. On this PC it
  has run REX's rules and three local models: all-MiniLM-L6-v2 and multilingual-e5-small, on
  the graphics card and on the processor, and Qwen2.5-1.5B-Instruct, on the graphics card.
  None gave more right answers than the rules on the test sentences, and none is built into
  REX. Qwen, asked for the JSON shape through transformers, broke it in 6 of the 14 sentences
  that reach a model, so those replies gave no buttons.

The last part of Phase 2, a summary of what a file does, is the first part that needs a
language model. None is chosen yet.

Phase 0 settled the one architectural decision that cannot be retrofitted: the first
capability is a worker, not a blocking function. Adding concurrency later is then
just a scheduler, not a rewrite.

## Platform

Windows 11. 64-bit Python 3.11, pywin32. The box says so if it is started with 32-bit
Python. pywin32 must be in Python's own site-packages folder, because REX starts each job's
Python with `-I`, which leaves out your own packages, PYTHONPATH and other folders. pip puts
packages in your own folder by itself when it can't write to Python's, so run it from an
administrator prompt, or use a virtual environment. Every command that starts a job says so if
pywin32 is anywhere else. This was not tried with Python from the Microsoft Store.

The design depends on what Windows publishes about itself — the registry, COM, UI
Automation, the NTFS change journal — so it would not port cleanly to another
operating system. That is a deliberate trade.
