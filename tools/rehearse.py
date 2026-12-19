#!/usr/bin/env python3
r"""The Studio Lock 4 rollout rehearsal: one command that proves, with real processes, that Studio Lock 4 can go live
next to the agents that run Studio Lock 3 today, and can be taken back in one step. Nothing it does touches the live
setup: it copies the Studio Lock 3 file (and, if there is one, the live board) into a new folder in the system's
temporary folder, gives every Studio Lock there its own home and board, and works only in that folder.

On the studio PC (Windows), from a checkout of this repository:

    python tools\rehearse.py

Elsewhere (CI, a Mac, Linux) it runs the same checks against Studio Lock 3.0.0 from this repository's history:

    python3 tools/rehearse.py

What it proves (each line of the table it prints):
  1. v3 and v4 agents book side by side on one board and never overbook it, including a v4 run whose own process
     dies while its job lives on.
  2. A run waiting its turn picks up a changed Studio Lock file (on Windows: the restart hand-back).
  3. The swap from v3 to v4 and the revert from v4 to v3, with `revert-check` first, while jobs of both run.
  4. Break the glass on a real job tree that v4 started, then restore.
  5. The memory guard pauses a real, growing job and resumes it by itself (on pinned test readings that count only
     in a temporary folder).
  6. Observe-only writes down what it would do and does none of it.
  7. The background service installs nothing (no scheduled task, no login item) and runs without one.
  8. No Studio Lock process (and no job it started) listens on a network port.
It prints a pass or fail table, writes result.json in its folder, stops every process it started, and exits 1 if
anything failed. It only READS the live kit file, board and history, once each, to copy them. On the studio PC the
v4 side is the kit's own file: Studio Lock 4 with the kit block (rollout/kit), run through a copy of the kit's
launcher with the kit's own command line, exactly as every app's agents will run it.

Options: --v3 FILE (default: the live kit file on the studio PC, else Studio Lock 3.0.0 from git), --v4 FILE
(default: this repository's studio_lock.py), --board FILE and --history FILE (copies to start from; default: the live
kit's, if there are any), --no-board (neither), --scratch DIR (an existing folder to work in instead of the system's
temporary folder, for example C:\B7Dev\tmp\sl-rehearsal; the rehearsal makes one new folder in it and never writes
anywhere else there), --only 1,3,5, --clean (remove that new folder at the end).
Standard library only, Python 3.8 or newer. Never opens a port, never makes a network call."""
import argparse
import hashlib
import importlib.util
import json
import os
import platform
import re
import shutil
import socket
import subprocess
import sys
import tempfile
import time

IS_WIN = os.name == "nt"
SYS32 = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32")


def win_tool(name):
    """A Windows tool by its full path in System32 (never one a folder on PATH could stand in for)."""
    p = os.path.join(SYS32, *({"powershell": ["WindowsPowerShell", "v1.0", "powershell.exe"]}.get(name) or
                              [name + ".exe"]))
    return p if os.path.isfile(p) else name
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
LIVE_KIT = r"C:\B7 Collective\- Apps\BASE\studio_lock.py"
LIVE_BOARD = r"C:\B7Dev\studio_board.json"
LIVE_HISTORY = r"C:\B7Dev\studio_history.jsonl"
V3_REFS = ("107f2bb",)    # Studio Lock 3.0.0 on main (the repo has no tags; CI checks the commit is there)
KIT_LAUNCHER = '''import os, runpy, sys
APP = %r
KIND = "professional"
HERE = os.path.dirname(os.path.abspath(__file__))
WAIT_LOG = %r
HOLDS = %r
SHARED = os.environ.get("STUDIO_LOCK_SHARED", r"C:\\B7 Collective\\- Apps\\BASE\\studio_lock.py")
if not os.path.isfile(SHARED):
    sys.exit("studio_lock: the shared Studio Lock is missing at %%s; tell Karim in one line" %% SHARED)
os.environ["STUDIO_APP"], os.environ["STUDIO_KIND"] = APP, KIND
os.environ["STUDIO_LOCK_LOG"], os.environ["STUDIO_MY_HOLDS"] = os.path.abspath(WAIT_LOG), os.path.abspath(HOLDS)
sys.argv[0] = SHARED
runpy.run_path(SHARED, run_name="__main__")
'''   # the kit's kit/studio_lock_launcher.py, filled in, exactly as each app's tools/studio_lock.py runs it
SLEEPER = "import sys, time\ntime.sleep(float(sys.argv[1]) if len(sys.argv) > 1 else 3600)\n"
UNTIL_STOP = ('import os, sys, time\nopen(sys.argv[1] + ".pid", "w").write(str(os.getpid()))\nend = time.time() + '
              'float(sys.argv[2])\nwhile not os.path.exists(sys.argv[1] + ".stop") and time.time() < end:\n'
              '    time.sleep(0.1)\nprint("JOB DONE")\n')
TREE = ('import os, subprocess, sys, time\nme, depth, d = sys.argv[1], int(sys.argv[2]), sys.argv[3]\n'
        'open(os.path.join(d, "%d.pid" % os.getpid()), "w").write(me)\nkids = []\n'
        'if depth > 0:\n    for i in range(2 if depth == 2 else 1):\n'
        '        kids.append(subprocess.Popen([sys.executable, __file__, me + str(i), str(depth - 1), d]))\n'
        'end = time.time() + 600\nwhile time.time() < end:\n    time.sleep(0.2)\n')
GROWER = ('import os, sys, time\nf, cap = sys.argv[1], int(sys.argv[2])\nkeep, n = [], 0\n'
          'open(f + ".pid", "w").write(str(os.getpid()))\nend = time.time() + 600\n'
          'while not os.path.exists(f + ".stop") and time.time() < end:\n'
          '    n += 1\n    if len(keep) < cap and n % 2 == 0:\n        keep.append(bytes([n % 251 + 1]) * (16 << 20))\n'
          '    open(f + ".tmp", "w").write(str(n))\n    try:\n        os.replace(f + ".tmp", f)\n'
          '    except PermissionError:\n        pass\n    time.sleep(0.1)\n'
          'print("GROWER DONE", len(keep))\n')
# (Windows refuses the rename while the rehearsal is reading the count: that tick's count is skipped, the next one
# lands. CI, Dec 19, 2026, windows-11-arm: "Access is denied" ended the job.)
PLACE_VARS = {"XDG_CONFIG_HOME", "TMPDIR", "TEMP", "TMP"}
BOOKING = re.compile(r"booking ([0-9a-f]{6,})")


def booking(out):
    m = BOOKING.search(out or "")
    return m.group(1) if m else None


# ---------------------------------------------------------------- the table

class Table:
    def __init__(self, label=""):
        self.rows = []
        self.label = label

    def add(self, phase, check, ok, detail="", windows_only=False):
        check = ("[%s] " % self.label if self.label else "") + check
        status = "PASS" if ok is True else "FAIL" if ok is False else str(ok)
        if not isinstance(detail, str):
            detail = json.dumps(detail, default=str)
        self.rows.append({"phase": phase, "check": check, "status": status, "detail": detail[:2000],
                          "windows_only": bool(windows_only)})
        print("  %-4s  %s%s" % (status, check, ("  (" + detail[:400].replace("\n", " ") + ")")
                                if detail and status != "PASS" else ""), flush=True)
        return ok is True

    def failed(self):
        return [r for r in self.rows if r["status"] == "FAIL"]

    def show(self):
        w = min(100, max([len(r["check"]) for r in self.rows] + [10]))
        print("\n%-6s %-2s %-*s  %s" % ("RESULT", "#", w, "CHECK", "NOTE"))
        for r in self.rows:
            note = "the Windows part runs only on Windows" if r["windows_only"] and not IS_WIN else ""
            if r["status"] != "PASS":
                note = (note + "; " if note else "") + r["detail"][:160].replace("\n", " ")
            print("%-6s %-2s %-*s  %s" % (r["status"], r["phase"], w, r["check"][:w], note))


# ---------------------------------------------------------------- processes and files

def scrubbed_env():
    """This process's environment without anything that could point a Studio Lock at the live setup."""
    env = {k: v for k, v in os.environ.items() if not k.upper().startswith(("STUDIO_", "PHONE_LOCK"))}
    env.pop("PYTHONPATH", None)
    return env


def read_json(p, default=None):
    for _ in range(40):
        try:
            with open(p, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return default
        except (OSError, ValueError):          # being replaced right now (Windows), or half-written
            time.sleep(0.05)
    return default


def read_rows(p):
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            rows = []
            for x in f:
                try:
                    rows.append(json.loads(x))
                except ValueError:
                    pass
            return rows
    except OSError:
        return []


def write(p, text):
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        f.write(text)


def replace_file(src, dst):
    """Swap the file at dst for src in one step (as the kit sync or a person's copy would)."""
    tmp = dst + ".swap"
    shutil.copyfile(src, tmp)
    for _ in range(50):
        try:
            os.replace(tmp, dst)
            return
        except PermissionError:                 # Windows: someone has it open for a moment
            time.sleep(0.1)
    os.replace(tmp, dst)


def alive(pid):
    if not pid:
        return False
    if IS_WIN:
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        code = ctypes.c_ulong()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259
    try:
        os.kill(int(pid), 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                         # a zombie (ended, not yet reaped by its parent) has ended
        with open("/proc/%d/stat" % int(pid)) as f:
            return f.read().rsplit(")", 1)[1].split()[0] != "Z"
    except (OSError, IndexError):
        return True


def zombie(pid):
    """Linux: has this process ended without its parent collecting it yet? In a container whose first process never
    collects orphans, an orphan stays like this for good, and every Studio Lock counts it as still running."""
    try:
        with open("/proc/%d/stat" % int(pid)) as f:
            return f.read().rsplit(")", 1)[1].split()[0] == "Z"
    except (OSError, IndexError, ValueError, TypeError):
        return False


def wait_for(fn, seconds, step=0.1):
    end = time.time() + seconds
    while time.time() < end:
        try:
            v = fn()
        except (OSError, ValueError, KeyError, IndexError, TypeError):
            v = None
        if v:
            return v
        time.sleep(step)
    return None


def kill_tree(pid):
    if IS_WIN:
        subprocess.run([win_tool("taskkill"), "/T", "/F", "/PID", str(pid)], capture_output=True)
    else:
        try:
            os.kill(int(pid), 9)
        except OSError:
            pass


def proc_lines():
    """[(pid, command line)] of every process this user can see."""
    out = []
    if IS_WIN:
        try:
            ps = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
                  "ForEach-Object { \"$($_.ProcessId)`t$($_.CommandLine)\" }")
            text = subprocess.run([win_tool("powershell"), "-NoProfile", "-Command", ps], capture_output=True,
                                  encoding="utf-8", errors="replace", timeout=90).stdout
            for line in text.splitlines():
                pid, _, cmd = line.partition("\t")
                if pid.strip().isdigit():
                    out.append((int(pid), cmd))
        except (OSError, subprocess.TimeoutExpired):
            pass
    elif os.path.isdir("/proc/self"):
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    with open("/proc/%s/cmdline" % d, "rb") as f:
                        out.append((int(d), f.read().replace(b"\0", b" ").decode("utf-8", "replace")))
                except OSError:
                    pass
    else:
        text = subprocess.run(["ps", "-axo", "pid=,command="], capture_output=True, text=True,
                              errors="replace").stdout
        for line in text.splitlines():
            pid, _, cmd = line.strip().partition(" ")
            if pid.isdigit():
                out.append((int(pid), cmd))
    return out


def listening(pids):
    """{pid: [ports]} for these processes that listen on a TCP port or hold a UDP port, or None if that can't be
    read on this computer."""
    pids, found = set(pids), {}
    if not pids:
        return {}
    try:
        if IS_WIN:
            text = subprocess.run([win_tool("netstat"), "-ano"], capture_output=True, text=True, errors="replace",
                                  timeout=90).stdout
            for line in text.splitlines():
                f = line.split()
                if len(f) >= 4 and f[0] in ("TCP", "UDP") and f[-1].isdigit() and int(f[-1]) in pids and (
                        f[0] == "UDP" or f[3] == "LISTENING"):
                    found.setdefault(int(f[-1]), []).append(f[0] + " " + f[1])
            return found
        if os.path.isdir("/proc/net"):
            inodes = {}
            for name, listen_only in (("tcp", True), ("tcp6", True), ("udp", False), ("udp6", False)):
                try:
                    with open("/proc/net/" + name) as f:
                        for line in f.readlines()[1:]:
                            x = line.split()
                            if not listen_only or x[3] == "0A":
                                inodes[x[9]] = "%s %s" % (name, x[1])
                except OSError:
                    pass
            for p in pids:
                try:
                    for fd in os.listdir("/proc/%d/fd" % p):
                        m = re.match(r"socket:\[(\d+)\]", os.readlink("/proc/%d/fd/%s" % (p, fd)))
                        if m and m.group(1) in inodes:
                            found.setdefault(p, []).append(inodes[m.group(1)])
                except OSError:
                    pass
            return found
        lsof = shutil.which("lsof") or "/usr/sbin/lsof"
        text = subprocess.run([lsof, "-nP", "-a", "-p", ",".join(map(str, pids)), "-i"], capture_output=True,
                              text=True, errors="replace", timeout=90).stdout
        for line in text.splitlines()[1:]:
            f = line.split()
            if len(f) > 8 and f[1].isdigit() and ("LISTEN" in line or " UDP " in line):
                found.setdefault(int(f[1]), []).append(" ".join(f[7:]))
        return found
    except (OSError, subprocess.TimeoutExpired):
        return None


def sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        h.update(f.read())
    return h.hexdigest()[:16]


def v3_from_git():
    for ref in V3_REFS:
        try:
            p = subprocess.run(["git", "-C", ROOT, "show", ref + ":studio_lock.py"], capture_output=True, timeout=60)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if p.returncode == 0 and b'__version__ = "3.0.0"' in p.stdout:
            return p.stdout
    return None


def v3_kind(text):
    """"kit" for the B7 kit's v3 file, "public" for Studio Lock 3.0.0, else None."""
    if 'ap.add_argument("--for"' in text and "STUDIO_APP" in text:
        return "kit"
    if '__version__ = "3.0.0"' in text:
        return "public"
    return None


# ---------------------------------------------------------------- the rehearsal

class Rehearsal:
    def __init__(self, a, gate="base", top=None):
        self.a = a
        self.gate = gate                        # "base": BASE first; "all": every chat
        self.owners = "B7 BASE" if gate == "base" else "*"
        self.t = Table({"base": "BASE first", "all": "every chat"}[gate])
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="gate-%s-" % gate, dir=top))
        self.procs = []                         # every Popen this rehearsal started
        self.keepers = set()                    # its own placeholder processes
        self.ports = {}                         # pid -> ports seen listening
        self.port_checks = 0
        self.port_unknown = False
        self.outputs = []                       # every Studio Lock output, checked for tracebacks
        self.info = {}
        self.kit = False
        self.cores, self.mem = 16, 64
        self.budget_cores, self.budget_mem = 12, 48

    # ----- places
    def phase_dir(self, n):
        d = os.path.join(self.root, "p%s" % n)
        os.makedirs(d, exist_ok=True)
        return d

    def inside(self, p):
        p = os.path.normcase(os.path.realpath(p))
        return p == os.path.normcase(self.root) or p.startswith(os.path.normcase(self.root) + os.sep)

    def env(self, d, app="B7 BASE", **extra):
        """The environment of a Studio Lock in phase folder d: every place inside it, readings pinned."""
        env = scrubbed_env()
        # The children's temporary folder is the rehearsal's own folder, so pinned test readings count there (and
        # only there) even under --scratch, and nothing a job puts in its temporary folder lands anywhere else.
        env.update(TMPDIR=self.root, TEMP=self.root, TMP=self.root)
        cores, mem = str(self.cores), str(self.mem)
        live = "cpu=10,avail=%d,gpu=0" % self.mem
        env.update(STUDIO_LOCK_TESTING="1", STUDIO_LOCK_WSL_FORWARD="0", STUDIO_LOCK_FAKE_LIVE=live,
                   STUDIO_LOCK_FAKE_DISK="free=500,total=1000", STUDIO_LOCK_FAKE_GPU="none",
                   PYTHONIOENCODING="utf-8", XDG_CONFIG_HOME=os.path.join(d, "xdg"))
        if not self.kit:                        # the kit's file carries its own gate (KIT_V4_OWNERS)
            env["STUDIO_LOCK_V4_OWNERS"] = self.owners
        if self.kit:
            safe = os.path.join(d, "app-" + re.sub(r"[^A-Za-z0-9]+", "-", app))
            env.update(STUDIO_DIR=d, STUDIO_BOARD=os.path.join(d, "studio_board.json"),
                       STUDIO_HISTORY=os.path.join(d, "studio_history.jsonl"),
                       STUDIO_OWNER=os.path.join(d, "studio_owner.json"),
                       STUDIO_LOCK=os.path.join(d, "studio_lock.json"),
                       PHONE_LOCK=os.path.join(d, "phone_lock.json"), STUDIO_LOCK_LOG=safe + "-waits.jsonl",
                       STUDIO_MY_HOLDS=safe + "-holds.json", STUDIO_APP=app, STUDIO_KIND="professional",
                       STUDIO_CORES=cores, STUDIO_MEM_GB=mem, STUDIO_FAKE_LIVE=live)
        else:
            env.update(STUDIO_LOCK_HOME=d, STUDIO_LOCK_CORES=cores, STUDIO_LOCK_MEMORY_GB=mem)
        env.update(extra)
        for k, v in env.items():                # the one rule this rehearsal never bends
            pathish = os.sep in v or "/" in v
            if (k.upper().startswith(("STUDIO", "PHONE_LOCK")) or k.upper() in PLACE_VARS) and pathish and \
                    not self.inside(v):
                raise SystemExit("rehearsal stopped before running anything: %s=%s is outside its folder" % (k, v))
        return env

    def home4(self, d):
        """Studio Lock 4's own home in phase folder d (the kit block puts it in studio-lock-4 beside the board)."""
        return os.path.join(d, "studio-lock-4") if self.kit else d

    def env4(self, d, app="B7 BASE", **extra):
        """For the rehearsal's in-process helpers (no kit block runs there): Studio Lock 4's places written out."""
        env = self.env(d, app)
        if self.kit:
            env.update(STUDIO_LOCK_HOME=self.home4(d), STUDIO_LOCK_BOARD=env["STUDIO_BOARD"],
                       STUDIO_LOCK_HISTORY=env["STUDIO_HISTORY"], STUDIO_LOCK_OWNER_FILE=env["STUDIO_OWNER"],
                       STUDIO_LOCK_CORES=str(self.cores), STUDIO_LOCK_MEMORY_GB=str(self.mem),
                       STUDIO_LOCK_V4_OWNERS=self.owners)
        env.update(extra)
        return env

    def board_file(self, d):
        return os.path.join(d, "studio_board.json" if self.kit else "board.json")

    def history_file(self, d):
        return os.path.join(d, "studio_history.jsonl" if self.kit else "history.jsonl")

    def board(self, d):
        return read_json(self.board_file(d), {"holds": [], "queue": []}) or {"holds": [], "queue": []}

    # ----- command lines in each version's own words
    def argv(self, side, app, words, script=None, launcher=False):
        """side "v3" or "v4"; words: (command, {option: value}, [the job's command])."""
        cmd, opts, command = words
        res = opts.get("@res")                  # a device the job signs out (the kit's --for phone)
        script = script or (self.v3 if side == "v3" else self.v4)
        py = [sys.executable] + (["-I"] if self.kit else [])
        py = py + [self.launcher(app) if launcher else script]
        if self.kit:
            args = ["--for", res or "pc", cmd]
        else:
            args = [cmd] + ([res] if res and cmd in ("claim", "run") else []) + (
                ["--owner", app] if cmd in ("claim", "run", "release") else [])
        for k, v in opts.items():
            if k == "@res":
                continue
            if v is True:
                args.append(k)
            elif v is not None:
                args += [k, str(v)]
        return py + args + (["--"] + command if command else [])

    def launcher(self, app):
        d = os.path.join(self.root, "launchers")
        p = os.path.join(d, re.sub(r"[^A-Za-z0-9]+", "_", app) + ".py")
        if not os.path.exists(p):
            write(p, KIT_LAUNCHER % (app, p + ".waits.jsonl", p + ".holds.json"))
        return p

    def cli(self, side, app, d, words, script=None, launcher=False, env=None, timeout=180):
        e = self.env(d, app, **(env or {}))
        if launcher:
            e["STUDIO_LOCK_SHARED"] = script
        p = subprocess.run(self.argv(side, app, words, script, launcher), capture_output=True, encoding="utf-8",
                           errors="replace", env=e, timeout=timeout, cwd=d, stdin=subprocess.DEVNULL)
        out = p.stdout + p.stderr
        self.outputs.append((side, words[0], out))
        return p.returncode, out

    def raw(self, script, d, *args, app="B7 BASE", env=None, timeout=180):
        """Studio Lock's own words, straight to a file (revert-check, service, mode)."""
        e = self.env(d, app, **(env or {}))
        p = subprocess.run([sys.executable] + (["-I"] if self.kit else []) + [script] + list(args),
                           capture_output=True, encoding="utf-8", errors="replace", env=e, cwd=d, timeout=timeout,
                           stdin=subprocess.DEVNULL)
        self.outputs.append(("v4", args[0], p.stdout + p.stderr))
        return p.returncode, p.stdout + p.stderr

    def popen(self, side, app, d, words, script=None, launcher=False, env=None, name="run"):
        e = self.env(d, app, **(env or {}))
        if launcher:
            e["STUDIO_LOCK_SHARED"] = script
        log = open(os.path.join(d, "%s-%d.log" % (name, len(self.procs))), "w+", encoding="utf-8",
                   errors="replace")
        p = subprocess.Popen(self.argv(side, app, words, script, launcher), stdout=log, stderr=subprocess.STDOUT,
                             env=e, cwd=d, stdin=subprocess.DEVNULL)
        p.log = log
        self.procs.append(p)
        return p

    def output(self, p):
        p.log.flush()
        p.log.seek(0)
        text = p.log.read()
        self.outputs.append(("bg", "run", text))
        return text

    def job(self, name, code, *args):
        p = os.path.join(self.root, "jobs", name + ".py")
        if not os.path.exists(p):
            write(p, code)
        return [sys.executable, p] + [str(a) for a in args]

    def placeholder(self, seconds=3600):
        p = subprocess.Popen(self.job("sleeper", SLEEPER, seconds), stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        self.keepers.add(p.pid)
        return p

    def helper(self, d, what, *args, env=None, timeout=240):
        """One of this file's helpers, in its own process: it loads the v4 file as a module, inside folder d."""
        e = self.env4(d, **(env or {}))
        p = subprocess.run([sys.executable, os.path.abspath(__file__), "--_helper", what, "--v4", self.v4] +
                           [str(x) for x in args], capture_output=True, encoding="utf-8", errors="replace", env=e,
                           cwd=d, timeout=timeout, stdin=subprocess.DEVNULL)
        last = (p.stdout.strip().splitlines() or [""])[-1]
        try:
            return json.loads(last), p.stdout + p.stderr
        except ValueError:
            return None, p.stdout + p.stderr

    def claim(self, side, app, d, cpu, mem, pid, job=None, **kw):
        return self.cli(side, app, d, ("claim", {"--job": job or "rehearsal %s" % app, "--minutes": 30, "--pid": pid,
                                                 "--cpu": cpu, "--mem": mem}, None), **kw)

    def release(self, side, app, d, hold=None, res=None, **kw):
        return self.cli(side, app, d, ("release", {"--hold": hold, "@res": res}, None), **kw)

    @staticmethod
    def run_words(job, cpu, mem, command, wait=None, minutes=10):
        return ("run", {"--job": job, "--minutes": minutes, "--cpu": cpu, "--mem": mem, "--wait": wait}, command)

    def hold_of(self, d, app, job=None):
        for h in self.board(d).get("holds", []):
            if (h.get("owner") or h.get("app")) == app and (job is None or h.get("job") == job):
                return h
        return None

    def within_budget(self, d):
        b = self.board(d)
        cpu = sum(int(h.get("cpu") or 0) for h in b.get("holds", []))
        mem = sum(float(h.get("mem_gb") or 0) for h in b.get("holds", []))
        return cpu <= self.budget_cores and mem <= self.budget_mem + 1e-6, "booked %d of %d cores, %.1f of %d GB" % (
            cpu, self.budget_cores, mem, self.budget_mem)

    # ----- ports
    def ours(self):
        me = os.getpid()
        root = os.path.normcase(self.root)                  # Windows: one path, any letter case
        return [p for p, cmd in proc_lines() if p != me and root in os.path.normcase(cmd)]

    def check_ports(self, when):
        got = listening(self.ours())
        self.port_checks += 1
        if got is None:
            self.port_unknown = True
            return
        for p, ports in got.items():
            self.ports.setdefault(str(p), {"when": when, "ports": ports})

    # ---------------------------------------------------------------- setup
    def setup(self):
        a = self.a
        print("Studio Lock 4 rollout rehearsal in %s" % self.root, flush=True)
        bin_ = os.path.join(self.root, "bin")
        os.makedirs(bin_)
        src = a.v3 or (LIVE_KIT if os.path.isfile(LIVE_KIT) else None)
        if src:
            with open(src, "rb") as f:          # the only read of the live kit file
                data = f.read()
            self.info["v3_source"] = src
        else:
            data = v3_from_git()
            self.info["v3_source"] = "Studio Lock 3.0.0 from git"
        if not data:
            raise SystemExit("rehearsal: no Studio Lock 3 file to rehearse with (give --v3 FILE)")
        kind = v3_kind(data.decode("utf-8", "replace"))
        if kind is None:
            raise SystemExit("rehearsal: %s is neither the B7 kit's v3 nor Studio Lock 3.0.0" % src)
        self.kit = kind == "kit"
        self.v3 = os.path.join(bin_, "v3_studio_lock.py")
        with open(self.v3, "wb") as f:
            f.write(data)
        v4src = a.v4 or os.path.join(ROOT, "studio_lock.py")
        with open(v4src, encoding="utf-8", newline="") as f:
            v4text = f.read()
        if self.kit and "def kit_main(" in v4text:       # a kit file already: rehearse it with this gate
            v4text = re.sub(r'^KIT_V4_OWNERS = "[^"]*"', 'KIT_V4_OWNERS = "%s"' % self.owners, v4text, count=1,
                            flags=re.M)
        elif self.kit:                                   # the PC's agents will run the kit's file: v4 + kit block
            spec = importlib.util.spec_from_file_location(
                "make_kit_file", os.path.join(ROOT, "rollout", "kit", "make_kit_file.py"))
            mk = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mk)
            with open(os.path.join(ROOT, "rollout", "kit", "kit_front.py"), encoding="utf-8", newline="") as f:
                v4text = mk.build(v4text, f.read(), self.owners)
        self.v4 = os.path.join(bin_, "v4_studio_lock.py")
        with open(self.v4, "w", encoding="utf-8", newline="") as f:
            f.write(v4text)
        m = re.search(r'RELEASE = "([^"]+)"|__version__ = "([^"]+)"', data.decode("utf-8", "replace"))
        m4 = re.search(r'__version__ = "([^"]+)"', v4text)
        self.info.update(v3_version=m and (m.group(1) or m.group(2)), v3_sha=sha(self.v3), v4_sha=sha(self.v4),
                         v4_source=v4src, v4_version=m4 and m4.group(1), kit=self.kit,
                         python=sys.version.split()[0], platform=platform.platform(), host=socket.gethostname())
        self.board_src = None if a.no_board else (a.board or (LIVE_BOARD if self.kit and os.path.isfile(LIVE_BOARD)
                                                              else None))
        self.history_src = None if a.no_board else (a.history or (
            LIVE_HISTORY if self.kit and os.path.isfile(LIVE_HISTORY) else None))
        print("v3: %s (%s)\nv4: %s%s\n" % (self.info["v3_source"], self.info["v3_version"], v4src,
                                          " with the kit block" if self.kit else ""), flush=True)

    def config(self, d):
        if not self.kit:                        # the kit block writes the kit's own config by itself
            write(os.path.join(d, "config.json"), json.dumps({
                "auto_detect": False, "machine": {"name": "Studio PC", "keep_cores": 4, "keep_memory_gb": 16},
                "resources": {"phone": {"note": "test phone"}}}))

    def no_traceback(self, phase):
        bad = [(s, c, o) for s, c, o in self.outputs if "Traceback (most recent call last)" in o]
        self.outputs = []
        self.t.add(phase, "No Studio Lock command crashed (no Python traceback in any output)", not bad,
                   "; ".join("%s %s: %s" % (s, c, o[-400:]) for s, c, o in bad[:3]))

    # ---------------------------------------------------------------- 1. side by side
    def phase1(self):
        print("1. v3 and v4 side by side on one board", flush=True)
        d = self.phase_dir(1)
        self.config(d)
        keeper = self.placeholder()
        copied, booked_cpu, booked_mem = 0, 0, 0.0
        if self.board_src and os.path.isfile(self.board_src):
            with open(self.board_src, "rb") as f:   # the only read of the live board
                raw = f.read()
            try:
                b = json.loads(raw.decode("utf-8"))
            except ValueError:
                b = None
            if isinstance(b, dict) and isinstance(b.get("holds"), list):
                b["holds"] = [h for h in b["holds"] if isinstance(h, dict)]
                for h in b["holds"]:            # never a real process: each booking now rests on our placeholder
                    for k in ("job_pid", "job_pid_start", "job_token", "runner_pid", "runner_start", "stand_in"):
                        h.pop(k, None)
                    h.update(pid=keeper.pid, pid_start=None)
                b["queue"] = []                 # a copied waiter would decide these turns, not the rehearsal
                copied = len(b["holds"])
                booked_cpu = sum(int(h.get("cpu") or 0) for h in b["holds"])
                booked_mem = sum(float(h.get("mem_gb") or 0) for h in b["holds"])
                write(self.board_file(d), json.dumps(b))
            self.info["live_board_copied"] = {"from": self.board_src, "holds": copied, "cores": booked_cpu,
                                              "memory_gb": booked_mem}
        rows = 0
        if self.history_src and os.path.isfile(self.history_src):
            shutil.copyfile(self.history_src, self.history_file(d))   # the only read of the live history
            rows = len(read_rows(self.history_file(d)))
            self.info["live_history_copied"] = {"from": self.history_src, "rows": rows}
        self.cores, self.mem = 16 + booked_cpu, int(64 + booked_mem + 1)
        self.budget_cores, self.budget_mem = self.cores - 4, self.mem - 16
        if copied:
            code, out = self.cli("v4", "B7 BASE", d, ("status", {"--json": True}, None))
            try:
                seen = len(json.loads(out[out.index("{"):])["running"])
            except (ValueError, KeyError):
                seen = -1
            self.t.add(1, "v4 reads a copy of the live board (%d bookings)" % copied, seen == copied,
                       "saw %s of %d: %s" % (seen, copied, out[-300:]))
            code, out = self.cli("v3", "B7 BASE", d, ("status", {}, None))
            self.t.add(1, "v3 reads the same copy", code in (0, 1) and "Traceback" not in out, out[-300:])
        if rows:
            code, out = self.cli("v4", "B7 BASE", d, ("history", {"--days": 3650}, None))
            apps = sorted({r.get("app") or r.get("owner") for r in read_rows(self.history_file(d))} - {None})
            self.t.add(1, "v4 reads a copy of the live history (%d rows, %d apps) and names every app" % (
                rows, len(apps)), code == 0 and all(x[:24] in out for x in apps), "%s | %s" % (apps, out[-400:]))
            code, out = self.cli("v3", "B7 BASE", d, ("history", {}, None))
            self.t.add(1, "v3 reads the same copy", code == 0, out[-300:])
        # Eight agents, four on each version, ask at the same moment for 16 GB each: exactly 3 fit. Memory, because
        # it is hard for every agent on either gate (a Studio Lock 4 agent's cores are soft). Both versions must see
        # room for 3 and not for 4, whichever asks 4th: v3 has 49 GB of budget (3 x 16 = 48 fits, 64 doesn't); v4
        # has the pinned 65 GB free less its 6.5 GB floor, 58.5 GB, with the jobs that just started counted at their
        # bookings (48 fits, 64 doesn't). At 14 GB each v4 saw room for a 4th (56 GB) where v3 didn't, so the count
        # depended on which version happened to ask 4th (CI, Dec 18, 2026: 4 won on windows-2022).
        ps = []
        for i, app in enumerate("Rehearsal %s" % c for c in "ABCDEFGH"):
            side = "v3" if i % 2 == 0 else "v4"
            ps.append((side, app, subprocess.Popen(
                self.argv(side, app, ("claim", {"--job": "same moment", "--minutes": 30, "--pid": keeper.pid,
                                                "--cpu": 1, "--mem": 16}, None)),
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=self.env(d, app), cwd=d,
                stdin=subprocess.DEVNULL, encoding="utf-8", errors="replace")))
        got = []
        for side, app, p in ps:
            out = p.communicate(timeout=180)[0]
            self.outputs.append((side, "claim", out))
            got.append((side, app, p.returncode, out))
        won = [(s, a_, booking(o)) for s, a_, c, o in got if c == 0]
        ok, why = self.within_budget(d)
        self.t.add(1, "8 agents (4 on v3, 4 on v4) ask at once: exactly 3 get the free memory",
                   len(won) == 3 and all(c in (0, 75) for _, _, c, _ in got) and ok,
                   "%d won (%s); %s; %s" % (len(won), ", ".join("%s %s" % (s, a_) for s, a_, _ in won), why,
                                            [(s, a_, c) for s, a_, c, _ in got]))
        crossed = True
        for side, app, hold in won:             # each released by the other version
            code, out = self.release("v4" if side == "v3" else "v3", app, d, hold)
            crossed = crossed and code == 0 and self.hold_of(d, app) is None
        self.t.add(1, "Each of those bookings is released by the other version", crossed, self.board(d).get("holds"))
        # A v4 run whose own process dies while its job lives on keeps its booking: nobody overbooks.
        f = os.path.join(d, "orphan")
        run = self.popen("v4", "Rehearsal Run", d, self.run_words("outlives its run", 1, 30,
                                                                  self.job("until_stop", UNTIL_STOP, f, 300)))
        jpid = wait_for(lambda: int(open(f + ".pid").read()), 60)
        h = wait_for(lambda: (lambda h: h if h and h.get("pid") == jpid else None)(
            self.hold_of(d, "Rehearsal Run")), 60)
        run.kill()
        run.wait(30)
        time.sleep(1.0)
        self.t.add(1, "A v4 run's own process dies; its job lives on", bool(h) and alive(jpid),
                   "job pid %s, booking %s, job alive %s" % (jpid, h and h.get("id"), alive(jpid)))
        c3, o3 = self.claim("v3", "Rehearsal X", d, 1, 20, keeper.pid)
        c4, o4 = self.claim("v4", "Rehearsal Y", d, 1, 20, keeper.pid)
        if self.gate == "all":                  # Studio Lock 4's rules for Rehearsal Y: memory as measured (the
            if c4 == 0:                         # run's job counts at its booking while fresh), never the sum of
                self.release("v4", "Rehearsal Y", d, booking(o4))   # bookings; the readings here say it is free
            ok, why = self.within_budget(d)
            self.t.add(1, "...and its booking still counts for v3 (20 GB more is busy); v4 goes by measured memory",
                       c3 == 75 and c4 == 0 and ok and self.hold_of(d, "Rehearsal Run") is not None,
                       "v3 %s, v4 %s; %s; %s | %s" % (c3, c4, why, o3[-200:], o4[-200:]))
        else:
            ok, why = self.within_budget(d)
            self.t.add(1, "...and its booking still counts for both: 20 GB more is busy on v3 and on v4",
                       c3 == 75 and c4 == 75 and ok and self.hold_of(d, "Rehearsal Run") is not None,
                       "v3 %s, v4 %s; %s; %s | %s" % (c3, c4, why, o3[-200:], o4[-200:]))
        c3, o3 = self.claim("v3", "Rehearsal X", d, 1, 18, keeper.pid)
        self.t.add(1, "...while the 18 GB it left free still go to a v3 agent", c3 == 0, o3[-300:])
        self.release("v4", "Rehearsal X", d, booking(o3))
        write(f + ".stop", "")
        gone = wait_for(lambda: not alive(jpid), 30)
        for _ in range(30):                     # (Linux: an orphan counts as running until init reaps it)
            c3, o3 = self.claim("v3", "Rehearsal Z", d, 1, 45, keeper.pid)
            if c3 != 75:
                break
            time.sleep(1)
        if c3 == 75 and zombie(jpid):          # nobody here ever collects the orphan: not Studio Lock's to decide
            self.t.add(1, "When that job ends, its booking is cleared and the room is free again", "SKIP",
                       "on this computer an ended orphan is never collected (a container without an init), so "
                       "every Studio Lock still counts it as running")
            self.release("v4", "Rehearsal Run", d, h and h.get("id"))
        else:
            self.t.add(1, "When that job ends, its booking is cleared and the room is free again",
                       bool(gone) and c3 == 0 and self.hold_of(d, "Rehearsal Run") is None, o3[-300:])
        self.release("v3", "Rehearsal Z", d, booking(o3))
        ok, why = self.within_budget(d)
        left = [h for h in self.board(d).get("holds", []) if h.get("pid") != keeper.pid]
        self.t.add(1, "The board ends as it began (only the copied bookings)", ok and not left,
                   "%s; left: %s" % (why, [(h.get("owner"), h.get("job")) for h in left]))
        # The gate: a Studio Lock 4 agent outside B7 BASE gets the v3 rules (hard cores) on "BASE first", Studio
        # Lock 4's (soft cores) on "every chat"; B7 BASE gets Studio Lock 4's on both.
        cg, og = self.claim("v4", "Rehearsal Gate", d, 3, 1, keeper.pid)
        cb, ob = self.claim("v4", "B7 BASE", d, 3, 1, keeper.pid)
        hg = self.hold_of(d, "Rehearsal Gate") or {}
        hb = self.hold_of(d, "B7 BASE", "rehearsal B7 BASE") or {}
        want = (3, None) if self.gate == "base" else (0, 3)
        self.t.add(1, "The gate: another app's cores are %s, B7 BASE's are soft" % (
            "hard (the v3 rules)" if self.gate == "base" else "soft too (Studio Lock 4's rules)"),
                   cg == 0 and cb == 0 and (hg.get("cpu"), hg.get("soft_cpu")) == want and
                   (hb.get("cpu"), hb.get("soft_cpu")) == (0, 3), "%s | %s | %s %s" % (og[-150:], ob[-150:], hg, hb))
        self.release("v4", "Rehearsal Gate", d, booking(og))
        self.release("v4", "B7 BASE", d, booking(ob))
        self.no_traceback(1)
        if self.kit:                            # the budgets must agree with nothing pinned but the places
            e = self.env(d, "B7 BASE")
            for k in ("STUDIO_CORES", "STUDIO_MEM_GB", "STUDIO_LOCK_CORES", "STUDIO_LOCK_MEMORY_GB"):
                e.pop(k, None)
            p3 = subprocess.run([sys.executable, "-I", self.v3, "report"], capture_output=True, text=True, env=e,
                                cwd=d, timeout=120, stdin=subprocess.DEVNULL, errors="replace")
            p4 = subprocess.run([sys.executable, "-I", self.v4, "report"], capture_output=True, text=True,
                                env=dict(e, STUDIO_LOCK_V4_OWNERS="none"),   # v3's shares, as v3 counts them
                                cwd=d, timeout=120, stdin=subprocess.DEVNULL, errors="replace")
            try:
                b3 = json.loads(p3.stdout)["budget"]
                m4 = json.loads(p4.stdout)["machine"]
                same = b3["cores"] == m4["budget_cores"] and abs(b3["mem_gb"] - m4["budget_memory_gb"]) < 1.0
                note = "v3: %s cores, %s GB; v4: %s cores, %s GB" % (b3["cores"], b3["mem_gb"], m4["budget_cores"],
                                                                     m4["budget_memory_gb"])
            except (ValueError, KeyError, TypeError) as x:
                same, note = False, "%s: %s %s" % (x, p3.stdout[-200:], p4.stdout[-200:])
            self.info["budgets_on_this_computer"] = note
            self.t.add(1, "v3 and v4 see the same budget on this computer's real size", same, note)

    # ---------------------------------------------------------------- 2. restart on a changed file
    def phase2(self):
        print("2. A waiting run picks up a changed file", flush=True)
        d = self.phase_dir(2)
        self.config(d)
        keeper = self.placeholder()
        script = os.path.join(d, "studio_lock.py")
        shutil.copyfile(self.v4, script)
        # The waiter must wait on both gates. On "BASE first" it gets the v3 rules, so a v3 booking of nearly all the
        # memory holds it. On "every chat" it gets Studio Lock 4's rules, which go by measured memory (pinned free
        # here) and never by the sum of bookings: the phone, signed out by a v3 agent, holds it instead.
        dev = {"@res": "phone"} if self.gate == "all" else {}
        code, out = self.cli("v3", "Rehearsal Blocker", d, ("claim", dict(
            {"--job": "rehearsal Rehearsal Blocker", "--minutes": 30, "--pid": keeper.pid, "--cpu": 1,
             "--mem": 1 if dev else self.budget_mem - 1}, **dev), None))
        blocker = booking(out)
        words = self.run_words("waits its turn", 1, 4, [sys.executable, "-c", "print('JOB RAN')"], wait=3)
        waiter = self.popen("v4", "Rehearsal Waiter", d, (words[0], dict(words[1], **dev), words[2]), script=script)
        queued = wait_for(lambda: [q for q in self.board(d).get("queue", [])
                                   if (q.get("owner") or q.get("app")) == "Rehearsal Waiter"], 90)
        self.check_ports("a run waiting its turn")
        with open(script, encoding="utf-8", newline="") as f:
            text = f.read()
        m = re.search(r'__version__ = "([^"]+)"', text)
        new = m.group(1) + "+rehearsal"
        time.sleep(0.2)
        with open(script + ".new", "w", encoding="utf-8", newline="") as f:
            f.write(text.replace(m.group(0), '__version__ = "%s"' % new, 1))
        os.replace(script + ".new", script)
        restarted = wait_for(lambda: [r for r in read_rows(self.history_file(d)) if r.get("kind") == "restarted"], 60)
        self.release("v3", "Rehearsal Blocker", d, blocker, **({"res": "phone"} if dev else {}))
        try:
            waiter.wait(180)
        except subprocess.TimeoutExpired:
            pass
        out = self.output(waiter)
        claimed = [r.get("v") for r in read_rows(self.history_file(d)) if r.get("kind") == "claimed" and
                   (r.get("owner") or r.get("app")) == "Rehearsal Waiter"]
        self.t.add(2, "A run waiting its turn starts again on the changed file (Windows: the restart hand-back)",
                   bool(queued) and bool(restarted) and waiter.returncode == 0 and out.count("JOB RAN") == 1 and
                   claimed == [new], "exit %s, queued %s, restarted %s, claimed by %s: %s" % (
                       waiter.returncode, bool(queued), bool(restarted), claimed, out[-400:]), windows_only=True)
        self.no_traceback(2)

    # ---------------------------------------------------------------- 3. swap and revert
    def phase3(self):
        print("3. Swap v3 for v4, then revert with revert-check", flush=True)
        d = self.phase_dir(3)
        self.config(d)
        keeper = self.placeholder()
        shared = os.path.join(d, "BASE", "studio_lock.py")
        os.makedirs(os.path.dirname(shared))
        shutil.copyfile(self.v3, shared)
        via = dict(script=shared, launcher=self.kit)
        fa = os.path.join(d, "v3job")
        a_run = self.popen("v3", "Rehearsal Old Run", d, self.run_words(
            "v3 long job", 2, 2, self.job("until_stop", UNTIL_STOP, fa, 300)), **via)
        wait_for(lambda: self.hold_of(d, "Rehearsal Old Run"), 60)
        c1, o1 = self.claim("v3", "Rehearsal Old Claim", d, 2, 2, keeper.pid, **via)
        self.t.add(3, "Before the swap: v3 agents run and claim through the shared file", c1 == 0 and
                   self.hold_of(d, "Rehearsal Old Run") is not None, o1[-300:])
        replace_file(self.v4, shared)           # the swap
        c2, o2 = self.claim("v4", "Rehearsal New Claim", d, 2, 2, keeper.pid, **via)
        code, out = self.cli("v4", "Rehearsal New Claim", d, ("status", {"--json": True}, None), **via)
        try:
            running = sorted(j["owner"] for j in json.loads(out[out.index("{"):])["running"])
        except (ValueError, KeyError):
            running = out[-300:]
        self.t.add(3, "After the swap: new commands run v4 and see the v3 jobs still running",
                   c2 == 0 and "booked" in o2 and isinstance(running, list) and
                   {"Rehearsal Old Run", "Rehearsal Old Claim", "Rehearsal New Claim"} <= set(running),
                   "%s | %s" % (o2[-200:], running))
        c3, o3 = self.cli("v4", "B7 BASE", d, self.run_words("quick v4 job", 1, 1, [sys.executable, "-c", "pass"]),
                          script=shared)
        self.t.add(3, "A v4 run through the shared file works", c3 == 0, o3[-300:])
        write(fa + ".stop", "")
        a_run.wait(120)
        out = self.output(a_run)
        self.t.add(3, "The v3 run that started before the swap finishes and releases on v4's board",
                   a_run.returncode == 0 and self.hold_of(d, "Rehearsal Old Run") is None and
                   self.board(d).get("version") == 3, out[-300:])
        fd_ = os.path.join(d, "v4job")
        d_run = self.popen("v4", "Rehearsal New Run", d, self.run_words(
            "v4 long job", 2, 2, self.job("until_stop", UNTIL_STOP, fd_, 300)), **via)
        wait_for(lambda: self.hold_of(d, "Rehearsal New Run"), 60)
        self.check_ports("v4 jobs running through the shared file")
        code, out = self.raw(shared, d, "revert-check")
        self.t.add(3, "revert-check says nothing is left to do (exit 0)", code == 0, out[-500:])
        replace_file(self.v3, shared)           # the revert: one step
        c4, o4 = self.claim("v3", "Rehearsal After Revert", d, 2, 2, keeper.pid, **via)
        code, out = self.cli("v3", "Rehearsal After Revert", d, ("status", {}, None), **via)
        self.t.add(3, "After the revert: v3 claims through the shared file and sees the v4 run still going",
                   c4 == 0 and "Rehearsal New Run" in out, "%s | %s" % (o4[-200:], out[-300:]))
        write(fd_ + ".stop", "")
        d_run.wait(120)
        out = self.output(d_run)
        self.t.add(3, "The v4 run that started before the revert finishes on its own code and releases",
                   d_run.returncode == 0 and self.hold_of(d, "Rehearsal New Run") is None, out[-300:])
        for app, o in (("Rehearsal Old Claim", o1), ("Rehearsal New Claim", o2), ("Rehearsal After Revert", o4)):
            self.release("v3", app, d, booking(o), **via)
        b = self.board(d)
        c5, o5 = self.cli("v3", "B7 BASE", d, ("history", {}, None), **via)
        self.t.add(3, "v3 releases everything v4 booked, reads v4's history, and the board stays a v3 board",
                   not b.get("holds") and b.get("version") == 3 and c5 == 0 and
                   not os.path.exists(self.board_file(d) + ".lock"), "%s | %s" % (b.get("holds"), o5[-300:]))
        self.no_traceback(3)

    # ---------------------------------------------------------------- 4. break the glass
    def phase4(self):
        print("4. Break the glass on a real job tree, then restore", flush=True)
        d = self.phase_dir(4)
        self.config(d)
        outside = self.placeholder()
        c0, o0 = self.claim("v4", "Rehearsal Outside", d, 1, 1, outside.pid)
        tree_dir = os.path.join(d, "tree")
        os.makedirs(tree_dir)
        run = self.popen("v4", "B7 BASE", d, self.run_words("a job tree", 2, 2, self.job("tree", TREE, "j", 2,
                                                                                         tree_dir)))
        pids = wait_for(lambda: (lambda x: x if len(x) >= 5 else None)(
            [int(n[:-4]) for n in os.listdir(tree_dir) if n.endswith(".pid")]), 60) or []
        h = wait_for(lambda: (lambda h: h if h and h.get("job_pid") else None)(self.hold_of(d, "B7 BASE")), 60)
        f3 = os.path.join(d, "v3job")
        v3run = self.popen("v3", "Rehearsal Old Run", d, self.run_words(
            "v3 job", 1, 1, self.job("until_stop", UNTIL_STOP, f3, 300)))
        j3 = wait_for(lambda: int(open(f3 + ".pid").read()), 60)
        wait_for(lambda: self.hold_of(d, "Rehearsal Old Run"), 60)
        self.check_ports("a job tree running")
        self.t.add(4, "v4 started a real job tree (5 processes)", len(pids) == 5 and bool(h) and c0 == 0,
                   "%d processes, booking %s, %s" % (len(pids), bool(h), o0[-200:]))
        res, out = self.helper(d, "glass")
        gone = wait_for(lambda: not [p for p in pids if alive(p)], 30)
        run_ended = wait_for(lambda: run.poll() is not None, 30)
        self.t.add(4, "Break the glass stops every process of the v4 job tree", bool(res) and res.get("code") == 0 and
                   bool(gone) and bool(run_ended), "%s; still alive: %s" % (out[-300:], [p for p in pids if alive(p)]))
        v3gone = wait_for(lambda: not alive(j3), 30)
        self.t.add(4, "...and the job of a v3 run too", bool(v3gone), "v3 job %s still running" % j3)
        self.t.add(4, "...but never a process Studio Lock didn't start (a claimed one keeps running)",
                   alive(outside.pid), "the claimed process %s was stopped" % outside.pid)
        c4, o4 = self.claim("v4", "Rehearsal New", d, 1, 1, outside.pid)
        c3, o3 = self.claim("v3", "Rehearsal Old", d, 1, 1, outside.pid)
        self.t.add(4, "While the glass is broken, nothing new starts on v4 or on v3", c4 == 75 and c3 == 75,
                   "v4 %s: %s | v3 %s: %s" % (c4, o4[-200:], c3, o3[-200:]))
        res, out = self.helper(d, "restore")
        c4, o4 = self.claim("v4", "Rehearsal New", d, 1, 1, outside.pid)
        c3, o3 = self.claim("v3", "Rehearsal Old", d, 1, 1, outside.pid)
        self.t.add(4, "After restore, v4 and v3 agents book again", bool(res) and res.get("code") == 0 and c4 == 0
                   and c3 == 0, "%s | v4 %s: %s | v3 %s: %s" % (out[-200:], c4, o4[-200:], c3, o3[-200:]))
        for app, o in (("Rehearsal New", o4), ("Rehearsal Old", o3), ("Rehearsal Outside", o0)):
            self.release("v4", app, d, booking(o))
        for p in (v3run, run):
            try:
                p.wait(60)
            except subprocess.TimeoutExpired:
                pass
            self.output(p)
        self.no_traceback(4)

    # ---------------------------------------------------------------- 5 and 6. the memory guard, observe-only
    def grower(self, d, name):
        f = os.path.join(d, name)
        run = self.popen("v4", "B7 BASE", d, self.run_words("a growing job", 2, 4, self.job("grower", GROWER, f, 40),
                                                            minutes=20),
                         env={"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=40,total=64,gpu=0"})
        jpid = wait_for(lambda: int(open(f + ".pid").read()), 60)
        h = wait_for(lambda: (lambda h: h if h and h.get("job_pid") == jpid else None)(self.hold_of(d, "B7 BASE")),
                     60)
        return run, f, h

    def audit(self, d):
        """The audit rows beside the board and in Studio Lock 4's home, and in each one's private folder (the folder's
        name with "-private" added: where a Studio Lock 4 with the sandboxes' split keeps the audit log)."""
        rows = []
        for x in ([d] + ([self.home4(d)] if self.home4(d) != d else [])):
            x = x.rstrip("/\\")
            rows += read_rows(os.path.join(x, "audit.jsonl")) + read_rows(os.path.join(x + "-private", "audit.jsonl"))
        return rows

    def phase5(self):
        print("5. The memory guard pauses a real growing job and resumes it (about a minute)", flush=True)
        d = self.phase_dir(5)
        self.config(d)
        run, f, h = self.grower(d, "grow")
        if not h:
            self.t.add(5, "The memory guard pauses a growing job", False, "the job never started: " + self.output(run))
            return
        self.check_ports("the memory guard watching a job")
        res, out = self.helper(d, "guard", h["id"], f, "pause", timeout=300)
        res = res or {}
        self.t.add(5, "Memory critically short (pinned): the guard pauses the fastest-growing job, never stops it",
                   bool(res.get("paused")) and res.get("frozen") is True and res.get("alive_paused") is True,
                   json.dumps(res)[:400] + out[-300:])
        self.t.add(5, "Memory back to normal: the guard resumes it by itself", bool(res.get("resumed"))
                   and res.get("moving_again") is True, json.dumps(res)[:400])
        write(f + ".stop", "")
        run.wait(120)
        out = self.output(run)
        acts = [(r.get("action"), r.get("done")) for r in self.audit(d)]
        self.t.add(5, "The job finishes normally and the audit log has the pause and the resume",
                   run.returncode == 0 and ("pause", True) in acts and ("resume", True) in acts,
                   "exit %s, audit %s, %s" % (run.returncode, acts, out[-200:]))
        res, out = self.helper(d, "pinned", env={"STUDIO_LOCK_HOME": os.path.join(os.path.expanduser("~"),
                                                                                  ".studio-lock-rehearsal-never"),
                                                 "STUDIO_LOCK_BOARD": ""})
        self.t.add(5, "A pinned reading never counts outside a temporary folder", res == {"pinned": None},
                   out[-300:])
        self.no_traceback(5)

    def phase6(self):
        print("6. Observe-only writes down what it would do, and does none of it", flush=True)
        d = self.phase_dir(6)
        self.config(d)
        cp = os.path.join(self.home4(d), "config.json")
        self.cli("v4", "B7 BASE", d, ("status", {}, None))              # the kit block writes its config
        cfg = read_json(cp, {}) or {}
        cfg["observe"] = "on"                                            # an agent's line: it must not count
        write(cp, json.dumps(cfg))
        res0, out0 = self.helper(d, "observing")
        res, out = self.helper(d, "observe", "72h")
        self.t.add(6, "A config line can't turn observe-only on; `observe until 72h` at the person's terminal does",
                   res0 == {"observing": False, "until": None} and bool(res) and res.get("observing") is True and
                   bool(res.get("until")), "%s | %s" % (out0[-200:], out[-300:]))
        run, f, h = self.grower(d, "grow")
        if not h:
            self.t.add(6, "Observe-only: nothing is paused", False, "the job never started: " + self.output(run))
            return
        res, out = self.helper(d, "guard", h["id"], f, "observe", timeout=300)
        res = res or {}
        write(f + ".stop", "")
        run.wait(120)
        self.output(run)
        audit = self.audit(d)
        would = [r for r in audit if r.get("action") == "pause" and r.get("done") is False]
        done = [r for r in audit if r.get("action") == "pause" and r.get("done") is True]
        self.t.add(6, "Observe-only: memory critically short pauses nothing, the job runs on",
                   res.get("never_paused") is True and res.get("kept_moving") is True and not done and
                   run.returncode == 0, json.dumps(res)[:400] + out[-200:])
        self.t.add(6, "...and the audit log says what it would have done (done: false)", bool(would),
                   [(r.get("action"), r.get("done")) for r in audit])
        self.no_traceback(6)

    # ---------------------------------------------------------------- 7. the service
    @staticmethod
    def registered(plan_file):
        if IS_WIN:
            return subprocess.run([win_tool("schtasks"), "/Query", "/TN", "Studio Lock"], capture_output=True).returncode == 0
        return bool(plan_file) and os.path.exists(plan_file)

    def phase7(self):
        print("7. The background service installs nothing", flush=True)
        d = self.phase_dir(7)
        self.config(d)
        plan, out = self.helper(d, "plan")
        plan_file = (plan or {}).get("file") or ""
        before = self.registered(plan_file)
        c1, o1 = self.raw(self.v4, d, "service", "status")
        c2, o2 = self.raw(self.v4, d, "service", "install", "--dry-run")
        self.t.add(7, "`service status` and `service install --dry-run` write and register nothing",
                   bool(plan) and c1 == 0 and c2 == 0 and "would write" in o2 and self.registered(plan_file) == before
                   and (before or not os.path.exists(plan_file)), (out + o1 + o2)[-500:])
        log = open(os.path.join(d, "service.log"), "w+", encoding="utf-8", errors="replace")
        svc = subprocess.Popen([sys.executable] + (["-I"] if self.kit else []) +
                               [self.v4, "service", "run", "--seconds", "8"], stdout=log, stderr=subprocess.STDOUT,
                               env=self.env(d), cwd=d, stdin=subprocess.DEVNULL)
        svc.log = log
        self.procs.append(svc)
        wait_for(lambda: os.path.exists(os.path.join(self.home4(d), "service.json")), 30)
        self.check_ports("the service loop running")
        try:
            svc.wait(90)
        except subprocess.TimeoutExpired:
            pass
        text = self.output(svc)
        after = self.registered(plan_file)
        self.t.add(7, "The service loop runs in a terminal and ends by itself, with nothing registered",
                   svc.returncode == 0 and after == before and (before or not os.path.exists(plan_file)),
                   "exit %s, registered before %s, after %s: %s" % (svc.returncode, before, after, text[-300:]))
        if before:
            self.t.add(7, "A Studio Lock service was already registered here before the rehearsal (left alone)",
                       "NOTE", "`studio_lock service status` in your own terminal says more")
        code, out = self.raw(self.v4, d, "revert-check")
        self.t.add(7, "revert-check in the rehearsal's home: nothing to do", code == 0, out[-300:])
        # Only the person loosens the mode, and only from a real console (an agent, a pipe, Git Bash's mintty,
        # Task Scheduler: exit 1). v3 still loosens its own file freely, but v4 keeps the stricter of the two.
        word = "owner" if self.kit else "mode"
        c1, o1 = self.raw(self.v4, d, word, "using")
        c2, o2 = self.raw(self.v4, d, word, "normal")
        c3, o3 = self.raw(self.v3, d, word, "normal")
        c4, o4 = self.raw(self.v4, d, "status")
        self.t.add(7, "`%s normal` without a real console is refused by v4 (exit 1)" % word,
                   c1 == 0 and c2 == 1, "%s | %s" % (o1[-150:], o2[-200:]))
        if self.kit:                            # the kit's v3 writes only the kit's file; v4 keeps the stricter
            self.t.add(7, "The kit's v3 still loosens its own file, but that doesn't loosen v4",
                       c3 == 0 and "mode: using" in o4, "%s | %s" % (o3[-150:], o4[:300]))
        else:                                   # Studio Lock 3.0.0 shares mode.json: all must move together
            self.t.add(7, "Studio Lock 3.0.0 shares v4's mode file and still loosens it freely", "NOTE",
                       "so every agent moves to v4 together: %s | %s" % (o3[-150:], o4[:200]))
        res, out = self.helper(d, "main", "mode", "normal")
        c5, o5 = self.raw(self.v4, d, "status")
        self.t.add(7, "...and the person, at a console, loosens it", bool(res) and res.get("code") == 0 and
                   "mode: normal" in o5, "%s | %s" % (out[-200:], o5[:300]))
        self.no_traceback(7)

    # ---------------------------------------------------------------- the end
    def finish(self):
        left = set(self.ours())
        for p in self.procs:
            if p.poll() is None:
                left.add(p.pid)
        stray = sorted(p for p in left if p not in self.keepers)
        if not self.port_checks:
            self.t.add(8, "No Studio Lock process or job listens on a network port", "SKIP",
                       "no part that looks was run (parts 2 to 5 and 7 look)")
        elif self.port_unknown:
            self.t.add(8, "No Studio Lock process or job listens on a network port", "SKIP",
                       "this computer's port list couldn't be read")
        else:
            self.t.add(8, "No Studio Lock process or job listens on a network port (%d looks)" % self.port_checks,
                       not self.ports and self.port_checks > 0, self.ports)
        for p in left:
            kill_tree(p)
        for p in self.procs:
            try:
                p.wait(10)
            except subprocess.TimeoutExpired:
                pass
            if getattr(p, "log", None):
                p.log.close()
        after = wait_for(lambda: not [p for p in left if alive(p)], 20)
        self.t.add(9, "Nothing the rehearsal started was left running, and it stopped its own placeholders",
                   not stray and bool(after) or not left, "left running at the end: %s; still alive: %s" % (
                       stray, [p for p in left if alive(p)]))


# ---------------------------------------------------------------- helpers (each in its own process)

def helper(argv):
    ap = argparse.ArgumentParser()
    ap.add_argument("--_helper")
    ap.add_argument("--v4")
    ap.add_argument("rest", nargs="*")
    a = ap.parse_args(argv)
    for k in [k for k, v in os.environ.items() if k.startswith("STUDIO_LOCK") and v == ""]:
        os.environ.pop(k)                       # an emptied variable means "not set"
    spec = importlib.util.spec_from_file_location("studio_lock_rehearsal", a.v4)
    sl = importlib.util.module_from_spec(spec)
    sys.modules[spec.name] = sl
    spec.loader.exec_module(sl)
    sl.person_confirms = lambda what, **k: (True, None)   # the rehearsal stands in for the person, in its folder only
    w = a._helper
    if w == "glass":
        print(json.dumps({"code": sl.break_glass()}))
    elif w == "restore":
        print(json.dumps({"code": sl.restore()}))
    elif w == "observing":
        print(json.dumps({"observing": sl.observing(), "until": sl.observe_until()}))
    elif w == "observe":
        code = sl.setting_command("observe", "until", sl.parse_until(a.rest[0]))
        print(json.dumps({"code": code, "observing": sl.observing(), "until": sl.observe_until()}))
    elif w == "pinned":
        print(json.dumps({"pinned": sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE")}))
    elif w == "plan":
        p = sl.service_plan(sl.path("service-env.json"))
        print(json.dumps({"file": p["file"], "where": p["where"]}))
    elif w == "guard":
        print(json.dumps(guard_helper(sl, *a.rest)))
    elif w == "main":                           # a Studio Lock command typed by the person at a real console
        code = sl.main(a.rest)
        print(json.dumps({"code": code}))
    return 0


def guard_helper(sl, hold, counter, mode):
    """Drive the memory guard with pinned readings (critical, then normal) and watch the job's counter."""
    def value():
        for _ in range(50):
            try:
                with open(counter) as f:
                    return f.read()
            except OSError:
                time.sleep(0.02)
        return None

    def moving():
        a = value()
        time.sleep(1.0)
        return value() != a

    out = {"mode": mode}
    os.environ["STUDIO_LOCK_FAKE_LIVE"] = "cpu=10,avail=1,total=64,gpu=0"
    end = time.time() + (25 if mode == "observe" else 90)
    while time.time() < end:
        sl.guard_tick(force=True)
        if sl.paused_item(hold):
            break
        time.sleep(0.4)
    x = sl.paused_item(hold)
    if mode == "observe":
        out.update(never_paused=x is None, kept_moving=moving())
        return out
    out["paused"] = bool(x)
    if not x:
        out["guard"] = sl._read_json(sl.person_path("guard.json"), {})
        return out
    out.update(why=x.get("why"), frozen=not moving())
    pid = next((h.get("job_pid") for h in sl.load_board().get("holds") or [] if h.get("id") == hold), None)
    out["alive_paused"] = bool(pid) and sl.pid_alive(pid)
    os.environ["STUDIO_LOCK_FAKE_LIVE"] = "cpu=10,avail=40,total=64,gpu=0"
    end = time.time() + 150
    while time.time() < end:
        sl.guard_tick(force=True)
        if not sl.paused_item(hold):
            break
        time.sleep(0.5)
    out["resumed"] = sl.paused_item(hold) is None
    out["moving_again"] = moving()
    return out


# ---------------------------------------------------------------- main

def main(argv=None):
    for stream in (sys.stdout, sys.stderr):    # a folder name the console's code page can't show never crashes it
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):
            pass
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["--_helper"]:
        return helper(argv)
    ap = argparse.ArgumentParser(description="Rehearse the Studio Lock 4 rollout in a temporary folder.")
    ap.add_argument("--v3", help="the Studio Lock 3 file (default: the live kit file, else 3.0.0 from git)")
    ap.add_argument("--v4", help="the Studio Lock 4 file (default: this repository's studio_lock.py)")
    ap.add_argument("--board", help="a board to copy (default: the live kit board, if any)")
    ap.add_argument("--history", help="a history to copy (default: the live kit history, if any)")
    ap.add_argument("--no-board", action="store_true", help="don't copy any board or history")
    ap.add_argument("--scratch", help="make the rehearsal's folder in this existing folder (default: the system's "
                    "temporary folder); only that new folder is ever written or removed")
    ap.add_argument("--only", help="only these parts, for example 1,3")
    ap.add_argument("--gate", choices=["base", "all", "both"], default="both",
                    help="rehearse the BASE first file, the every chat file, or both one after the other (default)")
    ap.add_argument("--clean", action="store_true", help="remove the rehearsal's folder at the end")
    a = ap.parse_args(argv)
    if a.scratch and not os.path.isdir(a.scratch):
        raise SystemExit("rehearsal: the scratch folder %s doesn't exist" % a.scratch)
    top = os.path.realpath(tempfile.mkdtemp(prefix="studio-lock-rehearsal-", dir=a.scratch or None))
    t0 = time.time()
    only = set((a.only or "1,2,3,4,5,6,7").split(","))
    gates = {"base": ["base"], "all": ["all"], "both": ["base", "all"]}[a.gate]
    runs = []
    for gate in gates:
        r = Rehearsal(a, gate, top)
        runs.append(r)
        print("\n=== %s ===" % r.t.label, flush=True)
        try:
            r.setup()
            for n in "1234567":
                if n in only:
                    try:
                        getattr(r, "phase" + n)()
                    except Exception as e:          # one part's trouble is a failure, never a stop
                        import traceback
                        r.t.add(int(n), "Part %s ran to the end" % n, False, "%s: %s %s" % (
                            type(e).__name__, e, traceback.format_exc()[-800:]))
        finally:
            r.finish()
    rows = [x for r in runs for x in r.t.rows]
    table = Table()
    table.rows = rows
    table.show()
    bad = table.failed()
    result = {"ok": not bad, "seconds": round(time.time() - t0), "folder": top, "gates": gates,
              "info": {r.gate: r.info for r in runs}, "rows": rows, "ports": {r.gate: r.ports for r in runs}}
    rp = os.path.join(top, "result.json")
    with open(rp, "w", encoding="utf-8") as f:
        json.dump(result, f, indent=1)
    print("\n%s: %d checks, %d failed, %d s. Result: %s" % ("PASSED" if not bad else "FAILED", len(rows),
                                                            len(bad), result["seconds"], rp))
    if a.clean:
        shutil.rmtree(top, ignore_errors=True)
    return 1 if bad else 0

if __name__ == "__main__":
    sys.exit(main())
