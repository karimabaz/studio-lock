"""Reads bench/ab/TRIGGER and prints the workflow's plan: which mode, and what each runner does, in order."""
import json
import sys

d = dict(x.split("=", 1) for x in (y.strip() for y in open(sys.argv[1], encoding="utf-8")) if "=" in x and x[0] != "#")
mode = d["mode"]
if mode in ("solo", "learn"):
    inc = [{"name": mode, "args": "%s --label %s" % (mode, mode)}]
else:                                                   # pilot or measured: one line per runner, runner-1=ARM,ARM,...
    first = int(d.get("first", 1))
    inc = [{"name": "runner-%d" % (first + i), "args": "run --order %s --name runner-%d --label %s" % (
        order.replace(" ", ""), first + i, mode)} for i, order in enumerate(d["orders"].split("|"))]
print("mode=" + mode)
print("matrix=" + json.dumps({"include": inc}))
