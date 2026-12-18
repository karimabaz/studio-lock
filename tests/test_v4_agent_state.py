"""Studio Lock 4: agent state. `setup` adds hooks that record whether each AI agent session on this computer is working,
waiting for you, done or ended; `report`, `agents` and the dashboard show it. State only: nothing anyone wrote is ever
kept. Run: python -m unittest discover tests. Every test runs with HOME and STUDIO_LOCK_HOME in a throwaway folder."""
import io
import json
import os
import re
import shutil
import subprocess
import sys
import stat
import threading
import time
import unicodedata
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, sl  # noqa: E402
from test_v4_m5_setup import SetupBase, tree, tree_home  # noqa: E402
# tree_home for the home: undo leaves the empty folders setup made in a tool's folder (it names them; live-fixes L3)

REAL_AGENT_PROGRAMS = sl.agent_programs                 # SetupBase stands in for it; the version tests use it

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
    CLAUDE = (2, 1, 340)

    def setUp(self):
        super().setUp()
        for d in (".claude", ".codex", ".cursor"):
            os.makedirs(self.h(d), exist_ok=True)
        self.version = mock.patch.object(sl, "setup_claude_version", lambda: self.CLAUDE)
        self.version.start()
        self.addCleanup(self.version.stop)

    def install(self, *tools, agent_state=True):
        code, out = self.run_setup(tools=list(tools) or ["claude", "codex", "cursor"], yes=True,
                                   agent_state=agent_state)
        self.assertEqual(code, 0, out)
        return out

    def settings(self, tool):
        p = {"claude": self.h(".claude", "settings.json"), "codex": self.h(".codex", "hooks.json"),
             "cursor": self.h(".cursor", "hooks.json")}[tool]
        with open(p, encoding="utf-8-sig") as f:              # a byte order mark is kept by setup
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
            for event, matcher, state, timeout, need in sl.AGENT_STATE_HOOKS[fmt]:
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
                         "permission_prompt|elicitation_dialog|elicitation_url_dialog")   # idle is just "done"
        state_cmds = [c for e in claude["hooks"] for m, c, t in entries(claude, e) if "agent-state:" in c]
        for c in state_cmds:
            self.assertNotIn("studio_lock.py", c)                       # the light path: Studio Lock isn't loaded
            self.assertIn(" -S -c ", c)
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
        p = sl.agent_state_record("claude", "working", d, t=1030)       # under a minute later: not written again
        with open(p) as f:
            self.assertEqual(json.load(f)["seen"], 1000)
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
        env = dict(os.environ, STUDIO_LOCK_TESTING="1", STUDIO_LOCK_MEMORY_GB="64",     # readings pinned: these
                   STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0")                       # are about names, not room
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
        self.assertIn("needs you", p.stdout)
        self.assertIn('id="agents"', sl.DASHBOARD_HTML)
        self.assertIn("agents", sl.DASH_CARDS)
        if hasattr(sl, "phone_report"):                          # what a paired phone reads carries the same list
            with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "1"}):
                self.assertEqual(sl.phone_report(sl.load_config(sl.config_path()))["agents"], rep["agents"])


class Privacy(AgentStateBase):
    def test_nothing_but_state_reaches_disk(self):
        self.install()
        for tool, fmt in (("claude", "claude-hooks"), ("codex", "codex-hooks"), ("cursor", "cursor-hooks")):
            for event, matcher, state, timeout, need in sl.AGENT_STATE_HOOKS[fmt]:
                data = dict(CANARIES, hook_event_name=event, conversation_id=CANARIES["session_id"])
                code, stdout, _ = self.run_hook(self.state_command(tool, event), data, env={"CURSOR_VERSION": ""})
                self.assertEqual((code, stdout), (0, ""))
        files = tree(self.sl_home)
        self.assertTrue(any(k.startswith("agents") for k in files))
        for rel, data in files.items():
            if data is None:                                     # a folder
                continue
            text = data.decode("utf-8", "replace")
            for word in SECRET_WORDS:
                self.assertNotIn(word, text, rel)
            self.assertNotIn(CANARIES["session_id"].lower(), text.lower(), rel)
        recs = [json.loads(v) for k, v in files.items() if k.startswith("agents") and k.endswith(".json") and v is not None]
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
    def setUp(self):
        super().setUp()
        os.makedirs(self.sl_home, exist_ok=True)               # as setup leaves it

    def cmd(self, state="working", timeout=2):
        return sl.setup_agent_state_command("agent-state:claude:%s" % state, timeout)

    def test_it_never_needs_studio_lock_py_and_exits_0_on_anything(self):
        for data in ("", "not json", "[1,2]", '{"session_id": 5}', "\xff\xfe garbage"):
            code, stdout, _ = self.run_hook(self.cmd(), data)
            self.assertEqual((code, stdout), (0, ""), data)
        shutil.rmtree(self.sl_home, True)                       # Studio Lock removed: nothing is written, exit 0
        code, stdout, _ = self.run_hook(self.cmd(), {"session_id": "s", "cwd": "/a"})
        self.assertEqual((code, stdout), (0, ""))
        self.assertFalse(os.path.exists(self.sl_home))

    def test_a_tool_that_never_closes_input_still_gets_exit_0_by_the_deadline(self):
        t = time.time()
        p = subprocess.Popen(self.cmd(timeout=1), shell=True, stdin=subprocess.PIPE, stdout=subprocess.PIPE)
        p.stdin.write(b'{"session_id": "s"')
        p.stdin.flush()
        out = p.stdout.read()                                   # the input stays open: only the deadline ends it
        p.wait(timeout=30)
        p.stdin.close()
        p.stdout.close()
        self.assertEqual((p.returncode, out), (0, b""))
        self.assertLess(time.time() - t, 10)

    def test_a_large_payload_is_read_whole_and_still_recorded(self):
        big = dict(CANARIES, session_id="big", cwd="/x/Big", tool_input={"content": "x" * (3 << 20)})
        code, stdout, _ = self.run_hook(self.cmd(), big)        # the writer gets no broken pipe
        self.assertEqual((code, stdout), (0, ""))
        self.assertEqual([a["owner"] for a in self.agents()], ["claude@big"])
        huge = {"session_id": "huge", "cwd": "/x/Huge", "tool_input": {"content": "y" * (10 << 20)}}
        code, stdout, _ = self.run_hook(self.cmd(timeout=5), huge)   # past what is kept: the head still names it
        self.assertEqual((code, stdout), (0, ""))
        self.assertIn("claude@huge", [a["owner"] for a in self.agents()])

    def test_a_state_hook_is_quick(self):
        cmd = self.cmd()
        took = min(self.run_hook(cmd, {"session_id": "s%d" % i, "cwd": "/a"})[2] for i in range(5))
        self.assertLess(took, 2.0)                              # about 20 ms on Linux; generous for CI machines
        d = {"session_id": "s", "cwd": "/a"}
        t = time.perf_counter()
        for i in range(20):
            sl.agent_state_record("claude", "working" if i % 2 else "done", d)
        self.assertLess((time.perf_counter() - t) / 20, 0.05)  # the work itself: well under 50 ms

    @unittest.skipUnless(sys.platform.startswith("linux"), "the agent's process is read on Linux only")
    def test_a_process_that_isnt_an_agent_is_never_tracked(self):
        self.run_hook(self.cmd(), {"session_id": "s", "cwd": "/a"})    # its parent is this test's Python
        with open(os.path.join(sl.agents_dir(), os.listdir(sl.agents_dir())[0])) as f:
            self.assertNotIn("pid", json.load(f))

    def test_the_state_command_runs_in_every_shell_here(self):
        shells = []
        for x in ("sh", "bash", "dash"):
            found = shutil.which(x)
            if found and not (os.name == "nt" and "system32" in found.lower()):    # not WSL's launcher
                shells.append([found, "-c"])
        git_bash = os.path.join(os.environ.get("ProgramFiles", "C:\\Program Files"), "Git", "bin", "bash.exe")
        if os.name == "nt" and os.path.isfile(git_bash):
            shells.append([git_bash, "-c"])
        if " " not in sl._short_path(sys.executable):
            shells += [[x, "-NoProfile", "-NonInteractive", "-Command"] for x in ("powershell", "pwsh")
                       if shutil.which(x)]
        if os.name == "nt":
            shells.append(None)                                                # cmd
        for i, sh in enumerate(shells):
            cmd = self.cmd()
            p = subprocess.run(cmd if sh is None else sh + [cmd], shell=sh is None, capture_output=True, text=True,
                               input=json.dumps({"session_id": "shell%d" % i, "cwd": "/x/shell%d" % i}), timeout=120)
            self.assertEqual((p.returncode, p.stdout), (0, ""), (sh, p.stderr))
            self.assertIn("claude@shell%d" % i, [a["owner"] for a in self.agents()], (sh, p.stderr))

    def test_inside_cursor_a_claude_hook_exits_1_whatever_happens(self):
        cursor = {"CURSOR_VERSION": "2.1", "CLAUDECODE": ""}
        for data in ('{"session_id": "s"}', "not json", ""):
            code, stdout, _ = self.run_hook(self.cmd(), data, env=cursor)
            self.assertEqual((code, stdout), (1, ""), data)
        code, _, _ = self.run_hook(sl.setup_agent_state_command("agent-state:codex:working", 2), "{}", env=cursor)
        self.assertEqual(code, 0)
        self.assertEqual(self.agents(), [])
        broken = os.path.join(self.root, "broken")              # the generic loader, with a studio_lock.py that raises
        os.makedirs(broken)
        with open(os.path.join(broken, "studio_lock.py"), "w") as f:
            f.write("raise RuntimeError('broken')\n")
        cmd = sl.setup_hook_command("claude-pre-tool-use").replace(
            sl._slashes(sl.SCRIPT_FILE), sl._slashes(os.path.join(broken, "studio_lock.py")))
        self.assertEqual(self.run_hook(cmd, "{}", env=cursor)[0], 1)
        self.assertEqual(self.run_hook(cmd, "{}", env={"CURSOR_VERSION": "", "CLAUDECODE": "1"})[0], 0)

    def test_hook_main_no_longer_writes_state(self):                # only the light loader does (one reader)
        p = subprocess.run([sys.executable, SCRIPT, "hook", "agent-state:codex:done", "studio-lock:setup"],
                           input=json.dumps({"session_id": "s", "cwd": "/a/B"}), capture_output=True, text=True,
                           timeout=60)
        self.assertEqual((p.returncode, p.stdout), (0, ""))
        self.assertEqual(self.agents(), [])

    def test_twenty_sessions_at_once_never_corrupt_the_state(self):
        self.install("claude")
        cmd = self.state_command("claude", "PreToolUse")                # the real command, with its real deadline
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
        before = tree_home(self.home)
        self.install()
        self.assertIn("agent-state:", self.read(self.h(".claude", "settings.json")))
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
        self.assertEqual(tree_home(self.home), before)                                   # byte for byte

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

    def test_undo_keeps_the_persons_line_endings_and_bytes(self):
        for tool, p, text in (("claude", self.h(".claude", "settings.json"),
                               '{\r\n\t"model": "x",\r\n\t"hooks": {"Stop": [{"hooks": [{"type": "command", '
                               '"command": "echo mine"}]}], "Notification": [], "SessionEnd": []}\r\n}\r\n'),
                              ("codex", self.h(".codex", "hooks.json"), '{"hooks": {}}'),
                              ("cursor", self.h(".cursor", "hooks.json"), '\ufeff{\r\n  "version": 1\r\n}')):
            self.write(p, text)
        before = tree_home(self.home)
        self.install()
        for name in ("claude", "codex", "cursor"):
            for event, items in self.settings(name)["hooks"].items():
                for m, c, t in entries(self.settings(name), event):
                    self.assertFalse(any(ord(ch) < 32 or ord(ch) == 127 for ch in c), (name, event))
        self.assertIn("\r\n", self.read(self.h(".claude", "settings.json")))
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
        self.assertEqual(tree_home(self.home), before)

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

    def test_undo_after_two_setups_puts_everything_back(self):          # B2 of the agent state review
        before = tree_home(self.home)
        self.install(agent_state=False)
        self.install()
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)         # both setups come out, byte for byte
        self.assertEqual(tree_home(self.home), before)


class ClaudeVersions(AgentStateBase):
    def events_for(self, version):
        sl._CLAUDE_VERSION.clear()
        self.version.stop()
        with mock.patch.object(sl, "setup_claude_version", lambda: version):
            code, out = self.run_setup(tools=["claude"], yes=True)
            self.assertEqual(code, 0, out)
            names = set(self.settings("claude")["hooks"])
            rec = next(r for r in sl.setup_manifest()["files"].values() if r["format"] == "claude-hooks")
            self.assertEqual(self.run_setup(tools=["claude"], undo=True, yes=True)[0], 0)
        self.version.start()
        return names, rec["agent_state"], out

    def test_events_are_written_only_for_a_claude_code_that_knows_them(self):
        names, rec, out = self.events_for(None)                 # claude not on PATH: the old events only
        self.assertFalse(names & {"StopFailure", "Interrupt", "Notification"})
        self.assertTrue({"UserPromptSubmit", "PreToolUse", "Stop", "SessionEnd"} <= names)
        self.assertEqual(rec, {"claude_version": None, "left_out": ["Notification", "StopFailure", "Interrupt"]})
        self.assertIn("hooks were left out", out)
        names, rec, out = self.events_for((2, 0, 10))
        self.assertFalse(names & {"StopFailure", "Interrupt", "Notification"})
        names, rec, out = self.events_for((2, 1, 101))
        self.assertTrue({"Notification", "StopFailure"} <= names)
        self.assertNotIn("Interrupt", names)
        self.assertEqual(rec["claude_version"], "2.1.101")
        self.assertIn("Interrupt hook was left out", out)
        names, rec, out = self.events_for((2, 1, 335))
        self.assertTrue({"Notification", "StopFailure", "Interrupt"} <= names)
        self.assertEqual(rec["left_out"], [])

    def test_the_version_comes_from_claude_version(self):
        sl._CLAUDE_VERSION.clear()
        self.version.stop()
        exe_name = "claude.cmd" if os.name == "nt" else "claude"

        def folder(name, files):
            d = os.path.join(self.root, name)
            os.makedirs(d)
            for n in files:
                with open(os.path.join(d, n), "w") as f:
                    f.write("#!/bin/sh\necho 0.0.0\n")
                os.chmod(os.path.join(d, n), 0o755)
            return d
        npm = folder("npm", ["claude", "claude.cmd", "claude.ps1"])       # one npm install: one program
        older = folder("older", ["claude", "claude.cmd"])
        planted = folder("project", [exe_name])                          # the current folder: never used
        said = {}

        def version_of(prog):
            return said.get(os.path.basename(os.path.dirname(prog)))
        old = os.getcwd()
        os.chdir(planted)
        try:
            with mock.patch.object(sl, "_claude_version_of", version_of), \
                    mock.patch.object(sl, "agent_programs", REAL_AGENT_PROGRAMS):
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([".", "relative", planted, npm])}):
                    self.assertEqual([os.path.dirname(p) for p in sl.agent_programs("claude")], [npm])
                    said["npm"] = (2, 1, 341)
                    self.assertEqual(sl.setup_claude_version(), (2, 1, 341))
                sl._CLAUDE_VERSION.clear()
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([npm, older, npm])}):
                    self.assertEqual(len(sl.agent_programs("claude")), 2)       # a repeated folder counts once
                    said["older"] = (2, 1, 90)
                    self.assertEqual(sl.setup_claude_version(), (2, 1, 90))      # the lowest decides
                    sl._CLAUDE_VERSION.clear()
                    del said["older"]
                    self.assertIsNone(sl.setup_claude_version())                # one doesn't say: unknown
                    self.assertIn("didn't tell its version", sl._CLAUDE_VERSION["why"])
                sl._CLAUDE_VERSION.clear()
                many = [folder("m%d" % i, ["claude", "claude.cmd"]) for i in range(9)]
                with mock.patch.dict(os.environ, {"PATH": os.pathsep.join(many)}):
                    said.update(("m%d" % i, (2, 1, 341)) for i in range(9))
                    self.assertIsNone(sl.setup_claude_version())                # more than 8: unknown
                    self.assertIn("more than 8", sl._CLAUDE_VERSION["why"])
            sl._CLAUDE_VERSION.clear()
            with mock.patch.dict(os.environ, {"PATH": ""}):
                self.assertIsNone(sl.setup_claude_version())
                self.assertIn("isn't on PATH", sl._CLAUDE_VERSION["why"])
        finally:
            os.chdir(old)
            sl._CLAUDE_VERSION.clear()
            self.version.start()

    def test_a_version_that_hangs_is_ended_with_its_children(self):        # second final check, item 6
        script = os.path.join(self.root, "hang.py")
        marker = os.path.join(self.root, "child-alive")
        with open(script, "w") as f:
            f.write("import subprocess, sys, time\n"
                    "subprocess.Popen([sys.executable, '-c', 'import time,sys; time.sleep(4); "
                    "open(sys.argv[1], \"w\").close()', sys.argv[1]])\n"
                    "time.sleep(60)\n")
        t = time.time()
        with mock.patch.object(sl, "AGENT_VERSION_SECONDS", 1):
            with open(os.path.join(self.root, "v.txt"), "w+b") as out:          # the open file (agent id 88e9164)
                self.assertIsNone(sl._run_version([sys.executable, script, marker], out))
        self.assertLess(time.time() - t, 20)
        time.sleep(5)
        self.assertFalse(os.path.exists(marker))                        # the grandchild went with it
        with mock.patch.object(sl, "_run_version", lambda argv, out: "claude 2.1.341 (Claude Code)"):
            self.assertEqual(sl._claude_version_of("/x/claude"), (2, 1, 341))


class Housekeeping(AgentStateBase):
    def test_owner_aliases_only_change_what_is_shown(self):
        os.makedirs(self.sl_home, exist_ok=True)
        with open(os.path.join(self.sl_home, "config.json"), "w") as f:
            json.dump({"owner_aliases": {"secret-client": "client-a", "bad": 5}}, f)
        sl.agent_state_record("claude", "working", {"session_id": "s", "cwd": "/p/Secret-Client"})
        self.assertEqual([a["owner"] for a in self.agents()], ["claude@secret-client"])      # kept real
        self.assertEqual([a["owner"] for a in sl.alias_doc(self.agents())], ["claude@client-a"])   # shown
        d = os.path.join(self.root, "Secret-Client")
        os.makedirs(d)
        old = os.getcwd()
        os.chdir(d)
        try:
            with mock.patch.object(sl, "parent_agent", lambda: None):
                self.assertEqual(sl.infer_owner({"CODEX_THREAD_ID": "1"}), "codex@secret-client")   # real
        finally:
            os.chdir(old)
        self.assertEqual(sl.shown_owner("claude@secret-client"), "claude@client-a")
        self.assertEqual(sl.shown_owner("secret-client"), "client-a")
        self.assertEqual(sl.shown_owner("codex@other"), "codex@other")

    def test_an_alias_shows_on_every_surface_and_ownership_stays_real(self):   # second review, item 1
        os.makedirs(self.sl_home, exist_ok=True)
        with open(os.path.join(self.sl_home, "config.json"), "w") as f:
            json.dump({"owner_aliases": {"secret-client": "client-a"}}, f)
        env = dict(os.environ, STUDIO_LOCK_TESTING="1", STUDIO_LOCK_MEMORY_GB="64",     # readings pinned: these
                   STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0")                       # are about names, not room
        env.pop("STUDIO_LOCK_OWNER", None)

        def cli(*args):
            p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True, env=env,
                               timeout=120, stdin=subprocess.DEVNULL)
            return p.returncode, p.stdout + p.stderr
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(sleeper.kill)
        code, out = cli("claim", "--owner", "claude@secret-client", "--job", "demo", "--minutes", "5", "--pid",
                        str(sleeper.pid))
        self.assertEqual(code, 0, out)
        code, out = cli("report")
        self.assertIn("claude@client-a", out)
        self.assertNotIn("secret-client", out)
        code, out = cli("status")
        self.assertIn("claude@client-a", out)
        self.assertNotIn("secret-client", out)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "1"}):
            dash = json.dumps(sl.alias_doc(sl.snapshot(sl.load_config(sl.config_path()))))   # as /api/status sends
        self.assertIn("claude@client-a", dash)
        self.assertNotIn("secret-client", dash)
        code, out = cli("release", "--owner", "claude@secret-client")       # ownership: the real name
        self.assertEqual(code, 0, out)
        for args in (("history",), ("metrics", "--json"), ("export", "--month", time.strftime("%Y-%m"))):
            code, out = cli(*args)
            self.assertEqual(code, 0, (args, out))
            self.assertNotIn("secret-client", out, args)
        self.assertIn("claude@client-a", cli("history")[1])
        self.assertIn("claude@client-a", cli("metrics", "--json")[1])
        with open(os.path.join(self.sl_home, "exports", "studio-lock-%s.json" % time.strftime("%Y-%m"))) as f:
            text = f.read()
        self.assertIn("claude@client-a", text)
        self.assertNotIn("secret-client", text)
        self.assertNotIn("secret-client", json.dumps(sl.dashboard_why()))

    def test_reasons_projects_and_totals_show_the_alias(self):          # second final check, items 1 to 3
        os.makedirs(self.sl_home, exist_ok=True)
        with open(os.path.join(self.sl_home, "config.json"), "w") as f:
            json.dump({"owner_aliases": {"secret-client": "client-a", "other-client": "client-a"}}, f)
        env = dict(os.environ, STUDIO_LOCK_TESTING="1", STUDIO_LOCK_MEMORY_GB="64",     # readings pinned: these
                   STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0")                       # are about names, not room
        env.pop("STUDIO_LOCK_OWNER", None)
        work = os.path.join(self.root, "Secret-Client")
        os.makedirs(work)

        def cli(*args, stdin=None):
            p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True, env=env,
                               timeout=120, input=stdin, cwd=work)
            return p.returncode, p.stdout + p.stderr
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(sleeper.kill)
        code, out = cli("claim", "--owner", "claude@secret-client", "--job", "demo", "--minutes", "5", "--pid",
                        str(sleeper.pid), "phone")
        self.assertEqual(code, 0, out)
        code, out = cli("start", "--owner", "codex@other", "--job", "b2", "--minutes", "1", "phone", "--",
                        sys.executable, "-c", "print(1)")
        tid = re.search(r"\bt[0-9a-f]{8}\b", out).group(0)
        seen = {}
        for _ in range(50):                                       # the runner writes its reason in a moment
            seen["ticket status"] = cli("ticket", "status", tid)[1]
            if "client-a" in seen["ticket status"]:
                break
            time.sleep(0.2)
        seen["ticket list"] = cli("ticket", "list", "--json")[1]
        seen["ticket log"] = cli("ticket", "log", tid)[1]
        seen["status"] = cli("status")[1]
        seen["report"] = cli("report")[1]
        mcp = "\n".join(json.dumps(m) for m in (
            {"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {}},
            {"jsonrpc": "2.0", "id": 2, "method": "tools/call", "params": {"name": "job_status", "arguments": {
                "ticket": tid, "wait_seconds": 0}}},
            {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "status", "arguments": {}}})) + "\n"
        seen["mcp"] = cli("mcp", stdin=mcp)[1]
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "1"}):
            seen["dashboard"] = json.dumps(sl.alias_doc(sl.snapshot(sl.load_config(sl.config_path())))) + json.dumps(
                sl.dashboard_why())
        self.assertIn("client-a", seen["report"])
        self.assertIn("client-a", seen["mcp"])
        for where, text in seen.items():                         # paths (a job's folder) are left as they are
            text = re.sub(r"[\\\\/]+secret-client", "", text, flags=re.I)   # a path's last folder: left as it is
            self.assertNotIn("secret-client", text.lower(), where)
        cli("release", "--owner", "claude@secret-client")
        sleeper.kill()
        other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(other.kill)
        cli("claim", "--owner", "claude@other-client", "--job", "demo2", "--minutes", "5", "--pid", str(other.pid))
        cli("release", "--owner", "claude@other-client")
        for _ in range(100):                                      # let the ticket finish
            if cli("ticket", "status", tid)[0] != 75:
                break
            time.sleep(0.2)
        month = time.strftime("%Y-%m")
        self.assertEqual(cli("export", "--month", month)[0], 0)
        with open(os.path.join(self.sl_home, "exports", "studio-lock-%s.json" % month)) as f:
            doc = json.load(f)
        self.assertNotIn("secret-client", json.dumps(doc).lower())
        self.assertEqual([o["name"] for o in doc["owners"]].count("claude@client-a"), 1)   # added together
        self.assertIn("client-a", [j["project"] for j in doc["jobs"]])
        for by in ("owner", "project"):
            code, out = cli("metrics", "--json", "--by", by)
            self.assertNotIn("secret-client", out.lower(), by)
            names = [r["name"] for r in json.loads(out)["rows"]]
            self.assertEqual(len(names), len(set(names)), by)
        code, out = cli("history")
        self.assertNotIn("secret-client", out.lower())
        self.assertEqual(out.count("claude@client-a"), 1)

    def test_only_the_newest_files_are_read_and_old_ones_are_removed_unread(self):
        now = time.time()
        for i, age in enumerate((10, 20, 7 * 3600)):
            p = sl.agent_state_record("codex", "working", {"session_id": "s%d" % i, "cwd": "/a%d" % i}, t=now - age)
            os.utime(p, (now - age, now - age))
        got = sl.agents_now(t=now, limit=2)
        self.assertEqual(sorted(a["owner"] for a in got), ["codex@a0", "codex@a1"])
        self.assertEqual(len(os.listdir(sl.agents_dir())), 2)

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_an_open_agents_folder_is_made_private(self):
        os.makedirs(sl.agents_dir())
        os.chmod(sl.agents_dir(), 0o755)
        sl.agent_state_record("claude", "working", {"session_id": "s", "cwd": "/a"})
        self.assertEqual(os.stat(sl.agents_dir()).st_mode & 0o777, 0o700)

    def test_only_exact_commands_count_as_studio_locks(self):
        for cmd in (sl.setup_agent_state_command("agent-state:claude:working", 2),
                    sl.setup_hook_command("claude-pre-tool-use")):
            self.assertIsNotNone(sl.setup_hook_role(cmd))
            self.assertIsNone(sl.setup_hook_role(cmd + "\n"))                 # \Z: no trailing line break
            rest = cmd.split(" -I ", 1)[1]
            for exe in ("x;rm", "a&b", "a|b", "a`b`", "$(b)", '"a`b"', '"a$b"'):
                self.assertIsNone(sl.setup_hook_role(exe + " -I " + rest), exe)

    def test_the_hook_code_holds_no_character_a_shell_would_read(self):
        for c in '"$`!%':
            self.assertNotIn(c, sl.AGENT_STATE_HOOK_CODE)
        self.assertNotIn("\\\\", sl.AGENT_STATE_HOOK_CODE)


class Reconcile(AgentStateBase):
    def test_no_agent_state_takes_existing_state_hooks_out(self):         # review B1
        mine = ('{\r\n  "model": "x",\r\n  "hooks": {"Stop": [{"hooks": [{"type": "command", '
                '"command": "echo mine"}]}], "Interrupt": []}\r\n}\r\n')
        self.write(self.h(".claude", "settings.json"), mine)
        before = tree_home(self.home)
        self.install()
        self.assertIn("agent-state:", self.read(self.h(".claude", "settings.json")))
        out = self.install(agent_state=False)
        self.assertIn("took out Studio Lock's hooks it no longer sets up", out)
        for tool in ("claude", "codex", "cursor"):
            self.assertNotIn("agent-state:", json.dumps(self.settings(tool)), tool)
        s = self.settings("claude")
        self.assertIn("claude-pre-tool-use", json.dumps(s))                   # setup's other hooks stay
        self.assertEqual(s["hooks"]["Stop"], [{"hooks": [{"type": "command", "command": "echo mine"}]}])
        self.assertEqual(s["hooks"]["Interrupt"], [])                          # the person's own empty list stays
        self.assertNotIn("UserPromptSubmit", s["hooks"])                       # a list setup made goes
        self.assertIn("\r\n", self.read(self.h(".claude", "settings.json")))
        code, out = self.run_setup(tools=["claude", "codex", "cursor"], yes=True, agent_state=False)
        self.assertIn("Nothing to change", out)
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
        self.assertEqual(tree_home(self.home), before)

    def test_a_list_setup_took_out_again_is_the_persons_once_they_add_it(self):   # second review, item 5
        self.write(self.h(".claude", "settings.json"), '{"model": "x"}')
        self.install("claude")
        self.install("claude", agent_state=False)                       # setup made UserPromptSubmit, then took it
        self.assertNotIn("UserPromptSubmit", self.settings("claude")["hooks"])
        hint = next(r for r in sl.setup_manifest()["files"].values() if r["format"] == "claude-hooks")
        self.assertNotIn("hooks.UserPromptSubmit", hint["created_keys"])
        p = self.h(".claude", "settings.json")
        data = json.loads(self.read(p))
        data["hooks"]["UserPromptSubmit"] = []                          # the person's own, later
        self.write(p, json.dumps(data, indent=2))
        self.install("claude")
        self.install("claude", agent_state=False)
        self.assertEqual(self.settings("claude")["hooks"]["UserPromptSubmit"], [])
        self.install("claude")
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
        self.assertEqual(json.loads(self.read(p))["hooks"]["UserPromptSubmit"], [])

    def test_space_inside_an_empty_list_comes_back_byte_for_byte(self):  # second review, item 6
        for text in ('{\n  "model": "x",\n  "hooks": {\n    "Stop": [ ],\n    "SessionEnd": [\n    ],\n'
                     '    "UserPromptSubmit": [\n      ]\n  }\n}\n',
                     '{"hooks": {"Stop": [ ], "SessionEnd": [  ], "UserPromptSubmit": []}}',
                     '{\r\n\t"hooks": {\r\n\t\t"Stop": [\r\n\t\t],\r\n\t\t"Interrupt": []\r\n\t}\r\n}'):
            shutil.rmtree(self.sl_home, True)
            p = self.h(".claude", "settings.json")
            self.write(p, text)
            before = tree_home(self.home)
            self.install("claude")
            json.loads(self.read(p))                                    # still valid JSON
            self.install("claude", agent_state=False)
            off = json.loads(self.read(p))["hooks"]
            self.install("claude")
            self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)
            self.assertEqual(tree_home(self.home), before, repr(text))
            self.assertIn("Stop", off)
            self.assertEqual(off["Stop"], [])

    def test_a_group_with_keys_of_its_own_keeps_them(self):             # second review, item 7
        cmd = sl.setup_agent_state_command("agent-state:claude:done", 2)
        group = {"hooks": [{"type": "command", "command": cmd, "timeout": 2}], "description": "mine"}
        text = json.dumps({"hooks": {"Stop": [group]}}, indent=2)
        pruned, gone, dropped = sl.setup_json_prune(text, "claude-hooks", agent_state=False)
        self.assertEqual(json.loads(pruned)["hooks"]["Stop"], [{"hooks": [], "description": "mine"}])
        self.assertEqual(json.loads(sl.setup_json_remove(text))["hooks"]["Stop"],
                         [{"hooks": [], "description": "mine"}])

    def test_events_too_new_for_this_claude_code_come_out_again(self):    # review B3
        self.install("claude")
        self.assertTrue({"StopFailure", "Interrupt", "Notification"} <= set(self.settings("claude")["hooks"]))
        for version, gone, kept in (((2, 1, 90), {"StopFailure", "Interrupt"}, {"Notification"}),
                                    (None, {"StopFailure", "Interrupt", "Notification"}, set())):
            sl._CLAUDE_VERSION.clear()
            with mock.patch.object(sl, "setup_claude_version", lambda v=version: v):
                code, out = self.run_setup(tools=["claude"], yes=True)
            self.assertEqual(code, 0, out)
            hooks = self.settings("claude")["hooks"]
            self.assertFalse(gone & set(hooks), (version, sorted(hooks)))
            self.assertTrue(kept <= set(hooks), version)
            for event in gone:                                                 # the note says what the file holds
                self.assertIn(event, out)
            self.assertNotIn("agent-state:claude:done", json.dumps(hooks.get("Interrupt", [])))
        self.assertEqual(self.run_setup(undo=True, yes=True)[0], 0)


@unittest.skipIf(os.name == "nt", "FIFOs and symlinks to /dev/zero are POSIX")
class PlantedFiles(AgentStateBase):                                       # review B2
    def setUp(self):
        super().setUp()
        os.makedirs(self.sl_home, exist_ok=True)
        self.cmd = sl.setup_agent_state_command("agent-state:claude:working", 2)

    def key(self, sid, agent="claude"):
        import hashlib
        return hashlib.sha256(("studio-lock-agent\0%s\0%s" % (agent, sid)).encode()).hexdigest()[:24] + ".json"

    def plant(self, kind, name):
        os.makedirs(sl.agents_dir(), exist_ok=True)
        p = os.path.join(sl.agents_dir(), name)
        if kind == "fifo":
            os.mkfifo(p)
        elif kind == "zero":
            os.symlink("/dev/zero", p)
        elif kind == "big":
            with open(p, "w") as f:
                json.dump({"agent": "claude-code", "owner": "claude@big", "state": "working", "since": 1,
                           "seen": int(time.time()), "pad": "x" * 9000}, f)
        return p

    def test_the_hook_never_waits_on_or_follows_a_planted_file(self):
        for i, kind in enumerate(("fifo", "zero", "big")):
            sid = "planted%d" % i
            p = self.plant(kind, self.key(sid))
            code, stdout, took = self.run_hook(self.cmd, {"session_id": sid, "cwd": "/x/p%d" % i})
            self.assertEqual((code, stdout), (0, ""), kind)
            self.assertLess(took, 1.5, kind)                                   # well inside its 1.7 s deadline
            self.assertTrue(stat.S_ISREG(os.lstat(p).st_mode), kind)           # replaced by a real session file
        self.assertEqual(sorted(a["owner"] for a in self.agents()), ["claude@p0", "claude@p1", "claude@p2"])

    def test_the_hook_writes_nothing_through_a_linked_agents_folder(self):
        elsewhere = os.path.join(self.root, "elsewhere")
        os.makedirs(elsewhere)
        os.chmod(elsewhere, 0o755)
        os.symlink(elsewhere, sl.agents_dir())
        code, stdout, _ = self.run_hook(self.cmd, {"session_id": "s", "cwd": "/x/a"})
        self.assertEqual((code, stdout), (0, ""))
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertEqual(stat.S_IMODE(os.stat(elsewhere).st_mode), 0o755)    # never chmod through the link
        self.assertEqual(self.agents(), [])                                    # and the report reads nothing there

    def test_a_folder_swapped_for_a_link_after_the_check_is_never_used(self):    # second review, item 4
        elsewhere = os.path.join(self.root, "elsewhere2")
        os.makedirs(elsewhere)
        os.chmod(elsewhere, 0o755)
        os.symlink(elsewhere, sl.agents_dir())
        real_lstat = os.lstat
        with mock.patch("os.lstat", lambda p, *a, **k: os.stat(p) if p == sl.agents_dir() else real_lstat(p, *a, **k)):
            self.assertIsNone(sl.agent_state_record("claude", "working", {"session_id": "s", "cwd": "/x/a"}))
            self.assertEqual(sl.agents_now(), [])
        self.assertEqual(os.listdir(elsewhere), [])
        self.assertEqual(stat.S_IMODE(os.stat(elsewhere).st_mode), 0o755)

    def test_the_hourly_sweep_never_touches_the_agents_folder(self):    # second final check, item 7
        elsewhere = os.path.join(self.root, "elsewhere3")
        os.makedirs(elsewhere)
        victim = os.path.join(elsewhere, "keep.tmp.1.abcdef")
        with open(victim, "w") as f:
            f.write("x")
        os.utime(victim, (time.time() - 7200, time.time() - 7200))
        os.symlink(elsewhere, sl.agents_dir())
        sl.sweep_tmp()
        self.assertTrue(os.path.exists(victim))

    def test_the_report_skips_fifos_links_and_big_files_at_once(self):
        sl.agent_state_record("codex", "working", {"session_id": "real", "cwd": "/x/real"})
        for i, kind in enumerate(("fifo", "zero", "big")):
            self.plant(kind, self.key("r%d" % i, "codex"))
        box = {}
        t = threading.Thread(target=lambda: box.setdefault("a", sl.agents_now()), daemon=True)
        t.start()
        t.join(10)
        self.assertIn("a", box, "agents_now hung on a planted file")
        self.assertEqual([a["owner"] for a in box["a"]], ["codex@real"])
        env = dict(os.environ, STUDIO_LOCK_TESTING="1", STUDIO_LOCK_MEMORY_GB="64",     # readings pinned: these
                   STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0")                       # are about names, not room
        p = subprocess.run([sys.executable, SCRIPT, "agents", "--json"], capture_output=True, text=True, env=env,
                           timeout=60)
        self.assertEqual([a["owner"] for a in json.loads(p.stdout)["agents"]], ["codex@real"])


class LowerFindings(AgentStateBase):
    def test_a_windows_junction_counts_as_a_link(self):                    # second review, item 3
        os.makedirs(sl.agents_dir())
        real_lstat = os.lstat

        class Junction:
            def __init__(self, st):
                self.st_mode, self.st_dev, self.st_ino = st.st_mode, st.st_dev, st.st_ino
                self.st_file_attributes = 0x400                         # FILE_ATTRIBUTE_REPARSE_POINT
        with mock.patch("os.lstat", lambda p, *a, **k: Junction(real_lstat(p)) if p == sl.agents_dir()
                        else real_lstat(p, *a, **k)):
            self.assertIsNone(sl.agent_state_record("claude", "working", {"session_id": "s", "cwd": "/x/a"}))
            self.assertEqual(sl.agents_now(), [])
        self.assertEqual(os.listdir(sl.agents_dir()), [])

    def test_leftover_temporary_files_over_a_minute_old_are_cleaned(self):  # second review, item 8
        sl.agent_state_record("claude", "working", {"session_id": "s", "cwd": "/x/a"})
        old = os.path.join(sl.agents_dir(), "a" * 24 + ".json.tmp.123.abcdef")
        new = os.path.join(sl.agents_dir(), "b" * 24 + ".json.tmp.124.abcdef")
        mine = os.path.join(sl.agents_dir(), "notes.tmp.1.abcdef")
        for f in (old, new, mine):
            with open(f, "w") as fh:
                fh.write("{}")
        for f in (old, mine):
            os.utime(f, (time.time() - 120, time.time() - 120))
        self.assertEqual(len(sl.agents_now()), 1)
        self.assertFalse(os.path.exists(old))
        self.assertTrue(os.path.exists(new) and os.path.exists(mine))

    def test_a_session_seen_in_the_future_is_dropped(self):                 # L1
        now = 10 ** 6
        sl.agent_state_record("claude", "working", {"session_id": "a", "cwd": "/a"}, t=now + 3600)
        sl.agent_state_record("claude", "working", {"session_id": "b", "cwd": "/b"}, t=now + 60)
        self.assertEqual([a["owner"] for a in sl.agents_now(t=now)], ["claude@b"])

    def test_owner_labels_carry_no_control_or_format_characters(self):    # L2
        bad = "/x/Evil\u202egnp.exe\u0085\u200b\x1b[31m"
        os.makedirs(self.sl_home, exist_ok=True)
        code, _, _ = self.run_hook(sl.setup_agent_state_command("agent-state:codex:working", 2),
                                   {"session_id": "s", "cwd": bad})
        self.assertEqual(code, 0)
        owners = [a["owner"] for a in self.agents()]
        self.assertEqual(owners, ["codex@evilgnp.exe[31m"])
        os.makedirs(sl.agents_dir(), exist_ok=True)                            # a planted record is cleaned on read
        with open(os.path.join(sl.agents_dir(), "a" * 24 + ".json"), "w") as f:
            json.dump({"agent": "claude-code", "owner": "claude@x\u202ey", "state": "done", "since": 5,
                       "seen": int(time.time())}, f)
        self.assertIn("claude@xy", [a["owner"] for a in self.agents()])
        for o in [a["owner"] for a in self.agents()] + [sl.shown_owner("a\u202eb@c\u0085d")]:
            self.assertFalse(any(unicodedata.category(c) in ("Cc", "Cf") for c in o), o)


class AliasRule(AgentStateBase):
    """Folder aliases go in once, as things are shown (third final check)."""
    def aliases(self, a):
        os.makedirs(self.sl_home, exist_ok=True)
        with open(os.path.join(self.sl_home, "config.json"), "w") as f:
            json.dump({"owner_aliases": a}, f)

    def test_unicode_case_folding_never_crashes(self):                       # item 1
        self.aliases({"secret-client": "client-a", "istanbul": "city", "i": "eye"})
        for text in ("waiting behind claude@\u017fecret-client", "claude@\u0130stanbul and @\u0131",
                     "codex@\u0130 waits", "\u017fecret-client"):
            self.assertIsInstance(sl.alias_text(text), str)
        self.assertEqual(sl.alias_text("by claude@SECRET-CLIENT now"), "by claude@client-a now")
        self.assertEqual(sl.shown_owner("claude@Secret-Client"), "claude@client-a")
        self.assertEqual(sl.shown_owner("claude@\u017fecret-client"), "claude@\u017fecret-client")
        doc = sl.alias_doc({"owner": "codex@\u0130stanbul", "why": "waiting behind claude@\u0131", "running": []})
        self.assertIsInstance(doc["why"], str)

    def test_only_owners_are_changed_never_names_paths_or_packages(self):   # item 2
        self.aliases({"secret-client": "client-a", "types": "t"})
        t = sl.alias_text("waiting behind claude@secret-client ('deploy @secret-client'), after secret-client's "
                          "\"npm i @types/node\" in /home/u/secret-client/app; mail ops@secret-client.com; "
                          "@types/node; secret-client")
        self.assertEqual(t, "waiting behind claude@client-a ('deploy @secret-client'), after client-a's "
                            "\"npm i @types/node\" in /home/u/secret-client/app; mail ops@secret-client.com; "
                            "@types/node; client-a")
        doc = sl.alias_doc({"owner": "secret-client", "job": "secret-client build", "command": "make secret-client",
                            "tail": "claude@secret-client says hi", "why": "signed out by secret-client"})
        self.assertEqual(doc, {"owner": "client-a", "job": "secret-client build", "command": "make secret-client",
                               "tail": "claude@secret-client says hi", "why": "signed out by client-a"})

    def test_no_alias_is_ever_put_in_twice(self):                            # item 5
        self.aliases({"alpha": "beta", "beta": "gamma"})
        env = dict(os.environ, STUDIO_LOCK_TESTING="1", STUDIO_LOCK_MEMORY_GB="64",     # readings pinned: these
                   STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0")                       # are about names, not room
        env.pop("STUDIO_LOCK_OWNER", None)

        def cli(*args):
            p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True, env=env,
                               timeout=120, stdin=subprocess.DEVNULL)
            return p.stdout + p.stderr
        sleeper = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(120)"])
        self.addCleanup(sleeper.kill)
        cli("claim", "--owner", "claude@alpha", "--job", "a", "--minutes", "5", "--pid", str(sleeper.pid), "phone")
        tid = re.search(r"\bt[0-9a-f]{8}\b", cli("start", "--owner", "codex@other", "--job", "b", "--minutes", "1",
                                                   "phone", "--", sys.executable, "-c", "print(1)")).group(0)
        for _ in range(50):
            if "beta" in cli("ticket", "status", tid):
                break
            time.sleep(0.2)
        shown = {x: cli(*x.split()) for x in ("status", "report", "ticket status " + tid)}
        cli("release", "--owner", "claude@alpha")
        shown.update({x: cli(*x.split()) for x in ("history", "metrics --json")})
        for where, out in shown.items():
            self.assertIn("claude@beta", out, where)
            self.assertNotIn("gamma", out, where)
            self.assertNotIn("claude@alpha", out, where)
        with open(sl.history_path(), encoding="utf-8") as f:
            stored = f.read()
        self.assertIn("claude@alpha", stored)                    # stored raw, shown aliased
        self.assertNotIn("claude@beta", stored)

    def test_bare_owners_notifications_prompts_and_mcp(self):              # items 3 and 4
        self.aliases({"secret-client": "client-a"})
        self.assertEqual(sl.alias_text("the graphics card is taken by secret-client's 'render'"),
                         "the graphics card is taken by client-a's 'render'")
        sent = []
        with mock.patch.object(sl, "pinned_reading", lambda n: None), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl.shutil, "which", lambda n: "/usr/bin/notify-send"), \
                mock.patch.object(sl.subprocess, "run", lambda argv, **k: sent.append(argv)):
            sl.notify("paused claude@secret-client's 'x'")
        self.assertEqual(sent[0][-1], "paused claude@client-a's 'x'")
        asked = []
        with mock.patch.object(sl, "agent_here", lambda: None), mock.patch.object(sl, "_tty", lambda f: True), \
                mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl, "_ask_tty", lambda prompt, *a: asked.append(prompt)):
            sl.person_confirms("cancel claude@secret-client's ticket t1 ('x')", check_terminal=False)
        self.assertIn("cancel claude@client-a's ticket", asked[0])
        out = io.StringIO()
        sl.mcp_main(io.StringIO(json.dumps({"jsonrpc": "2.0", "id": 1, "method": "tools/call", "params": {
            "name": "start_job", "arguments": {"command": "true", "cwd": "/no/such/secret-client/x"}}}) + "\n"), out)
        self.assertIn("the folder doesn't exist", out.getvalue())
        self.assertNotIn("/no/such", out.getvalue())


class ServiceWhereThereIsNone(AgentStateBase):
    def test_setup_leaves_the_service_out_where_this_system_has_none(self):
        with mock.patch.object(sl, "service_unavailable", lambda: "this runs inside a container"):
            code, out = self.run_setup(tools=["amp"], yes=True)
        self.assertEqual(code, 0, out)
        self.assertIn("Background service: not installed: this runs inside a container", out)   # live-fixes wording
        self.assertEqual(getattr(self, "system_commands", []), [])


if __name__ == "__main__":
    unittest.main()
