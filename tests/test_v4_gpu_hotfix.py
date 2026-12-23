"""Graphics jobs that barely use the card share it (Dec 22, 2026): a busy neighbor on the card never makes another job a
graphics job, a job of no known size books a small part of the card, and a waiting job whose agent left holds nobody
back. Run: python -m unittest discover tests. Every number here is made up."""
import datetime
import os
import shutil
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_kit_front import KitBase, ROOT, kit_text, mk  # noqa: E402
from test_v4_m2 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


def ago(minutes):
    return sl.iso(sl.now() - datetime.timedelta(minutes=minutes))


class GraphicsBase(Base):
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

    def heavy(self, job, n=1, gb=6.0, peak=2):
        for _ in range(n):
            sl.log_event("released", owner="a", type="test", job=job, job_key=job, held_minutes=4, peak_mem_gb=peak,
                         avg_cores=1, gpu_max=5, gpu_mem_gb=gb)


class Graphics(GraphicsBase):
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

    # ---- E: one heavy test never makes the owner's other tests heavy, and a big job is never locked out for good
    def test_one_heavy_test_says_nothing_about_the_owners_other_tests(self):
        self.heavy("full check")
        self.heavy("story check", 2, 0.0)
        c = sl.job_cost(self.cfg, "a", "test", "map check", [])
        self.assertEqual((c["gpu"], c.get("gpu_gb")), (False, None))
        self.heavy("full check", 2)                         # its own three runs still count
        self.assertEqual(sl.job_cost(self.cfg, "a", "test", "full check", [])["gpu_gb"], 7.5)

    def test_what_the_desktop_uses_never_locks_a_big_job_out(self):
        self.cards("nv0:8:1.5:Card")                        # 7.5 GB can never fit beside 1.5 GB on an 8 GB card
        self.heavy("full check", 3)
        self.put()
        ok, h = self.book("full check")
        self.assertTrue(ok, h)
        self.assertEqual(h["gpu_gb"], 7.5)
        self.assertFalse(self.book("shots")[0])             # its booking still keeps the card from filling
        self.cards("nv0:8:5:Card")                          # another program really uses the card: it waits
        self.put()
        ok, why = self.book("full check")
        self.assertFalse(ok)
        self.assertIn("not enough graphics memory", why)

    def test_a_job_waiting_for_the_card_holds_no_memory_back(self):
        self.cards("nv0:8:1.5:Card")
        old = self.waiting("big", 45, 1, gpu=True, gpu_gb=6.0, mem_gb=33.0, wait_pid=os.getpid(),
                           wait_pid_start=sl.pid_start(os.getpid()))
        self.put([self.running("shots", gpu_card="nv0", gpu_gb=1.0)], [old])
        with mock.patch.object(sl, "is_light", lambda c: False):
            self.assertTrue(self.book("plain", gpu=False)[0])
            self.put([self.running("shots", gpu_card="nv0", gpu_gb=1.0)], [old])
            ok, why = self.book("more shots")               # graphics jobs let the card empty for it
            self.assertFalse(ok)
            self.assertIn("waiting behind", why)
            self.put([], [dict(old)])
            self.cards("nv0:8:5:Card")                      # only another program keeps it: nobody waits behind it
            self.assertNotIn("waiting behind", str(self.book("more shots")[1]))

    def test_an_owner_whose_jobs_are_all_heavy_books_that_for_a_new_name(self):
        for i in range(4):
            self.heavy("full check %s" % "abcd"[i], 1, 5.0)
        self.assertEqual(sl.job_cost(self.cfg, "a", "test", "another check", [])["gpu_gb"], 6.0)

    def test_the_planner_holds_no_room_for_a_job_the_card_keeps(self):
        self.cards("nv0:8:1.5:Card")
        old = self.waiting("big", 45, 0.2, gpu=True, gpu_gb=6.0, mem_gb=12.0, wait_pid=os.getpid(),
                           wait_pid_start=sl.pid_start(os.getpid()))
        self.put([self.running("shots", gpu_card="nv0", gpu_gb=1.0)], [old])
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=28,gpu=5"}):
            c = sl.job_cost(self.cfg, "a", "test", "plain", [], mem=10.0)
            ok, why = sl.try_book(self.cfg, "a", "plain", 5, os.getpid(), "test", [], c, "run")
        self.assertTrue(ok, why)

    def test_a_newcomer_never_takes_the_card_from_a_big_job_that_could_start(self):
        self.cards("nv0:8:1.5:Card")
        self.put([], [self.waiting("big", 45, 1, gpu=True, gpu_gb=6.0, wait_pid=os.getpid(),
                                   wait_pid_start=sl.pid_start(os.getpid()))])
        with mock.patch.object(sl, "is_light", lambda c: False):
            ok, why = self.book("shots")
            self.assertFalse(ok)
            self.assertIn("waiting behind", why)
            self.assertTrue(self.book("plain", gpu=False)[0])

    # ---- F: built-in graphics with shared memory has no wall at the part set aside for it
    APU = "win0:8:1.5:Radeon 8060S:apu"

    def live(self, free):
        return mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=%d,gpu=5" % free})

    def unmeasured(self, job, gpu_gb, mem=2.0):            # what the agent said, no run to go by
        c = dict(sl.job_cost(self.cfg, "z", "test", job, [], mem=mem, gpu=True), intake_est={"gpu_gb": gpu_gb})
        return sl.try_book(self.cfg, "z", job, 5, os.getpid(), "test", [], c, "run")

    def test_built_in_graphics_may_use_the_computers_memory_too(self):
        self.cards(self.APU)
        self.heavy("full check", 3, peak=10.0)              # 7.5 GB of graphics, 12.0 GB of memory with the margins
        self.put([self.running("shots", gpu_card="win0", gpu_gb=3.0)])
        with self.live(30):
            ok, h = self.book("full check")                 # its agent said 1 GB; the measured size already holds the
            self.assertTrue(ok, h)                          # graphics memory, so nothing is counted twice
            self.assertEqual((h["gpu_card"], h["gpu_gb"], h["mem_gb"]), ("win0", 7.5, 12.0))
            self.put()
            ok, h = self.unmeasured("model", 20.0)
            self.assertTrue(ok, h)
            self.assertEqual((h["gpu_gb"], h["mem_gb"]), (20.0, 15.5))      # 6.5 GB are free on the chip's own part

    def test_a_job_that_fits_the_chips_own_part_keeps_its_size(self):
        self.cards(self.APU)
        self.put()
        with self.live(30):
            ok, h = self.unmeasured("shots", 3.0)
        self.assertTrue(ok, h)
        self.assertEqual(h["mem_gb"], 2.0)

    def test_the_computers_memory_still_decides_for_built_in_graphics(self):
        self.cards(self.APU)
        self.heavy("model", 3, 20.0, peak=22.0)
        self.put([self.running("shots", gpu_card="win0", gpu_gb=1.0)])
        with self.live(12):
            ok, why = self.book("model")
            self.assertFalse(ok)
            self.assertIn("memory", why)
            self.assertNotIn("graphics", why)
            q = next(q for q in sl.load_board()["queue"] if q["job"] == "model")
            self.assertEqual(q["mem_gb"], 26.0)             # the plan and the line see the same size

    def test_a_job_larger_than_the_computer_books_no_more_than_it_has(self):
        self.cards(self.APU)
        self.put()
        with self.live(30):
            self.unmeasured("huge", 500.0)
        b = sl.load_board()
        size = [x["mem_gb"] for x in b["holds"] + b["queue"] if x["job"] == "huge"][0]
        self.assertLessEqual(size, sl.machine(self.cfg, v4=True)["budget_memory_gb"])

    def test_a_real_card_keeps_its_wall(self):
        self.cards("nv0:8:1.5:Card")
        self.heavy("full check", 3)
        self.put([self.running("shots", gpu_card="nv0", gpu_gb=3.0)])
        ok, why = self.book("full check")
        self.assertFalse(ok)
        self.assertIn("graphics memory", why)

    # ---- A: no known size is a small booking, not the whole card
    def test_graphics_jobs_of_no_known_size_share_the_card(self):
        self.put()
        self.heavy("sketch", 3, 0.3)                        # this owner's other tests are all small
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
        self.assertEqual(h["gpu_gb"], 0.5)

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
        self.assertEqual((h["gpu_card"], h["gpu_pin"], h["gpu_gb"]), ("nv1", "GPU-nv1", 3.0))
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
        self.assertTrue(sl.waiter_gone(self.waiting("j", 66, 16)))
        for name, q in (("asked lately", self.waiting("j", 66, 14)),
                        ("its process waits", self.waiting("j", 66, 40, wait_pid=me, wait_pid_start=sl.pid_start(me))),
                        ("a ticket", self.waiting("j", 66, 40, ticket="t1", runner_pid=me,
                                                  runner_start=sl.pid_start(me))),
                        ("another computer", self.waiting("j", 66, 40, host="elsewhere"))):
            self.assertFalse(sl.waiter_gone(q), name)
        self.put([], [self.waiting("j", 66, 2, resources=["phone"], mem_gb=1.0)])
        ok, why = self.book("tap test", gpu=False, names=["phone"], cpu=8)
        self.assertFalse(ok)
        self.assertIn("waiting behind", why)

    def test_an_agent_that_asks_every_10_minutes_still_gets_a_contested_device(self):
        """Another agent asks for the same phone every minute, for 6 minute jobs, and finds it free first."""
        self.put()
        t0, at, ends = sl.now(), [0], None
        with mock.patch.object(sl, "now", lambda: t0 + datetime.timedelta(minutes=at[0])), \
                mock.patch.object(sl, "awake_minutes_since", lambda t, clock=None: sl.minutes_since(t)):
            for at[0] in range(0, 121):
                if ends == at[0]:
                    b = sl.load_board()
                    sl.write_json(os.path.join(self.home, "board.json"), dict(b, holds=[]))
                if at[0] % 10 == 3 and self.book("slow asker", owner="w", gpu=False, names=["phone"], cpu=8)[0]:
                    break
                if self.book("tap test %d" % (at[0] // 6), owner="a", gpu=False, names=["phone"], cpu=8)[0]:
                    ends = at[0] + 6
            else:
                self.fail("it never got the phone in 2 hours")
        self.assertLessEqual(at[0], 65)

    def test_an_agent_that_comes_back_has_its_old_place(self):
        since = ago(66)
        self.put([self.running(gpu=False, resources=["phone"])], [self.waiting("left", 66, 40, owner="w", since=since,
                                                                               resources=["phone"])])
        ok, _ = self.book("left", owner="w", gpu=False, names=["phone"])
        self.assertFalse(ok)
        q = self.board()["queue"][0]
        self.assertEqual(q["since"], since)
        self.assertFalse(sl.waiter_gone(q))


class KitBuilds(KitBase):
    """The kit file for every chat (--owners "*"), and the build before this change (fde60a0) swapped with it while
    jobs run, both ways."""

    def setUp(self):
        super().setUp()
        self.env["STUDIO_LOCK_FAKE_GPU"] = "nv0:24:1:Card"
        self.procs = []
        self.addCleanup(self.let_go)

    def put(self, text):
        with open(self.file + ".new", "w", encoding="utf-8", newline="") as f:
            f.write(text)
        for _ in range(100):                                # Windows: open elsewhere for a moment
            try:
                return os.replace(self.file + ".new", self.file)
            except PermissionError:
                time.sleep(0.05)
        self.fail("the file could not be swapped")

    def old_text(self):
        git = shutil.which("git")
        got = [subprocess.run([git, "show", "fde60a0:" + f], cwd=ROOT, capture_output=True) for f in (
            "studio_lock.py", "rollout/kit/kit_front.py")] if git else []
        if not got or any(p.returncode for p in got):
            self.skipTest("the build before this change is not in this copy's git history")
        return mk.build(*[p.stdout.decode("utf-8").replace("\r\n", "\n") for p in got], "*")

    def start(self, name, *more):
        """A graphics job through the kit's command line that runs until let_go; back once it has started."""
        up, stop = os.path.join(self.dir, name + ".up"), os.path.join(self.dir, "stop")
        body = ("import os, time; open(%r, 'w').close(); t = time.time()\n"
                "while not os.path.exists(%r) and time.time() - t < 90: time.sleep(0.1)" % (up, stop))
        p = subprocess.Popen([sys.executable, "-I", self.file, "--for", "pc", "run", "--job", name, "--type", "test",
                              "--gpu", *more, "--mem", "1", "--minutes", "5", "--", sys.executable, "-c", body],
                             env=dict(self.env, STUDIO_APP="App " + name), cwd=self.dir, stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.procs.append(p)
        t = time.time()
        while not os.path.exists(up) and p.poll() is None and time.time() - t < 60:
            time.sleep(0.1)
        return os.path.exists(up)

    def let_go(self):
        open(os.path.join(self.dir, "stop"), "w").close()
        return [p.wait(60) for p in self.procs]

    def holds(self):
        return {h["job"]: (h.get("gpu_gb"), h.get("gpu_whole")) for h in self.board()["holds"]}

    def test_the_kit_build_starts_books_runs_and_releases(self):
        self.put(kit_text("*"))
        self.assertTrue(self.start("one") and self.start("two", "--gpu-mem", "1"))
        self.assertEqual(self.holds(), {"one": (6.0, None), "two": (1.0, None)})
        self.assertEqual(self.let_go(), [0, 0])
        self.assertEqual((self.board()["holds"], self.board()["queue"]), ([], []))

    def test_this_build_put_in_while_the_old_one_runs_a_job(self):
        self.put(self.old_text())
        self.assertTrue(self.start("old"))
        self.assertEqual(self.holds(), {"old": (None, True)})   # the whole card
        self.put(kit_text("*"))
        self.assertTrue(self.start("new"))
        self.assertEqual(self.holds(), {"old": (1.0, None), "new": (6.0, None)})
        self.assertEqual(self.let_go(), [0, 0])
        self.assertEqual((self.board()["holds"], self.board()["queue"]), ([], []))

    def test_the_old_build_put_back_while_this_one_runs_jobs(self):
        old = self.old_text()
        self.put(kit_text("*"))
        self.assertTrue(self.start("one") and self.start("two", "--gpu-mem", "1"))
        self.put(old)
        self.assertFalse(self.start("three"))               # the old build wants the whole card: it waits its turn
        self.assertEqual(self.holds(), {"one": (6.0, None), "two": (1.0, None)})
        self.assertEqual(self.let_go()[:2], [0, 0])
        os.remove(os.path.join(self.dir, "stop"))
        self.assertTrue(self.start("three"))
        self.assertEqual(self.let_go()[-1], 0)
        self.assertEqual((self.board()["holds"], self.board()["queue"]), ([], []))


if __name__ == "__main__":
    unittest.main()
