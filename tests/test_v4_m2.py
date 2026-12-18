"""Studio Lock 4, milestone 2 (run more in parallel, zero config). Run: python -m unittest discover tests
Each test uses a throwaway folder and pins the machine's size and load, so results don't depend on this computer."""
import argparse
import contextlib
import datetime
import io
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.abspath(os.path.join(HERE, "..", "studio_lock.py"))
sys.path.insert(0, os.path.join(HERE, ".."))
import studio_lock as sl  # noqa: E402

AGENT_VARS = [k for k in os.environ if k.startswith(("CLAUDE", "CODEX_", "GEMINI_", "CURSOR_", "OPENCODE"))]


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-m2-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(shutil.rmtree, self.home + "-private", True)   # its private folder
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", PATH="", STUDIO_LOCK_WSL_FORWARD="0")
        for k in ["STUDIO_LOCK_CONFIG", "STUDIO_LOCK_OWNER", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY"] + AGENT_VARS:
            self.env.pop(k, None)
        # Studio Lock 4's rules are the default since 4.0.0-beta.1. These tests compare an owner on v4's rules
        # (self.v4()) with one on v3's, so v3's are asked for here the documented way (docs/ROLLOUT.md).
        self.env["STUDIO_LOCK_V4_OWNERS"] = "none"
        self.config({"keep_cores": 4, "keep_memory_gb": 16})
        self.pid = str(os.getpid())
        self.cwd = os.path.join(self.home, "My-App")
        os.makedirs(self.cwd)

    def config(self, machine, resources=None):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": machine, "resources": resources or {"phone": {}}}, f)

    def cli(self, *args, env=None, cwd=None):
        p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, encoding="utf-8",
                           errors="replace", env=dict(self.env, **(env or {})), timeout=120, cwd=cwd or self.cwd)
        return p.returncode, p.stdout + p.stderr

    def claim(self, owner, job, *extra, env=None):
        return self.cli("claim", *extra, "--owner", owner, "--job", job, "--minutes", "30", "--pid", self.pid,
                        env=env)

    def v4(self, **more):
        return dict({"STUDIO_LOCK_V4_OWNERS": "*"}, **more)

    def board(self):
        with open(os.path.join(self.home, "board.json"), encoding="utf-8") as f:
            return json.load(f)

    def rows(self, kind=None):
        try:
            with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
                rows = [json.loads(x) for x in f if x.strip()]
        except OSError:
            return []
        return [r for r in rows if kind is None or r.get("kind") == kind]

    def age_holds(self, minutes=3):
        """The running jobs on the board have run a while: past their first minutes, when a job counts at its booking
        however small its first reading (job_fresh)."""
        b = self.board()
        for h in b["holds"]:
            h["started"] = sl.iso(sl.now() - datetime.timedelta(minutes=minutes))
        with open(os.path.join(self.home, "board.json"), "w", encoding="utf-8") as f:
            json.dump(b, f)

    def in_home(self):
        """Point this process at the test folder (for calling functions directly)."""
        patch = mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k.startswith("STUDIO_LOCK")})
        patch.start()
        self.addCleanup(patch.stop)


def released(owner, job, mem, n=3, cmd_key=None, kit=False, **more):
    rows = []
    for i in range(n):
        r = {"kind": "released", "time": sl.iso(), "job": job, "job_key": sl.job_key(job), "held_minutes": 4.0,
             "expected_minutes": 5, "avg_cores": 1.5, "peak_mem_gb": mem, "outcome": "ok", "hold": "h%d" % i}
        r.update({"app": owner, "task_type": "test"} if kit else {"owner": owner, "type": "test"})
        if cmd_key:
            r["cmd_key"] = cmd_key
        r.update(more)
        rows.append(r)
    return rows


def write_rows(p, rows):
    with open(p, "a", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r) + "\n")


class Version(unittest.TestCase):
    def test_version(self):
        self.assertEqual(sl.__version__, "4.0.0-beta.1")              # the first public pre-release
        p = subprocess.run([sys.executable, SCRIPT, "--version"], capture_output=True, text=True, timeout=60)
        self.assertEqual(p.stdout.strip(), "studio_lock 4.0.0-beta.1")


class ZeroFlags(Base):
    def test_fingerprint_is_the_kit_format(self):
        with mock.patch.object(sl.os, "getcwd", lambda: os.path.join("x", "Lumin-Android")):
            self.assertEqual(sl.cmd_fingerprint([os.path.join("tools", "Gradlew.bat"), "assembleDebug",
                                                 "/home/k/app2/build.gradle", "--max-workers=12"]),
                             "lumin-android: gradlew assembleDebug build.gradle --max-workers=#")
        self.assertIsNone(sl.cmd_fingerprint(None))

    def test_type_from_the_command(self):
        for cmd, want in ((["./gradlew", "assembleDebug"], "build"), (["gradle", "test"], "test"),
                          (["gradlew.bat", ":app:testDebugUnitTest"], "test"), (["xcodebuild", "-scheme", "A"], "build"),
                          (["cargo", "build"], "build"), (["cargo", "test"], "test"), (["npm", "run", "build"], "build"),
                          (["npx", "vite", "build"], "build"), (["npm", "test"], "test"),
                          (["npm", "run", "test:e2e"], "test"), (["python", "-m", "pytest", "-x"], "test"),
                          (["npx", "jest"], "test"), (["pnpm", "vitest", "run"], "test"),
                          (["ollama", "run", "llama3"], "ai"), (["blender", "-b", "a.blend"], "render"),
                          (["ffmpeg", "-i", "a.mp4", "b.webm"], "render"), (["sh", "-c", "npm run build"], "build"),
                          (["git", "status"], "other")):
            self.assertEqual(sl.infer_type(cmd), want, cmd)

    def test_owner(self):
        with mock.patch.object(sl, "parent_agent", lambda: None), \
                mock.patch.object(sl.os, "getcwd", lambda: os.path.join("x", "Health-Trail")):
            self.assertEqual(sl.infer_owner({"STUDIO_LOCK_OWNER": "B7 BASE"}), "B7 BASE")
            # CLAUDECODE alone is also set in a person's IDE terminal (Claude Code docs, env-vars): not an agent name
            self.assertEqual(sl.infer_owner({"CLAUDECODE": "1"}), "health-trail")
            self.assertEqual(sl.infer_owner({"CLAUDECODE": "1", "CLAUDE_CODE_CHILD_SESSION": "1"}),
                             "claude@health-trail")
            self.assertEqual(sl.infer_owner({"CODEX_SANDBOX": "seatbelt"}), "codex@health-trail")
            self.assertEqual(sl.infer_owner({}), "health-trail")
            with mock.patch.object(sl, "parent_agent", lambda: "gemini"):
                self.assertEqual(sl.infer_owner({}), "gemini@health-trail")
        self.assertEqual(sl.agent_in("node /usr/lib/node_modules/@anthropic-ai/claude-code/cli.js"), "claude")
        self.assertEqual(sl.agent_in("C:\\Users\\k\\.local\\bin\\claude.exe --resume"), "claude")
        self.assertEqual(sl.agent_in("/opt/homebrew/bin/codex exec"), "codex")
        self.assertIsNone(sl.agent_in("python /home/claude/tool.py"))     # a folder named claude is not an agent

    def test_run_needs_no_flags(self):
        code, out = self.cli("run", "--", sys.executable, "-c", "print('JOB RAN')")
        self.assertEqual(code, 0, out)
        self.assertIn("JOB RAN", out)
        self.assertNotIn("error:", out)
        for line in out.splitlines():                                   # every Studio Lock line says what to do
            if line.startswith("studio_lock:"):
                self.assertTrue(any(w in line for w in ("Nothing", "Running it now", "Next:", "nothing")), line)
        claimed, rel = self.rows("claimed")[-1], self.rows("released")[-1]
        self.assertTrue(claimed["owner"].endswith("my-app"), claimed["owner"])
        self.assertEqual(claimed["type"], "other")
        self.assertTrue(claimed["job"].startswith("my-app: python"), claimed["job"])
        self.assertEqual(claimed["cmd_key"], claimed["job"])
        self.assertEqual(rel["cmd_key"], claimed["job"])
        self.assertEqual(claimed["expected_minutes"], sl.TYPE_MINUTES["other"])
        code, out = self.cli("run", "--", sys.executable, "-c", "print(1)", env={"STUDIO_LOCK_OWNER": "lumin"})
        self.assertEqual(self.rows("claimed")[-1]["owner"], "lumin")

    def test_secrets_never_reach_the_job_name(self):
        for text, gone in (("a: curl -H Authorization: Bearer abc.def https://x", "abc.def"),
                           ("a: git clone https://karim:hunter2@github.com/x", "hunter2"),
                           ("a: deploy --token s3cr3t --api-key=zzz", "s3cr3t"), ("a: x API_KEY=zzz9", "zzz9"),
                           ("a: x GITHUB_TOKEN=ghp_abcdefghijk#", "ghp_"), ("a: run " + "f" * 40, "f" * 40)):
            self.assertNotIn(gone, sl.redact(text))
        for keep in ("a: npm run test:e#e", "a: gradlew assembleDebug --max-workers=#", "a: pytest -k auth_test"):
            self.assertEqual(sl.redact(keep), keep)
        code, out = self.cli("run", "--json", "--", sys.executable, "-c", "pass", "--password", "hunter2",
                             env=self.v4())
        self.assertNotIn("hunter2", out + json.dumps(self.rows()))
        self.assertNotIn("hunter", json.dumps(self.rows()))                       # not even with # for digits
        self.assertIn("--password ***", self.rows("claimed")[0]["cmd_key"])       # the fingerprint is redacted too

    def test_named_jobs_outside_the_gate_keep_the_v3_type(self):
        code, out = self.cli("run", "--owner", "kit", "--job", "nightly gates", "--minutes", "5", "--json", "--",
                             sys.executable, "-c", "pass", "gradlew")
        self.assertEqual(json.loads(out.splitlines()[0])["type"], "other", out)
        code, out = self.cli("run", "--owner", "kit", "--job", "nightly gates", "--minutes", "5", "--json", "--",
                             "gradlew", "build", env=self.v4())
        self.assertIn('"type": "build"', out.splitlines()[0])

    def test_json_output(self):
        code, out = self.cli("run", "--json", "--", sys.executable, "-c", "print('plain job output')",
                             env=self.v4())
        self.assertEqual(code, 0, out)
        lines = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
        self.assertEqual([x["state"] for x in lines], ["booked", "finished"])
        self.assertTrue(all("message" in x and x["studio_lock"] == sl.__version__ for x in lines))
        self.assertIn("plain job output", out)
        code, out = self.cli("claim", "--json", "--owner", "a", "--job", "j", "--minutes", "5", "--pid", self.pid,
                             "--cpu", "12")
        self.assertEqual(json.loads(out)["state"], "booked")
        code, out = self.cli("claim", "--json", "--owner", "b", "--job", "j", "--minutes", "5", "--pid", self.pid,
                             "--cpu", "4")
        self.assertEqual(code, 75)
        busy = json.loads(out.splitlines()[-1])
        self.assertEqual((busy["state"], busy["exit_code"]), ("busy", 75))
        self.assertIn("next", busy)
        code, out = self.cli("release", "--json", "--owner", "a")
        self.assertEqual(json.loads(out)["state"], "released")

    def test_studio_lock_trouble_never_stops_the_job(self):
        self.in_home()

        def broken(*a, **k):
            raise RuntimeError("something inside Studio Lock broke")
        a = argparse.Namespace(owner="x", job=None, minutes=None, task_type=None, resources=[], cpu=None, mem=None,
                               gpu=False, wait=0)
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        with mock.patch.object(sl, "claim", broken), contextlib.redirect_stdout(io.StringIO()) as out:
            code = sl.run_command(cfg, a, [sys.executable, "-c", "raise SystemExit(4)"])
        self.assertEqual(code, 4)                                       # the job ran anyway
        self.assertIn("ran unbooked because Studio Lock hit an error (RuntimeError: something inside", out.getvalue())
        self.assertEqual(self.rows("ran_unbooked")[0]["why"], "RuntimeError: something inside Studio Lock broke")

    def test_a_busy_board_is_not_an_error(self):
        self.assertEqual(self.claim("a", "big", "--cpu", "12")[0], 0)
        code, out = self.cli("run", "--cpu", "8", "--", sys.executable, "-c", "print('NO')")
        self.assertEqual(code, 75, out)
        self.assertNotIn("NO\n", out)
        self.assertNotIn("ran unbooked", out)


class SoftProcessorHardMemory(Base):
    def test_cores_are_soft_for_v4_owners_only(self):
        self.assertEqual(self.claim("tests-1", "tests", "--cpu", "12", "--mem", "4")[0], 0)
        code, out = self.claim("v3-agent", "tests", "--cpu", "4", "--mem", "4")
        self.assertEqual(code, 75)
        self.assertIn("not enough room", out)                           # exact v3 rules outside the gate
        code, out = self.claim("v4-agent", "tests", "--cpu", "4", "--mem", "4", env=self.v4())
        self.assertEqual(code, 0, out)                                  # cores are soft: memory fits, it starts
        h = next(h for h in self.board()["holds"] if h["owner"] == "v4-agent")
        self.assertEqual((h["cpu"], h["soft_cpu"]), (0, 4))             # 0 on the board, the ask kept for reports
        code, out = self.claim("v4-heavy", "build", "--type", "build", "--mem", "8",
                               env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=95,avail=40,gpu=0"))
        self.assertEqual(code, 0, out)          # never slower (Dec 17): away, a busy processor is no reason to wait;
        self.assertNotIn("busy right now", out)  # jobs run below normal priority (test_v4_never_slower)

    def test_soft_cores_never_starve_v3_agents(self):
        for i in range(3):                                              # 18 soft cores asked of a 12-core budget
            self.assertEqual(self.claim("v4-%d" % i, "build", "--type", "build", "--cpu", "6", "--mem", "4",
                                        env=self.v4(STUDIO_LOCK_V4_OWNERS="v4-0,v4-1,v4-2"))[0], 0)
        code, out = self.claim("v3-agent", "lint", "--cpu", "1", "--mem", "1")
        self.assertEqual(code, 0, out)                                  # the v3 rules still see 12 free cores
        self.assertEqual(sum(h["cpu"] for h in self.board()["holds"]), 1)
        self.assertEqual(self.cli("status")[0], 0)

    def test_memory_is_hard(self):
        self.assertEqual(self.claim("a", "export", "--cpu", "1", "--mem", "30", env=self.v4())[0], 0)
        self.age_holds()
        code, out = self.claim("b", "big", "--cpu", "1", "--mem", "20",   # the 30 GB job now uses what it booked:
                               env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=5,avail=10"))   # 10 GB measured free
        self.assertEqual(code, 75)
        self.assertIn("waiting for memory: starting now would leave 0.0 GB of memory free, below the 6.4 GB floor", out)
        os.remove(os.path.join(self.home, "guard.json"))                # (no recent fall: test_v4_never_slower)
        code, out = self.claim("c", "mid", "--cpu", "1", "--mem", "17", env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=5,avail=20"))
        self.assertEqual(code, 75)                                      # what is free now, never the bookings
        self.assertIn("would leave 3.0 GB of memory free, below the 6.4 GB floor (10% of 64 GB or 4 GB, the larger); "
                      "20.0 GB is free now, this job may use 17.0 GB", out)
        code, out = self.claim("c", "mid", "--cpu", "1", "--mem", "2",
                               env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=5,avail=30,pressure=critical"))
        self.assertIn("critical memory pressure", out)
        try:                                    # the guard keeps holding starts for a while after a critical reading;
            os.remove(os.path.join(self.home, "guard.json"))   # on a slow runner (x64 under emulation) it ticks
        except OSError:                         # again before the next claim and holds that one too
            pass
        code, out = self.claim("c", "mid", "--cpu", "1", "--mem", "2",
                               env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=5,avail=30,commit=2"))
        self.assertIn("commit limit", out)
        self.assertEqual(self.claim("c", "mid", "--cpu", "1", "--mem", "2", env=self.v4())[0], 0)

    def test_the_floor_is_left_free(self):
        self.in_home()                          # never slower (Dec 17): one floor, present or away, no kept share
        self.assertEqual(sl.memory_floor(64.0), 6.4)                    # 10% of the memory
        self.assertEqual(sl.memory_floor(16.0), 4.0)                    # or 4 GB, the larger
        self.assertEqual(sl.memory_floor(5.0), 3.0)                     # 60% on a very small computer
        m = {"memory_gb": 64.0, "floor_gb": 6.4}
        r = sl.memory_room(m, {"avail_gb": 50.0}, {"holds": [{"mem_gb": 10}]})
        self.assertEqual((r["room_gb"], r["coming_gb"]), (43.6, 0.0))   # a booking is not a measured use


class FairTurns(Base):
    def test_two_long_waiters_never_yield_to_each_other(self):
        import datetime
        t = lambda mins: sl.iso(sl.now() - datetime.timedelta(minutes=mins))
        for env in ({"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=24"}, self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=24")):
            b = {"version": 3, "down": {}, "holds": [
                {"id": "r1", "owner": "running", "job": "x", "type": "build", "resources": [], "cpu": 0, "mem_gb": 30,
                 "gpu": False, "started": t(3), "expected_minutes": 60, "pid": os.getpid(),
                 "host": socket.gethostname()}], "queue": [
                {"owner": o, "job": "build", "type": "build", "resources": [], "cpu": 6, "mem_gb": 10, "gpu": False,
                 "since": since, "seen": t(0), "expected_minutes": 10}
                for o, since in (("a", t(50)), ("b", sl.iso((sl.now() - datetime.timedelta(minutes=40)).astimezone(
                    datetime.timezone(datetime.timedelta(hours=-11))))))]}          # another offset: times, not text
            with open(os.path.join(self.home, "board.json"), "w") as f:
                json.dump(b, f)
            code, out = self.claim("b", "build", "--cpu", "6", "--mem", "10", env=env)
            self.assertEqual(code, 75, out)
            self.assertIn("waiting behind a", out)
            code, out = self.claim("a", "build", "--cpu", "6", "--mem", "10", env=env)
            self.assertEqual(code, 0, out)


class OwnerSwitch(Base):
    def test_one_switch_with_the_kit(self):
        kit = os.path.join(self.home, "B7Dev", "studio_owner.json")
        os.makedirs(os.path.dirname(kit))                               # the kit's folder (never made by Studio Lock)
        env = {"STUDIO_LOCK_OWNER_FILE": kit}
        self.assertEqual(self.cli("mode", "using", "--hours", "2", env=env)[0], 0)
        with open(kit, encoding="utf-8") as f:
            o = json.load(f)
        self.assertEqual(sorted(o), ["by", "mode", "set", "until"])     # the kit's own format
        self.assertEqual(o["mode"], "using")
        with open(kit, "w", encoding="utf-8") as f:                    # the kit's admin board pauses
            json.dump({"mode": "paused", "set": sl.iso(), "by": "Karim", "until": None}, f)
        code, out = self.claim("a", "x", "--mem", "1", env=env)
        self.assertEqual(code, 75)
        self.assertIn("paused", out)                                    # the stricter of the two counts
        self.assertEqual(self.claim("a", "x", "--mem", "1")[0], 75)      # without the variable: mode.json says using
        self.assertEqual(self.cli("mode", "normal", env=dict(env, CLAUDECODE="1"))[0], 1)   # only the person loosens
        with mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k.startswith("STUDIO_LOCK")}), \
                mock.patch.dict(os.environ, env):
            sl.set_mode("normal", by="the person")                     # as the person's own terminal would
        self.assertEqual(self.claim("a", "x", "--mem", "1", env=env)[0], 0)


class LegacySheets(Base):
    def sheet(self, name, **fields):
        p = os.path.join(self.home, name)
        with open(p, "w", encoding="utf-8") as f:
            json.dump(dict({"app": "Health Trail", "job": "install", "started": sl.iso(), "expected_minutes": 10,
                            "pid": os.getpid(), "machine": socket.gethostname()}, **fields), f)
        return p

    def test_the_kit_phone_sheet_and_a_v2_whole_pc_sheet(self):
        phone, pc = self.sheet("phone_lock.json"), self.sheet("studio_lock.json", app="Studio Lock v3")
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": {"keep_cores": 4, "keep_memory_gb": 16},
                       "legacy_pc_sheet": pc, "resources": {"phone": {"legacy_sheet": phone}}}, f)
        for env in ({}, self.v4()):
            code, out = self.claim("a", "x", "phone", "--mem", "1", env=env)
            self.assertEqual(code, 75, out)
            self.assertIn("phone is signed out by Health Trail", out)
            self.assertEqual(self.claim("a", "y", "--mem", "1", env=env)[0], 0, "v3's own mirror doesn't count")
            self.cli("release", "--owner", "a", "--all")
        self.sheet("studio_lock.json", app="Old App")
        code, out = self.claim("a", "y", "--mem", "1")
        self.assertEqual(code, 75)
        self.assertIn("whole computer is held by Old App", out)
        self.sheet("studio_lock.json", app="Old App", pid=99999999)     # its process is gone: free
        self.sheet("phone_lock.json", started=sl.iso(sl.now() - __import__("datetime").timedelta(minutes=80)))
        self.assertEqual(self.claim("a", "x", "phone", "--mem", "1")[0], 0)


class SmallMachine(Base):
    def setUp(self):
        super().setUp()
        self.env.update(STUDIO_LOCK_MEMORY_GB="8", STUDIO_LOCK_CORES="8", STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=6")
        self.config({"keep_memory_gb": 1})                              # asks for too little: 4 GB stays

    def test_eight_gigabytes(self):
        self.in_home()
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        m = sl.machine(cfg, v4=True)
        self.assertEqual((m["keep_memory_gb"], m["budget_memory_gb"]), (4.0, 4.0))
        self.assertEqual(sl.machine(cfg)["keep_memory_gb"], 1.0)        # outside the gate: as configured (v3)
        self.assertEqual(sl.type_default("test", m)[1], 3.0)            # 6 GB on 16 GB and up, 3 GB here
        self.assertEqual(sl.type_default("build", m)[1], 4.0)
        self.assertEqual(self.claim("a", "unit tests", "--type", "test",          # 7.5 GB free: 4.5 GB left
                                    env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=7.5"))[0], 0)
        self.age_holds()
        os.remove(os.path.join(self.home, "guard.json"))                # (no recent fall: test_v4_never_slower)
        code, out = self.claim("b", "unit tests", "--type", "test",               # a took its 3 GB: 4.5 measured
                               env=self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=4.5"))
        self.assertEqual(code, 75)
        self.assertIn("would leave 1.5 GB of memory free, below the 4.0 GB floor", out)

    def test_learned_peaks_let_two_run(self):
        write_rows(os.path.join(self.home, "history.jsonl"), released("a", "unit tests", 1.0) +
                   released("b", "unit tests", 1.0))
        free = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=7.5")         # measured free: 7.5 GB, floor 4 GB
        self.assertEqual(self.claim("a", "unit tests", "--type", "test", env=free)[0], 0)
        self.assertEqual(self.claim("b", "unit tests", "--type", "test", env=free)[0], 0)   # a's measured peak
        self.assertEqual([h["mem_gb"] for h in self.board()["holds"]], [1.5, 1.5])         # still to come counts
        self.assertEqual(self.claim("c", "other job", "--type", "test", env=free)[0], 75)   # the 3 GB default


class Learning(Base):
    def test_falls_back_from_command_to_job_to_owner_and_type(self):
        self.in_home()
        hp = os.path.join(self.home, "history.jsonl")
        write_rows(hp, released("B7 BASE", "gates 2.6.0", 2.0, cmd_key="base: npm run test:e#e", kit=True))
        got = sl.learned_v4("B7 BASE", "test", "something else", "base: npm run test:e#e")
        self.assertEqual(got["mem_gb"], 3.0)                            # 2.0 * 1.15 + 0.25, rounded up to 0.5
        self.assertIn("this exact command", got["basis"])
        self.assertIn("this job", sl.learned_v4("B7 BASE", "test", "gates 2.7.1", "new: cmd")["basis"])
        self.assertIn("this owner's test jobs", sl.learned_v4("B7 BASE", "test", "other", None)["basis"])
        self.assertIsNone(sl.learned_v4("someone", "test", "other", None))
        self.assertIsNone(sl.learned_v4("B7 BASE", "build", "other", None))

    def test_high_quantile_and_never_from_slept_or_disturbed_runs(self):
        self.in_home()
        hp = os.path.join(self.home, "history.jsonl")
        rows = []
        for mem in (1.0, 1.2, 1.1, 1.0, 4.0):
            rows += released("a", "tests", mem, n=1, cmd_key="k")
        rows += released("a", "tests", 30.0, n=3, cmd_key="k", learn=False)                  # slept
        rows += released("a", "tests", 30.0, n=3, cmd_key="k", disturbed="memory", learn=False)
        write_rows(hp, rows)
        got = sl.learned_v4("a", "test", "tests", "k")
        self.assertEqual(got["basis"], "the learned peak of 5 runs of this exact command")
        self.assertGreater(got["mem_gb"], 3.0)                          # the 90th percentile, not the median
        self.assertLess(got["mem_gb"], 10.0)

    def test_alone_and_crowded_minutes(self):
        self.in_home()
        rows = released("a", "t", 1.0, n=3, cmd_key="k", crowded=False) + \
            released("a", "t", 1.0, n=3, cmd_key="k", crowded=True, held_minutes=12.0)
        write_rows(os.path.join(self.home, "history.jsonl"), rows)
        self.assertEqual(sl.learned_v4("a", "test", "t", "k", crowded=False)["minutes"], 4.0)
        self.assertEqual(sl.learned_v4("a", "test", "t", "k", crowded=True)["minutes"], 12.0)

    def test_a_disturbed_release_is_kept_but_not_learned(self):
        self.in_home()
        b = {"version": 3, "queue": [], "down": {}, "holds": [{
            "id": "h1", "owner": "a", "job": "t", "type": "test", "resources": [], "cpu": 1, "mem_gb": 1,
            "started": sl.iso(), "expected_minutes": 5, "pid": os.getpid(), "crowd": 0}]}
        sl.write_json(sl.board_path(), b)
        with contextlib.redirect_stdout(io.StringIO()):
            sl.release("a", "h1", measured={"peak_mem_gb": 9.0, "mem_emergency": 1})
        r = self.rows("released")[0]
        self.assertIs(r["learn"], False)
        self.assertEqual((r["disturbed"], r["measured_disturbed"]), ("memory", {"peak_mem_gb": 9.0}))
        self.assertIs(r["crowded"], False)
        self.assertNotIn("mem_emergency", r)
        self.assertNotIn("mem_floor_gb", r)                             # an emergency someone else caused

    def test_running_out_of_memory_teaches_a_floor(self):
        self.in_home()
        for i in range(3):
            sl.write_json(sl.board_path(), {"version": 3, "queue": [], "down": {}, "holds": [{
                "id": "h%d" % i, "owner": "a", "job": "t", "type": "test", "resources": [], "cpu": 1, "mem_gb": 4,
                "started": sl.iso(), "expected_minutes": 5, "pid": os.getpid()}]})
            with contextlib.redirect_stdout(io.StringIO()):
                sl.release("a", "h%d" % i, outcome="failed", measured={"peak_mem_gb": 3.9}, extra={"why": "out_of_memory"})
        self.assertEqual(self.rows("released")[0]["mem_floor_gb"], 6.0)
        got = sl.learned_v4("a", "test", "t", None)
        self.assertGreaterEqual(got["mem_gb"], 6.0)                     # next time it books more, as promised

    def test_the_kit_history_teaches_a_zero_flag_run(self):
        self.in_home()
        kit = os.path.join(self.home, "kit-history.jsonl")
        with mock.patch.object(sl.os, "getcwd", lambda: self.cwd):
            key = sl.cmd_fingerprint([sys.executable, "-c", "pass"])
        write_rows(kit, released("Lumin", "free text the agent made up", 1.0, cmd_key=key, kit=True))
        code, out = self.cli("run", "--owner", "anyone", "--", sys.executable, "-c", "pass",
                             env=self.v4(STUDIO_LOCK_HISTORY=kit))
        self.assertEqual(code, 0, out)
        with open(kit, encoding="utf-8") as f:
            claimed = [r for r in map(json.loads, f) if r.get("kind") == "claimed"][-1]
        self.assertEqual((claimed["mem_gb"], claimed["cost_source"]), (1.5, "measured"))
        self.assertIn("this exact command", claimed["cost_basis"])
        self.assertFalse(os.path.exists(os.path.join(self.home, "history.jsonl")))   # one history, the kit's

    def test_daemon_commands_never_book_below_the_default(self):
        self.in_home()
        write_rows(os.path.join(self.home, "history.jsonl"), released("a", "j", 0.2, cmd_key="k"))
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        c = sl.job_cost_v4(cfg, "a", "test", "j", [], cmd_key="k", command=["./gradlew", "test"])
        self.assertEqual((c["mem_gb"], c["cpu"]), (6.0, 4))
        self.assertIn("shared daemon", c["basis"])
        self.assertEqual(sl.job_cost_v4(cfg, "a", "test", "j", [], cmd_key="k", command=["pytest"])["mem_gb"], 0.5)


class Measuring(Base):
    def table(self, rows):
        return lambda: {pid: list(r) for pid, r in rows.items()}

    def test_daemon_growth_and_the_whole_tree(self):
        start = {10: [1, 10, 1.0, "java -cp x org.gradle.launcher.daemon.bootstrap.GradleDaemon 8.10"],
                 11: [1, 11, 0.5, "adb -L tcp:5037 fork-server server"]}
        with mock.patch.object(sl, "proc_table", self.table(start)), mock.patch.object(sl, "IS_WIN", False):
            s, other = sl.Sampler(["./gradlew", "build"]), sl.Sampler(["npm", "test"])
        later = {**start, 10: [1, 10, 2.5, start[10][3]], 100: [50, 100, 0.0, "job"],
                 101: [100, 100, 3.0, "node worker"], 102: [101, 999, 2.0, "node worker"],
                 103: [1, 100, 1.0, "esbuild"], 200: [1, 200, 7.0, "someone else"]}
        with mock.patch.object(sl, "proc_table", self.table(later)), mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl, "mem_state", lambda: {"avail_gb": 30, "total_gb": 64, "pressure": "normal"}):
            s.sample(100)
            other.sample(100)
        self.assertEqual(s.tree_peak, 6.0)                              # 3 + 2 (a child in another group) + 1
        self.assertEqual(s.growth(), (1.5, ["gradle"]))
        self.assertEqual(other.growth(), (0, []))                       # a job that doesn't drive gradle
        self.assertFalse(s.emergency)
        with mock.patch.object(sl, "proc_table", dict), mock.patch.object(sl, "mem_state", lambda: {
                "avail_gb": 0.2, "total_gb": 8, "pressure": "critical"}):
            s.sample(100)
            self.assertFalse(s.emergency)                               # one bad sample is a spike
            s.sample(100)
        self.assertTrue(s.emergency)

    def test_memory_reading(self):
        ms = sl.mem_state()
        self.assertLessEqual({"avail_gb", "commit_free_gb", "pressure", "total_gb"}, set(ms))   # + pressure_num
        self.assertLessEqual(set(ms), {"avail_gb", "commit_free_gb", "pressure", "total_gb", "pressure_num",
                                       "commit_used_gb", "commit_limit_gb"})    # (the last two on Windows)
        self.assertIn(ms["pressure"], (None, "normal", "warning", "critical"))
        if ms["total_gb"]:
            self.assertGreater(ms["total_gb"], 0)
        self.assertTrue(sl.proc_table())
        self.assertIn(os.getpid(), sl.proc_table())

    def test_a_tree_peak_counts_every_worker(self):
        if os.name == "nt":
            self.skipTest("Windows measures the whole tree with the job object")
        job = ("import subprocess, sys\n"
               "kids = [subprocess.Popen([sys.executable, '-c', 'x = bytearray(150 * 2 ** 20); "
               "import time; time.sleep(4)']) for _ in range(3)]\n[k.wait() for k in kids]")
        code, out = self.cli("run", "--owner", "w", "--", sys.executable, "-c", job, env=self.v4())
        self.assertEqual(code, 0, out)
        r = self.rows("released")[-1]
        self.assertGreater(r["tree_peak_gb"], 0.4)                      # one worker alone is about 0.15 GB
        self.assertGreaterEqual(r["peak_mem_gb"], r["tree_peak_gb"])


class Cleanup(Base):
    LEFTOVER = ("import subprocess, sys, json\n"
                "q = dict(stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)\n"   # else they hold the test's pipe
                "a = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)', 'leftover'], **q)\n"
                "b = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)', 'GradleDaemon'], **q)\n"
                "json.dump([a.pid, b.pid], open(sys.argv[1], 'w'))\n")

    def run_leftover(self, env):
        out_file = os.path.join(self.home, "pids.json")
        code, out = self.cli("run", "--owner", "o", "--job", "spawns", "--minutes", "1", "--cpu", "1", "--mem", "1",
                             "--", sys.executable, "-c", self.LEFTOVER, out_file, env=env)
        self.assertEqual(code, 0, out)
        with open(out_file) as f:
            pids = json.load(f)
        for p in pids:
            self.addCleanup(self.kill, p)
        return pids, out

    @staticmethod
    def kill(pid):
        try:
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            else:
                os.kill(pid, 9)
        except OSError:
            pass

    def gone(self, pid):
        if os.name != "nt":
            try:
                os.waitpid(pid, os.WNOHANG)
            except ChildProcessError:
                pass
        return not sl.pid_alive(pid)

    def test_leftovers_wait_until_idle_and_shared_daemons_live(self):
        (left, daemon), out = self.run_leftover(self.v4())
        self.assertTrue(sl.pid_alive(left), out)                       # never stopped on the spot
        self.assertIn("stopped only after 15 idle minutes", out)
        self.assertIn("a shared gradle daemon", out)
        self.assertEqual([r["pid"] for r in self.rows("leftover")], [left])
        self.assertNotIn("sleep", json.dumps(self.rows("leftover")))   # program names only, never command lines
        self.in_home()
        self.assertEqual([x["pid"] for x in sl.check_leftovers(force=True)], [left])   # 15 minutes: still waiting
        code, out = self.cli("sweep")
        self.assertIn("waiting to see if idle", out)
        self.config({"keep_cores": 4, "keep_memory_gb": 16})
        with open(os.path.join(self.home, "config.json")) as f:
            c = json.load(f)
        c["leftover_idle_minutes"] = 0
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump(c, f)
        time.sleep(1.2)
        for _ in range(3):
            sl.check_leftovers(force=True)
        end = time.time() + 10
        while time.time() < end and not self.gone(left):
            time.sleep(0.1)
        self.assertTrue(self.gone(left))
        self.assertTrue(sl.pid_alive(daemon))
        stop = self.rows("cleanup")
        self.assertEqual([(r["pid"], r["action"]) for r in stop], [(left, "stopped")])
        self.assertIn("idle", stop[0]["why"])

    def test_outside_the_gate_nothing_is_noted(self):
        (left, daemon), out = self.run_leftover({})
        time.sleep(0.5)
        self.assertTrue(sl.pid_alive(left))
        self.assertEqual(self.rows("cleanup") + self.rows("leftover"), [])

    def test_never_touches_what_serves_another_booking_or_is_working(self):
        self.in_home()
        t = {500: [1, 400, None, "server", 1.0], 501: [500, 400, None, "helper", 1.0],
             502: [1, 400, None, "lonely", 1.0], 503: [1, 400, None, "busy", 1.0], 504: [503, 1, None, "kid", 1.0],
             505: [1, 400, None, "listening", 1.0]}
        sl.write_json(sl.board_path(), {"version": 3, "queue": [], "down": {}, "holds": [
            {"id": "x", "owner": "other", "job": "uses the server", "pid": 501, "resources": []}]})
        stopped = []
        seen = {p: (None, None) for p in (500, 501, 502, 503, 505)}
        with mock.patch.object(sl, "proc_table", lambda: t), mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl, "full_command", lambda p: ""), mock.patch.object(sl, "pid_start", lambda p: None), \
                mock.patch.object(sl, "net_busy", lambda pids: {505} & set(pids)), \
                mock.patch.object(sl.os, "kill", lambda p, s: stopped.append((p, s))), \
                mock.patch.object(sl, "marked", lambda pids, token: set(pids)):     # all of them the job's own
            done = sl.cleanup_after(400, seen=seen, token="0123456789abcdef")
            self.assertEqual(sorted((p, why) for p, _, why in done), [
                (500, "kept: it serves another booking"), (501, "kept: it serves another booking"),
                (502, "waiting"), (503, "waiting"), (505, "waiting")])
            self.assertEqual(stopped, [])
            t[503][4] = 30.0                                            # 503 is still working
            sl.check_leftovers({"leftover_idle_minutes": 0}, force=True)
        self.assertEqual(stopped, [(502, 15), (502, 9)])                # idle and alone: stopped (it ignored 15)


class Terminal(Base):
    @unittest.skipIf(os.name == "nt", "POSIX terminals")
    def test_a_job_that_reads_the_terminal_never_hangs(self):
        import fcntl
        import pty
        import termios
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)

        def own_terminal():
            os.setsid()
            fcntl.ioctl(0, termios.TIOCSCTTY, 0)
        p = subprocess.Popen([sys.executable, SCRIPT, "run", "--owner", "o", "--job", "asks", "--minutes", "1",
                              "--mem", "1", "--", sys.executable, "-c", "print('got', input())"],
                             stdin=slave, stdout=slave, stderr=slave, preexec_fn=own_terminal, cwd=self.cwd,
                             env=dict(self.env, STUDIO_LOCK_V4_OWNERS="*"))
        os.close(slave)
        os.write(master, b"hello\n")
        out, end = b"", time.time() + 30
        while time.time() < end and p.poll() is None:
            import select
            if select.select([master], [], [], 0.2)[0]:
                try:
                    out += os.read(master, 4096)
                except OSError:
                    break
        try:
            p.wait(10)                                  # the terminal closes a moment before the process is gone
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()
            self.fail("the job hung reading the terminal: %r" % out)
        self.assertEqual(p.returncode, 0, out)
        self.assertIn(b"got hello", out)

    def test_a_daemon_left_writing_never_gets_a_broken_pipe(self):
        mark = os.path.join(self.home, "still-writing")
        kid = ("import time, sys\nfor i in range(25):\n    print(i, flush=True); time.sleep(0.1)\n"
               "open(sys.argv[1], 'w').close()\n")
        job = "import subprocess, sys; subprocess.Popen([sys.executable, '-c', sys.argv[1], sys.argv[2]])"
        code, out = self.cli("run", "--owner", "o", "--job", "bg", "--minutes", "1", "--mem", "1", "--",
                             sys.executable, "-c", job, kid, mark, env=self.v4())
        self.assertEqual(code, 0, out)
        end = time.time() + 15
        while time.time() < end and not os.path.exists(mark):
            time.sleep(0.2)
        self.assertTrue(os.path.exists(mark), "the child died when Studio Lock exited")


class Explainer(Base):
    def test_the_table(self):
        self.in_home()
        cfg = {"resources": {"pixel": {"adb_serial": "39151FDJH00506"}, "tablet": {"adb_serial": "R52N"}}}
        others = [{"owner": "agent-2", "job": "render", "mem_gb": 12, "started": sl.iso(), "expected_minutes": 20}]
        hit = sl.explain_failure(1, b"...\nException: java.lang.OutOfMemoryError: Java heap space\n", others, [], cfg)
        self.assertEqual(hit["why_code"], "out_of_memory")
        self.assertIn("agent-2 'render' (12 GB)", hit["why"])
        self.assertIn("Retry when those end (about ", hit["next"])
        hit = sl.explain_failure(1, b"Error: listen EADDRINUSE: address already in use :::5173", [], [], cfg)
        self.assertEqual(hit["why_code"], "port_in_use")
        self.assertIn("port-5173", hit["next"])
        text = b"adb: device '39151FDJH00506' not found\nerror: device offline"
        with mock.patch.object(sl, "device_connected", lambda e: None):  # adb can't say: never marked down
            self.assertEqual(sl.explain_failure(1, text, [], [], cfg)["down"], [])
        with mock.patch.object(sl, "device_connected", lambda e: False):
            self.assertEqual(sl.explain_failure(1, text, [], [], cfg, may_mark=False)["down"], [])
            hit = sl.explain_failure(1, text, [], [], cfg)
        self.assertEqual(hit["why_code"], "device")
        self.assertEqual(hit["down"], ["pixel"])                        # the offline phone is marked down
        self.assertIn("pixel", sl.load_board()["down"])
        self.assertNotIn("tablet", sl.load_board()["down"])
        hit = sl.explain_failure(1, b"write error: No space left on device", [], [], cfg)
        self.assertEqual(hit["why_code"], "disk_full")
        self.assertIn("GB free here now", hit["next"])
        self.assertEqual(sl.explain_failure(-9, b"", [], [], cfg)["why_code"], "killed")
        self.assertEqual(sl.explain_failure(137, None, [], [], cfg)["why_code"], "killed")
        self.assertIsNone(sl.explain_failure(1, b"AssertionError: 2 != 3", [], [], cfg))

    def test_a_failed_run_says_why_and_is_not_learned_when_it_ran_out(self):
        job = "import sys; print('FATAL ERROR: Reached heap limit. JavaScript heap out of memory', file=sys.stderr); " \
              "sys.exit(134)"
        code, out = self.cli("run", "--owner", "w", "--", sys.executable, "-c", job, env=self.v4())
        self.assertEqual(code, 134)
        self.assertIn("Why: it ran out of memory", out)
        self.assertIn("Next: ", out)
        r = self.rows("released")[-1]
        self.assertEqual((r["why"], r["learn"], r["outcome"]), ("out_of_memory", False, "failed"))
        code, out = self.cli("run", "--owner", "w", "--", sys.executable, "-c", "raise SystemExit(2)", env=self.v4())
        self.assertEqual(code, 2)
        self.assertIn("Next: read the error in the output above", out)


class SharedThings(Base):
    def test_desktop_and_clipboard(self):
        self.assertEqual(self.claim("browser-agent", "checkout flow", "desktop")[0], 0)
        code, out = self.claim("computer-agent", "fill form", "desktop", "clipboard")
        self.assertEqual(code, 75)
        self.assertIn("desktop is signed out by browser-agent", out)
        self.assertEqual(self.claim("other", "copy", "clipboard")[0], 0)
        s = json.loads(self.cli("status", "--json")[1])
        names = {d["name"]: d for d in s["resources"]}
        self.assertEqual(names["desktop"]["held_by"]["owner"], "browser-agent")
        self.assertEqual(names["clipboard"]["held_by"]["owner"], "other")
        self.assertEqual(s["presence"], {"state": "unknown"})            # the agent's input isn't the person's
        with mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k.startswith("STUDIO_LOCK")}):
            self.assertIn("browser-agent holds the desktop", sl.presence(sl.load_board())["why"])

    def test_ports(self):
        with socket.socket() as srv:
            srv.bind(("127.0.0.1", 0))
            srv.listen(1)
            busy = srv.getsockname()[1]
            code, out = self.claim("a", "dev server", "port-%d" % busy)
            self.assertEqual(code, 75)
            self.assertIn("something listening on port %d" % busy, out)
        with socket.socket() as probe:
            probe.bind(("127.0.0.1", 0))
            free = probe.getsockname()[1]
        self.assertEqual(self.claim("a", "dev server", "port-%d" % free)[0], 0)
        code, out = self.claim("b", "dev server", "port-%d" % free)
        self.assertEqual(code, 75)
        self.assertIn("port-%d is signed out by a" % free, out)
        self.assertEqual((sl.port_of("port-80"), sl.port_of("port-99999"), sl.port_of("phone")), (80, None, None))


class Sweep(Base):
    def test_report_only(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        with open(os.path.join(self.home, "board.json.lock"), "w") as f:
            f.write("%d abc" % dead.pid)
        code, out = self.cli("sweep", "--json")
        self.assertEqual(code, 0, out)
        s = json.loads(out)
        self.assertEqual(s["stopped"], [])
        self.assertIn("board.json.lock", [os.path.basename(f["what"]) for f in s["found"] if f["kind"] == "lock"])
        code, out = self.cli("sweep")
        self.assertIn("report only", out)


if __name__ == "__main__":
    unittest.main()
