"""Studio Lock 4: the bench after its independent review (Dec 17, 2026) and the never-slower change: every board it
must watch, breaking the glass mid-run, the freeze stop inside the service's normal band, the real mock and the two
arms' priorities, the card's honesty, presence arms, the memory scenario, the share file, one bench at a time.
Run: python -m unittest discover tests. Tiny workloads and fake readings only: no real load."""
import contextlib
import io
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_bench import BenchBase, ROOMY, SLEEPER, readers, tiny  # noqa: E402
from test_v4_m3 import sl  # noqa: E402


class WatchedBoards(BenchBase):
    def test_the_service_board_is_watched_and_a_real_job_there_refuses(self):
        other = os.path.join(self.home, "kit", "studio_board.json")
        os.makedirs(os.path.dirname(other))
        sl.write_json(os.path.join(self.home, "service-env.json"), {"env": {"STUDIO_LOCK_BOARD": other}})
        src = sl.bench_sources()
        self.assertIn(os.path.abspath(other), src["boards"])
        self.assertIn(os.path.abspath(self.real_board), src["boards"])
        self.assertIn(os.path.join(os.path.dirname(os.path.abspath(other)), "lockdown.json"), src["lockdowns"])
        sl.write_json(other, {"version": 3, "holds": [], "queue": [
            {"owner": "kit-app", "job": "export", "since": sl.iso(), "seen": sl.iso()}], "down": {}})
        with mock.patch.object(sl.subprocess, "Popen", side_effect=AssertionError("nothing may start")):
            code, res, said = self.main(tiny(), readers=dict(readers(), real=None, glass=None))
        self.assertEqual(code, sl.BUSY, said)
        self.assertIn("kit-app", said)
        with open(other, "w") as f:
            f.write("{broken")
        code, res, said = self.main(tiny(), readers=dict(readers(), real=None, glass=None))
        self.assertEqual(code, 1)
        self.assertIn("can't be read", said)                            # never run blind on any board
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sl.bench_main(dry_run=True, cores=2, memory_gb=64)
        self.assertIn("watches: board %s" % os.path.abspath(other), out.getvalue())

    def test_the_legacy_sheet_of_the_service_config_is_watched_too(self):
        cfg = os.path.join(self.home, "kit-config.json")
        sheet = os.path.join(self.home, "studio_lock.json")
        sl.write_json(cfg, {"legacy_pc_sheet": sheet})
        sl.write_json(os.path.join(self.home, "service-env.json"), {"env": {"STUDIO_LOCK_CONFIG": cfg}})
        sl.write_json(sheet, {"app": "Kit app", "job": "export", "pid": os.getpid(), "started": sl.iso(),
                              "expected_minutes": 30})
        src = sl.bench_sources()
        self.assertIn(os.path.abspath(sheet), src["sheets"])
        self.assertEqual(sl.bench_real_all(src)[0][2], "the whole computer")


class BreakTheGlass(BenchBase):
    def test_breaking_the_glass_mid_run_stops_every_mock_and_the_bench(self):
        flip = {}

        def glass():
            return "lockdown.json" if time.monotonic() - flip.setdefault("t", time.monotonic()) > 1.0 else None
        code, res, said = self.main(tiny(3), readers=dict(readers(), glass=glass), mock_argv=lambda j, s: SLEEPER)
        self.assertEqual(code, 1, said)
        self.assertEqual(res["stopped"], "the person broke the glass")
        self.assertIn("broke the glass", said)
        self.assertEqual(len(res["runs"]), 1)
        self.assertEqual({j["outcome"] for j in res["runs"][0]["jobs"]}, {"stopped by the bench"})

    def test_a_broken_glass_before_the_start_refuses(self):
        with mock.patch.object(sl.subprocess, "Popen", side_effect=AssertionError("nothing may start")):
            code, res, said = self.main(tiny(), readers=dict(readers(), glass=lambda: "lockdown.json"))
        self.assertEqual(code, 1)
        self.assertIn("broke the glass", said)


class FreezeBand(BenchBase):
    def test_the_stop_stays_inside_the_services_normal_band(self):
        self.assertEqual(sl.bench_floor(64.0), 7.9)                     # tight (6.4) + 1.5
        self.assertEqual(sl.bench_floor(128.0), 15.36)                  # 12%
        self.assertEqual(sl.bench_floor(16.0), 4.0)                     # 4 GB
        for total in (8.0, 16.0, 32.0, 64.0, 128.0):
            tight = max(1.0, 0.10 * total)
            self.assertGreaterEqual(sl.bench_floor(total), tight + 1.5)
        self.assertIn("swap grew", sl.bench_freeze_check(dict(ROOMY, swap_gb_per_min=0.25))["why"])
        self.assertIsNone(sl.bench_freeze_check(dict(ROOMY, swap_gb_per_min=0.1)))
        self.assertIn("waited on memory", sl.bench_freeze_check(dict(ROOMY, psi_some=12.0))["why"])
        self.assertIsNone(sl.bench_freeze_check(dict(ROOMY, psi_some=4.0)))

    def test_swap_growth_over_a_minute_stops_a_run(self):
        reads = {"n": 0}

        def memory():
            reads["n"] += 1
            return dict(ROOMY, swap_used_gb=1.0 + 0.01 * reads["n"])   # about 2.4 GB a minute at 4 reads a second
        b = self.bench(tiny(1), memory=memory, mock_argv=lambda job, spec: SLEEPER)
        b.t["guard"] = 0.25
        with mock.patch.object(sl, "BENCH_FREEZE", dict(sl.BENCH_FREEZE)):
            r = b.run("without", 1)
        self.assertIsNotNone(r["froze"], r)
        self.assertIn("swap grew", r["froze"]["why"])
        self.assertEqual(b.alive(), [])


class RealMockAndArms(BenchBase):
    def test_a_real_mock_with_a_long_workload_ends_within_two_seconds_of_its_pipe_closing(self):
        spec = {"units": 10 ** 9, "mem_mb": 1, "memory": "start"}
        p = subprocess.Popen([sys.executable, "-I", "-c", sl.BENCH_MOCK, json.dumps(spec)], stdin=subprocess.PIPE,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            time.sleep(0.5)
            self.assertIsNone(p.poll())                                 # it is working
            t0 = time.monotonic()
            p.stdin.close()                                             # the bench went away
            p.wait(5)
            self.assertLess(time.monotonic() - t0, 2.5)
            self.assertEqual(p.returncode, 3)
        finally:
            if p.poll() is None:
                p.kill()
                p.wait()

    def test_without_uses_every_core_at_normal_priority_and_with_starts_below_normal(self):
        seen = []
        real_spawn = sl.Bench.spawn

        def spy(self_, argv, low=False, probe=False):
            p = real_spawn(self_, argv, low=low, probe=probe)
            if not probe:
                prio = os.getpriority(os.PRIO_PROCESS, p.pid) if hasattr(os, "getpriority") else None
                seen.append((self_._arm, low, prio))
            return p
        job = dict(tiny(1)[0], id="build-1", kind="build", workers="processes", units=4, mem_mb=2)
        with mock.patch.object(sl.Bench, "spawn", spy):
            b = self.bench([job], mock_argv=lambda j, s: SLEEPER[:2] + ["import time; time.sleep(0.3)"])
            for arm in ("without", "with"):
                b._arm = arm
                book = sl.BenchBooking(cores=2, memory_gb=64) if arm == "with" else None
                try:
                    r = b.run(arm, 1, book)
                finally:
                    if book:
                        book.close()
                self.assertEqual(r["jobs"][0]["workers"], 2)             # every core (2) in both arms here
        without = [x for x in seen if x[0] == "without"]
        with_ = [x for x in seen if x[0] == "with"]
        self.assertEqual(len(without), 2)                               # self.cores workers: one per core
        self.assertTrue(all(not low for _, low, _ in without))
        self.assertTrue(with_ and all(low for _, low, _ in with_))
        if hasattr(os, "getpriority"):
            base = os.getpriority(os.PRIO_PROCESS, 0)
            self.assertTrue(all(p == base for _, _, p in without), seen)
            self.assertTrue(all(p == min(19, base + sl.JOB_NICE) for _, _, p in with_), seen)


class PresenceArms(BenchBase):
    def test_both_presence_cases_run_by_default_in_mirrored_order(self):
        self.assertEqual(sl.bench_order(sl.bench_arms(), 2), [
            (1, "without"), (1, "with"), (1, "with_present"), (2, "with_present"), (2, "with"), (2, "without")])
        self.assertEqual(sl.bench_arms("present"), ["without", "with_present"])
        code, res, said = self.main(tiny(1), rounds=1)
        self.assertEqual(code, 0, said)
        self.assertEqual([(r["arm"], r["presence"]) for r in res["runs"]],
                         [("without", None), ("with", "away"), ("with_present", "present")])
        card = sl.bench_card(res)
        for text in ("With Studio Lock (you away)", "With Studio Lock (you at the desk)", "mirrored order"):
            self.assertIn(text, card)

    def test_the_with_arms_see_the_person_as_simulated(self):
        got = {}

        def argv(job, spec):
            if sl._BENCH.get("presence"):               # the with arms (without has no Studio Lock at all)
                got[sl._BENCH["presence"]] = sl.presence({"holds": []})["state"]
            return [sys.executable, "-c", "pass"]
        code, res, _ = self.main(tiny(1), rounds=1, mock_argv=argv)
        self.assertEqual(got, {"away": "away", "active": "active"})
        self.assertNotIn("presence", sl._BENCH)


class CardHonesty(BenchBase):
    def result(self, totals, froze=(), arms=("without", "with"), python="3.13.1", os_name="Windows 11"):
        runs = []
        for arm in arms:
            for i, t in enumerate(totals[arm], 1):
                fz = arm in froze
                runs.append({"arm": arm, "round": i, "total_s": None if fz else t, "finished": not fz,
                             "invalid": None, "froze": {"why": "x"} if fz else None, "timed_out": None,
                             "failures": 0, "cpu_avg_pct": 90.0, "disturbed": i == 1 and arm == "with",
                             "probe": {"p50_ms": 1, "p95_ms": 40 if arm == "without" else 5, "max_ms": 90,
                                       "ticks": 10},
                             "memory": {"peak_used_gb": 30.0},
                             "heat": {"samples": 3, "zone_c_max": 98.1, "chip_c_max": 70.0 + i,
                                      "throttled_share": 0.0, "throttle_pct_max": 0.0, "gpu_c_max": 70.0 + i,
                                      "fan_rpm_max": None},
                             "heat_rise_c": 10.0 + i, "jobs": [{"id": "short-1", "wait_s": 0.0}]})
        return {"schema": 1, "tool": "studio_lock bench", "studio_lock_version": sl.__version__,
                "date": "2026-12-17T15:30:00", "quick": False, "rounds": len(totals["without"]), "stopped": None,
                "heat_source": "chip", "rest": {"chip_c": 60.0, "zone_c": 98.0},
                "cool_downs": [{"reached": False, "seconds": 300}], "method": {"cool_down": {"max_s": 300}},
                "machine": {"os": os_name, "os_version": "10.0.26100", "processor": "AMD Ryzen AI Max+ 395",
                            "cores": 32, "memory_gb": 127.6, "graphics": ["AMD Radeon(TM) 8060S Graphics"],
                            "python": python},
                "workload": {"seed": 7, "jobs": sl.bench_workload(7, 16, 64)}, "runs": runs,
                "summary": sl.bench_summary(runs)}

    def test_the_card_states_the_rules_python_logical_processors_and_what_was_cut_short(self):
        res = self.result({"without": [80, 82, 81], "with": [60, 62, 61]})
        card = sl.bench_card(res)
        for text in ("Python 3.13.1", "32 logical processors", "Measured: the same work",
                     "Without: every job starts on arrival using every core at normal priority",
                     "With: Studio Lock&#x27;s real default rules", "no cores kept aside",
                     "graphics load, disk and network not simulated", "default settings, not yours", "one computer",
                     "Responsiveness stand-in (timer lateness)", "1 cool-down didn",
                     "get back to the resting level within 300 seconds", "keyboard or mouse input",
                     "the chip (its graphics die) above resting", "chip 60 \u00b0C",
                     "Heat rise uses the chip temperature"):
            self.assertIn(text, card)
        self.assertNotIn(" cores \u00b7", card)

    def test_each_studio_lock_arm_gets_its_own_verdict_and_a_shared_one_is_said_once(self):
        res = self.result({"without": [80, 82, 81], "with": [60, 62, 61], "with_present": [79, 81, 83]},
                          arms=("without", "with", "with_present"))
        total = sl.bench_card(res).split("Time to finish")[1].split("Responsiveness")[0]
        self.assertIn("you away: 25% less time with Studio Lock", total)
        self.assertIn("at the desk: too close to call", total)
        fails = sl.bench_card(res).split("Failed jobs")[1].split("Freeze stops")[0]
        self.assertNotIn("you away", fails)                             # "the same" for both: said once
        self.assertEqual(fails.count("the same"), 1)

    def test_a_coarse_windows_timer_gets_no_verdict(self):
        card = sl.bench_card(self.result({"without": [80, 82, 81], "with": [60, 62, 61]}, python="3.10.11"))
        self.assertIn(sl.BENCH_COARSE_TIMER, card)
        lag = card.split("Responsiveness stand-in")[1].split("Average wait")[0]
        self.assertNotIn("lower with Studio Lock", lag)
        self.assertFalse(sl.bench_coarse_timer({"machine": {"os": "Linux", "python": "3.8.1"}}))

    def test_freeze_stops_in_every_without_round_say_so_and_verdicts_use_finished_runs_only(self):
        res = self.result({"without": [80, 82, 81], "with": [60, 62, 61]}, froze=("without",))
        s = res["summary"]
        self.assertEqual(s["without"]["finished"], 0)
        self.assertIsNone(s["without"]["total_s"])                      # nothing cut short is counted
        self.assertEqual(s["verdicts"]["total_s"]["text"], "without Studio Lock did not finish (3 freeze stops)")
        self.assertEqual(s["verdicts"]["freeze_stops"]["better"], "with")
        self.assertIn("without Studio Lock did not finish (3 freeze stops)", sl.bench_card(res))
        runs = res["runs"][:1] + res["runs"][3:]                        # unequal run counts: compared as rates
        s = sl.bench_summary(runs)
        self.assertEqual((s["without"]["freeze_rate"], s["with"]["freeze_rate"]), (1.0, 0.0))

    def test_heat_off_in_the_config_is_never_read(self):
        sl.write_json(os.path.join(self.home, "config.json"), {"heat": False})
        heat = mock.Mock(return_value={"zone_c": 50.0, "src": ["thermal_zone"]})
        code, res, _ = self.main(tiny(1), rounds=1, readers=dict(readers(), heat=heat))
        self.assertEqual(heat.call_count, 0)
        self.assertTrue(res["heat_off"])
        self.assertIn("Heat is off in this computer", sl.bench_card(res))

    def test_heat_going_slow_and_a_disturbed_run_are_flagged(self):
        code, res, _ = self.main(tiny(1), rounds=1, readers=dict(readers(), heat=lambda: {"src": [], "slow": True},
                                                                 idle=lambda: 0.0))
        self.assertTrue(res["heat_slow"])
        self.assertTrue(all(r["disturbed"] for r in res["runs"]))
        card = sl.bench_card(res)
        self.assertIn("Heat readings stopped partway", card)
        self.assertIn("keyboard or mouse input", card)


class MemoryScenario(BenchBase):
    def test_the_heavy_job_is_sized_from_the_free_memory_and_labeled(self):
        jobs = sl.bench_workload(7, 16, 64, quick=True, scenario="memory", avail_gb=40.0)
        std = {j["id"]: j for j in sl.bench_workload(7, 16, 64, quick=True)}
        by = {j["id"]: j for j in jobs}
        self.assertTrue(by["ai-1"]["heavy"])
        self.assertEqual(by["ai-1"]["mem_mb"], int(0.7 * (40.0 - 7.9) * 1024))
        self.assertEqual(by["test-1"]["mem_mb"], int(0.05 * 64 * 1024))   # full shares, even with --quick
        self.assertEqual([j["id"] for j in jobs], list(std))              # the same jobs, order and arrivals
        self.assertEqual([j["at"] for j in jobs], [j["at"] for j in std.values()])
        with self.assertRaises(ValueError):
            sl.bench_workload(7, 16, 64, scenario="memory", avail_gb=8.5)
        self.assertEqual(sl.bench_workload(7, 16, 64), sl.bench_workload(7, 16, 64, scenario="standard"))


class ShareAndRuns(BenchBase):
    def test_no_host_in_results_no_time_zone_in_the_share_and_short_names_scrubbed_in_text_only(self):
        code, res, _ = self.main(tiny(1), rounds=1)
        self.assertNotIn("host", res["machine"])
        res["stopped"] = "stopped near ab's desk"
        res["runs"][0]["round_note_number"] = 7
        with mock.patch.object(sl.socket, "gethostname", return_value="ab"):
            share = sl.bench_share(res)
        self.assertEqual(share["stopped"], "stopped near <hidden>'s desk")
        self.assertNotRegex(share["runs"][0]["started"], r"[+-]\d\d:?\d\d$")
        self.assertEqual(share["runs"][0]["round_note_number"], 7)
        self.assertEqual(share["workload"]["seed"], 7)

    def test_one_bench_at_a_time_and_old_temp_folders_are_swept(self):
        sl.write_json(os.path.join(self.home, "bench.json"), {"pid": os.getpid(), "start": sl.pid_start(os.getpid()),
                                                              "host": socket.gethostname()})
        with mock.patch.object(sl.subprocess, "Popen", side_effect=AssertionError("nothing may start")):
            code, res, said = self.main(tiny())
        self.assertEqual(code, 1)
        self.assertIn("another bench is running", said)
        os.remove(os.path.join(self.home, "bench.json"))
        import tempfile
        old = tempfile.mkdtemp(prefix=sl.BENCH_TMP_PREFIX)
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        fresh = tempfile.mkdtemp(prefix=sl.BENCH_TMP_PREFIX)
        self.addCleanup(lambda: [__import__("shutil").rmtree(x, True) for x in (old, fresh)])
        sl.bench_sweep()
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(fresh))

    def test_a_wait_does_a_cool_down_before_the_redo_and_arrivals_are_the_schedule(self):
        n = {"calls": 0}

        def real():
            n["calls"] += 1
            return [("running", "claude@app", "real build", sl.iso())] if 3 <= n["calls"] <= 6 else []

        def argv(job, spec):
            return SLEEPER if n["calls"] < 7 else [sys.executable, "-c", "pass"]
        code, res, said = self.main(tiny(1, at=0.2), rounds=1, readers=readers(real=real), mock_argv=argv,
                                    on_real="wait", presence="away")
        self.assertEqual(code, 0, said)
        self.assertGreaterEqual(len(res["cool_downs"]), 2)              # one after the redo's wait, one between
        bad = next(r for r in res["runs"] if r["invalid"])
        self.assertIsNotNone(bad.get("stop_seconds_from_ask"))
        for r in res["runs"]:
            if r["finished"]:
                self.assertEqual(r["jobs"][0]["arrived_s"], 0.2)        # its scheduled arrival


if __name__ == "__main__":
    unittest.main()
