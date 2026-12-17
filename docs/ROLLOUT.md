# Rollout notes

## The studio PC: the private folder and sandboxes

Studio Lock 4 builds from before the private folder read the person's files (person.key, priorities, lockdown, Phone
link) from the shared folder. Mixing them with this build is what makes a sandbox-writable folder unsafe, so the
order matters. On the studio PC (`C:\B7Dev`, v4 in `C:\B7 Collective\- Apps\Studio Lock\`):

1. Stop the old service (`studio_lock service uninstall`, or end the Scheduled Task) and close every dashboard.
2. Delete the old compiled copies: `%USERPROFILE%\.studio-lock\pycache` (and the home's `pycache` of any other
   STUDIO_LOCK_HOME in use).
3. Swap in the new studio_lock.py.
4. Run the first command from Karim's own terminal (for example `studio_lock status`). It makes the private folder and
   moves the person's files in: for the kit's board on `C:\B7Dev`, that is
   `%LOCALAPPDATA%\Studio Lock\private\B7Dev-<8 hex>`.
5. Check the private folder's access list: `icacls "<that folder>"` should list only Karim, SYSTEM and Administrators,
   with no inherited entries; `studio_lock status` must not say the private folder isn't safe.
6. Check v3: a v3 3.0.4 agent books and releases (`--for pc status`, a short claim, release) and sees v4's jobs.
7. Reinstall the service: `studio_lock service install` (its settings file is now in the private folder).
8. Only then run `studio_lock setup` for the sandboxes. If it says an older build could still run, finish that step
   and run it again.

**Setup may refuse for up to a day after the swap.** If the older build wrote to the board's history in the day
before step 4 (any booking or release does), setup names the last such row and says "Wait until" a time, a day after
that row: an agent may still hold a copy of the older build for that long. Make sure every copy the agents, hooks and
services use is the new one, and run setup again after that time. A refusal that names a running process or the old
service clears as soon as that process or service stops.

**Use an installed copy, not a git clone.** If studio_lock.py sits in a git work tree (a folder holding `.git`, such
as a clone of the repo), or in a folder an agent works in (a Codex project, the current folder), setup refuses to add
sandbox folders: an agent working there could change the file the hooks and the service run. Copy studio_lock.py to
its own folder (the kit's `C:\B7 Collective\- Apps\Studio Lock\`) and run setup from there.

**Native Windows has no Claude Code sandbox.** Claude Code's sandbox runs on macOS, Linux and WSL2 only, so on native
Windows setup adds only the deny rules (`permissions.deny` `Edit(...)` for the private folder and Studio Lock's own
folders); they keep Claude Code's Edit, Write and NotebookEdit tools out, but a command Claude Code runs is not held
back by them. Codex's sandbox entries apply as written.

**Rollback.** Run `studio_lock setup --undo` first (it takes the sandbox entries out while this build can still
recognize them), then stop the service, copy the files from the private folder back to where the old build kept them
(person.key, priorities.json, lockdown.json, phones.json, owner-file.json and audit.jsonl beside the board;
mode.json, dashboard-settings.json and service-env.json in the home), swap the old studio_lock.py back and reinstall
its service. The guard's "never pause again" list is `guard-allow.json` in the private folder; older builds kept it as
a flag on each hold, so after the swap run the old build's `studio_lock guard allow` once for each hold that file
still lists (or the guard may pause those jobs again).
