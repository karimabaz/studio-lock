# The A/B benchmark: results of December 21 and 22, 2026

Nine real builds and tests, started within a minute of each other on a 4-core, 16 GB cloud machine, with Studio Lock
4.0.0-beta.1 and with no scheduler. Three machines, 21 runs, every one listed in
[measured/SUMMARY.md](measured/SUMMARY.md). The method, fixed first, is
[docs/AB-BENCHMARK.md](../../docs/AB-BENCHMARK.md).

**Studio Lock did not finish the work sooner.** By the rule fixed beforehand the finishing time is too close to call,
but it leans slower: with nothing learned yet it finished later in 4 of 6 pairs (median 2% later, from 3% sooner to 6%
later), and with learned history in 5 of 6 pairs (median 4.7% later, from 1% sooner to 17% later).

**A plain one-at-a-time queue did as well or better here.** On each of the three machines it finished before every
Studio Lock run (which took 0.4% to 21% longer), gave each job its result sooner on average, and was the only arm in which no job
failed.

| Median (lowest to highest) | No scheduler | Studio Lock, first day | Studio Lock, warm | One at a time |
|---|---:|---:|---:|---:|
| Runs | 6 | 6 | 6 | 3 |
| Time to finish everything (s) | 846 (823 to 1038) | 862 (811 to 1103) | 919 (846 to 1103) | 825 (794 to 965) |
| Mean time from asking to result, per job (s) | 560 (545 to 699) | 412 (386 to 516) | 456 (445 to 594) | 377 (363 to 445) |
| Mean wait to start (s) | 0 | 314 (292 to 381) | 129 (113 to 150) | 286 (275 to 338) |
| Peak memory in use (GB) | 12.0 (11.7 to 12.8) | 5.4 (5.2 to 5.8) | 7.5 (6.6 to 9.4) | 5.2 (5.1 to 5.5) |
| Timer lateness, 99th percentile (ms) | 14.3 | 2.9 | 3.0 | 4.0 |
| Small piece of work, 95th percentile (ms) | 33.2 | 7.8 | 7.9 | 11.2 |
| Jobs that failed | 7 of 54 | 5 of 54 | 7 of 54 | 0 of 27 |
| Out-of-memory kills; data written to swap | 0; 0 | 0; 0 | 0; 0 | 0; 0 |

## What the data supports

Against no scheduler, on this workload and this kind of machine, in all 6 pairs for both Studio Lock arms:

- Each job got its result sooner on average: 26% sooner (first day), 18% sooner (warm).
- Peak memory was lower: 55% lower (first day), 36% lower (warm).
- The computer answered faster: a small timed task woke about 11 ms less late at the 99th percentile, and a small piece
  of work took about 8 ms instead of 33 ms at the 95th.

The 48% slowdown seen in the earlier internal bench did not appear: the worst single pair was 6% slower on the first
day and 17% slower warm. That bench was a different workload on a 2-core machine, so this does not show what the fix
would do there, and "never slower" is not shown either.

## What it does not support

- That Studio Lock finishes a burst of jobs sooner. It didn't.
- That Studio Lock beats simply running one job at a time. It didn't here.
- That it prevents memory trouble. Memory never ran short in any arm: the most in use was 12.8 GB of 16.8 GB, with no
  swapping and no kills. The jobs' separate peaks add up to more than the machine has, but they didn't come together.
- That it prevents test failures. Every arm but one-at-a-time had them. All 19 are three timing-sensitive kinds of test:
  a Vue test that must finish in 30 ms (every one of the 17 failed Vue runs), Vue's Suspense timing tests in some of
  those, and one Prometheus wait test (once warm, once with no scheduler).
- Anything about a studio PC, a graphics card, a phone, or a person at the keyboard.

## Seen afterward in the raw data (not a planned comparison)

Studio Lock picks a job's core count when the job starts and never raises it. The slower Studio Lock runs are mostly the
ones where a long job that obeys that count (`ruff-check`, `django-test`, `prometheus-test`) started while others were
running, got 1 or 2 of the 4 cores, and kept them after the others had finished, leaving cores idle:

- First day: the 3 runs where that happened were 2.6% to 6.2% slower than their pairs; the 3 where it didn't were 3.0%
  faster to 1.4% slower.
- Warm: the 3 runs where that happened were 5.3% to 16.9% slower; the 3 where it didn't were 0.9% faster to 4.2% slower.

This is a pattern in 12 runs, not a test of the cause.

With nothing learned, Studio Lock books 6 to 8 GB for a job that really peaks at 0.3 to 4 GB, so on a 16 GB machine it
ran the jobs nearly one at a time.

## Files

- `measured/`: the raw results (`runner-1.json` to `runner-3.json`), `summary.json` and `SUMMARY.md` (every run).
- `pilot/`: the pilot, excluded from the results; it found a flaw in the cleanup between runs, fixed before these runs.
- `calibration/`: each job alone, without Studio Lock (`solo.json`) and three times through it (`learn.json`).
