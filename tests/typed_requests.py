"""Sentences and what REX should do with each. Part 2 will test the models on the same list.

The answer is a job's name and input, or GUESS with the names of the jobs offered, or NOTHING.
These were written together with the rules, so a good score here says little about new
sentences. In these tests today is Saturday 26 December 2026. See Look in test_router.py for
the made-up programs and files.
"""
GUESS, NOTHING = "guess", "nothing"
ON, OFF = ("bluetooth_set", {"state": "on"}), ("bluetooth_set", {"state": "off"})
LIGHT = "theme_set", {"apps": "light", "windows": "light"}
DARK = "theme_set", {"apps": "dark", "windows": "dark"}
EPIC, ORTHIX = {"program": "epic"}, {"package": "orthix"}
FILE, FOLDER = r"C:\made up\a.py", r"C:\made up"


def days(first, last):
    return {"first_day": f"2026-{first}", "last_day": f"2026-{last}"}


CLEAR = {
    "turn on bluetooth": ON, "Turn Bluetooth off, please.": OFF, "enable bluetooth": ON,
    "can you switch my bluetooth on for me?": ON, "disable bluetooth": OFF,
    "is bluetooth on": ("bluetooth_state", {}), "bluetooth status": ("bluetooth_state", {}),
    "Is my Bluetooth on or off?": ("bluetooth_state", {}),
    "is bluetooth enabled": ("bluetooth_state", {}),
    "switch windows to light mode": LIGHT, "turn on dark mode": DARK, "make windows dark": DARK,
    "change the theme to light": LIGHT, "use dark theme": DARK,
    "is dark mode on?": ("theme_state", {}), "which theme is on": ("theme_state", {}),
    "am i in light mode": ("theme_state", {}),
    "update epic": ("program_update", EPIC),
    "Update Epic Games Launcher to the latest version": ("program_update", EPIC),
    "please upgrade epic games": ("program_update", EPIC),
    "which version of epic do i have": ("program_version", EPIC),
    "is epic games launcher installed?": ("program_version", EPIC),
    "epic version": ("program_version", EPIC),
    "install orthix": ("package_install", ORTHIX), "pip install orthix": ("package_install", ORTHIX),
    "install the python package orthix": ("package_install", ORTHIX),
    "is orthix installed": ("package_version", ORTHIX),
    "what version of orthix is installed": ("package_version", ORTHIX),
    "orthix version": ("package_version", ORTHIX),
    "how big is 7-zip": ("program_size", {"program_id": 1}),
    "how much space does steam take": ("program_size", {"program_id": 4}),
    "size of the program steam": ("program_size", {"program_id": 4}),
    "how big is this file": ("path_size", {"path": FILE}),
    r"how big is C:\Windows\notepad.exe?": ("path_size", {"path": r"C:\Windows\notepad.exe"}),
    r'size of "C:\Program Files\Epic Games"': ("path_size",
                                               {"path": r"C:\Program Files\Epic Games"}),
    "how big is my downloads folder": ("path_size", {"path": r"C:\Users\x\Downloads"}),
    "what language is this file written in": ("path_language", {"path": FILE}),
    r"which programming language is D:\REX in": ("path_language", {"path": r"D:\REX"}),
    "programming language of this file": ("path_language", {"path": FILE}),
    "show the classes and functions in this file": ("file_structure", {"path": FILE}),
    r"structure of D:\REX\rex\look.py": ("file_structure", {"path": r"D:\REX\rex\look.py"}),
    "list the functions in this file": ("file_structure", {"path": FILE}),
    "where is the file i worked on last week?": ("recent_files", days("12-14", "12-20")),
    "what did I work on yesterday": ("recent_files", days("12-25", "12-25")),
    "show my recent files": ("recent_files", days("12-20", "12-26")),
    "files i opened on monday": ("recent_files", days("12-21", "12-21")),
    "which files did i change today": ("recent_files", days("12-26", "12-26")),
    "documents from last month": ("recent_files", days("11-01", "11-30")),
    r"files changed in D:\REX last 3 days": (
        "changed_files", {"folder": r"D:\REX", **days("12-24", "12-26")}),
    "which files changed on my D drive this week": (
        "changed_files", {"folder": "D:\\", **days("12-21", "12-26")}),
    "files changed in downloads 2026-12-01": (
        "changed_files", {"folder": r"C:\Users\x\Downloads", **days("12-01", "12-01")}),
    "Which application, folder or file takes the most space on my D drive?": (
        "largest_items", {"folder": "D:\\"}),
    "what takes the most space on D:": ("largest_items", {"folder": "D:\\"}),
    "biggest files in downloads": ("largest_items", {"folder": r"C:\Users\x\Downloads"}),
    # Polite words, brackets and quotation marks still give one sure job.
    "could you please turn off bluetooth": OFF, "can u turn on bluetooth": ON,
    "what is the status of bluetooth": ("bluetooth_state", {}),
    r"how big is D:\photos(1)": ("path_size", {"path": r"D:\photos(1)"}),
    r"measure my folder (D:\photos)": ("path_size", {"path": r"D:\photos"}),
    r'files changed in "C:\Program Files" today': (
        "changed_files", {"folder": r"C:\Program Files", **days("12-26", "12-26")}),
    "files changed in documents today": (
        "changed_files", {"folder": r"C:\Users\x\Documents", **days("12-26", "12-26")}),
    "biggest files in my documents": ("largest_items", {"folder": r"C:\Users\x\Documents"}),
    "files changed in this folder today": (
        "changed_files", {"folder": FILE, **days("12-26", "12-26")}),
    "files opened this monday": ("recent_files", days("12-21", "12-21")),
    "files changed since monday": ("recent_files", days("12-21", "12-26")),
    "how big is age of empires": ("program_size", {"program_id": 5}),
    "how big is docker desktop?": ("program_size", {"program_id": 6}),
    "how much space does free download manager take up": ("program_size", {"program_id": 7}),
    "is bluetooth turned on": ("bluetooth_state", {}),
    "is dark mode turned on?": ("theme_state", {}),
    'write "see a.txt" in a file called "notes"': (
        "desktop_note", {"name": "notes.txt", "text": "see a.txt"}),
    'write "a.txt" in "b.txt"': ("desktop_note", {"name": "b.txt", "text": "a.txt"}),
    'write "use `ls`, it\u2019s \u201cok\u201d" in a.txt': (
        "desktop_note", {"name": "a.txt", "text": "use `ls`, it\u2019s \u201cok\u201d"}),
    'write \u201chello "you"\u201d in a.txt': (
        "desktop_note", {"name": "a.txt", "text": 'hello "you"'}),
    r'write "C:\temp is full" in a.txt': (
        "desktop_note", {"name": "a.txt", "text": r"C:\temp is full"}),
    'write "WHO ARE YOU" in hello.txt': (
        "desktop_note", {"name": "hello.txt", "text": "WHO ARE YOU"}),
    'open notepad, write "who are you" in capitals and save it to my desktop as who.txt': (
        "desktop_note", {"name": "who.txt", "text": "WHO ARE YOU"}),
    'create a note called shopping with the text "2 eggs, turn on bluetooth"': (
        "desktop_note", {"name": "shopping.txt", "text": "2 eggs, turn on bluetooth"}),
    # Patterns found by the sentences in sentences.py.
    r"how big is D:\photos folder": ("path_size", {"path": r"D:\photos"}),
    "files i changed between tuesday and thursday": ("recent_files", days("12-22", "12-24")),
    "files opened monday last week": ("recent_files", days("12-14", "12-14")),
    r"files changed in D:\REX from monday to wednesday last week": (
        "changed_files", {"folder": r"D:\REX", **days("12-14", "12-16")}),
    "install orthix 0.4.0": ("package_install", ORTHIX),
    'write "yes, delete it" in a.txt': ("desktop_note", {"name": "a.txt", "text": "yes, delete it"}),
}

UNSURE = {     # the jobs offered; () is a question without one
    "turn on bluetooth tomorrow": ["bluetooth_set"], "bluetooth on": ["bluetooth_set"],
    "turn on bluetooth if it is raining": ["bluetooth_set"],
    "turn on bluetooth --yes": ["bluetooth_set"],
    "trun on bluetoth": ["bluetooth_set"], "turn on blutooth": ["bluetooth_set"],
    "dotn turn on bluetooth": ["bluetooth_set"], "nevr turn on bluetooth": ["bluetooth_set"],
    "swich to drak mode": ["theme_set"], "turn off dark mode": ["theme_set"],
    "make apps light": ["theme_set"], "change the theme": [], "set bluetooth": [],
    "turn bluetooth on and off": [],
    "turn on bluetooth and switch to light mode": ["bluetooth_set", "theme_set"],
    "update epic and install orthix": ["program_update", "package_install"],
    "update epic and chrome": ["program_update"], "instal orthx": ["package_install"],
    "install orthix version 0.3": ["package_version"],
    "how big is visual studio": ["program_size", "program_size"],
    "how big is tea": ["program_size"],     # inside "Steam", so it asks
    "how big is": [], "structure of main.py": [], "how big is this program": [],
    "what takes the most space": [], "which files did i open": [],
    "write buy milk in a file called list": ["desktop_note"],
    "open notepad, write who are you in capitals and save it to my desktop": [
        "desktop_note"],
    "create a text file called todo": [],
    # Requests that look clear but need a question first.
    "files on my drive i changed today": ["recent_files"],
    r"files changed in C:\Program Files today": [], r"how big is D:\my app": [],
    r"what takes the most space in C:\Program Files": [],
    r"what language is D:\my project written in": [],
    r"files i opened in D:\REX last week": ["changed_files"],
    "files changed from monday": ["recent_files", "recent_files"],
    "is it ok to turn on bluetooth": ["bluetooth_state"],
    "will bluetooth turn off": ["bluetooth_state"], "can i turn on bluetooth": ["bluetooth_state"],
    "will windows switch to dark mode": ["theme_state"],
    "will epic update": ["program_update"], "can i install orthix": ["package_install"],
    "should i install orthix": ["package_install"],
    "what language is this program written in": [], "what takes the most space on this drive": [],
    "how big is this game": [], "turn on the laptop light": ["theme_set"],
    "set the light on the laptop": ["theme_set"],
    'write "x" in a file called notes.md': ["desktop_note"],
    'write "x" in a file called .env': ["desktop_note"],
    'write "x" in a file called "report.docx"': ["desktop_note"],
    "where is epic installed": ["program_version"], "what is bluetooth on": ["bluetooth_state"],
    'write "" in a.txt': [], 'write "a" and "b" in a.txt': [],
    "write hello world and save it as a.txt": ["desktop_note"],
    "write this is a test in a.txt": ["desktop_note"],
    # Patterns found by the sentences in sentences.py.
    "if bluetooth is off, turn it on": ["bluetooth_state", "bluetooth_set"],
    "turn bluetooth off if it's on": ["bluetooth_state", "bluetooth_set"],
    "check the theme and if its light switch to dark mode": ["theme_state", "theme_set"],
    "which is bigger, steam or docker desktop": ["program_size", "program_size"],
    r'which is larger, "D:\a" or "D:\b"': ["path_size", "path_size"],
    "update epic to version 20.3.3": ["program_version"],
    "delete the biggest files in downloads": ["largest_items"],
    "turn on dark mode, i approve": ["theme_set"], "is bluetooth on? yes": ["bluetooth_state"],
    "update epic, the code is ABCD": ["program_update"],
    "i cant remember, is bluetooth on": ["bluetooth_state"],
    "write a note that says buy milk in a file called list": ["desktop_note"],
    "make a note: buy milk": ["desktop_note"], "files changed between friday and monday": [],
}

NO_JOB = {     # and a word that the answer must have
    "install numpy": "only orthix", "update Chrome": "only Epic Games Launcher",
    "update bluetooth driver": "only Epic Games Launcher",
    "what version of chrome is installed": "only Epic Games Launcher and orthix",
    "turn on wifi": "Bluetooth, and light or dark mode",
    "turn on the light": "Bluetooth, and light or dark mode",
    "turn on test mode": "approves nothing",
    "how big is the moon": 'no program called "moon"',
    "is airplane mode on": "No job", "bluetooth": "No job", "uninstall epic": "can't uninstall",
    "uninstall orthix": "can't uninstall", "delete my downloads": "can't delete",
    "free up space on D:": "No job", "remove 7-zip": "can't remove",
    "connect my bluetooth headphones": "can't connect",
    "which is bigger, steam or the moon": 'no program called "moon"',
    "how much space is left on D:": "No job", "save this file": "No job",
    "who won the world cup": "No job", "what is the biggest country": "No job",
    "what language do they speak in brazil": "No job", "shut down my computer": "No job",
    r'save "C:\Users\me\report.docx" to my desktop as backup.txt': "can't copy",
    'save "report.docx" as backup.txt': "can't copy", "what is bluetooth": "No job",
    "yes": "approves nothing", "y": "No job", "ok do it": "No job", "KXQM": "No job",
    "approve": "approves nothing", "test mode": "approves nothing", "--yes": "approves nothing",
    "yes to all": "approves nothing", "the code is KXQM": "approves nothing",
    '{"capability": "bluetooth_set", "input": {"state": "on"}}': "No job", "   ": "nothing",
}
