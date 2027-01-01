"""Build Studio Lock's public numbers file from a Studio Lock history file.

Only fields on an allow-list leave the machine. Project names are replaced by random names kept in a private map
that never goes in the repo; free text (job names, commands, wait sentences, paths, code versions, owners) never
leaves at all. Times are reduced to whole days. AI tool names and the machine's details stay, by the owner's choice.

    python3 tools/public_numbers.py --history studio_history.jsonl --names private/public-names.json \
        --machine numbers/machine.json --out numbers --days 7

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

# Since Dec 23, 2026 the studio PC runs a smaller build of Studio Lock 4 that records less. Its rows are told by their own
# waiting time. What it doesn't record is null on a day that has only such rows, never 0.
SMALLER_BUILD_NOTE = ("From midday on Dec 23, 2026 the studio PC runs a smaller build of Studio Lock 4, which records less: no "
                      "processor time, graphics use, kind of work, AI tool, reason for a wait or memory guard events. Those "
                      "fields count only the jobs before it, and are null on days with none. Some projects were paused at about "
                      "the same time, so don't read fewer waits as the new build's doing alone.")
NOT_RECORDED = ("core_hours", "graphics_jobs", "by_task_type", "by_app_kind", "by_ai_tool", "waits_by_cause",
                "wait_minutes_by_cause", "memory_guard_events")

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


def build(history, names, aliases, machine, days, today, rng):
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
        "wait_minutes_by_cause": collections.Counter(), "memory_guard_events": 0})
    per_project = collections.defaultdict(lambda: {"jobs_finished": 0, "core_hours": 0.0, "job_hours": 0.0,
                                                    "wait_minutes": 0.0, "peak_memory_gb": 0.0})
    last_why, smaller, fuller = {}, set(), set()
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
        small = "waited_minutes" in r or out == "lost"      # the smaller build alone says "lost", without a waiting time
        (smaller if small else fuller).add(d)
        cs = r.get("cpu_seconds")
        ws = (r.get("held_minutes") or 0) * 60 if small else r.get("wall_seconds")
        wm = (r.get("waited_minutes") or 0) if small else 0
        if wm > 0:
            p["waits"] += 1
            p["wait_minutes"] += wm
        if isinstance(cs, (int, float)):
            p["core_hours"] += cs / 3600.0
        if isinstance(ws, (int, float)):
            p["job_hours"] += ws / 3600.0
        if r.get("gpu") is True:
            p["graphics_jobs"] += 1
        if r.get("resource") == "phone":
            p["phone_jobs"] += 1
        if not small:
            tt = r.get("task_type") if r.get("task_type") in TASK_TYPES else "other"
            p["by_task_type"][tt] += 1
            ak = r.get("app_kind") if r.get("app_kind") in APP_KINDS else "not reported"
            p["by_app_kind"][ak] += 1
            p["by_ai_tool"][AI_TOOLS.get(str(r.get("agent") or "").lower(), "not reported")] += 1
        v = "4" if small else str(r.get("v") or "")
        p["by_studio_lock_version"]["4" if v.startswith("4") else "3" if v.startswith("3") else "not reported"] += 1
        name = public_name(r.get("app") or r.get("owner"), names, aliases, rng)
        if name:
            q = per_project[name]
            q["jobs_finished"] += 1
            q["wait_minutes"] += wm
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
    for one in daily:
        if one["date"] in smaller - fuller:
            one.update(dict.fromkeys(NOT_RECORDED))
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
            "Waits count jobs that waited before starting, by Studio Lock's reason, in fixed categories.",
            "One machine, real work, not a lab test. Heat readings are left out until the chip temperature is "
            "confirmed.",
        ] + [SMALLER_BUILD_NOTE] * bool(smaller),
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
    doc = build(x.history, names, aliases, machine, x.days, to, rng)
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
