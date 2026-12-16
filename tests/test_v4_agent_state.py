"""Studio Lock 4: agent state. `setup` adds hooks that record whether each AI agent session on this computer is working,
waiting for you, done or ended; `report`, `agents` and the dashboard show it. State only: nothing anyone wrote is ever
kept. Run: python -m unittest discover tests. Every test runs with HOME and STUDIO_LOCK_HOME in a throwaway folder."""
import json
import os
import re
import shutil
import subprocess
import sys
import threading
import time
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, sl  # noqa: E402
from test_v4_m5_setup import SetupBase, tree  # noqa: E402

CANARIES = {
    "prompt": "PROMPT-CANARY-please-refactor-the-billing-module",
    "session_id": "SESSION-CANARY-0b6f1c",
    "transcript_path": "/private/TRANSCRIPT-CANARY/abc.jsonl",
    "cwd": "/home/someone/PARENT-CANARY/My-App",
    "tool_input": {"command": "export API_KEY=sk-CANARYKEY0123456789abcdef && npm test"},
    "tool_response": "TOOL-OUTPUT-CANARY",
    "last_assistant_message": "ASSISTANT-CANARY I changed the password to hunter2",
    "message": "NOTIFY-CANARY Claude needs your permission",
    "user_email": "EMAIL-CANARY@example.com",
    "model": "MODEL-CANARY",
    "workspace_roots": ["/home/someone/PARENT-CANARY/My-App"],
    "attachments": [{"type": "file", "file_path": "/ATTACHMENT-CANARY/x"}],
}
SECRET_WORDS = ["PROMPT-CANARY", "SESSION-CANARY", "TRANSCRIPT-CANARY", "PARENT-CANARY", "CANARYKEY",
                "TOOL-OUTPUT-CANARY", "ASSISTANT-CANARY", "hunter2", "NOTIFY-CANARY", "EMAIL-CANARY", "MODEL-CANARY",
                "ATTACHMENT-CANARY", "billing"]


def entries(settings, event):
    """[(matcher, command, timeout)] for one event of a hooks file, Claude/Codex or Cursor shape."""
    out = []
    for item in settings.get("hooks", {}).get(event, []):
        if "hooks" in item:
            out += [(item.get("matcher"), h["command"], h.get("timeout")) for h in item["hooks"]]
        else:
            out.append((item.get("matcher"), item["command"], item.get("timeout")))
    return out


class AgentStateBase(SetupBase):
    def setUp(self):
        super().setUp()
        for d in (".claude", ".codex", ".cursor"):
            os.makedirs(self.h(d), exist_ok=True)

    def install(self, *tools, agent_state=True):
        code, out = self.run_setup(tools=list(tools) or ["claude", "codex", "cursor"], yes=True,
                                   agent_state=agent_state)
        self.assertEqual(code, 0, out)
        return out

    def settings(self, tool):
        p = {"claude": self.h(".claude", "settings.json"), "codex": self.h(".codex", "hooks.json"),
             "cursor": self.h(".cursor", "hooks.json")}[tool]
        with open(p, encoding="utf-8") as f:
            return json.load(f)

    def state_command(self, tool, event):
        got = [c for m, c, t in entries(self.settings(tool), event) if "agent-state:" in c]
        self.assertEqual(len(got), 1, (tool, event))
        return got[0]

    def run_hook(self, command, data, env=None):
        e = dict(os.environ, **(env or {}))
        t = time.time()
        p = subprocess.run(command, shell=True, input=data if isinstance(data, str) else json.dumps(data),
                           capture_output=True, text=True, env=e, timeout=60)
        return p.returncode, p.stdout, time.time() - t

    def agents(self):
        return sl.agents_now()


class EventsMapToStates(AgentStateBase):
    def test_every_event_of_every_tool_maps_to_its_state(self):
        out = self.install()
        self.assertIn(sl.AGENT_STATE_LINE, out)
        for tool, fmt in (("claude", "claude-hooks"), ("codex", "codex-hooks"), ("cursor", "cursor-hooks")):
            for event, matcher, state, timeout in sl.AGENT_STATE_HOOKS[fmt]:
                cmd = self.state_command(tool, event)
                sid = "%s-%s" % (tool, event)
                payload = {"session_id": sid, "cwd": "/x/Proj", "hook_event_name": event}
                if tool == "cursor":
                    payload = {"conversation_id": sid, "workspace_roots": ["/x/Proj"], "hook_event_name": event}
                code, stdout, _ = self.run_hook(cmd, payload, env={"CURSOR_VERSION": ""})
                self.assertEqual((code, stdout), (0, ""), (tool, event))         # never a word on standard output
                mine = [a for a in self.agents() if a["owner"] == "%s@proj" % tool]
                self.assertTrue(any(a["state"] == state for a in mine), (tool, event, mine))
                want = {"claude": "claude-code"}.get(tool, tool)
                self.assertTrue(all(a["agent"] == want for a in mine))
                shutil.rmtree(sl.agents_dir())

    def test_the_hook_entries_are_the_documented_ones(self):
        self.install()
        claude = self.settings("claude")
        self.assertEqual([m for m, c, t in entries(claude, "PreToolUse")], ["Bash", "*"])   # the old one stays first
        self.assertIn("claude-pre-tool-use", entries(claude, "PreToolUse")[0][1])
        self.assertEqual(entries(claude, "Notification")[0][0],
                         "permission_prompt|idle_prompt|elicitation_dialog|elicitation_url_dialog")
        for name in ("claude", "codex", "cursor"):
            for event, items in self.settings(name)["hooks"].items():
                for m, c, t in entries(self.settings(name), event):
                    self.assertLessEqual(t, 5)
                    if "agent-state:" in c:
                        self.assertLessEqual(t, 2)
                        self.assertNotIn("permissionDecision", c)
        self.assertNotIn("Notification", self.settings("codex")["hooks"])     # Codex can't report waiting
        self.assertNotIn("PermissionRequest", self.settings("codex")["hooks"])
        self.assertNotIn("preToolUse", self.settings("cursor")["hooks"])       # a permission hook: never used

    def test_state_changes_and_since(self):
        d = {"session_id": "s", "cwd": "/a/Web"}
        sl.agent_state_record("claude", "working", d, t=1000)
        sl.agent_state_record("claude", "working", d, t=1060)          # another tool call: the state began at 1000
        a = sl.agents_now(t=1100)
        self.assertEqual(a, [{"agent": "claude-code", "owner": "claude@web", "state": "working", "since": 1000}])
        sl.agent_state_record("claude", "waiting", d, t=1200)
        sl.agent_state_record("claude", "done", d, t=1300)
        self.assertEqual([(x["state"], x["since"]) for x in sl.agents_now(t=1300)], [("done", 1300)])
        sl.agent_state_record("codex", "working", d, t=1310)            # another tool, same id: its own session
        self.assertEqual(len(sl.agents_now(t=1320)), 2)
        for bad in ({}, {"session_id": ""}, {"session_id": 5}, {"session_id": "x" * 600}, []):
            self.assertIsNone(sl.agent_state_record("claude", "working", bad))
        self.assertIsNone(sl.agent_state_record("claude", "thinking", d))
        self.assertIsNone(sl.agent_state_record("someone", "working", d))

    def test_report_agents_command_and_status(self):
        sl.agent_state_record("claude", "waiting", {"session_id": "s", "cwd": "/a/Web"})
        env = dict(os.environ, STUDIO_LOCK_TESTING="1")
        rep = json.loads(subprocess.run([sys.executable, SCRIPT, "report"], capture_output=True, text=True, env=env,
                                        timeout=120).stdout)
        self.assertEqual(rep["schema"], 1)
        self.assertEqual(len(rep["agents"]), 1)
        self.assertEqual(set(rep["agents"][0]), {"agent", "owner", "state", "since"})
        self.assertEqual(rep["agents"][0]["state"], "waiting")
        p = subprocess.run([sys.executable, SCRIPT, "agents", "--json"], capture_output=True, text=True, env=env,
                           timeout=120)
        self.assertEqual(json.loads(p.stdout)["agents"], rep["agents"])
        p = subprocess.run([sys.executable, SCRIPT, "agents"], capture_output=True, text=True, env=env, timeout=120)
        self.assertIn("claude@web", p.stdout)
        self.assertIn("waiting for you", p.stdout)
        self.assertIn('id="agents"', sl.DASHBOARD_HTML)


class Privacy(AgentStateBase):
    def test_nothing_but_state_reaches_disk(self):
        self.install()
        for tool, fmt in (("claude", "claude-hooks"), ("codex", "codex-hooks"), ("cursor", "cursor-hooks")):
            for event, matcher, state, timeout in sl.AGENT_STATE_HOOKS[fmt]:
                data = dict(CANARIES, hook_event_name=event, conversation_id=CANARIES["session_id"])
                code, stdout, _ = self.run_hook(self.state_command(tool, event), data, env={"CURSOR_VERSION": ""})
                self.assertEqual((code, stdout), (0, ""))
        files = tree(self.sl_home)
        self.assertTrue(any(k.startswith("agents") for k in files))
        for rel, data in files.items():
            text = data.decode("utf-8", "replace")
            for word in SECRET_WORDS:
                self.assertNotIn(word, text, rel)
            self.assertNotIn(CANARIES["session_id"].lower(), text.lower(), rel)
        recs = [json.loads(v) for k, v in files.items() if k.startswith("agents") and k.endswith(".json")]
        for r in recs:
            self.assertLessEqual(set(r), {"agent", "owner", "state", "since", "seen", "pid", "pid_start"})
            self.assertEqual(r["owner"].split("@")[1], "my-app")
        if os.name != "nt":
            self.assertEqual(os.stat(sl.agents_dir()).st_mode & 0o077, 0)
            for n in os.listdir(sl.agents_dir()):
                self.assertEqual(os.stat(os.path.join(sl.agents_dir(), n)).st_mode & 0o077, 0)

    def test_inside_cursor_the_claude_hooks_write_nothing(self):
        self.install("claude")
        cmd = self.state_command("claude", "UserPromptSubmit")
        code, stdout, _ = self.run_hook(cmd, dict(CANARIES, cursor_version="2.1"))
        self.assertEqual((code, stdout), (1, ""))      # Cursor's documented "hook failed, action proceeds"
        self.assertEqual(self.agents(), [])


class StaleSessions(AgentStateBase):
    def test_stale_and_ended_sessions_drop_out_and_their_files_go(self):
        now = 10 ** 6
        sl.agent_state_record("claude", "working", {"session_id": "old", "cwd": "/a"}, t=now - 6 * 3600 - 1)
        sl.agent_state_record("claude", "done", {"session_id": "recent", "cwd": "/b"}, t=now - 6 * 3600 + 60)
        sl.agent_state_record("codex", "ended", {"session_id": "gone", "cwd": "/c"}, t=now - 16 * 60)
        sl.agent_state_record("codex", "ended", {"session_id": "just", "cwd": "/d"}, t=now - 60)
        got = sorted(a["owner"] for a in sl.agents_now(t=now))
        self.assertEqual(got, ["claude@b", "codex@d"])
        self.assertEqual(len(os.listdir(sl.agents_dir())), 2)

    def test_garbage_files_are_ignored_or_removed(self):
        os.makedirs(sl.agents_dir())
        for name, text in (("a" * 24 + ".json", "{not json"), ("b" * 24 + ".json", '{"state": "working"}'),
                           ("notes.txt", "keep")):
            with open(os.path.join(sl.agents_dir(), name), "w") as f:
                f.write(text)
        self.assertEqual(sl.agents_now(), [])
        self.assertIn("notes.txt", os.listdir(sl.agents_dir()))   # not Studio Lock's name: never touched

    @unittest.skipUnless(sys.platform.startswith("linux"), "the agent's process is checked on Linux only")
    def test_a_session_whose_agent_process_is_gone_drops_out(self):
        child = subprocess.Popen([sys.executable, "-c", "import sys; sys.stdin.read()"], stdin=subprocess.PIPE)
        with open("/proc/%d/stat" % child.pid) as f:
            start = int(f.read().rsplit(")", 1)[1].split()[19])
        sl.agent_state_record("claude", "working", {"session_id": "s", "cwd": "/a"})
        p = os.path.join(sl.agents_dir(), os.listdir(sl.agents_dir())[0])
        with open(p) as f:
            rec = json.load(f)
        rec.update(pid=child.pid, pid_start=start)
        sl.write_json(p, rec)
        self.assertEqual(len(sl.agents_now()), 1)
        child.stdin.close()
        child.wait()
        self.assertEqual(sl.agents_now(), [])


class FailOpen(AgentStateBase):
    def fake_script(self, body):
        d = os.path.join(self.root, "fake")
        os.makedirs(d, exist_ok=True)
        p = os.path.join(d, "studio_lock.py")
        with open(p, "w") as f:
            f.write(body)
        return sl.setup_hook_command("agent-state:claude:working", 2).replace(
            sl.SCRIPT_FILE.replace("\\", "/"), p.replace("\\", "/"))

    def test_missing_raising_or_slow_studio_lock_still_exits_0_quickly(self):
        missing = sl.setup_hook_command("agent-state:claude:working", 2).replace("studio_lock.py", "gone_away.py")
        raising = self.fake_script("raise RuntimeError('broken')\n")
        exits_2 = self.fake_script("import sys\nsys.exit(2)\n")
        slow = self.fake_script("import time\ntime.sleep(30)\n")
        for name, cmd in (("missing", missing), ("raising", raising), ("exit 2", exits_2), ("slow", slow)):
            code, stdout, took = self.run_hook(cmd, CANARIES)
            self.assertEqual((code, stdout), (0, ""), name)
            self.assertLess(took, 10 if name == "slow" else 20, name)   # the wrapper gives up just inside the timeout
        code, stdout, took = self.run_hook(sl.setup_hook_command("agent-state:claude:working", 2), "not json")
        self.assertEqual((code, stdout), (0, ""))

    def test_the_work_itself_is_quick(self):
        d = {"session_id": "s", "cwd": "/a"}
        t = time.perf_counter()
        for _ in range(20):
            sl.agent_state_record("claude", "working", d)
        self.assertLess((time.perf_counter() - t) / 20, 0.05)      # well under 50 ms each (about 0.2 ms here)

    def test_twenty_sessions_at_once_never_corrupt_the_state(self):
        # the same command setup writes, with a longer wait: this is about never corrupting, not about speed (20
        # Pythons starting at once on a small CI machine can take longer than the real 2 s timeout)
        cmd = sl.setup_hook_command("agent-state:claude:working", 30)
        procs = []
        for i in range(20):
            data = json.dumps({"session_id": "s%d" % i, "cwd": "/p/app%d" % i, "hook_event_name": "PreToolUse"})
            procs.append((subprocess.Popen(cmd, shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                                           stderr=subprocess.PIPE, text=True), data))
        errors = []

        def reader():
            for _ in range(200):
                try:
                    for a in sl.agents_now(tidy_files=False):
                        assert a["state"] == "working"
                except Exception as e:                   # noqa: BLE001
                    errors.append(e)
        r = threading.Thread(target=reader)
        r.start()
        for p, data in procs:
            p.communicate(data, timeout=60)
            self.assertEqual(p.returncode, 0)
        r.join()
        self.assertEqual(errors, [])
        got = self.agents()
        self.assertEqual(sorted(a["owner"] for a in got), sorted("claude@app%d" % i for i in range(20)))
        for n in os.listdir(sl.agents_dir()):
            self.assertTrue(sl.AGENT_FILE_RE.match(n), n)         # no temporary file left behind
        # and in one process, many threads writing the same and different sessions
        threads = [threading.Thread(target=sl.agent_state_record, args=("codex", st, {"session_id": "s%d" % (i % 5),
                                                                                       "cwd": "/q"}))
                   for i, st in enumerate(["working", "done"] * 20)]
        for t in threads:
            t.start()
        for t in threads:
            t.join()
        self.assertEqual(len([a for a in self.agents() if a["agent"] == "codex"]), 5)


class OptInAndUndo(AgentStateBase):
    def test_no_agent_state_installs_nothing_for_it(self):
        out = self.install(agent_state=False)
        self.assertIn("--no-agent-state", out)
        for tool in ("claude", "codex", "cursor"):
            text = json.dumps(self.settings(tool))
            self.assertNotIn("agent-state:", text)
        self.assertIn("claude-pre-tool-use", json.dumps(self.settings("claude")))   # the rest of setup is there
        for ev in ("UserPromptSubmit", "Notification", "Stop", "StopFailure", "Interrupt"):
            self.assertNotIn(ev, self.settings("claude")["hooks"])
        code, out = self.run_setup(tools=["claude"], dry_run=True)                # later, with agent state: added
        self.assertIn("agent-state:claude:waiting", out)

    def test_undo_removes_it_and_puts_files_back(self):
        mine = '{"hooks": {"Stop": [{"hooks": [{"type": "command", "command": "echo mine"}]}]}, "model": "x"}\n'
        self.write(self.h(".claude", "settings.json"), mine)
        before = tree(self.home)
        self.install()
        self.assertIn("agent-state:", self.read(self.h(".claude", "settings.json")))
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
        self.assertEqual(tree(self.home), before)                                   # byte for byte

    def test_undo_after_the_tool_changed_the_file_removes_only_ours(self):
        self.install("claude")
        p = self.h(".claude", "settings.json")
        data = json.loads(self.read(p))
        data["hooks"]["Stop"].append({"hooks": [{"type": "command", "command": "echo another program"}]})
        data["theme"] = "dark"
        self.write(p, json.dumps(data, indent=2))
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
        left = json.loads(self.read(p))
        self.assertNotIn("studio-lock:setup", json.dumps(left))
        self.assertEqual(left["hooks"], {"Stop": [{"hooks": [{"type": "command", "command": "echo another program"}]}]})
        self.assertEqual(left["theme"], "dark")

    def test_setup_again_adds_nothing_twice(self):
        self.install()
        first = {t: self.settings(t) for t in ("claude", "codex", "cursor")}
        code, out = self.run_setup(tools=["claude", "codex", "cursor"], yes=True)
        self.assertEqual(code, 0)
        self.assertEqual({t: self.settings(t) for t in ("claude", "codex", "cursor")}, first)

    def test_an_older_setup_gets_agent_state_added_beside_its_hooks(self):
        self.install(agent_state=False)
        self.install()
        claude = self.settings("claude")
        self.assertEqual(len(entries(claude, "PreToolUse")), 2)
        self.assertEqual(len(entries(claude, "SessionEnd")), 2)
        self.assertTrue(re.search("agent-state:claude:ended", json.dumps(claude)))


if __name__ == "__main__":
    unittest.main()
