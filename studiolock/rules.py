"""The rules: who may start, why the others wait, and the last resort when memory still runs out.

Pure functions: numbers in, a decision out. Nothing here reads a file, a clock or the system, so the same functions run
in the tests, in a replay of real jobs and on the computer itself. The numbers were decided by such a replay: change one
only with a replay that says so.
"""
import math

PEAKS_KEPT = 3                  # a job counts at the highest of its own last measured peaks
UNMEASURED_GB = 3.0             # a job that was never measured counts as this much
YOUNG_SECONDS = 60              # for its first minute, what a job hasn't used yet is kept back for it
COMMIT_FULL = 0.92              # Windows: no new starts above this share of the commit limit
PROCESSOR_FULL = 95             # percent: no new starts while the processor has been above this for a while
USING_GB = 4.0                  # while the person says "I'm using it", only jobs up to this size start

SHORT_SHARE = 0.25              # the last resort acts below this share of the cushion (1.5 of 6 GB)
ENOUGH_SHARE = 0.5              # and a paused job goes on above this one (3 of 6 GB)
PAUSE_SECONDS = 120             # or after this long, whatever memory says
GROWING_GB = 0.05               # less than this between two readings is not growing


def cushion(total_gb):
    """Memory that stays free when a job starts: 10 percent, in whole GB, at least 2 and at most 8."""
    return min(8.0, max(2.0, math.ceil(0.1 * total_gb)))


def size_of(peaks):
    """What a job is counted at, from its own measured peaks (oldest first)."""
    return max(peaks[-PEAKS_KEPT:]) if peaks else UNMEASURED_GB


def kept_back(job):
    """GB a running job is still expected to take, which free memory doesn't show yet."""
    young = job["age"] < YOUNG_SECONDS or job["paused"]
    return max(0.0, job["size"] - job["used"]) if young else 0.0


def decide(line, running, machine, taken, person="normal"):
    """Who starts now: {id: None} for a job that starts, {id: reason} for one that waits, with the reason in plain words.

    line      jobs in order: {id, title, names, size, inside, card}; inside: part of a job that already runs
    running   jobs: {id, size, used, age, paused, card, card_used}
    machine   {free, cushion, processor_full, committed, limit, card: {free, total}}; free, limit and card may be None
    taken     named things in use: {name: who has it}
    person    "normal", "using", "paused" or "glass" (broken)
    """
    answers, taken, running, ahead = {}, dict(taken), list(running), None
    for job in line:
        reason = _person_says(job, person) or _thing_in_use(job, taken)
        if not reason and not job["inside"]:            # a job inside a running one already has its room
            reason = ahead or _no_room(job, running, machine)
            if reason and not ahead:
                ahead = "someone earlier in line waits for room: %s" % job["title"]
            reason = reason or _card_full(job, running, machine)
        answers[job["id"]] = reason
        if not reason:
            taken.update({name: "a job that starts now" for name in job["names"]})
            if not job["inside"]:
                running.append(dict(job, used=0.0, age=0.0, paused=False, card_used=0.0))
    return answers


def _person_says(job, person):
    if person == "glass":
        return "the person broke the glass: nothing starts until they restore it"
    if person == "paused":
        return "the person paused new jobs"
    if person == "using" and job["size"] > USING_GB:
        return "the person is using the computer: only jobs up to %.0f GB start, this one needs %.1f GB" % (
            USING_GB, job["size"])
    return None


def _thing_in_use(job, taken):
    name = next((name for name in job["names"] if name in taken), None)
    return "%s is in use by %s" % (name, taken[name]) if name else None


def _no_room(job, running, machine):
    """The computer has no room for this job now. With nothing running it starts whatever its size, or a job bigger than
    the room the person's own programs leave would wait for good; only the commit limit holds it even then."""
    commit = _commit_full(machine)
    if not running:
        return commit
    if machine["processor_full"]:
        return "the processor has been over %d%% busy for 10 seconds" % PROCESSOR_FULL
    return commit or _memory_short(job, running, machine)


def _commit_full(machine):
    if machine["limit"] and machine["committed"] > COMMIT_FULL * machine["limit"]:
        return "Windows has promised %.1f of the %.1f GB it can give out" % (machine["committed"], machine["limit"])
    return None


def _memory_short(job, running, machine):
    if machine["free"] is None:
        return None
    kept = sum(kept_back(other) for other in running)
    if machine["free"] - kept - job["size"] >= machine["cushion"]:
        return None
    return "it needs %.1f GB of memory and %.1f GB is free%s, of which %.0f GB always stays free" % (
        job["size"], machine["free"], ", %.1f GB kept for jobs that just started" % kept if kept >= 0.05 else "",
        machine["cushion"])


# A graphics card with memory of its own. A chip that shares the computer's memory needs none of this: there the memory
# rule covers graphics too. A job's `card` is the GB it was measured at, "?" for a job that uses the card and was never
# measured, or None.

CARD_YOUNG_SECONDS = 180


def _card_full(job, running, machine):
    card, others = machine["card"], [r for r in running if r["card"]]
    if not job["card"] or not card or not others:
        return None
    young = [r for r in others if r["age"] < CARD_YOUNG_SECONDS]
    if job["card"] == "?":
        if card["free"] < card["total"] / 2:
            return "nobody knows yet how much graphics memory it needs, and less than half the card is free"
        if any(r["card"] == "?" for r in young):
            return "another job of unknown graphics size just started"
        return None
    kept = sum(max(0.0, r["card"] - r["card_used"]) for r in young if r["card"] != "?")
    if card["free"] - kept - job["card"] >= 0.05 * card["total"]:
        return None
    return "it needs %.1f GB of graphics memory and %.1f GB is free" % (job["card"], max(0.0, card["free"] - kept))


def last_resort(running, readings, cushion_gb):
    """What to do when memory runs out all the same: ("pause", id), ("resume", id) or None.

    running   jobs Studio Lock started: {id, started, grew (GB since the last reading), paused, paused_for (seconds)}
    readings  the last readings, oldest first: {free, commit_left}; commit_left is None where there is no commit limit

    Pausing gives no memory back: it only stops the climb, so that a job which has what it needs can finish. It is
    never done to the only running job, and nothing is ever stopped.
    """
    if len(readings) < 3:
        return None
    going, held = [r for r in running if not r["paused"]], [r for r in running if r["paused"]]
    short, enough = SHORT_SHARE * cushion_gb, ENOUGH_SHARE * cushion_gb
    if len(going) > 1 and any(_falling(readings, what) and readings[-1][what] < short for what in ("free", "commit_left")):
        fastest = max(going, key=lambda r: r["grew"])
        if fastest["grew"] > GROWING_GB:
            return "pause", fastest["id"]
    if held:
        first = min(held, key=lambda r: r["started"])
        lefts = [readings[-1][what] for what in ("free", "commit_left") if readings[-1][what] is not None]
        calm = readings[-1]["free"] >= readings[-2]["free"] and min(lefts) > enough
        if not going or calm or first["paused_for"] > PAUSE_SECONDS:
            return "resume", first["id"]
    return None


def _falling(readings, what):
    last = [r[what] for r in readings[-3:]]
    return None not in last and last[0] > last[1] > last[2]
