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
```

Without `--tool`, setup works on the tools it finds: a documented settings folder exists, or the tool's program is
on PATH. It never opens a sign-in file to find out.

**Who says yes.** When an agent runs setup, the agent tool's own prompt for running that command is the person's
yes, so nobody has to type anything else. Setup then applies the changes and prints exactly what changed and how to
undo it. When a person runs setup by hand at a real terminal, it asks file by file (`--yes` skips those questions).
Undo may run from an agent too: it only takes out what Studio Lock itself put in, and prints what it did. Some things
stay the person's alone and still ask for the typed word at the computer's own terminal: loosening the mode, Break the
glass, Phone link pairing and dashboard integrations.

**What is shown.** Every change is shown as a diff first. Anything that looks like a key is hidden as `***` in what
is shown: every string under `env`, `headers` or `apiKeyHelper` in a JSON file, and
anywhere: named keys and tokens (also `?api_key=` and `&token=` in URLs, `X-Auth:`-style headers, and the value after
`--token`, `--api-key`, `--secret` or `--password`), `sk-`, `ghp_`, `hf_`, `npm_` and similar prefixes, Google `AIza`
keys, JWTs, Slack webhooks and passwords in URLs. A file reached through a link is shown as `PATH (link to REAL PATH)`. Before each write,
the file is read again; if it changed after its diff was shown, it is skipped with a note, never overwritten.

**What it keeps.** Every edit is an insertion of text: nothing already in a file is rewritten, re-spaced or
reordered (a one-line JSON file stays one line; tabs, CRLF line endings and a byte order mark stay). Studio Lock's
home gets `setup/manifest.json`, written under a lock so two setups at once don't lose records. For each file it lists
the tools, whether setup made the file or edited it, the file's SHA-256 before and after, the keys it created, and
exactly what text it inserted where. No copy of anyone's file is kept: the record of the insertions plus the hash
from before is enough to put the file back exactly. Files are written in one step (a temporary file, then a rename)
and keep their permissions. A link at the user level (dotfiles kept elsewhere) is followed and stays a link. In a
project (`--project`), any target whose real place, through links, is outside the project folder is refused.

**Undo.** If a file is unchanged since setup (same hash), undo takes the recorded insertions out again, checks the
result against the hash from before, and so puts the file back exactly as it was, byte for byte (or removes it if
setup made it). If anything changed it since (the tool itself, or another tool adding its own entries), undo cuts out
only Studio Lock's own entries, each marked `studio-lock:setup`, as text, and shows the diff. Nobody else's entries
are removed, moved or reformatted. If someone wrote inside Studio Lock's own Markdown block, that block stays (a
person at a terminal is asked). A skill or rules file that setup made and someone then edited is left in place. A
file that is gone, or that holds nothing of Studio Lock's any more, is forgotten; any other file undo leaves alone
keeps its record, and undo says why.

**Trusting the record.** Undo acts only on a record it can trust: each record is signed with Studio Lock's own key
(the person's key beside the board), its file must be one setup makes (a known tool's user-level file, or a
project's `AGENTS.md` or skill file) in that file's format, a file is removed only if it still holds Studio Lock's
mark, and every recorded insertion must be wholly Studio Lock's own text (a whole marked block, or JSON holding only
its marked entries and a Cursor file's `"version": 1`). A record written by anything else, or one that points
anywhere else, is reported and left alone, so a planted record can't make undo delete or cut anyone's text.

**Which code the hooks run.** Every new agent session runs the Python and studio_lock.py that ran setup, so setup
says so ("Every new agent session will run: ...") and stops if either sits in a temporary folder, in the folder the
command runs in or in `--project` (when that folder is below the home folder), or (off Windows) under a folder that
other users can write to. A person at a terminal
can override that with `--allow-path`; an agent can't. A path holding a control character (such as a line break), a
straight or curly quote, `$`, a backtick, `!` or `%` is never written into a command or an agent's instructions:
the instructions then say `python3 /path/to/studio_lock.py`, and no hooks are added.

**Upgrades.** When a newer Studio Lock finds its older hook entry for the same hook, it replaces it (recorded as a
cut and an insertion, so undo still puts the file back exactly) and says so in the diff.

**Markers.** Hook commands carry `studio-lock:setup` as an argument. Markdown blocks sit between
`<!-- studio-lock:setup begin ... -->` and `<!-- studio-lock:setup end -->`. Skill files carry
`managed-by: studio-lock:setup` in their metadata, and rules files carry a marker comment.

## The hooks, and why they never block

Hooks are added only where a tool documents a hook that can add a note for the agent without deciding anything:

| Tool | Event | What Studio Lock's hook does |
|---|---|---|
| Claude Code | `PreToolUse` (matcher `Bash`), timeout 5 s | If the command looks heavy (a build, test suite, render or local AI model) and doesn't already go through Studio Lock, it returns `additionalContext` suggesting `studio_lock run`. It never returns a `permissionDecision` and never changes the command. |
| Claude Code | `SessionEnd`, timeout 1 s | Clears bookings whose processes are gone and places in line whose runners died (as any Studio Lock command does). It stops nothing. |
| Codex | `PreToolUse` (matcher `^Bash$`), `SessionEnd` | The same. Codex runs a new hook only after the person reviews it in `/hooks`. |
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
- At setup, studio_lock.py is compiled into a copy that Python checks against the file's hash each time a hook loads
  it, so an edited file never runs stale, and a hook takes about 50 milliseconds. If that copy can't be written,
  each run compiles the file again (slower, still within the timeouts).
- `hook_main` waits at most 2 seconds for its input and catches every error.
- The agent state hooks use a smaller loader of their own ("Agent state" below) that doesn't load studio_lock.py.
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
- No hook for Copilot CLI (its `preToolUse` fails closed), Antigravity (its `PreToolUse` returns only decisions, with no
  context field), OpenCode (its hooks are JavaScript plugins), Cline or Amp. Instructions and skills cover them.

## Agent state: working, needs you, done, ended

Setup also adds hooks that tell Studio Lock which AI agent sessions are active on this computer and the state of each.
`studio_lock agents` (or `agents --json`), the report's `agents` field (DASHBOARD.md), the dashboard's Agents card and
the B7 Launcher on a phone (through the Phone link) show it. Setup's output says so in one line ("Share agent state
with Studio Lock (working, waiting, done; never what you or the agent wrote)"), and its diff shows every entry first.
`setup --no-agent-state` sets up everything else without them; `setup --undo` removes them like every other marked
entry.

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
`PYTHON -I -S -c CODE STUDIO_LOCK_HOME EVENT studio-lock:setup SECONDS`, where CODE is about 3 KB of plain Python kept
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

**Claude Code's version decides some events.** Claude Code before 2.1.101 ignores a whole `~/.claude/settings.json`
(the person's permission rules included) when it names a hook event it doesn't know, and versions up to 2.1.331 open
a dialog at start for one; the IDE extensions, the desktop app and Agent SDK programs read the same file and may run
older code. So setup asks `claude --version` and writes:

| Event | Only for Claude Code | Changelog |
|---|---|---|
| `Notification` with matchers | 2.0.37 or newer | 2.0.37: "Added matcher values for Notification hook events" |
| `StopFailure` | 2.1.101 or newer (the event came in 2.1.78) | 2.1.78: "Added `StopFailure` hook event"; 2.1.101: "an unrecognized hook event name in `settings.json` no longer causes the entire file to be ignored" |
| `Interrupt` | 2.1.335 or newer | 2.1.335: "Added an `Interrupt` hook event"; 2.1.332 notes that older versions open "a dialog at start" for an event they don't know |

When `claude` isn't on PATH or doesn't say its version, all three are left out (no "needs you" state, and an
interrupted or failed turn shows working until the next event), and setup says so in one line. Running setup again
after updating Claude Code adds them. The manifest records the version and what was left out; undo doesn't depend on
it. Source: the Claude Code changelog,
[github.com/anthropics/claude-code/blob/main/CHANGELOG.md](https://github.com/anthropics/claude-code/blob/main/CHANGELOG.md),
checked 2026-12-16. Codex ignores events it doesn't know, so it needs no such check.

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
| Cursor | `beforeSubmitPrompt` | working | [cursor.com/docs/hooks](https://docs.grok.com/build/agents-window/hooks.md) (redirects there) |
| Cursor | `stop` | done | same |
| Cursor | `sessionEnd` | ended | same |

Notes on each:
- **Claude Code** sends `permission_prompt` after a permission question has waited about six seconds, so a session
  shows working for those seconds first. `idle_prompt` (sent about 60 seconds after a turn finished) isn't hooked:
  it would only say again that the turn is done. Once the person approves, the session shows "needs you" until its
  next event (the next tool call, or the end of the turn): Claude Code has no event for "approved", and
  `PostToolUse` would come only after the approved tool finished. `PermissionRequest` isn't used: it is a decision
  event.
- The existing `PreToolUse` hook stays as it was (only `Bash`, for the heavy-command note); the state hook is a second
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
something else, add `"owner_aliases": {"secret-client": "client-a"}` to `config.json` (folder names in lowercase).
It applies to jobs' owners and agent sessions alike, and is off until set.

An MCP server is optional. Setup doesn't write MCP settings, because those files often hold other servers' tokens. If
a tool needs one, add a stdio server named `studio-lock` that runs `<python> <path>/studio_lock.py mcp`.

## What setup writes for each tool

User level is the default. `--project DIR` also adds the project's files (last table).

| Tool | File (user level) | Mechanism | OS paths | Source | Checked |
|---|---|---|---|---|---|
| Claude Code | `~/.claude/skills/studio-lock/SKILL.md` | skill (made) | `~` is HOME, or the user profile on Windows | [code.claude.com/docs/en/skills](https://code.claude.com/docs/en/skills) | 2026-12-16 |
| Claude Code | `~/.claude/settings.json` | hooks (marked entries) | same | [code.claude.com/docs/en/hooks](https://code.claude.com/docs/en/hooks) | 2026-12-16 |
| Codex | `~/.agents/skills/studio-lock/SKILL.md` | skill (made, shared) | same | [learn.chatgpt.com/docs/build-skills](https://learn.chatgpt.com/docs/build-skills.md) | 2026-12-16 |
| Codex | `$CODEX_HOME/AGENTS.md` (`AGENTS.override.md` if that is in use) | marked block | `~/.codex` by default | [learn.chatgpt.com/docs/agent-configuration/agents-md](https://learn.chatgpt.com/docs/agent-configuration/agents-md.md) | 2026-12-16 |
| Codex | `$CODEX_HOME/hooks.json` (skipped if `config.toml` has a `[hooks]` table) | hooks (marked entries) | `~/.codex`, `%USERPROFILE%\.codex` | [learn.chatgpt.com/docs/hooks](https://learn.chatgpt.com/docs/hooks.md) | 2026-12-16 |
| Antigravity | `~/.gemini/config/rules/studio-lock.md` (`trigger: always_on`) | rules file (made) | `%USERPROFILE%\.gemini\config` on Windows | [antigravity.google/docs/customization-discovery](https://antigravity.google/docs/customization-discovery/), [rules](https://www.antigravity.google/docs/ide/rules) | 2026-12-16 |
| Antigravity | `~/.agents/skills/studio-lock/SKILL.md` | skill (shared) | same | [antigravity.google/docs/customization-discovery](https://antigravity.google/docs/customization-discovery/) | 2026-12-16 |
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

## Other catalogs

- **OpenClaw**: `integrations/openclaw/studio-lock/SKILL.md` follows OpenClaw's skill format
  ([docs.openclaw.ai/tools/creating-skills](https://docs.openclaw.ai/tools/creating-skills.md), checked 2026-12-16).
  Its single-line `metadata` asks for `python3`, `python` or `py` on PATH. To use it, copy the folder into an OpenClaw
  skills folder (for example `~/.openclaw/workspace/skills/`). Setup doesn't install it.
- **Orca**: `integrations/orca/orca-plugin.draft.json` is a draft, not at the repository root on purpose. Its fields
  follow Orca's manifest reference ([plugin-manifest.md](https://github.com/stablyai/orca/blob/main/docs/reference/plugin-manifest.md)
  and [orca.dev/plugins/add](https://orca.dev/plugins/add), checked 2026-12-16). Orca reserves the `skills`,
  `mcpServers` and `hooks` contribution keys, which must stay empty until their formats ship, so a Studio Lock
  plugin has nothing to contribute yet. It hasn't been run through `pnpm validate:plugin`. Listing it would also
  mean adding the `orca-plugin` topic to the repository and pushing a version tag; that is the owner's call. Move it
  to `orca-plugin.json` at the root once Orca ships skills or MCP servers.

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
