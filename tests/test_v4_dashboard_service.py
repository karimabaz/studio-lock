"""Studio Lock 4: the dashboard with no window to keep open. `dashboard` returns at once and the page lives in the
service or a small background page process; the page closes after a while with no visit; its key sits only in a
private file; reordering needs the person's own proof for that one page (two words typed into a window Studio Lock
opens), which an agent holding every file still can't give; the "Studio Lock" shortcut and its undo on each system;
the service starting on the first claim, for this login only; Break the glass never happens from the page; and the
page's tooltips. Run: python -m unittest discover tests."""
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


class Background(Base, Http):
    """The real command, as an agent or the shortcut runs it."""
    def setUp(self):
        super().setUp()
        self.port = free_port()
        self.env["STUDIO_LOCK_DASH_IDLE"] = "600"
        self.addCleanup(self.stop_page)

    def stop_page(self):
        d = sl._read_json(os.path.join(self.home, sl.DASH_PAGE)) or {}
        kill(d.get("pid"))

    def page_record(self):
        return sl._read_json(os.path.join(self.home, sl.DASH_PAGE))

    def test_dashboard_returns_at_once_and_a_second_call_reuses_the_page(self):
        t0 = time.time()
        code, out = self.cli("dashboard", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 0, out)
        self.assertLess(time.time() - t0, 45)
        key = re.search(r"\?t=([\w-]+)", out).group(1)
        d = self.page_record()
        self.assertEqual((d["key"], d["port"], d["by"]), (key, self.port, "page"))
        self.assertTrue(sl.pid_alive(d["pid"]))         # the page lives on in its own process
        code, body = self.http("/api/alive", token=key)
        self.assertEqual((code, json.loads(body)), (200, {"ok": True}))
        code, out2 = self.cli("dashboard", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 0, out2)
        self.assertIn("already open", out2)
        self.assertIn("?t=" + key, out2)
        self.assertEqual(self.page_record()["pid"], d["pid"])

    def test_the_key_is_in_a_private_file_only(self):
        code, out = self.cli("dashboard", "--port", str(self.port), timeout=60)
        self.assertEqual(code, 0, out)
        d = self.page_record()
        if os.name != "nt":
            self.assertEqual(stat.S_IMODE(os.stat(os.path.join(self.home, sl.DASH_PAGE)).st_mode), 0o600)
        if sys.platform.startswith("linux"):            # not in the page process's command line or environment
            for part in ("cmdline", "environ"):
                with open("/proc/%d/%s" % (d["pid"], part), "rb") as f:
                    self.assertNotIn(d["key"].encode(), f.read(), part)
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
                 "for h in ({}, {'x-studio-session': sid}):\n"
                 "    for route, body in (('/api/order', {'keys': ['q000000']}), ('/api/settings', {'density': 'compact'})):\n"
                 "        r = urllib.request.Request(base + route, data=json.dumps(body).encode(), method='POST',\n"
                 "            headers=dict({'x-studio-token': d['key'], 'origin': base, 'content-type': 'application/json'}, **h))\n"
                 "        try:\n"
                 "            codes.append(o.open(r).status)\n"
                 "        except urllib.error.HTTPError as e:\n"
                 "            codes.append(e.code)\n"
                 "print(json.dumps(codes))\n")
        p = subprocess.run([sys.executable, "-c", agent, os.path.join(self.home, sl.DASH_PAGE)], capture_output=True,
                           text=True, timeout=60, env=dict(self.env, CLAUDECODE="1"))
        self.assertEqual(json.loads(p.stdout), [403, 403, 403, 403], p.stderr)
        self.assertFalse(os.path.exists(os.path.join(self.home, "priorities.json")))

    def test_the_page_closes_by_itself_after_no_visit(self):
        code, out = self.cli("dashboard", "--port", str(self.port), env={"STUDIO_LOCK_DASH_IDLE": "3"}, timeout=60)
        self.assertEqual(code, 0, out)
        pid = self.page_record()["pid"]
        self.assertTrue(wait_for(lambda: not os.path.exists(os.path.join(self.home, sl.DASH_PAGE)), 40))
        self.assertTrue(wait_for(lambda: not sl.pid_alive(pid), 20))
        with socket.socket() as s:                      # the port is closed again
            self.assertNotEqual(s.connect_ex(("127.0.0.1", self.port)), 0)

    def test_foreground_keeps_todays_behavior(self):
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(self.port)],
                             env=self.env, cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             stdin=subprocess.DEVNULL, text=True)
        self.addCleanup(p.stdout.close)
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        line = p.stdout.readline()
        self.assertIn("Ctrl+C stops it", line)
        self.assertIsNone(p.poll())                     # it stays, as before
        self.assertEqual(wait_for(lambda: (self.page_record() or {}).get("by")), "terminal")


class Open(Base):
    """dashboard_open in this process, with the pieces stood in for."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_it_asks_the_service_first_and_starts_nothing_of_its_own(self):
        calls = {"live": 0}

        def live():
            calls["live"] += 1
            return "http://127.0.0.1:1/?t=x" if os.path.exists(sl.path(sl.DASH_WANT)) else None
        with mock.patch.object(sl, "dashboard_live", live), mock.patch.object(sl, "service_alive", lambda: {"pid": 1}), \
                mock.patch.object(sl, "dashboard_spawn") as spawn, mock.patch("sys.stdout"):
            self.assertEqual(sl.dashboard_open(sl.config_path(), 8765, False), 0)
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
            self.assertEqual(sl.dashboard_open(sl.config_path(), 8765, False), 0)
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
            self.assertEqual(sl.dashboard_open(sl.config_path(), 8765, False), 1)
        self.assertIn("try --port", out[-1])

    def test_the_spawned_page_gets_no_agent_secrets_and_no_key_on_its_command_line(self):
        with mock.patch.dict(os.environ, {"ANTHROPIC_API_KEY": "sk-secret", "CLAUDECODE": "1",
                                          "GITHUB_TOKEN": "ghp-secret", "STUDIO_LOCK_TESTING": "0"}):
            env = sl.detached_env()
        for k in ("ANTHROPIC_API_KEY", "CLAUDECODE", "GITHUB_TOKEN"):
            self.assertNotIn(k, env)
        self.assertIn("STUDIO_LOCK_HOME", env)
        with mock.patch.object(sl, "spawn_detached", lambda argv, log, env: argv) as _:
            argv = sl.dashboard_spawn(sl.config_path(), 8765)
        self.assertIn("--serve", argv)
        self.assertFalse(any(re.match(r"^[A-Za-z0-9_-]{32}$", a) for a in argv))


class Idle(Base, Http):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()

    def test_requests_with_the_key_keep_it_open_and_others_do_not(self):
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

    def test_a_persons_terminal_page_never_closes_on_its_own(self):
        page = sl.DashPage(sl.config_path(), self.port, TOKEN, "terminal", idle=0.01)
        time.sleep(0.05)
        self.assertFalse(page.idle())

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
            self.assertEqual(self.http("/api/alive", token=d["key"])[0], 200)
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


class Proof(Base, Http):
    """Reordering from a page needs the person's two words, typed into the window Studio Lock opens."""
    def setUp(self):
        super().setUp()
        self.in_home()
        self.port = free_port()
        self.typed = {"text": None, "why": "closed"}
        self.window_opened = threading.Event()
        self.answer = threading.Event()

        def window(text, seconds):                      # the window: only what is typed into it comes back
            self.window_opened.set()
            self.answer.wait(10)
            return (self.typed["text"], None) if self.typed["text"] is not None else (None, self.typed["why"])
        self.page = sl.DashPage(sl.config_path(), self.port, TOKEN, "page", asker=window).open()
        self.addCleanup(self.page.close)

    def ask(self, sid):
        code, body = self.http("/api/person/ask", {}, session=sid)
        self.assertEqual(code, 200, body)
        return json.loads(body)

    def settle(self, sid):
        self.answer.set()
        return wait_for(lambda: (lambda v: v if v["state"] != "asking" else None)(
            json.loads(self.http("/api/person", session=sid)[1])), 10)

    def test_the_two_words_typed_in_the_window_let_that_page_reorder_and_no_other(self):
        mine, agents = self.session(), self.session()
        got = self.ask(mine)
        self.assertEqual(got["state"], "asking")
        self.assertRegex(got["word"], r"^[a-z]+ [a-z]+$")
        self.assertTrue(self.window_opened.wait(5))
        self.typed["text"] = "  " + got["word"].upper() + " "   # as a person types it: case and spaces don't matter
        self.assertEqual(self.settle(mine)["state"], "granted")
        status = json.loads(self.http("/api/status", session=mine)[1])["dashboard"]
        self.assertTrue(status["reorder"])
        self.assertFalse(json.loads(self.http("/api/status", session=agents)[1])["dashboard"]["reorder"])
        code, body = self.http("/api/settings", {"density": "compact"}, session=mine)
        self.assertEqual(code, 200, body)
        for sid in (agents, None, "x" * 32):            # the key alone, another session, a made-up one
            self.assertEqual(self.http("/api/settings", {"density": "roomy"}, session=sid)[0], 403)
        self.assertEqual(sl.dashboard_settings()["density"], "compact")

    def test_an_agents_own_ask_gets_nothing_from_what_the_person_types(self):
        agents = self.session()
        got = self.ask(agents)
        self.assertTrue(self.window_opened.wait(5))
        self.typed["text"] = "amber basil" if got["word"] != "amber basil" else "cedar delta"
        v = self.settle(agents)
        self.assertEqual((v["state"], v["reorder"]), ("refused", False))
        self.assertIn("didn't match", v["why"])

    def test_a_closed_window_refuses(self):
        sid = self.session()
        self.ask(sid)
        self.typed["why"] = "the window was closed without an answer"
        v = self.settle(sid)
        self.assertEqual((v["state"], v["reorder"]), ("refused", False))

    def test_two_asks_at_once_cancel_both(self):
        a, b = self.session(), self.session()
        self.ask(a)
        got = self.ask(b)
        self.assertEqual(got["state"], "canceled")
        self.assertEqual(json.loads(self.http("/api/person", session=a)[1])["state"], "canceled")
        self.answer.set()

    def test_the_word_is_shown_only_to_the_page_that_asked(self):
        mine, agents = self.session(), self.session()
        word = self.ask(mine)["word"]
        self.assertNotIn("word", json.loads(self.http("/api/person", session=agents)[1]))
        self.assertNotIn(word, self.http("/api/status", session=agents)[1])
        self.answer.set()

    def test_no_session_secret_or_word_is_written_anywhere(self):
        sid = self.session()
        word = self.ask(sid)["word"]
        self.typed["text"] = word
        self.settle(sid)
        for root, _, files in os.walk(self.home):
            for n in files:
                with open(os.path.join(root, n), "rb") as f:
                    data = f.read()
                self.assertNotIn(sid.encode(), data, n)
                self.assertNotIn(word.encode(), data, n)

    def test_asking_needs_the_key_the_origin_and_a_session(self):
        sid = self.session()
        self.assertEqual(self.http("/api/person/ask", {}, session=sid, token="bad" * 11)[0], 403)
        self.assertEqual(self.http("/api/person/ask", {}, session=sid, origin=False)[0], 403)
        self.assertEqual(self.http("/api/person/ask", {})[0], 403)
        self.assertFalse(self.window_opened.is_set())


class Window(Base):
    """The window comes only from a program the system owns; an agent's program first in PATH never answers."""
    def test_a_program_anyone_could_have_put_there_is_not_the_systems(self):
        if os.name == "nt":
            self.skipTest("Windows uses its own console for the window")
        d = tempfile.mkdtemp()
        self.addCleanup(lambda: (os.remove(os.path.join(d, "zenity")), os.rmdir(d)))
        with open(os.path.join(d, "zenity"), "w") as f:
            f.write("#!/bin/sh\necho amber basil\n")
        os.chmod(os.path.join(d, "zenity"), 0o755)
        self.assertIsNone(sl._system_program(os.path.join(d, "zenity")))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux's window")
    def test_linux_without_a_desktop_says_so_and_names_the_terminal_way(self):
        with mock.patch.dict(os.environ, {"DISPLAY": "", "WAYLAND_DISPLAY": ""}):
            argv, why = sl.person_window_command("x", 10)
            got, why2 = sl.person_window("x", 10)
        self.assertIsNone(argv)
        self.assertIsNone(got)
        self.assertIn("--foreground", why2)

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux's window")
    def test_linux_uses_the_systems_zenity_by_its_full_path(self):
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(sl, "_system_program", lambda p: p if p == "/usr/bin/zenity" else None):
            argv, kw = sl.person_window_command("Type it", 30)
        self.assertEqual(argv[0], "/usr/bin/zenity")
        self.assertIn("--entry", argv)

    @unittest.skipUnless(sys.platform == "darwin", "macOS's window")
    def test_macos_uses_osascript_from_the_system(self):
        argv, kw = sl.person_window_command("Type it", 30)
        self.assertEqual(argv[0], "/usr/bin/osascript")
        self.assertEqual(argv[-1], "Type it")

    @unittest.skipUnless(os.name == "nt", "Windows' console")
    def test_windows_opens_a_new_console_with_python(self):
        argv, kw = sl.person_window_command("Type it", 30)
        self.assertTrue(argv[0].lower().endswith("python.exe"), argv[0])
        self.assertIn("--ask-window", argv)
        self.assertTrue(kw["creationflags"] & 0x10)


class Shortcut(unittest.TestCase):
    """The "Studio Lock" shortcut on each system, in a throwaway home; undo takes back only Studio Lock's own."""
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

    def plan(self, py="/usr/bin/python3", script="/opt/sl/studio_lock.py"):
        return sl.shortcut_plan(py=py, script=script, home=self.home)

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
            plan = self.plan()
            self.assertEqual(sl.shortcut_state(plan), "missing")
            state, msg, made = sl.setup_shortcut(plan=plan)
            self.assertEqual(state, "done", msg)
            self.assertEqual(sl.shortcut_state(plan), "installed")
            for f, text, mode in plan["files"]:
                with open(f) as fh:
                    self.assertEqual(fh.read(), text)
                self.assertIn("dashboard --open", text) if f.endswith(("studio-lock", ".desktop")) else None
                if os.name != "nt":                     # Windows has no such modes
                    self.assertEqual(stat.S_IMODE(os.stat(f).st_mode), mode)
            self.assertEqual(sl.setup_shortcut(plan=plan)[0], "installed")
            moved = self.plan(py="/opt/py/bin/python3.13", script="/home/x/My Tools/studio_lock.py")
            self.assertEqual(sl.shortcut_state(moved), "stale")      # Studio Lock's own, other paths
            self.assertEqual(sl.setup_shortcut(plan=moved)[0], "done")
            self.assertEqual(sl.shortcut_state(moved), "installed")
            self.assertIn("removed", sl.setup_shortcut_undo(plan=moved, made=made))
            for f, _, _ in moved["files"]:
                self.assertFalse(os.path.lexists(f))
            for d in made:
                self.assertFalse(os.path.exists(d), d)
            self.assertTrue(os.path.isdir(self.home))
            self.assertIsNone(sl.setup_shortcut_undo(plan=moved))
            return plan
        return self.run_system(name, go)

    def test_linux_desktop_file(self):
        plan = self.check_posix("linux")
        self.assertTrue(plan["files"][0][0].endswith(os.path.join(".local", "share", "applications",
                                                                  "studio-lock.desktop")))
        self.assertIn("Terminal=false", plan["files"][0][1])

    def test_macos_app_in_the_persons_applications(self):
        plan = self.check_posix("darwin")
        self.assertTrue(plan["bundle"].endswith(os.path.join("Applications", "Studio Lock.app")))
        self.assertFalse(os.path.exists(plan["bundle"]))

    def test_a_file_someone_edited_is_left_alone(self):
        def go():
            plan = self.plan()
            sl.setup_shortcut(plan=plan)
            f = plan["files"][0][0]
            with open(f, "a") as fh:
                fh.write("Icon=mine\n")
            self.assertEqual(sl.shortcut_state(plan), "other")
            self.assertIn("left alone", sl.setup_shortcut_undo(plan=plan))
            self.assertTrue(os.path.exists(f))
            self.assertEqual(sl.setup_shortcut(plan=plan)[0], "other")
            with open(f) as fh:
                self.assertIn("Icon=mine", fh.read())
        self.run_system("linux", go)

    def test_someone_elses_file_in_its_place_is_never_overwritten(self):
        def go():
            plan = self.plan()
            os.makedirs(os.path.dirname(plan["files"][0][0]))
            with open(plan["files"][0][0], "w") as fh:
                fh.write("[Desktop Entry]\nName=Mine\n")
            self.assertEqual(sl.setup_shortcut(plan=plan)[0], "other")
            with open(plan["files"][0][0]) as fh:
                self.assertEqual(fh.read(), "[Desktop Entry]\nName=Mine\n")
        self.run_system("linux", go)

    def test_a_folder_that_was_already_there_stays(self):
        def go():
            plan = self.plan()
            os.makedirs(plan["dir"])
            state, msg, made = sl.setup_shortcut(plan=plan)
            self.assertEqual(made, [])
            sl.setup_shortcut_undo(plan=plan, made=made)
            self.assertTrue(os.path.isdir(plan["dir"]))
        self.run_system("linux", go)

    def test_windows_start_menu_link(self):
        links = {}

        def win(action, p, target=None, args=None):    # stands in for WScript.Shell
            if action == "write":
                with open(p, "wb") as f:
                    f.write(b"L\0\0\0")
                links[p] = (target, args)
                return None
            return links.get(p)

        def go():
            plan = self.plan(py="C:\\Python313\\pythonw.exe", script="C:\\Users\\k\\studio_lock.py")
            f = plan["files"][0][0]
            self.assertIn(os.path.join("Start Menu", "Programs", "Studio Lock.lnk"), f)
            self.assertEqual(plan["windows"], ("C:\\Python313\\pythonw.exe", "C:\\Users\\k\\studio_lock.py dashboard --open"))
            self.assertEqual(sl.setup_shortcut(plan=plan, win=win)[0], "done")
            self.assertEqual(sl.shortcut_state(plan, read=win), "installed")
            links[f] = ("C:\\Other\\pythonw.exe", '"C:\\Users\\k\\My Tools\\studio_lock.py" dashboard --open')
            self.assertEqual(sl.shortcut_state(plan, read=win), "stale")
            links[f] = ("C:\\Windows\\notepad.exe", "x")
            self.assertEqual(sl.shortcut_state(plan, read=win), "other")
            self.assertIn("left alone", sl.setup_shortcut_undo(plan=plan, win=win))
            self.assertTrue(os.path.exists(f))
            links[f] = plan["windows"]
            self.assertIn("removed", sl.setup_shortcut_undo(plan=plan, win=win))
            self.assertFalse(os.path.exists(f))
        self.run_system("windows", go)


    @unittest.skipUnless(os.name == "nt", "a real Start menu link needs Windows")
    def test_windows_real_link_through_wscript_shell(self):
        def go():
            plan = self.plan(py=sys.executable, script=SCRIPT)
            state, msg, made = sl.setup_shortcut(plan=plan)
            self.assertEqual(state, "done", msg)
            self.assertEqual(sl.shortcut_state(plan), "installed")
            self.assertEqual(sl.setup_shortcut(plan=plan)[0], "installed")
            self.assertIn("removed", sl.setup_shortcut_undo(plan=plan, made=made))
            self.assertFalse(os.path.exists(plan["files"][0][0]))
        self.run_system("windows", go)


class Autostart(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.spawned = []
        p = mock.patch.object(sl, "spawn_detached", lambda argv, log, env: self.spawned.append((argv, env)) or
                              mock.Mock(pid=4242))
        p.start()
        self.addCleanup(p.stop)

    def live(self, **more):
        return [mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "0", "ANTHROPIC_API_KEY": "sk-x"}),
                mock.patch.object(sl, "_throwaway_home", lambda: False), mock.patch.object(sl, "in_wsl", lambda: False),
                mock.patch.object(sl, "service_alive", more.get("alive", lambda: None)),
                mock.patch.object(sl, "agent_here", lambda: None)]

    def go(self, cfg=None, **more):
        ps = self.live(**more)
        for p in ps:
            p.start()
        try:
            return sl.service_autostart(cfg or {})
        finally:
            for p in reversed(ps):
                p.stop()

    def test_the_first_claim_starts_the_service_for_this_login_only(self):
        self.assertIsNotNone(self.go())
        argv, env = self.spawned[0]
        self.assertEqual(argv[-2:], ["service", "run"])
        self.assertNotIn("--env-file", argv)
        self.assertNotIn("ANTHROPIC_API_KEY", env)
        self.assertIsNone(self.go())                    # once a minute at most
        self.assertEqual(len(self.spawned), 1)

    def test_not_when_it_runs_turned_off_or_in_a_test(self):
        self.assertIsNone(self.go(alive=lambda: {"pid": 1}))
        self.assertIsNone(self.go(cfg={"service_autostart": False}))
        self.assertIsNone(sl.service_autostart({}))     # STUDIO_LOCK_TESTING=1 in a throwaway home
        self.assertEqual(self.spawned, [])

    def test_it_writes_no_login_item(self):
        with mock.patch.object(sl, "service_plan", side_effect=AssertionError("no login item")), \
                mock.patch.object(subprocess, "run", side_effect=AssertionError("no schtasks, launchctl or systemctl")):
            self.assertIsNotNone(self.go())
        self.assertFalse(os.path.exists(sl.path("service-env.json")))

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
        for x in ('id="h-bench" data-tip', 'id="h-run" data-tip', 'id="h-wait" data-tip', 'id="pulse" data-tip',
                  'id="gpu" data-tip', "aria-describedby", '"focusin"', "VIEW_TIPS", "Let me reorder"):
            self.assertIn(x, page)
        for tip in re.findall(r'data-tip="([^"]*)"', page):
            self.assertTrue(tip.endswith("."), tip)
        for ch in ("\u2014", "\u2013"):
            self.assertNotIn(ch, page)


if __name__ == "__main__":
    unittest.main()
