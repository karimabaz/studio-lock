"""Studio Lock 4, milestone 4a (the background service, the memory guard, urgent work, right-sized jobs, presence,
observe-only and the audit log, break the glass). Run: python -m unittest discover tests. Each test uses a throwaway
folder and pins the machine's size and load. No test installs a real service."""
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
from test_v4_m3 import Base, SCRIPT, ago, sl  # noqa: E402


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

    def test_only_the_person_installs_it(self):
        cfgdir = os.path.join(self.home, "xdg")
        code, out = self.cli("service", "install", env={"XDG_CONFIG_HOME": cfgdir})
        self.assertEqual(code, 1, out)
        self.assertIn("Only the person at this computer installs or removes the service", out)
        self.assertFalse(os.path.exists(cfgdir))
        code, out = self.cli("service", "install", "--dry-run", env={"XDG_CONFIG_HOME": cfgdir})
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(cfgdir))                       # a dry run writes nothing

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


COUNTER = ("import os, sys, time\nn = 0\nwhile True:\n    n += 1\n    open(sys.argv[1] + '.tmp', 'w').write(str(n))\n"
           "    os.replace(sys.argv[1] + '.tmp', sys.argv[1])\n    time.sleep(0.1)\n")


class Guard(Base):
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
        p = subprocess.Popen([sys.executable, "-c", COUNTER, f])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        for _ in range(100):
            if os.path.exists(f):
                break
            time.sleep(0.05)
        return p, f, self.hold(10, **dict({"id": "h%d" % p.pid, "owner": "a", "job": "tests", "via": "run",
                                           "job_pid": p.pid, "job_pid_start": sl.pid_start(p.pid)}, **more))

    def moving(self, f):
        with open(f) as x:
            a = x.read()
        time.sleep(0.6)
        with open(f) as x:
            return x.read() != a

    def seed(self, **st):
        sl.write_json(os.path.join(self.home, "guard.json"), dict({"t": time.time() - 2}, **st))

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
        with open(os.path.join(self.home, "audit.jsonl")) as f:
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
        with open(os.path.join(self.home, "audit.jsonl")) as a:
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
        with open(os.path.join(self.home, "audit.jsonl")) as a:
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
        with mock.patch.object(sl, "person_confirms", lambda what: (True, None)):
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
        self.assertEqual(sorted(sl.job_pids({"job_pid": 100}, t)), [100, 104])


if __name__ == "__main__":
    unittest.main()
