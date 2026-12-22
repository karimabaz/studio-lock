"""Studio Lock 4: what a job may wait for (Karim, Dec 17, 2026: "Under no circumstance should Studio Lock be slowing things
down. The idea is to make things efficient and orderly. Build faster, build better, never get locked out.").
A job waits only for a measured reason (memory or the commit limit below the floor, a device signed out, the person's
own switch); never because of the sum of bookings and never to keep cores aside. Each test would fail if a cores
reservation or a bookings-sum wait came back.
Run: python -m unittest discover tests."""
import os
import re
import socket
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402


def running_since(minutes=10):
    """A running job's start, past its first minutes (job_fresh: a job that just started counts at its booking)."""
    import datetime
    return sl.iso(sl.now() - datetime.timedelta(minutes=minutes))


def hold(i, mem, owner=None, job=None, **more):
    h = {"id": "h%d" % i, "owner": owner or "agent-%d" % i, "job": job or "job %d" % i, "type": "test",
         "resources": [], "cpu": 0, "soft_cpu": 4, "mem_gb": mem, "gpu": False, "started": running_since(),
         "expected_minutes": 60, "pid": os.getpid(), "pid_start": sl.pid_start(os.getpid()),
         "host": socket.gethostname(), "cost_source": "given", "via": "claim"}
    h.update(more)
    return h


class WaitsOnlyForAReason(Base):
    def put_board(self, holds, queue=()):
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": holds, "queue": list(queue),
                                                              "down": {}})

    def test_away_with_plenty_of_memory_every_heavy_job_starts_at_once_and_the_widths_fill_the_cores(self):
        busy = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=100,avail=40,gpu=0")     # a saturated processor, nobody here
        for i in range(4):
            code, out = self.claim("agent-%d" % i, "build %d" % i, "--type", "build", "--cpu", "12", "--mem", "4",
                                   env=busy)
            self.assertEqual(code, 0, out)                              # no processor gate, no core budget
        self.in_home()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"
        holds = self.board()["holds"]
        self.assertEqual(len(holds), 4)
        widths = [sl.job_width({}, h)["n"] for h in holds]
        self.assertEqual(widths, [4, 4, 4, 4])                          # 16 cores over 4 jobs: none kept aside
        self.assertEqual(sum(widths), 16)
        alone = sl.job_width({}, {"owner": "x"})
        self.assertEqual((alone["of"], alone["n"]), (16, 4))
        self.put_board([])
        self.assertEqual(sl.job_width({}, {"owner": "x"})["n"], 16)    # grows back to the full width when alone

    def test_karims_board_of_dec_17_starts_both_tests(self):
        """Karim's PC, Dec 17, 2026, 16:46 to 16:56: 12 + 8 + 5.5 GB booked in a 32 GB budget, about 21 GB measured
        free, and an 8 GB and a 9 GB test told "1.1 GB of 32 GB is free" for 10+ minutes. Both start now: the second
        as soon as the first has run its first minutes (job_fresh, the release candidate's review: 21 GB free can't
        hold both at their bookings above the floor until the first shows what it takes)."""
        self.config({"keep_cores": 4, "keep_memory_gb": 32})            # the old 32 GB budget on 64 GB
        self.in_home()
        self.put_board([hold(1, 12.0, "schoolopex", "ship:prep test"), hold(2, 8.0, "b7-launcher", "test"),
                        hold(3, 5.5, "gomoku", "test")])
        env = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=60,avail=21,commit=20,gpu=0")
        code, out = self.claim("doors-of-time", "hall test 1", "--type", "test", "--mem", "8", env=env)
        self.assertEqual(code, 0, out)
        code, out = self.claim("doors-of-time", "hall test 2", "--type", "test", "--mem", "9", env=env)
        self.assertEqual(code, 75, out)                                 # its first minutes: at its booking
        self.assertIn("8.0 GB is counted for 1 job that just started (doors-of-time's 'hall test 1')", out)
        self.assertNotIn("1.1 GB", out)
        b = self.board()
        for h in b["holds"]:
            h["started"] = running_since(3)
        self.put_board(b["holds"])
        code, out = self.claim("doors-of-time", "hall test 2", "--type", "test", "--mem", "9", env=env)
        self.assertEqual(code, 0, out)
        self.assertNotIn("1.1 GB", out)
        self.assertNotIn("of 32 GB is free", out)

    def test_a_job_waits_only_with_a_measured_memory_reason_that_names_the_numbers(self):
        self.in_home()
        self.put_board([hold(1, 50.0)])                                  # a big booking: never a reason by itself
        env = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=12,gpu=0")
        code, out = self.claim("b", "export", "--mem", "8", env=env)
        self.assertEqual(code, 75, out)
        m = re.search(r"waiting for memory: starting now would leave (\d+\.\d) GB of memory free, below the "
                      r"(\d+\.\d) GB floor \(10% of 64 GB or 4 GB, the larger\); (\d+\.\d) GB is free now, this "
                      r"job may use (\d+\.\d) GB", out)
        self.assertTrue(m, out)
        self.assertEqual([float(x) for x in m.groups()], [4.0, 6.4, 12.0, 8.0])
        self.assertNotIn("shared memory", out)
        self.assertNotIn("kept for you", out)
        code, out = self.claim("b", "export", "--mem", "5", env=env)    # 12 - 5 = 7 GB stays: above the floor
        self.assertEqual(code, 0, out)

    def test_the_commit_limit_is_measured_against_the_same_floor(self):
        self.in_home()
        self.put_board([hold(1, 1.0)])                  # another job runs (alone, the floor never holds a job: S1)
        env = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,commit=10,gpu=0")
        code, out = self.claim("a", "export", "--mem", "5", env=env)
        self.assertEqual(code, 75, out)
        self.assertIn("leave 5.0 GB of the commit limit free, below the 6.4 GB floor; 10.0 GB of it is free now", out)

    def test_every_v4_wait_names_a_measured_number_or_is_the_persons_own_choice(self):
        """Whatever the board holds, a job that fits the measured memory starts; a reason to wait always carries a
        number (or is the person's switch or a device). Bookings far over any budget never hold it back."""
        self.in_home()
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        m = sl.machine(cfg, v4=True)
        settled = sl.iso(sl.now() - sl.datetime.timedelta(minutes=10))    # past their first minutes
        b = {"holds": [hold(i, 20.0, started=settled) for i in range(6)], "queue": [], "down": {}}   # 120 GB on 64
        lv = {"cpu": 100.0, "avail_gb": 30.0, "gpu": 0.0, "pressure": "normal", "commit_free_gb": None, "disk": {}}
        mode = {"mode": "normal"}
        c = {"cpu": 16, "mem_gb": 10.0, "gpu": False, "source": "given"}
        self.assertIsNone(sl.refusal_v4(b, ("x", "y"), c, [], lv, {}, mode, m))
        why = sl.refusal_v4(b, ("x", "y"), dict(c, mem_gb=25.0), [], lv, {}, mode, m)
        self.assertRegex(why, r"\d+\.\d GB of memory free, below the \d+\.\d GB floor")

    def test_no_cores_are_kept_and_presence_never_changes_the_memory_budget(self):
        self.in_home()
        cfg = sl.load_config(os.path.join(self.home, "config.json"))   # keep_cores 4 in this config: v3 only
        away, here = sl.machine(cfg, v4=True), sl.machine(cfg, v4=True, present=True)
        self.assertEqual((away["keep_cores"], away["budget_cores"]), (0, 16))
        self.assertEqual((here["keep_cores"], here["budget_cores"]), (0, 16))
        self.assertEqual(away["budget_memory_gb"], here["budget_memory_gb"])
        self.assertEqual(away["floor_gb"], 6.4)
        self.assertEqual(sl.machine(cfg)["budget_cores"], 12)          # the v3 rules are untouched

    def test_away_a_start_never_waits_to_sample_the_processor(self):
        self.in_home()
        os.environ.pop("STUDIO_LOCK_FAKE_LIVE", None)
        os.environ.update(STUDIO_LOCK_V4_OWNERS="*", STUDIO_LOCK_MEMORY_GB="8")   # this computer's real memory
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        c = sl.job_cost(cfg, "a", "build", "x", [], cpu=8, mem=1.0)
        roomy = {"total_gb": 8.0, "avail_gb": 6.0, "pressure": "normal", "commit_free_gb": None}   # memory isn't
        with mock.patch.object(sl, "presence", lambda b: {"state": "away", "why": "test"}), \
                mock.patch.object(sl, "cpu_percent", side_effect=AssertionError("no processor sample when away")), \
                mock.patch.object(sl, "mem_state", lambda: dict(roomy)), \
                mock.patch.object(sl, "recent_reading", lambda: None):   # the point (a 7 GB macOS runner has ~3 free)
            t0 = time.monotonic()
            ok, got = sl.try_book(cfg, "a", "x", 10, os.getpid(), "build", [], c, "claim")
        self.assertTrue(ok, got)
        self.assertLess(time.monotonic() - t0, 0.9)                     # no one-second sample before the start

    def run_build(self, owner, env):
        return self.cli("run", "--owner", owner, "--job", "build", "--type", "build", "--", sys.executable, "-c",
                        "pass", env=env)

    def test_at_the_desk_only_a_sustained_saturated_processor_holds_new_heavy_starts(self):
        """For jobs Studio Lock starts (run), which run below normal priority. A claim runs at its agent's own
        priority, so one busy reading holds it at the desk (test_v4_live_fixes)."""
        here = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=97,avail=40,gpu=0,idle=0")    # input a moment ago: present
        code, out = self.run_build("a", env=here)
        self.assertEqual(code, 0, out)                                  # one reading at 97%: not sustained
        t = time.time()
        sl.write_json(os.path.join(self.home, "readings.json"), {
            "t": t, "host": socket.gethostname(), "cpu": 98.0, "disk": None, "avail_gb": 40,
            "hist": [[t - 14, 97.5], [t - 8, 99.0], [t - 2, 98.0]]})
        code, out = self.run_build("b", env=here)
        self.assertEqual(code, 75, out)
        self.assertRegex(out, r"processor at 9[78]% or more for 1\d s; you are at the computer, so new jobs wait above "
                              r"95%")
        os.remove(os.path.join(self.home, "presence.json"))            # (presence is reused for 15 s)
        away = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=97,avail=40,gpu=0,idle=900")
        code, out = self.run_build("b", env=away)
        self.assertEqual(code, 0, out)                                  # away: never held for the processor
        code, out = self.claim("c", "build", "--type", "build", env=away)
        self.assertEqual(code, 0, out)                                  # a claim too, while the person is away
        self.assertEqual(sl.neutral("the computer is busy right now (processor at 97% or more for 12 s; you are at "
                                    "the computer, so new jobs wait above 95%)"),
                         "the computer is busy right now (processor at 97% or more for 12 s)")

    def test_presence_never_pauses_or_slows_a_running_job(self):
        self.in_home()
        self.put_board([hold(1, 4.0, job_pid=os.getpid(), via="run")])
        os.environ.update(STUDIO_LOCK_V4_OWNERS="*", STUDIO_LOCK_FAKE_LIVE="cpu=99,avail=40,gpu=0,idle=0")
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        c = sl.job_cost(cfg, "b", "build", "y", [], cpu=8, mem=4.0)
        with mock.patch.object(sl, "pause_job", side_effect=AssertionError("presence never pauses")), \
                mock.patch.object(sl, "make_room", side_effect=AssertionError("presence never makes room")):
            sl.try_book(cfg, "b", "y", 10, os.getpid(), "build", [], c, "claim")
            sl.guard_tick(force=True)
        h = next(h for h in sl.load_board()["holds"] if h["id"] == "h1")
        self.assertNotIn("paused", h)

    def test_a_job_still_growing_toward_its_measured_peak_counts_and_says_so(self):
        """Memory stays protected: a running job whose peak was measured in earlier runs, and which uses far less
        now, keeps the rest of its peak in hand; a job whose booking is only a guess never does."""
        self.in_home()
        grow = hold(1, 30.0, "ai", "model", cost_source="measured", mem_now_gb=2.0)
        guess = hold(2, 30.0, "other", "guess", cost_source="default", mem_now_gb=2.0)
        env = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=36,gpu=0")
        self.put_board([guess])
        self.assertEqual(self.claim("c", "x", "--mem", "8", env=env)[0], 0)
        self.put_board([grow])
        code, out = self.claim("c", "x2", "--mem", "8", env=env)
        self.assertEqual(code, 75, out)
        self.assertRegex(out, r"\d+\.\d GB is kept in hand for the running job most likely to still grow toward its "
                              r"measured peak \(ai's 'model'\)")       # its peak less what it uses now (measured)

    def test_four_running_jobs_with_unused_measured_peaks_never_add_up_to_a_wait(self):
        """Karim's PC, Dec 17, 18:05 Eastern: four tests ran with measured peaks of 8, 8, 8 and 4 GB, each using
        little, and 25 GB was measured free. Summing their remaining peaks said "0.0 GB free" and held a 1 GB job.
        Only the single largest remaining peak is kept in hand, so a small job starts at once."""
        self.in_home()
        holds = [hold(i, 8.0 if i < 4 else 4.0, "test", "t%d" % i, cost_source="measured", mem_now_gb=0.5)
                 for i in range(1, 5)]
        env = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=25.5,gpu=0")
        self.put_board(holds)
        code, out = self.claim("c", "small", "--mem", "1", env=env)
        self.assertEqual(code, 0, out)
        self.put_board(holds)
        code, out = self.claim("c", "eight", "--mem", "8", env=env)
        self.assertEqual(code, 0, out)                     # 25.5 - 5.6 floor - 7.5 largest still to come = 12.4 GB

    def test_a_fast_fall_in_free_memory_is_the_spike_margin(self):
        self.in_home()
        t = time.time()
        sl.write_json(os.path.join(self.home, "guard.json"), {"t": t, "level": "normal",
                                                              "avail": [[t - 10, 30.0], [t - 5, 25.0]]})
        self.assertEqual(sl.memory_fall(18.0), 12.0)
        self.assertEqual(sl.memory_fall(31.0), 0.0)
        sl.write_json(os.path.join(self.home, "guard.json"), {"t": t, "avail": [[t - 60, 50.0]]})
        self.assertEqual(sl.memory_fall(18.0), 0.0)                     # older than the window: no margin


if __name__ == "__main__":
    unittest.main()
