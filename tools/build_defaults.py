"""Build the AI Intake Form's shipped defaults (INTAKE_DEFAULTS in studio_lock.py, layer 4 of its estimate) from
Studio Lock history files.

Only aggregates leave: per job type, and per type and tool (gradle, pytest, pnpm, jest, vitest, playwright,
xcodebuild, tsc, cargo), the median memory peak, its spread (the 10th and 90th percentiles), the median minutes and
the count of runs, and only for groups with at least --min-count runs. No job names, owners, projects, paths,
commands, times or agent names are read into the output. The model-size fit (memory GB = a * model GB + b) comes
from runs that named model files, as a slope and an intercept only.

    python3 tools/build_defaults.py --history ~/.studio-lock/history.jsonl [--history other.jsonl] \
        [--min-count 5] [--version 2] [--write studio_lock.py]

Without --write it prints the table as JSON. With --write it replaces the INTAKE_DEFAULTS line in that file (one
line, so a review sees exactly what changed).
"""
import argparse
import datetime
import json
import os
import re
import sys

TYPES = ("build", "test", "capture", "render", "ai", "install", "other")   # studio_lock.TYPES
TOOLS = ("gradle", "pytest", "pnpm", "jest", "vitest", "playwright", "xcodebuild", "tsc", "cargo")


def _num(x):
    try:
        return None if x is None or isinstance(x, bool) else float(x)
    except (TypeError, ValueError):
        return None


def quantile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * q
    lo = int(i)
    hi = min(lo + 1, len(xs) - 1)
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def peak(r):
    """A finished run's measured memory peak, as Studio Lock learns it (its tree plus shared daemons' growth)."""
    full = (_num(r.get("tree_peak_gb")) or 0.0) + (_num(r.get("daemon_mem_gb")) or 0.0)
    xs = [x for x in (_num(r.get("peak_mem_gb")), full or None) if x is not None]
    return max(xs) if xs else None


def read_rows(paths):
    for p in paths:
        with open(os.path.expanduser(p), encoding="utf-8", errors="replace") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if isinstance(r, dict) and r.get("kind") == "released" and r.get("learn") is not False and \
                        not r.get("paused_run"):
                    yield r


def build(rows, min_count=5, version=1):
    groups, fit = {}, []
    for r in rows:
        t = r.get("type") if r.get("type") in TYPES else (r.get("task_type") if r.get("task_type") in TYPES
                                                          else "other")
        tool = r.get("tool") if r.get("tool") in TOOLS else None
        mem, mins = peak(r), _num(r.get("held_minutes"))
        if mem is None:
            continue
        for key in ([t] + (["%s|%s" % (t, tool)] if tool else [])):
            g = groups.setdefault(key, {"mem": [], "min": []})
            g["mem"].append(mem)
            if mins is not None:
                g["min"].append(mins)
        form = r.get("intake") if isinstance(r.get("intake"), dict) else {}
        if _num(form.get("model_gb")):
            fit.append((float(form["model_gb"]), mem))
    out = {}
    for key, g in sorted(groups.items()):
        if len(g["mem"]) < min_count:
            continue
        out[key] = {"n": len(g["mem"]), "mem_gb": round(quantile(g["mem"], 0.5), 2),
                    "mem_p10_gb": round(quantile(g["mem"], 0.1), 2), "mem_p90_gb": round(quantile(g["mem"], 0.9), 2),
                    "minutes": round(quantile(g["min"], 0.5), 1) if g["min"] else None}
    model_fit = {"a": 1.2, "b": 1.0}
    if len(fit) >= min_count:
        n = len(fit)
        mx, my = sum(x for x, _ in fit) / n, sum(y for _, y in fit) / n
        sxx = sum((x - mx) ** 2 for x, _ in fit)
        if sxx >= 0.25:
            a = min(4.0, max(0.5, sum((x - mx) * (y - my) for x, y in fit) / sxx))
            model_fit = {"a": round(a, 3), "b": round(max(0.0, my - a * mx), 3), "n": n}
    return {"version": int(version), "built": datetime.date.today().isoformat(), "min_count": int(min_count),
            "model_fit": model_fit, "rows": out}


def write(path, table):
    with open(path, encoding="utf-8") as f:
        src = f.read()
    line = "INTAKE_DEFAULTS = " + json.dumps(table, sort_keys=True).replace("null", "None")
    new, n = re.subn(r"(?m)^INTAKE_DEFAULTS = \{.*\}$", lambda m: line, src)
    if n != 1:
        sys.exit("build_defaults: INTAKE_DEFAULTS = {...} on one line was not found in %s" % path)
    with open(path, "w", encoding="utf-8") as f:
        f.write(new)


def main(argv=None):
    ap = argparse.ArgumentParser(description="Build the Intake's shipped defaults from history aggregates only.")
    ap.add_argument("--history", action="append", required=True, help="a Studio Lock history file (repeatable)")
    ap.add_argument("--min-count", type=int, default=5, help="runs a row needs (default 5)")
    ap.add_argument("--version", type=int, default=1, help="the table's version")
    ap.add_argument("--write", help="replace the INTAKE_DEFAULTS line in this studio_lock.py")
    a = ap.parse_args(argv)
    table = build(read_rows(a.history), max(1, a.min_count), a.version)
    if a.write:
        write(a.write, table)
        print("build_defaults: wrote %d rows (version %d) into %s" % (len(table["rows"]), table["version"], a.write))
    else:
        print(json.dumps(table, indent=1, sort_keys=True))
    return 0


if __name__ == "__main__":
    sys.exit(main())
