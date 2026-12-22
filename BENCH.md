# The bench: Studio Lock with and without, on your own computer

`studio_lock bench` measures what Studio Lock changes on one computer. It runs the same fixed mock workload in each
round without Studio Lock and with it (once with you simulated away, once at the desk), and saves the numbers and a
result card you can screenshot and share. You never have to turn Studio Lock off for your real agents: the bench
brings its own. The "Studio Lock bench" shortcut (added by setup) runs it in a window of its own after your Yes in a
Studio Lock box, opens the card when it is done, and waits for Enter before it closes.

```
python studio_lock.py bench --dry-run         the plan and a time estimate; runs nothing
python studio_lock.py bench                   3 rounds (about 20 to 40 minutes on a 16-core computer)
python studio_lock.py bench --quick           a short trial run; the card says so (not for comparing computers)
python studio_lock.py bench --show-workload   the exact workload, as JSON
python studio_lock.py bench --export          a share file of the newest result, without anything identifying
```

Other flags: `--rounds N` (1 to 10, default 3), `--seed N` (default 7), `--on-real-job exit|wait` (default exit),
`--away` or `--present` (only one of the two Studio Lock arms), `--scenario memory` (the added memory-heavy scenario,
below).

## The method

- **The workload.** Nine mock jobs modeled on real agent work: 2 build-like (worker processes, processor-heavy,
  memory that grows), 2 test-like (20 bursts of processor work, each followed by a pause, memory held from the
  start), 1 AI-model-like (a quarter of the computer's memory loaded first at 2 GB a second and held, then steady
  processor work on threads) and 4 short jobs (one process, a second or two). The work is SHA-256 hashing (Python's
  standard library), so it is the same on every computer. `--show-workload` prints the spec built into Studio Lock
  and the jobs scaled to your computer.
- **Scaled by stated rules.** Work is a fixed number of units per usable core (short jobs: a fixed number); memory is
  a fixed share of total memory. On a 16-core, 64 GB computer the workload is about 2.6 million units and 28.8 GB in
  all, with the AI-model-like job holding 16 GB.
- **Fixed arrivals.** A random generator seeded with the seed shuffles the jobs and gives each an arrival time inside
  30 seconds. The same seed on the same size of computer gives the identical workload.
- **Without Studio Lock.** Each job starts the moment it arrives, with one worker per usable core (logical
  processor), at normal priority: what agents and tools do when nothing coordinates them.
- **With Studio Lock.** Each job asks Studio Lock for a turn when it arrives (declaring its cores and its memory),
  then again every 4 seconds, as the background service's turn pass does. When booked it starts below normal
  priority with the worker count Studio Lock's right-sizing gives, as `studio_lock run` starts a job. This is Studio
  Lock's own booking, line, planner and right-sizing code with its real default rules (never slower, Dec 17, 2026):
  no cores kept aside, every job gets every core and the operating system shares them (since Dec 22, 2026; before,
  the cores were divided by the running jobs: [docs/CORES.md](docs/CORES.md)); a job waits only when starting it would leave
  memory or the commit limit below the floor (10% of the memory or 4 GB, the larger, plus a spike margin), or, with
  you at the desk, while the processor or disk has been saturated for 10 seconds.
- **You away and at the desk.** The with arm runs twice per round: once with the person simulated away and once at
  the desk, so a moving mouse never changes the result and both cases are shown.
- **One size for every arm.** The computer's cores and memory (or `STUDIO_LOCK_CORES` and `STUDIO_LOCK_MEMORY_GB`
  when set) size the workload, the without arm and Studio Lock alike.
- **Rounds.** Mirrored order: without, away, at the desk, then at the desk, away, without (ABC CBA), 3 rounds by
  default, so each arm gets the same share of warm starts. First a 20-second resting reading; between runs a
  cool-down until heat and the processor are back near that resting level (at least 30 seconds, at most 5
  minutes); the card says when a cool-down didn't get there.
- **The verdict.** Each measure shows its spread across the finished rounds (lowest to highest); runs cut short by a
  freeze stop or the time limit are counted apart. When the two arms' spreads overlap, the card says "too close to
  call". With one round there is no spread, so it judges nothing. Failures and freeze stops compare as rates per
  run; when without was stopped in every round, the card says so.
- **The memory scenario (`--scenario memory`).** An addition, never the standard workload: the same jobs and
  arrivals, every job at its full memory share even with `--quick`, and the AI-model-like job holding 70% of the
  memory free above the freeze stop at the start (measured then, so it fits alone). Run all at once, the jobs need
  more than that, so without Studio Lock faces real memory pressure (the freeze stop ends it before any lockup).

## What it measures

- Time to finish all jobs; each job's wait to start (from its scheduled arrival) and its run time.
- A responsiveness stand-in (timer lateness): a tiny timer at normal priority that should fire every 100 ms; how late
  it fires (median, 95th percentile and worst). Windows with Python before 3.11 sleeps in steps of about 15 ms, too
  coarse for this: the card says so and judges nothing. Compare runs only on the same Python minor version.
- Memory: the most in use at once, the commit charge (and its limit), and paging (Windows: pages per second; Linux:
  swap and major page faults).
- Heat, where your computer reports it (Windows for now): the rise above resting of the chip (on a computer whose
  only graphics is the processor's own, an APU, its graphics die is the package: `chip_c`), else of the hottest
  thermal zone; the card says which. The share of readings held back by heat or power and the most held back, the
  graphics card's temperature and fan where its driver reports them. Nothing is shown where nothing is reported, and
  nothing is read when the config says `"heat": false`; the card says when heat readings stopped partway.
- Whether you used the keyboard or mouse during a run: such a run is marked as possibly disturbed.
- Processor use on average, failed jobs, and freeze stops (below).

Everything, raw, is in the results file: every run, every job, the machine, the workload and the resting level.

## Safety

- The bench only ever starts and stops its own mock processes, by the handles it got when it started them. A mock
  ends by itself if the bench ends without stopping it.
- It watches every board it knows of: this shell's, the default home's, and the board and config the background
  service uses (its service-env.json), with any older Studio Lock's whole-computer sheet those configs name. It
  refuses to start while a real job runs or waits on any of them, when any can't be read, and while the glass is
  broken. `--dry-run` lists what it watches.
- During a run it reads them twice a second. If a real job asks for a turn, it stops every mock within 2 seconds and
  sets that run aside. By default it then exits; with `--on-real-job wait` it waits for 30 quiet seconds, cools
  down, and runs that round again. If the person breaks the glass, every mock stops at once and the bench ends.
- One bench at a time on a computer; temporary folders left by a bench that ended abruptly are removed after an
  hour. A real job that asked during a run may wait one retry before it starts (about 4 to 9
  seconds for a ticket, longer for `run --wait`), so run the bench when your agents are idle.
- Its "with" arm books on a board of its own in a temporary folder, removed afterwards: a mock job never shows on,
  waits on or holds up your real board.
- The freeze guard: in every arm, when available memory falls under 12% of the total, the service's "tight" line
  plus 1.5 GB, or 4 GB (the largest), the commit limit passes 80% where the system enforces it, or on Linux swap
  grows 0.2 GB a minute or programs wait on memory 10% of the time, every mock stops at once and the run records a
  freeze stop, with the time and the numbers, instead of letting the computer lock up. This keeps the bench inside
  the live service's normal band, so it never logs memory trouble into your real history or unloads a local model.
- No admin, no port, nothing sent anywhere. Only you start it: it asks for a word typed at your own terminal, so an
  agent can't.

## Limits

- One computer at a time. The numbers describe yours; another computer gives its own.
- Mock jobs, not real agents. They are shaped like real work but are not your builds, tests or models.
- Graphics card load is not simulated in this version, and neither are disk or network.
- Your Studio Lock settings (priorities, presence) are not used: the with arm uses the defaults, so results compare
  across computers.
- Other programs you leave running count toward the numbers. Close what you can and leave the computer alone while
  it runs.
- Heat readings are Windows only for now.

## Sharing results

The results land in Studio Lock's home folder, under `bench/`, named by date and time: `bench-DATE-TIME.json` (the
full raw results) and `bench-DATE-TIME.html` (the card: open it in a browser and screenshot it; it never shows your
computer's name, your user name or a folder); the results never hold the computer's name. `studio_lock bench
--export` writes `bench-DATE-TIME-share.json`: the same results with the free-text fields scrubbed of your computer's
name, user name and any path, and times without their time zone. Studio Lock never sends either; posting them is
your choice. To compare with someone, run the same seed (`--seed`), the default rounds and the same Python minor
version.
