"""The dashboard is always on by default (Dec 19, 2026): the page stays while Studio Lock runs, an open tab carries on
after its page process starts again (a fresh session, its code id), and the person may choose "Close the dashboard
when I'm not using it" (30 minutes, 2 hours or 8 hours) with their one-click proof. Every check on keys, host,
origin and sessions stays. Run: python -m unittest discover tests."""
import json
import math
import os
import re
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m5_dashboard import free_port  # noqa: E402
from test_v4_reorder_click import Click, Box, TOKEN, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


class AlwaysOn(Click):
    def setUp(self):
        super().setUp()
        os.environ.pop("STUDIO_LOCK_DASH_IDLE", None)
        sl._DASH_CLOSE.clear()
        self.addCleanup(sl._DASH_CLOSE.clear)

    def choose(self, minutes):
        sl.write_json(sl.private_file("dashboard-settings.json", sl.path("dashboard-settings.json")),
                      dict(sl.DASH_DEFAULT, close_after=minutes))
        sl._DASH_CLOSE.clear()

    def test_the_page_stays_by_default_and_closes_only_by_the_persons_choice(self):
        self.assertEqual(sl.dashboard_settings()["close_after"], 0)
        self.assertEqual(sl.dash_idle_seconds(), math.inf)
        page = sl.DashPage(sl.config_path(), free_port(), TOKEN, "page", record=False)
        page.last = time.time() - 30 * 86400                # a month without a visit
        self.assertFalse(page.idle())
        self.assertIn("stays open while Studio Lock runs", sl.dash_close_text())
        for minutes in (30, 120, 480):
            self.choose(minutes)
            self.assertEqual(sl.dash_idle_seconds(), minutes * 60)
            self.assertTrue(page.idle())
        self.assertIn("8 hours", sl.dash_close_text())
        page.last = time.time()
        self.assertFalse(page.idle())

    def test_only_the_known_choices_are_kept(self):
        for bad in (45, True, "30", -1, None):
            self.assertIsNone(sl.dashboard_settings_check(dict(sl.DASH_DEFAULT, close_after=bad)), bad)
        self.assertEqual(sl.dashboard_settings_check(dict(sl.DASH_DEFAULT, close_after=120))["close_after"], 120)
        old = {k: v for k, v in sl.DASH_DEFAULT.items() if k != "close_after"}    # saved before Dec 19
        self.assertEqual(sl.dashboard_settings_check(old)["close_after"], 0)

    def test_changing_it_needs_the_persons_yes(self):
        mine = self.session()
        body = dict(sl.DASH_DEFAULT, close_after=30)
        self.assertEqual(self.call("/api/settings", body, mine)[0], 403)      # an agent's page key alone: no
        self.assertEqual(sl.dashboard_settings()["close_after"], 0)
        self.box(say=True)
        self.assertEqual(self.ask(mine)[0], 200)
        code, got = self.call("/api/settings", body, mine)
        self.assertEqual((code, got["close_after"]), (200, 30))
        self.assertEqual(sl.dashboard_settings()["close_after"], 30)

    def test_an_open_tab_gets_a_fresh_session_after_its_page_process_started_again(self):
        stale = "s" * 32                                   # a session from before the restart: unknown here
        self.assertIs(self.call("/api/status", session=stale)[1]["dashboard"]["session"], False)
        code, got = self.call("/api/session", session=stale)
        self.assertEqual(code, 200)
        fresh = got["session"]
        self.assertIs(self.call("/api/status", session=fresh)[1]["dashboard"]["session"], True)
        self.assertFalse(self.may(fresh))                  # a new session never carries a grant
        self.assertEqual(self.call("/api/session", session=fresh)[0], 200)
        self.assertEqual(self.http("/api/session", token="wrong")[0], 403)

    def test_a_reorder_console_page_never_hands_out_a_second_session(self):
        port = free_port()
        page = sl.DashPage(sl.config_path(), port, TOKEN, "reorder", record=False).open()
        self.addCleanup(page.close)
        self.assertEqual(self.call("/api/session", port=port)[0], 409)
        self.assertFalse(page.sessions.stopped)

    def test_the_page_knows_its_own_code(self):
        page = self.page()
        self.assertIn('BUILD = "%s"' % sl.dash_build(), page)
        self.assertEqual(self.call("/api/status")[1]["dashboard"]["build"], sl.dash_build())
        self.assertIn("location.reload()", sl.DASHBOARD_HTML)
        self.assertNotIn("Closed: open Studio Lock again", sl.DASHBOARD_HTML)
        self.assertIn("Close the dashboard when I'm not using it", sl.DASHBOARD_HTML)


class ServiceResume(Click):
    def setUp(self):
        super().setUp()
        os.environ.pop("STUDIO_LOCK_DASH_IDLE", None)
        sl._DASH_CLOSE.clear()
        self.addCleanup(sl._DASH_CLOSE.clear)

    def record(self, port, key):
        sl.write_json(sl.path(sl.DASH_PAGE), {"pid": 999999, "start": 1, "host": sl.socket.gethostname(),
                                              "port": port, "key": key, "by": "page", "v": sl.__version__})

    def test_the_service_reopens_the_page_a_tab_was_left_on(self):
        port, key = free_port(), "q" * 32
        self.record(port, key)
        sp = sl.ServicePage()
        self.addCleanup(sp.close)
        sp.resume("1")
        self.assertIsNotNone(sp.page)
        self.assertEqual((sp.page.port, sp.page.token), (port, key))
        self.assertEqual(self.call("/api/alive", port=port)[0], 403)        # still needs the page's own key
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d/api/alive" % port, headers={"x-studio-token": key})
        with urllib.request.urlopen(req, timeout=10) as r:
            self.assertEqual(r.status, 200)

    def test_nothing_is_opened_without_a_page_before_or_when_the_person_chose_to_close_it(self):
        sp = sl.ServicePage()
        sp.resume("1")
        self.assertIsNone(sp.page)                         # nobody ever opened the dashboard: no port
        self.record(free_port(), "q" * 32)
        sl.write_json(sl.private_file("dashboard-settings.json", sl.path("dashboard-settings.json")),
                      dict(sl.DASH_DEFAULT, close_after=30))
        sl._DASH_CLOSE.clear()
        sp.resume("1")
        self.assertIsNone(sp.page)


class LaunchedRestart(Click):
    def test_a_restarted_launch_page_is_still_the_launchs_to_close(self):
        port, key = free_port(), "w" * 32
        sl.write_json(sl.path(sl.DASH_LAUNCH), {"pages": [{"pid": 1, "start": 1, "host": sl.socket.gethostname(),
                                                            "port": port, "key": key}]})
        sl._launch_record_moved(port, key)
        rec = sl._read_json(sl.path(sl.DASH_LAUNCH))["pages"][0]
        self.assertEqual(rec["pid"], os.getpid())
        sl._launch_record_moved(port + 1, key)              # another page's record is left alone
        self.assertEqual(sl._read_json(sl.path(sl.DASH_LAUNCH))["pages"][0]["port"], port)

    def test_a_launched_page_restarts_on_new_code_with_its_key(self):
        src = open(sl.SCRIPT_FILE, encoding="utf-8").read()
        body = src[src.index("def dashboard_serve("):src.index("DASH_LAST = []")]
        self.assertNotIn("a launch's page is never restarted", body)
        self.assertIn("_dashboard_key_kept()", body[:body.index("token = got")])


if __name__ == "__main__":
    unittest.main()
