"""Studio Lock 4: the route hook for Claude Code, Codex, Antigravity, OpenClaw and Hermes (docs/HOOKS.md). Before an
agent tool runs a heavy shell command, the tool's own hook sends it through `studio_lock run`; light commands pass
untouched and fast; any error lets the command run as it is. Run: python -m unittest tests.test_v4_hooks. Every test
uses a throwaway home folder (SetupBase), so nothing is written to the real home. Input fixtures follow each tool's
documented hook input (the URLs are in docs/HOOKS.md)."""
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import sl  # noqa: E402
from test_v4_m5_setup import SetupBase  # noqa: E402

HOW = sl.route_how(sl.SCRIPT_FILE, True)

if os.name == "nt":
    # On Windows the hook rewrites only programs that resolve to a real .exe (route_win_exe); a runner's npm, pnpm
    # and yarn are .cmd files, and cargo or make may be missing. Empty stand-ins named .exe come first on PATH for
    # these tests (and the hook processes they start), so the fixtures below are rewritten on every system. The
    # hook only looks programs up, never starts them. BetaReview tests Windows' own rule with its own lookups.
    _EXES = tempfile.mkdtemp(prefix="studio-lock-hook-exes-")
    for _name in ("npm", "npx", "pnpm", "yarn", "bun", "cargo", "make", "mvn", "pytest", "tsc", "vitest", "jest",
                  "ollama", "ffmpeg", "xcodebuild", "gradle", "go", "dotnet", "blender", "comfyui", "llama-server",
                  "flutter", "uv"):
        open(os.path.join(_EXES, _name + ".exe"), "wb").close()
    os.environ["PATH"] = _EXES + os.pathsep + os.environ.get("PATH", "")
    import atexit
    atexit.register(shutil.rmtree, _EXES, True)
NO_HOOK_ENV = ("STUDIO_LOCK_HOOK", "TERMINAL_ENV", "HERMES_HOME", "OPENCLAW_STATE_DIR", "CURSOR_VERSION", "CLAUDECODE")

# hook inputs as each tool documents them (docs/HOOKS.md), with fields Studio Lock must never use
CLAUDE = {"session_id": "s1", "transcript_path": "/tmp/t.jsonl", "cwd": "/w/app", "permission_mode": "default",
          "hook_event_name": "PreToolUse", "tool_name": "Bash", "tool_use_id": "toolu_1",
          "tool_input": {"command": "npm test", "description": "Run test suite", "timeout": 120000,
                         "run_in_background": False}}
CODEX = {"session_id": "s2", "turn_id": "t1", "cwd": "/w/app", "hook_event_name": "PreToolUse", "model": "gpt",
         "tool_name": "Bash", "tool_use_id": "call_1", "tool_input": {"command": "npm test"}}
ANTIGRAVITY = {"toolCall": {"id": "toolu_01", "name": "run_command",
                            "args": {"CommandLine": "npm test", "WaitMsBeforeAsync": 5000}},
               "stepIdx": 19, "hookEventName": "PreToolUse", "cwd": "/workspace/project",
               "conversationId": "ec33ebf9", "workspacePaths": ["/workspace/project"],
               "transcriptPath": "~/.gemini/antigravity/brain/x/transcript.jsonl", "modelName": "gemini",
               "lastUserInput": "please run npm test and cargo build"}
HERMES = {"hook_event_name": "pre_tool_call", "tool_name": "terminal", "tool_input": {"command": "npm test"},
          "session_id": "sess_abc123", "cwd": "/home/user/project", "profile": "default",
          "extra": {"task_id": "t", "tool_call_id": "c", "user_message": "run cargo build please"}}
OPENCLAW = {"tool": "exec", "command": "npm test"}


def with_command(data, command):
    d = json.loads(json.dumps(data))
    if "tool_input" in d:
        d["tool_input"]["command"] = command
    elif "toolCall" in d:
        d["toolCall"]["args"]["CommandLine"] = command
    else:
        d["command"] = command
    return d


class Base(SetupBase):
    def setUp(self):
        super().setUp()
        for k in NO_HOOK_ENV:
            os.environ.pop(k, None)                     # restored by SetupBase's patch
        os.makedirs(self.sl_home, exist_ok=True)

    def decide(self, tool, data, **kw):
        return sl.route_decide(tool, data, sl.SCRIPT_FILE, **kw)


class Recognition(Base):
    """Which commands are heavy, and how a command line is rewritten (sh, bash and zsh)."""

    def plan(self, cmd, posix=True):
        return sl.route_plan(cmd, posix, HOW)

    def test_light_commands_pass(self):
        for cmd in ("ls -la", "git status", "git commit -m 'fix the build test'", "cat test.log", "echo test",
                    "python3 -c \"print(1)\"", "npm install", "pip install torch", "cd build", "mkdir -p build",
                    "rm -rf build", "du -sh build", "test -d build && echo yes", "grep -r pytest .", "",
                    "node server.js", "npm run lint", "emulator -avd Pixel_8", "adb install app.apk"):
            self.assertEqual(self.plan(cmd)["do"], "pass", cmd)

    def test_heavy_commands_are_rewritten_in_place(self):
        cases = {
            "npm test": "%s run --to-stderr -- npm test",
            "pnpm build": "%s run --to-stderr -- pnpm build",
            "./gradlew assembleDebug": "%s run --to-stderr -- ./gradlew assembleDebug",
            "cargo build --release": "%s run --to-stderr -- cargo build --release",
            "pytest -x tests/test_a.py": "%s run --to-stderr -- pytest -x tests/test_a.py",
            "npx playwright test --grep \"log in\"": "%s run --to-stderr -- npx playwright test --grep \"log in\"",
            "ffmpeg -i a.mp4 -c:v libx264 b.mp4": "%s run --to-stderr -- ffmpeg -i a.mp4 -c:v libx264 b.mp4",
            "ollama run llama3": "%s run --to-stderr -- ollama run llama3",
            "mvn -q package": "%s run --to-stderr -- mvn -q package",
            "./mvnw verify": "%s run --to-stderr -- ./mvnw verify",
            "CI=1 npm test": "CI=1 %s run --to-stderr -- npm test",
            "CI=1 FORCE_COLOR=0 npm test 2>&1": "CI=1 FORCE_COLOR=0 %s run --to-stderr -- npm test 2>&1",
            "cd app && npm test": "cd app && %s run --to-stderr -- npm test",
            "cd 'my app' && CI=1 pytest -q": "cd 'my app' && CI=1 %s run --to-stderr -- pytest -q",
            "make \\\n  -j8": "%s run --to-stderr -- make \\\n  -j8",
            "npm test\n": "%s run --to-stderr -- npm test\n",
        }
        for cmd, want in cases.items():
            p = self.plan(cmd)
            self.assertEqual(p["do"], "rewrite", cmd)
            self.assertEqual(p["command"], want.replace("%s", HOW), cmd)

    def test_already_routed_commands_pass(self):
        for cmd in ("studio_lock run -- npm test", "%s run --to-stderr -- npm test" % HOW, "python3 studio-lock.py run -- make"):
            self.assertEqual(self.plan(cmd)["do"], "pass", cmd)

    def test_anything_not_certain_passes_through_whole_and_silently(self):
        """Studio Lock's cautious rule: only a command the hook is certain about is rewritten; the rest runs as written."""
        for cmd in ("cd app && CI=1 npm test 2>&1 | tail -5", "npm run build && npm test", "npm test | head -5",
                    "tsc --noEmit; echo done", "npm test || echo failed", "npm test &", "cd app; npm test",
                    "git pull && npm test", "cd app && npm test && echo ok", "npm test > log", "npm test 2> err",
                    "npm test >> log 2>&1", ">log npm test", "npm test < input", "time -p make -j8",
                    "exec xcodebuild -scheme App", "sudo make install", "env CI=1 vitest run", "nice make",
                    "find . -name '*.py' | xargs pytest", "for f in a b; do pytest $f; done", "(cd app && npm test)",
                    "npm test -- $(git ls-files)", "if true; then make; fi", "npm test <<EOF\nx\nEOF",
                    "pytest `cat list`", "npm test # all of them", "! npm test", "diff <(make a) <(make b)",
                    "[[ -f gradlew && -x gradlew ]] && ./gradlew build", "{ make; }", "command make",
                    "npm test\nnpm run build"):
            p = self.plan(cmd)
            self.assertEqual(p["do"], "pass", cmd)
            self.assertIsNone(p["command"], cmd)
            self.assertTrue(p["kind"], cmd)                 # heavy, and still never stopped
            for tool, data in (("claude", CLAUDE), ("codex", CODEX), ("antigravity", ANTIGRAVITY),
                               ("hermes", HERMES), ("openclaw", OPENCLAW)):
                self.assertIsNone(self.decide(tool, with_command(data, cmd)), (tool, cmd))

    def test_data_never_stops_a_command(self):
        # a commit message or a file written through a here-document holds heavy-looking words: never code
        for cmd in ("git commit -m \"$(cat <<'EOF'\nFix the build test\n\nCo-Authored-By: x\nEOF\n)\"",
                    "cat > t.py <<'EOF'\ndef test_x():\n    pytest.main()\nEOF",
                    "cat <<-EOF > Makefile\n\tbuild: make all\n\tEOF", "echo \"$(date) build\"",
                    "git commit -m \"$(printf 'fix the build')\"", "python3 - <<EOF\nsubprocess.run(['npm', 'test'])\nEOF"):
            self.assertEqual(self.plan(cmd)["do"], "pass", cmd)
        self.assertEqual(self.plan("python3 - <<EOF\nprint(1)\nEOF\nnpm run build")["kind"], "build")

    def test_powershell_and_cmd_get_only_a_single_plain_command(self):
        self.assertEqual(self.plan("npm test -- --watch=false", posix=False)["command"],
                         HOW + " run --to-stderr -- npm test -- --watch=false")
        self.assertEqual(self.plan('npx playwright test --grep "log in"', posix=False)["command"],
                         HOW + ' run --to-stderr -- npx playwright test --grep "log in"')
        for cmd in ("cd app; npm test", "npm test | Select-Object -Last 5", "$env:CI=1; npm test", "npm test > log",
                    "cmd /c npm test & echo done", "npx @playwright/test test", "CI=1 npm test", "npm test %X%",
                    "cd app && npm test"):
            p = self.plan(cmd, posix=False)
            self.assertEqual(p["do"], "pass", cmd)

    def test_the_catalog_list_matches_the_catalog(self):
        derived = {}
        for t in sl.TOOLS:
            kind = sl.TYPE_OF_CATEGORY.get(t["category"])
            for prog in t.get("programs") or []:
                if kind and " " not in prog:
                    derived[prog] = kind
        self.assertEqual(sl.ROUTE_CATALOG, derived)
        for prog, kind in derived.items():
            word = prog.rstrip("*") + ("x" if prog.endswith("*") else "")
            self.assertEqual(sl.route_kind([word, "--flag"]), sl.infer_type([word, "--flag"]), prog)

    def test_the_hook_reads_kinds_as_run_does(self):
        for cmd in ("npm test", "pnpm build", "cargo build", "go test ./...", "xcodebuild -scheme X", "tsc",
                    "ffmpeg -i a b", "blender -b f.blend", "llama-server -m x", "comfyui", "uv run pytest",
                    "dotnet build", "make -j8", "bun test", "flutter build apk", "mvn package", "node server.js"):
            argv = shlex.split(cmd)
            want = sl.infer_type(argv)
            self.assertEqual(sl.route_kind(argv) or "other", want if want in ("test", "build", "ai", "render")
                             else "other", cmd)
        self.assertEqual(sl.setup_heavy("echo hi; npm test"), "test")
        self.assertIsNone(sl.setup_heavy("ls"))


class BetaReview(Base):
    """The independent review of 4.0.0-beta.1's release candidate (ba3b86d) and the pass-through rule that answers it:
    commands whose meaning a rewrite would change pass (B2), quick commands pass (S2), and on Windows, where `run`
    starts programs without a shell, only a program that resolves to a real .exe is rewritten (B1)."""

    def plan(self, cmd, posix=True, exe=None):
        return sl.route_plan(cmd, posix, HOW, exe)

    def test_b2_lookups_builtins_exec_and_double_brackets_pass_unchanged(self):
        for cmd in ("command -v gradle", "command -V make", "command -pv pytest", "hash gradle", "help test",
                    "type gradle", "sudo command -v ffmpeg", "exec -a x make", "exec -la x make", "exec make",
                    "command make", "builtin type make", "[[ -f gradlew && -x gradlew ]] && ./gradlew build",
                    "[[ -d build ]] && make", "command -v gradle && gradle build"):
            p = self.plan(cmd)
            self.assertEqual((p["do"], p["command"]), ("pass", None), cmd)
            self.assertIsNone(self.decide("claude", with_command(CLAUDE, cmd)), cmd)
        for cmd in ("command -v gradle", "command -V make", "hash gradle", "help test", "type gradle"):
            self.assertIsNone(sl.route_kind(shlex.split(cmd)), cmd)
        self.assertIsNone(sl.route_split("[[ -f gradlew && -x gradlew ]] && ./gradlew build"))
        self.assertIsNotNone(sl.route_split("echo '[[' && make"))     # quoted: only data

    def test_s2_quick_commands_pass_and_real_work_is_still_routed(self):
        for cmd in ("npm install --save-dev jest", "npm i -D vitest", "npm uninstall mocha", "npm ls vitest",
                    "npm outdated", "npm audit", "pnpm add -D vitest", "pnpm remove jest", "yarn add jest",
                    "pip install pytest", "pip3 show pytest", "pip list", "python -m pip install pytest",
                    "uv pip install pytest", "brew install ffmpeg", "brew info blender", "apt install blender",
                    "sudo apt-get install ffmpeg", "cargo install cargo-nextest", "ollama list", "ollama ps",
                    "ollama show llama3", "pytest --version", "ffmpeg -version", "gradle -V", "make --help",
                    "make -h", "npm help test", "make help", "help", "man ffmpeg", "hash make", "vim test_app.py",
                    "vi build.gradle", "nano Makefile", "less build/test.log"):
            self.assertIsNone(sl.route_kind(shlex.split(cmd)), cmd)
            self.assertEqual(self.plan(cmd)["do"], "pass", cmd)
        for cmd, kind in (("npm test", "test"), ("npm run build", "build"), ("ollama run llama3", "ai"),
                          ("ffmpeg -i a.mp4 b.mp4", "render"), ("pytest -v", "test"),
                          ("pytest -x -k help_page", "test"), ("cargo build", "build"), ("make -j8", "build"),
                          ("ollama serve", "ai"), ("python -m pytest", "test"), ("pnpm test", "test")):
            p = self.plan(cmd)
            self.assertEqual((p["do"], p["kind"]), ("rewrite", kind), cmd)

    def which(self, table):
        return mock.patch.object(sl, "route_which", lambda word, cwd: table.get(word))

    WIN = {"make": "C:/msys64/usr/bin/make.exe", "pytest": "C:/Py/Scripts/pytest.exe", "npm": "C:/nodejs/npm.CMD",
           "npx": "C:/nodejs/npx.cmd", "pnpm": "C:/nodejs/pnpm.cmd", "yarn": "C:/nodejs/yarn.cmd",
           "./gradlew": "C:/w/app/gradlew.bat", "gradlew.bat": "C:/w/app/gradlew.bat",
           "cargo": "C:/Users/a/.cargo/bin/cargo.exe"}

    def test_sf2_windows_lookup_never_takes_a_program_from_the_current_or_the_commands_folder(self):
        repo, other, tools = (os.path.join(self.root, n) for n in ("repo", "elsewhere", "tools"))
        for d, names in ((repo, ("npm.exe", "make.exe", "gradlew.bat")), (other, ("pytest.exe",)),
                         (tools, ("npm.cmd", "make.exe"))):
            os.makedirs(d)
            for n in names:
                open(os.path.join(d, n), "w").close()
        here = os.getcwd()
        os.chdir(repo)
        self.addCleanup(os.chdir, here)
        path = os.pathsep.join([".", repo, other, "relative", tools])
        with mock.patch.dict(os.environ, {"PATH": path, "PATHEXT": ".COM;.EXE;.BAT;.CMD"}):
            self.assertEqual(sl.route_which("npm", repo), os.path.join(tools, "npm.cmd"))     # not repo's npm.exe
            self.assertEqual(sl.route_which("make", repo), os.path.join(tools, "make.exe"))
            self.assertIsNone(sl.route_which("pytest", other))      # the command's own folder: skipped too
            self.assertEqual(sl.route_which("pytest", repo), os.path.join(other, "pytest.exe"))
            self.assertEqual(sl.route_which("npm.cmd", repo), os.path.join(tools, "npm.cmd"))
            self.assertIsNone(sl.route_which("gradlew", repo))      # a bare name: never the repo's own
            self.assertFalse(sl.route_win_exe(repo)("npm"))         # npm.cmd: passes through
            self.assertTrue(sl.route_win_exe(repo)("make"))

    def test_b1_windows_rewrites_only_programs_that_resolve_to_a_real_exe(self):
        with mock.patch.object(sl.os, "name", "nt"), self.which(self.WIN):
            for cmd in ("npm test", "npx vitest run", "pnpm build", "yarn test", "./gradlew build",
                        "gradlew.bat assembleDebug", "CI=1 npm test", "ollama run x"):   # ollama: not found
                self.assertIsNone(self.decide("claude", with_command(CLAUDE, cmd)), cmd)     # runs untouched
            how = sl.route_how(sl.SCRIPT_FILE, True)
            for cmd, want in (("make -j8", how + " run --to-stderr -- make -j8"),
                              ("pytest -q", how + " run --to-stderr -- pytest -q"),
                              ("CI=1 cargo build", "CI=1 " + how + " run --to-stderr -- cargo build"),
                              ("cd sub && make", "cd sub && " + how + " run --to-stderr -- make")):
                out = self.decide("claude", with_command(CLAUDE, cmd))
                self.assertEqual(out["hookSpecificOutput"]["updatedInput"]["command"], want, cmd)
                self.assertNotIn("permissionDecision", out["hookSpecificOutput"])
            out = self.decide("codex", with_command(CODEX, "pytest -q"))           # PowerShell: one plain command
            self.assertIn(" run --to-stderr -- pytest -q", out["hookSpecificOutput"]["updatedInput"]["command"])
            self.assertEqual(out["hookSpecificOutput"]["permissionDecision"], "allow")   # Codex's documented form
            self.assertIsNone(self.decide("codex", with_command(CODEX, "npm test")))
        self.assertEqual(sl.route_plan("npm test", True, HOW, None)["do"], "rewrite")   # macOS and Linux

    def test_hooks_md_credits_the_pattern_and_says_a_pipe_passes(self):
        with open(os.path.join(HERE, "..", "docs", "HOOKS.md"), encoding="utf-8") as f:
            text = f.read()
        self.assertIn("rtk-ai/rtk", text)
        self.assertIn("cross-spawn", text)
        self.assertIn("GNU parallel", text)
        self.assertIn("`npm test | head -5`", text)
        self.assertNotIn("stopped once", text)
        # SF3: the narrow rule is Studio Lock's own choice; RTK is credited for the fail-open rewriting hook only, and
        # the escaping is described no wider than it is (SF1)
        self.assertIn("Studio Lock's own", text)
        for claim in ("as RTK does", "in RTK's OpenClaw plugin", "still in\nprogress", "still in progress",
                      "escaped for cmd.exe."):
            self.assertNotIn(claim, text)
        self.assertIn("/v:off", text)
        self.assertIn("double quote", text)
        with open(sl.__file__, encoding="utf-8") as f:
            self.assertNotIn("The pass-through rule of the established command-rewriting hooks", f.read())


class ToolFormats(Base):
    """Each tool's input and answer, from the fixtures above."""

    def test_claude_rewrites_without_deciding_a_permission(self):
        out = self.decide("claude", CLAUDE)["hookSpecificOutput"]
        self.assertEqual(out["hookEventName"], "PreToolUse")
        self.assertNotIn("permissionDecision", out)                     # the person's rules and prompts still apply
        self.assertEqual(out["updatedInput"], dict(CLAUDE["tool_input"], command=HOW + " run --to-stderr -- npm test"))
        self.assertIn("exit 75 means busy", out["additionalContext"])

    def test_codex_rewrites_with_allow_as_its_docs_require(self):
        out = self.decide("codex", CODEX)["hookSpecificOutput"]
        self.assertEqual(out["permissionDecision"], "allow")
        self.assertEqual(out["updatedInput"], {"command": HOW + " run --to-stderr -- npm test"})

    def test_antigravity_overwrites_the_command_line_only(self):
        self.assertEqual(self.decide("antigravity", ANTIGRAVITY),
                         {"overwrite": {"CommandLine": HOW + " run --to-stderr -- npm test"}})

    def test_hermes_modifies_the_command(self):
        self.assertEqual(self.decide("hermes", HERMES), {"action": "modify",
                                                         "args": {"command": HOW + " run --to-stderr -- npm test"}})

    def test_openclaw_gets_the_new_command(self):
        self.assertEqual(self.decide("openclaw", OPENCLAW), {"command": HOW + " run --to-stderr -- npm test"})

    def test_light_commands_and_other_tools_get_no_answer(self):
        for tool, data in (("claude", CLAUDE), ("codex", CODEX), ("antigravity", ANTIGRAVITY), ("hermes", HERMES),
                           ("openclaw", OPENCLAW)):
            self.assertIsNone(self.decide(tool, with_command(data, "ls -la")), tool)
        self.assertIsNone(self.decide("claude", dict(CLAUDE, tool_name="Write")))
        self.assertIsNone(self.decide("codex", dict(CODEX, tool_name="apply_patch")))
        self.assertIsNone(self.decide("antigravity", dict(ANTIGRAVITY, toolCall=dict(ANTIGRAVITY["toolCall"],
                                                                                      name="read_file"))))
        self.assertIsNone(self.decide("hermes", dict(HERMES, tool_name="write_file")))
        self.assertIsNone(self.decide("claude", dict(CLAUDE, hook_event_name="PostToolUse")))

    def test_only_the_command_is_read(self):
        # the prompt, the chat and the transcript path name heavy work; the command itself is light
        for tool, data in (("antigravity", ANTIGRAVITY), ("hermes", HERMES)):
            self.assertIsNone(self.decide(tool, with_command(data, "git status")), tool)
        src = sl.__dict__["route_command_of"].__code__.co_consts
        self.assertFalse(any(isinstance(c, str) and c in ("lastUserInput", "transcriptPath", "transcript_path",
                                                          "extra", "user_message") for c in src))

    def test_the_hook_never_stops_a_command_and_never_decides_for_claude_code(self):
        for cmd in ("for f in a b; do pytest $f; done", "npm test | tail -5", "npm test"):
            for tool, data in (("claude", CLAUDE), ("codex", CODEX), ("antigravity", ANTIGRAVITY),
                               ("hermes", HERMES), ("openclaw", OPENCLAW)):
                for _ in range(2):
                    out = json.dumps(self.decide(tool, with_command(data, cmd)))
                    for word in ('"deny"', '"block"', '"decision"', "bash -c"):
                        self.assertNotIn(word, out, (tool, cmd))
            out = self.decide("claude", with_command(CLAUDE, cmd))
            self.assertNotIn("permissionDecision", json.dumps(out))    # Claude Code: a rewrite with no decision
        shutil.rmtree(self.sl_home)                     # nothing is kept or needed between calls
        self.assertIsNone(self.decide("claude", with_command(CLAUDE, "for f in a; do pytest; done")))
        self.assertFalse(os.path.exists(self.sl_home))

    def test_the_switch_in_the_environment(self):
        self.assertIsNone(self.decide("claude", CLAUDE, env={"STUDIO_LOCK_HOOK": "off"}))
        note = self.decide("claude", CLAUDE, env={"STUDIO_LOCK_HOOK": "note"})["hookSpecificOutput"]
        self.assertEqual(set(note), {"hookEventName", "additionalContext"})
        self.assertIsNone(self.decide("hermes", HERMES, env={"STUDIO_LOCK_HOOK": "note"}))   # no place for a note

    def test_hermes_backends_off_this_computer_pass(self):
        for backend, routed in (("docker", False), ("ssh", False), ("modal", False), ("local", True), ("", True)):
            with mock.patch.dict(os.environ, {"TERMINAL_ENV": backend}):
                self.assertEqual(self.decide("hermes", HERMES) is not None, routed, backend)

    def test_cursor_running_claude_hooks_is_left_alone(self):
        code, out = self.main("claude-route", dict(CLAUDE, cursor_version="2.0"))
        self.assertEqual((code, out), (1, ""))

    def main(self, event, data, env=None):
        buf = __import__("io").StringIO()
        raw = __import__("io").BytesIO(json.dumps(data).encode())
        stdin = mock.Mock()
        stdin.buffer = raw
        with mock.patch.object(sl.sys, "stdin", stdin), mock.patch.object(sl.sys, "stdout", buf), \
                mock.patch.dict(os.environ, env or {}):
            code = sl.route_main([event, sl.SETUP_MARK], sl.SCRIPT_FILE)
        return code, buf.getvalue()

    def test_errors_fail_open_and_are_noted_without_the_input(self):
        with mock.patch.object(sl, "route_plan", side_effect=RuntimeError("boom")):
            code, out = self.main("claude-route", with_command(CLAUDE, "npm test --secret-token-abc"))
        self.assertEqual((code, out), (0, ""))
        with open(os.path.join(self.sl_home, "hook-errors.log"), encoding="utf-8") as f:
            log = f.read()
        self.assertIn("claude-route RuntimeError line", log)
        self.assertNotIn("secret", log)
        self.assertNotIn("npm", log)


class PersonsRules(Base):
    """Where the person has a rule for the command as written, the hook steps aside, so the rule still meets it."""

    def test_claude_deny_and_ask_rules(self):
        self.write(self.h(".claude", "settings.json"), json.dumps({"permissions": {
            "allow": ["Bash(npm test *)"], "deny": ["Bash(cargo build:*)"], "ask": ["Bash(npm run build *)"]},
            "env": {"SOME_TOKEN": "x"}}))
        self.assertIsNotNone(self.decide("claude", CLAUDE))                         # an allow rule changes nothing
        for cmd in ("cargo build --release", "cd x && cargo build", "npm run build -- --prod", "timeout 600 cargo build"):
            self.assertIsNone(self.decide("claude", with_command(CLAUDE, cmd)), cmd)
        self.assertIsNotNone(self.decide("claude", with_command(CLAUDE, "cargo test")))
        project = os.path.join(self.root, "proj")
        self.write(os.path.join(project, ".claude", "settings.local.json"), '{"permissions": {"deny": ["Bash"]}}')
        self.assertIsNone(self.decide("claude", dict(CLAUDE, cwd=project)))         # Bash denied in that project
        self.write(os.path.join(project, ".claude", "settings.local.json"), "{ not json")
        self.assertIsNone(self.decide("claude", dict(CLAUDE, cwd=project)))         # unreadable: steps aside
        self.assertIsNotNone(self.decide("codex", dict(CODEX, cwd=project)))       # Claude Code's rules only

    def test_codex_forbidden_and_prompt_rules(self):
        self.write(self.h(".codex", "rules", "default.rules"), "\n".join([
            '# mine', 'prefix_rule(pattern = ["npm", ["test", "run"]], decision = "prompt",',
            '    justification = "ask me")', 'prefix_rule(pattern=["cargo"], decision="allow")',
            'prefix_rule(', '    pattern = ["make"],', '    decision = "forbidden",', ')']))
        for cmd in ("npm test", "npm run build", "make -j8", "CI=1 npm test"):
            self.assertIsNone(self.decide("codex", with_command(CODEX, cmd)), cmd)
        self.assertIsNotNone(self.decide("codex", with_command(CODEX, "cargo build")))   # allow: routed
        self.assertIsNotNone(self.decide("codex", with_command(CODEX, "pnpm test")))
        self.write(self.h(".codex", "rules", "broken.rules"), 'prefix_rule(pattern = [npm, decision = "forbidden")')
        self.assertIsNone(self.decide("codex", with_command(CODEX, "pnpm test")))       # can't read it: steps aside

    def test_links_planted_in_the_shared_folder_are_never_written_through(self):
        victim = os.path.join(self.root, "victim.txt")
        self.write(victim, "keep me\n")
        for name in ("hook-errors.log", "hook-route-seen.json"):
            os.symlink(victim, os.path.join(self.sl_home, name))
        sl.route_error("claude-route", RuntimeError("x"))
        self.decide("claude", with_command(CLAUDE, "for f in a; do pytest; done"))
        self.decide("claude", with_command(CLAUDE, "npm test"))
        self.assertEqual(self.read(victim), "keep me\n")


class HookCommand(Base):
    """The installed command itself, run the way each tool runs it."""

    def run_hook(self, event, data, command=None, env=None, argv=None):
        cmd = command or sl.setup_route_command(event)
        e = dict(os.environ, **(env or {}))
        t = time.perf_counter()
        p = subprocess.run(argv or cmd, shell=argv is None, input=json.dumps(data) if not isinstance(data, str) else data,
                           capture_output=True, text=True, env=e, timeout=60)
        return p.returncode, p.stdout, time.perf_counter() - t

    def test_each_tool_gets_its_answer_from_the_real_command(self):
        for event, data, key in (("claude-route", CLAUDE, "hookSpecificOutput"),
                                 ("codex-route", CODEX, "hookSpecificOutput"),
                                 ("antigravity-route", ANTIGRAVITY, "overwrite"),
                                 ("hermes-route", HERMES, "args"), ("openclaw-route", OPENCLAW, "command")):
            code, out, _ = self.run_hook(event, data)
            self.assertEqual(code, 0, event)
            self.assertIn(key, json.loads(out), event)
            self.assertIn("run --to-stderr -- npm test", out, event)
            code, out, _ = self.run_hook(event, with_command(data, "git status"))
            self.assertEqual((code, out), (0, ""), event)

    def test_a_routed_command_keeps_its_standard_output(self):
        out = json.loads(self.run_hook("claude-route", with_command(CLAUDE, "npm test --json"))[1])
        cmd = out["hookSpecificOutput"]["updatedInput"]["command"]
        self.assertIn("run --to-stderr --", cmd)
        env = dict(os.environ, STUDIO_LOCK_V4_OWNERS="none")
        p = subprocess.run([sys.executable, sl.SCRIPT_FILE, "run", "--to-stderr", "--", sys.executable, "-c",
                            "print('JOB')"], capture_output=True, text=True, env=env, timeout=120, cwd=self.root)
        if p.returncode == 0:
            self.assertEqual(p.stdout, "JOB\n")                # Studio Lock's own lines went to standard error
            self.assertIn("studio_lock: ", p.stderr)
        else:
            self.assertEqual(p.returncode, sl.BUSY)            # a busy machine: the reason is on standard error
            self.assertEqual(p.stdout, "")
            self.assertIn("studio_lock: ", p.stderr)

    def test_session_end_returns_fast_and_tidies_in_the_background(self):
        data = {"hook_event_name": "SessionEnd", "session_id": "s", "reason": "exit"}
        for event in ("claude-session-end", "codex-session-end"):
            cmd = sl.setup_route_command(event)
            self.assertEqual(sl.setup_hook_role(cmd), event)
            with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": self.sl_home}):
                code, out, took = self.run_hook(event, data, command=cmd)
            self.assertEqual((code, out), (0, ""), event)
            self.assertLess(took, 0.9, event)           # the tools give SessionEnd 1 second
        p = subprocess.run([sys.executable, "-I", sl.SCRIPT_FILE, "hook", "claude-session-end-now", sl.SETUP_MARK],
                           stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=60)
        self.assertEqual((p.returncode, p.stdout), (0, ""))   # the detached run itself
        s = json.loads(json.dumps(sl._hook_entries("claude-hooks", False)))
        self.assertIn("-I -S -c", [x for e, x in s if e == "SessionEnd"][0]["hooks"][0]["command"])

    def test_light_commands_are_fast(self):
        data = with_command(CLAUDE, "ls -la")
        self.run_hook("claude-route", data)
        times = sorted(self.run_hook("claude-route", data)[2] for _ in range(7))
        took = times[len(times) // 2]
        sys.stderr.write("\n[route hook, light command, median of 7: %.0f ms]\n" % (took * 1000))
        self.assertLess(took, 0.5)                     # about 0.05 s here; well under 0.1 s on a desktop

    def test_it_never_loads_the_whole_file(self):
        code = sl.ROUTE_HOOK_CODE
        self.assertNotIn('"', code)
        for c in "$`!%\n":
            self.assertNotIn(c, code)
        self.assertNotIn("studio-lock:route begin", code)                  # the marker is only ever spelled in parts
        self.assertNotIn("studio-lock:route end", code)
        with open(sl.SCRIPT_FILE, encoding="utf-8") as f:
            text = f.read()
        self.assertEqual(text.count("\n# studio-lock:route begin\n"), 1)
        self.assertEqual(text.count("\n# studio-lock:route end\n"), 1)
        a = text.index("# studio-lock:route begin")
        section = text[a:text.index("# studio-lock:route end")]
        names = set(re.findall(r"^(?:def|class) (\w+)|^([A-Z_]+) = ", section, re.M))
        g = {"__name__": "x"}
        exec(compile(section, "section", "exec"), g)                    # runs alone, with standard modules only
        imports = set(re.findall(r"^\s*import ([\w, ]+)", section, re.M))
        for line in imports:
            for mod in line.split(","):
                self.assertIn(mod.strip(), ("ast", "hashlib", "json", "os", "re", "shutil", "subprocess", "sys", "time",
                                            "threading"))
        self.assertTrue(names)

    def test_fails_open_with_a_missing_old_half_or_broken_studio_lock(self):
        here = sl.SCRIPT_FILE.replace("\\", "/")
        with open(sl.SCRIPT_FILE, "rb") as f:
            whole = f.read()
        bodies = {"half": whole[:whole.index(b"def route_main(")],      # cut inside the route section
                  "no-section": b"print('v3')\n", "exit2": b"import sys\nsys.exit(2)\n",
                  "broken": whole.replace(b"def route_main(argv, script=None):", b"def route_main(argv, script=None):"
                                          b"\n    raise SystemExit(2)\n", 1),
                  "syntax": re.sub(rb"(# studio-lock:route begin\r?\n)", rb"\1)(\n", whole, count=1)}
        self.assertNotEqual(bodies["syntax"], whole)    # a Windows checkout may have CRLF line endings
        for name, body in list(bodies.items()) + [("missing", None)]:
            p = os.path.join(self.root, name, "studio_lock.py")
            if body is not None:
                os.makedirs(os.path.dirname(p), exist_ok=True)
                with open(p, "wb") as f:
                    f.write(body)
            cmd = sl.setup_route_command("claude-route").replace(here, p.replace("\\", "/"))
            code, out, _ = self.run_hook("claude-route", CLAUDE, command=cmd)
            self.assertEqual((code, out), (0, ""), name)

    def test_hermes_split_gives_the_same_words_as_sh(self):
        cmd = sl.setup_route_command("hermes-route")
        posix = shlex.split(cmd)
        windows = [t[1:-1] if len(t) >= 2 and t[0] == t[-1] and t[0] in "'\"" else t
                   for t in shlex.split(cmd, posix=False)]
        self.assertEqual(posix, windows)                # Hermes's own split on Windows (posix=False, one layer off)
        self.assertEqual(posix[4], sl.ROUTE_HOOK_CODE)
        code, out, _ = self.run_hook("hermes-route", HERMES, argv=posix)    # shell=False, as Hermes runs it
        self.assertEqual(json.loads(out)["action"], "modify")

    def test_windows_paths(self):
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_short_path", lambda p: p), \
                mock.patch.object(sl, "_real_exe", lambda: "C:\\Python313\\python.exe"), \
                mock.patch.object(sl, "_real_script", lambda: "C:\\Users\\Ana Lee\\studio-lock\\studio_lock.py"):
            cmd = sl.setup_route_command("codex-route")
            self.assertTrue(cmd.startswith("C:/Python313/python.exe -I -S -c "))
            self.assertIn('"C:/Users/Ana Lee/studio-lock/studio_lock.py" codex-route studio-lock:setup', cmd)
            self.assertEqual(sl.setup_hook_role(cmd), "codex-route")
            self.assertEqual(sl._role(cmd), "codex-route")
            index = sl.openclaw_text("openclaw-index")
            self.assertIn('const PYTHON = "C:/Python313/python.exe";', index)
            self.assertTrue(sl.openclaw_is_template("openclaw-index", index))
            item = sl.hermes_item(4)[1]
            self.assertIn("C:/Users/Ana Lee/studio-lock/studio_lock.py", item)
            with mock.patch.object(sl, "_real_exe", lambda: "C:\\Program Files\\Python313\\python.exe"):
                with self.assertRaises(ValueError):    # cmd can't start a command with a quote
                    sl.setup_route_command("codex-route")
        with mock.patch.object(sl.os, "name", "nt"), mock.patch.object(sl, "route_exe",
                                                                       lambda: "C:/PROGRA~1/Python/python.exe"):
            self.assertEqual(sl.route_how("C:\\Users\\Ana Lee\\studio_lock.py", False),
                             'C:/PROGRA~1/Python/python.exe "C:/Users/Ana Lee/studio_lock.py"')
            self.assertEqual(sl.route_how("C:\\Users\\Ana Lee\\studio_lock.py", True),
                             "C:/PROGRA~1/Python/python.exe 'C:/Users/Ana Lee/studio_lock.py'")
        with mock.patch.object(sl.os, "name", "nt"), mock.patch.object(sl, "route_exe",
                                                                       lambda: "C:/Program Files/Python/python.exe"):
            self.assertIsNone(sl.route_how("C:/sl/studio_lock.py", False))   # PowerShell can't start with quotes
            self.assertEqual(sl.route_how("C:/sl/studio_lock.py", True),
                             "'C:/Program Files/Python/python.exe' C:/sl/studio_lock.py")   # Git Bash can


class OpenClawPlugin(Base):
    """The plugin file, run by Node with a stand-in for OpenClaw's SDK (OpenClaw itself isn't installed here)."""

    def setUp(self):
        super().setUp()
        node = shutil.which("node")
        if not node:
            self.skipTest("no Node here")
        v = subprocess.run([node, "--version"], capture_output=True, text=True).stdout.strip().lstrip("v")
        if tuple(int(x) for x in v.split(".")[:2]) < (22, 6):
            self.skipTest("Node %s can't run TypeScript" % v)
        self.node = node

    def run_plugin(self, params, python=None):
        d = tempfile.mkdtemp(prefix="studio-lock-oc-", dir=self.root)
        sdk = os.path.join(d, "node_modules", "openclaw")
        os.makedirs(os.path.join(sdk, "plugin-sdk"))
        with open(os.path.join(sdk, "package.json"), "w") as f:
            json.dump({"name": "openclaw", "type": "module", "exports": {"./plugin-sdk/plugin-entry":
                                                                         "./plugin-sdk/plugin-entry.js"}}, f)
        with open(os.path.join(sdk, "plugin-sdk", "plugin-entry.js"), "w") as f:
            f.write("export function definePluginEntry(e) { return e; }\n")
        text = sl.openclaw_text("openclaw-index", py=python)
        with open(os.path.join(d, "index.ts"), "w") as f:
            f.write(text)
        with open(os.path.join(d, "package.json"), "w") as f:
            f.write(sl.openclaw_text("openclaw-package"))
        driver = ("import entry from './index.ts';\nconst hooks = [];\n"
                  "entry.register({ on: (name, fn, opts) => hooks.push({ name, fn, opts }) });\n"
                  "const out = await hooks[0].fn({ toolName: 'exec', params: %s }, {});\n"
                  "console.log(JSON.stringify({ hooks: hooks.map(h => [h.name, h.opts]), out: out ?? null }));\n"
                  % json.dumps(params))
        with open(os.path.join(d, "driver.mjs"), "w") as f:
            f.write(driver)
        p = subprocess.run([self.node, "--experimental-strip-types", "--no-warnings", "driver.mjs"], cwd=d,
                           capture_output=True, text=True, timeout=60)
        self.assertEqual(p.returncode, 0, p.stderr)
        return json.loads(p.stdout.strip().splitlines()[-1])

    def test_rewrites_and_passes(self):
        r = self.run_plugin({"command": "npm test", "workdir": "app", "yieldMs": 10000})
        self.assertEqual(r["hooks"], [["before_tool_call", {"matcher": ["exec"]}]])
        self.assertEqual(r["out"], {"params": {"command": HOW + " run --to-stderr -- npm test", "workdir": "app",
                                               "yieldMs": 10000}})
        self.assertIsNone(self.run_plugin({"command": "ls -la"})["out"])
        for cmd in ("for f in a; do pytest; done", "npm test | tail -5", "cd app; npm test"):
            self.assertIsNone(self.run_plugin({"command": cmd})["out"], cmd)     # passed through, never blocked
        for host in ({"host": "sandbox"}, {"host": "node"}, {"node": "mac-mini"}):
            self.assertIsNone(self.run_plugin(dict({"command": "npm test"}, **host))["out"], host)
        self.assertIn("command", self.run_plugin({"command": "npm test", "host": "gateway"})["out"]["params"])

    def test_a_missing_python_lets_the_command_run(self):
        self.assertIsNone(self.run_plugin({"command": "npm test"}, python="/no/such/python")["out"])


class SetupForFiveTools(Base):
    """Install, install again, undo: exact files, other people's settings untouched."""

    HERMES_YAML = ("# my settings\nmodel:\n  default: m\nterminal:\n  backend: local\nhooks:\n  post_tool_call:\n"
                   "    - matcher: \"write_file\"\n      command: \"~/.hermes/agent-hooks/fmt.sh\"\n"
                   "  pre_tool_call:\n  - matcher: \"terminal\"\n    command: \"~/.hermes/agent-hooks/x.sh\"   # mine\n"
                   "    timeout: 5\n\ndisplay:\n  skin: default\n")
    AG_JSON = ('{\n  "my-lint": {\n    "PostToolUse": [{"matcher": "run_command", "hooks": [{"command": "./lint.sh"}]}]'
               '\n  }\n}\n')

    def tools(self):
        for d in (".claude", ".codex", os.path.join(".gemini", "config"), ".openclaw", ".hermes"):
            os.makedirs(self.h(d), exist_ok=True)

    def test_found_and_set_up_by_default(self):
        self.tools()
        code, out = self.run_setup(yes=True, service=False)
        self.assertEqual(code, 0, out)
        for t in ("claude", "codex", "antigravity", "openclaw", "hermes"):
            self.assertIn(t, out.split("\n")[0])
        s = json.loads(self.read(self.h(".claude", "settings.json")))
        self.assertIn("claude-route", s["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        c = json.loads(self.read(self.h(".codex", "hooks.json")))
        self.assertIn("codex-route", c["hooks"]["PreToolUse"][0]["hooks"][0]["command"])
        a = json.loads(self.read(self.h(".gemini", "config", "hooks.json")))
        self.assertEqual(a["studio-lock"]["PreToolUse"][0]["matcher"], "^run_command$")
        self.assertTrue(sl._antigravity_ours(a["studio-lock"]))
        y = self.read(self.h(".hermes", "config.yaml"))
        self.assertTrue(y.startswith(sl.HERMES_BEGIN + "\nhooks:\n  pre_tool_call:\n    - matcher: '^terminal$'\n"))
        for name in ("package.json", "openclaw.plugin.json", "index.ts"):
            self.assertTrue(os.path.isfile(self.h(".openclaw", "studio-lock", name)), name)
        json.loads(self.read(self.h(".openclaw", "studio-lock", "package.json")))
        self.assertEqual(json.loads(self.read(self.h(".openclaw", "studio-lock", "openclaw.plugin.json")))["id"],
                         "studio-lock")
        for p in (self.h(".openclaw", "skills", "studio-lock", "SKILL.md"),
                  self.h(".hermes", "skills", "studio-lock", "SKILL.md")):
            self.assertIn("name: studio-lock", self.read(p))
        self.assertIn("openclaw plugins install --link", out)
        self.assertIn("instructions only: the agent may still forget", out)
        self.assertIn("--accept-hooks", out)
        code, out = self.run_setup(yes=True, service=False)          # again: nothing changes
        self.assertIn("Nothing to change", out)
        code, out = self.run_setup(undo=True, yes=True, service=False)
        self.assertEqual(code, 0, out)
        self.assertIn("openclaw plugins uninstall studio-lock", out)
        for p in (self.h(".gemini", "config", "hooks.json"), self.h(".hermes", "config.yaml"),
                  self.h(".openclaw", "studio-lock"), self.h(".openclaw", "skills", "studio-lock"),
                  self.h(".hermes", "skills", "studio-lock"), self.h(".claude", "settings.json")):
            self.assertFalse(os.path.exists(p), p)
        for d in (".claude", ".codex", os.path.join(".gemini", "config"), ".openclaw", ".hermes"):
            self.assertTrue(os.path.isdir(self.h(d)), d)             # the tools' own folders stay

    def test_existing_files_come_back_byte_for_byte(self):
        self.tools()
        for nl in ("\n", "\r\n"):
            ag, hy = self.AG_JSON.replace("\n", nl), self.HERMES_YAML.replace("\n", nl)
            self.write(self.h(".gemini", "config", "hooks.json"), ag)
            self.write(self.h(".hermes", "config.yaml"), hy)
            code, out = self.run_setup(tools=["antigravity", "hermes"], yes=True, service=False)
            self.assertEqual(code, 0, out)
            y = self.read(self.h(".hermes", "config.yaml"))
            self.assertIn("    timeout: 5" + nl + "  " + sl.HERMES_BEGIN + nl + "  - matcher: '^terminal$'", y)
            self.assertIn("  # %s end%s%sdisplay:" % (sl.SETUP_MARK, nl, nl), y)
            a = json.loads(self.read(self.h(".gemini", "config", "hooks.json")))
            self.assertEqual(list(a), ["my-lint", "studio-lock"])
            code, out = self.run_setup(tools=["antigravity", "hermes"], yes=True, service=False)
            self.assertIn("Nothing to change", out)
            code, out = self.run_setup(tools=["antigravity", "hermes"], undo=True, yes=True, service=False)
            self.assertEqual(self.read(self.h(".gemini", "config", "hooks.json")), ag)
            self.assertEqual(self.read(self.h(".hermes", "config.yaml")), hy)
            self.assertIn("put back exactly as it was before setup", out)

    def test_hermes_yaml_shapes(self):
        cases = {
            "": sl.HERMES_BEGIN + "\nhooks:\n  pre_tool_call:\n",
            "model: m": "model: m\n\n" + sl.HERMES_BEGIN + "\nhooks:\n",
            "hooks:\n": "hooks:\n  " + sl.HERMES_BEGIN + "\n  pre_tool_call:\n    - matcher",
            "hooks:\n    on_session_start:\n      - command: a\n": "      - command: a\n    " + sl.HERMES_BEGIN +
            "\n    pre_tool_call:\n      - matcher",
            "hooks:\n  pre_tool_call:\n    - matcher: x\n      command: y\nother: 1\n":
                "      command: y\n    " + sl.HERMES_BEGIN + "\n    - matcher: '^terminal$'\n",
            "hooks:\n  pre_tool_call:\nother: 1\n": "  pre_tool_call:\n    " + sl.HERMES_BEGIN + "\n    - matcher",
        }
        for old, part in cases.items():
            new, spans = sl.hermes_yaml_add(old)
            self.assertIn(part, new, old)
            self.assertTrue(spans, old)
            self.assertEqual(sl.hermes_yaml_add(new), (new, []), old)          # idempotent
            back = sl.hermes_yaml_remove(new, True)
            self.assertIn(back, (old, old + "\n", old.rstrip("\n")), old)
            try:
                import yaml
            except ImportError:
                continue
            got = yaml.safe_load(new)
            self.assertEqual(sl.setup_hook_role(got["hooks"]["pre_tool_call"][-1]["command"]), "hermes-route")

    def test_hermes_works_without_pyyaml(self):
        real = __import__

        def no_yaml(name, *a, **k):
            if name == "yaml":
                raise ImportError("no yaml")
            return real(name, *a, **k)
        with mock.patch("builtins.__import__", no_yaml):
            new, _ = sl.hermes_yaml_add(self.HERMES_YAML)
        self.assertIn(sl.HERMES_END, new)

    def test_files_it_cannot_read_are_left_alone(self):
        self.tools()
        bad_yaml = {"flow": "hooks: {}\n", "tabs": "hooks:\n\tpre_tool_call:\n", "docs": "a: 1\n---\nb: 2\n",
                    "anchor": "hooks: &h\n  pre_tool_call: []\n", "list": "- a\n- b\n",
                    "inline": "hooks:\n  pre_tool_call: []\n", "block": "hooks:\n  x: |\n    text\n",
                    "lost-end": "hooks:\n  " + sl.HERMES_BEGIN + "\n  pre_tool_call:\n"}
        for name, text in bad_yaml.items():
            self.write(self.h(".hermes", "config.yaml"), text)
            code, out = self.run_setup(tools=["hermes"], yes=True, service=False)
            self.assertEqual(code, 0, name)
            self.assertEqual(self.read(self.h(".hermes", "config.yaml")), text, name)
            self.assertIn("won't rewrite it", out, name)
            self.assertIn("pre_tool_call:", out, name)                  # the lines to add by hand
        for name, text in (("not-json", "{ \"a\": 1,, }"), ("array", "[]"),
                           ("someone-elses", '{"studio-lock": {"PreToolUse": []}}')):
            self.write(self.h(".gemini", "config", "hooks.json"), text)
            code, out = self.run_setup(tools=["antigravity"], yes=True, service=False)
            self.assertEqual(self.read(self.h(".gemini", "config", "hooks.json")), text, name)
            self.assertIn("won't rewrite it", out, name)

    def test_an_edited_hook_stays_on_undo(self):
        self.tools()
        self.run_setup(tools=["antigravity", "hermes"], yes=True, service=False)
        p = self.h(".hermes", "config.yaml")
        self.write(p, self.read(p).replace("timeout: 10", "timeout: 30"))
        a = self.h(".gemini", "config", "hooks.json")
        j = json.loads(self.read(a))
        j["studio-lock"]["PreToolUse"][0]["hooks"].append({"type": "command", "command": "echo mine"})
        self.write(a, json.dumps(j, indent=2) + "\n")                     # someone added a handler of their own
        before = (self.read(p), self.read(a))
        code, out = self.run_setup(undo=True, yes=True, service=False)
        self.assertEqual((self.read(p), self.read(a)), before)
        self.assertIn("edited by someone", out)

    def test_an_older_claude_or_codex_hook_is_replaced_where_it_stands(self):
        self.tools()
        old = sl.setup_hook_command("claude-pre-tool-use")
        self.write(self.h(".claude", "settings.json"), json.dumps({"hooks": {"PreToolUse": [
            {"matcher": "Bash", "hooks": [{"type": "command", "command": old, "timeout": 5}]},
            {"matcher": "Edit", "hooks": [{"type": "command", "command": "echo mine"}]}]}}, indent=2) + "\n")
        code, out = self.run_setup(tools=["claude"], yes=True, service=False, agent_state=False)
        self.assertEqual(code, 0, out)
        s = json.loads(self.read(self.h(".claude", "settings.json")))
        pre = s["hooks"]["PreToolUse"]
        self.assertEqual([e["matcher"] for e in pre], ["Bash", "Edit"])
        self.assertIn("claude-route", pre[0]["hooks"][0]["command"])
        self.assertIn("replaced Studio Lock's older hook", out)

    def test_the_routes_installed_hook_rewrites(self):
        self.tools()
        self.run_setup(tools=["antigravity", "hermes", "codex"], yes=True, service=False)
        a = json.loads(self.read(self.h(".gemini", "config", "hooks.json")))["studio-lock"]["PreToolUse"][0]
        p = subprocess.run(a["hooks"][0]["command"], shell=True, input=json.dumps(ANTIGRAVITY), capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(json.loads(p.stdout)["overwrite"]["CommandLine"], HOW + " run --to-stderr -- npm test")
        try:
            import yaml
        except ImportError:
            return
        y = yaml.safe_load(self.read(self.h(".hermes", "config.yaml")))["hooks"]["pre_tool_call"][-1]
        p = subprocess.run(shlex.split(y["command"]), input=json.dumps(HERMES), capture_output=True, text=True,
                           timeout=60)
        self.assertEqual(json.loads(p.stdout)["args"]["command"], HOW + " run --to-stderr -- npm test")


if __name__ == "__main__":
    unittest.main()
