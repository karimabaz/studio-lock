"""Build Studio Lock's public numbers file from a Studio Lock history file.

Only fields on an allow-list leave the machine. Project names are replaced by random names kept in a private map
that never goes in the repo; free text (job names, commands, wait sentences, paths, code versions, owners) never
leaves at all. Times are reduced to whole days. AI tool names and the machine's details stay, by the owner's choice.

    python3 tools/public_numbers.py --history studio_history.jsonl --names private/public-names.json \
        --machine numbers/machine.json --out numbers --days 7 [--rollup ~/.studio-lock/machine-hours.jsonl]

With --rollup (Studio Lock's machine rollup, docs/METRICS.md), each day also gets three numbers from it, and only
these: machine_busy_pct, outside_share and bypass_rate (load from outside Studio Lock), and machine_hours_sampled.
Each day also counts finished jobs by run length band (runs_by_length_band, passed_by_length_band): counts only.

The output format is described in numbers/README.md (schema 1).
"""
import argparse
import collections
import datetime
import json
import os
import random
import re

SCHEMA = 1

# Random names: two words, chosen at random (never derived from the real name, so they can't be guessed back).
WORDS_A = ["Amber", "Cobalt", "Coral", "Copper", "Ember", "Fern", "Frost", "Granite", "Harbor", "Indigo", "Juniper",
           "Lantern", "Maple", "Meadow", "Nimbus", "Onyx", "Orchid", "Pebble", "Quartz", "Saffron", "Sage", "Slate",
           "Tidal", "Willow"]
WORDS_B = ["Badger", "Crane", "Falcon", "Finch", "Fox", "Heron", "Ibis", "Jay", "Kestrel", "Lynx", "Marten", "Otter",
           "Owl", "Puffin", "Raven", "Robin", "Seal", "Sparrow", "Stoat", "Swift", "Tern", "Vole", "Wren", "Yak"]

# Fixed wait categories, matched on Studio Lock's own wait sentences; the sentence itself never leaves.
WAIT_CATEGORIES = [
    ("memory", r"memory|commit limit|\bGB\b|room"),
    ("graphics", r"graphics|gpu"),
    ("device", r"phone|device|signed out|usb|camera|microphone|clipboard|desktop"),
    ("person_at_computer", r"person at this computer|presence|paused|i'm using it"),
    ("lockdown", r"glass|lock(ed)? down"),
    ("turn_order", r"waiting behind|letting|fair turn|turn"),
    ("processor", r"processor|busy right now|cores|cpu"),
]

# Notes a fair reader needs for any period that includes these days.
DATED_NOTES = [
    ("2026-12-17", "Studio Lock 4 went into use on Dec 15, 2026. On Dec 17 three fixes went live (6:04 pm, 6:17 pm "
                   "and 8:32 pm Eastern): before them, Studio Lock 4 sometimes held jobs back while memory was free."),
]

TASK_TYPES = {"test", "build", "capture", "render", "ai", "install", "other"}
APP_KINDS = {"professional", "game", "web"}
AI_TOOLS = {"antigravity": "Antigravity", "codex": "Codex", "claude": "Claude Code", "claude-code": "Claude Code",
            "gemini": "Gemini CLI", "cursor": "Cursor", "openclaw": "OpenClaw", "hermes": "Hermes"}


def norm(s):
    return re.sub(r"[^a-z0-9]+", " ", str(s or "").lower()).strip()


def load_names(path, aliases):
    names = {}
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            names = json.load(f).get("names", {})
    return names


def public_name(app, names, aliases, rng):
    key = aliases.get(norm(app), norm(app))
    if not key:
        return None
    if key not in names:
        taken = set(names.values())
        while True:
            n = "%s %s" % (rng.choice(WORDS_A), rng.choice(WORDS_B))
            if n not in taken:
                break
        names[key] = n
    return names[key]


def wait_category(why):
    w = (why or "").lower()
    for cat, rx in WAIT_CATEGORIES:
        if re.search(rx, w):
            return cat
    return "other"


def day_of(t):
    return (t or "")[:10]


def r1(x):
    return round(float(x), 1)


# Run length bands, as Studio Lock's insights name them (run_size): each day gets runs and passed per band, and
# nothing else from run size (no project, tool or command).
RUN_LENGTH_BANDS = (("under_1_min", 0.0, 1.0), ("1_to_5_min", 1.0, 5.0), ("5_to_20_min", 5.0, 20.0),
                    ("20_to_40_min", 20.0, 40.0), ("40_min_plus", 40.0, None))


def length_band(wall_seconds):
    if not isinstance(wall_seconds, (int, float)) or isinstance(wall_seconds, bool) or wall_seconds < 0:
        return None
    m = wall_seconds / 60.0
    for name, lo, hi in RUN_LENGTH_BANDS:
        if m >= lo and (hi is None or m < hi):
            return name
    return None


ROLLUP_FIELDS = ("machine_hours_sampled", "machine_busy_pct", "outside_share", "bypass_rate")   # the allow-list


def number(h, k):
    v = h.get(k)
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) else 0.0


def rollup_days(path):
    """{day: the ROLLUP_FIELDS} from machine-hours.jsonl (and .1 beside it): whole days only, never an hour."""
    sums = collections.defaultdict(lambda: collections.Counter())
    seen = set()
    for p in (path + ".1", path):
        if not os.path.exists(p):
            continue
        with open(p, encoding="utf-8") as f:
            for line in f:
                try:
                    h = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(h, dict) or not isinstance(h.get("hour"), str):
                    continue
                if h["hour"] in seen:                   # an hour written twice (a failed rotation) counts once
                    continue
                seen.add(h["hour"])
                d = sums[h["hour"][:10]]
                d["seconds"] += number(h, "seconds")
                d["cap"] += number(h, "seconds") * number(h, "cores")
                for k in ("busy_core_s", "inside_core_s", "outside_core_s", "outside_heavy_core_s"):
                    d[k] += number(h, k)
    out = {}
    for day, d in sums.items():
        share = d["inside_core_s"] + d["outside_core_s"]
        heavy = d["inside_core_s"] + d["outside_heavy_core_s"]
        out[day] = {"machine_hours_sampled": r1(d["seconds"] / 3600),
                    "machine_busy_pct": r1(100 * d["busy_core_s"] / d["cap"]) if d["cap"] else None,
                    "outside_share": round(d["outside_core_s"] / share, 3) if share else None,
                    "bypass_rate": round(d["outside_heavy_core_s"] / heavy, 3) if heavy else None}
    return out


def build(history, names, aliases, machine, days, today, rng, rollup=None):
    rows = []
    with open(history, encoding="utf-8") as f:
        for line in f:
            line = line.strip()
            if line:
                try:
                    rows.append(json.loads(line))
                except ValueError:
                    pass
    end = today
    start = end - datetime.timedelta(days=days - 1)
    span = {(start + datetime.timedelta(days=i)).isoformat() for i in range(days)}

    per_day = collections.defaultdict(lambda: {
        "jobs_finished": 0, "exit_ok": 0, "exit_nonzero": 0, "stopped": 0,
        "core_hours": 0.0, "job_hours": 0.0, "graphics_jobs": 0, "phone_jobs": 0,
        "by_task_type": collections.Counter(), "by_app_kind": collections.Counter(),
        "by_ai_tool": collections.Counter(), "by_studio_lock_version": collections.Counter(),
        "waits": 0, "wait_minutes": 0.0, "waits_by_cause": collections.Counter(),
        "wait_minutes_by_cause": collections.Counter(), "memory_guard_events": 0,
        "runs_by_length_band": collections.Counter(), "passed_by_length_band": collections.Counter()})
    per_project = collections.defaultdict(lambda: {"jobs_finished": 0, "core_hours": 0.0, "job_hours": 0.0,
                                                    "wait_minutes": 0.0, "peak_memory_gb": 0.0})
    last_why = {}
    for r in rows:
        d = day_of(r.get("time"))
        kind = r.get("kind")
        key = r.get("wait_id") or (r.get("app"), r.get("job"))
        if kind == "busy":
            last_why[key] = r.get("why") or r.get("cause") or ""
        if d not in span:
            continue
        p = per_day[d]
        if kind == "memory" and r.get("why"):
            p["memory_guard_events"] += 1
        if kind == "claimed":
            wm = r.get("waited_minutes")
            if isinstance(wm, (int, float)) and wm > 0:
                cat = wait_category(last_why.get(key, ""))
                p["waits"] += 1
                p["wait_minutes"] += wm
                p["waits_by_cause"][cat] += 1
                p["wait_minutes_by_cause"][cat] += wm
                name = public_name(r.get("app") or r.get("owner"), names, aliases, rng)
                if name:
                    per_project[name]["wait_minutes"] += wm
        if kind != "released":
            continue
        p["jobs_finished"] += 1
        out = r.get("outcome")
        p["exit_ok" if out == "ok" else "stopped" if out == "stopped" else "exit_nonzero"] += 1
        cs = r.get("cpu_seconds")
        ws = r.get("wall_seconds")
        if isinstance(cs, (int, float)):
            p["core_hours"] += cs / 3600.0
        if isinstance(ws, (int, float)):
            p["job_hours"] += ws / 3600.0
        band = length_band(ws)
        if band:
            p["runs_by_length_band"][band] += 1
            if out == "ok":
                p["passed_by_length_band"][band] += 1
        if r.get("gpu") is True:
            p["graphics_jobs"] += 1
        if r.get("resource") == "phone":
            p["phone_jobs"] += 1
        tt = r.get("task_type") if r.get("task_type") in TASK_TYPES else "other"
        p["by_task_type"][tt] += 1
        ak = r.get("app_kind") if r.get("app_kind") in APP_KINDS else "not reported"
        p["by_app_kind"][ak] += 1
        p["by_ai_tool"][AI_TOOLS.get(str(r.get("agent") or "").lower(), "not reported")] += 1
        v = str(r.get("v") or "")
        p["by_studio_lock_version"]["4" if v.startswith("4") else "3" if v.startswith("3") else "not reported"] += 1
        name = public_name(r.get("app") or r.get("owner"), names, aliases, rng)
        if name:
            q = per_project[name]
            q["jobs_finished"] += 1
            if isinstance(cs, (int, float)):
                q["core_hours"] += cs / 3600.0
            if isinstance(ws, (int, float)):
                q["job_hours"] += ws / 3600.0
            pm = r.get("peak_mem_gb")
            if isinstance(pm, (int, float)):
                q["peak_memory_gb"] = max(q["peak_memory_gb"], pm)

    def plain(p):
        o = {}
        for k, v in p.items():
            if isinstance(v, collections.Counter):
                o[k] = {a: (r1(b) if isinstance(b, float) else b) for a, b in sorted(v.items())}
            elif isinstance(v, float):
                o[k] = r1(v)
            else:
                o[k] = v
        return o

    daily = [dict(date=d, **plain(per_day[d])) for d in sorted(span) if d in per_day]
    if rollup:
        got = rollup_days(rollup)
        for e in daily:
            e.update({k: v for k, v in (got.get(e["date"]) or {}).items() if k in ROLLUP_FIELDS})
    projects = [dict(project=n, **{k: (r1(v) if isinstance(v, float) else v) for k, v in q.items()})
                for n, q in sorted(per_project.items(), key=lambda x: -x[1]["core_hours"])]
    return {
        "schema": SCHEMA,
        "what": "Studio Lock by B7: one studio PC shared by several AI coding agents. Daily totals only.",
        "period": {"from": start.isoformat(), "to": end.isoformat(), "days": days},
        "generated": datetime.date.today().isoformat(),
        "machine": machine,
        "daily": daily,
        "projects": projects,
        "notes": [
            "Project names are random stand-ins; the same project keeps the same name from week to week.",
            "exit_nonzero means the job's command ended with an error code (for example a test run that found a "
            "failing test). It is the agents' work, not a Studio Lock result.",
            "core_hours is processor time used by jobs; job_hours is how long jobs ran, end to end.",
            "runs_by_length_band and passed_by_length_band count finished jobs by how long they ran (under 1, 1 to 5, "
            "5 to 20, 20 to 40, 40+ minutes) and how many of them ended without an error code.",
            "Waits count jobs that waited before starting, by Studio Lock's reason, in fixed categories.",
            "One machine, real work, not a lab test. Heat readings are left out until the chip temperature is "
            "confirmed.",
        ],
    }


def main():
    a = argparse.ArgumentParser()
    a.add_argument("--history", required=True)
    a.add_argument("--names", required=True, help="private map of real project keys to random names (never commit)")
    a.add_argument("--aliases", help="private file: {\"alias\": \"canonical\"} for one project under several names")
    a.add_argument("--machine", required=True)
    a.add_argument("--out", required=True)
    a.add_argument("--days", type=int, default=7)
    a.add_argument("--to", help="last day, YYYY-MM-DD (default: yesterday)")
    a.add_argument("--extra-note", action="append", default=[])
    a.add_argument("--rollup", help="Studio Lock's machine-hours.jsonl, for the machine's daily totals")
    x = a.parse_args()
    aliases = {}
    if x.aliases and os.path.exists(x.aliases):
        with open(x.aliases, encoding="utf-8") as f:
            aliases = {norm(k): norm(v) for k, v in json.load(f).items()}
    names = load_names(x.names, aliases)
    with open(x.machine, encoding="utf-8") as f:
        machine = json.load(f)
    to = datetime.date.fromisoformat(x.to) if x.to else datetime.date.today() - datetime.timedelta(days=1)
    rng = random.SystemRandom()
    doc = build(x.history, names, aliases, machine, x.days, to, rng, rollup=x.rollup)
    if x.rollup:
        doc["notes"].append("machine_busy_pct is the whole processor's busy share over the hours sampled. "
                            "outside_share is processor time outside Studio Lock's jobs over all busy time; "
                            "bypass_rate counts only minutes when that outside load was at least one core. Outside includes "
                            "claims and the agents' own tools (editors, language servers), so it overstates work "
                            "that skipped Studio Lock.")
    doc["notes"] += x.extra_note
    for day, note in DATED_NOTES:
        if doc["period"]["from"] <= day <= doc["period"]["to"] and note not in doc["notes"]:
            doc["notes"].append(note)
    os.makedirs(os.path.dirname(os.path.abspath(x.names)), exist_ok=True)
    with open(x.names, "w", encoding="utf-8") as f:
        json.dump({"names": names}, f, indent=1, sort_keys=True)
    os.makedirs(x.out, exist_ok=True)
    text = json.dumps(doc, indent=1, ensure_ascii=True) + "\n"
    for p in (os.path.join(x.out, "latest.json"), os.path.join(x.out, "%s.json" % to.isoformat())):
        with open(p, "w", encoding="utf-8") as f:
            f.write(text)
    print("wrote %s and latest.json (%d days, %d projects)" % (to.isoformat(), len(doc["daily"]), len(doc["projects"])))


if __name__ == "__main__":
    main()
