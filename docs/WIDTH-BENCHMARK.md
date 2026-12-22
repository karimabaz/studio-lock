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

## Parts 2 and 3: what is the same

The harness, the measures, the pair rule, the 5% rule, the cleanup and the arrival rule (seed 7, one minute) are part
1's. Every job is another project's own build or test command at a pinned commit, none of them in part 1. Three
runners each, 7 runs per runner, first day only (nothing learned), because that is the harder case and the runners are
shared:

1. none, lock, new, serial, new, lock, none
2. new, lock, none, serial, none, lock, new
3. none, new, lock, serial, lock, new, none

The jobs were chosen from one run of each alone, on a 2-core, 7 GB cloud workspace, before any comparison existed. No
job is added, dropped or resized after this page is committed. If a job can't run on the runners at all (it fails
alone too), that is said, and its failures are shown in every arm.

## Part 2: a 2-core computer

An earlier internal bench with mock jobs found Studio Lock 48% slower on 2 cores. Here GitHub's runner is limited to 2
processor cores and 8 GB for the whole benchmark ([bench/ab/small.sh](../bench/ab/small.sh)), as a 2-core computer has.
The jobs ([two-core.json](../bench/ab/two-core.json)) are mixed on purpose: two fill both cores all the way, two partly,
one is a bare `make` that uses one core, and one mostly waits. Running them one at a time leaves cores idle.

| Job | Project (license) | Command | Alone, 2 cores |
|---|---|---|---:|
| `fmt-build` | fmtlib/fmt 12.2.1 (MIT) | `cmake --build build` | 200 s |
| `zstd-build` | facebook/zstd 1.5.7 (BSD-3-Clause) | `make` | 126 s |
| `caddy-build` | caddyserver/caddy 2.10.2 (Apache-2.0) | `go build ./...` | 114 s |
| `ripgrep-test` | BurntSushi/ripgrep 16.0.0 (MIT) | `cargo test --workspace` | 70 s |
| `tornado-test` | tornadoweb/tornado 6.5.10 (Apache-2.0) | `.venv/bin/python -m tornado.test` | 26 s |
| `cobra-test` | spf13/cobra 1.10.2 (Apache-2.0) | `go test ./...` | 22 s |

What to expect: Studio Lock keeps 4 GB free on an 8 GB computer, a memory rule this change doesn't touch, so it can
still run few jobs side by side here.

## Part 3: memory really runs short

The whole runner (4 cores, 16 GB, 3 GB of swap), and six agents that check the types of one large project, VS Code, at
about the same time, each in its own copy, plus one build and one test suite of other projects
([memory.json](../bench/ab/memory.json)). One such check peaks at 4 to 4.6 GB, so the eight peaks add up to about 26 GB,
and the memory fills within seconds of the start, not at the end of a link.

| Job | Project (license) | Command | Alone: time on 2 cores, peak memory |
|---|---|---|---:|
| `vscode-check-1` to `-4` | microsoft/vscode 1.109.5 (MIT) | `node --max-old-space-size=8192 node_modules/typescript/bin/tsc --project ./src/tsconfig.json --noEmit --skipLibCheck` | 126 s, 4.0 GB |
| `vscode-native-1`, `-2` | the same | `npx tsgo --project ./src/tsconfig.json --noEmit --skipLibCheck` | 46 s, 4.6 GB |
| `caddy-build` | caddyserver/caddy 2.10.2 (Apache-2.0) | `go build ./...` | 114 s, 0.4 GB |
| `tornado-test` | tornadoweb/tornado 6.5.10 (Apache-2.0) | `.venv/bin/python -m tornado.test` | 26 s, 0.4 GB |

This part also checks the memory side of the change: the first guess for a job that takes 4 GB or more is now 4 GB on
this computer, where it was 6 to 8. If more memory trouble (swap, kills, failed jobs) appears with the change than
before it, the change is not safe, whatever the times say.
