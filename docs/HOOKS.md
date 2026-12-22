# The route hook: heavy commands go through Studio Lock, even when an agent forgets

Studio Lock's instructions (the skill, the AGENTS.md block, the rules file) ask every agent to run heavy commands
through `studio_lock run -- <command>`. Instructions can be forgotten, for example after a long session is compacted.
The route hook is the reliable layer: before the agent tool runs a shell command, the tool's own hook asks Studio Lock
whether the command is heavy, and a heavy one runs as `studio_lock run -- <command>` instead. `studio_lock setup`
installs it for Claude Code, OpenAI Codex, Google Antigravity, Hermes Agent and OpenClaw, at the user level, and
`studio_lock setup --undo` takes it out again.

Studio Lock never polices. The hook:

- **Rewrites what it is sure of, and passes everything else.** The idea of a hook that rewrites an agent's command
  and falls back to the command as written whenever anything is in doubt comes from existing command-rewriting hooks
  such as RTK ([github.com/rtk-ai/rtk](https://github.com/rtk-ai/rtk)). How narrow to be is Studio Lock's own,
  cautious choice: a command is rewritten only when the hook is certain what it does, and any other command line runs
  exactly as the agent wrote it, with no answer from the hook at all. The hook never stops a command, never asks the agent to change it, and keeps no
  record of commands between calls. A routed command is an ordinary `studio_lock run`: when the computer is busy it
  can answer exit 75 with the measured reason, and running it again later starts it. A job with no other Studio Lock
  job booked or running on the computer is never held by the memory floor (GNU parallel's `--memfree` rule: when
  memory is short, one job still runs); it starts, and the memory guard may pause it, never stop it.
- **Never decides a permission.** Claude Code and Antigravity get the new command with no decision, so the person's
  permission rules and prompts apply to it as to any command. Codex is the one exception, because its docs require
  it: Codex takes a rewrite only together with `permissionDecision: "allow"` (in its source this carries the rewrite
  only, and approvals stay a separate step). Hermes and OpenClaw merge the new command into the call and keep their own approvals.
- **Steps aside for the person's own rules.** If the person has a Claude Code `deny` or `ask` Bash rule, or a Codex
  `forbidden` or `prompt` prefix rule, that matches the command as the agent wrote it, the hook leaves the command
  alone, so the rule still meets it. (A routed command starts with Python, so the rule would no longer match.) A rules
  file that can't be read counts as such a rule.
- **Reads only the command.** Some tools send the prompt, the chat or a transcript path along with it; the hook never
  uses them, and it keeps nothing about any command.
- **Fails open.** If studio_lock.py is missing, older, half-written or broken, or anything goes wrong, the command
  runs as it is. Only the error's type and line go to `STUDIO_LOCK_HOME/hook-errors.log`, never the input. That file
  is written in one step through a fresh file, never through a link planted in the shared folder.
- **Is fast.** The hook command reads studio_lock.py and runs only its route section (between two marker lines),
  without loading the rest of the 30,000-line file: about 40 ms for a light command on a small cloud machine (most of
  it Python starting), against about 450 ms for loading the whole file. The same command line works for every later
  version of Studio Lock, so Codex's trust and Hermes's approval are given once.
- **Can be turned down.** In the agent tool's environment, `STUDIO_LOCK_HOOK=note` makes the hook only remind the
  agent (Claude Code and Codex show the note; the others say nothing), and `STUDIO_LOCK_HOOK=off` turns it off.
  `studio_lock setup --undo --tool NAME` takes it out for one tool.

## What counts as heavy

The same rules `studio_lock run` uses to name a job's type (`infer_type`), applied to the command's program:

- **test**: pytest, jest, vitest, mocha, unittest, ctest, phpunit, rspec, nextest, or a `test` word after the program
  (`npm test`, `cargo test`, `go test`, `npx playwright test`, `dotnet test`).
- **build**: gradle, gradlew, mvn, mvnw, xcodebuild, msbuild, make, ninja, cmake, tsc, webpack, rollup, or a `build`, `assemble`
  or `bundle` word after the program (`npm run build`, `cargo build`, `./gradlew assembleDebug`, `docker build`).
- **ai**: ollama, ComfyUI, LM Studio, llama.cpp, and the catalog's local model, image and speech programs (vLLM,
  mlx_lm, whisper, Kokoro, Piper and others).
- **render**: blender, ffmpeg, HandBrake, DaVinci Resolve, OBS, and the catalog's 3D programs.

Light words never count, whatever follows them: `git`, `ls`, `cat`, `echo`, `grep`, `cd`, `rm`, `du`, `test`, `help`,
`man`, `hash`, `vim`, `nano`, `less` and the others in `SETUP_LIGHT`. Quick commands pass too: a package manager's
`install`, `uninstall`, `add`, `remove`, `list`, `ps`, `show`, `info`, `outdated` and `audit` (`npm install -D jest`,
`pip install pytest`, `brew install ffmpeg`, `cargo install cargo-nextest`, `ollama list`), any command that only
asks for `--version`, `-version`, `-V`, `--help`, `-h` or `help`, and `command -v`, `command -V`, `hash` and `type`,
which only look a program up. A command that already names Studio Lock is never touched. Programs a person adds in
`catalog.json` are not routed by the hook (it reads only the built-in catalog, so it never has to load the rest of
Studio Lock); `studio_lock run` still recognizes them.

Not routed by the hook: launching a phone emulator (`emulator -avd ...`) and `adb install`. They belong to named-device
booking (signing out a phone or an emulator by name), a separate item; until then they run as written. Other
programs outside these lists aren't routed either.

## How a command line is rewritten

Where the tool's shell is sh, bash or zsh (Claude Code everywhere, since its Bash tool is bash or Git Bash; the other
tools off Windows), exactly two shapes are rewritten: one simple command whose program is heavy, and `cd DIR && ` in
front of one. `VAR=value` assignments before the program and `2>&1` style joins after it are kept. `studio_lock run
--` goes in front of the program:

| The agent wrote | It runs |
|---|---|
| `npm test` | `PYTHON STUDIO_LOCK_PY run --to-stderr -- npm test` |
| `CI=1 npm test 2>&1` | `CI=1 PYTHON STUDIO_LOCK_PY run --to-stderr -- npm test 2>&1` |
| `cd app && npm test` | `cd app && PYTHON STUDIO_LOCK_PY run --to-stderr -- npm test` |
| `npm test \| tail -5` | unchanged |
| `npm run build && npm test` | unchanged |
| `for f in a b; do pytest $f; done` | unchanged |

Everything else passes through whole and unchanged (Studio Lock's choice; other rewriting hooks take compound
commands apart): pipes, `;`, `||`, any other `&&` chain, a command
put in the background with `&`, a redirect to a file (`> log`), here-documents, `$( )`, backticks, `<( )`,
subshells, `[[ ]]`, comments, and a command that starts with a builtin, keyword or wrapper (`command`, `exec`,
`type`, `hash`, `help`, `time`, `sudo`, `env`, `nice`, `xargs`...), since those change what the words after them
mean (`command -v make` only looks make up). The instructions Studio Lock gives agents still ask them to run such
commands through `studio_lock run` themselves.

`PYTHON STUDIO_LOCK_PY` is the Python that runs the hook and the studio_lock.py it names, quoted for the shell where
needed. `--to-stderr` sends Studio Lock's own lines (booked, finished, busy) to standard error, so a job's standard
output stays its own: `npm test --json` still prints only JSON. Exit 75 means busy: the note and Studio Lock's own
message tell the agent to do other work and run the same command again later. Exit 77 means Studio Lock can't write
its folder from inside the agent's sandbox: not busy, so the note says not to retry, and the message names the folder
and the fix for that agent tool.

A pipe is never rewritten, so `npm test | head -5` runs as the agent wrote it, outside Studio Lock. Had it been
routed, it would still have run the whole suite, because a routed job writes to a file that Studio Lock passes on as
it grows, so `head` closing its end never stops the job early.

On Windows the hook is newer and less proven, so it rewrites a heavy command only when its program resolves (through
`PATH` and `PATHEXT`, as Windows looks it up) to a real `.exe`; npm, npx, pnpm and yarn (`.cmd` files), `gradlew.bat`
and Git Bash's `./gradlew` script pass through, as the agent wrote them. A bare program name is looked up only in
the absolute folders on `PATH`, never in the current folder or the command's, where a repository could plant a
program of its own. `studio_lock run` itself, when an agent calls it, finds and starts a `.cmd` or `.bat` the way
cross-spawn ([github.com/moxystudio/node-cross-spawn](https://github.com/moxystudio/node-cross-spawn)), the standard
Node.js fix for this problem, does: the program found through `PATHEXT` (again never from the current folder), then
run as `cmd.exe /d /v:off /s /c "..."` with the program and each argument given cmd.exe's escaping. That escaping
covers cmd.exe's own reading of the line, not what a batch file such as npm.cmd or gradlew.bat does with its
arguments afterwards, so `run` refuses an argument holding a double quote or a line break for a batch file and says
to run the command directly.

Where the shell may be PowerShell or cmd (Codex, Antigravity, Hermes and OpenClaw on Windows), only a single plain
command is rewritten (no `$`, `%`, `@`, `&`, `|`, `;`, `<`, `>`, parentheses or braces, and no `cd ... &&`). If
Python's path has a space even in its short form, the hook can't write a command PowerShell and cmd will run, so it
rewrites nothing.

## Checked how

Each tool's part was checked against that tool's current documentation (and, for Codex and Hermes, its source code)
and tested with stand-ins: hook input copied from the docs, the real hook command run the way each tool runs it, and
the OpenClaw plugin run under Node with a stand-in for OpenClaw's SDK. None of it has been run live inside Claude Code,
Codex, Antigravity, Hermes or OpenClaw yet.

## Claude Code

- **Installed:** a `PreToolUse` entry (matcher `Bash`, timeout 5 s) in `~/.claude/settings.json`, beside Studio
  Lock's other hooks. The `SessionEnd` hook (timeout 1 s) uses the same fast command: it starts Studio Lock's usual
  tidy-up (bookings whose processes are gone) as a detached process and returns in about 45 ms (it took about 450 ms
  when it loaded the whole file). Codex gets the same `SessionEnd` hook. An earlier setup's `claude-pre-tool-use` entry (which only added a note) is replaced where it
  stands.
- **Answer:** `hookSpecificOutput.updatedInput` (the whole tool input, with only `command` changed) and
  `additionalContext`, and no `permissionDecision`.
- **Can:** rewrite any Bash call the agent makes. **Can't:** see PowerShell tool calls (only `Bash` is matched).
  Inside Cursor, which also runs `~/.claude/settings.json` hooks, the hook does nothing (exit 1, "logged, the action
  proceeds").
- **More permission prompts in Manual mode.** Claude Code matches permission rules against the routed command, and a
  routed command starts with Python, not with the program the agent named. So an `allow` rule written for the bare
  command (`Bash(npm test *)`) no longer covers it, and in Manual mode the routed command asks for permission where the
  bare one didn't. Two ways out: add allow rules for the routed form (for example
  `Bash(/usr/bin/python3 /home/you/studio-lock/studio_lock.py run --to-stderr -- npm test *)`, with your own paths), or
  set `STUDIO_LOCK_HOOK=note` so the hook only reminds the agent and the command runs as written. In auto mode,
  Claude Code's page says a settings hook may change Bash calls; if auto mode denies a changed call, Claude can send it
  again. Deny and ask rules: see "Steps aside" above.
- **Undo:** `studio_lock setup --undo --tool claude`.
- **Sources:** [code.claude.com/docs/en/hooks](https://code.claude.com/docs/en/hooks) ("PreToolUse decision
  control", "PreToolUse updatedInput in auto mode"), [permissions](https://code.claude.com/docs/en/permissions),
  read 2026-12-18.

## OpenAI Codex

- **Installed:** a `PreToolUse` entry (matcher `^Bash$`, timeout 5 s) in `$CODEX_HOME/hooks.json` (`~/.codex` by
  default). If `config.toml` already has a `[hooks]` table, setup adds no hooks there and says so (Codex warns when
  one folder uses both).
- **Trust:** Codex runs a new or changed hook only after the person trusts it: type `/hooks` in Codex. The route hook's
  command doesn't change between Studio Lock versions, so this is needed once (and once more after moving Python or
  studio_lock.py).
- **Answer:** `permissionDecision: "allow"` with `updatedInput` (Codex accepts a rewrite only this way) and
  `additionalContext`.
- **"allow" may still prompt:** Codex's docs don't say whether this `allow` skips its approvals. In its source it
  carries only the rewrite, and approvals stay a separate step, so the routed command may still prompt under your own
  approval settings and rules. This is unverified: it hasn't been run live.
- **Can:** rewrite shell and unified exec calls (both match `Bash`). **Can't:** see `write_stdin` input to a command
  already running.
- **Undo:** `studio_lock setup --undo --tool codex`.
- **Sources:** [developers.openai.com/codex/hooks](https://developers.openai.com/codex/hooks) ("PreToolUse", "Review
  and trust hooks"), [rules](https://developers.openai.com/codex/rules), and the source files
  `codex-rs/hooks/src/engine/output_parser.rs` and `codex-rs/core/src/hook_runtime.rs` on
  [github.com/openai/codex](https://github.com/openai/codex), read 2026-12-18.

## Google Antigravity

- **Installed:** a hook named `studio-lock` in `~/.gemini/config/hooks.json` (the global hooks file the Antigravity
  App, CLI and IDE read), with one `PreToolUse` entry (matcher `^run_command$`, timeout 5 s). Studio Lock's always-on
  rule (`~/.gemini/config/rules/studio-lock.md`) stays as the instruction layer. Check it with `/hooks` in the CLI or
  Customizations > Hooks in the IDE.
- **Answer:** `{"overwrite": {"CommandLine": "..."}}` with no `decision`, so Antigravity's own permission checks
  apply; Antigravity tells the agent which argument changed.
- **Can't:** see commands run any other way than `run_command`. A file whose `studio-lock` hook isn't exactly Studio
  Lock's (someone else's, or edited) is left alone.
- **Undo:** `studio_lock setup --undo --tool antigravity` (the hook goes; the file is put back as it was, or removed
  if setup made it).
- **Source:** [antigravity.google/docs/hooks](https://antigravity.google/docs/hooks) (Lifecycle hooks: file
  locations, PreToolUse input and output, "Timeouts and failure behavior"), read 2026-12-18.

## Hermes Agent (Nous Research)

- **Installed:** a shell hook under `hooks: pre_tool_call:` in `~/.hermes/config.yaml` (`$HERMES_HOME` if set):
  matcher `^terminal$`, timeout 10 s, between two comment lines that mark Studio Lock's own lines. Plus a skill in
  `~/.hermes/skills/studio-lock/SKILL.md` (instructions only: the agent may still forget).
- **Consent:** Hermes asks once before it runs a new shell hook. Approve Studio Lock's at the prompt the next time
  Hermes starts (or start it once with `--accept-hooks`).
- **Answer:** `{"action": "modify", "args": {"command": "..."}}`.
- **Can't:** route commands that Hermes's terminal runs somewhere else (`TERMINAL_ENV` docker, ssh, modal and the
  other backends): they pass untouched. Other Hermes profiles keep their own config.yaml; only the default one is set
  up.
- **YAML, carefully:** Python's standard library can't read YAML, so setup edits config.yaml only in shapes it can
  prove line by line: no `hooks:` yet (Studio Lock's lines go at the end), a `hooks:` mapping without
  `pre_tool_call`, or a `pre_tool_call` list (Studio Lock's entry goes last). Anything else (tabs, more than one
  document, `hooks: {}`, anchors, block text, a top-level line that isn't a plain `key:`) is left untouched, and
  setup prints the lines to add by hand. Where PyYAML is installed, the result is also read back and compared before
  anything is written. Undo takes out exactly the marked lines; lines someone edited stay, and setup says so.
- **Undo:** `studio_lock setup --undo --tool hermes`.
- **Sources:** [hermes-agent.nousresearch.com: Event Hooks](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks)
  ("Shell Hooks", "JSON wire protocol", "Consent model"),
  [Skills](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills), and `agent/shell_hooks.py` and
  `hermes_cli/_subprocess_compat.py` on [github.com/NousResearch/hermes-agent](https://github.com/NousResearch/hermes-agent),
  read 2026-12-18.

## OpenClaw

- **Installed:** a native plugin of three files in `~/.openclaw/studio-lock/` (`$OPENCLAW_STATE_DIR` if set):
  `package.json`, `openclaw.plugin.json` (id `studio-lock`) and `index.ts`, whose `before_tool_call` hook (matcher
  `exec`) hands the command to the same route hook through Python. Plus a skill in
  `~/.openclaw/skills/studio-lock/SKILL.md` (instructions only: the agent may still forget).
- **Turning it on is OpenClaw's step:** OpenClaw's config (`openclaw.json`) is JSON5, which setup never edits, and
  OpenClaw manages its plugins itself. On the dashboard, "Setup on this computer" has a Link button: after Yes in a
  Studio Lock box it runs these two commands for you, accepts nothing else, and shows what OpenClaw says if it refuses.
  Or run them yourself:

  ```
  openclaw plugins install --link ~/.openclaw/studio-lock --force
  openclaw plugins enable studio-lock
  ```

  (`--force` is OpenClaw's own confirmation for a local folder, after you have read it.) Until then, OpenClaw has the
  skill only.
- **Answer:** `{"params": {...the call's parameters, command: "..."}}`. OpenClaw's own exec approvals still apply to the
  command that runs. Piped and compound commands pass through untouched, as everywhere else.
- **Can't:** route commands for a sandbox or another node: the plugin leaves a call alone when its `host` is
  `sandbox` or `node`, or it names a `node`. With `host` unset or `auto`, OpenClaw picks the sandbox when a sandbox
  runtime is active, which the plugin can't see; if your OpenClaw agents run in a Docker sandbox, leave the plugin
  unlinked.
- **Undo:** `studio_lock setup --undo --tool openclaw` removes the files; then `openclaw plugins uninstall studio-lock`
  (setup reminds you). Unlink on the dashboard does the second step; Undo setup there does both when the page linked it.
- **Sources:** [docs.openclaw.ai/plugins/hooks](https://docs.openclaw.ai/plugins/hooks),
  [tool policy](https://docs.openclaw.ai/plugins/hooks/tool-policy), [exec tool](https://docs.openclaw.ai/tools/exec),
  [plugins](https://docs.openclaw.ai/tools/plugin), [bundles](https://docs.openclaw.ai/plugins/bundles) (Claude-style
  hooks there are "detect-only", so the Claude Code hook can't be reused), [skills](https://docs.openclaw.ai/tools/skills),
  read 2026-12-18.

## The hook command

```
PYTHON -I -S -c "exec('...the loader...')" "STUDIO_LOCK_PY" TOOL-route studio-lock:setup
```

- `-I -S`: the project folder the agent works in can't plant a Python module, and no site packages load.
- The loader reads studio_lock.py, finds the route section between its two marker lines, runs only that, and calls
  `route_main`. It has no double quotes, `$`, backticks, `%`, `!` or line breaks, so one line works in sh, bash, Git
  Bash, cmd, PowerShell and Hermes's own command split (`shlex.split` off Windows, a Windows-safe split on Windows).
- It exits 0 in every case but one: inside Cursor (running Claude Code's hooks) it exits 1, which Cursor reads as
  "logged, the action proceeds". Exit 2, which several tools read as "block", never comes from it.
- Paths follow setup's rules (docs/SETUP.md): a Python path that still needs quotes on Windows gets no hook.

## Undo, in every case

`studio_lock setup --undo` (or `--undo --tool NAME`) takes out only Studio Lock's own text: hook entries whose command
is exactly one setup generates, the marked YAML lines, the `studio-lock` hook in Antigravity's file, and the plugin
and skill files when they are exactly what setup wrote. A file setup made from nothing is removed; a file that was
there before comes back byte for byte when nothing else changed in it, and otherwise keeps every change of yours.
Anything of Studio Lock's that someone edited is left in place, and undo says so. A file setup can't read is never
rewritten.
