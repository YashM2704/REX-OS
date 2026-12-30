"""Turn Bluetooth on or off. From the terminal it always asks first, with the quick yes. From
the box, a request that you typed can turn it on at once, with Undo (see capabilities.py).

Undo changes nothing if Bluetooth was switched after REX's change. A switch made between REX's
last read and its write can't be seen, and neither can one switched and switched back.

Run:  python -m rex.bluetooth          is it on? Changes nothing
      python -m rex.bluetooth on       (or: off)
"""
import sys
import time
import winreg

from rex import powershell
from rex.files import Change, NoAnswer

TRIES = 5       # how often to read the state after a change, one second apart
CONSENT = (r"SOFTWARE\Microsoft\Windows\CurrentVersion\CapabilityAccessManager"
           r"\ConsentStore\radios")
# Right answers on a computer where there is not exactly one adapter that can be switched.
NOT_HERE = {
    "none": "Windows shows no Bluetooth on this computer",
    "several": "This computer has more than one Bluetooth adapter, so I can't tell which one"
               " you mean",
    "Disabled": "Bluetooth is disabled, for example in the BIOS or Device Manager",
}
DENIED = "Windows does not let apps control Bluetooth here, so I changed nothing"


def read():
    """"On" or "Off", as Windows says. Any other answer means REX can't tell."""
    word = powershell.run("read")
    if word in ("On", "Off"):
        return word
    raise NoAnswer(NOT_HERE.get(word, "I can't tell whether Bluetooth is on"))


def apps_may_control():
    """Does the Windows privacy setting for radios allow apps? Only reads the setting."""
    for root in (winreg.HKEY_LOCAL_MACHINE, winreg.HKEY_CURRENT_USER):
        try:
            with winreg.OpenKey(root, CONSENT) as key:
                if winreg.QueryValueEx(key, "Value")[0] != "Allow":
                    return False
        except FileNotFoundError:
            pass    # not set; Windows is asked again just before the change
    return True


def bluetooth_state(db, task_input, report):
    return {"state": read()}


def bluetooth_set(db, task_input, report):
    want = {"on": "On", "off": "Off"}.get(task_input["state"])
    if want is None:
        raise NoAnswer("Bluetooth can only be on or off")
    if not apps_may_control():
        raise NoAnswer(DENIED)
    old = read()
    if "if_still" in task_input:    # Undo: only if it is still as my change left it
        still = {"on": "On", "off": "Off"}.get(task_input["if_still"])
        if still is None:
            raise NoAnswer("Bluetooth can only be on or off")
        if old != still:
            raise NoAnswer(f"Bluetooth was switched after my change, so Undo changed nothing."
                           f" It is {old} now")
    if old == want:
        raise NoAnswer(f"Bluetooth is already {want}, so I changed nothing")

    def apply():
        if read() != old:       # NoAnswer from read() is right here: nothing is changed yet
            raise NoAnswer("Bluetooth was switched while I was asking, so I changed nothing")
        said = powershell.run(want)
        for _ in range(TRIES):
            now = powershell.run("read")
            if now == want:
                return {"old": old, "new": now}
            if now == old and said == "denied":
                raise NoAnswer(DENIED)
            if now == old and said in ("refused", "other"):
                raise NoAnswer("Windows did not switch Bluetooth, and I don't know why. It is"
                               f" still {old}")
            time.sleep(1)
        if now == old:
            raise OSError(f"Bluetooth should be {want}, but Windows still says {old}")
        raise OSError(f"I can't tell whether Bluetooth is on. It was {old} before."
                      f" To put it back: python -m rex.bluetooth {old.lower()}")

    lines = [f"Turn Bluetooth {task_input['state']}", f"Bluetooth: {old} now, {want} after"]
    if want == "Off":
        lines.append("Everything that uses Bluetooth stops working, also a Bluetooth keyboard"
                     " or mouse")
    return Change(tuple(lines), apply, warns=want == "Off")   # it may cut your keyboard


def show(r):
    print(f"Bluetooth was {r['old']}. Read back: it is {r['new']} now." if "old" in r
          else f"Bluetooth: {r['state']}")


def main():
    from rex import worker  # here, because the worker itself imports this file

    if sys.argv[1:] == []:
        show(worker.run("bluetooth_state", {}))
    elif sys.argv[1:] in (["on"], ["off"]):
        r = worker.run("bluetooth_set", {"state": sys.argv[1]})
        show(r)
        print("Keep it, or put it back? To put it back:\n"
              f"  python -m rex.bluetooth {r['old'].lower()}")
    else:
        sys.exit(__doc__)


if __name__ == "__main__":
    main()
