# Studio Lock 4.0.0 beta 1

This is a beta, published as a pre-release so people can try version 4 and report back, Mac and Linux users
especially. **Studio Lock 3 is still the stable version.** If you want something that just works today, use Studio
Lock 3 from the [README](https://github.com/karimabaz/studio-lock#studio-lock-3-use-this-today).

Studio Lock is for people who run several AI coding agents on one computer. Each agent thinks it owns the machine: two
of them start a build at once, they fight for RAM, the computer chokes, and one grabs the test phone in the middle of
another one's test. Studio Lock is one Python file your agents run their heavy jobs through (tests, builds, renders,
local models, anything that uses a device). A job that fits starts at once. A job that doesn't gets a busy answer
right away, with the measured reason, so the agent does other work and tries again.

One file, nothing to install beyond Python 3.8 or newer, no account, no telemetry, no admin rights.

## What's new in version 4

### Admission by measured memory, not by bookings

Studio Lock 3 holds back a quarter of the cores and memory and admits jobs by adding up bookings. That held jobs back
while memory sat free. Version 4's rules are on for every agent by default, and they set nothing aside:

- **You come first: agent jobs run at lower priority** (below normal on Windows, nice 5 on Mac and Linux), so your own
  apps get the processor the moment they need it.
- **A job starts when measured free memory stays above a floor**: 10% of the computer's memory or 4 GB, whichever is
  larger (60% of the memory on computers under about 7 GB), plus a margin when free memory is falling fast. On Windows
  the commit limit is checked the same way.
- **Unified memory is treated as one pool.** On Apple silicon and AMD Strix Halo class machines, where graphics and
  the processor share memory, graphics jobs fall under the same memory rules.
- **Every wait names its numbers**, for example "starting now would leave 3.1 GB of memory free, below the 6.4 GB
  floor".
- While you are at the computer, a processor or disk that stays saturated for 10 seconds holds new heavy starts.
  Arriving at the desk never pauses or slows a running job.

### The memory guard

When memory stays critically short, the guard pauses the fastest-growing job Studio Lock started and resumes it by
itself once memory recovers. It never ends a job. It also holds new starts, and asks an idle local model server to
unload its models through the server's own command. `studio_lock guard ask` makes it pause and wait for you;
`studio_lock guard off` turns it off.

### More things only one job can use

Besides devices and tools you name (a test phone, a tablet, ComfyUI, Blender, a local model server), version 4 knows
the desktop (mouse, keyboard and screen, for computer-use and browser agents), the clipboard, and the graphics card's
video encoders.

### The dashboard: four tabs, and your phone's browser

`studio_lock dashboard --open` opens the dashboard on your own computer. It needs no terminal window kept open.

- **Overview:** what runs, the line in the order it starts (with why each job waits, and for how long), the memory
  floor no job may take, free disk, devices, and each agent session (working, needs you, done).
- **Insights:** measured detail over 24 hours, 3 days or 7 days: jobs per day, busy against idle, waits by cause,
  booked against actually used, and heat and output (watch only).
- **Recommendations:** ranked changes to Studio Lock's own settings, each with its measured size. Nothing changes from
  this tab.
- **History:** every job and decision, filtered by project, type and time, 50 to a page, with "Export everything" to
  a file on your computer.

"Open on your phone" (or `studio_lock phone web`) shows a QR code; your phone's browser opens the same dashboard over
your private Tailscale network, no app needed. Without Tailscale it explains the setup instead and opens nothing.

Every switch on the page asks first, and switching back to "Share it" is confirmed in a box on your own screen.

### Measuring the machine, and `studio_lock insights`

Once a minute, while the background service or the dashboard runs, Studio Lock takes one cheap look at the whole
machine and keeps hourly totals (about 0.6 KB an hour). `studio_lock insights` reads those and the job history and
says how many jobs finished per day, how much capacity sat idle, why jobs waited and for how long, how much heavy work
ran outside Studio Lock, and a short ranked list of Studio Lock changes that could raise output. It is computed on
your computer and sent nowhere. `"machine_rollup": false` in the config turns the measuring off. Every field and unit
is in [docs/METRICS.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/METRICS.md).

### The AI Intake Form

Agents can tell Studio Lock what they know when they ask for a turn. Every field is optional, a job is never refused
for leaving one out, and the reply names what was missing: `--mem` and `--gpu-mem` (memory the job will use),
`--minutes`, `--estimate guess|measured`, `--model-file` (only its size on disk is read), `--blocking
none|step|project`, `--flex`, `--pausable yes|no`, `--ready-by`, and `--agent`, `--model`, `--effort`. Studio Lock
blends those answers with what similar jobs really used and keeps score of how close each agent's claims were. The
routing that acts on the answers is on by default; `studio_lock intake-routing off`, at your own terminal, turns it
off, and then Studio Lock only records what it would have done.

### The route hook, for five agent tools

Instructions can be forgotten, for example after a long session is compacted; a hook runs every time. `studio_lock
setup` now installs a hook for Claude Code, OpenAI Codex, Google Antigravity, Hermes Agent and OpenClaw that runs
before the agent's shell command. A heavy command (a build, a test suite, a render, a local AI model, by the same
rules `studio_lock run` uses) comes back as `studio_lock run --to-stderr -- <command>`. Like existing rewriting
hooks such as RTK, it falls back to the command as written whenever in doubt; by Studio Lock's own cautious choice,
it rewrites only what it is sure of (one simple command, or `cd DIR && ` and one) and passes everything else through
unchanged: light commands, pipes, chains, loops and subshells. It never stops a command. On
Windows it rewrites only programs that resolve to a real `.exe` for now. The hook never decides a permission, steps
aside where your own Claude Code `deny` or `ask` rule or Codex `forbidden` or `prompt` rule matches the command, reads
only the command, and lets the command run as it is if anything goes wrong. `STUDIO_LOCK_HOOK=note` or `=off` in the
tool's environment turns it down. OpenClaw's hook is a plugin you link yourself with `openclaw plugins install
--link` (setup never edits OpenClaw's config). Each tool's format, limits and sources are in
[docs/HOOKS.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/HOOKS.md).

### Run size: which test and build runs pass on this machine

`studio_lock insights --run-size [--project P]` (and a Run size card on the Insights tab) shows which sizes of test or
build run passed most often on this computer, per project and tool: by run length and peak memory, and by scope and
test count when agents give `--scope file|module|package|suite` and `--tests N`. It shows pass rates, failures that
passed on a rerun of the same commit, timeouts, commits run over and over (the stuck-in-a-loop sign) and failures that
came with something only Studio Lock could see, such as memory pressure. A "sweet spot" appears only once two bands
each have 20 or more runs in the last 14 days. It is what this machine measured, never a rule: nothing orders or
admits jobs by it, and Studio Lock never stops a job at an agent's own `--timeout`.

### Also new

- **One-step setup with a clean undo.** `studio_lock setup` finds the agent tools on the computer, shows every change
  as a diff, and prints how to undo it, the route hook included. It also lets Codex's sandbox and Claude Code's optional sandbox write Studio
  Lock's shared folder, while your own settings sit in a private folder that setup keeps out of every sandbox.
- **Which agent ran it.** The history records which AI tool ran each job (Claude Code, Codex, Antigravity, Cursor,
  Gemini CLI, GitHub Copilot, OpenCode, Amp, Cline and others), so you can compare waits, run times and failures by
  agent and model.
- **A background service** for your login only, with no admin rights.
- **`studio_lock bench`** runs the same mock workload with and without Studio Lock on your computer and gives you a
  result card. It never turns Studio Lock off for your real agents. See [BENCH.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/BENCH.md).
- **Heat and fan readings per job** (Windows for now), watch only: heat never changes whether a job runs.
- **Dashboard integrations:** `report --format prometheus`, `report --out FILE`, and `/metrics` on the local page. See
  [INTEGRATE.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/INTEGRATE.md).
- **Phone link** for B7 Launcher on Android, off until you turn it on (needs Python 3.13 or newer). See
  [PHONE-LINK.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/PHONE-LINK.md).

## Version 4's rules are the default

Every agent gets version 4's rules for who starts when (the memory floor with nothing set aside, the memory guard's
pausing, the planner and the Intake Form's routing) as soon as the file is in place, and the first line of `status`
says which rules agents get. To keep Studio Lock 3's rules with the version 4 file, set `STUDIO_LOCK_V4_OWNERS=none`
where your agents and your terminal get their environment; everything else above still works. A comma separated list
of owners gives version 4's rules to those agents only.
[docs/ROLLOUT.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/ROLLOUT.md) has the details.

## Install

**Coming from Studio Lock 3:** follow [docs/UPGRADE.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/UPGRADE.md). It keeps a copy of Studio Lock 3, swaps the
file, and shows how to go back. Your board and history stay where they are, and your agents' Studio Lock 3 commands
keep working.

**New to Studio Lock:**

1. Download `studio_lock.py` from this release into its own folder (for example `C:\StudioLock` on Windows or
   `~/studio-lock` on Mac or Linux). Use a copy in its own folder, not a git clone: setup won't add sandbox folders
   for a file that sits inside a git work tree or an agent's project.
2. From your home folder, run:

   ```
   python studio_lock.py setup --dry-run     show every change, write nothing
   python studio_lock.py setup               make the changes, print each one and how to undo it
   python studio_lock.py dashboard --open    the live page
   ```

   with the full path to `studio_lock.py`. On Mac and Linux use `python3`; on Windows, if `python` isn't found, try
   `py`.

## Undo

```
python studio_lock.py setup --undo
```

Undo takes out what setup added, including the background service and its shortcuts. It removes only Studio Lock's own
text from each file and leaves everything else as it was. Then delete `studio_lock.py` and Studio Lock's folders
(`~/.studio-lock` and `~/.studio-lock-private`) if you want nothing left. To go back to Studio Lock 3 instead, see
[docs/UPGRADE.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/UPGRADE.md).

## Not tested yet

- **Real Macs and real Linux machines.** Daily use is on one Windows PC. The automated test suite runs on Windows (x64
  and Arm), macOS on Apple silicon and Linux (x64 and Arm), but nobody has run version 4 on a real Mac or Linux setup
  yet. That's the main thing this beta is for.
- **The phone's browser link through a Windows firewall.** It hasn't been tried with Windows Firewall or other
  firewalls between the phone and the PC.
- **NVIDIA DGX Spark and RTX Spark** are covered only by tests that feed Studio Lock their documented readings, not by
  real hardware.
- **The route hook inside the real agent tools.** Each tool's part was checked against its current documentation (and,
  for Codex and Hermes, its source code) and tested with stand-ins, but none of it has run live inside Claude Code,
  Codex, Antigravity, Hermes or OpenClaw yet.

## Known limits

- **It's an agreement, not enforcement.** Agents have to run their jobs through it. The operating system doesn't stop
  an agent that ignores it, and an agent running as you can edit your files. Studio Lock keeps honest agents honest;
  it is not a wall against hostile software.
- **One computer.** Bookings and device checks only see this machine.
- **Estimates start rough.** A job's size is a guess until it has run a few times.
- **Some readings are Windows only for now** (heat and fan). macOS gives no graphics busy reading without admin, so
  Studio Lock leaves it out there.
- **Intel Macs aren't supported.** On a Mac, version 4 needs Apple silicon.
- **Claude Code has no sandbox on native Windows**, so there setup adds only deny rules for Studio Lock's private
  folders; they keep Claude Code's edit tools out but don't hold back a command it runs.
- **The route hook leaves some things alone:** programs you add in `catalog.json` (`studio_lock run` still knows
  them), launching a phone emulator and `adb install`, and, in OpenClaw, commands for a sandbox or another node.

## What to report, and how

[Open an issue](https://github.com/karimabaz/studio-lock/issues/new) with:

- your system and version, chip, memory size and Python version
- which AI agents you ran, and how many at once
- the output of `studio_lock.py selftest`
- what you saw: a job that waited when it shouldn't have, one that didn't wait when it should, anything that was slow
  or confusing, and anything that went wrong moving over or going back

A bench share file (`studio_lock bench`, then `bench --export`) helps if you made one. Studio Lock never sends anything
anywhere, so read anything you paste first and share only what you're comfortable sharing.

## Privacy

- **No account, no cloud, no telemetry.** Studio Lock never starts a network connection. There is no B7 server and no
  relay.
- **The dashboard listens only on 127.0.0.1**, opens when you ask for it, and closes after 30 minutes unused.
- **The phone's browser view** listens only on this computer's private Tailscale address, only after you pair a phone
  or press the button, and every request needs that phone's own key. **Phone link** is off until you turn it on,
  answers only your own networks' addresses, and is encrypted with a key only your paired phone and your computer have.
- **It never reads or stores agent tokens, API keys or model traffic.** The route hook reads only the command, never
  the prompt, chat or transcript some tools send along with it. Job names and commands it keeps are redacted
  (anything that looks like a token, password or key becomes `***`).
- **A job's output doesn't linger.** What a job prints can hold a secret, so a finished ticket's output is removed 15
  minutes after its agent reads the result, and a day after it was last written at most; never while the job runs.
- **Your numbers stay on your computer.** `studio_lock export --month YYYY-MM` and `studio_lock bench --export` write
  a file on your own computer (the bench's share file leaves out your computer's name, your user name and your paths;
  the monthly export keeps owner and job names, redacted). Studio Lock never sends either one.
- **It never stops a job on its own.** The memory guard pauses and resumes; only you can stop jobs
  (`studio_lock break-glass`, confirmed at your own terminal). The one exception is cleanup: a program that a finished
  job left running is stopped only once it sits idle.
- **No admin rights.** Setup and the background service run for your login only.

Free and open source under the Apache License 2.0. Studio Lock by B7. Copyright B7 Collective LLC.
