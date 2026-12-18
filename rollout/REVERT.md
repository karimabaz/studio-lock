# Going back to Studio Lock 3: the coordinator's checklist

The coordinator reverts by itself, with Karim's standing rollout yes, at the first sign of trouble. Nothing here
needs anyone at the PC or a word typed there. The coordinator works through its file bridge (read and write files in
`C:\B7 Collective\- Apps\BASE` and `C:\B7Dev`) and through git.

## 1. Look first (read only, a minute)

These are what Studio Lock 4's `revert-check` checks, read straight from the files:

| Look at | If | Then |
|---|---|---|
| `C:\B7Dev\lockdown.json` | it exists (Karim broke the glass) | Don't revert now: v3 would keep the "paused" switch with no `restore`. Tell Karim; revert after he runs `restore`. |
| `C:\B7Dev\paused.json` | `items` is not empty | Revert anyway: each paused job's own run is a Studio Lock 4 process and keeps its loaded code, so it still resumes the job by itself. Note the jobs and check later that they ended. |
| `C:\B7Dev\studio-lock-4\tickets\*.json` | any `"state"` is `waiting` or `running` | Revert anyway: they finish on Studio Lock 4's loaded code. Waiting ones keep their place only while their runner lives. |
| `C:\B7Dev\studio_board.json` | a booking names `phone` in `resources` | Prefer to wait for it: after the revert v3 sees the phone's sheet, which the kit block wrote, so it is safe, but a v3 agent that was already waiting may not look again for a few minutes. |
| `C:\B7Dev\studio_board.json` | bookings with `"cpu": 0` and `soft_cpu` | v3 reads soft cores as 0, so while those Studio Lock 4 jobs still run, v3 may book more cores than are free (memory is still counted right). Revert anyway if something is wrong; otherwise wait for them to finish. |
| Studio Lock 4's own switch file, `C:\B7Dev\studio-lock-4\mode.json` | it says `using` or `paused` | Nothing at the revert (see below). |
| The background service | never installed in this rollout | Nothing. |

## 2. Put v3 back at once (the one step)

Write the kept v3 file over the live one through the file bridge, byte for byte, to a temporary file in the same
folder first and then renamed over the live one (no agent ever reads a half-written file):

- Target: `C:\B7 Collective\- Apps\BASE\studio_lock.py`
- Content: `kit/studio_lock_v3.py` from `claude/studio-lock-v4-kit` with a UTF-8 BOM and CRLF line endings, exactly as
  the PC's sync writes it: 78,957 bytes, SHA-256 `daddcec5b5628eea3bd144e22011d7f84ef19a03d8e1ee832c50f09b1176e8e6`.
  In Python: `b"\xef\xbb\xbf" + data.replace(b"\r\n", b"\n").replace(b"\n", b"\r\n")`. Check the hash before
  writing and read the file back after.

If the file bridge is down, step 3 alone reverts within the hour (the PC's sync brings the git copy).

From the next command on, every agent runs v3 again. Jobs Studio Lock 4 started keep running and release normally on
the same board; a v4 command that was waiting its turn finishes on the code it already loaded.

If someone is at the PC and asked to do it by hand instead, the same step in PowerShell (Windows Terminal's default):

```
Copy-Item -Force "C:\B7Dev\studio-lock-4\studio_lock_v3_backup.py" "C:\B7 Collective\- Apps\BASE\studio_lock.py"
```

and in cmd:

```
copy /Y "C:\B7Dev\studio-lock-4\studio_lock_v3_backup.py" "C:\B7 Collective\- Apps\BASE\studio_lock.py"
```

(The coordinator writes that backup, the same bytes, through the file bridge before the swap.)

## 3. Keep it back (git)

The PC syncs the shared file from the kit branch within the hour, so the coordinator puts v3 back there too, or v4
returns by itself:

- On `claude/studio-lock-v4-kit`: a commit that copies `kit/studio_lock_v3.py` over `kit/studio_lock.py` (the file
  becomes byte-identical to 3.0.4 in git) and moves `kit/test_studio_lock_v3.py` back to `kit/test_studio_lock.py`.
- Fast-forward `claude/claude-code-kit` to it. That is the coordinator's step, with Karim's standing rollout yes. No
  force push, no history rewritten.

Then message Karim in one line: Studio Lock is back on 3.0.4, why, and what is next.

## 4. Check (read only)

- If a Studio Lock 4 dashboard page is open on the PC, it keeps showing Studio Lock 4's page until it is closed or
  reloaded; tell Karim to close it (v3 has its own `dashboard`).

- The live file's SHA-256 is `daddcec5b5628eea3bd144e22011d7f84ef19a03d8e1ee832c50f09b1176e8e6` again, after the next
  hourly sync too.
- New rows in `C:\B7Dev\studio_history.jsonl` say `"v": 3`; no Traceback in builder reports; the board still reads as
  a v3 board (`"version": 3`).

## Studio Lock 4's own switch file

Studio Lock 4 writes Karim's switch to two files: the kit's `C:\B7Dev\studio_owner.json` (which v3 reads) and its own
`C:\B7Dev\studio-lock-4\mode.json`, and it obeys the stricter of the two. At a revert nothing needs doing: both files
hold the same choice, and v3 reads only the kit's. But if Karim later loosens the switch with v3 (`owner normal`),
only the kit's file changes, and a stale "using" in `mode.json` would come back with the next Studio Lock 4.

So, **before any later re-rollout**, the coordinator copies `C:\B7Dev\studio_owner.json` over
`C:\B7Dev\studio-lock-4\mode.json` through the file bridge. That is Karim's own latest choice, not a loosening by an
agent, and it needs no word typed. The kit edition's `revert-check` names this file when it isn't normal.
