"""Studio Lock 4: the memory guard never leaves every job paused with no way forward (Dec 22, 2026). A paused job keeps
its memory, so two large first-time jobs could both be paused with memory still critical, and neither ever went on.
Real processes, paused and resumed for real; only the memory readings are simulated.
Run: python -m unittest discover tests."""
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m4 import Jobs, sl  # noqa: E402


class Forward(Jobs):
    def setUp(self):
        super().setUp()
        self.live("cpu=10,avail=0.5,total=16")          # critical, and it stays so: paused jobs keep their memory

    def state(self):
        return sl._read_json(os.path.join(self.home, "guard.json"), {})

    def look(self, holds, **st):
        """One look with every booked job growing 2 GB a minute, after 15 s of critical memory (what makes a pause)."""
        now, kept = time.time(), {k: v for k, v in self.state().items() if k not in ("t", "trees")}
        kept.update({"level": "critical", "bucket": 20, "last_pause": 0}, **st)
        sl.write_json(os.path.join(self.home, "guard.json"), dict(
            kept, t=now - 2, trees={h["id"]: [[now - 30, 1, -1.0]] for h in holds}))
        sl.guard_tick(force=True)
        return {x["hold"] for x in sl.paused_items()}

    def three(self):
        jobs = [self.job(owner=o) for o in ("a", "b", "c")]
        self.board(holds=[h for _, _, h in jobs])
        return jobs, [h for _, _, h in jobs]

    def test_the_last_job_still_running_is_never_paused_while_others_are(self):
        jobs, holds = self.three()
        self.assertEqual(len(self.look(holds)), 1)
        self.assertEqual(len(self.look(holds)), 2)
        for _ in range(3):                              # memory stays critical, the last one still grows
            paused = self.look(holds)
            self.assertEqual(len(paused), 2)
        p, f, h = next(j for j in jobs if j[2]["id"] not in paused)
        self.assertTrue(self.moving(f))

    def test_a_job_alone_can_still_be_paused(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.assertEqual(self.look([h]), {h["id"]})
        self.assertFalse(self.moving(f))

    def test_when_the_last_running_job_ends_a_paused_one_goes_on_though_memory_is_short(self):
        jobs, holds = self.three()
        self.look(holds)
        paused = self.look(holds)
        p, _, h = next(j for j in jobs if j[2]["id"] not in paused)
        p.kill()
        p.wait()
        left = [x for x in holds if x["id"] != h["id"]]
        self.board(holds=[dict(x, paused="memory") for x in left])
        self.assertEqual(len(self.look(left)), 2)       # not at once: memory may come back by itself
        self.assertEqual(len(self.look(left, alone_since=time.time() - sl.GUARD_ALONE_SECONDS + 20)), 2)
        still = self.look(left, alone_since=time.time() - sl.GUARD_ALONE_SECONDS - 1)
        self.assertEqual(len(still), 1)                 # one goes on, only one
        on = next(j for j in jobs if j[2]["id"] in {x["id"] for x in left} - still)
        self.assertTrue(self.moving(on[1]))
        self.assertGreater(self.state()["last_pause"], time.time() - 30)    # and gets time before another pause
        self.assertEqual(self.look(left), still)        # it is the last one running now: never paused again
        self.assertTrue(all(sl.pid_alive(j[0].pid) for j in jobs if j[0] is not p))    # nothing was ended

    def test_a_job_alone_paused_again_waits_longer_each_time_and_never_for_good(self):
        p, f, h = self.job()
        self.board(holds=[h])
        for wait in (120, 240, 480, 600, 600):
            self.assertEqual(self.look([h]), {h["id"]})
            self.assertEqual(self.look([h], alone_since=time.time() - wait + 20), {h["id"]}, wait)
            self.assertEqual(self.look([h], alone_since=time.time() - wait - 1), set(), wait)
        self.assertTrue(self.moving(f))

    def test_short_dips_back_to_normal_never_start_the_wait_over(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.look([h])
        self.look([h])
        since = self.state()["alone_since"]
        self.live("cpu=10,avail=12,total=16")
        self.look([h], level="critical", bucket=0)
        self.assertEqual(self.state()["alone_since"], since)

    def test_ask_first_still_waits_for_the_person(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"guard": "ask"}})
        p, f, h = self.job()
        self.board(holds=[h])
        self.look([h])
        self.assertEqual(self.look([h], alone_since=time.time() - 5000), {h["id"]})
        self.assertFalse(self.moving(f))

    def test_a_job_starting_processes_without_end_is_paused_even_as_the_last_one_and_goes_on_last(self):
        jobs = [self.job(owner=o) for o in ("a", "b")]
        holds = [h for _, _, h in jobs]
        self.board(holds=holds)
        paused = self.look(holds)
        last = next(h for h in holds if h["id"] not in paused)
        with mock.patch.object(sl, "RUNAWAY_PROCS", 0):
            self.assertEqual(len(self.look(holds)), 2)
        still = self.look(holds, alone_since=time.time() - 5000)
        self.assertEqual(still, {last["id"]})           # the ordinary job goes on first


if __name__ == "__main__":
    unittest.main()
