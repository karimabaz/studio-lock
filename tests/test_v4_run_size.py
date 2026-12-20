"""Studio Lock 4: run size (Dec 18, 2026). Which sizes of test or build run pass most often on this machine, per
project and tool, from the history's released rows; the size the agent chose (--scope, --tests, --timeout); how a run
ended without reading its output; the machine while it ran and at its start; time effects; and the
`insights --run-size` flag. All of it is watch-only: nothing here may change admission, order, width or anything a
job experiences. Run: python -m unittest discover tests."""
import ast
import contextlib
import datetime
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

END = datetime.datetime(2026, 12, 18, 18).astimezone()
T0 = datetime.datetime(2026, 12, 17, 8).astimezone().timestamp()


def iso(t):
    return datetime.datetime.fromtimestamp(t).astimezone().isoformat()


def run(t, minutes, ok=True, peak=2.0, cmd="app: npx vitest run", commit="abc1234def", project="app", **more):
    r = {"kind": "released", "time": iso(t), "owner": "a@app", "project": project, "hold": more.pop("hold", "h%d" % t),
         "outcome": "ok" if ok else "failed", "exit_code": 0 if ok else 1, "wall_seconds": minutes * 60,
         "peak_mem_gb": peak, "cmd_key": cmd, "commit": commit}
    r.update(more)
    return r


def compute(rows, hours=(), floor=None, now_dt=END, run_rows=None):
    return sl.insights_compute(rows, list(hours), 3, now_dt, run_rows=run_rows, mem_floor_gb=floor)


def hour(t, **more):
    h = {"schema": 1, "hour": sl._hour_key(t), "samples": 60, "cores": 16, "mem_total_gb": 64.0, "seconds": 3600,
         "busy_core_s": 0, "inside_core_s": 0, "outside_core_s": 0, "outside_heavy_core_s": 0, "claim_s": 0,
         "runtime_core_s": {}}
    h.update(more)
    return h


class ToolFamily(unittest.TestCase):
    def test_the_tool_comes_from_the_fingerprints_words(self):
        for key, tool in (("app: npm run test", "npm scripts"), ("app: pnpm vitest run", "vitest"),
                          ("app: python# -m pytest tests", "pytest"), ("app: gradlew connectedAndroidTest", "gradle"),
                          ("app: ./gradlew.bat test", "gradle"), ("app: npx playwright test", "playwright"),
                          ("app: CI=# npm test", "npm scripts"), ("app: timeout #m cargo test", "cargo"),
                          ("app: uv run pytest -q", "pytest"), ("app: yarn jest", "jest"),
                          ("app: xcodebuild test", "xcodebuild"), ("app: tsc -p .", "tsc"), ("app: node x", "other"),
                          (None, "other"), ("", "other")):
            self.assertEqual(sl.run_tool_family(key), tool, key)

    def test_every_tool_the_route_hook_knows_has_a_family(self):
        # One source: the route section's test and build tools are the run size insight's tool families too.
        for t in sl.TEST_TOOLS | sl.BUILD_TOOLS:
            self.assertNotEqual(sl.run_tool_family("app: %s test" % t), "other", t)
        for w in sl.ROUTE_SKIP + sl.ROUTE_WRAPPERS:
            self.assertEqual(sl.run_tool_family("app: %s pytest -q" % w), "pytest", w)
        self.assertEqual(sl.run_tool_family("app: mvn test"), "maven")


class Bands(unittest.TestCase):
    def test_runs_fall_in_length_and_memory_bands(self):
        rows = [run(T0 + i * 7200, m, peak=p) for i, (m, p) in enumerate(
            ((0.5, 0.5), (1.0, 1.0), (4.9, 3.9), (10, 4.0), (20, 7.9), (39, 8.0), (40, 12), (90, None)))]
        rs = compute(rows)["run_size"]
        self.assertEqual({k: v["runs"] for k, v in rs["by_length"].items()},
                         {"under_1_min": 1, "1_to_5_min": 2, "5_to_20_min": 1, "20_to_40_min": 2, "40_min_plus": 2})
        self.assertEqual({k: v["runs"] for k, v in rs["by_memory"].items()},
                         {"under_1_gb": 1, "1_to_4_gb": 2, "4_to_8_gb": 2, "8_gb_plus": 2})
        self.assertEqual((rs["runs"], rs["runs_without_memory"]), (8, 1))
        self.assertNotIn("by_scope", rs)                # only when an agent gave one
        g = rs["groups"][0]
        self.assertEqual((g["project"], g["tool"], g["runs"]), ("app", "vitest", 8))
        b = rs["by_length"]["40_min_plus"]
        self.assertEqual((b["machine_hours"], b["passing_runs_per_machine_hour"], b["pass_rate"]), (2.17, 0.9, 1.0))

    def test_a_run_the_person_stopped_by_breaking_the_glass_is_left_out(self):
        rows = [run(T0, 3), run(T0 + 600, 3, ok=False, why="break_glass")]
        self.assertEqual(compute(rows)["run_size"]["runs"], 1)

    def test_timeouts_and_signals(self):
        rows = [run(T0, 3, ok=False, exit_code=124), dict(run(T0 + 600, 3), outcome="stopped"),
                run(T0 + 1200, 3, ok=False, size_form={"timeout_minutes": 3.1}),
                run(T0 + 1800, 3, ok=False, ended_by="signal", end_signal=9), run(T0 + 2400, 3, ok=False)]
        b = compute(rows)["run_size"]["by_length"]["1_to_5_min"]
        self.assertEqual((b["timeouts"], b["signals"], b["runs"]), (3, 1, 5))


class Flaky(unittest.TestCase):
    def test_failed_then_passed_needs_the_same_command_and_commit(self):
        rows = [run(T0, 3, ok=False), run(T0 + 600, 3),                         # flaky: same key, same commit
                run(T0 + 1200, 3, ok=False, commit="fff0000aaa"), run(T0 + 1800, 3, commit="eee0000aaa"),  # fixed
                run(T0 + 2400, 3, ok=False, cmd="app: npx vitest run --all"),   # stayed failed
                run(T0 + 3000, 3, ok=False, commit=None),                        # can't tell
                run(T0 + 3600, 3), run(T0 + 4200, 3, ok=False)]                  # a pass BEFORE doesn't count
        b = compute(rows)["run_size"]["by_length"]["1_to_5_min"]
        self.assertEqual(b["runs"], 8)
        self.assertEqual(b["failed_then_passed_rate"], round(1 / 8, 3))
        self.assertEqual(b["stayed_failed_rate"], round(3 / 8, 3))
        self.assertEqual(b["failed_no_commit"], 1)


class Signs(unittest.TestCase):
    def test_failures_coinciding_with_what_studio_lock_saw(self):
        t1, t2 = T0, T0 + 6 * 3600
        hours = [hour(t1, pressure={"normal": 50, "warning": 3}),
                 hour(t2, commit_used_gb=[10, 20, 30, 58], commit_limit_gb=[64, 64, 64, 64]),
                 hour(T0 + 12 * 3600, outside_heavy_core_s=7200)]
        rows = [run(t1 + 900, 10, ok=False),                                     # pressure in its hour
                run(t2 + 900, 10, ok=False),                                     # commit limit 90% full
                run(T0 + 2 * 3600, 10, ok=False, hold="hp"),                      # paused by the guard
                {"kind": "guard_pause", "time": iso(T0 + 2 * 3600 - 300), "hold": "hp", "owner": "a@app"},
                run(T0 + 3 * 3600, 10, ok=False, paging_per_s=850.0),
                run(T0 + 4 * 3600, 10, ok=False, pressure_level_max=2),
                run(T0 + 5 * 3600, 10, ok=False, mem_free_min_gb=1.0),           # under the floor
                run(T0 + 12 * 3600 + 900, 10, ok=False),                         # heavy outside load
                run(T0 + 14 * 3600, 10, ok=False, timing="disturbed"),
                run(T0 + 20 * 3600, 10, ok=False)]                                # nothing seen
        for i in range(3):
            rows.append(run(T0 + 30 * 3600 + i * 3600, 10, width=8))
        rows.append(run(T0 + 40 * 3600, 10, ok=False, width=4))                   # narrower than its usual 8
        rs = compute(rows, hours, floor=4.0)["run_size"]
        b = rs["by_length"]["5_to_20_min"]
        self.assertEqual(b["failures"], 10)
        self.assertEqual(b["failures_with_sign"], 9)
        self.assertEqual(b["failure_sign_share"], 0.9)
        self.assertEqual(b["failure_signs"], {"memory_pressure": 3, "commit_limit": 1, "paging": 1,
                                              "guard_pause": 1, "narrower": 1, "outside_load": 1, "disturbed": 1})

    def test_passing_runs_never_carry_a_sign(self):
        hours = [hour(T0, pressure={"critical": 9})]
        b = compute([run(T0 + 600, 3)], hours)["run_size"]["by_length"]["1_to_5_min"]
        self.assertEqual((b["failures"], b["failures_with_sign"], b["failure_sign_share"]), (0, 0, None))


class SweetSpot(unittest.TestCase):
    def rows(self, short, long_, t0=T0, every=300, short_ok=lambda i: True, long_ok=lambda i: i % 3 != 0,
             short_tests=None, long_tests=None):
        out, t = [], t0
        for i in range(short):
            sf = {"tests": short_tests} if short_tests else None
            out.append(run(t, 2, ok=short_ok(i), peak=2, commit="s%06d" % i, **({"size_form": sf} if sf else {})))
            t += every
        for i in range(long_):
            sf = {"tests": long_tests} if long_tests else None
            out.append(run(t, 30, ok=long_ok(i), peak=9, commit="l%06d" % i, **({"size_form": sf} if sf else {})))
            t += every
        return out

    def test_the_band_that_wastes_the_least_machine_time_wins(self):
        rs = compute(self.rows(20, 20))["run_size"]
        s = rs["groups"][0]["sweet_spot"]["length"]
        self.assertEqual((s["band"], s["ranked_by"], s["runs"], s["pass_rate"], s["passing_time_share"],
                          s["passing_runs_per_machine_hour"]), ("1_to_5_min", "passing_time_share", 20, 1.0, 1.0, 30.0))
        self.assertIn("1 to 5 min: 100% of its machine time ended in a pass, 100% passed (20 of 20 runs; 30.0 "
                      "passing runs per machine hour)", s["text"])
        self.assertIn("next, 20 to 40 min", s["text"])
        self.assertIn("not a rule", s["text"])
        self.assertNotIn("before", s)
        self.assertEqual(rs["groups"][0]["sweet_spot"]["memory"]["band"], "1_to_4_gb")

    def test_many_quick_passes_dont_beat_a_bigger_size_that_wastes_less(self):
        rows = self.rows(20, 20, short_ok=lambda i: i % 2 == 0, long_ok=lambda i: i != 0)
        s = compute(rows)["run_size"]["groups"][0]["sweet_spot"]["length"]
        b = compute(rows)["run_size"]["by_length"]
        self.assertGreater(b["1_to_5_min"]["passing_runs_per_machine_hour"],
                           b["20_to_40_min"]["passing_runs_per_machine_hour"])   # the old ranking's pick...
        self.assertEqual(s["band"], "20_to_40_min")                               # ...isn't the sweet spot
        self.assertEqual(s["passing_time_share"], 0.95)

    def test_with_test_counts_it_ranks_tests_in_passing_runs_per_machine_hour(self):
        rows = self.rows(20, 20, long_ok=lambda i: i % 2 == 0, short_tests=5, long_tests=400)
        rs = compute(rows)["run_size"]
        s = rs["groups"][0]["sweet_spot"]["length"]
        self.assertEqual((s["band"], s["ranked_by"]), ("20_to_40_min", "tests_passed_per_machine_hour"))
        self.assertEqual(s["tests_passed_per_machine_hour"], 400.0)               # 10 passes x 400 tests / 10 hours
        self.assertEqual(rs["by_length"]["1_to_5_min"]["tests_passed_per_machine_hour"], 150.0)
        self.assertIn("400 tests in passing runs per machine hour", s["text"])
        few = self.rows(20, 20, long_ok=lambda i: i % 2 == 0, long_tests=400)     # one band without counts
        self.assertEqual(compute(few)["run_size"]["groups"][0]["sweet_spot"]["length"]["ranked_by"],
                         "passing_time_share")

    def test_a_tiny_looping_band_cant_win(self):
        rows, t = [], T0
        for i in range(40):                             # one commit, run every 30 s: a loop
            rows.append(run(t, 0.5, commit="loop000000"))
            t += 60
        for i in range(20):
            rows.append(run(t, 10, ok=i % 5 != 0, commit="m%06d" % i))
            t += 900
        for i in range(20):
            rows.append(run(t, 30, ok=i % 3 != 0, commit="l%06d" % i))
            t += 2000
        rs = compute(rows)["run_size"]
        self.assertEqual(rs["by_length"]["under_1_min"]["loop_runs"], 40)
        s = rs["groups"][0]["sweet_spot"]["length"]
        self.assertEqual((s["band"], s["loop_runs_left_out"]), ("5_to_20_min", 40))
        self.assertIn("40 runs that were part of a loop (5 or more runs on one commit, 5 min apart or less) were "
                      "left out", s["text"])

    def test_not_enough_runs_yet(self):
        for short, long_ in ((19, 40), (40, 19), (60, 0)):
            s = compute(self.rows(short, long_))["run_size"]["groups"][0]["sweet_spot"]["length"]
            self.assertIsNone(s["band"])
            self.assertTrue(s["text"].startswith("not enough runs yet"), s["text"])

    def test_the_sweet_spot_is_the_recent_windows_and_shows_an_older_one_that_moved(self):
        old_t = END.timestamp() - 20 * 86400
        older = []
        for i in range(20):
            older.append(run(old_t + i * 300, 2, ok=False, peak=2, commit="os%05d" % i))   # back then, short runs
            older.append(run(old_t + 7000 + i * 300, 30, peak=9, commit="ol%05d" % i))     # kept failing
        recent = self.rows(20, 20)
        rs = compute(recent, run_rows=older + recent)["run_size"]
        s = rs["groups"][0]["sweet_spot"]["length"]
        self.assertEqual((s["band"], s["before"]["band"]), ("1_to_5_min", "20_to_40_min"))
        self.assertIn("Before the last 14 days it was 20 to 40 min", s["text"])


class Recommendations(unittest.TestCase):
    def test_only_what_studio_lock_controls_and_sized_in_minutes(self):
        rows = [run(T0 + i * 3600, 30, ok=False, peak=10, pressure_level_max=1) for i in range(4)]
        rows += [run(T0 + 5 * 3600 + i * 600, 2, ok=False, peak=2) for i in range(10)]   # small runs fail too
        d = compute(rows)
        recs = [x for x in d["internal_recommendations"] if x["id"].startswith("run_size_")]
        self.assertEqual([x["id"] for x in recs], ["run_size_failures_under_memory_pressure"])
        self.assertEqual(recs[0]["minutes"], 120.0)
        self.assertIn("in the 8+ GB band, 4 of 4 failures", recs[0]["measure"])
        self.assertIn("hold runs of this size until more memory is free", recs[0]["change"])
        self.assertEqual([x["rank"] for x in d["internal_recommendations"]], list(range(1, len(d["internal_recommendations"]) + 1)))

    def test_size_alone_is_never_a_recommendation(self):
        rows = [run(T0 + i * 3600, 50, ok=False, peak=12) for i in range(10)]   # big runs fail, no sign seen
        self.assertEqual([x for x in compute(rows)["internal_recommendations"] if x["id"].startswith("run_size_")], [])

    def test_too_few_failures_with_the_sign_make_no_recommendation(self):
        rows = [run(T0 + i * 3600, 30, ok=False, peak=10, pressure_level_max=1) for i in range(2)]
        self.assertEqual([x for x in compute(rows)["internal_recommendations"] if x["id"].startswith("run_size_")], [])


class TimeEffects(unittest.TestCase):
    def test_first_runs_reruns_gaps_loops_and_trends(self):
        rows, t = [], T0
        for i in range(6):                              # one commit run six times, two minutes apart
            m = 1.5 + i * 0.5
            t += (2 + m) * 60
            rows.append(run(t, m, ok=i > 0))
        rows.append(run(t + 3600, 3, commit="bbb2222aaa"))
        rs = compute(rows)["run_size"]
        b = rs["by_length"]["1_to_5_min"]
        self.assertEqual((b["first_runs"], b["first_pass_rate"], b["rerun_pass_rate"]), (2, 0.5, 1.0))
        self.assertEqual(b["median_gap_minutes"], 2.0)
        lp = rs["loops"]["app"]
        self.assertEqual((lp["commits"], lp["runs_per_commit_max"], lp["loop_commits"], lp["gap_minutes_median"]),
                         (2, 6, 1, 2.0))
        tr = rs["trends"][0]
        self.assertEqual((tr["project"], tr["cmd_key"], tr["runs"]), ("app", "app: npx vitest run", 6))
        self.assertGreater(tr["change_pct"], 0)          # the passing runs got longer: the suite is growing

    def test_no_trend_with_few_runs(self):
        rows = [run(T0 + i * 600, 3) for i in range(5)]
        self.assertEqual(compute(rows)["run_size"]["trends"], [])


class Context(unittest.TestCase):
    def test_busy_and_quiet_starts_split_each_band(self):
        rows = [run(T0 + i * 600, 30, ok=i % 2 == 0, peak=9, start_busy_pct=80) for i in range(6)]
        rows += [run(T0 + 5 * 3600 + i * 600, 30, peak=9, start_busy_pct=10, start_free_gb=40) for i in range(5)]
        rows += [run(T0 + 9 * 3600, 30, peak=9, start_busy_pct=10, start_free_gb=5)]   # free under twice the floor
        rs = compute(rows, floor=4.0)["run_size"]
        b = rs["by_memory"]["8_gb_plus"]
        self.assertEqual((b["by_start"]["busy"]["runs"], b["by_start"]["quiet"]["runs"]), (7, 5))
        self.assertEqual(b["by_start"]["quiet"]["pass_rate"], 1.0)
        c = [x for x in rs["context"] if x["dim"] == "memory"][0]
        self.assertEqual((c["band"], c["busy_runs"], c["quiet_runs"], c["quiet_fail_rate"]), ("8_gb_plus", 7, 5, 0.0))
        self.assertIn("busy at their start", c["text"])

    def test_older_rows_use_the_rollups_hour_of_their_start(self):
        hours = [hour(T0, cpu_busy_pct=[50, 70, 90, 99], mem_avail_gb=[10, 20, 30, 40])]
        b = compute([run(T0 + 1200, 3)], hours)["run_size"]["by_length"]["1_to_5_min"]
        self.assertEqual(list(b["by_start"]), ["busy"])


class SizeTheAgentChose(unittest.TestCase):
    def test_scope_and_test_count_bands(self):
        rows = [run(T0, 3, size_form={"scope": "file", "tests": 1}),
                run(T0 + 600, 3, size_form={"scope": "suite", "tests": 400}),
                run(T0 + 1200, 3, size_form={"scope": "nonsense", "tests": "x"})]
        rs = compute(rows)["run_size"]
        self.assertEqual(list(rs["by_scope"]), ["file", "suite"])
        self.assertEqual(list(rs["by_tests"]), ["1_test", "101_to_1000_tests"])
        self.assertEqual(list(rs["groups"][0]["by_scope"]), ["file", "suite"])

    def test_the_fields_are_read_but_never_reach_the_line_or_a_booking(self):
        a = mock.Mock(mem=None, gpu_mem=None, minutes=None, flex=None, estimate=None, blocking=None,
                      pausable_said=None, model_file=None, ready_by=None, report_agent=None, report_model=None,
                      report_effort=None, scope="module", tests=12, timeout=7.5)
        d, _ = sl.intake_from(a)
        self.assertEqual((d["scope"], d["tests"], d["timeout_minutes"]), ("module", 12, 7.5))
        self.assertIsNone(sl.intake_entry(d))           # a form's presence changes the planner's minutes: never
        self.assertFalse(sl.intake_used(d))             # no intake reply for them alone
        self.assertEqual(sl.size_form(d), {"scope": "module", "tests": 12, "timeout_minutes": 7.5})
        got = sl.mcp_intake({"scope": "suite", "tests": 3, "timeout_minutes": 2})
        self.assertEqual((got["scope"], got["tests"], got["timeout"]), ("suite", 3, 2.0))
        for bad in ({"scope": "everything"}, {"tests": 0}, {"timeout_minutes": -1}, {"tests": True}):
            with self.assertRaises(ValueError):
                sl.mcp_intake(bad)

    def test_how_a_run_ended(self):
        f = sl.run_end_fields
        self.assertEqual(f(0, "ok", 60, None), {"ended_by": "exit"})
        self.assertEqual(f(1, "failed", 60, None), {"ended_by": "exit"})
        self.assertEqual(f(124, "failed", 60, None), {"ended_by": "timeout"})
        self.assertEqual(f(1, "failed", 291, 5), {"ended_by": "timeout"})        # 97% of its own 5 minutes
        self.assertEqual(f(1, "failed", 200, 5), {"ended_by": "exit"})
        self.assertEqual(f(0, "ok", 299, 5), {"ended_by": "exit"})               # it passed: no timeout
        self.assertEqual(f(-9, "failed", 10, None), {"ended_by": "signal", "end_signal": 9})
        self.assertEqual(f(None, "stopped", None, None), {"ended_by": "stopped"})
        with mock.patch.object(sl, "IS_WIN", True):
            self.assertEqual(f(0xC000013A, "failed", 10, None), {"ended_by": "system_status",
                                                                  "end_status": "0xC000013A"})
        self.assertEqual(f("x", "failed", None, None), {})


class Paging(unittest.TestCase):
    def setUp(self):
        self.addCleanup(sl._PAGING.update, {"off": False})
        sl._PAGING["off"] = False

    @unittest.skipIf(sl.IS_WIN, "POSIX counters")
    def test_paging_over_a_run(self):
        with mock.patch.object(sl, "_paging_now", side_effect=[1000.0, 1600.0]):
            mark = sl.paging_begin()
            self.assertEqual(sl.paging_end(mark, 60), 10.0)

    @unittest.skipIf(sl.IS_WIN, "POSIX counters")
    def test_a_slow_reading_is_never_taken_again(self):
        ticks = iter([0.0, 1.0])
        with mock.patch.object(sl.time, "perf_counter", lambda: next(ticks)), \
                mock.patch.object(sl, "_paging_now", return_value=5.0):
            self.assertIsNone(sl.paging_begin())
        self.assertTrue(sl._PAGING["off"])
        with mock.patch.object(sl, "_paging_now", side_effect=AssertionError("read again")):
            self.assertIsNone(sl.paging_begin())

    def test_no_counter_no_rate(self):
        self.assertIsNone(sl.paging_end(None, 10))
        with mock.patch.object(sl, "_paging_now", return_value=None):
            self.assertIsNone(sl.paging_end(("count", 5.0), 10))


class Commands(Base):
    def write_history(self, rows):
        with open(os.path.join(self.home, "history.jsonl"), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def test_the_flag_prints_only_run_size(self):
        now_t = sl.time.time()
        rows = [run(now_t - 3600 + i * 60, 0.5) for i in range(3)]
        rows += [run(now_t - 1800, 2, project="other", cmd="other: python# -m pytest")]
        self.write_history(rows)
        code, out = self.cli("insights", "--run-size")
        self.assertEqual(code, 0, out)
        self.assertTrue(out.startswith("Studio Lock run size, "), out)
        self.assertIn("app / vitest: 3 runs", out)
        self.assertIn("other / pytest: 1 runs", out)
        self.assertIn("not enough runs yet", out)
        self.assertNotIn("processor:", out)             # nothing else from insights
        self.assertNotIn("what Studio Lock could change", out)
        code, out = self.cli("insights", "--run-size", "--project", "other")
        self.assertIn("other / pytest", out)
        self.assertNotIn("app / vitest", out)
        code, out = self.cli("insights", "--run-size", "--json")
        d = json.loads(out)
        self.assertEqual((d["runs"], d["groups_total"]), (4, 2))
        code, out = self.cli("insights")
        self.assertIn("run size (information only): 4 finished runs in 2 project and tool groups", out)
        for ch in ("\u2014", "\u2013"):
            self.assertNotIn(ch, out)

    def test_a_run_records_the_size_how_it_ended_and_the_machine(self):
        code, out = self.cli("run", "--scope", "file", "--tests", "3", "--timeout", "5", "--", sys.executable, "-c",
                             "import time, sys; time.sleep(2.6); sys.exit(3)")
        self.assertEqual(code, 3, out)
        rows = [json.loads(x) for x in open(os.path.join(self.home, "history.jsonl"), encoding="utf-8")]
        rel = [r for r in rows if r.get("kind") == "released"][-1]
        self.assertEqual(rel["size_form"], {"scope": "file", "tests": 3, "timeout_minutes": 5.0})
        self.assertEqual(rel["ended_by"], "exit")
        self.assertIsInstance(rel.get("mem_free_min_gb"), float)
        self.assertIn(rel.get("pressure_level_max"), (None, 0, 1, 2))
        if sys.platform.startswith("linux") and os.path.exists("/proc/vmstat"):
            self.assertGreaterEqual(rel["paging_per_s"], 0.0)
        for r in rows:                                  # never on the line or a booking
            if r.get("kind") != "released":
                self.assertNotIn("size_form", r)
                self.assertNotIn("scope", json.dumps(r.get("intake") or {}))

    def test_the_size_fields_ride_on_a_ticket_and_reach_its_finished_run(self):
        code, out = self.cli("start", "--scope", "suite", "--timeout", "1", "--", sys.executable, "-c", "print(1)")
        self.assertEqual(code, 0, out)
        t = self.tickets()[0]
        self.assertEqual(t["size_form"], {"scope": "suite", "timeout_minutes": 1.0})
        self.assertIsNone(t.get("intake"))
        code, out = self.cli("ticket", "status", t["id"], "--wait", "40")
        rows = [json.loads(x) for x in open(os.path.join(self.home, "history.jsonl"), encoding="utf-8")]
        rel = [r for r in rows if r.get("kind") == "released"][-1]
        self.assertEqual(rel["size_form"], {"scope": "suite", "timeout_minutes": 1.0})


class NeverCalled(Base):
    RUN_SIZE = ("insights_run_size", "_run_size_runs", "_run_band_stats", "_run_bands", "_sweet_spot",
                "_sweet_spot_over_time", "_run_size_recs", "_run_loops", "_run_trends", "_run_context",
                "run_size_text", "run_tool_family", "insights_compute", "insights_report")

    def test_no_path_from_claim_booking_release_or_the_guard_reaches_run_size(self):
        with open(os.path.join(ROOT, "studio_lock.py"), encoding="utf-8") as f:
            tree = ast.parse(f.read())
        funcs = {}
        for n in tree.body:
            if isinstance(n, ast.FunctionDef):
                local = {a.arg for a in ast.walk(n.args) if isinstance(a, ast.arg)}
                local |= {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and isinstance(x.ctx, ast.Store)}
                funcs[n.name] = {x.id for x in ast.walk(n) if isinstance(x, ast.Name) and
                                 isinstance(x.ctx, ast.Load)} - local
        roots = ("claim", "try_book", "release", "guard_tick", "guard_memory", "finish_run", "run_watched", "run_ticket",
                 "start_ticket", "machine_tick")
        seen, todo = set(roots), list(roots)
        while todo:
            for g in funcs.get(todo.pop(), ()):
                if g in funcs and g not in seen:
                    seen.add(g)
                    todo.append(g)
        self.assertGreater(len(seen), 100)              # the walk really follows calls
        self.assertEqual(seen & set(self.RUN_SIZE), set())

    def test_claim_try_book_release_and_the_guard_run_with_run_size_broken(self):
        self.in_home()
        boom = mock.Mock(side_effect=AssertionError("run size was called"))
        with contextlib.ExitStack() as st:
            for name in self.RUN_SIZE:
                st.enter_context(mock.patch.object(sl, name, boom))
            st.enter_context(contextlib.redirect_stdout(io.StringIO()))
            cfg = sl.load_config(os.path.join(self.home, "config.json"))
            c = {"cpu": 1, "mem_gb": 1, "gpu": False, "source": "given"}
            ok, why = sl.try_book(cfg, "b@app", "tests", 5, os.getpid(), "test", [], c, "claim")
            self.assertTrue(ok, why)
            self.assertEqual(sl.release("b@app", quiet=True), 0)
            sl.claim(cfg, "c@app", "build", 5, os.getpid(), "build", [])
            sl.release("c@app", quiet=True)
            sl.guard_tick(force=True)
        boom.assert_not_called()


class Texts(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
            return f.read()

    def test_agents_are_told_about_run_size_and_the_size_fields(self):
        for text in (sl.AGENT_HELP, sl.SETUP_GUIDE, self.read("skills", "studio-lock", "SKILL.md"),
                     self.read("docs", "AGENTS-block.md"), self.read("integrations", "openclaw", "studio-lock",
                                                                     "SKILL.md")):
            for w in ("insights --run-size", "--project P", "--scope", "--tests", "--timeout"):
                self.assertIn(w, text)
            self.assertNotRegex(text, "[\u2013\u2014]")
        old = sl.setup_whole_text("skill", guide=sl.SETUP_GUIDE_V4.format(how="python3 /x/studio_lock.py"))
        self.assertTrue(sl.setup_is_template("skill", old))   # this morning's text is still recognized

    def test_metrics_doc_names_every_new_field(self):
        doc = self.read("docs", "METRICS.md")
        self.assertIn("schema 2", doc)
        for f in ("run_size", "failed_then_passed_rate", "stayed_failed_rate", "passing_runs_per_machine_hour",
                  "failure_sign_share", "sweet_spot", "by_start", "first_pass_rate", "rerun_pass_rate",
                  "median_gap_minutes", "loop_commits", "ranked_by", "tests_passed_per_machine_hour", "loop_runs",
                  "loop_runs_left_out", "runs_with_tests", "trends", "context", "size_form", "ended_by", "end_signal",
                  "mem_free_min_gb", "pressure_level_max", "commit_pct_max", "paging_per_s", "start_busy_pct",
                  "start_free_gb", "run_size_failures_under_memory_pressure", "by_scope", "by_tests"):
            self.assertIn(f, doc)


class PublicNumbers(unittest.TestCase):
    def test_daily_length_bands_carry_no_names(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        hist = os.path.join(d, "h.jsonl")
        with open(hist, "w", encoding="utf-8") as f:
            for i, (secs, out) in enumerate(((30, "ok"), (120, "ok"), (130, "failed"), (3000, "ok"))):
                f.write(json.dumps({"kind": "released", "time": "2026-12-17T1%d:00:00-05:00" % i, "app": "secret app",
                                    "project": "secret app", "outcome": out, "wall_seconds": secs,
                                    "cmd_key": "secretfolder: npx vitest run", "size_form": {"scope": "file"}}) + "\n")
        with open(os.path.join(d, "machine.json"), "w", encoding="utf-8") as f:
            json.dump({"cores": 8}, f)
        tool = os.path.join(ROOT, "tools", "public_numbers.py")
        r = subprocess.run([sys.executable, tool, "--history", hist, "--names", os.path.join(d, "names.json"),
                            "--machine", os.path.join(d, "machine.json"), "--out", os.path.join(d, "out"), "--days",
                            "1", "--to", "2026-12-17"], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.load(open(os.path.join(d, "out", "latest.json"), encoding="utf-8"))
        day = doc["daily"][0]
        self.assertEqual(day["runs_by_length_band"], {"1_to_5_min": 2, "40_min_plus": 1, "under_1_min": 1})
        self.assertEqual(day["passed_by_length_band"], {"1_to_5_min": 1, "40_min_plus": 1, "under_1_min": 1})
        text = json.dumps(doc)
        for leak in ("secret", "vitest", "scope", "file"):
            self.assertNotIn(leak, text)


if __name__ == "__main__":
    unittest.main()
