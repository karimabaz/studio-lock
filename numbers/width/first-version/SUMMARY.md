# Results of the FIRST VERSION of the cores change (taken back, not released)

"With the cores change" below means that first version, commit `984ef4f`. See [README.md](README.md).

Made by `bench/ab/ab.py report` from the raw files beside this one. The method, fixed before these runs, is [docs/AB-BENCHMARK.md](../../../docs/AB-BENCHMARK.md) with [docs/WIDTH-BENCHMARK.md](../../../docs/WIDTH-BENCHMARK.md).

Each cell: median (lowest to highest) over that arm's runs.

| Measure | No scheduler | Studio Lock before, first day (nothing learned yet) | Studio Lock with the cores change, first day | Studio Lock before, after it has seen each job three times | Studio Lock with the cores change, after it has seen each job three times | One job at a time |
|---|---:|---:|---:|---:|---:|---:|
| Runs | 6 | 6 | 6 | 6 | 6 | 3 |
| Time to finish everything | 707 s (685 to 730) | 736 s (683 to 751) | 689 s (666 to 708) | 698 s (685 to 708) | 697 s (672 to 717) | 695 s (667 to 708) |
| Mean time from asking to result, per job | 451 s (443 to 475) | 340 s (332 to 345) | 354 s (339 to 367) | 352 s (337 to 380) | 360 s (333 to 364) | 308 s (307 to 314) |
| Mean wait to start | 0 s (0.0 to 0.0) | 259 s (256 to 269) | 189 s (168 to 195) | 117 s (104 to 122) | 117 s (104 to 138) | 234 s (230 to 235) |
| Peak memory in use | 12.4 GB (12.1 to 12.5) | 5.7 GB (5.3 to 6.2) | 7.1 GB (6.3 to 7.3) | 7.5 GB (7.3 to 8.1) | 7.3 GB (7.0 to 8.0) | 5.6 GB (5.5 to 5.6) |
| Written to swap | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) | 0.0 GB (0.0 to 0.0) |
| Timer lateness, 99th percentile | 14.1 ms (13.1 to 14.7) | 2.9 ms (2.8 to 2.9) | 3.0 ms (3.0 to 3.0) | 3.0 ms (3.0 to 3.0) | 3.0 ms (3.0 to 3.0) | 4.2 ms (4.1 to 4.2) |
| Timer lateness, worst | 25.6 ms (23.6 to 28.8) | 5.6 ms (4.6 to 6.5) | 6.5 ms (5.6 to 8.0) | 8.4 ms (6.0 to 15.0) | 7.7 ms (6.9 to 9.0) | 10.6 ms (10.0 to 10.8) |
| Small piece of work, 95th percentile | 36.4 ms (28.1 to 42.1) | 8.0 ms (7.1 to 8.2) | 8.2 ms (7.2 to 8.6) | 8.2 ms (7.0 to 8.5) | 8.4 ms (7.1 to 8.9) | 12.1 ms (10.4 to 12.3) |
| Jobs that failed | 6 of 54 | 2 of 54 | 5 of 54 | 7 of 54 | 5 of 54 | 0 of 27 |
| Out-of-memory kills | 0 | 0 | 0 | 0 | 0 | 0 |

## Against no scheduler, pair by pair

A difference is called only when every pair points the same way and the median is at least 5%.

### Studio Lock before, first day (nothing learned yet)

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | +23.4 s (+3%) | 2 / 4 | too close to call |
| Mean time from asking to result, per job | -116.0 s (-26%) | 6 / 0 | lower |
| Mean wait to start | +259.4 s | 0 / 6 | higher |
| Peak memory in use | -6.6 GB (-54%) | 6 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -11.2 ms (-80%) | 6 / 0 | lower |
| Timer lateness, worst | -20.9 ms (-79%) | 6 / 0 | lower |
| Small piece of work, 95th percentile | -28.3 ms (-78%) | 6 / 0 | lower |

### Studio Lock with the cores change, first day

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -14.5 s (-2%) | 5 / 1 | too close to call |
| Mean time from asking to result, per job | -100.3 s (-22%) | 6 / 0 | lower |
| Mean wait to start | +188.8 s | 0 / 6 | higher |
| Peak memory in use | -5.3 GB (-43%) | 6 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -11.1 ms (-79%) | 6 / 0 | lower |
| Timer lateness, worst | -19.0 ms (-76%) | 6 / 0 | lower |
| Small piece of work, 95th percentile | -28.1 ms (-77%) | 6 / 0 | lower |

### Studio Lock before, after it has seen each job three times

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -8.8 s (-1%) | 4 / 2 | too close to call |
| Mean time from asking to result, per job | -98.5 s (-22%) | 6 / 0 | lower |
| Mean wait to start | +117.2 s | 0 / 6 | higher |
| Peak memory in use | -4.8 GB (-39%) | 6 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -11.1 ms (-79%) | 6 / 0 | lower |
| Timer lateness, worst | -16.9 ms (-67%) | 6 / 0 | lower |
| Small piece of work, 95th percentile | -28.0 ms (-77%) | 6 / 0 | lower |

### Studio Lock with the cores change, after it has seen each job three times

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -8.7 s (-1%) | 4 / 2 | too close to call |
| Mean time from asking to result, per job | -101.0 s (-22%) | 6 / 0 | lower |
| Mean wait to start | +117.0 s | 0 / 6 | higher |
| Peak memory in use | -5.0 GB (-40%) | 6 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -11.1 ms (-79%) | 6 / 0 | lower |
| Timer lateness, worst | -17.1 ms (-70%) | 6 / 0 | lower |
| Small piece of work, 95th percentile | -27.6 ms (-76%) | 6 / 0 | lower |

### One job at a time

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -11.4 s (-2%) | 3 / 0 | too close to call |
| Mean time from asking to result, per job | -141.8 s (-32%) | 3 / 0 | lower |
| Mean wait to start | +233.7 s | 0 / 3 | higher |
| Peak memory in use | -6.8 GB (-55%) | 3 / 0 | lower |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | -10.0 ms (-70%) | 3 / 0 | lower |
| Timer lateness, worst | -15.5 ms (-60%) | 3 / 0 | lower |
| Small piece of work, 95th percentile | -24.2 ms (-67%) | 3 / 0 | lower |

## The cores change against Studio Lock before it, pair by pair

### Studio Lock with the cores change, first day

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -39.1 s (-5%) | 6 / 0 | lower |
| Mean time from asking to result, per job | +18.4 s (+6%) | 0 / 6 | higher |
| Mean wait to start | -73.8 s (-28%) | 6 / 0 | lower |
| Peak memory in use | +1.4 GB (+26%) | 0 / 6 | higher |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | +0.1 ms (+4%) | 0 / 6 | too close to call |
| Timer lateness, worst | +1.2 ms (+24%) | 1 / 5 | too close to call |
| Small piece of work, 95th percentile | +0.0 ms (+0%) | 2 / 4 | too close to call |

### Studio Lock with the cores change, after it has seen each job three times

| Measure | Median difference | Pairs lower / higher | Verdict |
|---|---:|---:|---|
| Time to finish everything | -0.4 s (-0%) | 3 / 3 | too close to call |
| Mean time from asking to result, per job | -2.3 s (-1%) | 3 / 3 | too close to call |
| Mean wait to start | +5.2 s (+5%) | 1 / 5 | too close to call |
| Peak memory in use | -0.1 GB (-2%) | 5 / 1 | too close to call |
| Written to swap | +0.0 GB | 0 / 0 | too close to call |
| Timer lateness, 99th percentile | +0.0 ms (+0%) | 2 / 2 | too close to call |
| Timer lateness, worst | -0.2 ms (-3%) | 4 / 2 | too close to call |
| Small piece of work, 95th percentile | +0.2 ms (+3%) | 1 / 5 | too close to call |

## Every run

| Machine | Order | Arm | Finished (s) | Mean wait (s) | Peak memory (GB) | Swapped out (GB) | OOM kills | Late p99 (ms) | Late worst (ms) | Work p95 (ms) | Failed jobs |
|---|---:|---|---:|---:|---:|---:|---:|---:|---:|---:|---|
| runner-1 | 1 | none | 703 | 0.0 | 12.5 | 0.00 | 0 | 14.1 | 27.28 | 37.37 | vue-test |
| runner-1 | 2 | lock | 739 | 259 | 5.3 | 0.00 | 0 | 2.89 | 5.51 | 8.05 | vue-test |
| runner-1 | 3 | new | 697 | 186 | 6.7 | 0.00 | 0 | 2.99 | 5.57 | 8.25 | none |
| runner-1 | 4 | lock-warm | 685 | 119 | 7.5 | 0.00 | 0 | 3.0 | 13.91 | 8.21 | vue-test |
| runner-1 | 5 | new-warm | 710 | 104 | 7.2 | 0.00 | 0 | 2.99 | 6.98 | 8.77 | none |
| runner-1 | 6 | serial | 708 | 235 | 5.5 | 0.00 | 0 | 4.25 | 9.98 | 12.28 | none |
| runner-1 | 7 | new-warm | 690 | 124 | 7.2 | 0.00 | 0 | 2.99 | 6.88 | 8.06 | vue-test |
| runner-1 | 8 | lock-warm | 686 | 119 | 7.9 | 0.00 | 0 | 3.0 | 14.99 | 8.15 | vue-test |
| runner-1 | 9 | new | 708 | 192 | 7.3 | 0.00 | 0 | 2.99 | 5.78 | 8.23 | vue-test |
| runner-1 | 10 | lock | 751 | 263 | 5.6 | 0.00 | 0 | 2.87 | 6.49 | 8.22 | none |
| runner-1 | 11 | none | 730 | 0.0 | 12.1 | 0.00 | 0 | 13.06 | 23.65 | 42.15 | vue-test |
| runner-2 | 1 | new-warm | 717 | 130 | 7.3 | 0.00 | 0 | 2.99 | 7.37 | 8.74 | vue-test |
| runner-2 | 2 | lock-warm | 700 | 122 | 7.4 | 0.00 | 0 | 2.99 | 7.85 | 8.24 | vue-test |
| runner-2 | 3 | new | 707 | 193 | 6.3 | 0.00 | 0 | 2.99 | 7.96 | 8.58 | vue-test |
| runner-2 | 4 | lock | 737 | 260 | 5.9 | 0.00 | 0 | 2.87 | 5.63 | 8.04 | none |
| runner-2 | 5 | none | 706 | 0.0 | 12.4 | 0.00 | 0 | 14.29 | 24.42 | 37.01 | vue-test |
| runner-2 | 6 | serial | 695 | 230 | 5.6 | 0.00 | 0 | 4.25 | 10.64 | 12.14 | none |
| runner-2 | 7 | none | 707 | 0.0 | 12.5 | 0.00 | 0 | 14.15 | 28.77 | 35.78 | vue-test |
| runner-2 | 8 | lock | 734 | 256 | 6.2 | 0.00 | 0 | 2.88 | 6.06 | 8.19 | none |
| runner-2 | 9 | new | 680 | 180 | 7.0 | 0.00 | 0 | 2.99 | 6.89 | 8.08 | vue-test |
| runner-2 | 10 | lock-warm | 708 | 116 | 7.3 | 0.00 | 0 | 2.99 | 7.87 | 8.5 | vue-test |
| runner-2 | 11 | new-warm | 704 | 138 | 7.0 | 0.00 | 0 | 2.99 | 7.95 | 8.92 | vue-test |
| runner-3 | 1 | none | 685 | 0.0 | 12.2 | 0.00 | 0 | 13.77 | 24.96 | 28.12 | vue-test |
| runner-3 | 2 | new-warm | 672 | 110 | 7.9 | 0.00 | 0 | 3.0 | 7.99 | 7.08 | vue-test |
| runner-3 | 3 | lock-warm | 697 | 104 | 7.7 | 0.00 | 0 | 2.99 | 5.98 | 7.0 | vue-test, django-test |
| runner-3 | 4 | new | 679 | 168 | 7.1 | 0.00 | 0 | 2.98 | 7.01 | 7.16 | vue-test |
| runner-3 | 5 | lock | 683 | 258 | 5.3 | 0.00 | 0 | 2.89 | 4.73 | 7.14 | none |
| runner-3 | 6 | serial | 667 | 234 | 5.6 | 0.00 | 0 | 4.09 | 10.85 | 10.37 | none |
| runner-3 | 7 | lock | 702 | 269 | 5.8 | 0.00 | 0 | 2.8 | 4.63 | 7.22 | vue-test |
| runner-3 | 8 | new | 666 | 195 | 7.3 | 0.00 | 0 | 2.99 | 6.18 | 7.19 | vue-test |
| runner-3 | 9 | lock-warm | 708 | 106 | 8.1 | 0.00 | 0 | 2.99 | 9.0 | 7.11 | vue-test |
| runner-3 | 10 | new-warm | 674 | 109 | 8.0 | 0.00 | 0 | 3.01 | 8.97 | 7.18 | vue-test |
| runner-3 | 11 | none | 719 | 0.0 | 12.5 | 0.00 | 0 | 14.7 | 26.15 | 29.15 | vue-test |

## Each job

Median seconds waited, then run, over that arm's runs.

| Job | No scheduler | Studio Lock before, first day (nothing learned yet) | Studio Lock with the cores change, first day | Studio Lock before, after it has seen each job three times | Studio Lock with the cores change, after it has seen each job three times | One job at a time |
|---|---:|---:|---:|---:|---:|---:|
| json-build | 0.0, 467 | 231, 72.4 | 189, 182 | 120, 288 | 71.8, 332 | 212, 71.5 |
| ruff-build | 0.0, 614 | 0.6, 117 | 0.6, 226 | 0.7, 364 | 0.7, 390 | 0.0, 108 |
| ruff-check | 0.0, 559 | 446, 75.1 | 314, 203 | 167, 281 | 136, 305 | 419, 74.6 |
| prometheus-build | 0.0, 492 | 340, 106 | 284, 204 | 397, 181 | 380, 184 | 317, 104 |
| prometheus-test | 0.0, 427 | 155, 76.6 | 80.4, 163 | 39.0, 232 | 96.8, 229 | 151, 74.6 |
| django-test | 0.0, 659 | 504, 184 | 398, 258 | 289, 349 | 282, 353 | 474, 184 |
| vue-test | 0.0, 329 | 120, 35.8 | 0.7, 80.8 | 0.7, 143 | 0.7, 142 | 107, 35.2 |
| vue-check | 0.0, 126 | 237, 10.2 | 193, 37.4 | 0.8, 36.0 | 0.8, 37.2 | 142, 10.5 |
| redis-build | 0.0, 400 | 301, 39.4 | 262, 129 | 14.7, 184 | 12.4, 176 | 280, 38.2 |

## The machines

| Machine | Processor | Cores | Memory (GB) | Swap (GB) | System | Runner image |
|---|---|---:|---:|---:|---|---|
| runner-1 | Intel(R) Xeon(R) 6975P-C | 4 | 16.5 | 3.2 | Ubuntu 24.04.5 LTS | 20261129.29.1 |
| runner-2 | Intel(R) Xeon(R) 6975P-C | 4 | 16.5 | 3.2 | Ubuntu 24.04.5 LTS | 20261129.29.1 |
| runner-3 | AMD EPYC 9V45 96-Core Processor | 4 | 16.8 | 3.2 | Ubuntu 24.04.5 LTS | 20261129.29.1 |
