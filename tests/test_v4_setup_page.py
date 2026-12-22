"""Studio Lock's own icon, its Desktop icon, and "Setup on this computer" on the page (Dec 21, 2026): the person adds or
removes the Start menu entry and the Desktop icon, undoes setup and links OpenClaw's plugin without a terminal. Each
change needs the person's Yes; undo takes back only what is Studio Lock's own. No test touches a real Desktop, Start
menu, agent tool or service. Run: python -m unittest discover tests."""
import json
import os
import re
import struct
import subprocess
import sys
import unittest
import zlib
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_dashboard_service import Shortcut as ShortcutBase  # noqa: E402
from test_v4_m5_dashboard import TOKEN, free_port  # noqa: E402
from test_v4_m5_setup import tree_home  # noqa: E402
from test_v4_reorder_click import Box  # noqa: E402
from test_v4_sandboxes import SandboxSetupBase, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"
REAL = sl.setup_shortcut, sl.setup_shortcut_undo            # (the sandboxes' base puts stand-ins in their place)


def png_rows(data):
    """A PNG's (width, height, rows of RGBA) with only the standard library (filter 0, as Studio Lock writes it)."""
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    at, body, w, h = 8, b"", 0, 0
    while at < len(data):
        n, kind = struct.unpack(">I4s", data[at:at + 8])
        part = data[at + 8:at + 8 + n]
        assert struct.unpack(">I", data[at + 8 + n:at + 12 + n])[0] == zlib.crc32(kind + part) & 0xffffffff
        if kind == b"IHDR":
            w, h = struct.unpack(">II", part[:8])
        body += part if kind == b"IDAT" else b""
        at += 12 + n
    raw = zlib.decompress(body)
    rows = [raw[y * (4 * w + 1) + 1:(y + 1) * (4 * w + 1)] for y in range(h)]
    return w, h, [[tuple(r[4 * x:4 * x + 4]) for x in range(w)] for r in rows]


class Icon(unittest.TestCase):
    def test_its_shapes_are_the_logos(self):
        with open(os.path.join(ROOT, "assets", "logo.svg"), encoding="utf-8") as f:
            logo = f.read()
        shapes = []
        for m in re.findall(r"<rect ([^>]*)/>", logo):
            a = dict(re.findall(r'(\w+)="([^"]*)"', m))
            shapes.append(tuple(float(a.get(k, 0)) for k in ("x", "y", "width", "height", "rx")) + (
                int(a["fill"][1:], 16),))
        self.assertEqual([tuple(map(float, x[:5])) + x[5:] for x in sl.ICON_SHAPES], shapes)
        self.assertEqual(re.findall(r'fill="(#\w+)"', sl.icon_svg()), re.findall(r'fill="(#\w+)"', logo))

    def test_the_windows_and_mac_files_hold_real_pictures_and_stay_small(self):
        ico = sl.icon_ico()
        self.assertLess(len(ico), 32 * 1024)
        zero, kind, count = struct.unpack("<HHH", ico[:6])
        self.assertEqual((zero, kind, count), (0, 1, 5))
        sizes = []
        for i in range(count):
            w, h, _, _, planes, bits, n, at = struct.unpack("<BBBBHHII", ico[6 + 16 * i:22 + 16 * i])
            data = ico[at:at + n]
            self.assertEqual((w, len(data), planes, bits), (h, n, 1, 32))
            sizes.append(w or 256)
            if w:                                           # a bitmap, bottom row first, blue green red alpha
                self.assertEqual(struct.unpack("<IiiHH", data[:16]), (40, w, 2 * w, 1, 32))
                self.assertEqual(n, 40 + 4 * w * w + (w + 31) // 32 * 4 * w)
                px = data[40 + 4 * (w * (w // 2) + 1):][:4]
                self.assertEqual(px[3], 255)
            else:
                w, h, rows = png_rows(data)
                self.assertEqual((w, h), (256, 256))
                self.assertEqual(rows[0][0][3], 0)                              # round corners: clear
                self.assertEqual(rows[82][100], (0xF2, 0xB2, 0x30, 255))         # the yellow bar
                self.assertEqual(rows[128][194], (0xF4, 0xF2, 0xEF, 255))        # the white post
        self.assertEqual(sizes, [16, 24, 32, 48, 256])
        icns = sl.icon_icns()
        self.assertEqual((icns[:4], struct.unpack(">I", icns[4:8])[0]), (b"icns", len(icns)))
        self.assertEqual((icns[8:12], png_rows(icns[16:8 + struct.unpack(">I", icns[12:16])[0]])[:2]),
                         (b"ic07", (128, 128)))

    @unittest.skipUnless(sys.platform == "win32", "Windows reads its own icon format")
    def test_windows_itself_loads_the_icon(self):
        import ctypes
        import tempfile
        d = tempfile.mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        p = os.path.join(d, "studio-lock.ico")
        with open(p, "wb") as f:
            f.write(sl.icon_ico())
        u32 = ctypes.WinDLL("user32")
        u32.LoadImageW.restype = ctypes.c_void_p
        for n in (16, 32, 48, 256):
            self.assertTrue(u32.LoadImageW(None, ctypes.c_wchar_p(p), 1, n, n, 0x10), n)    # IMAGE_ICON, from a file


class Desktop(ShortcutBase):
    """The Desktop icon on each system, in a throwaway home."""
    def desk(self):
        d = os.path.join(self.home, "Desktop")
        os.makedirs(d, exist_ok=True)
        return d

    def plan(self, **kw):
        return sl.shortcut_plan("desktop", py=kw.get("py", "/usr/bin/python3"), script="/opt/sl/studio_lock.py",
                                home=self.home)

    def test_linux_and_mac_make_it_with_the_icon_and_take_it_back(self):
        for system in ("linux", "darwin"):
            def go():
                desk = self.desk()
                keep = os.path.join(desk, "mine.txt")
                with open(keep, "w") as f:
                    f.write("x")
                plan = self.plan()
                self.assertTrue(plan["files"][0][0].startswith(desk))
                with mock.patch.object(sl, "_which", lambda n: None):
                    state, msg, made = sl.setup_shortcut(plans=[plan])
                self.assertEqual((state, sl.shortcut_state(plan)), ("done", "installed"), msg)
                self.assertIn("Studio Lock on the desktop: added", msg)
                if system == "linux":
                    icon = re.search(r"(?m)^Icon=(.*)$", plan["files"][0][1]).group(1)
                    with open(icon, encoding="utf-8") as f:
                        self.assertIn("<svg", f.read())
                    self.assertEqual(plan["files"][0][2], 0o755)     # a desktop starts only what may be executed
                else:
                    with open(os.path.join(plan["bundle"], "Contents", "Resources", "studio-lock.icns"), "rb") as f:
                        self.assertEqual(f.read(4), b"icns")
                    self.assertIn("<key>CFBundleIconFile</key><string>studio-lock</string>", plan["files"][0][1])
                self.assertIn("removed", sl.setup_shortcut_undo(plans=[plan], made=made))
                self.assertEqual(os.listdir(desk), ["mine.txt"])
                if plan.get("icon"):
                    self.assertFalse(os.path.exists(plan["icon"][0]))
            self.run_system(system, go)

    def test_the_real_desktop_is_found_where_it_was_moved(self):
        def linux():
            moved = os.path.join(self.home, "Bureau \u00e9")
            os.makedirs(moved)
            self.desk()
            cfg = os.path.join(self.home, "cfg")
            os.makedirs(cfg)
            for line, want in (('XDG_DESKTOP_DIR="$HOME/Bureau \u00e9"', moved), ('XDG_DESKTOP_DIR="$HOME/"', None),
                               ('XDG_DESKTOP_DIR="$HOME/gone"', None), ("# nothing", os.path.join(self.home, "Desktop"))):
                with open(os.path.join(cfg, "user-dirs.dirs"), "w", encoding="utf-8") as f:
                    f.write("# written by xdg-user-dirs-update\n%s\n" % line)
                with mock.patch.dict(os.environ, {"XDG_CONFIG_HOME": cfg}):
                    got = sl.desktop_dir(self.home)
                self.assertEqual(got and os.path.normpath(got), want and os.path.normpath(want), line)
        self.run_system("linux", linux)

        def windows():                                      # OneDrive moved it: Windows says where, never a guess
            moved = os.path.join(self.home, "OneDrive", "Desktop")
            os.makedirs(moved)
            asked = []
            with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "0"}), \
                    mock.patch.object(sl, "_win_known_folder", lambda g: asked.append(g) or moved):
                self.assertEqual(sl.desktop_dir(), moved)
                plan = sl.shortcut_plan("desktop", py="C:\\Py\\pythonw.exe", script="C:\\k\\studio_lock.py")
            self.assertEqual(plan["files"][0][0], os.path.join(moved, "Studio Lock.lnk"))
            self.assertEqual(plan["windows"][1], "-I C:\\k\\studio_lock.py dashboard --open")
            self.assertEqual(asked[0].upper(), "B4BFCC3A-DB2C-424C-B029-7FE99A87C641")      # FOLDERID_Desktop
            with mock.patch.object(sl, "desktop_dir", lambda home=None: None):
                self.assertEqual([p["kind"] for p in sl.shortcut_plans()], ["open", "reorder", "bench"])
        self.run_system("windows", windows)

    def test_a_shortcut_of_an_earlier_build_is_known_and_brought_up_to_date(self):
        for system in ("linux", "darwin"):
            def go():
                for kind in sl.SHORTCUT_KINDS:
                    old = sl.shortcut_plan(kind, py="/usr/bin/python3", script="/opt/s.py", home=self.home, earlier=True)
                    new = sl.shortcut_plan(kind, py="/usr/bin/python3", script="/opt/s.py", home=self.home)
                    sl.shortcut_write(dict(old, icon=None))
                    self.assertEqual(sl.shortcut_state(new), "stale", kind)
                    self.assertEqual(sl.setup_shortcut(plans=[new])[0], "done")
                    self.assertEqual(sl.shortcut_state(new), "installed")
                    sl.setup_shortcut_undo(plans=[new])
            self.run_system(system, go)

    def test_an_icon_the_person_chose_is_left_alone(self):
        def go():
            self.desk()
            plan = self.plan()
            sl.setup_shortcut(plans=[plan])
            f = plan["files"][0][0]
            with open(f, encoding="utf-8") as fh:
                text = fh.read()
            with open(f, "w", encoding="utf-8") as fh:
                fh.write(re.sub(r"(?m)^Icon=.*$", "Icon=/home/me/cat.png", text))
            self.assertEqual(sl.shortcut_state(plan), "other")
            self.assertIn("left alone", sl.setup_shortcut_undo(plans=[plan]))
            self.assertTrue(os.path.exists(f))
        self.run_system("linux", go)

    def test_nothing_says_asks_your_word_any_more(self):
        for text in list(sl.SHORTCUT_SAYS.values()) + [sl.setup_shortcut(dry_run=True, plans=self.run_system(
                "linux", self.plans))[1]]:
            self.assertNotIn("your word", text)
        self.assertIn("Yes in a Studio Lock box", sl.SHORTCUT_SAYS["reorder"])


class SetupPage(SandboxSetupBase):
    """The page's own section, with setup's files in a throwaway home."""
    def setUp(self):
        super().setUp()
        self.links = set()
        for name, value in (("setup_shortcut", self.real_shortcut), ("setup_shortcut_undo", self.real_undo),
                            ("agent_here", lambda *a: None), ("_real_script", lambda: self.h("sl", "studio_lock.py"))):
            p = mock.patch.object(sl, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.port = free_port()
        self.server = sl.dashboard_server(None, self.port, TOKEN, {"on": False}, sessions=sl.DashSessions())
        import threading
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.box_ = Box(say=True)
        p = mock.patch.object(sl, "ask_on_screen", lambda *a, **k: self.box_(*a, **k))
        p.start()
        self.addCleanup(p.stop)

    def state(self, plan, read=None):
        return "installed" if plan["files"][0][0] in self.links else "missing"

    def real_shortcut(self, dry_run=False, plans=None, win=None, by=None):
        self.links |= {p["files"][0][0] for p in plans or sl.shortcut_plans()}
        return "done", "Studio Lock shortcuts: added.", []

    def real_undo(self, dry_run=False, plans=None, made=(), win=None, by=None):
        self.links -= {p["files"][0][0] for p in plans or sl.shortcut_plans()}
        return "Studio Lock shortcuts: Studio Lock: removed."

    def call(self, route, body=None, session=None):
        import urllib.error
        import urllib.request
        base = "http://127.0.0.1:%d" % self.port
        h = {"x-studio-token": TOKEN, "origin": base, "content-type": "application/json"}
        h.update({"x-studio-session": session} if session else {})
        req = urllib.request.Request(base + route, headers=h, data=None if body is None else json.dumps(body).encode(),
                                     method="GET" if body is None else "POST")
        try:
            with urllib.request.urlopen(req, timeout=60) as r:
                return r.status, json.loads(r.read())
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read())

    def session(self):
        return self.call("/api/session")[1]["session"]

    def act(self, do, session):
        return self.call("/api/act", {"do": do, "words": "red fox"}, session)

    def test_shortcuts_show_and_change_only_on_a_granted_page(self):
        os.makedirs(self.h("Desktop"))
        with mock.patch.object(sl, "shortcut_state", self.state):
            got = self.call("/api/setup")[1]
            self.assertEqual([[b["text"] for b in x["buttons"]] for x in got["rows"]], [["Add"], ["Add"], []])
            self.assertEqual(got["rows"][1]["buttons"][0]["body"], {"do": "shortcuts", "op": "add", "which": "desktop"})
            got = got["shortcuts"]
            self.assertEqual([(x["which"], x["state"]) for x in got], [("menu", "missing"), ("desktop", "missing")])
            mine, body = self.session(), {"do": "shortcuts", "op": "add", "which": "desktop"}
            self.assertEqual(self.call("/api/person", body, mine)[0], 403)      # the page's key alone changes nothing
            self.assertEqual(self.links, set())
            self.assertEqual(self.call("/api/reorder/ask", {"words": "red fox"}, mine)[0], 200)
            self.assertEqual(self.call("/api/person", body, mine), (200, {"done": "The Desktop icon is there now."}))
            got = self.call("/api/setup")[1]["shortcuts"]
            self.assertEqual([x["state"] for x in got], ["missing", "installed"])
            self.assertEqual(self.call("/api/person", dict(body, which="menu"), mine)[0], 200)
            self.assertEqual(self.call("/api/person", dict(body, op="remove"), mine),
                             (200, {"done": "The Desktop icon is gone."}))
            self.assertEqual([x["state"] for x in self.call("/api/setup")[1]["shortcuts"]], ["installed", "missing"])
            for bad in ({"which": "all"}, {"op": "x"}, {"path": "/etc"}):
                self.assertEqual(self.call("/api/person", dict(body, **bad), mine)[0], 400, bad)

    def test_undo_setup_from_the_page_is_the_same_exact_undo(self):
        self.write(self.h(".codex", "config.toml"), "model = \"o5\"\n")
        self.write(self.h(".claude", "settings.json"), '{\n  "model": "x"\n}\n')
        before = tree_home(self.home)
        with mock.patch.object(sl, "shortcut_state", self.state):
            code, out = self.run_setup(yes=True)
            self.assertEqual(code, 0, out)
            self.assertNotEqual(tree_home(self.home), before)
            got = self.call("/api/setup")[1]
            self.assertEqual(got["tools"], ["Claude Code", "Codex"])
            undo = got["rows"][-1]["buttons"]
            self.assertEqual([(b["text"], b["body"], b["box"]) for b in undo],
                             [("Undo setup", {"do": "undo_setup"}, True)])
            mine = self.session()
            self.box_ = Box(say=False)
            self.assertEqual(self.act("undo_setup", mine)[1]["error"], "no")
            self.assertEqual(self.call("/api/setup")[1]["tools"], ["Claude Code", "Codex"])
            os.remove(sl.path(sl.ScreenAsk.COOL))
            self.box_ = Box(say=True)
            code, got = self.act("undo_setup", mine)
        self.assertEqual(code, 200, got)
        text = self.box_.asked[0][0]
        self.assertIn("(Claude Code, Codex)", text)
        self.assertIn('"red fox"', text)
        self.assertIn("Undone", got["done"])
        self.assertNotIn("---", got["done"])                                      # no diffs on the page
        self.assertEqual({k: v for k, v in tree_home(self.home).items() if ".config" not in k},
                         {k: v for k, v in before.items() if ".config" not in k})
        self.assertEqual(self.links, set())
        with open(sl.private_file("setup-undo.log", sl.path("setup-undo.log")), encoding="utf-8") as f:
            self.assertIn("Undone:", f.read())
        with mock.patch.object(sl, "ask_on_screen", lambda *a, **k: None):         # no screen: the command, as before
            code, got = self.act("undo_setup", mine)
        self.assertEqual((code, got["error"]), (403, "no_screen"))
        self.assertTrue(got["how"].endswith(" setup --undo"))

    def test_the_service_that_hosts_the_page_lets_it_answer_before_it_ends(self):
        plan = {"file": self.h("unit"), "uninstall": [["never", "run"]], "where": "a test"}
        self.write(plan["file"], "x")
        self.addCleanup(sl._SERVICE_END.clear)
        with mock.patch.object(sl, "service_plan", lambda f: plan), \
                mock.patch.object(sl, "setup_service_state", lambda p: "installed"), \
                mock.patch.object(sl, "service_alive", lambda: {"pid": os.getpid()}):
            self.assertIn("removed", sl.setup_service_undo())
        ran = [" ".join(c) for c in getattr(self, "system_commands", [])]
        self.assertFalse([c for c in ran if "never" in c or "--now" in c or "/End" in c or "bootout" in c], ran)
        self.assertFalse(os.path.exists(plan["file"]))
        self.assertGreater(sl._SERVICE_END["at"], 0)
        sl._SERVICE_END["at"] = 0                                                  # its loop ends by itself
        with mock.patch.object(sl, "guard_tick", lambda **k: None), mock.patch.object(sl, "service_pass", lambda c: None), \
                mock.patch.object(sl, "SERVICE_TASKS", []), mock.patch.object(sl, "service_alive", lambda: None):
            self.assertEqual(sl.service_run(seconds=30), 0)

    def claw(self, code=0, said=""):
        calls = []

        def run(argv, **kw):
            calls.append((argv, kw.get("stdin")))
            return mock.Mock(returncode=code, stdout="", stderr=said)
        for name, value in (("agent_exe", lambda prog, parents=None: "/usr/bin/openclaw"), ("run_quiet", run)):
            p = mock.patch.object(sl, name, value)
            p.start()
            self.addCleanup(p.stop)
        return calls

    def test_openclaws_plugin_is_linked_by_openclaw_itself_after_yes(self):
        mine = self.session()
        self.assertIsNone(self.call("/api/setup")[1]["openclaw"])                 # setup made no plugin here
        os.makedirs(self.h(".openclaw"))
        self.assertEqual(self.run_setup(tools=["openclaw"], yes=True)[0], 0)
        calls = self.claw()
        self.assertEqual(self.call("/api/setup")[1]["openclaw"], {"linked": None, "can": True})
        self.box_ = Box(say=False)
        self.assertEqual(self.act("openclaw_link", mine)[1]["error"], "no")
        self.assertEqual(calls, [])
        os.remove(sl.path(sl.ScreenAsk.COOL))
        self.box_ = Box(say=True)
        code, got = self.act("openclaw_link", mine)
        self.assertEqual(code, 200, got)
        d = self.h(".openclaw", "studio-lock")
        self.assertEqual([c[0][1:] for c in calls], [["plugins", "install", "--link", d, "--force"],
                                                     ["plugins", "enable", "studio-lock"]])
        self.assertTrue(all(c[1] == subprocess.DEVNULL for c in calls))           # it can ask nothing and accept nothing
        self.assertNotIn("--accept", json.dumps([c[0] for c in calls]))
        self.assertIn("openclaw plugins install --link", self.box_.asked[0][0])
        got = self.call("/api/setup")[1]
        self.assertTrue(got["openclaw"]["linked"])
        self.assertEqual([b["body"] for x in got["rows"] if x["name"] == "OpenClaw plugin" for b in x["buttons"]],
                         [{"do": "openclaw_unlink"}])
        del calls[:]
        with mock.patch.object(sl, "shortcut_state", self.state):
            self.assertEqual(self.act("undo_setup", mine)[0], 200)                # undo takes the link out too
        self.assertEqual([c[0][1:] for c in calls], [["plugins", "uninstall", "studio-lock", "--keep-files", "--force"]])

    def test_what_openclaw_refuses_is_shown_and_not_called_linked(self):
        os.makedirs(self.h(".openclaw"))
        self.run_setup(tools=["openclaw"], yes=True)
        self.claw(code=1, said="plugin needs capabilities: exec")
        code, got = self.act("openclaw_link", self.session())
        self.assertEqual(code, 409)
        self.assertIn("OpenClaw said: plugin needs capabilities", got["error"])
        self.assertIsNone(self.call("/api/setup")[1]["openclaw"]["linked"])
        with mock.patch.object(sl, "agent_exe", lambda prog, parents=None: None):
            self.assertIn("isn't on this computer's PATH", sl.claw_change("link")[1])

    def test_a_paired_phone_never_sees_or_changes_setup(self):
        self.assertNotIn("/api/setup", sl.DASH_REMOTE_GET)
        self.assertFalse({"/api/person", "/api/act"} & set(sl.DASH_REMOTE_POST))
        self.assertIn('id="setup-list"', sl.DASHBOARD_HTML)


class Missing(SandboxSetupBase):
    """The Overview's quiet line when a shortcut went missing, and shortcuts brought up to date by themselves
    (Dec 21, 2026)."""
    def setUp(self):
        super().setUp()
        for name, value in (("_win_shortcut", self.link), ("agent_here", lambda *a: None), ("SCRIPT_FILE", self.h("sl", "studio_lock.py")),
                            ("setup_shortcut", REAL[0]), ("setup_shortcut_undo", REAL[1]), ("_which", lambda n: None)):
            p = mock.patch.object(sl, name, value)
            p.start()
            self.addCleanup(p.stop)
        p = mock.patch.dict(os.environ, {"APPDATA": self.h("AppData", "Roaming")})
        p.start()
        self.addCleanup(p.stop)
        self.write(sl.SCRIPT_FILE, "# studio_lock\n")
        os.makedirs(self.h("Desktop"), exist_ok=True)
        self.port = free_port()
        self.server = sl.dashboard_server(None, self.port, TOKEN, {"on": False}, sessions=sl.DashSessions())
        import threading
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        p = mock.patch.object(sl, "ask_on_screen", side_effect=AssertionError("a box was asked for"))
        p.start()
        self.addCleanup(p.stop)

    call, session = SetupPage.call, SetupPage.session

    @staticmethod
    def link(action, p, target=None, args=None, style=7, icon=None, says=None):
        """A Windows link's stand-in: a small JSON file."""
        if action == "write":
            with open(p, "w", encoding="utf-8") as f:
                json.dump([target, args, icon or ""], f)
            return None
        with open(p, encoding="utf-8") as f:
            return tuple(json.load(f))

    def says(self):
        return self.call("/api/shortcuts")[1]["text"]

    def files(self, which):
        return [f for p in sl.shortcut_plans(which) for f, _, _ in p["files"]]

    def gone(self, which):
        for p in sl.shortcut_plans(which):
            for f, _, _ in p["files"]:
                if os.path.lexists(f):
                    os.remove(f)
            if p.get("bundle"):
                import shutil
                shutil.rmtree(p["bundle"], ignore_errors=True)

    def press(self, op, session=None):
        return self.call("/api/shortcuts", {"op": op}, session or self.session())

    def test_the_line_names_what_is_missing_and_one_click_puts_it_back(self):
        entry = sl.SHORTCUT_MISSING["menu"]
        self.assertEqual(self.says(), "Your Studio Lock desktop icon and %s are missing." % entry)
        code, got = self.press("add")
        self.assertEqual(code, 200, got)
        self.assertTrue(all(os.path.isfile(f) for f in self.files(None)))
        self.assertIsNone(self.says())                      # there: nothing shows
        self.gone("desktop")
        self.assertEqual(self.says(), "Your Studio Lock desktop icon is missing.")
        self.assertEqual(self.press("add"), (200, {"done": "The Desktop icon is there now."}))
        self.gone("menu")
        self.assertEqual(self.says(), "Your Studio Lock %s is missing." % entry)
        self.assertEqual(self.press("add")[0], 200)
        self.assertIsNone(self.says())

    def test_only_an_open_page_and_only_adding(self):
        for body in ({"op": "remove"}, {"op": "add", "which": "menu"}, {"op": "add", "path": "/x"}, {}, [], {"op": None}):
            self.assertEqual(self.call("/api/shortcuts", body, self.session())[0], 400, body)
        self.assertEqual(self.call("/api/shortcuts", {"op": "add"})[0], 400)            # no page session
        self.assertEqual(self.call("/api/shortcuts", {"op": "add"}, "made-up")[0], 400)
        self.assertFalse([f for f in self.files(None) if os.path.lexists(f)])
        self.assertEqual(self.call("/api/person", {"do": "shortcuts", "op": "remove", "which": "desktop"},
                                   self.session())[0], 403)                             # removing: as before
        self.assertNotIn("/api/shortcuts", sl.DASH_REMOTE_GET + sl.DASH_REMOTE_POST)    # never on a phone
        import urllib.error
        import urllib.request
        with self.assertRaises(urllib.error.HTTPError):                                 # nor without the page's key
            urllib.request.urlopen("http://127.0.0.1:%d/api/shortcuts" % self.port, timeout=10)

    def test_no_thanks_is_for_good_until_it_is_there_again(self):
        self.assertEqual(self.press("hide")[0], 200)
        self.assertIsNone(self.says())
        self.assertFalse([f for f in self.files(None) if os.path.lexists(f)])
        self.assertEqual(sl._run_quiet(sl.shortcuts_change, "add", "desktop")[0], 0)    # from Settings, later
        self.assertIsNone(self.says())
        self.gone("desktop")
        self.assertEqual(self.says(), "Your Studio Lock desktop icon is missing.")      # the menu's No thanks stays

    def test_taking_it_out_on_the_page_counts_as_no_thanks(self):
        self.press("add")
        self.assertEqual(sl._run_quiet(sl.shortcuts_change, "remove", "desktop")[0], 0)
        self.assertFalse([f for f in self.files("desktop") if os.path.lexists(f)])
        self.assertIsNone(self.says())
        self.gone("menu")
        self.assertEqual(self.says(), "Your Studio Lock %s is missing." % sl.SHORTCUT_MISSING["menu"])
        ok, _ = sl.undo_setup()
        self.assertIsNone(self.says())

    def test_something_else_with_its_name_is_left_alone(self):
        self.press("add")
        for f in self.files("desktop"):                     # (a Mac app has several files: any one of them alone)
            self.gone("desktop")
            self.assertIn("desktop icon", self.says())
            self.write(f, '["C:\\\\cat.exe", "", ""]' if sl.IS_WIN else "mine\n")      # it came meanwhile
            with mock.patch.object(sl, "shortcuts_missing", lambda: ["desktop"]):
                code, got = self.press("add")
            self.assertEqual(code, 409, f)
            self.assertIn("isn't Studio Lock's", got["error"])
            with open(f, encoding="utf-8") as fh:
                self.assertRegex(fh.read(), "mine|cat")
            self.assertIsNone(self.says())                  # not missing: something is there
            self.gone("desktop")
            self.press("add")

    @unittest.skipIf(sl.IS_WIN, "a Mac's paths")
    def test_a_mac_app_that_isnt_ours_and_an_icon_the_person_chose(self):
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "darwin"):
            plan = sl.shortcut_plan("desktop")
            icon = next(f for f, text, _ in plan["files"] if isinstance(text, bytes))
            self.write(icon, "a cat")
            self.assertEqual(sl.shortcut_state(plan), "other")              # nothing in it says it is Studio Lock's
            self.assertEqual(sl.shortcuts_refresh(), [])
            os.remove(icon)
            sl.shortcut_write(plan)
            self.write(icon, "a cat")                                       # ours, with the person's own picture
            self.assertEqual(sl.shortcuts_refresh(), [])
            self.assertEqual(self.read(icon), "a cat")
            os.remove(icon)                                                 # an earlier build's had none
            self.assertEqual(sl.shortcuts_refresh(), ["desktop"])
            self.assertEqual(sl.shortcut_state(plan), "installed")

    def test_a_windows_icon_the_person_chose_stays(self):
        cat, py = self.h("cat.ico"), self.h("Python312", "pythonw.exe")
        self.write(cat, "cat")
        self.write(py, "")
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "windowless_python", lambda: py):
            plan = sl.shortcut_plan("desktop")
            f = plan["files"][0][0]
            for icon, state in ((cat, "installed"), ("", "stale"), (self.h("gone.ico"), "stale"),
                                (self.h("sl", "studio_lock.ico"), "stale")):
                self.link("write", f, py, plan["windows"][1], icon=icon)
                self.assertEqual(sl.shortcut_state(plan), state, icon)
            self.link("write", f, py, plan["windows"][1], icon=cat)
            sl.shortcuts_refresh()
            self.assertEqual(self.link("read", f)[2], cat)

    def test_no_desktop_no_line_about_one(self):
        os.rmdir(self.h("Desktop"))
        self.assertEqual(self.says(), "Your Studio Lock %s is missing." % sl.SHORTCUT_MISSING["menu"])

    def test_an_older_one_of_ours_is_brought_up_to_date_as_the_page_opens(self):
        """Its icon and a moved file; never one that opens another copy that is still there."""
        here = sl.shortcut_plan("desktop")
        old = sl.shortcut_plan("desktop", script=self.h("gone", "studio_lock.py"))
        sl.shortcut_write(old)
        self.assertEqual(sl.shortcut_state(here), "stale")
        self.says()
        self.assertEqual(sl.shortcut_state(here), "installed")
        self.write(self.h("copy", "studio_lock.py"), "# another copy, still there\n")
        sl.shortcut_write(sl.shortcut_plan("desktop", script=self.h("copy", "studio_lock.py")))
        self.says()
        self.assertEqual(sl.shortcut_state(here), "stale")   # someone's choice: not ours to change
        self.assertEqual(sl.shortcut_paths(here)[1], self.h("copy", "studio_lock.py"))
        py = self.h("py", "pythonw.exe" if sl.IS_WIN else "python3")
        self.write(py, "")
        sl.shortcut_write(sl.shortcut_plan("desktop", py=py))
        self.says()
        self.assertEqual(sl.shortcut_paths(here)[0], py)   # its own Python works: kept

    def test_the_one_made_by_hand_on_windows(self):
        """pythonw.exe -I "<path>\\studio_lock.py" dashboard --open, with studio_lock.ico beside the script."""
        script = sl.SCRIPT_FILE
        py = self.h("Python312", "pythonw.exe")
        self.write(py, "")
        self.write(os.path.join(os.path.dirname(script), "studio_lock.ico"), "an icon")
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "windowless_python", lambda: py), \
                mock.patch.object(sl.os.path, "normcase", lambda x: x.lower().replace("/", "\\")):
            plan = sl.shortcut_plan("desktop")
            f = plan["files"][0][0]
            self.assertTrue(f.endswith("Studio Lock.lnk"))
            self.link("write", f, py, '-I "%s" dashboard --open' % script, icon=os.path.join(os.path.dirname(script),
                                                                                             "studio_lock.ico"))
            self.assertEqual(sl.shortcut_state(plan), "stale")
            self.assertEqual(sl.shortcut_paths(plan), (py, script))
            self.assertIn("desktop", sl.shortcuts_refresh())
            self.assertEqual(sl.shortcut_state(plan), "installed")
            self.assertEqual(self.link("read", f), (py, plan["windows"][1], plan["icon"][0]))
            self.assertEqual(sl.shortcuts_refresh(), [])                    # once
            self.link("write", f, py, '-I "%s" dashboard --open' % script + " --port 1", icon="")
            self.assertEqual(sl.shortcuts_refresh(), [])                    # changed by the person: theirs
            self.assertEqual(self.link("read", f)[1][-1], "1")

    def test_the_page_asks_as_it_loads_and_comes_back_not_on_every_refresh(self):
        page = sl.DASHBOARD_HTML
        self.assertIn('if (!document.hidden) { tick(); checkIcon(); }', page)
        self.assertEqual(page.count("checkIcon()"), 4)      # its own definition, on load, on return, after a click
        self.assertIn("if (REMOTE) return;", page[page.index("async function checkIcon"):][:160])
        self.assertLess(page.index('id="sc-note"'), page.index('id="ov"'))     # near the top of Overview


del ShortcutBase                                            # its own tests run in its own file


if __name__ == "__main__":
    unittest.main()
