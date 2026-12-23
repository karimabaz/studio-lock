"""The rules: who may start, why the others wait, and the last resort when memory still runs out.

Pure functions: numbers in, a decision out. Nothing here reads a file, a clock or the system, so the same functions run
in the tests, in a replay of real jobs and on the computer itself. The numbers were decided by such a replay: change one
only with a replay that says so.
"""
import collections
import math

PEAKS_KEPT = 3                  # a job counts at the highest of its own last measured peaks
UNMEASURED_GB = 3.0             # a job that was never measured counts as this much,
UNMEASURED_SHARE = 0.125        # or as this share of the computer's memory where that is less,
UNMEASURED_LEAST_GB = 0.5       # but never as less than this
YOUNG_SECONDS = 60              # for its first minute, what a job hasn't used yet is kept back for it
OVER_READINGS = 10              # for one over its size and still growing, what it takes in this many readings more
COMMIT_FULL = 0.92              # Windows: no new starts above this share of the commit limit
PASS_SECONDS = 30 * 60          # smaller jobs may start before one that doesn't fit, until it has waited this long for room
USING_GB = 4.0                  # while the person says "I'm using it", only jobs up to this size start

SHORT_SHARE = 0.25              # memory is short, and the last resort acts, below this share of the cushion
SHORT_GB = 1.5                  # or below this much, where that is more: Windows stands still well before nothing is left
SHORT_OF_ALL = 0.15             # but on a small computer no more than this share of all its memory
ENOUGH_SHARE = 0.5              # there is enough for a paused job to go on above this share of the cushion
ENOUGH_ABOVE_SHORT_GB = 0.5     # and at least this much above short
FLUTTER_GB = 0.1                # a smaller fall from one reading to the next is no fall then: free memory never stands still
PAUSE_SECONDS = 120             # or after this long, whatever memory says
READINGS_TO_ACT = 2             # it acts too when, at this pace, memory would be gone within this many readings,
READINGS_TO_ACT_SMALL = 4       # and sooner on a small computer, where little is left by then
SMALL_COMPUTER_GB = 32.0
GROWING_GB = 0.01               # less than this from one reading to the next is not growing
READINGS_AHEAD = 5              # it pauses as many jobs as it takes for memory to last this many readings more


def cushion(total_gb):
    """Memory that stays free when a job starts: 10 percent, in whole GB, at least 2 and at most 8."""
    return min(8.0, max(2.0, math.ceil(0.1 * total_gb)))


def size_of(peaks, total_gb):
    """What a job is counted at, from its own measured peaks (oldest first) and the computer's memory (None: not known)."""
    if peaks:
        return max(peaks[-PEAKS_KEPT:])
    return min(UNMEASURED_GB, max(UNMEASURED_LEAST_GB, UNMEASURED_SHARE * total_gb)) if total_gb else UNMEASURED_GB


def fits(size_gb, free_gb, cushion_gb):
    """Does this much memory leave the cushion free? Yes when nobody can tell how much is free."""
    return free_gb is None or free_gb - size_gb >= cushion_gb


def kept_back(job):
    """GB a running job is still expected to take, which free memory doesn't show yet."""
    if job["used"] > job["size"] and job["grew"] > GROWING_GB:          # nobody knows its end: at most as much again
        return min(OVER_READINGS * job["grew"], job["used"])
    young = job["age"] < YOUNG_SECONDS or job["paused"]
    return max(0.0, job["size"] - job["used"]) if young else 0.0


Wait = collections.namedtuple("Wait", "why for_room")     # why in plain words; for_room: not for a thing or the person


def decide(line, running, machine, taken, person="normal"):
    """Who starts now: {id: None} for a job that starts, {id: Wait} for one that doesn't.

    line      jobs in order: {id, title, names, size, inside, card, waited}; inside: part of a job that already runs;
              waited: seconds since it first waited for room (0 if it hasn't)
    running   jobs: {id, size, used, grew (GB from one reading to the next), age, paused, card, card_used}
    machine   {free, cushion, committed, limit, card: {free, total}}; free, limit and card may be None
    taken     named things nobody can have now, and why: {name: "in use by ..." or "down: ..."}
    person    "normal", "using", "paused" or "glass" (broken)
    """
    answers, taken, running, first = {}, dict(taken), list(running), None
    for job in line:
        why, for_room = _person_says(job, person) or _thing_in_use(job, taken), False
        if not why and not job["inside"]:               # a job inside a running one already has its room
            why = first or _no_room(job, running, machine)
            for_room = bool(why)
            if why and not first:
                minutes_left = math.ceil((PASS_SECONDS - job["waited"]) / 60)
                if minutes_left > 0:
                    why += ". Smaller jobs may go first for another %d minute%s" % (minutes_left, "s"[minutes_left == 1:])
                else:
                    why += ". Nothing goes before it now"
                    first = "someone earlier in line has waited long enough for room and goes first: %s" % job["title"]
            why = why or _card_full(job, running, machine)
        answers[job["id"]] = Wait(why, for_room) if why else None
        if not why:
            taken.update({name: "in use by a job that starts now" for name in job["names"]})
            if not job["inside"]:
                running.append(dict(job, used=0.0, grew=0.0, age=0.0, paused=False, card_used=0.0))
    return answers


def _person_says(job, person):
    if person == "glass":
        return "the person broke the glass: nothing starts until they restore it"
    if job["inside"]:                                   # the job around it already runs, and would only hang
        return None
    if person == "paused":
        return "the person paused new jobs"
    if person == "using" and job["size"] > USING_GB:
        return "the person is using the computer: only jobs up to %.0f GB start, this one needs %.1f GB" % (
            USING_GB, job["size"])
    return None


def _thing_in_use(job, taken):
    name = next((name for name in job["names"] if name in taken), None)
    return "%s is %s" % (name, taken[name]) if name else None


def _no_room(job, running, machine):
    """The computer has no room for this job now. With nothing running it starts whatever its size, or a job bigger than
    the room the person's own programs leave would wait for good; only the commit limit holds it even then."""
    commit = _commit_full(machine)
    return commit or (_memory_short(job, running, machine) if running else None)


def _commit_full(machine):
    if machine["limit"] and machine["committed"] > COMMIT_FULL * machine["limit"]:
        return "Windows has promised %.1f of the %.1f GB it can give out" % (machine["committed"], machine["limit"])
    return None


def _memory_short(job, running, machine):
    kept = sum(kept_back(other) for other in running)
    if fits(kept + job["size"], machine["free"], machine["cushion"]):
        return None
    young = "%.1f GB of it is kept for jobs that run already and " % kept if kept >= 0.05 else ""
    return "Needs %.1f GB of memory. %.1f GB is free, but %s%.0f GB always stays free" % (
        job["size"], machine["free"], young, machine["cushion"])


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


def short_and_enough(total_gb):
    """Free GB below which the last resort acts, and above which a paused job may go on."""
    short = max(SHORT_SHARE * cushion(total_gb), min(SHORT_GB, SHORT_OF_ALL * total_gb))
    return short, max(ENOUGH_SHARE * cushion(total_gb), short + ENOUGH_ABOVE_SHORT_GB)


def last_resort(running, readings, total_gb):
    """What to do when memory runs out all the same: ("pause", ids), ("resume", ids) or None.

    running   jobs Studio Lock started: {id, started, grew, paused, paused_for (seconds)}
    readings  the last readings, oldest first: {free, commit_left}; commit_left is None where there is no commit limit
    total_gb  all the computer's memory

    Pausing gives no memory back: it only stops the climb, so that a job which has what it needs can finish. It is
    never done to the only running job, and nothing is ever stopped.
    """
    if len(readings) < 3:
        return None
    short, enough = short_and_enough(total_gb)
    going, held = [r for r in running if not r["paused"]], [r for r in running if r["paused"]]
    ahead = READINGS_TO_ACT_SMALL if total_gb < SMALL_COMPUTER_GB else READINGS_TO_ACT
    lefts = [[r[what] for r in readings[-3:]] for what in ("free", "commit_left") if readings[-1][what] is not None]
    for left in lefts:
        if None in left:
            continue
        gone_soon = left[0] > left[1] > left[2] and left[2] < ahead * (left[0] - left[2]) / 2
        if gone_soon or left[2] < min(short, left[0]):          # (short: one small job that ends hides no climb)
            climbers = _to_pause(going, left[2])
            if climbers:
                return "pause", climbers
    if held:
        first = min(held, key=lambda r: r["started"])
        calm = all(None not in left and left[2] > enough and
                   max(left[0] - left[1], left[1] - left[2]) < FLUTTER_GB for left in lefts)
        if not going or calm or first["paused_for"] > PAUSE_SECONDS:
            return "resume", [first["id"]]
    return None


def _to_pause(going, left):
    """The fastest climbers, as many as it takes for what is left to last a few readings more; one job always goes on."""
    growing = sorted((r for r in going if r["grew"] > GROWING_GB), key=lambda r: -r["grew"])
    chosen = []
    while growing and len(chosen) < len(going) - 1 and READINGS_AHEAD * sum(r["grew"] for r in growing) > max(0.0, left):
        chosen.append(growing.pop(0)["id"])
    return chosen
