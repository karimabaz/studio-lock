"""Studio Lock 4, milestone 4a (the background service, the memory guard, urgent work, right-sized jobs, presence,
observe-only and the audit log, break the glass). Run: python -m unittest discover tests. Each test uses a throwaway
folder and pins the machine's size and load. No test installs a real service."""
import io
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


class Service(Base):
    def test_the_plan_for_each_system(self):
        self.in_home()
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "linux"):
            p = sl.service_plan("/h/service-env.json")
        self.assertIn("KillMode=process", p["text"])                  # stopping it never stops a job
        self.assertIn('"service" "run" "--env-file" "/h/service-env.json"', p["text"])
        self.assertIn(["systemctl", "--user", "enable", "--now", "studio-lock.service"], p["install"])
        if hasattr(os, "getuid"):
            with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "darwin"):
                p = sl.service_plan("/h/e.json")
            self.assertIn("<key>AbandonProcessGroup</key><true/>", p["text"])
            self.assertIn("bootstrap", p["install"][1])
        with mock.patch.object(sl, "IS_WIN", True):
            p = sl.service_plan("C:\\h\\e.json")
        self.assertIn("<LogonTrigger>", p["text"])
        self.assertIn("<LogonType>InteractiveToken</LogonType>", p["text"])      # no admin, no stored password
        self.assertIn("<ExecutionTimeLimit>PT0S</ExecutionTimeLimit>", p["text"])

    def test_an_agent_may_install_it_and_a_dry_run_writes_nothing(self):
        cfgdir = os.path.join(self.home, "xdg")
        code, out = self.cli("service", "install", "--dry-run", env={"XDG_CONFIG_HOME": cfgdir,
                                                                    "STUDIO_LOCK_FAKE_SERVICE_MANAGER": "systemd"})
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(cfgdir))                       # a dry run writes nothing
        self.in_home()
        import argparse
        ran = []
        a = argparse.Namespace(action="install", dry_run=False, env_file=None, seconds=None)
        with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": cfgdir, "CLAUDECODE": "1",
                                          "STUDIO_LOCK_FAKE_SERVICE_MANAGER": "systemd"}), \
                mock.patch.object(sl, "service_run_commands", lambda cmds: ran.extend(cmds) or []), \
                mock.patch.object(sl, "setup_path_risk", lambda *x, **k: None), \
                mock.patch.object(sl, "_path_risk", lambda p: None), \
                mock.patch.object(sl, "service_unavailable", lambda: None), \
                mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "linux"), \
                mock.patch("sys.stdout", io.StringIO()):
            self.assertEqual(sl.service_command(a), 0)                 # from an agent, under setup's path checks
            self.assertTrue(os.path.exists(os.path.join(cfgdir, "systemd", "user", "studio-lock.service")))
            a.action = "uninstall"
            self.assertEqual(sl.service_command(a), 0)
        self.assertIn(["systemctl", "--user", "enable", "--now", "studio-lock.service"], ran)
        self.assertFalse(os.path.exists(os.path.join(cfgdir, "systemd", "user", "studio-lock.service")))

    def test_the_service_decides_the_turns_of_waiting_tickets(self):
        svc = subprocess.Popen([sys.executable, SCRIPT, "service", "run", "--seconds", "60"], env=self.env,
                               cwd=self.cwd, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL)
        self.addCleanup(svc.wait)
        self.addCleanup(svc.kill)
        for _ in range(100):
            if os.path.exists(os.path.join(self.home, "service.json")):
                break
            time.sleep(0.1)
        code, out = self.cli("service", "run", "--seconds", "1")
        self.assertIn("already runs", out)                             # one service at a time
        self.board(holds=[self.hold(40)])                              # no room: the job waits
        code, out = self.cli("start", "--owner", "a", "--mem", "10", "--", *self.py("print('ran')"))
        tid = self.ticket_id(out)
        for _ in range(200):
            if self.ticket(tid).get("service"):
                break
            time.sleep(0.1)
        self.assertTrue(self.ticket(tid).get("service"))               # its runner waits for the service's word
        self.board()                                                   # room again
        for _ in range(3):
            code, out = self.cli("ticket", "status", tid, "--wait", "40")
            if code != 75:
                break
        self.assertEqual(code, 0, out)
        self.assertIn("ran", out)


# (Windows refuses the replace while the test reads the file: the counter tries again, or it ends and looks paused)
COUNTER = ("import os, sys, time\nn = refused = 0\nwhile True:\n    n += 1\n    open(sys.argv[1] + '.tmp', 'w').write(str(n))\n"
           "    try:\n        os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n        refused = 0\n"
           "    except PermissionError:\n        refused += 1\n        if refused > 50: raise\n    time.sleep(0.1)\n")


class CounterItself(unittest.TestCase):
    def count(self, refusals, ends=KeyboardInterrupt):
        """What the counter wrote when its first replaces are refused; it ends at its 60th pause."""
        real, left, naps = os.replace, [refusals], []

        def replace(a, b):
            if left[0]:
                left[0] -= 1
                raise PermissionError(13, "Access is denied")
            real(a, b)

        def nap(s):
            naps.append(s)
            if len(naps) == 60:
                raise KeyboardInterrupt
        with tempfile.TemporaryDirectory() as d:
            f = os.path.join(d, "count")
            with mock.patch.object(os, "replace", replace), mock.patch.object(time, "sleep", nap), \
                    mock.patch.object(sys, "argv", ["-c", f]), self.assertRaises(ends):
                exec(COUNTER, {})
            if os.path.exists(f):
                with open(f) as x:
                    return x.read()

    def test_it_counts_on_after_a_refused_replace(self):
        self.assertEqual(self.count(3), "60")

    def test_it_ends_when_every_replace_is_refused(self):
        self.assertIsNone(self.count(1000, PermissionError))


class Jobs(Base):
    """Helpers: running jobs that count, a pretend memory reading, the guard's saved state."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def live(self, text):
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": text})
        p.start()
        self.addCleanup(p.stop)

    def job(self, **more):
        """A running job (a child that counts), booked as a run by a gated owner."""
        f = os.path.join(self.home, "count-%d" % len(os.listdir(self.home)))
        token = sl.job_token()                            # the marker every job Studio Lock starts carries
        p = subprocess.Popen([sys.executable, "-c", COUNTER, f], env=dict(os.environ, STUDIO_LOCK_JOB=token))
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        for _ in range(100):
            if os.path.exists(f):
                break
            time.sleep(0.05)
        return p, f, self.hold(10, **dict({"id": "h%d" % p.pid, "owner": "a", "job": "tests", "via": "run",
                                           "job_pid": p.pid, "job_pid_start": sl.pid_start(p.pid),
                                           "job_token": token}, **more))

    def moving(self, f):
        def read():
            for _ in range(50):                         # Windows: the counter may be replacing the file right now
                try:
                    with open(f) as x:
                        return x.read()
                except PermissionError:
                    time.sleep(0.02)
            with open(f) as x:
                return x.read()
        a = read()
        time.sleep(0.6)
        return read() != a

    def seed(self, **st):
        """The guard's saved state; every booked job counts as growing (+2 GB a minute) unless trees are given."""
        try:
            ids = [h["id"] for h in self.read_board()["holds"]]
        except OSError:
            ids = []
        st.setdefault("trees", {i: [[time.time() - 30, 1, -1.0]] for i in ids})
        sl.write_json(os.path.join(self.home, "guard.json"), dict({"t": time.time() - 2}, **st))


class Guard(Jobs):
    def test_levels(self):
        st = {}
        self.assertEqual(sl.pressure_level({"total_gb": 32, "avail_gb": 20}, st, 0)[0], "normal")
        self.assertEqual(sl.pressure_level({"total_gb": 32, "avail_gb": 2.5}, st, 1)[0], "tight")
        self.assertEqual(sl.pressure_level({"total_gb": 32, "avail_gb": 1.0}, st, 2)[0], "critical")
        self.assertEqual(sl.pressure_level({"pressure": "critical"}, st, 3)[0], "critical")
        st = {}
        sl.pressure_level({"swap_gb": 1.0}, st, 0)
        lvl, why = sl.pressure_level({"swap_gb": 2.5, "pressure": "normal"}, st, 30)   # swap death, level "normal"
        self.assertEqual(lvl, "critical")
        self.assertIn("swap grew 1.5 GB", why)

    def test_holds_new_starts_and_names_the_growing_job(self):
        self.live("cpu=10,avail=2,total=64")
        self.board()
        code, out = self.cli("claim", "--owner", "b", "--job", "x", "--minutes", "5", "--pid", str(os.getpid()),
                             "--mem", "1", "--cpu", "1", env={"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=2,total=64"})
        self.assertEqual(code, 75, out)
        self.assertIn("the memory guard holds new starts: memory is critical (only 2.0 GB of 64 GB free)", out)
        code, out = self.cli("status")
        self.assertIn("MEMORY CRITICAL", out)
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as f:
            self.assertIn("new jobs wait, running ones go on", f.read())

    def test_pauses_on_sustained_critical_memory_and_resumes_by_itself(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=14.5)          # about 15 s of critical memory already
        sl.guard_tick(force=True)
        x = sl.paused_item(h["id"])
        self.assertTrue(x, "nothing was paused")
        self.assertIn("critically short of memory", x["why"])
        self.assertFalse(self.moving(f))                  # paused: it does nothing
        self.assertTrue(sl.pid_alive(p.pid))              # and is never stopped
        self.assertEqual(self.read_board()["holds"][0]["paused"], "memory")
        self.live("cpu=10,avail=40,total=64")
        sl.guard_tick(force=True)
        self.assertTrue(sl.paused_item(h["id"]))          # not at the first normal reading
        self.seed(level="normal", normal_since=time.time() - 40)
        sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))
        self.assertTrue(self.moving(f))                   # running again
        self.assertNotIn("paused", self.read_board()["holds"][0])
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as a:
            text = a.read()
        self.assertIn('"action": "pause"', text)
        self.assertIn('"action": "resume"', text)

    def test_after_a_restart_what_no_longer_needs_pausing_resumes(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        sl.guard_tick(force=True)
        self.assertFalse(self.moving(f))
        self.live("cpu=10,avail=40,total=64")
        os.remove(os.path.join(self.home, "guard.json"))  # the service crashed and lost its state
        sl.guard_tick(force=True, startup=True)
        self.assertTrue(self.moving(f))

    def test_off_and_observe_never_pause(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        for settings in ({"guard": "off"}, {"observe": "on"}):
            with mock.patch.object(sl, "parent_agent", lambda: None):
                sl.save_priorities({"settings": settings})
            self.seed(level="critical", bucket=20)
            sl.guard_tick(force=True)
            self.assertIsNone(sl.paused_item(h["id"]), settings)
            self.assertTrue(self.moving(f))
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as a:
            self.assertIn('"done": false, "what": "pause a\'s', a.read())    # observe: what it would have done

    def test_ask_first_waits_for_the_person(self):
        p, f, h = self.job()
        self.board(holds=[h])
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"guard": "ask"}})
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        sl.guard_tick(force=True)
        self.assertTrue(sl.paused_item(h["id"])["ask"])
        self.live("cpu=10,avail=40,total=64")
        self.seed(level="normal", normal_since=time.time() - 300)
        sl.guard_tick(force=True)
        self.assertTrue(sl.paused_item(h["id"]))          # still waiting for the person
        code, out = self.cli("guard", "resume", h["id"])
        self.assertEqual(code, 1, out)                    # an agent (no terminal) can't answer for the person
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            self.assertEqual(sl.guard_command(mock.Mock(action="resume", id=h["id"])), 0)
        self.assertTrue(self.moving(f))

    def test_the_lowest_priority_fastest_growing_job_goes_first_and_graphics_last(self):
        p1, f1, h1 = self.job(gpu=True, level="low")
        p2, f2, h2 = self.job()
        self.board(holds=[h1, h2])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        sl.guard_tick(force=True)
        self.assertTrue(sl.paused_item(h2["id"]))         # the graphics job is paused last
        self.assertIsNone(sl.paused_item(h1["id"]))

    def test_never_a_daemon_or_an_agent_in_the_tree(self):
        t = {100: [1, None, 0.1, "bash"], 101: [100, None, 1.0, "java GradleDaemon"], 102: [101, None, 0.1, "x"],
             103: [100, None, 0.1, "node /usr/lib/@anthropic-ai/claude-code/cli.js"], 104: [100, None, 0.1, "cc"]}
        with mock.patch.object(sl, "pid_start", lambda p: 1), \
                mock.patch.object(sl, "marked", lambda pids, token: set(pids)):   # every process carries the marker
            self.assertEqual(sorted(sl.job_pids({"job_pid": 100, "job_token": "0123456789abcdef"}, t)), [100, 104])


class Urgent(Jobs):
    def setUp(self):
        super().setUp()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        self.live("cpu=10,avail=40,total=64")
        self.cfg = sl.load_config(os.path.join(self.home, "config.json"))

    def test_lower_priority_starts_wait_while_urgent_work_waits(self):
        vip = {"owner": "vip", "job": "release", "type": "build", "resources": [], "cpu": 0, "mem_gb": 20,
               "gpu": False, "since": ago(1), "seen": sl.iso(), "expected_minutes": 20}
        self.board(holds=[self.hold(10)], queue=[vip])   # 23.6 GB measured room (Dec 17)
        c = {"cpu": 2, "mem_gb": 6, "gpu": False, "source": "given"}
        ok, why = sl.try_book(self.cfg, "b", "tests", 5, os.getpid(), "test", [], c, "claim")
        self.assertFalse(ok)
        self.assertIn("vip", why)                         # the planner (Auto) or the hold says so
        me = {"owner": "b", "job": "tests", "mem_gb": 6, "gpu": False, "resources": []}
        b = sl.load_board()                              # the room is measured (never slower, Dec 17)
        m = sl.live_memory_m(sl.machine(self.cfg, v4=True), sl.live_v4(), b, me)
        why = sl.urgent_refusal(b, me, m, sl.load_priorities())
        self.assertIn("holding new starts for vip's 'release' (Urgent, set by the person)", why)
        ok, why = sl.try_book(self.cfg, "b", "lint", 5, os.getpid(), "test", [], dict(c, mem_gb=2), "claim")
        self.assertTrue(ok, why)                          # it fits beside the urgent job's room

    def test_pausable_jobs_make_room_and_resume_when_it_ends(self):
        p, f, h = self.job(pausable=True, mem_gb=30)
        p2, f2, h2 = self.job(mem_gb=10, cost_source="given")   # not pausable: never paused for this. Its peak
        # isn't a measured one: had it one still to come, pausing the other (which uses next to nothing) would give
        # back too little for 30 GB, and nothing is paused for room that pausing doesn't really make
        self.board(holds=[h, h2])
        c = {"cpu": 2, "mem_gb": 30, "gpu": False, "source": "given"}
        with mock.patch.object(sl, "swap_ok", lambda: True):
            ok, got = sl.try_book(self.cfg, "vip", "release", 20, os.getpid(), "build", [], c, "claim")
        self.assertTrue(ok, got)
        self.assertEqual(sl.paused_item(h["id"])["kind"], "priority")
        self.assertIsNone(sl.paused_item(h2["id"]))
        self.assertFalse(self.moving(f))
        self.assertTrue(self.moving(f2))
        sl.release("vip", got["id"], quiet=True)
        sl.guard_tick(force=True)
        self.assertIsNone(sl.paused_item(h["id"]))
        self.assertTrue(self.moving(f))


class Width(Base):
    def test_each_job_gets_its_share_never_over_the_callers_own(self):
        code, out = self.cli("run", "--owner", "a", "--", *self.py(
            "import os; print('SEEN', os.environ.get('CARGO_BUILD_JOBS'), os.environ.get('OMP_NUM_THREADS'))"),
            env={"OMP_NUM_THREADS": "3", "PATH": ""})
        self.assertEqual(code, 0, out)
        self.assertIn("Width: sized to 16 of 16 cores (1 job running)", out)   # 16 cores, none kept (Dec 17)
        self.assertIn("left as you set them: OMP_NUM_THREADS", out)
        self.assertIn("SEEN 16 3", out)
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as f:
            self.assertIn('"action": "width"', f.read())

    def test_width_off_and_observe(self):
        self.in_home()
        for settings, want in (({"width": "off"}, "SEEN None"), ({"observe": "on"}, "SEEN None")):
            with mock.patch.object(sl, "parent_agent", lambda: None):
                sl.save_priorities({"settings": settings})
            code, out = self.cli("run", "--owner", "a", "--", *self.py(
                "import os; print('SEEN', os.environ.get('CARGO_BUILD_JOBS'))"))
            self.assertIn(want, out)
            self.assertEqual("would size it to" in out, settings == {"observe": "on"}, out)

    @unittest.skipIf(os.name == "nt", "a fifo jobserver is for Linux and macOS")
    def test_one_make_jobserver_for_the_computer_refilled_when_idle(self):
        if any(ch.isspace() for ch in self.home):
            self.skipTest("MAKEFLAGS is split at spaces, so a home with spaces has no shared jobserver")
        self.in_home()
        bin_ = os.path.join(self.home, "bin")
        os.makedirs(bin_)
        fake = os.path.join(bin_, "make")
        for version, ok in (("4.3", False), ("4.4.1", True)):
            with open(fake, "w") as f:
                f.write("#!/bin/sh\necho 'GNU Make %s'\n" % version)
            os.chmod(fake, 0o755)
            os.utime(fake, (time.time(), time.time() + (1 if ok else 0)))
            with mock.patch.dict(os.environ, {"PATH": bin_}):
                self.assertEqual(sl.make_ok(), ok, version)
        with mock.patch.object(sl, "make_ok", lambda: True):
            a = sl.jobserver_lease(5)
            self.assertEqual(a["tokens"], 4)
            self.assertIn("--jobserver-auth=fifo:" + os.path.join(self.home, "jobserver.fifo"), a["flags"])
            r = os.open(os.path.join(self.home, "jobserver.fifo"), os.O_RDONLY | os.O_NONBLOCK)
            self.assertEqual(os.read(r, 1), b"+")       # a client takes one and dies holding it
            os.close(r)
            sl.release_lease({"lease": a})
            b = sl.jobserver_lease(5)                    # no job held it: full again
            r = os.open(os.path.join(self.home, "jobserver.fifo"), os.O_RDONLY | os.O_NONBLOCK)
            self.assertEqual(len(os.read(r, 100)), 4)
            os.close(r)
            sl.release_lease({"lease": b})


class Presence(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def signals(self, idle=None, screen=(), av=()):
        for name, value in (("_idle_seconds", idle), ("_screen_busy", list(screen)), ("_av_in_use", list(av))):
            p = mock.patch.object(sl, name, lambda value=value: value)
            p.start()
            self.addCleanup(p.stop)

    def fresh(self):
        p = os.path.join(self.home, "presence.json")
        if os.path.exists(p):                                         # the last look is old: look again
            with open(p) as f:
                d = json.load(f)
            sl.write_json(p, dict(d, t=0))
        return sl.presence({"holds": []})

    def test_signals(self):
        self.signals(idle=12)
        self.assertEqual(self.fresh()["state"], "active")
        self.signals(idle=900)
        self.assertEqual(self.fresh()["state"], "away")
        self.signals(idle=900, av=["the camera is in use"])          # a video call with hands off the keyboard
        p = self.fresh()
        self.assertEqual(p["state"], "active")
        self.assertIn("camera", p["why"])
        self.assertFalse(os.path.exists(os.path.join(self.home + "-private", "audit.jsonl")))   # never a timeline of the person
        self.signals(idle=None)
        self.assertEqual(self.fresh()["state"], "unknown")
        with open(os.path.join(self.home, "presence.json")) as f:
            self.assertEqual(sorted(json.load(f)), ["host", "state", "t", "why"])   # nothing else is kept

    def test_off(self):
        self.signals(idle=1)
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"presence": "off"}})
        self.assertEqual(self.fresh()["state"], "unknown")

    def test_while_you_are_here_jobs_still_start_and_none_is_touched(self):
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        away, here = sl.machine(cfg, v4=True), sl.machine(cfg, v4=True, present=True)
        self.assertEqual(here["budget_memory_gb"], away["budget_memory_gb"])   # never slower (Dec 17): the same
        self.assertEqual((here["busy_cpu"], away["busy_cpu"]), (95, None))     # floor; only a saturated processor
        self.board()
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=60,gpu=0"})
        p.start()
        self.addCleanup(p.stop)
        c = {"cpu": 2, "mem_gb": 44, "gpu": False, "source": "given"}
        self.signals(idle=5)
        self.fresh()
        ok, why = sl.try_book(cfg, "a", "big", 5, os.getpid(), "build", [], c, "claim")
        self.assertTrue(ok, why)                                      # 60 - 44 = 16 GB stays: above the floor
        self.assertNotIn("kept for you", str(why))
        self.signals(idle=5)                                          # back at the computer: the job keeps running
        self.fresh()
        self.assertEqual(len(self.read_board()["holds"]), 1)
        self.assertNotIn("paused", self.read_board()["holds"][0])


class Observe(Base):
    def test_cleanup_only_writes_down_what_it_would_stop(self):
        self.in_home()
        token = sl.job_token()
        child = subprocess.Popen(self.py("import time; time.sleep(60)"), env=dict(os.environ, STUDIO_LOCK_JOB=token))
        self.addCleanup(child.wait)
        self.addCleanup(child.kill)
        time.sleep(0.3)
        t = sl.proc_table()
        item = {"token": token, "pid": child.pid, "start": sl.pid_start(child.pid), "sig": sl._sig(t[child.pid][3]),
                "program": "python", "owner": "a", "job": "tests", "noted": ago(40), "idle_since": ago(40),
                "checked": ago(1), "kids": [child.pid], "cpu": sl.tree_cpu(t, {child.pid}),
                "host": socket.gethostname()}
        sl.write_json(os.path.join(self.home, "leftovers.json"), {"items": [item]})
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"observe": "on"}})        # the person's signed setting
        cfg = {}
        sl.check_leftovers(cfg, force=True)
        self.assertTrue(sl.pid_alive(child.pid))                      # observe-only: never stopped
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([(r["action"], r["done"]) for r in rows], [("cleanup", False)])
        self.assertNotIn("sleep(60)", json.dumps(rows))               # never a command line
        code, out = self.cli("status")
        self.assertIn("observe-only", out)

    def test_every_setting_change_is_written_down(self):
        self.in_home()
        sl.set_mode("using", by="test")
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            sl.setting_command("observe", "on")
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as f:
            text = f.read()
        self.assertIn("mode becomes using", text)
        self.assertIn("observe becomes on", text)
        self.assertEqual(sl.setting("observe"), "on")
        with mock.patch.object(sl, "AUDIT_ROTATE_BYTES", 10):
            sl.audit("test", "rotate token=abcdefgh123")
        self.assertTrue(os.path.exists(os.path.join(self.home + "-private", "audit.jsonl.1")))   # rotated by size
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as f:
            self.assertIn("token=***", f.read())                           # redacted


class BreakGlass(Jobs):
    def test_only_the_person_breaks_it(self):
        code, out = self.cli("break-glass")
        self.assertEqual(code, 1, out)
        self.assertIn("the glass is intact", out)
        self.assertFalse(os.path.exists(os.path.join(self.home + "-private", "lockdown.json")))

    def test_stops_what_studio_lock_started_and_locks_down_until_restore(self):
        p, f, h = self.job()
        other = subprocess.Popen(self.py("import time; time.sleep(60)"))     # started some other way (claimed)
        self.addCleanup(other.wait)
        self.addCleanup(other.kill)
        claimed = self.hold(5, id="c1", owner="b", job="manual", via="claim", pid=other.pid)
        q = {"owner": "c", "job": "waiting", "since": sl.iso(), "seen": sl.iso(), "mem_gb": 1, "resources": []}
        self.board(holds=[h, claimed], queue=[q])
        sl.save_ticket({"id": "t0000abd1", "state": "waiting", "owner": "c", "job": "waiting",
                        "runner_pid": other.pid, "runner_start": sl.pid_start(other.pid),
                        "host": socket.gethostname(), "created": sl.iso()})
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            self.assertEqual(sl.break_glass(), 0)
        p.wait(10)                                        # the job Studio Lock started is stopped
        self.assertTrue(sl.pid_alive(other.pid))          # what it didn't start is left alone
        b = self.read_board()
        self.assertEqual([x["id"] for x in b["holds"]], ["c1"])
        self.assertEqual(b["queue"], [])
        self.assertEqual(self.ticket("t0000abd1")["state"], "stopped")
        self.assertEqual(sl.mode_now()["mode"], "paused")  # what v3 and the kit honor
        code, out = self.cli("claim", "--owner", "x", "--job", "y", "--minutes", "1", "--pid", str(os.getpid()),
                             "--mem", "1", env={"STUDIO_LOCK_V4_OWNERS": "none"})   # v3's rules
        self.assertEqual(code, 75, out)
        self.assertIn("broke the glass", out)
        code, out = self.cli("start", "--owner", "x", "--", *self.py("pass"))
        self.assertEqual(code, 75, out)
        self.assertIn("Nothing was queued", out)
        self.assertIn("LOCKED DOWN", self.cli("status")[1])
        self.assertEqual(self.cli("mode", "normal")[0], 1)     # only restore ends it
        with open(os.path.join(self.home + "-private", "audit.jsonl")) as a:
            self.assertIn("broke the glass: stopped 1 job", a.read())
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)):
            self.assertEqual(sl.restore(), 0)
        self.assertEqual(sl.mode_now()["mode"], "normal")
        code, out = self.cli("claim", "--owner", "x", "--job", "y", "--minutes", "1", "--pid", str(os.getpid()),
                             "--mem", "1")
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
