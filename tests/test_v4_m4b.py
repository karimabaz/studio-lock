"""Studio Lock 4, milestone 4b (observe until, the open tool catalog, leak report and clean timing, disk, graphics
memory). Run: python -m unittest discover tests. Each test uses a throwaway folder and pins the machine's size and
load. No test installs a service or runs a real unload command."""
import datetime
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
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402,F401
from test_v4_m4 import Jobs  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


def audit_rows(home):
    try:
        with open(os.path.join(home + "-private", "audit.jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f]
    except OSError:
        return []


class ObserveUntil(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def settings(self, **s):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": s})

    def test_until_parses_hours_days_and_dates(self):
        t = sl.parse_time(sl.parse_until("72h"))
        self.assertAlmostEqual((t - sl.now()).total_seconds() / 3600, 72, delta=0.1)
        t = sl.parse_time(sl.parse_until("3d"))
        self.assertAlmostEqual((t - sl.now()).total_seconds() / 3600, 72, delta=0.1)
        ahead = (sl.now() + datetime.timedelta(days=2)).strftime("%Y-%m-%dT09:00")
        self.assertTrue(sl.parse_until(ahead).startswith(ahead))
        for bad in ("yesterday", "2001-01-01", "0", "1000d"):
            with self.assertRaises(ValueError):
                sl.parse_until(bad)

    def test_observes_until_then_goes_live_by_itself_and_writes_the_switch_down_once(self):
        self.settings(observe="until", observe_until=sl.iso(sl.now() + datetime.timedelta(hours=1)))
        self.assertTrue(sl.observing({}))
        code, out = self.cli("status")
        self.assertIn("It acts by itself from", out)
        self.settings(observe="until", observe_until=sl.iso(sl.now() - datetime.timedelta(minutes=1)))
        self.assertFalse(sl.observing({}))
        self.assertFalse(sl.observing({}))
        rows = [r for r in audit_rows(self.home) if r["action"] == "observe"]
        self.assertEqual(len(rows), 1, rows)                          # written down once, by whoever saw it first
        self.assertIn("ended as planned", rows[0]["what"])

    def test_only_the_persons_signed_setting_counts_never_the_config(self):
        later = sl.iso(sl.now() + datetime.timedelta(hours=5))
        self.assertFalse(sl.observing({"observe_until": later}))      # an agent can write the config file
        self.assertFalse(sl.observing({"observe": True}))
        self.assertIsNone(sl.observe_until({"observe_until": later}))
        self.settings(observe="on")
        self.assertTrue(sl.observing({}))
        self.settings(observe="until", observe_until=later)
        self.assertTrue(sl.observing({}))

    def test_the_command_is_the_persons(self):
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            self.assertEqual(sl.setting_command("observe", "until", sl.parse_until("2h")), 0)
        self.assertTrue(sl.observing({}))
        self.assertIn("observe becomes until", json.dumps(audit_rows(self.home)))
        code, out = self.cli("observe", "until")
        self.assertEqual(code, 2, out)                                # until needs a time
        code, out = self.cli("observe", "until", "3d")
        self.assertEqual(code, 1, out)                                # not at the person's own terminal: refused


class Catalog(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)

    def test_the_built_in_catalog_names_tools_and_their_kind(self):
        names = {t["name"] for t in sl.tools()}
        for n in ("ollama", "lm-studio", "llama-cpp", "vllm", "mlx", "koboldcpp", "text-generation-webui", "jan",
                  "gpt4all", "localai", "comfyui", "sd-webui", "invokeai", "fooocus", "sdnext", "whisper-cpp",
                  "faster-whisper", "kokoro", "chatterbox", "xtts", "piper", "rvc", "audiocraft", "blender", "trellis",
                  "hunyuan3d", "triposr", "ffmpeg", "handbrake", "resolve", "obs", "godot", "unity", "unreal", "gradle",
                  "xcode", "docker", "wsl"):
            self.assertIn(n, names)
        for t in sl.tools():
            self.assertIn(t["category"], sl.TOOL_CATEGORIES)
            for k in t["knobs"]:
                self.assertRegex(k, sl.KNOB_OK)
        self.assertEqual(sl.tool_of("/usr/local/bin/ollama serve")["friendly"], "Ollama")
        self.assertEqual(sl.tool_of("C:\\Apps\\Godot_v4.3-stable_win64.exe")["name"], "godot")
        self.assertEqual(sl.tool_of("python main.py --listen", ports=[8188])["name"], "comfyui")   # by its port
        self.assertIsNone(sl.tool_of("python main.py"))                # unknown programs are just measured
        self.assertEqual(sl.infer_type(["koboldcpp", "--model", "x.gguf"]), "ai")
        self.assertEqual(sl.infer_type(["HandBrakeCLI", "-i", "a.mkv"]), "render")
        self.assertIn("OMP_NUM_THREADS", sl.width_vars())              # the M4a width table lives here now
        self.assertEqual("VECLIB_MAXIMUM_THREADS" in sl.width_vars(), sys.platform == "darwin")

    def test_a_catalog_file_beside_the_config_extends_it_safely(self):
        sl.write_json(sl.private_file("catalog.json", os.path.join(self.home, "catalog.json")), {"tools": [
            {"name": "mytool", "friendly": "My Tool", "category": "llm", "programs": ["mytool"], "ports": [7001],
             "knobs": ["MYTOOL_THREADS", "PATH", "LD_PRELOAD"], "list": ["mytool", "ps"],
             "unload": ["rm", "-rf", "x"]},
            {"name": "ollama", "friendly": "Ollama (ours)"},
            {"programs": "no name: skipped"}]})
        t = {x["name"]: x for x in sl.tools()}
        self.assertEqual(t["mytool"]["knobs"], ["MYTOOL_THREADS"])     # only worker counts
        self.assertIsNone(t["mytool"]["unload"])                       # commands only from the built-in table
        self.assertIsNone(t["mytool"]["list"])
        self.assertEqual(t["ollama"]["friendly"], "Ollama (ours)")
        self.assertEqual(t["ollama"]["unload"], ["ollama", "stop", "{model}"])   # the rest kept
        self.assertEqual(sl.tool_of("mytool serve")["name"], "mytool")
        code, out = self.cli("run", "--owner", "a", "--", *self.py(
            "import os; print('SEEN', os.environ.get('MYTOOL_THREADS'))"))
        self.assertIn("SEEN 16", out)                                  # its knob gets the job's width (all cores)

    def relief(self, inflight=False, obs=False, cmd="ollama serve"):
        t = {4242: [1, 4242, 3.0, cmd, 5.0]}
        st = {"relief_cpu": {"ollama": [[5.0, time.time() - 40]], "lm-studio": [[5.0, time.time() - 40]]}}
        calls = []

        def run(c, **k):
            calls.append(list(c))
            return subprocess.CompletedProcess(c, 0, "NAME ID SIZE\nllama3:8b abc 5 GB\n", "")
        with mock.patch.object(sl, "tcp_info", lambda pids: {4242: {"listen": [11434], "conn": 0}}), \
                mock.patch.object(sl, "tree_cpu", lambda t, pids: 5.0), \
                mock.patch.object(sl, "conn_on_ports", lambda ports: inflight), \
                mock.patch.object(sl, "exe", lambda x: "/bin/" + x), \
                mock.patch.object(sl, "avail_mb", lambda: (None, None)), \
                mock.patch.object(sl.subprocess, "run", run):               # (the memory reading is not a relief call)
            sl._relief(t, {"holds": [], "queue": []}, st, obs, time.time())
        return calls

    def test_relief_unloads_only_an_idle_server_through_its_own_command(self):
        self.assertEqual(self.relief(), [["/bin/ollama", "ps"], ["/bin/ollama", "stop", "llama3:8b"]])
        self.assertEqual(self.relief(inflight=True), [])               # a request in flight: left alone
        self.assertEqual(self.relief(inflight=None), [])               # can't tell: left alone
        self.assertEqual(self.relief(obs=True), [])                    # observe-only: written down, nothing run
        rows = audit_rows(self.home)
        self.assertEqual([(r["action"], r["done"]) for r in rows], [("relief", True), ("relief", False)])
        self.assertEqual(self.relief(cmd="LM Studio"), [["/bin/lms", "unload", "--all"]])

    def test_the_guard_asks_for_relief_only_after_a_quiet_half_minute_and_outside_its_lock(self):
        st, t0 = {}, time.time()
        t = {4242: [1, 4242, 3.0, "ollama serve", 5.0]}
        p = mock.patch.object(sl, "tree_cpu", lambda t, pids: 5.0)       # Windows reads real processes' times
        p.start()
        self.addCleanup(p.stop)
        sl._relief_sample(t, st, t0)
        self.assertFalse(any(v and t0 + 5 - v[0][1] >= sl.RELIEF_QUIET_SECONDS for v in st["relief_cpu"].values()))
        sl._relief_sample(t, st, t0 + 31)
        self.assertEqual(st["relief_cpu"]["ollama"], [[5.0, t0], [5.0, t0 + 31]])
        spawned = []
        with mock.patch.object(sl, "spawn_relief", lambda: spawned.append(1)):
            sl._RELIEF["due"] = True
            sl.guard_tick(force=True)
        self.assertEqual(spawned, [1])                                 # after the guard's lock is let go


LOCKER = ("import os, sys\nsys.path.insert(0, sys.argv[1])\nimport studio_lock as sl\nf = sys.argv[2]\n"
          "for _ in range(int(sys.argv[3])):\n    with sl.BoardLock(f + '.lock', wait=60):\n"
          "        n = int(open(f).read()) if os.path.exists(f) else 0\n"
          "        open(f + '.tmp', 'w').write(str(n + 1))\n        sl.replace_retry(f + '.tmp', f)\n")


class BoardLockSafety(Base):
    """Review of M4a, blocker 1: a lock that changed hands is never taken away, and a release retries on Windows."""
    def setUp(self):
        super().setUp()
        self.in_home()
        self.lock = os.path.join(self.home, "x.lock")

    def write(self, text):
        with open(self.lock, "w") as f:
            f.write(text)

    def test_a_breaker_never_takes_a_lock_that_changed_hands(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        self.write("%d stale" % dead.pid)                            # B reads this stale lock...
        live = "%d live" % os.getpid()
        self.write(live)                                             # ...but E broke it and took the lock
        self.assertFalse(sl.BoardLock(self.lock)._take_aside("%d stale" % dead.pid))
        with open(self.lock) as f:
            self.assertEqual(f.read(), live)                         # E keeps it
        self.write("%d stale" % dead.pid)
        with sl.BoardLock(self.lock, wait=5):                        # a really stale one is broken
            pass
        self.assertFalse(os.path.exists(self.lock))
        self.assertFalse(os.path.exists(self.lock + ".break"))

    def test_a_release_retries_a_rename_that_fails_for_a_moment(self):
        real, fails = os.rename, [2]

        def flaky(a, b):
            if fails[0]:
                fails[0] -= 1
                raise PermissionError("open elsewhere")
            return real(a, b)
        bl = sl.BoardLock(self.lock, wait=5)
        bl.__enter__()
        with mock.patch.object(sl.os, "rename", flaky):
            bl.__exit__(None, None, None)
        self.assertFalse(os.path.exists(self.lock))

    def test_many_processes_never_hold_it_together(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        self.write("%d stale" % dead.pid)
        f = os.path.join(self.home, "count")
        ps = [subprocess.Popen([sys.executable, "-c", LOCKER, os.path.dirname(SCRIPT), f, "25"]) for _ in range(6)]
        for p in ps:
            self.assertEqual(p.wait(120), 0)
        with open(f) as x:
            self.assertEqual(int(x.read()), 150)                     # no increment lost: never two holders


class WindowsParents(unittest.TestCase):
    """Review of M4a, blocker 2: Windows reuses process ids and never reparents orphans."""
    def test_a_child_counts_only_if_it_started_after_its_parent(self):
        t = {10: [1, None, 0.1, "job.exe"], 11: [10, None, 0.1, "worker.exe"], 50: [10, None, 0.3, "explorer.exe"],
             51: [50, None, 0.1, "app.exe"], 12: [10, None, 0.1, "locked.exe"]}
        starts = {10: 1000, 11: 1001, 50: 5, 51: 6, 12: None}     # explorer started long before pid 10 was reused
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "pid_start", starts.get):
            self.assertEqual(sl.subtree(t, 10), {10, 11})
        with mock.patch.object(sl, "IS_WIN", False):
            self.assertEqual(sl.subtree(t, 10), {10, 11, 12, 50, 51})   # POSIX reparents orphans: no reuse there

    def test_on_windows_a_job_is_what_its_job_object_holds(self):
        t = {10: [1, None, 0.1, "job.exe"], 11: [10, None, 0.1, "w.exe"], 50: [10, None, 0.3, "explorer.exe"]}
        h = {"job_pid": 10, "job_pid_start": 1000, "job_token": "0123456789abcdef"}
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "pid_start", lambda p: 1000), \
                mock.patch.object(sl, "_win_job_object_pids", lambda token: [10, 11]), \
                mock.patch.object(sl, "marked", lambda pids, token: set(pids)):
            self.assertEqual(set(sl.job_pids(h, t)), {10, 11})


class EmptyProcessList(Base):
    """Review of M4a, blocker 3: a process list that can't be read never makes a paused job look ended."""
    def test_paused_items_are_kept_and_nothing_changes(self):
        self.in_home()
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        item = {"hold": "h1", "owner": "a", "job": "tests", "kind": "memory", "why": "x", "time": sl.iso(),
                "host": socket.gethostname(), "procs": [[child.pid, sl.pid_start(child.pid), None]]}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [item]})
        self.assertFalse(sl.item_ended(item, {}))                     # alive: never ended, whatever the list says
        with mock.patch.object(sl, "proc_table", lambda: {}), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=40,total=64"}):
            sl.guard_tick(force=True)
        with open(os.path.join(self.home, "paused.json")) as f:
            self.assertEqual(len(json.load(f)["items"]), 1)
        child.kill()
        child.wait()
        self.assertTrue(sl.item_ended(item, {}))


class LockdownIsFinal(Base):
    """Review of M4a, should-fix 4: while the glass is broken nothing joins the line and nothing starts."""
    def setUp(self):
        super().setUp()
        self.in_home()
        sl.write_json(sl.person_path("lockdown.json"), {"since": sl.iso(), "by": "the person"})

    def test_nobody_queues_or_waits_and_a_stopped_ticket_stays_stopped(self):
        t0 = time.time()
        code, out = self.cli("run", "--owner", "a", "--wait", "5", "--", *self.py("print('RAN')"))
        self.assertEqual(code, 75, out)
        self.assertNotIn("RAN", out)
        self.assertLess(time.time() - t0, 30)                         # final at once, no waiting
        self.assertEqual(self.read_board()["queue"] if os.path.exists(os.path.join(self.home, "board.json"))
                         else [], [])
        ok, why = sl.try_book({"resources": {}}, "a", "j", 5, os.getpid(), "test", [], {"cpu": 1, "mem_gb": 1,
                                                                                        "gpu": False, "source": "x"},
                              "run")
        self.assertFalse(ok)
        self.assertIn("broke the glass", why)
        sl.write_json(os.path.join(self.home, "tickets", "t00000001.json"), {"id": "t00000001", "state": "stopped",
                                                                              "why": "stopped by the person"})
        sl.save_ticket({"id": "t00000001", "state": "waiting", "why": "old copy"})
        self.assertEqual(self.ticket("t00000001")["state"], "stopped")   # an old copy never writes it back


class GuardOnlyWhenItHelps(Jobs):
    """Review of M4a, should-fix 6: pause only a growing job, one at a time, never for the commit limit alone, and a
    job paused again waits longer to resume."""
    def test_a_job_that_isnt_growing_is_never_paused(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20, trees={})
        sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))

    def test_one_pause_then_wait_for_its_effect(self):
        jobs = [self.job(), self.job()]
        self.board(holds=[h for _, _, h in jobs])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        sl.guard_tick(force=True)
        self.seed(level="critical", bucket=20, last_pause=time.time() - 5,
                  pauses=sl._read_json(os.path.join(self.home, "guard.json"))["pauses"])
        sl.guard_tick(force=True)
        self.assertEqual(sum(1 for _, _, h in jobs if sl.paused_item(h["id"])), 1)

    def test_the_commit_limit_alone_only_holds_new_starts(self):
        st = {}
        with mock.patch.object(sl, "IS_WIN", True):
            level, why = sl.pressure_level({"pressure": "critical", "commit_free_gb": 0.5}, st, time.time())
        self.assertEqual((level, why), ("critical", sl.COMMIT_WHY))
        p, f, h = self.job()
        self.board(holds=[h])
        self.seed(level="critical", bucket=10)
        with mock.patch.object(sl, "pressure_level", lambda ms, st, t: ("critical", sl.COMMIT_WHY)):
            for _ in range(3):
                sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))
        self.assertIn("commit limit", sl.guard_hold() or "")

    def test_every_commit_reason_names_its_numbers(self):
        """Live finding, Dec 18: 125 waits said only "the commit limit is nearly full". Each names commit used, the
        limit and the mark that triggered it."""
        self.live("cpu=10,avail=40,total=64,pressure=warning,commit_free=5.8,commit_used=58.2,commit_limit=64")
        ms = sl.guard_memory()
        self.assertEqual((ms["commit_used_gb"], ms["commit_limit_gb"]), (58.2, 64.0))
        with mock.patch.object(sl, "IS_WIN", True):
            level, why = sl.pressure_level(ms, {}, time.time())
            self.assertEqual(level, "tight")
            for part in ("the commit limit is nearly full", "58.2 GB", "64.0 GB", "90.9%", "85%"):
                self.assertIn(part, why)
            crit = dict(ms, pressure="critical", commit_used_gb=62.0, commit_free_gb=2.0)
            level, cwhy = sl.pressure_level(crit, {}, time.time())
            self.assertEqual(level, "critical")
            for part in (sl.COMMIT_WHY, "62.0 GB", "64.0 GB", "96.9%", "95%"):
                self.assertIn(part, cwhy)
            _, plain = sl.pressure_level({"pressure": "warning", "commit_free_gb": 6.0, "commit_limit_gb": 64.0},
                                         {}, time.time())
            self.assertIn("58.0 GB of a 64.0 GB commit limit used", plain)    # used from the free and the limit
        self.assertTrue(sl.commit_why(why) and sl.commit_why(cwhy))
        self.assertFalse(sl.commit_why(cwhy + "; only 1.0 GB of 64 GB free"))
        p, f, h = self.job()                            # still commit only: new starts held, nothing paused
        self.board(holds=[h])
        self.seed(level="critical", bucket=10)
        with mock.patch.object(sl, "pressure_level", lambda ms, st, t: ("critical", cwhy)):
            for _ in range(3):
                sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))
        held = sl.guard_hold() or ""
        for part in ("the memory guard holds new starts", "62.0 GB", "64.0 GB", "95%"):
            self.assertIn(part, held)

    def test_paused_again_waits_longer_to_resume(self):
        p, f, h = self.job()
        self.board(holds=[h])
        item = {"hold": h["id"], "owner": "a", "job": "tests", "kind": "memory", "why": "x", "time": sl.iso(),
                "host": socket.gethostname(), "n": 3, "procs": [[p.pid, sl.pid_start(p.pid), None]]}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [item]})
        self.live("cpu=10,avail=40,total=64")
        self.seed(level="normal", normal_since=time.time() - 40)
        sl.guard_tick(force=True)
        self.assertTrue(sl.paused_item(h["id"]))                      # the third pause: 2 minutes of normal first
        self.seed(level="normal", normal_since=time.time() - 130)
        sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))


class WidthLeavesHowJobsRun(Base):
    """Review of M4a, should-fix 7: right-sizing never makes a serial build parallel or overrides a project's own."""
    def test_only_parallel_tools_join_the_jobserver_and_without_a_j(self):
        self.assertTrue(sl.jobserver_fits(["ninja", "-C", "out"]))
        self.assertTrue(sl.jobserver_fits(["/usr/bin/cargo", "build"]))
        self.assertTrue(sl.jobserver_fits(["cmake", "--build", "b"]))
        for cmd in (["make"], ["make", "all"], ["cmake", "-S", "."], ["sh", "-c", "make"], []):
            self.assertFalse(sl.jobserver_fits(cmd), cmd)
        self.in_home()
        with mock.patch.object(sl, "make_ok", lambda: True), mock.patch.object(sl, "jobserver_lease", lambda n: {
                "flags": " --jobserver-auth=fifo:/x", "tokens": 3}):
            w = sl.job_width({}, {"owner": "a"}, ["make"])
            self.assertNotIn("MAKEFLAGS", w["vars"])
            w = sl.job_width({}, {"owner": "a"}, ["ninja"])
            self.assertEqual(w["vars"]["MAKEFLAGS"], " --jobserver-auth=fifo:/x")

    def test_a_cargo_config_that_sets_jobs_wins(self):
        self.in_home()
        os.makedirs(os.path.join(self.cwd, ".cargo"))
        with open(os.path.join(self.cwd, ".cargo", "config.toml"), "w") as f:
            f.write("[build]\njobs = 2\n")
        self.assertTrue(sl.cargo_sets_jobs(self.cwd))
        code, out = self.cli("run", "--owner", "a", "--", *self.py(
            "import os; print('SEEN', os.environ.get('CARGO_BUILD_JOBS'), os.environ.get('OMP_NUM_THREADS'))"),
            env={"PATH": ""})
        self.assertIn("SEEN None 16", out)                             # 16 cores, none kept (Dec 17)


class ServiceRestarts(Base):
    """Review of M4a, should-fix 8 and 13: a service restarted on new code keeps running; one started on a file that
    is no longer Studio Lock 4 exits 0 quietly (no restart loop after a revert)."""
    def test_the_restarted_service_is_still_the_service(self):
        me = os.getpid()
        sl.write_json(os.path.join(self.home, "service.json"), {"pid": me, "start": sl.pid_start(me),
                                                                 "host": socket.gethostname(), "beat": sl.iso()})
        code, out = self.cli("service", "run", "--seconds", "1")
        self.assertIn("already runs", out)
        code, out = self.cli("service", "run", "--seconds", "1", env={"STUDIO_LOCK_SERVICE_PID": str(me)})
        self.assertEqual(code, 0, out)
        self.assertIn("the service runs", out)

    def test_the_service_line_runs_only_studio_lock_4(self):
        plan = sl.service_plan(os.path.join(self.home, "e.json"))
        self.assertIn("runpy", plan["text"])
        old = os.path.join(self.home, "v3.py")
        with open(old, "w") as f:
            f.write("import sys\nsys.exit(2)\n")
        for p in (old, os.path.join(self.home, "gone.py")):
            r = subprocess.run([sys.executable, "-c", sl.SERVICE_BOOT, p, "service", "run"], capture_output=True)
            self.assertEqual(r.returncode, 0)
        r = subprocess.run([sys.executable, "-c", sl.SERVICE_BOOT, SCRIPT, "--version"], capture_output=True,
                           text=True)
        self.assertIn(sl.__version__, r.stdout)


class KitAndWslInBreakGlass(Base):
    """Review of M4a, should-fix 9 and 10."""
    def test_the_kits_owner_file_is_remembered_beside_the_board(self):
        self.in_home()
        kit = os.path.join(self.home, "kit", "studio_owner.json")
        os.makedirs(os.path.dirname(kit))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_OWNER_FILE": kit}):
            self.assertIn(kit, sl.mode_files())
            sl.remember_owner_file()                                  # after the person confirmed a command
        os.environ.pop("STUDIO_LOCK_OWNER_FILE", None)
        self.assertIn(kit, sl.mode_files())                           # a shell without the variable still reaches it
        sl.set_mode("paused", by="test")
        with open(kit) as f:
            self.assertEqual(json.load(f)["mode"], "paused")
        other = os.path.join(self.home, "notes.json")
        sl.write_json(other, {"mine": 1})
        sl.write_json(sl.person_path("owner-file.json"), {"path": other})
        self.assertNotIn(other, sl.mode_files())                      # never a file that isn't a mode file

    def test_wsl_jobs_are_named_not_stopped(self):
        self.board(holds=[self.hold(4, id="w1", owner="wsl-agent", job="tests in wsl", via="run", stand_in=True)])
        self.in_home()
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            from io import StringIO
            with mock.patch("sys.stdout", new_callable=StringIO) as out:
                sl.break_glass()
        self.assertIn("1 WSL job: its booking ended; the job itself keeps running in WSL until you stop it there",
                      out.getvalue())
        self.assertIn("tests in wsl", out.getvalue())
        os.remove(sl.person_path("lockdown.json"))


class UrgentPausesOnlyWhenItWouldStart(Jobs):
    """Review of M4a, should-fix 11: nothing is paused for urgent work that still couldn't start."""
    def setUp(self):
        super().setUp()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        self.cfg = sl.load_config(os.path.join(self.home, "config.json"))

    def test_no_pause_when_something_else_still_holds_it_back(self):
        p, f, h = self.job(pausable=True, mem_gb=30)
        self.board(holds=[h])
        self.live("cpu=10,avail=40,total=64,commit=10")               # the commit limit holds it too: pausing
        c = {"cpu": 4, "mem_gb": 30, "gpu": False, "source": "given"}   # never lowers the commit charge
        with mock.patch.object(sl, "swap_ok", lambda: True):
            ok, got = sl.try_book(self.cfg, "vip", "release", 20, os.getpid(), "build", [], c, "claim")
        self.assertFalse(ok)
        self.assertIn("of the commit limit free", got)
        self.assertIsNone(sl.paused_item(h["id"]))                    # pausing alone wouldn't let it start
        self.assertTrue(self.moving(f))


class RevertCheck(Base):
    """Review of M4a, should-fix 13: what must be done before swapping back to v3, listed exactly."""
    def test_lists_what_v3_cant_undo(self):
        env = {"XDG_CONFIG_HOME": os.path.join(self.home, "xdg"), "HOME": self.home}
        code, out = self.cli("revert-check", env=env)
        self.assertEqual(code, 0, out)
        self.assertIn("nothing to do", out)
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [{"hold": "h9", "owner": "a", "job": "j",
                                                                          "kind": "memory", "procs": [[1, 1, None]]}]})
        sl.write_json(self.private("lockdown.json"), {"since": sl.iso()})
        code, out = self.cli("revert-check", env=env)
        self.assertEqual(code, 1, out)
        self.assertIn("guard resume h9", out)
        self.assertIn("studio_lock restore", out)


class ReviewNits(Jobs):
    def test_restore_brings_back_the_persons_own_mode(self):
        sl.set_mode("using", hours=2, by="test")
        self.board()
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            from io import StringIO
            with mock.patch("sys.stdout", new_callable=StringIO):
                sl.break_glass()
                self.assertEqual(sl.mode_now()["mode"], "paused")
                sl.restore()
        self.assertEqual(sl.mode_now()["mode"], "using")

    def test_a_ticket_never_gets_a_second_booking(self):
        h = self.hold(2, id="tk1", owner="a", job="j", ticket="t00000abc")
        self.board(holds=[h])
        ok, got = sl.try_book({"resources": {}}, "a", "j", 5, os.getpid(), "test", [], {
            "cpu": 1, "mem_gb": 1, "gpu": False, "source": "x"}, "ticket", extra={"ticket": "t00000abc"})
        self.assertTrue(ok)
        self.assertEqual(got["id"], "tk1")
        self.assertEqual(len(self.read_board()["holds"]), 1)

    def test_back_to_auto_resumes_what_waited_for_the_person(self):
        p, f, h = self.job()
        self.board(holds=[h])
        item = {"hold": h["id"], "owner": "a", "job": "tests", "kind": "memory", "why": "x", "time": sl.iso(),
                "ask": True, "host": socket.gethostname(), "procs": [[p.pid, sl.pid_start(p.pid), None]]}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [item]})
        self.live("cpu=10,avail=40,total=64")
        self.seed(level="normal", normal_since=time.time() - 40)
        sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))                    # guard is auto: no longer waits for the person

    def test_build_daemons_are_known(self):
        for text in ("VBCSCompiler.exe", "dotnet MSBuild.dll /nologo /nodemode:1 /nodeReuse:true", "sccache"):
            self.assertTrue(sl.daemon_name(text), text)


class LeaksAndTiming(Base):
    """Scope items 4 and 10 (light): the leak report and the clean-timing tag."""
    def test_the_leak_report_lists_known_leftovers_and_stops_nothing(self):
        self.in_home()
        sl._TOOLS.clear()
        t = {50: [1, 50, 0.01, "bash", 0], 100: [50, 100, 0.2, "node /x/@anthropic-ai/claude-code/cli.js", 0],
             101: [100, 100, 0.3, "node", 0], 102: [101, 100, 0.1, "esbuild", 0],
             200: [1, 200, 2.0, "ollama", 0], 300: [100, 300, 0.5, "chrome", 0], 301: [300, 300, 0.4, "chrome", 0],
             400: [1, 400, 0.2, "codex", 0], 500: [1, 500, 0.3, "/Applications/Claude.app/Contents/MacOS/Claude", 0]}
        net = {101: {"listen": [5173], "conn": 0}, 200: {"listen": [11434], "conn": 0}}
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl, "tcp_info", lambda pids: {
                p: v for p, v in net.items() if p in pids}), mock.patch.object(sl, "full_command", lambda p: ""):
            got = {x["class"]: x for x in sl.leaks(t)}
        self.assertEqual(sorted(got), ["browser", "dev server", "idle model server", "session"])
        self.assertEqual((got["dev server"]["pid"], got["dev server"]["memory_gb"]), (101, 0.4))
        self.assertIn("5173", got["dev server"]["what"])
        self.assertIn("ollama stop MODEL", got["idle model server"]["note"])
        self.assertEqual((got["browser"]["pid"], got["browser"]["memory_gb"]), (300, 0.9))
        self.assertEqual(got["session"]["pid"], 400)                   # the desktop app is not a lost session
        net[200]["conn"] = 1
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl, "tcp_info", lambda pids: {
                p: v for p, v in net.items() if p in pids}), mock.patch.object(sl, "full_command", lambda p: ""):
            self.assertNotIn("idle model server", {x["class"] for x in sl.leaks(t)})   # it serves a request now

    def test_each_run_is_tagged_clean_or_disturbed(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_CORES": "16"}):
            self.assertEqual(sl.mark_timing({"neighbor_cores": 1.0}, {})["timing"], "clean")
            r = sl.mark_timing({"neighbor_cores": 6.0}, {})
            self.assertEqual(r["timing"], "disturbed")
            self.assertIn("38%", r["timing_why"])
            self.assertEqual(sl.mark_timing({"disturbed": "paused"}, {})["timing"], "disturbed")
            self.assertEqual(sl.mark_timing({}, {}, [{"gpu": True}])["timing_why"], "another graphics job ran beside it")
        code, out = self.cli("run", "--owner", "a", "--json", "--", *self.py("print('hi')"))
        rows = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
        fin = [r for r in rows if r.get("state") == "finished"][0]
        self.assertIn(fin["timing"], ("clean", "disturbed"))
        with open(os.path.join(self.home, "history.jsonl")) as f:
            rel = [json.loads(x) for x in f if '"released"' in x][-1]
        self.assertEqual(rel["timing"], fin["timing"])

    def test_learned_run_times_prefer_clean_runs(self):
        self.in_home()
        for mins, timing in ((1, "clean"), (1.2, "clean"), (1.1, "clean"), (9, "disturbed"), (9, "disturbed")):
            sl.log_event("released", owner="a", type="test", job="t", job_key="t", held_minutes=mins,
                         peak_mem_gb=1.0, avg_cores=1, timing=timing)
        got = sl.learned_v4("a", "test", "t", None)
        self.assertEqual(got["minutes"], 1.1)


class Disk(Base):
    """Scope item 19: free space is a hard limit, disk growth is learned, disk activity is a soft gate, and the
    disk report never deletes anything."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def fake(self, text):
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_DISK": text})
        p.start()
        self.addCleanup(p.stop)

    def test_a_job_that_would_fill_the_drive_waits(self):
        self.fake("free=12,total=100")                                # 5 GB stays free (the larger of 5 GB, 5%)
        b = {"holds": []}
        self.assertIsNone(sl.disk_refusal({}, b, {"disk_gb": 6}))
        self.assertIn("not enough free disk space", sl.disk_refusal({}, b, {"disk_gb": 8}))
        self.assertIsNone(sl.disk_refusal({}, b, {"disk_gb": 0}))     # nothing learned: never held for disk
        b = {"holds": [{"disk_vol": "fake", "disk_gb": 4, "disk_free0": 13, "host": socket.gethostname()}]}
        why = sl.disk_refusal({}, b, {"disk_gb": 6})                  # 3 of its 4 GB not used yet
        self.assertIn("3.0 GB of it expected by running jobs", why)
        self.assertIsNone(sl.disk_refusal({"disk_floor_gb": 1}, b, {"disk_gb": 6}))

    def test_disk_growth_is_learned_only_from_runs_with_the_drive_to_themselves(self):
        for gb, shared in ((2.0, False), (9.0, True), (2.5, False)):
            sl.log_event("released", owner="a", type="build", job="b", job_key="b", held_minutes=1, peak_mem_gb=1,
                         avg_cores=1, disk_gb=gb, disk_shared=shared or None)
        self.assertEqual(sl.learned_disk("a", "build", "b", None), (2.7, "the 90th percentile of 2 runs"))
        self.fake("free=7,total=100")
        code, out = self.cli("run", "--owner", "a", "--job", "b", "--type", "build", "--", *self.py("print('RAN')"),
                             env={"STUDIO_LOCK_FAKE_DISK": "free=7,total=100"})
        self.assertEqual(code, 75, out)
        self.assertIn("not enough free disk space", out)
        self.assertNotIn("RAN", out)

    def test_the_sampler_measures_the_drop_and_notices_a_shared_drive(self):
        self.fake("free=100,total=500")
        sm = sl.Sampler(["x"])
        sm.hold = "me"
        os.environ["STUDIO_LOCK_FAKE_DISK"] = "free=96.5,total=500"
        sm.disk_sample()
        os.environ["STUDIO_LOCK_FAKE_DISK"] = "free=99,total=500"    # temporary files cleaned up: the peak counts
        sm.disk_sample()
        self.assertEqual(sm.disk_grew(), 3.5)
        self.assertFalse(sm.disk_shared)
        self.board(holds=[self.hold(1, id="other", disk_vol="fake")])
        sm.disk_sample()
        self.assertTrue(sm.disk_shared)

    def test_a_very_busy_disk_holds_heavy_jobs_only(self):
        env = {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=40,gpu=0,disk=99,idle=900"}
        code, out = self.cli("run", "--owner", "a", "--type", "build", "--", *self.py("print('RAN')"), env=env)
        self.assertEqual(code, 0, out)                                # away: a busy disk is no reason (Dec 17)
        os.remove(os.path.join(self.home, "presence.json"))
        env = {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=40,gpu=0,disk=99,idle=0"}   # the person is at the computer
        code, out = self.cli("run", "--owner", "a", "--type", "build", "--", *self.py("print('RAN')"), env=env)
        self.assertEqual(code, 75, out)
        self.assertIn("the disk is very busy", out)
        code, out = self.cli("run", "--owner", "a", "--cpu", "1", "--mem", "1", "--", *self.py("print('RAN')"),
                             env=env)
        self.assertIn("RAN", out)                                     # a light job still runs
        self.assertIsNotNone(sl.disk_busy_refusal({"psi": 70.0}))
        self.assertIsNone(sl.disk_busy_refusal({"psi": 5.0}))

    @unittest.skipUnless(os.name == "nt", "Windows performance counters")
    def test_windows_counters_read_through_pdh(self):
        got = sl.pdh_values([r"\PhysicalDisk(_Total)\% Idle Time"], 0.5)
        self.assertIn("_Total", got[r"\PhysicalDisk(_Total)\% Idle Time"])
        os.environ.pop("STUDIO_LOCK_FAKE_LIVE", None)
        self.assertIn("busy", sl.disk_busy())

    def test_the_report_lists_what_could_be_reclaimed_and_deletes_nothing(self):
        root = os.path.join(self.home, "proj")
        os.makedirs(os.path.join(root, "target", "debug"))
        with open(os.path.join(root, "Cargo.toml"), "w") as f:
            f.write("[package]\n")
        with open(os.path.join(root, "target", "debug", "big.bin"), "wb") as f:
            f.write(b"x" * 20 * 2 ** 20)
        os.makedirs(os.path.join(root, "app", "build"))               # no build.gradle beside it: not a build folder
        cache = os.path.join(self.home, "pipcache")
        os.makedirs(cache)
        with open(os.path.join(cache, "w.whl"), "wb") as f:
            f.write(b"y" * 15 * 2 ** 20)
        models = os.path.join(self.home, "ollama-models")
        man = os.path.join(models, "manifests", "registry.ollama.ai", "library", "llama3")
        os.makedirs(man)
        sl.write_json(os.path.join(man, "8b"), {"layers": [{"size": 4 * 2 ** 30}, {"size": 1000}]})
        old = time.time() - 40 * 86400
        os.utime(os.path.join(man, "8b"), (old, old))
        sl.write_json(sl.private_file("catalog.json", os.path.join(self.home, "catalog.json")), {"tools": [{"name": "ollama", "models": [models]}]})
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)
        home = mock.patch.dict(os.environ, {"HOME": self.home, "USERPROFILE": self.home})   # models: inside home
        home.start()
        self.addCleanup(home.stop)
        from io import StringIO
        with mock.patch.object(sl, "_cache_dirs", lambda: [("pip cache", cache, "pip cache purge")]), \
                mock.patch("sys.stdout", new_callable=StringIO) as out:
            sl.disk_report([root], as_json=True)
        got = {x["kind"]: x for x in json.loads(out.getvalue())["items"]}
        self.assertEqual(got["build output"]["command"], "cargo clean --manifest-path " +
                         sl.shell_arg(os.path.join(root, "Cargo.toml")))
        self.assertAlmostEqual(got["build output"]["gb"], 0.02, places=2)
        self.assertEqual(got["cache"]["command"], "pip cache purge")
        model = got["old model" if os.name == "nt" else "unused model"]   # Windows: no reliable last use (review 10)
        self.assertEqual(model["command"], "ollama rm " + sl.shell_arg("llama3:8b"))
        self.assertAlmostEqual(model["gb"], 4.0, places=2)
        self.assertNotIn(os.path.join(root, "app", "build"), json.dumps(got))
        self.assertTrue(os.path.exists(os.path.join(root, "target", "debug", "big.bin")))   # nothing deleted
        with mock.patch.object(sl, "SCAN_SECONDS", 0.0), mock.patch.object(sl, "_cache_dirs", lambda: []), \
                mock.patch("sys.stdout", new_callable=StringIO) as out:
            sl.disk_report([root])
        self.assertIn("stopped looking for build folders after 0 s", out.getvalue())   # bounded, and says so


    @unittest.skipUnless(__import__("shutil").which("git"), "needs git")
    def test_old_worktrees_with_git_s_own_commands(self):
        repo = os.path.join(self.home, "repo")
        os.makedirs(repo)
        g = lambda *a: subprocess.run(["git", "-C", repo, "-c", "user.email=t@t", "-c", "user.name=t"] + list(a),
                                      capture_output=True, check=True)
        g("init", "-q")
        g("commit", "-q", "--allow-empty", "-m", "x")
        old_wt, gone_wt = os.path.join(self.home, "wt-old"), os.path.join(self.home, "wt-gone")
        g("worktree", "add", "-q", "--detach", old_wt)
        g("worktree", "add", "-q", "--detach", gone_wt)
        __import__("shutil").rmtree(gone_wt)
        old = time.time() - 20 * 86400
        for dp, _, files in os.walk(os.path.join(repo, ".git", "worktrees")):
            for f in files:
                os.utime(os.path.join(dp, f), (old, old))
        os.utime(os.path.join(old_wt, ".git"), (old, old))
        from io import StringIO
        with mock.patch.object(sl, "_cache_dirs", lambda: []), mock.patch("sys.stdout", new_callable=StringIO) as out:
            sl.disk_report([repo], as_json=True)
        cmds = {x["command"] for x in json.loads(out.getvalue())["items"]}
        self.assertIn("git worktree prune", cmds)
        norm = lambda x: os.path.normcase(os.path.realpath(x))
        self.assertTrue(any(c and c.startswith("git worktree remove ") and norm(c[20:].strip("'")) == norm(old_wt) for c in cmds),
                        cmds)
        self.assertTrue(os.path.isdir(old_wt))                        # nothing removed


class Graphics(Base):
    """Scope item 15: graphics memory is booked like memory, per card; the v3 slot stays the fallback."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def cards(self, text):
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU": text})
        p.start()
        self.addCleanup(p.stop)

    def g(self, gb=None, card=None, **more):
        h = self.hold(4, id="g%d" % len(more), gpu=True, **more)
        if gb:
            h.update(gpu_gb=gb, gpu_card=card)
        return h

    def test_jobs_share_a_card_when_their_learned_needs_fit(self):
        self.cards("nv0:24:9:RTX 4090")
        b = {"holds": [self.g(8, "nv0")]}
        why, f = sl.graphics_fit(b, {"gpu": True, "gpu_gb": 8.0}, {})
        self.assertIsNone(why)
        self.assertEqual(f, {"gpu_card": "nv0", "gpu_gb": 8.0})       # one card: nothing pinned
        why, f = sl.graphics_fit(b, {"gpu": True, "gpu_gb": 14.0, "gpu_basis": "learned"}, {})
        self.assertIn("not enough graphics memory: this job needs 14.0 GB", why)
        why, f = sl.graphics_fit(b, {"gpu": True}, {})                # no learned need: the whole card
        self.assertIn("taken by", why)
        why, f = sl.graphics_fit({"holds": [self.g()]}, {"gpu": True, "gpu_gb": 1.0}, {})
        self.assertIn("taken by", why)                                # a v3 or kit booking: nobody else

    def test_several_cards(self):
        self.cards("nv0:24:20:A,nv1:12:1:B")
        why, f = sl.graphics_fit({"holds": [self.g(18, "nv0")]}, {"gpu": True, "gpu_gb": 6.0}, {})
        self.assertEqual((why, f["gpu_card"], f["gpu_pin"]), (None, "nv1", "GPU-nv1"))
        why, f = sl.graphics_fit({"holds": [self.g(18, "nv0")]}, {"gpu": True}, {})
        self.assertEqual(f, {"gpu_card": "nv1", "gpu_whole": True, "gpu_pin": "GPU-nv1"})   # review 7: pinned
        why, f = sl.graphics_fit({"holds": []}, {"gpu": True, "gpu_gb": 2, "gpu_multi": True}, {})
        self.assertEqual((why, f), (None, {}))                         # a job that used both books all of it

    def test_unified_memory_and_nothing_readable(self):
        self.cards("unified")
        why, f = sl.graphics_fit({"holds": [self.g(gpu_shared=True)]}, {"gpu": True}, {})
        self.assertEqual((why, f), (None, {"gpu_shared": True}))
        self.cards("none")
        why, f = sl.graphics_fit({"holds": [self.g(gpu_shared=True)]}, {"gpu": True}, {})
        self.assertIn("taken by", why)                                 # the v3 slot

    def test_learned_from_real_use_and_shown_in_status(self):
        self.cards("nv0:24:9:RTX 4090")
        for gb in (5.0, 6.0, 5.5):
            sl.log_event("released", owner="a", type="ai", job="voice", job_key="voice", held_minutes=2,
                         peak_mem_gb=2, avg_cores=1, gpu_mem_gb=gb)
        gb, basis = sl.learned_gpu("a", "ai", "voice", None)
        self.assertEqual(gb, 7.5)
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        c = sl.job_cost(cfg, "a", "ai", "voice", [])
        self.assertEqual((c["gpu"], c["gpu_gb"]), (True, 7.5))
        self.board(holds=[self.g(8, "nv0", owner="b", job="chat")])
        ok, h = sl.try_book(cfg, "a", "voice", 5, os.getpid(), "ai", [], c, "run")
        self.assertTrue(ok, h)
        self.assertEqual((h["gpu"], h["gpu_gb"], h["gpu_card"]), (True, 7.5, "nv0"))
        code, out = self.cli("status", env={"STUDIO_LOCK_FAKE_GPU": "nv0:24:9:RTX 4090"})
        self.assertIn("graphics card nv0 (RTX 4090, 24 GB): 15.5 GB booked", out)
        self.assertIn("graphics shared by memory", out)
        self.assertIn("graphics 7.5 GB on card nv0", out)
        sl.log_event("released", owner="a", type="ai", job="voice", job_key="voice", held_minutes=2, peak_mem_gb=2,
                     avg_cores=1, gpu_multi=True)
        self.assertTrue(sl.job_cost(cfg, "a", "ai", "voice", [])["gpu_multi"])

    def test_the_sampler_reads_the_job_trees_graphics_memory(self):
        sm = sl.Sampler(["x"])
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU_PROCS": "11:nv0:3.0;12:nv0:1.5;99:nv0:9"}):
            sm.n = 1
            sm.gpu_sample({11, 12}, 6)
        self.assertEqual((sm.gpu_peak, sm.gpu_cards_used, sm.gpu_read), (4.5, {"nv0"}, True))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU_PROCS": "11:nv0:3.0;12:nv1:2"}):
            sm.n = 7
            sm.gpu_sample({11, 12}, 6)
        self.assertEqual(sm.gpu_cards_used, {"nv0", "nv1"})

    def test_a_booked_card_is_the_only_one_the_job_sees(self):
        w = sl.job_width({}, {"owner": "a", "gpu_pin": "GPU-nv1"}, ["python"])
        self.assertEqual(w["vars"]["CUDA_VISIBLE_DEVICES"], "GPU-nv1")
        sl.job_env(width=w)
        self.assertIn("only the graphics card it booked", sl.width_text(w))

    def test_video_encoders_are_counted(self):
        self.cards("nv0:24:0:A")
        self.assertTrue(sl.uses_encoder(["ffmpeg", "-i", "a.mov", "-c:v", "h264_nvenc", "b.mp4"]))
        self.assertTrue(sl.uses_encoder(["HandBrakeCLI", "-i", "a", "-e", "nvenc_h265", "-o", "b"]))
        self.assertFalse(sl.uses_encoder(["ffmpeg", "-i", "a.mov", "-c:v", "libx264", "b.mp4"]))
        b = {"holds": [self.hold(1, resources=["encoder"])], "down": {}}
        self.assertIn("all 1 video encoder is in use", sl.device_refusal(b, ["encoder"], {}, {}))
        self.assertIsNone(sl.device_refusal(b, ["encoder"], {}, {"encoders": 2}))
        self.assertIn("signed out", sl.device_refusal(b, ["encoder"], {}))   # v3 rules: one at a time
        import argparse
        a = argparse.Namespace(owner="a", resources=[])
        sl.encoder_auto(a, ["ffmpeg", "-c:v", "hevc_videotoolbox", "x"])
        self.assertEqual(a.resources, ["encoder"])


if __name__ == "__main__":
    unittest.main()
