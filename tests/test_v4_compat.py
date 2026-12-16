"""Studio Lock 4, milestone 1 (the compatibility floor). Run: python -m unittest discover tests
Each test uses a throwaway folder. Tests that need Studio Lock 3.0.0 load it from git (origin/main) when git and the
history are there, and skip otherwise."""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
SCRIPT = os.path.join(ROOT, "studio_lock.py")
sys.path.insert(0, ROOT)
import studio_lock  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-v4-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", PATH="", STUDIO_LOCK_WSL_FORWARD="0")
        for k in ("STUDIO_LOCK_CONFIG", "STUDIO_LOCK_OWNER", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_V4_OWNERS"):
            self.env.pop(k, None)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": {"keep_cores": 4, "keep_memory_gb": 16}, "resources": {
                "phone": {"note": "test phone"}}}, f)
        self.pid = str(os.getpid())

    def cli(self, *args, env=None, script=SCRIPT):
        p = subprocess.run([sys.executable, script] + list(args), capture_output=True, encoding="utf-8",
                           errors="replace", env=dict(self.env, **(env or {})), timeout=120)
        return p.returncode, p.stdout + p.stderr

    def claim(self, owner, job, *extra, env=None, script=SCRIPT):
        return self.cli("claim", *extra, "--owner", owner, "--job", job, "--minutes", "30", "--pid", self.pid,
                        env=env, script=script)

    def board(self):
        with open(os.path.join(self.home, "board.json"), encoding="utf-8") as f:
            return json.load(f)


class GraphicsCard(Base):
    def test_naming_gpu_as_a_resource_books_the_card(self):
        self.assertEqual(self.claim("a", "images", "gpu", "--cpu", "2", "--mem", "2")[0], 0)
        self.assertTrue(self.board()["holds"][0]["gpu"])
        code, out = self.claim("b", "render", "gpu", "--cpu", "2", "--mem", "2")
        self.assertEqual(code, 75, out)
        self.assertIn("graphics card is taken", out)



class Encoding(Base):
    JOB = "\u0628\u0646\u0627\u0621 \u0627\u0644\u062a\u0637\u0628\u064a\u0642 \U0001F680"  # Arabic and a rocket

    def test_non_english_job_names_never_crash_a_narrow_pipe(self):
        narrow = {"PYTHONIOENCODING": "cp1252", "PYTHONUTF8": "0"}
        code, out = self.claim("agent-\u00e9", self.JOB, "--cpu", "2", "--mem", "2", env=narrow)
        self.assertEqual(code, 0, out)
        code, out = self.claim("other", self.JOB, "--cpu", "12", env=narrow)
        self.assertEqual(code, 75, out)
        for args in (("status",), ("status", "--json"), ("report",), ("history",)):
            code, out = self.cli(*args, env=narrow)
            self.assertNotIn("Traceback", out, args)
        code, out = self.cli("run", "--owner", "r", "--job", self.JOB, "--minutes", "1", "--cpu", "1", "--mem", "1",
                             "--", sys.executable, "-c", "pass", env=narrow)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.board()["holds"][0]["job"], self.JOB)       # stored whole, only the screen gets "?"

class Processes(unittest.TestCase):
    @unittest.skipUnless(os.name == "nt", "the Windows process list")
    def test_windows_lists_processes_without_powershell(self):
        child = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)", "studio-lock-marker"])
        self.addCleanup(child.kill)
        real = subprocess.run

        def no_powershell(args, *a, **k):
            if "powershell" in str(args).lower():
                raise AssertionError("PowerShell was started")
            return real(args, *a, **k)
        studio_lock.subprocess.run = no_powershell
        try:
            procs = studio_lock.list_processes()
        finally:
            studio_lock.subprocess.run = real
        me = [p for p in procs if p[0] == os.getpid()]
        self.assertEqual(len(me), 1)
        self.assertEqual(me[0][1], os.getppid())
        self.assertIn("python", me[0][2].lower())
        kid = [p for p in procs if p[0] == child.pid]
        self.assertEqual(kid[0][1], os.getpid())
        self.assertIn("studio-lock-marker", kid[0][2])               # the command line, not just the name

    def test_the_fallback_forces_utf8(self):
        seen = []

        class Done:
            stdout = "12\t4\tpython.exe python -c \u0628\n"

        def broken():
            raise OSError("no snapshot")

        def fake_run(args, *a, **k):
            seen.append((args, k))
            return Done()
        saved = (studio_lock.IS_WIN, studio_lock._win_processes, studio_lock.subprocess.run, studio_lock.log_event)
        studio_lock.IS_WIN, studio_lock._win_processes, studio_lock.subprocess.run = True, broken, fake_run
        studio_lock.log_event = lambda *a, **k: None
        try:
            self.assertEqual(studio_lock.list_processes(), [(12, 4, "python.exe python -c \u0628")])
        finally:
            (studio_lock.IS_WIN, studio_lock._win_processes, studio_lock.subprocess.run,
             studio_lock.log_event) = saved
        self.assertIn("[Console]::OutputEncoding", seen[0][0][-1])
        self.assertEqual(seen[0][1]["encoding"], "utf-8")

class Sleep(unittest.TestCase):
    """A sleep or a closed lid, with faked clocks: wall time jumps ahead while awake time doesn't."""

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-sleep-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.saved_env = dict(os.environ)
        os.environ.update(STUDIO_LOCK_HOME=self.home)
        os.environ.pop("STUDIO_LOCK_BOARD", None)
        self.real_clocks = studio_lock.clocks
        self.addCleanup(self.restore)
        self.wall0 = studio_lock.time.time()
        self.fake(self.wall0, 5000.0)

    def restore(self):
        studio_lock.clocks = self.real_clocks
        os.environ.clear()
        os.environ.update(self.saved_env)

    def fake(self, wall, awake, boot=1000000.0):
        studio_lock.clocks = lambda: (wall, awake, boot)

    def stamp(self, wall_ago, awake_ago, boot=1000000.0):
        return {"wall": self.wall0 - wall_ago, "awake": 5000.0 - awake_ago, "boot": boot}

    def ago(self, seconds):
        import datetime
        return studio_lock.iso(studio_lock.now() - datetime.timedelta(seconds=seconds))

    def test_how_long_it_slept(self):
        self.assertAlmostEqual(studio_lock.slept_seconds(self.stamp(7200, 600)), 6600)
        self.assertEqual(studio_lock.slept_seconds(self.stamp(7200, 600, boot=5.0)), None)    # another boot
        self.assertEqual(studio_lock.slept_seconds(self.stamp(60, -30)), None)                 # awake went back
        self.assertEqual(studio_lock.slept_seconds(None), None)
        self.assertEqual(studio_lock.slept_seconds(self.stamp(120, 120)), 0)

    def test_a_wake_does_not_empty_the_queue(self):
        since = self.ago(9000)
        q = lambda who, wall_ago, awake_ago, stamped=True: dict(
            owner=who, job="j", type="build", resources=[], cpu=4, mem_gb=4, gpu=False, since=since,
            seen=self.ago(wall_ago), **({"seen_clock": self.stamp(wall_ago, awake_ago)} if stamped else {}))
        b = {"version": 3, "holds": [], "down": {}, "queue": [
            q("slept-2h", 2 * 3600 + 120, 120), q("slept-long-ago", 3 * 3600, 80 * 60),
            q("old-v3-entry", 2 * 3600, 0, stamped=False), q("fresh", 30, 30)]}
        studio_lock.tidy(b)
        self.assertEqual([x["owner"] for x in b["queue"]], ["slept-2h", "fresh"])
        self.assertEqual(b["queue"][0]["since"], since)                  # its place and fair-turn age are kept

    def test_a_job_across_a_sleep_is_recorded_but_not_learned(self):
        hold = dict(id="h1", owner="a", job="unit tests", type="test", resources=[], cpu=4, mem_gb=6, gpu=False,
                    started=self.ago(3 * 3600), expected_minutes=20, pid=os.getpid(), via="claim",
                    clock=self.stamp(3 * 3600, 25 * 60))
        studio_lock.write_json(studio_lock.board_path(), {"version": 3, "holds": [hold], "queue": [], "down": {}})
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()):
            for i in range(3):
                b = studio_lock.load_board()
                b["holds"] = [dict(hold, id="h%d" % i)]
                studio_lock.save_board(b)
                studio_lock.release("a", "h%d" % i, measured={"avg_cores": 3.0, "peak_mem_gb": 2.0})
        rows = [r for r in studio_lock.read_history() if r["kind"] == "released"]
        self.assertEqual(len(rows), 3)
        r = rows[0]
        self.assertIs(r["learn"], False)
        self.assertAlmostEqual(r["slept_minutes"], 155, delta=1)
        self.assertAlmostEqual(r["awake_minutes"], 25, delta=1)
        self.assertNotIn("avg_cores", r)                                  # so v3.0.0 doesn't learn from it either
        self.assertEqual(r["measured_across_sleep"], {"avg_cores": 3.0, "peak_mem_gb": 2.0})
        self.assertIsNone(studio_lock.learned_cost("a", "test", "unit tests"))
        self.assertEqual(studio_lock.intervals_from_history(studio_lock.read_history()), [])

    def test_a_watched_run_measures_awake_time(self):
        seq = iter([(1000.0, 10.0, 0.0), (1600.0, 20.0, 0.0)])
        studio_lock.clocks = lambda: next(seq)
        code, m = studio_lock.run_watched([sys.executable, "-c", "pass"])
        self.assertEqual(code, 0)
        self.assertEqual(m["slept_seconds"], 590)
        self.assertEqual(m["wall_seconds"], 10.0)
        row = studio_lock.mark_sleep(dict(m, held_minutes=10, expected_minutes=5), None)
        self.assertIs(row["learn"], False)

class LearnedStats(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-stats-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.saved = (dict(os.environ), studio_lock.HISTORY_ROTATE_BYTES, studio_lock._stats_add)
        os.environ["STUDIO_LOCK_HOME"] = self.home
        self.addCleanup(self.restore)

    def restore(self):
        os.environ.clear()
        os.environ.update(self.saved[0])
        studio_lock.HISTORY_ROTATE_BYTES, studio_lock._stats_add = self.saved[1], self.saved[2]

    def released(self, n, job="unit tests 1.2.%d", cores=2.0, mem=3.0):
        for i in range(n):
            studio_lock.log_event("busy", owner="a", job=job % i, type="test", why="full")
            studio_lock.log_event("claimed", owner="a", job=job % i, type="test", hold="h%d" % i)
            studio_lock.log_event("released", owner="a", job=job % i, type="test", hold="h%d" % i,
                                  job_key=studio_lock.job_key(job % i), held_minutes=10, expected_minutes=5,
                                  avg_cores=cores, peak_mem_gb=mem, outcome="ok")

    def counting(self):
        seen = []
        real = self.saved[2]
        studio_lock._stats_add = lambda st, r: (seen.append(r["kind"]), real(st, r))
        return seen

    def test_claims_read_only_what_is_new(self):
        self.released(3)
        self.assertEqual(studio_lock.learned_cost("a", "test", "unit tests 9.9.9"), (3, 5.0, False))
        self.assertTrue(os.path.exists(os.path.join(self.home, "history.stats.json")))
        seen = self.counting()
        self.assertEqual(studio_lock.learned_cost("a", "test", "unit tests 9.9.9"), (3, 5.0, False))
        self.assertEqual(seen, [])                                       # nothing new: the history isn't read
        self.released(1, job="other %d")
        studio_lock.learned_stats()
        self.assertEqual(seen, ["busy", "claimed", "released"])         # only the three new lines
        studio_lock.log_event("busy", owner="a", job="waits", type="test")
        self.assertGreaterEqual(studio_lock.waited_minutes("a", "waits"), 0.0)
        self.assertIn("a\nwaits", studio_lock.learned_stats()["asked"])
        k = studio_lock.Knowledge.from_stats(studio_lock.learned_stats())
        self.assertEqual(k.minutes(studio_lock.fingerprint("a", "test", "unit tests 1.2.0"), "a", "test", 5)[0], 10)

    def test_rotation_keeps_what_was_learned(self):
        studio_lock.HISTORY_ROTATE_BYTES = 3000
        self.released(3)
        for i in range(60):
            studio_lock.log_event("busy", owner="b", job="filler %d" % i, why="x" * 40)
        hp = os.path.join(self.home, "history.jsonl")
        self.assertTrue(os.path.exists(hp + ".1"))
        self.assertLess(os.path.getsize(hp), 3000 + 400)
        for i in range(60):                                              # a second rotation drops the first file
            studio_lock.log_event("busy", owner="b", job="more %d" % i, why="x" * 40)
        with open(hp + ".1", encoding="utf-8") as f:
            self.assertNotIn('"released"', f.read())
        self.assertEqual(studio_lock.learned_cost("a", "test", "unit tests 4.4.4"), (3, 5.0, False))
        self.assertFalse(os.path.exists(hp + ".rotating"))
        with open(hp + ".1", encoding="utf-8") as f:
            oldest = json.loads(f.readline())["job"]
        jobs = [r.get("job") for r in studio_lock.read_history()]
        self.assertEqual((jobs[0], jobs[-1]), (oldest, "more 59"))      # the dashboard still sees both files

    def test_a_missing_or_broken_cache_starts_over(self):
        self.released(3)
        studio_lock.learned_stats()
        with open(os.path.join(self.home, "history.stats.json"), "w") as f:
            f.write("{not json")
        self.assertEqual(studio_lock.learned_cost("a", "test", "unit tests 0.0.1"), (3, 5.0, False))

class OwnerGate(Base):
    def setup_board(self, seen_seconds_ago=5):
        import datetime
        t = lambda sec: studio_lock.iso(studio_lock.now() - datetime.timedelta(seconds=sec))
        b = {"version": 3, "down": {}, "holds": [
            {"id": "r1", "owner": "running", "job": "build", "type": "build", "resources": [], "cpu": 6, "mem_gb": 6,
             "gpu": False, "started": t(0), "expected_minutes": 5, "pid": os.getpid(), "host": socket.gethostname()}],
            "queue": [{"owner": "x", "job": "quick check", "type": "test", "resources": [], "cpu": 6, "mem_gb": 6,
                       "gpu": False, "since": t(60), "seen": t(seen_seconds_ago), "expected_minutes": 2,
                       "waiting_on_purpose": True}]}
        with open(os.path.join(self.home, "board.json"), "w") as f:
            json.dump(b, f)

    def mine(self, owners):
        return self.cli("claim", "--owner", "me", "--job", "long export", "--minutes", "60", "--pid", self.pid,
                        "--cpu", "6", "--mem", "6", env={"STUDIO_LOCK_V4_OWNERS": owners})

    def test_who_is_listed(self):
        saved = os.environ.get("STUDIO_LOCK_V4_OWNERS")
        try:
            for value, owner, want in (("", "a", False), ("a, B", "b", True), ("a,b", "c", False), ("*", "z", True)):
                os.environ["STUDIO_LOCK_V4_OWNERS"] = value
                self.assertEqual(studio_lock.v4_owner(owner), want, (value, owner))
        finally:
            if saved is None:
                os.environ.pop("STUDIO_LOCK_V4_OWNERS", None)
            else:
                os.environ["STUDIO_LOCK_V4_OWNERS"] = saved

    def test_unlisted_owners_get_exactly_v3(self):
        self.setup_board()
        code, out = self.mine("someone-else")
        self.assertEqual(code, 0, out)

    def test_listed_owners_get_the_planner(self):
        self.setup_board()
        code, out = self.mine("me,other")
        self.assertEqual(code, 75, out)
        self.assertIn("letting x ('quick check') start first", out)
        q = next(q for q in self.board()["queue"] if q["owner"] == "me")
        self.assertEqual(q["expected_minutes"], 60)
        self.assertEqual(self.mine("*")[0], 75)

    def test_the_planner_never_waits_for_an_agent_that_left(self):
        self.setup_board(seen_seconds_ago=600)
        self.assertEqual(self.mine("*")[0], 0)

    def test_errors_and_slow_plans_fall_back_to_v3(self):
        os.environ["STUDIO_LOCK_HOME"] = self.home
        self.addCleanup(os.environ.pop, "STUDIO_LOCK_HOME", None)
        self.setup_board()
        b = studio_lock.load_board()
        m = {"cores": 16, "memory_gb": 64.0, "keep_cores": 4, "keep_memory_gb": 16.0, "budget_cores": 12,
             "budget_memory_gb": 48.0}
        args = (b, ("me", "long export"), "other", {"cpu": 6, "mem_gb": 6, "gpu": False}, [], 60, False,
                studio_lock.Knowledge(), m)
        self.assertIn("letting x", studio_lock.planner_refusal(*args))
        real = studio_lock.best_order
        try:
            def broken(*a, **k):
                raise ValueError("boom")
            studio_lock.best_order = broken
            self.assertIsNone(studio_lock.planner_refusal(*args))

            def slow(*a, **k):
                import time
                time.sleep(0.25)
                return real(*a, **k)
            studio_lock.best_order = slow
            self.assertIsNone(studio_lock.planner_refusal(*args))
        finally:
            studio_lock.best_order = real
        whys = [r["why"] for r in studio_lock.read_history() if r["kind"] == "planner_fallback"]
        self.assertEqual(len(whys), 2)
        self.assertIn("ValueError: boom", whys[0])
        self.assertIn("the plan took", whys[1])

def v3_source():
    """Studio Lock 3.0.0 as released (the v3.0.0 tag, else origin/main), or None when git or the history is missing."""
    for ref in ("v3.0.0", "origin/main"):
        try:
            p = subprocess.run(["git", "-C", ROOT, "show", ref + ":studio_lock.py"], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if p.returncode == 0 and b'__version__ = "3.0.0"' in p.stdout:
            return p.stdout
    return None


def sleeper(seconds):
    return [sys.executable, "-c", "import time; time.sleep(%s)" % seconds]


class OldVersions(Base):
    """v3 and v4 on one board, both ways: the swap in, and the one-line revert."""

    def setUp(self):
        super().setUp()
        src = v3_source()
        if src is None:
            self.skipTest("Studio Lock 3.0.0 is not in this checkout's git history")
        self.v3dir = tempfile.mkdtemp(prefix="studio-lock-v3-")
        self.addCleanup(shutil.rmtree, self.v3dir, True)
        self.v3 = os.path.join(self.v3dir, "studio_lock.py")
        with open(self.v3, "wb") as f:
            f.write(src)

    def v3_module(self):
        spec = importlib.util.spec_from_file_location("studio_lock_v300", self.v3)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod

    def wait_for_hold(self, owner, present=True):
        for _ in range(200):
            try:
                holds = [h for h in self.board()["holds"] if h.get("owner") == owner]
            except (OSError, ValueError):
                holds = []
            if bool(holds) == present:
                return holds
            import time
            time.sleep(0.05)
        self.fail("the booking by %s never %s" % (owner, "appeared" if present else "went away"))

    def popen_run(self, owner, seconds, script=SCRIPT):
        p = subprocess.Popen([sys.executable, script, "run", "--owner", owner, "--job", "slow job", "--minutes", "5",
                              "--cpu", "2", "--mem", "2", "--"] + sleeper(seconds), env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p

    def test_v4_reads_and_adopts_a_v3_board(self):
        self.assertEqual(self.claim("old", "export", "--cpu", "8", "--mem", "8", script=self.v3)[0], 0)
        self.assertEqual(self.claim("waiter", "big", "--cpu", "8", script=self.v3)[0], 75)
        runner = self.popen_run("v3-runner", 3, script=self.v3)
        self.wait_for_hold("v3-runner")
        code, out = self.cli("status", "--json")
        s = json.loads(out)
        self.assertEqual(sorted(j["owner"] for j in s["running"]), ["old", "v3-runner"])
        self.assertEqual([j["owner"] for j in s["waiting"]], ["waiter"])
        self.assertEqual(self.claim("new", "build", "--cpu", "4")[0], 75)       # 10 of 12 cores already booked
        self.assertEqual(self.claim("new", "small", "--cpu", "2", "--mem", "2")[0], 0)
        self.assertEqual(self.cli("release", "--owner", "old")[0], 0)           # v4 releases a v3 booking
        self.assertEqual(runner.wait(60), 0)                                    # v3's wrapper releases on a v4 board
        owners = [h["owner"] for h in self.board()["holds"]]
        self.assertEqual(owners, ["new"])
        self.assertEqual(self.board()["version"], 3)

    def test_v3_reads_claims_and_releases_on_a_v4_board(self):
        self.assertEqual(self.claim("a", "tests", "--cpu", "4", "--mem", "4")[0], 0)
        self.assertEqual(self.claim("b", "huge", "--cpu", "12")[0], 75)
        runner = self.popen_run("v4-runner", 3)
        self.wait_for_hold("v4-runner")
        code, out = self.cli("report", script=self.v3)
        self.assertEqual(code, 0, out)
        s = json.loads(out)
        self.assertEqual(sorted(j["owner"] for j in s["running"]), ["a", "v4-runner"])
        self.assertEqual(self.claim("c", "capture", "--cpu", "2", "--mem", "2", script=self.v3)[0], 0)
        self.assertEqual(self.cli("release", "--owner", "c", script=self.v3)[0], 0)
        self.assertEqual(self.cli("release", "--owner", "a", script=self.v3)[0], 0)
        old = dict(os.environ)
        os.environ.update({k: v for k, v in self.env.items() if k.startswith("STUDIO_LOCK")})
        try:
            mod = self.v3_module()
            import contextlib
            import io
            with contextlib.redirect_stdout(io.StringIO()):
                snap = mod.snapshot(mod.load_config(os.path.join(self.home, "config.json")))
        finally:
            os.environ.clear()
            os.environ.update(old)
        self.assertEqual([j["owner"] for j in snap["running"]], ["v4-runner"])
        self.assertEqual([j["owner"] for j in snap["waiting"]], ["b"])
        self.assertEqual(runner.wait(60), 0)
        self.assertEqual(self.board()["holds"], [])

    def test_revert_rehearsal(self):
        self.assertEqual(self.claim("keeper", "tests", "--cpu", "2", "--mem", "2")[0], 0)
        runner = self.popen_run("v4-runner", 3)
        self.wait_for_hold("v4-runner")
        self.assertEqual(self.claim("queued", "export", "--cpu", "12")[0], 75)
        gone = subprocess.Popen(sleeper(0))
        gone.wait()
        self.assertEqual(self.cli("claim", "--owner", "crashed", "--job", "x", "--minutes", "5", "--pid",
                                  str(gone.pid), "--cpu", "6")[0], 0)
        # The revert: from here on, only v3.0.0 runs. The v4 wrapper above is still running its job.
        code, out = self.claim("v3-agent", "build", "--cpu", "4", script=self.v3)
        self.assertEqual(code, 0, out)                       # the crashed booking was cleared, the rest still count
        self.assertIn("cleared a booking by crashed", out)
        self.assertEqual(self.claim("v3-agent2", "build", "--cpu", "6", script=self.v3)[0], 75)
        self.assertEqual(runner.wait(60), 0)
        for owner in ("keeper", "v3-agent"):
            self.assertEqual(self.cli("release", "--owner", owner, script=self.v3)[0], 0)
        self.assertEqual(self.board()["holds"], [])
        self.assertEqual(self.claim("queued", "export", "--cpu", "12", script=self.v3)[0], 0)  # never busy forever
        self.assertFalse(os.path.exists(os.path.join(self.home, "board.json.lock")))
        self.assertEqual(self.cli("history", script=self.v3)[0], 0)
        self.assertEqual(self.cli("status", script=self.v3)[0] in (0, 1), True)

    def test_the_v3_suite_passes_against_v4(self):
        p = subprocess.run(["git", "-C", ROOT, "show", "v3.0.0:tests/test_studio_lock.py"], capture_output=True,
                           timeout=30)
        if p.returncode != 0:
            self.skipTest("the v3.0.0 tests are not in this checkout's git history")
        os.makedirs(os.path.join(self.v3dir, "tests"))
        with open(os.path.join(self.v3dir, "tests", "test_v300.py"), "wb") as f:
            f.write(p.stdout)
        shutil.copy(SCRIPT, os.path.join(self.v3dir, "studio_lock.py"))      # the v4 file under the v3 tests
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=self.v3dir,
                           capture_output=True, text=True, timeout=600)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)


KIT_BOARD = {"version": 3, "queue": [
    {"app": "Lap Pals", "kind": "game", "job": "godot export", "task_type": "build", "cpu": 6, "mem_gb": 8,
     "gpu": False, "since": "2026-12-15T09:00:00+00:00", "seen": None}],
    "holds": [{"id": "kit0000001", "app": "B7 BASE", "kind": "professional", "job": "2.6.0 full gates",
               "task_type": "test", "by": "builder", "started": "2026-12-15T09:00:00+00:00", "expected_minutes": 40,
               "pid": os.getpid(), "machine": socket.gethostname(), "commit": "abc1234", "pid_start": None,
               "cpu": 8, "mem_gb": 8, "gpu": True, "cost_source": "default", "via": "run"}]}


class KitBoard(Base):
    """The internal B7 kit v3 keeps its board elsewhere and spells two fields differently."""

    def setUp(self):
        super().setUp()
        self.kit_board = os.path.join(self.home, "kit", "studio_board.json")
        os.makedirs(os.path.dirname(self.kit_board))
        b = json.loads(json.dumps(KIT_BOARD))
        b["queue"][0]["seen"] = studio_lock.iso()
        with open(self.kit_board, "w") as f:
            json.dump(b, f)
        self.env["STUDIO_LOCK_BOARD"] = self.kit_board

    def kit(self):
        with open(self.kit_board, encoding="utf-8") as f:
            return json.load(f)

    def test_v4_adopts_kit_holds(self):
        s = json.loads(self.cli("status", "--json")[1])
        self.assertEqual([j["owner"] for j in s["running"]], ["B7 BASE"])
        self.assertEqual([j["type"] for j in s["running"]], ["test"])
        self.assertEqual(s["booked"], {"cores": 8, "memory_gb": 8.0, "gpu": True})
        code, out = self.claim("agent", "render", "--cpu", "2", "--mem", "2", "--gpu")
        self.assertEqual(code, 75)
        self.assertIn("taken by B7 BASE", out)
        self.assertEqual(self.claim("agent", "tests", "--cpu", "2", "--mem", "2")[0], 0)
        b = self.kit()
        new = next(h for h in b["holds"] if h["owner"] == "agent")
        self.assertEqual((new["app"], new["task_type"]), ("agent", "other"))     # readable by the kit
        old = next(h for h in b["holds"] if h["id"] == "kit0000001")
        self.assertEqual((old["app"], old["machine"], old["commit"]), ("B7 BASE", socket.gethostname(), "abc1234"))
        self.assertEqual(b["queue"][0]["app"], "Lap Pals")
        self.assertEqual(self.cli("release", "--owner", "B7 BASE", "--all")[0], 0)
        self.assertEqual([h["owner"] for h in self.kit()["holds"]], ["agent"])

    def test_the_real_kit_reads_a_v4_board(self):
        kit = os.environ.get("STUDIO_LOCK_KIT_V3")              # optional: path to the internal kit's studio_lock.py
        if not kit or not os.path.isfile(kit):
            self.skipTest("set STUDIO_LOCK_KIT_V3 to the internal kit v3 file to run this")
        self.assertEqual(self.claim("agent", "tests", "--cpu", "1", "--mem", "1")[0], 0)
        d = os.path.dirname(self.kit_board)
        env = dict(self.env, STUDIO_BOARD=self.kit_board, STUDIO_DIR=d, STUDIO_HISTORY=os.path.join(d, "h.jsonl"),
                   STUDIO_OWNER=os.path.join(d, "owner.json"), STUDIO_LOCK=os.path.join(d, "pc.json"),
                   PHONE_LOCK=os.path.join(d, "phone.json"), STUDIO_APP="Kit Test",
                   STUDIO_LOCK_LOG=os.path.join(d, "waits.jsonl"), STUDIO_MY_HOLDS=os.path.join(d, "mine.json"),
                   STUDIO_CORES="16", STUDIO_MEM_GB="64")
        run = lambda *a: subprocess.run([sys.executable, "-I", kit] + list(a), capture_output=True, text=True,
                                        env=env, timeout=120, cwd=d)
        p = run("--for", "pc", "status")
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        self.assertIn("agent", p.stdout)
        p = run("--for", "pc", "claim", "--job", "kit job", "--minutes", "5", "--pid", self.pid, "--cpu", "1",
                "--mem", "1")
        self.assertEqual(p.returncode, 0, p.stdout + p.stderr)
        s = json.loads(self.cli("status", "--json")[1])
        self.assertIn("Kit Test", [j["owner"] for j in s["running"]])
        p = run("--for", "pc", "release")
        self.assertNotIn("Traceback", p.stdout + p.stderr)
        self.assertNotIn("Kit Test", [h["owner"] for h in self.kit()["holds"]])

if __name__ == "__main__":
    unittest.main()
