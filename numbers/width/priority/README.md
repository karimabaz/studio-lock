# Priority: what a busy program of the person's keeps while jobs fill the processor

Measured December 22, 2026 on GitHub's runners (4 cores each) with [bench/ab/prio.py](../../../bench/ab/prio.py); the
method is in [docs/WIDTH-BENCHMARK.md](../../../docs/WIDTH-BENCHMARK.md), "Priority". Each cell: the share of one core the
person's program got in the three rounds.

| Job threads for each core | Linux, 5 steps lower (before) | Linux, 10 steps lower (now) | Windows, below normal (before and now) |
|---:|---:|---:|---:|
| 1 | 0.98, 0.97, 1.00 | 1.00, 1.00, 1.00 | 0.99, 0.99, 0.99 |
| 2 | 0.92, 0.89, 0.93 | 0.99, 0.99, 1.00 | 0.99, 0.99, 0.99 |
| 4 | 0.77, 0.67, 0.53 | 0.96, 0.97, 0.95 | 0.99, 1.00, 1.00 |

With nobody there the jobs did the same work at both Linux priorities: all readings at the same load were within 2%
of each other. How late the program woke did not change on Linux (95th percentile about 0.1 ms, 2.9 ms at 4 threads for each core;
one reading of 1.0 ms at 5 steps).

Not measured: macOS, a graphics card, more than one busy program, or a person's real programs.

`windows-first-try-not-valid.json` is the first Windows check. GitHub's Windows runner starts programs in the below
normal class (0x4000), so the program standing in for the person's wasn't at normal priority. The check now sets the
normal class itself.
