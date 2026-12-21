"""An open pairing panel never runs out on the person (Dec 21, 2026): "Pair a phone" and "Open on your phone" get a
fresh code by themselves shortly before the old one ends, for as long as that page keeps its panel open. It rides on
the one Yes given to that page for that pairing: an agent that can read the page's address and key can't start it,
keep it going or read a code, each code still works once and is short-lived, and it ends when the panel closes, the
page goes away, a phone pairs or Phone link is turned off. Run: python -m unittest discover tests."""
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_reorder_click import Click, sl  # noqa: E402
from test_v4_dash4 import OVERLAY  # noqa: E402
from test_v4_m5_dashboard import TOKEN  # noqa: E402
from test_v4_phone_link import NEEDS_PSK, PhoneBase  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


class Panel(Click):
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, OVERLAY)
        p.start()
        self.addCleanup(p.stop)

    def panel(self, what, kind, session, key):
        import urllib.error
        import urllib.request
        base = "http://127.0.0.1:%d" % self.port
        h = {"x-studio-token": TOKEN, "origin": base, "content-type": "application/json"}
        if session:
            h["x-studio-session"] = session
        if key:
            h["x-studio-pairing"] = key
        try:
            with urllib.request.urlopen(urllib.request.Request(base + "/api/phone/" + what, method="POST", headers=h,
                                                               data=json.dumps({"kind": kind}).encode()),
                                        timeout=30) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def soon(self):
        """Every open code counts as ending soon, as in its last PAIR_RENEW_BEFORE seconds."""
        p = mock.patch.object(sl, "PAIR_RENEW_BEFORE", 10 ** 6)
        p.start()
        self.addCleanup(p.stop)
        return p

    def code(self, d):
        return d["link"].split("#p=")[1]

    def opened(self):
        mine = self.session()
        b = self.box(say=True)
        code, got = self.call("/api/phone/web", {"words": "blue owl"}, mine)
        self.assertEqual(code, 200, got)
        return mine, got, b


class WebPanel(Panel):
    def test_the_page_gets_fresh_codes_on_its_one_yes_and_each_works_once(self):
        mine, first, b = self.opened()
        self.assertTrue(first["pairing"])
        self.soon()
        codes, key = [self.code(first)], first["pairing"]
        for _ in range(4):                                  # far longer than one code lasts
            code, got = self.panel("renew", "web", mine, key)
            self.assertEqual(code, 200, got)
            self.assertEqual(got["seconds"], sl.PHONE_WEB_PAIR_SECONDS)
            codes.append(self.code(got))
        self.assertEqual(len(set(codes)), 5)
        self.assertEqual(len(b.asked), 1)                   # one Yes, no other box
        self.assertIn("a fresh one by itself until you close it", b.asked[0][0])
        for old in codes[:-1]:                              # only the newest works
            self.assertEqual(sl.phone_web_pair(old, "old")[0], 404)
        self.assertEqual(sl.phone_web_pair(codes[-1], "Pixel")[0], 200)
        self.assertEqual(sl.phone_web_pair(codes[-1], "again")[0], 409)          # once
        self.assertEqual(self.panel("renew", "web", mine, key)[0], 403)          # a phone paired: it is over

    def test_never_early_and_never_after_the_code_ended(self):
        mine, first, _ = self.opened()
        self.assertEqual(self.panel("renew", "web", mine, first["pairing"])[0], 403)      # minutes are left
        sl.change_phones(lambda d: d["web_pairing"].update(expires=int(time.time()) + 60))
        code, got = self.panel("renew", "web", mine, first["pairing"])
        self.assertEqual(code, 200, got)
        self.assertGreater(sl.load_phones()["data"]["web_pairing"]["expires"], time.time() + 200)
        sl.change_phones(lambda d: d["web_pairing"].update(expires=int(time.time()) - 1))
        self.assertEqual(self.panel("renew", "web", mine, first["pairing"])[0], 403)      # the page was gone too long

    def test_an_agent_with_the_pages_key_cant_start_it_or_keep_it_going(self):
        self.soon()
        agent = self.session()
        self.assertEqual(self.panel("renew", "web", agent, "x" * 32)[0], 403)    # nothing open: nothing starts
        self.assertIsNone(sl.load_phones()["data"]["web_pairing"])
        mine, first, _ = self.opened()
        before = sl.load_phones()["data"]["web_pairing"]
        for session, key in ((agent, None), (agent, first["pairing"]), (None, first["pairing"]), (mine, None),
                             (mine, "x" * 32), ("y" * 32, first["pairing"])):
            for what in ("renew", "close"):
                self.assertEqual(self.panel(what, "web", session, key)[0], 403, (what, session, key))
        self.assertEqual(sl.load_phones()["data"]["web_pairing"], before)
        seen = self.call("/api/phone", session=agent)[1]
        self.assertNotIn(first["pairing"], json.dumps(seen))
        self.assertNotIn(self.code(first), json.dumps(seen))
        self.assertEqual(self.call("/api/phone/renew", {"kind": "web", "x": 1}, mine)[0], 400)

    def test_closing_the_panel_ends_the_code_at_once(self):
        mine, first, _ = self.opened()
        self.soon()
        self.assertEqual(self.panel("close", "web", mine, first["pairing"]), (200, {"closed": True}))
        self.assertIsNone(sl.load_phones()["data"]["web_pairing"])
        self.assertEqual(sl.phone_web_pair(self.code(first), "late")[0], 404)
        self.assertEqual(self.panel("renew", "web", mine, first["pairing"])[0], 403)

    def test_a_new_yes_on_another_page_takes_over(self):
        mine, first, _ = self.opened()
        other, second, _ = self.opened()
        self.soon()
        self.assertEqual(self.panel("renew", "web", mine, first["pairing"])[0], 403)
        self.assertEqual(self.panel("renew", "web", other, second["pairing"])[0], 200)

    def test_the_page_renews_by_itself_and_closes_when_it_goes(self):
        page = sl.DASHBOARD_HTML
        for x in ('id="web-close"', 'id="pair-close"', 'addEventListener("pagehide"', 'panelCall("renew", "web"',
                  'panelCall("renew", "link"', "keepalive: true", "a fresh one appears here by itself until you close"):
            self.assertIn(x, page)
        import re
        ms = int(re.search(r"const RENEW_MS = (\d+)", page).group(1))
        self.assertLess(ms, sl.PAIR_RENEW_BEFORE * 1000)    # the page never asks before it is allowed
        self.assertGreater(ms, 60000)                       # a tab in the background wakes about once a minute


class OldPython(Panel):
    """Phone link needs Python 3.13. The page says so before it asks for anything, and names what works instead."""
    def setUp(self):
        super().setUp()
        p = mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_OLD_PYTHON": "1"})
        p.start()
        self.addCleanup(p.stop)
        d = sl.DashPhone(None)
        self.addCleanup(d.stop)
        self.dash = d

    def test_pair_a_phone_says_so_without_a_box_and_points_to_open_on_your_phone(self):
        b = self.box(say=True)
        text = sl.phone_unsupported_text()
        self.assertIn("needs Python 3.13 or newer, and Studio Lock runs on Python %d.%d here" % sys.version_info[:2], text)
        self.assertIn("Open on your phone", text)
        got = self.dash.ask("page")
        self.assertEqual((got["pairing"]["state"], got["session"], got["support"]), ("refused", None, text))
        code, got = self.call("/api/act", {"do": "phone_on", "words": "red fox"}, self.session())
        self.assertEqual((code, got["error"], got["text"]), (409, "unsupported", text))
        self.assertEqual(b.asked, [])                       # no Yes was asked for something that can't work
        self.assertFalse(sl.load_phones()["data"]["on"])
        page = sl.DASHBOARD_HTML
        self.assertIn('$("pair").hidden = !!p.support;', page)

    def test_open_on_your_phone_works_on_this_python(self):
        mine, first, _ = self.opened()
        self.assertEqual(sl.phone_web_pair(self.code(first), "Pixel")[0], 200)


@NEEDS_PSK
class LinkPanel(PhoneBase):
    def ready(self):
        d = sl.DashPhone(None)
        self.addCleanup(d.stop)
        with mock.patch.object(sl, "person_confirms", return_value=(True, None)) as asked:
            got = d.ask("page-1")
            self.assertTrue(self.until(lambda: d.view(got["session"])["pairing"].get("qr")))
        self.assertEqual(asked.call_count, 1)
        return d, got["session"]

    def test_a_fresh_code_before_the_old_one_ends_then_a_phone_pairs_with_it(self):
        d, key = self.ready()
        d.start()
        one = sl.load_phones()["data"]["pairing"]
        self.assertFalse(d.renew("page-1", key))            # not in its last seconds yet
        with mock.patch.object(sl, "PAIR_RENEW_BEFORE", 10 ** 6), \
                mock.patch.object(sl, "person_confirms", side_effect=AssertionError("asked again")):
            old_qr = d.view(key)["pairing"]["qr"]
            for page, k in (("page-2", key), (None, key), ("page-1", None), ("page-1", "x" * 32)):
                self.assertFalse(d.renew(page, k), (page, k))
                self.assertFalse(d.close_panel(page, k), (page, k))
            self.assertTrue(d.renew("page-1", key))
            self.assertTrue(d.renew("page-1", key))
        two = sl.load_phones()["data"]["pairing"]
        self.assertNotEqual(one["id"], two["id"])
        self.assertTrue(two["turned_on"])                   # it still turns Phone link off again if nobody pairs
        self.assertNotEqual(d.view(key)["pairing"]["qr"], old_qr)
        port = sl.load_phones()["data"]["port"]
        self.port = port
        self.assertTrue(self.until(lambda: d.host.listening, 10))
        self.assertTrue(self.refused(port, "slp1:p:" + one["id"], sl.phone_pairing_secret(one)))
        self.pair(two, name="Pixel 8")
        self.assertTrue(self.until(lambda: d.view()["pairing"]["state"] == "paired"))
        with mock.patch.object(sl, "PAIR_RENEW_BEFORE", 10 ** 6):
            self.assertFalse(d.renew("page-1", key))

    def test_closing_the_panel_or_turning_phone_link_off_ends_it(self):
        d, key = self.ready()
        self.assertTrue(d.close_panel("page-1", key))
        st = sl.load_phones()["data"]
        self.assertEqual((st["on"], st["pairing"], d.view(key)["pairing"]["state"]), (False, None, "closed"))
        d2, key2 = self.ready()
        self.cli("phone", "off")                            # anyone may: a fresh code never turns it on again
        with mock.patch.object(sl, "PAIR_RENEW_BEFORE", 10 ** 6):
            self.assertFalse(d2.renew("page-1", key2))
        self.assertFalse(sl.load_phones()["data"]["on"])

    def test_a_page_that_went_away_leaves_a_code_that_just_runs_out(self):
        with mock.patch.object(sl, "PHONE_PAIR_SECONDS", 2):
            d, key = self.ready()
            self.assertTrue(self.until(lambda: d.view(key)["pairing"]["state"] == "expired", 10))
            self.assertTrue(self.until(lambda: sl.load_phones()["data"]["pairing"] is None, 10))   # written just after
        st = sl.load_phones()["data"]
        self.assertEqual((st["on"], st["pairing"]), (False, None))


if __name__ == "__main__":
    unittest.main()
