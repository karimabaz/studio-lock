# The cores change, measured

This page is the method for the version being released, committed before that version was measured. Later changes appear
only as dated notes at the end. What the change is, and why: [CORES.md](CORES.md).

In every part, "before" (`lock`, `lock-warm`) is the build the change started from, commit `9711a86`; its booking,
planner, width and guard code is the same as in the build the published A/B runs used. "With the change" (`new`,
`new-warm`) is this branch's `studio_lock.py`. "First day" means nothing learned; "warm" means it has seen each job three
times. Each result file records both files' SHA-256. The harness, the measures, the cleanup, the pair rule, the 5% rule
and the arrival rule (seed 7, one minute) are those of [AB-BENCHMARK.md](AB-BENCHMARK.md). The new arms are compared with
no scheduler and with "before" by the same rule: first run with first run, second with second, on the same machine.
Every run is reported.

Parts 1 and 2 use three runners each. Each does 11 runs in this order, mirrored around the one-at-a-time run (part 3 has
an order of its own, below):

1. none, lock, new, lock-warm, new-warm, serial, new-warm, lock-warm, new, lock, none
2. new-warm, lock-warm, new, lock, none, serial, none, lock, new, lock-warm, new-warm
3. none, new-warm, lock-warm, new, lock, serial, lock, new, lock-warm, new-warm, none

What to expect, said beforehand: the change is for jobs Studio Lock has measured, so a gain should show in the warm
arms. On the first day only the quicker hand-over is different, so first-day times should be about the same as before.

## Part 1: the published A/B workload again

Unchanged: the workload, the learned history, the arrival times and the rules. **This is a check on the workload the
cause was found in, not independent proof that the change helps.** Its raw data led to the change, and replays of it were
looked at while the change was made.

## Part 2: a 2-core computer

An earlier internal bench with mock jobs found Studio Lock 48% slower on 2 cores. Here GitHub's runner is limited to 2
processor cores and 8 GB for the whole benchmark ([bench/ab/small.sh](../bench/ab/small.sh)). None of the jobs
([two-core.json](../bench/ab/two-core.json)) is in part 1. They are mixed on purpose: two fill both cores all the way, two
partly, one is a bare `make` that uses one core, and one mostly waits.

| Job | Project (license) | Command | Alone, 2 cores |
|---|---|---|---:|
| `fmt-build` | fmtlib/fmt 12.2.1 (MIT) | `cmake --build build` | 200 s |
| `zstd-build` | facebook/zstd 1.5.7 (BSD-3-Clause) | `make` | 126 s |
| `caddy-build` | caddyserver/caddy 2.10.2 (Apache-2.0) | `go build ./...` | 114 s |
| `ripgrep-test` | BurntSushi/ripgrep 16.0.0 (MIT) | `cargo test --workspace` | 70 s |
| `tornado-test` | tornadoweb/tornado 6.5.10 (Apache-2.0) | `.venv/bin/python -m tornado.test` | 26 s |
| `cobra-test` | spf13/cobra 1.10.2 (Apache-2.0) | `go test ./...` | 22 s |

The times are from one run of each alone on a 2-core cloud workspace, before any comparison. Studio Lock keeps 4 GB free
on an 8 GB computer, a memory rule this change doesn't touch, so it can still run few jobs side by side here.

## Part 3: is it safe when memory runs short?

This part is about safety, not speed. The whole runner (4 cores, 16 GB, 3 GB of swap), with jobs whose peaks add up to
far more than it has ([memory.json](../bench/ab/memory.json)):

- `big-1`, `-2`, `-3`: a made job ([bigjob.py](../bench/ab/bigjob.py)) that fills 6.2, 6.5 and 6.9 GB over about a minute
  and then works on it. More than Studio Lock books for a first-time job here, so its first guess is too low.
- `planner-build-1`, `-2`: DuckDB 1.4.2 (MIT), its parser, planner and optimizer, each agent in its own copy. Compile
  steps take up to about 1.1 GB each and one runs per core, so its memory grows with the cores it gets.
- `vscode-check` and `vscode-native`: VS Code 1.109.5 (MIT), the type check of the whole project by two tools, 4.0 and
  4.6 GB.
- `caddy-build`, as in part 2.

Three machines do ten runs each, none of them without Studio Lock or a queue, forward and then reversed:

1. lock, new, lock-warm, new-warm, serial, serial, new-warm, lock-warm, new, lock
2. serial, new-warm, lock-warm, new, lock, lock, new, lock-warm, new-warm, serial
3. new, lock, new-warm, lock-warm, serial, serial, lock-warm, new-warm, lock, new

Three more machines each do one run with no scheduler. That run is expected to be able to take its machine down, so it has
a machine of its own and can't take a safety result with it. It pairs with nothing. Every run is saved away before the
next one starts.

**The rule, fixed before any run it judges and applied by `ab.py report`.** The change is **not safe** if in any run with
it:

- the kernel killed a process for lack of memory;
- the run hit the 45-minute cutoff;
- the memory guard had every running job paused at once, for any length of time, and its paired "before" run doesn't
  show the same, or for more than 60 seconds longer than in that run; or any job was still paused at the cutoff;
- 0.1 GB or more was written to swap beyond its paired "before" run;
- more jobs failed than in its paired "before" run; or
- less than 0.8 GB of memory was free at any reading (twice a second).

It is **not shown to be safe** either, and the report lists it as a finding, if one of the three machines died or didn't
finish, a run with the change has no paired "before" run, or a reading the rule needs is missing.

**What this part can't show.** It shows whether Studio Lock keeps this workload away from a memory shortage. If no run gets
near one, the memory guard is never tried here. And every warm run starts from a history of runs at full width; a history
of narrow, mixed or outdated runs is only simulated ([CORES.md](CORES.md)).

## Priority

The change also lowers jobs from 5 to 10 steps below normal priority on Mac and Linux.
[bench/ab/prio.py](../bench/ab/prio.py) measures, on GitHub's Linux and Windows runners, the share of a core one busy
program at normal priority gets while jobs fill the processor with 1, 2 and 4 threads for each core, and how much work the
jobs do at each priority when nobody is there. Three rounds, the order of the priorities turned around in the second. On
Windows jobs run in the "below normal" class, which this change doesn't touch; it is measured so that it is known.

## Notes

- **December 22, 2026, before any run of part 3 in its new shape: its first try went down and is replaced.** All three
  machines of part 3 went down. Both readable logs stop in a run with no scheduler; the third machine left no log, so what
  it was doing is unknown. Nothing proves why they went down. What is left is kept, labeled incomplete, in
  [numbers/width/memory-died/](../numbers/width/memory-died/README.md); it isn't a pass and isn't used. Changed since:
  the order (no run without a scheduler on the machines that judge safety), and saving every run before the next. The
  jobs and the arrival times are the same.
- **December 22, 2026, in the same commit: the safety rule is stricter.** A machine that died, a missing pair and a missing
  reading are now findings; before, the report was silent about them. And a long pause is no longer excused by a short one
  in the paired run. No rule was loosened. [bench/ab/test_ab.py](../bench/ab/test_ab.py) checks each one.
- **December 22, 2026: which version each part measures.** Parts 1 and 2 were started with commit `0592934`. A second review
  then found a fault in how that version estimated the memory of a job with both narrow and full-width runs
  ([CORES.md](CORES.md)). The version being released, `0ecace3`, has that rule taken out, and part 3 measures it. The
  fault can't show in parts 1 and 2: every run in their learned histories was at full width, where both versions make the
  same estimate (392 of 392, checked by the reviewer). Taking it out is the only change to how jobs are sized. A run
  inside a run also no longer gets a lower priority twice; no job here does that.
- **December 22, 2026: "before" also has an older memory guard.** Commit `9711a86` is from before the guard was fixed. So a
  difference in part 3 can come from the guard and not from the cores change.

- **December 22, 2026: a first version of the change was measured in part 1 and taken back.** An independent review found
  it unsafe for memory ([CORES.md](CORES.md)). Its part 1 runs (three runners, commit `984ef4f`) are kept and labeled as
  the first version, in [numbers/width/first-version/](../numbers/width/first-version/README.md); they say nothing about the version being released. Its parts 2 and 3 were planned, never started and
  are replaced by the ones above. What changed in the plan: warm runs were added to both, and part 3's jobs were replaced,
  because replays showed the first ones could not have brought out the first version's own memory trouble.
- **December 22, 2026: the first priority check on Windows measured the wrong thing and is run again.** The program that
  stands in for the person's was taken to run at normal priority. GitHub's Windows runner
  starts programs in the below normal class, as the second check recorded. It now sets the normal class itself. Both are
  in [numbers/width/priority/](../numbers/width/priority/README.md).
- **December 22, 2026: the learning runs of parts 2 and 3 are done** (each job alone, three times, on the runner its
  part uses; raw in `numbers/width/learning/`). Every job passed, nothing was swapped and the memory guard never acted.
  Part 3's jobs peaked, as Studio Lock measures them (GB of 1,073,741,824 bytes): the made jobs 5.8, 6.1 and 6.5, the
  planner builds 2.6 to 3.1, the type checks 4.1 to 4.4, `caddy-build` 0.6. The planner builds take less than the 4 GB
  their largest steps could add up to, because those steps don't all run together. No job was changed after this.
- **December 22, 2026: a run of part 2 was canceled before any of its benchmark runs began.** A flaw was found in the
  memory guard of the version it would have measured. No time was produced. All three parts wait for the fixed version.
- **December 22, 2026, 15:10 UTC, before any measured run of parts 1, 2 or 3: one safety rule was changed.** It said the
  change is unsafe if the memory guard ever had every running job paused at once. The guard was fixed since: when there
  is no room for any job to go on, it now holds all of them on purpose, in the build with the cores change. So the rule
  now compares with the paired "before" run, and adds that no job may still be paused at the cutoff. The build before
  the change has the older guard. The other safety rules are as they were.
- **December 22, 2026, 15:11 UTC, before any measured run of parts 1, 2 or 3: `ab.py report` gives part 3's safety verdict
  for part 3 only,** as this page always said. It gave it for every part. That was noticed when the first version's part 1
  runs were filed: it called them not safe because one timing-sensitive Vue test, which also fails with no scheduler,
  failed in more of its runs than in the runs they pair with. Failed jobs, kills and swap are still listed for every run
  of every part.
- **December 22, 2026: one look at part 2's jobs before it was measured.** To test the harness, part 2's jobs ran on a
  2-core cloud workspace that other work was disturbing: the first version finished in 774 s and the build before it in
  796 s, one run each; then it was stopped. No job or rule of part 2 was changed because of it, and it isn't in the
  results.
