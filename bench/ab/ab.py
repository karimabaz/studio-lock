#!/usr/bin/env python3
"""Studio Lock A/B benchmark: the same real builds and tests with Studio Lock and with no scheduler.
The method is docs/AB-BENCHMARK.md. Standard library only; Linux on x86-64; Python 3.9 or newer.

  ab.py prep                      fetch the pinned tools and projects and install everything (needs the network)
  ab.py solo                      each job alone, once, without Studio Lock (its own time and memory)
  ab.py learn                     each job alone, three times, through Studio Lock (the learned history of the warm arm)
  ab.py run --order none,lock     the arms named, in that order, on this machine
  ab.py run ... --only 2          only the second of them, added to the result file (0: only make the file)
  ab.py report DIR                summary.json and SUMMARY.md from the result files in DIR
"""
import argparse
import datetime
import glob
import hashlib
import json
import os
import platform
import random
import re
import shutil
import signal
import statistics
import subprocess
import sys
import threading
import time

HERE = os.path.dirname(os.path.abspath(__file__))
REPO = os.path.dirname(os.path.dirname(HERE))
LOCK = os.path.join(REPO, "studio_lock.py")
WORKLOAD = os.environ.get("AB_WORKLOAD") or os.path.join(HERE, "workload.json")   # another one: only to test this file
W = json.load(open(WORKLOAD, encoding="utf-8"))
ROOT = os.path.abspath(os.path.expanduser(os.environ.get("AB_ROOT") or "~/studio-lock-ab"))
OUT = os.path.join(ROOT, "results")
HISTORY = os.environ.get("AB_HISTORY") or os.path.join(HERE, W.get("history") or "learned-history.jsonl")
ARMS = {"none": "No scheduler", "lock": "Studio Lock before, first day (nothing learned yet)",
        "new": "Studio Lock with the cores change, first day",
        "lock-warm": "Studio Lock before, after it has seen each job three times",
        "new-warm": "Studio Lock with the cores change, after it has seen each job three times",
        "serial": "One job at a time"}
# docs/WIDTH-BENCHMARK.md: "lock" is the build the cores change started from (its booking, planner and width code is the
# same as in the published runs' build), "new" is this branch's studio_lock.py. Both run in every published condition.
BEFORE = "9711a86bfe5ca35f5184246d3c00501a35ffb6d0"
RUN_LIMIT = 45 * 60             # an arm that takes longer is cut off, and says so
SETTLE = 20                     # seconds of quiet before every arm
SAMPLE = 0.5


def p(*a):
    return os.path.join(ROOT, *a)


def job_dir(j):
    return p("jobs", j["id"])


def pristine(j):
    return p("pristine", j["id"])


def job_env(j=None, offline=True):
    """A plain developer's environment: none of the CI's own variables, and nothing that sets a worker count."""
    e = {k: os.environ[k] for k in ("HOME", "USER", "LOGNAME", "LANG", "TERM", "SSL_CERT_FILE", "SSL_CERT_DIR",
                                    "NODE_EXTRA_CA_CERTS", "HTTPS_PROXY", "https_proxy", "CARGO_HTTP_CAINFO",
                                    "XDG_RUNTIME_DIR", "RUSTUP_HOME", "CARGO_HOME") if os.environ.get(k)}
    e.setdefault("LANG", "C.UTF-8")
    home = e.get("HOME", "")
    e["PATH"] = os.pathsep.join([p("tools", "venv", "bin"), p("tools", "go", "bin"), p("tools", "node", "bin"),
                                 os.path.join(e.get("CARGO_HOME") or os.path.join(home, ".cargo"), "bin"),
                                 "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"])
    e.update(GOPATH=p("cache", "gopath"), GOTOOLCHAIN="local", npm_config_update_notifier="false",
             npm_config_cache=p("cache", "npm"), UV_CACHE_DIR=p("cache", "uv"),
             UV_PYTHON_INSTALL_DIR=p("tools", "python"))
    if j:
        e["GOCACHE"] = p("cache", "go-build-" + j["id"])
    if offline:
        e.update(GOPROXY="off", CARGO_NET_OFFLINE="true", npm_config_offline="true")
    return e


def fill(cmd, j):
    m = {"{cwd}": job_dir(j), "{here}": HERE, "{gocache}": p("cache", "go-build-" + j["id"]), "{python}": W["tools"]["python"],
         "{as_of}": W["tools"]["python_packages_as_of"]}
    out = []
    for x in cmd:
        for k, v in m.items():
            x = x.replace(k, v)
        out.append(x)
    return out


def sh(cmd, **kw):
    print("+", " ".join(cmd), flush=True)
    subprocess.run(cmd, check=True, **kw)


# ---------------------------------------------------------------- fetching and installing (never timed)

def fetch(url, sha, dest):
    if not os.path.exists(dest):
        sh(["curl", "-fsSL", "--retry", "5", "-o", dest + ".part", url])
        os.replace(dest + ".part", dest)
    got = hashlib.sha256(open(dest, "rb").read()).hexdigest()
    if got != sha:
        sys.exit("%s: its SHA-256 is %s, expected %s" % (url, got, sha))


def prep():
    t = W["tools"]
    for d in ("tools", "cache", "jobs", "pristine", "results"):
        os.makedirs(p(d), exist_ok=True)
    for name in ("go", "node"):
        if not os.path.isdir(p("tools", name)):
            f = p("cache", os.path.basename(t[name]["url"]))
            fetch(t[name]["url"], t[name]["sha256"], f)
            tmp = p("tools", name + ".part")
            shutil.rmtree(tmp, ignore_errors=True)
            os.makedirs(tmp)
            sh(["tar", "-xf", f, "-C", tmp, "--strip-components=1"])
            os.rename(tmp, p("tools", name))
    if not os.path.exists(p("tools", "venv", "bin", "uv")):
        sh([sys.executable, "-m", "venv", p("tools", "venv")])
        sh([p("tools", "venv", "bin", "pip"), "install", "-q"] + t["pip"])
    env = job_env(offline=False)
    if not shutil.which("cargo", path=env["PATH"]):
        fetch(t["rustup"]["url"], t["rustup"]["sha256"], p("cache", "rustup-init"))
        os.chmod(p("cache", "rustup-init"), 0o755)
        sh([p("cache", "rustup-init"), "-y", "--no-modify-path", "--profile", "minimal"], env=env)
    if not os.path.exists(p("tools", "node", "bin", "pnpm")):
        sh(["npm", "install", "-g", "--silent", "pnpm@" + t["pnpm"]], env=env)
    sh(["uv", "python", "install", "-q", t["python"]], env=env)
    py = subprocess.run(["uv", "python", "find", "--managed-python", t["python"]], env=env, capture_output=True,
                        text=True, check=True).stdout.strip()   # its library compiled now, not by the first run
    subprocess.run([py, "-m", "compileall", "-q", os.path.join(os.path.dirname(os.path.dirname(
        os.path.realpath(py))), "lib")], stdout=subprocess.DEVNULL)
    for j in W["jobs"]:
        d, pr = job_dir(j), W["projects"][j["project"]]
        if os.path.exists(pristine(j)):
            continue
        shutil.rmtree(d, ignore_errors=True)
        sh(["git", "clone", "-q", "--depth", "1", "--branch", pr["tag"], pr["repo"], d])
        got = subprocess.run(["git", "-C", d, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
        if got != pr["commit"]:
            sys.exit("%s: tag %s is commit %s, expected %s" % (pr["repo"], pr["tag"], got, pr["commit"]))
        for c in j["prep"]:
            sh(fill(c, j), cwd=d, env=job_env(j, offline=False))
        # An untouched copy, put back before every run (reset): nothing a job writes is there for the next run.
        sh(["cp", "-a", d, pristine(j) + ".part"])
        os.rename(pristine(j) + ".part", pristine(j))
    print("ready: %s" % ROOT)


# ---------------------------------------------------------------- readings

def meminfo():
    d = {}
    with open("/proc/meminfo") as f:
        for line in f:
            k, v = line.split(":")
            d[k] = int(v.split()[0])
    return d


def vmstat():
    want = ("pswpin", "pswpout", "pgmajfault", "oom_kill")
    d = dict.fromkeys(want, 0)
    with open("/proc/vmstat") as f:
        for line in f:
            k, v = line.split()
            if k in d:
                d[k] = int(v)
    return d


def psi():
    d = {}
    for k in ("cpu", "memory", "io"):
        try:
            with open("/proc/pressure/" + k) as f:
                for line in f:
                    x = line.split()
                    d["%s_%s_s" % (k, x[0])] = int(x[-1].split("=")[1]) / 1e6
        except OSError:
            pass
    return d


def cpu_times():
    with open("/proc/stat") as f:
        x = [int(v) for v in f.readline().split()[1:9]]
    return sum(x), x[3] + x[4], x[7]                    # all, idle and waiting on the disk, stolen by the host


class Sampler(threading.Thread):
    def __init__(self):
        super().__init__(daemon=True)
        self.halt, self.rows = threading.Event(), []
        self.v0, self.p0, self.c0, self.t0 = vmstat(), psi(), cpu_times(), time.time()

    def run(self):
        while not self.halt.wait(SAMPLE):
            m = meminfo()
            self.rows.append((round(time.time() - self.t0, 1), m["MemTotal"] - m["MemAvailable"],
                              m["SwapTotal"] - m["SwapFree"]))

    def done(self):
        self.halt.set()
        self.join()
        v1, p1, c1 = vmstat(), psi(), cpu_times()
        dv, tot = {k: v1[k] - self.v0[k] for k in v1}, max(1, c1[0] - self.c0[0])
        page = os.sysconf("SC_PAGE_SIZE") / 1e9
        return {"peak_memory_gb": round(max([r[1] for r in self.rows] or [0]) * 1024 / 1e9, 2),
                "peak_swap_gb": round(max([r[2] for r in self.rows] or [0]) * 1024 / 1e9, 2),
                "lowest_free_gb": round((meminfo()["MemTotal"] - max([r[1] for r in self.rows] or [0])) * 1024 / 1e9, 2),
                "swap_out_gb": round(dv["pswpout"] * page, 2), "swap_in_gb": round(dv["pswpin"] * page, 2),
                "major_faults": dv["pgmajfault"], "oom_kills": dv["oom_kill"],
                "cpu_busy_pct": round(100 * (1 - (c1[1] - self.c0[1]) / tot), 1),
                "cpu_stolen_pct": round(100 * (c1[2] - self.c0[2]) / tot, 2),
                "pressure": {k: round(p1[k] - self.p0.get(k, 0), 1) for k in p1},
                "timeline_s_usedKB_swapKB": self.rows[::10]}   # one reading in ten (every 5 s), for a chart


def pct(xs, q):
    xs = sorted(xs)
    return xs[min(len(xs) - 1, int(q * len(xs)))] if xs else None


def sudo(script):
    try:
        return subprocess.run(["sudo", "-n", "sh", "-c", script], capture_output=True, timeout=300).returncode == 0
    except (OSError, subprocess.TimeoutExpired):
        return False


def scored(cmd):
    """The command with the same out-of-memory score for every job in every arm, so the kernel picks a job, never the
    benchmark itself (which is protected below, where sudo works). `exec`: the process is the command itself."""
    return ["sh", "-c", 'echo 500 2>/dev/null > /proc/self/oom_score_adj; exec "$@"', "sh"] + cmd


# ---------------------------------------------------------------- the jobs

def strays():
    """Processes still working inside the job folders (left over from the arm before)."""
    out, base = [], p("jobs") + os.sep
    for d in glob.glob("/proc/[0-9]*"):
        try:
            if (os.readlink(d + "/cwd") + os.sep).startswith(base):
                out.append(int(os.path.basename(d)))
        except OSError:
            pass
    return [x for x in out if x != os.getpid()]


def clear_strays():
    n = 0
    for sig in (signal.SIGTERM, signal.SIGKILL):
        for x in strays():
            try:
                os.kill(x, sig)
                n += 1
            except OSError:
                pass
        time.sleep(1)
    return n


def reset():
    """The same start for every arm: every job's folder put back exactly as it was installed, its build cache gone,
    file cache empty, swap empty, 20 quiet seconds."""
    left = clear_strays()
    for j in W["jobs"]:
        subprocess.run(["rsync", "-a", "--delete", pristine(j) + "/", job_dir(j) + "/"], check=True)
        for c in j["clean"]:
            subprocess.run(fill(c, j), cwd=job_dir(j), env=job_env(j), check=True, stdout=subprocess.DEVNULL)
    ok = sudo("sync; echo 3 > /proc/sys/vm/drop_caches")
    swap = sudo("swapoff -a && swapon -a")
    time.sleep(SETTLE)
    return {"cache_dropped": ok, "swap_emptied": swap, "leftover_processes_ended": left}


def changed_outside(since):
    """How many files outside the job folders changed during a run (tool caches in the home folder and here): anything
    a later run could find already done. In the raw results, so state leaking between runs can be seen."""
    n, names = 0, []
    skip = {p(x) for x in ("jobs", "pristine", "logs", "homes", "results")}
    for top in (p(), os.path.expanduser("~/.cache"), os.path.expanduser("~/.cargo"), os.path.expanduser("~/.rustup")):
        for d, ds, fs in os.walk(top):
            ds[:] = [x for x in ds if os.path.join(d, x) not in skip and not x.startswith("go-build-")]
            for f in fs:
                try:
                    if os.lstat(os.path.join(d, f)).st_mtime > since:
                        n += 1
                        names.append(os.path.join(d, f).replace(os.path.expanduser("~"), "~"))
                except OSError:
                    pass
    return {"files": n, "first": names[:20]}


def arrivals():
    """The jobs shuffled, each with a start time inside the window, from the seed: nobody picked the order."""
    r = random.Random(W["seed"])
    jobs = list(W["jobs"])
    r.shuffle(jobs)
    at = sorted(round(r.uniform(0, W["arrival_window_seconds"]), 1) for _ in jobs)
    return [(round(t - at[0], 1), j) for t, j in zip(at, jobs)]


def tail_of(f, n=4000):
    try:
        with open(f, "rb") as h:
            h.seek(0, 2)
            h.seek(max(0, h.tell() - n))
            return h.read().decode("utf-8", "replace")
    except OSError:
        return ""


def direct(j, log, rec, since, deadline):
    """Run one job the way an agent's shell would."""
    rec["started_s"] = round(time.time() - since, 1)
    with open(log, "wb") as f:
        pr = subprocess.Popen(scored(fill(j["command"], j)), cwd=job_dir(j), env=job_env(j), stdin=subprocess.DEVNULL, stdout=f,
                              stderr=subprocess.STDOUT, start_new_session=True)
        t = time.time()
        while True:
            pid, st, ru = os.wait4(pr.pid, os.WNOHANG)
            if pid:
                break
            if time.time() > deadline:
                rec["cut_off"] = True
                try:
                    os.killpg(pr.pid, signal.SIGKILL)
                except OSError:
                    pass
            time.sleep(0.05)
        pr.returncode = 0                               # already collected
    rec.update(ended_s=round(time.time() - since, 1), run_s=round(time.time() - t, 1),
               exit=os.waitstatus_to_exitcode(st), cpu_s=round(ru.ru_utime + ru.ru_stime, 1))


def lock_file(name):
    """The studio_lock.py an arm runs: the build before the cores change for "lock", this branch's for "new"."""
    if not name.startswith("lock"):
        return LOCK
    f = p("studio_lock_before.py")
    if not os.path.exists(f):
        got = subprocess.run(["git", "-C", REPO, "show", BEFORE + ":studio_lock.py"], capture_output=True, check=True)
        with open(f + ".part", "wb") as h:
            h.write(got.stdout)
        os.replace(f + ".part", f)
    return f


def lock_env(home):
    return {"STUDIO_LOCK_HOME": home}


def sl(args, home, j=None, lock=LOCK, **kw):
    return subprocess.run(scored([sys.executable, lock] + args), env=dict(job_env(j), **lock_env(home)),
                          cwd=job_dir(j) if j else ROOT, capture_output=True, text=True, **kw)


def rows(home, *kinds):
    out = []
    try:
        with open(os.path.join(home, "history.jsonl"), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if not kinds or r.get("kind") in kinds:
                    out.append(r)
    except OSError:
        pass
    return out


def locked(j, home, log, rec, since, deadline, lock=LOCK):
    """Run one job the way Studio Lock's instructions tell an agent to: `start -- COMMAND`, then `ticket status ID
    --wait 40` until it is done. The job has ended when that command says so, as the agent would learn it."""
    got = sl(["start", "--"] + fill(j["command"], j), home, j, lock)
    m = re.search(r"\bticket (t[0-9a-f]{8})\b", got.stdout + got.stderr)
    if not m:
        rec.update(exit=got.returncode or 1, trouble="no ticket: " + (got.stdout + got.stderr)[-600:],
                   ended_s=round(time.time() - since, 1))
        return
    rec["ticket"] = tid = m.group(1)

    def watch():                                        # when it really started, within half a second
        f = os.path.join(home, "tickets", tid + ".json")
        while time.time() < deadline and "ended_s" not in rec:
            try:
                if json.load(open(f, encoding="utf-8")).get("job_pid"):
                    rec["started_s"] = round(time.time() - since, 1)
                    return
            except (OSError, ValueError):
                pass
            time.sleep(0.25)
    threading.Thread(target=watch, daemon=True).start()
    code = 75
    while code == 75 and time.time() < deadline:
        code = sl(["ticket", "status", tid, "--wait", "40"], home, j, lock).returncode
    rec["ended_s"] = round(time.time() - since, 1)
    if code == 75:
        rec["cut_off"] = True
    rec["exit"] = code
    r = next((x for x in rows(home, "released") if x.get("wait_id") == tid), {})
    if r:
        rec.update(run_s=r.get("wall_seconds"), cpu_s=r.get("cpu_seconds"), exit=r.get("exit_code", code),
                   cores_given=r.get("width"), memory_booked_gb=r.get("mem_gb"),
                   memory_peak_gb=r.get("tree_peak_gb") or r.get("peak_mem_gb"))
    try:
        shutil.copyfile(os.path.join(home, "tickets", tid + ".log"), log)
    except OSError:
        pass


def every_job_paused(events):
    """(seconds in which Studio Lock had jobs running and its memory guard had every one of them paused, at least 1 if
    that ever happened; how many jobs were still paused when the run ended)."""
    running, paused, since, total, ever = set(), set(), None, 0.0, False
    for r in events:
        if r.get("kind") not in ("claimed", "released", "guard_pause", "guard_resume"):
            continue
        t, h = datetime.datetime.fromisoformat(r["time"]).timestamp(), r.get("hold")
        {"claimed": running.add, "released": running.discard, "guard_pause": paused.add,
         "guard_resume": paused.discard}[r["kind"]](h)
        if r["kind"] == "released":
            paused.discard(h)
        if since is not None:
            total, since = total + t - since, None
        if running and running <= paused:
            since, ever = t, True
    total += time.time() - since if since is not None else 0.0
    return max(1, round(total)) if ever else 0, len(running & paused)


def arm(name, n, jobs=None):
    """One arm: every job once. Returns everything measured."""
    jobs = jobs or arrivals()
    res = {"arm": name, "number": n, "reset": reset(), "began": datetime.datetime.now(
        datetime.timezone.utc).isoformat(timespec="seconds"), "arrivals": [[t, j["id"]] for t, j in jobs]}
    logs = p("logs", "%02d-%s" % (n, name))
    os.makedirs(logs, exist_ok=True)
    home, svc = p("homes", "%02d-%s" % (n, name)), None
    ours, lock = name.startswith(("lock", "new")), lock_file(name)
    if ours:
        for x in (home, home + "-private"):
            shutil.rmtree(x, ignore_errors=True)
        if name.endswith("-warm"):
            os.makedirs(home, mode=0o700)
            shutil.copyfile(HISTORY, os.path.join(home, "history.jsonl"))
        svc = subprocess.Popen(scored([sys.executable, lock, "service", "run"]), env=dict(job_env(), **lock_env(home)),
                               cwd=ROOT, stdin=subprocess.DEVNULL, stdout=open(os.path.join(logs, "service.log"), "wb"),
                               stderr=subprocess.STDOUT)
        time.sleep(10)                                  # the service is already running when the first agent asks
    probe = subprocess.Popen([sys.executable, os.path.join(HERE, "probe.py")], stdin=subprocess.PIPE,
                             stdout=subprocess.PIPE, text=True)
    s = Sampler()
    s.start()
    since, recs, threads, turn = time.time(), [], [], threading.Lock()
    deadline = since + RUN_LIMIT
    queue = threading.Condition()
    order = {j["id"]: i for i, (_, j) in enumerate(jobs)}
    nxt = [0]

    def one(at, j, rec):
        time.sleep(max(0, since + at - time.time()))
        log = os.path.join(logs, j["id"] + ".log")
        try:
            if ours:
                locked(j, home, log, rec, since, deadline, lock)
            elif name == "serial":
                with queue:
                    queue.wait_for(lambda: nxt[0] == order[j["id"]])
                try:
                    direct(j, log, rec, since, deadline)
                finally:
                    with queue:
                        nxt[0] += 1
                        queue.notify_all()
            else:
                direct(j, log, rec, since, deadline)
        except Exception as e:                          # the harness's own trouble is written down, never hidden
            rec.update(trouble="%s: %s" % (type(e).__name__, e), ended_s=round(time.time() - since, 1))
            rec.setdefault("exit", 1)
        if rec.get("exit") != 0:
            rec["last_output"] = tail_of(log)
        print("  %6.0f s  %-17s exit %s  waited %s s, ran %s s" % (
            time.time() - since, j["id"], rec.get("exit"), "?" if rec.get("started_s") is None else
            round(rec["started_s"] - at, 1), rec.get("run_s")), flush=True)
    for at, j in jobs:
        rec = {"job": j["id"], "arrived_s": at}
        recs.append(rec)
        threads.append(threading.Thread(target=one, args=(at, j, rec), daemon=True))
        threads[-1].start()
    for t in threads:
        t.join(RUN_LIMIT + 120)
    for r in recs:
        r["ok"] = r.get("exit") == 0 and not r.get("cut_off")
        r["wait_s"] = round(r["started_s"] - r["arrived_s"], 1) if r.get("started_s") is not None else None
        r["turnaround_s"] = round(r["ended_s"] - r["arrived_s"], 1) if r.get("ended_s") is not None else None
    res["machine_during"] = s.done()
    try:
        out = json.loads(probe.communicate("", timeout=30)[0])
        l, k = out["late_ms"], out["work_ms"]
        res["probe"] = {"wakes": len(l), "late_ms_median": pct(l, 0.5), "late_ms_p95": pct(l, 0.95),
                        "late_ms_p99": pct(l, 0.99), "late_ms_worst": max(l), "late_over_50ms": sum(x > 50 for x in l),
                        "work_ms_median": pct(k, 0.5), "work_ms_p95": pct(k, 0.95), "work_ms_worst": max(k)}
    except Exception as e:
        res["probe"] = {"trouble": "%s: %s" % (type(e).__name__, e)}
    if svc:
        svc.send_signal(signal.SIGINT)
        try:
            svc.wait(20)
        except subprocess.TimeoutExpired:
            svc.kill()
        keep = ("time", "kind", "hold", "job", "why", "level", "waited_minutes", "mem_gb", "cpu", "cost_source", "cost_basis",
                "width", "wall_seconds", "tree_peak_gb", "outcome", "exit_code", "avail_mb", "reason", "task")
        res["every_job_paused_s"], res["still_paused_at_end"] = every_job_paused(rows(home))
        res["studio_lock_events"] = [{k: r[k] for k in keep if k in r} for r in rows(home)
                                     if r.get("kind") not in ("ticket",)]
    res["changed_outside"] = changed_outside(since)
    res["jobs"] = recs
    res["finish_s"] = round(max([r["ended_s"] for r in recs if r.get("ended_s") is not None] or [0]), 1)
    ts = [r["turnaround_s"] for r in recs if r["turnaround_s"] is not None]
    ws = [r["wait_s"] for r in recs if r["wait_s"] is not None]
    res["mean_turnaround_s"] = round(statistics.mean(ts), 1) if ts else None
    res["mean_wait_s"] = round(statistics.mean(ws), 1) if ws else None
    res["failed"] = [r["job"] for r in recs if not r["ok"]]
    m = res["machine_during"]
    print("%s: finished in %.0f s; mean wait %s s; peak memory %.1f GB; swapped out %.1f GB; %d out-of-memory kills; "
          "failed: %s" % (name, res["finish_s"], res["mean_wait_s"], m["peak_memory_gb"], m["swap_out_gb"],
                          m["oom_kills"], ", ".join(res["failed"]) or "none"), flush=True)
    return res


def machine():
    def out(*c):
        try:
            return subprocess.run(c, capture_output=True, text=True, env=job_env()).stdout.strip().splitlines()[0]
        except (OSError, IndexError):
            return None
    cpu = next((x.split(":", 1)[1].strip() for x in open("/proc/cpuinfo") if x.startswith("model name")), None)
    m = meminfo()
    osr = dict(x.rstrip().split("=", 1) for x in open("/etc/os-release") if "=" in x)
    return {"processor": cpu, "cores": len(os.sched_getaffinity(0)), "memory_gb": round(m["MemTotal"] * 1024 / 1e9, 1),
            "swap_gb": round(m["SwapTotal"] * 1024 / 1e9, 1), "system": osr.get("PRETTY_NAME", "").strip('"'),
            "kernel": platform.release(), "image": os.environ.get("ImageVersion"), "python": platform.python_version(),
            "gcc": out("gcc", "--version"), "cargo": out("cargo", "--version"), "go": out("go", "version"),
            "node": out("node", "--version"), "github_run": os.environ.get("GITHUB_RUN_ID")}


def studio_lock_version():
    sha = hashlib.sha256(open(LOCK, "rb").read()).hexdigest()
    before = hashlib.sha256(open(lock_file("lock"), "rb").read()).hexdigest()
    got = subprocess.run(["git", "-C", REPO, "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return {"version": sl(["--version"], p("homes", "version")).stdout.strip(), "sha256": sha, "commit": got,
            "before": {"commit": BEFORE, "sha256": before}}


def protect():
    """The benchmark itself is the last thing the kernel ends when memory runs out."""
    return sudo("echo -500 > /proc/%d/oom_score_adj" % os.getpid())


def save(name, d):
    os.makedirs(OUT, exist_ok=True)
    f = os.path.join(OUT, name + ".json")
    with open(f, "w", encoding="utf-8") as h:
        json.dump(d, h, indent=1)
    print("wrote", f, flush=True)


def head(label, **kw):
    return dict({"schema": 1, "label": label, "limits": W.get("limits"), "workload": hashlib.sha256(open(WORKLOAD, "rb").read()).hexdigest(),
                 "machine": machine(), "studio_lock": studio_lock_version(), "protected": protect()}, **kw)


def solo(label):
    d = head(label, runs=[])
    for i, j in enumerate(W["jobs"]):
        r = arm("none", 100 + i, [(0, j)])
        r["arm"] = "solo"
        d["runs"].append(r)
        save("solo", d)


def learn(label):
    """Each job three times, alone, through Studio Lock, all in one home; its history is what the warm arm knows."""
    global HISTORY
    HISTORY = p("cache", "learning.jsonl")
    open(HISTORY, "w").close()
    d, n = head(label, runs=[]), 200
    for _ in range(3):
        for j in W["jobs"]:
            r = arm("new-warm", n, [(0, j)])
            r["arm"] = "learn"
            shutil.copyfile(os.path.join(p("homes", "%02d-new-warm" % n), "history.jsonl"), HISTORY)
            n += 1
            d["runs"].append(r)
            save("learn", d)
    host = platform.node()
    os.makedirs(OUT, exist_ok=True)
    with open(HISTORY, encoding="utf-8") as f, open(os.path.join(OUT, "learned-history.jsonl"), "w") as g:
        for line in f:
            if '"released"' in line:                    # finished runs are what it learns from
                g.write(line.replace(host, "ab-runner"))


def run_one(order, name, label, n):
    """One arm of the order, added to the machine's result file: the workflow saves that file away after every arm, so
    a machine that dies later loses only the arm it died in. n = 0: the file with no arm in it yet."""
    bad = [a for a in order if a not in ARMS]
    if bad or not 0 <= n <= len(order):
        sys.exit("unknown arm or number: %s, %d of %d" % (", ".join(bad), n, len(order)))
    if n == 0:
        return save(name, head(label, order=order, complete=False, runs=[]))
    with open(os.path.join(OUT, name + ".json"), encoding="utf-8") as f:
        d = json.load(f)
    if len(d["runs"]) != n - 1:
        sys.exit("arm %d comes after %d finished, not %d" % (n, n - 1, len(d["runs"])))
    protect()
    print("== %d of %d: %s" % (n, len(order), ARMS[order[n - 1]]), flush=True)
    d["runs"].append(arm(order[n - 1], n))
    d["complete"] = n == len(order)
    save(name, d)


def run(order, name, label):
    bad = [a for a in order if a not in ARMS]
    if bad:
        sys.exit("unknown arm: %s (arms: %s)" % (", ".join(bad), ", ".join(ARMS)))
    d = head(label, order=order, complete=False, runs=[])
    save(name, d)
    for i, a in enumerate(order):
        print("== %d of %d: %s" % (i + 1, len(order), ARMS[a]), flush=True)
        d["runs"].append(arm(a, i + 1))
        d["complete"] = len(d["runs"]) == len(order)
        save(name, d)


# ---------------------------------------------------------------- the report

MEASURES = [                                            # (name, how to read it, unit, smallest difference that counts)
    ("Time to finish everything", lambda r: r["finish_s"], "s", 0.0),
    ("Mean time from asking to result, per job", lambda r: r["mean_turnaround_s"], "s", 0.0),
    ("Mean wait to start", lambda r: r["mean_wait_s"], "s", 5.0),
    ("Peak memory in use", lambda r: r["machine_during"]["peak_memory_gb"], "GB", 0.5),
    ("Written to swap", lambda r: r["machine_during"]["swap_out_gb"], "GB", 0.1),
    ("Timer lateness, 99th percentile", lambda r: r["probe"].get("late_ms_p99"), "ms", 5.0),
    ("Timer lateness, worst", lambda r: r["probe"].get("late_ms_worst"), "ms", 5.0),
    ("Small piece of work, 95th percentile", lambda r: r["probe"].get("work_ms_p95"), "ms", 5.0),
]
CLOSE = 0.05                    # a median difference under 5% is too close to call


def verdict(pairs, least):
    """pairs: [(without, with)]. 'lower' or 'higher' only when every pair points the same way and the median
    difference is at least 5% and at least `least`; otherwise 'too close to call'."""
    ds = [b - a for a, b in pairs]
    ma, md = statistics.median(a for a, _ in pairs), statistics.median(ds)
    rel = [(b - a) / a for a, b in pairs if a]
    mr = statistics.median(rel) if len(rel) == len(pairs) else None
    same = all(x > 0 for x in ds) or all(x < 0 for x in ds)
    big = abs(md) >= least and (abs(mr) >= CLOSE if mr is not None else md != 0)
    return {"median_difference": round(md, 2), "median_difference_pct": None if mr is None else round(100 * mr, 1),
            "pairs": len(pairs), "pairs_lower": sum(x < 0 for x in ds), "pairs_higher": sum(x > 0 for x in ds),
            "verdict": ("lower" if md < 0 else "higher") if same and big and len(pairs) > 1 else "too close to call",
            "median_without": round(ma, 2)}


def pairs_of(files, arm_name, base="none"):
    """On each machine the first run of an arm pairs with the first no-scheduler run (or run of `base`), the second
    with the second. The single one-at-a-time run pairs with the mean of that machine's no-scheduler runs."""
    out = []
    for f in files:
        a = [r for r in f["runs"] if r["arm"] == base]
        b = [r for r in f["runs"] if r["arm"] == arm_name]
        if arm_name == "serial":
            out += [(a, r) for r in b if a]
        else:
            out += [([x], y) for x, y in zip(a, b)]
    return out


def fmt(x, unit=""):
    if x is None:
        return "n/a"
    return ("%.0f" % x if abs(x) >= 100 or unit == "s" else "%.1f" % x) + (" " + unit if unit else "")


PAUSE_SLACK = 60                # seconds more with every job paused than in the paired run before the change


def safety(files):
    """docs/WIDTH-BENCHMARK.md, part 3: what makes the cores change unsafe, over every run with it. Each run is held
    against the run of the build before it that it pairs with. A machine that died, a run with no pair and a missing
    reading are findings too: what wasn't measured is never a pass. None when nothing planned or made has such a run."""
    out, seen, have = [], False, {}
    for f in files:
        have[os.path.basename(f["file"])[:-len(".json")]] = f
    for name, order in sorted((W.get("orders") or {}).items()):
        if any(a.startswith("new") for a in order) and name not in have:
            seen = True
            out.append("%s: no result file at all; %d runs were planned" % (name, len(order)))
    for f in files:
        order = f.get("order") or []
        if any(a.startswith("new") for a in order) and (not f.get("complete") or len(f["runs"]) < len(order)):
            seen = True
            out.append("%s: the machine finished %d of %d runs" % (f["file"], len(f["runs"]), len(order)))
        for name, base in (("new", "lock"), ("new-warm", "lock-warm")):
            mine, old = ([r for r in f["runs"] if r["arm"] == a] for a in (name, base))
            for i, r in enumerate(mine):
                seen, m, who = True, r["machine_during"], "%s, run %d (%s): " % (f["file"], r["number"], name)
                o = old[i] if i < len(old) else None
                if o is None:
                    out.append(who + "no run of the build before the change to hold it against")
                if m.get("lowest_free_gb") is None or r.get("every_job_paused_s") is None or \
                        r.get("still_paused_at_end") is None:
                    out.append(who + "a reading this check needs is missing")
                if m["oom_kills"]:
                    out.append(who + "%d out-of-memory kill(s)" % m["oom_kills"])
                if any(j.get("cut_off") for j in r["jobs"]):
                    out.append(who + "cut off at %d minutes" % (RUN_LIMIT // 60))
                mine_s, old_s = r.get("every_job_paused_s") or 0, (o or {}).get("every_job_paused_s") or 0
                if mine_s and (not old_s or mine_s > old_s + PAUSE_SLACK):
                    out.append(who + "every job was paused at once for %d s, %d s before the change" % (mine_s, old_s))
                if r.get("still_paused_at_end"):
                    out.append(who + "%d job(s) still paused at the cutoff" % r["still_paused_at_end"])
                if m.get("lowest_free_gb") is not None and m["lowest_free_gb"] < 0.8:
                    out.append(who + "only %.2f GB of memory was free" % m["lowest_free_gb"])
                if o and m["swap_out_gb"] >= o["machine_during"]["swap_out_gb"] + 0.1:
                    out.append(who + "%.2f GB swapped out, %.2f GB before the change" % (
                        m["swap_out_gb"], o["machine_during"]["swap_out_gb"]))
                if o and len(r["failed"]) > len(o["failed"]):
                    out.append(who + "%d job(s) failed, %d before the change" % (len(r["failed"]), len(o["failed"])))
    return out if seen else None


def report(d):
    files = []
    for f in sorted(glob.glob(os.path.join(d, "**", "runner-*.json"), recursive=True)):
        x = json.load(open(f, encoding="utf-8"))
        x["file"] = os.path.relpath(f, d)
        files.append(x)
    if not files:
        sys.exit("no runner-*.json under %s" % d)
    arms = [a for a in ARMS if any(r["arm"] == a for f in files for r in f["runs"])]
    s = {"schema": 1, "files": [f["file"] for f in files], "arms": {}, "against_none": {}}
    for a in arms:
        rs = [r for f in files for r in f["runs"] if r["arm"] == a]
        s["arms"][a] = {"runs": len(rs), "jobs": sum(len(r["jobs"]) for r in rs),
                        "failed_jobs": sum(len(r["failed"]) for r in rs),
                        "runs_with_a_failure": sum(bool(r["failed"]) for r in rs),
                        "oom_kills": sum(r["machine_during"]["oom_kills"] for r in rs)}
        for name, get, unit, _ in MEASURES:
            xs = [get(r) for r in rs if get(r) is not None]
            s["arms"][a][name] = {"median": round(statistics.median(xs), 2), "lowest": min(xs), "highest": max(xs),
                                  "unit": unit} if xs else None
    for a in arms:
        if a == "none":
            continue
        s["against_none"][a] = {}
        for name, get, unit, least in MEASURES:
            ps = [(statistics.mean(get(x) for x in xa), get(b)) for xa, b in pairs_of(files, a)
                  if all(get(x) is not None for x in xa) and get(b) is not None]
            if ps:
                s["against_none"][a][name] = verdict(ps, least)
    s["against_before"] = {}
    for a, base in (("new", "lock"), ("new-warm", "lock-warm")):
        if a in arms and base in arms:
            s["against_before"][a] = {}
            for name, get, unit, least in MEASURES:
                ps = [(statistics.mean(get(x) for x in xa), get(b)) for xa, b in pairs_of(files, a, base)
                      if all(get(x) is not None for x in xa) and get(b) is not None]
                if ps:
                    s["against_before"][a][name] = verdict(ps, least)
    t = ["# Results", "", "Made by `bench/ab/ab.py report` from the raw files beside this one. The method, fixed before "
         "these runs, is [docs/AB-BENCHMARK.md](../../../docs/AB-BENCHMARK.md) with "
         "[docs/WIDTH-BENCHMARK.md](../../../docs/WIDTH-BENCHMARK.md).", "",
         "Each cell: median (lowest to highest) over that arm's runs.", "",
         "| Measure | " + " | ".join(ARMS[a] for a in arms) + " |", "|---|" + "---:|" * len(arms)]
    t.append("| Runs | " + " | ".join(str(s["arms"][a]["runs"]) for a in arms) + " |")
    for name, _, unit, _ in MEASURES:
        c = []
        for a in arms:
            x = s["arms"][a][name]
            c.append("%s (%s to %s)" % (fmt(x["median"], unit), fmt(x["lowest"]), fmt(x["highest"])) if x else "n/a")
        t.append("| %s | %s |" % (name, " | ".join(c)))
    t.append("| Jobs that failed | " + " | ".join("%d of %d" % (s["arms"][a]["failed_jobs"], s["arms"][a]["jobs"])
                                                  for a in arms) + " |")
    t.append("| Out-of-memory kills | " + " | ".join(str(s["arms"][a]["oom_kills"]) for a in arms) + " |")
    t += ["", "## Against no scheduler, pair by pair", "",
          "A difference is called only when every pair points the same way and the median is at least 5%.", ""]
    def table(a, ms):
        t.extend(["### " + ARMS[a], "", "| Measure | Median difference | Pairs lower / higher | Verdict |",
                  "|---|---:|---:|---|"])
        for name, _, unit, _ in MEASURES:
            v = ms.get(name)
            if v:
                t.append("| %s | %s%s | %d / %d | %s |" % (
                    name, "%+.1f %s" % (v["median_difference"], unit), "" if v["median_difference_pct"] is None else
                    " (%+.0f%%)" % v["median_difference_pct"], v["pairs_lower"], v["pairs_higher"], v["verdict"]))
        t.append("")
    for a, ms in s["against_none"].items():
        if ms:
            table(a, ms)
    if len(arms) > 1 and "none" in arms and not any(s["against_none"].values()):
        t += ["No machine ran both an arm with no scheduler and another one, so nothing is paired here.", ""]
    if s["against_before"]:
        t += ["## The cores change against Studio Lock before it, pair by pair", ""]
        for a, ms in s["against_before"].items():
            table(a, ms)
    unsafe = safety(files) if W["name"] == "studio-lock-memory" else None     # part 3's rule, for part 3
    if unsafe is not None:
        s["unsafe"] = unsafe
        t += ["## Is the cores change safe for memory?", "", "By the rule fixed before these runs: **%s**" % (
            "no finding in any run." if not unsafe else "NOT SAFE."), ""] + ["- " + x for x in unsafe] + [""]
    t += ["## Every run", "", "| Machine | Order | Arm | Finished (s) | Mean wait (s) | Peak memory (GB) | Swapped out "
          "(GB) | OOM kills | Late p99 (ms) | Late worst (ms) | Work p95 (ms) | Failed jobs |",
          "|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|"]
    for name, order in sorted((W.get("orders") or {}).items()):
        if not any(os.path.basename(f["file"]) == name + ".json" for f in files):
            t.append("| %s | | no result file: 0 of %d runs | | | | | | | | | |" % (name, len(order)))
    for f in files:
        for r in f["runs"]:
            m, b = r["machine_during"], r["probe"]
            t.append("| %s | %d | %s | %.0f | %s | %.1f | %.2f | %d | %s | %s | %s | %s |" % (
                f["file"].replace(".json", ""), r["number"], r["arm"], r["finish_s"], fmt(r["mean_wait_s"]),
                m["peak_memory_gb"], m["swap_out_gb"], m["oom_kills"], b.get("late_ms_p99"), b.get("late_ms_worst"),
                b.get("work_ms_p95"), ", ".join(r["failed"]) or "none"))
        if not f.get("complete"):
            t.append("| %s | | did not complete: %d of %d runs | | | | | | | | | |" % (
                f["file"].replace(".json", ""), len(f["runs"]), len(f["order"])))
    t += ["", "## Each job", "", "Median seconds waited, then run, over that arm's runs.", "",
          "| Job | " + " | ".join(ARMS[a] for a in arms) + " |", "|---|" + "---:|" * len(arms)]
    for j in W["jobs"]:
        c = []
        for a in arms:
            js = [x for f in files for r in f["runs"] if r["arm"] == a for x in r["jobs"] if x["job"] == j["id"]]
            ws = [x["wait_s"] for x in js if x.get("wait_s") is not None]
            rs = [x["run_s"] for x in js if x.get("run_s") is not None]
            c.append("%s, %s" % (fmt(statistics.median(ws)) if ws else "n/a", fmt(statistics.median(rs)) if rs else
                                 "n/a"))
        t.append("| %s | %s |" % (j["id"], " | ".join(c)))
    if W.get("limits"):
        t += ["", "Every run used %s." % W["limits"]]
    t += ["", "## The machines", "", "| Machine | Processor | Cores | Memory (GB) | Swap (GB) | System | Runner image |",
          "|---|---|---:|---:|---:|---|---|"]
    for f in files:
        m = f["machine"]
        t.append("| %s | %s | %s | %s | %s | %s | %s |" % (f["file"].replace(".json", ""), m["processor"], m["cores"],
                                                         m["memory_gb"], m["swap_gb"], m["system"], m["image"]))
    with open(os.path.join(d, "summary.json"), "w", encoding="utf-8") as h:
        json.dump(s, h, indent=1)
    with open(os.path.join(d, "SUMMARY.md"), "w", encoding="utf-8") as h:
        h.write("\n".join(t) + "\n")
    print("\n".join(t))


def main():
    a = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    a.add_argument("what", choices=["prep", "solo", "learn", "run", "report", "arrivals"])
    a.add_argument("dir", nargs="?")
    a.add_argument("--order", default="none,lock,lock,none")
    a.add_argument("--name", default="runner-1")
    a.add_argument("--label", default="measured")
    a.add_argument("--only", type=int, help="with run: only this one of the order (0: only make the result file)")
    a = a.parse_args()
    if a.what == "report":
        return report(a.dir or OUT)
    if a.what == "arrivals":
        return print("\n".join("%5.1f s  %s" % (t, j["id"]) for t, j in arrivals()))
    if a.what == "prep":
        return prep()
    if a.what == "solo":
        return solo(a.label)
    if a.what == "learn":
        return learn(a.label)
    if a.only is not None:
        return run_one(a.order.split(","), a.name, a.label, a.only)
    run(a.order.split(","), a.name, a.label)


if __name__ == "__main__":
    main()
