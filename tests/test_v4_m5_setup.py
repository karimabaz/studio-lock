"""Studio Lock 4, milestone 5b: `setup` and `setup --undo` for AI agent tools, and the hooks they add. Run: python -m
unittest discover tests. Every test runs with HOME, USERPROFILE and APPDATA pointing at a throwaway folder, so nothing
is written to the real home; the person's typed word is stood in for with a patch, as in the other tests."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, sl  # noqa: E402

TOOL_VARS = [k for k in os.environ if k.startswith(("CLAUDE", "CODEX_", "GEMINI_", "CURSOR_", "OPENCODE", "COPILOT_"))]


def tree(root):
    """{relative path: bytes} for every file under root."""
    out = {}
    for d, _, files in os.walk(root):
        for n in files:
            p = os.path.join(d, n)
            with open(p, "rb") as f:
                out[os.path.relpath(p, root)] = f.read()
    return out


class SetupBase(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="studio-lock-m5-")
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home = os.path.join(self.root, "home")
        self.sl_home = os.path.join(self.root, "sl")
        os.makedirs(self.home)
        env = {"HOME": self.home, "USERPROFILE": self.home, "APPDATA": os.path.join(self.home, "AppData"),
               "STUDIO_LOCK_HOME": self.sl_home, "STUDIO_LOCK_WSL_FORWARD": "0"}
        patch = mock.patch.dict(os.environ, env)
        patch.start()
        self.addCleanup(patch.stop)
        for k in TOOL_VARS + ["STUDIO_LOCK_CONFIG", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY"]:
            os.environ.pop(k, None)                     # restored when the patch above stops
        for name, value in (("_which", lambda n: None), ("person_confirms", lambda what, **k: (True, None))):
            p = mock.patch.object(sl, name, value)
            p.start()
            self.addCleanup(p.stop)
        self.assertEqual(os.path.expanduser("~"), self.home)

    def h(self, *parts):
        return os.path.join(self.home, *parts)

    def write(self, p, text):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(text.encode("utf-8"))

    def read(self, p):
        with open(p, "rb") as f:
            return f.read().decode("utf-8")

    def run_setup(self, *args, **kw):
        out = io.StringIO()
        code = sl.setup_command(out=out, **kw) if not args else sl.setup_command(*args, out=out, **kw)
        return code, out.getvalue()


class SetupAndUndo(SetupBase):
    def test_setup_then_undo_puts_every_file_back_byte_for_byte(self):
        settings = '{"model": "opus", "hooks": {"PreToolUse": [{"matcher": "Edit", "hooks": [{"type": "command", ' \
                   '"command": "echo edit"}]}]}}'           # compact, no final newline: not how setup writes JSON
        self.write(self.h(".claude", "settings.json"), settings)
        self.write(self.h(".config", "amp", "AGENTS.md"), "# Mine\r\nKeep this.")
        os.makedirs(self.h(".codex"))
        before = tree(self.home)
        code, out = self.run_setup(tools=list(sl.SETUP_TOOLS), yes=True)
        self.assertEqual(code, 0, out)
        s = json.loads(self.read(self.h(".claude", "settings.json")))
        self.assertEqual(s["hooks"]["PreToolUse"][0]["matcher"], "Edit")          # theirs first, untouched
        self.assertIn(sl.SETUP_MARK, s["hooks"]["PreToolUse"][1]["hooks"][0]["command"])
        self.assertEqual(s["hooks"]["SessionEnd"][0]["hooks"][0]["timeout"], 1)
        self.assertIn(sl.SETUP_BLOCK_BEGIN, self.read(self.h(".config", "amp", "AGENTS.md")))
        self.assertTrue(self.read(self.h(".config", "amp", "AGENTS.md")).startswith("# Mine\r\nKeep this.\r\n"))
        for p in (self.h(".agents", "skills", "studio-lock", "SKILL.md"), self.h(".claude", "skills", "studio-lock",
                  "SKILL.md"), self.h(".cline", "skills", "studio-lock", "SKILL.md"), self.h(".codex", "hooks.json"),
                  self.h(".cursor", "hooks.json"), self.h(".gemini", "config", "rules", "studio-lock.md"),
                  self.h("Documents", "Cline", "Rules", "studio-lock.md"),
                  self.h(".copilot", "copilot-instructions.md"),
                  self.h(".config", "opencode", "AGENTS.md")):
            self.assertTrue(os.path.isfile(p), p)
        m = sl.setup_manifest()
        self.assertTrue(all(k.startswith(os.path.normcase(os.path.realpath(self.home))) for k in m["files"]))
        self.assertTrue(all(r["after_sha256"] for r in m["files"].values()))
        code, out = self.run_setup(undo=True, yes=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(tree(self.home), before)                                  # every byte, every file
        self.assertEqual(sorted(os.listdir(self.home)), sorted([".claude", ".config", ".codex"]))  # made folders go
        self.assertEqual(sl.setup_manifest()["files"], {})

    def test_undo_after_another_tool_edited_removes_only_studio_locks_entries(self):
        self.write(self.h(".claude", "settings.json"), '{\n  "hooks": {\n    "PreToolUse": []\n  }\n}\n')
        self.assertEqual(self.run_setup(tools=["claude", "cursor", "copilot"], yes=True)[0], 0)
        # a phone launcher's PC companion adds its own hooks to the same files, after Studio Lock's
        p = self.h(".claude", "settings.json")
        s = json.loads(self.read(p))
        s["hooks"]["PreToolUse"].append({"matcher": "Bash", "hooks": [{"type": "command", "command": "companion a"}]})
        s["hooks"]["SessionEnd"][0]["hooks"].append({"type": "command", "command": "companion b"})
        s["hooks"]["Stop"] = [{"hooks": [{"type": "command", "command": "companion c"}]}]
        self.write(p, json.dumps(s, indent=2) + "\n")
        c = self.h(".cursor", "hooks.json")
        cur = json.loads(self.read(c))
        cur["hooks"]["sessionStart"].insert(0, {"command": "companion d"})
        self.write(c, json.dumps(cur, indent=2) + "\n")
        ci = self.h(".copilot", "copilot-instructions.md")
        self.write(ci, "Theirs before.\n\n" + self.read(ci) + "Theirs after.\n")
        code, out = self.run_setup(undo=True, yes=True)
        self.assertEqual(code, 0, out)
        self.assertIn("only Studio Lock's own entries come out", out)
        s = json.loads(self.read(p))
        self.assertEqual(s, {"hooks": {"PreToolUse": [{"matcher": "Bash", "hooks": [
            {"type": "command", "command": "companion a"}]}], "SessionEnd": [{"hooks": [
                {"type": "command", "command": "companion b"}]}], "Stop": [{"hooks": [
                    {"type": "command", "command": "companion c"}]}]}})
        self.assertNotIn(sl.SETUP_MARK, self.read(p))
        self.assertEqual(json.loads(self.read(c)), {"version": 1, "hooks": {"sessionStart": [
            {"command": "companion d"}]}})
        self.assertEqual(self.read(ci), "Theirs before.\n\nTheirs after.\n")
        self.assertFalse(os.path.exists(self.h(".agents", "skills", "studio-lock", "SKILL.md")))

    def test_dry_run_writes_nothing_anywhere(self):
        self.write(self.h(".claude", "settings.json"), "{}\n")
        before = tree(self.root)
        code, out = self.run_setup(tools=list(sl.SETUP_TOOLS), dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertIn("Dry run: nothing was written", out)
        self.assertIn("+++ ", out)                                                 # the diff is shown
        self.assertEqual(tree(self.root), before)
        self.assertFalse(os.path.exists(self.sl_home) and os.listdir(os.path.join(self.sl_home)) and
                         os.path.exists(os.path.join(self.sl_home, "setup")))
        self.run_setup(tools=["claude"], yes=True)
        before = tree(self.root)
        code, out = self.run_setup(undo=True, dry_run=True)
        self.assertEqual(code, 0, out)
        self.assertEqual(tree(self.root), before)

    def test_writing_needs_the_person(self):
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (False, "it runs inside an agent")):
            code, out = self.run_setup(tools=["claude"], yes=True)
        self.assertEqual(code, 1)
        self.assertIn("Nothing was written", out)
        self.assertEqual(tree(self.home), {})
        env = dict(os.environ, CLAUDECODE="1")                                     # the real command, from an agent
        p = subprocess.run([sys.executable, SCRIPT, "setup", "--tool", "claude", "--yes"], capture_output=True,
                           text=True, env=env, stdin=subprocess.DEVNULL, timeout=120)
        self.assertEqual(p.returncode, 1, p.stdout + p.stderr)
        self.assertEqual(tree(self.home), {})

    def test_setup_twice_changes_nothing_and_detects_installed_tools(self):
        os.makedirs(self.h(".cursor"))
        code, out = self.run_setup(yes=True)
        self.assertEqual(code, 0, out)
        self.assertIn("cursor", out)
        self.assertTrue(os.path.isfile(self.h(".cursor", "hooks.json")))
        self.assertFalse(os.path.exists(self.h(".claude")))                        # not found, not touched
        before = tree(self.home)
        code, out = self.run_setup(yes=True)
        self.assertIn("Nothing to change", out)
        self.assertEqual(tree(self.home), before)

    def test_a_shared_skill_stays_while_another_tool_uses_it(self):
        self.run_setup(tools=["codex", "cursor"], yes=True)
        skill = self.h(".agents", "skills", "studio-lock", "SKILL.md")
        code, out = self.run_setup(tools=["codex"], undo=True, yes=True)
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.isfile(skill))
        self.assertFalse(os.path.exists(self.h(".codex", "hooks.json")))
        self.run_setup(tools=["cursor"], undo=True, yes=True)
        self.assertFalse(os.path.exists(skill))

    def test_a_file_that_seems_to_hold_a_key_is_not_copied_and_undo_still_works(self):
        text = '{\n  "env": {\n    "SOME_API_KEY": "abcd1234efgh"\n  }\n}\n'
        self.write(self.h(".claude", "settings.json"), text)
        self.run_setup(tools=["claude"], yes=True)
        rec = [r for r in sl.setup_manifest()["files"].values() if r["path"].endswith("settings.json")][0]
        self.assertIsNone(rec["backup"])
        self.assertNotIn("abcd1234efgh", json.dumps(sl.setup_manifest()))
        for d, _, files in os.walk(self.sl_home):
            for n in files:
                with open(os.path.join(d, n), "rb") as f:
                    self.assertNotIn(b"abcd1234efgh", f.read(), n)
        self.run_setup(undo=True, yes=True)
        self.assertEqual(self.read(self.h(".claude", "settings.json")), text)

    def test_files_it_cant_read_safely_are_left_alone(self):
        jsonc = '{\n  // a comment\n  "hooks": {}\n}\n'
        self.write(self.h(".claude", "settings.json"), jsonc)
        self.write(self.h(".agents", "skills", "studio-lock", "SKILL.md"), "someone else's skill\n")
        code, out = self.run_setup(tools=["claude", "codex"], yes=True)
        self.assertEqual(code, 0, out)
        self.assertIn("isn't plain JSON", out)
        self.assertEqual(self.read(self.h(".claude", "settings.json")), jsonc)
        self.assertEqual(self.read(self.h(".agents", "skills", "studio-lock", "SKILL.md")), "someone else's skill\n")

    def test_documented_conflicts_are_respected(self):
        self.write(self.h(".claude", "CLAUDE.md"), "mine\n")                    # OpenCode reads it only without
        self.write(self.h(".codex", "config.toml"), 'model = "x"\n[hooks]\n')     # its own AGENTS.md; Codex warns on
        code, out = self.run_setup(tools=["opencode", "codex"], yes=True)        # hooks.json plus [hooks]
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(self.h(".config", "opencode", "AGENTS.md")))
        self.assertFalse(os.path.exists(self.h(".codex", "hooks.json")))
        self.assertTrue(os.path.isfile(self.h(".codex", "AGENTS.md")))

    def test_project_files_and_never_project_hooks(self):
        proj = os.path.join(self.root, "proj")
        self.write(os.path.join(proj, "AGENTS.md"), "# Project\n")
        code, out = self.run_setup(tools=["claude", "codex"], project=proj, yes=True)
        self.assertEqual(code, 0, out)
        self.assertIn(sl.SETUP_BLOCK_BEGIN, self.read(os.path.join(proj, "AGENTS.md")))
        self.assertTrue(os.path.isfile(os.path.join(proj, ".claude", "skills", "studio-lock", "SKILL.md")))
        self.assertTrue(os.path.isfile(os.path.join(proj, ".agents", "skills", "studio-lock", "SKILL.md")))
        self.assertFalse(os.path.exists(os.path.join(proj, ".claude", "settings.json")))   # Copilot reads it too
        self.run_setup(undo=True, yes=True)
        self.assertEqual(tree(proj), {"AGENTS.md": b"# Project\n"})

    def test_unknown_tool_is_a_usage_error(self):
        self.assertEqual(self.run_setup(tools=["notatool"])[0], 2)


class Hooks(SetupBase):
    def hook(self, event, data, env=None, command=None):
        cmd = command or sl.setup_hook_command(event)
        e = dict(os.environ, **(env or {}))
        t = time.time()
        p = subprocess.run(cmd, shell=True, input=data if isinstance(data, str) else json.dumps(data),
                           capture_output=True, text=True, env=e, timeout=60)
        return p.returncode, p.stdout, time.time() - t

    def test_a_heavy_command_gets_a_note_and_nothing_is_decided(self):
        code, out, _ = self.hook("claude-pre-tool-use", {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                                         "tool_input": {"command": "npm run build"}})
        self.assertEqual(code, 0)
        o = json.loads(out)["hookSpecificOutput"]
        self.assertEqual(set(o), {"hookEventName", "additionalContext"})         # never a permission decision
        self.assertIn("run --", o["additionalContext"])
        for cmd in ("git status", "studio_lock run -- npm test", "ls -la"):
            code, out, _ = self.hook("codex-pre-tool-use", {"hook_event_name": "PreToolUse", "tool_name": "Bash",
                                                            "tool_input": {"command": cmd}})
            self.assertEqual((code, out), (0, ""), cmd)

    def test_fail_open_on_every_path(self):
        for data in ("", "not json", "[1,2]", '{"hook_event_name": "PreToolUse", "tool_input": 5}'):
            code, out, _ = self.hook("claude-pre-tool-use", data)
            self.assertEqual((code, out), (0, ""), data)
        missing = sl.setup_hook_command("claude-pre-tool-use").replace("studio_lock.py", "gone_away.py")
        code, out, _ = self.hook("claude-pre-tool-use", "{}", command=missing)
        self.assertEqual((code, out), (0, ""))                                      # Studio Lock removed: exit 0
        p = subprocess.run([sys.executable, SCRIPT, "hook", "--bogus", "x", "y"], input="{}", capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)                                 # never argparse's 2
        code, out, _ = self.hook("claude-pre-tool-use", {"cursor_version": "2", "hook_event_name": "PreToolUse",
                                                         "tool_name": "Bash", "tool_input": {"command": "npm test"}})
        self.assertEqual((code, out), (1, ""))      # Cursor imports Claude hooks: its documented "logged, proceeds"
        code, out, took = self.hook("claude-session-end", {"hook_event_name": "SessionEnd"})
        self.assertEqual((code, out), (0, ""))
        self.assertLess(took, 20)

    def test_cursor_session_start_gives_context_only(self):
        code, out, _ = self.hook("cursor-session-start", {"hook_event_name": "sessionStart"})
        self.assertEqual(code, 0)
        self.assertEqual(set(json.loads(out)), {"additional_context"})

    def test_heavy_detection(self):
        for cmd, kind in (("pytest -q", "test"), ("cd app && npm test", "test"), ("FOO=1 make -j8", "build"),
                          ("cargo build --release", "build"), ("ollama run llama3", "ai"), ("echo build", None),
                          ("git commit -m 'add tests'", None), ("python studio_lock.py run -- pytest", None)):
            self.assertEqual(sl.setup_heavy(cmd), kind, cmd)


class RepoFiles(unittest.TestCase):
    def read(self, *parts):
        with open(os.path.join(ROOT, *parts), encoding="utf-8") as f:
            return f.read()

    def test_the_skill_and_block_in_the_repo_match_what_setup_writes(self):
        self.assertEqual(self.read("skills", "studio-lock", "SKILL.md"), sl.setup_skill_text(sl.SETUP_HOW_GENERIC))
        self.assertEqual(self.read("docs", "AGENTS-block.md"), sl.setup_block(sl.SETUP_HOW_GENERIC) + "\n")

    def test_skills_follow_the_agent_skills_format(self):
        for parts in (("skills", "studio-lock", "SKILL.md"), ("integrations", "openclaw", "studio-lock", "SKILL.md")):
            text = self.read(*parts)
            m = re.match(r"^---\n(.*?)\n---\n", text, re.S)
            self.assertTrue(m, parts)
            front = dict(re.match(r"^([\w-]+):\s*(.*)$", x).groups() for x in m.group(1).split("\n")
                         if re.match(r"^[\w-]+:", x))
            self.assertEqual(front["name"], parts[-2])                              # matches its folder
            self.assertTrue(re.match(r"^[a-z0-9]+(-[a-z0-9]+)*$", front["name"]))
            self.assertTrue(0 < len(front["description"]) <= 1024)
        json.loads(re.search(r"^metadata: (.*)$", self.read("integrations", "openclaw", "studio-lock", "SKILL.md"),
                             re.M).group(1))

    def test_no_long_dashes_in_new_files(self):
        for parts in (("docs", "SETUP.md"), ("docs", "AGENTS-block.md"), ("skills", "studio-lock", "SKILL.md"),
                      ("integrations", "openclaw", "studio-lock", "SKILL.md"),
                      ("integrations", "orca", "orca-plugin.draft.json")):
            self.assertNotRegex(self.read(*parts), "[\u2013\u2014]", parts)


if __name__ == "__main__":
    unittest.main()
