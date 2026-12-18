<p align="center"><img src="assets/logo.svg" width="96" alt="Studio Lock logo: three colored lanes, one per agent's share, moving toward a gate"></p>

<h1 align="center">Studio Lock</h1>
<p align="center"><sub>by B7</sub></p>

<p align="center"><b>Run several AI agents on one computer without them slowing it to a crawl or tripping over each other.</b><br>
Free and open source. One Python file. No installs, no accounts, no cloud.<br>
Tested on Windows. macOS and Linux are next.</p>

<p align="center"><img src="assets/before-after.svg" alt="Before: four agents' jobs run one at a time and finish after 105 minutes while most of the computer sits idle. After: the same jobs share the computer side by side and finish after 40 minutes, with 4 cores always kept free for the person using it." width="100%"></p>

## Why I built it

I run several AI coding agents at the same time on one computer, each on its own project. They share the same
processor, memory, graphics card and a test phone plugged in over USB. Without rules, two heavy jobs start at once and
everything crawls, or one agent grabs the phone in the middle of another one's test.

So I gave them a sign-out sheet. Then I learned two things the hard way: an agent waiting forever on a busy phone wastes
a whole day, and "one agent uses the computer at a time" leaves most of it idle while the others wait in line.
Studio Lock 3 fixes both. Each job books just the share of the computer it needs, jobs that fit run side by side,
nobody waits blind, and a part of the computer is always kept free for me. The [changelog](CHANGELOG.md) tells the
whole story.

## What you get

- **More done in the same hour.** Jobs from different agents run at the same time when they fit. In the example above,
  the same four jobs finish in 40 minutes instead of 105.
- **Your computer stays usable, and never slower.** Jobs run at lower priority, so your apps get the processor first
  the instant they need it; nothing is kept idle for you while jobs want it. A job waits only for a measured reason
  (memory would fall below the floor, a device is signed out) and says the numbers. One click says "I'm using it"
  (only light jobs start) or "Pause new jobs".
- **No collisions.** A phone, a tablet, ComfyUI, Blender, a local model server: anything only one job can use at a time
  gets signed out and back in.
- **No blind waiting.** Busy answers right away, with who has it and until about when, so the agent goes and does other
  work.
- **A live picture.** A dashboard on your own computer shows who is using what, who is waiting, and the last 7 days.
  Its data is plain JSON, so you can put it on any dashboard you already have.
- **It learns.** It measures what each job really used and books that next time.
- **On your phone, if you want it.** "Open on your phone" on the dashboard shows a code for your phone's camera: its
  browser opens the same dashboard over your private Tailscale network, no app needed. Or use Phone link in B7
  Launcher. Either way your phone sees what runs and waits, can say "I'm using it" or "Pause new jobs", and can move a
  waiting job up the line. No account, no B7 server.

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
after a long session. Light commands pass untouched, nothing is ever blocked for good, your own permission rules still
apply, and `setup --undo` takes it all out. What each tool gets, and what it can't do: [docs/HOOKS.md](docs/HOOKS.md).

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

## How it decides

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

1. Its share fits in what's left, after the part kept free for you.
2. The graphics card is free, if it needs it (one heavy graphics job at a time).
3. The devices and tools it names are free and not marked down.
4. The computer isn't already busy (processor over 85 percent, or too little free memory), whoever is using it.
5. Your switch allows it.
6. No job that has waited 30 minutes or more would be pushed back by it.

If any of these doesn't hold, it answers BUSY at once and says which one.

## Everyday commands

```
python studio_lock.py status                       what's running, what's free, who waits
python studio_lock.py run test-phone --owner agent-1 --type install --job "install the app" --minutes 10 -- adb install -r app.apk
python studio_lock.py claim --owner agent-1 --job "manual test" --minutes 20 --pid 1234    a job started another way
python studio_lock.py release --owner agent-1      ...and done
python studio_lock.py dashboard --open             the live page
python studio_lock.py mode using --hours 2         only light jobs for two hours (paused, normal)
python studio_lock.py history                      who used what, waits, measured costs
python studio_lock.py insights                     what the machine produced, what sat idle, why jobs waited (docs/METRICS.md)
python studio_lock.py report                       everything as JSON (--format prometheus|text, --out FILE)
python studio_lock.py report --where               where report.json and report.prom are, for dashboards (INTEGRATE.md)
python studio_lock.py heat                         heat and fan readings (Windows for now); watch-only
python studio_lock.py bench                        with and without Studio Lock on this computer: a result card to share (BENCH.md)
python studio_lock.py phone web                    open Studio Lock in your phone's browser over Tailscale (no app)
python studio_lock.py phone pair                   Phone link: show a code for your phone to scan (list, forget, off)
python studio_lock.py selftest                     check every piece on this computer
```

Exit codes: `0` done, `75` busy (try later), `3` from `service install` on a system with no service manager (a
container, or Linux or WSL without systemd: nothing was installed, and everything works without it), anything else is
the job's own exit code.

Starting faster: Python compiles the whole file each time it runs `python studio_lock.py`. Studio Lock starts its own
helper processes, and on Mac and Linux any command that stays running (a run, a wait, the service, the dashboard), from
a compiled copy it keeps in its own folder (`~/.studio-lock/pycache`), never beside the file, so each starts sooner and
uses about 30 MB less. Nothing to set up.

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
  Studio Lock 3's shares, used only by version 3 rules (`STUDIO_LOCK_V4_OWNERS=none`, see docs/ROLLOUT.md); Studio
  Lock 4, the default, keeps no cores aside and keeps a memory floor of 10% of the memory or 4 GB, the larger,
  measured live.
- `resources`: things only one job can use at a time. `processes` are words in a program's name or command line, so a
  copy started without Studio Lock still counts as busy. `"gpu": true` means a job that uses it also takes the
  graphics card.
- `"heat": false` turns off the heat and fan readings (`studio_lock heat`), which are only ever watched and written
  down, never used to decide anything.

## How it stays safe

- **One winner.** Every booking goes through one short lock that appears with its owner already written in it, so two
  agents asking at the same moment never both get the last share.
- **Never wiped.** A board file another program has open for a moment is retried, never treated as empty.
- **No ghosts.** A booking whose process has ended is cleared on its own, and a reused process id never keeps someone
  else's booking. A long job keeps its booking while it runs and shows as late.
- **Never in your way.** It never stops a running job on its own: the memory guard and your urgent work may only pause
  one (it resumes by itself), only you can stop jobs (`break-glass`), and a program a finished job left behind is
  stopped only once it sits idle. Its dashboard is only reachable from your own computer and the phones you pair.
- **Private.** No open ports and nothing sent anywhere without your permission. The dashboard listens on 127.0.0.1.
  For your phone's browser, Studio Lock opens a second listener only on this computer's private Tailscale address
  (never your Wi-Fi address, never 0.0.0.0, never the internet), and only after you pair a phone or click "Open on your
  phone"; every request there needs that phone's own key, and removing the phone refuses it at once. Without Tailscale
  it opens nothing and explains the one-time setup instead. Phone link for B7 Launcher is off until you turn it on:
  encrypted, on your own network, and only with phones you pair. Pairing either way is confirmed by you (a Studio Lock
  box on your own screen, or your own terminal), so an agent can't do it through any normal command (a program running
  as you that sets out to get around it could; see SECURITY.md). `studio_lock phone off` closes Phone link, `phone
  forget` drops a phone at once. There is no B7 relay. The protocol is open: see [PHONE-LINK.md](PHONE-LINK.md).
  Security details and how to report a problem: [SECURITY.md](SECURITY.md).
- **Tested.** `python -m unittest discover tests` runs the whole suite, including eight agents booking at once.

## Limits

- Everyone has to use it. It's an agreement between your agents, not something the operating system enforces.
- One computer. Bookings and device checks only see this machine.
- Tested on Windows, where I use it every day. The code already has macOS and Linux paths and the automated tests
  pass on Linux, but I haven't run it on a real Mac or Linux setup yet. If you do, an issue with what you saw helps a lot.
- The shares are estimates until a job has run a few times. Use `--cpu` and `--mem` when you know better.

## Upgrading from version 1 or 2

Busy now answers 75 at once instead of waiting (add `--wait 60` to wait), resource names are optional, and old slips are
respected until they end. Details in the [changelog](CHANGELOG.md).

---

If Studio Lock saves you time, a star helps other people running AI agents find it, and following me on GitHub is the
best way to hear when the next version lands. Ideas and bug reports are welcome in Issues.

Studio Lock by B7. Created and directed by Karim Baz, built with Claude.

Free and open source under the [Apache License 2.0](LICENSE) (versions up to 3.0.0 were MIT). Copyright B7 Collective LLC. "Studio Lock" and the logo are trademarks of B7 Collective LLC; see [TRADEMARKS.md](TRADEMARKS.md). Contributions are welcome, with nothing to sign; see [CONTRIBUTING.md](CONTRIBUTING.md).
