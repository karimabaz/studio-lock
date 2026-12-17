#!/usr/bin/env python3
"""Studio Lock 4 (in development): share one computer between many AI agents without slowing it to a crawl.

Several agents (or people, or scripts) working on one machine share two kinds of things:
  - The machine itself: processor cores, memory and the graphics card. Each job books its share and starts when its
    share fits, so light jobs from different agents run side by side, and a share is always kept free for the person
    using the computer. In Studio Lock 4 memory is hard (a job books its learned peak and starts only when that fits)
    and the processor is soft (a job starts at low priority when the processor isn't busy).
  - Things only one job can use at a time: a phone plugged in for testing, a heavy app, a local AI server, a network
    port (port-3000), the mouse and keyboard (desktop), the clipboard. Each of those gets a sign-out slip.

It never blocks unless asked: a busy answer comes back at once (exit code 75) with who is in the way and until about
when, so the agent can do other work. It measures what each job really used and learns from it. It keeps a history of
every job and wait, and it shows all of it on a live page on this computer (`dashboard`).

One file, standard library only, Python 3.8 or newer, Windows, macOS and Linux. Apache License 2.0, copyright B7 Collective LLC. Full guide: README.md.

  python studio_lock.py run -- CMD                         zero flags: owner, type, job and minutes are worked out
  python studio_lock.py run [RESOURCE ...] [--owner NAME --job TEXT --minutes N --type T --cpu N --mem GB --gpu] -- CMD
  python studio_lock.py claim [RESOURCE ...] --owner NAME --job TEXT --minutes N --pid PID [--type T ...]
  python studio_lock.py release --owner NAME [--hold ID | --all]
  python studio_lock.py status [--json]   |   sweep [--json]   (what was left running; report only)
  python studio_lock.py dashboard [--port 8765] [--open]       the live page, on this computer only
  python studio_lock.py mode using|paused|normal [--hours H]   the person at the computer comes first
  python studio_lock.py report                                 the status as JSON, for any other dashboard
  python studio_lock.py phone pair|on|off|list|forget|serve    Phone link (off until you pair a phone; PHONE-LINK.md)
  python studio_lock.py history [--days 14]   |   selftest   |   detect [--write]   |   add NAME   |   remove NAME
  python studio_lock.py down RESOURCE --why TEXT   |   up RESOURCE   |   reset-board   |   init
"""
import argparse
import collections
import datetime
import errno
import json
import math
import os
import re
import secrets
import shutil
import socket
import stat
import subprocess
import sys
import struct
import threading
import time
import uuid

__version__ = "4.0.0.dev"

BUSY = 75                     # EX_TEMPFAIL: busy now, try again later
MAX_WAIT_MINUTES = 60         # --wait never waits longer than this in one call
MAX_HOLD_MINUTES = 240        # a job books at most this long; split longer jobs
WAIT_STEP_SECONDS = 60
BUSY_CPU = 85                 # percent: no new job above this (light jobs aside)
PRESENT_BUSY_CPU = 70         # the same while the person is at the computer (Studio Lock 4)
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
    return os.path.abspath(os.path.expanduser(os.environ.get("STUDIO_LOCK_HOME") or "~/.studio-lock"))


def path(name):
    return os.path.join(home_dir(), name)


def pinned_reading(name):
    """A test's pinned reading (STUDIO_LOCK_FAKE_*), or None. Honored only with STUDIO_LOCK_TESTING=1 when the home
    and the board's folder both sit inside the system's temporary folder (or /dev/shm), never the person's own
    ~/.studio-lock or a shared board elsewhere (the kit's): an agent can't fake a reading (critical memory, a full
    card) that the shared guard, presence or bookings would act on, and a faked reading is never written to a guard,
    presence or board file outside a throwaway folder."""
    v = os.environ.get(name)
    if v is None or os.environ.get("STUDIO_LOCK_TESTING") != "1":
        return None
    import tempfile
    roots = [os.path.normcase(os.path.realpath(r)) for r in (tempfile.gettempdir(), "/dev/shm") if os.path.isdir(r)]
    default = os.path.normcase(os.path.realpath(os.path.expanduser("~/.studio-lock")))
    for d in (home_dir(), os.path.dirname(os.path.abspath(board_path()))):
        d = os.path.normcase(os.path.realpath(d))
        if d == default or not any(d.startswith(r.rstrip(os.sep) + os.sep) for r in roots):
            return None
    return v


def config_path(explicit=None):
    return explicit or os.environ.get("STUDIO_LOCK_CONFIG") or path("config.json")


def history_path():
    """The shared history. STUDIO_LOCK_HISTORY can point at another one, for example the internal kit's, so Studio
    Lock 4 starts out knowing every job that file already holds."""
    return os.environ.get("STUDIO_LOCK_HISTORY") or path("history.jsonl")


def row_norm(r):
    """A history row in Studio Lock's spelling: the internal kit writes "app" and "task_type"."""
    if isinstance(r, dict):
        if r.get("owner") is None and r.get("app") is not None:
            r["owner"] = r["app"]
        if r.get("type") is None and r.get("task_type") is not None:
            r["type"] = r["task_type"]
    return r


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


def local_text(s):
    """An ISO time as this computer's local time with its zone, e.g. "2026-12-20 09:00 EST (UTC-05:00)"."""
    t = parse_time(s)
    if t is None:
        return str(s)
    t = t.astimezone()
    off = t.strftime("%z")
    return "%s %s(UTC%s:%s)" % (t.strftime("%Y-%m-%d %H:%M"), (t.tzname() + " ") if t.tzname() and not
                                t.tzname().startswith(("+", "-")) else "", off[:3], off[3:])


def minutes_since(s):
    t = parse_time(s)
    return (now() - t).total_seconds() / 60 if t else None


def check_name(name):
    if not NAME_OK.match(name):
        sys.exit("studio_lock: %r is not a valid resource name (letters, numbers, dot, dash, underscore)" % name)
    return name


WIN_SYSTEM_TOOLS = {"taskkill": "System32", "typeperf": "System32", "schtasks": "System32",
                    "powershell": os.path.join("System32", "WindowsPowerShell", "v1.0")}


def exe(name):
    """A program's full path, or None. Windows runs a bare name from the current folder first, so there its own tools
    come from the Windows folder and anything else only from an absolute folder on PATH, never the current one."""
    if not IS_WIN:
        return shutil.which(name)
    root = os.environ.get("SystemRoot") or os.environ.get("windir") or r"C:\Windows"
    if name in WIN_SYSTEM_TOOLS:
        p = os.path.join(root, WIN_SYSTEM_TOOLS[name], name + ".exe")
        return p if os.path.isfile(p) else None
    here = os.path.normcase(os.path.realpath(os.getcwd()))
    for d in os.environ.get("PATH", "").split(os.pathsep):
        if not d or not os.path.isabs(d) or os.path.normcase(os.path.realpath(d)) == here:
            continue
        for ext in (".exe", ".com"):
            p = os.path.join(d, name + ext)
            if os.path.isfile(p):
                return p
    return None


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


def write_json(dest, data, readable=False):
    """Write a JSON file in one go (a temporary file, then a rename). Compact, except a file the person edits by hand
    (the config: `readable`)."""
    os.makedirs(os.path.dirname(dest) or ".", exist_ok=True)
    tmp = dest + ".tmp.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
    text = json.dumps(data, indent=1) if readable else json.dumps(data, separators=(",", ":"))
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            f.write(text)                               # this user's alone (0600)
        replace_retry(tmp, dest)
    except BaseException:
        try:
            os.remove(tmp)                              # a full disk leaves no half-written file behind
        except OSError:
            pass
        raise


def disk_full(e):
    return isinstance(e, OSError) and e.errno in (errno.ENOSPC, getattr(errno, "EDQUOT", errno.ENOSPC))


def disk_full_text(where=None):
    """What to tell the person when a file can't be written for lack of space: the disk, named, and its free space."""
    where = where or home_dir()
    try:
        free = shutil.disk_usage(where).free / 2 ** 30
        left = "%.2f GB free" % free
    except OSError:
        left = "no free space"
    return "the disk holding %s is full (%s); free some space there" % (where, left)


TMP_RE = re.compile(r"\.(tmp|new|aside)\.\d+\.[0-9a-f]{6}$")
TMP_SWEEP_SECONDS = 3600


def sweep_tmp():
    """Remove Studio Lock's own leftover temporary files (a write or lock cut short by a crash or a full disk) that are
    over an hour old, at most once an hour. Only names Studio Lock itself makes (FILE.tmp.PID.XXXXXX and the board
    lock's .new and .aside files), only in its own folder and beside the board."""
    mark = path("tmp-swept")
    try:
        if time.time() - os.path.getmtime(mark) < TMP_SWEEP_SECONDS:
            return 0
    except OSError:
        pass
    n = 0
    for d in {home_dir(), os.path.dirname(os.path.abspath(board_path()))}:
        try:
            names = os.listdir(d)
        except OSError:
            continue
        for x in names:
            p = os.path.join(d, x)
            try:
                if TMP_RE.search(x) and os.path.isfile(p) and time.time() - os.path.getmtime(p) > TMP_SWEEP_SECONDS:
                    os.remove(p)
                    n += 1
            except OSError:
                pass
    try:
        with open(mark, "w"):
            pass
    except OSError:
        pass
    return n


PRESENCE_CLAUSE = re.compile(r" \(you are at the computer, so more is kept for you\)|; you are at the computer, so new "
                             r"jobs wait above \d+%")
PRESENCE_WORDS = ("you are at the computer", "you are away", "keyboard or mouse", "camera or microphone",
                  "full-screen app")


REASON_KEYS = ("why", "timing_why", "explanation", "kept", "what")   # the fields of a log row that carry a reason
QUOTED_NAME = re.compile(r"'[^']*'|\"[^\"]*\"")                     # a job's name, shown quoted


def neutral(v):
    """A reason bound for a timestamped log, with nothing about the person being at the computer: a reason that is
    only about presence becomes the code "presence", and a presence note inside another reason is dropped. A job's
    quoted name is never taken for a presence note. The live reason (status, the ticket's current why) keeps the
    full text; the logs never become a timeline of the person."""
    if not isinstance(v, str):
        return v
    v = PRESENCE_CLAUSE.sub("", v)
    bare = QUOTED_NAME.sub("", v)
    return "presence" if any(w in bare for w in PRESENCE_WORDS) else v


HISTORY_SCHEMA = 1     # every history row says which row shape it has; readers must still take rows without it


def log_event(kind, **row):
    """One line in the shared history. Logging never breaks the lock."""
    row = {k: neutral(v) if k in REASON_KEYS else v for k, v in row.items()}
    row = dict({"time": iso(), "kind": kind, "host": socket.gethostname(), "v": __version__, "schema": HISTORY_SCHEMA},
               **row)
    if row.get("owner") is not None:                    # the kit's spelling, so its weekly summary counts v4 jobs
        row.setdefault("app", row["owner"])
        row.setdefault("resource", "pc")
    try:
        os.makedirs(home_dir(), exist_ok=True)
        with os.fdopen(os.open(history_path(), os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a",
                       encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
        if not os.environ.get("STUDIO_LOCK_HISTORY") and os.path.getsize(history_path()) > HISTORY_ROTATE_BYTES:
            rotate_history()                            # never another tool's history (the kit's): it isn't ours
    except OSError:
        pass


def read_history(days=None, tail_bytes=8_000_000):
    """The newest tail_bytes of the history, reaching into the previous file (history.jsonl.1) when needed."""
    rows, since = [], (now() - datetime.timedelta(days=days)) if days else None
    hp = history_path()
    try:
        main = os.path.getsize(hp)
    except OSError:
        main = 0
    for p, budget in ((hp + ".1", tail_bytes - main), (hp, tail_bytes)):
        if budget <= 0:
            continue
        try:
            with open(p, "rb") as f:
                f.seek(0, 2)
                size = f.tell()
                f.seek(max(0, size - budget))
                if size > budget:
                    f.readline()
                for line in f:
                    try:
                        r = row_norm(json.loads(line.decode("utf-8")))
                    except ValueError:
                        continue
                    t = parse_time(r.get("time"))
                    if since is None or (t and t >= since):
                        rows.append(r)
        except OSError:
            pass
    return rows


# ---------------------------------------------------------------- config and detection (from Studio Lock 1)

MACHINE_NUMBERS = {"cores": 1e-9, "memory_gb": 1e-9, "keep_cores": 0, "keep_memory_gb": 0}   # the lowest each may be


def raw_config(p):
    """The config file as written, or a clear message and exit 2 when it is broken or the wrong shape (`run` then
    runs the job unbooked: see main)."""
    try:
        with open(p, encoding="utf-8") as f:
            data = json.load(f)
    except FileNotFoundError:
        return {"auto_detect": True, "resources": {}}
    except ValueError as e:
        sys.exit("studio_lock: %s is not valid JSON (%s)" % (p, e))
    except OSError as e:
        sys.exit("studio_lock: %s can't be read (%s)" % (p, e))
    if not isinstance(data, dict):
        sys.exit("studio_lock: %s should hold one JSON object ({...}), not %s; fix it or move it aside" % (
            p, type(data).__name__))
    for k, kind in (("resources", dict), ("machine", dict)):
        if k in data and not isinstance(data[k], kind):
            sys.exit("studio_lock: in %s, \"%s\" should be %s; fix it or remove it" % (
                p, k, "an object ({...})" if kind is dict else "a list ([...])"))
    if any(not isinstance(v, dict) for v in (data.get("resources") or {}).values()):
        sys.exit("studio_lock: in %s, each entry of \"resources\" should be an object ({...})" % p)
    for k, v in (data.get("machine") or {}).items():
        if k in MACHINE_NUMBERS and not (isinstance(v, (int, float)) and not isinstance(v, bool) and
                                         math.isfinite(v) and v >= MACHINE_NUMBERS[k]):
            sys.exit("studio_lock: in %s, \"machine\".\"%s\" should be a number%s; fix it or remove it" % (
                p, k, " above 0" if MACHINE_NUMBERS[k] else " (0 or more)"))
    for name, r in (data.get("resources") or {}).items():
        procs = r.get("processes")
        if procs is not None and not (isinstance(procs, list) and all(isinstance(x, str) for x in procs)):
            sys.exit("studio_lock: in %s, \"processes\" of %r should be a list of words ([\"...\"]); fix it or remove "
                     "it" % (p, name))
    return data


def load_config(p):
    cfg = json.loads(json.dumps(DEFAULTS))
    cfg.update(raw_config(p))
    return cfg


def list_processes():
    """[(pid, parent pid, name and command line)], or [] if the list can't be read."""
    if IS_WIN:
        try:
            return _win_processes()
        except Exception as e:                          # any ctypes trouble: the slower PowerShell way still works
            log_event("process_list_fallback", why="%s: %s" % (type(e).__name__, e))
    try:
        if IS_WIN:
            ps = ("[Console]::OutputEncoding = [System.Text.Encoding]::UTF8; Get-CimInstance Win32_Process | "
                  "ForEach-Object { \"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name) $($_.CommandLine)\" }")
            out = subprocess.run([exe("powershell") or "powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True,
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


# ================================================================ Studio Lock 4: the Windows process list, no PowerShell
# Starting PowerShell costs one to three seconds on every claim, run and status. The process list comes straight from
# Windows instead (a Toolhelp snapshot, plus each command line from ntdll). PowerShell stays as the fallback.

_WIN = {}


def _win_api():
    """kernel32 and ntdll with their argument types set once. Every handle opened through them is closed again."""
    if _WIN:
        return _WIN
    import ctypes
    from ctypes import wintypes

    class ENTRY(ctypes.Structure):                      # PROCESSENTRY32W
        _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                    ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                    ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                    ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD),
                    ("szExeFile", ctypes.c_wchar * 260)]

    class USTR(ctypes.Structure):                       # UNICODE_STRING
        _fields_ = [("Length", wintypes.USHORT), ("MaximumLength", wintypes.USHORT), ("Buffer", ctypes.c_void_p)]

    class PMC(ctypes.Structure):                        # PROCESS_MEMORY_COUNTERS
        _fields_ = [("cb", wintypes.DWORD), ("PageFaultCount", wintypes.DWORD)] + [(n, ctypes.c_size_t) for n in (
            "PeakWorkingSetSize", "WorkingSetSize", "QuotaPeakPagedPoolUsage", "QuotaPagedPoolUsage",
            "QuotaPeakNonPagedPoolUsage", "QuotaNonPagedPoolUsage", "PagefileUsage", "PeakPagefileUsage")]
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    nt = ctypes.WinDLL("ntdll")
    H = wintypes.HANDLE
    for fn, args, res in ((k.CreateToolhelp32Snapshot, [wintypes.DWORD, wintypes.DWORD], H),
                          (k.Process32FirstW, [H, ctypes.POINTER(ENTRY)], wintypes.BOOL),
                          (k.Process32NextW, [H, ctypes.POINTER(ENTRY)], wintypes.BOOL),
                          (k.OpenProcess, [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD], H),
                          (k.CloseHandle, [H], wintypes.BOOL),
                          (k.TerminateProcess, [H, wintypes.UINT], wintypes.BOOL),
                          (k.K32GetProcessMemoryInfo, [H, ctypes.POINTER(PMC), wintypes.DWORD], wintypes.BOOL),
                          (k.QueryInformationJobObject, [H, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD,
                                                         ctypes.c_void_p], wintypes.BOOL),
                          (k.ReadProcessMemory, [H, ctypes.c_void_p, ctypes.c_void_p, ctypes.c_size_t,
                                                 ctypes.POINTER(ctypes.c_size_t)], wintypes.BOOL),
                          (k.OpenJobObjectW, [wintypes.DWORD, wintypes.BOOL, wintypes.LPCWSTR], H),
                          (k.IsProcessInJob, [H, H, ctypes.POINTER(wintypes.BOOL)], wintypes.BOOL),
                          (nt.NtQueryInformationProcess, [H, ctypes.c_int, ctypes.c_void_p, wintypes.ULONG,
                                                          ctypes.POINTER(wintypes.ULONG)], ctypes.c_long)):
        fn.argtypes, fn.restype = args, res
    _WIN.update(ctypes=ctypes, wintypes=wintypes, k=k, nt=nt, ENTRY=ENTRY, USTR=USTR, PMC=PMC)
    return _WIN


def _win_cmdline(pid):
    w = _win_api()
    ctypes, k, nt = w["ctypes"], w["k"], w["nt"]
    h = k.OpenProcess(0x1000, False, pid)               # PROCESS_QUERY_LIMITED_INFORMATION
    if not h:
        return ""
    try:
        need = w["wintypes"].ULONG(0)
        nt.NtQueryInformationProcess(h, 60, None, 0, ctypes.byref(need))  # 60: ProcessCommandLineInformation
        if not 0 < need.value <= 1 << 17:
            return ""
        buf = ctypes.create_string_buffer(need.value)
        if nt.NtQueryInformationProcess(h, 60, buf, need.value, ctypes.byref(need)) != 0:
            return ""
        u = w["USTR"].from_buffer(buf)
        return ctypes.wstring_at(u.Buffer, u.Length // 2) if u.Buffer else ""
    finally:
        k.CloseHandle(h)


def _win_snapshot():
    """[(pid, parent pid, program name)] from one Toolhelp snapshot."""
    w = _win_api()
    ctypes, k = w["ctypes"], w["k"]
    snap = k.CreateToolhelp32Snapshot(0x2, 0)           # TH32CS_SNAPPROCESS
    if snap in (None, 0, ctypes.c_void_p(-1).value):
        raise OSError("no process snapshot (error %d)" % ctypes.get_last_error())
    rows = []
    try:
        e = w["ENTRY"]()
        e.dwSize = ctypes.sizeof(e)
        ok = k.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            rows.append((int(e.th32ProcessID), int(e.th32ParentProcessID), e.szExeFile))
            ok = k.Process32NextW(snap, ctypes.byref(e))
    finally:
        k.CloseHandle(snap)
    if not rows:
        raise OSError("the process snapshot was empty")
    return rows


def _win_processes():
    return [(pid, ppid, ("%s %s" % (name, _win_cmdline(pid))).strip()) for pid, ppid, name in _win_snapshot()]


def _win_rss(pid):
    """A process's memory in use (working set) in GB, or None."""
    w = _win_api()
    ctypes, k = w["ctypes"], w["k"]
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        c = w["PMC"]()
        c.cb = ctypes.sizeof(c)
        return c.WorkingSetSize / 2 ** 30 if k.K32GetProcessMemoryInfo(h, ctypes.byref(c), c.cb) else None
    finally:
        k.CloseHandle(h)


def _win_job_pids(job):
    """The processes still inside a job object."""
    w = _win_api()
    ctypes, wt = w["ctypes"], w["wintypes"]

    size = 2048
    while True:
        class IDS(ctypes.Structure):                    # JOBOBJECT_BASIC_PROCESS_ID_LIST
            _fields_ = [("n", wt.DWORD), ("listed", wt.DWORD), ("ids", ctypes.c_size_t * size)]
        ids = IDS()
        ok = w["k"].QueryInformationJobObject(job, 3, ctypes.byref(ids), ctypes.sizeof(ids), None)
        if ok and ids.n <= size:
            return [int(x) for x in ids.ids[:min(ids.listed, size)]]
        if size >= 1 << 16 or (not ok and ctypes.get_last_error() != 234):   # 234: more data
            return [int(x) for x in ids.ids[:min(ids.listed, size)]] if ok else []
        size *= 4


def _win_environ(pid):
    """Windows: a process's environment block as text (from its process parameters), or "". 64-bit Python only."""
    w = _win_api()
    ctypes, k, nt = w["ctypes"], w["k"], w["nt"]
    if ctypes.sizeof(ctypes.c_void_p) != 8:
        return ""
    h = k.OpenProcess(0x1000 | 0x0010, False, int(pid))    # PROCESS_QUERY_LIMITED_INFORMATION, PROCESS_VM_READ
    if not h:
        return ""
    try:
        def read(addr, n):
            buf, got = ctypes.create_string_buffer(n), ctypes.c_size_t(0)
            if not addr or not k.ReadProcessMemory(h, ctypes.c_void_p(addr), buf, n, ctypes.byref(got)):
                return None
            return buf.raw[:got.value]

        def ptr(addr):
            b = read(addr, 8)
            return int.from_bytes(b, "little") if b and len(b) == 8 else 0
        info, size = (ctypes.c_void_p * 6)(), w["wintypes"].ULONG(0)    # PROCESS_BASIC_INFORMATION
        if nt.NtQueryInformationProcess(h, 0, info, ctypes.sizeof(info), ctypes.byref(size)) != 0:
            return ""
        params = ptr((info[1] or 0) + 0x20)            # PEB.ProcessParameters
        env, n = ptr(params + 0x80), ptr(params + 0x3F0)   # .Environment, .EnvironmentSize
        if not params or not env or not 0 < n <= 1 << 20:
            return ""
        data = read(env, n)
        return data.decode("utf-16-le", "replace") if data else ""
    finally:
        k.CloseHandle(h)


def _win_in_job(pid, name):
    """Windows: is the process inside the job object with this name (Studio Lock's, made for one job)?"""
    w = _win_api()
    k = w["k"]
    j = k.OpenJobObjectW(0x0004, False, name)          # JOB_OBJECT_QUERY
    if not j:
        return False
    try:
        h = k.OpenProcess(0x1000, False, int(pid))
        if not h:
            return False
        try:
            r = w["wintypes"].BOOL(0)
            return bool(k.IsProcessInJob(h, j, w["ctypes"].byref(r)) and r.value)
        finally:
            k.CloseHandle(h)
    finally:
        k.CloseHandle(j)


def _win_stop(pid):
    k = _win_api()["k"]
    h = k.OpenProcess(0x0001 | 0x1000, False, pid)      # PROCESS_TERMINATE
    if not h:
        return False
    try:
        return bool(k.TerminateProcess(h, 1))
    finally:
        k.CloseHandle(h)


def untracked_users(words, skip_pids=(), procs=None):
    """Running processes that match these words and that no booking accounts for. `procs`: a process list already
    read (one list for all of a job's resources)."""
    if not words:
        return []
    procs = list_processes() if procs is None else procs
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


def emulator_avd(serial):
    """A running Android emulator's AVD name (its stable name, unlike its port), or ""."""
    try:
        out = subprocess.run(["adb", "-s", serial, "emu", "avd", "name"], capture_output=True, text=True,
                             timeout=10).stdout.splitlines()
    except (OSError, subprocess.TimeoutExpired):
        return ""
    name = (out[0].strip() if out else "")
    return "" if name in ("", "OK") or name.startswith("KO") else name


def parse_simctl(out):
    """[(udid, name)] of the booted iOS Simulators, from `xcrun simctl list devices booted -j`."""
    try:
        data = json.loads(out or "{}").get("devices") or {}
    except (ValueError, AttributeError):
        return []
    return [(d["udid"], d.get("name") or "") for runtime in data.values() if isinstance(runtime, list)
            for d in runtime if isinstance(d, dict) and d.get("state") == "Booted" and d.get("udid")]


def simulators():
    if sys.platform != "darwin" or not shutil.which("xcrun"):
        return []
    try:
        out = subprocess.run(["xcrun", "simctl", "list", "devices", "booted", "-j"], capture_output=True, text=True,
                             timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return parse_simctl(out)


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


# ================================================================ Studio Lock 4: every connected device, found by itself
# Cameras, capture cards, microphones and audio interfaces, controllers, VR headsets, MIDI gear, printers and
# iPhones each become something agents can sign out, with no setup. Only what the system already provides is asked
# (no installs, no network). Names never carry a serial number or a person's name: the system's product name stays
# (shortened), and a short hash tells two of one model apart. The answer is cached for a few minutes, so a booking
# never waits for it, and any error means fewer devices (logged once), never a failed booking.

HW_CACHE_SECONDS = 300      # the system is asked at most this often (macOS system_profiler is slow)
HW_FORGET_SECONDS = 3 * 24 * 3600   # a device that stays gone this long is forgotten (never while it is booked)
HW_MAX = 40                 # a hub with dozens of pieces never floods the config
HW_ROOT = ""                # a prefix for /sys, /proc and /dev (tests point it at a made-up tree)
HW_LABELS = {"camera": "Camera", "capture-card": "Capture card", "audio": "Microphone or audio interface",
             "controller": "Game controller", "vr": "VR headset", "midi": "MIDI gear", "printer": "Printer",
             "iphone": "iPhone or iPad"}
_HW_VR = re.compile(r"oculus|meta quest|\bquest [23s]|\brift\b|valve index|\bvive\b|mixed reality|hololens|"
                    r"\bpico [0-9a-z]|psvr|\bhmd\b|\bvr headset", re.I)
_HW_VIRTUAL = re.compile(r"virtual|\bobs\b|snap camera|manycam|droidcam|epoccam|loopback|blackhole|soundflower|"
                         r"nvidia broadcast|voicemeeter|vb-audio|stereo mix|remote audio|dummy|\bcable (in|out)|"
                         r"steam streaming|phone link|your phone|v4l2|unknown|\bnull\b|hdmi|displayport|\bnvidia\b.*\baudio\b|wave link", re.I)
_HW_CAPTURE = re.compile(r"capture|cam ?link|avermedia|magewell|hd60|\bhdmi to usb|game ?bridge|"
                         r"video grabber|\bgc[0-9]{3}\b", re.I)
_HW_MIDI = re.compile(r"midi|launchpad|keystation|\bmpk\b|apc ?mini|\bpush [23]\b|maschine|\bnanokey|\blaunchkey",
                      re.I)
_HW_PAD = re.compile(r"gamepad|joystick|game ?controller|wireless controller|xbox|dualsense|dualshock|joy-?con|"
                     r"pro controller|8bitdo|hotas|flight stick|steam controller|stadia", re.I)
_HW_PRINTER = re.compile(r"printer|laserjet|officejet|deskjet|pixma|ecotank|workforce", re.I)
_HW_VPRINTER = re.compile(r"pdf|xps|onenote|\bfax\b|send to|snagit|adobe|microsoft|print to|\bvirtual\b|"
                          r"cloud print|root print|document writer", re.I)
_HW_CAMERA = re.compile(r"webcam|camera|facecam|\bc9[0-9]{2}\b|brio|\bnexigo\b|\bpcam\b", re.I)
_HW_AUDIO = re.compile(r"microphone|\bmic\b|audio interface|scarlett|focusrite|\byeti\b|podcaster|\bumc|presonus|"
                       r"audient|\bmotu\b|usb audio|line in", re.I)


def _hw_load():
    try:
        with open(path("hardware.json"), encoding="utf-8") as f:
            c = json.load(f)
        return c if isinstance(c, dict) else {}
    except (OSError, ValueError):
        return {}


def _hw_salt():
    """A random tag made once for this computer and kept in hardware.json, so a stored hash can't be matched against
    a serial number (or the same device on another computer)."""
    salt = _hw_load().get("salt")
    if not (isinstance(salt, str) and salt):
        salt = secrets.token_hex(8)
        c = _hw_load()
        c["salt"] = salt
        try:
            write_json(path("hardware.json"), c)
        except OSError:
            pass
    return salt


def hw_hash(text, n=8, salt=None):
    """A short, one-way tag for a serial number or an instance id: the name stays stable, the serial never shows."""
    import hashlib
    salt = _hw_salt() if salt is None else salt
    return hashlib.sha256((salt + "|" + str(text)).encode("utf-8", "replace")).hexdigest()[:n]


_HW_POSSESSIVE = re.compile(r"^[^\W\d_][\w.-]*'s?$", re.I)
_HW_PRODUCT_WORDS = {"usb", "hd", "pro", "wireless", "bluetooth", "stereo", "mono", "mini", "plus", "max", "air",
                     "audio", "video", "hdmi", "xlr", "line", "digital", "analog", "array", "internal"}
_HW_NO_NAME = {"the", "pro", "usb", "mic", "hd", "cam", "pad", "air", "max", "audio", "camera", "microphone"}


def _hw_secret_words():
    """The computer's name and the account's name, as separate lowercase words (a name with a space is two)."""
    words = set()
    texts = [socket.gethostname()]
    try:
        import getpass
        texts.append(getpass.getuser())
    except Exception:
        pass
    for t in texts:
        words |= {w.lower() for w in re.split(r"[^0-9A-Za-z]+", str(t)) if len(w) > 2}
    return {w for w in words if w not in _HW_NO_NAME}


def _hw_product_like(word):
    low = word.lower()
    return bool(re.search(r"\d", word) or low in _HW_PRODUCT_WORDS or any(r.search(low) for r in (
        _HW_VR, _HW_CAPTURE, _HW_MIDI, _HW_PAD, _HW_PRINTER, _HW_CAMERA, _HW_AUDIO)))


def hw_product(name, kind=None):
    """A product name fit to store and show: no person's name (everything up to a possessive, "de Lamya" tails, a
    lone word in parentheses that isn't a product word, the account's and the computer's words), no serial-like
    words (long digit runs, SN and # with what follows), no brand symbols, a limited length. A phone or tablet is
    named by its model only."""
    name = str(name or "").replace("\u2019", "'")
    name = re.sub(r"\((r|tm|c)\)", "", name, flags=re.I)
    name = re.sub(r"\(\s*([^()\s]+)\s*\)", lambda m: m.group(0) if _hw_product_like(m.group(1)) else "", name)
    m = re.match(r"^\s*(microphone|mic|line in|headset|headphones|speakers|input|digital audio( \(s/pdif\))?)\s*"
                 r"\((.+)\)\s*$", name, re.I)
    if m:
        name = m.group(3)                               # "Microphone (USB Audio Device)": the product is inside
    if kind == "iphone" or re.match(r"^\s*(apple\s+)?(iphone|ipad)\b", name, re.I):
        name = re.sub(r"\(.*?\)", "", name)
        m = re.search(r"(iphone|ipad)[\w ]*", name, re.I)
        name = m.group(0) if m else "iPhone"
        name = re.sub(r"\s+(de|von|di|du|van)\s.*$", "", name, flags=re.I)
    name = re.sub(r"\s+(de|von|di|du|van|der|da|del)\s+[A-Z]\S*.*$", "", name)
    toks = name.split()
    for i, w in enumerate(toks):                        # drop everything up to and with a possessive
        if _HW_POSSESSIVE.match(w.strip("()[],;:\"")) and len(w) > 2:
            toks = toks[i + 1:] or toks[:i]
            break
    secret = _hw_secret_words()
    words = []
    for w in toks:
        bare = w.strip("()[],;:\"")
        low = bare.lower()
        if re.fullmatch(r"(sn|s/n|serial)[:#]?", low) or low.startswith("#") or re.match(r"(sn|s/n)[:#]\w", low):
            break                                       # a serial number label: it and what follows
        if low in secret or any(x in low for x in secret if len(x) > 3):
            continue
        if re.search(r"\d{6,}", bare):
            continue
        if len(bare) >= 8 and re.search(r"\d", bare) and re.search(r"[a-z]", bare, re.I) and \
                re.fullmatch(r"[0-9a-zA-Z_{}-]+", bare):
            continue                                    # a serial number or an id
        if re.fullmatch(r"[0-9a-fA-F:-]{12,}", bare):
            continue
        words.append(bare)
    return " ".join(words).strip()[:40]


def hw_kind(name, hint="", allow=None):
    """The kind a thing is (camera, capture-card, audio, controller, vr, midi, printer, iphone), or None. `hint` is
    what the place it was found says (camera, audio, hid, printer, midi, joystick, usb). A virtual thing is never
    any kind: that check comes first."""
    low = str(name or "").lower()
    if not low.strip() or _HW_VIRTUAL.search(low):
        return None
    kind = None
    if _HW_VR.search(low):
        kind = "vr"
    elif hint == "printer":
        kind = None if _HW_VPRINTER.search(low) else "printer"
    elif re.match(r"(apple\s+)?(iphone|ipad)\b", low):
        kind = "iphone"
    elif hint == "midi" or _HW_MIDI.search(low):
        kind = "midi"
    elif hint == "joystick":
        kind = "controller"
    elif hint == "hid":
        kind = "controller" if _HW_PAD.search(low) else None
    elif hint in ("camera", "video"):
        kind = "capture-card" if _HW_CAPTURE.search(low) else "camera"
    elif _HW_CAPTURE.search(low):
        kind = "capture-card"
    elif hint == "audio":
        kind = "audio"
    elif _HW_PAD.search(low):
        kind = "controller"
    elif _HW_PRINTER.search(low) and not _HW_VPRINTER.search(low):
        kind = "printer"
    elif _HW_CAMERA.search(low):
        kind = "camera"
    elif _HW_AUDIO.search(low):
        kind = "audio"
    return kind if kind and (allow is None or kind in allow) else None


def _hw_read(p, limit=300):
    try:
        with open(HW_ROOT + p, encoding="utf-8", errors="replace") as f:
            return f.read(limit).strip()
    except OSError:
        return ""


def _hw_ls(p):
    try:
        return sorted(os.listdir(HW_ROOT + p))
    except OSError:
        return []


def _hw_usb_up(start):
    """The USB device folder that holds this one (the folder with an idVendor file), or None."""
    d = os.path.realpath(start)
    for _ in range(6):
        if os.path.isfile(os.path.join(d, "idVendor")):
            return d
        d = os.path.dirname(d)
    return None


def _hw_usb_id(usb):
    """What tells this USB device apart: its serial when it has one, else where it is plugged in."""
    serial = ""
    try:
        with open(os.path.join(usb, "serial"), encoding="utf-8", errors="replace") as f:
            serial = f.read(80).strip()
    except OSError:
        pass
    ids = [""]
    for k in ("idVendor", "idProduct"):
        try:
            with open(os.path.join(usb, k), encoding="utf-8") as f:
                ids.append(f.read(8).strip())
        except OSError:
            pass
    return "usb:%s:%s" % (":".join(ids), serial or os.path.basename(usb))


def _hw_linux():
    out = []
    for n in _hw_ls("/sys/class/video4linux"):                  # cameras and capture cards
        base = "/sys/class/video4linux/" + n
        name = _hw_read(base + "/name")
        if _hw_read(base + "/index") not in ("", "0") or "metadata" in name.lower():
            continue
        usb = _hw_usb_up(HW_ROOT + base + "/device")
        if not usb and not (_HW_CAMERA.search(name) or _HW_CAPTURE.search(name)):
            continue                                            # a decoder or an image processor, not a camera
        kind = hw_kind(name, "camera")
        if kind:
            out.append({"kind": kind, "name": name, "id": _hw_usb_id(usb) if usb else "v4l:" + name + n, "rank": 0})
    cards = {}
    for line in _hw_read("/proc/asound/cards", 20000).splitlines():
        m = re.match(r"^\s*(\d+)\s+\[(\S+)\s*\]:\s+\S+\s+-\s+(.*)$", line)
        if m:
            cards[m.group(1)] = (m.group(2), m.group(3).strip())
    for num, (cid, name) in sorted(cards.items()):             # sound cards (microphones, audio interfaces)
        kind = hw_kind(name, "audio")
        if not kind or kind == "midi":
            continue
        usb = _hw_usb_up(HW_ROOT + "/sys/class/sound/card%s/device" % num)
        out.append({"kind": kind, "name": name, "id": _hw_usb_id(usb) if usb else "card:" + cid, "rank": 1})
    midi_cards = set()
    for n in _hw_ls("/dev/snd"):                                # MIDI ports
        m = re.match(r"^midiC(\d+)D\d+$", n)
        if m and m.group(1) in cards and m.group(1) not in midi_cards:
            midi_cards.add(m.group(1))
            usb = _hw_usb_up(HW_ROOT + "/sys/class/sound/card%s/device" % m.group(1))
            name = cards[m.group(1)][1]
            if not _HW_VIRTUAL.search(name):
                out.append({"kind": "midi", "name": name, "rank": 1,
                            "id": _hw_usb_id(usb) if usb else "midi:" + cards[m.group(1)][0]})
    for n in _hw_ls("/sys/class/input"):                        # controllers
        if re.match(r"^js\d+$", n):
            base = "/sys/class/input/%s/device" % n
            name = _hw_read(base + "/name")
            kind = hw_kind(name, "joystick")
            if kind:
                out.append({"kind": kind, "name": name, "id": "js:" + (_hw_read(base + "/uniq") or
                                                                        _hw_read(base + "/phys") or name)})
    for n in _hw_ls("/sys/bus/usb/devices"):                    # VR headsets, iPhones, printers
        base = "/sys/bus/usb/devices/" + n
        if ":" in n or not _hw_read(base + "/idVendor"):
            continue
        name = _hw_read(base + "/product")
        kind = hw_kind(name, "usb", allow=("vr", "iphone"))
        if not kind:
            hint = any(_hw_read(base + "/" + i + "/bInterfaceClass") == "07"
                       for i in _hw_ls("/sys/bus/usb/devices") if i.startswith(n + ":"))
            kind = hw_kind(name or "printer", "printer") if hint else None
        if kind:
            out.append({"kind": kind, "name": name or kind,
                        "id": _hw_usb_id(os.path.realpath(HW_ROOT + base))})
    return out


def _hw_json(cmd, timeout):
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=timeout)
    return json.loads(r.stdout or "{}")


def parse_devicectl(data):
    """[(model, id)] of the iPhones and iPads that `xcrun devicectl list devices` says are connected now."""
    found = []
    try:
        devices = data["result"]["devices"]
    except (KeyError, TypeError):
        return found
    for d in devices if isinstance(devices, list) else []:
        if not isinstance(d, dict):
            continue
        hw, cp = d.get("hardwareProperties") or {}, d.get("connectionProperties") or {}
        if cp.get("tunnelState") != "connected" or hw.get("reality") not in (None, "physical") or \
                hw.get("deviceType") not in (None, "iPhone", "iPad"):
            continue
        found.append((hw.get("marketingName") or hw.get("productType") or hw.get("deviceType") or "iPhone",
                      hw.get("udid") or d.get("identifier") or ""))   # never the name the person gave the phone
    return found


def parse_profiler(data, with_iphones=True):
    """Raw devices from `system_profiler -json SPCameraDataType SPAudioDataType SPUSBDataType` (macOS)."""
    out = []
    for c in data.get("SPCameraDataType") or []:
        if isinstance(c, dict) and hw_kind(c.get("_name"), "camera"):
            out.append({"kind": hw_kind(c.get("_name"), "camera"), "name": c.get("_name"), "rank": 0,
                        "id": "cam:" + str(c.get("spcamera_unique-id") or c.get("_name")),
                        "group": "cam:" + str(c.get("spcamera_unique-id") or c.get("_name"))})
    cams = [d for d in out if d["kind"] in ("camera", "capture-card")]
    for group in data.get("SPAudioDataType") or []:
        for it in (group.get("_items") or []) if isinstance(group, dict) else []:
            if not isinstance(it, dict):
                continue
            transport = str(it.get("coreaudio_device_transport", "")).lower()
            usb = "usb" in transport
            if "continuity" in transport or "airplay" in transport:
                continue                                # a phone's microphone borrowed over the air, not a device
            if it.get("coreaudio_device_input") or usb:
                kind = hw_kind(it.get("_name"), "audio")
                if kind and kind != "midi" or (kind == "midi" and usb):
                    same = [d for d in cams if slug(d["name"]) == slug(str(it.get("_name")))]
                    out.append({"kind": kind, "name": it.get("_name"), "id": "audio:" + str(it.get("_name")),
                                "rank": 1,                  # joins a camera only when exactly one has this name
                                "group": same[0]["group"] if len(same) == 1 else "audio:" + str(it.get("_name"))})

    def walk(items):
        for it in items or []:
            if not isinstance(it, dict):
                continue
            name = str(it.get("_name") or "")
            if not re.search(r"hub|root|host controller|bluetooth|internal|apple", name, re.I) or \
                    name.lower().startswith(("iphone", "ipad")):
                kind = hw_kind(name, "usb", allow=("vr", "iphone", "printer", "controller", "midi") if
                               with_iphones else ("vr", "printer", "controller", "midi"))
                if kind:                                # SPUSBHostDataType (macOS 26) names some fields differently
                    gid = "usb:%s:%s" % (it.get("vendor_id") or it.get("USB Vendor ID") or "",
                                         it.get("serial_num") or it.get("serial_number") or it.get("location_id")
                                         or name)
                    out.append({"kind": kind, "name": name, "id": gid, "rank": 2, "group": gid})
            walk(it.get("_items"))
    for key in ("SPUSBDataType", "SPUSBHostDataType"):
        walk(data.get(key))
    return out


def _hw_mac():
    sp = shutil.which("system_profiler") or "/usr/sbin/system_profiler"
    types = ["SPCameraDataType", "SPAudioDataType", "SPUSBDataType", "SPUSBHostDataType"]
    try:                                                # macOS 26 reports USB under SPUSBHostDataType
        data = _hw_json([sp, "-json"] + types, 25)
    except (ValueError, OSError):
        data = {}
    if not data:                                        # an older macOS may refuse the name it doesn't know
        data = _hw_json([sp, "-json"] + types[:3], 25)
    phones = []
    xcrun = shutil.which("xcrun")
    if xcrun:
        tmp = path("devicectl.json")
        try:
            os.makedirs(home_dir(), exist_ok=True)
            subprocess.run([xcrun, "devicectl", "list", "devices", "--json-output", tmp], capture_output=True,
                           timeout=15)
            with open(tmp, encoding="utf-8") as f:
                phones = parse_devicectl(json.load(f))
        except (OSError, ValueError, subprocess.TimeoutExpired):
            phones = []
        finally:
            try:
                os.remove(tmp)
            except OSError:
                pass
    out = parse_profiler(data, with_iphones=not phones)
    out += [{"kind": "iphone", "name": model, "id": "ios:" + udid, "rank": 0} for model, udid in phones]
    return out


WIN_RANKS = {"camera": 0, "image": 1, "audioendpoint": 0, "media": 1, "xnacomposite": 0, "xboxcomposite": 0,
             "xboxgip": 0, "xusb22": 0, "hidclass": 1, "printer": 0, "printqueue": 1}


def pnp_group(container, inst, parent=""):
    """What one physical device is called across its several Windows entries: its container id (the same for the
    camera, the microphone and the controller of one unit), else its USB vendor and product, else itself."""
    if container and not re.match(r"^\{?0{8}-", str(container)):
        return "c:" + str(container).lower()
    if parent and parent.upper().startswith(("USB\\", "BTHENUM", "BTH\\")):      # the unit's own device node
        return "p:" + str(parent)
    m = re.search(r"VID_([0-9A-F]{4})&PID_([0-9A-F]{4})", str(inst).upper())
    return "v:%s%s" % m.groups() if m else "i:" + str(inst)


def classify_pnp(rows):
    """Raw devices from Windows' list of present devices: rows of (class name, name, instance id[, container id]).
    One physical unit gives one device (see hw_pick): a webcam with a microphone is one camera."""
    out = []
    rows = [tuple(r) for r in rows]
    for row in rows:
        cls, name, inst = row[:3]
        cont = row[3] if len(row) > 3 else ""
        parent = row[4] if len(row) > 4 else ""
        c, up = str(cls or "").lower(), str(inst or "").upper()
        low = name.lower()
        kind = None
        if c == "camera":
            kind = hw_kind(name, "camera")
        elif c == "image":                              # scanners and still cameras: only if it says it is a camera
            kind = hw_kind(name, "camera") if _HW_CAMERA.search(low) or _HW_CAPTURE.search(low) else None
        elif c == "audioendpoint":
            kind = hw_kind(name, "audio") if re.search(r"microphone|\bmic\b|line in|\binput\b", low) else None
        elif c == "media":
            kind = hw_kind(name, "audio") if up.startswith(("USB\\", "BTH")) else \
                ("midi" if _HW_MIDI.search(low) and not _HW_VIRTUAL.search(low) else None)
        elif c in ("hidclass", "xboxcomposite", "xnacomposite", "xboxgip", "xusb22"):
            kind = hw_kind(name, "joystick" if c != "hidclass" else "hid")
        elif c == "printqueue":
            kind = hw_kind(name, "printer")                # (its own printer shares its container: one device)
        elif c == "printer":
            kind = hw_kind(name, "printer")
        elif up.startswith(("USB\\", "BTHENUM", "HID\\")):
            kind = hw_kind(name, "usb", allow=("vr", "iphone"))
        if kind:
            rank = WIN_RANKS.get(c, 2) + (3 if re.match(r"hid-compliant", low) else 0)   # a named pad beats a generic
            out.append({"kind": kind, "name": name, "id": "pnp:" + str(inst), "rank": rank,
                        "group": pnp_group(cont, inst, parent)})
    return out


KIND_ORDER = ("vr", "iphone", "capture-card", "camera", "printer", "controller", "audio", "midi")


def hw_pick(raw):
    """One device for each physical unit. A unit that shows up as several things (a webcam is a camera and a
    microphone; an audio interface is sound and MIDI; a wired Xbox pad is three entries) is booked as one: the
    kind that comes first in KIND_ORDER, from its best entry. Two agents can't take the same unit."""
    groups = {}
    for r in raw:
        groups.setdefault(r.get("group") or r["id"], []).append(r)
    return [dict(min(items, key=lambda r: (KIND_ORDER.index(r["kind"]), r.get("rank", 0), r["name"])), group=g)
            for g, items in groups.items()]


_SETUP = {}


def _win_setup():
    """setupapi and its types, made once per process: a ctypes pointer type is kept for good, so making one on
    every look would grow a long-lived dashboard by a little each time."""
    if _SETUP:
        return _SETUP
    import ctypes
    from ctypes import wintypes

    class DEVINFO(ctypes.Structure):
        _fields_ = [("cbSize", wintypes.DWORD), ("ClassGuid", ctypes.c_ubyte * 16), ("DevInst", wintypes.DWORD),
                    ("Reserved", ctypes.c_void_p)]
    P = ctypes.POINTER(DEVINFO)
    sa = ctypes.WinDLL("setupapi", use_last_error=True)
    sa.SetupDiGetClassDevsW.restype = ctypes.c_void_p
    sa.SetupDiGetClassDevsW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR, ctypes.c_void_p, wintypes.DWORD]
    sa.SetupDiEnumDeviceInfo.argtypes = [ctypes.c_void_p, wintypes.DWORD, P]
    sa.SetupDiEnumDeviceInfo.restype = wintypes.BOOL
    sa.SetupDiGetDeviceRegistryPropertyW.argtypes = [ctypes.c_void_p, P, wintypes.DWORD,
                                                     ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p,
                                                     wintypes.DWORD, ctypes.POINTER(wintypes.DWORD)]
    sa.SetupDiGetDeviceRegistryPropertyW.restype = wintypes.BOOL
    sa.SetupDiGetDeviceInstanceIdW.argtypes = [ctypes.c_void_p, P, wintypes.LPWSTR, wintypes.DWORD,
                                               ctypes.POINTER(wintypes.DWORD)]
    sa.SetupDiGetDeviceInstanceIdW.restype = wintypes.BOOL
    sa.SetupDiDestroyDeviceInfoList.argtypes = [ctypes.c_void_p]
    cm = ctypes.WinDLL("cfgmgr32")
    cm.CM_Get_Parent.argtypes = [ctypes.POINTER(wintypes.DWORD), wintypes.DWORD, wintypes.ULONG]
    cm.CM_Get_Parent.restype = wintypes.DWORD
    cm.CM_Get_Device_IDW.argtypes = [wintypes.DWORD, wintypes.LPWSTR, wintypes.ULONG, wintypes.ULONG]
    cm.CM_Get_Device_IDW.restype = wintypes.DWORD
    _SETUP.update(sa=sa, DEVINFO=DEVINFO, P=P, cm=cm)
    return _SETUP


def _win_pnp_rows():
    """(class, name, instance id, container id) of every device that is present now, straight from Windows' setup
    API (a few milliseconds, no PowerShell, the same in every language)."""
    import ctypes
    from ctypes import wintypes
    api = _win_setup()
    sa, DEVINFO, cm = api["sa"], api["DEVINFO"], api["cm"]
    h = sa.SetupDiGetClassDevsW(None, None, None, 0x2 | 0x4)       # DIGCF_PRESENT | DIGCF_ALLCLASSES
    if h is None or h == ctypes.c_void_p(-1).value:
        raise OSError("the device list can't be opened (%s)" % ctypes.get_last_error())
    rows = []
    buf, need, kind = ctypes.create_string_buffer(1024), wintypes.DWORD(0), wintypes.DWORD(0)
    inst, pid_buf, par = ctypes.create_unicode_buffer(300), ctypes.create_unicode_buffer(300), wintypes.DWORD(0)
    try:
        di = DEVINFO()
        di.cbSize = ctypes.sizeof(DEVINFO)
        i = 0
        while i < 4000 and sa.SetupDiEnumDeviceInfo(h, i, ctypes.byref(di)):
            i += 1

            def prop(code):
                if not sa.SetupDiGetDeviceRegistryPropertyW(h, ctypes.byref(di), code, ctypes.byref(kind), buf,
                                                            1024, ctypes.byref(need)):
                    return ""
                return buf.raw[:min(need.value, 1024)].decode("utf-16-le", "replace").split("\x00")[0]
            if not sa.SetupDiGetDeviceInstanceIdW(h, ctypes.byref(di), inst, 300, None):
                continue                                            # no id: nothing to tell it apart by
            name = prop(0xC) or prop(0x0)                           # friendly name, else the description
            if name:
                parent = ""
                if cm.CM_Get_Parent(ctypes.byref(par), di.DevInst, 0) == 0 and \
                        cm.CM_Get_Device_IDW(par, pid_buf, 300, 0) == 0:
                    parent = pid_buf.value
                rows.append((prop(0x7), name, inst.value, prop(0x24), parent))   # class, container id, parent
    finally:
        sa.SetupDiDestroyDeviceInfoList(h)
    return rows


def parse_pnputil(text):
    """The same rows from `pnputil /enum-devices /connected` (English labels only; other languages give none)."""
    rows = []
    for block in re.split(r"\r?\n\s*\r?\n", text or ""):
        f = dict(m.groups() for m in re.finditer(r"^\s*([A-Za-z ]+):\s+(.*?)\s*$", block, re.M))
        if f.get("Instance ID") and (f.get("Device Description") or f.get("Friendly Name")):
            rows.append((f.get("Class Name", ""), f.get("Friendly Name") or f.get("Device Description"),
                         f["Instance ID"]))
    return rows


def _hw_windows():
    try:
        rows = _win_pnp_rows()
    except Exception as e:                                  # the slower built-in tool still works
        log_event("hardware_fallback", why="%s: %s" % (type(e).__name__, e))
        r = subprocess.run([exe("pnputil") or "pnputil", "/enum-devices", "/connected"], capture_output=True,
                           text=True, encoding="utf-8", errors="replace", timeout=20)
        rows = parse_pnputil(r.stdout)
    return classify_pnp(rows)


def _hw_cache():
    c = _hw_load()
    return c if c.get("os") == sys.platform else {}


HW_STATE = {"ok": False}                    # the last look: did it work (False when there has been none)
HW_LOCK_STALE = 90                          # a scan lock older than this (seconds) is a scan that died


def _hw_lock():
    """True when this process may scan (one at a time across processes), else False. The lock file is removed by
    hw_unlock; one left by a dead process is taken over after HW_LOCK_STALE seconds."""
    lp = path("hardware.lock")
    for _ in range(2):
        try:
            os.makedirs(home_dir(), exist_ok=True)
            os.close(os.open(lp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600))
            return True
        except FileExistsError:
            try:
                if time.time() - os.path.getmtime(lp) > HW_LOCK_STALE:
                    os.remove(lp)
                    continue
            except OSError:
                pass
            return False
        except OSError:
            return True                                     # can't lock (a read-only home): look anyway
    return False


def _hw_unlock():
    try:
        os.remove(path("hardware.lock"))
    except OSError:
        pass


def hw_scan(fresh=False, scan=True):
    """The devices to list: [{"kind", "name", "hid"}]. With scan=False (claim, run and start) only what the last
    look found is read, never a new look. A look is made at most every HW_CACHE_SECONDS (one process at a time); an
    error keeps the last answer (or none) and is logged once."""
    if os.environ.get("STUDIO_LOCK_NO_HARDWARE"):
        HW_STATE["ok"] = False
        return []
    cache = _hw_cache()
    due = fresh or not (0 <= time.time() - (cache.get("at") or 0) < HW_CACHE_SECONDS)
    if not (scan and due) or not _hw_lock():
        HW_STATE["ok"] = bool(cache.get("at")) and not cache.get("err")
        return cache.get("found") or []
    try:
        salt = _hw_salt()
        try:
            raw = (_hw_mac if sys.platform == "darwin" else _hw_windows if IS_WIN else _hw_linux)()
            found, have = [], set()
            for r in hw_pick(raw):
                hid = hw_hash(r.get("group") or r["id"], salt=salt)
                if hid not in have and r.get("name"):
                    have.add(hid)
                    found.append({"kind": r["kind"], "name": hw_product(r["name"], r["kind"]) or HW_LABELS[r["kind"]],
                                  "hid": hid})
            found = sorted(found, key=lambda x: (x["kind"], x["name"], x["hid"]))[:HW_MAX]
            err = None
        except Exception as e:
            found, err = cache.get("found") or [], "%s: %s" % (type(e).__name__, e)
            if cache.get("err") != err[:200]:
                log_event("hardware_skipped", why=err[:200])
        c = _hw_load()
        c.update(os=sys.platform, at=time.time(), found=found, err=(err or "")[:200] or None, salt=salt)
        try:
            write_json(path("hardware.json"), c)
        except OSError:
            pass
        HW_STATE["ok"] = not err
        return found
    finally:
        _hw_unlock()


def hardware_devices(fresh=False, scan=True):
    """{resource name: config entry} of every connected device of the kinds above. A name is the kind and the
    product (camera-logitech-c920); two of one model get a short hash each (camera-logitech-c920-3fa9)."""
    found = hw_scan(fresh, scan)
    base = {}
    for d in found:
        base.setdefault(d["kind"] + "-" + slug(d["name"]), []).append(d)
    out = {}
    for b, ds in base.items():
        for d in ds:
            name = b if len(ds) == 1 else "%s-%s" % (b, d["hid"][:4])
            out[name] = {"note": "%s (%s)." % (HW_LABELS[d["kind"]], d["name"]), "auto": True, "hw": d["kind"],
                         "hw_id": d["hid"]}
    return out


def hardware_connected(entry):
    """Is this found device connected, by the last look? None when there has been no look (or it failed)."""
    c = _hw_cache()
    if not c.get("at") or c.get("err"):
        return None
    return entry.get("hw_id") in {d.get("hid") for d in c.get("found") or []}


HW_GAP_CAP = 3600           # one look counts at most this much missing time, however long the computer was off


def forget_gone(res, present, protect):
    """Names of found-by-itself devices (config entries marked auto with an "hw" kind) that have been missing
    longer than HW_FORGET_SECONDS and are not booked or waited for (`protect`). Missing time is added up only
    across looks that worked, and each look adds at most HW_GAP_CAP: a computer that was off for days forgets
    nothing at its first look."""
    c = _hw_cache()
    if not c.get("at") or c.get("err"):
        return []
    if not _hw_lock():                                  # another process is looking or counting: not now
        return []
    try:
        return _forget_counted(c, res, present, protect)
    finally:
        _hw_unlock()


def _forget_counted(c, res, present, protect):
    missing, prev = c.get("missing") or {}, c.get("counted_at")
    if prev is None or c["at"] > prev:
        step = 0 if prev is None else min(max(0.0, c["at"] - prev), HW_GAP_CAP)
        keep = {}
        for name, e in res.items():
            if e.get("auto") and e.get("hw"):
                if name not in present:
                    keep[name] = (missing.get(name) or 0) + step
        missing = keep
        c.update(missing=missing, counted_at=c["at"])
        try:
            write_json(path("hardware.json"), c)
        except OSError:
            pass
    return [n for n, e in res.items() if e.get("auto") and e.get("hw") and n not in present and n not in protect
            and (missing.get(n) or 0) > HW_FORGET_SECONDS]


def detect(fresh=False, hardware=True, scan=True):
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
        if serial.startswith("emulator-"):              # a running Android emulator: one job at a time, like a phone
            avd = emulator_avd(serial)                  # named by its AVD (stable; two emulators share a model)
            found["emulator-" + slug(avd or serial)] = {"note": "Android emulator (%s)." % (avd or model or serial),
                                                       "adb_serial": serial, "auto": True}
            continue
        found["phone-" + slug(model or serial)] = {"note": "Android device over adb (%s)." % (model or serial),
                                                   "adb_serial": serial, "auto": True}
    for udid, name in simulators():
        found["simulator-%s-%s" % (slug(name or "device")[:30], slug(udid[:8]))] = {
            "note": "iOS Simulator (%s, %s)." % (name or "device", udid), "sim_udid": udid, "auto": True}
    for udid in (ios_devices() if not hardware or os.environ.get("STUDIO_LOCK_NO_HARDWARE") else []):
        found["ios-" + slug(udid[-8:])] = {"note": "iPhone or iPad (%s)." % udid, "ios_udid": udid, "auto": True}
    if hardware:
        try:
            for name, entry in hardware_devices(fresh, scan).items():
                found.setdefault(name, entry)
        except Exception as e:                          # fewer devices, never a failed booking
            log_event("hardware_skipped", why="%s: %s" % (type(e).__name__, e))
    return found


DETECT_EVERY_SECONDS = 600     # status, claim, run and start look for new tools and devices at most this often


def detect_due(cp, who=""):
    """True when it's time to look for new tools and devices for this config (and the time is noted now). Each
    config file has its own clock (the default one keeps the name detected.stamp), and `who` gives a command its own
    (status looks at the hardware and keeps the plain clock; claim, run and start never do)."""
    import hashlib
    cp = os.path.abspath(cp)
    name = "detected" + ("" if cp == os.path.abspath(path("config.json")) else "-" +
                         hashlib.sha256(cp.encode("utf-8", "replace")).hexdigest()[:8]) + \
        ("-" + who if who else "") + ".stamp"
    stamp = path(name)
    try:
        with open(stamp, encoding="utf-8") as f:
            same = f.read() == cp
        if same and -2 <= time.time() - os.path.getmtime(stamp) < DETECT_EVERY_SECONDS:   # -2: on Windows with
            #   Python 3.8 the clock moves in 16 ms steps while file times are exact, so a fresh stamp can look newer
            return False
    except OSError:
        pass
    try:
        os.makedirs(home_dir(), exist_ok=True)
        with open(stamp, "w", encoding="utf-8") as f:
            f.write(cp)
    except OSError:
        pass
    return True


def merge_detected(p, quiet=False, fresh=False, scan=True):
    """Add newly found tools and devices. Never changes an entry you wrote yourself. The only thing it ever removes
    is a device it found by itself (a camera, a controller...) that has been missing for days and is not booked.
    A found device keeps the name it was first given (matched by its hashed id), however many like it come later.
    `scan` False reads only the last hardware look (claim, run and start never wait for one)."""
    data = raw_config(p)
    res = data.setdefault("resources", {})
    added, grown = [], []
    hw_on = data.get("detect_hardware", True) is not False
    found = detect(fresh=fresh, hardware=hw_on, scan=scan)
    ignored = set(data.get("ignored_hw") or [])
    by_id = {e["hw_id"]: n for n, e in res.items() if e.get("auto") and e.get("hw_id")}
    found_ids = {e["hw_id"] for e in found.values() if e.get("hw_id")}
    present = set()
    for name, entry in found.items():
        hid = entry.get("hw_id")
        if hid:
            if hid in ignored:
                continue
            if hid in by_id:                            # the same device: its first name stays; its note may change
                n = by_id[hid]
                present.add(n)
                if res[n].get("note") != entry["note"] or res[n].get("hw") != entry["hw"]:
                    res[n].update(note=entry["note"], hw=entry["hw"])
                    grown.append(n)
                continue
            mine = res.get(name)
            if mine is None:
                pass
            elif mine.get("auto") and mine.get("hw_id") and mine["hw_id"] not in found_ids:
                mine.update(hw_id=hid, note=entry["note"], hw=entry["hw"])    # the same name, plugged in elsewhere
                by_id[hid] = name
                present.add(name)
                grown.append(name)
                continue
            elif mine.get("auto") and mine.get("hw_id"):                       # a second one just like it
                name = "%s-%s" % (name, hid[:4])
                if name in res:
                    name = "%s%s" % (name, hid[4:])
                if name in res:
                    continue
            else:
                continue                                # something you wrote has this name: yours wins
            res[name] = entry
            by_id[hid] = name
            present.add(name)
            added.append(name)
            continue
        mine = res.get(name)
        if mine is None:
            res[name] = entry
            added.append(name)
        elif mine.get("auto") and entry.get("processes"):
            new = sorted(set(mine.get("processes", [])) | set(entry["processes"]))
            if new != sorted(mine.get("processes", [])):
                mine["processes"] = new
                grown.append(name)
        elif mine.get("auto") and entry.get("adb_serial") and mine.get("adb_serial") != entry["adb_serial"]:
            mine["adb_serial"] = entry["adb_serial"]    # an emulator started again on another port
            grown.append(name)
    gone = []
    try:
        if hw_on and any(e.get("auto") and e.get("hw") for e in res.values()):
            b = load_board()
            busy = {n for h in b["holds"] + b["queue"] for n in (h.get("resources") or [])}
            gone = forget_gone(res, present, busy)
            for n in gone:
                del res[n]
    except Exception as e:                              # the board can't be read: forget nothing now
        log_event("forget_skipped", why="%s: %s" % (type(e).__name__, e))
        gone = []
    if added or grown or gone:
        write_json(p, data, readable=True)
    if not quiet:
        for n in added:
            print("studio_lock: added %s (%s)" % (n, res[n].get("note", "")))
        for n in grown:
            print("studio_lock: updated %s" % n)
        for n in gone:
            print("studio_lock: forgot %s (gone for days)" % n)
    return added, grown


def device_connected(entry):
    if entry.get("hw_id"):
        return hardware_connected(entry)
    if entry.get("adb_serial"):
        return None if not shutil.which("adb") else any(s == entry["adb_serial"] for s, _ in adb_devices())
    if entry.get("ios_udid"):
        return None if not shutil.which("idevice_id") else entry["ios_udid"] in ios_devices()
    if entry.get("sim_udid"):
        return None if sys.platform != "darwin" or not shutil.which("xcrun") else \
            entry["sim_udid"] in {u for u, _ in simulators()}
    return None


# ---------------------------------------------------------------- the machine: size and load right now

def _win_memstatus():
    import ctypes
    from ctypes import wintypes

    class MEMORYSTATUSEX(ctypes.Structure):
        _fields_ = [("dwLength", wintypes.DWORD), ("dwMemoryLoad", wintypes.DWORD)] + [
            (n, ctypes.c_ulonglong) for n in ("ullTotalPhys", "ullAvailPhys", "ullTotalPageFile",
                                              "ullAvailPageFile", "ullTotalVirtual", "ullAvailVirtual",
                                              "ullAvailExtendedVirtual")]
    m = MEMORYSTATUSEX()
    m.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
    return m if ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(m)) else None


_MAC_MEMSIZE = []


def _mem():
    """(total GB, available GB) or (None, None)."""
    try:
        if IS_WIN:
            m = _win_memstatus()
            return (m.ullTotalPhys / 2 ** 30, m.ullAvailPhys / 2 ** 30) if m else (None, None)
        if sys.platform == "darwin":
            sysctl = shutil.which("sysctl") or "/usr/sbin/sysctl"     # full paths: works even with a bare PATH
            vm_stat = shutil.which("vm_stat") or "/usr/bin/vm_stat"
            if not _MAC_MEMSIZE:                        # the size never changes while running: asked once
                _MAC_MEMSIZE.append(int(subprocess.run([sysctl, "-n", "hw.memsize"], capture_output=True, text=True,
                                                       timeout=5).stdout.strip()) / 2 ** 30)
            total = _MAC_MEMSIZE[0]
            vm = subprocess.run([vm_stat], capture_output=True, text=True, timeout=5).stdout
            page = int(re.search(r"page size of (\d+)", vm).group(1))
            pages = sum(int(re.search(r"%s:\s+(\d+)" % k, vm).group(1)) for k in
                        ("Pages free", "Pages inactive", "Pages speculative"))
            return total, pages * page / 2 ** 30
        vals = {}
        with open("/proc/meminfo") as f:
            for line in f:
                k, v = line.split(":", 1)
                vals[k] = int(v.split()[0]) / 2 ** 20
        return cgroup_memory(vals.get("MemTotal"), vals.get("MemAvailable"))
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        return None, None


# Linux containers and limited slices: a Docker or Podman container started with a memory or processor limit, a dev
# container, an agent's sandbox, or a systemd slice with MemoryMax, is a smaller computer than /proc/meminfo and the
# processor count say. The limit of the cgroup this process runs in (and of every cgroup above it) is read, cgroup v2
# (memory.max, memory.high, cpu.max) or v1 (memory.limit_in_bytes, cpu.cfs_quota_us), and the smaller size wins.
CG_ROOT = ""                    # a prefix for /proc/self/cgroup and /sys/fs/cgroup (tests point it at a made-up tree)
CG_NO_LIMIT = 2 ** 60           # v1 says "no limit" with a huge number


def _cg_read(p):
    try:
        with open(CG_ROOT + p, encoding="utf-8", errors="replace") as f:
            return f.read().strip()
    except OSError:
        return None


def _cg_dirs(base, rel):
    """The cgroup's own folder and each one above it, up to the mount (inside a container the cgroup's path may not
    exist under the mount, which is then the container's own cgroup)."""
    rel = (rel or "/").strip("/")
    out = []
    while True:
        d = base + ("/" + rel if rel else "")
        if os.path.isdir(CG_ROOT + d):
            out.append(d)
        if not rel:
            return out
        rel = rel.rpartition("/")[0]


def _cg_used(d, usage_file, inactive_key):
    """Bytes in use at this cgroup level without reclaimable file cache, or None where it can't be read."""
    u = _cg_read(d + "/" + usage_file) or ""
    if not u.isdigit():
        return None
    st = dict(x.split() for x in (_cg_read(d + "/memory.stat") or "").splitlines() if len(x.split()) == 2)
    try:
        return max(0, int(u) - int(st.get(inactive_key, 0)))
    except ValueError:
        return int(u)


def cgroup_limits():
    """{"memory_gb": the smallest limit or None, "room_gb": the least room left at any level with a limit (its limit
    less its use without reclaimable cache) or None, "cores": limit or None} of the cgroup this process runs in and
    every cgroup above it, on Linux; all None where there is no limit or nothing can be read. Every level counts: a
    limit on a parent (a slice, a pod) is shared by everything under it, so its own use says how much is left."""
    out = {"memory_gb": None, "room_gb": None, "cores": None}
    if not sys.platform.startswith("linux"):
        return out
    rows = [line.split(":", 2) for line in (_cg_read("/proc/self/cgroup") or "").splitlines() if line.count(":") >= 2]
    v2 = next((r[2] for r in rows if r[0] == "0" and r[1] == ""), None)
    v1 = {c: r[2] for r in rows if r[1] for c in r[1].split(",")}
    mem, room, cpu = [], [], []

    def level(lim, used):
        mem.append(lim)
        if used is not None:
            room.append(max(0, lim - used))
    try:
        if "memory" in v1 or "cpu" in v1:
            for d in _cg_dirs("/sys/fs/cgroup/memory", v1.get("memory")) if "memory" in v1 else []:
                lim = int(_cg_read(d + "/memory.limit_in_bytes") or CG_NO_LIMIT)
                if lim < CG_NO_LIMIT:
                    level(lim, _cg_used(d, "memory.usage_in_bytes", "total_inactive_file"))
            for name in ("cpu,cpuacct", "cpu"):
                for d in _cg_dirs("/sys/fs/cgroup/" + name, v1.get("cpu")) if "cpu" in v1 else []:
                    q, per = _cg_read(d + "/cpu.cfs_quota_us"), _cg_read(d + "/cpu.cfs_period_us")
                    if q and per and int(q) > 0 and int(per) > 0:
                        cpu.append(int(q) / int(per))
                if cpu:
                    break
        elif v2 is not None:
            for d in _cg_dirs("/sys/fs/cgroup", v2):
                lims = [int(v) for v in (_cg_read(d + "/" + f) for f in ("memory.max", "memory.high"))
                        if v and v.isdigit()]
                if lims:
                    level(min(lims), _cg_used(d, "memory.current", "inactive_file"))
                q = (_cg_read(d + "/cpu.max") or "").split()
                if len(q) == 2 and q[0].isdigit() and q[1].isdigit() and int(q[1]) > 0:
                    cpu.append(int(q[0]) / int(q[1]))
    except (ValueError, IndexError):
        pass
    if mem:
        out["memory_gb"] = min(mem) / 2 ** 30
    if room:
        out["room_gb"] = min(room) / 2 ** 30
    if cpu:
        out["cores"] = max(1, int(math.ceil(min(cpu) - 0.01)))
    return out


def cgroup_memory(total, avail):
    """(total GB, available GB) as the system says them, made smaller by the cgroups' memory limits if any."""
    lim = cgroup_limits()
    if lim["memory_gb"] is None or total is None or lim["memory_gb"] >= total and lim["room_gb"] is None:
        return total, avail
    size = min(total, lim["memory_gb"])
    room = lim["room_gb"] if lim["room_gb"] is not None else size
    return size, max(0.0, min(avail if avail is not None else room, room))


def usable_cores():
    """The processors this process may use: the count, made smaller by its affinity (taskset, a cpuset) and its
    cgroup's processor limit (a container's --cpus)."""
    n = os.cpu_count() or 2
    try:
        n = min(n, len(os.sched_getaffinity(0)) or n)
    except (AttributeError, OSError):
        pass
    lim = cgroup_limits()["cores"]
    return max(1, min(n, lim) if lim else n)


def mem_state():
    """Memory as the system sees it, never a sum of process sizes: {"total_gb", "avail_gb", "pressure",
    "commit_free_gb"}. Pressure is the system's own smoothed signal (normal, warning, critical or None): Linux
    /proc/pressure/memory (10-second averages), the macOS memory pressure level, and on Windows how full the commit
    limit is (when it fills, programs fail to get memory however much the screen says is free)."""
    total, avail = _mem()
    out = {"total_gb": total, "avail_gb": avail, "pressure": None, "commit_free_gb": None}
    try:
        if IS_WIN:
            m = _win_memstatus()
            if m and m.ullTotalPageFile:
                out["commit_free_gb"] = m.ullAvailPageFile / 2 ** 30
                used = 1 - m.ullAvailPageFile / m.ullTotalPageFile
                out["pressure"] = "critical" if used > 0.95 else "warning" if used > 0.85 else "normal"
        elif sys.platform == "darwin":
            sysctl = shutil.which("sysctl") or "/usr/sbin/sysctl"
            level = subprocess.run([sysctl, "-n", "kern.memorystatus_vm_pressure_level"], capture_output=True,
                                   text=True, timeout=5).stdout.strip()
            out["pressure"] = {"1": "normal", "2": "warning", "4": "critical"}.get(level)
        else:
            with open("/proc/pressure/memory") as f:
                psi = {line.split()[0]: float(line.split()[1].split("=")[1]) for line in f if line.strip()}
            out["pressure"] = ("critical" if psi.get("full", 0) >= 10 else "warning" if psi.get("some", 0) >= 20
                               else "normal")
    except (OSError, ValueError, IndexError, AttributeError, subprocess.TimeoutExpired):
        pass
    return out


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


_CPU_LAST = []                                          # this process's last counters: [time, idle, total]


def _cpu_last(keep=None):
    """The last processor counters any Studio Lock command read (cpu.last in the home), or keep these. A command
    within ten seconds of another one measures from those instead of waiting a second."""
    p = path("cpu.last")
    if keep is not None:
        _CPU_LAST[:] = keep
        try:
            write_json(p, {"at": keep[0], "idle": keep[1], "total": keep[2], "host": socket.gethostname()})
        except OSError:
            pass
        return None
    d = _read_json(p) or {}
    got = [d.get("at"), d.get("idle"), d.get("total")] if d.get("host") == socket.gethostname() else []
    if _CPU_LAST and (not got or not isinstance(got[0], (int, float)) or _CPU_LAST[0] >= got[0]):
        got = list(_CPU_LAST)
    return got if len(got) == 3 and all(isinstance(x, (int, float)) for x in got) else None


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
    t, prev = time.time(), _cpu_last()
    if prev and 0.5 <= t - prev[0] <= 10 and a[1] > prev[2] and a[0] >= prev[1]:
        b, a = a, (prev[1], prev[2])                    # measured from a reading a moment ago: no waiting
    else:
        time.sleep(sample_seconds)
        b, t = _cpu_times(), time.time()
        if not b or b[1] <= a[1]:
            return None
    _cpu_last([t, b[0], b[1]])
    return round(max(0.0, min(100.0, 100.0 * (1 - (b[0] - a[0]) / (b[1] - a[1])))), 1)


GPU_3D = r"\GPU Engine(*engtype_3D)\Utilization Percentage"


def gpu_percent():
    """Graphics load in percent, or None: Windows' own counters (any vendor), else nvidia-smi where it exists."""
    try:
        if IS_WIN:
            try:                                        # pdh.dll in this process: one second, no program started
                got = (pdh_values([GPU_3D], 1.0) or {}).get(GPU_3D)
                if got is not None:
                    return round(min(100.0, sum(got.values())), 1)
            except Exception:
                pass                                    # typeperf, as before
            out = subprocess.run([exe("typeperf") or "typeperf", r"\GPU Engine(*engtype_3D)\Utilization Percentage",
                                  "-sc", "2"],
                                 capture_output=True, text=True, timeout=8).stdout.splitlines()
            rows = [line for line in out if line.startswith('"') and not line.startswith('"(PDH')]
            vals = [float(v.strip('"')) for v in rows[-1].split(",")[1:] if re.match(r'^"?[\d.]+"?$', v)]
            return round(min(100.0, sum(vals)), 1) if vals else 0.0
        if nvidia_smi_here():                           # the busiest chip; "[N/A]" is no reading
            code, out = nvidia_smi("--query-gpu=utilization.gpu", "--format=csv,noheader,nounits")
            got = [v for v in (nv_number(x) for x in out.splitlines()) if v is not None] if code == 0 else []
            return max(got) if got else None
    except (OSError, subprocess.TimeoutExpired, ValueError, IndexError):
        pass
    return None


def live(with_gpu=False):
    fake = pinned_reading("STUDIO_LOCK_FAKE_LIVE")  # tests: "cpu=10,avail=40,gpu=0"
    if fake:
        d = dict(p.split("=") for p in fake.split(","))
        return {"cpu": float(d["cpu"]), "avail_gb": float(d["avail"]), "gpu": float(d.get("gpu", 0))}
    gpu = {}
    th = threading.Thread(target=lambda: gpu.update(v=gpu_percent())) if with_gpu else None
    if th:
        th.start()                                      # the graphics sample over the same second as the processor
    r = recent_reading()                                # a sample from the last 3 seconds, else one now
    cpu = r["cpu"] if r else cpu_percent()
    avail = _mem()[1]
    if not r and cpu is not None:
        keep_reading(cpu, None, avail)                  # processor only (disk None: live_v4 samples its own)
    if th:
        th.join(10)
    return {"cpu": cpu, "avail_gb": round(avail, 1) if avail else None, "gpu": gpu.get("v")}


READING_SECONDS = 3.0           # a processor and disk sample (one second each) is reused this long, by any process
_READING = {}


def recent_reading():
    """The processor and disk sample taken in the last 3 seconds (by this process, or by another one: readings.json),
    or None; "disk" is None in a sample that didn't read the disk. Only those two are ever reused: memory is always
    read fresh."""
    tnow = time.time()
    r = _READING
    if not (0 <= tnow - (_num(r.get("t")) or -1e9) < READING_SECONDS):
        r = _read_json(path("readings.json")) or {}
        if r.get("host") != socket.gethostname() or _num(r.get("cpu")) is None or \
                not (0 <= tnow - (_num(r.get("t")) or -1e9) < READING_SECONDS):   # a clock set back: stale
            return None
        _READING.clear()
        _READING.update(r)
    return r


def keep_reading(cpu, disk, avail):
    """Keep a fresh processor sample (and the disk's, or None) for recent_reading, with the memory read at its
    end."""
    r = {"t": time.time(), "host": socket.gethostname(), "cpu": cpu, "disk": disk, "avail_gb": avail}
    _READING.clear()
    _READING.update(r)
    try:
        write_json(path("readings.json"), r)
    except OSError:
        pass


def live_v4(with_gpu=False, with_cpu=True):
    """The live reading for Studio Lock 4. Memory is read before and after the one-second processor sample and the
    better of the two counts, so a dip lasting under a second is never a reason to wait. Pressure is already a
    smoothed signal (see mem_state). A processor and disk sample from the last 3 seconds is reused (recent_reading);
    memory is then read fresh, and the better of it and the memory read at that sample's end counts only when that
    was within the last second (the same window as above), else the fresh reading alone."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_LIVE")  # tests: "cpu=10,avail=40,gpu=0[,pressure=critical,commit=2]"
    if fake:
        d = dict(p.split("=") for p in fake.split(","))
        return {"cpu": float(d["cpu"]), "avail_gb": float(d["avail"]), "gpu": float(d.get("gpu", 0)),
                "pressure": d.get("pressure"), "commit_free_gb": float(d["commit"]) if "commit" in d else None,
                "disk": disk_busy()}
    a = mem_state()
    r = recent_reading() if with_cpu else None
    if r and r.get("disk") is not None:                 # (a sample without the disk's, from live, isn't enough)
        if 0 <= time.time() - r["t"] <= 1.0 and _num(r.get("avail_gb")) is not None and a["avail_gb"] is not None:
            a["avail_gb"] = max(a["avail_gb"], r["avail_gb"])
        return {"cpu": r["cpu"], "avail_gb": round(a["avail_gb"], 1) if a["avail_gb"] is not None else None,
                "gpu": gpu_percent() if with_gpu else None, "pressure": a["pressure"],
                "commit_free_gb": a["commit_free_gb"], "disk": dict(r.get("disk") or {})}
    disk = {}
    th = threading.Thread(target=lambda: disk.update(disk_busy())) if with_cpu else None
    if th:
        th.start()                                      # Windows reads it over the same second as the processor
    cpu = cpu_percent() if with_cpu else None
    if th:
        th.join(5)
    if with_cpu:
        b = mem_state()
        a["avail_gb"] = max([x for x in (a["avail_gb"], b["avail_gb"]) if x is not None] or [None])
        if cpu is not None:
            keep_reading(cpu, disk, b["avail_gb"])
    return {"cpu": cpu, "avail_gb": round(a["avail_gb"], 1) if a["avail_gb"] is not None else None,
            "gpu": gpu_percent() if with_gpu else None, "pressure": a["pressure"],
            "commit_free_gb": a["commit_free_gb"], "disk": dict(disk)}


# ================================================================ Studio Lock 4: heat and fan, watch-only
# Which jobs make the computer hot and loud (an idea from Kyle Kane, @kylekane on X). Windows only for now, with
# what any user may read, no admin, nothing installed: the thermal zones and processor limits in Windows' own
# counters, and the graphics card's temperature and fan through D3DKMT (what Task Manager reads). Each computer
# finds out by itself which of these it has: the first readings try every source, and one that gives nothing is
# dropped for the life of the process, never retried on every sample. Heat is only watched and written down: no
# booking, wait or pause ever looks at it.

HEAT_SECONDS = 5.0              # one heat reading is reused this long (the job sampler's own 5-second step)
HEAT_TRIES = 2                  # readings a source may give nothing before it is dropped (a counter needing two)
HEAT_C = (1.0, 125.0)           # a temperature outside this is no reading
HEAT_FAN_MAX = 30000            # revolutions a minute; past this is no reading
HEAT_GPU_REFRESH = 600.0        # the graphics adapters are looked up again this often (a driver update, a dock)
HEAT_ZONE_HP = r"\Thermal Zone Information(*)\High Precision Temperature"   # tenths of a kelvin
HEAT_ZONE = r"\Thermal Zone Information(*)\Temperature"                     # kelvin
HEAT_LIMIT = r"\Processor Information(_Total)\% Performance Limit"          # 100: no limit
HEAT_FREQ = r"\Processor Information(_Total)\% of Maximum Frequency"
HEAT_COUNTERS = (("thermal_zone_hp", HEAT_ZONE_HP), ("thermal_zone", HEAT_ZONE), ("perf_limit", HEAT_LIMIT),
                 ("max_frequency", HEAT_FREQ))
HEAT_SOURCES = tuple(n for n, _ in HEAT_COUNTERS) + ("d3dkmt",)
HEAT_SRC_NAME = {"thermal_zone_hp": "thermal_zone"}   # the name in heat_src: one source, either counter
KMTQAITYPE_ADAPTERPERFDATA = 62  # d3dkmthk.h (the SDK skips 14, so counting the documented list gives 61)
HEAT_FIELDS = (("cpu_c", "heat_c_peak", max), ("gpu_c", "gpu_temp_c_peak", max), ("fan_rpm", "fan_rpm_peak", max),
               ("throttle_pct", "throttle_pct_max", max), ("freq_pct", "freq_pct_min", min))
_HEAT = {}                      # the last reading: {"at", "last"}
_HEAT_SRC = {}                  # source: "on" (gave a reading), "off" (dropped), or how many readings gave nothing
_HEAT_Q = {}                    # the counter query kept open for the process: {"q", "cs": {path: counter or None}}
_HEAT_GPU = {}                  # D3DKMT: {"api", "handles", "at"}
_HEAT_LOCK = threading.Lock()


def heat_reading(fresh=False):
    """Heat right now, watch-only: {"cpu_c", "throttle_pct", "freq_pct", "gpu_c", "fan_rpm", "src"}, each reading
    left out when this computer doesn't give it (never 0 or a guess); "src" lists the sources that gave one. None
    off Windows. Never raises. A reading from the last HEAT_SECONDS is reused, so no caller samples faster."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_HEAT")      # tests: "cpu_c=71,throttle=0,freq=98,gpu_c=60,fan=1800"
    if fake is not None:
        return _heat_fake(fake)
    if not IS_WIN:
        return None
    with _HEAT_LOCK:
        t = time.time()
        last = _HEAT.get("last")
        if last is not None and not fresh and 0 <= t - _HEAT.get("at", 0) < HEAT_SECONDS:
            return dict(last, src=list(last["src"]))
        try:
            got = _heat_sample()
        except Exception:                               # heat is never worth an error
            got = {"src": []}
        _HEAT.update(at=t, last=got)
        return dict(got, src=list(got["src"]))


def _heat_fake(text):
    """A test's pinned heat: "cpu_c=71,throttle=0,freq=98,gpu_c=60,fan=1800", any field left out ("" for none)."""
    names = {"cpu_c": ("cpu_c", "thermal_zone"), "throttle": ("throttle_pct", "perf_limit"),
             "freq": ("freq_pct", "max_frequency"), "gpu_c": ("gpu_c", "d3dkmt"), "fan": ("fan_rpm", "d3dkmt")}
    out, src = {}, []
    for part in text.split(","):
        k, _, v = part.partition("=")
        if k.strip() in names:
            try:
                key, s = names[k.strip()]
                out[key] = int(float(v)) if key == "fan_rpm" else round(float(v), 1)
                src += [s] if s not in src else []
            except ValueError:
                pass
    out["src"] = src
    return out


def _heat_sample():
    """One reading of every source still on: one counter collection, and one D3DKMT call per graphics adapter."""
    out, src = {}, []
    names = [n for n, _ in HEAT_COUNTERS if _HEAT_SRC.get(n) != "off"]
    if names:
        try:
            vals = _heat_counters([p for n, p in HEAT_COUNTERS if n in names])
        except Exception:
            vals = None
            for n in names:
                _HEAT_SRC[n] = "off"                    # the counters can't be read here at all
        if vals is not None:
            got = {"thermal_zone_hp": _heat_zone(vals.get(HEAT_ZONE_HP), 10.0),
                   "thermal_zone": _heat_zone(vals.get(HEAT_ZONE), 1.0),
                   "perf_limit": _heat_total(vals.get(HEAT_LIMIT)),
                   "max_frequency": _heat_total(vals.get(HEAT_FREQ))}
            for n in names:
                _heat_seen(n, got[n] is not None)
            if _HEAT_SRC.get("thermal_zone_hp") == "on":
                _HEAT_SRC["thermal_zone"] = "off"       # one zone counter is enough
            zone = got["thermal_zone_hp"] if got["thermal_zone_hp"] is not None else got["thermal_zone"]
            if zone is not None:
                out["cpu_c"] = zone
                src.append("thermal_zone")
            if got["perf_limit"] is not None:
                out["throttle_pct"] = round(max(0.0, 100.0 - got["perf_limit"]), 1)
                src.append("perf_limit")
            if got["max_frequency"] is not None:
                out["freq_pct"] = round(got["max_frequency"], 1)
                src.append("max_frequency")
    if _HEAT_SRC.get("d3dkmt") != "off":
        try:
            ok, gpu_c, fan = _heat_gpu()
        except Exception:
            ok, gpu_c, fan = None, None, None
            _HEAT_SRC["d3dkmt"] = "off"
        if ok is not None:
            _heat_seen("d3dkmt", ok)
        if gpu_c is not None:
            out["gpu_c"] = gpu_c
        if fan is not None:
            out["fan_rpm"] = fan
        if gpu_c is not None or fan is not None:
            src.append("d3dkmt")
    out["src"] = src
    return out


def _heat_seen(name, ok):
    """A source gave a reading (on for good) or didn't (dropped after HEAT_TRIES readings that never gave one)."""
    s = _HEAT_SRC.get(name, 0)
    if s in ("on", "off"):
        return
    if ok:
        _HEAT_SRC[name] = "on"
    else:
        _HEAT_SRC[name] = "off" if s + 1 >= HEAT_TRIES else s + 1


def _heat_zone(inst, per_kelvin):
    """The hottest thermal zone in degrees C, or None: every zone outside HEAT_C is no reading."""
    got = [v / per_kelvin - 273.15 for v in (inst or {}).values() if isinstance(v, (int, float)) and v > 0]
    got = [c for c in got if HEAT_C[0] <= c <= HEAT_C[1]]
    return round(max(got), 1) if got else None


def _heat_total(inst):
    """The _Total instance of a processor counter, or None."""
    v = (inst or {}).get("_Total")
    return float(v) if isinstance(v, (int, float)) and 0 <= v <= 1000 else None


def _heat_counters(paths):
    """Windows: {path: {instance: value}} of these counters, from one query opened once for the process (a reading
    is one collection). A counter this computer doesn't have is never added again; one no longer asked for is taken
    out of the query."""
    import ctypes
    w = _pdh_api()
    pdh, H = w["pdh"], w["H"]
    if "q" not in _HEAT_Q:
        q = H()
        if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
            raise OSError("no counter query")
        _HEAT_Q.update(q=q, cs={})
    q, cs = _HEAT_Q["q"], _HEAT_Q["cs"]
    for p in paths:
        if p not in cs:
            c = H()
            cs[p] = c if pdh.PdhAddEnglishCounterW(q, p, 0, ctypes.byref(c)) == 0 else None
    for p in [p for p, c in cs.items() if c is not None and p not in paths]:
        pdh.PdhRemoveCounter(cs[p])
        cs[p] = None
    live_cs = {p: c for p, c in cs.items() if c is not None}
    if not live_cs:
        return {}
    pdh.PdhCollectQueryData(q)
    return _pdh_read(w, live_cs)


def _d3dkmt_api():
    """gdi32's D3DKMT calls and structures (d3dkmthk.h), set up once per process. The sizes are checked against
    the header's layout, so a mismatch is no reading rather than a wrong one."""
    if "api" in _HEAT_GPU:
        return _HEAT_GPU["api"]
    import ctypes
    from ctypes import wintypes

    class LUID(ctypes.Structure):
        _fields_ = [("LowPart", wintypes.DWORD), ("HighPart", wintypes.LONG)]

    class ADAPTERINFO(ctypes.Structure):            # D3DKMT_ADAPTERINFO
        _fields_ = [("hAdapter", ctypes.c_uint32), ("AdapterLuid", LUID), ("NumOfSources", wintypes.ULONG),
                    ("bPrecisePresentRegionsPreferred", wintypes.BOOL)]

    class ENUMADAPTERS2(ctypes.Structure):          # D3DKMT_ENUMADAPTERS2
        _fields_ = [("NumAdapters", wintypes.ULONG), ("pAdapters", ctypes.POINTER(ADAPTERINFO))]

    class QUERYADAPTERINFO(ctypes.Structure):       # D3DKMT_QUERYADAPTERINFO
        _fields_ = [("hAdapter", ctypes.c_uint32), ("Type", ctypes.c_int), ("pPrivateDriverData", ctypes.c_void_p),
                    ("PrivateDriverDataSize", ctypes.c_uint)]

    class PERFDATA(ctypes.Structure):               # D3DKMT_ADAPTER_PERFDATA
        _fields_ = [("PhysicalAdapterIndex", ctypes.c_uint32), ("MemoryFrequency", ctypes.c_uint64),
                    ("MaxMemoryFrequency", ctypes.c_uint64), ("MaxMemoryFrequencyOC", ctypes.c_uint64),
                    ("MemoryBandwidth", ctypes.c_uint64), ("PCIEBandwidth", ctypes.c_uint64),
                    ("FanRPM", wintypes.ULONG), ("Power", wintypes.ULONG), ("Temperature", wintypes.ULONG),
                    ("PowerStateOverride", ctypes.c_ubyte)]

    class CLOSEADAPTER(ctypes.Structure):           # D3DKMT_CLOSEADAPTER
        _fields_ = [("hAdapter", ctypes.c_uint32)]
    if ctypes.sizeof(ADAPTERINFO) != 20 or ctypes.sizeof(PERFDATA) != 64 or PERFDATA.Temperature.offset != 56 \
            or PERFDATA.FanRPM.offset != 48:
        raise OSError("D3DKMT layout differs from d3dkmthk.h")
    g = ctypes.WinDLL("gdi32")
    for name, st in (("D3DKMTEnumAdapters2", ENUMADAPTERS2), ("D3DKMTQueryAdapterInfo", QUERYADAPTERINFO),
                     ("D3DKMTCloseAdapter", CLOSEADAPTER)):
        f = getattr(g, name)                            # missing (before Windows 8): AttributeError, source off
        f.argtypes, f.restype = [ctypes.POINTER(st)], ctypes.c_long     # NTSTATUS: 0 is success
    api = dict(ctypes=ctypes, g=g, ADAPTERINFO=ADAPTERINFO, ENUMADAPTERS2=ENUMADAPTERS2,
               QUERYADAPTERINFO=QUERYADAPTERINFO, PERFDATA=PERFDATA, CLOSEADAPTER=CLOSEADAPTER)
    _HEAT_GPU["api"] = api
    return api


def _heat_gpu_handles(a):
    """The graphics adapters' handles, looked up once and again every HEAT_GPU_REFRESH seconds (the old ones
    closed), so a reading is one call per adapter."""
    ctypes = a["ctypes"]
    t = time.time()
    if "handles" in _HEAT_GPU and 0 <= t - _HEAT_GPU.get("at", 0) < HEAT_GPU_REFRESH:
        return _HEAT_GPU["handles"]
    _heat_gpu_close(a)
    e = a["ENUMADAPTERS2"]()
    if a["g"].D3DKMTEnumAdapters2(ctypes.byref(e)) != 0 or not e.NumAdapters:
        raise OSError("no adapters")
    arr = (a["ADAPTERINFO"] * e.NumAdapters)()
    e.pAdapters = ctypes.cast(arr, ctypes.POINTER(a["ADAPTERINFO"]))
    if a["g"].D3DKMTEnumAdapters2(ctypes.byref(e)) != 0:
        raise OSError("no adapters")
    _HEAT_GPU.update(handles=[arr[i].hAdapter for i in range(min(e.NumAdapters, len(arr)))], at=t)
    return _HEAT_GPU["handles"]


def _heat_gpu_close(a):
    for h in _HEAT_GPU.pop("handles", None) or []:
        try:
            a["g"].D3DKMTCloseAdapter(a["ctypes"].byref(a["CLOSEADAPTER"](hAdapter=h)))
        except Exception:
            pass


def _heat_gpu():
    """(answered, hottest graphics temperature C or None, fastest fan RPM or None) over the adapters, through
    D3DKMTQueryAdapterInfo(KMTQAITYPE_ADAPTERPERFDATA): no admin. A 0 is "not reported"."""
    a = _d3dkmt_api()
    ctypes = a["ctypes"]
    answered, temps, fans = False, [], []
    for h in _heat_gpu_handles(a):
        pd = a["PERFDATA"](PhysicalAdapterIndex=0)
        q = a["QUERYADAPTERINFO"](hAdapter=h, Type=KMTQAITYPE_ADAPTERPERFDATA,
                                  pPrivateDriverData=ctypes.addressof(pd),
                                  PrivateDriverDataSize=ctypes.sizeof(pd))
        if a["g"].D3DKMTQueryAdapterInfo(ctypes.byref(q)) != 0:
            continue                                    # the basic display driver and older drivers say no
        answered = True
        c = pd.Temperature / 10.0
        if pd.Temperature and HEAT_C[0] <= c <= HEAT_C[1]:
            temps.append(round(c, 1))
        if 0 < pd.FanRPM <= HEAT_FAN_MAX:
            fans.append(int(pd.FanRPM))
    return answered, (max(temps) if temps else None), (max(fans) if fans else None)


def live_heat():
    """Heat for the report's "live" (watch-only): the readings this computer gives, plus "words", one plain line;
    None off Windows."""
    h = heat_reading()
    return None if h is None else dict(h, words=heat_words(h))


def heat_sources():
    """What the heat sources did on this computer so far: {source: "on", "off" or "trying"}."""
    return {n: ("trying" if isinstance(_HEAT_SRC.get(n, 0), int) else _HEAT_SRC[n]) for n in HEAT_SOURCES}


def heat_fields(peaks, src):
    """The history's heat fields from a job's peaks: only the readings it had, never 0 for a missing one."""
    out = {name: peaks[k] for k, name, _ in HEAT_FIELDS if peaks.get(k) is not None}
    if src:
        out["heat_src"] = sorted(src)
    return out


def heat_words(h):
    """One plain line for people: "Heat: 71 C, CPU at full speed, fan speed not reported by this PC"."""
    if h is None:
        return "Heat: not read on this system yet (Windows only for now)"
    bits = ["Heat: %d C" % round(h["cpu_c"]) if h.get("cpu_c") is not None else "Heat: not reported by this PC"]
    if h.get("throttle_pct") is not None:
        bits.append("CPU at full speed" if h["throttle_pct"] < 1 else "CPU held back %d%%" % round(h["throttle_pct"]))
    if h.get("gpu_c") is not None:
        bits.append("graphics %d C" % round(h["gpu_c"]))
    bits.append("fan %d RPM" % h["fan_rpm"] if h.get("fan_rpm") is not None else "fan speed not reported by this PC")
    return ", ".join(bits)


HEAT_MISSING = {
    "cpu_c": "computer temperature: not reported by this PC (Windows shows no thermal zone here; many desktops "
             "keep it to the maker's software)",
    "throttle_pct": "processor speed limit: not reported by this PC's processor counters",
    "freq_pct": "processor speed: not reported by this PC's processor counters",
    "gpu_c": "graphics temperature: not reported by this graphics driver (it needs a driver that tells Windows, as "
             "Task Manager shows it)",
    "fan_rpm": "fan speed: not reported by this PC without the maker's software (Windows reads only a graphics "
               "fan, and only when its driver tells it)",
}


def heat_command(as_json=False):
    """`studio_lock heat`: which heat readings this computer gives, the values now, and what is missing and why.
    Reads only; changes nothing."""
    h = heat_reading(fresh=True)
    if IS_WIN and pinned_reading("STUDIO_LOCK_FAKE_HEAT") is None and "trying" in heat_sources().values():
        time.sleep(1.0)                                 # a counter that needs two readings gets its second
        h = heat_reading(fresh=True)
    here = h is not None
    now_ = {k: h[k] for k in ("cpu_c", "throttle_pct", "freq_pct", "gpu_c", "fan_rpm") if here and k in h}
    missing = {k: HEAT_MISSING[k] for k in HEAT_MISSING if here and k not in now_}
    if as_json:
        print(json.dumps({"system": sys.platform, "watch_only": True, "readings": now_,
                          "sources": sorted(h["src"]) if here else [], "missing": missing,
                          "note": None if here else "heat is read on Windows only for now"}, indent=2))
        return 0
    if not here:
        print("Heat and fan: read on Windows only for now (this is %s). Nothing to do." % sys.platform)
        return 0
    print("Heat and fan on this computer (watch-only: never changes whether a job runs, waits or pauses)")
    print("  " + heat_words(h))
    shown = (("cpu_c", "computer temperature", "%.1f C", "thermal zone counters"),
             ("throttle_pct", "processor held back", "%.0f%%", "processor counters"),
             ("freq_pct", "processor speed", "%.0f%% of its maximum", "processor counters"),
             ("gpu_c", "graphics temperature", "%.1f C", "D3DKMT, as Task Manager"),
             ("fan_rpm", "graphics fan", "%d RPM", "D3DKMT, as Task Manager"))
    for k, label, fmt, where in shown:
        if k in now_:
            print("  %-22s %s (from %s)" % (label + ":", fmt % now_[k], where))
    for k in missing:
        print("  " + missing[k])
    return 0


REPORT_SCHEMA = 1     # the report's shape (DASHBOARD.md): adding a field keeps it, removing or renaming one raises it


def machine_identity(cfg=None):
    """This computer's lasting id and display name, the same for every program that reads the report (the dashboard,
    a several-computer view, a phone). The id is random, made once and kept in Studio Lock's home (machine.json);
    it never changes with the computer's name. The name is the config's machine.name if the person set one, else
    the computer's name. Never anything that identifies the person or the hardware."""
    p = path("machine.json")
    got = _machine_id_read(p)
    if got is False:                                    # no file yet: made once, atomically (no empty file to see)
        got = _machine_id_new(p)
    elif got is None:                                   # read but not an id (damaged): replaced once
        nid = uuid.uuid4().hex
        try:
            write_json(p, {"id": nid, "created": iso()})
            got = nid
        except OSError:
            got = None
    elif got is True:                                   # can't be read right now (another user's file, a lock):
        got = None                                      # never replaced, so the id never flips
    name = ((cfg or {}).get("machine") or {}).get("name")
    name = name.strip()[:60] if isinstance(name, str) and name.strip() else socket.gethostname()
    return {"id": got, "name": name}


def _machine_id_read(p):
    """The id in machine.json; False if there is no file; True if it can't be read now; None if damaged."""
    try:
        with open_regular(p, 4096) as f:
            text = f.read()
    except FileNotFoundError:
        return False
    except (OSError, ValueError):
        return True
    try:
        d = json.loads(text)
    except ValueError:
        return None
    mid = d.get("id") if isinstance(d, dict) else None
    return mid if isinstance(mid, str) and re.match(r"^[0-9a-f]{32}$", mid) else None


def _machine_id_new(p):
    nid = uuid.uuid4().hex
    tmp = p + ".tmp.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "w", encoding="utf-8") as f:
            json.dump({"id": nid, "created": iso()}, f)
        try:
            os.link(tmp, p)                             # fails if another process made it first: theirs wins
            return nid
        except FileExistsError:
            got = _machine_id_read(p)
            return got if isinstance(got, str) else None
        except (OSError, AttributeError):               # no hard links here (some file systems): rename instead
            if not os.path.exists(p):
                replace_retry(tmp, p)
                return nid
            got = _machine_id_read(p)
            return got if isinstance(got, str) else None
    except OSError:
        return None                                     # a read-only home: no id, never an error
    finally:
        _remove_quiet(tmp)


def machine(cfg, v4=False, present=False):
    """The computer's size and the shares. `present` (the person is at the computer): their share grows, so fewer
    new jobs start; running jobs are never touched."""
    m = cfg.get("machine") or {}
    cores = int(os.environ.get("STUDIO_LOCK_CORES") or m.get("cores") or usable_cores())
    mem = float(os.environ.get("STUDIO_LOCK_MEMORY_GB") or m.get("memory_gb") or _mem()[0] or 8)
    keep_c = int(m.get("keep_cores", max(1, round(cores * 0.25))))
    keep_m = float(m.get("keep_memory_gb", max(4.0, round(mem * 0.25))))
    if v4:              # the person's share never drops below 4 GB (half the memory on machines under 8 GB)
        keep_m = max(keep_m, min(4.0, mem / 2))
    if v4 and present:
        keep_c, keep_m = max(keep_c, cores // 2), max(keep_m, min(mem / 2, keep_m * 1.5))
    return {"cores": cores, "memory_gb": round(mem, 1), "keep_cores": keep_c, "keep_memory_gb": keep_m,
            "budget_cores": max(1, cores - keep_c), "budget_memory_gb": max(1.0, round(mem - keep_m, 1)),
            "busy_cpu": PRESENT_BUSY_CPU if v4 and present else BUSY_CPU, "present": bool(v4 and present)}


# ---------------------------------------------------------------- processes

def pid_alive(pid):
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if IS_WIN:
        w = _win_api()                                  # kernel32 once per process, not on every call
        ctypes, wintypes, k = w["ctypes"], w["wintypes"], w["k"]
        if "exit_code" not in w:
            k.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
            k.GetExitCodeProcess.restype = wintypes.BOOL
            w["exit_code"] = True
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return ctypes.get_last_error() == 5  # access denied: it exists, it belongs to someone else
        code = wintypes.DWORD()
        ok = k.GetExitCodeProcess(h, ctypes.byref(code))
        k.CloseHandle(h)
        return bool(ok) and code.value == 259  # STILL_ACTIVE
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    try:                                                # Linux: a zombie (ended, not yet reaped) is gone
        with open("/proc/%d/stat" % pid, "rb") as f:
            return f.read().rsplit(b")", 1)[1].split()[0] != b"Z"
    except (OSError, IndexError):
        return True


def pid_start(pid):
    """When the process started (a number), so a reused process id is never taken for the old process."""
    try:
        pid = int(pid)
        if IS_WIN:
            w = _win_api()                              # kernel32 once per process, not on every call
            ctypes, k = w["ctypes"], w["k"]
            if "times" not in w:
                k.GetProcessTimes.argtypes = [w["wintypes"].HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
                w["times"] = True
            h = k.OpenProcess(0x1000, False, pid)
            if not h:
                return None
            t = [ctypes.c_ulonglong() for _ in range(4)]
            ok = k.GetProcessTimes(h, *[ctypes.byref(x) for x in t])
            k.CloseHandle(h)
            return t[0].value if ok else None
        if sys.platform == "darwin":
            return _mac_start(pid)
        with open("/proc/%d/stat" % pid) as f:
            return int(f.read().rsplit(")", 1)[1].split()[19])
    except (OSError, ValueError, IndexError, AttributeError, TypeError):
        return None


_LIBPROC = {}


def _mac_start(pid):
    """macOS: the process's start time in microseconds, from proc_pidinfo (PROC_PIDTBSDINFO), else `ps -o lstart=`
    (whole seconds, as a number too); None for a process that isn't there."""
    import ctypes
    if "lib" not in _LIBPROC:
        try:
            _LIBPROC["lib"] = ctypes.CDLL("/usr/lib/libproc.dylib", use_errno=True)
        except OSError:
            _LIBPROC["lib"] = None
    lib = _LIBPROC["lib"]
    if lib is not None:
        buf = ctypes.create_string_buffer(136)          # struct proc_bsdinfo
        n = lib.proc_pidinfo(ctypes.c_int(int(pid)), 3, ctypes.c_uint64(0), buf, 136)   # 3: PROC_PIDTBSDINFO
        if n == 136:
            sec, usec = struct.unpack_from("<QQ", buf.raw, 120)    # pbi_start_tvsec, pbi_start_tvusec
            return sec * 1000000 + usec
        if n == 0 and ctypes.get_errno() == 3:          # ESRCH: no such process
            return None
    try:
        out = subprocess.run([shutil.which("ps") or "/bin/ps", "-o", "lstart=", "-p", str(int(pid))],
                             capture_output=True, text=True, timeout=5, env=dict(os.environ, LC_ALL="C")).stdout
        t = datetime.datetime.strptime(" ".join(out.split()), "%a %b %d %H:%M:%S %Y")
        return int(time.mktime(t.timetuple())) * 1000000
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


# ---------------------------------------------------------------- the board: every booking, behind one short lock

class BoardError(Exception):
    """The board can't be used right now. Callers answer busy (75), never an empty board."""
    def __init__(self, msg, kind="locked"):
        super().__init__(msg)
        self.kind = kind  # "locked", "unreadable" (open elsewhere for a moment) or "corrupt"


_HELD = {}       # (lock path, thread): the token of a lock this process holds


class BoardLock:
    """A short lock on the board. It appears with its holder's pid and a token already in it, it is broken only when
    its holder's process is gone (or after 10 minutes), and a holder only ever removes a lock holding its own token.
    Breaking a lock and releasing one happen under a second, tiny lock (PATH.break, held for milliseconds), and the
    lock is read again under it, so a lock that changed hands meanwhile is never taken away. On Windows a rename
    fails while someone has the file open for a moment, so it is retried. The lock file itself is the same as Studio
    Lock 3's: v3 and the kit take and honor it unchanged."""
    def __init__(self, lock=None, wait=30):
        self.path, self.wait = lock or board_path() + ".lock", wait     # other files use the same kind of lock
        self.token = "%d %s" % (os.getpid(), uuid.uuid4().hex)

    @staticmethod
    def _read(p):
        """The lock's content; "" (no live holder named, so stale after a few seconds) for bytes that aren't text."""
        try:
            with open(p, encoding="utf-8") as f:
                return f.read().strip()
        except (UnicodeDecodeError, ValueError):
            return ""
        except OSError:
            return None

    def _mutex(self, wait=2.0):
        """Take PATH.break, or None. One left by a crash (it is held for milliseconds) is cleared after 10 s."""
        m, deadline = self.path + ".break", time.time() + wait
        while True:
            try:
                os.close(os.open(m, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
                return m
            except FileExistsError:
                try:
                    if abs(time.time() - os.path.getmtime(m)) > 10:     # absolute: a clock set back too
                        os.remove(m)
                        continue
                except OSError:
                    pass
            except PermissionError:
                pass    # Windows: a .break just removed can be "pending delete" for a moment; wait as for a held one
            except OSError:
                return None
            if time.time() > deadline:
                return None
            time.sleep(0.01)

    def _take_aside(self, expect):
        """Remove the lock if it still holds `expect`. Called only under PATH.break."""
        m = self._mutex()
        if m is None:
            return False
        try:
            if self._read(self.path) != expect:
                return False                            # it changed hands: never take a live lock
            aside = self.path + ".aside.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
            for attempt in range(40):
                try:
                    os.rename(self.path, aside)
                    break
                except PermissionError:                 # Windows: open elsewhere for a moment
                    time.sleep(0.05)
                except OSError:
                    return False
            else:
                return False
            if self._read(aside) == expect:
                try:
                    os.remove(aside)
                except OSError:
                    pass
                return True
            try:
                place(aside, self.path)                 # only a Studio Lock 3 breaker could have changed it
            except OSError:
                pass
            return False
        finally:
            try:
                os.remove(m)
            except OSError:
                pass

    def __enter__(self):
        try:
            os.makedirs(home_dir(), exist_ok=True)
        except OSError as e:
            raise BoardError("the Studio Lock folder can't be made: %s" % e)
        deadline = time.time() + self.wait
        while True:
            tmp = self.path + ".new.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
            try:
                with open(tmp, "w", encoding="utf-8") as f:
                    f.write(self.token)
                place(tmp, self.path)
                _HELD[(self.path, threading.get_ident())] = self.token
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
            except OSError as e:
                try:
                    os.remove(tmp)                      # never a pile of lock files on a full disk
                except OSError:
                    pass
                if disk_full(e):
                    raise BoardError(disk_full_text(os.path.dirname(os.path.abspath(self.path))), "disk")
            if time.time() > deadline:
                raise BoardError("the board stayed locked for %d seconds" % self.wait)
            time.sleep(0.05)

    def __exit__(self, *exc):
        _HELD.pop((self.path, threading.get_ident()), None)
        for attempt in range(100):                      # about 5 s: Windows can hold a file open for a moment
            held = self._read(self.path)
            if held is None and not os.path.exists(self.path):
                return                                  # already gone (reset-board, or broken as stale): nothing to do
            if held is not None and held != self.token or self._take_aside(self.token):
                return
            time.sleep(0.05)


RESET_HINT = ("; if it stays this way, the person can run `studio_lock reset-board` (it sets the broken board aside "
              "and a fresh one starts)")


def board_shape_ok(b):
    """Every field Studio Lock and v3 read has the type they expect, so a mangled board is refused as corrupt
    (everyone waits) instead of being read as empty (everything running unbooked)."""
    def num(v):
        return v is None or (isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v))
    if not all(isinstance(b.get(k, d), t) for k, d, t in (("holds", [], list), ("queue", [], list),
                                                        ("down", {}, dict))):
        return False
    for e in b.get("holds", []) + b.get("queue", []):
        if not isinstance(e, dict) or not num(e.get("cpu")) or not num(e.get("mem_gb")) or \
                not isinstance(e.get("resources", []), list):
            return False
    return all(isinstance(h.get("id"), str) for h in b.get("holds", [])) and \
        all(isinstance(v, dict) for v in b.get("down", {}).values())


def load_board():
    """A missing board is empty. A board that can't be read is retried briefly, then refused, never wiped."""
    for attempt in range(10):
        try:
            with open_regular(board_path()) as f:
                b = json.load(f)
        except FileNotFoundError:
            return {"version": 3, "holds": [], "queue": [], "down": {}}
        except (OSError, ValueError) as e:
            if attempt == 9:
                corrupt = isinstance(e, ValueError)
                raise BoardError("the board can't be read (%s)%s" % (type(e).__name__, RESET_HINT if corrupt else ""),
                                 "corrupt" if corrupt else "unreadable")
            time.sleep(0.1)
            continue
        if not isinstance(b, dict) or b.get("version") != 3:
            raise BoardError("the board is not a Studio Lock 3 board" + RESET_HINT, "corrupt")
        if not board_shape_ok(b):
            raise BoardError("the board has fields of the wrong kind" + RESET_HINT, "corrupt")
        return normalize_board(b)


def save_board(b):
    lock = board_path() + ".lock"
    mine = _HELD.get((lock, threading.get_ident()))
    if mine is not None and BoardLock._read(lock) != mine:   # broken by another while this process slept
        raise BoardError("the board lock was taken over while this process held it (a long pause or sleep); nothing "
                         "was saved, so no booking is lost", "locked")
    try:
        write_json(board_path(), normalize_board(b))
    except OSError as e:
        raise BoardError(disk_full_text(os.path.dirname(os.path.abspath(board_path()))) if disk_full(e) else
                         "the board can't be saved (%s)" % type(e).__name__, "disk" if disk_full(e) else "unreadable")


# ================================================================ Studio Lock 4: board compatibility
# The board file stays "version": 3 and Studio Lock 4 only ADDS fields that version 3 ignores, so v3 processes that
# are still running (and a one-line revert to v3) keep working. The internal B7 kit v3 names the owner "app" and the
# type "task_type"; every entry carries both spellings, so each copy reads the other's bookings.

BOARD_ALIASES = (("owner", "app"), ("type", "task_type"))


def board_path():
    return os.environ.get("STUDIO_LOCK_BOARD") or path("board.json")


def normalize_board(b):
    for k, v in (("holds", []), ("queue", []), ("down", {})):
        b.setdefault(k, v)
    b["holds"] = [e for e in b["holds"] if isinstance(e, dict)]
    b["queue"] = [e for e in b["queue"] if isinstance(e, dict)]
    for e in b["holds"] + b["queue"]:
        for a, k in BOARD_ALIASES:
            if e.get(a) is None and e.get(k) is not None:
                e[a] = e[k]
            elif e.get(k) is None and e.get(a) is not None:
                e[k] = e[a]
        e.setdefault("owner", "unknown")
        e.setdefault("app", e["owner"])
        e.setdefault("job", "?")
        e.setdefault("resources", [])
    return b


def same(q, me):
    """Is this queue entry the request `me`: (owner, job), or (owner, job, ticket) for a ticket (Studio Lock 4)."""
    t = me[2] if len(me) > 2 else None
    return q.get("ticket") == t and (t is not None or (q.get("owner"), q.get("job")) == tuple(me[:2]))


def proc_gone(pid, start):
    if not pid_alive(pid):
        return "its process %s is no longer running" % pid
    now_start = pid_start(pid)
    if start is not None and now_start is not None and now_start != start:
        return "its process id %s now belongs to a different process" % pid
    return None


def hold_stale(h):
    """Only a booking whose process is gone is removed. A long job keeps its booking and shows as late. A ticket's
    booking also lives while its job does, even if the runner that started the job was stopped."""
    if h.get("host") not in (None, socket.gethostname()):
        return None
    why = proc_gone(h.get("pid"), h.get("pid_start"))
    if why and h.get("job_pid") and not proc_gone(h["job_pid"], h.get("job_pid_start")):
        return None
    if why and h.get("runner_pid") and not proc_gone(h["runner_pid"], h.get("runner_start")):
        return None                                     # the job ended: its run or runner releases (and measures) it
    return why


def tidy(b, activity=False):
    if activity:
        try:
            note_activity(b)
        except Exception as e:                          # watching for stuck jobs never breaks a booking
            log_event("activity_skipped", why="%s: %s" % (type(e).__name__, e))
    keep = []
    for h in b["holds"]:
        why = hold_stale(h)
        if why:
            log_event("stale_cleared", owner=h.get("owner"), job=h.get("job"), hold=h.get("id"), why=why,
                      held_minutes=round(minutes_since(h.get("started")) or 0, 1))
            say("cleared a booking by %s (%r) because %s. Nothing to do." % (h.get("owner"), h.get("job"), why),
                state="cleared")
        else:
            keep.append(h)
    b["holds"] = keep
    ages = [(q, awake_minutes_since(q.get("seen"), q.get("seen_clock"))) for q in b["queue"]]
    b["queue"] = [q for q, age in ages if age is not None and age < QUEUE_FORGET_MINUTES and not (
        q.get("runner_pid") and q.get("host") in (None, socket.gethostname())
        and proc_gone(q["runner_pid"], q.get("runner_start")))]   # a ticket whose runner died leaves the line


def asked_cpu(e):
    """The cores a booking or waiting job asked for: soft cores (Studio Lock 4) are on the board as 0."""
    soft = e.get("soft_cpu")
    return int(soft) if soft not in (None, True, False) else int(e.get("cpu") or 0)   # True: an M2 board


def booked(b):
    return (sum(int(h.get("cpu") or 0) for h in b["holds"]), sum(float(h.get("mem_gb") or 0) for h in b["holds"]),
            any(h.get("gpu") for h in b["holds"]))


def fits(b, costs, m):
    cpu, mem, _ = booked(b)
    return (cpu + sum(c["cpu"] for c in costs) <= m["budget_cores"]
            and mem + sum(c["mem_gb"] for c in costs) <= m["budget_memory_gb"] + 1e-9)


def is_light(c):
    return not c["gpu"] and c["cpu"] <= LIGHT[0] and c["mem_gb"] <= LIGHT[1]


MODE_RANK = {"normal": 0, "using": 1, "paused": 2}


def mode_files():
    """Where the person's switch lives: mode.json, plus the internal kit's studio_owner.json (the file
    STUDIO_LOCK_OWNER_FILE names), so the kit, its admin board and Studio Lock 4 share one switch. The kit's file is
    remembered beside the board when the person runs one of their own confirmed commands from a shell that has the
    variable, so a later command from a shell without it (break the glass, restore) still reaches the kit."""
    return [path("mode.json")] + [p for p in [owner_file()] if p]


def _owner_file_ok(p):
    """Only ever a mode file, in a folder that exists: never another file of the person's."""
    return isinstance(p, str) and p.endswith(".json") and os.path.isdir(os.path.dirname(os.path.abspath(p))) and \
        not (os.path.exists(p) and "mode" not in (_read_json(p, {}) or {}))


def owner_file():
    """The kit's owner file: STUDIO_LOCK_OWNER_FILE, else the one remembered beside the board, else the service's."""
    env = os.environ.get("STUDIO_LOCK_OWNER_FILE")
    senv = (_read_json(path("service-env.json"), {}) or {}).get("env")
    got = env or (_read_json(person_path("owner-file.json"), {}) or {}).get("path") or (
        senv.get("STUDIO_LOCK_OWNER_FILE") if isinstance(senv, dict) else None)
    return got if isinstance(got, str) and _owner_file_ok(got) else None


def remember_owner_file():
    """Called only after the person confirmed a command at their own terminal: an agent can't point the remembered
    path somewhere else just by running a command with the variable set."""
    env, kept = os.environ.get("STUDIO_LOCK_OWNER_FILE"), person_path("owner-file.json")
    if env and _owner_file_ok(env) and (_read_json(kept, {}) or {}).get("path") != env:
        try:
            write_json(kept, {"path": env})
        except OSError:
            pass


def _read_mode(p):
    try:
        with open(p, encoding="utf-8") as f:
            o = json.load(f)
    except (OSError, ValueError):
        return {"mode": "normal", "set": None, "until": None}
    if not isinstance(o, dict):
        return {"mode": "normal", "set": None, "until": None}
    until = parse_time(o.get("until"))
    if o.get("mode") not in ("using", "paused"):
        return {"mode": "normal", "set": o.get("set"), "until": None}
    if until and until < now():
        return {"mode": "normal", "set": iso(until), "until": None}
    return o


def mode_now():
    """The person at the computer: {"mode": normal|using|paused, "set", "until"}. An expired mode reads as normal.
    When there are two files (see mode_files), the stricter one counts."""
    return max((_read_mode(p) for p in mode_files()), key=lambda o: MODE_RANK.get(o.get("mode"), 0))


def _remove_quiet(p):
    try:
        os.remove(p)
    except OSError:
        pass


_DASH_KEY_SLOT = []


def _dashboard_key_kept():
    """The key a dashboard restarting on a changed file handed over (in a private file named for its process), or
    "". Read once and removed."""
    was = os.environ.pop("STUDIO_LOCK_DASHBOARD_KEY_FROM", "")
    if not was.isdigit():
        return ""
    _DASH_KEY_SLOT[:] = [was]                           # a later restart hands over under the same name: on Windows
                                                        # the first starter restarts with this name again
    p = path("dashboard.key.%s" % was)
    d = _read_json(p) or {}
    key = str(d.get("key") or "") if isinstance(d, dict) else ""
    last = d.get("last") if isinstance(d, dict) else None
    if isinstance(last, (int, float)) and not isinstance(last, bool) and math.isfinite(last) and \
            0 <= time.time() - last < 24 * 3600:
        DASH_LAST[:] = [float(last)]                    # a background page keeps its idle clock across a restart
    _remove_quiet(p)
    return key if re.match(r"^[A-Za-z0-9_-]{20,64}$", key) else ""


def mode_loosens(mode, hours=None):
    """Would this lift some of what holds agents back now: a lower mode, or the same one ending sooner?"""
    cur = mode_now()
    have, want = MODE_RANK.get(cur.get("mode"), 0), MODE_RANK.get(mode, 0)
    if want != have or want == 0:
        return want < have
    ends, until = parse_time(cur.get("until")), (now() + datetime.timedelta(hours=hours)) if hours else None
    return until is not None and (ends is None or until < ends)


def set_mode(mode, hours=None, by="command line", failed=None):
    """Write the switch to every mode file. A file that can't be written (the kit's, on a drive that's gone) never
    stops the others: it is added to `failed` (path, why) and the history, and the caller says so."""
    o = {"mode": mode, "set": iso(), "by": by,
         "until": iso(now() + datetime.timedelta(hours=hours)) if hours and mode != "normal" else None}
    for i, p in enumerate(mode_files()):                # the kit's format: these four keys, compact JSON
        tmp = p + ".tmp.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
        try:
            if i == 0:
                os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(o, f)
            replace_retry(tmp, p)
        except OSError as e:
            try:
                os.remove(tmp)
            except OSError:
                pass
            if failed is not None:
                failed.append((p, "%s: %s" % (type(e).__name__, e.strerror or e)))
            log_event("mode_file_failed", file=os.path.basename(p), why=type(e).__name__)
    log_event("mode", mode=mode, until=o["until"], by=by)
    audit("setting", "mode becomes %s%s" % (mode, " until %s" % o["until"] if o["until"] else ""), by=by)
    return o


MIRROR_APP = "Studio Lock v3"                         # the v2 sheet v3 and the kit keep in step for v2 copies


def legacy_sheet(p, mirror_ok=False):
    """Who holds an older Studio Lock's sign-out sheet at path p (the kit's phone_lock.json, or v2's whole-PC
    studio_lock.json), as text, or None. A sheet whose process is gone or that is an hour past its estimate is free,
    as the kit judges it. With mirror_ok, v3's own mirror of its bookings doesn't count (they're on the board)."""
    try:
        with open_regular(p) as f:
            s = json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return "a sign-out sheet that is being written (%s)" % os.path.basename(p)
    if not isinstance(s, dict) or (mirror_ok and (s.get("app") or s.get("game")) == MIRROR_APP):
        return None
    if s.get("machine", s.get("host")) in (None, socket.gethostname()) and not pid_alive(s.get("pid")):
        return None
    try:
        if (minutes_since(s.get("started")) or 0) > float(s.get("expected_minutes") or 0) + 60:
            return None
    except (TypeError, ValueError):
        pass
    return "%s (an older Studio Lock's sheet) for %r since %s" % (s.get("app") or s.get("game") or "an app",
                                                                    s.get("job"), s.get("started"))


def legacy_holders(cfg, names):
    """Why an older sheet stops this job, or None. Config: "legacy_pc_sheet" (v2's whole-PC sheet: any job waits)
    and, per resource, "legacy_sheet" (for example the kit's phone_lock.json for the test phone)."""
    if cfg.get("legacy_pc_sheet"):
        who = legacy_sheet(cfg["legacy_pc_sheet"], mirror_ok=True)
        if who:
            return "the whole computer is held by %s" % who
    for n in names:
        p = (cfg["resources"].get(n) or {}).get("legacy_sheet")
        who = legacy_sheet(p) if p else None
        if who:
            return "%s is signed out by %s" % (n, who)
    return None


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


# ================================================================ Studio Lock 4: sleep and lid close
# Wall-clock time keeps running while the computer sleeps; "awake" time does not. Comparing the two shows a sleep, so
# a job that spanned one is recorded but not learned from, and a wake doesn't expire the whole queue at once. Awake
# time: QueryUnbiasedInterruptTime on Windows (its time.monotonic counts sleep), CLOCK_MONOTONIC on Linux,
# CLOCK_UPTIME_RAW on macOS. Elsewhere time.monotonic, and no cross-process sleep detection.

SLEEP_GAP_SECONDS = 180       # wall time running this far ahead of awake time means the computer slept


def clocks():
    """(wall seconds, awake seconds, boot time in wall seconds or None)."""
    wall = time.time()
    try:
        if IS_WIN:
            import ctypes
            k = ctypes.windll.kernel32
            t = ctypes.c_ulonglong()
            k.GetTickCount64.restype = ctypes.c_ulonglong
            if k.QueryUnbiasedInterruptTime(ctypes.byref(t)):
                return wall, t.value / 1e7, wall - k.GetTickCount64() / 1000.0
        elif hasattr(time, "CLOCK_BOOTTIME"):
            return wall, time.clock_gettime(time.CLOCK_MONOTONIC), wall - time.clock_gettime(time.CLOCK_BOOTTIME)
        elif hasattr(time, "CLOCK_UPTIME_RAW"):
            return wall, time.clock_gettime(time.CLOCK_UPTIME_RAW), wall - time.clock_gettime(time.CLOCK_MONOTONIC)
    except (OSError, AttributeError, ValueError):
        pass
    return wall, time.monotonic(), None


def clock_stamp():
    wall, awake, boot = clocks()
    return {"wall": round(wall, 1), "awake": round(awake, 1), "boot": None if boot is None else round(boot)}


def slept_seconds(stamp):
    """How long the computer slept since this stamp, or None when that can't be known (no stamp, another boot)."""
    wall, awake, boot = clocks()
    try:
        if boot is None or stamp.get("boot") is None or abs(boot - stamp["boot"]) > 120:
            return None
        d_awake, d_wall = awake - float(stamp["awake"]), wall - float(stamp["wall"])
    except (AttributeError, KeyError, TypeError, ValueError):
        return None
    return max(0.0, d_wall - d_awake) if d_awake >= 0 else None


def awake_minutes_since(when, stamp=None):
    """Minutes since a time on the board, not counting any sleep in between (when that can be known)."""
    m = minutes_since(when)
    slept = slept_seconds(stamp) if m is not None else None
    return max(0.0, m - slept / 60) if slept else m


def mark_sleep(row, slept):
    """A released job that spanned a sleep is kept in the history but left out of learning: its measurements move
    under "measured_across_sleep", where neither v3 nor v4 learns from them."""
    slept = max(slept or 0, float(row.pop("slept_seconds", 0) or 0))
    if slept <= SLEEP_GAP_SECONDS:
        return row
    row.update(learn=False, slept_minutes=round(slept / 60, 1))
    if row.get("held_minutes") is not None:
        row["awake_minutes"] = round(max(0.0, row["held_minutes"] - slept / 60), 1)
        row["off_by_minutes"] = round(row["awake_minutes"] - float(row.get("expected_minutes") or 0), 1)
    row["measured_across_sleep"] = {k: row.pop(k) for k in ("avg_cores", "peak_cores", "peak_mem_gb", "cpu_seconds",
                                                            "gpu_avg", "gpu_max") if k in row}
    return row


# ---------------------------------------------------------------- what a job costs

def job_key(job):
    return re.sub(r"\s+", " ", re.sub(r"[0-9a-f]{7,40}|\d+(\.\d+)*", "#", str(job).lower())).strip()[:80]


def learned_cost(owner, task_type, job):
    runs = learned_stats()["costs"].get("%s|%s|%s" % (owner, task_type, job_key(job)), [])[-5:]
    if len(runs) < 3:
        return None
    cpu = max(1, math.ceil(max(r[0] for r in runs) * 1.25))
    mem = math.ceil(max(r[1] for r in runs) * 1.25 + 0.5)
    return cpu, float(mem), any(r[2] >= 50 for r in runs)


def job_cost(cfg, owner, task_type, job, names, cpu=None, mem=None, gpu=False, cmd_key=None, command=None):
    if v4_owner(owner):
        return job_cost_v4(cfg, owner, task_type, job, names, cpu, mem, gpu, cmd_key, command)
    d_cpu, d_mem, d_gpu = TYPES.get(task_type, TYPES["other"])
    learned = learned_cost(owner, task_type, job)
    src = "measured" if learned else "default"
    if learned:
        d_cpu, d_mem = learned[0], learned[1]
        d_gpu = d_gpu or learned[2]
    named_gpu = any((cfg["resources"].get(n) or {}).get("gpu") for n in names)
    if cpu is not None or mem is not None or gpu:
        src = "given"
    m = machine(cfg)
    return {"cpu": min(m["budget_cores"], max(1, int(cpu if cpu is not None else d_cpu))),
            "mem_gb": min(m["budget_memory_gb"], max(0.5, float(mem if mem is not None else d_mem))),
            "gpu": bool(gpu or d_gpu or named_gpu), "source": src}


# ================================================================ Studio Lock 4: learned stats, cached; history rotation
# A claim used to re-read megabytes of history. Now a small cache file next to the history keeps what was learned
# (costs, run times, failures, first asks) and reads only the lines added since; it starts over when the history file
# changes in any other way. Past 8 MB the history moves to history.jsonl.1 (one old file is kept) and the cache keeps
# everything learned from it.

HISTORY_ROTATE_BYTES = 8_000_000
STATS_KEYS = 3000             # at most this many jobs remembered per kind of stat; the least recent go first


STATS_VERSION = 5             # 2: adds "learn" (costs by command fingerprint); 3: those keys are redacted; 4: file
#                               and class names in them are kept (review 4), so a cache keyed the old way is rebuilt;
#                               5: the learned memory of graphics jobs is folded again (spill is never added to it)
LEARN_KEEP = 20               # samples kept per command, job or owner and type


def _stats_fresh():
    return {"costs": {}, "runs": {}, "fails": {}, "ratio": {}, "by_type": {}, "asked": {}, "learn": {}}


def _remember(d, key, value, keep):
    v = d.pop(key, [])                                  # re-inserted last: the dict keeps the most recent at the end
    d[key] = (v + [value])[-keep:]
    while len(d) > STATS_KEYS:
        d.pop(next(iter(d)))


def _num(x):
    try:
        return None if x is None or isinstance(x, bool) else float(x)
    except (TypeError, ValueError):
        return None


def learn_keys(owner, task_type, job, cmd_key):
    """Where Studio Lock 4 looks for what a job costs, most specific first: the command fingerprint, the job name,
    then the owner's jobs of that type."""
    keys = ["c\n" + redact(cmd_key, names=True)] if cmd_key else []   # the kit's rows aren't redacted; ours are
    return keys + ["j\n%s\n%s" % (owner, job_key(job)), "a\n%s\n%s" % (owner, task_type or "other")]


def _learn_add(st, r):
    """One finished run as a sample [peak memory GB, cores, minutes, crowded, graphics peak, graphics memory GB, disk
    growth GB (None when another job shared the disk meanwhile), clean timing, used several cards] under each of its
    keys (samples
    from before Studio Lock 4 M4b have only the first five).
    The memory is the whole tree's peak plus the shared daemons' growth when Studio Lock 4 measured them."""
    full = (_num(r.get("tree_peak_gb")) or 0.0) + (_num(r.get("daemon_mem_gb")) or 0.0)
    mem = max([x for x in (_num(r.get("peak_mem_gb")), full or None) if x is not None] or [None])
    # gpu_spill_gb is never added: on Windows, the only place it is read, the job's peak (the job object's commit)
    # is expected to hold it already (WDDM backs graphics allocations with committed memory; the diag_ fields of
    # graphics jobs are there to confirm it on real machines).
    sample = [mem, _num(r.get("peak_cores")) or _num(r.get("avg_cores")), _num(r.get("held_minutes")),
              r.get("crowded") if isinstance(r.get("crowded"), bool) else None, _num(r.get("gpu_max")) or 0.0,
              _num(r.get("gpu_mem_gb")), None if r.get("disk_shared") else _num(r.get("disk_gb")),
              {"clean": True, "disturbed": False}.get(r.get("timing")), bool(r.get("gpu_multi"))]
    for k in learn_keys(r.get("owner"), r.get("type"), r.get("job"), r.get("cmd_key")):
        _remember(st.setdefault("learn", {}), k, sample, LEARN_KEEP)


def _stats_add(st, r):
    r = row_norm(r)
    kind, owner, job = r.get("kind"), r.get("owner"), r.get("job")
    if kind == "busy":
        st["asked"].setdefault("%s\n%s" % (owner, job), r.get("time"))
        while len(st["asked"]) > STATS_KEYS:
            st["asked"].pop(next(iter(st["asked"])))
    elif kind == "claimed":
        st["asked"].pop("%s\n%s" % (owner, job), None)
    if kind == "released" and r.get("learn") is False and _num(r.get("mem_floor_gb")):
        try:                                            # a run that ran out of memory teaches only a floor
            _learn_add(st, {"owner": owner, "type": r.get("type"), "job": job, "cmd_key": r.get("cmd_key"),
                            "peak_mem_gb": r["mem_floor_gb"]})
        except (TypeError, ValueError):
            pass
    if kind != "released" or r.get("learn") is False:
        return
    try:
        _learn_add(st, r)
    except (TypeError, ValueError):
        pass
    try:
        if r.get("avg_cores") is not None and r.get("peak_mem_gb") is not None:
            _remember(st["costs"], "%s|%s|%s" % (owner, r.get("type"), r.get("job_key")),
                      [float(r.get("peak_cores") or r["avg_cores"]), float(r["peak_mem_gb"]),
                       float(r.get("gpu_max") or 0)], 5)
        if r.get("held_minutes") is not None:
            mins, fp = max(0.05, float(r["held_minutes"])), fingerprint(owner, r.get("type"), job)
            _remember(st["runs"], fp, mins, 20)
            _remember(st["by_type"], r.get("type") or "other", mins, 20)
            f = st["fails"].pop(fp, [0, 0])
            f[0 if (r.get("outcome") or "ok") == "ok" else 1] += 1
            st["fails"][fp] = f
            if r.get("expected_minutes"):
                _remember(st["ratio"], str(owner), mins / float(r["expected_minutes"]), 20)
    except (TypeError, ValueError):
        pass


def _head(p, n):
    try:
        with open(p, "rb") as f:
            return f.read(n).hex()
    except OSError:
        return None


def _fold(st, p, start):
    """Add the whole lines of p from byte `start`; returns where the next read starts."""
    try:
        with open(p, "rb") as f:
            f.seek(start)
            for line in f:
                if not line.endswith(b"\n"):
                    break                               # a line still being written: next time
                start += len(line)
                try:
                    _stats_add(st, json.loads(line.decode("utf-8")))
                except ValueError:
                    pass
    except OSError:
        pass
    return start


STATS_SAVE_BYTES = 64 * 1024   # the stats cache file is rewritten once this much new history has been folded in
_STATS = {}                    # this process's copy: the history it was folded from, and how far


def file_sig(p):
    """What changes whenever a file is written: its size, time and identity. On Windows the clock behind file times
    ticks about every 15 ms, so two writes in one tick (same size) look unchanged by size and time alone; a file
    replaced by a new one (write_json, a rotated history) has a new identity."""
    st = os.stat(p)
    return st.st_mtime_ns, st.st_size, st.st_ino


def learned_stats():
    """What the history has taught so far: this process's copy while the history is unchanged, brought up to date
    in memory when it grew; else the cache file, brought up to date. The cache file is rewritten only after
    STATS_SAVE_BYTES of new history (or a rebuild), never on every new line."""
    hp = history_path()
    try:
        info = os.stat(hp)
    except OSError:
        info = None
    m = _STATS
    if info is not None and m.get("hp") == (hp, home_dir()):
        if m["key"] == (info.st_size, info.st_mtime, info.st_ino):
            return m["st"]
        if m["size"] <= info.st_size and m["head_len"] and _head(hp, m["head_len"]) == m["head"]:
            end = _fold(m["st"], hp, m["size"])         # the same file, grown: fold only the new lines
            m.update(size=end, key=(info.st_size, info.st_mtime, info.st_ino) if end == info.st_size else None)
            if end - m["saved"] >= STATS_SAVE_BYTES:
                _save_stats(m, info)
            return m["st"]
    m.clear()
    return _stats_from_file(hp, info)


def _save_stats(m, info):
    try:
        write_json(path("history.stats.json"), {"v": STATS_VERSION, "size": m["size"], "mtime": info.st_mtime if
                                                m["size"] == info.st_size else None, "ino": info.st_ino,
                                                "head_len": m["head_len"],
                                                "head": m["head"], "stats": m["st"]})
        m["saved"] = m["size"]
    except OSError:
        pass


def _stats_from_file(hp, info):
    """learned_stats without this process's copy: the cache file, brought up to date (and kept as the copy)."""
    cp = path("history.stats.json")
    try:
        with open(cp, encoding="utf-8") as f:
            cache = json.load(f)
        if cache.get("v") != STATS_VERSION or not isinstance(cache.get("stats"), dict):
            cache = {}
    except (OSError, ValueError, AttributeError):
        cache = {}
    if info is None:
        return cache.get("stats") or _stats_fresh()
    n = int(cache.get("head_len") or 0)
    if cache.get("size") == info.st_size and cache.get("mtime") == info.st_mtime and cache.get("ino") in (
            None, info.st_ino):                         # (a cache from before "ino": size and time, as then)
        st, start, saved = cache["stats"], info.st_size, info.st_size
    elif cache and n and _head(hp, n) == cache.get("head") and cache.get("size", 0) <= info.st_size:
        st, start, saved = cache["stats"], cache["size"], cache["size"]   # the same file, grown: the new lines
    elif cache and n and _head(hp + ".1", n) == cache.get("head"):
        st, start, saved = cache["stats"], 0, -STATS_SAVE_BYTES
        _fold(st, hp + ".1", cache.get("size", 0))      # it was rotated: finish the old file, then the new one
    else:
        st, start, saved = _stats_fresh(), 0, -STATS_SAVE_BYTES   # anything else: start over from both files
        _fold(st, hp + ".1", 0)
    end = _fold(st, hp, start)
    n = min(256, end)
    m = _STATS
    m.update(hp=(hp, home_dir()), st=st, size=end, key=(info.st_size, info.st_mtime, info.st_ino) if end ==
             info.st_size else None,
             head_len=n, head=_head(hp, n), saved=saved)
    if end - saved >= STATS_SAVE_BYTES:
        _save_stats(m, info)
    return st


def rotate_history():
    """Move a history past 8 MB to history.jsonl.1, after folding it into the learned stats."""
    hp = history_path()
    flag = hp + ".rotating"
    try:
        os.close(os.open(flag, os.O_CREAT | os.O_EXCL | os.O_WRONLY))
    except OSError:
        try:
            if time.time() - os.path.getmtime(flag) > 120:
                os.remove(flag)                         # left behind by a process that stopped mid-rotation
        except OSError:
            pass
        return
    try:
        if os.path.getsize(hp) > HISTORY_ROTATE_BYTES:
            learned_stats()
            if _STATS.get("hp") == (hp, home_dir()) and _STATS["saved"] < _STATS["size"]:
                _save_stats(_STATS, os.stat(hp))         # the cache holds everything before the file moves
            os.replace(hp, hp + ".1")                   # on Windows this fails while another write is open: next time
    except OSError:
        pass
    finally:
        try:
            os.remove(flag)
        except OSError:
            pass


# ---------------------------------------------------------------- booking

def refusal(b, me, c, names, lv, untracked, mode, cfg):
    m = machine(cfg)
    why = lockdown_refusal()
    if why:
        return why
    if mode["mode"] == "paused":
        return "the person at this computer paused new jobs"
    if mode["mode"] == "using" and not is_light(c):
        return "the person at this computer is using it, so only light jobs start (2 cores, 4 GB, no graphics)"
    why = device_refusal(b, names, untracked)
    if why:
        return why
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
    elders = elders_before(b, me)
    if elders and not is_light(c):
        e = elders[0]
        ec = {"cpu": e["cpu"], "mem_gb": e["mem_gb"], "gpu": e.get("gpu")}
        if (not fits(b, [c, ec], m) or (c["gpu"] and ec["gpu"])
                or set(e.get("resources") or []) & set(names)):
            return "waiting behind %s (%r), which has waited %.0f minutes" % (e["owner"], e["job"],
                                                                                minutes_since(e["since"]))
    return None


def queued_at(q):
    """When a waiting job joined the line. Overnight entries keep it in "queued" (Studio Lock 4 only), with "since"
    kept fresh, so v3 and the kit never count them as fair turns."""
    return q.get("queued") or q.get("since")


WAITER_GONE_MINUTES = 5         # a waiter whose process ended keeps its turn this long (time to ask again)


def waiter_gone(q):
    """A job that waited on purpose (run or claim --wait) whose waiting process ended and that hasn't asked again
    for a few minutes: it no longer holds others back (its entry is forgotten later, as before)."""
    if not q.get("wait_pid") or q.get("host") not in (None, socket.gethostname()):
        return False
    age = awake_minutes_since(q.get("seen"), q.get("seen_clock"))
    return (age is None or age >= WAITER_GONE_MINUTES) and bool(proc_gone(q["wait_pid"], q.get("wait_pid_start")))


def elders_before(b, me):
    """Waiting jobs that keep their place (fair turns), oldest first. Only ones that started waiting before this job
    count, or two long waiters and one free slot would each yield to the other forever (the kit's 3.0.1 fix). Times
    are compared as times, never as text: offsets can differ."""
    mine = next((q for q in b["queue"] if same(q, me)), None)
    my_since = (parse_time(mine.get("since")) if mine else None) or now()
    out = [(parse_time(q.get("since")), q) for q in b["queue"] if not same(q, me) and q.get("lane") != "overnight"
           and not waiter_gone(q)]
    out = [(t, q) for t, q in out if t is not None and t < my_since
           and (now() - t).total_seconds() / 60 >= FAIR_AFTER_MINUTES]
    return [q for _, q in sorted(out, key=lambda x: x[0])]


def device_refusal(b, names, untracked, counted=None):
    """`counted` (Studio Lock 4): the encoder is shared up to the number of video encoders, not one at a time."""
    for n in names:
        if n in b["down"]:
            return "%s is down: %s" % (n, b["down"][n].get("why"))
        if n == "encoder" and counted is not None:
            why = encoder_refusal(b, counted)
            if why:
                return why
            continue
        h = next((h for h in b["holds"] if n in (h.get("resources") or [])), None)
        if h:
            return "%s is signed out by %s for %r until about %s" % (n, h["owner"], h["job"], ends_at(h))
        s = legacy_slip(n)
        if s:
            return "%s is signed out by %s (Studio Lock 1 or 2) for %r" % (n, s.get("owner"), s.get("job"))
        if untracked.get(n):
            return "%s is in use without a booking by: %s" % (n, ", ".join(untracked[n][:3]))
    return None


# ================================================================ Studio Lock 4: processor is soft, memory is hard
# For owners under the v4 gate. A job that runs out of memory crashes (or freezes the computer); a job that gets too
# little processor only runs slower. So memory is booked by the job's learned peak and must fit twice: in the booked
# budget, and in the memory free right now with the person's room kept. Cores are not a gate: a job starts when the
# processor isn't busy and runs at low priority; its booked cores are kept for fairness and reporting.

def free_after_floor(m, lv, b):
    """How much memory must still be free after a job starts. The person's kept share already holds what they use,
    so only the part of it they aren't using yet must stay free, and never less than 10% of memory (between 1.5 and
    4 GB): below that the desktop starts to stall."""
    using = m["memory_gb"] - lv["avail_gb"] - sum(float(h.get("mem_gb") or 0) for h in b["holds"])
    return max(1.5, min(4.0, 0.1 * m["memory_gb"]), m["keep_memory_gb"] - max(0.0, using))


def refusal_v4(b, me, c, names, lv, untracked, mode, m, beside=None):
    why = lockdown_refusal()
    if why:
        return why
    if mode["mode"] == "paused":
        return "the person at this computer paused new jobs"
    why = guard_hold()
    if why:
        return why
    if mode["mode"] == "using" and not is_light(c):
        return "the person at this computer is using it, so only light jobs start (2 cores, 4 GB, no graphics)"
    why = device_refusal(b, names, untracked, {"encoders": m.get("encoders")})
    if why:
        return why
    gpu, mem = booked(b)[2], sum(counted_mem(h, beside, me) for h in b["holds"])
    if mem + c["mem_gb"] > m["budget_memory_gb"] + 1e-9:
        return ("not enough room in the shared memory: this job needs %.1f GB (%s); %.1f GB of %.0f GB is free%s" %
                (c["mem_gb"], c.get("basis") or c["source"], max(0.0, m["budget_memory_gb"] - mem),
                 m["budget_memory_gb"], " (you are at the computer, so more is kept for you)" if m.get("present")
                 else ""))
    why = graphics_fit(b, c, lv)[0]
    if why:
        return why
    if lv.get("pressure") == "critical":
        return "the computer is short of memory right now (the system reports critical memory pressure)"
    if lv.get("commit_free_gb") is not None and lv["commit_free_gb"] - c["mem_gb"] < 1:
        return "the system's memory limit (commit limit) is nearly reached (%.1f GB left)" % lv["commit_free_gb"]
    if lv.get("avail_gb") is not None:
        lv = dict(lv, avail_gb=lv["avail_gb"] + reclaimable(b))   # what jobs paused for urgent work may give up
        floor = free_after_floor(m, lv, b)
        if lv["avail_gb"] - c["mem_gb"] < floor:
            return ("too little free memory right now: %.1f GB free, this job needs %.1f GB and %.1f GB stays free "
                    "for you" % (lv["avail_gb"], c["mem_gb"], floor))
    if not is_light(c) and disk_busy_refusal(lv.get("disk") or {}):
        return disk_busy_refusal(lv["disk"])
    if not is_light(c) and lv.get("cpu") is not None and lv["cpu"] > m.get("busy_cpu", BUSY_CPU):
        return "the computer is busy right now (processor at %.0f%%%s)" % (
            lv["cpu"], "; you are at the computer, so new jobs wait above %d%%" % m["busy_cpu"] if m.get("present")
            else "")
    elders = elders_before(b, me)
    if elders and not is_light(c):
        e = elders[0]
        if (mem + c["mem_gb"] + float(e.get("mem_gb") or 0) > m["budget_memory_gb"] + 1e-9
                or (c["gpu"] and e.get("gpu") and (gpu_exclusive(c) or gpu_exclusive(e)))
                or one_at_a_time(e.get("resources"), m) & set(names)):
            return "waiting behind %s (%r), which has waited %.0f minutes" % (e["owner"], e["job"],
                                                                                minutes_since(e["since"]))
    return None


# ================================================================ Studio Lock 4: the owner gate and the planner
# New rules that change who starts when apply only to owners listed in STUDIO_LOCK_V4_OWNERS (comma separated, "*"
# for everyone); everyone else gets exactly the v3 rules. For a listed owner whose job fits by the v3 rules, the
# planner may still let a waiting job go first, but only one whose agent asked in the last few minutes, so the
# computer never sits idle for an agent that isn't there. Any planner error, or a plan that takes over 200 ms, falls
# back to the v3 rules and the history says why.

PLANNER_BUDGET_SECONDS = 0.2
PLANNER_ACTIVE_MINUTES = 3


def v4_owner(owner):
    names = [n.strip().casefold() for n in os.environ.get("STUDIO_LOCK_V4_OWNERS", "").split(",") if n.strip()]
    return "*" in names or str(owner).casefold() in names


def planner_knowledge():
    try:
        return Knowledge.from_stats(learned_stats())
    except Exception as e:                              # no stats: plan with the agents' own estimates
        log_event("planner_fallback", why="stats: %s: %s" % (type(e).__name__, e))
        return Knowledge()


def planner_refusal(b, me, task_type, c, names, minutes, blocked, k, m, weigh=None, me_entry=None):
    """Why the planner lets a waiting job go first, or None (start now). `weigh(entry)` multiplies a job's weight by
    its priority level (Studio Lock 4, milestone 3)."""
    t0 = time.perf_counter()
    try:
        def entry(i, owner, job, kind, cost, res, stated, waited, on_purpose, q=None):
            fp = fingerprint(owner, kind, job)
            w = dict(id=i, owner=owner, job=job, type=kind, cpu=asked_cpu(cost), mem_gb=float(cost["mem_gb"]),
                     gpu=gpu_exclusive(cost), resources=list(res or []), waited=waited, blocked=on_purpose, fp=fp,
                     dur=k.minutes(fp, owner, kind, stated)[0], fail_p=k.fail_rate(fp))
            w["weight"] = job_weight(w) * (weigh(q) if weigh and q else 1.0)
            return w
        mine = next((q for q in b["queue"] if same(q, me)), None)
        waiting = [entry("me", me[0], me[1], task_type, c, names, minutes,
                         minutes_since(mine["since"]) or 0.0 if mine else 0.0, blocked, me_entry)]
        for i, q in enumerate(b["queue"]):
            age = awake_minutes_since(q.get("seen"), q.get("seen_clock"))
            if not same(q, me) and age is not None and age < PLANNER_ACTIVE_MINUTES and q.get("lane") != "overnight":
                waiting.append(entry("q%d" % i, q["owner"], q["job"], q.get("type") or "other", q, q.get("resources"),
                                     q.get("expected_minutes"), minutes_since(q.get("since")) or 0.0,
                                     bool(q.get("waiting_on_purpose")), q))
        if len(waiting) == 1:
            return None
        running = [dict(cpu=asked_cpu(h), mem_gb=counted_mem(h, m.get("beside"), me), gpu=gpu_exclusive(h),
                        resources=h.get("resources") or [], type=h.get("type"),
                        finish=max(0.5, float(h.get("expected_minutes") or 0) - (minutes_since(h.get("started")) or 0)))
                   for h in b["holds"]]
        key = json.dumps([sorted([[w["id"], w["owner"], w["job"], w["type"], w["cpu"], w["mem_gb"], w["gpu"],
                                   w["resources"], w["blocked"], round(w["dur"], 3), round(w["weight"], 6),
                                   int(w["waited"])] for w in waiting], key=str),
                          sorted([[r["cpu"], r["mem_gb"], r["gpu"], r["resources"], r["type"], int(r["finish"])]
                                  for r in running], key=str),
                          [m.get(x) for x in ("budget_cores", "budget_memory_gb", "encoders", "beside")], board_path()],
                         default=str)
        if _PLAN.get("key") == key and 0 <= time.time() - _PLAN["t"] < PLAN_REUSE_SECONDS:
            ids = {w["id"]: w for w in waiting}
            order, sched = [ids[i] for i in _PLAN["order"]], _PLAN["sched"]
        else:
            order, sched, _ = best_order(waiting, running, m)
            took = time.perf_counter() - t0
            if took > PLANNER_BUDGET_SECONDS:
                planner_fallback(me, "the plan took %.0f ms" % (took * 1000))
                return None
            _PLAN.update(key=key, t=time.time(), order=[w["id"] for w in order], sched=sched)
        if sched.get("me", (0.0, 0.0))[0] < 0.5:
            return None
        first = next((w for w in order if w["id"] != "me" and sched[w["id"]][0] < 0.5), None)
        if first is None:
            return None
        bits = [x for x, on in (("its agent is waiting on it", first["blocked"]), ("it's quick", first["dur"] <= 5),
                                ("it has waited longest", first["waited"] >= FAIR_AFTER_MINUTES)) if on]
        PLAN_NOTE["wait"] = float(sched["me"][0])
        return "letting %s (%r) start first%s; yours starts in about %s (Studio Lock 4 planner)" % (
            first["owner"], first["job"], ": " + ", ".join(bits) if bits else "", fmt_minutes(sched["me"][0]))
    except Exception as e:
        planner_fallback(me, "%s: %s" % (type(e).__name__, e))
        return None


PLAN_REUSE_SECONDS = 10         # the same waiting and running jobs (to the minute) reuse this process's plan this long
_PLAN = {}
_FALLBACK = {}


def planner_fallback(me, why):
    """Write down that the planner stepped aside (the v3 rules decided), at most once a minute per reason."""
    k = (history_path(), re.sub(r"\d+", "#", why))
    if 0 <= time.time() - _FALLBACK.get(k, -1e9) < 60:
        return
    _FALLBACK[k] = time.time()
    log_event("planner_fallback", owner=me[0], job=me[1], why=why)


def ends_at(h):
    t = parse_time(h.get("started"))
    try:
        return (t + datetime.timedelta(minutes=float(h.get("expected_minutes") or 0))).strftime("%H:%M")
    except TypeError:
        return "unknown"


# ---------------------------------------------------------------- Studio Lock 4: numbers the history keeps for metrics
# Small numbers only, never words about the person: what room there was when a job was told to wait, what was
# predicted and what happened, who changed what. Old rows without these fields are read as they always were.

_PROJECTS = {}
LAST_ROOM = {}              # the room and the ask at this process's last booking try (for the history rows)
PLAN_NOTE = {}              # the planner's own estimate for the last try: {"wait": minutes}


def project_of(cwd=None):
    """The folder name of the git project a job runs in (the folder that holds .git, looked for upward from its
    folder), else the folder's own name. Never a path."""
    try:
        d = os.path.abspath(cwd or os.getcwd())
    except OSError:
        return None
    if d in _PROJECTS:
        return _PROJECTS[d]
    top, cur = None, d
    for _ in range(16):
        if os.path.exists(os.path.join(cur, ".git")):
            top = cur
            break
        up = os.path.dirname(cur)
        if up == cur:
            break
        cur = up
    base = top or d
    home = os.path.abspath(os.path.expanduser("~"))
    name = None if os.path.dirname(base) == base or os.path.normcase(base) == os.path.normcase(home) else \
        (os.path.basename(base.rstrip("/\\")) or None)
    if name:
        try:
            import getpass
            mine = {w.lower() for w in re.split(r"[^0-9A-Za-z]+", getpass.getuser()) if len(w) > 2}
        except Exception:
            mine = set()
        if mine & {w.lower() for w in re.split(r"[^0-9A-Za-z]+", name)}:
            name = None                                 # a folder named after the person is no project name
    name = name[:60] if name else None
    if len(_PROJECTS) > 64:
        _PROJECTS.clear()
    _PROJECTS[d] = name
    return name


def agent_of(owner, own=False):
    """claude, codex, antigravity... from the owner's own spelling (claude@folder), else (for this process's own
    jobs) the agent's environment, else the agent program it runs under (its parent processes). A launcher that sets
    STUDIO_LOCK_OWNER to an app's name ("Crescent Lands") still gets the agent recorded."""
    return (detected_agent()[0] if own else None) or owner_agent(owner)


def owner_agent(owner):
    """The agent in an owner's own spelling, agent@folder (claude@app, agy@app, cursor-agent@app), or None. A bare
    name is a project or a person, never an agent (amp-site, copilot-notes). Known names first, longest first."""
    o = str(owner or "")
    if "@" not in o:
        return None
    head = (agent_value(o.split("@", 1)[0], lower=True) or "").replace(" ", "-")
    if not head:
        return None
    known = agent_name(head)
    if known:
        return known
    for n in AGENT_NAMES_LONGEST:                       # codex-2@app, claude-review@app
        if head.startswith(n + "-"):
            return AGENT_PROGRAM_NAMES.get(n, n)
    return head[:30]


_DETECTED = {}


def detected_agent():
    """(agent, "env" or "parent") for this process, or (None, None): the documented markers first, then the agent
    program among its parent processes. The parent processes are read once per process (the process table is not
    cheap on Windows); the environment is read each time (it costs nothing)."""
    name = env_agent()
    if name:
        return name, "env"
    name = parent_agent_cached()
    return (name, "parent") if name else (None, None)


def parent_agent_cached():
    key = (os.getpid(), parent_agent)                   # a test that swaps parent_agent gets a fresh answer
    if key not in _DETECTED:
        if len(_DETECTED) > 8:
            _DETECTED.clear()
        try:
            _DETECTED[key] = parent_agent()
        except Exception:
            _DETECTED[key] = None
    return _DETECTED[key]


def by_whom():
    """person or agent: an agent's command runs under an agent program, a person's does not."""
    try:
        return "agent" if any_agent_env() or detected_agent()[0] or parent_any_agent() else "person"
    except Exception:
        return "person"


AGENT_FIELD_MAX = 40


def agent_value(v, lower=False):
    """A short field (a version, a model, an effort level) safe for the history: line breaks and tabs become spaces,
    control and format characters (Unicode Cc and Cf) are dropped before secrets are redacted (so a hidden character
    can't split a key and let its tail through), and it is cut to 40 characters. None when nothing is left."""
    import unicodedata
    if v is None or isinstance(v, (dict, list, tuple, bool)):
        return None
    s = "".join(" " if ch.isspace() else ch for ch in str(v)[:200])
    s = "".join(ch for ch in s if unicodedata.category(ch) not in ("Cc", "Cf"))
    s = " ".join(redact(s, names=True).split())[:AGENT_FIELD_MAX].strip()
    return (s.lower() if lower else s) or None


AI_AGENT_FORM = re.compile(r"^([a-z0-9][a-z0-9.-]*?)_(\d+\.\d+[0-9a-z.+-]*)_agent$")   # claude-code_2.1.300_agent


def agent_name(v):
    """One of the short names (claude, codex, antigravity, cursor, gemini, copilot, opencode, amp, cline, hermes,
    openclaw), from a tool's own spelling of itself (also Claude Code's AI_AGENT form, claude-code_VERSION_agent);
    None when it isn't one of them."""
    low = (agent_value(v, lower=True) or "").replace(" ", "-")
    m = AI_AGENT_FORM.match(low)
    if m:
        low = m.group(1)
    return AGENT_ALIASES.get(low) or AGENT_PROGRAM_NAMES.get(low) or (low if low in AGENT_NAMES else None)


AGENT_VERSION_TOOLS = {"claude": "claude"}      # `claude --version` (Claude Code CLI reference): prints, exits
AGENT_VERSION_SECONDS = 8
AGENT_SOURCES = ("env", "parent", "owner", "self", "reported")


def _parent_programs(levels=8):
    """The full paths of this process's parent programs, nearest first (best effort; [] when unknown)."""
    out = []
    try:
        if sys.platform.startswith("linux"):
            pid = os.getppid()
            for _ in range(levels):
                if pid <= 1:
                    break
                try:
                    out.append(os.readlink("/proc/%d/exe" % pid))
                except OSError:
                    pass
                with open("/proc/%d/stat" % pid, "rb") as f:
                    pid = int(f.read().decode("utf-8", "replace").rsplit(")", 1)[1].split()[1])
        elif IS_WIN:
            t, pid = proc_table(), os.getppid()
            for _ in range(levels):
                if pid not in t or pid <= 0:
                    break
                words = (full_command(pid) or "").strip()
                first = words[1:].split('"', 1)[0] if words.startswith('"') else words.split(" ", 1)[0]
                if first:
                    out.append(first)
                pid = t[pid][0]
    except (OSError, ValueError, IndexError):
        pass
    return out


def agent_exe(prog, parents=None):
    """The agent program's full path, for its --version: the running agent's own program when it is among the
    parent processes, else only absolute folders on PATH, never the current folder (Windows would run a planted
    claude.bat from the project first). On Windows claude.exe is preferred, then claude.cmd. None when not found."""
    exts = (".exe", ".cmd") if IS_WIN else ("",)
    for p in (_parent_programs() if parents is None else parents):
        base, ext = os.path.splitext(os.path.basename(p))
        if base.lower() == prog and (ext.lower() in exts or not IS_WIN and not ext) and os.path.isabs(p) \
                and os.path.isfile(p):
            return p
    try:
        here = os.path.normcase(os.path.realpath(os.getcwd()))
    except OSError:
        here = None
    dirs = [d for d in os.environ.get("PATH", "").split(os.pathsep)
            if d and os.path.isabs(d) and os.path.normcase(os.path.realpath(d)) != here]
    for ext in exts:                                    # every folder for .exe before any .cmd
        for d in dirs:
            p = os.path.join(d, prog + ext)
            if os.path.isfile(p) and (IS_WIN or os.access(p, os.X_OK)):
                return p
    return None


def _run_version(argv, out):
    """Run argv with its output to the file `out` (not a pipe a grandchild could hold open), at most
    AGENT_VERSION_SECONDS; on a timeout the whole process tree is ended. The output's text, or None."""
    with open(out, "w", encoding="utf-8") as f:
        kw = dict(stdout=f, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        if IS_WIN:
            kw["creationflags"] = 0x08000000 | 0x00000200   # no window; its own process group
        else:
            kw["start_new_session"] = True
        p = subprocess.Popen(argv, **kw)
        try:
            p.wait(timeout=AGENT_VERSION_SECONDS)
        except subprocess.TimeoutExpired:
            try:
                if IS_WIN:
                    subprocess.run([exe("taskkill") or "taskkill", "/F", "/T", "/PID", str(p.pid)],
                                   capture_output=True, timeout=15, creationflags=0x08000000)
                else:
                    import signal
                    os.killpg(p.pid, signal.SIGKILL)
            except (OSError, subprocess.SubprocessError):
                pass
            try:
                p.kill()
                p.wait(timeout=5)
            except (OSError, subprocess.SubprocessError):
                pass
            return None
    with open(out, encoding="utf-8", errors="replace") as f:
        return f.read(4000)


def agent_version(agent):
    """The agent tool's own version: from its environment when it sets one (CODEX_VERSION; Claude Code's AI_AGENT
    form claude-code_VERSION_agent), else its own `--version`, at most once a day per tool: the try is written down
    (agent_versions.json) before it runs, so a hang or a failure is not tried again that day. Never called inside the
    board's lock. Returns (version, source) or (None, None)."""
    for k, a in AGENT_VERSION_ENV:
        if a == agent and os.environ.get(k):
            return agent_value(os.environ[k]), "env"
    m = AI_AGENT_FORM.match((agent_value(os.environ.get("AI_AGENT"), lower=True) or "").replace(" ", "-"))
    if m and agent_name(m.group(1)) == agent:
        return agent_value(m.group(2)), "env"
    prog = AGENT_VERSION_TOOLS.get(agent)
    if not prog or os.environ.get("STUDIO_LOCK_NO_AGENT_VERSION"):
        return None, None
    day, dest = datetime.date.today().isoformat(), path("agent_versions.json")
    try:
        with open(dest, encoding="utf-8") as f:
            seen = json.load(f)
        if not isinstance(seen, dict) or seen.get("day") != day:
            seen = {}
    except (OSError, ValueError):
        seen = {}
    if agent not in seen:
        seen = dict(seen, day=day, **{agent: ""})
        try:
            write_json(dest, seen)                      # tried today, whatever happens next
        except OSError:
            return None, None
        found, prog_path = None, agent_exe(prog)
        if prog_path:
            out = path("agent_version.%d.out" % os.getpid())
            try:
                text = _run_version((list(prog_path) if isinstance(prog_path, list) else [prog_path]) +
                                    ["--version"], out)
                m = re.search(r"\d+\.\d+(?:\.\d+)?(?:[-+][0-9A-Za-z.]+)?", text or "")
                found = m.group(0) if m else None
            except (OSError, subprocess.SubprocessError, ValueError):
                found = None
            finally:
                try:
                    os.remove(out)
                except OSError:
                    pass
        if found:
            seen[agent] = found
            try:
                write_json(dest, seen)
            except OSError:
                pass
    return (agent_value(seen[agent]), "self") if seen.get(agent) else (None, None)


def _forwarded_src(text):
    """{field: source} from a forwarded --agent-src (agent:env,model:reported), known fields and sources only."""
    out = {}
    for part in str(text or "").split(",")[:8]:
        k, _, v = part.partition(":")
        if k.strip() in AGENT_INFO_KEYS[:4] and v.strip() in AGENT_SOURCES:
            out[k.strip()] = v.strip()
    return out


def agent_src_text(info):
    """An agent_info's sources as one short word list for forwarding (agent:env,model:reported)."""
    src = (info or {}).get("agent_src") or {}
    return ",".join("%s:%s" % (k, src[k]) for k in sorted(src) if k in AGENT_INFO_KEYS[:4] and src[k] in
                    AGENT_SOURCES) or None


def agent_info(owner, own=False, a=None):
    """Which agent ran a job, and what is known of it: {"agent", "agent_version", "model", "effort", "agent_src"}.
    Detected values come from documented environment markers (env) or the parent processes (parent) and win; then
    the owner's own spelling (owner, agent@folder); then what the agent reported with --agent/--model/--effort or
    STUDIO_LOCK_AGENT/_MODEL/_EFFORT (reported). A spelling or report that differs from what was detected is kept
    beside it (agent_reported, model_reported, effort_reported). Values forwarded from the other side of WSL keep the
    sources they had there. Nothing here reads prompts, chats, accounts, keys or another tool's settings files.
    Never raises."""
    try:
        src = {}
        rep = {k: agent_value(getattr(a, "report_" + k, None) if a is not None else None) or
               (agent_value(os.environ.get("STUDIO_LOCK_" + k.upper())) if own else None)
               for k in ("agent", "model", "effort")}
        said = agent_name(rep["agent"]) or (agent_value(rep["agent"], lower=True) if rep["agent"] else None)
        fwd = _forwarded_src(getattr(a, "report_src", None) if a is not None else None)
        if fwd:                                         # told by Studio Lock on the WSL side: as it was there
            out = {"agent": said}
            for k, v in (("agent", said), ("agent_version", agent_value(getattr(a, "report_version", None))),
                         ("model", rep["model"]), ("effort", rep["effort"])):
                if v:
                    out[k], src[k] = v, fwd.get(k, "reported")
            if src:
                out["agent_src"] = src
            return out
        owned = owner_agent(owner)
        found, how = detected_agent() if own else (None, None)
        if found:
            out, src["agent"] = {"agent": found}, how
            other = next((x for x in (said, owned) if x and x != found), None)
            if other:
                out["agent_reported"] = other
        elif owned:
            out, src["agent"] = {"agent": owned}, "owner"
            if said and said != owned:
                out["agent_reported"] = said
        elif said:
            out, src["agent"] = {"agent": said}, "reported"
        else:
            out = {"agent": None}
        if own and out["agent"] and src.get("agent") != "reported":
            ver, vhow = agent_version(out["agent"])
            if ver:
                out["agent_version"], src["agent_version"] = ver, vhow
        if own:
            for k, a2 in AGENT_EFFORT_ENV:
                if a2 == out["agent"] and os.environ.get(k) and agent_value(os.environ[k]):
                    out["effort"], src["effort"] = agent_value(os.environ[k]), "env"
                    break
        for k in ("model", "effort"):
            if rep[k] and k not in out:
                out[k], src[k] = rep[k], "reported"
            elif rep[k] and rep[k] != out.get(k):
                out[k + "_reported"] = rep[k]
        if src:
            out["agent_src"] = src
        return out
    except Exception:
        return {"agent": None}


AGENT_LABELS = {"claude": "Claude Code", "codex": "Codex", "antigravity": "Antigravity", "cursor": "Cursor",
                "gemini": "Gemini CLI", "copilot": "GitHub Copilot", "opencode": "OpenCode", "amp": "Amp",
                "cline": "Cline", "hermes": "Hermes", "openclaw": "OpenClaw", "aider": "Aider", "goose": "Goose"}


def ai_fields(info, owner=None):
    """What the report and the dashboard show about the AI on a job: agent, agent_version, model, effort (each
    redacted, short, or None) and "ai", one line for people: "Codex \u00b7 gpt-5 \u00b7 high", or "AI unknown". A
    booking from before agents were kept falls back to the owner's own spelling (claude@app), never a guess."""
    info = info if isinstance(info, dict) else {}
    out = {k: agent_value(info.get(k)) for k in ("agent", "agent_version", "model", "effort")}
    if not out["agent"] and owner:
        out["agent"] = agent_value(agent_of(owner))
    name = AGENT_LABELS.get(out["agent"] or "", out["agent"]) or "AI unknown"
    out["ai"] = " \u00b7 ".join(x for x in (name, out["model"], out["effort"]) if x)
    return out


def agent_fields(info):
    """The history row's agent fields: agent always (None when unknown), the rest only when known."""
    info = info if isinstance(info, dict) else {}
    out = {"agent": agent_value(info.get("agent"), lower=True)}
    for k in AGENT_INFO_KEYS[1:]:
        if k == "agent_src":
            src = info.get(k) if isinstance(info.get(k), dict) else {}
            src = {x: v for x, v in src.items() if x in AGENT_INFO_KEYS[:4] and v in AGENT_SOURCES}
            if src:
                out[k] = src
            continue
        v = agent_value(info.get(k), lower=k in ("agent_reported",))
        if v:
            out[k] = v
    return out


def avail_mb():
    """(free memory in MB, pressure) as the system says now; (None, None) when it can't be read."""
    try:
        ms = mem_state()
        return (int(ms["avail_gb"] * 1024) if ms.get("avail_gb") is not None else None), ms.get("pressure")
    except Exception:
        return None, None


def wait_id_for(owner, job, first, ticket=None):
    """One id for a job's whole wait: its ticket, else a short hash of who, what and when it joined the line."""
    import hashlib
    return ticket or "w" + hashlib.sha1(("%s|%s|%s" % (owner, job, first)).encode("utf-8", "replace")).hexdigest()[:8]


def room_snapshot(b, lv, budget_cores, c, wait_id):
    """What room there was when a job was decided on, as plain numbers (memory and the commit limit in MB, free
    cores against the budget, free graphics percent, the line's length) and what the job asked for."""
    out = {"wait_id": wait_id, "queue_depth": len(b.get("queue") or []), "ask_mb": int((c.get("mem_gb") or 0) * 1024),
           "ask_cores": c.get("cpu"), "ask_gpu": bool(c.get("gpu"))}
    if lv.get("avail_gb") is not None:
        out["avail_mb"] = int(lv["avail_gb"] * 1024)
    if lv.get("commit_free_gb") is not None:
        out["commit_free_mb"] = int(lv["commit_free_gb"] * 1024)
    try:
        out["cores_free"] = max(0, round(budget_cores - booked(b)[0], 1))
    except Exception:
        pass
    if lv.get("gpu") is not None:
        out["gpu_free"] = max(0, round(100 - lv["gpu"]))
    if PLAN_NOTE.get("wait") is not None:
        out["predicted_wait_minutes"] = round(PLAN_NOTE["wait"], 1)
    return out


def room_fields(owner, job):
    """The room numbers of this process's last try for this job (empty when it was another job's)."""
    return dict(LAST_ROOM.get("fields") or {}) if LAST_ROOM.get("for") == (owner, job) else {}


def log_machine_row(cfg):
    """One `machine` row a day, or whenever the computer's size, system or Studio Lock's version changes: memory,
    cores, the graphics card and its memory, the system, and the lasting machine id (a hash, never the name)."""
    import platform
    try:
        total, _ = _mem()
        sig = [round(total or 0, 1), os.cpu_count(), platform.system() + " " + platform.release(), __version__]
        stamp, today = path("machine-row.json"), now().strftime("%Y-%m-%d")
        old = _read_json(stamp, {}) or {}
        if old.get("day") == today and old.get("sig") == sig:
            return
        card = max(gpu_cards().get("cards") or [{}], key=lambda x: x.get("total_gb") or 0)
        log_event("machine", total_memory_mb=int((total or 0) * 1024), cores=os.cpu_count(),
                  gpu_model=(card.get("name") or None), gpu_vram_mb=int((card.get("total_gb") or 0) * 1024) or None,
                  os=sig[2], studio_lock=__version__, host_id=machine_identity(cfg)["id"])
        write_json(stamp, {"day": today, "sig": sig})
    except Exception as e:                              # a note about the computer is never worth a failed booking
        log_event("machine_skipped", why="%s: %s" % (type(e).__name__, e))


def try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, blocked=False, cmd_key=None, extra=None):
    """One try. `extra` (milestone 3) carries a ticket's id, runner, lane, level and ready-by time onto its queue
    entry and its booking."""
    extra = {x: v for x, v in (extra or {}).items() if v is not None}
    where = extra.pop("cwd", None) or os.getcwd()       # the job's folder: its drive is the one it fills
    why = lockdown_refusal()
    if why:                                             # final: nobody joins the line while the glass is broken
        return False, why
    v4, night = v4_owner(owner), extra.get("lane") == "overnight"
    project, PLAN_NOTE["wait"] = extra.pop("project", None) or project_of(where), None
    slow = not is_light(c) or c["gpu"] or night
    if v4 and c["gpu"] and not c.get("gpu_gb") and not c.get("gpu_multi") and gpu_cards()["unified"]:
        c = dict(c, gpu_shared=True)                    # unified memory: the memory rules cover graphics
    if v4:                                              # memory is always read: it is the hard limit
        guard_tick()
        lv = live_v4(with_gpu=c["gpu"], with_cpu=slow)
    else:
        lv = live(with_gpu=c["gpu"]) if slow else {"cpu": None, "avail_gb": None, "gpu": None}
    with BoardLock():
        b = load_board()
        tidy(b)
        mine = [x for h in b["holds"] for x in (h.get("pid"), h.get("runner_pid")) if x]
    procs = list_processes() if any((cfg["resources"].get(n) or {}).get("processes") for n in names) else []
    untracked = {n: untracked_users((cfg["resources"].get(n) or {}).get("processes", []), mine + [pid], procs)
                 for n in names}
    for n in names:                                     # a port named as a resource: is something already on it?
        if port_of(n) and port_listening(port_of(n)):
            untracked[n] = (untracked.get(n) or []) + ["something listening on port %d" % port_of(n)]
    leftovers_now(cfg)
    mode = mode_now()
    held = legacy_holders(cfg, names)
    me = (owner, job, extra["ticket"]) if extra.get("ticket") else (owner, job)
    k = planner_knowledge() if v4 else None
    pr = load_priorities() if v4 else None
    hours = week_hours() if v4 and b["queue"] else {}
    pres = presence(b) if v4 or night or any(q.get("lane") == "overnight" for q in b["queue"]) else None
    with BoardLock():
        b = load_board()
        tidy(b, activity=True)
        if extra.get("ticket"):                         # booked already (the service's word got lost): that one
            h = next((h for h in b["holds"] if h.get("ticket") == extra["ticket"]), None)
            if h:
                return True, h
        q = next((q for q in b["queue"] if same(q, me)), None)
        # Soft cores (v4) go on the board as 0, the ask kept in soft_cpu: v3 and the kit sum "cpu" against the
        # core budget, so a soft booking must never take cores from them.
        cores = dict(cpu=0, soft_cpu=c["cpu"]) if c.get("basis") else dict(cpu=c["cpu"])
        entry = dict({"owner": owner, "job": job, "type": task_type, "resources": names, "mem_gb": c["mem_gb"],
                      "gpu": c["gpu"], "expected_minutes": minutes, "waiting_on_purpose": blocked,
                      "host": socket.gethostname(), "project": project}, **dict(cores, **extra))
        waiter = blocked and via in ("run", "claim")    # the process waiting on purpose: is it still there?
        entry.update(wait_pid=os.getpid() if waiter else None, wait_pid_start=pid_start(os.getpid()) if waiter
                     else None)
        for x in ("gpu_gb", "gpu_shared"):
            if c.get(x):
                entry[x] = c[x]
        first = queued_at(q or {}) or extra.get("since") or iso()
        if night:   # v3 and the kit treat an entry 30 minutes old as a fair turn; an overnight job never is one there
            entry.update(since=iso(), queued=first)
        else:
            entry["since"] = first
        if v4:                                          # the person at the computer: a bigger share is kept for them
            m = machine(cfg, v4=True, present=(pres or {}).get("state") == "active" and mode["mode"] == "normal"
                        and not observing(cfg, pr))
            m["beside"], m["encoders"] = pr["data"].get("stuck_beside_minutes"), cfg.get("encoders")
            why = refusal_v4(b, me, c, names, lv, untracked, mode, m, m["beside"]) or disk_refusal(cfg, b, c, where)
            budget0 = m["budget_cores"]
            m = dict(m, budget_cores=10 ** 6)           # the planner, too, treats cores as soft
        else:
            why, m = refusal(b, me, c, names, lv, untracked, mode, cfg), machine(cfg)
            budget0 = m["budget_cores"]
        why = held or why
        wait_id = wait_id_for(owner, job, first, extra.get("ticket"))
        if not why and night:
            why = overnight_refusal(b, pres, lv, mode)
        def arbiter(bb):
            # One arbiter decides who goes first, never two that could disagree and hold each other up: in Auto the
            # planner (its weights carry the levels), in My order the person's line.
            if k is not None and pr["data"].get("mode", "auto") == "auto":
                w = planner_refusal(bb, me, task_type, c, names, minutes, blocked, k, m,
                                    weigh=lambda e: LEVEL_WEIGHT[level_of(e, pr)[0]], me_entry=entry)
            else:
                w = rank_refusal(bb, entry, m, k, pr, pres, lv, mode, hours) if v4 else None
            u = urgent_refusal(bb, entry, m, pr) if v4 and not w else None
            if u and observing(cfg, pr):                # observe-only: written down (once in a while), not held
                audit_once("hold", "would hold %s's %r: %s" % (owner, job, u))
                u = None
            return w or u
        if v4 and why and why.startswith("not enough room in the shared memory") and not held:
            pick = room_to_make(b, entry, c, m, pr)     # pause only if the job would then really start
            if pick:
                ids, b2 = {h["id"] for h in pick}, json.loads(json.dumps(b))
                for h in b2["holds"]:
                    if h["id"] in ids:
                        h.update(paused="priority", paused_for=wait_key(entry))
                if not (refusal_v4(b2, me, c, names, lv, untracked, mode, m, m["beside"]) or
                        disk_refusal(cfg, b2, c, where) or arbiter(b2)) and \
                        make_room(b, entry, c, m, pr, pick):
                    why = refusal_v4(b, me, c, names, lv, untracked, mode, m, m["beside"])   # paused jobs made room
        if not why and (k is not None or v4):
            why = arbiter(b)
        try:
            LAST_ROOM.update(**{"for": (owner, job), "fields": room_snapshot(b, lv, budget0, c, wait_id)})
        except Exception:
            LAST_ROOM.clear()
        if why:
            entry.update(seen=iso(), seen_clock=clock_stamp())
            said = redact(neutral(why), names=True)     # what the dashboard shows: the redacted text the logs keep,
            entry["why"] = said if q is None or reason_changed(q.get("why"), said) else q.get("why")  # in words only
            if q is None:
                b["queue"].append(entry)
                save_board(b)
            else:
                was, seen = {x: v for x, v in q.items() if x not in SEEN_KEYS}, minutes_since(q.get("seen"))
                q.pop("soft_cpu", None)
                q.update({x: v for x, v in entry.items() if x != "since" or night})
                if {x: v for x, v in q.items() if x not in SEEN_KEYS} != was or seen is None or \
                        not 0 <= seen < SEEN_SAVE_MINUTES:
                    save_board(b)                       # only "seen" would change, and it's fresh: no save
            return False, why
        hold = {"id": uuid.uuid4().hex[:10], "owner": owner, "job": job, "type": task_type, "resources": names,
                "started": iso(), "expected_minutes": minutes, "pid": pid, "pid_start": pid_start(pid),
                "host": socket.gethostname(), "mem_gb": c["mem_gb"], "gpu": c["gpu"],
                "cost_source": c["source"], "via": via, "clock": clock_stamp(), "crowd": len(b["holds"]),
                "project": project, "wait_id": wait_id}
        hold.update(cores, queued=queued_at(entry))     # its [name] stays the same once it runs
        hold.update({x: v for x, v in extra.items() if x in ("ticket", "lane", "level", "ready_by", "stand_in",
                                                             "pausable", "runner_pid", "runner_start", "origin",
                                                             "agent_info")})
        if cmd_key:
            hold["cmd_key"] = cmd_key
        if c.get("basis"):
            hold["cost_basis"] = c["basis"]
        if v4 and c["gpu"]:                             # which card, how much of it (or all of it)
            hold.update(graphics_fit(b, c, lv)[1])
        ds = disk_state(where) if v4 else None
        if ds:                                          # its drive, and the growth it learned (not used yet)
            hold["disk_vol"] = ds["vol"]
            if c.get("disk_gb"):
                hold.update(disk_gb=c["disk_gb"], disk_free0=round(ds["free_gb"], 2))
        b["holds"].append(hold)
        b["queue"] = [q for q in b["queue"] if not same(q, me)]
        save_board(b)
        return True, hold


SEEN_KEYS = ("seen", "seen_clock")
SEEN_SAVE_MINUTES = 1.0         # a waiting job's "seen" on the board is refreshed at most this often by itself


def waited_minutes(owner, job):
    first = learned_stats()["asked"].get("%s\n%s" % (owner, job))
    m = minutes_since(first) if first else None
    return round(m, 1) if m is not None and m <= 2 * 24 * 60 else 0.0


LAST_BUSY = {"why": None}


def claim(cfg, owner, job, minutes, pid, task_type, names, cpu=None, mem=None, gpu=False, wait=0, via="claim",
          cmd_key=None, command=None, extra=None, quiet_busy=False):
    if minutes > MAX_HOLD_MINUTES:
        sys.exit("studio_lock: a booking is at most %d minutes; split the job" % MAX_HOLD_MINUTES)
    gpu = gpu or "gpu" in names            # check before "gpu" is taken out of the names, or it is lost
    names = sorted(set(check_name(n) for n in names if n != "gpu"))
    c = job_cost(cfg, owner, task_type, job, names, cpu, mem, gpu, cmd_key, command)
    info = (extra or {}).get("agent_info") or agent_info(owner, own=True)     # which agent asks, for the history
    deadline = time.time() + min(max(wait, 0), MAX_WAIT_MINUTES) * 60
    try:                                   # a wait that restarted on a changed file keeps its first deadline
        deadline = min(deadline, float(os.environ.pop("STUDIO_LOCK_WAIT_UNTIL", "inf")))
    except ValueError:
        pass
    while True:
        try:
            ok, got = try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, blocked=wait > 0,
                               cmd_key=cmd_key, extra=dict(extra or {}, agent_info=info))
        except BoardError as e:
            if e.kind == "disk":
                raise                                   # a full disk: `run` runs the job unbooked
            ok, got = False, str(e)
        if ok:
            extra = {"cmd_key": cmd_key} if cmd_key else {}
            if c.get("basis"):
                extra["cost_basis"] = c["basis"]
            log_machine_row(cfg)
            room = {k: v for k, v in room_fields(owner, job).items() if k not in ("ask_mb", "ask_cores")}
            if c.get("gpu_gb"):
                room["gpu_mem_predicted"] = int(c["gpu_gb"] * 1024)
            log_event("claimed", owner=owner, job=job, type=task_type, resources=names, cpu=c["cpu"],
                      mem_gb=c["mem_gb"], gpu=c["gpu"], cost_source=c["source"], hold=got["id"],
                      expected_minutes=minutes, waited_minutes=waited_minutes(owner, job), project=got.get("project"),
                      via=got.get("origin") or via, **dict(room, **dict(extra, **agent_fields(info))))
            return got
        extra = {"cmd_key": cmd_key} if cmd_key else {}
        log_event("busy", owner=owner, job=job, type=task_type, resources=names, why=got, waiting_on_purpose=wait > 0,
                  project=project_of(), **dict(room_fields(owner, job), **dict(extra, **agent_fields(info))))
        LAST_BUSY["why"] = got
        if lockdown():                                  # final: never waits or queues while the glass is broken
            say("BUSY, %s. Don't run it again until they do." % got, state="stopped", why=got, exit_code=BUSY)
            return None
        if time.time() >= deadline and (quiet_busy or os.environ.pop("STUDIO_LOCK_TICKET_NEXT", "")):
            if not quiet_busy:                          # WSL: a ticket is made on the WSL side next
                say("BUSY, %s." % got, state="busy", why=got, exit_code=BUSY)
            return None
        if time.time() >= deadline:
            say("BUSY, %s. Do other work and try again later%s." % (
                got, "" if wait else ", or wait on purpose with --wait %d" % MAX_WAIT_MINUTES), state="busy", why=got,
                exit_code=BUSY, next="do other work, then run the same command again" if not wait else
                "run the same command again later")
            return None
        say("waiting on purpose, %s; checking again in a minute. Nothing to do: it starts by itself." % got,
            state="waiting", why=got)
        nap(min(WAIT_STEP_SECONDS, max(1, deadline - time.time())), deadline)


def release_ok(h):
    """May this process release the booking? A gated owner's run or ticket booking whose job still runs is released
    only by its own run (the process that booked it), so one agent can't free another's room while its job runs."""
    if h.get("via") not in ("run", "ticket") or h.get("stand_in") or not v4_owner(h.get("owner")) or hold_stale(h):
        return True
    return os.getpid() in {int(x) for x in (h.get("pid"), h.get("runner_pid")) if str(x or "").isdigit()}


def release(owner, hold_id=None, everything=False, outcome="ok", exit_code=None, measured=None, extra=None,
            quiet=False):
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
                held = [h for h in mine if not release_ok(h)]
                mine = [h for h in mine if release_ok(h)]
                gone = {h["id"] for h in mine}
                b["holds"] = [h for h in b["holds"] if h["id"] not in gone]
                tidy(b)
                save_board(b)
                others = len(b["holds"])
            break
        except BoardError as e:
            if attempt == 5 or e.kind == "disk":
                say("%s; the booking frees itself when its process ends. Nothing else to do." % (
                    str(e) if e.kind == "disk" else "the board was busy"), state="release_later")
                return 1
            time.sleep(5)
    if held and not mine and not quiet:
        say("not released: %s's %r is a job Studio Lock runs (booking %s); its own run releases it when the job ends. "
            "Nothing to do." % (owner, held[0].get("job"), held[0]["id"]), state="not_released", booking=held[0]["id"])
        return 1
    if not mine and not quiet:
        say("%s has nothing booked%s. Nothing to release." % (owner, " as %s" % hold_id if hold_id else ""),
            state="nothing_booked")
    for h in mine:
        held = minutes_since(h.get("started"))
        exp = float(h.get("expected_minutes") or 0)
        row = dict(owner=owner, job=h.get("job"), type=h.get("type"), resources=h.get("resources"), hold=h["id"],
                   cpu=asked_cpu(h), mem_gb=h.get("mem_gb"), gpu=h.get("gpu"), job_key=job_key(h.get("job")),
                   expected_minutes=exp, held_minutes=round(held, 1) if held is not None else None,
                   off_by_minutes=round(held - exp, 1) if held is not None else None, outcome=outcome,
                   project=h.get("project"), via=h.get("origin") or h.get("via"), wait_id=h.get("wait_id"),
                   **agent_fields(h.get("agent_info") or agent_info(owner)))
        if exit_code is not None:
            row["exit_code"] = exit_code
        if h.get("cmd_key"):
            row["cmd_key"] = h["cmd_key"]
        if "crowd" in h:                                # Studio Lock 4: did anything else run next to it?
            row["crowded"] = bool(h.get("crowd")) or others > 0
        row.update(measured or {})
        if row.get("gpu_mem_gb") is not None:
            row["peak_gpu_mb"] = int(float(row["gpu_mem_gb"]) * 1024)
        row.update(extra or {})
        mark_sleep(row, slept_seconds(h.get("clock")))
        mark_disturbed(row)
        if "crowd" in h:
            mark_timing(row, h, [x for x in b["holds"] if x.get("gpu")] if h.get("gpu") else [])
            LAST_TIMING[h["id"]] = (row["timing"], row.get("timing_why"))
            while len(LAST_TIMING) > 64:                # a long-lived process (the MCP mode) releasing for others
                LAST_TIMING.pop(next(iter(LAST_TIMING)))    # never picks these up: keep only the latest few
        log_event("released", **row)
        if not quiet:
            say("released %r. Nothing else to do." % h.get("job"), state="released", booking=h["id"])
    return 0


TIMING_SHARE = 0.25            # neighbors using this share of the processor on average make a run's timing disturbed
LAST_TIMING = {}


def mark_timing(row, h, gpu_neighbors=()):
    """Tag a run "clean" or "disturbed" for timing: disturbed when neighbors took a big share while it ran (a quarter
    of the processor on average, another graphics job beside it, a memory emergency or a pause). Learning run times
    prefers clean runs; an experiment loop can skip disturbed ones."""
    cores = int(os.environ.get("STUDIO_LOCK_CORES") or os.cpu_count() or 1)
    why = []
    if row.get("disturbed"):
        why.append("paused" if row["disturbed"] == "paused" else "memory ran short")
    n = _num(row.get("neighbor_cores"))
    if n is not None and n >= TIMING_SHARE * cores:
        why.append("other programs used about %d%% of the processor" % round(100 * n / cores))
    if gpu_neighbors or row.get("gpu_neighbor"):
        why.append("another graphics job ran beside it")
    row["timing"] = "disturbed" if why else "clean"
    if why:
        row["timing_why"] = "; ".join(why)
    return row


def mark_disturbed(row):
    """A run disturbed by a memory emergency (or that ran out of memory) is kept in the history but not learned
    from: its peak was cut short. Its measurements move under "measured_disturbed", where no version learns."""
    emergency, paused = row.pop("mem_emergency", None), row.pop("paused_run", None)
    if not (emergency or paused or row.get("why") in ("out_of_memory", "killed")):
        return row
    row.update(learn=False, disturbed="paused" if paused and not emergency else "memory")
    if row.get("why") in ("out_of_memory", "killed") and _num(row.get("mem_gb")):
        row["mem_floor_gb"] = round(1.5 * float(row["mem_gb"]), 1)   # learned: it needs at least this much
    row["measured_disturbed"] = {k: row.pop(k) for k in ("avg_cores", "peak_cores", "peak_mem_gb", "cpu_seconds",
                                                         "gpu_avg", "gpu_max", "tree_peak_gb", "daemon_mem_gb",
                                                         "gpu_mem_gb", "disk_gb")
                                 if k in row}
    return row


# ---------------------------------------------------------------- Studio Lock 4: learning, planning, comparing
# No AI model. Plain statistics over this computer's own history, and a planner that tries orders and keeps the best.

FAIL_PRIOR = (1.0, 4.0)        # before any evidence, assume about a 1 in 5 chance a job fails
BLOCKED_WEIGHT = 3.0           # an agent waiting on purpose (blocked) costs this much more per minute than one that isn't
EXACT_UP_TO = 6                # try every order up to this many waiting jobs; past that, a fast greedy plan plus swaps
PRIORITY_WEIGHTS = (4.0, 2.5, 1.6)  # what being first, second and third in the person's priorities multiplies by


def quantile(xs, q):
    xs = sorted(xs)
    if not xs:
        return None
    i = (len(xs) - 1) * q
    lo, hi = int(math.floor(i)), int(math.ceil(i))
    return xs[lo] + (xs[hi] - xs[lo]) * (i - lo)


def fingerprint(owner, task_type, job):
    return "%s|%s|%s" % (owner or "?", task_type or "other", job_key(job))


def intervals_from_history(rows):
    """Turn history lines into finished jobs: when each first asked, started, ended, and what it booked."""
    asked, started, out = {}, {}, []
    for r in rows:
        k = (r.get("owner"), r.get("job"))
        t = parse_time(r.get("time"))
        if t is None:
            continue
        kind = r.get("kind")
        if kind == "busy":
            asked.setdefault(k, (t, bool(r.get("waiting_on_purpose"))))
        elif kind == "claimed":
            first = asked.pop(k, (t, False))
            started[r.get("hold")] = dict(owner=r.get("owner"), job=r.get("job"), type=r.get("type") or "other",
                                          resources=r.get("resources") or [], cpu=int(r.get("cpu") or 1),
                                          mem_gb=float(r.get("mem_gb") or 1), gpu=bool(r.get("gpu")),
                                          expected=float(r.get("expected_minutes") or 0) or None,
                                          asked=first[0], blocked=first[1], start=t)
        elif kind == "released":
            s = started.pop(r.get("hold"), None)
            if s is None or r.get("held_minutes") is None or r.get("learn") is False:
                continue
            s["minutes"] = max(0.05, float(r["held_minutes"]))
            s["end"] = s["start"] + datetime.timedelta(minutes=s["minutes"])
            s["outcome"] = r.get("outcome") or "ok"
            s["fp"] = fingerprint(s["owner"], s["type"], s["job"])
            out.append(s)
    return sorted(out, key=lambda j: j["asked"])


class Knowledge:
    """What this computer has learned. Built fresh from history; nothing to set, nothing to tune."""

    def __init__(self, jobs=()):
        self.runs, self.by_type, self.fails, self.ratio, self.alone, self.paired = {}, {}, {}, {}, {}, {}
        jobs = list(jobs)
        for j in jobs:
            self.runs.setdefault(j["fp"], []).append(j["minutes"])
            self.by_type.setdefault(j["type"], []).append(j["minutes"])
            f = self.fails.setdefault(j["fp"], [0, 0])
            f[0 if j.get("outcome") == "ok" else 1] += 1
            if j.get("expected"):
                self.ratio.setdefault(j["owner"], []).append(j["minutes"] / j["expected"])
        for j in jobs:                                   # who ran alongside whom, to learn slowdowns
            others = {o["type"] for o in jobs if o is not j and o["start"] < j["end"] and o["end"] > j["start"]}
            if not others:
                self.alone.setdefault(j["fp"], []).append(j["minutes"])
            for t in others:
                self.paired.setdefault((j["fp"], t), []).append(j["minutes"])

    @classmethod
    def from_stats(cls, st):
        """Built from the cached stats (no slowdowns: those need the full timeline)."""
        k = cls()
        k.runs, k.by_type, k.fails, k.ratio = st["runs"], st["by_type"], st["fails"], st["ratio"]
        return k

    def minutes(self, fp, owner, task_type, stated):
        """Expected minutes as (typical, worst likely) and where the number came from."""
        runs = self.runs.get(fp, [])[-20:]
        if len(runs) >= 3:
            return quantile(runs, 0.5), quantile(runs, 0.9), "learned from %d runs" % len(runs)
        r = self.ratio.get(owner, [])[-20:]
        if stated and len(r) >= 3:
            k = quantile(r, 0.5)
            return stated * k, stated * max(k, quantile(r, 0.9)), "the estimate, corrected by this agent's record"
        if stated:
            return stated, stated * 1.5, "the agent's estimate"
        t = self.by_type.get(task_type, [])
        if len(t) >= 3:
            return quantile(t, 0.5), quantile(t, 0.9), "typical for %s jobs here" % task_type
        return 15.0, 30.0, "a first guess"

    def fail_rate(self, fp):
        ok, bad = self.fails.get(fp, [0, 0])
        return (bad + FAIL_PRIOR[0]) / (ok + bad + FAIL_PRIOR[0] + FAIL_PRIOR[1])

    def slowdown(self, fp, other_type):
        """How much longer this job runs next to that type of job (1.0 = no effect). Needs evidence both ways."""
        a, p = self.alone.get(fp, []), self.paired.get((fp, other_type), [])
        if len(a) < 2 or len(p) < 2:
            return 1.0
        return max(1.0, min(3.0, quantile(p, 0.5) / max(0.05, quantile(a, 0.5))))

    def estimate_error(self, owner):
        r = self.ratio.get(owner, [])
        return quantile(r, 0.5) if len(r) >= 3 else None


def job_weight(w, priorities=None):
    """What a minute of waiting costs for this job: blocked agents cost more, the person's priorities multiply,
    and quick checks that often fail move up so bad news arrives early."""
    weight = BLOCKED_WEIGHT if w.get("blocked") else 1.0
    if priorities and w.get("owner") in priorities:
        i = priorities.index(w["owner"])
        weight *= PRIORITY_WEIGHTS[i] if i < len(PRIORITY_WEIGHTS) else 1.2
    if w.get("type") == "test":
        weight *= 1.0 + w.get("fail_p", 0.2)
    return weight


def simulate(order, running, m, t0=0.0, k=None):
    """Play out an order on a timeline. Jobs start in order when they fit; a later job may start earlier only if it
    won't delay the first job still waiting (backfilling). Returns {job id: (start, finish)} in minutes from now."""
    events = [(r["finish"], r) for r in running]
    cpu = sum(r["cpu"] for r in running)
    mem = sum(r["mem_gb"] for r in running)
    gpu = any(r["gpu"] for r in running)
    res = set(x for r in running for x in one_at_a_time(r.get("resources"), m))
    active = list(running)
    waiting = list(order)
    t, out = t0, {}

    def fits(w):
        return (cpu + w["cpu"] <= m["budget_cores"] and mem + w["mem_gb"] <= m["budget_memory_gb"] + 1e-9
                and not (w["gpu"] and gpu) and not (one_at_a_time(w.get("resources"), m) & res))

    def first_free_time(w):
        """When the first waiting job could start if nothing else started (its reservation)."""
        c, me, g, rs = cpu, mem, gpu, set(res)
        for f, r in sorted(events, key=lambda e: e[0]):
            if (c + w["cpu"] <= m["budget_cores"] and me + w["mem_gb"] <= m["budget_memory_gb"] + 1e-9
                    and not (w["gpu"] and g) and not (one_at_a_time(w.get("resources"), m) & rs)):
                return max(t, 0.0)
            c -= r["cpu"]
            me -= r["mem_gb"]
            g = any(x["gpu"] for _, x in events if x is not r and x["finish"] > f) if r["gpu"] else g
            rs -= set(r.get("resources") or [])
            if (c + w["cpu"] <= m["budget_cores"] and me + w["mem_gb"] <= m["budget_memory_gb"] + 1e-9
                    and not (w["gpu"] and g) and not (one_at_a_time(w.get("resources"), m) & rs)):
                return f
        return t

    guard = 0
    while waiting and guard < 10000:
        guard += 1
        started = True
        while started and waiting:
            started = False
            head = waiting[0]
            if fits(head):
                pick = head
            else:
                reserve = first_free_time(head)
                pick = next((w for w in waiting[1:] if fits(w) and t + w["dur"] <= reserve + 1e-9), None)
            if pick is None:
                break
            dur = pick["dur"]
            if k is not None:
                for a in active:
                    dur *= k.slowdown(pick.get("fp"), a.get("type"))
            fin = t + dur
            out[pick["id"]] = (t, fin)
            rec = dict(pick, finish=fin)
            events.append((fin, rec))
            active.append(rec)
            cpu += pick["cpu"]
            mem += pick["mem_gb"]
            gpu = gpu or pick["gpu"]
            res |= set(pick.get("resources") or [])
            waiting.remove(pick)
            started = True
        if not waiting:
            break
        future = [f for f, _ in events if f > t + 1e-9]
        if not future:
            for w in waiting:                      # can never fit (too big for this machine): report, don't loop
                out[w["id"]] = (float("inf"), float("inf"))
            break
        t = min(future)
        for f, r in [e for e in events if e[0] <= t + 1e-9]:
            events.remove((f, r))
            if r in active:
                active.remove(r)
            cpu -= r["cpu"]
            mem -= r["mem_gb"]
            res -= set(r.get("resources") or [])
        gpu = any(r["gpu"] for _, r in events)
    return out


def score(order, sched, now_wait):
    """Total weighted waiting, in minutes: lower is better."""
    total = 0.0
    for w in order:
        start = sched[w["id"]][0]
        if start == float("inf"):
            return float("inf")
        total += w["weight"] * (now_wait.get(w["id"], 0.0) + start + w["dur"])
    return total


def best_order(waiting, running, m, k=None):
    """Try orders and keep the one with the least weighted waiting. Every order up to EXACT_UP_TO jobs; past that,
    start from the cost-of-delay order and keep any swap that helps."""
    import itertools
    if not waiting:
        return [], {}, 0.0
    base_wait = {w["id"]: w.get("waited", 0.0) for w in waiting}
    # The fair turn from Studio Lock 3 stays: anything that has waited FAIR_AFTER_MINUTES goes first, oldest first.
    elders = sorted([w for w in waiting if w.get("waited", 0.0) >= FAIR_AFTER_MINUTES], key=lambda w: -w["waited"])
    waiting = [w for w in waiting if w not in elders]

    def cost(o):
        s = simulate(elders + o, running, m, k=k)
        return score(elders + o, s, base_wait), s

    if not waiting:
        c, s = cost([])
        return elders, s, c
    if len(waiting) <= EXACT_UP_TO:
        best = None
        for o in itertools.permutations(waiting):
            c, s = cost(list(o))
            if best is None or c < best[0] - 1e-9:
                best = (c, list(o), s)
        return elders + best[1], best[2], best[0]
    o = sorted(waiting, key=lambda w: -w["weight"] / max(0.1, w["dur"]))
    c, s = cost(o)
    improved = True
    while improved:
        improved = False
        for i in range(len(o) - 1):
            o2 = o[:i] + [o[i + 1], o[i]] + o[i + 2:]
            c2, s2 = cost(o2)
            if c2 < c - 1e-9:
                o, c, s, improved = o2, c2, s2, True
    return elders + o, s, c


def fmt_minutes(x):
    if x == float("inf"):
        return "never on this machine"
    x = int(round(x))
    return "%d min" % x if x < 60 else "%d h %02d m" % (x // 60, x % 60)


# ---------------------------------------------------------------- compare: replay a real history under four policies

POLICIES = ("one-at-a-time", "first-come shares", "planner (Studio Lock 4)", "planner without learning")


def replay(jobs, m, policy, learn_online=True):
    """Replay jobs (in the order they first asked) under a policy. Durations are what really happened; the planner
    only sees what it could have known at the time (learning from jobs finished earlier in the replay)."""
    jobs = [dict(j, id=str(i)) for i, j in enumerate(jobs)]
    if not jobs:
        return {}
    t0 = min(j["asked"] for j in jobs)
    for j in jobs:
        j["arrive"] = (j["asked"] - t0).total_seconds() / 60.0
        j["true"] = j["minutes"]
    pending = sorted(jobs, key=lambda j: j["arrive"])
    queue, running, done, learned_from, t = [], [], [], [], 0.0
    while pending or queue or running:
        while pending and pending[0]["arrive"] <= t + 1e-9:
            queue.append(pending.pop(0))
        for r in [r for r in running if r["fin"] <= t + 1e-9]:
            running.remove(r)
            done.append(r)
            learned_from.append(dict(r, start=t0 + datetime.timedelta(minutes=r["st"]),
                                     end=t0 + datetime.timedelta(minutes=r["fin"])))
        cpu = sum(r["cpu"] for r in running)
        mem = sum(r["mem_gb"] for r in running)
        gpu = any(r["gpu"] for r in running)
        res = set(x for r in running for x in r.get("resources") or [])

        def fits(w):
            return (cpu + w["cpu"] <= m["budget_cores"] and mem + w["mem_gb"] <= m["budget_memory_gb"] + 1e-9
                    and not (w["gpu"] and gpu) and not (set(w.get("resources") or []) & res))

        to_start = []
        if queue and policy == POLICIES[0]:
            if not running:
                to_start = [queue[0]]
        elif queue and policy == POLICIES[1]:
            elders = [w for w in queue if t - w["arrive"] >= FAIR_AFTER_MINUTES and not fits(w)]
            for w in queue:
                if not fits(w):
                    continue
                if elders and w not in elders and not is_light(w):
                    continue                       # Studio Lock 3's fair turn: don't push back a long waiter
                to_start.append(w)
                cpu += w["cpu"]
                mem += w["mem_gb"]
                gpu = gpu or w["gpu"]
                res |= set(w.get("resources") or [])
        elif queue:
            k = Knowledge(learned_from) if policy == POLICIES[2] and learn_online else None
            for w in queue:
                if k:
                    w["dur"], _, _ = k.minutes(w["fp"], w["owner"], w["type"], w["expected"])
                    w["fail_p"] = k.fail_rate(w["fp"])
                else:
                    w["dur"], w["fail_p"] = (w["expected"] or 15.0), 0.2
                w["weight"] = job_weight(w)
                w["waited"] = t - w["arrive"]
            rn = [dict(r, finish=max(0.5, r["st"] + r["dur"] - t)) for r in running]
            _, sched, _ = best_order(list(queue), rn, m)
            to_start = [w for w in queue if sched.get(w["id"], (1, 1))[0] <= 1e-6 and fits(w)]
        for w in to_start:
            queue.remove(w)
            w["st"], w["fin"] = t, t + w["true"]
            w.setdefault("dur", w["expected"] or w["true"])
            running.append(w)
        if to_start:
            continue
        nxt = [r["fin"] for r in running if r["fin"] > t + 1e-9] + \
              ([pending[0]["arrive"]] if pending and pending[0]["arrive"] > t + 1e-9 else [])
        if not nxt:
            break                                  # whatever is left can never fit this machine
        t = min(nxt)
    waits = [w["st"] - w["arrive"] for w in done]
    blocked = [w["st"] - w["arrive"] for w in done if w.get("blocked")]
    return {"jobs": len(done), "finish_minutes": round(max(w["fin"] for w in done), 1) if done else 0,
            "average_wait": round(sum(waits) / len(waits), 1) if waits else 0,
            "longest_wait": round(max(waits), 1) if waits else 0,
            "blocked_agent_minutes": round(sum(blocked), 1)}


def sample_workload(seed=7, agents=5, hours=8):
    """An example day: a few agents sending builds, tests, captures, AI jobs and installs. Labeled as an example."""
    import random
    rnd = random.Random(seed)
    mix = [("test", 4, 6, False, (6, 25)), ("build", 6, 8, False, (8, 30)), ("capture", 2, 4, False, (2, 8)),
           ("ai", 2, 24, True, (10, 40)), ("install", 1, 1, False, (1, 4))]
    t0 = datetime.datetime(2026, 1, 5, 9, 0, tzinfo=datetime.timezone.utc)
    jobs = []
    for a in range(agents):
        t = rnd.uniform(0, 20)
        while t < hours * 60:
            kind, c, mm, g, (lo, hi) = rnd.choice(mix)
            name = "%s %d" % (kind, rnd.randint(1, 3))
            true = rnd.uniform(lo, hi)
            if kind == "test" and rnd.random() < 0.25:
                true *= 0.3                       # a failing test stops early
            start = t0 + datetime.timedelta(minutes=t)
            jobs.append(dict(owner="agent-%d" % (a + 1), job=name, type=kind, resources=["phone"] if kind == "install"
                             else [], cpu=c, mem_gb=mm, gpu=g, expected=round((lo + hi) / 2), asked=start,
                             blocked=rnd.random() < 0.4, start=start, minutes=true,
                             end=start + datetime.timedelta(minutes=true), outcome="ok",
                             fp=fingerprint("agent-%d" % (a + 1), kind, name)))
            t += true + rnd.uniform(3, 25)
    return sorted(jobs, key=lambda j: j["asked"])


def compare(cfg, history_file=None, sample=False, as_json=False):
    if sample:
        jobs, source = sample_workload(), "an example day (5 agents, 8 hours, made up)"
    else:
        rows = []
        p = history_file or history_path()
        try:
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        rows.append(json.loads(line))
                    except ValueError:
                        pass
        except OSError as e:
            sys.exit("studio_lock: can't read %s (%s)" % (p, e))
        jobs, source = intervals_from_history(rows), p
    if not jobs:
        sys.exit("studio_lock: no finished jobs to compare yet. Try: compare --sample")
    m = machine(cfg)
    if sample:                                     # the example day runs on an example machine, not this one
        m = {"cores": 16, "memory_gb": 64.0, "keep_cores": 4, "keep_memory_gb": 16.0,
             "budget_cores": 12, "budget_memory_gb": 48.0}
    too_big = [j for j in jobs if j["cpu"] > m["budget_cores"] or j["mem_gb"] > m["budget_memory_gb"]]
    jobs = [j for j in jobs if j not in too_big]
    results = {pol: replay(jobs, m, pol) for pol in POLICIES}
    out = {"source": source, "jobs": len(jobs), "left_out_too_big": len(too_big), "machine": {"budget_cores": m["budget_cores"],
                                                              "budget_memory_gb": m["budget_memory_gb"]},
           "results": results,
           "note": "Replays what really happened, with real run times, under each policy. It doesn't model jobs "
                   "slowing each other down, so treat it as a fair comparison between policies, not a promise."}
    if as_json:
        print(json.dumps(out, indent=1))
        return 0
    print("Studio Lock compare: %d jobs from %s" % (len(jobs), source))
    print("Machine budget: %d cores, %.0f GB%s\n" % (m["budget_cores"], m["budget_memory_gb"],
                                                  " (an example machine)" if sample else ""))
    if too_big:
        print("Left out %d job(s) bigger than this machine's budget.\n" % len(too_big))
    print("%-28s %12s %12s %12s %16s" % ("policy", "all done", "avg wait", "longest", "blocked agents"))
    for pol in POLICIES:
        r = results[pol]
        print("%-28s %12s %12s %12s %16s" % (pol, fmt_minutes(r["finish_minutes"]), fmt_minutes(r["average_wait"]),
                                             fmt_minutes(r["longest_wait"]), fmt_minutes(r["blocked_agent_minutes"])))
    print("\n" + out["note"])
    return 0


# ================================================================ Studio Lock 4: the job's whole tree and shared daemons
# Builds, tests and AI jobs do much of their work outside their own process: a Gradle or Kotlin daemon, adb, ollama,
# Docker's VM, the Android emulator. While a v4 job runs, Studio Lock samples its whole process tree and these shared
# daemons every few seconds (/proc on Linux, one `ps` on macOS, a Toolhelp snapshot on Windows, where the job object
# already measures the tree) and adds the daemons' growth to the job's peak memory. When the job ends, processes it
# left running are stopped, except shared daemons (they are meant to outlive a job) and anything serving another
# booking. Only processes in the job's own process group (its job object on Windows) are ever touched.

DAEMONS = (("gradle", r"gradledaemon"), ("kotlin", r"kotlincompiledaemon"),
           ("adb", r"(^|[\\/\s])adb(\.exe)?(\s|$)"),
           ("ollama", r"(^|[\\/\s])ollama([\s._]|$)"),
           ("docker", r"(^|[\\/\s])(dockerd|com\.docker\.backend|vmmem|vmmemwsl)(\.exe)?(\s|$)|virtualization\.virtualmachine"),
           ("emulator", r"qemu-system|(^|[\\/\s])emulator(64)?(\.exe)?(\s|$)"),
           ("simulator", r"coresimulator|[\\/]simulator\.app/"),   # every process of a booted iOS Simulator (macOS)
           ("dotnet", r"vbcscompiler|/nodemode:|(^|[\\/\s])msbuild(\.exe|\.dll)? .*nodereuse:true"),
           ("sccache", r"(^|[\\/\s])sccache(\.exe)?(\s|$)"))
DAEMON_RE = [(n, re.compile(rx)) for n, rx in DAEMONS]
DAEMON_OF = {"gradle": "gradle", "gradlew": "gradle", "kotlinc": "kotlin", "adb": ("adb", "emulator"),
             "ollama": "ollama", "docker": "docker", "docker-compose": "docker", "podman": "docker",
             "emulator": "emulator", "dotnet": "dotnet", "msbuild": "dotnet", "sccache": "sccache",
             "simctl": "simulator", "xcodebuild": "simulator",
             # tools that boot or drive a phone emulator or the iOS Simulator for a test run or an install
             **{w: ("emulator", "simulator") for w in ("flutter", "expo", "react-native", "cap", "detox", "maestro",
                                                       "appium", "fastlane")}}
EMULATOR_DAEMONS = ("emulator", "simulator")    # phone emulators: heavy, shared, never paused or stopped
WIN_FULL_TEXT = ("java.exe", "javaw.exe", "node.exe", "bun.exe", "dotnet.exe", "msbuild.exe")   # programs whose command line says what they are


def daemon_name(text):
    low = (text or "").lower()
    return next((n for n, rx in DAEMON_RE if rx.search(low)), None)


def proc_table():
    """{pid: [parent pid, process group or None, memory in use GB or None, name and command line, and on POSIX the
    processor seconds it and its finished children used]}, or {} when it can't be read. On Windows memory is read only for shared daemons (the job object measures the job itself)."""
    t = {}
    try:
        if IS_WIN:
            for pid, ppid, exe in _win_snapshot():
                low = exe.lower()
                text = ("%s %s" % (exe, _win_cmdline(pid))).strip() if low in WIN_FULL_TEXT else exe
                t[pid] = [ppid, None, _win_rss(pid) if daemon_name(text) else None, text]
        elif sys.platform == "darwin":
            out = subprocess.run([shutil.which("ps") or "/bin/ps", "-Ao", "pid=,ppid=,pgid=,rss=,time=,args="],
                                 capture_output=True, text=True,
                                 encoding="utf-8", errors="replace", timeout=10).stdout
            for line in out.splitlines():
                f = line.split(None, 5)
                if len(f) == 6 and f[0].isdigit():
                    cpu = sum(float(x) * 60 ** i for i, x in enumerate(reversed(f[4].replace("-", ":").split(":"))))
                    t[int(f[0])] = [int(f[1]), int(f[2]), int(f[3]) / 2 ** 20, f[5], cpu]
        else:
            page, tick = os.sysconf("SC_PAGE_SIZE") / 2 ** 30, float(os.sysconf("SC_CLK_TCK"))
            for d in os.listdir("/proc"):
                if not d.isdigit():
                    continue
                try:
                    with open("/proc/%s/stat" % d, "rb") as f:
                        st = f.read().decode("utf-8", "replace")
                    comm, f = st[st.find("(") + 1:st.rfind(")")], st[st.rfind(")") + 2:].split()
                    text = comm
                    if comm.startswith("java") or comm in ("node", "qemu-system-x86", "qemu-system-aar", "dotnet"):
                        with open("/proc/%s/cmdline" % d, "rb") as c:
                            text = c.read().replace(b"\0", b" ").decode("utf-8", "replace").strip() or comm
                    t[int(d)] = [int(f[1]), int(f[2]), int(f[21]) * page, text, sum(int(x) for x in f[11:15]) / tick]
                except (OSError, ValueError, IndexError):
                    continue
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return {}
    return t


def full_command(pid):
    """One process's whole command line, or "" (the table keeps only names for most processes)."""
    try:
        if IS_WIN:
            return _win_cmdline(pid)
        if sys.platform.startswith("linux"):
            with open("/proc/%d/cmdline" % pid, "rb") as f:
                return f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip()
    except (OSError, ValueError):
        pass
    return ""


def job_tree(t, root):
    """The job's processes: its process group (v4 jobs lead their own) and every descendant of the job."""
    kids = {}
    for pid, r in t.items():
        kids.setdefault(r[0], []).append(pid)
    tree = {pid for pid, r in t.items() if r[1] == root} | {root}
    stack = list(tree)
    while stack:
        for c in kids.get(stack.pop(), []):
            if c not in tree:
                tree.add(c)
                stack.append(c)
    return tree & set(t)


class Sampler:
    """Samples a running v4 job: the tree's memory (POSIX), the shared daemons' growth, memory emergencies, and every
    process the job started (pid and start time), so what it leaves running can be found later without putting the
    job in a process group of its own."""

    def __init__(self, cmd=None):
        self.base, self.peak, self.names, self.tree_peak, self.low, self.emergency = {}, {}, {}, 0.0, 0, False
        self.uses = set()
        for w in words(cmd or []):
            got = DAEMON_OF.get(w)
            self.uses |= set(got) if isinstance(got, tuple) else {got} if got else set()
        self.uses |= {"kotlin"} if "gradle" in self.uses else set()
        self.seen, self.before = {}, set()
        self.hold, self.disk_shared, ds = None, False, disk_state()
        self.gpu_peak, self.gpu_cards_used, self.gpu_read, self.win_pids, self.n = 0.0, set(), False, None, 0
        self.gpu_every, self.gpu_job, self.gpu_neighbor = 6, False, False   # another graphics job beside it, seen
        self.gpu_on = True                              # graphics measured at all for this job (gpu_worth_sampling)
        self.spill_read, self.spill_peak = False, 0.0   # graphics memory spilled into the computer's memory
        self.ws_peak = None                             # Windows: the job's working set at graphics samples
        self.gpu_card_peak = {}                         # card id: the job's own graphics memory peak there
        self.heat_peak, self.heat_src = {}, set()       # heat and fan while it ran (watch-only, never decides)
        self.disk0 = self.disk_min = ds["free_gb"] if ds else None          # at any sample during the run
        self.vol = ds["vol"] if ds else None
        try:
            for pid, r in proc_table().items():
                if daemon_name(r[3]) and r[2] is not None:
                    self.base[pid] = r[2]
                if r[0] == os.getpid():
                    self.before.add(pid)
        except Exception:                               # sampling never matters more than the job
            pass

    def sample(self, root):
        try:
            t = proc_table()
            for pid, r in t.items():
                name = daemon_name(r[3])
                if name and r[2] is not None:
                    self.peak[pid], self.names[pid] = max(self.peak.get(pid, 0.0), r[2]), name
            self.n += 1
            if not IS_WIN and root:
                tree = job_tree(t, root)
                self.gpu_sample(tree, self.gpu_every)
                self.tree_peak = max(self.tree_peak, sum(t[p][2] or 0.0 for p in tree if p not in self.names))
                for p in tree - {root} - set(self.seen):
                    self.seen[p] = (pid_start(p), _sig(t[p][3]))
                if t and self.n % 12 == 0:              # about once a minute (on a real reading): forget the ended
                    for p in [p for p in self.seen if p not in t and p not in self.peak]:
                        del self.seen[p]                # (an ended process is never a leftover; a long build
                        #                                  starts thousands, so the list stays the live ones)
            self.disk_sample()
            self.heat_sample()
            ms = mem_state()
            bad = ms["pressure"] == "critical" or (ms["avail_gb"] is not None and ms["total_gb"] and
                                                   ms["avail_gb"] < max(0.5, 0.03 * ms["total_gb"]))
            self.low = self.low + 1 if bad else 0
            self.emergency = self.emergency or self.low >= 2          # sustained: two samples in a row
        except Exception:
            pass

    def gpu_sample(self, tree, every=6):
        """The job tree's graphics memory, every `every` samples (each 5 s): its peak, and which cards it used."""
        if not self.gpu_on or self.n % every != 1 or (not tree and not self.win_pids):
            return
        pids = set(tree or ()) | set(self.win_pids() if self.win_pids else ())
        counters = win_gpu_counters() if IS_WIN else None  # one query for both readings
        spill = gpu_spill(pids, counters)               # graphics memory kept in the computer's memory
        if spill is not None:
            self.spill_read, self.spill_peak = True, max(self.spill_peak, spill)
        if IS_WIN and self.win_pids:
            ws = sum(_win_rss(p) or 0.0 for p in pids)
            self.ws_peak = max(self.ws_peak or 0.0, ws)
        got = gpu_procs(pids, counters)
        if got is None:
            return
        self.gpu_read = True
        per = {}
        for d in got.values():
            for card, gb in d.items():
                per[card] = per.get(card, 0.0) + gb
        self.gpu_peak = max(self.gpu_peak, sum(per.values()))
        for k, v in per.items():                        # each card's own peak (the diagnostics' booked card)
            self.gpu_card_peak[k] = max(self.gpu_card_peak.get(k, 0.0), v)
        self.gpu_cards_used |= {k for k, v in per.items() if v >= 0.1}

    def heat_sample(self):
        """Heat and fan at this sample (heat_reading: Windows only, reused for 5 seconds): the hottest, the most
        held back and the slowest the job saw, for the history only."""
        try:
            h = heat_reading()
            if not h:
                return
            self.heat_src |= set(h.get("src") or ())
            for k, _, pick in HEAT_FIELDS:
                v = h.get(k)
                if v is not None:
                    self.heat_peak[k] = v if self.heat_peak.get(k) is None else pick(self.heat_peak[k], v)
        except Exception:
            pass

    def disk_sample(self):
        """The lowest free space on the job's drive so far, and whether another job shared the drive (or, for a
        graphics job, the graphics card) meanwhile."""
        if self.disk0 is not None:
            ds = disk_state()
            if ds and ds["vol"] == self.vol:
                self.disk_min = min(self.disk_min, ds["free_gb"])
        elif not self.gpu_job:
            return
        if not self.disk_shared or (self.gpu_job and not self.gpu_neighbor):
            try:
                host = socket.gethostname()
                others = [h for h in load_board()["holds"] if h.get("id") != self.hold and h.get("host") in (None, host)]
                self.disk_shared = self.disk_shared or any(h.get("disk_vol") in (self.vol, None) for h in others)
                #                      a booking without disk_vol (v3, the kit) may use this drive too
                self.gpu_neighbor = self.gpu_neighbor or (self.gpu_job and any(h.get("gpu") for h in others))
            except BoardError:
                pass

    def disk_grew(self):
        return None if self.disk0 is None else max(0.0, self.disk0 - self.disk_min)

    def growth(self):
        """GB the shared daemons grew while the job ran, and which. Only daemons the job's own command drives (or
        that it started itself) count, so a daemon another job drives isn't charged to this one. On Windows only
        daemons that were already running count: ones the job started are inside its job object and measured."""
        grew = {}
        for pid, p in self.peak.items():
            if IS_WIN and pid not in self.base or not (self.names[pid] in self.uses or pid in self.seen):
                continue
            d = p - self.base.get(pid, 0.0)
            if d > 0.02:
                grew[self.names[pid]] = grew.get(self.names[pid], 0.0) + d
        return sum(grew.values()), sorted(grew)


# ================================================================ Studio Lock 4: leftovers are stopped only once idle
# When a job ends, what it started and left running is noted, never stopped on the spot. A later Studio Lock command
# (any status, booking or sweep, at most once a minute) looks again, and stops a leftover only after it has been idle
# for "leftover_idle_minutes" (default 15): no processor use beyond a trivial floor, no listening port or open
# connection, and no child coming or going, across its whole subtree. Shared daemons and their subtrees, anything
# that serves another booking (a booked process, its parents and its subtree), and anything still working are kept.
# A process is only ever stopped when its pid still has the start time (and command) that was noted, so a reused pid
# is never touched. Cleanup never deletes, moves or edits a file.

LEFTOVER_IDLE_MINUTES = 15
IDLE_FLOOR_CORES = 0.01         # an idle process may use up to 1% of one core (timers, heartbeats)


def _sig(text):
    """A short fingerprint of a command line: enough to tell a reused pid, without storing the text (it may hold a
    token)."""
    import hashlib
    return hashlib.sha1((text or "").encode("utf-8", "replace")).hexdigest()[:12]


def program(text):
    """Only the program's name, for anything stored or shown: a command line may hold secrets."""
    w = (text or "").split()
    return re.sub(r"\.exe$", "", os.path.basename(w[0].rstrip("/\\")).lower()) if w else "?"


def subtree(t, pid):
    """A process and its descendants. Windows never reparents an orphan and reuses process ids, so there a child
    counts only if it started after its parent (else the parent id is a reused one: explorer.exe, whose parent exited
    long ago, would look like anyone's child); one whose start can't be read doesn't count."""
    kids = {}
    for p, r in t.items():
        kids.setdefault(r[0], []).append(p)
    out, stack, starts = {pid}, [pid], {}

    def start(p):
        if p not in starts:
            starts[p] = pid_start(p)
        return starts[p]
    while stack:
        parent = stack.pop()
        for c in kids.get(parent, []):
            if c not in out and c != parent and (not IS_WIN or (start(c) is not None and start(parent) is not None
                                                                and start(c) >= start(parent))):
                out.add(c)
                stack.append(c)
    return out & set(t)


def kept_pids(t, holds):
    """{pid: why it is never stopped}: shared daemons and their subtrees; booked processes, their parents and their
    subtrees."""
    keep = {}
    for p, r in t.items():
        d = daemon_name(r[3])
        if d:
            for x in subtree(t, p):
                keep.setdefault(x, "a shared %s daemon" % d)
    for h in holds:
        try:
            p = int(h.get("pid"))
        except (TypeError, ValueError):
            continue
        for x in subtree(t, p):
            keep.setdefault(x, "it serves another booking")
        for _ in range(64):
            if p not in t:
                break
            keep.setdefault(p, "it serves another booking")
            p = t[p][0]
    return keep


def _win_cpu(pid):
    w = _win_api()
    ctypes, k = w["ctypes"], w["k"]
    k.GetProcessTimes.argtypes = [w["wintypes"].HANDLE] + [ctypes.POINTER(ctypes.c_ulonglong)] * 4
    h = k.OpenProcess(0x1000, False, pid)
    if not h:
        return None
    try:
        x = [ctypes.c_ulonglong() for _ in range(4)]
        return (x[2].value + x[3].value) / 1e7 if k.GetProcessTimes(h, *[ctypes.byref(v) for v in x]) else None
    finally:
        k.CloseHandle(h)


def tree_cpu(t, pids):
    """Processor seconds the processes used (on POSIX with their finished children), or None when unknown."""
    if IS_WIN:
        got = [_win_cpu(p) for p in pids]
        return None if any(g is None for g in got) else sum(got)
    got = [t[p][4] if len(t.get(p, ())) > 4 else None for p in pids]
    return None if any(g is None for g in got) else sum(got)


def net_busy(pids):
    """The pids among these that listen on a TCP port or hold an open TCP connection, or None if that can't be read
    (then nothing counts as idle)."""
    info = tcp_info(pids)
    return None if info is None else {p for p, v in info.items() if v["listen"] or v["conn"]}


def tcp_info(pids):
    """{pid: {"listen": [ports], "conn": open connections}} for these pids (only ones with either), or None when it
    can't be read."""
    pids, out = set(pids), {}

    def add(p, port=None, conn=False):
        v = out.setdefault(p, {"listen": [], "conn": 0})
        if conn:
            v["conn"] += 1
        elif port and port not in v["listen"]:
            v["listen"].append(port)
    try:
        if IS_WIN:
            for state, port, p in _win_tcp_rows():
                if p in pids:
                    add(p, port, state == 5)
            return out
        if not pids:
            return out
        if sys.platform == "darwin":
            lsof = shutil.which("lsof") or "/usr/sbin/lsof"
            got = subprocess.run([lsof, "-nP", "-a", "-p", ",".join(str(p) for p in sorted(pids)), "-iTCP",
                                  "-sTCP:LISTEN,ESTABLISHED", "-FpnT"], capture_output=True, text=True,
                                 timeout=10).stdout
            p = name = None
            for x in got.split("\n"):
                if x[:1] == "p" and x[1:].isdigit():
                    p = int(x[1:])
                elif x[:1] == "n":
                    name = x[1:]
                elif x.startswith("TST=") and p in pids:
                    port = name.rsplit(":", 1)[-1] if name and "->" not in name else ""
                    add(p, int(port) if port.isdigit() else None, x[4:] == "ESTABLISHED")
            return out
        socks = {}
        for p in pids:
            try:
                fds = os.listdir("/proc/%d/fd" % p)
            except (FileNotFoundError, PermissionError):   # it ended meanwhile, or another user's
                continue
            for fd in fds:
                try:
                    link = os.readlink("/proc/%d/fd/%s" % (p, fd))
                except OSError:
                    continue
                if link.startswith("socket:["):
                    socks[link[8:-1]] = p
        for state, port, inode in _linux_tcp_rows():
            if inode in socks:
                add(socks[inode], port, state == "01")
        return out
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _linux_tcp_rows():
    """Linux: (state, local port, socket inode) of listening ("0A") and connected ("01") TCP sockets."""
    out = []
    for name in ("/proc/net/tcp", "/proc/net/tcp6"):
        try:
            with open(name) as f:
                for line in f.readlines()[1:]:
                    x = line.split()
                    if len(x) > 9 and x[3] in ("0A", "01"):
                        out.append((x[3], int(x[1].rsplit(":", 1)[1], 16), x[9]))
        except (OSError, ValueError):
            continue
    return out


def conn_on_ports(ports):
    """True when some TCP connection is open to one of these local ports (a request may be in flight), False when
    none is, None when it can't be read. Works for servers run by another user too (Linux, Windows)."""
    ports = set(ports)
    if not ports:
        return False
    try:
        if IS_WIN:
            return any(st == 5 and port in ports for st, port, _ in _win_tcp_rows())
        if sys.platform == "darwin":
            got = subprocess.run([shutil.which("lsof") or "/usr/sbin/lsof", "-nP", "-iTCP", "-sTCP:ESTABLISHED",
                                  "-Fn"], capture_output=True, text=True, timeout=10).stdout
            return any(x[:1] == "n" and "->" in x and x[1:].split("->")[0].rsplit(":", 1)[-1] in {str(p) for p in ports}
                       for x in got.split("\n"))
        return any(st == "01" and port in ports for st, port, _ in _linux_tcp_rows())
    except (OSError, ValueError, subprocess.TimeoutExpired):
        return None


def _win_tcp_rows():
    """Windows: (state, local port, pid) of every listening (2) or connected (5) TCP socket, IPv4 and IPv6, from
    GetExtendedTcpTable."""
    import ctypes
    import struct
    f = ctypes.windll.iphlpapi.GetExtendedTcpTable
    out = []
    for family, size, state_at, port_at, pid_at in ((2, 24, 0, 8, 20), (23, 56, 48, 20, 52)):
        n = ctypes.c_ulong(0)
        f(None, ctypes.byref(n), False, family, 5, 0)       # 5: every TCP row with its owning pid
        buf = ctypes.create_string_buffer(n.value + 4096)
        n = ctypes.c_ulong(len(buf))
        if f(buf, ctypes.byref(n), False, family, 5, 0) != 0:
            raise OSError("no TCP table")
        rows = struct.unpack_from("<I", buf, 0)[0]
        for i in range(rows):
            state, port, pid = (struct.unpack_from("<I", buf, 4 + i * size + at)[0] for at in (state_at, port_at,
                                                                                                pid_at))
            if state in (2, 5):                          # listening, connected
                out.append((state, ((port & 0xFF) << 8) | ((port >> 8) & 0xFF), pid))
    return out


def _leftovers():
    try:
        with open(path("leftovers.json"), encoding="utf-8") as f:
            d = json.load(f)
        return d if isinstance(d, dict) and isinstance(d.get("items"), list) else {"items": []}
    except (OSError, ValueError):
        return {"items": []}


# Positive proof of origin. Every job Studio Lock starts carries STUDIO_LOCK_JOB=<token> in its environment (its
# processes inherit it), and on Windows it also lives in a job object named for the token while its run lasts. Before
# any signal (pause, resume, stop), each process must show that marker: Linux reads /proc/PID/environ, Windows checks
# the job object's membership and else reads the process's environment block, macOS asks `ps -E` about those pids
# only. The token is kept in the booking, the ticket, the paused list and the leftovers list; anything without it, or
# a process without the marker, is never touched. So a file an agent edits can't point Studio Lock at a process it
# never started.

JOB_MARK = "STUDIO_LOCK_JOB"
TOKEN_RE = re.compile(r"^[0-9a-f]{16,32}$")


def job_token():
    return uuid.uuid4().hex[:16]


def _win_job_name(token):
    return "Local\\studio-lock-job-%s" % token


def marked(pids, token, unread=None):
    """The pids (of these) whose process carries this job's marker. Empty without a valid token. `unread` (a set)
    collects the pids whose marker couldn't be read (as opposed to read and missing)."""
    pids = sorted({int(p) for p in pids or () if str(p).lstrip("-").isdigit() and int(p) > 0})
    if not pids or not isinstance(token, str) or not TOKEN_RE.match(token):
        return set()
    mark = "%s=%s" % (JOB_MARK, token)
    out = set()
    if sys.platform == "darwin":
        for i in range(0, len(pids), 200):              # only these pids: never every process's environment
            try:
                text = subprocess.run([shutil.which("ps") or "/bin/ps", "-E", "-ww", "-o", "pid=,command=", "-p",
                                       ",".join(map(str, pids[i:i + 200]))], capture_output=True, text=True,
                                      encoding="utf-8", errors="replace", timeout=10).stdout
            except (OSError, subprocess.TimeoutExpired):
                if unread is not None:
                    unread.update(pids[i:i + 200])
                continue
            for line in text.splitlines():
                f = line.split(None, 1)
                if len(f) == 2 and f[0].isdigit() and int(f[0]) in pids and mark in f[1].split():
                    out.add(int(f[0]))
        return out
    for p in pids:
        try:
            if IS_WIN:
                if _win_in_job(p, _win_job_name(token)) or mark in _win_environ(p).split("\0"):
                    out.add(p)
            elif sys.platform.startswith("linux"):
                with open("/proc/%d/environ" % p, "rb") as f:
                    if mark.encode("ascii") in f.read().split(b"\0"):
                        out.add(p)
        except Exception:                               # unreadable: no proof, so never touched
            if unread is not None and pid_alive(p):
                unread.add(p)
            continue
    return out


def cleanup_after(root, job=None, owner=None, jobname=None, seen=None, before=(), token=None):
    """What a finished job left running: [(pid, program, "waiting" or "kept: why")]. Nothing is stopped here: the
    ones not kept are noted and stopped later only once idle (check_leftovers). Candidates: on POSIX the processes
    the job started (sampled, with start times), plus on Linux orphans that came back to Studio Lock and on macOS
    orphans left in its process group; on Windows what is still in the job's job object. Each must carry the job's
    marker. Never acts when the board can't be read."""
    try:
        holds = load_board()["holds"]
    except BoardError:
        return []
    t = proc_table()
    if IS_WIN:
        cand = {p: (pid_start(p), None) for p in (_win_job_pids(job) if job else []) if p != root and p in t}
    else:
        cand = {p: v for p, v in (seen or {}).items() if p in t and p != root and _same_process(p, v[0], v[1], t)}
        groups = {os.getpgrp(), root} if sys.platform == "darwin" else set()   # macOS has no subreaper: orphans
        cand.update({p: (pid_start(p), _sig(r[3])) for p, r in t.items() if p != root and p not in before and (
            sys.platform.startswith("linux") and r[0] == os.getpid()       # of this process group, or of the job's
            or groups and r[0] == 1 and r[1] in groups)})                    # own (the job stays in it)
    ok = marked(cand, token)                            # only what carries this job's marker
    cand = {p: v for p, v in cand.items() if p in ok}
    keep = kept_pids(t, [h for h in holds if str(os.getpid()) not in (str(h.get("pid")), str(h.get("runner_pid")))])
    done, note = [], []
    for p in sorted(cand):
        what = program(full_command(p) or t[p][3])
        d = daemon_name(full_command(p) or t[p][3])
        if d or p in keep:
            done.append((p, what, "kept: " + ("a shared %s daemon" % d if d else keep[p])))
            continue
        tree = subtree(t, p)
        note.append({"pid": p, "start": cand[p][0], "sig": cand[p][1], "program": what, "owner": owner,
                     "job": jobname, "noted": iso(), "idle_since": iso(), "checked": iso(), "kids": sorted(tree),
                     "cpu": tree_cpu(t, tree), "host": socket.gethostname(), "token": token})
        done.append((p, what, "waiting"))
    if note:
        with BoardLock():
            d = _leftovers()
            have = {(x.get("pid"), x.get("start")) for x in d["items"]}
            d["items"] += [x for x in note if (x["pid"], x["start"]) not in have]
            write_json(path("leftovers.json"), d)
        for x in note:
            log_event("leftover", owner=owner, job=jobname, pid=x["pid"], program=x["program"],
                      why="left running by the job; stopped only once idle")
    return done


def item_ended(x, t):
    """True only when every process of a paused item is gone (or its id was reused). An empty or partial process
    list never makes one look ended: a pid still alive counts as the item's unless its start time says otherwise."""
    for p, start, sig in x.get("procs") or []:
        if not pid_alive(p):
            continue
        now_start = pid_start(p)
        if start is not None and now_start is not None:
            if now_start == start:
                return False
        elif p not in t or _same_process(p, start, sig, t):
            return False
    return True


def _same_process(pid, start, sig, t):
    now_start = pid_start(pid)
    if start is not None and now_start is not None:
        return now_start == start
    return sig is None or _sig(t[pid][3]) == sig       # macOS: no start time, so the command must match


def check_leftovers(cfg=None, force=False):
    """Look at the noted leftovers (at most once a minute) and stop the ones idle long enough. Returns the ones
    still waiting, each with "idle_minutes"."""
    d = _leftovers()
    if not d["items"] or (not force and (minutes_since(d.get("checked")) or 99) < 1):
        return d["items"]
    cfg = cfg or load_config(config_path())
    limit = float(cfg.get("leftover_idle_minutes", LEFTOVER_IDLE_MINUTES))
    obs = observing(cfg)
    t = proc_table()
    if not t:
        return d["items"]
    stop = []
    with BoardLock():
        d = _leftovers()
        keep = kept_pids(t, load_board()["holds"])
        mine = [x for x in d["items"] if x.get("host") in (None, socket.gethostname())]
        busy = net_busy(set().union(*[subtree(t, x["pid"]) for x in mine if x["pid"] in t]))
        left = [x for x in d["items"] if x not in mine]
        for x in mine:
            p = x["pid"]
            if p not in t or not _same_process(p, x.get("start"), x.get("sig"), t):
                continue                                # gone by itself (or its pid now belongs to another)
            if not marked([p], x.get("token")):
                continue                                # no proof Studio Lock started it: dropped, never stopped
            tree = subtree(t, p)
            cpu = tree_cpu(t, tree)
            secs = max(1.0, (minutes_since(x.get("checked")) or 0) * 60)
            working = (cpu is None or x.get("cpu") is None or cpu - x["cpu"] > IDLE_FLOOR_CORES * secs
                       or sorted(tree) != x.get("kids") or busy is None or bool(busy & tree) or bool(set(keep) & tree))
            x.update(cpu=cpu, kids=sorted(tree), checked=iso())
            if working:
                x["idle_since"] = iso()
            x["idle_minutes"] = round(minutes_since(x["idle_since"]) or 0, 1)
            if x["idle_minutes"] >= limit and not working and obs:
                if not x.get("observed"):               # observe-only: written down once, never stopped
                    x["observed"] = True
                    audit("cleanup", "stop %s (process %d), left running by %s's %r and idle for %.0f minutes" % (
                        x.get("program"), p, x.get("owner"), x.get("job"), x["idle_minutes"]), done=False)
                left.append(x)
            elif x["idle_minutes"] >= limit and not working:
                proven = marked(tree, x.get("token"))
                stop.append((x, {q: (pid_start(q), _sig(t[q][3])) for q in tree if q in proven}))
            else:
                left.append(x)
        d.update(items=left, checked=iso())
        write_json(path("leftovers.json"), d)
    for x, tree in stop:
        _stop_tree(tree)
        audit("cleanup", "stopped %s (process %d), left running by %s's %r and idle for %.0f minutes" % (
            x.get("program"), x["pid"], x.get("owner"), x.get("job"), x["idle_minutes"]))
        log_event("cleanup", owner=x.get("owner"), job=x.get("job"), pid=x["pid"], program=x.get("program"),
                  action="stopped", why="left running by its job and idle for %.0f minutes (no processor, network "
                                        "or child activity); Studio Lock started it" % x["idle_minutes"])
    return left


def _stop_tree(tree):
    """Stop these processes (each checked against its noted start time and command first): politely, then, after a
    few seconds, for good."""
    t = proc_table() if tree else {}
    alive = [p for p, (start, sig) in tree.items() if p in t and _same_process(p, start, sig, t)]
    signaled = list(alive)
    if IS_WIN and alive:                                # politely: taskkill without /F asks each to close
        try:
            subprocess.run([exe("taskkill") or "taskkill"] + [x for p in alive for x in ("/PID", str(p))],
                           capture_output=True,
                           timeout=15)
        except (OSError, subprocess.TimeoutExpired):
            pass
    for p in [] if IS_WIN else alive:
        try:
            os.kill(p, 15)
        except OSError:
            pass
    if not alive:
        return signaled
    end = time.time() + 3
    while time.time() < end:
        t = proc_table()
        alive = [p for p in alive if p in t and _same_process(p, tree[p][0], tree[p][1], t)]
        if not alive:
            return signaled
        time.sleep(0.2)
    for p in alive:
        try:
            _win_stop(p) if IS_WIN else os.kill(p, 9)
        except OSError:
            pass
    return signaled


# ---------------------------------------------------------------- running a job and measuring it

def _win_job_start(p, token):
    """Put the started (suspended) process tree in a job object named for the job's token (the proof of origin while
    the run lasts), then let it run. Always resumes it, or stops it if it can't, so a job is never left frozen."""
    import ctypes
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateJobObjectW.restype = wintypes.HANDLE
    k.CreateJobObjectW.argtypes = [ctypes.c_void_p, wintypes.LPCWSTR]
    k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
    k.AssignProcessToJobObject.restype = wintypes.BOOL
    job = None
    try:
        job = k.CreateJobObjectW(None, _win_job_name(token) if token else None)   # the guard finds it by name
        if job and not k.AssignProcessToJobObject(job, wintypes.HANDLE(int(p._handle))):
            k.CloseHandle.argtypes = [wintypes.HANDLE]
            k.CloseHandle(job)                          # never leak the handle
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


def _tty(stream):
    try:
        return stream.isatty()
    except (AttributeError, ValueError, OSError):
        return False


OUT_PUNCH_BYTES = 8 * 2 ** 20  # a job's output file gives back the space of what was passed on, every 8 MB


def _punch(fh, upto):
    """Give the disk space of a file's first `upto` bytes back, keeping its size and offsets (a hole): Linux
    fallocate, macOS F_PUNCHHOLE, Windows a sparse file's zeroed range. False where that can't be done."""
    import ctypes
    try:
        fd = fh.fileno()
        if IS_WIN:
            import msvcrt
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.DeviceIoControl.argtypes = [wintypes.HANDLE, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                                          ctypes.c_void_p, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                          ctypes.c_void_p]
            k.DeviceIoControl.restype = wintypes.BOOL
            h, n = wintypes.HANDLE(msvcrt.get_osfhandle(fd)), wintypes.DWORD(0)
            rng = (ctypes.c_longlong * 2)(0, upto)
            return bool(k.DeviceIoControl(h, 0x000900C4, None, 0, None, 0, ctypes.byref(n), None) and   # SPARSE
                        k.DeviceIoControl(h, 0x000980C8, rng, ctypes.sizeof(rng), None, 0, ctypes.byref(n), None))
        if sys.platform == "darwin":                    # fcntl is variadic: through Python's own fcntl, which
            import fcntl                                # passes the struct correctly on Apple Silicon
            fcntl.fcntl(fd, 99, struct.pack("IIqq", 0, 0, 0, upto))   # F_PUNCHHOLE: flags, reserved, offset, length
            return True
        libc = ctypes.CDLL(None, use_errno=True)
        libc.fallocate.argtypes = [ctypes.c_int, ctypes.c_int, ctypes.c_int64, ctypes.c_int64]
        return libc.fallocate(fd, 0x02 | 0x01, 0, upto) == 0        # FALLOC_FL_PUNCH_HOLE | FALLOC_FL_KEEP_SIZE
    except Exception:
        return False


def _follow(src, dst, tail, lock, done, ends=None):
    """Pass a job's output through from the file it writes to, as it comes (flushed at once), keeping the last 64 KB
    for the failure explainer. Once the job has ended it passes on everything up to the size the file had then
    (ends[src]), however slow the reader, and stops there: what a daemon writes later isn't the job's. What has been
    passed on gives its disk space back as it goes (_punch), so a chatty job never fills the disk with its output."""
    out, pos, ends, punched = getattr(dst, "buffer", None), 0, ends or {}, 0
    try:
        f = open(src, "rb")
    except OSError:
        return
    try:
        hole = open(src, "r+b")                         # its own handle: punching needs write access
    except OSError:
        hole = None
    idle = 0.05
    with f:
        while True:
            n = 65536
            if done.is_set() and ends.get(src) is not None:
                if pos >= ends[src]:
                    break
                n = min(n, ends[src] - pos)
            chunk = f.read(n)
            pos += len(chunk)
            if not chunk:
                if done.is_set():
                    break
                time.sleep(idle)                        # quiet output: look less often, up to 4 times a second
                idle = min(0.25, idle * 2)
                continue
            idle = 0.05
            try:
                if out is not None:
                    out.write(chunk)
                else:
                    dst.write(chunk.decode("utf-8", "replace"))
                dst.flush()
            except (OSError, ValueError):
                pass
            with lock:
                tail.append(chunk)
                while sum(len(c) for c in tail) > 65536 and len(tail) > 1:
                    tail.popleft()
            if hole is not None and pos - punched >= OUT_PUNCH_BYTES:
                upto = pos - pos % (2 ** 20)            # whole megabytes: every file system's block size divides it
                if not _punch(hole, upto):
                    hole.close()
                    hole = None
                punched = upto
    if hole is not None:
        hole.close()


def _out_file(name):
    """A private file for one stream of a job's output (removed when the job ends; old ones are swept)."""
    d = path("out")
    os.makedirs(d, exist_ok=True)
    for x in os.listdir(d):
        try:
            if time.time() - os.path.getmtime(os.path.join(d, x)) > 86400:
                os.remove(os.path.join(d, x))
        except OSError:
            pass
    p = os.path.join(d, "%d-%s.%s" % (os.getpid(), uuid.uuid4().hex[:8], name))
    return p, os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb")


def job_env(token=None, width=None):
    """The one place a job's environment is built: the caller's own, plus Studio Lock's few additions: the job's
    marker (its proof of origin), and a gated owner's width defaults (job_width), never over a value the caller set.
    Never written to the board, a ticket, a log or the history (the marker's token is: it proves, it grants nothing)."""
    env = dict(os.environ)
    for k in ("STUDIO_LOCK_RUNNER_FORK", "STUDIO_LOCK_WAIT_UNTIL", "STUDIO_LOCK_MEASURED", "STUDIO_LOCK_WSL_BUSY",
              "STUDIO_LOCK_FROM_WSL", "STUDIO_LOCK_TICKET_NEXT", "STUDIO_LOCK_UMASK", "STUDIO_LOCK_RESTARTED_BY"):
        env.pop(k, None)                                # Studio Lock's own hand-offs stay with Studio Lock
    if token:
        env[JOB_MARK] = token                           # its processes inherit it
    if width:
        width["set"] = {k: v for k, v in width["vars"].items() if k not in env}
        if not width["observe"]:
            env.update(width["set"])
    return env


def keep_awake(pid):
    """Hold the computer awake (the display may still sleep) while process pid runs. Returns what release_awake
    needs, or None where there's no way. The hold can't outlive the job: on Windows it belongs to this thread (and
    ends with this process); on macOS caffeinate and on Linux systemd-inhibit watch the job's pid and end with it."""
    try:
        q = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                 start_new_session=True)
        if IS_WIN:
            import ctypes
            return "win" if ctypes.windll.kernel32.SetThreadExecutionState(0x80000001) else None   # system needed
        if sys.platform == "darwin":
            c = shutil.which("caffeinate") or "/usr/bin/caffeinate"
            return subprocess.Popen([c, "-i", "-w", str(pid)], **q) if os.path.exists(c) else None
        si = shutil.which("systemd-inhibit")
        if si:
            return subprocess.Popen([si, "--what=sleep", "--who=Studio Lock", "--why=a job is running",
                                     "--mode=block", "sh", "-c", 'while kill -0 "$0" 2>/dev/null; do sleep 5; done',
                                     str(pid)], **q)
    except (OSError, AttributeError, ValueError):
        pass
    return None


def release_awake(h):
    try:
        if h == "win":
            import ctypes
            ctypes.windll.kernel32.SetThreadExecutionState(0x80000000)
        elif h is not None:
            try:
                os.killpg(h.pid, 15)                    # its own session: the helper and its shell loop
            except (OSError, AttributeError):
                h.terminate()
            h.wait(5)
    except (OSError, AttributeError, ValueError, subprocess.TimeoutExpired):
        pass


def _subreaper():
    """Linux: orphans of the job come back to this process instead of init, so leftovers can be found."""
    try:
        import ctypes
        ctypes.CDLL(None, use_errno=True).prctl(36, 1, 0, 0, 0)    # PR_SET_CHILD_SUBREAPER
    except Exception:
        pass


def gpu_worth_sampling(owner, task_type, job, cmd_key):
    """Is this job's graphics use worth measuring while it runs (every 30 s, a program started each time on some
    systems)? Yes for its first 3 runs and while any of its last 10 measured runs used graphics; a job that booked
    graphics is always measured. Learning a job's graphics need (learned_v4) reads these measurements."""
    try:
        learn = learned_stats().get("learn", {})
        for key in learn_keys(owner, task_type, job, cmd_key):
            rows = learn.get(key, [])
            if len(rows) >= 3:
                return any((r[4] or 0) > 0 or (len(r) > 5 and (r[5] or 0) > 0) for r in rows[-10:])
    except Exception:
        pass
    return True


def run_watched(cmd, v4=False, info=None, out=None, on_start=None, log=None, width=None, on_end=None):
    """Run the job at lower priority and measure what it really used. Returns (exit code, measurements).
    The job keeps the terminal experience: it stays in Studio Lock's process group (so a terminal's Ctrl+C, Ctrl+Z
    and keyboard reach it, and a harness that stops the group stops it too), its input is always inherited, and an
    output that is a terminal stays the terminal. v4 (owners under the v4 gate): its tree and the shared daemons are
    sampled every few seconds; an output that isn't a terminal goes to a private file that is passed through as it
    grows (a daemon the job leaves running keeps a file, never a broken pipe), keeping the tail; what it leaves
    running is noted for cleanup once idle. `out`: a ticket run writes straight into that file. `on_start(pid)` is
    told the job's pid. `info` receives "tail" (bytes) and "cleanup". `log`: the path of `out`."""
    info = {} if info is None else info
    log = log or (getattr(out, "name", None) if isinstance(getattr(out, "name", None), str) else None)
    start, start_awake, _ = clocks()
    cpu0, loads = _cpu_times(), [0.0, 0]                # for the clean-timing tag: how busy the neighbors were
    gpu, rates, last = [0.0, 0, 0.0], [], [time.time(), 0.0]   # running totals, so a day-long job keeps no list
    stop, done = threading.Event(), threading.Event()
    job = None
    files, streams = [], dict(stdin=subprocess.DEVNULL if out is not None else None)
    if out is not None:
        streams.update(stdout=out, stderr=out)
    elif v4:
        for n, dst in (("stdout", sys.stdout), ("stderr", sys.stderr)):
            if not _tty(dst):
                fp, fh = _out_file(n)
                files.append((fp, fh, dst))
                streams[n] = fh
    sampler = Sampler(cmd) if v4 else None
    gpu_on = bool(info.get("gpu")) or info.get("sample_gpu", True)
    if sampler:
        sampler.hold = info.get("hold")
        sampler.gpu_every = 2 if info.get("gpu") else 6   # graphics jobs every 10 s, others every 30 s
        sampler.gpu_job = bool(info.get("gpu"))
        sampler.gpu_on = gpu_on
    token = job_token() if v4 else None
    info["token"] = token
    streams["env"] = job_env(token, width)
    if v4 and sys.platform.startswith("linux") and _restart["argv"] is not None:   # only as a program of its own
        _subreaper()
    try:
        if IS_WIN:
            p = subprocess.Popen(cmd, creationflags=0x00000004 | 0x00004000, **streams)  # suspended, below normal
            try:
                job = _win_job_start(p, token)
            except RuntimeError:
                log_event("measure_off", why="the job object failed; the job ran unmeasured")
                p = subprocess.Popen(cmd, creationflags=0x00004000, **streams)
        else:
            import resource
            before = resource.getrusage(resource.RUSAGE_CHILDREN)
            grp = _own_group()
            p = subprocess.Popen(cmd, preexec_fn=lambda: _job_preexec(grp), **streams)
            if grp:
                _forward_signals(p.pid)
    finally:
        for _, fh, _ in files:                          # the job has its own copy now
            fh.close()
    if on_start:
        try:
            on_start(p.pid)
        except Exception:
            pass
    if lockdown():                                      # the glass broke while it was starting: it ends now
        say("the person broke the glass just as this job started, so it was stopped. Don't run it again until they "
            "run `studio_lock restore`.", state="stopped")
        try:
            p.terminate()
            p.wait(3)
        except subprocess.TimeoutExpired:
            p.kill()
        except OSError:
            pass
    cfg_now = load_config(config_path()) if v4 else {}
    awake = keep_awake(p.pid) if v4 and not in_wsl() and cfg_now.get("keep_awake", True) and not observing(cfg_now) \
        else None                                       # in WSL the Windows stand-in holds the computer awake
    tail, lock, pumps, ends = collections.deque(), threading.Lock(), [], {}
    for fp, _, dst in files:
        pumps.append(threading.Thread(target=_follow, args=(fp, dst, tail, lock, done, ends), daemon=True))
        pumps[-1].start()
    every = 5 if v4 else 15                             # v4 samples memory every 5 s; processor rate every 15 s

    def watch():
        n = 0
        while not stop.wait(2 if (v4 and n == 0) else every):
            n += 1
            if out is not None and n % 3 == 0:
                cap_log(log)                            # a ticket's log never fills the disk
            if v4 and info.get("hold"):
                guard_tick()
                x = paused_item(info["hold"])
                if bool(x) != bool(info.get("paused_now")):
                    info["paused_now"], info["paused"] = bool(x), info.get("paused") or bool(x)
                    say("your job is paused (not stopped): %s. It resumes by itself%s; nothing to do." % (
                        x["why"], " when the person says so" if x.get("ask") else "") if x else
                        "your job is running again.", state="paused" if x else "resumed")
            if sampler:
                sampler.sample(None if IS_WIN else p.pid)
                if IS_WIN and job:
                    sampler.win_pids = lambda: _win_job_pids(job)
                    sampler.gpu_sample(None, sampler.gpu_every)
                if cpu0 is None and hasattr(os, "getloadavg"):
                    loads[0] += os.getloadavg()[0]      # macOS: no system processor counters to read cheaply
                    loads[1] += 1
            if job and n % (15 // every) == 0:
                try:
                    c = _win_job_read(job, close=False)[0]
                    t = time.time()
                    if c is not None and t > last[0]:
                        rates[:] = [max(rates + [(c - last[1]) / (t - last[0])])]   # the peak rate so far
                        last[0], last[1] = t, c
                except (OSError, AttributeError, ValueError):
                    pass
            if gpu_on and n % (30 // every) == 0:
                g = gpu_percent()
                if g is not None:
                    gpu[0], gpu[1], gpu[2] = gpu[0] + g, gpu[1] + 1, max(gpu[2], g)
    t = threading.Thread(target=watch, daemon=True)
    t.start()
    while True:
        try:
            code = p.wait()
            break
        except KeyboardInterrupt:                       # Ctrl+C reached the job too: it decides, Studio Lock waits
            continue
    if on_end:
        try:
            on_end()
        except Exception:
            pass
    stop.set()
    release_awake(awake)                                # before cleanup, so the helper is never taken for a leftover
    t.join(25)
    end, end_awake, _ = clocks()
    wall = max(0.001, end - start)
    slept = wall - (end_awake - start_awake)
    if slept > SLEEP_GAP_SECONDS:          # the computer slept during the job: measure over the time it was awake
        wall = max(0.001, end_awake - start_awake)
    cpu_s = peak = left = None
    if IS_WIN:
        if job:
            try:
                cpu_s, peak, left = _win_job_read(job, close=False)
            except (OSError, AttributeError, ValueError):
                pass
    else:
        import resource
        after = resource.getrusage(resource.RUSAGE_CHILDREN)
        cpu_s = (after.ru_utime - before.ru_utime) + (after.ru_stime - before.ru_stime)
        peak = after.ru_maxrss / (2 ** 30 if sys.platform == "darwin" else 2 ** 20)
    if v4:
        try:
            info["cleanup"] = cleanup_after(p.pid, job, info.get("owner"), info.get("job"), sampler.seen,
                                            sampler.before, token)
        except Exception as e:                          # cleanup trouble never changes the job's result
            log_event("cleanup_skipped", why="%s: %s" % (type(e).__name__, e))
    if job:
        try:
            _win_api()["k"].CloseHandle(job)
        except Exception:
            pass
    for fp, _, _ in files:
        try:
            ends[fp] = os.path.getsize(fp)              # all the job wrote is passed on, however slow the reader
        except OSError:
            pass
    done.set()
    until = time.time() + 60                            # a reader that stalls longer than this loses the rest
    for th in pumps:
        th.join(max(0.0, until - time.time()))
    for fp, _, _ in files:
        try:
            os.remove(fp)                               # Windows: still open by a daemon; swept after a day
        except OSError:
            pass
    with lock:
        info["tail"] = b"".join(tail)
    if out is not None:
        try:
            out.flush()
            with open(log, "rb") as f:
                f.seek(max(0, os.path.getsize(log) - 65536))
                info["tail"] = f.read()
        except (OSError, AttributeError, TypeError, ValueError):
            pass
    m = {"wall_seconds": round(wall, 1)}
    if slept > SLEEP_GAP_SECONDS:
        m["slept_seconds"] = round(slept)
    if cpu_s is not None:
        m.update(cpu_seconds=round(cpu_s, 1), avg_cores=round(cpu_s / wall, 2))
        cpu1, busy = _cpu_times(), None
        if cpu0 and cpu1 and cpu1[1] > cpu0[1]:
            busy = (1 - (cpu1[0] - cpu0[0]) / (cpu1[1] - cpu0[1])) * (os.cpu_count() or 1)
        elif loads[1]:
            busy = loads[0] / loads[1]
        if busy is not None and v4:
            m["neighbor_cores"] = round(max(0.0, busy - cpu_s / wall), 2)
    if peak is not None:
        m["peak_mem_gb"] = round(peak, 2)
    if sampler:
        grew, names = sampler.growth()
        if not IS_WIN:
            m["tree_peak_gb"] = round(sampler.tree_peak, 2)
        if grew:
            m["daemon_mem_gb"] = round(grew, 2)
            info["daemons"] = names
        m["peak_mem_gb"] = round(max(peak or 0.0, sampler.tree_peak) + grew, 2)
        if sampler.emergency:
            m["mem_emergency"] = 1
        if sampler.gpu_read:                            # graphics memory, when it could be read
            if len(sampler.gpu_cards_used) > 1:
                m["gpu_multi"] = True
            else:
                m["gpu_mem_gb"] = round(sampler.gpu_peak, 2)
        if sampler.spill_read and sampler.spill_peak >= 0.05:
            m["gpu_spill_gb"] = round(sampler.spill_peak, 2)   # shown and kept in the history, never added to memory
        m.update(graphics_diag(sampler, peak, info, grew))
        sampler.disk_sample()                           # a job shorter than one sample is still measured
        sampler.heat_sample()
        m.update(heat_fields(sampler.heat_peak, sampler.heat_src))
        if sampler.gpu_neighbor:
            m["gpu_neighbor"] = 1                       # even one that ended before this job did
        if sampler.disk_grew() is not None:
            m["disk_gb"] = round(sampler.disk_grew(), 2)
            if sampler.disk_shared:
                m["disk_shared"] = True
    if info.get("paused"):
        m["paused_run"] = 1                             # its time and peak aren't its own: not learned from
    if rates:
        m["peak_cores"] = round(max(rates), 2)
    if left:
        m["left_running"] = left
    if gpu[1]:
        m.update(gpu_avg=round(gpu[0] / gpu[1]), gpu_max=round(gpu[2]))
    return code, m


# ---------------------------------------------------------------- status, report, history

def leftovers_now(cfg=None):
    """Leftovers still waiting to be idle (and any now stopped). Trouble here never breaks anything else."""
    try:
        return check_leftovers(cfg)
    except Exception as e:
        log_event("leftovers_skipped", why="%s: %s" % (type(e).__name__, e))
        return []


def board_now():
    """The board, tidied; saved only when tidying changed something (the dashboard asks every 4 seconds)."""
    sweep_tmp()
    leftovers_now()
    with BoardLock():
        b = load_board()
        before = json.dumps(b, sort_keys=True)
        tidy(b)
        if json.dumps(b, sort_keys=True) != before:
            save_board(b)
    return b


_WEEK = {}


def week(days=7):
    """Each owner's jobs, hours, waits and failures over the last days, from the history. A long-lived process (the
    dashboard) reuses its answer for a minute."""
    key = (days, history_path(), home_dir())
    got = _WEEK.get(key)
    if got and 0 <= time.time() - got[0] < 60:
        return got[1]
    out = _week(days)
    _WEEK.clear()
    _WEEK[key] = (time.time(), out)
    return out


def _week(days, rows=None):
    owners, down = {}, 0.0
    for r in (read_history(days=days) if rows is None else rows):
        o = owners.setdefault(str(r.get("owner") or "?")[:60], {"jobs": 0, "hours": 0.0, "waited_minutes": 0.0,
                                                                "ran_long": 0, "failed": 0, "stuck": 0})
        k = r.get("kind")
        if k == "released":
            o["jobs"] += 1
            o["hours"] += (_num(r.get("held_minutes")) or 0.0) / 60     # one bad row never breaks the report
            o["ran_long"] += 1 if (_num(r.get("off_by_minutes")) or 0.0) > 0 else 0
            o["failed"] += 1 if r.get("outcome") not in (None, "ok") else 0
        elif k == "claimed":
            o["waited_minutes"] += _num(r.get("waited_minutes")) or 0.0
        elif k == "stale_cleared":
            o["stuck"] += 1
        elif k == "up":
            down += _num(r.get("down_minutes")) or 0.0
    owners.pop("?", None)
    for o in owners.values():
        o["hours"], o["waited_minutes"] = round(o["hours"], 1), round(o["waited_minutes"])
    return {"days": days, "owners": owners, "down_minutes": round(down)}


def snapshot(cfg, offers=False):
    """Everything the dashboard shows, as plain JSON. The schema is in DASHBOARD.md."""
    b = board_now()
    m, (cpu, mem, gpu) = machine(cfg), booked(b)
    lv = live(with_gpu=True)
    t = now()
    pr = load_priorities()
    beside = pr["data"].get("stuck_beside_minutes")
    try:
        order = ranked(b["queue"], pr, planner_knowledge(), week_hours() if b["queue"] else {})
    except Exception as e:                              # the order is extra; the status never fails for it
        log_event("rank_skipped", why="%s: %s" % (type(e).__name__, e))
        order = [[q, 0.0, []] for q in sorted(b["queue"], key=lambda q: q["since"])]

    def job(h, waiting=False):
        started = queued_at(h) if waiting else h.get("started")
        age = (minutes_since(started) or 0) - (0 if waiting else (slept_seconds(h.get("clock")) or 0) / 60)
        out = {"owner": h.get("owner"), "job": shown_job(h.get("job")), "type": h.get("type"),
               "resources": h.get("resources") or [], "cpu": asked_cpu(h), "memory_gb": h.get("mem_gb"),
               "gpu": bool(h.get("gpu")), "since": started, "minutes": round(age, 1)}
        out.update(ai_fields(h.get("agent_info"), h.get("owner")))   # which AI holds it or waits (report, page)
        if not waiting:
            out["expected_minutes"] = h.get("expected_minutes")
            out["late_minutes"] = max(0, round(age - float(h.get("expected_minutes") or 0), 1))
            out["likely_stuck"] = stuck_info(h, cfg, beside)
        for x in ("ticket", "lane", "ready_by", "paused", "paused_why", "disk_gb", "gpu_gb", "gpu_card", "gpu_shared"):
            if h.get(x):
                out[x] = h[x]
        return out

    def waiting_job(i, q, sc, parts):
        return dict(job(q, True), position=i + 1, name=handle(q), score=round(sc, 1), priority=explain(parts),
                    why=WHY_WORDS.get(q.get("why"), q.get("why")) if isinstance(q.get("why"), str) else None,
                    level=level_of(q, pr)[0], parts=[{"why": w, "points": round(p, 1)} for w, p in parts])
    devices = []
    held = {n for h in b["holds"] for n in (h.get("resources") or [])}
    named = dict({n: {"note": BUILTIN.get(n) or ("Network port %d." % port_of(n) if port_of(n) else "")}
                  for n in set(BUILTIN) | held}, **cfg["resources"])
    for name, entry in sorted(named.items()):
        h = next((h for h in b["holds"] if name in (h.get("resources") or [])), None)
        devices.append({"name": name, "note": entry.get("note", ""), "gpu": bool(entry.get("gpu")),
                        "down": b["down"].get(name, {}).get("why"),
                        "held_by": {"owner": h["owner"], "job": shown_job(h["job"]), "since": h["started"],
                                    "ai": ai_fields(h.get("agent_info"), h.get("owner"))["ai"]}
                        if h else None})
    ds, ident = disk_state(), machine_identity(cfg)
    gfx = gpu_cards() if any(h.get("gpu") for h in b["holds"]) or gpu else {"cards": [], "unified": None}
    gfx = dict(gfx, cards=[dict({k: (round(v, 1) if isinstance(v, float) else v) for k, v in c_.items()
                                 if k in ("id", "name", "total_gb", "used_gb", "apu", "spill_gb")},
                                booked_gb=round(sum(float(h.get("gpu_gb") or 0) for h in b["holds"]
                                                    if h.get("gpu_card") == c_["id"]), 1),
                                whole=any(h.get("gpu_card") == c_["id"] and h.get("gpu_whole") for h in b["holds"]))
                           for c_ in gfx["cards"]])
    return {
        "schema": REPORT_SCHEMA, "studio_lock": __version__, "time": iso(t), "host": socket.gethostname(),
        "graphics": gfx,
        "disk": {"free_gb": round(ds["free_gb"], 1), "total_gb": round(ds["total_gb"], 1),
                 "floor_gb": round(disk_floor(cfg, ds), 1)} if ds else None,
        "machine": {"id": ident["id"], "name": ident["name"],
                    "cores": m["cores"], "memory_gb": m["memory_gb"], "keep_cores": m["keep_cores"],
                    "keep_memory_gb": m["keep_memory_gb"], "budget_cores": m["budget_cores"],
                    "budget_memory_gb": m["budget_memory_gb"]},
        "booked": {"cores": cpu, "memory_gb": round(mem, 1), "gpu": gpu},
        "live": {"cpu_percent": lv["cpu"], "free_memory_gb": lv["avail_gb"], "gpu_percent": lv["gpu"],
                 "memory_pressure": mem_state()["pressure"], "heat": live_heat()},
        "mode": mode_now(), "presence": {"state": presence(b)["state"]},   # the state only: never idle time
        "running": [job(h) for h in b["holds"]],
        "waiting": [waiting_job(i, q, sc, parts) for i, (q, sc, parts) in enumerate(order)],
        "resources": devices, "week": week(),
        "priorities": {"mode": pr["data"].get("mode", "auto"), "ignored": pr["ignored"],
                       "stuck_beside_minutes": beside},
        "offers": [o["text"] for o in offers_now(pr)] if offers else [],
        "guard": guard_status(), "service": {"running": bool(service_alive())},
        "settings": {k: setting(k, pr) for k in SETTINGS}, "observe": observing(cfg, pr),
        "observe_until": observe_until(cfg, pr), "lockdown": lockdown(), "phone": phone_summary(),
        "tickets": [dict({x: t_.get(x) for x in ("id", "state", "owner")}, job=shown_job(t_.get("job")),
                         **ai_fields(t_.get("agent_info"), t_.get("owner"))) for t_ in
                    (ticket_check(t_) for t_ in all_tickets(live_only=True)) if t_.get("state") in TICKET_LIVE],
    }


def status_text(cfg):
    s = snapshot(cfg, offers=True)
    m, bk = s["machine"], s["booked"]
    lines = ["Studio Lock %s on %s: shared %d cores and %.0f GB (kept free for you: %d cores, %.0f GB)" % (
        __version__, s["host"], m["budget_cores"], m["budget_memory_gb"], m["keep_cores"], m["keep_memory_gb"]),
        "  booked %d cores, %.0f GB, graphics %s; mode: %s" % (
            bk["cores"], bk["memory_gb"], "free" if not bk["gpu"] else "shared by memory" if all(
                j.get("gpu_gb") or j.get("gpu_shared") for j in s["running"] if j["gpu"]) else "taken",
            s["mode"]["mode"])]
    if s.get("disk"):
        lines.insert(2, "  disk here: %.1f GB free of %.0f GB; a job that would leave less than %.1f GB waits" % (
            s["disk"]["free_gb"], s["disk"]["total_gb"], s["disk"]["floor_gb"]))
    for card in (s.get("graphics") or {}).get("cards") or []:
        lines.append("  graphics card %s (%s, %.0f GB): %s, %.1f GB in use" % (
            card["id"], card["name"], card["total_gb"], "taken whole" if card["whole"] else "%.1f GB booked" %
            card["booked_gb"], card["used_gb"]))
        if card.get("apu"):
            lines.append("  graphics: %s, a built-in chip with %.0f GB set aside for graphics (Windows uses the rest);"
                         " graphics jobs book from that %.0f GB, and anything past it spills into the computer's "
                         "memory, which the memory rules count%s" % (
                             card["name"], card["total_gb"], card["total_gb"],
                             " (%.1f GB spilled now)" % card["spill_gb"] if card.get("spill_gb") is not None else ""))
    if (s.get("graphics") or {}).get("unified") and any(j["gpu"] for j in s["running"]):
        lines.append("  graphics: unified memory, so graphics jobs share the chip and the memory rules cover them")

    def gfx(j):
        if not j["gpu"]:
            return ""
        if j.get("gpu_gb"):
            return ", graphics %.1f GB on card %s" % (j["gpu_gb"], j.get("gpu_card"))
        return ", graphics (shared, unified memory)" if j.get("gpu_shared") else ", the whole graphics card%s" % (
            " %s" % j["gpu_card"] if j.get("gpu_card") else "")
    for j in s["running"]:
        lines.append("  running  %-16s %s (%s, %d core%s, %.0f GB%s)%s" % (
            j["owner"], j["job"], j["type"], j["cpu"], "" if j["cpu"] == 1 else "s", j["memory_gb"], gfx(j),
            ", %.0f min past its estimate" % j["late_minutes"] if j["late_minutes"] > 30 else ""))
        if j.get("paused"):
            lines.append("           paused (not stopped): %s. It resumes by itself." % j.get("paused_why"))
        if j.get("likely_stuck"):
            lines.append("           likely stuck: almost no processor for %d min (often an agent waiting on a "
                         "question). Studio Lock never stops it.%s" % (j["likely_stuck"]["idle_minutes"], (
                             " The next job may start beside it." if j["likely_stuck"]["start_beside"] else
                             " To let the next job start beside it after a while: `studio_lock priority "
                             "stuck-after MINUTES`.")))
    for j in s["waiting"]:
        lines.append("  waiting  #%d %-16s %s for %.0f min [%s]%s" % (
            j["position"], j["owner"], j["job"], j["minutes"], j["name"], " (overnight lane)" if j.get("lane") ==
            "overnight" else ""))
        lines.append("           priority %.1f: %s" % (j["score"], j["priority"]))
    if s.get("lockdown"):
        lines.insert(2, "  LOCKED DOWN: the glass was broken at %s; nothing new starts. To end it: `studio_lock "
                        "restore`" % s["lockdown"]["since"][11:16])
    g = s["guard"]
    if g["level"] in ("tight", "critical"):
        lines.append("  MEMORY %s: %s. New jobs wait; running ones go on.%s" % (
            g["level"].upper(), g["why"], " Growing fastest: %s's %r (+%.1f GB a minute)." % (
                g["growing"]["owner"], g["growing"]["job"], g["growing"]["gb_per_min"]) if g["growing"] else ""))
    for x in g["paused"]:
        if x.get("ask"):
            lines.append("  paused, waiting for you: %s's %r. `studio_lock guard resume %s` (or stop, or allow)" % (
                x["owner"], x["job"], x["hold"]))
    if g["mode"] != "auto":
        lines.append("  memory guard: %s" % g["mode"])
    if s["observe"]:
        lines.append("  observe-only: Studio Lock writes down what it would do by itself (audit.jsonl) and does none "
                     "of it. %s" % ("It acts by itself from %s on; nothing to do." % local_text(s["observe_until"])
                                    if s.get("observe_until") else "`studio_lock observe off` to let it act."))
    if s["priorities"]["ignored"]:
        lines.append("  NOTE: " + s["priorities"]["ignored"])
    for o in s["offers"]:
        lines.append("  idea: " + o)
    try:
        s["leaks"] = leaks()
    except Exception as e:                              # the report is extra; status never fails for it
        log_event("leaks_skipped", why="%s: %s" % (type(e).__name__, e))
        s["leaks"] = []
    for x in s["leaks"]:
        lines.append("  left running: %s %s (process %s%s): %s. Nothing is stopped by Studio Lock." % (
            x["class"], x["what"], x["pid"], ", %.1f GB" % x["memory_gb"] if x["memory_gb"] else "", x["note"]))
    for d in s["resources"]:
        state = "down: %s" % d["down"] if d["down"] else "signed out by %s" % d["held_by"]["owner"] if d["held_by"] \
            else "free"
        if device_connected(cfg["resources"].get(d["name"], {})) is False:
            state += " (not connected right now)"
        lines.append("  %-25s %s" % (d["name"], state))
    return "\n".join(lines), s


# ================================================================ Studio Lock 4: fixed numbers from the history
# `studio_lock metrics` answers the same questions every time, from the history alone: how much was run and waited,
# why jobs were told to wait, how well bookings fit what the jobs used. Nothing here is read from the person: presence
# and mode rows are never counted, and no row is kept per time of day.

METRICS_SCHEMA = 1
GUARD_KINDS = ("guard_pause", "guard_resume", "priority_pause", "guard_relief")
BUSY_CAUSES = (                                         # (cause, a pattern in the reason Studio Lock gave)
    ("device_down", r"\bis down\b"),
    ("device_taken", r"signed out by|in use without a booking"),
    ("lockdown", r"break the glass|broke the glass|locked down|lockdown"),
    ("person", r"the person at this computer"),
    ("graphics", r"graphics card"),
    ("processor", r"processor at|computer is busy"),
    ("room", r"not enough room"),
    ("memory", r"memory|commit limit"),
    ("disk", r"\bdisk\b|free space"),
    ("overnight", r"overnight|tonight"),
    ("queue", r"waiting behind|start first|your turn|ticket cap|\bline\b"),
)


def busy_cause(why):
    """One word for why a job was told to wait (see BUSY_CAUSES), from the reason Studio Lock wrote."""
    low = str(why or "").lower()
    for cause, pat in BUSY_CAUSES:
        if re.search(pat, low):
            return cause
    return "other"


def _metric_group():
    return {"jobs": 0, "claimed": 0, "waited_jobs": 0, "minutes_waited": 0.0, "longest_wait_minutes": 0.0,
            "minutes_run": 0.0, "failed_runs": 0, "stopped_runs": 0, "busy_by_cause": {}, "guard_actions": {},
            "booked_core_minutes": 0.0, "used_core_minutes": 0.0, "booked_gb_minutes": 0.0, "peak_gb_minutes": 0.0,
            "measured_jobs": 0, "sized_by_learned_cost": 0, "sized_known": 0, "missed_jobs": 0,
            "missed_minutes": 0.0, "estimated_jobs": 0, "estimate_error_minutes": 0.0, "ran_over": 0,
            "_causes": {}, "_waits": {}, "_room": set()}


METRIC_GROUPINGS = ("owner", "project", "agent", "model", "effort", "agent_model")
AGENT_GROUPINGS = ("agent", "model", "effort", "agent_model")


def agent_group(r, by):
    """A row's agent group: the agent, its model, its effort level, or all three ("claude / opus / high"). Rows
    that don't say are "unknown", so the comparison still adds up to everything."""
    if by == "agent_model":
        return " / ".join(agent_value(r.get(k)) or "unknown" for k in ("agent", "model", "effort"))
    return agent_value(r.get(by)) or "unknown"


TURN_CAUSES = ("queue", "overnight")      # only a wait for a turn can be a missed chance; a shortage never is


def _measured(r, k):
    """A measurement from a released row, also where a sleep or a memory emergency moved it aside."""
    v = _num(r.get(k))
    if v is None:
        for where in ("measured_across_sleep", "measured_disturbed"):
            m = r.get(where)
            if isinstance(m, dict) and _num(m.get(k)) is not None:
                return _num(m.get(k))
    return v


def metrics_compute(rows, by="owner"):
    """{"combined": {...}, "groups": {name: {...}}} from history rows. Every group has the same fields. A job's
    wait is told apart by its wait_id (its ticket, or its place in the line) when the row has one, else by who and
    what, so two waits of one job are two waits."""
    groups, every = {}, _metric_group()

    def key(r):
        if by in AGENT_GROUPINGS:
            return agent_group(r, by) if r.get("owner") else "?"
        return str((r.get("project") if by == "project" and r.get("project") else r.get("owner")) or "?")[:60]

    def each(r):
        k = key(r)
        return (groups.setdefault(k, _metric_group()), every) if k != "?" else ()      # no owner: counted nowhere

    def wid(r):
        return r.get("wait_id") or (r.get("owner"), r.get("job"))
    for r in rows:
        kind, held = r.get("kind"), _num(r.get("held_minutes"))
        if kind == "claimed":
            w = max(0.0, _num(r.get("waited_minutes")) or 0.0)
            for g in each(r):
                g["claimed"] += 1
                g["waited_jobs"] += 1 if w > 0 else 0
                g["minutes_waited"] += w
                g["longest_wait_minutes"] = max(g["longest_wait_minutes"], w)
                if r.get("cost_source"):
                    g["sized_known"] += 1
                    g["sized_by_learned_cost"] += 1 if r["cost_source"] == "measured" else 0
                g["_waits"][wid(r)] = g["_waits"].get(wid(r), 0.0) + w
        elif kind == "released":
            cpu, mem = _num(r.get("cpu")) or 0.0, _num(r.get("mem_gb")) or 0.0
            avg, peak = _measured(r, "avg_cores"), _measured(r, "peak_mem_gb")
            off = _num(r.get("off_by_minutes"))
            for g in each(r):
                g["jobs"] += 1
                g["minutes_run"] += held or 0.0
                if off is not None:
                    g["estimated_jobs"] += 1
                    g["estimate_error_minutes"] += abs(off)
                    g["ran_over"] += 1 if off > 0 else 0
                g["failed_runs"] += 1 if r.get("outcome") == "failed" else 0
                g["stopped_runs"] += 1 if r.get("outcome") == "stopped" else 0
                if held and avg is not None and peak is not None:
                    g["measured_jobs"] += 1
                if held and avg is not None and cpu > 0:       # booked nothing: nothing to compare it with
                    g["booked_core_minutes"] += cpu * held
                    g["used_core_minutes"] += min(avg, cpu) * held
                if held and peak is not None and mem > 0:
                    g["booked_gb_minutes"] += mem * held
                    g["peak_gb_minutes"] += min(peak, mem) * held
        elif kind == "busy":
            cause = busy_cause(r.get("why"))
            ask, free, commit = _num(r.get("ask_mb")), _num(r.get("avail_mb")), _num(r.get("commit_free_mb"))
            cores, ask_c, gpu = _num(r.get("cores_free")), _num(r.get("ask_cores")), _num(r.get("gpu_free"))
            room = (ask is not None and free is not None and free >= ask and (commit is None or commit >= ask)
                    and cores is not None and ask_c is not None and cores >= ask_c
                    and (not r.get("ask_gpu") or (gpu is not None and gpu >= 50)))
            for g in each(r):
                g["_causes"].setdefault(wid(r), set()).add(cause)   # a job retried ten times counts once per cause
                if room and cause in TURN_CAUSES:
                    g["_room"].add(wid(r))
        elif kind in GUARD_KINDS and not (kind == "guard_relief" and r.get("done") is False):
            for g in (each(r) if r.get("owner") else (every,)):
                g["guard_actions"][kind] = g["guard_actions"].get(kind, 0) + 1
    for g in list(groups.values()) + [every]:
        for jk, causes in g.pop("_causes").items():
            for c in causes:
                g["busy_by_cause"][c] = g["busy_by_cause"].get(c, 0) + 1
        for jk in g.pop("_room"):                           # told to wait while the room to start was there
            g["missed_jobs"] += 1
            g["missed_minutes"] += g["_waits"].get(jk, 0.0)
        g.pop("_waits")
    return {"combined": every, "groups": groups}


def _metric_row(name, g, scope):
    run, used = g["minutes_run"], g["measured_jobs"]
    ratio = lambda a, b: round(a / b, 2) if b else None             # noqa: E731
    return {"schema": METRICS_SCHEMA, "scope": scope, "name": name, "jobs": g["jobs"], "claimed": g["claimed"],
            "waited_jobs": g["waited_jobs"], "minutes_waited": round(g["minutes_waited"], 1),
            "minutes_run": round(run, 1), "waiting_per_running_minute": ratio(g["minutes_waited"], run),
            "failed_runs": g["failed_runs"], "stopped_runs": g["stopped_runs"],
            "busy_by_cause": dict(sorted(g["busy_by_cause"].items())),
            "measured_jobs": used, "booked_core_minutes": round(g["booked_core_minutes"], 1),
            "used_core_minutes": round(g["used_core_minutes"], 1),
            "cores_used_of_booked": ratio(g["used_core_minutes"], g["booked_core_minutes"]),
            "booked_gb_minutes": round(g["booked_gb_minutes"], 1),
            "peak_gb_minutes": round(g["peak_gb_minutes"], 1),
            "memory_used_of_booked": ratio(g["peak_gb_minutes"], g["booked_gb_minutes"]),
            "share_sized_by_learned_cost": ratio(g["sized_by_learned_cost"], g["sized_known"]),
            "longest_wait_minutes": round(g["longest_wait_minutes"], 1),
            "guard_actions": dict(sorted(g["guard_actions"].items())),
            "failure_rate": ratio(g["failed_runs"], g["jobs"]),
            "mean_estimate_error_minutes": ratio(g["estimate_error_minutes"], g["estimated_jobs"]),
            "ran_over_estimate": g["ran_over"],
            "missed_opportunities": {"jobs": g["missed_jobs"], "minutes": round(g["missed_minutes"], 1),
                                     "meaning": "jobs told to wait only for a turn (the line or the overnight lane) while free memory, cores and graphics all covered what they asked for"}}


def metrics(days=30, as_json=False, by="owner", rows=None):
    rows = read_history(days=days) if rows is None else rows
    m = metrics_compute(rows, by)
    table = [_metric_row("all", m["combined"], "combined")] + [
        _metric_row(n, g, by) for n, g in sorted(m["groups"].items(), key=lambda kv: -kv[1]["minutes_run"])]
    if as_json:
        print(json.dumps({"schema": METRICS_SCHEMA, "studio_lock": __version__, "days": days, "by": by,
                          "rows": table}, indent=1))
        return 0
    print("Studio Lock metrics, last %d days, by %s (%s)" % (days, by, history_path()))
    pct = lambda v: "n/a" if v is None else "%d%%" % round(100 * v)   # noqa: E731
    for t in table:
        print("%s" % ("combined" if t["scope"] == "combined" else "%s %s" % (by, t["name"])))
        print("  jobs %d (%d failed, %d stopped), %.0f min run; %d of %d waited, %.0f min in all, longest %.0f min, "
              "%s min waiting per min running" % (
                  t["jobs"], t["failed_runs"], t["stopped_runs"], t["minutes_run"], t["waited_jobs"], t["claimed"],
                  t["minutes_waited"], t["longest_wait_minutes"], "n/a" if t["waiting_per_running_minute"] is None
                  else t["waiting_per_running_minute"]))
        print("  told to wait by: %s" % (", ".join("%s %d" % kv for kv in t["busy_by_cause"].items()) or "nothing"))
        print("  booked vs used (%d measured jobs): cores used %s of booked, memory peak %s of booked; sized by "
              "learned cost: %s" % (t["measured_jobs"], pct(t["cores_used_of_booked"]),
                                    pct(t["memory_used_of_booked"]), pct(t["share_sized_by_learned_cost"])))
        if t["mean_estimate_error_minutes"] is not None:
            print("  estimates off by %.1f min on average, %d ran over; %s of runs failed" % (
                t["mean_estimate_error_minutes"], t["ran_over_estimate"], pct(t["failure_rate"])))
        mo = t["missed_opportunities"]
        print("  guard actions: %s; held back for a turn although there was room: %d job%s, %.0f min" % (
            ", ".join("%s %d" % kv for kv in t["guard_actions"].items()) or "none", mo["jobs"],
            "" if mo["jobs"] == 1 else "s", mo["minutes"]))
    return 0


_SEG = r"[^\\/\"']+?(?=[\\/\"']|$)"          # one folder name, spaces allowed, up to a separator or the end
HOME_PATH = re.compile(r"(?:\\\\[^\\/\s]+[\\/]+(?:Users|home|homes|profiles)[\\/]+|[A-Za-z]:[\\/]+Users[\\/]+|"
                       r"/mnt/[a-z]/Users/+|/Users/+|/home/+)" + _SEG, re.I)


def scrub_home(text):
    """A name with the person's home folder written as ~ (also with spaces, WSL and network homes) and every part
    of their account name as <user>."""
    if text is None:
        return None
    text = HOME_PATH.sub("~", str(text))
    try:
        import getpass
        parts = [w for w in re.split(r"[^0-9A-Za-z]+", getpass.getuser()) if len(w) >= 3]
    except Exception:
        parts = []
    for w in sorted(parts, key=len, reverse=True):
        text = re.sub(r"(?<![A-Za-z0-9])%s(?![A-Za-z0-9])" % re.escape(w), "<user>", text, flags=re.I)
    return text


def export_month(month, out=None):
    """A redacted file of one month: the numbers above (combined and per owner) and one line per finished job
    with its owner and its job name (secrets redacted). No times: nothing in it is a timeline of the person."""
    if not re.fullmatch(r"\d{4}-(0[1-9]|1[0-2])", month or ""):
        sys.exit("studio_lock: --month takes YYYY-MM, for example 2026-12")
    rows = [r for r in read_history(tail_bytes=64_000_000) if str(r.get("time") or "").startswith(month)]
    m = metrics_compute(rows, "owner")
    jobs = [{"owner": scrub_home(str(r.get("owner") or "?")[:60]), "project": scrub_home(r.get("project")),
             "job": scrub_home(redact(r.get("job"), names=True))[:80],
             "type": r.get("type"), "resources": [str(x)[:60] for x in (r.get("resources") or [])][:10],
             "minutes_run": _num(r.get("held_minutes")), "outcome": r.get("outcome"), "cpu": _num(r.get("cpu")),
             "memory_gb": _num(r.get("mem_gb")), "peak_cores": _measured(r, "peak_cores"),
             "peak_memory_gb": _measured(r, "peak_mem_gb"), "expected_minutes": _num(r.get("expected_minutes")),
             "off_by_minutes": _num(r.get("off_by_minutes")),
             **{k: agent_value(r.get(k)) for k in ("agent", "agent_version", "model", "effort")}}
            for r in rows if r.get("kind") == "released" and r.get("owner")]
    doc = {"schema": METRICS_SCHEMA, "kind": "studio-lock-export", "month": month, "studio_lock": __version__,
           "combined": _metric_row("all", m["combined"], "combined"),
           "owners": [_metric_row(scrub_home(n), g, "owner") for n, g in sorted(m["groups"].items())], "jobs": jobs}
    for by, name in (("project", "projects"), ("agent", "agents"), ("model", "models"), ("effort", "efforts"),
                     ("agent_model", "agent_models")):      # the same numbers per project and per agent, to compare
        doc[name] = [_metric_row(scrub_home(n) if by == "project" else n if by == "agent_model" else
                                 agent_value(n) or "unknown", g, by)
                     for n, g in sorted(metrics_compute(rows, by)["groups"].items())]
    dest = out or path(os.path.join("exports", "studio-lock-%s.json" % month))
    write_json(dest, doc, readable=True)
    print("studio_lock: wrote %s (%d jobs, owners and job names kept; no times, no secrets, nothing about the person)"
          % (dest, len(jobs)))
    return 0


def history(days, by="agent_model"):
    rows = read_history(days=days)                      # read once: the history file can be large
    w = _week(days, rows)
    print("Studio Lock history, last %d days (%s)" % (days, history_path()))
    print("  %-24s %5s %7s %8s %6s %6s %6s" % ("owner", "jobs", "hours", "waited", "long", "failed", "stuck"))
    for o, a in sorted(w["owners"].items(), key=lambda kv: -kv[1]["hours"]):
        print("  %-24s %5d %7.1f %7.0fm %6d %6d %6d" % (o[:24], a["jobs"], a["hours"], a["waited_minutes"],
                                                        a["ran_long"], a["failed"], a["stuck"]))
    cats = {}
    for r in rows:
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
    groups = metrics_compute(rows, by)["groups"]
    if any(k != "unknown" and not k.startswith("unknown / unknown / unknown") for k in groups):
        title = {"agent_model": "agent / model / effort"}.get(by, by)
        print("  %-36s %5s %7s %8s %7s %9s" % (title[:36], "jobs", "hours", "waited", "failed", "est. off"))
        for k, g in sorted(groups.items(), key=lambda kv: -kv[1]["minutes_run"]):
            print("  %-36s %5d %7.1f %7.0fm %6s %8s" % (
                k[:36], g["jobs"], g["minutes_run"] / 60, g["minutes_waited"],
                "%d%%" % round(100.0 * g["failed_runs"] / g["jobs"]) if g["jobs"] else "n/a",
                "%.1fm" % (g["estimate_error_minutes"] / g["estimated_jobs"]) if g["estimated_jobs"] else "n/a"))
    print("  something was down for %d minutes" % w["down_minutes"])
    return 0


# ---------------------------------------------------------------- the dashboard: a live page on this computer only

def shown_job(job):
    """A job's name as the report and the page show it: anything that looks like a secret becomes ***."""
    return redact(job, names=True) if isinstance(job, str) else job


WHY_WORDS = {"presence": "it waits while you are at the computer, so more is kept for you"}   # a code the logs keep
DASH_VIEWS = ("now", "queue", "why", "cleanup")
DASH_CARDS = ("bench", "running", "waiting", "devices", "week")
DASH_DEFAULT = {"views": list(DASH_VIEWS), "cards": list(DASH_CARDS), "density": "roomy", "theme": "system"}
DASH_FLOOR = {"views": ["now"], "cards": ["running", "waiting"]}
DASH_CHOICES = {"density": ("roomy", "compact"), "theme": ("system", "light", "dark")}
WHY_KINDS = ("reorder", "busy", "claimed", "released", "guard_pause", "priority_pause", "cleanup", "mode", "break_glass",
             "restore", "down", "up", "ticket_canceled")
WHY_FIELDS = ("time", "kind", "owner", "job", "outcome", "mode", "by", "resource", "held_minutes", "waited_minutes",
              "program", "stopped")


HANDLE_RE = re.compile(r"^(q[0-9a-f]{6}|t[0-9a-f]{8})$")     # handle(): a ticket's id, or q and 6 hex letters


def dashboard_reorder(keys, moved=None):
    """The person dropped a waiting job somewhere new on the Queue view (their confirmed session only). `keys` is the
    line in its new order, by the names in [brackets]; `moved` names the job they moved, when the page knows it. In
    My order the drop sets the order; in Auto it is a nudge, kept like `priority nudge`: moved up, it goes before the
    job now after it; moved down, the job now before it goes first (Studio Lock learns from it and, after a few the
    same way, offers a rule). Only the order changes: never a level, a running job or the mode. Saved in the signed
    priorities file, under its lock."""
    try:
        b = load_board()
        with priorities_lock():
            return _dashboard_reorder(b, keys, moved)
    except BoardError as e:
        return 503, {"error": str(e)}


def _dashboard_reorder(b, keys, moved):
    pr = load_priorities()
    line = [handle(q) for q, _, _ in ranked(b["queue"], pr, planner_knowledge(), week_hours() if b["queue"] else {})]
    found = {handle(q): q for q in b["queue"]}
    if set(keys) - set(line):
        return 409, {"error": "the line changed; look again", "line": line}
    was = [k for k in line if k in keys]
    if was == keys:
        return 200, {"done": "nothing moved", "line": line}
    d = json.loads(json.dumps(pr["data"]))
    if moved is None:                                   # the one job whose move explains the new order, if any
        moved = next((k for k in keys if was.index(k) != keys.index(k) and
                      [y for y in was if y != k] == [y for y in keys if y != k]), None)
    up = None
    if moved is not None:                               # judged by its new neighbors, so a line that shifted a little
        i = keys.index(moved)                           # since the page last looked still reads the same
        if i + 1 < len(keys) and was.index(keys[i + 1]) < was.index(moved):
            up = True
        elif i > 0 and was.index(keys[i - 1]) > was.index(moved):
            up = False
    if d.get("mode", "auto") == "auto":
        if up is None:
            return 400, {"error": "move one job at a time", "line": line}
        first, then = (moved, keys[i + 1]) if up else (keys[i - 1], moved)
        qa, qb = found[first], found[then]
        feat = lambda q: [str(q.get("owner")), q.get("type") or "other", hour_bucket()]
        d["nudges"] = (d.get("nudges") or [])[-199:] + [{"time": iso(), "a": feat(qa), "b": feat(qb)}]
        d["pins"] = [p for p in d.get("pins") or [] if (minutes_since(p.get("time")) or 1e9) < PIN_HOURS * 60][
            -49:] + [{"time": iso(), "a": first, "b": then}]
        what = "%s %r goes before %s %r (a nudge from the dashboard; Studio Lock learns from it)" % (
            qa.get("owner"), redact(qa.get("job")), qb.get("owner"), redact(qb.get("job")))
        done = "A nudge: Studio Lock moves it %s and learns from it. Jobs that waited over %d min keep their place." % (
            "up" if up else "down", FAIR_AFTER_MINUTES)
    else:
        d["order"] = {"time": iso(), "keys": list(keys)}
        what = "the line becomes %s (dragged on the dashboard)" % ", ".join(keys)
        done = "Your order is set. High and Urgent jobs, and jobs that waited over %d min, still go first." % (
            FAIR_AFTER_MINUTES)
    try:
        save_priorities(d)
    except OSError as e:
        return 507, {"error": disk_full_text() if disk_full(e) else str(e)}
    for k in [moved] if up is not None else [k for k in keys if was.index(k) != keys.index(k)]:
        log_event("reorder", owner=found[k].get("owner"), job=found[k].get("job"), why="moved %s by you" % (
            "up" if (up if k == moved else keys.index(k) < was.index(k)) else "down"))
    log_event("priority", action="reorder", what=what)
    audit("setting", "priority: %s" % what, by="the person, on the dashboard")
    return 200, {"done": done}


def dashboard_settings_check(d):
    """The person's dashboard choices in their one small shape, or None: which views and cards show and in what
    order, compact or roomy, light, dark or the system's. Nothing else is ever kept."""
    if not isinstance(d, dict) or set(d) - set(DASH_DEFAULT):
        return None
    out = json.loads(json.dumps(DASH_DEFAULT))
    for k, known in (("views", DASH_VIEWS), ("cards", DASH_CARDS)):
        v = d.get(k, out[k])
        if not isinstance(v, list) or len(v) > len(known) or len(set(map(str, v))) != len(v) or \
                not all(isinstance(x, str) and x in known for x in v):
            return None
        out[k] = list(v)
    for k, known in DASH_CHOICES.items():
        if d.get(k, out[k]) not in known:
            return None
        out[k] = d.get(k, out[k])
    if not set(DASH_FLOOR["views"]) <= set(out["views"]) or not set(DASH_FLOOR["cards"]) <= set(out["cards"]):
        return None                                     # what runs and who waits can never be hidden
    return out


def dashboard_settings():
    """Kept per computer, in a private file in Studio Lock's home (never synced anywhere)."""
    return dashboard_settings_check(_read_json(path("dashboard-settings.json"), None)) or \
        json.loads(json.dumps(DASH_DEFAULT))


def dashboard_why(limit=40):
    """The latest decisions from the history, newest first, in a few plain fields. A waiting job's reason shows
    only when it changed in words, the way tickets keep theirs."""
    out, last = [], {}
    for r in read_history(days=3, tail_bytes=600_000):
        if r.get("kind") not in WHY_KINDS:
            continue
        why = r.get("explanation") or r.get("why") or r.get("timing_why")
        if r["kind"] == "busy":
            key = (r.get("owner"), r.get("job"))
            if not reason_changed(last.get(key), why):
                continue
            last[key] = why
        row = {k: r.get(k) for k in WHY_FIELDS if r.get(k) is not None}
        if r.get("owner"):
            row["ai"] = ai_fields(r, r.get("owner"))["ai"]
        if "job" in row:
            row["job"] = shown_job(row["job"])
        if why:
            why = redact(neutral(str(why)), names=True)
            row["why"] = WHY_WORDS.get(why, why)
        out.append(row)
    return out[-limit:][::-1]


_DISK_SEEN = {}


_DISK_LOCK = threading.Lock()


def dashboard_cleanup(disk=False):
    """The leftovers report, and on request the reclaimable disk space: read only, nothing is stopped or deleted. The
    dashboard itself (and anything it started) is never listed."""
    out = {"leaks": [], "disk": None}
    try:
        t = proc_table()
        mine = subtree(t, os.getpid()) if t else {os.getpid()}
        out["leaks"] = [x for x in leaks(t) if x["pid"] not in mine]
    except Exception as e:                              # the report is extra; the page never fails for it
        log_event("leaks_skipped", why="%s: %s" % (type(e).__name__, e))
    if disk:
        with _DISK_LOCK:                                # one scan at a time; the others wait and reuse it
            got = _DISK_SEEN.get("report")
            if not got or time.time() - got[0] > 300:   # a scan takes seconds: reused for five minutes
                try:
                    got = (time.time(), disk_items())
                except Exception as e:
                    log_event("disk_skipped", why="%s: %s" % (type(e).__name__, e))
                    got = (time.time(), {"items": [], "free_gb": None})
                _DISK_SEEN["report"] = got
            out["disk"] = got[1]
    return out


def dashboard_command():
    """(How the person starts this file, a note) for the commands the page shows. The path is quoted (in double
    quotes on Windows, for cmd and PowerShell alike); a path that can't be shown safely becomes the bare file name,
    with the note to run it from Studio Lock's folder."""
    py = os.path.basename(sys.executable or "python")
    py = re.sub(r"(?i)\.exe$", "", py)
    py = py if re.match(r"^[\w.-]+$", py) else "python"
    here, name = os.path.dirname(SCRIPT_FILE), os.path.basename(SCRIPT_FILE)
    if os.path.abspath(os.getcwd()) == here:
        return "%s %s" % (py, name), ""
    q = shell_arg(SCRIPT_FILE)
    if q and IS_WIN:
        q = '"%s"' % q[1:-1]                            # the safe characters only, so double quotes hold it too
    return ("%s %s" % (py, q), "") if q else ("%s %s" % (py, name), "Run it from the Studio Lock folder.")


def dashboard_server(cfg_path, port, token, person, phone=None, sessions=None, touch=None):
    """The page's server on 127.0.0.1 (not started). `person` is {"on": bool}, which lets every page of this server
    reorder the line; Studio Lock itself always passes False (a key reaches any program that can read it). Each page
    load is its own session (a secret held only in that page's memory), and a
    session may reorder only once the person typed that session's check code into the console of the reorder launch
    that started this page (DashSessions; nothing over HTTP can start or answer that proof). `phone`: the dashboard's Phone link (DashPhone; the
    running dashboard's, for its port), or None for a page without it. `touch`: called with the session on every
    request that carries the page's key (the idle clock of a background page)."""
    import hmac
    import http.server
    import socketserver
    import urllib.parse
    page = DASHBOARD_HTML.replace("__TOKEN__", token).replace("__VERSION__", __version__).replace(
        "__COMMAND__", json.dumps(dashboard_command()[0]).replace("<", "\\u003c")).replace(
        "__WHERE__", json.dumps(dashboard_command()[1]))
    origin_ok = {"http://127.0.0.1:%d" % port, "http://localhost:%d" % port}
    phone = phone or _DASH_PHONE.get(port)
    sessions = sessions if sessions is not None else DashSessions()

    def keyed(headers):
        ok = hmac.compare_digest(str(headers.get("x-studio-token") or "").encode("utf-8"), token.encode("utf-8"))
        if ok and touch:
            touch(headers.get("x-studio-session"))
        return ok

    def may_reorder(headers):
        return bool(person["on"]) or sessions.granted(headers.get("x-studio-session"))

    class Handler(http.server.BaseHTTPRequestHandler):
        timeout = 15                                    # a client that stops sending is let go

        def log_message(self, *a):
            pass

        def drain(self):
            """A refused POST's small body is read before the answer: closing a connection with unread data resets
            it (on Windows the page then loses the answer, "connection aborted")."""
            if self.command != "POST" or getattr(self, "body_read", False):
                return
            self.body_read = True
            try:
                n = int(self.headers.get("content-length") or 0)
            except ValueError:
                return
            if 0 < n <= 4096 and not self.headers.get("transfer-encoding"):
                try:
                    self.rfile.read(n)
                except OSError:
                    pass

        def send(self, code, body, kind="application/json; charset=utf-8"):
            self.drain()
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
            route, _, query = self.path.partition("?")
            if route in ("/", "/index.html"):           # the key is in the address Studio Lock printed
                got = urllib.parse.parse_qs(query).get("t", [""])[0]
                if not hmac.compare_digest(got.encode("utf-8"), token.encode("utf-8")):
                    return self.send(403, "Open the address `studio_lock dashboard` printed: it includes the page's "
                                          "key.", "text/plain; charset=utf-8")
                sid, check = sessions.new()
                if sid is None and sessions.checks:     # a reorder page: one load only
                    return self.send(409, DashSessions.STOP_TEXT.get(sessions.stopped) or (
                        "This page was opened for one browser tab only. Start Studio Lock reorder again."),
                        "text/plain; charset=utf-8")
                if sid is None:                         # page loads are limited per minute
                    return self.send(429, "Too many page loads; wait a minute.", "text/plain; charset=utf-8")
                return self.send(200, page.replace("__SETTINGS__", json.dumps(dashboard_settings())).replace(
                    "__SESSION__", sid).replace("__CHECK__", check or ""), "text/html; charset=utf-8")
            if not keyed(self.headers):
                return self.send(403, '{"error":"send the x-studio-token header (the key in the printed address)"}')
            if route == "/api/alive":                   # the page's keep-alive while its tab is in the background
                return self.send(200, json.dumps({"ok": True, "pid": os.getpid(), "grant": sessions.any_grant()}))
            if route == "/api/status":
                try:
                    return self.send(200, json.dumps(dict(snapshot(load_config(cfg_path)), dashboard={
                        "reorder": may_reorder(self.headers), "terminal": bool(person["on"])})))
                except BoardError as e:
                    return self.send(503, json.dumps({"error": str(e)}))
            if route == "/api/history":
                return self.send(200, json.dumps(week(14)))
            if route == "/api/why":
                return self.send(200, json.dumps({"decisions": dashboard_why()}))
            if route == "/api/cleanup":                 # read only: nothing here stops or deletes anything
                return self.send(200, json.dumps(dashboard_cleanup(
                    disk=urllib.parse.parse_qs(query).get("disk", [""])[0] == "1")))
            if route == "/api/settings":
                return self.send(200, json.dumps(dashboard_settings()))
            if route == "/api/phone" and phone is not None:
                return self.send(200, json.dumps(phone.view(self.headers.get("x-studio-pairing"))))
            return self.send(404, '{"error":"not found"}')

        def do_POST(self):
            if not self.host_ok() or self.headers.get("origin") not in origin_ok:
                return self.send(403, '{"error":"only this page can change the mode"}')
            if self.path not in ("/api/mode", "/api/settings", "/api/order", "/api/phone/pair",
                                 "/api/phone/forget") or not keyed(self.headers):
                return self.send(403, '{"error":"refused"}')
            if self.path in ("/api/settings", "/api/order") and not may_reorder(self.headers):  # the order and the
                #                                         page's choices: the person's (Phone link asks itself)
                return self.send(403, '{"error":"person","how":"open Studio Lock reorder (or run dashboard --open '
                                      '--reorder in your own terminal)"}')
            if self.headers.get("transfer-encoding"):   # one plain body with its length, nothing else
                return self.send(400, '{"error":"send a content-length"}')
            try:
                n = int(self.headers.get("content-length") or 0)
            except ValueError:
                n = -1
            if not 0 < n <= (4096 if self.path == "/api/order" else 2048):
                return self.send(413 if n > 0 else 400, '{"error":"%s"}' % ("too big" if n > 0 else "empty"))
            try:
                self.body_read = True
                body = json.loads(self.rfile.read(n))
            except ValueError:
                return self.send(400, '{"error":"not JSON"}')
            if self.path.startswith("/api/phone/"):
                if phone is None:
                    return self.send(404, '{"error":"not found"}')
                if self.path == "/api/phone/pair":      # only asks: the yes is typed at this dashboard's terminal
                    return self.send(200, json.dumps(phone.ask()))
                gone = body.get("device") if isinstance(body, dict) else None   # "Not my phone? Forget it":
                if not (isinstance(gone, str) and PHONE_ID_RE.match(gone)):      # asks for less, so the page may
                    return self.send(400, '{"error":"device is a paired phone\'s id"}')
                found = phone.forget(gone)
                return self.send(200 if found else 404, json.dumps({"forgot": bool(found)}))
            if self.path == "/api/settings":            # the page's look only: views, cards, size, light or dark
                got = dashboard_settings_check(body)
                if got is None:
                    return self.send(400, '{"error":"views, cards, density and theme only, from the known choices"}')
                try:
                    write_json(path("dashboard-settings.json"), got)
                except OSError as e:
                    return self.send(507, json.dumps({"error": disk_full_text() if disk_full(e) else str(e)}))
                return self.send(200, json.dumps(got))
            if self.path == "/api/order":               # the waiting jobs' names in their new order, nothing else
                ok_ = isinstance(body, dict) and set(body) <= {"keys", "moved"} and "keys" in body
                keys, moved = (body.get("keys"), body.get("moved")) if ok_ else (None, None)
                if not isinstance(keys, list) or not 0 < len(keys) <= 200 or \
                        not all(isinstance(k, str) and HANDLE_RE.match(k) for k in keys) or \
                        len(set(keys)) != len(keys) or (moved is not None and moved not in keys):
                    return self.send(400, '{"error":"keys: the waiting jobs\' names, in the new order (at most 200)"}')
                code, got = dashboard_reorder(keys, moved)
                return self.send(code, json.dumps(got))
            mode = body.get("mode") if isinstance(body, dict) else None
            if mode not in ("normal", "using", "paused"):
                return self.send(400, '{"error":"mode is normal, using or paused"}')
            if lockdown() and mode != "paused":
                return self.send(409, '{"error":"the glass is broken: run studio_lock restore in a terminal"}')
            if mode_loosens(mode):                      # an agent can start this page and read its key, so the
                return self.send(403, json.dumps({      # page may only ask for less, like any agent may
                    "error": "loosen", "how": "studio_lock mode %s" % mode}))
            set_mode(mode, by="dashboard")
            return self.send(200, json.dumps(mode_now()))

    class Server(http.server.ThreadingHTTPServer):
        allow_reuse_address = not IS_WIN                # Windows: no other program may bind the page's port too

        def server_bind(self):                          # skips the name lookup that takes ~30 s on some Macs
            if IS_WIN and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                self.socket.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            socketserver.TCPServer.server_bind(self)
            self.server_name, self.server_port = "127.0.0.1", port

    return Server(("127.0.0.1", port), Handler)


DASH_HANDOVER_SECONDS = 60


def dashboard(cfg_path, port, open_browser):
    """`dashboard --foreground`: the page in this terminal until Ctrl+C, as before version 4's background page. It never
    lets anyone reorder the line (its key reaches every program that can read it): reordering is only through the
    reorder console (dashboard_reorder_launch). Pair a phone still asks at this terminal."""
    token = _dashboard_key_kept() or secrets.token_urlsafe(24)  # kept across a restart
    person = {"on": False}
    phone = _DASH_PHONE[port] = DashPhone(cfg_path).start()   # opens nothing while Phone link is off

    def serve():
        s = dashboard_server(cfg_path, port, token, person)
        threading.Thread(target=s.serve_forever, daemon=True).start()
        return s                                        # its key stays in this terminal, never in a file
    server = serve()
    url = "http://127.0.0.1:%d/?t=%s" % (port, token)
    print("Studio Lock dashboard: %s  (only this computer can open it, and only with this key; Ctrl+C stops it)" % url)
    sys.stdout.flush()
    if open_browser:
        import webbrowser
        webbrowser.open(url)
    try:
        while True:
            time.sleep(1)
            try:
                changed = script_changed()
            except Exception:                           # Studio Lock trouble never stops the page
                changed = False
            if changed:                                 # the open page keeps working: same address, same token
                server.shutdown()
                server.server_close()
                slot = _DASH_KEY_SLOT[0] if _DASH_KEY_SLOT else str(os.getpid())
                keep = path("dashboard.key.%s" % slot)          # in a private file, never the environment
                write_json(keep, {"key": token})        # (other programs can read an environment)
                phone.close()                           # a pairing's QR code lives only in this process
                restart(drop=("--open",), STUDIO_LOCK_DASHBOARD_KEY_FROM=slot)
                _remove_quiet(keep)
                server = serve()                        # the restart failed: carry on with the code already loaded
    except KeyboardInterrupt:
        pass
    finally:
        _DASH_PHONE.pop(port, None)
        phone.stop()                                    # a pairing this page opened ends with the page
    return 0


# ---------------------------------------------------------------- the dashboard without a window to keep open
# `dashboard` (an agent's, or a dashboard on the person's own screen asking for data) returns at once: it reuses a
# background page that answers (only after checking the recorded process is Studio Lock's own page and says so with
# the page's key), or asks the running service to open one, or starts a small page process (no window, output to
# dashboard.log). `dashboard --open` is a launch (the "Studio Lock" shortcut, or a command the person types): it never
# follows dashboard-page.json; it starts a fresh page of its own and opens it in the browser with only the page's key.
#
# Reordering stays the person's alone. "Studio Lock reorder" (or `dashboard --open --reorder` typed in the person's own
# terminal) refuses inside an agent or without a real terminal, then serves the page itself, in that same console
# process (no other process, no pipe), and opens the browser with only the page's key. The very first page load gets
# two words, shown only in that page; any other load before the answer stops everything. The person types the two
# words into the console; that one answer grants that one session, and anything else closes the page and revokes
# everything. The page lives while the console stays open (or until 30 minutes unused). The port opens when someone
# (the person or an agent) asks for the dashboard, only on 127.0.0.1, and closes after DASH_IDLE_SECONDS unused.

DASH_IDLE_SECONDS = 30 * 60
DASH_PAGE = "dashboard-page.json"           # private: a background page agents may reuse (never a launch's)
DASH_LAUNCH = "dashboard-launch.json"       # private: the pages launches opened, closed by a later launch
DASH_WANT = "dashboard-want.json"           # the service is asked to open the page (holds no secret)
DASH_LOG = "dashboard.log"
DASH_LOG_MAX = 1 << 20
DASH_SESSIONS_MAX = 64
DASH_SESSIONS_PER_MINUTE = 30
DASH_TYPE_SECONDS = 300
SYSTEM_PATH = ("/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin")
KEY_RE = re.compile(r"^[A-Za-z0-9_-]{20,64}$")
CHECK_WORDS = ("acorn", "badge", "cabin", "daisy", "eagle", "fern", "garnet", "hazel", "iris", "jade", "koala", "lemon",
               "maple", "nutmeg", "olive", "pebble", "quill", "raven", "sage", "tulip", "umbra", "velvet", "walnut",
               "yarrow", "zinnia", "anchor", "bramble", "cobalt", "dune", "ember", "flint", "glacier")


def dash_idle_seconds():
    """DASH_IDLE_SECONDS; a test in a throwaway home may make it shorter (STUDIO_LOCK_DASH_IDLE)."""
    v = os.environ.get("STUDIO_LOCK_DASH_IDLE")
    if v and os.environ.get("STUDIO_LOCK_TESTING") == "1" and _throwaway_home():
        try:
            return max(1.0, float(v))
        except ValueError:
            pass
    return DASH_IDLE_SECONDS


def _throwaway_home():
    """A home inside the system's temporary folder (a test's): nothing is started from it on its own."""
    import tempfile
    tmp = os.path.normcase(os.path.realpath(tempfile.gettempdir())).rstrip(os.sep) + os.sep
    return os.path.normcase(os.path.realpath(home_dir())).startswith(tmp)


def detached_env():
    """The environment of a background Studio Lock process, built here and not inherited: the system's own folders
    in PATH, the user's own home, Studio Lock's real home, and nothing of the caller's (no PYTHON* variables, no
    other STUDIO_LOCK_* settings, no display, no tokens, no agent markers). Only a test in a throwaway home passes on
    its two test switches and its temporary folder."""
    env = {}
    if IS_WIN:
        root = os.environ.get("SYSTEMROOT") or os.environ.get("WINDIR") or "C:\\Windows"
        for k in ("SYSTEMDRIVE", "USERPROFILE", "APPDATA", "LOCALAPPDATA", "HOMEDRIVE", "HOMEPATH", "USERNAME",
                  "USERDOMAIN", "COMPUTERNAME", "PROGRAMDATA", "PROGRAMFILES", "NUMBER_OF_PROCESSORS",
                  "PROCESSOR_ARCHITECTURE", "OS", "TEMP", "TMP"):
            if os.environ.get(k):
                env[k] = os.environ[k]
        sys32 = os.path.join(root, "System32")
        env.update(SYSTEMROOT=root, WINDIR=root, COMSPEC=os.path.join(sys32, "cmd.exe"),
                   PATHEXT=".COM;.EXE;.BAT;.CMD", PATH=";".join([sys32, root, os.path.join(sys32, "Wbem"), os.path.join(
                       sys32, "WindowsPowerShell", "v1.0")]))
    else:
        import pwd
        pw = pwd.getpwuid(os.getuid())
        env.update(HOME=pw.pw_dir, USER=pw.pw_name, LOGNAME=pw.pw_name, PATH=":".join(SYSTEM_PATH),
                   LANG="en_US.UTF-8" if sys.platform == "darwin" else "C.UTF-8")
    env["STUDIO_LOCK_HOME"] = home_dir()
    if os.environ.get("STUDIO_LOCK_TESTING") == "1" and _throwaway_home():
        for k in ("STUDIO_LOCK_TESTING", "STUDIO_LOCK_DASH_IDLE", "TMPDIR"):    # (macOS: where its temp folder is)
            if os.environ.get(k):
                env[k] = os.environ[k]
    return env


def own_script():
    """The file background processes run: this file's real path, if it is this user's own (owned by them or the
    system, in a folder nobody else may change). None otherwise. Not a barrier against an agent running as the same
    user (it can edit the user's own files); it keeps a copy other users could change from being started."""
    p = os.path.realpath(SCRIPT_FILE)
    if IS_WIN:
        return p if os.path.isfile(p) else None
    try:
        for x in (p, os.path.dirname(p)):
            st = os.stat(x)
            if st.st_uid not in (0, os.getuid()) or st.st_mode & 0o002:
                return None
    except OSError:
        return None
    return p


def base_python():
    """The Python installation itself, not a virtual environment's copy (an agent's venv) when the base is known."""
    b = getattr(sys, "_base_executable", None)
    if b and sys.prefix != sys.base_prefix and os.path.isfile(b):
        return b
    return sys.executable


def windowless_python():
    """The Python that starts with no console window: pythonw.exe beside the base Python on Windows when there is
    one; elsewhere the base Python."""
    py = base_python()
    if IS_WIN:
        w = os.path.join(os.path.dirname(py), "pythonw.exe")
        py = w if os.path.exists(w) else py
    return py


def background_command(argv, boot=None):
    """The command line of a background Studio Lock process: isolated Python with the standard library only (-I -S:
    no PYTHON* variables, no site packages, no current folder), UTF-8, and this file's own real path; None when the
    file isn't the user's own."""
    script = own_script()
    if not script:
        return None
    return [windowless_python(), "-I", "-S", "-X", "utf8", "-c", boot or SELF_BOOT, script] + list(argv)


def _streams_ok(log=None):
    """A process without a console (pythonw) has no standard output: give it somewhere to go, so a print or a flush
    never fails."""
    for name in ("stdout", "stderr"):
        if getattr(sys, name, None) is None:
            setattr(sys, name, open(os.devnull, "w"))


def _win_handle_ok(fd):
    """Windows: the opened file is an ordinary file with one name (no reparse point, no extra hard link)."""
    try:
        import ctypes
        import msvcrt
        from ctypes import wintypes

        class Info(ctypes.Structure):
            _fields_ = [("attrs", wintypes.DWORD), ("c1", wintypes.FILETIME), ("a1", wintypes.FILETIME),
                        ("w1", wintypes.FILETIME), ("serial", wintypes.DWORD), ("hi", wintypes.DWORD),
                        ("lo", wintypes.DWORD), ("links", wintypes.DWORD), ("ihi", wintypes.DWORD),
                        ("ilo", wintypes.DWORD)]
        info = Info()
        if not ctypes.windll.kernel32.GetFileInformationByHandle(wintypes.HANDLE(msvcrt.get_osfhandle(fd)),
                                                                 ctypes.byref(info)):
            return False
        return not info.attrs & 0x410 and info.links == 1     # no reparse point (0x400), not a folder (0x10)
    except (OSError, AttributeError, ValueError, ImportError):
        return False


def open_log(p, limit=DASH_LOG_MAX):
    """A file descriptor to append a background process's output to, or None. Never through a link (or a Windows
    reparse point), never a pipe or device (opened without blocking), only an ordinary file of this user's with one
    name; made private, and kept under `limit` through the same handle."""
    if IS_WIN:
        try:
            if getattr(os.lstat(p), "st_file_attributes", 0) & 0x400:     # FILE_ATTRIBUTE_REPARSE_POINT
                return None
        except FileNotFoundError:
            pass
        except OSError:
            return None
    try:
        os.makedirs(os.path.dirname(p), exist_ok=True)
        fd = os.open(p, os.O_RDWR | os.O_CREAT | os.O_APPEND | getattr(os, "O_NOFOLLOW", 0) |
                     getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0), 0o600)
    except OSError:
        return None
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_nlink != 1 or (not IS_WIN and st.st_uid != os.getuid()) or \
                (IS_WIN and not _win_handle_ok(fd)):
            os.close(fd)
            return None
        if not IS_WIN and stat.S_IMODE(st.st_mode) & 0o077:
            os.fchmod(fd, 0o600)                        # this user's alone, like every file of Studio Lock's
        if st.st_size > limit:
            os.lseek(fd, -(limit // 2), os.SEEK_END)
            tail = os.read(fd, limit // 2)
            os.ftruncate(fd, 0)
            os.write(fd, tail)
        return fd
    except OSError:
        os.close(fd)
        return None


def _log_tail(p, lines=6):
    try:
        fd = os.open(p, os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0) | getattr(os, "O_NONBLOCK", 0) |
                     getattr(os, "O_BINARY", 0))
    except OSError:
        return ""
    try:
        if not stat.S_ISREG(os.fstat(fd).st_mode):
            return ""
        with os.fdopen(os.dup(fd), "rb") as f:
            return b"".join(f.read().splitlines(True)[-lines:]).decode("utf-8", "replace").strip()
    except OSError:
        return ""
    finally:
        os.close(fd)


def spawn_detached(argv, log, env, stdin=None, stdout=None):
    """Start a Studio Lock process that outlives this one, with no window and no terminal: its output goes to `log`
    (or nowhere, when the log can't be opened safely). Returns the Popen."""
    fd = open_log(log)
    try:
        out = fd if fd is not None else subprocess.DEVNULL
        kw = {"stdin": stdin if stdin is not None else subprocess.DEVNULL, "stdout": stdout or out,
              "stderr": out if stdout else subprocess.STDOUT, "env": env, "cwd": home_dir(), "close_fds": True}
        if IS_WIN:                                      # DETACHED_PROCESS, NEW_PROCESS_GROUP, NO_WINDOW
            return subprocess.Popen(argv, creationflags=0x00000008 | 0x00000200 | 0x08000000, **kw)
        return subprocess.Popen(argv, start_new_session=True, **kw)
    finally:
        if fd is not None:
            os.close(fd)


def _local_get(port, route, token, timeout=2.0):
    """(status, parsed JSON or None) from this computer's own page; never through a proxy."""
    import urllib.error
    import urllib.request
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, route), headers={"x-studio-token": token})
    try:
        with opener.open(req, timeout=timeout) as r:
            return r.status, json.loads(r.read().decode("utf-8") or "null")
    except urllib.error.HTTPError as e:
        return e.code, None
    except (OSError, ValueError):
        return None, None


def process_argv(pid):
    """A process's arguments exactly, as a list, or None: /proc on Linux, the kernel's KERN_PROCARGS2 on macOS, the
    command line split as Windows itself splits it."""
    try:
        pid = int(pid)
        if IS_WIN:
            import ctypes
            from ctypes import wintypes
            line = _win_cmdline(pid)
            if not line:
                return None
            n = ctypes.c_int(0)
            f = ctypes.windll.shell32.CommandLineToArgvW
            f.restype = ctypes.POINTER(wintypes.LPWSTR)
            got = f(wintypes.LPCWSTR(line), ctypes.byref(n))
            if not got:
                return None
            try:
                return [got[i] for i in range(n.value)]
            finally:
                ctypes.windll.kernel32.LocalFree(got)
        if sys.platform == "darwin":
            import ctypes
            import ctypes.util
            libc = ctypes.CDLL(ctypes.util.find_library("c"), use_errno=True)
            mib, size = (ctypes.c_int * 3)(1, 49, pid), ctypes.c_size_t(0)      # CTL_KERN, KERN_PROCARGS2
            if libc.sysctl(mib, 3, None, ctypes.byref(size), None, 0) != 0 or not size.value:
                return None
            buf = ctypes.create_string_buffer(size.value)
            if libc.sysctl(mib, 3, buf, ctypes.byref(size), None, 0) != 0:
                return None
            data = buf.raw[:size.value]
            argc, rest = struct.unpack("i", data[:4])[0], data[4:]
            rest = rest[rest.index(b"\0"):].lstrip(b"\0")                   # past the program's own path
            return [x.decode("utf-8", "replace") for x in rest.split(b"\0")[:argc]]
        with open("/proc/%d/cmdline" % pid, "rb") as f:
            return [x.decode("utf-8", "replace") for x in f.read().split(b"\0")[:-1]]
    except (OSError, ValueError, AttributeError, ImportError, struct.error):
        return None


PY_VALUE_FLAGS = ("-X", "-W", "-m", "-Q")


def split_argv(argv):
    """(interpreter, script, the arguments after the script) of a Python command line, or None."""
    if not argv:
        return None
    i = 1
    while i < len(argv):
        a = argv[i]
        if a == "-c":
            return (argv[0], argv[i + 2], argv[i + 3:]) if i + 2 < len(argv) else None
        if a in PY_VALUE_FLAGS:
            i += 2
            continue
        if a.startswith("-"):
            i += 1
            continue
        return argv[0], a, argv[i + 1:]
    return None


def _same_file(a, b):
    try:
        return os.path.normcase(os.path.realpath(a)) == os.path.normcase(os.path.realpath(b))
    except (OSError, ValueError, TypeError):
        return False


def python_of_this_install(py):
    """True if `py` is a Python program of the installation Studio Lock runs on: one of its own interpreters, or a
    program named python inside the same installation (a macOS framework Python runs Python.app's copy)."""
    pys = {windowless_python(), base_python(), sys.executable}
    if any(_same_file(py, x) for x in pys) or (IS_WIN and any(_same_file(py, os.path.join(
            os.path.dirname(x), n)) for x in pys for n in ("python.exe", "pythonw.exe"))):
        return True
    try:
        real = os.path.normcase(os.path.realpath(py))
        roots = {os.path.normcase(os.path.realpath(r)).rstrip("\\/") + os.sep for r in (sys.base_prefix, sys.prefix)}
    except (OSError, ValueError, TypeError):
        return False
    return os.path.basename(real).lower().startswith("python") and any(real.startswith(r) for r in roots) and \
        os.path.isfile(real)


def studio_lock_process(pid, kinds=("page",)):
    """True only if the process runs this very file (its script argument is own_script()) with a Python this
    installation uses, as a background dashboard page (page: `dashboard --serve`) or the service (service)."""
    got = split_argv(process_argv(pid) or [])
    me = own_script()
    if not got or not me or not _same_file(got[1], me):
        return False
    py, _, rest = got
    if not python_of_this_install(py):
        return False
    return ("page" in kinds and rest[:2] == ["dashboard", "--serve"]) or \
        ("service" in kinds and rest[:2] == ["service", "run"])


def page_process_ok(d, kinds=("page", "service")):
    """True only if the process a page record names is still that process, runs Studio Lock's own page (its exact
    arguments, this file, this Python), and the page on the record's port answers with the record's key and that
    process's id. A record anyone could have written is never followed blindly."""
    try:
        pid, port = int(d.get("pid")), int(d.get("port"))
    except (TypeError, ValueError):
        return False
    if proc_gone(pid, d.get("start")) or not studio_lock_process(pid, kinds):
        return False
    got = tcp_info({pid})                               # (when it can't be read, the page's key decides)
    if got and pid in got and port not in got[pid].get("listen", []):
        return False
    code, alive = _local_get(port, "/api/alive", str(d.get("key") or ""))
    return code == 200 and isinstance(alive, dict) and alive.get("pid") == pid


def dash_page_record(name=DASH_PAGE):
    d = _read_json(path(name))
    if not d or d.get("host") != socket.gethostname() or not isinstance(d.get("port"), int) or \
            not KEY_RE.match(str(d.get("key") or "")):
        return None
    return d


def dashboard_live(d=None):
    """The reusable background page's address (with its key), if a verified Studio Lock process serves it; else
    None."""
    d = d or dash_page_record()
    if not d or not page_process_ok(d):
        return None
    return "http://127.0.0.1:%d/?t=%s" % (d["port"], d["key"])


class DashSessions:
    """One session per page load, kept by its hash; its secret is only in that page. On a reorder launch's page
    (checks) only the very first load is served: it gets two words, shown only in that page, and the person's one
    answer at the console grants it. Any other load before the answer stops everything; after it, other loads are
    refused. Elsewhere sessions are limited per minute, and those with a grant are never pushed out."""

    STOP_TEXT = {"reload": "More than one page was loaded, so this was stopped to keep it safe. Start Studio Lock "
                           "reorder again.",
                 "mismatch": "The words didn't match, so nothing was granted and this page closed.",
                 "again": "A second answer came, so everything was revoked and this page closed."}

    def __init__(self, checks=False, on_stop=None):
        self.lock = threading.Lock()
        self.s = collections.OrderedDict()
        self.made = collections.deque()
        self.checks, self.loads, self.answered, self.stopped = checks, 0, False, None
        self.on_stop = on_stop                          # called once something stops the page (it closes)

    def _stop(self, why):
        self.stopped = why
        self._revoke()
        if self.on_stop:
            self.on_stop()

    @staticmethod
    def _key(sid):
        import hashlib
        if not isinstance(sid, str) or not KEY_RE.match(sid):
            return None
        return hashlib.sha256(sid.encode("ascii")).hexdigest()

    def new(self):
        """(a new session's secret, its words or None), or (None, None) when the load is refused."""
        now_ = time.time()
        with self.lock:
            if self.checks:
                if self.stopped or self.answered:
                    return None, None
                self.loads += 1
                if self.loads > 1:                      # a second load before the answer: stop everything
                    self._stop("reload")
                    return None, None
                a = secrets.choice(CHECK_WORDS)
                b = secrets.choice([w for w in CHECK_WORDS if w != a])
                sid = secrets.token_urlsafe(24)
                self.s[self._key(sid)] = {"grant": False, "check": "%s %s" % (a, b)}
                return sid, "%s %s" % (a, b)
            while self.made and now_ - self.made[0] > 60:
                self.made.popleft()
            if len(self.made) >= DASH_SESSIONS_PER_MINUTE:
                return None, None
            while len(self.s) >= DASH_SESSIONS_MAX:
                old = next((k for k, e in self.s.items() if not e["grant"]), None)
                if old is None:
                    return None, None
                del self.s[old]
            sid = secrets.token_urlsafe(24)
            self.s[self._key(sid)] = {"grant": False, "check": None}
            self.made.append(now_)
        return sid, None

    def answer(self, typed):
        """The person's one answer from the console: "granted", "mismatch", "again" (an answer came already),
        "stopped" (stopped already) or "unloaded" (no page was loaded yet). Anything but "granted" revokes all."""
        import hmac
        typed = " ".join(str(typed or "").lower().split()).encode("utf-8")
        with self.lock:
            if self.stopped:
                return "stopped"
            if self.answered:
                self._stop("again")
                return "again"
            self.answered = True
            hits = [e for e in self.s.values() if e["check"] is not None and
                    hmac.compare_digest(e["check"].encode("utf-8"), typed)]
            for e in self.s.values():
                e["check"] = None                       # no code counts twice
            if not self.s:
                self._stop("mismatch")
                return "unloaded"
            if len(hits) != 1:
                self._stop("mismatch")
                return "mismatch"
            hits[0]["grant"] = True
        audit("setting", "a dashboard page the person opened may reorder the line until it closes",
              by="the person, who typed that page's words at their own terminal")
        return "granted"

    def _revoke(self):
        for e in self.s.values():
            e["grant"], e["check"] = False, None

    def revoke(self):
        with self.lock:
            self.answered = True
            self._revoke()

    def granted(self, sid):
        with self.lock:
            e = self.s.get(self._key(sid))
            return bool(e and e["grant"])

    def any_grant(self):
        with self.lock:
            return any(e["grant"] for e in self.s.values())


class DashPage:
    """One open page: its server and key, its sessions, and its idle clock. `by` is who hosts it: the service, a
    background page process (page) or a launch (launch, reorder). On a reorder page, once a session holds the grant,
    only that session keeps the page open."""

    def __init__(self, cfg_path, port, token, by, person=None, phone=None, idle=None, record=True):
        self.cfg_path, self.port, self.token, self.by = cfg_path, port, token, by
        self.person = person if person is not None else {"on": False}
        self.phone, self.idle_after = phone, idle if idle is not None else dash_idle_seconds()
        self.record = record
        self.ended = threading.Event()
        self.sessions = DashSessions(checks=by == "reorder", on_stop=self.ended.set)
        self.last = time.time()
        self.server = None

    def touch(self, sid=None):
        if self.by != "reorder" or not self.sessions.any_grant() or self.sessions.granted(sid):
            self.last = time.time()

    def idle(self):
        return self.ended.is_set() or bool(self.sessions.stopped) or time.time() - self.last > self.idle_after

    def open(self):
        self.server = dashboard_server(self.cfg_path, self.port, self.token, self.person, phone=self.phone,
                                       sessions=self.sessions, touch=self.touch)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        if self.record:                                 # a launch's page is never offered for reuse
            me = os.getpid()
            write_json(path(DASH_PAGE), {"pid": me, "start": pid_start(me), "host": socket.gethostname(),
                                         "port": self.port, "key": self.token, "by": self.by, "v": __version__,
                                         "opened": iso()})
        log_event("dashboard", action="opened", by=self.by, port=self.port)
        return self

    def close(self, why="closed"):
        self.sessions.revoke()
        if self.server:
            try:
                self.server.shutdown()
                self.server.server_close()
            except Exception:
                pass
            self.server = None
            log_event("dashboard", action=why, by=self.by, port=self.port)
        if (_read_json(path(DASH_PAGE)) or {}).get("pid") == os.getpid():
            _remove_quiet(path(DASH_PAGE))


def dashboard_spawn(cfg_path, port, launched=False):
    """A background page process, or None when this file isn't the user's own. A launched one reads its key from
    standard input (a pipe), never from its command line or environment."""
    argv = background_command(["dashboard", "--serve", "--port", str(port)] + (["--launched"] if launched else []))
    if argv is None:
        return None
    return spawn_detached(argv, path(DASH_LOG), detached_env(), stdin=subprocess.PIPE if launched else None)


def _port_free(port):
    with socket.socket() as s:
        try:
            if IS_WIN and hasattr(socket, "SO_EXCLUSIVEADDRUSE"):
                s.setsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE, 1)
            s.bind(("127.0.0.1", port))
            return True
        except OSError:
            return False


def _free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def stop_page_process(pid):
    """Ends one of Studio Lock's own page processes (checked by page_process_ok first)."""
    try:
        if IS_WIN:
            subprocess.run([exe("taskkill") or "taskkill", "/F", "/PID", str(int(pid))], capture_output=True,
                           timeout=20)
        else:
            import signal
            os.kill(int(pid), signal.SIGTERM)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass


def close_older_launches():
    """A new --open closes the pages earlier --open launches opened. Only page processes a launch recorded itself,
    confirmed as Studio Lock's own by their arguments and by the page's key, are ever stopped: never the service,
    never a background page, never a reorder console's page (it is never recorded: it lives in the person's console
    and ends with it)."""
    d = _read_json(path(DASH_LAUNCH)) or {}
    for x in d.get("pages") if isinstance(d.get("pages"), list) else []:
        if isinstance(x, dict) and x.get("host") == socket.gethostname() and page_process_ok(x):
            stop_page_process(x["pid"])
    return []


def _pause(seconds=20):
    """Keeps a short-lived console (the reorder shortcut's) open long enough to read, until Enter."""
    if not _tty(sys.stdin):
        return
    import select
    try:
        if IS_WIN:
            import msvcrt
            end = time.time() + seconds
            while time.time() < end and not msvcrt.kbhit():
                time.sleep(0.1)
        else:
            select.select([sys.stdin], [], [], seconds)
    except (OSError, ValueError, ImportError):
        pass


def _undumpable():
    """Linux: no other process of this user may open this one's files through /proc (its pipes among them), or read
    its memory: the reorder console, which serves its page itself. True when set."""
    if not sys.platform.startswith("linux"):
        return False
    try:
        import ctypes
        return ctypes.CDLL(None, use_errno=True).prctl(4, 0, 0, 0, 0) == 0     # PR_SET_DUMPABLE, 0
    except (OSError, AttributeError):
        return False


def _open_browser(url, opener=None):
    try:
        import webbrowser
        return bool((opener or webbrowser.open)(url))
    except Exception:
        return False


def dashboard_launch(cfg_path, port, wait=25.0, opener=None):
    """`dashboard --open`: a fresh page of this launch's own, opened in the browser with only its key."""
    if own_script() is None:
        print("studio_lock: the dashboard wasn't opened: %s isn't yours alone (owned by you, in a folder only you "
              "can change), so Studio Lock won't start it in the background." % SCRIPT_FILE)
        return 1
    keep = close_older_launches()
    if not _port_free(port):
        port = _free_port()
    key = secrets.token_urlsafe(24)
    p = dashboard_spawn(cfg_path, port, launched=True)
    try:
        p.stdin.write((json.dumps({"key": key}) + "\n").encode("ascii"))
        p.stdin.close()
    except (OSError, ValueError, AttributeError):
        pass
    rec = {"pid": p.pid, "start": pid_start(p.pid), "host": socket.gethostname(), "port": port, "key": key}
    end, up = time.time() + wait, False
    while not up and time.time() < end and p.poll() is None:
        time.sleep(0.2)
        up = page_process_ok(rec, kinds=("page",))
    if not up:
        tail = _log_tail(path(DASH_LOG))
        print("studio_lock: the dashboard didn't open. %s" % (("Its log says:\n" + tail) if tail else ""))
        return 1
    write_json(path(DASH_LAUNCH), {"pages": keep + [rec]})
    url = "http://127.0.0.1:%d/?t=%s" % (port, key)
    shown = _open_browser(url, opener)
    print("Studio Lock dashboard: %s\n  (%s; only this computer can open it. It closes by itself after %d minutes "
          "unused. Nothing to keep open.)" % (url, "opened in your browser" if shown else
                                              "open this address in your browser", DASH_IDLE_SECONDS // 60))
    sys.stdout.flush()
    return 0


def _recv(f, seconds):
    """One JSON line from a pipe within `seconds`, or None."""
    box = {}

    def read():
        try:
            box["line"] = f.readline(4096) if f else b""
        except (OSError, ValueError):
            box["line"] = b""
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(seconds)
    try:
        d = json.loads((box.get("line") or b"").decode("utf-8"))
    except ValueError:
        return None
    return d if isinstance(d, dict) else None


def _ask_until(prompt, seconds, stop):
    """A line typed at this console within `seconds`, or None (also as soon as `stop` is set). Only this computer's
    own terminal in the foreground, like person_confirms."""
    try:
        return _ask_console(prompt, seconds, stop) if IS_WIN else _ask_tty(prompt, seconds, "/dev/tty", True, stop)
    except (OSError, ImportError, ValueError):
        return None


REORDER_PROMPT = ("Type the two words shown on the Studio Lock page you just opened, only if your browser's address "
                  "bar shows exactly http://127.0.0.1:%d/ (then ?t= and the key). Not 127.0.0.2, not localhost, not "
                  "another number after the colon: then close this and start again. If you reloaded the page or see "
                  "more than one, close this and start again. Studio Lock never shows the words anywhere else, "
                  "including in this window.\nThe two words: ")


def dashboard_reorder_launch(cfg_path, port, opener=None, ask=None, hold=None):
    """`dashboard --open --reorder` (the "Studio Lock reorder" shortcut): this console serves the page itself, opens
    it in the browser and asks for the two words that page shows; only that page may then reorder, while this
    console stays open. `ask` and `hold` stand in for the person's typing and for staying open (tests)."""
    agent = agent_here()
    if agent:
        print("studio_lock: not opened for reordering: this runs inside an agent (%s), and only the person at this "
              "computer reorders the line. Use the Studio Lock reorder shortcut, or run it in your own terminal." % agent)
        return 1
    if ask is None and not (_tty(sys.stdin) and (not IS_WIN or _win_console_in())):
        print("studio_lock: not opened for reordering: it has to run in your own terminal (standard input isn't one).")
        return 1
    _undumpable()                                       # Linux: nothing else of this user's reads this process
    if not _port_free(port):
        port = _free_port()
    key = secrets.token_urlsafe(24)
    page = DashPage(cfg_path, port, key, "reorder", record=False)
    try:
        page.open()
    except OSError as e:
        print("studio_lock: the dashboard couldn't listen on 127.0.0.1:%d (%s)." % (port, e))
        _pause()
        return 1
    try:
        url = "http://127.0.0.1:%d/?t=%s" % (port, key)
        shown = _open_browser(url, opener)
        print("Your Studio Lock page is at http://127.0.0.1:%d/ (%s). Keep this window open while you reorder: "
              "closing it closes that page (it also closes after %d minutes unused).\n" % (
                  port, "opened in your browser" if shown else "open %s in your browser" % url,
                  DASH_IDLE_SECONDS // 60))
        sys.stdout.flush()
        prompt = REORDER_PROMPT % port
        typed = ask(prompt, DASH_TYPE_SECONDS) if ask else _ask_until(prompt, DASH_TYPE_SECONDS, page.ended)
        if page.sessions.stopped == "reload":
            got = "stopped"
        elif typed is None:
            page.sessions.revoke()
            got = "none"
        else:
            got = page.sessions.answer(typed)
        if got == "granted":
            print("Done: that page may reorder the line. Keep this window open while you reorder; closing it closes "
                  "the page.")
            sys.stdout.flush()
            if hold:
                hold(page)
            else:
                while not page.idle():
                    time.sleep(0.5)
            return 0
        page.ended.set()
        if got == "stopped":
            print("\n" + "!" * 70 + "\n" + DashSessions.STOP_TEXT["reload"] + "\n" + "!" * 70)
        elif got == "none":
            print("studio_lock: nothing was typed, so nothing was granted and that page closed.")
        elif got == "unloaded":
            print("studio_lock: the page wasn't loaded in a browser yet, so nothing was granted and it closed. Start "
                  "Studio Lock reorder again.")
        else:
            print("\n" + "!" * 70 + "\nWARNING: the words didn't match the page Studio Lock opened. Nothing was "
                  "granted and that page is closed.\nIf you typed exactly what your page showed, something else may "
                  "be interfering: stop your agents and start Studio Lock reorder again.\n" + "!" * 70)
        sys.stdout.flush()
        if ask is None:
            _pause(60)
        return 1
    except KeyboardInterrupt:
        return 0
    finally:
        page.close("closed (reorder console)")


def dashboard_open(cfg_path, port, wait=25.0):
    """`dashboard`: the background page's address at once, from whichever verified Studio Lock process serves it
    (started if need be). Nothing to keep open. Such a page never carries a grant."""
    url, how = dashboard_live(), "already open"
    if not url:
        try:
            with BoardLock(path("dashboard-start.lock"), wait=wait):
                url = dashboard_live()
                if not url and service_alive():         # the service hosts it: one process, not two
                    write_json(path(DASH_WANT), {"time": time.time(), "port": port})
                    end = time.time() + 6
                    while not url and time.time() < end:
                        time.sleep(0.2)
                        url = dashboard_live()
                    how = "opened by the background service"
                if not url:
                    _remove_quiet(path(DASH_WANT))
                    p, how = dashboard_spawn(cfg_path, port), "opened in the background"
                    if p is None:
                        print("studio_lock: the dashboard wasn't opened: %s isn't yours alone, so Studio Lock "
                              "won't start it in the background." % SCRIPT_FILE)
                        return 1
                    end = time.time() + wait
                    while not url and time.time() < end and p.poll() is None:
                        time.sleep(0.2)
                        url = dashboard_live()
                    if not url:
                        url = dashboard_live()
        except BoardError as e:
            print("studio_lock: the dashboard couldn't start (%s). Try again in a moment." % e)
            return 1
    if not url:
        tail = _log_tail(path(DASH_LOG))
        print("studio_lock: the dashboard didn't open%s. %s" % (
            " (port %d may be in use: try --port)" % port if "in use" in tail or "Errno 98" in tail or
            "10048" in tail else "", ("Its log says:\n" + tail) if tail else ""))
        return 1
    print("Studio Lock dashboard: %s\n  (%s; only this computer can open it, and only with this key. It closes by "
          "itself after %d minutes unused. Nothing to keep open.)" % (url, how, DASH_IDLE_SECONDS // 60))
    sys.stdout.flush()
    return 0


def dashboard_serve(cfg_path, port, launched=False):
    """`dashboard --serve`: a background page process. It serves the page until it has been unused for
    DASH_IDLE_SECONDS, then ends. A launched one (--launched) gets its key through its standard input from the launch
    that started it. It never carries a grant: only a reorder console's own page can."""
    _streams_ok()
    if launched:
        got = _recv(sys.stdin.buffer if sys.stdin else None, 10)
        if not got or not KEY_RE.match(str(got.get("key"))):
            print("studio_lock: a launched page got no key from its launch; it ends.", flush=True)
            return 1
        token = got["key"]
    else:
        if dashboard_live():
            return 0                                    # another one won the race
        token = _dashboard_key_kept() or secrets.token_urlsafe(24)
    phone = _DASH_PHONE[port] = DashPhone(cfg_path).start()   # opens nothing while Phone link is off
    page = DashPage(cfg_path, port, token, "launch" if launched else "page", phone=phone, record=not launched)
    if DASH_LAST and not launched:
        page.last = DASH_LAST.pop()
    try:
        page.open()
    except OSError as e:
        print("studio_lock: the dashboard couldn't listen on 127.0.0.1:%d (%s)" % (port, e), flush=True)
        phone.stop()
        return 1
    print("studio_lock: the dashboard page runs (process %d, port %d)" % (os.getpid(), port), flush=True)
    try:
        while not page.idle():
            time.sleep(1)
            if launched:
                continue                                # a launch's page is never restarted
            try:
                changed = script_changed()
            except Exception:
                changed = False
            if changed:                                 # the same page on the new code: same address and key
                page.close("restarting")
                slot = _DASH_KEY_SLOT[0] if _DASH_KEY_SLOT else str(os.getpid())
                keep = path("dashboard.key.%s" % slot)
                write_json(keep, {"key": token, "last": page.last})
                phone.close()
                restart(STUDIO_LOCK_DASHBOARD_KEY_FROM=slot)
                _remove_quiet(keep)
                page.open()
    except KeyboardInterrupt:
        pass
    finally:
        page.close("closed after %d minutes unused" % (DASH_IDLE_SECONDS // 60) if page.idle() else "closed")
        _DASH_PHONE.pop(port, None)
        phone.stop()
    return 0


DASH_LAST = []


class ServicePage:
    """The page, hosted by the service when it runs: opened when `dashboard` asks (dashboard-want.json), closed
    after DASH_IDLE_SECONDS unused. It never carries a grant (only a launch's page can). The service opens no port
    otherwise."""

    def __init__(self, cfg_path=None):
        self.cfg_path, self.page = cfg_path, None

    def resume(self, was_pid):
        """After the service restarted on new code: the page it had open, with the same address and key."""
        d = dash_page_record()
        if d and d.get("by") == "service" and str(d.get("pid")) in (str(was_pid), str(os.getpid())):
            self.open(d["port"], d["key"])

    def open(self, port, token=None):
        try:
            self.page = DashPage(self.cfg_path or config_path(), port, token or secrets.token_urlsafe(24),
                                 "service", phone=DashPhone(self.cfg_path)).open()
        except OSError as e:
            self.page = None
            log_event("dashboard", action="not opened", by="service", why="%s: %s" % (type(e).__name__, e))

    def tick(self):
        want = path(DASH_WANT)
        if os.path.lexists(want):
            d = _read_json(want) or {}
            _remove_quiet(want)
            port = d.get("port") if isinstance(d.get("port"), int) and 1024 <= d.get("port") < 65536 else 8765
            fresh = 0 <= time.time() - (_num(d.get("time")) or 0) < 60
            if fresh and self.page is None:
                self.open(port)
            elif fresh:
                self.page.touch()
        if self.page is not None and self.page.idle():
            self.close("closed after %d minutes unused" % (DASH_IDLE_SECONDS // 60))

    def close(self, why="closed"):
        if self.page is not None:
            self.page.close(why)
            self.page = None


SERVICE_AUTOSTART_EVERY = 60


def _default_home():
    return os.path.normcase(os.path.realpath(os.path.expanduser("~/.studio-lock")))
SERVICE_OVERRIDES = ("STUDIO_LOCK_CONFIG", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY", "STUDIO_LOCK_OWNER_FILE")


def service_autostart():
    """The first claim, run or start on a computer where the service isn't running starts it in the background: for
    this login only (no login item, no scheduled task, no admin). `service install` (the person's) stays the way to
    start it at every login. It follows the person's own config.json in Studio Lock's home ("service_autostart":
    false turns it off): never a --config or STUDIO_LOCK_CONFIG, and nothing starts when the caller points Studio Lock
    at other files (a board, config or history elsewhere) or another home. Returns the Popen, or None."""
    try:
        if os.environ.get("STUDIO_LOCK_TESTING") == "1" or _throwaway_home() or in_wsl() or \
                any(os.environ.get(k) for k in SERVICE_OVERRIDES):
            return None
        if os.path.normcase(os.path.realpath(home_dir())) != _default_home():
            return None
        if (_read_json(path("config.json")) or {}).get("service_autostart") is False or service_alive():
            return None
        stamp = path("service-autostart.json")
        if 0 <= time.time() - (_num((_read_json(stamp) or {}).get("time")) or 0) < SERVICE_AUTOSTART_EVERY:
            return None
        argv = background_command(["service", "run"], boot=SERVICE_BOOT)
        if argv is None:
            return None
        write_json(stamp, {"time": time.time()})
        p = spawn_detached(argv, path("service.log"), detached_env())
        log_event("service", action="autostarted", pid=p.pid, by=agent_here() or "a command")
        return p
    except Exception as e:                              # never in the way of the claim itself
        log_event("service_error", task="autostart", why="%s: %s" % (type(e).__name__, e))
        return None


# ---- the shortcuts: "Studio Lock" opens the dashboard like an app; "Studio Lock reorder" opens a short-lived
# console that asks the person's word, then a page that may reorder the line

SHORTCUT_NAME = "Studio Lock"
SHORTCUT_REORDER = "Studio Lock reorder"
SHORTCUT_ID = "com.b7collective.studio-lock.dashboard"
SHORTCUT_KINDS = ("open", "reorder")
_SC_SLOT = ("SCPYSLOT7Q", "SCSCRIPTSLOT7Q")
_SC_SLOT_RX = r"[^\n\r\"'`$\\;&|<>]*"           # a path in its place, never a quote, escape or second line


def shortcut_plan(kind="open", py=None, script=None, home=None):
    """What a shortcut is on this system: {"files": [(path, text, mode)], "where", "dir", "home", "windows":
    (target, arguments, window style) on Windows}. "open" runs `dashboard --open` with no window; "reorder" runs
    `dashboard --open --reorder` in a console of its own. A path with a line break (or a quote on Windows) is
    refused (ValueError)."""
    script = script or os.path.realpath(SCRIPT_FILE)
    home = home or os.path.expanduser("~")
    reorder = kind == "reorder"
    for x in (py, script, home):
        if x is not None and ("\n" in x or "\r" in x or "\0" in x or (IS_WIN and '"' in x)):
            raise ValueError("a path with a line break or a quote can't go in a shortcut: %r" % x)
    args = ["dashboard", "--open"] + (["--reorder"] if reorder else [])
    if IS_WIN:
        if py is None:
            py = windowless_python() if not reorder else os.path.join(os.path.dirname(sys.executable), "python.exe")
        start = os.path.join(os.environ.get("APPDATA") or os.path.join(home, "AppData", "Roaming"),
                             "Microsoft", "Windows", "Start Menu", "Programs")
        f = os.path.join(start, (SHORTCUT_REORDER if reorder else SHORTCUT_NAME) + ".lnk")
        return {"kind": kind, "files": [(f, None, None)], "dir": start, "home": home,
                "where": "the Start menu (%s)" % f,
                "windows": (py, subprocess.list2cmdline(["-I", script] + args), 1 if reorder else 7)}
    py = py or sys.executable
    run = " ".join(args)
    if sys.platform == "darwin":
        apps = os.path.join(home, "Applications")
        if reorder:
            f = os.path.join(apps, SHORTCUT_REORDER + ".command")
            text = ("#!/bin/sh\n# Studio Lock: asks your word, then opens a dashboard page that may reorder the line "
                    "(made by studio_lock setup)\nexec %s -I %s %s\n" % (shell_quote(py), shell_quote(script), run))
            return {"kind": kind, "files": [(f, text, 0o755)], "dir": apps, "home": home,
                    "where": "Applications (%s)" % f}
        app = os.path.join(apps, SHORTCUT_NAME + ".app")
        plist = ("<?xml version=\"1.0\" encoding=\"UTF-8\"?>\n<!DOCTYPE plist PUBLIC \"-//Apple//DTD PLIST 1.0//EN\" "
                 "\"http://www.apple.com/DTDs/PropertyList-1.0.dtd\">\n<plist version=\"1.0\"><dict>\n"
                 "  <key>CFBundleName</key><string>%s</string>\n  <key>CFBundleIdentifier</key><string>%s</string>\n"
                 "  <key>CFBundleExecutable</key><string>studio-lock</string>\n"
                 "  <key>CFBundlePackageType</key><string>APPL</string>\n  <key>LSUIElement</key><true/>\n"
                 "</dict></plist>\n" % (SHORTCUT_NAME, SHORTCUT_ID))
        text = ("#!/bin/sh\n# Studio Lock: opens the dashboard (made by studio_lock setup)\nexec %s -I %s %s "
                ">/dev/null 2>&1\n" % (shell_quote(py), shell_quote(script), run))
        return {"kind": kind, "files": [(os.path.join(app, "Contents", "Info.plist"), plist, 0o644),
                                        (os.path.join(app, "Contents", "MacOS", "studio-lock"), text, 0o755)],
                "dir": apps, "bundle": app, "home": home, "where": "Applications (%s)" % app}
    apps = os.path.join(os.environ.get("XDG_DATA_HOME") or os.path.join(home, ".local", "share"), "applications")
    f = os.path.join(apps, "studio-lock-reorder.desktop" if reorder else "studio-lock.desktop")
    exec_ = "%s -I %s %s" % (_desktop_arg(py), _desktop_arg(script), run)
    text = ("[Desktop Entry]\nType=Application\nName=%s\nComment=%s (made by studio_lock setup)\nExec=%s\n"
            "Terminal=%s\nCategories=Utility;\nStartupNotify=false\n" % (
                "Studio Lock: reorder" if reorder else SHORTCUT_NAME,
                "Asks your word, then opens a dashboard page that may reorder the line" if reorder else
                "Open the Studio Lock dashboard", exec_, "true" if reorder else "false"))
    return {"kind": kind, "files": [(f, text, 0o644)], "dir": apps, "home": home,
            "where": "your applications menu (%s)" % f}


def shell_quote(s):
    return "'" + str(s).replace("'", "'\\''") + "'"


def _desktop_arg(a):
    """One quoted argument of a .desktop file's Exec line (the Desktop Entry spec's quoting, then its escapes)."""
    for ch in ("\\", '"', "`", "$"):
        a = a.replace(ch, "\\" + ch)
    return '"%s"' % a.replace("\\", "\\\\").replace("%", "%%")


WIN_LINK_CS = r"""
using System; using System.Text; using System.Runtime.InteropServices; using System.Runtime.InteropServices.ComTypes;
[ComImport, Guid("000214F9-0000-0000-C000-000000000046"), InterfaceType(ComInterfaceType.InterfaceIsIUnknown)]
public interface IStudioLockShellLinkW {
  void GetPath([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder f, int n, IntPtr fd, uint fl);
  void GetIDList(out IntPtr p); void SetIDList(IntPtr p);
  void GetDescription([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n);
  void SetDescription([MarshalAs(UnmanagedType.LPWStr)] string s);
  void GetWorkingDirectory([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n);
  void SetWorkingDirectory([MarshalAs(UnmanagedType.LPWStr)] string s);
  void GetArguments([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n);
  void SetArguments([MarshalAs(UnmanagedType.LPWStr)] string s);
  void GetHotkey(out short k); void SetHotkey(short k);
  void GetShowCmd(out int c); void SetShowCmd(int c);
  void GetIconLocation([Out, MarshalAs(UnmanagedType.LPWStr)] StringBuilder s, int n, out int i);
  void SetIconLocation([MarshalAs(UnmanagedType.LPWStr)] string s, int i);
  void SetRelativePath([MarshalAs(UnmanagedType.LPWStr)] string s, uint r);
  void Resolve(IntPtr w, uint fl);
  void SetPath([MarshalAs(UnmanagedType.LPWStr)] string s);
}
[ComImport, Guid("00021401-0000-0000-C000-000000000046")] public class StudioLockShellLink {}
public static class StudioLockLink {
  public static void Write(string lnk, string target, string args, string dir, int show) {
    IStudioLockShellLinkW l = (IStudioLockShellLinkW)new StudioLockShellLink();
    l.SetPath(target); l.SetArguments(args); l.SetWorkingDirectory(dir); l.SetDescription("Studio Lock");
    l.SetShowCmd(show); ((IPersistFile)l).Save(lnk, true);
  }
  public static string Read(string lnk) {
    IStudioLockShellLinkW l = (IStudioLockShellLinkW)new StudioLockShellLink();
    ((IPersistFile)l).Load(lnk, 0);
    StringBuilder t = new StringBuilder(32768), a = new StringBuilder(32768);
    l.GetPath(t, t.Capacity, IntPtr.Zero, 4); l.GetArguments(a, a.Capacity);
    return t.ToString() + "\n" + a.ToString();
  }
}
"""


def _ascii(x):
    return bool(x) and all(ord(c) < 128 for c in x)


def _ascii_temp():
    """A temporary folder whose path PowerShell's C# compiler can use, or None. Add-Type can't compile in a TEMP whose
    path has letters outside plain ASCII (a Windows account named Zoe with an accent): then TEMP's short 8.3 name, or
    that of the user's own LOCALAPPDATA\\Temp. Never a folder other users share."""
    cands = [os.environ.get("TEMP") or os.environ.get("TMP") or ""]
    if os.environ.get("LOCALAPPDATA"):
        cands.append(os.path.join(os.environ["LOCALAPPDATA"], "Temp"))
    for t in cands:
        if _ascii(t) and os.path.isdir(t):
            return t
        try:
            import ctypes
            buf = ctypes.create_unicode_buffer(1024)
            if t and ctypes.windll.kernel32.GetShortPathNameW(t, buf, 1024) and _ascii(buf.value):
                return buf.value
        except (OSError, AttributeError, ValueError, ImportError):
            pass
    return None


def _win_shortcut(action, p, target=None, args=None, style=7):
    """Windows: write or read a .lnk through the system's own shell link object (IShellLinkW, so any Unicode path
    works), from the system's own PowerShell with an environment built here; the paths go in that environment, never
    in its command line. Read gives (target, arguments) or None."""
    ps = ("$ErrorActionPreference = 'Stop'; [Console]::OutputEncoding = [Text.Encoding]::UTF8; "
          "Add-Type -TypeDefinition $env:SL_CS; " +
          ("[StudioLockLink]::Write($env:SL_LNK, $env:SL_TARGET, $env:SL_ARGS, $env:SL_DIR, [int]$env:SL_STYLE)"
           if action == "write" else "[Console]::Out.Write([StudioLockLink]::Read($env:SL_LNK))"))
    tmp, shell = _ascii_temp(), exe("powershell")
    if not tmp or not shell:
        if action == "write":
            raise OSError("Windows PowerShell can't build the link writer here (%s)" % (
                "no temporary folder with a plain ASCII path; set TEMP to one" if not tmp else
                "PowerShell isn't in the Windows folder"))
        return None
    env = dict(detached_env(), SL_CS=WIN_LINK_CS, SL_LNK=p, SL_TARGET=target or "", SL_ARGS=args or "",
               SL_DIR=os.path.dirname(target or "") or "", SL_STYLE=str(int(style)), TEMP=tmp, TMP=tmp)
    r = subprocess.run([shell, "-NoProfile", "-NonInteractive", "-Command", ps], capture_output=True, timeout=120,
                       env=env, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    out = (r.stdout or b"").decode("utf-8", "replace").lstrip("\ufeff")
    if action == "write":
        if r.returncode != 0:
            err = (r.stderr or b"").decode("utf-8", "replace").strip()
            raise OSError("PowerShell couldn't %s the link (%s)" % (
                "build the link writer for" if "Add-Type" in err else "save", err[:300] or "exit %d" % r.returncode))
        return None
    if r.returncode != 0:
        return None
    got = out.split("\n")
    return (got[0].strip(), "\n".join(got[1:]).strip()) if got and got[0].strip() else None


def _slot_text(plan, i):
    """The i-th file's text with slots where the Python and the file's path go (same system, same home)."""
    return shortcut_plan(plan["kind"], *_SC_SLOT, home=plan["home"])["files"][i][1]


def _fits_slots(text, template):
    """True if text is exactly Studio Lock's template, line for line, with a plain path in each slot."""
    rx = re.escape(template)
    for slot in _SC_SLOT:
        rx = rx.replace(re.escape(slot), _SC_SLOT_RX)
    return re.fullmatch(rx, text or "") is not None


def shortcut_state(plan, read=None):
    """installed (exactly this shortcut), stale (Studio Lock's own, other paths), other (something else in its
    place), or missing. Judged from what the files hold, never from a record."""
    if IS_WIN:
        f = plan["files"][0][0]
        if not os.path.lexists(f):
            return "missing"
        got = (read or _win_shortcut)("read", f)
        if not got:
            return "other"
        want = plan["windows"]
        if (os.path.normcase(got[0]), got[1]) == (os.path.normcase(want[0]), want[1]):
            return "installed"
        tail = " dashboard --open" + (" --reorder" if plan["kind"] == "reorder" else "")
        ours = re.match(r"(?i)^[^\n\"]*[\\/]pythonw?\.exe$", got[0]) and \
            re.match(r'^-I (?:"[^"\n]*"|[^\s"]+)%s$' % re.escape(tail), got[1])
        return "stale" if ours else "other"
    seen, exact, ours = 0, True, True
    for i, (f, text, mode) in enumerate(plan["files"]):
        if os.path.islink(f):
            return "other"                              # a link is someone's own arrangement
        try:
            with open(f, encoding="utf-8") as fh:
                have = fh.read()
        except FileNotFoundError:
            continue
        except (OSError, UnicodeDecodeError):
            return "other"
        seen += 1
        if have != text:
            exact = False
            ours = ours and _fits_slots(have, _slot_text(plan, i))
    if not seen:
        return "other" if plan.get("bundle") and os.path.lexists(plan["bundle"]) else "missing"
    if not ours:
        return "other"
    return "installed" if exact and seen == len(plan["files"]) else "stale"


def shortcut_write(plan, write=None):
    """Writes one shortcut: the folders made for it (to note for undo). Each file goes through a new temporary file
    with a random name (never following a link), then takes its place."""
    made = []
    for f, text, mode in plan["files"]:
        d = os.path.dirname(f)
        while d and not os.path.isdir(d) and d not in made:
            made.append(d)
            d = os.path.dirname(d)
    if IS_WIN:
        os.makedirs(plan["dir"], exist_ok=True)
        (write or _win_shortcut)("write", plan["files"][0][0], *plan["windows"])
        return sorted(made, key=len, reverse=True)
    for f, text, mode in plan["files"]:
        os.makedirs(os.path.dirname(f), exist_ok=True)
        tmp = os.path.join(os.path.dirname(f), ".%s.%s.tmp" % (os.path.basename(f), uuid.uuid4().hex))
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL | getattr(os, "O_NOFOLLOW", 0), mode)
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(text)
            os.chmod(tmp, mode)
            os.replace(tmp, f)
        except BaseException:
            _remove_quiet(tmp)
            raise
    return sorted(made, key=len, reverse=True)


def setup_shortcut(dry_run=False, plans=None, win=None):
    """Both shortcuts, as part of setup: (state, message, folders made). Exactly like the service: something that
    isn't Studio Lock's in a shortcut's place is left alone. state is done, installed, other, failed or refused (the
    worst of the two)."""
    try:
        plans = plans or [shortcut_plan(k) for k in SHORTCUT_KINDS]
    except ValueError as e:
        return "refused", "Studio Lock shortcuts: not added (%s)." % e, []
    states, lines, made = [], [], []
    for plan in plans:
        name = SHORTCUT_REORDER if plan["kind"] == "reorder" else SHORTCUT_NAME
        state = shortcut_state(plan, read=win)
        if state in ("installed", "other"):
            states.append(state)
            lines.append("%s: %s" % (name, "already in %s" % plan["where"] if state == "installed" else
                                     "%s holds something that isn't Studio Lock's, so it was left alone" %
                                     plan["where"]))
            continue
        if dry_run:
            states.append(state)
            lines.append("%s: would be %s in %s" % (name, "added" if state == "missing" else "brought up to date",
                                                    plan["where"]))
            continue
        try:
            made += shortcut_write(plan, write=win)
        except OSError as e:
            states.append("failed")
            lines.append("%s: not added (%s)" % (name, e))
            continue
        states.append("done")
        lines.append("%s: added in %s" % (name, plan["where"]))
        audit("setup", "add the %s shortcut (%s)" % (name, plan["where"]), by=agent_here() or "a command")
    rank = ("failed", "other", "done", "missing", "stale", "installed")
    state = min(states, key=rank.index) if states else "installed"
    return state, "Studio Lock shortcuts: %s. Click \"Studio Lock\" to open the dashboard; \"Studio Lock reorder\" " \
                  "asks your word first and opens a page that may reorder the line." % "; ".join(lines), \
        sorted(set(made), key=len, reverse=True)


def setup_shortcut_undo(dry_run=False, plans=None, made=(), win=None):
    """Removes each shortcut only if it is exactly Studio Lock's (any Python, any file path), and the folders setup
    made for them if empty: a message, or None when there is none."""
    try:
        plans = plans or [shortcut_plan(k) for k in SHORTCUT_KINDS]
    except ValueError as e:
        return "Studio Lock shortcuts: left alone (%s)." % e
    lines = []
    for plan in plans:
        name = SHORTCUT_REORDER if plan["kind"] == "reorder" else SHORTCUT_NAME
        state = shortcut_state(plan, read=win)
        if state == "missing":
            continue
        if state == "other":
            lines.append("%s: %s isn't exactly Studio Lock's, so it was left alone" % (name, plan["where"]))
            continue
        if dry_run:
            lines.append("%s: would be removed (%s)" % (name, plan["where"]))
            continue
        for f, _, _ in plan["files"]:
            _remove_quiet(f)
        if plan.get("bundle"):                          # the app's own folders, only while empty
            for d in (os.path.join(plan["bundle"], "Contents", "MacOS"), os.path.join(plan["bundle"], "Contents"),
                      plan["bundle"]):
                try:
                    os.rmdir(d)
                except OSError:
                    break
        lines.append("%s: removed" % name)
        audit("setup_undo", "remove the %s shortcut (%s)" % (name, plan["where"]), by=agent_here() or "a command")
    if plans and not dry_run:
        home = os.path.normcase(os.path.abspath(plans[0]["home"]))
        for d in sorted((x for x in made or () if isinstance(x, str)), key=len, reverse=True):
            a = os.path.normcase(os.path.abspath(d))
            if a != home and a.startswith(home.rstrip("\\/") + os.sep) and \
                    any(os.path.normcase(os.path.abspath(p["dir"])).startswith(a) for p in plans):
                try:
                    os.rmdir(d)                         # only folders setup made for them, if empty
                except OSError:
                    pass
    return ("Studio Lock shortcuts: %s." % "; ".join(lines)) if lines else None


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
    check("graphics load", lambda: gpu_percent() if (IS_WIN or exe("nvidia-smi")) else "not measured here")
    check("processor and Python", arch_text)
    check("graphics memory", graphics_memory_text)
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
        p = board_path()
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


def affected_ids(words):
    """The hold or ticket a change names or touches, from words on the command line, as {"affected": [ids]}."""
    try:
        b = load_board()
        ids = [h["id"] for h in b["holds"] + b["queue"] if h.get("id") and any(
            w in (h.get("job"), h.get("owner"), h.get("id"), h.get("ticket")) for w in words)]
        ids += [h["ticket"] for h in b["holds"] + b["queue"] if h.get("ticket") and any(
            w in (h.get("job"), h.get("owner")) for w in words)]
        return {"affected": sorted(set(ids))[:10]} if ids else {}
    except Exception:
        return {}


def mark(resource, why=None, by=None):
    with BoardLock():
        b = load_board()
        affected = [h["id"] for h in b["holds"] if resource in (h.get("resources") or [])][:10]
        if why is not None:
            b["down"][resource] = {"why": why, "since": iso()}
        else:
            since = (b["down"].pop(resource, None) or {}).get("since")
        save_board(b)
    if why is not None:
        log_event("down", resource=resource, why=why, by=by or "system", affected=affected)
        say("%s is down (%s); jobs that need it are told so until `up %s`" % (resource, why, resource), state="down")
    else:
        mins = minutes_since(since) if since else None
        log_event("up", resource=resource, down_minutes=round(mins, 1) if mins else None, by=by or "system",
                  affected=affected)
        say("%s is working again" % resource, state="up")


# ================================================================ Studio Lock 4: output that never crashes

_UMASK = {}


def private_files():
    """Studio Lock's own folders and files are this user's alone (umask 077: folders 0700, files 0600), and its own
    folder ~/.studio-lock is made private if an older version left it open. A job still starts with the umask the
    caller had (STUDIO_LOCK_UMASK carries it to the runner and the service), so its files are as they always were."""
    if IS_WIN or not hasattr(os, "umask"):
        return
    old = os.umask(0o077)
    keep = os.environ.get("STUDIO_LOCK_UMASK")
    if not (keep and re.match(r"^[0-7]{1,4}$", keep)):
        keep = os.environ["STUDIO_LOCK_UMASK"] = "%03o" % old
    _UMASK["job"] = int(keep, 8)
    d = home_dir()
    try:
        if os.path.normcase(d) == os.path.normcase(os.path.abspath(os.path.expanduser("~/.studio-lock"))) and \
                os.stat(d).st_uid == os.getuid() and os.stat(d).st_mode & 0o077:
            os.chmod(d, 0o700)
    except (OSError, AttributeError):
        pass


def _own_group():
    """Start the job in its own process group? Only when this process has no controlling terminal at all (an agent's
    call): then the agent leaving while the guard has the job paused can't get it killed (an orphaned group with a
    stopped member is sent SIGHUP). With a terminal (even with input redirected) the job stays in the terminal's
    group, so Ctrl+C reaches it and a password prompt on the terminal still works."""
    try:
        fd = os.open("/dev/tty", os.O_RDWR | getattr(os, "O_NOCTTY", 0))
    except OSError:
        return True
    os.close(fd)
    return False


def _forward_signals(pid):
    """A job in its own group no longer gets what is sent to this run's group (a harness ending a timed-out command
    with killpg, a closed session's SIGHUP): pass SIGTERM and SIGHUP on to the job's group, as before, so the job
    ends, this run notices, and its booking is released. POSIX, main thread only."""
    import signal
    def forward(sig, _frame):
        try:
            os.killpg(pid, sig)
        except OSError:
            pass
    for sig in (signal.SIGTERM, signal.SIGHUP):
        try:
            signal.signal(sig, forward)
        except (ValueError, OSError, AttributeError):   # not the main thread: leave it as it was
            pass


def _job_preexec(own_group=False):
    """POSIX, in the job's process just before it starts: lower priority, the caller's own umask, and (for an agent's
    call) its own process group."""
    if "job" in _UMASK:
        os.umask(_UMASK["job"])
    if own_group:
        try:
            os.setpgid(0, 0)
        except OSError:
            pass
    os.nice(5)


def safe_output():
    """A job name in Arabic or with emoji must never crash a message: piped output on Windows is often cp1252."""
    for stream in (sys.stdout, sys.stderr):
        try:
            stream.reconfigure(errors="replace")
        except (AttributeError, ValueError, OSError):   # no stream (pythonw), or one replaced by the caller
            pass


# ================================================================ Studio Lock 4: WSL forwards to the Windows side
# Inside WSL, Studio Lock would keep a second board that Windows agents never see. When Windows Python is reachable
# through WSL interop, each command goes to the Windows side of this same file instead, so there is one board.
# A booking must be held by a Windows process: for `claim --pid P` and `run`, a tiny Windows "stand-in" process lives
# exactly as long as the WSL job (its input is a pipe that closes when the job ends) and its pid goes on the board.
# `run` still runs and measures the job here in WSL, with the agent's own folder and environment; the release carries
# the measurements. STUDIO_LOCK_WSL_FORWARD=0 turns this off, STUDIO_LOCK_WSL_PYTHON names the Windows Python to use.
# If the Windows side can't be started, Studio Lock works here on its own as before (the job always runs).

SCRIPT_FILE = os.path.abspath(__file__)
# Studio Lock starts itself again (a ticket's runner, the memory guard's helper, a restart on a changed file, the
# service, the Windows side from WSL) through this one line rather than by path: Python then reuses this file's
# compiled copy instead of compiling all of it again, about 110 ms and 30 MB less per process. The compiled copy is
# kept in Studio Lock's own home (pycache), never beside the file: the file often sits in someone's project folder,
# and Studio Lock leaves nothing in it. The
# current folder is dropped from sys.path before anything is imported and the file's own folder goes first, so the
# module name can only be this file; if it resolves to anything else (or the file isn't named like a module), the
# file runs by path as before. The interpreter's own flags (-X utf8) are kept for a later restart.
SELF_BOOT = ("import sys; sys.path[:] = [x for x in sys.path if x not in ('', '.')]; "
             "import os, runpy, importlib.util; p = os.path.abspath(sys.argv[1]); d, f = os.path.split(p); "
             "h = os.path.abspath(os.path.expanduser(os.environ.get('STUDIO_LOCK_HOME') or '~/.studio-lock')); "
             "[os.makedirs(x, 0o700, exist_ok=True) for x in (h, os.path.join(h, 'pycache'))] if not getattr(sys, "
             "'pycache_prefix', None) and os.path.isdir(os.path.dirname(h)) else None; "
             "sys.pycache_prefix = getattr(sys, 'pycache_prefix', None) or os.path.join(h, 'pycache'); "
             "m = f[:-3] if f.endswith('.py') and f[:-3].isidentifier() else None; sys.path.insert(0, d); "
             "s = importlib.util.find_spec(m) if m else None; same = bool(s and s.origin and "
             "os.path.normcase(os.path.realpath(s.origin)) == os.path.normcase(os.path.realpath(p))); "
             "sys.argv.pop(0); o = list(getattr(sys, 'orig_argv', None) or []); "
             "sys.orig_argv = (o[:o.index('-c')] if '-c' in o else [sys.executable]) + sys.argv; "
             "runpy.run_module(m, run_name='__main__', alter_sys=True) if same else "
             "runpy.run_path(p, run_name='__main__')")


def compile_for_boot():
    """Write the compiled copy the boot line loads (in Studio Lock's home), when it is missing or older than the file.
    Called just before this process is replaced (or starts the new code): compiling takes about 38 MB for a moment,
    and a process that compiles keeps about 30 MB of that for good, so the compiling is done here, where it no longer
    matters, and the new process starts from the copy. Without this, the first process after every update (often the
    service, which lives for days) would compile and stay large."""
    try:
        import importlib.util
        import py_compile
        if getattr(sys, "pycache_prefix", None) is None:
            for d in (home_dir(), path("pycache")):    # in the home, this user's alone like the rest
                os.makedirs(d, 0o700, exist_ok=True)
            sys.pycache_prefix = path("pycache")        # the same place the boot line uses
        cfile = importlib.util.cache_from_source(SCRIPT_FILE)
        with open(SCRIPT_FILE, "rb") as f:
            want = importlib.util.source_hash(f.read())
        try:
            with open(cfile, "rb") as f:
                head = f.read(16)
            if len(head) == 16 and int.from_bytes(head[4:8], "little") & 1 and head[8:16] == want:
                return                                  # a copy of exactly this file's text: nothing to do
        except OSError:
            pass
        py_compile.compile(SCRIPT_FILE, cfile=cfile, doraise=True,   # checked by the text's hash, not its time:
                           invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)   # a copy with an old
    except Exception:                                   # time or the same size never loads the wrong code; on any
        pass                                            # trouble the boot line compiles it, as before


def self_command(argv, py=None, script=None):
    """The command line that starts this file (or `script`, with the Python `py`: the Windows side) with argv."""
    return list(py or [sys.executable]) + ["-c", SELF_BOOT, script or SCRIPT_FILE] + list(argv)

WSL_PATH_VARS = ("STUDIO_LOCK_HOME", "STUDIO_LOCK_CONFIG", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY",
                 "STUDIO_LOCK_OWNER_FILE")
WSL_STAND_IN = "import os, sys; print(os.getpid(), flush=True); sys.stdin.read()"
WSL_STAND_IN_AWAKE = ("import os, sys\ntry:\n    import ctypes\n    ctypes.windll.kernel32.SetThreadExecutionState("
                      "0x80000001)\nexcept Exception:\n    pass\nprint(os.getpid(), flush=True)\nsys.stdin.read()")
# (the second keeps Windows awake while it lives; if it can't, the booking still works)
WSL_NOT_FOUND = (9009, 9009 & 0xFF)   # the exit code of the Microsoft Store's "Python was not found" stand-in


def in_wsl(proc_version="/proc/version"):
    if not sys.platform.startswith("linux"):
        return False
    try:
        with open(proc_version, encoding="utf-8", errors="replace") as f:
            return "microsoft" in f.read().lower()
    except OSError:
        return False


def windows_python():
    """How to start Windows Python from WSL, as [program, args...], or None."""
    given = os.environ.get("STUDIO_LOCK_WSL_PYTHON")
    if given:
        return [given]
    found = [(shutil.which(n), x) for n, x in (("python.exe", []), ("py.exe", ["-3"]))]
    found = sorted([f for f in found if f[0]], key=lambda f: "/windowsapps/" in f[0].lower())  # the Store's last
    return [found[0][0]] + found[0][1] if found else None


def drive_path(p):
    """/mnt/c/Users/x as C:\\Users\\x, or None for a path that only WSL has."""
    m = re.match(r"^/mnt/([A-Za-z])(/.*)?$", p or "")
    return m.group(1).upper() + ":" + (m.group(2) or "/").replace("/", "\\") if m else None


def windows_path(p):
    w = drive_path(p)
    if w:
        return w
    try:
        r = subprocess.run(["wslpath", "-w", p], capture_output=True, text=True, timeout=10)
        return r.stdout.strip() or None if r.returncode == 0 else None
    except (OSError, subprocess.TimeoutExpired):
        return None


def wsl_env(base=None, **extra):
    """The environment for the Windows side. Interop passes only the names listed in WSLENV. A folder setting that
    points inside WSL is not passed, so the Windows side keeps its own folder and there stays one board."""
    base = dict(os.environ if base is None else base)
    env, names = dict(base, PYTHONIOENCODING="utf-8", **extra), ["PYTHONIOENCODING"] + sorted(extra)
    for k in sorted(base):
        if not k.startswith("STUDIO_LOCK_") or k in ("STUDIO_LOCK_WSL_FORWARD", "STUDIO_LOCK_WSL_PYTHON") or k in extra:
            continue
        if k in WSL_PATH_VARS:
            if drive_path(base[k]) is None:
                continue
            env[k] = drive_path(base[k])
        names.append(k)
    env["WSLENV"] = ":".join([n for n in base.get("WSLENV", "").split(":") if n] + names)
    return env


def subcommand(argv):
    """(the command, its index in argv), or (None, None)."""
    skip = False
    for i, a in enumerate(argv):
        if skip or a == "--config":
            skip = not skip
            continue
        if a == "--":
            break
        if not a.startswith("-"):
            return a, i
    return None, None


def option(argv, name):
    """The value of --name in argv (before any "--"), or None."""
    head = argv[:argv.index("--")] if "--" in argv else argv
    for i, a in enumerate(head):
        if a == name and i + 1 < len(head):
            return head[i + 1]
        if a.startswith(name + "="):
            return a.split("=", 1)[1]
    return None


def with_option(argv, name, value):
    """argv with --name set to value (replaced where it was, else added before any "--")."""
    end = argv.index("--") if "--" in argv else len(argv)
    for i, a in enumerate(argv[:end]):
        if a == name and i + 1 < end:
            return argv[:i + 1] + [value] + argv[i + 2:]
        if a.startswith(name + "="):
            return argv[:i] + [name, value] + argv[i + 1:]
    return argv[:end] + [name, value] + argv[end:]


def wsl_args(argv):
    """Folders on the command line, as Windows paths."""
    for name in ("--config", "--history"):
        v = option(argv, name)
        if v and v.startswith("/"):
            argv = with_option(argv, name, windows_path(v) or v)
    return argv


def wsl_plan(proc_version="/proc/version"):
    """(Windows Python, this file as a Windows path) when commands go to the Windows side, else None."""
    if os.environ.get("STUDIO_LOCK_WSL_FORWARD", "").strip() == "0" or not in_wsl(proc_version):
        return None
    py = windows_python()
    script = py and windows_path(SCRIPT_FILE)
    return (py, script) if script else None


def wsl_forward(argv, plan=None):
    """Run this command on the Windows side. Returns its exit code, or None to go on here."""
    plan = plan or wsl_plan()
    if plan is None:
        return None
    py, script = plan
    cmd, i = subcommand(argv)
    if cmd in ("start", "ticket", "_runner", "mcp", "agent-help"):
        return None                                     # tickets live here, where their jobs run
    try:
        if cmd == "run" and "--" in argv and "--ticket" in argv[:argv.index("--")]:
            end = argv.index("--")
            code = _wsl_run(py, script, [x for x in argv[:end] if x != "--ticket"] + argv[end:], i, ticket=True)
            if code == BUSY:                            # carry on here: a ticket whose runner asks the Windows side
                os.environ["STUDIO_LOCK_WSL_BUSY"] = "1"
                return None
            return code
        if cmd == "run" and "--" in argv:
            return _wsl_run(py, script, argv, i)
        if cmd == "claim" and str(option(argv, "--pid") or "").isdigit():
            return _wsl_claim(py, script, argv)
        code = subprocess.call(self_command(wsl_args(argv), py, script), env=wsl_env())
        return None if code in WSL_NOT_FOUND else code
    except OSError as e:
        log_event("wsl_forward_failed", why="%s: %s" % (type(e).__name__, e))
        return None


def _stand_in(py, stdin, awake=False):
    """A Windows process that lives until its input closes (with `awake`, holding Windows awake meanwhile: a WSL
    job can't do that from inside WSL). Returns (the process, its Windows pid)."""
    p = subprocess.Popen(py + ["-c", WSL_STAND_IN_AWAKE if awake else WSL_STAND_IN], stdin=stdin, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                         env=wsl_env(), start_new_session=True)
    line = p.stdout.readline()
    p.stdout.close()
    if not line.strip().isdigit():
        p.kill()
        raise OSError("the Windows stand-in process didn't start")
    return p, int(line)


def _wsl_claim(py, script, argv):
    """`claim --pid P`: the stand-in lives while WSL process P does, so the booking ends with it."""
    watch = subprocess.Popen(["sh", "-c", 'while kill -0 "$0" 2>/dev/null; do sleep 2; done', option(argv, "--pid")],
                             stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL,
                             start_new_session=True)
    try:
        _, pid = _stand_in(py, watch.stdout)
    except OSError:
        watch.kill()
        raise
    finally:
        watch.stdout.close()
    code = subprocess.call(self_command(wsl_args(with_option(argv, "--pid", str(pid))), py, script),
                           env=wsl_env(STUDIO_LOCK_FROM_WSL="1"))
    if code != 0:
        watch.kill()                                    # not booked: the stand-in ends with its input
    return None if code in WSL_NOT_FOUND else code


def _wsl_run(py, script, argv, i, ticket=False):
    """`run`: booked on the Windows board (held by the stand-in), run and measured here, released there."""
    end = argv.index("--")
    head, command = argv[:end], argv[end + 1:]
    try:                                                # zero flags: worked out here, where the command and folder are
        mins = option(head, "--minutes")
        a = argparse.Namespace(owner=option(head, "--owner") or os.environ.get("STUDIO_LOCK_OWNER"),
                               job=option(head, "--job"), minutes=float(mins) if mins else None,
                               task_type=option(head, "--type"))
        cmd_key = zero_flags(a, command)
        who = agent_info(a.owner, own=True, a=argparse.Namespace(**{"report_" + k: option(head, "--" + k) for k in
                                                                   ("agent", "model", "effort")}))
        for name, value in (("--owner", a.owner), ("--job", a.job), ("--minutes", "%g" % a.minutes),
                            ("--type", a.task_type), ("--cmd-key", cmd_key), ("--agent", who.get("agent")),
                            ("--model", who.get("model")), ("--effort", who.get("effort")),
                            ("--agent-version", who.get("agent_version")), ("--agent-src", agent_src_text(who))):
            if value and option(head, name) is None:
                head = with_option(head, name, value)
    except Exception as e:
        log_event("wsl_forward_failed", why="zero flags: %s: %s" % (type(e).__name__, e))
    owner = option(head, "--owner") or os.environ.get("STUDIO_LOCK_OWNER") or ""
    stand, pid = _stand_in(py, subprocess.PIPE, awake=v4_owner(owner) and load_config(config_path()).get(
        "keep_awake", True))
    try:
        ask = wsl_args(with_option(head[:i] + ["claim"] + head[i + 1:], "--pid", str(pid)))
        p = subprocess.Popen(self_command(ask, py, script), stdout=subprocess.PIPE,
                             env=wsl_env(STUDIO_LOCK_VIA="run", STUDIO_LOCK_FROM_WSL="1",
                                         **({"STUDIO_LOCK_TICKET_NEXT": "1"} if ticket else {})))
        hold = None
        for raw in p.stdout:
            line = raw.decode("utf-8", "replace")
            sys.stdout.write(line)
            sys.stdout.flush()
            m = re.search(r"\(booking ([0-9a-f]+)\)", line)
            hold = m.group(1) if m else hold
        p.stdout.close()
        code = p.wait()
    except BaseException:
        _end_stand_in(stand)
        raise
    if code != 0 or not hold:
        _end_stand_in(stand)
        return code if code in (BUSY, 2) else None      # anything else: fail open, the job runs here
    code, measured, outcome = None, None, "stopped"
    try:                                                # gated owners: the whole tree is measured, as on Windows
        code, measured = run_watched(command, v4=v4_owner(option(head, "--owner") or os.environ.get(
            "STUDIO_LOCK_OWNER") or ""), info={"owner": option(head, "--owner"), "job": option(head, "--job")})
        outcome = "ok" if code == 0 else "failed"
        return code
    finally:
        owner = option(head, "--owner") or os.environ.get("STUDIO_LOCK_OWNER") or ""
        done = json.dumps({"exit_code": code, "measured": measured})
        try:
            subprocess.call(self_command(wsl_args(head[:i] + ["release", "--owner", owner, "--hold", hold, "--outcome",
                                                          outcome]), py, script),
                            env=wsl_env(STUDIO_LOCK_MEASURED=done))
        except OSError as e:
            log_event("wsl_forward_failed", why="release: %s: %s" % (type(e).__name__, e))
        _end_stand_in(stand)                            # the stand-in ends, so the booking can't outlive the job


def _end_stand_in(p):
    try:
        p.stdin.close()
        p.wait(5)
    except (OSError, subprocess.TimeoutExpired):
        pass


FORWARDED_KEYS = frozenset((   # what run_watched measures, and nothing else, may come from the WSL side
    "wall_seconds", "slept_seconds", "cpu_seconds", "avg_cores", "neighbor_cores", "peak_mem_gb", "tree_peak_gb",
    "daemon_mem_gb", "mem_emergency", "gpu_mem_gb", "gpu_spill_gb", "gpu_neighbor", "disk_gb", "paused_run",
    "peak_cores", "left_running", "gpu_avg", "gpu_max", "diag_commit_gb", "diag_daemon_growth_gb",
    "diag_working_set_gb", "diag_gpu_dedicated_gb", "diag_gpu_shared_gb", "heat_c_peak", "gpu_temp_c_peak",
    "fan_rpm_peak", "throttle_pct_max", "freq_pct_min"))
FORWARDED_FLAGS = frozenset(("gpu_multi", "disk_shared"))   # passed on only as exactly true
FORWARDED_MAX = 1e15            # a number past this is no measurement (and too big for a float to check)


def _forwarded_ok(k, v):
    if k in FORWARDED_FLAGS:
        return v is True
    if k not in FORWARDED_KEYS or isinstance(v, bool):
        return False
    if isinstance(v, int):
        return abs(v) < FORWARDED_MAX
    return isinstance(v, float) and math.isfinite(v) and abs(v) < FORWARDED_MAX


def forwarded_measurements():
    """The exit code and measurements a WSL `run` sends with its release (known measurements, numbers only), or
    (None, None)."""
    try:
        d = json.loads(os.environ.pop("STUDIO_LOCK_MEASURED", "") or "{}")
        m = {k: v for k, v in (d.get("measured") or {}).items() if _forwarded_ok(k, v)}
        code = d.get("exit_code")
        return (code if isinstance(code, int) and not isinstance(code, bool) and abs(code) < 2 ** 32 else None), (
            m or None)
    except (ValueError, AttributeError, TypeError, OverflowError):
        return None, None


# ================================================================ Studio Lock 4: restart into a changed script file
# One shared copy of this file runs every agent, and it gets swapped while agents wait. A long-running process (the
# dashboard, or a run or claim waiting its turn with --wait) notices when the file changes and starts again on the
# new code, between jobs only: never while a job it booked runs. A half-written or broken file is never started; the
# old code keeps going. POSIX replaces the process in place (same pid). Windows can't, so there the old process
# starts the new one, waits for it and passes its exit code on.

_restart = {"argv": None, "stamp": None, "seen": None, "bad": None}


def _file_stamp():
    try:
        st = os.stat(SCRIPT_FILE)
        return st.st_mtime_ns, st.st_size
    except OSError:
        return None


V3_WAIT_FLAGS = {"--config", "--owner", "--job", "--minutes", "--type", "--cpu", "--mem", "--gpu", "--wait", "--pid"}
V4_MARK = b"def v4_owner("                         # in every Studio Lock 4 file, in no Studio Lock 3 file


def needs_v4(argv):
    """True when this command line only works on Studio Lock 4: a ticket runner, or a run or claim with a flag v3
    doesn't know or without the --owner, --job and --minutes v3 requires."""
    head = argv[:argv.index("--")] if "--" in argv else argv
    flags = {x.split("=")[0] for x in head if x.startswith("--")}
    return (subcommand(argv)[0] not in ("run", "claim") or not flags <= V3_WAIT_FLAGS
            or not {"--job", "--minutes"} <= flags or ("--owner" not in flags and not os.environ.get(
                "STUDIO_LOCK_OWNER")))


LEAN_COMMANDS = {"run", "service", "dashboard", "mcp", "phone"}  # the ones that can stay running a while
LEAN_IF_WAITING = {"claim", "ticket"}                   # these only with --wait


def lean_start(argv):
    """Mac and Linux: a command that can stay running (watching its job, waiting a turn, the service, the dashboard,
    the MCP mode) started as a plain script starts again at once from Python's compiled copy of this file, in the
    same process (same pid, terminal, input and output). Compiling this file from its text leaves about 30 MB behind
    that Python never gives back; started from the compiled copy (kept in Studio Lock's home), a process needs about
    18 MB. Returns if not."""
    again = os.environ.pop("STUDIO_LOCK_LEAN", None)    # never passed on to a job or another Studio Lock
    cmd = subcommand(argv)[0]
    if IS_WIN or again or globals().get("__spec__") is not None or not getattr(sys, "orig_argv", None) or not (
            cmd in LEAN_COMMANDS or cmd in LEAN_IF_WAITING and option(argv, "--wait") not in (None, "0")):
        return                                          # (before Python 3.10 the interpreter's flags can't be kept)
    name = os.path.basename(SCRIPT_FILE)
    if not (name.endswith(".py") and name[:-3].isidentifier()):
        return
    try:
        if sys.dont_write_bytecode and not os.path.isdir(path("pycache")):
            return                                      # no compiled copy is kept: nothing to gain
        o = list(sys.orig_argv)
        flags = o[1:len(o) - len(sys.argv)]
        compile_for_boot()
        os.environ["STUDIO_LOCK_LEAN"] = "1"
        for stream in (sys.stdout, sys.stderr):
            try:
                stream.flush()
            except (AttributeError, OSError, ValueError):
                pass
        os.execv(sys.executable, self_command(argv, [sys.executable] + [f for f in flags if f != "-c"]))
    except (OSError, ValueError, NotImplementedError):
        os.environ.pop("STUDIO_LOCK_LEAN", None)        # carry on as is


def restartable(argv):
    """Called when this file runs as a program: remember how to start it again."""
    _restart.update(argv=list(argv), stamp=_file_stamp(), seen=None, bad=None)


def script_changed():
    """True once the file has changed, held still for a check (about a second), and compiles."""
    r = _restart
    stamp = _file_stamp()
    if r["argv"] is None or stamp in (None, r["stamp"], r["bad"]):
        return False
    if stamp != r["seen"]:
        r["seen"] = stamp                               # perhaps still being written: look again next time
        return False
    try:
        with open(SCRIPT_FILE, "rb") as f:
            code = f.read()
        compile(code, SCRIPT_FILE, "exec")
        if b'if __name__ == "__main__":' not in code[-400:]:   # the end of the file is there, not just a part
            raise ValueError("the file has no ending; perhaps still being written")
        if V4_MARK not in code and needs_v4(r["argv"]):         # a revert to v3: finish on the loaded code
            r["reverted"] = True                        # (the service, which v3 doesn't have, stops: see service_run)
            raise ValueError("the new file is an older Studio Lock that can't run this command; it finishes here")
        return True
    except Exception as e:                              # a broken file: keep running the code already loaded
        r["bad"] = stamp
        log_event("restart_skipped", why="the changed file can't start: %s: %s" % (type(e).__name__, e))
        return False


RESTART_HANDBACK = 0x5354      # Windows: "start me again on the new file", told to the process that started this one
RESTART_CODE = RESTART_HANDBACK if os.name == "nt" else RESTART_HANDBACK % 256   # as the starter sees it


def _handback():
    """Windows can't replace a process in place, so a restart starts the new code and waits for it. When that new
    process must restart too (the file changed again), it doesn't start a third one and wait as well (a long-lived
    service or dashboard would pile up one waiting process per update); it leaves a mark and ends, and the first
    process starts the new code itself. Returns only when this process wasn't started by a restart."""
    me = os.environ.pop("STUDIO_LOCK_RESTARTED_BY", "")
    try:
        pid, start, nonce = me.split(":")
        if int(pid) != os.getppid() or str(pid_start(int(pid))) != start or not re.match(r"^[0-9a-f]{16}$", nonce):
            return                                      # its starter is gone (or a stray value): restart as usual
        with open(path("handback-" + nonce), "w"):
            pass
    except (ValueError, OSError):
        return
    sys.stdout.flush()
    sys.stderr.flush()
    os._exit(RESTART_HANDBACK)


def restart(drop=(), **env):
    """Start again on the changed file with the same command line. Returns only if that failed."""
    argv = [a for a in _restart["argv"] if a not in drop]
    log_event("restarted", why="the script file changed", command=(subcommand(argv)[0] or ""))
    os.environ.update(env)
    flags = getattr(sys, "orig_argv", [])[1:len(getattr(sys, "orig_argv", [])) - len(sys.argv)]   # e.g. -X utf8
    cmd = self_command(argv, [sys.executable] + [f for f in flags if f != "-c"])
    try:
        compile_for_boot()                              # the new code starts from its compiled copy
        sys.stdout.flush()
        sys.stderr.flush()
        if not IS_WIN:
            os.execv(sys.executable, cmd)
        _handback()                                     # a process started by a restart: its starter starts the new one
        me = "%d:%s" % (os.getpid(), pid_start(os.getpid()))
        while True:
            nonce = secrets.token_hex(8)                # a new mark for each start: an old one can never count
            os.environ["STUDIO_LOCK_RESTARTED_BY"] = "%s:%s" % (me, nonce)
            p = subprocess.Popen(cmd)
            while True:
                try:
                    code = p.wait()
                    break
                except KeyboardInterrupt:               # Ctrl+C reaches the new process too; wait for it
                    continue
            mark = path("handback-" + nonce)
            if code != RESTART_CODE or not os.path.exists(mark):    # the exact code and this start's own mark
                break
            try:
                os.remove(mark)
            except OSError:
                pass
            if "STUDIO_LOCK_SERVICE_PID" in os.environ:  # the service that just handed back was that process
                os.environ["STUDIO_LOCK_SERVICE_PID"] = str(p.pid)
            log_event("restarted", why="the script file changed again", command=(subcommand(argv)[0] or ""))
        sys.exit(code)
    except OSError as e:
        for k in list(env) + ["STUDIO_LOCK_RESTARTED_BY"]:
            os.environ.pop(k, None)
        _restart["bad"] = _file_stamp()
        log_event("restart_skipped", why="%s: %s" % (type(e).__name__, e))


def nap(seconds, deadline):
    """Sleep while waiting a turn; start again on a changed file (nothing is booked yet, so no job is cut)."""
    end = time.time() + seconds
    while time.time() < end:
        time.sleep(max(0.0, min(1.0, end - time.time())))
        try:
            if script_changed():
                restart(STUDIO_LOCK_WAIT_UNTIL="%.3f" % deadline)
        except Exception as e:                          # Studio Lock trouble never stops the wait
            log_event("restart_skipped", why="%s: %s" % (type(e).__name__, e))


# ================================================================ Studio Lock 4: zero flags
# `studio_lock run -- <command>` needs nothing else. The owner is STUDIO_LOCK_OWNER, else the calling agent (from its
# environment or a parent process) plus the folder, else the folder. The type comes from the command, the job name is
# the command's fingerprint (the same one the internal kit 3.0.3 writes as cmd_key), and the expected minutes are
# learned, else the type's default.

TYPE_MINUTES = {"build": 15, "test": 10, "capture": 5, "render": 30, "ai": 20, "install": 3, "other": 15}
TEST_TOOLS = {"pytest", "jest", "vitest", "mocha", "unittest", "ctest", "phpunit", "rspec", "nextest"}
BUILD_TOOLS = {"gradle", "gradlew", "xcodebuild", "msbuild", "make", "ninja", "cmake", "tsc", "webpack", "rollup"}
AI_TOOLS = {"ollama", "comfy", "comfyui", "lms", "llama-server", "llama-cli"}
RENDER_TOOLS = {"blender", "ffmpeg"}
DAEMON_TOOLS = {"gradle", "gradlew", "kotlinc", "adb", "ollama", "docker", "docker-compose", "podman", "emulator",
                "dotnet", "msbuild", "sccache"}
# Which agent ran a command, from what the agent tools themselves set in the shell commands they run. Only markers a
# tool's docs or its own source show, each with its source; first match wins, so a tool's own marker comes before
# the cross-tool ones (OpenCode and Hermes keep an AI_AGENT that an outer agent set).
AGENT_ENV = (
    ("CLAUDE_CODE_CHILD_SESSION", "claude"),   # code.claude.com/docs/en/env-vars: Bash/PowerShell tool commands, hooks
    ("CLAUDECODE", "claude"),                  # same page: subprocesses Claude Code spawns (its IDE extensions also
                                               # set it in their integrated terminals; see AGENT_WEAK_ENV)
    ("CLAUDE_CODE_ENTRYPOINT", "claude"),      # set by Claude Code for its own process tree (kept from v4.0)
    ("CODEX_THREAD_ID", "codex"),              # openai/codex codex-rs/core/src/exec_env.rs create_env: every shell tool
                                               # command, on every OS and in the CLI, IDE extension and app alike
    ("CODEX_SANDBOX", "codex"),                # codex-rs/core/src/sandboxing/mod.rs: "seatbelt", macOS only
    ("CODEX_CI", "codex"),                     # codex-rs/core/src/unified_exec/process_manager.rs UNIFIED_EXEC_ENV
    ("GEMINI_CLI", "gemini"),                  # google-gemini/gemini-cli docs/tools/shell.md: run_shell_command
    ("ANTIGRAVITY_AGENT", "antigravity"),      # not in Antigravity's docs; reported by unjs/std-env#223 and
                                               # herdrdev/herdr-app#490 as set by the agent runtime
    ("CURSOR_AGENT", "cursor"),                # Cursor docs, agent/tools/terminal: detect the agent in shell config
    ("OPENCODE", "opencode"),                  # anomalyco/opencode packages/core/src/tool/plugin/shell.ts
    ("CLINE_ACTIVE", "cline"),                 # cline apps/vscode/src/hosts/vscode/terminal/VscodeTerminalRegistry.ts
    ("HERMES_AGENT", "hermes"),                # NousResearch/hermes-agent hermes_cli/main.py _advertise_agent_env
    ("OPENCLAW_SHELL", "openclaw"),            # openclaw src/agents/bash-tools.exec-runtime.ts ("exec"); not
                                               # OPENCLAW_TERMINAL, which is the person's terminal in its gateway
    ("COPILOT_AGENT", "copilot"),              # VS Code agent terminal (microsoft/vscode#340244, kept for back compat)
    ("COPILOT_CLI", "copilot"),                # GitHub Copilot CLI (unjs/std-env src/agents.ts, verified there)
    ("GOOSE_TERMINAL", "goose"),               # block/goose crates/goose/src/agents/platform_extensions/developer/
                                               # shell.rs AGENT_ENVIRONMENT (also AGENT=goose)
)
# Set in a person's terminal too, so it names an agent only together with a stronger sign (another Claude Code
# marker, or Claude Code among the parent processes). It still counts as "an agent" for the person's own checks.
AGENT_WEAK_ENV = {"CLAUDECODE"}
AGENT_STRONG_CLAUDE = ("CLAUDE_CODE_CHILD_SESSION", "CLAUDE_CODE_SESSION_ID", "CLAUDE_PID")   # same env-vars page
# The cross-tool marker: its value names the tool (VS Code: github_copilot_vscode_agent, microsoft/vscode#326069;
# OpenCode: opencode; Hermes: hermes-agent). AGENT is read only when its value is a known name (OpenCode sets
# AGENT=1, which names nobody). VSCODE_AGENT (VS Code 1.121 release notes) says an agent ran it, but not which.
AGENT_NAMED_ENV = ("AI_AGENT", "AGENT")
AGENT_ANY_ENV = ("VSCODE_AGENT",)
AGENT_VERSION_ENV = (("CODEX_VERSION", "codex"),)   # codex-rs/core/src/exec_env.rs inject_session_env
AGENT_EFFORT_ENV = (("CLAUDE_EFFORT", "claude"),)   # code.claude.com/docs/en/env-vars: Bash tool and hooks
AGENT_NAMES = ("claude", "codex", "antigravity", "cursor", "gemini", "copilot", "opencode", "amp", "cline", "hermes",
               "openclaw", "goose")
AGENT_ALIASES = {"claude-code": "claude", "claudecode": "claude", "anthropic-claude-code": "claude",
                 "openai-codex": "codex", "codex-cli": "codex", "google-antigravity": "antigravity", "agy": "antigravity",
                 "cursor-agent": "cursor", "cursor-cli": "cursor", "gemini-cli": "gemini",
                 "github-copilot": "copilot", "github-copilot-cli": "copilot", "copilot-cli": "copilot",
                 "github_copilot_vscode_agent": "copilot", "github_copilot_cloud_agent": "copilot",
                 "opencode-ai": "opencode", "amp-cli": "amp", "ampcode": "amp", "sourcegraph-amp": "amp",
                 "hermes-agent": "hermes", "nous-hermes": "hermes"}
AGENT_NAMES_LONGEST = tuple(sorted(set(AGENT_NAMES) | {"cursor-agent", "agy", "aider", "goose"},
                                   key=lambda n: (-len(n), n)))
AGENT_INFO_KEYS = ("agent", "agent_version", "model", "effort", "agent_src", "agent_reported", "model_reported",
                   "effort_reported")
AGENT_PROGRAMS = {"claude", "codex", "gemini", "cursor-agent", "aider", "goose", "opencode", "openclaw",
                  "antigravity", "agy", "codex-command-runner", "copilot", "amp"}
# agy: the Antigravity CLI and, in new versions, its agent backend (antigravity.google/docs/cli/reference;
# Henrik-3/AntigravityQuota#33). codex-command-runner: the Windows sandbox that runs Codex's commands
# (codex-rs/windows-sandbox-rs/Cargo.toml). copilot: the Copilot CLI's command (docs.github.com, Copilot CLI).
# amp: the Amp CLI's command (@sourcegraph/amp on npm, bin amp).
AGENT_PROGRAM_NAMES = {"cursor-agent": "cursor", "agy": "antigravity", "codex-command-runner": "codex"}
AGENT_SCRIPTS = (("claude-code", "claude"), ("@anthropic-ai/claude", "claude"), ("@openai/codex", "codex"),
                 ("gemini-cli", "gemini"), ("cursor-agent", "cursor"), ("opencode-ai", "opencode"),
                 ("@github/copilot", "copilot"), ("@ampcode/cli", "amp"), ("@sourcegraph/amp", "amp"))
# An editor whose integrated terminal is the person's: under it, only its agent's own process (Antigravity's
# language server, which runs the agent's commands: discuss.ai.google.dev "Terminals popping up after update",
# Henrik-3/AntigravityQuota#33) names the agent. The editor alone names nobody.
AGENT_HOST_APPS = {"antigravity"}
AGENT_HOST_SERVER = re.compile(r"^language_server(_[a-z0-9_]+)?$")


def cmd_fingerprint(cmd):
    """The folder plus the command with numbers and paths reduced, e.g. 'base: npm run test:e#e', with anything that
    looks like a secret redacted (it goes into the board, tickets and the history). The same format as the internal
    kit 3.0.3's cmd_key, so its history teaches Studio Lock 4: the kit's rows are unredacted, so learning redacts both
    sides the same way (learn_keys) and a command without secrets matches exactly. Never raises."""
    try:
        parts = []
        for i, x in enumerate([str(x) for x in cmd[:12]]):
            if "://" in x:                              # a URL: only its scheme and host (a webhook or signed URL
                m = re.match(r"^([a-z][a-z0-9+.-]*://)(?:[^/@\s]*@)?([^/\s?#]*)", x, re.I)   # keeps its secret in
                x = (m.group(1) + m.group(2)) if m else "***"                                  # the path)
            elif i:
                x = redact(x, names=True)               # a secret inside one word, before it is cut to its last part
            if i == 0 or "/" in x or "\\" in x:
                x = os.path.basename(x.rstrip("/\\")) or x
            if i == 0:
                x = os.path.splitext(x)[0].lower()
            parts.append(re.sub(r"\d+", "#", x)[:60])
        return redact(("%s: %s" % (os.path.basename(os.getcwd()).lower(), " ".join(parts)))[:240], names=True)
    except Exception:
        return None


def words(cmd):
    """The command's words, lowercase, paths and program extensions stripped; `sh -c "..."` strings split too."""
    out = []
    for x in cmd[:16]:
        for w in str(x).split():
            w = os.path.basename(w.rstrip("/\\")) or w
            out.append(re.sub(r"\.(exe|bat|cmd|ps1|sh|js|mjs|cjs|py)$", "", w.lower()))
    return out


def infer_type(cmd):
    w = words(cmd)
    s = set(w)
    if s & TEST_TOOLS or any(re.match(r"^:?([\w.-]+:)*test", x) for x in w[1:]):
        return "test"
    if s & BUILD_TOOLS or any(x == "build" or x.startswith(("build:", "assemble", "bundle")) for x in w[1:]):
        return "build"
    if s & AI_TOOLS or any(x.startswith("llama") for x in w):
        return "ai"
    if s & RENDER_TOOLS:
        return "render"
    t = tool_of(" ".join(w[:1]))                        # the catalog: what kind of program the command starts
    return TYPE_OF_CATEGORY.get(t["category"], "other") if t else "other"


def uses_daemon(cmd):
    return bool(set(words(cmd)) & DAEMON_TOOLS)


def program_of(text):
    """The program a process runs, lowercase, without its folder or .exe/.cmd/.js."""
    low = (text or "").lower()
    first = re.split(r"[\\/]", low.split()[0])[-1] if low.split() else ""
    return re.sub(r"\.(exe|cmd|js)$", "", first)


def agent_in(text):
    """The agent a process is (by its program or the script it runs), or None. Broad on purpose: Studio Lock never
    counts an agent's process as a job's leftover. Which agent ran a command is chain_agent's question."""
    first = program_of(text)
    if first in AGENT_PROGRAMS:
        return AGENT_PROGRAM_NAMES.get(first, first)
    low = (text or "").lower()
    return next((name for mark, name in AGENT_SCRIPTS if mark in low), None)


def chain_agent(chain):
    """The agent that ran a command, from its parent processes' texts (nearest first), or None. An editor whose
    integrated terminal is the person's (Antigravity) names its agent only when its agent's own server is between
    it and the command; Antigravity's language server also names it by its own command line (--app_data_dir)."""
    server = False
    for text in chain:
        a = agent_in(text)
        if program_of(text) in AGENT_HOST_APPS:
            if server:
                return a
            continue                                    # the person's terminal in the editor: look further up
        if a:
            return a
        if AGENT_HOST_SERVER.match(program_of(text)):
            if "antigravity" in (text or "").lower():
                return "antigravity"
            server = True
    return None


_PROC_DIRECT = sys.platform.startswith("linux")       # Linux reads /proc one parent at a time; tests turn it off


def parent_chain(levels=8):
    """The parent processes' names and command lines, nearest first (at most `levels`)."""
    out = []
    try:
        if _PROC_DIRECT:
            pid = os.getppid()
            for _ in range(levels):
                if pid <= 1:
                    break
                with open("/proc/%d/cmdline" % pid, "rb") as f:
                    out.append(f.read().replace(b"\0", b" ").decode("utf-8", "replace").strip())
                with open("/proc/%d/stat" % pid, "rb") as f:
                    pid = int(f.read().decode("utf-8", "replace").rsplit(")", 1)[1].split()[1])
            return out
        t, pid = proc_table(), os.getppid()
        for _ in range(levels):
            if pid not in t or pid <= 0:
                break
            out.append(t[pid][3])
            pid = t[pid][0]
    except (OSError, ValueError, IndexError):
        pass
    return out


def parent_agent(levels=8):
    """The agent this command runs under, from its parent processes, or None. For labeling only: an editor's own
    terminal names nobody here (see parent_any_agent for the person's own checks)."""
    try:
        return chain_agent(parent_chain(levels))
    except Exception:
        return None


def parent_any_agent(levels=8):
    """For the person-only checks, which fail closed: the first parent process that is any agent's program, an
    agent's editor included (so its integrated terminal counts as the agent's), or None. Read once per process."""
    key = ("any", os.getpid(), parent_chain)
    if key not in _DETECTED:
        try:
            _DETECTED[key] = next((a for a in (agent_in(x) for x in parent_chain(levels)) if a), None)
        except Exception:
            _DETECTED[key] = None
    return _DETECTED[key]


def env_agent(env=None):
    """The agent named by the documented markers in an environment, or None. When markers of two agents are there
    (one agent started inside another), the nearest agent among the parent processes decides."""
    env = os.environ if env is None else env
    found = []
    for k, a in AGENT_ENV:
        if env.get(k) and k not in AGENT_WEAK_ENV and a not in found:
            found.append(a)
    for k in AGENT_NAMED_ENV:
        a = agent_name(env.get(k)) if env.get(k) else None
        if a and a not in found:
            found.append(a)
    if not found and any(env.get(k) for k in AGENT_WEAK_ENV) and any(env.get(k) for k in AGENT_STRONG_CLAUDE):
        found.append("claude")
    if len(found) > 1:
        near = parent_agent_cached()
        if near in found:
            return near
    return found[0] if found else None


def any_agent_env(env=None):
    """Whether an agent's marker is set at all (also one that names no agent): for the person's own checks."""
    env = os.environ if env is None else env
    return bool(any(env.get(k) for k, _ in AGENT_ENV) or any(env.get(k) for k in AGENT_ANY_ENV) or
                any(env.get(k) for k in AGENT_NAMED_ENV) or env_agent(env))


def infer_owner(env=None):
    env = os.environ if env is None else env
    if env.get("STUDIO_LOCK_OWNER"):
        return env["STUDIO_LOCK_OWNER"]
    try:
        folder = os.path.basename(os.getcwd().rstrip("/\\")).lower() or "home"
    except OSError:
        folder = "home"
    agent = env_agent(env) or parent_agent_cached()
    return "%s@%s" % (agent, folder) if agent else folder


def learned_v4(owner, task_type, job, cmd_key, crowded=None):
    """What the history says this job costs, from the most specific match with 3 or more clean runs: the command
    fingerprint, then the job name, then this owner's jobs of this type. Memory is a high quantile of the peaks (the
    90th percentile of the last 10) with a safety margin; minutes are the median, from runs alone or crowded to match
    the moment when there are enough of those. None when nothing matches."""
    learn = learned_stats().get("learn", {})
    labels = (["this exact command"] if cmd_key else []) + ["this job", "this owner's %s jobs" % task_type]
    for label, key in zip(labels, learn_keys(owner, task_type, job, cmd_key)):
        rows = learn.get(key, [])
        mems = [r[0] for r in rows if r[0] is not None][-10:]
        if len(mems) < 3:
            continue
        cores = [r[1] for r in rows if r[1] is not None][-10:]
        mins = [r[2] for r in rows if r[2] is not None]
        clean = [r[2] for r in rows if r[2] is not None and len(r) > 7 and r[7] is not False]
        mins = clean if len(clean) >= 3 else mins      # run times from runs nobody disturbed, when there are enough
        near = [r[2] for r in rows if r[2] is not None and r[3] is crowded and (len(r) < 8 or r[7] is not False)] \
            if crowded is not None else []
        mins = (near if len(near) >= 3 else mins)[-10:]
        return {"mem_gb": max(0.5, math.ceil((quantile(mems, 0.9) * 1.15 + 0.25) * 2) / 2),
                "cpu": max(1, int(math.ceil(quantile(cores, 0.5)))) if cores else None,
                "gpu": any((r[4] or 0) >= 50 for r in rows[-10:]),
                "minutes": round(quantile(mins, 0.5), 1) if len(mins) >= 3 else None,
                "basis": "the learned peak of %d runs of %s" % (len(mems), label)}
    return None


def type_default(task_type, m):
    """A type's default (cores, memory GB, graphics), scaled down on machines with 16 GB or less."""
    cpu, mem, gpu = TYPES.get(task_type, TYPES["other"])
    if m["memory_gb"] <= 16:
        mem = max(1.0, round(mem * m["memory_gb"] / 16, 1))
    return cpu, mem, gpu


def job_cost_v4(cfg, owner, task_type, job, names, cpu=None, mem=None, gpu=False, cmd_key=None, command=None):
    m = machine(cfg, v4=True)
    d_cpu, d_mem, d_gpu = type_default(task_type, m)
    got = learned_v4(owner, task_type, job, cmd_key)
    src, basis = "default", "the default for %s jobs" % task_type
    if got:
        src, basis = "measured", got["basis"]
        d_mem, d_cpu, d_gpu = got["mem_gb"], got["cpu"] or d_cpu, d_gpu or got["gpu"]
    if uses_daemon(command or str(job).split()):       # daemons hide work outside the job: never below the default
        t_cpu, t_mem, _ = type_default(task_type, m)
        if d_mem < t_mem or d_cpu < t_cpu:
            d_mem, d_cpu = max(d_mem, t_mem), max(d_cpu, t_cpu)
            basis += ", raised to the %s default because it uses a shared daemon" % task_type
    if cpu is not None or mem is not None or gpu:
        src, basis = "given", "what the agent asked for"
    named_gpu = any((cfg["resources"].get(n) or {}).get("gpu") for n in names)
    disk, disk_basis = learned_disk(owner, task_type, job, cmd_key)
    g_gb, g_basis = learned_gpu(owner, task_type, job, cmd_key)
    out = {"cpu": min(m["cores"], max(1, int(cpu if cpu is not None else d_cpu))),
           "mem_gb": min(m["budget_memory_gb"], max(0.5, float(mem if mem is not None else d_mem))),
           "gpu": bool(gpu or d_gpu or named_gpu or (g_gb or 0) >= 0.25), "source": src, "basis": basis,
           "disk_gb": disk, "disk_basis": disk_basis}
    if g_basis == "multi":
        out["gpu_multi"] = True
    elif g_gb and g_gb >= 0.25 and out["gpu"]:          # a learned graphics need: booked on one card, shared
        out.update(gpu_gb=g_gb, gpu_basis=g_basis)
    return out


# ================================================================ Studio Lock 4: desktop, clipboard and ports
# Any job can name these without setting them up. `desktop` is the mouse, keyboard and screen (computer-use and
# browser agents fight over them); `clipboard` is the clipboard; `port-3000` is network port 3000 (worktrees share
# ports, so two dev servers collide). One job at a time each. A port also counts as taken when something already
# listens on it.

BUILTIN = {"desktop": "The mouse, keyboard and screen, for computer-use and browser agents.",
           "clipboard": "The clipboard.",
           "encoder": "The graphics card's video encoders (NVENC and similar): shared up to how many there are."}


def port_of(name):
    m = re.match(r"^port-(\d{1,5})$", name or "")
    return int(m.group(1)) if m and 0 < int(m.group(1)) < 65536 else None


def port_listening(port):
    for host in ("127.0.0.1", "::1"):
        try:
            with socket.create_connection((host, port), timeout=0.2):
                return True
        except OSError:
            continue
    return False


PRESENT_IDLE_SECONDS = 300
PRESENCE_CACHE_SECONDS = 15


def presence(b):
    """Is the person at the computer? {"state": active|away|unknown, "idle_seconds", "why"}. Signals, read only and
    never stored beyond this present/away flag and its reason: keyboard and mouse idle time (Windows, macOS, Linux
    desktops that report it to logind), a full-screen app, game or presentation (Windows), the camera or microphone
    in use (Windows; Linux, best effort; not on macOS, where that needs special permission). While a job holds the
    desktop, input may be the agent's own, so it reads unknown. `presence off` turns it off. A change is never written
    to the audit log or the history (that would be a timeline of the person): presence.json keeps only the current
    value."""
    h = next((h for h in b["holds"] if "desktop" in (h.get("resources") or [])), None)
    if h:
        return {"state": "unknown", "idle_seconds": None,
                "why": "%s holds the desktop, so mouse and keyboard input may be the agent's" % h.get("owner")}
    pr = load_priorities()
    if setting("presence", pr) == "off":
        return {"state": "unknown", "idle_seconds": None, "why": "presence is off (`studio_lock presence on`)"}
    c = _read_json(path("presence.json"), {}) or {}
    if c.get("host") == socket.gethostname() and 0 <= time.time() - float(c.get("t") or 0) < PRESENCE_CACHE_SECONDS:
        return {"state": c.get("state"), "idle_seconds": None, "why": c.get("why")}
    idle, here = None, []
    for fn in (_idle_seconds, _screen_busy, _av_in_use):
        try:
            got = fn()
        except Exception:                               # one unreadable signal never hides the others
            continue
        if fn is _idle_seconds:
            idle = got
            if got is not None and got < PRESENT_IDLE_SECONDS:
                here.append("keyboard or mouse used in the last 5 minutes")
        else:
            here += got or []
    state = "active" if here else "away" if idle is not None else "unknown"
    why = "; ".join(here) or ("no keyboard or mouse for 5 minutes" if idle is not None else "this system doesn't say")
    try:                                                # only the current value: never a timeline of the person
        write_json(path("presence.json"), {"t": time.time(), "host": socket.gethostname(), "state": state,
                                           "why": why})
    except OSError:
        pass
    return {"state": state, "idle_seconds": round(idle) if idle is not None else None, "why": why}


def _fake_presence():
    """Tests pin the readings with STUDIO_LOCK_FAKE_LIVE; then presence reads only its "idle=" (seconds), if any."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_LIVE")
    if fake is None:
        return False, None
    d = dict(p.split("=") for p in fake.split(",") if "=" in p)
    return True, float(d["idle"]) if "idle" in d else None


def _idle_seconds():
    """Seconds since the last keyboard or mouse input, or None where the system doesn't say."""
    fake, idle = _fake_presence()
    if fake:
        return idle
    if IS_WIN:
        import ctypes

        class LII(ctypes.Structure):
            _fields_ = [("cbSize", ctypes.c_uint), ("dwTime", ctypes.c_uint)]
        li = LII()
        li.cbSize = ctypes.sizeof(li)
        if ctypes.windll.user32.GetLastInputInfo(ctypes.byref(li)):
            return ((ctypes.windll.kernel32.GetTickCount() - li.dwTime) & 0xFFFFFFFF) / 1000.0
        return None
    if sys.platform == "darwin":
        out = subprocess.run([shutil.which("ioreg") or "/usr/sbin/ioreg", "-c", "IOHIDSystem", "-d", "4"],
                             capture_output=True, text=True, timeout=5).stdout
        m = re.search(r'"HIDIdleTime" = (\d+)', out)
        return int(m.group(1)) / 1e9 if m else None
    lc = shutil.which("loginctl")                       # Linux: desktops that keep logind's idle hint
    if not lc:
        return None
    best = None
    for line in subprocess.run([lc, "list-sessions", "--no-legend"], capture_output=True, text=True,
                               timeout=5).stdout.splitlines():
        f = line.split()
        if len(f) < 2 or not f[1].isdigit() or int(f[1]) != os.getuid():
            continue
        p = dict(x.split("=", 1) for x in subprocess.run(
            [lc, "show-session", f[0], "-p", "Type", "-p", "IdleHint", "-p", "IdleSinceHint"], capture_output=True,
            text=True, timeout=5).stdout.splitlines() if "=" in x)
        since = int(p.get("IdleSinceHint") or 0)
        if p.get("Type") not in ("x11", "wayland", "mir") or since <= 0:
            continue                                    # not a desktop, or one that never sets the hint
        idle = max(0.0, time.time() - since / 1e6) if p.get("IdleHint") == "yes" else 0.0
        best = idle if best is None else min(best, idle)
    return best


def _screen_busy():
    """Windows: a full-screen app, game or presentation is on."""
    if not IS_WIN or _fake_presence()[0]:
        return []
    import ctypes
    st = ctypes.c_int(0)
    if ctypes.windll.shell32.SHQueryUserNotificationState(ctypes.byref(st)) == 0 and st.value in (2, 3, 4):
        return ["a full-screen app, game or presentation is on"]
    return []


def _av_in_use():
    """The camera or microphone in use, where that can be read without special permission."""
    out = []
    if _fake_presence()[0]:
        return out
    if IS_WIN:
        import winreg
        base = r"Software\Microsoft\Windows\CurrentVersion\CapabilityAccessManager\ConsentStore"
        for cap, name in (("webcam", "camera"), ("microphone", "microphone")):
            try:
                with winreg.OpenKey(winreg.HKEY_CURRENT_USER, base + "\\" + cap) as k:
                    if _win_cap_in_use(winreg, k, True):
                        out.append("the %s is in use" % name)
            except OSError:
                continue
    elif sys.platform.startswith("linux"):
        import glob
        cam = False
        for d in os.listdir("/proc") if glob.glob("/dev/video*") else ():   # no camera device: nothing to walk
            if cam or not d.isdigit():
                continue
            try:
                cam = any(os.readlink("/proc/%s/fd/%s" % (d, fd)).startswith("/dev/video")
                          for fd in os.listdir("/proc/%s/fd" % d))
            except OSError:
                continue
        if cam:
            out.append("the camera is in use")
        for st in glob.glob("/proc/asound/card*/pcm*c/sub*/status"):
            try:
                with open(st) as f:
                    if "RUNNING" in f.read():
                        out.append("the microphone is in use")
                        break
            except OSError:
                continue
    return out


def _win_cap_in_use(winreg, key, top):
    """A ConsentStore key: some app has the device open (it started using it and hasn't stopped)."""
    i = 0
    while True:
        try:
            name = winreg.EnumKey(key, i)
        except OSError:
            return False
        i += 1
        try:
            with winreg.OpenKey(key, name) as k:
                if top and name == "NonPackaged":
                    if _win_cap_in_use(winreg, k, False):
                        return True
                    continue
                if winreg.QueryValueEx(k, "LastUsedTimeStart")[0] and not winreg.QueryValueEx(k, "LastUsedTimeStop")[0]:
                    return True
        except OSError:
            continue


# ================================================================ Studio Lock 4: why a job failed
# When a run ends badly, the tail of its output is matched against a small table, and the answer says why in plain
# words, what else was running, and what to do next. An adb device that says "offline" is marked down.

EXPLAIN = (
    ("out_of_memory", r"out ?of ?memory|outofmemoryerror|java heap space|cannot allocate memory|\benomem\b|"
                      r"memoryerror|heap out of memory|bad_alloc", "it ran out of memory"),
    ("port_in_use", r"address already in use|eaddrinuse|port \d+ is (already )?in use|"
                    r"only one usage of each socket address", "a network port it needs is already taken"),
    ("device", r"device (?:'[^']*' )?(?:offline|not found)|no devices/emulators found|install_failed_\w+|"
               r"device unauthorized", "the phone or emulator wasn't usable"),
    ("disk_full", r"no space left on device|\benospc\b|not enough space on the disk|disk (is )?full",
     "the disk is full"),
)


def explain_failure(code, tail, others, names, cfg, may_mark=True):
    """{"why_code", "why", "next", "evidence", "down"} for a failed run, or None when nothing matches."""
    text = (tail or b"")[-16384:].decode("utf-8", "replace")
    low = text.lower()
    hit = None
    for why_code, rx, why in EXPLAIN:
        m = re.search(rx, low)
        if m:
            line = low[:m.end()].rsplit("\n", 1)[-1] + low[m.end():].split("\n", 1)[0]
            hit = {"why_code": why_code, "why": why, "evidence": line.strip()[:160], "down": []}
            break
    if hit is None and code in (-9, 137):
        hit = {"why_code": "killed", "why": "it was killed (signal 9), most often by the system when memory runs out",
               "evidence": "exit %d" % code, "down": []}
    if hit is None:
        return None
    w = hit["why_code"]
    if w in ("out_of_memory", "killed"):
        big = sorted(others, key=lambda h: -float(h.get("mem_gb") or 0))[:3]
        if big:
            hit["why"] += "; running at the same time: " + ", ".join(
                "%s %r (%.0f GB)" % (h.get("owner"), h.get("job"), float(h.get("mem_gb") or 0)) for h in big)
            hit["next"] = ("Retry when those end (about %s). Studio Lock books more memory for it next time." %
                           min(ends_at(h) for h in big))
        else:
            hit["next"] = "Retry; Studio Lock books more memory for it next time. Close large apps if it fails again."
    elif w == "port_in_use":
        m = re.search(r"(?:port|:)\s*(\d{2,5})\b", hit["evidence"])
        hit["next"] = ("Stop whatever holds the port or use another one. Name the port as a resource (for example "
                       "`run port-%s -- ...`) so jobs take turns." % (m.group(1) if m else "3000"))
    elif w == "device":
        hit["next"] = "Check the cable or restart the emulator, then run it again."
        if "offline" in low and may_mark:               # only once adb itself no longer lists the device
            res = cfg.get("resources") or {}
            for n, e in sorted(res.items()):
                if e.get("adb_serial") and (n in names or e["adb_serial"].lower() in low) \
                        and device_connected(e) is False:
                    mark(n, "adb says the device is offline")
                    hit["down"].append(n)
            if hit["down"]:
                hit["next"] += " Marked %s down; run `studio_lock up %s` once it works." % (
                    ", ".join(hit["down"]), hit["down"][0])
    elif w == "disk_full":
        try:
            free = shutil.disk_usage(os.getcwd()).free / 2 ** 30
            hit["next"] = "Free some disk space (%.1f GB free here now), then run it again." % free
        except OSError:
            hit["next"] = "Free some disk space, then run it again."
    return hit


# ================================================================ Studio Lock 4: sweep (report only)
# What is left running or left behind that nobody seems to need: agent sessions and test workers whose parent is
# gone, shared daemons and what they hold, and stale lock files from crashed processes. Studio Lock stops nothing
# here; the person picks.

LEFTOVER_RE = re.compile(r"jest-worker|vitest|tinypool|playwright|--headless|remote-debugging-port|esbuild --service|"
                         r"gradleworkermain|tsserver|mcp-server|-mcp\b")


BROWSERS = re.compile(r"(^|[\\/\s])(chrome|chromium|chromium-browser|google-chrome|msedge|microsoft-edge|"
                      r"headless_shell|chrome-headless-shell|firefox)(\.exe)?(\s|$)")
DEV_SERVERS = {"node", "bun", "deno", "python", "python3", "ruby", "php", "java", "dotnet", "uvicorn", "gunicorn",
               "vite", "next-server", "hugo", "jekyll", "rails", "flask", "esbuild", "webpack", "wrangler", "workerd"}


def leaks(t=None):
    """Known leftover kinds Studio Lock can see, with their memory, for the person to pick from (nothing here is ever
    stopped): dev servers listening that an agent started (or whose parent is gone), idle local model servers,
    browser trees started by an agent or running headless, booted phone emulators and iOS Simulators, and agent
    sessions that outlived their terminal."""
    t = t or proc_table()
    if not t:
        return []
    agents = {p for p, r in t.items() if agent_in(r[3])}
    under = set().union(*[subtree(t, a) for a in agents]) - agents     # Windows: subtree checks start times

    def gone_parent(p):
        pp = t[p][0]
        if pp in (0, 1) or pp not in t:
            return True
        if IS_WIN:                                      # Windows reuses ids: a "parent" started later is not it
            a, b = pid_start(p), pid_start(pp)
            return a is not None and b is not None and b > a
        return False

    def mem(p):
        tree = subtree(t, p)
        got = [(_win_rss(x) if IS_WIN else t[x][2]) for x in tree]
        return round(sum(g or 0.0 for g in got), 2)

    def prog(p):
        return program(t[p][3]).lower().replace(".exe", "")
    out, seen = [], set()
    cands = {p for p in under | {p for p in t if gone_parent(p)} if prog(p) in DEV_SERVERS or tool_of(t[p][3])}
    net = tcp_info(cands) or {}
    for p in sorted(cands):
        tool = tool_of(t[p][3], (net.get(p) or {}).get("listen") or ())
        model = tool and tool["category"] in ("llm", "image", "audio", "3d")
        if p in seen or (daemon_name(t[p][3]) and not model) or not (net.get(p) or {}).get("listen"):
            continue
        if t[p][0] in cands and (net.get(t[p][0]) or {}).get("listen"):
            continue                                    # its parent is listed already
        ports = sorted(net[p]["listen"])[:4]
        if model:
            if net[p]["conn"]:
                continue                                # serving a request now: not a leftover
            cmd = tool.get("unload") or tool.get("stop")
            out.append({"class": "idle model server", "pid": p, "what": "%s on port %s" % (tool["friendly"], ", ".join(
                map(str, ports))), "memory_gb": mem(p), "note": "no request open now; its own command frees it: %s" % (
                " ".join(cmd).replace("{model}", "MODEL")) if cmd else "no request open now; stop it from its own "
                "window or menu if nothing needs it"})
        elif p in under or gone_parent(p):
            out.append({"class": "dev server", "pid": p, "what": "%s listening on port %s" % (prog(p), ", ".join(
                map(str, ports))), "memory_gb": mem(p), "note": "started by an agent" if p in under else
                "its parent is gone"})
        seen |= subtree(t, p)
    for p, r in sorted(t.items()):
        if p in seen or not BROWSERS.search(r[3].lower()) or (r[0] in t and BROWSERS.search(t[r[0]][3].lower())):
            continue                                    # only the root of each browser tree
        text = full_command(p) or r[3]
        if p in under or "--headless" in text or "--remote-debugging-port" in text:
            seen |= subtree(t, p)
            out.append({"class": "browser", "pid": p, "what": "%s (%d processes)%s" % (prog(p), len(subtree(t, p)),
                        ", headless" if "--headless" in text else ""), "memory_gb": mem(p),
                        "note": "started by an agent" if p in under else "an automated browser; close it if no agent "
                        "uses it"})
    for p, r in sorted(t.items()):                      # booted phone emulators and iOS Simulators: heavy while up
        kind, low = daemon_name(r[3]), r[3].lower()
        if p in seen or kind not in EMULATOR_DAEMONS:
            continue
        if kind == "simulator" and "launchd_sim" not in low:
            continue                                    # each booted Simulator's root is its own launchd_sim
        if kind == "emulator" and daemon_name((t.get(r[0]) or [0, 0, 0, ""])[3]) == kind:
            continue                                    # only the root of each emulator
        tree = subtree(t, p)
        seen |= tree
        if kind == "emulator":
            avd = re.search(r"-avd\s+(\S+)", r[3])
            what, note = "Android emulator%s" % (" " + avd.group(1) if avd else ""), (
                "uses this memory while it runs; if no agent is testing on it, close its window or run "
                "`adb -s SERIAL emu kill` (the serial is in `adb devices`)")
        else:
            udid = re.search(r"devices/([0-9a-f-]{36})", low)
            what, note = "iOS Simulator%s" % (" " + udid.group(1).upper() if udid else ""), (
                "uses this memory while it runs; if no agent is testing on it, run `xcrun simctl shutdown %s`" % (
                    udid.group(1).upper() if udid else "DEVICE"))
        out.append({"class": "emulator", "pid": p, "what": "%s (%d processes)" % (what, len(tree)),
                    "memory_gb": mem(p), "note": note})
    for p in sorted(agents):                            # best effort: desktop apps (no terminal) are left out
        if gone_parent(p) and p not in seen and not re.search(r"\.app/|anthropicclaude|windowsapps|program files",
                                                              t[p][3].lower()):
            out.append({"class": "session", "pid": p, "what": "%s session" % agent_in(t[p][3]), "memory_gb": mem(p),
                        "note": "its terminal is gone; end it if you don't use it any more"})
    return out


def sweep(as_json=False):
    t = proc_table()
    booked = set()
    try:
        booked = {int(h.get(k)) for h in load_board()["holds"] for k in ("pid", "runner_pid")
                  if str(h.get(k)).isdigit()}
    except BoardError:
        pass
    found = []
    for pid, (ppid, _, rss, text) in sorted((k, r[:4]) for k, r in t.items()):
        if pid in booked or pid == os.getpid():
            continue
        orphan = ppid in (0, 1) or ppid not in t
        d = daemon_name(text)
        if d:
            found.append({"kind": "daemon", "pid": pid, "what": text[:100], "memory_gb": rss and round(rss, 1),
                          "note": "a shared %s daemon; it is meant to stay between jobs" % d})
        elif orphan and (agent_in(text) or LEFTOVER_RE.search(text.lower())):
            found.append({"kind": "orphan", "pid": pid, "what": text[:100], "memory_gb": rss and round(rss, 1),
                          "note": "its parent is gone; if no agent needs it, stop it yourself"})
    for x in leftovers_now():
        found.append({"kind": "leftover", "pid": x["pid"], "what": "%s (left by %s %r)" % (
            x.get("program"), x.get("owner"), x.get("job")), "memory_gb": None,
            "note": "waiting to see if idle (idle %.0f min); Studio Lock stops it once idle long enough" %
                    float(x.get("idle_minutes") or 0)})
    locks = [board_path() + ".lock"] + [os.path.join(home_dir(), "locks", f) for f in
                                        (os.listdir(os.path.join(home_dir(), "locks"))
                                         if os.path.isdir(os.path.join(home_dir(), "locks")) else [])]
    git_lock = os.path.join(os.getcwd(), ".git", "index.lock")
    for lp in locks + [git_lock]:
        try:
            age = (time.time() - os.path.getmtime(lp)) / 60
            with open(lp, encoding="utf-8", errors="replace") as f:
                body = f.read(4096)
        except OSError:
            continue
        m = re.search(r'"pid"\s*:\s*(\d+)', body) or re.match(r"\s*(\d+)\s", body)
        dead = m is not None and not pid_alive(int(m.group(1)))
        stale = dead or (lp == git_lock and age > 10 and not any("git" == os.path.basename(
            (r[3].split() or ["?"])[0]).lower().replace(".exe", "") for r in t.values()))
        if stale:
            found.append({"kind": "lock", "pid": None, "what": lp, "memory_gb": None,
                          "note": "left by a process that is gone (%.0f min old); delete it if nothing is running"
                                  % age})
    known = {f["pid"] for f in found}
    try:
        for x in leaks(t):
            if x["pid"] not in known:
                found.append({"kind": "leak", "pid": x["pid"], "what": "%s: %s" % (x["class"], x["what"]),
                              "memory_gb": x["memory_gb"], "note": x["note"], "class": x["class"]})
    except Exception as e:
        log_event("leaks_skipped", why="%s: %s" % (type(e).__name__, e))
    if as_json:
        print(json.dumps({"studio_lock": __version__, "found": found, "stopped": []}, indent=1))
        return 0
    print("Studio Lock sweep (report only; nothing was stopped or deleted)")
    for f in found:
        print("  %-7s %-7s %-60s %s" % (f["kind"], f["pid"] or "", f["what"][:60],
                                        ("%.1f GB, " % f["memory_gb"] if f["memory_gb"] else "") + f["note"]))
    if not found:
        print("  nothing left behind")
    return 0


# ================================================================ Studio Lock 4: output for agents, and `run`

OUT = {"json": False}


def say(text, **data):
    """One line for the agent. Every line says what to do next. With --json: one JSON object per line."""
    if OUT["json"]:
        print(json.dumps(dict({"studio_lock": __version__, "message": text}, **data)))
    else:
        print("studio_lock: " + text)
    sys.stdout.flush()


SECRET_RES = [re.compile(x[5:]) if x.startswith("(?-i)") else re.compile(x, re.I) for x in (   # every repeat is
    #                                                     bounded: linear time on any text; (?-i): case counts
    #                                                     the one list for job names, logs, the dashboard and setup
    r"()-----BEGIN [A-Z0-9 ]{0,40}PRIVATE KEY-----[\s\S]{0,20000}?-----END [A-Z0-9 ]{0,40}PRIVATE KEY-----",
    r"(\"(?:[^\"\n]{0,80}(?:token|secret|passw|api[_-]?key|apikey|credential|authori[sz]ation|bearer|cookie|"
    r"private[_-]?key|access[_-]?key|session[_-]?(?:id|key|token|secret))[^\"\n]{0,80}|[^\"\n]{0,80}[_-](?:key|pass)"
    r"|pass|passphrase|session|sessionid)\"\s*:\s*)\"(?:[^\"\\\n]|\\.){1,4000}\"",   # "OPENAI_KEY": "...", "pass": "..."
    r"(\"--?[\w-]{0,40}(?:token|secret|key|password|pass|auth(?!or))[\w-]{0,40}\"\s*,\s*)\"(?:[^\"\\\n]|\\.)*\"",
    r"(\"-[pka]\"\s*,\s*)\"(?:[^\"\\\n]|\\.)*\"",        # ["-p", "..."] in a JSON argument list
    r"((?<![\w-])(?:proxy-)?authori[sz]ation[\"']?\s*[:=]\s*[\"']?(?:(?:basic|bearer|token|digest|negotiate|"
    r"aws4-hmac-sha256)\s+)?)[^\s\"']+",
    r"(bearer\s+)[^\s\"']+", r"(://)[^/\s:@\"']{0,200}:[^/\s@\"']+(?=@)",
    r"((?<![\w-])basic\s+)(?=[^\s\"']*[0-9+/=!@#$%^&*])[^\s\"']{8,}",   # basic dXNlcjpwdw== (never "basic usage")
    r"(?-i)((?<![\w-])(?:[A-Z0-9]+_){0,8}[A-Z0-9]*(?:TOKEN|SECRET|PASSWORD|PASSPHRASE|PASSWD|KEY|CREDENTIALS?|PWD)"
    r"(?:_[A-Z0-9]+){0,8}\s+)(?![-$%])[^\s\"']+",     # setx DB_PASSWORD X, set -x HF_TOKEN X: an ALL_CAPS name
    r"(?-i)((?<![\w./-])(?:[a-z0-9]+_){1,8}[a-z0-9]*(?:token|secret|password|passphrase|passwd|key|credentials?)"
    r"(?:_[a-z0-9]+){0,8}\s+|(?<![\w./-])(?:token|secret|password|passphrase|key|credentials?)(?:_[a-z0-9]+){1,8}"
    r"\s+)(?![-$%])[^\s\"']+",                        # aws_secret_access_key X, hf_token X: a snake_case name
    r"((?<!\S)-U\s+[^\s%\"']+%)[^\s\"']+", r"((?<!\S)-u\s+[^\s,:\"']+,)[^\s\"']+",   # smbclient -U u%pw; lftp -u u,pw
    r"((?<![\w-])(?:set-)?cookie\s*:\s*)[^\"'\n]+",
    r"((?<![\w-])(?:--?pass(?:phrase|word)?(?:[=:]\s*|\s+)|(?:[a-z0-9]+_){0,8}pass(?:word|phrase)?=))[^\s&\"']+",
    r"((?<![\w-])--?pw(?:[=:]\s*|\s+))[^\s&\"']+",
    r"((?<![\w-])--?[\w-]{0,40}?(?:token|secret|passw(?:or)?d|pwd|api[_-]?key|apikey|auth(?!or)|credential|"
    r"private[_-]?key|key|otp(?![a-z]))[\w-]{0,40}(?:[=:]\s*|\s+)[\"']?)[^\s&\"',]+",   # a flag: --token X, --otp X
    r"((?:^|(?<=[\s,;{(?&\"':/]))[\w.-]{0,40}?(?:token|secret|passw(?:or)?d|api[_-]?key|apikey|auth(?!or)|"
    r"credential|private[_-]?key|[_-]key)[\w.-]{0,40}[\"']?\s*[:=]\s*[\"']?(?:(?:basic|bearer|token|digest)\s+)?)"
    r"[^\s\"',;&]{2,}",                                    # an assignment: API_KEY=X, x-auth-token: X, _authToken=X
    r"((?:^|(?<=[\s,;{(?&\"':/]))(?:[A-Za-z0-9]+_){0,8}(?:pass|passwd|password|passphrase|pwd|secret|token|key)"
    r"(?:_[A-Za-z0-9]+){0,8}\s*=\s*[\"']?)[^\s\"',;&]{2,}",   # PASS=X, key=X (whole names: never BYPASS=, monkey=)
    r"([?&](?:key|sig|signature|access_token|token|auth|code|api_key|apikey)=)[^&\s\"'#]+",
    r"()\b(?:AKIA|ASIA)[A-Z0-9]{16}\b", r"()\bAIza[0-9A-Za-z_-]{30,}",
    r"()\b(?:sk|pk|rk|ghp|gho|ghs|ghu|github_pat|xox[abprs]|glpat|hf|npm)[-_][\w#-]{8,}",
    r"()\beyJ[\w-]{6,}\.[\w-]{6,}\.[\w-]{6,}", r"()https://hooks\.slack\.com/services/[\w/]+",
    r"()https://(?:[\w-]+\.)?discord(?:app)?\.com/api/webhooks/[\w/-]+",
    r"()[\w+/=#.-]{32,}")]
MYSQL_RE = re.compile(r"(?<![\w-])(?:mysql\w*|mariadb\w*)(?![\w-])", re.I)
MYSQL_PASSWORD_RE = re.compile(r"((?<!\S)-p)(?=[^\s*])\S+")      # mysql -pPASSWORD (the password glued on)
SSHPASS_RE = re.compile(r"(?<![\w-])sshpass(?![\w-])", re.I)
SSHPASS_PASSWORD_RE = re.compile(r"((?<!\S)-p\s*)(?=[^\s*])\S+")  # sshpass -p PASSWORD (or -pPASSWORD)
TOOL_SECRET_FLAGS = [(re.compile(t, re.I), re.compile(f)) for t, f in (   # flags that mean "password" for one tool
    (r"(?<![\w-])(?:curl|wget|http)(?![\w-])", r"((?<!\S)(?:-u|--user|--password)(?:\s+|=))(?=[^\s*])\S+"),
    (r"(?<![\w-])(?:docker|podman|helm)(?![\w-])", r"((?<![\w-])login\b[^&|;]*?\s-p\s*)(?=[^\s*])\S+"),
    (r"(?<![\w-])redis-cli(?![\w-])", r"((?<!\S)-a\s+)(?=[^\s*])\S+"),
    (r"(?<![\w-])ssh-keygen(?![\w-])", r"((?<!\S)-[NP]\s+)(?=[^\s*])\S+"),
    (r"(?<![\w-])gh\s+secret\s+set\b", r"((?<!\S)(?:--body|-b)(?:\s+|=))(?=[^\s*])\S+"))]
REDACT_MAX = 2000
JOB_MAX = 200


NAME_BREAKS = re.compile(r"[._/\\-]")
NAME_PART = re.compile(r"^(?:[a-z0-9#]*|[A-Za-z][a-z0-9#]*(?:[A-Z][a-z0-9#]+)*|[A-Z]{1,12}[0-9]{0,4}|[^\W\d_]+)$")
#                         lowercase words, a ClassName or camelCase name, a short all-caps name (a user's JDOE), or a
#                         word in another script (Zoë, 李)


def _long(m, names):
    """The long-string rule. With `names` (fingerprints and learning keys), a file or class name such as
    test_payment_gateway_v#.py or com.b7collective.ReaderTest is kept when each of its parts between ".", "_" and
    "/" is shorter than the rule's 32 characters and reads like a name (lowercase words, or a ClassName), so
    different test files don't all become ***. A key broken up by "/" or "." (wJalrXUtnFEMI/K7MDENG/bPxRfiCY...)
    mixes cases and digits inside its parts: still ***."""
    w = m.group(0)
    if names and NAME_BREAKS.search(w) and all(len(x) < 32 and NAME_PART.match(x) for x in NAME_BREAKS.split(w)):
        return w
    return "***"


def _hide(m):
    """A match's prefix, then *** (in quotes when the secret was a quoted string)."""
    rest = m.group(0)[len(m.group(1) or ""):]
    return (m.group(1) or "") + ('"***"' if rest.startswith('"') and rest.endswith('"') and len(rest) > 1 else
                                 "***") + ("@" if rest.endswith("@") else "")


def redact(text, names=False, limit=REDACT_MAX):
    """Text with anything that looks like a secret replaced by ***: Studio Lock's one set of rules, for job names,
    logs, the dashboard, a phone and setup's diffs alike. A token after "Bearer" or an Authorization header, a
    password in a URL, the value of a secret-named flag, assignment or JSON key, mysql's -pPASSWORD, sshpass's -p
    PASSWORD, well-known key prefixes (sk-, ghp_, hf_, npm_, AIza, AKIA), JWTs, webhook URLs, private key blocks, and
    any long unbroken string (with `names`, not a file, path or class name: see _long). Prose stays as it is ("the
    token limit", "author: ..."). Text is cut to `limit` first (None: never), so this stays fast."""
    text = str(text or "")
    if limit is not None:
        text = text[:limit]
    for rx in SECRET_RES[:-1]:
        text = rx.sub(_hide, text)
    text = SECRET_RES[-1].sub(lambda m: _long(m, names), text)
    if MYSQL_RE.search(text):
        text = MYSQL_PASSWORD_RE.sub(r"\1***", text)
    if SSHPASS_RE.search(text):
        text = SSHPASS_PASSWORD_RE.sub(r"\1***", text)
    for tool, flag in TOOL_SECRET_FLAGS:
        if tool.search(text):
            text = flag.sub(r"\1***", text)
    return text


def zero_flags(a, command):
    """Fill in what `run` wasn't told: owner, type, job name, minutes. Returns the command's fingerprint."""
    cmd_key = cmd_fingerprint(command)
    a.owner = a.owner or infer_owner()
    if not a.task_type:                                 # v3 callers who name the job keep v3's default type
        a.task_type = infer_type(command) if v4_owner(a.owner) or not (a.job or a.minutes) else "other"
    if not a.job:                                       # the fingerprint itself stays exact (it matches the kit's)
        a.job = redact(cmd_key or " ".join(command)[:80], names=bool(cmd_key))
    if a.minutes is None:
        got = learned_v4(a.owner, a.task_type, a.job, cmd_key) if v4_owner(a.owner) else None
        if not got:
            k = planner_knowledge()
            mins, _, src = k.minutes(fingerprint(a.owner, a.task_type, a.job), a.owner, a.task_type, None)
            a.minutes = mins if src.startswith("learned") else TYPE_MINUTES.get(a.task_type, 15)
        else:
            a.minutes = got["minutes"] or TYPE_MINUTES.get(a.task_type, 15)
        a.minutes = min(MAX_HOLD_MINUTES, max(1.0, round(a.minutes, 1)))
    return cmd_key


def job_extra(a):
    """What a job's own flags add to its queue entry and booking (milestone 3)."""
    night = getattr(a, "overnight", False)
    return {"level": getattr(a, "priority", None), "ready_by": getattr(a, "ready_by", None),
            "lane": "overnight" if night else None, "pausable": True if night or getattr(a, "pausable", False)
            else None, "agent_info": agent_info(a.owner, own=True, a=a)}


def run_info(a, h, cmd_key):
    """What run_watched is told about a booked job, the same for `run` and a ticket's runner."""
    return {"owner": a.owner, "job": a.job, "hold": h["id"], "gpu": h.get("gpu"), "gpu_card": h.get("gpu_card"),
            "sample_gpu": gpu_worth_sampling(a.owner, a.task_type, a.job, cmd_key)}


def run_command(cfg, a, command):
    try:
        cmd_key = zero_flags(a, command)
        encoder_auto(a, command)
        v4 = v4_owner(a.owner)
        ticket = getattr(a, "ticket", False)
        if live_ticket(a.owner, command):               # its ticket waits or runs: never a second copy
            return BUSY
        if ticket and os.environ.pop("STUDIO_LOCK_WSL_BUSY", ""):   # WSL: the Windows side already said busy
            start_ticket(cfg, a, command, cmd_key, busy_why="the computer is busy (see above)")
            return BUSY
        h = claim(cfg, a.owner, a.job, a.minutes, os.getpid(), a.task_type, a.resources, a.cpu, a.mem, a.gpu,
                  0 if ticket else a.wait, via="run", cmd_key=cmd_key, command=command, extra=job_extra(a),
                  quiet_busy=ticket)
        if not h and ticket:
            start_ticket(cfg, a, command, cmd_key, busy_why=LAST_BUSY["why"])
            return BUSY
    except (SystemExit, KeyboardInterrupt):
        raise
    except BoardError as e:
        if e.kind != "disk":
            raise
        if glass_busy():
            return BUSY
        why = str(e)                                    # a full disk: the job runs unbooked, as for any trouble
        say("ran unbooked because %s. Your command runs now without a booking." % why, state="ran_unbooked", why=why)
        try:
            return subprocess.call(command, env=job_env(), **({} if IS_WIN else {"preexec_fn": _job_preexec}))
        except OSError as e2:
            say("the command could not start (%s). Check the command and run it again." % e2, state="not_started")
            return 127
    except Exception as e:                              # Studio Lock's own trouble never stops the job
        if glass_busy():
            return BUSY
        why = "%s: %s" % (type(e).__name__, e)
        try:
            log_event("ran_unbooked", owner=a.owner, job=a.job, why=why)
        except Exception:
            pass
        say("ran unbooked because Studio Lock hit an error (%s). Your command runs now without a booking." % why,
            state="ran_unbooked", why=why)
        try:
            return subprocess.call(command, env=job_env(), **({} if IS_WIN else {"preexec_fn": _job_preexec}))
        except OSError as e2:
            say("the command could not start (%s). Check the command and run it again." % e2, state="not_started")
            return 127
    if not h:
        return BUSY
    if lockdown():                                      # the glass broke just as it was booked: it never starts
        release(a.owner, h["id"], outcome="stopped", quiet=True, extra={"why": "break_glass", "learn": False})
        say("BUSY, %s. Nothing ran; don't run it again until they do." % lockdown_refusal(), state="stopped",
            exit_code=BUSY)
        return BUSY
    w, wtext = width_note(cfg, h, a.owner, a.job, command) if v4 else (None, "")
    say("booked %d core%s, %.1f GB%s for %r (booking %s, owner %s). Running it now; nothing to do until it ends.%s"
        % (asked_cpu(h), "" if asked_cpu(h) == 1 else "s", h["mem_gb"], ", graphics" if h["gpu"] else "", a.job,
           h["id"], a.owner, wtext), state="booked", booking=h["id"], owner=a.owner, job=a.job, type=a.task_type,
        cpu=asked_cpu(h), mem_gb=h["mem_gb"], gpu=h["gpu"], expected_minutes=a.minutes, basis=h.get("cost_basis"),
        width=w["set"] if w else None)
    info = run_info(a, h, cmd_key)
    code, measured, outcome, t0 = None, None, "stopped", time.time()
    try:
        code, measured = run_watched(command, v4=v4, info=info, on_start=lambda pid: note_job(h["id"], pid, info.get("token")),
                                     on_end=lambda: note_job_done(h["id"]),
                                     width=w)
        outcome = "ok" if code == 0 else "failed"
        return code
    except OSError as e:
        say("the command could not start (%s). Check the command and run it again." % e, state="not_started")
        code, outcome = 127, "failed"
        return 127
    finally:
        release_lease(w)
        finish_run(cfg, a, h, code, measured, outcome, info, time.time() - t0)


def note_job(hold_id, pid, token=None):
    """The booking learns its job's process and marker token (the memory guard and stuck-job checks look at that
    tree; the token proves which processes are the job's)."""
    try:
        with BoardLock(wait=10):
            b = load_board()
            for x in b["holds"]:
                if x.get("id") == hold_id:
                    ps = pid_start(pid)
                    if not x.get("runner_pid"):         # "pid" is what v3 and the kit check: the job, not this
                        x.update(runner_pid=x.get("pid"), runner_start=x.get("pid_start"))   # run (as tickets do)
                    x.update(job_pid=pid, job_pid_start=ps, job_token=token, pid=pid, pid_start=ps)
            save_board(b)
    except BoardError:
        pass


def note_job_done(hold_id):
    """The job ended: the booking's "pid" goes back to its run or runner, which still measures, cleans up and
    releases it, so v3 and the kit (which check only "pid") never clear it as stale in between."""
    try:
        with BoardLock(wait=10):
            b = load_board()
            for x in b["holds"]:
                if x.get("id") == hold_id and x.get("runner_pid"):
                    x.update(pid=x["runner_pid"], pid_start=x.get("runner_start"))
            save_board(b)
    except BoardError:
        pass


def finish_run(cfg, a, h, code, measured, outcome, info, seconds):
    """Explain, release and report. Nothing in here can change the job's exit code."""
    hit = None
    if code not in (0, None, 127):
        try:
            b = load_board()
            others = [x for x in b["holds"] if x.get("id") != h["id"]]
            hit = explain_failure(code, info.get("tail"), others, a.resources, cfg, may_mark=v4_owner(a.owner))
        except Exception as e:
            log_event("explain_skipped", why="%s: %s" % (type(e).__name__, e))
    ld = lockdown()
    if ld and code not in (0, None) and (parse_time(ld.get("since")) or now()) >= (parse_time(h.get("started"))
                                                                               or now()):
        hit = {"why_code": "break_glass", "why": "the person at the computer broke the glass and stopped every job",
               "evidence": "break the glass", "next": "don't run it again until they run `studio_lock restore`",
               "down": None}
    extra = {"why": hit["why_code"]} if hit else {}
    try:                                                # a board trouble here never changes the job's exit code
        release(a.owner, h["id"], outcome=outcome, exit_code=code, measured=measured, extra=extra, quiet=True)
    except Exception as e:
        log_event("release_skipped", why="%s: %s" % (type(e).__name__, e), owner=a.owner, hold=h["id"])
    tm, why_tm = LAST_TIMING.pop(h["id"], (None, None))
    info["timing"], info["timing_why"] = tm, why_tm
    tmx = {"timing": tm, "timing_why": why_tm} if tm else {}
    tmtext = " Timing: %s%s." % (tm, " (%s)" % why_tm if why_tm else "") if tm else ""
    if v4_owner(a.owner):
        guard_tick(force=True)                          # jobs paused to make room for this one resume now
    try:
        waiting = [c for c in info.get("cleanup") or [] if c[2] == "waiting"]
        kept = [c for c in info.get("cleanup") or [] if c[2] != "waiting"]
        if waiting or kept:
            idle = float(cfg.get("leftover_idle_minutes", LEFTOVER_IDLE_MINUTES))
            bits = (["%d process(es) it left running (%s) are stopped only after %.0f idle minutes (no processor, "
                     "network or child activity)" % (len(waiting), ", ".join("%d %s" % (p, w) for p, w, _ in
                                                                             waiting[:5]), idle)] if waiting else []) \
                + (["kept %s" % ", ".join("%d (%s)" % (p, why[6:]) for p, _, why in kept[:5])] if kept else [])
            say("cleanup: %s. Nothing to do." % "; ".join(bits), state="cleanup",
                waiting=[c[0] for c in waiting], kept=[c[0] for c in kept])
        mins = round(seconds / 60, 1)
        if code == 0:
            say("%r finished (exit 0) in %s min; its booking is released.%s Nothing else to do." % (a.job, mins, tmtext),
                state="finished", exit_code=0, minutes=mins, owner=a.owner, booking=h["id"], **tmx)
        elif hit:
            say("%r failed (exit %s). Why: %s (\"%s\"). Next: %s" % (a.job, code, hit["why"], hit["evidence"],
                                                                     hit["next"]),
                state="failed", exit_code=code, minutes=mins, why=hit["why_code"], explanation=hit["why"],
                evidence=hit["evidence"], next=hit["next"], marked_down=hit["down"], **tmx)
        elif code is not None:
            say("%r failed (exit %s) after %s min; its booking is released. Next: read the error in the output "
                "above, fix it, and run it again." % (a.job, code, mins), state="failed", exit_code=code,
                minutes=mins, **tmx)
    except Exception as e:
        log_event("report_skipped", why="%s: %s" % (type(e).__name__, e))
    return hit


# ================================================================ Studio Lock 4: priorities
# Auto (the default) ranks waiting jobs by a score of a few plain factors, explained per job the way Slurm's sprio
# does: how long it has waited, whether an agent is blocked on it, short jobs first, tests first (bad news early),
# fair share per owner over the week, "ready by" times, and what the person's nudges taught. The person's own values
# (Low, Normal, High, Urgent) for a job, an owner, a type of job, hours of the day, or jobs close to their ready-by
# time add to the score. "My order" uses only the person's values and the moves of their nudges (not what nudges taught), then first come. Fair turns still come
# first (a job that has waited 30 minutes keeps its place, whatever the priorities), overnight jobs come last, and
# nothing here ever stops a running job (pausing for urgent work: see "urgent work first").
#
# Who may raise a priority. Agents run as the same user as the person, so no file or flag can be truly secret from
# them. Studio Lock makes raising one something an agent can't do through any normal command or by accident:
#   1. An agent can only lower its own job (--priority low or normal). High and Urgent on a command line are refused.
#   2. Every person setting (`priority set`, `nudge`, `mode`, `stuck-after`) asks for a word that Studio Lock shows
#      on this computer's own terminal and reads back from that terminal itself (/dev/tty, or the Windows console),
#      never from the command line, the environment or standard input. It is refused at once inside an agent (an
#      agent's environment variables, or an agent among the parent processes), when standard input isn't a
#      terminal, or when this isn't the terminal's foreground job; nobody answering within 60 seconds refuses too.
#   3. The settings live in priorities.json, signed (HMAC-SHA256) with person.key, a random key readable only by this
#      user (0600). A file edited by hand or by an agent's file tool fails the check and is ignored as a whole, and
#      status says so.
# A program set on getting around it (one that reads person.key, or types into a terminal it drives itself) could
# still do so: this keeps honest agents honest and makes every change visible; it is not a wall against hostile
# software running as you.

LEVELS = ("low", "normal", "high", "urgent")
AGENT_LEVELS = ("low", "normal")
LEVEL_POINTS = {"low": -20.0, "normal": 0.0, "high": 20.0, "urgent": 50.0}
LEVEL_WEIGHT = {"low": 0.5, "normal": 1.0, "high": 2.5, "urgent": 6.0}     # for the planner's weighted waiting
NUDGE_HALF_LIFE_DAYS = 5.0      # a nudge counts half after 5 days, about a tenth after two weeks
NUDGE_KEEP_DAYS = 21
NUDGE_CAP = 1.5                 # the learned strength of any (owner, type, time of day) stays within this
NUDGE_POINTS = 4.0              # points per unit of strength; a job gets at most 6 points either way from nudges
PIN_HOURS = 24                  # "this one before that one" holds for a day
CONFIRM_WORDS = ("amber", "basil", "cedar", "delta", "ember", "fable", "grove", "harbor", "indigo", "juniper",
                 "kettle", "lantern", "meadow", "nectar", "orchid", "pepper", "quartz", "river", "saffron", "timber",
                 "umber", "violet", "willow", "zephyr")


def _canon(data):
    return json.dumps(data, sort_keys=True, separators=(",", ":")).encode("utf-8")


def person_path(name):
    """The person's files sit beside the board, so pointing STUDIO_LOCK_HOME somewhere new doesn't give an agent a
    settings file of its own for the same board."""
    return os.path.join(os.path.dirname(os.path.abspath(board_path())), name)


def person_key(create=False):
    p = person_path("person.key")
    try:
        with open(p, "rb") as f:
            return f.read().strip() or None
    except OSError:
        if not create:
            return None
    os.makedirs(os.path.dirname(p), exist_ok=True)
    try:
        fd = os.open(p, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
        with os.fdopen(fd, "wb") as f:
            f.write(secrets.token_hex(32).encode("ascii"))
    except FileExistsError:
        pass
    return person_key()


def load_priorities():
    """{"data": the person's settings, "ignored": why the file was ignored, or None}."""
    import hmac
    try:
        with open(person_path("priorities.json"), encoding="utf-8") as f:
            raw = json.load(f)
    except FileNotFoundError:
        return {"data": {}, "ignored": None}
    except (OSError, ValueError):
        raw = None
    data, key = (raw or {}).get("data") if isinstance(raw, dict) else None, person_key()
    if isinstance(data, dict) and key and hmac.compare_digest(
            str(raw.get("sig")), hmac.new(key, _canon(data), "sha256").hexdigest()):
        return {"data": data, "ignored": None}
    return {"data": {}, "ignored": "priorities.json was changed outside Studio Lock, so it is ignored (Auto, no "
                                   "settings of yours). Set them again with `studio_lock priority` in your own "
                                   "terminal."}


class _PrioritiesLock(BoardLock):
    def __enter__(self):
        try:
            return super().__enter__()
        except BoardError as e:
            raise BoardError(str(e).replace("the board", "the priorities file"), e.kind)


def priorities_lock():
    """Held over every read, change and save of priorities.json, so two changes at once both count."""
    return _PrioritiesLock(person_path("priorities.json") + ".lock", wait=15)


def save_priorities(data):
    import hmac
    key = person_key(create=True)
    write_json(person_path("priorities.json"), {"data": data, "sig": hmac.new(key, _canon(data), "sha256").hexdigest()})


def agent_here():
    """The agent this command runs inside (from its environment or its parent processes), or None. A marker that
    names no agent (or a person's terminal an agent's editor marks) still counts: the person's checks fail closed."""
    weak = next((a for k, a in AGENT_ENV if k in AGENT_WEAK_ENV and os.environ.get(k)), None)
    return detected_agent()[0] or weak or parent_any_agent() or ("an agent" if any_agent_env() else None)


def person_confirms(what, tty="/dev/tty", seconds=60, check_terminal=True, does="changes priorities"):
    """(True, None) once the person typed the shown word at this computer's own terminal, else (False, why). `does`
    names what only the person may do, for the refusal."""
    agent = agent_here()
    if agent:
        return False, ("this runs inside an agent (%s), and only the person at this computer %s. Run it in your own "
                       "terminal, outside any agent or its editor (an editor's built-in terminal counts as the "
                       "agent's)" % (agent, does))
    if check_terminal and not (_tty(sys.stdin) and (not IS_WIN or _win_console_in())):
        return False, "it has to be typed in your own terminal (standard input isn't one)"
    word = secrets.choice(CONFIRM_WORDS)
    prompt = "Studio Lock: %s.\nType %s and press Enter to confirm you are the person at this computer: " % (
        what, word)
    try:
        got = _ask_console(prompt, seconds) if IS_WIN else _ask_tty(prompt, seconds, tty, check_terminal)
    except (OSError, ImportError, ValueError):
        got = None
    if got is None:
        return False, "no answer from this computer's own terminal (in the foreground, within %d seconds)" % seconds
    if got.strip().lower() != word:
        return False, "the word didn't match"
    remember_owner_file()                               # only the person's own confirmed commands set it
    return True, None


def _ask_tty(prompt, seconds, tty, check_terminal, stop=None):
    """A line typed at this terminal within `seconds` (in the foreground, with check_terminal), or None; also None
    as soon as `stop` (an Event) is set."""
    import select
    fd = os.open(tty, os.O_RDWR | getattr(os, "O_NOCTTY", 0))
    try:
        if check_terminal and (not os.isatty(fd) or os.tcgetpgrp(fd) != os.getpgrp()):
            return None
        os.write(fd, prompt.encode("utf-8"))
        buf, end = b"", time.time() + seconds
        while b"\n" not in buf and time.time() < end and not (stop and stop.is_set()):
            if not select.select([fd], [], [], max(0.0, min(0.3, end - time.time())))[0]:
                continue
            chunk = os.read(fd, 256)
            if not chunk:
                break
            buf += chunk
        if b"\n" not in buf:
            os.write(fd, b"\n")
            return None
        return buf.split(b"\n")[0].decode("utf-8", "replace")
    finally:
        os.close(fd)


def _win_console_in():
    """Windows: is standard input a real console? (NUL also reads as a terminal there.)"""
    try:
        import ctypes
        import msvcrt
        mode = ctypes.c_ulong(0)
        return bool(ctypes.windll.kernel32.GetConsoleMode(msvcrt.get_osfhandle(sys.stdin.fileno()),
                                                          ctypes.byref(mode)))
    except (OSError, AttributeError, ValueError, ImportError):
        return False


def _ask_console(prompt, seconds, stop=None):
    import msvcrt
    with open("CONOUT$", "w", encoding="utf-8", errors="replace") as out:
        out.write(prompt)
        out.flush()
        got, end = "", time.time() + seconds
        while time.time() < end and not (stop and stop.is_set()):
            if not msvcrt.kbhit():
                time.sleep(0.05)
                continue
            ch = msvcrt.getwch()
            if ch in "\r\n":
                out.write("\n")
                return got
            if ch == "\x03":
                break
            got = got[:-1] if ch == "\b" else got + ch
            msvcrt.putwch(ch)
        out.write("\n")
    return None


def handle(q):
    """A short name for a waiting job that the person can type: its ticket id, else q plus 6 letters. It includes
    when the job joined the line, so an agent that copies another's owner and job name never gets its name."""
    import hashlib
    return q.get("ticket") or "q" + hashlib.sha1(("%s\n%s\n%s" % (q.get("owner"), q.get("job"), queued_at(q))).encode(
        "utf-8", "replace")).hexdigest()[:6]


def hour_bucket(t=None):
    return ("night", "morning", "afternoon", "evening")[(t or now()).hour // 6]


def _hours_match(span, hour):
    try:
        a, b = [int(x) % 24 for x in str(span).split("-")]
    except ValueError:
        return False
    return a <= hour < b if a < b else (hour >= a or hour < b)


READY_BY_WHY = "close to its ready-by time, set by you"


def level_of(q, pr):
    """(level, where it came from) for a waiting job or booking. The most specific setting wins: the person's for
    this job; its agent's own (Low or Normal only); the person's for jobs within an hour of their ready-by time; for
    the owner; for the type of job; for the hour of the day."""
    d = (pr or {}).get("data") or {}
    jobs = d.get("jobs") or {}
    for key in (q.get("ticket"), handle(q)):           # never the job's name: an agent chooses that
        if key and jobs.get(key) in LEVELS:
            return jobs[key], "this job, set by you"
    if q.get("level") == "low":
        return "low", "set by its agent"
    rb = parse_time(q.get("ready_by"))
    if rb and d.get("ready_by") in LEVELS and (
            (rb - now()).total_seconds() / 60 - float(q.get("expected_minutes") or 0)) < 60:
        return LEVELS[min(LEVELS.index(d["ready_by"]), LEVELS.index("high"))], READY_BY_WHY   # an agent picks the
        #                                                                       time: never Urgent from that alone
    for kind, val in (("owners", q.get("owner")), ("types", q.get("type"))):
        lvl = (d.get(kind) or {}).get(val)
        if lvl in LEVELS:
            return lvl, "%s %s, set by you" % (kind[:-1], val)
    for span, lvl in sorted((d.get("hours") or {}).items()):
        if lvl in LEVELS and _hours_match(span, now().hour):
            return lvl, "hours %s, set by you" % span
    return "normal", None


def nudge_strengths(data):
    """Bounded Bradley-Terry strengths per (owner, type, time of day), fit to the person's recent nudges. Each nudge
    "A before B" is one pairwise lesson; older lessons count less (half-life 5 days) and drop after 3 weeks; a mild
    pull toward 0 and a cap keep every strength small."""
    lessons = []
    for n in data.get("nudges") or []:
        age = minutes_since(n.get("time"))
        if age is not None and age <= NUDGE_KEEP_DAYS * 1440 and n.get("a") and n.get("b"):
            lessons.append(("|".join(n["a"]), "|".join(n["b"]), 0.5 ** (age / 1440 / NUDGE_HALF_LIFE_DAYS)))
    theta = {}
    for _ in range(30 if lessons else 0):
        grad = {}
        for a, b, w in lessons:
            p = 1.0 / (1.0 + math.exp(theta.get(b, 0.0) - theta.get(a, 0.0)))
            grad[a] = grad.get(a, 0.0) + w * (1 - p)
            grad[b] = grad.get(b, 0.0) - w * (1 - p)
        for x in set(theta) | set(grad):
            v = theta.get(x, 0.0)
            theta[x] = max(-NUDGE_CAP, min(NUDGE_CAP, v + 0.5 * (grad.get(x, 0.0) - 0.3 * v)))
    return theta


def rule_offers(data):
    """Three or more nudges the same way (one owner, or one type of job, before another) and none the other way."""
    counts = {}
    for n in data.get("nudges") or []:
        if (minutes_since(n.get("time")) or 1e9) > NUDGE_KEEP_DAYS * 1440:
            continue
        for i, kind in ((0, "owner"), (1, "type")):
            a, b = n["a"][i], n["b"][i]
            if a != b:
                counts[(kind, a, b)] = counts.get((kind, a, b), 0) + 1
    return [{"key": "%s|%s|%s" % (kind, a, b), "kind": kind, "first": a, "then": b, "times": c,
             "text": "you moved %s %s's jobs ahead of %s's %d times. To make it a rule, run in your own terminal: "
                     "studio_lock priority set %s %s high" % (kind, a, b, c, kind, a)}
            for (kind, a, b), c in sorted(counts.items()) if c >= 3 and not counts.get((kind, b, a))]


def week_hours():
    """Hours each owner held bookings over the last 7 days (refreshed at most every 10 minutes)."""
    p = path("fairshare.json")
    try:
        with open(p, encoding="utf-8") as f:
            d = json.load(f)
        if (minutes_since(d.get("time")) or 99) < 10:
            return d["hours"]
    except (OSError, ValueError, KeyError, TypeError):
        pass
    try:
        hours = {o: v["hours"] for o, v in week().get("owners", {}).items()}
        write_json(p, {"time": iso(), "hours": hours})
        return hours
    except Exception:
        return {}


def score_parts(q, pr, k, hours, theta, auto=True):
    """[(why, points)] for one waiting job."""
    parts, owner = [], q.get("owner")
    lvl, src = level_of(q, pr)
    if lvl != "normal":
        parts.append(("%s (%s)" % (lvl.capitalize(), src), LEVEL_POINTS[lvl]))
    if not auto:
        return parts
    waited = minutes_since(queued_at(q)) or 0.0
    if waited >= 1:
        parts.append(("waiting %d min" % waited, min(7.5, 0.25 * waited)))
    if q.get("waiting_on_purpose"):
        parts.append(("blocks an agent", 5.0))
    mins = float(q.get("expected_minutes") or 15)
    if mins < 30:
        parts.append(("short, about %s" % fmt_minutes(mins), 3.0 * (1 - mins / 30)))
    if q.get("type") == "test":
        fp = k.fail_rate(fingerprint(owner, "test", q.get("job"))) if k else FAIL_PRIOR[0] / sum(FAIL_PRIOR)
        parts.append(("a test that %s, so the news should come early" % ("often fails" if fp >= 0.3 else
                                                                          "may fail"), 1 + 2 * fp))
    if hours and len(hours) > 1:
        avg = sum(hours.values()) / len(hours)
        pts = max(-3.0, min(3.0, 3.0 * (1 - float(hours.get(owner, 0)) / avg))) if avg > 0.1 else 0.0
        if abs(pts) >= 0.5:
            parts.append(("%s used %s than most this week" % (owner, "less" if pts > 0 else "more"), pts))
    rb = parse_time(q.get("ready_by"))
    if rb:
        slack = (rb - now()).total_seconds() / 60 - mins
        pts = 6.0 if slack <= 0 else 6.0 * (1 - slack / 120) if slack < 120 else 0.0
        if pts > 0:
            parts.append(("ready by %s" % rb.strftime("%H:%M"), pts))
    th = theta.get("%s|%s|%s" % (owner, q.get("type") or "other", hour_bucket()), 0.0)
    if abs(th) >= 0.05:
        parts.append(("from your nudges (%s, %s jobs, %s)" % (owner, q.get("type") or "other", hour_bucket()),
                      max(-6.0, min(6.0, NUDGE_POINTS * th))))
    return parts


def explain(parts):
    return ", ".join(w if w.startswith("a fair turn") else "%s (%+.1f)" % (w, p) for w, p in parts
                     if abs(p) >= 0.05 or w.startswith("a fair turn")) or "nothing stands out"


def ranked(queue, pr, k=None, hours=None):
    """[[entry, score, parts]], first in line first. Fair turns (30 minutes waited) first, oldest first; then
    everything but the overnight lane; then the score (Auto) or the person's values (My order); then first come."""
    auto = (pr or {}).get("data", {}).get("mode", "auto") == "auto"
    theta = nudge_strengths(pr["data"]) if auto and pr else {}
    rows = []
    for q in queue:
        parts = score_parts(q, pr, k, hours, theta, auto)
        rows.append([q, sum(p for _, p in parts), parts])
    by = {handle(r[0]): r for r in rows}
    for pin in (pr or {}).get("data", {}).get("pins") or []:
        a, b = by.get(pin.get("a")), by.get(pin.get("b"))
        if a and b and a is not b and (minutes_since(pin.get("time")) or 1e9) < PIN_HOURS * 60 and a[1] <= b[1]:
            lift = b[1] - a[1] + 0.5
            a[1] += lift
            a[2].append(("moved ahead of %s %r by you" % (b[0].get("owner"), b[0].get("job")), lift))

    mine = (pr or {}).get("data", {}).get("order") if not auto else None
    pos = {k: i for i, k in enumerate(mine.get("keys") or [])} if isinstance(mine, dict) else {}
    place = {id(r[0]): -pos.get(h, len(pos)) for h, r in by.items()}   # My order: the person's dragged order,
    #                                                                     within the same level (levels stay theirs)

    def key(r):
        waited = minutes_since(queued_at(r[0])) or 0.0
        night = r[0].get("lane") == "overnight"
        elder = not night and waited >= FAIR_AFTER_MINUTES
        return (elder, waited if elder else 0.0, not night, r[1], place.get(id(r[0]), 0), waited)
    out = sorted(rows, key=key, reverse=True)
    for r in out:
        if key(r)[0]:                                   # first in line because of the wait, whatever the score
            r[2].append(("a fair turn: it has waited over %d min, so it keeps its place" % FAIR_AFTER_MINUTES, 0.0))
    return out


def active(q):
    age = awake_minutes_since(q.get("seen"), q.get("seen_clock"))
    return age is not None and age < PLANNER_ACTIVE_MINUTES


def rank_refusal(b, me, m, k, pr, pres, lv, mode, hours):
    """Why a job ranked ahead of this one, whose agent is still there, goes first: it could start now, but not
    next to this one. The queue decides the order, not whoever asks first."""
    key = (me["owner"], me["job"], me["ticket"]) if me.get("ticket") else (me["owner"], me["job"])
    others = [q for q in b["queue"] if active(q) and not same(q, key)]
    if not others or is_light({"cpu": asked_cpu(me), "mem_gb": float(me["mem_gb"]), "gpu": me["gpu"]}):
        return None                                     # light jobs never wait for the line, as with fair turns
    mem = sum(counted_mem(h, m.get("beside"), me) for h in b["holds"])
    gpu = any(gpu_exclusive(h) for h in b["holds"])
    taken = {n for h in b["holds"] for n in one_at_a_time(h.get("resources"), m)} | set(b["down"])
    for q, sc, parts in ranked(others + [me], pr, k, hours):
        if q is me:
            return None
        if q.get("lane") == "overnight" and overnight_refusal(b, pres, lv, mode):
            continue
        qm, qr, qres = float(q.get("mem_gb") or 0), one_at_a_time(q.get("resources"), m), q.get("resources") or []
        qc = {"cpu": asked_cpu(q), "mem_gb": qm, "gpu": bool(q.get("gpu")), "source": "its booking",
              "gpu_gb": q.get("gpu_gb"), "gpu_shared": q.get("gpu_shared")}
        qkey = (q.get("owner"), q.get("job"), q["ticket"]) if q.get("ticket") else (q.get("owner"), q.get("job"))
        if (mem + qm > m["budget_memory_gb"] + 1e-9 or (gpu_exclusive(q) and gpu) or qr & taken
                or refusal_v4(b, qkey, qc, sorted(qres), lv, {}, mode, m, m.get("beside"))):
            continue                                    # it can't start now anyway (mode, load, memory, devices)
        if (mem + qm + float(me["mem_gb"]) > m["budget_memory_gb"] + 1e-9 or (q.get("gpu") and me["gpu"] and (
                gpu_exclusive(q) or gpu_exclusive(me)))
                or qr & set(me["resources"])):
            return "waiting behind %s (%r), ahead in line: %s" % (q.get("owner"), q.get("job"), explain(parts))
    return None


# ================================================================ Studio Lock 4: the overnight lane
# Jobs marked --overnight start only while the person is away (no keyboard or mouse for 5 minutes, where the system
# says) or, where it can't say, while the computer is idle (no daytime job running, processor under 25%). An overnight
# job starts only when no overnight job that is still running started in the last 10 minutes, so the lane never starts
# several at once, and it stops starting new ones as soon as the person is back. A job that started keeps running.

OVERNIGHT_STAGGER_MINUTES = 10
IDLE_CPU_PERCENT = 25


def not_away(b, pres, lv):
    """Why the person (or their work) may still need the computer, or None when they're away or it's idle. One small
    place, so later signals (camera or microphone in use, a full-screen app, screen sharing) slot in here."""
    state = (pres or {}).get("state")
    if state == "active":
        return "you are at the computer"
    if state == "away":
        return None
    day = next((h for h in b["holds"] if h.get("lane") != "overnight"), None)
    if day:
        return "the computer isn't idle (%s is running %r)" % (day["owner"], day["job"])
    if lv.get("cpu") is None or lv["cpu"] > IDLE_CPU_PERCENT:
        return "the computer isn't idle (processor at %s)" % (
            "an unknown load" if lv.get("cpu") is None else "%.0f%%" % lv["cpu"])
    return None


def overnight_refusal(b, pres, lv, mode):
    if mode["mode"] != "normal":
        return "overnight lane: the person at this computer set it to %s" % mode["mode"]
    why = not_away(b, pres, lv)
    if why:
        return "overnight lane: waits until you are away or the computer is idle (%s)" % why
    last = [awake_minutes_since(h.get("started"), h.get("clock")) for h in b["holds"] if h.get("lane") == "overnight"]
    last = [x for x in last if x is not None and x < OVERNIGHT_STAGGER_MINUTES]
    if last:
        return "overnight lane: one start every %d minutes, so they never start all at once; the next in about %s" % (
            OVERNIGHT_STAGGER_MINUTES, fmt_minutes(max(1, OVERNIGHT_STAGGER_MINUTES - min(last))))
    return None


# ================================================================ Studio Lock 4: stuck jobs
# A booking whose job tree used almost no processor (under 2% of one core) for "stuck_minutes" (config, default 20)
# is flagged as likely stuck: often an agent waiting on a question. Studio Lock never stops it. After the person's
# own timeout (`priority stuck-after MINUTES`), the next job may start beside it: its memory then counts as what it
# really uses, not what it booked. Readings are taken at most once a minute per booking, whenever anyone books or
# asks for the status.

STUCK_MINUTES = 20
IDLE_CORES = 0.02


def note_activity(b):
    due = [h for h in b["holds"] if h.get("host") in (None, socket.gethostname()) and not h.get("stand_in")
           and ((minutes_since((h.get("cpu_seen") or [0, None])[1]) or 99) >= 1)]
    if not due:
        return
    t = proc_table()
    for h in due:
        try:
            root = int(h.get("job_pid") or h["pid"])
        except (KeyError, TypeError, ValueError):
            continue
        if root not in t:
            continue
        tree = subtree(t, root) - ({root} if h.get("via") in ("run", "ticket") and not h.get("job_pid") else set())
        cpu = tree_cpu(t, tree)
        if cpu is None:
            continue
        prev = h.get("cpu_seen")
        if prev and parse_time(prev[1]):
            secs = max(1.0, (now() - parse_time(prev[1])).total_seconds())
            if cpu - float(prev[0]) > IDLE_CORES * secs:
                h.pop("idle_since", None)
                h.pop("idle_clock", None)
            elif "idle_since" not in h:
                h.update(idle_since=prev[1], idle_clock=clock_stamp())
        h["cpu_seen"] = [round(cpu, 2), iso()]
        mem = sum((_win_rss(p) or 0.0) if IS_WIN else (t[p][2] or 0.0) for p in tree)
        h["mem_now_gb"] = round(mem, 2)


def idle_minutes(h):
    return awake_minutes_since(h["idle_since"], h.get("idle_clock")) if h.get("idle_since") else None


def stuck_info(h, cfg, beside=None):
    idle = idle_minutes(h)
    if idle is None or idle < float(cfg.get("stuck_minutes") or STUCK_MINUTES):
        return None
    return {"idle_minutes": round(idle), "start_beside": bool(beside and idle >= float(beside))}


def _key_of(me):
    """The wait key (wait_key) of a job seen as a queue entry or as the (owner, job[, ticket]) tuple."""
    if isinstance(me, dict):
        return wait_key(me)
    if isinstance(me, (tuple, list)) and len(me) >= 2:
        return me[2] if len(me) > 2 and me[2] else "%s\n%s" % (me[0], me[1])
    return None


def counted_mem(h, beside=None, me=None):
    """The memory a booking counts for: what it booked, or, once it has been stuck past the person's timeout, what
    it really uses (never more than it booked). While it is paused for the person's urgent work it counts nothing,
    but only for that urgent job (`me`): for everyone else its room is still taken, since it resumes later."""
    if h.get("paused") == "priority" and (h.get("paused_for") is None or h.get("paused_for") == _key_of(me)):
        return 0.0
    mem = float(h.get("mem_gb") or 0)
    idle = idle_minutes(h)
    if beside and idle is not None and idle >= float(beside) and h.get("mem_now_gb") is not None:
        return min(mem, max(0.5, float(h["mem_now_gb"])))
    return mem


# ================================================================ Studio Lock 4: tickets and the detached runner
# `start -- CMD`, or `run --ticket -- CMD` when it must wait, returns at once with a ticket. A runner, a Studio Lock
# process of its own, waits for the turn the queue gives it, runs the command in the caller's folder, writes its
# output to the ticket's log, records the result, releases and exits. It starts outside the agent's process group and
# session (POSIX: a new session, then a second fork so it isn't the agent's child; Windows: its own process group,
# out of the agent's job object where Windows allows that, and no window), so it outlives the agent, the agent tool's
# time limit for one call and a lost agent login. The command's environment reaches the runner the way any program
# passes it to a child, in memory: it is never written to the ticket, the log or the history. A runner that dies is
# noticed: its ticket reads "lost", its place in line goes, and its booking ends with its job. The waiting and running
# are one function (run_ticket), so a background service can host it later.

TICKET_RE = re.compile(r"^t[0-9a-f]{8}$")
TICKET_POLL_SECONDS = 6
TICKET_WAIT_SECONDS = 40
TICKET_KEEP_DAYS = 7
TICKET_LIVE = ("waiting", "running")
TICKET_LOG_MAX = 16_000_000     # a ticket's log past this keeps its last 2 MB in ID.log.1 and starts over
TICKET_LOG_KEEP = 2_000_000


def ticket_file(tid, ext="json"):
    if not TICKET_RE.match(str(tid or "")):
        raise ValueError("%r is not a ticket id (they look like t1a2b3c4d)" % tid)
    d = path("tickets")
    os.makedirs(d, exist_ok=True)
    if not IS_WIN:
        try:
            os.chmod(d, 0o700)
        except OSError:
            pass
    return os.path.join(d, "%s.%s" % (tid, ext))


def read_ticket(tid):
    """A ticket, or None. Windows: a file being replaced can't be opened for a moment, so that is retried."""
    for attempt in range(20):
        try:
            with open(ticket_file(tid), encoding="utf-8") as f:
                t = json.load(f)
            if not isinstance(t, dict):
                return None
            t["id"] = tid                               # a damaged ticket reads as lost, never as a crash
            if t.get("state") not in TICKET_LIVE + ("done", "failed", "lost") + TICKET_FINAL:
                t["state"] = "lost"
            return t
        except PermissionError:
            time.sleep(0.05)
        except (OSError, ValueError):
            return None
    return None


TICKET_FINAL = ("stopped", "canceled")


def save_ticket(t):
    """Save a ticket. A ticket stopped by the person or canceled stays so: a runner or the service holding an older
    copy in memory never writes it back to waiting or running."""
    cur = read_ticket(t["id"])
    if cur and cur.get("state") in TICKET_FINAL and t.get("state") != cur["state"]:
        t.update({k: cur.get(k) for k in ("state", "why", "ended")})
    write_json(ticket_file(t["id"]), t)


def save_ticket_final(t, seconds=600):
    """The job's result, saved even through a full disk (retried for up to 10 minutes), so a finished job never reads
    as lost and gets run again."""
    end, pause = time.time() + seconds, 2.0
    while True:
        try:
            return save_ticket(t)
        except OSError as e:
            if time.time() >= end:
                raise
            log_event("ticket_save_retry", ticket=t.get("id"), why="%s: %s" % (type(e).__name__, e))
            time.sleep(pause)
            pause = min(30.0, pause * 2)


TICKET_DONE = ("done", "failed", "lost") + TICKET_FINAL
HEAD_STATE = re.compile(rb'^\{\s*"id"\s*:\s*"t[0-9a-f]{8}"\s*,\s*"state"\s*:\s*"([a-z]+)"')   # how tickets start


def ticket_head_state(tid):
    """A finished ticket's state, read from the first bytes of its file (every ticket starts with its id and state),
    or None: live, or not written that way (then the whole ticket is read)."""
    try:
        with open(ticket_file(tid), "rb") as f:
            m = HEAD_STATE.match(f.read(256))
    except OSError:
        return None
    state = m.group(1).decode("ascii") if m else None
    return state if state in TICKET_DONE else None


def all_tickets(live_only=False):
    """Every ticket, oldest first. live_only: only those still waiting or running (finished ones, told apart by the
    first bytes of their files, aren't read whole)."""
    try:
        names = os.listdir(path("tickets"))
    except OSError:
        return []
    out = [read_ticket(n[:-5]) for n in names if n.endswith(".json") and TICKET_RE.match(n[:-5]) and not
           (live_only and ticket_head_state(n[:-5]))]
    return sorted([t for t in out if t and (not live_only or t.get("state") in TICKET_LIVE)],
                  key=lambda t: t.get("created") or "")


def ticket_check(t):
    """A live ticket whose runner is gone reads "lost" (and stays so)."""
    if not t or t.get("state") not in TICKET_LIVE or t.get("host") not in (None, socket.gethostname()):
        return t
    if t.get("runner_pid"):
        why = proc_gone(t["runner_pid"], t.get("runner_start"))
    else:
        why = "its runner never started" if (minutes_since(t.get("created")) or 0) > 1 else None
    if why:
        job = t.get("job_pid") and not proc_gone(t["job_pid"], t.get("job_pid_start"))
        t.update(state="lost", ended=iso(), why="its runner stopped (%s)%s" % (why, (
            "; its job (process %s) was still running, and Studio Lock never stops it" % t["job_pid"]) if job
            else ""))
        try:
            save_ticket(t)
        except OSError:                                 # a full disk: it reads lost now and is saved next time
            pass
        log_event("ticket_lost", owner=t.get("owner"), job=t.get("job"), ticket=t["id"], why=t["why"])
    return t


TICKET_PRUNE_SECONDS = 3600     # finished tickets past TICKET_KEEP_DAYS are removed at most this often


def prune_tickets():
    stamp = path("tickets.pruned")
    try:
        if -2 <= time.time() - os.path.getmtime(stamp) < TICKET_PRUNE_SECONDS:   # -2: on Windows a file's time can
            return                                      # be a moment ahead of time.time() (as for detect_due)
    except OSError:
        pass
    try:
        with open(stamp, "w"):
            pass
    except OSError:
        pass
    state = {}
    try:
        for n in os.listdir(path("tickets")):
            p = os.path.join(path("tickets"), n)
            tid = n.split(".")[0]
            if tid not in state:                        # once per ticket (its .json, .log, .go ... share it)
                state[tid] = TICKET_RE.match(tid) and (ticket_head_state(tid) or (
                    ticket_check(read_ticket(tid)) or {}).get("state"))   # a dead one reads "lost"
            if state[tid] not in TICKET_LIVE and time.time() - os.path.getmtime(p) > TICKET_KEEP_DAYS * 86400:
                os.remove(p)
    except OSError:
        pass


def command_hash(command, cwd=None):
    """A ticket keeps this (to spot the same command queued twice) and a redacted text to show, never the command
    itself: a command line may hold a token. The runner gets the real one on its own command line."""
    import hashlib
    where = os.path.normcase(os.path.realpath(cwd or os.getcwd()))     # one folder, however it is spelled
    return hashlib.sha256(json.dumps([where, [str(x) for x in command]]).encode("utf-8")).hexdigest()


def live_ticket(owner, command):
    """This owner's ticket for this command in this folder that is still waiting or running, or None."""
    for t in all_tickets(live_only=True):
        if (ticket_check(t) or {}).get("state") in TICKET_LIVE and t.get("owner") == owner and t.get(
                "command_hash") == command_hash(command):
            say("this command is already %s as ticket %s, so no second copy was queued. Next: `studio_lock ticket "
                "status %s --wait 40`." % (t["state"], t["id"], t["id"]), state="ticket", ticket=t["id"],
                ticket_state=t["state"], duplicate=True)
            return t
    return None


def start_ticket(cfg, a, command, cmd_key, busy_why=None):
    """Make a ticket for this job, start its runner, say so. Returns the ticket."""
    if a.minutes is not None and float(a.minutes) > MAX_HOLD_MINUTES:
        sys.exit("studio_lock: a booking is at most %d minutes; split the job" % MAX_HOLD_MINUTES)
    if lockdown():
        why = lockdown_refusal()
        say("BUSY, %s. Nothing was queued. Do other work; ask `studio_lock status` later." % why, state="busy",
            why=why, exit_code=BUSY)
        return None
    try:
        try:
            with BoardLock(path("tickets.lock"), wait=10):  # two starts of one command at once: only one is queued
                return _start_ticket(cfg, a, command, cmd_key, busy_why)
        except BoardError as e:
            if e.kind == "disk":
                raise OSError(errno.ENOSPC, str(e))
            return _start_ticket(cfg, a, command, cmd_key, busy_why)
    except OSError as e:
        why = disk_full_text() if disk_full(e) else "its ticket can't be written (%s)" % e
        say("BUSY, %s. Nothing was queued. Next: run it with `studio_lock run -- ...`, or try again later." % why,
            state="busy", why=why, exit_code=BUSY)
        return None


TICKETS_PER_OWNER = 8           # live (waiting or running) tickets one owner may have
TICKETS_TOTAL = 64              # and everyone together: each is a process of its own


def _start_ticket(cfg, a, command, cmd_key, busy_why):
    cwd = os.getcwd()
    t = live_ticket(a.owner, command)
    if t:
        return t
    live = [x for x in (ticket_check(x) for x in all_tickets(live_only=True)) if x and x.get("state") in TICKET_LIVE]
    mine = [x for x in live if x.get("owner") == a.owner]
    if len(mine) >= TICKETS_PER_OWNER or len(live) >= TICKETS_TOTAL:
        why = ("%s already has %d tickets waiting or running (at most %d)" % (a.owner, len(mine), TICKETS_PER_OWNER)
               if len(mine) >= TICKETS_PER_OWNER else "%d tickets already wait or run on this computer (at most %d)"
               % (len(live), TICKETS_TOTAL))
        say("BUSY, %s. Nothing was queued. Do other work, then try again when one of yours is done (`studio_lock "
            "ticket list`)." % why, state="busy", why=why, exit_code=BUSY)
        log_event("busy", owner=a.owner, job=a.job, why="ticket cap")
        return None
    gpu = bool(a.gpu) or "gpu" in (a.resources or [])
    names = sorted(set(check_name(n) for n in (a.resources or []) if n != "gpu"))
    t = {"id": "t" + secrets.token_hex(4), "state": "waiting", "owner": a.owner, "job": a.job, "type": a.task_type,
         "resources": names, "cpu": a.cpu, "mem": a.mem, "gpu": gpu, "minutes": a.minutes, "cmd_key": cmd_key,
         "command": redact(" ".join(str(x) for x in command))[:300], "command_hash": command_hash(command, cwd),
         "cwd": cwd, "level": getattr(a, "priority", None), "project": project_of(cwd),
         "origin": getattr(a, "origin", None), "agent_info": agent_info(a.owner, own=True, a=a),
         "lane": "overnight" if getattr(a, "overnight", False) else None, "ready_by": getattr(a, "ready_by", None),
         "pausable": bool(getattr(a, "overnight", False) or getattr(a, "pausable", False)),
         "created": iso(), "host": socket.gethostname(), "v": __version__}
    try:                                                # a `run --ticket` just refused keeps its place in line
        with BoardLock():
            b = load_board()
            q = next((q for q in b["queue"] if same(q, (a.owner, a.job))), None)
            if q is not None:
                q["ticket"], t["since"] = t["id"], queued_at(q)
                save_board(b)
    except BoardError:
        pass
    save_ticket(t)
    prune_tickets()
    log_event("ticket", owner=a.owner, job=a.job, ticket=t["id"], lane=t["lane"], level=t["level"],
              project=t.get("project"), wait_id=t["id"], via=t.get("origin") or "ticket",
              **dict(agent_fields(t["agent_info"]),
                     **({"predicted_wait_minutes": round(PLAN_NOTE["wait"], 1)} if PLAN_NOTE.get("wait") else {})))
    try:
        spawn_runner(t, command)
    except OSError as e:
        t.update(state="lost", ended=iso(), why="its runner could not start (%s)" % e)
        save_ticket(t)
        say("the job could not be queued: its runner didn't start (%s). Run it with `studio_lock run -- ...` "
            "instead." % e, state="not_started")
        return t
    lead = "BUSY, %s. " % busy_why if busy_why else ""
    say("%sQueued as ticket %s: it runs by itself when its turn comes, in this folder, with this command; its output "
        "goes to the ticket's log. Don't run the same command again. Next: `studio_lock ticket status %s --wait 40` "
        "(repeat until it's done), and do other work meanwhile." % (lead, t["id"], t["id"]), state="ticket",
        ticket=t["id"], ticket_state="waiting", next="studio_lock ticket status %s --wait 40" % t["id"])
    return t


def append_fd(p):
    """A file descriptor that always writes at the end of the file, even when several processes share it: O_APPEND
    on POSIX; on Windows a handle with only append access (there O_APPEND is emulated per process, so a ticket's job
    and its runner would overwrite each other's lines)."""
    if not IS_WIN:
        return os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    import ctypes
    import msvcrt
    from ctypes import wintypes
    k = ctypes.WinDLL("kernel32", use_last_error=True)
    k.CreateFileW.restype = wintypes.HANDLE
    k.CreateFileW.argtypes = [wintypes.LPCWSTR, wintypes.DWORD, wintypes.DWORD, ctypes.c_void_p, wintypes.DWORD,
                              wintypes.DWORD, wintypes.HANDLE]
    h = k.CreateFileW(p, 0x0004 | 0x0080 | 0x00100000, 0x7, None, 4, 0x80, None)   # append, attributes, sync; open
    if not h or h == wintypes.HANDLE(-1).value:
        raise OSError("can't open %s for appending (error %d)" % (p, ctypes.get_last_error()))
    return msvcrt.open_osfhandle(h, os.O_APPEND | os.O_WRONLY)


def spawn_runner(t, command):
    """Start the ticket's runner, detached from the caller (see the section's notes). The command goes on its
    command line (which survives a restart onto a changed file), never into a file."""
    log = append_fd(ticket_file(t["id"], "log"))
    args = self_command(["_runner", t["id"], "--"] + [str(x) for x in command])
    env = job_env()                                     # the job's environment reaches the runner in memory only
    if os.environ.get("STUDIO_LOCK_UMASK"):
        env["STUDIO_LOCK_UMASK"] = os.environ["STUDIO_LOCK_UMASK"]   # the caller's umask, for the job (runner only)
    try:
        if IS_WIN:
            base = 0x08000000 | 0x00000200              # no window; its own process group (no Ctrl+C from the agent)
            for flags in (base | 0x01000000, base):     # out of the agent's job object, where Windows allows it
                try:
                    subprocess.Popen(args, creationflags=flags, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                     cwd=t["cwd"], env=env, close_fds=True)
                    return
                except OSError:
                    if flags == base:
                        raise
        else:
            env["STUDIO_LOCK_RUNNER_FORK"] = "1"
            p = subprocess.Popen(args, start_new_session=True, stdin=subprocess.DEVNULL, stdout=log, stderr=log,
                                 cwd=t["cwd"], env=env, close_fds=True)
            p.wait(30)                                  # it forks the real runner and returns at once
    finally:
        os.close(log)


def runner_main(tid, command):
    """The `_runner` process: become independent of the caller, then run the ticket."""
    if os.environ.pop("STUDIO_LOCK_RUNNER_FORK", None) and not IS_WIN and os.fork() > 0:
        os._exit(0)                                     # the runner is now nobody's child but the system's
    try:
        sys.stdout.reconfigure(line_buffering=True)
    except (AttributeError, ValueError, OSError):
        pass
    return run_ticket(tid, command)


def run_ticket(tid, command):
    t = read_ticket(tid)
    if not t or t.get("state") not in TICKET_LIVE:
        return 0
    if not command:
        t.update(state="lost", ended=iso(), why="its runner was started without the command")
        save_ticket(t)
        return 1
    me = os.getpid()
    if t.get("runner_pid") not in (None, me, os.getppid()) and not proc_gone(t["runner_pid"], t.get("runner_start")):
        return 0                                        # another runner has it
    if t.get("runner_pid") in (None,) or proc_gone(t["runner_pid"], t.get("runner_start")):
        t.update(runner_pid=me, runner_start=pid_start(me))
        save_ticket(t)
    cfg = load_config(config_path())
    a = argparse.Namespace(owner=t["owner"], job=t["job"], task_type=t["type"], minutes=float(t["minutes"]),
                           resources=t["resources"], cpu=t.get("cpu"), mem=t.get("mem"), gpu=t.get("gpu"))
    v4 = v4_owner(a.owner)
    c = job_cost(cfg, a.owner, a.task_type, a.job, a.resources, a.cpu, a.mem, a.gpu, t.get("cmd_key"), command)
    plan, last = wsl_plan(), None
    t["cost"] = c                                       # the service books with it (it never sees the command)
    save_ticket(t)
    first = not plan                                    # one try of its own first: a job with room starts at once
    while True:
        if os.path.exists(ticket_file(tid, "cancel")):
            return _ticket_canceled(t)
        if (read_ticket(tid) or {}).get("state") == "stopped" or lockdown():
            return _ticket_stopped(t)
        if not plan and not first and bool(t.get("service")) != bool(service_alive()):   # the service decides
            t = read_ticket(tid) or t                                                       # turns while it runs
            t["service"] = bool(service_alive())
            save_ticket(t)
        first = False
        if t.get("service"):
            got = _read_go(tid)
            if got:
                break
            nap(1, float("inf"))
            continue
        if plan:
            code = _ticket_wsl(t, plan, command)
            if code is None:
                plan = None                             # the Windows side can't start: book here, as `run` does
            elif code != BUSY:
                t.update(state="done" if code == 0 else "failed", exit_code=code, ended=iso())
                save_ticket(t)
                return 0
            nap(20, float("inf"))
            continue
        ok, got = ticket_book(t, cfg, c)
        if ok:
            break
        if lockdown():
            return _ticket_stopped(t)
        if reason_changed(last, got):                   # live numbers alone (4.4 GB, then 4.3 GB) are no change
            say("waiting: %s" % got, state="waiting", why=got)
            ticket_note(t, got)
            last = got
        nap(TICKET_POLL_SECONDS + secrets.randbelow(3000) / 1000.0, float("inf"))
    h = got
    if os.path.exists(ticket_file(tid, "cancel")):     # canceled just as its turn came: nothing ran
        release(a.owner, h["id"], outcome="stopped", quiet=True)
        return _ticket_canceled(t)
    if lockdown() or (read_ticket(tid) or {}).get("state") == "stopped":   # the glass broke as its turn came
        release(a.owner, h["id"], outcome="stopped", quiet=True, extra={"why": "break_glass", "learn": False})
        return _ticket_stopped(t)
    log_machine_row(cfg)
    room = {k: v for k, v in room_fields(a.owner, a.job).items() if k not in ("ask_mb", "ask_cores")}
    if c.get("gpu_gb"):
        room["gpu_mem_predicted"] = int(c["gpu_gb"] * 1024)
    log_event("claimed", owner=a.owner, job=a.job, type=a.task_type, resources=a.resources, cpu=c["cpu"],
              mem_gb=c["mem_gb"], gpu=c["gpu"], cost_source=c["source"], hold=h["id"], expected_minutes=a.minutes,
              waited_minutes=round(minutes_since(t.get("since") or t["created"]) or 0, 1), ticket=tid,
              project=t.get("project"), via=t.get("origin") or "ticket",
              **agent_fields(t.get("agent_info") or agent_info(a.owner)),
              **dict(room, **({"cmd_key": t["cmd_key"]} if t.get("cmd_key") else {})))
    t.update(state="running", hold=h["id"], started=iso(), why=None)
    save_ticket(t)
    w, wtext = width_note(cfg, h, a.owner, a.job, command) if v4 else (None, "")
    say("started %r (booking %s).%s" % (a.job, h["id"], wtext), state="started", booking=h["id"],
        width=w["set"] if w else None)

    def started(pid):
        t.update(job_pid=pid, job_pid_start=pid_start(pid), job_token=info.get("token"))
        save_ticket(t)
        with BoardLock():
            b = load_board()
            for x in b["holds"]:                        # "pid" is what v3 and the kit check: the job, not the runner
                if x.get("id") == h["id"]:
                    x.update(job_pid=pid, job_pid_start=t["job_pid_start"], pid=pid, pid_start=t["job_pid_start"],
                             job_token=t["job_token"])
            save_board(b)
    info, code, measured, outcome, t0 = run_info(a, h, t.get("cmd_key")), None, None, "stopped", time.time()
    out = os.fdopen(append_fd(ticket_file(tid, "log")), "ab")
    try:
        code, measured = run_watched(command, v4=v4, info=info, out=out, on_start=started,
                                     on_end=lambda: note_job_done(h["id"]),
                                     log=ticket_file(tid, "log"), width=w)
        outcome = "ok" if code == 0 else "failed"
    except OSError as e:
        say("the command could not start (%s)." % e, state="not_started")
        code, outcome = 127, "failed"
    finally:
        out.close()
        release_lease(w)
        hit = finish_run(cfg, a, h, code, measured, outcome, info, time.time() - t0)
        t.update(state="done" if code == 0 else "failed", exit_code=code, ended=iso(),
                 minutes_ran=round((time.time() - t0) / 60, 1), timing=info.get("timing"),
                 timing_why=info.get("timing_why"))
        if (read_ticket(tid) or {}).get("state") == "stopped":
            t.update(state="stopped", why="stopped by the person (break the glass)")
        if hit:
            t.update(explanation=hit["why"], next=hit["next"], why_code=hit["why_code"])
        save_ticket_final(t)
    return 0


def ticket_book(t, cfg, c):
    """One try to book a waiting ticket, for its runner (by the runner itself, or by the service for it):
    (True, booking) or (False, why)."""
    tid = t["id"]
    try:
        waiting = time.time() - os.path.getmtime(ticket_file(tid, "waiting")) < 120
    except OSError:
        waiting = False
    extra = {"ticket": tid, "runner_pid": t["runner_pid"], "runner_start": t.get("runner_start"),
             "lane": t.get("lane"), "level": t.get("level"), "ready_by": t.get("ready_by"), "since": t.get("since"),
             "pausable": t.get("pausable") or None, "cwd": t.get("cwd"), "project": t.get("project"),
             "origin": t.get("origin"), "agent_info": t.get("agent_info")}
    try:
        return try_book(cfg, t["owner"], t["job"], float(t["minutes"]), t["runner_pid"], t["type"], t["resources"],
                        c, "ticket", blocked=waiting, cmd_key=t.get("cmd_key"), extra=extra)
    except BoardError as e:
        return False, str(e)


NUMBER = re.compile(r"(?<![\w.-])\d+(?:\.\d+)?(?![\w-])")     # 4.4 or 97, never the 2 in agent2 or port-3000
QUOTED = re.compile("(%s)" % QUOTED_NAME.pattern)              # a job's name, shown quoted, is kept whole


def reason_changed(old, new):
    """A waiting job's reason changed in words, not only in its live numbers (free memory, the processor's load):
    only then is it written to the ticket, its log and the history, so a waiting job doesn't write on every try."""
    def shape(why):
        return "".join(x if i % 2 else NUMBER.sub("#", x) for i, x in enumerate(QUOTED.split(str(why))))
    return old is None or new is None or shape(old) != shape(new)


def ticket_note(t, why):
    """A waiting ticket's reason changed: in its ticket and the history."""
    log_event("busy", owner=t["owner"], job=t["job"], type=t["type"], resources=t["resources"], why=why,
              ticket=t["id"], project=t.get("project"), **dict(room_fields(t["owner"], t["job"]), wait_id=t["id"]))
    t["why"] = why
    save_ticket(t)


def _read_go(tid):
    """The booking the service made for this ticket's runner, or None."""
    p = ticket_file(tid, "go")
    try:
        with open(p, encoding="utf-8") as f:
            h = json.load(f)
        os.remove(p)
        return h if isinstance(h, dict) and h.get("id") else None
    except (OSError, ValueError):
        return None


def _ticket_stopped(t):
    """The person broke the glass before this ticket's job started: it is stopped for good and leaves the line."""
    try:
        with BoardLock():
            b = load_board()
            b["queue"] = [q for q in b["queue"] if q.get("ticket") != t["id"]]
            save_board(b)
    except BoardError:
        pass
    t.update(state="stopped", ended=iso(), why="stopped by the person (break the glass)")
    save_ticket(t)
    say("stopped by the person (break the glass); nothing ran.", state="stopped")
    return 0


def _ticket_canceled(t):
    try:
        with BoardLock():
            b = load_board()
            b["queue"] = [q for q in b["queue"] if q.get("ticket") != t["id"]]
            save_board(b)
    except BoardError:
        pass                                            # its place goes by itself once this runner ends
    t.update(state="canceled", ended=iso(), why="canceled before it started")
    save_ticket(t)
    say("canceled before it started. Nothing ran.", state="canceled")
    log_event("ticket_canceled", owner=t.get("owner"), job=t.get("job"), ticket=t["id"])
    return 0


def _ticket_wsl(t, plan, command):
    """In WSL: one try through the Windows side (one board); the job runs here if its turn has come."""
    argv = ["run", "--owner", t["owner"], "--job", t["job"], "--minutes", "%g" % float(t["minutes"]),
            "--type", t["type"]] + list(t["resources"])
    who = t.get("agent_info") or {}                     # the Windows side can't see this side's agent: it is told
    for flag, v in (("--cpu", t.get("cpu")), ("--mem", t.get("mem")), ("--priority", t.get("level")),
                    ("--ready-by", t.get("ready_by")), ("--agent", who.get("agent")), ("--model", who.get("model")),
                    ("--effort", who.get("effort")), ("--agent-version", who.get("agent_version")),
                    ("--agent-src", agent_src_text(who))):
        if v is not None:
            argv += [flag, str(v)]
    argv += (["--gpu"] if t.get("gpu") else []) + (["--overnight"] if t.get("lane") else []) + (
        ["--pausable"] if t.get("pausable") else [])
    return wsl_forward(argv + ["--"] + list(command), plan)


def ticket_view(t, with_tail=True):
    """What `ticket status` reports, as a dict."""
    t = ticket_check(t)
    d = {x: t.get(x) for x in ("id", "state", "owner", "job", "type", "command", "cwd", "created", "started",
                               "ended", "exit_code", "why", "explanation", "next", "hold", "job_pid", "lane",
                               "level", "ready_by", "minutes", "minutes_ran", "paused", "timing", "timing_why")}
    if t["state"] == "waiting":
        try:
            b = load_board()
            pr = load_priorities()
            rows = ranked([q for q in b["queue"] if active(q) or q.get("ticket") == t["id"]], pr,
                          planner_knowledge(), week_hours())
            for i, (q, sc, parts) in enumerate(rows):
                if q.get("ticket") == t["id"]:
                    d.update(position=i + 1, waiting=len(rows), score=round(sc, 1), priority=explain(parts))
        except Exception:
            pass
    if t["state"] == "lost" and t.get("job_pid"):      # its runner stopped after the job started
        d["job_running"] = t.get("host") in (None, socket.gethostname()) and not proc_gone(
            t["job_pid"], t.get("job_pid_start"))
    if with_tail and t["state"] not in TICKET_LIVE:
        d["tail"] = log_tail(t["id"], 20)
    return d


def cap_log(p, most=TICKET_LOG_MAX, keep=TICKET_LOG_KEEP):
    """Keep a growing log (written in append mode) small: past `most` bytes, its last `keep` bytes go to p.1 and it
    starts over. Never anything but Studio Lock's own ticket logs."""
    try:
        if not p or os.path.getsize(p) <= most:
            return False
        with open(p, "rb") as f:
            f.seek(-keep, 2)
            tail = f.read()
        with open(p + ".1", "wb") as f:
            f.write(tail)
        os.truncate(p, 0)
        return True
    except OSError:
        return False


def log_bytes(tid, limit=None):
    """A ticket's output: the kept part (ID.log.1) and the log, at most the last `limit` bytes."""
    out = b""
    for p in (ticket_file(tid, "log") + ".1", ticket_file(tid, "log")):
        try:
            with open(p, "rb") as f:
                if limit:
                    f.seek(0, 2)
                    f.seek(max(0, f.tell() - limit))
                out += f.read()
        except OSError:
            pass
    return out[-limit:] if limit else out


def log_tail(tid, lines):
    return "\n".join(log_bytes(tid, 200 * lines + 4096).decode("utf-8", "replace").splitlines()[-lines:])


def ticket_exit(d):
    if d["state"] in TICKET_LIVE or d.get("job_running"):
        return BUSY
    code = d.get("exit_code")
    if d["state"] in ("done", "failed") and isinstance(code, int):
        return code if 0 <= code < 256 else 128 + abs(code) if code < 0 else 1
    return 1


def ticket_status(tid, wait=0.0, cap=TICKET_WAIT_SECONDS):
    """Wait (never longer than asked, nor than cap) for the ticket to finish; return the view."""
    t = read_ticket(tid)
    if t is None:
        return None
    end = time.time() + max(0.0, min(float(wait or 0), float(cap)))
    touched = 0.0
    while ticket_check(t).get("state") in TICKET_LIVE and time.time() < end:
        if time.time() - touched > 30:                  # an agent waits on it: it ranks a little higher
            try:
                with open(ticket_file(tid, "waiting"), "w"):
                    pass
            except OSError:
                pass
            touched = time.time()
        time.sleep(min(1.0, max(0.0, end - time.time())))
        t = read_ticket(tid) or t
    return ticket_view(t)


def say_ticket(d):
    s, tid = d["state"], d["id"]
    again = "`studio_lock ticket status %s --wait 40`" % tid
    if s == "waiting":
        text = "ticket %s is waiting%s: %s. Next: do other work, then ask again with %s." % (
            tid, " (%d of %d in line; priority %s: %s)" % (d["position"], d["waiting"], d["score"], d["priority"])
            if d.get("position") else "", d.get("why") or "its turn is being worked out", again)
    elif s == "running":
        text = "ticket %s is running since %s (process %s)%s. Output so far: `studio_lock ticket log %s`. Next: ask " \
               "again with %s." % (tid, (d.get("started") or "")[11:16], d.get("job_pid"), (
                   ", but paused (not stopped): %s; it resumes by itself, nothing to do" % d["paused"])
                   if d.get("paused") else "", tid, again)
    elif s in ("done", "failed"):
        text = "ticket %s %s (exit %s) after %s min.%s%s Output: `studio_lock ticket log %s`; its last lines are " \
               "below. Nothing else to do for this ticket." % (
                   tid, "finished" if s == "done" else "failed", d.get("exit_code"), d.get("minutes_ran"),
                   " Why: %s. Next: %s" % (d["explanation"], d["next"]) if d.get("explanation") else "",
                   " Timing: %s%s." % (d["timing"], " (%s)" % d["timing_why"] if d.get("timing_why") else "")
                   if d.get("timing") else "", tid)
    elif s == "canceled":
        text = "ticket %s was canceled before it started; nothing ran. Nothing to do." % tid
    elif s == "stopped":
        text = "ticket %s was stopped by the person at the computer (break the glass). Don't start it again until " \
               "they say so; `studio_lock status` shows when new jobs may start." % tid
    elif d.get("job_running"):
        text = "ticket %s lost its runner, but its job (process %s) is still running. Don't start it again. Next: " \
               "ask again later with %s; its output is in `studio_lock ticket log %s`." % (tid, d.get("job_pid"),
                                                                                          again, tid)
    elif d.get("job_pid"):
        text = "ticket %s lost its runner while its job ran; the job has ended, but its exit code is unknown. Next: " \
               "read `studio_lock ticket log %s` and start it again only if the output shows it didn't finish." % (
                   tid, tid)
    else:
        text = "ticket %s is lost: %s. Next: start the job again (`studio_lock start -- ...`)." % (tid, d.get("why"))
    say(text, **dict({x: v for x, v in d.items() if x not in ("id", "state")}, ticket=tid, ticket_state=s))
    if d.get("tail") and not OUT["json"]:
        print("\n".join("  | " + x for x in d["tail"].splitlines()))


def ticket_cancel(tid):
    t = read_ticket(tid)
    if t is None:
        return None, "there is no ticket %s" % tid
    t = ticket_check(t)
    if t["state"] == "running":
        return t, ("it is already running (process %s). Studio Lock never stops a running job; stop it yourself if "
                   "you must" % t.get("job_pid"))
    if t["state"] != "waiting":
        return t, "it is already %s" % t["state"]
    with open(ticket_file(tid, "cancel"), "w"):
        pass
    end = time.time() + 15
    while time.time() < end:
        t = ticket_check(read_ticket(tid) or t)
        if t["state"] != "waiting":
            break
        time.sleep(0.3)
    if t["state"] == "waiting":                         # the runner is slow to notice: it will within a poll
        return t, None
    if t["state"] == "running":
        return t, "its turn came first and it started; Studio Lock never stops a running job"
    return t, None


def parse_ready_by(text):
    """HH:MM (today, or tomorrow if that has passed) or a full date and time, as an ISO time; None if empty."""
    if not text:
        return None
    m = re.match(r"^(\d{1,2}):(\d{2})$", text.strip())
    if m:
        if int(m.group(1)) > 23 or int(m.group(2)) > 59:
            raise ValueError("--ready-by %s is not a time of day; use HH:MM from 00:00 to 23:59" % text.strip())
        t = now().replace(hour=int(m.group(1)), minute=int(m.group(2)), second=0, microsecond=0)
        return iso(t + datetime.timedelta(days=1) if t < now() - datetime.timedelta(minutes=5) else t)
    t = parse_time(text.strip())
    if t is None:
        raise ValueError("--ready-by takes HH:MM or a date and time like 2026-12-16T17:00")
    return iso(t)


def ticket_command(a, cfg):
    if a.action == "list":
        if getattr(a, "json", False):
            print(json.dumps([{x: t.get(x) for x in ("id", "state", "owner", "job", "created")}
                              for t in (ticket_check(t) for t in all_tickets()[-30:])], indent=1))
            return 0
        for t in all_tickets()[-30:]:
            t = ticket_check(t)
            print("%s  %-8s %-20s %-30s %s" % (t["id"], t["state"], str(t.get("owner"))[:20], str(t.get("job"))[:30],
                                               (t.get("created") or "")[:16]))
        return 0
    if not a.id:
        sys.exit("studio_lock: ticket %s needs the ticket id, for example: studio_lock ticket %s t1a2b3c4d" % (
            a.action, a.action))
    try:
        ticket_file(a.id)
    except ValueError as e:
        sys.exit("studio_lock: %s" % e)
    if a.action == "status":
        d = ticket_status(a.id, a.wait, float(cfg.get("ticket_wait_seconds") or TICKET_WAIT_SECONDS))
        if d is None:
            say("there is no ticket %s. Next: check the id (`studio_lock ticket list`)." % a.id, state="unknown")
            return 2
        say_ticket(d)
        return ticket_exit(d)
    if a.action == "log":
        text = log_bytes(a.id).decode("utf-8", "replace")
        if not os.path.exists(ticket_file(a.id, "log")):
            say("there is no log for ticket %s yet. Next: `studio_lock ticket status %s`." % (a.id, a.id),
                state="no_log")
            return 2
        lines = text.splitlines()
        if not a.all and len(lines) > 200:
            print("(the last 200 of %d lines; --all for everything)" % len(lines))
            lines = lines[-200:]
        print("\n".join(lines))
        return 0
    t = read_ticket(a.id)
    me = getattr(a, "owner", None) or infer_owner()
    if t and t.get("owner") != me and v4_owner(t.get("owner")):
        ok, why = person_confirms("cancel %s's ticket %s (%r)" % (t.get("owner"), a.id, t.get("job")),
                                  does="cancels another agent's ticket")
        if not ok:
            say("not canceled: ticket %s belongs to %s, and only its owner (or the person) cancels it: %s. Nothing to "
                "do." % (a.id, t.get("owner"), why), state="not_canceled", ticket=a.id)
            return 1
    t, why = ticket_cancel(a.id)
    if t is None or why:
        say("not canceled: %s. Nothing to do." % why, state="not_canceled", ticket=a.id)
        return 1
    say("ticket %s is canceled%s; nothing ran. Nothing else to do." % (
        a.id, "" if t["state"] == "canceled" else " (its runner takes it out of line within seconds)"),
        state="canceled", ticket=a.id)
    return 0


# ================================================================ Studio Lock 4: the `priority` command (the person's)

def priority_command(a):
    pr = load_priorities()
    d = json.loads(json.dumps(pr["data"]))
    if a.action == "show":
        print("Studio Lock priorities: %s mode" % ("My order" if d.get("mode") == "my-order" else "Auto"))
        if pr["ignored"]:
            print("  NOTE: " + pr["ignored"])
        for kind in ("jobs", "owners", "types", "hours"):
            for k, v in sorted((d.get(kind) or {}).items()):
                print("  %-6s %-30s %s" % (kind[:-1], k, v))
        if d.get("ready_by"):
            print("  jobs within an hour of their ready-by time: %s" % d["ready_by"])
        if d.get("stuck_beside_minutes"):
            print("  a job may start beside one stuck for %s minutes" % d["stuck_beside_minutes"])
        th = nudge_strengths(d)
        for k, v in sorted(th.items(), key=lambda kv: -abs(kv[1])):
            if abs(v) >= 0.05:
                print("  learned from your nudges: %s %+.1f points" % (k.replace("|", ", "), NUDGE_POINTS * v))
        return 0
    if a.action == "set":
        kind = a.kind
        if kind == "ready-by":
            if len(a.rest) != 1 or a.rest[0] not in LEVELS:
                sys.exit("studio_lock: priority set ready-by LEVEL (low, normal, high or urgent)")
            what, apply = "jobs close to their ready-by time become %s" % a.rest[0], lambda: d.update(
                ready_by=a.rest[0])
        else:
            if len(a.rest) != 2 or a.rest[1] not in LEVELS:
                sys.exit("studio_lock: priority set %s KEY LEVEL (low, normal, high or urgent)" % kind)
            key, lvl = a.rest
            if kind == "hours" and not re.match(r"^\d{1,2}-\d{1,2}$", key):
                sys.exit("studio_lock: hours look like 22-6 (from 22:00 to 06:00)")
            what = "%s %s becomes %s" % (kind, key, lvl)
            apply = lambda: d.setdefault({"job": "jobs", "owner": "owners", "type": "types", "hours": "hours"}[
                kind], {}).update({key: lvl})
    elif a.action == "clear":
        what = "clear the %s setting%s" % (a.kind, " for %s" % a.rest[0] if a.rest else "")

        def apply():
            if a.kind == "ready-by":
                d.pop("ready_by", None)
            else:
                (d.get({"job": "jobs", "owner": "owners", "type": "types", "hours": "hours"}[a.kind]) or {}).pop(
                    a.rest[0] if a.rest else "", None)
    elif a.action == "mode":
        what, apply = "the order becomes %s" % ("My order" if a.value == "my-order" else "Auto"), \
            lambda: d.update(mode=a.value)
    elif a.action == "stuck-after":
        mins = None if a.value == "off" else float(a.value)
        what = "a job may start beside one stuck for %s" % ("(never)" if mins is None else "%g minutes" % mins)
        apply = lambda: d.update(stuck_beside_minutes=mins)
    elif a.action == "nudge":
        try:
            b = load_board()
        except BoardError as e:
            sys.exit("studio_lock: %s; try again in a moment" % e)
        found = {handle(q): q for q in b["queue"]}
        qa, qb = found.get(a.first), found.get(a.before)
        if not qa or not qb:
            sys.exit("studio_lock: no waiting job %s; `studio_lock status` shows each one's name in [brackets]" % (
                a.first if not qa else a.before))
        what = "%s %r goes before %s %r (and Studio Lock learns from it)" % (qa["owner"], qa["job"], qb["owner"],
                                                                             qb["job"])

        def apply():
            apply_nudge(d, qa, qb, a.first, a.before)
    ok, why = person_confirms(what)
    if not ok:
        print("studio_lock: not changed: %s." % why)
        return 1
    try:
        with priorities_lock():                         # read again after the confirm: a drag on the dashboard made
            d = json.loads(json.dumps(load_priorities()["data"]))   # meanwhile is kept (apply() reads this d)
            apply()
            save_priorities(d)
    except BoardError as e:
        print("studio_lock: not changed: %s; try again in a moment." % e)
        return 1
    log_event("priority", action=a.action, what=what, by="person", **affected_ids(getattr(a, "rest", None) or []))
    audit("setting", "priority: %s" % what, by="the person")
    print("studio_lock: done: %s." % what)
    return 0


def offers_now(pr):
    """Rule offers not shown before; each is shown once."""
    offers = rule_offers(pr["data"]) if pr else []
    if not offers:
        return []
    p = path("offers.json")
    try:
        with open(p, encoding="utf-8") as f:
            shown = set(json.load(f))
    except (OSError, ValueError, TypeError):
        shown = set()
    new = [o for o in offers if o["key"] not in shown]
    if new:
        try:
            write_json(p, sorted(shown | {o["key"] for o in new}))
        except OSError:
            pass
    return new


# ================================================================ Studio Lock 4: a tiny MCP shim (optional)
# `studio_lock.py mcp` speaks MCP over standard input and output (JSON-RPC 2.0, one message per line, the 2024-11-05
# protocol), for agent tools that prefer tools to a shell. No network listener. Four tools: start_job (a ticket),
# job_status (waits at most 40 seconds), release and status. The command line stays the product.

MCP_TOOLS = [
    {"name": "start_job", "description": "Queue a heavy command (build, test, render, local AI) to run when its turn "
     "comes on this shared computer. Returns a ticket at once; then call job_status with it. Never start the same "
     "command again while its ticket is waiting or running.",
     "inputSchema": {"type": "object", "required": ["command"], "properties": {
         "command": {"type": "array", "items": {"type": "string"}, "description": "the program and its arguments"},
         "cwd": {"type": "string", "description": "folder to run in (default: this server's folder)"},
         "owner": {"type": "string"}, "job": {"type": "string", "description": "a few words on what it is"},
         "minutes": {"type": "number"}, "type": {"type": "string", "enum": sorted(TYPES)},
         "resources": {"type": "array", "items": {"type": "string"},
                       "description": "things only one job can use: a phone, desktop, clipboard, port-3000"},
         "priority": {"type": "string", "enum": list(AGENT_LEVELS)}, "overnight": {"type": "boolean"},
         "ready_by": {"type": "string", "description": "HH:MM"},
         "agent": {"type": "string", "description": "the agent tool you are (claude, codex, antigravity...)"},
         "model": {"type": "string", "description": "the model you run on, if you know it"},
         "effort": {"type": "string", "description": "your effort or reasoning level, in your tool's words"}}}},
    {"name": "job_status", "description": "A ticket's state; waits up to wait_seconds (at most 40) for it to finish. "
     "When finished it includes the exit code and the last lines of output.",
     "inputSchema": {"type": "object", "required": ["ticket"], "properties": {
         "ticket": {"type": "string"}, "wait_seconds": {"type": "number"}}}},
    {"name": "release", "description": "Release a booking made with claim, when the job ends early.",
     "inputSchema": {"type": "object", "required": ["owner"], "properties": {
         "owner": {"type": "string"}, "booking": {"type": "string"}}}},
    {"name": "status", "description": "What is running and waiting on this computer, and why.",
     "inputSchema": {"type": "object", "properties": {}}}]


def mcp_call(name, args):
    import contextlib
    import io
    import shlex
    buf, data, bad = io.StringIO(), None, False
    cfg = load_config(config_path())
    with contextlib.redirect_stdout(buf):
        if name == "start_job":
            for k in ("owner", "job", "type", "cwd", "ready_by", "priority", "agent", "model", "effort"):
                if args.get(k) is not None and not isinstance(args[k], str):
                    raise ValueError("%s is text" % k)
            res = args.get("resources") or []
            if not (isinstance(res, list) and len(res) <= 16 and all(isinstance(x, str) and len(x) <= 64
                                                                      for x in res)):
                raise ValueError("resources is a short list of names")
            if len(args.get("owner") or "") > 100:
                raise ValueError("owner is at most 100 characters")
            command = args.get("command")
            if not (isinstance(command, str) and len(command) <= 32768 or isinstance(command, list) and len(
                    command) <= 4096 and all(isinstance(x, str) for x in command)):
                raise ValueError("command is text, or a list of words")
            command = shlex.split(command, posix=not IS_WIN) if isinstance(command, str) else list(command or [])
            if not command:
                raise ValueError("command is empty")
            here = os.getcwd()
            os.chdir(args.get("cwd") or here)
            try:
                lvl = args.get("priority")
                if lvl not in (None,) + AGENT_LEVELS:
                    raise ValueError("an agent may set only low or normal; High and Urgent are the person's")
                mins = args.get("minutes")
                if mins is not None and not (isinstance(mins, (int, float)) and not isinstance(mins, bool)
                                             and 0 < mins <= MAX_HOLD_MINUTES):
                    raise ValueError("minutes is a number from 1 to %d" % MAX_HOLD_MINUTES)
                a = argparse.Namespace(origin="mcp", owner=args.get("owner") or os.environ.get("STUDIO_LOCK_OWNER"),
                                       job=(args.get("job") or "")[:JOB_MAX] or None, minutes=mins,
                                       task_type=args.get("type") if args.get("type") in TYPES else None,
                                       resources=res, cpu=None, mem=None, gpu=False,
                                       priority=lvl, overnight=bool(args.get("overnight")), pausable=False,
                                       ready_by=parse_ready_by(args.get("ready_by")),
                                       report_agent=args.get("agent"), report_model=args.get("model"),
                                       report_effort=args.get("effort"))
                cmd_key = zero_flags(a, command)
                encoder_auto(a, command)
                t = start_ticket(cfg, a, command, cmd_key)
                if t is None:
                    raise ValueError(lockdown_refusal() or "not queued")
            finally:
                os.chdir(here)
            data = ticket_view(t, with_tail=False)
        elif name == "job_status":
            data = ticket_status(str(args.get("ticket")), min(float(args.get("wait_seconds", 30)),
                                                              TICKET_WAIT_SECONDS))
            if data is None:
                raise ValueError("there is no ticket %s" % args.get("ticket"))
            data["exit"] = ticket_exit(data)
        elif name == "release":
            if not (isinstance(args.get("owner"), str) and len(args["owner"]) <= 100) or not (
                    args.get("booking") is None or isinstance(args["booking"], str) and len(args["booking"]) <= 100):
                raise ValueError("owner is text, and booking (if given) is text")
            bad = release(args["owner"], args.get("booking")) != 0
        elif name == "status":
            s = snapshot(cfg)
            data = {k: s[k] for k in ("running", "waiting", "mode", "booked", "machine")}
        else:
            raise ValueError("no tool %r" % name)
    text = buf.getvalue() + (json.dumps(data) if data is not None else "")
    return {"content": [{"type": "text", "text": text.strip() or "done"}], "isError": bad}


def mcp_main(stdin=None, stdout=None):
    stdin, stdout = stdin or sys.stdin, stdout or sys.stdout
    for line in stdin:
        try:
            msg = json.loads(line)
        except ValueError:
            stdout.write(json.dumps({"jsonrpc": "2.0", "id": None, "error": {"code": -32700,
                                                                             "message": "not JSON"}}) + "\n")
            stdout.flush()
            continue
        if not isinstance(msg, dict) or msg.get("id") is None:
            continue                                    # a notification: nothing to answer
        method, params, reply = msg.get("method"), msg.get("params") or {}, {"jsonrpc": "2.0", "id": msg["id"]}
        try:
            if method == "initialize":
                reply["result"] = {"protocolVersion": "2024-11-05", "capabilities": {"tools": {}},
                                   "serverInfo": {"name": "studio-lock", "version": __version__},
                                   "instructions": AGENT_HELP}
            elif method == "ping":
                reply["result"] = {}
            elif method == "tools/list":
                reply["result"] = {"tools": MCP_TOOLS}
            elif method == "tools/call":
                reply["result"] = mcp_call(params.get("name"), params.get("arguments") or {})
            else:
                reply["error"] = {"code": -32601, "message": "unknown method %s" % method}
        except (Exception, SystemExit) as e:
            reply["result"] = {"content": [{"type": "text", "text": "Studio Lock: %s" % e}], "isError": True}
        stdout.write(json.dumps(reply) + "\n")
        stdout.flush()
    return 0


# ================================================================ Studio Lock 4, milestone 4a: the person's settings
# Settings that change what Studio Lock does by itself (guard, observe, width, presence) are the person's, set the
# way priorities are (a word typed back at their own terminal) and kept in the same signed file. Every automatic
# action and every setting change is written to audit.jsonl: an append-only local file of plain JSON lines (no
# environment, no command lines; job names are redacted), rotated past 2 MB. Studio Lock writes only its own file.

SETTINGS = {"guard": ("auto", "ask", "off"), "observe": ("off", "on", "until"), "width": ("on", "off"),
            "presence": ("on", "off")}
AUDIT_ROTATE_BYTES = 2_000_000


def setting(name, pr=None):
    v = (((pr or load_priorities())["data"].get("settings")) or {}).get(name)
    return v if v in SETTINGS[name] else SETTINGS[name][0]


def observing(cfg=None, pr=None):
    """Observe-only: every automatic action is written down as "would do" and not done. Only the person's signed
    setting turns it on (on, or until a time, then it goes live by itself): it switches the guard to watching, so a
    line an agent could write in the config file never does."""
    pr = pr or load_priorities()
    signed = (pr["data"].get("settings") or {}).get("observe")
    if signed == "on":
        return True
    return signed == "until" and observe_until(cfg, pr) is not None


def parse_until(text):
    """`observe until` takes hours (72, 72h), days (3d) or a date and time (2026-12-20 or 2026-12-20T09:00), read as
    this computer's local time unless it names a zone (Z or +HH:MM)."""
    m = re.match(r"^(\d+(?:\.\d+)?)\s*([hd]?)$", (text or "").strip().lower())
    if m:
        hours = float(m.group(1)) * (24 if m.group(2) == "d" else 1)
        if 0 < hours <= 24 * 90:
            return iso(now() + datetime.timedelta(hours=hours))
        raise ValueError("observe until takes at most 90 days")
    t = parse_time((text or "").strip())
    if t is None or t <= now():
        raise ValueError("observe until takes hours (72h), days (3d) or a date and time ahead, like 2026-12-20T09:00")
    return iso(t)


def observe_until(cfg=None, pr=None):
    """When observe-only ends by itself (an ISO time still ahead), or None: the person's signed `observe until`
    (never a line in the config file, which agents can write). The first Studio Lock process to see the time pass
    writes the switch to the audit log, once."""
    s = (pr or load_priorities())["data"].get("settings") or {}
    when = s.get("observe_until") if s.get("observe") == "until" else None
    t = parse_time(when) if isinstance(when, str) else None
    if t is None:
        return None
    if now() < t:
        return iso(t)
    try:
        os.makedirs(home_dir(), exist_ok=True)
        os.close(os.open(path("observe-ended-%s" % _sig(iso(t))), os.O_CREAT | os.O_EXCL | os.O_WRONLY))
        audit("observe", "observe-only ended as planned (%s); Studio Lock now acts by itself" % iso(t), until=iso(t))
        log_event("observe_ended", until=iso(t))
    except OSError:
        pass                                            # another process wrote it down already
    return None


def audit(action, text, done=True, **row):
    """One line in the audit log. done=False: observe-only, it would have been done. Never breaks anything."""
    row = {k: (redact(neutral(v) if k in REASON_KEYS else v) if isinstance(v, str) else v) for k, v in row.items()
           if v is not None}
    row = dict({"time": iso(), "action": action, "done": bool(done), "what": redact(neutral(text))}, **row)
    try:
        p = person_path("audit.jsonl")
        os.makedirs(os.path.dirname(p), exist_ok=True)
        if os.path.exists(p) and os.path.getsize(p) > AUDIT_ROTATE_BYTES:
            try:
                with BoardLock(p + ".lock", wait=2):     # two processes never rotate it twice (losing the first)
                    if os.path.getsize(p) > AUDIT_ROTATE_BYTES:
                        replace_retry(p, p + ".1")
            except (BoardError, OSError):
                pass
        with os.fdopen(os.open(p, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600), "a", encoding="utf-8") as f:
            f.write(json.dumps(row) + "\n")
    except OSError:
        pass


def audit_once(action, text, minutes=10):
    """audit(done=False) for something observe-only would do, at most once in `minutes` for the same text (a waiting
    job asks every few seconds)."""
    p, key = person_path("observed.json"), _sig(text)
    d = _read_json(p, {}) or {}
    if time.time() - float(d.get(key) or 0) < minutes * 60:
        return
    d = {k: v for k, v in d.items() if time.time() - float(v or 0) < minutes * 60}
    d[key] = time.time()
    try:
        write_json(p, d)
    except OSError:
        pass
    audit(action, text, done=False)


def setting_command(name, value, until=None):
    """`guard auto|ask|off`, `observe on|off|until WHEN`, `width on|off`, `presence on|off`: confirmed at the
    person's terminal. `observe until`: observe-only now, live by itself at that time (nobody has to do anything)."""
    pr = load_priorities()
    d = json.loads(json.dumps(pr["data"]))
    what = "%s becomes %s" % (name, value) + (" %s, then Studio Lock acts by itself" % local_text(until) if until
                                              else "")
    ok, why = person_confirms(what, does="changes this setting")
    if not ok:
        print("studio_lock: not changed: %s." % why)
        return 1
    try:
        with priorities_lock():                         # read again after the confirm, under the lock
            d = json.loads(json.dumps(load_priorities()["data"]))
            d.setdefault("settings", {})[name] = value
            if name == "observe":
                d["settings"].pop("observe_until", None)
                if until:
                    d["settings"]["observe_until"] = until
            save_priorities(d)
    except BoardError as e:
        print("studio_lock: not changed: %s; try again in a moment." % e)
        return 1
    audit("setting", what, by="the person")
    log_event("setting", name=name, value=value, by="person")
    print("studio_lock: done: %s." % what)
    return 0


# ================================================================ Studio Lock 4, milestone 4a: the background service
# `service install` (setup runs it too; an agent may, under setup's path checks) sets up a per-user service that
# starts at login: a Scheduled Task at logon on Windows (no admin), a LaunchAgent on macOS, a systemd user service on
# Linux. It runs `service run`: one loop that
# decides the turns of waiting tickets (their runners then just wait for its word instead of each asking every few
# seconds), runs the memory guard and the cleanup of idle leftovers. Everything works without it: tickets' runners
# go back to asking for themselves, and the guard runs inside every watched job. It keeps running after logout where
# the OS allows (Linux, with `loginctl enable-linger`); on Windows and macOS it runs while you are logged in.

SERVICE_LABEL = "com.b7collective.studio-lock"
SERVICE_TASK = "Studio Lock"
SERVICE_BEAT_SECONDS = 10
SERVICE_UNAVAILABLE = 3         # `service install`'s exit code where this system can't keep a service (no systemd)
SERVICE_ENV = ("STUDIO_LOCK_HOME", "STUDIO_LOCK_CONFIG", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY",
               "STUDIO_LOCK_OWNER_FILE", "STUDIO_LOCK_V4_OWNERS")


READ_MAX_BYTES = 64 * 2 ** 20    # no state file of Studio Lock's is near this; a bigger one is not read


def open_regular(p, limit=READ_MAX_BYTES):
    """Open a file for reading only if it is an ordinary file of sane size: a pipe, device or folder planted where a
    state file belongs would otherwise make every Studio Lock command wait forever."""
    fd = os.open(p, os.O_RDONLY | getattr(os, "O_NONBLOCK", 0) | getattr(os, "O_BINARY", 0))
    try:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_size > limit:
            raise OSError("not an ordinary file, or too big: %s" % p)
        return os.fdopen(fd, "r", encoding="utf-8")
    except BaseException:
        os.close(fd)
        raise


def _read_json(p, default=None):
    try:
        with open_regular(p) as f:
            d = json.load(f)
        return d if isinstance(d, dict) else default
    except (OSError, ValueError):
        return default


def service_alive(d=None):
    """The running service's state, or None: its process is there and it beat in the last minute."""
    d = d or _read_json(path("service.json"))
    if not d or d.get("host") != socket.gethostname() or proc_gone(d.get("pid"), d.get("start")):
        return None
    age = minutes_since(d.get("beat"))
    return d if age is not None and age * 60 < 6 * SERVICE_BEAT_SECONDS else None


def _beat(started):
    me = os.getpid()
    write_json(path("service.json"), {"pid": me, "start": pid_start(me), "host": socket.gethostname(), "beat": iso(),
                                      "started": started, "v": __version__})


def service_pass(cfg):
    """One round of turns for the tickets whose runners wait for the service, oldest first."""
    if lockdown():
        return                                          # their runners see it and stop themselves
    for t in all_tickets(live_only=True):
        if (t.get("state") != "waiting" or not t.get("service") or not t.get("cost") or not t.get("runner_pid")
                or t.get("host") not in (None, socket.gethostname())
                or os.path.exists(ticket_file(t["id"], "cancel")) or os.path.exists(ticket_file(t["id"], "go"))
                or proc_gone(t["runner_pid"], t.get("runner_start"))):
            continue
        ok, got = ticket_book(t, cfg, t["cost"])
        if ok:
            write_json(ticket_file(t["id"], "go"), got)     # its runner starts the job (it has the command)
        elif reason_changed(t.get("why"), got):
            try:
                with os.fdopen(append_fd(ticket_file(t["id"], "log")), "ab") as f:
                    f.write(("studio_lock: waiting: %s\n" % got).encode("utf-8"))
            except OSError:
                pass
            ticket_note(t, got)


SERVICE_TASKS = [("guard", lambda cfg: guard_tick(cfg=cfg)), ("cleanup", lambda cfg: leftovers_now(cfg))]


def service_run(env_file=None, seconds=None):
    """`service run`: the loop, in the foreground. One per computer and user; a second one exits at once."""
    if env_file:
        env = (_read_json(env_file, {}) or {}).get("env")
        os.environ.update({k: str(v) for k, v in (env if isinstance(env, dict) else {}).items()
                           if k in SERVICE_ENV and isinstance(v, str)})
    started, was = iso(), os.environ.get("STUDIO_LOCK_SERVICE_PID", "")
    _streams_ok(path("service.log"))
    try:
        with BoardLock(path("service.lock"), wait=10):
            d = service_alive()
            was = os.environ.pop("STUDIO_LOCK_SERVICE_PID", "")    # Windows: the same service, restarted on new code
            if d and d.get("pid") != os.getpid() and str(d.get("pid")) != was:
                print("studio_lock: the service already runs (process %s). Nothing to do." % d["pid"])
                return 0
            _beat(started)
    except BoardError as e:
        print("studio_lock: the service couldn't start (%s). Run it again in a moment." % e)
        return 1
    log_event("service", action="started", pid=os.getpid())
    guard_tick(force=True, startup=True)                # a crash never leaves a job paused that needn't be
    phone = PhoneHost(None, "service").start()          # opens nothing while Phone link is off
    page = ServicePage()                                # opens the dashboard's port only when it is asked for
    page.resume(was)
    print("studio_lock: the service runs (process %d): it decides the turns of waiting tickets and watches memory. "
          "Stop it with Ctrl+C; everything keeps working without it." % os.getpid(), flush=True)
    end, last_pass, last_beat = (time.time() + seconds) if seconds else float("inf"), 0.0, time.time()
    try:
        while time.time() < end:
            cfg = load_config(config_path())
            for name, fn in [("turns", service_pass)] + SERVICE_TASKS:
                if name == "turns" and time.time() - last_pass < 4:
                    continue
                try:
                    fn(cfg)
                except Exception as e:                      # one task's trouble never stops the others
                    log_event("service_error", task=name, why="%s: %s" % (type(e).__name__, e))
                last_pass = time.time() if name == "turns" else last_pass
            try:
                page.tick()
            except Exception as e:                      # the page's trouble never stops the service
                log_event("service_error", task="dashboard", why="%s: %s" % (type(e).__name__, e))
            if time.time() - last_beat >= SERVICE_BEAT_SECONDS:
                _beat(started)
                last_beat = time.time()
            if script_changed():                            # the same service, on the new code
                if page.page is not None:               # the page's address and key carry over (see resume)
                    page.page.server.shutdown()
                    page.page.server.server_close()
                restart(STUDIO_LOCK_SERVICE_PID=str(os.getpid()))
                if page.page is not None:               # the restart failed: carry on with the loaded code
                    page.open(page.page.port, page.page.token)
            if _restart.get("reverted"):                # swapped back to Studio Lock 3, which has no service
                log_event("service", action="stopping", why="the file is now Studio Lock 3")
                print("studio_lock: the file is now Studio Lock 3, which has no service: the service stops.")
                break
            time.sleep(1)
    except KeyboardInterrupt:
        pass
    finally:
        page.close()
        phone.stop()
        if (_read_json(path("service.json")) or {}).get("pid") == os.getpid():
            try:
                os.remove(path("service.json"))             # tickets' runners go back to asking for themselves
            except OSError:
                pass
        log_event("service", action="stopped", pid=os.getpid())
    return 0


def _xml(text):
    return str(text).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;").replace('"', "&quot;")


# The service starts through this one line: if the file is no longer Studio Lock 4 (reverted to v3, or gone), it
# exits 0 quietly, so the system doesn't restart it over and over; otherwise it runs the file as usual.
SERVICE_BOOT = ("import sys; sys.path[:] = [x for x in sys.path if x not in ('', '.')]; import os; p = sys.argv[1]; "
                "t = open(p, 'rb').read() if os.path.isfile(p) else b''; sys.exit(0) if %r not in t else None; "
                % V4_MARK) + SELF_BOOT[SELF_BOOT.index("import os, runpy"):]


def service_plan(env_file, py=None, script=None):
    """What `service install` writes and runs on this system: {"file", "text", "install", "uninstall", "where"}. It
    runs the real paths (links resolved) of this Python and this file, as setup's hooks do."""
    py = py or _real_exe()
    if IS_WIN:
        w = os.path.join(os.path.dirname(py), "pythonw.exe")    # no console window
        py = w if os.path.exists(w) else py
    args = [py, "-c", SERVICE_BOOT, script or _real_script(), "service", "run", "--env-file", env_file]
    if IS_WIN:
        user = "%s\\%s" % (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", ""))
        text = """<?xml version="1.0" encoding="UTF-16"?>
<Task version="1.2" xmlns="http://schemas.microsoft.com/windows/2004/02/mit/task">
  <RegistrationInfo><Description>Studio Lock: shares this computer between AI agents.</Description></RegistrationInfo>
  <Triggers><LogonTrigger><Enabled>true</Enabled><UserId>%s</UserId></LogonTrigger></Triggers>
  <Principals><Principal id="Author"><UserId>%s</UserId><LogonType>InteractiveToken</LogonType>
    <RunLevel>LeastPrivilege</RunLevel></Principal></Principals>
  <Settings><MultipleInstancesPolicy>IgnoreNew</MultipleInstancesPolicy>
    <DisallowStartIfOnBatteries>false</DisallowStartIfOnBatteries><StopIfGoingOnBatteries>false</StopIfGoingOnBatteries>
    <ExecutionTimeLimit>PT0S</ExecutionTimeLimit><RestartOnFailure><Interval>PT1M</Interval><Count>999</Count>
    </RestartOnFailure></Settings>
  <Actions Context="Author"><Exec><Command>%s</Command><Arguments>%s</Arguments></Exec></Actions>
</Task>
""" % (_xml(user), _xml(user), _xml(args[0]), _xml(subprocess.list2cmdline(args[1:])))
        f = path("service-task.xml")
        return {"file": f, "text": text, "encoding": "utf-16", "where": "a Scheduled Task named %r" % SERVICE_TASK,
                "command": args[0], "arguments": subprocess.list2cmdline(args[1:]),
                "install": [["schtasks", "/Create", "/TN", SERVICE_TASK, "/XML", f, "/F"],
                            ["schtasks", "/Run", "/TN", SERVICE_TASK]],
                "uninstall": [["schtasks", "/End", "/TN", SERVICE_TASK], ["schtasks", "/Delete", "/TN", SERVICE_TASK,
                                                                           "/F"]]}
    if sys.platform == "darwin":
        f = os.path.expanduser("~/Library/LaunchAgents/%s.plist" % SERVICE_LABEL)
        log = path("service.log")
        text = """<?xml version="1.0" encoding="UTF-8"?>
<!DOCTYPE plist PUBLIC "-//Apple//DTD PLIST 1.0//EN" "http://www.apple.com/DTDs/PropertyList-1.0.dtd">
<plist version="1.0"><dict>
  <key>Label</key><string>%s</string>
  <key>ProgramArguments</key><array>%s</array>
  <key>RunAtLoad</key><true/>
  <key>KeepAlive</key><dict><key>SuccessfulExit</key><false/></dict>
  <key>AbandonProcessGroup</key><true/>
  <key>StandardOutPath</key><string>%s</string>
  <key>StandardErrorPath</key><string>%s</string>
</dict></plist>
""" % (SERVICE_LABEL, "".join("<string>%s</string>" % _xml(a) for a in args), _xml(log), _xml(log))
        dom = "gui/%d" % os.getuid()
        return {"file": f, "text": text, "where": "a LaunchAgent (%s)" % f,
                "install": [["launchctl", "bootout", "%s/%s" % (dom, SERVICE_LABEL)], ["launchctl", "bootstrap", dom, f]],
                "uninstall": [["launchctl", "bootout", "%s/%s" % (dom, SERVICE_LABEL)]]}
    unit = "studio-lock.service"
    f = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "systemd", "user", unit)
    q = " ".join('"%s"' % a.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$")
                 for a in args)
    text = ("[Unit]\nDescription=Studio Lock: shares this computer between AI agents\n\n[Service]\nExecStart=%s\n"
            "Restart=on-failure\nRestartSec=10\n# Stopping the service never stops the jobs it started\n"
            "KillMode=process\n\n[Install]\nWantedBy=default.target\n" % q)
    return {"file": f, "text": text, "where": "a systemd user service (%s)" % f,
            "install": [["systemctl", "--user", "daemon-reload"], ["systemctl", "--user", "enable", "--now", unit]],
            "uninstall": [["systemctl", "--user", "disable", "--now", unit], ["systemctl", "--user", "daemon-reload"]]}


def service_command(a):
    env_file = path("service-env.json")
    if a.action == "run":
        return service_run(a.env_file, a.seconds)
    why = service_unavailable() if a.action == "install" and not a.dry_run else None
    if why:                                             # never 0: nothing was installed, for an agent or a person
        print("studio_lock: no background service was installed: %s. Nothing is lost: tickets' runners ask for "
              "their own turns and every command works without it. To have it anyway, keep `studio_lock service "
              "run` open in a terminal%s." % (why, " on the host" if "container" in why else ""))
        return SERVICE_UNAVAILABLE
    plan = service_plan(env_file)
    if a.action == "status":
        d = service_alive()
        print("studio_lock: service %s; %s." % (
            "installed as %s" % plan["where"] if os.path.exists(plan["file"]) or IS_WIN and _win_task_exists() else
            "not installed (`studio_lock setup` or `studio_lock service install` installs it)",
            "running as process %s since %s" % (d["pid"], d.get("started")) if d else "not running (everything "
            "still works: tickets' runners ask for themselves)"))
        return 0
    if a.dry_run:
        print("studio_lock: `service %s` would %s %s and run:\n%s\n%s" % (
            a.action, "write" if a.action == "install" else "remove", plan["file"],
            "\n".join("  " + subprocess.list2cmdline(c) for c in plan[a.action]),
            plan["text"] if a.action == "install" else ""))
        return 0
    state = setup_service_state(plan)
    if state == "other":
        print("studio_lock: not done: %s holds a service definition that isn't Studio Lock's, so it was left alone. "
              "If it is an old Studio Lock you changed by hand, remove it with the system's own tools first." %
              plan["where"])
        return 1
    if a.action == "install":                           # an agent may install it, from a path it can't have picked
        risk = setup_path_risk()
        if risk:
            print(setup_risk_advice(*risk, command="service install"))
            return 1
        why = service_check(env_file)
        if why:
            print("studio_lock: not done: %s" % why)
            return 1
        bad = service_install(plan, env_file)
    else:
        if state == "missing":
            print("studio_lock: the background service isn't installed; nothing to remove.")
            return 0
        bad = service_uninstall(plan)                   # anyone may remove it
    audit("service", "%s the background service (%s)" % (a.action, plan["where"]), by=agent_here() or "a command",
          problems="; ".join(bad) or None)
    if bad:
        print("studio_lock: the service %s hit trouble: %s" % (a.action, "; ".join(bad)))
        return 1
    print("studio_lock: done: the background service is %s (%s).%s" % (
        "installed and starts at each login" if a.action == "install" else "removed", plan["where"],
        " To keep it running after you log out: loginctl enable-linger" if a.action == "install" and not IS_WIN
        and sys.platform != "darwin" else ""))
    return 0


def service_run_commands(cmds):
    """Runs the system's own commands for the service; the problems, if any."""
    bad = []
    for c in cmds:
        try:
            p = subprocess.run(c, capture_output=True, text=True, timeout=60)
            if p.returncode != 0 and c[1:2] not in (["bootout"], ["/End"]):    # not running yet is fine
                bad.append("%s: %s" % (" ".join(c[:3]), (p.stderr or p.stdout).strip()[:200]))
        except (OSError, subprocess.TimeoutExpired) as e:
            bad.append("%s: %s" % (" ".join(c[:3]), e))
    return bad


def service_install(plan, env_file):
    """Writes the service's definition and registers it with the system; the problems, if any."""
    write_json(env_file, {"env": {k: os.environ[k] for k in SERVICE_ENV if os.environ.get(k)}})
    os.makedirs(os.path.dirname(plan["file"]), exist_ok=True)
    with open(plan["file"], "w", encoding=plan.get("encoding", "utf-8")) as f:
        f.write(plan["text"])
    return service_run_commands(plan["install"])


def service_uninstall(plan):
    """Unregisters the service and removes its definition; the problems, if any."""
    bad = service_run_commands(plan["uninstall"])
    try:
        os.remove(plan["file"])                         # on Windows the task's XML copy beside Studio Lock's files
    except OSError:
        pass
    return bad


def service_check(env_file):
    """Why a service definition can't be written with these values, or None: every value that goes into it (Python,
    studio_lock.py, Studio Lock's home, the env file, the definition's own path) must be free of line breaks, control
    and format characters, quotes, $, `, ! and %, and Studio Lock's home must not be in a temporary folder, belong to
    another user or be changeable by anyone."""
    values = [("Python", _real_exe()), ("studio_lock.py", _real_script()), ("Studio Lock's home", home_dir()),
              ("the service's settings file", env_file)]
    for name, v in values:
        why = setup_path_problem(v)
        if why:
            return "%s: %s, so no service was installed" % (name, why)
    why = _path_risk(home_dir())
    if why:
        return ("Studio Lock's home: %s, so no service was installed (point STUDIO_LOCK_HOME at a folder only you can "
                "write, or leave it unset)" % why)
    return None


TASK_UNKNOWN = object()     # schtasks couldn't say (a timeout, no access): never read as "not registered"


def win_task_query():
    """Windows: the Scheduled Task named SERVICE_TASK as the system holds it (its XML), None when it is not
    registered, or TASK_UNKNOWN. schtasks' error text is in the system's language, so "not registered" is decided by
    a second, successful query that lists every task by name and doesn't have it; any other failure is unknown."""
    try:
        p = subprocess.run(["schtasks", "/Query", "/TN", SERVICE_TASK, "/XML"], capture_output=True, text=True,
                           errors="replace", timeout=20)
        if p.returncode == 0 and (p.stdout or "").strip():
            return p.stdout
        every = subprocess.run(["schtasks", "/Query", "/FO", "CSV", "/NH"], capture_output=True, text=True,
                               errors="replace", timeout=60)
    except (OSError, subprocess.TimeoutExpired, UnicodeDecodeError):
        return TASK_UNKNOWN
    if every.returncode != 0 or not (every.stdout or "").strip():
        return TASK_UNKNOWN
    names = set(re.findall(r'^"\\?([^"\n]*)"', every.stdout, re.M))
    return TASK_UNKNOWN if SERVICE_TASK in names else None    # listed, yet its XML can't be read: unknown


def service_query_task():
    """Windows: the task's XML, or None (not registered or unknown; see win_task_query for which)."""
    got = win_task_query()
    return None if got is TASK_UNKNOWN else got


def _task_action(xml):
    """(command, arguments) of a task's one Exec action, or None."""
    import xml.etree.ElementTree as ET
    try:
        root = ET.fromstring(re.sub(r"^\s*<\?xml[^>]*\?>", "", xml or "", count=1))
    except ET.ParseError:
        return None
    ns = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
    execs = root.findall(".//%sExec" % ns)
    if len(execs) != 1 or len(root.findall(".//%sActions/*" % ns)) != 1:
        return None
    return (execs[0].findtext(ns + "Command") or "").strip(), (execs[0].findtext(ns + "Arguments") or "").strip()


def _win_task_exists():
    return win_task_query() is not None                 # registered, or unknown: never "missing" on a failure


# ================================================================ Studio Lock 4, milestone 4b: the open tool catalog
# Every program is measured by what it really uses, whether it is in here or not. The catalog only adds what can't be
# measured: a friendly name and kind, default ports (hints for naming a listening server), the tool's own command to
# list and unload idle models (run only by the memory guard, only against a server with no request in flight), its own
# stop command (only ever printed, never run: daemons are left alone), width knobs (variables that set its worker
# count, used by right-sizing), and model folders with the tool's own remove command (the disk report prints it, never
# runs it). A field stays empty unless the tool's own docs give it. A catalog.json beside the config extends it, same
# fields ({"tools": [{"name": ..., "programs": [...], ...}]}); an entry with a known name replaces its fields. There an
# unload command must start with one of the entry's own programs, and a knob must end like a worker count (THREADS,
# JOBS, WORKERS, PROCS, LEVEL, COUNT, PARALLEL). Sources, checked Dec 2026: Ollama's docs (CLI: ps, stop, rm; FAQ: port
# 11434, model folders), LM Studio's CLI docs (lms unload --all), the llama.cpp server README (LLAMA_ARG_THREADS; port
# 8080, 9931 in newer builds), GPT4All's wiki (4891), ComfyUI's docs (8188), the Gradle docs (gradle --stop), and the
# M4a width sources. Other ports are each project's usual default, used only to name what listens.

def _tool(name, friendly, cat, programs="", ports=(), ls=None, unload=None, stop=None, knobs="", models=(), rm=None):
    return {"name": name, "friendly": friendly, "category": cat, "programs": programs.split("|") if programs else [],
            "ports": list(ports), "list": ls, "unload": unload, "stop": stop, "knobs": knobs.split(),
            "models": list(models), "remove": rm}


TOOLS = [
    _tool("ollama", "Ollama", "llm", "ollama", (11434,), ["ollama", "ps"], ["ollama", "stop", "{model}"],
          models=("~/.ollama/models", "/usr/share/ollama/.ollama/models"), rm=["ollama", "rm", "{model}"]),
    _tool("lm-studio", "LM Studio", "llm", "lms|lm studio|lm-studio|lmstudio", (1234,), None,
          ["lms", "unload", "--all"], models=("~/.lmstudio/models", "~/.cache/lm-studio/models")),
    _tool("llama-cpp", "llama.cpp", "llm", "llama-server|llama-cli", (8080, 9931), knobs="LLAMA_ARG_THREADS"),
    _tool("vllm", "vLLM", "llm", "vllm", (8000,)),
    _tool("mlx", "MLX", "llm", "mlx_lm.server|mlx_lm.generate|mlx_lm", (8080,)),
    _tool("koboldcpp", "KoboldCpp", "llm", "koboldcpp*", (5001,)),
    _tool("text-generation-webui", "text-generation-webui", "llm", "text-generation-webui", (7860,)),
    _tool("jan", "Jan", "llm", "jan", (1337,)),
    _tool("gpt4all", "GPT4All", "llm", "gpt4all", (4891,)),
    _tool("localai", "LocalAI", "llm", "local-ai|localai", (8080,)),
    _tool("comfyui", "ComfyUI", "image", "comfyui|comfy", (8188,)),
    _tool("sd-webui", "Forge and AUTOMATIC1111", "image", "stable-diffusion-webui|stable-diffusion-webui-forge",
          (7860,)),
    _tool("invokeai", "InvokeAI", "image", "invokeai-web|invokeai", (9090,)),
    _tool("fooocus", "Fooocus", "image", "fooocus", (7865,)),
    _tool("sdnext", "SD.Next", "image", "sdnext", (7860,)),
    _tool("whisper-cpp", "whisper.cpp", "audio", "whisper-cli|whisper-server", (8080,)),
    _tool("faster-whisper", "faster-whisper", "audio", "faster-whisper|whisper-ctranslate2"),
    _tool("kokoro", "Kokoro", "audio", "kokoro|kokoro-tts", (8880,)),
    _tool("chatterbox", "Chatterbox", "audio", "chatterbox"),
    _tool("xtts", "Coqui XTTS", "audio", "tts|tts-server", (5002,)),
    _tool("piper", "Piper", "audio", "piper"),
    _tool("rvc", "RVC", "audio", "rvc"),
    _tool("audiocraft", "AudioCraft and MusicGen", "audio", "audiocraft|musicgen"),
    _tool("blender", "Blender", "3d", "blender"),
    _tool("trellis", "TRELLIS", "3d", "trellis"),
    _tool("hunyuan3d", "Hunyuan3D", "3d", "hunyuan3d*"),
    _tool("triposr", "TripoSR", "3d", "triposr"),
    _tool("ffmpeg", "FFmpeg", "media", "ffmpeg"),
    _tool("handbrake", "HandBrake", "media", "handbrakecli|handbrake|ghb"),
    _tool("resolve", "DaVinci Resolve", "video", "resolve|davinci resolve"),
    _tool("obs", "OBS", "media", "obs|obs64"),
    _tool("godot", "Godot", "engine", "godot*"),
    _tool("unity", "Unity", "engine", "unity"),
    _tool("unreal", "Unreal", "engine", "unrealeditor|unrealeditor-cmd"),
    _tool("gradle", "Gradle", "build", "gradle|gradlew", stop=["gradle", "--stop"]),
    _tool("xcode", "Xcode", "build", "xcodebuild"),
    _tool("pytest-xdist", "pytest-xdist", "build", knobs="PYTEST_XDIST_AUTO_NUM_WORKERS"),
    _tool("python", "Python 3.13+", "build", knobs="PYTHON_CPU_COUNT"),
    _tool("cmake", "CMake and CTest", "build", "cmake|ctest", knobs="CMAKE_BUILD_PARALLEL_LEVEL CTEST_PARALLEL_LEVEL"),
    _tool("cargo", "Cargo", "build", "cargo", knobs="CARGO_BUILD_JOBS"),
    _tool("go", "Go", "build", knobs="GOMAXPROCS"),
    _tool("math", "rayon, OpenMP, MKL, OpenBLAS, numexpr, Accelerate", "build",
          knobs="RAYON_NUM_THREADS OMP_NUM_THREADS MKL_NUM_THREADS OPENBLAS_NUM_THREADS NUMEXPR_MAX_THREADS "
                "VECLIB_MAXIMUM_THREADS"),
    _tool("docker", "Docker", "container", "docker|dockerd|com.docker.backend"),
    _tool("wsl", "WSL", "container", "wsl|vmmem|vmmemwsl"),
]
TOOL_CATEGORIES = ("llm", "image", "video", "audio", "3d", "media", "engine", "build", "container")
TYPE_OF_CATEGORY = {"llm": "ai", "image": "ai", "audio": "ai", "3d": "render", "video": "render", "media": "render"}
KNOB_OK = re.compile(r"^[A-Z][A-Z0-9_]{0,62}(THREADS|JOBS|WORKERS|PROCS|LEVEL|COUNT|PARALLEL)$")
_TOOLS = {}
CATALOG_COMMANDS = ("list", "unload", "stop", "remove")


def tools():
    """The catalog: the built-in table plus catalog.json beside the config. Read again when that file changes; a bad
    entry is skipped (and the history says why), never fatal. catalog.json may add tools and give names, categories,
    programs, ports, models and width knobs; commands (list, unload, stop, remove) come only from the built-in table,
    and a built-in tool that has one keeps its own programs, so no file can make Studio Lock run something else."""
    cp = os.path.join(os.path.dirname(os.path.abspath(config_path())), "catalog.json")
    try:
        key = (cp, os.path.getmtime(cp))
    except OSError:
        key = (cp, None)
    if _TOOLS.get("key") == key:
        return _TOOLS["list"]
    out = {t["name"]: dict(t) for t in TOOLS}
    for e in ((_read_json(cp, {}) or {}).get("tools") or []) if key[1] else []:
        try:
            out[e["name"]] = t = dict(out.get(e["name"]) or _tool(str(e["name"]), str(e["name"]), "build"))
            own = any(t.get(k) for k in CATALOG_COMMANDS)    # a built-in tool with a command of its own
            for k, v in e.items():
                if k not in t or k == "name" or k in CATALOG_COMMANDS or (k == "programs" and own):
                    continue
                if k in ("friendly", "category"):
                    t[k] = str(v) if k == "friendly" or v in TOOL_CATEGORIES else t[k]
                elif k == "ports":
                    t[k] = [int(x) for x in v if 0 < int(x) < 65536]
                elif k == "knobs":
                    t[k] = [str(x) for x in v if KNOB_OK.match(str(x))]
                elif k == "models":                     # only folders inside the home folder, never / or C:\\
                    t[k] = [str(x) for x in v if isinstance(x, str) and _under_home(x)]
                elif v is None or (isinstance(v, list) and all(isinstance(x, str) for x in v)):
                    t[k] = v
        except (KeyError, TypeError, ValueError) as ex:
            log_event("catalog_skipped", why="%s: %s" % (type(ex).__name__, ex))
    for t in out.values():
        t["rx"] = tool_rx(t)
    _TOOLS.update(key=key, list=list(out.values()))
    return _TOOLS["list"]


def _under_home(p):
    home = os.path.normcase(os.path.realpath(os.path.expanduser("~")))
    got = os.path.normcase(os.path.realpath(os.path.expanduser(p)))
    return got != home and got.startswith(home.rstrip("\\/") + os.sep)


def tool_rx(t):
    """A tool's programs as one pattern over a process's name and command line ("name*" also matches name-1.2)."""
    if not t["programs"]:
        return None
    alts = "|".join(re.escape(x.rstrip("*").lower()) + (r"[\w.-]*" if x.endswith("*") else "") for x in t["programs"])
    return re.compile(r"(^|[\\/\s])(%s)(\.exe|\.app|\.x86_64|\.sh)?(\s|$)" % alts)


def tool_of(text, ports=()):
    """The catalog entry a process is (by its program, else by a default port it listens on), or None."""
    low = (text or "").lower()
    for t in tools():
        if t["rx"] and t["rx"].search(low):
            return t
    return next((t for t in tools() if t["category"] in ("llm", "image", "audio", "3d") and set(t["ports"]) &
                 set(ports)), None)


def width_vars():
    """The worker-count variables right-sizing sets (only where the caller set none): the catalog's knobs."""
    return [k for t in tools() for k in t["knobs"] if k != "VECLIB_MAXIMUM_THREADS" or sys.platform == "darwin"]


# ================================================================ Studio Lock 4, milestone 4b: graphics memory
# Graphics memory is booked like regular memory, per card: a job learns its peak graphics memory from real use (the
# whole job tree's, read every few seconds), and books that much on one card, so a chat model, a voice model and an
# image model share a card when they fit; a card keeps a little room for the desktop. Readings: nvidia-smi (each card's
# size and use, each process's use), Linux amdgpu files (each card's size and use) and the kernel's per-process DRM
# readings, Windows' performance counters for any vendor (each process's dedicated use; a card's size from the
# registry when it can be matched). On unified memory (Apple Silicon, AMD's Strix Halo with a small carve-out) graphics
# memory is regular memory, so the memory rules cover it and graphics jobs share the chip. The v3 slot stays the
# fallback: a job that names gpu without a learned need books the whole card (any card, if nothing can be read), and
# a booking from v3 or the kit blocks graphics for everyone, as before. A job that used several cards books them all.
# Video encoders are counted: `encoder` is a resource several jobs share up to the number of encode engines readable
# (Windows counters; one per NVIDIA card; "encoders" in the config wins), taken by itself by an ffmpeg or HandBrake
# command that asks for a hardware encoder.

GPU_KEEP = (0.5, 0.10)          # GB, share of a card: the larger stays free for the desktop
GPU_SMALL_GB = 4.0              # a "card" smaller than this is a unified-memory carve-out, not a card to book
_GPU = {}


def _fake_gpu():
    f = pinned_reading("STUDIO_LOCK_FAKE_GPU")         # tests: "nv0:24:2:Name,nv1:12:0" | "unified" | "none"
    if f is None:
        return None
    if f in ("unified", "none"):
        return {"cards": [], "unified": f == "unified", "encoders": 0}
    cards = []
    for x in f.split(","):
        k = x.split(":")
        cards.append({"id": k[0], "total_gb": float(k[1]), "used_gb": float(k[2]), "name": k[3] if len(k) > 3 else
                      k[0], "src": "test", "uuid": "GPU-" + k[0], "encoder": True})
    return {"cards": cards, "unified": False, "encoders": len(cards)}


# NVIDIA chips that share the computer's memory instead of having their own: DGX Spark's GB10 (Arm Linux), RTX Spark's
# N1X and N1 (Windows on Arm), and the Jetson parts. On them nvidia-smi says "Not Supported" or "[N/A]" for the memory
# size and use (NVIDIA's DGX Spark known issues and GB10 FAQ: "only reports memory utilization when there is a
# dedicated GPU VRAM"), or, on Windows, gives the size of a small carve-out of the shared memory (the RTX Spark
# porting guide: NVML "reports dedicated memory only. On UMA, that value is the dedicated carveout"). Either way the
# chip is treated as unified memory, like Apple Silicon: graphics jobs share it and the memory rules cover them.
NV_SHARED_RX = re.compile(r"\bGB10\b|\bN1X?\b|RTX Spark|\bThor\b|\bOrin\b|\bXavier\b|\bTegra\b", re.I)
_NV_NUMBER = re.compile(r"^\d+(?:\.\d+)?$")
NV_NO_MEMORY = ("[n/a]", "n/a", "[not supported]", "not supported")   # what a chip with no memory of its own says;
#                         any other text ("[Unknown Error]", "[GPU requires reset]") is a card that can't be read now


def nvidia_smi_here():
    return bool(pinned_reading("STUDIO_LOCK_FAKE_NVIDIA_SMI") or exe("nvidia-smi"))


def nvidia_smi(*args):
    """(exit code, output) of nvidia-smi with these arguments. Tests pin its answers with STUDIO_LOCK_FAKE_NVIDIA_SMI:
    a JSON file of {"the first argument": "what nvidia-smi prints"}, copied from real machines; an argument with no
    answer there fails, as nvidia-smi does for a field the driver doesn't know."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_NVIDIA_SMI")
    if fake:
        with open(fake, encoding="utf-8") as f:
            answers = json.load(f)
        got = answers.get(args[0]) if args else None
        return (0, got) if isinstance(got, str) else (2, "")
    r = subprocess.run([exe("nvidia-smi") or "nvidia-smi"] + list(args), capture_output=True, text=True,
                       encoding="utf-8", errors="replace", timeout=10)
    return r.returncode, r.stdout or ""


def nv_number(v):
    """A number nvidia-smi printed, or None for "[N/A]", "[Not Supported]", "N/A" and the like."""
    v = (v or "").strip()
    return float(v) if _NV_NUMBER.match(v) else None


def nvidia_cards(text):
    """(cards, a chip with shared memory was seen, encode engines) from nvidia-smi's
    "index,uuid,name,memory.total,memory.used[,encoder.stats.sessionCount]" lines. A chip that shares the computer's
    memory is never a card to book: its memory is the computer's memory."""
    cards, shared, enc = [], False, 0
    for line in (text or "").splitlines():
        x = [v.strip() for v in line.split(",")]
        if len(x) < 5 or not x[0].isdigit():
            continue
        total, used = nv_number(x[3]), nv_number(x[4])
        if NV_SHARED_RX.search(x[2]) or total is None and x[3].lower() in NV_NO_MEMORY:
            shared = True                               # "Not Supported" or "[N/A]": no memory of its own
        elif total is None:
            continue                                    # an error: a card, unreadable now (the one-slot rule)
        elif total > 0:
            cards.append({"id": "nv" + x[0], "uuid": x[1], "name": x[2], "total_gb": total / 1024,
                          "used_gb": (used or 0.0) / 1024, "src": "nvidia-smi"})
        enc += 1 if len(x) > 5 and nv_number(x[5]) is not None else 0
    return cards, shared, enc


_ARCH = {}
_ARCH_NAMES = {"amd64": "x64", "x86_64": "x64", "x64": "x64", "arm64": "arm64", "aarch64": "arm64",
               "armv8l": "arm64", "i386": "x86", "i686": "x86", "x86": "x86", "win32": "x86"}
NV_DISCRETE_RX = re.compile(r"GeForce (?:RTX|GTX) \d{3,4}|RTX PRO\b|RTX A\d+|\bRTX \d{4}E?\b|Quadro|TITAN|\bGTX\b",
                            re.I)   # Windows on Arm: only these are cards (an external one); never by size, as RTX
#                                     Spark's carve-out is about 16 GB. Names only: see SUPPORT.md for the limit


def native_arch():
    """{"machine": the processor's own architecture, "python": this Python's, "emulated": bool}, as "x64", "arm64"
    or the system's own name. An x64 Python on Windows on Arm (run by the system's emulation) or under Rosetta on an
    Apple Silicon Mac sees an x64 processor; the system is asked which one it really is. Asked once per process."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_ARCH")      # tests: "arm64" or "arm64/x64" (processor/Python)
    if fake:
        m, _, py = fake.partition("/")
        return {"machine": m, "python": py or m, "emulated": bool(py) and py != m}
    if _ARCH:
        return dict(_ARCH)
    import platform
    import sysconfig
    own = sysconfig.get_platform().rsplit("-", 1)[-1] if IS_WIN else platform.machine()
    py = _ARCH_NAMES.get(own.lower(), own.lower() or "unknown")
    machine = py
    try:
        if IS_WIN:
            import ctypes
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            f = getattr(k, "IsWow64Process2", None)     # Windows 10 1709 and later
            if f is not None:
                f.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.USHORT), ctypes.POINTER(wintypes.USHORT)]
                f.restype = wintypes.BOOL
                k.GetCurrentProcess.restype = wintypes.HANDLE
                proc, nat = wintypes.USHORT(0), wintypes.USHORT(0)
                if f(k.GetCurrentProcess(), ctypes.byref(proc), ctypes.byref(nat)):
                    machine = {0xAA64: "arm64", 0x8664: "x64", 0x014C: "x86"}.get(nat.value, machine)
        elif sys.platform == "darwin" and py == "x64":
            r = subprocess.run([shutil.which("sysctl") or "/usr/sbin/sysctl", "-n", "sysctl.proc_translated"],
                               capture_output=True, text=True, timeout=5)
            machine = "arm64" if r.stdout.strip() == "1" else machine       # Rosetta
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        pass
    _ARCH.update(machine=machine, python=py, emulated=machine != py and not (machine, py) == ("x64", "x86"))
    return dict(_ARCH)


PLATFORM_ROOT = ""              # a prefix for /run, /.dockerenv and /proc/version (tests point it at a made-up tree)


def service_unavailable():
    """Why this Linux system can't keep Studio Lock's background service the usual way (a systemd user service), or
    None. A container (toolbox, distrobox, Docker, Podman), WSL without systemd and a distribution without systemd
    have none; there the service is simply left out, plainly, and everything still works without it."""
    if IS_WIN or sys.platform == "darwin" or not sys.platform.startswith("linux"):
        return None
    r, fake = PLATFORM_ROOT, pinned_reading("STUDIO_LOCK_FAKE_SERVICE_MANAGER")   # tests: "systemd" or "none"
    systemd = fake == "systemd" or not fake and os.path.isdir(r + "/run/systemd/system") and bool(
        shutil.which("systemctl"))
    uid = os.getuid() if hasattr(os, "getuid") else 0
    runtime = os.environ.get("XDG_RUNTIME_DIR") or "/run/user/%d" % uid
    manager = fake == "systemd" or any(os.path.exists(r + d + "/systemd/private") for d in (runtime,
                                                                                         "/run/user/%d" % uid))
    if systemd and manager:
        return None
    if os.path.exists(r + "/run/.containerenv") or os.path.exists(r + "/.dockerenv") or os.environ.get("container"):
        where = ("this runs inside a container (toolbox, distrobox, Docker or Podman), which has no service manager "
                 "of its own, and a service set up from here would start outside it with this container's paths")
    elif in_wsl(r + "/proc/version"):
        where = ("this WSL distribution runs without systemd (turn it on with systemd=true under [boot] in "
                 "/etc/wsl.conf, then `wsl --shutdown`)")
    elif systemd:
        where = "systemd's user manager isn't running for this login (no user session from logind)"
    else:
        where = "this system doesn't run systemd"
    return where


def arch_text():
    """The processor and Python, for selftest: what runs natively and what is emulated, with advice when slow."""
    a = native_arch()
    if not a["emulated"]:
        return "%s, Python runs natively" % a["machine"]
    return ("%s processor, Python is %s under emulation: it works, but the native %s Python from python.org is "
            "faster" % (a["machine"], a["python"], a["machine"]))


def gpu_cards(fresh=False):
    """{"cards": [{"id", "name", "total_gb", "used_gb", "src", "uuid"?}], "unified": bool, "encoders": count}: the
    dedicated graphics cards whose size and use can be read (cached a few seconds)."""
    got = _fake_gpu()
    if got is not None:
        return got
    if not fresh and time.time() - _GPU.get("t", 0) < 5:
        return _GPU["v"]
    cards, small, enc = [], False, 0
    try:
        if nvidia_smi_here():
            for fields in ("index,uuid,name,memory.total,memory.used,encoder.stats.sessionCount",
                           "index,uuid,name,memory.total,memory.used"):
                code, out = nvidia_smi("--query-gpu=" + fields, "--format=csv,noheader,nounits")
                if code == 0:
                    break
            got, small_nv, enc = nvidia_cards(out if code == 0 else "")
            cards, small = cards + got, small or small_nv
        if IS_WIN and native_arch()["machine"] == "arm64":
            cards = [c for c in cards if NV_DISCRETE_RX.search(c["name"])]  # a real card (an external one): kept
            small = small or not cards                  # else the built-in chip shares the memory (Snapdragon, RTX
        elif sys.platform.startswith("linux"):          # Spark, whose carve-out nvidia-smi gives as the size)
            import glob
            for d in sorted(glob.glob("/sys/class/drm/card[0-9]*/device/mem_info_vram_total")):
                dev = os.path.dirname(d)
                with open(d) as f:
                    total = int(f.read()) / 2 ** 30
                with open(os.path.join(dev, "mem_info_vram_used")) as f:
                    used = int(f.read()) / 2 ** 30
                if total < GPU_SMALL_GB:
                    small = True
                    continue
                cards.append({"id": os.path.basename(os.path.dirname(dev)), "name": "AMD graphics (%s)" %
                              os.path.basename(os.path.dirname(dev)), "total_gb": total, "used_gb": used,
                              "src": "amdgpu", "pdev": os.path.basename(os.path.realpath(dev))})
        elif IS_WIN and not cards and not small:        # (an NVIDIA chip with shared memory: its carve-out is
            cards, small, enc = _win_gpu_cards()        # no card to book either)
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    unified = not cards and (sys.platform == "darwin" or small)
    if IS_WIN and not enc:
        enc = _win_encoders()
    v = {"cards": cards, "unified": unified, "encoders": enc}
    _GPU.update(t=time.time(), v=v)
    return v


def _win_gpu_cards():
    """Windows, any vendor: (cards, a small carve-out was seen, encode engines). A card's size comes from the
    registry and its use from the performance counters; they are matched only when there is exactly one of each."""
    import winreg
    sizes = []
    key = r"SYSTEM\CurrentControlSet\Control\Class\{4d36e968-e325-11ce-bfc1-08002be10318}"
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, key) as k:
            for i in range(64):
                try:
                    sub = winreg.EnumKey(k, i)
                except OSError:
                    break
                try:
                    with winreg.OpenKey(k, sub) as a:
                        size = winreg.QueryValueEx(a, "HardwareInformation.qwMemorySize")[0]
                        sizes.append((int(size) / 2 ** 30, str(winreg.QueryValueEx(a, "DriverDesc")[0])))
                except (OSError, ValueError, TypeError):
                    continue
    except OSError:
        pass
    used = (pdh_values([r"\GPU Adapter Memory(*)\Dedicated Usage"]) or {}).get(
        r"\GPU Adapter Memory(*)\Dedicated Usage") or {}
    big = [x for x in sizes if x[0] >= GPU_SMALL_GB]
    luids = [k for k, v in used.items() if v > 64 * 2 ** 20]
    cards = []
    if len(big) == 1 and len(luids) == 1:
        luid = "_".join(luids[0].split("_")[:3])
        cards.append({"id": "win:" + luid, "name": big[0][1], "total_gb": big[0][0], "used_gb": used[luids[0]] / 2 ** 30,
                      "src": "windows", "luid": luid})
        if AMD_APU_RX.search(big[0][1]):                # a built-in chip whose memory is set aside in the firmware
            cards[0].update(apu=True, carveout=True, spill_gb=gpu_spill_total())
    return cards, bool(sizes) and not big, _win_encoders()


# AMD's built-in graphics (Strix Halo's Radeon 8060S and 8050S, the 890M, 880M, 780M and 760M, plain "Radeon(TM)
# Graphics"): its memory is a part of the computer's memory set aside in the firmware (Variable Graphics Memory; 96 GB
# of 128 on a Strix Halo set that way). The carve-out is booked like a card's memory, as it is memory only graphics
# can use; what a job needs past it spills into the computer's memory ("Shared Usage" in Windows' counters), which is
# counted as part of the job's memory. A small carve-out (the firmware's Auto) is no card: everything spills.
AMD_APU_RX = re.compile(r"\bRadeon(?:\(TM\))?\s+(?:(?:8040S|8050S|8060S|\d{3}M)\b|(?:RX\s+)?Vega\s+\d+\s+Graphics\b|"
                        r"Graphics\b)", re.I)
GPU_SPILL_PROC = r"\GPU Process Memory(*)\Shared Usage"
GPU_DEDICATED_PROC = r"\GPU Process Memory(*)\Dedicated Usage"
GPU_SPILL_ADAPTER = r"\GPU Adapter Memory(*)\Shared Usage"


def _fake_spill():
    """Tests: STUDIO_LOCK_FAKE_GPU_SPILL "pid:gb;...;adapter:gb" ("*" for any job's processes), or None."""
    f = pinned_reading("STUDIO_LOCK_FAKE_GPU_SPILL")
    if f is None:
        return None
    out = {}
    for x in f.split(";") if f else []:
        k, gb = x.split(":")
        out[k] = float(gb)
    return out


def win_gpu_counters():
    """Windows: each process's graphics memory, dedicated and shared, in one counter query: {path: {instance: bytes}}
    ({} when the counters can't be read)."""
    try:
        return pdh_values([GPU_DEDICATED_PROC, GPU_SPILL_PROC]) or {}
    except Exception:
        return {}


def gpu_spill(pids, counters=None):
    """GB of graphics memory these processes keep in the computer's own memory (spilled past a card's or a
    carve-out's memory, or all of it on a built-in chip with a small carve-out), or None where that can't be read
    (Windows' counters only)."""
    fake = _fake_spill()
    if fake is not None:
        return sum(gb for k, gb in fake.items() if k.isdigit() and int(k) in set(pids)) + (
            fake.get("*", 0.0) if pids else 0.0)
    if not IS_WIN:
        return None
    got = (counters if counters is not None else win_gpu_counters()).get(GPU_SPILL_PROC)
    if got is None:
        return None
    pids, total = set(pids), 0.0
    for k, v in got.items():
        m = re.match(r"pid_(\d+)_", k)
        if m and int(m.group(1)) in pids and v > 0:
            total += v / 2 ** 30
    return total


def gpu_spill_total():
    """GB of graphics memory in the computer's own memory right now, all programs together, or None."""
    fake = _fake_spill()
    if fake is not None:
        return fake.get("adapter")
    if not IS_WIN:
        return None
    try:
        got = (pdh_values([GPU_SPILL_ADAPTER]) or {}).get(GPU_SPILL_ADAPTER)
    except Exception:
        return None
    return sum(v for v in got.values() if v > 0) / 2 ** 30 if got is not None else None


def graphics_diag(sampler, commit, info, grew=None):
    """Windows, a graphics job: its peaks side by side for the history, in GB, so real machines show whether
    graphics memory (spilled, or a carve-out's) lands in the commit: the job object's own peak commit (before any
    shared daemon's growth, which is its own field), its working set, the graphics memory on the card it booked (on
    the one card it used when it booked none), and its graphics memory in the computer's memory."""
    if not IS_WIN or not sampler or not (info.get("gpu") or sampler.gpu_peak >= 0.1 or sampler.spill_peak >= 0.05):
        return {}
    per = sampler.gpu_card_peak
    card = info.get("gpu_card") or (next(iter(per)) if len(per) == 1 else None)
    d = {"diag_commit_gb": commit, "diag_daemon_growth_gb": grew or None, "diag_working_set_gb": sampler.ws_peak,
         "diag_gpu_dedicated_gb": per.get(card, 0.0) if sampler.gpu_read and card else None,
         "diag_gpu_shared_gb": sampler.spill_peak if sampler.spill_read else None}
    return {k: round(v, 2) for k, v in d.items() if v is not None}


def graphics_memory_text(info=None, total=None):
    """Graphics memory in plain words, for selftest: the carve-out or card, the computer's memory, the spill now."""
    info = info or gpu_cards(fresh=True)
    total = total if total is not None else _mem()[0]
    spill = gpu_spill_total()
    now = "; %.1f GB of graphics memory is in the computer's memory now" % spill if spill is not None else ""
    apu = next((c for c in info["cards"] if c.get("apu")), None)
    if apu:
        return ("%s, a built-in chip with %.0f GB set aside for graphics and %.0f GB left for Windows and programs; "
                "past the %.0f GB, graphics spills into the computer's memory, which the memory rules count%s" % (
                    apu["name"], apu["total_gb"], total or 0, apu["total_gb"], now))
    if info["cards"]:
        return "; ".join("%s: %.0f GB of its own" % (c["name"], c["total_gb"]) for c in info["cards"]) + now
    if info["unified"]:
        small = (" (a small carve-out, such as the firmware's Auto setting, sends it all there: set a larger one "
                 "in the firmware to book graphics memory on its own)" if IS_WIN else "")
        return ("shared: graphics uses the computer's %.0f GB, counted by the memory rules%s%s" % (
            total or 0, small, now))
    return "no graphics memory readable here (graphics jobs take turns)"


def _win_encoders():
    """Windows: the video encode engines the counters show (one instance per engine)."""
    try:
        got = (pdh_values([r"\GPU Engine(*engtype_VideoEncode)\Utilization Percentage"]) or {}).get(
            r"\GPU Engine(*engtype_VideoEncode)\Utilization Percentage") or {}
        return len({re.sub(r"^pid_\d+_", "", k) for k in got})
    except Exception:
        return 0


def gpu_procs(pids, counters=None):
    """{pid: {card id: GB}} of graphics memory these processes use, or None when nothing can be read. `counters`:
    win_gpu_counters() already read for this sample."""
    pids = set(pids)
    f = pinned_reading("STUDIO_LOCK_FAKE_GPU_PROCS")   # tests: "pid:card:gb;..."
    if f is not None:
        out = {}
        for x in f.split(";") if f else []:
            p, card, gb = x.split(":")
            if int(p) in pids:
                out.setdefault(int(p), {})[card] = float(gb)
        return out
    info, out, read = gpu_cards(), {}, False
    try:
        uuids = {c.get("uuid"): c["id"] for c in info["cards"] if c.get("uuid")}
        if uuids:
            code, text = nvidia_smi("--query-compute-apps=pid,gpu_uuid,used_memory", "--format=csv,noheader,nounits")
            for line in text.splitlines() if code == 0 else []:
                x = [v.strip() for v in line.split(",")]
                if len(x) == 3 and x[0].isdigit() and nv_number(x[2]) is not None:     # never "[N/A]"
                    read = True
                    if int(x[0]) in pids:
                        out.setdefault(int(x[0]), {})[uuids.get(x[1], x[1])] = nv_number(x[2]) / 1024
            read = read or code == 0
        if IS_WIN and not out:
            got = (counters if counters is not None else win_gpu_counters()).get(GPU_DEDICATED_PROC)
            if got is not None:
                read = True
                luid = {c.get("luid"): c["id"] for c in info["cards"] if c.get("luid")}
                for k, v in got.items():
                    m = re.match(r"pid_(\d+)_(luid_\w+?_\w+?)_phys", k)
                    if m and int(m.group(1)) in pids and v > 0:
                        card = luid.get(m.group(2), "win")
                        d = out.setdefault(int(m.group(1)), {})
                        d[card] = d.get(card, 0.0) + v / 2 ** 30
        elif sys.platform.startswith("linux") and any(c["src"] == "amdgpu" for c in info["cards"]):
            read = True
            pdev = {c.get("pdev"): c["id"] for c in info["cards"]}
            for p in pids:
                seen = {}
                try:
                    fds = os.listdir("/proc/%d/fdinfo" % p)
                except OSError:
                    continue
                for fd in fds:
                    try:
                        with open("/proc/%d/fdinfo/%s" % (p, fd)) as fh:
                            kv = dict(x.split(":", 1) for x in fh.read().splitlines() if ":" in x)
                    except (OSError, ValueError):
                        continue
                    if "drm-pdev" not in kv or kv["drm-pdev"].strip() not in pdev:
                        continue
                    gb = max([_kib(kv.get(k)) for k in ("drm-memory-vram", "drm-resident-vram", "drm-total-vram")])
                    seen[(kv["drm-pdev"].strip(), kv.get("drm-client-id", fd).strip())] = gb
                for (dev, _), gb in seen.items():
                    if gb > 0:
                        d = out.setdefault(p, {})
                        d[pdev[dev]] = d.get(pdev[dev], 0.0) + gb
    except (OSError, ValueError, subprocess.TimeoutExpired):
        pass
    return out if read else None


def _kib(v):
    m = re.match(r"\s*(\d+)\s*(\w*)", v or "")
    return int(m.group(1)) * {"KiB": 2 ** -20, "MiB": 2 ** -10, "GiB": 1.0}.get(m.group(2), 2 ** -30) if m else 0.0


def learned_gpu(owner, task_type, job, cmd_key):
    """(graphics GB, basis) from 3 or more runs that read a single card's use, or (None, None)."""
    learn = learned_stats().get("learn", {})
    for key in learn_keys(owner, task_type, job, cmd_key):
        if any(len(r) > 8 and r[8] for r in learn.get(key, [])[-10:]):
            return None, "multi"                        # it used several cards: it books all graphics
        got = [r[5] for r in learn.get(key, []) if len(r) > 5 and r[5] is not None][-10:]
        if len(got) >= 3:
            return (math.ceil((quantile(got, 0.9) * 1.15 + 0.25) * 2) / 2 if max(got) >= 0.1 else 0.0,
                    "the learned graphics peak of %d runs" % len(got))
    return None, None


def gpu_exclusive(x):
    """A booking or waiting job that takes all graphics (v3's slot, a whole card): only these keep others out in the
    planner's and the line's view; shared graphics bookings are checked per card when they book."""
    return bool(x.get("gpu")) and not (x.get("gpu_gb") or x.get("gpu_shared"))


def gpu_keep(card):
    return max(GPU_KEEP[0], GPU_KEEP[1] * card["total_gb"])


def graphics_fit(b, c, lv, v4=True):
    """(why it waits or None, the booking's graphics fields). v3 rules for everyone not gated: one slot."""
    holds = [h for h in b["holds"] if h.get("gpu")]
    whole = [h for h in holds if not (h.get("gpu_gb") or h.get("gpu_shared") or h.get("gpu_card"))]
    if not c["gpu"]:
        return None, {}

    def taken(h):
        return "the graphics card is taken by %s for %r until about %s" % (h["owner"], h["job"], ends_at(h))
    if whole:
        return taken(whole[0]), {}                      # a v3, kit or whole-graphics booking: nobody else
    info = gpu_cards() if v4 else {"cards": [], "unified": False}
    if not holds and (lv.get("gpu") or 0) > 60:
        return "the graphics card is busy outside Studio Lock right now (%.0f%%)" % lv["gpu"], {}
    if not v4 or not (info["cards"] or info["unified"]):
        return (taken(holds[0]) if holds else None), {}
    if info["unified"]:                                 # graphics memory is regular memory: the memory rules count it
        return (taken(holds[0]) if any(not h.get("gpu_shared") for h in holds) else None), {"gpu_shared": True}
    need = float(c.get("gpu_gb") or 0)
    if c.get("gpu_multi"):
        return (taken(holds[0]) if holds else None), {}
    best, why = None, None
    for card in sorted(info["cards"], key=lambda x: x["used_gb"] - x["total_gb"]):
        mine = [h for h in holds if h.get("gpu_card") == card["id"]]
        if not need:                                    # no learned need: the whole card, one with no booking
            if not mine:
                out = {"gpu_card": card["id"], "gpu_whole": True}
                if len(info["cards"]) > 1 and card.get("uuid"):
                    out["gpu_pin"] = card["uuid"]       # several cards: the job sees the one it booked
                return None, out
            why = why or taken(mine[0])
            continue
        if any(h.get("gpu_whole") for h in mine):
            why = why or taken(next(h for h in mine if h.get("gpu_whole")))
            continue
        booked, keep = sum(float(h.get("gpu_gb") or 0) for h in mine), gpu_keep(card)
        if booked + need <= card["total_gb"] - keep and card["total_gb"] - card["used_gb"] - need >= keep:
            best = best or card
        else:
            why = why or ("not enough graphics memory: this job needs %.1f GB (%s); on %s %.1f GB of %.0f GB is "
                          "booked and %.1f GB in use" % (need, c.get("gpu_basis") or "learned", card["name"], booked,
                                                         card["total_gb"], card["used_gb"]))
    if best:
        out = {"gpu_card": best["id"], "gpu_gb": need}
        if len(info["cards"]) > 1 and best.get("uuid"):
            out["gpu_pin"] = best["uuid"]
        return None, out
    return why, {}


ENCODER_RX = re.compile(r"_(nvenc|qsv|amf|videotoolbox|vaapi|mf)\b|^(nvenc|qsv|vce|mf|vt)_")


def uses_encoder(cmd):
    """An ffmpeg or HandBrake command that asks for a hardware video encoder."""
    w = words(cmd or [])
    return bool(w) and w[0] in ("ffmpeg", "handbrakecli") and any(ENCODER_RX.search(x) for x in w[1:])


def encoder_auto(a, command):
    """A gated owner's hardware encode (ffmpeg -c:v h264_nvenc, HandBrakeCLI -e nvenc_h265, ...) takes an encoder."""
    if v4_owner(a.owner) and uses_encoder(command) and "encoder" not in (a.resources or []):
        a.resources = list(a.resources or []) + ["encoder"]


def encoder_cap(given=None):
    """How many jobs may use a video encoder at once: "encoders" in the config, else the engines readable, else 1."""
    try:
        return max(1, int(given))
    except (TypeError, ValueError):
        return max(1, gpu_cards().get("encoders") or 1)


def one_at_a_time(names, m=None):
    """The names that only one job uses at a time: every device and port, and the video encoder only when there is
    just one (device_refusal counts the encoders; the line, the planner and urgent work follow the same rule)."""
    names = set(names or [])
    if "encoder" in names and encoder_cap((m or {}).get("encoders")) > 1:
        names.discard("encoder")
    return names


def encoder_refusal(b, cfg):
    """Why a job naming `encoder` waits: every readable video encoder is in use. None otherwise."""
    users = [h for h in b["holds"] if "encoder" in (h.get("resources") or [])]
    cap = encoder_cap(cfg.get("encoders"))
    if len(users) >= max(1, cap):
        return "all %d video encoder%s in use (%s)" % (cap, " is" if cap == 1 else "s are", ", ".join(
            "%s's %r" % (h.get("owner"), h.get("job")) for h in users[:3]))
    return None


# ================================================================ Studio Lock 4, milestone 4b: disk
# Free space is a hard limit: a job whose learned disk growth would push the free space of its drive below a floor
# (the larger of 5 GB and 5% of the drive, at most 20 GB; "disk_floor_gb" in the config) waits, with the reason; growth that running
# jobs learned but haven't used yet counts as taken. A job learns its disk growth like memory: the drop in free space
# on its drive while it runs (its peak, temporary files included), learned only from runs that had the drive to
# themselves (another Studio Lock job on the same drive makes the reading shared, so it is kept but not learned from).
# Disk activity is a soft gate, like the processor: Linux's pressure stall information for io, Windows' disk busy
# percentage (performance counters), not on macOS (nothing cheap to read). `disk report` lists space that could be
# reclaimed, with sizes and paths, and the tool's own command where there is one. It never deletes anything.

DISK_FLOOR = (5.0, 0.05, 20.0)  # GB, share of the drive, GB: the larger of the first two stays free, at most the third
DISK_BUSY = {"psi": 60.0, "busy": 95.0}   # Linux: some io stall share (10 s average); Windows: disk busy percent
SCAN_SECONDS = 3.0              # the disk report stops counting a folder after this long, and says so


def disk_state(where=None):
    """{"free_gb", "total_gb", "vol"} of the drive holding `where` (default: this folder), or None."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_DISK")      # tests: "free=100,total=500"
    try:
        where = where or os.getcwd()
        if fake:
            d = dict(x.split("=") for x in fake.split(","))
            return {"free_gb": float(d["free"]), "total_gb": float(d.get("total", 1000)), "vol": "fake"}
        u = shutil.disk_usage(where)
        return {"free_gb": u.free / 2 ** 30, "total_gb": u.total / 2 ** 30, "vol": str(os.stat(where).st_dev)}
    except (OSError, ValueError, KeyError):
        return None


def disk_floor(cfg, ds):
    """The free space that always stays: disk_floor_gb in the config, else 5% of the drive, at least 5 GB and at
    most 20 GB (5% of a big drive would hold back far more than any job needs)."""
    try:
        return float(cfg["disk_floor_gb"])
    except (KeyError, TypeError, ValueError):
        return min(max(DISK_FLOOR[0], DISK_FLOOR[1] * ds["total_gb"]), DISK_FLOOR[2])


def disk_refusal(cfg, b, c, where=None):
    """Why a job with a learned disk need waits, or None."""
    need = float(c.get("disk_gb") or 0)
    ds = disk_state(where) if need > 0 else None
    if not ds:
        return None
    host = socket.gethostname()
    pending = sum(max(0.0, float(h.get("disk_gb") or 0) - max(0.0, float(h.get("disk_free0") or 0) - ds["free_gb"]))
                  for h in b["holds"] if h.get("disk_vol") == ds["vol"] and h.get("host") in (None, host))
    floor = disk_floor(cfg, ds)
    if ds["free_gb"] - pending - need < floor:
        return ("not enough free disk space: %.1f GB free on this drive%s, this job grows it by about %.1f GB (%s), "
                "and %.1f GB stays free" % (ds["free_gb"], " (%.1f GB of it expected by running jobs)" % pending
                                            if pending > 0.05 else "", need, c.get("disk_basis") or "learned",
                                            floor))
    return None


def learned_disk(owner, task_type, job, cmd_key):
    """(GB a job's disk grows, basis) from 2 or more runs that had their drive to themselves, or (0, None)."""
    learn = learned_stats().get("learn", {})
    for key in learn_keys(owner, task_type, job, cmd_key):
        got = [r[6] for r in learn.get(key, []) if len(r) > 6 and r[6] is not None][-10:]
        if len(got) >= 2:                               # a high quantile, so one odd run doesn't set it
            need = round(quantile(got, 0.9) * 1.1, 1)
            return (need, "the 90th percentile of %d runs" % len(got)) if need >= 0.1 else (0.0, None)
    return 0.0, None


def disk_busy():
    """How busy the disk is: {"psi": share of time some task waited on io} on Linux, {"busy": percent} on Windows,
    {} where it can't be read cheaply (macOS)."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_LIVE")
    if fake:
        d = dict(p.split("=") for p in fake.split(","))
        return {"busy": float(d["disk"])} if "disk" in d else {}
    try:
        if IS_WIN:
            v = (pdh_values([r"\PhysicalDisk(_Total)\% Idle Time"], 1.0) or {}).get(r"\PhysicalDisk(_Total)\% Idle Time")
            return {"busy": round(max(0.0, 100.0 - min(100.0, v["_Total"])), 1)} if v and "_Total" in v else {}
        if sys.platform.startswith("linux"):
            with open("/proc/pressure/io") as f:
                some = f.readline().split()
            return {"psi": float(some[1].split("=")[1])}
    except (OSError, ValueError, IndexError, KeyError, AttributeError):
        pass
    return {}


def disk_busy_refusal(d):
    if d.get("psi") is not None and d["psi"] >= DISK_BUSY["psi"]:
        return "the disk is very busy right now (programs waited on it %.0f%% of the last 10 seconds)" % d["psi"]
    if d.get("busy") is not None and d["busy"] >= DISK_BUSY["busy"]:
        return "the disk is very busy right now (%.0f%% busy)" % d["busy"]
    return None


_PDH = {}


def _pdh_api():
    """pdh.dll with its argument types and structures, set up once per process. Made once on purpose: ctypes keeps
    every pointer type it ever makes, so a structure defined on each call (and a pointer to it) would stay in memory
    for good, a few KB every disk or graphics reading."""
    if _PDH:
        return _PDH
    import ctypes
    from ctypes import wintypes
    pdh = ctypes.WinDLL("pdh")

    class VALUE(ctypes.Structure):
        _fields_ = [("CStatus", wintypes.DWORD), ("doubleValue", ctypes.c_double)]

    class ITEM(ctypes.Structure):
        _fields_ = [("szName", ctypes.c_wchar_p), ("FmtValue", VALUE)]
    H = ctypes.c_void_p
    for name, args in (("PdhOpenQueryW", [wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(H)]),
                       ("PdhAddEnglishCounterW", [H, wintypes.LPCWSTR, ctypes.c_size_t, ctypes.POINTER(H)]),
                       ("PdhCollectQueryData", [H]), ("PdhCloseQuery", [H]), ("PdhRemoveCounter", [H]),
                       ("PdhGetFormattedCounterArrayW", [H, wintypes.DWORD, ctypes.POINTER(wintypes.DWORD),
                                                         ctypes.POINTER(wintypes.DWORD), ctypes.c_void_p])):
        getattr(pdh, name).argtypes, getattr(pdh, name).restype = args, wintypes.DWORD
    _PDH.update(pdh=pdh, H=H, ITEM=ITEM, P_ITEM=ctypes.POINTER(ITEM))
    return _PDH


def pdh_values(paths, gap=0.0):
    """Windows performance counters by their English names: {path: {instance: value}} (two readings `gap` seconds
    apart for rates), or None. Through pdh.dll, no program started."""
    import ctypes
    w = _pdh_api()
    pdh, H = w["pdh"], w["H"]
    q = H()
    if pdh.PdhOpenQueryW(None, 0, ctypes.byref(q)) != 0:
        return None
    try:
        cs = {}
        for p in paths:
            c = H()
            if pdh.PdhAddEnglishCounterW(q, p, 0, ctypes.byref(c)) == 0:
                cs[p] = c
        if not cs:
            return None
        pdh.PdhCollectQueryData(q)
        if gap:
            time.sleep(gap)
            pdh.PdhCollectQueryData(q)
        return _pdh_read(w, cs)
    finally:
        pdh.PdhCloseQuery(q)


def _pdh_read(w, cs):
    """{path: {instance: value}} of counters ({path: counter}) after a collection; a counter with no reading is left
    out."""
    import ctypes
    from ctypes import wintypes
    pdh = w["pdh"]
    out, fmt = {}, 0x00000200 | 0x00008000              # a double, not capped at 100
    for p, c in cs.items():
        size, n = wintypes.DWORD(0), wintypes.DWORD(0)
        if pdh.PdhGetFormattedCounterArrayW(c, fmt, ctypes.byref(size), ctypes.byref(n), None) != 0x800007D2 \
                or not size.value:
            continue                                    # PDH_MORE_DATA tells the size; anything else: no reading
        buf = (ctypes.c_byte * size.value)()
        if pdh.PdhGetFormattedCounterArrayW(c, fmt, ctypes.byref(size), ctypes.byref(n), buf) != 0:
            continue
        items = ctypes.cast(buf, w["P_ITEM"])
        out[p] = {items[i].szName: items[i].FmtValue.doubleValue for i in range(n.value)
                  if items[i].FmtValue.CStatus in (0, 1)}
    return out


LINK_TAGS = (0xA000000C, 0xA0000003)    # Windows reparse tags of a symbolic link and a mount point (a junction)


def _linked(e):
    """A link: a symlink, or on Windows a junction or mount point (pnpm's node_modules). Other Windows reparse points
    (OneDrive's and other cloud files, deduplicated files) are ordinary files and folders here; one whose tag can't be
    read is treated as a link."""
    try:
        if e.is_symlink() or (hasattr(e, "is_junction") and e.is_junction()):
            return True
        st = e.stat(follow_symlinks=False)
        if not getattr(st, "st_file_attributes", 0) & 0x400:   # FILE_ATTRIBUTE_REPARSE_POINT
            return False
        tag = getattr(st, "st_reparse_tag", None)
        return tag is None or tag in LINK_TAGS
    except OSError:
        return True


def _files(root, deadline):
    """The files under a folder (links never followed), until the deadline; then None last, to say it stopped."""
    stack = [root]
    while stack:
        if time.time() >= deadline:                     # >=: Windows' clock moves in steps of about 15 ms
            yield None
            return
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if _linked(e):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            yield e.path
                    except OSError:
                        continue
        except OSError:
            continue


def _size(root, deadline):
    """(GB, complete) of a folder, counted until the deadline. Links (and Windows junctions) are not followed."""
    total, stack = 0, [root]
    while stack:
        if time.time() > deadline:
            return total / 2 ** 30, False
        try:
            with os.scandir(stack.pop()) as it:
                for e in it:
                    try:
                        if _linked(e):
                            continue
                        if e.is_dir(follow_symlinks=False):
                            stack.append(e.path)
                        elif e.is_file(follow_symlinks=False):
                            total += e.stat(follow_symlinks=False).st_size
                    except OSError:
                        continue
        except OSError:
            continue
    return total / 2 ** 30, True


def _last_used_days(p):
    """Days since a file was last used: its access time, except on Windows, where NTFS often doesn't keep that up to
    date, so there only since it was downloaded or changed (see AGE_WORDS)."""
    try:
        st = os.stat(p)
        return (time.time() - (st.st_mtime if IS_WIN else max(st.st_atime, st.st_mtime))) / 86400
    except OSError:
        return None


def _age_words(days):
    return ("downloaded or changed %d days ago" % days if IS_WIN else
            "not used for %d days (by file access time)" % days)


def _cache_dirs():
    """(name, folder, the tool's own command to clean it or None) for package and model caches on this system."""
    h, la = os.path.expanduser("~"), os.environ.get("LOCALAPPDATA") or ""
    mac, win = sys.platform == "darwin", IS_WIN
    xdg = os.environ.get("XDG_CACHE_HOME") or os.path.join(h, ".cache")
    pick = (lambda w, m, lx: w if win else m if mac else lx)
    return [
        ("npm cache", os.path.join(la, "npm-cache") if win else os.path.join(h, ".npm", "_cacache"),
         "npm cache clean --force"),
        ("pip cache", pick(os.path.join(la, "pip", "Cache"), os.path.join(h, "Library", "Caches", "pip"),
                           os.path.join(xdg, "pip")), "pip cache purge"),
        ("Go build cache", os.environ.get("GOCACHE") or pick(os.path.join(la, "go-build"), os.path.join(
            h, "Library", "Caches", "go-build"), os.path.join(xdg, "go-build")), "go clean -cache"),
        ("Yarn cache", pick(os.path.join(la, "Yarn", "Cache"), os.path.join(h, "Library", "Caches", "Yarn"),
                            os.path.join(xdg, "yarn")), "yarn cache clean"),
        ("pnpm store", pick(os.path.join(la, "pnpm", "store"), os.path.join(h, "Library", "pnpm", "store"),
                            os.path.join(h, ".local", "share", "pnpm", "store")), "pnpm store prune"),
        ("Gradle caches", os.path.join(os.environ.get("GRADLE_USER_HOME") or os.path.join(h, ".gradle"), "caches"),
         None),
        ("Cargo registry", os.path.join(os.environ.get("CARGO_HOME") or os.path.join(h, ".cargo"), "registry"), None),
        ("Hugging Face models", os.environ.get("HF_HUB_CACHE") or os.path.join(
            os.environ.get("HF_HOME") or os.path.join(xdg, "huggingface"), "hub"), "hf cache ls, then hf cache rm ID"),
    ]


BUILD_DIRS = {"node_modules": None, "target": ("Cargo.toml", "cargo clean --manifest-path {file}"),
              "build": ("build.gradle", None),       # a Gradle clean runs the folder's own build scripts: no command
              "dist": None, "out": None, ".next": None, ".gradle": None, "__pycache__": None, ".pytest_cache": None,
              ".tox": None, "DerivedData": None, ".build": None}


UNSAFE_ARG = re.compile("[\x00-\x1f\x7f-\x9f\u2028\u2029;&|`$<>(){}\"']")   # a name with any of these gets no command at all


def _invisible(ch):
    """A character that shows as nothing, or as something else: format and control characters (right-to-left marks,
    zero-width spaces), unassigned or private ones, and every space but the plain one."""
    import unicodedata
    cat = unicodedata.category(ch)
    return cat in ("Cc", "Cf", "Cs", "Co", "Cn", "Zl", "Zp") or (cat == "Zs" and ch != " ")


def _win_safe(ch):
    """PowerShell, and the programs it starts (some read the command line in the old Windows code page, where a
    "best fit" turns lookalikes into real quotes, pipes and carets): letters and digits (Lu, Ll, Lt, Lo, Nd) whose
    compatibility form holds no punctuation, and space and . _ - : \\ / ~ (~ for short names such as RUNNER~1,
    literal inside the quotes). Modifier letters (Lm, such as U+02BA or U+02BC), the click letters U+01C0 to U+01C3,
    quotes of any kind, commas (an array), # and dash-like characters never pass."""
    import unicodedata
    if ch in " ._-:\\/~":
        return True
    if unicodedata.category(ch) not in ("Lu", "Ll", "Lt", "Lo", "Nd") or "\u01c0" <= ch <= "\u01c3":
        return False
    return all(c.isalnum() or ord(c) > 127 for c in unicodedata.normalize("NFKC", ch))


def shell_arg(text):
    """One path or model name, quoted for the shell the person pastes into (PowerShell on Windows, a POSIX shell
    elsewhere), or None when it holds anything that could change the command or hide what it does: a folder or
    model name can be chosen by an agent, so a suggested command must never carry one. A leading dash of any kind
    (it would read as an option) gets None too."""
    import unicodedata
    text = str(text)
    if not text or text[0] in "-\u2212" or unicodedata.category(text[0]) == "Pd" or UNSAFE_ARG.search(text) or \
            any(_invisible(ch) for ch in text):
        return None
    if IS_WIN:                                          # always quoted, from a short list of safe characters
        if text[-1] in "\\/" and not re.match(r"^[A-Za-z]:[\\/]$", text):
            text = text.rstrip("\\/")                 # a trailing \ would escape the quote a program reads
        return "'%s'" % text if text and all(_win_safe(ch) for ch in text) else None
    if "\\" in text:
        return None
    import shlex
    return shlex.quote(text)


def build_command(folder, rule):
    """A build folder's own clean command, aimed at its project by an argument (never a cd that could fail and
    leave the command running somewhere else), or None (see shell_arg). Only commands that run none of the
    project's own code (cargo clean --manifest-path doesn't run build.rs); a Gradle clean would run the folder's
    build scripts, so it is never offered."""
    if not rule or not rule[1]:
        return None
    q = shell_arg(os.path.join(folder, rule[0]) if "{file}" in rule[1] else folder)
    return rule[1].replace("{file}", q).replace("{dir}", q) if q else None


OLLAMA_PART = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]*$")
OLLAMA_HOST = re.compile(r"^[A-Za-z0-9][A-Za-z0-9.-]*(:[0-9]{1,5})?$")


def ollama_parse(name):
    """(host, namespace, model, tag) of a model name, the way Ollama reads one: the tag after the last ":" that
    follows the last "/", then the model, the namespace and the host from the right, with the defaults
    registry.ollama.ai, library and latest."""
    host, ns, tag = "registry.ollama.ai", "library", "latest"
    i, j = name.rfind(":"), name.rfind("/")
    if i > j:
        name, tag = name[:i], name[i + 1:]
    parts = name.split("/")
    if len(parts) >= 3:
        host = "/".join(parts[:-2])
    if len(parts) >= 2:
        ns = parts[-2]
    return host, ns, parts[-1], tag


def ollama_name(rel):
    """A model's name from its manifest's path under manifests/, which must be exactly HOST/NAMESPACE/MODEL/TAG
    (split on this system's own separators only). Ollama's short form drops only registry.ollama.ai/library/, so
    another namespace or host is kept (evilns/llama3:latest, hf.co/user/repo:tag). The name is read back the way
    Ollama reads it and must give the same four parts, so the command names the very model whose file was found;
    else None (no command)."""
    seps = [os.sep] + ([os.altsep] if os.altsep else [])
    parts = re.split("|".join(re.escape(x) for x in seps), rel)
    if len(parts) != 4:
        return None
    host, ns, model, tag = parts
    if not OLLAMA_HOST.match(host) or not all(OLLAMA_PART.match(x) and x not in (".", "..") for x in (ns, model, tag)):
        return None
    if host == "registry.ollama.ai":
        name = model if ns == "library" else "%s/%s" % (ns, model)
    else:
        name = "%s/%s/%s" % (host, ns, model)
    name = "%s:%s" % (name, tag)
    return name if ollama_parse(name) == (host, ns, model, tag) else None


def disk_report(roots=(), as_json=False, unused_days=30):
    """`disk report`: space that could be reclaimed, biggest first. Nothing is deleted; the person or agent decides."""
    out = disk_items(roots, unused_days)
    if as_json:
        print(json.dumps(out, indent=1))
        return 0
    items = out["items"]
    print("Studio Lock disk report (nothing was deleted; the person or agent decides)%s" % (
        ": %.1f GB free here, %.1f GB kept free" % (out["free_gb"], out["floor_gb"]) if out["free_gb"] is not None
        else ""))
    for x in items:
        if x["kind"] == "note":
            print("  note: %s: %s" % (x["path"], x["note"]))
            continue
        print("  %8s  %-12s %s%s%s" % ("%s%.1f GB" % ("" if x["complete"] else ">", x["gb"]), x["kind"], x["path"],
                                       "  (%s)" % x["note"] if x["note"] else "",
                                       "\n%24s official command: %s" % ("", x["command"]) if x["command"] else ""))
    if not items:
        print("  nothing found to reclaim")
    return 0


def disk_items(roots=(), unused_days=30):
    """The disk report as data (prints nothing): {"studio_lock", "free_gb", "floor_gb", "items"}."""
    items, roots = [], [os.path.abspath(r) for r in roots or [os.getcwd()]]

    def add(kind, where, gb, done, cmd=None, note=None, unsafe=False):
        if unsafe:                                      # no command for a name that could carry one of its own
            note = "%s; remove it yourself if nothing needs it" % note if note else "remove it yourself if nothing " \
                "needs it"
        if gb >= 0.01 or kind == "worktree":
            items.append({"kind": kind, "path": where, "gb": round(gb, 2), "complete": done, "command": cmd,
                          "note": note})
    for root in roots:
        end = time.time() + SCAN_SECONDS
        try:
            git = exe("git")
            got = subprocess.run([git, "-C", root, "worktree", "list", "--porcelain"], capture_output=True,
                                 text=True, encoding="utf-8", errors="replace",     # Git prints paths in UTF-8
                                 timeout=10).stdout or "" if git else ""
        except (OSError, subprocess.TimeoutExpired):
            got = ""
        trees = [b.splitlines() for b in got.strip().split("\n\n") if b.strip()]
        for i, lines in enumerate(trees):
            wt = lines[0][9:] if lines and lines[0].startswith("worktree ") else None
            if not wt or i == 0:
                continue                                # the main working folder is never a candidate
            if any(x.startswith("prunable") for x in lines):
                add("worktree", wt, 0.0, True, "git worktree prune", "its folder is gone; only git's note of it is left")
                continue
            age = _last_used_days(os.path.join(wt, ".git"))
            try:
                with open(os.path.join(wt, ".git"), encoding="utf-8") as f:
                    age = _last_used_days(os.path.join(f.read().split("gitdir:", 1)[1].strip(), "index")) or age
            except (OSError, IndexError):
                pass
            if age is not None and age >= 14:
                gb, done = _size(wt, time.time() + SCAN_SECONDS)
                q = shell_arg(wt)
                add("worktree", wt, gb, done, "git worktree remove %s" % q if q else None, "not used for %d days" % age,
                    unsafe=q is None)
        stack = [(root, 0)]
        while stack and time.time() < end:
            d, depth = stack.pop()
            try:
                entries = list(os.scandir(d))
            except OSError:
                continue
            names = {e.name for e in entries}
            for e in entries:
                if _linked(e) or not e.is_dir(follow_symlinks=False) or e.name == ".git":
                    continue
                if e.name in BUILD_DIRS:
                    rule = BUILD_DIRS[e.name]
                    if rule and not any(n.startswith(rule[0]) for n in names):
                        continue
                    gb, done = _size(e.path, min(end, time.time() + SCAN_SECONDS))
                    cmd = build_command(d, rule)
                    add("build output", e.path, gb, done, cmd, "delete it yourself, or run your build tool's clean"
                        if rule and not rule[1] else None, unsafe=bool(rule and rule[1]) and cmd is None)
                elif depth < 4:
                    stack.append((e.path, depth + 1))
        if stack:
            items.append({"kind": "note", "path": root, "gb": 0, "complete": False, "command": None,
                          "note": "stopped looking for build folders after %g s" % SCAN_SECONDS})
    for name, where, cmd in _cache_dirs():
        if where and os.path.isdir(where):
            gb, done = _size(where, time.time() + SCAN_SECONDS)
            add("cache", where, gb, done, cmd, name)
    kind = "old model" if IS_WIN else "unused model"   # Windows: no reliable last use, so no "unused" claim
    for tool in tools():
        for folder in (os.path.expanduser(x) for x in tool["models"]):
            man = os.path.join(folder, "manifests")
            end = time.time() + SCAN_SECONDS            # every model folder is walked for at most this long
            if tool["name"] == "ollama" and os.path.isdir(man):
                for mp in _files(man, end):
                    if mp is None:
                        items.append({"kind": "note", "path": man, "gb": 0, "complete": False, "command": None,
                                      "note": "stopped looking for models after %g s" % SCAN_SECONDS})
                        break
                    dp, f = os.path.split(mp)
                    days = _last_used_days(mp)
                    try:
                        layers = (_read_json(mp, {}) or {}).get("layers") or []
                        gb = sum(float(x.get("size") or 0) for x in layers) / 2 ** 30
                    except (TypeError, ValueError, AttributeError):
                        continue
                    model = ollama_name(os.path.relpath(mp, man))
                    if days is not None and days >= unused_days:
                        q = shell_arg(model) if model else None
                        add(kind, mp, gb, True, " ".join(x.replace("{model}", q) for x in tool["remove"])
                            if q and tool.get("remove") else None, "%s model %s, %s; size as its manifest reports it"
                            % (tool["friendly"], model if q else "(a name Studio Lock can't vouch for)",
                               _age_words(days)), unsafe=q is None)
            elif os.path.isdir(folder):
                for mp in _files(folder, end):
                    if mp is None:
                        items.append({"kind": "note", "path": folder, "gb": 0, "complete": False, "command": None,
                                      "note": "stopped looking for models after %g s" % SCAN_SECONDS})
                        break
                    days = _last_used_days(mp)
                    if mp.endswith((".gguf", ".safetensors", ".bin", ".ckpt", ".pt", ".pth", ".onnx")) and \
                            days is not None and days >= unused_days:
                        add(kind, mp, os.path.getsize(mp) / 2 ** 30, True, None,
                            "%s model, %s; remove it in %s" % (tool["friendly"], _age_words(days),
                                                               tool["friendly"]))
    items.sort(key=lambda x: -x["gb"])
    ds = disk_state(roots[0])
    return {"studio_lock": __version__, "free_gb": round(ds["free_gb"], 1) if ds else None,
            "floor_gb": round(disk_floor(load_config(config_path()), ds), 1) if ds else None, "items": items}


# ================================================================ Studio Lock 4, milestone 4a: right-sized jobs
# Most tools start one worker per processor thread, so five agents' jobs each try to take the whole computer. A gated
# owner's job gets a width that fits its share: the shared cores divided by the jobs running (the person's share kept
# out), through settings these tools already read by themselves. Only defaults: a variable the caller set is left
# alone, the command line is never touched, every setting is shown in the job's own output, and `width off` turns it
# all off. The make jobserver is one pool for the whole computer: a named pipe (fifo) in Studio Lock's folder on
# Linux and macOS, a named semaphore on Windows, holding one token per shared core but one (each client has one
# implicit slot, per the GNU make manual). GNU make 4.4+, Ninja 1.13+, Cargo, rustc and GCC's link-time step join it.
# GNU make 4.2 and 4.3 stop with an error on a fifo jobserver, so none is offered while one of those is on PATH. The
# pool is refilled whenever no job holds it (a pipe keeps nothing once nobody has it open; a Windows semaphore ends
# with its last handle), so tokens a crashed client took come back as soon as the computer has no job running.
# The variables come from the tool catalog's width knobs.

def make_ok():
    """True unless a GNU make on PATH would stop on the jobserver: 4.2 and 4.3 on Linux and macOS (a fifo), and on
    Windows any make that isn't a native Windows build (MSYS2's or Cygwin's make treats a semaphore name as fatal).
    No make at all is fine (Ninja and Cargo still join). Cached by the programs' paths and times."""
    found = sorted({os.path.realpath(p) for p in (shutil.which(n) for n in ("make", "gmake", "mingw32-make")) if p})
    try:
        key = [[p, os.path.getmtime(p)] for p in found]
    except OSError:
        return False
    c = _read_json(path("make.json"), {}) or {}
    if c.get("key") == key:
        return bool(c.get("ok"))
    ok = True
    for p in found:
        if sys.platform == "darwin" and p.startswith("/usr/bin/"):
            continue                                    # Apple's GNU make 3.81 (running it may offer an installer)
        try:
            out = subprocess.run([p, "--version"], capture_output=True, text=True, timeout=10).stdout
        except (OSError, subprocess.TimeoutExpired):
            ok = False
            break
        m = re.search(r"GNU Make (\d+)\.(\d+)", out)
        if IS_WIN:
            if not m or re.search(r"msys|cygwin|linux|darwin", out, re.I):
                ok = False
                break
        elif not m or (4, 2) <= (int(m.group(1)), int(m.group(2))) < (4, 4):
            ok = False
            break
    try:
        write_json(path("make.json"), {"key": key, "ok": ok})
    except OSError:
        pass
    return ok


def jobserver_lease(cores):
    """Join the computer's make jobserver for one job: {"flags": the MAKEFLAGS value, "tokens"} plus what keeps it
    open, or None where there can't be one."""
    tokens = max(1, int(cores) - 1)
    try:
        if not make_ok():
            return None
        if IS_WIN:
            import ctypes
            import hashlib
            from ctypes import wintypes
            k = ctypes.WinDLL("kernel32", use_last_error=True)
            k.CreateSemaphoreW.restype = wintypes.HANDLE
            k.CreateSemaphoreW.argtypes = [ctypes.c_void_p, wintypes.LONG, wintypes.LONG, wintypes.LPCWSTR]
            name = "studio_lock_jobserver_" + hashlib.sha1(home_dir().lower().encode("utf-8")).hexdigest()[:8]
            h = k.CreateSemaphoreW(None, tokens, tokens, name)     # an existing one keeps its count
            return {"handle": h, "flags": " --jobserver-auth=%s" % name, "tokens": tokens} \
                if h else None
        import stat
        fifo = path("jobserver.fifo")
        if re.search(r"\s", fifo):
            return None                                 # MAKEFLAGS is split at spaces
        with BoardLock(path("jobserver.lock"), wait=5):
            if not os.path.exists(fifo):
                os.mkfifo(fifo, 0o600)
            s = os.lstat(fifo)
            if not stat.S_ISFIFO(s.st_mode) or s.st_uid != os.getuid():
                return None
            r = os.open(fifo, os.O_RDONLY | os.O_NONBLOCK)
            w = os.open(fifo, os.O_WRONLY | os.O_NONBLOCK)
            d = _read_json(path("jobserver.json"), {}) or {}
            holders = [x for x in d.get("holders") or [] if not proc_gone(x[0], x[1])]
            if not holders:                             # nobody holds it: start the pool full
                try:
                    while os.read(r, 4096):
                        pass
                except BlockingIOError:
                    pass
                os.write(w, b"+" * tokens)
                d["tokens"] = tokens
            me = os.getpid()
            write_json(path("jobserver.json"), {"holders": holders + [[me, pid_start(me)]],
                                                "tokens": d.get("tokens", tokens)})
        n = int(d.get("tokens", tokens))
        return {"fds": (r, w), "flags": " --jobserver-auth=fifo:%s" % fifo, "tokens": n}
    except (OSError, BoardError, AttributeError, ValueError, ImportError):
        return None


def release_lease(w):
    lease = (w or {}).get("lease")
    if not lease:
        return
    try:
        if "handle" in lease:
            import ctypes
            ctypes.windll.kernel32.CloseHandle(ctypes.c_void_p(lease["handle"]))
            return
        with BoardLock(path("jobserver.lock"), wait=5):
            d = _read_json(path("jobserver.json"), {}) or {}
            d["holders"] = [x for x in d.get("holders") or [] if x[0] != os.getpid() and not proc_gone(x[0], x[1])]
            write_json(path("jobserver.json"), d)
    except (OSError, BoardError, AttributeError):
        pass
    finally:
        for fd in lease.get("fds") or ():
            try:
                os.close(fd)
            except OSError:
                pass


JOBSERVER_TOOLS = ("ninja", "cargo")                    # parallel by themselves; `cmake --build` too


def jobserver_fits(command):
    """Only commands already parallel by default join the shared jobserver: a bare make would turn parallel (and a
    makefile that isn't parallel-safe would break)."""
    w = words(command or [])
    return bool(w) and (w[0] in JOBSERVER_TOOLS or (w[0] == "cmake" and "--build" in w))


def cargo_sets_jobs(cwd=None):
    """True when a Cargo config the job would read (this folder and up, then CARGO_HOME) sets build.jobs."""
    d = os.path.abspath(cwd or os.getcwd())
    dirs = []
    while True:
        dirs.append(os.path.join(d, ".cargo"))
        up = os.path.dirname(d)
        if up == d:
            break
        d = up
    dirs.append(os.environ.get("CARGO_HOME") or os.path.expanduser("~/.cargo"))
    for x in dirs:
        for name in ("config.toml", "config"):
            try:
                with open(os.path.join(x, name), encoding="utf-8", errors="replace") as f:
                    if re.search(r"(?m)^\s*(jobs\s*=|build\.jobs\s*=)", f.read(200_000)):
                        return True
            except OSError:
                continue
    return False


def job_width(cfg, h, command=None):
    """The width settings for a gated owner's job, or None. job_env applies them (only where the caller set none)."""
    if not v4_owner(h.get("owner")) or cfg.get("width") is False:
        return None
    pr = load_priorities()
    if setting("width", pr) != "on":
        return None
    m = machine(cfg, v4=True)
    try:
        n = max(1, sum(1 for x in load_board()["holds"] if not x.get("paused")))
    except BoardError:
        n = 1
    width = max(1, m["budget_cores"] // n)
    w = {"n": width, "of": m["budget_cores"], "jobs": n, "set": {}, "observe": observing(cfg, pr), "lease": None,
         "vars": {k: str(width) for k in width_vars()}}
    if h.get("gpu_pin"):                                # several cards: the job sees the one it booked
        w["vars"]["CUDA_VISIBLE_DEVICES"] = h["gpu_pin"]
    if "CARGO_BUILD_JOBS" in w["vars"] and cargo_sets_jobs():
        w["vars"].pop("CARGO_BUILD_JOBS")               # the project's own Cargo setting wins
    if "MAKEFLAGS" not in os.environ and jobserver_fits(command):
        lease = None if w["observe"] else jobserver_lease(m["budget_cores"])
        if lease:
            w["lease"], w["vars"]["MAKEFLAGS"] = lease, lease["flags"]
    return w


def width_text(w):
    if not w or not (w["set"] or set(w["vars"]) - set(w["set"])):
        return None
    nums = sorted(k for k in w["set"] if k not in ("MAKEFLAGS", "CUDA_VISIBLE_DEVICES"))
    bits = ["%s=%d" % (", ".join(nums), w["n"])] if nums else []
    if "CUDA_VISIBLE_DEVICES" in w["set"]:
        bits.append("CUDA_VISIBLE_DEVICES shows it only the graphics card it booked")
    if "MAKEFLAGS" in w["set"]:
        bits.append("MAKEFLAGS joins this computer's shared make jobserver (%d slots)" % (w["lease"]["tokens"] + 1))
    left = sorted(set(w["vars"]) - set(w["set"]))
    return "%s %d of %d shared cores (%d job%s running): %s%s. Only defaults; your command line is untouched." % (
        "would size it to" if w["observe"] else "sized to", w["n"], w["of"], w["jobs"], "" if w["jobs"] == 1 else "s",
        "; ".join(bits) or "nothing to set", "; left as you set them: %s" % ", ".join(left) if left else "")


def width_note(cfg, h, owner, job, command=None):
    """(the width settings or None, a sentence for the job's start line). Audited."""
    try:
        w = job_width(cfg, h, command)
    except Exception as e:                              # sizing never stops a job
        log_event("width_skipped", why="%s: %s" % (type(e).__name__, e))
        return None, ""
    if not w:
        return None, ""
    job_env(width=w)                                    # what it sets, to show before the job starts
    text = width_text(w)
    if text:
        audit("width", "%s's %r: %s" % (owner, job, text), done=not w["observe"], owner=owner, job=job)
    return w, " Width: %s" % text if text else ""


# ================================================================ Studio Lock 4, milestone 4a: urgent work first
# While a job the person marked High or Urgent waits, new jobs of lower priority (the overnight lane too) that would
# take the room it needs wait too, so it gets the next room as soon as running jobs finish. If it still can't fit,
# jobs marked pausable (overnight jobs are, by default) are paused, lowest priority first, just enough to fit it,
# and resume by themselves when it ends. Paused, never stopped; a job not marked pausable is never paused for this.
# Pausing frees memory only where the system can page a paused job out (macOS, Windows, Linux with swap), so on Linux
# without swap only the first step applies.

def person_level(q, pr):
    lvl, src = level_of(q, pr)       # a ready-by time is the agent's choice: it never holds or pauses others
    return lvl if lvl in ("high", "urgent") and src and "set by you" in src and src != READY_BY_WHY else None


def urgent_refusal(b, me, m, pr):
    mine = LEVELS.index(level_of(me, pr)[0])
    mem = sum(counted_mem(h, m.get("beside"), me) for h in b["holds"])
    gpu = any(gpu_exclusive(h) for h in b["holds"])
    for q in b["queue"]:
        lvl = person_level(q, pr) if active(q) and wait_key(q) != wait_key(me) else None
        if lvl and LEVELS.index(lvl) > mine and (
                mem + float(q.get("mem_gb") or 0) + float(me["mem_gb"]) > m["budget_memory_gb"] + 1e-9
                or (me["gpu"] and ((q.get("gpu") and (gpu_exclusive(q) or gpu_exclusive(me))) or gpu or (
                    gpu_exclusive(me) and booked(b)[2])))
                or one_at_a_time(q.get("resources"), m) & set(me["resources"])):
            return "holding new starts for %s's %r (%s, set by the person), so it gets the next room" % (
                q.get("owner"), q.get("job"), lvl.capitalize())
    return None


def swap_ok():
    if IS_WIN or sys.platform == "darwin":
        return True
    try:
        with open("/proc/meminfo") as f:
            return any(line.startswith("SwapTotal:") and int(line.split()[1]) > 0 for line in f)
    except (OSError, ValueError, IndexError):
        return False


def reclaimable(b):
    return sum(float(h.get("mem_gb") or 0) for h in b["holds"] if h.get("paused") == "priority") if swap_ok() \
        else 0.0


def room_to_make(b, me, c, m, pr):
    """The pausable, lower-priority jobs whose pausing would just fit the person's High or Urgent job, or None."""
    lvl = person_level(me, pr)
    if not lvl or not swap_ok():
        return None
    need = sum(counted_mem(h, m.get("beside"), me) for h in b["holds"]) + c["mem_gb"] - m["budget_memory_gb"]
    host = socket.gethostname()
    cands = sorted([h for h in b["holds"] if h.get("pausable") and not h.get("paused") and h.get("job_pid")
                    and h.get("host") in (None, host) and v4_owner(h.get("owner"))
                    and LEVELS.index(level_of(h, pr)[0]) < LEVELS.index(lvl)],
                   key=lambda h: (LEVELS.index(level_of(h, pr)[0]), -float(h.get("mem_gb") or 0)))
    pick, freed = [], 0.0
    for h in cands:
        if freed >= need - 1e-9:
            break
        pick.append(h)
        freed += counted_mem(h, m.get("beside"), me)
    return pick if pick and freed >= need - 1e-9 else None


def make_room(b, me, c, m, pr, pick):
    """Pause the jobs room_to_make picked. True when all were paused. Called with the board locked; marks the
    paused bookings on it."""
    lvl = person_level(me, pr)
    why = "the person's %s job %s's %r needed the room" % (lvl.capitalize(), me.get("owner"), me.get("job"))
    if observing(pr=pr):                                # written down once in a while, not on every ask
        for h in pick:
            audit_once("pause", "pause %s's %r: %s" % (h.get("owner"), h.get("job"), why))
        return False
    try:
        with BoardLock(person_path("guard.lock"), wait=5):
            pp = person_path("paused.json")
            d = _read_json(pp)
            if d is None and os.path.exists(pp):        # damaged: the guard rebuilds it; make no room until then
                return False
            d = d or {}
            t, done = proc_table(), []
            for h in pick:
                x = pause_job(h, t, "priority", why, for_key=wait_key(me), level=level_of(h, pr)[0],
                              record=lambda x: write_json(person_path("paused.json"), {
                                  "items": paused_items(d) + done + [x]}))
                if x:
                    done.append(x)
                    h.update(paused="priority", paused_why=why, paused_for=wait_key(me))
                    audit("pause", "pause %s's %r: %s" % (h.get("owner"), h.get("job"), why), owner=h.get("owner"),
                          job=h.get("job"), ticket=h.get("ticket"))
                    log_event("priority_pause", owner=h.get("owner"), job=h.get("job"), hold=h["id"], why=why,
                              avail_mb=avail_mb()[0], pressure=avail_mb()[1])
            write_json(person_path("paused.json"), {"items": paused_items(d) + done})
    except BoardError:
        return False
    for x in done:
        tk = read_ticket(x["ticket"]) if x.get("ticket") else None
        if tk and tk.get("state") == "running":
            tk["paused"] = why
            save_ticket(tk)
    return len(done) == len(pick)


# ================================================================ Studio Lock 4, milestone 4a: the memory guard
# Automatic out of the box. It watches the system's memory pressure (never sums of process sizes): Linux PSI and
# MemAvailable; Windows free memory, the commit charge and the low-memory notification; Apple Silicon's pressure level,
# free memory and swap growth. In steps:
#   1. Memory tight or critical: no new job starts (running ones go on). Status says why.
#   2. Tight for a few seconds: gentle relief. An idle local model server is asked, through its own official command,
#      to unload its models (at most every 10 minutes). Nothing else is ever touched.
#   3. Critical for about 15 seconds (a leaky bucket), or a job tree growing by 200+ processes in a minute while memory
#      is short: the fastest-growing, lowest-priority job Studio Lock started is paused (suspended, never stopped):
#      its own processes only, never the agent, a shared daemon or anything of the person's. Jobs holding the graphics
#      card go last. Its agent is told why (ticket status, run output), and the person gets a desktop notification
#      where that is cheap (macOS, Linux).
#   4. Memory normal for 30 seconds: paused jobs resume by themselves, one every 20 seconds, most important first.
# `guard ask`: step 3 pauses and then waits for the person (`guard resume ID`, `guard stop ID`, `guard allow ID`).
# `guard off`: none of it. The paused list is saved with each process's start time, so a restart resumes exactly what
# it paused, and the first look after a restart resumes whatever no longer needs to be paused. The person sitting
# down (the using and paused modes, presence) only ever holds new starts; it never pauses anything.
# Whichever Studio Lock process looks first does the look (at most every 2 seconds): the service, or any watched job.

GUARD_TICK_SECONDS = 2
GUARD_BUCKET_SECONDS = 15
GUARD_RESUME_SECONDS = 30
GUARD_RESUME_GAP_SECONDS = 20
GUARD_EFFECT_SECONDS = 45       # after a pause, the next waits this long: paging a paused job out takes a while
RUNAWAY_PROCS = 200
COMMIT_WHY = "the system's commit limit is almost full"
RELIEF_MINUTES = 10
RELIEF_QUIET_SECONDS = 30       # a model server counts as idle after this long with almost no processor use
_RELIEF = {}
_LOWMEM = {}


def _win_low_memory():
    import ctypes
    k = ctypes.windll.kernel32
    if "h" not in _LOWMEM:
        k.CreateMemoryResourceNotification.restype = ctypes.c_void_p
        _LOWMEM["h"] = k.CreateMemoryResourceNotification(0)        # 0: LowMemoryResourceNotification
    k.QueryMemoryResourceNotification.argtypes = [ctypes.c_void_p, ctypes.POINTER(ctypes.c_int)]
    state = ctypes.c_int(0)
    return bool(_LOWMEM["h"] and k.QueryMemoryResourceNotification(_LOWMEM["h"], ctypes.byref(state)) and state.value)


def guard_memory():
    """mem_state plus "swap_gb" (swap in use) and "low" (Windows' low-memory signal)."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_LIVE")      # tests: "...,avail=2,total=64,pressure=critical,swap=3"
    if fake:
        d = dict(p.split("=") for p in fake.split(","))
        return {"total_gb": float(d["total"]) if "total" in d else None, "avail_gb": float(d["avail"]),
                "pressure": d.get("pressure"), "swap_gb": float(d["swap"]) if "swap" in d else None,
                "low": d.get("low") == "1"}
    ms = dict(mem_state(), swap_gb=None, low=False)
    try:
        if IS_WIN:
            ms["low"] = _win_low_memory()
        elif sys.platform == "darwin":
            out = subprocess.run([shutil.which("sysctl") or "/usr/sbin/sysctl", "-n", "vm.swapusage"],
                                 capture_output=True, text=True, timeout=5).stdout
            m = re.search(r"used = ([\d.]+)([MG])", out)
            ms["swap_gb"] = float(m.group(1)) / (1024 if m.group(2) == "M" else 1) if m else None
        else:
            v = {}
            with open("/proc/meminfo") as f:
                for line in f:
                    k, x = line.split(":", 1)
                    v[k] = int(x.split()[0]) / 2 ** 20
            ms["swap_gb"] = v.get("SwapTotal", 0) - v.get("SwapFree", 0)
    except (OSError, ValueError, AttributeError, subprocess.TimeoutExpired):
        pass
    return ms


def pressure_level(ms, st, tnow):
    """("normal" | "tight" | "critical", why or None). Swap growth counts too: the pressure level alone has been
    seen to stay "normal" while a Mac swapped itself to a standstill."""
    crit, tight = [], []
    commit = IS_WIN and ms.get("commit_free_gb") is not None    # Windows' pressure is how full the commit limit is
    if ms.get("pressure") == "critical":
        crit.append(COMMIT_WHY if commit else "the system reports critical memory pressure")
    elif ms.get("pressure") == "warning":
        tight.append("the commit limit is nearly full" if commit else "the system reports memory pressure")
    if ms.get("low"):
        crit.append("Windows reports low memory")
    tot, av = ms.get("total_gb"), ms.get("avail_gb")
    if tot and av is not None:
        if av < max(0.5, 0.05 * tot):
            crit.append("only %.1f GB of %.0f GB free" % (av, tot))
        elif av < max(1.0, 0.10 * tot):
            tight.append("only %.1f GB of %.0f GB free" % (av, tot))
    if ms.get("swap_gb") is not None:
        sw = [x for x in st.get("swap") or [] if tnow - x[0] <= 60] + [[tnow, round(ms["swap_gb"], 3)]]
        st["swap"] = sw
        grew = ms["swap_gb"] - min(x[1] for x in sw)
        if grew >= 1.0:
            crit.append("swap grew %.1f GB in a minute" % grew)
        elif grew >= 0.25:
            tight.append("swap grew %.1f GB in a minute" % grew)
    crit.sort(key=lambda w: w == COMMIT_WHY)            # commit last: alone it only holds new starts (pausing a job
    return ("critical" if crit else "tight" if tight else "normal"), "; ".join(crit or tight) or None   # never
    #                                                     lowers the commit charge)


def _win_job_object_pids(token):
    """Windows: the processes in the job object Studio Lock made for the job with this token (by its name)."""
    if not isinstance(token, str) or not TOKEN_RE.match(token):
        return []
    k = _win_api()["k"]
    h = k.OpenJobObjectW(0x0004, False, _win_job_name(token))   # JOB_OBJECT_QUERY
    if not h:
        return []
    try:
        return _win_job_pids(h)
    finally:
        k.CloseHandle(h)


def job_pids(h, t):
    """{pid: (start, command fingerprint)} of a running booking's job: its own process and descendants (on Windows,
    what is in its job object, when that can be read), each proven to carry the job's marker. Never Studio Lock
    itself or the job's runner, never a shared daemon or an agent (or anything under them)."""
    try:
        root = int(h.get("job_pid"))
    except (TypeError, ValueError):
        return {}
    if not isinstance(h.get("job_token"), str) or not TOKEN_RE.match(h["job_token"]):
        return {}                                       # no proof of origin: never touched
    if root not in t or (h.get("job_pid_start") is not None and pid_start(root) not in (None, h["job_pid_start"])):
        return {}
    pids = subtree(t, root)
    if IS_WIN:                                          # the job object holds exactly what the job started
        try:
            members = set(_win_job_object_pids(h["job_token"])) & set(t)
            pids = (members | {root}) if members else pids
        except Exception:
            pass
    bad = {os.getpid()} | {int(h[k]) for k in ("runner_pid",) if str(h.get(k) or "").isdigit()}
    for p in list(pids):
        if daemon_name(t[p][3]) or agent_in(t[p][3]):
            bad |= subtree(t, p)
    proven = marked(pids - bad, h["job_token"])
    return {p: (pid_start(p), _sig(t[p][3])) for p in sorted(proven)}


def _suspend(pid, stop):
    """Pause (stop=True) or resume one process. Never anything else: no signal that ends a process."""
    try:
        if IS_WIN:
            w = _win_api()
            h = w["k"].OpenProcess(0x0800, False, pid)  # PROCESS_SUSPEND_RESUME
            if not h:
                return False
            try:
                f = w["nt"].NtSuspendProcess if stop else w["nt"].NtResumeProcess
                f.argtypes, f.restype = [w["wintypes"].HANDLE], w["ctypes"].c_long
                return f(h) == 0
            finally:
                w["k"].CloseHandle(h)
        import signal
        os.kill(pid, signal.SIGSTOP if stop else signal.SIGCONT)
        return True
    except (OSError, AttributeError):
        return False


def pause_job(h, t, kind, why, for_key=None, ask=False, level="normal", record=None):
    """Pause a running booking's job (its processes, the job first). The saved item, or None. `record(item)` writes
    the item down BEFORE any signal, so a crash in between never leaves a job frozen with no record (resuming a
    process that was never paused is harmless)."""
    procs = job_pids(h, t)
    if not procs:
        return None
    root = int(h["job_pid"])
    x = {"hold": h["id"], "owner": h.get("owner"), "job": h.get("job"), "ticket": h.get("ticket"), "kind": kind,
         "why": why, "for": for_key, "ask": bool(ask), "time": iso(), "host": socket.gethostname(),
         "procs": [[p, procs[p][0], procs[p][1]] for p in sorted(procs, key=lambda p: (p != root, p))],
         "gpu": bool(h.get("gpu")), "level": level, "token": h.get("job_token")}
    if record:
        record(x)
    x["procs"] = [e for e in x["procs"] if _suspend(e[0], True)]
    return x if x["procs"] else None


def _paused_from_board(h, t):
    """A pause record rebuilt from a booking marked paused (when the paused list itself can't be read): its job's
    processes, proven by the job's marker. Resuming one that isn't stopped is harmless."""
    procs = job_pids(h, t)
    if not procs:
        return None
    root = int(h["job_pid"])
    return {"hold": h["id"], "owner": h.get("owner"), "job": h.get("job"), "ticket": h.get("ticket"),
            "kind": h.get("paused"), "why": h.get("paused_why"), "for": h.get("paused_for"), "ask": False,
            "time": iso(), "host": socket.gethostname(), "gpu": bool(h.get("gpu")), "level": "normal",
            "token": h.get("job_token"),
            "procs": [[p, procs[p][0], procs[p][1]] for p in sorted(procs, key=lambda p: (p != root, p))]}


def resume_item(x, t=None):
    """Resume what the job's marker proves of a pause's record. Returns the recorded processes still there (the same
    start time) whose marker couldn't be read right now: the caller keeps the record and tries again, so a failed
    read never leaves a job frozen with nothing written down. A marker read and missing proves nothing: never
    touched."""
    t = t or proc_table()
    unread = set()
    proven = marked([e[0] for e in x.get("procs") or []], x.get("token"), unread)
    unsure = []
    for p, start, sig in reversed(x["procs"]):
        now_start = pid_start(p)                        # a reused pid is never touched
        same = now_start == start if start is not None and now_start is not None else \
            p in t and _same_process(p, start, sig, t)
        if p in proven and same:
            _suspend(p, False)
        elif p in unread and same:
            unsure.append(p)
    return unsure


def wait_key(q):
    return q.get("ticket") or "%s\n%s" % (q.get("owner"), q.get("job"))


def notify(text):
    """A desktop notification where it is cheap (macOS, Linux with notify-send). Windows: none (status says it)."""
    if pinned_reading("STUDIO_LOCK_FAKE_LIVE"):
        return
    try:
        if sys.platform == "darwin":
            subprocess.run(["osascript", "-e", 'display notification "%s" with title "Studio Lock"' %
                            text.replace('"', "'").replace("\\", "")], capture_output=True, timeout=5)
        elif not IS_WIN and shutil.which("notify-send"):
            subprocess.run(["notify-send", "Studio Lock", text], capture_output=True, timeout=5)
    except (OSError, subprocess.TimeoutExpired):
        pass


def relief_tools():
    """(catalog entry, pattern) for every tool with an unload command (the tool's own, from the catalog)."""
    return [(x, x["rx"]) for x in tools() if x.get("unload") and x["rx"]]


def _relief(t, b, st, obs, tnow):
    """Step 2: ask an idle local model server to unload its models, through its own command. Idle: it used almost no
    processor since the last look and holds no open connection (no request in flight), and no booking names it."""
    busy_words = {w for h in b["holds"] for w in words(str(h.get("job") or "").split()) + list(h.get("resources") or [])}
    for tool, rx in relief_tools():
        name, ls, stop = tool["name"], tool.get("list"), tool["unload"]
        pids = [p for p, r in t.items() if rx.search((r[3] or "").lower())]
        now_cpu = tree_cpu(t, pids) if pids else None
        old = [x for x in ((st.get("relief_cpu") or {}).get(name) or []) if isinstance(x, list) and x[0] is not None
               and tnow - x[1] >= RELIEF_QUIET_SECONDS]
        if not pids or now_cpu is None or not old or name in busy_words or \
                name.split("-")[0] in busy_words or exe(stop[0]) is None:
            continue
        if now_cpu - old[-1][0] > IDLE_CORES * (tnow - old[-1][1]):
            continue                                    # it worked in the last half minute: leave it alone
        conns = tcp_info(set().union(*[subtree(t, p) for p in pids])) or {}
        inflight = conn_on_ports(set(tool["ports"]) | {x for v in conns.values() for x in v["listen"]})
        if inflight is not False or any(v["conn"] for v in conns.values()):
            continue                                    # a request may be in flight (or it can't be told): leave it
        try:
            models, free0 = [None], avail_mb()[0]
            if ls and not obs:                          # observe-only runs nothing, not even the list
                out = subprocess.run([exe(ls[0]) or ls[0]] + ls[1:], capture_output=True, text=True,
                                     timeout=20).stdout.splitlines()[1:]
                models = [x.split()[0] for x in out if x.split()]
            for m in models:
                cmd = [x.replace("{model}", m) if m else x for x in stop]
                text = "unload %s's idle model%s (%s) to free memory" % (name, " " + m if m else "s", " ".join(cmd))
                if not obs:
                    subprocess.run([exe(cmd[0]) or cmd[0]] + cmd[1:], capture_output=True, timeout=60)
                audit("relief", text, done=not obs)
                free1 = avail_mb()[0]
                log_event("guard_relief", tool=name, model=m, done=not obs, **(
                    {"freed_mb": max(0, free1 - free0)} if not obs and None not in (free0, free1) else {}))
        except (OSError, subprocess.TimeoutExpired, IndexError) as e:
            log_event("guard_relief", tool=name, why="%s: %s" % (type(e).__name__, e))


def guard_tick(force=False, startup=False, cfg=None):
    """One look by the memory guard (at most every 2 seconds, by whichever Studio Lock process gets there first).
    Returns its state, or None when another process is looking right now or something went wrong."""
    if not force:                                       # looked at a moment ago: no lock, no file written
        st = _read_json(person_path("guard.json"), {}) or {}
        if 0 <= time.time() - (_num(st.get("t")) or 0.0) < GUARD_TICK_SECONDS:
            return st
    try:
        with BoardLock(person_path("guard.lock"), wait=1):
            st, marks = _guard_tick(force, startup, cfg)
    except BoardError:
        return None
    except Exception as e:                              # the guard never breaks a booking or a job
        log_event("guard_skipped", why="%s: %s" % (type(e).__name__, e))
        return None
    mark_paused(marks)
    if _RELIEF.pop("due", None):
        spawn_relief()
    return st


def _guard_tick(force, startup, cfg):
    tnow, host = time.time(), socket.gethostname()
    st = _read_json(person_path("guard.json"), {}) or {}
    if not force and 0 <= tnow - (_num(st.get("t")) or 0.0) < GUARD_TICK_SECONDS:   # clock set back: stale
        return st, []
    pr = load_priorities()
    mode, obs = setting("guard", pr), observing(cfg, pr)
    dt = min(10.0, max(0.0, tnow - (_num(st.get("t")) or 0.0))) if st.get("t") else 0.0
    level, why = pressure_level(guard_memory(), st, tnow)
    was = st.get("level") or "normal"
    st.update(t=tnow, time=iso(), level=level, why=why, mode=mode, observe=obs)
    st["bucket"] = max(0.0, float(st.get("bucket") or 0) + (dt if level == "critical" and not
                                                             (why or "").startswith(COMMIT_WHY) else -dt))
    for k in ("normal_since", "short_since", "resumed"):    # the clock set back: no time in the future counts
        if (_num(st.get(k)) or 0.0) > tnow:
            st[k] = tnow
    st["normal_since"] = (st.get("normal_since") or tnow) if level == "normal" else None
    st["short_since"] = (st.get("short_since") or tnow) if level != "normal" else None
    try:
        b = load_board()
    except BoardError:
        b = {"holds": [], "queue": [], "down": {}}
    b["holds"] = [h for h in b["holds"] if not hold_stale(h)]   # a job that died abruptly no longer counts
    holds = [h for h in b["holds"] if h.get("host") in (None, host) and v4_owner(h.get("owner"))
             and h.get("job_pid") and h.get("via") in ("run", "ticket") and not h.get("stand_in")]
    pp = person_path("paused.json")
    d = _read_json(pp)
    lost = d is None and os.path.exists(pp)             # cut off mid-write or damaged: rebuilt below, never emptied
    d = d or {}
    items = [x for x in paused_items(d) if x.get("procs")]
    t = proc_table() if holds or items or level != "normal" or lost else {}
    if lost and t:                                      # the bookings still say what is paused: those jobs' processes
        items = [x for x in (_paused_from_board(h, t) for h in holds if h.get("paused")) if x]
        log_event("paused_list_rebuilt", why="the paused list couldn't be read; %d paused job(s) found on the board"
                  % len(items))
    if not t and (holds or items):                      # the process list couldn't be read: change nothing now
        st.update(t=tnow, time=iso(), level=level, why=why)
        write_json(person_path("guard.json"), st)
        return st, []
    trees = {}
    for h in holds:                                     # each job tree's size over the last minute
        procs = job_pids(h, t)
        gb = sum(((_win_rss(p) or 0.0) if IS_WIN else (t[p][2] or 0.0)) for p in procs)
        trees[h["id"]] = [x for x in (st.get("trees") or {}).get(h["id"], []) if tnow - x[0] <= 70] + [
            [tnow, len(procs), round(gb, 3)]]
    st["trees"] = trees

    def growth(hid):                                    # (GB a minute, processes added in the last minute)
        x = trees.get(hid) or []
        span = x[-1][0] - x[0][0] if len(x) > 1 else 0.0
        return ((x[-1][2] - x[0][2]) * 60 / span if span >= 4 else 0.0), (x[-1][1] - min(y[1] for y in x) if x else 0)
    top = max(holds, key=lambda h: growth(h["id"])[0], default=None)
    st["growing"] = {"owner": top.get("owner"), "job": top.get("job"), "booking": top["id"],
                     "gb_per_min": round(growth(top["id"])[0], 2), "gb": trees[top["id"]][-1][2]} \
        if top and growth(top["id"])[0] > 0.05 else None
    if level != was:
        log_event("memory", level=level, why=why)
        if level != "normal":
            audit("hold", "memory is %s (%s): new jobs wait, running ones go on" % (level, why),
                  done=not obs and mode != "off")
    if level == "critical" and was != "critical":
        g = st["growing"]
        notify("Memory is critically short (%s). New jobs wait.%s" % (why, " Growing fastest: %s's %s (+%.1f GB a "
               "minute)." % (g["owner"], g["job"], g["gb_per_min"]) if g else ""))
    marks, keep, paused, wrote = [], [], {x["hold"] for x in items}, False
    live = {wait_key(h) for h in b["holds"]} | {wait_key(q) for q in b["queue"] if active(q)}
    for x in sorted(items, key=lambda x: (-LEVELS.index(x.get("level") or "normal"), x.get("time") or "")):
        if x.get("host") not in (None, host):
            keep.append(x)
            continue
        if item_ended(x, t):
            marks.append((x, None))                     # it ended while paused
            continue
        if x["kind"] == "priority":
            need = x.get("for") in live
        elif mode == "off":
            need = False
        elif (x.get("ask") and mode == "ask") or level != "normal":    # back to auto: ask-paused ones resume
            need = True
        elif startup:
            need = False
        else:
            need = (tnow - st["normal_since"] < GUARD_RESUME_SECONDS * min(20, 2 ** (int(x.get("n") or 1) - 1))
                    or tnow - float(st.get("resumed") or 0) < GUARD_RESUME_GAP_SECONDS)
        if need or resume_item(x, t):                   # (its marker unreadable right now: kept, tried again)
            keep.append(x)
            continue
        if x["kind"] == "memory":
            st["resumed"] = tnow
        marks.append((x, None))
        text = "resumed %s's %r (%s)" % (x["owner"], x["job"], "memory is back to normal" if x["kind"] == "memory"
                                          else "the urgent job it made room for is done")
        audit("resume", text, owner=x["owner"], job=x["job"], ticket=x.get("ticket"))
        mb, _ = avail_mb()
        before = x.get("avail_mb0")
        log_event("guard_resume", owner=x["owner"], job=x["job"], hold=x["hold"], reason=x["kind"], avail_mb=mb,
                  **({"helped": mb > before} if mb is not None and before is not None else {}))
    fast = [h for h in holds if h["id"] not in paused and growth(h["id"])[1] >= RUNAWAY_PROCS]
    waited = tnow - float(st.get("last_pause") or 0) >= GUARD_EFFECT_SECONDS   # see what the last pause did first
    commit_only = (why or "") in (COMMIT_WHY, "the commit limit is nearly full")   # pausing never lowers commit
    if mode != "off" and holds and waited and (st["bucket"] >= GUARD_BUCKET_SECONDS or (
            fast and level != "normal" and not commit_only)):
        cands = [h for h in (fast or [h for h in holds if growth(h["id"])[0] > 0.05])   # pausing helps only a
                 if h["id"] not in paused and not h.get("guard_allow")]                  # job that grows
        if cands:
            def rank(h):
                r = growth(h["id"])[0]
                return (bool(h.get("gpu")), r <= 0.05, LEVELS.index(level_of(h, pr)[0]), -r,
                        -float(h.get("mem_gb") or 0))
            v = min(cands, key=rank)
            r, n = growth(v["id"])
            reason = "the computer was critically short of memory (%s) and this job %s" % (
                why or "its processes multiplied", "added %d processes in a minute" % n if v in fast else
                "was growing fastest (+%.1f GB a minute)" % r if r > 0.05 else "had the lowest priority")
            text = "pause %s's %r: %s" % (v.get("owner"), v.get("job"), reason)
            if obs:
                audit("pause", text, done=False, owner=v.get("owner"), job=v.get("job"))
            else:
                x = pause_job(v, t, "memory", reason, ask=mode == "ask", level=level_of(v, pr)[0],
                              record=lambda x: write_json(person_path("paused.json"), {"items": keep + [x]}))
                wrote = True
                if x:
                    n = st.setdefault("pauses", {})
                    n[v["id"]] = x["n"] = int(n.get(v["id"]) or 0) + 1       # paused again: it waits longer to resume
                    st["pauses"] = {k: c for k, c in n.items() if k in {h["id"] for h in b["holds"]}}
                    st["last_pause"] = tnow
                    keep.append(x)
                    marks.append((x, ("memory", reason)))
                    audit("pause", text, owner=v.get("owner"), job=v.get("job"), ticket=v.get("ticket"))
                    mb, pressure = avail_mb()
                    x["avail_mb0"] = mb
                    log_event("guard_pause", owner=v.get("owner"), job=v.get("job"), hold=v["id"], why=reason,
                              avail_mb=mb, pressure=pressure)
                    notify("Paused %s's job %s (not stopped): memory was critically short. %s" % (
                        v.get("owner"), v.get("job"), "It resumes by itself." if mode != "ask" else
                        "Run `studio_lock guard resume %s` or `guard stop %s`." % (v["id"], v["id"])))
        st["bucket"] = 0.0
    if level != "normal" and mode != "off" and t:
        _relief_sample(t, st, tnow)
        if tnow - float(st.get("relief") or 0) >= RELIEF_MINUTES * 60 and any(
                v and tnow - v[0][1] >= RELIEF_QUIET_SECONDS for v in st["relief_cpu"].values()):
            st["relief"] = tnow                         # done by a process of its own, outside every lock
            _RELIEF["due"] = True
    elif level == "normal":
        st.pop("relief_cpu", None)
    if wrote or keep != items or d.get("items") != keep:
        write_json(person_path("paused.json"), {"items": keep})
    write_json(person_path("guard.json"), st)
    return st, marks


def _relief_sample(t, st, tnow):
    """Each unloadable server's processor seconds over the last 3 minutes, for the idle check."""
    cpu = st.setdefault("relief_cpu", {})
    for tool, rx in relief_tools():
        pids = [p for p, r in t.items() if rx.search((r[3] or "").lower())]
        c = tree_cpu(t, pids) if pids else None
        keep = [x for x in cpu.get(tool["name"]) or [] if isinstance(x, list) and tnow - x[1] <= 180]
        cpu[tool["name"]] = keep + [[c, tnow]] if c is not None else []


def spawn_relief():
    """Run the unload step in a detached process of its own, so no lock, booking or job waits on a model server."""
    if pinned_reading("STUDIO_LOCK_FAKE_LIVE"):
        return                                          # tests: never a real unload
    try:
        q = dict(stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, close_fds=True)
        if IS_WIN:
            q["creationflags"] = 0x00000008 | 0x00000200 | 0x08000000   # detached, own group, no window
        else:
            q["start_new_session"] = True
        subprocess.Popen(self_command(["_relief"]), **q)
    except OSError as e:
        log_event("guard_relief", why="%s: %s" % (type(e).__name__, e))


def relief_main():
    """`_relief`: one unload pass (one at a time), from the guard's saved samples."""
    try:
        with BoardLock(path("relief.lock"), wait=0):
            st = _read_json(person_path("guard.json"), {}) or {}
            try:
                b = load_board()
            except BoardError:
                b = {"holds": [], "queue": []}
            _relief(proc_table(), b, st, observing(), time.time())
    except BoardError:
        pass
    return 0


def mark_paused(marks):
    """Show pauses and resumes on the bookings (so status and other agents see them) and in tickets."""
    if not marks:
        return
    by = {x["hold"]: v for x, v in marks}
    owed = {x["hold"]: x.get("for") for x, v in marks if v and v[0] == "priority" and x.get("for")}
    try:
        with BoardLock(wait=10):
            b = load_board()
            for h in b["holds"]:
                if h.get("id") in by:
                    for k in ("paused", "paused_why", "paused_for"):
                        h.pop(k, None)
                    if by[h["id"]]:
                        h.update(paused=by[h["id"]][0], paused_why=by[h["id"]][1])
                    if owed.get(h["id"]):
                        h["paused_for"] = owed[h["id"]]
            save_board(b)
    except BoardError:
        pass
    for x, v in marks:
        t = read_ticket(x["ticket"]) if x.get("ticket") else None
        if t and t.get("state") == "running":
            t["paused"] = v[1] if v else None
            save_ticket(t)


def paused_items(d=None):
    """The guard's paused list: only well-formed entries (a broken or forged file never crashes a look)."""
    d = _read_json(person_path("paused.json"), {}) if d is None else d
    items = (d or {}).get("items")
    return [x for x in items if isinstance(x, dict)] if isinstance(items, list) else []


def paused_item(hold_id):
    return next((x for x in paused_items()
                 if x.get("hold") == hold_id), None)


def guard_hold(cfg=None):
    """Why the memory guard holds new starts right now, or None."""
    st = _read_json(person_path("guard.json"), {}) or {}
    if st.get("level") not in ("tight", "critical") or not 0 <= time.time() - (_num(st.get("t")) or 0.0) <= 30:
        return None                                     # old, or from a clock that was set back
    pr = load_priorities()
    if setting("guard", pr) == "off" or observing(cfg, pr):
        return None
    g = st.get("growing")
    return "the memory guard holds new starts: memory is %s (%s); running jobs go on%s" % (
        st["level"], st.get("why"), "; growing fastest: %s's %r (+%.1f GB a minute)" % (
            g["owner"], g["job"], g["gb_per_min"]) if g else "")


def guard_status():
    st = _read_json(person_path("guard.json"), {}) or {}
    fresh = 0 <= time.time() - (_num(st.get("t")) or 0.0) <= 30
    return {"mode": setting("guard"), "level": st.get("level") if fresh else None,
            "why": st.get("why") if fresh else None, "growing": st.get("growing") if fresh else None,
            "paused": [{x: i.get(x) for x in ("hold", "owner", "job", "ticket", "kind", "why", "ask", "time")}
                       for i in paused_items()]}


def guard_command(a):
    if a.action == "show":
        g = guard_status()
        print("studio_lock: memory guard %s; memory %s%s." % (g["mode"], g["level"] or "not looked at lately",
                                                              " (%s)" % g["why"] if g["why"] else ""))
        for x in g["paused"]:
            print("  paused  %s %r since %s: %s%s" % (x["owner"], x["job"], (x["time"] or "")[11:16], x["why"],
                                                      " (waiting for you: guard resume|stop|allow %s)" % x["hold"]
                                                      if x["ask"] else ""))
        return 0
    if a.action in ("auto", "ask", "off"):
        return setting_command("guard", a.action)
    x = next((x for x in guard_status()["paused"] if a.id in (x["hold"], x.get("ticket"))), None) if a.id else None
    if not x:
        print("studio_lock: no paused job %s (`studio_lock guard show` lists them)." % (a.id or ""))
        return 2
    what = {"resume": "resume", "stop": "STOP (end for good)", "allow": "resume, and never pause again,"}[a.action]
    ok, why = person_confirms("%s %s's %r" % (what, x["owner"], x["job"]), does="resumes or stops a paused job")
    if not ok:
        print("studio_lock: not changed: %s." % why)
        return 1
    with BoardLock(person_path("guard.lock"), wait=30):
        d = _read_json(person_path("paused.json"), {}) or {}
        item = next((i for i in paused_items(d) if i.get("hold") == x["hold"]), None)
        if item:
            t = proc_table()
            if not t:
                print("studio_lock: the process list can't be read right now; nothing changed. Try again in a moment.")
                return 1
            if resume_item(item, t):
                print("studio_lock: the job's processes can't be checked right now; nothing else changed (it stays "
                      "on the paused list). Try again in a moment.")
                return 1
            if a.action == "stop":                      # the person's own decision, at their terminal
                proven = marked([e[0] for e in item["procs"]], item.get("token"))
                _stop_tree({p: (s, g) for p, s, g in item["procs"] if p in proven})
            d["items"] = [i for i in d["items"] if i is not item]
            write_json(person_path("paused.json"), d)
    mark_paused([(x, None)])
    if a.action == "allow":
        with BoardLock():
            b = load_board()
            for h in b["holds"]:
                if h.get("id") == x["hold"]:
                    h["guard_allow"] = True
            save_board(b)
    audit("guard", "%s %s's %r" % (a.action, x["owner"], x["job"]), by="the person", ticket=x.get("ticket"))
    print("studio_lock: done: %s %s's %r." % ({"resume": "resumed", "stop": "stopped", "allow": "resumed (never "
                                                                                              "paused again)"}[
        a.action], x["owner"], x["job"]))
    return 0


# ================================================================ Studio Lock 4, milestone 4a: break the glass
# For the person only, when they want the computer back now. `break-glass` stops every job Studio Lock started (each
# job's own processes: politely, then for good after a few seconds; a paused one is resumed first so it can end
# cleanly), releases their bookings, empties the line and marks every waiting or running ticket "stopped by the
# person". Then it locks the computer down: no new booking from anyone starts until the person runs `restore`
# (Studio Lock 4 reads lockdown.json beside the board; v3 and the kit see the "paused" mode, in the kit's owner file
# too). It never touches a process Studio Lock didn't start, an agent's own process, a shared daemon or the person's
# apps; jobs booked with `claim` (started some other way) keep running and keep their booking. It asks for a word
# typed back at the person's own terminal, is refused inside an agent, and is not an MCP tool. lockdown.json is not
# signed: like every file here, a program running as the same user could remove it (the same-user limit of
# priorities.json).

def lockdown():
    p = person_path("lockdown.json")
    if not os.path.lexists(p):
        return None
    d = _read_json(p)
    if isinstance(d, dict) and isinstance(d.get("since"), str) and d["since"]:
        return d
    return {"since": "", "unreadable": True}            # a lockdown file that can't be read still counts: only the
    #                                                     person's `restore` (which removes it) ends a lockdown


def glass_busy():
    """Before any fail-open start (a broken config, a full disk, Studio Lock's own error): while the glass is broken,
    or the person paused new jobs, nothing starts, booked or not. True after saying BUSY."""
    try:
        why = lockdown_refusal() or ("the person at this computer paused new jobs" if
                                     mode_now().get("mode") == "paused" else None)
    except Exception:
        return False
    if why:
        say("BUSY, %s. Nothing ran; don't run it again until they do." % why, state="stopped", why=why,
            exit_code=BUSY)
    return bool(why)


def lockdown_refusal():
    d = lockdown()
    return ("the person broke the glass%s: every job was stopped and nothing new starts until they run "
            "`studio_lock restore`" % (" at " + d["since"][11:16] if d["since"][11:16] else "")) if d else None


def started_tree(h, t):
    """The processes of a job Studio Lock started for a booking (Studio Lock 4: from the job's own process; an older
    version's run: the children of its Studio Lock process). {} for anything else."""
    if h.get("job_pid"):
        return job_pids(h, t)
    try:
        pid = int(h.get("pid"))
    except (TypeError, ValueError):
        return {}
    if h.get("via") != "run" or h.get("stand_in") or pid not in t or pid == os.getpid():
        return {}
    text = (full_command(pid) or t[pid][3] or "").lower()   # proof: the booking's process is a Studio Lock run
    same = pid_start(pid) == h["pid_start"] if h.get("pid_start") is not None else sys.platform == "darwin"
    if not same or "studio_lock" not in text or \
            not re.search(r"\brun\b", text):
        return {}
    out = {}
    for p in subtree(t, pid) - {pid}:
        if not (daemon_name(t[p][3]) or agent_in(t[p][3])):
            out[p] = (pid_start(p), _sig(t[p][3]))
    for p in list(out):                                 # never inside a daemon's or an agent's subtree
        if any(daemon_name(t[q][3]) or agent_in(t[q][3]) for q in _ancestors(t, p, pid)):
            out.pop(p)
    return out


def _ancestors(t, p, stop):
    out = []
    while p in t and t[p][0] != stop and len(out) < 64:
        p = t[p][0]
        out.append(p)
    return out


def _glass_ours(h, host):
    return h.get("host") in (None, host) and h.get("via") in ("run", "ticket") and not h.get("stand_in")


def _glass_targets(holds, tickets, t):
    """{pid: (start, command fingerprint)} of the jobs Studio Lock started for these bookings and tickets (a ticket's
    job can be running before its booking knows it), each process proven by its job's marker. Also
    {pid: (booking or ticket id, owner, job)} for the count."""
    tree, whose = {}, {}
    for key, h in [(h.get("id"), h) for h in holds] + [(tk.get("hold") or tk.get("id"), {
            "job_pid": tk.get("job_pid"), "job_pid_start": tk.get("job_pid_start"), "job_token": tk.get("job_token"),
            "runner_pid": tk.get("runner_pid"), "owner": tk.get("owner"), "job": tk.get("job")})
            for tk in tickets if tk.get("job_pid")]:
        got = started_tree(h, t)
        tree.update(got)
        for p in got:
            whose.setdefault(p, (key, h.get("owner"), h.get("job")))
    return tree, whose


def break_glass():
    try:
        b = load_board()
    except BoardError as e:
        print("studio_lock: the board can't be read (%s); try again in a moment." % e)
        return 1
    host = socket.gethostname()
    mine = [h for h in b["holds"] if _glass_ours(h, host)]
    wsl = [h for h in b["holds"] if h.get("stand_in")]
    ok, why = person_confirms(
        "BREAK THE GLASS. This stops every job Studio Lock started (%d running now), empties the line (%d waiting) "
        "and lets nothing new start until you run `studio_lock restore`. Your apps, the agents and shared daemons "
        "are not touched" % (len(mine), len(b["queue"])), does="breaks the glass")
    if not ok:
        print("studio_lock: the glass is intact: %s." % why)
        return 1
    prev = lockdown()                                   # broken twice: the person's own mode from before stays
    before = (prev or {}).get("mode_before") or mode_now()
    if before.get("by") == "break the glass":
        before = {"mode": "normal", "set": None, "until": None}
    write_json(person_path("lockdown.json"), {"since": (prev or {}).get("since") or iso(), "by": "the person",
                                              "mode_before": before})
    failed = []
    set_mode("paused", by="break the glass", failed=failed)     # v3 and the kit honor this; v4 reads lockdown.json
    t = {}
    for attempt in range(5):                            # an empty list (a snapshot error, ps timing out) is retried
        t = proc_table()
        if t:
            break
        time.sleep(1)
    released, cleared, board_ok = [], len(b["queue"]), True
    try:
        with BoardLock(wait=90):
            b = load_board()
            keep = []
            for h in b["holds"]:                        # unreadable processes: the bookings stay, to be redone
                (released if t and _glass_ours(h, host) else keep).append(h)
            cleared, b["holds"], b["queue"] = len(b["queue"]), keep, []
            save_board(b)
    except BoardError:
        board_ok, keep = False, [h for h in b["holds"] if not (t and _glass_ours(h, host))]
        released = [h for h in b["holds"] if t and _glass_ours(h, host)]
    live = [tk for tk in all_tickets(live_only=True) if tk.get("host") in (None, host)]
    tree, whose = _glass_targets(released or mine if t else [], live, t) if t else ({}, {})
    if t:
        items = paused_items()
        for x in items:                                 # a paused job is resumed first, so it can end cleanly
            resume_item(x, t)
        try:
            with BoardLock(person_path("guard.lock"), wait=90):
                write_json(person_path("paused.json"), {"items": []})
        except BoardError:
            pass                                        # the guard drops them by itself once their processes end
    for tk in live:
        if t or tk.get("state") == "waiting":           # a running one is stopped only once its processes are seen
            tk.update(state="stopped", ended=iso(), why="stopped by the person (break the glass)")
            save_ticket(tk)
    signaled = set(_stop_tree(tree))                    # politely, then for good after a few seconds
    if t:
        time.sleep(1.5)                                 # a job that was starting just now: one more look
        t2 = proc_table()
        try:
            again = [h for h in load_board()["holds"] if _glass_ours(h, host)]
        except BoardError:
            again = []
        live2 = [tk for tk in all_tickets() if tk.get("host") in (None, host) and tk.get("job_pid")
                 and tk.get("state") in TICKET_LIVE + ("stopped",)]
        if t2:
            tree2, whose2 = _glass_targets(again, live2, t2)
            tree2 = {p: v for p, v in tree2.items() if p not in signaled}
            whose.update({p: whose2[p] for p in tree2})
            signaled |= set(_stop_tree(tree2))
    jobs = {whose[p][0]: whose[p] for p in signaled if p in whose}
    stopped = [{"owner": w[1], "job": w[2]} for _, w in sorted(jobs.items(), key=lambda kv: str(kv[0]))]
    if not t:
        print("studio_lock: the process list couldn't be read, so no job was stopped yet and their bookings stay "
              "(nothing new starts). Run `studio_lock break-glass` again in a moment.")
    if not board_ok:
        print("studio_lock: the board was busy; the stopped jobs' bookings free themselves as their processes end.")
    for h in released:
        log_event("released", owner=h.get("owner"), job=h.get("job"), hold=h.get("id"), outcome="stopped",
                  why="break_glass", learn=False)
    text = "broke the glass: stopped %d job%s (%s), cleared %d waiting, locked down until restore" % (
        len(stopped), "" if len(stopped) == 1 else "s", ", ".join("%s's %r" % (h.get("owner"), h.get("job"))
                                                                  for h in stopped[:8]) or "none", cleared)
    audit("break-glass", text, by="the person")
    log_event("break_glass", stopped=len(stopped), signaled=len(signaled), released=len(released), cleared=cleared)
    if wsl:
        print("studio_lock: running inside WSL, not stopped (Studio Lock can't reach into WSL; nothing new starts "
              "there either): %s." % ", ".join("%s's %r" % (h.get("owner"), h.get("job")) for h in wsl[:8]))
    for p, e in failed:
        print("studio_lock: the switch in %s couldn't be written (%s); Studio Lock 4 is still locked down, but "
              "whatever reads only that file doesn't see the pause." % (p, e))
    if not owner_file():
        print("studio_lock: the internal kit's owner file isn't known here, so only Studio Lock 3 and 4 see the "
              "pause. If you use the kit, run this once from a shell where STUDIO_LOCK_OWNER_FILE is set.")
    left = [h for h in keep if h.get("via") == "claim" and not h.get("stand_in")]
    print("studio_lock: *crash* Glass broken. Stopped %d job%s, cleared %d waiting, and nothing new starts.%s The "
          "computer is all yours. When you're ready: `studio_lock restore`." % (
              len(stopped), "" if len(stopped) == 1 else "s", cleared,
              " Left alone (not started by Studio Lock): %s." % ", ".join("%s's %r" % (h.get("owner"), h.get("job"))
                                                                        for h in left[:5]) if left else ""))
    return 0


def restore():
    if not lockdown():
        print("studio_lock: nothing to restore: the glass is intact.")
        return 0
    ok, why = person_confirms("restore: agents may book jobs again (the line starts empty)", does="ends a lockdown")
    if not ok:
        print("studio_lock: still locked down: %s." % why)
        return 1
    before = (lockdown() or {}).get("mode_before") or {}
    if before.get("by") == "break the glass":           # never the pause the glass itself set
        before = {}
    lp = person_path("lockdown.json")
    for i in range(20):                                 # Windows: a reader holding the file blocks removal briefly
        try:
            os.remove(lp)
            break
        except FileNotFoundError:
            break
        except OSError:
            time.sleep(0.1 * (i + 1))
    if os.path.exists(lp):
        print("studio_lock: still locked down: the lockdown file couldn't be removed (%s). Close anything that has it "
              "open and run `studio_lock restore` again." % lp)
        return 1
    until = parse_time(before.get("until"))             # the person's own using or paused comes back, if still due
    hours = (until - now()).total_seconds() / 3600 if until else None
    keep = before.get("mode") in ("using", "paused") and (until is None or hours > 0)
    failed = []
    set_mode(before["mode"] if keep else "normal", hours if keep else None, by="restore", failed=failed)
    for p, e in failed:
        print("studio_lock: the switch in %s couldn't be written (%s); set it there by hand if something reads only "
              "that file." % (p, e))
    audit("restore", "restored after breaking the glass: agents may book again", by="the person")
    log_event("restore")
    print("studio_lock: Glass swept up, new pane in. Agents may book jobs again.")
    return 0


def revert_check():
    """`revert-check`: exactly what to do before swapping back to Studio Lock 3 (v3 can't undo what only Studio Lock 4
    does). Exit 0 when nothing is left to do."""
    todo = []
    plan = service_plan(path("service-env.json"))
    if os.path.exists(plan["file"]) or IS_WIN and _win_task_exists():
        todo.append("the background service is installed: `studio_lock service uninstall` (left installed, a running "
                    "one stops by itself within seconds of the swap, and at each login it exits at once on Studio "
                    "Lock 3)")
    for x in paused_items():
        todo.append("%s's %r is paused (%s): `studio_lock guard resume %s` (Studio Lock 3 can't resume it)" % (
            x.get("owner"), x.get("job"), x.get("kind"), x.get("hold")))
    if lockdown():
        todo.append("the glass is broken: `studio_lock restore` (Studio Lock 3 would stay paused)")
    live = [t for t in (ticket_check(t) for t in all_tickets(live_only=True)) if t.get("state") in TICKET_LIVE]
    if live:
        todo.append("%d ticket(s) wait or run (%s): they finish on Studio Lock 4's code; waiting ones keep their "
                    "place only while their runner lives, so wait for them or cancel the waiting ones" % (
                        len(live), ", ".join(t["id"] for t in live[:6])))
    print("studio_lock: before swapping back to Studio Lock 3:" if todo else
          "studio_lock: nothing to do before swapping back to Studio Lock 3.")
    for x in todo:
        print("  - " + x)
    return 1 if todo else 0


# ================================================================ Studio Lock 4: Phone link
# Off by default. While it is off, Studio Lock opens no port and sends nothing, exactly as before. The person turns it
# on at their own terminal (`studio_lock phone pair`, or the dashboard's "Pair a phone" button, which asks at the
# terminal where the dashboard was started): the same word typed back as every other person setting, refused inside
# an agent. Then a phone app (B7 Launcher, or any app that speaks PHONE-LINK.md) scans a QR code once and from then
# on reads the report, asks for less (I'm using it, Pause new jobs) and moves waiting jobs in line, over TLS with a
# pre-shared key (TLS-PSK, Python's own ssl module, Python 3.13 or newer), on the person's own network only.
#
# What protects what:
#   - Every phone secret (the one-time pairing secret, each phone's key, each phone's discovery key) is derived with
#     HMAC-SHA256 from person.key, the key that already signs the person's settings. phones.json (on or off, the
#     port, the paired phones' names and ids, a pairing in progress) holds no secret and is signed with person.key
#     like priorities.json: edited outside Studio Lock it is ignored and Phone link is off. So a phone's key has
#     exactly person.key's protection, and a program that could act as a phone could already sign the person's
#     settings: the same-user limit described at "Who may raise a priority".
#   - Turning it on and pairing are the person's (person_confirms). Turning it off and forgetting a phone ask for
#     less, so anyone may (like "Pause new jobs").
#   - The pairing secret works once (the first connection that proves it burns it) and for 10 minutes.
#   - TLS 1.3 external PSK with (EC)DHE (psk_dhe_ke: OpenSSL's default, and OP_ALLOW_NO_DHE_KEX is cleared), or
#     TLS 1.2 ECDHE-PSK-CHACHA20-POLY1305; never plain PSK without ECDHE, no session tickets (a resumed session
#     would skip the check of a forgotten phone), no compression, no renegotiation.
#   - It listens on every interface but answers only addresses of the person's own networks (private, link-local,
#     loopback, unique local including Tailscale's fd7a:115c:a1e0::/48, 100.64.0.0/10 only when this computer runs
#     Tailscale, and up to 16 non-public ranges the person adds to config.json as "phone": {"networks": [...]});
#     anyone else's connection is closed before a byte is read.
#   - Limits: 32 connections in their handshake (8 per address; when full the oldest of the busiest address makes
#     room), 3 seconds to finish it, 8 finished connections (4 per address), 120 idle seconds, 16 KB per request,
#     20 requests at once then 1 a second, an address with 10 failed handshakes in a minute refused for a minute
#     (per identity on an address several phones share). An unknown identity fails exactly like a wrong key.
#     Discovery answers only a probe that proves a paired phone's key, never a stranger, never by itself.
#   - Every pairing is shown ("Paired: NAME, just now") with a one-step undo, and the dashboard shows the QR code
#     only to the page that asked for it, until it is used.
#   - What goes to a phone is the report (the same document as `studio_lock report`), with the report's redaction
#     applied to every text in it. Never agent tokens, keys or model traffic: Studio Lock never has them.
#   - Moving a waiting job in line from a phone is the same signed change as `priority nudge`. It is allowed because
#     the phone's key meets person.key's bar (it is derived from it) and pairing needed the person's word; nothing
#     else loosens from a phone (no "Share it", no priority levels, no settings).
# It answers while the dashboard, the background service or `studio_lock phone serve` runs (whichever binds the port
# first; the others leave it alone). Away from home: the person's own VPN (Tailscale), never a relay.

# ---------------------------------------------------------------- a small QR code encoder (byte mode, level M)
# ISO/IEC 18004, the parts a pairing link needs: byte mode, error correction level M, versions 1 to 40, the mask
# with the lowest penalty. Checked against known symbols in tests/test_v4_phone_link.py.

QR_M_BLOCKS = (   # per version: error correction codewords per block, then (blocks, data codewords) per group
    None, (10, 1, 16), (16, 1, 28), (26, 1, 44), (18, 2, 32), (24, 2, 43), (16, 4, 27), (18, 4, 31),
    (22, 2, 38, 2, 39), (22, 3, 36, 2, 37), (26, 4, 43, 1, 44), (30, 1, 50, 4, 51), (22, 6, 36, 2, 37),
    (22, 8, 37, 1, 38), (24, 4, 40, 5, 41), (24, 5, 41, 5, 42), (28, 7, 45, 3, 46), (28, 10, 46, 1, 47),
    (26, 9, 43, 4, 44), (26, 3, 44, 11, 45), (26, 3, 41, 13, 42), (26, 17, 42), (28, 17, 46), (28, 4, 47, 14, 48),
    (28, 6, 45, 14, 46), (28, 8, 47, 13, 48), (28, 19, 46, 4, 47), (28, 22, 45, 3, 46), (28, 3, 45, 23, 46),
    (28, 21, 45, 7, 46), (28, 19, 47, 10, 48), (28, 2, 46, 29, 47), (28, 10, 46, 23, 47), (28, 14, 46, 21, 47),
    (28, 14, 46, 23, 47), (28, 12, 47, 26, 48), (28, 6, 47, 34, 48), (28, 29, 46, 14, 47), (28, 13, 46, 32, 47),
    (28, 40, 47, 7, 48), (28, 18, 47, 31, 48))


def _qr_groups(ver):
    t = QR_M_BLOCKS[ver]
    return t[0], [t[2]] * t[1] + ([t[4]] * t[3] if len(t) > 3 else [])


def _gf_tables():
    exp, log, x = [0] * 512, [0] * 256, 1
    for i in range(255):
        exp[i], log[x] = x, i
        x <<= 1
        if x & 0x100:
            x ^= 0x11D
    for i in range(255, 512):
        exp[i] = exp[i - 255]
    return exp, log


_GF = _gf_tables()


def _rs_remainder(data, n):
    """The n Reed-Solomon error correction codewords of one block (GF(256), polynomial 0x11D)."""
    exp, log = _GF
    gen = [1]
    for i in range(n):                                  # (x - a^0)(x - a^1)...(x - a^(n-1)), highest power first
        nxt = gen + [0]
        for j, c in enumerate(gen):
            if c:
                nxt[j + 1] ^= exp[log[c] + i]
        gen = nxt
    rem = [0] * n
    for b in data:
        f = b ^ rem[0]
        rem = rem[1:] + [0]
        if f:
            for j in range(n):
                if gen[j + 1]:
                    rem[j] ^= exp[log[gen[j + 1]] + log[f]]
    return rem


def _qr_align(ver):
    if ver == 1:
        return []
    n = ver // 7 + 2
    step = (ver * 8 + n * 3 + 5) // (n * 4 - 4) * 2
    size = ver * 4 + 17
    return [6] + sorted(size - 7 - i * step for i in range(n - 1))


def _qr_penalty(m):
    size, score = len(m), 0

    def runs(line):
        nonlocal score
        color, run, hist = False, 0, [0] * 7

        def add(length):
            if hist[0] == 0:
                length += size                          # the light border before the first run
            hist.pop()
            hist.insert(0, length)

        def patterns():
            n = hist[1]
            core = n > 0 and hist[2] == hist[4] == hist[5] == n and hist[3] == n * 3
            return (1 if core and hist[0] >= n * 4 and hist[6] >= n else 0) + \
                (1 if core and hist[6] >= n * 4 and hist[0] >= n else 0)
        for cell in line:
            if cell == color:
                run += 1
                score += 3 if run == 5 else 1 if run > 5 else 0
            else:
                add(run)
                if not color:
                    score += patterns() * 40
                color, run = cell, 1
        if color:
            add(run)
            run = 0
        add(run + size)                                 # the light border after the last run
        score += patterns() * 40
    for row in m:
        runs(row)
    for col in zip(*m):
        runs(col)
    for y in range(size - 1):
        for x in range(size - 1):
            c = m[y][x]
            if c == m[y][x + 1] == m[y + 1][x] == m[y + 1][x + 1]:
                score += 3
    dark, total = sum(map(sum, m)), size * size
    score += (-(-abs(dark * 20 - total * 10) // total) - 1) * 10
    return score


QR_MASKS = (lambda y, x: (x + y) % 2 == 0, lambda y, x: y % 2 == 0, lambda y, x: x % 3 == 0,
            lambda y, x: (x + y) % 3 == 0, lambda y, x: (x // 3 + y // 2) % 2 == 0,
            lambda y, x: x * y % 2 + x * y % 3 == 0, lambda y, x: (x * y % 2 + x * y % 3) % 2 == 0,
            lambda y, x: ((x + y) % 2 + x * y % 3) % 2 == 0)


def qr_matrix(data, mask=None):
    """The QR code of `data` (bytes) in byte mode with error correction level M, as rows of True (dark) and False
    (light), without the quiet zone. The smallest version that fits; the mask with the lowest penalty unless one is
    given (0 to 7)."""
    data = bytes(data)
    for ver in range(1, 41):
        ecn, blocks = _qr_groups(ver)
        cap = sum(blocks)
        if 4 + (8 if ver < 10 else 16) + 8 * len(data) <= cap * 8:
            break
    else:
        raise ValueError("too long for a QR code")
    bits = [0, 1, 0, 0] + [int(b) for b in format(len(data), "0%db" % (8 if ver < 10 else 16))]
    for byte in data:
        bits += [(byte >> i) & 1 for i in range(7, -1, -1)]
    bits += [0] * min(4, cap * 8 - len(bits))
    bits += [0] * (-len(bits) % 8)
    words = [int("".join(map(str, bits[i:i + 8])), 2) for i in range(0, len(bits), 8)]
    words += [0xEC, 0x11] * ((cap - len(words)) // 2) + [0xEC] * ((cap - len(words)) % 2)
    split, at = [], 0
    for n in blocks:
        split.append(words[at:at + n])
        at += n
    ecc = [_rs_remainder(b, ecn) for b in split]
    final = [b[i] for i in range(max(blocks)) for b in split if i < len(b)] + \
        [e[i] for i in range(ecn) for e in ecc]
    size = ver * 4 + 17
    m = [[False] * size for _ in range(size)]
    fixed = [[False] * size for _ in range(size)]

    def put(x, y, dark, into=None):
        (into or m)[y][x] = dark
        fixed[y][x] = True
    for i in range(size):
        put(6, i, i % 2 == 0)
        put(i, 6, i % 2 == 0)
    for cx, cy in ((3, 3), (size - 4, 3), (3, size - 4)):
        for dy in range(-4, 5):
            for dx in range(-4, 5):
                if 0 <= cx + dx < size and 0 <= cy + dy < size:
                    put(cx + dx, cy + dy, max(abs(dx), abs(dy)) not in (2, 4))
    pos = _qr_align(ver)
    for i, ax in enumerate(pos):
        for j, ay in enumerate(pos):
            if (i, j) not in ((0, 0), (0, len(pos) - 1), (len(pos) - 1, 0)):
                for dy in range(-2, 3):
                    for dx in range(-2, 3):
                        put(ax + dx, ay + dy, max(abs(dx), abs(dy)) != 1)

    def format_bits(mk, into=None):
        rem = mk                                        # level M's two bits are 00
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        f = ((mk << 10) | rem) ^ 0x5412
        bit = lambda i: (f >> i) & 1 == 1
        for i in range(6):
            put(8, i, bit(i), into)
        put(8, 7, bit(6), into)
        put(8, 8, bit(7), into)
        put(7, 8, bit(8), into)
        for i in range(9, 15):
            put(14 - i, 8, bit(i), into)
        for i in range(8):
            put(size - 1 - i, 8, bit(i), into)
        for i in range(8, 15):
            put(8, size - 15 + i, bit(i), into)
        put(8, size - 8, True, into)                    # the dark module
    format_bits(0)                                      # reserves the format areas
    if ver >= 7:
        rem = ver
        for _ in range(12):
            rem = (rem << 1) ^ ((rem >> 11) * 0x1F25)
        v = (ver << 12) | rem
        for i in range(18):
            a, b, dark = size - 11 + i % 3, i // 3, (v >> i) & 1 == 1
            put(a, b, dark)
            put(b, a, dark)
    i, total = 0, len(final) * 8
    for right in range(size - 1, 0, -2):
        if right <= 6:                                  # the vertical timing pattern's column is skipped
            right -= 1
        for vert in range(size):
            for j in range(2):
                x = right - j
                y = size - 1 - vert if (right + 1) & 2 == 0 else vert
                if not fixed[y][x] and i < total:
                    m[y][x] = (final[i >> 3] >> (7 - (i & 7))) & 1 == 1
                    i += 1
    best = None
    for mk in (range(8) if mask is None else (mask,)):
        fn = QR_MASKS[mk]
        c = [[m[y][x] ^ (not fixed[y][x] and fn(y, x)) for x in range(size)] for y in range(size)]
        format_bits(mk, c)
        p = _qr_penalty(c) if mask is None else 0
        if best is None or p < best[0]:
            best = (p, c)
    return best[1]


PHONE_PORT = 47823
PHONE_PROTOCOL = 1
PHONE_PAIR_SECONDS = 600
PHONE_MAX_DEVICES = 16
PHONE_MAX_CONN = 8                        # finished handshakes at once (4 per address)
PHONE_MAX_CONN_PER_IP = 4
PHONE_MAX_HALF_OPEN = 32                  # connections still in their handshake (8 per address); when full, the
PHONE_MAX_HALF_OPEN_PER_IP = 8            # oldest one of the busiest address is closed to make room
PHONE_HANDSHAKE_SECONDS = 3
PHONE_IDLE_SECONDS = 120
PHONE_WATCH_SECONDS = 30
PHONE_LINE_MAX = 16 * 1024
PHONE_BURST, PHONE_PER_SECOND = 20, 1.0
PHONE_FAILS = (10, 60.0)                  # this many failed handshakes from one address in this many seconds: refused
PHONE_BANNED_MAX = 1024
PHONE_PROBE_RATE = (5, 10.0)              # discovery: at most 5 probes per address in 10 s,
PHONE_PROBE_CHECKS = 500                  # at most 500 probes checked in 10 s from everyone,
PHONE_PROBE_ANSWERS = 50                  # and at most 50 answers in 10 s
PHONE_NETWORKS_MAX = 16                   # ranges a person may add in config.json
PHONE_REPORT_SECONDS = 2.0                # one report serves every phone this long
PHONE_LABEL = b"studio-lock phone link v1\x00"
PHONE_CIPHERS = "ECDHE-PSK-CHACHA20-POLY1305"
PHONE_NAME_MAX = 40
PHONE_OWN_NETWORKS = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "127.0.0.0/8",
                      "::1/128", "fc00::/7", "fe80::/10")
PHONE_CGNAT = "100.64.0.0/10"             # Tailscale's addresses, but also an internet provider's shared addresses:
#                                           answered only when this computer has Tailscale, or the person adds it
PHONE_EXTRA_OK = ("10.0.0.0/8", "172.16.0.0/12", "192.168.0.0/16", "169.254.0.0/16", "100.64.0.0/10", "fc00::/7",
                  "fe80::/10")            # what config.json may add: never a public range
PHONE_TAILSCALE = ("100.64.0.0/10", "fd7a:115c:a1e0::/48")
PHONE_ID_RE = re.compile(r"^[0-9a-f]{32}$")
PHONE_PAIR_RE = re.compile(r"^[0-9a-f]{16}$")
PHONE_OFF_TEXT = "Phone link is off"


def phone_support():
    """None when this Python can run Phone link, else the one line that says why not. Everything else in Studio Lock
    keeps working on Python 3.8 and newer."""
    if sys.version_info < (3, 13) or pinned_reading("STUDIO_LOCK_FAKE_OLD_PYTHON") == "1":
        return "Phone link needs Python 3.13 or newer"
    try:
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.set_ciphers(PHONE_CIPHERS)
        if not (ssl.HAS_PSK and hasattr(ctx, "set_psk_server_callback")):
            raise ValueError
    except (ImportError, ValueError, AttributeError, OSError):
        return "Phone link needs Python 3.13 or newer, with TLS-PSK in its ssl module (this one has none)"
    return None


def phone_secret(label, *parts, key=None):
    """A phone secret, derived from person.key (HMAC-SHA256 with a label of its own), or None without person.key."""
    import hmac
    key = key or person_key()
    if not key:
        return None
    return hmac.new(key, PHONE_LABEL + label + b"\x00" + b"\x00".join(
        p if isinstance(p, bytes) else str(p).encode("utf-8") for p in parts), "sha256").digest()


def phone_device_key(device_id, key=None):
    return phone_secret(b"device key", device_id, key=key)


def phone_discovery_key(device_key):
    import hmac
    return hmac.new(device_key, PHONE_LABEL + b"discovery key", "sha256").digest()


def phone_pairing_secret(pairing, key=None):
    return phone_secret(b"pairing secret", pairing["id"], pairing["expires"], key=key)


def b64url(raw):
    import base64
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode("ascii")


PHONE_DEFAULT = {"on": False, "port": PHONE_PORT, "devices": [], "pairing": None}


def _phone_sig(key, data):
    import hmac
    return hmac.new(key, PHONE_LABEL + b"phones.json\x00" + _canon(data), "sha256").hexdigest()


def _phone_clean(data):
    """phones.json's data in its one shape; anything else is dropped."""
    d = dict(PHONE_DEFAULT, devices=[], pairing=None)
    if not isinstance(data, dict):
        return d
    d["on"] = data.get("on") is True
    p = data.get("port")
    d["port"] = p if isinstance(p, int) and not isinstance(p, bool) and 1024 <= p <= 65535 else PHONE_PORT
    for x in data.get("devices") or []:
        if isinstance(x, dict) and isinstance(x.get("id"), str) and PHONE_ID_RE.match(x["id"]) and \
                not any(y["id"] == x["id"] for y in d["devices"]):
            d["devices"].append({"id": x["id"], "name": phone_name(x.get("name")),
                                 "paired": x.get("paired") if isinstance(x.get("paired"), str) else None})
    pa = data.get("pairing")
    if isinstance(pa, dict) and isinstance(pa.get("id"), str) and PHONE_PAIR_RE.match(pa["id"]) and \
            isinstance(pa.get("expires"), int) and not isinstance(pa.get("expires"), bool):
        d["pairing"] = {"id": pa["id"], "expires": pa["expires"], "used": pa.get("used") is True,
                        "turned_on": pa.get("turned_on") is True}
    return d


def load_phones():
    """{"data": Phone link's state, "ignored": why the file was ignored, or None}. A file changed outside Studio Lock,
    or one whose person.key is gone, counts as off with no phones."""
    import hmac
    p = person_path("phones.json")
    if not os.path.lexists(p):
        return {"data": _phone_clean(None), "ignored": None}
    raw, key = _read_json(p), person_key()
    data = raw.get("data") if isinstance(raw, dict) else None
    if isinstance(data, dict) and key and hmac.compare_digest(str(raw.get("sig")), _phone_sig(key, data)):
        return {"data": _phone_clean(data), "ignored": None}
    return {"data": _phone_clean(None), "ignored": "phones.json was changed outside Studio Lock (or person.key is "
                                                    "gone), so Phone link is off. Pair again with `studio_lock phone "
                                                    "pair` in your own terminal."}


def change_phones(fn):
    """Read, change (fn(data) -> result) and sign phones.json under its own lock. Returns fn's result."""
    p = person_path("phones.json")
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with BoardLock(p + ".lock", wait=10):
        d = load_phones()["data"]
        got = fn(d)
        d = _phone_clean(d)
        write_json(p, {"data": d, "sig": _phone_sig(person_key(create=True), d)})
    return got


def phone_name(text):
    """A phone's name as shown: printable, one line, at most 40 characters."""
    text = "".join(ch for ch in str(text or "") if ch.isprintable() and ch not in "\r\n\t")
    return redact(text.strip())[:PHONE_NAME_MAX].strip() or "phone"


def phone_networks(cfg=None, tailscale=None):
    """The person's own networks: Phone link answers addresses in these only. 100.64.0.0/10 counts only when this
    computer has Tailscale (it is also the range internet providers share between customers). config.json may add
    up to 16 ranges, each inside a private, link-local, shared (100.64.0.0/10) or unique local range: never a public
    one."""
    import ipaddress
    nets = [ipaddress.ip_network(x) for x in PHONE_OWN_NETWORKS]
    if tailscale_here() if tailscale is None else tailscale:
        nets.append(ipaddress.ip_network(PHONE_CGNAT))
    ok = [ipaddress.ip_network(x) for x in PHONE_EXTRA_OK]
    extra = ((cfg or {}).get("phone") or {}).get("networks") if isinstance((cfg or {}).get("phone"), dict) else None
    added = 0
    for x in extra if isinstance(extra, list) else []:
        try:
            n = ipaddress.ip_network(str(x), strict=False)
        except ValueError:
            continue
        if added < PHONE_NETWORKS_MAX and not n.is_global and any(
                n.version == o.version and n.subnet_of(o) for o in ok):
            nets.append(n)
            added += 1
    return nets


_TAILSCALE = {}


def tailscale_here():
    """Does this computer run Tailscale? An interface named for it, or an address in Tailscale's own IPv6 range
    (fd7a:115c:a1e0::/48, which no internet provider hands out). Looked at once a minute; nothing is sent."""
    import ipaddress
    if time.time() - _TAILSCALE.get("at", 0) < 60 and pinned_reading("STUDIO_LOCK_FAKE_PHONE_ADDRS") is None:
        return _TAILSCALE["yes"]
    names = []
    if pinned_reading("STUDIO_LOCK_FAKE_PHONE_ADDRS") is None:
        try:
            names += [n for _, n in socket.if_nameindex()]
        except (OSError, AttributeError):
            pass
        try:
            names += os.listdir("/sys/class/net")
        except OSError:
            pass
    ts6 = ipaddress.ip_network("fd7a:115c:a1e0::/48")
    yes = any("tailscale" in str(n).lower() for n in names) or any(
        a is not None and a.version == 6 and a in ts6 for a in map(_phone_addr, _local_addresses()))
    _TAILSCALE.update(at=time.time(), yes=yes)
    return yes


def _phone_addr(text):
    import ipaddress
    try:
        a = ipaddress.ip_address(str(text).split("%")[0])
    except ValueError:
        return None
    return a.ipv4_mapped if a.version == 6 and a.ipv4_mapped else a


def phone_addr_key(ip):
    """What the per-address limits count: an IPv4 address, or an IPv6 /64 (one network's share, which a single
    device can fill with addresses of its own)."""
    import ipaddress
    a = _phone_addr(ip)
    if a is None:
        return str(ip)
    return str(ipaddress.ip_network((a, 64), strict=False)) if a.version == 6 else str(a)


def phone_peer_ok(ip, nets):
    a = _phone_addr(ip)
    return a is not None and any(a.version == n.version and a in n for n in nets)


def _linux_addresses():
    out = []
    try:
        with open("/proc/net/fib_trie", encoding="utf-8") as f:
            last = None
            for line in f:
                s = line.strip()
                if s.startswith("|--"):
                    last = s[3:].strip()
                elif "/32 host LOCAL" in s and last:
                    out.append(last)
    except OSError:
        pass
    try:
        with open("/proc/net/if_inet6", encoding="utf-8") as f:
            for line in f:
                h = line.split()[0] if line.split() else ""
                if len(h) == 32:
                    out.append(":".join(h[i:i + 4] for i in range(0, 32, 4)))
    except OSError:
        pass
    return out


def _local_addresses():
    """This computer's addresses, found without sending anything and without a name lookup: the system's own
    address lists (Linux) and route lookups (a UDP socket's connect() only picks a route; no packet leaves)."""
    fake = pinned_reading("STUDIO_LOCK_FAKE_PHONE_ADDRS")
    if fake is not None:
        return [x.strip() for x in fake.split(",") if x.strip()]
    found = _linux_addresses() if sys.platform.startswith("linux") else []
    for fam, target in ((socket.AF_INET, "192.0.2.1"), (socket.AF_INET, "100.100.100.100"),
                        (getattr(socket, "AF_INET6", None), "2001:db8::1"),
                        (getattr(socket, "AF_INET6", None), "fd7a:115c:a1e0::53")):
        if fam is None:
            continue
        try:
            with socket.socket(fam, socket.SOCK_DGRAM) as s:
                s.connect((target, 9))
                found.append(s.getsockname()[0])
        except OSError:
            pass
    return found


def phone_addresses(cfg=None):
    """This computer's addresses on the person's own networks, for the QR code: home network IPv4 first, then
    Tailscale (or another VPN range from config), then IPv6."""
    import ipaddress
    nets = phone_networks(cfg)
    tail = [ipaddress.ip_network(x) for x in PHONE_TAILSCALE]
    seen, keep = set(), []
    for x in _local_addresses():
        a = _phone_addr(x)
        if a is None or a in seen or a.is_loopback or a.is_link_local or a.is_unspecified or \
                not phone_peer_ok(str(a), nets):
            continue
        seen.add(a)
        keep.append(a)
    rank = lambda a: (a.version, any(a.version == n.version and a in n for n in tail))
    return [str(a) for a in sorted(keep, key=rank)][:8]


def phone_pair_uri(ident, hosts, port, secret, pairing_id):
    """The pairing link the QR code carries (PHONE-LINK.md, "The QR code")."""
    import urllib.parse
    name = ident["name"] or "computer"
    while len(urllib.parse.quote(name, safe="")) > 64:
        name = name[:-1]
    return "b7sl://pair?v=%d&id=%s&n=%s&h=%s&p=%d&s=%s&i=slp1:p:%s" % (
        PHONE_PROTOCOL, ident["id"] or "", urllib.parse.quote(name, safe=""), ",".join(hosts), port, b64url(secret),
        pairing_id)


def qr_text(matrix, ansi=None, encoding=None):
    """A QR code for a terminal: two rows per line in half blocks, with the quiet zone. With ANSI colors (black on
    white), so it scans on a dark or a light terminal; without them, light modules are drawn (for a dark terminal)."""
    size, q = len(matrix), 4
    full = [[False] * (size + 2 * q) for _ in range(q)] + [[False] * q + r + [False] * q for r in matrix] + \
        [[False] * (size + 2 * q) for _ in range(q + 1)]
    if ansi is None:
        ansi = _tty(sys.stdout) and (not IS_WIN or _win_vt())
    lines = []
    for y in range(0, size + 2 * q, 2):
        top, bot = full[y], full[y + 1]
        if ansi:
            row = "".join(" ▄▀█"[(t << 1) | b] for t, b in zip(top, bot))
            lines.append("\x1b[30;47m" + row + "\x1b[0m")
        else:
            row = "".join(" ▄▀█"[((not t) << 1) | (not b)] for t, b in zip(top, bot))
            lines.append(row)
    text = "\n".join(lines)
    try:
        text.encode(encoding or getattr(sys.stdout, "encoding", None) or "utf-8")
    except (UnicodeEncodeError, LookupError):       # a terminal without block characters: two columns a module
        text = "\n".join("".join("##" if c else "  " for c in r) for r in full)
    return text


def _win_vt():
    try:
        import ctypes
        k = ctypes.windll.kernel32
        h, mode = k.GetStdHandle(-11), ctypes.c_ulong(0)
        return bool(k.GetConsoleMode(h, ctypes.byref(mode)) and k.SetConsoleMode(h, mode.value | 0x0004))
    except (OSError, AttributeError, ImportError):
        return False


def _redact_deep(x, key=None):
    """The report for a phone: every text in it redacted, except the fields Studio Lock itself writes (times, ids)."""
    if isinstance(x, dict):
        return {k: _redact_deep(v, k) for k, v in x.items()}
    if isinstance(x, list):
        return [_redact_deep(v, key) for v in x]
    if isinstance(x, str):
        if key in ("time", "since", "set", "until", "ready_by", "started", "id", "studio_lock") and \
                re.match(r"^[0-9A-Za-z:.+_-]{0,40}$", x):
            return x
        return redact(x)
    return x


def phone_report(cfg):
    """What a phone reads: the report, redacted, without the person's own settings offers."""
    return _redact_deep(snapshot(cfg))


def apply_nudge(d, qa, qb, first, before):
    """One nudge: `first` goes before `before` for a day (a pin), and Auto learns from it. The same change from
    `priority nudge` and from a paired phone."""
    feat = lambda q: [str(q.get("owner")), q.get("type") or "other", hour_bucket()]
    d["nudges"] = (d.get("nudges") or [])[-199:] + [{"time": iso(), "a": feat(qa), "b": feat(qb)}]
    d["pins"] = [p for p in d.get("pins") or [] if (minutes_since(p.get("time")) or 1e9) < PIN_HOURS * 60][
        -49:] + [{"time": iso(), "a": first, "b": before}]


class PhoneHost:
    """Phone link's listener, in whichever process hosts it (the dashboard, the service, `phone serve`, `phone pair`).
    It opens nothing while Phone link is off, and notices on, off, a forgotten phone and a new port within a second."""

    def __init__(self, cfg_path=None, name="host"):
        self.cfg_path, self.name = cfg_path, name
        self.lock = threading.Lock()
        self.stop_ev = threading.Event()
        self.listening, self.port, self.thread = [], None, None
        self.conns = {}                                 # socket -> {"ip", "t", "est", "dev", "revoke"}
        self.state, self.state_key, self.key = _phone_clean(None), None, None
        self.cfg, self.nets = {}, phone_networks(None, tailscale=False)
        self.fails, self.banned, self.shared = {}, {}, {}
        self.probes, self.nonces, self.checks, self.answers = {}, collections.OrderedDict(), [], []
        self.report_at, self.report_etag, self.report_doc = 0.0, None, None
        self.report_lock = threading.Lock()
        self.dummy = secrets.token_bytes(32)            # keys for identities nobody has: every failure looks alike
        self.logged = set()

    # -------------------------------------------------- state
    def load_state(self, force=False):
        """Read phones.json and person.key again when either changed (or when forced)."""
        p, kp = person_path("phones.json"), person_path("person.key")
        try:
            sig = tuple(file_sig(x) if os.path.exists(x) else None for x in (p, kp))
        except OSError:
            sig = None
        if time.time() - getattr(self, "nets_at", 0) >= 60:   # Tailscale started or stopped
            self.nets, self.nets_at = phone_networks(self.cfg), time.time()
        if force or sig != self.state_key or sig is None:
            st = load_phones()
            self.state, self.state_key, self.key = st["data"], sig, person_key()
            try:
                self.cfg = load_config(config_path(self.cfg_path))
            except (SystemExit, Exception):             # a broken config: the built-in networks only
                self.cfg = {}
            self.nets, self.nets_at = phone_networks(self.cfg), time.time()

    def refresh(self):
        """Act on phones.json: listen while on, close when off, end a forgotten phone's connection (it is told,
        then closed; closed at once if it doesn't go within 2 seconds), and close a pairing that ran out."""
        self.load_state()
        pa = self.state["pairing"]
        if pa and time.time() >= pa["expires"] + (35 if pa["used"] else 0):   # a used code's phone may finish
            phone_close_pairing(pa["id"])
            self.load_state(force=True)
        on = self.state["on"] and phone_support() is None and bool(self.key)
        if self.listening and (not on or self.port != self.state["port"]):
            self.close_listeners(drop=False)            # connections are told below, then closed
        if on and not self.listening:
            self.listen(self.state["port"])
        ids, t = {x["id"] for x in self.state["devices"]}, time.time()
        late = []
        with self.lock:
            for sk, c in self.conns.items():
                if (c["dev"] and c["dev"] not in ids) or not on:
                    if c["revoke"] is None:
                        c["revoke"] = t + 2
                    elif t > c["revoke"]:
                        late.append(sk)
            for k in [k for k, until in self.banned.items() if until <= t]:
                del self.banned[k]
        for sk in late:
            self.drop(sk)
        return on

    def device(self, device_id):
        return next((x for x in self.state["devices"] if x["id"] == device_id), None)

    def psk(self, identity):
        """The key for a TLS-PSK identity, or None (a stranger, a forgotten phone, a late pairing). A used pairing
        still has its key until it runs out, so the phone that scanned it second is told why. The state is read again
        first: a pairing opened a moment ago, or a phone forgotten a moment ago, counts now."""
        self.load_state()
        if not (self.state["on"] and self.key and isinstance(identity, str)):
            return None
        if identity.startswith("slp1:d:") and self.device(identity[7:]):
            return phone_device_key(identity[7:], key=self.key)
        pa = self.state["pairing"]
        if identity.startswith("slp1:p:") and pa and identity[7:] == pa["id"] and time.time() < pa["expires"]:
            return phone_pairing_secret(pa, key=self.key)
        return None

    def dummy_key(self, identity):
        import hmac
        return hmac.new(self.dummy, str(identity).encode("utf-8", "replace"), "sha256").digest()

    # -------------------------------------------------- listening
    def listen(self, port):
        fake = pinned_reading("STUDIO_LOCK_FAKE_PHONE_BIND")
        binds = [(socket.AF_INET, fake)] if fake else [(socket.AF_INET, "0.0.0.0")] + (
            [(socket.AF_INET6, "::")] if socket.has_ipv6 else [])
        made = []
        for fam, addr in binds:
            for kind in (socket.SOCK_STREAM, socket.SOCK_DGRAM):
                try:
                    s = socket.socket(fam, kind)
                except OSError:
                    continue
                try:
                    if IS_WIN:
                        s.setsockopt(socket.SOL_SOCKET, getattr(socket, "SO_EXCLUSIVEADDRUSE", -5), 1)
                    elif kind == socket.SOCK_STREAM:
                        s.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
                    if fam == socket.AF_INET6:
                        s.setsockopt(socket.IPPROTO_IPV6, socket.IPV6_V6ONLY, 1)
                    s.bind((addr, port))
                    if kind == socket.SOCK_STREAM:
                        s.listen(64)
                    s.setblocking(False)
                    made.append(s)
                except OSError:
                    s.close()
        if not any(s.type == socket.SOCK_STREAM for s in made):   # the port is someone else's (another host)
            for s in made:
                s.close()
            return False
        self.listening, self.port = made, port
        log_event("phone", action="listening", port=port, by=self.name)
        return True

    def close_listeners(self, drop=True):
        for s in self.listening:
            try:
                s.close()
            except OSError:
                pass
        if self.listening:
            log_event("phone", action="closed", port=self.port, by=self.name)
        self.listening, self.port = [], None
        with self.lock:
            conns = list(self.conns) if drop else []
        for s in conns:
            self.drop(s)

    def drop(self, s):
        """End a connection now. Its copy ("ctl") is what reaches a socket in the middle of its handshake: the TLS
        wrapper takes over the original socket object, but a shutdown of the copy ends the connection itself."""
        with self.lock:
            c = self.conns.pop(s, None) or {}
        for x in (c.get("ctl"), s):
            if x is None:
                continue
            try:
                x.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                x.close()
            except OSError:
                pass

    def start(self):
        self.thread = threading.Thread(target=self.run, name="phone-link", daemon=True)
        self.thread.start()
        return self

    def stop(self):
        self.stop_ev.set()
        if self.thread:
            self.thread.join(5)
        self.close_listeners()

    def trouble(self, where, e):
        """Logged once per kind of trouble: a listener that keeps failing never floods the history."""
        k = (where, type(e).__name__)
        if k not in self.logged:
            self.logged.add(k)
            log_event("phone_error", where=where, why="%s: %s" % (type(e).__name__, e))

    def run(self):
        import select
        last = 0.0
        while not self.stop_ev.is_set():
            if time.time() - last >= 1.0:
                try:
                    self.refresh()
                except Exception as e:                  # Phone link trouble never stops its host
                    self.trouble("refresh", e)
                last = time.time()
            socks = list(self.listening)
            if not socks:
                self.stop_ev.wait(0.5)
                continue
            try:
                ready = select.select(socks, [], [], 0.5)[0]
            except (OSError, ValueError):
                self.stop_ev.wait(0.2)
                continue
            for s in ready:
                try:
                    if s.type == socket.SOCK_STREAM:
                        self.accept(s)
                    else:
                        self.probe(s)
                except Exception as e:                  # one bad connection or packet never stops the listener
                    self.trouble("accept" if s.type == socket.SOCK_STREAM else "probe", e)

    def is_shared(self, ip):
        """Several paired phones have connected from this one address (a VPN or router that forwards for them): a
        failure there counts against the identity tried, not the whole address."""
        return len(self.shared.get(ip, ())) >= 2

    def accept(self, ls):
        raw, peer = ls.accept()
        t = time.time()
        if not phone_peer_ok(peer[0], self.nets):
            raw.close()                                 # never a byte read or written
            return
        ip = phone_addr_key(peer[0])                    # an address, or an IPv6 /64: one household's share
        victim = None
        with self.lock:
            ok = self.is_shared(ip) or self.banned.get(ip, 0) < t
            if ok:
                half = [(sk, c) for sk, c in self.conns.items() if not c["est"]]
                mine = [x for x in half if x[1]["ip"] == ip]
                count = collections.Counter(c["ip"] for _, c in half)
                # who makes room: a connection that hasn't said who it is, then one that named an identity nobody
                # has, then (only if every one is a paired phone or the open pairing) the oldest; among equals the
                # busiest address, then the oldest
                order = lambda x: (2 if x[1]["known"] else 1 if x[1]["tried"] else 0, -count[x[1]["ip"]], x[1]["t"])
                if len(mine) >= PHONE_MAX_HALF_OPEN_PER_IP:
                    victim = min(mine, key=order)[0]
                elif len(half) >= PHONE_MAX_HALF_OPEN:
                    victim = min(half, key=order)[0]
                try:
                    ctl = raw.dup()
                except OSError:
                    ctl = None
                self.conns[raw] = {"ip": ip, "t": t, "est": False, "dev": None, "revoke": None, "ctl": ctl,
                                   "tried": False, "known": False}
        if victim is not None:
            self.drop(victim)
        if not ok:
            raw.close()                                 # never a byte read or written
            return
        threading.Thread(target=self.serve_one, args=(raw, ip), daemon=True).start()

    def failed(self, ip, identity=None):
        """A handshake that named an identity and failed. (A connection closed to make room, or one that never said
        who it was, isn't a failure: a phone squeezed out by a flood is never refused for it.)"""
        t = time.time()
        key = (ip, identity) if self.is_shared(ip) else ip
        with self.lock:
            xs = [x for x in self.fails.get(key, []) if t - x < PHONE_FAILS[1]] + [t]
            self.fails[key] = xs[-PHONE_FAILS[0]:]
            if len(xs) >= PHONE_FAILS[0]:
                self.banned[key] = t + PHONE_FAILS[1]
            if len(self.fails) > 1024:
                self.fails = dict(list(self.fails.items())[-512:])
            if len(self.banned) > PHONE_BANNED_MAX:
                self.banned = dict(sorted(self.banned.items(), key=lambda kv: kv[1])[-PHONE_BANNED_MAX // 2:])

    def context(self, got, ip=None, entry=None):
        import ssl
        ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        ctx.minimum_version = ssl.TLSVersion.TLSv1_2
        ctx.set_ciphers(PHONE_CIPHERS)                  # TLS 1.2: ECDHE-PSK with an AEAD only
        ctx.options |= ssl.OP_NO_TICKET | ssl.OP_NO_COMPRESSION | getattr(ssl, "OP_NO_RENEGOTIATION", 0)
        ctx.options &= ~0x400                           # SSL_OP_ALLOW_NO_DHE_KEX: TLS 1.3 PSK always with (EC)DHE
        ctx.num_tickets = 0

        def callback(identity):
            got["tried"] = identity
            if entry is not None:
                entry["tried"] = True
            try:
                k = None if self.banned.get((ip, identity), 0) > time.time() else self.psk(identity)
            except Exception:
                k = None
            if k:
                got["identity"] = identity
                if entry is not None:
                    entry["known"] = True                # a paired phone or the open pairing: kept when room is made
                return k
            return self.dummy_key(identity)             # fails exactly like a wrong key would
        ctx.set_psk_server_callback(callback)
        return ctx

    def serve_one(self, raw, ip):
        got, s = {}, None
        try:
            raw.setblocking(True)
            raw.settimeout(PHONE_HANDSHAKE_SECONDS)
            with self.lock:
                entry = self.conns.get(raw)
            try:
                s = self.context(got, ip, entry).wrap_socket(raw, server_side=True)
            except (OSError, ValueError):
                with self.lock:
                    made_room = raw not in self.conns   # closed to make room, turned off, or forgotten
                if "tried" in got and not made_room:
                    self.failed(ip, got.get("tried"))
                return
            ident = got.get("identity") or ""
            if not ident:                               # never: an unknown identity can't finish the handshake
                return
            with self.lock:
                if raw not in self.conns:               # dropped meanwhile (off, forgotten, made room)
                    return
                est = [c for c in self.conns.values() if c["est"]]
                if len(est) >= PHONE_MAX_CONN or sum(1 for c in est if c["ip"] == ip) >= PHONE_MAX_CONN_PER_IP:
                    return
                c = self.conns.pop(raw)
                c.update(est=True, dev=ident[7:] if ident.startswith("slp1:d:") else None)
                self.conns[s] = c
                if c["dev"]:
                    self.shared.setdefault(ip, set()).add(c["dev"])
                    if len(self.shared) > 256:
                        self.shared = dict(list(self.shared.items())[-128:])
            if ident.startswith("slp1:p:"):
                self.pair_session(s, ident[7:], ip)
            elif self.device(ident[7:]) and self.state["on"]:   # forgotten during the handshake: no session
                self.session(s, ident[7:])
        except Exception as e:
            self.trouble("connection", e)
        finally:
            for x in (raw, s):
                if x is not None:
                    self.drop(x)

    # -------------------------------------------------- one connection
    def lines(self, s, deadline_fn):
        """Request lines from s, one at a time; None when there is nothing new yet (a moment to check revocation).
        Ends when the connection ends or times out; a line over 16 KB is answered too_large and ends it."""
        buf = b""
        s.settimeout(0.5)
        while True:
            line = None
            if b"\n" in buf:
                line, buf = buf.split(b"\n", 1)
            if len(line if line is not None else buf) > PHONE_LINE_MAX:
                self.send(s, _phone_error(None, "too_large", "a request is at most 16 KB"))
                return
            if line is not None:
                yield line
                continue
            if time.time() > deadline_fn() or self.stop_ev.is_set():
                return
            try:
                chunk = s.recv(4096)
            except (TimeoutError, socket.timeout):
                chunk = None
            except OSError:
                return
            if chunk == b"":
                return
            if chunk:
                buf += chunk
            yield None

    def send(self, s, obj):
        data = (json.dumps(obj, separators=(",", ":")) + "\n").encode("utf-8")
        s.settimeout(10)
        s.sendall(data)
        s.settimeout(0.5)

    def pair_session(self, s, pairing_id, ip):
        """A connection with the pairing secret. The first one burns it and gets this phone's id and key; any later
        one (the person's own phone, if something else scanned first) is told the code was already used."""
        def burn(d):
            pa = d.get("pairing")
            if not (d.get("on") and pa and pa["id"] == pairing_id and time.time() < pa["expires"]):
                return "late"
            if pa.get("used"):
                return "used"
            pa["used"] = True
            return "ok"
        got = change_phones(burn)
        if got != "ok":
            if got == "used":
                self.send(s, _phone_error(None, "code_used", "This code was already used by another device; check "
                                                             "the Studio Lock window"))
            return
        self.load_state(force=True)
        log_event("phone", action="pairing_used")
        end = time.time() + 30
        for line in self.lines(s, lambda: end):
            if line is None:
                continue
            req = _phone_request(line)
            rid = _phone_rid(req)
            if not isinstance(req, dict) or req.get("op") not in ("hello", "pair"):
                self.send(s, _phone_error(rid, "not_paired", "send pair first"))
                return
            if req["op"] == "hello":
                self.send(s, self.hello(rid, None))
                continue
            name, did = phone_name(req.get("name")), secrets.token_hex(16)

            def add(d):
                if not d["on"] or len(d["devices"]) >= PHONE_MAX_DEVICES:   # turned off meanwhile, or full
                    return False
                d["devices"].append({"id": did, "name": name, "paired": iso()})
                return True
            if not change_phones(add):
                self.send(s, _phone_error(rid, "too_many_phones", "Phone link is off, or %d phones are paired: "
                                                                  "forget one first" % PHONE_MAX_DEVICES))
                return
            self.load_state(force=True)
            key = phone_device_key(did, key=self.key)
            ident = machine_identity(self.cfg)
            self.send(s, {"v": PHONE_PROTOCOL, "id": rid, "ok": True, "device": {"id": did, "name": name},
                          "identity": "slp1:d:" + did, "key": b64url(key),
                          "machine": {"id": ident["id"], "name": ident["name"]}, "port": self.port})
            log_event("phone", action="paired", device=did[:8])
            audit("phone", "a phone was paired: %s (%s)" % (name, did[:8]), by="the pairing code")
            return

    def hello(self, rid, device_id):
        ident = machine_identity(self.cfg)
        dev = self.device(device_id) if device_id else None
        return {"v": PHONE_PROTOCOL, "id": rid, "ok": True, "protocol": PHONE_PROTOCOL, "studio_lock": __version__,
                "machine": {"id": ident["id"], "name": ident["name"]},
                "device": {"id": dev["id"], "name": dev["name"]} if dev else None,
                "ops": ["hello", "ping", "report", "watch", "mode", "reorder"] if dev else ["hello", "pair"]}

    def report(self):
        """(etag, report): one report every 2 seconds for every phone."""
        import hashlib
        with self.report_lock:
            if self.report_doc is None or time.time() - self.report_at >= PHONE_REPORT_SECONDS:
                doc = phone_report(load_config(config_path(self.cfg_path)))
                stable = {k: v for k, v in doc.items() if k not in ("time", "live")}
                self.report_doc, self.report_at = doc, time.time()
                self.report_etag = hashlib.sha256(json.dumps(stable, sort_keys=True).encode("utf-8")).hexdigest()[:16]
            return self.report_etag, self.report_doc

    def session(self, s, device_id):
        tokens, last_t, last_req = float(PHONE_BURST), time.time(), time.time()
        dev = self.device(device_id) or {"name": "phone"}
        self.seen(device_id)
        for line in self.lines(s, lambda: last_req + PHONE_IDLE_SECONDS):
            if not self.device(device_id) or not self.state["on"]:
                return self.revoked(s)
            if line is None:
                continue
            t = time.time()
            tokens = min(float(PHONE_BURST), tokens + (t - last_t) * PHONE_PER_SECOND)
            last_t, last_req = t, t
            req = _phone_request(line)
            rid = _phone_rid(req)
            if tokens < 1:
                self.send(s, _phone_error(rid, "slow_down", "at most one request a second"))
                continue
            tokens -= 1
            if not isinstance(req, dict) or not isinstance(req.get("op"), str):
                self.send(s, _phone_error(rid, "bad_request", "one JSON object per line, with an op"))
                continue
            try:
                out = self.answer(s, req, rid, device_id, dev)
            except BoardError as e:
                out = _phone_error(rid, "busy", "%s; ask again in a moment" % e)
            except SystemExit as e:                     # a broken config.json
                out = _phone_error(rid, "unavailable", str(e.code))
            if out is None:                             # revoked while watching
                return self.revoked(s)
            self.send(s, out)
            self.seen(device_id)

    def revoked(self, s):
        try:
            self.send(s, {"v": PHONE_PROTOCOL, "ok": False, "event": "revoked", "error": "revoked",
                          "message": "this phone was forgotten or Phone link was turned off"})
        except OSError:
            pass

    def seen(self, device_id):
        p = person_path("phones_seen.json")
        d = _read_json(p, {}) or {}
        if (minutes_since(d.get(device_id)) or 1e9) < 1:
            return
        d = {k: v for k, v in d.items() if self.device(k)}
        d[device_id] = iso()
        try:
            write_json(p, d)
        except OSError:
            pass

    def answer(self, s, req, rid, device_id, dev):
        op = req["op"]
        if op == "ping":
            return {"v": PHONE_PROTOCOL, "id": rid, "ok": True}
        if op == "hello":
            return self.hello(rid, device_id)
        if op == "report":
            etag, doc = self.report()
            return {"v": PHONE_PROTOCOL, "id": rid, "ok": True, "etag": etag, "report": doc}
        if op == "watch":
            secs = req.get("seconds")
            secs = min(PHONE_WATCH_SECONDS, max(1.0, float(secs))) if isinstance(secs, (int, float)) and \
                not isinstance(secs, bool) else PHONE_WATCH_SECONDS
            end, have = time.time() + secs, req.get("etag")
            while True:
                etag, doc = self.report()
                if etag != have:
                    return {"v": PHONE_PROTOCOL, "id": rid, "ok": True, "changed": True, "etag": etag, "report": doc}
                if time.time() >= end:
                    return {"v": PHONE_PROTOCOL, "id": rid, "ok": True, "changed": False, "etag": etag}
                self.stop_ev.wait(0.5)
                if self.stop_ev.is_set() or not self.device(device_id) or not self.state["on"]:
                    return None
        if op == "mode":
            mode = req.get("mode")
            if mode not in ("normal", "using", "paused"):
                return _phone_error(rid, "bad_request", "mode is using or paused")
            if lockdown() and mode != "paused":
                return _phone_error(rid, "lockdown", "the glass is broken: run studio_lock restore in a terminal")
            if mode_loosens(mode):
                return dict(_phone_error(rid, "loosen", "only the person gives agents more room, in their own "
                                                        "terminal"), how="studio_lock mode %s" % mode)
            o = set_mode(mode, by="phone: %s" % dev["name"])
            return {"v": PHONE_PROTOCOL, "id": rid, "ok": True, "mode": o}
        if op == "reorder":
            first, before = req.get("move"), req.get("before")
            if not (isinstance(first, str) and isinstance(before, str)) or first == before:
                return _phone_error(rid, "bad_request", "reorder needs move and before: two waiting jobs' names")
            found = {handle(q): q for q in load_board()["queue"]}
            qa, qb = found.get(first), found.get(before)
            if not qa or not qb:
                return _phone_error(rid, "not_waiting", "%s is not waiting any more" % (first if not qa else before))
            with priorities_lock():                     # the same lock as every other change of the priorities
                d = json.loads(json.dumps(load_priorities()["data"]))
                apply_nudge(d, qa, qb, first, before)
                save_priorities(d)
            what = "%s %r goes before %s %r" % (qa["owner"], qa["job"], qb["owner"], qb["job"])
            log_event("priority", action="nudge", what=what, by="phone")
            audit("setting", "priority: %s" % what, by="phone: %s" % dev["name"])
            with self.report_lock:
                self.report_doc = None                  # the next report shows the new order
            return {"v": PHONE_PROTOCOL, "id": rid, "ok": True}
        return _phone_error(rid, "unknown_op", "this Studio Lock knows: hello, ping, report, watch, mode, reorder")

    # -------------------------------------------------- discovery
    def probe(self, us):
        """Answer a paired phone's probe (PHONE-LINK.md, "Finding the computer"); stay silent for anything else.
        Budgets: 5 probes per address in 10 s, 500 checked from everyone, 50 answers."""
        import hmac
        data, peer = us.recvfrom(256)
        ip, t, win = peer[0], time.time(), PHONE_PROBE_RATE[1]
        if len(data) != 52 or data[:4] != b"SLD1" or not phone_peer_ok(ip, self.nets):
            return
        with self.lock:
            xs = [x for x in self.probes.get(ip, []) if t - x < win]
            self.checks = [x for x in self.checks if t - x < win]
            if len(xs) >= PHONE_PROBE_RATE[0] or len(self.checks) >= PHONE_PROBE_CHECKS:
                return
            self.probes[ip] = xs + [t]
            self.checks.append(t)
            if len(self.probes) > 256:
                self.probes = dict(list(self.probes.items())[-128:])
        nonce, tag = data[4:20], data[20:52]
        if nonce in self.nonces:
            return
        for dev in self.state["devices"]:
            dk = phone_discovery_key(phone_device_key(dev["id"], key=self.key))
            if hmac.compare_digest(hmac.new(dk, b"probe" + nonce, "sha256").digest(), tag):
                with self.lock:
                    self.answers = [x for x in self.answers if t - x < win]
                    if len(self.answers) >= PHONE_PROBE_ANSWERS:
                        return
                    self.answers.append(t)
                    self.nonces[nonce] = t
                    while len(self.nonces) > 4096:
                        self.nonces.popitem(last=False)
                port = struct.pack(">H", self.port or 0)
                us.sendto(b"SLR1" + port + hmac.new(dk, b"answer" + nonce + port, "sha256").digest(), peer)
                return


def _phone_request(line):
    if len(line) > PHONE_LINE_MAX:
        return None
    try:
        return json.loads(line.decode("utf-8"))
    except (ValueError, UnicodeDecodeError, RecursionError):   # deep nesting too
        return None


def _phone_rid(req):
    """The request's id, echoed only if it is a short string or a small whole number."""
    rid = req.get("id") if isinstance(req, dict) else None
    if isinstance(rid, str) and len(rid) <= 64 or isinstance(rid, int) and not isinstance(rid, bool) and \
            abs(rid) <= 2 ** 53:
        return rid
    return None


def _phone_error(rid, code, message):
    return {"v": PHONE_PROTOCOL, "id": rid, "ok": False, "error": code, "message": message}


# -------------------------------------------------- the phone command

def phone_summary():
    """For the report: on or off and how many phones, never their names, ids or keys."""
    st = load_phones()
    return {"on": st["data"]["on"], "phones": len(st["data"]["devices"])}


def phone_open_pairing(port=None):
    """Turn Phone link on and open a 10-minute pairing (the caller has the person's yes). Returns the pairing."""
    pa = {"id": secrets.token_hex(8), "expires": int(time.time()) + PHONE_PAIR_SECONDS}

    def go(d):
        pa["turned_on"] = not d["on"]                   # only then does it turn Phone link off again at the end
        d["on"], d["pairing"] = True, pa
        if port:
            d["port"] = port
        return d["port"]
    port = change_phones(go)
    log_event("phone", action="pairing_open", port=port)
    audit("phone", "Phone link on, a phone may pair for 10 minutes (port %d)" % port, by="the person")
    return dict(pa, port=port)


def phone_close_pairing(pairing_id):
    """End a pairing (it ran out, Ctrl+C, the dashboard stopped). If that pairing turned Phone link on and no phone is
    paired, Phone link turns off again."""
    def go(d):
        if d.get("pairing") and d["pairing"]["id"] == pairing_id:
            if d["pairing"].get("turned_on") and not d["devices"]:
                d["on"] = False
            d["pairing"] = None
    if os.path.lexists(person_path("phones.json")):
        change_phones(go)


def phone_forget(device_id, by=None):
    """Forget one phone: its next handshake fails, and a connection it has now ends within seconds. Returns its
    entry, or None when no such phone is paired."""
    def go(d):
        hit = next((y for y in d["devices"] if y["id"] == device_id), None)
        d["devices"] = [y for y in d["devices"] if y["id"] != device_id]
        return hit
    if not os.path.lexists(person_path("phones.json")):
        return None
    hit = change_phones(go)
    if hit:
        log_event("phone", action="forgot", device=device_id[:8], by=by)
        audit("phone", "a phone was forgotten: %s (%s)" % (hit["name"], device_id[:8]), by=by)
    return hit


def phone_paired_line(name, device_id):
    """What the terminal says when a phone pairs: who, and how to undo it if it wasn't the person's phone."""
    return ("studio_lock: Paired: %s, just now. Not your phone? Run `studio_lock phone forget %s` (or click \"Not my "
            "phone? Forget it\" on the dashboard)." % (name, device_id[:8]))


def phone_pairing_view(cfg, pa, hosts=None):
    """The pairing link and its QR code."""
    ident = machine_identity(cfg)
    hosts = hosts if hosts else phone_addresses(cfg)
    uri = phone_pair_uri(ident, hosts, pa["port"], phone_pairing_secret(pa), pa["id"])
    return {"uri": uri, "qr": qr_matrix(uri.encode("utf-8")), "hosts": hosts, "expires": pa["expires"]}


def phone_wait_paired(pa, before, until=None, stop=None):
    """Wait until the pairing gives a new phone: that phone's {"id", "name"}. None when it expires unused, Phone link
    is turned off, the code was used but that phone never finished pairing, or `stop` (an Event) is set."""
    known = {x["id"] for x in before}
    end, used = min(pa["expires"], until or pa["expires"]), None
    while time.time() < (used + 35 if used else end) and not (stop and stop.is_set()):
        st = load_phones()["data"]
        new = [x for x in st["devices"] if x["id"] not in known]
        if new:
            return new[-1]
        if not st["on"]:
            return None
        if used is None and (not st["pairing"] or st["pairing"]["id"] != pa["id"] or st["pairing"]["used"]):
            used = time.time()                          # burned: its phone has 30 seconds to finish
        time.sleep(0.25)
    return None


def phone_command(a, cp):
    act = a.action
    st = load_phones()
    d = st["data"]
    if act == "list":
        seen = _read_json(person_path("phones_seen.json"), {}) or {}
        print("Phone link is %s%s." % ("on" if d["on"] else "off", ", port %d" % d["port"] if d["on"] else ""))
        if st["ignored"]:
            print("  NOTE: " + st["ignored"])
        for x in d["devices"]:
            print("  %-24s %s  paired %s%s" % (x["name"], x["id"][:8], local_text(x["paired"]) if x["paired"] else
                                             "(unknown)", ", last seen %s" % local_text(seen[x["id"]]) if
                                             isinstance(seen.get(x["id"]), str) else ""))
        if not d["devices"]:
            print("  No phones paired. Pair one with `studio_lock phone pair` in your own terminal.")
        why = phone_support()
        if why and d["on"]:
            print("  NOTE: %s, so this computer doesn't answer phones now." % why)
        return 0
    if act == "off":
        def go(x):
            x["on"], x["pairing"] = False, None
        if os.path.lexists(person_path("phones.json")):   # a fresh install: already off, and nothing is written
            change_phones(go)
            log_event("phone", action="off")
            audit("phone", "Phone link off")
        print("studio_lock: Phone link is off: no port is open and nothing is sent. Paired phones are kept; "
              "`studio_lock phone on` turns it back on.")
        return 0
    if act == "forget":
        key = (a.target or "").strip()
        hits = [x for x in d["devices"] if x["id"] == key or (len(key) >= 6 and x["id"].startswith(key))] or \
            [x for x in d["devices"] if x["name"].lower() == key.lower()]
        if len(hits) != 1:
            print("studio_lock: %s. `studio_lock phone list` shows each phone's name and id." % (
                "no paired phone is called %r" % key if not hits else "several phones are called %r: use the id" %
                key))
            return 1
        gone = hits[0]["id"]
        phone_forget(gone)
        print("studio_lock: forgot %s (%s): it can't connect any more, and a connection it has now ends within "
              "seconds." % (hits[0]["name"], gone[:8]))
        return 0
    why = phone_support()
    if why:
        print("studio_lock: %s. Everything else in Studio Lock works on this Python." % why)
        return 1
    if act == "serve":
        if not d["on"]:
            print("studio_lock: %s; nothing to serve. The person turns it on with `studio_lock phone pair` (or `phone "
                  "on`) in their own terminal." % PHONE_OFF_TEXT)
            return 1
        return phone_serve(cp)
    if act == "on":
        if not d["devices"]:
            print("studio_lock: no phone is paired yet: run `studio_lock phone pair` instead.")
            return 1
        ok, no = person_confirms("Phone link turns on: this computer listens on your own network for the %d phone%s "
                                 "you paired" % (len(d["devices"]), "" if len(d["devices"]) == 1 else "s"),
                                 does="turns on Phone link")
        if not ok:
            print("studio_lock: not changed: %s." % no)
            return 1

        def go(x):
            x["on"] = True
        change_phones(go)
        log_event("phone", action="on")
        audit("phone", "Phone link on", by="the person")
        print("studio_lock: Phone link is on. It answers while the dashboard, the service or `studio_lock phone "
              "serve` runs.")
        return 0
    if act == "pair":
        cfg = load_config(cp)
        port = a.port or d["port"]
        if not 1024 <= port <= 65535:
            print("studio_lock: --port is a number from 1024 to 65535.")
            return 2
        hosts = []
        for h in a.host or []:
            x = _phone_addr(h)
            if x is None:
                print("studio_lock: --host %s is not an IP address." % h)
                return 2
            hosts.append(str(x))
        ok, no = person_confirms("Phone link turns on (this computer listens on your own network, port %d) and a "
                                 "phone may pair in the next 10 minutes" % port, does="turns on Phone link")
        if not ok:
            print("studio_lock: not changed: %s." % no)
            return 1
        return phone_pair(cp, cfg, port, hosts)
    return 2


def phone_pair(cp, cfg, port, hosts, serve_after=True, until=None):
    before = load_phones()["data"]["devices"]
    pa = phone_open_pairing(port)
    host = PhoneHost(cp, "phone pair").start()
    view = phone_pairing_view(cfg, pa, hosts)
    print(qr_text(view["qr"]))
    print("Scan this in B7 Launcher (Connect to Studio Lock) or another Phone link app. It works once, until %s." %
          local_text(iso(datetime.datetime.fromtimestamp(pa["expires"]).astimezone())))
    print("This computer's addresses in it: %s (port %d). Add one with --host if your phone can't reach these." % (
        ", ".join(view["hosts"]) or "none found", pa["port"]))
    sys.stdout.flush()
    try:
        new = phone_wait_paired(pa, before, until)
        if not new:
            phone_close_pairing(pa["id"])
            print("studio_lock: the code expired unused. Run `studio_lock phone pair` again for a new one.")
            return 1
        print(phone_paired_line(new["name"], new["id"]))
        print("Phone link stays on; `studio_lock phone list` shows your phones.")
        if serve_after and host.listening:
            print("This terminal answers your phone now; Ctrl+C stops answering here (Phone link stays on, and "
                  "the dashboard or the background service answer when they run).", flush=True)
            while True:
                time.sleep(1)
        return 0
    except KeyboardInterrupt:
        phone_close_pairing(pa["id"])
        return 0
    finally:
        host.stop()


def phone_serve(cp, seconds=None):
    host = PhoneHost(cp, "phone serve").start()
    print("studio_lock: answering paired phones on your own network while this runs (Ctrl+C stops it).", flush=True)
    end = time.time() + seconds if seconds else float("inf")
    try:
        while time.time() < end:
            time.sleep(0.5)
    except KeyboardInterrupt:
        pass
    finally:
        host.stop()
    return 0


_DASH_PHONE = {}                                        # port: the running dashboard's Phone link
CONFIRM_LOCK = threading.Lock()                         # the dashboard asks one question at a time at its terminal
PAIR_TAG_WORDS = (("blue", "green", "orange", "purple", "red", "yellow", "silver", "gold"),
                  ("fox", "owl", "bear", "hare", "wren", "seal", "lynx", "crane"))


class DashPhone:
    """The dashboard's Phone link: its listener, and the "Pair a phone" flow (asking, refused, canceled, ready,
    paired, forgotten, expired). The page that asks gets a two-word tag, and the question at the terminal shows the
    same tag, so the person can tell which page asked. A second request while one is open cancels both: the person
    starts again."""

    def __init__(self, cfg_path):
        self.cfg_path = cfg_path
        self.host = PhoneHost(cfg_path, "dashboard")
        self.lock = threading.Lock()
        self.pairing, self.gen, self.flow_stop = {"state": None}, 0, threading.Event()

    def start(self):
        self.host.start()
        return self

    def stop(self):
        self.close()
        self.host.stop()

    def close(self):
        """End a pairing this page opened (the dashboard stops, or restarts on new code)."""
        with self.lock:
            pid, st = self.pairing.get("pairing_id"), self.pairing.get("state")
            if st in ("asking", "ready"):
                self.gen += 1
                self.flow_stop.set()
                self.pairing = {"state": "expired"}
        if pid and st in ("asking", "ready"):
            try:
                phone_close_pairing(pid)
            except Exception:
                pass

    def ask(self):
        """POST /api/phone/pair."""
        cancel, session, tag = None, None, None
        with self.lock:
            if self.pairing.get("state") in ("asking", "ready"):     # two requests at once: neither goes on
                cancel = self.pairing.get("pairing_id")
                self.gen += 1
                self.flow_stop.set()
                self.pairing = {"state": "canceled", "why": "two requests at once, start again"}
            else:
                self.gen += 1
                self.flow_stop = threading.Event()
                session = secrets.token_urlsafe(24)    # this page's own key to its QR code (memory only)
                tag = "%s %s" % (secrets.choice(PAIR_TAG_WORDS[0]), secrets.choice(PAIR_TAG_WORDS[1]))
                self.pairing = {"state": "asking", "session": session, "tag": tag}
                threading.Thread(target=self.flow, args=(self.gen, tag, self.flow_stop), daemon=True).start()
        if cancel:
            phone_close_pairing(cancel)
            print("studio_lock: pairing canceled: two requests at once. Start again from the page.", flush=True)
        return dict(self.view(), session=session, tag=tag, how="Type the word shown in the terminal where you "
                                                               "started the dashboard.")

    def current(self, gen):
        return gen == self.gen

    def flow(self, gen, tag, stop):
        """The page asked to pair a phone: the person says yes at this dashboard's own terminal first. Any trouble
        ends it with the reason shown on the page; the person can click again."""
        pa = None
        try:
            why = phone_support()
            if why:
                ok, no = False, why
            else:
                with CONFIRM_LOCK:
                    if not self.current(gen):
                        return
                    ok, no = person_confirms(
                        "the dashboard page showing \"%s\" asks to pair a phone: Phone link turns on (this computer "
                        "listens on your own network) and a phone may pair in the next 10 minutes" % tag,
                        does="turns on Phone link")
            with self.lock:
                if not self.current(gen):
                    return
                if not ok:
                    self.pairing.update(state="refused", why=no)
                    return
            cfg = load_config(config_path(self.cfg_path))
            before = load_phones()["data"]["devices"]
            pa = phone_open_pairing()
            view = phone_pairing_view(cfg, pa)
            with self.lock:
                if not self.current(gen):
                    phone_close_pairing(pa["id"])
                    return
                self.pairing.update(state="ready", pairing_id=pa["id"], hosts=view["hosts"],
                                    qr=["".join("1" if c else "0" for c in r) for r in view["qr"]],
                                    expires=iso(datetime.datetime.fromtimestamp(pa["expires"]).astimezone()))
            print(qr_text(view["qr"]), flush=True)
            print("Scan this in B7 Launcher (Connect to Studio Lock). It works once, for 10 minutes.", flush=True)
            new = phone_wait_paired(pa, before, stop=stop)
            with self.lock:
                mine = self.current(gen)
                if mine:
                    self.pairing.update(state="paired", name=new["name"], device=new["id"], at=iso(), qr=None) \
                        if new else self.pairing.update(state="expired", qr=None)
            if new and mine:
                print(phone_paired_line(new["name"], new["id"]), flush=True)
            elif not new:
                phone_close_pairing(pa["id"])
        except BaseException as e:                      # SystemExit from a broken config too
            if pa:
                try:
                    phone_close_pairing(pa["id"])
                except Exception:
                    pass
            with self.lock:
                if self.current(gen):
                    self.pairing = {"state": "refused", "why": "%s: %s" % (type(e).__name__, e)}

    def view(self, session=None):
        """Phone link for the page. The QR code goes only to the page that asked for this pairing (its session key,
        held in that page's memory), and only until the code is used or runs out."""
        import hmac
        st = load_phones()
        pa = st["data"]["pairing"]
        with self.lock:
            p = dict(self.pairing)
        out = {k: v for k, v in p.items() if k in ("state", "why", "expires", "name", "device", "at", "hosts")}
        live = p.get("state") == "ready" and pa and pa["id"] == p.get("pairing_id") and not pa["used"] and \
            time.time() < pa["expires"]
        if live and session and p.get("session") and hmac.compare_digest(
                str(session).encode("utf-8"), p["session"].encode("utf-8")):
            out["qr"] = p.get("qr")
        return {"on": st["data"]["on"], "phones": len(st["data"]["devices"]), "support": phone_support(),
                "pairing": out}

    def forget(self, device_id):
        """ "Not my phone? Forget it": asks for less, so the page may."""
        found = phone_forget(device_id, by="dashboard")
        with self.lock:
            if found and self.pairing.get("device") == device_id:
                self.pairing["state"] = "forgotten"
        return found


AGENT_HELP = """Studio Lock shares this computer between several AI agents and the person using it. Run every heavy
command (builds, test suites, renders, local AI models, installs to a phone) through it, so jobs take turns and the
computer stays usable. It never stops a job by itself (only the person can, by breaking the glass). If memory runs
critically short it may pause (suspend) the fastest-growing job it started and resumes it by itself; your output and
`ticket status` say so. Nothing to do then.
Every line it prints says what to do next.

  python studio_lock.py run -- <command>
      Runs now if there is room (same output, same exit code as the command). Exit 75 means busy: do other work,
      then run the same command again later. Add --wait 10 to wait up to 10 minutes on purpose instead.
  python studio_lock.py run --ticket -- <command>
      Same, but if it must wait it returns at once (exit 75) with a ticket, and the job then runs by itself when
      its turn comes. Do NOT run the same command again; follow the ticket.
  python studio_lock.py start -- <command>
      Always returns at once (exit 0) with a ticket; the job runs when its turn comes.
  python studio_lock.py ticket status <ticket> --wait 40
      Waits up to 40 seconds. Exit 75: not finished yet, ask again. Otherwise the exit code is the job's own (1 if
      it was canceled or lost, 2 for an unknown ticket), and the last lines of its output are shown.
  python studio_lock.py ticket log <ticket>      the job's output    |    ticket cancel <ticket>   take it out of line
      (only its owner cancels it: add the same --owner you started it with, if you gave one)
  python studio_lock.py status                   what is running and waiting, and why

To set it up for the AI agent tools on this computer (once; the person only has to tell you "use Studio Lock"):
  python studio_lock.py setup        prints every change it makes and how to undo it (setup --undo)

Before the -- you may name things only one job can use at a time: a configured phone, desktop (mouse and keyboard),
clipboard, or port-3000 (a network port). You may mark your own job --priority low, --overnight (it runs when the
person is away) or --ready-by 17:00. High and Urgent priorities are set only by the person. Add --json for one JSON
object per Studio Lock line.
When you know them, say which tool, model and effort level you are, so the person can compare agents on real
numbers: --agent codex --model gpt-5 --effort high (or STUDIO_LOCK_AGENT, STUDIO_LOCK_MODEL, STUDIO_LOCK_EFFORT)."""


# ---------------------------------------------------------------- commands

def _count(kind, flag, least):
    """An argparse type: a number no smaller than least (so --cpu -1 is refused, not booked as nothing)."""
    def read(text):
        try:
            v = kind(text)
        except ValueError:
            raise argparse.ArgumentTypeError("%s takes a number, not %r" % (flag, text))
        if not v >= least or v != v or v in (float("inf"),):
            raise argparse.ArgumentTypeError("%s must be at least %s" % (flag, least))
        return v
    return read


def _stdout_gone():
    try:
        sys.stdout.flush()
        return False
    except OSError:
        return True


# ================================================================ Studio Lock 4, milestone 5: setup for agent tools
# `setup` tells the AI agent tools on this computer about Studio Lock in one step, and `setup --undo` takes it back.
# Each tool gets only what its own documentation describes (docs/SETUP.md lists every file with its source): a skill
# (the open Agent Skills format), a marked block in the tool's own instructions file, or a rules file of our own; a
# hook only where the tool documents one that adds a note for the agent without deciding anything (Claude Code and
# Codex: PreToolUse and SessionEnd; Cursor: sessionStart). Hooks are user-level only: a project's .claude/settings.json
# is also read by Copilot CLI, whose preToolUse hooks deny on a crash. Every hook is fail-open (see setup_hook_command).
# Setup never reads a sign-in file, never touches a tool's own program, makes no network call, and prints every change
# as a diff (with anything that looks like a key hidden) and how to undo it. Telling an agent "use Studio Lock" is the
# whole install: the agent runs setup, and its tool's own prompt for running that command is the person's yes. A
# person who runs it by hand at a terminal is asked file by file.
# Undo works from what the files hold, never from a record: for each file setup can touch (computed the same way setup
# computes them), it removes only Studio Lock's own text, recognized by exact shape (a hook whose command is one setup
# generates, a block or skill file whose text is one of setup's templates). The manifest (setup/manifest.json in
# Studio Lock's home) only holds hints: which tools use a file, whether setup made it, and its hash from before, used to
# say "restored exactly" and to decide whether a file left empty can go. Nothing in it can make undo cut or delete
# anyone's text, and nothing is ever put back from it.

SETUP_MARK = "studio-lock:setup"              # in every hook command, block marker and skill file Studio Lock adds
SETUP_TOOLS = ("claude", "codex", "antigravity", "cursor", "copilot", "opencode", "cline", "amp")
SETUP_ALIASES = {"claude-code": "claude", "copilot-cli": "copilot", "github-copilot": "copilot", "codex-cli": "codex",
                 "gemini-antigravity": "antigravity", "ampcode": "amp"}
SETUP_BLOCK_BEGIN = ("<!-- %s begin: added by `studio_lock setup`; `studio_lock setup --undo` removes it -->" %
                     SETUP_MARK)
SETUP_BLOCK_END = "<!-- %s end -->" % SETUP_MARK
SETUP_HOW_GENERIC = "python3 /path/to/studio_lock.py"   # the repo copies; setup writes the real path
SETUP_LIGHT = {"git", "ls", "cat", "echo", "printf", "grep", "rg", "cd", "pwd", "mkdir", "rm", "cp", "mv", "head",
               "tail", "sed", "awk", "find", "which", "where", "touch", "chmod", "diff", "wc", "sort", "jq", "curl",
               "wget", "gh", "code", "open", "start", "explorer", "less", "more", "type", "dir", "tree", "stat", "file"}
SETUP_WHOLE = ("skill", "rule", "antigravity-rule")     # whole files of Studio Lock's own

SETUP_GUIDE = """Several AI agents and a person share this computer through Studio Lock. Run every heavy command
(builds, test suites, renders, local AI models, installs to a phone or emulator) through it, so jobs take turns and
the computer stays usable. Below, `studio_lock` stands for `{how}`.

- `studio_lock run -- <command>` runs the command when there is room, with its own output and exit code. Exit 75
  means busy: read the reason it prints, do other work, then run the same command again later.
- `studio_lock start -- <command>` returns at once with a ticket, and the job runs by itself when its turn comes.
  Then `studio_lock ticket status <ticket> --wait 40` (exit 75: not finished yet, ask again). Never start the same
  command twice while its ticket waits or runs.
- `studio_lock status` shows what runs and waits, and why. `studio_lock agent-help` is the full guide.
- `studio_lock setup` (once per computer) tells the AI agent tools here about Studio Lock. It prints every change it
  makes and how to undo it (`studio_lock setup --undo`).

Always read the busy reason: it says what to do next. You may mark your own job `--priority low` or `--overnight`.
Never set a priority above normal, never edit Studio Lock's files or settings, and never try to loosen a limit, stop
another agent's job or get around a busy answer: those belong to the person at this computer."""

SETUP_GUIDE_V1 = """Several AI agents and a person share this computer through Studio Lock. Run every heavy command
(builds, test suites, renders, local AI models, installs to a phone or emulator) through it, so jobs take turns and
the computer stays usable. Below, `studio_lock` stands for `{how}`.

- `studio_lock run -- <command>` runs the command when there is room, with its own output and exit code. Exit 75
  means busy: read the reason it prints, do other work, then run the same command again later.
- `studio_lock start -- <command>` returns at once with a ticket, and the job runs by itself when its turn comes.
  Then `studio_lock ticket status <ticket> --wait 40` (exit 75: not finished yet, ask again). Never start the same
  command twice while its ticket waits or runs.
- `studio_lock status` shows what runs and waits, and why. `studio_lock agent-help` is the full guide.

Always read the busy reason: it says what to do next. You may mark your own job `--priority low` or `--overnight`.
Never set a priority above normal, never edit Studio Lock's files or settings, and never try to loosen a limit, stop
another agent's job or get around a busy answer: those belong to the person at this computer."""   # setup's text before Dec 16, 2026 (recognized and refreshed)

SETUP_SKILL = """---
name: studio-lock
description: Run heavy commands (builds, test suites, renders, local AI models, installs to a phone or emulator) through Studio Lock on a computer that several AI agents share, so jobs take turns and the computer stays usable. Use before any command that can take more than a few seconds or a lot of memory, and whenever a command answers busy (exit 75).
license: Apache-2.0
metadata:
  publisher: B7 Collective LLC
  managed-by: {mark}
---

# Studio Lock

{guide}
"""

SETUP_ANTIGRAVITY_RULE = """---
trigger: always_on
description: Studio Lock shares this computer between AI agents; run heavy commands through it.
---
<!-- {mark}: added by `studio_lock setup`; `studio_lock setup --undo` removes this file -->

# Studio Lock: this computer is shared

{guide}
"""

SETUP_RULE_FILE = """<!-- {mark}: added by `studio_lock setup`; `studio_lock setup --undo` removes this file -->

# Studio Lock: this computer is shared

{guide}
"""


SETUP_BAD_CHARS = "\"$`!%\u2018\u2019\u201a\u201b\u201c\u201d\u201e\u201f"


def setup_path_problem(p):
    """Why a path can't go into a command or into an agent's instructions (a control or format character such as a
    line break, U+2028, a right-to-left override or a zero-width space; a double or curly quote, $, `, ! or %), or
    None. The path is shown with repr, never raw."""
    import unicodedata
    bad = sorted(set(c for c in p if c in SETUP_BAD_CHARS or unicodedata.category(c) in ("Cc", "Cf", "Zl", "Zp")))
    if bad:
        return ("the path %r has %s, which a command or an agent's instructions can't hold safely" % (
            p, ", ".join(repr(c) for c in bad)))
    return None


def _in_venv(p):
    """The virtual environment folder p (a Python inside it) belongs to, or None."""
    d = os.path.dirname(os.path.dirname(os.path.abspath(p)))
    return d if os.path.isfile(os.path.join(d, "pyvenv.cfg")) else None


def _real_exe():
    """The Python that hooks, instructions and the service name: a stable path that survives an upgrade. The path
    this Python was started by is kept as it is (a Homebrew or distro shim such as /opt/homebrew/bin/python3 or
    /usr/bin/python3, which a minor upgrade keeps, where the versioned file behind it may go). Only a project's venv
    is left: its links are followed one step at a time to the first path outside the venv. The Windows Store alias
    keeps its own path."""
    if IS_WIN:                                          # Windows' own path rules (ntpath is os.path there)
        import ntpath
        exe = ntpath.abspath(sys.executable)
        return exe if "windowsapps" in exe.lower() else ntpath.realpath(exe)
    exe = os.path.abspath(sys.executable)
    venv = _in_venv(exe)
    if not venv:
        return exe
    seen = 0
    p = exe
    while os.path.islink(p) and seen < 20:
        nxt = os.readlink(p)
        p = os.path.normpath(os.path.join(os.path.dirname(p), nxt))
        seen += 1
        if os.path.normcase(os.path.commonpath([os.path.abspath(p), venv])) != os.path.normcase(venv):
            return p                                    # the first path outside the venv
    base = getattr(sys, "_base_executable", None)       # a venv with a copied Python: the one it was made from
    return base if base and os.path.isfile(base) and not _in_venv(base) else os.path.realpath(exe)


def _real_script():
    if IS_WIN:
        import ntpath
        return ntpath.realpath(SCRIPT_FILE)
    return os.path.realpath(SCRIPT_FILE)


def setup_how():
    """How an agent starts this Studio Lock: this Python and this file by their real paths, with forward slashes on
    Windows (Python takes them). A path that can't be written safely into instructions gives the neutral form."""
    exe, script = _slashes(_real_exe()), _slashes(_real_script())
    if setup_path_problem(exe) or setup_path_problem(script):
        return SETUP_HOW_GENERIC
    return " ".join(x if _shell_safe(x) else _dq(x) for x in (exe, script))


def _path_risk(p):
    """Why a path (its own folders, and through links, its real place) shouldn't be trusted, or None: a temporary
    folder, or (off Windows) a file or folder above it that belongs to another user (not this user or root) or that
    anyone can change (world-writable without the sticky bit)."""
    import tempfile
    tmp = os.path.realpath(tempfile.gettempdir())
    for q in dict.fromkeys([os.path.abspath(p), os.path.realpath(p)]):
        if _inside(q, tmp):
            return "%r is in a temporary folder (%s)" % (p, tmp)
        if IS_WIN:
            continue
        d = q
        while True:
            try:
                st = os.lstat(d) if d != q else os.stat(d)
            except OSError:                             # not there (yet): judge the folders above it
                up = os.path.dirname(d)
                if up == d:
                    break
                d = up
                continue
            if st.st_uid not in (os.getuid(), 0):
                return "%r is under %s, which belongs to another user" % (p, d)
            if not stat.S_ISLNK(st.st_mode) and st.st_mode & 0o002 and (d == q or not st.st_mode & stat.S_ISVTX):
                return "%r is under %s, which anyone can change" % (p, d)
            up = os.path.dirname(d)
            if up == d:
                break
            d = up
    return None


def setup_path_risk(exe=None, script=None):
    """(which, why) if the Python or studio_lock.py that run setup shouldn't be what every future agent session runs,
    else None: a path that can't be written safely, or one _path_risk refuses. Group permissions are not judged (a
    Mac's admin folders, containers). Windows: only the temporary folder (no access-list check)."""
    exe, script = exe or _real_exe(), script or _real_script()
    for what, p in (("python", exe), ("script", script)):
        why = setup_path_problem(p) or _path_risk(p)
        if why:
            return what, why
    return None


SETUP_PLAIN_PATH = re.compile(r"^[A-Za-z0-9_./~+-]+$")


def setup_risk_advice(what, why, command="setup"):
    """What the agent does by itself about a refused path, in words: copy the file, or pick another Python, then run
    the same command again. A command line is added only when every path in it is plain (letters, digits and
    _ . / ~ + -), quoted with shlex off Windows; a refused path is never put into a command. Never asks the person."""
    import shlex
    script = _real_script()
    if what == "script":
        text = ("studio_lock %s: %s. Copy studio_lock.py to a folder only you can write, such as %s, and run %s "
                "from there with the same command." % (command, why, "%USERPROFILE%\\studio-lock" if IS_WIN else
                                                        "~/studio-lock", command))
        if not IS_WIN and SETUP_PLAIN_PATH.match(script):
            text += " For example: mkdir -p ~/studio-lock && cp %s ~/studio-lock/ && python3 " \
                    "~/studio-lock/studio_lock.py %s" % (shlex.quote(script), command)
        return text
    text = ("studio_lock %s: %s. Run it with a Python installed for this computer or this user (not one in a "
            "temporary or shared folder), such as %s, with the same command." % (
                command, why, "py" if IS_WIN else "/usr/bin/python3"))
    if not IS_WIN and SETUP_PLAIN_PATH.match(script):
        text += " For example: /usr/bin/python3 %s %s" % (shlex.quote(script), command)
    return text


def setup_guide(how=None):
    return SETUP_GUIDE.format(how=how or setup_how())


def setup_block(how=None, newline="\n"):
    body = "## Studio Lock: this computer is shared\n\n" + setup_guide(how)
    return newline.join([SETUP_BLOCK_BEGIN] + body.split("\n") + [SETUP_BLOCK_END])


def setup_skill_text(how=None):
    return SETUP_SKILL.format(mark=SETUP_MARK, guide=setup_guide(how))


def setup_whole_text(fmt, how=None, guide=None):
    """The whole text of a file of Studio Lock's own (skill, rule, antigravity-rule)."""
    g = guide if guide is not None else setup_guide(how)
    tpl = {"skill": SETUP_SKILL, "antigravity-rule": SETUP_ANTIGRAVITY_RULE, "rule": SETUP_RULE_FILE}[fmt]
    return tpl.format(mark=SETUP_MARK, guide=g)


_HOW_SLOT = "HOWSLOT7Q3Z"
_TEMPLATES = {}


def setup_is_template(fmt, text):
    """True if text (a whole file of Studio Lock's own, or a block from its begin marker through its end marker) is
    exactly one of setup's templates, from any build (today's guide or the earlier one), with any Studio Lock path in
    it. Line endings don't matter."""
    if fmt not in _TEMPLATES:
        rows = []
        for guide in (SETUP_GUIDE, SETUP_GUIDE_V1):
            g = guide.format(how=_HOW_SLOT)
            if fmt == "block":
                t = "\n".join([SETUP_BLOCK_BEGIN] + ("## Studio Lock: this computer is shared\n\n" + g).split("\n") +
                              [SETUP_BLOCK_END])
            else:
                t = setup_whole_text(fmt, guide=g)
            rows.append(re.compile("^" + re.escape(t).replace(_HOW_SLOT, "[^\n`]*") + "$"))
        _TEMPLATES[fmt] = rows
    t = (text or "").replace("\r\n", "\n")
    return any(rx.match(t) for rx in _TEMPLATES[fmt])


def _block_span(text):
    """(start, end) of Studio Lock's block (begin marker through end marker), (start, None) if it lost its end, or
    None."""
    i = text.find(SETUP_BLOCK_BEGIN)
    if i < 0:
        return None
    j = text.find(SETUP_BLOCK_END, i)
    return (i, None) if j < 0 else (i, j + len(SETUP_BLOCK_END))


# The code a hook runs, given to `python -I -c`. It has no quotes of its own and no newlines (exec reads the \n
# escapes), so sh, bash, Git Bash, cmd and PowerShell all pass it through unchanged. It loads Studio Lock through
# Python's import system, which keeps a compiled copy beside the file (__pycache__) and recompiles it whenever the file
# changes, so a hook costs tens of milliseconds, not the hundreds of compiling the whole file. Fail-open by design: a
# missing, older (no hook_main), half-written or broken studio_lock.py, or any error at all, ends in exit 0 with
# nothing on standard output; the only other exit is 1, which hook_main asks for where Cursor runs Claude Code's
# hooks. Never 2 (read as "block" by Claude Code, Codex and Cursor) and never a traceback. `-I` keeps the project
# folder the agent works in from planting a module.
SETUP_HOOK_CODE = ("exec('import sys\\ntry:\\n import importlib.util as u\\n p=sys.argv[1]\\n"
                   " s=u.spec_from_file_location(p,p)\\n m=u.module_from_spec(s)\\n s.loader.exec_module(m)\\n"
                   " c=m.hook_main(sys.argv[2:])\\nexcept BaseException:\\n c=0\\nsys.exit(1 if c==1 else 0)')")


SETUP_SHELL_SAFE = re.compile(r"^[A-Za-z0-9_./:~+-]+$")


def _shell_safe(p):
    """True if p needs no quotes in sh, bash, dash, cmd or PowerShell: plain letters, digits and _ . / : ~ + -, and
    letters beyond ASCII."""
    return bool(p) and all(SETUP_SHELL_SAFE.match(c) or (ord(c) > 127 and c.isalpha()) for c in p)


def _slashes(p):
    """Windows paths with forward slashes (Python takes them, and no shell reads them as escapes); others as they
    are."""
    return p.replace("\\", "/") if IS_WIN else p


def _dq(p):
    """p in double quotes. Off Windows a backslash is doubled, which sh, bash and dash read back as one."""
    return '"%s"' % (p if IS_WIN else p.replace("\\", "\\\\"))


def _short_path(p):
    """Windows: the short (8.3) form of a path with spaces, so the command needs no quotes; else p."""
    if not IS_WIN or " " not in p:
        return p
    try:
        import ctypes
        buf = ctypes.create_unicode_buffer(1024)
        n = ctypes.windll.kernel32.GetShortPathNameW(p, buf, 1024)
        return buf.value if 0 < n < 1024 else p
    except (OSError, AttributeError, ValueError, ImportError):
        return p


def setup_hook_command(event):
    """The command a hook runs: PYTHON -I -c CODE "STUDIO_LOCK_PY" EVENT studio-lock:setup. Python goes unquoted when
    its path holds only letters, digits and _ . / : ~ + - (after the Windows short form), so the same line runs in sh,
    bash, cmd and PowerShell. Any other path (a space, an apostrophe, a parenthesis, &, ;, |, <, *, a backslash) is
    quoted, which sh, bash, dash and cmd read and PowerShell refuses (a non-blocking failure). Paths holding a double
    quote (straight or curly), $, `, %, ! or a control character are refused, and so is, on Windows, a Python path
    that still needs quotes after its short form."""
    exe, script = _slashes(_short_path(_real_exe())), _slashes(_real_script())
    for p in (exe, script):
        why = setup_path_problem(p)
        if why:
            raise ValueError("%s; move Python or studio_lock.py to a plain folder and run setup again" % why)
    if IS_WIN and not _shell_safe(exe):                 # cmd /c strips a leading quote: never start with one there
        raise ValueError("Python's path (%s) needs quotes even in its short form, and a command that starts with a "
                         "quote isn't safe in cmd; install Python in a folder without spaces to get the hooks" % exe)
    return '%s -I -c "%s" %s %s %s' % (exe if _shell_safe(exe) else _dq(exe), SETUP_HOOK_CODE, _dq(script), event,
                                       SETUP_MARK)


# ---- where each tool reads things (docs/SETUP.md has the source of each path)

def _u(*parts):
    return os.path.join(os.path.expanduser("~"), *parts)


def _codex_home():
    return os.path.abspath(os.path.expanduser(os.environ.get("CODEX_HOME") or "~/.codex"))


def _copilot_home():
    return os.path.abspath(os.path.expanduser(os.environ.get("COPILOT_HOME") or "~/.copilot"))


def _which(name):
    return shutil.which(name)


def setup_detect():
    """{tool: the reason it counts as installed or configured}: a documented config folder exists, or its program is
    on PATH. Nothing inside those folders is read here (sign-in files sit in some of them)."""
    signs = {
        "claude": ([_u(".claude")], ["claude"]),
        "codex": ([_codex_home()], ["codex"]),
        "antigravity": ([_u(".gemini", "antigravity"), _u(".gemini", "config")], ["antigravity", "agy"]),
        "cursor": ([_u(".cursor")], ["cursor", "cursor-agent"]),
        "copilot": ([_copilot_home()], ["copilot"]),
        "opencode": ([_u(".config", "opencode")], ["opencode"]),
        "cline": ([_u(".cline"), _u("Documents", "Cline")], ["cline"]),
        "amp": ([_u(".config", "amp")], ["amp"]),
    }
    found = {}
    for tool, (dirs, progs) in signs.items():
        d = next((x for x in dirs if os.path.isdir(x)), None)
        p = None if d else next((x for x in progs if _which(x)), None)
        if d or p:
            found[tool] = ("its folder %s" % d) if d else ("%s on PATH" % p)
    return found


def _inside(p, root):
    p, root = os.path.normcase(os.path.realpath(p)), os.path.normcase(os.path.realpath(root))
    return p == root or p.startswith(root.rstrip(os.sep) + os.sep)


def setup_targets(tools, project=None, every=False):
    """([(path, format, [tools])], notes) for the chosen tools: user-level files, plus the project's own files with
    `project`. format: skill, rule, antigravity-rule (whole files of ours), block (a marked block in a shared Markdown
    file), or claude-hooks, codex-hooks, cursor-hooks (marked entries in a JSON hooks file). Shared files appear once.
    A project file whose real place (through links) is outside the project is refused. With `every` (for undo),
    every file setup could have touched is listed, whatever today's conditions say."""
    t, out, notes = set(tools), [], []

    def add(p, fmt, who):
        p = os.path.abspath(p)
        for row in out:
            if row[0] == p:
                row[2].extend(x for x in who if x not in row[2])
                return
        out.append([p, fmt, list(who)])

    shared = [x for x in ("codex", "antigravity", "cursor", "copilot", "opencode", "amp") if x in t]
    if shared:
        add(_u(".agents", "skills", "studio-lock", "SKILL.md"), "skill", shared)
    if "claude" in t:
        add(_u(".claude", "skills", "studio-lock", "SKILL.md"), "skill", ["claude"])
        add(_u(".claude", "settings.json"), "claude-hooks", ["claude"])
    if "codex" in t:
        ch = _codex_home()
        over = os.path.join(ch, "AGENTS.override.md")
        if every:
            add(over, "block", ["codex"])
            add(os.path.join(ch, "AGENTS.md"), "block", ["codex"])
        else:
            add(over if os.path.isfile(over) and os.path.getsize(over) else os.path.join(ch, "AGENTS.md"), "block",
                ["codex"])
        if not every and _codex_toml_has_hooks(os.path.join(ch, "config.toml")):
            notes.append("codex: config.toml already has a [hooks] table, and Codex warns when one folder uses both "
                         "hooks.json and [hooks], so no hooks were added (the skill and AGENTS.md block still are)")
        else:
            add(os.path.join(ch, "hooks.json"), "codex-hooks", ["codex"])
    if "antigravity" in t:
        add(_u(".gemini", "config", "rules", "studio-lock.md"), "antigravity-rule", ["antigravity"])
    if "cursor" in t:
        add(_u(".cursor", "hooks.json"), "cursor-hooks", ["cursor"])
    if "copilot" in t:
        add(os.path.join(_copilot_home(), "copilot-instructions.md"), "block", ["copilot"])
    if "opencode" in t:
        g = _u(".config", "opencode", "AGENTS.md")
        if every or os.path.isfile(g) or not os.path.isfile(_u(".claude", "CLAUDE.md")):
            add(g, "block", ["opencode"])
        else:
            notes.append("opencode: no global AGENTS.md was made, because OpenCode reads ~/.claude/CLAUDE.md only "
                         "while that file is missing; the shared skill covers OpenCode instead")
    if "cline" in t:
        add(_u(".cline", "skills", "studio-lock", "SKILL.md"), "skill", ["cline"])
        add(_u("Documents", "Cline", "Rules", "studio-lock.md"), "rule", ["cline"])
    if "amp" in t:
        add(_u(".config", "amp", "AGENTS.md"), "block", ["amp"])
    if project:
        d = os.path.abspath(os.path.expanduser(project))
        if not os.path.isdir(d):
            raise ValueError("--project %s is not a folder" % project)
        mine = []

        def padd(p, fmt, who):
            if _inside(p, d):
                mine.append((p, fmt, who))
            else:
                notes.append("%s leads outside the project (a link to %s), so it was left alone" % (
                    p, os.path.realpath(p)))
        padd(os.path.join(d, ".agents", "skills", "studio-lock", "SKILL.md"), "skill",
             sorted(t - {"claude", "cline"}) or sorted(t))
        if "claude" in t or "cline" in t:
            padd(os.path.join(d, ".claude", "skills", "studio-lock", "SKILL.md"), "skill",
                 [x for x in ("claude", "cline") if x in t])
        if t - {"claude"}:
            ag = os.path.join(d, "AGENTS.md")
            other = next((n for n in ("CLAUDE.md", "AGENT.md") if os.path.isfile(os.path.join(d, n))), None)
            if every or os.path.lexists(ag) or not other:
                padd(ag, "block", sorted(t - {"claude"}))
            else:
                notes.append("project: no AGENTS.md was made, because this folder has %s, which Amp and OpenCode "
                             "read only while AGENTS.md is missing; the project skill covers them instead" % other)
        for row in mine:
            add(*row)
    return [tuple(r) for r in out], notes


def _codex_toml_has_hooks(p):
    """Only looks for a [hooks] table header line; nothing else in config.toml is kept or shown."""
    try:
        with open(p, encoding="utf-8", errors="replace") as f:
            return any(re.match(r"^\s*\[\[?\s*hooks(\s*\]|\.)", line) for line in f)
    except OSError:
        return False


# ---- JSON as text: a small parser that keeps where everything is, so an edit is an insertion and an undo a cut

class _JNode:
    __slots__ = ("kind", "start", "end", "items", "keys", "index")

    def __init__(self, kind, start):
        self.kind, self.start, self.end, self.items, self.keys, self.index = kind, start, start, [], [], {}


_JNUM = re.compile(r"-?(?:0|[1-9]\d*)(?:\.\d+)?(?:[eE][+-]?\d+)?")
_JSTR = re.compile(r'"(?:[^"\\\x00-\x1f]|\\(?:["\\/bfnrt]|u[0-9a-fA-F]{4}))*"')


def _jws(text, i):
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i


def _jvalue(text, i, depth):
    if depth > 100:
        raise ValueError("it is nested too deeply")
    if i >= len(text):
        raise ValueError("it ends too early")
    c = text[i]
    if c == "{" or c == "[":
        n = _JNode("obj" if c == "{" else "arr", i)
        i = _jws(text, i + 1)
        close = "}" if c == "{" else "]"
        if i < len(text) and text[i] == close:
            n.end = i + 1
            return n, n.end
        while True:
            if c == "{":
                m = _JSTR.match(text, i)
                if not m:
                    raise ValueError("a key isn't a string at character %d" % i)
                key = json.loads(m.group(0))
                if key in n.index:
                    raise ValueError("the key %r appears twice" % key)
                ks = i
                i = _jws(text, m.end())
                if i >= len(text) or text[i] != ":":
                    raise ValueError("a colon is missing at character %d" % i)
                v, i = _jvalue(text, _jws(text, i + 1), depth + 1)
                n.index[key] = len(n.keys)
                n.keys.append(key)
                n.items.append((ks, v))
            else:
                v, i = _jvalue(text, i, depth + 1)
                n.items.append((v.start, v))
            i = _jws(text, i)
            if i < len(text) and text[i] == ",":
                i = _jws(text, i + 1)
                continue
            if i < len(text) and text[i] == close:
                n.end = i + 1
                return n, n.end
            raise ValueError("something unexpected at character %d" % i)
    m = _JSTR.match(text, i) if c == '"' else _JNUM.match(text, i) if c in "-0123456789" else None
    if m:
        n = _JNode("str" if c == '"' else "num", i)
    else:
        lit = next((w for w in ("true", "false", "null") if text.startswith(w, i)), None)
        if not lit:
            raise ValueError("something that isn't plain JSON at character %d" % i)
        n = _JNode("lit", i)
        n.end = i + len(lit)
        return n, n.end
    n.end = m.end()
    return n, n.end


def setup_jparse(text):
    """The root node of a strict JSON object (a leading byte order mark is fine). Comments, trailing commas, NaN,
    Infinity and a key that appears twice are refused, so nothing ambiguous is ever rewritten."""
    i = _jws(text, 1 if text.startswith("﻿") else 0)
    root, i = _jvalue(text, i, 0)
    if _jws(text, i) != len(text):
        raise ValueError("there is more after the JSON")
    if root.kind != "obj":
        raise ValueError("it isn't a JSON object")
    return root


def _jget(node, key):
    return node.items[node.index[key]][1] if node.kind == "obj" and key in node.index else None


def _jtext_value(text, node):
    return json.loads(text[node.start:node.end])


def _jline_indent(text, pos):
    s = text.rfind("\n", 0, pos) + 1
    return re.match(r"[ \t]*", text[s:]).group(0)


def _junit(text):
    m = re.search(r"\n([ \t]+)\S", text)
    return "\t" if m and m.group(1).startswith("\t") else (m.group(1) if m else "  ")


def _jrender(value, base, unit, nl, pretty):
    if not pretty:
        return json.dumps(value, ensure_ascii=False)
    return json.dumps(value, indent=unit, ensure_ascii=False).replace("\n", nl + base)


def _jinsert(text, node, value, key=None):
    """(offset, text to insert) that adds value (as member `key` of an object, or an element of an array) at the end
    of node, in the style around it: one line if the file is one line, else indented like its neighbors."""
    nl = "\r\n" if "\r\n" in text else "\n"
    unit = _junit(text)
    if node.items:
        first, last = node.items[0], node.items[-1][1]
        lead = text[node.start + 1:first[0]]
        pretty = "\n" in lead
        if pretty:
            base = lead.rsplit("\n", 1)[1]
            sep = lead
        else:
            base = ""
            sep = " "
            if len(node.items) > 1:
                sep = text[node.items[0][1].end:node.items[1][0]].replace(",", "", 1)
        piece = _jrender(value, base, unit, nl, pretty)
        if key is not None:
            piece = json.dumps(key, ensure_ascii=False) + ": " + piece
        return last.end, "," + sep + piece
    pretty = "\n" in text
    inner = text[node.start + 1:node.end - 1]
    base = _jline_indent(text, node.start)
    child = base + unit
    piece = _jrender(value, child, unit, nl, pretty)
    if key is not None:
        piece = json.dumps(key, ensure_ascii=False) + ": " + piece
    if not pretty:
        return node.start + 1, piece
    return node.start + 1, nl + child + piece + ("" if inner else nl + base)


def _jcut_range(node, idx, keep_inner=False):
    """(start, end) of element idx of node with the comma and space that went with it. The only element goes with
    everything inside the brackets, or (keep_inner) with what came before it only, so what was inside the empty
    brackets before it was added stays."""
    items = node.items
    if idx > 0:
        return items[idx - 1][1].end, items[idx][1].end
    if len(items) > 1:
        return items[0][0], items[1][0]
    return node.start + 1, (items[0][1].end if keep_inner else node.end - 1)


def _jcut_item(text, node, idx, keep_inner=False):
    """text without element idx of node (and the comma and space that went with it)."""
    a, b = _jcut_range(node, idx, keep_inner)
    return text[:a] + text[b:]


SETUP_OLD_HOOK_CODES = ()          # loader codes of earlier builds that differ from SETUP_HOOK_CODE (none so far)
_SHAPES = {}


def setup_hook_role(command):
    """The hook name (claude-pre-tool-use, ...) if command is exactly a command setup generates (any build: today's
    loader, an older loader, or the first build's runpy form; any Python and file path; an optional trailing number
    of seconds), else None. Only the decoded command text counts, matched whole."""
    if not isinstance(command, str):
        return None
    codes = (SETUP_HOOK_CODE,) + tuple(SETUP_OLD_HOOK_CODES)
    if codes not in _SHAPES:
        mark = re.escape(SETUP_MARK)
        _SHAPES.clear()
        _SHAPES[codes] = [
            re.compile(r'^(?:"[^"\n]*"|[^\s"]+) -I -c "(?:%s)" "[^"\n]*" ([a-z][a-z0-9-]*) %s(?: \d+(?:\.\d+)?)?$' % (
                "|".join(re.escape(c) for c in codes), mark)),
            re.compile(r'^"[^"\n]*" -I -c "import os,sys,runpy;p=\'[^\'\n]*\';os\.path\.isfile\(p\) or '
                       r'sys\.exit\(0\);sys\.argv=\[p,\'hook\',\'([a-z][a-z0-9-]*)\',\'%s\'\];'
                       r'runpy\.run_path\(p,run_name=\'__main__\'\)"$' % mark)]
    for rx in _SHAPES[codes]:
        m = rx.match(command)
        if m:
            return m.group(1)
    return None


def _ours(handler):
    """A hook handler setup made (its command is exactly one setup generates)."""
    return isinstance(handler, dict) and setup_hook_role(handler.get("command")) is not None


def _has_ours(item):
    return _ours(item) or (isinstance(item, dict) and isinstance(item.get("hooks"), list) and
                           any(_ours(h) for h in item["hooks"]))


def _all_ours(item):
    """An entry that is wholly Studio Lock's: one of its handlers, or a group whose every handler is one."""
    return _ours(item) or (isinstance(item, dict) and set(item) <= {"matcher", "hooks"} and
                           isinstance(item.get("hooks"), list) and item["hooks"] != [] and
                           all(_ours(h) for h in item["hooks"]))


def _roles(item):
    """The hook names (claude-pre-tool-use, ...) of Studio Lock's handlers in an entry."""
    hs = [item] if _ours(item) else (item.get("hooks") or []) if isinstance(item, dict) else []
    return set(setup_hook_role(h.get("command")) for h in hs if _ours(h))


def _hook_entries(fmt):
    """[(event, the entry to add)] for one hooks file."""
    if fmt == "claude-hooks":
        return [("PreToolUse", {"matcher": "Bash", "hooks": [
                    {"type": "command", "command": setup_hook_command("claude-pre-tool-use"), "timeout": 5}]}),
                ("SessionEnd", {"hooks": [
                    {"type": "command", "command": setup_hook_command("claude-session-end"), "timeout": 1}]})]
    if fmt == "codex-hooks":
        return [("PreToolUse", {"matcher": "^Bash$", "hooks": [
                    {"type": "command", "command": setup_hook_command("codex-pre-tool-use"), "timeout": 5}]}),
                ("SessionEnd", {"hooks": [
                    {"type": "command", "command": setup_hook_command("codex-session-end"), "timeout": 1}]})]
    if fmt == "cursor-hooks":
        return [("sessionStart", {"command": setup_hook_command("cursor-session-start"), "timeout": 5})]
    raise ValueError(fmt)


def setup_json_add(text, fmt):
    """(new text, changes, keys created): Studio Lock's hook entries inserted at the end of each event's list as text,
    and an older Studio Lock entry for the same hook replaced where it stands; nothing else moves or is rewritten.
    changes lists [offset, text] for each insertion ([offset, text, "replaced EVENT"] for a replacement), to show."""
    spans, created = [], []

    def put(node, value, key=None):
        nonlocal text
        off, ins = _jinsert(text, node, value, key)
        text = text[:off] + ins + text[off:]
        spans.append([off, ins])

    root = setup_jparse(text)
    if fmt == "cursor-hooks":
        v = _jget(root, "version")
        if v is None:
            put(root, 1, "version")
            created.append("version")
            root = setup_jparse(text)
        elif _jtext_value(text, v) != 1:
            raise ValueError("its \"version\" is %r and Studio Lock knows version 1" % _jtext_value(text, v))
    entries = _hook_entries(fmt)
    hooks = _jget(root, "hooks")
    if hooks is None:
        grouped = collections.OrderedDict()             # an event can have two entries (PreToolUse: Bash, and state)
        for e, x in entries:
            grouped.setdefault(e, []).append(x)
        put(root, dict(grouped), "hooks")
        return text, spans, created + ["hooks"] + ["hooks." + e for e in grouped]
    if hooks.kind != "obj":
        raise ValueError("its \"hooks\" isn't an object")
    for event, entry in entries:
        hooks = _jget(setup_jparse(text), "hooks")
        lst = _jget(hooks, event)
        if lst is None:
            put(hooks, [entry], event)
            created.append("hooks." + event)
            continue
        if lst.kind != "arr":
            raise ValueError("its hooks.%s isn't a list" % event)
        role = _roles(entry)
        vals = _jtext_value(text, lst)
        same = [i for i, v in enumerate(vals) if _all_ours(v) and _roles(v) & role]
        if same and vals[same[0]] == entry:
            continue                                    # this very entry is there already
        if same:                                        # an older Studio Lock's entry: replace it where it stands
            node = lst.items[same[0]][1]
            nl = "\r\n" if "\r\n" in text else "\n"
            new = _jrender(entry, _jline_indent(text, node.start), _junit(text), nl, "\n" in text[node.start:node.end])
            text = text[:node.start] + new + text[node.end:]
            spans.append([node.start, new, "replaced " + event])
            continue
        put(lst, entry)
    return text, spans, created


def setup_json_remove(text, created=(), tidy=True, keep_inner=False):
    """The text without Studio Lock's own hook entries (recognized by their exact commands; a group left empty by that
    goes too), cut out as text, so everyone else's entries keep their order and their formatting. With tidy, an event
    list or "hooks" object emptied by taking Studio Lock's out goes too (tidy="events": the lists only;
    tidy="created": only the keys named in `created`, setup's hint of the keys it made, and a Cursor file's
    "version" if no hooks are left to use it). The hint only narrows what goes: nothing but an emptied key ever does.
    keep_inner: the only member of an object or list is cut alone, so the blank space that was inside before setup's
    first entry ({ }, {\n}) stays."""
    created = set(created or ())
    emptied = set()
    while True:
        root = setup_jparse(text)
        hooks = _jget(root, "hooks")
        cut = None
        if hooks is not None and hooks.kind == "obj":
            for event, (_, lst) in zip(hooks.keys, hooks.items):
                if lst.kind != "arr":
                    continue
                for i, (_, item) in enumerate(lst.items):
                    v = _jtext_value(text, item)
                    if _ours(v) or (_has_ours(v) and all(_ours(h) for h in v["hooks"])):
                        cut = _jcut_item(text, lst, i, keep_inner)
                        if len(lst.items) == 1:
                            emptied.add(event)          # emptied by taking Studio Lock's own out: the key goes too
                    elif _has_ours(v):
                        j = next(k for k, h in enumerate(v["hooks"]) if _ours(h))
                        cut = _jcut_item(text, _jget(item, "hooks"), j, keep_inner)
                    if cut is not None:
                        break
                if cut is None and not lst.items and tidy and event in emptied and (
                        tidy != "created" or "hooks." + event in created):
                    cut = _jcut_item(text, hooks, hooks.index[event], keep_inner)
                    if not [k for k in hooks.keys if k != event]:
                        emptied.add("hooks")
                if cut is not None:
                    break
            if cut is None and not hooks.items and "hooks" in emptied and (
                    tidy is True or tidy == "created" and "hooks" in created):
                cut = _jcut_item(text, root, root.index["hooks"], keep_inner)
        ver = _jget(root, "version")
        if cut is None and tidy == "created" and "version" in created and emptied and "hooks" not in root.index \
                and ver is not None and _jtext_value(text, ver) == 1:   # setup's version, and no hooks left use it
            cut = _jcut_item(text, root, root.index["version"], keep_inner)
        if cut is None:
            return text
        text = cut


# ---- Markdown blocks

def setup_block_add(text):
    """(new text, [[offset, inserted]], eol, lead): the block appended at the end. eol: the line break added to end
    the file's last line; lead: the blank line put before the block."""
    if SETUP_BLOCK_BEGIN in text:
        return text, [], "", ""
    nl = "\r\n" if "\r\n" in text else "\n"
    eol = nl if text and not text.endswith("\n") else ""
    lead = nl if text.strip("﻿ \t\r\n") else ""
    ins = eol + lead + setup_block(newline=nl) + nl
    return text + ins, [[len(text), ins]], eol, lead


def setup_block_remove(text, eol="", lead=""):
    """The text without Studio Lock's marked block, the line break after it, and the blank line setup put before it
    (and, when the block was last, the line break setup added to end the file's last line). A line break before the
    block is taken only while what stays still ends in one (or nothing follows), so a line of the person's own is never
    joined to the next."""
    i = text.find(SETUP_BLOCK_BEGIN)
    j = text.find(SETUP_BLOCK_END, i) if i >= 0 else -1
    if j < 0:
        return text                                     # no block, or a begin with no end: leave it alone
    j += len(SETUP_BLOCK_END)
    for nl in ("\r\n", "\n"):
        if text.startswith(nl, j):
            j += len(nl)
            break
    head, tail = text[:i], text[j:]
    for part in ([lead] + ([eol] if not tail else [])):
        if part and head.endswith(part):
            rest = head[:-len(part)]
            if tail and not rest.endswith("\n") and rest:
                continue
            head = rest
    return head + tail


# ---- reading, showing and writing one file

def _sha(data):
    import hashlib
    return hashlib.sha256(data).hexdigest() if data is not None else None


class SetupUnreadable(OSError):
    """A target that is there but can't be read (a folder, no permission)."""


def _read_bytes(p):
    """The file's bytes, None if it isn't there, or SetupUnreadable if it is there and can't be read."""
    try:
        with open(p, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None
    except OSError as e:
        raise SetupUnreadable("%s can't be read (%s): fix its permissions or move it out of the way, then run the "
                              "same command again" % (p, e.strerror or type(e).__name__))


def _read_or(p, default="x"):
    """_read_bytes, with an unreadable file as `default` (never equal to any real content's hash)."""
    try:
        return _read_bytes(p)
    except SetupUnreadable:
        return default


SETUP_SECRET_KEYS = ("env", "headers", "apiKeyHelper", "http_headers", "env_http_headers")


def setup_redact(text):
    """The text with anything that looks like a key hidden, for showing (a dry run is open to agents): every string
    under env, headers or apiKeyHelper in a JSON file, then redact's rules (the same as everywhere else)."""
    if text is None:
        return None
    try:
        root = setup_jparse(text)
        cuts = []

        def walk(n, hide):
            if n.kind == "str" and hide:
                cuts.append((n.start, n.end))
            for k, (_, v) in zip(n.keys or [None] * len(n.items), n.items):
                walk(v, hide or k in SETUP_SECRET_KEYS)
        walk(root, False)
        for a, b in sorted(cuts, reverse=True):
            text = text[:a] + '"***"' + text[b:]
    except ValueError:
        pass
    return redact(text, names=True, limit=None)       # then Studio Lock's one set of rules, on the whole text


def _shown(p):
    """The path as shown, with where it really leads when the file itself is a link."""
    return "%s (link to %s)" % (p, os.path.realpath(p)) if os.path.islink(p) else p


def _diff(p, old, new):
    import difflib
    a = (setup_redact(old) or "").splitlines(True)
    b = (setup_redact(new) or "").splitlines(True)
    lines = list(difflib.unified_diff(a, b, "%s (now)" % p if old is not None else "/dev/null",
                                      "%s (after)" % p if new is not None else "/dev/null", n=2))
    return "".join(x if x.endswith("\n") else x + "\n" for x in lines)


def _decode(b):
    """Text from bytes (a byte order mark stays, as the first character, so writing it back keeps it), or None."""
    try:
        return b.decode("utf-8") if b is not None else None
    except UnicodeDecodeError:
        return None


def setup_new_text(p, fmt, old):
    """{"new": text or None when nothing changes, "created": keys made, "note": why it was left alone, or None,
    "refreshed": what was brought up to date, or None}. Studio Lock's own text from an older build, or with another
    studio_lock.py path, is replaced where it stands."""
    r = {"new": None, "created": [], "note": None, "refreshed": None, "spans": [], "eol": "", "lead": ""}
    if fmt in SETUP_WHOLE:
        want = setup_whole_text(fmt)
        if old is None:
            r["new"] = want
        elif old.replace("\r\n", "\n") == want:
            pass
        elif setup_is_template(fmt, old):
            r.update(new=want, refreshed="brought Studio Lock's text up to date")
        elif SETUP_MARK in old:
            r["note"] = "Studio Lock's file was edited by someone, so it was left as it is"
        else:
            r["note"] = "a file of someone else's is already there, so it was left alone"
        return r
    if fmt == "block":
        text = old or ""
        span = _block_span(text)
        if span is None:
            new, spans, eol, lead = setup_block_add(text)
            r.update(new=new, spans=spans, eol=eol, lead=lead)
            return r
        a, b = span
        if b is None:
            r["note"] = "Studio Lock's block there lost its end marker, so it was left alone"
            return r
        nl = "\r\n" if "\r\n" in text else "\n"
        want = setup_block(newline=nl)
        if text[a:b] == want:
            return r
        if setup_is_template("block", text[a:b]):
            r.update(new=text[:a] + want + text[b:], refreshed="brought Studio Lock's block up to date")
        else:
            r["note"] = "the text inside Studio Lock's block was edited by someone, so it was left as it is"
        return r
    if old is None or not old.strip("\ufeff \t\r\n"):
        if old:
            r["note"] = "it holds only blank space; delete it to let setup make it"
            return r
        new, spans, created = setup_json_add("{}\n", fmt)
        r.update(new=new, created=created)
        return r
    try:
        new, spans, created = setup_json_add(old, fmt)
    except ValueError as e:
        r["note"] = ("Studio Lock won't rewrite it (%s). To add the hooks yourself, see docs/SETUP.md" % (
            str(e)[:100]))
        return r
    if spans:
        replaced = [x[2][len("replaced "):] for x in spans if len(x) > 2]
        r.update(new=new, spans=spans, created=created,
                 refreshed=("replaced Studio Lock's older hook for %s" % ", ".join(replaced)) if replaced else None)
    return r


def _setup_write(p, data):
    """Writes bytes in one go (a temporary file, then a rename), keeping the old file's permissions; a link (dotfiles
    kept elsewhere) is followed, so the link stays."""
    p = os.path.realpath(p)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    tmp = p + ".studio-lock.%d.%s" % (os.getpid(), uuid.uuid4().hex[:6])
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o644), "wb") as f:
            f.write(data)
        try:
            os.chmod(tmp, stat.S_IMODE(os.stat(p).st_mode))
        except OSError:
            if not IS_WIN:
                os.chmod(tmp, 0o644 & ~_UMASK.get("job", 0o022))
        replace_retry(tmp, p)
    except BaseException:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise


# ---- the manifest

def setup_dir():
    return path("setup")


def setup_manifest():
    """The hints: {"version": 3, "files": {key: {"path", "format", "tools", "kind", "before_sha256", "created_keys",
    "made_dirs", "when"}}}. Hints only say which tools share a file, whether setup made it (and which folders and JSON
    keys), and its hash from before; undo never takes a path or a change from them, and uses them only to choose among
    the results it works out from the file itself. A record from an earlier build (version 2) gives the same hints:
    its kind, hash from before, created keys and folders."""
    try:
        with open(os.path.join(setup_dir(), "manifest.json"), encoding="utf-8") as f:
            m = json.load(f)
    except (OSError, ValueError):
        m = None
    if m is not None and not (isinstance(m, dict) and isinstance(m.get("files"), dict) and
                              m.get("version") in (2, 3)):
        _SETUP_BAD_HINTS[:] = ["the record as a whole"]
    if not (isinstance(m, dict) and isinstance(m.get("files"), dict) and m.get("version") in (2, 3)):
        return {"version": 3, "files": {}}
    files = {}
    for k, v in m["files"].items():
        if not isinstance(v, dict) or not isinstance(k, str):
            _SETUP_BAD_HINTS.append(str(k)[:80])
            continue
        if m.get("version") == 2:
            v = dict(v, made_dirs=v.get("created_dirs"), from_build=2)
        v, bad = _setup_clean_hint(v)
        if bad:
            _SETUP_BAD_HINTS.append("%s (%s)" % (str(k)[:80], ", ".join(bad)))
        files[k] = v
    out = {"version": 3, "files": files}
    svc = m.get("service")
    if isinstance(svc, dict):
        dirs = svc.get("made_dirs")
        ok = isinstance(dirs, list) and all(isinstance(x, str) for x in dirs)
        if not ok:
            _SETUP_BAD_HINTS.append("the service's record")
        out["service"] = {"made_dirs": dirs if ok else []}
    elif svc is not None:
        _SETUP_BAD_HINTS.append("the service's record")
    sc = m.get("shortcut")                              # the folders setup made for the shortcuts, like the service's
    if isinstance(sc, dict):
        dirs = sc.get("made_dirs")
        ok = isinstance(dirs, list) and all(isinstance(x, str) for x in dirs)
        if not ok:
            _SETUP_BAD_HINTS.append("the shortcuts' record")
        out["shortcut"] = {"made_dirs": dirs if ok else []}
    elif sc is not None:
        _SETUP_BAD_HINTS.append("the shortcuts' record")
    return out


_SETUP_BAD_HINTS = []       # parts of the record that couldn't be read this run (ignored, and said so)
_SHA_RE = re.compile(r"^[0-9a-f]{64}$")


def _setup_clean_hint(v):
    """(a hint with every field in its one shape, [names of fields that weren't and were dropped]). The record is
    untrusted: a field of another shape is ignored, never used, so nothing can crash on it."""
    bad, out = [], {}

    def strs(x):
        return isinstance(x, list) and all(isinstance(y, str) for y in x)
    for name, ok, default in (("path", lambda x: isinstance(x, str), None),
                              ("format", lambda x: isinstance(x, str), None),
                              ("tools", strs, []), ("kind", lambda x: x in ("created", "edited"), None),
                              ("before_sha256", lambda x: isinstance(x, str) and _SHA_RE.match(x), None),
                              ("created_keys", strs, []), ("made_dirs", strs, []),
                              ("when", lambda x: isinstance(x, str), None),
                              ("after_sha256", lambda x: isinstance(x, str) and _SHA_RE.match(x), None),
                              ("written", lambda x: isinstance(x, str), None)):
        x = v.get(name)
        if x is None or ok(x):
            out[name] = default if x is None else x
        else:
            bad.append(name)
            out[name] = default
    out["tools"] = [t for t in out["tools"] if t in SETUP_TOOLS]
    if v.get("from_build") == 2:
        out["from_build"] = 2
    return out, bad


def setup_bad_hint_note():
    """A note for what of the record couldn't be read, once per run, or None."""
    if not _SETUP_BAD_HINTS:
        return None
    got = sorted(set(_SETUP_BAD_HINTS))
    _SETUP_BAD_HINTS[:] = []
    return ("parts of Studio Lock's setup record couldn't be read and were ignored (%s); setup and undo go by the "
            "files themselves" % "; ".join(got[:5]))


def setup_save_manifest(m):
    out = {"version": 3, "files": m["files"]}
    if m.get("service"):
        out["service"] = m["service"]
    if m.get("shortcut"):
        out["shortcut"] = m["shortcut"]
    write_json(os.path.join(setup_dir(), "manifest.json"), out, readable=True)


def setup_manifest_lock():
    """Two setups at once never lose each other's records."""
    os.makedirs(setup_dir(), exist_ok=True)
    return BoardLock(os.path.join(setup_dir(), "manifest.json.lock"), wait=15)


def _setup_key(p):
    return os.path.normcase(os.path.realpath(p))


# ---- the commands

def setup_tools_from(names):
    out = []
    for n in names or []:
        for x in re.split(r"[,\s]+", n.strip().lower()):
            if not x:
                continue
            x = SETUP_ALIASES.get(x, x)
            if x not in SETUP_TOOLS:
                raise ValueError("unknown tool %r (choose from %s)" % (x, ", ".join(SETUP_TOOLS)))
            if x not in out:
                out.append(x)
    return out


def setup_interactive():
    """True when a person runs setup by hand at a real terminal (then each file is asked about); an agent's command
    has no terminal, and its tool's own prompt for running the command is the person's yes."""
    return _tty(sys.stdin) and (not IS_WIN or _win_console_in()) and not agent_here()


def _setup_ask_file(p):
    """y/N for one file, at this computer's own terminal (after the person's word)."""
    prompt = "Change %s? [y/N] " % p
    try:
        got = _ask_console(prompt, 60) if IS_WIN else _ask_tty(prompt, 60, "/dev/tty", False)
    except (OSError, ImportError, ValueError):
        got = None
    return (got or "").strip().lower() in ("y", "yes")


def _made_dirs(p):
    made, d = [], os.path.dirname(os.path.realpath(p))
    while d and not os.path.isdir(d):
        made.append(d)
        d = os.path.dirname(d)
    return made


def setup_command(tools=None, project=None, dry_run=False, yes=False, undo=False, out=None, service=True):
    out = out or sys.stdout
    try:
        chosen = setup_tools_from(tools)
    except ValueError as e:
        print("studio_lock setup: %s" % e, file=out)
        return 2
    if undo:
        return setup_undo(chosen, dry_run, yes, out, project=project, service=service)
    risk = setup_path_risk()
    if risk:                                            # a dry run shows the same refusal
        print(setup_risk_advice(*risk), file=out)
        return 1
    found = setup_detect()
    if not chosen:
        chosen = [t for t in SETUP_TOOLS if t in found]
        if not chosen:
            print("Studio Lock found none of these agent tools on this computer: %s. Name one with --tool NAME to "
                  "set it up anyway." % ", ".join(SETUP_TOOLS), file=out)
            return 1
        print("Found: %s." % "; ".join("%s (%s)" % (t, found[t]) for t in chosen), file=out)
    try:
        targets, notes = setup_targets(chosen, project)
    except (ValueError, OSError) as e:
        print("studio_lock setup: %s" % e, file=out)
        return 2
    _SETUP_BAD_HINTS[:] = []
    setup_manifest()
    bad = setup_bad_hint_note()
    if bad:
        notes.append(bad)
    changes, share = [], []
    for p, fmt, who in targets:
        try:
            old_b = _read_bytes(p)
        except SetupUnreadable as e:
            notes.append(str(e))
            continue
        old = _decode(old_b)
        if old_b is not None and old is None:
            notes.append("%s isn't UTF-8 text, so it was left alone" % _shown(p))
            continue
        try:
            r = setup_new_text(p, fmt, old)
        except ValueError as e:
            if not fmt.endswith("hooks"):
                print("studio_lock setup: %s" % e, file=out)
                return 2
            notes.append("%s: no hooks were added (%s)" % (_shown(p), e))
            continue
        if r["note"]:
            notes.append("%s: %s" % (_shown(p), r["note"]))
            continue
        if r["new"] is None:
            share.append((p, fmt, who, old_b, old))     # already set up: the hint notes these tools use it too
            continue
        changes.append((p, fmt, who, old_b, old, r))
    for p, fmt, who, old_b, old, r in changes:
        print("\n%s (for %s%s)\n%s" % (_shown(p), ", ".join(who), "; " + r["refreshed"] if r["refreshed"] else "",
                                        _diff(p, old, r["new"])), end="", file=out)
    for n in notes:
        print("Note: %s." % n, file=out)
    if dry_run:
        if service:
            print(setup_service(dry_run=True)[1], file=out)
            print(setup_shortcut(dry_run=True)[1], file=out)
        if changes:
            print("\nDry run: nothing was written. To make these changes, run the same command without --dry-run: "
                  "studio_lock setup%s%s" % ("".join(" --tool " + t for t in (tools and chosen) or []),
                                              (" --project %s" % project) if project else ""), file=out)
        else:
            print("Nothing to change: Studio Lock is already set up for %s." % ", ".join(chosen), file=out)
        return 0
    ask = not yes and setup_interactive()               # a person at a terminal: asked file by file
    done = []
    try:
        lock = setup_manifest_lock()
        lock.__enter__()
    except BoardError as e:
        print("Nothing was written: another setup is running (%s). Try again in a moment." % e, file=out)
        return 1
    try:
        m = setup_manifest()                            # fresh, under the lock
        for p, fmt, who, old_b, old in share:
            setup_hint(m, p, fmt, who, old_b, old)
        for p, fmt, who, old_b, old, r in changes:
            if ask and not _setup_ask_file(_shown(p)):
                print("Skipped %s." % p, file=out)
                continue
            now_b = _read_or(p)
            if now_b == "x":
                print("Skipped %s: it can't be read now." % _shown(p), file=out)
                continue
            if _sha(now_b) != _sha(old_b):              # changed after its diff was shown: never overwrite
                now = _decode(now_b)
                if now is not None and SETUP_MARK in now and setup_new_text(p, fmt, now)["new"] is None:
                    print("Skipped %s: another setup ran at the same time and set this up." % _shown(p), file=out)
                else:
                    print("Skipped %s: it changed after the diff was shown. Run setup again to see the new diff." %
                          _shown(p), file=out)
                continue
            setup_hint(m, p, fmt, who, old_b, old, r.get("created"))
            setup_save_manifest(m)
            try:
                _setup_write(p, r["new"].encode("utf-8"))
            except OSError as e:
                print("Could not write %s (%s); left as it was." % (p, e), file=out)
                continue
            rec = m["files"][_setup_key(p)]                 # what setup wrote, and when: undo's proof for a file
            rec["after_sha256"] = _sha(r["new"].encode("utf-8"))   # it made (see setup_written_unchanged)
            rec["written"] = iso(datetime.datetime.fromtimestamp(time.time() + 1).astimezone())
            done.append(p)
        setup_save_manifest(m)
    finally:
        lock.__exit__(None, None, None)
    if any(fmt.endswith("hooks") for p, fmt, _, _, _, _ in changes if p in done):
        setup_compile()
    audit("setup", "set up Studio Lock for %s: %d file%s changed" % (", ".join(chosen), len(done),
                                                                      "" if len(done) == 1 else "s"), files=done)
    svc = setup_service()[1] if service else "Background service: skipped (--no-service)."
    sc = setup_shortcuts_recorded() if service else "Studio Lock shortcuts: skipped (--no-service)."
    if not changes:
        print("Nothing to change: Studio Lock is already set up for %s." % ", ".join(chosen), file=out)
        print(svc, file=out)
        print(sc, file=out)
        return 0
    print("\nDone: %d file%s changed%s" % (len(done), "" if len(done) == 1 else "s", ":" if done else "."), file=out)
    for p in done:
        print("  %s" % _shown(p), file=out)
    if done:
        print("Every new agent session will run: %s %s" % (_real_exe(), _real_script()), file=out)
    print(svc, file=out)
    print(sc, file=out)
    print("To take it back: studio_lock setup --undo%s (it removes only Studio Lock's own text from these files)." % (
        (" --project %s" % project) if project else ""), file=out)
    if any(p == os.path.join(_codex_home(), "hooks.json") for p in done):
        print("Codex runs a new hook only once you review it: type /hooks in Codex.", file=out)
    print("An MCP server is optional (the skill and instructions cover these tools). If a tool needs one, add a "
          "stdio server named studio-lock in its own MCP settings: command %s, arguments %s mcp." % (
              _real_exe(), _real_script()), file=out)
    return 0


_SVC_SLOT = ("SVCPYSLOT7Q", "SVCSCRIPTSLOT7Q", "SVCENVSLOT7Q")


def setup_service_is_ours(plan, text):
    """True if text is exactly a Studio Lock service definition for this system (any Python, file or home path)."""
    t = service_plan(*_SVC_SLOT[2:], py=_SVC_SLOT[0], script=_SVC_SLOT[1])["text"]
    rx = re.escape(t)
    for slot in _SVC_SLOT:
        rx = rx.replace(re.escape(slot), "[^\n<>]*?")
    if IS_WIN:
        user = _xml("%s\\%s" % (os.environ.get("USERDOMAIN", ""), os.environ.get("USERNAME", "")))
        rx = rx.replace(re.escape(user), "[^\n<>]*")
    return re.match("^" + rx + "$", (text or "").replace("\r\n", "\n")) is not None


def setup_service_state(plan):
    """installed (exactly this definition), stale (Studio Lock's, other paths), other (someone else's definition in
    its place), missing, or unknown (Windows: schtasks couldn't say). On Windows the task as the system holds it is judged (by its one action), not the XML copy
    beside Studio Lock's files."""
    if IS_WIN:
        xml = win_task_query()
        if xml is TASK_UNKNOWN:
            return "unknown"
        if xml is None:
            return "missing"
        action = _task_action(xml)
        if action is None:
            return "other"
        if action == (plan["command"], plan["arguments"]):
            return "installed"
        t = service_plan(*_SVC_SLOT[2:], py=_SVC_SLOT[0], script=_SVC_SLOT[1])["arguments"]
        rx = re.escape(t)
        for slot in _SVC_SLOT[1:]:
            rx = rx.replace(re.escape(slot), r'(?:"[^"\n]*"|[^\s"]+)')
        ours = re.match("^" + rx + "$", action[1]) and re.match(r"(?i)^.*[\\/]pythonw?\.exe$", action[0])
        return "stale" if ours else "other"
    try:
        with open(plan["file"], encoding=plan.get("encoding", "utf-8")) as f:
            text = f.read()
    except (OSError, UnicodeDecodeError):
        return "missing"
    if text == plan["text"]:
        return "installed"
    return "stale" if setup_service_is_ours(plan, text) else "other"


def setup_service(dry_run=False):
    """Installs (or brings up to date) the background service as part of setup: (state, message)."""
    why = service_unavailable()
    if why:
        return "unavailable", ("Background service: not installed: %s. Everything works without it (tickets' runners "
                               "ask for their own turns)." % why)
    why = service_check(path("service-env.json"))
    if why:
        return "refused", "Background service: %s." % why
    plan = service_plan(path("service-env.json"))
    state = setup_service_state(plan)
    if state == "unknown":
        return state, ("Background service: whether Studio Lock's task is registered can't be told right now "
                       "(schtasks didn't answer), so it was left as it is. Run setup again in a moment.")
    if state == "installed":
        return state, "Background service: already installed, runs %s %s at login." % (_real_exe(), _real_script())
    if state == "other":
        return state, ("Background service: %s isn't Studio Lock's, so it was left alone and no service was "
                       "installed." % plan["where"])
    if dry_run:
        return state, "Background service: would be %s (%s), running %s %s at login." % (
            "installed" if state == "missing" else "brought up to date", plan["where"], _real_exe(), _real_script())
    made = _made_dirs(plan["file"])
    bad = service_install(plan, path("service-env.json"))
    try:
        with setup_manifest_lock():
            m = setup_manifest()
            m["service"] = {"made_dirs": sorted(set(made) | set((m.get("service") or {}).get("made_dirs") or []),
                                                key=len, reverse=True)}
            setup_save_manifest(m)
    except (BoardError, OSError):
        pass
    audit("service", "install the background service (%s) during setup" % plan["where"],
          by=agent_here() or "a command", problems="; ".join(bad) or None)
    if bad:
        return "failed", "Background service: not installed (%s); everything else still works." % "; ".join(bad)
    return "done", "Background service: installed, runs %s %s at login%s." % (
        _real_exe(), _real_script(), " (to keep it running after you log out: loginctl enable-linger)" if not IS_WIN
        and sys.platform != "darwin" else "")


def setup_service_undo(dry_run=False):
    """Removes the background service if its definition is exactly Studio Lock's: a message, or None."""
    plan = service_plan(path("service-env.json"))
    state = setup_service_state(plan)
    if state == "missing":
        return None
    if state == "other":
        return "Background service: %s isn't exactly Studio Lock's, so it was left alone." % plan["where"]
    if dry_run:
        return "Background service: would be removed (%s)." % plan["where"]
    if state == "unknown":
        return ("Background service: whether Studio Lock's task is registered can't be told right now, so it was "
                "left as it is. Run undo again in a moment.")
    bad = service_uninstall(plan)
    made = (setup_manifest().get("service") or {}).get("made_dirs") or []
    left = [d for d in made if _inside(os.path.dirname(plan["file"]), d) and os.path.isdir(d) and not os.listdir(d)]
    audit("service", "remove the background service (%s) during setup --undo" % plan["where"],
          by=agent_here() or "a command", problems="; ".join(bad) or None)
    return "Background service: removed%s.%s" % ((" (with trouble: %s)" % "; ".join(bad)) if bad else "", (
        " Its empty folder stays (a record alone never removes a folder): %s." % ", ".join(sorted(left, key=len)))
        if left else "")


def setup_shortcuts_recorded():
    """Adds both shortcuts as part of setup and records the folders it made for them (undo removes those only if
    empty): the message."""
    state, msg, made = setup_shortcut()
    if made:
        try:
            with setup_manifest_lock():
                m = setup_manifest()
                m["shortcut"] = {"made_dirs": sorted(set(made) | set((m.get("shortcut") or {}).get("made_dirs") or []),
                                                     key=len, reverse=True)}
                setup_save_manifest(m)
        except (BoardError, OSError):
            pass
    return msg


def setup_strip(fmt, text, before=None, made=False, created=()):
    """(text without Studio Lock's own text, exact, why kept): what undo would leave. Only text recognized by its
    exact shape goes: hooks whose commands are ones setup generates, a block that is exactly one of setup's templates
    (with the line break after it and the blank line setup put before it), a whole file that is exactly a template
    (then the text left is ""). exact: the result has the hash from before setup. why kept: a reason to leave the file
    alone (an edited block, a block without its end, JSON that can't be read), else None."""
    if fmt in SETUP_WHOLE:
        if setup_is_template(fmt, text):
            return "", before is None or before == _sha(b""), None
        return text, False, ("Studio Lock's file was edited by someone, so it was left in place (delete it yourself if "
                             "you like)") if SETUP_MARK in text else None
    if fmt == "block":
        span = _block_span(text)
        if span is None:
            return text, False, None
        a, b = span
        if b is None:
            return text, False, ("its Studio Lock block has lost its end marker, so Studio Lock won't guess where the "
                                 "block ends; take it out yourself (from the line with %s begin)" % SETUP_MARK)
        if not setup_is_template("block", text[a:b]):
            return text, False, "the text inside Studio Lock's block was edited by someone, so it was left as it is"
        nl = "\r\n" if "\r\n" in text else "\n"
        options = [setup_block_remove(text, eol, lead) for lead in (("", nl) if made else (nl, ""))
                   for eol in ("", nl)]
        for o in options:
            if before is not None and _sha(o.encode("utf-8")) == before:
                return o, True, None
        return options[0], False, None
    try:
        options = [setup_json_remove(text, created, tidy="created"), setup_json_remove(text, tidy=False),
                   setup_json_remove(text, tidy="events"), setup_json_remove(text)]
        options += [setup_json_remove(text, created, tidy=t, keep_inner=True) for t in ("created", False, "events")]
    except ValueError as e:
        return text, False, ("Studio Lock won't rewrite it (%s); take out the hooks with %s in their command "
                             "yourself" % (e, SETUP_MARK)) if SETUP_MARK in text else None
    for o in options:
        if before is not None and o != text and _sha(o.encode("utf-8")) == before:
            return o, True, None
    if before == _sha(b"") and options[3] != text and setup_left_empty(fmt, options[3]):
        return "", True, None                           # it was an empty file
    return (options[0] if created else options[3]), False, None


SETUP_EMPTY = {"block": "", "claude-hooks": "{}\n", "codex-hooks": "{}\n", "cursor-hooks": "{}\n"}
#                 what a file setup makes from nothing holds once Studio Lock's text is out of it


def setup_left_empty(fmt, text):
    """True if nothing but blank space (Markdown), or an empty object (JSON; a Cursor file's "version": 1 aside),
    is left."""
    if fmt == "block" or fmt in SETUP_WHOLE:
        return not text.strip("\ufeff \t\r\n")
    try:
        root = setup_jparse(text)
    except ValueError:
        return False
    return root.keys in ([], ["version"]) and _jtext_value(text, root) in ({}, {"version": 1})


def setup_hint(m, p, fmt, who, old_b, old, created=()):
    """Notes in the hints that these tools use p. Only a file this setup makes is noted as made by setup (a file found
    with Studio Lock's text in it and no record is the person's, as far as anyone can prove); the first hash from
    before, and every JSON key and folder setup made, are kept."""
    key = _setup_key(p)
    prev = m["files"].get(key) or {}
    made = old_b is None                                # only a file setup itself makes; never guessed later
    keys = list(prev.get("created_keys") or [])
    m["files"][key] = {"path": p, "format": fmt, "tools": sorted(set(who) | set(prev.get("tools") or [])),
                       "kind": prev.get("kind") or ("created" if made else "edited"),
                       "before_sha256": prev["before_sha256"] if "before_sha256" in prev else (
                           None if made else _sha(old_b)), "when": prev.get("when") or iso(),
                       "created_keys": keys + [k for k in created or () if k not in keys],
                       "made_dirs": sorted(set(prev.get("made_dirs") or []) | set(_made_dirs(p)), key=len,
                                           reverse=True)}
    for k in ("after_sha256", "written"):               # what setup last wrote, kept until it writes again
        if prev.get(k):
            m["files"][key][k] = prev[k]


def _setup_root(p, project=None):
    """The folder of p's tool (its config folder, or a project's .agents or .claude): empty folders up to and
    including it may go once setup's file there is removed; never above it."""
    roots = [_u(".claude"), _u(".agents"), _u(".cline"), _u("Documents", "Cline"), _codex_home(),
             _u(".gemini"), _u(".cursor"), _copilot_home(), _u(".config", "opencode"), _u(".config", "amp")]
    if project:
        d = os.path.abspath(os.path.expanduser(project))
        roots += [os.path.join(d, ".agents"), os.path.join(d, ".claude")]
    inside = [r for r in roots if _inside(p, r) and os.path.normcase(os.path.realpath(p)) !=
              os.path.normcase(os.path.realpath(r))]
    return max(inside, key=len) if inside else None


SETUP_OWN_DIRS = ("studio-lock",)              # named for Studio Lock: only setup makes them
SETUP_INNER_DIRS = ("skills", "rules", "Rules")  # the folders setup makes for its own file inside a tool's folder


def setup_prune(p, project=None, made=()):
    """Removes empty folders above p, from p's folder up, never as far as its tool's own folder. A folder named for
    Studio Lock (studio-lock) goes once empty; a skills or rules folder goes only if the record also says setup made
    it. Any other folder stays, empty or not: a record alone never removes one. Returns the folders the record says
    setup made that stay (empty ones are named to the person). Folders are compared by their real paths (Windows can
    name one folder by its short 8.3 name or its long one)."""
    root = _setup_root(p, project)
    if not root:
        return []

    def real(x):
        return os.path.normcase(os.path.realpath(x))
    top = real(root)
    made = set(real(x) for x in made or ())
    d = os.path.dirname(os.path.abspath(p))
    while True:
        here = real(d)                                  # read while the folder is still there
        name = os.path.basename(os.path.normpath(d))
        if not _inside(here, top) or here == top or not (
                name in SETUP_OWN_DIRS or (name in SETUP_INNER_DIRS and here in made)):
            break
        try:
            os.rmdir(d)
        except OSError:
            break
        d = os.path.dirname(d)
    left = []
    while _inside(real(d), top):                         # what setup made and leaves: said, never removed
        if real(d) in made and os.path.isdir(d) and not os.listdir(d):
            left.append(d)
        if real(d) == top:
            break
        d = os.path.dirname(d)
    return left


def setup_still_used(tool, rows, m, shared):
    """True if `tool` still has Studio Lock's text in one of its own files, or the hints say it uses `shared`."""
    for p, fmt, who in rows:
        if who == [tool] and p != shared:
            t = _decode(_read_or(p, None))
            if t and SETUP_MARK in t:
                return True
    return tool in ((m["files"].get(_setup_key(shared)) or {}).get("tools") or [])


def setup_compile():
    """Compiles studio_lock.py for the hooks, with a copy that Python checks against the file's own hash (not its
    time) each time a hook loads it, so an edited file is never run stale. A failure here only makes hooks slower."""
    try:
        import importlib.util
        import py_compile
        py_compile.compile(SCRIPT_FILE, cfile=importlib.util.cache_from_source(SCRIPT_FILE), doraise=True,
                           invalidation_mode=py_compile.PycInvalidationMode.CHECKED_HASH)
    except Exception:
        pass


def setup_undo_file(p, fmt, hint):
    """(what, new bytes or None, why): none (nothing of Studio Lock's), keep (why), remove (the file goes), restore
    (back exactly as before setup) or entries (Studio Lock's text out, everything else kept)."""
    try:
        cur_b = _read_bytes(p)
    except SetupUnreadable as e:
        return "keep", None, str(e)
    if cur_b is None:
        return "none", None, None
    cur = _decode(cur_b)
    if cur is None:
        return ("keep", None, "it isn't UTF-8 text, so it was left alone") if SETUP_MARK.encode() in cur_b else (
            "none", None, None)
    new, exact, why = setup_strip(fmt, cur, hint.get("before_sha256"), hint.get("kind") == "created",
                                  hint.get("created_keys") or ())
    if why:
        return "keep", None, why
    if new == cur:
        return "none", None, None
    if fmt in SETUP_WHOLE and not new:
        if os.path.islink(p):
            return "keep", None, "it is a link now, so it was left alone"
        return "remove", None, None
    if hint.get("kind") == "created" and new == SETUP_EMPTY.get(fmt, None) and not os.path.islink(p):
        if setup_written_unchanged(p, cur_b, hint):     # the record says setup made it, the file holds nothing but
            return "remove", None, None                 # Studio Lock's text from nothing, and it is still exactly
        _SETUP_KEPT_EMPTY.append(p)                     # what setup wrote, when it wrote it: else it stays, named
    return ("restore" if exact else "entries"), new.encode("utf-8"), None


_SETUP_KEPT_EMPTY = []      # files undo leaves holding only the empty starter (not proven setup's), to name them


def setup_written_unchanged(p, cur_b, hint):
    """True if the record's own hash of what setup last wrote is this file's, and the file wasn't changed after the
    record says setup wrote it (a hint alone never deletes a file)."""
    t = parse_time(hint.get("written"))
    try:
        mtime = os.path.getmtime(p)
    except OSError:
        return False
    return bool(hint.get("after_sha256")) and hint["after_sha256"] == _sha(cur_b) and t is not None and \
        mtime <= t.timestamp() + 2


def setup_forget(m, forget, kept, tools):
    """Hints: drop the files with nothing of Studio Lock's left; a shared file kept for other tools no longer lists
    the tools just undone."""
    for k in forget:
        m["files"].pop(k, None)
    for k in kept:
        if k in m["files"]:
            m["files"][k]["tools"] = [t for t in m["files"][k].get("tools") or [] if t not in tools]


def setup_undo(chosen, dry_run=False, yes=False, out=None, project=None, service=True):
    """Takes setup back from what the files hold: for every file setup could have touched for these tools (and the
    project's, with project), only Studio Lock's own text comes out. The hints say nothing undo acts on beyond
    whether an emptied file was made by setup and whether the result is exactly what was there before."""
    out = out or sys.stdout
    tools = chosen or list(SETUP_TOOLS)
    try:
        rows, notes = setup_targets(tools, project, every=True)
        every_rows, _ = setup_targets(list(SETUP_TOOLS), project, every=True)
    except (ValueError, OSError) as e:
        print("studio_lock setup: %s" % e, file=out)
        return 2
    sharers = dict((p, who) for p, _, who in every_rows)
    _SETUP_KEPT_EMPTY[:] = []
    _SETUP_BAD_HINTS[:] = []
    m = setup_manifest()
    bad = setup_bad_hint_note()
    if bad:
        print("Note: %s." % bad, file=out)
    plan, forget, kept = [], [], []
    for p, fmt, who in rows:
        others = [t for t in sharers.get(p, who) if t not in tools]
        still = [t for t in others if setup_still_used(t, every_rows, m, p)]
        if still:
            print("%s stays: %s still use%s it." % (_shown(p), ", ".join(still), "s" if len(still) == 1 else ""),
                  file=out)
            kept.append(_setup_key(p))
            continue
        hint = m["files"].get(_setup_key(p)) or {}
        what, new_b, why = setup_undo_file(p, fmt, hint)
        if what == "none":
            forget.append(_setup_key(p))
            continue
        plan.append((p, fmt, _read_or(p, None), new_b, what, why))
    labels = {"restore": "put back exactly as it was before setup", "remove": "removed (it held only Studio Lock's "
              "text)", "entries": "Studio Lock's text comes out; your other changes are kept"}
    for p, fmt, cur_b, new_b, what, why in plan:
        if what not in labels:
            print("%s: %s." % (_shown(p), why), file=out)
            continue
        print("\n%s: %s\n%s" % (_shown(p), labels[what], _diff(
            p, cur_b.decode("utf-8", "replace"), None if new_b is None else new_b.decode("utf-8"))), end="", file=out)
    work = [x for x in plan if x[4] in labels]
    svc = setup_service_undo(dry_run) if service and not chosen else None   # the service is no single tool's
    if svc:
        print(svc, file=out)
    sc = setup_shortcut_undo(dry_run, made=(setup_manifest().get("shortcut") or {}).get("made_dirs") or []) \
        if service and not chosen else None             # nor are the shortcuts
    if sc:
        print(sc, file=out)
    if not work:
        print("Nothing to undo: no file holds Studio Lock's setup%s." % (
            " for " + ", ".join(chosen) if chosen else ""), file=out)
        if not dry_run and (forget or kept):
            with setup_manifest_lock():
                m = setup_manifest()
                setup_forget(m, forget, kept, tools)
                setup_save_manifest(m)
        return 0
    if dry_run:
        print("\nDry run: nothing was changed.", file=out)
        return 0
    ask = not yes and setup_interactive()
    done = []
    try:
        lock = setup_manifest_lock()
        lock.__enter__()
    except BoardError as e:
        print("Nothing was changed: another setup is running (%s). Try again in a moment." % e, file=out)
        return 1
    try:
        m = setup_manifest()                            # fresh, under the lock
        made = set(d for r in m["files"].values() for d in (r.get("made_dirs") or []) if isinstance(d, str))
        removed = []
        setup_forget(m, forget, kept, tools)
        for p, fmt, cur_b, new_b, what, why in work:
            if ask and not _setup_ask_file(_shown(p)):
                print("Skipped %s." % p, file=out)
                continue
            if _sha(_read_or(p)) != _sha(cur_b):
                print("Skipped %s: it changed after the diff was shown. Run undo again to see the new diff." %
                      _shown(p), file=out)
                continue
            try:
                if new_b is None:
                    os.remove(p)
                    removed.append(p)
                else:
                    _setup_write(p, new_b)
            except OSError as e:
                print("Could not change %s (%s)." % (p, e), file=out)
                continue
            done.append((p, labels[what]))
            m["files"].pop(_setup_key(p), None)
        left = []
        for p in removed:                               # after every removal, so the order of files doesn't matter
            left += [d for d in setup_prune(p, project, made) if d not in left]
        setup_save_manifest(m)
    finally:
        lock.__exit__(None, None, None)
    audit("setup_undo", "undid Studio Lock's setup: %d file%s changed" % (len(done), "" if len(done) == 1 else "s"),
          files=[p for p, _ in done])
    print("\nUndone: %d file%s changed%s" % (len(done), "" if len(done) == 1 else "s", ":" if done else "."),
          file=out)
    for p, what in done:
        print("  %s: %s" % (_shown(p), what), file=out)
    kept = [p for p in _SETUP_KEPT_EMPTY if p in [d for d, _ in done]]
    if kept:
        print("These files now hold only an empty starter and stay (Studio Lock can't prove it made them, or they "
              "changed after it did): %s. Remove them yourself if you like." % ", ".join(kept), file=out)
    left = [d for d in left if os.path.isdir(d) and not os.listdir(d)]
    if left:
        print("These empty folders stay (Studio Lock can't prove it made them): %s. Remove them yourself if you "
              "like." % ", ".join(left), file=out)
    return 0


# ---- the hooks themselves (each runs in the agent tool, with its input as JSON on standard input)

def _hook_input(seconds=2.0):
    """Standard input, read for at most `seconds` (a tool that leaves it open never holds the agent up)."""
    box = {}

    def read():
        try:
            box["data"] = sys.stdin.read(1 << 20)
        except (OSError, ValueError, AttributeError):
            box["data"] = ""
    t = threading.Thread(target=read, daemon=True)
    t.start()
    t.join(seconds)
    return box.get("data") or ""


def setup_heavy(command):
    """The kind of a heavy command (test, build, ai, render) that doesn't go through Studio Lock, or None."""
    if not isinstance(command, str) or re.search(r"studio[_-]lock", command, re.I):
        return None
    for seg in re.split(r"&&|\|\||[;|\n]", command[:4000]):
        toks = seg.strip().split()
        while toks and (re.match(r"^\w+=", toks[0]) or toks[0] in ("sudo", "time", "nice", "env", "exec", "command")):
            toks = toks[1:]
        if not toks:
            continue
        if (words(toks[:1]) or [""])[0] in SETUP_LIGHT:
            continue
        kind = infer_type(toks)
        if kind in ("test", "build", "ai", "render"):
            return kind
    return None


def hook_main(argv):
    """`hook EVENT [mark]`: never blocks, never decides a permission. Returns 0 (with a note for the agent, or
    nothing) on every path, except where Cursor runs a Claude Code PreToolUse hook (it imports them): there 1, which
    Cursor documents as "logged, the action proceeds", where an answer it doesn't expect could block. The loader in
    the hook command turns anything else, an error included, into exit 0."""
    event = argv[0] if argv else ""
    cursor = False
    try:
        raw = _hook_input()
        try:
            data = json.loads(raw) if raw.strip() else {}
        except ValueError:
            data = {}
        data = data if isinstance(data, dict) else {}
        cursor = "cursor_version" in data or bool(os.environ.get("CURSOR_VERSION") and not
                                                  os.environ.get("CLAUDECODE"))
        if event in ("claude-pre-tool-use", "codex-pre-tool-use"):
            if cursor and event == "claude-pre-tool-use":
                return 1
            if data.get("hook_event_name") != "PreToolUse" or data.get("tool_name") != "Bash":
                return 0
            kind = setup_heavy((data.get("tool_input") or {}).get("command") if isinstance(
                data.get("tool_input"), dict) else None)
            if kind:
                note = ("Studio Lock: this computer is shared by several AI agents, and this looks like a heavy "
                        "command (a %s). Next time run heavy commands through Studio Lock so jobs take turns: %s "
                        "run -- <command> (exit 75 means busy: do other work, then try again). Nothing was blocked "
                        "or changed." % (kind, setup_how()))
                sys.stdout.write(json.dumps({"hookSpecificOutput": {"hookEventName": "PreToolUse",
                                                                    "additionalContext": note}}) + "\n")
                sys.stdout.flush()
            return 0
        if event in ("claude-session-end", "codex-session-end"):
            hook_session_end()
            return 0
        if event == "cursor-session-start":
            sys.stdout.write(json.dumps({"additional_context": setup_guide()}) + "\n")
            sys.stdout.flush()
            return 0
        return 0
    except BaseException:                               # fail open, always
        return 1 if cursor and event == "claude-pre-tool-use" else 0


def hook_session_end():
    """Clears bookings whose processes are gone and places in line whose runners died, as any Studio Lock command
    does; it stops nothing (tickets keep running by themselves). Quick, or it gives up: the tools allow about 1 s."""
    real = sys.stdout
    try:
        sys.stdout = open(os.devnull, "w")
        with BoardLock(wait=0.5):
            b = load_board()
            before = json.dumps([b["holds"], b["queue"]], sort_keys=True, default=str)
            tidy(b)
            if json.dumps([b["holds"], b["queue"]], sort_keys=True, default=str) != before:
                save_board(b)
    except (Exception, SystemExit):
        pass
    finally:
        if sys.stdout is not real:
            try:
                sys.stdout.close()
            except OSError:
                pass
            sys.stdout = real


def main_quiet_pipe():
    """main(), where a reader that leaves early (`status --json | head`) is no error and prints no traceback. (Kept
    out of the file's last lines: a restarting Studio Lock looks for its ending there.)"""
    code = None
    try:
        code = main()
        sys.stdout.flush()
        return code
    except OSError as e:                                # Windows says EINVAL where others say the pipe broke
        if not isinstance(e, BrokenPipeError) and not (e.errno in (errno.EPIPE, errno.EINVAL) and _stdout_gone()):
            raise
        try:
            os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        except OSError:
            pass
        return code if code is not None else 0


def main(argv=None):
    _streams_ok()                                       # pythonw (the shortcut, a background process): no console
    safe_output()
    private_files()
    raw = argparse.RawDescriptionHelpFormatter
    ap = argparse.ArgumentParser(prog="studio_lock", formatter_class=raw, description=(
        "Share one computer between many AI agents and the person using it: heavy jobs take turns by memory,\n"
        "graphics card and shared devices, the computer stays usable, and Studio Lock never stops a job by itself."), epilog=(
        "For agents (the whole guide: `studio_lock agent-help`):\n"
        "  run -- CMD             run a heavy command when there is room; exit 75 = busy, do other work, retry later\n"
        "  run --ticket -- CMD    the same, but if it must wait it returns at once with a ticket and runs by itself\n"
        "  start -- CMD           always return at once with a ticket\n"
        "  ticket status ID --wait 40   exit 75 = not finished, ask again; else the job's own exit code\n"
        "  status                 what runs and waits, and why\n"
        "Exit codes: 75 busy or not finished yet; 2 a wrong command line; anything else is the job's own.\n"
        "Never run the same command again while its ticket waits or runs. Each subcommand has --help."))
    ap.add_argument("--config", help="config file (default: $STUDIO_LOCK_CONFIG or ~/.studio-lock/config.json)")
    ap.add_argument("--version", action="version", version="studio_lock " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True, metavar="COMMAND")
    st = sub.add_parser("status", help="what's running, what's free, who waits and why (exit 0: there is room)",
                        description="What's running (and whether it looks stuck), who waits, in what order and why. "
                        "Exit 0 when a usual job would fit now, 1 when not. Waiting jobs show a name in [brackets] "
                        "the person can use with `priority nudge`.")
    st.add_argument("--json", action="store_true")

    def job_args(p, zero=False):
        p.add_argument("resources", nargs="*", help="devices or tools this job needs to itself (optional): a "
                       "configured device, desktop (mouse and keyboard), clipboard, or port-NNNN (a network port)")
        p.add_argument("--owner", default=os.environ.get("STUDIO_LOCK_OWNER"),
                       help="who is asking" + (" (default: STUDIO_LOCK_OWNER, else agent@folder)" if zero else ""))
        p.add_argument("--job", required=not zero, type=lambda x: x[:JOB_MAX], help="a few words on what the job "
                       "is (at most %d characters)" % JOB_MAX + (" (default: the command)" if zero else ""))
        p.add_argument("--minutes", type=float, required=not zero, help="your honest estimate" + (
            " (default: learned from past runs, else the type's usual)" if zero else ""))
        p.add_argument("--type", dest="task_type", choices=sorted(TYPES), default=None if zero else "other",
                       help="the kind of job" + (" (default: worked out from the command)" if zero else ""))
        p.add_argument("--cpu", type=_count(int, "--cpu", 1), help="cores, if the job needs more than its type's "
                       "default")
        p.add_argument("--mem", type=_count(float, "--mem", 0.0), help="memory in GB, if the job needs more than its "
                       "type's default")
        p.add_argument("--gpu", action="store_true", help="the job needs the graphics card")
        p.add_argument("--wait", type=float, default=0, help="minutes to wait on purpose if busy (at most 60)")
        p.add_argument("--json", action="store_true", help="one JSON object per Studio Lock line")
        p.add_argument("--priority", choices=LEVELS, help="low or normal for your own job (high and urgent are "
                       "set only by the person, with `priority set`)")
        p.add_argument("--overnight", action="store_true", help="the overnight lane: start only while the person "
                       "is away or the computer is idle, never several at once")
        p.add_argument("--ready-by", help="when the result is needed (HH:MM, or a date and time); it moves up as "
                       "the time nears")
        p.add_argument("--pausable", action="store_true", help="may be paused (never stopped) while the person's "
                       "High or Urgent work needs the room; it resumes by itself (overnight jobs are pausable)")
        p.add_argument("--agent", dest="report_agent", metavar="TOOL", help="the agent tool you are (claude, codex, "
                       "antigravity...), for the person's comparisons (default: $STUDIO_LOCK_AGENT, else detected)")
        p.add_argument("--model", dest="report_model", help="the model you run on, if you know it (default: "
                       "$STUDIO_LOCK_MODEL)")
        p.add_argument("--effort", dest="report_effort", help="your effort or reasoning level, in your tool's own "
                       "words (default: $STUDIO_LOCK_EFFORT)")
        p.add_argument("--agent-version", dest="report_version", help=argparse.SUPPRESS)   # WSL forwarding: the
        p.add_argument("--agent-src", dest="report_src", help=argparse.SUPPRESS)           # values' own sources
    c = sub.add_parser("claim", help="book a share for a job started some other way")
    job_args(c)
    c.add_argument("--pid", type=int, required=True, help="the job's process id")
    c.add_argument("--cmd-key", help=argparse.SUPPRESS)
    r = sub.add_parser("run", help="book a share, run the command, release when it ends (even if it fails)",
                       description="Zero flags work: `studio_lock run -- <command>`. It runs in this terminal, in "
                       "this folder, as if Studio Lock weren't there. Exit 75 means busy: do other work and run the "
                       "same command again later (or add --wait MINUTES, or --ticket). Any other exit code is the "
                       "command's own.")
    job_args(r, zero=True)
    r.add_argument("--ticket", action="store_true", help="if it must wait, return at once (exit 75) with a ticket; "
                   "the job then runs by itself when its turn comes. Don't run it again; use `ticket status`")
    sr = sub.add_parser("start", help="queue a command and return at once with a ticket (exit 0)",
                        description="Zero flags work: `studio_lock start -- <command>`. Returns at once (exit 0) with "
                        "a ticket. A runner process of its own waits for the job's turn, runs it in this folder "
                        "with this command, keeps its output in the ticket's log and records the result; it "
                        "outlives this call and the agent. Then: `studio_lock ticket status ID --wait 40` until it "
                        "is done. The same command already waiting or running is never queued twice.")
    job_args(sr, zero=True)
    tk = sub.add_parser("ticket", help="a ticket's state, output, or cancel it",
                        description="status ID [--wait SECONDS]: waits at most 40 seconds per call (never longer than "
                        "asked); exit 75 = not finished yet, ask again; otherwise the job's own exit code, with its "
                        "last lines of output. log ID: the output (last 200 lines; --all for everything). cancel ID: "
                        "takes a waiting job out of line (a running job is never stopped). list: recent tickets.")
    tk.add_argument("action", choices=["status", "log", "cancel", "list"])
    tk.add_argument("id", nargs="?")
    tk.add_argument("--wait", type=float, nargs="?", const=TICKET_WAIT_SECONDS, default=0,
                    help="seconds to wait for it to finish (default 40 when given without a number; at most 40)")
    tk.add_argument("--all", action="store_true", help="the whole log")
    tk.add_argument("--owner", help="who is asking (default: $STUDIO_LOCK_OWNER, else the agent and folder); only a "
                                    "ticket's owner cancels it")
    tk.add_argument("--json", action="store_true", help="one JSON object")
    pq = sub.add_parser("priority", help="the person's priorities (each change is confirmed at your own terminal)",
                        formatter_class=raw, description=(
                            "show                         the settings, and what your nudges taught\n"
                            "set job|owner|type KEY LEVEL a level for a job (its [name] or ticket), an owner or a type\n"
                            "                             (an owner or type level applies to any job that names it)\n"
                            "set hours 22-6 LEVEL         a level for jobs waiting in those hours\n"
                            "set ready-by LEVEL           a level for jobs within an hour of their ready-by time\n"
                            "clear KIND [KEY]             remove one\n"
                            "mode auto|my-order           Auto scores every job; My order uses only your values\n"
                            "nudge FIRST --before SECOND  move one waiting job ahead of another (and teach Auto)\n"
                            "stuck-after MINUTES|off      let the next job start beside one stuck this long\n"
                            "LEVEL is low, normal, high or urgent. Agents can't change these: a word shown on your own "
                            "terminal must be typed back there."))
    pq.add_argument("action", choices=["show", "set", "clear", "mode", "nudge", "stuck-after"])
    pq.add_argument("words", nargs="*")
    pq.add_argument("--before")
    sub.add_parser("agent-help", help="the short guide for agents (paste it into an AGENTS.md if you like)")
    su = sub.add_parser("setup", help="tell the agent tools on this computer about Studio Lock (prints every change "
                                      "and how to undo it; --undo takes it back)")
    su.add_argument("--tool", action="append", metavar="NAME", help="only this tool (repeatable): " +
                    ", ".join(SETUP_TOOLS) + " (default: the ones found on this computer)")
    su.add_argument("--project", metavar="DIR", help="also this project's AGENTS.md and skill folders (with --undo, "
                                                     "take those back too)")
    su.add_argument("--dry-run", action="store_true", help="show the changes and write nothing")
    su.add_argument("--yes", action="store_true", help="at a terminal, change every shown file without asking file by "
                                                       "file (an agent's run never asks)")
    su.add_argument("--no-service", action="store_true", help="don't install (or, with --undo, remove) the background "
                    "service or the Studio Lock shortcuts")
    su.add_argument("--undo", action="store_true", help="take setup back: a file unchanged since is put back byte "
                                                        "for byte; otherwise only Studio Lock's own entries come out")
    sub.add_parser("mcp", help="a tiny MCP server on standard input and output (tools: start_job, job_status, "
                   "release, status)")
    rn = sub.add_parser("_runner")
    rn.add_argument("id")
    sub.add_parser("_relief")
    for name, what in (("presence", "notice when you are at the computer (on) and keep more for you; new starts only"),
                       ("observe", "observe-only: write down what Studio Lock would do by itself, do none of it "
                                   "(until 72h, 3d or a date: then it goes live by itself)"),
                       ("width", "size each job's worker count to its share (on), or leave every tool's own")):
        x = sub.add_parser(name, help=what + " (confirmed at your terminal)")
        x.add_argument("value", choices=["on", "off", "until"] if name == "observe" else ["on", "off"])
        if name == "observe":
            x.add_argument("when", nargs="?", help="with until: hours (72h), days (3d) or a date and time")
    gd = sub.add_parser("guard", help="the memory guard: show, auto, ask, off; resume, stop or allow a paused job",
                        description="show: memory now and any paused job. auto (default): it holds new starts when "
                        "memory is short, unloads idle local models, and pauses (never stops) the fastest-growing job "
                        "it started when memory stays critically short, resuming it by itself. ask: it pauses and "
                        "waits for you. off: none of that. resume|stop|allow ID: for a paused job (stop ends it for "
                        "good; allow resumes it and never pauses it again). Changes are confirmed at your terminal.")
    gd.add_argument("action", choices=["show", "auto", "ask", "off", "resume", "stop", "allow"])
    gd.add_argument("id", nargs="?")
    sub.add_parser("break-glass", help="the person only: stop every job Studio Lock started, empty the line, and "
                   "lock down until `restore` (confirmed at your own terminal)")
    sub.add_parser("restore", help="the person only: end a break-the-glass lockdown")
    dk = sub.add_parser("disk", help="report: space that could be reclaimed, with sizes and the tools' own commands "
                        "(never deletes anything)")
    dk.add_argument("action", choices=["report"])
    dk.add_argument("paths", nargs="*", help="folders to look in (default: this one)")
    dk.add_argument("--json", action="store_true")
    dk.add_argument("--unused-days", type=int, default=30, help="a model not used this long is listed (default 30)")
    sub.add_parser("revert-check", help="what to do before swapping back to Studio Lock 3 (exit 0: nothing)")
    sv = sub.add_parser("service", help="the background service (setup installs it)",
                        description="install: start it at each login (Windows Scheduled Task, macOS LaunchAgent, Linux "
                        "systemd user service; setup does this too). uninstall: remove it. status: is it "
                        "there and running. run: the service loop in this terminal. Everything works without it.")
    sv.add_argument("action", choices=["install", "uninstall", "status", "run"])
    sv.add_argument("--dry-run", action="store_true", help="show what install or uninstall would write and run")
    sv.add_argument("--env-file", help=argparse.SUPPRESS)
    sv.add_argument("--seconds", type=float, help=argparse.SUPPRESS)
    rl = sub.add_parser("release", help="release a booking")
    rl.add_argument("--owner", default=os.environ.get("STUDIO_LOCK_OWNER"))
    rl.add_argument("--hold", help="the booking id (default: this owner's newest claim)")
    rl.add_argument("--all", action="store_true", help="everything this owner holds")
    rl.add_argument("--outcome", choices=["ok", "failed", "stopped"], default="ok")
    rl.add_argument("--json", action="store_true", help="one JSON object per Studio Lock line")
    sw = sub.add_parser("sweep", help="what was left running or left behind (report only; stops nothing)")
    sw.add_argument("--json", action="store_true")
    db = sub.add_parser("dashboard", help="the live page, on this computer only")
    db.add_argument("--port", type=int, default=8765)
    db.add_argument("--open", action="store_true", help="open it in the browser")
    db.add_argument("--foreground", action="store_true", help="serve it from this terminal until Ctrl+C (the word "
                    "typed here lets the page reorder the line)")
    db.add_argument("--reorder", action="store_true", help="the person only, in their own terminal: this terminal serves "
                    "a page and asks for the two words it shows; that page may then reorder the line while it stays "
                    "open")
    db.add_argument("--serve", action="store_true", help=argparse.SUPPRESS)
    db.add_argument("--launched", action="store_true", help=argparse.SUPPRESS)
    md = sub.add_parser("mode", help="the person at the computer: using, paused or normal")
    md.add_argument("mode", choices=["using", "paused", "normal"])
    md.add_argument("--hours", type=float, help="end by itself after this long")
    sub.add_parser("report", help="the status as JSON (schema in DASHBOARD.md)")
    ph = sub.add_parser("phone", help="Phone link: Studio Lock on your phone, on your own network (off until you "
                        "pair one; pairing is confirmed at your terminal)", formatter_class=raw, description=(
                            "pair [--port N] [--host IP]  turn Phone link on and show a QR code to scan (once, 10 "
                            "minutes)\n"
                            "on                           turn it back on for the phones you paired\n"
                            "off                          close it: no port, nothing sent (phones are kept)\n"
                            "list                         the paired phones\n"
                            "forget NAME|ID               that phone can't connect any more (at once)\n"
                            "serve                        answer paired phones while this runs (the dashboard and "
                            "the service do too)\n"
                            "Off by default. Needs Python 3.13 or newer. The protocol: PHONE-LINK.md."))
    ph.add_argument("action", choices=["pair", "on", "off", "list", "forget", "serve"])
    ph.add_argument("target", nargs="?", help="with forget: the phone's name or id")
    ph.add_argument("--port", type=int, help="with pair: the port to listen on (default %d)" % PHONE_PORT)
    ph.add_argument("--host", action="append", help="with pair: an address of this computer to put in the code "
                    "(repeatable), when the ones found don't reach your phone")
    hi = sub.add_parser("history", help="who used what, waits, and measured costs")
    hi.add_argument("--days", type=_count(int, "--days", 1), default=14)
    hi.add_argument("--by", choices=AGENT_GROUPINGS, default="agent_model",
                    help="compare agents by tool, model, effort level, or all three (the default)")
    mt = sub.add_parser("metrics", help="fixed numbers from the history: jobs, waits, failures, busy causes, "
                                        "booked vs used, guard actions")
    mt.add_argument("--days", type=_count(int, "--days", 1), default=30)
    mt.add_argument("--json", action="store_true", help="one JSON document; every row carries \"schema\": 1")
    mt.add_argument("--by", choices=METRIC_GROUPINGS, default="owner",
                    help="one row per owner (the project an agent works on) next to the combined row; or per project, "
                    "agent tool, model, effort level, or agent_model (all three) to compare agents")
    ex = sub.add_parser("export", help="a redacted file of one month (owners and job names, no times, no secrets)")
    ex.add_argument("--month", required=True, help="YYYY-MM")
    ex.add_argument("--out", help="where to write it (default: ~/.studio-lock/exports/)")
    ht = sub.add_parser("heat", help="heat and fan readings this computer gives (Windows for now), and what is "
                                     "missing and why (reads only; heat never changes whether a job runs)")
    ht.add_argument("--json", action="store_true")
    sub.add_parser("selftest", help="check every piece on this computer")
    sub.add_parser("reset-board", help="set an unreadable board aside (kept) and start fresh")
    dn = sub.add_parser("down", help="mark a device or tool as broken")
    dn.add_argument("resource")
    dn.add_argument("--why", required=True)
    up = sub.add_parser("up", help="mark it working again")
    up.add_argument("resource")
    d = sub.add_parser("detect", help="find shared tools and devices on this computer")
    d.add_argument("--write", action="store_true")
    ui = sub.add_parser("unignore", help="let detection add a device you removed again")
    ui.add_argument("name")
    ad = sub.add_parser("add", help="add a device or tool detection didn't find")
    ad.add_argument("name")
    ad.add_argument("--process", action="append")
    ad.add_argument("--note")
    ad.add_argument("--adb-serial")
    ad.add_argument("--gpu", action="store_true", help="a job that uses it also takes the graphics card")
    rm = sub.add_parser("remove", help="take a device or tool out of the config")
    rm.add_argument("name")
    sub.add_parser("init", help="write a config to edit")
    cp = sub.add_parser("compare", help="replay a job history under four policies and compare them")
    cp.add_argument("--history", help="a history file (default: this computer's)")
    cp.add_argument("--sample", action="store_true", help="use an example day instead of real history")
    cp.add_argument("--json", action="store_true")

    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["hook"]:                            # an agent tool's hook: never argparse (its errors exit 2)
        return hook_main(argv[1:])
    forwarded = None if subcommand(argv)[0] == "setup" else wsl_forward(argv)   # setup: this side's own tools
    if forwarded is not None:
        return forwarded
    command = []
    if "--" in argv:
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    OUT["json"] = bool(getattr(a, "json", False)) and a.cmd in ("run", "claim", "release", "start", "ticket")
    if getattr(a, "priority", None) in ("high", "urgent"):
        ap.error("--priority %s: an agent may set only low or normal. High and Urgent are the person's, with "
                 "`studio_lock priority set job NAME %s` in their own terminal" % (a.priority, a.priority))
    if getattr(a, "ready_by", None):
        try:
            a.ready_by = parse_ready_by(a.ready_by)
        except ValueError as e:
            ap.error(str(e))
    if a.cmd == "_runner":
        return runner_main(a.id, command)
    if a.cmd == "_relief":
        return relief_main()
    if a.cmd == "agent-help":
        print(AGENT_HELP)
        return 0
    if a.cmd == "mcp":
        return mcp_main()
    if a.cmd == "setup":
        return setup_command(a.tool, a.project, a.dry_run, a.yes, a.undo, service=not a.no_service)
    if a.cmd == "service":
        return service_command(a)
    if a.cmd == "break-glass":
        return break_glass()
    if a.cmd == "restore":
        return restore()
    if a.cmd == "revert-check":
        return revert_check()
    if a.cmd == "heat":
        return heat_command(a.json)
    if a.cmd == "disk":
        return disk_report(a.paths, a.json, a.unused_days)
    if a.cmd == "guard":
        return guard_command(a)
    if a.cmd in ("presence", "observe", "width"):
        until = None
        if a.value == "until" or getattr(a, "when", None):
            try:
                until = parse_until(a.when if a.value == "until" else None)
            except ValueError as e:
                ap.error(str(e))
        return setting_command(a.cmd, a.value, until)
    if a.cmd == "priority":
        w = list(a.words)
        a.kind, a.rest, a.value, a.first = (w[0] if w else None), w[1:], (w[0] if w else None), (w[0] if w else None)
        if a.action in ("set", "clear") and a.kind not in ("job", "owner", "type", "hours", "ready-by"):
            ap.error("priority %s takes job, owner, type, hours or ready-by" % a.action)
        if a.action == "mode" and a.value not in ("auto", "my-order"):
            ap.error("priority mode auto or my-order")
        if a.action == "stuck-after" and not (a.value == "off" or re.match(r"^\d+(\.\d+)?$", a.value or "")):
            ap.error("priority stuck-after MINUTES or off")
        if a.action == "nudge" and not (a.first and a.before):
            ap.error("priority nudge FIRST --before SECOND (the names in [brackets] in `studio_lock status`)")
        return priority_command(a)
    if a.config:                                        # the runner, keep-awake and the service read it too
        os.environ["STUDIO_LOCK_CONFIG"] = a.config
    cp = config_path(a.config)
    try:
        if a.cmd in ("status", "claim", "run", "start") and load_config(cp).get("auto_detect", True) and \
                detect_due(cp, "" if a.cmd == "status" else "book"):
            merge_detected(cp, quiet=(a.cmd != "status") or getattr(a, "json", False), scan=a.cmd == "status")
        cfg = load_config(cp)
    except SystemExit as e:                             # a broken config: `run` still runs the job (fail open)
        if a.cmd != "run" or not command or not isinstance(e.code, str):
            raise
        if glass_busy():
            return BUSY
        why = e.code.replace("studio_lock: ", "", 1)
        say("ran unbooked because the config can't be used (%s). Your command runs now without a booking." % why,
            state="ran_unbooked", why=why)
        try:
            return subprocess.call(command, env=job_env(), **({} if IS_WIN else {"preexec_fn": _job_preexec}))
        except OSError as e2:
            say("the command could not start (%s). Check the command and run it again." % e2, state="not_started")
            return 127
    if a.cmd in ("claim", "release") and not a.owner:
        ap.error("--owner is required (or set STUDIO_LOCK_OWNER)")
    if a.cmd in ("claim", "run", "start"):
        service_autostart()                             # this login only; never in the way of the job
    try:
        if a.cmd == "status":
            text, s = status_text(cfg)
            print(json.dumps(s, indent=1) if a.json else text)
            m = s["machine"]
            room = (s["booked"]["cores"] + TYPES["other"][0] <= m["budget_cores"]       # v3's rule, plus v4's: the
                    and s["booked"]["memory_gb"] + TYPES["other"][1] <= m["budget_memory_gb"]   # memory share is hard
                    and not [w for w in s["waiting"] if w.get("lane") != "overnight"])   # jobs waiting now (not
            if any(k in cfg for k in ("observe", "observe_until")) and not a.json:     # the overnight lane): no room
                print("studio_lock: note: config.json's observe settings are ignored now; only your own "
                      "`studio_lock observe ...` typed in your terminal counts.", file=sys.stderr)
            return 0 if room and s["mode"]["mode"] == "normal" else 1
        if a.cmd == "claim":
            via = "run" if os.environ.pop("STUDIO_LOCK_VIA", "") == "run" else "claim"   # a run from WSL
            extra = dict(job_extra(a), stand_in=True if os.environ.pop("STUDIO_LOCK_FROM_WSL", "") else None)
            h = claim(cfg, a.owner, a.job, a.minutes, a.pid, a.task_type, a.resources, a.cpu, a.mem, a.gpu, a.wait,
                      via=via, cmd_key=a.cmd_key, extra=extra)
            if not h:
                return BUSY
            say("booked %d core%s, %.0f GB%s for %r (booking %s). Start the job now; the booking ends when process %d "
                "does, or release it sooner with `release --owner %s --hold %s`." % (
                    asked_cpu(h), "" if asked_cpu(h) == 1 else "s", h["mem_gb"], ", graphics" if h["gpu"] else "",
                    a.job, h["id"], a.pid, a.owner, h["id"]), state="booked", booking=h["id"], owner=a.owner,
                cpu=asked_cpu(h),
                mem_gb=h["mem_gb"], gpu=h["gpu"], basis=h.get("cost_basis"))
            return 0
        if a.cmd == "run":
            if not command:
                sys.exit("studio_lock: put the command to run after --, for example: studio_lock run -- npm test")
            code = run_command(cfg, a, command)
            return 128 + abs(code) if isinstance(code, int) and code < 0 else code   # a signal: 128+n, as shells say
        if a.cmd == "start":
            if not command:
                sys.exit("studio_lock: put the command to run after --, for example: studio_lock start -- npm test")
            cmd_key = zero_flags(a, command)
            encoder_auto(a, command)
            t = start_ticket(cfg, a, command, cmd_key)
            return BUSY if t is None else 1 if t.get("state") == "lost" else 0
        if a.cmd == "ticket":
            return ticket_command(a, cfg)
        if a.cmd == "sweep":
            return sweep(a.json)
        if a.cmd == "release":
            code, measured = forwarded_measurements()
            return release(a.owner, a.hold, a.all, a.outcome, exit_code=code, measured=measured)
        if a.cmd == "dashboard":
            if a.serve:
                return dashboard_serve(cp, a.port, launched=a.launched)
            if a.foreground:
                return dashboard(cp, a.port, a.open)
            if a.reorder:
                return dashboard_reorder_launch(cp, a.port)
            if a.open:
                return dashboard_launch(cp, a.port)
            return dashboard_open(cp, a.port)
        if a.cmd == "mode":
            if lockdown() and a.mode != "paused":
                print("studio_lock: not changed: the glass is broken; `studio_lock restore` ends the lockdown.")
                return 1
            if mode_loosens(a.mode, a.hours):           # for every caller, v4 gate or not
                ok, why = person_confirms("mode becomes %s%s (agents may start more)" % (
                    a.mode, " for %g hours" % a.hours if a.hours and a.mode != "normal" else ""), does="loosens the mode")
                if not ok:                              # tightening needs no check: anyone may ask for less
                    print("studio_lock: not changed: %s. Only the person at this computer loosens the mode." % why)
                    return 1
            o = set_mode(a.mode, a.hours)
            print("studio_lock: mode is %s%s" % (o["mode"], " until %s" % o["until"] if o["until"] else ""))
            return 0
        if a.cmd == "report":
            print(json.dumps(snapshot(cfg), indent=1))
            return 0
        if a.cmd == "phone":
            return phone_command(a, cp)
        if a.cmd == "compare":
            return compare(cfg, a.history, a.sample, a.json)
        if a.cmd == "history":
            return history(a.days, a.by)
        if a.cmd == "metrics":
            return metrics(a.days, a.json, a.by)
        if a.cmd == "export":
            return export_month(a.month, a.out)
        if a.cmd == "selftest":
            return selftest(cfg)
        if a.cmd == "reset-board":
            return reset_board()
        if a.cmd == "down":
            mark(check_name(a.resource), a.why, by=by_whom())
            return 0
        if a.cmd == "up":
            mark(check_name(a.resource), by=by_whom())
            return 0
        if a.cmd == "detect":
            if a.write:
                added, grown = merge_detected(cp, fresh=True)
                if not (added or grown):
                    print("studio_lock: nothing new found; config unchanged (%s)" % cp)
                return 0
            found = detect(fresh=True, hardware=raw_config(cp).get("detect_hardware", True) is not False)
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
            write_json(cp, data, readable=True)
            print("studio_lock: %s %s in %s" % ("updated" if existed else "added", name, cp))
            return 0
        if a.cmd == "remove":
            data = raw_config(cp)
            gone = data.get("resources", {}).pop(check_name(a.name), None)
            if gone is None:
                print("studio_lock: %s isn't in the config" % a.name)
                return 0
            if gone.get("hw_id"):                       # a device found by itself stays removed
                ig = data.get("ignored_hw")
                ig = {k: "" for k in ig} if isinstance(ig, list) else dict(ig or {})
                data["ignored_hw"] = dict(ig, **{gone["hw_id"]: a.name})
            write_json(cp, data, readable=True)
            if gone.get("hw_id"):
                print("studio_lock: removed %s. It was found by itself and is now ignored, so it won't come back; "
                      "`studio_lock unignore %s` lets detection add it again." % (a.name, a.name))
            else:
                print("studio_lock: removed %s. Set auto_detect to false if detection keeps finding it." % a.name)
            return 0
        if a.cmd == "unignore":
            data = raw_config(cp)
            ig = data.get("ignored_hw")
            ig = {k: "" for k in ig} if isinstance(ig, list) else dict(ig or {})
            hit = [k for k, v in ig.items() if v == a.name or k == a.name]
            if not hit:
                print("studio_lock: %s isn't ignored" % a.name)
                return 0
            for k in hit:
                ig.pop(k)
            data["ignored_hw"] = ig
            write_json(cp, data, readable=True)
            print("studio_lock: %s will be added again the next time a device look finds it" % a.name)
            return 0
        if a.cmd == "init":
            if os.path.exists(cp):
                print("studio_lock: %s already exists; left alone" % cp)
                return 0
            write_json(cp, {"auto_detect": True, "machine": {"keep_cores": 2, "keep_memory_gb": 8},
                            "resources": {"test-phone": {"note": "Example: a phone plugged in for testing."}}},
                       readable=True)
            print("studio_lock: wrote %s. Edit it to match your computer." % cp)
            return 0
    except BoardError as e:
        say("BUSY, %s. Try again in a moment." % e, state="busy", why=str(e), exit_code=BUSY)
        return BUSY
    return 0


DASHBOARD_HTML = r"""<!doctype html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="color-scheme" content="light dark">
<title>Studio Lock by B7</title>
<link rel="icon" href="data:image/svg+xml,%3Csvg xmlns='http://www.w3.org/2000/svg' viewBox='0 0 64 64'%3E%3Crect width='64' height='64' rx='15' fill='%2313232B'/%3E%3Crect x='10' y='17' width='29' height='7' rx='3.5' fill='%23F2B230'/%3E%3Crect x='10' y='28.5' width='19' height='7' rx='3.5' fill='%232BB3A9'/%3E%3Crect x='10' y='40' width='25' height='7' rx='3.5' fill='%23F07B5A'/%3E%3Crect x='45' y='13' width='7' height='38' rx='3.5' fill='%23F4F2EF'/%3E%3C/svg%3E">
<script>
"use strict";
const SETTINGS = __SETTINGS__;
const CMD = __COMMAND__, WHERE = __WHERE__;
const DARK = matchMedia("(prefers-color-scheme: dark)");   /* "system" follows prefers-color-scheme, live */
function paint() { const r = document.documentElement; r.dataset.theme = SETTINGS.theme === "system" ? (DARK.matches ? "dark" : "light") : SETTINGS.theme; r.dataset.density = SETTINGS.density; }
DARK.addEventListener("change", paint);
paint();
</script>
<style>
:root {
  --paper: #EEF2EF; --surface: #FFFFFF; --ink: #13232B; --soft: #4F6065; --line: #D6DFDB; --rail: #E2E9E5;
  --keep: #13232B; --amber: #F2B230; --ok: #1A7A62; --warn: #9A5A0E; --bad: #B23A30; --red: #B3261E; --b7: #8E1B1F;
  --o1: #2BB3A9; --o2: #F07B5A; --o3: #A39DF2; --o4: #5DBB85; --o5: #6AA9E9; --o6: #E68BC9; --o7: #A9C24F; --o8: #F08A9B;
  --r: 18px; --pad: 22px; --gap: 22px; --shadow: 0 1px 0 rgba(19, 35, 43, .04), 0 10px 30px -18px rgba(19, 35, 43, .35);
  --font: "Avenir Next", "Segoe UI Variable Display", "Segoe UI", "Helvetica Neue", system-ui, sans-serif;
  color-scheme: light;
}
:root[data-theme="dark"] { --paper: #0C161A; --surface: #132228; --ink: #E6EEEA; --soft: #9DB0B0; --line: #22363D;
  --rail: #1B2E35; --keep: #E6EEEA; --ok: #4CC79F; --warn: #E8A64A; --bad: #F0857B; --red: #C9302C; --b7: #C9454A;
  --shadow: 0 1px 0 rgba(0, 0, 0, .2), 0 14px 34px -20px rgba(0, 0, 0, .8); color-scheme: dark; }
:root[data-density="compact"] { --r: 12px; --pad: 14px; --gap: 12px; }
* { box-sizing: border-box; }
html { background: var(--paper); color: var(--ink); font-family: var(--font); font-size: 16px; line-height: 1.45;
  -webkit-font-smoothing: antialiased; font-variant-numeric: tabular-nums; }
body { margin: 0 auto; padding: 24px clamp(14px, 4vw, 48px) 48px; max-width: 1280px; }
h1, h2, h3, p { margin: 0; }
button { font: inherit; color: inherit; }
:focus-visible { outline: 3px solid var(--amber); outline-offset: 3px; border-radius: 10px; }
code { font-family: ui-monospace, "Cascadia Mono", Menlo, Consolas, monospace; font-size: .92em; }

header { display: flex; flex-wrap: wrap; align-items: center; gap: 14px 20px; margin-bottom: 18px; }
.brand { display: flex; align-items: center; gap: 14px; margin-right: auto; }
.brand svg { width: 46px; height: 46px; flex: none; }
.brand svg .tile { fill: #13232B; }
:root[data-theme="dark"] .brand svg .tile { fill: #22363F; }
.brand h1 { font-size: 26px; font-weight: 750; letter-spacing: -.02em; line-height: 1.05; }
.brand .by { color: var(--b7); font-size: 13px; font-weight: 750; letter-spacing: .02em; }
.brand p { color: var(--soft); font-size: 14px; }
.pulse { display: inline-flex; align-items: center; gap: 8px; font-size: 14px; color: var(--soft); }
.pulse i { width: 9px; height: 9px; border-radius: 50%; background: var(--ok); animation: beat 2.4s infinite; }
.pulse.stale i { background: var(--bad); animation: none; }
@keyframes beat { 0% { box-shadow: 0 0 0 0 rgba(31, 138, 112, .45); } 70% { box-shadow: 0 0 0 10px rgba(31, 138, 112, 0); } 100% { box-shadow: 0 0 0 0 rgba(31, 138, 112, 0); } }
.modes { display: inline-flex; flex-wrap: wrap; padding: 4px; border-radius: 999px; background: var(--surface); box-shadow: var(--shadow); border: 1px solid var(--line); }
.modes button, .btn { border: 0; background: none; padding: 9px 16px; border-radius: 999px; cursor: pointer; font-weight: 650; font-size: 14px; min-height: 40px; }
.modes button[aria-pressed="true"] { background: var(--ink); color: var(--paper); }
.modes button:hover:not([aria-pressed="true"]), .btn:hover { background: var(--rail); }
.btn { border: 1px solid var(--line); background: var(--surface); }
.glass { background: var(--red); color: #fff; border: 0; border-radius: 14px; padding: 12px 20px; min-height: 48px; font-weight: 800; font-size: 15px; letter-spacing: .01em; cursor: pointer; box-shadow: 0 8px 20px -12px var(--red); }
.glass:hover { filter: brightness(1.08); }

nav { display: flex; flex-wrap: wrap; align-items: center; gap: 6px; margin-bottom: var(--gap); border-bottom: 1px solid var(--line); padding-bottom: 8px; }
nav .v { border: 0; background: none; padding: 8px 14px; border-radius: 10px; cursor: pointer; font-weight: 700; color: var(--soft); min-height: 40px; }
nav .v[aria-pressed="true"] { color: var(--ink); background: var(--surface); box-shadow: var(--shadow); }
nav .v b:empty { display: none; }
nav .v b { font-size: 12px; background: var(--rail); color: var(--ink); border-radius: 999px; padding: 1px 7px; margin-left: 6px; }
nav .gear { margin-left: auto; }
.banner { background: var(--red); color: #fff; border-radius: var(--r); padding: 14px var(--pad); margin-bottom: var(--gap); display: grid; gap: 8px; }
.banner .cmd { background: rgba(0, 0, 0, .25); }

.cards { display: grid; gap: var(--gap); grid-template-columns: repeat(auto-fit, minmax(min(100%, 380px), 1fr)); align-items: start; }
.card { background: var(--surface); border-radius: var(--r); padding: var(--pad); box-shadow: var(--shadow); border: 1px solid var(--line); min-width: 0; }
.card.wide { grid-column: 1 / -1; }
.card h2 { font-size: 18px; font-weight: 750; margin-bottom: 12px; display: flex; flex-wrap: wrap; align-items: baseline; gap: 4px 10px; }
.card h2 span { color: var(--soft); font-weight: 600; font-size: 15px; }
.lede { color: var(--soft); margin-bottom: 12px; }
.bench h2 { font-size: 28px; font-weight: 780; letter-spacing: -.025em; }
.rail-row { display: grid; grid-template-columns: 112px minmax(0, 1fr) 150px; gap: 14px; align-items: center; margin: 12px 0; }
.rail-row .lab, .rail-row .val { font-weight: 700; }
.rail-row small { display: block; color: var(--soft); font-weight: 500; font-size: 13px; }
.rail-row .val { text-align: right; }
.rail { position: relative; display: flex; height: 44px; border-radius: 14px; background: var(--rail); overflow: hidden; }
:root[data-density="compact"] .rail { height: 30px; border-radius: 9px; }
.seg { height: 100%; display: flex; align-items: center; padding: 0 10px; color: #13232B; font-size: 13px; font-weight: 700; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; min-width: 0; border-right: 2px solid var(--surface); transition: flex-basis .6s cubic-bezier(.2, .8, .2, 1); }
.seg.free { background: transparent; color: var(--soft); font-weight: 600; border-right: 0; }
.seg.keep { margin-left: auto; color: var(--paper); background: repeating-linear-gradient(135deg, var(--keep) 0 7px, color-mix(in srgb, var(--keep) 82%, transparent) 7px 14px); border-right: 0; justify-content: center; }
.live-line { position: absolute; top: 0; bottom: 0; width: 3px; background: var(--amber); transition: left .6s cubic-bezier(.2, .8, .2, 1); pointer-events: none; }
.legend { display: flex; flex-wrap: wrap; gap: 8px 22px; color: var(--soft); font-size: 13px; margin-top: 12px; }
.legend span { display: inline-flex; align-items: center; gap: 8px; }
.legend b { width: 14px; height: 14px; border-radius: 4px; display: inline-block; }
.legend .k { background: repeating-linear-gradient(135deg, var(--keep) 0 3px, transparent 3px 6px); border: 1px solid var(--keep); }
.legend .l { width: 4px; background: var(--amber); }
.gpu { display: inline-flex; align-items: center; gap: 10px; padding: 6px 14px; border-radius: 999px; background: var(--rail); font-weight: 650; font-size: 14px; }
.gpu i { width: 10px; height: 10px; border-radius: 50%; background: var(--ok); }
.gpu.taken i { background: var(--amber); }
.heat { color: var(--soft); font-size: 14px; }
@media (max-width: 700px) { .rail-row { grid-template-columns: minmax(0, 1fr) auto; grid-template-areas: "lab val" "rail rail"; gap: 6px 12px; }
  .rail-row .lab { grid-area: lab; } .rail-row .val { grid-area: val; } .rail-row .rail { grid-area: rail; } .brand h1 { font-size: 22px; } }

.tags { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; grid-template-columns: repeat(auto-fill, minmax(min(100%, 230px), 1fr)); }
.tag { position: relative; border-radius: 14px; padding: 12px 14px 12px 20px; background: var(--paper); overflow: hidden; }
.tag::before { content: ""; position: absolute; left: 0; top: 0; bottom: 0; width: 6px; background: var(--c); }
.who { display: flex; flex-wrap: wrap; align-items: center; gap: 6px 8px; font-weight: 750; }
.who em { font-style: normal; font-size: 12px; font-weight: 650; color: var(--soft); background: var(--surface); padding: 2px 8px; border-radius: 999px; }
.who em.ai { background: none; padding: 2px 0; font-weight: 600; }
.what { margin: 4px 0 8px; overflow-wrap: anywhere; }
.meta { display: flex; flex-wrap: wrap; gap: 4px 14px; color: var(--soft); font-size: 13px; }
.time { height: 5px; border-radius: 5px; background: var(--rail); margin-top: 10px; overflow: hidden; }
.time i { display: block; height: 100%; background: var(--c); border-radius: 5px; }
.late .time i { background: var(--bad); }
.late .when, .bad { color: var(--bad); font-weight: 650; }
.empty { color: var(--soft); padding: 16px; border-radius: 14px; background: var(--paper); list-style: none; }
.rows { list-style: none; margin: 0; padding: 0; }
.rows > li { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 2px 12px; padding: 10px 0; border-top: 1px solid var(--line); }
.rows > li:first-child { border-top: 0; }
.n { font-weight: 700; overflow-wrap: anywhere; }
.s { text-align: right; font-weight: 650; font-size: 14px; }
.d { grid-column: 1 / -1; color: var(--soft); font-size: 14px; overflow-wrap: anywhere; }
.s.free { color: var(--ok); } .s.held { color: var(--warn); } .s.down { color: var(--bad); }
.line { list-style: none; margin: 0; padding: 0; display: grid; gap: 12px; counter-reset: q; }
.line > li { position: relative; display: grid; grid-template-columns: auto 40px minmax(0, 1fr) auto; gap: 4px 12px; align-items: center; padding: 12px 14px 12px 6px; border-radius: 14px; background: var(--paper); border-left: 6px solid var(--c); transition: transform .2s cubic-bezier(.2, .8, .2, 1); }
.line > li.lift { z-index: 5; background: var(--surface); box-shadow: 0 18px 36px -14px rgba(0, 0, 0, .45); transition: box-shadow .2s; }
.line.dragging { user-select: none; -webkit-user-select: none; }
.grip { width: 30px; height: 44px; border: 0; background: none; border-radius: 8px; color: var(--soft); cursor: grab; touch-action: none; display: grid; place-items: center; }
.grip:hover:not(:disabled) { background: var(--rail); color: var(--ink); }
.lift .grip { cursor: grabbing; }
.grip:disabled, .tools button:disabled { cursor: not-allowed; opacity: .4; }
.tools { display: flex; gap: 6px; }
.tools button { border: 1px solid var(--line); background: var(--surface); border-radius: 9px; min-width: 40px; min-height: 40px; cursor: pointer; font-weight: 700; }
.qbody { min-width: 0; display: grid; gap: 4px; }
.pos { font-size: 20px; font-weight: 800; color: var(--soft); text-align: center; }
@media (max-width: 700px) { .line > li { grid-template-columns: 44px minmax(0, 1fr); grid-template-areas: "g b" "p b" "t t"; padding: 10px 12px 10px 4px; }
  .grip { grid-area: g; width: 44px; height: 48px; } .pos { grid-area: p; align-self: start; font-size: 15px; } .qbody { grid-area: b; } .tools { grid-area: t; justify-content: flex-end; }
  :root { --pad: 16px; } }
.because { font-size: 15px; }
.because b { font-weight: 700; }
.wk { display: grid; gap: 12px; }
.wk .top { display: flex; justify-content: space-between; gap: 12px; font-weight: 700; }
.wk .bar { height: 8px; border-radius: 8px; background: var(--rail); overflow: hidden; margin: 6px 0 4px; }
.wk .bar i { display: block; height: 100%; border-radius: 8px; background: var(--c); }
.wk .sub { color: var(--soft); font-size: 13px; }
.when-t { color: var(--soft); font-size: 13px; white-space: nowrap; }
.pick { display: grid; grid-template-columns: auto minmax(0, 1fr) auto; gap: 2px 12px; align-items: start; padding: 10px 0; border-top: 1px solid var(--line); }
.pick:first-child { border-top: 0; }
.pick input { width: 20px; height: 20px; margin: 2px 0 0; accent-color: var(--ink); }
.pick .d { grid-column: 2 / -1; }
.cmd { display: flex; align-items: center; gap: 10px; background: var(--paper); border: 1px solid var(--line); border-radius: 12px; padding: 8px 8px 8px 14px; margin: 8px 0; }
.cmd code { flex: 1; overflow-wrap: anywhere; white-space: pre-wrap; }
.cmd button { border: 0; border-radius: 9px; padding: 6px 12px; min-height: 36px; background: var(--ink); color: var(--paper); font-weight: 700; cursor: pointer; }
.note { color: var(--soft); font-size: 14px; margin-top: 10px; }
.split { display: flex; flex-wrap: wrap; gap: 10px; align-items: center; margin-bottom: 10px; }
dialog { border: 1px solid var(--line); border-radius: 20px; padding: 0; max-width: min(560px, calc(100vw - 24px)); width: 100%; background: var(--surface); color: var(--ink); box-shadow: 0 30px 80px -30px rgba(0, 0, 0, .6); }
dialog::backdrop { background: rgba(8, 14, 17, .55); }
dialog .in { padding: 22px; display: grid; gap: 12px; }
dialog h2 { font-size: 22px; }
dialog.danger h2 { color: var(--bad); }
fieldset { border: 1px solid var(--line); border-radius: 14px; padding: 10px 14px; margin: 0; }
legend { font-weight: 750; padding: 0 6px; }
.opt { display: flex; align-items: center; gap: 10px; padding: 4px 0; flex-wrap: wrap; }
.opt label { flex: 1; min-width: 120px; }
.opt .mv { border: 1px solid var(--line); background: var(--paper); border-radius: 8px; min-width: 36px; min-height: 36px; cursor: pointer; }
.opt .mv:disabled { opacity: .4; cursor: not-allowed; }
.actions { display: flex; flex-wrap: wrap; justify-content: flex-end; gap: 10px; }
.primary { background: var(--ink); color: var(--paper); border: 0; }
.primary:hover { background: var(--ink); opacity: .9; }
footer { margin-top: 28px; color: var(--soft); font-size: 13px; display: flex; flex-wrap: wrap; gap: 8px 24px; }
.toast { position: fixed; left: 50%; bottom: 24px; transform: translateX(-50%); background: var(--ink); color: var(--paper); padding: 10px 18px; border-radius: 14px; font-size: 14px; opacity: 0; transition: opacity .3s; pointer-events: none; max-width: calc(100vw - 32px); }
.toast.on { opacity: 1; }
.phone { margin-top: 22px; display: flex; flex-wrap: wrap; gap: 18px 28px; align-items: center; }
.phone button { border: 0; background: var(--ink); color: var(--paper); padding: 9px 16px; border-radius: 999px; cursor: pointer; }
.phone button:disabled { opacity: .5; cursor: default; }
.phone canvas { background: #fff; border-radius: 8px; image-rendering: pixelated; }
.phone p { margin: 0; max-width: 46ch; }
.tip { position: fixed; z-index: 60; max-width: min(320px, calc(100vw - 24px)); background: var(--ink); color: var(--paper); padding: 8px 12px; border-radius: 10px; font-size: 13px; font-weight: 500; line-height: 1.4; pointer-events: none; box-shadow: 0 10px 24px -12px rgba(0, 0, 0, .55); }
.sr-tip { position: absolute; width: 1px; height: 1px; margin: -1px; overflow: hidden; clip: rect(0 0 0 0); white-space: nowrap; }
[hidden] { display: none !important; }
@media (prefers-reduced-motion: reduce) { *, .pulse i { animation: none !important; transition: none !important; } }
</style>
</head>
<body>
<header>
  <div class="brand">
    <svg viewBox="0 0 64 64" aria-hidden="true"><rect class="tile" width="64" height="64" rx="15"/><rect x="10" y="17" width="29" height="7" rx="3.5" fill="#F2B230"/><rect x="10" y="28.5" width="19" height="7" rx="3.5" fill="#2BB3A9"/><rect x="10" y="40" width="25" height="7" rx="3.5" fill="#F07B5A"/><rect x="45" y="13" width="7" height="38" rx="3.5" fill="#F4F2EF"/></svg>
    <div><h1>Studio Lock</h1><div class="by">by B7</div><p id="host" data-tip="This computer's name, its processor cores and its memory.">Connecting to this computer...</p></div>
  </div>
  <span class="pulse" id="pulse" data-tip="Green and pulsing: fresh data every few seconds. Red: the last update is old, or the page closed after 30 minutes unused."><i></i><span id="updated">Live</span></span>
  <div class="modes" role="group" aria-label="The person at this computer">
    <button type="button" data-mode="normal" aria-pressed="true" data-tip="Agents share this computer as usual. Switching back to this is typed in your own terminal; the page shows the command.">Share it</button>
    <button type="button" data-mode="using" aria-pressed="false" data-tip="You are using the computer: only light jobs start. Running jobs keep going.">I'm using it</button>
    <button type="button" data-mode="paused" aria-pressed="false" data-tip="Nothing new starts. Running jobs finish on their own.">Pause new jobs</button>
  </div>
  <button type="button" class="glass" id="glass-btn" aria-haspopup="dialog" data-tip="Shows the command that stops every job Studio Lock started. Nothing happens from this button: you confirm by typing a word in your own terminal.">Break the glass</button>
</header>

<div class="banner" id="locked" role="alert" hidden><strong>Locked down: the glass was broken.</strong><span>Nothing new starts. To let agents book jobs again, type this in your own terminal:</span><div class="cmd" data-cmd="restore"></div></div>

<nav aria-label="Views" id="nav"></nav>

<main>
<section data-view="now" aria-label="Now">
  <div class="cards" id="cards">
    <section class="card bench wide" data-card="bench" aria-labelledby="h-bench">
      <h2 id="h-bench" data-tip="How this computer's cores and memory are split between agents right now, with your own share kept free.">The bench <span id="bench-line">How this computer is shared right now.</span></h2>
      <div class="split"><span class="gpu" id="gpu" data-tip="Whether a job has booked the graphics card right now."><i></i><span>Graphics card free</span></span><span class="heat" id="heat" hidden data-tip="How hot this computer runs now, as Windows reports it. Studio Lock only watches it: heat never decides whether a job runs or waits."></span></div>
      <div class="rail-row"><div class="lab">Cores<small id="cores-sub"></small></div><div class="rail" id="rail-cpu" role="img" aria-label="" data-tip="Each color is the cores one agent booked. The striped end is kept free for you. The yellow line is how busy the processor really is."></div><div class="val" id="cpu-val" data-tip="Cores booked by running jobs, and how busy the processor is now."></div></div>
      <div class="rail-row"><div class="lab">Memory<small id="mem-sub"></small></div><div class="rail" id="rail-mem" role="img" aria-label="" data-tip="Each color is the memory one agent booked. The striped end is kept free for you. The yellow line is the memory really in use."></div><div class="val" id="mem-val" data-tip="Memory booked by running jobs, and how much is free now."></div></div>
      <div class="legend"><span><b class="k"></b>Kept free for you</span><span><b class="l"></b>Actually in use right now</span><span>Each color is one agent's booked share</span></div>
    </section>
    <section class="card" data-card="running" aria-labelledby="h-run"><h2 id="h-run" data-tip="Jobs running now: which agent, what they booked and how long is left by their own estimate.">Running <span id="run-n"></span></h2><ul class="tags" id="running"></ul></section>
    <section class="card" data-card="waiting" aria-labelledby="h-wait"><h2 id="h-wait" data-tip="Jobs in line: how long each has waited and why.">Waiting <span id="wait-n"></span></h2><ul class="tags" id="waiting"></ul></section>
    <section class="card" data-card="devices" aria-labelledby="h-dev"><h2 id="h-dev" data-tip="Devices and tools only one job can use at a time, and who holds each one.">Devices and tools</h2><ul class="rows" id="devices"></ul></section>
    <section class="card" data-card="week" aria-labelledby="h-week"><h2 id="h-week" data-tip="Hours each agent used this computer over the last 7 days, with waits and failures.">Last 7 days</h2><div class="wk" id="week"></div></section>
  </div>
</section>

<section data-view="queue" aria-labelledby="h-queue" hidden>
  <div class="card"><h2 id="h-queue" data-tip="Waiting jobs in the order they start. High and Urgent jobs, and jobs that waited over 30 minutes, go first.">The line <span id="queue-n"></span></h2><p class="lede">In the order they start, and why each one waits.</p><p class="note" id="queue-how"></p><div class="split" id="reorder-box" hidden><button type="button" class="btn" id="reorder-ask" data-tip="Shows how to open a page that may reorder the line. Only you can, from your own Studio Lock reorder shortcut or terminal.">Let me reorder</button><span class="note" id="reorder-step" role="status" aria-live="polite"></span></div><ol class="line" id="queue"></ol></div>
</section>

<section data-view="why" aria-labelledby="h-why" hidden>
  <div class="cards">
    <div class="card"><h2 id="h-why" data-tip="What is holding jobs back at this moment.">Right now</h2><ul class="rows" id="why-now"></ul></div>
    <div class="card"><h2 data-tip="Studio Lock's latest decisions: who waited, started, finished, was paused or moved.">Recent decisions <span>newest first</span></h2><ul class="rows" id="why-past"><li class="empty">Loading...</li></ul></div>
  </div>
</section>

<section data-view="cleanup" aria-labelledby="h-clean" hidden>
  <div class="cards">
    <div class="card"><h2 id="h-clean" data-tip="Programs agents started and left running, with the memory they hold. Studio Lock stops nothing here.">Left running</h2><p class="lede">Programs agents left behind, with their memory. Studio Lock stops nothing here: pick what you want gone and do it yourself.</p>
      <div class="split"><button type="button" class="btn" id="leaks-again" data-tip="Check again for programs agents left running.">Look again</button></div><div id="leaks"></div></div>
    <div class="card"><h2 data-tip="Build folders, caches and unused models you could delete yourself.">Space you could get back <span id="disk-free"></span></h2><p class="lede">Build folders, caches and unused models. Nothing is deleted from this page.</p>
      <div class="split"><button type="button" class="btn" id="disk-go" data-tip="Scan for space you could get back. It can take up to a minute and deletes nothing.">Look for space</button><span class="note" id="disk-state" role="status"></span></div><div id="disk"></div></div>
    <div class="card wide"><h2 data-tip="The commands for the items you ticked, to run yourself. This page runs none of them.">For what you picked</h2><p class="lede" id="picked-lede">Pick items above. Their own commands show here, to run in your own terminal.</p><div id="picked"></div></div>
  </div>
</section>
</main>

<section class="card phone" aria-labelledby="h-phone"><div><h2 id="h-phone" data-tip="See Studio Lock in B7 Launcher on your phone, on your own network. Off until you pair a phone.">Phone link</h2><p id="phone-line">Off. Studio Lock opens no port and sends nothing until you pair a phone.</p></div><button type="button" id="pair" data-tip="Turn on Phone link and show a code to scan. You confirm by typing a word in the terminal of a dashboard started with --foreground, or run phone pair there.">Pair a phone</button><canvas id="qr" width="0" height="0" hidden aria-label="QR code to scan with your phone"></canvas><p id="phone-step" aria-live="polite"></p><button type="button" id="not-mine" hidden data-tip="Forget the phone that just paired, so it can't connect any more.">Not my phone? Forget it</button></section>

<footer><span>Studio Lock __VERSION__</span><span>Only this computer can open this page.</span><span>Raw data: /api/status (send the x-studio-token header)</span><span>Plug it into any dashboard: see DASHBOARD.md</span></footer>
<div class="toast" id="toast" role="status" aria-live="polite"></div>
<div id="tips" hidden></div>

<dialog class="danger" id="glass" aria-labelledby="glass-h"><div class="in">
  <h2 id="glass-h">Break the glass</h2>
  <p>This stops every job Studio Lock started, empties the line, and lets nothing new start until you restore. Your own apps, the agents themselves and shared tools are not touched.</p>
  <p><strong>Only you can do this, at your own keyboard.</strong> A web page can't prove a person pressed a button, so this page never does it. Type this in your own terminal:</p>
  <div class="cmd" data-cmd="break-glass"></div>
  <p class="note">It asks you to type a word back to confirm. Later, to let agents book jobs again:</p>
  <div class="cmd" data-cmd="restore"></div>
  <div class="actions"><button type="button" class="btn primary" id="glass-close" data-tip="Close this without doing anything.">Close</button></div>
</div></dialog>

<dialog id="prefs" aria-labelledby="prefs-h"><form class="in" id="prefs-form" method="dialog">
  <h2 id="prefs-h">Customize this page</h2>
  <fieldset><legend>Views, in order</legend><div id="pv"></div></fieldset>
  <fieldset><legend>Cards on Now, in order</legend><div id="pc"></div></fieldset>
  <fieldset><legend>Spacing</legend><div class="opt"><input type="radio" name="density" id="d-roomy" value="roomy"><label for="d-roomy">Roomy</label></div><div class="opt"><input type="radio" name="density" id="d-compact" value="compact"><label for="d-compact">Compact</label></div></fieldset>
  <fieldset><legend>Colors</legend><div class="opt"><input type="radio" name="theme" id="t-system" value="system"><label for="t-system">Follow the system</label></div><div class="opt"><input type="radio" name="theme" id="t-light" value="light"><label for="t-light">Light</label></div><div class="opt"><input type="radio" name="theme" id="t-dark" value="dark"><label for="t-dark">Dark</label></div></fieldset>
  <p class="note">Kept on this computer only, in Studio Lock's own folder.</p>
  <p class="bad" id="prefs-err" role="alert"></p>
  <div class="actions"><button type="button" class="btn" id="prefs-cancel" data-tip="Close without saving.">Cancel</button><button type="submit" class="btn primary" data-tip="Keep these choices for this page, on this computer only.">Save</button></div>
</form></dialog>

<script>
"use strict";
const TOKEN = "__TOKEN__", SESSION = "__SESSION__", CHECK = "__CHECK__";   /* this page's own session and check code: in memory only */
const VIEWS = { now: "Now", queue: "Queue", why: "Why", cleanup: "Cleanup" };
const VIEW_TIPS = { now: "What runs and waits right now, and how the computer is shared.", queue: "The line of waiting jobs in the order they start, and why each waits. The number is how many wait.", why: "What holds jobs back now, and Studio Lock's recent decisions.", cleanup: "Programs agents left running, and disk space you could get back. Nothing is stopped or deleted here." };
const FLOOR = ["now", "running", "waiting"];   /* what runs and who waits can never be hidden */
const CARDS = { bench: "The bench", running: "Running", waiting: "Waiting", devices: "Devices and tools", week: "Last 7 days" };
const PALETTE = ["--o1", "--o2", "--o3", "--o4", "--o5", "--o6", "--o7", "--o8"];
const colorOf = (() => { const seen = new Map(); return (who) => { if (!seen.has(who)) { let h = 0; for (const ch of String(who)) h = (h * 31 + ch.charCodeAt(0)) >>> 0; let i = h % PALETTE.length; const used = new Set(seen.values()); for (let k = 0; k < PALETTE.length && used.has(PALETTE[i]); k++) i = (i + 1) % PALETTE.length; seen.set(who, PALETTE[i]); } return "var(" + seen.get(who) + ")"; }; })();
const $ = (id) => document.getElementById(id);
const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) e.className = cls; if (text != null) e.textContent = text; return e; };
const TYPES = { build: "Build", test: "Tests", capture: "Capture", render: "Render", ai: "AI", install: "Install", other: "Other" };
const mins = (m) => m == null ? "" : m < 1 ? "under a minute" : m < 90 ? Math.round(m) + " min" : (m / 60).toFixed(m < 600 ? 1 : 0) + " h";
const gb = (n) => (n == null ? "?" : (Number.isInteger(n) ? n : n.toFixed(1)) + " GB");
const cap = (t) => t ? String(t).charAt(0).toUpperCase() + String(t).slice(1) : "";
const clock = (t) => { const d = new Date(t); return isNaN(d) ? "" : d.toLocaleTimeString([], { hour: "numeric", minute: "2-digit" }); };
const api = (route, opts) => fetch(route, Object.assign({ cache: "no-store" }, opts || {}, { headers: Object.assign({ "x-studio-token": TOKEN, "x-studio-session": SESSION }, (opts || {}).headers || {}) }));
let lastOk = 0, snap = null, view = SETTINGS.views[0];

function toast(text) { const t = $("toast"); t.textContent = text; t.classList.add("on"); clearTimeout(toast.t); toast.t = setTimeout(() => t.classList.remove("on"), 3200); }
async function copy(text) {
  try { await navigator.clipboard.writeText(text); }
  catch (e) { const t = el("textarea"); t.value = text; t.setAttribute("readonly", ""); t.style.position = "fixed"; t.style.opacity = "0"; document.body.append(t); t.select(); document.execCommand("copy"); t.remove(); }
  toast("Copied. Paste it in your own terminal.");
}
function cmdBox(text, label) {
  const box = el("div", "cmd"), b = el("button", null, "Copy");
  b.type = "button"; b.setAttribute("aria-label", "Copy " + (label || "the command")); b.dataset.tip = "Copy this command, to paste in your own terminal.";
  b.addEventListener("click", () => copy(text));
  box.append(el("code", null, text), b);
  return box;
}
for (const box of document.querySelectorAll("[data-cmd]")) box.replaceWith(cmdBox(CMD + " " + box.dataset.cmd, "the " + box.dataset.cmd + " command"), WHERE ? el("p", "note", WHERE) : "");

/* tooltips: any element with data-tip. Shown on hover and on keyboard focus; screen readers read it through
   aria-describedby. A label added later only needs a data-tip attribute. */
const TIP = el("div", "tip"), tipIds = new Map();
TIP.hidden = true; TIP.setAttribute("aria-hidden", "true");
function tips() {
  for (const x of document.querySelectorAll("[data-tip]")) {
    const text = x.dataset.tip;
    if (!tipIds.has(text)) { const d = el("span", "sr-tip", text); d.id = "tip-" + (tipIds.size + 1); tipIds.set(text, d.id); $("tips").append(d); }
    if (x.getAttribute("aria-describedby") !== tipIds.get(text)) x.setAttribute("aria-describedby", tipIds.get(text));
    if (!x.matches("button, a[href], input, select, textarea, [tabindex]")) x.tabIndex = 0;
  }
}
function showTip(x) {
  (x.closest("dialog[open]") || document.body).append(TIP);
  TIP.textContent = x.dataset.tip; TIP.hidden = false;
  const r = x.getBoundingClientRect(), t = TIP.getBoundingClientRect(), below = r.bottom + 8 + t.height < innerHeight;
  TIP.style.left = Math.max(8, Math.min(innerWidth - t.width - 8, r.left + r.width / 2 - t.width / 2)) + "px";
  TIP.style.top = (below ? r.bottom + 8 : Math.max(8, r.top - t.height - 8)) + "px";
}
const hideTip = () => { TIP.hidden = true; };
document.addEventListener("pointerover", (e) => { const x = e.target.closest && e.target.closest("[data-tip]"); if (x) showTip(x); else hideTip(); });
document.addEventListener("focusin", (e) => { const x = e.target.closest && e.target.closest("[data-tip]"); if (x) showTip(x); else hideTip(); });
document.addEventListener("focusout", hideTip);
document.addEventListener("scroll", hideTip, true);
document.addEventListener("keydown", (e) => { if (e.key === "Escape") hideTip(); });
let tipQueued = false;
new MutationObserver(() => { if (!tipQueued) { tipQueued = true; requestAnimationFrame(() => { tipQueued = false; tips(); }); } }).observe(document.body, { childList: true, subtree: true, attributes: true, attributeFilter: ["data-tip"] });
/* end tooltips */

/* glass: shows the person a command for their own terminal; it calls nothing */
$("glass-btn").addEventListener("click", () => $("glass").showModal());
$("glass-close").addEventListener("click", () => $("glass").close());
/* end glass */

function rail(node, total, keep, parts, liveUsed, unit) {
  node.replaceChildren();
  const all = total + keep;
  let booked = 0;
  for (const p of parts) {
    if (!p.amount) continue;
    booked += p.amount;
    const s = el("div", "seg", p.label);
    s.style.flexBasis = (100 * p.amount / all) + "%"; s.style.background = p.color; s.title = p.label + ": " + unit(p.amount);
    node.append(s);
  }
  const free = Math.max(0, total - booked), f = el("div", "seg free", free ? unit(free) + " free" : "");
  f.style.flexBasis = (100 * free / all) + "%";
  const k = el("div", "seg keep", "Yours");
  k.style.flexBasis = (100 * keep / all) + "%";
  node.append(f, k);
  if (liveUsed != null) {
    const line = el("div", "live-line");
    line.style.left = "calc(" + Math.min(100, 100 * liveUsed / all) + "% - 1px)";
    node.append(line);
  }
  node.setAttribute("aria-label", unit(booked) + " of " + unit(total) + " shared booked, " + unit(keep) + " kept free for you" + (liveUsed != null ? ", " + unit(liveUsed) + " in use now" : ""));
}

function needs(j) { return j.cpu + (j.cpu === 1 ? " core" : " cores") + ", " + gb(j.memory_gb) + (j.gpu ? ", graphics" : "") + (j.resources && j.resources.length ? ", " + j.resources.join(", ") : ""); }
function who(j) { const w = el("div", "who", j.owner), t = el("em", null, TYPES[j.type] || "Other"), ai = el("em", "ai", j.ai || "AI unknown"); t.dataset.tip = "The kind of job. It sets the share a job books until Studio Lock has measured it."; ai.dataset.tip = "The AI agent that runs this job, as Studio Lock recognized it."; w.append(t, ai); return w; }
const whoAi = (r) => r.owner + " (" + (r.ai || "AI unknown") + ")";
function whyText(j) { return j.why ? cap(j.why) + "." : "No reason written down yet: it was refused before this version kept one."; }

function tag(j, waiting) {
  const li = el("li", "tag" + (!waiting && j.late_minutes > 30 ? " late" : ""));
  li.style.setProperty("--c", colorOf(j.owner));
  li.append(who(j), el("p", "what", j.job));
  const meta = el("div", "meta");
  const nd = el("span", null, needs(j)); nd.dataset.tip = "What this job booked: cores, memory, the graphics card and any devices."; meta.append(nd);
  if (waiting) { meta.append(el("span", "when", "waiting " + mins(j.minutes))); li.append(meta, el("p", "d", whyText(j))); return li; }
  const left = (j.expected_minutes || 0) - j.minutes;
  meta.append(el("span", "when", left >= 0 ? "about " + mins(left) + " left" : mins(-left) + " past its estimate"));
  if (j.paused) meta.append(el("span", "bad", "paused, not stopped: " + (j.paused_why || "")));
  if (j.likely_stuck) meta.append(el("span", "bad", "likely stuck (Studio Lock never stops it)"));
  const t = el("div", "time"), i = el("i");
  i.style.width = Math.min(100, 100 * j.minutes / Math.max(1, j.expected_minutes || 1)) + "%";
  t.append(i); li.append(meta, t);
  return li;
}
const list = (node, items, make, empty) => node.replaceChildren(...(items.length ? items.map(make) : [el("li", "empty", empty)]));

function renderNow(s) {
  const m = s.machine, b = s.booked;
  $("bench-line").textContent = s.running.length ? s.running.length + (s.running.length === 1 ? " job is" : " jobs are") + " sharing this computer." : "Nothing is running. The whole bench is free.";
  const byOwner = (key) => { const map = new Map(); for (const j of s.running) map.set(j.owner, (map.get(j.owner) || 0) + (j[key] || 0)); return [...map].map(([o, v]) => ({ label: o, amount: v, color: colorOf(o) })); };
  const liveCores = s.live.cpu_percent == null ? null : m.cores * s.live.cpu_percent / 100;
  const liveMem = s.live.free_memory_gb == null ? null : Math.max(0, m.memory_gb - s.live.free_memory_gb);
  rail($("rail-cpu"), m.budget_cores, m.keep_cores, byOwner("cpu"), liveCores, (n) => Math.round(n) + (Math.round(n) === 1 ? " core" : " cores"));
  rail($("rail-mem"), m.budget_memory_gb, m.keep_memory_gb, byOwner("memory_gb"), liveMem, gb);
  $("cores-sub").textContent = m.budget_cores + " shared";
  $("mem-sub").textContent = gb(m.budget_memory_gb) + " shared";
  $("cpu-val").replaceChildren(b.cores + " booked", el("small", null, s.live.cpu_percent == null ? "" : Math.round(s.live.cpu_percent) + "% busy now"));
  $("mem-val").replaceChildren(gb(b.memory_gb) + " booked", el("small", null, s.live.free_memory_gb == null ? "" : gb(s.live.free_memory_gb) + " free now"));
  const g = $("gpu"), gj = s.running.find((j) => j.gpu);
  g.className = "gpu" + (b.gpu ? " taken" : "");
  g.lastChild.textContent = b.gpu ? "Graphics card: " + (gj ? gj.owner : "taken") : "Graphics card free" + (s.live.gpu_percent ? " (" + Math.round(s.live.gpu_percent) + "% busy)" : "");
  const ht = $("heat"), heat = s.live.heat;
  ht.hidden = !heat; ht.textContent = heat && heat.words ? heat.words : "";
  $("run-n").textContent = s.running.length || "";
  $("wait-n").textContent = s.waiting.length || "";
  list($("running"), s.running, (j) => tag(j, false), "Nothing is running.");
  list($("waiting"), s.waiting, (j) => tag(j, true), "No one is waiting.");
  list($("devices"), s.resources, (d) => {
    const li = el("li"), st = d.down ? ["down", "Down"] : d.held_by ? ["held", whoAi(d.held_by)] : ["free", "Free"];
    const pill = el("span", "s " + st[0], st[1]); pill.dataset.tip = "Free, held by the agent named here, or marked down as broken.";
    li.append(el("span", "n", d.name), pill, el("span", "d", d.down ? d.down : d.held_by ? d.held_by.job : d.note));
    return li;
  }, "No devices or tools yet. Run: " + CMD + " detect --write");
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
}

const reduce = matchMedia("(prefers-reduced-motion: reduce)"), qrows = new Map();
let drag = null, busy = false, sendT = 0;
function flip(items, mutate) {   /* FLIP: first and last positions, then a glide on transform only */
  const first = new Map(items.map((li) => [li, li.getBoundingClientRect().top]));
  mutate();
  if (!reduce.matches) {
    for (const [li, top] of first) { const d = top - li.getBoundingClientRect().top; if (d && li.isConnected) { li.style.transition = "none"; li.style.transform = "translateY(" + d + "px)"; } }
    document.body.offsetHeight;
  }
  for (const li of first.keys()) { li.style.transition = ""; li.style.transform = ""; }
}
const DOTS = '<svg viewBox="0 0 10 16" width="10" height="16" aria-hidden="true" fill="currentColor"><circle cx="2" cy="2" r="1.6"/><circle cx="8" cy="2" r="1.6"/><circle cx="2" cy="8" r="1.6"/><circle cx="8" cy="8" r="1.6"/><circle cx="2" cy="14" r="1.6"/><circle cx="8" cy="14" r="1.6"/></svg>';
function qrow(key) {
  const li = el("li"), grip = el("button", "grip"), up = el("button", null, "↑"), down = el("button", null, "↓"), tools = el("div", "tools");
  li.dataset.key = key; grip.type = up.type = down.type = "button"; grip.innerHTML = DOTS;
  grip.dataset.tip = "Drag to move this job in the line, or use the arrow keys."; up.dataset.tip = "Move up one place in the line."; down.dataset.tip = "Move down one place in the line.";
  grip.addEventListener("pointerdown", (e) => startDrag(e, li, grip));
  grip.addEventListener("pointermove", (e) => { if (drag && drag.li === li) { drag.y = e.clientY; moveDrag(); } });
  grip.addEventListener("pointerup", () => endDrag(true));
  grip.addEventListener("pointercancel", () => endDrag(false));
  grip.addEventListener("keydown", (e) => { if (e.key === "ArrowUp" || e.key === "ArrowDown") { e.preventDefault(); step(li, e.key === "ArrowUp" ? -1 : 1, grip); } });
  up.addEventListener("click", () => step(li, -1, up));
  down.addEventListener("click", () => step(li, 1, down));
  tools.append(up, down);
  const pos = el("div", "pos"); pos.dataset.tip = "Its place in the line.";
  li.append(grip, pos, el("div", "qbody"), tools);
  qrows.set(key, li);
  return li;
}
function renumber() {
  const items = [...$("queue").children], can = !!(snap && snap.dashboard && snap.dashboard.reorder);
  items.forEach((li, i) => { li.children[1].textContent = "#" + (i + 1); li.children[0].disabled = !can; li.children[3].children[0].disabled = !can || !i; li.children[3].children[1].disabled = !can || i === items.length - 1; });
}
function renderQueue(s) {
  const ol = $("queue"), can = s.dashboard && s.dashboard.reorder;
  $("queue-n").textContent = s.waiting.length ? s.waiting.length + " waiting" : "";
  $("reorder-box").hidden = can || (!s.waiting.length && !CHECK);
  if (CHECK && !can && !$("reorder-step").textContent) showCheck();
  $("queue-how").textContent = !s.waiting.length ? "" : !can ? "Only you can reorder the line: see Let me reorder." : s.priorities.mode === "auto" ? "Drag a job by its handle, or use its arrows. In Auto a move is a nudge: Studio Lock puts it ahead and learns from it." : "Drag a job by its handle, or use its arrows. In My order your order is the line.";
  if (drag || busy) return;
  if (!s.waiting.length) { qrows.clear(); ol.replaceChildren(el("li", "empty", "No one is waiting. New jobs start right away when there is room.")); return; }
  const keep = new Set(s.waiting.map((j) => j.name));
  for (const [k, li] of qrows) if (!keep.has(k)) { li.remove(); qrows.delete(k); }
  for (const x of ol.querySelectorAll(".empty")) x.remove();
  flip([...qrows.values()], () => s.waiting.forEach((j, i) => {
    const li = qrows.get(j.name) || qrow(j.name), [grip, , body, tools] = li.children, name = j.owner + "'s " + j.job;
    li.style.setProperty("--c", colorOf(j.owner));
    grip.setAttribute("aria-label", "Drag " + name + " to reorder (or arrow keys)");
    tools.children[0].setAttribute("aria-label", "Move " + name + " up"); tools.children[1].setAttribute("aria-label", "Move " + name + " down");
    const top = who(j), p = el("div", "because"), meta = el("div", "meta");
    top.append(el("span", "what", j.job)); p.append(el("b", null, "Why it waits: "), whyText(j));
    meta.append(el("span", null, "waiting " + mins(j.minutes)), el("span", null, "needs " + needs(j)));
    if (j.lane === "overnight") meta.append(el("span", null, "overnight lane"));
    if (j.priority) meta.append(el("span", null, "priority: " + j.priority));
    body.replaceChildren(top, p, meta);
    if (ol.children[i] !== li) ol.insertBefore(li, ol.children[i] || null);
  }));
  renumber();
}
function step(li, dir, focus) {
  const ol = $("queue"), items = [...ol.children], j = items.indexOf(li) + dir;
  if (j < 0 || j >= items.length || drag) return;
  flip(items, () => ol.insertBefore(li, dir < 0 ? items[j] : items[j].nextSibling));
  renumber(); focus.focus(); send(li.dataset.key);
}
function startDrag(e, li, grip) {
  if (e.button > 0 || grip.disabled || drag) return;
  e.preventDefault(); grip.setPointerCapture(e.pointerId);
  const items = [...$("queue").children], rects = items.map((x) => x.getBoundingClientRect()), from = items.indexOf(li);
  drag = { li, items, rects, from, to: from, y0: e.clientY, y: e.clientY, s0: scrollY, h: rects[from].height + (items.length > 1 ? rects[1].top - rects[0].bottom : 12) };
  li.classList.add("lift"); $("queue").classList.add("dragging");
  requestAnimationFrame(edgeScroll);
}
function moveDrag() {
  const d = drag, dy = d.y - d.y0 + scrollY - d.s0, mid = d.rects[d.from].top + d.rects[d.from].height / 2 + dy;
  d.li.style.transform = "translateY(" + dy + "px) scale(1.02)";
  d.to = d.from;
  d.rects.forEach((r, i) => { const c = r.top + r.height / 2; if (i < d.from && mid < c) d.to = Math.min(d.to, i); if (i > d.from && mid > c) d.to = Math.max(d.to, i); });
  d.items.forEach((x, i) => { if (x !== d.li) { const off = d.from < i && i <= d.to ? -d.h : d.to <= i && i < d.from ? d.h : 0; x.style.transform = off ? "translateY(" + off + "px)" : ""; } });
}
function edgeScroll() {   /* near the top or bottom of the window, the page scrolls on its own */
  if (!drag) return;
  const y = drag.y, v = y < 70 ? (y - 70) / 4 : y > innerHeight - 70 ? (y - innerHeight + 70) / 4 : 0;
  if (v) { scrollBy(0, v); moveDrag(); }
  requestAnimationFrame(edgeScroll);
}
function endDrag(ok) {
  const d = drag; if (!d) return;
  drag = null; $("queue").classList.remove("dragging");
  const moved = ok && d.to !== d.from;
  flip(d.items, () => { for (const x of d.items) { x.style.transition = "none"; x.style.transform = ""; } d.li.classList.remove("lift"); if (moved) $("queue").insertBefore(d.li, d.to < d.from ? d.items[d.to] : d.items[d.to].nextSibling); });
  renumber();
  if (moved) send(d.li.dataset.key);
}
document.addEventListener("keydown", (e) => { if (e.key === "Escape" && drag) endDrag(false); });
function send(moved) {   /* one request after the person stops moving things */
  busy = true; clearTimeout(sendT); send.moved = moved;
  sendT = setTimeout(async () => { await order([...$("queue").children].map((li) => li.dataset.key), send.moved, false); busy = false; tick(); }, 700);
}
async function order(keys, moved, again) {
  try {
    const r = await api("/api/order", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ keys, moved }) });
    const got = await r.json().catch(() => ({}));
    if (!r.ok && got.line && !again && got.line.includes(moved)) {   /* the line moved meanwhile: the same move on the fresh line, once */
      const i = keys.indexOf(moved), k = got.line.filter((x) => x !== moved), prev = k.indexOf(keys[i - 1]), next = k.indexOf(keys[i + 1]);
      const at = prev >= 0 ? prev + 1 : next >= 0 ? next : -1;
      if (at >= 0) { k.splice(at, 0, moved); return order(k, moved, true); }
    }
    toast(r.ok ? got.done : got.error === "person" ? "To reorder, open Studio Lock reorder (see Let me reorder)." : cap(got.error || "that didn't work") + ".");
  } catch (e) { toast("That didn't work. Is Studio Lock still running?"); }
}

/* reordering: only the person's own reorder launch can let a page do it. That launch's console asks for the check
   code this page shows; this button only says how */
$("reorder-ask").addEventListener("click", () => {
  const step = $("reorder-step");
  if (CHECK) return showCheck();
  step.textContent = step.textContent ? "" : "Open \"Studio Lock reorder\" from your Start menu, Applications or apps menu, or type " + CMD + " dashboard --open --reorder in your own terminal. It opens a page that shows two words; type them into that window.";
});
function showCheck() {
  const step = $("reorder-step");
  step.replaceChildren("To reorder, type this into the Studio Lock window: ", el("strong", null, CHECK), ". Only type it into a window you opened yourself, and don't reload this page.");
}

function row(text, detail, when, cls) {
  const li = el("li"); li.append(el("span", "n" + (cls ? " " + cls : ""), text), el("span", "when-t", when || ""));
  if (detail) li.append(el("span", "d", detail));
  return li;
}
function renderWhyNow(s) {
  const out = [];
  if (s.lockdown) out.push(row("Locked down", "The glass was broken. Nothing new starts until you restore.", clock(s.lockdown.since), "bad"));
  if (s.mode && s.mode.mode === "using") out.push(row("You are using the computer", "Only light jobs start until you share it again."));
  if (s.mode && s.mode.mode === "paused") out.push(row("New jobs are paused", "Running jobs finish; nothing new starts."));
  if (s.guard && (s.guard.level === "tight" || s.guard.level === "critical")) out.push(row("Memory is " + s.guard.level, cap(s.guard.why) + ". New jobs wait; running ones go on.", "", "bad"));
  for (const j of s.running) {
    if (j.paused) out.push(row(whoAi(j) + "'s \"" + j.job + "\" is paused, not stopped", cap(j.paused_why) + ". It resumes by itself."));
    if (j.likely_stuck) out.push(row(whoAi(j) + "'s \"" + j.job + "\" looks stuck", "Almost no processor for " + j.likely_stuck.idle_minutes + " min, often an agent waiting on a question. Studio Lock never stops it."));
  }
  for (const j of s.waiting) out.push(row(whoAi(j) + "'s \"" + j.job + "\" waits (#" + j.position + ")", whyText(j), "for " + mins(j.minutes)));
  list($("why-now"), out, (x) => x, "Nothing is held back. Jobs start as soon as they ask.");
}
const PAST = {
  busy: (r) => [whoAi(r) + "'s \"" + r.job + "\" had to wait", r.why],
  claimed: (r) => [whoAi(r) + "'s \"" + r.job + "\" started", r.waited_minutes ? "after waiting " + mins(r.waited_minutes) : ""],
  released: (r) => r.why === "break_glass" ? [whoAi(r) + "'s \"" + r.job + "\" was stopped", "the glass was broken"] : [whoAi(r) + "'s \"" + r.job + "\" " + (r.outcome === "failed" ? "failed" : r.outcome === "stopped" ? "was stopped" : "finished"), [r.held_minutes != null ? "ran " + mins(r.held_minutes) : "", r.outcome === "failed" ? r.why : ""].filter(Boolean).join("; ")],
  guard_pause: (r) => [whoAi(r) + "'s \"" + r.job + "\" was paused, not stopped", r.why],
  priority_pause: (r) => [whoAi(r) + "'s \"" + r.job + "\" was paused so a more urgent job could start", r.why],
  cleanup: (r) => ["Studio Lock stopped " + (r.program || "a program") + " that " + (r.owner || "a job") + "'s job left behind", r.why],
  mode: (r) => ["The mode became " + ({ normal: "Share it", using: "I'm using it", paused: "Pause new jobs" }[r.mode] || r.mode), r.by ? "by " + r.by : ""],
  break_glass: (r) => ["The glass was broken", (r.stopped || 0) + " jobs stopped"],
  restore: () => ["Restored: agents may book jobs again", ""],
  reorder: (r) => [whoAi(r) + "'s \"" + r.job + "\" was " + (r.why || "moved by you"), "on the dashboard"],
  down: (r) => [r.resource + " was marked down", r.why],
  up: (r) => [r.resource + " is working again", ""],
  ticket_canceled: (r) => [whoAi(r) + "'s \"" + r.job + "\" was canceled", ""],
};
async function loadWhy() {
  try {
    const r = await api("/api/why"); if (!r.ok) throw new Error(r.status);
    const rows = (await r.json()).decisions;
    list($("why-past"), rows, (x) => { const [t, d] = (PAST[x.kind] || (() => [x.kind, x.why]))(x); return row(t, d ? cap(d) : "", clock(x.time)); }, "Nothing decided in the last three days.");
  } catch (e) { /* the next look tries again */ }
}

const picked = new Map();
function pickList(node, items, make, empty) {
  node.replaceChildren();
  if (!items.length) { node.append(el("p", "empty", empty)); return; }
  for (const x of items) {
    const [key, title, size, detail, todo] = make(x), lab = el("label", "pick"), box = el("input");
    box.type = "checkbox"; box.checked = picked.has(key);
    box.addEventListener("change", () => { if (box.checked) picked.set(key, [title, todo]); else picked.delete(key); renderPicked(); });
    lab.append(box, el("span", "n", title), el("span", "s", size), el("span", "d", detail));
    node.append(lab);
  }
}
function renderPicked() {
  const out = $("picked"); out.replaceChildren();
  $("picked-lede").textContent = picked.size ? "Run these yourself, in your own terminal or the program's own window. This page runs none of them." : "Pick items above. Their own commands show here, to run in your own terminal.";
  const cmds = [];
  for (const [title, todo] of picked.values()) { if (todo.cmd) cmds.push(todo.cmd); else out.append(el("p", "note", title + ": " + todo.text)); }
  if (cmds.length) out.prepend(cmdBox(cmds.join("\n"), "the picked commands"));
}
async function loadCleanup(disk) {
  if (disk) { $("disk-go").disabled = true; $("disk-state").textContent = "Looking. This can take up to a minute..."; }
  try {
    const r = await api("/api/cleanup" + (disk ? "?disk=1" : "")); if (!r.ok) throw new Error(r.status);
    const c = await r.json();
    pickList($("leaks"), c.leaks, (x) => ["p" + x.pid, x.what, x.memory_gb ? gb(x.memory_gb) : "", cap(x.class) + ", process " + x.pid + ": " + x.note, { text: "end process " + x.pid + " (" + x.note + ")" }], "Nothing left running that Studio Lock can see.");
    if (c.disk) {
      const items = (c.disk.items || []).filter((x) => x.kind !== "note");
      $("disk-free").textContent = c.disk.free_gb != null ? gb(c.disk.free_gb) + " free" : "";
      $("disk-state").textContent = items.length ? "Biggest first." : "";
      pickList($("disk"), items, (x) => ["d" + x.path, x.path, (x.complete ? "" : "over ") + gb(x.gb), cap(x.kind) + (x.note ? ": " + x.note : ""), x.command ? { cmd: x.command } : { text: "delete it yourself if nothing needs it" }], "Nothing found to reclaim.");
    }
  } catch (e) { if (disk) $("disk-state").textContent = "That didn't work. Is Studio Lock still running?"; }
  if (disk) $("disk-go").disabled = false;
}
$("leaks-again").addEventListener("click", () => loadCleanup(false));
$("disk-go").addEventListener("click", () => loadCleanup(true));

function render(s) {
  snap = s;
  $("host").textContent = s.host + ": " + s.machine.cores + " cores, " + gb(s.machine.memory_gb);
  $("locked").hidden = !s.lockdown;
  for (const b of document.querySelectorAll("nav .v b")) b.textContent = b.parentNode.dataset.v === "queue" && s.waiting.length ? s.waiting.length : "";
  for (const btn of document.querySelectorAll(".modes button")) btn.setAttribute("aria-pressed", String(btn.dataset.mode === s.mode.mode));
  if (view === "now") renderNow(s); else if (view === "queue") renderQueue(s); else if (view === "why") renderWhyNow(s);
}
let gone = false;
async function tick() {
  try {
    const r = await api("/api/status"); if (!r.ok) throw new Error(r.status);
    render(await r.json()); lastOk = Date.now(); gone = false;
  } catch (e) { gone = e instanceof TypeError; /* keep the last picture; the pulse shows it's stale */ }
  const age = (Date.now() - lastOk) / 1000;
  $("pulse").className = "pulse" + (age > 15 ? " stale" : "");
  $("updated").textContent = lastOk ? (age > 15 ? (gone ? "Closed: open Studio Lock again" : "Last update " + Math.round(age) + " s ago") : "Live") : "Waiting for data";
}

function show(v) {
  view = v;
  for (const b of document.querySelectorAll("nav .v")) b.setAttribute("aria-pressed", String(b.dataset.v === v));
  for (const sec of document.querySelectorAll("[data-view]")) sec.hidden = sec.dataset.view !== v;
  if (snap) render(snap);
  if (v === "why") loadWhy();
  if (v === "cleanup") loadCleanup(false);
}
function layout() {
  const nav = $("nav"); nav.replaceChildren();
  for (const v of SETTINGS.views) { const b = el("button", "v", VIEWS[v]); b.type = "button"; b.dataset.v = v; b.dataset.tip = VIEW_TIPS[v]; b.append(el("b")); b.addEventListener("click", () => show(v)); nav.append(b); }
  const gear = el("button", "btn gear", "Customize"); gear.type = "button"; gear.dataset.tip = "Pick which views and cards show, their order, the spacing and the colors."; gear.setAttribute("aria-haspopup", "dialog"); gear.addEventListener("click", openPrefs); nav.append(gear);
  const cards = $("cards");
  for (const c of cards.querySelectorAll("[data-card]")) c.hidden = !SETTINGS.cards.includes(c.dataset.card);
  for (const id of SETTINGS.cards) cards.append(cards.querySelector('[data-card="' + id + '"]'));
  paint();
  show(SETTINGS.views.includes(view) ? view : SETTINGS.views[0]);
}

let draft = null;
function orderList(node, names, key) {
  node.replaceChildren();
  const all = draft[key].concat(Object.keys(names).filter((k) => !draft[key].includes(k)));
  all.forEach((k, i) => {
    const d = el("div", "opt"), box = el("input"), lab = el("label", null, names[k]);
    box.type = "checkbox"; box.id = key + "-" + k; box.checked = draft[key].includes(k); lab.htmlFor = box.id;
    if (FLOOR.includes(k)) { box.disabled = box.checked = true; lab.textContent += " (always shown)"; }
    box.addEventListener("change", () => { draft[key] = all.filter((x) => x === k ? box.checked : draft[key].includes(x)); orderList(node, names, key); $(box.id).focus(); });
    d.append(box, lab);
    for (const [dir, sign] of [["up", -1], ["down", 1]]) {
      const b = el("button", "mv", dir === "up" ? "↑" : "↓"); b.type = "button";
      b.setAttribute("aria-label", "Move " + names[k] + " " + dir); b.dataset.tip = "Move " + names[k] + " " + dir + " in the order."; b.disabled = !all[i + sign];
      b.addEventListener("click", () => { const a = all.slice(); [a[i], a[i + sign]] = [a[i + sign], a[i]]; draft[key] = a.filter((x) => draft[key].includes(x)); orderList(node, names, key); const m = node.querySelectorAll(".mv"), j = 2 * (i + sign); (m[j + (sign < 0 ? 0 : 1)].disabled ? m[j + (sign < 0 ? 1 : 0)] : m[j + (sign < 0 ? 0 : 1)]).focus(); });
      d.append(b);
    }
    node.append(d);
  });
}
function openPrefs() {
  draft = JSON.parse(JSON.stringify(SETTINGS));
  orderList($("pv"), VIEWS, "views"); orderList($("pc"), CARDS, "cards");
  $("d-" + draft.density).checked = true; $("t-" + draft.theme).checked = true; $("prefs-err").textContent = "";
  $("prefs").showModal();
}
$("prefs-cancel").addEventListener("click", () => $("prefs").close());
$("prefs-form").addEventListener("submit", async (ev) => {
  ev.preventDefault();
  const f = $("prefs-form");
  const body = { views: draft.views, cards: draft.cards, density: f.density.value, theme: f.theme.value };
  if (!body.views.length) { $("prefs-err").textContent = "Keep at least one view."; return; }
  try {
    const r = await api("/api/settings", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify(body) });
    if (r.status === 403) { $("prefs-err").textContent = "To change these, open Studio Lock reorder (see Let me reorder on the Queue view)."; return; }
    if (!r.ok) throw new Error(r.status);
    Object.assign(SETTINGS, await r.json()); layout(); $("prefs").close(); toast("Saved on this computer.");
  } catch (e) { $("prefs-err").textContent = "Not saved. Is Studio Lock still running?"; }
});

for (const btn of document.querySelectorAll(".modes button")) btn.addEventListener("click", async () => {
  const mode = btn.dataset.mode;
  try {
    const r = await api("/api/mode", { method: "POST", headers: { "content-type": "application/json" }, body: JSON.stringify({ mode }) });
    const why = r.ok ? null : await r.json().catch(() => null);
    toast(r.ok ? { normal: "Agents share the computer again.", using: "Only light jobs start while you use it.", paused: "No new jobs start. Running jobs finish." }[mode]
      : why && why.error === "loosen" ? "Only you can give agents more room: type " + CMD + " mode " + mode + " in your own terminal."
      : r.status === 409 ? "The glass is broken. Type " + CMD + " restore in your own terminal." : "That didn't work. Is Studio Lock still running?");
  } catch (e) { toast("That didn't work. Is Studio Lock still running?"); }
  tick();
});
function drawQr(rows) {
  const c = $("qr");
  if (!rows) { c.hidden = true; return; }
  const n = rows.length + 8, scale = Math.max(3, Math.floor(240 / n));
  c.width = c.height = n * scale;
  const g = c.getContext("2d");
  g.fillStyle = "#fff"; g.fillRect(0, 0, c.width, c.height); g.fillStyle = "#000";
  rows.forEach((r, y) => { for (let x = 0; x < r.length; x++) if (r[x] === "1") g.fillRect((x + 4) * scale, (y + 4) * scale, scale, scale); });
  c.hidden = false;
}

let phoneTimer = null, pairSession = null, pairTag = null, pairedDevice = null;   // kept only in this page
function showPhone(p) {
  if (!p) return;
  $("phone-line").textContent = p.support ? p.support + "." : p.on ? "On: answering " + p.phones + (p.phones === 1 ? " paired phone" : " paired phones") + " on your own network, encrypted." : "Off. Studio Lock opens no port and sends nothing until you pair a phone.";
  const st = (p.pairing || {}).state;
  drawQr(st === "ready" ? p.pairing.qr : null);
  $("pair").disabled = st === "asking" || st === "ready";
  $("phone-step").textContent = ({
    asking: "Look at the terminal where you started the dashboard and type the word it shows" + (pairTag ? " (its question names this page: " + pairTag + ")" : "") + ". The code appears here only after that.",
    canceled: "Canceled: two requests to pair came at once. Click Pair a phone to start again.",
    ready: p.pairing.qr ? "Scan this in B7 Launcher (Connect to Studio Lock). It works once, for 10 minutes." : "A phone is pairing now.",
    paired: "Paired: " + (p.pairing.name || "a phone") + ", just now.",
    forgotten: "Forgotten. That phone can't connect any more.",
    expired: "The code expired unused. Pair a phone again for a new one.",
    refused: "Not paired: " + ((p.pairing || {}).why || "the terminal said no") + ".",
  })[st] || "";
  pairedDevice = st === "paired" ? p.pairing.device : null;
  $("not-mine").hidden = !pairedDevice;
  clearTimeout(phoneTimer);
  if (st === "asking" || st === "ready") phoneTimer = setTimeout(pollPhone, 1500);
}
async function pollPhone() {
  const h = { "x-studio-token": TOKEN }; if (pairSession) h["x-studio-pairing"] = pairSession;
  try { const r = await fetch("/api/phone", { cache: "no-store", headers: h }); if (r.ok) showPhone(await r.json()); } catch (e) { /* try again on the next tick */ }
}
$("pair").addEventListener("click", async () => {
  try { const r = await fetch("/api/phone/pair", { method: "POST", headers: { "content-type": "application/json", "x-studio-token": TOKEN }, body: "{}" }); const p = await r.json(); pairSession = p.session || null; pairTag = p.tag || null; showPhone(p); } catch (e) { /* the dashboard is gone */ }
});
$("not-mine").addEventListener("click", async () => {
  if (!pairedDevice) return;
  try { await fetch("/api/phone/forget", { method: "POST", headers: { "content-type": "application/json", "x-studio-token": TOKEN }, body: JSON.stringify({ device: pairedDevice }) }); } catch (e) { /* the dashboard is gone */ }
  pollPhone();
});
pollPhone();

layout();
tips();
tick();
let n = 0;
let hid = 0;
setInterval(() => { if (document.hidden) { if (++hid % 75 === 0) api("/api/alive").catch(() => {}); return; } tick(); if (view === "why" && ++n % 4 === 0) loadWhy(); }, 4000);   // a tab in the background asks only every 5 minutes, to keep its page open
document.addEventListener("visibilitychange", () => { if (!document.hidden) tick(); });
</script>
</body>
</html>
"""

if __name__ == "__main__":
    lean_start(sys.argv[1:])
    restartable(sys.argv[1:])
    sys.exit(main_quiet_pipe())
