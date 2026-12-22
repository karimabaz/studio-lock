"""Studio Lock 4: which AI agent ran each job, and what is known of it (version, model, effort), so the person can
compare agents on real numbers. Detected from the markers each tool documents for the shell commands it runs, from
the parent processes, or reported by the agent itself; never from prompts, accounts, keys or another tool's settings.
Run: python -m unittest discover tests."""
import argparse
import datetime
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402

MARKERS = ([k for k, _ in sl.AGENT_ENV] + list(sl.AGENT_NAMED_ENV) + list(sl.AGENT_ANY_ENV) +
           list(sl.AGENT_STRONG_CLAUDE) + [k for k, _ in sl.AGENT_VERSION_ENV] + [k for k, _ in sl.AGENT_EFFORT_ENV] +
           ["STUDIO_LOCK_AGENT", "STUDIO_LOCK_MODEL", "STUDIO_LOCK_EFFORT", "OPENCLAW_TERMINAL"])


def clean(**extra):
    """os.environ without any agent's marker, plus `extra`; the agents' settings folders point nowhere, so a real
    settings file of this computer's never names a model here."""
    env = {k: v for k, v in os.environ.items() if k not in MARKERS and k != "ANTHROPIC_MODEL"}
    env.update({k: os.path.join(HERE, "no-such-folder") for k in ("CODEX_HOME", "CLAUDE_CONFIG_DIR")})
    env.update(extra)
    return env


def table(rows, me):
    """A fake process table: {pid: [parent, group, memory, text]} from [(pid, parent, text)], and our parent."""
    return {pid: [ppid, None, None, text] for pid, ppid, text in rows}, me


class Markers(unittest.TestCase):
    def test_each_documented_marker_names_its_agent(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            for k, name in sl.AGENT_ENV:
                if k in sl.AGENT_WEAK_ENV:
                    continue
                self.assertEqual(sl.env_agent({k: "1"}), name, k)
            self.assertEqual(sl.env_agent({"CODEX_SANDBOX": "seatbelt"}), "codex")
            self.assertEqual(sl.env_agent({"CODEX_THREAD_ID": "019a"}), "codex")         # Codex on Windows too
            self.assertEqual(sl.env_agent({"AI_AGENT": "github_copilot_vscode_agent"}), "copilot")
            self.assertEqual(sl.env_agent({"AI_AGENT": "hermes-agent"}), "hermes")
            self.assertEqual(sl.env_agent({"AI_AGENT": "opencode", "AGENT": "1"}), "opencode")
            self.assertEqual(sl.env_agent({"AGENT": "amp"}), "amp")

    def test_markers_that_name_nobody(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            for env in ({}, {"AGENT": "1"}, {"AI_AGENT": "some-new-tool"}, {"VSCODE_AGENT": "1"},
                        {"OPENCLAW_TERMINAL": "1"}, {"TERM_PROGRAM": "vscode"}, {"CLAUDECODE": "1"}):
                self.assertIsNone(sl.env_agent(env), env)
            self.assertFalse(sl.any_agent_env({}))
            self.assertFalse(sl.any_agent_env({"TERM_PROGRAM": "vscode", "OPENCLAW_TERMINAL": "1"}))
            for env in ({"VSCODE_AGENT": "1"}, {"CLAUDECODE": "1"}):       # an agent, but which one is not said
                self.assertTrue(sl.any_agent_env(env), env)

    def test_claudecode_alone_is_a_person_terminal_until_something_stronger_says_otherwise(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            self.assertIsNone(sl.env_agent({"CLAUDECODE": "1"}))
            for strong in sl.AGENT_STRONG_CLAUDE:
                self.assertEqual(sl.env_agent({"CLAUDECODE": "1", strong: "x"}), "claude", strong)
        with mock.patch.dict(os.environ, clean(CLAUDECODE="1"), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: "claude"):
            self.assertEqual(sl.detected_agent(), ("claude", "parent"))
        with mock.patch.dict(os.environ, clean(CLAUDECODE="1"), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None):
            self.assertEqual(sl.by_whom(), "agent")                      # the person's own checks still fail closed
            self.assertTrue(sl.agent_here())
            self.assertIsNone(sl.agent_of("Crescent Lands", own=True))

    def test_one_agent_inside_another_goes_by_the_nearest(self):
        env = {"CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDECODE": "1", "CODEX_THREAD_ID": "019a"}
        with mock.patch.object(sl, "parent_agent", lambda: "codex"):
            self.assertEqual(sl.env_agent(env), "codex")
        with mock.patch.object(sl, "parent_agent", lambda: None):
            self.assertEqual(sl.env_agent(env), "claude")                # no word from the parents: the first
        with mock.patch.object(sl, "parent_agent", lambda: None):        # OpenCode inside VS Code's agent terminal
            self.assertEqual(sl.env_agent({"OPENCODE": "1", "COPILOT_AGENT": "1",
                                           "AI_AGENT": "github_copilot_vscode_agent"}), "opencode")


class Parents(unittest.TestCase):
    def chain(self, rows, me):
        t, ppid = table(rows, me)
        with mock.patch.object(sl, "_PROC_DIRECT", False), mock.patch.object(sl, "proc_table", lambda: t), \
                mock.patch.object(sl.os, "getppid", lambda: ppid):
            return sl.parent_agent()

    def test_windows_agents_by_their_programs(self):
        self.assertEqual(self.chain([(10, 9, "powershell.exe"), (9, 8, "language_server_windows_x64.exe"),
                                     (8, 7, "Antigravity.exe"), (7, 1, "explorer.exe")], 10), "antigravity")
        self.assertEqual(self.chain([(10, 9, "pwsh.exe"), (9, 1, "agy.exe")], 10), "antigravity")
        self.assertEqual(self.chain([(10, 9, "cmd.exe"), (9, 8, "codex.exe"),
                                     (8, 1, "node.exe C:\\Users\\k\\AppData\\Roaming\\npm\\node_modules\\@openai\\"
                                            "codex\\bin\\codex.js")], 10), "codex")
        self.assertEqual(self.chain([(10, 9, "powershell.exe"), (9, 8, "codex-command-runner.exe"),
                                     (8, 1, "codex.exe")], 10), "codex")
        self.assertEqual(self.chain([(10, 9, "bash.exe"), (9, 1, "claude.exe")], 10), "claude")

    def test_a_person_terminal_in_an_editor_is_no_agent(self):
        for host in ("Antigravity.exe", "Code.exe", "Cursor.exe", "Windsurf.exe", "WindowsTerminal.exe"):
            self.assertIsNone(self.chain([(10, 9, "powershell.exe"), (9, 8, host), (8, 7, host),
                                          (7, 1, "explorer.exe")], 10), host)
        self.assertIsNone(self.chain([(10, 9, "-bash"), (9, 8, "/usr/libexec/gnome-terminal-server"),
                                      (8, 1, "/usr/lib/systemd/systemd --user")], 10))
        self.assertIsNone(self.chain([(10, 9, "powershell.exe"), (9, 8, "language_server_windows_x64.exe"),
                                      (8, 1, "Windsurf.exe")], 10))         # another editor's language server
        self.assertIsNone(self.chain([], 10))                               # no table: nothing guessed

    def test_linux_and_mac_command_lines(self):
        self.assertEqual(self.chain([(10, 9, "/bin/bash -c npm test"),
                                     (9, 1, "node /usr/lib/node_modules/@openai/codex/bin/codex.js")], 10), "codex")
        self.assertEqual(self.chain([(10, 9, "/bin/zsh -c make"),
                                     (9, 1, "node /opt/homebrew/lib/node_modules/@google/gemini-cli/dist/index.js")],
                                    10), "gemini")
        self.assertEqual(self.chain([(10, 1, "node /usr/local/lib/node_modules/@github/copilot/index.js")], 10),
                         "copilot")
        self.assertEqual(self.chain([(10, 9, "/bin/bash"), (9, 1, "/home/k/.local/bin/claude --continue")], 10),
                         "claude")
        self.assertEqual(self.chain([(10, 9, "/bin/bash"), (9, 1, "/usr/share/antigravity/resources/bin/"
                                     "language_server_linux_x64 --app_data_dir antigravity")], 10), "antigravity")
        self.assertEqual(self.chain([(10, 9, "/bin/bash"), (9, 8, "/opt/ag/language_server"),
                                     (8, 1, "/usr/share/antigravity/antigravity --type=utility")], 10), "antigravity")

    def test_the_parents_are_read_once_per_process(self):
        calls = []

        def counted():
            calls.append(1)
            return "antigravity"
        with mock.patch.dict(os.environ, clean(), clear=True), mock.patch.object(sl, "parent_agent", counted):
            for _ in range(5):
                self.assertEqual(sl.detected_agent(), ("antigravity", "parent"))
            self.assertEqual(sl.agent_info("Crescent Lands", own=True)["agent"], "antigravity")
        self.assertEqual(len(calls), 1)

    def test_the_kit_case_an_app_name_owner_still_gets_its_agent(self):
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1"), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: "antigravity"):
            info = sl.agent_info("Crescent Lands", own=True)
            self.assertEqual((info["agent"], info["agent_src"]["agent"]), ("antigravity", "parent"))
            self.assertIsNone(sl.agent_info("Crescent Lands")["agent"])  # another process's job: nothing guessed
        with mock.patch.dict(os.environ, clean(CODEX_THREAD_ID="019a", CODEX_VERSION="0.99.0"), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None):
            info = sl.agent_info("Crescent Lands", own=True)
            self.assertEqual(info, {"agent": "codex", "agent_version": "0.99.0",
                                    "agent_src": {"agent": "env", "agent_version": "env"}})


class Reported(unittest.TestCase):
    def info(self, owner="Crescent Lands", env=None, parent=None, **said):
        a = argparse.Namespace(**{"report_" + k: v for k, v in said.items()})
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1", **(env or {})), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: parent):
            return sl.agent_info(owner, own=True, a=a)

    def test_an_agent_may_say_what_it_is(self):
        i = self.info(agent="OpenAI Codex", model="gpt-5.1-codex", effort="high")
        self.assertEqual(i, {"agent": "codex", "model": "gpt-5.1-codex", "effort": "high",
                             "model_from": "flag", "effort_from": "flag",
                             "agent_src": {"agent": "reported", "model": "reported", "effort": "reported"}})
        i = self.info(env={"STUDIO_LOCK_AGENT": "amp", "STUDIO_LOCK_MODEL": "claude-opus-4-5",
                           "STUDIO_LOCK_EFFORT": "smart"})
        self.assertEqual((i["agent"], i["model"], i["effort"]), ("amp", "claude-opus-4-5", "smart"))
        self.assertEqual((i["model_from"], i["effort_from"]), ("env", "env"))
        self.assertEqual(self.info(agent="My Own Tool")["agent"], "my own tool")   # kept, as said, but short

    def test_a_reported_name_never_overrides_a_detected_one(self):
        i = self.info(env={"CLAUDE_CODE_CHILD_SESSION": "1", "CLAUDE_EFFORT": "xhigh"}, agent="codex",
                      effort="low", model="opus")
        self.assertEqual((i["agent"], i["agent_reported"]), ("claude", "codex"))
        self.assertEqual((i["effort"], i["effort_reported"]), ("xhigh", "low"))
        self.assertEqual(i["agent_src"], {"agent": "env", "effort": "env", "model": "reported"})
        i = self.info(parent="antigravity", agent="Antigravity")
        self.assertNotIn("agent_reported", i)
        i = self.info(owner="gemini@app", agent="claude")
        self.assertEqual((i["agent"], i["agent_reported"], i["agent_src"]["agent"]), ("gemini", "claude", "owner"))

    def test_values_are_redacted_filtered_and_short(self):
        i = self.info(model="opus\x07\u200b\u202e-4\n5", effort="very high " * 10,
                      agent=("sk-" + "ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789"))
        self.assertEqual(i["model"], "opus-4 5")
        self.assertTrue(i["effort"].startswith("very high") and len(i["effort"]) <= sl.AGENT_FIELD_MAX, i)
        self.assertNotIn("abcdefghij", json.dumps(i))
        self.assertIsNone(sl.agent_value("\x00\x1b\u200b"))
        self.assertIsNone(sl.agent_value({"model": "x"}))
        self.assertEqual(sl.agent_value("abcd " * 100), ("abcd " * 8).strip())
        self.assertEqual(sl.agent_value("a" * 500), "***")                 # one long unbroken word: redacted first

    def test_the_version_is_asked_at_most_once_a_day(self):
        th = TempHome()
        home = th.__enter__()
        self.addCleanup(th.__exit__, None, None, None)
        runs = []

        def fake_run(argv, out):
            runs.append(argv)
            self.assertEqual(argv, ["/x/claude", "--version"])
            return "2.1.300 (Claude Code)\n"
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_HOME=home), clear=True), \
                mock.patch.object(sl, "agent_exe", lambda prog, parents=None: "/x/" + prog), \
                mock.patch.object(sl, "_run_version", fake_run):
            for _ in range(3):
                self.assertEqual(sl.agent_version("claude"), ("2.1.300", "self"))
            self.assertEqual(sl.agent_version("gemini"), (None, None))      # no cheap, known --version: not asked
            with open(os.path.join(home, "agent_versions.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["claude"], "2.1.300")
        self.assertEqual(len(runs), 1)
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_HOME=home), clear=True), \
                mock.patch.object(sl, "agent_exe", lambda prog, parents=None: None):
            with open(os.path.join(home, "agent_versions.json"), "w", encoding="utf-8") as f:
                json.dump({"day": "2000-01-01", "claude": "1.0.0"}, f)      # yesterday's answer is asked again
            self.assertEqual(sl.agent_version("claude"), (None, None))
            with open(os.path.join(home, "agent_versions.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f), {"day": datetime.date.today().isoformat(), "claude": ""})


class TempHome:
    def __enter__(self):
        import tempfile
        self.d = tempfile.mkdtemp(prefix="studio-lock-agent-")
        return self.d

    def __exit__(self, *a):
        import shutil
        shutil.rmtree(self.d, True)


class Rows(Base):
    def setUp(self):
        super().setUp()
        for k in MARKERS:
            self.env.pop(k, None)
        self.env["STUDIO_LOCK_NO_AGENT_VERSION"] = "1"

    def rows(self, kind):
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            return [r for r in (json.loads(x) for x in f) if r["kind"] == kind]

    def test_claim_release_and_busy_rows_carry_the_agent(self):
        env = {"STUDIO_LOCK_OWNER": "Crescent Lands", "CODEX_THREAD_ID": "019a", "CODEX_VERSION": "0.99.0"}
        code, out = self.cli("claim", "--job", "build", "--minutes", "5", "--pid", str(os.getpid()),
                             "--model", "gpt-5.1-codex", "--effort", "high", env=env)
        self.assertEqual(code, 0, out)
        self.cli("release", "--owner", "Crescent Lands")               # released by a person's terminal: the agent
        c, r = self.rows("claimed")[0], self.rows("released")[0]       # comes from the booking, not from here
        for row in (c, r):
            self.assertEqual((row["agent"], row["agent_version"], row["model"], row["effort"]),
                             ("codex", "0.99.0", "gpt-5.1-codex", "high"), row)
            self.assertEqual(row["agent_src"], {"agent": "env", "agent_version": "env", "model": "reported",
                                                "effort": "reported"})
        self.cli("claim", "--owner", "keeper", "--job", "small", "--minutes", "5", "--mem", "1", "--pid",
                 str(os.getpid()))                     # another job runs: alone, the floor never holds a job (S1)
        self.cli("claim", "--owner", "Hail Caesar", "--job", "big", "--minutes", "5", "--mem", "60", "--pid",
                 str(os.getpid()), env={"GEMINI_CLI": "1", "STUDIO_LOCK_MODEL": "gemini-2.5-pro"})
        b = self.rows("busy")[-1]
        self.assertEqual((b["agent"], b["model"]), ("gemini", "gemini-2.5-pro"))

    def test_a_ticket_and_its_run_carry_the_agent(self):
        code, out = self.cli("start", "--owner", "Crescent Lands", "--job", "t", "--minutes", "1", "--agent",
                             "antigravity", "--model", "gemini-3-pro", "--json", "--", sys.executable, "-c", "pass",
                             env={"ANTIGRAVITY_AGENT": "1"})
        self.assertEqual(code, 0, out)
        tid = json.loads(out.strip().splitlines()[-1])["ticket"]
        self.cli("ticket", "status", tid, "--wait", "40")
        t = self.rows("ticket")[0]
        self.assertEqual((t["agent"], t["model"], t["agent_src"]["agent"]), ("antigravity", "gemini-3-pro", "env"))
        for kind in ("claimed", "released"):
            rows = self.rows(kind)
            self.assertTrue(rows, kind)
            self.assertEqual((rows[0]["agent"], rows[0]["model"]), ("antigravity", "gemini-3-pro"), kind)

    def test_the_mcp_tool_takes_agent_model_and_effort(self):
        props = sl.MCP_TOOLS[0]["inputSchema"]["properties"]
        for k in ("agent", "model", "effort"):
            self.assertEqual(props[k]["type"], "string")
        with self.assertRaises(ValueError):
            sl.mcp_call("start_job", {"command": ["x"], "model": 5})

    def test_agent_help_asks_for_model_and_effort(self):
        code, out = self.cli("agent-help")
        self.assertIn("--model", out)
        self.assertIn("STUDIO_LOCK_EFFORT", out)


class Grouping(Base):
    ROWS = [
        {"kind": "claimed", "owner": "Crescent Lands", "agent": "codex", "model": "gpt-5", "effort": "high",
         "waited_minutes": 4, "wait_id": "w1"},
        {"kind": "released", "owner": "Crescent Lands", "agent": "codex", "model": "gpt-5", "effort": "high",
         "held_minutes": 10, "off_by_minutes": 2, "outcome": "ok"},
        {"kind": "released", "owner": "Crescent Lands", "agent": "codex", "model": "gpt-5", "effort": "high",
         "held_minutes": 20, "off_by_minutes": -4, "outcome": "failed"},
        {"kind": "claimed", "owner": "Hail Caesar", "agent": "antigravity", "model": "gemini-3-pro",
         "waited_minutes": 0, "wait_id": "w2"},
        {"kind": "released", "owner": "Hail Caesar", "agent": "antigravity", "model": "gemini-3-pro",
         "held_minutes": 30, "off_by_minutes": 1, "outcome": "ok"},
        {"kind": "busy", "owner": "Hail Caesar", "agent": "antigravity", "why": "the line: 1 job ahead",
         "wait_id": "w2"},
        {"kind": "released", "owner": "old row", "held_minutes": 5, "outcome": "ok"},
    ]

    def test_metrics_group_by_agent_model_and_effort(self):
        m = sl.metrics_compute(self.ROWS, "agent")
        self.assertEqual(sorted(m["groups"]), ["antigravity", "codex", "unknown"])
        self.assertEqual(m["combined"]["jobs"], 4)                       # nothing falls out of the whole
        row = sl._metric_row("codex", m["groups"]["codex"], "agent")
        self.assertEqual((row["jobs"], row["failed_runs"], row["failure_rate"]), (2, 1, 0.5))
        self.assertEqual((row["mean_estimate_error_minutes"], row["ran_over_estimate"]), (3.0, 1))
        self.assertEqual(row["minutes_waited"], 4)
        self.assertEqual(m["groups"]["antigravity"]["busy_by_cause"], {"queue": 1})
        self.assertEqual(sorted(sl.metrics_compute(self.ROWS, "model")["groups"]),
                         ["gemini-3-pro", "gpt-5", "unknown"])
        self.assertIn("codex / gpt-5 / high", sl.metrics_compute(self.ROWS, "agent_model")["groups"])
        self.assertIn("antigravity / gemini-3-pro / unknown", sl.metrics_compute(self.ROWS, "agent_model")["groups"])
        self.assertEqual(sorted(sl.metrics_compute(self.ROWS, "owner")["groups"]),   # the old grouping is unchanged
                         ["Crescent Lands", "Hail Caesar", "old row"])

    def test_the_cli_metrics_history_and_export_compare_agents(self):
        month = sl.now().strftime("%Y-%m")
        with open(os.path.join(self.home, "history.jsonl"), "w", encoding="utf-8") as f:
            for r in self.ROWS:
                f.write(json.dumps(dict(r, time=sl.iso(), job="j")) + "\n")
        code, out = self.cli("metrics", "--by", "agent", "--json")
        self.assertEqual(code, 0, out)
        names = {r["name"]: r for r in json.loads(out)["rows"]}
        self.assertEqual(names["codex"]["failure_rate"], 0.5)
        code, out = self.cli("history", "--days", "7")
        self.assertEqual(code, 0, out)
        self.assertIn("agent / model / effort", out)
        self.assertIn("codex / gpt-5 / high", out)
        code, out = self.cli("history", "--by", "model")
        self.assertIn("gemini-3-pro", out)
        dest = os.path.join(self.home, "x.json")
        code, out = self.cli("export", "--month", month, "--out", dest)
        self.assertEqual(code, 0, out)
        with open(dest, encoding="utf-8") as f:
            doc = json.load(f)
        self.assertEqual(sorted(r["name"] for r in doc["agents"]), ["antigravity", "codex", "unknown"])
        for k in ("models", "efforts", "agent_models", "projects", "owners"):
            self.assertIn(k, doc)
        job = next(j for j in doc["jobs"] if j["agent"] == "codex")
        self.assertEqual((job["model"], job["effort"]), ("gpt-5", "high"))



class Dashboard(Rows):
    HOSTILE = "<img src=x onerror=alert(1)>"

    def report(self):
        code, out = self.cli("report")
        self.assertEqual(code, 0, out)
        return json.loads(out)

    def test_running_waiting_and_tickets_show_which_ai(self):
        code, out = self.cli("claim", "--owner", "Crescent Lands", "--job", "build", "--minutes", "5", "--pid",
                             str(os.getpid()), "--model", self.HOSTILE, "--effort", "high",
                             env={"CODEX_THREAD_ID": "019a"})
        self.assertEqual(code, 0, out)
        code, out = self.cli("start", "--owner", "Hail Caesar", "--job", "huge", "--minutes", "5", "--mem", "60",
                             "--json", "--", sys.executable, "-c", "pass", env={"CURSOR_AGENT": "1"})
        self.assertEqual(code, 0, out)
        s = self.report()
        run = s["running"][0]
        self.assertEqual((run["agent"], run["model"], run["effort"]), ("codex", None, "high"))
        self.assertEqual(run["ai"], "Codex \u00b7 high")                 # only a plain model name is kept (Dec 22)
        self.assertEqual(s["schema"], 1)
        tk = [t for t in s["tickets"] if t["owner"] == "Hail Caesar"]      # saved before its runner starts
        self.assertEqual((tk[0]["agent"], tk[0]["ai"]), ("cursor", "Cursor"))
        wait, deadline = [], time.time() + 60                           # its runner puts it in line (slower on
        while not wait and time.time() < deadline:                      # Windows): wait for that, not a guess
            wait = [j for j in self.report()["waiting"] if j["owner"] == "Hail Caesar"]
            if not wait:
                time.sleep(1)
        self.assertTrue(wait, "the ticket never got in line")
        self.assertEqual((wait[0]["agent"], wait[0]["ai"]), ("cursor", "Cursor"))
        self.assertNotIn("\u2013", json.dumps(s, ensure_ascii=False))
        self.assertNotIn("\u2014", json.dumps(s, ensure_ascii=False))

    def test_old_bookings_say_ai_unknown_or_the_owner_spelling(self):
        self.assertEqual(sl.ai_fields(None, "web-app")["ai"], "AI unknown")
        self.assertEqual(sl.ai_fields(None, "claude@app")["ai"], "Claude Code")
        self.assertEqual(sl.ai_fields({"agent": "gemini", "model": "gemini-3-pro"})["ai"], "Gemini CLI \u00b7 gemini-3-pro")
        self.assertEqual(sl.ai_fields({"model": "o3"}, "web-app")["ai"], "AI unknown \u00b7 o3")
        self.assertEqual(sl.ai_fields({"agent": ("sk-" + "ant-api03-" + "abcdefghijklmnopqrstuvwxyz0123456789")})["ai"], "***")

    def test_the_why_view_names_the_ai(self):
        self.cli("claim", "--owner", "Crescent Lands", "--job", "build", "--minutes", "5", "--pid",
                 str(os.getpid()), env={"GEMINI_CLI": "1"})
        self.in_home()
        rows = [r for r in sl.dashboard_why() if r.get("owner") == "Crescent Lands"]
        self.assertTrue(rows)
        self.assertEqual(rows[0]["ai"], "Gemini CLI")

    def test_the_page_shows_the_ai_as_text_never_as_markup(self):
        page = sl.DASHBOARD_HTML
        self.assertIn('el("em", "ai", j.ai || "AI unknown")', page)     # el() sets textContent
        self.assertIn('const el = (tag, cls, text) => { const e = document.createElement(tag); if (cls) '
                      'e.className = cls; if (text != null) e.textContent = text; return e; };', page)
        self.assertEqual(page.count("innerHTML"), 1)                    # only the fixed drag-handle dots
        self.assertIn("grip.innerHTML = DOTS", page)
        self.assertNotIn("insertAdjacentHTML", page)
        self.assertNotIn("outerHTML", page)
        self.assertNotIn("document.write", page)
        import re
        script = page[page.index("const el = "):]
        for m in re.finditer(r"\.ai\b", script):                        # every .ai goes into a text argument
            line = script[script.rfind("\n", 0, m.start()) + 1:script.find("\n", m.end())]
            self.assertRegex(line, r"(el\(|whoAi|const whoAi|row\(|add\()", line)   # add(): a History detail, el() inside
        self.assertNotIn("\u2013", page)
        self.assertNotIn("\u2014", page)


class ReviewFixes(unittest.TestCase):
    """The independent review of 05edec0: each finding, failing first."""

    def tables(self, rows, me):
        t, ppid = table(rows, me)
        return (mock.patch.object(sl, "_PROC_DIRECT", False), mock.patch.object(sl, "proc_table", lambda: t),
                mock.patch.object(sl.os, "getppid", lambda: ppid))

    def under(self, rows, me, fn):
        a, b, c = self.tables(rows, me)
        with a, b, c, mock.patch.dict(os.environ, clean(), clear=True):
            sl._DETECTED.clear()
            try:
                return fn()
            finally:
                sl._DETECTED.clear()

    EDITOR = [(10, 9, "powershell.exe"), (9, 8, "Antigravity.exe"), (8, 1, "explorer.exe")]
    NESTED = [(10, 9, "/bin/bash"), (9, 8, "/usr/share/antigravity/antigravity"), (8, 1, "/usr/bin/aider")]

    def test_1_person_checks_fail_closed_in_an_editor_terminal(self):
        self.assertIsNone(self.under(self.EDITOR, 10, sl.parent_agent))          # labeling: nobody
        self.assertEqual(self.under(self.EDITOR, 10, sl.by_whom), "agent")       # the person's checks: refuse
        self.assertEqual(self.under(self.EDITOR, 10, sl.agent_here)[0], "antigravity")
        ok, why = self.under(self.EDITOR, 10, lambda: sl.person_confirms("x", check_terminal=False))
        self.assertFalse(ok)
        self.assertIn("Open a new terminal yourself", why)                       # says where to go instead

    def test_1_the_walk_goes_on_past_an_editor(self):
        self.assertEqual(self.under(self.NESTED, 10, sl.parent_agent), "aider")
        self.assertIn(self.under(self.NESTED, 10, sl.agent_here)[0], ("aider", "antigravity"))

    def test_1_a_plain_terminal_is_still_the_person(self):
        rows = [(10, 9, "-bash"), (9, 8, "/usr/libexec/gnome-terminal-server"), (8, 1, "/sbin/init")]
        self.assertEqual(self.under(rows, 10, sl.by_whom), "person")
        self.assertIsNone(self.under(rows, 10, sl.agent_here))

    def test_2_unknown_cross_tool_markers_fail_closed(self):
        for env in ({"AI_AGENT": "some-new-tool"}, {"AGENT": "1"}, {"AGENT": "whatever"}):
            self.assertTrue(sl.any_agent_env(env), env)

    def test_2_claude_codes_ai_agent_form(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            self.assertEqual(sl.env_agent({"AI_AGENT": "claude-code_2.1.300_agent"}), "claude")
        with mock.patch.dict(os.environ, clean(AI_AGENT="claude-code_2.1.300_agent",
                                                STUDIO_LOCK_NO_AGENT_VERSION="1"), clear=True):
            self.assertEqual(sl.agent_version("claude"), ("2.1.300", "env"))

    def test_3_detection_beats_the_owner_spelling(self):
        with mock.patch.dict(os.environ, clean(CODEX_THREAD_ID="019a", STUDIO_LOCK_NO_AGENT_VERSION="1"),
                             clear=True), mock.patch.object(sl, "parent_agent", lambda: None):
            i = sl.agent_info("claude@app", own=True)
            self.assertEqual((i["agent"], i["agent_src"]["agent"], i["agent_reported"]), ("codex", "env", "claude"))
            self.assertEqual(sl.agent_of("claude@app", own=True), "codex")
            self.assertEqual(sl.agent_of("claude@app"), "claude")               # another process's job: its spelling

    def test_3_only_the_name_at_form_names_an_agent(self):
        for owner in ("amp-site", "copilot-notes", "claude", "codex", "Crescent Lands", "opencode-docs"):
            self.assertIsNone(sl.agent_of(owner), owner)
        self.assertEqual(sl.agent_of("agy@app"), "antigravity")
        self.assertEqual(sl.agent_of("cursor-agent@app"), "cursor")
        self.assertEqual(sl.agent_of("claude-code@app"), "claude")
        self.assertEqual(sl.agent_of("gemini-cli@app"), "gemini")
        self.assertEqual(sl.agent_of("Codex@App"), "codex")

    def test_4_the_version_program_is_found_safely(self):
        import tempfile
        d = tempfile.mkdtemp(prefix="studio-lock-path-")
        self.addCleanup(__import__("shutil").rmtree, d, True)
        here = os.path.join(d, "project")
        os.makedirs(here)
        name = "claude.bat" if os.name == "nt" else "claude"
        planted = os.path.join(here, name)
        with open(planted, "w") as f:
            f.write("echo planted\n")
        os.chmod(planted, 0o755)
        old = os.getcwd()
        os.chdir(here)
        self.addCleanup(os.chdir, old)
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(["", ".", here])}):
            self.assertIsNone(sl.agent_exe("claude", parents=[]))                # never the current folder
        bindir = os.path.join(d, "bin")
        os.makedirs(bindir)
        for n in (("claude.cmd", "claude.exe", "claude.bat") if os.name == "nt" else ("claude",)):
            with open(os.path.join(bindir, n), "w") as f:
                f.write("x")
            os.chmod(os.path.join(bindir, n), 0o755)
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([here, bindir])}):
            got = sl.agent_exe("claude", parents=[])
            self.assertEqual(os.path.dirname(got), bindir)
            if os.name == "nt":
                self.assertTrue(got.lower().endswith("claude.exe"), got)

    def test_4_a_hanging_version_is_cut_off_and_tried_once(self):
        import tempfile
        home = tempfile.mkdtemp(prefix="studio-lock-agent-")
        self.addCleanup(__import__("shutil").rmtree, home, True)
        slow = os.path.join(home, "slow.py")
        with open(slow, "w") as f:           # a child that outlives its parent, holding the output open
            f.write("import subprocess, sys, time\n"
                    "subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                    "time.sleep(60)\n")
        argv = [sys.executable, slow]
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_HOME=home), clear=True), \
                mock.patch.object(sl, "agent_exe", lambda prog, parents=None: argv), \
                mock.patch.object(sl, "AGENT_VERSION_SECONDS", 2):
            t0 = time.time()
            self.assertEqual(sl.agent_version("claude"), (None, None))
            self.assertLess(time.time() - t0, 20)
            with open(os.path.join(home, "agent_versions.json"), encoding="utf-8") as f:
                self.assertEqual(json.load(f)["claude"], "")
            t0 = time.time()
            self.assertEqual(sl.agent_version("claude"), (None, None))          # tried today: not again
            self.assertLess(time.time() - t0, 1)

    def test_4_the_tried_marker_is_written_before_running(self):
        import tempfile
        home = tempfile.mkdtemp(prefix="studio-lock-agent-")
        self.addCleanup(__import__("shutil").rmtree, home, True)
        seen = []

        def run(argv, out):
            with open(os.path.join(home, "agent_versions.json"), encoding="utf-8") as f:
                seen.append(json.load(f))
            return "2.1.9"
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_HOME=home), clear=True), \
                mock.patch.object(sl, "agent_exe", lambda prog, parents=None: ["/x/claude"]), \
                mock.patch.object(sl, "_run_version", run):
            self.assertEqual(sl.agent_version("claude"), ("2.1.9", "self"))
        self.assertEqual(seen[0]["claude"], "")

    def test_5_grouping_and_row_fields_are_cleaned(self):
        long = "word " * 20
        rows = [{"kind": "released", "owner": "a", "agent": "x\u200by " + long, "model": "m\x07",
                 "held_minutes": 1, "outcome": "ok"}]
        groups = sl.metrics_compute(rows, "agent")["groups"]
        self.assertEqual(list(groups), [("xy " + long)[:40].strip()])
        self.assertEqual(list(sl.metrics_compute(rows, "model")["groups"]), ["m"])
        self.assertEqual(sl.agent_fields({"agent": "a\u202eb", "model": "word " * 9})["model"], ("word " * 8).strip())
        self.assertNotIn("model", sl.agent_fields({"agent": "x", "model": long}))    # no model is named like that
        self.assertEqual(sl.agent_fields({"agent": "a\u202eb"})["agent"], "ab")

    def test_6_a_hidden_character_cannot_split_a_key(self):
        key = "sk-ant-api03-abcdefghij\u200bklmnopqrstuvwxyz0123456789"
        self.assertNotIn("klmnop", sl.agent_value(key) or "")
        self.assertNotIn("abcdef", sl.agent_value(key) or "")

    def test_7_forwarded_values_keep_their_source(self):
        a = argparse.Namespace(report_agent="codex", report_model="gpt-5", report_effort=None,
                               report_version="0.99.0", report_src="agent:env,model:reported,agent_version:env")
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1", STUDIO_LOCK_FROM_WSL="1"),
                             clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None):
            i = sl.agent_info("Crescent Lands", own=True, a=a)
        self.assertEqual(i, {"agent": "codex", "agent_version": "0.99.0", "model": "gpt-5", "model_from": "flag",
                             "agent_src": {"agent": "env", "agent_version": "env", "model": "reported"}})
        self.assertEqual(sl.agent_src_text(i), "agent:env,agent_version:env,model:reported")
        bad = argparse.Namespace(report_agent="codex", report_model=None, report_effort=None, report_version=None,
                                 report_src="agent:root")
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1"), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None):
            self.assertEqual(sl.agent_info("x", own=True, a=bad)["agent_src"], {"agent": "reported"})


    def test_optional_goose_from_its_own_shell_tool(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            self.assertEqual(sl.env_agent({"GOOSE_TERMINAL": "1", "AGENT": "goose"}), "goose")
            self.assertEqual(sl.env_agent({"AGENT": "goose"}), "goose")
        self.assertEqual(sl.ai_fields({"agent": "goose"})["ai"], "Goose")



class FollowUps(Base):
    """Follow-ups after afb7d11: each failing first."""

    def test_f1_the_refusal_names_the_cause(self):
        with mock.patch.dict(os.environ, clean(AGENT="1"), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None), \
                mock.patch.object(sl, "parent_any_agent", lambda: None):
            name, why = sl.agent_here()
            self.assertIn("the variable AGENT is set here (AGENT=1)", why)
            ok, msg = sl.person_confirms("x", check_terminal=False)
            self.assertFalse(ok)
            self.assertIn("looks like an agent's shell: the variable AGENT is set here (AGENT=1)", msg)
            self.assertIn("Only the person at this computer changes priorities", msg)
            self.assertIn("Open a new terminal yourself", msg)
            self.assertIn("not from an agent or a window an agent opened", msg)
        with mock.patch.dict(os.environ, clean(), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None), \
                mock.patch.object(sl, "parent_any_agent", lambda: "antigravity"):
            name, why = sl.agent_here()
            self.assertEqual(name, "antigravity")
            self.assertIn("an agent program (antigravity) is among this command's parent processes", why)
            self.assertIn("an editor's built-in terminal counts as its agent's", why)
        with mock.patch.dict(os.environ, clean(), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None), \
                mock.patch.object(sl, "parent_any_agent", lambda: None):
            self.assertIsNone(sl.agent_here())

    def forwarded(self, env, parent=None):
        a = argparse.Namespace(report_agent="claude", report_model="opus", report_effort=None,
                               report_version="2.1.1", report_src="agent:env,model:reported,agent_version:env")
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1", **env), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: parent):
            return sl.agent_info("x", own=True, a=a)

    def test_f2_forwarded_sources_only_from_wsl_forwarding(self):
        i = self.forwarded({})
        self.assertEqual(i["agent_src"]["agent"], "reported")            # anyone can pass the flag: a report
        self.assertNotIn("agent_version", i)
        i = self.forwarded({"STUDIO_LOCK_FROM_WSL": "1"})
        self.assertEqual((i["agent"], i["agent_src"]["agent"], i["agent_version"]), ("claude", "env", "2.1.1"))
        i = self.forwarded({"STUDIO_LOCK_FROM_WSL": "1", "CODEX_THREAD_ID": "019a"})   # local detection wins
        self.assertEqual((i["agent"], i["agent_src"]["agent"], i["agent_reported"]), ("codex", "env", "claude"))

    def test_f3_windows_parent_paths_come_from_the_image_name(self):
        t = {10: [9, None, None, "claude.exe"], 9: [8, None, None, "x.exe"], 8: [1, None, None, "y.exe"]}
        images = {10: "C:\\Users\\k\\.local\\bin\\claude.exe", 9: "\\\\?\\GLOBALROOT\\claude.exe",
                  8: "\\\\server\\share\\claude.exe"}
        with mock.patch.object(sl, "_PROC_DIRECT", False), mock.patch.object(sl, "IS_WIN", True), \
                mock.patch.object(sl, "proc_table", lambda: t), mock.patch.object(sl.os, "getppid", lambda: 10), \
                mock.patch.object(sl, "full_command", lambda pid: "C:\\evil\\claude.exe --x"), \
                mock.patch.object(sl, "_win_image", lambda pid: images.get(pid)):
            self.assertEqual(sl._parent_programs(), ["C:\\Users\\k\\.local\\bin\\claude.exe"])

    @unittest.skipIf(os.name == "nt", "a symbolic link needs special rights on Windows")
    def test_f4_the_version_output_file_is_never_a_planted_link(self):
        self.in_home()
        victim = os.path.join(self.home, "victim.txt")
        with open(victim, "w") as f:
            f.write("keep me")
        os.symlink(victim, os.path.join(self.home, "agent_version.%d.out" % os.getpid()))
        prog = os.path.join(self.home, "fakeclaude")
        with open(prog, "w") as f:
            f.write("#!/bin/sh\necho 9.9.9\n")
        os.chmod(prog, 0o755)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_NO_AGENT_VERSION": ""}), \
                mock.patch.object(sl, "agent_exe", lambda p, parents=None: prog):
            os.environ.pop("STUDIO_LOCK_NO_AGENT_VERSION", None)
            self.assertEqual(sl.agent_version("claude"), ("9.9.9", "self"))
        with open(victim) as f:
            self.assertEqual(f.read(), "keep me")
        left = [n for n in os.listdir(self.home) if n.startswith("agent_version") and n.endswith(".out")]
        self.assertEqual(left, ["agent_version.%d.out" % os.getpid()])  # ours is gone; the planted link stays

    def test_f5_the_agent_is_read_before_the_tickets_lock(self):
        self.in_home()
        held, seen, real = [], [], sl.BoardLock

        class Spy:
            def __init__(self, *a, **k):
                self.lock = real(*a, **k)

            def __enter__(self):
                got = self.lock.__enter__()
                held.append(1)
                return got

            def __exit__(self, *e):
                held.pop()
                return self.lock.__exit__(*e)

        def info(*a, **k):
            seen.append(bool(held))
            return {"agent": "codex"}
        a = argparse.Namespace(owner="o", job="j", minutes=5, task_type="other", resources=[], cpu=None, mem=None,
                               gpu=False, priority=None, overnight=False, pausable=False, ready_by=None, origin=None)
        old = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old)
        with mock.patch.object(sl, "BoardLock", Spy), mock.patch.object(sl, "agent_info", info), \
                mock.patch.object(sl, "spawn_runner", lambda t, c: None), \
                mock.patch.object(sl, "say", lambda *x, **k: None):
            t = sl.start_ticket(sl.load_config(sl.config_path()), a, [sys.executable, "-c", "pass"], None)
        self.assertEqual(t["agent_info"], {"agent": "codex"})
        self.assertTrue(seen)
        self.assertEqual(seen, [False] * len(seen))

    def test_f6_an_unknown_name_before_the_at_is_no_agent(self):
        for owner in ("karim@base", "agent-1@app", "me@home", "web@site"):
            self.assertIsNone(sl.owner_agent(owner), owner)
            self.assertIsNone(sl.agent_of(owner), owner)
        self.assertEqual(sl.owner_agent("codex-2@app"), "codex")
        self.assertEqual(sl.owner_agent("claude@app"), "claude")



class FinalCheck(Base):
    """The final check of 88e9164: each finding failing first."""

    def why(self, **env):
        with mock.patch.dict(os.environ, clean(**env), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None), \
                mock.patch.object(sl, "parent_any_agent", lambda: None):
            return sl.agent_here()[1]

    def test_c1_a_variable_value_shows_only_when_harmless(self):
        import secrets
        for v in ("hunter2pass", "k" + secrets.token_urlsafe(6), "019a7c"):
            w = self.why(AGENT=v)
            self.assertNotIn(v, w)
            self.assertIn("the variable AGENT is set here (value hidden)", w)
        self.assertIn("(AGENT=1)", self.why(AGENT="1"))
        self.assertIn("(AGENT=true)", self.why(AGENT="true"))
        self.assertIn("(AGENT=goose)", self.why(AGENT="goose"))
        self.assertIn("(AI_AGENT=claude-code_2.1.3_agent)", self.why(AI_AGENT="claude-code_2.1.3_agent"))
        self.assertIn("CODEX_SANDBOX is set here (value hidden)", self.why(CODEX_SANDBOX="seatbelt"))
        self.assertIn("(OPENCLAW_SHELL=", self.why(OPENCLAW_SHELL="2"))

    def test_c2_the_wsl_side_sends_the_agent_as_one_set(self):
        head = ["run", "--owner", "o", "--job", "j", "--minutes", "5", "--agent", "claude", "--agent-src",
                "agent:env,model:env"]
        with mock.patch.dict(os.environ, clean(CODEX_THREAD_ID="019a", STUDIO_LOCK_NO_AGENT_VERSION="1",
                                                STUDIO_LOCK_HOME=self.home), clear=True), \
                mock.patch.object(sl, "parent_agent", lambda: None):
            got = sl._wsl_head(head, ["true"])
        self.assertEqual(sl.option(got, "--agent"), "codex")
        self.assertEqual(sl.option(got, "--agent-src"), "agent:env")
        self.assertEqual(sl.option(got, "--agent-reported"), "claude")
        self.assertEqual(got.count("--agent-src"), 1)
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1", STUDIO_LOCK_HOME=self.home),
                             clear=True), mock.patch.object(sl, "parent_agent", lambda: None):
            got = sl._wsl_head(["run", "--owner", "o", "--agent-src", "agent:env"], ["true"])
        self.assertIsNone(sl.option(got, "--agent-src"))                     # the caller's own is never sent
        a = argparse.Namespace(report_agent="codex", report_model=None, report_effort=None, report_version=None,
                               report_src="agent:env", report_reported="claude")
        with mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1", STUDIO_LOCK_FROM_WSL="1"),
                             clear=True), mock.patch.object(sl, "parent_agent", lambda: None):
            i = sl.agent_info("o", own=True, a=a)
        self.assertEqual((i["agent"], i["agent_src"]["agent"], i["agent_reported"]), ("codex", "env", "claude"))

    def stand_in(self):
        p = subprocess.Popen([sys.executable, "-c", sl.WSL_STAND_IN], stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p, int(p.stdout.readline())

    def test_c3_only_a_real_stand_in_makes_a_stand_in_booking(self):
        code, out = self.cli("claim", "--owner", "o", "--job", "j", "--minutes", "5", "--pid", str(os.getpid()),
                             "--agent", "codex", "--agent-src", "agent:env", env={"STUDIO_LOCK_FROM_WSL": "1"})
        self.assertEqual(code, 0, out)
        h = self.read_board()["holds"][0]
        self.assertFalse(h.get("stand_in"))                                  # an agent's own process: not WSL's
        self.assertNotEqual(h["agent_info"]["agent_src"]["agent"], "env")   # the forwarded source isn't taken
        self.cli("release", "--owner", "o")
        p, pid = self.stand_in()
        code, out = self.cli("claim", "--owner", "w", "--job", "j", "--minutes", "5", "--pid", str(pid),
                             env={"STUDIO_LOCK_FROM_WSL": "1"})
        self.assertEqual(code, 0, out)
        self.assertIs(self.read_board()["holds"][0].get("stand_in"), True)

    def child(self, *argv):
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"] + list(argv))
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def test_c3_break_the_glass_ends_stand_in_bookings_but_stops_no_process(self):
        stand, pid = self.stand_in()
        victim = self.child("notes: print(os.getpid(), flush=True) then sys.stdin.read()")   # merely contains it
        time.sleep(0.3)
        self.board(holds=[self.hold(4, id="w1", owner="wsl-agent", job="tests in wsl", via="run", stand_in=True,
                                    pid=pid),
                          self.hold(4, id="w2", owner="planted", job="fake", via="claim", stand_in=True,
                                    pid=victim.pid)])
        self.in_home()
        from io import StringIO
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                mock.patch("sys.stdout", new_callable=StringIO) as out:
            sl.break_glass()
        self.addCleanup(lambda: os.path.exists(sl.person_path("lockdown.json")) and
                        os.remove(sl.person_path("lockdown.json")))
        self.assertEqual(self.read_board()["holds"], [])                    # no booking outlives the glass
        time.sleep(1)
        self.assertIsNone(stand.poll())                                      # never a process: only bookings
        self.assertIsNone(victim.poll())
        self.assertIn("2 WSL jobs: their bookings ended; the jobs themselves keep running in WSL until you stop "
                      "them there", out.getvalue())
        self.assertIn("tests in wsl", out.getvalue())
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        rel = {r["hold"] for r in rows if r["kind"] == "released"}
        self.assertEqual(rel & {"w1", "w2"}, {"w1", "w2"})
        with open(sl.person_path("audit.jsonl"), encoding="utf-8") as f:
            audits = [json.loads(x) for x in f]
        wsl = [a for a in audits if a["action"] == "break-glass-wsl"]
        self.assertEqual(sorted((a["owner"], a["job"], a["pid"]) for a in wsl),
                         sorted([("planted", "fake", victim.pid), ("wsl-agent", "tests in wsl", pid)]))

    def test_c4_the_refusal_says_only_the_person_once(self):
        self.assertEqual(self.cli("mode", "paused")[0], 0)                   # tightening needs no check
        code, out = self.cli("mode", "normal", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 1, out)
        self.assertEqual(out.count("Only the person at this computer"), 1, out)

    def test_c5_old_version_output_files_are_swept(self):
        self.in_home()
        old, new = (os.path.join(self.home, "agent_version.%s.out" % x) for x in ("old1", "new1"))
        for f in (old, new):
            open(f, "w").close()
        when = time.time() - 2 * 86400
        os.utime(old, (when, when))
        os.environ.pop("STUDIO_LOCK_NO_AGENT_VERSION", None)
        with mock.patch.object(sl, "agent_exe", lambda prog, parents=None: "/x/claude"), \
                mock.patch.object(sl, "_run_version", lambda argv, f: "1.2.3"):
            self.assertEqual(sl.agent_version("claude"), ("1.2.3", "self"))
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new))



class StandInStrict(Base):
    """The final check of 35af0e1: each finding failing first."""
    why, stand_in, child = FinalCheck.why, FinalCheck.stand_in, FinalCheck.child

    def test_s1_a_stand_in_is_its_exact_command(self):
        victim = self.child("notes: print(os.getpid(), flush=True) then sys.stdin.read()")
        time.sleep(0.3)
        self.assertFalse(sl.is_stand_in(victim.pid))
        both = subprocess.Popen([sys.executable, "-c", sl.WSL_STAND_IN, "extra"], stdin=subprocess.PIPE,
                                stdout=subprocess.PIPE)
        self.addCleanup(lambda: (both.kill(), both.wait()))
        self.assertFalse(sl.is_stand_in(int(both.stdout.readline())))   # one word more: not it
        p, pid = self.stand_in()
        self.assertTrue(sl.is_stand_in(pid))
        aw = subprocess.Popen([sys.executable, "-c", sl.WSL_STAND_IN_AWAKE], stdin=subprocess.PIPE,
                              stdout=subprocess.PIPE)
        self.addCleanup(lambda: (aw.kill(), aw.wait()))
        self.assertTrue(sl.is_stand_in(int(aw.stdout.readline())))

    def test_s1_a_trusted_stand_in_keeps_its_start_and_command(self):
        p, pid = self.stand_in()
        code, out = self.cli("claim", "--owner", "w", "--job", "j", "--minutes", "5", "--pid", str(pid),
                             env={"STUDIO_LOCK_FROM_WSL": "1", "STUDIO_LOCK_VIA": "run"})
        self.assertEqual(code, 0, out)
        h = self.read_board()["holds"][0]
        self.assertIs(h["stand_in"], True)
        self.assertTrue(h.get("stand_in_sig"))
        self.in_home()
        self.assertTrue(sl.release_ok(h))                                   # the WSL side releases it
        self.assertFalse(sl.release_ok(dict(h, stand_in_sig="0" * 12)))     # another command now: not trusted

    def test_s2_s3_only_plain_harmless_values_show(self):
        tag = "".join(chr(0xE0000 + ord(c)) for c in "hunter2secret")
        for v in ("claude-sk-ant-api03-abcdef", "claude sk-ant-abc", "x_1.0hunter2secretpass_agent",
                  "123456789012", "claude" + tag, "claude\x1b]0;pwn\x07", "claude-code_x.y_agent"):
            w = self.why(AI_AGENT=v)
            self.assertIn("(value hidden)", w, v)
            self.assertNotIn("hunter2", w)
        for v in ("Claude Code", "claude-code_2.1.3_agent", "goose", "1", "42"):
            self.assertIn("(AI_AGENT=%s)" % v, self.why(AI_AGENT=v))

    def test_s4_no_abbreviated_flags(self):
        code, out = self.cli("status", "--js")
        self.assertEqual(code, 2, out)
        with mock.patch.object(sl, "parent_agent", lambda: None), \
                mock.patch.object(sl, "parent_any_agent", lambda: None), \
                mock.patch.dict(os.environ, clean(STUDIO_LOCK_NO_AGENT_VERSION="1", STUDIO_LOCK_HOME=self.home),
                                clear=True):
            got = sl._wsl_head(["run", "--owner", "o", "--job", "j", "--minutes", "5", "--agent-sr",
                                "agent_version:env", "--agent-v", "9.9", "--agent-re=x"], ["true"])
            self.assertFalse([x for x in got if x.startswith(("--agent-s", "--agent-v", "--agent-r"))], got)
            with mock.patch.object(sl, "zero_flags", mock.Mock(side_effect=RuntimeError("boom"))):
                got = sl._wsl_head_safe(["run", "--owner", "o", "--agent-src", "agent:env", "--agent-version",
                                         "1", "--agent", "codex"], ["true"])
            self.assertEqual([x for x in got if x.startswith("--agent")], [])

    def test_s6_an_unproven_stand_in_is_logged_and_its_hold_id_releases_it(self):
        victim = self.child()
        code, out = self.cli("claim", "--owner", "w", "--job", "j", "--minutes", "5", "--pid", str(victim.pid),
                             env={"STUDIO_LOCK_FROM_WSL": "1", "STUDIO_LOCK_VIA": "run"})
        self.assertEqual(code, 0, out)
        h = self.read_board()["holds"][0]
        self.assertFalse(h.get("stand_in"))
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            self.assertIn("wsl_stand_in_unproven", [json.loads(x)["kind"] for x in f])
        code, out = self.cli("release", "--owner", "w")
        self.assertEqual(len(self.read_board()["holds"]), 1, out)          # not without its hold id
        code, out = self.cli("release", "--owner", "w", "--hold", h["id"])
        self.assertEqual(self.read_board()["holds"], [], out)               # the hold id is the proof


if __name__ == "__main__":
    unittest.main()
