"""Jobs: run a command when there is room, book a thing for a process started some other way, give it back."""
import contextlib
import os
import re
import signal
import threading
import time
import uuid

from . import board, machine, person, process, rules, store, turns

WAIT_SECONDS = 30.0             # how long `run` and `claim` wait for their turn when nobody says how long
LONGEST_WAIT_MINUTES = 60
REFUSED_SECONDS = 10.0          # a refusal may pass (antivirus, a backup): this long it is tried again where it matters
INSIDE = "STUDIO_LOCK_JOB"      # tells a command that it runs inside a booked job, and which
GROUPS = "STUDIO_LOCK_GROUPS"   # and the names of the groups of processes it is in, for what must not stay in them
# What AI tools set in the commands they run, each from the tool's own documents or source..
AGENTS = (("CLAUDE_CODE_CHILD_SESSION", "Claude Code"), ("CODEX_THREAD_ID", "Codex"), ("ANTIGRAVITY_AGENT", "Antigravity"),
          ("GEMINI_CLI", "Gemini CLI"), ("CURSOR_AGENT", "Cursor"), ("OPENCODE", "OpenCode"), ("CLINE_ACTIVE", "Cline"),
          ("HERMES_AGENT", "Hermes"), ("OPENCLAW_SHELL", "OpenClaw"), ("COPILOT_CLI", "Copilot"), ("GOOSE_TERMINAL", "Goose"),
          ("CLAUDECODE", "Claude Code"))    # last: a person's terminal in an editor may have it too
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
    before, computer = store.peaks(keys), (turns.last_readings() or [machine.memory()])[-1]
    claimed = {"for_process": board.identity(pid)} if pid else {}
    if pid and claimed["for_process"]["pid_start"] is None:
        raise ValueError("there is no process %d" % pid)
    return dict(board.identity(os.getpid()), id=uuid.uuid4().hex[:12], engine=turns.ENGINE, host=store.HOST,
                owner=owner, app=owner, job=job, type="other", task_type="other", project=project(), agent=agent(),
                via=via, resources=names, cpu=1, mem_gb=0 if pid else rules.size_of(before["memory"], computer["total"]),
                key=keys[0], keys=keys, gpu=bool(graphics or before["card"]), card=before["card"] or ("?" if graphics else None),
                since=store.now_text(), at=time.time(), seen=None, **claimed)


def agent():
    """The AI tool that runs this program, by the mark it leaves in the environment, or None."""
    return next((name for mark, name in AGENTS if os.environ.get(mark)), None)


def project():
    """The name of the git project the current folder is in, else the folder's own name."""
    folder = here = os.getcwd()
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
    board is a reason to wait like any other: BoardError only when it is damaged, or busy to the end. Studio Lock keeps the
    line and gives no permission: a job whose program can't write the board (a sandbox, a full disk) waits by the same rules
    and then runs without standing on it. Only a claim, which is nothing but its place on the board, raises BoardError."""
    until, told, refused_since = time.monotonic() + seconds, None, None
    others_would_clash = bool(ask["resources"])         # with a job they can't see: on a thing, or passing its old place in line
    while True:
        try:
            booking = turns.take(ask)
            if booking:
                return booking
            why, others_would_clash, refused_since = ask["why"], True, None
        except (board.BoardError, OSError) as error:
            error = error if isinstance(error, board.BoardError) else board.trouble(error)
            if error.kind == "access" and ask["via"] != "claim" or error.kind == "disk" and ask["via"] == "run":
                refused_since = refused_since or time.monotonic()       # (a ticket's runner can wait until a disk has room)
                booking = _unwritten(ask, str(error))
                at_once = error.kind == "access" and ask["via"] == "run" and not others_would_clash
                if booking and (at_once or time.monotonic() >= refused_since + REFUSED_SECONDS):
                    return booking
                why = str(error) if booking else ask["why"]
                if booking:                             # its turn, only not written yet: that takes seconds, whatever the wait
                    until = max(until, time.monotonic() + turns.LOOK_SECONDS)
            elif error.kind != "busy" or time.monotonic() >= until:
                raise error
            else:
                why = str(error)
        if in_words(why) != told:
            told = in_words(why)
            tell(why)
        if time.monotonic() >= until or given_up() or person.switch()["mode"] == "glass":
            raise NotNow(why)
        time.sleep(min(turns.LOOK_SECONDS, max(0.05, until - time.monotonic())))


def _unwritten(ask, why):
    """Its booking by the same rules, on no board, or None while it waits. When the board can't be read either, it starts."""
    try:
        booking = turns.look(ask)
    except (board.BoardError, OSError):
        booking = ask
    return booking and dict(booking, unwritten=why)


def in_words(why):
    """The reason without its numbers: a new number alone is no news."""
    return re.sub(r"\d+(\.\d+)?", "#", why)


# ---------------------------------------------------------------- run

def run(booking, command, output=None, started=lambda child: None):
    """Run a booked job's command and give its booking back. Returns the command's own exit code. `output`: a file
    descriptor for what it prints, instead of this program's own. `started` hears of the job's process. Raises OSError,
    ValueError or NotNow only when the command was never started."""
    if booking.get("unwritten"):
        return run_inside(command, output, started, alone=True)
    try:
        group = turns.group_name(booking["id"])
        child = process.Child(command, group, dict(own_environment(group), **{INSIDE: booking["id"]}), output,
                              lambda pid, begun: turns.name_process(booking, pid, begun))
    except process.HeldBack:
        _give_back(booking, "failed to start")
        raise NotNow("the person broke the glass: nothing starts until they restore it" if person.switch()["mode"] == "glass"
                     else "the job could not be put on the board")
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


def groups_around():
    """The groups of processes that this program is in, because it was started inside a job."""
    return os.environ.get(GROUPS, "").split()


def own_environment(group):
    """This program's environment as the caller gave it, for a job in this group of processes: without the places Studio
    Lock filled in itself."""
    placed = os.environ.get("STUDIO_LOCK_PLACED", "").split() + ["STUDIO_LOCK_PLACED"]
    return dict({name: value for name, value in os.environ.items() if name not in placed},
                **{GROUPS: " ".join(groups_around() + [group])})


def placed_environment():
    """The environment for another Studio Lock process: with those places, and not as part of the job around this one."""
    return {name: value for name, value in os.environ.items() if name not in (INSIDE, GROUPS)}


def run_inside(command, output=None, started=lambda child: None, alone=False):
    """Run a command without a booking of its own: part of a job already booked, or one that can't be written on the board.
    Raises NotNow once the person broke the glass, which ends the job around it too; one that is `alone` ends itself."""
    if person.switch()["mode"] == "glass":
        raise NotNow("the person broke the glass: nothing starts until they restore it")
    group, ended = turns.group_name(uuid.uuid4().hex[:12]), threading.Event()
    child = process.Child(command, group, own_environment(group), output)

    def watch():                                        # on no board, so breaking the glass can't find it: it ends itself
        while not ended.wait(turns.LOOK_SECONDS):
            if person.switch()["mode"] == "glass":
                process.stop(process.family(child.pid, child.started, process.table(), group))
    steps = [lambda: _pass_signals_on(child), lambda: started(child)]
    if alone:
        steps.append(threading.Thread(target=watch, daemon=True).start)
    for step in steps:
        with contextlib.suppress(Exception):
            step()
    try:
        return child.wait()
    finally:
        ended.set()


def _come_by(booking, ended):
    """While the job runs: take part in looking after the computer, about once a second."""
    while not ended.is_set():
        with contextlib.suppress(board.BoardError, OSError, ValueError):    # busy just now, or a full disk: the job goes on
            if turns.due():
                turns.take(hold=booking, wait=0.5, ended=ended)
        ended.wait(turns.LOOK_SECONDS)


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
    for _ in range(10):
        try:
            with board.locked():
                now = board.load()
                hold = next((one for one in now["holds"] if one["id"] == booking["id"]), booking)
                now["holds"] = [one for one in now["holds"] if one["id"] != booking["id"]]
                board.save(now, copy=False)
                if peak is not None or "peak" in hold:
                    peak = max(peak or 0.0, hold.get("peak", 0.0))
                    store.add_peak(booking["keys"], peak, hold.get("card_peak"))
            break
        except (board.BoardError, OSError):
            time.sleep(1)                               # else the booking ends by itself: this process does too
    _write_down(booking, outcome, code, peak)


def _write_down(hold, outcome, code=None, peak=None):
    ran = store.seconds_since(hold.get("started")) or 0.0
    waited = max(0.0, (store.seconds_since(hold.get("since")) or 0.0) - ran)
    store.add_history("released", owner=hold["owner"], app=hold["owner"], project=hold.get("project"), agent=hold.get("agent"),
                      job=hold["job"], key=hold.get("key"), hold=hold["id"], resources=hold["resources"], outcome=outcome,
                      exit_code=code, resource="phone" if "phone" in hold["resources"] else "pc",
                      waited_minutes=round(waited / 60, 1), held_minutes=round(ran / 60, 1),
                      peak_mem_gb=None if peak is None else round(peak, 2))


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
