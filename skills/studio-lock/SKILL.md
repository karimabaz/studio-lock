---
name: studio-lock
description: Run heavy commands (builds, test suites, renders, local AI models, installs to a phone or emulator) through Studio Lock on a computer that several AI agents share, so jobs take turns and the computer stays usable. Use before any command that can take more than a few seconds or a lot of memory, and whenever a command answers busy (exit 75).
license: Apache-2.0
metadata:
  publisher: B7 Collective LLC
  managed-by: studio-lock:setup
---

# Studio Lock

Several AI agents and a person share this computer through Studio Lock. Run every heavy command
(builds, test suites, renders, local AI models, installs to a phone or emulator) through it, so jobs take turns and
the computer stays usable. Below, `studio_lock` stands for `python3 /path/to/studio_lock.py`.

- `studio_lock run -- <command>` runs the command when there is room, with its own output and exit code. Exit 75
  means busy: read the reason it prints, do other work, then run the same command again later.
- `studio_lock start -- <command>` returns at once with a ticket, and the job runs by itself when its turn comes.
  Then `studio_lock ticket status <ticket> --wait 40` (exit 75: not finished yet, ask again). Never start the same
  command twice while its ticket waits or runs.
- `studio_lock status` shows what runs and waits, and why. `studio_lock agent-help` is the full guide.
- `studio_lock setup` (once per computer) tells the AI agent tools here about Studio Lock. It prints every change it
  makes and how to undo it (`studio_lock setup --undo`). Afterward, check from a new session: `studio_lock
  --version`, `studio_lock status`, then one short job (`studio_lock run -- python3 -c "print('ok')"`).
- Run jobs from your own shell, inside your sandbox. Exit 77 (`no_access`, "NO ACCESS") is not busy: Studio Lock
  can't write its folder from here, most often because your sandbox refuses it. Don't retry; tell your person what it
  printed (the folder, and the fix for your agent tool, such as `studio_lock setup` and a new session). Never run
  the job some other way to get around it.
- The AI Intake Form: tell Studio Lock what you know when you ask for a turn. Every field is optional, a job is
  never refused for leaving one out, and the reply names what was missing: `--mem GB` and `--gpu-mem GB` (memory the
  job will use), `--minutes N`, `--estimate guess|measured` (are those numbers guesses or measured?), `--model-file
  PATH` (a local AI model the job loads, repeatable; only its size on disk is read), `--blocking none|step|project`
  (what waits on this job: nothing, your next step, or all your work in this project; it is checked, so say project
  only when you will start nothing else there meanwhile), `--flex WIDTH` (it may run that many cores wide to start
  sooner), `--pausable yes|no`, `--ready-by HH:MM`, and `--agent`, `--model`, `--effort`. For run size, also
  `--scope file|module|package|suite`, `--tests N` (tests or targets asked for) and `--timeout MIN` (your own time
  limit): information only, never used to order jobs, and Studio Lock never stops a job at its --timeout.
- `studio_lock insights --run-size [--project P]` shows which run sizes (minutes, peak memory, scope, tests) passed
  most often on this machine, per project and tool: information for sizing your own test and build runs, never a
  rule.

Always read the busy reason: it says what to do next. You may mark your own job `--priority low` or `--overnight`.
Never set a priority above normal, never edit Studio Lock's files or settings, and never try to loosen a limit, stop
another agent's job or get around a busy answer: those belong to the person at this computer.
