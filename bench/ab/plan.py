"""Reads bench/ab/TRIGGER and prints the workflow's plan: which mode, which workload, and what each runner does."""
import json
import sys

d = dict(x.split("=", 1) for x in (y.strip() for y in open(sys.argv[1], encoding="utf-8")) if "=" in x and x[0] != "#")
mode, work = d["mode"], d.get("workload", "workload.json")
# The two-core workload runs on 2 of the runner's cores and 8 GB (docs/WIDTH-BENCHMARK.md), the benchmark included.
wrap = "bench/ab/small.sh" if work == "two-core.json" else ""
if mode in ("solo", "learn"):
    inc = [{"name": mode, "args": "%s --label %s" % (mode, mode)}]
else:                                                   # pilot or measured: one line per runner, runner-1=ARM,ARM,...
    first = int(d.get("first", 1))
    inc = [{"name": "runner-%d" % (first + i), "args": "run --order %s --name runner-%d --label %s" % (
        order.replace(" ", ""), first + i, mode)} for i, order in enumerate(d["orders"].split("|"))]
for x in inc:
    x.update(workload=work, wrap=wrap)
print("mode=" + mode)
print("matrix=" + json.dumps({"include": inc}))
