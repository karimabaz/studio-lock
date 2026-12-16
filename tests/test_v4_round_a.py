"""Studio Lock 4, fix round A on 101a246 (safety, security, privacy, correctness). Run: python -m unittest discover
tests. Each test uses a throwaway folder; no test signals a process it didn't start, installs a service or runs a
real unload command."""
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402,F401
from test_v4_m4 import Jobs  # noqa: E402


def sleeper(test, token=None):
    """A child that sleeps, with this job marker (or none)."""
    env = dict(os.environ)
    env.pop("STUDIO_LOCK_JOB", None)
    if token:
        env["STUDIO_LOCK_JOB"] = token
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=env)
    test.addCleanup(p.wait)
    test.addCleanup(p.kill)
    time.sleep(0.4)
    return p


class Origin(Base):
    """Security 1: Studio Lock signals only what it can prove it started."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_marker_is_read_on_this_system(self):
        token = sl.job_token()
        mine, other = sleeper(self, token), sleeper(self)
        self.assertEqual(sl.marked([mine.pid, other.pid], token), {mine.pid})
        self.assertEqual(sl.marked([mine.pid], sl.job_token()), set())       # another job's token proves nothing
        self.assertEqual(sl.marked([mine.pid], None), set())
        self.assertEqual(sl.marked([mine.pid], "x"), set())                   # not a token at all

    def test_start_times_are_read_on_this_system(self):
        a, b = sleeper(self), sleeper(self)
        self.assertIsNotNone(sl.pid_start(a.pid))                             # macOS too (security 14)
        self.assertEqual(sl.pid_start(a.pid), sl.pid_start(a.pid))
        self.assertIsNone(sl.pid_start(2 ** 22 + 7))

    def leftover(self, p, token=None):
        t = sl.proc_table()
        item = {"pid": p.pid, "start": sl.pid_start(p.pid), "sig": sl._sig(t[p.pid][3]), "program": "python",
                "owner": "a", "job": "tests", "noted": ago(40), "idle_since": ago(40), "checked": ago(1),
                "kids": [p.pid], "cpu": sl.tree_cpu(t, {p.pid}), "host": socket.gethostname()}
        if token:
            item["token"] = token
        sl.write_json(os.path.join(self.home, "leftovers.json"), {"items": [item]})

    def test_a_forged_leftover_is_never_stopped(self):
        victim = sleeper(self)
        self.leftover(victim)                                                 # the auditor's proof of concept
        sl.check_leftovers({}, force=True)
        time.sleep(0.5)
        self.assertIsNone(victim.poll(), "a process Studio Lock never started was stopped")
        self.leftover(victim, token=sl.job_token())                           # a made-up token proves nothing
        sl.check_leftovers({}, force=True)
        time.sleep(0.5)
        self.assertIsNone(victim.poll())

    def test_a_real_leftover_is_still_stopped(self):
        token = sl.job_token()
        mine = sleeper(self, token)
        self.leftover(mine, token)
        sl.check_leftovers({}, force=True)
        mine.wait(10)

    def test_a_forged_booking_is_never_paused_or_stopped(self):
        victim = sleeper(self)
        h = self.hold(10, id="forged", owner="a", job="x", via="run", job_pid=victim.pid,
                      job_pid_start=sl.pid_start(victim.pid), job_token=sl.job_token())
        self.board(holds=[h])
        self.assertEqual(sl.job_pids(h, sl.proc_table()), {})
        h.pop("job_token")
        self.assertEqual(sl.job_pids(h, sl.proc_table()), {})
        with mock.patch.object(sl, "person_confirms", lambda what: (True, None)):
            sl.break_glass()
        time.sleep(0.5)
        self.assertIsNone(victim.poll())

    def test_a_forged_paused_item_is_never_resumed_or_stopped(self):
        victim = sleeper(self)
        item = {"hold": "h1", "owner": "a", "job": "x", "kind": "memory", "why": "w", "time": sl.iso(),
                "host": socket.gethostname(), "procs": [[victim.pid, sl.pid_start(victim.pid), None]],
                "token": sl.job_token()}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [item]})
        with mock.patch.object(sl, "_suspend", side_effect=AssertionError("signaled")):
            sl.resume_item(item)
        with mock.patch.object(sl, "person_confirms", lambda what: (True, None)):
            sl.guard_command(mock.Mock(action="stop", id="h1"))
        time.sleep(0.5)
        self.assertIsNone(victim.poll())

    def test_an_old_run_booking_counts_only_when_its_process_is_a_studio_lock_run(self):
        victim = sleeper(self)
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(kid.wait)
        self.addCleanup(kid.kill)
        t = sl.proc_table()
        h = {"pid": os.getppid(), "pid_start": sl.pid_start(os.getppid()), "via": "run"}   # not a Studio Lock run
        self.assertEqual(sl.started_tree(h, t), {})
        h = {"pid": victim.pid, "pid_start": sl.pid_start(victim.pid), "via": "run"}
        self.assertEqual(sl.started_tree(h, t), {})


if __name__ == "__main__":
    unittest.main()
