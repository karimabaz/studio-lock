"""Temporary (to be removed before this branch is done): where does a ticket's runner go on real Windows? Starts a ticket from
shells that end their children in different ways and says what became of the runner and of the job."""
import ctypes, glob, json, os, shutil, subprocess, sys, tempfile, threading, time
from ctypes import wintypes as W
SL = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__ if "__file__" in globals() else "x/x"))), "studio_lock.py")
k = ctypes.WinDLL("kernel32", use_last_error=True); adv = ctypes.WinDLL("advapi32", use_last_error=True)
for f in ("CreateJobObjectW", "OpenProcess"): getattr(k, f).restype = W.HANDLE
k.AssignProcessToJobObject.argtypes = [W.HANDLE, W.HANDLE]; k.CloseHandle.argtypes = [W.HANDLE]
k.SetInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD]
KILL, OK_, SILENT = 0x2000, 0x800, 0x1000
class BASIC(ctypes.Structure): _fields_ = [("a", ctypes.c_int64), ("b", ctypes.c_int64), ("LimitFlags", W.DWORD), ("c", ctypes.c_size_t), ("d", ctypes.c_size_t), ("e", W.DWORD), ("f", ctypes.c_size_t), ("g", W.DWORD), ("h", W.DWORD)]
class EXT(ctypes.Structure): _fields_ = [("Basic", BASIC), ("io", ctypes.c_uint64 * 6), ("m", ctypes.c_size_t * 4)]
def job(flags):
    j = k.CreateJobObjectW(None, None); x = EXT(); x.Basic.LimitFlags = flags
    assert k.SetInformationJobObject(j, 9, ctypes.byref(x), ctypes.sizeof(x)), ctypes.get_last_error(); return j
GATE = "import sys,subprocess; sys.stdin.readline(); sys.exit(subprocess.call(sys.argv[1:]))"   # waits until it is in its job
def in_jobs(argv, flags, env):
    """argv, below a gate process that is in every job of `flags` (outermost first); (exit code, its output, the jobs)."""
    p = subprocess.Popen([sys.executable, "-c", GATE] + argv, stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, env=env)
    js = [job(f) for f in flags]
    for j in js:
        if not k.AssignProcessToJobObject(j, int(p._handle)): print("  assign failed", ctypes.get_last_error())
    out = p.communicate(b"\n", timeout=120)[0].decode("utf-8", "replace"); return p.returncode, out, js
def world(name):
    home = tempfile.mkdtemp(prefix="tk-") if not os.environ.get("DIAG_DIR") else os.path.join(os.environ["DIAG_DIR"], "tk%d" % time.time()); os.makedirs(home, exist_ok=True)
    return home, dict(os.environ, STUDIO_LOCK_HOME=os.path.join(home, "sl"), STUDIO_LOCK_TESTING="1", STUDIO_LOCK_V4_OWNERS="*", PYTHONUTF8="1", STUDIO_LOCK_FAKE_LIVE="cpu=5,avail=30,gpu=0", STUDIO_LOCK_CORES="64", STUDIO_LOCK_MEMORY_GB="64")
def cmd(home, n=0, owner="a"): return [sys.executable, SL, "start", "--owner", owner, "--job", "j%d" % n, "--minutes", "1", "--cpu", "1", "--mem", "1", "--", sys.executable, "-c", "import time; time.sleep(3); open(r'%s','w').write('ran')" % os.path.join(home, "ran%d" % n)]
def tickets(home):
    out = []
    for f in glob.glob(os.path.join(home, "sl", "tickets", "t*.json")):
        try: out.append(json.load(open(f, encoding="utf-8")))
        except (OSError, ValueError) as e: out.append({"id": f, "state": "unreadable %s" % e})
    return out
def look(home, env, label, after):
    time.sleep(after)
    for t in tickets(home)[:3]:
        r = subprocess.run([sys.executable, SL, "ticket", "status", t["id"]], env=env, capture_output=True, text=True, errors="replace") if t.get("host") else None
        print("  %s: state %s runner_pid %s job_pid %s ran %s | says: %s" % (label, t.get("state"), t.get("runner_pid"), t.get("job_pid"), os.path.exists(os.path.join(home, "ran0")), (r.stdout.strip()[:230] if r else "")), flush=True)
        log = os.path.join(home, "sl", "tickets", t["id"] + ".log")
        if os.path.exists(log): print("    log:", repr(open(log, encoding="utf-8", errors="replace").read()[-300:]))
def scenario(name, flags, close=True):
    home, env = world(name); print("==", name, flush=True)
    code, out, js = in_jobs(cmd(home), flags, env); print("  start exit %s: %s" % (code, out.strip()[:160]))
    if close:
        for j in reversed(js): k.CloseHandle(j)
    look(home, env, "after 5 s", 5); look(home, env, "after 65 s", 62); return home
if __name__ == "__main__":
    what = sys.argv[1]
    if what == "jobs":
        scenario("plain", []); scenario("job: kill on close, breakaway refused", [KILL]); scenario("job: kill on close, breakaway allowed (Codex's)", [KILL | OK_])
        scenario("outer job refuses, inner allows", [KILL, KILL | OK_]); scenario("job: breakaway refused, no kill", [0x20]) if 0 else None
    if what == "whoami":
        import getpass
        inj = W.BOOL(); k.GetCurrentProcess.restype = W.HANDLE; k.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)]
        k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(inj)); x = EXT(); n = W.DWORD()
        k.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p]
        ok = k.QueryInformationJobObject(None, 9, ctypes.byref(x), ctypes.sizeof(x), None)
        print("user", getpass.getuser(), "in a job", bool(inj.value), "its limits", hex(x.Basic.LimitFlags) if ok else "unreadable")
        for f, n in ((0x01000000, "breakaway"), (0, "plain")):
            try:
                p = subprocess.Popen([sys.executable, "-c", "import sys; sys.path.insert(0, r'%s'); sys.argv=['x','jobonly']; exec(open(r'%s').read())" % (os.path.dirname(os.path.abspath(__file__)), os.path.abspath(__file__))], creationflags=f | 0x08000000, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
                print("  child started with", n, "->", p.communicate()[0].strip()[-200:])
            except OSError as e: print("  child with", n, "refused:", e)
    if what == "jobonly":
        inj = W.BOOL(); k.GetCurrentProcess.restype = W.HANDLE; k.IsProcessInJob.argtypes = [W.HANDLE, W.HANDLE, ctypes.POINTER(W.BOOL)]
        k.IsProcessInJob(k.GetCurrentProcess(), None, ctypes.byref(inj)); x = EXT(); k.QueryInformationJobObject.argtypes = [W.HANDLE, ctypes.c_int, ctypes.c_void_p, W.DWORD, ctypes.c_void_p]
        ok = k.QueryInformationJobObject(None, 9, ctypes.byref(x), ctypes.sizeof(x), None); print("in a job", bool(inj.value), "limits", hex(x.Basic.LimitFlags) if ok else "unreadable")
    if what == "load":
        home, env = world("load"); n = 48; print("== %d tickets at once, every core busy" % n, flush=True)
        burn = [subprocess.Popen([sys.executable, "-c", "while 1: pass"]) for _ in range(2 * (os.cpu_count() or 2))]
        t0 = time.time(); ps = [subprocess.Popen(cmd(home, i, "o%d" % (i % 8)), env=env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for i in range(n)]
        seen = {}
        def watch():
            while time.time() - t0 < 200:
                for t in tickets(home):
                    if t.get("runner_pid"): seen.setdefault(t["id"], time.time())
                time.sleep(.2)
        threading.Thread(target=watch, daemon=True).start()
        outs = [p.communicate(timeout=190)[0].decode("utf-8", "replace") for p in ps]; print("  all starts returned after %.0f s; queued %d" % (time.time() - t0, sum("Queued as ticket" in o for o in outs)))
        for o in sorted({o.strip()[:110] for o in outs if "Queued as" not in o})[:4]: print("   other answer:", o)
        time.sleep(75); import datetime
        d = sorted(seen[t["id"]] - datetime.datetime.fromisoformat(t["created"]).timestamp() if t["id"] in seen else 999 for t in tickets(home)); [b.kill() for b in burn]
        print("  tickets %d; seconds from creation to runner: median %.1f max %.1f; never %d; states %s" % (len(d), d[len(d) // 2], max([x for x in d if x < 999] or [0]), sum(x == 999 for x in d), sorted({t.get("state") for t in tickets(home)})))
    if what == "shell":        # argv after "--" is a wrapper that ends with the place for the command (Codex's sandbox)
        wrap = sys.argv[sys.argv.index("--") + 1:]; home, env = world("shell"); print("== through:", " ".join(wrap)[:120], flush=True)
        try: r = subprocess.run(wrap + cmd(home), env=env, capture_output=True, text=True, errors="replace", timeout=180, stdin=subprocess.DEVNULL); print("  exit %s: %s" % (r.returncode, (r.stdout + r.stderr).strip()[-700:]))
        except subprocess.TimeoutExpired: print("  timed out")
        r = subprocess.run(wrap + [sys.executable, "-X", "utf8", os.path.abspath(__file__), "whoami"], env=env, capture_output=True, text=True, errors="replace", timeout=180, stdin=subprocess.DEVNULL); print("  inside:", (r.stdout + r.stderr).strip()[-600:])
        look(home, env, "after 5 s", 5); look(home, env, "after 65 s", 62)
