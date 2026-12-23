"""The board: one small file that says who runs and who waits, changed only under one short lock.

A running job's entry is a booking, a waiting job's an ask. The lock is a file that names its holder; it is taken from a
holder only when that process is gone, never by age. The file's shape is the one Studio Lock 3 and 4 use (each job under
both its older and newer names), so any version can read what another wrote.
"""
import contextlib
import errno
import json
import os
import secrets
import time

from . import process, store

ASK_KEPT_MINUTES = 30           # an agent that got "not yet" and asks again within this time has its old place
_NAMES = (("owner", "app"), ("type", "task_type"))
_BOOT = "/proc/sys/kernel/random/boot_id"


class BoardError(Exception):
    """The board can't be used now. `kind`: "busy" (someone else holds it), "access" (this process may not write there),
    "damaged", or "disk"."""

    def __init__(self, message, kind="busy"):
        super().__init__(message)
        self.kind = kind


# ---------------------------------------------------------------- the lock

@contextlib.contextmanager
def locked(wait=30.0, lock=None):
    """Hold the board: nobody else changes it meanwhile. Raises BoardError when it can't be had in `wait` seconds.
    `lock`: another file that is a lock of the same kind."""
    lock, until = lock or store.board_path() + ".lock", time.monotonic() + wait
    mine = "%d %s %s" % (os.getpid(), secrets.token_hex(16), process.start_time(os.getpid()))
    refused_since = None
    while True:
        try:
            if _put(lock, mine):
                break
            refused_since = None
            _free_if_abandoned(lock)
        except OSError as error:
            problem = trouble(error)
            if problem.kind != "access":
                raise problem
            refused_since = refused_since or time.monotonic()       # Windows refuses for a moment now and then, a
            if time.monotonic() - refused_since > min(2.0, wait):   # sandbox always
                raise problem
        if time.monotonic() > until:
            raise BoardError("another program is changing the board (waited %.0f seconds)" % wait)
        time.sleep(0.01 + 0.03 * secrets.randbelow(100) / 100)
    try:
        yield
    finally:
        _give_back(lock, mine)


def _put(lock, text):
    """Make the lock file with its holder already named in it. False when there is one."""
    part = "%s.%s" % (lock, secrets.token_hex(6))
    store.make_folder(os.path.dirname(lock))
    with open(store.create(part), "w") as file:
        file.write(text)
    try:
        if os.name == "nt":
            os.rename(part, lock)                       # there it never replaces a file
        else:
            os.link(part, lock)
        return True
    except FileExistsError:
        return False
    finally:
        store.remove(part)


_LEFT_BEHIND = set()            # locks of this very program that Windows wouldn't let it remove in time


def _give_back(lock, mine):
    """The holder removes its own lock. Nobody takes the lock of a running program away, so once it is seen to be `mine` it
    stays so. When Windows refuses for seconds, it is written down here and removed by the next look at the board."""
    until = time.monotonic() + 5
    while True:
        try:
            if store.read_text(lock) == mine:
                os.remove(lock)
            return
        except FileNotFoundError:
            return
        except OSError:
            if time.monotonic() > until:
                break
        time.sleep(0.02)
    _LEFT_BEHIND.add(mine)
    store.add_history("lock_left_behind")


def _free_if_abandoned(lock):
    """Take the lock away when the process it names is gone, or when it is one this program couldn't remove before."""
    try:
        text = store.read_text(lock)
    except OSError:
        return                                          # just given back
    words = text.split()
    if not words or not words[0].isdigit():
        gone = time.time() - _changed(lock) > 10        # always written whole: this is no lock of Studio Lock's
    else:
        started = int(words[2]) if len(words) > 2 and words[2].isdigit() else None
        gone = text in _LEFT_BEHIND or not process.is_running(words[0], started)
    if gone:
        _take_away(lock, text)


def _changed(file_path):
    try:
        return os.stat(file_path).st_mtime
    except OSError:
        return time.time()


def _take_away(lock, text):
    """Remove the lock if it is still the one that says `text`. Two programs may find the same abandoned lock: a second
    small lock, held for an instant, keeps one of them from removing the other's new one."""
    guard, until = lock + ".break", time.monotonic() + 5
    while True:
        try:
            os.close(store.create(guard))
            break
        except OSError:
            if time.time() - _changed(guard) > 10:      # its maker died in that instant
                store.remove(guard)
            if time.monotonic() > until:
                return
            time.sleep(0.01)
    try:
        if store.read_text(lock) == text:
            store.remove(lock)
    except OSError:
        pass
    finally:
        store.remove(guard)


def trouble(error):
    """The BoardError for an OSError that Studio Lock's own files gave: no access here, or something wrong with the disk."""
    if isinstance(error, PermissionError) or error.errno in (errno.EACCES, errno.EROFS):
        return BoardError(_no_access(error), "access")
    return BoardError("Studio Lock's files can't be read or written: %s" % error, "disk")


def _no_access(error):
    folder = os.path.dirname(store.board_path())
    return ("this program may not write Studio Lock's folder %s (%s). This is not a busy board and asking again won't help. "
            "An agent in a sandbox: add that folder to the folders the sandbox may write, or run studio_lock outside the "
            "sandbox. Tell the person what this says" % (folder, error.strerror or error))


# ---------------------------------------------------------------- reading and saving

def load():
    """The board as {"holds": [...], "queue": [...], "down": {...}}. A damaged one is put aside and the copy saved with
    the last change takes its place; without that copy, BoardError: a damaged board never counts as an empty one."""
    file_path = store.board_path()
    if not os.path.lexists(file_path) and not os.path.lexists(_copy_path()):
        return empty()
    board = read(file_path)
    if board is None:
        board = read(_copy_path())
        if board is None:
            raise BoardError("the board %s is damaged, so nothing starts. The person can start a new one with "
                             "`studio_lock reset-board`" % file_path, "damaged")
        set_aside()
        store.add_history("board_repaired")
    return board


def empty():
    """A board with nothing on it."""
    return {"version": 3, "holds": [], "queue": [], "down": {}}


def read(file_path=None):
    """The board as it is, or another file of its kind, with nothing mended: None when it is missing or not a sound board.
    Raises BoardError when the system can't read it now: that says nothing about the board."""
    file_path = file_path or store.board_path()
    for _ in range(20):
        try:
            board = json.loads(store.read_text(file_path))
            break
        except PermissionError:                         # Windows, while it is being replaced
            time.sleep(0.05)
        except (FileNotFoundError, store.NotOrdinary, ValueError, RecursionError):
            return None
        except OSError as error:
            raise trouble(error)
    else:
        raise BoardError("the board can't be read now")
    if not isinstance(board, dict) or board.get("version") != 3:
        return None
    for name, kind in (("holds", list), ("queue", list), ("down", dict)):
        if not isinstance(board.setdefault(name, kind()), kind):
            return None
    if not all(isinstance(hold, dict) and isinstance(hold.get("id"), str) for hold in board["holds"]):
        return None                                     # (what older versions have waiting carries no id, and needs none)
    for entry in board["holds"] + board["queue"]:
        if not isinstance(entry, dict) or not isinstance(entry.setdefault("resources", []), list) or \
                not isinstance(entry.get("mem_gb") or 0, (int, float)):
            return None
        for one, other in _NAMES:
            entry[one] = entry[other] = entry.get(one) or entry.get(other) or "?"
    return board


def save(board, copy=True):
    """Write the board, its copy first and for certain: whatever happens, a power cut too, one of the two is whole. The copy may
    stay behind (`copy=False`, several times faster) where the change only names a job's process or takes a booking off: when
    the copy is needed, that process has ended and the booking falls away by itself."""
    try:
        if copy:
            store.write_json(_copy_path(), board, lasting=True)
        store.write_json(store.board_path(), board)
    except OSError as error:
        raise BoardError("the board can't be saved: %s" % error, "disk")


def set_aside():
    """Keep the board file under another name, out of the way. Returns that name, or None when there was none."""
    kept = store.board_path() + time.strftime(".damaged-%Y%m%d-%H%M%S")
    try:
        os.replace(store.board_path(), kept)
        return kept
    except OSError:
        return None


def _copy_path():
    return store.board_path() + ".copy"


# ---------------------------------------------------------------- entries

def identity(pid):
    """What an entry keeps to know a process again: its id, when it started and, on Linux, which start-up of the
    computer that was (its start times begin again at each one)."""
    return {"pid": pid, "pid_start": process.start_time(pid), "boot": boot()}


def boot():
    try:
        with open(_BOOT) as file:
            return file.read().strip()
    except OSError:
        return None


def owner_lives(entry):
    """Does anyone still answer for this entry: its own process, its runner, or the job itself?"""
    now = boot()
    if entry.get("boot") and now and entry["boot"] != now:
        return False
    return any(process.is_running(entry[pid], entry.get(started)) for pid, started in (
        ("pid", "pid_start"), ("runner_pid", "runner_start"), ("job_pid", "job_pid_start")) if entry.get(pid))


def clean(board):
    """Drop bookings whose processes are all gone, and asks nobody came back for. Returns the dropped bookings."""
    dead = [hold for hold in board["holds"] if not owner_lives(hold)]
    board["holds"] = [hold for hold in board["holds"] if hold not in dead]
    board["queue"] = [ask for ask in board["queue"] if owner_lives(ask) or not ask.get("ticket") and
                      (store.seconds_since(ask.get("seen")) or 1e9) < 60 * ASK_KEPT_MINUTES]
    return dead
