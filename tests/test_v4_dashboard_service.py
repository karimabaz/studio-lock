"""Studio Lock 4: the dashboard with no window to keep open. `dashboard` returns at once and the page lives in the
service or a small background page process, reused only after checking it is Studio Lock's own (its exact arguments,
and its key); `dashboard --open` always starts a fresh page of its own; reordering needs the person's reorder launch,
whose console serves the page itself: only the first load gets two words, any other load before the answer stops
everything, and the words typed at that console grant that one page; background processes run isolated (-I -S) with
an environment Studio Lock builds; logs never follow links, hard links or block on pipes; the two shortcuts and their
undo on each system; the service starting on the first claim, for this login only and only on the person's own
files; Break the glass never happens from the page; and the page's tooltips.
Run: python -m unittest discover tests."""
import json
import os
import re
import socket
import stat
import subprocess
import sys
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

TOKEN = "k" * 32


def free_port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def kill(pid):
    if not pid:
        return
    try:
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(pid)], capture_output=True)
        else:
            os.kill(pid, 9)
    except OSError:
        pass


def wait_for(fn, seconds=30.0):
    end = time.time() + seconds
    while time.time() < end:
        got = fn()
        if got:
            return got
        time.sleep(0.2)
    return fn()


class Http:
    def http(self, route, body=None, token=TOKEN, session=None, origin=True, port=None):
        port = port or self.port
        headers = {"x-studio-token": token} if token else {}
        if session:
            headers["x-studio-session"] = session
        if origin:
            headers["origin"] = "http://127.0.0.1:%d" % port
        data = json.dumps(body).encode() if body is not None else None
        if data is not None:
            headers["content-type"] = "application/json"
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (port, route), data=data, headers=headers,
                                     method="POST" if data is not None else "GET")
        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        try:
            with opener.open(req, timeout=20) as r:
                return r.status, r.read().decode("utf-8")
        except urllib.error.HTTPError as e:
            return e.code, e.read().decode("utf-8")

    def session(self, token=TOKEN):
        code, page = self.http("/?t=" + token, token=None, origin=False)
        self.assertEqual(code, 200)
        return re.search(r'SESSION = "([A-Za-z0-9_-]+)"', page).group(1)



def kill_launches(home):
    d = sl._read_json(os.path.join(home, sl.DASH_LAUNCH)) or {}
    for x in d.get("pages") or []:
        kill(x.get("pid"))
    kill((sl._read_json(os.path.join(home, sl.DASH_PAGE)) or {}).get("pid"))


def fake_page_server(port):
    """A program that answers like a page (/api/alive) but isn't Studio Lock: (process, hits file)."""
    hits = tempfile.mktemp()
    code = ("import http.server, sys\n"
            "class H(http.server.BaseHTTPRequestHandler):\n"
            "    def log_message(self, *a): pass\n"
            "    def do_GET(self):\n"
            "        open(sys.argv[2], 'a').write('x')\n"
            "        b = b'{\"ok\": true, \"grant\": false}'\n"
            "        self.send_response(200); self.send_header('content-length', str(len(b))); self.end_headers()\n"
            "        self.wfile.write(b)\n"
            "http.server.HTTPServer(('127.0.0.1', int(sys.argv[1])), H).serve_forever()\n")
    p = subprocess.Popen([sys.executable, "-c", code, str(port), hits])
    wait_for(lambda: socket.socket().connect_ex(("127.0.0.1", port)) == 0, 20)
    return p, hits


class Background(Base, Http):
    """`dashboard` as an agent (or another dashboard) runs it: a background page, reused only when verified."""
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.env["STUDIO_LOCK_DASH_IDLE"] = "600"
        self.addCleanup(kill_launches, self.home)

    def page_record(self):
        return sl._read_json(os.path.join(self.home, sl.DASH_PAGE))

    def why(self):
        """What the process check saw, for a failure's message."""
        d = self.page_record() or {}
        self.in_home()
        argv = sl.process_argv(d.get("pid")) if d.get("pid") else None
        got = sl.split_argv(argv or [])
        return "\nrecord %r\nargv %r\nsplit %r\nown %r\npython ok %r\ntcp %r" % (
            {k: v for k, v in d.items() if k != "key"}, argv, got, sl.own_script(),
            got and sl.python_of_this_install(got[0]), d.get("pid") and sl.tcp_info({d["pid"]}))

    def test_dashboard_returns_at_once_and_a_second_call_reuses_the_page(self):
        t0 = time.time()
        code, out = self.cli("dashboard", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 0, out + self.why())
        self.assertLess(time.time() - t0, 45)
        key = re.search(r"\?t=([\w-]+)", out).group(1)
        d = self.page_record()
        self.assertEqual((d["key"], d["port"], d["by"]), (key, self.port, "page"))
        self.assertTrue(sl.pid_alive(d["pid"]))         # the page lives on in its own process
        code, body = self.http("/api/alive", token=key)
        self.assertEqual((code, json.loads(body)), (200, {"ok": True, "pid": d["pid"], "grant": False}))
        code, out2 = self.cli("dashboard", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 0, out2)
        self.assertIn("already open", out2)
        self.assertEqual(self.page_record()["pid"], d["pid"])

    def test_the_key_is_in_a_private_file_only_and_the_page_runs_isolated(self):
        code, out = self.cli("dashboard", "--port", str(self.port), timeout=60,
                             env={"PYTHONPATH": "/nowhere", "STUDIO_LOCK_CONFIG": os.path.join(self.home, "x.json")})
        self.assertEqual(code, 0, out)
        d = self.page_record()
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.home, sl.DASH_PAGE)).st_mode), 0o600)
        if sys.platform.startswith("linux"):
            with open("/proc/%d/cmdline" % d["pid"], "rb") as f:
                cmd = f.read().split(b"\0")
            self.assertIn(b"-I", cmd)
            self.assertIn(b"-S", cmd)
            with open("/proc/%d/environ" % d["pid"], "rb") as f:
                env = dict(x.split(b"=", 1) for x in f.read().split(b"\0") if b"=" in x)
            for k in (b"PYTHONPATH", b"STUDIO_LOCK_CONFIG", b"DISPLAY", b"CLAUDECODE"):
                self.assertNotIn(k, env)
            self.assertEqual(env[b"PATH"], b":".join(x.encode() for x in sl.SYSTEM_PATH))
            for part in (b"".join(cmd), b"".join(env.values())):
                self.assertNotIn(d["key"].encode(), part)
        with open(os.path.join(self.home, sl.DASH_LOG), encoding="utf-8") as f:
            self.assertNotIn(d["key"], f.read())

    def test_an_agent_process_holding_the_key_file_cannot_reorder(self):
        code, out = self.cli("dashboard", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 0, out)
        agent = ("import json, sys, urllib.request, urllib.error\n"
                 "d = json.load(open(sys.argv[1]))\n"
                 "o = urllib.request.build_opener(urllib.request.ProxyHandler({}))\n"
                 "base = 'http://127.0.0.1:%d' % d['port']\n"
                 "page = o.open(base + '/?t=' + d['key']).read().decode()\n"
                 "sid = page.split('SESSION = \"', 1)[1].split('\"', 1)[0]\n"
                 "codes = []\n"
                 "def post(route, body, h):\n"
                 "    r = urllib.request.Request(base + route, data=json.dumps(body).encode(), method='POST',\n"
                 "        headers=dict({'x-studio-token': d['key'], 'origin': base, 'content-type': 'application/json'}, **h))\n"
                 "    try:\n"
                 "        return o.open(r).status\n"
                 "    except urllib.error.HTTPError as e:\n"
                 "        return e.code\n"
                 "for h in ({}, {'x-studio-session': sid}):\n"
                 "    for route, body in (('/api/order', {'keys': ['q000000']}), ('/api/settings', {'density': 'compact'}),\n"
                 "                        ('/api/person/ask', {}), ('/api/launch', {'code': 'c' * 32})):\n"
                 "        codes.append(post(route, body, h))\n"
                 "print(json.dumps(codes))\n")
        p = subprocess.run([sys.executable, "-c", agent, os.path.join(self.home, sl.DASH_PAGE)], capture_output=True,
                           text=True, timeout=60, env=dict(self.env, CLAUDECODE="1"))
        self.assertEqual(json.loads(p.stdout), [403] * 8, p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, "priorities.json")))
        self.assertFalse(os.path.exists(sl.person_path("priorities.json")))   # nor in the private folder

    def test_the_page_closes_by_itself_after_no_visit(self):
        code, out = self.cli("dashboard", "--port", str(self.port), env={"STUDIO_LOCK_DASH_IDLE": "3"}, timeout=60)
        self.assertEqual(code, 0, out)
        pid = self.page_record()["pid"]
        self.assertTrue(wait_for(lambda: not os.path.exists(os.path.join(self.home, sl.DASH_PAGE)), 40))
        self.assertTrue(wait_for(lambda: not sl.pid_alive(pid), 20))
        with socket.socket() as s:                      # the port is closed again
            self.assertNotEqual(s.connect_ex(("127.0.0.1", self.port)), 0)

    def test_a_record_naming_a_program_that_isnt_studio_lock_is_never_followed(self):
        fake, hits = fake_page_server(self.port)
        self.addCleanup(fake.wait)
        self.addCleanup(fake.kill)
        sl.write_json(os.path.join(self.home, sl.DASH_PAGE), {
            "pid": fake.pid, "start": sl.pid_start(fake.pid), "host": socket.gethostname(), "port": self.port,
            "key": TOKEN, "by": "page"})
        self.in_home()
        self.assertIsNone(sl.dashboard_live())
        self.assertFalse(os.path.exists(hits))          # not even asked: the process isn't Studio Lock's page

    def test_foreground_keeps_todays_behavior_and_writes_no_key_file(self):
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(self.port)],
                             env=self.env, cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        line = p.stdout.readline()
        self.assertIn("Ctrl+C stops it", line)
        time.sleep(1)
        self.assertIsNone(p.poll())                     # it stays, as before
        self.assertIsNone(self.page_record())           # its key stays in its terminal


class Reorder(Base, Http):
    """The reorder launch: the console serves the page itself; the first load's two words, typed there, grant it."""
    def setUp(self):
        super().setUp()
        self.env["STUDIO_LOCK_DASH_IDLE"] = "600"
        self.in_home()
        self.port = free_port()
        self.opened = []
        self.out = []
        p = mock.patch.object(sl, "agent_here", lambda: None)      # the person's own console (tests may run in one)
        p.start()
        self.addCleanup(p.stop)
        self.addCleanup(kill_launches, self.home)

    def load(self, token=None):
        """A browser loading the page: (status, session, words)."""
        code, html = self.http("/?t=" + (token or self.key), token=None, origin=False)
        if code != 200:
            return code, None, html
        return code, re.search(r'SESSION = "([^"]*)"', html).group(1), re.search(r'CHECK = "([^"]*)"', html).group(1)

    def run_launch(self, ask, hold=None):
        def opener(url):
            self.opened.append(url)
            self.key = url.split("?t=")[1]
            self.port = int(url.split(":")[2].split("/")[0])
            return True
        with mock.patch("builtins.print", lambda *a, **k: self.out.append(" ".join(map(str, a)))):
            return sl.dashboard_reorder_launch(sl.config_path(), self.port, opener=opener, ask=ask, hold=hold)

    def test_the_first_loads_words_typed_at_the_console_grant_that_page_only(self):
        seen = {}

        def ask(prompt, secs):
            seen["prompt"] = prompt
            seen["code"], seen["mine"], words = self.load()
            return "  " + words.upper() + " "

        def hold(page):
            seen["settings"] = self.http("/api/settings", {"density": "compact"}, token=self.key, session=seen["mine"])[0]
            seen["status"] = json.loads(self.http("/api/status", token=self.key, session=seen["mine"])[1])["dashboard"]
            seen["other"] = self.load()[0]              # after the answer: any other load is refused
            seen["agent"] = self.http("/api/settings", {"density": "roomy"}, token=self.key)[0]
        self.assertEqual(self.run_launch(ask, hold), 0, self.out)
        self.assertNotIn("#", self.opened[0])           # nothing but the page's key in the address
        self.assertEqual(seen["code"], 200)
        self.assertEqual((seen["settings"], seen["agent"], seen["other"]), (200, 403, 409))
        self.assertTrue(seen["status"]["reorder"])
        self.assertEqual(sl.dashboard_settings()["density"], "compact")
        self.assertIn("Studio Lock never shows the words anywhere else, including in this window", seen["prompt"])
        self.assertIn("exactly http://127.0.0.1:%d/" % self.port, seen["prompt"])
        self.assertIn("Not 127.0.0.2, not localhost", seen["prompt"])
        self.assertTrue(any("Your Studio Lock page is at http://127.0.0.1:%d/ " % self.port in x for x in self.out))
        self.assertFalse(any(self.key in x for x in self.out))      # the key isn't printed when the browser opened
        self.assertIn("If you reloaded the page or see more than one, close this and start again", seen["prompt"])
        self.assertFalse(os.path.exists(sl.path(sl.DASH_LAUNCH)))   # never recorded: nothing else may close it
        with socket.socket() as so:                     # the console is done: its page is gone
            self.assertNotEqual(so.connect_ex(("127.0.0.1", self.port)), 0)

    def test_a_second_load_before_the_answer_stops_everything(self):
        seen = {}

        def ask(prompt, secs):
            _, mine, words = self.load()
            seen["second"] = self.load()                # a reload, or anyone else's load
            return words
        self.assertEqual(self.run_launch(ask), 1)
        self.assertEqual(seen["second"][0], 409)
        self.assertIn("More than one page was loaded", seen["second"][2])
        self.assertTrue(any("More than one page was loaded, so this was stopped to keep it safe" in x for x in self.out))
        self.assertEqual(sl.dashboard_settings()["density"], "roomy")

    def test_an_agents_load_first_then_the_persons_stops_it_and_its_words_grant_nothing(self):
        seen = {}

        def ask(prompt, secs):
            _, agents, agent_words = self.load()        # the agent was quicker than the browser
            seen["person"] = self.load()                # the person's tab: refused, everything stopped
            seen["agents"] = agents
            return agent_words                          # a fake console line made the person type the agent's words

        def hold(page):
            seen["granted"] = True
        self.assertEqual(self.run_launch(ask, hold), 1)
        self.assertEqual(seen["person"][0], 409)
        self.assertNotIn("granted", seen)
        self.assertEqual(sl.dashboard_settings()["density"], "roomy")

    def test_a_stop_ends_the_question_at_once(self):
        page = sl.DashPage(sl.config_path(), self.port, TOKEN, "reorder", record=False).open()
        self.addCleanup(page.close)
        self.key = TOKEN
        self.load()
        got, t0 = {}, time.time()
        th = threading.Thread(target=lambda: got.update(v=sl._ask_until("x", 60, page.ended)), daemon=True)
        with mock.patch.object(sl, "_ask_tty", lambda prompt, secs, tty, check, stop=None: (
                stop.wait(secs), None)[1]), mock.patch.object(sl, "_ask_console", lambda prompt, secs, stop=None: (
                    stop.wait(secs), None)[1]):
            th.start()
            time.sleep(0.3)
            self.load()                                 # a second load stops it
            th.join(10)
        self.assertFalse(th.is_alive())
        self.assertIsNone(got["v"])
        self.assertLess(time.time() - t0, 10)
        self.assertEqual(page.sessions.stopped, "reload")

    def test_wrong_words_close_the_page_grant_nothing_and_warn(self):
        def ask(prompt, secs):
            _, _, words = self.load()
            return "zinnia zinnia"
        self.assertEqual(self.run_launch(ask), 1)
        self.assertTrue(any("WARNING: the words didn't match" in x for x in self.out))
        with socket.socket() as so:
            self.assertNotEqual(so.connect_ex(("127.0.0.1", self.port)), 0)

    def test_an_unloaded_page_says_so_not_didnt_match(self):
        self.assertEqual(self.run_launch(lambda prompt, secs: "acorn badge"), 1)
        self.assertTrue(any("wasn't loaded in a browser yet" in x for x in self.out))
        self.assertFalse(any("didn't match" in x for x in self.out))

    def test_an_agents_open_never_closes_a_reorder_consoles_page(self):
        seen = {}

        def ask(prompt, secs):
            _, seen["mine"], words = self.load()
            return words

        def hold(page):
            with mock.patch("sys.stdout"):
                sl.dashboard_launch(sl.config_path(), free_port(), opener=lambda u: True)   # an agent's --open
            sl.close_older_launches()
            seen["after"] = self.http("/api/alive", token=self.key, session=seen["mine"])[0]
        self.assertEqual(self.run_launch(ask, hold), 0, self.out)
        self.assertEqual(seen["after"], 200)

    def test_an_agent_cant_start_it(self):
        code, out = self.cli("dashboard", "--open", "--reorder", "--port", str(self.port), env={"CLAUDECODE": "1"},
                             timeout=60)
        self.assertEqual(code, 1, out)
        self.assertIn("not opened for reordering", out)

    def test_without_a_real_terminal_it_refuses(self):
        with mock.patch("sys.stdout"):
            self.assertEqual(sl.dashboard_reorder_launch(sl.config_path(), self.port), 1)

    def test_no_way_to_start_a_reorder_page_of_ones_own(self):
        code, out = self.cli("dashboard", "--serve", "--reorder-page", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 2, out)                  # no such option, on any system
        for name in ("serve_reorder_page", "_start_reorder_page"):
            self.assertFalse(hasattr(sl, name), name)
        self.assertNotIn("--reorder-page", open(SCRIPT, encoding="utf-8").read().replace(
            'self.assertNotIn("--reorder-page"', ""))


class Launch(Base, Http):
    """`dashboard --open`: a fresh page of the launch's own, never one a record names."""
    def setUp(self):
        super().setUp()
        self.env["STUDIO_LOCK_DASH_IDLE"] = "600"
        self.in_home()
        self.port = free_port()
        self.opened = []
        self.addCleanup(kill_launches, self.home)

    def launch(self, port=None):
        with mock.patch("sys.stdout"):
            code = sl.dashboard_launch(sl.config_path(), port or self.port,
                                       opener=lambda url: self.opened.append(url) or True)
        self.assertEqual(code, 0, sl._log_tail(sl.path(sl.DASH_LOG)))
        m = re.match(r"^http://127\.0\.0\.1:(\d+)/\?t=([\w-]+)$", self.opened[-1])
        return int(m.group(1)), m.group(2)

    def test_a_plain_launch_carries_no_grant_and_isnt_offered_for_reuse(self):
        port, key = self.launch()
        self.port = port
        sid = self.session(key)
        self.assertEqual(self.http("/api/settings", {"density": "compact"}, token=key, session=sid)[0], 403)
        self.assertIsNone(sl.dash_page_record())
        rec = sl._read_json(sl.path(sl.DASH_LAUNCH))["pages"][-1]
        self.assertTrue(sl.page_process_ok(rec, kinds=("page",)))

    def test_a_launch_never_follows_the_page_record(self):
        fake, hits = fake_page_server(self.port)
        self.addCleanup(fake.wait)
        self.addCleanup(fake.kill)
        for name in (sl.DASH_PAGE, sl.DASH_LAUNCH):
            rec = {"pid": fake.pid, "start": sl.pid_start(fake.pid), "host": socket.gethostname(), "port": self.port,
                   "key": TOKEN}
            sl.write_json(sl.path(name), rec if name == sl.DASH_PAGE else {"pages": [rec]})
        port, key = self.launch()
        self.assertNotEqual(port, self.port)            # its own page, elsewhere
        self.assertIsNone(fake.poll())                  # a program that isn't Studio Lock's page is never stopped
        self.assertFalse(os.path.exists(hits))          # nor even asked

    def test_a_launch_never_stops_the_service_or_a_studio_lock_lookalike(self):
        port = free_port()
        other = os.path.join(tempfile.mkdtemp(), "studio_lock.py")   # same name, another file
        with open(other, "w") as f:
            f.write("import time\ntime.sleep(60)\n")
        for argv in ([sys.executable, other, "dashboard", "--serve"], [sys.executable, SCRIPT, "service", "run",
                                                                       "--seconds", "60"]):
            p = subprocess.Popen(argv, env=dict(self.env, STUDIO_LOCK_HOME=tempfile.mkdtemp()), stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL)
            self.addCleanup(p.wait)
            self.addCleanup(p.kill)
            time.sleep(0.5)
            rec = {"pid": p.pid, "start": sl.pid_start(p.pid), "host": socket.gethostname(), "port": port, "key": TOKEN}
            sl.write_json(sl.path(sl.DASH_LAUNCH), {"pages": [rec]})
            self.assertEqual(sl.close_older_launches(), [])
            self.assertIsNone(p.poll(), argv)
        self.assertFalse(sl.studio_lock_process(os.getpid()))

    def test_a_new_open_closes_the_pages_older_opens_opened(self):
        p1, k1 = self.launch(port=free_port())
        rec1 = sl._read_json(sl.path(sl.DASH_LAUNCH))["pages"][-1]
        p2, k2 = self.launch(port=free_port())
        self.assertTrue(wait_for(lambda: not alive(rec1["pid"]), 20))
        self.assertEqual([x["port"] for x in sl._read_json(sl.path(sl.DASH_LAUNCH))["pages"]], [p2])


def alive(pid):
    """Alive, after reaping it if it is this test's own ended child (an ended child stays a zombie until reaped)."""
    if os.name != "nt":
        try:
            os.waitpid(pid, os.WNOHANG)
        except (ChildProcessError, OSError):
            pass
    return sl.pid_alive(pid)


class Open(Base):
    """dashboard_open in this process, with the pieces stood in for."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_it_asks_the_service_first_and_starts_nothing_of_its_own(self):
        def live():
            return "http://127.0.0.1:1/?t=x" if os.path.exists(sl.path(sl.DASH_WANT)) else None
        with mock.patch.object(sl, "dashboard_live", live), mock.patch.object(sl, "service_alive", lambda: {"pid": 1}), \
                mock.patch.object(sl, "dashboard_spawn") as spawn, mock.patch("sys.stdout"):
            self.assertEqual(sl.dashboard_open(sl.config_path(), 8765), 0)
        spawn.assert_not_called()
        self.assertEqual(sl._read_json(sl.path(sl.DASH_WANT))["port"], 8765)

    def test_it_returns_without_waiting_on_the_page(self):
        class P:
            pid = 1

            def poll(self):
                return None
        seen = iter([None, None, None, "http://127.0.0.1:1/?t=x"])
        with mock.patch.object(sl, "dashboard_live", lambda: next(seen, "http://127.0.0.1:1/?t=x")), \
                mock.patch.object(sl, "service_alive", lambda: None), \
                mock.patch.object(sl, "dashboard_spawn", lambda cfg, port: P()), mock.patch("sys.stdout"):
            t0 = time.time()
            self.assertEqual(sl.dashboard_open(sl.config_path(), 8765), 0)
        self.assertLess(time.time() - t0, 5)

    def test_a_page_that_never_answers_is_reported_with_its_log(self):
        class P:
            pid = 1

            def poll(self):
                return 1                                # it ended at once
        with open(sl.path(sl.DASH_LOG), "w") as f:
            f.write("studio_lock: the dashboard couldn't listen on 127.0.0.1:8765 ([Errno 98] Address in use)\n")
        out = []
        with mock.patch.object(sl, "dashboard_live", lambda: None), mock.patch.object(sl, "service_alive", lambda: None), \
                mock.patch.object(sl, "dashboard_spawn", lambda cfg, port: P()), \
                mock.patch("builtins.print", lambda *a, **k: out.append(" ".join(map(str, a)))):
            self.assertEqual(sl.dashboard_open(sl.config_path(), 8765), 1)
        self.assertIn("try --port", out[-1])


class Isolation(Base):
    """Every background process: isolated Python, an environment Studio Lock builds, this file's own path."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_environment_is_built_not_inherited(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-secret", "CLAUDECODE": "1", "PYTHONPATH": "/evil",
                                          "PYTHONSTARTUP": "/evil/x.py", "DISPLAY": ":9", "WAYLAND_DISPLAY": "w",
                                          "XAUTHORITY": "/x", "DBUS_SESSION_BUS_ADDRESS": "unix:x",
                                          "STUDIO_LOCK_CONFIG": "/evil.json", "STUDIO_LOCK_BOARD": "/evil",
                                          "PATH": "/evil/bin" + os.pathsep + os.environ.get("PATH", ""),
                                          "STUDIO_LOCK_TESTING": "0"}):
            env = sl.detached_env()
        for k in ("ANTHROPIC_API_KEY", "CLAUDECODE", "PYTHONPATH", "PYTHONSTARTUP", "DISPLAY", "WAYLAND_DISPLAY",
                  "XAUTHORITY", "DBUS_SESSION_BUS_ADDRESS", "STUDIO_LOCK_CONFIG", "STUDIO_LOCK_BOARD",
                  "STUDIO_LOCK_TESTING", "STUDIO_LOCK_DASH_IDLE"):
            self.assertNotIn(k, env)
        self.assertNotIn("evil", env["PATH"])
        self.assertEqual(env["STUDIO_LOCK_HOME"], sl.home_dir())

    def test_isolated_python_and_this_files_own_real_path(self):
        argv = sl.background_command(["dashboard", "--serve"])
        self.assertEqual(argv[1:5], ["-I", "-S", "-X", "utf8"])
        self.assertEqual(argv[7], os.path.realpath(SCRIPT))
        self.assertEqual(sl.split_argv(argv), (argv[0], argv[7], ["dashboard", "--serve"]))

    def test_only_this_installations_python_counts(self):
        self.assertTrue(sl.python_of_this_install(sys.executable))
        self.assertTrue(sl.python_of_this_install(sl.windowless_python()))
        self.assertFalse(sl.python_of_this_install(os.path.join(tempfile.gettempdir(), "python3")))
        self.assertFalse(sl.python_of_this_install(SCRIPT))

    @unittest.skipIf(os.name == "nt", "file owners and modes are POSIX")
    def test_a_copy_anyone_could_change_is_never_started(self):
        with mock.patch.object(sl, "SCRIPT_FILE", "/tmp/studio_lock.py"):   # /tmp: anyone may write there
            self.assertIsNone(sl.own_script())
            self.assertIsNone(sl.background_command(["service", "run"]))

    def test_no_job_object_breakaway(self):
        seen = {}

        class P:
            pid = 7
        with mock.patch.object(sl, "IS_WIN", True), \
                mock.patch.object(sl.subprocess, "Popen", lambda argv, **kw: seen.update(kw) or P()):
            sl.spawn_detached(["x"], sl.path("t.log"), {})
        self.assertFalse(seen["creationflags"] & 0x01000000)
        self.assertTrue(seen["creationflags"] & 0x08000000)


@unittest.skipIf(os.name == "nt", "links and pipes as POSIX makes them")
class Logs(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_a_link_is_never_followed(self):
        victim = os.path.join(self.home, "victim")
        with open(victim, "w") as f:
            f.write("keep")
        os.symlink(victim, sl.path(sl.DASH_LOG))
        self.assertIsNone(sl.open_log(sl.path(sl.DASH_LOG)))
        with open(victim) as f:
            self.assertEqual(f.read(), "keep")

    def test_a_hard_link_is_refused(self):
        victim = os.path.join(self.home, "victim")
        with open(victim, "w") as f:
            f.write("keep")
        os.link(victim, sl.path(sl.DASH_LOG))
        self.assertIsNone(sl.open_log(sl.path(sl.DASH_LOG)))
        with open(victim) as f:
            self.assertEqual(f.read(), "keep")

    def test_a_pipe_never_blocks(self):
        os.mkfifo(sl.path(sl.DASH_LOG))
        t0 = time.time()
        self.assertIsNone(sl.open_log(sl.path(sl.DASH_LOG)))
        self.assertEqual(sl._log_tail(sl.path(sl.DASH_LOG)), "")
        self.assertLess(time.time() - t0, 2)

    def test_it_is_kept_small_through_its_own_handle(self):
        with open(sl.path(sl.DASH_LOG), "wb") as f:
            f.write(b"x" * 3000 + b"\nlast line\n")
        fd = sl.open_log(sl.path(sl.DASH_LOG), limit=1000)
        os.close(fd)
        self.assertLessEqual(os.path.getsize(sl.path(sl.DASH_LOG)), 1000)
        self.assertEqual(sl._log_tail(sl.path(sl.DASH_LOG), 1), "last line")
        self.assertEqual(stat.S_IMODE(os.stat(sl.path(sl.DASH_LOG)).st_mode) & 0o077, 0)


class Sessions(Base, Http):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()

    def test_only_the_first_load_of_a_reorder_page_gets_words(self):
        s = sl.DashSessions(checks=True)
        a, ca = s.new()
        self.assertRegex(ca, r"^[a-z]+ [a-z]+$")
        self.assertFalse(s.any_grant())                 # nothing to report before the answer
        self.assertEqual(s.new(), (None, None))         # a second load stops everything
        self.assertEqual(s.stopped, "reload")
        self.assertEqual(s.answer(ca), "stopped")
        self.assertFalse(s.granted(a))

    def test_one_answer_and_anything_more_revokes_all(self):
        s = sl.DashSessions(checks=True)
        a, ca = s.new()
        self.assertEqual(s.answer(ca), "granted")
        self.assertTrue(s.granted(a))
        self.assertEqual(s.new(), (None, None))         # refused after the answer, and nothing stops
        self.assertTrue(s.granted(a))
        self.assertEqual(s.answer(ca), "again")
        self.assertFalse(s.any_grant())

    def test_a_reorder_page_never_pushes_anyone_out(self):
        s = sl.DashSessions(checks=True)
        a, ca = s.new()
        for _ in range(sl.DASH_SESSIONS_MAX * 2):
            s.new()
        self.assertEqual(s.answer(ca), "stopped")       # the loads stopped it; the person's words grant nobody
        self.assertFalse(s.any_grant())

    def test_a_mismatch_revokes_and_ends_the_codes(self):
        s = sl.DashSessions(checks=True)
        a, ca = s.new()
        self.assertEqual(s.answer("not these"), "mismatch")
        self.assertEqual(s.answer(ca), "stopped")
        self.assertFalse(s.granted(a))

    def test_pages_without_a_reorder_launch_have_no_words(self):
        self.assertEqual(sl.DashSessions().new()[1], None)

    def test_a_granted_session_is_never_pushed_out_elsewhere(self):
        s = sl.DashSessions()
        sid, _ = s.new()
        s.s[s._key(sid)]["grant"] = True
        with mock.patch.object(sl, "DASH_SESSIONS_PER_MINUTE", 10 ** 6):
            for _ in range(sl.DASH_SESSIONS_MAX * 3):
                s.new()
        self.assertTrue(s.granted(sid))

    def test_new_sessions_are_limited_per_minute_but_a_reorder_pages_first_load_is_not(self):
        page = sl.DashPage(sl.config_path(), self.port, TOKEN, "page").open()
        self.addCleanup(page.close)
        got = [self.http("/?t=" + TOKEN, token=None, origin=False)[0] for _ in range(sl.DASH_SESSIONS_PER_MINUTE + 3)]
        self.assertEqual(got.count(200), sl.DASH_SESSIONS_PER_MINUTE)
        self.assertEqual(got[-1], 429)
        with mock.patch.object(sl, "DASH_SESSIONS_PER_MINUTE", 0):
            self.assertIsNotNone(sl.DashSessions(checks=True).new()[0])

    def test_on_a_granted_reorder_page_only_the_granted_session_keeps_it_open(self):
        page = sl.DashPage(sl.config_path(), self.port, TOKEN, "reorder", idle=1.0, record=False).open()
        self.addCleanup(page.close)
        _, html = self.http("/?t=" + TOKEN, token=None, origin=False)
        mine, code = re.search(r'SESSION = "([^"]+)"', html).group(1), re.search(r'CHECK = "([^"]+)"', html).group(1)
        self.assertEqual(page.sessions.answer(code), "granted")
        self.assertEqual(json.loads(self.http("/api/alive")[1])["grant"], True)
        for _ in range(4):
            time.sleep(0.4)
            self.http("/api/alive", session=mine)
        self.assertFalse(page.idle())
        for _ in range(4):
            time.sleep(0.4)
            self.http("/api/alive")                     # keyed, but not the granted session: no say
        self.assertTrue(page.idle())

    @unittest.skipUnless(os.name == "nt", "Windows' exclusive address")
    def test_windows_page_socket_is_exclusive(self):
        page = sl.DashPage(sl.config_path(), self.port, TOKEN, "page").open()
        self.addCleanup(page.close)
        self.assertEqual(page.server.socket.getsockopt(socket.SOL_SOCKET, socket.SO_EXCLUSIVEADDRUSE), 1)
        self.assertEqual(page.server.socket.getsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR), 0)


class Idle(Base, Http):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()

    def test_requests_with_the_key_keep_a_background_page_open_and_others_do_not(self):
        page = sl.DashPage(sl.config_path(), self.port, TOKEN, "page", idle=1.0).open()
        self.addCleanup(page.close)
        for _ in range(4):
            time.sleep(0.4)
            self.http("/api/alive")
            self.assertFalse(page.idle())
        for _ in range(4):
            time.sleep(0.4)
            self.http("/api/alive", token="wrong" * 8)  # without the key: no say
        self.assertTrue(page.idle())

    def test_the_service_opens_the_page_only_when_asked_and_closes_it_when_idle(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_DASH_IDLE": "1"}):
            sp = sl.ServicePage(sl.config_path())
            sp.tick()
            self.assertIsNone(sp.page)                  # not asked: no port
            sl.write_json(sl.path(sl.DASH_WANT), {"time": time.time(), "port": self.port})
            sp.tick()
            self.addCleanup(sp.close)
            self.assertIsNotNone(sp.page)
            self.assertFalse(os.path.exists(sl.path(sl.DASH_WANT)))
            d = sl.dash_page_record()
            self.assertEqual((d["by"], d["pid"], d["port"]), ("service", os.getpid(), self.port))
            self.assertEqual(json.loads(self.http("/api/alive", token=d["key"])[1])["grant"], False)
            time.sleep(1.6)
            sp.tick()
            self.assertIsNone(sp.page)
            self.assertIsNone(sl.dash_page_record())
            with socket.socket() as s:
                self.assertNotEqual(s.connect_ex(("127.0.0.1", self.port)), 0)

    def test_an_old_request_to_the_service_opens_nothing(self):
        sp = sl.ServicePage(sl.config_path())
        sl.write_json(sl.path(sl.DASH_WANT), {"time": time.time() - 3600, "port": self.port})
        sp.tick()
        self.assertIsNone(sp.page)

    def test_the_service_page_comes_back_after_a_restart_with_the_same_key(self):
        sp = sl.ServicePage(sl.config_path())
        sp.open(self.port, TOKEN)
        sp.page.server.shutdown()
        sp.page.server.server_close()                   # as service_run does before restarting
        again = sl.ServicePage(sl.config_path())
        again.resume(str(os.getpid()))
        self.addCleanup(again.close)
        self.assertEqual((again.page.port, again.page.token), (self.port, TOKEN))


class Shortcut(unittest.TestCase):
    """Both shortcuts on each system, in a throwaway home; undo takes back only Studio Lock's own."""
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-sc-")
        self.addCleanup(__import__("shutil").rmtree, self.home, True)
        for name in ("audit", "agent_here"):          # (each would read this system's own process list)
            p = mock.patch.object(sl, name, lambda *a, **k: None)
            p.start()
            self.addCleanup(p.stop)

    def system(self, name):
        if name == "windows":
            return [mock.patch.object(sl, "IS_WIN", True), mock.patch.dict(os.environ, {"APPDATA": os.path.join(
                self.home, "AppData", "Roaming")})]
        return [mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", name),
                mock.patch.dict(os.environ, {"XDG_DATA_HOME": ""})]

    def plans(self, py="/usr/bin/python3", script="/opt/sl/studio_lock.py"):
        return [sl.shortcut_plan(k, py=py, script=script, home=self.home) for k in sl.SHORTCUT_KINDS]

    def run_system(self, name, fn):
        ps = self.system(name)
        for p in ps:
            p.start()
        try:
            return fn()
        finally:
            for p in reversed(ps):
                p.stop()

    def check_posix(self, name):
        def go():
            plans = self.plans()
            self.assertEqual([sl.shortcut_state(p) for p in plans], ["missing"] * 3)   # open, reorder, bench
            state, msg, made = sl.setup_shortcut(plans=plans)
            self.assertEqual(state, "done", msg)
            self.assertEqual([sl.shortcut_state(p) for p in plans], ["installed"] * 3)
            for plan in plans:
                for f, text, mode in plan["files"]:
                    with open(f, "rb") as fh:
                        self.assertEqual(fh.read(), text if isinstance(text, bytes) else text.encode("utf-8"))
                    if os.name != "nt":                 # Windows has no such modes
                        self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), mode)
            runs = "".join(t for p in plans for _, t, _ in p["files"] if isinstance(t, str))
            self.assertIn("-I '/opt/sl/studio_lock.py' dashboard --open" if name == "darwin" else
                          '-I "/opt/sl/studio_lock.py" dashboard --open', runs)
            self.assertIn("dashboard --open --reorder", runs)
            self.assertIn("studio_lock.py" + ("'" if name == "darwin" else '"') + " bench --from-shortcut", runs)
            self.assertEqual(sl.setup_shortcut(plans=plans)[0], "installed")
            moved = self.plans(py="/opt/py/bin/python3.13", script="/home/x/My Tools/studio_lock.py")
            self.assertEqual([sl.shortcut_state(p) for p in moved], ["stale"] * 3)
            self.assertEqual(sl.setup_shortcut(plans=moved)[0], "done")
            self.assertIn("removed", sl.setup_shortcut_undo(plans=moved, made=made))
            for plan in moved:
                for f, _, _ in plan["files"]:
                    self.assertFalse(os.path.lexists(f))
            for d in made:
                self.assertFalse(os.path.exists(d), d)
            self.assertTrue(os.path.isdir(self.home))
            self.assertIsNone(sl.setup_shortcut_undo(plans=moved))
            return plans
        return self.run_system(name, go)

    def test_linux_desktop_files(self):
        plans = self.check_posix("linux")
        self.assertTrue(plans[0]["files"][0][0].endswith(os.path.join("applications", "studio-lock.desktop")))
        self.assertIn("Terminal=false", plans[0]["files"][0][1])
        self.assertIn("Terminal=true", plans[1]["files"][0][1])     # the reorder one asks in a console
        self.assertTrue(plans[2]["files"][0][0].endswith("studio-lock-bench.desktop"))
        self.assertIn("Terminal=true", plans[2]["files"][0][1])     # the bench asks your word in a console too
        self.assertIn("Name=Studio Lock: bench", plans[2]["files"][0][1])

    def test_macos_app_and_reorder_command(self):
        plans = self.check_posix("darwin")
        self.assertTrue(plans[0]["bundle"].endswith(os.path.join("Applications", "Studio Lock.app")))
        self.assertTrue(plans[1]["files"][0][0].endswith("Studio Lock reorder.command"))
        self.assertTrue(plans[2]["files"][0][0].endswith("Studio Lock bench.command"))
        self.assertIn("bench --from-shortcut", plans[2]["files"][0][1])

    def test_a_path_with_a_line_break_is_refused(self):
        def go():
            with self.assertRaises(ValueError):
                sl.shortcut_plan("open", py="/usr/bin/python3\nExec=evil", script="/opt/s.py", home=self.home)
            with mock.patch.object(sl, "shortcut_plan", side_effect=ValueError("line break")):
                self.assertEqual(sl.setup_shortcut()[0], "refused")
        self.run_system("linux", go)

    def test_only_studio_locks_exact_lines_count_as_its_own(self):
        def go():
            plan = self.plans()[0]
            sl.setup_shortcut(plans=[plan])
            f = plan["files"][0][0]
            for bad in ('"/usr/bin/python3; rm -rf ~"', '"/usr/bin/python3" "x"'):
                with open(f, encoding="utf-8") as fh:
                    text = fh.read()
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(text.replace('"/usr/bin/python3"', bad, 1))
                self.assertEqual(sl.shortcut_state(plan), "other", bad)
                with open(f, "w", encoding="utf-8") as fh:
                    fh.write(text)
        self.run_system("linux", go)

    def test_a_file_someone_edited_is_left_alone(self):
        def go():
            plan = self.plans()[0]
            sl.setup_shortcut(plans=[plan])
            f = plan["files"][0][0]
            with open(f, "a", encoding="utf-8") as fh:
                fh.write("Icon=mine\n")
            self.assertEqual(sl.shortcut_state(plan), "other")
            self.assertIn("left alone", sl.setup_shortcut_undo(plans=[plan]))
            self.assertTrue(os.path.exists(f))
            self.assertEqual(sl.setup_shortcut(plans=[plan])[0], "other")
            with open(f, encoding="utf-8") as fh:
                self.assertIn("Icon=mine", fh.read())
        self.run_system("linux", go)

    @unittest.skipIf(os.name == "nt", "links as POSIX makes them")
    def test_a_link_in_its_place_is_never_written_through(self):
        def go():
            plan = self.plans()[0]
            victim = os.path.join(self.home, "victim")
            with open(victim, "w") as fh:
                fh.write("keep")
            os.makedirs(plan["dir"])
            os.symlink(victim, plan["files"][0][0])
            self.assertEqual(sl.setup_shortcut(plans=[plan])[0], "other")
            with open(victim) as fh:
                self.assertEqual(fh.read(), "keep")
            self.assertEqual([n for n in os.listdir(plan["dir"]) if n.endswith(".tmp")], [])
        self.run_system("linux", go)

    def test_a_folder_that_was_already_there_stays(self):
        def go():
            plans = self.plans()
            os.makedirs(plans[0]["dir"])
            state, msg, made = sl.setup_shortcut(plans=plans)
            self.assertEqual(made, [])
            sl.setup_shortcut_undo(plans=plans, made=made)
            self.assertTrue(os.path.isdir(plans[0]["dir"]))
        self.run_system("linux", go)

    def test_windows_start_menu_links(self):
        links = {}

        def win(action, p, target=None, args=None, style=7, icon=None, says=None):   # stands in for Windows' own
            if action == "write":                                                     # shell link object
                with open(p, "wb") as f:
                    f.write(b"L\0\0\0")
                links[p] = (target, args, style, icon, says)
                return None
            return links[p][:2] + links[p][3:4] if p in links else None

        def go():
            plans = self.plans(py="C:\\Python313\\pythonw.exe", script="C:\\Users\\k\\studio_lock.py")
            f0, f1 = plans[0]["files"][0][0], plans[1]["files"][0][0]
            self.assertIn(os.path.join("Start Menu", "Programs", "Studio Lock.lnk"), f0)
            self.assertIn(os.path.join("Start Menu", "Programs", "Studio Lock reorder.lnk"), f1)
            self.assertEqual(plans[0]["windows"][1], "-I C:\\Users\\k\\studio_lock.py dashboard --open")
            self.assertEqual(plans[1]["windows"][1], "-I C:\\Users\\k\\studio_lock.py dashboard --open --reorder")
            f2 = plans[2]["files"][0][0]
            self.assertIn(os.path.join("Start Menu", "Programs", "Studio Lock bench.lnk"), f2)
            self.assertEqual(plans[2]["windows"][1], "-I C:\\Users\\k\\studio_lock.py bench --from-shortcut")
            self.assertEqual(sl.setup_shortcut(plans=plans, win=win)[0], "done")
            self.assertEqual(links[f1][2], 1)           # the reorder one: a console the person sees
            self.assertEqual(links[f2][2], 1)           # the bench too: the person types its word there
            self.assertEqual(sl.shortcut_state(plans[0], read=win), "installed")
            links[f0] = ("C:\\Other\\pythonw.exe", '-I "C:\\Users\\k\\My Tools\\studio_lock.py" dashboard --open', 7)
            self.assertEqual(sl.shortcut_state(plans[0], read=win), "stale")
            links[f0] = ("C:\\Windows\\notepad.exe", "x", 7)
            self.assertEqual(sl.shortcut_state(plans[0], read=win), "other")
            got = sl.setup_shortcut_undo(plans=plans, win=win)
            self.assertIn("left alone", got)
            self.assertTrue(os.path.exists(f0))
            self.assertFalse(os.path.exists(f1))
            self.assertFalse(os.path.exists(f2))        # setup --undo takes the bench shortcut back too
        self.run_system("windows", go)

    @unittest.skipUnless(os.name == "nt", "a real Start menu link needs Windows")
    def test_windows_real_links_through_its_own_link_object(self):
        def go():
            plans = self.plans(py=sys.executable, script=SCRIPT)
            state, msg, made = sl.setup_shortcut(plans=plans)
            self.assertEqual(state, "done", msg)
            self.assertEqual([sl.shortcut_state(p) for p in plans], ["installed"] * 3)
            got = sl._win_shortcut("read", plans[0]["files"][0][0])
            self.assertEqual((os.path.normcase(got[0]), got[1]), (os.path.normcase(sys.executable),
                                                                  plans[0]["windows"][1]))
            self.assertEqual(os.path.normcase(got[2]), os.path.normcase(plans[0]["icon"][0]))
            self.assertTrue(os.path.isfile(got[2]))     # Studio Lock's own icon, not Python's
            self.assertEqual(sl.setup_shortcut(plans=plans)[0], "installed")
            self.assertIn("removed", sl.setup_shortcut_undo(plans=plans, made=made))
            for p in plans:
                self.assertFalse(os.path.exists(p["files"][0][0]))
        self.run_system("windows", go)


class Autostart(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.spawned = []
        for target, value in (("spawn_detached", lambda argv, log, env, stdin=None: self.spawned.append((argv, env))
                                               or mock.Mock(pid=4242)), ("_default_home", lambda: os.path.normcase(
                                os.path.realpath(self.home))), ("_throwaway_home", lambda: False),
                              ("in_wsl", lambda: False), ("agent_here", lambda: None)):
            p = mock.patch.object(sl, target, value)
            p.start()
            self.addCleanup(p.stop)

    def go(self, alive=None, **env):
        with mock.patch.dict(os.environ, dict({"STUDIO_LOCK_TESTING": "0", "ANTHROPIC_API_KEY": "sk-x"}, **env)), \
                mock.patch.object(sl, "service_alive", alive or (lambda: None)):
            return sl.service_autostart()

    def test_the_first_claim_starts_the_service_for_this_login_only(self):
        with mock.patch.object(sl, "service_plan", side_effect=AssertionError("no login item")), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("no schtasks, launchctl or systemctl")):
            self.assertIsNotNone(self.go())
        argv, env = self.spawned[0]
        self.assertEqual(argv[-2:], ["service", "run"])
        self.assertEqual(argv[1:5], ["-I", "-S", "-X", "utf8"])
        self.assertIn(sl.SERVICE_BOOT, argv)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertIsNone(self.go())                    # once a minute at most
        self.assertEqual(len(self.spawned), 1)
        self.assertFalse(os.path.exists(sl.path("service-env.json")))

    def test_only_the_persons_own_files_count(self):
        for k in sl.SERVICE_OVERRIDES:                  # an agent pointing Studio Lock elsewhere starts nothing
            self.assertIsNone(self.go(**{k: os.path.join(self.home, "elsewhere")}))
        with open(sl.path("config.json"), "w") as f:
            json.dump({"service_autostart": False}, f)
        self.assertIsNone(self.go())                    # the person's own config says no
        with mock.patch.object(sl, "_default_home", lambda: "/somewhere/else"):
            self.assertIsNone(self.go())                # another home than the person's
        self.assertEqual(self.spawned, [])

    def test_not_when_it_runs_or_in_a_test(self):
        self.assertIsNone(self.go(alive=lambda: {"pid": 1}))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "1"}):
            self.assertIsNone(sl.service_autostart())
        self.assertEqual(self.spawned, [])

    def test_trouble_never_stops_the_claim(self):
        with mock.patch.object(sl, "spawn_detached", side_effect=OSError("no")):
            self.assertIsNone(self.go())


class Glass(Base, Http):
    """Break the glass never happens from the page: its button only shows the command, which asks for a word."""
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()
        self.page = sl.DashPage(sl.config_path(), self.port, TOKEN, "page").open()
        self.addCleanup(self.page.close)

    def test_the_pages_button_alone_changes_nothing(self):
        sid = self.session()
        for route in ("/api/break-glass", "/api/breakglass", "/api/glass", "/api/lockdown", "/api/mode"):
            for body in ({}, {"mode": "break-glass"}, {"confirm": True}):
                code, _ = self.http(route, body, session=sid)
                self.assertIn(code, (400, 403), (route, body))
        self.assertFalse(sl.lockdown())
        _, page = self.http("/?t=" + TOKEN, token=None, origin=False)
        glass = page.split("/* glass:", 1)[1].split("/* end glass */", 1)[0]
        self.assertNotIn("fetch(", glass)
        self.assertNotIn("api(", glass)
        self.assertIn("showModal", glass)

    def test_the_command_still_asks_for_the_word(self):
        code, out = self.cli("break-glass")              # no terminal here: refused, nothing changes
        self.assertNotEqual(code, 0, out)
        self.assertFalse(sl.lockdown())


class Tips(Base, Http):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()
        self.page = sl.DashPage(sl.config_path(), self.port, TOKEN, "page").open()
        self.addCleanup(self.page.close)

    def test_every_button_has_a_tip_read_by_screen_readers_and_keyboards(self):
        _, page = self.http("/?t=" + TOKEN, token=None, origin=False)
        html = page.split("<body>", 1)[1].split("<script>", 1)[0]
        buttons = re.findall(r"<button[^>]*>", html)
        self.assertTrue(buttons)
        self.assertEqual([b for b in buttons if "data-tip=" not in b], [])
        for x in ('id="h-bench" data-tip', 'id="h-run" data-tip', 'id="h-queue" data-tip', 'id="pulse" data-tip',
                  'id="gpu" data-tip', "aria-describedby", '"focusin"', "VIEW_TIPS", "Let me reorder"):
            self.assertIn(x, page)
        for tip in re.findall(r'data-tip="([^"]*)"', page):
            self.assertTrue(tip.endswith("."), tip)
        for ch in ("\u2014", "\u2013"):
            self.assertNotIn(ch, page)


if __name__ == "__main__":
    unittest.main()
