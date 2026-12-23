#!/usr/bin/env python3
"""Soak test of Studio Lock on a real machine, with real processes. Prints numbers and PASS or FAIL.

  soak.py overload [--ballast 0.3]   jobs that together want twice the machine's memory, two rounds
  soak.py nolock                     the same jobs with no Studio Lock
  soak.py clash [--plain]            40 agents, one phone, one port, three minutes, random kills
  soak.py speed --full FILE          what `run` adds, against the full version

It measures from outside: jobs and agents write their own times, and a watcher reads the machine's memory with its own code.
In `clash` the program runs inside a thin wrapper (`_sl`) that writes down when Studio Lock calls a living process gone.
`--plain` leaves the wrapper out. All times are time.perf_counter(), which every process on one machine shares.
"""
import argparse
import atexit
import collections
import contextlib
import ctypes
import json
import os
import random
import re
import signal
import statistics
import struct
import subprocess
import sys
import tempfile
import threading
import time
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAM, ME, PY = os.path.join(ROOT, "studio_lock.py"), os.path.abspath(__file__), sys.executable
NT, MAC = os.name == "nt", sys.platform == "darwin"
GB = 2.0 ** 30
PORT = 47123
now = time.perf_counter


# ================================================================ the machine, read without Studio Lock's code

if NT:
    K = ctypes.WinDLL("kernel32", use_last_error=True)
    K.OpenProcess.restype = ctypes.c_void_p
    K.OpenProcess.argtypes = [ctypes.c_uint32, ctypes.c_int, ctypes.c_uint32]
    K.CloseHandle.argtypes = [ctypes.c_void_p]
    K.WaitForSingleObject.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    K.TerminateProcess.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
    K.GetProcessTimes.argtypes = [ctypes.c_void_p] + [ctypes.POINTER(ctypes.c_uint64)] * 4

    class Memory(ctypes.Structure):
        _fields_ = [("length", ctypes.c_uint32), ("load", ctypes.c_uint32)] + [(n, ctypes.c_uint64) for n in (
            "total", "free", "limit", "commit_free", "a", "b", "c")]


def sysctl(name, kind=ctypes.c_uint32):
    value = kind()
    size = ctypes.c_size_t(ctypes.sizeof(value))
    ctypes.CDLL(None).sysctlbyname(name.encode(), ctypes.byref(value), ctypes.byref(size), None, 0)
    return value


def memory():
    """{total, free, committed, limit, swap, pressure} in GB; None where the system has no such number."""
    if NT:
        m = Memory(length=ctypes.sizeof(Memory))
        K.GlobalMemoryStatusEx(ctypes.byref(m))
        return dict(total=m.total / GB, free=m.free / GB, limit=m.limit / GB, committed=(m.limit - m.commit_free) / GB,
                    swap=None, pressure=None)
    if MAC:
        text = subprocess.run(["/usr/bin/vm_stat"], stdout=subprocess.PIPE).stdout.decode()
        page = int(re.search(r"page size of (\d+)", text).group(1))
        pages = sum(int(re.search(r"Pages %s:\s+(\d+)" % k, text).group(1)) for k in ("free", "inactive", "speculative"))
        swap = bytes(sysctl("vm.swapusage", ctypes.c_char * 32))
        return dict(total=sysctl("hw.memsize", ctypes.c_uint64).value / GB, free=pages * page / GB, limit=None, committed=None,
                    swap=struct.unpack_from("<QQQ", swap)[2] / GB, pressure=sysctl("kern.memorystatus_vm_pressure_level").value)
    kb = {}
    with open("/proc/meminfo") as f:
        for line in f:
            kb[line.split(":")[0]] = int(line.split()[1]) / 2.0 ** 20
    return dict(total=kb["MemTotal"], free=kb["MemAvailable"], limit=None, committed=None,
                swap=kb["SwapTotal"] - kb["SwapFree"], pressure=None)


def alive(pid, started=None):
    """Does this process live (and is it the one that started then, as Studio Lock counts)? Written apart from Studio Lock."""
    try:
        pid = int(pid)
    except (TypeError, ValueError):
        return False
    if NT:
        handle = K.OpenProcess(0x00100000 | 0x1000, 0, pid)
        if not handle:
            return False
        try:
            times = [ctypes.c_uint64() for _ in range(4)]
            K.GetProcessTimes(handle, *map(ctypes.byref, times))
            return K.WaitForSingleObject(handle, 0) == 258 and started in (None, times[0].value)
        finally:
            K.CloseHandle(handle)
    if MAC:
        try:
            os.kill(pid, 0)
        except OSError:
            return False
        info = ctypes.create_string_buffer(136)
        if ctypes.CDLL("/usr/lib/libproc.dylib").proc_pidinfo(pid, 3, ctypes.c_uint64(0), info, 136) != 136:
            return False
        seconds, micro = struct.unpack_from("<QQ", info.raw, 120)
        return started in (None, seconds * 1000000 + micro) and struct.unpack_from("<I", info.raw, 4)[0] != 5
    try:
        with open("/proc/%d/stat" % pid, "rb") as f:
            fields = f.read().rsplit(b")", 1)[1].split()
        return fields[0] != b"Z" and started in (None, int(fields[19]))
    except (OSError, IndexError):
        return False


def number_of(pid):
    """The number that tells this process from a later one with the same id, as Studio Lock counts it."""
    sys.path.insert(0, ROOT)
    from studiolock import process
    return process.start_time(pid)


def priority(pid=None):
    """The priority a process runs at, in the system's own number: Windows' class (0x20 normal, 0x4000 below normal, 0x40 idle),
    elsewhere its niceness."""
    pid = pid or os.getpid()
    try:
        if not NT:
            return os.getpriority(os.PRIO_PROCESS, pid)
        handle = K.OpenProcess(0x1000, 0, pid)
        try:
            return hex(K.GetPriorityClass(ctypes.c_void_p(handle)))
        finally:
            K.CloseHandle(handle)
    except (OSError, TypeError):
        return None


def ends_within(pid, started, seconds):
    """How long until this very process is gone, in seconds; None when it still lives after `seconds`. Windows calls a process
    ended (its end time is set) a moment before the last of it is gone: that moment tells an ending program from a living one."""
    begun = now()
    while alive(pid, started):
        if now() - begun > seconds:
            return None
        time.sleep(0.001)
    return now() - begun


def kill(pid):
    try:
        if NT:
            handle = K.OpenProcess(1, 0, int(pid))
            if handle:
                K.TerminateProcess(handle, 9)
                K.CloseHandle(handle)
        else:
            os.kill(int(pid), signal.SIGKILL)
    except OSError:
        pass


def load(path):
    for _ in range(40):
        try:
            with open(path, encoding="utf-8") as f:
                return json.load(f)
        except FileNotFoundError:
            return None
        except (OSError, ValueError):
            time.sleep(0.02)
    return None


def rows(path):
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return []
    found = []
    for line in text.splitlines():
        try:
            found.append(json.loads(line))
        except ValueError:
            pass
    return found


class Notes:
    """A process's own file of events."""

    def __init__(self, folder, name):
        self.file = open(os.path.join(folder, "%s.%d.jsonl" % (name, os.getpid())), "a", encoding="utf-8")

    def add(self, what, **facts):
        self.file.write(json.dumps(dict(facts, what=what, t=now(), pid=os.getpid())) + "\n")
        self.file.flush()


# ================================================================ the jobs

def job_memory(a):
    """_mem NAME GB SPEED HOLD CODE FOLDER [tree]: takes memory at SPEED GB a second, holds it, ends with CODE."""
    name, gb, speed, hold, code, folder = a[0], float(a[1]), float(a[2]), float(a[3]), a[4], a[5]
    if sys.platform.startswith("linux"):                # if Linux must end something, a job and not the test
        with open("/proc/self/oom_score_adj", "w") as f:
            f.write("900")
    notes, pid_file = Notes(os.path.join(folder, "ev"), name), os.path.join(folder, "pids", str(os.getpid()))
    open(pid_file, "w").close()
    child, begun = None, now()
    notes.add("start", job=name)
    if a[6:] == ["tree"]:                               # half of it in a process of its own
        gb /= 2
        child = subprocess.Popen([PY, ME, "_mem", name + "-child", str(gb), str(speed / 2), str(hold), "0", folder])
        speed /= 2
    kept, block, last, longest, reached, said = [], os.urandom(8 * 2 ** 20), now(), 0.0, None, 0.0
    due = now()
    try:
        while len(kept) < gb * 128:
            due = max(due, now() - 0.25) + 1 / 128.0 / speed          # after a standstill it doesn't hurry to catch up
            time.sleep(max(0.0, due - now()))          # (asked twice, a pause in between made it negative)
            if now() - said > 1:
                said = now()
                notes.add("at", job=name, gb=round(len(kept) / 128.0, 2))
            kept.append(bytearray(block))               # random bytes: no system can squeeze them small
            longest, last = max(longest, now() - last), now()
        reached = now()
        while now() < reached + hold:
            time.sleep(0.05)
            longest, last = max(longest, now() - last), now()
    except MemoryError:
        notes.add("no_memory", job=name, gb=len(kept) / 128.0)
        os.remove(pid_file)
        os._exit(99)
    if child and child.wait() != 0:
        notes.add("child_failed", job=name, code=child.returncode)
        code = "98"
    notes.add("end", job=name, longest_gap=round(longest, 2), took=round(now() - begun, 2))
    os.remove(pid_file)
    if code == "crash":
        os._exit(-1073741819) if NT else os.kill(os.getpid(), signal.SIGSEGV)
    os._exit(int(code))


CRASH = 0xC0000005 if NT else 139


class Witness:
    """A lock of the system itself on a file: two living holders at one time can't both have it."""

    def __init__(self, folder, thing):
        self.path, self.file = os.path.join(folder, "witness-" + thing), None

    def take(self):
        self.file = open(self.path, "a+b")
        try:
            if NT:
                import msvcrt
                self.file.seek(0)
                msvcrt.locking(self.file.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.file, fcntl.LOCK_EX | fcntl.LOCK_NB)
            return True
        except OSError:
            self.file.close()
            return False


def use(name, things, seconds, folder, notes):
    """Use the things for a while, and say at once if somebody else does."""
    import socket
    notes.add("start", job=name, things=things, number=number_of(os.getpid()))
    held = []
    for thing in things:
        witness, begun = Witness(folder, thing), now()
        got = witness.take()
        while not got and now() - begun < 1.0:          # a killed holder's lock may take a moment to go
            time.sleep(0.02)
            got = witness.take()
        if not got:
            notes.add("CLASH", job=name, thing=thing)
        elif now() - begun > 0.02:
            notes.add("witness_late", job=name, thing=thing, seconds=round(now() - begun, 3))
        held.append(witness)
    if "port-%d" % PORT in things:
        listening = socket.socket()
        if not NT:
            listening.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        try:
            listening.bind(("127.0.0.1", PORT))
            listening.listen(5)
        except OSError as error:
            notes.add("port_refused", job=name, error=str(error))
        held.append(listening)
    time.sleep(seconds)
    notes.add("end", job=name, things=things)
    for one in held:
        if isinstance(one, Witness):
            one.file.close()
        else:
            one.close()


def job_short(a):
    """_short NAME THINGS SECONDS CODE FOLDER: a job on a phone or a port."""
    use(a[0], a[1].split(","), float(a[2]), a[4], Notes(os.path.join(a[4], "ev"), a[0]))
    os._exit(int(a[3]))


def job_user(a):
    """_user NAME THINGS SECONDS LINGER FOLDER: a program started some other way, for which an agent claims the things."""
    name, folder, until = a[0], a[4], now() + 200
    while not os.path.exists(os.path.join(folder, "go-" + name)):
        time.sleep(0.03)
        if now() > until:
            os._exit(1)
    use(name, a[1].split(","), float(a[2]), folder, Notes(os.path.join(folder, "ev"), name))
    time.sleep(float(a[3]))
    os._exit(0)


# ================================================================ Studio Lock with an observer

def observed(words):
    """_sl WORDS: the real program; it also writes down every living process that Studio Lock calls gone, every tie for a place
    in line and every moment the board gives one thing to two. SOAK_AT: begin at that very moment, together with others."""
    sys.path.insert(0, ROOT)
    from studiolock import __main__, board, process, rules, tickets, turns
    log = os.path.join(os.environ["SOAK_FOLDER"], "ev", "observer.%d.jsonl" % os.getpid())

    def write(what, **facts):
        with open(log, "a", encoding="utf-8") as f:
            f.write(json.dumps(dict(facts, what=what, t=now(), pid=os.getpid()), default=str) + "\n")
    is_running, save, same, locked = process.is_running, board.save, turns._same_ask_before, board.locked
    looks = {"looks": 0, "saves": 0, "waited": [], "held": []}

    @contextlib.contextmanager
    def watched_locked(wait=30.0, lock=None):
        asked = now()
        with locked(wait, lock):
            got = now()
            try:
                yield
            finally:
                if lock is None:
                    looks["looks"] += 1
                    looks["waited"].append(round(got - asked, 4))
                    looks["held"].append(round(now() - got, 4))

    def watched_is_running(pid, started=None):
        answer = is_running(pid, started)
        if not answer and started is not None and alive(pid, started):
            caller, gone_after = sys._getframe(1), ends_within(pid, started, 2.0)
            write("LIVE_CALLED_GONE" if gone_after is None or gone_after > 0.3 else "ending_called_gone", of=pid,
                  started=started, gone_after=gone_after, asked_by="%s < %s" % (
                      caller.f_code.co_name, caller.f_back.f_code.co_name))
        return answer

    def watched_save(now_board):
        looks["saves"] += 1
        ats, things = collections.Counter(), collections.Counter()
        for ask in now_board["queue"]:
            if alive(ask.get("pid"), ask.get("pid_start")):
                ats[ask.get("at")] += 1
        for hold in now_board["holds"]:
            things.update(hold["resources"])
        if any(n > 1 for n in ats.values()):
            write("tie", ats=[at for at, n in ats.items() if n > 1])
        if any(n > 1 for n in things.values()):
            write("TWO_ON_BOARD", holds=[h for h in now_board["holds"] if any(things[r] > 1 for r in h["resources"])])
        return save(now_board)

    def watched_same(now_board, ask):
        found = same(now_board, ask)
        if found:
            living = alive(found.get("pid"), found.get("pid_start"))
            write("LIVE_PLACE_TAKEN" if living else "place_inherited", of=found.get("pid"), ask=found.get("id"), by=ask["id"])
        return found
    process.is_running, board.save, turns._same_ask_before = watched_is_running, watched_save, watched_same
    board.locked = watched_locked
    decide = rules.last_resort

    def watched_last_resort(running, readings, *more):
        """Each fresh reading of the computer, and what Studio Lock made of it."""
        act = decide(running, readings, *more)
        write("reading", free=[round(one["free"], 3) for one in readings[-4:]],
              commit_left=[one["commit_left"] and round(one["commit_left"], 3) for one in readings[-4:]], act=act, more=more,
              jobs={one["id"]: dict(grew=round(one["grew"], 3), used=round(one.get("used", 0), 2), paused=one["paused"])
                    for one in running})
        return act
    rules.last_resort = watched_last_resort
    atexit.register(lambda: write("looks", **looks))
    tickets.RUNNER = [PY, ME, "_sl"]
    at = float(os.environ.pop("SOAK_AT", "0"))
    while now() < at:
        if at - now() > 0.02:                           # the last moment without sleeping: all wake together
            time.sleep(0.005)
    sys.argv = [PROGRAM] + words
    __main__.start()


# ================================================================ what the scenarios share

class Bench:
    def __init__(self, name):
        self.folder = os.path.realpath(tempfile.mkdtemp(prefix="soak-"))
        for part in ("ev", "pids", "home", "work"):
            os.mkdir(os.path.join(self.folder, part))
        self.name, self.failures, self.result, self.children = name, [], {}, []
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_")}
        self.env.update(STUDIO_LOCK_HOME=os.path.join(self.folder, "home"), SOAK_FOLDER=self.folder, PYTHONUTF8="1")
        self.program, self.other = [PY, PROGRAM], None
        self.page_seen, self.page_errors, self.over = [], [], threading.Event()

    def home(self, *names):
        return os.path.join(self.folder, "home", *names)

    def fail(self, text):
        self.failures.append(text)
        print("FAIL  " + text, flush=True)

    def check(self, true, text):
        print("ok    " + text, flush=True) if true else self.fail(text)

    def popen(self, words, **more):
        env = dict(self.env, **more.pop("env", {}))
        child = subprocess.Popen(words, cwd=os.path.join(self.folder, "work"), env=env, stdin=subprocess.DEVNULL,
                                 stdout=more.pop("stdout", subprocess.PIPE), stderr=subprocess.STDOUT, **more)
        self.children.append(child)
        return child

    def sl(self, *words, seconds=60):
        child = self.popen(self.program + [str(w) for w in words])
        out = child.communicate(timeout=seconds)[0].decode("utf-8", "replace")
        return child.returncode, out

    def events(self):
        found = []
        for name in os.listdir(os.path.join(self.folder, "ev")):
            found += rows(os.path.join(self.folder, "ev", name))
        return sorted(found, key=lambda r: r["t"])

    def history(self):
        return rows(self.home("history.jsonl.1")) + rows(self.home("history.jsonl"))

    # a page left open: asked for the status once a second, the way page.js does
    def open_page(self):
        if MAC:
            import socket
            begun = now()
            socket.getfqdn("127.0.0.1")
            print("this Mac takes %.1f s to look up its own name" % (now() - begun), flush=True)
        for attempt in range(5):
            begun = now()
            code, out = self.sl("page", "--address", seconds=120)
            print("page --address: code %s after %.1f s" % (code, now() - begun), flush=True)
            if "#" in out:
                break
            self.fail("the page didn't open (try %d): code %s, %s" % (attempt + 1, code, out.strip()[-600:]))
        address, key = out.strip().splitlines()[-1].split("#")
        self.page_pid = (load(self.home("page.json")) or {}).get("pid")

        def poll():
            while not self.over.is_set():
                begun = now()
                try:
                    ask = urllib.request.Request(address + "status", headers={"X-Studio-Lock-Key": key})
                    with urllib.request.urlopen(ask, timeout=30) as answer:
                        said = json.loads(answer.read().decode("utf-8"))
                    self.page_seen.append((round(now() - begun, 3), len(said["running"]), len(said["waiting"])))
                except Exception as error:              # noqa: BLE001: every kind of trouble counts
                    self.page_errors.append((round(now(), 1), "%s: %s" % (type(error).__name__, error)))
                self.over.wait(1.0)
        self.poller = threading.Thread(target=poll, daemon=True)
        self.poller.start()

    def close_page(self):
        self.over.set()
        self.poller.join(35)
        took = sorted(s[0] for s in self.page_seen) or [None]
        self.result["page"] = dict(polls=len(self.page_seen), errors=len(self.page_errors), median=statistics.median(took),
                                   slowest=took[-1], error_samples=self.page_errors[:5], still_lives=alive(self.page_pid),
                                   most_running=max([s[1] for s in self.page_seen] or [0]),
                                   most_waiting=max([s[2] for s in self.page_seen] or [0]))
        self.check(self.page_seen and not self.page_errors and alive(self.page_pid),
                   "page: %d looks, %d failed, middle %s s, slowest %s s, its server lives: %s" % (
                       len(self.page_seen), len(self.page_errors), statistics.median(took), took[-1], alive(self.page_pid)))
        if self.page_pid:
            kill(self.page_pid)

    def finish(self):
        for child in self.children:
            if child.poll() is None:
                kill(child.pid)
        self.result.update(name=self.name, failures=self.failures, passed=not self.failures, system=sys.platform,
                           python=sys.version.split()[0], cores=os.cpu_count())
        out = os.environ.get("SOAK_OUT")
        if out:
            import shutil
            os.makedirs(out, exist_ok=True)
            with open(os.path.join(out, "result.json"), "w") as f:
                json.dump(self.result, f, indent=1, default=str)
            for name in ("home", "ev"):
                shutil.copytree(os.path.join(self.folder, name), os.path.join(out, name), ignore=shutil.ignore_patterns(
                    "page.json", "*.lock", "salt.json"))
            for name in os.listdir(self.folder):
                if name.endswith((".json", ".jsonl", ".txt")):
                    shutil.copy(os.path.join(self.folder, name), out)
        print("\nRESULT %s: %s" % (self.name, "PASS" if not self.failures else "FAIL (%d)" % len(self.failures)))
        for text in self.failures:
            print("  - " + text)
        return 1 if self.failures else 0


# ================================================================ overload

def watcher(a):
    """_watch FOLDER: every tenth of a second looks at memory, every half second writes it down. The safety stop: ends every
    job when the machine is about to run out."""
    folder, low, short, sampled = a[0], {}, 0, 0.0
    out = open(os.path.join(folder, "samples.jsonl"), "a")
    while not os.path.exists(os.path.join(folder, "watch-end")):
        m = memory()
        low = {k: (max if k in ("committed", "swap", "pressure") else min)(low.get(k, m[k]), m[k])
               for k in m if m[k] is not None}
        if NT:
            danger = m["limit"] - m["committed"] < 0.4 or m["free"] < 0.12
        elif MAC:
            danger = m["pressure"] == 4 or m["swap"] > 8
        else:
            danger = m["free"] < 0.25
        short = short + 1 if danger else 0
        pids = os.listdir(os.path.join(folder, "pids"))
        if short >= (10 if MAC else 3):
            for pid in pids:
                kill(pid)
                try:
                    os.remove(os.path.join(folder, "pids", pid))
                except OSError:
                    pass
            out.write(json.dumps(dict(m, t=now(), SAFETY_STOP=len(pids))) + "\n")
            short = 0
        if now() - sampled >= 0.5:
            sampled = now()
            out.write(json.dumps(dict({k: round(v, 3) for k, v in low.items()}, t=sampled, jobs=len(pids))) + "\n")
            out.flush()
            low = {}
        time.sleep(0.1)


SHARES = [0.36, 0.26, 0.20, 0.15, 0.15] + [0.10] * 4 + [0.06] * 6 + [0.03] * 10          # about 2.1 times the memory
WORDS = ["amber", "birch", "cedar", "delta", "ember", "fjord", "grove", "heron", "inlet", "jade", "kelp", "larch", "maple",
         "north", "ocean", "pearl", "quartz", "river", "stone", "tulip", "umber", "vista", "wheat", "xenon", "yucca", "zephyr"]


def big_jobs(total, chance):
    """The jobs, in the order they are asked for: name, GB, GB a second, seconds held, how it ends, one process or two."""
    jobs = []
    for place, share in enumerate(SHARES):
        jobs.append(dict(name=WORDS[place], gb=round(share * total, 2), speed=round(chance.choice(
            [0.1, 0.25, 0.5, 1.0] if share < 0.1 else [0.25, 0.5, 1.0]) * total / 16, 3), hold=round(chance.uniform(3, 12), 1),
            code=str([0, 0, 3, 0, 41][place % 5]), tree=place % 6 == 1, ticket=place % 7 == 3))
    jobs[-1]["code"] = "crash"
    chance.shuffle(jobs)
    return jobs


def mem_command(job, folder):
    return [PY, ME, "_mem", job["name"], str(job["gb"]), str(job["speed"]), str(job["hold"]), job["code"], folder] + (
        ["tree"] if job["tree"] else [])


def overload(options, lock=True):
    bench = Bench("overload" if lock else "nolock")
    if options.observe:
        bench.program = [PY, ME, "_sl"]
    if options.program:                                 # the full version: no page of this kind, other words in its history
        bench.program, bench.other = [PY, os.path.abspath(options.program)], options.program
    total, chance = options.total or memory()["total"], random.Random(options.seed)
    print("machine: %.1f GB, %s cores, %s" % (total, os.cpu_count(), json.dumps(memory())))
    watch = bench.popen([PY, ME, "_watch", bench.folder], stdout=subprocess.DEVNULL)
    ballast = None
    if options.ballast:
        ballast = bench.popen([PY, "-c", "import os,time\nb=os.urandom(2**23)\nk=[bytearray(b) for _ in range(%d)]\n"
                               "print('there',flush=True)\ntime.sleep(3600)" % (options.ballast * total * 128)])
        ballast.stdout.readline()
        print("other programs hold %.1f GB" % (options.ballast * total))
    if lock and not bench.other:
        bench.open_page()
    jobs, bench.result["rounds"] = big_jobs(total, chance), []
    if options.surprise:                                # measured small yesterday, big today
        jobs = [dict(job, ticket=False) for job in sorted(jobs, key=lambda job: -job["gb"])]
        for job in jobs[:options.surprise]:
            code, out = bench.sl("run", "--owner", "agent-" + job["name"], "--job", job["name"], "--",
                                 *mem_command(dict(job, gb=0.2, speed=1, hold=0.1, code="0"), bench.folder))
            print("learned small: %s (%s)" % (job["name"], code))
        for name in os.listdir(os.path.join(bench.folder, "ev")):
            os.remove(os.path.join(bench.folder, "ev", name))
        chance.shuffle(jobs)
    for number in range(1, 1 + (options.rounds if lock else 1)):
        if number == 2:                                 # most have been measured now; four were never seen before
            for place in chance.sample(range(len(jobs)), 4):
                jobs[place] = dict(jobs[place], name="new" + jobs[place]["name"])
        bench.result["rounds"].append(one_round(bench, jobs, number, lock, total))
    if lock and not bench.other:
        bench.close_page()
    open(os.path.join(bench.folder, "watch-end"), "w").close()
    watch.wait(10)
    return bench.finish()


def one_round(bench, jobs, number, lock, total):
    mark, begun, asked = "r%d" % number, now(), {}
    history_before = len(bench.history())

    def agent(job):
        folder = bench.folder
        command = mem_command(dict(job, name="%s" % job["name"]), folder)
        said = asked[job["name"]] = dict(job, asked=now(), reasons=[], returned=None)
        words = ["--owner", "agent-" + job["name"], "--job", job["name"]]
        if not lock:
            child = bench.popen(command)
            child.communicate()
            said.update(returned=child.returncode, ended=now())
        elif job["ticket"]:
            code, out = bench.sl("start", "--json", *words, "--", *command, seconds=120)
            said["ticket"] = json.loads(out.splitlines()[-1]).get("ticket")
            code = 75
            while code == 75 and now() < begun + options_deadline:
                child = bench.popen(bench.program + ["ticket", "status", said["ticket"], "--wait", "40"])
                out = child.communicate()[0].decode("utf-8", "replace")
                code = child.returncode
            said.update(returned=code, ended=now(), last=out[-300:])
        else:
            child = bench.popen(bench.program + ["run", "--wait", "60"] + words + ["--"] + command)
            for line in child.stdout:
                said["reasons"].append((round(now() - said["asked"], 1), line.decode("utf-8", "replace").strip()))
            said.update(returned=child.wait(), ended=now())
    options_deadline = 330
    agents = [threading.Thread(target=agent, args=(job,), daemon=True) for job in jobs]
    for one in agents:
        one.start()
    for one in agents:
        one.join(max(0.1, begun + options_deadline - now()))
    took = now() - begun
    time.sleep(3)
    events = [e for e in bench.events() if e["t"] >= begun]
    samples = [s for s in rows(os.path.join(bench.folder, "samples.jsonl")) if s["t"] >= begun]
    history = bench.history()[history_before:]
    starts = {e["job"]: e for e in events if e["what"] == "start"}
    ends = {e["job"]: e for e in events if e["what"] == "end"}
    times = collections.Counter(e["job"] for e in events if e["what"] == "start")
    stops = [s for s in samples if "SAFETY_STOP" in s]
    plain = [s for s in samples if "jobs" in s]
    waits = sorted(starts[j]["t"] - asked[j]["asked"] for j in asked if j in starts)
    paused = [r for r in history if r["kind"] in ("paused", "guard_pause")]
    resumed = [r for r in history if r["kind"] in ("resumed", "guard_resume")]
    edges = sorted([(e["t"], 1) for j, e in starts.items() if j in asked] + [(e["t"], -1) for j, e in ends.items() if j in asked])
    most, running = 0, 0
    for _, step in edges:
        running += step
        most = max(most, running)
    r = dict(round=number, jobs=len(jobs), wanted_gb=round(sum(j["gb"] for j in jobs), 1), machine_gb=round(total, 1),
             seconds=round(took, 1), lowest_free=min(s["free"] for s in plain),
             commit_limit=max((s.get("limit", 0) for s in plain), default=0) or None,
             highest_commit=max((s.get("committed", 0) for s in plain), default=0) or None,
             smallest_commit_left=min((s["limit"] - s["committed"] for s in plain if "limit" in s), default=None),
             most_swap=max((s.get("swap", 0) for s in plain), default=None), most_at_once=most,
             free_when_it_began=plain[0]["free"], under_half_gb=0.5 * sum(s["free"] < 0.5 for s in plain),
             wait_middle=round(statistics.median(waits), 1) if waits else None, wait_longest=round(waits[-1], 1) if waits else None,
             pauses=len(paused), resumes=len(resumed), longest_standstill=max([e.get("longest_gap", 0) for e in ends.values()] or [0]),
             safety_stops=len(stops), stopped_jobs=sum(s["SAFETY_STOP"] for s in stops),
             finished=sum(j in ends for j in asked), no_memory=[e["job"] for e in events if e["what"] == "no_memory"],
             each={j: dict(gb=a["gb"], speed=a["speed"], waited=round(starts[j]["t"] - a["asked"], 1) if j in starts else None,
                           took=ends[j]["took"] if j in ends else None, standstill=ends[j]["longest_gap"] if j in ends else None,
                           code=a["returned"], reasons=a["reasons"][:12]) for j, a in asked.items()})
    late = max([e["t"] for j, e in starts.items() if j in asked] or [begun])
    between = [s["free"] for s in plain if begun + 1 <= s["t"] <= late - 1]
    r["free_while_jobs_waited"] = round(statistics.mean(between), 1) if between else None
    r["clock"] = time.time() - now()                    # the history's times against these
    r["pause_times"] = [(h["time"], h["kind"], h.get("job")) for h in paused + resumed]
    seen = [e for e in events if e["what"] == "reading"]
    acts, names = [e for e in seen if e["act"]], {h.get("hold"): h.get("job") for h in history}
    r["readings"], r["slowest_reading_gap"] = len(seen), max([round(b["t"] - a["t"], 1) for a, b in zip(seen, seen[1:])] or [0])
    first = min([e["t"] for e in starts.values()] or [begun])
    for e in acts:
        print("  at %5.1f s  %-6s %-22s free %s  commit left %s  growing %s" % (
            e["t"] - first, e["act"][0], ",".join(str(names.get(i, i)) for i in e["act"][1]), e["free"], e["commit_left"],
            {names.get(i, i): (j["used"], j["grew"]) for i, j in e["jobs"].items() if j["grew"] > 0.01}))
    print("\n== round %d ==" % number)
    print(json.dumps({k: v for k, v in r.items() if k != "each"}, indent=1))
    for job, one in sorted(r["each"].items(), key=lambda x: x[1]["waited"] or 1e9):
        print("  %-10s %5.2f GB at %.2f GB/s  waited %6s s  took %6s s  standstill %5s s  code %s" % (
            job, one["gb"], one["speed"], one["waited"], one["took"], one["standstill"], one["code"]))
    wrong = {j: a["returned"] for j, a in asked.items()
             if a["returned"] != (CRASH if a["code"] == "crash" else int(a["code"])) and
             not (not lock and a["code"] == "crash" and a["returned"] in (CRASH, -signal.SIGSEGV))}
    bench.check(not wrong, "%s: every job ended with its own exit code (wrong: %s)" % (mark, wrong))
    bench.check(all(times[j] == 1 for j in asked) and len(ends) >= len(asked), "%s: every job ran once and to its end" % mark)
    bench.check(not stops, "%s: the machine never ran out (safety stops %d, lowest free %.2f GB)" % (
        mark, len(stops), r["lowest_free"]))
    bench.check(not r["no_memory"], "%s: no job was refused memory %s" % (mark, r["no_memory"]))
    if lock:
        board = load(bench.home("board.json")) or {}
        waiting = [q for q in board.get("queue", []) if alive(q.get("pid"), q.get("pid_start"))]     # asks of agents that
        bench.check(not board.get("holds") and not waiting, "%s: nobody is on the board afterwards (%d run, %d wait)" % (
            mark, len(board.get("holds", [])), len(waiting)))                       # went away are kept a while on purpose
        open_pauses = collections.Counter(p.get("hold") for p in paused)
        open_pauses.subtract(p.get("hold") for p in resumed)
        ended = {h["hold"] for h in history if h["kind"] == "released"}
        bench.check(not [h for h, n in open_pauses.items() if n > 0 and h not in ended], "%s: nothing is left paused (%d pauses)"
                    % (mark, len(paused)))
        lost = [h["job"] for h in history if h.get("outcome") == "lost"]
        bench.check(not lost, "%s: no job was lost %s" % (mark, lost))
    left = [p for p in os.listdir(os.path.join(bench.folder, "pids")) if alive(p)]
    bench.check(not left, "%s: no job process is left (%d)" % (mark, len(left)))
    for pid in left:
        kill(pid)
    return r


# ================================================================ clash

class Clash:
    def __init__(self, options):
        self.b, self.o = Bench("clash-plain" if options.plain else "clash"), options
        self.chance, self.guard, self.number = random.Random(options.seed), threading.Lock(), 0
        self.asks, self.stalls, self.tickets = {}, [], []
        self.stop_at = 0
        self.tail = []
        if not options.plain:
            self.b.program = [PY, ME, "_sl"]

    def letters(self, number):
        return "".join(chr(97 + int(d)) for d in str(number))

    def new(self, agent, kind, things):
        with self.guard:
            self.number += 1
            name = "j%d" % self.number if self.chance.random() < 0.5 else "k" + self.letters(self.number)
            ask = self.asks[name] = dict(name=name, agent=agent, kind=kind, things=things, asked=now(), over=None, code=None,
                                         expect=self.chance.choice([0, 0, 0, 3, 41]), killed=None, how=None, said=[],
                                         seconds=round(self.chance.uniform(0.05, 0.8), 2), r=[self.chance.random() for _ in range(9)])
        return ask

    def command(self, ask):
        return [PY, ME, "_short", ask["name"], ",".join(ask["things"]), str(ask["seconds"]), str(ask["expect"]), self.b.folder]

    def job_pids(self, name):
        """The living processes of this job, by its own notes."""
        folder, found = os.path.join(self.b.folder, "ev"), []
        for file in os.listdir(folder):
            if file.startswith(name + "."):             # the very process: its id may be another's by now
                first = (rows(os.path.join(folder, file)) or [{}])[0]
                if first.get("number") and alive(first["pid"], first["number"]):
                    found.append(first["pid"])
        return found

    def later_kill(self, ask, runner):
        """Kill the runner, or the runner and the job, after a random moment."""
        def act():
            time.sleep(0.1 + ask["r"][1] ** 2 * 12)
            pid, number = runner()
            if ask["over"] or not pid or not alive(pid, number):
                return
            both = ask["r"][2] < 0.5
            ask["killed"], ask["how"] = now(), "both" if both else "runner"
            kill(pid)
            if both:
                for _ in range(3):
                    for job in self.job_pids(ask["name"]):
                        kill(job)
                        while job in self.job_pids(ask["name"]):
                            time.sleep(0.002)
                        ask["killed_done"] = now()      # the moment the job was gone: from here on the thing is free
                    time.sleep(0.05)
            ask.setdefault("killed_done", now())
        thread = threading.Thread(target=act, daemon=True)
        thread.start()
        self.tail.append(thread)

    def together(self, ask):
        """Some start in the very same instant: at the next even second, once they have had time to load."""
        if self.o.plain or ask["r"][3] > 0.5:
            return {}
        at = (int((now() + 1.5) / 2) + 1) * 2.0
        ask["asked"] = at
        return {"SOAK_AT": repr(at)}

    def words(self, ask):
        return ["--json", "--owner", "agent%d" % ask["agent"], "--job", ask["name"]]

    def listen(self, ask, child):
        for line in child.stdout:
            try:
                ask["said"].append((round(now(), 2), json.loads(line.decode("utf-8", "replace"))["message"][:300]))
            except (ValueError, KeyError, TypeError):
                ask["said"].append((round(now(), 2), "RAW " + line.decode("utf-8", "replace").strip()[:300]))
        return child.wait()

    def run(self, ask, wait):
        extra = self.together(ask)
        child = self.b.popen(self.b.program + ["run"] + ask["things"] + self.words(ask) + (
            [] if wait is None else ["--wait", str(wait)]) + ["--"] + self.command(ask), env=extra)
        if ask["r"][0] < 0.25:
            number = number_of(child.pid)
            self.later_kill(ask, lambda: (child.pid, number))
        ask["code"] = self.listen(ask, child)
        ask["over"] = now()

    def start(self, ask):
        extra, twice = self.together(ask), ask["r"][4] < 0.25
        words = self.b.program + ["start"] + ask["things"] + self.words(ask) + ["--"] + self.command(ask)
        both = [self.b.popen(words, env=extra) for _ in range(2 if twice else 1)]
        outs = [child.communicate()[0].decode("utf-8", "replace") for child in both]
        ask["start_codes"], ask["tickets"], ask["twice"] = [child.returncode for child in both], [], twice
        for out in outs:
            try:
                said = json.loads(out.strip().splitlines()[-1])
                ask["said"].append((round(now(), 2), said["message"][:300]))
                if said.get("ticket"):
                    ask["tickets"].append(said["ticket"])
            except (ValueError, KeyError, IndexError):
                ask["said"].append((round(now(), 2), "RAW " + out[-300:]))
        if not ask["tickets"]:
            ask["over"], ask["code"] = now(), ask["start_codes"][0]
            return
        ticket = self.b.home("tickets", ask["tickets"][0] + ".json")
        if ask["r"][0] < 0.25:
            self.later_kill(ask, lambda: [(load(ticket) or {}).get(what) for what in ("runner_pid", "runner_start")])

    def ticket_end(self, ask):
        """What the ticket says in the end, asked for the way an agent does."""
        until = now() + 150
        while now() < until:
            child = self.b.popen(self.b.program + ["ticket", "status", ask["tickets"][0], "--wait", "20", "--json"])
            out = child.communicate()[0].decode("utf-8", "replace")
            ask["code"] = child.returncode
            try:
                ask["state"] = json.loads(out.strip().splitlines()[-1])["state"]
            except (ValueError, KeyError, IndexError):
                ask["state"] = "RAW " + out[-300:]
            if child.returncode != 75:
                break
        ask["over"] = ask["over"] or now()

    def claim(self, ask):
        release = ask["r"][4] < 0.5
        user = self.b.popen([PY, ME, "_user", ask["name"], ",".join(ask["things"]), str(ask["seconds"]), "6" if release else "0",
                             self.b.folder], stdout=subprocess.DEVNULL)
        ask["asked"] = now()
        extra = self.together(ask)
        child = self.b.popen(self.b.program + ["claim"] + ask["things"] + self.words(ask) + ["--pid", str(user.pid)] + (
            ["--wait", "1"] if ask["r"][5] < 0.5 else []), env=extra)
        ask["code"] = self.listen(ask, child)
        ask["over"] = now()
        if ask["code"] != 0:
            kill(user.pid)
            user.wait()
            return
        open(os.path.join(self.b.folder, "go-" + ask["name"]), "w").close()
        if ask["r"][0] < 0.25:
            time.sleep(ask["r"][1] * 0.8)
            ask["killed"], ask["how"] = now(), "claimed program"
            kill(user.pid)
            user.wait()
            ask["killed_done"] = now()
        elif release:
            until = now() + 20
            while now() < until and not any(e["what"] == "end" for e in rows(os.path.join(
                    self.b.folder, "ev", "%s.%d.jsonl" % (ask["name"], user.pid)))):
                time.sleep(0.05)
            code, out = self.b.sl("release", "--owner", "agent%d" % ask["agent"], "--thing", ask["things"][0])
            ask["released"] = (code, out.strip()[-200:])
            kill(user.pid)
            user.wait()
        else:
            user.wait()

    def agent(self, number):
        chance, ticket = random.Random(self.o.seed * 1000 + number), None
        while now() < self.stop_at:
            things = [["phone"], ["port-%d" % PORT], ["phone", "port-%d" % PORT]][chance.choices((0, 1, 2), (45, 45, 10))[0]]
            kind = chance.choices(("run", "now", "start", "claim"), (45, 15, 20, 20))[0]
            if kind == "start" and ticket and not self.ticket_over(ticket):
                kind = "run"                            # an agent keeps one ticket at a time
            ask = self.new(number, kind, things)
            try:
                if kind == "start":
                    self.start(ask)
                    if ask.get("tickets"):
                        ticket = ask
                        self.tickets.append(ask)
                elif kind == "claim":
                    self.claim(ask)
                else:
                    self.run(ask, 0 if kind == "now" else chance.choice([None, None, 1, 0.1]))
            except Exception as error:                  # noqa: BLE001
                ask["trouble"] = "%s: %s" % (type(error).__name__, error)
            time.sleep(chance.uniform(0, 0.6))

    def ticket_over(self, ask):
        state = (load(self.b.home("tickets", ask["tickets"][0] + ".json")) or {}).get("state")
        return state not in ("waiting", "running")

    # -------------------------------------------------- watching for a standstill while it happens

    def use_of_things(self):
        """{thing: [(start, end or None if it still goes on, name)]} from the jobs' own notes."""
        found = {"phone": [], "port-%d" % PORT: []}
        starts, ends = {}, {}
        for e in self.b.events():
            if e["what"] == "start":
                starts[(e["job"], e["pid"])] = e
            elif e["what"] == "end":
                ends[(e["job"], e["pid"])] = e["t"]
        for key, e in starts.items():
            end = ends.get(key)
            if end is None and not alive(key[1]):
                end = self.asks.get(key[0], {}).get("killed_done") or e["t"]
            for thing in e["things"]:
                found[thing].append((e["t"], end, key[0]))
        return {thing: sorted(uses) for thing, uses in found.items()}

    def waiters(self, thing, since, started):
        return [a for a in list(self.asks.values()) if a["things"] == [thing] and not a["over"] and not a["killed"] and
                a["name"] not in started and a["asked"] + 3 < since]

    def watch(self):
        """A thing free for 10 seconds while somebody waits: keep the board as evidence, and leave it alone. TIED: two in line
        asked at the same time, which says nothing yet about the cause."""
        told = {}
        while not self.b.over.wait(2):
            uses = self.use_of_things()
            for thing, seen in uses.items():
                if any(end is None for _, end, _ in seen):
                    continue
                last = max([end for _, end, _ in seen] or [self.begun])
                waiting = self.waiters(thing, now() - 10, {name for _, _, name in seen})
                if now() - last < 10 or not waiting or told.get(thing) == last:
                    continue
                board = load(self.b.home("board.json")) or {}
                line = [q for q in board.get("queue", []) if alive(q.get("pid"), q.get("pid_start"))]
                ats = collections.Counter(q.get("at") for q in line)
                tied = [q for q in line if ats[q.get("at")] > 1 and thing in q["resources"]]
                stall = dict(thing=thing, t=now(), free_for=round(now() - last, 1), kind="TIED" if tied else "OTHER",
                             waiting=[w["name"] for w in waiting], line=line, holds=board.get("holds"), down=board.get("down"),
                             lock=os.path.exists(self.b.home("board.json.lock")), computer=load(self.b.home("computer.json")),
                             tick=time.time())
                told[thing] = last
                self.stalls.append(stall)
                print("STALL %s: %s free for %.1f s, %d wait; %s" % (stall["kind"], thing, now() - last, len(waiting),
                                                                     [(q["job"], q["at"], q.get("why")) for q in line][:6]), flush=True)

    # -------------------------------------------------- judging

    def judge(self):
        b, events = self.b, self.b.events()
        kinds = collections.Counter(e["what"] for e in events)
        looks = [e for e in events if e["what"] == "looks"]
        waited, held = (sorted(x for e in looks for x in e[k]) for k in ("waited", "held"))
        if waited:                                      # the board's lock: how long waited for, how long held
            b.result["lock"] = dict(looks=sum(e["looks"] for e in looks), saves=sum(e["saves"] for e in looks), **{
                "%s_%s_ms" % (name, part): round(1000 * times[min(len(times) - 1, int(len(times) * share))], 1)
                for name, times in (("waited", waited), ("held", held))
                for part, share in (("middle", 0.5), ("95th", 0.95), ("longest", 1.0))})
        starts, ends = collections.Counter(), collections.Counter()
        for e in events:
            if e["what"] == "start":
                starts[e["job"]] += 1
            elif e["what"] == "end":
                ends[e["job"]] += 1
        history = [h for h in b.history() if h["kind"] == "released"]
        outcome = collections.defaultdict(list)
        for h in history:
            outcome[h["job"]].append(h.get("outcome"))
        wrong = []
        for ask in self.asks.values():
            name, ran, code = ask["name"], starts[ask["name"]], ask["code"]
            if ask.get("trouble"):
                wrong.append((name, "tester's trouble: " + ask["trouble"]))
            elif any("RAW Traceback" in s[1] for s in ask["said"]):
                wrong.append((name, "traceback"))
            elif ask["kind"] == "claim":
                if ran != (1 if code == 0 else 0) and not ask["killed"]:
                    wrong.append((name, "claim gave %s and its program ran %d times" % (code, ran)))
                elif code not in (0, 75):
                    wrong.append((name, "claim gave %s" % code))
            elif ask["killed"]:
                if ran > 1:
                    wrong.append((name, "killed, ran %d times" % ran))
                if ran == 1 and not outcome[name]:
                    wrong.append((name, "its runner was killed while it ran, and nothing says it was lost"))
                if ask.get("tickets") and ask.get("state") not in ("lost", "done", "failed"):
                    wrong.append((name, "killed ticket says %s" % ask.get("state")))
            elif ask.get("tickets"):
                different = len(set(ask["tickets"]))
                if different > 1:
                    pair = [load(b.home("tickets", t + ".json")) or {} for t in sorted(set(ask["tickets"]))]
                    pair.sort(key=lambda t: str(t.get("created")))
                    if str(pair[1].get("created")) < str(pair[0].get("ended")):
                        wrong.append((name, "one command got two tickets at one time"))
                if ran != different or ends[name] != different:
                    wrong.append((name, "ticket %s: ran %d times, ended %d times" % (ask.get("state"), ran, ends[name])))
                elif code != ask["expect"]:
                    wrong.append((name, "ticket gave %s instead of %s (%s)" % (code, ask["expect"], ask.get("state"))))
            elif code == 75:
                if ran:
                    wrong.append((name, "gave 75 and yet it ran"))
            elif ran != 1 or ends[name] != 1 or code != ask["expect"]:
                wrong.append((name, "code %s instead of %s, ran %d times: %s" % (code, ask["expect"], ran, ask["said"][-2:])))
        overlaps, gaps, clashes = [], [], [e for e in events if e["what"] == "CLASH"]
        for thing, seen in self.use_of_things().items():
            for before, after in zip(seen, seen[1:]):
                if before[1] is None or after[0] < before[1] - 0.001:
                    overlaps.append((thing, before, after))
            edges = [(self.begun, self.begun, "the beginning")] + [s for s in seen if s[1]]
            for before, after in zip(edges, edges[1:] + [(self.ended, None, "the end")]):
                handed = after[0] - before[1]
                gaps.append(handed)
                for w in self.asks.values():            # one that wanted this alone and stood in line all that time
                    until = min([after[0]] + [w[k] for k in ("over", "killed") if w[k]] + [
                        s[0] for s in seen if s[2] == w["name"]])
                    waited = until - max(before[1], w["asked"] + 3)
                    if w["things"] == [thing] and waited > 10:
                        known = [s for s in self.stalls if s["thing"] == thing and before[1] - 1 <= s["t"] <= after[0] + 1]
                        overlaps_with = "TIED" if any(s["kind"] == "TIED" for s in known) else "OTHER"
                        self.long_gaps.append(dict(thing=thing, free_for=round(handed, 1), kind=overlaps_with, waiter=w["name"],
                                                   waited=round(waited, 1), reason=[s[1] for s in w["said"]][-1:], t=before[1]))
                        break
        lock_busy = sum("changing the board" in s[1] for a in self.asks.values() for s in a["said"])
        reasons = collections.Counter(re.sub(r"\d+(\.\d+)?", "#", re.sub(r"in use by .*", "in use by", s[1]))[:90]
                                      for a in self.asks.values() for s in a["said"])
        handed = sorted(g for g in gaps if g >= 0) or [0]
        r = b.result
        r.update(asked=len(self.asks), by_kind=collections.Counter(a["kind"] for a in self.asks.values()),
                 ran=sum(starts.values()), told_to_wait=sum(a["code"] == 75 for a in self.asks.values()),
                 killed=collections.Counter(a["how"] for a in self.asks.values() if a["killed"]),
                 reported_lost=sum(h.get("outcome") == "lost" for h in history), clashes=clashes, overlaps=overlaps, wrong=wrong,
                 stalls=self.stalls, long_gaps=self.long_gaps, middle_handover=round(statistics.median(handed), 2),
                 slowest_handover=round(handed[-1], 2), events=kinds, board_busy=lock_busy, reasons=reasons.most_common(12),
                 witness_late=[e for e in events if e["what"] == "witness_late"],
                 port_refused=[e for e in events if e["what"] == "port_refused"],
                 slowest_ending=max([e["gone_after"] or 9 for e in events if "gone_after" in e] or [0]),
                 live_called_gone=[e for e in events if e["what"] in ("LIVE_CALLED_GONE", "LIVE_PLACE_TAKEN", "TWO_ON_BOARD")])
        print(json.dumps({k: v for k, v in r.items() if k not in ("stalls",)}, indent=1, default=str)[:12000])
        with open(os.path.join(b.folder, "asks.json"), "w") as f:
            json.dump(list(self.asks.values()), f, indent=1)
        b.check(not clashes and not overlaps, "never two holders at once (%d uses, %d clashes, %d overlaps)" % (
            sum(starts.values()), len(clashes), len(overlaps)))
        b.check(not r["port_refused"], "the port was free for each job that got it (%d refused)" % len(r["port_refused"]))
        b.check(not [w for w in wrong], "each job once, its own exit code, none lost in silence (%d wrong: %s)" % (
            len(wrong), wrong[:8]))
        b.check(not self.long_gaps, "no standstill over 10 s (%d, of them with two asks of one time in line: %d): %s" % (
            len(self.long_gaps), sum(g["kind"] == "TIED" for g in self.long_gaps), self.long_gaps[:3]))
        b.check(not r["live_called_gone"], "no living program was called gone (%d)" % len(r["live_called_gone"]))
        board = load(b.home("board.json")) or {}
        b.check(not board.get("holds"), "no booking is left (%d)" % len(board.get("holds", [])))

    def go(self):
        b = self.b
        seen, last = [], time.time()
        while len(seen) < 5:                            # how fine this Python's clock is: ties come from here
            t = time.time()
            if t != last:
                seen.append(t - last)
                last = t
        b.result["clock_step_ms"] = round(1000 * statistics.median(seen), 4)
        print("clock step %.4f ms" % b.result["clock_step_ms"])
        b.open_page()
        self.begun, self.long_gaps = now(), []
        self.stop_at = self.begun + self.o.seconds
        watch = threading.Thread(target=self.watch, daemon=True)
        watch.start()
        agents = [threading.Thread(target=self.agent, args=(n,), daemon=True) for n in range(self.o.agents)]
        for one in agents:
            one.start()
        for one in agents:
            one.join(max(1, self.stop_at + 120 - now()))
        b.check(not any(one.is_alive() for one in agents), "every agent came back")
        for thread in self.tail:
            thread.join(15)
        ends = [threading.Thread(target=self.ticket_end, args=(ask,), daemon=True) for ask in self.tickets]
        for place in range(0, len(ends), 10):           # ten agents at a time ask how their tickets went
            for one in ends[place:place + 10]:
                one.start()
            for one in ends[place:place + 10]:
                one.join(170)
        self.ended = now()
        time.sleep(3)
        b.sl("status")
        b.close_page()
        self.judge()
        return b.finish()


# ================================================================ speed

def speed(options):
    b = Bench("speed")
    nothing = [PY, "-I", "-S", "-c", "pass"]
    programs = {"small": [PY, PROGRAM], "full": [PY, os.path.abspath(options.full)]}
    homes = {name: os.path.join(b.folder, "home-" + name) for name in programs}

    def timed(words, home=None):
        begun = now()
        child = b.popen(words, stdout=subprocess.DEVNULL, env={"STUDIO_LOCK_HOME": home} if home else {})
        code = child.wait()
        return now() - begun, code

    def middle(which, times, codes):
        ran = [timed(programs[which] + ["run", "--wait", "1", "--"] + nothing, homes[which]) for _ in range(times)]
        codes += [c for _, c in ran if c]
        return [t for t, _ in ran]
    r, codes = b.result, []
    for which in programs:
        middle(which, 3, codes)
    alone, took = [], {"small": [], "full": []}
    for _ in range(30):                                 # taking turns, so a slow moment hits all three
        alone.append(timed(nothing)[0])
        for which in programs:
            took[which] += middle(which, 1, codes)
    r["command_alone_ms"] = round(1000 * statistics.median(alone), 1)
    for which in programs:
        r[which + "_idle_adds_ms"] = round(1000 * (statistics.median(took[which]) - statistics.median(alone)), 1)
        r[which + "_idle_slowest_ms"] = round(1000 * (max(took[which]) - statistics.median(alone)), 1)
    for which in programs:                              # 20 jobs wait for a phone that is in use
        env = {"STUDIO_LOCK_HOME": homes[which]}
        hold = [PY, "-c", "import sys,time; time.sleep(float(sys.argv[1]))"]
        timed(programs[which] + ["run", "phone", "--wait", "1", "--"] + hold + ["1"], homes[which])      # measured once
        holder = b.popen(programs[which] + ["run", "phone", "--"] + hold + ["600"], env=env, stdout=subprocess.DEVNULL)
        time.sleep(4)
        line = [b.popen(programs[which] + ["run", "phone", "--wait", "30", "--owner", "agent%d" % n, "--job", "waiter " + WORDS[n],
                                           "--"] + hold + ["1"], env=env, stdout=subprocess.DEVNULL) for n in range(20)]
        time.sleep(25)
        waiting = sum(one.poll() is None for one in line)
        busy = [timed(nothing)[0] for _ in range(30)]
        ran = middle(which, 30, codes)
        r[which + "_waiting"] = waiting
        r[which + "_waiting_adds_ms"] = round(1000 * (statistics.median(ran) - statistics.median(busy)), 1)
        r[which + "_waiting_slowest_ms"] = round(1000 * (max(ran) - statistics.median(busy)), 1)
        r[which + "_waiting_command_alone_ms"] = round(1000 * statistics.median(busy), 1)
        b.check(waiting == 20 and holder.poll() is None, "%s: 20 jobs waited meanwhile (%d)" % (which, waiting))
        for one in line + [holder]:
            kill(one.pid)
            one.wait()
    r["raw"] = {which: [round(t, 4) for t in took[which]] for which in took}
    print(json.dumps({k: v for k, v in r.items() if k != "raw"}, indent=1))
    b.check(not codes, "every measured run gave exit code 0 %s" % codes)
    b.check(r["small_idle_adds_ms"] < r["full_idle_adds_ms"], "idle: small adds %s ms, full adds %s ms" % (
        r["small_idle_adds_ms"], r["full_idle_adds_ms"]))
    b.check(r["small_waiting_adds_ms"] < r["full_waiting_adds_ms"], "20 waiting: small adds %s ms, full adds %s ms" % (
        r["small_waiting_adds_ms"], r["full_waiting_adds_ms"]))
    return b.finish()


# ================================================================ a full processor

def job_busy(a):
    """_busy NAME SECONDS PROCESSES FOLDER: keeps that many processes calculating."""
    notes = Notes(os.path.join(a[3], "ev"), a[0])
    notes.add("start", job=a[0])
    end = "import time; e = time.time() + %s\nwhile time.time() < e: sum(range(10000))" % a[1]
    children = [subprocess.Popen([PY, "-c", end]) for _ in range(int(a[2]))]
    time.sleep(0.5)
    notes.add("priority", of="job", own=priority(), children=[priority(one.pid) for one in children])
    for one in children:
        one.wait()
    notes.add("end", job=a[0])
    os._exit(0)


def person(a):
    """_person KIND FOLDER: a program of the person's own, at normal priority. calculate: how long the same work takes, again and
    again; react: how late it wakes from a hundredth of a second of sleep; open: how long a small program takes to start."""
    kind, notes = a[0], Notes(os.path.join(a[1], "ev"), "person-" + a[0])
    notes.add("priority", of="person", own=priority(), children=[])
    while not os.path.exists(os.path.join(a[1], "watch-end")):
        begun = now()
        if kind == "calculate":
            sum(n * n for n in range(1500000))
        elif kind == "react":
            time.sleep(0.01)
        else:
            subprocess.run([PY, "-I", "-S", "-c", "pass"], stdin=subprocess.DEVNULL)
        notes.add(kind, took=round(now() - begun, 5))
        time.sleep({"calculate": 0.05, "react": 0.04, "open": 1.0}[kind])


def busy(options):
    """Agents ask for processor-heavy jobs, one every 3 seconds, on a machine where the person works too."""
    b = Bench("busy" if not options.bare else "busy-bare")
    if not options.bare:
        b.open_page()
        b.sl("run", "--owner", "agent", "--job", "busy", "--", PY, ME, "_busy", "busya", "1", "4", b.folder)     # its size is known
    people = [b.popen([PY, ME, "_person", kind, b.folder], stdout=subprocess.DEVNULL,
                      **({"creationflags": 0x20} if NT else {})) for kind in ("calculate", "react", "open")]
    time.sleep(3)
    quiet = now()
    time.sleep(30)
    full, commands = now(), []
    jobs = []
    for n in range(24):
        words = [] if options.bare else b.program + ["run", "--wait", "10", "--owner", "agent", "--job", "busy", "--"]
        jobs.append(b.popen(words + [PY, ME, "_busy", "busy" + WORDS[n], "60", str(os.cpu_count()), b.folder],
                            stdout=subprocess.DEVNULL))
        time.sleep(3)
        if not options.bare and n % 3 == 0:
            begun = now()
            b.sl("status")
            commands.append(now() - begun)
    done = now()
    open(os.path.join(b.folder, "watch-end"), "w").close()
    page = [t for t, _, _ in b.page_seen]
    if not options.bare:
        b.close_page()
    events = b.events()
    starts = sorted(e["t"] for e in events if e["what"] == "start" and e["t"] > full)
    ends = sorted(e["t"] for e in events if e["what"] == "end" and e["t"] > full)
    at_once = [sum(t <= x for t in starts) - sum(t <= x for t in ends) for x in (full + 15, full + 30, full + 45, done)]
    r = b.result
    r["priorities"] = dict(test=priority(), **{who: collections.Counter(str((e["own"], sorted(set(e["children"])))) for e in events
                                                                      if e["what"] == "priority" and e["of"] == who)
                                               for who in ("person", "job")})
    r.update(started=len(starts), at_once_after_15_30_45_72_s=at_once)
    for kind in ("calculate", "react", "open"):
        parts = {}
        for name, a, z in (("quiet", quiet, full), ("full", full + 15, done)):
            took = sorted(e["took"] for e in events if e["what"] == kind and a <= e["t"] <= z)
            parts[name] = dict(times=len(took), middle_ms=round(1000 * statistics.median(took), 1),
                               p95_ms=round(1000 * took[int(0.95 * len(took))], 1), slowest_ms=round(1000 * took[-1], 1))
        r[kind] = dict(parts, times_slower=round(parts["full"]["middle_ms"] / parts["quiet"]["middle_ms"], 2))
    if page:
        r["page_ms"] = dict(middle=round(1000 * statistics.median(page)), slowest=round(1000 * max(page)))
        r["status_command_ms"] = dict(middle=round(1000 * statistics.median(commands)), slowest=round(1000 * max(commands)))
    print(json.dumps(r, indent=1, default=str))
    for child in jobs + people:
        kill(child.pid)
    for child in jobs:                                  # and what they started
        child.wait()
    return b.finish()


# ================================================================ how much free memory wobbles by itself

def wobble(options):
    """Free memory and commit once a second: on a quiet machine, then while ordinary jobs run that keep no more and more."""
    b = Bench("wobble")
    work = """import os, sys, tempfile, compileall, shutil, sysconfig, json, zipfile
folder = tempfile.mkdtemp()
lib = sysconfig.get_paths()["stdlib"]
for name in ("json", "email", "unittest", "asyncio", "xml", "http", "logging", "concurrent"):
    shutil.copytree(os.path.join(lib, name), os.path.join(folder, name), ignore=shutil.ignore_patterns("__pycache__"))
compileall.compile_dir(folder, quiet=2, workers=int(sys.argv[1]))
rows = [{"n": n, "t": str(n) * 5} for n in range(300000)]
json.loads(json.dumps(rows))
with zipfile.ZipFile(os.path.join(folder, "z.zip"), "w", zipfile.ZIP_DEFLATED) as z:
    for top, _, files in os.walk(folder):
        for f in files:
            if f != "z.zip": z.write(os.path.join(top, f))
shutil.rmtree(folder, ignore_errors=True)
"""
    stop = now() + 100000

    def agent(n):
        while now() < stop_at[0]:
            b.popen(b.program + ["run", "--wait", "5", "--owner", "agent%d" % n, "--", PY, "-c", work, "2"],
                    stdout=subprocess.DEVNULL).wait()
    stop_at = [stop]
    for part in ("quiet", "ordinary jobs"):
        agents = []
        if part != "quiet":
            agents = [threading.Thread(target=agent, args=(n,), daemon=True) for n in range(4)]
            for one in agents:
                one.start()
            time.sleep(15)
        else:
            time.sleep(20)
        seen = []
        for _ in range(121):
            begun = now()
            seen.append(memory())
            time.sleep(max(0, begun + 1 - now()))
        stop_at[0] = 0
        for one in agents:
            one.join(60)
        stop_at[0] = stop
        for what in ("free", "committed"):
            if seen[0][what] is None:
                continue
            falls = [(x[what] - y[what]) * (1 if what == "free" else -1) for x, y in zip(seen, seen[1:])]
            sizes = sorted(abs(f) for f in falls)
            b.result["%s, %s" % (part, what)] = one = dict(
                middle=round(statistics.median(sizes), 3), p95=round(sizes[int(0.95 * len(sizes))], 3), largest=round(sizes[-1], 3),
                largest_fall=round(max(falls), 3), falls_over={str(x): sum(f > x for f in falls) for x in (0.02, 0.05, 0.1, 0.2)},
                three_level={str(x): sum(all(f <= x for f in falls[i:i + 3]) for i in range(len(falls) - 2)) for x in (0, 0.1)},
                all=[round(f, 3) for f in falls])
            print("%-14s %-10s %s" % (part, what, {k: v for k, v in one.items() if k != "all"}), flush=True)
    return b.finish()


# ================================================================

if __name__ == "__main__":
    inner = {"_mem": job_memory, "_short": job_short, "_user": job_user, "_watch": watcher, "_sl": observed,
             "_busy": job_busy, "_person": person}
    if sys.argv[1:2] and sys.argv[1] in inner:
        sys.exit(inner[sys.argv[1]](sys.argv[2:]))
    top = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawTextHelpFormatter)
    top.add_argument("what", choices=["overload", "nolock", "clash", "speed", "wobble", "busy"])
    top.add_argument("--ballast", type=float, default=0.0)
    top.add_argument("--seed", type=int, default=1)
    top.add_argument("--program", help="overload: another version of studio_lock.py to test in place of this one")
    top.add_argument("--bare", action="store_true", help="busy: the same jobs with no Studio Lock")
    top.add_argument("--observe", action="store_true", help="overload: write down each reading Studio Lock takes and acts on")
    top.add_argument("--rounds", type=int, default=2)
    top.add_argument("--total", type=float, help="pretend the machine has this many GB (to try this script itself)")
    top.add_argument("--surprise", type=int, default=0, metavar="N", help="the N biggest jobs were measured as small before")
    top.add_argument("--plain", action="store_true")
    top.add_argument("--agents", type=int, default=40)
    top.add_argument("--seconds", type=float, default=180)
    top.add_argument("--full")
    chosen = top.parse_args()
    if NT:                                              # GitHub runs its steps below normal; a person's agents run at normal
        K.GetCurrentProcess.restype = ctypes.c_void_p
        K.SetPriorityClass(ctypes.c_void_p(K.GetCurrentProcess()), 0x20)
        print("priority: %s" % priority(), flush=True)
    sys.exit(overload(chosen) if chosen.what == "overload" else overload(chosen, False) if chosen.what == "nolock" else
             Clash(chosen).go() if chosen.what == "clash" else wobble(chosen) if chosen.what == "wobble" else
             busy(chosen) if chosen.what == "busy" else speed(chosen))
