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


def audit_rows(home):
    try:
        with open(os.path.join(home, "audit.jsonl"), encoding="utf-8") as f:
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

    def test_the_config_can_set_it_too_but_the_persons_off_wins(self):
        later = sl.iso(sl.now() + datetime.timedelta(hours=5))
        self.assertTrue(sl.observing({"observe_until": later}))
        self.settings(observe="off")
        self.assertFalse(sl.observing({"observe_until": later}))
        self.settings(observe="on")
        self.assertTrue(sl.observing({"observe_until": sl.iso(sl.now() - datetime.timedelta(hours=1))}))

    def test_the_command_is_the_persons(self):
        with mock.patch.object(sl, "person_confirms", lambda what: (True, None)):
            self.assertEqual(sl.setting_command("observe", "until", sl.parse_until("2h")), 0)
        self.assertTrue(sl.observing({}))
        self.assertIn("observe becomes until", json.dumps(audit_rows(self.home)))
        code, out = self.cli("observe", "until")
        self.assertEqual(code, 2, out)                                # until needs a time
        code, out = self.cli("observe", "until", "3d")
        self.assertEqual(code, 1, out)                                # not at the person's own terminal: refused


if __name__ == "__main__":
    unittest.main()
