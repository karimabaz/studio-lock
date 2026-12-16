"""Studio Lock 4 planner and learning tests. Pure functions, no machine needed."""
import datetime
import os
import sys
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), ".."))
import studio_lock as sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

M = {"cores": 16, "memory_gb": 64.0, "keep_cores": 4, "keep_memory_gb": 16.0, "budget_cores": 12,
     "budget_memory_gb": 48.0}
T0 = datetime.datetime(2026, 1, 5, 9, 0, tzinfo=datetime.timezone.utc)


def job(i, owner="a", kind="test", cpu=4, mem=6, gpu=False, minutes=10, expected=10, asked=0, blocked=False,
        outcome="ok", start=None, res=()):
    s = T0 + datetime.timedelta(minutes=asked if start is None else start)
    return dict(owner=owner, job="%s job" % kind, type=kind, resources=list(res), cpu=cpu, mem_gb=mem, gpu=gpu,
                expected=expected, asked=T0 + datetime.timedelta(minutes=asked), blocked=blocked, start=s,
                minutes=minutes, end=s + datetime.timedelta(minutes=minutes), outcome=outcome,
                fp=sl.fingerprint(owner, kind, "%s job" % kind))


def waiter(i, dur, weight=1.0, cpu=4, mem=6, gpu=False, waited=0.0, res=()):
    return dict(id=str(i), dur=dur, weight=weight, cpu=cpu, mem_gb=mem, gpu=gpu, waited=waited, resources=list(res))


class Learning(unittest.TestCase):
    def test_learns_typical_and_worst_time(self):
        k = sl.Knowledge([job(i, minutes=m) for i, m in enumerate([10, 12, 11, 30])])
        typ, worst, src = k.minutes(sl.fingerprint("a", "test", "test job"), "a", "test", 5)
        self.assertAlmostEqual(typ, 11.5)
        self.assertGreater(worst, typ)
        self.assertIn("learned", src)

    def test_corrects_an_agent_that_always_underestimates(self):
        k = sl.Knowledge([job(i, kind="build", minutes=20, expected=10) for i in range(3)])
        typ, _, src = k.minutes("new|build|other", "a", "build", 8)
        self.assertAlmostEqual(typ, 16)
        self.assertIn("corrected", src)

    def test_failure_rate_starts_humble_and_learns(self):
        fp = sl.fingerprint("a", "test", "test job")
        self.assertAlmostEqual(sl.Knowledge().fail_rate(fp), 0.2)
        k = sl.Knowledge([job(i, outcome="failed") for i in range(6)])
        self.assertGreater(k.fail_rate(fp), 0.6)

    def test_slowdown_needs_evidence_both_ways(self):
        fp = sl.fingerprint("a", "test", "test job")
        self.assertEqual(sl.Knowledge([job(0)]).slowdown(fp, "ai"), 1.0)
        alone = [job(i, minutes=10, start=i * 100) for i in range(2)]
        paired = []
        for i in range(2):
            paired.append(job(10 + i, minutes=20, start=500 + i * 100))
            paired.append(job(20 + i, owner="b", kind="ai", minutes=20, start=500 + i * 100))
        self.assertAlmostEqual(sl.Knowledge(alone + paired).slowdown(fp, "ai"), 2.0)


class Planning(unittest.TestCase):
    def test_short_blocked_job_goes_first(self):
        big = waiter(1, 60, cpu=12, mem=40)
        small = waiter(2, 5, weight=3.0, cpu=12, mem=40)
        order, sched, _ = sl.best_order([big, small], [], M)
        self.assertEqual(order[0]["id"], "2")
        self.assertEqual(sched["2"][0], 0)

    def test_backfill_never_delays_the_head(self):
        running = [dict(cpu=8, mem_gb=10, gpu=False, resources=[], finish=10.0)]
        head = waiter(1, 30, cpu=8, mem=10)
        quick = waiter(2, 5, cpu=4, mem=4)
        slow = waiter(3, 50, cpu=4, mem=4)
        s = sl.simulate([head, quick, slow], running, M)
        self.assertEqual(s["2"][0], 0)                 # fits now and ends before the head's turn
        self.assertEqual(s["1"][0], 10.0)              # the head starts as soon as room frees
        self.assertGreaterEqual(s["3"][0], 10.0)       # would have delayed the head, so it waited

    def test_fair_turn_still_comes_first(self):
        elder = waiter(1, 60, cpu=12, mem=40, waited=45)
        fresh = waiter(2, 2, weight=5.0, cpu=12, mem=40)
        order, _, _ = sl.best_order([fresh, elder], [], M)
        self.assertEqual(order[0]["id"], "1")

    def test_many_jobs_use_the_fast_plan(self):
        ws = [waiter(i, 5 + i, cpu=12, mem=40) for i in range(sl.EXACT_UP_TO + 3)]
        order, sched, cost = sl.best_order(ws, [], M)
        self.assertEqual(len(order), len(ws))
        self.assertEqual(order[0]["id"], "0")          # all equal weight: shortest first

    def test_a_job_too_big_never_loops(self):
        s = sl.simulate([waiter(1, 5, cpu=99)], [], M)
        self.assertEqual(s["1"][0], float("inf"))


class Compare(unittest.TestCase):
    def test_sample_day_shares_beat_one_at_a_time(self):
        jobs = sl.sample_workload(seed=3)
        one = sl.replay(jobs, M, sl.POLICIES[0])
        shares = sl.replay(jobs, M, sl.POLICIES[1])
        plan = sl.replay(jobs, M, sl.POLICIES[2])
        self.assertEqual(one["jobs"], shares["jobs"])
        self.assertEqual(plan["jobs"], len(jobs))
        self.assertLess(shares["finish_minutes"], one["finish_minutes"])
        self.assertLessEqual(plan["blocked_agent_minutes"], shares["blocked_agent_minutes"])

    def test_history_becomes_jobs(self):
        rows = [{"time": "2026-01-05T09:00:00Z", "kind": "busy", "owner": "a", "job": "j", "waiting_on_purpose": True},
                {"time": "2026-01-05T09:05:00Z", "kind": "claimed", "owner": "a", "job": "j", "hold": "h1",
                 "type": "test", "cpu": 4, "mem_gb": 6, "expected_minutes": 10},
                {"time": "2026-01-05T09:17:00Z", "kind": "released", "owner": "a", "job": "j", "hold": "h1",
                 "held_minutes": 12, "outcome": "failed"}]
        js = sl.intervals_from_history(rows)
        self.assertEqual(len(js), 1)
        self.assertTrue(js[0]["blocked"])
        self.assertEqual(js[0]["minutes"], 12)
        self.assertEqual((js[0]["start"] - js[0]["asked"]).total_seconds(), 300)


if __name__ == "__main__":
    unittest.main()
