"""Studio Lock's files: where they are, safe reading and writing, the history, and what each job used before.

Agents may write in this folder too, so a file there may have been swapped for a link: nothing is ever read or written
through one, a whole file is replaced in one step, and a file of an unreasonable size is not read.
"""
import contextlib
import datetime
import hashlib
import json
import os
import re
import secrets
import socket
import stat
import time

from . import rules

if os.name == "nt":
    from . import windows

LARGEST_FILE = 16 * 2 ** 20
HISTORY_TURNS_OVER = 5 * 2 ** 20                        # then the history starts a new file and keeps the last one
HOST = socket.gethostname()


# ---------------------------------------------------------------- places

def home():
    return os.path.abspath(os.path.expanduser(os.environ.get("STUDIO_LOCK_HOME") or "~/.studio-lock"))


def path(*names):
    return os.path.join(home(), *names)


def board_path():
    return os.path.abspath(os.environ.get("STUDIO_LOCK_BOARD") or path("board.json"))


def history_path():
    return os.path.abspath(os.environ.get("STUDIO_LOCK_HISTORY") or path("history.jsonl"))


def config(part):
    """One part of the person's config.json, or {} when it isn't there or can't be read."""
    found = read_json(os.environ.get("STUDIO_LOCK_CONFIG") or path("config.json"))
    found = found.get(part) if isinstance(found, dict) else None
    return found if isinstance(found, dict) else {}


def make_folder(folder):
    """The folder, made for this user alone when it isn't there. Refuses a link in its place."""
    os.makedirs(folder, mode=0o700, exist_ok=True)
    if _is_link(os.lstat(folder)):
        raise PermissionError("%s is a link, so Studio Lock won't write there" % folder)
    return folder


# ---------------------------------------------------------------- reading and writing

class NotOrdinary(OSError):
    """A link, a folder or something else in the place of a file, or one of an unreasonable size."""


def _is_link(info):
    return stat.S_ISLNK(info.st_mode) or bool(getattr(info, "st_file_attributes", 0) & 0x400)   # also a junction


def read_text(file_path, last=None):
    """An ordinary file's text (its `last` bytes only, when given). Raises FileNotFoundError or another OSError."""
    if _is_link(os.lstat(file_path)):
        raise NotOrdinary("%s is a link" % file_path)
    with open(os.open(file_path, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) |
                      getattr(os, "O_BINARY", 0)), "rb") as file:
        info = os.fstat(file.fileno())
        if not stat.S_ISREG(info.st_mode) or last is None and info.st_size > LARGEST_FILE:
            raise NotOrdinary("%s is not an ordinary file of a sane size" % file_path)
        if last is not None and info.st_size > last:
            file.seek(-last, os.SEEK_END)
        return file.read().decode("utf-8", "replace")


def read_json(file_path):
    """What a JSON file holds, or None when it isn't there, can't be read or is damaged."""
    try:
        return json.loads(read_text(file_path))
    except (OSError, ValueError, RecursionError):
        return None


def write_text(file_path, text, lasting=False):
    """Replace a whole file in one step: a reader sees the old text or the new, never a part. `lasting`: it is on the disk
    itself before it takes the old one's place, so a power cut can't leave it empty (that costs a few milliseconds)."""
    folder = make_folder(os.path.dirname(file_path))
    part = os.path.join(folder, ".%s.%s" % (os.path.basename(file_path), secrets.token_hex(6)))
    try:
        with open(create(part), "w", encoding="utf-8") as file:
            file.write(text)
            if lasting:
                file.flush()
                os.fsync(file.fileno())
        retried(os.replace, part, file_path)
    except BaseException:
        remove(part)
        raise


def write_json(file_path, value, lasting=False):
    write_text(file_path, json.dumps(value, separators=(",", ":")), lasting)


def create(file_path):
    """A file descriptor on a new file, for this user alone. Raises FileExistsError if anything is there already."""
    return os.open(file_path, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_BINARY", 0), 0o600)


def remove(file_path):
    """Delete a file if it is there."""
    try:
        retried(os.remove, file_path)
    except OSError:
        pass


def retried(act, *paths):
    """Windows refuses to read, move or delete a file while another program has it open for itself, if only for a moment."""
    for attempt in range(40):
        try:
            return act(*paths)
        except PermissionError:
            if os.name != "nt" or attempt == 39:
                raise
            time.sleep(0.025)


def open_append(file_path):
    """A file descriptor that only adds to the end, whoever else writes the file."""
    make_folder(os.path.dirname(file_path))
    if os.name == "nt":
        number = windows.open_append(file_path)
    else:
        number = os.open(file_path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW, 0o600)
    info = os.fstat(number)
    if not stat.S_ISREG(info.st_mode) or _is_link(info) or info.st_nlink != 1:
        os.close(number)
        raise OSError("%s is not an ordinary file" % file_path)
    return number


# ---------------------------------------------------------------- times

def now_text():
    """This moment as the board and the history write it."""
    return datetime.datetime.now().astimezone().isoformat(timespec="seconds")


def seconds_since(text):
    """How long ago a time on the board was; None when it isn't a time."""
    try:
        moment = datetime.datetime.fromisoformat(str(text).replace("Z", "+00:00"))
        return time.time() - moment.timestamp()
    except (ValueError, OverflowError, OSError):
        return None


# ---------------------------------------------------------------- the history

def add_history(kind, **row):
    """One row about a job, written in one piece so rows of several programs never mix. Trouble here stops no job."""
    row = dict({"time": now_text(), "kind": kind, "host": HOST}, **row)
    try:
        number = open_append(history_path())
        try:
            os.write(number, (json.dumps(row, separators=(",", ":")) + "\n").encode("utf-8"))
            size = os.fstat(number).st_size
        finally:
            os.close(number)
        if size > HISTORY_TURNS_OVER and not os.environ.get("STUDIO_LOCK_HISTORY"):     # another tool's stays whole
            retried(os.replace, history_path(), history_path() + ".1")
    except OSError:
        pass


def read_history(last=2 * 2 ** 20):
    """The newest rows, oldest first, from the last bytes of the history. Damaged lines are left out."""
    rows, texts = [], []
    for file_path in (history_path() + ".1", history_path()):
        try:
            texts.append(read_text(file_path, last))
        except OSError:
            pass
    for line in "\n".join(texts)[-last:].splitlines():
        try:
            row = json.loads(line)
        except ValueError:
            continue
        if isinstance(row, dict):
            rows.append(row)
    return rows


# ---------------------------------------------------------------- what a job used before
# A job is known by its command (numbers and paths reduced), else by its name. Neither is kept: only a hash of it, made
# with a random number of this computer's own, so the files don't tell what was run.

JOBS_REMEMBERED = 2000


def job_keys(owner, job, command=None):
    """The hashes this job is known by, the most exact first."""
    name = re.sub(r"[0-9a-f]{7,40}|\d+(\.\d+)*", "#", job.lower())
    known_by = ["%s|%s" % (owner, " ".join(name.split())[:80])]
    if command:
        words = [os.path.basename(word.rstrip("/\\")) if "/" in word or "\\" in word else word for word in command[:12]]
        words[0] = os.path.splitext(words[0])[0].lower()
        folder = os.path.basename(os.getcwd()).lower()
        known_by.insert(0, "%s: %s" % (folder, " ".join(re.sub(r"\d+", "#", word)[:60] for word in words)))
    return [hashed(text[:240]) for text in known_by]


def hashed(text):
    """A text's hash that only this computer can make, so nobody finds the text by trying."""
    return hashlib.sha256((_salt() + text).encode("utf-8", "replace")).hexdigest()[:20]


def _salt():
    salt = read_json(path("salt.json"))
    if isinstance(salt, str):
        return salt
    salt = secrets.token_hex(16)
    try:
        make_folder(home())
        with open(create(path("salt.json")), "w") as file:
            json.dump(salt, file)
    except FileExistsError:                             # another program made it at this very moment, or it is damaged
        time.sleep(0.05)
        kept = read_json(path("salt.json"))
        if isinstance(kept, str):
            return kept
        with contextlib.suppress(OSError):
            write_json(path("salt.json"), salt)
    except OSError:                                     # a sandbox: a name for this one time
        pass
    return salt


def peaks(keys):
    """{"memory": [GB, oldest first], "card": GB or "?" or None} of the last runs known by the first key that has any."""
    known = _known()
    return next((known[key] for key in keys if key in known), {"memory": [], "card": None})


def add_peak(keys, memory_gb, card_gb=None):
    """Remember what one run used."""
    known = _known()
    for key in keys:
        before = known.pop(key, {"memory": []})         # put back last: the ones not seen for longest go first
        known[key] = {"memory": (before["memory"] + [round(memory_gb, 2)])[-rules.PEAKS_KEPT:],
                      "card": round(card_gb, 2) if card_gb else None}
    write_json(path("sizes.json"), dict(list(known.items())[-JOBS_REMEMBERED:]))


def _known():
    known = read_json(path("sizes.json"))
    if known is None and not os.path.lexists(path("sizes.json")):
        known = _learned_from_history()
        with contextlib.suppress(OSError):              # a sandbox: read anew each time
            write_json(path("sizes.json"), known)
    return known if isinstance(known, dict) else {}


def _learned_from_history():
    """Peaks from the rows of the version before this one, which named each job's command. To be removed once the studio PC
    has measurements of its own."""
    known = {}
    for row in read_history(LARGEST_FILE):
        peak = row.get("peak_mem_gb")
        if row.get("kind") == "released" and isinstance(peak, (int, float)):
            owner = row.get("owner") or row.get("app")
            for text in (row.get("cmd_key"), "%s|%s" % (owner, row["job_key"]) if row.get("job_key") else None):
                if text:
                    one = known.setdefault(hashed(text[:240]), {"memory": [], "card": None})
                    one["memory"] = (one["memory"] + [peak])[-rules.PEAKS_KEPT:]
    return known


# ---------------------------------------------------------------- names people see

_SECRET = re.compile(r"\b(sk|pk|ghp|gho|ghs|github_pat|glpat|xox[a-z]|AKIA|AIza|eyJ)[-_A-Za-z0-9.]{12,}|"
                     r"(?P<label>(?i:token|secret|passw\w*|api[_-]?key|authorization|bearer)\W{1,3})\S+|"
                     r"(?<=://)[^/\s@]+(?=@)|\b[A-Za-z0-9+/_-]{40,}")


def clean_name(text, longest=80):
    """A name fit to show and keep: one line, no control characters, nothing that looks like a secret."""
    text = "".join(character if character.isprintable() else " " for character in str(text)[:1000])
    return " ".join(_SECRET.sub(lambda found: (found.group("label") or "") + "***", text).split())[:longest] or "a job"
