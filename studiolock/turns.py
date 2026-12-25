"""Whose turn it is. Every waiting and running Studio Lock process comes by here every second or so; there is no service
in the background. One at a time, under the board's lock, each one drops what dead processes left, reads the computer (at
most once a second for all of them together), acts when memory runs out, and learns whether its own job starts now.
A waiting one looks without the lock first and takes it only when there is something to do, so a long line costs little.
"""
import contextlib
import json
import re
import time

from . import board, graphics, machine, person, process, rules, store

LOOK_SECONDS = 1.0              # how often anyone comes by
READINGS_KEPT = 4               # growth is seen over the last few
READINGS_KEPT_SECONDS = 12.0    # but nobody goes by one older than this
SEEN_SECONDS = 600.0            # how often the board says anew who still waits
FROZEN_SECONDS = 30.0           # a program that doesn't take its turn for this long is passed over until it comes by again
ENGINE = 5                      # marks the entries this version made; only their processes are ever paused


def take(ask=None, hold=None, wait=30.0, ended=None):
    """Come by once. With `ask` (a waiting job's entry): the booking when it starts now, else None, and the reason is in
    ask["why"]. With `hold` (a running job's booking): it is put back if the board lost it, unless
    the event `ended` says that the job is over. Raises ValueError when the process a claim is for has ended."""
    if ask and _only_waits(ask):
        return None
    with board.locked(wait):
        now = board.load()
        before = _signature(now)
        for dead in board.clean(now):
            _tell_ended(dead)
        if hold and not (ended and ended.is_set()):
            there = next((one for one in now["holds"] if one["id"] == hold["id"]), None)
            if there is None:
                now["holds"].append(hold)
                process.resume(processes(hold))         # the board that is gone may have been the only one to know of a pause
            else:                                       # (the copy that took a damaged board's place may not know the process)
                there.update(job_pid=hold["job_pid"], job_pid_start=hold["job_pid_start"])
        readings, fresh = _read_computer(now, bool(ask and ask["card"]))
        if ask and ask["id"] in _passed_over(readings[-1]):
            del readings[-1]["ready"][ask["id"]]
            _keep(readings)
        if fresh:
            _last_resort(now, readings)
        booking = why = None
        for_nobody = ask and _claim_ended(ask)
        if for_nobody:
            now["queue"] = [one for one in now["queue"] if one.get("id") != ask["id"]]
        elif ask:
            booking, why = _start_or_wait(now, readings, ask, locked=True)
        if _signature(now) != before:
            board.save(now)
    if for_nobody:
        raise ValueError("process %d has ended, so nothing was booked for it" % ask["for_process"]["pid"])
    if ask:
        ask["why"] = why
    return booking


def look(ask):
    """For a program that can't write the board: may its job start now, by the same rules? The booking, which stands on no
    board, or None and the reason in ask["why"]."""
    now = board.read() or board.read(board.copy_path()) or board.empty()
    board.clean(now)
    booking, ask["why"] = _start_or_wait(now, _read_computer(now, bool(ask["card"]))[0], ask)
    return booking


def name_process(hold, pid, started):
    """Put a booked job's process on the board before it does anything: from here on the booking lives as long as the job,
    whoever is killed. Raises an error when the job may not start: its booking is gone, or the person broke the glass."""
    with board.locked():
        now = board.load()
        there = next((one for one in now["holds"] if one["id"] == hold["id"]), None)
        if there is None:
            if not board.owner_lives(hold):             # its runner was killed, and its things may be someone else's by now
                raise board.BoardError("the booking has ended")
            there = dict(hold)                          # the board was lost
            now["holds"].append(there)
        there.update(job_pid=pid, job_pid_start=started)
        board.save(now, copy=False)
    if person.switch()["mode"] == "glass":              # (broken later than this, the glass finds the process on the board)
        raise board.BoardError("the person broke the glass")


def _only_waits(ask):
    """A look without the lock, which changes nothing: does this job still wait, with nothing to do on the board? Whatever
    else it finds is looked at again under the lock."""
    readings = last_readings()
    now = None if _old(readings) or ask["id"] in _passed_over(readings[-1]) or _claim_ended(ask) else board.read()
    if not now:
        return False
    before, dead = _signature(now), board.clean(now)
    booking, why = _start_or_wait(now, readings, dict(ask))        # a copy: a place in line is only taken under the lock
    if dead or booking or _signature(now) != before:
        return False
    ask["why"] = why
    return True


def _claim_ended(ask):
    claimed = ask.get("for_process")
    return bool(claimed) and not process.is_running(claimed["pid"], claimed["pid_start"])


def due():
    """Is it a second since anyone read the computer? A cheap look before taking the lock."""
    return _old(last_readings())


def _old(readings):
    return not readings or not 0 <= time.time() - readings[-1]["time"] < LOOK_SECONDS


def _signature(now):
    return json.dumps([now["holds"], now["queue"], now["down"]], sort_keys=True)


def _tell_ended(hold):
    """A booking whose processes are gone: the usual end of a claim, while a job gives its own back unless its runner died."""
    store.add_history("released", owner=hold["owner"], app=hold["owner"], job=hold.get("job"), hold=hold["id"],
                      project=hold.get("project"), outcome="ok" if hold.get("via") == "claim" else "lost", resource="pc",
                      held_minutes=round((store.seconds_since(hold.get("started")) or 0) / 60, 1))


# ---------------------------------------------------------------- reading the computer

def _read_computer(now, asks_for_card):
    """(the readings of the last seconds, oldest first, and whether this call made a new one). The graphics are looked at only
    while a job uses them or asks to."""
    kept = [one for one in last_readings() if 0 <= time.time() - one["time"] < READINGS_KEPT_SECONDS]
    wants_card = asks_for_card or any(entry.get("card") for entry in now["holds"] + now["queue"])
    if kept and time.time() - kept[-1]["time"] < LOOK_SECONDS:
        if wants_card and not kept[-1].get("graphics"):         # the first job that asks for them
            kept[-1].update(_graphics())
            _keep(kept)
        return kept, False
    everything, before = process.table(), kept[-1] if kept else None
    times = machine.processor_times()
    one = dict(machine.memory(), time=time.time(), times=times, used={}, card_used={},
               processor=machine.processor_percent(before and before["times"], times))
    one["ports_in_use"] = _ports_in_use(now)
    one.update(_graphics(before) if wants_card else {"graphics": None, "card": None})
    families = {hold["id"]: processes(hold, everything) for hold in now["holds"]}
    card_users = graphics.memory_by_process(one["card"], {pid for pids in families.values() for pid in pids}) if \
        one["card"] else {}
    for hold in now["holds"]:
        pids = families[hold["id"]]
        one["used"][hold["id"]] = round(process.memory_gb(pids, everything), 3)
        one["card_used"][hold["id"]] = round(sum(card_users.get(pid, 0.0) for pid in pids), 3)
        for most, now_used in (("peak", one["used"]), ("card_peak", one["card_used"])):
            if now_used[hold["id"]] > hold.get(most, 0.0) + 0.02:
                hold[most] = now_used[hold["id"]]
    kept = kept[1 - READINGS_KEPT:] + [one]
    one["ready"] = _ready(now, kept, before.get("ready", {}) if before else {})
    _keep(kept)
    return kept, True


def _keep(readings):
    with contextlib.suppress(OSError):                  # a full disk: the next look reads the computer again
        store.write_json(store.path("computer.json"), readings)


def _graphics(before=None):
    """The part of a reading about the graphics. `card`: as far as they limit anything, a card with memory of its own that can
    be read, else None."""
    known = before and before.get("graphics")           # (a chip that shares the memory stays one: no need to look again)
    found = known if known and known["kind"] == "shared" else graphics.now()
    return {"graphics": found, "card": found if found["kind"] == "card" else None}


def _ready(now, readings, earlier):
    """{ask id: since when it could have started}. Its own program starts it within a second or so, unless that is stopped
    (Ctrl+Z, a suspended agent): then it would hold everyone back for good."""
    readings[-1]["ready"] = earlier
    ready = {name for name, wait in decide(now, readings).items() if wait is None}
    ready |= _passed_over(readings[-1]) & {ask["id"] for ask in waiting(now)}      # (after decide: whoever that left out is here)
    return {name: earlier.get(name, time.time()) for name in ready}


def _passed_over(reading):
    return {name for name, since in reading.get("ready", {}).items() if time.time() - since > FROZEN_SECONDS}


def processes(hold, everything=None):
    """{id: start time} of everything a booked job runs. `everything`: a process table just read."""
    pid, started = (hold["job_pid"], hold.get("job_pid_start")) if hold.get("job_pid") else (
        hold.get("pid"), hold.get("pid_start"))
    if not pid:
        return {}
    return process.family(pid, started, everything or process.table(), group_name(hold["id"]))


def group_name(hold_id):
    """The name Windows keeps a job's processes together under."""
    return "Local\\studio-lock-%s" % hold_id


def last_readings():
    """The readings kept from the last seconds in which anyone looked, oldest first; empty when there are none."""
    kept = store.read_json(store.path("computer.json"))
    return kept if isinstance(kept, list) else []


# ---------------------------------------------------------------- deciding

def _start_or_wait(now, readings, ask, locked=False):
    """Keep this ask's place in line and start it when it is its turn. Returns (its booking or None, why it waits). The
    reason stays off the board: its numbers are new at every look, and each would be a save. `status` works it out."""
    ask.pop("why", None)
    before = next((one for one in now["queue"] if one.get("id") == ask["id"]), None) or _same_ask_before(now, ask)
    if before:                                          # it asked before: the same place in line, and nothing else of then
        ask.update({name: before[name] for name in ("since", "at", "room_since", "seen") if name in before})
        now["queue"][now["queue"].index(before)] = ask
    else:
        now["queue"].append(ask)
    answer = decide(now, readings, _ports_in_use(now) if locked else None, ask["id"])[ask["id"]]
    if answer and answer.for_room:
        ask.setdefault("room_since", time.time())
    if (store.seconds_since(ask.get("seen")) or 1e9) > SEEN_SECONDS:
        for one in waiting(now):                        # everyone's at once: one save, however long the line is
            one["seen"] = store.now_text()
    if person.switch()["mode"] == "glass":              # breaking the glass empties the line
        now["queue"] = []
    if answer:
        return None, answer.why
    booking = {key: value for key, value in ask.items() if key not in ("at", "seen", "room_since")}
    booking.update(booking.pop("for_process", {}), started=store.now_text())
    now["queue"].remove(ask)
    now["holds"].append(booking)
    return booking, None


def _same_ask_before(now, ask):
    """The place in line of the same job that asked before and went away, the earliest one."""
    return next((one for one in _in_line(now) if one.get("key") == ask["key"] and one["resources"] == ask["resources"] and
                 not board.owner_lives(one)), None)


def _in_line(now):
    """All asks of this version in the order they start. It is the same order for everyone who looks, also when two asks have
    the same time (Windows' clock may stand still for 15 ms): else each could see the other first, for good."""
    return sorted((ask for ask in now["queue"] if ask.get("engine") == ENGINE), key=lambda ask: (ask["at"], ask["id"]))


def waiting(now):
    """The asks somebody waits for, in the order they start."""
    return [ask for ask in _in_line(now) if board.owner_lives(ask)]


def move(ask_id, before_id):
    """Put one waiting job just before another. Only the person does this. False when one of them isn't waiting any more."""
    with board.locked():
        now = board.load()
        line = _in_line(now)
        mine, before = (next((ask for ask in line if ask["id"] == name), None) for name in (ask_id, before_id))
        if mine and before and mine is not before:
            first = line[0]["at"]
            line.remove(mine)
            line.insert(line.index(before), mine)
            for place, ask in enumerate(line):          # new times, a millisecond apart, all before anyone who comes later
                ask["at"] = first + 0.001 * (place - len(line))
            board.save(now)
        return bool(mine and before)


def decide(now, readings, ports_in_use=None, mine=None):
    """rules.decide for this board: {ask id: None (it starts now) or a rules.Wait}, without those passed over. A claim only holds its things: it may be
    there all day, and what its process uses shows in free memory already. `ports_in_use`: as of now, else the last reading
    says which. `mine`: the ask of the one who looks, which is there and so never passed over."""
    latest, over = readings[-1], _passed_over(readings[-1]) - {mine}
    asks = [ask for ask in waiting(now) if ask["id"] not in over]
    ports_in_use = latest.get("ports_in_use", []) if ports_in_use is None else ports_in_use
    line = [{"id": ask["id"], "title": "%s (%s)" % (ask["job"], ask["owner"]), "names": ask["resources"],
             "size": ask["mem_gb"], "inside": bool(ask.get("inside")), "card": ask.get("card"),
             "waited": max(0.0, time.time() - ask.get("room_since", 1e12))} for ask in asks]
    running = [_as_rules_see(hold, readings) for hold in now["holds"] if not hold.get("inside") and hold.get("via") != "claim"]
    computer = {"free": latest["free"], "committed": latest["committed"], "limit": latest["limit"],
                "cushion": rules.cushion(latest["total"] or 0), "card": latest.get("card")}
    return rules.decide(line, running, computer, _taken(now, ports_in_use), person.switch()["mode"])


def _taken(now, ports_in_use):
    """The named things nobody can have now, and why."""
    taken = {name: "in use by %s (%s)" % (hold["job"], hold["owner"]) for hold in now["holds"]
             for name in hold["resources"]}
    taken.update({name: "down: %s" % (why.get("why") if isinstance(why, dict) else why)
                  for name, why in now["down"].items()})
    return dict({name: "in use by a program outside Studio Lock" for name in ports_in_use}, **taken)


def _ports_in_use(now):
    """The ports somebody waits for that nobody booked and that a program has all the same. Only for the holder of the board's
    lock: on Windows the look takes the port for a moment, and a job that just got it would find it in use."""
    booked, found = {name for hold in now["holds"] for name in hold["resources"]}, []
    asks = [ask for ask in waiting(now) if ask.get("via") != "claim"]       # a claim is often for the program that has it
    for name in sorted({name for ask in asks for name in ask["resources"]} - booked):
        port = re.match(r"port-(\d{1,5})$", name)
        if port and int(port.group(1)) < 65536 and machine.port_in_use(int(port.group(1))):
            found.append(name)
    return found


def _as_rules_see(hold, readings):
    """A booking for the rules. One that another version made counts at what its job really uses, which free memory shows
    already: its size is a guess, and its pause is that version's own affair."""
    ours, latest = hold.get("engine") == ENGINE, readings[-1]
    used, before = latest["used"].get(hold["id"], 0.0), readings[0]["used"].get(hold["id"], 0.0)
    paused, size = (hold.get("paused"), hold.get("mem_gb")) if ours else (None, None)
    return {"id": hold["id"], "size": float(size or 0), "used": used,
            "grew": (used - before) / max(1, len(readings) - 1),            # memory comes in steps: seen over a few readings
            "age": store.seconds_since(hold.get("started")) or 0.0, "started": str(hold.get("started")),
            "paused": bool(paused), "paused_for": time.time() - paused["time"] if paused else 0.0,
            "card": hold.get("card"), "card_used": latest["card_used"].get(hold["id"], 0.0)}


# ---------------------------------------------------------------- the last resort

def _last_resort(now, readings):
    """Pause or resume jobs when rules.last_resort says so."""
    ours = {hold["id"]: hold for hold in now["holds"] if hold.get("engine") == ENGINE and hold.get("job_pid") and
            not hold.get("inside")}
    if readings[-1]["free"] is None or not ours:
        return
    running = [_as_rules_see(hold, readings) for hold in ours.values()]
    history = [{"free": one["free"], "commit_left": one["limit"] - one["committed"] if one["limit"] else None}
               for one in readings]
    act = rules.last_resort(running, history, readings[-1]["total"] or 0)
    for hold_id in act[1] if act else []:
        (pause if act[0] == "pause" else resume)(now, ours[hold_id])


def pause(now, hold):
    """Hold a job where it is. Written on the board before it happens, so whoever comes by after a crash resumes it."""
    pids = processes(hold)
    hold["paused"] = {"time": time.time(), "pids": sorted(pids.items())}
    board.save(now)
    held = process.pause(pids)
    more = {pid: started for pid, started in processes(hold).items() if pid not in pids}
    held.update(process.pause(more))                    # what it started in that moment
    hold["paused"]["pids"] = sorted(held.items())
    store.add_history("paused", owner=hold["owner"], job=hold["job"], hold=hold["id"])


def resume(now, hold):
    """Let a paused job go on: what the board says was held, and anything the job has now."""
    held = dict(hold.pop("paused")["pids"])
    process.resume({**processes(hold), **held})
    store.add_history("resumed", owner=hold["owner"], job=hold["job"], hold=hold["id"])
