"""Studio Lock 4, milestone 1 (the compatibility floor). Run: python -m unittest discover tests
Each test uses a throwaway folder. Tests that need Studio Lock 3.0.0 load it from git (origin/main) when git and the
history are there, and skip otherwise."""
import importlib.util
from http.client import HTTPException
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
SCRIPT = os.path.join(ROOT, "studio_lock.py")
sys.path.insert(0, ROOT)
import studio_lock  # noqa: E402

V = studio_lock.__version__


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-v4-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(shutil.rmtree, self.home + "-private", True)   # its private folder
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", PATH="", STUDIO_LOCK_WSL_FORWARD="0")
        for k in ("STUDIO_LOCK_CONFIG", "STUDIO_LOCK_OWNER", "STUDIO_LOCK_BOARD"):
            self.env.pop(k, None)
        # These tests check Studio Lock 4's file side by side with Studio Lock 3, as during a rollout, where agents
        # not yet moved get v3's rules. Studio Lock 4's rules are the default since 4.0.0-beta.1, so the v3 rules
        # are asked for here the documented way (docs/ROLLOUT.md); a test that wants v4's sets the variable itself.
        self.env["STUDIO_LOCK_V4_OWNERS"] = "none"
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": {"keep_cores": 4, "keep_memory_gb": 16}, "resources": {
                "phone": {"note": "test phone"}}}, f)
        self.pid = str(os.getpid())

    def cli(self, *args, env=None, script=SCRIPT):
        if script != SCRIPT:        # Studio Lock 3.0.0, frozen, prints in the system's code page: a path in another
            env = dict({"PYTHONIOENCODING": "utf-8"}, **(env or {}))   # script crashes it on Windows (SUPPORT.md)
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
        self.addCleanup(shutil.rmtree, self.home + "-private", True)   # its private folder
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
        self.addCleanup(shutil.rmtree, self.home + "-private", True)   # its private folder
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
        self.assertLess(os.path.getsize(hp) if os.path.exists(hp) else 0, 3000 + 400)   # (none: it just rotated)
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

    def test_another_tools_history_is_never_rotated(self):
        studio_lock.HISTORY_ROTATE_BYTES = 3000
        kit = os.path.join(self.home, "studio_history.jsonl")
        os.environ["STUDIO_LOCK_HISTORY"] = kit
        try:
            for i in range(60):
                studio_lock.log_event("busy", owner="b", job="filler %d" % i, why="x" * 40)
        finally:
            os.environ.pop("STUDIO_LOCK_HISTORY")
        self.assertFalse(os.path.exists(kit + ".1"))
        self.assertGreater(os.path.getsize(kit), 3000)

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
            {"id": "r1", "owner": "running", "job": "build", "type": "build", "resources": [], "cpu": 6, "mem_gb": 30,
             "gpu": False, "started": t(180), "expected_minutes": 5, "pid": os.getpid(),   # past its first minutes
             "host": socket.gethostname()}],
            "queue": [{"owner": "x", "job": "quick check", "type": "test", "resources": [], "cpu": 6, "mem_gb": 10,
                       "gpu": False, "since": t(60), "seen": t(seen_seconds_ago), "expected_minutes": 2,
                       "waiting_on_purpose": True}]}
        with open(os.path.join(self.home, "board.json"), "w") as f:
            json.dump(b, f)

    def mine(self, owners):     # 24 GB measured free (floor 6.4): room for one 10 GB job, not two (never slower)
        return self.cli("claim", "--owner", "me", "--job", "long export", "--minutes", "60", "--pid", self.pid,
                        "--cpu", "6", "--mem", "10", env={"STUDIO_LOCK_V4_OWNERS": owners,
                                                          "STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=24,gpu=0"})

    def test_who_is_listed(self):
        saved = os.environ.get("STUDIO_LOCK_V4_OWNERS")
        try:
            for value, owner, want in ((None, "a", True), ("none", "a", False), (" None ", "a", False),
                                       ("", "a", False), ("a, B", "b", True), ("a,b", "c", False), ("*", "z", True),
                                       ("none,*", "z", True), ("a,none", "a", True)):
                if value is None:                       # unset: Studio Lock 4's rules for everyone (4.0.0-beta.1)
                    os.environ.pop("STUDIO_LOCK_V4_OWNERS", None)
                else:
                    os.environ["STUDIO_LOCK_V4_OWNERS"] = value
                self.assertEqual(studio_lock.v4_owner(owner), want, (value, owner))
            for value, rules in ((None, "v4"), ("*", "v4"), ("none", "v3"), ("", "v3"), ("a", "mixed")):
                if value is None:
                    os.environ.pop("STUDIO_LOCK_V4_OWNERS", None)
                else:
                    os.environ["STUDIO_LOCK_V4_OWNERS"] = value
                self.assertEqual(studio_lock.v4_rules(), rules, value)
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
            studio_lock._PLAN.clear()                   # (the same board would reuse the plan just made)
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

V3_REFS = ("107f2bb",)   # Studio Lock 3.0.0, the last MIT version: commit 107f2bb on main (the repo has no tags)


def v3_source():
    """Studio Lock 3.0.0 as released (commit 107f2bb on main), or None when git or the history is missing. The commit
    stays right once v4 reaches main."""
    for ref in V3_REFS:
        try:
            p = subprocess.run(["git", "-C", ROOT, "show", ref + ":studio_lock.py"], capture_output=True, timeout=30)
        except (OSError, subprocess.TimeoutExpired):
            return None
        if p.returncode == 0 and b'__version__ = "3.0.0"' in p.stdout:
            return p.stdout
    return None


def sleeper(seconds):
    return [sys.executable, "-c", "import time; time.sleep(%s)" % seconds]


class WithV3(Base):
    """Studio Lock 3.0.0 as released, in a throwaway folder."""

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

    def popen_run(self, owner, seconds, script=SCRIPT, until=None):
        """A `run` whose job sleeps `seconds`, or (until) runs until that file exists (at most 120 s): a job that
        must still be running at a later step can't end early on a slow runner."""
        job = sleeper(seconds) if until is None else [sys.executable, "-c", "import os, sys, time\nt = time.time()\n"
                                                      "while not os.path.exists(sys.argv[1]) and time.time() - t < 120:"
                                                      "\n    time.sleep(0.05)", until]
        p = subprocess.Popen([sys.executable, script, "run", "--owner", owner, "--job", "slow job", "--minutes", "5",
                              "--cpu", "2", "--mem", "2", "--"] + job, env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        return p


class OldVersions(WithV3):
    """v3 and v4 on one board, both ways: the swap in, and the one-line revert."""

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
        stop = os.path.join(self.home, "stop-the-runner")
        runner = self.popen_run("v4-runner", 0, until=stop)     # runs until told: it must still count below (on a
        self.wait_for_hold("v4-runner")                         # slow runner a 3 s job had ended, CI Dec 18, 2026)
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
        self.assertIsNone(runner.poll())                        # the v4 run still holds its 2 cores here
        with open(stop, "w") as f:
            f.write("")
        self.assertEqual(runner.wait(60), 0)
        for owner in ("keeper", "v3-agent"):
            self.assertEqual(self.cli("release", "--owner", owner, script=self.v3)[0], 0)
        self.assertEqual(self.board()["holds"], [])
        self.assertEqual(self.claim("queued", "export", "--cpu", "12", script=self.v3)[0], 0)  # never busy forever
        self.assertFalse(os.path.exists(os.path.join(self.home, "board.json.lock")))
        self.assertEqual(self.cli("history", script=self.v3)[0], 0)
        self.assertEqual(self.cli("status", script=self.v3)[0] in (0, 1), True)

    def test_the_v3_suite_passes_against_v4(self):
        for ref in V3_REFS:                             # the repo has no tags: 3.0.0 is commit 107f2bb
            p = subprocess.run(["git", "-C", ROOT, "show", ref + ":tests/test_studio_lock.py"], capture_output=True,
                               timeout=30)
            if p.returncode == 0:
                break
        else:
            self.skipTest("the v3.0.0 tests are not in this checkout's git history")
        os.makedirs(os.path.join(self.v3dir, "tests"))
        with open(os.path.join(self.v3dir, "tests", "test_v300.py"), "wb") as f:   # two deliberate changes:
            f.write(p.stdout.replace(                   # v4's dashboard needs its key on every route (security
                b"    def test_dashboard_is_local_and_the_switch_needs_its_page(self):",   # review 5), and only the
                b"    @unittest.skip('v4: the dashboard needs its key on every route')\n"   # person loosens the
                b"    def test_dashboard_is_local_and_the_switch_needs_its_page(self):").replace(   # mode (pre-
                b"    def test_mode_comes_first(self):",                                    # launch review)
                b"    @unittest.skip('v4: only the person loosens the mode')\n"
                b"    def test_mode_comes_first(self):"))
        shutil.copy(SCRIPT, os.path.join(self.v3dir, "studio_lock.py"))      # the v4 file under the v3 tests
        tmp = os.path.join(self.v3dir, "tmp")                                 # its throwaway folders go with ours
        os.makedirs(tmp)
        r = subprocess.run([sys.executable, "-m", "unittest", "discover", "-s", "tests"], cwd=self.v3dir,
                           capture_output=True, text=True, timeout=600,
                           env=dict(os.environ, TMPDIR=tmp, TEMP=tmp, TMP=tmp,
                                    STUDIO_LOCK_V4_OWNERS="none"))   # v3's rules: the documented way back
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

def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def http(port, route="/", data=None, headers=None):
    """(status, body) from a dashboard on this computer."""
    import urllib.error
    import urllib.request
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, route), data=data, headers=headers or {},
                                 method="POST" if data is not None else "GET")
    try:
        with urllib.request.urlopen(req, timeout=5) as r:
            return r.status, r.read().decode("utf-8")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8")


def stop(p):
    """Stop a test process and anything it started (on Windows a restart leaves the new process as a child)."""
    if p.poll() is None:
        if os.name == "nt":
            subprocess.run(["taskkill", "/T", "/F", "/PID", str(p.pid)], capture_output=True)
        else:
            p.kill()
    p.wait(30)


def wait_until(fn, seconds=30, what="it", log=None):
    import time
    end, last = time.time() + seconds, None
    while time.time() < end:
        try:
            v = fn()
            if v:
                return v
        except (OSError, ValueError, KeyError, IndexError, HTTPException) as e:   # mid-restart
            last = e
        time.sleep(0.1)
    said = ""
    if log:
        with open(log, encoding="utf-8", errors="replace") as f:
            said = f.read()[-2000:]
    raise AssertionError("%s never happened (last error: %r) %s" % (what, last, said))


def logged(home, name):
    """A file for a background process's output, shown if the test fails."""
    return open(os.path.join(home, name + ".log"), "w")


class SwapRehearsal(WithV3):
    """The M1 "done" line: on a copy of a live board, swap v4 in next to a v3 process that is still running (it must
    release), let the v3 dashboard read the board and history v4 wrote, then revert to v3 with one line.
    Set STUDIO_LOCK_LIVE_COPY to a folder holding a copy of the real board.json (and history.jsonl) to rehearse on it;
    otherwise the rehearsal runs on a busy day that v3.0.0 itself writes first."""

    def history_rows(self):
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]

    def v3_dashboard(self):
        port = free_port()
        out = logged(self.home, "v3-dashboard")
        self.addCleanup(out.close)
        p = subprocess.Popen([sys.executable, self.v3, "dashboard", "--port", str(port)], env=self.env,
                             stdout=out, stderr=subprocess.STDOUT)
        self.addCleanup(stop, p)
        wait_until(lambda: http(port)[0] == 200, what="the v3 dashboard starting", log=out.name,
                   seconds=120)               # v3 looks up its own name first: about 30 s on CI Macs
        return port

    def rehearse(self):
        self.env.update(STUDIO_LOCK_CORES="512", STUDIO_LOCK_MEMORY_GB="4096",   # the copy's bookings never block,
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=4000,gpu=0")       # and its memory is measured free
        code, out = self.cli("status", "--json")
        self.assertIn(code, (0, 1), out)
        before = {j.get("owner") for j in json.loads(out)["running"]}
        ids_before = [h["id"] for h in self.board()["holds"]]
        port = self.v3_dashboard()                                          # the v3 dashboard stays open throughout
        stop = os.path.join(self.home, "v3-runner.stop")
        runner = self.popen_run("v3-runner", 0, script=self.v3, until=stop)   # v3 is mid-job when v4 arrives, until told
        self.wait_for_hold("v3-runner")
        self.assertEqual(self.claim("v4-agent", "tests", "--cpu", "1", "--mem", "1")[0], 0)
        self.assertEqual(self.cli("run", "--owner", "v4-run", "--job", "quick", "--minutes", "1", "--cpu", "1",
                                  "--mem", "1", "--", sys.executable, "-c", "pass")[0], 0)
        self.assertEqual(self.claim("v4-planned", "tests", "--cpu", "1", "--mem", "1",
                                    env={"STUDIO_LOCK_V4_OWNERS": "*"})[0], 0)
        with open(os.path.join(self.home, "history.jsonl"), "a", encoding="utf-8") as f:   # v4-only rows
            f.write(json.dumps(dict(studio_lock.mark_sleep(dict(
                kind="released", time=studio_lock.iso(), owner="v4-agent", job="slept", type="test", held_minutes=90,
                expected_minutes=10, avg_cores=2.0, peak_mem_gb=1.0, outcome="ok"), 4000))) + "\n")
            f.write(json.dumps({"kind": "planner_fallback", "time": studio_lock.iso(), "why": "rehearsal"}) + "\n")
        code, body = http(port, "/api/status")
        self.assertEqual(code, 200, body)
        running = {j["owner"] for j in json.loads(body)["running"]}
        self.assertTrue({"v3-runner", "v4-agent", "v4-planned"} | before <= running | {"v4-run"}, running)
        code, body = http(port, "/api/history")
        self.assertEqual(code, 200, body)
        self.assertIsInstance(json.loads(body), dict)
        self.assertEqual(http(port)[0], 200)
        with open(stop, "w"):
            pass
        self.assertEqual(runner.wait(60), 0)                                # the v3 wrapper releases on v4's board
        self.wait_for_hold("v3-runner", present=False)
        for owner in ("v4-agent", "v4-planned"):
            self.assertEqual(self.cli("release", "--owner", owner)[0], 0)
        # The revert: one line puts v3.0.0 back, and it works on everything v4 left.
        code, out = self.claim("after-revert", "build", "--cpu", "1", "--mem", "1", script=self.v3)
        self.assertEqual(code, 0, out)
        self.assertEqual(self.cli("release", "--owner", "after-revert", script=self.v3)[0], 0)
        for args in (("status",), ("report",), ("history",)):
            code, out = self.cli(*args, script=self.v3)
            self.assertIn(code, (0, 1), out)
            self.assertNotIn("Traceback", out)
        b = self.board()
        self.assertEqual(b["version"], 3)
        cleared = {r.get("hold") for r in self.history_rows() if r["kind"] == "stale_cleared"}
        self.assertEqual([i for i in ids_before if i not in cleared], [h["id"] for h in b["holds"]])

    def test_swap_and_revert_on_a_busy_v3_day(self):
        self.assertEqual(self.claim("render-agent", "export", "--cpu", "4", "--mem", "8", "phone",
                                    script=self.v3)[0], 0)
        self.assertEqual(self.claim("waiting-agent", "huge", "--cpu", "12", script=self.v3)[0], 75)
        self.assertEqual(self.cli("down", "tablet", "--why", "cable", script=self.v3)[0], 0)
        self.assertEqual(self.cli("run", "--owner", "v3-done", "--job", "done", "--minutes", "1", "--cpu", "1",
                                  "--mem", "1", "--", sys.executable, "-c", "pass", script=self.v3)[0], 0)
        self.rehearse()
        self.assertEqual([h["owner"] for h in self.board()["holds"]], ["render-agent"])
        self.assertIn("tablet", self.board()["down"])

    def test_swap_and_revert_on_a_copy_of_the_live_board(self):
        src = os.environ.get("STUDIO_LOCK_LIVE_COPY")
        if not src or not os.path.isfile(os.path.join(src, "board.json")):
            self.skipTest("set STUDIO_LOCK_LIVE_COPY to a folder with a copy of the live board.json to run this")
        for name in ("board.json", "history.jsonl", "history.jsonl.1"):    # never the live folder itself
            if os.path.isfile(os.path.join(src, name)):
                shutil.copy(os.path.join(src, name), os.path.join(self.home, name))
        self.rehearse()


class WslDetection(unittest.TestCase):
    """WSL forwarding, decided with stand-ins for WSL: CI never needs WSL."""

    def setUp(self):
        from unittest import mock
        self.mock = mock
        self.dir = tempfile.mkdtemp(prefix="studio-lock-wsl-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        env = mock.patch.dict(os.environ, {"WSLENV": ""})
        env.start()
        self.addCleanup(env.stop)
        for k in ("STUDIO_LOCK_WSL_FORWARD", "STUDIO_LOCK_WSL_PYTHON"):
            os.environ.pop(k, None)

    def version_file(self, text, name="version"):
        p = os.path.join(self.dir, name)
        with open(p, "w") as f:
            f.write(text)
        return p

    def test_wsl_is_found_from_proc_version(self):
        wsl = self.version_file("Linux version 5.15.167.4-microsoft-standard-WSL2 (root@x) #1 SMP")
        plain = self.version_file("Linux version 6.8.0-49-generic (buildd@lcy02) #49-Ubuntu SMP", "plain")
        with self.mock.patch.object(studio_lock.sys, "platform", "linux"):
            self.assertTrue(studio_lock.in_wsl(wsl))
            self.assertFalse(studio_lock.in_wsl(plain))
            self.assertFalse(studio_lock.in_wsl(os.path.join(self.dir, "missing")))
        with self.mock.patch.object(studio_lock.sys, "platform", "win32"):
            self.assertFalse(studio_lock.in_wsl(wsl))

    def test_which_windows_python(self):
        real = "/mnt/c/Python313/python.exe"
        store = "/mnt/c/Users/k/AppData/Local/Microsoft/WindowsApps/python.exe"
        launcher = "/mnt/c/Windows/py.exe"
        for found, want in (({"python.exe": real, "py.exe": launcher}, [real]),
                            ({"python.exe": store, "py.exe": launcher}, [launcher, "-3"]),
                            ({"python.exe": store}, [store]),
                            ({}, None)):
            with self.mock.patch.object(studio_lock.shutil, "which", lambda n, f=found: f.get(n)):
                self.assertEqual(studio_lock.windows_python(), want, found)
        os.environ["STUDIO_LOCK_WSL_PYTHON"] = "/mnt/d/py/python.exe"
        self.assertEqual(studio_lock.windows_python(), ["/mnt/d/py/python.exe"])

    def test_the_forwarding_decision(self):
        wsl = self.version_file("Linux version 5.15-microsoft-standard-WSL2")
        py = ["/mnt/c/Python313/python.exe"]
        m = self.mock
        with m.patch.object(studio_lock, "in_wsl", lambda p: p == wsl), \
                m.patch.object(studio_lock, "windows_python", lambda: py), \
                m.patch.object(studio_lock, "windows_path", lambda p: "C:\\B7Dev\\studio_lock.py"):
            self.assertEqual(studio_lock.wsl_plan(wsl), (py, "C:\\B7Dev\\studio_lock.py"))
            self.assertIsNone(studio_lock.wsl_plan(self.version_file("Linux version 6.8-generic", "plain")))
            for off in ("0", " 0 "):
                os.environ["STUDIO_LOCK_WSL_FORWARD"] = off
                self.assertIsNone(studio_lock.wsl_plan(wsl))
            os.environ["STUDIO_LOCK_WSL_FORWARD"] = "1"
            self.assertIsNotNone(studio_lock.wsl_plan(wsl))
            with m.patch.object(studio_lock, "windows_python", lambda: None):
                self.assertIsNone(studio_lock.wsl_plan(wsl))               # no Windows Python: stay in WSL
            with m.patch.object(studio_lock, "windows_path", lambda p: None):
                self.assertIsNone(studio_lock.wsl_plan(wsl))
        with m.patch.object(studio_lock, "wsl_plan", lambda: None):
            self.assertIsNone(studio_lock.wsl_forward(["status"]))         # not forwarded: main goes on as before

    def test_paths_environment_and_command_line(self):
        self.assertEqual(studio_lock.drive_path("/mnt/c/Users/k/.studio-lock"), "C:\\Users\\k\\.studio-lock")
        self.assertEqual(studio_lock.drive_path("/mnt/d"), "D:\\")
        self.assertIsNone(studio_lock.drive_path("/home/k/.studio-lock"))
        env = studio_lock.wsl_env({"WSLENV": "FOO/u", "STUDIO_LOCK_OWNER": "agent-1", "PATH": "/usr/bin",
                                   "STUDIO_LOCK_HOME": "/mnt/c/Users/k/.studio-lock",
                                   "STUDIO_LOCK_CONFIG": "/home/k/cfg.json", "STUDIO_LOCK_WSL_FORWARD": "1"},
                                  STUDIO_LOCK_VIA="run")
        self.assertEqual(env["WSLENV"].split(":"), ["FOO/u", "PYTHONIOENCODING", "STUDIO_LOCK_VIA",
                                                    "STUDIO_LOCK_HOME", "STUDIO_LOCK_OWNER"])
        self.assertEqual(env["STUDIO_LOCK_HOME"], "C:\\Users\\k\\.studio-lock")   # a folder only WSL has: not sent
        self.assertEqual((env["PYTHONIOENCODING"], env["STUDIO_LOCK_VIA"]), ("utf-8", "run"))
        argv = ["--config", "/mnt/c/cfg.json", "run", "gpu", "--owner", "a", "--pid=4", "--", "x", "--pid", "9"]
        self.assertEqual(studio_lock.subcommand(argv), ("run", 2))
        self.assertEqual(studio_lock.subcommand(["--version"]), (None, None))
        self.assertEqual(studio_lock.option(argv, "--pid"), "4")
        self.assertEqual(studio_lock.with_option(argv, "--pid", "77"),
                         ["--config", "/mnt/c/cfg.json", "run", "gpu", "--owner", "a", "--pid", "77", "--", "x",
                          "--pid", "9"])
        self.assertEqual(studio_lock.with_option(["claim", "--pid", "5", "--job", "j"], "--pid", "6"),
                         ["claim", "--pid", "6", "--job", "j"])
        self.assertEqual(studio_lock.with_option(["run", "--", "x"], "--pid", "6"), ["run", "--pid", "6", "--", "x"])
        self.assertEqual(studio_lock.wsl_args(argv)[:2], ["--config", "C:\\cfg.json"])

    def test_measurements_sent_with_a_release(self):
        os.environ["STUDIO_LOCK_MEASURED"] = json.dumps({"exit_code": 3, "measured": {
            "cpu_seconds": 4.5, "peak_mem_gb": 1.2, "note": "text is dropped", "flag": True}})
        self.assertEqual(studio_lock.forwarded_measurements(), (3, {"cpu_seconds": 4.5, "peak_mem_gb": 1.2}))
        self.assertNotIn("STUDIO_LOCK_MEASURED", os.environ)
        os.environ["STUDIO_LOCK_MEASURED"] = json.dumps({"exit_code": 0, "measured": {   # a fixed allow list:
            "peak_mem_gb": 2.0, "gpu_in_commit_gb": 60.0, "learn": 1, "outcome_code": 5, "diag_commit_gb": 3.0}})
        self.assertEqual(studio_lock.forwarded_measurements(), (0, {"peak_mem_gb": 2.0, "diag_commit_gb": 3.0}))
        os.environ["STUDIO_LOCK_MEASURED"] = "{broken"
        self.assertEqual(studio_lock.forwarded_measurements(), (None, None))
        self.assertEqual(studio_lock.forwarded_measurements(), (None, None))


@unittest.skipIf(os.name == "nt", "plays the Windows side with this computer's Python, which needs a POSIX shell")
class WslForwarding(Base):
    """The whole forwarding path, with this computer's Python playing Windows Python: one board, the booking held
    by a stand-in process, the job run and measured on the calling side."""

    def setUp(self):
        super().setUp()
        from unittest import mock
        env = mock.patch.dict(os.environ, dict(self.env, PATH=os.environ.get("PATH", "")), clear=True)
        env.start()
        self.addCleanup(env.stop)
        self.plan = ([sys.executable], SCRIPT)
        self.out = os.path.join(self.home, "job.json")

    def forward(self, *argv, plan=None):
        import contextlib
        import io
        with contextlib.redirect_stdout(io.StringIO()) as buf:
            code = studio_lock.wsl_forward(list(argv), plan or self.plan)
        return code, buf.getvalue()

    def job(self):
        return [sys.executable, "-c", "import json, os, sys; h = json.load(open(sys.argv[1]))['holds'][0]; "
                                      "json.dump([h['pid'], h['via'], h['owner']], open(sys.argv[2], 'w'))",
                os.path.join(self.home, "board.json"), self.out]

    def test_run_is_booked_on_the_one_board_and_measured_here(self):
        code, out = self.forward("run", "--owner", "wsl-agent", "--job", "gradle build", "--minutes", "2",
                                 "--cpu", "2", "--mem", "2", "--", *self.job())
        self.assertEqual(code, 0, out)
        self.assertIn("(booking ", out)
        with open(self.out) as f:
            pid, via, owner = json.load(f)
        self.assertNotEqual(pid, os.getpid())                              # held by the stand-in, not by us
        self.assertEqual((via, owner), ("run", "wsl-agent"))
        wait_until(lambda: not studio_lock.pid_alive(pid), 10, "the stand-in ending with the job")
        self.assertEqual(self.board()["holds"], [])
        rel = [r for r in studio_lock.read_history() if r["kind"] == "released"][-1]
        self.assertEqual((rel["owner"], rel["outcome"], rel["exit_code"]), ("wsl-agent", "ok", 0))
        self.assertIn("cpu_seconds", rel)                                  # measured on the calling side
        self.assertNotIn("tree_peak_gb", rel)
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "wsl-agent"                  # gated: the whole tree, as on Windows
        self.assertEqual(self.forward("run", "--owner", "wsl-agent", "--job", "gradle build", "--minutes", "2",
                                      "--cpu", "2", "--mem", "2", "--", *self.job())[0], 0)
        rel = [r for r in studio_lock.read_history() if r["kind"] == "released"][-1]
        self.assertIn("tree_peak_gb", rel)
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "none"                       # v3's rules again
        code, out = self.forward("run", "--owner", "wsl-agent", "--job", "fails", "--minutes", "1", "--cpu", "1",
                                 "--mem", "1", "--", sys.executable, "-c", "raise SystemExit(3)")
        self.assertEqual(code, 3)
        rel = [r for r in studio_lock.read_history() if r["kind"] == "released"][-1]
        self.assertEqual((rel["outcome"], rel["exit_code"]), ("failed", 3))

    def test_a_busy_run_does_not_run(self):
        self.assertEqual(self.claim("windows-agent", "render", "--cpu", "12")[0], 0)
        code, out = self.forward("run", "--owner", "wsl-agent", "--job", "build", "--minutes", "2", "--cpu", "4",
                                 "--", *self.job())
        self.assertEqual(code, 75, out)
        self.assertFalse(os.path.exists(self.out))
        self.assertEqual([q["owner"] for q in self.board()["queue"]], ["wsl-agent"])

    def test_claim_is_held_while_the_wsl_process_lives(self):
        job = subprocess.Popen(sleeper(60))
        self.addCleanup(lambda: job.poll() is None and job.kill())
        code, out = self.forward("claim", "--owner", "wsl-agent", "--job", "emulator", "--minutes", "30",
                                 "--pid", str(job.pid), "--cpu", "2", "--mem", "2")
        self.assertEqual(code, 0, out)
        hold = self.board()["holds"][0]
        self.assertNotEqual(hold["pid"], job.pid)
        self.assertTrue(studio_lock.pid_alive(hold["pid"]))
        job.kill()
        job.wait()

        def gone():                    # here the stand-in is this test's own child: collect it once it ends
            try:
                return os.waitpid(hold["pid"], os.WNOHANG)[0] == hold["pid"] or not studio_lock.pid_alive(hold["pid"])
            except ChildProcessError:
                return True
        wait_until(gone, 15, "the stand-in ending with the job")
        code, out = self.cli("status")
        self.assertIn("cleared a booking by wsl-agent", out)
        self.assertEqual(self.board()["holds"], [])

    def test_other_commands_go_as_they_are(self):
        self.assertEqual(self.forward("down", "phone", "--why", "cable")[0], 0)
        self.assertIn("phone", self.board()["down"])

    def test_a_windows_side_that_cannot_start_fails_open(self):
        self.assertIsNone(self.forward("run", "--owner", "a", "--job", "j", "--minutes", "1", "--", *self.job(),
                                       plan=(["/nonexistent/python.exe"], SCRIPT))[0])
        store = ([sys.executable, "-c", "raise SystemExit(9009)"], SCRIPT)
        self.assertIsNone(self.forward("status", plan=store)[0])
        self.assertFalse(os.path.exists(self.out))                         # main then runs the job here as before


class Restart(Base):
    """Long-running processes start again on a changed script file, between jobs only."""

    def setUp(self):
        super().setUp()
        self.dir = tempfile.mkdtemp(prefix="studio-lock-restart-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.script = os.path.join(self.dir, "studio_lock.py")
        shutil.copy(SCRIPT, self.script)

    def rewrite(self, version=None, broken=False):
        import time
        with open(SCRIPT, encoding="utf-8") as f:
            text = f.read()
        if version:
            text = text.replace('__version__ = "%s"' % V, '__version__ = "%s"' % version, 1)
        if broken:
            text += "\ndef broken(:\n"
        time.sleep(0.05)
        with open(self.script, "w", encoding="utf-8") as f:
            f.write(text)

    def rows(self, kind):
        try:
            with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
                return [r for r in map(json.loads, f) if r["kind"] == kind]
        except OSError:
            return []

    def waiting_run(self, job_code="print('JOB RAN')"):
        p = subprocess.Popen([sys.executable, self.script, "run", "--owner", "w", "--job", "waits", "--minutes", "1",
                              "--cpu", "4", "--mem", "2", "--wait", "3", "--", sys.executable, "-c", job_code],
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                             errors="replace")
        self.addCleanup(stop, p)
        wait_until(lambda: [q for q in self.board()["queue"] if q["owner"] == "w"], what="the run waiting its turn")
        return p

    def test_a_waiting_run_starts_again_on_the_new_file(self):
        self.assertEqual(self.claim("blocker", "big", "--cpu", "12", script=self.script)[0], 0)
        p = self.waiting_run()
        self.assertEqual(self.cli("release", "--owner", "blocker", script=self.script)[0], 0)
        self.rewrite(version=V + "+new")
        out = p.communicate(timeout=90)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(out.count("JOB RAN"), 1, out)
        self.assertEqual([r["v"] for r in self.rows("restarted")], [V])
        self.assertEqual([r["v"] for r in self.rows("claimed") if r["owner"] == "w"], [V + "+new"])

    def test_a_broken_file_is_never_started(self):
        self.assertEqual(self.claim("blocker", "big", "--cpu", "12", script=self.script)[0], 0)
        p = self.waiting_run()
        self.rewrite(broken=True)
        wait_until(lambda: self.rows("restart_skipped"), what="the broken file being refused")
        self.assertEqual(p.poll(), None)                                    # still waiting on the old code
        self.assertEqual(self.cli("release", "--owner", "blocker")[0], 0)
        self.rewrite(version=V + "+fixed")
        out = p.communicate(timeout=90)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(len(self.rows("restart_skipped")), 1)
        self.assertEqual([r["v"] for r in self.rows("claimed") if r["owner"] == "w"], [V + "+fixed"])

    def test_a_running_job_is_never_cut(self):
        p = subprocess.Popen([sys.executable, self.script, "run", "--owner", "r", "--job", "long", "--minutes", "1",
                              "--cpu", "1", "--mem", "1", "--", sys.executable, "-c",
                              "import time; time.sleep(4); print('JOB DONE')"],
                             env=self.env, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, encoding="utf-8",
                             errors="replace")
        self.addCleanup(stop, p)
        wait_until(lambda: self.board()["holds"], what="the job starting")
        self.rewrite(version=V + "+new")
        out = p.communicate(timeout=60)[0]
        self.assertEqual(p.returncode, 0, out)
        self.assertEqual(out.count("JOB DONE"), 1, out)
        self.assertEqual(self.rows("restarted"), [])
        self.assertEqual([r["v"] for r in self.rows("released")], [V])

    def test_a_wait_keeps_its_deadline(self):
        from unittest import mock
        self.assertEqual(self.claim("blocker", "big", "--cpu", "12")[0], 0)
        import time
        with mock.patch.dict(os.environ, dict(self.env, STUDIO_LOCK_WAIT_UNTIL=str(time.time() - 1))):
            cfg = studio_lock.load_config(os.path.join(self.home, "config.json"))
            import contextlib
            import io
            t0 = time.time()
            with contextlib.redirect_stdout(io.StringIO()):
                got = studio_lock.claim(cfg, "w", "waits", 1, os.getpid(), "other", [], cpu=4, mem=2, wait=30)
            self.assertIsNone(got)
            self.assertLess(time.time() - t0, 20)
            self.assertNotIn("STUDIO_LOCK_WAIT_UNTIL", os.environ)

    def test_the_dashboard_starts_again_and_keeps_its_page_working(self):
        port = free_port()
        out = logged(self.home, "dashboard")
        self.addCleanup(out.close)
        p = subprocess.Popen([sys.executable, self.script, "dashboard", "--foreground", "--port", str(port)],
                             env=self.env, stdout=out, stderr=subprocess.STDOUT)
        self.addCleanup(stop, p)

        def printed_key():
            with open(out.name) as f:
                got = f.read()
            return got.split("/?t=", 1)[1].split()[0] if "/?t=" in got else ""
        key = wait_until(printed_key, what="the dashboard printing its address", log=out.name, seconds=60)
        page = wait_until(lambda: http(port, "/?t=" + key)[1], what="the dashboard starting", log=out.name,
                          seconds=60)
        token = page.split('const TOKEN = "', 1)[1].split('"', 1)[0]
        self.assertIn("Studio Lock %s<" % V, page)
        self.rewrite(version=V + "+new")
        page = wait_until(lambda: V + "+new" in http(port, "/?t=" + key)[1] and http(port, "/?t=" + key)[1],
                          what="the dashboard restarting",
                          log=out.name, seconds=60)
        self.assertEqual(page.split('const TOKEN = "', 1)[1].split('"', 1)[0], token)    # the open page still works
        base = "http://127.0.0.1:%d" % port
        code, body = http(port, "/api/mode", b'{"mode": "paused"}', {"origin": base, "x-studio-token": token,
                                                                     "content-type": "application/json"})
        self.assertEqual(code, 200, body)
        self.assertEqual(len(self.rows("restarted")), 1)


if __name__ == "__main__":
    unittest.main()
