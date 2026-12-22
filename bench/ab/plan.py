"""Reads bench/ab/TRIGGER and prints the workflow's plan: which mode, which workloads, what each runner does, and how
many run at once (never more than 3). Orders come from TRIGGER, or, when it names none, from the workload's own file."""
import json
import os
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
        orders = {"runner-%d" % (first + i): x.replace(" ", "").split(",") for i, x in enumerate(
            d["orders"].split("|"))} if "orders" in d else json.load(open(os.path.join(os.path.dirname(
                os.path.abspath(__file__)), work), encoding="utf-8"))["orders"]
        # "arms": each arm is a step of its own, and its result is saved away before the next one starts
        rows = [{"name": n, "arms": len(o), "args": "run --order %s --name %s --label %s" % (",".join(o), n, mode)}
                for n, o in sorted(orders.items())]
    for x in rows:                                      # the two-core workload runs on 2 of the runner's cores and
        x.update(os="ubuntu-24.04", workload=work, wrap="bench/ab/small.sh" if work == "two-core.json" else "")   # 8 GB (small.sh)
        if len(works) > 1:
            x["name"] = work.split(".")[0] + "-" + x["name"]
    inc += rows
print("mode=" + mode)
print("parallel=%d" % max(1, min(3, int(d.get("parallel", 1)))))
print("matrix=" + json.dumps({"include": inc}))
