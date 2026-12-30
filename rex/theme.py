"""Switch Windows between light and dark mode. From the terminal it always asks first, with
the quick yes. From the box, a request that you typed can switch it at once, with Undo.

Windows keeps two values: one for apps, one for its own parts such as the taskbar. Undo changes
nothing if either was changed after REX's change. A change made between REX's last read and its
write can't be seen, and neither can one changed and changed back.

Run:  python -m rex.theme                 which one is on? Changes nothing
      python -m rex.theme light           both light (or: dark)
      python -m rex.theme light dark      apps light, Windows dark
"""
import sys
import winreg

import win32con
import win32gui

from rex.files import Change, NoAnswer

KEY = r"Software\Microsoft\Windows\CurrentVersion\Themes\Personalize"
NOT_SET = "Windows has no light or dark setting saved here, so I can't tell"
NAMES = {"apps": "AppsUseLightTheme", "windows": "SystemUsesLightTheme"}
WORDS = ("dark", "light")       # the value 0 means dark, 1 means light


def read():
    """The two values as Windows has them now, for example {"apps": 0, "windows": 0}."""
    values = {}
    try:
        with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY) as key:
            for which, name in NAMES.items():
                value, kind = winreg.QueryValueEx(key, name)
                if kind != winreg.REG_DWORD or value not in (0, 1):
                    raise NoAnswer(f"I can't tell what {name} means here")
                values[which] = value
    except FileNotFoundError:
        raise NoAnswer(NOT_SET)
    return values


def tell_windows():
    """Tell every open window that the setting changed.

    Windows does not say which windows took notice, so REX can't tell either.
    """
    try:
        win32gui.SendMessageTimeout(win32con.HWND_BROADCAST, win32con.WM_SETTINGCHANGE, 0,
                                    "ImmersiveColorSet", win32con.SMTO_ABORTIFHUNG, 1000)
    except win32gui.error:
        pass    # the two values are saved all the same, and they are read back


def theme_state(db, task_input, report):
    return {which: WORDS[value] for which, value in read().items()}


def theme_set(db, task_input, report):
    if not all(task_input[which] in WORDS for which in NAMES):
        raise NoAnswer("Each one can only be light or dark")
    want = {which: WORDS.index(task_input[which]) for which in NAMES}
    old = read()
    if "if_still" in task_input:    # Undo: only if both are still as my change left them
        still = task_input["if_still"]
        if set(still) != set(NAMES) or not all(still[which] in WORDS for which in NAMES):
            raise NoAnswer("Each one can only be light or dark")
        if old != {which: WORDS.index(still[which]) for which in NAMES}:
            raise NoAnswer(f"Light or dark mode was changed after my change, so Undo changed"
                           f" nothing. Apps are {WORDS[old['apps']]} and Windows is"
                           f" {WORDS[old['windows']]} now")
    if old == want:
        raise NoAnswer("Windows is set that way already, so I changed nothing")

    def apply():
        if read() != old:
            raise NoAnswer("The setting was changed while I was asking, so I changed nothing")
        try:
            with winreg.OpenKey(winreg.HKEY_CURRENT_USER, KEY, 0, winreg.KEY_SET_VALUE) as key:
                for which, name in NAMES.items():
                    winreg.SetValueEx(key, name, 0, winreg.REG_DWORD, want[which])
            tell_windows()
            now = read()
            if now != want:
                raise OSError(f"the values should be {want}, but Windows has {now}")
        except (OSError, NoAnswer) as error:    # "no answer" would mean: nothing changed
            before = [WORDS[old[which]] for which in NAMES]
            raise OSError(f"{error}. Before, apps were {before[0]} and Windows was {before[1]}."
                          f" To put it back: python -m rex.theme {before[0]} {before[1]}")
        return {"old": {which: WORDS[value] for which, value in old.items()},
                "new": {which: WORDS[value] for which, value in now.items()}}

    return Change(("Change light or dark mode", *(
        f"{name}: {old[which]} ({WORDS[old[which]]}) now,"
        f" {want[which]} ({WORDS[want[which]]}) after" for which, name in NAMES.items())), apply)


def show(r):
    if "old" not in r:
        print(f"Apps: {r['apps']}. Windows: {r['windows']}.")
        return
    print(f"Read back: apps {r['new']['apps']}, Windows {r['new']['windows']}.")
    print("Some open programs may keep the old colours until you start them again.")


def main():
    from rex import worker  # here, because the worker itself imports this file

    words = sys.argv[1:]
    if not words:
        show(worker.run("theme_state", {}))
    elif len(words) <= 2 and set(words) <= set(WORDS):
        r = worker.run("theme_set", {"apps": words[0], "windows": words[-1]})
        show(r)
        print("Keep it, or put it back? To put it back:\n"
              f"  python -m rex.theme {r['old']['apps']} {r['old']['windows']}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
