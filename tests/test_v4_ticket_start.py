"""Studio Lock 4: an accepted ticket has a runner, or its agent is told at once (Dec 22, 2026). Some shells on Windows
end everything they started when they close (a job object). A runner Windows kept inside one died with it before its first
word, and the ticket read "its runner never started" a minute later. Run: python -m unittest discover tests."""
import argparse
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, Base, sl  # noqa: E402


class Answered(Base):
    """What `start` says follows what its runner did."""

    def setUp(self):
        super().setUp()
        self.in_home()
        old = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old)

    def start(self, job="j"):
        a = argparse.Namespace(owner="o", job=job, minutes=5, task_type="other", resources=[], cpu=None, mem=None,
                               gpu=False, priority=None, overnight=False, pausable=False, ready_by=None, origin=None)
        said = []
        with mock.patch.object(sl, "say", lambda text, **k: said.append((text, k))):
            t = sl.start_ticket(sl.load_config(sl.config_path()), a, [sys.executable, "-c", "pass", job], None)
        return t, said

    def rows(self, kind):
        with open(sl.history_path(), encoding="utf-8") as f:
            return [r for r in map(sl.json.loads, f) if r["kind"] == kind]

    def test_a_runner_that_ends_at_once_is_said_at_once(self):
        with mock.patch.object(sl, "self_command", lambda *a, **k: [sys.executable, "-c", "raise SystemExit(7)"]):
            t0 = time.monotonic()
            t, said = self.start()
        self.assertLess(time.monotonic() - t0, sl.RUNNER_SEEN_SECONDS)
        self.assertEqual((t["state"], len(said), said[0][1]["state"]), ("lost", 1, "not_started"))
        self.assertIn("its runner ended at once (exit code 7) and nothing ran", said[0][0])
        self.assertIn("studio_lock run", said[0][0])
        self.assertNotIn("Queued", said[0][0])
        self.assertEqual(sl.read_ticket(t["id"])["state"], "lost")
        row = self.rows("ticket_lost")[-1]
        self.assertEqual((row["ticket"], row["runner_seen"]), (t["id"], False))
        if sl.IS_WIN:
            self.assertEqual(row["runner_exit"], 7)
        with mock.patch.object(sl, "self_command", lambda *a, **k: [sys.executable, "-c", "raise SystemExit(7)"]), \
                mock.patch.object(sl, "claim", lambda *a, **k: None), mock.patch.object(sl, "say", lambda *a, **k: None):
            a = argparse.Namespace(owner="o", job="k", minutes=5, task_type="other", resources=[], cpu=None, mem=None,
                                   gpu=False, priority=None, overnight=False, pausable=False, ready_by=None, origin=None,
                                   ticket=True, wait=0)
            self.assertEqual(sl.run_command(sl.load_config(sl.config_path()), a, [sys.executable, "-c", "pass"]), 1)

    def test_queued_is_said_only_once_the_runner_answered_and_nobody_waits_for_it(self):
        when, runner = {}, subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)

        def spawn(t, command):
            def answer():
                time.sleep(1.5)
                try:                                    # another `start` isn't held up meanwhile
                    with sl.BoardLock(sl.path("tickets.lock"), wait=0):
                        when["free"] = True
                except sl.BoardError:
                    when["free"] = False
                now = sl.read_ticket(t["id"])
                now["runner_pid"] = runner.pid
                sl.save_ticket(now)
                when["answered"] = time.monotonic()
            threading.Thread(target=answer).start()
            return mock.Mock(poll=lambda: None)
        with mock.patch.object(sl, "spawn_runner", spawn):
            t, said = self.start()
        self.assertGreaterEqual(time.monotonic(), when["answered"])
        self.assertTrue(when["free"])
        self.assertEqual((len(said), said[0][1]["state"], t["runner_pid"]), (1, "ticket", runner.pid))
        self.assertNotIn("this shell", said[0][0])

    def test_a_very_slow_runner_is_still_queued_and_never_started_twice(self):
        spawned = []
        with mock.patch.object(sl, "RUNNER_SEEN_SECONDS", 0.5), mock.patch.object(
                sl, "spawn_runner", lambda t, c: spawned.append(t["id"]) or mock.Mock(poll=lambda: None)):
            t, said = self.start()
        self.assertEqual((spawned, said[0][1]["state"], sl.read_ticket(t["id"])["state"]), ([t["id"]], "ticket", "waiting"))

    def test_one_that_dies_with_its_shell_reads_lost_at_the_first_look_with_the_reason(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        for limits, kept in ((sl.JOB_KILLS, True), (sl.JOB_KILLS | 0x800, True), (0, False), (0x20, False), (-1, False),
                             (None, False), ("x", False)):
            with mock.patch.object(sl, "spawn_runner", lambda t, c, n=limits: sl.save_ticket(dict(
                    t, runner_pid=gone.pid, runner_start=1, runner_job=n)) or mock.Mock(poll=lambda: None)):
                t, said = self.start("j%s" % limits)
            self.assertEqual("this shell ends what it started" in said[0][0], kept, limits)
            self.assertEqual("studio_lock run" in said[0][0], kept)
            code, out = self.cli("ticket", "status", t["id"])                # a moment later, not a minute
            self.assertIn("is lost", out)
            self.assertEqual("Windows ends it together with the shell" in out, kept, out)
            self.assertIn("studio_lock run -- ..." if kept else "studio_lock start -- ...", out)
            row = self.rows("ticket_lost")[-1]
            self.assertEqual((row["runner_seen"], row.get("runner_job")), (True, limits))

    def test_twelve_at_once_each_run_exactly_once(self):
        f = os.path.join(self.home, "ran.txt")
        ps = [subprocess.Popen([sys.executable, SCRIPT, "start", "--owner", "o%d" % (i % 3), "--job", "j%d" % i,
                                "--minutes", "1", "--cpu", "1", "--mem", "1", "--"] + self.py(
                                    "import os; fd = os.open(%r, os.O_WRONLY | os.O_APPEND | os.O_CREAT); "
                                    "os.write(fd, b'%d\\n')" % (f, i)), env=self.env, cwd=self.cwd,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for i in range(12)]
        said = [p.communicate(timeout=170)[0].decode("utf-8", "replace") for p in ps]
        self.assertEqual([p.returncode for p in ps], [0] * 12, said)
        self.assertEqual(len([1 for t in self.tickets() if t.get("runner_pid")]), 12)   # answered before "Queued"
        end = time.monotonic() + 120
        while time.monotonic() < end and any(t["state"] in sl.TICKET_LIVE for t in self.tickets()):
            time.sleep(0.5)
        with open(f) as x:
            self.assertEqual(sorted(map(int, x.read().split())), list(range(12)))


GATE = "import subprocess, sys; sys.stdin.readline(); sys.exit(subprocess.call(sys.argv[1:]))"


@unittest.skipUnless(sl.IS_WIN, "Windows' job objects")
class ShellThatEndsItsChildren(Base):
    """Real shells in real job objects, as agent tools make them."""
    KILLS, LETS_OUT = 0x2000, 0x800

    def job(self, limits):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        j, info = k.CreateJobObjectW(None, None), (ctypes.c_ulonglong * 18)()
        info[2] = limits
        self.assertTrue(k.SetInformationJobObject(j, 9, ctypes.byref(info), ctypes.sizeof(info)))
        return k, j

    def start_in(self, *limits):
        """`start` from a shell in these job objects, outermost first; they close as it ends."""
        f = os.path.join(self.home, "ran")
        p = subprocess.Popen([sys.executable, "-c", GATE, sys.executable, SCRIPT, "start", "--owner", "a", "--job", "x",
                              "--minutes", "1", "--cpu", "1", "--mem", "1", "--"] + self.py(
                                  "import time; time.sleep(3); open(%r, 'w').close()" % f), env=self.env, cwd=self.cwd,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        made = [self.job(n) for n in limits]
        for k, j in made:
            self.assertTrue(k.AssignProcessToJobObject(j, int(p._handle)))
        out = p.communicate(b"\n", timeout=120)[0].decode("utf-8", "replace")
        for k, j in reversed(made):
            k.CloseHandle(j)
        return p.returncode, out, f

    def test_kept_inside_it_is_said_and_read_as_lost_at_the_first_look(self):
        for limits in ((self.KILLS,), (self.KILLS, self.KILLS | self.LETS_OUT)):   # the outer one keeps it in all the same
            with self.subTest(limits=limits):
                code, out, f = self.start_in(*limits)
                self.assertIn("this shell ends what it started when it closes", out)
                tid = self.ticket_id(out)
                time.sleep(1)
                code, out = self.cli("ticket", "status", tid)
                self.assertIn("is lost", out)
                self.assertIn("Windows ends it together with the shell", out)
                self.assertIn("studio_lock run -- ...", out)
                time.sleep(4)
                self.assertFalse(os.path.exists(f))

    def test_a_shell_that_lets_it_out_or_ends_nothing_runs_it_and_says_nothing_more(self):
        for limits in ((), (0,), (0x20,), (self.KILLS | self.LETS_OUT,)):
            with self.subTest(limits=limits):
                code, out, f = self.start_in(*limits)
                self.assertEqual(code, 0, out)
                self.assertNotIn("this shell ends", out)
                self.assertEqual(self.cli("ticket", "status", self.ticket_id(out), "--wait", "40")[0], 0)
                self.assertTrue(os.path.exists(f))
                os.remove(f)


if __name__ == "__main__":
    unittest.main()
