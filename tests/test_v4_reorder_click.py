"""One click to reorder, and project priorities on the dashboard (Dec 19, 2026). "Let me reorder" (and the first move,
saving the page's settings or a project's priority) asks the person with the native Studio Lock box that names the
two words the page shows; Yes lets that one page session reorder until it closes. No box opens in a test: the box is
a stand-in (Box). Project priorities live in the signed priorities file and apply to every job of a project, whatever
its owner string. Run: python -m unittest discover tests."""
import json
import os
import re
import sys
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m5_dashboard import Page, TOKEN, free_port, waiting, ago, sl  # noqa: E402
from test_v4_mode_confirm import Box as ModeBox  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


class Box(ModeBox):
    """The mode switch's stand-in, which also takes the buttons' labels (the reorder box says No and Yes)."""
    def __call__(self, text, seconds, labels=None):
        self.labels = labels
        return super().__call__(text, seconds)

WORDS = "blue owl"


class Click(Page):
    def setUp(self):
        super().setUp()
        sl._DASH_ROWS.clear()

    def box(self, **kw):
        b = Box(**kw)
        p = mock.patch.object(sl, "ask_on_screen", b)
        p.start()
        self.addCleanup(p.stop)
        return b

    def session(self):
        return re.search(r'SESSION = "([A-Za-z0-9_-]+)"', self.page()).group(1)

    def call(self, route, body=None, session=None, port=None):
        import urllib.error
        import urllib.request
        port = port or self.port
        headers = {"x-studio-token": TOKEN, "origin": "http://127.0.0.1:%d" % port}
        if session:
            headers["x-studio-session"] = session
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers["content-type"] = "application/json"
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, route), data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8") or "null")
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "null")

    def ask(self, session, words=WORDS):
        return self.call("/api/reorder/ask", {"words": words}, session)

    def may(self, session):
        return self.call("/api/status", session=session)[1]["dashboard"]["reorder"]

    def lines(self, name):
        out = []
        for p in (os.path.join(self.home, name), os.path.join(self.home + "-private", name)):
            if os.path.exists(p):
                with open(p, encoding="utf-8") as f:
                    out += [json.loads(x) for x in f if x.strip()]
        return out


class OneClick(Click):
    def test_the_box_names_the_pages_words_and_yes_grants_that_session_only(self):
        b = self.box(say=True)
        mine, other = self.session(), self.session()
        self.assertFalse(self.may(mine))
        code, got = self.ask(mine)
        self.assertEqual((code, got), (200, {"granted": True}))
        text = b.asked[0][0]
        self.assertIn('"%s"' % WORDS, text)
        self.assertIn("Click No if you didn't just click on the Studio Lock page, or the words differ.", text)
        self.assertIn("Yes lets that one page move waiting jobs in the line", text)
        self.assertEqual(b.labels, ("No", "Yes"))
        self.assertTrue(self.may(mine))
        self.assertFalse(self.may(other))                   # another page (or a reload) asks again
        self.assertFalse(self.may(None))
        self.assertTrue(any("may reorder" in a.get("what", "") and "clicked Yes" in str(a.get("by"))
                            for a in self.lines("audit.jsonl")))

    def test_the_pending_move_goes_through_after_yes(self):
        self.board(queue=[waiting("a@one", "first", 300), waiting("b@two", "second", 200)])
        mine = self.session()
        names = [j["name"] for j in self.call("/api/status", session=mine)[1]["waiting"]]
        moved = list(reversed(names))
        code, got = self.call("/api/order", {"keys": moved, "moved": moved[0]}, mine)
        self.assertEqual((code, got["error"]), (403, "person"))
        self.assertNotIn("terminal", got["text"])
        self.box(say=True)
        self.assertEqual(self.ask(mine)[0], 200)
        code, got = self.call("/api/order", {"keys": moved, "moved": moved[0]}, mine)     # the same move, once more
        self.assertEqual(code, 200, got)

    def test_no_or_no_answer_grants_nothing_and_starts_the_pause(self):
        for say in (False, None):
            with self.subTest(say=say):
                p = os.path.join(self.home, "mode-ask.json")
                if os.path.exists(p):
                    os.remove(p)
                b = self.box(say=say)
                mine = self.session()
                code, got = self.ask(mine)
                self.assertEqual(code, 403)
                self.assertFalse(self.may(mine))
                if say is False:                            # No (or the box's time ran out): the pause starts
                    self.assertEqual(got["error"], "no")
                    self.assertTrue(os.path.exists(p))
                    code, got = self.ask(self.session())
                    self.assertEqual((code, got["error"]), (429, "cooldown"))
                    self.assertEqual(len(b.asked), 1)       # no second box
                else:                                       # no screen at all: the console, and no pause
                    self.assertEqual(got["error"], "no_screen")
                    self.assertIn("dashboard --open --reorder", got["how"])
                    self.assertFalse(os.path.exists(p))

    def test_no_answer_in_time_is_a_no(self):
        release = threading.Event()
        self.addCleanup(release.set)
        self.box(say=True, hold=release)
        with mock.patch.object(sl, "MODE_ASK_SECONDS", 0.2), mock.patch.object(sl, "MODE_ASK_MARGIN", 0.2):
            code, got = self.ask(self.session())
        self.assertEqual((code, got["error"]), (403, "no"))

    def test_one_box_at_a_time(self):
        release = threading.Event()
        self.addCleanup(release.set)
        b = self.box(say=True, hold=release)
        first, second = self.session(), self.session()
        out = {}
        t = threading.Thread(target=lambda: out.update(r=self.ask(first)))
        t.start()
        self.assertTrue(b.opened.wait(10))
        code, got = self.ask(second, "red fox")
        self.assertEqual((code, got["error"]), (409, "asking"))
        self.assertFalse(self.may(second))
        release.set()
        t.join(30)
        self.assertEqual(out["r"][0], 200)
        self.assertTrue(self.may(first))
        self.assertEqual(len(b.asked), 1)

    def test_an_agent_without_the_persons_yes_is_refused(self):
        self.board(queue=[waiting("a@one", "first", 300), waiting("b@two", "second", 200)])
        mine = self.session()                              # the page's key and a session: all an agent can get
        self.assertEqual(self.ask(mine)[1]["error"], "no_screen")   # STUDIO_LOCK_TESTING: no box, no Yes
        names = [j["name"] for j in self.call("/api/status", session=mine)[1]["waiting"]]
        self.assertEqual(self.call("/api/order", {"keys": names[::-1]}, mine)[0], 403)
        self.assertEqual(self.call("/api/settings", {"views": ["overview"], "cards": [], "density": "roomy",
                                                     "theme": "dark"}, mine)[0], 403)
        self.assertEqual(self.call("/api/projects", {"project": "one", "level": "urgent"}, mine)[0], 403)
        self.assertEqual(sl.load_priorities()["data"].get("projects"), None)

    def test_bad_words_an_unknown_session_and_the_lockdown_open_no_box(self):
        b = self.box(say=True)
        self.assertEqual(self.ask(self.session(), "green apple")[0], 400)
        self.assertEqual(self.ask(self.session(), "blue owl extra")[0], 400)
        self.assertEqual(self.ask("x" * 32)[0], 400)
        self.assertEqual(self.ask(None)[0], 400)
        with mock.patch.object(sl, "lockdown", lambda: {"time": "now"}):
            self.assertEqual(self.ask(self.session())[0], 409)
        self.assertEqual(b.asked, [])

    def test_a_phone_page_cant_use_the_new_routes(self):
        self.assertNotIn("/api/reorder/ask", sl.DASH_REMOTE_POST)
        self.assertNotIn("/api/projects", sl.DASH_REMOTE_POST + sl.DASH_REMOTE_GET)
        b = self.box(say=True)
        port = free_port()
        srv = sl.dashboard_server(sl.config_path(), port, TOKEN, {"on": False}, remote={"addr": "127.0.0.1"},
                                  _loopback_for_tests=True)
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        self.addCleanup(srv.server_close)
        self.addCleanup(srv.shutdown)
        import urllib.error
        import urllib.request
        for route, body in (("/api/reorder/ask", {"words": WORDS}), ("/api/projects", {"project": "x",
                                                                                         "level": "high"})):
            req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, route), data=json.dumps(body).encode(),
                                         headers={"origin": "http://127.0.0.1:%d" % port, "host": "127.0.0.1:%d" % port,
                                                  "content-type": "application/json", "x-studio-device": "d" * 40},
                                         method="POST")
            with self.assertRaises(urllib.error.HTTPError) as e:
                urllib.request.urlopen(req, timeout=20)
            self.assertEqual(e.exception.code, 403)
        self.assertEqual(b.asked, [])

    def test_a_reorder_yes_never_pairs_a_phone(self):
        b = self.box(say=True)
        mine = self.session()
        self.assertEqual(self.ask(mine)[0], 200)                   # Yes to reordering
        b.say = False                                              # the phone box: No
        with mock.patch.object(sl, "phone_web_addresses", lambda: ["100.64.1.2"]):
            code, got = self.call("/api/phone/web", {"words": "gold seal"}, mine)
        self.assertEqual((code, got["error"]), (403, "no"))
        self.assertEqual(len(b.asked), 2)
        self.assertIn("Open Studio Lock on a phone?", b.asked[1][0])
        self.assertFalse(self.call("/api/status", session=mine)[1]["dashboard"]["console"])

    def test_a_grant_ends_with_its_page_and_only_a_few_are_kept(self):
        s = sl.DashSessions()
        sids = [s.new()[0] for _ in range(sl.DASH_BOX_GRANTS + 2)]
        for x in sids:
            self.assertTrue(s.grant(x))
        self.assertFalse(any(s.granted(x) for x in sids[:2]))      # the oldest gave way
        self.assertTrue(all(s.granted(x) for x in sids[2:]))
        self.assertFalse(s.grant("y" * 32))
        s.revoke()
        self.assertFalse(any(s.granted(x) for x in sids))

    def test_grants_given_in_one_tick_of_the_clock_keep_their_order(self):
        # time.monotonic ticks about every 16 ms on Windows before Python 3.13: grants made within one tick tied,
        # and the newest one was the one that gave way.
        for tick in (0.0, 1234.5):
            with mock.patch.object(sl.time, "monotonic", return_value=tick):
                s = sl.DashSessions()
                sids = [s.new()[0] for _ in range(sl.DASH_BOX_GRANTS + 2)]
                for x in sids:
                    self.assertTrue(s.grant(x))
                    self.assertTrue(s.granted(x), "the newest grant always stands")
                self.assertEqual([s.granted(x) for x in sids], [False] * 2 + [True] * sl.DASH_BOX_GRANTS)
                self.assertTrue(s.grant(sids[2]))                       # a Yes again makes it the newest
                self.assertTrue(s.grant(sids[0]))
                self.assertEqual((s.granted(sids[2]), s.granted(sids[3])), (True, False))


class Launch(Click):
    def test_the_reorder_shortcut_opens_a_page_that_asks_where_a_box_can_open(self):
        seen = []
        with mock.patch.object(sl, "screen_can_ask", lambda: True), mock.patch.object(sl, "agent_here", lambda: None), \
                mock.patch.object(sl, "dashboard_launch", lambda *a, **k: seen.append(k) or 0):
            self.assertEqual(sl.dashboard_reorder_launch(sl.config_path(), self.port), 0)
        self.assertEqual(seen[0]["at"], "#reorder")

    def test_without_a_screen_it_keeps_the_typed_console(self):
        seen = []
        with mock.patch.object(sl, "screen_can_ask", lambda: False), mock.patch.object(sl, "agent_here", lambda: None), \
                mock.patch.object(sl, "dashboard_launch", lambda *a, **k: seen.append(k) or 0), \
                mock.patch.object(sl, "_open_browser", lambda *a: True):
            code = sl.dashboard_reorder_launch(sl.config_path(), free_port(), ask=lambda prompt, secs: None)
        self.assertEqual((code, seen), (1, []))

    def test_the_page_never_sends_the_person_to_a_terminal_but_for_no_screen(self):
        page = sl.DASHBOARD_HTML
        for gone in ("type them into that window", "open Studio Lock reorder (see Let me reorder", "To change these, "
                     "open Studio Lock reorder", "Shows how to open a page that may reorder"):
            self.assertNotIn(gone, page)
        js = page[page.index("async function onScreen("):page.index("function askReorder(")]
        self.assertIn("no_screen", js)
        self.assertIn("terminal", sl.REORDER_NO_SCREEN)


class LinuxScreen(unittest.TestCase):
    def run_with(self, show_user, session, env_out="", run_ok=True):
        outs = {"show-user": show_user, "show-session": session, "show-environment": env_out}

        def fake(argv, **kw):
            key = next(k for k in outs if k in argv)
            return mock.Mock(returncode=0 if run_ok else 1, stdout=outs[key], stderr="")
        uid = 4242
        st = mock.Mock(st_uid=uid)
        with mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "_system_tool", lambda n: n[0]), \
                mock.patch.object(sl.os, "getuid", lambda: uid, create=True), \
                mock.patch.object(sl.os, "stat", lambda p: st), mock.patch.object(sl.os.path, "isdir", lambda p: True), \
                mock.patch.object(sl.os.path, "exists", lambda p: True), mock.patch.object(sl, "run_quiet", fake), \
                mock.patch.object(sl.os.path, "isfile", lambda p: False):
            return sl._linux_screen_env()

    def test_only_a_local_active_graphical_session_shows_the_box(self):
        x11 = "Type=x11\nRemote=no\nActive=yes\nDisplay=:0\nUser=4242\n"
        got = self.run_with("Display=2\n", x11)
        self.assertEqual(got["DISPLAY"], ":0")
        self.assertEqual(got["XDG_RUNTIME_DIR"], "/run/user/4242")
        self.assertIsNone(self.run_with("Display=\n", x11))                       # no graphical session (SSH)
        self.assertIsNone(self.run_with("Display=2\n", x11.replace("Remote=no", "Remote=yes")))
        self.assertIsNone(self.run_with("Display=2\n", x11.replace("Active=yes", "Active=no")))
        self.assertIsNone(self.run_with("Display=2\n", x11.replace("x11", "tty")))
        self.assertIsNone(self.run_with("Display=2\n", x11, run_ok=False))

    def test_the_display_is_logind_s_never_the_user_managers(self):
        way = "Type=wayland\nRemote=no\nActive=yes\nDisplay=\nUser=4242\n"
        planted = "WAYLAND_DISPLAY=wayland-9\nDISPLAY=:99\nXAUTHORITY=/tmp/agent-cookie\n"   # an agent's own Xvfb
        got = self.run_with("Display=3\n", way, planted)
        self.assertEqual(got["WAYLAND_DISPLAY"], "wayland-0")
        self.assertNotIn("DISPLAY", got)
        self.assertNotIn("XAUTHORITY", got)
        x11 = "Type=x11\nRemote=no\nActive=yes\nDisplay=:0\nUser=4242\n"
        self.assertEqual(self.run_with("Display=2\n", x11, planted)["DISPLAY"], ":0")
        self.assertIsNone(self.run_with("Display=2\n", x11.replace(":0", "evil.example:0"), planted))


    def test_without_logind_only_a_persons_terminal_uses_its_own_display(self):
        ran = []

        def zenity(argv, **kw):
            ran.append(argv)
            return mock.Mock(returncode=0, stdout="", stderr="")
        with mock.patch.object(sl, "_linux_screen_env", lambda: None), mock.patch.object(sl, "_tty", lambda f: True), \
                mock.patch.object(sl, "_zenity", lambda: "zenity"), mock.patch.object(sl, "run_quiet", zenity), \
                mock.patch.dict(os.environ, {"DISPLAY": ":5"}):
            with mock.patch.object(sl, "agent_here", lambda: ("codex", "the variable CODEX_HOME is set here")):
                self.assertIsNone(sl._ask_linux("Switch?", 5))               # an agent's terminal: no box
            self.assertEqual(ran, [])
            with mock.patch.object(sl, "agent_here", lambda: None):
                self.assertIs(sl._ask_linux("Switch?", 5), True)            # the person's own terminal
            self.assertEqual(len(ran), 1)


SOX = [("antigravity@schoolopex", "SchoolOpEx"), ("claude@schoolopex", None), ("SchoolOpEx", None),
       ("codex@schoolopex", "schoolopex")]


class Projects(Click):
    def history(self, rows):
        with open(os.path.join(self.home, "history.jsonl"), "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        sl._DASH_ROWS.clear()

    def seed(self):
        rows = []
        for i, (owner, project) in enumerate(SOX + [("a@tidepool", "Tidepool")]):
            rows.append(dict({"kind": "released", "time": ago(600 + i), "owner": owner, "job": "build",
                              "type": "build", "held_minutes": 3, "outcome": "ok"},
                             **({"project": project} if project else {})))
        self.history(rows)

    def grant(self):
        mine = self.session()
        self.box(say=True)
        self.assertEqual(self.ask(mine)[0], 200)
        return mine

    def test_one_project_whatever_its_owner_strings(self):
        self.seed()
        names = [p["name"] for p in self.call("/api/projects")[1]["projects"]]
        self.assertEqual(sorted(n.casefold() for n in names), ["schoolopex", "tidepool"])
        for owner, project in SOX:
            self.assertEqual(sl.project_key(sl.project_name({"owner": owner, "project": project})), "schoolopex")

    def test_a_change_needs_the_persons_yes_applies_to_every_owner_and_is_logged(self):
        self.seed()
        mine = self.session()
        self.assertEqual(self.call("/api/projects", {"project": "schoolopex", "level": "high"}, mine)[0], 403)
        mine = self.grant()
        code, got = self.call("/api/projects", {"project": "schoolopex", "level": "high"}, mine)
        self.assertEqual(code, 200, got)
        data = sl.load_priorities()["data"]
        self.assertEqual(list(data["projects"].values()), ["high"])
        for owner, project in SOX:
            lvl, src = sl.level_of({"owner": owner, "project": project, "job": "x"}, {"data": data})
            self.assertEqual(lvl, "high")
            self.assertIn("set by you", src)
            self.assertEqual(sl.person_level({"owner": owner, "project": project, "job": "x"}, {"data": data}),
                             "high")
        self.assertEqual(sl.level_of({"owner": "a@tidepool", "project": "Tidepool"}, {"data": data})[0], "normal")
        logged = [r for r in self.lines("history.jsonl") if r.get("kind") == "priority" or r.get("event") ==
                  "priority"]
        self.assertTrue(any(r.get("by") == "person" and "becomes high" in r.get("what", "") for r in logged))
        self.assertTrue(any("becomes high" in a.get("what", "") and a.get("by") == "the person"
                            for a in self.lines("audit.jsonl")))
        self.assertEqual(self.call("/api/projects", {"project": "SCHOOLOPEX", "level": "normal"}, mine)[0], 200)
        self.assertNotIn("projects", sl.load_priorities()["data"])
        self.assertEqual(self.call("/api/projects", {"project": "nothing here", "level": "high"}, mine)[0], 404)
        self.assertEqual(self.call("/api/projects", {"project": "Tidepool", "level": "huge"}, mine)[0], 400)

    def test_a_projects_level_changes_the_order(self):
        self.seed()
        q = [waiting("a@tidepool", "first", 900, project="Tidepool", waiting_on_purpose=False),
             waiting("claude@schoolopex", "second", 60, waiting_on_purpose=False)]
        before = [x[0]["job"] for x in sl.ranked(q, {"data": {}}, None, {})]
        pr = {"data": {"projects": {"SchoolOpEx": "urgent"}}}
        after = [x[0]["job"] for x in sl.ranked(q, pr, None, {})]
        self.assertEqual((before, after), (["first", "second"], ["second", "first"]))
        self.assertEqual(sl.LEVEL_WEIGHT[sl.level_of(q[1], pr)[0]], sl.LEVEL_WEIGHT["urgent"])
        self.board(queue=q)
        sl.save_priorities(pr["data"])
        w = {j["job"]: j for j in self.call("/api/status", session=self.session())[1]["waiting"]}
        self.assertEqual((w["second"]["project"].casefold(), w["second"]["project_level"]), ("schoolopex", "urgent"))
        self.assertIn("project", w["second"]["priority"])

    def test_the_cli_shows_projects_by_the_pages_names_and_refuses_an_agent(self):
        self.seed()
        sl.save_priorities({"projects": {"SchoolOpEx": "high"}})
        code, out = self.cli("priority", "show")
        self.assertEqual(code, 0, out)
        self.assertRegex(out, r"project\s+SchoolOpEx\s+high")
        self.assertRegex(out, r"project\s+Tidepool\s+normal")
        code, out = self.cli("priority", "set", "project", "Tidepool", "urgent", env={"CLAUDECODE": "1"})
        self.assertNotEqual(code, 0)
        self.assertEqual(sl.load_priorities()["data"]["projects"], {"SchoolOpEx": "high"})


if __name__ == "__main__":
    unittest.main()
