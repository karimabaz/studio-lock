# Setting up AI agent tools for Studio Lock

`studio_lock setup` tells the AI agent tools on a computer about Studio Lock in one step, and `studio_lock setup
--undo` takes it back. This page says what it changes for each tool, where, and which official page says that the
tool reads that file.

## How to use it

```
python3 studio_lock.py setup --dry-run              # anyone (an agent too): show every change as a diff, write nothing
python3 studio_lock.py setup                        # the person: the same diff, then the typed word, then file by file
python3 studio_lock.py setup --yes                  # the person: after the typed word, every shown file at once
python3 studio_lock.py setup --tool claude --tool codex --project ~/code/my-app
python3 studio_lock.py setup --undo [--tool NAME]   # take it back (also shown first; --dry-run works here too)
```

Without `--tool`, setup works on the tools it finds: a documented settings folder exists, or the tool's program is
on PATH. It never opens a sign-in file to find out.

**Who may write.** Setup changes how other programs behave, so writing belongs to the person at the computer, like
installing the service. A real run (setup or undo, even one that would only update the record) asks for the typed
word at the computer's own terminal (`person_confirms`, the same check every person-only command uses); inside an
agent it refuses and says to use `--dry-run`. `--yes` only skips the file-by-file questions after that word. It can't
replace the word, because an agent can type `--yes` as easily as a person can. Setup shares that check's known limit:
a program running as the same user that starts its own terminal (a pty) could type the word.

**What is shown.** Every change is shown as a diff first. Anything that looks like a key is hidden as `***` in what
is shown (a dry run is open to agents): every string under `env`, `headers` or `apiKeyHelper` in a JSON file, and
named keys and tokens, `sk-`, `ghp_`, `hf_`, `npm_` and similar prefixes, Google `AIza` keys, JWTs, Slack webhooks and
passwords in URLs anywhere. A file reached through a link is shown as `PATH (link to REAL PATH)`. Before each write,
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
are removed, moved or reformatted. A skill or rules file that setup made and someone then edited is left in place.
A record is dropped only after the person's word, even when its file is already gone.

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
| Claude Code, Codex, Cursor | agent state events (next section), timeout 2 s or less | Writes the session's state (working, waiting, done, ended) and prints nothing. Left out with `--no-agent-state`. |

Every hook is fail-open:
- The hook command is `PYTHON -I -c "CODE" "STUDIO_LOCK_PY" EVENT studio-lock:setup`. CODE is a short loader with
  no quotes or line breaks of its own. It loads studio_lock.py through Python's import system and calls its
  `hook_main`. If studio_lock.py is missing, older (no `hook_main`; Studio Lock 3 and earlier v4 builds exit 2 on an
  unknown command), half-written or broken, or anything at all goes wrong, the loader exits 0 and prints nothing:
  no traceback, never exit 2, which Claude Code, Codex and Cursor read as "block". The only other exit is 1, in the
  Cursor case below. `-I` keeps the project folder the agent works in from planting a Python module.
- Python keeps a compiled copy beside studio_lock.py (`__pycache__`) and recompiles it whenever the file changes,
  so a hook takes about 50 milliseconds. If that folder can't be written, each run compiles the file again (slower,
  still within the timeouts).
- `hook_main` waits at most 2 seconds for its input and catches every error.
- The loader runs Studio Lock in a thread. The agent state hooks add a fifth word, seconds (0.3 s under the tool's
  timeout): after that the loader exits 0 even if studio_lock.py is stuck. The other hooks leave it out and rely on
  the tool's own timeout.
- The same command line runs in sh, bash, Git Bash, cmd and PowerShell: Python's path goes without quotes when it has
  no spaces (on Windows, its short 8.3 form is used when the full path has spaces). If a path with spaces is left
  anyway, it is quoted, which sh, bash and cmd accept; PowerShell then fails to start the hook, and that failure is
  non-blocking in every tool listed here, so the agent goes on without the note.
- Cursor also runs the hooks in `~/.claude/settings.json` (its "third-party hooks", on by default). There, Studio
  Lock's Claude Code `PreToolUse` hook exits 1. Cursor documents that as "logged, and the action proceeds"; Cursor
  doesn't document what an empty or Claude-shaped answer does, and an unexpected answer can block.
- Hooks are only ever written at the user level. A project's `.claude/settings.json` is also read by Copilot CLI,
  whose `preToolUse` command hooks deny the tool call when the hook crashes (for example, when Python is missing).
- No hook for Copilot CLI (its `preToolUse` fails closed), Antigravity (its `PreToolUse` returns only decisions, with no
  context field), OpenCode (its hooks are JavaScript plugins), Cline or Amp. Instructions and skills cover them.

## Agent state: working, waiting for you, done, ended

Setup also adds hooks that tell Studio Lock which AI agent sessions are active on this computer and the state of each.
`studio_lock agents` (or `agents --json`), the report's `agents` field (DASHBOARD.md), the dashboard's Agents card and
the B7 Launcher on a phone (through the Phone link) show it. Setup's output says so in one line ("Share agent state
with Studio Lock (working, waiting, done; never what you or the agent wrote)"), and its diff shows every entry before
the person types the word. `setup --no-agent-state` sets up everything else without them; `setup --undo` removes
them like every other marked entry.

**What is kept, and what never is.** Each hook gets the tool's JSON on standard input. Studio Lock takes three things
from it: the session id, the working folder, and (Cursor, which sends no working folder on these events) the first
workspace folder. The event itself comes from the hook entry, not from the input. It keeps a hash of the session id,
never the id, and the folder's last name in the owner label the report already uses (`claude@my-app`). The prompt,
chat text, tool input and output, transcript path, model, email and everything else in the input are discarded
without being written or logged. It never reads sign-in files, keys or model traffic, uses no network and opens no
port. Each session is one small file in `STUDIO_LOCK_HOME/agents/` (private to this user, replaced in one step, never
written by two sessions, so hooks never wait for each other or for the board). There is no history of sessions. A
session drops out after 6 hours without an event, 15 minutes after it ended, or at once on Linux when its agent
process is gone (Studio Lock reads that from `/proc`; on Windows and macOS there is no cheap check, so a session that
crashed shows its last state until the 6 hours pass).

**Fast and fail-open.** The state hooks use the same loader as the others (above) and print nothing (Claude Code and
Codex add a `UserPromptSubmit` hook's standard output to the conversation), never return a decision and never exit
2. Their own work takes well under a millisecond; a whole hook takes about 50 ms, nearly all of it starting Python.
Timeouts are 2 seconds (1 for session end and Codex's `Interrupt`), and the loader gives up 0.3 s before that. Inside
Cursor, which also runs the hooks in `~/.claude/settings.json`, the Claude Code state hooks exit 1 ("logged, and the
action proceeds") and write nothing, so a Cursor session isn't counted twice.

| Tool | Event (matcher) | State | Source (checked 2026-12-16) |
|---|---|---|---|
| Claude Code | `UserPromptSubmit` | working | [code.claude.com/docs/en/hooks](https://code.claude.com/docs/en/hooks) |
| Claude Code | `PreToolUse` (`*`, every tool) | working | same |
| Claude Code | `Notification` (`permission_prompt\|idle_prompt\|elicitation_dialog\|elicitation_url_dialog`) | waiting | same: the matcher is the notification type, so the hook never reads the message |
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
- **Claude Code** sends `permission_prompt` after a permission question has waited about six seconds and
  `idle_prompt` about 60 seconds after Claude finished, so a finished session shows done for a minute, then waiting.
  The existing `PreToolUse` hook stays as it was (only `Bash`, for the heavy-command note); the state hook is a second
  entry, for every tool (`*`), so `--no-agent-state` and undo handle it on its own and the `Bash` entry keeps its
  exact text. `PermissionRequest` isn't used:
  it is a decision event.
- **Codex can't report waiting.** Its only event for an approval is `PermissionRequest`, a decision hook whose page
  doesn't say what a failing hook does, and it has no notification event. A Codex session shows working until its
  turn ends. Codex runs new hooks only after the person reviews them in `/hooks`.
- **Cursor can't report waiting** (no such event). Its `preToolUse` isn't used: it is a permission hook, and its
  page doesn't say whether an empty answer counts as invalid, which blocks.
- **Not supported yet:** Copilot CLI, Antigravity (its hooks return only decisions), OpenCode (its hooks are
  JavaScript plugins), Cline and Amp. Their hooks haven't been checked for these events, so setup adds none; they
  still get the skill and instructions, and their sessions simply don't appear under agents.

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
- Claude Code's page doesn't say whether an older Claude Code that doesn't know an event (`Interrupt`,
  `StopFailure`) ignores it in settings.json; current versions document both. Codex's page doesn't say what a
  failing `Stop` or `UserPromptSubmit` hook does beyond "exit 2 blocks" (the state hooks never exit 2).
- Cursor's page shows no `cwd` for `beforeSubmitPrompt`, `stop` or `sessionEnd`, so the folder comes from
  `workspace_roots`; its third-party hooks page doesn't document the input Cursor sends to imported Claude Code hooks.
- OpenCode and Amp state `~/.config/...` paths without a separate Windows path; setup uses the same path under the
  user profile.
