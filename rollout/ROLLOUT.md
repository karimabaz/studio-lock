# Studio Lock 4 on the studio PC: the rollout

For Karim. Plain English first; the exact commands for whoever does each step are below it.

## What changes

- **For the agents, nothing to learn.** Every app's agents keep typing exactly what they type today
  (`python -I tools/studio_lock.py --for pc run --job ... -- <command>`). Their launchers keep pointing at the one
  shared file, `C:\B7 Collective\- Apps\BASE\studio_lock.py`. Only that file changes: it becomes Studio Lock 4 with a
  small "kit block" on top that speaks the kit's words and uses the kit's board, history and switch in `C:\B7Dev`.
- **One board, one history, one switch.** v3 jobs that are still running when the file changes keep running and
  release normally on the same board. Nothing is reset or moved.
- **BASE first.** For the first few hours only the "B7 BASE" app's agents get Studio Lock 4's new rules (memory booked
  by what each job really used, the processor shared softly, a smarter order). Every other app (Real World Guardians,
  Lumin Literacy Core, SchoolOpEx, Palsadia: The Millennium Race) gets exactly the v3 rules, on the new file. Then
  every chat gets them.
- **Observe-only for the first 3 days.** Studio Lock 4 writes down what it would do by itself (pause a runaway job,
  size a job's worker count, make room for urgent work) and does none of it. After 72 hours it goes live by itself.
- **New for you:** `break-glass` (stop every job Studio Lock started, right now) and `restore`, the memory guard, and
  `revert-check`. Loosening your switch (`owner normal`, or `mode normal`) now works only when you type it yourself in
  a real console (Windows Terminal, PowerShell or cmd). Git Bash, Task Scheduler, a hotkey or an agent get exit 1.
  Tightening (`owner using`, `owner paused`) works from anywhere, as before.

## The one line you type

In **Windows Terminal, PowerShell or cmd** (not Git Bash), once, on the day of the swap, just before it (the 72 hours
start when you type it):

```
python "C:\B7Dev\studio-lock-4\studio_lock_v4.py" observe until 72h
```

It shows a word; type it back and press Enter. That is the only thing you do. (A line in config.json no longer turns
observe-only on, and `status` warns if config.json still has observe keys.)

## How to undo it in one step

Copy the saved v3 file back over the shared one (PowerShell or cmd):

```
copy /Y "C:\B7Dev\studio-lock-4\studio_lock_v3_backup.py" "C:\B7 Collective\- Apps\BASE\studio_lock.py"
```

Then the coordinator puts v3 back on the kit branch too, or the hourly sync brings v4 back. The whole checklist,
with what to check first, is in [REVERT.md](REVERT.md).

## What to watch in the first hours

- `python "C:\B7 Collective\- Apps\BASE\studio_lock.py" --for pc status`: who runs, who waits, and why.
- Any agent reporting exit code 2 or "usage:" from Studio Lock: a kit command the kit block didn't translate. Revert
  and tell the coordinator the exact command.
- Any "Traceback" in an agent's report that comes from studio_lock.py.
- `C:\B7Dev\audit.jsonl`: lines with `"done": false` are what Studio Lock 4 would have done in observe-only. Read them
  before the 72 hours end; if one looks wrong, run `observe on` (no end) in your console and tell the coordinator.
- `C:\B7Dev\studio_history.jsonl`: `planner_fallback` or `restart_skipped` lines (Studio Lock 4 fell back to the v3
  rules, or refused a half-written file); a few are fine, many are a reason to look.
- More BUSY answers than yesterday for the same apps, or two agents on the test phone at once.
- An open Studio Lock dashboard page: reload it after the file changes.

---

## The steps, in order (for the coordinator)

### 1. Rehearse on the PC (read only)

Stage two files, as copies, in the folder that already exists:

- `C:\B7Dev\tmp\sl-rehearsal\rehearse.py` from `tools/rehearse.py` (branch `claude/v4-rollout`)
- `C:\B7Dev\tmp\sl-rehearsal\studio_lock_v4.py` from `kit/studio_lock.py` on B7Collective/base branch
  `claude/studio-lock-v4-kit` (the exact file that will go live)

Then one command, in a console on the PC (Karim's, or a session with a shell there):

```
python "C:\B7Dev\tmp\sl-rehearsal\rehearse.py" --v4 "C:\B7Dev\tmp\sl-rehearsal\studio_lock_v4.py" --scratch "C:\B7Dev\tmp\sl-rehearsal"
```

(If `python` isn't found, use `py -3` in its place.) It reads the live kit file, board and history once each, copies
them into a new folder `C:\B7Dev\tmp\sl-rehearsal\studio-lock-rehearsal-XXXX`, works only there, prints a PASS or
FAIL table, writes `result.json` there, stops every process it started, and exits 1 on any failure. About two
minutes. Add `--clean` to remove its folder afterwards (only the folder it made). Nothing outside that folder is
written: no live board, history, switch, kit file, running agent, scheduled task or port.

### 2. Save the way back

- Copy `C:\B7 Collective\- Apps\BASE\studio_lock.py` (v3 3.0.4 today) to
  `C:\B7Dev\studio-lock-4\studio_lock_v3_backup.py`.
- Copy the v4 kit file to `C:\B7Dev\studio-lock-4\studio_lock_v4.py` (Karim's observe line runs it).

### 3. Karim's one line

`observe until 72h`, above. Check: `python "C:\B7Dev\studio-lock-4\studio_lock_v4.py" status` shows observe-only.

### 4. Swap (BASE first)

Fast-forward `claude/claude-code-kit` to `0649e19` on `claude/studio-lock-v4-kit` (BASE first: "Studio Lock 4 for
the kit" `ff24023` plus its tests for either gate), after its review. The branch starts from `claude/claude-code-kit`
at `b4f0c22`; if that branch has moved on, merge it into `claude/studio-lock-v4-kit` first (no rebase) so the step
stays a fast-forward. The PC picks it up within the hour; for an exact moment, also copy `kit/studio_lock.py`
over `C:\B7 Collective\- Apps\BASE\studio_lock.py` yourself. Then message Karim that it is live.

### 5. Every chat

After a few quiet hours, fast-forward `claude/claude-code-kit` to `5d50824` ("every chat"). It changes one line:
`KIT_V4_OWNERS = "*"`.

What the kit branch holds: `kit/studio_lock.py` (Studio Lock 4 with the kit block), `kit/studio_lock_v3.py` (3.0.4,
the revert copy), `kit/test_studio_lock.py` (the kit block's tests), `kit/test_studio_lock_v3.py` (v3's 37 tests,
unchanged), and a section 6 note plus a change line in `kit/BUILD-GUIDE.md`. To make the kit file again from a newer
Studio Lock 4: `python rollout/kit/make_kit_file.py --out kit/studio_lock.py` (add `--owners "*"` for every chat).

## The settings, exactly

| What | Value on the PC | Where it is set |
|---|---|---|
| Board | `C:\B7Dev\studio_board.json` | kit block (from `STUDIO_DIR`, default `C:\B7Dev`) |
| History | `C:\B7Dev\studio_history.jsonl` | kit block |
| Karim's switch (owner file) | `C:\B7Dev\studio_owner.json` | kit block |
| Studio Lock 4's own folder | `C:\B7Dev\studio-lock-4` (config, tickets, settings) | kit block |
| config.json | `C:\B7Dev\studio-lock-4\config.json`, as in [config.json](config.json): machine name "Studio PC", Karim keeps 4 cores and 16 GB, v2's whole-PC sheet `C:\B7Dev\studio_lock.json`, the phone's sheet `C:\B7Dev\phone_lock.json`, no detection | written by the kit block the first time, if missing |
| Cores | physical cores (half what Windows reports), as the kit counts them, so v3 and v4 share one budget | kit block |
| Owner names | the app names from each launcher (`STUDIO_APP`); the BASE folder's own runs are "B7 BASE" | the launchers |
| `STUDIO_LOCK_V4_OWNERS`, BASE first | `B7 BASE` | `KIT_V4_OWNERS` in the kit file |
| `STUDIO_LOCK_V4_OWNERS`, every chat | `*` | `KIT_V4_OWNERS` in the kit file |

An environment variable `STUDIO_LOCK_V4_OWNERS` set for Karim's user would win over the kit file; leave it unset. The
app names on the PC today (from `studio_history.jsonl`, Dec 14 to 16): B7 BASE, Real World Guardians, Lumin Literacy
Core, SchoolOpEx, Palsadia: The Millennium Race (and "Palsadia", its old name, last seen Dec 15). The match ignores
case. To read them again: every line of `C:\B7Dev\studio_history.jsonl` has `"app"`.

## No other copy may be in use

Every chat must move together through the one kit file: a Studio Lock 3 copy elsewhere would still loosen its own
switch and would not see Studio Lock 4's phone bookings. Checked on Dec 16 from the PC's history: since Dec 15, 17:51
(US Eastern) every line is from the kit's v3 (`"v": 3`) on B-Evo; the last v2 line was at 17:51 that day. To check again:

- History: no line in the last day without `"v": 3` (before the swap) and, after it, only `"v": 3` or `4.x` lines.
- Files (PowerShell, read only):
  `Get-ChildItem "C:\B7 Collective" -Recurse -Filter "studio_lock*.py" -ErrorAction SilentlyContinue | Select-Object FullName, Length`.
  Each app's `tools\studio_lock.py` is a launcher (about 2 KB, it ends with `runpy.run_path(SHARED, ...)`); the only
  large one in use is `C:\B7 Collective\- Apps\BASE\studio_lock.py`. A large `studio_lock.py` anywhere else is another
  copy: find out who runs it before the swap.
- `C:\B7 Collective\- Apps\BASE\.studio_lock_holds.json` is written by the kit's v3 when the BASE folder's own runs
  claim (its list of BASE's open claims, `STUDIO_MY_HOLDS`). Studio Lock 4 doesn't use it; leave it.

## What else changes (known, small)

- **The admin board's Studio tab stops getting reports.** The kit's `report --url ... --every 60` sent the status over
  the network; Studio Lock 4 never makes a network call, so the kit block answers that command with a clear exit 1.
  `report` still prints the status as JSON. If anything on the PC runs `report --url` (a scheduled task, a startup
  script), it will fail after the swap; the admin board's switch also stops reaching the PC that way.
- **Where the kit or its docs touch the switch:** `kit/studio_lock.py` (v3's own help: `owner using|paused|normal`,
  and the admin board switch through `report --every`), `docs/RULEBOOK.md` line 141 (Karim may switch the PC to using
  or paused), `CLAUDE.md` line 36 (Karim's switch, the admin Studio tab). Nothing on `claude/claude-code-kit` runs
  `owner normal` or `mode normal` by itself.
- **Each app's own wait log** (`docs/metrics/studio_waits.jsonl` in its repo) stops growing; every wait is still in
  the shared history.
- **BASE's jobs hold no cores away from the others** while BASE is first: their processor share is soft (they run at
  low priority when the processor is free), so other apps can start a little more. Memory stays hard for everyone.
- **A new "test" job books 4 cores, not the kit's 2,** until it has run 3 times; Studio Lock 4 learns from the kit's
  history right away, and there are 263 test jobs in it.
- **The test phone in the first hour:** Studio Lock 4 honors a v3 agent's phone sheet, but a v3 agent that was
  already waiting for the phone before the swap won't see a v4 phone booking. Swap when no agent is waiting on purpose
  for the phone (`--for phone` busy lines with `waiting_on_purpose` in the last hour of the history). The same holds
  for a revert: wait for v4 phone jobs to end first (REVERT.md).
- Studio Lock 4's hint `release --owner <app> --hold <id>` prints an app name with spaces unquoted; agents should
  just run `--for pc release` as before.
