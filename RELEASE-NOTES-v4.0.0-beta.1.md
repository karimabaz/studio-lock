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
itself once memory recovers. When only paused jobs are left, one goes on while there is room. It never ends a job. It also holds new starts, and asks an idle local model server to
unload its models through the server's own command. The Memory guard setting on the dashboard (or `studio_lock guard
ask` and `guard off`) makes it pause and wait for you, or turns it off.

### More things only one job can use

Besides devices and tools you name (a test phone, a tablet, ComfyUI, Blender, a local model server), version 4 knows
the desktop (mouse, keyboard and screen, for computer-use and browser agents), the clipboard, and the graphics card's
video encoders.

### The dashboard: always on, and everything you do is on it

Open it with the **Studio Lock** icon on your desktop, in your Start menu, in Applications in your home folder (Mac) or
in your applications menu (Linux), or by double-clicking `studio_lock.py`. The first double-click sets Studio Lock up
(see Install). No terminal window stays open.

- **Always on.** Once someone opens it, the page stays available while Studio Lock runs, only on this computer
  (127.0.0.1), and a tab you leave open keeps working after sleep, after you put a newer `studio_lock.py` in place
  and after a restart (the background service opens it again). A computer where nobody opened it opens no port.
  To have it close when unused, pick "Close the dashboard when I'm not using it" in Customize: after 30 minutes,
  2 hours or 8 hours.
- **What you do day to day is on the page.** After setup, your everyday actions have a place on the dashboard (the
  few that stay commands are under Known limits). Each is confirmed with a Studio Lock box on your own screen (Yes or
  No, No the default, one at a time, and a one-minute pause after a No): once per page for your settings and the
  line, and every time for anything that gives agents more room, stops something, moves files to the trash or opens
  a port. The page shows a command only where no box can open (a computer with no desktop session: a headless
  machine, or only SSH).
  [docs/GUI-COVERAGE.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/GUI-COVERAGE.md) lists every
  action, where it is and how it is confirmed.
- **One click to reorder.** Drag a waiting job or use its arrows. The first time, the box names two words the page
  shows; click Yes and that one page may reorder the line, set project priorities and save its settings until you
  close or reload it. Nothing to type. In Auto a move is a nudge; in My order your order is the line. Only you can
  reorder, never an agent.
- **Project priorities.** Every project that used Studio Lock in the last 7 days gets Low, Normal, High or Urgent
  (Normal by default), for every job of that project whichever AI runs it. High and Urgent jobs go ahead of lower ones,
  and a lower job may pause (never stop) to make room; Low jobs wait behind Normal ones. Names that differ only in
  letter case, spaces or punctuation are one project; "Same project as..." combines two names that really differ, and
  you can separate them again. Changing a level needs the same Yes as reordering.
- **Your rules and settings**, under the line: priority rules for an owner, a type of job or hours of the day, the
  memory guard, watch only, narrower starts, the AIs' own estimates, pinned sizes, devices and tools, Phone link, and
  jobs the memory guard paused (Resume, Always allow, Stop it). **Setup on this computer** there shows whether the
  Start menu entry and the desktop icon exist and adds or removes them, links OpenClaw's plugin, and undoes setup.

The four tabs:

- **Overview:** what runs (with **Stop this job** for a job Studio Lock started), the line in the order it starts (with
  why each job waits, and for how long), the memory floor no job may take, free disk, devices, and each agent session
  (working, needs you, done).
- **Insights:** measured detail over 24 hours, 3 days or 7 days: jobs per day, busy against idle, waits by cause,
  booked against actually used, and heat and output (watch only). It fits the window: the cards flow into as many
  columns as fit (one on a phone, up to three on a wide screen), and tables scroll inside their card. **Left running**
  has Stop it for each program Studio Lock lists as left behind (never a booked or running job's process). **Space you
  could get back** has Move to Recycle Bin (Trash on macOS and Linux) for each item: never deleted for good. What
  the Recycle Bin wouldn't keep (no Bin on that drive, a Bin that is off, an item too big for it or for the room left,
  paths too long, a network drive) is refused and left as it is, and "Moved" is said only once the item was seen there. Items with their tool's own removal command (caches, worktrees, models)
  show that command to copy instead. Each asks its own box, naming what it does.
- **Recommendations:** what Studio Lock measured about your own projects and agents, biggest first: long runs that
  fail far more often than shorter ones, the same command run again and again on one commit, memory booked far above
  use (or peaks above the booking), programs left running after jobs, tests that fail more when the computer is busy,
  bursts of heavy jobs that make others wait, and an AI's time guesses far from what was measured. Each card says what
  was seen and its measured size, with a suggested prompt for that project's AI and a Copy button: the prompt asks the
  AI to check first whether the cause is real, say how sure it is, then suggest the smallest safe fix. The cause is a
  suggestion, not a certainty. Studio Lock's own rule ideas are not on the page; they are for its maintainers
  (`internal_recommendations`).
- **History:** every job and decision, filtered by project, type and time, 50 to a page, with "Export everything" to
  a file on your computer.

"Open on your phone" shows a QR code; your phone's browser opens the same dashboard over your own Tailscale network, at
home or away, no app needed. Without Tailscale it explains the setup instead and opens nothing. The code never runs out
on you: while the panel is open, a fresh one appears before the old one ends. Each code works once, and all of it ends
when you close the panel, leave the page or a phone pairs.

It is your computer, so there is also an owner's switch: "Connect directly over the internet". It is off by default. We
advise using something like Tailscale instead, because a direct connection from your phone's browser isn't encrypted. Turn
it on, click Yes, and the code appears: Studio Lock asks your router for the way in by itself. If your connection doesn't
allow it, the page says so. SECURITY.md says what it exposes. Turning it off ends the phones paired that way, and on another
network it stays "Not connected". We tested it with real router software on a test network, but not with a router from a shop, so
please tell us how yours does.

If the desktop icon or the Start menu entry goes missing, one line on the Overview offers to put it back.

The switch at the top asks first. "I'm using it" and "Pause new jobs" ask on the page; going back to "Share it" gives
agents more room, so it asks with the box on your screen. Break the glass (stop every job Studio Lock started and
empty the line) and Restore ask with the box every time.

### Measuring the machine, and `studio_lock insights`

Once a minute, while the background service or the dashboard runs, Studio Lock takes one cheap look at the whole
machine and keeps small hourly totals. `studio_lock insights` reads those and the job history and says how many jobs
finished per day, how much capacity sat idle, why jobs waited and for how long, how much heavy work ran outside
Studio Lock, and the findings for your AIs that the Recommendations tab shows. It is computed on your computer and
sent nowhere. `"machine_rollup": false` in the config turns the measuring off. Every field and unit
is in [docs/METRICS.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/METRICS.md).

### The AI Intake Form

Agents can tell Studio Lock what they know when they ask for a turn. Every field is optional, a job is never refused
for leaving one out, and the reply names what was missing: `--mem` and `--gpu-mem` (memory the job will use),
`--minutes`, `--estimate guess|measured`, `--model-file` (only its size on disk is read), `--blocking
none|step|project`, `--flex`, `--pausable yes|no`, `--ready-by`, and `--agent`, `--model`, `--effort`. Studio Lock
blends those answers with what similar jobs really used and keeps score of how close each agent's claims were. The
routing that acts on the answers is on by default. To turn it off, open "Your rules and settings" on the dashboard
and set "Use the AIs' own estimates" to Off (or run `studio_lock intake-routing off` in your own terminal); then Studio
Lock only records what it would have done.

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
tool's environment turns it down. OpenClaw's hook is a plugin: click Link under "Setup on this computer" on the dashboard, and after
your Yes Studio Lock runs OpenClaw's own commands (setup never edits OpenClaw's config). Each tool's format, limits and sources are in
[docs/HOOKS.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/HOOKS.md).

### Run size: which test and build runs pass on this machine

`studio_lock insights --run-size [--project P]` (and a Run size card on the Insights tab) shows which sizes of test or
build run passed most often on this computer, per project and tool: by run length and peak memory, and by scope and
test count when agents give `--scope file|module|package|suite` and `--tests N`. It shows pass rates, failures that
passed on a rerun of the same commit, timeouts, commits run over and over (the stuck-in-a-loop sign) and failures that
came with something only Studio Lock could see, such as memory pressure. A "sweet spot" appears only once two bands
each have 20 or more runs in the last 14 days. It is what this machine measured, never a rule: nothing orders or
admits jobs by it, and Studio Lock never stops a job at an agent's own `--timeout`.

### NO ACCESS is not busy

When Studio Lock can't write its folder from where an agent runs it (most often the agent's sandbox, or permissions,
or a read-only drive), `run`, `claim`, `start`, `release` and `status` answer NO ACCESS at once (exit code 77,
`"state": "no_access"`) instead of saying the board is busy. The message names the folder, the error and the fix for
the agent that ran it: for Codex, add the folder to `writable_roots`; for Claude Code, to
`sandbox.filesystem.allowWrite` (setup does both); for Antigravity, a `write_file` rule; for Gemini CLI, a read-write
mount or a Seatbelt profile. Or, with your yes, the agent runs Studio Lock's commands outside its sandbox. Agents are
told not to retry and to tell you what it printed.

### Also new

- **First run with no terminal.** Opening `studio_lock.py` with no command (a double-click) asks with the Studio Lock
  box, sets Studio Lock up for you only (your agent tools' hooks and sandbox folders, the shortcuts, the background
  service, no administrator) and opens the dashboard; after that it just opens the dashboard. What setup did is written
  to `first-run.log`.
- **Its own icon.** The Start menu entry and the desktop icon carry Studio Lock's own icon. On Windows the desktop is
  found where it really is, also when OneDrive moved it.
- **One-step setup with a clean undo.** `studio_lock setup` finds the agent tools on the computer, shows every change
  as a diff, and prints how to undo it, the route hook included. It also lets Codex's sandbox and Claude Code's optional sandbox write Studio
  Lock's shared folder, while your own settings sit in a private folder that setup keeps out of every sandbox.
- **Which agent ran it.** The history records which AI tool ran each job (Claude Code, Codex, Antigravity, Cursor,
  Gemini CLI, GitHub Copilot, OpenCode, Amp, Cline and others), so you can compare waits, run times and failures by
  agent and model. When neither the job nor the environment names the model or effort, those two fields come from the
  tool's own settings file (Codex, Claude Code, Antigravity's CLI), and the history says so: `model_from` and
  `effort_from` are `flag`, `env` or `settings`. A settings value may not be what that session is using. Unknown stays
  blank.
- **A background service** for your login only, with no admin rights.
- **`studio_lock bench`** runs the same mock workload with and without Studio Lock on your computer and gives you a
  result card. It never turns Studio Lock off for your real agents. See [BENCH.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/BENCH.md).
- **Heat and fan readings per job** (Windows for now), watch only: heat never changes whether a job runs.
- **Dashboard integrations:** `report --format prometheus`, `report --out FILE`, and `/metrics` on the local page. See
  [INTEGRATE.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/INTEGRATE.md).
- **Phone link** for B7 Launcher on Android, off until you turn it on. It needs Python 3.13 or newer; on an older one the
  page says so before asking anything, and "Open on your phone" works on any version. See
  [PHONE-LINK.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/PHONE-LINK.md).

## Version 4's rules are the default

Every agent gets version 4's rules for who starts when (the memory floor with nothing set aside, the memory guard's
pausing, the planner and the Intake Form's routing) as soon as the file is in place, and the first line of `status`
says which rules agents get. To keep Studio Lock 3's rules with the version 4 file, set `STUDIO_LOCK_V4_OWNERS=none`
where your agents and your terminal get their environment; everything else above still works. A comma separated list
of owners gives version 4's rules to those agents only.
[docs/ROLLOUT.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/ROLLOUT.md) has the details.

## Install

**New to Studio Lock, no terminal:**

- **Windows:** install Python from python.org (its installer makes .py files open with Python), download
  `studio_lock.py` from this release into a folder of its own (such as `C:\StudioLock`), double-click it and click Yes
  in the Studio Lock box. A console window flashes while it sets itself up, then the dashboard opens.
- **Mac:** install Python from python.org (it brings Python Launcher), download `studio_lock.py` into `studio-lock` in
  your home folder, right-click it, Open With, Python Launcher, and click Yes in the box. Without Python Launcher, run
  `python3 ~/studio-lock/studio_lock.py` once in Terminal instead.
- **Linux:** install Python 3 and zenity, download `studio_lock.py` into `studio-lock` in your home folder, allow
  executing it as a program in its Properties, open it (choose Run if your file manager asks) and click Yes in the
  box. Where the file manager won't run scripts, or there is no zenity, run `python3 ~/studio-lock/studio_lock.py`
  once in a terminal instead.

If you use Codex, or Claude Code with its sandbox on, setup also lets those sandboxes write Studio Lock's shared folder.
It leaves them alone when `studio_lock.py` sits inside a git project or a folder agents work in, and in a terminal when
you run it from the folder that holds `studio_lock.py`: run it from your home folder.

**In a terminal, or through your AI agent:** use a copy of `studio_lock.py` in its own folder, not a git clone (setup
won't add sandbox folders for a file inside a git work tree, an agent's project or the folder setup runs in). From
your home folder, run:

```
python studio_lock.py setup --dry-run     show every change, write nothing
python studio_lock.py setup               make the changes, print each one and how to undo it
python studio_lock.py dashboard --open    the live page
```

with the full path to `studio_lock.py`. On Mac and Linux use `python3`; on Windows, if `python` isn't found, try
`py`.

**Coming from Studio Lock 3:** follow [docs/UPGRADE.md](https://github.com/karimabaz/studio-lock/blob/v4.0.0-beta.1/docs/UPGRADE.md). It keeps a copy of Studio Lock 3, swaps the
file, and shows how to go back. Your board and history stay where they are, and your agents' Studio Lock 3 commands
keep working.

## Undo

On the dashboard: "Your rules and settings", then "Setup on this computer", then **Undo setup**, and Yes in the Studio
Lock box. Or in a terminal:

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
- **Moving an item to a real Recycle Bin on a real desktop.** The test suite moves test folders to the Recycle Bin on
  Windows test machines, and the refusals are tested with stand-ins.
- **Linking OpenClaw's plugin from the dashboard** was tested with a stand-in for OpenClaw, not the real program.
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
- **Before Studio Lock has seen your jobs a few times, a burst of jobs can finish later than with no scheduler,** 9 to
  10% later in our tests on small cloud computers; after that, about even.
- **Some readings are Windows only for now** (heat and fan). macOS gives no graphics busy reading without admin, so
  Studio Lock leaves it out there.
- **A graphics job that loads late can still overfill a graphics card.** One of unknown size that takes much more of the
  card than such jobs usually do, minutes after it started, or that takes nothing in its first 10 minutes, can meet
  others that started meanwhile. Give its size (`--gpu-mem GB`) and the room is kept for it.
- **Intel Macs aren't supported.** On a Mac, version 4 needs Apple silicon.
- **A terminal is still needed for a few things:** the first run on a Mac without Python Launcher or a Linux desktop
  that won't run scripts, going back to Studio Lock 3 (docs/UPGRADE.md), and `STUDIO_LOCK_V4_OWNERS`. On a computer with
  no desktop session, every confirmation is a typed word in a terminal.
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

A bench share file (`studio_lock bench`, then `bench --export`) helps if you made one. Studio Lock never sends it
anywhere by itself, so read anything you paste first and share only what you're comfortable sharing.

## Privacy

- **No account, no cloud, no telemetry.** Studio Lock never starts a network connection, except to your own router while the
  owner's switch ("Connect directly over the internet") is on. There is no B7 server and no relay.
- **The dashboard listens only on 127.0.0.1**, and every request needs the page's key. Its port opens the first time
  someone asks for the dashboard and then stays open while Studio Lock runs, unless you pick "Close the dashboard when
  I'm not using it" in Customize.
- **The phone's browser view** listens only on this computer's private Tailscale address (unless you turn on the
  override, the owner's switch), only after you pair a phone
  or press the button, and every request needs that phone's own key. Away from home it travels over your own Tailscale. **Phone link** is off until you turn it on,
  answers only your own networks' addresses (unless you turn on the override), and is encrypted with a key only your paired phone and your computer have.
- **It never reads or stores agent tokens, API keys or model traffic.** The route hook reads only the command, never
  the prompt, chat or transcript some tools send along with it. Job names and commands it keeps are redacted
  (anything that looks like a token, password or key becomes `***`).
- **A job's output doesn't linger.** What a job prints can hold a secret, so a finished ticket's output is removed 15
  minutes after its agent reads the result, and a day after it was last written at most; never while the job runs.
- **Your numbers stay on your computer.** `studio_lock export --month YYYY-MM` and `studio_lock bench --export` write
  a file on your own computer (the bench's share file leaves out your computer's name, your user name and your paths;
  the monthly export keeps owner and job names, redacted). Studio Lock never sends either one.
- **It never stops a job on its own.** The memory guard pauses and resumes; only you can stop jobs, with Stop this job
  or Break the glass on the dashboard, each confirmed with Yes in a Studio Lock box on your own screen (or
  `studio_lock break-glass` in your own terminal, with a typed word). The one exception is cleanup: a program that a
  finished job started and left running is stopped only once it has sat idle for 15 minutes.
- **Cleanup never deletes files.** Space you could get back goes to the Recycle Bin or Trash, after your Yes, and can
  be restored from there, or it stays where it is.
- **It never reads a sign-in file.** For the model and effort it reads two named fields of the agent tool's settings file
  and keeps nothing else from it.
- **No admin rights.** Setup and the background service run for your login only.

Free and open source under the Apache License 2.0. Studio Lock by B7. Copyright B7 Collective LLC.
