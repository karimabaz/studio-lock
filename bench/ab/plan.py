"""Reads bench/ab/TRIGGER and prints the workflow's plan: which mode, which workloads, what each runner does, and how
many run at once (never more than 3)."""
import json
import sys

d = dict(x.split("=", 1) for x in (y.strip() for y in open(sys.argv[1], encoding="utf-8")) if "=" in x and x[0] != "#")
mode, works, inc = d["mode"], d.get("workload", "workload.json").split("|"), []
if d.get("prio"):                                       # the priority check, on each system named
    inc += [{"name": "prio-" + x, "os": x, "workload": works[0], "wrap": "", "args": ""} for x in d["prio"].split("|")]
for work in works:                                      # several workloads: one after another, each with every order
    if mode in ("solo", "learn"):
        rows = [{"name": mode, "args": "%s --label %s" % (mode, mode)}]
    else:                                               # pilot or measured: one line per runner, runner-1=ARM,ARM,...
        first = int(d.get("first", 1))
        rows = [{"name": "runner-%d" % (first + i), "args": "run --order %s --name runner-%d --label %s" % (
            order.replace(" ", ""), first + i, mode)} for i, order in enumerate(d["orders"].split("|"))]
    for x in rows:                                      # the two-core workload runs on 2 of the runner's cores and
        x.update(os="ubuntu-24.04", workload=work, wrap="bench/ab/small.sh" if work == "two-core.json" else "")   # 8 GB (small.sh)
        if len(works) > 1:
            x["name"] = work.split(".")[0] + "-" + x["name"]
    inc += rows
print("mode=" + mode)
print("parallel=%d" % max(1, min(3, int(d.get("parallel", 1)))))
print("matrix=" + json.dumps({"include": inc}))
