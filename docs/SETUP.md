# Setting up AI agent tools for Studio Lock

`studio_lock setup` tells the AI agent tools on a computer about Studio Lock in one step, and `studio_lock setup
--undo` takes it back. This page says what it changes for each tool, where, and which official page says that the
tool reads that file.

## How to use it

The whole install is telling your AI agent "use Studio Lock". The agent runs setup, which prints every change it
makes and how to undo it:

```
python3 studio_lock.py setup                        # the tools found here; prints each diff, what changed, how to undo
python3 studio_lock.py setup --dry-run              # show the same diffs, write nothing
python3 studio_lock.py setup --tool claude --tool codex --project ~/code/my-app
python3 studio_lock.py setup --undo [--tool NAME]   # take it back (prints what it did; --dry-run works here too)
python3 studio_lock.py setup --no-service           # everything but the background service
```

Without `--tool`, setup works on the tools it finds: a documented settings folder exists, or the tool's program is
on PATH. It never opens a sign-in file to find out.

**Who says yes.** When an agent runs setup, the agent tool's own prompt for running that command is the person's
yes, so nobody has to type anything else. Setup then applies the changes and prints exactly what changed and how to
undo it. When a person runs setup by hand at a real terminal, it asks file by file (`--yes` skips those questions).
Undo may run from an agent too: it only takes out what Studio Lock itself put in, and prints what it did. Some things
stay the person's alone: loosening the mode, Break the glass, and pairing a phone. On the dashboard each asks with a
Studio Lock box on the person's own screen (Yes or No); as commands they ask for a typed word at the computer's own
terminal. The person can also undo setup from the dashboard ("Your rules and settings", then "Setup on this computer"),
after Yes in the box.

**What is shown.** Every change is shown as a diff first. Anything that looks like a key is hidden as `***` in what
is shown, by the same rules Studio Lock uses everywhere (job names, logs, the dashboard): every string under `env`,
`headers` or `apiKeyHelper` in a JSON file, and anywhere: named keys and tokens (also `?api_key=` and `&token=` in
URLs, `X-Auth:`-style headers, and the value after `--token`, `--api-key`, `--secret`, `--password` or `--otp`), the
word after an ALL_CAPS or snake_case name holding TOKEN, SECRET, PASSWORD, PASSPHRASE, KEY or CREDENTIAL even
without `=` (`setx DB_PASSWORD x`, `aws configure set aws_secret_access_key x`), `smbclient -U user%pw`,
`lftp -u user,pw`, `basic` followed by an encoded value, `sk-`, `ghp_`, `hf_`, `npm_` and similar prefixes, Google
`AIza` keys, JWTs, Slack webhooks and passwords in URLs. Lowercase prose stays readable ("the token limit"). A file reached through a link is shown as `PATH (link to REAL PATH)`. Before each write,
the file is read again; if it changed after its diff was shown, it is skipped with a note, never overwritten.

**What it writes.** Every edit adds Studio Lock's own text and leaves the rest of the file as it was: nothing else is
rewritten, re-spaced or reordered (a one-line JSON file stays one line; tabs, CRLF line endings and a byte order mark
stay). No copy of anyone's file is kept. Studio Lock's home gets `setup/manifest.json`, written under a lock, which
holds only hints: which tools share a file, whether setup made it (and the folders it made), and the file's hash
from before setup. Undo never takes a path, a change or a reason to delete from it.

**Undo.** Undo looks at the files themselves. For each file setup could have touched for the chosen tools (the same
paths setup computes; with `--project DIR`, that project's files too), it removes only Studio Lock's own text,
recognized by its exact shape: a hook whose command is exactly one setup generates (any build, any Python or
studio_lock.py path), a Markdown block whose text is exactly one of setup's templates, a skill or rules file that is
exactly a template. Nothing is ever put back from a record. Everything else in the file stays, in its order and its
formatting. If the result has the file's hash from before setup, undo says "put back exactly as it was before
setup"; otherwise "Studio Lock's text comes out; your other changes are kept". A file is deleted only if it is
exactly a Studio Lock template, or if the hints say setup made it and, once Studio Lock's text is cut, it holds exactly
what setup starts a new file from (`{}` and a line break for JSON, nothing for Markdown), and the record's own hash of
what setup last wrote is still the file's, and the file wasn't changed after the record says setup wrote it; otherwise
it stays, and undo names it; with
no record at all no file is ever deleted or emptied, only Studio Lock's own entries come out. A hint alone never
removes anything. A folder named for Studio Lock (`studio-lock`) goes once empty; a `skills` or `rules` folder goes
only if it is empty and the hints also say setup made it; any other folder stays, even one setup made (a tool's own
folder such as `~/.cursor`), and undo names the empty ones it leaves. Folders above a tool's own folder (such as
`~/.config` or `~/Documents`) are never removed. The background service's folder is treated the same way. Line breaks are taken back only
where setup added them: a line of yours is never joined to the next, and a file that had no final line break gets
none. JSON keys setup made (an event list, a `"hooks"` object) go once empty; one that was already there, even
empty, stays. If someone wrote inside Studio Lock's block or edited its skill file, that file is left as it is, with
a note. A shared skill stays while another tool still uses it. A target that can't be read (a folder where a file
belongs, no permission) is skipped with a note, and the other files go on. Records from earlier builds (December 16,
2026) give the same hints, so an upgraded setup still comes back exactly.

**A damaged record.** Every field of every hint must have its one shape (a list of tool names, a 64-digit hash,
...); any other is ignored, and setup and undo say that part of the record couldn't be read.

**Why a planted record can't do harm.** Because undo decides from content alone, a record written by anything else
(an agent could write Studio Lock's shared folder, where older builds kept the record) can at most change the wording
of undo's report: it can't make undo delete a file that holds anyone's text, cut anything but Studio Lock's own
entries, add anything, or remove a folder outside a tool's own folder. Once the private folder exists the record is
kept there (the move copies it in), so a hint planted in the shared folder isn't read at all: a rule the person wrote
that matches one of Studio Lock's own stays after undo.

**Which code the hooks run.** Hooks, instructions and the service name the Python and studio_lock.py that ran setup,
and setup prints them ("Every new agent session will run: ..."). For Python that is the path it was started by,
kept as it is: a shim such as `/opt/homebrew/bin/python3` or `/usr/bin/python3` survives a Python upgrade, where the
versioned file behind it may be removed. Only a project's venv is left behind: its links are followed one step at a
time to the first Python outside the venv (the Windows Store Python keeps its alias path; other Windows Pythons are
named by their real path). studio_lock.py is named by its real path. Setup stops if either is in a temporary folder,
or (off Windows) if the file or a folder above it (through a link too) belongs to another user (not this user or
root) or can be changed by anyone (world-writable without the sticky bit), and says in words what the agent should
do by itself: copy studio_lock.py to a folder only you can write, such as `~/studio-lock`, and run setup from there,
or use another Python. A ready command line is added only when the path is plain (letters, digits and `_ . / ~ + -`,
quoted with shlex); a refused path is never put into a command. A dry run shows the same refusal. A path holding a control or format character (a line break, U+2028, a right-to-left override, a
zero-width space), a straight or curly quote, `$`, a backtick, `!` or `%` is never written into a command or an
agent's instructions: the instructions then say `python3 /path/to/studio_lock.py`, and no hooks are added.

**Upgrades.** When a newer Studio Lock, or a studio_lock.py moved elsewhere, finds Studio Lock's own text that differs
from what it would write now (a hook command, the block, a skill or rules file), it replaces that text where it
stands and says so in the diff. Text someone edited is left alone, with a note.

**Shortcuts.** Setup also adds shortcuts for this user, with no administrator and with Studio Lock's own icon (drawn from
the logo's shapes and kept in the private folder, or inside the app on a Mac): "Studio Lock" opens the dashboard (no
window stays open), "Studio Lock bench" runs the bench, and "Studio Lock reorder" opens a page at the line, where "Let me reorder" asks you with a
Studio Lock box on your screen (on a computer with no desktop session it is the reorder console, where you type the
two words its page shows; see DASHBOARD.md). On Windows they go in your Start menu, on macOS in
~/Applications, on Linux in your applications menu. "Studio Lock" also goes on your desktop: on Windows where the system
says the desktop is (OneDrive may have moved it), on Linux where `user-dirs.dirs` says; with no desktop folder there is
none. Some Linux desktops ask you to allow starting it once. The dashboard shows both and adds or removes them ("Setup
on this computer"). `--no-service` skips them as well; `setup --undo` removes each
one only if it is still exactly Studio Lock's.

**Background service.** Setup also installs Studio Lock's background service for this user (the memory guard, the
queue runner, integrations), with the same real Python and studio_lock.py paths and the same path checks as the
hooks: a Scheduled Task at logon on Windows, a LaunchAgent on macOS, a systemd user service on Linux. It says so in
its summary ("Background service: installed, runs PYTHON SCRIPT at login"), brings an older Studio Lock service
definition up to date, and leaves a definition that isn't exactly Studio Lock's alone. Before writing one, it checks
every value that goes into it (Python, studio_lock.py, Studio Lock's home, the service's settings file): none may hold
a line break, a control or format character, a quote, `$`, a backtick, `!` or `%`, and Studio Lock's home
(`STUDIO_LOCK_HOME`, if set) must not be in a temporary folder, belong to another user or be changeable by anyone.
In a systemd unit `$` is also written as `$$`. On Windows the task as the system holds it (`schtasks /Query /XML`) is
judged by its one action (program and arguments), not the copy beside Studio Lock's files, because Task Scheduler
rewrites the XML it stores. A task counts as not registered only when a full list of tasks (`schtasks /Query /FO
CSV`) comes back without it; a timeout or an access error leaves things as they are, with a note. On Linux without a
service manager (a container, WSL without systemd), setup leaves the service out and says why. `setup --undo` (for all tools) removes the service only if its definition is exactly
Studio Lock's, with the folders setup made for it. `--no-service` skips it either way. `studio_lock service install`
may also be run by an agent, under the same checks; `service install` and `service uninstall` both refuse to replace
or remove a definition that isn't Studio Lock's.

**Markers.** Hook commands carry `studio-lock:setup` as an argument. Markdown blocks sit between
`<!-- studio-lock:setup begin ... -->` and `<!-- studio-lock:setup end -->`. Skill files carry
`managed-by: studio-lock:setup` in their metadata, and rules files carry a marker comment.

## The hooks, and why they never stop work for good

Hooks are added where a tool documents a hook that runs before a shell command, or one that reports state without
deciding anything. The route hook is described in full in [docs/HOOKS.md](HOOKS.md):

| Tool | Event | What Studio Lock's hook does |
|---|---|---|
| Claude Code | `PreToolUse` (matcher `Bash`), timeout 5 s | The route hook: a heavy command (a build, test suite, render or local AI model) that doesn't already go through Studio Lock comes back as `studio_lock run -- <command>` (`updatedInput`, with no `permissionDecision`, so the person's permission rules and prompts still apply), with a short note for the agent. Only a command it is sure of is rewritten (one simple command, or `cd DIR && ` and one); everything else, light commands, pipes and chains included, runs exactly as written. It never stops a command. |
| Claude Code | `SessionEnd`, timeout 1 s | Starts, as a detached process, the usual tidy-up: clears bookings whose processes are gone and places in line whose runners died (as any Studio Lock command does). It stops nothing, and the hook itself returns in about 45 ms. |
| Codex | `PreToolUse` (matcher `^Bash$`), `SessionEnd` | The same (Codex takes a rewrite only with `permissionDecision: "allow"`). Codex runs a new or changed hook only after the person reviews it in `/hooks`. |
| Antigravity | `PreToolUse` (matcher `^run_command$`) in `~/.gemini/config/hooks.json`, timeout 5 s | The route hook, answering with `overwrite` (`CommandLine`) and no decision. |
| Hermes | `pre_tool_call` (matcher `^terminal$`) in `~/.hermes/config.yaml`, timeout 10 s | The route hook, answering `{"action": "modify"}`; only for Hermes's local terminal backend. Hermes asks the person once before it runs a new shell hook. |
| OpenClaw | `before_tool_call` (matcher `exec`) in a plugin setup writes to `~/.openclaw/studio-lock` | The route hook, for commands that run on this computer's Gateway. The person links and enables the plugin: Link on the dashboard, or `openclaw plugins install --link` and `openclaw plugins enable studio-lock`. |
| Cursor | `sessionStart`, timeout 5 s | Returns `additional_context` with the short guide (Cursor keeps user rules in its settings, not in a file). |
| Claude Code, Codex, Cursor | agent state events (below), timeout 2 s or less | Writes the session's state (working, needs you, done, ended) and prints nothing, without loading studio_lock.py. Left out with `--no-agent-state`. |

Every hook is fail-open:
- The hook command is `PYTHON -I -c "CODE" "STUDIO_LOCK_PY" EVENT studio-lock:setup`. CODE is a short loader with
  no double quotes or line breaks of its own. It loads studio_lock.py through Python's import system and calls its
  `hook_main`. If studio_lock.py is missing, older (no `hook_main`; Studio Lock 3 and earlier v4 builds exit 2 on an
  unknown command), half-written or broken, or anything else goes wrong inside Python, the loader exits 0 and prints
  nothing, with no traceback. The one exception is the Cursor case below, where `hook_main` exits 1. Exit 2, which Claude Code,
  Codex and Cursor read as "block", never comes from Studio Lock. `-I` keeps the project folder the agent works in from
  planting a Python module.
- If Python itself is gone, the shell answers 127 (sh, bash) or 9009 (cmd), which these tools treat as a failed hook
  that doesn't block.
- The loader writes no compiled copy (`sys.dont_write_bytecode`), so nothing appears beside studio_lock.py; each
  hook compiles the file (about 0.2 seconds), well within the timeouts.
- `hook_main` waits at most 2 seconds for its input and catches every error.
- The agent state hooks use a smaller loader of their own ("Agent state" below) that doesn't load studio_lock.py.
- The route hook's command is `PYTHON -I -S -c "CODE" "STUDIO_LOCK_PY" TOOL-route studio-lock:setup`. Its loader reads
  studio_lock.py and runs only the route section of it (about 0.05 seconds for a light command), and the same command
  works for every later version, so Codex and Hermes never ask the person to trust it again. Missing, older or broken
  studio_lock.py: exit 0, nothing printed. Setup replaces an earlier setup's `claude-pre-tool-use` or
  `codex-pre-tool-use` entry with it where it stands.
- Python's path goes without quotes only when it holds just letters, digits and `_ . / : ~ + -` (on Windows, its short
  8.3 form is tried first), and then the same line runs in sh, bash, dash, Git Bash, cmd and PowerShell. Off Windows,
  any other path (a space, an apostrophe, a parenthesis, `&`, `;`, `|`, `<`, `*`, a backslash) is put in double
  quotes, which sh, bash and dash read correctly. On Windows such a path gets no hooks at all (setup says so), since
  cmd strips a leading quote and PowerShell can't start a quoted program name.
- Cursor also runs the hooks in `~/.claude/settings.json` (its "third-party hooks", on by default). There, Studio
  Lock's Claude Code `PreToolUse` hook exits 1. Cursor documents that as "logged, and the action proceeds"; Cursor
  doesn't document what an empty or Claude-shaped answer does, and an unexpected answer can block.
- Hooks are only ever written at the user level. A project's `.claude/settings.json` is also read by Copilot CLI,
  whose `preToolUse` command hooks deny the tool call when the hook crashes (for example, when Python is missing).
- No hook for Copilot CLI (its `preToolUse` fails closed), OpenCode (its hooks are JavaScript plugins), Cline or Amp.
  Instructions and skills cover them (instructions only: the agent may still forget).

## Agent state: working, needs you, done, ended

Setup also adds hooks that tell Studio Lock which AI agent sessions are active on this computer and the state of each.
`studio_lock agents` (or `agents --json`), the report's `agents` field (DASHBOARD.md), the dashboard's Agents card and
the B7 Launcher on a phone (through the Phone link) show it. Setup's output says so in one line ("Share agent state
with Studio Lock (working, waiting, done; never what you or the agent wrote)"), and its diff shows every entry first.
`setup --no-agent-state` sets up everything else without them, and takes out state hooks an earlier setup added
(as undo cuts them: everyone else's entries and formatting stay, and an event list goes only if setup made it);
`setup --undo` removes them like every other marked entry. Each run brings Studio Lock's own entries to exactly what
that run wants and says what it took out.

| State | Shown as | Means |
|---|---|---|
| `working` | Working | A prompt was sent or a tool is about to run. |
| `waiting` | Needs you: question or permission | A permission question or an MCP form waits for the person (Claude Code only). |
| `done` | Done, ready for you | The turn finished, failed on an API error, or was interrupted. |
| `ended` | Ended | The session closed (shown for 15 minutes). |

**What is kept, and what never is.** Each hook gets the tool's JSON on standard input. Studio Lock takes three things
from it: the session id, the working folder, and (Cursor, which sends no working folder on these events) the first
workspace folder. The event itself comes from the hook entry, not from the input. It keeps a hash of the session id,
never the id, and the folder's last name in the owner label the report already uses (`claude@my-app`). The prompt,
chat text, tool input and output, transcript path, model, email and everything else in the input are discarded
without being written or logged. It never reads sign-in files, keys or model traffic, uses no network and opens no
port. Each session is one small file in `STUDIO_LOCK_HOME/agents/` (folder 0700, files 0600, replaced in one step,
never written by two sessions, so hooks never wait for each other or for the board). There is no history of sessions.

**Dropping out.** A session drops out after 6 hours without an event, 15 minutes after it ended, or, on Linux, as soon
as its agent's process is gone: the hook walks up past shells to its first parent and keeps that process's id only if
its name looks like an agent (`claude`, `node`, `codex`, `cursor`, `cursor-agent`, `bun`, `deno`). Anything else, and
Windows and macOS (no cheap check), fall back to the 6 hours.

**A loader of their own: fast, and independent of studio_lock.py.** A state hook runs
`PYTHON -I -S -c CODE STUDIO_LOCK_HOME EVENT studio-lock:setup SECONDS`, where CODE is about 5 KB of plain Python kept
in studio_lock.py (`AGENT_STATE_SRC` and `AGENT_STATE_RUN`; Studio Lock runs the same `record` code itself). It
doesn't load studio_lock.py, so it takes about 20 ms on Linux and keeps working while that file is missing, broken or
being replaced. If Studio Lock's home folder is gone, it writes nothing. It reads the input whole (up to 8 MB is
parsed; the rest is read and dropped, so the tool never gets a broken pipe, and the session id and folder are taken
from the start of an input too large to parse). It prints nothing (Claude Code and Codex add a `UserPromptSubmit`
hook's output to the conversation), never returns a decision, and exits 0 by SECONDS, the last argument (0.3 s under
the tool's timeout of 2 s, 1 s for session end and Codex's `Interrupt`), even when its input never closes. A Python
that is itself gone, or something that ends the process from outside, is the shell's failure, which these tools treat
as non-blocking. Inside Cursor, which also runs the hooks in `~/.claude/settings.json`, the Claude Code state hooks
exit 1 ("logged, and the action proceeds") and write nothing, so a Cursor session isn't counted twice. The command
line holds no double quote, `$`, backtick, `%`, `!` or backslash, and its paths are quoted like the other hooks'.
The hook and the report never follow a link or wait on a pipe planted in Studio Lock's home: `agents` must be a real
folder, not a link or (on Windows) a junction or other reparse point; otherwise the hook writes nothing and changes no
permissions. On Mac and Linux the folder is opened once without following links, and every file in it is opened,
replaced and removed through that open folder, so swapping the folder for a link after the check changes nothing.
Each session file is opened without following links and without blocking, must be a regular file, and is read only
up to 4 KB. Anything else is skipped. A hook's leftover temporary file over a minute old is removed by the next
report. A session "seen" more than 5 minutes in the future is dropped. Owner labels lose
control and format characters (Unicode Cc and Cf: line breaks, bidi overrides, zero-width marks) wherever they are
made or shown.

**Claude Code's version decides some events.** Claude Code before 2.1.101 ignores a whole `~/.claude/settings.json`
(the person's permission rules included) when it names a hook event it doesn't know, and versions up to 2.1.331 open
a dialog at start for one. The same file is read by IDE extensions and Agent SDK programs, which may bundle a Claude
Code older than the `claude` on PATH; setup can't see those versions. So setup decides conservatively: it asks
`claude --version` and writes:

| Event | Only for Claude Code | Changelog |
|---|---|---|
| `Notification` with matchers | 2.0.37 or newer | 2.0.37: "Added matcher values for Notification hook events" |
| `StopFailure` | 2.1.101 or newer (the event came in 2.1.78) | 2.1.78: "Added `StopFailure` hook event"; 2.1.101: "an unrecognized hook event name in `settings.json` no longer causes the entire file to be ignored" |
| `Interrupt` | 2.1.335 or newer | 2.1.335: "Added an `Interrupt` hook event"; 2.1.332 notes that older versions open "a dialog at start" for an event they don't know |

Setup asks every `claude` program on PATH (one per absolute folder, never a relative one or the current folder: the
one a shell would run there; on Windows only `claude.exe` and `claude.cmd` count, in PATHEXT order, the same rule the
agent id uses for the running agent, so the `claude`, `claude.cmd` and `claude.ps1` that one npm install puts side by
side count once), each within 8 seconds (a hung one is ended with its children), and goes by the lowest version they
say. When `claude` isn't on PATH, any of them doesn't say its version, or there are more than 8, all three are left
out (no "needs you" state, and an interrupted or failed turn shows working until the next event), and setup says so in
one line. Running setup again after updating Claude Code adds them, and running it with an older Claude Code takes out
what that version doesn't know, so the file and the note always agree. The manifest records the version and what was
left out; undo doesn't depend on it. If an IDE extension or SDK program on this computer runs an older Claude Code
that isn't on PATH, put that version's folder on PATH while running setup, so the lowest version counts. Source: the
Claude Code changelog, [github.com/anthropics/claude-code/blob/main/CHANGELOG.md](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md), checked 2026-12-16. Codex's hooks page doesn't say what Codex does with an event it doesn't
know; every Codex event setup writes is on that page today.

| Tool | Event (matcher) | State | Source (checked 2026-12-16) |
|---|---|---|---|
| Claude Code | `UserPromptSubmit` | working | [code.claude.com/docs/en/hooks](https://code.claude.com/docs/en/hooks) |
| Claude Code | `PreToolUse` (`*`, every tool) | working | same |
| Claude Code | `Notification` (`permission_prompt\|elicitation_dialog\|elicitation_url_dialog`) | waiting | same: the matcher is the notification type, so the hook never reads the message |
| Claude Code | `Stop` | done | same |
| Claude Code | `StopFailure` (a turn ended by an API error; runs instead of `Stop`) | done | same |
| Claude Code | `Interrupt` (`Esc`; `Stop` doesn't run then) | done | same |
| Claude Code | `SessionEnd` | ended | same |
| Codex | `UserPromptSubmit` | working | [learn.chatgpt.com/docs/hooks](https://learn.chatgpt.com/docs/hooks.md) |
| Codex | `PreToolUse` (`*`) | working | same |
| Codex | `Stop` | done | same |
| Codex | `Interrupt` | done | same |
| Codex | `SessionEnd` (also after 30 idle minutes outside a client) | ended | same |
| Cursor | `beforeSubmitPrompt` | working | [docs.grok.com/build/agents-window/hooks](https://docs.grok.com/build/agents-window/hooks.md) (cursor.com/docs/hooks redirects there) |
| Cursor | `stop` | done | same |
| Cursor | `sessionEnd` | ended | same |

Notes on each:
- **Claude Code** sends `permission_prompt` after a permission question has waited about six seconds, so a session
  shows working for those seconds first. `idle_prompt` (sent about 60 seconds after a turn finished) isn't hooked:
  it would only say again that the turn is done. Once the person approves, the session shows "needs you" until its
  next event (the next tool call, or the end of the turn): Claude Code has no event for "approved", and
  `PostToolUse` would come only after the approved tool finished. `PermissionRequest` isn't used: it is a decision
  event.
- The route hook's `PreToolUse` entry stays as it is (only `Bash`); the state hook is a second
  entry, for every tool (`*`), so `--no-agent-state` and undo handle it on its own and the `Bash` entry keeps its
  exact text.
- **Codex can't report "needs you".** Its only event for an approval is `PermissionRequest`, a decision hook whose
  page doesn't say what a failing hook does, and it has no notification event. A Codex session shows working until
  its turn ends. Codex runs new hooks only after the person reviews them in `/hooks`.
- **Cursor can't report "needs you"** (no such event). Its `preToolUse` isn't used: it is a permission hook, and its
  page doesn't say whether an empty answer counts as invalid, which blocks.
- **Not supported yet:** Copilot CLI, Antigravity (its hooks return only decisions), OpenCode (its hooks are
  JavaScript plugins), Cline and Amp. Their hooks haven't been checked for these events, so setup adds none; they
  still get the skill and instructions, and their sessions simply don't appear under agents.

**Folder names.** Owner labels show a folder's last name (in the report, the dashboard and on a phone). To show
something else, add `"owner_aliases": {"secret-client": "client-a"}` to `config.json` (folder names in any letter
case). Aliases are a display convenience, not a guarantee that a folder's name never appears. Studio Lock keeps and
decides everything with the real names (the history, the board, fair-share numbers, tickets and the audit log keep
them, and ownership, cancel, `release --owner` and every permission check use them), and puts the alias in exactly
once, as a thing is shown or exported. What aliases cover: every owner and project Studio Lock shows or exports
(status, `agents`, `ticket list` and `ticket status`, the report, the dashboard and its history and recent decisions,
a phone, the MCP tools, `history`, `metrics` by owner or project and `export`, where folders that share one alias are
added together, `sweep`, `revert-check`, break-glass messages, desktop notifications and the questions Studio Lock
asks the person), and Studio Lock's own sentences about them (why a job waits, who signed something out, who was moved
ahead, why a job was paused), where an aliased folder is changed when it names an owner: agent@folder or the folder as
a whole word. What they don't cover: file paths (a job's folder, and the paths in the leftover, sweep and disk
reports), and anything that is the job's own: its name, its command and its output, including the job's lines in
`ticket log` (Studio Lock's own lines there are covered). Text in quotes in a sentence is a job's name or a command
and is left as it is. Off until set.

No MCP server is needed, and setup never adds one: agents run jobs from their own shell, inside their sandbox. A local
MCP server runs outside an agent's sandbox (Claude Code's sandboxing page says so), so a job started through Studio
Lock's `mcp` tools would run unsandboxed. MCP settings files also often hold other servers' tokens.

## What setup writes for each tool

User level is the default. `--project DIR` also adds the project's files (last table).

| Tool | File (user level) | Mechanism | OS paths | Source | Checked |
|---|---|---|---|---|---|
| Claude Code | `~/.claude/skills/studio-lock/SKILL.md` | skill (made) | `~` is HOME, or the user profile on Windows | [code.claude.com/docs/en/skills](https://code.claude.com/docs/en/skills) | 2026-12-16 |
| Claude Code | `~/.claude/settings.json` | hooks (marked entries) | same | [code.claude.com/docs/en/hooks](https://code.claude.com/docs/en/hooks) | 2026-12-16 |
| Claude Code | `~/.claude/settings.json` | the shared folder in `sandbox.filesystem.allowWrite` (not on native Windows) | same | [code.claude.com/docs/en/sandbox-setup](https://code.claude.com/docs/en/sandbox-setup.md), [sandboxing](https://code.claude.com/docs/en/sandboxing.md) | 2026-12-17 |
| Codex | `~/.agents/skills/studio-lock/SKILL.md` | skill (made, shared) | same | [learn.chatgpt.com/docs/build-skills](https://learn.chatgpt.com/docs/build-skills.md) | 2026-12-16 |
| Codex | `$CODEX_HOME/AGENTS.md` (`AGENTS.override.md` if that is in use) | marked block | `~/.codex` by default | [learn.chatgpt.com/docs/agent-configuration/agents-md](https://learn.chatgpt.com/docs/agent-configuration/agents-md.md) | 2026-12-16 |
| Codex | `$CODEX_HOME/config.toml` | the shared folder in the sandbox's writable folders (below) | `~/.codex` by default | [config reference](https://learn.chatgpt.com/docs/config-file/config-reference.md), [permissions](https://learn.chatgpt.com/docs/permissions.md) | 2026-12-17 |
| Codex | `$CODEX_HOME/hooks.json` (skipped if `config.toml` has a `[hooks]` table) | hooks (marked entries) | `~/.codex`, `%USERPROFILE%\.codex` | [learn.chatgpt.com/docs/hooks](https://learn.chatgpt.com/docs/hooks.md) | 2026-12-16 |
| Antigravity | `~/.gemini/config/rules/studio-lock.md` (`trigger: always_on`) | rules file (made) | `%USERPROFILE%\.gemini\config` on Windows | [antigravity.google/docs/customization-discovery](https://antigravity.google/docs/customization-discovery/), [rules](https://www.antigravity.google/docs/ide/rules) | 2026-12-16 |
| Antigravity | `~/.agents/skills/studio-lock/SKILL.md` | skill (shared) | same | [antigravity.google/docs/customization-discovery](https://antigravity.google/docs/customization-discovery/) | 2026-12-16 |
| Antigravity | `~/.gemini/config/hooks.json` | route hook (a hook named `studio-lock`) | `%USERPROFILE%\.gemini\config` on Windows | [antigravity.google/docs/hooks](https://antigravity.google/docs/hooks) | 2026-12-18 |
| Cursor | `~/.agents/skills/studio-lock/SKILL.md` | skill (shared) | same | [cursor.com/docs/skills](https://docs.grok.com/build/agents-window/skills.md) (cursor.com now redirects there) | 2026-12-16 |
| Cursor | `~/.cursor/hooks.json` | `sessionStart` hook (marked entry) | same | [cursor.com/docs/hooks](https://docs.grok.com/build/agents-window/hooks.md), [third-party hooks](https://docs.grok.com/build/agents-window/reference/third-party-hooks.md) | 2026-12-16 |
| Copilot CLI | `$COPILOT_HOME/copilot-instructions.md` | marked block | `~/.copilot` by default | [docs.github.com: add custom instructions](https://docs.github.com/en/copilot/how-tos/copilot-cli/customize-copilot/add-custom-instructions) | 2026-12-16 |
| Copilot CLI | `~/.agents/skills/studio-lock/SKILL.md` | skill (shared) | same | [docs.github.com: customization cheat sheet](https://docs.github.com/en/copilot/reference/customization-cheat-sheet) | 2026-12-16 |
| OpenCode | `~/.config/opencode/AGENTS.md` (not made if it is missing while `~/.claude/CLAUDE.md` exists, since OpenCode reads that file only then) | marked block | `~/.config/opencode` | [opencode.ai/docs/rules](https://opencode.ai/docs/rules/) | 2026-12-16 |
| OpenCode | `~/.agents/skills/studio-lock/SKILL.md` | skill (shared) | same | [opencode.ai/docs/skills](https://opencode.ai/docs/skills/) | 2026-12-16 |
| Cline | `~/.cline/skills/studio-lock/SKILL.md` | skill (made) | `C:\Users\NAME\.cline\skills` on Windows | [docs.cline.bot/customization/skills](https://docs.cline.bot/customization/skills.md) | 2026-12-16 |
| Cline | `~/Documents/Cline/Rules/studio-lock.md` | rules file (made) | `Documents\Cline\Rules` on Windows | [docs.cline.bot/customization/cline-rules](https://docs.cline.bot/customization/cline-rules.md) | 2026-12-16 |
| Amp | `~/.config/amp/AGENTS.md` | marked block | `$HOME/.config/amp` | [ampcode.com/docs/customize/agents-md](https://ampcode.com/docs/customize/agents-md) | 2026-12-16 |
| Amp | `~/.agents/skills/studio-lock/SKILL.md` | skill (shared) | same | [ampcode.com/manual/agent-skills](https://ampcode.com/manual/agent-skills.md) | 2026-12-16 |
| OpenClaw | `~/.openclaw/skills/studio-lock/SKILL.md` | skill (made; instructions only) | `$OPENCLAW_STATE_DIR` if set | [docs.openclaw.ai/tools/skills](https://docs.openclaw.ai/tools/skills.md) | 2026-12-18 |
| OpenClaw | `~/.openclaw/studio-lock/` (`package.json`, `openclaw.plugin.json`, `index.ts`) | route hook plugin (made; the person links and enables it) | same | [docs.openclaw.ai/plugins/hooks](https://docs.openclaw.ai/plugins/hooks.md), [tool policy](https://docs.openclaw.ai/plugins/hooks/tool-policy.md) | 2026-12-18 |
| Hermes | `~/.hermes/skills/studio-lock/SKILL.md` | skill (made; instructions only) | `$HERMES_HOME` if set | [hermes-agent.nousresearch.com: skills](https://hermes-agent.nousresearch.com/docs/user-guide/features/skills) | 2026-12-18 |
| Hermes | `~/.hermes/config.yaml` | route hook (marked lines under `hooks: pre_tool_call:`) | same | [hermes-agent.nousresearch.com: hooks](https://hermes-agent.nousresearch.com/docs/user-guide/features/hooks) | 2026-12-18 |

A shared file (`~/.agents/skills/studio-lock/SKILL.md`) is removed only when the last tool that uses it is undone.

| `--project DIR` | Read by | Mechanism |
|---|---|---|
| `DIR/AGENTS.md` (not made if the folder has `CLAUDE.md` or `AGENT.md` but no `AGENTS.md`, since Amp and OpenCode read those only without one) | Codex, Antigravity, Cursor, Copilot CLI, OpenCode, Cline, Amp | marked block |
| `DIR/.agents/skills/studio-lock/SKILL.md` | Codex, Antigravity, Cursor, Copilot CLI, OpenCode, Amp | skill (made) |
| `DIR/.claude/skills/studio-lock/SKILL.md` (with Claude Code or Cline) | Claude Code, Cline, Copilot CLI, OpenCode, Amp | skill (made) |

The skill follows the open Agent Skills format ([agentskills.io/specification](https://agentskills.io/specification)):
a folder named `studio-lock` with `SKILL.md`, and frontmatter `name`, `description`, `license` and `metadata`. The
repository's copy is `skills/studio-lock/SKILL.md`, and the block's template is `docs/AGENTS-block.md`. Setup writes
the same text with this computer's own Python and studio_lock.py paths filled in.

## Agents' sandboxes and the private folder

Codex runs an agent's commands in a sandbox that may write only the workspace and the folders its config allows.
Claude Code's optional Bash sandbox (off by default; macOS, Linux and WSL2) allows writes only in the start folder and
a temporary folder. Studio Lock books by writing its board, so setup adds Studio Lock's **shared folder** to both,
and nothing else: never `sandbox_mode`, the approval policy, `default_permissions`, `danger-full-access` or any other
key. Studio Lock never runs an agent's command outside the agent's own shell: the agent's shell runs every job, and the
background service only decides turns (it writes a ticket's "go" file; the ticket's runner, started inside the
sandbox, runs the command). Under WSL the booking step may go to the Windows side (WSL interop) so both share one
board; it books and releases only (`STUDIO_LOCK_WSL_FORWARD=0` turns it off). A sandbox is not a security boundary
(Claude Code's sandboxing page: "Bash sandboxing isn't a security boundary"; its Read, Edit and Write tools, hooks,
MCP servers and unsandboxed retries run outside it), so the rules below keep the person's files out of reach of
those too where a tool lets setup say so.

**The shared folder** is Studio Lock's home (`~/.studio-lock`, or `STUDIO_LOCK_HOME`) plus the folders of the board,
the history, the config and the kit's owner file when those are set elsewhere (the B7 kit's `C:\B7Dev`). It holds
the board, tickets, history, job output, the guard's state and caches: what every agent writes anyway.

**The private folder** is the board's folder with `-private` added, beside it (`~/.studio-lock-private`); when the
board's folder sits directly on a drive (the kit's `C:\B7Dev`) it is in this user's Local AppData instead (below). It
holds the person's own files: `person.key`, `priorities.json`, `lockdown.json`, `phones.json`, the remembered kit
owner file, the audit log, `mode.json`, the person's `config.json` and `catalog.json`, the guard's allow list, the
dashboard's settings, the service's settings and Windows task file, setup's record (`setup/manifest.json`), and the
compiled copy of studio_lock.py that the service loads (it runs outside every sandbox). No sandbox may write it. It is found from the board's place, so an agent can't pick a private
folder of its own for the same board. The first Studio Lock process that can make it builds it under a temporary name,
copies the person's files in, renames it into place in one step and then removes the old copies; until then, the
files are read where an older Studio Lock kept them. `mode.json` in the shared folder stays, and like the kit's owner
file it counts only when it is stricter, so an agent can still ask for less (`mode using`, `paused`) but never for
more. An audit line written from inside a sandbox goes to `audit.jsonl` beside the board. A person-only command run
inside a sandbox (`phone off`, for example) says that it can't write the person's file and changes nothing.

**The private folder's own safety.** It is made for this user alone: 0700, or on Windows with a protected access list
(this user, SYSTEM, Administrators; nothing inherited). When the board's folder sits directly on a drive (the kit's
`C:\B7Dev`, where every signed-in user may make folders), it is in this user's profile instead: `Local
AppData\Studio Lock\private\B7Dev-<8 hex of the board's folder>`, still found from the board's place. Every use checks
it: a link or junction, another owner, or write access for anyone else stops every command that depends on the
person's files, with words saying so; it is never quietly replaced by the shared folder. The move checks each old copy
is still exactly what it copied before removing it, turns the guard's allow flags on the board into
`guard-allow.json`, and removes the old compiled copy (`<home>/pycache`), which an older boot line would load outside
every sandbox. Setup adds no folder to a sandbox when the private folder sits inside a Codex project or the folder
setup runs in (other than the home folder), and on Windows, when the board's folder sits on a drive and Windows
doesn't say where Local AppData is, nothing falls back to a folder on the drive: commands that need the person's files
say so and stop.

**Nothing in the shared folder is written through a link.** An agent may turn `history.jsonl`, a ticket's log or
`tickets/` itself into a link to a file outside (`~/.bashrc`). Whole files are written to a new temporary file and
renamed into place (a rename replaces a link, never its target); appends open with `O_NOFOLLOW` (Windows: no reparse
point, the same file before and after opening) onto a regular file with one name; and no folder on the way down from
a shared root may be a link or a junction. A write that would follow one is refused (a log line is just dropped).

**What agents may still write only tightens.** The shared config.json may make the computer look smaller, keep more for
the person and add sheets that must be free (`legacy_pc_sheet`, a resource's `legacy_sheet`), and every other limit
moves only the stricter way from the person's value (or the default): fewer `encoders` at once, a larger
`disk_floor_gb`, a later `stuck_minutes`, a sooner `leftover_idle_minutes`, a shorter `ticket_wait_seconds`, `width`
on; for a device or tool it may add one, mark it as using the graphics card and add words that find its processes,
never take a mark or a word away. The values that loosen come only from `config.json` in the private folder (the
move copies yours there). The catalog (`catalog.json`) is
read only from the private folder. The service takes its settings file only from the private folder of the board it
names, and keeps its memory guard's pace and state (the pressure count, job sizes, the jobs it paused) in its own
memory, so `guard.json`, `paused.json` or a lock in the shared folder are only hints to it.

**Older builds.** A Studio Lock 4 build from before the private folder reads the person's files from the shared folder.
Setup adds nothing to a sandbox while one could run: an installed service whose definition differs from today's, a
running process of such a build that uses this board (a dashboard, a service), a history row such a build wrote in
the last day before the private folder was made (setup says to wait until a day after that row), or an old compiled
copy that can't be removed. Rows written after the private folder was made don't count: an agent may write the
history, and a build that is still running shows as a process. It says what to finish first; run setup again
afterward.

Setup makes the private folder before it adds anything to a sandbox, and refuses (with a note, adding nothing) when
the shared folder would be the home folder or a drive, or would hold the private folder, studio_lock.py, the Python
that runs it, an agent tool's settings folder, the service's definition or a folder on PATH: a sandboxed agent could
then change what runs outside its sandbox (Claude Code's sandboxing page warns about PATH and shell startup files).
It also refuses while studio_lock.py or its Python sits in a git work tree, a Codex workspace (`[projects."..."]` in
its config) or the folder setup runs in: copy it to a folder outside every project.

### Codex

Setup reads `$CODEX_HOME/config.toml` (`~/.codex/config.toml`) and adds the shared folder in the style it uses:

- The older settings (`sandbox_mode` anywhere, or neither style set): the folder goes into
  `[sandbox_workspace_write] writable_roots`, "additional writable roots when `sandbox_mode = "workspace-write"`"
  (config reference). An existing list gets the folder at its end; a table without the key gets a marked
  `writable_roots = [...]` line; a config without the table (or no file at all) gets a marked table at its end.
- Permission profiles (`default_permissions = "NAME"`, no `sandbox_mode`; the permissions page says the two don't
  combine): the folder goes under `[permissions.NAME.filesystem]` as `"FOLDER" = "write"` (the page's migration
  guidance adds "only the extra temp or cache paths the workflow needs"; `workspace_roots` would make it a workspace
  root, with every `:workspace_roots` rule). A folder the profile already lists (even as `read` or `deny`) is left as
  the person set it.
- A built-in profile (`:workspace`, `:read-only`) is never changed; setup says how to make a profile that extends it.
  `:danger-full-access` needs nothing.
- Dotted keys, inline tables or a list that isn't plain paths get words, not an edit, and so does a
  `default_permissions` profile that isn't defined in the file. With `sandbox_mode = "read-only"` (nothing may be
  written) or `"danger-full-access"` (everything may) nothing is added.

Lines setup writes end with `# studio-lock:setup: ...`; a folder put into an existing list is noted in the hints. Undo
cuts exactly those bytes (a marked table goes only while every key under it is setup's, with the blank line setup put
before it); comments, CRLF line endings and everything else stay byte for byte, and a config setup made is removed.
Undo takes a folder out of a list only when the hints say setup added it there and it is one of Studio Lock's shared
folders now; a folder the person listed before setup stays, and a hint alone never takes anything out.

### Claude Code

Setup adds the shared folder to `sandbox.filesystem.allowWrite` in `~/.claude/settings.json`, the key Claude Code's
sandbox setup page documents for letting sandboxed commands write a folder outside the project (for example, a
tool's cache). It makes the folder first (the page says to create each folder before listing it on Linux and WSL2).
It also adds the private folder and the folders holding studio_lock.py and its Python to
`sandbox.filesystem.denyWrite` and to `permissions.deny` rules `Edit(//<folder>/**)`, which keep Claude Code's Edit,
Write and NotebookEdit tools out of them (absolute paths are written `//path`; on Windows `//c/...`), and
`person.key` to `sandbox.filesystem.denyRead`. Only that file is hidden from reads: Studio Lock inside the sandbox
must still read the mode, the lockdown and the person's settings, which it then trusts without the key because no
sandbox can write that folder (hiding the whole folder would make every sandboxed command see no lockdown and no
mode, which loosens). The keys are from the [settings reference](https://code.claude.com/docs/en/settings-reference.md)
and [permissions](https://code.claude.com/docs/en/permissions.md) pages (checked 2026-12-17). It changes nothing else
(it never turns the sandbox on or off). Undo cuts exactly those values when they are still Studio Lock's own. On
native Windows only the deny rule is added: Claude Code's sandbox runs only on macOS, Linux and WSL2. Hooks run
outside the sandbox, as before.

### Windows: Codex's elevated sandbox (not verified)

Codex's Windows sandbox has three modes: MXC (the default, no extra accounts), `elevated` ("dedicated lower-privilege
sandbox users") and `unelevated` (a restricted token of your own user). With `windows.sandbox = "elevated"`, setup
adds the folder as usual and adds a note: Codex's pages don't say whether that separate user may write the folders in
`writable_roots`, or which home folder it sees, so Studio Lock inside Codex may not reach the same board. If
`studio_lock status` inside Codex shows none of the jobs other agents run, use MXC or `unelevated`. A booking whose
process belongs to another user is never taken for gone (Windows says "access denied", which counts as running), so
the worst case is a booking kept until its time runs out. Only tests with stand-ins cover this.

### The check after setup

From a new agent session, inside its sandbox: `studio_lock --version`, `studio_lock status`, then one short job:
`studio_lock run -- python3 -c "print('ok')"`. The skill and instructions ask agents to do this. (The B7 kit's own
spelling of the same check is `version` and `--for pc status`.)

## Other catalogs

- **OpenClaw**: `integrations/openclaw/studio-lock/SKILL.md` follows OpenClaw's skill format
  ([docs.openclaw.ai/tools/creating-skills](https://docs.openclaw.ai/tools/creating-skills.md), checked 2026-12-16).
  Its single-line `metadata` asks for `python3`, `python` or `py` on PATH. To use it, copy the folder into an OpenClaw
  skills folder (for example `~/.openclaw/workspace/skills/`). `studio_lock setup --tool openclaw` now writes setup's
  own skill to `~/.openclaw/skills/studio-lock/` and the route hook plugin (docs/HOOKS.md).
- **Orca**: `integrations/orca/orca-plugin.draft.json` is a draft, not at the repository root on purpose. Its fields
  follow Orca's manifest reference ([plugin-manifest.md](https://github.com/stablyai/orca/blob/main/docs/reference/plugin-manifest.md)
  and [orca.dev/plugins/add](https://orca.dev/plugins/add), checked 2026-12-16). Orca reserves the `skills`,
  `mcpServers` and `hooks` contribution keys, which must stay empty until their formats ship, so a Studio Lock
  plugin has nothing to contribute yet. It hasn't been run through `pnpm validate:plugin`. Listing it would also
  mean adding the `orca-plugin` topic to the repository and pushing a version tag; that is the owner's call. Move it
  to `orca-plugin.json` at the root once Orca ships skills or MCP servers.

## Limits

- Off Windows, group permissions are not judged: a Python or studio_lock.py in a folder its group can change passes.
- On Windows only the temporary folder is checked. There is no access-list check, so a folder such as one directly
  under `C:\`, which Authenticated Users can change by default, passes.
- Hooks write no compiled copy beside studio_lock.py, but one already there (`__pycache__`, from an earlier build or
  from running the file by hand) would still be loaded; setup refuses sandbox folders while studio_lock.py sits where
  agents work, and the service loads only the compiled copy in the private folder.
- Setup and undo run as you, with your permissions, as every agent does: they guard against mistakes and planted
  files, not against a program that already runs as you.
- Without a sandbox, an agent runs as you and can write the private folder too (SECURITY.md). With one, an agent can
  still edit the shared files by hand (the board's queue, the history Studio Lock learns job sizes from), as before;
  what it can't do is write the person's own files.
- Hooks and the service run studio_lock.py outside every sandbox. Keep it in a folder of its own, not in a project an
  agent works in; setup refuses to add sandbox folders when studio_lock.py sits in a git work tree, a Codex project
  or the folder it runs in, and adds the folders holding studio_lock.py and its Python to Claude Code's denyWrite.

## Not verified

- Cursor doesn't document what an empty answer from a `preToolUse` hook does (hence the exit 1 above), and it doesn't
  say whether `permission` is optional.
- Copilot CLI's custom instructions page doesn't mention `~/.agents/skills`; its customization cheat sheet lists it
  as a personal skill location without naming the CLI.
- Cline's skills page doesn't mention `~/.agents/skills`, so Cline gets its own skill copy.
- Antigravity's hooks page doesn't say whether it runs Claude Code's hooks.
- Codex's page doesn't say what a failing `Stop` or `UserPromptSubmit` hook does beyond "exit 2 blocks" (the state
  hooks never exit 2).
- The version gates rest on the Claude Code changelog; no older Claude Code was run to see it.
- Cursor's page shows no `cwd` for `beforeSubmitPrompt`, `stop` or `sessionEnd`, so the folder comes from
  `workspace_roots`; its third-party hooks page doesn't document the input Cursor sends to imported Claude Code hooks.
- OpenCode and Amp state `~/.config/...` paths without a separate Windows path; setup uses the same path under the
  user profile.
- Codex's pages don't say which sandbox settings apply when a config sets neither `sandbox_mode` nor
  `default_permissions`; setup then uses `[sandbox_workspace_write]`.
- Codex's elevated Windows sandbox (above): whether its sandbox user can write `writable_roots`, and which home it
  sees.
- Codex's pages don't say whether `[shell_environment_policy] set` reaches commands inside the sandbox, so setup
  doesn't use it (it would also be another key).
