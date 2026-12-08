#!/usr/bin/env python3
"""Studio Lock: a sign-out sheet for the shared tools and devices on one computer.

When several AI agents (or people, or scripts) work on one machine, they share things that only
one of them should use at a time: the graphics card, a heavy app, a local AI model, a device
plugged in for testing. Studio Lock gives each of those a sign-out slip. Before using one, an agent checks it;
if it's free, the agent signs it out; when the job ends, the agent signs it back in. Nobody gets
interrupted, and nobody waits forever on a job that crashed.

One file, standard library only, Python 3.8 or newer, Windows, macOS and Linux.

  python studio_lock.py status [RESOURCE ...] [--json]
  python studio_lock.py run RESOURCE [RESOURCE ...] --owner NAME --job TEXT --minutes N -- COMMAND ...
  python studio_lock.py claim RESOURCE [RESOURCE ...] --owner NAME --job TEXT --minutes N [--pid PID]
  python studio_lock.py release RESOURCE [RESOURCE ...] --owner NAME     (or: release --all --owner NAME)
  python studio_lock.py detect [--write]       find shared tools and devices on this computer
  python studio_lock.py add NAME [--process WORD ...] [--note TEXT] [--adb-serial SERIAL]
  python studio_lock.py init

See README.md for the full guide. MIT License.
"""
import argparse
import datetime
import json
import os
import re
import shutil
import socket
import subprocess
import sys
import time

__version__ = "1.1.0"

DEFAULTS = {
    "auto_detect": True,    # add newly found tools and devices to the config on every command
    "wait_seconds": 60,     # how often a waiting claim checks again
    "grace_minutes": 60,    # a slip older than expected_minutes plus this is stale
    "resources": {},        # name -> {"processes": [words], "note": text}
}

# Placeholders only. Replace them with your own resources and the process names that use them.
EXAMPLE_CONFIG = {
    "auto_detect": True,
    "wait_seconds": 60,
    "grace_minutes": 60,
    "resources": {
        "gpu": {
            "note": "Example: anything that loads the graphics card for more than a minute.",
            "processes": ["replace-with-a-process-name", "another-process-name"],
        },
        "render-app": {
            "note": "Example: a desktop app that should only run one job at a time.",
            "processes": ["replace-with-the-app-process-name"],
        },
        "test-device": {"note": "Example: a phone or tablet plugged in for testing. No process words needed."},
    },
}

# Common tools that should run one job at a time. Detection looks for the command on PATH, a running
# process, or a usual install folder. Add your own with the `add` command; edit this list freely.
CATALOG = [
    {"name": "comfyui", "note": "ComfyUI image and video workflows.",
     "processes": ["comfyui"], "commands": ["comfy"], "folders": ["~/ComfyUI", "~/comfyui"]},
    {"name": "ollama", "note": "Ollama local language models.",
     "processes": ["ollama"], "commands": ["ollama"]},
    {"name": "lm-studio", "note": "LM Studio local language models.",
     "processes": ["lm studio", "lmstudio", "lms server"], "commands": ["lms"]},
    {"name": "llama-cpp", "note": "llama.cpp server.",
     "processes": ["llama-server"], "commands": ["llama-server"]},
    {"name": "sd-webui", "note": "Stable Diffusion web UI (Automatic1111, Forge).",
     "processes": ["stable-diffusion-webui", "stable-diffusion-webui-forge"],
     "folders": ["~/stable-diffusion-webui", "~/stable-diffusion-webui-forge"]},
    {"name": "invokeai", "note": "InvokeAI.", "processes": ["invokeai"], "commands": ["invokeai-web"]},
    {"name": "blender", "note": "Blender renders and bakes.", "processes": ["blender"], "commands": ["blender"]},
    {"name": "davinci-resolve", "note": "DaVinci Resolve renders.", "processes": ["resolve.exe", "davinci resolve", "/resolve/bin/resolve"]},
    {"name": "godot", "note": "Godot exports and headless runs.", "processes": ["godot"], "commands": ["godot"]},
    {"name": "unity", "note": "Unity editor builds.", "processes": ["unity.exe", "/unity "]},
    {"name": "unreal", "note": "Unreal Editor builds.", "processes": ["unrealeditor"]},
]

NAME_OK = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,63}$")


# ---------------------------------------------------------------- setup

def home_dir():
    return os.path.abspath(os.path.expanduser(os.environ.get("STUDIO_LOCK_HOME", "~/.studio-lock")))


def lock_dir():
    return os.path.join(home_dir(), "locks")


def config_path(explicit=None):
    if explicit:
        return explicit
    if os.environ.get("STUDIO_LOCK_CONFIG"):
        return os.environ["STUDIO_LOCK_CONFIG"]
    return os.path.join(home_dir(), "config.json")


def load_config(path):
    cfg = dict(DEFAULTS)
    try:
        with open(path, encoding="utf-8") as f:
            cfg.update(json.load(f))
    except FileNotFoundError:
        pass
    except ValueError as e:
        sys.exit("studio_lock: %s is not valid JSON (%s)" % (path, e))
    return cfg


def now():
    return datetime.datetime.now().astimezone()


def check_name(name):
    if not NAME_OK.match(name):
        sys.exit("studio_lock: %r is not a valid resource name (letters, numbers, dot, dash, underscore)" % name)
    return name


def slip_path(resource):
    return os.path.join(lock_dir(), resource + ".lock")


# ---------------------------------------------------------------- processes

def pid_alive(pid):
    """True if a process with this id is running on this computer."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if pid <= 0:
        return False
    if os.name == "nt":
        import ctypes
        k = ctypes.windll.kernel32
        h = k.OpenProcess(0x1000, False, pid)  # PROCESS_QUERY_LIMITED_INFORMATION
        if not h:
            return False
        code = ctypes.c_ulong()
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


def list_processes():
    """[(pid, parent pid, name and command line)] for every process, or [] if the list can't be read."""
    try:
        if os.name == "nt":
            ps = ("Get-CimInstance Win32_Process | ForEach-Object "
                  "{ \"$($_.ProcessId)`t$($_.ParentProcessId)`t$($_.Name) $($_.CommandLine)\" }")
            out = subprocess.run(["powershell", "-NoProfile", "-Command", ps],
                                 capture_output=True, text=True, timeout=60).stdout
            rows = [line.split("\t", 2) for line in out.splitlines()]
        else:
            out = subprocess.run(["ps", "-eo", "pid=,ppid=,args="],
                                 capture_output=True, text=True, timeout=60).stdout
            rows = [line.strip().split(None, 2) for line in out.splitlines()]
    except (OSError, subprocess.TimeoutExpired):
        return []
    procs = []
    for r in rows:
        if len(r) == 3 and r[0].strip().isdigit() and r[1].strip().isdigit():
            procs.append((int(r[0]), int(r[1]), r[2]))
    return procs


def untracked_users(words, skip_pid=None):
    """Running processes that match a resource's words, other than this tool and skip_pid's process tree."""
    if not words:
        return []
    procs = list_processes()
    skip = {os.getpid(), os.getppid()}
    if skip_pid:
        skip.add(int(skip_pid))
    grew = True
    while grew:  # children of anything skipped
        grew = False
        for pid, ppid, _ in procs:
            if ppid in skip and pid not in skip:
                skip.add(pid)
                grew = True
    found = []
    for pid, _, text in procs:
        low = text.lower()
        if pid in skip or "studio_lock" in low:
            continue
        if any(w.lower() in low for w in words):
            found.append("%d %s" % (pid, text.split()[0] if text.split() else "?"))
    return found


# ---------------------------------------------------------------- detection

def adb_devices():
    """[(serial, model)] for Android devices connected over USB or Wi-Fi debugging, if adb is installed."""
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
    """[udid] for iPhones and iPads, if libimobiledevice is installed."""
    if not shutil.which("idevice_id"):
        return []
    try:
        out = subprocess.run(["idevice_id", "-l"], capture_output=True, text=True, timeout=30).stdout
    except (OSError, subprocess.TimeoutExpired):
        return []
    return [line.strip() for line in out.splitlines() if line.strip()]


def slug(text):
    text = re.sub(r"[^A-Za-z0-9]+", "-", text.lower()).strip("-")
    return text[:40] or "device"


def detect():
    """Resources found on this computer right now: {name: entry}. Every entry is marked auto."""
    procs = " ".join(p[2].lower() for p in list_processes())
    found = {}
    tool_words = []
    for t in CATALOG:
        hit = any(shutil.which(c) for c in t.get("commands", []))
        hit = hit or any(w.lower() in procs for w in t.get("processes", []))
        hit = hit or any(os.path.isdir(os.path.expanduser(d)) for d in t.get("folders", []))
        if hit:
            found[t["name"]] = {"note": t["note"], "processes": list(t["processes"]), "auto": True}
            tool_words += t["processes"]
    if tool_words:
        found["gpu"] = {"note": "The graphics card: any heavy local AI or render job.",
                        "processes": sorted(set(tool_words)), "auto": True}
    for serial, model in adb_devices():
        name = "phone-" + slug(model or serial)
        found[name] = {"note": "Android device over adb (%s)." % (model or serial), "adb_serial": serial, "auto": True}
    for udid in ios_devices():
        found["ios-" + slug(udid[-8:])] = {"note": "iPhone or iPad (%s)." % udid, "ios_udid": udid, "auto": True}
    return found


def save_config(path, data):
    """Write the config in one step, so a reader never sees half a file."""
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    tmp = path + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(data, f, indent=2)
    os.replace(tmp, path)


def raw_config(path):
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return {"auto_detect": True, "wait_seconds": DEFAULTS["wait_seconds"],
                "grace_minutes": DEFAULTS["grace_minutes"], "resources": {}}


def merge_detected(path, quiet=False):
    """Add newly found tools and devices to the config. Never removes anything and never changes an
    entry you wrote yourself; entries it added itself (marked "auto") get new process words added."""
    data = raw_config(path)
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
        save_config(path, data)
    if not quiet:
        for n in added:
            print("studio_lock: added %s (%s)" % (n, res[n].get("note", "")))
        for n in grown:
            print("studio_lock: updated %s" % n)
    return added, grown


def device_connected(entry):
    """True or False for a device resource, None when it isn't a device or can't be checked."""
    if entry.get("adb_serial"):
        if not shutil.which("adb"):
            return None
        return any(s == entry["adb_serial"] for s, _ in adb_devices())
    if entry.get("ios_udid"):
        if not shutil.which("idevice_id"):
            return None
        return entry["ios_udid"] in ios_devices()
    return None


# ---------------------------------------------------------------- slips

def read_slip(resource):
    path = slip_path(resource)
    try:
        with open(path, encoding="utf-8") as f:
            return json.load(f)
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"unreadable": True}


def stale_reason(resource, slip, cfg):
    """Why a slip is stale, or None if it still counts."""
    if slip.get("unreadable"):
        try:
            age = time.time() - os.path.getmtime(slip_path(resource))
        except OSError:
            return None
        return "it has been unreadable for %d minutes" % (age // 60) if age > 600 else None
    if slip.get("host") == socket.gethostname() and not pid_alive(slip.get("pid")):
        return "its process %s is no longer running" % slip.get("pid")
    try:
        started = datetime.datetime.fromisoformat(slip["started"])
        limit = float(slip.get("expected_minutes", 0)) + float(cfg["grace_minutes"])
        if (now() - started).total_seconds() > limit * 60:
            return "it is past its expected time plus %s minutes of grace" % cfg["grace_minutes"]
    except (KeyError, ValueError, TypeError):
        pass
    return None


def place(tmp, dest):
    """Move tmp onto dest only if dest doesn't exist yet. This is the step that makes claims safe:
    if two agents try at the same moment, exactly one succeeds."""
    if os.name == "nt":
        os.rename(tmp, dest)  # Windows: raises FileExistsError if dest exists
        return
    try:
        os.link(tmp, dest)    # Linux and macOS: raises FileExistsError if dest exists
        os.remove(tmp)
    except FileExistsError:
        raise
    except OSError:           # a file system without hard links: fall back to an exclusive create
        with open(tmp, encoding="utf-8") as f:
            data = f.read()
        fd = os.open(dest, os.O_CREAT | os.O_EXCL | os.O_WRONLY)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(data)
        os.remove(tmp)


def clear_stale(resource, slip, why):
    """Remove a stale slip so that only one agent does it, and never someone else's fresh one."""
    path = slip_path(resource)
    aside = path + ".stale.%d" % os.getpid()
    try:
        os.replace(path, aside)
    except OSError:
        return False
    try:
        with open(aside, encoding="utf-8") as f:
            moved = json.load(f)
    except (OSError, ValueError):
        moved = {"unreadable": True}
    if moved != slip:  # a fresh claim landed between our read and our move: put it back
        try:
            place(aside, path)
        except OSError:
            pass
        return False
    os.remove(aside)
    print("studio_lock: cleared a stale slip on %s (owner %s, job %r) because %s"
          % (resource, slip.get("owner", "?"), slip.get("job", "?"), why))
    return True


def why_busy(resource, cfg, skip_pid=None):
    """None if the resource is free right now, otherwise a plain reason."""
    slip = read_slip(resource)
    if slip is not None:
        why = stale_reason(resource, slip, cfg)
        if not (why and clear_stale(resource, slip, why)):
            if slip.get("unreadable"):
                return "its slip is being written or is damaged"
            return "signed out by %s for %r since %s (expected %g min)" % (
                slip.get("owner"), slip.get("job"), slip.get("started"), float(slip.get("expected_minutes") or 0))
    words = cfg["resources"].get(resource, {}).get("processes", [])
    users = untracked_users(words, skip_pid)
    if users:
        return "in use without a slip by: %s" % ", ".join(users)
    return None


def try_claim(resource, owner, job, minutes, pid):
    os.makedirs(lock_dir(), exist_ok=True)
    tmp = slip_path(resource) + ".tmp.%d" % os.getpid()
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump({"resource": resource, "owner": owner, "job": job,
                   "started": now().isoformat(timespec="seconds"), "expected_minutes": minutes,
                   "pid": pid, "host": socket.gethostname()}, f, indent=1)
    try:
        place(tmp, slip_path(resource))
        return True
    except FileExistsError:
        os.remove(tmp)
        return False


def release_one(resource, owner, quiet=False):
    slip = read_slip(resource)
    if slip is None:
        return
    if slip.get("owner") != owner:
        if not quiet:
            print("studio_lock: %s is signed out by %s, not %s; left alone" % (resource, slip.get("owner"), owner))
        return
    try:
        os.remove(slip_path(resource))
        if not quiet:
            print("studio_lock: signed in %s" % resource)
    except FileNotFoundError:
        pass


def claim_all(resources, owner, job, minutes, pid, cfg, wait=True, timeout_minutes=None):
    """Sign out every resource or none of them. Resources are taken in name order so two agents
    asking for the same set can't each end up holding half of it."""
    deadline = time.time() + timeout_minutes * 60 if timeout_minutes else None
    while True:
        taken, blocker = [], None
        for r in sorted(set(resources)):
            why = why_busy(r, cfg, skip_pid=pid)
            if why is None and try_claim(r, owner, job, minutes, pid):
                taken.append(r)
                continue
            blocker = "%s is busy: %s" % (r, why or "someone signed it out a moment ago")
            break
        if blocker is None:
            return True
        for r in taken:
            release_one(r, owner, quiet=True)
        if not wait or (deadline and time.time() >= deadline):
            print("studio_lock: not claimed, %s" % blocker)
            return False
        print("studio_lock: waiting, %s. Checking again in %ss." % (blocker, cfg["wait_seconds"]))
        sys.stdout.flush()
        time.sleep(float(cfg["wait_seconds"]))


# ---------------------------------------------------------------- commands

def cmd_status(a, cfg):
    names = a.resources or sorted(set(cfg["resources"]) | {
        f[:-5] for f in (os.listdir(lock_dir()) if os.path.isdir(lock_dir()) else []) if f.endswith(".lock")})
    report = {}
    for r in names:
        check_name(r)
        report[r] = why_busy(r, cfg)
    if a.json:
        print(json.dumps({r: {"free": w is None, "reason": w} for r, w in report.items()}, indent=1))
    elif not names:
        print("studio_lock: no resources configured and nothing signed out")
    else:
        for r, w in report.items():
            line = "%-20s %s" % (r, "free" if w is None else "busy, " + w)
            if device_connected(cfg["resources"].get(r, {})) is False:
                line += " (not connected right now)"
            print(line)
    return 0 if all(w is None for w in report.values()) else 1


def cmd_claim(a, cfg):
    names = [check_name(r) for r in a.resources]
    ok = claim_all(names, a.owner, a.job, a.minutes, a.pid or os.getppid(), cfg,
                   wait=not a.no_wait, timeout_minutes=a.timeout)
    if ok:
        print("studio_lock: signed out %s for %r" % (", ".join(sorted(set(names))), a.job))
    return 0 if ok else 2


def cmd_release(a, cfg):
    if a.all:
        names = [f[:-5] for f in (os.listdir(lock_dir()) if os.path.isdir(lock_dir()) else []) if f.endswith(".lock")]
    else:
        names = [check_name(r) for r in a.resources]
    for r in names:
        release_one(r, a.owner, quiet=a.all)
    return 0


def cmd_run(a, cfg):
    names = [check_name(r) for r in a.resources]
    command = a.command
    if not command:
        sys.exit("studio_lock: put the command to run after --")
    # This wrapper lives exactly as long as the job, so its process id is the one on the slip.
    if not claim_all(names, a.owner, a.job, a.minutes, os.getpid(), cfg,
                     wait=not a.no_wait, timeout_minutes=a.timeout):
        return 2
    try:
        return subprocess.run(command).returncode
    except KeyboardInterrupt:
        return 130
    finally:
        for r in names:
            release_one(r, a.owner)


def cmd_detect(a, cfg):
    path = config_path(a.config)
    if a.write:
        added, grown = merge_detected(path)
        if not (added or grown):
            print("studio_lock: nothing new found; config unchanged (%s)" % path)
        print("studio_lock: anything it didn't find, add with: python studio_lock.py add NAME --process WORD")
        return 0
    found = detect()
    if not found:
        print("studio_lock: found no known tools or devices. Add yours with: python studio_lock.py add NAME --process WORD")
        return 0
    known = raw_config(path).get("resources", {})
    for name, entry in found.items():
        print("%-20s %s%s" % (name, entry["note"], "" if name not in known else " (already in config)"))
    print("Run with --write to add these to %s" % path)
    return 0


def cmd_add(a, cfg):
    path = config_path(a.config)
    data = raw_config(path)
    res = data.setdefault("resources", {})
    name = check_name(a.name)
    existed = name in res
    entry = dict(res.get(name, {}))
    entry.pop("auto", None)  # once you add or change it yourself, detection leaves it alone
    if a.note:
        entry["note"] = a.note
    if a.process:
        entry["processes"] = sorted(set(entry.get("processes", [])) | set(a.process))
    if a.adb_serial:
        entry["adb_serial"] = a.adb_serial
    res[name] = entry
    save_config(path, data)
    print("studio_lock: %s %s in %s" % ("updated" if existed else "added", name, path))
    return 0


def cmd_remove(a, cfg):
    path = config_path(a.config)
    data = raw_config(path)
    if data.get("resources", {}).pop(check_name(a.name), None) is None:
        print("studio_lock: %s isn't in the config" % a.name)
        return 0
    save_config(path, data)
    print("studio_lock: removed %s from the config. If detection finds it again it comes back;"
          " set auto_detect to false to stop that." % a.name)
    return 0


def cmd_init(a, cfg):
    path = config_path(a.config)
    if os.path.exists(path):
        print("studio_lock: %s already exists; left alone" % path)
        return 0
    os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        json.dump(EXAMPLE_CONFIG, f, indent=2)
    print("studio_lock: wrote an example config to %s. Edit the resources to match your setup." % path)
    return 0


def main(argv=None):
    ap = argparse.ArgumentParser(prog="studio_lock", description="Sign out shared tools and devices on one computer.")
    ap.add_argument("--config", help="config file (default: $STUDIO_LOCK_CONFIG or ~/.studio-lock/config.json)")
    ap.add_argument("--version", action="version", version="studio_lock " + __version__)
    sub = ap.add_subparsers(dest="cmd", required=True)

    s = sub.add_parser("status", help="show what's free and what's signed out")
    s.add_argument("resources", nargs="*")
    s.add_argument("--json", action="store_true", help="machine-readable output")

    def job_args(p):
        p.add_argument("resources", nargs="+")
        p.add_argument("--owner", default=os.environ.get("STUDIO_LOCK_OWNER"),
                       help="who is signing out (default: $STUDIO_LOCK_OWNER)")
        p.add_argument("--job", required=True, help="a few words on what the job is")
        p.add_argument("--minutes", type=float, required=True, help="your best estimate of how long it takes")
        p.add_argument("--no-wait", action="store_true", help="give up at once instead of waiting if busy")
        p.add_argument("--timeout", type=float, help="stop waiting after this many minutes")

    c = sub.add_parser("claim", help="sign out resources for a job started some other way")
    job_args(c)
    c.add_argument("--pid", type=int, help="process id of the job (default: the process that called this)")

    r = sub.add_parser("run", help="sign out, run a command, sign back in when it ends (even if it fails)")
    job_args(r)

    rel = sub.add_parser("release", help="sign resources back in")
    rel.add_argument("resources", nargs="*")
    rel.add_argument("--owner", default=os.environ.get("STUDIO_LOCK_OWNER"))
    rel.add_argument("--all", action="store_true", help="sign in everything this owner holds")

    d = sub.add_parser("detect", help="find shared tools and devices on this computer")
    d.add_argument("--write", action="store_true", help="add what it finds to the config")

    ad = sub.add_parser("add", help="add or change a resource that detection didn't find")
    ad.add_argument("name")
    ad.add_argument("--process", action="append", help="a word in the process name or command line (repeatable)")
    ad.add_argument("--note", help="what it is")
    ad.add_argument("--adb-serial", help="for an Android device: its serial from `adb devices`")

    rm = sub.add_parser("remove", help="take a resource out of the config")
    rm.add_argument("name")

    sub.add_parser("init", help="write an example config to edit")

    argv = list(sys.argv[1:] if argv is None else argv)
    command = []
    if "--" in argv:  # everything after -- is the command for run
        i = argv.index("--")
        argv, command = argv[:i], argv[i + 1:]
    a = ap.parse_args(argv)
    a.command = command
    path = config_path(a.config)
    if a.cmd in ("status", "claim", "run") and load_config(path).get("auto_detect", True):
        merge_detected(path, quiet=(a.cmd != "status") or getattr(a, "json", False))
    cfg = load_config(path)
    if a.cmd in ("claim", "run", "release") and not a.owner:
        ap.error("--owner is required (or set STUDIO_LOCK_OWNER)")
    if a.cmd == "release" and not (a.all or a.resources):
        ap.error("name the resources to release, or use --all")
    return {"status": cmd_status, "claim": cmd_claim, "release": cmd_release,
            "run": cmd_run, "init": cmd_init, "detect": cmd_detect,
            "add": cmd_add, "remove": cmd_remove}[a.cmd](a, cfg)


if __name__ == "__main__":
    sys.exit(main())
