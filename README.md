<p align="center"><img src="assets/logo.svg" width="96" alt="Studio Lock logo: three colored lanes, one per job's share, moving toward a gate"></p>

<h1 align="center">Studio Lock</h1>
<p align="center"><sub>by B7</sub></p>

<p align="center"><b>Run several AI coding agents on one computer without them fighting for memory, choking the machine, or grabbing the same test phone.</b><br>
Free and open source. One Python file. No account, no telemetry: nothing is sent to us or anyone else.</p>

<p align="center">
  <a href="#install-in-three-steps"><b>Install in three steps</b></a> &nbsp;·&nbsp;
  <a href="#what-it-does">What it does</a> &nbsp;·&nbsp;
  <a href="docs/UPGRADE.md">Coming from Studio Lock 3</a> &nbsp;·&nbsp;
  <a href="#the-contributor-rack">Contributors</a>
</p>

**What it is.** Each agent thinks it owns the machine. A worktree gives each agent its own branch, not its own memory.
Studio Lock is the agreement between them: agents run their heavy jobs (builds, test suites, renders, local AI models,
anything that uses a test phone) through it. A job that fits starts at once. A job that doesn't gets a busy answer
right away, with the measured reason, so the agent does other work and tries again. You come first: agent jobs run at
lower priority than your own apps.

**Who it's for.** Anyone running two or more AI coding agents (Claude Code, Codex, Antigravity, Cursor, Gemini CLI, or
your own scripts) on one Windows, Mac or Linux computer. On a Mac it needs Apple silicon (M1 or later).

**This is Studio Lock 4.0.0 beta 1, a pre-release.** It runs every day on one Windows PC, and its automated tests run
on Windows, macOS on Apple silicon and Linux, but nobody has run it on a real Mac or Linux setup yet. Studio Lock 3 is
the stable version: [its README](https://github.com/karimabaz/studio-lock/blob/c72f99baae0a7effcd713e5f0c93a449b3ca6c1f/README.md).

## Install in three steps

You need Python 3.8 or newer. No terminal on Windows; on Mac and Linux it depends on your system, as each step says.

- **Windows:** 1. Install Python from python.org (its installer makes .py files open with Python). 2. Download
  `studio_lock.py` into a folder of its own, such as `C:\StudioLock`. 3. Double-click it and click Yes in the Studio
  Lock box. A console window flashes while it sets itself up for you only (your agent tools' hooks, a Start menu
  entry and a desktop icon, the background service, no administrator), then the dashboard opens.
- **Mac:** 1. Install Python from python.org (it brings Python Launcher). 2. Download `studio_lock.py` into
  `studio-lock` in your home folder. 3. Right-click it, Open With, Python Launcher, then click Yes in the box. If
  Python Launcher isn't there, run `python3 ~/studio-lock/studio_lock.py` once in Terminal instead.
- **Linux:** 1. Install Python 3 and zenity from your distribution (the box needs zenity and a desktop session).
  2. Download `studio_lock.py` into `studio-lock` in your home folder. 3. In its Properties, allow executing it as a
  program, then open it (choose Run if your file manager asks) and click Yes in the box. Where the file manager won't
  run scripts, run `python3 ~/studio-lock/studio_lock.py` once in a terminal instead.

After that, open the dashboard with the **Studio Lock** icon on your desktop, in your Start menu, in Applications in
your home folder (Mac) or in your applications menu (Linux), or double-click `studio_lock.py` again. Everything you do from then on is on the
dashboard ([docs/GUI-COVERAGE.md](docs/GUI-COVERAGE.md) lists every action and where it is).

If you use Codex, or Claude Code with its sandbox on, setup also lets those sandboxes write Studio Lock's shared folder,
so their agents can book. It leaves them alone when `studio_lock.py` sits inside a git project or a folder agents work
in; an agent there answers NO ACCESS (exit 77) and names the fix.

<p align="center"><img src="docs/screenshots/v4-reorder-click/1-overview-1280-light-after.png" alt="The dashboard's line: three waiting jobs in the order they start, each with why it waits and a Low, Normal, High or Urgent menu, the Let me reorder button asking you to click Yes in the box on your screen, and the Project priorities list" width="480"></p>

<details>
<summary>Or let your AI agent set it up, or do it in a terminal</summary>

Paste this into any one of your agents:

```
Set up Studio Lock on this computer from https://github.com/karimabaz/studio-lock
1. Download studio_lock.py into a folder of its own, outside every project: C:\StudioLock on Windows, or
   ~/studio-lock on Mac or Linux. Install Python 3.8 or newer first if it isn't installed.
2. From my home folder, run `python studio_lock.py setup --dry-run` with the full path to studio_lock.py (python3 on
   Mac and Linux), show me the changes, then run `python studio_lock.py setup`.
3. Check it from a new session: `studio_lock.py --version`, `studio_lock.py status`, then one short job:
   studio_lock.py run -- python -c "print('ok')"
```

By hand, from your home folder (`python3` on Mac and Linux; on Windows, if `python` isn't found, try `py`):

```
python C:\StudioLock\studio_lock.py setup --dry-run     show every change, write nothing
python C:\StudioLock\studio_lock.py setup               make the changes, print each one and how to undo it
python C:\StudioLock\studio_lock.py dashboard --open    the live page
```

`setup` tells the agent tools it finds about Studio Lock, installs a route hook for Claude Code, Codex, Antigravity,
Hermes Agent and OpenClaw, lets Codex's sandbox and Claude Code's optional sandbox write Studio Lock's shared folder,
starts the background service for your login only and adds the shortcuts. `setup --undo` takes out what it added.
[docs/SETUP.md](docs/SETUP.md) says what it writes for each tool.
</details>

## What it does

- **Jobs start on measured memory, not on bookings.** Nothing is set aside: a job starts when measured free memory would
  stay above a floor, 10% of the computer's memory or 4 GB, whichever is larger (60% of the memory on computers under
  about 7 GB). On Windows the commit limit is checked the same way. On Apple silicon and AMD Strix Halo class
  machines, graphics jobs fall under the same memory rule. A graphics job that gives its size (`--gpu-mem GB`) can
  start sooner: one of unknown size may wait until another is measured.
- **You come first.** Agent jobs run at lower priority than your own apps (below normal on Windows, 5 steps lower on
  Mac and Linux).
- **Every wait names its numbers**, for example "starting now would leave 3.1 GB of memory free, below the 6.4 GB
  floor".
- **A memory guard.** When memory stays critically short, it pauses the fastest-growing job Studio Lock started and
  resumes it by itself once memory recovers. It never ends a job. When only paused jobs are left, one goes on while
  there is room; without room they stay paused, the page says so, and you resume or stop them. A job left running
  without end (a dev server) counts as running, so the others can stay paused beside it.
- **Things only one job can use at a time:** a test phone, a tablet, ComfyUI, Blender, a local model server, and
  built in, the desktop (mouse, keyboard and screen, for computer-use agents), the clipboard and the graphics card's
  video encoders.
- **A route hook** for Claude Code, Codex, Antigravity, Hermes Agent and OpenClaw sends their heavy commands through
  Studio Lock even when an agent forgets its instructions. Like existing command-rewriting hooks such as RTK, it
  falls back to the command as written whenever anything is in doubt, and Studio Lock keeps it narrow on purpose: only
  a command it is sure of is rewritten, and anything else (pipes, chains, light commands) runs exactly as written. It
  never stops a command, and your own permission rules still apply. As in GNU parallel's `--memfree`, a job with no
  other Studio Lock job on the computer is never held by the memory floor. [docs/HOOKS.md](docs/HOOKS.md)
- **NO ACCESS is not busy.** When an agent's sandbox (or permissions, or a read-only drive) won't let Studio Lock
  write its folder, it answers at once with exit code 77, names the folder and gives the fix for that agent: Codex's
  `writable_roots`, Claude Code's `sandbox.filesystem.allowWrite`, a `write_file` rule in Antigravity, a read-write
  mount or Seatbelt profile in Gemini CLI, or, with your yes, running Studio Lock's commands outside the sandbox.

**The dashboard**, on your own computer, with four tabs:

- **Always on.** Once opened, it stays available while Studio Lock runs, and a tab you leave open keeps working, even
  after sleep or a restart. To have it close when unused, pick "Close the dashboard when I'm not using it" in
  Customize (after 30 minutes, 2 hours or 8 hours).
- **Overview:** what runs (with Stop this job for a job Studio Lock started), the line in the order it starts and why
  each job waits, the memory floor, devices, and each agent session (working, needs you, done).
- **One click to reorder.** Drag a waiting job or use its arrows. The first time, a Studio Lock box opens on your own
  screen naming two words the page shows; click Yes and that page may reorder until you close or reload it. Nothing to
  type. Only you can reorder, never an agent.
- **Project priorities:** each project that used Studio Lock lately gets Low, Normal, High or Urgent (Normal by
  default), for every job of that project whichever AI runs it. "Same project as..." combines two names for one
  project, and you can separate them again.
- **Your rules and settings:** priority rules, the memory guard, watch only, pinned sizes, devices and tools, Phone
  link and more, all on the page. Break the glass (stop every job Studio Lock started) and Restore ask with the box
  every time.
- **Insights** fits the window: its cards flow into as many columns as fit, one on a phone and up to three on a wide
  screen. It shows jobs per day, busy against idle, waits by cause, booked against used, heat (watch only), programs
  left running (Stop it) and space you could get back (Move to Recycle Bin, or Trash on Mac and Linux: never deleted
  for good, and you can restore it from there; what the Bin can't keep is left where it is). Each of these asks with the box first.
- **Recommendations:** what Studio Lock measured about your own projects (long runs that fail far more often, the same
  command run again and again on one commit, memory booked far above use, programs left running, tests that fail more
  when the computer is busy), biggest first, each with a prompt to copy into that project's AI. The cause is a
  suggestion for your AI to check, not a certainty. Studio Lock's own settings never change from this tab.
- **History:** every job and decision, filtered, 50 to a page, with "Export everything".

Your phone's browser can open the same page over your own Tailscale network, at home or away ("Open on your phone").
Phones reach Studio Lock on private networks only, unless you turn on the override: "Connect directly over the internet
(owner's switch)" is off by default, and we advise using something like Tailscale instead, because a direct connection
from your phone's browser isn't encrypted. Only while that switch is on does Studio Lock ask your router, on your local
network, to let your phone in; [SECURITY.md](SECURITY.md) says what it exposes.
Take your time with the code: while its panel is open, a fresh one appears before the old one ends. Where no box
can open (a computer with no desktop session: a headless machine, or only SSH), the page says so and shows the command
to run instead. More in [DASHBOARD.md](DASHBOARD.md).

<p align="center"><img src="assets/v4-beta.svg" alt="Studio Lock version 4: your apps and three AI agents' jobs share one computer's memory side by side, measured live. A fourth job waits and says why: starting now would leave 3.0 GB of memory free, below the 6.4 GB floor that no job takes." width="100%"></p>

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

## Tell me what you saw

[Open an issue](https://github.com/karimabaz/studio-lock/issues/new) with your system, chip, memory size, Python
version, which agents you ran, the output of `studio_lock.py selftest`, and what happened: a job that waited when it
shouldn't have, one that didn't wait when it should, anything confusing. Not tried at all yet: real Mac and Linux
machines, and the phone's browser link through a Windows firewall. Studio Lock never sends this anywhere by itself, so
read anything you paste first. Want to hear when version 4 is final? Join the list at
**[b7collective.com/studio-lock](https://b7collective.com/studio-lock)**.

## The rules to give your agents

`setup` gives the tools it knows Studio Lock's guide by itself. For any other agent, put these in its instructions file
(`AGENTS.md`, `CLAUDE.md`, `GEMINI.md`, or whatever it reads at the start of a session). Replace the path and the
owner name.

```
This computer is shared with other agents through Studio Lock.
- Studio Lock is at: C:\StudioLock\studio_lock.py (use this full path below). Your owner name is: agent-1.
- Run anything heavy through it: tests, builds, exports, renders, screenshots, local AI models, anything that runs
  more than a few minutes or uses a device:
  python <path> run [devices or tools it needs] --owner agent-1 --type <build|test|capture|render|ai|install|other>
    --job "<what it is>" --minutes <honest estimate> -- <the command>
- If it answers BUSY (exit code 75), don't wait: do other planned work and try again later. Only when there is
  nothing else to do, wait on purpose with --wait 60.
- If it answers NO ACCESS (exit code 77), it is not busy: don't retry. Tell me what it printed (the folder and the fix).
- If a device or tool is broken, run `python <path> down <name> --why "<what's wrong>"`, and `up <name>` when fixed.
- Never stop another agent's job, and never edit Studio Lock's files by hand.
```

`python studio_lock.py agent-help` prints the full guide for agents.

## The contributor rack

<p align="center">
  <img src="assets/contributor-rack.svg" alt="Studio Lock contributor rack" width="880">
</p>

Every fix, bug report and idea that makes Studio Lock better earns a slot in the rack. In service so far: <!-- rack:names -->[ghostfix-pm](https://github.com/ghostfix-pm) · [Kyle Kane](https://x.com/kylekane)<!-- /rack:names -->.

The next slot is open. Who's next? Open an issue with a bug or an idea, or send a fix; [CONTRIBUTING.md](CONTRIBUTING.md)
shows how.

## Everyday commands

```
python studio_lock.py status                       what's running, what's free, who waits, and why
python studio_lock.py run test-phone --owner agent-1 --type install --job "install the app" --minutes 10 -- adb install -r app.apk
python studio_lock.py claim --owner agent-1 --job "manual test" --minutes 20 --pid 1234    a job started another way
python studio_lock.py release --owner agent-1      ...and done
python studio_lock.py dashboard --open             the live page
python studio_lock.py mode using --hours 2         only light jobs for two hours (paused, normal)
python studio_lock.py history                      who used what, waits, measured costs
python studio_lock.py insights                     what your machine produced, why jobs waited, findings for your AIs
python studio_lock.py report                       everything as JSON
python studio_lock.py selftest                     check every piece on this computer
python studio_lock.py setup --undo                 take out everything setup added
```

Commands that give agents more room or change your own choices (`mode normal`, `break-glass`, `priority set`) ask you to
type a word at your own terminal, and refuse inside an agent. On the dashboard the same actions ask with the box.

Exit codes: `0` done, `75` busy (try later), `77` Studio Lock can't write its folder from here (often an agent's
sandbox: not busy, so don't retry; it names the folder and the fix), anything else is the job's own exit code.
A job may exit 75 or 77 itself; with `--json`, Studio Lock's own `state` field (`busy`, `no_access`) tells them
apart.

## The config

`~/.studio-lock/config.json` (or `STUDIO_LOCK_HOME`). Detection and `add` write it for you.

```json
{
  "auto_detect": true,
  "resources": {
    "test-phone": {"note": "The test phone.", "adb_serial": "ABC123"},
    "comfyui": {"note": "ComfyUI images.", "processes": ["comfyui"], "gpu": true}
  }
}
```

- `machine` (optional): you can set `cores` and `memory_gb` if detection gets them wrong. `keep_cores` and
  `keep_memory_gb` are Studio Lock 3's shares, used only with Studio Lock 3's rules (`STUDIO_LOCK_V4_OWNERS=none`, see
  [docs/ROLLOUT.md](docs/ROLLOUT.md)); version 4's rules, the default, keep nothing aside and use the memory floor.
- `resources`: things only one job can use at a time. `processes` are words in a program's name or command line, so a
  copy started without Studio Lock still counts as busy. `"gpu": true` means a job that uses it also takes the
  graphics card.

## How it stays safe

- **One winner.** Every booking goes through one short lock that appears with its owner already written in it, so two
  agents asking at the same moment never both get the last share.
- **Never wiped.** A board file another program has open for a moment is retried, never treated as empty.
- **No ghosts.** A booking whose process has ended is cleared on its own, and a reused process id never keeps someone
  else's booking. A long job keeps its booking while it runs and shows as late.
- **It never stops a job on its own.** The memory guard pauses and resumes. Only you stop jobs (Stop this job, or
  Break the glass), after your Yes in the box. The one exception is cleanup: a program a finished job started and left
  running is stopped only once it has sat idle for 15 minutes.
- **Only on your computer.** The dashboard listens only on 127.0.0.1, and every request needs the page's key.
- **Tested.** `python -m unittest discover tests` runs the whole suite, including eight agents booking at once.

## Limits

- Everyone has to use it. It's an agreement between your agents, not something the operating system enforces.
- One computer. Bookings and device checks only see this machine.
- Used every day on one Windows PC. The automated tests run on Windows, macOS on Apple silicon and Linux, but
  nobody has run version 4 on a real Mac or Linux setup yet. If you do, an issue with what you saw helps a lot.
- A job's size is a guess until it has run a few times. Agents can say `--mem` when they know better.
- Before Studio Lock has seen your jobs a few times, a burst of jobs can finish later than with no scheduler, 9 to 10%
  later in our tests on small cloud computers; after that, about even.
- Intel Macs aren't supported.

## Upgrading

From version 1 or 2: busy now answers 75 at once instead of waiting (add `--wait 60` to wait), resource names are
optional, and old slips are respected until they end. Details in the [changelog](CHANGELOG.md).

To the version 4 beta, and back again: [docs/UPGRADE.md](docs/UPGRADE.md).

---

If Studio Lock saves you time, a star helps other people running AI agents find it, and following me on GitHub is the
best way to hear when the next version lands. Ideas and bug reports are welcome in Issues.

Studio Lock by B7. Created and directed by Karim Baz, built with Claude.

Free and open source under the [Apache License 2.0](LICENSE) (versions up to 3.0.0 were MIT). Copyright B7 Collective LLC. "Studio Lock" and the logo are trademarks of B7 Collective LLC; see [TRADEMARKS.md](TRADEMARKS.md). Contributions are welcome, with nothing to sign; see [CONTRIBUTING.md](CONTRIBUTING.md).
