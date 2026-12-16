# Going back to Studio Lock 3: the checklist

One step puts v3 back (step 3). Steps 1 and 2 make sure v3 doesn't inherit something only Studio Lock 4 can undo;
they match what `revert-check` checks, plus two things it can't see. Run every command in **Windows Terminal,
PowerShell or cmd** on the studio PC (not Git Bash): some of them are yours alone and ask you to type a word back.

`SL` below is `python "C:\B7 Collective\- Apps\BASE\studio_lock.py"` (the shared file, still Studio Lock 4).

## 1. Ask Studio Lock 4 what is left

```
SL revert-check
```

Exit 0 and "nothing to do before swapping back to Studio Lock 3": go to step 2. Otherwise it lists one line per item.
Do each, then run it again until it says nothing:

| revert-check says | Do | Why |
|---|---|---|
| the background service is installed | `SL service uninstall` | v3 has no service. (Left installed it stops by itself, but a clean PC is better.) |
| a job is paused (owner, job, booking ID) | `SL guard resume ID` | v3 can't resume a job the memory guard paused. |
| the glass is broken | `SL restore` | v3 would stay paused for good. |
| tickets wait or run | wait for them, or `SL ticket cancel ID` for waiting ones | they finish on Studio Lock 4's code; a waiting one keeps its place only while its runner lives. |

## 2. Two things revert-check can't see

- **Phone jobs running on v4.** `SL --for pc status`: if a running job names `phone`, wait for it to end. After the
  revert, v3 agents check only the phone's own sheet and wouldn't see it.
- **Your switch.** If you set `using` or `paused` with Studio Lock 4, v3 reads the same `C:\B7Dev\studio_owner.json`
  and keeps it. Nothing to do unless you want it changed (`owner normal` with v3, after step 3).

## 3. Put v3 back (the one step)

```
copy /Y "C:\B7Dev\studio-lock-4\studio_lock_v3_backup.py" "C:\B7 Collective\- Apps\BASE\studio_lock.py"
```

From the next command on, every agent runs v3 again. Jobs Studio Lock 4 started keep running and release normally on
the same board; a v4 command that was waiting its turn finishes on the code it already loaded.

## 4. Keep it back

The PC syncs the shared file from the kit branch within the hour, so the coordinator must put v3 back there too, or
v4 returns by itself: on B7Collective/base, a commit on `claude/claude-code-kit` that copies `kit/studio_lock_v3.py`
over `kit/studio_lock.py` (or `git revert` of the swap commit). Then message Karim that v3 is back.

## 5. Check

```
python "C:\B7 Collective\- Apps\BASE\studio_lock.py" version
python "C:\B7 Collective\- Apps\BASE\studio_lock.py" --for pc status
```

`version` says `Studio Lock 3.0.4`; `status` shows the board as before, with no error.

Studio Lock 4's own folder `C:\B7Dev\studio-lock-4` and its files beside the board (`audit.jsonl`, `guard.json`,
`paused.json`, `lockdown.json`) can stay: v3 ignores them, and they are there for the next try.
