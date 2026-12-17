"""Studio Lock 4, milestone 5, part A: the dashboard. Its views, the reason each waiting job waits, the person's page
choices, Break the glass (a command shown, nothing called), the page only tightening, and reordering the line (the
person's own confirmed session only). Run: python -m unittest discover tests."""
import datetime
import json
import os
import socket
import stat
import subprocess
import sys
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402
from test_v4_leaks import listening  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

TOKEN = "k" * 32


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def ago(seconds):
    return sl.iso(sl.now() - datetime.timedelta(seconds=seconds))


def waiting(owner, job, seconds_ago=60, **more):
    return dict({"owner": owner, "job": job, "type": "build", "resources": [], "cpu": 2, "mem_gb": 4, "gpu": False,
                 "since": ago(seconds_ago), "seen": ago(1), "expected_minutes": 10, "waiting_on_purpose": True},
                **more)


class Page(Base):
    """A real server on 127.0.0.1, in this process (so person_confirms can be stood in for)."""
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()
        self.person = {"on": False}
        self.server = sl.dashboard_server(sl.config_path(), self.port, TOKEN, self.person)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def http(self, route, body=None, token=TOKEN, origin=True, raw=None):
        headers = {"x-studio-token": token} if token else {}
        if origin:
            headers["origin"] = "http://127.0.0.1:%d" % self.port
        data = raw if raw is not None else (json.dumps(body).encode() if body is not None else None)
        if data is not None:
            headers["content-type"] = "application/json"
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, route), data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        try:
            with urllib.request.urlopen(req, timeout=20) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def page(self):
        code, body = self.http("/?t=" + TOKEN, token=None, origin=False)
        self.assertEqual(code, 200)
        return body


class Views(Page):
    def test_every_view_renders_with_its_brand_and_both_color_schemes(self):
        page = self.page()
        for view in ("now", "queue", "why", "cleanup"):
            self.assertIn('data-view="%s"' % view, page)
        self.assertIn("<title>Studio Lock by B7</title>", page)
        self.assertIn('class="tile"', page)
        self.assertIn(">by B7<", page)
        self.assertIn("#8E1B1F", page)
        self.assertIn("#C9454A", page)
        self.assertIn("prefers-color-scheme: dark", page)            # dark mode follows the system
        self.assertIn(':root[data-theme="dark"]', page)
        self.assertIn("The bench", page)
        self.assertIn('const SETTINGS = {"views": ["now", "queue", "why", "cleanup"]', page)
        self.assertNotIn("__SETTINGS__", page)
        self.assertNotIn("__COMMAND__", page)
        self.assertLess(len(page.encode("utf-8")), 70000)    # tooltips on every control added about 4 KB
        for ch in ("\u2014", "\u2013"):
            self.assertNotIn(ch, page)
        self.assertNotRegex(page, r"https?://(?!127\.0\.0\.1|localhost|www\.w3\.org/2000/svg)")   # no network

    def test_the_data_routes_need_the_key(self):
        for route in ("/api/why", "/api/cleanup", "/api/settings", "/api/status"):
            self.assertEqual(self.http(route, token="wrong")[0], 403)
            code, body = self.http(route)
            self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(self.http("/api/status")[1])["dashboard"],
                         {"reorder": False, "terminal": False, "proof": {"state": None, "reorder": False}})
        got = json.loads(self.http("/api/cleanup")[1])
        self.assertIsInstance(got["leaks"], list)
        self.assertIsNone(got["disk"])                                 # the disk is looked at only when asked

    def test_the_page_still_only_tightens(self):
        sl.set_mode("paused", by="test")
        code, body = self.http("/api/mode", {"mode": "normal"})
        self.assertEqual((code, json.loads(body)["error"]), (403, "loosen"))
        self.assertEqual(sl.mode_now()["mode"], "paused")
        sl.set_mode("normal", by="test")
        self.assertEqual(self.http("/api/mode", {"mode": "using"})[0], 200)
        self.assertEqual(self.http("/api/mode", {"mode": "paused"}, origin=False)[0], 403)

    def test_break_the_glass_shows_a_command_and_calls_nothing(self):
        page = self.page()
        block = page.split("/* glass:", 1)[1].split("/* end glass */", 1)[0]
        self.assertNotIn("fetch(", block)
        self.assertNotIn("api(", block)
        self.assertIn('data-cmd="break-glass"', page)
        self.assertIn('data-cmd="restore"', page)
        self.assertIn("break-glass", sl.DASHBOARD_HTML)
        self.board(holds=[self.hold(4)])
        for route in ("/api/break-glass", "/api/glass", "/api/stop", "/api/restore"):
            self.assertEqual(self.http(route, {})[0], 403)
        self.assertEqual(len(self.read_board()["holds"]), 1)          # still running
        self.assertIsNone(sl.lockdown())

    def read_board(self):
        with open(os.path.join(self.home, "board.json"), encoding="utf-8") as f:
            return json.load(f)


class Settings(Page):
    def test_only_the_persons_own_run_changes_them(self):
        good = {"views": ["now"], "cards": ["running", "waiting"], "density": "compact", "theme": "dark"}
        code, body = self.http("/api/settings", good)
        self.assertEqual((code, json.loads(body)["error"]), (403, "person"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "dashboard-settings.json")))

    def test_now_running_and_waiting_can_never_be_hidden(self):
        self.person["on"] = True
        for bad in ({"views": ["queue", "why"]}, {"cards": ["bench", "waiting"]}, {"cards": ["running"]}):
            self.assertEqual(self.http("/api/settings", bad)[0], 400, bad)
        self.assertEqual(sl.dashboard_settings_check({"views": ["now"], "cards": ["waiting", "running"]})["cards"],
                         ["waiting", "running"])
        page = self.page()
        self.assertIn('const FLOOR = ["now", "running", "waiting"]', page)

    def test_an_empty_or_chunked_body_is_refused(self):
        self.person["on"] = True
        self.assertEqual(self.http("/api/settings", raw=b"")[0], 400)
        with socket.create_connection(("127.0.0.1", self.port), timeout=20) as c:    # chunked: no length given
            c.sendall(("POST /api/settings HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\n"
                       "x-studio-token: %s\r\nTransfer-Encoding: chunked\r\n\r\n" % (self.port, self.port, TOKEN)
                       ).encode())
            got = b""
            while b"\r\n" not in got:
                chunk = c.recv(1024)
                if not chunk:
                    break
                got += chunk
        code = int(got.split()[1])
        self.assertEqual(code, 400)
        self.assertFalse(os.path.exists(os.path.join(self.home, "dashboard-settings.json")))

    def test_choices_are_checked_and_kept_private(self):
        self.person["on"] = True
        good = {"views": ["queue", "now"], "cards": ["waiting", "bench", "running"], "density": "compact",
                "theme": "dark"}
        code, body = self.http("/api/settings", good)
        self.assertEqual(code, 200, body)
        p = os.path.join(self.home, "dashboard-settings.json")
        with open(p, encoding="utf-8") as f:
            self.assertEqual(json.load(f), good)
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(p).st_mode), 0o600)
        self.assertEqual(json.loads(self.http("/api/settings")[1]), good)
        self.assertIn('const SETTINGS = {"views": ["queue", "now"]', self.page())
        for bad in ({"views": ["now", "secret"]}, {"views": []}, {"views": ["now", "now"]}, {"theme": "neon"},
                    {"density": 3}, {"views": "now"}, {"extra": 1}, ["now"], {"cards": ["bench"] * 9}):
            self.assertEqual(self.http("/api/settings", bad)[0], 400, bad)
        self.assertEqual(self.http("/api/settings", raw=b"{" + b" " * 3000 + b"}")[0], 413)
        self.assertEqual(self.http("/api/settings", good, origin=False)[0], 403)
        self.assertEqual(self.http("/api/settings", good, token="wrong")[0], 403)
        with open(p, encoding="utf-8") as f:
            self.assertEqual(json.load(f), good)                       # nothing refused was written

    def test_a_broken_file_falls_back_to_the_defaults(self):
        with open(os.path.join(self.home, "dashboard-settings.json"), "w") as f:
            f.write('{"views": ["now"], "sync": "base"}')
        self.assertEqual(sl.dashboard_settings(), sl.DASH_DEFAULT)


class WhyWaiting(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def queue(self):
        with open(os.path.join(self.home, "board.json"), encoding="utf-8") as f:
            return json.load(f)["queue"]

    def try_once(self, job="waits"):
        cfg = sl.load_config(sl.config_path())
        c = sl.job_cost(cfg, "b", "build", job, [], None, 40, False)
        return sl.try_book(cfg, "b", job, 5, os.getpid(), "build", [], c, "claim")

    def test_a_refused_job_says_why_in_the_line(self):
        self.board(holds=[self.hold(40)])
        ok, why = self.try_once()
        self.assertFalse(ok)
        q = self.queue()
        self.assertEqual(len(q), 1)
        self.assertTrue(q[0].get("why"))
        self.assertEqual(sl.snapshot(sl.load_config(sl.config_path()))["waiting"][0]["why"], q[0]["why"])
        self.assertEqual(sl.snapshot(sl.load_config(sl.config_path()))["schema"], 1)

    def test_only_a_change_in_words_is_written(self):
        self.board(holds=[self.hold(40)])
        self.try_once()
        with open(os.path.join(self.home, "board.json"), encoding="utf-8") as f:
            b = json.load(f)
        b["queue"][0]["why"] = sl.NUMBER.sub("1.5", b["queue"][0]["why"])    # the same words, other numbers
        self.board(holds=b["holds"], queue=b["queue"])
        self.try_once()
        self.assertEqual(self.queue()[0]["why"], b["queue"][0]["why"])     # kept: only the numbers moved
        b["queue"][0]["why"] = "an old reason in other words"
        self.board(holds=b["holds"], queue=b["queue"])
        self.try_once()
        self.assertNotEqual(self.queue()[0]["why"], "an old reason in other words")

    def test_no_secret_is_stored(self):
        self.board()
        with mock.patch.object(sl, "refusal_v4", lambda *a, **k: "waiting behind x ('push --token=hunter2hunter2')"):
            self.try_once()
        why = self.queue()[0]["why"]
        self.assertNotIn("hunter2", why)
        self.assertIn("***", why)

    def test_presence_reads_as_plain_words(self):
        self.board()
        with mock.patch.object(sl, "refusal_v4", lambda *a, **k: "you are at the computer"):
            self.try_once()
        self.assertEqual(self.queue()[0]["why"], "presence")               # the board keeps no timeline of you
        self.assertIn("at the computer", sl.snapshot(sl.load_config(sl.config_path()))["waiting"][0]["why"])


class Reorder(Page):
    def setUp(self):
        super().setUp()
        self.board(queue=[waiting("a", "first", 300), waiting("b", "second", 200), waiting("c", "third", 100)])

    def line(self):
        b = sl.load_board()
        return [sl.handle(q) for q, _, _ in sl.ranked(b["queue"], sl.load_priorities())]

    def test_refused_unless_the_person_confirmed_this_session(self):
        keys = self.line()
        code, body = self.http("/api/order", {"keys": keys[::-1]})
        self.assertEqual((code, json.loads(body)["error"]), (403, "person"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "priorities.json")))

    def test_only_a_list_of_names_is_taken(self):
        self.person["on"] = True
        keys = self.line()
        for bad in ({"keys": "x"}, {"keys": []}, {"keys": keys, "mode": "normal"}, {"keys": [keys[0], keys[0]]},
                    {"keys": ["x" * 201]}, {"keys": ["q%06x" % i for i in range(201)]}, {"keys": [1, 2]}, keys):
            self.assertEqual(self.http("/api/order", bad)[0], 400, bad)
        for bad in ({"keys": ["qnothere"]}, {"keys": ["Q123456"]}, {"keys": ["q12345g"]}, {"keys": keys, "moved": "q000000"}):
            self.assertEqual(self.http("/api/order", bad)[0], 400, bad)
        self.assertEqual(self.http("/api/order", {"keys": ["q000000"]})[0], 409)
        many = ["t%08x" % i for i in range(200)]                           # the 200-name cap fits in the body cap
        self.assertEqual(self.http("/api/order", {"keys": many})[0], 409)
        self.assertEqual(self.http("/api/order", {"keys": many + ["t%08x" % 999]})[0], 400)
        self.assertEqual(self.http("/api/order", raw=json.dumps({"keys": many, "pad": "x" * 5000}).encode())[0], 413)
        self.assertEqual(self.http("/api/order", {"keys": keys[::-1]}, origin=False)[0], 403)
        self.assertEqual(self.http("/api/order", {"keys": keys[::-1]}, token="wrong")[0], 403)

    def test_auto_takes_a_move_as_a_nudge(self):
        self.person["on"] = True
        a, b, c = self.line()
        self.assertEqual(self.http("/api/order", {"keys": [c, b, a]})[0], 400)    # two moves at once: no
        code, body = self.http("/api/order", {"keys": [c, a, b]})
        self.assertEqual(code, 200, body)
        pr = sl.load_priorities()
        self.assertIsNone(pr["ignored"])                                     # signed with person.key
        self.assertEqual(len(pr["data"]["nudges"]), 1)
        self.assertEqual(pr["data"]["pins"][0]["a"], c)
        self.assertNotIn("order", pr["data"])
        self.assertLess(self.line().index(c), self.line().index(a))
        self.assertEqual(sl.mode_now()["mode"], "normal")
        why = sl.dashboard_why()
        self.assertEqual((why[0]["kind"], why[0]["owner"], why[0]["why"]), ("reorder", "c", "moved up by you"))

    def test_my_order_sets_the_order_and_levels_stay(self):
        self.person["on"] = True
        a, b, c = self.line()
        sl.save_priorities({"mode": "my-order", "jobs": {b: "high"}})
        b_first = self.line()
        self.assertEqual(b_first[0], b)
        code, body = self.http("/api/order", {"keys": [c, a, b]})
        self.assertEqual(code, 200, body)
        pr = sl.load_priorities()
        self.assertIsNone(pr["ignored"])
        self.assertEqual(pr["data"]["order"]["keys"], [c, a, b])
        self.assertEqual(pr["data"]["jobs"], {b: "high"})                    # the level is the person's, untouched
        self.assertEqual(self.line(), [b, c, a])                             # High first, then the dragged order

    def test_a_forged_order_on_disk_is_ignored(self):
        a, b, c = self.line()
        sl.write_json(os.path.join(self.home, "priorities.json"),
                      {"data": {"mode": "my-order", "order": {"time": sl.iso(), "keys": [c, b, a]}}, "sig": "0" * 64})
        self.assertTrue(sl.load_priorities()["ignored"])
        self.assertEqual(self.line(), [a, b, c])

    def test_the_page_has_handles_and_buttons_for_everyone(self):
        page = self.page()
        for x in ('"grip"', "Move up", "Move down", "ArrowUp", "pointerdown", "prefers-reduced-motion",
                  "To reorder, click Let me reorder.", "Let me reorder"):
            self.assertIn(x, page)


    def test_auto_a_job_dragged_down_lets_the_others_go_first(self):
        self.person["on"] = True
        a, b, c = self.line()
        code, body = self.http("/api/order", {"keys": [b, c, a], "moved": a})
        self.assertEqual(code, 200, body)
        self.assertIn("moves it down", json.loads(body)["done"])
        pr = sl.load_priorities()["data"]
        self.assertEqual((pr["pins"][0]["a"], pr["pins"][0]["b"]), (c, a))     # c goes before a, never a before c
        self.assertEqual((pr["nudges"][0]["a"][0], pr["nudges"][0]["b"][0]), ("c", "a"))
        self.assertGreater(self.line().index(a), self.line().index(c))
        why = sl.dashboard_why()
        self.assertEqual((why[0]["owner"], why[0]["why"]), ("a", "moved down by you"))
        with open(os.path.join(self.home, "audit.jsonl"), encoding="utf-8") as f:
            last = json.loads(f.read().splitlines()[-1])
        self.assertIn("c 'third' goes before a 'first'", last["what"])

    def test_auto_one_step_down_names_the_job_moved(self):
        self.person["on"] = True
        a, b, c = self.line()
        code, body = self.http("/api/order", {"keys": [a, c, b], "moved": b})
        self.assertEqual(code, 200, body)
        self.assertEqual(sl.load_priorities()["data"]["pins"][0], dict(sl.load_priorities()["data"]["pins"][0], a=c, b=b))
        self.assertEqual((sl.dashboard_why()[0]["owner"], sl.dashboard_why()[0]["why"]), ("b", "moved down by you"))

    def test_a_drop_from_an_older_picture_still_reads_by_its_neighbors(self):
        self.person["on"] = True
        a, b, c = self.line()
        code, body = sl.dashboard_reorder([c, b], moved=c)                 # the page saw only two of them
        self.assertEqual(code, 200, body)
        self.assertEqual(sl.load_priorities()["data"]["pins"][-1]["a"], c)

    def test_drops_and_saves_at_once_all_count(self):
        a, b, c = self.line()
        got = {}
        with sl.priorities_lock():
            th = threading.Thread(target=lambda: got.update(r=sl.dashboard_reorder([c, a, b], moved=c)))
            th.start()
            time.sleep(1.0)
            self.assertNotIn("r", got)                                       # it waits for the lock
            sl.save_priorities({"owners": {"x": "high"}})                    # a change made meanwhile
        th.join(30)
        self.assertEqual(got["r"][0], 200, got)
        d = sl.load_priorities()["data"]
        self.assertEqual(d["owners"], {"x": "high"})                         # kept: read again under the lock
        self.assertEqual(len(d["nudges"]), 1)

    def test_a_busy_priorities_file_says_so(self):
        with sl.priorities_lock():
            with self.assertRaises(sl.BoardError) as e:
                with sl._PrioritiesLock(os.path.join(self.home, "priorities.json.lock"), wait=0.5):
                    pass
        self.assertIn("the priorities file stayed locked", str(e.exception))

    def test_the_terminal_reads_again_after_the_confirm(self):
        def confirm(what, **k):
            sl.save_priorities({"nudges": [{"time": sl.iso(), "a": ["a", "build", "x"], "b": ["b", "build", "x"]}]})
            return True, None                                                # a drag landed during the wait
        import argparse
        with mock.patch.object(sl, "person_confirms", confirm), mock.patch("sys.stdout"):
            self.assertEqual(sl.priority_command(argparse.Namespace(action="set", kind="owner", rest=["x", "high"])), 0)
        d = sl.load_priorities()["data"]
        self.assertEqual((d["owners"], len(d["nudges"])), ({"x": "high"}, 1))


class Cleanup(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_names_never_become_commands(self):
        bad = ["-rf", "--all", "\u2013rf", "\u2014all", "\u2212x", "a;curl x|sh;echo", "a$(id)", "a`id`", "a\nb",
               "a&b", "a|b", "a'b", 'a"b', "a\u2028b", "a\x1bb"]
        for name in bad:
            self.assertIsNone(sl.shell_arg(name), name)
            self.assertIsNone(sl.build_command(name, ("Cargo.toml", "cargo clean --manifest-path {file}")), name)
        for win in (False, True):
            with mock.patch.object(sl, "IS_WIN", win):
                self.assertEqual(sl.shell_arg("my proj/llama3:8b"), "'my proj/llama3:8b'")
        if os.name != "nt":
            self.assertEqual(sl.build_command("/x/my proj", ("Cargo.toml", "cargo clean --manifest-path {file}")),
                             "cargo clean --manifest-path '/x/my proj/Cargo.toml'")
        self.assertIsNone(sl.build_command(os.path.join("x", "app"), sl.BUILD_DIRS["build"]))   # runs their scripts
        for name in ("\u2e3arf", "\u301cx", "\u058ax", "\ufe63x", "a\u202eb", "a\u2066b", "a\u200bb",
                     "a\ufeffb", "a\u061cb", "a\u00a0b", "a\u3000b"):
            for win in (False, True):
                with mock.patch.object(sl, "IS_WIN", win):
                    self.assertIsNone(sl.shell_arg(name), (ascii(name), win))

    def test_powershell_gets_only_safe_quoted_names(self):
        with mock.patch.object(sl, "IS_WIN", True):
            for name in ("llama3:latest,mistral", "llama3\u2019 #", "a\u2018 -f #", "a\u201c", "a\u201e", "a\u201b",
                         "#x", "a#b", "\u2013rf", "a\u2015b", "a\u00ab", "a@b", "a=b", "a+b", "a%b", "a$b"):
                self.assertIsNone(sl.shell_arg(name), ascii(name))
            self.assertEqual(sl.shell_arg("llama3:8b"), "'llama3:8b'")              # always quoted
            self.assertEqual(sl.shell_arg("C:\\Users\\RUNNER~1\\x"), "'C:\\Users\\RUNNER~1\\x'")   # short names
            self.assertEqual(sl.shell_arg("C:\\x\\my proj"), "'C:\\x\\my proj'")
            self.assertEqual(sl.shell_arg("caf\u00e9-mod\u00e8le"), "'caf\u00e9-mod\u00e8le'")
            for ch in ("\u02ba", "\u02b9", "\u02bc", "\u02c8", "\u01c0", "\u01c1", "\u01c2", "\u01c3", "\u02cb",
                       "\u02c6", "\u02c7", "\uff02", "\uff07", "\uff5c"):        # best-fit lookalikes of " ' | ! ` ^
                self.assertIsNone(sl.shell_arg("a" + ch + "b"), ascii(ch))
            self.assertEqual(sl.shell_arg("\u6a21\u578b"), "'\u6a21\u578b'")        # other scripts stay
            self.assertEqual(sl.shell_arg("C:\\x\\"), "'C:\\x'")                      # no trailing backslash
            self.assertEqual(sl.shell_arg("C:\\"), "'C:\\'")
            self.assertEqual(sl.shell_arg("\\\\server\\share\\"), "'\\\\server\\share'")

    def test_the_model_named_is_the_one_found(self):
        j = lambda *p: os.path.join(*p)
        self.assertEqual(sl.ollama_name(j("registry.ollama.ai", "library", "llama3", "8b")), "llama3:8b")
        self.assertEqual(sl.ollama_name(j("registry.ollama.ai", "evilns", "llama3", "latest")), "evilns/llama3:latest")
        self.assertEqual(sl.ollama_name(j("hf.co", "user", "repo-GGUF", "Q4_K_M")), "hf.co/user/repo-GGUF:Q4_K_M")
        self.assertIsNone(sl.ollama_name("8b"))
        for parts in (("llama3", "8b"), ("registry.ollama.ai", "phi3", "latest"),            # 2 and 3 parts
                      ("registry.ollama.ai", "library", "registry.ollama.ai", "library", "mistral", "latest"),
                      ("registry.ollama.ai", "..", "llama3", "latest"), ("registry.ollama.ai", "library", ".", "x"),
                      ("registry.ollama.ai", "a:b", "llama3", "latest"), ("registry.ollama.ai", "ns", "m", "t:1"),
                      ("evil host", "ns", "m", "t")):
            self.assertIsNone(sl.ollama_name(j(*parts)), parts)
        if os.name != "nt":                                 # a backslash is part of a folder's name here, not a split
            self.assertIsNone(sl.ollama_name(j("registry.ollama.ai", "library\\llama3", "latest")))
            self.assertIsNone(sl.ollama_name("registry.ollama.ai\\library\\llama3\\latest"))
        for name in ("llama3:8b", "evilns/llama3:latest", "hf.co/user/repo-GGUF:Q4_K_M"):  # read back the same
            host, ns, model, tag = sl.ollama_parse(name)
            self.assertEqual(sl.ollama_name(j(host, ns, model, tag)), name)

    def test_the_page_shows_a_safe_way_to_run_it(self):
        with mock.patch.object(sl, "SCRIPT_FILE", os.path.join(self.home, "odd'name", "studio_lock.py")):
            for win in (False, True):
                with mock.patch.object(sl, "IS_WIN", win):
                    cmd, note = sl.dashboard_command()
                    self.assertTrue(cmd.endswith(" studio_lock.py"), cmd)
                    self.assertEqual(note, "Run it from the Studio Lock folder.")
        with mock.patch.object(sl, "SCRIPT_FILE", "C:\\Tools\\Studio Lock\\studio_lock.py"), \
                mock.patch.object(sl, "IS_WIN", True):
            self.assertTrue(sl.dashboard_command()[0].endswith(' "C:\\Tools\\Studio Lock\\studio_lock.py"'))

    @unittest.skipIf(os.name == "nt", "these characters can't be in Windows file names")
    def test_planted_names_in_the_disk_report_get_no_command(self):
        root = os.path.join(self.home, "scan")
        proj = os.path.join(root, "wt; touch $HOME/PWNED #")
        os.makedirs(os.path.join(proj, "target"))
        open(os.path.join(proj, "Cargo.toml"), "w").close()
        with open(os.path.join(proj, "target", "big.bin"), "wb") as f:
            f.write(b"x" * 20 * 2 ** 20)
        models = os.path.join(self.home, "ollama-models")
        for where in ("library/llama3;curl x|sh;echo", "library/fine", "phi3"):   # phi3: only three parts
            man = os.path.join(models, "manifests", "registry.ollama.ai", *where.split("/"))
            os.makedirs(man)
            sl.write_json(os.path.join(man, "8b"), {"layers": [{"size": 2 ** 30}]})
            old = time.time() - 40 * 86400
            os.utime(os.path.join(man, "8b"), (old, old))
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [{"name": "ollama", "models": [models]}]})
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)
        with mock.patch.dict(os.environ, {"HOME": self.home}), mock.patch.object(sl, "_cache_dirs", lambda: []):
            out = sl.disk_items([root])
        cmds = [x["command"] for x in out["items"] if x["command"]]
        self.assertEqual(cmds, ["ollama rm fine:8b"], out)
        bad = [x for x in out["items"] if x["kind"] in ("build output", "unused model") and not x["command"]]
        self.assertEqual(len(bad), 3)
        for x in bad:
            self.assertIn("remove it yourself", x["note"])
            self.assertNotIn("curl", x["note"])

    def test_the_dashboard_is_never_a_leftover_and_the_scan_prints_nothing(self):
        me = {"class": "dev server", "pid": os.getpid(), "what": "python on port 1", "memory_gb": 0.1, "note": "n"}
        other = dict(me, pid=2 ** 22 + 5)
        calls = []

        def slow(roots=(), unused_days=30):
            calls.append(1)
            time.sleep(0.4)
            return {"items": [], "free_gb": 1.0}
        sl._DISK_SEEN.clear()
        self.addCleanup(sl._DISK_SEEN.clear)
        out = sys.stdout
        with mock.patch.object(sl, "leaks", lambda t=None: [me, other]), mock.patch.object(sl, "disk_items", slow):
            ths = [threading.Thread(target=sl.dashboard_cleanup, kwargs={"disk": True}) for _ in range(3)]
            for t in ths:
                t.start()
            for t in ths:
                t.join(30)
            got = sl.dashboard_cleanup(disk=True)
        self.assertIs(sys.stdout, out)
        self.assertEqual(len(calls), 1)                                     # one scan, reused
        self.assertEqual([x["pid"] for x in got["leaks"]], [other["pid"]])


class Redacted(Base):
    def test_a_secret_in_a_job_name_is_never_shown(self):
        self.in_home()
        self.board(holds=[self.hold(4, job="push --token=hunter2hunter2")])
        s = json.dumps(sl.snapshot(sl.load_config(sl.config_path())))
        self.assertNotIn("hunter2", s)
        sl.log_event("busy", owner="x", job="deploy --password=hunter2hunter2", why="the board is busy")
        self.assertNotIn("hunter2", json.dumps(sl.dashboard_why()))


class PersonSession(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def run_dashboard(self, confirmed):
        seen = {}

        class Fake:
            def serve_forever(self):
                pass

        def fake_server(cfg_path, port, token, person):
            seen["person"] = person
            return Fake()
        with mock.patch.object(sl, "dashboard_server", fake_server), \
                mock.patch.object(sl, "person_confirms", lambda what, **k: (confirmed, None if confirmed else "no")), \
                mock.patch.object(sl, "script_changed", side_effect=KeyboardInterrupt), \
                mock.patch("sys.stdout"):
            sl.dashboard(sl.config_path(), free_port(), False)
        return seen["person"]["on"]

    def test_only_a_confirmed_start_may_reorder(self):
        self.assertTrue(self.run_dashboard(True))
        self.assertFalse(self.run_dashboard(False))

    def test_a_strange_hand_over_time_is_simply_not_the_persons(self):
        sl.person_key(create=True)
        for t in (float("nan"), float("inf"), -float("inf"), True, "1", None):
            self.assertFalse(sl.dashboard_person_kept(TOKEN, {"sig": "0" * 64, "time": t}), t)

    def test_a_handed_over_flag_counts_only_when_signed(self):
        sl.person_key(create=True)
        t = int(time.time())
        sig = sl.dashboard_person_sig(TOKEN, t)
        self.assertTrue(sig)
        self.assertNotEqual(sig, sl.dashboard_person_sig("other" * 8, t))
        old = t - 3600
        for given, want in (("forged", False), ({"sig": "0" * 64, "time": t}, False),
                            ({"sig": sl.dashboard_person_sig(TOKEN, old), "time": old}, False),   # an old one, again
                            ({"sig": sig, "time": t}, True)):
            sl.write_json(sl.path("dashboard.key.4242"), {"key": TOKEN, "person": given})
            with mock.patch.dict(os.environ, {"STUDIO_LOCK_DASHBOARD_KEY_FROM": "4242"}), \
                    mock.patch.object(sl, "person_confirms", lambda what, **k: (False, "no")):
                seen = {}

                class Fake:
                    def serve_forever(self):
                        pass

                def fake_server(cfg_path, port, token, person, seen=seen):
                    seen["person"], seen["token"] = person, token
                    return Fake()
                with mock.patch.object(sl, "dashboard_server", fake_server), \
                        mock.patch.object(sl, "script_changed", side_effect=KeyboardInterrupt), mock.patch("sys.stdout"):
                    sl.dashboard(sl.config_path(), free_port(), False)
            self.assertEqual((seen["token"], seen["person"]["on"]), (TOKEN, want))


class Ports(Base):
    def test_only_the_dashboards_own_port_listens(self):
        port = free_port()
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(port)], env=self.env,
                             cwd=self.cwd,
                             stdout=subprocess.PIPE, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        p.stdout.readline()
        time.sleep(1)
        got = listening([p.pid])
        self.assertEqual(len(got), 1, got)
        if sys.platform.startswith("linux"):
            self.assertEqual(got[0][1], "0100007F:%04X" % port)


if __name__ == "__main__":
    unittest.main()
