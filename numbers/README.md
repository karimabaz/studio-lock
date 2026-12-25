# Studio Lock numbers

Real numbers from one studio PC where several AI coding agents share the machine through Studio Lock. The file is
updated every Friday with the past week.

- `latest.json`: the newest week. Point tools here.
- `YYYY-MM-DD.json`: each week, named for its last day, kept so results can be compared over time.
- `machine.json`: the machine the numbers come from.

## What is in it (schema 1)

Daily totals only. No times of day, no project or repository names (each project gets a random stand-in name
that stays the same week to week), no commands, code versions, folder paths or job names.

`daily[]`, one entry per day:

| Field | Meaning |
|---|---|
| `jobs_finished` | Jobs that ran through Studio Lock and ended that day |
| `exit_ok`, `exit_nonzero`, `stopped` | How they ended. `exit_nonzero` is the job's own error code, for example a test run that found a failing test |
| `core_hours` | Processor time the jobs used, in core-hours |
| `job_hours` | How long the jobs ran, end to end, added up |
| `graphics_jobs`, `phone_jobs` | Jobs that used the graphics card, or the shared test phone |
| `by_task_type` | Jobs by kind: test, build, capture, render, ai, install, other |
| `by_app_kind` | Jobs by kind of app: professional, game, web |
| `by_ai_tool` | Jobs by the AI tool that ran them, when the tool reported itself |
| `by_studio_lock_version` | Jobs run under Studio Lock 3 or 4 |
| `waits`, `wait_minutes` | Jobs that waited before starting, and the minutes they waited |
| `waits_by_cause`, `wait_minutes_by_cause` | The same, by Studio Lock's reason: memory, graphics, device, processor, turn_order, person_at_computer, lockdown, other |
| `memory_guard_events` | Times the memory guard changed level that day |

A field that wasn't recorded on a day is `null`, never 0 (see `notes[]`).

`projects[]`, one entry per project for the whole period: `jobs_finished`, `core_hours`, `job_hours`,
`wait_minutes`, `peak_memory_gb` (the largest memory one job of that project used).

`notes[]` explains anything a reader needs to read the numbers fairly.

## How it is made

`tools/public_numbers.py` builds the file from Studio Lock's history file. Only fields on its allow-list leave the
machine, so anything new Studio Lock records stays private unless it is added on purpose. The map from real names
to stand-in names is kept on the studio PC and is never committed.
