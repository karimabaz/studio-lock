"""What one busy program of the person's gets while jobs fill the processor, and whether the lower priority costs the jobs
anything when nobody is there (docs/WIDTH-BENCHMARK.md, "Priority"). Standard library only; Linux, macOS and Windows.
Every core gets `per` spinning threads of jobs, started the way Studio Lock starts a job: nice steps on Linux and macOS,
the below-normal class on Windows (`steps` is then only a label). Prints and writes JSON."""
import json
import os
import platform
import subprocess
import sys
import time

WIN = os.name == "nt"
CORES = os.cpu_count()
SPIN = ("import hashlib, os, sys, time\nif os.name != 'nt': os.nice(int(sys.argv[1]))\nd = b'x' * 65536; n = 0\n"
        "e = time.time() + float(sys.argv[2])\nwhile time.time() < e: hashlib.sha256(d).digest(); n += 1\nprint(n)")


def start(n, steps, secs):
    kw = {"creationflags": 0x4000 if steps else 0x20} if WIN else {}
    return [subprocess.Popen([sys.executable, "-c", SPIN, str(steps), str(secs)], stdout=subprocess.PIPE, text=True,
                             **kw) for _ in range(n)]


def person(ps, secs):
    """This process is the person's program: one busy thread. (its share of a core, 95th percentile late wake, ms)."""
    time.sleep(1.5)
    c, w = time.process_time(), time.time()
    while time.time() - w < secs:
        pass
    share, late = (time.process_time() - c) / (time.time() - w), []
    for _ in range(150):
        t = time.perf_counter()
        time.sleep(0.02)
        late.append((time.perf_counter() - t - 0.02) * 1000)
    for p in ps:
        p.communicate()
    return round(share, 2), round(sorted(late)[142], 1)


if WIN:                                                 # a person's program runs in the normal class, whatever started this
    import ctypes
    k = ctypes.windll.kernel32
    k.GetCurrentProcess.restype = ctypes.c_void_p
    k.GetPriorityClass.argtypes, k.SetPriorityClass.argtypes = [ctypes.c_void_p], [ctypes.c_void_p, ctypes.c_uint32]
    was = k.GetPriorityClass(k.GetCurrentProcess())
    k.SetPriorityClass(k.GetCurrentProcess(), 0x20)
    print("this process's priority class: %#x, now %#x" % (was, k.GetPriorityClass(k.GetCurrentProcess())), flush=True)
out = {"system": platform.platform(), "cores": CORES, "started_in_class": hex(was) if WIN else None, "rows": []}
levels = (0, 1) if WIN else (0, 5, 10)
for r in range(3):
    for per in (1, 2, 4):
        for steps in (levels if r % 2 == 0 else levels[::-1]):
            share, late = person(start(per * CORES, steps, 14), 6)
            work = sum(int(p.communicate()[0]) for p in start(per * CORES, steps, 8))      # nobody there
            out["rows"].append({"round": r + 1, "threads_per_core": per, "steps": steps, "person_share": share,
                                "late_ms_p95": late, "work_alone": work})
            print(out["rows"][-1], flush=True)
os.makedirs(sys.argv[1], exist_ok=True)
with open(os.path.join(sys.argv[1], "prio-%s.json" % platform.system().lower()), "w") as f:
    json.dump(out, f, indent=1)
