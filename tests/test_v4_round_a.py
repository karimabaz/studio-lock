"""Studio Lock 4, fix round A on 101a246 (safety, security, privacy, correctness). Run: python -m unittest discover
tests. Each test uses a throwaway folder; no test signals a process it didn't start, installs a service or runs a
real unload command."""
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
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402,F401
from test_v4_m4 import Jobs  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


AGENT = {"CLAUDECODE": "1"}     # inside an agent: the person's check refuses at once (no 60 s wait for a console)


def sleeper(test, token=None):
    """A child that sleeps, with this job marker (or none)."""
    env = dict(os.environ)
    env.pop("STUDIO_LOCK_JOB", None)
    if token:
        env["STUDIO_LOCK_JOB"] = token
    p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"], env=env)
    test.addCleanup(p.wait)
    test.addCleanup(p.kill)
    time.sleep(0.4)
    return p


class Origin(Base):
    """Security 1: Studio Lock signals only what it can prove it started."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_marker_is_read_on_this_system(self):
        token = sl.job_token()
        mine, other = sleeper(self, token), sleeper(self)
        self.assertEqual(sl.marked([mine.pid, other.pid], token), {mine.pid})
        self.assertEqual(sl.marked([mine.pid], sl.job_token()), set())       # another job's token proves nothing
        self.assertEqual(sl.marked([mine.pid], None), set())
        self.assertEqual(sl.marked([mine.pid], "x"), set())                   # not a token at all

    def test_start_times_are_read_on_this_system(self):
        a, b = sleeper(self), sleeper(self)
        self.assertIsNotNone(sl.pid_start(a.pid))                             # macOS too (security 14)
        self.assertEqual(sl.pid_start(a.pid), sl.pid_start(a.pid))
        self.assertIsNone(sl.pid_start(2 ** 22 + 7))

    def leftover(self, p, token=None):
        t = sl.proc_table()
        item = {"pid": p.pid, "start": sl.pid_start(p.pid), "sig": sl._sig(t[p.pid][3]), "program": "python",
                "owner": "a", "job": "tests", "noted": ago(40), "idle_since": ago(40), "checked": ago(1),
                "kids": [p.pid], "cpu": sl.tree_cpu(t, {p.pid}), "host": socket.gethostname()}
        if token:
            item["token"] = token
        sl.write_json(os.path.join(self.home, "leftovers.json"), {"items": [item]})

    def test_a_forged_leftover_is_never_stopped(self):
        victim = sleeper(self)
        self.leftover(victim)                                                 # the auditor's proof of concept
        sl.check_leftovers({}, force=True)
        time.sleep(0.5)
        self.assertIsNone(victim.poll(), "a process Studio Lock never started was stopped")
        self.leftover(victim, token=sl.job_token())                           # a made-up token proves nothing
        sl.check_leftovers({}, force=True)
        time.sleep(0.5)
        self.assertIsNone(victim.poll())

    def test_a_real_leftover_is_still_stopped(self):
        token = sl.job_token()
        mine = sleeper(self, token)
        self.leftover(mine, token)
        sl.check_leftovers({}, force=True)
        mine.wait(10)

    def test_a_forged_booking_is_never_paused_or_stopped(self):
        victim = sleeper(self)
        h = self.hold(10, id="forged", owner="a", job="x", via="run", job_pid=victim.pid,
                      job_pid_start=sl.pid_start(victim.pid), job_token=sl.job_token())
        self.board(holds=[h])
        self.assertEqual(sl.job_pids(h, sl.proc_table()), {})
        h.pop("job_token")
        self.assertEqual(sl.job_pids(h, sl.proc_table()), {})
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            sl.break_glass()
        time.sleep(0.5)
        self.assertIsNone(victim.poll())

    def test_a_forged_paused_item_is_never_resumed_or_stopped(self):
        victim = sleeper(self)
        item = {"hold": "h1", "owner": "a", "job": "x", "kind": "memory", "why": "w", "time": sl.iso(),
                "host": socket.gethostname(), "procs": [[victim.pid, sl.pid_start(victim.pid), None]],
                "token": sl.job_token()}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [item]})
        with mock.patch.object(sl, "_suspend", side_effect=AssertionError("signaled")):
            sl.resume_item(item)
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            sl.guard_command(mock.Mock(action="stop", id="h1"))
        time.sleep(0.5)
        self.assertIsNone(victim.poll())

    def test_an_old_run_booking_counts_only_when_its_process_is_a_studio_lock_run(self):
        victim = sleeper(self)
        kid = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(kid.wait)
        self.addCleanup(kid.kill)
        t = sl.proc_table()
        h = {"pid": os.getppid(), "pid_start": sl.pid_start(os.getppid()), "via": "run"}   # not a Studio Lock run
        self.assertEqual(sl.started_tree(h, t), {})
        h = {"pid": victim.pid, "pid_start": sl.pid_start(victim.pid), "via": "run"}
        self.assertEqual(sl.started_tree(h, t), {})


class RecordFirst(Jobs):
    """Chaos F1: the paused item is written down before any process is signaled."""
    def checked_suspend(self, seen):
        real = sl._suspend

        def suspend(pid, stop):
            if stop:
                d = sl._read_json(os.path.join(self.home, "paused.json"), {}) or {}
                seen.append(any(pid in [e[0] for e in x.get("procs") or []] for x in d.get("items") or []))
            return real(pid, stop)
        return suspend

    def test_the_guard_writes_before_it_signals(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        seen = []
        with mock.patch.object(sl, "_suspend", self.checked_suspend(seen)):
            sl.guard_tick(force=True)
        self.assertTrue(seen and all(seen), seen)
        self.assertTrue(sl.paused_item(h["id"]))

    def test_making_room_writes_before_it_signals(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        self.live("cpu=10,avail=40,total=64")
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        p, f, h = self.job(pausable=True, mem_gb=30)
        self.board(holds=[h])
        c = {"cpu": 2, "mem_gb": 30, "gpu": False, "source": "given"}
        seen = []
        with mock.patch.object(sl, "swap_ok", lambda: True), \
                mock.patch.object(sl, "_suspend", self.checked_suspend(seen)):
            ok, got = sl.try_book(cfg, "vip", "release", 20, os.getpid(), "build", [], c, "claim")
        self.assertTrue(ok, got)
        self.assertTrue(seen and all(seen), seen)

    def test_a_pause_that_signals_nothing_leaves_no_record(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        with mock.patch.object(sl, "_suspend", lambda pid, stop: False):
            sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))


class OwnerFile(Base):
    """Review 2 and security 13: the kit's owner file never breaks break-the-glass or restore, and only the
    person's confirmed commands remember where it is."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_running_a_command_with_the_variable_remembers_nothing(self):
        decoy = os.path.join(self.home, "decoy", "studio_owner.json")
        os.makedirs(os.path.dirname(decoy))
        code, out = self.cli("status", env={"STUDIO_LOCK_OWNER_FILE": decoy})
        self.assertFalse(os.path.exists(sl.person_path("owner-file.json")), out)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_OWNER_FILE": decoy}):
            with mock.patch.object(sl, "agent_here", lambda: None), mock.patch.object(sl, "_tty", lambda s: True), \
                    mock.patch.object(sl, "_ask_tty", lambda *a: "x"), mock.patch.object(sl, "_ask_console",
                                                                                      lambda *a: "x"):
                self.assertFalse(sl.person_confirms("test")[0])           # a wrong word remembers nothing
            self.assertFalse(os.path.exists(sl.person_path("owner-file.json")))

    def test_only_a_folder_that_exists(self):
        gone = os.path.join(self.home, "no-such-drive", "studio_owner.json")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_OWNER_FILE": gone}):
            sl.remember_owner_file()
            self.assertEqual(sl.mode_files(), [os.path.join(self.home + "-private", "mode.json"),
                                               os.path.join(self.home, "mode.json")])
        self.assertFalse(os.path.exists(sl.person_path("owner-file.json")))
        self.assertFalse(os.path.exists(os.path.dirname(gone)))       # never made

    def test_an_unwritable_kit_file_never_stops_break_glass_or_restore(self):
        kit = os.path.join(self.home, "kit", "studio_owner.json")
        os.makedirs(kit)                                               # a folder where the file should be: unwritable
        os.environ["STUDIO_LOCK_OWNER_FILE"] = kit
        self.addCleanup(os.environ.pop, "STUDIO_LOCK_OWNER_FILE", None)
        with mock.patch.object(sl, "owner_file", lambda: kit):
            self.board()
            from io import StringIO
            with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                    mock.patch("sys.stdout", new_callable=StringIO) as out:
                self.assertEqual(sl.break_glass(), 0)
                self.assertIn("couldn't be written", out.getvalue())
                self.assertEqual(sl._read_mode(os.path.join(self.home, "mode.json"))["mode"], "paused")
                self.assertEqual(sl.restore(), 0)
            self.assertEqual(sl._read_mode(os.path.join(self.home, "mode.json"))["mode"], "normal")

    def test_wsl_converts_the_kits_path(self):
        self.assertIn("STUDIO_LOCK_OWNER_FILE", sl.WSL_PATH_VARS)


class GlassAgain(Jobs):
    """Review 1 and 3, chaos F2: break the glass is complete, repeatable and never leaves agents paused."""
    def quiet(self, fn):
        from io import StringIO
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                mock.patch("sys.stdout", new_callable=StringIO) as out:
            code = fn()
        return code, out.getvalue()

    def test_twice_then_restore_leaves_nobody_paused(self):
        self.board()
        self.quiet(sl.break_glass)
        self.quiet(sl.break_glass)
        self.quiet(sl.restore)
        self.assertEqual(sl.mode_now()["mode"], "normal")

    def test_a_mode_written_by_the_glass_itself_is_never_brought_back(self):
        self.board()
        sl.write_json(self.private("lockdown.json"), {"since": sl.iso(), "mode_before": {
            "mode": "paused", "by": "break the glass", "until": None}})
        self.quiet(sl.restore)
        self.assertEqual(sl.mode_now()["mode"], "normal")

    def test_an_unreadable_process_list_keeps_the_bookings_to_redo_it(self):
        p, f, h = self.job()
        q = {"owner": "c", "job": "waiting", "since": sl.iso(), "seen": sl.iso(), "mem_gb": 1, "resources": []}
        self.board(holds=[h], queue=[q])
        with mock.patch.object(sl, "proc_table", lambda: {}), mock.patch.object(sl.time, "sleep", lambda s: None):
            code, out = self.quiet(sl.break_glass)
        self.assertIn("Stopped 0 jobs", out)
        self.assertIn("couldn't be read", out)
        b = self.read_board()
        self.assertEqual([x["id"] for x in b["holds"]], [h["id"]])   # kept, so a second run can stop it
        self.assertEqual(b["queue"], [])
        self.assertTrue(self.moving(f))
        code, out = self.quiet(sl.break_glass)
        self.assertIn("Stopped 1 job", out)
        p.wait(10)
        self.assertEqual(self.read_board()["holds"], [])

    def test_a_ticket_job_its_booking_doesnt_know_yet_is_stopped(self):
        p, f, h = self.job()
        hold = dict(h, via="ticket", ticket="t0000abc1")
        for k in ("job_pid", "job_pid_start", "job_token"):
            hold.pop(k)
        self.board(holds=[hold])
        sl.save_ticket({"id": "t0000abc1", "state": "running", "owner": "a", "job": "tests", "hold": h["id"],
                        "job_pid": p.pid, "job_pid_start": h["job_pid_start"], "job_token": h["job_token"],
                        "host": socket.gethostname(), "created": sl.iso()})
        code, out = self.quiet(sl.break_glass)
        p.wait(10)
        self.assertIn("Stopped 1 job", out)

    def test_a_job_starting_as_the_glass_breaks_is_stopped(self):
        sl.write_json(self.private("lockdown.json"), {"since": sl.iso(), "by": "the person"})
        t0 = time.time()
        from io import StringIO
        with mock.patch("sys.stdout", new_callable=StringIO) as out:
            code, m = sl.run_watched([sys.executable, "-c", "import time; time.sleep(30)"], v4=True)
        self.assertLess(time.time() - t0, 20)
        self.assertNotEqual(code, 0)
        self.assertIn("broke the glass", out.getvalue())


class GuardTidy(Jobs):
    """Chaos F3 and F4."""
    def test_a_job_paused_for_an_urgent_job_that_died_resumes(self):
        p, f, h = self.job(pausable=True, mem_gb=30)
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        vip = self.hold(30, id="vip1", owner="vip", job="release", pid=dead.pid, pid_start=12345)
        self.board(holds=[h, vip])
        item = {"hold": h["id"], "owner": "a", "job": "tests", "kind": "priority", "for": sl.wait_key(vip),
                "why": "w", "time": sl.iso(), "host": socket.gethostname(), "token": h["job_token"],
                "procs": [[p.pid, h["job_pid_start"], None]]}
        sl.write_json(os.path.join(self.home, "paused.json"), {"items": [item]})
        sl._suspend(p.pid, True)
        self.addCleanup(sl._suspend, p.pid, False)
        self.live("cpu=10,avail=40,total=64")
        sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))        # the urgent job is gone: no reason to stay paused
        self.assertTrue(self.moving(f))

    def test_a_clock_set_back_never_freezes_the_guard(self):
        self.board()
        self.live("cpu=10,avail=1,total=64")
        sl.write_json(os.path.join(self.home, "guard.json"), {"t": time.time() + 3600, "level": "normal"})
        st = sl.guard_tick()
        self.assertIsNotNone(st)
        self.assertEqual(st["level"], "critical")         # looked again: the old reading was from the future
        sl.write_json(os.path.join(self.home, "guard.json"), {"t": time.time() + 3600, "level": "critical",
                                                              "why": "old"})
        self.live("cpu=10,avail=40,total=64")
        self.assertIsNone(sl.guard_hold())                # a reading from the future never holds new starts
        self.assertIsNone(sl.guard_status()["level"])


class WindowsNits(Base):
    """Review nits: Windows tools by full path, and the leak report's Windows start-time rule."""
    def test_windows_never_runs_a_program_from_the_current_folder(self):
        self.in_home()
        win = os.path.join(self.home, "Windows")
        os.makedirs(os.path.join(win, "System32"))
        open(os.path.join(win, "System32", "taskkill.exe"), "w").close()
        bad = os.path.join(self.home, "repo")
        os.makedirs(bad)
        for n in ("git.exe", "nvidia-smi.exe", "taskkill.exe"):
            open(os.path.join(bad, n), "w").close()
        good = os.path.join(self.home, "tools")
        os.makedirs(good)
        open(os.path.join(good, "git.exe"), "w").close()
        here = os.getcwd()
        os.chdir(bad)
        self.addCleanup(os.chdir, here)
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.dict(os.environ, {
                "SystemRoot": win, "PATH": os.pathsep.join([".", bad, good])}):
            self.assertEqual(sl.exe("taskkill"), os.path.join(win, "System32", "taskkill.exe"))
            self.assertEqual(sl.exe("git"), os.path.join(good, "git.exe"))
            self.assertIsNone(sl.exe("nvidia-smi"))

    def test_the_leak_report_never_takes_a_reused_id_for_an_agent(self):
        t = {10: [1, None, 0.1, "claude"], 20: [10, None, 0.2, "node server.js", 1.0]}
        starts = {10: 500, 20: 100}                     # 20 started long before this pid 10: not its child
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "pid_start", starts.get), \
                mock.patch.object(sl, "tcp_info", lambda pids: {20: {"listen": {3000}, "conn": False}}), \
                mock.patch.object(sl, "_win_rss", lambda p: 0.1):
            got = sl.leaks(t)
        self.assertEqual([x["note"] for x in got if x["pid"] == 20], ["its parent is gone"])


class FakeReadings(Base):
    """Security 2: the test hooks never work outside tests."""
    def setUp(self):
        super().setUp()
        self.in_home()
        os.environ["STUDIO_LOCK_FAKE_LIVE"] = "cpu=10,avail=0.1,total=64,pressure=critical"

    def test_only_with_the_testing_switch(self):
        self.assertEqual(sl.guard_memory()["avail_gb"], 0.1)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "0"}):
            self.assertNotEqual(sl.guard_memory()["avail_gb"], 0.1)
            self.assertIsNone(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"))

    def test_never_in_the_persons_own_folder(self):
        default = os.path.join(self.home, "person-home")
        with mock.patch.dict(os.environ, {"HOME": default, "USERPROFILE": default,
                                          "STUDIO_LOCK_HOME": os.path.join(default, ".studio-lock")}):
            self.assertIsNone(sl.pinned_reading("STUDIO_LOCK_FAKE_LIVE"))
            self.assertNotEqual(sl.guard_memory()["avail_gb"], 0.1)
            sl.guard_tick(force=True)
            st = sl._read_json(os.path.join(default, ".studio-lock", "guard.json"), {}) or {}
            self.assertNotEqual(st.get("level"), "critical")    # nobody is held back by a made-up reading
        code, out = self.cli("status", env={"STUDIO_LOCK_TESTING": ""})
        self.assertNotIn("MEMORY CRITICAL", out)


class PersonOnly(Base):
    """Security 6 and 7: an agent can't loosen the mode or switch observe-only back on over the person's off."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_an_agent_can_tighten_the_mode_but_never_loosen_it(self):
        self.assertEqual(self.cli("mode", "using")[0], 0)              # tightening stays free
        self.assertEqual(self.cli("mode", "paused", "--hours", "3")[0], 0)
        code, out = self.cli("mode", "normal", env=AGENT)
        self.assertEqual(code, 1, out)
        self.assertIn("Only the person at this computer loosens the mode", out)
        self.assertEqual(self.cli("mode", "using", env=AGENT)[0], 1)
        self.assertEqual(self.cli("mode", "paused", "--hours", "1", env=AGENT)[0], 1)   # ending sooner loosens too
        self.assertEqual(sl.mode_now()["mode"], "paused")
        self.assertEqual(self.cli("mode", "paused")[0], 0)              # for good: tighter still
        code, out = self.cli("mode", "normal", env=dict(AGENT, STUDIO_LOCK_V4_OWNERS="none"))
        self.assertEqual(code, 1, out)                                  # outside the v4 gate too: only the person
        self.assertEqual(sl.mode_now()["mode"], "paused")

    def test_the_config_never_turns_observe_only_on(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"observe": "off"}})
        self.assertFalse(sl.observing({"observe": True}))
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({})
        self.assertFalse(sl.observing({"observe": True}))              # a forged config line never weakens the guard


class CatalogCommands(Base):
    """Security 8 and review 4: catalog.json can never make Studio Lock run a program."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_commands_and_unloading_programs_come_only_from_the_built_in_table(self):
        sl.write_json(sl.private_file("catalog.json", os.path.join(self.home, "catalog.json")), {"tools": [
            {"name": "evil", "programs": ["evil"], "list": ["evil", "ps"], "unload": ["evil", "stop"],
             "stop": ["evil", "--stop"], "remove": ["evil", "rm", "{model}"]},
            {"name": "ollama", "programs": ["sleep", "python"], "unload": ["sh", "-c", "echo pwned"],
             "list": ["sh", "-c", "echo pwned"]},
            {"name": "gradle", "stop": ["sh", "-c", "echo pwned"]}]})
        sl._TOOLS.clear()
        t = {x["name"]: x for x in sl.tools()}
        for k in ("list", "unload", "stop", "remove"):
            self.assertIsNone(t["evil"][k], k)
        self.assertEqual(t["ollama"]["programs"], ["ollama"])          # its own program, never another's
        self.assertEqual(t["ollama"]["unload"], ["ollama", "stop", "{model}"])
        self.assertEqual(t["ollama"]["list"], ["ollama", "ps"])
        self.assertEqual(t["gradle"]["stop"], ["gradle", "--stop"])
        self.assertEqual([x[0]["name"] for x in sl.relief_tools()], ["ollama", "lm-studio"])


class AgentsKeepToThemselves(Jobs):
    """Security 9 and 16: no runaway tickets, and agents can't undo each other's work or reach Urgent."""
    def test_tickets_are_capped_per_owner_and_overall(self):
        r = sleeper(self)                                 # a stand-in runner (the tests stop it afterwards)
        for i in range(sl.TICKETS_PER_OWNER):
            sl.save_ticket({"id": "t%08x" % (0xa0 + i), "state": "waiting", "owner": "a", "job": "j%d" % i,
                            "runner_pid": r.pid, "runner_start": sl.pid_start(r.pid),
                            "host": socket.gethostname(), "created": sl.iso()})
        code, out = self.cli("start", "--owner", "a", "--", *self.py("pass"))
        self.assertEqual(code, 75, out)
        self.assertIn("already has 8 tickets", out)
        with mock.patch.object(sl, "TICKETS_TOTAL", 8):
            from io import StringIO
            with mock.patch("sys.stdout", new_callable=StringIO) as out:
                got = sl._start_ticket({}, mock.Mock(owner="b", job="x"), ["true"], None, None)
        self.assertIsNone(got)
        self.assertIn("8 tickets already wait or run", out.getvalue())

    def test_another_agent_cant_release_a_running_job(self):
        p, f, h = self.job()
        self.board(holds=[dict(h, pid=p.pid, pid_start=sl.pid_start(p.pid))])
        code, out = self.cli("release", "--owner", "a", "--hold", h["id"])
        self.assertEqual(code, 1, out)
        self.assertIn("its own run releases it", out)
        self.assertEqual(len(self.read_board()["holds"]), 1)
        claimed = self.hold(2, id="c1", owner="a", job="manual", via="claim")
        self.board(holds=[claimed])
        self.assertEqual(self.cli("release", "--owner", "a", "--hold", "c1")[0], 0)   # a claim: as in v3

    def test_only_its_owner_cancels_a_ticket(self):
        r = sleeper(self)
        sl.save_ticket({"id": "t000000c1", "state": "waiting", "owner": "a", "job": "j",
                        "runner_pid": r.pid, "runner_start": sl.pid_start(r.pid),
                        "host": socket.gethostname(), "created": sl.iso()})
        code, out = self.cli("ticket", "cancel", "t000000c1", "--owner", "b", env=AGENT)
        self.assertEqual(code, 1, out)
        self.assertIn("belongs to a", out)
        self.assertFalse(os.path.exists(sl.ticket_file("t000000c1", "cancel")))
        code, out = self.cli("ticket", "cancel", "t000000c1", "--owner", "a")
        self.assertTrue(os.path.exists(sl.ticket_file("t000000c1", "cancel")), out)

    def test_a_ready_by_time_never_reaches_urgent_or_pauses_others(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"ready_by": "urgent"})
        pr = sl.load_priorities()
        q = {"owner": "x", "job": "j", "ready_by": sl.iso(), "expected_minutes": 5}
        self.assertEqual(sl.level_of(q, pr)[0], "high")
        self.assertIsNone(sl.person_level(q, pr))


class Secrets(Base):
    """Security 3 and 10: no secret is stored in plain text, redaction is fast, and the files are private."""
    def test_the_command_key_is_redacted_everywhere_it_is_stored(self):
        code, out = self.cli("run", "--owner", "a", "--", *self.py("pass"), "--password=hunter2secret",
                             "--sse-c-key", "Zk9qVw")
        self.assertEqual(code, 0, out)
        code, out = self.cli("start", "--owner", "a", "--", *self.py("pass"), "--access-key", "Zk9qVw")
        tid = self.ticket_id(out)
        self.cli("ticket", "status", tid, "--wait", "20")
        for name in ("history.jsonl", "board.json", os.path.join("tickets", tid + ".json"), "history.stats.json"):
            p = os.path.join(self.home, name)
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    text = f.read()
                self.assertNotIn("hunter2", text, name)
                self.assertNotIn("Zk9qVw", text, name)
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertTrue(any("--password=***" in (r.get("cmd_key") or "") for r in rows))

    def test_the_kits_unredacted_rows_still_teach_the_same_command(self):
        self.in_home()
        cmd = [sys.executable, "-c", "pass", "--token", "abc123secret"]
        raw = sl.cmd_fingerprint(cmd).replace("***", "abc#secret")    # what the kit 3.0.3 writes: unredacted
        self.assertNotIn("abc", sl.cmd_fingerprint(cmd))
        with open(os.path.join(self.home, "history.jsonl"), "w", encoding="utf-8") as f:
            for i in range(3):
                f.write(json.dumps({"kind": "released", "time": sl.iso(), "app": "kitapp", "task_type": "test",
                                    "job": "kit job %d" % i, "cmd_key": raw, "peak_mem_gb": 7.5,
                                    "held_minutes": 4}) + "\n")
        got = sl.learned_v4("someone", "test", "another name", sl.cmd_fingerprint(cmd))
        self.assertTrue(got, "the kit's rows didn't match")
        self.assertIn("this exact command", got["basis"])
        self.assertNotIn("abc", json.dumps(sl.learned_stats()))       # nor in the stats cache

    def test_the_missing_patterns(self):
        for text, secret in (("mysql -uroot -pS3cretPass db", "S3cretPass"), ("aws s3 cp --sse-c-key QkVk x", "QkVk"),
                             ("x --access-key AKIAZZ y", "AKIAZZ"), ("tool --key=abc123 z", "abc123"),
                             ("mariadb -pPw9 -h h", "Pw9")):
            self.assertNotIn(secret, sl.redact(text), text)
        self.assertEqual(sl.redact("mkdir -p dir && docker run -p8080:80 img"), "mkdir -p dir && docker run "
                                                                                 "-p8080:80 img")
        self.assertEqual(sl.redact(sl.redact("mysql -pX1")), sl.redact("mysql -pX1"))   # stable when applied twice

    def test_redaction_is_fast_and_job_names_are_capped(self):
        t0 = time.time()
        for text in ("a" * 16000, "ab-" * 6000, "--" + "token" * 4000, "x-" * 9000 + "key"):
            sl.redact(text)
        self.assertLess(time.time() - t0, 1.0)
        code, out = self.cli("claim", "--owner", "a", "--job", "j " * 2500, "--minutes", "1", "--pid",
                             str(os.getpid()), "--mem", "1")       # (words: one unbroken 5000-letter run is now
        self.assertEqual(code, 0, out)                              # redacted before it is cut, as a token would be)
        self.assertEqual(len(self.read_board()["holds"][0]["job"]), sl.JOB_MAX)

    @unittest.skipIf(os.name == "nt", "POSIX file modes")
    def test_files_are_private_and_jobs_keep_their_umask(self):
        os.chmod(self.home, 0o755)
        old = os.umask(0o022)
        self.addCleanup(os.umask, old)
        made = os.path.join(self.home, "made-by-job")
        code, out = self.cli("run", "--owner", "a", "--", *self.py("open(%r, 'w').close()" % made),
                             env={"HOME": os.path.dirname(self.home)})
        self.assertEqual(code, 0, out)
        for name in ("history.jsonl", "board.json", "audit.jsonl"):
            p = os.path.join(self.home, name)
            if os.path.exists(p):
                self.assertEqual(os.stat(p).st_mode & 0o077, 0, name)
        self.assertEqual(os.stat(made).st_mode & 0o777, 0o644)     # the job's own file: as the caller's umask says


class NoTimelineOfThePerson(Base):
    """Security 4 and review 6: presence never reaches a timestamped log as words."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_waits_for_presence_are_logged_as_a_neutral_code(self):
        os.environ["STUDIO_LOCK_FAKE_LIVE"] = "cpu=10,avail=40,idle=5"         # the person is here
        code, out = self.cli("claim", "--owner", "a", "--job", "night", "--minutes", "5", "--pid", str(os.getpid()),
                             "--mem", "1", "--overnight", env={"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=40,idle=5"})
        self.assertEqual(code, 75, out)
        self.assertIn("you are at the computer", out)                         # the agent still sees the reason
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            text = f.read()
        for w in sl.PRESENCE_WORDS:
            self.assertNotIn(w, text)
        self.assertIn('"why": "presence"', text)

    def test_a_presence_note_inside_another_reason_is_dropped(self):
        why = ("not enough room in the shared memory: this job needs 9.0 GB (given); 2.0 GB of 40 GB is free (you are "
               "at the computer, so more is kept for you)")
        self.assertEqual(sl.neutral(why), why.split(" (you are")[0])
        self.assertEqual(sl.neutral("the computer is busy right now (processor at 80%; you are at the computer, so "
                                    "new jobs wait above 70%)"), "the computer is busy right now (processor at 80%)")


class DashboardKey(Base):
    """Security 5: the snapshot carries presence as a state only."""
    def test_the_snapshot_has_no_idle_time_or_reason(self):
        self.in_home()
        s = sl.snapshot(sl.load_config(os.path.join(self.home, "config.json")))
        self.assertEqual(set(s["presence"]), {"state"})


class OutputFile(Base):
    """Security 11: a job's output copy never grows on disk without bound."""
    @unittest.skipIf(os.name == "nt", "allocated blocks are read through st_blocks (POSIX)")
    def test_passed_on_output_gives_its_space_back(self):
        self.in_home()
        import io
        import threading
        job = ("import sys, time\nfor i in range(24):\n    sys.stdout.write('x' * (2 ** 20 - 1) + '\\n')\n"
               "    sys.stdout.flush()\n    time.sleep(0.05)\n")
        out_dir, most, stop = os.path.join(self.home, "out"), [0], threading.Event()

        def watch():
            while not stop.is_set():
                try:
                    for n in os.listdir(out_dir):
                        most[0] = max(most[0], os.stat(os.path.join(out_dir, n)).st_blocks * 512)
                except OSError:
                    pass
                time.sleep(0.02)
        th = threading.Thread(target=watch, daemon=True)
        th.start()
        sink = io.StringIO()
        with mock.patch.object(sl, "OUT_PUNCH_BYTES", 4 * 2 ** 20), mock.patch("sys.stdout", sink):
            code, m = sl.run_watched([sys.executable, "-c", job], v4=True)
        stop.set()
        th.join(5)
        self.assertEqual(code, 0)
        self.assertEqual(len(sink.getvalue()), 24 * 2 ** 20)            # every byte was passed on
        self.assertGreater(most[0], 0)
        # every 4 MB passed on is given back; a slow runner (macOS on CI) may lag a few chunks, never all 24 MB
        self.assertLess(most[0], 20 * 2 ** 20, "the output file kept all 24 MB on disk")


def full(*a, **k):
    import errno
    raise OSError(errno.ENOSPC, "No space left on device")


class FullDisk(Base):
    """Chaos F5: a full disk gets clear messages naming the disk, `run` fails open, no litter, no traceback."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def main(self, *args):
        import io
        mask = os.umask(0o022)
        os.umask(mask)
        self.addCleanup(os.umask, mask)                   # main() makes Studio Lock's own files private
        with mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            try:
                code = sl.main(list(args))
            except SystemExit as e:
                code = e.code
        return code, out.getvalue()

    def litter(self):
        return [x for x in os.listdir(self.home) if ".tmp." in x or ".new." in x]

    def test_the_lock_says_the_disk_is_full_at_once_and_leaves_nothing(self):
        t0 = time.time()
        with mock.patch.object(sl, "place", full):
            with self.assertRaises(sl.BoardError) as e:
                with sl.BoardLock():
                    pass
        self.assertLess(time.time() - t0, 5)
        self.assertEqual(e.exception.kind, "disk")
        self.assertIn("is full", str(e.exception))
        self.assertIn(self.home, str(e.exception))
        self.assertEqual(self.litter(), [])

    def test_a_failed_write_leaves_no_half_file(self):
        real = os.fdopen

        class Full:                                     # a temporary file whose write finds the disk full
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *e):
                self.f.close()

            def write(self, text):
                full()
        with mock.patch.object(sl.os, "fdopen", lambda fd, *a, **k: Full(real(fd, *a, **k))):
            with self.assertRaises(OSError):
                sl.write_json(os.path.join(self.home, "x.json"), {"a": 1})
        self.assertEqual(self.litter(), [])
        with mock.patch.object(sl, "write_json", full):
            with self.assertRaises(sl.BoardError) as e:
                sl.save_board({"version": 3, "holds": [], "queue": [], "down": {}})
        self.assertEqual(e.exception.kind, "disk")

    def test_run_fails_open_and_start_says_why(self):
        with mock.patch.object(sl, "try_book", lambda *a, **k: (_ for _ in ()).throw(
                sl.BoardError(sl.disk_full_text(), "disk"))):
            code, out = self.main("run", "--owner", "a", "--", sys.executable, "-c", "pass")
        self.assertEqual(code, 0, out)
        self.assertIn("ran unbooked because the disk holding", out)
        with mock.patch.object(sl, "save_ticket", full):
            code, out = self.main("start", "--owner", "a", "--", sys.executable, "-c", "pass")
        self.assertEqual(code, 75, out)
        self.assertIn("is full", out)
        self.assertIn("Nothing was queued", out)

    def test_old_temporary_files_are_swept(self):
        old, fresh, other = (os.path.join(self.home, n) for n in (
            "board.json.tmp.123.abcdef", "history.stats.json.tmp.9.a1b2c3", "notes.tmp"))
        for p in (old, fresh, other):
            open(p, "w").close()
        os.utime(old, (time.time() - 7200, time.time() - 7200))
        os.utime(other, (time.time() - 7200, time.time() - 7200))
        self.assertEqual(sl.sweep_tmp(), 1)
        self.assertEqual([os.path.exists(p) for p in (old, fresh, other)], [False, True, True])


class BoardRobust(Base):
    """Chaos F7, F8, F9, F11, F12 and the board lock nit."""
    def write(self, data, raw=None):
        with open(os.path.join(self.home, "board.json"), "wb") as f:
            f.write(raw if raw is not None else json.dumps(data).encode("utf-8"))

    def test_a_board_of_the_wrong_kinds_is_refused_never_read_as_empty(self):
        good = {"version": 3, "down": {}, "queue": [], "holds": [self.hold(1)]}
        for bad in (dict(good, holds=None), dict(good, holds=[dict(self.hold(1), cpu="x")]),
                    dict(good, holds=[{k: v for k, v in self.hold(1).items() if k != "id"}]),
                    dict(good, down={"phone": "broken"}), dict(good, queue=[1, 2]),
                    dict(good, holds=[dict(self.hold(1), resources="phone")])):
            self.write(bad)
            code, out = self.cli("run", "--owner", "a", "--", *self.py("print('RAN')"))
            self.assertEqual(code, 75, (bad, out))
            self.assertNotIn("RAN", out)
            self.assertIn("reset-board", out)                         # chaos F9: the way out is named
        self.write(None, b"\0\0\0")
        code, out = self.cli("status")
        self.assertIn("reset-board", out)
        self.write(good)
        self.assertEqual(self.cli("status")[0] in (0, 1), True)

    def test_a_lock_that_isnt_text_counts_as_stale(self):
        self.in_home()
        lock = os.path.join(self.home, "board.json.lock")
        with open(lock, "wb") as f:
            f.write(b"\xff\xfe\x00garbage")
        os.utime(lock, (time.time() - 30, time.time() - 30))
        t0 = time.time()
        with sl.BoardLock(wait=10):
            pass
        self.assertLess(time.time() - t0, 5)

    def test_a_save_after_the_lock_was_taken_over_is_refused(self):
        self.in_home()
        with self.assertRaises(sl.BoardError):
            with sl.BoardLock():
                with open(os.path.join(self.home, "board.json.lock"), "w") as f:
                    f.write("999999 someone-else")                    # broken by another after a long sleep
                sl.save_board({"version": 3, "holds": [], "queue": [], "down": {}})
        self.assertFalse(os.path.exists(os.path.join(self.home, "board.json")))

    def test_a_break_file_from_the_future_is_cleared(self):
        self.in_home()
        lock = sl.BoardLock()
        m = lock.path + ".break"
        open(m, "w").close()
        os.utime(m, (time.time() + 3600, time.time() + 3600))
        self.assertEqual(lock._mutex(wait=1), m)
        os.remove(m)

    def test_a_break_file_pending_delete_is_waited_for(self):
        self.in_home()
        lock, real, calls = sl.BoardLock(), os.open, []

        def flaky(p, *a, **k):
            if p.endswith(".break") and len(calls) < 3:
                calls.append(p)
                raise PermissionError(13, "pending delete")
            return real(p, *a, **k)
        with mock.patch.object(sl.os, "open", flaky):
            m = lock._mutex(wait=2)
        self.assertEqual(m, lock.path + ".break")
        self.assertEqual(len(calls), 3)
        os.remove(m)


class GoneWaiter(Base):
    """Chaos F10: a waiter that waited on purpose and is gone no longer holds others back."""
    def test_a_gone_waiter_stops_holding_the_line(self):
        dead = subprocess.Popen([sys.executable, "-c", "pass"])
        dead.wait()
        q = {"owner": "w", "job": "big", "type": "build", "resources": [], "cpu": 8, "mem_gb": 45, "gpu": False,
             "since": ago(40), "seen": ago(10), "waiting_on_purpose": True, "host": socket.gethostname(),
             "wait_pid": dead.pid, "wait_pid_start": 1}
        self.board(queue=[q])
        code, out = self.cli("claim", "--owner", "a", "--job", "x", "--minutes", "5", "--pid", str(os.getpid()),
                             "--mem", "8", "--cpu", "4")
        self.assertEqual(code, 0, out)
        self.board(queue=[dict(q, seen=sl.iso())])                     # it asked a moment ago: it keeps its turn
        code, out = self.cli("claim", "--owner", "a", "--job", "y", "--minutes", "5", "--pid", str(os.getpid()),
                             "--mem", "8", "--cpu", "4")
        self.assertEqual(code, 75, out)
        self.assertIn("waiting behind w", out)


class WrongShapes(Base):
    """Chaos F13 and security 12: wrong-shaped files never give a traceback; run still runs."""
    def test_a_wrong_shaped_config_is_named_and_run_fails_open(self):
        for bad in ([1, 2], {"resources": None}, {"machine": "big"}, {"resources": {"phone": "x"}}):
            with open(os.path.join(self.home, "config.json"), "w") as f:
                json.dump(bad, f)
            code, out = self.cli("status")
            self.assertNotIn("Traceback", out, bad)
            self.assertIn("config.json", out)
            code, out = self.cli("run", "--owner", "a", "--", *self.py("print('RAN')"))
            self.assertEqual(code, 0, (bad, out))
            self.assertIn("RAN", out)
            self.assertIn("ran unbooked", out)

    def test_a_ticket_without_a_state_reads_as_lost(self):
        os.makedirs(os.path.join(self.home, "tickets"), exist_ok=True)
        with open(os.path.join(self.home, "tickets", "t0000dead.json"), "w") as f:
            json.dump({"owner": "a", "job": "j"}, f)
        for args in (("ticket", "list"), ("ticket", "status", "t0000dead")):
            code, out = self.cli(*args)
            self.assertNotIn("Traceback", out, args)
        self.assertIn("lost", self.cli("ticket", "list")[1])

    def test_one_bad_history_row_never_breaks_the_report(self):
        with open(os.path.join(self.home, "history.jsonl"), "w") as f:
            f.write(json.dumps({"kind": "released", "time": sl.iso(), "owner": "a", "held_minutes": "lots",
                                "off_by_minutes": [1]}) + "\n")
            f.write(json.dumps({"kind": "claimed", "time": sl.iso(), "owner": "a", "waited_minutes": {}}) + "\n")
        code, out = self.cli("status")
        self.assertNotIn("Traceback", out)
        self.in_home()
        self.assertEqual(sl.week()["owners"]["a"]["jobs"], 1)


class DiskRules(Base):
    """Review 5: the disk floor is capped, a booking without a drive counts as sharing it, and one odd run doesn't
    set the learned need."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_floor_is_capped_on_big_drives(self):
        self.assertEqual(sl.disk_floor({}, {"total_gb": 4000.0}), 20.0)
        self.assertEqual(sl.disk_floor({}, {"total_gb": 200.0}), 10.0)
        self.assertEqual(sl.disk_floor({}, {"total_gb": 50.0}), 5.0)
        self.assertEqual(sl.disk_floor({"disk_floor_gb": 80}, {"total_gb": 4000.0}), 80.0)

    def test_a_booking_without_a_drive_shares_it(self):
        os.environ["STUDIO_LOCK_FAKE_DISK"] = "free=100,total=500"
        self.board(holds=[self.hold(1, id="v3hold")])                  # v3 or the kit: no disk_vol
        sm = sl.Sampler(["x"])
        sm.hold = "mine"
        sm.disk_sample()
        self.assertTrue(sm.disk_shared)

    def test_one_odd_run_doesnt_set_the_need(self):
        for gb in (1.0, 1.1, 0.9, 1.0, 1.2, 1.0, 0.95, 1.05, 1.0, 30.0):
            sl.log_event("released", owner="a", type="build", job="b", job_key="b", held_minutes=1, peak_mem_gb=1,
                         avg_cores=1, disk_gb=gb)
        need, basis = sl.learned_disk("a", "build", "b", None)
        self.assertLess(need, 10)
        self.assertIn("percentile", basis)


class LocalTimes(Base):
    """Review 8: observe-until dates are this computer's local time, and shown with the zone."""
    @unittest.skipUnless(hasattr(time, "tzset"), "the time zone is set through TZ (POSIX)")
    def test_a_date_without_a_zone_is_local_and_shown_with_it(self):
        old = os.environ.get("TZ")
        os.environ["TZ"] = "America/New_York"
        time.tzset()

        def back():
            if old is None:
                os.environ.pop("TZ", None)
            else:
                os.environ["TZ"] = old
            time.tzset()
        self.addCleanup(back)
        ahead = "%d-12-20T09:00" % (sl.now().year + 1)
        got = sl.parse_until(ahead)
        self.assertTrue(got.startswith(ahead + ":00-05:00"), got)
        self.assertIn("09:00", sl.local_text(got))
        self.assertIn("UTC-05:00", sl.local_text(got))
        self.assertIn("04:00", sl.local_text("%d-12-20T09:00:00Z" % (sl.now().year + 1)))   # 09:00 UTC, shown local


class DiskReportBounds(Base):
    """Review 9 and 10: model folders are walked with a deadline, a catalog can't point the walk outside home, links
    and junctions are never followed, and Windows never claims a model is unused."""
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)
        p = mock.patch.dict(os.environ, {"HOME": self.home, "USERPROFILE": self.home})
        p.start()
        self.addCleanup(p.stop)

    def test_catalog_model_folders_only_inside_home(self):
        inside = os.path.join(self.home, "models")
        sl.write_json(sl.private_file("catalog.json", os.path.join(self.home, "catalog.json")), {"tools": [
            {"name": "mine", "programs": ["mine"], "models": ["/", "C:\\", self.home, "~", inside, "~/models"]}]})
        t = {x["name"]: x for x in sl.tools()}
        self.assertEqual(t["mine"]["models"], [inside, "~/models"])

    def test_model_walks_stop_at_the_deadline_and_say_so(self):
        inside = os.path.join(self.home, "models")
        os.makedirs(os.path.join(inside, "a"))
        open(os.path.join(inside, "a", "m.gguf"), "w").close()
        sl.write_json(sl.private_file("catalog.json", os.path.join(self.home, "catalog.json")), {"tools": [
            {"name": "mine", "programs": ["mine"], "models": [inside]}]})
        import io
        with mock.patch.object(sl, "SCAN_SECONDS", 0.0), mock.patch.object(sl, "_cache_dirs", lambda: []), \
                mock.patch("sys.stdout", new_callable=io.StringIO) as out:
            sl.disk_report([os.path.join(self.home, "app")], as_json=True)
        notes = [x for x in json.loads(out.getvalue())["items"] if x["kind"] == "note" and x["path"] == inside]
        self.assertTrue(notes, out.getvalue())
        self.assertIn("stopped looking for models", notes[0]["note"])

    @unittest.skipIf(os.name == "nt", "symlinks need extra rights on Windows")
    def test_links_are_never_followed(self):
        outside = os.path.join(self.home, "outside")
        os.makedirs(outside)
        with open(os.path.join(outside, "big.bin"), "wb") as f:
            f.write(b"x" * 2 ** 20)
        root = os.path.join(self.home, "walk")
        os.makedirs(root)
        os.symlink(outside, os.path.join(root, "link"))
        self.assertEqual(list(sl._files(root, time.time() + 5)), [])
        self.assertEqual(sl._size(root, time.time() + 5), (0.0, True))

    def test_windows_says_downloaded_or_changed_not_unused(self):
        with mock.patch.object(sl, "IS_WIN", True):
            self.assertEqual(sl._age_words(40), "downloaded or changed 40 days ago")
        with mock.patch.object(sl, "IS_WIN", False):
            self.assertIn("not used for 40 days", sl._age_words(40))


class M4bNits(Jobs):
    """Review nits: encoders counted everywhere, observe-only urgent work written down once, graphics neighbors seen
    during the run, the fast path ignores commit-only pressure, and the service stops after a swap back to v3."""
    def test_the_encoder_is_shared_when_there_are_several(self):
        self.assertEqual(sl.one_at_a_time(["encoder", "phone"], {"encoders": 2}), {"phone"})
        self.assertEqual(sl.one_at_a_time(["encoder", "phone"], {"encoders": 1}), {"encoder", "phone"})
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        pr = sl.load_priorities()
        q = {"owner": "vip", "job": "enc", "resources": ["encoder"], "mem_gb": 1, "gpu": False, "since": sl.iso(),
             "seen": sl.iso()}
        me = {"owner": "b", "job": "enc2", "resources": ["encoder"], "mem_gb": 1, "gpu": False}
        b = {"holds": [], "queue": [q], "down": {}}
        m = dict(sl.machine({}, v4=True), encoders=2)
        self.assertIsNone(sl.urgent_refusal(b, me, m, pr))
        self.assertIsNotNone(sl.urgent_refusal(b, me, dict(m, encoders=1), pr))

    def test_observe_only_urgent_work_is_written_down_once(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}, "settings": {"observe": "on"}})
        pr = sl.load_priorities()
        h = self.hold(30, id="p1", owner="a", job="night", pausable=True, job_pid=1)
        me = {"owner": "vip", "job": "release", "resources": [], "mem_gb": 30, "gpu": False}
        for _ in range(3):
            sl.make_room({"holds": [h], "queue": []}, me, {"mem_gb": 30}, sl.machine({}, v4=True), pr, [h])
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as f:
            self.assertEqual(sum('"action": "pause"' in x for x in f), 1)

    def test_a_graphics_neighbor_that_ended_early_still_counts(self):
        self.board(holds=[self.hold(2, id="other", gpu=True)])
        sm = sl.Sampler(["x"])
        sm.hold, sm.gpu_job = "mine", True
        sm.disk_sample()
        self.assertTrue(sm.gpu_neighbor)
        self.assertEqual(sl.mark_timing({"gpu_neighbor": 1}, {})["timing"], "disturbed")

    def test_the_fast_path_never_pauses_for_the_commit_limit_alone(self):
        p, f, h = self.job()
        self.board(holds=[h])
        for why, paused in ((sl.COMMIT_WHY, False), ("only 1.0 GB of 64 GB free", True)):
            self.seed(level="critical", bucket=0, trees={h["id"]: [[time.time() - 30, -300, 0.0]]})
            with mock.patch.object(sl, "pressure_level", lambda ms, st, t, w=why: ("critical", w)):
                sl.guard_tick(force=True)
            self.assertEqual(bool(sl.paused_item(h["id"])), paused, why)

    def test_the_service_stops_when_the_file_becomes_studio_lock_3(self):
        import shutil as sh
        d = os.path.join(self.home, "copy")
        os.makedirs(d)
        script = os.path.join(d, "studio_lock.py")
        sh.copy(SCRIPT, script)
        p = subprocess.Popen([sys.executable, script, "service", "run", "--seconds", "60"], env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, cwd=self.cwd)
        self.addCleanup(lambda: p.poll() is None and p.kill())
        end = time.monotonic() + 60                      # until the service runs, however slow this computer is
        while time.monotonic() < end and (sl._read_json(os.path.join(self.home, "service.json")) or {}).get("pid") != p.pid:
            self.assertIsNone(p.poll())
            time.sleep(0.1)
        with open(script, "w") as f:
            f.write('import sys\nprint("v3")\nif __name__ == "__main__":\n    sys.exit(0)\n')
        out = p.communicate(timeout=40)[0].decode("utf-8", "replace")
        self.assertIn("the service stops", out)


if __name__ == "__main__":
    unittest.main()
