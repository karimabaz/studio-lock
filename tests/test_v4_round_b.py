"""Studio Lock 4, fix round B (efficiency): the same decisions, made cheaper. Run: python -m unittest discover tests.
Each test uses a throwaway folder; no test signals a process it didn't start, installs a service or runs a real
unload command."""
import json
import os
import socket
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402,F401
from test_v4_round_a import sleeper  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

LOW = "too little free memory right now: %s GB free, this job needs 3.5 GB and 1.5 GB stays free for you"


def history(home):
    try:
        with open(os.path.join(home, "history.jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


class Reasons(Base):
    """Item 1: a waiting job's reason with only new live numbers writes nothing."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_numbers_alone_are_no_change(self):
        self.assertFalse(sl.reason_changed(LOW % "4.4", LOW % "4.3"))
        self.assertFalse(sl.reason_changed("the computer is busy right now (processor at 97%)",
                                           "the computer is busy right now (processor at 88%)"))
        self.assertTrue(sl.reason_changed(None, LOW % "4.4"))
        self.assertTrue(sl.reason_changed(LOW % "4.4", "the person at this computer paused new jobs"))
        # a name is never a live number: another job or owner in the way is a new reason
        self.assertTrue(sl.reason_changed("waiting behind o1 ('job 3'), which has waited 12 minutes",
                                          "waiting behind o1 ('job 5'), which has waited 12 minutes"))
        self.assertTrue(sl.reason_changed("waiting behind agent2 ('x')", "waiting behind agent3 ('x')"))
        self.assertTrue(sl.reason_changed("port-3000 is in use", "port-3001 is in use"))

    def waiting_ticket(self, why):
        runner = sleeper(self)                          # the cleanup stops a live ticket's runner: never this test
        t = {"id": "t0000abcd", "state": "waiting", "owner": "a", "job": "export", "type": "build", "resources": [],
             "minutes": 5.0, "service": True, "cost": {"cpu": 2, "mem_gb": 3.5, "gpu": False, "source": "given"},
             "runner_pid": runner.pid, "runner_start": sl.pid_start(runner.pid), "host": socket.gethostname(),
             "created": sl.iso(), "why": why}
        sl.save_ticket(t)
        return t

    def test_the_service_writes_a_ticket_only_when_its_reason_changes(self):
        self.waiting_ticket(LOW % "4.4")
        before = os.path.getmtime(sl.ticket_file("t0000abcd"))
        cfg = sl.load_config(sl.config_path())
        with mock.patch.object(sl, "ticket_book", return_value=(False, LOW % "4.3")):
            sl.service_pass(cfg)
        self.assertEqual([r for r in history(self.home) if r["kind"] == "busy"], [])
        self.assertEqual(sl.read_ticket("t0000abcd")["why"], LOW % "4.4")
        self.assertEqual(os.path.getmtime(sl.ticket_file("t0000abcd")), before)
        self.assertFalse(os.path.exists(sl.ticket_file("t0000abcd", "log")))
        with mock.patch.object(sl, "ticket_book", return_value=(False, "the person at this computer paused new jobs")):
            sl.service_pass(cfg)
        rows = [r for r in history(self.home) if r["kind"] == "busy"]
        self.assertEqual([r["why"] for r in rows], ["the person at this computer paused new jobs"])
        self.assertEqual(sl.read_ticket("t0000abcd")["why"], "the person at this computer paused new jobs")


class Fakes(Base):
    """Review 1: a pinned reading counts only when the home and the board both sit in a throwaway folder."""
    def test_a_shared_board_elsewhere_ignores_fakes(self):
        self.in_home()
        self.assertEqual(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"), "cpu=10,avail=40,gpu=0")   # the test's own home
        shared = os.path.join(os.path.dirname(os.path.abspath(SCRIPT)), "kit", "studio_board.json")   # never made
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_BOARD": shared}):
            self.assertIsNone(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"))
            self.assertNotEqual(sl.live_v4(with_cpu=False)["avail_gb"], 40.0)     # the real reading
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": os.path.dirname(shared)}):
            self.assertIsNone(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"))


def stopped(pid, want=True):
    """Whether the process is stopped, given a moment to reach the state the test expects (signals land async)."""
    import time
    for _ in range(50):
        with open("/proc/%d/stat" % pid, "rb") as f:
            got = f.read().rsplit(b")", 1)[1].split()[0] in (b"T", b"t")
        if got == want:
            break
        time.sleep(0.02)
    return got


class Resume(Base):
    """Review 2: a marker that can't be read at resume keeps the record (tried again), never drops it frozen."""
    def item(self, p, token):
        x = {"hold": "h1", "owner": "a", "job": "x", "kind": "memory", "why": "w", "time": sl.iso(),
             "host": socket.gethostname(), "procs": [[p.pid, sl.pid_start(p.pid), None]], "token": token}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [x]})
        return x

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads the process state from /proc")
    def test_an_unreadable_marker_keeps_the_record(self):
        self.in_home()
        token = sl.job_token()
        p = sleeper(self, token)
        self.assertTrue(sl._suspend(p.pid, True))
        self.addCleanup(sl._suspend, p.pid, False)
        self.assertTrue(stopped(p.pid))
        x = self.item(p, token)

        def unreadable(pids, tok, unread=None):
            unread.update(pids)
            return set()
        with mock.patch.object(sl, "marked", unreadable):
            self.assertEqual(sl.resume_item(x), [p.pid])
            with mock.patch.object(sl, "person_confirms", lambda what: (True, None)):
                self.assertEqual(sl.guard_command(mock.Mock(action="resume", id="h1")), 1)
        with open(os.path.join(self.home, "paused.json"), encoding="utf-8") as f:
            self.assertEqual([i["hold"] for i in json.load(f)["items"]], ["h1"])   # still written down
        self.assertTrue(stopped(p.pid))
        self.assertEqual(sl.resume_item(x), [])        # readable again: proven, resumed
        self.assertFalse(stopped(p.pid, want=False))
        y = dict(x, token=sl.job_token())               # read, and the marker isn't there: nothing to keep or touch
        sl._suspend(p.pid, True)
        self.assertEqual(sl.resume_item(y), [])
        self.assertTrue(stopped(p.pid))


class GlassFailOpen(Base):
    """Review 3: while the glass is broken, no fail-open branch starts a job (a broken config, Studio Lock's error)."""
    def test_a_broken_config_never_runs_a_job_in_lockdown(self):
        sl.write_json(os.path.join(self.home, "lockdown.json"), {"since": sl.iso()})
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write("{not json")
        marker = os.path.join(self.home, "ran")
        code, out = self.cli("run", "--", *self.py("open(%r, 'w').close()" % marker))
        self.assertEqual(code, 75, out)
        self.assertIn("broke the glass", out)
        self.assertFalse(os.path.exists(marker))
        os.remove(os.path.join(self.home, "lockdown.json"))
        code, out = self.cli("run", "--", *self.py("open(%r, 'w').close()" % marker))
        self.assertEqual(code, 0, out)                  # without the lockdown it still fails open
        self.assertIn("ran unbooked", out)

    def test_studio_locks_own_error_never_runs_a_job_in_lockdown(self):
        self.in_home()
        sl.write_json(os.path.join(self.home, "lockdown.json"), {"since": sl.iso()})
        a = mock.Mock(owner="a", job="j", minutes=1.0, task_type="other", resources=[], cpu=None, mem=None,
                      gpu=False, wait=0, ticket=False)
        with mock.patch.object(sl, "claim", side_effect=RuntimeError("boom")), \
                mock.patch.object(sl, "zero_flags", return_value=None), \
                mock.patch.object(sl.subprocess, "call", side_effect=AssertionError("the job ran")):
            self.assertEqual(sl.run_command(sl.load_config(sl.config_path()), a, ["x"]), 75)


if __name__ == "__main__":
    unittest.main()
