"""First run without a terminal (Dec 19, 2026): studio_lock.py opened with no command (a double-click) asks with the
Studio Lock box, sets itself up for this user (setup --yes: hooks, shortcuts, the background service, no
administrator) and opens the dashboard; once set up it just opens the dashboard. Never inside an agent, never
without a box (then the usage message, as before). Tests never set anything up for real.
Run: python -m unittest discover tests."""
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


class FirstRun(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def run_first(self, said=True, installed=False, agent=None, setup_code=0):
        calls = {"setup": [], "launch": [], "asked": []}
        with mock.patch.object(sl, "screen_can_ask", lambda: True), mock.patch.object(sl, "agent_here", lambda: agent), \
                mock.patch.object(sl, "shortcut_state", lambda plan: "installed" if installed else "missing"), \
                mock.patch.object(sl, "ask_person_on_screen", lambda q, labels=None: calls["asked"].append(q) or said), \
                mock.patch.object(sl, "setup_command", lambda **k: calls["setup"].append(k) or setup_code), \
                mock.patch.object(sl, "setup_shortcut", lambda: ("done", "Studio Lock shortcuts: added", [])), \
                mock.patch.object(sl, "setup_service", lambda: ("done", "Background service: installed")), \
                mock.patch.object(sl, "dashboard_launch", lambda cp, port: calls["launch"].append(port) or 0):
            code = sl.first_run()
        return code, calls

    def test_yes_sets_up_then_opens_the_dashboard(self):
        code, calls = self.run_first()
        self.assertEqual((code, calls["setup"], calls["launch"]), (0, [{"yes": True, "out": mock.ANY}], [8765]))
        self.assertIn("Set up Studio Lock on this computer?", calls["asked"][0])
        self.assertIn("no administrator rights", calls["asked"][0])
        self.assertTrue(os.path.exists(os.path.join(self.home + "-private", "first-run.log")) or
                        os.path.exists(os.path.join(self.home, "first-run.log")))

    def test_no_sets_nothing_up(self):
        code, calls = self.run_first(said=False)
        self.assertEqual((code, calls["setup"], calls["launch"]), (1, [], []))

    def test_already_set_up_just_opens_the_dashboard(self):
        code, calls = self.run_first(installed=True)
        self.assertEqual((code, calls["asked"], calls["setup"], calls["launch"]), (0, [], [], [8765]))

    def test_shortcuts_and_service_even_when_no_agent_tool_is_found_yet(self):
        code, calls = self.run_first(setup_code=1)
        self.assertEqual(code, 0)
        with open(sl.private_file("first-run.log", sl.path("first-run.log")), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("shortcuts: added", log)
        self.assertIn("Background service: installed", log)

    def test_never_inside_an_agent_or_without_a_box(self):
        self.assertIsNone(self.run_first(agent=("claude", "test"))[0])
        self.assertIsNone(sl.first_run())                    # tests: no box can open
        code, out = self.cli()                               # no command: the usage message, as before
        self.assertEqual(code, 2)
        self.assertIn("usage", out.lower())

    def test_the_readme_has_three_steps_per_system(self):
        with open(os.path.join(ROOT, "README.md"), encoding="utf-8") as f:
            readme = f.read()
        for x in ("**Windows:** 1.", "**Mac:** 1.", "**Linux:** 1.", "Double-click it and click Yes"):
            self.assertIn(x, readme)


if __name__ == "__main__":
    unittest.main()
