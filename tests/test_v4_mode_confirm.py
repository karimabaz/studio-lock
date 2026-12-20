"""The dashboard's switch asks first (Dec 18, 2026). Asking for less: the page's own confirm. More room: a Studio Lock
box on the person's own screen (faked here: a test never opens a real one), one at a time, a pause after a No, and
the terminal command where no box can open. Undo puts back the mode a page's own switch replaced, for one minute,
and never more room than before. Run: python -m unittest discover tests."""
import json
import os
import re
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m5_dashboard import Page, TOKEN, sl  # noqa: E402,F401
os.environ["STUDIO_LOCK_TESTING"] = "1"


class Box:
    """A stand-in for the native box: answers `say` (True Yes, False No, None no way to ask), or waits on `hold`
    until released, and counts the questions it was asked."""
    def __init__(self, say=True, hold=None, during=None):
        self.say, self.hold, self.during, self.asked = say, hold, during, []
        self.opened = threading.Event()

    def __call__(self, text, seconds):
        self.asked.append((text, seconds))
        self.opened.set()
        if self.during:
            self.during()
        if self.hold is not None:
            self.hold.wait()
        return self.say


class ModeConfirm(Page):
    def box(self, **kw):
        b = Box(**kw)
        p = mock.patch.object(sl, "ask_on_screen", b)
        p.start()
        self.addCleanup(p.stop)
        return b

    def post(self, body, session=None):
        headers = {"x-studio-token": TOKEN, "origin": "http://127.0.0.1:%d" % self.port,
                   "content-type": "application/json"}
        if session:
            headers["x-studio-session"] = session
        import urllib.error
        import urllib.request
        req = urllib.request.Request("http://127.0.0.1:%d/api/mode" % self.port, data=json.dumps(body).encode(),
                                     headers=headers, method="POST")
        try:
            with urllib.request.urlopen(req, timeout=30) as r:
                return r.status, json.loads(r.read().decode("utf-8"))
        except urllib.error.HTTPError as e:
            return e.code, json.loads(e.read().decode("utf-8") or "null")

    def mode(self):
        return sl.mode_now()["mode"]

    def modes_logged(self):
        p = os.path.join(self.home, "history.jsonl")
        out = []
        if os.path.exists(p):
            with open(p, encoding="utf-8") as f:
                for line in f:
                    try:
                        o = json.loads(line)
                    except ValueError:
                        continue
                    if o.get("event") == "mode" or o.get("kind") == "mode":
                        out.append(o)
        return out


class Tighten(ModeConfirm):
    def test_asking_for_less_needs_no_box(self):
        b = self.box(say=False)
        code, got = self.post({"mode": "using"})
        self.assertEqual((code, got["mode"]), (200, "using"))
        code, got = self.post({"mode": "paused"})
        self.assertEqual((code, got["mode"]), (200, "paused"))
        self.assertEqual(b.asked, [])
        self.assertEqual(sl.mode_now()["by"], "dashboard")


class Loosen(ModeConfirm):
    def test_yes_on_the_screen_switches_and_the_history_says_so(self):
        sl.set_mode("using", by="test")
        b = self.box(say=True)
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["mode"]), (200, "normal"))
        self.assertEqual(len(b.asked), 1)
        text, seconds = b.asked[0]
        self.assertIn("Share it", text)
        self.assertIn("heavy jobs", text)
        self.assertEqual(seconds, sl.MODE_ASK_SECONDS)
        with open(os.path.join(self.home, "mode.json"), encoding="utf-8") as f:
            self.assertEqual(json.load(f)["by"], "dashboard, confirmed on screen")
        self.assertTrue(any(o.get("by") == "dashboard, confirmed on screen" for o in self.modes_logged()),
                        self.modes_logged())
        with open(sl.person_path("audit.jsonl"), encoding="utf-8") as f:   # the private folder (sandboxes)
            self.assertIn("dashboard, confirmed on screen", f.read())

    def test_only_a_real_yes_switches(self):
        sl.set_mode("using", by="test")
        for said in (6, "Switch", 1):                             # anything but True from a box is not a Yes
            self.box(say=said)
            if os.path.exists(os.path.join(self.home, "mode-ask.json")):   # the last No's pause, over
                os.remove(os.path.join(self.home, "mode-ask.json"))
            code, got = self.post({"mode": "normal"})
            self.assertEqual((code, got["error"]), (403, "no"), said)
            self.assertEqual(self.mode(), "using")

    def test_paused_to_using_asks_with_its_own_words(self):
        sl.set_mode("paused", by="test")
        b = self.box(say=True)
        code, got = self.post({"mode": "using"})
        self.assertEqual((code, got["mode"]), (200, "using"))
        self.assertIn("I'm using it", b.asked[0][0])
        self.assertIn("light jobs", b.asked[0][0])

    def test_no_refuses_and_the_page_may_not_ask_again_for_a_minute(self):
        sl.set_mode("using", by="test")
        b = self.box(say=False)
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["error"]), (403, "no"))
        self.assertEqual(self.mode(), "using")
        b.say = True
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["error"]), (429, "cooldown"))
        self.assertTrue(0 < got["seconds"] <= sl.MODE_NO_SECONDS)
        self.assertEqual(len(b.asked), 1)                         # no second box while cooling down
        self.assertEqual(self.mode(), "using")
        self.assertEqual(self.post({"mode": "paused"})[0], 200)   # asking for less is never held back
        with mock.patch.object(sl, "MODE_NO_SECONDS", 0):        # once the minute is over, it may ask again
            sl.write_json(os.path.join(self.home, "mode-ask.json"), {"no_until": time.time() - 1})
            self.assertEqual(self.post({"mode": "normal"})[0], 200)

    def test_a_second_ask_while_the_box_is_open_gets_409(self):
        sl.set_mode("using", by="test")
        hold = threading.Event()
        b = self.box(say=True, hold=hold)
        first = {}
        t = threading.Thread(target=lambda: first.update(got=self.post({"mode": "normal"})))
        t.start()
        self.assertTrue(b.opened.wait(10))
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["error"]), (409, "asking"))
        self.assertEqual(len(b.asked), 1)
        hold.set()
        t.join(20)
        self.assertEqual(first["got"][0], 200)
        self.assertFalse(os.path.exists(os.path.join(self.home, "mode-ask.busy")))   # given back when it closed

    def test_no_answer_in_time_is_a_no_and_the_request_returns(self):
        sl.set_mode("using", by="test")
        hold = threading.Event()
        self.addCleanup(hold.set)
        self.box(say=True, hold=hold)                             # never answers until the test ends
        with mock.patch.object(sl, "MODE_ASK_SECONDS", 0.3), mock.patch.object(sl, "MODE_ASK_MARGIN", 0.2):
            start = time.time()
            code, got = self.post({"mode": "normal"})
        self.assertLess(time.time() - start, 15)
        self.assertEqual((code, got["error"]), (403, "no"))
        self.assertEqual(self.mode(), "using")
        self.assertEqual(self.post({"mode": "normal"})[0], 429)    # a timeout starts the pause too

    def test_no_way_to_ask_shows_the_terminal_command_as_before(self):
        sl.set_mode("paused", by="test")
        self.box(say=None)
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got), (403, {"error": "loosen", "how": "studio_lock mode normal"}))
        self.assertEqual(self.mode(), "paused")
        self.assertEqual(self.post({"mode": "normal"})[0], 403)   # no pause: nobody said No
        self.assertFalse(os.path.exists(os.path.join(self.home, "mode-ask.json")))

    def test_tests_never_open_a_real_box(self):
        called = []
        with mock.patch.object(sl, "_ask_windows", lambda *a: called.append(a)), \
                mock.patch.object(sl, "_ask_mac", lambda *a: called.append(a)), \
                mock.patch.object(sl, "_ask_linux", lambda *a: called.append(a)):
            self.assertIsNone(sl.ask_on_screen("Switch?", 1))
        self.assertEqual(called, [])

    def test_a_change_while_asking_voids_the_yes(self):
        sl.set_mode("using", by="test")
        self.box(say=True, during=lambda: sl.set_mode("paused", by="someone else"))
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["error"]), (409, "changed"))
        self.assertEqual(self.mode(), "paused")

    def test_a_box_another_dashboard_has_open_counts(self):
        sl.set_mode("using", by="test")
        b = self.box(say=True)
        sl.write_json(os.path.join(self.home, "mode-ask.busy"), {"pid": os.getpid(), "ticket": "x",
                                                                 "until": time.time() + 60})
        self.assertEqual(self.post({"mode": "normal"})[0], 409)
        sl.write_json(os.path.join(self.home, "mode-ask.busy"), {"pid": os.getpid(), "ticket": "x",
                                                                 "until": time.time() - 1})
        self.assertEqual(self.post({"mode": "normal"})[0], 200)   # a stale one (its process ended) doesn't
        self.assertEqual(len(b.asked), 1)


class Review(ModeConfirm):
    """The Dec 18 review of dfe338b."""
    def busy(self, **d):
        sl.write_json(os.path.join(self.home, "mode-ask.busy"), dict({"pid": os.getpid(), "ticket": "x"}, **d))

    def test_the_windows_box_never_takes_the_keyboard(self):
        f = sl.WIN_BOX_FLAGS
        for need in (0x4, 0x20, 0x100, 0x40000):                 # Yes or No, a question, No by default, on top
            self.assertEqual(f & need, need)
        self.assertEqual(f & 0x10000, 0)                          # never MB_SETFOREGROUND
        self.assertEqual(f & 0x1000, 0)                           # never MB_SYSTEMMODAL

    def test_a_planted_or_orphaned_busy_file_doesnt_block_the_page(self):
        sl.set_mode("using", by="test")
        b = self.box(say=False)
        self.busy(until=time.time() + 10 ** 9)                     # an end no box can have: planted
        code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["error"]), (403, "no"))       # asked, not blocked
        os.remove(os.path.join(self.home, "mode-ask.json"))
        dead = os.getpid()
        with mock.patch.object(sl, "pid_alive", lambda pid: pid != dead):
            self.busy(until=time.time() + 60)                      # its process ended
            self.assertEqual(self.post({"mode": "normal"})[0], 403)
        os.remove(os.path.join(self.home, "mode-ask.json"))
        self.busy(until=time.time() + sl.MODE_ASK_SECONDS + 30)    # a real open box still counts
        self.assertEqual(self.post({"mode": "normal"})[0], 409)
        self.assertEqual(len(b.asked), 2)

    def test_the_box_is_counted_closed_before_its_answer_goes_out(self):
        self.box(say=False)
        p = os.path.join(self.home, "mode-ask.busy")
        for _ in range(20):                                       # a busy file written after the answer stays
            self.assertIs(sl.ask_person_on_screen("Switch?"), False)
            self.assertFalse(os.path.exists(p))
            self.busy(until=time.time() + 60)
            time.sleep(0.01)
            self.assertTrue(os.path.exists(p))
            os.remove(p)

    def test_a_busy_file_that_vanishes_while_looked_at(self):
        p = os.path.join(self.home, "mode-ask.busy")
        with open(p, "w") as f:
            f.write("")                                           # unreadable: judged by its age
        real = os.path.getmtime

        def gone(x):
            if x == p and os.path.exists(p):
                os.remove(p)
            return real(x)
        with mock.patch.object(sl.os.path, "getmtime", gone):
            self.assertTrue(sl.ScreenAsk.stale(p))
        ticket = sl.ScreenAsk.take()
        self.assertTrue(ticket)
        sl.ScreenAsk.give_back(ticket)

    def test_the_glass_breaking_while_the_box_asks_voids_the_yes(self):
        sl.set_mode("paused", by="test")
        self.box(say=True, during=lambda: sl.write_json(sl.person_path("lockdown.json"),
                                                         {"since": sl.iso(), "by": "the person"}))
        code, got = self.post({"mode": "using"})
        self.assertEqual(code, 409)
        self.assertIn("the glass is broken", got["error"])
        self.assertEqual(self.mode(), "paused")
        self.assertIsNotNone(sl.lockdown())

    def zenity(self, rc, err="", secs=0.0, display=":0"):
        out = mock.Mock(returncode=rc, stderr=err, stdout="")
        ticks = iter([0.0, secs])
        env = {"DISPLAY": display} if display else {}
        screen = (lambda: {"DISPLAY": display}) if display else (lambda: None)   # the person's session (logind)
        with mock.patch.dict(os.environ, env), mock.patch.object(sl, "_zenity", lambda: "/usr/bin/zenity"), \
                mock.patch.object(sl.subprocess, "run", lambda *a, **k: out), \
                mock.patch.object(sl, "_linux_screen_env", screen):
            if not display:
                os.environ.pop("DISPLAY", None)
                os.environ.pop("WAYLAND_DISPLAY", None)
            return sl._ask_linux("Switch?", 120, clock=lambda: next(ticks))

    def test_zenity_that_cant_show_is_cant_ask_not_a_no(self):
        self.assertIsNone(self.zenity(1, "(zenity:42): Gtk-WARNING **: cannot open display: :0", 0.1))
        self.assertIsNone(self.zenity(1, "Failed to open display", 3.0))
        self.assertIsNone(self.zenity(1, "zenity: something broke", 0.2))
        self.assertIsNone(self.zenity(255, "", 0.2))
        self.assertIsNone(self.zenity(0, "", 5.0, display=None))
        self.assertIs(self.zenity(1, "", 8.0), False)               # a real dialog, then Cancel
        self.assertIs(self.zenity(1, "", 0.2), False)               # a quick click with nothing said is a No
        self.assertIs(self.zenity(5, "", 120.0), False)             # timed out
        self.assertIs(self.zenity(0, "", 4.0), True)

    def test_zenity_without_a_display_shows_the_command_and_starts_no_pause(self):
        sl.set_mode("using", by="test")
        out = mock.Mock(returncode=1, stderr="cannot open display: :0", stdout="")
        with mock.patch.dict(os.environ, {"DISPLAY": ":0"}), \
                mock.patch.object(sl, "_zenity", lambda: "/usr/bin/zenity"), \
                mock.patch.object(sl.subprocess, "run", lambda *a, **k: out), \
                mock.patch.object(sl, "ask_on_screen", lambda text, secs: sl._ask_linux(text, secs)):
            code, got = self.post({"mode": "normal"})
        self.assertEqual((code, got["error"]), (403, "loosen"))
        self.assertFalse(os.path.exists(os.path.join(self.home, "mode-ask.json")))
        self.assertEqual(self.mode(), "using")

    def test_set_mode_waits_for_the_lock(self):
        lock = sl.mode_lock()
        lock.__enter__()
        done = threading.Event()
        t = threading.Thread(target=lambda: (sl.set_mode("paused", by="other"), done.set()))
        t.start()
        self.assertFalse(done.wait(0.4))                          # another switch waits while a check holds it
        self.assertNotEqual(self.mode(), "paused")
        lock.__exit__(None, None, None)
        self.assertTrue(done.wait(10))
        t.join(10)
        self.assertEqual(self.mode(), "paused")
        self.assertFalse(os.path.exists(os.path.join(self.home, "mode.lock")))

    def test_a_stale_lock_never_stops_a_switch(self):
        sl.write_json(os.path.join(self.home, "mode.lock"), {"pid": os.getpid(), "ticket": "x",
                                                             "at": time.time() - 60})
        start = time.time()
        sl.set_mode("using", by="test")
        self.assertLess(time.time() - start, 3)
        self.assertEqual(self.mode(), "using")

    def test_the_check_and_the_write_are_one_step_and_the_box_is_outside_it(self):
        sl.set_mode("using", by="test")
        held = lambda: os.path.exists(os.path.join(self.home, "mode.lock"))   # noqa: E731
        seen = {"box": None, "checks": [], "write": None}

        def box(text, secs):
            seen["box"] = held()
            return True
        real_state, real_set = sl.mode_state_now, sl._set_mode

        def state():
            seen["checks"].append(held())
            return real_state()

        def write(*a, **k):
            seen["write"] = held()
            return real_set(*a, **k)
        with mock.patch.object(sl, "ask_on_screen", box), mock.patch.object(sl, "mode_state_now", state), \
                mock.patch.object(sl, "_set_mode", write):
            self.assertEqual(self.post({"mode": "normal"})[0], 200)
        self.assertIs(seen["box"], False)                         # never held while the box asks
        self.assertIs(seen["write"], True)
        self.assertEqual(seen["checks"][:2], [False, True])        # before the box, then again under the lock

    def test_undo_checks_and_writes_under_the_lock(self):
        self.box(say=False)
        code, got = self.post({"mode": "using"})
        seen = []
        real = sl.mode_files_hold

        def hold_(o):
            seen.append(os.path.exists(os.path.join(self.home, "mode.lock")))
            return real(o)
        with mock.patch.object(sl, "mode_files_hold", hold_):
            self.assertEqual(self.post({"mode": "normal", "undo": got["undo"]})[0], 200)
        self.assertEqual(seen, [True])

    def test_a_tighten_that_became_a_loosen_meanwhile_is_refused(self):
        b = self.box(say=True)
        real = sl.mode_loosens
        calls = []

        def loosens(mode, hours=None):                            # the page's "using" was a tighten when it came;
            calls.append(mode)                                    # someone pauses before it writes
            got = real(mode, hours)
            if len(calls) == 1:
                sl.set_mode("paused", by="someone else")
            return got
        with mock.patch.object(sl, "mode_loosens", loosens):
            code, got = self.post({"mode": "using"})
        self.assertEqual((code, got["error"]), (409, "changed"))
        self.assertEqual(self.mode(), "paused")                   # never loosened past what was written meanwhile
        self.assertEqual(b.asked, [])

class Undo(ModeConfirm):
    def test_undo_puts_back_exactly_the_mode_before(self):
        sl.set_mode("using", hours=2, by="test")
        before = sl.mode_now()["until"]
        self.box(say=False)
        code, got = self.post({"mode": "paused"}, session="s1")
        self.assertEqual(code, 200)
        self.assertEqual(got["was"], "using")
        self.assertTrue(got["undo"])
        code, back = self.post({"mode": "using", "undo": got["undo"]}, session="s1")
        self.assertEqual((code, back["mode"]), (200, "using"))
        self.assertEqual(sl.mode_now()["until"], before)           # its end time too
        self.assertEqual(sl.mode_now()["by"], "dashboard, undo")
        self.assertEqual(self.post({"mode": "using", "undo": got["undo"]}, session="s1")[0], 404)   # once only

    def test_undo_of_a_tighten_from_share_it(self):
        self.box(say=False)
        code, got = self.post({"mode": "using"})
        self.assertEqual(code, 200)
        code, back = self.post({"mode": "normal", "undo": got["undo"]})
        self.assertEqual((code, back["mode"]), (200, "normal"))

    def test_undo_of_a_confirmed_loosen_tightens_back(self):
        sl.set_mode("paused", by="test")
        self.box(say=True)
        code, got = self.post({"mode": "normal"})
        self.assertEqual(code, 200)
        code, back = self.post({"mode": "paused", "undo": got["undo"]})
        self.assertEqual((code, back["mode"]), (200, "paused"))

    def test_undo_refused_after_its_minute(self):
        self.box(say=False)
        with mock.patch.object(sl, "MODE_UNDO_SECONDS", 0.2):
            code, got = self.post({"mode": "using"})
            time.sleep(0.4)
            self.assertEqual(self.post({"mode": "normal", "undo": got["undo"]})[0], 410)
        self.assertEqual(self.mode(), "using")

    def test_undo_refused_after_another_change(self):
        self.box(say=False)
        code, got = self.post({"mode": "using"})
        sl.set_mode("using", by="command line")                   # the same mode, written by someone else
        code, back = self.post({"mode": "normal", "undo": got["undo"]})
        self.assertEqual((code, back["error"]), (409, "undo"))
        self.assertEqual(self.mode(), "using")

    def test_undo_refused_after_a_stricter_change_too(self):
        self.box(say=True)
        sl.set_mode("using", by="test")
        code, got = self.post({"mode": "normal"})                 # confirmed on the screen
        sl.set_mode("paused", by="command line")
        code, back = self.post({"mode": "using", "undo": got["undo"]})
        self.assertEqual(code, 409)                               # using would be looser than paused now
        self.assertEqual(self.mode(), "paused")

    def test_undo_never_gives_more_room_than_before(self):
        sl.set_mode("using", by="test")
        self.box(say=False)
        code, got = self.post({"mode": "paused"})
        code, back = self.post({"mode": "normal", "undo": got["undo"]})
        self.assertEqual((code, back["error"]), (403, "undo"))
        self.assertEqual(self.mode(), "paused")
        sl.set_mode("using", hours=1, by="test")                 # the same mode, ending sooner, is more room too
        self.assertTrue(sl._mode_looser({"mode": "using", "until": sl.iso(sl.now())},
                                        {"mode": "using", "until": sl.mode_now()["until"]}))
        self.assertTrue(sl._mode_looser({"mode": "using", "until": sl.iso(sl.now())}, {"mode": "using", "until": None}))
        self.assertFalse(sl._mode_looser({"mode": "using", "until": None}, {"mode": "using", "until": None}))

    def test_undo_needs_the_ticket_and_the_same_page(self):
        self.box(say=False)
        code, got = self.post({"mode": "using"}, session="mine")
        self.assertEqual(self.post({"mode": "normal", "undo": "guess" * 5}, session="mine")[0], 404)
        self.assertEqual(self.post({"mode": "normal", "undo": got["undo"]}, session="other")[0], 404)
        self.assertEqual(self.post({"mode": "normal", "undo": got["undo"], "x": 1}, session="mine")[0], 400)
        self.assertEqual(self.mode(), "using")
        self.assertEqual(self.post({"mode": "normal", "undo": got["undo"]}, session="mine")[0], 200)

    def test_a_new_switch_replaces_the_undo(self):
        self.box(say=False)
        code, first = self.post({"mode": "using"})
        code, second = self.post({"mode": "paused"})
        self.assertEqual(self.post({"mode": "normal", "undo": first["undo"]})[0], 404)
        self.assertEqual(self.post({"mode": "using", "undo": second["undo"]})[0], 200)
        self.assertEqual(self.mode(), "using")


class PageText(ModeConfirm):
    def test_the_page_has_the_confirm_dialog_and_no_dashes(self):
        page = self.page()
        dialog = re.search(r'<dialog id="switch"[^>]*>', page).group(0)
        for x in ('role="dialog"', 'aria-modal="true"', 'aria-labelledby="switch-h"', 'aria-describedby="switch-p"'):
            self.assertIn(x, dialog)
        self.assertIn('id="switch-cancel" autofocus', page)
        self.assertIn('id="switch-go"', page)
        self.assertIn('id="mode-undo"', page)
        js = page.split("/* mode: every switch asks first.", 1)[1].split("/* end mode */", 1)[0]
        self.assertIn('$("switch").showModal()', js)
        self.assertIn('$("switch-cancel").focus()', js)
        self.assertIn("switchFrom.focus()", js)                   # focus goes back to the button
        self.assertIn("Confirm on your screen: a Studio Lock box is asking.", js)
        self.assertNotIn("alert(", page)
        self.assertNotRegex(page, r"[^.\w]confirm\(")              # no browser confirm()
        self.assertNotIn("Switching back to this is typed in your own terminal", page)
        self.assertIn("asks you in a Studio Lock box on your own screen", page)
        for ch in ("\u2014", "\u2013"):
            self.assertNotIn(ch, page)
            self.assertNotIn(ch, sl.mode_question("normal") + sl.mode_question("using"))
        self.assertIn('id="glass-go"', page)                      # Break the glass and restore ask their own box
        self.assertIn('id="restore-btn"', page)                   # (Dec 19, test_v4_gui_coverage)


if __name__ == "__main__":
    unittest.main()
