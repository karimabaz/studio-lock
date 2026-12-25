"""What runs, what waits and why, as one document. The page, `status`, `report` and a paired phone all show this one.
Its shape is schema 1, which B7 Admin and B7 Launcher read: a field may be added, never renamed."""
import os
import secrets
import time

from . import __version__, board, graphics, machine, person, rules, store, turns

SCHEMA = 1
GRAPHICS_SECONDS = 10.0         # how long the page goes by one look at the graphics when no job uses them
_graphics_seen = {}
NO_READING = dict(machine.NOTHING, processor=None, used={})


def document(rows=None):
    """The status now. `rows`: this week's finished jobs, when they were read already. Raises BoardError when the board can't
    be read."""
    if turns.due():
        try:
            turns.take(wait=2.0)                        # nobody has looked lately: a fresh reading, dead jobs dropped
        except (board.BoardError, OSError):
            pass
    now, readings = board.load(), turns.last_readings()
    latest = readings[-1] if readings else NO_READING
    total, cushion = latest["total"] or 0, rules.cushion(latest["total"] or 0)
    cores, switch = os.cpu_count() or 1, person.switch()
    return {
        "schema": SCHEMA, "studio_lock": __version__, "time": store.now_text(), "host": store.HOST,
        "machine": {**identity(), "cores": cores, "memory_gb": round(total, 1),
                    "keep_cores": 0, "keep_memory_gb": cushion, "budget_cores": cores,
                    "budget_memory_gb": round(max(0.0, total - cushion), 1), "floor_gb": cushion},
        "booked": {"cores": len(now["holds"]), "memory_gb": round(sum(hold.get("mem_gb") or 0 for hold in now["holds"]), 1),
                   "gpu": any(hold.get("gpu") for hold in now["holds"])},
        "live": {"cpu_percent": _rounded(latest["processor"]), "free_memory_gb": _rounded(latest["free"]),
                 "gpu_percent": None, "commit_gb": _rounded(latest["committed"]),
                 "commit_limit_gb": _rounded(latest["limit"])},
        "graphics": _graphics(latest),
        "mode": dict(switch, mode="paused") if switch["mode"] == "glass" else switch,
        "lockdown": {"since": switch["set"] or ""} if switch["mode"] == "glass" else None,
        "running": [_running(hold, latest) for hold in now["holds"]],
        "waiting": _waiting(now, readings), "resources": _things(now),
        "week": _week(finished(7) if rows is None else rows), "phone": _phone_link(), "agents": []}


def has_room(now):
    """Would a job of the usual size start now?"""
    free = now["live"]["free_memory_gb"]
    return not now["running"] or rules.fits(rules.size_of([], now["machine"]["memory_gb"]), free, now["machine"]["floor_gb"])


def _job(entry, since):
    return {"owner": entry["owner"], "project": entry.get("project"), "agent": entry.get("agent"), "job": entry.get("job"),
            "type": entry["type"],
            "resources": entry["resources"], "cpu": entry.get("cpu") or 1, "memory_gb": round(entry.get("mem_gb") or 0, 1),
            "gpu": bool(entry.get("gpu")), "since": entry.get(since), "ticket": entry.get("ticket"),
            "minutes": round((store.seconds_since(entry.get(since)) or 0) / 60, 1)}


def _running(hold, latest):
    one = dict(_job(hold, "started"), hold=hold["id"], memory_now_gb=latest["used"].get(hold["id"]),
               expected_minutes=None, late_minutes=0)
    return dict(one, paused=True, paused_why="memory ran short; it goes on by itself") if hold.get("paused") else one


def _waiting(now, readings):
    """Who waits, in the order they start, each with the reason as of the last reading."""
    answers = turns.decide(now, readings) if readings else {}
    unknown = rules.Wait("its program has stopped answering, so others go first until it does" if readings else
                         "the computer can't be read now", False)
    found = []
    for place, ask in enumerate(turns.waiting(now)):
        answer = answers.get(ask["id"], unknown)
        found.append(dict(_job(ask, "since"), position=place + 1, name=ask["id"],
                          why=answer.why if answer else "it starts in a moment"))
    return found


def _graphics(latest):
    """Which kind they are, for people in `words`; free_gb and total_gb only for a card that can be read."""
    found = latest.get("graphics")
    if not found:
        if time.monotonic() - _graphics_seen.get("time", -1e9) > GRAPHICS_SECONDS:
            _graphics_seen.update(time=time.monotonic(), found=graphics.now())
        found = _graphics_seen["found"]
    free, total = _rounded(found.get("free")), _rounded(found.get("total"))
    words = {"shared": "Graphics: shares this computer's memory", "unreadable": "Graphics card: its memory can't be read",
             "none": None, "card": "Graphics card: %s of %s GB free" % (free, total)}[found["kind"]]
    return {"kind": found["kind"], "free_gb": free, "total_gb": total, "words": words}


def _rounded(number):
    return None if number is None else round(number, 1)


def _things(now):
    """Every named thing: the person's own from config.json, and whatever is booked or down now."""
    notes = {name: about.get("note", "") for name, about in store.config("resources").items() if isinstance(about, dict)}
    holders = {name: hold for hold in now["holds"] for name in hold["resources"]}
    found = []
    for name in sorted(set(notes) | set(holders) | set(now["down"])):
        hold, why = holders.get(name), now["down"].get(name)
        found.append({"name": name, "note": notes.get(name, ""), "gpu": False,
                      "down": why.get("why") if isinstance(why, dict) else why,
                      "held_by": hold and {"owner": hold["owner"], "job": hold.get("job"), "since": hold.get("started")}})
    return found


def _phone_link():
    """Whether phones are answered and how many are paired, never which. Phone link may not be in this copy."""
    try:
        from . import phone_state
    except ImportError:
        return {"on": False, "phones": 0}
    return phone_state.summary()


def identity():
    """{"id", "name"}: what other programs know this computer by."""
    return {"id": _machine_id(), "name": _machine_name()}


def _machine_id():
    """This computer's lasting id: random, made once, so other programs can tell computers apart."""
    kept = store.read_json(store.path("machine.json"))
    if isinstance(kept, dict) and isinstance(kept.get("id"), str):
        return kept["id"]
    made = secrets.token_hex(16)
    store.write_json(store.path("machine.json"), {"id": made, "created": store.now_text()})
    return made


def _machine_name():
    name = store.config("machine").get("name")
    return store.clean_name(name, 60) if isinstance(name, str) and name.strip() else store.HOST


# ---------------------------------------------------------------- finished jobs

def finished(days):
    """The rows of jobs that ended in the last days, oldest first."""
    return [row for row in store.read_history() if row.get("kind") == "released" and
            (store.seconds_since(row.get("time")) or 0) < 86400 * days]


def _week(rows):
    owners = {}
    for row in rows:
        one = owners.setdefault(str(row.get("owner") or row.get("app") or "?"), {
            "jobs": 0, "hours": 0.0, "waited_minutes": 0.0, "ran_long": 0, "failed": 0, "stuck": 0})
        one["jobs"] += 1
        one["hours"] = round(one["hours"] + (row.get("held_minutes") or 0) / 60, 2)
        one["waited_minutes"] = round(one["waited_minutes"] + (row.get("waited_minutes") or 0), 1)
        one["failed"] += row.get("outcome") not in ("ok", "lost", None)
        one["stuck"] += row.get("outcome") == "lost"
    return {"days": 7, "down_minutes": 0, "owners": owners}


# ---------------------------------------------------------------- as text

def as_text(now):
    """The document as the lines `status` prints."""
    live = now["live"]
    lines = ["Studio Lock %s on %s: %s of %s GB memory free, processor %s%% busy, switch: %s" % (
        now["studio_lock"], now["machine"]["name"], _shown(live["free_memory_gb"]), _shown(now["machine"]["memory_gb"]),
        _shown(live["cpu_percent"]), "the glass is broken" if now["lockdown"] else now["mode"]["mode"])]
    if now["graphics"]["words"]:
        lines.append("  " + now["graphics"]["words"])
    for one in now["running"]:
        lines.append("  runs   %s (%s) for %.0f min, %s of %.1f GB%s%s" % (
            one["job"], one["owner"], one["minutes"], _shown(one["memory_now_gb"]), one["memory_gb"], _with(one),
            ", paused: %s" % one["paused_why"] if one.get("paused") else ""))
    for one in now["waiting"]:
        lines.append("  waits  %s (%s) for %.0f min%s: %s" % (one["job"], one["owner"], one["minutes"], _with(one),
                                                              one["why"]))
    if not now["running"] and not now["waiting"]:
        lines.append("  nothing runs and nothing waits")
    for one in now["resources"]:
        holder = one["held_by"]
        state = "down, %s" % one["down"] if one["down"] else \
            "in use by %s (%s)" % (holder["job"], holder["owner"]) if holder else "free"
        lines.append("  %s: %s" % (one["name"], state))
    return "\n".join(lines)


def _with(one):
    return ", with %s" % " and ".join(one["resources"]) if one["resources"] else ""


def _shown(number):
    return "?" if number is None else "%.1f" % number


def history_text(rows):
    """Finished jobs as a table."""
    lines = ["%-19s %-20s %-28s %8s %8s %9s  %s" % ("ended", "project", "job", "waited", "ran", "memory", "how")]
    for row in rows[-200:]:
        lines.append("%-19s %-20.20s %-28.28s %6.1f m %6.1f m %6s GB  %s" % (
            str(row.get("time"))[:19], row.get("project") or row.get("owner") or "?", row.get("job") or "?",
            row.get("waited_minutes") or 0, row.get("held_minutes") or 0, _shown(row.get("peak_mem_gb")),
            row.get("outcome") or "?"))
    return "\n".join(lines)
