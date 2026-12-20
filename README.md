<p align="center"><img src="assets/logo.svg" width="96" alt="Studio Lock logo: three colored lanes, one per job's share, moving toward a gate"></p>

<h1 align="center">Studio Lock</h1>
<p align="center"><sub>by B7</sub></p>

<p align="center"><b>Run several AI coding agents on one computer without them fighting for RAM, choking the machine, or grabbing the same test phone.</b><br>
Free and open source. One Python file. No installs, no accounts, no telemetry: nothing is sent anywhere.</p>

<p align="center">
  <a href="#try-it-in-30-seconds"><b>Try it in 30 seconds</b></a> &nbsp;·&nbsp;
  <a href="#version-4-beta"><b>Version 4 beta</b></a> &nbsp;·&nbsp;
  <a href="#studio-lock-3-use-this-today"><b>Use Studio Lock 3 today</b></a> &nbsp;·&nbsp;
  <a href="#the-contributor-rack">Contributors</a>
</p>

Each agent thinks it owns the machine. A worktree gives each agent its own branch, not its own CPU or RAM. Studio Lock
is the agreement between them: heavy jobs ask for a turn, jobs that fit run side by side, and a busy answer comes back
at once with the reason. Version 4, now in beta, guards memory first: unified memory on Apple silicon and on AMD Strix
Halo machines, and the Windows commit limit. Then the things only one job can use at a time: a test phone, the
clipboard, the desktop (mouse, keyboard and screen, for computer-use agents) and the graphics card's video encoders.

<!-- DEMO GIF PLACEHOLDER: a short looping screen capture (under 10 seconds, no sound) of the dashboard while two or
three agents book jobs and one waits with its reason shown. Commit it as docs/demo.gif and add this line here in the
same change:
<p align="center"><img src="docs/demo.gif" alt="Studio Lock's dashboard while three AI agents share one computer: two jobs run side by side and a third waits, with the reason it waits" width="100%"></p>
-->

## Try it in 30 seconds

This sets up Studio Lock 3, the stable version. Paste this into any one of your AI agents (Claude Code, Codex,
Cursor, Antigravity, Gemini CLI, or your own scripts):

```
Set up Studio Lock on this computer from https://github.com/karimabaz/studio-lock
1. Download studio_lock.py into one shared folder every agent can reach: C:\StudioLock on Windows, or ~/studio-lock
   on Mac or Linux. Install Python 3.8 or newer first if it isn't installed.
2. From that folder run `python studio_lock.py detect --write` to find the shared tools and devices here, then
   `python studio_lock.py selftest`, and show me both results.
3. Ask me if anything shared is missing (a phone, a tablet, an app only one job should use at a time) and add it with
   `python studio_lock.py add`.
4. Add the rules from the README section "The rules to give your agents" to your own instructions file, with the full
   path to studio_lock.py and your owner name: agent-1.
5. Start the dashboard with `python studio_lock.py dashboard --open`.
6. Give me the exact message to paste into my other agents.
```

Then open the dashboard:

```
python studio_lock.py dashboard --open
```

The agent hands you a short message for each of your other agents. [Set it up in two minutes](#set-it-up-in-two-minutes-with-your-ai)
has the details and a by-hand route.

## Real numbers

From one studio PC (AMD Ryzen AI Max+ 395 with 64 GB of memory shared with its built-in graphics, Windows 11)
where several AI coding agents build different apps every day. Daily totals for the week ending December 17, 2026,
generated December 18, 2026 (no jobs were recorded on December 14). Every field, and the full file, is in
[numbers/](numbers/) ([latest.json](numbers/latest.json)).

| Day (2026) | Jobs finished | Processor time (core-hours) | Job time (hours) | Jobs that waited | Minutes waited | Studio Lock version |
|---|---:|---:|---:|---:|---:|---|
| Dec 15 | 181 | 21.0 | 12.1 | 50 | 1,763.8 | 3 (60 jobs), not reported (121) |
| Dec 16 | 436 | 83.2 | 44.1 | 20 | 234.0 | 3 (283 jobs), 4 (153) |
| Dec 17 | 547 | 207.1 | 69.2 | 98 | 1,309.2 | 4 (547 jobs) |
| **Total** | **1,164** | **311.3** | **125.4** | **168** | **3,307.0** | |

One machine and real work, not a lab test. Studio Lock 4 went into use on December 15. On December 17 three fixes went
live in the evening; before them, Studio Lock 4 sometimes held jobs back while memory was free. Read that day's waits
with this in mind: 61 of its 98 waits were for memory. The file is updated every Friday, so next week's numbers
will show the days after the fixes.

## Version 4 beta

<p align="center"><img src="assets/v4-beta.svg" alt="Studio Lock version 4 beta: your apps and three AI agents' jobs share one computer's memory side by side, measured live. A fourth job waits and says why: starting now would leave 3.0 GB of memory free, below the 6.4 GB floor that no job takes." width="100%"></p>

**[Studio Lock 4.0.0 beta 1](https://github.com/karimabaz/studio-lock/releases/tag/v4.0.0-beta.1) is out as a
pre-release, so you can try it and tell me what happens.** Studio Lock 3 is the stable version, and everything from
[Studio Lock 3: use this today](#studio-lock-3-use-this-today) down sets it up.

**Who should try it.** Anyone running two or more AI coding agents on one computer, and Mac and Linux users especially.
Version 4 runs every day on my Windows studio PC, and its automated tests run on Windows, macOS on Apple silicon and
Linux, but nobody has run it on a real Mac or Linux setup yet. On a Mac it needs Apple silicon (M1 or later); Intel
Macs aren't supported.

**What's different from Studio Lock 3:**

- **Nothing is set aside.** Studio Lock 3 holds back a share of the cores and memory. Version 4 doesn't: your own apps
  come first because agent jobs run at lower priority (below normal on Windows, nice 5 on Mac and Linux).
- **Jobs start on measured memory, not on bookings.** A job starts only when measured free memory would stay above a
  floor: 10% of the computer's memory or 4 GB, whichever is larger (60% of the memory on computers under about 7 GB).
  On Windows the commit limit is checked the same way. Graphics jobs on shared-memory chips fall under the same rule.
- **Every wait names its numbers**, for example "starting now would leave 3.1 GB of memory free, below the 6.4 GB
  floor".
- **A memory guard.** When memory stays critically short, it pauses the fastest-growing job Studio Lock started and
  resumes it by itself once memory recovers. It never ends a job.
- **More things only one job can use:** the desktop, the clipboard and the graphics card's video encoders.
- **A dashboard with four tabs** (Overview, Insights, Recommendations, History) on your own computer, and the same page
  in your phone's browser over your private Tailscale network if you want it.
- **One-step setup** for the agent tools on your computer, with a clean undo, and `studio_lock insights` for what your
  machine produced and why jobs waited (`insights --run-size`: which sizes of test and build run passed most often).
- **A route hook for Claude Code, Codex, Antigravity, Hermes Agent and OpenClaw** that sends their heavy commands
  through Studio Lock even when an agent forgets its instructions ([docs/HOOKS.md](docs/HOOKS.md)).

Version 4's rules are on for every agent by default. `STUDIO_LOCK_V4_OWNERS=none` puts every agent back on Studio Lock
3's rules with the same file ([docs/ROLLOUT.md](docs/ROLLOUT.md)).

**Try it, and come back.** [docs/UPGRADE.md](docs/UPGRADE.md) shows how to move from Studio Lock 3 to the beta and back
again, on Windows, macOS and Linux. Your Studio Lock 3 board and history stay where they are.

**Tell me what you saw.** [Open an issue](https://github.com/karimabaz/studio-lock/issues/new) with your system, chip,
memory size, Python version, which agents you ran, the output of `studio_lock.py selftest`, and what happened: a job
that waited when it shouldn't have, one that didn't wait when it should, anything confusing. Not tried at all yet: real
Mac and Linux machines, and the phone's browser link through a Windows firewall.

Still true in version 4: no AI inside, nothing sent anywhere, one Python file, free and open source. Want to hear when
version 4 is final? Join the list at **[b7collective.com/studio-lock](https://b7collective.com/studio-lock)**.

## Studio Lock 3: use this today

Studio Lock 3 is the stable version, and everything below sets it up. Tested on Windows; macOS and Linux are next. To
try version 4 and come back, see [docs/UPGRADE.md](docs/UPGRADE.md).

### Why I built it

I run several AI coding agents at the same time on one computer, each on its own project. They share the same
processor, memory, graphics card and a test phone plugged in over USB. Without rules, two heavy jobs start at once and
everything crawls, or one agent grabs the phone in the middle of another one's test.

So I made them take turns. Then I learned two things the hard way: an agent waiting forever on a busy phone wastes a
whole day, and "one agent uses the computer at a time" leaves most of it idle while the others wait in line. Studio
Lock 3 fixes both. Each job books just the share of the computer it needs, jobs that fit run side by side, and nobody
waits blind. The [changelog](CHANGELOG.md) tells the whole story.

## What you get

- **More done in the same hour.** Jobs from different agents run at the same time when they fit, instead of one agent
  at a time.
- **Your computer stays usable.** Jobs run at lower priority than your own apps, agents book only up to a set part of
  the cores and memory (about three quarters by default), and one click says "I'm using it" (only light jobs start) or
  "Pause new jobs".
- **No collisions.** A phone, a tablet, ComfyUI, Blender, a local model server: anything only one job can use at a time
  gets booked and released.
- **No blind waiting.** Busy answers right away, with who has it and until about when, so the agent goes and does other
  work.
- **A live picture.** A dashboard on your own computer shows who is using what, who is waiting, and the last 7 days.
  Its data is plain JSON, so you can put it on any dashboard you already have.
- **It learns.** It measures what each job really used and books that next time.

<p align="center"><img src="assets/dashboard.png" alt="The Studio Lock dashboard: a bench showing each agent's share of cores and memory, running and waiting jobs, devices, and the last 7 days" width="100%"></p>

## Set it up in two minutes, with your AI

You need AI agents that run on your own computer (Claude Code, Codex, Cursor, Antigravity, Gemini CLI, or your own
scripts) and Python 3.8 or newer, which your agent can install if it's missing.

**1. Paste this into any one of your agents:**

```
Set up Studio Lock on this computer from https://github.com/karimabaz/studio-lock
1. Download studio_lock.py into one shared folder every agent can reach: C:\StudioLock on Windows, or ~/studio-lock
   on Mac or Linux. Install Python 3.8 or newer first if it isn't installed.
2. From that folder run `python studio_lock.py detect --write` to find the shared tools and devices here, then
   `python studio_lock.py selftest`, and show me both results.
3. Ask me if anything shared is missing (a phone, a tablet, an app only one job should use at a time) and add it with
   `python studio_lock.py add`.
4. Add the rules from the README section "The rules to give your agents" to your own instructions file, with the full
   path to studio_lock.py and your owner name: agent-1.
5. Start the dashboard with `python studio_lock.py dashboard --open`.
6. Give me the exact message to paste into my other agents.
```

**2. Paste the message it gives you into each of your other agents.** That's it. Each agent gets its own owner name,
so you can see who has what.

**3. Watch it work:** `python studio_lock.py dashboard --open`, or put it on your own dashboard with the AI prompt in
[DASHBOARD.md](DASHBOARD.md).

**Or with no terminal at all (version 4), three steps:**

- **Windows:** 1. Install Python from python.org (it makes .py files open with Python). 2. Download `studio_lock.py`
  into `C:\StudioLock`. 3. Double-click it and click Yes in the Studio Lock box: it sets itself up for you only (your
  agent tools' hooks, the Start menu shortcuts, the background service, no administrator) and opens the dashboard.
- **Mac:** 1. Install Python from python.org (it brings Python Launcher). 2. Download `studio_lock.py` into
  `studio-lock` in your home folder. 3. Right-click it, Open With, Python Launcher, then click Yes in the box. If
  Python Launcher isn't there, run `python3 studio_lock.py` once in Terminal instead; after that everything is on the
  dashboard and in Applications.
- **Linux:** 1. Install Python 3 and zenity from your distribution (most desktops have both). 2. Download
  `studio_lock.py` into `studio-lock` in your home folder. 3. In its Properties, allow executing it as a program,
  then open it (choose Run if your file manager asks) and click Yes in the box. Where the file manager won't run
  scripts, run `python3 studio_lock.py` once in a terminal instead.

After the first run, double-clicking `studio_lock.py` (or the Studio Lock shortcut) just opens the dashboard.
docs/GUI-COVERAGE.md says what each system allows.

<details>
<summary>Prefer to do it by hand?</summary>

1. Make a folder: `C:\StudioLock` on Windows, or `studio-lock` in your home folder on Mac or Linux.
2. Download `studio_lock.py` from this page into it (click the file, then the download button).
3. Open a terminal in that folder and run `python studio_lock.py detect --write`, then
   `python studio_lock.py selftest`. On Windows, if `python` isn't found, try `py`.
4. Give each agent the rules below, with its own owner name.
</details>

**Version 4: a hook, so agents can't forget.** `python studio_lock.py setup` also installs a route hook for Claude
Code, Codex, Antigravity, Hermes Agent and OpenClaw. Before an agent runs a heavy command (a build, a test suite, a
render, a local AI model), the tool's own hook sends it through Studio Lock, even if the agent forgot its instructions
after a long session. Like existing command-rewriting hooks such as RTK, it falls back to the command as written
whenever anything is in doubt, and Studio Lock keeps it narrow on purpose: only a command it is sure of is
rewritten, and anything else (pipes, chains, light commands) runs exactly as written. The hook never
stops a command, your own permission rules still apply, and `setup --undo` takes it all out. A routed job that finds
the computer busy waits only for a reason it names with a measured number, and, as in GNU parallel's `--memfree`, a
job with no other Studio Lock job on the computer is never held by the memory floor. What each tool gets, and what it can't do: [docs/HOOKS.md](docs/HOOKS.md).

## The rules to give your agents

Put these in each agent's instructions file (`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, or whatever it reads at the start of
a session). Replace the path and the owner name.

```
This computer is shared with other agents through Studio Lock.
- Studio Lock is at: C:\StudioLock\studio_lock.py (use this full path below). Your owner name is: agent-1.
- Run anything heavy through it: tests, builds, exports, renders, screenshots, local AI models, anything that runs
  more than a few minutes or uses a device:
  python <path> run [devices or tools it needs] --owner agent-1 --type <build|test|capture|render|ai|install|other>
    --job "<what it is>" --minutes <honest estimate> -- <the command>
- If it answers BUSY (exit code 75), don't wait: do other planned work and try again later. Only when there is
  nothing else to do, wait on purpose with --wait 60.
- Add --cpu, --mem or --gpu only if the job needs more than its type's default.
- If a device or tool is broken, run `python <path> down <name> --why "<what's wrong>"`, and `up <name>` when fixed.
- Never stop another agent's job, and never edit Studio Lock's files by hand.
```

These rules keep working on the version 4 beta.

## How Studio Lock 3 decides

Every job books a share of the computer. The type sets the default, and after three runs Studio Lock uses what the job
actually measured instead.

| Type | For | Default share |
|---|---|---|
| `build` | compiling, exporting, packaging | 6 cores, 8 GB |
| `test` | test suites, checks, benchmark runs | 4 cores, 6 GB |
| `capture` | screenshots and screen recordings | 2 cores, 4 GB |
| `render` | 3D renders, bakes, video exports | 8 cores, 12 GB, graphics card |
| `ai` | local AI: images, audio, video, language models | 2 cores, 24 GB, graphics card |
| `install` | putting a build on a device | 1 core, 1 GB |
| `other` | anything else | 4 cores, 6 GB |

A job starts when all of these hold:

1. Its share fits in what agents may book (by default about three quarters of the cores and memory; see the config).
2. The graphics card is free, if it needs it (one heavy graphics job at a time).
3. The devices and tools it names are free and not marked down.
4. The computer isn't already busy (processor over 85 percent, or too little free memory), whoever is using it.
5. Your switch allows it.
6. No job that has waited 30 minutes or more would be pushed back by it.

If any of these doesn't hold, it answers BUSY at once and says which one. Version 4 decides differently: see
[Version 4 beta](#version-4-beta).

## The contributor rack

<p align="center">
  <img src="assets/contributor-rack.svg" alt="Studio Lock contributor rack" width="880">
</p>

Every fix, bug report and idea that makes Studio Lock better earns a slot in the rack. In service so far: <!-- rack:names -->[ghostfix-pm](https://github.com/ghostfix-pm) · [Kyle Kane](https://x.com/kylekane)<!-- /rack:names -->.

The next slot is open. Who's next? Open an issue with a bug or an idea, or send a fix; [CONTRIBUTING.md](CONTRIBUTING.md)
shows how.

## Everyday commands

```
python studio_lock.py status                       what's running, what's free, who waits
python studio_lock.py run test-phone --owner agent-1 --type install --job "install the app" --minutes 10 -- adb install -r app.apk
python studio_lock.py claim --owner agent-1 --job "manual test" --minutes 20 --pid 1234    a job started another way
python studio_lock.py release --owner agent-1      ...and done
python studio_lock.py dashboard --open             the live page
python studio_lock.py mode using --hours 2         only light jobs for two hours (paused, normal)
python studio_lock.py history                      who used what, waits, measured costs
python studio_lock.py report                       everything as JSON
python studio_lock.py selftest                     check every piece on this computer
```

Exit codes: `0` done, `75` busy (try later), `77` Studio Lock can't write its folder from here (often an agent's
sandbox: not busy, so don't retry; it names the folder and the fix), anything else is the job's own exit code.
A job may exit 75 or 77 itself; with `--json`, Studio Lock's own `state` field (`busy`, `no_access`) tells them
apart.

## The config

`~/.studio-lock/config.json` (or `STUDIO_LOCK_HOME`). Detection and `add` write it for you.

```json
{
  "auto_detect": true,
  "machine": {"keep_cores": 4, "keep_memory_gb": 16},
  "resources": {
    "test-phone": {"note": "The test phone.", "adb_serial": "ABC123"},
    "comfyui": {"note": "ComfyUI images.", "processes": ["comfyui"], "gpu": true}
  }
}
```

- `machine`: you can set `cores` and `memory_gb` if detection gets them wrong. `keep_cores` and `keep_memory_gb` are
  Studio Lock 3's shares (a quarter of each by default). Version 4's file uses them only with Studio Lock 3's rules
  (`STUDIO_LOCK_V4_OWNERS=none`, see docs/ROLLOUT.md); its own rules, the default, keep no cores aside and keep a
  memory floor of 10% of the memory or 4 GB, the larger, measured live.
- `resources`: things only one job can use at a time. `processes` are words in a program's name or command line, so a
  copy started without Studio Lock still counts as busy. `"gpu": true` means a job that uses it also takes the
  graphics card.

## How it stays safe

- **One winner.** Every booking goes through one short lock that appears with its owner already written in it, so two
  agents asking at the same moment never both get the last share.
- **Never wiped.** A board file another program has open for a moment is retried, never treated as empty.
- **No ghosts.** A booking whose process has ended is cleared on its own, and a reused process id never keeps someone
  else's booking. A long job keeps its booking while it runs and shows as late.
- **Never in your way.** It never stops a running job, and its dashboard is only reachable from your own computer.
- **Tested.** `python -m unittest discover tests` runs the whole suite, including eight agents booking at once.

## Limits

- Everyone has to use it. It's an agreement between your agents, not something the operating system enforces.
- One computer. Bookings and device checks only see this machine.
- Tested on Windows, where I use it every day. The code already has macOS and Linux paths and the automated tests
  pass on Linux, but I haven't run it on a real Mac or Linux setup yet. If you do, an issue with what you saw helps a lot.
- The shares are estimates until a job has run a few times. Use `--cpu` and `--mem` when you know better.

## Upgrading

From version 1 or 2: busy now answers 75 at once instead of waiting (add `--wait 60` to wait), resource names are
optional, and old slips are respected until they end. Details in the [changelog](CHANGELOG.md).

To the version 4 beta, and back again: [docs/UPGRADE.md](docs/UPGRADE.md).

---

If Studio Lock saves you time, a star helps other people running AI agents find it, and following me on GitHub is the
best way to hear when the next version lands. Ideas and bug reports are welcome in Issues.

Studio Lock by B7. Created and directed by Karim Baz, built with Claude.

Free and open source under the [Apache License 2.0](LICENSE) (versions up to 3.0.0 were MIT). Copyright B7 Collective LLC. "Studio Lock" and the logo are trademarks of B7 Collective LLC; see [TRADEMARKS.md](TRADEMARKS.md). Contributions are welcome, with nothing to sign; see [CONTRIBUTING.md](CONTRIBUTING.md).
