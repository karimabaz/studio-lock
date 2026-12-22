# How many cores a job gets: what was wrong, and the rule now

Written December 22, 2026, before the change was built. The question: why did Studio Lock 4 not finish a burst of work
sooner than starting everything at once ([the A/B benchmark](https://github.com/karimabaz/studio-lock/blob/claude/v4-ab-bench/numbers/ab/README.md)),
and what is the simplest fix?

## What was wrong

**1. A job's cores were fixed when it started, at the cores divided by the jobs running at that moment.** Tools read
their worker count once (`GOMAXPROCS`, `CARGO_BUILD_JOBS`, a `-j`), so a job that started in a crowd kept 1 or 2 of 4
cores after the crowd had gone, and cores sat idle. In the first-day runs where that happened to a long job, 639 to
988 core-seconds were left idle, against 378 to 448 in the others; in the warm runs 353 to 997 against 95 to 100.

**2. Which jobs were narrowed was close to a coin toss.** Since December 18 a job kept every core when free memory
covered its learned peak. But a job that waited for memory starts at the moment its booking just fits, and the width
rule read free memory again a second later. If a little less was free by then, the job was narrowed for its whole
life. That is why `prometheus-test` got 4 cores in 3 warm runs and 1 core in the other 3 (343 to 426 seconds against
533 to 875), with the same booking and the same history. A job with fewer than 3 learned runs was always narrowed when
anything else ran.

**3. The first guess of memory was too big for a small computer.** With nothing learned, a build booked half the
memory of a 16 GB computer and a test over a third, so jobs ran nearly one at a time. The nine jobs peaked at 0.3 to
4.2 GB.

**4. Two to four seconds were lost at every hand-over.** The background service looks for the next job every 4 seconds,
not when a job ends. In the first-day runs that adds up to 7 to 17 seconds with no job running at all.

**5. Full width alone does not beat starting everything at once on a full processor.** The three warm runs where every
job had 4 cores kept the processor 97% busy, but used 13% to 14% more processor time than one at a time for the same
work: threads share cores and caches. That is why one at a time did well there. It is a property of this workload (every
job alone nearly fills 4 cores), not a rule: see the replays below.

## On a 16-core studio PC

From its history of about 2,700 jobs with a recorded width (16 cores, 32 threads, 64 GB; only totals are given here):

- 38% of the jobs, and 65% of all job time, ran narrower than the full 16. In 9 of 10 of those, 8 or more of the 32
  threads were idle on average while the job ran.
- 8% of the jobs (21% of job time) used at least 70% of the few cores they were given while 8 or more threads were
  idle: the ones that could really have gone faster.
- The processor was full (95% or more) during only 2% of the jobs. Waiting for idle cores would almost never apply.
- 46 commands ran at two or more widths, 2 to 8 times apart. Their peak memory was 1.05 times as high at the wider one
  (median), so multiplying a narrow run's peak by the width, as the old rule did, asks for far too much.

## How other systems treat it

- **Work-conserving schedulers** (Linux, Windows) never leave a core idle while something wants it, and share by weight
  or priority when there isn't enough ([Linux nice levels](https://docs.kernel.org/6.18/scheduler/sched-nice-design.html)).
- **GNU make** (`-l`), like Ninja's load limit, holds back
  [another job while the load is above a limit](https://www.gnu.org/s/make/manual/html_node/Parallel.html), but always
  lets one run. Its jobserver shares one pool of slots between programs that join; Studio Lock already offers one.
- **Slurm's backfill** starts a smaller job early
  [only if no job ahead of it would start later](https://slurm.schedmd.com/sched_config.html), which needs good time
  limits. Studio Lock has none on the first day.
- **Moldable jobs** choose a width at start and keep it; **malleable** jobs can change it. Nearly every tool here is
  moldable, so the width has to be right for the job's whole life, not for its first second.

## What was tried, by replay

Random workloads that are not the benchmark's (4 to 14 builds, tests, one-thread jobs, jobs that mostly wait, and short
jobs), replayed with a simulated clock through Studio Lock's own booking, planner and width code. Time to finish
everything, divided by the time with no scheduler; 40 workloads per line, all starting within a minute.

| Computer | | Before | Full width | Full width and a smaller first guess |
|---|---|---:|---:|---:|
| 4 cores, 16 GB, first day | median | 1.11 | 1.08 | **1.00** |
| | 1 in 10 worse than | 1.33 | 1.32 | **1.08** |
| 8 cores, 32 GB, first day | median | 1.25 | **1.00** | the same rule |
| | 1 in 10 worse than | 1.55 | **1.04** | |
| 16 cores, 64 GB, first day | median | 1.16 | **1.01** | the same rule |
| | 1 in 10 worse than | 1.89 | **1.02** | |
| 16 cores, 64 GB, 60% learned | median | 1.01 | **1.00** | the same rule |
| | 1 in 10 worse than | 1.96 | **1.01** | |

Rejected, from a lighter simulation of 120 workloads per size:

- **Start another job only when cores are measured idle** (make's `-l`): about 4% sooner than no scheduler on the
  benchmark's own kind of work, but on 8 cores and more 1 in 10 workloads finished 17% to 28% later, because a long job that waits its turn ends
  last, and short jobs waited several times longer. It also breaks the rule that a job waits only when starting it would hurt.
- **Wait for a full-width slot**: the same trade, and it needs run times nobody knows on the first day.
- **Give later jobs a lower priority than earlier ones**: 12% to 17% later in 1 of 10, for the same reason.
- **Raise a running job's cores** (processor affinity or a quota): only needed if the cores are capped. A number a tool
  has already read can't be raised, so not lowering it is simpler.

## The rule

1. **A job gets every core**, and the operating system shares them, below the person's own programs. It is narrower only
   when its learned peak at full width is more than what it booked and more than the memory measured free: then the cores
   are divided by the jobs running, as before.
2. The booking a job was let in with is not checked a second time.
3. A peak measured at that width or a wider one beats one multiplied up from a narrower run.
4. With nothing learned, a job without graphics books at most a quarter of the computer's memory. Computers with 32 GB
   or more book as before.
5. The service looks for the next job as soon as one ends.

What did not change: who goes first, the memory floor, the count of jobs that just started, the memory guard, `--flex`,
the person's mode, order and priorities, and the check for a full processor while the person is at the computer.

**What it can't do:** make a full processor faster than one job at a time when every job alone fills it.
