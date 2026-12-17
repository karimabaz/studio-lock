# The bench: Studio Lock with and without, on your own computer

`studio_lock bench` measures what Studio Lock changes on one computer. It runs the same fixed mock workload twice per
round, once without Studio Lock and once with it, and saves the numbers and a result card you can screenshot and
share. You never have to turn Studio Lock off for your real agents: the bench brings its own.

```
python studio_lock.py bench --dry-run         the plan and a time estimate; runs nothing
python studio_lock.py bench                   3 rounds (about 20 to 40 minutes on a 16-core computer)
python studio_lock.py bench --quick           a short trial run; the card says so (not for comparing computers)
python studio_lock.py bench --show-workload   the exact workload, as JSON
python studio_lock.py bench --export          a share file of the newest result, without anything identifying
```

Other flags: `--rounds N` (1 to 10, default 3), `--seed N` (default 7), `--on-real-job exit|wait` (default exit).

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
- **Without Studio Lock.** Each job starts the moment it arrives, with one worker per usable core, at normal priority:
  what agents and tools do when nothing coordinates them.
- **With Studio Lock.** Each job asks Studio Lock for a turn when it arrives (declaring its cores and its memory),
  then again every 4 seconds, as the background service's turn pass does. When booked it starts below normal
  priority with the worker count Studio Lock's right-sizing gives, as `studio_lock run` starts a job. This is Studio
  Lock's own booking, line, planner and right-sizing code, with its default shares (a quarter of the cores and memory
  kept for you) and presence off, so a moving mouse never changes the result.
- **Rounds.** Without, with, without, with (ABAB), 3 rounds each by default. First a 20-second resting reading;
  between runs a cool-down until heat and the processor are back near that resting level (at least 30 seconds, at
  most 5 minutes).
- **The verdict.** Each measure shows its spread across rounds (lowest to highest). When the two arms' spreads
  overlap, the card says "too close to call". With one round there is no spread, so it judges nothing.

## What it measures

- Time to finish all jobs; each job's wait to start and its run time.
- A responsiveness probe, the stand-in for mouse stutter: a tiny timer at normal priority that should fire every
  100 ms; how late it fires (median, 95th percentile and worst).
- Memory: the most in use at once, the commit charge (and its limit), and paging (Windows: pages per second; Linux:
  swap and major page faults).
- Heat, where your computer reports it (Windows for now): the hottest thermal zone's rise above resting, the share of
  readings held back by heat or power and the most held back, the graphics card's temperature and fan where its
  driver reports them. Nothing is shown where nothing is reported.
- Processor use on average, failed jobs, and freeze stops (below).

Everything, raw, is in the results file: every run, every job, the machine, the workload and the resting level.

## Safety

- The bench only ever starts and stops its own mock processes, by the handles it got when it started them. A mock
  ends by itself if the bench ends without stopping it.
- It refuses to start while a real job runs or waits on your board (or holds an older Studio Lock's
  whole-computer sheet, when your config names one), and while the glass is broken.
- During a run it reads your real board (and that sheet) twice a second. If a real job asks for a turn, it stops every mock within 2
  seconds and sets that run aside. By default it then exits; with `--on-real-job wait` it waits for 30 quiet seconds
  and runs that round again. A real job that asked during a run may wait one retry before it starts (about 4 to 9
  seconds for a ticket, longer for `run --wait`), so run the bench when your agents are idle.
- Its "with" arm books on a board of its own in a temporary folder, removed afterwards: a mock job never shows on,
  waits on or holds up your real board.
- The freeze guard: in either arm, when available memory falls under 10% of the total or 4 GB (the larger), or the
  commit limit passes 80% where the system enforces it, every mock stops at once and the run records a freeze stop,
  with the time and the numbers, instead of letting the computer lock up.
- No admin, no port, nothing sent anywhere. Only you start it: it asks for a word typed at your own terminal, so an
  agent can't.

## Limits

- One computer at a time. The numbers describe yours; another computer gives its own.
- Mock jobs, not real agents. They are shaped like real work but are not your builds, tests or models.
- Graphics card load is not simulated in this version, and neither are disk or network.
- Your Studio Lock settings (shares, priorities, presence) are not used: the "with" arm uses the defaults, so results
  compare across computers.
- Other programs you leave running count toward the numbers. Close what you can and leave the computer alone while
  it runs.
- Heat readings are Windows only for now.

## Sharing results

The results land in Studio Lock's home folder, under `bench/`, named by date and time: `bench-DATE-TIME.json` (the
full raw results) and `bench-DATE-TIME.html` (the card: open it in a browser and screenshot it; it never shows your
computer's name, your user name or a folder). `studio_lock bench --export` writes `bench-DATE-TIME-share.json`: the
same results without your computer's name, user name or any path. Studio Lock never sends either; posting them is
your choice. To compare with someone, run the same seed (`--seed`) and the default rounds.
