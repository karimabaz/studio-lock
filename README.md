# Studio Lock

A sign-out sheet for the shared tools and devices on one computer.

By Karim Baz.

## Why

I've got multiple AI agents working on different projects at the same time on the same computer, sharing the same tools, software, and a test device that's plugged in. They kept clashing over those resources: two heavy jobs starting at once, one agent grabbing the device while another was mid-test.

So each agent now signs out what it's using, signs it back in when it's done, and checks before it touches anything. Nothing gets interrupted. This is a generic version you can set up for your own machine.

## Getting started

**What you need:** AI agents that run on your own computer (coding agents like Claude Code, Codex, Cursor or Antigravity, or your own scripts), and Python 3.8 or newer, which most agents can install for you if it's missing. Agents running in the cloud can't see your computer's tools or devices, so this is only for agents working on your machine.

**The idea:** there's one copy of Studio Lock in one folder on your computer, and every agent uses that same copy. That shared copy is how they see each other's sign-outs.

### Option 1: let your first agent do it (easiest)

Open any one of your agents and paste this:

```
Set up Studio Lock on this computer from https://github.com/karimabaz/studio-lock.
1. Download studio_lock.py into one shared folder: C:\StudioLock on Windows, or ~/studio-lock on Mac or Linux. Install Python 3.8 or newer first if it isn't installed.
2. Run `python studio_lock.py detect --write` from that folder to find the tools and devices on this computer.
3. Ask me if there's anything shared it didn't find, and add those with `python studio_lock.py add`.
4. Add the rules from the README's "The rules to give your agents" section to your own instructions file, with the full path to studio_lock.py and your owner name: project-a.
5. Show me what's in the config, and tell me the exact message to give my other agents.
```

It sets everything up and hands you a short message for the rest.

### Then, for each of your other agents

Paste this into each one, with its own owner name and the folder you used:

```
This computer uses Studio Lock to share tools and devices between agents. It's installed at C:\StudioLock\studio_lock.py (or ~/studio-lock/studio_lock.py).
Read the README at https://github.com/karimabaz/studio-lock and add the rules from its "The rules to give your agents" section to your instructions file. Your owner name is project-b.
```

The owner name is just a label so everyone can see who has what. Use the project's name, or anything that tells your agents apart.

### Option 2: set it up yourself

1. Make a folder: `C:\StudioLock` on Windows, or `studio-lock` in your home folder on Mac or Linux.
2. On this page, click `studio_lock.py` in the file list, then the download button (the arrow pointing down, above the code), and save it into that folder.
3. Open a terminal in that folder (on Windows: open the folder, click the address bar, type `cmd`, press Enter) and run `python studio_lock.py detect --write`. If Windows says Python isn't found, try `py` instead of `python`, or install it from python.org.
4. Give each agent the message under "Then, for each of your other agents" above.

## An example setup

Say your computer has:

- an Android phone plugged in over USB for testing
- ComfyUI for images
- Ollama for local language models

Run:

```
python studio_lock.py detect
```

```
comfyui              ComfyUI image and video workflows.
ollama               Ollama local language models.
gpu                  The graphics card: any heavy local AI or render job.
phone-pixel-9        Android device over adb (Pixel_9).
Run with --write to add these to ~/.studio-lock/config.json
```

Then `python studio_lock.py detect --write` saves them. Now an agent that wants to generate images signs out ComfyUI and the graphics card:

```
python studio_lock.py run comfyui gpu --owner project-a --job "generate 20 images" --minutes 30 -- python make_images.py
```

Another agent that wants to test on the phone signs out the phone:

```
python studio_lock.py run phone-pixel-9 --owner project-b --job "install and test the app" --minutes 15 -- ./run_device_tests.sh
```

Both can run at the same time, because they need different things. If a third agent asks for the graphics card while the first job is running, it waits, then goes as soon as the first one signs back in. Each `run` signs everything back in when the command ends, even if it fails.

## Detection

Studio Lock looks for common tools that should run one job at a time and for connected devices:

- **Tools:** ComfyUI, Ollama, LM Studio, llama.cpp, Stable Diffusion web UI, InvokeAI, Blender, DaVinci Resolve, Godot, Unity, Unreal. It checks whether the command is installed, the program is running, or its usual folder exists.
- **The graphics card:** when it finds any of those tools, it adds a `gpu` resource that covers all of them.
- **Devices:** Android phones and tablets through `adb` (USB or wireless debugging), and iPhones and iPads through `idevice_id` if libimobiledevice is installed.

**It keeps itself up to date.** With `auto_detect` on (the default), every `status`, `claim`, and `run` adds anything new it finds, like a phone you just plugged in or a tool you just installed. It only ever adds. It never removes anything and never changes an entry you wrote or edited yourself.

`status` also tells you when a device in the config isn't connected right now.

## When it can't find something

Detection only knows common tools. For anything else, add it yourself, or have your agent do it:

```
python studio_lock.py add my-renderer --process myrender --note "Our in-house renderer"
python studio_lock.py add tablet --adb-serial R52W30ABC --note "The test tablet"
python studio_lock.py add printer --note "The 3D printer"
```

- `--process` is a word that appears in the program's process name or command line, so Studio Lock can tell when it's running without a slip. Repeat it for more words.
- A resource doesn't need any process words. A printer or a shared license works as a plain sign-out slip.
- `remove NAME` takes something out of the config. To stop detection from adding it back, set `"auto_detect": false`.

## Everyday commands

See what's free:

```
python studio_lock.py status
python studio_lock.py status gpu --json
```

Run a job (waits, signs out, runs, signs back in):

```
python studio_lock.py run RESOURCE [RESOURCE ...] --owner NAME --job "what it is" --minutes ESTIMATE -- COMMAND
```

For a job you start some other way, like an app window, sign out and back in by hand:

```
python studio_lock.py claim phone-pixel-9 --owner project-a --job "manual testing" --minutes 20 --pid <the app's process id>
python studio_lock.py release phone-pixel-9 --owner project-a
```

Options:

- `--no-wait`: give up right away if something is busy (exit code 2), so the agent can do other work and come back.
- `--timeout <minutes>`: stop waiting after this long.
- `release --all --owner NAME`: sign in everything this owner holds.
- Set `STUDIO_LOCK_OWNER` once per agent instead of passing `--owner` every time.

Exit codes: `0` done or free, `1` busy (from `status`), `2` not signed out.

## The rules to give your agents

Each agent needs these in its instructions file (for example `AGENTS.md`, `CLAUDE.md`, or whatever your agent reads at the start of each session). Replace the path and the owner name:

```
Shared tools and devices on this computer are signed out with Studio Lock.
- Studio Lock is at: C:\StudioLock\studio_lock.py   (use this full path in every command below)
- Your owner name is: project-a
- Before using a shared tool or device, run `python <path> status` and check it.
- Start jobs that use them with: python <path> run <resources> --owner project-a --job "<what>" --minutes <estimate> -- <command>
- If something is busy, do other work and check again later, or use --no-wait.
- If you install or connect something new that it doesn't find on its own, add it with `python <path> add`.
- Sign in what you signed out as soon as you're done. Never sign in, edit, or delete another owner's slip, and never stop another owner's process.
```

## The config

It lives at `~/.studio-lock/config.json`. Detection and `add` write it for you, but you can edit it directly:

```json
{
  "auto_detect": true,
  "wait_seconds": 60,
  "grace_minutes": 60,
  "resources": {
    "ollama": {"note": "Ollama local language models.", "processes": ["ollama"]},
    "phone-pixel-9": {"note": "The test phone.", "adb_serial": "ABC123"}
  }
}
```

- `wait_seconds`: how often a waiting job checks again.
- `grace_minutes`: extra time past a job's own estimate before its slip counts as abandoned.
- Entries marked `"auto": true` were added by detection, which may add process words to them later. `add` removes the mark for you; if you edit an entry by hand, delete the mark and detection leaves it alone.

Set `STUDIO_LOCK_HOME` to keep the config and slips somewhere else, for example a folder every user account on the machine can write to.

## How it works

Each resource gets a small file in `~/.studio-lock/locks/` holding who signed it out, the job, when it started, the time estimate, the process id, and the computer's name.

- **No two winners.** Signing out writes the slip to a temporary file and then moves it into place with an operation that fails if a slip is already there. If two agents try at the same moment, exactly one gets it.
- **All or nothing.** A job that needs two things gets both or neither, so two agents can't each end up holding half of what the other needs.
- **No waiting forever on a crash.** If the job that signed something out is no longer running, or it's far past its own estimate, the slip is cleared automatically.
- **Catches jobs that skipped the sheet.** If a resource's program is running without a slip, it counts as busy.
- **Never touches another agent's work.** An agent can only sign in its own slips, and Studio Lock never stops anyone's process.

One Python file, standard library only. Python 3.8 or newer on Windows, macOS, or Linux.

## Limits

- It only works if everyone uses it. It's a shared agreement, not something the operating system enforces.
- It's built for one computer. Process checks and device checks only see the local machine.
- Process matching is simple word matching. Pick words specific enough not to catch unrelated programs.

## Make it yours

It's one readable file. Add tools to the detection list (`CATALOG` near the top), change the waiting behavior, log to a file, or send a notification when something frees up. Run the tests after changes:

```
python -m unittest discover tests
```

## About

I designed Studio Lock for my own setup, where several AI agents share one computer, and built it with Claude. Sharing it in case it helps with yours.

## License

MIT. See [LICENSE](LICENSE).
