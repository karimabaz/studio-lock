"""The page's server as a process: is it there, start it, may it stay. It has a file of its own because every job looks here,
and loading the web server itself would cost each of them time."""
import contextlib
import os
import sys

from . import board, jobs, process, store, tickets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # the folder this version is in


def running(for_phones=False, on_screen=False):
    """What page.json says of the server that runs now, or None. One of a version that isn't used any more doesn't count: it
    is about to end. `for_phones`: only one that can answer phones, which takes a newer Python than the page does.
    `on_screen`: only one that can show the page's questions, which one that a job in a remote shell started can't."""
    said = store.read_json(store.path("page.json"))
    if not isinstance(said, dict) or not board.owner_lives(said) or is_replaced(said.get("root")):
        return None
    return said if (said.get("phones") or not for_phones) and (said.get("screen") or not on_screen) else None


def start():
    """Start the server in the background. Of several that start at once, one stays."""
    process.start_detached(tickets.RUNNER + ["_page"], store.make_folder(store.home()), jobs.placed_environment(), None)


def is_replaced(root):
    """Is another version than the one in this folder used now? versions/current.txt says so, as it does to the door. The
    versions before this one didn't say their folder: a server without one is theirs."""
    if not isinstance(root, str):
        return True
    around, name = os.path.split(root)
    if os.path.basename(around) != "versions":          # a version beside the door is used only without that file
        around, name = os.path.join(root, "versions"), None
    try:
        chosen = store.read_text(os.path.join(around, "current.txt")).split()
    except OSError:
        return False
    return bool(chosen) and chosen[0] != name


def keep_for_phones():
    """A paired phone finds this computer whenever it is on: when the server isn't there, after a restart for example, the
    next job starts it. A look at a few small files; the job never waits for it and never hears of trouble. Not from inside
    a job: the server would be one of its processes."""
    if sys.version_info < (3, 13) or os.environ.get(jobs.INSIDE):
        return
    with contextlib.suppress(Exception):
        from . import phone_state                       # here: a copy without Phone link has none
        if phone_state.has_phones() and not running(for_phones=True) and phone_state.may_write():
            from . import phone_server                  # only now: it takes time to load
            if not phone_server.why_not():
                start()
