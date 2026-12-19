# Changelog

Each version came from something that went wrong, or something that could clearly be better, while several AI agents
shared one computer every day. The "Why" under each version is the story behind it.

## Unreleased: Studio Lock by B7

- **Fixes from the independent review of the beta's release candidate (Dec 19, 2026):** the route hook now follows the pass-through rule of established rewriting hooks such as RTK: it rewrites only one simple command (or `cd DIR && ` and one) and passes everything else through unchanged, so it never stops a command, never changes what `command -v`, `exec -a` or `[[ ]]` mean, and leaves quick commands (`npm install`, `pip install`, `ollama list`, `--version`, `--help`) alone. On Windows the hook rewrites only programs that resolve to a real `.exe`, and `run` finds npm, npx and `gradlew.bat` through `PATHEXT` and starts a batch file through `cmd.exe /d /s /c` with cross-spawn's escaping. As in GNU parallel's `--memfree`, a job with no other Studio Lock job on the computer is never held by the memory floor (a 7 GB computer could otherwise wait for good); its start line says so and the memory guard may still pause it. The output sweep never follows a link out of Studio Lock's home and removes only the file names Studio Lock writes. Only a ticket's own agent reading its result starts the 15-minute clock on its output.
- **The route hook, for five agent tools (Dec 18, 2026):** `setup` now installs a hook for Claude Code, Codex, Antigravity, Hermes Agent and OpenClaw that runs before the agent's shell command. A heavy command (a build, a test suite, a render, a local AI model, by the same rules `run` uses) comes back as `studio_lock run --to-stderr -- <command>`, light commands pass untouched in about 40 ms, because the hook runs only a small section of studio_lock.py. Following the pass-through rule of established rewriting hooks such as RTK, only a command the hook is sure of is rewritten (one simple command, or `cd DIR && ` and one); pipes, chains, loops, subshells, redirects to files and builtins pass through unchanged, and the hook never stops a command. On Windows it rewrites only programs that resolve to a real `.exe`, and `run` starts `.cmd` and `.bat` files as cross-spawn does. The hook never decides a permission, steps aside where the person's own Claude Code deny or ask rule, or Codex forbidden or prompt rule, matches the command, reads only the command, and fails open. `STUDIO_LOCK_HOOK=note` or `=off` in the tool's environment turns it down. Antigravity's hook goes in `~/.gemini/config/hooks.json`, Hermes's in `~/.hermes/config.yaml` (edited only in shapes setup can prove, never a file it can't read), and OpenClaw's is a plugin that the person links with `openclaw plugins install --link` (setup never edits OpenClaw's JSON5 config); OpenClaw and Hermes also get a skill. The earlier Claude Code and Codex hook, which only added a note, is replaced where it stands, and their `SessionEnd` hook now returns in about 45 ms instead of about 450 ms (its tidy-up runs as a detached process). `mvn` and `mvnw` now count as builds. `run --to-stderr` sends Studio Lock's own lines to standard error, so a routed job's standard output stays its own. docs/HOOKS.md has every tool's format, limits and sources.

**Why (route hook):** these five tools are the ones most people run on their own computers. Instructions alone can be forgotten after a long session is compacted; a hook runs every time.

- **A job's output doesn't linger (Dec 18, 2026):** what a job prints can hold a secret (a project's test printed a pairing key, and the file sat in Studio Lock's home for days). A finished ticket's output (`tickets/ID.log`) is now removed 15 minutes after its agent reads the result (`ticket status` or `ticket log`), and in any case a day after it was last written; `run`'s own output files (`out/`) left behind are removed after a day. Never while the job runs, waits or could still write (a ticket whose runner died while its job lives on keeps its output), and only names, times and the ticket's state are looked at, never the output itself. The hourly prune pass does it, and the background service runs that pass too. Output files are this user's alone (0600) where the system has permission bits. `ticket log` on a removed output says so; `ticket status` still tells how the job ended.

- **4.0.0-beta.1, the first public pre-release (Dec 2026):** `--version` says 4.0.0-beta.1. Studio Lock 4's rules are now the default for every agent; before, an agent got them only when `STUDIO_LOCK_V4_OWNERS` named it (or was `*`), so a fresh download quietly ran Studio Lock 3's rules. `STUDIO_LOCK_V4_OWNERS=none` gives every agent Studio Lock 3's rules again, and a list of owners still gives v4's rules to those owners only (docs/ROLLOUT.md). The first line of `status` now says what the rules agents get keep for you: with v4's, nothing kept aside, jobs at lower priority and the memory floor; with v3's, the share kept free as before. `status --json` and `report` carry `machine.rules`, and with v4's rules their `keep_cores` is 0 and `keep_memory_gb` is the floor. `status` exits 0 (room) by v4's own rule too: measured free memory above the floor, cores never booked hard. The bench's "with" arm now lowers its mock jobs 5 steps from where they started (as `run` does), never to an absolute nice 5. The B7 kit edition (`rollout/kit`) keeps its own gate.

- **Run size (version 4, Dec 18, 2026):** watch-only. `studio_lock insights --run-size [--project P]` (and a Run size card on the Insights tab, and `run_size` in `/api/insights` and the export) shows which sizes of test or build run passed most often on this computer, per project and tool (gradle, pytest, jest, vitest, playwright, xcodebuild, tsc, cargo, npm or pnpm scripts and more): by run length, peak memory and, when the agent says, scope and test count; the pass rate, failures that passed on a rerun of the same commit (the flaky or timeout sign) and failures that stayed failed, timeouts, passing runs per machine hour, first runs against reruns, quiet against busy starts, commits run over and over (the stuck-in-a-loop sign) and suites that grow. It also counts failures that came with something only Studio Lock could see: memory pressure, the commit limit, paging, a guard pause, a narrower width, heavy load outside its jobs. A "sweet spot" appears only with 20 or more runs in two bands, over the last 14 days, and is what this machine measured, never a rule. Agents may tell it `--scope`, `--tests` and `--timeout` (their own limit; Studio Lock never stops a job for it); finished runs now record how they ended (exit, signal, timeout), the lowest free memory, the worst pressure and paging while they ran, and the machine at their start. Nothing orders or admits jobs by any of it, and no job output is ever read.

**Why (run size):** Karim, Dec 18: on a local machine, the bigger the test, the more likely it fails and times out; he wants to find the right size, "not too small and kind of stuck in a loop and it's not too big and constantly failing", on his PC and for anyone who downloads it.

- **Four tabs, and your phone with no app (Dec 18, 2026):** the dashboard is now Overview (everything going on, with the line reorderable right there), Insights (heat and output, booked against used, leftovers and disk space, and the measured insights once a day of data exists: busy vs idle, waits by cause, heavy load outside Studio Lock's measured jobs, day by day, repeat work as information only, and the AI Intake Form's estimate accuracy, unused bookings, blocked minutes and what its routing would have done), Recommendations (changes to Studio Lock itself, each with its measured size) and History (every job and decision, filtered by project, type and the last 24 hours, 3 or 7 days, 50 to a page, with "Export everything"). The page no longer says a share is "kept free" for you: version 4 keeps nothing aside and runs agent jobs at lower priority, so it says that. "Open on your phone" (or `studio_lock phone web`) shows a QR code; the phone's browser trades its one-time, 5-minute code for a key of its own and sees the same dashboard over your private Tailscale network. Studio Lock listens for it only on that private address and only once a phone is paired or the button was pressed; without Tailscale it explains the setup instead.

**Why (phone):** Karim, Dec 18: "I shouldn't have to switch on Phone Link. It should just work... other people might not be using the B7 Launcher... they should still be able to view it even if it's just a link in the browser."

- **Measuring the machine (version 4, Dec 18, 2026):** watch-only. Once a minute the background service (or the dashboard page) takes one cheap look at the whole machine in a thread of its own and keeps hourly totals in `machine-hours.jsonl` (lowest, mean, 95th percentile and highest of processor busy, free memory, commit or swap, graphics busy where it is cheap, free disk; processor time inside and outside Studio Lock's jobs, and of known AI runtimes by name only: Ollama, LM Studio, llama-server, mlx_lm, vLLM). About 0.6 KB an hour, rotated so months stay small; no presence, no person, no other process names. `studio_lock insights` (and `/api/insights` on the dashboard, with its key) says how many jobs finished per day, how much capacity sat idle, why jobs waited and for how long, how much heavy processor time didn't go through Studio Lock, repeat work (information only), and a short ranked list of Studio Lock changes that could raise output, each sized from the data. `export --month` now carries the machine's daily totals and the month's insights. Finished runs carry the folder's git commit. Every field, its unit and how it is measured: docs/METRICS.md. Nothing changes what a job experiences; `"machine_rollup": false` turns it off.

**Why (measuring):** Karim's two-week study of how Studio Lock can raise the machine's output: "Whatever data is gathered needs to be structured and efficient. And we need to make it easy for other people to do the same thing if they download it."

- **Memory guard reasons name their numbers (Dec 18, 2026):** a wait for the commit limit now says how much is used, the limit and the mark that triggered it ("58.2 GB of a 64.0 GB commit limit used (91%, over the 85% mark)"), in the wait's reason and in the guard's own rows. Found live: 125 waits in one morning that said only "the commit limit is nearly full".

- **The dashboard's switch asks first, and switches back without the terminal (Dec 18, 2026):** every mode button opens a confirm on the page first (Cancel is the default). Going back to "Share it" no longer needs a typed command: a Studio Lock box opens on your own screen (No is the default) and only Yes there switches; the page's key alone still never gives agents more room. One box at a time, a one-minute pause after a No, and no answer in 2 minutes is a No. Where no box can open, the page shows the command as before. After a switch from the page, Undo puts back the mode that was on before, for one minute. The history says "dashboard, confirmed on screen". Break the glass, restore, Phone link and the command line are unchanged.

**Why (switch back):** Karim clicked "I'm using it" by accident and couldn't switch back from the page: "make it confirm before switching" and "make it so I don't have to do some terminal nonsense to switch between modes".

- **Setup adds the shortcuts:** "Studio Lock", "Studio Lock reorder" and "Studio Lock bench" are added by setup (and removed by `setup --undo` when unchanged); `--no-service` skips them.
- **License:** future versions are under the Apache License 2.0, which adds an explicit patent grant. Versions up to and including 3.0.0 (commit 107f2bb) stay under MIT. Still free and open source.
- **Ownership:** B7 Collective LLC holds the copyright. The name and logo are B7 trademarks (see TRADEMARKS.md).
- **Contributions:** welcome, with nothing to sign. By opening a pull request, your contribution is under Apache 2.0 and MIT (see CONTRIBUTING.md). Everyone who reports a bug or sends a fix is credited here.
- **Thanks:** ghostfix-pm tested Studio Lock 3 on Linux and found six real bugs (pull request #2): naming `gpu` as a resource didn't book the graphics card, notes leaking into JSON output, numbers checked only after a booking, the dashboard's switch answered with a dropped connection, unclear errors for a badly shaped config or board, and a traceback on a closed pipe. Version 4 fixes each of them.

- **Never slower (version 4, Dec 17, 2026):** Karim's rule: "Under no circumstance should Studio Lock be slowing things down. The idea is to make things efficient and orderly. Build faster, build better, never get locked out." Studio Lock 4 keeps no cores aside and never makes a job wait for the sum of bookings: a job waits only when starting it would measurably hurt (memory or the commit limit would fall below the floor, 10% of the memory or 4 GB, the larger, plus a spike margin from how fast free memory is falling and what jobs with a measured peak are still to take), when a device it needs is signed out, or when the person's own switch says so; while the person is at the computer, a processor or disk saturated for 10 seconds also holds new heavy starts. Every wait names its measured numbers ("starting now would leave 3.1 GB of memory free, below the 6.4 GB floor"). Right-sizing spreads every core over the running jobs. Arriving at the desk never pauses or slows a running job. The real case behind it: two tests were told "1.1 GB of 32 GB is free" for ten minutes while 21 GB was measured free.

- **The bench (version 4):** `studio_lock bench` runs one fixed, documented mock workload on your computer without Studio Lock and with it (its own booking, line and right-sizing, on a board of the bench's own), alternating over 3 rounds, and saves the raw numbers and a result card to screenshot: total time, a responsiveness probe, memory, paging, heat, failures and freeze stops, with "too close to call" when the rounds overlap. It never turns Studio Lock off for your real agents, refuses while a real job runs or waits, stops every mock within 2 seconds when one asks for a turn, and stops before memory runs out. `--export` writes a share file without your computer's name, user name or paths. See BENCH.md.

- **The bench after its review (version 4, Dec 17, 2026):** the with arm uses the never-slower rules and runs twice, with you simulated away and at the desk; mirrored order (ABC CBA); the same size of computer for every arm; it watches every board it knows (this shell's, the default home's, the service's) and stops when the person breaks the glass; its freeze stop sits inside the service's normal band (12%, the service's tight line plus 1.5 GB, or 4 GB; on Linux swap growth and memory pressure too); verdicts over finished runs only, failures and freeze stops as rates; the card says each arm's rules, the Python version, logical processors, disturbed runs, cool-downs that didn't reach rest and which heat source it used; `--scenario memory` adds a memory-heavy scenario; one bench at a time; and setup adds a "Studio Lock bench" shortcut (removed by `setup --undo`).

- **A real chip temperature (version 4, Dec 17, 2026):** on a computer whose only graphics is the processor's own (an APU, like the Ryzen AI Max+ 395), the graphics die is read on every sample, never waking a sleeping card, and named `chip_c` (`chip_c_peak` per job), since its temperature is the package's. `studio_lock heat --json` lists every thermal zone by name with its passive limit, and `studio_lock heat` shows a resting level kept by the service and the dashboard (one cheap sample a minute while no job runs, the last 24 hours in about 1 KB) and says when a zone looks fixed or a trip point.

- **Heat and fan readings per job (version 4, Windows for now):** watch-only, suggested by Kyle Kane (@kylekane on X). Each job's history notes the hottest thermal zone, how far the processor was held back by heat or power, and, for jobs that booked the graphics card, its temperature and fan where the driver reports them. `studio_lock heat` shows what this computer reports and what is missing and why; `"heat": false` in the config turns it off. Heat never changes whether a job runs, waits or pauses.

- **Dashboard integrations:** dashboards read Studio Lock, which runs no integration code: `report --format prometheus` (or `text`), `report --out FILE` once, `report.json` and `report.prom` kept fresh by the background service in Studio Lock's own folder (`report --where` prints where), and `/api/report` and `/metrics` on the local dashboard. A dashboard that can only receive gets a small script and a scheduled task of the person's own. INTEGRATE.md is the guide, written so an AI agent can do it from "integrate Studio Lock into my dashboard".

- **Phone link (version 4):** see Studio Lock in B7 Launcher. Off by default; `studio_lock phone pair` (or "Pair a phone" on the dashboard, confirmed at your terminal) shows a QR code to scan once. Then your phone reads the report, can say "I'm using it" or "Pause new jobs", and can move a waiting job up the line, over TLS with a pre-shared key on your own network (Tailscale works away from home). No second download, no account, no relay. Needs Python 3.13 or newer; everything else still runs on 3.8. The protocol is open: PHONE-LINK.md.

- **The dashboard needs no open window (version 4):** click **Studio Lock** in your Start menu, Applications or applications menu (setup adds it), or run `studio_lock dashboard --open`; it returns at once and opens a fresh page of its own in the background. The page's port opens when someone asks for the dashboard, only on 127.0.0.1, and closes after 30 minutes unused. Agents' `studio_lock dashboard` reuses a background page (the service's when it runs) only after checking Studio Lock's own process serves it. Reordering the line stays yours alone: **Studio Lock reorder** (or `dashboard --open --reorder` in your own terminal) opens a console that serves a fresh page itself; type the two words that page shows into the console, and that page may reorder while the console stays open. Only the page's first load gets the words, and any other load before your answer stops it. Nothing over the web can start or answer that. The background service starts by itself on the first booking, for this login only and only on your own files (`"service_autostart": false` turns it off). Background processes run isolated, with an environment Studio Lock builds. Every button, view, heading, number and pill has a tooltip, on hover and keyboard focus. Break the glass still only shows its command, which asks for a typed word. `--foreground` keeps serving the page from a terminal, but no longer lets it reorder: only the reorder console can.

**Why (no open window):** "I have to keep the terminal window open? No way." Nobody should do more than tell their AI agent "use Studio Lock". A page that lives in a terminal dies with it, and a port left open all day breaks the promise of no open ports.

- **Agents in a sandbox (version 4):** `studio_lock setup` now lets Codex's sandbox and Claude Code's optional one write Studio Lock's shared folder (the board, tickets, history), so telling a sandboxed agent "use Studio Lock" is the whole install. It adds only that folder (Codex's `writable_roots` or a permission profile's filesystem table; Claude Code's `sandbox.filesystem.allowWrite`) and touches no other setting; `setup --undo` cuts exactly what it added. The person's own files (the key, priorities, lockdown, Phone link, the mode, the audit log, the service's settings) move once into a private folder beside it, `~/.studio-lock-private`, which setup keeps out of the sandboxes it changes (it refuses where it can't, such as a private folder inside a project). In the shared folder Studio Lock never writes through a link, and every limit there only tightens. Details: docs/SETUP.md.

**Why (sandboxes):** inside a sandbox, Studio Lock couldn't write its own board, and the easy fix (letting the sandbox write the whole folder) would have let an agent rewrite the person's settings. Splitting the folder keeps both: agents book, and only the person loosens.
- **Which agent ran it (version 4):** every claim, wait, ticket and release in the history says which AI agent ran it (Claude Code, Codex, Antigravity, Cursor, Gemini CLI, GitHub Copilot, OpenCode, Amp, Cline, Hermes, OpenClaw), also when a launcher names the owner after the app. It comes from the markers each tool documents for the commands it runs, else from the agent program among the job's parent processes; an editor's own terminal (where the person types) names nobody. Also kept when known: the tool's version, its model and its effort level, which an agent may report with `--agent`, `--model` and `--effort` (or `STUDIO_LOCK_AGENT`, `_MODEL`, `_EFFORT`); a reported name never replaces a detected one. `metrics --by agent|model|effort|agent_model`, `history --by ...` and the monthly export compare them: waits, run times, failure rates and how far estimates were off. Nothing is read from prompts, chats, accounts, keys or another tool's settings.

**Why (which agent):** the person runs several agents and wants to compare them on real numbers, not impressions.

**Why (Phone link):** a separate companion app meant a second download, a second thing to trust and a second thing to keep running. If you have both, they should just connect.

- **Sandboxed agents and tool caches (version 4):** when an agent's sandbox can't write a package tool's shared cache outside the project (pnpm, npm, Yarn, Bun, pip, uv, Poetry, Go, NuGet, Hugging Face, Playwright, Electron), Studio Lock points that one cache folder inside the project for the job (`.studio-lock/cache`, kept out of git by its own `.gitignore`), using the tool's own documented setting for the version the project uses. It leaves alone any cache whose place someone already chose (the setting itself, a variable such as `XDG_CACHE_HOME` or `PNPM_HOME`, or the project's or the person's own config file), and it checks only when a sandbox is likely, so a normal computer pays nothing. pnpm's store, Playwright's browsers and Hugging Face and Electron downloads stay where they were first moved for every later job in that project, and Studio Lock tells the agent the one `pnpm-workspace.yaml` line that makes the person's own terminal agree. A failure it can't fix that way (Cargo, Gradle, Maven, whose homes also hold credentials, or an npm cache with files owned by another account) gets the exact fix instead, and a missing module the install should have provided, soon after such an install, names the install as the cause. The history keeps `why: sandbox_cache` and `cache_redirect`; `"cache_redirect": false` or `STUDIO_LOCK_CACHE_REDIRECT=0` turns the move off. pnpm started indirectly (`npm run`, `make`, `turbo`) doesn't get the project's store; if it stops with `ERR_PNPM_UNEXPECTED_STORE`, the failure explains the one-time rebuild, and adding `storeDir: .studio-lock/cache/pnpm/store` to `pnpm-workspace.yaml` avoids it.

**Why (tool caches):** an agent sandboxed to its project folder ran `pnpm install` through Studio Lock on Windows. Every write to pnpm's store in the person's AppData was denied, the install stopped halfway, and every check after it failed on a missing `tsc`. Nobody should have to untangle that by hand, and no agent should loosen its sandbox to get past it.

**Why:** Studio Lock is growing past a personal tool. A clear owner, a license companies are comfortable with, and a clear contribution path let it stay free and open for everyone while B7 keeps it healthy for the long term.

## 3.0.0 (December 15, 2026): shares of the computer

**Why.** Version 2's history log showed what one key for the whole computer really cost: agents waiting hours for
"the computer" while the job holding it used only part of it, for example a test run on a few cores while several
other agents sat in line. The waiting, not the work, became the slow part. Two more problems showed up at the same
time:

- The person sitting at the computer had no say. When agents started heavy jobs, the desktop slowed to a crawl, and
  the only fix was to stop agents by hand.
- The numbers were thin. Version 2 tried to measure graphics use with an NVIDIA-only tool, so on AMD and Intel
  graphics it recorded nothing, and it never measured processor or memory use at all.

**What changed.**

- **Shares instead of one key.** Processor cores, memory and the graphics card are budgets. Each job books only its
  share, by its type (tests 4 cores and 6 GB, a build 6 and 8, an AI job 2 cores, 24 GB and the graphics card, and so
  on), and starts as soon as its share fits. Jobs from different agents run side by side.
- **Your share comes first.** A part of the computer (a quarter, by default) is never booked. Jobs run at lower
  priority, and no heavy job starts while the computer is already busy, whoever is using it.
- **A switch for the person at the computer.** "I'm using it" lets only light jobs start; "Pause new jobs" starts
  nothing new. Running jobs always finish. Nothing in Studio Lock ever stops a job.
- **It measures and learns.** Every job's real processor time, busiest moment, peak memory and graphics load go into
  the history (on Windows through a job object, which counts the whole tree of processes a job starts). After three
  runs of the same job, the measured cost replaces the guess.
- **Fair turns.** A job that has waited 30 minutes keeps its place: others start only if it would still fit after
  them, or if they are light.
- **The dashboard.** `python studio_lock.py dashboard` opens a live page on your own computer: the bench (who has
  which share), what runs, who waits, devices, and the last 7 days. Its raw data is plain JSON, so any dashboard can
  show it (DASHBOARD.md).
- **Safer under pressure**, found by an independent review before release: a long job keeps its booking while its
  process runs (version 2 dropped it an hour past its estimate), a board file another program has open for a moment
  is never mistaken for an empty one, the board's lock is broken only when its holder is gone, and a reused process
  id never keeps someone else's booking.
- `selftest` checks every piece on your computer. `down` and `up` mark a device or tool as broken. `reset-board`
  recovers from a damaged board file without deleting it.

**Upgrading.** Busy now answers at once with exit code 75 (it was 2), and `run` no longer waits by default: add
`--wait 60` to wait on purpose. Naming resources in `run` and `claim` is now optional, since every job books a share
of the computer anyway; devices and tools you name still work one job at a time. Slips left by version 1 or 2 are
respected until they end. The config file is the same; detection no longer adds a "gpu" resource, because the
graphics card is part of every booking now (`--gpu`, or a tool marked `"gpu": true`).

## 2.0.0 (December 14, 2026): never wait blind

**Why.** One agent sat for about a day waiting for a test phone while it had other useful work queued, because the
sign-out command waited forever by default and said nothing about who held the phone or until when. Nobody could tell
afterwards how much time had gone to waiting, which jobs caused it, or whether the estimates were any good.

**What changed.**

- **Never blocks by default.** A busy answer comes back at once with exit code 75 (a standard "try again later"
  code), who holds the thing, since when and until about when. The agent does other planned work and asks again later.
  Waiting on purpose is `--wait`, at most 60 minutes per call, only when there is truly nothing else to do.
- **One shared history.** Every sign-out, wait, release and stale slip, from every agent, goes into one log: what the
  job was, how long it said it would take, how long it really took, whether it worked, and who waited on whom.
  `history` sums it up. That log is what showed the problem version 3 fixes.
- **Task types.** Every job says what kind of work it is (build, test, capture, render, AI, install or other), so the
  history shows where the time goes.
- **Down counts as busy.** `down` and `up` record when a device or tool is broken and why, so a broken phone isn't
  mistaken for a busy one, and the time lost is counted.
- **Short, honest holds.** A booking is at most 240 minutes; longer jobs are split.

Version 2 ran privately on one studio computer for its first day of real use. Everything it added is part of
version 3.

## 1.1.0 (December 8, 2026): detection

Finds common shared tools (ComfyUI, Ollama, LM Studio, Blender and others) and connected Android and iOS devices, adds
them to the config on its own, and never changes an entry you wrote yourself. Step-by-step setup in the README.

## 1.0.0 (December 2026): the sign-out sheet

One slip per shared tool or device. Sign out before using it, sign back in when done, all or nothing for jobs that need
several things, and slips from crashed jobs cleared on their own.
