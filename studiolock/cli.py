"""The commands, and the words people and agents read. Every message says what happened and what to do next."""
import argparse
import json
import os
import sys

from . import __version__, board, jobs, person, report, store, tickets

BUSY, NO_ACCESS = 75, 77
GUIDE = """Studio Lock: several AI agents share one computer without clashing over it or bringing it to a halt.

  studio_lock run -- npm test             run a command when there is room (this one line is the whole setup)
  studio_lock run phone -- ./install.sh   the same, with the phone to itself; any name works: phone, port-3000, blender
  studio_lock start -- npm run build      keep a place in line and return at once with a ticket
  studio_lock ticket status ID --wait     how that job is doing
  studio_lock claim phone --pid 1234      book a thing for a process started some other way; `release` gives it back
  studio_lock status                      what runs, what waits and why

Exit codes: the command's own; 75: nothing ran, it isn't this job's turn yet; 77: nothing ran, this program may not write
Studio Lock's folder."""


def main(argv=None):
    """Run one command line. Returns the exit code."""
    for stream in (sys.stdout, sys.stderr):             # a name this terminal can't show never stops a command
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    words, command = split_command(sys.argv[1:] if argv is None else argv)
    options = parser().parse_args(words)
    try:
        return options.act(options, command) or 0
    except jobs.NotNow as error:
        say(options, "BUSY: %s. Nothing ran. Do other work and run the same command again later (it keeps its place), or "
                     "use `studio_lock start -- ...` to have it run by itself when its turn comes." % error, state="busy")
        return BUSY
    except board.BoardError as error:
        no_access = error.kind == "access"
        say(options, ("NO ACCESS: %s." if no_access else "BUSY: %s. Nothing ran. Try again in a moment.") % error,
            state="no_access" if no_access else "busy")
        return NO_ACCESS if no_access else BUSY
    except ValueError as error:
        say(options, "%s. Nothing ran." % error, state="refused")
        return 2


def split_command(words):
    """(Studio Lock's own words, the command after "--")."""
    words = [str(word) for word in words]
    cut = words.index("--") if "--" in words else len(words)
    return words[:cut], words[cut + 1:]


def say(options, text, **facts):
    """One message, on standard output like every version before (--to-stderr: on standard error)."""
    out = sys.stderr if getattr(options, "to_stderr", False) else sys.stdout
    print(json.dumps(dict(facts, studio_lock=__version__, message=text)) if getattr(options, "json", False) else
          "studio_lock: " + text, file=out, flush=True)


# ---------------------------------------------------------------- the command line

def parser():
    """Every command and option. Options of Studio Lock 3 and 4 that no longer mean anything are taken and ignored, so what
    projects have in their instructions keeps working."""
    top = argparse.ArgumentParser(prog="studio_lock", description=GUIDE, formatter_class=argparse.RawTextHelpFormatter)
    top.add_argument("--version", action="version", version="studio_lock " + __version__)
    top.add_argument("--config", help=argparse.SUPPRESS)
    commands = top.add_subparsers(dest="name", required=True, metavar="COMMAND")

    def command(name, act, about):
        one = commands.add_parser(name, help=about, description=about, allow_abbrev=False)
        one.set_defaults(act=act)
        return one
    for name, act, about in (("run", run, "run a command when there is room"),
                             ("start", start, "keep a place in line; a ticket comes back at once"),
                             ("claim", claim, "book a thing for a process started some other way")):
        one = command(name, act, about)
        one.add_argument("things", nargs="*", metavar="THING", help="what the job needs to itself: phone, port-3000, any name")
        one.add_argument("--owner", help="who asks (default: the project)")
        one.add_argument("--job", help="a few words on what the job is (default: from the command)")
        one.add_argument("--wait", type=float, metavar="MINUTES", help="how long to wait for its turn (default: half a minute)")
        one.add_argument("--gpu", action="store_true", help="it uses the graphics card")
        one.add_argument("--json", action="store_true", help="messages as JSON")
        one.add_argument("--to-stderr", action="store_true", help="messages on standard error")
        one.add_argument("--ticket", action="store_true", help="when it can't start now: like `start`" if name == "run" else
                         argparse.SUPPRESS)
        for old in ("--minutes", "--type", "--cpu", "--mem", "--priority", "--ready-by", "--gpu-mem", "--estimate",
                    "--model-file", "--blocking", "--flex", "--scope", "--tests", "--timeout", "--agent", "--model",
                    "--effort", "--agent-version", "--agent-src", "--agent-reported", "--cmd-key"):
            one.add_argument(old, action="append", help=argparse.SUPPRESS)
        one.add_argument("--overnight", action="store_true", help=argparse.SUPPRESS)
        one.add_argument("--pausable", nargs="?", help=argparse.SUPPRESS)
        if name == "claim":
            one.add_argument("--pid", type=int, required=True, help="the process; the booking ends when it does")
    one = command("ticket", ticket, "a ticket's state or output, or cancel it")
    one.add_argument("what", choices=["status", "log", "cancel", "list"])
    one.add_argument("id", nargs="?")
    one.add_argument("--wait", type=float, nargs="?", const=40, default=0, metavar="SECONDS",
                     help="wait for its end, at most 40 seconds")
    one.add_argument("--all", action="store_true", help="the whole output")
    one.add_argument("--json", action="store_true")
    one.add_argument("--owner", help=argparse.SUPPRESS)
    one = command("release", release, "give back what `claim` booked")
    one.add_argument("--owner")
    one.add_argument("--hold", metavar="ID", help="this booking (default: the owner's newest)")
    one.add_argument("--all", action="store_true", help="everything this owner claimed")
    one.add_argument("--thing", help="only one with this thing")
    one.add_argument("--not-thing", metavar="THING", help="only one without it")
    one.add_argument("--outcome", choices=["ok", "failed", "stopped"], default="ok", help=argparse.SUPPRESS)
    one.add_argument("--json", action="store_true")
    one = command("status", status, "what runs, what waits and why (exit code 0: a usual job would start now)")
    one.add_argument("--json", action="store_true")
    one = commands.add_parser("page", aliases=["dashboard"], help="the same as a page in the browser, with the person's buttons")
    one.set_defaults(act=open_page)
    one.add_argument("--address", action="store_true", help="print its address instead")
    one.add_argument("--open", action="store_true", help=argparse.SUPPRESS)
    one = command("report", report_command, "the status as JSON, for other programs")
    one.add_argument("--format", choices=["json"], default="json", help=argparse.SUPPRESS)
    one.add_argument("--out", metavar="FILE", help="write it to a file instead")
    one = command("history", history, "the last jobs: waits, lengths, memory, how they ended")
    one.add_argument("--days", type=float, default=7)
    one.add_argument("--by", help=argparse.SUPPRESS)
    one.add_argument("--json", action="store_true")
    one = command("mode", mode, "the person's switch: paused (nothing new starts), using (only small jobs), normal")
    one.add_argument("mode", choices=["normal", "using", "paused"])
    one.add_argument("--hours", type=float, help="go back to normal by itself after this long")
    command("break-glass", break_glass, "the person: stop every job and let nothing start")
    command("restore", restore, "the person: after break-glass, let jobs start again")
    command("reset-board", reset_board, "the person: put a damaged board aside and begin a new one")
    for name, act in (("down", down), ("up", up)):
        one = command(name, act, "say that a thing %s" % ("is broken: nobody gets it" if name == "down" else "works again"))
        one.add_argument("thing")
        one.add_argument("--why", default="broken")
    commands.add_parser("_page").set_defaults(act=serve_page)
    commands.add_parser("phone-status").set_defaults(act=phone_status)
    for name in ("note-down", "note-up"):
        one = commands.add_parser(name)
        one.set_defaults(act=note_down_or_up)
        one.add_argument("thing")
        one.add_argument("--why")
    commands.add_parser("_runner").set_defaults(act=lambda options, command: tickets.runner(options.id, command))
    commands.choices["_runner"].add_argument("id")
    return top


# ---------------------------------------------------------------- running jobs

def _ask(options, command=None, via="run", pid=None):
    owner = options.owner or os.environ.get("STUDIO_LOCK_OWNER") or jobs.project()
    return jobs.ask_for(owner, options.job or _name_for(command or ["a claim"]), options.things, command, via, pid,
                        options.gpu or "gpu" in options.things)


def _name_for(command):
    """A short name from the command: its program and the next plain word, never its options or paths."""
    words = [os.path.splitext(os.path.basename(command[0].replace("\\", "/")))[0]]
    for word in command[1:4]:
        if not word.replace(":", "").replace("-", "").isalpha() or word.startswith("-") or len(word) > 20:
            break
        words.append(word)
        if word != "run":
            break
    return " ".join(words)


def _seconds(options):
    if options.wait is None:
        return jobs.WAIT_SECONDS
    return 60 * min(max(options.wait, 0), jobs.LONGEST_WAIT_MINUTES)


def run(options, command):
    if not command:
        raise ValueError("put the command to run after --, for example: studio_lock run -- npm test")
    outer = jobs.outer_job()
    around = jobs.things_around(outer) if outer else []
    extra = set(options.things) - {"gpu"} - set(around)
    if outer and not extra:
        return _started(options, command, lambda: jobs.run_inside(command))
    ask = _ask(options, command)
    if outer:                                           # it already has its room: only the new things are asked for
        ask.update(inside=True, resources=sorted(extra), around=around)
    try:
        booking = jobs.wait_for_turn(ask, 0 if options.ticket else _seconds(options),
                                     lambda why: say(options, "waiting: %s." % why, state="waiting"))
    except jobs.NotNow:
        if not options.ticket:
            raise
        return start(options, command) or BUSY
    return _started(options, command, lambda: jobs.run(booking, command))


def _started(options, command, act):
    try:
        return act()
    except (OSError, ValueError) as error:
        say(options, "%s could not be started: %s." % (os.path.basename(command[0]), error), state="not_started")
        return 127


def start(options, command):
    if not command:
        raise ValueError("put the command to run after --, for example: studio_lock start -- npm run build")
    made, new = tickets.start(_ask(options, command, "ticket"), command)
    again = "studio_lock ticket status %s --wait" % made["id"]
    if made["state"] == "lost":
        say(options, "the job is not in line: %s. Nothing ran. Use `studio_lock run -- ...` instead." % made["why"],
            state="lost", ticket=made["id"])
        return 1
    if not new:
        text = "this command is in line or running already, as ticket %s. Nothing new was started. Next: `%s`."
    elif made.get("kept_in_shell"):
        text = ("ticket %s: it runs by itself when its turn comes, but this shell ends what it started when it closes. Next: "
                "`%s` right after this; if it says lost, use `studio_lock run -- ...` and wait for it.")
    else:
        text = "ticket %s: it runs by itself when its turn comes. Don't start it again. Next: do other work, then `%s`."
    say(options, text % (made["id"], again), state="ticket", ticket=made["id"], ticket_state=made["state"])
    return 0


def claim(options, command):
    ask = _ask(options, None, "claim", options.pid)
    if ask["pid_start"] is None:
        raise ValueError("there is no process %d" % options.pid)
    booking = jobs.wait_for_turn(ask, _seconds(options))
    say(options, "booked %s for %s (booking %s). It ends with process %d, or with `studio_lock release --hold %s`." % (
        " and ".join(booking["resources"]) or "room", booking["job"], booking["id"], options.pid, booking["id"]),
        state="booked", booking=booking["id"])


def release(options, command):
    owner = options.owner or os.environ.get("STUDIO_LOCK_OWNER") or jobs.project()
    given = jobs.release(store.clean_name(owner, 60), options.hold, options.all, options.outcome, options.thing,
                         options.not_thing)
    if not given:
        say(options, "%s has no claim to give back." % owner, state="nothing_booked")
    for hold in given:
        say(options, "gave back %s." % (" and ".join(hold["resources"]) or hold["job"]), state="released", booking=hold["id"])


# ---------------------------------------------------------------- tickets

def ticket(options, command):
    if options.what == "list":
        rows = [{name: one.get(name) for name in ("id", "state", "owner", "job", "created")} for one in tickets.every()]
        print(json.dumps(rows, indent=1) if options.json else
              "\n".join("%(id)s  %(state)-8s %(job)s (%(owner)s)" % row for row in rows) or "no tickets")
        return 0
    found = tickets.cancel(options.id) if options.what == "cancel" else \
        tickets.wait_for_end(options.id, min(options.wait, 40) if options.what == "status" else 0)
    if not found:
        say(options, "there is no ticket %s." % options.id, state="no_ticket")
        return 1
    if options.what == "log":
        print(tickets.output(found["id"], None if options.all else 200))
        return 0
    say(options, ticket_words(found), state=found["state"], ticket=found["id"], exit_code=found.get("exit_code"))
    if options.what == "cancel":
        return 0 if found["state"] == "canceled" else 1
    if found["state"] not in tickets.LIVE and not options.json:
        print("\n".join("  | " + line for line in tickets.output(found["id"], 20).splitlines()))
    return ticket_code(found)


def ticket_code(found):
    """What `ticket status` exits with: 75 while the job isn't done, then the job's own exit code."""
    if found["state"] in tickets.LIVE or tickets.job_still_runs(found):
        return BUSY
    if found.get("no_access"):
        return NO_ACCESS
    return found["exit_code"] if found["state"] in ("done", "failed") else 1


def ticket_words(found):
    state, name = found["state"], "ticket %s (%s)" % (found["id"], found["job"])
    again = "Ask again with `studio_lock ticket status %s --wait`." % found["id"]
    if state == "waiting":
        return "%s waits: %s. Do other work. %s" % (name, found.get("why") or "it was just made", again)
    if state == "running":
        return "%s is running. %s" % (name, again)
    if state in ("done", "failed"):
        return "%s %s, exit code %s%s. Its last lines:" % (name, "is done" if state == "done" else "failed",
                                                          found["exit_code"], ": " + found["why"] if found.get("why") else "")
    if state in ("canceled", "stopped"):
        return "%s was %s: %s. Nothing to do." % (name, state, found["why"])
    if tickets.job_still_runs(found):
        return "%s lost its runner, but the job itself still runs. Don't start it again. %s" % (name, again)
    if found.get("job_pid"):
        return ("%s lost its runner while the job ran. The job has ended, how is not known: look at `studio_lock ticket log %s` "
                "before running it again." % (name, found["id"]))
    return "%s is lost: %s. The job never ran. Use `studio_lock run -- ...` and wait for it." % (name, found["why"])


# ---------------------------------------------------------------- looking

def status(options, command):
    now = report.document()
    print(json.dumps(now, indent=1) if options.json else report.as_text(now))
    return 0 if now["mode"]["mode"] == "normal" and report.has_room(now) else 1


def open_page(options, command):
    from . import page                                  # only here: the other commands start faster without a web server
    if options.address:
        print(page.address())
    else:
        page.show()


def serve_page(options, command):
    from . import page
    page.serve()


def report_command(options, command):
    text = json.dumps(report.document(), indent=1) + "\n"
    if options.out:
        store.write_text(os.path.abspath(options.out), text)
    else:
        sys.stdout.write(text)


def history(options, command):
    rows = report.finished(options.days)
    print(json.dumps(rows, indent=1) if options.json else report.history_text(rows))


# ---------------------------------------------------------------- the person's own

def _person_agrees(options, question):
    """A Yes from the person's own screen; without a screen, typed at a terminal that no program is behind."""
    answer = person.says_yes(question)
    if answer is None and sys.stdin and sys.stdin.isatty() and sys.stdout.isatty():
        answer = input("%s Type yes: " % question).strip().lower() == "yes"
    if not answer:
        say(options, "nothing changed: only the person at this computer decides that%s." % (
            ", and there is no screen here to ask on" if answer is None else " and there was no Yes"))
    return bool(answer)


def mode(options, command):
    if person.switch()["mode"] == "glass":
        say(options, "nothing changed: the glass is broken. `studio_lock restore` mends it.")
        return 1
    if person.gives_room(options.mode) and not _person_agrees(options, "Let agents start more jobs again (%s)?" % options.mode):
        return 1
    person.set_switch(options.mode, options.hours)
    say(options, "the switch is on %s%s." % (options.mode, " for %g hours" % options.hours if options.hours else ""))


def break_glass(options, command):
    if not _person_agrees(options, "Break the glass? This stops every job Studio Lock started, and nothing new starts until "
                                   "you restore it."):
        return 1
    person.break_glass()
    say(options, "the glass is broken: %d jobs stopped, nothing starts. `studio_lock restore` ends it." % jobs.stop_all())


def restore(options, command):
    if not _person_agrees(options, "Let agents start jobs again?"):
        return 1
    person.restore_glass()
    say(options, "jobs may start again.")


def reset_board(options, command):
    """Only for a board nobody can read: a sound one is left alone, and what runs keeps its place on the new one."""
    with board.locked():
        try:
            board.load()
            say(options, "nothing changed: the board is sound.")
            return 1
        except board.BoardError as error:
            if error.kind != "damaged":
                raise
        if not _person_agrees(options, "Put the damaged board aside and begin a new one?"):
            return 1
        kept = board.set_aside()
        board.save({"version": 3, "holds": [], "queue": [], "down": {}})
    say(options, "a new board has begun; jobs that run put themselves back on it. The old one is kept as %s." % kept)


def down(options, command):
    _set_down(options.thing, {"why": store.clean_name(options.why), "since": store.now_text()})
    say(options, "%s is down: nobody gets it until `studio_lock up %s`." % (options.thing, options.thing))


def up(options, command):
    _set_down(options.thing, None)
    say(options, "%s works again." % options.thing)


def phone_status(options, command):
    """The kit's `--for phone status`: free (0) or in use (1)."""
    phone = next((one for one in report.document()["resources"] if one["name"] == "phone"), None) or {}
    holder = phone.get("held_by")
    print("studio_lock (phone): %s" % ("busy, held by %s for %s" % (holder["owner"], holder["job"]) if holder else
                                       "down, %s" % phone["down"] if phone.get("down") else "free"))
    return 1 if holder or phone.get("down") else 0


def note_down_or_up(options, command):
    """The kit's `--for X down` and `up`: written in the history, and nothing is held back."""
    state = options.name.split("-")[1]
    store.add_history(state, resource=options.thing, app=os.environ.get("STUDIO_LOCK_OWNER"), why=options.why)
    say(options, "written down: %s is %s." % (options.thing, "down" if state == "down" else "working again"))


def _set_down(thing, why):
    if not jobs.NAME.match(thing):
        raise ValueError("%r can't be the name of a thing" % thing)
    with board.locked():
        now = board.load()
        now["down"].pop(thing, None)
        if why:
            now["down"][thing] = why
        board.save(now)
    store.add_history("down" if why else "up", resource=thing, why=why and why["why"])
