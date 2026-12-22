"""Graphics jobs that barely use the card share it (Dec 22, 2026): a busy neighbor on the card never makes another job a
graphics job, a job of no known size books a small part of the card, and a waiting job whose agent left holds nobody
back. Run: python -m unittest discover tests. Every number here is made up."""
import datetime
import os
import socket
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


def ago(minutes):
    return sl.iso(sl.now() - datetime.timedelta(minutes=minutes))


class Graphics(Base):
    def setUp(self):
        super().setUp()
        self.env.pop("STUDIO_LOCK_V4_OWNERS")               # everyone on Studio Lock 4's rules, the default
        self.in_home()
        os.environ.pop("STUDIO_LOCK_V4_OWNERS", None)
        self.cards("nv0:24:1:Card")
        self.cfg = sl.load_config(os.path.join(self.home, "config.json"))

    def cards(self, text):
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU": text})
        p.start()
        self.addCleanup(p.stop)

    def put(self, holds=(), queue=()):
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": list(holds), "queue": list(queue),
                                                              "down": {}})

    def running(self, name="speed", **more):
        return dict({"id": name, "owner": "b", "job": name, "type": "test", "resources": [], "cpu": 0, "soft_cpu": 1,
                     "mem_gb": 1.0, "gpu": True, "started": ago(5), "expected_minutes": 60, "pid": os.getpid(),
                     "pid_start": sl.pid_start(os.getpid()), "host": socket.gethostname()}, **more)

    def waiting(self, name, minutes, seen, **more):
        return dict({"owner": "w", "job": name, "type": "test", "resources": [], "cpu": 0, "soft_cpu": 1,
                     "mem_gb": 1.0, "gpu": False, "expected_minutes": 5, "since": ago(minutes), "seen": ago(seen),
                     "waiting_on_purpose": False, "host": socket.gethostname(), "wait_pid": None}, **more)

    def book(self, job, owner="a", kind="test", gpu=True, names=(), **more):
        c = sl.job_cost(self.cfg, owner, kind, job, list(names), mem=1.0, gpu=gpu, **more)
        return sl.try_book(self.cfg, owner, job, 5, os.getpid(), kind, list(names), c, "run")

    # ---- D: the whole card's load is not the job's
    def test_a_busy_neighbor_on_the_card_makes_nobody_a_graphics_job(self):
        for _ in range(4):                                  # a build, while another program drew at 60%
            sl.log_event("released", owner="a", type="build", job="app build", job_key="app build", held_minutes=4,
                         cmd_key="app: runner -Target phone", peak_mem_gb=2, avg_cores=1, gpu_avg=12, gpu_max=60,
                         gpu_mem_gb=0.0)
        for kind, job in (("build", "app build"), ("build", "another build"), ("test", "phone speed")):
            c = sl.job_cost(self.cfg, "a", kind, job, [], cmd_key="app: runner -Target phone")
            self.assertFalse(c["gpu"], (kind, job))

    def test_a_jobs_own_graphics_memory_still_makes_it_a_graphics_job(self):
        for _ in range(3):
            sl.log_event("released", owner="a", type="build", job="bake", job_key="bake", held_minutes=4,
                         peak_mem_gb=2, avg_cores=1, gpu_max=10, gpu_mem_gb=3.0)
        c = sl.job_cost(self.cfg, "a", "build", "bake", [])
        self.assertEqual((c["gpu"], c["gpu_gb"]), (True, 4.0))

    # ---- A: no known size is a small booking, not the whole card
    def test_graphics_jobs_of_no_known_size_share_the_card(self):
        self.put()
        for i in range(4):
            ok, h = self.book("shots %s" % "abcd"[i])
            self.assertTrue(ok, h)
            self.assertEqual((h["gpu_card"], h["gpu_gb"], h.get("gpu_whole")), ("nv0", 1.0, None))
        self.assertTrue(all(not sl.gpu_exclusive(h) for h in sl.load_board()["holds"]))

    def test_a_job_measured_as_using_no_graphics_shares_too(self):
        for _ in range(3):
            sl.log_event("released", owner="a", type="test", job="shots", job_key="shots", held_minutes=4,
                         peak_mem_gb=1, avg_cores=1, gpu_max=1, gpu_mem_gb=0.0)
        self.put([self.running(gpu_card="nv0", gpu_gb=3.0)])
        ok, h = self.book("shots")
        self.assertTrue(ok, h)
        self.assertEqual(h["gpu_gb"], 1.0)

    def test_the_size_the_agent_gave_is_booked(self):
        self.put([self.running(gpu_card="nv0", gpu_gb=3.0)])
        for routing in (True, False):
            with mock.patch.object(sl, "intake_routing_on", lambda *a, **k: routing):
                ok, h = self.book("model %s" % routing, intake={"gpu_mem_gb": 6.0})
                self.assertTrue(ok, h)
                self.assertEqual(h["gpu_gb"], 6.0)

    def test_live_free_graphics_memory_still_decides_beside_others(self):
        self.cards("nv0:24:21:Card")                        # 3 GB free, 2.4 GB of it kept: no room for another
        self.put([self.running(gpu_card="nv0", gpu_gb=1.0)])
        ok, why = self.book("shots")
        self.assertFalse(ok)
        self.assertIn("not enough graphics memory", why)
        self.put()                                          # nothing of Studio Lock's on it: it starts, as before
        ok, h = self.book("shots")
        self.assertTrue(ok, h)

    def test_several_cards_shared_memory_no_card_and_a_job_that_used_both(self):
        self.cards("nv0:24:9:A,nv1:12:0:B")
        self.put([self.running(gpu_card="nv0", gpu_gb=8.0)])
        ok, h = self.book("shots")
        self.assertTrue(ok, h)
        self.assertEqual((h["gpu_card"], h["gpu_pin"], h["gpu_gb"]), ("nv1", "GPU-nv1", 1.0))
        c = dict(sl.job_cost(self.cfg, "a", "ai", "both", [], gpu=True), gpu_multi=True)
        ok, why = sl.try_book(self.cfg, "a", "both", 5, os.getpid(), "ai", [], c, "run")
        self.assertIn("taken by", why)
        self.cards("unified")
        self.put([self.running(gpu_shared=True)])
        ok, h = self.book("shots")
        self.assertTrue(ok, h)
        self.assertTrue(h["gpu_shared"])
        self.assertIsNone(h.get("gpu_gb"))
        self.cards("none")                                  # nothing readable: one graphics job at a time
        self.put([self.running()])
        ok, why = self.book("shots")
        self.assertIn("taken by", why)

    def test_a_version_3_booking_still_has_the_card_alone(self):
        self.put([self.running()])                          # graphics, no card named: Studio Lock 3's slot
        ok, why = self.book("shots")
        self.assertFalse(ok)
        self.assertIn("taken by", why)

    # ---- an older build's booking, already on the board when the new file arrives
    def test_an_older_builds_whole_card_booking_no_longer_shuts_the_line(self):
        self.put([self.running(gpu_card="nv0", gpu_whole=True)])
        ok, h = self.book("shots")
        self.assertTrue(ok, h)
        old = next(x for x in self.board()["holds"] if x["id"] == "speed")
        self.assertEqual((old["gpu_gb"], old["gpu_card"], old.get("gpu_whole")), (1.0, "nv0", None))

    def test_an_older_builds_waiting_ticket_books_small_too(self):
        c = sl.job_cost(self.cfg, "a", "test", "shots", [], gpu=True)
        self.assertNotIn("gpu_gb", c)                       # what an older build wrote on its ticket
        self.put([self.running(gpu_card="nv0", gpu_gb=1.0)])
        ok, h = sl.try_book(self.cfg, "a", "shots", 5, os.getpid(), "test", [], c, "ticket",
                            extra={"ticket": "t1", "runner_pid": os.getpid()})
        self.assertTrue(ok, h)

    # ---- C: an agent that asked once and left
    def test_a_waiting_job_whose_agent_left_holds_nobody_back(self):
        gone = self.waiting("left", 66, 40, resources=["phone"])
        self.put([], [gone])
        ok, h = self.book("tap test", gpu=False, names=["phone"])
        self.assertTrue(ok, h)

    def test_who_still_waits_keeps_the_turn(self):
        me = os.getpid()
        for name, q in (("asked lately", self.waiting("j", 66, 2)),
                        ("its process waits", self.waiting("j", 66, 40, wait_pid=me, wait_pid_start=sl.pid_start(me))),
                        ("a ticket", self.waiting("j", 66, 40, ticket="t1", runner_pid=me,
                                                  runner_start=sl.pid_start(me))),
                        ("another computer", self.waiting("j", 66, 40, host="elsewhere"))):
            self.assertFalse(sl.waiter_gone(q), name)
        self.put([], [self.waiting("j", 66, 2, resources=["phone"], mem_gb=1.0)])
        ok, why = self.book("tap test", gpu=False, names=["phone"], cpu=8)
        self.assertFalse(ok)
        self.assertIn("waiting behind", why)

    def test_an_agent_that_comes_back_has_its_old_place(self):
        since = ago(66)
        self.put([self.running(gpu=False, resources=["phone"])], [self.waiting("left", 66, 40, owner="w", since=since,
                                                                               resources=["phone"])])
        ok, _ = self.book("left", owner="w", gpu=False, names=["phone"])
        self.assertFalse(ok)
        q = self.board()["queue"][0]
        self.assertEqual(q["since"], since)
        self.assertFalse(sl.waiter_gone(q))


if __name__ == "__main__":
    unittest.main()
