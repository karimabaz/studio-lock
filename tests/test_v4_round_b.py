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


if __name__ == "__main__":
    unittest.main()
