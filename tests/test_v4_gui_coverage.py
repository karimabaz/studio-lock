"""Nothing the person does needs a terminal (Dec 19, 2026): each of the person's actions has a place on the dashboard,
confirmed by the same Studio Lock box (docs/GUI-COVERAGE.md). An agent's request alone is refused; each change is
logged and audited as the terminal command's is. Tests never open a real box. Run: python -m unittest discover tests."""
import json
import os
import re
import sys
import threading
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_reorder_click import Click, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

NO_TERMINAL_UNLESS = ("No Studio Lock box can open", "no screen", "no desktop session", "program's own window or a "
                      "terminal", 'where === "terminal"')


class PageText(unittest.TestCase):
    def test_the_page_sends_the_person_to_a_terminal_only_where_no_box_can_open(self):
        page = sl.DASHBOARD_HTML
        for m in re.finditer(r"terminal", page):
            around = page[max(0, m.start() - 400):m.end() + 200]
            self.assertTrue(any(x in around for x in NO_TERMINAL_UNLESS), around[300:520])
        rest = page.replace('where === "terminal" ? "No Studio Lock box can open on this screen: look at the terminal '
                            'where you started the dashboard and type', "")
        for gone in ("type this in your own terminal:</span>", "Run: \" + CMD", "Paste it in your own terminal",
                     "type a word in your own terminal", "Look at the terminal where you started the dashboard and "
                     "type", "you confirm by typing a word"):
            self.assertFalse(gone in rest, gone)

    def test_the_lockdown_answers_point_to_the_restore_button(self):
        with open(sl.SCRIPT_FILE, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("restore in a terminal", src)             # the page's answers (review S4)
        self.assertIn("click Restore in the red banner", src)
        self.assertIn('id="restore-btn"', sl.DASHBOARD_HTML)

    def test_the_inventory_lists_every_person_command(self):
        with open(os.path.join(ROOT, "docs", "GUI-COVERAGE.md"), encoding="utf-8") as f:
            doc = f.read()
        for cmd in ("priority set", "priority clear", "priority mode", "priority stuck-after", "priority nudge",
                    "guard auto", "guard resume", "observe", "width", "presence", "intake", "mode normal",
                    "break-glass", "restore", "phone pair", "phone web", "bench", "setup", "service install",
                    "cleanup", "ticket cancel", "dashboard --open --reorder"):
            self.assertIn(cmd, doc)


class Person(Click):
    def grant(self):
        mine = self.session()
        self.box(say=True)
        self.assertEqual(self.ask(mine)[0], 200)
        return mine

    def act(self, body, session=None):
        return self.call("/api/person", body, session)

    def audits(self):
        return [a for a in self.lines("audit.jsonl") if a.get("by") == "the person"]

    def test_an_agents_request_alone_is_refused_and_changes_nothing(self):
        mine = self.session()
        for body in ({"do": "priority", "op": "set", "words": ["owner", "a@app", "urgent"]},
                     {"do": "setting", "name": "guard", "value": "off"},
                     {"do": "guard", "op": "stop", "id": "h1"}):
            self.assertEqual(self.act(body, mine)[0], 403)
        self.assertEqual(sl.load_priorities()["data"], {})
        self.assertEqual(self.audits(), [])

    def test_priority_rules_settings_and_order_from_the_page(self):
        mine = self.grant()
        with mock.patch.object(sl, "person_confirms", side_effect=AssertionError("no typed word on the page")):
            for body in ({"do": "priority", "op": "set", "words": ["owner", "a@app", "high"]},
                         {"do": "priority", "op": "set", "words": ["type", "test", "low"]},
                         {"do": "priority", "op": "set", "words": ["hours", "22-6", "urgent"]},
                         {"do": "priority", "op": "set", "words": ["ready-by", "high"]},
                         {"do": "priority", "op": "mode", "words": ["my-order"]},
                         {"do": "priority", "op": "stuck-after", "words": ["30"]},
                         {"do": "setting", "name": "guard", "value": "ask"},
                         {"do": "setting", "name": "presence", "value": "off"}):
                code, got = self.act(body, mine)
                self.assertEqual(code, 200, (body, got))
                self.assertTrue(got["done"])
            d = sl.load_priorities()["data"]
            self.assertEqual((d["owners"], d["types"], d["hours"], d["ready_by"], d["mode"], d["stuck_beside_minutes"]),
                             ({"a@app": "high"}, {"test": "low"}, {"22-6": "urgent"}, "high", "my-order", 30.0))
            self.assertEqual((d["settings"]["guard"], d["settings"]["presence"]), ("ask", "off"))
            self.assertEqual(self.act({"do": "priority", "op": "clear", "words": ["owner", "a@app"]}, mine)[0], 200)
            self.assertNotIn("a@app", sl.load_priorities()["data"].get("owners") or {})
        whats = [a["what"] for a in self.audits()]
        self.assertTrue(any("owner a@app becomes high" in w for w in whats), whats)
        self.assertTrue(any("guard becomes ask" in w for w in whats), whats)
        logged = [r for r in self.lines("history.jsonl") if r.get("kind") in ("priority", "setting")]
        self.assertTrue(all(r.get("by") == "person" for r in logged) and len(logged) >= 9, logged)
        rules = self.call("/api/rules", session=mine)[1]
        self.assertEqual((rules["types"], rules["settings"]["guard"], rules["mode"]), ({"test": "low"}, "ask",
                                                                                         "my-order"))

    def test_only_the_known_choices_get_through(self):
        mine = self.grant()
        for body in ({"do": "priority", "op": "nudge", "words": ["a"]},
                     {"do": "priority", "op": "set", "words": ["owner", "a@app", "huge"]},
                     {"do": "priority", "op": "set", "words": ["owners", "a@app", "high"]},
                     {"do": "priority", "op": "mode", "words": ["chaos"]},
                     {"do": "priority", "op": "stuck-after", "words": ["-1"]},
                     {"do": "setting", "name": "observe", "value": "until"},
                     {"do": "setting", "name": "lockdown", "value": "off"},
                     {"do": "guard", "op": "kill", "id": "x"},
                     {"do": "shell", "cmd": "rm"}):
            self.assertIn(self.act(body, mine)[0], (400, 409), body)
        self.assertEqual(sl.load_priorities()["data"], {})

    def test_a_paused_job_is_resumed_by_the_persons_click(self):
        mine = self.grant()
        x = {"hold": "h1", "owner": "a@app", "job": "build", "why": "memory", "ask": True, "time": sl.iso()}
        with mock.patch.object(sl, "guard_status", lambda: {"paused": [x], "mode": "ask", "level": None,
                                                            "why": None}), \
                mock.patch.object(sl, "mark_paused", lambda items: None), \
                mock.patch.object(sl, "person_confirms", side_effect=AssertionError("no typed word")):
            code, got = self.act({"do": "guard", "op": "resume", "id": "h1"}, mine)
        self.assertEqual(code, 200, got)
        self.assertTrue(any("resume a@app's 'build'" in a["what"] for a in self.audits()))


class Glass(Click):
    def glass(self, do, words="blue owl"):
        return self.call("/api/glass", {"do": do, "words": words}, self.session())

    def test_break_the_glass_and_restore_each_ask_their_own_box(self):
        called = []
        b = self.box(say=True)
        with mock.patch.object(sl, "break_glass", lambda confirmed=None: called.append(("break", confirmed)) or 0), \
                mock.patch.object(sl, "restore", lambda confirmed=None: called.append(("restore", confirmed)) or 0), \
                mock.patch.object(sl, "lockdown", lambda: {"since": "now"}):
            self.assertEqual(self.glass("break")[0], 200)
            self.assertEqual(self.glass("restore")[0], 200)
        self.assertEqual(called, [("break", sl.PERSON_BY), ("restore", sl.PERSON_BY)])
        self.assertIn("Break the glass?", b.asked[0][0])
        self.assertIn('"blue owl"', b.asked[0][0])
        self.assertIn("Restore", b.asked[1][0])
        self.assertIn("Click No if you didn't just click", b.asked[1][0])

    def test_no_box_or_no_answer_does_nothing(self):
        called = []
        with mock.patch.object(sl, "break_glass", lambda confirmed=None: called.append(1) or 0):
            code, got = self.glass("break")                 # no box can open in a test: the command, nothing done
            self.assertEqual((code, got["error"]), (403, "no_screen"))
            self.box(say=False)
            self.assertEqual(self.glass("break")[1]["error"], "no")
            self.assertEqual(self.glass("break")[1]["error"], "cooldown")
            self.assertEqual(self.glass("break", "nope")[0], 400)
        self.assertEqual(called, [])

    def test_break_glass_and_restore_skip_the_typed_word_only_when_confirmed(self):
        src = open(sl.SCRIPT_FILE, encoding="utf-8").read()
        for fn in ("def break_glass(confirmed=None):", "def restore(confirmed=None):"):
            body = src[src.index(fn):src.index(fn) + 2500]
            self.assertIn("(True, None) if confirmed else person_confirms(", body)


class PhonePair(Click):
    def flow(self, said):
        ph = sl.DashPhone(sl.config_path())
        ph.pairing = {"state": "asking"}
        confirms = []
        with mock.patch.object(sl, "phone_support", lambda: None), \
                mock.patch.object(sl, "ask_person_on_screen", lambda text, labels=None: said), \
                mock.patch.object(sl, "person_confirms", lambda *a, **k: confirms.append(a) or (False, "typed no")):
            ph.flow(ph.gen, "blue owl", threading.Event())
        return ph.pairing, confirms

    def test_pairing_a_phone_asks_the_box_first(self):
        got, typed = self.flow(False)
        self.assertEqual((got["state"], got["where"], typed), ("refused", "screen", []))
        self.assertIn("No", got["why"])
        got, typed = self.flow(None)                       # no box can open: the dashboard's own terminal
        self.assertEqual((got["state"], got["where"], len(typed)), ("refused", "terminal", 1))
        self.assertIn("B7 Launcher", sl.PHONE_LINK_QUESTION)


class Bench(unittest.TestCase):
    def test_the_bench_shortcut_asks_with_the_box(self):
        import argparse
        seen = {}
        a = argparse.Namespace(export=None, present=False, away=False, rounds=1, seed=None, quick=True, dry_run=False,
                               show_workload=False, on_real_job="exit", scenario="standard", from_shortcut=True)
        with mock.patch.object(sl, "screen_can_ask", lambda: True), mock.patch.object(sl, "agent_here", lambda: None), \
                mock.patch.object(sl, "bench_main", lambda *x, **k: seen.update(k) or 1), \
                mock.patch.object(sl, "ask_person_on_screen", lambda text, labels=None: False), \
                mock.patch("builtins.input", lambda *x: ""), mock.patch.object(sl, "ScreenAsk") as sa:
            sl.bench_command(a)
            ok, why = seen["confirm"]()
        self.assertFalse(ok)
        self.assertIn("No", why)
        sa.said_no.assert_called_once()


if __name__ == "__main__":
    unittest.main()
