"""Studio Lock 4: heat and fan readings per job, watch-only (an idea from Kyle Kane, @kylekane on X).
Run: python -m unittest discover tests. The readings are pinned with STUDIO_LOCK_FAKE_HEAT; the Windows sources are
stood in for by mocks, so these tests run on every system."""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, ago, sl  # noqa: E402

HOT = "cpu_c=71,throttle=0,freq=98,gpu_c=60,fan=1800"
FIELDS = ("heat_c_peak", "gpu_temp_c_peak", "fan_rpm_peak", "throttle_pct_max", "freq_pct_min", "heat_src")


def fresh_heat_state(test):
    """Each test starts with no reading and no source found yet; the process's own state comes back after."""
    saved = [(d, dict(d)) for d in (sl._HEAT, sl._HEAT_SRC, sl._HEAT_Q, sl._HEAT_GPU)]
    for d, _ in saved:
        d.clear()

    def restore():
        for d, old in saved:
            d.clear()
            d.update(old)
    test.addCleanup(restore)


class Runs(Base):
    def released(self):
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            return [r for r in map(json.loads, f) if r.get("kind") == "released"]

    def run_job(self, heat):
        code, out = self.cli("run", "--owner", "a", "--job", "warm job", "--minutes", "1", "--", sys.executable,
                             "-c", "import time; time.sleep(3)", env={"STUDIO_LOCK_FAKE_HEAT": heat})
        self.assertEqual(code, 0, out)
        rows = self.released()
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_fake_readings_flow_into_the_history(self):
        r = self.run_job(HOT)
        self.assertEqual((r["heat_c_peak"], r["gpu_temp_c_peak"], r["fan_rpm_peak"], r["throttle_pct_max"],
                          r["freq_pct_min"]), (71.0, 60.0, 1800, 0.0, 98.0))
        self.assertEqual(r["heat_src"], ["d3dkmt", "max_frequency", "perf_limit", "thermal_zone"])

    def test_a_missing_reading_is_left_out_never_zero(self):
        r = self.run_job("cpu_c=66.5")
        self.assertEqual(r["heat_c_peak"], 66.5)
        self.assertEqual(r["heat_src"], ["thermal_zone"])
        for k in ("gpu_temp_c_peak", "fan_rpm_peak", "throttle_pct_max", "freq_pct_min"):
            self.assertNotIn(k, r)

    def test_no_readings_at_all_leave_no_heat_fields(self):
        r = self.run_job("")
        for k in FIELDS:
            self.assertNotIn(k, r)


class Peaks(unittest.TestCase):
    def test_the_hottest_most_held_back_and_slowest_are_kept(self):
        s = sl.Sampler.__new__(sl.Sampler)              # only the heat part
        s.heat_peak, s.heat_src = {}, set()
        readings = [{"cpu_c": 60.0, "freq_pct": 99.0, "throttle_pct": 0.0, "src": ["thermal_zone", "max_frequency",
                                                                                  "perf_limit"]},
                    {"cpu_c": 82.5, "freq_pct": 71.0, "throttle_pct": 25.0, "src": ["thermal_zone"]},
                    {"cpu_c": 70.0, "fan_rpm": 2100, "src": ["d3dkmt"]}, None, {"src": []}]
        for h in readings:
            with mock.patch.object(sl, "heat_reading", lambda h=h: h):
                s.heat_sample()
        self.assertEqual(sl.heat_fields(s.heat_peak, s.heat_src), {
            "heat_c_peak": 82.5, "freq_pct_min": 71.0, "throttle_pct_max": 25.0, "fan_rpm_peak": 2100,
            "heat_src": ["d3dkmt", "max_frequency", "perf_limit", "thermal_zone"]})

    def test_a_failing_reading_never_reaches_the_job(self):
        s = sl.Sampler.__new__(sl.Sampler)
        s.heat_peak, s.heat_src = {}, set()
        with mock.patch.object(sl, "heat_reading", side_effect=RuntimeError("no")):
            s.heat_sample()                             # never raises
        self.assertEqual(sl.heat_fields(s.heat_peak, s.heat_src), {})


class Sources(unittest.TestCase):
    def setUp(self):
        fresh_heat_state(self)
        env = mock.patch.dict(os.environ)
        env.start()
        self.addCleanup(env.stop)
        os.environ.pop("STUDIO_LOCK_FAKE_HEAT", None)

    def test_off_windows_it_is_none_without_error(self):
        with mock.patch.object(sl, "IS_WIN", False):
            self.assertIsNone(sl.heat_reading())
            self.assertIsNone(sl.heat_reading(fresh=True))
            self.assertIsNone(sl.live_heat())
            with mock.patch("sys.stdout") as out:
                self.assertEqual(sl.heat_command(), 0)
            self.assertIn("Windows only", "".join(c.args[0] for c in out.write.call_args_list))

    def test_a_failing_source_is_dropped_once_and_not_retried(self):
        counters = mock.Mock(side_effect=OSError("no counters"))
        gpu = mock.Mock(side_effect=OSError("no gdi32"))
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_heat_counters", counters), \
                mock.patch.object(sl, "_heat_gpu", gpu):
            for _ in range(4):
                self.assertEqual(sl.heat_reading(fresh=True), {"src": []})
        self.assertEqual((counters.call_count, gpu.call_count), (1, 1))
        self.assertEqual(set(sl.heat_sources().values()), {"off"})

    def test_a_source_that_gives_nothing_gets_two_tries_then_is_dropped(self):
        counters = mock.Mock(return_value={})
        gpu = mock.Mock(return_value=(False, None, None))
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_heat_counters", counters), \
                mock.patch.object(sl, "_heat_gpu", gpu):
            for _ in range(5):
                sl.heat_reading(fresh=True)
        self.assertEqual((counters.call_count, gpu.call_count), (sl.HEAT_TRIES, sl.HEAT_TRIES))
        self.assertEqual(set(sl.heat_sources().values()), {"off"})

    def test_working_sources_are_read_and_converted(self):
        vals = {sl.HEAT_ZONE_HP: {"\\_TZ.TZ00": 3231.5, "\\_TZ.TZ01": 3131.5, "\\_TZ.BAD": 9999.0},
                sl.HEAT_ZONE: {"\\_TZ.TZ00": 323.0}, sl.HEAT_LIMIT: {"_Total": 80.0},
                sl.HEAT_FREQ: {"_Total": 64.0}}
        asked = []

        def counters(paths):
            asked.append(list(paths))
            return {p: vals[p] for p in paths}
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_heat_counters", counters), \
                mock.patch.object(sl, "_heat_gpu", return_value=(True, 58.0, None)):
            h = sl.heat_reading(fresh=True)
            sl.heat_reading(fresh=True)
        self.assertEqual(h["cpu_c"], 50.0)              # 3231.5 tenths of a kelvin; 9999 (726 C) is no reading
        self.assertEqual((h["throttle_pct"], h["freq_pct"], h["gpu_c"]), (20.0, 64.0, 58.0))
        self.assertNotIn("fan_rpm", h)                  # not reported: left out, never 0
        self.assertEqual(h["src"], ["thermal_zone", "perf_limit", "max_frequency", "d3dkmt"])
        self.assertIn(sl.HEAT_ZONE, asked[0])
        self.assertNotIn(sl.HEAT_ZONE, asked[1])        # the high precision zone works: the other is dropped
        self.assertEqual(sl.heat_sources()["thermal_zone"], "off")

    def test_a_reading_is_reused_never_sampled_faster(self):
        counters = mock.Mock(return_value={sl.HEAT_FREQ: {"_Total": 90.0}})
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_heat_counters", counters), \
                mock.patch.object(sl, "_heat_gpu", return_value=(False, None, None)):
            for _ in range(5):
                self.assertEqual(sl.heat_reading()["freq_pct"], 90.0)
        self.assertEqual(counters.call_count, 1)

    def test_the_words_for_people(self):
        self.assertEqual(sl.heat_words({"cpu_c": 71.2, "throttle_pct": 0.0, "src": []}),
                         "Heat: 71 C, CPU at full speed, fan speed not reported by this PC")
        self.assertEqual(sl.heat_words({"cpu_c": 90, "throttle_pct": 30, "gpu_c": 70, "fan_rpm": 2000, "src": []}),
                         "Heat: 90 C, CPU held back 30%, graphics 70 C, fan 2000 RPM")


class OldHistory(Base):
    def test_records_without_heat_still_load_everywhere(self):
        old = {"time": ago(90), "kind": "released", "owner": "a", "job": "old job", "held_minutes": 10,
               "outcome": "ok", "cpu": 2, "mem_gb": 4, "type": "build", "avg_cores": 1.0, "peak_mem_gb": 2.0}
        new = dict(old, time=ago(80), job="new job", heat_c_peak=80.0, fan_rpm_peak=2000, heat_src=["thermal_zone"])
        with open(os.path.join(self.home, "history.jsonl"), "w", encoding="utf-8") as f:
            f.write(json.dumps(old) + "\n" + json.dumps(new) + "\n")
        for args in (("history",), ("metrics",), ("metrics", "--json"), ("status",), ("report",)):
            code, out = self.cli(*args, env={"STUDIO_LOCK_FAKE_HEAT": HOT})
            self.assertIn(code, (0, 1), (args, out))
            self.assertNotIn("Traceback", out)
        self.in_home()
        self.assertEqual([r["job"] for r in sl.read_history() if r.get("kind") == "released"], ["old job", "new job"])


class WatchOnly(Base):
    """Heat never changes whether a job runs, waits or pauses."""

    def decide(self, heat):
        self.in_home()
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        out = []
        for holds, mem in (([], 6), ([self.hold(46)], 6)):   # one that fits, one that must wait
            self.board(holds=holds)
            c = {"cpu": 2, "mem_gb": mem, "gpu": False, "source": "given"}
            seen = mock.Mock(return_value=heat)
            with mock.patch.object(sl, "heat_reading", seen):
                ok, got = sl.try_book(cfg, "b", "tests", 5, os.getpid(), "test", [], c, "claim")
            self.assertEqual(seen.call_count, 0)        # the decision never even reads heat
            out.append((ok, got if not ok else None))
            if ok:
                sl.release("b", got["id"], quiet=True)
        return out

    def test_the_decision_is_identical_with_heat_present_or_absent(self):
        hot = {"cpu_c": 124.0, "throttle_pct": 90.0, "freq_pct": 10.0, "gpu_c": 120.0, "fan_rpm": 9000,
               "src": ["thermal_zone"]}
        with_heat, without = self.decide(hot), self.decide(None)
        self.assertEqual(with_heat, without)
        self.assertEqual([ok for ok, _ in with_heat], [True, False])

    def test_status_answers_the_same_with_heat_present_or_absent(self):
        self.board(holds=[self.hold(46)])
        hot = self.cli("status", "--json", env={"STUDIO_LOCK_FAKE_HEAT": "cpu_c=124,throttle=95,freq=5,fan=9000"})
        none = self.cli("status", "--json", env={"STUDIO_LOCK_FAKE_HEAT": ""})
        self.assertEqual(hot[0], none[0])


class Command(Base):
    def test_heat_says_what_there_is_and_what_is_missing(self):
        code, out = self.cli("heat", env={"STUDIO_LOCK_FAKE_HEAT": "cpu_c=71,throttle=0,freq=98"})
        self.assertEqual(code, 0, out)
        self.assertIn("Heat: 71 C, CPU at full speed, fan speed not reported by this PC", out)
        self.assertIn("fan speed: not reported by this PC without the maker's software", out)
        self.assertIn("graphics temperature: not reported", out)
        code, out = self.cli("heat", "--json", env={"STUDIO_LOCK_FAKE_HEAT": HOT})
        d = json.loads(out)
        self.assertEqual(d["readings"], {"cpu_c": 71.0, "throttle_pct": 0.0, "freq_pct": 98.0, "gpu_c": 60.0,
                                         "fan_rpm": 1800})
        self.assertEqual((d["missing"], d["watch_only"]), ({}, True))

    def test_the_report_carries_live_heat(self):
        code, out = self.cli("report", env={"STUDIO_LOCK_FAKE_HEAT": HOT})
        heat = json.loads(out)["live"]["heat"]
        self.assertEqual((heat["cpu_c"], heat["fan_rpm"]), (71.0, 1800))
        self.assertEqual(heat["words"], "Heat: 71 C, CPU at full speed, graphics 60 C, fan 1800 RPM")

    def test_no_dashes_in_the_new_words(self):
        for text in list(sl.HEAT_MISSING.values()) + [sl.heat_words({"src": []}), sl.heat_words(None)]:
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)


if __name__ == "__main__":
    unittest.main()
