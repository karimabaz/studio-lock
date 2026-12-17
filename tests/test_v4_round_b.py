"""Studio Lock 4, fix round B (efficiency): the same decisions, made cheaper. Run: python -m unittest discover tests.
Each test uses a throwaway folder; no test signals a process it didn't start, installs a service or runs a real
unload command."""
import json
import os
import socket
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402,F401
from test_v4_round_a import sleeper  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

LOW = "too little free memory right now: %s GB free, this job needs 3.5 GB and 1.5 GB stays free for you"


def history(home):
    try:
        with open(os.path.join(home, "history.jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f if x.strip()]
    except OSError:
        return []


class Reasons(Base):
    """Item 1: a waiting job's reason with only new live numbers writes nothing."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_numbers_alone_are_no_change(self):
        self.assertFalse(sl.reason_changed(LOW % "4.4", LOW % "4.3"))
        self.assertFalse(sl.reason_changed("the computer is busy right now (processor at 97%)",
                                           "the computer is busy right now (processor at 88%)"))
        self.assertTrue(sl.reason_changed(None, LOW % "4.4"))
        self.assertTrue(sl.reason_changed(LOW % "4.4", "the person at this computer paused new jobs"))
        # a name is never a live number: another job or owner in the way is a new reason
        self.assertTrue(sl.reason_changed("waiting behind o1 ('job 3'), which has waited 12 minutes",
                                          "waiting behind o1 ('job 5'), which has waited 12 minutes"))
        self.assertTrue(sl.reason_changed("waiting behind agent2 ('x')", "waiting behind agent3 ('x')"))
        self.assertTrue(sl.reason_changed("port-3000 is in use", "port-3001 is in use"))

    def waiting_ticket(self, why):
        runner = sleeper(self)                          # the cleanup stops a live ticket's runner: never this test
        t = {"id": "t0000abcd", "state": "waiting", "owner": "a", "job": "export", "type": "build", "resources": [],
             "minutes": 5.0, "service": True, "cost": {"cpu": 2, "mem_gb": 3.5, "gpu": False, "source": "given"},
             "runner_pid": runner.pid, "runner_start": sl.pid_start(runner.pid), "host": socket.gethostname(),
             "created": sl.iso(), "why": why}
        sl.save_ticket(t)
        return t

    def test_the_service_writes_a_ticket_only_when_its_reason_changes(self):
        self.waiting_ticket(LOW % "4.4")
        before = os.path.getmtime(sl.ticket_file("t0000abcd"))
        cfg = sl.load_config(sl.config_path())
        with mock.patch.object(sl, "ticket_book", return_value=(False, LOW % "4.3")):
            sl.service_pass(cfg)
        self.assertEqual([r for r in history(self.home) if r["kind"] == "busy"], [])
        self.assertEqual(sl.read_ticket("t0000abcd")["why"], LOW % "4.4")
        self.assertEqual(os.path.getmtime(sl.ticket_file("t0000abcd")), before)
        self.assertFalse(os.path.exists(sl.ticket_file("t0000abcd", "log")))
        with mock.patch.object(sl, "ticket_book", return_value=(False, "the person at this computer paused new jobs")):
            sl.service_pass(cfg)
        rows = [r for r in history(self.home) if r["kind"] == "busy"]
        self.assertEqual([r["why"] for r in rows], ["the person at this computer paused new jobs"])
        self.assertEqual(sl.read_ticket("t0000abcd")["why"], "the person at this computer paused new jobs")


class Fakes(Base):
    """Review 1: a pinned reading counts only when the home and the board both sit in a throwaway folder."""
    def test_a_shared_board_elsewhere_ignores_fakes(self):
        import tempfile
        here = os.path.realpath(os.path.dirname(os.path.abspath(SCRIPT)))
        if any(here.startswith(os.path.realpath(r).rstrip(os.sep) + os.sep) for r in (tempfile.gettempdir(), "/dev/shm")
               if os.path.isdir(r)):
            self.skipTest("this checkout is in a throwaway folder, where fakes are allowed by design")
        self.in_home()
        self.assertEqual(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"), "cpu=10,avail=40,gpu=0")   # the test's own home
        shared = os.path.join(os.path.dirname(os.path.abspath(SCRIPT)), "kit", "studio_board.json")   # never made
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_BOARD": shared}):
            self.assertIsNone(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"))
            self.assertNotEqual(sl.live_v4(with_cpu=False)["avail_gb"], 40.0)     # the real reading
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": os.path.dirname(shared)}):
            self.assertIsNone(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"))


def stopped(pid, want=True):
    """Whether the process is stopped, given a moment to reach the state the test expects (signals land async)."""
    import time
    for _ in range(50):
        with open("/proc/%d/stat" % pid, "rb") as f:
            got = f.read().rsplit(b")", 1)[1].split()[0] in (b"T", b"t")
        if got == want:
            break
        time.sleep(0.02)
    return got


class Resume(Base):
    """Review 2: a marker that can't be read at resume keeps the record (tried again), never drops it frozen."""
    def item(self, p, token):
        x = {"hold": "h1", "owner": "a", "job": "x", "kind": "memory", "why": "w", "time": sl.iso(),
             "host": socket.gethostname(), "procs": [[p.pid, sl.pid_start(p.pid), None]], "token": token}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [x]})
        return x

    @unittest.skipUnless(sys.platform.startswith("linux"), "reads the process state from /proc")
    def test_an_unreadable_marker_keeps_the_record(self):
        self.in_home()
        token = sl.job_token()
        p = sleeper(self, token)
        self.assertTrue(sl._suspend(p.pid, True))
        self.addCleanup(sl._suspend, p.pid, False)
        self.assertTrue(stopped(p.pid))
        x = self.item(p, token)

        def unreadable(pids, tok, unread=None):
            unread.update(pids)
            return set()
        with mock.patch.object(sl, "marked", unreadable):
            self.assertEqual(sl.resume_item(x), [p.pid])
            with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
                self.assertEqual(sl.guard_command(mock.Mock(action="resume", id="h1")), 1)
        with open(os.path.join(self.home, "paused.json"), encoding="utf-8") as f:
            self.assertEqual([i["hold"] for i in json.load(f)["items"]], ["h1"])   # still written down
        self.assertTrue(stopped(p.pid))
        self.assertEqual(sl.resume_item(x), [])        # readable again: proven, resumed
        self.assertFalse(stopped(p.pid, want=False))
        y = dict(x, token=sl.job_token())               # read, and the marker isn't there: nothing to keep or touch
        sl._suspend(p.pid, True)
        self.assertEqual(sl.resume_item(y), [])
        self.assertTrue(stopped(p.pid))


class GlassFailOpen(Base):
    """Review 3: while the glass is broken, no fail-open branch starts a job (a broken config, Studio Lock's error)."""
    def test_a_broken_config_never_runs_a_job_in_lockdown(self):
        sl.write_json(os.path.join(self.home + "-private", "lockdown.json"), {"since": sl.iso()})
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write("{not json")
        marker = os.path.join(self.home, "ran")
        code, out = self.cli("run", "--", *self.py("open(%r, 'w').close()" % marker))
        self.assertEqual(code, 75, out)
        self.assertIn("broke the glass", out)
        self.assertFalse(os.path.exists(marker))
        os.remove(os.path.join(self.home + "-private", "lockdown.json"))
        code, out = self.cli("run", "--", *self.py("open(%r, 'w').close()" % marker))
        self.assertEqual(code, 0, out)                  # without the lockdown it still fails open
        self.assertIn("ran unbooked", out)

    def test_studio_locks_own_error_never_runs_a_job_in_lockdown(self):
        self.in_home()
        sl.write_json(os.path.join(self.home + "-private", "lockdown.json"), {"since": sl.iso()})
        a = mock.Mock(owner="a", job="j", minutes=1.0, task_type="other", resources=[], cpu=None, mem=None,
                      gpu=False, wait=0, ticket=False)
        with mock.patch.object(sl, "claim", side_effect=RuntimeError("boom")), \
                mock.patch.object(sl, "zero_flags", return_value=None), \
                mock.patch.object(sl.subprocess, "call", side_effect=AssertionError("the job ran")):
            self.assertEqual(sl.run_command(sl.load_config(sl.config_path()), a, ["x"]), 75)


KIT_COMMANDS = [
    ["pytest", "tests/test_integration_payment_gateway_v2.py"], ["pytest", "tests/test_checkout_flow_end_to_end.py"],
    ["./gradlew", "connectedAndroidTest", "--tests", "com.b7collective.lumin.reader.ReaderInstrumentedTest"],
    ["./gradlew", "connectedAndroidTest", "--tests", "com.b7collective.lumin.vocab.VocabInstrumentedTest"],
    ["./gradlew", "assembleDebug", "--max-workers=12"], ["npm", "run", "test:e2e"], ["npx", "vite", "build"],
    ["cargo", "test", "--package", "studio_lock_core_integration_tests"], ["godot", "--headless", "--export-release"],
    ["python", "-m", "unittest", "tests.test_v4_round_b.Reasons.test_numbers_alone_are_no_change"],
    ["deploy", "--token", "abc123secret"], ["git", "clone", "https://karim:hunter2@github.com/x/y"],
    ["curl", "-H", "Authorization: Bearer abcdefghijklmnopqrstuvwxyz0123456789"], ["mysql", "-uroot", "-pS3cret", "db"],
    ["tool", "--api-key=zzz9"], ["run", "f" * 40], ["x", "GITHUB_TOKEN=ghp_abcdefghijk1"],
    ["aws", "s3", "cp", "--sse-c-key", "QkVkZXJ", "x"], ["blender", "-b", "scene_final_render_pass.blend"],
    ["ffmpeg", "-i", "a.mp4", "b.webm"], ["ollama", "run", "llama3"],
    ["node", "scripts/generate_release_notes_from_changelog.mjs"]]


class Fingerprints(Base):
    """Review 4: file and class names stay in fingerprints; secrets don't; the kit's rows still match."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_names_are_kept_and_secrets_are_not(self):
        a, b = (sl.cmd_fingerprint(KIT_COMMANDS[i]) for i in (2, 3))
        self.assertNotEqual(a, b)
        self.assertIn("ReaderInstrumentedTest", a)
        self.assertIn("test_checkout_flow_end_to_end.py", sl.cmd_fingerprint(KIT_COMMANDS[1]))
        for i, secret in ((10, "abc"), (11, "hunter2"), (12, "abcdefghijklmnop"), (13, "S3cret"), (14, "zzz"),
                          (15, "f" * 40), (16, "ghp_"), (17, "QkVk")):
            self.assertNotIn(secret, sl.cmd_fingerprint(KIT_COMMANDS[i]), KIT_COMMANDS[i])
        jwt = "eyJhbGciOiJIUzI1NiIsInR5cCI6IkpXVCJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.c2lnbmF0dXJlc2lnbmF0dXJl"
        self.assertNotIn("eyJ", sl.cmd_fingerprint(["x", jwt]))
        self.assertEqual(sl.redact("run " + "a_" * 30), "run ***")       # outside fingerprints: the rule as before

    def test_the_kits_unredacted_rows_match_all_22_commands(self):
        self.assertEqual(len(KIT_COMMANDS), 22)
        for cmd in KIT_COMMANDS:
            with mock.patch.object(sl, "redact", lambda text, names=False: str(text)[:sl.REDACT_MAX]):
                raw = sl.cmd_fingerprint(cmd)          # what the kit 3.0.3 writes: the same format, unredacted
            mine = sl.cmd_fingerprint(cmd)
            self.assertEqual(sl.learn_keys("a", "test", "j", raw)[0], sl.learn_keys("a", "test", "j", mine)[0], cmd)


class Neutral(Base):
    """Review 5: only reasons are made neutral; a job's own name is never taken for a presence note."""
    def test_a_job_named_like_presence_keeps_its_name(self):
        self.in_home()
        job = "test the full-screen app mode"
        sl.log_event("busy", owner="a", job=job, why="waiting behind b (%r), which has waited 3 minutes" % job)
        sl.log_event("busy", owner="a", job="x", why="the person is at the computer (keyboard or mouse)")
        rows = history(self.home)
        self.assertEqual(rows[0]["job"], job)
        self.assertIn(job, rows[0]["why"])
        self.assertEqual(rows[1]["why"], "presence")


class Umask(Base):
    """Review 6: STUDIO_LOCK_UMASK is Studio Lock's own hand-off to its runner, never part of the job's environment."""
    def test_the_job_never_sees_it(self):
        code, out = self.cli("run", "--", *self.py("import os; print('UMASK=%s' % os.environ.get('STUDIO_LOCK_UMASK'))"))
        self.assertEqual(code, 0, out)
        self.assertIn("UMASK=None", out)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_UMASK": "022"}):
            self.assertNotIn("STUDIO_LOCK_UMASK", sl.job_env())


class SmallGaps(Base):
    """Review 7: the refusal names what only the person may do; sshpass's password; deeper config values."""
    def test_the_refusal_names_the_action(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1"}):
            ok, why = sl.person_confirms("mode becomes normal", does="loosens the mode")
        self.assertFalse(ok)
        self.assertIn("only the person at this computer loosens the mode", why)

    def test_sshpass_passwords_are_redacted(self):
        for text in ("sshpass -p hunter2 ssh host", "sshpass -phunter2 ssh host", "SSHPASS -p hunter2 scp a b:"):
            self.assertNotIn("hunter2", sl.redact(text), text)
        self.assertEqual(sl.redact("ssh -p 22 host"), "ssh -p 22 host")
        self.assertEqual(sl.redact(sl.redact("sshpass -p x ssh h")), sl.redact("sshpass -p x ssh h"))

    def test_wrong_machine_values_give_a_clear_message(self):
        for machine, word in (({"keep_cores": "abc"}, "keep_cores"), ({"keep_memory_gb": None}, "keep_memory_gb"),
                              ({"cores": 0}, "cores"), ({"memory_gb": True}, "memory_gb")):
            with open(os.path.join(self.home, "config.json"), "w") as f:
                json.dump({"auto_detect": False, "machine": machine}, f)
            code, out = self.cli("status")
            self.assertNotEqual(code, 0, out)
            self.assertNotIn("Traceback", out)
            self.assertIn(word, out)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "resources": {"phone": {"processes": "adb"}}}, f)
        code, out = self.cli("status")
        self.assertNotIn("Traceback", out)
        self.assertIn("processes", out)


class EdgeCases(Base):
    """Review 8: a lock already gone is released at once; only real links are skipped in the disk walk."""
    def test_releasing_a_lock_that_is_already_gone_is_instant(self):
        self.in_home()
        import time
        lock = sl.BoardLock(os.path.join(self.home, "x.lock"))
        with lock:
            os.remove(lock.path)                        # reset-board, or broken as stale meanwhile
            t0 = time.time()
        self.assertLess(time.time() - t0, 0.5)

    def test_only_links_and_mount_points_are_links(self):
        def entry(attrs, tag):
            st = mock.Mock(st_file_attributes=attrs, st_reparse_tag=tag)
            return mock.Mock(is_symlink=lambda: False, is_junction=lambda: False, stat=lambda follow_symlinks: st)
        self.assertFalse(sl._linked(entry(0x20, 0)))                    # a plain file
        self.assertFalse(sl._linked(entry(0x400, 0x9000001A)))          # a OneDrive (cloud files) placeholder
        self.assertTrue(sl._linked(entry(0x400, 0xA000000C)))           # a symbolic link
        self.assertTrue(sl._linked(entry(0x400, 0xA0000003)))           # a junction
        self.assertTrue(sl._linked(entry(0x400, None)))                 # a tag that can't be read


class StatsCache(Base):
    """B2: the learned stats stay in memory while the history is unchanged, follow it when it grows, and the cache
    file is rewritten only after enough new history."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def released(self, job, n=1, pad=0):
        for i in range(n):
            sl.log_event("released", owner="a", job=job, type="test", held_minutes=2.0 + i, outcome="ok",
                         peak_mem_gb=1.0, note="x" * pad)

    def test_the_copy_follows_the_history(self):
        cp = os.path.join(self.home, "history.stats.json")
        self.released("first", 3)
        st = sl.learned_stats()
        self.assertIn("a|test|first", st["runs"])
        with mock.patch.object(sl, "_stats_from_file", side_effect=AssertionError("read the file again")):
            self.assertIs(sl.learned_stats(), st)        # unchanged: this process's copy, nothing read
            self.released("second", 3)                  # grown: folded in, still without the file
            self.assertIn("a|test|second", sl.learned_stats()["runs"])
        saved = os.path.getmtime(cp) if os.path.exists(cp) else None
        self.released("third")
        sl.learned_stats()
        self.assertEqual(os.path.getmtime(cp) if os.path.exists(cp) else None, saved)   # a line: no rewrite
        self.released("fourth", 2, pad=sl.STATS_SAVE_BYTES // 2)
        sl.learned_stats()
        with open(cp, encoding="utf-8") as f:
            self.assertIn("a|test|fourth", json.load(f)["stats"]["runs"])   # enough new history: written
        sl._STATS.clear()                               # another process: the file, brought up to date
        self.released("fifth", 3)
        self.assertIn("a|test|fifth", sl.learned_stats()["runs"])
        self.assertIn("a|test|first", sl.learned_stats()["runs"])

    def test_a_replaced_history_starts_over(self):
        self.released("old", 3)
        self.assertIn("a|test|old", sl.learned_stats()["runs"])
        hp = os.path.join(self.home, "history.jsonl")
        os.remove(hp)                                   # another history in its place (not grown from this one)
        with open(hp, "w", encoding="utf-8") as f:
            f.write(json.dumps({"time": sl.iso(), "kind": "released", "owner": "b", "job": "new", "type": "test",
                                "held_minutes": 1.0, "outcome": "ok"}) + "\n")
        st = sl.learned_stats()
        self.assertIn("b|test|new", st["runs"])
        self.assertNotIn("a|test|old", st["runs"])

    def test_a_cache_keyed_the_old_way_is_rebuilt(self):
        key = "app: gradlew connectedAndroidTest --tests com.b#collective.lumin.reader.ReaderInstrumentedTest"
        for i in range(3):
            sl.log_event("released", owner="a", job="j", type="test", held_minutes=2.0, outcome="ok",
                         peak_mem_gb=5.0, cmd_key=key)
        hp = os.path.join(self.home, "history.jsonl")
        info = os.stat(hp)
        sl.write_json(os.path.join(self.home, "history.stats.json"), {   # version 3: the name was *** in its keys
            "v": 3, "size": info.st_size, "mtime": info.st_mtime, "head_len": 0, "head": "",
            "stats": dict(sl._stats_fresh(), learn={"c\napp: gradlew connectedAndroidTest --tests ***": []})})
        sl._STATS.clear()
        self.assertIn(sl.learn_keys("a", "test", "j", key)[0], sl.learned_stats()["learn"])

    def test_json_files_are_compact_but_the_config_stays_readable(self):
        p = os.path.join(self.home, "x.json")
        sl.write_json(p, {"a": [1, 2]})
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{"a":[1,2]}')
        sl.write_json(p, {"a": 1}, readable=True)
        with open(p, encoding="utf-8") as f:
            self.assertEqual(f.read(), '{\n "a": 1\n}')


class SelfLaunch(Base):
    """B3: Studio Lock starts itself through runpy with its own folder first: cached bytecode, always the right file."""
    def probe(self, name):
        d = os.path.join(self.home, "code")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, name)
        with open(p, "w") as f:
            f.write("import json, sys\nif __name__ == '__main__':\n    print(json.dumps({'file': __file__, "
                    "'argv': sys.argv, 'orig': getattr(sys, 'orig_argv', None)}))\n")
        return p

    def run_boot(self, cmd):
        env = dict(os.environ, STUDIO_LOCK_HOME=self.home)
        env.pop("PYTHONDONTWRITEBYTECODE", None)
        r = subprocess.run(cmd, capture_output=True, text=True, cwd=self.cwd, env=env)
        self.assertEqual(r.returncode, 0, r.stderr)
        return json.loads(r.stdout)

    def test_the_right_file_with_cached_bytecode(self):
        os.makedirs(self.home + "-private")                  # the compiled copy is kept only in the private folder
        for n in ("runpy.py", "json.py", "importlib.py", "probe_mod.py"):     # planted in the caller's folder
            with open(os.path.join(self.cwd, n), "w") as f:
                f.write("raise SystemExit('planted %s ran')\n" % n)
        p = self.probe("probe_mod.py")
        got = self.run_boot(sl.self_command(["a", "--", "b"], script=p))
        self.assertEqual(os.path.realpath(got["file"]), os.path.realpath(p))
        self.assertEqual(got["argv"][1:], ["a", "--", "b"])
        kept = [x for _, _, fs in os.walk(os.path.join(self.home + "-private", "pycache")) for x in fs]
        self.assertTrue(any(x.startswith("probe_mod.") for x in kept), kept)   # bytecode kept for next time, in
        self.assertFalse(os.path.isdir(os.path.join(os.path.dirname(p), "__pycache__")))   # private, never beside
        self.assertFalse(os.path.isdir(os.path.join(self.home, "pycache")))     # never in the shared folder
        self.assertEqual(self.run_boot(sl.self_command(["c"], script=p))["argv"][1:], ["c"])

    def test_a_file_not_named_like_a_module_runs_by_path(self):
        p = self.probe("studio-lock copy.py")
        got = self.run_boot(sl.self_command(["x"], script=p))
        self.assertEqual(os.path.realpath(got["file"]), os.path.realpath(p))
        self.assertFalse(os.path.isdir(os.path.join(os.path.dirname(p), "__pycache__")))

    def test_interpreter_flags_are_kept_for_a_restart(self):
        p = self.probe("probe_flags.py")
        got = self.run_boot(sl.self_command(["x"], [sys.executable, "-X", "utf8"], script=p))
        if sys.version_info >= (3, 10):                 # sys.orig_argv exists from Python 3.10
            self.assertEqual(got["orig"][1:3], ["-X", "utf8"])
            self.assertEqual(got["orig"][-2:], [got["argv"][0], "x"])

    def test_studio_lock_itself_starts_this_way(self):
        r = subprocess.run(sl.self_command(["--version"]), capture_output=True, text=True, cwd=self.cwd)
        self.assertIn(sl.__version__, r.stdout)


class Readings(Base):
    """B4: a processor and disk sample is reused for 3 seconds by any process; memory is always read fresh."""
    def setUp(self):
        super().setUp()
        self.in_home()
        os.environ.pop("STUDIO_LOCK_FAKE_LIVE", None)   # the real path (the patch restores it)
        sl._READING.clear()
        self.addCleanup(sl._READING.clear)
        self.mem = [8.0]
        self.calls = {"cpu": 0, "mem": 0}

        def cpu(sample_seconds=1.0):
            self.calls["cpu"] += 1
            return 42.0

        def mem():
            self.calls["mem"] += 1
            return {"total_gb": 16.0, "avail_gb": self.mem[0], "pressure": "normal", "commit_free_gb": None}
        for name, fn in (("cpu_percent", cpu), ("mem_state", mem), ("disk_busy", lambda: {"psi": 1.0})):
            patch = mock.patch.object(sl, name, fn)
            patch.start()
            self.addCleanup(patch.stop)

    def age(self, seconds):
        for r in (sl._READING, None):
            if r is None:
                p = os.path.join(self.home, "readings.json")
                with open(p, encoding="utf-8") as f:
                    r = json.load(f)
                r["t"] -= seconds
                sl.write_json(p, r)
            else:
                r["t"] -= seconds

    def test_reused_for_three_seconds_memory_always_fresh(self):
        self.assertEqual(sl.live_v4()["cpu"], 42.0)
        self.assertEqual(self.calls, {"cpu": 1, "mem": 2})
        self.mem[0] = 5.0                               # a dip, right after the sample: the better reading counts
        lv = sl.live_v4()
        self.assertEqual((self.calls["cpu"], self.calls["mem"]), (1, 3))     # no new sample; memory read again
        self.assertEqual((lv["cpu"], lv["disk"], lv["avail_gb"]), (42.0, {"psi": 1.0}, 8.0))
        self.age(1.5)                                   # the sample's memory is over a second old: fresh alone
        self.assertEqual(sl.live_v4()["avail_gb"], 5.0)
        sl._READING.clear()                             # another process: the shared file
        self.assertEqual(sl.live_v4()["cpu"], 42.0)
        self.assertEqual(self.calls["cpu"], 1)
        self.age(2)                                     # over 3 seconds old: sampled again
        sl.live_v4()
        self.assertEqual(self.calls["cpu"], 2)

    def test_another_computers_or_a_future_reading_is_never_used(self):
        sl.live_v4()
        for change in ({"host": "elsewhere"}, {"t": sl.time.time() + 60}):
            p = os.path.join(self.home, "readings.json")
            with open(p, encoding="utf-8") as f:
                r = dict(json.load(f), **change)
            sl.write_json(p, r)
            sl._READING.clear()
            n = self.calls["cpu"]
            sl.live_v4()
            self.assertEqual(self.calls["cpu"], n + 1)

    def test_a_sample_without_the_disk_serves_status_but_not_a_booking(self):
        sl.live()
        self.assertEqual(self.calls["cpu"], 1)
        sl.live()
        self.assertEqual(self.calls["cpu"], 1)          # status again: reused
        self.assertEqual(sl.live_v4()["disk"], {"psi": 1.0})
        self.assertEqual(self.calls["cpu"], 2)          # a booking needs the disk too: sampled
        sl.live()
        self.assertEqual(self.calls["cpu"], 2)

    def test_a_pinned_reading_is_never_kept(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": "cpu=99,avail=1"}):
            self.assertEqual(sl.live_v4()["cpu"], 99.0)
        self.assertFalse(os.path.exists(os.path.join(self.home, "readings.json")))


class StatusCost(Base):
    """B5: status and the dashboard: no board save without a change, the week reused for a minute, graphics load
    on Windows through pdh.dll."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_board_is_saved_only_when_tidying_changed_it(self):
        self.board(holds=[self.hold(4)])
        p = os.path.join(self.home, "board.json")
        before = os.stat(p).st_mtime_ns
        sl.board_now()
        self.assertEqual(os.stat(p).st_mtime_ns, before)
        self.board(holds=[self.hold(4, pid=2 ** 22 + 7)])   # its process is gone: tidying clears it
        sl.board_now()
        self.assertEqual(self.read_board()["holds"], [])

    def test_the_week_is_reused_for_a_minute(self):
        sl._WEEK.clear()
        self.addCleanup(sl._WEEK.clear)
        with mock.patch.object(sl, "_week", side_effect=lambda days: {"days": days, "owners": {}}) as w:
            sl.week()
            sl.week()
            self.assertEqual(w.call_count, 1)
            for k in list(sl._WEEK):
                sl._WEEK[k] = (sl._WEEK[k][0] - 61, sl._WEEK[k][1])
            sl.week()
            self.assertEqual(w.call_count, 2)

    def test_windows_graphics_load_comes_from_pdh(self):
        with mock.patch.object(sl, "IS_WIN", True), \
                mock.patch.object(sl, "pdh_values", lambda paths, gap=0.0: {sl.GPU_3D: {"a": 30.0, "b": 20.5}}), \
                mock.patch.object(sl.subprocess, "run", side_effect=AssertionError("typeperf ran")):
            self.assertEqual(sl.gpu_percent(), 50.5)


class PlanCache(Base):
    """B6: a plan is reused for 10 seconds only while the same jobs wait and run; fallbacks are written down at most
    once a minute."""
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._PLAN.clear()
        self.addCleanup(sl._PLAN.clear)
        self.m = {"cores": 16, "memory_gb": 64.0, "keep_cores": 4, "keep_memory_gb": 16.0, "budget_cores": 12,
                  "budget_memory_gb": 48.0}

    def q(self, owner, job):
        return {"owner": owner, "job": job, "type": "test", "resources": [], "cpu": 2, "mem_gb": 40, "gpu": False,
                "expected_minutes": 2, "since": ago(5), "seen": sl.iso(), "waiting_on_purpose": True}

    def plan(self, b, real):
        return sl.planner_refusal(b, ("me", "long export"), "other", {"cpu": 6, "mem_gb": 40, "gpu": False}, [], 60,
                                  False, sl.Knowledge(), self.m)

    def test_the_plan_follows_the_board(self):
        real, calls = sl.best_order, []

        def counting(*a, **k):
            calls.append(1)
            return real(*a, **k)
        b = {"holds": [], "queue": [self.q("x", "quick check")], "down": {}}
        with mock.patch.object(sl, "best_order", counting):
            first = self.plan(b, real)
            self.assertIn("letting x", first)
            self.assertEqual(self.plan(b, real), first)
            self.assertEqual(len(calls), 1)                             # the same board: reused
            b["queue"].append(self.q("y", "another"))                   # another job waits: planned again
            self.plan(b, real)
            self.assertEqual(len(calls), 2)
            b["holds"].append(dict(self.hold(4), started=sl.iso()))     # another job runs: planned again
            self.plan(b, real)
            self.assertEqual(len(calls), 3)
            b["queue"].pop()                                            # one left the line: planned again
            self.plan(b, real)
            self.assertEqual(len(calls), 4)
            sl._PLAN["t"] -= 11                                         # older than 10 seconds: planned again
            self.plan(b, real)
            self.assertEqual(len(calls), 5)

    def test_fallbacks_are_written_down_once_a_minute(self):
        sl._FALLBACK.clear()
        self.addCleanup(sl._FALLBACK.clear)
        for _ in range(3):
            sl.planner_fallback(("me", "j"), "the plan took 250 ms")
        sl.planner_fallback(("me", "j"), "ValueError: boom")
        self.assertEqual([r["why"] for r in history(self.home) if r["kind"] == "planner_fallback"],
                         ["the plan took 250 ms", "ValueError: boom"])


class SeenSaves(Base):
    """B7: a refused try saves the board only when its queue entry changed, or its "seen" is a minute old."""
    def test_a_fresh_seen_alone_is_no_save(self):
        self.in_home()
        self.board(holds=[self.hold(20)])
        cfg = sl.load_config(sl.config_path())
        c = {"cpu": 2, "mem_gb": 40.0, "gpu": False, "source": "given"}
        p = os.path.join(self.home, "board.json")        # each save is a new file put in place: a new inode

        def try_once(mem=40.0):
            ok, why = sl.try_book(cfg, "a", "export", 5.0, os.getpid(), "test", [], dict(c, mem_gb=mem), "claim")
            self.assertFalse(ok)
            self.assertIn("not enough room", why)
            return os.stat(p).st_ino
        first = try_once()
        self.assertEqual(try_once(), first)                     # only "seen" would change: not saved
        b = self.read_board()
        b["queue"][0]["seen"] = ago(2)
        self.board(holds=b["holds"], queue=b["queue"])
        saved = os.stat(p).st_ino
        self.assertNotEqual(try_once(), saved)                  # a minute old: refreshed
        self.assertLess(sl.minutes_since(self.read_board()["queue"][0]["seen"]), 0.5)
        saved = os.stat(p).st_ino
        self.assertNotEqual(try_once(mem=39.0), saved)          # the entry itself changed: saved
        self.assertEqual(self.read_board()["queue"][0]["mem_gb"], 39.0)


class TicketScans(Base):
    """B8: scans for live tickets don't parse finished ones; pruning runs at most hourly."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def put(self, tid, state, old_days=0, layout=None):
        t = {"id": tid, "state": state, "owner": "a", "job": "j", "created": sl.iso(), "host": socket.gethostname()}
        p = sl.ticket_file(tid)
        if layout:                                      # not written the usual way: state far from the start
            t = dict(sorted(t.items()), **{"note": "x" * 300})
            t.pop("state")
            t["state"] = state
            with open(p, "w", encoding="utf-8") as f:
                json.dump(t, f)
        else:
            sl.write_json(p, t)
        if old_days:
            when = sl.time.time() - old_days * 86400
            os.utime(p, (when, when))

    def test_finished_tickets_are_not_read_whole(self):
        runner = sleeper(self)
        for i, st in enumerate(("done", "failed", "canceled")):
            self.put("t000000a%d" % i, st)
        self.put("t000000b1", "done", layout="other")
        sl.save_ticket({"id": "t000000c1", "state": "waiting", "owner": "a", "job": "j", "created": sl.iso(),
                        "host": socket.gethostname(), "runner_pid": runner.pid,
                        "runner_start": sl.pid_start(runner.pid)})
        real, read = sl.read_ticket, []
        with mock.patch.object(sl, "read_ticket", lambda tid: read.append(tid) or real(tid)):
            got = sl.all_tickets(live_only=True)
        self.assertEqual([t["id"] for t in got], ["t000000c1"])
        self.assertEqual(sorted(read), ["t000000b1", "t000000c1"])     # the other layout: read whole, then dropped
        self.assertEqual(len(sl.all_tickets()), 5)

    def test_pruning_runs_at_most_hourly(self):
        self.put("t000000d1", "done", old_days=8)
        sl.prune_tickets()
        self.assertFalse(os.path.exists(sl.ticket_file("t000000d1")))
        self.put("t000000d2", "done", old_days=8)
        sl.prune_tickets()
        self.assertTrue(os.path.exists(sl.ticket_file("t000000d2")))   # within the hour: left for next time
        stamp = os.path.join(self.home, "tickets.pruned")
        when = sl.time.time() - 3601
        os.utime(stamp, (when, when))
        self.put("t000000d3", "waiting", old_days=8)                     # a live ticket is never pruned
        sl.prune_tickets()
        self.assertFalse(os.path.exists(sl.ticket_file("t000000d2")))
        self.assertTrue(os.path.exists(sl.ticket_file("t000000d3")))


class DetectOften(Base):
    """B9: everyday commands look for new tools and devices at most every 10 minutes."""
    def test_detection_is_due_every_ten_minutes(self):
        self.in_home()
        cp = os.path.join(self.home, "config.json")
        self.assertTrue(sl.detect_due(cp))
        self.assertFalse(sl.detect_due(cp))
        self.assertTrue(sl.detect_due(os.path.join(self.home, "other.json")))   # another config: looked at now
        self.assertFalse(sl.detect_due(cp))                                     # and each config keeps its clock
        stamp = os.path.join(self.home, "detected.stamp")
        when = sl.time.time() - 601
        os.utime(stamp, (when, when))
        self.assertTrue(sl.detect_due(cp))

    def test_status_finds_new_tools_once_then_waits(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": True, "resources": {}}, f)
        self.cli("status")
        self.assertTrue(os.path.exists(os.path.join(self.home, "detected.stamp")))
        with mock.patch.object(sl, "detect", side_effect=AssertionError("looked again")):
            self.in_home()
            self.assertFalse(sl.detect_due(os.path.join(self.home, "config.json")))


class GraphicsSampling(Base):
    """B10: graphics use is measured for a job's first 3 runs, while it shows graphics use, or when it booked
    graphics; not for every job every 30 seconds."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def runs(self, n, gpu_max=0, gpu_mem=None):
        for i in range(n):
            sl.log_event("released", owner="a", job="export", type="build", held_minutes=2.0, outcome="ok",
                         peak_mem_gb=1.0, gpu_max=gpu_max, gpu_mem_gb=gpu_mem, cmd_key="app: make all")

    def test_only_while_it_is_worth_it(self):
        worth = lambda: sl.gpu_worth_sampling("a", "build", "export", "app: make all")   # noqa: E731
        self.assertTrue(worth())                        # never run: measured
        self.runs(2)
        self.assertTrue(worth())                        # fewer than 3 runs: measured
        self.runs(1)
        self.assertFalse(worth())                       # 3 runs, no graphics at all: not measured
        self.runs(1, gpu_max=30)
        self.assertTrue(worth())                        # it used graphics: measured again

    def test_the_run_passes_it_on(self):
        self.runs(3)
        got = {}

        def fake(cmd, v4=False, info=None, **k):
            got.update(info)
            return 0, {}
        with mock.patch.object(sl, "run_watched", fake), mock.patch("sys.stdout", new_callable=__import__("io").StringIO):
            sl.main(["run", "--owner", "a", "--job", "export", "--type", "build", "--minutes", "1", "--", "make",
                     "all"])
        self.assertIn("sample_gpu", got)
        self.assertFalse(got["sample_gpu"] and not got.get("gpu"))


class NiceLater(Base):
    """Round B, nice later: one process list for all of a job's resources; no camera walk without a camera."""
    def test_one_process_list_for_all_resources(self):
        self.in_home()
        cfg = {"resources": {"phone": {"processes": ["adb"]}, "blender": {"processes": ["blender"]}}, "machine": {},
               "auto_detect": False}
        calls = []
        with mock.patch.object(sl, "list_processes", lambda: calls.append(1) or [(999999, 1, "blender -b x")]):
            ok, why = sl.try_book(cfg, "a", "j", 5.0, os.getpid(), "other", ["blender", "phone"],
                                  {"cpu": 1, "mem_gb": 1.0, "gpu": False, "source": "given"}, "claim")
        self.assertEqual(len(calls), 1)
        self.assertFalse(ok)
        self.assertIn("blender", why)

    @unittest.skipUnless(sys.platform.startswith("linux"), "the Linux camera check")
    def test_no_camera_no_walk(self):
        real = os.listdir

        def listdir(p="."):
            if p == "/proc":
                raise AssertionError("walked every process")
            return real(p)
        with mock.patch.object(sl.os, "listdir", listdir), mock.patch("glob.glob", lambda pattern: []), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "0"}):
            self.assertEqual(sl._av_in_use(), [])


if __name__ == "__main__":
    unittest.main()
