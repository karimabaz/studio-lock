"""The person's switch, and the question on their own screen. An agent runs as the person, so anything that gives agents
more room (going back to normal, moving a job, breaking or mending the glass) needs a Yes in a box only a person sees.
"""
import datetime
import os
import re
import shutil
import subprocess
import sys

from . import board, store

ORDER = ("normal", "using", "paused", "glass")          # from the most room for agents to none
ANSWER_SECONDS = 60
QUESTIONS = {"break": "Break the glass? This stops every job Studio Lock started, and nothing starts until you restore it.",
             "restore": "Mend the glass and let agents start jobs again?", "switch": "Give agents more room again?",
             "move": "Let the open Studio Lock page move and resume jobs? (Until you close it.)",
             "phone_on": "Turn on Phone link? The phones you paired can then see this computer's jobs from your own network.",
             "pair": "Pair a phone? This turns on Phone link and shows a code that lets one phone in.\n\nClick No if you didn't "
                     "ask for this just now, or if the place where you asked doesn't show the number %d."}


# ---------------------------------------------------------------- the switch

def switch():
    """{"mode": normal, using, paused or glass (broken), "set": when, "until": when it ends by itself or None}. Two files can
    hold it, this version's and the one the B7 kit uses; the stricter counts."""
    found = [_read(file_path) for file_path in _files()]
    if os.path.lexists(_glass_file()):                  # its being there is the sign, whatever it says
        said = store.read_json(_glass_file())
        found.append({"mode": "glass", "set": said.get("since") if isinstance(said, dict) else None, "until": None})
    return max(found, key=lambda one: ORDER.index(one["mode"]))


def turn(mode, hours, agrees, by="the person"):
    """Turn the switch to normal, using or paused, for some hours or until it is turned again. Whatever would let any job
    start sooner than now needs `agrees()`, the person's Yes. Returns whether it was turned."""
    if hours is not None and not 0 < hours <= 10000:
        raise ValueError("--hours takes a number above 0")
    until = None if hours is None or mode == "normal" else (
        datetime.datetime.now().astimezone() + datetime.timedelta(hours=hours)).isoformat()
    with board.locked(lock=store.path("switch.lock")):  # nothing may change between the look and the turn
        if not gives_room(mode, until):
            set_switch(mode, until, by)
            return True
    if not agrees():
        return False
    set_switch(mode, until, by)
    return True


def set_switch(mode, until=None, by="the person"):
    """Write the switch, without asking."""
    for file_path in _files():
        store.write_json(file_path, {"mode": mode, "set": store.now_text(), "until": until, "by": by})
    store.add_history("mode", mode=mode, until=until, by=by)


def turned_by():
    """Who turned the switch last: "the person", or one of their phones ("phone: Pixel 8")."""
    said = store.read_json(store.path("mode.json"))
    return store.clean_name(said.get("by") if isinstance(said, dict) and said.get("by") else "the person")


def break_glass():
    store.write_json(_glass_file(), {"since": store.now_text()})
    set_switch("paused")                                # an older version, which doesn't know the glass, obeys this
    store.add_history("glass", state="broken")


def restore_glass():
    set_switch("normal")
    store.remove(_glass_file())
    store.add_history("glass", state="whole")


def gives_room(mode, until=None):
    """Would turning the switch to this let any job start sooner than it can now? Also by ending earlier: a stricter mode
    that runs out in a second would otherwise undo one the person set for good."""
    now = switch()
    if now["mode"] == "normal":
        return False
    if ORDER.index(mode) < ORDER.index(now["mode"]):
        return True
    return until is not None and (now["until"] is None or store.seconds_since(until) > store.seconds_since(now["until"]))


def _files():
    return [name for name in (store.path("mode.json"), os.environ.get("STUDIO_LOCK_OWNER_FILE")) if name]


def _glass_file():
    return store.path("glass.json")


def _read(file_path):
    said = store.read_json(file_path)
    said = said if isinstance(said, dict) and said.get("mode") in ("using", "paused") else {}
    left = store.seconds_since(said["until"]) if said.get("until") else None
    if not said or left is not None and left > 0:
        return {"mode": "normal", "set": None, "until": None}
    return {"mode": said["mode"], "set": said.get("set"), "until": said.get("until")}


# ---------------------------------------------------------------- the question on the person's screen

def says_yes(question):
    """Ask in a box on the person's own screen, with No as the default. True only for a Yes; False for a No or no answer;
    None when there is no screen to ask on."""
    if not has_screen():
        return None
    try:
        if os.name == "nt":
            return _ask_windows(question)
        return _ask_mac(question) if sys.platform == "darwin" else _ask_linux(question)
    except (OSError, AttributeError, subprocess.SubprocessError):
        return None


def has_screen():
    """Can a box of this program be seen? Not when a service or a remote shell started it, which stays so as long as it runs.
    On Linux that is looked up for each question instead."""
    if os.name == "nt":
        import ctypes
        session = ctypes.c_ulong()
        return bool(ctypes.WinDLL("kernel32").ProcessIdToSessionId(os.getpid(), ctypes.byref(session)) and session.value)
    return sys.platform != "darwin" or not os.environ.get("SSH_CONNECTION")


def _ask_windows(question):
    import ctypes
    from ctypes import wintypes
    ask = ctypes.WinDLL("user32").MessageBoxTimeoutW
    ask.argtypes = [wintypes.HWND, wintypes.LPCWSTR, wintypes.LPCWSTR, wintypes.UINT, wintypes.WORD, wintypes.DWORD]
    yes_no, question_mark, second_is_default, on_top = 0x4, 0x20, 0x100, 0x40000
    answer = ask(None, question, "Studio Lock", yes_no | question_mark | second_is_default | on_top, 0,
                 1000 * ANSWER_SECONDS)
    return None if answer == 0 else answer == 6


MAC_BOX = ('on run argv\nset answer to display dialog (item 1 of argv) with title "Studio Lock" buttons {"No", "Yes"} '
           'default button "No" giving up after %d\nreturn button returned of answer\nend run' % ANSWER_SECONDS)


def _ask_mac(question):
    done = _run(["/usr/bin/osascript", "-e", MAC_BOX, question])
    return done.stdout.strip() == b"Yes" if done.returncode == 0 else None


def _ask_linux(question):
    zenity = next((name for name in ("/usr/bin/zenity", "/bin/zenity") if os.path.isfile(name)), None)
    screen = _linux_screen()
    if not zenity or not screen:
        return None
    done = _run([zenity, "--question", "--title=Studio Lock", "--no-markup", "--default-cancel", "--ok-label=Yes",
                 "--cancel-label=No", "--timeout=%d" % ANSWER_SECONDS, "--text=" + question], env=screen)
    if done.returncode == 1 and re.search(rb"display|wayland", done.stderr, re.I):
        return None                                     # it never opened
    return {0: True, 1: False, 5: False}.get(done.returncode)


def _linux_screen():
    """The environment of the person's own graphical session, as the system's login service knows it: an agent can start a
    screen of its own that nobody sees, so what this process was given is not used."""
    tool = shutil.which("loginctl", path="/usr/bin:/bin")
    runtime = "/run/user/%d" % os.getuid()
    if not tool or not os.path.isdir(runtime):
        return None
    name = _properties(_run([tool, "show-user", str(os.getuid()), "-p", "Display"])).get("Display")
    if not name:
        return None
    session = _properties(_run([tool, "show-session", name, "-p", "Type", "-p", "Remote", "-p", "Active", "-p",
                                "Display"]))
    if session.get("Remote") != "no" or session.get("Active") != "yes" or session.get("Type") not in ("x11", "wayland"):
        return None
    screen = {"HOME": os.path.expanduser("~"), "PATH": "/usr/bin:/bin", "XDG_RUNTIME_DIR": runtime,
              "DBUS_SESSION_BUS_ADDRESS": "unix:path=%s/bus" % runtime}
    if session["Type"] == "wayland":
        screen["WAYLAND_DISPLAY"] = "wayland-0"
    if session.get("Display"):
        screen["DISPLAY"] = session["Display"]
    return screen


def _properties(done):
    return dict(line.split("=", 1) for line in done.stdout.decode("utf-8", "replace").splitlines() if "=" in line)


def _run(command, **options):
    return subprocess.run(command, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE,
                          timeout=ANSWER_SECONDS + 15, **options)
