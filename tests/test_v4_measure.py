"""Studio Lock 4: the measurement study (Dec 18, 2026). The machine rollup (a cheap look once a minute, kept as hourly
aggregates), `insights` and /api/insights, the export's machine section, and the commit on finished runs. All of it is
watch-only: nothing here may change admission, scheduling, priority or anything a job experiences.
Run: python -m unittest discover tests. Each test uses a throwaway folder."""
import datetime
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

TOKEN = "k" * 32


def local_ts(*a):
    return datetime.datetime(*a).astimezone().timestamp()


def local_iso(*a):
    return datetime.datetime(*a).astimezone().isoformat()


def fresh_machine_state(test):
    saved = dict(sl._MACHINE)
    sl._MACHINE.update(t=0.0, thread=None, gpu_thread=None, gpu_off=False, gpu_ms=None)

    def restore():
        th = sl._MACHINE.get("thread")
        if th is not None:
            th.join(10)
        sl._MACHINE.clear()
        sl._MACHINE.update(saved)
    test.addCleanup(restore)


def raw(idle, total, cores=4, jobs=(), runtimes=None, released=(), **more):
    """A look's readings, given (jobs=None: the process list couldn't be read)."""
    return dict({"counters": (idle, total), "cores": cores, "jobs": {} if jobs == () else jobs, "claims": 0,
                 "runtimes": {} if runtimes is None else runtimes, "released": list(released), "skipped": [],
                 "mem_avail_gb": 40.0, "mem_total_gb": 64.0, "disk_free_gb": 100.0, "jobs_running": 0,
                 "jobs_waiting": 0}, **more)


class Names(unittest.TestCase):
    def test_only_the_known_ai_runtimes_have_a_name(self):
        for text, want in (("ollama serve", "ollama"), ("ollama.exe", "ollama"), ("Ollama App.exe", "ollama"),
                           ("ollama_llama_server", "ollama"), ("LM Studio.exe", "lm-studio"),
                           ("/Applications/LM Studio.app/Contents/MacOS/LM Studio", "lm-studio"),
                           ("lms", "lm-studio"), ("llama-server.exe", "llama-server"),
                           ("llama-server -m model.gguf", "llama-server"),
                           ("python3 -m mlx_lm.server --model m", "mlx_lm"), ("mlx_lm.server", "mlx_lm"),
                           ("python3 -m vllm.entrypoints.openai.api_server", "vllm"), ("vllm", "vllm"),
                           ("/usr/bin/python3 /home/u/.local/bin/vllm serve m", "vllm")):
            self.assertEqual(sl.ai_runtime(text), want, text)
        for text in ("chrome", "Code.exe", "node.exe C:\\x\\ollama-js\\index.js", "grep ollama",
                     "/usr/bin/tail -f /var/log/ollama.log", "python3 train.py", "bash", "", None, "lmstudio-notes.txt x"):
            self.assertIsNone(sl.ai_runtime(text), text)


class Fold(unittest.TestCase):
    """The arithmetic of one hour, with readings given."""

    def test_an_hour_of_looks_folds_into_one_line(self):
        h = local_ts(2026, 12, 18, 9)
        st = sl._machine_fresh_state()
        t0, t1, t2, t3 = h + 3440, h + 3500, h + 3560, h + 3620
        self.assertIsNone(sl.machine_fold(st, raw(1000, 2000, runtimes={"ollama": 50.0}), t0))
        # 60 s, three quarters busy on 4 cores: 180 core-seconds; a new job 30 s old has used 30 of them
        self.assertIsNone(sl.machine_fold(st, raw(1100, 2400, jobs={"h1": [30.0, t1 - 30]},
                                                  runtimes={"ollama": 80.0}), t1))
        # half busy: 120; h1 ended (its row says 50 in all: 20 more), h2 started 10 s ago with 5
        self.assertIsNone(sl.machine_fold(st, raw(1300, 2800, jobs={"h2": [5.0, t2 - 10]}, runtimes={"ollama": 80.0},
                                                  released=[("h1", 50.0, 90.0, t2 - 5)]), t2))
        closed = sl.machine_fold(st, raw(1500, 3200, jobs={"h2": [65.0, t2 - 10]}), t3)
        self.assertEqual(closed["hour"], sl._hour_key(h))
        self.assertEqual(closed["samples"], 3)
        self.assertEqual((closed["seconds"], closed["busy_core_s"], closed["inside_core_s"], closed["outside_core_s"],
                          closed["outside_heavy_core_s"]), (120.0, 300.0, 55.0, 245.0, 245.0))
        self.assertEqual(closed["runtime_core_s"], {"ollama": 30.0})
        self.assertEqual(closed["cpu_busy_pct"], [50.0, 62.5, 75.0, 75.0])
        self.assertEqual(closed["mem_avail_gb"], [40.0, 40.0, 40.0, 40.0])
        self.assertEqual(closed["cores"], 4)
        # the next hour starts with the look that closed this one: h2 ran 60 more seconds
        self.assertEqual(st["hour"], sl._hour_key(t3))
        self.assertEqual((st["n"], st["s"]["inside_core_s"], st["s"]["busy_core_s"]), (1, 60.0, 120.0))

    def test_a_long_gap_or_a_clock_set_back_starts_afresh(self):
        h = local_ts(2026, 12, 18, 9)
        st = sl._machine_fresh_state()
        sl.machine_fold(st, raw(1000, 2000), h + 10)
        sl.machine_fold(st, raw(1100, 2400, jobs={"h1": [999.0, h]}), h + 10 + sl.MACHINE_GAP_SECONDS + 1)
        self.assertEqual(st["s"], {})                    # nothing spans the gap
        self.assertNotIn("cpu_busy_pct", st["g"])
        sl.machine_fold(st, raw(1200, 2800, jobs={"h1": [1059.0, h]}), h + 10 + sl.MACHINE_GAP_SECONDS + 61)
        self.assertEqual(st["s"]["inside_core_s"], 60.0)

    def test_inside_never_exceeds_busy_and_a_missing_process_list_counts_no_outside(self):
        h = local_ts(2026, 12, 18, 9)
        st = sl._machine_fresh_state()
        sl.machine_fold(st, raw(1000, 2000, jobs={"h1": [0.0, h]}), h + 10)
        sl.machine_fold(st, raw(1300, 2400, jobs={"h1": [500.0, h]}), h + 70)   # 60 busy, the job "used" 500
        self.assertEqual((st["s"]["inside_core_s"], st["s"]["outside_core_s"]), (60.0, 0.0))
        sl.machine_fold(st, raw(1400, 2800, jobs=None), h + 130)
        self.assertEqual(st["s"]["outside_core_s"], 0.0)  # unknown inside: no outside guessed
        self.assertEqual(st["s"]["busy_core_s"], 240.0)


class Rollup(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        fresh_machine_state(self)

    def test_rotation_keeps_months_small(self):
        hours, now_p, _ = sl.machine_files()
        h0 = local_ts(2026, 9, 1, 0)
        with mock.patch.object(sl, "MACHINE_ROTATE_BYTES", 3000):
            for i in range(300):                         # 300 hours, one look each: 299 closed hours
                self.assertTrue(sl.machine_sample(now_=h0 + 3600 * i + 30, raw=raw(1000 + i, 2000 + 4 * i)))
        sizes = [os.path.getsize(p) for p in (hours, hours + ".1") if os.path.exists(p)]
        self.assertEqual(len(sizes), 2)
        self.assertFalse(os.path.exists(hours + ".2"))
        line = max(len(x) for x in open(hours + ".1", encoding="utf-8"))
        self.assertLessEqual(max(sizes), 3000 + line)
        got = sl.machine_hours(400, now_=h0 + 3600 * 300)
        self.assertGreater(len(got), 5)
        self.assertTrue(got[-1].get("partial"))
        self.assertLess(os.path.getsize(now_p), 4000)

    def test_a_rotation_blocked_by_a_reader_is_tried_again_later(self):
        hours, _, _ = sl.machine_files()
        h0 = local_ts(2026, 9, 1, 0)
        real = os.replace

        def busy(src, dst, *a, **k):                     # a reader holds the hours file open (Windows)
            if os.path.abspath(src) == os.path.abspath(hours):
                raise PermissionError("in use")
            return real(src, dst, *a, **k)
        with mock.patch.object(sl, "MACHINE_ROTATE_BYTES", 300), mock.patch.object(sl.os, "replace", busy):
            for i in range(4):
                self.assertTrue(sl.machine_sample(now_=h0 + 3600 * i + 30, raw=raw(1000 + i, 2000 + 4 * i)))
        self.assertFalse(os.path.exists(hours + ".1"))
        with mock.patch.object(sl, "MACHINE_ROTATE_BYTES", 300):
            self.assertTrue(sl.machine_sample(now_=h0 + 3600 * 4 + 30, raw=raw(1004, 2016)))
        self.assertTrue(os.path.exists(hours + ".1"))

    def test_a_second_look_within_the_minute_is_skipped(self):
        t = local_ts(2026, 12, 18, 9, 5)
        self.assertTrue(sl.machine_sample(now_=t, raw=raw(1, 2)))
        self.assertFalse(sl.machine_sample(now_=t + 20, raw=raw(1, 2)))
        self.assertTrue(sl.machine_sample(now_=t + 61, raw=raw(1, 2)))

    def test_a_real_look_is_cheap_and_writes_only_its_own_files(self):
        b = sl.path("board.json")
        self.board([self.hold(4)])
        before = {n: open(sl.path(n), "rb").read() for n in os.listdir(self.home) if n.endswith(".json")}
        self.assertTrue(sl.machine_sample())
        st = json.load(open(sl.machine_files()[1], encoding="utf-8"))
        self.assertEqual(st["n"], 1)
        self.assertLess(st["cost"][0], 500)              # milliseconds of processor time, generous for a busy runner
        after = {n: open(sl.path(n), "rb").read() for n in os.listdir(self.home) if n.endswith(".json")}
        changed = {n for n in after if before.get(n) != after[n]}
        self.assertEqual(changed, {"machine-now.json"})
        self.assertTrue(os.path.exists(b))

    def test_outside_load_names_only_the_allowed_runtimes(self):
        table = {100: [1, None, 0.1, "chrome", 50.0], 101: [1, None, 0.1, "ollama", 20.0],
                 102: [101, None, 0.1, "ollama_llama_server", 30.0], 103: [1, None, 0.1, "python3", 40.0],
                 104: [1, None, 0.1, "secret-tool", 5.0], 105: [1, None, 0.1, "LM Studio.exe", 7.0]}
        cmd = {103: "python3 -m vllm serve some-model"}
        lin = sys.platform.startswith("linux")
        with mock.patch.object(sl, "proc_table", return_value=table), \
                mock.patch.object(sl, "full_command", side_effect=lambda p: cmd.get(p, "")), \
                mock.patch.object(sl, "tree_cpu", side_effect=lambda t, pids: sum(t[p][4] for p in pids)), \
                mock.patch.object(sl, "_machine_gpu", return_value=None):
            got = sl.machine_readings({}, time.time(), holds=[])
            want = {"ollama": 50.0, "lm-studio": 7.0}
            if lin and not sl.IS_WIN:
                want["vllm"] = 40.0
            self.assertEqual(got["runtimes"], want)
            self.assertTrue(sl.machine_sample())
            st = json.load(open(sl.machine_files()[1], encoding="utf-8"))
            st["t"] -= 61
            sl.write_json(sl.machine_files()[1], st)
            self.assertTrue(sl.machine_sample())
        text = open(sl.machine_files()[1], encoding="utf-8").read()
        for name in ("chrome", "secret-tool", "python3", "some-model", "LM Studio.exe", "ollama_llama_server"):
            self.assertNotIn(name, text)
        self.assertEqual(set(json.loads(text)["rt"]) - set(sl.AI_RUNTIMES), set())

    def test_a_slow_reading_never_holds_up_a_booking(self):
        def slow(state):
            time.sleep(3.0)
            return []
        cfg = sl.load_config(sl.config_path())
        c = sl.job_cost(cfg, "w", "build", "warm", [], 2, 2, False)
        self.assertTrue(sl.try_book(cfg, "w", "warm", 10, os.getpid(), "build", [], c, "claim")[0])   # warmed up
        with mock.patch.object(sl, "_machine_released_since", side_effect=slow), \
                mock.patch.object(sl, "MACHINE_BUDGET_SECONDS", 1.0), \
                mock.patch.object(sl, "_machine_gpu", return_value=None):
            t0 = time.monotonic()
            self.assertTrue(sl.machine_tick(cfg))        # in a thread of its own
            self.assertLess(time.monotonic() - t0, 0.5)
            self.assertFalse(sl.machine_tick(cfg))       # never two at once
            time.sleep(0.2)
            self.assertFalse(sl.machine_sample())        # its lock is held: another look skips, never waits
            t0 = time.monotonic()
            c = sl.job_cost(cfg, "a", "build", "x", [], 2, 2, False)
            ok, got = sl.try_book(cfg, "a", "x", 10, os.getpid(), "build", [], c, "claim")
            self.assertTrue(ok, got)
            self.assertLess(time.monotonic() - t0, 2.0)  # the booking didn't wait for the 3 s reading
            self.assertTrue(sl._MACHINE["thread"].is_alive())
            sl._MACHINE["thread"].join(10)
        st = json.load(open(sl.machine_files()[1], encoding="utf-8"))
        self.assertIn("processes", st["skipped"])        # past the budget: the rest was skipped, never waited for
        self.assertIn("gpu", st["skipped"])

    def test_a_hung_graphics_reading_is_dropped(self):
        def hang(holds):
            time.sleep(1.0)
            return 50.0
        with mock.patch.object(sl, "_machine_gpu", side_effect=hang), \
                mock.patch.object(sl, "MACHINE_GPU_WAIT", 0.2):
            t0 = time.monotonic()
            self.assertEqual(sl._machine_gpu_bounded([]), (None, "gpu"))
            self.assertLess(time.monotonic() - t0, 0.8)
            self.assertTrue(sl._MACHINE["gpu_off"])
            self.assertEqual(sl._machine_gpu_bounded([]), (None, "gpu"))   # not asked again
        sl._MACHINE["gpu_thread"].join(5)

    def test_the_service_and_the_page_take_the_looks(self):
        self.assertIn("machine", [n for n, _ in sl.SERVICE_TASKS])
        import inspect
        self.assertIn("machine_tick(", inspect.getsource(sl.dashboard_serve))
        for fn in (sl.claim, sl.try_book, sl.release, sl._guard_tick, sl.guard_tick):   # never in a booking's way
            self.assertNotRegex(inspect.getsource(fn), r"machine_(tick|sample|readings|fold)")

    def test_jobs_sample_the_rollup_when_no_service_runs(self):
        with mock.patch.object(sl, "machine_tick", side_effect=RuntimeError("no thread")):
            sl.machine_tick_quiet({})                    # never raises into a job's loop
        src = open(sl.SCRIPT_FILE, encoding="utf-8").read()
        self.assertIn("machine_tick_quiet(cfg_now)", src)  # a running job's watch

    def test_off_in_the_config(self):
        self.assertFalse(sl.machine_tick({"machine_rollup": False}))
        self.assertIsNone(sl._MACHINE["thread"])


def fixture():
    """A two-day window (Dec 17 and 18, 2026) with known numbers; see test_insights_on_a_fixture."""
    rows = [
        {"kind": "released", "time": local_iso(2026, 12, 17, 10), "owner": "a", "job": "tests", "outcome": "ok",
         "held_minutes": 30.0, "cpu": 4, "mem_gb": 8.0, "peak_mem_gb": 2.0, "avg_cores": 1.0, "cpu_seconds": 1800.0,
         "cmd_key": "app: npm test", "commit": "abc1234def01"},
        {"kind": "released", "time": local_iso(2026, 12, 17, 11), "owner": "a", "job": "tests", "outcome": "ok",
         "held_minutes": 10.0, "cmd_key": "app: npm test", "commit": "abc1234def01", "cpu_seconds": 600.0},
        {"kind": "released", "time": local_iso(2026, 12, 18, 12), "owner": "b", "job": "make", "outcome": "failed",
         "held_minutes": 20.0, "cmd_key": "x: make"},
        {"kind": "busy", "time": local_iso(2026, 12, 18, 9, 0), "owner": "c", "job": "build", "wait_id": "w1",
         "why": "not enough memory free right now", "cores_free": 10, "ask_cores": 2},
        {"kind": "busy", "time": local_iso(2026, 12, 18, 9, 10), "owner": "c", "job": "build", "wait_id": "w1",
         "why": "waiting behind a's tests", "ask_mb": 1024, "avail_mb": 40000, "cores_free": 10, "ask_cores": 2},
        {"kind": "claimed", "time": local_iso(2026, 12, 18, 9, 30), "owner": "c", "job": "build", "wait_id": "w1",
         "waited_minutes": 30.0},
        {"kind": "mode", "time": local_iso(2026, 12, 18, 9, 30), "mode": "using"},          # never counted
    ]
    hours = [
        {"schema": 1, "hour": sl._hour_key(local_ts(2026, 12, 18, 9)), "samples": 60, "cores": 16,
         "mem_total_gb": 64.0, "cpu_busy_pct": [10, 20, 30, 40], "mem_avail_gb": [30, 40, 50, 60], "seconds": 3600,
         "busy_core_s": 11520, "inside_core_s": 5000, "outside_core_s": 6520, "outside_heavy_core_s": 6000,
         "claim_s": 0, "runtime_core_s": {"ollama": 1800, "chrome": 99}},
        {"schema": 1, "hour": sl._hour_key(local_ts(2026, 12, 18, 10)), "samples": 60, "cores": 16,
         "mem_total_gb": 64.0, "cpu_busy_pct": [70, 80, 90, 95], "mem_avail_gb": [10, 20, 25, 30], "seconds": 3600,
         "busy_core_s": 46080, "inside_core_s": 39000, "outside_core_s": 7080, "outside_heavy_core_s": 0,
         "claim_s": 1800, "runtime_core_s": {}},
    ]
    return rows, hours


class Insights(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_insights_on_a_fixture(self):
        rows, hours = fixture()
        d = sl.insights_compute(rows, hours, 2, datetime.datetime(2026, 12, 18, 18).astimezone())
        self.assertEqual(d["schema"], 2)
        self.assertEqual((d["from"], d["to"]), ("2026-12-17", "2026-12-18"))
        self.assertEqual([(x["day"], x["finished"], x["ok"], x["failed"]) for x in d["jobs_per_day"]],
                         [("2026-12-17", 2, 2, 0), ("2026-12-18", 1, 0, 1)])
        self.assertEqual(d["jobs_per_day"][0]["core_hours"], 0.67)
        p, m = d["capacity"]["processor"], d["capacity"]["memory"]
        self.assertEqual((p["busy_core_hours"], p["idle_core_hours"], p["busy_pct"]), (16.0, 16.0, 50.0))
        self.assertEqual((m["avail_gb_mean"], m["avail_gb_lowest"], m["total_gb"]), (30.0, 10, 64.0))
        self.assertEqual(d["capacity"]["hours_sampled"], 2.0)
        w = d["waits"]
        self.assertEqual((w["waited_jobs"], w["minutes"]), (1, 30.0))
        self.assertEqual(w["by_cause"], {"queue": {"waits": 1, "minutes": 20.0}, "memory": {"waits": 1, "minutes": 10.0}})
        self.assertEqual(w["turn_waits_with_room"]["minutes"], 30.0)
        o = d["outside_load"]
        self.assertEqual((o["inside_core_hours"], o["outside_core_hours"], o["outside_heavy_core_hours"]),
                         (12.2, 3.8, 1.7))
        self.assertEqual((o["bypass_rate"], o["outside_share"]), (0.12, 0.236))
        self.assertEqual(o["ai_runtime_core_hours"], {"ollama": 0.5})        # a name not on the list is dropped
        self.assertEqual(o["unmeasured_booked_job_hours"], 0.5)
        r = d["repeat_work"]
        self.assertEqual((r["groups"], r["repeat_runs"], r["repeat_minutes"], r["groups_passed_twice_or_more"],
                          r["runs_without_commit"]), (1, 1, 10.0, 1, 1))
        self.assertEqual(r["top"][0]["commit"], "abc1234")
        self.assertEqual([(x["id"], x["minutes"]) for x in d["internal_recommendations"]],
                         [("turn_waits_with_room", 30.0), ("idle_hours_with_waiting_jobs", 30.0),
                          ("memory_waits_with_idle_processor", 10.0), ("booked_far_above_use", 10.0)])
        self.assertEqual([x["rank"] for x in d["internal_recommendations"]], [1, 2, 3, 4])
        self.assertIn("3.0 GB-hours", d["internal_recommendations"][3]["measure"])
        self.assertEqual([x["day"] for x in d["machine_days"]], ["2026-12-18"])
        self.assertEqual(d["machine_days"][0]["busy_pct"], 50.0)
        text = json.dumps(d, ensure_ascii=False)
        for ch in ("\u2014", "\u2013"):
            self.assertNotIn(ch, text)

    def test_the_command_reads_the_rollup_file(self):
        rows, hours = fixture()
        with open(sl.machine_files()[0], "w", encoding="utf-8") as f:
            for h in hours:
                f.write(json.dumps(h) + "\n")
        code, out = self.cli("insights", "--days", "300", "--json")
        self.assertEqual(code, 0, out)
        d = json.loads(out)
        self.assertEqual((d["schema"], d["days"], d["capacity"]["hours_sampled"]), (2, 300, 2.0))
        code, out = self.cli("insights")
        self.assertEqual(code, 0, out)
        self.assertIn("heavy load outside Studio Lock's measured jobs", out)
        self.assertNotIn("bypass", out.lower())


class Api(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.server = sl.dashboard_server(sl.config_path(), self.port, TOKEN, {"on": False})
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, route, token=TOKEN, origin=None):
        headers = {"x-studio-token": token} if token else {}
        if origin:
            headers["origin"] = origin
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, route), headers=headers)
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def test_api_insights_needs_the_key(self):
        self.assertEqual(self.get("/api/insights", token=None)[0], 403)
        self.assertEqual(self.get("/api/insights", token="wrong")[0], 403)
        self.assertEqual(self.get("/api/insights", origin="https://example.com")[0], 403)
        self.assertEqual(self.get("/api/insights?days=0")[0], 400)
        self.assertEqual(self.get("/api/insights?days=x")[0], 400)
        code, body = self.get("/api/insights?days=3")
        self.assertEqual(code, 200, body)
        d = json.loads(body)
        self.assertEqual((d["schema"], d["kind"], d["days"]), (2, "studio-lock-insights", 3))


class Export(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_export_carries_the_machine_and_the_insights(self):
        month = sl.now().strftime("%Y-%m")
        h = sl._hour_key(time.time() - 3600)
        if not h.startswith(month):
            self.skipTest("the first hour of a month")
        with open(sl.machine_files()[0], "w", encoding="utf-8") as f:
            f.write(json.dumps({"schema": 1, "hour": h, "samples": 60, "cores": 8, "seconds": 3600,
                                "busy_core_s": 7200, "inside_core_s": 3600, "outside_core_s": 3600,
                                "outside_heavy_core_s": 3600, "runtime_core_s": {}}) + "\n")
        sl.log_event("released", owner="a", job="tests", outcome="ok", held_minutes=5.0,
                     cmd_key="%s: pytest" % os.path.basename(self.home), commit="abc1234def01")
        out = os.path.join(self.home, "x.json")
        code, text = self.cli("export", "--month", month, "--out", out)
        self.assertEqual(code, 0, text)
        d = json.load(open(out, encoding="utf-8"))
        self.assertEqual(d["machine_days"][0]["busy_pct"], 25.0)
        self.assertEqual(d["machine_days"][0]["bypass_rate"], 0.5)
        self.assertEqual(d["insights"]["schema"], 2)
        self.assertEqual(d["insights"]["jobs_finished"], 1)
        self.assertNotIn("\"hour\"", json.dumps(d["machine_days"]))   # whole days only
        self.assertNotIn("abc1234", json.dumps(d))                        # commits stay on this computer


class Commit(Base):
    def git(self, *a, cwd=None):
        return subprocess.run(["git", "-c", "user.name=t", "-c", "user.email=t@example.invalid", "-c",
                               "init.defaultBranch=main"] + list(a), cwd=cwd or self.cwd, capture_output=True,
                              text=True, check=True).stdout.strip()

    def setUp(self):
        super().setUp()
        if not shutil.which("git"):
            self.skipTest("no git")
        self.git("init", "-q")
        self.git("commit", "-q", "--allow-empty", "-m", "one")
        self.head = self.git("rev-parse", "HEAD")

    def test_the_commit_is_read_from_the_git_files(self):
        self.assertEqual(sl.repo_commit(self.cwd), self.head[:12])
        sub = os.path.join(self.cwd, "a", "b")
        os.makedirs(sub)
        self.assertEqual(sl.repo_commit(sub), self.head[:12])
        self.git("pack-refs", "--all")
        self.assertEqual(sl.repo_commit(self.cwd), self.head[:12])
        wt = os.path.join(self.home, "wt")
        self.git("worktree", "add", "-q", "--detach", wt)
        self.assertEqual(sl.repo_commit(wt), self.head[:12])
        bare = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, bare, True)
        self.assertIsNone(sl.repo_commit(bare))

    @unittest.skipUnless(hasattr(os, "mkfifo"), "no named pipes here")
    def test_a_pipe_for_head_never_blocks_a_start(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        os.makedirs(os.path.join(d, ".git"))
        os.mkfifo(os.path.join(d, ".git", "HEAD"))
        got = []
        t = threading.Thread(target=lambda: got.append(sl.repo_commit(d)), daemon=True)
        t.start()
        t.join(5)
        self.assertEqual(got, [None])

    def test_a_finished_run_carries_its_commit(self):
        code, out = self.cli("run", "--owner", "a", "--job", "j", "--minutes", "1", "--", sys.executable, "-c", "pass")
        self.assertEqual(code, 0, out)
        rows = [json.loads(x) for x in open(os.path.join(self.home, "history.jsonl"), encoding="utf-8")]
        rel = [r for r in rows if r.get("kind") == "released"]
        self.assertEqual(rel[-1]["commit"], self.head[:12])


class PublicNumbers(unittest.TestCase):
    """tools/public_numbers.py: the rollup adds whole-day totals, and only the allow-listed ones."""

    def test_the_rollup_adds_daily_totals_on_the_allow_list(self):
        d = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, d, True)
        hist, roll = os.path.join(d, "h.jsonl"), os.path.join(d, "machine-hours.jsonl")
        with open(hist, "w", encoding="utf-8") as f:
            f.write(json.dumps({"kind": "released", "time": "2026-12-17T10:00:00-05:00", "app": "secret app",
                                "outcome": "ok", "cpu_seconds": 3600}) + "\n")
        with open(roll, "w", encoding="utf-8") as f:
            for hr, busy, ins, out, heavy in (("09", 14400, 3600, 10800, 7200), ("10", 0, 0, 0, 0)):
                f.write(json.dumps({"schema": 1, "hour": "2026-12-17T%s:00-05:00" % hr, "cores": 8, "seconds": 3600,
                                    "busy_core_s": busy, "inside_core_s": ins, "outside_core_s": out,
                                    "outside_heavy_core_s": heavy, "runtime_core_s": {"ollama": 5},
                                    "mem_avail_gb": [1, 2, 3, 4]}) + "\n")
            f.write(json.dumps({"schema": 1, "hour": "2026-12-17T09:00-05:00", "cores": 8, "seconds": 3600,
                                "busy_core_s": 14400, "inside_core_s": 3600, "outside_core_s": 10800,
                                "outside_heavy_core_s": 7200}) + "\n")   # an hour written twice counts once
        with open(os.path.join(d, "machine.json"), "w", encoding="utf-8") as f:
            json.dump({"cores": 8}, f)
        tool = os.path.join(HERE, "..", "tools", "public_numbers.py")
        r = subprocess.run([sys.executable, tool, "--history", hist, "--names", os.path.join(d, "names.json"),
                            "--machine", os.path.join(d, "machine.json"), "--out", os.path.join(d, "out"), "--days",
                            "1", "--to", "2026-12-17", "--rollup", roll], capture_output=True, text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        doc = json.load(open(os.path.join(d, "out", "latest.json"), encoding="utf-8"))
        day = doc["daily"][0]
        self.assertEqual((day["machine_hours_sampled"], day["machine_busy_pct"], day["outside_share"],
                          day["bypass_rate"]), (2.0, 25.0, 0.75, 0.667))
        text = json.dumps(doc)
        for leak in ("ollama", "mem_avail", "secret app", "T09"):
            self.assertNotIn(leak, text)


if __name__ == "__main__":
    unittest.main()
