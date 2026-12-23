"""Jobs: run a command when there is room, book a thing for a process started some other way, give it back."""
import contextlib
import os
import re
import signal
import threading
import time
import uuid

from . import board, person, process, store, turns

WAIT_SECONDS = 30.0             # how long `run` and `claim` wait for their turn when nobody says how long
LONGEST_WAIT_MINUTES = 60
INSIDE = "STUDIO_LOCK_JOB"      # tells a command that it runs inside a booked job, and which
NAME = re.compile(r"[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


class NotNow(Exception):
    """Nothing ran: it isn't this job's turn yet. The message says why."""


def ask_for(owner, job, names=(), command=None, via="run", pid=None, graphics=False):
    """A job's entry for the line. Until its turn it belongs to this program, which asks; `pid`: the process a claim is for,
    which gets the booking. Raises ValueError for a thing that has no proper name, or a process that isn't there."""
    names = sorted(set(names) - {"gpu"})
    wrong = next((name for name in names if not NAME.match(name)), None)
    if wrong is not None:
        raise ValueError("%r can't be the name of a thing: letters, numbers, dot, dash and underscore" % wrong)
    owner, job = store.clean_name(owner, 60), store.clean_name(job)
    keys = store.job_keys(owner, job, command)
    before = store.peaks(keys)
    claimed = {"for_process": board.identity(pid)} if pid else {}
    if pid and claimed["for_process"]["pid_start"] is None:
        raise ValueError("there is no process %d" % pid)
    return dict(board.identity(os.getpid()), id=uuid.uuid4().hex[:12], engine=turns.ENGINE, host=store.HOST,
                owner=owner, app=owner, job=job, type="other", task_type="other", project=project(), via=via,
                resources=names, cpu=1, mem_gb=0 if pid else turns.rules.size_of(before["memory"]), key=keys[0], keys=keys,
                gpu=bool(graphics or before["card"]), card=before["card"] or ("?" if graphics else None),
                since=store.now_text(), at=time.time(), seen=None, **claimed)


def project(folder=None):
    """The name of the git project this folder is in, else the folder's own name."""
    folder = here = os.path.abspath(folder or os.getcwd())
    while not os.path.exists(os.path.join(here, ".git")):
        above = os.path.dirname(here)
        if above == here:
            here = folder
            break
        here = above
    return store.clean_name(os.path.basename(here) or "home", 60)


def outer_job():
    """The booking of the job this program runs inside, or None."""
    outer = os.environ.get(INSIDE)
    if not outer:
        return None
    now = board.read()
    if now is None:                                     # missing or damaged: only the holder of the lock mends it
        with board.locked():
            now = board.load()
    return next((hold for hold in now["holds"] if hold["id"] == outer), None)


def wait_for_turn(ask, seconds, tell=lambda why: None, given_up=lambda: False):
    """Stay in line until this job starts and return its booking. Raises NotNow after `seconds` (its place in line is kept
    for a while) or once the person broke the glass. `tell` hears each new reason; `given_up` is asked between looks. A busy
    board is a reason to wait like any other: BoardError only when it can't be used at all, or is busy to the end."""
    until, told = time.monotonic() + seconds, None
    while True:
        try:
            booking = turns.take(ask)
            if booking:
                return booking
            why = ask["why"]
        except board.BoardError as error:
            if error.kind != "busy" or time.monotonic() >= until:
                raise
            why = str(error)
        if _in_words(why) != told:
            told = _in_words(why)
            tell(why)
        if time.monotonic() >= until or given_up() or person.switch()["mode"] == "glass":
            raise NotNow(why)
        time.sleep(min(turns.LOOK_SECONDS, max(0.05, until - time.monotonic())))


def _in_words(why):
    """The reason without its numbers: a new number alone is no news."""
    return re.sub(r"\d+(\.\d+)?", "#", why)


# ---------------------------------------------------------------- run

def run(booking, command, output=None, started=lambda child: None):
    """Run a booked job's command and give its booking back. Returns the command's own exit code. `output`: a file
    descriptor for what it prints, instead of this program's own. `started` hears of the job's process. Raises OSError or
    ValueError only when the command was never started."""
    try:
        child = process.Child(command, turns.group_name(booking["id"]), dict(own_environment(), **{INSIDE: booking["id"]}),
                              output)
    except BaseException:
        _give_back(booking, "failed to start")
        raise
    booking.update(job_pid=child.pid, job_pid_start=child.started)
    ended = threading.Event()                           # from here to the job's end nothing may leave this function: the
    for step in (lambda: _pass_signals_on(child),       # job runs, and must keep its booking and its ticket
                 threading.Thread(target=_come_by, args=(booking, ended), daemon=True).start, lambda: started(child)):
        with contextlib.suppress(Exception, KeyboardInterrupt):
            step()
    code = child.wait()
    ended.set()
    with contextlib.suppress(Exception):                # the job ran: its exit code is the answer, whatever fails now
        outcome = "ok" if code == 0 else "stopped" if person.switch()["mode"] == "glass" else "failed"
        _give_back(booking, outcome, code, child.peak_gb())
    return code


def things_around(outer):
    """The named things a command inside this booked job has already: the job's own, and those of the jobs around it."""
    return sorted(set(outer["resources"]) | set(outer.get("around", ())))


def own_environment():
    """This program's environment as the caller gave it, for the job: without the places Studio Lock filled in itself."""
    placed = os.environ.get("STUDIO_LOCK_PLACED", "").split() + ["STUDIO_LOCK_PLACED"]
    return {name: value for name, value in os.environ.items() if name not in placed}


def placed_environment():
    """The environment for another Studio Lock process: with those places, and not as part of the job around this one."""
    return {name: value for name, value in os.environ.items() if name != INSIDE}


def run_inside(command):
    """Run a command that is part of a job already booked: it needs no booking of its own. Raises NotNow once the person
    broke the glass, which ends the job around it too."""
    if person.switch()["mode"] == "glass":
        raise NotNow("the person broke the glass: nothing starts until they restore it")
    child = process.Child(command, turns.group_name(uuid.uuid4().hex[:12]), own_environment())
    with contextlib.suppress(Exception):
        _pass_signals_on(child)
    return child.wait()


def _come_by(booking, ended):
    """While the job runs: take part in looking after the computer, about once a second. The first look puts the job's own
    process on the board, so the booking lives as long as the job even if this program dies."""
    on_board = False
    while not ended.is_set():
        try:
            if not on_board or turns.due():
                turns.take(hold=booking, wait=0.5, ended=ended)
                if not on_board and person.switch()["mode"] == "glass":     # broken before anyone could see this job
                    process.stop(turns.processes(booking))
                on_board = True
        except (board.BoardError, OSError, ValueError):
            pass                                        # busy just now, or a full disk: the job goes on
        ended.wait(turns.LOOK_SECONDS if on_board else 0.05)


def _pass_signals_on(child):
    """A signal that would end this program goes to the job instead, which decides; this program ends with it. Ctrl+C reaches
    both by itself."""
    if threading.current_thread() is threading.main_thread():
        signal.signal(signal.SIGINT, signal.SIG_IGN)
        for name in ("SIGTERM", "SIGHUP"):
            if hasattr(signal, name):
                signal.signal(getattr(signal, name), lambda number, frame: child.pass_on(number))


# ---------------------------------------------------------------- giving back

def _give_back(booking, outcome, code=None, peak=None):
    """Free everything the job had, and remember how it went."""
    seen = [one["used"].get(booking["id"], 0.0) for one in turns.last_readings()]
    on_card = [one["card_used"].get(booking["id"], 0.0) for one in turns.last_readings()]
    for _ in range(10):
        try:
            with board.locked():
                now = board.load()
                hold = next((one for one in now["holds"] if one["id"] == booking["id"]), booking)
                now["holds"] = [one for one in now["holds"] if one["id"] != booking["id"]]
                board.save(now)
                if peak is not None or any(seen):
                    peak = max([peak or 0.0, hold.get("peak", 0.0)] + seen)
                    store.add_peak(booking["keys"], peak, max([hold.get("card_peak", 0.0)] + on_card))
            break
        except (board.BoardError, OSError):
            time.sleep(1)                               # else the booking ends by itself: this process does too
    _write_down(booking, outcome, code, peak)


def _write_down(hold, outcome, code=None, peak=None):
    ran = store.seconds_since(hold.get("started")) or 0.0
    waited = max(0.0, (store.seconds_since(hold.get("since")) or 0.0) - ran)
    store.add_history("released", owner=hold["owner"], app=hold["owner"], project=hold.get("project"), job=hold["job"],
                      key=hold.get("key"), hold=hold["id"], resources=hold["resources"], outcome=outcome, exit_code=code,
                      resource="phone" if "phone" in hold["resources"] else "pc", waited_minutes=round(waited / 60, 1),
                      held_minutes=round(ran / 60, 1), peak_mem_gb=None if peak is None else round(peak, 2))


def release(owner, hold_id=None, everything=False, outcome="ok", thing=None, not_thing=None):
    """Give back what this owner booked with `claim`: the booking with this id, all of them, or the newest, of those
    with `thing` and without `not_thing`. Returns the bookings given back. A job `run` or `start` started gives its own back when it ends."""
    with board.locked():
        now = board.load()
        claims = [hold for hold in now["holds"] if hold.get("via") == "claim" and hold["owner"] == owner and
                  hold_id in (None, hold["id"]) and (thing is None or thing in hold["resources"]) and
                  not_thing not in hold["resources"]]
        given = claims if everything or hold_id else sorted(claims, key=lambda hold: str(hold.get("started")))[-1:]
        now["holds"] = [hold for hold in now["holds"] if hold not in given]
        board.save(now)
    for hold in given:
        _write_down(hold, outcome)
    return given


def break_glass():
    """The person broke the glass: nothing new starts and every job Studio Lock started ends, paused ones too. Returns what to
    tell the person. Writing it down comes first, or waiting jobs would start in the gap, but no failure there keeps a job
    from being stopped."""
    trouble = ""
    try:
        person.break_glass()
    except OSError as error:
        trouble = " Not everything could be written down (%s)." % (error.strerror or error)
        if person.switch()["mode"] != "glass":
            trouble += " So new jobs may still start: free some disk space and break the glass again."
    try:
        started = [hold for hold in board.load()["holds"] if hold.get("job_pid") and board.owner_lives(hold)]
    except board.BoardError as error:
        return "Nothing was stopped: %s.%s" % (error, trouble)
    family = {pid: begun for hold in started for pid, begun in turns.processes(hold).items()}
    process.resume(family)                              # a paused process can't end by itself
    process.stop(family)
    return "Stopped %d jobs.%s" % (len(started), trouble or " Nothing starts until you restore it.")
