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


if __name__ == "__main__":
    unittest.main()
