"""The model and effort on every job (Dec 21, 2026): blank on every row before, because no tool but Claude Code tells
its commands (and only the effort), and Studio Lock read them nowhere else. Now, when neither the job nor the
environment says it, the tool's own settings file does: the two named fields only, and the history says where each
value came from (model_from, effort_from: flag, env or settings). Unknown stays blank.
Run: python -m unittest discover tests."""
import argparse
import json
import os
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_agent_id import clean, sl  # noqa: E402

CODEX = {"CODEX_THREAD_ID": "019a", "CODEX_VERSION": "0.99.0"}
CLAUDE = {"CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDECODE": "1"}


class FromSettings(unittest.TestCase):
    def setUp(self):
        self.root = os.path.realpath(tempfile.mkdtemp(prefix="sl-settings-"))
        self.addCleanup(shutil.rmtree, self.root, True)
        self.home, self.proj = os.path.join(self.root, "home"), os.path.join(self.root, "proj")
        self.sub = os.path.join(self.proj, "app")
        for d in (self.home, self.sub, os.path.join(self.proj, ".git")):
            os.makedirs(d)
        here = os.getcwd()
        self.addCleanup(os.chdir, here)
        os.chdir(self.sub)

    def put(self, p, text):
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w", encoding="utf-8") as f:
            f.write(text if isinstance(text, str) else json.dumps(text))

    def info(self, env, parent=None, chain=(), **said):
        a = argparse.Namespace(**{"report_" + k: v for k, v in said.items()})
        e = clean(STUDIO_LOCK_NO_AGENT_VERSION="1", HOME=self.home, USERPROFILE=self.home, **env)
        e.update(CODEX_HOME=os.path.join(self.home, ".codex"), CLAUDE_CONFIG_DIR=os.path.join(self.home, ".claude"))
        with mock.patch.dict(os.environ, e, clear=True), mock.patch.object(sl, "parent_agent", lambda: parent), \
                mock.patch.object(sl, "parent_chain", lambda levels=8: list(chain)):
            sl._DETECTED.clear()
            try:
                return sl.agent_info("My App", own=True, a=a)
            finally:
                sl._DETECTED.clear()

    def said(self, i):
        return tuple(i.get(k) for k in ("model", "model_from", "effort", "effort_from"))

    def codex(self, text, project=None):
        self.put(os.path.join(self.home, ".codex", "config.toml"), text)
        if project is not None:
            self.put(os.path.join(self.proj, ".codex", "config.toml"), project)

    def test_codex_names_its_model_and_effort_in_config_toml(self):
        self.assertEqual(self.said(self.info(CODEX)), (None,) * 4)          # no file: blank, never a guess
        self.codex('# mine\nmodel = "gpt-6.1-sol"   # the default\nmodel_reasoning_effort = \'high\'\n'
                   'approval_policy = "never"\n[tui]\nmodel = "not this one"\n')
        i = self.info(CODEX)
        self.assertEqual(self.said(i), ("gpt-6.1-sol", "settings", "high", "settings"))
        self.assertEqual((i["agent_src"]["model"], i["agent_src"]["effort"]), ("settings", "settings"))
        row = sl.agent_fields(i)                                             # what the history keeps
        self.assertEqual((row["model"], row["model_from"], row["effort_from"]), ("gpt-6.1-sol", "settings", "settings"))
        shown = sl.ai_fields(i)
        self.assertEqual(shown["ai"], "Codex \u00b7 gpt-6.1-sol \u00b7 high")
        self.assertIn("may be using another", shown["ai_note"])

    def test_what_the_job_or_the_environment_says_comes_first(self):
        self.codex('model = "gpt-6.1-sol"\nmodel_reasoning_effort = "high"\n')
        i = self.info(CODEX, model="gpt-6.1-mini")
        self.assertEqual(self.said(i), ("gpt-6.1-mini", "flag", "high", "settings"))
        self.assertEqual(self.said(self.info(dict(CODEX, STUDIO_LOCK_MODEL="o9", STUDIO_LOCK_EFFORT="low"))),
                         ("o9", "env", "low", "env"))
        self.assertNotIn("ai_note", sl.ai_fields(self.info(CODEX, model="a", effort="b")))

    def test_a_projects_config_counts_only_when_codex_trusts_it(self):
        user = 'model = "gpt-6.1-sol"\nmodel_reasoning_effort = "medium"\n'
        self.codex(user, project='model_reasoning_effort = "xhigh"\n')
        self.assertEqual(self.said(self.info(CODEX))[2], "medium")
        self.codex(user + '[projects.%s]\ntrust_level = "trusted"\n' % sl.toml_str(self.proj))
        self.assertEqual(self.said(self.info(CODEX)), ("gpt-6.1-sol", "settings", "xhigh", "settings"))
        self.codex(user + '[projects.%s]\ntrust_level = "untrusted"\n' % sl.toml_str(self.proj))
        self.assertEqual(self.said(self.info(CODEX))[2], "medium")

    def test_what_cant_be_known_stays_blank(self):
        for text in ('profile = "work"\nmodel = "gpt-6.1-sol"\n',            # a profile decides: which model, unknown
                     'model = 7\n', 'model = "a\nbroken', "model = \"\"\n", "x" * (sl.AGENT_SETTINGS_MAX + 5)):
            self.codex(text)
            self.assertEqual(self.said(self.info(CODEX)), (None,) * 4, text[:40])
        self.codex('model = "gpt-6.1-sol"\n')
        i = self.info({}, agent="codex")                                     # only said to be Codex: not its settings
        self.assertEqual(self.said(i), (None,) * 4)
        with mock.patch.dict(os.environ, clean(), clear=True):
            self.assertNotIn("model", sl.agent_info("codex@app"))            # another process's job

    def test_claude_codes_effort_from_its_environment_and_model_from_its_settings(self):
        user = os.path.join(self.home, ".claude", "settings.json")
        self.put(user, {"model": "opus", "effortLevel": "high", "env": {"ANTHROPIC_AUTH_TOKEN": "sk-hidden-1"},
                        "apiKeyHelper": "secret-helper"})
        i = self.info(dict(CLAUDE, CLAUDE_EFFORT="xhigh"))
        self.assertEqual(self.said(i), ("opus", "settings", "xhigh", "env"))
        self.assertNotIn("hidden", json.dumps(i))
        self.assertEqual(self.said(self.info(CLAUDE)), ("opus", "settings", None, None))   # the newest Opus ignores
        self.put(user, {"model": "claude-opus-4-6", "effortLevel": "high"})                # the user's effortLevel
        self.assertEqual(self.said(self.info(CLAUDE)), ("claude-opus-4-6", "settings", "high", "settings"))
        self.put(user, {"model": "claude-opus-5-6[1m]", "effortLevel": "low",
                        "modelSettings": {"claude-opus-5-6": {"effortLevel": "high"}}})
        self.assertEqual(self.said(self.info(CLAUDE)), ("claude-opus-5-6", "settings", "high", "settings"))
        self.assertEqual(self.said(self.info(dict(CLAUDE, ANTHROPIC_MODEL="claude-sonnet-5-6[1m]")))[:2],
                         ("claude-sonnet-5-6", "env"))
        self.put(user, {"model": "default"})
        self.assertEqual(self.said(self.info(CLAUDE)), (None,) * 4)

    def test_claude_codes_project_files_come_before_the_users(self):
        self.put(os.path.join(self.home, ".claude", "settings.json"), {"model": "opus"})
        self.put(os.path.join(self.proj, ".claude", "settings.json"), {"model": "sonnet", "effortLevel": "medium"})
        self.assertEqual(self.said(self.info(CLAUDE)), ("sonnet", "settings", "medium", "settings"))
        self.put(os.path.join(self.proj, ".claude", "settings.local.json"), {"model": "haiku"})
        self.assertEqual(self.said(self.info(CLAUDE))[0], "haiku")

    def test_antigravity_only_for_its_cli(self):
        self.put(os.path.join(self.home, ".gemini", "antigravity-cli", "settings.json"), {"model": "Gemini 3 Pro"})
        env = {"ANTIGRAVITY_AGENT": "1"}
        self.assertEqual(self.said(self.info(env, chain=["bash", "/usr/bin/agy --x"]))[:2], ("Gemini 3 Pro", "settings"))
        self.assertEqual(self.said(self.info(env, chain=["bash", "/opt/antigravity/antigravity"])), (None,) * 4)

    def test_only_settings_files_are_opened_never_a_sign_in_file(self):
        self.codex('model = "gpt-6.1-sol"\n')
        for d, n in ((".codex", "auth.json"), (".claude", ".credentials.json")):
            self.put(os.path.join(self.home, d, n), "{}")
        self.put(os.path.join(self.home, ".claude", "settings.json"), {"model": "opus"})
        opened, real = [], open

        def spy(p, *a, **k):
            opened.append(os.path.basename(str(p)))
            return real(p, *a, **k)
        with mock.patch.object(sl, "open", spy, create=True):
            self.info(CODEX)
            self.info(CLAUDE)
        self.assertIn("config.toml", opened)
        self.assertIn("settings.json", opened)
        self.assertFalse({"auth.json", ".credentials.json", ".claude.json"} & set(opened), opened)

    def test_a_real_job_keeps_it_in_the_history(self):
        self.codex('model = "gpt-6.1-sol"\nmodel_reasoning_effort = "medium"\n')
        env = clean(HOME=self.home, USERPROFILE=self.home, STUDIO_LOCK_HOME=os.path.join(self.root, "sl"),
                    STUDIO_LOCK_TESTING="1", STUDIO_LOCK_WSL_FORWARD="0", **CODEX)
        env["CODEX_HOME"] = os.path.join(self.home, ".codex")
        for k in ("STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY", "STUDIO_LOCK_CONFIG"):
            env.pop(k, None)
        r = subprocess.run([sys.executable, sl.__file__, "run", "--job", "ok", "--", sys.executable, "-c", "print(1)"],
                           env=env, cwd=self.sub, capture_output=True, text=True, timeout=120)
        self.assertEqual(r.returncode, 0, r.stdout + r.stderr)
        with open(os.path.join(self.root, "sl", "history.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        for kind in ("claimed", "released"):
            row = next(x for x in rows if x["kind"] == kind)
            self.assertEqual((row["agent"], row["model"], row["effort"], row["model_from"], row["effort_from"]),
                             ("codex", "gpt-6.1-sol", "medium", "settings", "settings"))


class NoAccounts(unittest.TestCase):
    """A cloud provider's address for a model names the account or project it belongs to: never kept (Dec 22, 2026)."""
    setUp, put, info = FromSettings.setUp, FromSettings.put, FromSettings.info
    ARN = "arn:aws:bedrock:us-east-2:123456789012:application-inference-profile/abcd1234"
    BAD = (ARN, "projects/my-project-77/locations/us/publishers/x/models/y", "123456789012", "acct-123456789012-opus",
           "me@corp.example", "https://x.example/v1", "a" * 65, "", "opus;rm", "acct 1234 5678 9012", "1234-5678-9012",
           "my-gcp/claude-opus-5-6", "corp/anthropic/claude-opus-5-6", "anthropic/123456789012", "qwen3:my-account",
           "opus (jane@corp.example)", "opus (4821)")

    def test_only_a_plain_name_is_a_model(self):
        for v in self.BAD:
            self.assertIsNone(sl.plain_model(v), v)
        for v in ("opus", "opusplan", "claude-opus-5-6", "claude-sonnet-4-5-20250929", "gpt-6.1-sol", "Gemini 3 Pro",
                  "us.anthropic.claude-sonnet-4-5-20250929-v1:0", "claude-opus-4@20250929", "o3",
                  "Gemini 3 Pro (High)", "anthropic/claude-opus-5-6", "openrouter/openai/gpt-5", "qwen3:8b",
                  "llama3.1:70b-instruct-q4_K_M", "gpt-oss:120b", "qwen3:latest"):
            self.assertEqual(sl.plain_model(v), v)

    def test_an_account_never_reaches_the_history_by_any_way_in(self):
        env = CLAUDE
        for v in self.BAD[:2]:
            self.put(os.path.join(self.home, ".claude", "settings.json"), {"model": v, "effortLevel": "high"})
            self.assertNotIn("model", self.info(env))
            self.assertNotIn("model", self.info(dict(env, ANTHROPIC_MODEL=v)))
            self.assertNotIn("model", self.info(dict(env, STUDIO_LOCK_MODEL=v)))
            old = {"agent": "claude", "model": v, "model_reported": v}         # a booking an earlier build made
            self.assertNotRegex(json.dumps([sl.agent_fields(old), sl.ai_fields(old)]), "1234|my-project")

    def test_max_is_not_a_level_the_file_can_set(self):
        """code.claude.com/docs/en/model-config: effortLevel takes low, medium, high or xhigh, and not max."""
        for level, want in (("max", None), ("xhigh", "xhigh"), ("ultracode", None)):
            self.put(os.path.join(self.home, ".claude", "settings.json"), {"model": "claude-opus-4-6", "effortLevel": level})
            self.assertEqual(self.info(CLAUDE).get("effort"), want)


if __name__ == "__main__":
    unittest.main()
