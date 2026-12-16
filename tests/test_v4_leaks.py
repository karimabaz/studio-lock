"""Studio Lock 4, efficiency and leak review: long-lived processes stay flat. Run: python -m unittest discover tests.
Each test uses a throwaway folder; no test signals a process it didn't start or installs a service."""
import os
import shutil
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
if n == 0 and sys.argv[3] == "handback":
    sl._handback()                    # started by a restart: hands back to its starter and ends here
    sys.exit(98)
sys.exit(int(sys.argv[4]))
"""

PARENT = r"""
import sys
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
        p, ppids = self.go("plain", sl.RESTART_HANDBACK % 256)
        self.assertEqual(p.returncode, sl.RESTART_HANDBACK % 256)
        self.assertEqual(len(ppids), 1)                 # no mark: an ordinary exit code, passed on

    def test_a_stray_value_is_ignored(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_RESTARTED_BY": "1:2:zz"}):
            self.assertIsNone(sl._handback())          # returns: not started by a restart
            self.assertNotIn("STUDIO_LOCK_RESTARTED_BY", os.environ)


PARENT_OF = ("import os, subprocess, sys; pp = os.getppid(); print(pp); "
             "print(subprocess.run(['ps', '-o', 'args=', '-p', str(pp)], capture_output=True, text=True).stdout.strip()); "
             "print(subprocess.run(['ps', '-o', 'rss=', '-p', str(pp)], capture_output=True, text=True).stdout.strip()); "
             "print(os.environ.get('STUDIO_LOCK_LEAN'))")


@unittest.skipIf(os.name == "nt", "Windows can't start a process again in place")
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
        self.assertIn(" -c ", " %s " % args)          # now running from the compiled copy
        self.assertEqual(lean, "None")                  # the job never sees Studio Lock's own hand-off
        print("\nlean run: %s KB resident while its job ran" % rss)

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root can write anywhere")
    def test_a_folder_it_cant_write_runs_as_before(self):
        d = tempfile.mkdtemp(prefix="studio-lock-ro-")
        self.addCleanup(shutil.rmtree, d, True)
        script = os.path.join(d, "studio_lock.py")
        shutil.copy(SCRIPT, script)
        os.chmod(d, stat.S_IRUSR | stat.S_IXUSR)
        self.addCleanup(os.chmod, d, stat.S_IRWXU)
        p, (pp, args, rss, lean) = self.job(script)
        self.assertEqual(p.returncode, 0)
        self.assertEqual(int(pp), p.pid)
        self.assertNotIn(" -c ", " %s " % args)


if __name__ == "__main__":
    unittest.main()
