"""Studio Lock 4: `studio_lock bench`, the same mock work with and without Studio Lock.
Run: python -m unittest discover tests. Every test uses tiny workloads (a few work units, a megabyte of memory) or
sleeping stand-ins, and fake memory, heat and board readings: no test puts real load on the computer."""
import contextlib
import io
import json
import os
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402

FAST = dict(rest=0.2, cool_min=0.1, cool_max=0.3, sample=0.2, turn=0.3, quiet=0.3, limit=60)
ROOMY = {"total_gb": 64.0, "avail_gb": 40.0, "commit_used_gb": 20.0, "commit_limit_gb": 80.0, "commit_enforced": True}
SLEEPER = [sys.executable, "-c", "import time; time.sleep(30)"]


def tiny(n=2, at=0.0):
    """A workload of n tiny short jobs (2 work units, 1 MB each)."""
    return [{"id": "short-%d" % i, "kind": "short", "type": "other", "units": 2, "mem_mb": 1, "memory": "start",
             "workers": "one", "declare_cores": 1, "declare_mem_gb": 0.5, "minutes": 1.0, "at": at}
            for i in range(1, n + 1)]


def readers(real=None, memory=None):
    return {"memory": memory or (lambda: dict(ROOMY)), "heat": lambda: None, "paging": lambda: None,
            "real": real or (lambda: [])}


def ok():
    return True, None


class BenchBase(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.real_board = os.path.join(self.home, "board.json")

    def bench(self, jobs, real=None, memory=None, **kw):
        b = sl.Bench(jobs, self.real_board, readers=readers(real, memory), say=lambda t: None, cores=2,
                     timings=FAST, **kw)
        self.addCleanup(b.end_all)
        return b

    @staticmethod
    def raw(p):
        with open(p, "rb") as f:
            return f.read()

    def main(self, jobs, **kw):
        keep, said = [], []
        kw.setdefault("readers", readers())
        with mock.patch.object(sl, "bench_workload", lambda *a, **k: jobs), \
                contextlib.redirect_stdout(io.StringIO()):
            code = sl.bench_main(rounds=kw.pop("rounds", 1), confirm=kw.pop("confirm", ok), say=said.append,
                                 cores=2, memory_gb=64, timings=FAST, keep=keep, **kw)
        return code, (keep[0] if keep else None), "\n".join(said)


class Safety(BenchBase):
    def test_the_with_arm_books_on_its_own_board_never_the_real_one(self):
        sl.write_json(self.real_board, {"version": 3, "holds": [], "queue": [], "down": {}})
        before = (self.raw(self.real_board), os.path.getmtime(self.real_board))
        seen = []

        def argv(job, spec):                            # while a "with" job starts: where is it booked?
            if os.environ.get("STUDIO_LOCK_BOARD") not in (None, self.real_board):
                seen.append((os.environ["STUDIO_LOCK_BOARD"], [h["job"] for h in sl.load_board()["holds"]]))
            return [sys.executable, "-c", "pass"]
        code, res, _ = self.main(tiny(), mock_argv=argv)
        self.assertEqual(code, 0)
        self.assertEqual([r["finished"] for r in res["runs"]], [True, True, True])   # without, away, at the desk
        self.assertEqual(len(seen), 4, seen)            # both jobs booked in both Studio Lock arms, on its own board
        for board, holds in seen:
            self.assertNotEqual(os.path.dirname(board), self.home)
            self.assertTrue(holds)
            self.assertFalse(os.path.exists(os.path.dirname(board)))   # its folder is gone afterwards
        self.assertEqual((self.raw(self.real_board), os.path.getmtime(self.real_board)), before)
        self.assertFalse(os.path.exists(self.real_board + ".lock"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "history.jsonl")))
        self.assertEqual(os.environ.get("STUDIO_LOCK_BOARD"), self.env.get("STUDIO_LOCK_BOARD"))   # put back
        self.assertEqual(os.environ["STUDIO_LOCK_HOME"], self.home)
        self.assertFalse(sl._BENCH["on"])

    def test_it_refuses_while_a_real_job_runs_or_waits(self):
        hold = self.hold(4, owner="claude@app", job="real build")
        queued = dict(hold, id=None, since=sl.iso(), seen=sl.iso())
        for holds, queue in (([hold], []), ([], [queued])):
            self.board(holds, queue)
            with mock.patch.object(sl.subprocess, "Popen", side_effect=AssertionError("nothing may start")):
                code, res, said = self.main(tiny(), readers=dict(readers(), real=None))
            self.assertEqual(code, sl.BUSY)
            self.assertIn("not started", said)
            self.assertIn("real build", said)
            self.assertIsNone(res)                      # nothing ran, nothing saved
        self.assertFalse(os.path.isdir(os.path.join(self.home, "bench")))

    def test_a_stale_booking_or_a_forgotten_waiter_is_no_real_job(self):
        self.board([self.hold(4, pid=2 ** 22 + 12345)], [dict(owner="a", job="old", since=sl.iso(sl.now() -
                                                          sl.datetime.timedelta(minutes=200)))])
        self.assertEqual(sl.bench_real_jobs(self.real_board), [])
        sheet = os.path.join(self.home, "studio_lock.json")      # an older Studio Lock's whole-computer sheet
        sl.write_json(sheet, {"app": "Kit app", "job": "export", "pid": os.getpid(), "started": sl.iso(),
                              "expected_minutes": 30})
        self.assertEqual(sl.bench_real_jobs(self.real_board, sheet)[0][2], "the whole computer")
        with open(self.real_board, "w") as f:
            f.write("{not json")
        self.assertIsNone(sl.bench_real_jobs(self.real_board))   # unreadable: never treated as empty

    def test_a_real_job_mid_run_stops_every_mock_within_two_seconds(self):
        flip = {}

        def real():
            if time.monotonic() - flip.setdefault("start", time.monotonic()) < 1.0:
                return []
            flip.setdefault("at", time.monotonic())
            return [("waiting", "claude@app", "real build")]
        b = self.bench(tiny(3), real=real, mock_argv=lambda job, spec: SLEEPER)
        r = b.run("without", 1)
        self.assertEqual(r["invalid"], "a real job asked for a turn")
        self.assertLess(b.stopped_at - flip["at"], 2.0)
        self.assertEqual(b.alive(), [])
        self.assertEqual({j["outcome"] for j in r["jobs"]}, {"stopped by the bench"})
        self.assertEqual(r["failures"], 0)
        s = sl.bench_summary([r])
        self.assertEqual((s["invalid_runs"], s["without"]["runs"]), (1, 0))   # set aside, never counted

    def test_by_default_the_bench_exits_and_says_so(self):
        n = {"calls": 0}

        def real():
            n["calls"] += 1
            return [] if n["calls"] < 4 else [("waiting", "claude@app", "real build")]
        code, res, said = self.main(tiny(2), readers=readers(real=real), mock_argv=lambda job, spec: SLEEPER)
        self.assertEqual(code, sl.BUSY)
        self.assertEqual(res["stopped"], "a real job asked for a turn")
        self.assertTrue(res["runs"][0]["invalid"])
        self.assertIn("set aside", said)

    def test_with_wait_it_waits_for_quiet_and_redoes_the_run(self):
        n = {"calls": 0}

        def real():                                     # a real job shows up for a few looks, then leaves
            n["calls"] += 1
            return [("running", "claude@app", "real build")] if 3 <= n["calls"] <= 6 else []

        def argv(job, spec):
            return SLEEPER if n["calls"] < 7 else [sys.executable, "-c", "pass"]
        code, res, said = self.main(tiny(1), readers=readers(real=real), mock_argv=argv, on_real="wait")
        self.assertEqual(code, 0, said)
        valid = [r for r in res["runs"] if not r["invalid"]]
        self.assertEqual(sorted(r["arm"] for r in valid), ["with", "with_present", "without"])
        self.assertEqual(sum(1 for r in res["runs"] if r["invalid"]), 1)

    def test_the_freeze_guard_stops_every_mock_at_the_memory_floor(self):
        reads = {"n": 0}

        def memory():
            reads["n"] += 1
            return dict(ROOMY, avail_gb=40.0 if reads["n"] < 6 else 5.0)   # 64 GB: the stop is 7.9 GB
        b = self.bench(tiny(2), memory=memory, mock_argv=lambda job, spec: SLEEPER)
        r = b.run("without", 1)
        self.assertEqual(b.alive(), [])
        self.assertEqual((r["froze"]["avail_gb"], r["froze"]["total_gb"]), (5.0, 64.0))
        self.assertIn("7.9 GB", r["froze"]["why"])
        self.assertFalse(r["finished"])
        self.assertIsNone(r["invalid"])                 # a freeze stop is a result, not a set-aside run
        self.assertEqual(sl.bench_summary([r])["without"]["freeze_stops"], 1)

    def test_the_freeze_thresholds(self):
        check = sl.bench_freeze_check
        self.assertIsNone(check(dict(ROOMY, avail_gb=8.0)))       # 64 GB: the service's tight line (6.4) + 1.5
        self.assertTrue(check(dict(ROOMY, avail_gb=7.8)))
        self.assertTrue(check({"total_gb": 16.0, "avail_gb": 3.9}))           # 16 GB: the 4 GB floor wins
        self.assertIsNone(check({"total_gb": 16.0, "avail_gb": 4.1}))
        self.assertIn("commit", check(dict(ROOMY, commit_used_gb=65.0))["why"])   # 81% of 80 GB
        self.assertIsNone(check(dict(ROOMY, commit_used_gb=63.0)))
        self.assertIsNone(check(dict(ROOMY, commit_used_gb=79.0, commit_enforced=False)))   # Linux overcommit

    def test_the_commit_guard_stops_the_run_too(self):
        reads = {"n": 0}

        def memory():
            reads["n"] += 1
            return dict(ROOMY, commit_used_gb=20.0 if reads["n"] < 4 else 70.0)
        b = self.bench(tiny(1), memory=memory, mock_argv=lambda job, spec: SLEEPER)
        r = b.run("without", 1)
        self.assertEqual(b.alive(), [])
        self.assertEqual(r["froze"]["commit_pct"], 87.5)

    def test_every_mock_ends_even_after_an_error(self):
        made = []

        def argv(job, spec):
            if len(made) == 2:
                raise RuntimeError("a bench bug")
            made.append(job["id"])
            return SLEEPER
        b = self.bench(tiny(3), mock_argv=argv)
        with self.assertRaises(RuntimeError):
            b.run("without", 1)
        self.assertEqual(b.alive(), [])
        self.assertEqual(len(made), 2)
        benches = []
        real_init = sl.Bench.__init__

        def spy(self_, *a, **k):
            real_init(self_, *a, **k)
            benches.append(self_)
        made.clear()
        with mock.patch.object(sl.Bench, "__init__", spy):
            with self.assertRaises(RuntimeError):
                self.main(tiny(3), mock_argv=argv)
        self.assertEqual(benches[0].alive(), [])
        self.assertTrue(benches[0].procs)               # it did start some, and ended them all

    def test_the_person_starts_it_and_a_dry_run_runs_nothing(self):
        with mock.patch.object(sl.subprocess, "Popen", side_effect=AssertionError("nothing may start")):
            code, res, said = self.main(tiny(), confirm=lambda: (False, "the word didn't match"))
            self.assertEqual(code, 1)
            self.assertIn("didn't start", said)
            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(sl.bench_main(dry_run=True, cores=16, memory_gb=64,   # memory read the test's
                                               readers=readers()), 0)                   # way: macOS starts vm_stat
            self.assertIn("nothing runs", out.getvalue())
            self.assertIn("9 mock jobs", out.getvalue())
        code, out = self.cli("bench", "--rounds", "1", "--quick")      # no terminal here: never starts
        self.assertEqual(code, 1, out)
        self.assertFalse(os.path.isdir(os.path.join(self.home, "bench")))


class Workload(BenchBase):
    def test_the_same_seed_gives_the_identical_workload(self):
        a = sl.bench_workload(7, 16, 64)
        self.assertEqual(a, sl.bench_workload(7, 16, 64))
        self.assertNotEqual([j["id"] for j in a], [j["id"] for j in sl.bench_workload(8, 16, 64)])
        by = {j["id"]: j for j in a}
        self.assertEqual(len(a), 9)
        self.assertEqual((by["build-1"]["units"], by["build-1"]["mem_mb"]), (800000, 2621))
        self.assertEqual((by["ai-1"]["units"], by["ai-1"]["mem_mb"], by["ai-1"]["rate_mb_s"]), (480000, 16384, 2048.0))
        self.assertEqual((by["test-1"]["bursts"], by["test-1"]["pause"]), (20, 0.4))
        self.assertEqual(by["short-1"]["units"], 3000)
        self.assertEqual(min(j["at"] for j in a), 0.0)
        self.assertLessEqual(max(j["at"] for j in a), 30)
        q = {j["id"]: j for j in sl.bench_workload(7, 16, 64, quick=True)}
        self.assertEqual((q["build-1"]["units"], q["build-1"]["mem_mb"]), (80000, 655))

    def test_show_workload_prints_the_spec(self):
        code, out = self.cli("bench", "--show-workload", env={"STUDIO_LOCK_CORES": "16", "STUDIO_LOCK_MEMORY_GB": "64"})
        self.assertEqual(code, 0, out)
        d = json.loads(out)
        self.assertEqual(d["spec"]["name"], "studio-lock-bench")
        self.assertIn("graphics card load", d["spec"]["not_simulated"])
        self.assertEqual(len(d["jobs"]), 9)

    def test_a_tiny_mock_really_runs_and_both_arms_finish(self):
        jobs = tiny(1, at=0.5) + [dict(tiny(1, at=0.5)[0], id="build-1", kind="build", type="build",
                                       workers="processes", memory="grows", units=4, mem_mb=2)]
        code, res, _ = self.main(jobs)
        self.assertEqual(code, 0)
        for r in res["runs"]:
            self.assertTrue(r["finished"], r)
            self.assertEqual({j["outcome"] for j in r["jobs"]}, {"ok"})
            self.assertTrue(r["probe"]["ticks"] >= 1)
        w = [r for r in res["runs"] if r["arm"] == "with"][0]
        self.assertEqual({j["id"]: j["workers"] for j in w["jobs"]}["build-1"], 2)   # every core (2), none kept


class Card(BenchBase):
    def result(self, without, with_):
        runs = []
        for arm, totals in (("without", without), ("with", with_)):
            for i, t in enumerate(totals, 1):
                runs.append({"arm": arm, "round": i, "total_s": t, "finished": True, "invalid": None, "froze": None,
                             "timed_out": None, "failures": 0, "cpu_avg_pct": 90.0,
                             "probe": {"p50_ms": 1, "p95_ms": 40 if arm == "without" else 5, "max_ms": 90,
                                       "ticks": 10},
                             "memory": {"peak_used_gb": 30.0}, "heat": {"samples": 0, "zone_c_max": None,
                                                                       "throttled_share": None,
                                                                       "throttle_pct_max": None, "gpu_c_max": None,
                                                                       "fan_rpm_max": None},
                             "jobs": [{"id": "short-1", "wait_s": 0.0}]})
        return {"schema": 1, "tool": "studio_lock bench", "studio_lock_version": sl.__version__,
                "date": "2026-12-17T15:30:00", "quick": False, "rounds": len(without), "stopped": None,
                "machine": {"os": "Windows 11", "os_version": "10.0.26100", "processor": "AMD Ryzen AI Max+ 395",
                            "cores": 16, "memory_gb": 63.6, "graphics": ["AMD Radeon(TM) 8060S Graphics"],
                            "host": sl.socket.gethostname()},
                "workload": {"seed": 7, "jobs": sl.bench_workload(7, 16, 64)}, "runs": runs,
                "summary": sl.bench_summary(runs)}

    def test_the_card_shows_both_arms_and_too_close_to_call(self):
        card = sl.bench_card(self.result([80, 90, 85], [84, 95, 88]))
        for text in ("Without Studio Lock", "With Studio Lock", "too close to call", "Rerun it yourself",
                     "studio_lock bench", "AMD Ryzen AI Max+ 395", "December 17, 2026", sl.__version__,
                     "graphics load, disk and network not simulated", "#13232B", "#F2B230", "#2BB3A9", "#F07B5A",
                     "#F4F2EF"):
            self.assertIn(text, card)
        self.assertIn("8.0x lower with Studio Lock", card)   # the lag spreads don't overlap
        for text in ("<script", "http://", "https://", "@import", "url(", sl.socket.gethostname(), "\u2014", "\u2013"):
            self.assertNotIn(text, card)
        apart = sl.bench_card(self.result([80, 82, 81], [60, 62, 61]))
        self.assertIn("less time with Studio Lock", apart)
        self.assertNotIn("too close to call", apart.split("Time to finish")[1].split("Responsiveness")[0])

    def test_the_export_has_no_computer_name_user_name_or_path(self):
        res = self.result([80, 90], [70, 75])
        with mock.patch.object(sl.socket, "gethostname", return_value="ZEPHYR-HOST-91"), \
                mock.patch("getpass.getuser", return_value="quillmaker"):
            res["machine"]["host"] = "ZEPHYR-HOST-91"
            res["machine"]["processor"] = "AMD Ryzen AI Max+ 395 in ZEPHYR-HOST-91"
            res["stopped"] = r"stopped near C:\Users\quillmaker\Projects\secret-app and /home/quillmaker/x"
            files = sl.bench_save(res)
            dest = sl.bench_export()
            with open(dest, encoding="utf-8") as f:
                text = f.read()
        low = text.lower()
        for word in ("zephyr-host-91", "quillmaker", "secret-app", "users\\\\", "/home/", self.home.lower()):
            self.assertNotIn(word, low)
        d = json.loads(text)
        self.assertNotIn("files", d)
        self.assertNotIn("host", d["machine"])
        self.assertEqual(d["machine"]["cores"], 16)
        self.assertEqual(d["summary"]["with"]["total_s"], res["summary"]["with"]["total_s"])
        self.assertTrue(os.path.basename(files["results"]).startswith("bench-2"))
        self.assertTrue(dest.endswith("-share.json"))


if __name__ == "__main__":
    unittest.main()
