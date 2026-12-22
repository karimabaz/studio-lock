"""Studio Lock 4: how many cores a job gets (docs/CORES.md, Dec 22, 2026). A job Studio Lock has measured gets every core
when its peak at that width fits what it booked, with no second look at the free memory (that was a coin toss). A job
never seen before is sized as before, whatever its agent claims. Also here: what didn't change (the person's "using"
mode), the priority jobs run at, and the next turn as soon as a booking ends. Run: python -m unittest discover tests."""
import os
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402
from test_v4_rc_review import LV, history, hold, runs  # noqa: E402


class Board(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"

    def put(self, holds, queue=()):
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": holds, "queue": list(queue),
                                                              "down": {}})


class Cores(Board):
    def crowd(self, mem, **more):
        me = hold(1, mem, 0.0, **dict({"owner": "me", "job": "build it", "type": "build",
                                       "cost_source": "measured"}, **more))
        self.put([me] + [hold(i, 4.0, 5.0, mem_now_gb=4.0) for i in (2, 3, 4)])
        return me

    def width(self, h, avail):
        with mock.patch.object(sl, "live_v4", lambda **k: dict(LV, avail_gb=avail)):
            return sl.job_width({}, h)

    def peak(self, width):
        return sl.learned_peak_at("me", "build", "build it", None, width, 4)

    def test_a_job_let_in_with_its_full_width_peak_is_never_narrowed_by_a_second_reading(self):
        """The benchmark's coin toss: prometheus-test ran 1 of 4 cores wide in half the warm runs."""
        history(self.home, runs("me", "build it", 3.0, width=16))
        me = self.crowd(sl.learned_v4("me", "build", "build it", None)["mem_gb"])
        self.assertEqual(self.width(me, 6.5)["n"], 16)      # almost nothing above the 6.4 GB floor a moment later

    def test_a_learned_peak_that_fits_neither_its_booking_nor_the_free_memory_divides_the_cores(self):
        history(self.home, runs("me", "build it", 3.0, width=4))            # about 12 GB at 16 cores
        me = self.crowd(4.0)
        self.assertEqual(self.width(me, 6.4 + 8.0)["n"], 4)
        w = self.width(me, 6.4 + 20.0)
        self.assertEqual((w["n"], w["full_by_room"]), (16, True))

    def test_nothing_learned_divides_the_cores_whatever_its_agent_claims_and_however_much_is_free(self):
        for claimed in (0.5, 1.0, 8.0, 40.0):
            for source in ("given", "default"):
                me = self.crowd(claimed, cost_source=source)
                self.assertEqual(self.width(me, 60.0)["n"], 4, (claimed, source))
        me = hold(1, 1.0, 0.0, owner="me", job="build it", type="build")
        self.put([me])
        self.assertEqual(self.width(me, 60.0)["n"], 16)     # alone: every core

    def test_quick_runs_at_full_width_dont_hide_what_narrow_runs_took(self):
        """The same command can be a full build one day and have almost nothing to do the next. Quick runs beside real
        narrow ones (among its last 10) don't lower the estimate (docs/CORES.md, the second review)."""
        for quick in (1, 2, 4):
            history(self.home, runs("me", "build %d" % quick, 3.0, n=4, width=2) +
                    runs("me", "build %d" % quick, 0.3, n=quick, width=16))
            self.assertEqual(sl.learned_peak_at("me", "build", "build %d" % quick, None, 16, 4), 28.0, quick)  # 3 x 8

    def test_a_job_that_mostly_ran_narrow_needs_the_free_memory_for_every_core(self):
        """The second review's case: 8 cores, 16 GB, two builds of 6.8 GB. Each ran 4 times 2 cores wide (2 GB) and then
        twice at full width with a fifth of the work (1.4 GB). It books 3 GB, and that says nothing about 8 cores."""
        os.environ.update(STUDIO_LOCK_CORES="8", STUDIO_LOCK_MEMORY_GB="16")
        history(self.home, runs("me", "build it", 2.0, n=4, width=2) + runs("me", "build it", 1.36, n=2, width=8))
        booked = sl.learned_v4("me", "build", "build it", None)["mem_gb"]
        self.assertEqual(booked, 3.0)
        me = hold(1, booked, 0.0, owner="me", job="build it", type="build", cost_source="measured")
        self.put([me, hold(2, booked, 5.0, mem_now_gb=3.0)])
        self.assertFalse(sl.width_booked(me, 8, 4))
        self.assertEqual(self.width(me, 10.0)["n"], 4)      # 6 GB above the 4 GB floor; its peak may be 9.5
        w = self.width(me, 14.0)
        self.assertEqual((w["n"], w["full_by_room"]), (8, True))    # it fits the memory measured free: every core

    def test_a_wide_run_is_still_scaled_down_for_a_narrower_one(self):
        """--flex asks what the job takes 4 cores wide; its full-width peak must not be the answer."""
        history(self.home, runs("me", "build it", 16.0, width=16))
        self.assertEqual(self.peak(16), 19.0)
        self.assertEqual(self.peak(4), 5.0)

    def test_flex_still_narrows(self):
        history(self.home, runs("me", "build it", 3.0, width=16))
        self.assertEqual(self.width(self.crowd(4.0, flex_width=3), 60.0)["n"], 3)


class UsingMode(Base):
    """The person's "using" mode lets only light jobs start (2 cores, 4 GB). A build's first guess is never light."""
    def test_a_first_time_build_still_waits_on_small_computers(self):
        for cores, gb, more in ((2, 12, ()), (2, 16, ()), (4, 16, ("--cpu", "2")), (2, 16, ("--cpu", "2"))):
            sl.write_json(os.path.join(self.home, "mode.json"), {"mode": "using"})
            code, out = self.claim("a", "full build %d %d" % (cores, gb), "--type", "build", *more, env=self.v4(
                STUDIO_LOCK_CORES=str(cores), STUDIO_LOCK_MEMORY_GB=str(gb), STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=11"))
            self.assertEqual(code, 75, (cores, gb, more, out))
            self.assertIn("only light jobs start", out)


class Priority(Board):
    SHOW = "import os; print('PRIO', os.getpriority(os.PRIO_PROCESS, 0))"
    WIN = "import ctypes; k = ctypes.windll.kernel32; k.GetCurrentProcess.restype = ctypes.c_void_p; " \
          "k.GetPriorityClass.argtypes = [ctypes.c_void_p]; print('PRIO', k.GetPriorityClass(k.GetCurrentProcess()))"

    def test_a_job_runs_well_below_the_persons_programs(self):
        code, out = self.cli("run", "--owner", "a", "--", sys.executable, "-c", self.WIN if sl.IS_WIN else self.SHOW,
                             env=self.v4())
        self.assertEqual(code, 0, out)
        want = 0x4000 if sl.IS_WIN else min(19, os.getpriority(os.PRIO_PROCESS, 0) + 10)   # below normal; 10 steps
        self.assertIn("PRIO %d" % want, out)

    def test_a_run_inside_a_run_is_not_lowered_again(self):
        me = os.path.abspath(sl.__file__)
        code, out = self.cli("run", "--owner", "a", "--job", "outer", "--", sys.executable, me, "run", "--owner", "a",
                             "--job", "inner", "--", sys.executable, "-c", self.WIN if sl.IS_WIN else self.SHOW,
                             env=self.v4())
        self.assertEqual(code, 0, out)
        want = 0x4000 if sl.IS_WIN else min(19, os.getpriority(os.PRIO_PROCESS, 0) + 10)
        self.assertIn("PRIO %d" % want, out)


class NextTurn(Board):
    Q = {"owner": "b", "job": "next", "type": "test", "resources": [], "cpu": 0, "mem_gb": 1.0, "gpu": False,
         "expected_minutes": 5}

    def queue(self):
        return [dict(self.Q, since=sl.iso(), seen=sl.iso())]

    def test_a_booking_that_ended_counts_only_while_something_waits(self):
        self.put([hold(1, 1.0), hold(2, 1.0)], self.queue())
        ids = sl.turn_board()[0]
        self.assertEqual(ids, {"h1", "h2"})
        self.assertFalse(sl.turn_freed(ids))                # nothing ended
        self.put([hold(2, 1.0)], self.queue())
        self.assertTrue(sl.turn_freed(ids))
        self.put([hold(2, 1.0)])
        self.assertFalse(sl.turn_freed(ids))                # nobody waits
        self.assertFalse(sl.turn_freed(set()))

    def test_a_board_that_cant_be_read_changes_nothing(self):
        with mock.patch.object(sl, "load_board", side_effect=sl.BoardError("no", "unreadable")):
            self.assertIsNone(sl.turn_board())
            self.assertFalse(sl.turn_freed({"h1"}))

    def loop(self, change):
        """The service's real loop for a few seconds, with `change()` right after its first turn pass. The times of
        its turn passes, in seconds after that."""
        passes, t0 = [], []

        def turns(cfg):
            passes.append(time.time())
            if len(passes) == 1:
                t0.append(time.time())
                threading.Timer(0.3, change).start()
        with mock.patch.object(sl, "service_pass", turns), mock.patch.object(sl, "SERVICE_TASKS", []), \
                mock.patch.object(sl, "guard_tick", lambda **k: None), \
                mock.patch.object(sl, "service_alive", lambda d=None: None):
            self.assertEqual(sl.service_run(seconds=3.6), 0)
        return [x - t0[0] for x in passes]

    def test_the_services_loop_looks_for_the_next_job_as_soon_as_one_ends(self):
        self.put([hold(1, 1.0), hold(2, 1.0)], self.queue())
        got = self.loop(lambda: self.put([hold(2, 1.0)], self.queue()))
        self.assertEqual(len(got), 2, got)                  # one more pass, well before the 4 seconds, and only one
        self.assertLess(got[1], 3.5)

    def test_the_services_loop_keeps_its_pace_when_nothing_ended(self):
        self.put([hold(1, 1.0), hold(2, 1.0)], self.queue())
        self.assertEqual(len(self.loop(lambda: None)), 1)


if __name__ == "__main__":
    unittest.main()
