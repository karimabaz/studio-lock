"""Tickets: `start` keeps a job's place in line and returns at once. A runner of its own, which outlives the agent that
asked, waits for the job's turn, runs it exactly once and writes down how it ended.

A ticket is a file, tickets/ID.json, beside the job's output, tickets/ID.log. The command itself is in neither: the runner
gets it on its own command line.
"""
import contextlib
import json
import os
import re
import secrets
import sys
import time

from . import board, jobs, person, process, store

RUNNER = [sys.executable, "-I", "-S", os.path.dirname(os.path.abspath(__file__))]    # how this same version is started
ANSWER_SECONDS = 20.0           # a new runner says it is there within a second or two; a busy computer takes longer
MOST = 64                       # tickets waiting or running at one time: each one is a process
KEPT_DAYS = 2                   # a finished ticket and its output
LOG_SHOWN = 50 * 2 ** 20
LIVE = ("waiting", "running")
ID = re.compile(r"t[0-9a-f]{8}$")


class NoneKept(Exception):
    """No ticket can be written here, and nothing was started."""


def start(ask, command):
    """Make a ticket for this job and its runner. Returns (ticket, whether it was made now): the same command waiting or
    running already, even without its runner, is never started twice. Raises NotNow when there are too many, NoneKept when
    no ticket can be written."""
    same = store.hashed(json.dumps([os.getcwd(), command]))
    try:
        return _start(ask, command, same)
    except board.BoardError as error:                   # only taking the lock raises it, before anything else
        if error.kind == "busy":
            raise
        there = _there(_live(), same)                   # reading is enough to see that it is in line already
        if there:
            return there, False
        raise NoneKept(str(error))


def _live():
    return [ticket for ticket in every() if ticket["state"] in LIVE or job_still_runs(ticket)]


def _there(live, same):
    return next((ticket for ticket in live if ticket.get("command_hash") == same), None)


def _start(ask, command, same):
    with board.locked(lock=store.path("tickets.lock")):     # two starts of one command at the same moment
        _tidy()
        live = _live()
        there = _there(live, same)
        if there:
            return there, False
        if len(live) >= MOST:
            raise jobs.NotNow("%d tickets wait or run already" % len(live))
        ticket = {"id": "t" + secrets.token_hex(4), "state": "waiting", "owner": ask["owner"], "job": ask["job"],
                  "created": store.now_text(), "command_hash": same, "ask": ask}
        try:
            _save(ticket)
            output = store.open_append(_file(ticket["id"], "log"))
        except OSError as error:
            store.remove(_file(ticket["id"], "json"))
            raise NoneKept(str(board.trouble(error)))
        try:
            runner = process.start_detached(RUNNER + ["_runner", ticket["id"], "--"] + command, os.getcwd(),
                                            jobs.placed_environment(), output, jobs.groups_around())
        finally:
            os.close(output)
    return _answered(ticket, runner), True


def _answered(ticket, runner):
    """Wait for the runner's first sign of life, so that nobody is told a job is in line when nobody runs it."""
    until = time.monotonic() + ANSWER_SECONDS
    while time.monotonic() < until:
        ended = runner.poll() is not None               # looked at first: what it wrote before it ended counts
        now = read(ticket["id"])
        if now and (now.get("runner_pid") or now["state"] not in LIVE):
            return now
        if ended:
            return _lost(ticket, "its runner ended at once")
        time.sleep(0.05)
    return ticket


# ---------------------------------------------------------------- the runner

def runner(ticket_id, command):
    """The runner's whole life: wait, run once, write down how it ended."""
    ticket = read(ticket_id)
    if not ticket or ticket["state"] != "waiting" or ticket.get("runner_pid"):
        return
    me = board.identity(os.getpid())
    ticket.update(runner_pid=me["pid"], runner_start=me["pid_start"], kept_in_shell=process.ends_with_its_shell())
    _save(ticket)
    ask = dict(ticket["ask"], **me, runner_pid=me["pid"], runner_start=me["pid_start"], ticket=ticket_id, via="ticket")
    booking = _wait(ticket, ask)
    if not booking:
        return
    try:
        os.close(store.create(_file(ticket_id, "once")))        # whoever makes this file runs the job, nobody else
    except OSError:
        return

    def started(child):
        ticket.update(state="running", why=None, job_pid=child.pid, job_pid_start=child.started)
        _save(ticket)
    output = store.open_append(_file(ticket_id, "log"))
    try:
        code = jobs.run(booking, command, output, started)
        ticket.update(state="done" if code == 0 else "failed", exit_code=code)
    except (OSError, ValueError, jobs.NotNow) as error:
        ticket.update(state="failed", exit_code=127, why="the command could not be started: %s" % error)
    finally:
        os.close(output)
        if ticket["state"] in LIVE:
            ticket.update(state="lost", why="its runner was stopped")
        ticket["ended"] = store.now_text()
        _save(ticket, tries=120)                        # a full disk: else it would read as lost and be run again


def _wait(ticket, ask):
    """The booking once it is this ticket's turn, or None: canceled, or stopped by the person."""
    def tell(why):
        ticket["why"] = why
        with contextlib.suppress(OSError):              # a full disk must not end the runner: the job keeps its place
            _save(ticket)

    def canceled():
        return os.path.lexists(_file(ticket["id"], "cancel"))
    while not canceled():
        try:
            return jobs.wait_for_turn(ask, 3600, tell, canceled)
        except jobs.NotNow as not_now:
            if person.switch()["mode"] == "glass":
                return _left_line(ticket, ask, "stopped", str(not_now))
        except board.BoardError as error:
            tell(str(error))
            time.sleep(2)
    return _left_line(ticket, ask, "canceled", "canceled before it started")


def _left_line(ticket, ask, state, why):
    with contextlib.suppress(board.BoardError), board.locked():
        now = board.load()
        now["queue"] = [one for one in now["queue"] if one.get("id") != ask["id"]]
        board.save(now)
    ticket.update(state=state, ended=store.now_text(), why=why)
    _save(ticket)


# ---------------------------------------------------------------- reading tickets

def read(ticket_id):
    """The ticket as it is now, or None. One whose runner is gone reads as lost, and says what is known of its job."""
    if not ID.match(str(ticket_id)):
        return None
    ticket = store.read_json(_file(ticket_id, "json"))
    for _ in range(10 if ticket is None and os.path.lexists(_file(ticket_id, "json")) else 0):
        time.sleep(0.05)                                # Windows, while it is being replaced
        ticket = store.read_json(_file(ticket_id, "json"))
    if not isinstance(ticket, dict) or not isinstance(ticket.get("state"), str):
        return None
    if ticket["state"] == "lost":
        return _with_its_job(ticket)
    if ticket["state"] in LIVE:
        if not ticket.get("runner_pid"):
            if (store.seconds_since(ticket.get("created")) or 1e9) > 60:
                return _lost(ticket, "its runner never answered")
        elif not process.is_running(ticket["runner_pid"], ticket.get("runner_start")):
            again = store.read_json(_file(ticket_id, "json")) or ticket         # it may have ended properly just now
            if again["state"] not in LIVE:
                return again
            return _lost(_with_its_job(ticket), "its runner ended with the shell that started it" if ticket.get("kept_in_shell") else
                         "its runner was stopped")
    return ticket


def _with_its_job(ticket):
    """A runner killed just as its job began hadn't written down the job's process, but the board has it."""
    if not ticket.get("job_pid"):
        with contextlib.suppress(board.BoardError):
            for hold in (board.read() or board.empty())["holds"]:
                if hold.get("ticket") == ticket["id"] and hold.get("job_pid"):
                    ticket.update(job_pid=hold["job_pid"], job_pid_start=hold.get("job_pid_start"))
    return ticket


def began(ticket):
    """May its job have run?"""
    return bool(ticket.get("job_pid")) or os.path.lexists(_file(ticket["id"], "once"))


def job_still_runs(ticket):
    """Did a lost ticket's job outlive its runner?"""
    return bool(ticket.get("job_pid")) and process.is_running(ticket["job_pid"], ticket.get("job_pid_start"))


def every():
    """All tickets, oldest first."""
    try:
        names = os.listdir(store.path("tickets"))
    except OSError:
        return []
    found = [read(name[:-5]) for name in names if name.endswith(".json") and ID.match(name[:-5])]
    return sorted((ticket for ticket in found if ticket), key=lambda ticket: str(ticket.get("created")))


def wait_for_end(ticket_id, seconds):
    """The ticket once its job has ended, or as it is after `seconds`. None when there is no such ticket."""
    until = time.monotonic() + seconds
    while True:
        ticket = read(ticket_id)
        if not ticket or ticket["state"] not in LIVE or time.monotonic() >= until:
            return ticket
        time.sleep(0.5)


def output(ticket_id, lines=None):
    """What the job printed: its last lines, or everything kept."""
    try:
        found = store.read_text(_file(ticket_id, "log"), LOG_SHOWN if lines is None else 400 * lines).splitlines()
    except OSError:
        return ""
    return "\n".join(found if lines is None else found[-lines:])


def cancel(ticket_id):
    """Take a waiting job out of the line. Returns the ticket afterwards; a running job is left alone."""
    if (read(ticket_id) or {}).get("state") == "waiting":
        store.write_text(_file(ticket_id, "cancel"), "")
        until = time.monotonic() + 10
        while read(ticket_id)["state"] == "waiting" and time.monotonic() < until:
            time.sleep(0.2)
    return read(ticket_id)


# ---------------------------------------------------------------- their files

def _file(ticket_id, kind):
    return store.path("tickets", "%s.%s" % (ticket_id, kind))


def _save(ticket, tries=1):
    for left in reversed(range(tries)):
        try:
            return store.write_json(_file(ticket["id"], "json"), ticket)
        except OSError:
            if not left:
                raise
            time.sleep(5)


def _lost(ticket, why):
    ticket.update(state="lost", why=why, ended=store.now_text())
    with contextlib.suppress(OSError):
        _save(ticket)
    return ticket


def _tidy():
    """Delete tickets that ended days ago, with their output."""
    for ticket in every():
        if ticket["state"] not in LIVE and (store.seconds_since(ticket.get("ended")) or 0) > 86400 * KEPT_DAYS:
            for kind in ("json", "log", "once", "cancel"):
                store.remove(_file(ticket["id"], kind))

