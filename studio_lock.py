#!/usr/bin/env python3
"""Studio Lock 3: share one computer between many AI agents without slowing it to a crawl.

Several agents (or people, or scripts) working on one machine share two kinds of things:
  - The machine itself: processor cores, memory and the graphics card. Studio Lock 3 treats these as budgets. Each job
    books only its share and starts when its share fits, so light jobs from different agents run side by side, and a
    share is always kept free for the person using the computer.
  - Things only one job can use at a time: a phone plugged in for testing, a heavy app, a local AI server. Each of those
    gets a sign-out slip, as in Studio Lock 1 and 2.

It never blocks unless asked: a busy answer comes back at once (exit code 75) with who is in the way and until about
when, so the agent can do other work. It measures what each job really used and learns from it. It keeps a history of
every job and wait, and it shows all of it on a live page on this computer (`dashboard`).

One file, standard library only, Python 3.8 or newer, Windows, macOS and Linux. Apache License 2.0, copyright B7 Collective LLC. Full guide: README.md.

  python studio_lock.py status [--json]
  python studio_lock.py run [RESOURCE ...] --owner NAME --job TEXT --minutes N [--type T] [--cpu N --mem GB --gpu] -- CMD
  python studio_lock.py claim [RESOURCE ...] --owner NAME --job TEXT --minutes N --pid PID [--type T ...]
  python studio_lock.py release --owner NAME [--hold ID | --all]
  python studio_lock.py dashboard [--port 8765] [--open]       the live page, on this computer only
  python studio_lock.py mode using|paused|normal [--hours H]   the person at the computer comes first
  python studio_lock.py report                                 the status as JSON, for any other dashboard
  python studio_lock.py history [--days 14]   |   selftest   |   detect [--write]   |   add NAME   |   remove NAME
  python studio_lock.py down RESOURCE --why TEXT   |   up RESOURCE   |   reset-board   |   init
"""
import argparse
import datetime
import json
import math
import os
import re
import secrets
import shutil
import socket
import subprocess
import sys
import threading
import time
import uuid

__version__ = "3.0.0"

BUSY = 75                     # EX_TEMPFAIL: busy now, try again later
MAX_WAIT_MINUTES = 60         # --wait never waits longer than this in one call
MAX_HOLD_MINUTES = 240        # a job books at most this long; split longer jobs
WAIT_STEP_SECONDS = 60
BUSY_CPU = 85                 # percent: no new job above this (light jobs aside)
LIGHT = (2, 4)                # a light job: at most 2 cores and 4 GB, no graphics
FAIR_AFTER_MINUTES = 30       # a job that has waited this long keeps its place
QUEUE_FORGET_MINUTES = 75     # a waiting job that hasn't asked again for this long has left the queue
IS_WIN = os.name == "nt"

# What a job books when it doesn't say: (cores, memory GB, graphics). After 3 runs, its measured cost is used instead.
TYPES = {
    "build":   (6, 8, False),   # compiling, exporting, packaging
    "test":    (4, 6, False),   # test suites, checks, benchmark runs
    "capture": (2, 4, False),   # screenshots and screen recordings
    "render":  (8, 12, True),   # 3D renders, bakes, video exports
    "ai":      (2, 24, True),   # local AI models: images, audio, video, language models
    "install": (1, 1, False),   # putting a build on a device, device setup
    "other":   (4, 6, False),   # anything else: say what in --job
}

DEFAULTS = {
    "auto_detect": True,       # add newly found tools and devices to the config
    "machine": {},             # optional: {"cores": N, "memory_gb": N, "keep_cores": N, "keep_memory_gb": N}
    "resources": {},           # name -> {"note", "processes": [words], "gpu": bool, "adb_serial", "ios_udid"}
}

# Common tools that should run one job at a time. "gpu": True means a job that names it also takes the graphics slot.
CATALOG = [
    {"name": "comfyui", "note": "ComfyUI image and video workflows.", "gpu": True,
     "processes": ["comfyui"], "commands": ["comfy"], "folders": ["~/ComfyUI", "~/comfyui"]},
    {"name": "ollama", "note": "Ollama local language models.", "gpu": True, "processes": ["ollama"],
     "commands": ["ollama"]},
    {"name": "lm-studio", "note": "LM Studio local language models.", "gpu": True,
     "processes": ["lm studio", "lmstudio", "lms server"], "commands": ["lms"]},
    {"name": "llama-cpp", "note": "llama.cpp server.", "gpu": True, "processes": ["llama-server"],
     "commands": ["llama-server"]},
    {"name": "sd-webui", "note": "Stable Diffusion web UI (Automatic1111, Forge).", "gpu": True,
     "processes": ["stable-diffusion-webui", "stable-diffusion-webui-forge"],
     "folders": ["~/stable-diffusion-webui", "~/stable-diffusion-webui-forge"]},
    {"name": "invokeai", "note": "InvokeAI.", "gpu": True, "processes": ["invokeai"], "commands": ["invokeai-web"]},
    {"name": "blender", "note": "Blender renders and bakes.", "gpu": True, "processes": ["blender"],
     "commands": ["blender"]},
    {"name": "davinci-resolve", "note": "DaVinci Resolve renders.", "gpu": True,
     "processes": ["resolve.exe", "davinci resolve", "/resolve/bin/resolve"]},
    {"name": "godot", "note": "Godot exports and headless runs.", "processes": ["godot"], "commands": ["godot"]},
    {"name": "unity", "note": "Unity editor builds.", "processes": ["unity.exe", "/unity "]},
    {"name": "unreal", "note": "Unreal Editor builds.", "processes": ["unrealeditor"]},
]
NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


# ---------------------------------------------------------------- places and small helpers

def home_dir():
    return os.path.abspath(os.path.expanduser(os.environ.get("STUDIO_LOCK_HOME", "~/.studio-lock")))


def path(name):
    return os.path.join(home_dir(), name)


def config_path(explicit=None):
    return explicit or os.environ.get("STUDIO_LOCK_CONFIG") or path("config.json")


def now():
    return datetime.datetime.now().astimezone()


def iso(t=None):
    return (t or now()).isoformat(timespec="seconds")


def parse_time(s):
    try:
        if isinstance(s, str) and s.endswith("Z"):
            s = s[:-1] + "+00:00"
        t = datetime.datetime.fromisoformat(s)
        return t if t.tzinfo else t.astimezone()
    except (TypeError, ValueError):
        return None


def minutes_since(s):
    t = parse_time(s)
    return (now() - t).total_seconds() / 60 if t else None


def check_name(name):
    if not NAME_OK.match(name):
        sys.exit("studio_lock: %r is not a valid resource name (letters, numbers, dot, dash, underscore)" % name)
    return name


def _finite(text):
    """A number argparse can trust: no NaN or infinity, which would never compare as a past deadline."""
    try:
        v = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError("%r is not a number" % text)
    if not math.isfinite(v):
        raise argparse.ArgumentTypeError("%r is not a finite number" % text)
    return v


def positive_number(text):
    v = _finite(text)
    if v <= 0:
        raise argparse.ArgumentTypeError("must be greater than 0, got %r" % text)
    return v


def non_negative_number(text):
    v = _finite(text)
    if v < 0:
        raise argparse.ArgumentTypeError("must be 0 or more, got %r" % text)
    return v


def whole_number(low, high=None):
    """argparse type for a whole number in [low, high]. The error names the option, so the user can fix it."""
    def parse(text):
        try:
            v = int(text)
        except ValueError:
            raise argparse.ArgumentTypeError("%r is not a whole number" % text)
        if v < low or (high is not None and v > high):
            limit = "%d or more" % low if high is None else "%d to %d" % (low, high)
            raise argparse.ArgumentTypeError("must be a whole number from %s, got %r" % (limit, text))
        return v
    return parse


def place(tmp, dest):
    """Move tmp onto dest only if dest doesn't exist yet: if two agents try at the same moment, exactly one wins."""
    if IS_WIN:
        os.rename(tmp, dest)  # raises FileExistsError if dest exists
        return
    try:
        os.link(tmp, dest)    # raises FileExistsError if dest exists
        os.remove(tmp)
    except FileExistsError:
        raise
    except OSError:           # a file system without hard links
        with open(tmp, encoding="utf-8") as f:
            data = f.read()
        fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.remove(tmp)


def replace_retry(tmp, dest):
    """os.replace, retried briefly: on Windows it fails while another program has the file open for a moment."""
    for attempt in range(20):
        try:
            os.replace(tmp, dest)
            return
        except PermissionError:
            if attempt == 19:
                raise
            time.sleep(0.05)


def write_json(dest, data):
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = dest + ".tmp.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=1)
    replace_retry(tmp, dest)


def log_event(kind, **row):
    """One line in the shared history. Logging never breaks the lock."""
    row = dict({"time": iso(), "kind": kind, "host": socket.gethostname(), "v": __version__}, **row)
    try:
        os.makedirs(home_dir(), exist_ok=True)
        with open(path("history.jsonl"), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def read_history(days=None, tail_bytes=8_000_000):
    rows, since = [], (now() - datetime.timedelta(days=days)) if days else None
    try:
        with open(path("history.jsonl"), "rb") as f:
            f.seek(0, 2)
            size = f.tell()
            f.seek(max(0, size - tail_bytes))
            if size > tail_bytes:
                f.readline()
            for line in f:
                try:
                    r = json.loads(line.decode("utf-8"))
                except ValueError:
                    continue
                t = parse_time(r.get("time"))
                if since is None or (t and t >= since):
                    rows.append(r)
    except OSError:
        pass
    return rows


# ---------------------------------------------------------------- config and detection (from Studio Lock 1)

def check_config(data, p):
    """A config that isn't shaped like one is named here, before a command reads a key off it and dies in a trace."""
    if not isinstance(data, dict):
        sys.exit("studio_lock: %s must hold one JSON object, not a JSON %s" % (p, type(data).__name__))
    if "machine" in data and not isinstance(data["machine"], dict):
        sys.exit("studio_lock: %s: machine must be an object" % p)
    res = data.get("resources", {})
    if not isinstance(res, dict):
        sys.exit("studio_lock: %s: resources must be an object of entries" % p)
    for name, entry in res.items():
        if not isinstance(entry, dict):
            sys.exit("studio_lock: %s: resources.%s must be an object" % (p, name))
    return data


def raw_config(p):
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"auto_detect": True, "resources": {}}
    except ValueError as e:
        sys.exit("studio_lock: %s is not valid JSON (%s)" % (p, e))
    return check_config(data, p)


def load_config(p):
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg.update(raw_config(p))
    return cfg


def list_processes():
    """[(pid, parent pid, name and command line)], or [] if the list can't be read."""
    try:
        if IS_WIN:
            ps = ("Get-CimInstance Win32_Process | ForEach-Object "
                  "{ \"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name) $($_.CommandLine)\" }")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=20).stdout
            rows = [line.split("\t", 2) for line in out.splitlines()]
        else:
            out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="], capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=20).stdout
            rows = [line.strip().split(None, 2) for line in out.splitlines()]
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [(int(r[0]), int(r[1]), r[2]) for r in rows
            if len(r) == 3 and r[0].strip().isdigit() and r[1].strip().isdigit()]


def untracked_users(words, skip_pids=()):
    """Running processes that match these words and that no booking accounts for."""
    if not words:
        return []
    procs = list_processes()
    skip = {os.getpid(), os.getppid()} | {int(p) for p in skip_pids if p}
    grew = True
    while grew:
        grew = False
        for pid, ppid, _ in procs:
            if ppid in skip and pid not in skip:
                skip.add(pid)
                grew = True
    found = []
    for pid, _, text in procs:
        low = text.lower()
        if pid not in skip and "studio_lock" not in low and any(w.lower() in low for w in words):
            found.append("%d %s" % (pid, text.split()[0] if text.split() else "?"))
    return found


def adb_devices():
    if not shutil.which("adb"):
        return []
    try:
        out = subprocess.run(["adb", "devices", "-l"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_adb(out)


def parse_adb(out):
    found = []
    for line in out.splitlines()[1:]:
        parts = line.split()
        if len(parts) >= 2 and parts[1] == "device":
            model = next((p.split(":", 1)[1] for p in parts[2:] if p.startswith("model:")), "")
            found.append((parts[0], model))
    return found


def ios_devices():
    if not shutil.which("idevice_id"):
        return []
    try:
        out = subprocess.run(["idevice_id", "-l"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def slug(text):
    return re.sub(r"[^A-Za-z0-9]+", "-", text.lower()).strip("-")[:40] or "device"


def detect():
    procs = " ".join(p[2].lower() for p in list_processes())
    found = {}
    for t in CATALOG:
        hit = any(shutil.which(c) for c in t.get("commands", []))
        hit = hit or any(w.lower() in procs for w in t.get("processes", []))
        hit = hit or any(os.path.isdir(os.path.expanduser(d)) for d in t.get("folders", []))
        if hit:
            found[t["name"]] = {"note": t["note"], "processes": list(t["processes"]), "auto": True}
            if t.get("gpu"):
                found[t["name"]]["gpu"] = True
    for serial, model in adb_devices():
        found["phone-" + slug(model or serial)] = {"note": "Android device over adb (%s)." % (model or serial),
                                                   "adb_serial": serial, "auto": True}
    for udid in ios_devices():
        found["ios-" + slug(udid[-8:])] = {"note": "iPhone or iPad (%s)." % udid, "ios_udid": udid, "auto": True}
    return found


def merge_detected(p, quiet=False):
    """Add newly found tools and devices. Never removes anything and never changes an entry you wrote yourself."""
    data = raw_config(p)
    res = data.setdefault("resources", {})
    added, grown = [], []
    for name, entry in detect().items():
        mine = res.get(name)
        if mine is None:
            res[name] = entry
            added.append(name)
        elif mine.get("auto") and entry.get("processes"):
            new = sorted(set(mine.get("processes", [])) | set(entry["processes"]))
            if new != sorted(mine.get("processes", [])):
                mine["processes"] = new
                grown.append(name)
    if added or grown:
        write_json(p, data)
    if not quiet:
        for n in added:
            print("studio_lock: added %s (%s)" % (n, res[n].get("note", "")))
        for n in grown:
            print("studio_lock: updated %s" % n)
    return added, grown


def device_connected(entry):
    if entry.get("adb_serial"):
        return None if not shutil.which("adb") else any(s == entry["adb_serial"] for s, _ in adb_devices())
    if entry.get("ios_udid"):
        return None if not shutil.which("idevice_id") else entry["ios_udid"] in ios_devices()
    return None


# ---------------------------------------------------------------- the machine: size and load right now

def _mem():
    """(total GB, available GB) or (None, None)."""
    try:
        if IS_WIN:
            import ctypes
            from ctypes import wintypes

            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
                    (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                                      "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                                      "ullAvailExtendedVirtual")]
            m = MEMORYSTATUSEX()
            m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            if not ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)):
                return None, None
            return m.ullTotalPhys / 2 ** 30, m.ullAvailPhys / 2 ** 30
        if sys.platform == "darwin":
            total = int(subprocess.run(["sysctl", "-n", "hw.memsize"], capture_output=True, text=True,
                                       timeout=5).stdout.strip()) / 2 ** 30
            vm = subprocess.run(["vm_stat"], capture_output=True, text=True, timeout=5).stdout
            page = int(re.search(r"page size of (\d+)", vm).group(1))
            pages = sum(int(re.search(r"%s:\s+(\d+)" % k, vm).group(1)) for k in
                        ("Pages free", "Pages inactive", "Pages speculative"))
            return total, pages * page / 2 ** 30
        vals = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                vals[k] = int(v.split()[0]) / 2 ** 20
        return vals.get("MemTotal"), vals.get("MemAvailable")
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None, None


def _cpu_times():
    try:
        if IS_WIN:
            import ctypes
            idle, kern, user = ctypes.c_ulonglong(), ctypes.c_ulonglong(), ctypes.c_ulonglong()
            if not ctypes.windll.kernel32.GetSystemTimes(ctypes.byref(idle), ctypes.byref(kern), ctypes.byref(user)):
                return None
            return idle.value, kern.value + user.value  # kernel time includes idle time
        with open("/proc/stat") as f:
            parts = [int(x) for x in f.readline().split()[1:]]
        return parts[3] + (parts[4] if len(parts) > 4 else 0), sum(parts)
    except (OSError, ValueError, AttributeError, IndexError):
        return None


def cpu_percent(sample_seconds=1.0):
    a = _cpu_times()
    if a is None:
        if sys.platform == "darwin":
            try:
                load = os.getloadavg()[0]
                return round(min(100.0, 100.0 * load / (os.cpu_count() or 1)), 1)
            except OSError:
                return None
        return None
    time.sleep(sample_seconds)
    b = _cpu_times()
    if not b or b[1] <= a[1]:
        return None
    return round(100.0 * (1 - (b[0] - a[0]) / (b[1] - a[1])), 1)


def gpu_percent():
    """Graphics load in percent, or None: Windows' own counters (any vendor), else nvidia-smi where it exists."""
    try:
        if IS_WIN:
            out = subprocess.run(["typeperf", r"\GPU Engine(*engtype_3D)\Utilization Percentage", "-sc", "2"],
                                 capture_output=True, text=True, timeout=8).stdout.splitlines()
            rows = [line for line in out if line.startswith('"') and not line.startswith('"(PDH')]
            vals = [float(v.strip('"')) for v in rows[-1].split(",")[1:] if re.match(r'^"?[\d.]+"?$', v)]
            return round(min(100.0, sum(vals)), 1) if vals else 0.0
        if shutil.which("nvidia-smi"):
            out = subprocess.run(["nvidia-smi", "--query-gpu=utilization.gpu", "--format=csv,noheader,nounits"],
                                 capture_output=True, text=True, timeout=8).stdout.split()
            return float(out[0]) if out else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        pass
    return None


def live(with_gpu=False):
    fake = os.environ.get("STUDIO_LOCK_FAKE_LIVE")  # tests: "cpu=10,avail=40,gpu=0"
    if fake:
        d = dict(p.split("=") for p in fake.split(","))
        return {"cpu": float(d["cpu"]), "avail_gb": float(d["avail"]), "gpu": float(d.get("gpu", 0))}
    avail = _mem()[1]
    return {"cpu": cpu_percent(), "avail_gb": round(avail, 1) if avail else None,
            "gpu": gpu_percent() if with_gpu else None}


def machine(cfg):
    m = cfg.get("machine") or {}
    cores = int(os.environ.get("STUDIO_LOCK_CORES") or m.get("cores") or os.cpu_count() or 2)
    mem = float(os.environ.get("STUDIO_LOCK_MEMORY_GB") or m.get("memory_gb") or _mem()[0] or 8)
    keep_c = int(m.get("keep_cores", max(1, round(cores * 0.25))))
    keep_m = float(m.get("keep_memory_gb", max(4.0, round(mem * 0.25))))
    return {"cores": cores, "memory_gb": round(mem, 1), "keep_cores": keep_c, "keep_memory_gb": keep_m,
            "budget_cores": max(1, cores - keep_c), "budget_memory_gb": max(1.0, round(mem - keep_m, 1))}


# ---------------------------------------------------------------- processes

def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WIN:
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        k.OpenProcess.restype = wintypes.HANDLE
        k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        k.GetExitCodeProcess.restype = wintypes.BOOL
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # access denied: it exists, it belongs to someone else
        code = wintypes.DWORD()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True


def pid_start(pid):
    """When the process started (a number), so a reused process id is never taken for the old process."""
    try:
        pid = int(pid)
        if IS_WIN:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
            k.OpenProcess.restype = wintypes.HANDLE
            k.GetProcessTimes.argtypes = [wintypes.HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return None
            t = [ctypes.c_ulonglong() for _ in range(4)]
            ok = k.GetProcessTimes(h, *[ctypes.byref(x) for x in t])
            k.CloseHandle(h)
            return t[0].value if ok else None
        with open("/proc/%d/stat" % pid) as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError, AttributeError, TypeError):
        return None


# ---------------------------------------------------------------- the board: every booking, behind one short lock

class BoardError(Exception):
    """The board can't be used right now. Callers answer busy (75), never an empty board."""
    def __init__(self, msg, kind="locked"):
        super().__init__(msg)
        self.kind = kind  # "locked", "unreadable" (open elsewhere for a moment) or "corrupt"


class BoardLock:
    """A short lock on the board. It appears with its holder's pid and a token already in it, it is broken only when
    its holder's process is gone (or after 10 minutes), and a holder only ever removes a lock holding its own token."""
    def __init__(self):
        self.path = path("board.json.lock")
        self.token = "%d %s" % (os.getpid(), uuid.uuid4().hex)

    @staticmethod
    def _read(p):
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
        except OSError:
            return None

    def _take_aside(self, expect):
        aside = self.path + ".aside.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
        try:
            os.rename(self.path, aside)
        except OSError:
            return False
        if self._read(aside) == expect:
            try:
                os.remove(aside)
            except OSError:
                pass
            return True
        try:
            place(aside, self.path)
        except OSError:
            pass
        return False

    def __enter__(self):
        try:
            os.makedirs(home_dir(), exist_ok=True)
        except OSError as e:
            raise BoardError("the Studio Lock folder can't be made: %s" % e)
        deadline = time.time() + 30
        while True:
            tmp = self.path + ".new.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(self.token)
                place(tmp, self.path)
                return self
            except FileExistsError:
                try:
                    os.remove(tmp)
                except OSError:
                    pass
                held = self._read(self.path)
                try:
                    age = time.time() - os.path.getmtime(self.path)
                except OSError:
                    age = 0
                pid = held.split()[0] if held and held.split() else None
                if pid is None and age < 5:
                    pass
                elif held is not None and (not pid_alive(pid) or age > 600) and self._take_aside(held):
                    continue
            except OSError:
                pass
            if time.time() > deadline:
                raise BoardError("the board stayed locked for 30 seconds")
            time.sleep(0.05)

    def __exit__(self, *exc):
        if self._read(self.path) == self.token:
            self._take_aside(self.token)


def load_board():
    """A missing board is empty. A board that can't be read is retried briefly, then refused, never wiped."""
    for attempt in range(10):
        try:
            with open(path("board.json"), encoding="utf-8") as f:
                b = json.load(f)
        except FileNotFoundError:
            return {"version": 3, "holds": [], "queue": [], "down": {}}
        except (OSError, ValueError) as e:
            if attempt == 9:
                raise BoardError("the board can't be read (%s)" % type(e).__name__,
                                 "corrupt" if isinstance(e, ValueError) else "unreadable")
            time.sleep(0.1)
            continue
        if not isinstance(b, dict) or b.get("version") != 3:
            raise BoardError("the board is not a Studio Lock 3 board", "corrupt")
        for k, kind in (("holds", list), ("queue", list), ("down", dict)):
            v = b.setdefault(k, kind())
            items = v if kind is list else (v.values() if isinstance(v, dict) else [])
            if not isinstance(v, kind) or any(not isinstance(x, dict) for x in items):
                raise BoardError("the board's %s is not a %s of objects" % (k, kind.__name__), "corrupt")
        return b


def save_board(b):
    write_json(path("board.json"), b)


def hold_stale(h):
    """Only a booking whose process is gone is removed. A long job keeps its booking and shows as late."""
    if h.get("host") not in (None, socket.gethostname()):
        return None
    if not pid_alive(h.get("pid")):
        return "its process %s is no longer running" % h.get("pid")
    started = pid_start(h.get("pid"))
    if h.get("pid_start") is not None and started is not None and started != h["pid_start"]:
        return "its process id %s now belongs to a different process" % h.get("pid")
    return None


def tidy(b):
    keep = []
    for h in b["holds"]:
        why = hold_stale(h)
        if why:
            log_event("stale_cleared", owner=h.get("owner"), job=h.get("job"), hold=h.get("id"), why=why,
                      held_minutes=round(minutes_since(h.get("started")) or 0, 1))
            print("studio_lock: cleared a booking by %s (%r) because %s" % (h.get("owner"), h.get("job"), why),
                  file=sys.stderr)
        else:
            keep.append(h)
    b["holds"] = keep
    b["queue"] = [q for q in b["queue"] if (minutes_since(q.get("seen")) or 1e9) < QUEUE_FORGET_MINUTES]


def booked(b):
    return (sum(int(h.get("cpu") or 0) for h in b["holds"]), sum(float(h.get("mem_gb") or 0) for h in b["holds"]),
            any(h.get("gpu") for h in b["holds"]))


def fits(b, costs, m):
    cpu, mem, _ = booked(b)
    return (cpu + sum(c["cpu"] for c in costs) <= m["budget_cores"]
            and mem + sum(c["mem_gb"] for c in costs) <= m["budget_memory_gb"] + 1e-9)


def is_light(c):
    return not c["gpu"] and c["cpu"] <= LIGHT[0] and c["mem_gb"] <= LIGHT[1]


def mode_now():
    """The person at the computer: {"mode": normal|using|paused, "set", "until"}. An expired mode reads as normal."""
    try:
        with open(path("mode.json"), encoding="utf-8") as f:
            o = json.load(f)
    except (OSError, ValueError):
        return {"mode": "normal", "set": None, "until": None}
    until = parse_time(o.get("until"))
    if o.get("mode") not in ("using", "paused"):
        return {"mode": "normal", "set": o.get("set"), "until": None}
    if until and until < now():
        return {"mode": "normal", "set": iso(until), "until": None}
    return o


def set_mode(mode, hours=None, by="command line"):
    o = {"mode": mode, "set": iso(), "by": by,
         "until": iso(now() + datetime.timedelta(hours=hours)) if hours and mode != "normal" else None}
    write_json(path("mode.json"), o)
    log_event("mode", mode=mode, until=o["until"], by=by)
    return o


def legacy_slip(name):
    """A live sign-out slip left by Studio Lock 1 or 2 for this resource, or None."""
    try:
        with open(os.path.join(home_dir(), "locks", name + ".lock"), encoding="utf-8") as f:
            s = json.load(f)
    except (OSError, ValueError):
        return None
    if s.get("host") == socket.gethostname() and not pid_alive(s.get("pid")):
        return None
    return s


# ---------------------------------------------------------------- what a job costs

def job_key(job):
    return re.sub(r"\s+", " ", re.sub(r"[0-9a-f]{7,40}|\d+(\.\d+)*", "#", str(job).lower())).strip()[:80]


def learned_cost(owner, task_type, job):
    key, runs = job_key(job), []
    for r in read_history(tail_bytes=3_000_000):
        if (r.get("kind") == "released" and r.get("owner") == owner and r.get("type") == task_type
                and r.get("job_key") == key and r.get("avg_cores") is not None and r.get("peak_mem_gb") is not None):
            runs.append(r)
    runs = runs[-5:]
    if len(runs) < 3:
        return None
    cpu = max(1, math.ceil(max(float(r.get("peak_cores") or r["avg_cores"]) for r in runs) * 1.25))
    mem = math.ceil(max(float(r["peak_mem_gb"]) for r in runs) * 1.25 + 0.5)
    return cpu, float(mem), any(float(r.get("gpu_max") or 0) >= 50 for r in runs)


def job_cost(cfg, owner, task_type, job, names, cpu=None, mem=None, gpu=False):
    d_cpu, d_mem, d_gpu = TYPES.get(task_type, TYPES["other"])
    learned = learned_cost(owner, task_type, job)
    src = "measured" if learned else "default"
    if learned:
        d_cpu, d_mem = learned[0], learned[1]
        d_gpu = d_gpu or learned[2]
    named_gpu = any((cfg["resources"].get(n) or {}).get("gpu") for n in names)  # "gpu" is not a resource: claim() takes it out
    if cpu is not None or mem is not None or gpu:
        src = "given"
    m = machine(cfg)
    return {"cpu": min(m["budget_cores"], max(1, int(cpu if cpu is not None else d_cpu))),
            "mem_gb": min(m["budget_memory_gb"], max(0.5, float(mem if mem is not None else d_mem))),
            "gpu": bool(gpu or d_gpu or named_gpu), "source": src}


# ---------------------------------------------------------------- booking

def refusal(b, me, c, names, lv, untracked, mode, cfg):
    m = machine(cfg)
    if mode["mode"] == "paused":
        return "the person at this computer paused new jobs"
    if mode["mode"] == "using" and not is_light(c):
        return "the person at this computer is using it, so only light jobs start (2 cores, 4 GB, no graphics)"
    for n in names:
        if n in b["down"]:
            return "%s is down: %s" % (n, b["down"][n].get("why"))
        h = next((h for h in b["holds"] if n in (h.get("resources") or [])), None)
        if h:
            return "%s is signed out by %s for %r until about %s" % (n, h["owner"], h["job"], ends_at(h))
        s = legacy_slip(n)
        if s:
            return "%s is signed out by %s (Studio Lock 1 or 2) for %r" % (n, s.get("owner"), s.get("job"))
        if untracked.get(n):
            return "%s is in use without a booking by: %s" % (n, ", ".join(untracked[n][:3]))
    cpu, mem, gpu = booked(b)
    if not fits(b, [c], m):
        return ("not enough room: this job needs %d cores and %.0f GB; free now %d core(s) and %.0f GB" %
                (c["cpu"], c["mem_gb"], m["budget_cores"] - cpu, m["budget_memory_gb"] - mem))
    if c["gpu"] and gpu:
        g = next(h for h in b["holds"] if h.get("gpu"))
        return "the graphics card is taken by %s for %r until about %s" % (g["owner"], g["job"], ends_at(g))
    if c["gpu"] and (lv.get("gpu") or 0) > 60:
        return "the graphics card is busy outside Studio Lock right now (%.0f%%)" % lv["gpu"]
    if not is_light(c):
        if lv.get("cpu") is not None and lv["cpu"] > BUSY_CPU:
            return "the computer is busy right now (processor at %.0f%%)" % lv["cpu"]
        if lv.get("avail_gb") is not None and lv["avail_gb"] - c["mem_gb"] < m["keep_memory_gb"] / 2:
            return "too little free memory right now (%.0f GB free, this job needs %.0f GB)" % (lv["avail_gb"],
                                                                                               c["mem_gb"])
    elders = [q for q in b["queue"] if (q["owner"], q["job"]) != me
              and (minutes_since(q.get("since")) or 0) >= FAIR_AFTER_MINUTES]
    if elders and not is_light(c):
        e = min(elders, key=lambda q: q["since"])
        ec = {"cpu": e["cpu"], "mem_gb": e["mem_gb"], "gpu": e.get("gpu")}
        if (not fits(b, [c, ec], m) or (c["gpu"] and ec["gpu"])
                or set(e.get("resources") or []) & set(names)):
            return "waiting behind %s (%r), which has waited %.0f minutes" % (e["owner"], e["job"],
                                                                                minutes_since(e["since"]))
    return None


def ends_at(h):
    t = parse_time(h.get("started"))
    try:
        return (t + datetime.timedelta(minutes=float(h.get("expected_minutes") or 0))).strftime("%H:%M")
    except TypeError:
        return "unknown"


def try_book(cfg, owner, job, minutes, pid, task_type, names, c, via):
    slow = not is_light(c) or c["gpu"]
    lv = live(with_gpu=c["gpu"]) if slow else {"cpu": None, "avail_gb": None, "gpu": None}
    with BoardLock():
        b = load_board()
        tidy(b)
        mine = [h.get("pid") for h in b["holds"]]
    untracked = {n: untracked_users((cfg["resources"].get(n) or {}).get("processes", []), mine + [pid])
                 for n in names}
    mode = mode_now()
    me = (owner, job)
    with BoardLock():
        b = load_board()
        tidy(b)
        why = refusal(b, me, c, names, lv, untracked, mode, cfg)
        if why:
            q = next((q for q in b["queue"] if (q["owner"], q["job"]) == me), None)
            if q is None:
                b["queue"].append({"owner": owner, "job": job, "type": task_type, "resources": names,
                                   "cpu": c["cpu"], "mem_gb": c["mem_gb"], "gpu": c["gpu"], "since": iso(),
                                   "seen": iso()})
            else:
                q.update({"seen": iso(), "cpu": c["cpu"], "mem_gb": c["mem_gb"], "gpu": c["gpu"], "resources": names})
            save_board(b)
            return False, why
        hold = {"id": uuid.uuid4().hex[:10], "owner": owner, "job": job, "type": task_type, "resources": names,
                "started": iso(), "expected_minutes": minutes, "pid": pid, "pid_start": pid_start(pid),
                "host": socket.gethostname(), "cpu": c["cpu"], "mem_gb": c["mem_gb"], "gpu": c["gpu"],
                "cost_source": c["source"], "via": via}
        b["holds"].append(hold)
        b["queue"] = [q for q in b["queue"] if (q["owner"], q["job"]) != me]
        save_board(b)
        return True, hold


def waited_minutes(owner, job):
    first = None
    for r in read_history(days=2, tail_bytes=2_000_000):
        if r.get("owner") != owner or r.get("job") != job:
            continue
        if r.get("kind") == "claimed":
            first = None
        elif r.get("kind") == "busy" and first is None:
            first = r.get("time")
    m = minutes_since(first) if first else None
    return round(m, 1) if m is not None else 0.0


def claim(cfg, owner, job, minutes, pid, task_type, names, cpu=None, mem=None, gpu=False, wait=0, via="claim"):
    if minutes > MAX_HOLD_MINUTES:
        sys.exit("studio_lock: a booking is at most %d minutes; split the job" % MAX_HOLD_MINUTES)
    gpu = gpu or "gpu" in names          # naming "gpu" as a resource takes the graphics card too (Studio Lock 1 and 2 style)
    names = sorted(set(check_name(n) for n in names if n != "gpu"))
    c = job_cost(cfg, owner, task_type, job, names, cpu, mem, gpu)
    deadline = time.time() + min(max(wait, 0), MAX_WAIT_MINUTES) * 60
    while True:
        try:
            ok, got = try_book(cfg, owner, job, minutes, pid, task_type, names, c, via)
        except BoardError as e:
            ok, got = False, str(e)
        if ok:
            log_event("claimed", owner=owner, job=job, type=task_type, resources=names, cpu=c["cpu"],
                      mem_gb=c["mem_gb"], gpu=c["gpu"], cost_source=c["source"], hold=got["id"],
                      expected_minutes=minutes, waited_minutes=waited_minutes(owner, job))
            return got
        log_event("busy", owner=owner, job=job, type=task_type, resources=names, why=got, waiting_on_purpose=wait > 0)
        if time.time() >= deadline:
            print("studio_lock: BUSY, %s. Do other work and try again later%s." % (
                got, "" if wait else ", or wait on purpose with --wait %d" % MAX_WAIT_MINUTES))
            return None
        print("studio_lock: waiting on purpose, %s; checking again in a minute." % got)
        sys.stdout.flush()
        time.sleep(min(WAIT_STEP_SECONDS, max(1, deadline - time.time())))


def release(owner, hold_id=None, everything=False, outcome="ok", exit_code=None, measured=None):
    for attempt in range(6):
        try:
            with BoardLock():
                b = load_board()
                mine = [h for h in b["holds"] if h.get("owner") == owner]
                if hold_id:
                    mine = [h for h in mine if h["id"] == hold_id]
                elif not everything:
                    claims = [h for h in mine if h.get("via") == "claim"]
                    mine = sorted(claims or mine, key=lambda h: h["started"])[-1:]
                gone = {h["id"] for h in mine}
                b["holds"] = [h for h in b["holds"] if h["id"] not in gone]
                tidy(b)
                save_board(b)
            break
        except BoardError:
            if attempt == 5:
                print("studio_lock: the board was busy; the booking frees itself when its process ends")
                return 1
            time.sleep(5)
    if not mine:
        print("studio_lock: %s has nothing booked%s" % (owner, " as %s" % hold_id if hold_id else ""))
    for h in mine:
        held = minutes_since(h.get("started"))
        exp = float(h.get("expected_minutes") or 0)
        row = dict(owner=owner, job=h.get("job"), type=h.get("type"), resources=h.get("resources"), hold=h["id"],
                   cpu=h.get("cpu"), mem_gb=h.get("mem_gb"), gpu=h.get("gpu"), job_key=job_key(h.get("job")),
                   expected_minutes=exp, held_minutes=round(held, 1) if held is not None else None,
                   off_by_minutes=round(held - exp, 1) if held is not None else None, outcome=outcome)
        if exit_code is not None:
            row["exit_code"] = exit_code
        row.update(measured or {})
        log_event("released", **row)
        print("studio_lock: released %r" % h.get("job"))
    return 0


# ---------------------------------------------------------------- running a job and measuring it

def _win_job_start(p):
    """Put the started (suspended) process tree in a job object, then let it run. Always resumes it, or stops it if it
    can't, so a job is never left frozen."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    job = None
    try:
        job = k.CreateJobObjectW(None, None)
        if not job or not k.AssignProcessToJobObject(job, wintypes.HANDLE(int(p._handle))):
            job = None
    finally:
        try:
            nt = ctypes.WinDLL("ntdll")
            nt.NtResumeProcess.argtypes = [wintypes.HANDLE]
            if nt.NtResumeProcess(wintypes.HANDLE(int(p._handle))) != 0:
                raise OSError("NtResumeProcess failed")
        except BaseException:
            p.kill()
            raise RuntimeError("could not start the job; nothing ran")
    return job


def _win_job_read(job, close=True):
    """(processor seconds, peak memory GB, processes still running) of everything in the job object."""
    import ctypes
    from ctypes import wintypes

    class ACCT(ctypes.Structure):
        _fields_ = [("TotalUserTime", ctypes.c_longlong), ("TotalKernelTime", ctypes.c_longlong),
                    ("ThisPeriodTotalUserTime", ctypes.c_longlong), ("ThisPeriodTotalKernelTime", ctypes.c_longlong),
                    ("TotalPageFaultCount", wintypes.DWORD), ("TotalProcesses", wintypes.DWORD),
                    ("ActiveProcesses", wintypes.DWORD), ("TotalTerminatedProcesses", wintypes.DWORD)]

    class BASIC(ctypes.Structure):
        _fields_ = [("PerProcessUserTimeLimit", ctypes.c_longlong), ("PerJobUserTimeLimit", ctypes.c_longlong),
                    ("LimitFlags", wintypes.DWORD), ("MinimumWorkingSetSize", ctypes.c_size_t),
                    ("MaximumWorkingSetSize", ctypes.c_size_t), ("ActiveProcessLimit", wintypes.DWORD),
                    ("Affinity", ctypes.c_size_t), ("PriorityClass", wintypes.DWORD),
                    ("SchedulingClass", wintypes.DWORD)]

    class EXT(ctypes.Structure):
        _fields_ = [("Basic", BASIC)] + [(n, ctypes.c_ulonglong) for n in ("r", "w", "o", "rb", "wb", "ob")] + [
            (n, ctypes.c_size_t) for n in ("ProcessMemoryLimit", "JobMemoryLimit", "PeakProcessMemoryUsed",
                                           "PeakJobMemoryUsed")]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.QueryInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                            ctypes.c_void_p]
    a, e = ACCT(), EXT()
    ok1 = k.QueryInformationJobObject(job, 1, ctypes.byref(a), ctypes.sizeof(a), None)
    ok2 = k.QueryInformationJobObject(job, 9, ctypes.byref(e), ctypes.sizeof(e), None)
    if close:
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        k.CloseHandle(job)
    return ((a.TotalUserTime + a.TotalKernelTime) / 1e7 if ok1 else None,
            e.PeakJobMemoryUsed / 2 ** 30 if ok2 else None, a.ActiveProcesses if ok1 else None)


def run_watched(cmd):
    """Run the job at lower priority and measure what it really used. Returns (exit code, measurements)."""
    start = time.time()
    gpu, rates, last = [], [], [time.time(), 0.0]
    stop = threading.Event()
    job = None
    if IS_WIN:
        p = subprocess.Popen(cmd, creationflags=0x00000004 | 0x00004000)  # suspended, below-normal priority
        try:
            job = _win_job_start(p)
        except RuntimeError:
            log_event("measure_off", why="the job object failed; the job ran unmeasured")
            p = subprocess.Popen(cmd, creationflags=0x00004000)
    else:
        import resource
        before = resource.getrusage(resource.RUSAGE_CHILDREN)
        p = subprocess.Popen(cmd, preexec_fn=lambda: os.nice(5))

    def watch():
        n = 0
        while not stop.wait(15):
            n += 1
            if job:
                try:
                    c = _win_job_read(job, close=False)[0]
                    t = time.time()
                    if c is not None and t > last[0]:
                        rates.append((c - last[1]) / (t - last[0]))
                        last[0], last[1] = t, c
                except (OSError, AttributeError, ValueError):
                    pass
            if n % 2 == 0:
                g = gpu_percent()
                if g is not None:
                    gpu.append(g)
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    try:
        code = p.wait()
    except KeyboardInterrupt:
        p.terminate()
        code = 130
    stop.set()
    t.join(25)
    wall = max(0.001, time.time() - start)
    cpu_s = peak = left = None
    if IS_WIN:
        if job:
            try:
                cpu_s, peak, left = _win_job_read(job)
            except (OSError, AttributeError, ValueError):
                pass
    else:
        import resource
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu_s = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
        peak = after.ru_maxrss / (2 ** 30 if sys.platform == "darwin" else 2 ** 20)
    m = {"wall_seconds": round(wall, 1)}
    if cpu_s is not None:
        m.update(cpu_seconds=round(cpu_s, 1), avg_cores=round(cpu_s / wall, 2))
    if peak is not None:
        m["peak_mem_gb"] = round(peak, 2)
    if rates:
        m["peak_cores"] = round(max(rates), 2)
    if left:
        m["left_running"] = left
    if gpu:
        m.update(gpu_avg=round(sum(gpu) / len(gpu)), gpu_max=round(max(gpu)))
    return code, m


# ---------------------------------------------------------------- status, report, history

def board_now():
    with BoardLock():
        b = load_board()
        tidy(b)
        save_board(b)
    return b


def week(days=7):
    owners, down = {}, 0.0
    for r in read_history(days=days):
        o = owners.setdefault(str(r.get("owner") or "?")[:60], {"jobs": 0, "hours": 0.0, "waited_minutes": 0.0,
                                                                "ran_long": 0, "failed": 0, "stuck": 0})
        k = r.get("kind")
        if k == "released":
            o["jobs"] += 1
            o["hours"] += float(r.get("held_minutes") or 0) / 60
            o["ran_long"] += 1 if float(r.get("off_by_minutes") or 0) > 0 else 0
            o["failed"] += 1 if r.get("outcome") not in (None, "ok") else 0
        elif k == "claimed":
            o["waited_minutes"] += float(r.get("waited_minutes") or 0)
        elif k == "stale_cleared":
            o["stuck"] += 1
        elif k == "up":
            down += float(r.get("down_minutes") or 0)
    owners.pop("?", None)
    for o in owners.values():
        o["hours"], o["waited_minutes"] = round(o["hours"], 1), round(o["waited_minutes"])
    return {"days": days, "owners": owners, "down_minutes": round(down)}


def snapshot(cfg):
    """Everything the dashboard shows, as plain JSON. The schema is in DASHBOARD.md."""
    b = board_now()
    m, (cpu, mem, gpu) = machine(cfg), booked(b)
    lv = live(with_gpu=True)
    t = now()

    def job(h, waiting=False):
        started = h.get("since") if waiting else h.get("started")
        age = minutes_since(started) or 0
        out = {"owner": h.get("owner"), "job": h.get("job"), "type": h.get("type"),
               "resources": h.get("resources") or [], "cpu": h.get("cpu"), "memory_gb": h.get("mem_gb"),
               "gpu": bool(h.get("gpu")), "since": started, "minutes": round(age, 1)}
        if not waiting:
            out["expected_minutes"] = h.get("expected_minutes")
            out["late_minutes"] = max(0, round(age - float(h.get("expected_minutes") or 0), 1))
        return out
    devices = []
    for name, entry in sorted(cfg["resources"].items()):
        h = next((h for h in b["holds"] if name in (h.get("resources") or [])), None)
        devices.append({"name": name, "note": entry.get("note", ""), "gpu": bool(entry.get("gpu")),
                        "down": b["down"].get(name, {}).get("why"),
                        "held_by": {"owner": h["owner"], "job": h["job"], "since": h["started"]} if h else None})
    return {
        "studio_lock": __version__, "time": iso(t), "host": socket.gethostname(),
        "machine": {"cores": m["cores"], "memory_gb": m["memory_gb"], "keep_cores": m["keep_cores"],
                    "keep_memory_gb": m["keep_memory_gb"], "budget_cores": m["budget_cores"],
                    "budget_memory_gb": m["budget_memory_gb"]},
        "booked": {"cores": cpu, "memory_gb": round(mem, 1), "gpu": gpu},
        "live": {"cpu_percent": lv["cpu"], "free_memory_gb": lv["avail_gb"], "gpu_percent": lv["gpu"]},
        "mode": mode_now(),
        "running": [job(h) for h in b["holds"]],
        "waiting": [job(q, True) for q in sorted(b["queue"], key=lambda q: q["since"])],
        "resources": devices, "week": week(),
    }


def status_text(cfg):
    s = snapshot(cfg)
    m, bk = s["machine"], s["booked"]
    lines = ["Studio Lock %s on %s: shared %d cores and %.0f GB (kept free for you: %d cores, %.0f GB)" % (
        __version__, s["host"], m["budget_cores"], m["budget_memory_gb"], m["keep_cores"], m["keep_memory_gb"]),
        "  booked %d cores, %.0f GB, graphics %s; mode: %s" % (bk["cores"], bk["memory_gb"],
                                                               "taken" if bk["gpu"] else "free", s["mode"]["mode"])]
    for j in s["running"]:
        lines.append("  running  %-16s %s (%s, %d core%s, %.0f GB%s)%s" % (
            j["owner"], j["job"], j["type"], j["cpu"], "" if j["cpu"] == 1 else "s", j["memory_gb"], ", graphics" if j["gpu"] else "",
            ", %.0f min past its estimate" % j["late_minutes"] if j["late_minutes"] > 30 else ""))
    for j in s["waiting"]:
        lines.append("  waiting  %-16s %s for %.0f min" % (j["owner"], j["job"], j["minutes"]))
    for d in s["resources"]:
        state = "down: %s" % d["down"] if d["down"] else "signed out by %s" % d["held_by"]["owner"] if d["held_by"] \
            else "free"
        if device_connected(cfg["resources"].get(d["name"], {})) is False:
            state += " (not connected right now)"
        lines.append("  %-25s %s" % (d["name"], state))
    return "\n".join(lines), s


def history(days):
    w = week(days)
    print("Studio Lock history, last %d days (%s)" % (days, path("history.jsonl")))
    print("  %-24s %5s %7s %8s %6s %6s %6s" % ("owner", "jobs", "hours", "waited", "long", "failed", "stuck"))
    for o, a in sorted(w["owners"].items(), key=lambda kv: -kv[1]["hours"]):
        print("  %-24s %5d %7.1f %7.0fm %6d %6d %6d" % (o[:24], a["jobs"], a["hours"], a["waited_minutes"],
                                                        a["ran_long"], a["failed"], a["stuck"]))
    cats = {}
    for r in read_history(days=days):
        if r.get("kind") == "released":
            c = cats.setdefault(r.get("type") or "other", [0, 0.0, [], []])
            c[0] += 1
            c[1] += float(r.get("held_minutes") or 0)
            if r.get("avg_cores") is not None:
                c[2].append(float(r.get("peak_cores") or r["avg_cores"]))
            if r.get("peak_mem_gb") is not None:
                c[3].append(float(r["peak_mem_gb"]))
    for t, (n, held, cores, mem) in sorted(cats.items(), key=lambda kv: -kv[1][1]):
        print("  %-8s %3d jobs %6.1f hours%s" % (t, n, held / 60, "" if not cores else
                                                 ", cores up to %.1f, memory up to %.1f GB" % (max(cores),
                                                                                              max(mem or [0]))))
    print("  something was down for %d minutes" % w["down_minutes"])
    return 0


# ---------------------------------------------------------------- the dashboard: a live page on this computer only

def dashboard(cfg_path, port, open_browser):
    import http.server
    token = secrets.token_urlsafe(24)
    page = DASHBOARD_HTML.replace("__TOKEN__", token).replace("__VERSION__", __version__)
    origin_ok = {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}

    class Handler(http.server.BaseHTTPRequestHandler):
        def log_message(self, *a):
            pass

        def send(self, code, body, kind="application/json; charset=utf-8"):
            data = body.encode("utf-8") if isinstance(body, str) else body
            self.send_response(code)
            self.send_header("content-type", kind)
            self.send_header("content-length", str(len(data)))
            self.send_header("cache-control", "no-store")
            self.send_header("x-content-type-options", "nosniff")
            self.send_header("referrer-policy", "no-referrer")
            if kind.startswith("text/html"):
                self.send_header("content-security-policy", "default-src 'none'; script-src 'unsafe-inline'; "
                                 "style-src 'unsafe-inline'; img-src data:; connect-src 'self'; "
                                 "frame-ancestors 'none'; base-uri 'none'; form-action 'none'")
            self.end_headers()
            self.wfile.write(data)

        def host_ok(self):
            return self.headers.get("host", "") in ("127.0.0.1:%d" % port, "localhost:%d" % port)

        def do_GET(self):
            if not self.host_ok():  # refuses other names that point here (DNS rebinding)
                return self.send(403, '{"error":"wrong host"}')
            route = self.path.split("?", 1)[0]
            if route in ("/", "/index.html"):
                return self.send(200, page, "text/html; charset=utf-8")
            if route == "/api/status":
                try:
                    return self.send(200, json.dumps(snapshot(load_config(cfg_path))))
                except BoardError as e:
                    return self.send(503, json.dumps({"error": str(e)}))
            if route == "/api/history":
                return self.send(200, json.dumps(week(14)))
            return self.send(404, '{"error":"not found"}')

        def do_POST(self):
            if not self.host_ok() or self.headers.get("origin") not in origin_ok:
                return self.send(403, '{"error":"only this page can change the mode"}')
            if self.path != "/api/mode" or self.headers.get("x-studio-token") != token:
                return self.send(403, '{"error":"refused"}')
            declared = (self.headers.get("content-length") or "0").strip()
            if not declared.isdigit():
                return self.send(400, '{"error":"bad content-length"}')
            if int(declared) > 2048:
                return self.send(413, '{"error":"body too large"}')
            try:
                body = json.loads(self.rfile.read(int(declared)) or b"{}")
            except ValueError:
                return self.send(400, '{"error":"not JSON"}')
            if not isinstance(body, dict):
                return self.send(400, '{"error":"body must be a JSON object"}')
            mode = body.get("mode")
            if mode not in ("normal", "using", "paused"):
                return self.send(400, '{"error":"mode is normal, using or paused"}')
            set_mode(mode, by="dashboard")
            return self.send(200, json.dumps(mode_now()))

    server = http.server.ThreadingHTTPServer(("127.0.0.1", port), Handler)
    url = "http://127.0.0.1:%d/" % port
    print("Studio Lock dashboard: %s  (only this computer can open it; Ctrl+C stops it)" % url)
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    return 0


# ---------------------------------------------------------------- selftest, recovery, down and up

def selftest(cfg):
    results = []

    def check(name, fn):
        try:
            v = fn()
            results.append((name, v is not None and v is not False, v))
        except Exception as e:
            results.append((name, False, "%s: %s" % (type(e).__name__, e)))
    check("machine size", lambda: machine(cfg))
    check("free memory", lambda: _mem()[1])
    check("processor load", cpu_percent)
    check("graphics load", lambda: gpu_percent() if (IS_WIN or shutil.which("nvidia-smi")) else "not measured here")
    check("this process is seen as running", lambda: pid_alive(os.getpid()) or False)
    check("process start time", lambda: pid_start(os.getpid()) if (IS_WIN or sys.platform.startswith("linux"))
          else "not available here")
    check("a finished process is seen as gone", lambda: (lambda p: (p.wait(), not pid_alive(p.pid))[1] or False)(
        subprocess.Popen([sys.executable, "-c", "pass"])))
    check("measured run", lambda: (lambda m: m if m.get("cpu_seconds") is not None else False)(
        run_watched([sys.executable, "-c", "x=[0]*20000000; sum(range(20000000))"])[1]))
    check("board lock", lambda: (BoardLock().__enter__().__exit__() or True))
    check("board readable", load_board)
    bad = [r for r in results if not r[1]]
    for name, ok, v in results:
        print("%s  %s: %s" % ("PASS" if ok else "FAIL", name, v))
    print("selftest: %d of %d passed" % (len(results) - len(bad), len(results)))
    return 0 if not bad else 1


def reset_board():
    with BoardLock():
        try:
            live_holds = [h for h in load_board()["holds"] if not hold_stale(h)]
            if live_holds:
                print("studio_lock: not reset; %d booking(s) still running" % len(live_holds))
                return 1
        except BoardError as e:
            if e.kind != "corrupt":
                print("studio_lock: not reset; %s. Try again in a minute." % e)
                return 1
        p = path("board.json")
        if os.path.exists(p):
            kept = p + ".set-aside-" + now().strftime("%Y%m%d-%H%M%S")
            try:
                os.rename(p, kept)
            except OSError as e:
                print("studio_lock: not reset; the board couldn't be moved (%s)" % e)
                return 1
            print("studio_lock: the board was set aside as %s; a fresh one starts with the next booking" % kept)
            log_event("board_reset", kept=kept)
    return 0


def mark(resource, why=None):
    with BoardLock():
        b = load_board()
        if why is not None:
            b["down"][resource] = {"why": why, "since": iso()}
        else:
            since = (b["down"].pop(resource, None) or {}).get("since")
        save_board(b)
    if why is not None:
        log_event("down", resource=resource, why=why)
        print("studio_lock: %s is down (%s); jobs that need it are told so until `up %s`" % (resource, why, resource))
    else:
        mins = minutes_since(since) if since else None
        log_event("up", resource=resource, down_minutes=round(mins, 1) if mins else None)
        print("studio_lock: %s is working again" % resource)


# ---------------------------------------------------------------- commands

def main(argv=None):
    ap = argparse.ArgumentParser(prog="studio_lock", description="Share one computer between many AI agents.")
    ap.add_argument("--config", help="config file (default: $STUDIO_LOCK_CONFIG or ~/.studio-lock/config.json)")
    ap.add_argument("--version", action="version", version="studio_lock " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("status", help="what's running, what's free, who waits")
    st.add_argument("--json", action="store_true")

    def job_args(p):
        p.add_argument("resources", nargs="*", help="devices or tools this job needs to itself (optional)")
        p.add_argument("--owner", default=os.environ.get("STUDIO_LOCK_OWNER"), help="who is asking")
        p.add_argument("--job", required=True, help="a few words on what the job is")
        p.add_argument("--minutes", type=positive_number, required=True, help="your honest estimate")
        p.add_argument("--type", dest="task_type", choices=sorted(TYPES), default="other")
        p.add_argument("--cpu", type=whole_number(1), help="cores, if the job needs more than its type's default")
        p.add_argument("--mem", type=positive_number,
                       help="memory in GB, if the job needs more than its type's default")
        p.add_argument("--gpu", action="store_true", help="the job needs the graphics card")
        p.add_argument("--wait", type=non_negative_number, default=0,
                       help="minutes to wait on purpose if busy (at most 60)")
    c = sub.add_parser("claim", help="book a share for a job started some other way")
    job_args(c)
    c.add_argument("--pid", type=whole_number(1), required=True, help="the job's process id")
    r = sub.add_parser("run", help="book a share, run the command, release when it ends (even if it fails)")
    job_args(r)
    rl = sub.add_parser("release", help="release a booking")
    rl.add_argument("--owner", default=os.environ.get("STUDIO_LOCK_OWNER"))
    rl.add_argument("--hold", help="the booking id (default: this owner's newest claim)")
    rl.add_argument("--all", action="store_true", help="everything this owner holds")
    rl.add_argument("--outcome", choices=["ok", "failed", "stopped"], default="ok")
    db = sub.add_parser("dashboard", help="the live page, on this computer only")
    db.add_argument("--port", type=whole_number(1, 65535), default=8765)
    db.add_argument("--open", action="store_true", help="open it in the browser")
    md = sub.add_parser("mode", help="the person at the computer: using, paused or normal")
    md.add_argument("mode", choices=["using", "paused", "normal"])
    md.add_argument("--hours", type=positive_number, help="end by itself after this long")
    sub.add_parser("report", help="the status as JSON (schema in DASHBOARD.md)")
    hi = sub.add_parser("history", help="who used what, waits, and measured costs")
    hi.add_argument("--days", type=whole_number(1), default=14)
    hi.add_argument("--json", action="store_true", help="the same summary as JSON (the shape of /api/history)")
    sub.add_parser("selftest", help="check every piece on this computer")
    sub.add_parser("reset-board", help="set an unreadable board aside (kept) and start fresh")
    dn = sub.add_parser("down", help="mark a device or tool as broken")
    dn.add_argument("resource")
    dn.add_argument("--why", required=True)
    up = sub.add_parser("up", help="mark it working again")
    up.add_argument("resource")
    d = sub.add_parser("detect", help="find shared tools and devices on this computer")
    d.add_argument("--write", action="store_true")
    ad = sub.add_parser("add", help="add a device or tool detection didn't find")
    ad.add_argument("name")
    ad.add_argument("--process", action="append")
    ad.add_argument("--note")
    ad.add_argument("--adb-serial")
    ad.add_argument("--gpu", action="store_true", help="a job that uses it also takes the graphics card")
    rm = sub.add_parser("remove", help="take a device or tool out of the config")
    rm.add_argument("name")
    sub.add_parser("init", help="write a config to edit")

    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if "--" in argv:
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    cp = config_path(a.config)
    if a.cmd in ("status", "claim", "run") and load_config(cp).get("auto_detect", True):
        merge_detected(cp, quiet=(a.cmd != "status") or getattr(a, "json", False))
    cfg = load_config(cp)
    if a.cmd in ("claim", "run", "release") and not a.owner:
        ap.error("--owner is required (or set STUDIO_LOCK_OWNER)")
    try:
        if a.cmd == "status":
            text, s = status_text(cfg)
            print(json.dumps(s, indent=1) if a.json else text)
            m = s["machine"]
            return 0 if s["booked"]["cores"] + TYPES["other"][0] <= m["budget_cores"] and s["mode"]["mode"] == \
                "normal" else 1
        if a.cmd == "claim":
            h = claim(cfg, a.owner, a.job, a.minutes, a.pid, a.task_type, a.resources, a.cpu, a.mem, a.gpu, a.wait)
            if not h:
                return BUSY
            print("studio_lock: booked %d core%s, %.0f GB%s for %r (booking %s)" % (
                h["cpu"], "" if h["cpu"] == 1 else "s", h["mem_gb"], ", graphics" if h["gpu"] else "", a.job, h["id"]))
            return 0
        if a.cmd == "run":
            if not command:
                sys.exit("studio_lock: put the command to run after --")
            h = claim(cfg, a.owner, a.job, a.minutes, os.getpid(), a.task_type, a.resources, a.cpu, a.mem, a.gpu,
                      a.wait, via="run")
            if not h:
                return BUSY
            code, measured, outcome = None, None, "stopped"
            try:
                code, measured = run_watched(command)
                outcome = "ok" if code == 0 else "failed"
                return code
            finally:
                release(a.owner, h["id"], outcome=outcome, exit_code=code, measured=measured)
        if a.cmd == "release":
            return release(a.owner, a.hold, a.all, a.outcome)
        if a.cmd == "dashboard":
            return dashboard(cp, a.port, a.open)
        if a.cmd == "mode":
            o = set_mode(a.mode, a.hours)
            print("studio_lock: mode is %s%s" % (o["mode"], " until %s" % o["until"] if o["until"] else ""))
            return 0
        if a.cmd == "report":
            print(json.dumps(snapshot(cfg), indent=1))
            return 0
        if a.cmd == "history":
            if a.json:
                print(json.dumps(week(a.days), indent=1))
                return 0
            return history(a.days)
        if a.cmd == "selftest":
            return selftest(cfg)
        if a.cmd == "reset-board":
            return reset_board()
        if a.cmd == "down":
            mark(check_name(a.resource), a.why)
            return 0
        if a.cmd == "up":
            mark(check_name(a.resource))
            return 0
        if a.cmd == "detect":
            if a.write:
                added, grown = merge_detected(cp)
                if not (added or grown):
                    print("studio_lock: nothing new found; config unchanged (%s)" % cp)
                return 0
            found = detect()
            known = raw_config(cp).get("resources", {})
            for name, entry in found.items():
                print("%-20s %s%s" % (name, entry["note"], " (already in config)" if name in known else ""))
            print("Run with --write to add these to %s" % cp if found else
                  "studio_lock: found no known tools or devices; add yours with `add NAME --process WORD`")
            return 0
        if a.cmd == "add":
            data = raw_config(cp)
            res = data.setdefault("resources", {})
            name = check_name(a.name)
            entry = dict(res.get(name, {}))
            entry.pop("auto", None)
            if a.note:
                entry["note"] = a.note
            if a.process:
                entry["processes"] = sorted(set(entry.get("processes", [])) | set(a.process))
            if a.adb_serial:
                entry["adb_serial"] = a.adb_serial
            if a.gpu:
                entry["gpu"] = True
            existed = name in res
            res[name] = entry
            write_json(cp, data)
            print("studio_lock: %s %s in %s" % ("updated" if existed else "added", name, cp))
            return 0
        if a.cmd == "remove":
            data = raw_config(cp)
            if data.get("resources", {}).pop(check_name(a.name), None) is None:
                print("studio_lock: %s isn't in the config" % a.name)
                return 0
            write_json(cp, data)
            print("studio_lock: removed %s. Set auto_detect to false if detection keeps finding it." % a.name)
            return 0
        if a.cmd == "init":
            if os.path.exists(cp):
                print("studio_lock: %s already exists; left alone" % cp)
                return 0
            write_json(cp, {"auto_detect": True, "machine": {"keep_cores": 2, "keep_memory_gb": 8},
                            "resources": {"test-phone": {"note": "Example: a phone plugged in for testing."}}})
            print("studio_lock: wrote %s. Edit it to match your computer." % cp)
            return 0
    except BoardError as e:
        print("studio_lock: BUSY, %s. Try again in a moment." % e)
        return BUSY
    except BrokenPipeError:
        # the reader (head, less) closed the pipe: stop quietly and send the rest nowhere, never a traceback
        try:
            devnull = os.open(os.devnull, os.O_WRONLY)
            os.dup2(devnull, sys.stdout.fileno())
            os.close(devnull)
        except OSError:
            pass
        return 0
    return 0


DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Studio Lock</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Cpath d='M21 28V19a11 11 0 0 1 22 0v9' fill='none' stroke='%2313232B' stroke-width='6' stroke-linecap='round'/%3E%3Crect x='9' y='26' width='46' height='33' rx='10' fill='%2313232B'/%3E%3Crect x='16' y='33' width='31' height='5' rx='2.5' fill='%23F2B230'/%3E%3Crect x='16' y='41' width='19' height='5' rx='2.5' fill='%232BB3A9'/%3E%3Crect x='16' y='49' width='25' height='5' rx='2.5' fill='%23F07B5A'/%3E%3C/svg%3E">
<style>
:root {
  --paper: #EEF2EF; --surface: #FFFFFF; --ink: #13232B; --soft: #5A6B70; --line: #D6DFDB; --rail: #E2E9E5;
  --keep: #13232B; --amber: #F2B230; --ok: #1F8A70; --warn: #C9781A; --bad: #C8453A;
  --o1: #2BB3A9; --o2: #F07B5A; --o3: #6C63D9; --o4: #2F8F5B; --o5: #3D8BD9; --o6: #B4589A; --o7: #7E9A2F; --o8: #D9566B;
  --r: 18px; --shadow: 0 1px 0 rgba(19, 35, 43, .04), 0 10px 30px -18px rgba(19, 35, 43, .35);
  --font: "Avenir Next", "Segoe UI Variable Display", "Segoe UI", "Helvetica Neue", system-ui, sans-serif;
}
@media (prefers-color-scheme: dark) {
  :root { --paper: #0C161A; --surface: #132228; --ink: #E6EEEA; --soft: #93A6A6; --line: #22363D; --rail: #1B2E35;
    --keep: #E6EEEA; --shadow: 0 1px 0 rgba(0, 0, 0, .2), 0 14px 34px -20px rgba(0, 0, 0, .8); }
}
* { box-sizing: border-box; }
html { background: var(--paper); color: var(--ink); font-family: var(--font); font-size: 16px; line-height: 1.45;
  -webkit-font-smoothing: antialiased; font-variant-numeric: tabular-nums; }
body { margin: 0; padding: 28px clamp(16px, 4vw, 48px) 48px; max-width: 1280px; margin-inline: auto; }
h1, h2, h3, p { margin: 0; }
button { font: inherit; }
:focus-visible { outline: 3px solid var(--amber); outline-offset: 3px; border-radius: 10px; }

header { display: flex; flex-wrap: wrap; align-items: center; gap: 16px 24px; margin-bottom: 28px; }
.brand { display: flex; align-items: center; gap: 14px; margin-right: auto; }
.brand svg { width: 46px; height: 46px; }
.brand svg .ink { stroke: var(--ink); fill: none; } .brand svg .body { fill: var(--ink); }
.brand h1 { font-size: 26px; font-weight: 750; letter-spacing: -.02em; line-height: 1.1; }
.brand p { color: var(--soft); font-size: 14px; }
.pulse { display: inline-flex; align-items: center; gap: 8px; font-size: 14px; color: var(--soft); }
.pulse i { width: 9px; height: 9px; border-radius: 50%; background: var(--ok); box-shadow: 0 0 0 0 rgba(31, 138, 112, .5);
  animation: beat 2.4s infinite; }
.pulse.stale i { background: var(--bad); animation: none; }
@keyframes beat { 0% { box-shadow: 0 0 0 0 rgba(31, 138, 112, .45); } 70% { box-shadow: 0 0 0 10px rgba(31, 138, 112, 0); } 100% { box-shadow: 0 0 0 0 rgba(31, 138, 112, 0); } }

.modes { display: inline-flex; padding: 4px; border-radius: 999px; background: var(--surface); box-shadow: var(--shadow);
  border: 1px solid var(--line); }
.modes button { border: 0; background: none; color: var(--ink); padding: 9px 16px; border-radius: 999px; cursor: pointer;
  font-weight: 650; font-size: 14px; min-height: 40px; }
.modes button[aria-pressed="true"] { background: var(--ink); color: var(--paper); }
.modes button:hover:not([aria-pressed="true"]) { background: var(--rail); }

.bench { background: var(--surface); border-radius: calc(var(--r) + 6px); padding: 26px clamp(18px, 3vw, 32px) 22px;
  box-shadow: var(--shadow); border: 1px solid var(--line); margin-bottom: 22px; }
.bench-head { display: flex; flex-wrap: wrap; align-items: baseline; gap: 6px 18px; margin-bottom: 22px; }
.bench-head h2 { font-size: 30px; font-weight: 780; letter-spacing: -.025em; }
.bench-head p { color: var(--soft); }
.rail-row { display: grid; grid-template-columns: 112px minmax(0, 1fr) 150px; gap: 14px; align-items: center; margin: 14px 0; }
.rail-row .lab { font-weight: 700; }
.rail-row .lab small { display: block; color: var(--soft); font-weight: 500; font-size: 13px; }
.rail-row .val { text-align: right; font-weight: 700; }
.rail-row .val small { display: block; color: var(--soft); font-weight: 500; font-size: 13px; }
.rail { position: relative; display: flex; height: 46px; border-radius: 14px; background: var(--rail); overflow: hidden; }
.seg { height: 100%; display: flex; align-items: center; padding: 0 10px; color: #fff; font-size: 13px; font-weight: 700;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; border-right: 2px solid var(--surface);
  transition: flex-basis .6s cubic-bezier(.2, .8, .2, 1); }
.seg.free { background: transparent; color: var(--soft); font-weight: 600; border-right: 0; }
.seg.keep { margin-left: auto; color: var(--paper); background: repeating-linear-gradient(135deg, var(--keep) 0 7px, color-mix(in srgb, var(--keep) 82%, transparent) 7px 14px);
  border-right: 0; justify-content: center; }
.live-line { position: absolute; top: 0; bottom: 0; width: 3px; background: var(--amber); opacity: .95;
  transition: left .6s cubic-bezier(.2, .8, .2, 1); pointer-events: none; }
.legend { display: flex; flex-wrap: wrap; gap: 8px 22px; color: var(--soft); font-size: 13px; margin-top: 16px; }
.legend span { display: inline-flex; align-items: center; gap: 8px; }
.legend b { width: 14px; height: 14px; border-radius: 4px; display: inline-block; }
.legend .k { background: repeating-linear-gradient(135deg, var(--keep) 0 3px, transparent 3px 6px); border: 1px solid var(--keep); }
.legend .l { width: 4px; background: var(--amber); }
.gpu { display: inline-flex; align-items: center; gap: 10px; padding: 8px 14px; border-radius: 999px; background: var(--rail);
  font-weight: 650; font-size: 14px; }
.gpu i { width: 10px; height: 10px; border-radius: 50%; background: var(--ok); }
.gpu.taken i { background: var(--amber); }

.grid { display: grid; gap: 22px; grid-template-columns: minmax(0, 1.35fr) minmax(0, 1fr); align-items: start; }
@media (max-width: 900px) { .grid { grid-template-columns: minmax(0, 1fr); } }
@media (max-width: 700px) { .rail-row { grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: "lab val" "rail rail"; gap: 8px 12px; }
  .rail-row .lab { grid-area: lab; } .rail-row .val { grid-area: val; } .rail-row .rail { grid-area: rail; } }
.card { background: var(--surface); border-radius: var(--r); padding: 22px; box-shadow: var(--shadow); border: 1px solid var(--line); }
.card h2 { font-size: 18px; font-weight: 750; margin-bottom: 14px; display: flex; align-items: baseline; gap: 10px; }
.card h2 span { color: var(--soft); font-weight: 600; font-size: 15px; }
.stack { display: grid; gap: 18px; }
.tags { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(230px, 1fr)); }
.tag { position: relative; border-radius: 14px; padding: 14px 16px 14px 20px; background: var(--paper); overflow: hidden; }
.tag::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 6px; background: var(--c); }
.tag .who { display: flex; align-items: center; gap: 8px; font-weight: 750; }
.tag .who em { font-style: normal; font-size: 12px; font-weight: 650; color: var(--soft); background: var(--surface); padding: 2px 8px; border-radius: 999px; }
.tag .what { margin: 4px 0 10px; overflow-wrap: anywhere; }
.tag .meta { display: flex; flex-wrap: wrap; gap: 6px 14px; color: var(--soft); font-size: 13px; }
.tag .time { height: 5px; border-radius: 5px; background: var(--rail); margin-top: 10px; overflow: hidden; }
.tag .time i { display: block; height: 100%; background: var(--c); border-radius: 5px; transition: width .6s; }
.tag.late .time i { background: var(--bad); }
.tag.late .meta .when { color: var(--bad); font-weight: 650; }
.empty { color: var(--soft); padding: 18px; border-radius: 14px; background: var(--paper); }
.rows { list-style: none; margin: 0; padding: 0; }
.rows li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 12px; padding: 11px 0; border-top: 1px solid var(--line); }
.rows li:first-child { border-top: 0; }
.rows .n { font-weight: 700; overflow-wrap: anywhere; }
.rows .s { text-align: right; font-weight: 650; font-size: 14px; }
.rows .d { grid-column: 1 / -1; color: var(--soft); font-size: 13px; }
.s.free { color: var(--ok); } .s.held { color: var(--warn); } .s.down { color: var(--bad); }
.wk { display: grid; gap: 14px; }
.wk .top { display: flex; justify-content: space-between; gap: 12px; font-weight: 700; }
.wk .bar { height: 8px; border-radius: 8px; background: var(--rail); overflow: hidden; margin: 6px 0 4px; }
.wk .bar i { display: block; height: 100%; border-radius: 8px; background: var(--c); }
.wk .sub { color: var(--soft); font-size: 13px; }
footer { margin-top: 30px; color: var(--soft); font-size: 13px; display: flex; flex-wrap: wrap; gap: 8px 24px; }
footer a { color: inherit; }
.toast { position: fixed; left: 50%; bottom: 24px; transform: translateX(-50%); background: var(--ink); color: var(--paper);
  padding: 10px 18px; border-radius: 999px; font-size: 14px; opacity: 0; transition: opacity .3s; pointer-events: none; }
.toast.on { opacity: 1; }
@media (prefers-reduced-motion: reduce) { *, .pulse i { animation: none !important; transition: none !important; } }
</style>
</head>
<body>
<header>
  <div class="brand">
    <svg viewBox="0 0 64 64" aria-hidden="true"><path class="ink" d="M21 28V19a11 11 0 0 1 22 0v9" stroke-width="6" stroke-linecap="round"/><rect class="body" x="9" y="26" width="46" height="33" rx="10"/><rect x="16" y="33" width="31" height="5" rx="2.5" fill="#F2B230"/><rect x="16" y="41" width="19" height="5" rx="2.5" fill="#2BB3A9"/><rect x="16" y="49" width="25" height="5" rx="2.5" fill="#F07B5A"/></svg>
    <div><h1>Studio Lock</h1><p id="host">Connecting to this computer...</p></div>
  </div>
  <span class="pulse" id="pulse"><i></i><span id="updated">Live</span></span>
  <div class="modes" role="group" aria-label="The person at this computer">
    <button type="button" data-mode="normal" aria-pressed="true">Share it</button>
    <button type="button" data-mode="using" aria-pressed="false">I'm using it</button>
    <button type="button" data-mode="paused" aria-pressed="false">Pause new jobs</button>
  </div>
</header>

<section class="bench" aria-labelledby="h-bench">
  <div class="bench-head"><h2 id="h-bench">The bench</h2><p id="bench-line">How this computer is shared right now.</p><span class="gpu" id="gpu"><i></i><span>Graphics card free</span></span></div>
  <div class="rail-row"><div class="lab">Cores<small id="cores-sub"></small></div><div class="rail" id="rail-cpu" role="img" aria-label=""></div><div class="val" id="cpu-val"></div></div>
  <div class="rail-row"><div class="lab">Memory<small id="mem-sub"></small></div><div class="rail" id="rail-mem" role="img" aria-label=""></div><div class="val" id="mem-val"></div></div>
  <div class="legend"><span><b class="k"></b>Kept free for you</span><span><b class="l"></b>Actually in use right now</span><span>Each color is one agent's booked share</span></div>
</section>

<div class="grid">
  <div class="stack">
    <section class="card" aria-labelledby="h-run"><h2 id="h-run">Running <span id="run-n"></span></h2><ul class="tags" id="running"></ul></section>
    <section class="card" aria-labelledby="h-wait"><h2 id="h-wait">Waiting <span id="wait-n"></span></h2><ul class="tags" id="waiting"></ul></section>
  </div>
  <div class="stack">
    <section class="card" aria-labelledby="h-dev"><h2 id="h-dev">Devices and tools</h2><ul class="rows" id="devices"></ul></section>
    <section class="card" aria-labelledby="h-week"><h2 id="h-week">Last 7 days</h2><div class="wk" id="week"></div></section>
  </div>
</div>

<footer><span>Studio Lock __VERSION__</span><span>Only this computer can open this page.</span><span>Raw data: <a href="/api/status">/api/status</a></span><span>Plug it into any dashboard: see DASHBOARD.md</span></footer>
<div class="toast" id="toast" role="status" aria-live="polite"></div>

<script>
"use strict";
const TOKEN = "__TOKEN__";
const PALETTE = ["--o1", "--o2", "--o3", "--o4", "--o5", "--o6", "--o7", "--o8"];
const colorOf = (() => { const seen = new Map(); return (who) => { if (!seen.has(who)) { let h = 0; for (const ch of String(who)) h = (h * 31 + ch.charCodeAt(0)) >>> 0; let i = h % PALETTE.length; const used = new Set(seen.values()); for (let k = 0; k < PALETTE.length && used.has(PALETTE[i]); k++) i = (i + 1) % PALETTE.length; seen.set(who, PALETTE[i]); } return "var(" + seen.get(who) + ")"; }; })();
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const TYPES = { build: "Build", test: "Tests", capture: "Capture", render: "Render", ai: "AI", install: "Install", other: "Other" };
const mins = (m) => m == null ? "" : m < 1 ? "under a minute" : m < 90 ? Math.round(m) + " min" : (m / 60).toFixed(m < 600 ? 1 : 0) + " h";
const gb = (n) => (n == null ? "?" : (Number.isInteger(n) ? n : n.toFixed(1)) + " GB");
let lastOk = 0;

function rail(node, total, keep, parts, liveUsed, unit) {
  node.replaceChildren();
  const all = total + keep;
  let booked = 0;
  for (const p of parts) {
    if (!p.amount) continue;
    booked += p.amount;
    const s = el("div", "seg", p.label);
    s.style.flexBasis = (100 * p.amount / all) + "%";
    s.style.background = p.color;
    s.title = p.label + ": " + unit(p.amount);
    node.append(s);
  }
  const free = Math.max(0, total - booked);
  const f = el("div", "seg free", free ? unit(free) + " free" : "");
  f.style.flexBasis = (100 * free / all) + "%";
  node.append(f);
  const k = el("div", "seg keep", "Yours");
  k.style.flexBasis = (100 * keep / all) + "%";
  node.append(k);
  if (liveUsed != null) {
    const line = el("div", "live-line");
    line.style.left = "calc(" + Math.min(100, 100 * liveUsed / all) + "% - 1px)";
    line.title = "Actually in use: " + unit(liveUsed);
    node.append(line);
  }
  node.setAttribute("aria-label", unit(booked) + " of " + unit(total) + " shared booked, " + unit(keep) + " kept free for you");
}

function tag(j, waiting) {
  const li = el("li", "tag" + (!waiting && j.late_minutes > 30 ? " late" : ""));
  li.style.setProperty("--c", colorOf(j.owner));
  const who = el("div", "who", j.owner);
  who.append(el("em", null, TYPES[j.type] || "Other"));
  li.append(who, el("p", "what", j.job));
  const meta = el("div", "meta");
  meta.append(el("span", null, j.cpu + (j.cpu === 1 ? " core" : " cores") + ", " + gb(j.memory_gb) + (j.gpu ? ", graphics" : "")));
  if (j.resources && j.resources.length) meta.append(el("span", null, j.resources.join(", ")));
  if (waiting) meta.append(el("span", "when", "waiting " + mins(j.minutes)));
  else {
    const left = (j.expected_minutes || 0) - j.minutes;
    meta.append(el("span", "when", left >= 0 ? "about " + mins(left) + " left" : mins(-left) + " past its estimate"));
    const t = el("div", "time"), i = el("i");
    i.style.width = Math.min(100, 100 * j.minutes / Math.max(1, j.expected_minutes || 1)) + "%";
    t.append(i);
    li.append(meta, t);
    return li;
  }
  li.append(meta);
  return li;
}

function render(s) {
  const m = s.machine, b = s.booked;
  $("host").textContent = s.host + ": " + m.cores + " cores, " + gb(m.memory_gb);
  $("bench-line").textContent = s.running.length ? s.running.length + (s.running.length === 1 ? " job is" : " jobs are") + " sharing this computer." : "Nothing is running. The whole bench is free.";
  const byOwner = (key) => { const map = new Map(); for (const j of s.running) map.set(j.owner, (map.get(j.owner) || 0) + (j[key] || 0)); return [...map].map(([o, v]) => ({ label: o, amount: v, color: colorOf(o) })); };
  const liveCores = s.live.cpu_percent == null ? null : m.cores * s.live.cpu_percent / 100;
  const liveMem = s.live.free_memory_gb == null ? null : Math.max(0, m.memory_gb - s.live.free_memory_gb);
  rail($("rail-cpu"), m.budget_cores, m.keep_cores, byOwner("cpu"), liveCores, (n) => Math.round(n) + (Math.round(n) === 1 ? " core" : " cores"));
  rail($("rail-mem"), m.budget_memory_gb, m.keep_memory_gb, byOwner("memory_gb"), liveMem, gb);
  $("cores-sub").textContent = m.budget_cores + " shared";
  $("mem-sub").textContent = gb(m.budget_memory_gb) + " shared";
  $("cpu-val").replaceChildren(document.createTextNode(b.cores + " booked"), el("small", null, s.live.cpu_percent == null ? "" : Math.round(s.live.cpu_percent) + "% busy now"));
  $("mem-val").replaceChildren(document.createTextNode(gb(b.memory_gb) + " booked"), el("small", null, s.live.free_memory_gb == null ? "" : gb(s.live.free_memory_gb) + " free now"));
  const g = $("gpu"), gj = s.running.find((j) => j.gpu);
  g.className = "gpu" + (b.gpu ? " taken" : "");
  g.lastChild.textContent = b.gpu ? "Graphics card: " + (gj ? gj.owner : "taken") : "Graphics card free" + (s.live.gpu_percent ? " (" + Math.round(s.live.gpu_percent) + "% busy)" : "");
  $("run-n").textContent = s.running.length || "";
  $("wait-n").textContent = s.waiting.length || "";
  $("running").replaceChildren(...(s.running.length ? s.running.map((j) => tag(j, false)) : [el("li", "empty", "Nothing is running.")]));
  $("waiting").replaceChildren(...(s.waiting.length ? s.waiting.map((j) => tag(j, true)) : [el("li", "empty", "No one is waiting.")]));
  $("devices").replaceChildren(...(s.resources.length ? s.resources.map((d) => {
    const li = el("li"), state = d.down ? ["down", "Down"] : d.held_by ? ["held", d.held_by.owner] : ["free", "Free"];
    li.append(el("span", "n", d.name), el("span", "s " + state[0], state[1]), el("span", "d", d.down ? d.down : d.held_by ? d.held_by.job : d.note));
    return li;
  }) : [el("li", "empty", "No devices or tools yet. Run: python studio_lock.py detect --write")]));
  const owners = Object.entries(s.week.owners).sort((a, b2) => b2[1].hours - a[1].hours);
  const most = Math.max(0.1, ...owners.map(([, o]) => o.hours));
  $("week").replaceChildren(...(owners.length ? owners.map(([name, o]) => {
    const d = el("div"); d.style.setProperty("--c", colorOf(name));
    const top = el("div", "top"); top.append(el("span", null, name), el("span", null, o.hours.toFixed(1) + " h"));
    const bar = el("div", "bar"), i = el("i"); i.style.width = (100 * o.hours / most) + "%"; bar.append(i);
    const bits = [o.jobs + " jobs", "waited " + (mins(o.waited_minutes) || "0 min")];
    if (o.ran_long) bits.push(o.ran_long + " ran long"); if (o.failed) bits.push(o.failed + " failed"); if (o.stuck) bits.push(o.stuck + " got stuck");
    d.append(top, bar, el("div", "sub", bits.join(", ")));
    return d;
  }) : [el("p", "empty", "No finished jobs yet this week.")]));
  for (const btn of document.querySelectorAll(".modes button")) btn.setAttribute("aria-pressed", String(btn.dataset.mode === s.mode.mode));
}

async function tick() {
  try {
    const r = await fetch("/api/status", { cache: "no-store" });
    if (!r.ok) throw new Error(r.status);
    render(await r.json());
    lastOk = Date.now();
  } catch (e) { /* keep the last picture; the pulse shows it's stale */ }
  const age = (Date.now() - lastOk) / 1000;
  $("pulse").className = "pulse" + (age > 15 ? " stale" : "");
  $("updated").textContent = lastOk ? (age > 15 ? "Last update " + Math.round(age) + " s ago" : "Live") : "Waiting for data";
}

for (const btn of document.querySelectorAll(".modes button")) btn.addEventListener("click", async () => {
  const r = await fetch("/api/mode", { method: "POST", headers: { "content-type": "application/json", "x-studio-token": TOKEN }, body: JSON.stringify({ mode: btn.dataset.mode }) });
  const t = $("toast");
  t.textContent = r.ok ? ({ normal: "Agents share the computer again.", using: "Only light jobs start while you use it.", paused: "No new jobs start. Running jobs finish." })[btn.dataset.mode] : "That didn't work. Is Studio Lock still running?";
  t.classList.add("on"); setTimeout(() => t.classList.remove("on"), 2600);
  tick();
});
tick();
setInterval(tick, 4000);
</script>
</body>
</html>
"""

if __name__ == "__main__":
    sys.exit(main())
