"""A job's output files don't linger (Dec 18, 2026): a project's test printed a pairing key into one, and it sat in
Studio Lock's home for days. `run`'s files (out/) and a finished ticket's log go 15 minutes after the agent read the
result, and in any case after a day; never while the job runs or could still write, and without reading them.
Run: python -m unittest discover tests"""
import builtins
import os
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


def age(p, seconds):
    when = time.time() - seconds
    os.utime(p, (when, when))


def write(p, data=b"a secret the job printed\n"):
    with open(p, "wb") as f:
        f.write(data)


class NeverRead:
    """Fails a test if anything opens an output file (out/ or a ticket's .log) while it is active."""
    def __init__(self, test):
        self.test, self.real, self.real_os = test, builtins.open, os.open

    def check(self, p):
        p = str(p)
        if os.sep + "out" + os.sep in p or p.endswith((".log", ".log.1")):
            raise AssertionError("an output file was opened: %s" % p)

    def __enter__(self):
        def op(p, *a, **k):
            self.check(p)
            return self.real(p, *a, **k)

        def osop(p, *a, **k):
            self.check(p)
            return self.real_os(p, *a, **k)
        self.patches = [mock.patch.object(builtins, "open", op), mock.patch.object(os, "open", osop)]
        for x in self.patches:
            x.start()
        return self

    def __exit__(self, *exc):
        for x in self.patches:
            x.stop()
        return False


class OutFiles(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.out = os.path.join(self.home, "out")
        os.makedirs(self.out, exist_ok=True)

    def dead_pid(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def test_a_day_old_file_of_an_ended_run_goes_and_a_running_ones_stays(self):
        dead = self.dead_pid()
        old_dead = os.path.join(self.out, "%d-aaaaaaaa.stdout" % dead)
        old_live = os.path.join(self.out, "%d-bbbbbbbb.stdout" % os.getpid())   # its run still runs
        new_dead = os.path.join(self.out, "%d-cccccccc.stderr" % dead)
        for p in (old_dead, old_live, new_dead):
            write(p)
        age(old_dead, 86400 + 60)
        age(old_live, 3 * 86400)
        age(new_dead, 3600)
        with NeverRead(self):
            sl.prune_out_files()
        self.assertFalse(os.path.exists(old_dead))
        self.assertTrue(os.path.exists(old_live))
        self.assertTrue(os.path.exists(new_dead))

    @unittest.skipIf(os.name == "nt", "Windows has no permission bits: the files get the home folder's access list")
    def test_a_new_output_file_is_this_users_alone(self):
        p, fh = sl._out_file("stdout")
        fh.close()
        self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
        log = sl.ticket_file("t0000ffff", "log")
        os.close(sl.append_fd(log))
        self.assertEqual(os.stat(log).st_mode & 0o777, 0o600)


class TicketLogs(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def sleeper(self):
        """A process standing in for a runner or a job that still runs (stopped when the test ends)."""
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p.pid

    def put(self, tid, state, **more):
        t = dict({"id": tid, "state": state, "owner": "a", "job": "j", "created": sl.iso(),
                  "host": socket.gethostname()}, **more)
        sl.write_json(sl.ticket_file(tid), t)
        write(sl.ticket_file(tid, "log"))
        return sl.ticket_file(tid, "log")

    def test_read_logs_go_after_15_minutes_unread_ones_after_a_day_and_live_ones_never(self):
        unread = self.put("t000000a1", "done")
        read = self.put("t000000a2", "done")
        read_new = self.put("t000000a3", "failed")
        old = self.put("t000000a4", "done")
        runner, job = self.sleeper(), self.sleeper()
        old_live = self.put("t000000a5", "running", runner_pid=runner, runner_start=sl.pid_start(runner))
        old_job = self.put("t000000a6", "lost", job_pid=job, job_pid_start=sl.pid_start(job))
        kept = sl.ticket_file("t000000a4", "log") + ".1"
        write(kept)
        for tid in ("t000000a2", "t000000a3"):
            sl.ticket_read(tid, "a")
        age(sl.ticket_file("t000000a2", "read"), sl.OUTPUT_READ_SECONDS + 30)
        for p in (old, kept, old_live, old_job):
            age(p, sl.OUTPUT_KEEP_SECONDS + 60)
        with NeverRead(self):
            sl.prune_ticket_logs()
        self.assertTrue(os.path.exists(unread))          # finished an hour ago at most, not read yet
        self.assertFalse(os.path.exists(read))           # read more than 15 minutes ago
        self.assertTrue(os.path.exists(read_new))        # read just now: the agent may still want `ticket log`
        self.assertFalse(os.path.exists(old))            # a day old, read or not
        self.assertFalse(os.path.exists(kept))           # ...with its kept part
        self.assertTrue(os.path.exists(old_live))        # its job runs: never
        self.assertTrue(os.path.exists(old_job))         # its runner is gone but its job still runs: never
        self.assertTrue(os.path.exists(sl.ticket_file("t000000a2")))   # the ticket itself stays its 7 days

    def test_the_prune_pass_and_the_service_remove_them(self):
        old = self.put("t000000b1", "done")
        age(old, sl.OUTPUT_KEEP_SECONDS + 60)
        sl.prune_tickets()
        self.assertFalse(os.path.exists(old))
        self.assertIn("outputs", [n for n, _ in sl.SERVICE_TASKS])

    def test_an_agent_reading_the_result_marks_it_and_ticket_log_says_where_it_went(self):
        code, out = self.cli("start", "--owner", "a", "--", *self.py("print('the job printed this')"))
        tid = self.ticket_id(out)
        for _ in range(4):
            code, out = self.cli("ticket", "status", tid, "--wait", "40", "--owner", "a")
            if code != 75:
                break
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(sl.ticket_file(tid, "read")))
        code, out = self.cli("ticket", "log", tid, "--owner", "a")   # still there right after
        self.assertIn("the job printed this", out)
        age(sl.ticket_file(tid, "read"), sl.OUTPUT_READ_SECONDS + 30)
        sl.prune_ticket_logs()
        self.assertFalse(os.path.exists(sl.ticket_file(tid, "log")))
        code, out = self.cli("ticket", "log", tid)
        self.assertEqual(code, 2, out)
        self.assertIn("output is gone", out)
        code, out = self.cli("ticket", "status", tid)                 # how it ended is still told
        self.assertEqual(code, 0, out)
        self.assertIn("finished", out)

    def test_a_waiting_tickets_status_marks_nothing(self):
        runner = self.sleeper()
        self.put("t000000c1", "waiting", runner_pid=runner, runner_start=sl.pid_start(runner))
        self.cli("ticket", "status", "t000000c1")
        self.assertFalse(os.path.exists(sl.ticket_file("t000000c1", "read")))


if __name__ == "__main__":
    unittest.main()
