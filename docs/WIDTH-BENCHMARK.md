# The cores change, measured: the A/B benchmark again, and two more workloads

This page is the method, committed before any measured run. Later changes appear only as dated notes at the end. What
the cores change is, and why: [CORES.md](CORES.md).

## Part 1: the published A/B benchmark, run again

Everything in [AB-BENCHMARK.md](AB-BENCHMARK.md) is unchanged: the workload, the arrival times, the machines, the
cleanup, the measures, the pair rule, the 5% rule and the learned history. It was not used to tune the change; the
change was chosen on replays of other workloads. Two things differ:

- **Two arms are added.** "Studio Lock before" (`lock`, `lock-warm`) is the build the change started from,
  `claude/v4-final` at commit `9711a86`; its booking, planner, width and guard code is the same as in the build the
  published runs used. "Studio Lock with the cores change" (`new`, `new-warm`) is this branch's `studio_lock.py`. Each
  result file records both files' SHA-256.
- **The order** on each machine is the published one with the new arm beside the old one, mirrored around the
  one-at-a-time run as before:
  1. none, lock, new, lock-warm, new-warm, serial, new-warm, lock-warm, new, lock, none
  2. new-warm, lock-warm, new, lock, none, serial, none, lock, new, lock-warm, new-warm
  3. none, new-warm, lock-warm, new, lock, serial, lock, new, lock-warm, new-warm, none

Besides the published comparison against no scheduler, the new arm is compared with the old one by the same rule, first
run with first run and second with second on the same machine. Every run is reported.

## Parts 2 and 3

A 2-core computer, and a computer whose memory really runs short: their workloads and method are added here, in their
own commit, before they are measured.
