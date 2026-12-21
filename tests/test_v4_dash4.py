"""Studio Lock 4: the four-tab dashboard (Dec 17) and phones that open it in their own browser, no app (Dec 18).
History pages and export, the Insights details, the honest words about the person (nothing kept aside), the phone
page's listener only on a private overlay network, pairing codes that work once and expire, removal that revokes, and
the QR code read back. Run: python -m unittest discover tests."""
import json
import os
import sys
import threading
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
from test_v4_m5_dashboard import TOKEN, free_port  # noqa: E402
from test_v4_phone_link import QrCode  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

TS = "100.101.102.103"
OVERLAY = {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "192.168.1.20,%s,fd7a:115c:a1e0::5" % TS}
NONE = {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "192.168.1.20,10.0.0.7"}


def http(port, route, body=None, headers=None, host=None, method=None):
    h = dict(headers or {})
    if host:
        h["host"] = host
    data = json.dumps(body).encode() if body is not None else None
    if data is not None:
        h["content-type"] = "application/json"
    req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, route), data=data, headers=h,
                                 method=method or ("POST" if data is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            return r.status, r.read().decode("utf-8"), dict(r.headers)
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8"), dict(e.headers)


class Home(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TAILSCALE.clear()
        self.addCleanup(sl._TAILSCALE.clear)
        sl._DASH_ROWS.clear()

    def rows(self, rows):
        with open(sl.history_path(), "w", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        sl._DASH_ROWS.clear()


def job(i, minutes_ago, owner="B7 BASE", typ="test", **more):
    t = sl.iso(sl.now() - __import__("datetime").timedelta(minutes=minutes_ago))
    return dict({"time": t, "kind": "released", "owner": owner, "job": "job %d" % i, "type": typ, "hold": "h%d" % i,
                 "held_minutes": 5.0, "outcome": "ok", "mem_gb": 4, "cpu": 2}, **more)


class Settings(Home):
    def test_choices_saved_before_the_four_tabs_get_their_new_names(self):
        got = sl.dashboard_settings_check({"views": ["queue", "now", "why"], "cards": ["waiting", "bench", "running"],
                                          "density": "compact", "theme": "dark"})
        self.assertEqual(got["views"], ["overview", "history", "insights", "recommendations"])
        self.assertEqual(got["cards"], ["line", "bench", "running", "phone"])
        new = sl.dashboard_settings_check({"views": ["history", "overview"], "cards": ["running", "line"]})
        self.assertEqual((new["views"], new["cards"]), (["history", "overview"], ["running", "line"]))
        self.assertIsNone(sl.dashboard_settings_check({"views": ["insights"]}))        # Overview is never hidden
        self.assertIsNone(sl.dashboard_settings_check({"cards": ["running"]}))         # nor the line

    def test_the_page_has_four_tabs_and_says_honestly_what_protects_the_person(self):
        page = sl.DASHBOARD_HTML
        for v in ("overview", "insights", "recommendations", "history"):
            self.assertIn('data-view="%s"' % v, page)
        self.assertNotIn("Yours", page)
        self.assertNotIn("Kept free for you", page)
        self.assertNotIn("kept free for you", page.lower())
        self.assertIn("You come first: agent jobs run at lower priority", page)
        self.assertNotIn("border-left: 6px", page)                 # no colored accent stripes (style A: a dot)
        self.assertNotIn(".tag::before", page)
        self.assertNotIn("<script src", page)
        self.assertNotIn("fonts.googleapis", page)
        self.assertNotIn("https://", page)
        self.assertEqual(page.replace("http://www.w3.org/2000/svg", "").count("http://"), 0)   # links: the server
        self.assertNotIn("@import", page)
        self.assertEqual(sum(ch in "\u2013\u2014" for ch in page), 0)


class InsightsWiring(Home):
    """The Insights and Recommendations tabs read the real insights document (docs/METRICS.md), not guessed names."""
    def test_the_tabs_read_the_documents_own_fields(self):
        from test_v4_measure import fixture
        import datetime
        rows, hours = fixture()
        doc = sl.insights_compute(rows, hours, 2, datetime.datetime(2026, 12, 18, 18).astimezone())
        page = sl.DASHBOARD_HTML
        js = page[page.index("/* ---------- Insights and Recommendations"):page.index("/* ---------- History:")]
        c, w, o, rp, it = doc["capacity"], doc["waits"], doc["outside_load"], doc["repeat_work"], doc["intake"]
        used = {"jobs_per_day": doc, "jobs_finished": doc, "machine_days": doc, "recommendations": doc,
                "notes": doc, "hours_sampled": c, "hours_in_window": c, "busy_pct": c["processor"],
                "busy_core_hours": c["processor"], "idle_core_hours": c["processor"],
                "booked_cores_used_share": c["processor"], "used_pct_mean": c["memory"], "avail_gb_mean": c["memory"],
                "avail_gb_lowest": c["memory"], "idle_gb_hours": c["memory"], "booked_memory_used_share": c["memory"],
                "by_cause": w, "turn_waits_with_room": w, "longest_minutes": w, "waited_jobs": w,
                "bypass_rate": o, "outside_share": o, "outside_heavy_core_hours": o, "inside_core_hours": o,
                "outside_core_hours": o, "ai_runtime_core_hours": o, "unmeasured_booked_job_hours": o,
                "groups": rp, "repeat_runs": rp, "repeat_minutes": rp, "groups_passed_twice_or_more": rp, "top": rp,
                "runs_without_commit": rp, "estimate_accuracy": it, "booked_unused_gb_hours": it,
                "blocked_minutes": it, "would": it, "did": it}
        for k, where in used.items():
            self.assertIn(k, where, k)
            self.assertIn(k, js, k)
        for k in ("rank", "id", "minutes", "measure", "change"):   # Studio Lock's own rule ideas: kept, off the page
            self.assertIn(k, doc["internal_recommendations"][0])
        self.assertNotIn("internal_recommendations", js)
        for k in ("rank", "title", "project", "size", "saw", "facts", "prompt", "window"):   # the findings (Dec 19)
            self.assertIn("r." + k, js)
        for k in ("mem_actual_to_claimed", "mem_claimed_under_share", "minutes_actual_to_claimed", "mem_claims",
                  "minutes_claims"):
            self.assertIn("v." + k, js)
        for guessed in ("busy_vs_idle", "waits_by_cause", "ranked_recommendations", "controllable", "pick(",
                        "rowsOf(", "says("):
            self.assertNotIn(guessed, js)
        self.assertIn("Heavy load outside Studio Lock's measured jobs (includes claims and the agents' own tools)",
                      js)
        self.assertNotIn("bypass", js.replace("bypass_rate", "").lower())    # never called that on the page
        self.assertIn("Insights appear after a day of measurements", js)    # the empty state stays
        self.assertIn("information only", js.lower())


class HistoryTab(Home):
    def test_pages_filters_and_windows(self):
        rows = [job(i, minutes_ago=10 + i * 30, owner="A" if i % 2 else "B", typ="build" if i % 3 else "test")
                for i in range(130)]
        rows.append({"time": sl.iso(), "kind": "mode", "mode": "using", "by": "dashboard"})
        rows.append({"time": sl.iso(), "kind": "claimed", "owner": "A", "job": "job 1", "hold": "h1",
                     "waited_minutes": 7.5})
        self.rows(sorted(rows, key=lambda r: r["time"]))
        d = sl.dashboard_log(days=7)
        self.assertEqual(d["total"], 131)                           # 130 jobs and one decision, the start not twice
        self.assertEqual(len(d["rows"]), sl.DASH_LOG_PAGE)
        self.assertEqual(d["rows"][0]["kind"], "decision")          # newest first
        self.assertEqual(d["projects"], ["A", "B"])
        nxt = sl.dashboard_log(days=7, offset=50)
        self.assertEqual(nxt["offset"], 50)
        self.assertNotEqual(nxt["rows"][0], d["rows"][0])
        one = next(r for r in d["rows"] if r.get("job") == "job 1")
        self.assertEqual(one["waited_minutes"], 7.5)                # its wait, from its start
        self.assertTrue(all(r["owner"] == "A" for r in sl.dashboard_log(project="A")["rows"]))
        self.assertTrue(all(r["type"] == "test" for r in sl.dashboard_log(kind="test")["rows"]))
        self.assertEqual(sl.dashboard_log(kind="decision")["total"], 1)
        day = sl.dashboard_log(days=1)["total"]
        self.assertLess(day, sl.dashboard_log(days=3)["total"])
        self.assertEqual(sl.dashboard_log(days=99)["days"], 7)      # only 1, 3 or 7
        self.assertLessEqual(len(sl.dashboard_log(limit=10 ** 6)["rows"]), sl.DASH_LOG_PAGE)   # never the whole list

    def test_secrets_in_job_names_are_hidden(self):
        self.rows([job(1, 5, job="deploy --token=ghp_" + "a1B2" * 9)])
        self.assertNotIn("a1B2a1B2", json.dumps(sl.dashboard_log()))


class Details(Home):
    def test_missing_readings_are_reported_missing_never_zero(self):
        self.rows([job(1, 5), job(2, 6, typ="build")])
        d = sl.dashboard_details(7)
        self.assertEqual(d["jobs"], 2)
        self.assertEqual(d["readings"], {"temp": 0, "throttle": 0, "freq": 0, "fan": 0})
        self.assertTrue(all(t["chip_c_avg"] is None for t in d["heat"]["by_type"]))
        self.assertIsNone(d["heat"]["hot_failed_pct"])

    def test_heat_and_booked_from_the_history(self):
        self.rows([job(1, 5, typ="ai", zone_c_peak=90.0, throttle_pct_max=6, freq_pct_min_throttled=80,
                       outcome="failed", peak_mem_gb=6.0),
                   job(2, 6, typ="ai", chip_c_peak=70.0, throttle_pct_max=0, peak_mem_gb=2.0, avg_cores=1.0),
                   job(3, 7, typ="test", zone_c_peak=500.0)])                  # out of range: no reading
        d = sl.dashboard_details(7)
        ai = next(t for t in d["heat"]["by_type"] if t["type"] == "ai")
        self.assertEqual((ai["runs"], ai["throttled"], ai["lowest_speed"], ai["chip_c_max"]), (2, 1, 80.0, 90.0))
        self.assertEqual((d["heat"]["hot_runs"], d["heat"]["hot_failed_pct"], d["heat"]["cool_failed_pct"]),
                         (1, 100, 0))
        b = d["booked"][0]
        self.assertEqual((b["project"], b["booked_gb"], b["peak_max_gb"], b["over_runs"]), ("B7 BASE", 4.0, 6.0, 1))


class LocalServer(Home):
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.person = {"on": False}
        self.server = sl.dashboard_server(sl.config_path(), self.port, TOKEN, self.person)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, route):
        return http(self.port, route, headers={"x-studio-token": TOKEN})

    def post(self, route, body):
        return http(self.port, route, body, headers={"x-studio-token": TOKEN,
                                                     "origin": "http://127.0.0.1:%d" % self.port})

    def test_export_sends_every_history_file_whole(self):
        with open(sl.history_path() + ".1", "w", newline="\n") as f:   # as Studio Lock writes it, on Windows too
            f.write('{"kind":"old"}\n')
        self.rows([job(1, 5)])
        code, body, h = self.get("/api/export")
        self.assertEqual(code, 200)
        self.assertIn("attachment", h.get("content-disposition", h.get("Content-Disposition", "")))
        self.assertTrue(body.startswith('{"kind":"old"}\n'))
        self.assertIn('"job 1"', body)
        self.assertEqual(http(self.port, "/api/export")[0], 403)            # the page's key, as every route

    def test_log_and_details_routes(self):
        self.rows([job(i, i) for i in range(60)])
        code, body, _ = self.get("/api/log?days=1&offset=50&type=test")
        d = json.loads(body)
        self.assertEqual((code, d["offset"], len(d["rows"]), d["total"]), (200, 50, 10, 60))
        self.assertEqual(json.loads(self.get("/api/details?days=3")[1])["days"], 3)
        code, body, _ = self.get("/api/insights?days=3")
        d = json.loads(body)
        self.assertEqual((code, d["kind"], d["days"]), (200, "studio-lock-insights", 3))
        self.assertIn("intake", d)
        self.assertEqual(http(self.port, "/api/insights")[0], 403)          # the page's key, as every route
        self.assertEqual(self.get("/api/insights?days=0")[0], 400)
        self.assertEqual(http(self.port, "/api/insights", headers={"x-studio-token": TOKEN,
                                                                   "origin": "http://evil.example"})[0], 403)

    def test_open_on_your_phone_needs_a_private_network_and_the_person(self):
        with mock.patch.dict(os.environ, NONE):
            code, body, _ = self.post("/api/phone/web", {})
            self.assertEqual((code, json.loads(body)["error"]), (409, "no_private_network"))
            self.assertIn("Tailscale", json.loads(body)["text"])
        with mock.patch.dict(os.environ, OVERLAY):
            code, body, _ = self.post("/api/phone/web", {"words": "blue owl"})   # tests never open a box
            self.assertEqual((code, json.loads(body)["error"]), (403, "person"))
            self.assertIsNone(sl.load_phones()["data"]["web_pairing"])
            self.person["on"] = True                                     # a page that may reorder is still asked
            self.assertEqual(self.post("/api/phone/web", {})[0], 400)    # (review S2): the box needs its words
            self.assertIsNone(sl.load_phones()["data"]["web_pairing"])
            with mock.patch.object(sl, "ask_person_on_screen", lambda text, labels=None: True):
                code, body, _ = self.post("/api/phone/web", {"words": "blue owl"})   # the person's Yes
            self.assertEqual(code, 200)
            d = json.loads(body)
            self.assertTrue(d["link"].startswith("http://%s:%d/#p=" % (TS, sl.PHONE_WEB_PORT)))
            self.assertEqual(decode_qr([[c == "1" for c in r] for r in d["qr"]]), d["link"].encode())
            view = json.loads(self.get("/api/phone")[1])["web"]
            self.assertTrue(view["code"]["open"])
            self.assertNotIn(d["link"].split("#p=")[1], json.dumps(view))    # the code only in that one answer

    def test_the_box_names_the_two_words_the_asking_page_shows(self):
        """Review S2: a box another program opened shows other words than the person's page."""
        asked = []
        with mock.patch.dict(os.environ, OVERLAY), mock.patch.object(
                sl, "ask_person_on_screen", lambda text: asked.append(text) or False):
            for bad in ({}, {"words": "blue"}, {"words": "owl blue"}, {"words": "blue owl x"}, {"words": 7}):
                code, body, _ = self.post("/api/phone/web", bad)
                self.assertEqual((code, json.loads(body)["error"]), (400, "words"), bad)
            self.assertEqual(asked, [])                                  # no box without the page's words
            code, body, _ = self.post("/api/phone/web", {"words": "silver crane"})
            self.assertEqual((code, json.loads(body)["error"]), (403, "no"))
        self.assertEqual(len(asked), 1)
        self.assertIn('"silver crane"', asked[0])
        self.assertIn("same two words", asked[0])
        page = sl.DASHBOARD_HTML                                         # the page's own list is Phone link's
        line = next(x for x in page.splitlines() if x.startswith("const PAIR_WORDS = "))
        self.assertEqual(json.loads(line.split(" = ", 1)[1].split(";")[0]), [list(x) for x in sl.PAIR_TAG_WORDS])
        self.assertIn("post(route, Object.assign({ words }, body))", page)       # one way for both kinds of code
        self.assertIn('webAsk("/api/phone/web")', page)


class PhoneWebAddresses(Home):
    def test_only_overlay_addresses_ever(self):
        for a in ("0.0.0.0", "::", "127.0.0.1", "::1", "192.168.1.20", "10.0.0.7", "8.8.8.8", "fe80::1",
                  "2001:4860::8888", "fc00::5", "100.63.255.255", "nonsense"):
            self.assertFalse(sl.phone_web_addr_ok(a, tailscale=True, ts4=a), a)
        self.assertTrue(sl.phone_web_addr_ok("fd7a:115c:a1e0::5", tailscale=False))
        self.assertTrue(sl.phone_web_addr_ok(TS, tailscale=True, ts4=TS))
        self.assertFalse(sl.phone_web_addr_ok(TS, tailscale=False, ts4=TS))   # a provider's shared range otherwise
        self.assertFalse(sl.phone_web_addr_ok(TS, tailscale=True, ts4=""))    # not Tailscale's own route
        self.assertFalse(sl.phone_web_addr_ok("100.70.1.2", tailscale=True, ts4=TS))
        with mock.patch.dict(os.environ, OVERLAY):
            self.assertEqual(sl.phone_web_addresses(), [TS, "fd7a:115c:a1e0::5"])
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "192.168.1.20,%s" % TS}):
            self.assertEqual(sl.phone_web_addresses(), [])                # no Tailscale sign: 100.64/10 isn't trusted
        with mock.patch.dict(os.environ, NONE):
            self.assertEqual(sl.phone_web_addresses(), [])

    def test_a_carriers_100_64_address_is_never_used(self):
        """Review S1: with Tailscale's IPv6 address present, a 100.64/10 address counts only as the source of the route
        to Tailscale's resolver, and only when it isn't the default route's source too (a carrier or hotspot)."""
        hotspot = {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "100.70.1.2,fd7a:115c:a1e0::5"}
        with mock.patch.dict(os.environ, hotspot):                       # the 100.x address is the default route's
            self.assertIsNone(sl.phone_web_ts4())
            self.assertEqual(sl.phone_web_addresses(), ["fd7a:115c:a1e0::5"])
        both = {"STUDIO_LOCK_FAKE_PHONE_ADDRS": "192.168.1.20,100.70.1.2,%s,fd7a:115c:a1e0::5" % TS,
                "STUDIO_LOCK_FAKE_PHONE_ROUTES": "default=100.70.1.2,tailscale=100.70.1.2"}
        with mock.patch.dict(os.environ, both):                          # no tunnel for 100.100.100.100
            self.assertEqual(sl.phone_web_addresses(), ["fd7a:115c:a1e0::5"])
        with mock.patch.dict(os.environ, dict(both, STUDIO_LOCK_FAKE_PHONE_ROUTES="default=192.168.1.20,tailscale=" + TS)):
            self.assertEqual(sl.phone_web_addresses(), [TS, "fd7a:115c:a1e0::5"])   # the other 100.x is left out
            self.assertFalse(sl.phone_web_addr_ok("100.70.1.2"))
            with self.assertRaises(ValueError):
                sl.dashboard_server(sl.config_path(), free_port(), TOKEN, {"on": False}, remote={"addr": "100.70.1.2"})

    def test_this_computers_own_addresses_never_talk_to_the_phone_page(self):
        """Review S2: a program on this computer reaching the overlay address comes from one of its own addresses."""
        with mock.patch.dict(os.environ, OVERLAY):
            sl._OWN_ADDRS.clear()
            self.assertFalse(sl.phone_web_peer_ok(TS))
            self.assertFalse(sl.phone_web_peer_ok("fd7a:115c:a1e0::5"))
            self.assertFalse(sl.phone_web_peer_ok("192.168.1.20"))
            self.assertFalse(sl.phone_web_peer_ok("8.8.8.8"))
            self.assertTrue(sl.phone_web_peer_ok("100.101.102.200"))   # another device on the overlay network
            self.assertTrue(sl.phone_web_peer_ok("fd7a:115c:a1e0::77"))

    def test_the_server_refuses_to_listen_anywhere_else(self):
        for a in ("0.0.0.0", "::", "192.168.1.20", "127.0.0.1", "8.8.8.8"):
            with self.assertRaises(ValueError, msg=a):
                sl.dashboard_server(sl.config_path(), free_port(), TOKEN, {"on": False}, remote={"addr": a})

    def test_the_listener_opens_only_while_wanted_and_only_on_overlay_addresses(self):
        bound = []

        def fake_server(cfg_path, port, token, person, remote=None, touch=None, **kw):
            bound.append(remote["addr"])
            srv = mock.Mock()
            return srv
        with mock.patch.dict(os.environ, OVERLAY), mock.patch.object(sl, "dashboard_server", fake_server), \
                mock.patch.object(sl.threading, "Thread"):
            web = sl.PhoneWeb(None, "test")
            self.assertEqual(web.refresh(), [])                           # nothing paired, no code: nothing open
            self.assertEqual(bound, [])
            wp = sl.phone_web_open_pairing()
            self.assertEqual(web.refresh(), sorted([TS, "fd7a:115c:a1e0::5"]))
            self.assertEqual(sorted(bound), sorted([TS, "fd7a:115c:a1e0::5"]))
            with mock.patch.object(sl.time, "time", return_value=wp["expires"] + 1):
                self.assertEqual(web.refresh(), [])                       # the code ran out unused: closed again
            with mock.patch.dict(os.environ, NONE):
                sl.phone_web_open_pairing()
                self.assertEqual(web.refresh(), [])                       # no private network: nothing, ever
            web.stop()


class RemotePage(Home):
    """The phone page, served on loopback for the test (production binds only the overlay address)."""
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.host = "%s:%d" % (TS, self.port)
        self.server = sl.dashboard_server(sl.config_path(), self.port, TOKEN, {"on": False}, remote={"addr": TS},
                                          _loopback_for_tests=True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, route, body=None, key=None, **kw):
        h = {"origin": "http://" + self.host}
        if key:
            h["x-studio-device"] = key
        h.update(kw.pop("headers", {}))
        return http(self.port, route, body, headers=h, host=kw.pop("host", self.host))

    def pair(self):
        wp = sl.phone_web_open_pairing()
        code, body, _ = self.call("/api/web/pair", {"code": wp["code"], "name": "iPhone"})
        self.assertEqual(code, 200, body)
        return wp, json.loads(body)["key"]

    def test_unpaired_requests_are_refused(self):
        for route in ("/api/status", "/api/log", "/api/details", "/api/history", "/api/settings", "/api/web/me",
                      "/api/insights"):
            code, body, _ = self.call(route)
            self.assertEqual((code, json.loads(body)["error"]), (403, "not_paired"), route)
            self.assertEqual(self.call(route, key="0" * 32 + "." + "A" * 43)[0], 403, route)
        for route, body in (("/api/mode", {"mode": "paused"}), ("/api/order", {"keys": ["q123456"]}),
                            ("/api/web/forget", {})):
            self.assertEqual(self.call(route, body)[0], 403, route)
        page = self.call("/")
        self.assertEqual(page[0], 200)                                    # the page itself carries nothing:
        self.assertIn('const TOKEN = ""', page[1])                        # no key of this computer's
        self.assertIn("const REMOTE = true", page[1])
        self.assertIn('const CMD = "python studio_lock.py", WHERE = "";', page[1])     # no path of this computer's
        self.assertIn("default-src 'none'", page[2].get("content-security-policy", page[2].get(
            "Content-Security-Policy", "")))
        for route in ("/api/export", "/metrics", "/api/report", "/api/phone", "/api/cleanup?x"):
            self.assertIn(self.call(route)[0], (403, 404), route)
        self.assertEqual(self.call("/", host="127.0.0.1:%d" % self.port)[0], 403)     # another name for it
        self.assertEqual(self.call("/", host="evil.example:%d" % self.port)[0], 403)

    def test_the_phone_page_takes_a_bounded_number_of_connections(self):
        """Review N3: the phone page's listener holds at most DASH_REMOTE_MAX_CONN connections at once."""
        import socket
        self.assertEqual(sl.DASH_REMOTE_MAX_CONN, 32)
        port = free_port()
        with mock.patch.object(sl, "DASH_REMOTE_MAX_CONN", 2):
            srv = sl.dashboard_server(sl.config_path(), port, TOKEN, {"on": False}, remote={"addr": TS},
                                      _loopback_for_tests=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        idle = [socket.create_connection(("127.0.0.1", port)) for _ in range(2)]   # two that send nothing
        import time
        time.sleep(0.5)
        try:
            try:
                got = http(port, "/", host="%s:%d" % (TS, port))[0]
            except Exception:
                got = None                                           # closed at once: no answer at all
            self.assertIsNone(got)
        finally:
            for c in idle:
                c.close()
        for _ in range(50):
            time.sleep(0.1)
            try:
                if http(port, "/", host="%s:%d" % (TS, port))[0] == 200:
                    break
            except Exception:
                pass
        else:
            self.fail("the listener didn't take connections again")

    def test_a_pairing_code_works_once_and_expires(self):
        wp, key = self.pair()
        code, body, _ = self.call("/api/web/pair", {"code": wp["code"], "name": "thief"})
        self.assertEqual((code, json.loads(body)["error"]), (409, "code_used"))
        wp2 = sl.phone_web_open_pairing()
        bad = wp2["id"] + "." + "B" * 43
        self.assertEqual(json.loads(self.call("/api/web/pair", {"code": bad})[1])["error"], "unknown")
        with mock.patch.object(sl.time, "time", return_value=wp2["expires"] + 1):
            self.assertEqual(sl.phone_web_pair(wp2["code"], "late"), (410, {"error": "expired",
                                                                             "text": sl.PHONE_WEB_TEXT["expired"]}))
        wp3 = sl.phone_web_open_pairing()                                 # a newer code replaces an older one
        self.assertEqual(sl.phone_web_pair(wp2["code"], "old")[0], 404)
        self.assertEqual(sl.phone_web_pair(wp3["code"], "new")[0], 200)
        self.assertEqual(self.call("/api/web/pair", {"code": "nonsense"})[0], 400)
        self.assertEqual(len(sl.load_phones()["data"]["browsers"]), 2)
        self.assertEqual(self.call("/api/status", key=key)[0], 200)

    def test_a_paired_phone_sees_reorders_and_only_asks_for_less(self):
        _, key = self.pair()
        code, body, _ = self.call("/api/status", key=key)
        self.assertEqual(code, 200)
        self.assertTrue(json.loads(body)["dashboard"]["reorder"])
        self.assertEqual(json.loads(self.call("/api/web/me", key=key)[1])["device"]["name"], "iPhone")
        code, body, _ = self.call("/api/insights?days=7", key=key)            # read only, with the phone's key
        self.assertEqual((code, json.loads(body)["kind"]), (200, "studio-lock-insights"))
        code, body, _ = self.call("/api/mode", {"mode": "paused"}, key=key)
        self.assertEqual(code, 200, body)
        self.assertIsNone(json.loads(body)["undo"])
        self.assertEqual(sl.mode_now()["mode"], "paused")
        code, body, _ = self.call("/api/mode", {"mode": "normal"}, key=key)
        self.assertEqual((code, json.loads(body)["error"]), (403, "loosen"))
        self.assertEqual(self.call("/api/mode", {"mode": "paused", "undo": "x"}, key=key)[0], 403)
        self.assertEqual(sl.mode_now()["mode"], "paused")
        code, body, _ = self.call("/api/order", {"keys": ["q123456"]}, key=key)
        self.assertNotEqual(code, 403, body)                              # the line is the phone's to reorder
        self.assertEqual(self.call("/api/settings", {"theme": "dark"}, key=key)[0], 403)   # its look stays its own
        self.assertEqual(self.call("/api/mode", {"mode": "paused"}, key=key, headers={"origin": "http://x"})[0], 403)

    def test_removing_a_phone_revokes_it_at_once(self):
        _, key = self.pair()
        _, key2 = self.pair()
        dev = key.split(".")[0]
        self.assertTrue(sl.phone_web_forget(dev, by="test"))
        self.assertEqual(self.call("/api/status", key=key)[0], 403)
        self.assertEqual(self.call("/api/status", key=key2)[0], 200)
        self.assertEqual(self.call("/api/web/forget", {}, key=key2)[0], 200)   # a phone removes itself
        self.assertEqual(self.call("/api/status", key=key2)[0], 403)

    def test_a_changed_phones_file_pairs_nobody(self):
        _, key = self.pair()
        p = sl.person_path("phones.json")
        with open(p) as f:
            d = json.load(f)
        d["data"]["browsers"].append({"id": "f" * 32, "name": "planted"})
        with open(p, "w") as f:
            json.dump(d, f)
        self.assertEqual(self.call("/api/status", key=key)[0], 403)


def decode_qr(m):
    """A small reader for the symbols qr_matrix makes (byte mode), written apart from the encoder: format bits, the
    unmasked zigzag, the blocks taken apart again. No error correction: a clean symbol needs none."""
    n = len(m)
    ver = (n - 17) // 4
    cells = [(8, 0), (8, 1), (8, 2), (8, 3), (8, 4), (8, 5), (8, 7), (8, 8), (7, 8), (5, 8), (4, 8), (3, 8), (2, 8),
             (1, 8), (0, 8)]
    seen = [int(m[y][x]) for y, x in cells]
    mask = None
    for cand in range(8):                                           # level M (00) with each mask, BCH coded
        rem = cand
        for _ in range(10):
            rem = (rem << 1) ^ ((rem >> 9) * 0x537)
        code = ((cand << 10) | rem) ^ 0x5412
        want = [code >> (14 - i) & 1 for i in range(15)]
        if seen in (want, want[::-1]):
            mask = cand
    assert mask is not None, "level M"
    masks = [lambda y, x: (x + y) % 2 == 0, lambda y, x: y % 2 == 0, lambda y, x: x % 3 == 0,
             lambda y, x: (x + y) % 3 == 0, lambda y, x: (y // 2 + x // 3) % 2 == 0,
             lambda y, x: x * y % 2 + x * y % 3 == 0, lambda y, x: (x * y % 2 + x * y % 3) % 2 == 0,
             lambda y, x: ((x + y) % 2 + x * y % 3) % 2 == 0]
    fn = [[(y < 9 and x < 9) or (y < 9 and x >= n - 8) or (y >= n - 8 and x < 9) or x == 6 or y == 6
           for x in range(n)] for y in range(n)]                    # finders, separators, format, timing
    al = sl._qr_align(ver)
    for cy in al:
        for cx in al:
            if (cy, cx) in ((al[0], al[0]), (al[0], al[-1]), (al[-1], al[0])):
                continue                                            # under a finder
            for y in range(cy - 2, cy + 3):
                for x in range(cx - 2, cx + 3):
                    fn[y][x] = True
    if ver >= 7:                                                    # the version information blocks
        for i in range(6):
            for j in range(3):
                fn[i][n - 11 + j] = fn[n - 11 + j][i] = True
    bits, up, x = [], True, n - 1
    while x > 0:
        if x == 6:
            x -= 1
        for k in range(n):
            y = n - 1 - k if up else k
            for xx in (x, x - 1):
                if not fn[y][xx]:
                    bits.append(m[y][xx] ^ masks[mask](y, xx))
        up = not up
        x -= 2
    data = [int("".join(str(int(b)) for b in bits[i:i + 8]), 2) for i in range(0, len(bits) - 7, 8)]
    ec, sizes = sl._qr_groups(ver)
    blocks, i = [[] for _ in sizes], 0
    for k in range(max(sizes)):
        for b, sz in enumerate(sizes):
            if k < sz:
                blocks[b].append(data[i])
                i += 1
    stream = "".join(format(c, "08b") for blk in blocks for c in blk)
    assert stream[:4] == "0100", "byte mode"
    cnt_bits = 8 if ver < 10 else 16
    length = int(stream[4:4 + cnt_bits], 2)
    body = stream[4 + cnt_bits:4 + cnt_bits + 8 * length]
    return bytes(int(body[i:i + 8], 2) for i in range(0, len(body), 8))


class QrRoundTrip(unittest.TestCase):
    def test_the_reader_reads_another_encoders_symbol(self):
        """The known vector: python-qrcode 8's symbol for "hello" (frozen in test_v4_phone_link), read back."""
        self.assertEqual(decode_qr([[c == "1" for c in r] for r in QrCode.HELLO_M0]), b"hello")

    def test_phone_links_round_trip_at_every_mask(self):
        link = sl.phone_web_link(TS, "0123456789abcdef." + "A" * 43).encode()
        for mask in range(8):
            self.assertEqual(decode_qr(sl.qr_matrix(link, mask)), link, mask)
        v6 = sl.phone_web_link("fd7a:115c:a1e0::5", "fedcba9876543210." + "z" * 43).encode()
        self.assertEqual(decode_qr(sl.qr_matrix(v6)), v6)
        self.assertTrue(v6.startswith(b"http://[fd7a:115c:a1e0::5]:47824/#p="))
        long_ = ("x" * 400).encode()                                   # a bigger version, with its version blocks
        self.assertEqual(decode_qr(sl.qr_matrix(long_)), long_)


if __name__ == "__main__":
    unittest.main()
