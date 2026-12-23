# Studio Lock metrics: the schema

Everything Studio Lock measures, in one place: every field, its unit, and how it is measured. Four documents use it,
each with its own version number:

| Document | Where | Version field |
|---|---|---|
| History rows (one line per event) | `history.jsonl` in Studio Lock's home (`~/.studio-lock`) | `"schema": 1` on every row |
| Machine rollup (one line per hour) | `machine-hours.jsonl` in Studio Lock's home | `"schema": 1` on every line |
| Insights (computed on request) | `studio_lock insights --json`, the dashboard's `GET /api/insights` | `"schema": 2` |
| Metrics and export | `studio_lock metrics --json`, `studio_lock export --month YYYY-MM` | `"schema": 1` |

A version goes up only when a field is renamed, removed or changes meaning. New fields may appear in any version;
readers ignore fields they don't know. Everything here is computed and kept on this computer. Nothing is sent
anywhere: a file leaves the computer only when the person copies it.

All of it is watch-only. No booking, wait, pause, turn or priority ever reads the rollup or the insights.

## Repeating the study on your own computer

1. Let Studio Lock's background service run (`studio_lock setup` installs it), or keep the dashboard open. Either
   one takes the machine's look once a minute. Without them, any job running under `run` takes it instead, so the
   rollup covers the hours when jobs ran (`hours_sampled` says how many).
2. Work as usual for a week or two. `machine-hours.jsonl` grows by about 0.6 KB an hour.
3. `studio_lock insights` (plain text) or `studio_lock insights --days 14 --json` (the document below).
4. To share: `studio_lock export --month 2026-12` writes one redacted file (whole days, no hours, no secrets) that
   you can read before you send it to anyone.

To turn the rollup off: `"machine_rollup": false` in the config.

## History rows (`history.jsonl`, schema 1)

Every row has `time` (ISO 8601 with the local offset), `kind`, `host`, `v` (Studio Lock's version), `schema` and
`split`. Rows with an owner also carry `app` (the same as `owner`) and `resource` (`"pc"`), the internal kit's
spellings. The kit edition (rollout/kit) adds `task_type`, `machine`, `app_kind`, `by` and, on claimed and released
rows, `commit`. Readers must also take rows without `schema` (older versions).

The kinds the numbers come from:

### `claimed`: a job got its booking

| Field | Unit | Meaning and how it is measured |
|---|---|---|
| `owner` | text | The project folder (or `--owner`) the job belongs to |
| `job`, `type` | text | The job's name; its kind: build, test, capture, render, ai, install, other |
| `resources` | list | Devices and tools it booked |
| `cpu`, `mem_gb`, `gpu` | cores, GB, bool | What was booked |
| `cost_source`, `cost_basis` | text | Where the booking's size came from (`default`, `given`, `measured`) |
| `hold` | id | The booking's id; the released row carries the same one |
| `expected_minutes` | minutes | How long the job was expected to run |
| `waited_minutes` | minutes | From the job's first ask to this booking (0 when it started at once) |
| `wait_id` | id | One wait (the ticket, or the place in line); ties busy rows to this row |
| `queue_depth` | count | Jobs in line when it was decided |
| `avail_mb`, `commit_free_mb` | MB | Memory free, and room under Windows' commit limit, at that moment |
| `cores_free` | cores | Cores not yet booked, against the budget |
| `gpu_free` | percent | Graphics capacity not in use |
| `cmd_key` | text | The command's fingerprint: folder plus command, numbers and paths reduced, secrets redacted |
| `project`, `via` | text | Project folder; how it was booked (`run`, `ticket`, `claim`, `mcp`) |
| `agent`, `agent_version`, `model`, `effort`, `agent_src` | text | The AI tool that asked, when known, and how that was told |
| `model_from`, `effort_from` | text | Who named the model and the effort: `flag` (`--model`, `--effort`), `env` (`STUDIO_LOCK_MODEL`, `STUDIO_LOCK_EFFORT`, or what the tool sets itself, such as Claude Code's `CLAUDE_EFFORT`) or `settings` (those two fields of the tool's own settings file: Codex's config.toml, Claude Code's settings.json, Antigravity CLI's settings.json). A session may have been switched since, so `settings` is the tool's default, not proof of what ran. Missing when unknown |
| `intake` | object | The AI Intake Form, when the job gave any of it (all optional): `mem_gb`, `gpu_mem_gb`, `minutes` (its claims), `estimate` (`guess` or `measured`), `model_gb` and `model_files` (the total size on disk and count of the model files it named; never a path), `model_missing` (named paths that didn't exist, or weren't local: a network share, a pipe, or a link to one is never looked at), `blocking` (`none`, `step`, `project`), `flex` (cores), `pausable` (`yes` or `no`) |
| `intake_est` | object | The Intake's layered estimate, on every booking: `gb` (the blend), `minutes`, `source` (`measured`, `similar`, `given`, `default`), `layers` (each layer's GB: `exact`, `similar`, `model`, `claim`, `default`), `n` (the runs behind each), `ratio` and `minutes_ratio` (the AI's actual-to-claimed ratio in this project, when 3 or more are known), `peak_share`, `exact_minutes`, `old_gb` and `old_minutes` (what the rules before the Intake gave), `gpu_gb`, `routing` (`on` or `off`: whether the estimate sized this booking) |
| `blocking`, `blocking_held` | text, bool | A job that said `step` or `project` waits on it; for `project`, whether the claim held (its AI asked for no other Studio Lock work in that project while it waited) |
| `flex_width` | cores | It started narrower (`--flex`) to fit now (only while `intake_routing` is on) |

### `busy`: a job was told to wait

The same job fields as `claimed`, plus `why` (Studio Lock's sentence, redacted), `waiting_on_purpose` (bool), the
room numbers above, `ask_mb` and `ask_cores` (what the job asked for), and `ask_gpu`. A busy row is written when the
reason changes. The cause is one word, from the sentence (`busy_cause`): `device_down`, `device_taken`, `lockdown`,
`person`, `graphics`, `processor`, `room`, `memory`, `disk`, `overnight`, `queue`, `other`.

### `released`: a job ended

| Field | Unit | Meaning and how it is measured |
|---|---|---|
| `owner`, `job`, `type`, `resources`, `hold`, `project`, `via`, `wait_id`, agent fields | | As in `claimed` |
| `cpu`, `mem_gb`, `gpu` | cores, GB, bool | What was booked |
| `job_key` | text | The job's name with numbers and hashes reduced |
| `expected_minutes`, `held_minutes`, `off_by_minutes` | minutes | Expected; booked from start to release (wall clock); the difference |
| `outcome` | text | `ok`, `failed` or `stopped` |
| `exit_code` | number | The command's own exit code |
| `cmd_key` | text | As in `claimed` |
| `commit` | text | The job folder's git commit, its first 12 hex characters, read from the `.git` files (no program started). Missing outside a repository. The kit edition writes 7 characters |
| `width` | cores | The core count the job was sized to (`-j`, worker counts), when Studio Lock set one |
| `crowded` | bool | Something else ran beside it |
| `wall_seconds` | seconds | The job's run time, measured by its runner |
| `cpu_seconds` | core-seconds | Processor time of the whole job tree: Windows from the job object's accounting, Linux and macOS from the children's resource usage |
| `avg_cores` | cores | `cpu_seconds / wall_seconds` |
| `peak_cores` | cores | Highest processor rate seen in a 15-second sample |
| `neighbor_cores` | cores | Average processor use by everything else while it ran |
| `peak_mem_gb` | GB | Peak memory of the job (Windows: the job object's peak; POSIX: the largest process or the tree's sampled peak) plus shared daemons' growth |
| `tree_peak_gb` | GB | POSIX: the whole tree's sampled peak |
| `daemon_mem_gb` | GB | Growth of shared build daemons (Gradle, Kotlin, and the like) during the job |
| `gpu_mem_gb`, `peak_gpu_mb`, `gpu_spill_gb` | GB, MB, GB | Graphics memory the job used on the card; the same in MB; graphics memory spilled into the computer's memory |
| `gpu_avg`, `gpu_max` | percent | Graphics busy while it ran, when sampled |
| `gpu_by` | text | Who made it a graphics job: `asked` (the agent), `type` (its kind of job), `tool` (a named tool that uses the card) or `learned` (its own measured graphics memory, in 2 runs or more; never the whole card's load) |
| `gpu_multi`, `gpu_neighbor` | flags | It used more than one card; another graphics job ran beside it |
| `diag_commit_gb`, `diag_working_set_gb`, `diag_daemon_growth_gb`, `diag_gpu_dedicated_gb`, `diag_gpu_shared_gb` | GB | Windows graphics jobs: the job object's peak commit, its working set, daemons' growth, graphics memory on the card and in shared memory, side by side |
| `disk_gb`, `disk_shared` | GB, flag | How much the job's drive filled while it ran; another job wrote there too |
| `zone_c_peak`, `gpu_temp_c_peak`, `fan_rpm_peak`, `throttle_pct_max`, `freq_pct_min_throttled`, `heat_src` | degrees C, rpm, percent | Heat and fan while it ran, where the computer gives them (watch-only) |
| `timing`, `timing_why` | text | `clean` or `disturbed` (neighbors took a quarter of the processor, a pause, a memory emergency) |
| `left_running` | list | Processes it left behind (reported, never stopped) |
| `why` | text | The failure explainer's code, for a failed run |
| `cache_redirect` | list | Tools whose caches Studio Lock pointed inside the project |
| `learn`, `disturbed`, `mem_floor_gb` | | A run not learned from (a pause, a memory emergency, out of memory), and the memory it is known to need |
| `measured_disturbed`, `measured_across_sleep`, `slept_minutes`, `awake_minutes` | | Measurements moved aside because the run was disturbed or the computer slept; readers use them only on purpose |
| `intake`, `intake_est`, `flex_width` | | As in `claimed`, beside what really happened |
| `tool` | text | The build or test tool the command ran, when one of: gradle, pytest, pnpm, jest, vitest, playwright, xcodebuild, tsc, cargo (the similar-jobs group) |
| `peak_share` | 0 to 1 | When in the run the job's memory peaked, as a share of the run: POSIX from the job's own 5-second samples of its tree, elsewhere from the booking's highest once-a-minute reading |
| `size_form` | object | The size the agent said it chose, when it gave any (Dec 18, 2026; `run`, tickets and the MCP tool, not `claim`): `scope` (`file`, `module`, `package`, `suite`), `tests` (tests or targets asked for), `timeout_minutes` (its own time limit; Studio Lock never stops a job for it). Kept on the ticket file and this row only, never on the line or a booking, so nothing that orders or admits jobs sees it |
| `ended_by` | text | How the run ended, from its exit code and length alone (never its output): `exit`, `signal` (POSIX), `system_status` (a Windows NTSTATUS code such as a crash or Ctrl+C), `timeout` (exit 124, or a failure at 95% or more of its own `--timeout`), `stopped`. A kill from outside the job's own process tree can't yet be told apart from one inside it (a later item) |
| `end_signal`, `end_status` | number, text | The signal number (POSIX), or the NTSTATUS code in hex (Windows) |
| `mem_free_min_gb` | GB | The lowest free memory while it ran, from the memory reading its sampler already takes every 5 seconds |
| `pressure_level_max` | 0, 1, 2 | The worst memory pressure while it ran: normal, warning, critical (Linux PSI, the macOS level, Windows the commit limit's fullness) |
| `commit_pct_max` | percent | Windows: the fullest the commit limit got while it ran |
| `paging_per_s` | pages a second | Paging over the whole run, from one reading at its start and one at its end (no sampler): Linux `/proc/vmstat` pswpin plus pswpout, macOS `vm_stat` Pageins plus Swapins, Windows `\Memory\Pages Input/sec` averaged between the two readings. A reading that takes more than 20 ms is never taken again by that process |
| `start_busy_pct`, `start_free_gb` | percent, GB | The machine at the job's start: the processor and memory reading admission last kept (`readings.json`), when it is 2 minutes old or less; nothing new is read |

### Other kinds

`ticket_lost` (a ticket whose runner is gone: `why`; `runner_seen`, whether it ever answered; `after_seconds` since the
ticket was made; `runner_exit`, its exit code when `start` saw it end; on Windows `runner_out`, whether Windows let it start
outside the shell's job object, and the limit flags of the job objects the shell and the runner were in, `shell_job` and
`runner_job`: 8192 among them means "ends everything in it when it closes", -1 unreadable),
`machine` (the computer's size, once a day: `cores`, `total_memory_mb`, `gpu_model`, `gpu_vram_mb`, `os`, `host_id`,
a hash), `memory` (the guard's level changed: `level`, `why`), `guard_pause`, `guard_resume`, `guard_relief`
(the memory guard acted), `priority_pause`, `intake_would` (the Intake's routing is off and would have
decided differently: `what` is `start`, `wait`, `hold`, `flex` or `pause_other`, with `wait_id`, `why`, `blocking`;
at most once per wait and kind in 10 minutes), `intake_did` (the same while it is on: a whole-project hold it made),
`setting` (`name` `intake_routing`, `value`), and notes such as `service`, `dashboard` and `*_skipped`. Rows about the
person (`mode`, presence) are never counted by any metric.

## Machine rollup (`machine-hours.jsonl`, schema 1)

**How it is taken.** About once a minute, the background service (or the dashboard page, or a job running under `run`, when no service runs) starts
one look in a thread of its own (`machine_tick`). Only one look runs at a time on the computer (`machine.lock`, taken
without waiting; a process that finds it held skips that minute). Each look reads, cheapest first: the processor's
counters, memory, the drive, the board, the history rows added since the last look, the process list, and graphics.
Once a look has taken 3 seconds, its remaining readings are skipped (counted in `skipped`); the graphics reading is
waited for at most 2.5 seconds, and one that takes longer is never tried again by that process. No booking, release,
turn or guard look ever waits for a look. Its own cost is measured and kept (`sample_cpu_ms`).

**Where.** The current hour's looks are in `machine-now.json` (under 10 KB). When a look falls in a new hour, the old
hour becomes one line of `machine-hours.jsonl` (about 0.6 KB, so about 0.45 MB a month). Past 1.5 MB (about three
months) that file moves to `machine-hours.jsonl.1` and the previous `.1` is dropped, so the two files never pass
about 3 MB: three to six months of hours.

**What is never kept.** No presence, no mode, no owner, job or command, no per-minute timeline. No process name other
than the five AI runtime labels below.

Each line:

| Field | Unit | How it is measured |
|---|---|---|
| `schema` | | 1 |
| `hour` | ISO 8601 | The local hour's start, with its offset (`2026-12-18T14:00-05:00`) |
| `samples` | count | Looks in the hour |
| `partial` | bool | Only in reports: the hour still going on |
| `cores` | count | Logical processors (`os.cpu_count()`) |
| `mem_total_gb` | GB | Memory installed |

Gauges, each `[lowest, mean, 95th percentile, highest]` over the hour's looks (left out when the computer doesn't give
it, never 0 for unknown):

| Field | Unit | How it is measured |
|---|---|---|
| `cpu_busy_pct` | percent | The whole processor's busy share over the minute since the last look, from the system's own counters (Windows `GetSystemTimes`, Linux `/proc/stat`): exact, not a one-second spot |
| `mem_avail_gb` | GB | Memory the system reports available |
| `commit_used_gb`, `commit_limit_gb` | GB | Windows: commit charge in use and the commit limit (`GlobalMemoryStatusEx`) |
| `swap_used_gb` | GB | Linux and macOS: swap in use (`/proc/meminfo`, `vm.swapusage`) |
| `pressure` | counts | Looks at each memory pressure level (`normal`, `warning`, `critical`): Linux PSI, macOS's level, Windows how full the commit limit is |
| `gpu_busy_pct` | percent | Windows: the 3D engines' utilization counters (what Task Manager shows; no admin, nothing started). Linux: an AMD card's `gpu_busy_percent` while it is awake, or `nvidia-smi` while a booked graphics job runs. Never wakes a sleeping graphics chip. macOS: none |
| `disk_free_gb` | GB | Free space on the drive of Studio Lock's home |
| `outside_cores` | cores | Processor use outside Studio Lock's jobs over the minute (see below) |
| `jobs_running`, `jobs_waiting` | count | Bookings running on this computer; jobs in line |

Sums over the hour (only over intervals between 1 and 180 seconds long; a longer gap is never filled in):

| Field | Unit | How it is measured |
|---|---|---|
| `seconds` | seconds | Time covered by the sums |
| `busy_core_s` | core-seconds | Busy share times cores times the interval |
| `inside_core_s` | core-seconds | Processor time of Studio Lock's measured jobs (`run` and tickets): each job tree's own counter since the last look (Windows: the job object's total, ended processes included; POSIX: the tree's processes and their finished children), plus what released rows since the last look add for a job that ended between looks. Never more than `busy_core_s` |
| `outside_core_s` | core-seconds | `busy_core_s - inside_core_s`, never below 0: the person's programs, the system, AI runtimes, and jobs not run through Studio Lock |
| `outside_heavy_core_s` | core-seconds | The part of `outside_core_s` from minutes when outside use was at least 1 core |
| `runtime_core_s` | core-seconds by label | Processor time of known AI runtimes outside Studio Lock's jobs, by label only: `ollama`, `lm-studio`, `llama-server`, `mlx_lm`, `vllm` (each with its child processes) |
| `claim_s` | job-seconds | Bookings running that Studio Lock can't measure (`claim`, jobs started some other way); their processor time is in `outside_core_s` |
| `skipped` | counts | Readings skipped for time (`processes`, `runtimes`, `gpu`, `disk`) |
| `sample_cpu_ms` | milliseconds | Processor time each look took (gauge) |

Known limits: a job whose booking began before its process started is counted slightly short in its first minute;
on Windows a runtime's child process that ends between two looks loses its last minute; the processor time of claims
counts as outside.

## Insights (`insights --json`, `GET /api/insights?days=N`, schema 2)

Computed from the history and the rollup of the last N days (default 14, 1 to 366). `/api/insights` needs the page's
key like every other route (on a paired phone's browser, that phone's own key) and refuses other websites.

| Field | Meaning |
|---|---|
| `kind`, `studio_lock`, `days`, `from`, `to` | The document and its window (local dates) |
| `jobs_per_day[]` | Per day: `finished`, `ok`, `failed`, `stopped`, `job_hours` (booked time), `core_hours` (`cpu_seconds`) |
| `jobs_finished` | Their total |
| `capacity.hours_in_window`, `capacity.hours_sampled` | Hours in the window; hours the rollup covers |
| `capacity.processor` | `cores`, `busy_core_hours`, `idle_core_hours`, `busy_pct`, and `booked_cores_used_share` (cores used over cores booked, from the history) |
| `capacity.memory` | `total_gb`, `avail_gb_mean`, `avail_gb_lowest`, `used_pct_mean`, `idle_gb_hours` (free GB times hours), `booked_memory_used_share` (peak over booked) |
| `waits` | `waited_jobs`, `minutes`, `longest_minutes`; `by_cause` (each cause's `waits` and `minutes`: a wait's time is split by the reason that held at each moment, from its busy rows); `turn_waits_with_room` (jobs held only for their turn while memory, cores and graphics all had room) |
| `outside_load` | `busy_core_hours`, `inside_core_hours`, `outside_core_hours`, `outside_heavy_core_hours`; `outside_share` = outside / (inside + outside); `bypass_rate` = heavy outside / (heavy outside + inside), heavy processor time outside Studio Lock's measured jobs; it includes claims and the agents' own tools (editors, language servers), so it is an upper bound on work that skipped Studio Lock; `ai_runtime_core_hours` by label; `unmeasured_booked_job_hours` (claims) |
| `machine_days[]` | Per day: `hours_sampled`, `busy_pct`, `mem_avail_gb_mean`, `inside_core_hours`, `outside_core_hours`, `outside_share`, `bypass_rate`, `ai_runtime_core_hours` |
| `repeat_work` | The same `cmd_key` on the same commit (first 7 characters) run more than once: `groups`, `repeat_runs`, `repeat_minutes` (every run after the first), `groups_passed_twice_or_more`, `runs_without_commit`, `top[]` (`cmd_key`, `commit`, `runs`, `passed`, `minutes`, `repeat_minutes`). Information only: the agents own their work |
| `run_size` | Which run sizes passed most often on this machine (schema 2, Dec 18, 2026). Information only: what this machine measured, never a rule, and nothing that decides admission, order or width reads it. From released rows only (a run the person stopped by breaking the glass is left out); a run's length is its measured `wall_seconds`, else `held_minutes`, and its memory its measured peak. `insights` reads the history back to twice `recent_days` (at least) for it. Top level: `runs`, `runs_without_memory`, `recent_days` (14), `mem_floor_gb` (the person's `keep_memory_gb`, when set), `by_length`, `by_memory`, `by_scope` and `by_tests` (every project together; the last two only when agents gave `--scope` or `--tests`), `groups[]` (the 40 largest; `groups_total` counts all) with `project`, `tool`, `runs`, the same `by_*` and `sweet_spot.length` / `sweet_spot.memory`; `loops`, `trends[]`, `context[]`. `tool` is the command fingerprint's tool family, read from its words only, from the same test and build tool lists the route hook uses (docs/HOOKS.md): `gradle`, `pytest`, `jest`, `vitest`, `playwright`, `xcodebuild`, `tsc`, `cargo`, `go`, `dotnet`, `maven`, `make`, `mocha`, `unittest`, `ctest`, `phpunit`, `rspec`, `nextest`, `msbuild`, `ninja`, `cmake`, `webpack`, `rollup`, `npm scripts` (and `pnpm`, `yarn`, `bun scripts`: what a script runs is never read), or `other`. Bands: length `under_1_min`, `1_to_5_min`, `5_to_20_min`, `20_to_40_min`, `40_min_plus`; memory `under_1_gb`, `1_to_4_gb`, `4_to_8_gb`, `8_gb_plus`; scope `file`, `module`, `package`, `suite`; tests `1_test`, `2_to_10_tests`, `11_to_100_tests`, `101_to_1000_tests`, `1001_tests_plus`. Only bands with runs appear. Per band: `runs`, `passed`, `pass_rate`; `failed_then_passed_rate` (failed runs with a later `ok` of the same `cmd_key` on the same commit, over runs: the flaky or timeout signal), `stayed_failed_rate` (failed runs with no later `ok` on the same commit, over runs), `failed_no_commit` (failed runs with no commit or fingerprint); `timeouts` (`ended_by` timeout or stopped, exit 124, `stopped`, or a failure at 95% or more of its `--timeout`), `signals` (ended by a signal or a Windows system status); `machine_hours` (the band's run time), `passing_runs_per_machine_hour` (shown, never ranked by: it favors the shortest runs), `passing_time_share` (run time in runs that passed, over all), `runs_with_tests` and `tests_passed_per_machine_hour` (the `--tests` counts of passing runs over the machine hours of runs that gave one), `loop_runs` (runs on a commit with the loop sign, below); `first_runs`, `first_pass_rate` and `rerun_pass_rate` (the first run of a fingerprint on a commit, against later ones), `median_gap_minutes` (from the end of the previous run of the same fingerprint in the project to this run's start); `by_start.quiet` and `by_start.busy` (`runs`, `pass_rate`, `timeouts`, `failure_sign_share`; busy: the processor 50% busy or more at its start, or free memory under twice `mem_floor_gb`, from `start_busy_pct` and `start_free_gb`, else the rollup's hour of its start); `failures`, `failures_with_sign`, `failure_sign_share` and `failure_signs`, counting failed runs during which Studio Lock saw something the agent can't: `memory_pressure` (a memory emergency, `pressure_level_max` warning or worse, `mem_free_min_gb` under `mem_floor_gb`, or a warning or critical reading in an hour the run overlapped), `commit_limit` (`commit_pct_max` at 85% or more, or such an hour), `paging` (`paging_per_s` 200 or more), `guard_pause` (the guard paused it), `narrower` (it ran at a width below the median of the same project and fingerprint, from 3 or more runs with a width), `outside_load` (an hour it overlapped had heavy load outside Studio Lock's jobs averaging a core or more) and `disturbed` (its timing was disturbed). Hour signs come from the machine rollup, so a short run inside a busy hour can carry one it never met. `sweet_spot.*`: over the last `recent_days` only. Runs that were part of a loop are left out first (`loop_runs_left_out`, and the text says so), so a tiny looping band can't win; then, only when at least two bands still have 20 or more runs, the band among them that wasted the least machine time: ranked by `tests_passed_per_machine_hour` when agents gave `--tests` for at least half the runs of every band compared, else by `passing_time_share` (the share of the band's machine time that ended in a pass), the pass rate breaking ties (`ranked_by` names which). Fields: `band`, `ranked_by`, `runs`, `pass_rate`, `passing_time_share`, `tests_passed_per_machine_hour`, `passing_runs_per_machine_hour` (shown only), `loop_runs_left_out`, `before` (the older runs' sweet spot, when they have one and it is another band) and `text` (the reason in numbers, beside the next band); else `band` is null and `text` says not enough runs yet. `loops` per project: `commits`, `runs_per_commit_median`, `runs_per_commit_max`, `gap_minutes_median` (between runs on one commit), `loop_commits` (commits run 5 or more times with a median gap of 5 minutes or less: the stuck-in-a-loop sign; every run on such a commit counts as part of a loop). `trends[]` (15 at most, biggest change first): per `project` and `cmd_key` with 6 or more passing runs in the recent window, `runs`, `first_half_median_minutes`, `second_half_median_minutes` (its earlier and later half of passing runs) and `change_pct` (is the suite growing?); the export writes the home folder in `cmd_key` as `~`. `context[]`: per memory and length band with 5 or more runs started on a quiet and on a busy machine, `dim`, `band`, `quiet_runs`, `busy_runs`, `quiet_fail_rate`, `busy_fail_rate` and `text`. `studio_lock insights --run-size [--project P]` prints only this section (`--json` for its JSON) |
| `recommendations[]` | Findings about the person's own projects and agents for the Recommendations tab (Dec 19, 2026), biggest first: `rank`, `kind`, `title`, `project`, `who` (the tool or the AI, when one), `size` (the measured size in words), `score` (the ranking unit: machine minutes; one GB-hour of memory counts as 15 minutes and one program left running as 10, for ranking only), `saw` (one or two plain sentences), `facts` (the measured context), `beside` (other projects running at the same time, when known), `window` (from and to), `guess` (the possible cause, for the AI to confirm or rule out) and `prompt` (the ready-to-paste root cause prompt for that project's AI: the measured context, then "check whether this is real, say what you found and how sure you are, then suggest a fix and the smallest safe change to try first", and never to change Studio Lock). Kinds, each only past its minimum: `long_runs_fail` (per project and tool, 5 or more runs under 20 minutes and 5 or more of 20 minutes or more, the long ones passing at least 25 points less often), `same_commit_loop` (one finding per project: commands run 5 or more times on one commit), `booked_far_above_use` (5 or more runs per project booking at least 3 times their peak and 2 GB more) and `peaks_above_booking` (5 or more runs peaking over 110% of their booking and 0.5 GB more), `left_running` (2 or more programs left running after a project's jobs, from the `leftover` rows), `fails_when_busy` (5 or more runs started busy and 5 started quiet, the busy ones passing at least 20 points less often; or 3 or more failures, half with a sign Studio Lock saw: memory pressure, the commit limit, paging, a guard pause, a narrower width, outside load), `heavy_bursts` (2 or more times 3 heavy jobs of a project, 4 GB or more each, starting within 5 minutes, followed by 10 or more minutes of memory or room waits within half an hour) and `estimates_off` (5 or more of an AI's time guesses for a project, the real time typically under half or over twice the guess). The prompt holds only what the history already records: project and tool names, redacted job names and command keys, counts, durations, memory booked and peaked, waits and causes, times, machine size; never a prompt, chat, key, token, account or a full command line |
| `internal_recommendations[]` | For Studio Lock's maintainers, not on the page: Studio Lock changes that could raise output, biggest first: `rank`, `id`, `minutes` (the job-waiting minutes it touches, the ranking unit), `measure` (its size from the data), `change` (what Studio Lock itself could do). Ids: `memory_waits_with_idle_processor`, `turn_waits_with_room`, `idle_hours_with_waiting_jobs` (hours under 50% busy while jobs waited), `booked_far_above_use` (runs booked at least twice the memory, or cores, they used), and from run size (in the machine minutes of the failed runs they touch): `run_size_failures_under_memory_pressure` (by memory band; memory pressure, the commit limit or paging), `run_size_failures_after_guard_pause` and `run_size_failures_when_narrower` (by length band), each only where at least 3 failures in a band, and at least half of its failures, had that sign. Anything about the size of a test itself stays in `run_size`. Only those with a size above 0 appear; they can overlap |
| `notes[]` | What a reader needs to read the numbers fairly |
| `intake.estimate_accuracy.by_layer` | Per estimate layer (`exact`, `similar`, `model`, `claim`, `default`, plus `blend`, the estimate itself, and `old`, what the rules before the Intake gave): `runs`, `median_error_pct` (absolute error over the measured peak) and `under_share` (runs whose estimate was below the peak) |
| `intake.estimate_accuracy.by_agent` | Per AI: `mem_claims`, `mem_actual_to_claimed` (median measured peak over its `--mem`), `mem_claimed_under_share` (claims below the peak), `minutes_claims`, `minutes_actual_to_claimed` |
| `intake.old_vs_new` | Runs with both estimates: `runs`, `old_unused_gb_hours` and `new_unused_gb_hours` (estimate above the peak, times hours run), `old_under_runs` and `new_under_runs` (estimate below the peak): the study's measure of the gain before `intake_routing` is on |
| `intake.booked_unused_gb_hours` | Memory booked but not used at peak, in GB-hours (booking minus peak, times hours run): `total`, `by_agent`. With measured admission an unused booking holds others back only while a job is fresh, so this is a measure of estimate quality more than of lost room |
| `intake.blocked_minutes.by_project` | Per project: minutes its jobs waited while their AI said `step` or `project` waits on them, and `jobs` |
| `intake.blocking_claims.by_agent` | Per AI: `held` and `broken` "project is blocked" claims (the trust the Intake's routing uses) |
| `intake.peak_share_median` | When in the run jobs peaked, as a share of the run (median) |
| `intake.would`, `intake.did` | Distinct waits per `what` (`start`, `wait`, `hold`, `flex`, `pause_other`) where the Intake's routing would have decided differently while off, and where it acted while on |

## Metrics and export (schema 1)

`studio_lock metrics --json`: per owner (or project, agent, model, effort) and combined: `jobs`, `claimed`,
`waited_jobs`, `minutes_waited`, `minutes_run`, `waiting_per_running_minute`, `failed_runs`, `stopped_runs`,
`busy_by_cause`, `failed_by_cause`, `booked_core_minutes`, `used_core_minutes`, `cores_used_of_booked`,
`booked_gb_minutes`, `peak_gb_minutes`, `memory_used_of_booked`, `share_sized_by_learned_cost`,
`longest_wait_minutes`, `guard_actions`, `failure_rate`, `mean_estimate_error_minutes`, `ran_over_estimate`,
`missed_opportunities`.

`studio_lock export --month YYYY-MM` writes those numbers, one line per finished job (owner, job name, kind,
measurements; no times), and, from this version on, `machine_days` (the month's daily rollup totals, as in insights)
and `insights` (the month's insights document, with the home folder in command fingerprints written as `~` and the
account name as `<user>`). It is written only when the person runs it, to a file they choose.
