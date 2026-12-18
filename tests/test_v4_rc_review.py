"""Studio Lock 4, the release candidate's independent review (Dec 18, 2026): (a) a job that just started counts at its
booking until it has a reading and has run COMING_FRESH_MINUTES, or its reading reaches half its booking; (b) a job
gets every core when it runs alone, or when the memory measured free covers its learned peak scaled to that width;
history rows record the width so peaks are learned per width; (c) widths count the cores the old rule counted
(STUDIO_LOCK_CORES when set, as the kit's physical count, else this process's logical processors), the same for the
full width and for the divided one. Each test failed before its fix. Run: python -m unittest discover tests."""
import datetime
import os
import socket
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402


def hold(i, mem, started_min_ago=0.0, **more):
    t = (datetime.datetime.now(datetime.timezone.utc) - datetime.timedelta(minutes=started_min_ago))
    h = {"id": "h%d" % i, "owner": "agent-%d" % i, "job": "job %d" % i, "type": "test", "resources": [], "cpu": 0,
         "soft_cpu": 4, "mem_gb": mem, "gpu": False, "started": sl.iso(t), "expected_minutes": 60,
         "pid": os.getpid(), "pid_start": sl.pid_start(os.getpid()), "host": socket.gethostname(),
         "cost_source": "given", "via": "claim", "cpu_seen": [0.0, sl.iso()]}
    h.update(more)
    return h


LV = {"cpu": 10.0, "gpu": 0.0, "pressure": "normal", "commit_free_gb": None, "disk": {}, "avail_gb": 40.0}


class FreshGap(Base):
    """(a) memory_fresh and memory_room."""
    def m(self):
        self.in_home()
        return sl.machine(sl.load_config(os.path.join(self.home, "config.json")), v4=True)

    def test_a_small_first_reading_does_not_settle_a_job_early(self):
        m = self.m()
        b = {"holds": [hold(1, 8.0, 0.5, mem_now_gb=0.3)], "queue": [], "down": {}}    # read once, still small
        r = sl.memory_room(m, LV, b, None, ("x", "y"))
        self.assertEqual(r["fresh_gb"], 8.0)                # still counted at its booking
        self.assertEqual(r["room_gb"], round(40.0 - m["floor_gb"] - 8.0, 2))

    def test_a_measured_job_is_counted_once_while_fresh(self):
        m = self.m()
        b = {"holds": [hold(1, 8.0, 0.5, mem_now_gb=0.3, cost_source="measured")], "queue": [], "down": {}}
        r = sl.memory_room(m, LV, b, None, ("x", "y"))
        self.assertEqual((r["fresh_gb"], r["settled_gb"]), (8.0, 0.0))   # fresh, not also still to come

    def test_it_settles_after_its_minutes_with_a_reading(self):
        m = self.m()
        b = {"holds": [hold(1, 8.0, sl.COMING_FRESH_MINUTES + 1, mem_now_gb=0.3, cost_source="measured")],
             "queue": [], "down": {}}
        r = sl.memory_room(m, LV, b, None, ("x", "y"))
        self.assertEqual((r["fresh_gb"], r["settled_gb"]), (0.0, 7.7))   # settled: the measured peak still to come

    def test_it_settles_once_its_reading_reaches_half_its_booking(self):
        m = self.m()
        b = {"holds": [hold(1, 8.0, 0.5, mem_now_gb=4.0)], "queue": [], "down": {}}
        self.assertEqual(sl.memory_room(m, LV, b, None, ("x", "y"))["fresh"], [])

    def test_with_no_reading_it_counts_at_its_booking_for_its_first_minutes(self):
        m = self.m()
        b = {"holds": [hold(1, 6.0, 0.5)], "queue": [], "down": {}}
        self.assertEqual(sl.memory_room(m, LV, b, None, ("x", "y"))["fresh_gb"], 6.0)
        b = {"holds": [hold(1, 6.0, sl.COMING_FRESH_MINUTES + 3)], "queue": [], "down": {}}   # as live-fixes had it
        self.assertEqual(sl.memory_room(m, LV, b, None, ("x", "y"))["fresh_gb"], 0.0)


def history(home, rows):
    import json
    with open(os.path.join(home, "history.jsonl"), "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


def runs(owner, job, peak, n=3, width=None):
    out = []
    for i in range(n):
        r = {"kind": "released", "time": sl.iso(), "owner": owner, "type": "build", "job": job,
             "job_key": sl.job_key(job), "held_minutes": 4.0, "expected_minutes": 5, "avg_cores": 2.0,
             "peak_mem_gb": peak, "outcome": "ok", "hold": "r%d" % i}
        if width is not None:
            r["width"] = width
        out.append(r)
    return out


class Width(Base):
    """(b) and (c): job_width."""
    def setUp(self):
        super().setUp()
        self.in_home()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"

    def put(self, holds):
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": holds, "queue": [], "down": {}})

    def two_running(self, mem=4.0):
        me = hold(1, mem, 5.0, owner="me", job="build it", type="build", mem_now_gb=mem)
        other = hold(2, 4.0, 5.0, mem_now_gb=4.0)
        self.put([me, other])
        return me

    def width(self, h, avail):
        with mock.patch.object(sl, "live_v4", lambda **k: dict(LV, avail_gb=avail)):
            return sl.job_width({}, h)

    def test_alone_it_gets_every_core(self):
        me = hold(1, 4.0, 0.0, owner="me", job="build it", type="build")
        self.put([me])
        self.assertEqual(self.width(me, 2.0)["n"], 16)

    def test_room_for_its_scaled_peak_gives_every_core(self):
        history(self.home, runs("me", "build it", 3.0, width=8))          # 3 GB at 8 cores: about 6 GB at 16
        me = self.two_running()
        w = self.width(me, 40.0)
        self.assertEqual((w["n"], w["of"], w["jobs"]), (16, 16, 2))
        self.assertTrue(w.get("full_by_room"))

    def test_without_room_for_its_scaled_peak_the_cores_are_divided(self):
        history(self.home, runs("me", "build it", 3.0, width=8))
        me = self.two_running()
        self.assertEqual(self.width(me, 6.4 + 4.0)["n"], 8)               # 4 GB of room, the scaled peak needs more

    def test_no_learned_peak_keeps_the_divided_width(self):
        me = self.two_running()
        self.assertEqual(self.width(me, 60.0)["n"], 8)

    def test_a_peak_learned_without_a_width_counts_as_learned_at_the_old_rules_width(self):
        history(self.home, runs("me", "build it", 9.0))                    # no width: the old rule's 8 of 16
        me = self.two_running()
        room_for_unscaled = 6.4 + 12.0                                      # 12 GB of room: the 9 GB peak fits...
        self.assertEqual(self.width(me, room_for_unscaled)["n"], 8)        # ...but not 9 * 16 / 8 with its margin
        self.assertEqual(self.width(me, 6.4 + 30.0)["n"], 16)

    def test_peaks_learned_at_full_width_are_not_scaled_up(self):
        history(self.home, runs("me", "build it", 9.0, width=16))
        me = self.two_running()
        self.assertEqual(self.width(me, 6.4 + 12.0)["n"], 16)               # 9 GB with its margin fits in 12

    def test_a_finished_run_records_its_width(self):
        code, out = self.cli("run", "--owner", "a", "--", *[sys.executable, "-c", "pass"], env=self.v4())
        self.assertEqual(code, 0, out)
        rel = [r for r in self.rows() if r.get("kind") == "released"]
        self.assertEqual(rel[-1].get("width"), 16, rel[-1])
        st = sl.learned_stats()
        sample = next(v for k, v in st["learn"].items() if k.startswith("j\na\n"))[-1]
        self.assertEqual(sample[9], 16)                                    # learned per width

    def test_c_full_width_counts_the_cores_the_old_rule_counted(self):
        history(self.home, runs("me", "build it", 1.0, width=3))
        os.environ["STUDIO_LOCK_CORES"] = "6"                              # the kit: its physical count
        me = self.two_running()
        w = self.width(me, 60.0)
        self.assertEqual((w["n"], w["of"]), (6, 6))                        # every core, in the old rule's count
        os.environ.pop("STUDIO_LOCK_CORES")                                # no pin: this process's processors
        self.assertEqual(self.width(me, 60.0)["n"], sl.usable_cores())
        self.assertEqual(self.width(me, 6.4)["n"], max(1, sl.usable_cores() // 2))


if __name__ == "__main__":
    unittest.main()
