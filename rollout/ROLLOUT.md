# Studio Lock 4 on the studio PC: the rollout

For Karim first (plain English, nothing for you to do), then the coordinator's steps.

## What changes, and what you do

**Nothing for you to do.** No command to type, no rehearsal to run. The coordinator swaps the file, watches, and
puts the old one back by itself if anything looks wrong. You get a message when it is live and when it moves on.

- **For the agents, nothing to learn.** Every app's agents keep typing exactly what they type today
  (`python -I tools/studio_lock.py --for pc run --job ... -- <command>`), and their launchers keep pointing at the one
  shared file, `C:\B7 Collective\- Apps\BASE\studio_lock.py`. Only that file changes: it becomes Studio Lock 4 with a
  small "kit block" on top that speaks the kit's words, uses the kit's board, history and switch in `C:\B7Dev`, and
  keeps the kit's habits (below) so old and new agents agree.
- **One board, one history, one switch.** Jobs still running on the old file keep running and release normally on
  the same board. Nothing is reset or moved.
- **BASE first, as the real test.** For the first hours only the B7 BASE agents get Studio Lock 4's new rules (memory
  booked by what each job really used, the processor shared softly, a smarter order, the memory guard). Every other app
  (Real World Guardians, Lumin Literacy Core, SchoolOpEx, Palsadia: The Millennium Race) gets exactly the v3 rules, on
  the new file. Then every chat gets them.
- **No observe-only.** Turning observe-only on needs a word typed at your own console, and you won't be asked to. So
  Studio Lock 4 runs normally from the start. That is safe for BASE first: what Studio Lock 4 does by itself (the
  memory guard pausing a runaway job, sizing a job's workers, making room for urgent work) only ever touches jobs of the
  apps on its new rules, so only BASE's jobs at first. A pause never stops a job, and it resumes by itself. The
  coordinator reads every such action in `C:\B7Dev\audit.jsonl`. (If you ever want observe-only anyway:
  `observe until 72h`, typed in your own console. Optional.)
- **New for you, whenever you want them:** `break-glass` (stop every job Studio Lock started, right now) and
  `restore`. Loosening your switch (`owner normal`) now works only when you type it yourself in a real console
  (Windows Terminal, PowerShell or cmd); Git Bash, Task Scheduler, a hotkey or an agent get exit 1. Tightening
  (`owner using`, `owner paused`) works from anywhere, as before.
- **Reload an open Studio Lock dashboard page** after the file changes.
- **Phone link** (Studio Lock 4's link to the B7 Launcher) stays off: it opens nothing until you pair a phone at your
  own console. With it off, nothing Studio Lock runs listens on any port; the dashboard, when you open it, listens on
  this computer only (127.0.0.1).

---

## The coordinator's steps

### 1. Before the swap: checks the coordinator does through its file bridge (read only)

- The live kit file is still 3.0.4: `C:\B7 Collective\- Apps\BASE\studio_lock.py` is 78,957 bytes, SHA-256
  `daddcec5b5628eea3bd144e22011d7f84ef19a03d8e1ee832c50f09b1176e8e6` (BOM and CRLF: the PC's sync adds both to the
  git copy, `kit/studio_lock_v3.py`). If it differs, stop and find out why.
- No one is waiting for the phone: in `C:\B7Dev\studio_history.jsonl`, no `"resource": "phone"` `busy` row with
  `"waiting_on_purpose": true` in the last hour, and `C:\B7Dev\phone_lock.json` absent or about to end.
- No other Studio Lock copy is in use (below).
- `C:\B7Dev\studio-lock-4\` doesn't exist yet, or its `mode.json` matches `C:\B7Dev\studio_owner.json` (REVERT.md,
  "Studio Lock 4's own switch file").
- Then the one write before the swap: the v3 backup, `C:\B7Dev\studio-lock-4\studio_lock_v3_backup.py`, the same bytes as
  the live file (SHA-256 above). Only the hand commands in REVERT.md use it; the coordinator's own revert writes from
  git.

### 2. Swap: BASE first

Fast-forward `claude/claude-code-kit` to the **BASE first** commit of `claude/studio-lock-v4-kit`, `66e748b` ("Kit:
Studio Lock 4, phone fails closed, BASE first", built from claude/v4 ad00d42), with Karim's standing rollout yes. The PC
syncs it within the hour. For an exact moment the coordinator also writes the new file over the live one through its
file bridge, as the sync writes it: with a BOM and CRLF line endings, 800,633 bytes, SHA-256
`03450cbd4f4e677ec7e8d7cb2986b002fd1c91a53d7927f70c8baf05940d7661` (in git, LF and no BOM: 785,613 bytes). It is
written to a temporary file in the same folder and then renamed over the live one, so no agent ever reads a
half-written file. If `claude/claude-code-kit` has moved on since the branch was made, merge it into
`claude/studio-lock-v4-kit` first (no rebase) so the step stays a fast-forward. Then message Karim that it is live.

### 3. Watch (the coordinator, at every check-in for the first day)

- `C:\B7Dev\studio_board.json`: bookings look sane; BASE's bookings have `"cpu": 0` and `soft_cpu`; nothing stuck.
- `C:\B7Dev\studio_history.jsonl`: `"v": "4.0.0..."` rows from B7 BASE; `"v": 3` rows stop as old processes end;
  few `planner_fallback`, `restart_skipped` or `ran_unbooked` rows; no `kit_sheet_skipped`.
- `C:\B7Dev\audit.jsonl`: every pause, resume or other action Studio Lock 4 took by itself, and why.
- Each app's wait log (`docs/metrics/studio_waits.jsonl` in its repo; BASE's on `builder/log`) keeps growing.
- Builder reports: any exit code 2, "usage:" or "Traceback" from Studio Lock is a reason to revert at once. (The one
  known exit 2, `release --owner <app with spaces>` from Studio Lock 4's hint, is gone: kit agents now get the hint
  in their own words, `--for pc release --hold <id>`.)
- More BUSY answers than the day before for the same apps, or two agents on the phone at once.

Revert (REVERT.md) at the first sign of trouble, without Karim.

### 4. Every chat

After a few quiet hours, fast-forward `claude/claude-code-kit` to the **every chat** commit, `3a581ce` (one line:
`KIT_V4_OWNERS = "*"`). Watch as in step 3, now for every app. Message Karim.

### What the kit branch holds

`kit/studio_lock.py` (Studio Lock 4 with the kit block), `kit/studio_lock_v3.py` (3.0.4, the revert copy, git's LF
form), `kit/test_studio_lock.py` (the kit block's tests), `kit/test_studio_lock_v3.py` (v3's 37 tests, unchanged),
and a section 6 note plus a change line in `kit/BUILD-GUIDE.md`. To make the kit file again from a newer Studio Lock 4:
`python rollout/kit/make_kit_file.py --out kit/studio_lock.py` (add `--owners "*"` for every chat). It is
byte-reproducible: the same studio_lock.py and kit_front.py always give the same file.
The kit build starts with the AI Intake Form's routing off until 2027-01-01 (local date, Karim's measurement study), then
turns it back on by itself; the person's own `intake-routing on|off` or private config wins over the date.

### The rehearsal (CI only)

`tools/rehearse.py` runs in CI on every push (tests/test_rehearse.py), against Studio Lock 3.0.0 and, where
`STUDIO_LOCK_KIT_V3` names it, the kit's v3; it rehearses both gates (BASE first and every chat) one after the other.
It is never run on the studio PC.

## The settings, exactly

| What | Value on the PC | Where it is set |
|---|---|---|
| Board | `C:\B7Dev\studio_board.json` | kit block (from `STUDIO_DIR`, default `C:\B7Dev`) |
| History | `C:\B7Dev\studio_history.jsonl` | kit block |
| Karim's switch (owner file) | `C:\B7Dev\studio_owner.json` | kit block |
| Phone sheet | `C:\B7Dev\phone_lock.json`, written and cleared for every v4 phone booking | kit block |
| Studio Lock 4's own folder | `C:\B7Dev\studio-lock-4` (config, tickets, its own switch file `mode.json`) | kit block |
| config.json | `C:\B7Dev\studio-lock-4\config.json`, as in [config.json](config.json): machine name "Studio PC", Karim keeps 4 cores and 16 GB, v2's whole-PC sheet, the phone's sheet, no detection | written by the kit block the first time, if missing |
| Cores | physical cores (half what Windows reports), as the kit counts them, so v3 and v4 share one budget | kit block |
| A "test" job's default | 2 cores, 6 GB (the kit's), for every app | kit block |
| A phone job's default | 1 core, 1 GB of the PC, unless it says more | kit block |
| Owner names | the app names from each launcher (`STUDIO_APP`); the BASE folder's own runs are "B7 BASE" | the launchers |
| `STUDIO_LOCK_V4_OWNERS`, BASE first | `B7 BASE` | `KIT_V4_OWNERS` in the kit file |
| `STUDIO_LOCK_V4_OWNERS`, every chat | `*` | `KIT_V4_OWNERS` in the kit file |

An environment variable `STUDIO_LOCK_V4_OWNERS` set for Karim's user would win over the kit file; leave it unset. The
app names on the PC (from `studio_history.jsonl`, Dec 14 to 16): B7 BASE, Real World Guardians, Lumin Literacy Core,
SchoolOpEx, Palsadia: The Millennium Race (and "Palsadia", its old name, last seen Dec 15). The match ignores case.

## The kit's habits the kit block keeps

So v3 and v4 agents agree while both run, and a revert is always safe:

- **The phone's sheet.** A v4 phone booking takes `phone_lock.json` first, exclusively, in v3's exact format plus
  `v4_hold` and `v4_token`; a sheet that is stale by v3's rules (its process gone, or an hour past its estimate) is
  cleared the v3 way (moved aside, compared, removed) and taken again. The booking is made only with the sheet in hand,
  and the board's booking carries the sheet's token (`phone_sheet`), so sheet and booking are tied. The sheet is
  cleared with its booking, or when its booker stopped halfway. A v3 agent sees a v4 phone job; v4 sees a v3 one.
- **A phone job of an app still on the v3 rules** books none of the PC (0 cores, 0 GB) and skips the room check and
  the switch, exactly as v3's phone sheet did. On Studio Lock 4's rules (BASE first) it books 1 core and 1 GB unless
  it says more, and the switch counts.
- **`--for X release`** without `--hold` releases this app's newest claim of X (the pc or the phone), never a job
  Studio Lock runs (its run releases it), never the other kind. With no phone claim on the board, a phone sheet this
  app wrote with v3 (before the swap) is released the v3 way.
- **v3's list of the app's claims** (`STUDIO_MY_HOLDS`) gets every v4 claim and loses it on release, so after a
  revert v3's plain `--for pc release` still finds a claim made on v4.
- **The release hint** an agent sees after a claim is in the kit's words: `--for pc release --hold <id>`.
- **`--for X down` and `up`** are written down only (history and wait log), as in v3; nothing is held back. A real
  "down" that holds jobs back is Studio Lock 4's `down phone --why ...` (without `--for`), for later.
- **`--for phone status`** answers for the phone (exit 0 free, 1 busy), as v3 did, after clearing a half-written or
  ended v4 sheet. `--for` anything else exits 2, as in v3.
- **Each app's wait log** (`STUDIO_LOCK_LOG` from its launcher; BASE's own beside the shared file in
  `.cache/log-wt/docs/metrics/waits.jsonl`) gets the app's `busy`, `claimed`, `released`, `stale_cleared`, `down` and
  `up` rows in v3's shape (`app`, `app_kind`, `machine`, `resource`, `task_type`, `commit`, `cmd_key` on claims,
  `holder` on a phone wait, and v3's `cause` codes, "other" where v3 had none), with `"v": 4`.
- **The shared history's rows** carry v3's fields where known: `task_type`, `machine`, `app_kind`, `by`, and `commit`
  on claims and releases; a phone job's rows say `"resource": "phone"`.
- **`--cpu 0`** (v3 took it) books 1 core. **A "test" job** books the kit's 2 cores and 6 GB.
- A ticket's runner keeps Studio Lock 4's folder (nothing is written to the user's home folder). A job that runs
  unbooked gets `job_env()` like any job (Studio Lock 4 itself, since c80f006).

## No other copy may be in use

Every chat must move together through the one kit file: a Studio Lock 3 copy elsewhere would still loosen its own
switch and would not see Studio Lock 4's bookings the same way. Checked on Dec 16 from the PC's history: since Dec 15,
17:51 (US Eastern) every line is from the kit's v3 (`"v": 3`) on B-Evo. To check again (read only):

- History: before the swap, no line in the last day without `"v": 3`; after it, only `"v": 3` or `4.x` lines.
- Files: list `C:\B7 Collective` for `studio_lock*.py`. Each app's `tools\studio_lock.py` is a launcher (about 2 KB,
  ending with `runpy.run_path(SHARED, ...)`); the only large one in use is the shared file. A large `studio_lock.py`
  anywhere else is another copy: find out who runs it before the swap. (In PowerShell:
  `Get-ChildItem "C:\B7 Collective" -Recurse -Filter "studio_lock*.py" -ErrorAction SilentlyContinue | Select-Object FullName, Length`.)
- `C:\B7 Collective\- Apps\BASE\.studio_lock_holds.json` is written by the kit's v3 when the BASE folder's own runs
  claim (its list of BASE's open claims, `STUDIO_MY_HOLDS`). Studio Lock 4 doesn't use it; leave it.

## Where the kit or its docs touch the switch

`kit/studio_lock.py` (v3's own help: `owner using|paused|normal`, and the admin board switch through `report
--every`), `docs/RULEBOOK.md` line 141 (Karim may switch the PC to using or paused), `CLAUDE.md` line 36 (Karim's
switch, the admin Studio tab). Nothing on `claude/claude-code-kit` runs `owner normal` or `mode normal` by itself.

## Other known changes

- **The shared history is never rotated** (Studio Lock 4 rotates only its own history, and `STUDIO_LOCK_HISTORY` points
  at the kit's). It grows about 0.4 MB a day today, more with v4's richer rows. v3 learns from its newest 3 MB and v4
  reads its newest 8 MB (v4's learned-stats cache keeps what came before). So in about 3 to 4 weeks the oldest rows
  stop counting for v3, which only matters after a revert. If it gets large, the coordinator can move the file aside
  (rename with a date) while no agent is running; both versions start a new one.
- **The admin board's Studio tab gets no reports** from Studio Lock 4 (next section).
- Studio Lock 4's hint `release --owner <app> --hold <id>` prints an app name with spaces unquoted; agents should just
  run `--for pc release` as before.

## The admin board feed (design only, not built)

Today nothing depends on `report --url`: the Studio tab lives only on the undeployed branch `claude/studio-tab`.
Studio Lock 4 never makes a network call, so the kit block answers `report --url` and `--every` with a clear exit 1.
When the Studio tab goes live, the feed is the coordinator's own small program, `kit/studio_report.py`, never part of
Studio Lock:

- Every 60 seconds it runs `studio_lock report` (read only, JSON on standard output) and posts it with v3's `send()`
  rules: only to `https://admin.b7collective.com/api/studio/report`, never following a redirect, the two Cloudflare
  Access service-token values from Karim's user environment (`STUDIO_REPORT_ID`, `STUDIO_REPORT_SECRET`), never
  written anywhere else.
- From the board's answer it applies only tightening (`owner using` or `owner paused`, which anyone may ask for).
  It never loosens: the board shows the real mode and, for Normal, the words "Normal: type `owner normal` at the PC".
- The mechanism for pushing Studio Lock's status anywhere (this board, or anyone's own dashboard) is
  `studio_lock integrate add`, being added on `claude/v4-integrations`; `kit/studio_report.py` should become one
  integration made that way rather than code of its own.

## Phase 2: Studio Lock gets its own home on the PC

After Studio Lock 4 is stable on BASE and then on every chat. Not built yet; these are the steps and checks.

1. **Its own folder, installed the way any new user gets it.** `C:\B7 Collective\- Apps\Studio Lock\` next to the app
   folders, holding the standalone `studio_lock.py` (the public Studio Lock 4, no kit block), set up with the
   README's own "Set it up in two minutes" steps. It points at the same places so nothing moves:
   `STUDIO_LOCK_BOARD=C:\B7Dev\studio_board.json`, `STUDIO_LOCK_HISTORY=C:\B7Dev\studio_history.jsonl`,
   `STUDIO_LOCK_OWNER_FILE=C:\B7Dev\studio_owner.json`, `STUDIO_LOCK_HOME=C:\B7Dev\studio-lock-4`, and the same
   `config.json`. Check: `status` from the new folder shows the same board as the kit file does.
2. **The kit file becomes a thin forwarder.** `kit/studio_lock.py` turns into a short file that translates the kit's
   words (as the kit block does now) and runs the standalone file, so the launchers and every builder keep working
   unchanged. The BASE kit copy stays in place the whole time. Check: the kit tests and the rehearsal pass with the
   forwarder as the v4 side; the board, history and wait logs look the same before and after.
3. **Builders switch, one short prompt each.** Each app's agents get a short switch prompt: use
   `C:\B7 Collective\- Apps\Studio Lock\studio_lock.py` in its own words (`run -- <command>`, `--owner <app>`)
   instead of `tools/studio_lock.py --for pc`. Check: that app's history rows come from the standalone file (no kit
   block fields), and the history's per-app view replaces its wait log.
4. **Retire the kit copy** once every app's rows have come from the standalone file for a full week: the launchers
   and the forwarder go, and the kit's docs point at the Studio Lock folder. The 3.0.4 copy stays in git for the
   record.
5. The habits only v3 agents needed (the phone sheet, the wait-log mirror, the log-only `down`) end with the last v3
   agent; the standalone file never had them.
