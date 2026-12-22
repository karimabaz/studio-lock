# Results

Made by `bench/ab/ab.py report` from the raw files beside this one. The method, fixed before these runs, is [docs/AB-BENCHMARK.md](../../../docs/AB-BENCHMARK.md).

Each cell: median (lowest to highest) over that arm's runs.

| Measure | No scheduler | Studio Lock, first day (nothing learned yet) | Studio Lock, after it has seen each job three times | One job at a time |
|---|---:|---:|---:|---:|
| Runs | 6 | 6 | 6 | 3 |
| Time to finish everything | 846 s (823 to 1038) | 862 s (811 to 1103) | 919 s (846 to 1103) | 825 s (794 to 965) |
| Mean time from asking to result, per job | 560 s (545 to 699) | 412 s (386 to 516) | 456 s (445 to 594) | 377 s (363 to 445) |
| Mean wait to start | 0 s (0.0 to 0.0) | 314 s (292 to 381) | 129 s (113 to 150) | 286 s (275 to 338) |
| Peak memory in use | 12.0 GB (11.7 to 12.8) | 5.4 GB (5.2 to 5.8) | 7.5 GB (6.6 to 9.4) | 5.2 GB (5.1 to 5.5) |
| Written to swap | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) |
| Timer lateness, 99th percentile | 14.3 ms (13.5 to 14.8) | 2.9 ms (2.9 to 2.9) | 3.0 ms (3.0 to 3.0) | 4.0 ms (4.0 to 4.1) |
| Timer lateness, worst | 27.3 ms (24.6 to 41.6) | 6.2 ms (5.7 to 8.9) | 6.5 ms (5.6 to 12.3) | 12.1 ms (10.9 to 13.6) |
| Small piece of work, 95th percentile | 33.2 ms (29.7 to 50.1) | 7.8 ms (7.8 to 9.4) | 7.9 ms (7.8 to 10.5) | 11.2 ms (10.9 to 14.4) |
| Jobs that failed | 7 of 54 | 5 of 54 | 7 of 54 | 0 of 27 |
| Out-of-memory kills | 0 | 0 | 0 | 0 |

## Against no scheduler, pair by pair

A difference is called only when every pair points the same way and the median is at least 5%.

### Studio Lock, first day (nothing learned yet)

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | +17.5 s (+2%) | 2 / 4 | too close to call |
| Mean time from asking to result, per job | -155.7 s (-26%) | 6 / 0 | lower |
| Mean wait to start | +313.9 s | 0 / 6 | higher |
| Peak memory in use | -6.6 GB (-55%) | 6 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -11.4 ms (-80%) | 6 / 0 | lower |
| Timer lateness, worst | -21.6 ms (-79%) | 6 / 0 | lower |
| Small piece of work, 95th percentile | -25.4 ms (-77%) | 6 / 0 | lower |

### Studio Lock, after it has seen each job three times

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | +42.8 s (+5%) | 1 / 5 | too close to call |
| Mean time from asking to result, per job | -102.0 s (-18%) | 6 / 0 | lower |
| Mean wait to start | +129.2 s | 0 / 6 | higher |
| Peak memory in use | -4.3 GB (-36%) | 6 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -11.3 ms (-79%) | 6 / 0 | lower |
| Timer lateness, worst | -20.4 ms (-76%) | 6 / 0 | lower |
| Small piece of work, 95th percentile | -25.3 ms (-76%) | 6 / 0 | lower |

### One job at a time

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -33.6 s (-4%) | 3 / 0 | too close to call |
| Mean time from asking to result, per job | -184.7 s (-34%) | 3 / 0 | lower |
| Mean wait to start | +285.7 s | 0 / 3 | higher |
| Peak memory in use | -6.9 GB (-56%) | 3 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -10.1 ms (-72%) | 3 / 0 | lower |
| Timer lateness, worst | -16.1 ms (-58%) | 3 / 0 | lower |
| Small piece of work, 95th percentile | -21.4 ms (-66%) | 3 / 0 | lower |

## Every run

| Machine | Order | Arm | Finished (s) | Mean wait (s) | Peak memory (GB) | Swapped out (GB) | OOM kills | Late p99 (ms) | Late worst (ms) | Work p95 (ms) | Failed jobs |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| runner-1 | 1 | none | 839 | 0.0 | 12.0 | 0.00 | 0 | 14.26 | 30.42 | 30.96 | vue-test |
| runner-1 | 2 | lock | 870 | 315 | 5.5 | 0.00 | 0 | 2.87 | 6.23 | 7.76 | vue-test |
| runner-1 | 3 | lock-warm | 846 | 127 | 8.0 | 0.00 | 0 | 3.01 | 6.16 | 7.78 | vue-test |
| runner-1 | 4 | serial | 825 | 286 | 5.1 | 0.00 | 0 | 4.02 | 12.09 | 10.87 | none |
| runner-1 | 5 | lock-warm | 846 | 131 | 7.5 | 0.00 | 0 | 3.01 | 6.79 | 7.94 | vue-test |
| runner-1 | 6 | lock | 828 | 313 | 5.5 | 0.00 | 0 | 2.88 | 8.87 | 7.75 | none |
| runner-1 | 7 | none | 853 | 0.0 | 12.0 | 0.00 | 0 | 14.03 | 25.92 | 33.51 | vue-test |
| runner-2 | 1 | lock-warm | 962 | 113 | 6.6 | 0.00 | 0 | 2.99 | 7.73 | 7.76 | vue-test |
| runner-2 | 2 | lock | 811 | 292 | 5.3 | 0.00 | 0 | 2.89 | 7.22 | 7.77 | vue-test |
| runner-2 | 3 | none | 823 | 0.0 | 12.1 | 0.00 | 0 | 14.44 | 24.55 | 29.74 | vue-test |
| runner-2 | 4 | serial | 794 | 275 | 5.5 | 0.00 | 0 | 3.98 | 10.88 | 11.16 | none |
| runner-2 | 5 | none | 833 | 0.0 | 12.8 | 0.00 | 0 | 14.75 | 27.47 | 32.87 | vue-test |
| runner-2 | 6 | lock | 854 | 312 | 5.8 | 0.00 | 0 | 2.89 | 5.68 | 7.76 | vue-test |
| runner-2 | 7 | lock-warm | 877 | 117 | 7.5 | 0.00 | 0 | 2.99 | 5.79 | 7.76 | vue-test |
| runner-3 | 1 | none | 1038 | 0.0 | 11.7 | 0.00 | 0 | 13.5 | 41.65 | 50.07 | vue-test |
| runner-3 | 2 | lock-warm | 1103 | 147 | 7.6 | 0.00 | 0 | 3.0 | 5.59 | 9.96 | vue-test |
| runner-3 | 3 | lock | 1103 | 376 | 5.3 | 0.00 | 0 | 2.89 | 6.12 | 8.73 | vue-test |
| runner-3 | 4 | serial | 965 | 338 | 5.2 | 0.00 | 0 | 4.07 | 13.63 | 14.44 | none |
| runner-3 | 5 | lock | 1016 | 381 | 5.2 | 0.00 | 0 | 2.92 | 5.79 | 9.44 | vue-test |
| runner-3 | 6 | lock-warm | 1045 | 150 | 9.4 | 0.00 | 0 | 3.03 | 12.33 | 10.53 | vue-test, prometheus-test |
| runner-3 | 7 | none | 1003 | 0.0 | 12.0 | 0.00 | 0 | 14.31 | 27.1 | 49.14 | vue-test, prometheus-test |

## Each job

Median seconds waited, then run, over that arm's runs.

| Job | No scheduler | Studio Lock, first day (nothing learned yet) | Studio Lock, after it has seen each job three times | One job at a time |
|---|---:|---:|---:|---:|
| json-build | 0.0, 574 | 285, 83.3 | 48.4, 428 | 262, 83.7 |
| ruff-build | 0.0, 757 | 0.6, 154 | 0.6, 508 | 0.0, 132 |
| ruff-check | 0.0, 690 | 533, 111 | 169, 467 | 508, 93.2 |
| prometheus-build | 0.0, 614 | 415, 128 | 481, 252 | 388, 125 |
| prometheus-test | 0.0, 534 | 184, 102 | 161, 480 | 185, 93.6 |
| django-test | 0.0, 799 | 631, 186 | 290, 579 | 582, 195 |
| vue-test | 0.0, 418 | 122, 64.5 | 0.6, 196 | 130, 44.1 |
| vue-check | 0.0, 173 | 287, 12.9 | 0.8, 54.3 | 174, 12.4 |
| redis-build | 0.0, 487 | 410, 47.4 | 11.1, 250 | 342, 46.3 |

## The machines

| Machine | Processor | Cores | Memory (GB) | Swap (GB) | System | Runner image |
|---|---|---:|---:|---:|---|---|
| runner-1 | AMD EPYC 9V74 80-Core Processor | 4 | 16.8 | 3.2 | Ubuntu 24.04.5 LTS | 20261129.29.1 |
| runner-2 | AMD EPYC 9V74 80-Core Processor | 4 | 16.8 | 3.2 | Ubuntu 24.04.5 LTS | 20261129.29.1 |
| runner-3 | AMD EPYC 7763 64-Core Processor | 4 | 16.8 | 3.2 | Ubuntu 24.04.5 LTS | 20261129.29.1 |
