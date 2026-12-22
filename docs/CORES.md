# How many cores a job gets: what was wrong, and the rule now

Written December 22, 2026, before the change was built; rewritten the same day after an independent review of the first
version found it unsafe, and corrected after a second one (both below). The question: why did Studio Lock
4 not finish a burst of work sooner than starting everything at once ([the A/B benchmark](https://github.com/karimabaz/studio-lock/blob/claude/v4-ab-bench/numbers/ab/README.md)),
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

**3. The first guess of memory is big for a small computer.** With nothing learned, a build booked half the
memory of a 16 GB computer and a test over a third, so jobs ran nearly one at a time. The nine jobs peaked at 0.3 to
4.2 GB. (Still so: see the first version, below.)

**4. Two to four seconds were lost at every hand-over.** The background service looks for the next job every 4 seconds,
not when a job ends. In the first-day runs that adds up to 7 to 17 seconds with no job running at all.

**5. Full width alone does not beat starting everything at once on a full processor.** The three warm runs where every
job had 4 cores kept the processor 97% busy, but used 13% to 14% more processor time than one at a time for the same
work: threads share cores and caches. That is why one at a time did well there. It is a property of this workload (every
job alone nearly fills 4 cores), not a rule.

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

## The first version, and why it was taken back

The first version gave every job every core, and let a job nobody had seen before book at most a quarter of the
computer's memory. In simulation it finished first-day bursts almost as fast as starting everything at once. The review
showed what that cost:

- Eight first-time builds that take 0.8 GB per core ran a simulated 64 GB computer out of memory, where the old rule kept
  19 GB free. Two builds of 6.8 GB took a 16 GB computer to its last megabytes, where the old rule ran them one by one.
- An agent's own low memory claim counted as proof that every core fits.
- A build's smaller first guess made it "light" on small computers, so the person's "using" mode let it start.
- One quick run at full width hid what narrower runs had really taken.

Two softer versions were tried, where a first-time job got every core only when the free memory covered 1 or 2 GB for
each core of every unknown job. At 1 GB a core, jobs that took 1.6 GB a core still ran a simulated 32 GB computer out of
memory. At 2 GB a core there was almost no speed left to win. A guess can't be both safe and fast, so there is none.

## The second version, and what a second review took out of it

The second version sized first-time jobs as before, and let two or more runs at full width lower the estimate that comes
from multiplying up narrow runs. A second review showed why that is unsafe too. The same command can be a full build one
day and have almost nothing to do the next, so two quick runs at full width could hide what the real, narrow runs had
taken, and the job then got every core with no look at the free memory. On a simulated 16 GB computer with 8 cores, two
builds of 6.8 GB went from 3.1 GB of memory left to none. Most of the second version's simulated speed gain came from the
same rule. It is gone, and the gain went with it.

## The rule

1. **A job Studio Lock has measured (3 runs or more) gets every core** when its learned peak at full width fits what it
   booked. The free memory isn't read a second time: that second look was the coin toss. When it doesn't fit the booking,
   it still gets every core if the memory free now covers that peak; otherwise the cores are divided by the jobs running.
   A peak from a narrow run is multiplied up to full width, always, as before. So a job that has mostly run narrow is
   held against the free memory, as before; what changes is for jobs whose runs were at full width.
2. **A job never seen before is sized as before:** every core when it runs alone, otherwise the cores divided by the jobs
   running, whatever its agent claims.
3. **The service looks for the next job as soon as one ends.**
4. **On Mac and Linux jobs run 10 steps below normal priority**, not 5, so a busy program of the person's keeps more of a
   core when jobs fill the processor. A run inside a run isn't lowered a second time. On Windows they run "below normal",
   as before.

What did not change: who goes first, the first guess of memory, how a peak is learned, the memory floor, `--flex`, and
the person's mode, order and priorities. `--cpu` says what a job is counted as (2 or fewer is a light job); it has never
been a limit on the cores a job may use.

## Simulated results (not measured)

**In simulation this change makes a burst finish barely any sooner.** Random workloads that are not the benchmark's (4 to 14
builds, tests, one-thread jobs, jobs that mostly wait, and short jobs), replayed with a simulated clock and processor
through Studio Lock's own booking, planner and width code. Time to finish everything, divided by the time with no
scheduler; 30 workloads per line, all starting within a minute, the earlier runs at a mix of widths.

| Simulated computer | Jobs measured before | Before: median, 1 in 10 worse than, worst | Now: median, 1 in 10 worse than, worst |
|---|---|---:|---:|
| 4 cores, 16 GB | none (first day) | 1.12, 1.36, 1.80 | 1.11, 1.34, 1.76 |
| | about 60% | 1.03, 1.39, 2.16 | 1.02, 1.39, 2.16 |
| | all | 1.03, 1.26, 1.50 | 1.02, 1.25, 1.50 |
| 8 cores, 32 GB | none (first day) | 1.18, 1.55, 1.89 | 1.19, 1.54, 1.89 |
| | about 60% | 1.01, 1.58, 2.76 | 1.01, 1.58, 2.76 |
| | all | 1.00, 1.43, 2.08 | 1.00, 1.39, 1.65 |
| 16 cores, 64 GB | none (first day) | 1.21, 1.70, 2.44 | 1.21, 1.70, 2.44 |
| | about 60% | 1.01, 1.70, 2.81 | 1.01, 1.70, 2.81 |
| | all | 1.00, 1.01, 2.81 | 1.00, 1.01, 2.81 |

With every earlier run at full width (40 workloads per size) both were within 1% of no scheduler at the median, with almost
no difference between them. The simulation doesn't bring out the coin toss, where free memory shifts in the second between
the two looks. Only measured runs can show what ending it is worth.

**What is still slower than no scheduler:** a burst of jobs nobody has seen before, and a job that has mostly run narrow.
A long one that starts in the crowd keeps its few cores, and this change doesn't fix that. And no rule makes a full
processor faster than one job at a time when every job alone fills it.

**A weakness that was there before and still is:** a job that has only ever run narrow, and is widened because the memory
free now covers its multiplied-up peak, keeps its smaller booking. Several started close together are each held against
the same free memory. Eight such builds at 0.8 GB per core, growing slowly, run a simulated computer out of memory with
the old rule and with this one, both with 64 GB and 16 cores and with 32 GB and 8 cores. The memory guard is what stands
behind it.

Rejected, from a lighter simulation of 120 workloads per size:

- **Start another job only when cores are measured idle** (make's `-l`): on 8 cores and more 1 in 10 workloads finished
  17% to 28% later than with no scheduler, because a long job that waits its turn ends last, and short jobs waited
  several times longer.
- **Wait for a full-width slot**: the same trade, and it needs run times nobody knows on the first day.
- **Give later jobs a lower priority than earlier ones**: 12% to 17% later in 1 of 10, for the same reason.
- **Raise a running job's cores** (processor affinity or a quota): a number a tool has already read can't be raised.
