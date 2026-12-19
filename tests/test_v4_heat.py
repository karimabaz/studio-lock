"""Studio Lock 4: heat and fan readings per job, watch-only (an idea from Kyle Kane, @kylekane on X).
Run: python -m unittest discover tests. The readings are pinned with STUDIO_LOCK_FAKE_HEAT; the Windows sources are
stood in for by mocks, so these tests run on every system."""
import json
import os
import shutil
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, ago, sl  # noqa: E402

HOT = "zone_c=71,throttle=0,freq=98,gpu_c=60,fan=1800"
FIELDS = ("zone_c_peak", "gpu_temp_c_peak", "fan_rpm_peak", "throttle_pct_max", "freq_pct_min_throttled",
          "heat_src")


def fresh_heat_state(test):
    """Each test starts with no reading and no source found yet; the process's own state comes back after."""
    saved = [(d, dict(d)) for d in (sl._HEAT, sl._HEAT_SRC, sl._HEAT_Q, sl._HEAT_GPU, sl._HEAT_ZONES)]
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

    def run_job(self, heat, gpu=False, seconds=3):
        extra = ["--gpu"] if gpu else []
        code, out = self.cli("run", "--owner", "a", "--job", "warm job", "--minutes", "1", *extra, "--",
                             sys.executable, "-c", "import time; time.sleep(%s)" % seconds,
                             env={"STUDIO_LOCK_FAKE_HEAT": heat, "STUDIO_LOCK_FAKE_GPU": "unified"})
        self.assertEqual(code, 0, out)
        rows = self.released()
        self.assertEqual(len(rows), 1, rows)
        return rows[0]

    def test_fake_readings_flow_into_the_history(self):
        r = self.run_job("zone_c=71,throttle=10,freq=80,gpu_c=60,fan=1800", gpu=True)
        self.assertEqual((r["zone_c_peak"], r["gpu_temp_c_peak"], r["fan_rpm_peak"], r["throttle_pct_max"],
                          r["freq_pct_min_throttled"]), (71.0, 60.0, 1800, 10.0, 80.0))
        self.assertEqual(r["heat_src"], ["d3dkmt", "max_frequency", "perf_limit", "thermal_zone"])

    def test_the_graphics_card_is_asked_only_for_a_job_that_booked_it(self):
        r = self.run_job(HOT)
        self.assertEqual(r["zone_c_peak"], 71.0)
        self.assertNotIn("gpu_temp_c_peak", r)
        self.assertNotIn("fan_rpm_peak", r)
        self.assertNotIn("d3dkmt", r["heat_src"])

    def test_speed_is_kept_only_while_held_back(self):
        r = self.run_job("zone_c=60,throttle=0,freq=40")   # an idle dip is not heat
        self.assertNotIn("freq_pct_min_throttled", r)
        self.assertEqual(r["throttle_pct_max"], 0.0)

    def test_a_missing_reading_is_left_out_never_zero(self):
        r = self.run_job("zone_c=66.5")
        self.assertEqual(r["zone_c_peak"], 66.5)
        self.assertEqual(r["heat_src"], ["thermal_zone"])
        for k in ("gpu_temp_c_peak", "fan_rpm_peak", "throttle_pct_max", "freq_pct_min_throttled"):
            self.assertNotIn(k, r)

    def test_no_readings_at_all_leave_no_heat_fields(self):
        r = self.run_job("")
        for k in FIELDS:
            self.assertNotIn(k, r)

    def test_heat_off_in_the_config_reads_nothing(self):
        with open(os.path.join(self.home, "config.json"), encoding="utf-8") as f:
            cfg = json.load(f)
        with open(os.path.join(self.home, "config.json"), "w", encoding="utf-8") as f:
            json.dump(dict(cfg, heat=False), f)
        r = self.run_job(HOT)
        for k in FIELDS:
            self.assertNotIn(k, r)
        code, out = self.cli("report", env={"STUDIO_LOCK_FAKE_HEAT": HOT})
        self.assertIsNone(json.loads(out)["live"]["heat"])
        code, out = self.cli("heat", env={"STUDIO_LOCK_FAKE_HEAT": HOT})
        self.assertEqual(code, 0, out)
        self.assertIn('off in this computer\'s config ("heat": false)', out)


class Latency(Base):
    """A heat source that hangs never holds up a release or a status."""

    def test_a_hanging_source_never_holds_up_the_release_or_the_status(self):
        stamp = os.path.join(self.home, "job-ended")
        job = "import time; time.sleep(2.7); open(%r, 'w').write(repr(time.time()))" % stamp
        slow = {"STUDIO_LOCK_FAKE_HEAT": HOT, "STUDIO_LOCK_FAKE_HEAT_DELAY": "5"}
        code, out = self.cli("run", "--owner", "a", "--job", "j", "--minutes", "1", "--", sys.executable, "-c", job,
                             env=slow)
        done = time.time()
        self.assertEqual(code, 0, out)
        with open(stamp, encoding="utf-8") as f:
            ended = float(f.read())
        self.assertLess(done - ended, 1.0, "the release waited on heat")
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            rel = [r for r in map(json.loads, f) if r.get("kind") == "released"]
        self.assertEqual(len(rel), 1)
        for k in FIELDS:                                # the reading never finished: nothing made up
            self.assertNotIn(k, rel[0])

        def timed(env):
            t = time.time()
            code, out = self.cli("status", "--json", env=env)
            return time.time() - t, code, out
        base = min(timed({"STUDIO_LOCK_FAKE_HEAT": HOT})[0] for _ in range(2))
        took, code, out = timed(slow)
        self.assertLess(took - base, 1.0, "status waited on heat")
        self.assertIn(code, (0, 1), out)


class Peaks(unittest.TestCase):
    def sampler(self, gpu=False):
        s = sl.Sampler.__new__(sl.Sampler)              # only the heat part
        s.heat_peak, s.heat_src, s.heat_on, s.gpu_job = {}, set(), True, gpu
        return s

    def test_the_hottest_and_most_held_back_are_kept(self):
        s = self.sampler()
        readings = [{"zone_c": 60.0, "freq_pct": 99.0, "throttle_pct": 0.0, "src": ["thermal_zone", "max_frequency",
                                                                                   "perf_limit"]},
                    {"zone_c": 82.5, "freq_pct": 71.0, "throttle_pct": 25.0, "src": ["thermal_zone"]},
                    {"zone_c": 70.0, "freq_pct": 30.0, "throttle_pct": 0.0, "src": []},   # idle dip: not kept
                    {"zone_c": 70.0, "fan_rpm": 2100, "src": ["d3dkmt"]}, None, {"src": []}]
        for h in readings:
            with mock.patch.object(sl, "heat_reading", lambda h=h, **kw: h):
                s.heat_sample()
        self.assertEqual(sl.heat_fields(s.heat_peak, s.heat_src), {
            "zone_c_peak": 82.5, "freq_pct_min_throttled": 71.0, "throttle_pct_max": 25.0, "fan_rpm_peak": 2100,
            "heat_src": ["d3dkmt", "max_frequency", "perf_limit", "thermal_zone"]})

    def test_the_sampler_asks_the_card_only_for_a_graphics_job(self):
        for gpu in (False, True):
            seen = mock.Mock(return_value={"src": []})
            with mock.patch.object(sl, "heat_reading", seen):
                self.sampler(gpu).heat_sample()
            self.assertEqual(seen.call_args.kwargs["gpu"], gpu)

    def test_a_failing_reading_never_reaches_the_job(self):
        s = self.sampler()
        with mock.patch.object(sl, "heat_reading", side_effect=RuntimeError("no")):
            s.heat_sample()                             # never raises
        self.assertEqual(sl.heat_fields(s.heat_peak, s.heat_src), {})

    def test_heat_comes_after_the_memory_check(self):
        order = []
        s = sl.Sampler()
        with mock.patch.object(sl, "mem_state", side_effect=lambda: order.append("memory") or {
                "pressure": None, "avail_gb": 10.0, "total_gb": 64.0}), \
                mock.patch.object(s, "heat_sample", lambda: order.append("heat")):
            s.sample(None)
        self.assertEqual(order[-2:], ["memory", "heat"])


class Sources(unittest.TestCase):
    def setUp(self):
        fresh_heat_state(self)
        self.home = tempfile.mkdtemp(prefix="studio-lock-heat-")
        self.addCleanup(shutil.rmtree, self.home, True)
        env = mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": self.home})
        env.start()
        self.addCleanup(env.stop)
        for k in ("STUDIO_LOCK_FAKE_HEAT", "STUDIO_LOCK_FAKE_HEAT_DELAY", "STUDIO_LOCK_HISTORY"):
            os.environ.pop(k, None)
        win = mock.patch.object(sl, "IS_WIN", True)
        win.start()
        self.addCleanup(win.stop)

    def test_off_windows_it_is_none_without_error(self):
        with mock.patch.object(sl, "IS_WIN", False):
            self.assertIsNone(sl.heat_reading())
            self.assertIsNone(sl.heat_reading(fresh=True, gpu=True))
            self.assertIsNone(sl.heat_reading(cached_only=True))
            self.assertIsNone(sl.live_heat())
            with mock.patch("sys.stdout") as out:
                self.assertEqual(sl.heat_command({}), 0)
            self.assertIn("Windows only", "".join(c.args[0] for c in out.write.call_args_list))

    def test_a_failing_source_is_dropped_once_and_not_retried(self):
        counters = mock.Mock(side_effect=OSError("no counters"))
        gpu = mock.Mock(side_effect=OSError("no gdi32"))
        with mock.patch.object(sl, "_heat_counters", counters), mock.patch.object(sl, "_heat_gpu", gpu):
            for _ in range(4):
                self.assertEqual(sl.heat_reading(fresh=True, gpu=True)["src"], [])
        self.assertEqual((counters.call_count, gpu.call_count), (1, 1))
        self.assertEqual(set(sl.heat_sources().values()), {"off"})

    def test_a_source_that_gives_nothing_gets_two_tries_then_is_dropped(self):
        counters = mock.Mock(return_value={})
        gpu = mock.Mock(return_value=(False, None, None))
        with mock.patch.object(sl, "_heat_counters", counters), mock.patch.object(sl, "_heat_gpu", gpu):
            for _ in range(5):
                sl.heat_reading(fresh=True, gpu=True)
        self.assertEqual((counters.call_count, gpu.call_count), (sl.HEAT_TRIES, sl.HEAT_TRIES))
        self.assertEqual(set(sl.heat_sources().values()), {"off"})

    def test_the_card_is_closed_when_dropped_and_tried_again_later(self):
        sl._HEAT_GPU.update(api={"fake": True}, handles=[7, 8])
        closed = mock.Mock()
        gpu = mock.Mock(side_effect=OSError("driver said no"))
        with mock.patch.object(sl, "_heat_counters", return_value={}), mock.patch.object(sl, "_heat_gpu", gpu), \
                mock.patch.object(sl, "_heat_gpu_close", closed):
            sl.heat_reading(fresh=True, gpu=True)
            sl.heat_reading(fresh=True, gpu=True)
            self.assertEqual(gpu.call_count, 1)
            self.assertEqual(closed.call_count, 1)      # its adapter handles are closed when it is dropped
            sl._HEAT_GPU["off_at"] -= sl.HEAT_GPU_REFRESH + 1
            sl.heat_reading(fresh=True, gpu=True)
        self.assertEqual(gpu.call_count, 2)             # a long-lived process tries the card again

    def test_the_card_is_never_asked_without_a_graphics_job(self):
        gpu = mock.Mock(return_value=(True, 50.0, 1500))
        with mock.patch.object(sl, "_heat_counters", return_value={}), mock.patch.object(sl, "_heat_gpu", gpu):
            h = sl.heat_reading(fresh=True)
        self.assertEqual(gpu.call_count, 0)
        self.assertNotIn("gpu_c", h)
        self.assertFalse(h["gpu_asked"])

    def test_working_sources_are_read_and_converted(self):
        vals = {sl.HEAT_ZONE_HP: {"\\_TZ.TZ00": 3231.5, "\\_TZ.TZ01": 3131.5, "\\_TZ.BAD": 9999.0},
                sl.HEAT_ZONE: {"\\_TZ.TZ00": 323.0}, sl.HEAT_LIMIT: {"_Total": 80.0},
                sl.HEAT_FREQ: {"_Total": 64.0}}
        asked = []

        def counters(paths):
            asked.append(list(paths))
            return {p: vals[p] for p in paths if p in vals}   # a counter this PC lacks (% Passive Limit) gives nothing
        with mock.patch.object(sl, "_heat_counters", counters), \
                mock.patch.object(sl, "_heat_gpu", return_value=(True, 58.0, None)):
            h = sl.heat_reading(fresh=True, gpu=True)
            sl.heat_reading(fresh=True, gpu=True)
        self.assertEqual(h["zone_c"], 50.0)             # 3231.5 tenths of a kelvin; 9999 (726 C) is no reading
        self.assertEqual((h["throttle_pct"], h["freq_pct"], h["gpu_c"]), (20.0, 64.0, 58.0))
        self.assertNotIn("fan_rpm", h)                  # not reported: left out, never 0
        self.assertEqual(h["src"], ["thermal_zone", "perf_limit", "max_frequency", "d3dkmt"])
        self.assertIn(sl.HEAT_ZONE, asked[0])
        self.assertNotIn(sl.HEAT_ZONE, asked[1])        # the high precision zone works: the other is dropped
        self.assertEqual(sl.heat_sources()["thermal_zone"], "off")

    def zone_reading(self, kelvin_tenths):
        vals = {sl.HEAT_ZONE_HP: {"\\_TZ.TZ00": kelvin_tenths}}
        with mock.patch.object(sl, "_heat_counters", lambda paths: {p: vals[p] for p in paths if p in vals}):
            return sl.heat_reading(fresh=True)

    def test_a_placeholder_zone_is_left_out_until_a_zone_here_moves(self):
        h = self.zone_reading(3010.0)                   # exactly 301 K: a firmware placeholder
        self.assertNotIn("zone_c", h)
        self.assertTrue(h["zone_fixed"])
        h = self.zone_reading(3215.0)                   # it moved: a real zone, now and in every later process
        self.assertEqual(h["zone_c"], 48.4)
        sl._HEAT_ZONES.clear()
        with open(os.path.join(self.home, "heat-zones.json"), encoding="utf-8") as f:
            self.assertTrue(json.load(f)["zones"]["hp:\\_TZ.TZ00"]["changed"])
        h = self.zone_reading(3030.0)                   # 303 K, but this zone is known to move
        self.assertEqual(h["zone_c"], 29.9)

    def test_a_zone_that_never_moves_is_reported_as_fixed(self):
        h = self.zone_reading(3001.5)
        self.assertEqual(h["zone_c"], 27.0)             # new and not a placeholder: counted for now
        sl._HEAT_ZONES["zones"]["hp:\\_TZ.TZ00"]["since"] -= sl.HEAT_FIXED_SECONDS + 1
        h = self.zone_reading(3001.5)
        self.assertNotIn("zone_c", h)
        self.assertTrue(h["zone_fixed"])
        self.assertEqual(sl.heat_words(h), "Heat: not reported (this PC's thermal zone shows a fixed value)")
        vals = {sl.HEAT_ZONE_HP: {"\\_TZ.TZ00": 3001.5}}
        with mock.patch.object(sl, "_heat_counters", lambda paths: {p: vals[p] for p in paths if p in vals}), \
                mock.patch.object(sl, "_heat_gpu", return_value=(False, None, None)), mock.patch("sys.stdout") as out:
            sl.heat_command({})
        said = "".join(c.args[0] for c in out.write.call_args_list)
        self.assertIn("this PC's thermal zone shows a fixed value, not a real temperature", said)

    def test_a_reading_is_reused_never_sampled_faster(self):
        counters = mock.Mock(return_value={sl.HEAT_FREQ: {"_Total": 90.0}})
        with mock.patch.object(sl, "_heat_counters", counters):
            for _ in range(5):
                self.assertEqual(sl.heat_reading()["freq_pct"], 90.0)
        self.assertEqual(counters.call_count, 1)

    def test_a_job_end_reads_nothing_new(self):
        counters = mock.Mock(return_value={sl.HEAT_FREQ: {"_Total": 90.0}})
        with mock.patch.object(sl, "_heat_counters", counters):
            self.assertIsNone(sl.heat_reading(cached_only=True))
            sl.heat_reading()
            self.assertEqual(sl.heat_reading(cached_only=True)["freq_pct"], 90.0)
            sl._HEAT["at"] -= sl.HEAT_RECENT + 1
            self.assertIsNone(sl.heat_reading(cached_only=True))
        self.assertEqual(counters.call_count, 1)

    def test_a_reader_never_waits_for_another_thread(self):
        sl._HEAT_LOCK.acquire()
        try:
            t = time.time()
            self.assertEqual(sl.heat_reading(fresh=True), {"src": []})
            self.assertLess(time.time() - t, 0.2)
        finally:
            sl._HEAT_LOCK.release()

    def test_a_hanging_source_turns_heat_off_for_the_process_once(self):
        release = threading.Event()
        self.addCleanup(release.set)
        sample = mock.Mock(side_effect=lambda gpu=False: release.wait(10) and {"src": []})
        logged = mock.Mock()
        with mock.patch.object(sl, "_heat_sample", sample), mock.patch.object(sl, "log_event", logged), \
                mock.patch.object(sl, "HEAT_FIRST_SLOW", 0.8):
            t = time.time()
            self.assertEqual(sl.heat_reading(), {"src": []})
            self.assertLess(time.time() - t, sl.HEAT_WAIT + 0.3)    # the caller never waits for it
            self.assertEqual(sl.heat_reading(fresh=True), {"src": []})   # still under way: no second thread
            time.sleep(0.9)
            for _ in range(3):
                self.assertEqual(sl.heat_reading(fresh=True), {"src": [], "slow": True})
        self.assertEqual(sample.call_count, 1)
        self.assertEqual(logged.call_count, 1)
        self.assertEqual(logged.call_args.args[0], "heat_off")
        self.assertEqual(set(sl.heat_sources().values()), {"slow"})

    def test_a_slow_reading_that_finishes_late_is_still_used_once_in_time(self):
        sample = mock.Mock(side_effect=lambda gpu=False: time.sleep(0.8) or {"zone_c": 40.0, "src": []})
        with mock.patch.object(sl, "_heat_sample", sample):
            self.assertEqual(sl.heat_reading(), {"src": []})   # a slow first reading (loading the counters)
            time.sleep(0.5)
            self.assertEqual(sl.heat_reading()["zone_c"], 40.0)
        self.assertEqual(sample.call_count, 1)

    def test_the_words_for_people(self):
        self.assertEqual(sl.heat_words({"zone_c": 71.2, "throttle_pct": 0.0, "gpu_asked": True, "src": []}),
                         "Heat: 71 C, CPU at full speed, fan speed not reported by this PC")
        self.assertEqual(sl.heat_words({"zone_c": 71.2, "throttle_pct": 0.0, "src": []}),
                         "Heat: 71 C, CPU at full speed")      # the card wasn't asked: nothing said about it
        self.assertEqual(sl.heat_words({"zone_c": 90, "throttle_pct": 30, "gpu_c": 70, "fan_rpm": 2000, "src": []}),
                         "Heat: 90 C, CPU held back 30% (heat or power), graphics 70 C, fan 2000 RPM")

    def test_fake_readings_are_bounded(self):
        self.assertEqual(sl._heat_fake("zone_c=1e400,fan=1e400,gpu_c=900,throttle=-5,freq=nan", gpu=True),
                         {"src": [], "gpu_asked": True})
        self.assertEqual(sl._heat_fake("cpu_c=70,fan=99999999,gpu_c=61", gpu=True),
                         {"zone_c": 70.0, "gpu_c": 61.0, "src": ["thermal_zone", "d3dkmt"], "gpu_asked": True})


class Layout(unittest.TestCase):
    """The D3DKMT structures match d3dkmthk.h on every system (they load nothing)."""

    def test_sizes_and_offsets(self):
        st = sl._d3dkmt_structs()
        import ctypes
        self.assertEqual(ctypes.sizeof(st["PERFDATA"]), 64)
        self.assertEqual((st["PERFDATA"].FanRPM.offset, st["PERFDATA"].Power.offset,
                          st["PERFDATA"].Temperature.offset), (48, 52, 56))
        self.assertEqual(st["PERFDATA"].MemoryFrequency.offset, 8)
        self.assertEqual(ctypes.sizeof(st["ADAPTERINFO"]), 20)
        self.assertEqual(ctypes.sizeof(st["CLOSEADAPTER"]), 4)

    def test_the_query_type_is_the_headers(self):
        self.assertEqual(sl.KMTQAITYPE_ADAPTERPERFDATA, 62)


class OldHistory(Base):
    def test_records_without_heat_still_load_everywhere(self):
        old = {"time": ago(90), "kind": "released", "owner": "a", "job": "old job", "held_minutes": 10,
               "outcome": "ok", "cpu": 2, "mem_gb": 4, "type": "build", "avg_cores": 1.0, "peak_mem_gb": 2.0}
        new = dict(old, time=ago(80), job="new job", zone_c_peak=80.0, fan_rpm_peak=2000, heat_src=["thermal_zone"])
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
        # The running job's reading is pinned (mem_now_gb, read just now so note_activity leaves it): otherwise it is
        # this test process's own memory, which grows as the test runs, and "46.0 GB" turned into "45.9 GB".
        steady = self.hold(46, mem_now_gb=0.5, cpu_seen=[0.0, sl.iso()])
        for holds, mem in (([], 6), ([steady], 6)):   # one that fits, one that must wait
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
        hot = {"zone_c": 124.0, "throttle_pct": 90.0, "freq_pct": 10.0, "gpu_c": 120.0, "fan_rpm": 9000,
               "src": ["thermal_zone"]}
        with_heat, without = self.decide(hot), self.decide(None)
        self.assertEqual(with_heat, without)
        self.assertEqual([ok for ok, _ in with_heat], [True, False])
        self.assertIn("45.5 GB is kept in hand", with_heat[1][1])    # the pinned reading: 46 booked, 0.5 used

    def test_status_answers_the_same_with_heat_present_or_absent(self):
        self.board(holds=[self.hold(46)], queue=[{"owner": "q", "job": "next", "type": "build", "resources": [],
                                                  "cpu": 0, "mem_gb": 20, "gpu": False, "since": ago(5),
                                                  "seen": sl.iso(), "expected_minutes": 20}])
        answers = []
        for heat in ("zone_c=124,throttle=95,freq=5,gpu_c=120,fan=9000", ""):
            code, out = self.cli("status", "--json", env={"STUDIO_LOCK_FAKE_HEAT": heat})
            s = json.loads(out)
            pick = {"running": [(j["owner"], j["job"], j["cpu"], j["memory_gb"]) for j in s["running"]],
                    "waiting": [(j["owner"], j["job"], j["position"], j["why"]) for j in s["waiting"]],
                    "mode": s["mode"], "booked": s["booked"]}
            answers.append((code, pick))
        self.assertEqual(answers[0], answers[1])
        self.assertEqual(len(answers[0][1]["running"]), 1)
        self.assertEqual(len(answers[0][1]["waiting"]), 1)


class Command(Base):
    def test_heat_says_what_there_is_and_what_is_missing(self):
        code, out = self.cli("heat", env={"STUDIO_LOCK_FAKE_HEAT": "zone_c=71,throttle=0,freq=98"})
        self.assertEqual(code, 0, out)
        self.assertIn("Heat: 71 C, CPU at full speed, fan speed not reported by this PC", out)
        self.assertIn("fan speed: not reported by this PC without the maker's software", out)
        self.assertIn("graphics temperature: not reported", out)
        code, out = self.cli("heat", "--json", env={"STUDIO_LOCK_FAKE_HEAT": HOT})
        d = json.loads(out)
        self.assertEqual(d["readings"], {"zone_c": 71.0, "throttle_pct": 0.0, "freq_pct": 98.0, "gpu_c": 60.0,
                                         "fan_rpm": 1800})
        self.assertEqual((d["missing"], d["watch_only"]), ({}, True))

    def test_the_report_carries_live_heat_and_asks_the_card_only_when_booked(self):
        self.board(holds=[])                            # a board, so `report` adds no note on stderr (integrations)
        code, out = self.cli("report", env={"STUDIO_LOCK_FAKE_HEAT": HOT})
        heat = json.loads(out)["live"]["heat"]
        self.assertEqual(heat["zone_c"], 71.0)
        self.assertNotIn("fan_rpm", heat)               # no graphics job: the card is never asked
        self.assertEqual(heat["words"], "Heat: 71 C, CPU at full speed")
        self.board(holds=[self.hold(4, gpu=True)])
        code, out = self.cli("report", env={"STUDIO_LOCK_FAKE_HEAT": HOT, "STUDIO_LOCK_FAKE_GPU": "unified"})
        heat = json.loads(out)["live"]["heat"]
        self.assertEqual((heat["gpu_c"], heat["fan_rpm"]), (60.0, 1800))
        self.assertEqual(heat["words"], "Heat: 71 C, CPU at full speed, graphics 60 C, fan 1800 RPM")

    def test_no_dashes_in_the_new_words(self):
        for text in list(sl.HEAT_MISSING.values()) + [sl.HEAT_FIXED_WORDS, sl.heat_words({"src": []}),
                                                      sl.heat_words(None), sl.heat_words({"slow": True})]:
            self.assertNotIn("\u2014", text)
            self.assertNotIn("\u2013", text)


if __name__ == "__main__":
    unittest.main()
