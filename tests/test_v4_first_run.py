"""First run without a terminal (Dec 19, 2026): studio_lock.py opened with no command (a double-click) asks with the
Studio Lock box, sets itself up for this user (setup --yes: hooks, shortcuts, the background service, no
administrator) and opens the dashboard; once set up it just opens the dashboard. Never inside an agent, never
without a box (then the usage message, as before). Tests never set anything up for real.
Run: python -m unittest discover tests."""
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402
from test_v4_sandboxes import SandboxSetupBase, tree_home  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


class FirstRun(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.addCleanup(os.chdir, os.getcwd())              # the first run works from the home folder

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


class FirstRunSandboxes(SandboxSetupBase):
    """A double-click starts in the folder studio_lock.py sits in. Setup took that for a folder agents work in and
    left the board's folder out of Codex's and Claude Code's sandboxes: agents there got NO ACCESS (exit 77)."""

    def double_click(self):
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        place = self.h("Downloads")
        os.makedirs(place, exist_ok=True)
        script = os.path.join(place, "studio_lock.py")
        self.write(script, "# the file")
        os.chdir(place)
        p = mock.patch.object(sl, "_real_script", lambda: script)       # for the undo too: it is that file's
        p.start()
        self.addCleanup(p.stop)
        with mock.patch.object(sl, "setup_script_place", sl._real_script_place), \
                mock.patch.object(sl, "screen_can_ask", lambda: True), \
                mock.patch.object(sl, "agent_here", lambda: None), \
                mock.patch.object(sl, "shortcut_state", lambda plan: "missing"), \
                mock.patch.object(sl, "ask_person_on_screen", lambda q, labels=None: True), \
                mock.patch.object(sl, "dashboard_launch", lambda cp, port: 0):
            code = sl.first_run()
        with open(sl.private_file("first-run.log", sl.path("first-run.log")), encoding="utf-8") as f:
            return code, f.read()

    def test_the_first_run_opens_the_sandboxes_like_setup_and_undo_puts_them_back(self):
        toml = "# mine\nmodel = \"o5\"\n[sandbox_workspace_write]\nwritable_roots = [\"/opt/x\"]\n"
        self.write(self.h(".codex", "config.toml"), toml)
        self.write(self.h(".claude", "settings.json"), '{\n  "model": "x"\n}\n')
        self.write(self.h("Downloads", "studio_lock.py"), "# the file")
        before = tree_home(self.home)
        code, log = self.double_click()
        self.assertEqual(code, 0, log)
        self.assertNotIn("no folder was added", log)
        got = self.read(self.h(".codex", "config.toml"))
        self.assertIn('writable_roots = ["/opt/x", %s]' % sl.toml_str(self.sl_home), got)
        if not sl.IS_WIN:                                   # its sandbox runs on macOS, Linux and WSL2 only
            self.assertIn(self.sl_home, json.loads(self.read(self.h(".claude", "settings.json")))
                          ["sandbox"]["filesystem"]["allowWrite"])
        code, out = self.run_setup(undo=True, yes=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(tree_home(self.home), before)

    def test_a_file_opened_inside_a_project_still_adds_nothing(self):
        os.makedirs(self.h(".codex"))
        os.makedirs(self.h("Downloads", ".git"))
        code, log = self.double_click()
        self.assertIn("inside a git work tree", log)
        self.assertNotIn("writable_roots", self.read(self.h(".codex", "config.toml"))
                         if os.path.exists(self.h(".codex", "config.toml")) else "")


if __name__ == "__main__":
    unittest.main()
