# The A/B benchmark: the same real builds and tests, with Studio Lock and with no scheduler

This page is the method. It was committed before any measured run. Later changes appear only as dated notes at the
end, and a run made under an older method is set aside openly, never silently.

**The question.** When several AI agents start real builds and tests on one computer at about the same time, does
putting them through Studio Lock 4 finish the work sooner, later, or about the same, and what does it do to memory and
to how the computer feels? An earlier internal bench with mock jobs found Studio Lock 48% slower on a burst of jobs on
a 2-core machine. The rules were changed after that ("never slower", December 17, 2026). This benchmark is meant to
settle whether the change worked, on real work and on a machine anyone can use.

It differs from `studio_lock bench` ([BENCH.md](../BENCH.md)), which runs mock jobs on your own computer.

## Where it runs

GitHub's free hosted Linux runner for public repositories (`ubuntu-24.04`: 4 processor cores, about 16 GB of memory,
about 3 GB of swap). One runner at a time.

## The workload

Nine jobs from six well-known open-source projects, each at a pinned commit. Every project's license allows cloning,
building and running it; nothing of theirs is copied into this repository.

| Job | Project (license) | Command, as an agent would type it |
|---|---|---|
| `json-build` | nlohmann/json 3.12.0 (MIT) | `cmake --build build` (the whole unit test suite) |
| `ruff-build` | astral-sh/ruff 0.14.0 (MIT) | `cargo build --bin ruff` |
| `ruff-check` | the same, in its own copy | `cargo check --workspace` |
| `prometheus-build` | prometheus/prometheus 3.7.3 (Apache-2.0) | `go build ./cmd/...` |
| `prometheus-test` | the same, in its own copy | `go test ./tsdb/... ./promql/...` |
| `django-test` | django/django 5.2.8 (BSD-3-Clause) | `.venv/bin/python tests/runtests.py` (the full suite, SQLite) |
| `vue-test` | vuejs/core 3.5.24 (MIT) | `npx vitest run --project unit*` |
| `vue-check` | the same, in its own copy | `npx tsc --noEmit` |
| `redis-build` | redis/redis 7.2.11 (BSD-3-Clause) | `make -j4` |

The exact commits, tool versions and checksums are in [bench/ab/workload.json](../bench/ab/workload.json).

- **How it was chosen.** From one calibration run of each job alone, without Studio Lock, before any comparison
  existed ([numbers/ab/calibration/](../numbers/ab/calibration/)). Alone, the first eight take 10 to 151 seconds, about
  10 minutes one after another, and their separate memory peaks add up to about 17 GB on a machine with 16.8 GB.
  `ruff-check` was then added so that memory is contested as well as the processor. No job was added, dropped or
  resized after seeing a comparison.
- **Agents.** Each job is its own agent, in its own copy of the project, starting from a clean build. No job shares a
  build cache with another, so the work is the same in every arm and no order of jobs saves any.
- **Arrival times.** The jobs are shuffled and given start times inside one minute by a random generator with seed 7
  (the seed the existing bench uses): `python3 bench/ab/ab.py arrivals` prints them. Every arm uses the same times.
- **Nothing sets a worker count** except `make -j4`, which is part of that command. Each tool otherwise uses its own
  default, which is normally every core.
- **Fetched first.** Every download, install and configure step is done before anything is timed, and the jobs run
  with the package tools set to offline.

## The arms

- **A, no scheduler (`none`).** Every job starts at its arrival time, as an agent's shell would start it.
- **B, Studio Lock, first day (`lock`).** The same jobs at the same times through Studio Lock with its default public
  settings and nothing learned yet: a new, empty Studio Lock home for every run. **This cold case is the main
  comparison.** Each agent does what Studio Lock's own instructions say: `studio_lock start -- COMMAND`, then
  `studio_lock ticket status TICKET --wait 40` until it is done. No agent tells it anything more (no `--mem`, no
  `--cpu`, no priority). The background service that `studio_lock setup` installs is running, started as
  `studio_lock service run`.
- **B2, Studio Lock, warm (`lock-warm`).** The same, but the home starts with the history of three earlier runs of
  each job, which is when Studio Lock starts using measured costs. This is a second comparison, reported beside the
  first whatever it shows. The history is made once, on the same kind of runner, by running each job alone three times
  through Studio Lock (`ab.py learn`), and is kept in `bench/ab/learned-history.jsonl`. Every warm run starts from
  that same file.
- **C, one job at a time (`serial`).** No Studio Lock; the jobs run one after another in arrival order. A baseline,
  one run per machine.

Studio Lock is this branch's `studio_lock.py`, unchanged from `claude/v4-rc` at commit `fde60a0`. Nothing in it was
tuned for this benchmark; each result file records its SHA-256.

## Order, and how many

Three runners, one after another, each running all of its arms on the same machine in a mirrored order:

1. A, B, B2, C, B2, B, A
2. B2, B, A, C, A, B, B2
3. A, B2, B, C, B, B2, A

Between A and B alone that is ABBA, BAAB and ABBA: 6 pairs on 3 machines. On each machine the first run of B pairs with
the first run of A and the second with the second (the same for B2). C pairs with the mean of its machine's A runs.

Before every run: leftover processes ended, every job's folder put back exactly as it was installed, build caches
removed, the file cache and swap emptied, 20 seconds of quiet.

## What is measured

- **Time to finish everything** (the main measure): from the first arrival until the last agent has its result. With
  Studio Lock that includes its own overhead, up to the moment `ticket status` answers.
- For each job: its wait (arrival to start), its run time, and its exit code; and the mean time from asking to result.
- Memory: the most in use at once (total less available, read twice a second), data written to and read from swap, and
  the kernel's count of out-of-memory kills. Every job in every arm has the same out-of-memory score.
- Failures: a job fails when its own exit code isn't 0. A run is cut off after 45 minutes, and says so.
- **Responsiveness**: a small program at normal priority, standing in for a person's own app. It sleeps 0.1 seconds at
  a time and notes how late it wakes (99th percentile and worst), and once a second it times a fixed piece of work of a
  few milliseconds (95th percentile).
- Processor use and the kernel's pressure readings, in the raw files.

## How the results are read

Fixed before the measured runs, and applied by `ab.py report`, not by hand:

- Each measure is compared pair by pair. It is called **lower** or **higher** only when every pair points the same way
  and the median difference is at least 5% (and at least 5 seconds of waiting, 0.5 GB of memory, 0.1 GB of swap or 5
  milliseconds, for those measures). Anything else is **too close to call**.
- If Studio Lock is slower, the summary says so first.
- "Too close to call" is not proof that two arms are equal. The report gives the size of every pair's difference.
- A job that failed or was killed can make a run end early, so failures and kills are shown beside the times.
- Every run counts, whatever its result, and every run is listed. A runner that dies partway is reported with what it
  finished, and one more runner with the same order is added.
- The pilot only checks that the harness works. It is labeled as a pilot, kept, and excluded from the results.

## Limits

- A small cloud machine: 4 cores, 16 GB, no graphics card, no phone, nobody at the keyboard. It is not a studio PC.
  Nothing here tests turns for a graphics card, a phone or the desktop, or Studio Lock's rules for a person at the
  computer.
- One workload and one set of arrival times. Other jobs, or jobs spread over a day, can come out differently.
- Builds and tests only, no AI agent in the loop: a real agent can do other work while it waits.
- Hosted runners share their physical machine with others and can have different processors. That is why arms are
  compared only within one runner.
- Studio Lock can size some tools (CMake, Cargo, Go, Python 3.13) to fewer workers and not others (vitest, tsc, an
  explicit `make -j4`). The workload has both kinds.
- The warm history comes from jobs run alone, three times each. A real history is messier.

## Repeat it

On your own Linux machine (x86-64; Ubuntu 24.04 is what the published runs used), in one command:

```
sh bench/ab/run.sh
```

Or on GitHub's runners: fork the repository with all its branches, turn on Actions in the fork, and push any change to
`bench/ab/TRIGGER` on the branch `claude/v4-ab-bench`. That file says which mode to run and each runner's order. The
results are attached to the run as artifacts; put them in one folder and run `python3 bench/ab/ab.py report FOLDER`.

## Notes since the method was fixed

- **December 21, 2026, after the pilot and before any measured run: the cleanup between runs was fixed.** In the pilot
  `vue-check` took 9.6 seconds alone but 2.1 seconds in the second arm, because the type checker had left its own cache
  file behind in the first arm, so the second arm had less work to do. Now every job's whole folder is put back from an
  untouched copy before each run, instead of removing a list of build outputs, and each result file lists what changed
  outside those folders. The workload, arms, order, measures and rules are unchanged. The pilot
  ([numbers/ab/pilot/](../numbers/ab/pilot/)) is excluded, as planned.
- **December 22, 2026, after the measured runs: nothing in the method was changed.** The results are in
  [numbers/ab/](../numbers/ab/README.md). One thing the workload turned out not to do: the jobs' separate memory peaks
  add up to more than the machine has, but the most ever in use at once was 12.8 of 16.8 GB, so these runs test
  contention for the processor and not running out of memory. All three runners finished; no run was dropped or repeated.
