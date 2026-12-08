# Studio Lock

A sign-out sheet for the shared tools and devices on one computer.

By Karim Baz.

## Why

I've got multiple AI agents working on different projects at the same time on the same computer, sharing the same tools, software, and a test device that's plugged in. They kept clashing over those resources: two heavy jobs starting at once, one agent grabbing the device while another was mid-test.

So each agent now signs out what it's using, signs it back in when it's done, and checks before it touches anything. Nothing gets interrupted. This is a generic version you can set up for your own machine.

## What it does

- **One slip per resource.** You decide what counts as a resource: the graphics card, a heavy app, a local AI model, a phone or tablet plugged in for testing, anything only one job should use at a time.
- **Check, sign out, sign back in.** An agent checks a resource, signs it out with its name and what it's doing, and signs it back in when the job ends, even if the job fails.
- **No two winners.** If two agents try to sign out the same thing at the same moment, exactly one gets it.
- **All or nothing.** A job that needs two resources gets both or neither, so two agents can't each end up holding half of what the other needs.
- **No waiting forever on a crash.** If the job that signed something out is no longer running, or it's far past its own time estimate, the slip is cleared automatically.
- **Catches jobs that skipped the sheet.** For each resource you can list process names. If one of them is running without a slip, the resource counts as busy.
- **Never touches another agent's work.** An agent can only sign in its own slips, and nothing ever stops another agent's process. Waiting is always the answer.

One Python file, standard library only. Python 3.8 or newer on Windows, macOS, or Linux.

## Setup

1. Copy `studio_lock.py` somewhere every agent can reach.
2. Write an example config, then edit it to list your own resources:

   ```
   python studio_lock.py init
   ```

   The config lives at `~/.studio-lock/config.json`:

   ```json
   {
     "wait_seconds": 60,
     "grace_minutes": 60,
     "resources": {
       "gpu": {
         "note": "Anything that loads the graphics card for more than a minute.",
         "processes": ["replace-with-a-process-name"]
       },
       "test-device": {
         "note": "A phone or tablet plugged in for testing."
       }
     }
   }
   ```

   - `processes`: optional words to look for in running process names and command lines. If a match is running without a slip, the resource counts as busy. Leave it out for things like devices.
   - `wait_seconds`: how often a waiting job checks again.
   - `grace_minutes`: extra time past a job's own estimate before its slip counts as stale.

3. Tell your agents to use it (see below).

## Use

Run a job. It waits until everything it needs is free, signs it all out, runs your command, and signs it all back in when the command ends, even if it fails:

```
python studio_lock.py run gpu --owner project-a --job "render the scene" --minutes 20 -- <your command>
```

See what's free:

```
python studio_lock.py status
python studio_lock.py status gpu test-device --json
```

For a job you start some other way, like an app window, sign out and sign in by hand:

```
python studio_lock.py claim test-device --owner project-a --job "device tests" --minutes 15 --pid <the app's process id>
python studio_lock.py release test-device --owner project-a
```

Useful options:

- `--no-wait`: give up right away if something is busy (exit code 2) so the agent can do other work and come back.
- `--timeout <minutes>`: stop waiting after this long.
- `--all` (with `release`): sign in everything this owner holds.
- Set `STUDIO_LOCK_OWNER` once per agent instead of passing `--owner` every time.

Exit codes: `0` done or free, `1` busy (from `status`), `2` not signed out.

## Telling your AI agents

Paste something like this into each agent's instructions file (for example `AGENTS.md` or `CLAUDE.md`), with your own resource names and owner:

```
Shared tools and devices on this computer are signed out with Studio Lock (studio_lock.py).
- Your owner name is: project-a
- Before using any resource listed by `python studio_lock.py status`, check it.
- Start heavy jobs with: python studio_lock.py run <resources> --owner project-a --job "<what>" --minutes <estimate> -- <command>
- If something is busy, do other work and check again later. Use --no-wait if you'd rather not wait.
- Sign in what you signed out as soon as you're done. Never sign in, edit, or delete another owner's slip, and never stop another owner's process.
```

## How it works

Each resource gets a small file in `~/.studio-lock/locks/` holding who signed it out, the job, when it started, the time estimate, the process id, and the computer's name. Signing out writes the slip to a temporary file and then moves it into place with an operation that fails if a slip is already there, which is why two agents can never both win. Stale slips are moved aside and double-checked before they're removed, so a fresh claim that lands at the same moment is never lost.

Set `STUDIO_LOCK_HOME` to keep the config and slips somewhere else, for example a folder every user account on the machine can write to.

## Limits

- It only works if everyone uses it. It's a shared agreement, not something the operating system enforces.
- It's built for one computer. Slips in a shared network folder will mostly work, but process checks only see the local machine, so slips from other computers clear only by time.
- Process-name matching is simple word matching. Pick words specific enough not to catch unrelated programs.

## Make it yours

It's one readable file, so change whatever you need: add resources, change the waiting behavior, log to a file, or send a notification when something frees up. The tests in `tests/` cover the main behavior; run them after changes:

```
python -m unittest discover tests
```

## About

I designed Studio Lock for my own setup, where several AI agents share one computer, and built it with an AI coding assistant. Sharing it in case it helps with yours.

## License

MIT. See [LICENSE](LICENSE).
