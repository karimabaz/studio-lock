"""Studio Lock 4, the release candidate's independent review (Dec 18, 2026): (a) a job that just started counts at its
booking until it has a reading and has run COMING_FRESH_MINUTES, or its reading reaches half its booking; (b) a job
gets every core unless its learned peak scaled to that width fits neither its booking nor the memory measured free
(docs/CORES.md, Dec 22, 2026: before, also when nothing was learned);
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

    def test_nothing_learned_gives_every_core(self):
        me = self.two_running()                                             # let in with its booking: the guess for
        self.assertEqual(self.width(me, 60.0)["n"], 16)                     # any width (docs/CORES.md)

    def test_peaks_learned_without_a_width_never_give_full_width(self):
        history(self.home, runs("me", "build it", 9.0))                    # no width: it may have run narrower than
        me = self.two_running()                                             # today's divided width, so its scaled
        self.assertEqual(self.width(me, 6.4 + 12.0)["n"], 8)               # peak is unknown: the divided width,
        self.assertEqual(self.width(me, 6.4 + 50.0)["n"], 8)               # however much room (Dec 18 review, S2)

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
        me = self.two_running(mem=0.5)                                      # a booking that doesn't cover its peak
        w = self.width(me, 60.0)
        self.assertEqual((w["n"], w["of"]), (6, 6))                        # every core, in the old rule's count
        os.environ.pop("STUDIO_LOCK_CORES")                                # no pin: this process's processors
        self.assertEqual(self.width(me, 60.0)["n"], sl.usable_cores())
        self.assertEqual(self.width(me, 6.4)["n"], max(1, sl.usable_cores() // 2))


if __name__ == "__main__":
    unittest.main()


class DashboardKeyHandOver(Base):
    """S1 (Dec 18 review): a page restarting on a changed file hands its key over in the private folder, and a key an
    older version left in the home is still taken, so an open tab keeps working across the upgrade."""
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._DASH_KEY_SLOT[:] = []
        self.addCleanup(os.environ.pop, "STUDIO_LOCK_DASHBOARD_KEY_FROM", None)

    def test_a_key_an_older_version_left_in_the_home_is_taken_and_removed(self):
        home_copy = sl.path("dashboard.key.4242")
        sl.write_json(home_copy, {"key": "k" * 32})
        os.environ["STUDIO_LOCK_DASHBOARD_KEY_FROM"] = "4242"
        self.assertEqual(sl._dashboard_key_kept(), "k" * 32)
        self.assertFalse(os.path.exists(home_copy))

    def test_the_private_copy_wins_and_both_are_removed(self):
        priv = sl.private_file("dashboard.key.4243", sl.path("dashboard.key.4243"))
        home_copy = sl.path("dashboard.key.4243")
        sl.write_json(priv, {"key": "p" * 32})
        if os.path.abspath(priv) != os.path.abspath(home_copy):
            sl.write_json(home_copy, {"key": "h" * 32})
        os.environ["STUDIO_LOCK_DASHBOARD_KEY_FROM"] = "4243"
        self.assertEqual(sl._dashboard_key_kept(), "p" * 32)
        self.assertFalse(os.path.exists(priv))
        self.assertFalse(os.path.exists(home_copy))

    def test_the_background_page_writes_its_key_in_the_private_folder(self):
        src = open(sl.__file__, encoding="utf-8").read()
        body = src[src.index("def dashboard_serve("):]
        body = body[:body.index("\ndef ")]
        self.assertIn('private_file("dashboard.key.%s" % slot', body)
        self.assertNotIn('keep = path("dashboard.key.%s" % slot)', body)
