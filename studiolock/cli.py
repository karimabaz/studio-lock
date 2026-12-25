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
  studio_lock claim phone --pid 1234      book a thing for a process started some other way; `release` gives it back

Exit codes: the command's own; 75: nothing ran, it isn't this job's turn yet; 77: a claim could not be written down.
Studio Lock keeps the line and gives no permission: a job whose program can't write the line runs all the same."""
IGNORED = ("--minutes", "--type", "--cpu", "--mem", "--priority", "--ready-by", "--gpu-mem", "--estimate", "--model-file",
           "--blocking", "--flex", "--scope", "--tests", "--timeout", "--agent", "--model", "--effort", "--agent-version",
           "--agent-src", "--agent-reported", "--cmd-key")


def main(argv):
    """Run one command line. Returns the exit code."""
    for stream in (sys.stdout, sys.stderr):             # a name this terminal can't show never stops a command
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    cut = argv.index("--") if "--" in argv else len(argv)
    options, command = parser().parse_args(_without_pausable(argv[:cut])), argv[cut + 1:]
    try:
        return options.act(options, command) or 0
    except jobs.NotNow as error:
        say(options, "BUSY: %s. Nothing ran. Do other work and run the same command again later (it keeps its place), or "
                     "use `studio_lock start -- ...` to have it run by itself when its turn comes." % error, state="busy")
        return BUSY
    except BrokenPipeError:                             # whoever read the messages has gone: __main__ ends quietly
        raise
    except (board.BoardError, OSError) as error:        # OSError: before a job started, or jobs.run would have dealt with it
        error = error if isinstance(error, board.BoardError) else board.trouble(error)
        no_access = error.kind == "access"
        say(options, ("NO ACCESS: %s. Nothing was changed. Go on without it." if no_access else
                      "BUSY: %s. Nothing ran. Try again in a moment.") % error,
            state="no_access" if no_access else "busy")
        return NO_ACCESS if no_access else BUSY
    except ValueError as error:
        say(options, "%s. Nothing ran." % error, state="refused")
        return 2


def _without_pausable(words):
    """An old option that took "yes", "no" or nothing: what follows it otherwise is a thing the job needs."""
    left = []
    for place, word in enumerate(words):
        if word.split("=")[0] != "--pausable" and not (word in ("yes", "no") and words[place - 1:place] == ["--pausable"]):
            left.append(word)
    return left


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

    def command(name, act, about, **more):
        one = commands.add_parser(name, help=about, description=about, allow_abbrev=False, **more)
        one.set_defaults(act=act)
        one.add_argument("--json", action="store_true", help="as JSON")
        return one.add_argument
    for name, act, about in (("run", run, "run a command when there is room"),
                             ("start", start, "keep a place in line; a ticket comes back at once"),
                             ("claim", claim, "book a thing for a process started some other way")):
        add = command(name, act, about)
        add("things", nargs="*", metavar="THING", help="what the job needs to itself: phone, port-3000, any name")
        add("--owner", help="who asks (default: the project)")
        add("--job", help="a few words on what the job is (default: from the command)")
        add("--wait", type=float, metavar="MINUTES", help="how long to wait for its turn (default: half a minute)")
        add("--gpu", action="store_true", help="it uses the graphics card")
        add("--to-stderr", action="store_true", help="messages on standard error")
        add("--ticket", action="store_true", help="run: when it can't start now, do as `start` does")
        for old in IGNORED:
            add(old, action="append", help=argparse.SUPPRESS)
        add("--overnight", action="store_true", help=argparse.SUPPRESS)
        if name == "claim":
            add("--pid", type=int, required=True, help="the process; the booking ends when it does")
    add = command("ticket", ticket, "a ticket's state or output, or cancel it")
    add("what", choices=["status", "log", "cancel", "list"])
    add("id", nargs="?")
    add("--wait", type=float, nargs="?", const=40, default=0, metavar="SECONDS", help="wait for its end, at most 40 seconds")
    add("--all", action="store_true", help="the whole output")
    add("--owner", help=argparse.SUPPRESS)
    add = command("release", release, "give back what `claim` booked")
    add("--owner")
    add("--hold", metavar="ID", help="this booking (default: the owner's newest)")
    add("--all", action="store_true", help="everything this owner claimed")
    add("--thing", help="only one with this thing")
    add("--not-thing", metavar="THING", help="only one without it")
    add("--outcome", choices=["ok", "failed", "stopped"], default="ok", help=argparse.SUPPRESS)
    command("status", status, "what runs, what waits and why (exit code 0: a usual job would start now)")
    add = command("page", open_page, "the same as a page in the browser, with the person's buttons", aliases=["dashboard"])
    add("--address", action="store_true", help="only say where it is")
    for old in ("--open", "--reorder"):
        add(old, action="store_true", help=argparse.SUPPRESS)
    add = command("report", report_command, "the status as JSON, for other programs")
    add("--format", choices=["json"], help=argparse.SUPPRESS)
    add("--out", metavar="FILE", help="write it to a file instead")
    add = command("history", history, "the last jobs: waits, lengths, memory, how they ended")
    add("--days", type=float, default=7)
    add("--by", help=argparse.SUPPRESS)
    add = command("phone", phone, "Phone link: see this computer's jobs in a phone app, encrypted, on your own network")
    add("what", choices=["pair", "on", "off", "list", "forget", "serve"])
    add("which", nargs="?", metavar="PHONE", help="forget: its name or id")
    add("--port", type=int, help="pair: another port than 47823")
    add("--host", action="append", metavar="ADDRESS", help="pair: the address to put in the code")
    add = command("mode", mode, "the person's switch: paused (nothing new starts), using (only small jobs), normal")
    add("mode", nargs="?", choices=["normal", "using", "paused"], help="without one: say what it is on")
    add("--hours", type=float, help="go back to normal by itself after this long")
    command("break-glass", break_glass, "the person: stop every job and let nothing start")
    command("restore", restore, "the person: after break-glass, let jobs start again")
    command("reset-board", reset_board, "the person: put a damaged board aside and begin a new one")
    for name in ("down", "up"):
        add = command(name, note, "write in the history that a thing is broken, or works again")
        add("thing")
        add("--why")
    commands.add_parser("_phone").set_defaults(act=phone_status)
    commands.add_parser("_page").set_defaults(act=serve_page)
    commands.add_parser("_runner").set_defaults(act=lambda options, command: tickets.runner(options.id, command))
    commands.choices["_runner"].add_argument("id")
    return top


# ---------------------------------------------------------------- running jobs

def _owner(options):
    return store.clean_name(options.owner or os.environ.get("STUDIO_LOCK_OWNER") or jobs.project(), 60)


def _ask(options, command=None, via="run", pid=None):
    return jobs.ask_for(_owner(options), options.job or _name_for(command or ["a claim"]), options.things, command, via, pid,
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
    _need(command, options)
    outer = jobs.outer_job()
    around = jobs.things_around(outer) if outer else []
    extra = set(options.things) - {"gpu"} - set(around)
    if outer and not extra:
        return _started(options, command, lambda: jobs.run_inside(command))
    ask = _ask(options, command)
    if outer:                                           # it already has its room: only the new things are asked for
        ask.update(inside=True, resources=sorted(extra), around=around)

    def tell(why):
        say(options, "waiting: %s." % why, state="waiting")
        _keep_for_phones()
    try:
        booking = jobs.wait_for_turn(ask, 0 if options.ticket else _seconds(options), tell)
    except jobs.NotNow:
        if not options.ticket:
            raise
        return start(options, command) or BUSY
    if booking.get("unwritten"):
        say(options, "%s, so this job isn't counted in the line. It runs all the same. If the job itself is refused something, "
                     "run it outside the sandbox." % booking["unwritten"], state="not_in_line")
    return _started(options, command, lambda: jobs.run(booking, command, started=_keep_for_phones))


def _keep_for_phones(child=None):
    """See to it that paired phones find this computer. Only while a job runs or waits, so that it costs none of them time."""
    from . import serving
    serving.keep_for_phones()


def _started(options, command, act):
    try:
        return act()
    except (OSError, ValueError) as error:
        say(options, "%s could not be started: %s." % (os.path.basename(command[0]), error), state="not_started")
        return 127


def _need(command, options):
    if not command:
        raise ValueError("put the command to run after --, for example: studio_lock %s -- npm test" % options.name)


def start(options, command):
    _need(command, options)
    try:
        made, new = tickets.start(_ask(options, command, "ticket"), command)
    except tickets.NoneKept as error:                   # nothing was started yet: it runs here and now
        say(options, "no ticket can be kept: %s. So the job waits and runs right here, until its end." % error, state="no_ticket")
        options.ticket = False
        return run(options, command)
    _keep_for_phones()
    again = "studio_lock ticket status %s --wait" % made["id"]
    if new and made["state"] == "lost":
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
    booking = jobs.wait_for_turn(_ask(options, None, "claim", options.pid), _seconds(options))
    say(options, "booked %s for %s (booking %s). It ends with process %d, or with `studio_lock release --hold %s`." % (
        " and ".join(booking["resources"]) or "room", booking["job"], booking["id"], options.pid, booking["id"]),
        state="booked", booking=booking["id"])


def release(options, command):
    given = jobs.release(_owner(options), options.hold, options.all, options.outcome, options.thing, options.not_thing)
    for hold in given:
        say(options, "gave back %s." % (" and ".join(hold["resources"]) or hold["job"]), state="released", booking=hold["id"])
    if not given:
        say(options, "%s has no such claim to give back." % _owner(options), state="nothing_booked")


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
    if tickets.began(found):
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
        try:
            store.write_text(os.path.abspath(options.out), text)
        except OSError as error:
            raise ValueError("%s can't be written: %s" % (options.out, error))
    else:
        sys.stdout.write(text)


def history(options, command):
    rows = report.finished(options.days)
    print(json.dumps(rows, indent=1) if options.json else report.history_text(rows))


# ---------------------------------------------------------------- the person's own

def _person_agrees(options, question):
    """A Yes from the person's own screen. On Linux, where there may be no screen, one typed at a terminal counts too."""
    answer = person.says_yes(question)
    if answer is None and sys.platform.startswith("linux") and sys.stdin and sys.stdin.isatty() and sys.stdout.isatty():
        answer = input("%s Type yes: " % question).strip().lower() == "yes"
    if not answer:
        say(options, "nothing changed: only the person at this computer decides that%s." % (
            ", and there is no screen here to ask on" if answer is None else " and there was no Yes"))
    return bool(answer)


def mode(options, command):
    if not options.mode:
        now, by = person.switch(), person.turned_by()
        say(options, "the glass is broken: nothing starts until `studio_lock restore`." if now["mode"] == "glass" else
            "the switch is on %s%s%s." % (now["mode"], " until %s" % now["until"] if now["until"] else "", 
                                          "" if by == "the person" or now["mode"] == "normal" else ", turned by " + by),
            state=now["mode"])
        return 0
    if person.switch()["mode"] == "glass":
        say(options, "nothing changed: the glass is broken. `studio_lock restore` mends it.")
        return 1
    if not person.turn(options.mode, options.hours, lambda: _person_agrees(options, person.QUESTIONS["switch"])):
        return 1
    say(options, "the switch is on %s%s." % (options.mode, " for %g hours" % options.hours if options.hours else ""))


def phone(options, command):
    try:
        from . import phone as link
    except ImportError:
        raise ValueError("Phone link isn't in this copy of Studio Lock")
    return link.command(options, lambda text: say(options, text),
                        lambda question, *words: _person_agrees(options, person.QUESTIONS[question] % words))


def break_glass(options, command):
    if not _person_agrees(options, person.QUESTIONS["break"]):
        return 1
    say(options, jobs.break_glass())


def restore(options, command):
    if not _person_agrees(options, person.QUESTIONS["restore"]):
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
        board.save(board.empty())
    say(options, "a new board has begun; jobs that run put themselves back on it. The old one is kept as %s." % kept)


def phone_status(options, command):
    """The studio PC's `--for phone status`: free (0) or in use (1)."""
    phone = next((one for one in report.document()["resources"] if one["name"] == "phone" and one["held_by"]), None)
    print("studio_lock (phone): %s" % ("busy, held by %(owner)s for %(job)s" % phone["held_by"] if phone else "free"))
    return 1 if phone else 0


def note(options, command):
    if options.name == "up":                            # an older version may have marked it on the board
        with board.locked():
            now = board.load()
            if now["down"].pop(options.thing, None):
                board.save(now)
    store.add_history(options.name, resource=options.thing, app=os.environ.get("STUDIO_LOCK_OWNER"), why=options.why)
    say(options, "written down: %s is %s." % (options.thing, "down" if options.name == "down" else "working again"))
