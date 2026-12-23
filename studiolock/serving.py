"""The page's server as a process: is it there, start it, may it stay. It has a file of its own because every job looks here,
and loading the web server itself would cost each of them time."""
import contextlib
import os
import sys
import time

from . import board, jobs, process, store, tickets

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))      # the folder this version is in
TRIED = "server-tried.json"     # when a server was started last, until one answers phones
TRY_AGAIN_SECONDS = 600


def running(for_phones=False, on_screen=False):
    """What page.json says of the server that runs now, or None. One of a version that isn't used any more doesn't count: it
    is about to end. `for_phones`: only one that can answer phones, which takes a newer Python than the page does.
    `on_screen`: only one that can show the page's questions, which one that a job in a remote shell started can't."""
    said = store.read_json(store.path("page.json"))
    if not isinstance(said, dict) or not board.owner_lives(said) or is_replaced(said.get("root")):
        return None
    return said if (said.get("phones") or not for_phones) and (said.get("screen") or not on_screen) else None


def python_for_phones():
    """The Python whose server can answer phones: this one if it can, else Studio Lock's own if there is one: a whole Python
    in the folder `python` beside the door. None when there is neither. An older Python only looks for that file."""
    here = os.path.dirname(os.path.abspath(__file__))
    if not os.path.isfile(os.path.join(here, "phone_server.py")):       # a copy without Phone link
        return None
    if sys.version_info >= (3, 13):
        from . import phone_server                      # only here: it takes time to load
        if not phone_server.why_not():
            return sys.executable
    own = os.path.join(_door_folder(ROOT), "python", *(["python.exe"] if os.name == "nt" else ["bin", "python3"]))
    return own if os.path.isfile(own) else None


def start(python):
    """Start the server in the background on this Python. Returns its process. Of several that start at once, one stays.
    Raises ValueError when that Python can't be started."""
    store.write_json(store.path(TRIED), time.time())
    try:
        return process.start_detached([python] + tickets.RUNNER[1:] + ["_page"], store.make_folder(store.home()),
                                      jobs.placed_environment(), None)
    except OSError as error:
        raise ValueError("%s can't be started: %s" % (python, error))


def answer_phones():
    """Have a server that answers phones; the person asked for it."""
    if not running(for_phones=True):
        start(python_for_phones())


def _door_folder(root):
    """The folder of the studio_lock.py that starts the version in this folder."""
    around = os.path.dirname(root)
    return os.path.dirname(around) if os.path.basename(around) == "versions" else root


def is_replaced(root):
    """Is another version than the one in this folder used now? versions/current.txt says so, as it does to the door. The
    versions before this one didn't say their folder: a server without one is theirs."""
    if not isinstance(root, str):
        return True
    versions = os.path.join(_door_folder(root), "versions")
    try:
        chosen = store.read_text(os.path.join(versions, "current.txt")).split()
    except OSError:
        return False
    return bool(chosen) and os.path.join(versions, chosen[0]) != root   # (one beside the door is used only without that file)


def keep_for_phones():
    """A paired phone finds this computer whenever it is on: when the server isn't there, after a restart for example, the
    next job starts it. A look at a few small files, while the job runs already; it never hears of trouble. When a start came
    to nothing, no job tries again for 10 minutes. Not from inside a job: the server would be one of its processes."""
    if os.environ.get(jobs.INSIDE):
        return
    with contextlib.suppress(Exception):
        from . import phone_state                       # here: a copy without Phone link has none
        if phone_state.has_phones() and not running(for_phones=True) and not _tried_lately():
            python = python_for_phones()
            if python and phone_state.may_write():
                start(python)


def _tried_lately():
    """Was a server started in the last minutes that didn't come to answer phones? One that does takes the note away."""
    tried = store.read_json(store.path(TRIED))
    return isinstance(tried, float) and 0 <= time.time() - tried < TRY_AGAIN_SECONDS


def is_there():
    """The server says that it runs and answers phones: should it be gone later, the next job starts it at once."""
    store.remove(store.path(TRIED))
