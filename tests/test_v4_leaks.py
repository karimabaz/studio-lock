"""Studio Lock 4, efficiency and leak review: long-lived processes stay flat. Run: python -m unittest discover tests.
Each test uses a throwaway folder; no test signals a process it didn't start or installs a service."""
import json
import os
import shutil
import socket
import stat
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

ROOT = os.path.dirname(SCRIPT)


@unittest.skipUnless(os.name == "nt", "Windows performance counters")
class PdhTypesOnce(unittest.TestCase):
    """Leak 1: a disk or graphics reading made a new ctypes pointer type each time, which ctypes keeps for good."""
    def test_readings_add_no_types(self):
        import ctypes
        cache = getattr(ctypes, "_pointer_type_cache", None)
        if cache is None:
            self.skipTest("this Python keeps pointer types on the class (nothing to leak)")
        path = r"\Processor(_Total)\% Processor Time"
        sl.pdh_values([path])
        n = len(cache)
        for _ in range(40):
            sl.pdh_values([path])
        self.assertEqual(len(cache), n)


@unittest.skipIf(os.name == "nt", "the job object counts a Windows job's processes")
class SamplerForgets(Base):
    """Leak 2: a watched job's sampler kept every process the job ever started, for the whole run."""
    def test_ended_processes_are_forgotten_and_live_ones_kept(self):
        self.in_home()
        root, daemonized = 4000, 4001
        table = {root: [1, root, 0.1, "make", 1.0], daemonized: [1, 4001, 0.1, "server", 1.0]}
        with mock.patch.object(sl, "proc_table", return_value=dict(table)), \
                mock.patch.object(sl, "pid_start", return_value=1):
            s = sl.Sampler(["make"])
        s.gpu_on, s.disk0 = False, None
        s.seen[daemonized] = (1, "x")                   # it left the tree but still runs: a possible leftover
        for i in range(48):                             # four minutes of a build starting compilers
            t = dict(table)
            t[5000 + i] = [root, root, 0.2, "cc1", 0.5]
            with mock.patch.object(sl, "proc_table", return_value=t), \
                    mock.patch.object(sl, "pid_start", return_value=1):
                s.sample(root)
        self.assertIn(daemonized, s.seen)
        self.assertIn(5047, s.seen)                     # the newest is still there between looks
        self.assertLessEqual(len(s.seen), 13)           # not all 48

    def test_a_failed_reading_forgets_nothing(self):
        self.in_home()
        with mock.patch.object(sl, "proc_table", return_value={}):
            s = sl.Sampler(["make"])
        s.gpu_on, s.disk0, s.n = False, None, 11
        s.seen.update({4001: (1, "x"), 4002: (1, "y")})
        with mock.patch.object(sl, "proc_table", return_value={}):   # ps timed out under a heavy build
            s.sample(4000)
        self.assertEqual(sorted(s.seen), [4001, 4002])


class TimingKept(Base):
    """Leak 3: timing tags kept for runs another process released (the MCP mode releases for agents)."""
    def test_at_most_a_few(self):
        self.in_home()
        sl.LAST_TIMING.clear()
        holds = [self.hold(1, id="h%03d" % i, owner="a", crowd=0) for i in range(100)]
        self.board(holds)
        for h in holds:
            self.assertEqual(sl.release("a", h["id"], quiet=True), 0)
        self.assertLessEqual(len(sl.LAST_TIMING), 64)
        self.assertIn("h099", sl.LAST_TIMING)
        sl.LAST_TIMING.clear()


CHILD = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
import studio_lock as sl
c = sys.argv[2]
n = int(open(c).read()) if os.path.exists(c) else 0
open(c, "w").write(str(n + 1))
with open(c + ".ppid", "a") as f:
    f.write("%d\n" % os.getppid())
if n == 0 and sys.argv[3] in ("handback", "stale"):
    sl._handback()                    # started by a restart: hands back to its starter and ends here
    sys.exit(98)
sys.exit(int(sys.argv[4]))
"""

PARENT = r"""
import os, sys
sys.path.insert(0, sys.argv[1])
import studio_lock as sl
sl.IS_WIN = True                      # the Windows path: start the new code and wait for it
real = sl.pid_start


def pid_start(pid):                   # this system's own reading, as the child (not on the Windows path) makes it
    sl.IS_WIN = False
    try:
        return real(pid)
    finally:
        sl.IS_WIN = True


if sys.platform != "win32":
    sl.pid_start = pid_start
sl._restart.update(argv=["status"])
child = [sys.executable, "-c", sys.argv[2], sys.argv[1], sys.argv[3], sys.argv[4], sys.argv[5]]
sl.self_command = lambda argv, py=None, script=None: child
if sys.argv[4] == "stale":            # the mark can't be removed (an antivirus holding the new file, say)
    real_remove = os.remove
    os.remove = lambda p: (_ for _ in ()).throw(OSError("locked")) if "handback-" in p else real_remove(p)
sl.restart()
"""


class HandBack(Base):
    """Leak 4 (Windows): every change to the file while the service or dashboard ran left one more waiting process.
    Now a restarted process hands back to the first one, which starts the new code itself."""
    def go(self, mode, code):
        counter = os.path.join(self.home, "count")
        p = subprocess.run([sys.executable, "-c", PARENT, ROOT, CHILD, counter, mode, str(code)],
                           env=self.env, capture_output=True, text=True, timeout=60)
        with open(counter + ".ppid") as f:
            ppids = [int(x) for x in f.read().split()]
        return p, ppids

    def test_the_first_process_starts_the_new_code(self):
        p, ppids = self.go("handback", 7)
        self.assertEqual(p.returncode, 7, p.stderr)
        self.assertEqual(len(ppids), 2)
        self.assertEqual(len(set(ppids)), 1)            # both started by the same first process: no chain
        self.assertFalse([n for n in os.listdir(self.home) if n.startswith("handback-")])

    def test_a_job_exit_code_that_looks_alike_never_starts_it_again(self):
        p, ppids = self.go("plain", sl.RESTART_CODE)
        self.assertEqual(p.returncode, sl.RESTART_CODE)
        self.assertEqual(len(ppids), 1)                 # no mark: an ordinary exit code, passed on

    def test_a_mark_left_behind_never_counts_for_the_next_start(self):
        p, ppids = self.go("stale", sl.RESTART_CODE)   # handed back once, then the job itself exits alike
        self.assertEqual(p.returncode, sl.RESTART_CODE, p.stderr)
        self.assertEqual(len(ppids), 2)                 # never a third start: the job never runs twice

    def test_a_stray_value_is_ignored(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_RESTARTED_BY": "1:2:zz"}):
            self.assertIsNone(sl._handback())          # returns: not started by a restart
            self.assertNotIn("STUDIO_LOCK_RESTARTED_BY", os.environ)


PARENT_OF = ("import os, subprocess, sys; pp = os.getppid(); print(pp); "
             "print(subprocess.run(['ps', '-o', 'args=', '-p', str(pp)], capture_output=True, text=True).stdout.strip()); "
             "print(subprocess.run(['ps', '-o', 'rss=', '-p', str(pp)], capture_output=True, text=True).stdout.strip()); "
             "print(os.environ.get('STUDIO_LOCK_LEAN'))")


@unittest.skipIf(os.name == "nt", "Windows can't start a process again in place")
@unittest.skipIf(sys.version_info < (3, 10), "before Python 3.10 the interpreter's flags can't be kept, so no lean start")
class LeanStart(Base):
    """A long-lived command started as a script starts again from the compiled copy, in the same process."""
    def job(self, script):
        p = subprocess.Popen([sys.executable, script, "run", "--owner", "a", "--job", "j", "--minutes", "1",
                              "--type", "install", "--", sys.executable, "-c", PARENT_OF], env=self.env,
                             cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True,
                             stdin=subprocess.DEVNULL)
        out = p.communicate(timeout=120)[0]
        lines = [x for x in out.splitlines() if not x.startswith("studio_lock:")]
        return p, lines

    def test_same_process_compiled_copy(self):
        p, (pp, args, rss, lean) = self.job(SCRIPT)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(int(pp), p.pid)                # the same process the agent started
        self.assertEqual(args.split()[1], "-c")         # now running from the compiled copy (the boot line)
        self.assertEqual(lean, "None")                  # the job never sees Studio Lock's own hand-off
        print("\nlean run: %s KB resident while its job ran" % rss)

    def copy(self):
        d = tempfile.mkdtemp(prefix="studio-lock-folder-")
        self.addCleanup(shutil.rmtree, d, True)
        script = os.path.join(d, "studio_lock.py")
        shutil.copy(SCRIPT, script)
        return d, script

    def test_nothing_is_left_beside_the_file(self):
        d, script = self.copy()
        p, (pp, args, rss, lean) = self.job(script)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(args.split()[1], "-c")
        self.assertEqual(sorted(os.listdir(d)), ["studio_lock.py"])         # no __pycache__ in someone's folder
        kept = [f for _, _, fs in os.walk(os.path.join(self.home + "-private", "pycache")) for f in fs]
        self.assertTrue(any(f.startswith("studio_lock.") and f.endswith(".pyc") for f in kept), kept)

    def test_the_first_start_after_an_update_is_lean_too(self):
        d, script = self.copy()                         # a fresh home: no compiled copy yet, as after an update
        p, (pp, args, rss, lean) = self.job(script)
        self.assertEqual(args.split()[1], "-c")
        p2, (pp2, args2, rss2, lean2) = self.job(script)   # the next start, from the compiled copy now kept
        if rss.strip().isdigit() and rss2.strip().isdigit():
            # Compiled before the restart, not by the new process: the first start is as small as the next one.
            # Compiling the file from its text leaves about 30 MB behind, so 10 MB of slack tells the two apart on
            # any computer (a resident size alone doesn't: about 26 MB on Linux, about 41 MB on a macOS runner).
            self.assertLess(int(rss), int(rss2) + 10000, (rss, rss2))

    def test_a_new_home_is_this_users_alone(self):
        home = os.path.join(self.home, "fresh-home")
        old = os.umask(0o022)
        try:
            p = subprocess.run([sys.executable, SCRIPT, "run", "--owner", "a", "--job", "j", "--minutes", "1",
                                "--type", "install", "--", sys.executable, "-c", "pass"], cwd=self.cwd,
                               env=dict(self.env, STUDIO_LOCK_HOME=home), capture_output=True, text=True, timeout=120)
        finally:
            os.umask(old)
        self.assertEqual(p.returncode, 0, p.stderr)
        self.assertEqual(stat.S_IMODE(os.stat(home).st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(home + "-private").st_mode), 0o700)
        self.assertEqual(stat.S_IMODE(os.stat(os.path.join(home + "-private", "pycache")).st_mode), 0o700)

    def test_an_empty_home_setting_means_the_usual_home(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": ""}):
            self.assertEqual(sl.home_dir(), os.path.abspath(os.path.expanduser("~/.studio-lock")))

    def test_a_folder_it_cant_write_still_starts_lean(self):
        d, script = self.copy()
        os.chmod(d, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, d, stat.S_IRWXU)
        p, (pp, args, rss, lean) = self.job(script)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(int(pp), p.pid)
        self.assertEqual(args.split()[1], "-c")         # the compiled copy lives in Studio Lock's own home


def listening(pids):
    """Every listening TCP socket and bound UDP socket owned by these processes: [(protocol, local address)]."""
    pids = {int(x) for x in pids}
    out = []
    if sys.platform.startswith("linux"):
        inodes = set()
        for pid in pids:
            try:
                for fd in os.listdir("/proc/%d/fd" % pid):
                    try:
                        link = os.readlink("/proc/%d/fd/%s" % (pid, fd))
                    except OSError:
                        continue
                    if link.startswith("socket:["):
                        inodes.add(link[8:-1])
            except OSError:
                continue
        for name in ("tcp", "tcp6", "udp", "udp6"):
            try:
                with open("/proc/net/" + name) as f:
                    rows = f.read().splitlines()[1:]
            except OSError:
                continue
            for row in rows:
                x = row.split()
                if len(x) > 9 and x[9] in inodes and (name.startswith("udp") or x[3] == "0A"):
                    out.append((name, x[1]))
    elif sys.platform == "darwin":
        for flag in ("-iTCP -sTCP:LISTEN", "-iUDP"):
            r = subprocess.run(["lsof", "-nP", "-a", "-p", ",".join(map(str, pids))] + flag.split(),
                               capture_output=True, text=True)
            out += [("lsof", line) for line in r.stdout.splitlines()[1:]]
    else:
        r = subprocess.run(["netstat", "-ano"], capture_output=True, text=True)
        for line in r.stdout.splitlines():
            x = line.split()
            if len(x) >= 4 and x[0] in ("TCP", "UDP") and x[-1].isdigit() and int(x[-1]) in pids and (
                    x[0] == "UDP" or "LISTENING" in line):
                out.append((x[0], x[1]))
    return out


class NoOpenDoors(Base):
    """Studio Lock opens no port by default: the service, a waiting run, a running job's watcher and the MCP mode
    listen on nothing. Only the dashboard listens, when the person starts it, on 127.0.0.1 alone."""
    def spawn(self, *args, **kw):
        p = subprocess.Popen([sys.executable, SCRIPT] + list(args), env=self.env, cwd=self.cwd,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kw)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        return p

    def test_no_port_by_default(self):
        import time
        procs = [self.spawn("service", "run", "--seconds", "30", stdin=subprocess.DEVNULL),
                 self.spawn("mcp", stdin=subprocess.PIPE),
                 self.spawn("run", "--owner", "a", "--job", "long", "--minutes", "5", "--mem", "40", "--", sys.executable,
                            "-c", "import time; time.sleep(25)", stdin=subprocess.DEVNULL)]
        time.sleep(4)
        procs.append(self.spawn("run", "--owner", "b", "--job", "waits", "--minutes", "5", "--mem", "40", "--wait",
                                "1", "--", sys.executable, "-c", "pass", stdin=subprocess.DEVNULL))
        time.sleep(4)
        alive = [p.pid for p in procs if p.poll() is None]
        self.assertGreaterEqual(len(alive), 3)
        self.assertEqual(listening(alive), [])

    def test_the_dashboard_listens_on_this_computer_only(self):
        import time
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        p = self.spawn("dashboard", "--foreground", "--port", str(port), stdin=subprocess.DEVNULL)
        time.sleep(4)
        got = listening([p.pid])
        self.assertTrue(got, "the dashboard should be listening")
        for proto, local in got:
            if sys.platform.startswith("linux"):
                self.assertEqual(local, "0100007F:%04X" % port)       # 127.0.0.1, this port, nothing else
            elif sys.platform == "darwin":
                self.assertIn("127.0.0.1:%d" % port, local)
            else:
                self.assertEqual(local, "127.0.0.1:%d" % port)


class Measure(Base):
    """Not a check: prints what Studio Lock's own steps cost on this system, so CI logs keep a record per system."""
    def test_print_costs(self):
        import time
        self.in_home()
        sl.proc_table()
        t0 = time.perf_counter()
        for _ in range(5):
            sl.proc_table()
        table = (time.perf_counter() - t0) / 5
        t0 = time.process_time()
        for _ in range(5):
            sl.proc_table()
        cpu = (time.process_time() - t0) / 5
        t0 = time.perf_counter()
        code, _ = self.cli("status")
        status = time.perf_counter() - t0
        print("\n%s: process list %.0f ms (%.0f ms of this process's processor, %d processes); status command %.0f ms"
              % (sys.platform, table * 1000, cpu * 1000, len(sl.proc_table()), status * 1000))


class PersonOnly(Base):
    """Pre-launch security pass: an agent can't lift the person's pause by a command, by the dashboard's button, or
    by a line in the config file."""
    def test_the_dashboard_only_tightens(self):
        import time
        import urllib.request
        self.in_home()
        sl.set_mode("paused", by="test")
        with socket.socket() as s_:
            s_.bind(("127.0.0.1", 0))
            port = s_.getsockname()[1]
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(port)], env=self.env,
                             cwd=self.cwd,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        line = p.stdout.readline()
        key = line.split("?t=")[1].split()[0]
        time.sleep(0.5)

        def post(mode):
            req = urllib.request.Request("http://127.0.0.1:%d/api/mode" % port, data=json.dumps({"mode": mode}).encode(),
                                         headers={"x-studio-token": key, "origin": "http://127.0.0.1:%d" % port,
                                                  "content-type": "application/json"}, method="POST")
            try:
                with urllib.request.urlopen(req, timeout=10) as r:
                    return r.status
            except urllib.error.HTTPError as e:
                return e.code
        self.assertEqual(post("normal"), 403)          # an agent that started the page has its key: still no
        self.assertEqual(sl.mode_now()["mode"], "paused")
        sl.set_mode("normal", by="test")
        self.assertEqual(post("paused"), 200)          # asking for less is fine from anyone
        self.assertEqual(sl.mode_now()["mode"], "paused")


if __name__ == "__main__":
    unittest.main()
