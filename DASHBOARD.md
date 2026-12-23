# The dashboard, and putting Studio Lock on yours

## Open it

Click the **Studio Lock** icon on your desktop, in your Start menu (Windows), Applications in your home folder (Mac) or
applications menu (Linux), or double-click `studio_lock.py`. Setup puts them there, whether you ran it by
double-clicking `studio_lock.py` the first time or your AI agent ran `setup`. If they aren't there, add them under
"Setup on this computer" (below). No terminal, nothing to keep open.

Or type:

```
python studio_lock.py dashboard --open
```

Either way Studio Lock starts a fresh page of its own in the background (no window) and opens it in your browser; the
command returns at once. Use `--port` for another port.

**Nothing to keep open, and always on.** The page's port opens when someone asks for the dashboard (you, or an agent
with `studio_lock dashboard`), only on this computer (127.0.0.1), and by default it stays available while Studio Lock
runs: a tab you leave open keeps working. After the computer sleeps it carries on; when its page process starts again
on a new version of Studio Lock it keeps its address and key, and the tab reloads itself if the page's own code
changed, then asks again with one click before it reorders. After a restart of the computer, the background service
reopens the background page that was open (same address and key) when it starts at login. A computer where nobody
ever opened the dashboard still opens no port. To have it close when unused, open **Customize** and pick "Close the
dashboard when I'm not using it": after 30 minutes, 2 hours or 8 hours with no visit (it opens again when you click
Studio Lock). Changing it needs the same one-click Yes as reordering. While the page can't be reached it says
"Reconnecting..." and picks up on its own. What the page writes goes to `dashboard.log` in Studio Lock's home.

`studio_lock dashboard` without `--open` (what agents and your own dashboards use) prints the address of a background
page: one already open (only after checking that Studio Lock's own page process serves it), one the background service
opens, or a new one. Such a page never lets anyone reorder the line.

**The background service starts by itself.** The first time an agent books a job on a computer where the service
isn't running, Studio Lock starts it in the background, for this login only: no login item, no scheduled task, no
admin. Setup (and the first-run double-click) makes it start at every login; `studio_lock service install` does only
that. It follows your
own `config.json` in Studio Lock's home: `"service_autostart": false` turns it off, and nothing starts when an agent
points Studio Lock at another home, config, board or history. The service decides nothing new: it runs the same turns,
memory guard and leftover checks every Studio Lock command already runs, on a steady clock.

Every background process Studio Lock starts runs isolated: the Python installation itself (not an agent's virtual
environment), with `-I -S` (no PYTHON* settings, no site packages, standard library only), an environment Studio
Lock builds itself (the system's own folders, your home, Studio Lock's home, nothing of the agent's), and this file's
own path, only when the file is yours alone (owned by you, in a folder nobody else may change). Studio Lock reuses or
stops a page only after checking that process's exact arguments (this file, this Python, a dashboard page) and that
the page answers with its key; it never stops the service.

`--foreground` keeps the old way of serving the page: from that terminal until Ctrl+C. It never lets a page reorder
the line (its key reaches every program that can read it); "Pair a phone" asks you with the box, or at that terminal
where no box can open.

What you see, in four tabs (Karim's design, Dec 17; pick which show, their order, compact or roomy, and light, dark or
the system's colors under **Customize**; kept on this computer only, in `dashboard-settings.json` in Studio Lock's
home. Changing them needs the same proof as reordering, below, and Overview with Running and the line always shows.
Choices saved before the four tabs get their new names by themselves):

- **Overview:** everything going on. The bench (two bars, cores and memory: each color is the share one project's
  running jobs booked, the thin yellow line is what's actually in use, and the light striped end of the memory bar is
  the floor no job may take, so the computer never runs out). Studio Lock keeps nothing aside for you: it runs every
  agent job at lower priority, so your own apps come first, and the page says so. Free disk space, the graphics card
  and the heat reading sit above the bars. Then what runs, the line in the order it starts (with why each job waits,
  in plain words, and for how long, reorderable right there under the rules below), devices and tools, the AI agent
  sessions (working, needs you, done or ended; from `setup`'s agent state hooks), the last 7 days, and your phone.
  Each running job that Studio Lock started has **Stop this job**: a Studio Lock box on your screen names the job and
  its project, and only Yes there stops it and frees its booking. Studio Lock never stops a job on its own.
- **Insights:** details from what Studio Lock measured, over 24 hours, 3 days or 7 days. The cards flow into as many
  columns as fit the window (one on a phone, up to three on a wide screen, one fewer where a tall card would leave a
  hole beside it), long cards span the width, and tables
  scroll inside their card instead of widening the page. From `/api/insights`, once a
  day of measurements exists (until then the tab says so): jobs per day, busy vs idle (processor and memory, and how
  much of what jobs booked they used), waits by cause, outside load ("heavy load outside Studio Lock's measured jobs",
  which includes claims and the agents' own tools, so it is an upper bound), day by day, repeat work (information only:
  the agents own their work) and the AI Intake Form (each AI's estimate accuracy, memory booked but unused, minutes
  each project was blocked, and what the Intake's routing would have done while it is off). Heat and output (watch
  only: which kinds of job run the chip hottest, how many runs slowed for heat or power and how far, failures when hot
  against otherwise; every reading this PC doesn't give is shown as not reported, never as zero), booked against
  actually used per project, **Left running** and **Space you could get back**. Left running lists programs agents
  left behind, with their memory, and Stop it for each (never a booked or running job's process). Space you could get
  back lists build folders, caches and unused models, with Move to Recycle Bin (Trash on macOS and Linux) for each:
  nothing is deleted for good, you can restore it from there, and an item the trash can't take is left as it is. On
  Windows that is checked before Windows is asked (a drive with no Recycle Bin, a network drive, a Bin that is off, an
  item too big for the Bin or for the room left in it, paths too long for it), Windows is stopped if it would delete
  for good anyway, and the page says "Moved" only once the item was seen in the Bin.
  Items with their tool's own removal command (caches, git worktrees, models) show that command to copy instead, and
  the folder looked in or a model's manifest is never moved. Each Stop it and each move asks its own Studio Lock box
  on your screen, naming the program or the item.
- **Recommendations:** what Studio Lock measured about your own projects and agents that may have a cause inside
  a project, biggest first by the machine time or memory it touches: long runs that fail far more often than shorter
  ones, the same command run again and again on one commit, jobs booking far more memory than they use (or more than
  they book), programs left running after jobs, tests that fail more when the computer is busy or memory is tight,
  many heavy jobs started at once while others wait, and an AI's time guesses far from what was measured. Each card
  says what we saw, the measured size (the project, the tool or AI, the time window, the runs) and a suggested prompt
  for that project's AI, with a Copy button: it gives the measured context and asks the AI to check first whether
  the cause is real, say how sure it is, then suggest a fix and the smallest safe change to try. These come from what
  Studio Lock measured on this computer; the cause is a suggestion for your AI to check, not a certainty. Studio
  Lock's own rule ideas are for its maintainers (`internal_recommendations` in `/api/insights`, docs/METRICS.md).
- **History:** every finished job and every decision (who waited, was paused or moved, mode switches), newest first,
  50 to a page, filtered by project, by type (a job type, or decisions) and by the last 24 hours, 3 days or 7 days,
  without reloading. **Export everything** saves the whole history file (older than 7 days too) to this computer.
- **Your switch:** every switch asks first. "I'm using it" (only light jobs start) and "Pause new jobs" (nothing new
  starts; running jobs finish) ask on the page, with Cancel as the default. Going back to "Share it" (or from "Pause
  new jobs" to "I'm using it") gives agents more room, so the page's key alone is never enough: a Studio Lock box opens
  on your own screen, on top of other windows, with No as the default, and only Yes there switches. Click it: it
  doesn't take the keyboard, so a key you were typing elsewhere can't answer it. After a No (or no answer in 2 minutes) the
  page can't ask again for a minute, and only one box opens at a time. Where no box can open (a computer with no
  desktop session: a headless machine, or only SSH), the page says so and shows the command instead
  (`studio_lock mode normal`). After a switch from the page, Undo puts back the mode that was on before, for
  one minute, as long as nothing else changed the mode since.
- **Break the glass:** the big red button opens a short explanation with its own Break the glass button. That opens a
  Studio Lock box on your own screen naming two words the window shows; only Yes there stops every job Studio Lock
  started, empties the line and locks the computer down. The red banner then has **Restore**, which asks the same
  way before agents may book jobs again. Each asks every time, whatever the page may already do. Where no box can
  open, the page says so and shows `break-glass` or `restore` to run instead.
- **Your rules and settings:** under the line. Priority rules for an owner, a type of job or hours of the day (add,
  change or remove), the level for jobs near their ready-by time, starting beside a stuck job, rules suggested by your
  nudges ("Make it a rule"), pinned sizes, how Studio Lock acts (memory guard, watch only, narrower starts, noticing
  when you're here, the AIs' own estimates), and jobs the memory guard paused for you (Resume, Always allow, Stop it).
  Each waiting job also has its own Low, Normal, High or Urgent menu, and the Auto or My order button switches the
  line's mode. These are the same as the `priority`, `guard`, `observe`, `width`, `presence` and `intake` commands,
  saved, logged and audited the same way; the page's first change asks with the box (as reordering does). Turning
  Phone link on opens a port, so it asks its own box every time; Off needs only the page's Yes.
- **A missing shortcut:** when Studio Lock's desktop icon or Start menu entry is gone, one line at the top of Overview says so,
  with **Put it back** (one click, no box: it only writes Studio Lock's own shortcut) and **No thanks** (hides the line for good on
  this computer; so does taking it out with Remove). It shows only on this computer's own page. An older shortcut of Studio
  Lock's own is brought up to date by itself when the page opens.
- **Setup on this computer:** at the end of the same panel. It shows whether the Start menu entry (Applications, or the
  applications menu) and the desktop icon exist, with Add or Remove, or Fix when Python or `studio_lock.py` moved. Remove
  takes only what is exactly Studio Lock's own. It also names the agent tools Studio Lock is set up for, with **Undo
  setup** (the same exact undo as `setup --undo`: it takes out Studio Lock's own text, the shortcuts and the background
  service, closes this computer to phones, and writes what it did to `setup-undo.log`), and links or unlinks OpenClaw's plugin when setup made it. Undo
  and OpenClaw each ask their own Studio Lock box every time. Going back to Studio Lock 3 stays in a terminal
  (docs/UPGRADE.md): this page is served by the very file that would be replaced.
  docs/GUI-COVERAGE.md lists every action of yours and where it is.
- **Reordering the line:** drag a waiting job by its handle, or use its up and down arrows (or the arrow keys on its
  handle). Only you can do this, never an agent. Click **Let me reorder** (or just make the move): a Studio Lock box
  opens on your own screen, the same Yes or No box as the switch, with No the default, and names two words the page
  shows next to the button at that moment. Click Yes only if the words match and you just clicked on the page. That
  one page may then reorder the line, set project priorities and save its settings until you close or reload it (a
  reload, another tab or another browser asks again, with one click); the move or save you were making goes through
  without doing it again. No, or no answer within 2 minutes, changes nothing, and the page can't ask again for a
  minute. Only one box opens at a time: if a box you didn't ask for is already open, click No there. Nothing is ever
  typed. The **Studio Lock reorder** shortcut (and `dashboard --open --reorder`) opens a page at the line, ready to
  click. On a computer with no desktop session at all (a headless machine, or only SSH), no box can open: the page
  says so, and `dashboard --open --reorder` in your own terminal is the reorder console of old, where you type the two
  words its page shows (it refuses inside an agent and without a real terminal; don't reload that page). In Auto a
  move is a nudge (Studio Lock puts the job ahead and learns from it, like `priority nudge`); in My order your order is
  the line. High and Urgent jobs, and jobs that waited over 30 minutes, still go first. It changes the order only,
  saved in your signed priorities file.
- **Project priorities:** under the line, every project that used Studio Lock in the last 7 days (and any you set),
  each with Low, Normal, High or Urgent, Normal by default. High and Urgent jobs go ahead of lower ones when both are
  waiting, and a lower job may pause (never stop) to make room; Low jobs wait behind Normal ones. A project is the
  folder its jobs run in (the git project's folder), else the folder in an `agent@folder` owner, else a bare owner
  name, with your `owner_aliases` applied. Names that differ only in letter case, spaces or punctuation are one
  project, shown under the spelling seen most often: so `antigravity@schoolopex`, `claude@schoolopex` and jobs run in
  that folder are one project, and "Doors of Time" and `doors-of-time` are too. Changing a level needs the same Yes as reordering; it is kept in the signed
  priorities file (`projects`), applies to every job of the project, shows on each waiting job ("project NAME: High")
  and in its priority reason, and is logged and audited as yours. `priority show` lists them by the same names.
  An agent chooses its folder and owner name, so which jobs carry a project's name is the agents' to say; the level
  is yours alone.
- **Tooltips:** hover over, or move the keyboard focus to, any button, view, card heading, number or pill for a
  short explanation. Screen readers read the same text.
- **Open on your phone:** after Yes in a Studio Lock box, the page shows a code to scan with your phone's camera, and
  your phone's browser opens this page over your own Tailscale network, at home or away. No app, and any Python 3.8 or
  newer will do. While the panel is open a fresh code appears before the old one ends, so there is no hurry; each code
  works once, for 5 minutes at most. Close, leaving the page, or a phone that pairs ends it.
- **Connect directly over the internet (owner's switch):** off by default. We advise using something like Tailscale
  instead, because a direct connection from your phone's browser isn't encrypted. Turning it on asks one Yes in a Studio
  Lock box; Studio Lock then asks your router for a way in by itself and the code to scan appears, with nothing to set up. After that,
  "Open on your phone" and "Pair a phone" show codes that work from anywhere. If your connection doesn't allow it, the
  switch says "Not connected" and no code shows; the same on any network but the one you turned it on in, where one line tells you
  to turn it off and on. Off works at once and ends the phones paired this way; if Studio Lock can't change its own files, the
  switch stays at On and says why. If it ever goes off by itself, one line says so. What it exposes: [SECURITY.md](SECURITY.md), "The owner's switch".
- **Phone link:** off, or on with how many phones are paired. It needs Python 3.13 or newer: on an older one the page says
  so at once, asks nothing, and points to "Open on your phone". "Pair a phone" opens a Studio Lock box on your screen
  that names the two words the page shows (for example "blue owl"), so you can tell which page asked. Only after Yes
  does the page show the code to scan with B7 Launcher, and only to that page. Each code works once, for 10 minutes at most, and a fresh one
  appears by itself while the panel is open (as above). Where no box can
  open, a dashboard started with `--foreground` asks you to type a word in its terminal instead. When a phone pairs,
  the page says "Paired: NAME, just now", with "Not my phone? Forget it" to undo it. Two requests to pair at once
  cancel both; start again.

**Privacy and safety.** Your computer's own page listens only on this computer (127.0.0.1); phones you pair get a page of their
own, on a listener of its own (SECURITY.md, "A phone's browser"). The computer's page refuses requests addressed to any other
name, and every address needs the page's key: a fresh secret per page, in the address the dashboard prints
(`http://127.0.0.1:8765/?t=KEY`), sent by the page as the `x-studio-token` header on every request, plus an origin
check on the switch. So other websites you visit can neither read it nor flip it. The key is kept only in
`dashboard-page.json` in Studio Lock's home (readable by you alone), never in an environment or a command line.

The key lets anyone on this computer who holds it (an agent too) look at the page and ask for less ("I'm using it",
"Pause new jobs"). It never lets anyone reorder the line. Only your Yes in a Studio Lock box on your own screen lets a
page reorder: the box names the two words the asking page shows, the grant goes to that one page load only, and
nothing over the web can answer the box. An agent that reads your files, or the list of running programs (the
browser's command line), gets the page's key, not a grant; if it asks with a page of its own, a box opens on your
screen with words your page doesn't show: click No. With no screen at all, only what you type into your own reorder
console counts.

The same-user limit: agents run as you, so a program set on getting around Studio Lock could still reorder the line
or change your settings. For example:

- one that signs `priorities.json` with `person.key` itself;
- an agent with browser-control tools, which can read or act in your own tab (it sees what you see);
- an agent that leaves its own process tree and drives the reorder launch through a pseudo-terminal of its own: that
  passes the agent check, as it does for `priority` and every other command that asks for your word;
- a program that can type into or read your console, or read other programs' memory (on macOS, a Python without the
  hardened runtime can be attached by a program with Developer Tools access);
- one that stops your browser from opening Studio Lock's page and shows you its own copy of the page instead (check
  the address the console names);
- one that gets you to type words from somewhere else. Never type words you didn't see on the page you just opened
  yourself; Studio Lock never shows them anywhere else, not even in its own console.

Studio Lock starts background processes only from this file when it is yours alone, but that is not a barrier against
an agent running as you, which can edit your files. These checks keep honest agents honest and make every change
visible in the History tab and `audit.jsonl`; they are not a wall against hostile software running as you. It shows app names, job names and numbers, nothing else. Don't forward the port to
the internet.

Nothing is sent anywhere by itself, except to your own router while the owner's switch is on. The computer's own page listens only on this computer (127.0.0.1), from when someone asks for it while Studio
Lock runs (or until unused for the time you chose in Customize); the background service opens no port of its own, except one: once you pair a phone's browser
("Open on your phone"), the service or the page also serves the page on this computer's private Tailscale address
only (unless you turn on the override, the owner's switch), port 47824, to paired phones only (each request needs that phone's key; see SECURITY.md). Turn on Phone
link to see Studio Lock in B7 Launcher: encrypted, on your own network (and over the internet while the override is on), and only with phones you pair. While the
dashboard or the service runs it also answers paired phones (on port 47823, only from your own network's addresses
unless you turn on the override);
with Phone link off, the switch off and no phone's browser paired, nothing listens but the page itself, and only while it is open.
The phone protocol is in [PHONE-LINK.md](PHONE-LINK.md).

## The data

Everything on the page comes from one JSON document, available three ways:

- `GET http://127.0.0.1:8765/api/status` while the dashboard is open, with the header `x-studio-token: KEY` (the key
  in the address `dashboard` printed; a fresh key each time the page opens, kept when it restarts itself on a new
  version): the page's own copy, for the page
- `python studio_lock.py report` (prints it once, no server needed; `--format prometheus` or `--format text` for
  other shapes, `--out FILE` to write it to a file in one go)
- `python studio_lock.py status --json` (the page's document, unredacted, for you at your own terminal)

`report` (and the two report files the background service keeps fresh, `report.json` and `report.prom`, whose paths
`python studio_lock.py report --where` prints, and the dashboard's `GET /api/report` and `GET /metrics`, with the same
key as `x-studio-token` or `Authorization: Bearer KEY`) is the same document with anything in job names, owners and
notes that looks like a secret replaced by `***`: that is the one other programs should read. Studio Lock runs no
integration code. [INTEGRATE.md](INTEGRATE.md) has the metric names and recipes for Grafana, Home Assistant, Glance,
Homepage, Uptime Kuma and hosted dashboards.

`GET /api/insights?days=14` (the same key, or on a paired phone its own key; other websites refused) returns the insights document that `python
studio_lock.py insights --json` prints: jobs finished per day, busy and idle capacity, waits by cause, load from
outside Studio Lock, repeat work, the findings the Recommendations tab shows (`recommendations`, each with its
prompt) and, for Studio Lock's maintainers, Studio Lock's own rule ideas (`internal_recommendations`), computed on
this computer from the history and the machine rollup. Its fields, and every other measured field: [docs/METRICS.md](
docs/METRICS.md).

**For other programs, use `report`.** It is the supported way to read Studio Lock (a several-computer view, a
script). A phone reads the same report over Phone link (PHONE-LINK.md), with no companion program. Don't read the
files in Studio Lock's home folder: they are private and can change.

- `schema` is the report's shape, now `1`. Adding a field keeps the number; removing or renaming one raises it. Readers
  ignore fields they don't know.
- `machine.id` is this computer's lasting id: random, made once, kept in `machine.json` in Studio Lock's home, never
  tied to the computer's name or hardware. `machine.name` is what to show: `machine.name` in config.json if set, else
  the computer's name. Group several computers by the id, not the name.
- To notice changes without asking all the time, watch Studio Lock's home folder and its `agents` folder for
  changes, then run `report` once, at most every few seconds.

**`agents`** (added December 2026, schema still `1`): the AI agent sessions active on this computer, newest first,
from the hooks `studio_lock setup` adds (docs/SETUP.md; `setup --no-agent-state` leaves them out, and then the list
is empty). State only: nothing anyone wrote is ever in it. `python studio_lock.py agents --json` prints the same list.

```json
"agents": [
  {"agent": "claude-code", "owner": "claude@my-app", "state": "waiting", "since": 1797447961},
  {"agent": "codex", "owner": "codex@website", "state": "working", "since": 1797447420}
]
```

| Field | Meaning |
|---|---|
| `agent` | The tool: `claude-code`, `codex` or `cursor`. Readers show unknown values as they are. |
| `owner` | The same label jobs carry (`agent@folder`, the working folder's last name, lowercase). |
| `state` | `working` (a prompt or tool call is under way), `waiting` (show as "Needs you: question or permission": a permission question or a form waits for the person; Claude Code only), `done` (show as "Done, ready for you": the turn finished, failed or was interrupted) or `ended` (the session closed; shown for 15 minutes). |
| `since` | When this state began, in Unix seconds. |

Several sessions can share an owner label (two sessions in one folder). A session with no event for 6 hours drops out,
and on Linux one whose agent process is gone drops out at once. `owner_aliases` in config.json can show another name
for a folder (docs/SETUP.md). To notice changes, watch Studio Lock's home folder and its `agents` folder (each session
is a file there), then run `report` once.

The example below is the 3.0.0 shape; version 4 adds fields (schema, machine id and name, graphics, disk, guard,
lockdown, observe, phone, presence, priorities, service, settings, tickets, agents). `machine.rules` says which rules
agents get: `"v4"` (the default: `keep_cores` is 0, `keep_memory_gb` is the memory floor, also in `floor_gb`, and
the budget is the rest), `"v3"` (`STUDIO_LOCK_V4_OWNERS=none`: the 3.0.0 shares below) or `"mixed"` (a list of owners
in `machine.v4_owners` gets v4's; the shares shown are v3's, which everyone else gets). `phone` is `{"on": false,
"phones": 0}`: whether Phone link is on and how many phones are paired, never their names or keys. The full version 4
reference comes with the version 4 release.

```json
{
  "studio_lock": "3.0.0",
  "time": "2026-12-15T15:51:05-05:00",
  "host": "studio-pc",
  "machine": {"cores": 16, "memory_gb": 64.0, "keep_cores": 4, "keep_memory_gb": 16.0,
              "budget_cores": 12, "budget_memory_gb": 48.0},
  "booked": {"cores": 11, "memory_gb": 15.0, "gpu": false},
  "live": {"cpu_percent": 46.0, "free_memory_gb": 30.0, "gpu_percent": 10.0},
  "mode": {"mode": "normal", "set": null, "until": null},
  "running": [
    {"owner": "web-app", "job": "tests: full suite", "type": "test", "resources": [], "cpu": 4, "memory_gb": 6,
     "gpu": false, "since": "2026-12-15T15:29:05-05:00", "minutes": 22.0, "agent": "codex", "agent_version": "0.99.0",
     "model": "gpt-5.1-codex", "effort": "high", "ai": "Codex · gpt-5.1-codex · high", "expected_minutes": 40,
     "late_minutes": 0}
  ],
  "waiting": [
    {"owner": "art-bot", "job": "20 card illustrations", "type": "ai", "resources": ["comfyui"], "cpu": 2,
     "memory_gb": 24, "gpu": true, "since": "2026-12-15T15:39:05-05:00", "minutes": 12.0, "agent": null,
     "agent_version": null, "model": null, "effort": null, "ai": "AI unknown"}
  ],
  "resources": [
    {"name": "test-phone", "note": "Pixel test phone", "gpu": false, "down": null,
     "held_by": {"owner": "mobile", "job": "install on the phone", "since": "2026-12-15T15:37:05-05:00"}}
  ],
  "week": {"days": 7, "down_minutes": 0, "owners": {
    "web-app": {"jobs": 18, "hours": 8.2, "waited_minutes": 52, "ran_long": 3, "failed": 5, "stuck": 0}}}
}
```

| Field | Meaning |
|---|---|
| `machine.budget_cores`, `budget_memory_gb` | What agents can book. The rest (`keep_*`) is kept free for you. |
| `booked` | What running jobs have booked right now, and whether the graphics card is taken. |
| `live` | What the computer is actually doing right now. `null` when it can't be measured here. |
| `live.heat` | Version 4, watch-only, Windows for now (`null` elsewhere, and when the config says `"heat": false`). Each reading is left out when this computer doesn't report it, never 0: `zone_c` is the hottest ACPI thermal zone in degrees C, which is often not the processor itself (a zone that shows a fixed value is left out and `zone_fixed` is `true`); `throttle_pct` is how far the processor is held back, by heat or power; `freq_pct` is its speed as a percent of its maximum; `gpu_c` and `fan_rpm` come from the graphics card only while a running job has booked it (`gpu_asked`). `src` lists the sources that gave a reading, `words` is one line for people, and `slow` means this computer answered too slowly, so heat is off until Studio Lock restarts. Heat never changes whether a job runs. `studio_lock heat` explains what is missing and why. In the history, each job run with `run` reads heat in its own process every 5 seconds and keeps `zone_c_peak`, `throttle_pct_max`, `freq_pct_min_throttled` (the slowest speed while held back), `gpu_temp_c_peak`, `fan_rpm_peak` and `heat_src`. |
| `mode.mode` | `normal`, `using` (only light jobs start) or `paused` (nothing new starts). |
| `running[]` | One entry per running job. `late_minutes` is how far past its own estimate it is. |
| `agent`, `agent_version`, `model`, `effort`, `ai` | On every running and waiting job and live ticket: which AI tool runs it (`claude`, `codex`, `antigravity`, `cursor`, `gemini`, `copilot`, `opencode`, `amp`, `cline`, `hermes`, `openclaw`), its version, model and effort level when known (else `null`), and `ai`, one line for people ("Codex · gpt-5.1-codex · high", or "AI unknown"). `model_from` and `effort_from`, when known, say who named them: `flag` (the job), `env` (the tool's environment) or `settings` (the tool's settings file, which this session may not be using; `ai_note` says so in words). `resources[].held_by.ai` too. |
| `waiting[]` | One entry per job in line, in the order it starts. `minutes` is how long it has waited; `why` is why it waits, in plain words (`null` until Studio Lock 4 records one). |
| `asked_once[]` | Version 4. Jobs whose agent asked for a turn, left, and hasn't asked again for 15 minutes (or 1.5 times as long as it usually takes between asks, 30 at most): not in the line, not counted, holding nobody up. `asked_minutes_ago` says how long. An agent that asks again gets its old place. |
| `resources[]` | Devices and tools that only one job can use at a time. `held_by` is `null` when free. |
| `week.owners` | Per agent, last 7 days: jobs, hours used, minutes waited, jobs that ran long, failed or got stuck. |

Times are ISO 8601 with the computer's time zone. Numbers are plain numbers. New fields may be added in later versions;
existing ones keep their meaning.

To change the mode from your own tool, run `python studio_lock.py mode using` (or `paused`, `normal`, with `--hours 2`
to end on its own). The page's own button is the only web way, by design.

## Put it on your own dashboard with an AI

The short way: tell your AI agent "integrate Studio Lock into my dashboard" and point it at
[INTEGRATE.md](INTEGRATE.md), which is written for agents. Your dashboard reads Studio Lock (the report files or the
`report` command); only a dashboard that can't read gets a small script and a scheduled task of your own, which the
agent asks you about first. Studio Lock itself runs nothing for it. Or use the prompt below.

Copy this prompt into the AI coding assistant you already use (Claude, ChatGPT, Cursor, Copilot, any of them), fill in
the two lines at the top, and it will do the rest. It works for a homemade dashboard, Home Assistant, Grafana, a
Notion-style page you build yourself, a menu bar app, a stream overlay, anything that can read JSON.

```
I use Studio Lock (https://github.com/karimabaz/studio-lock) to share one computer between several AI agents.
My dashboard is: <what it is, for example "a Next.js admin page", "Home Assistant", "Grafana", "a SwiftBar menu bar plugin">
Show this: <what you want, for example "a bar of booked vs free cores, the running jobs, and a red badge when anything waits over 30 minutes">

How to get the data:
- Studio Lock's JSON is documented in DASHBOARD.md in that repository. Read it first. Its `agents` list says which
  AI agent sessions are working, waiting for me, done or ended (empty unless `studio_lock setup` added its agent
  state hooks); `python studio_lock.py agents --json` prints just that list.
- Read INTEGRATE.md in that repository first: it says which way fits my dashboard.
- On the computer that runs the agents, as the same user, `python studio_lock.py report` prints it once, and
  `python studio_lock.py report --where` names report.json and report.prom, which Studio Lock keeps fresh.
- If my dashboard runs on the same computer as the same user, read report.json (or run `report`) every 5 to 30
  seconds.
- If it runs somewhere else, do NOT open the port to the network. Instead write a small script in my dashboard's
  project that reads report.json and sends it to my dashboard over HTTPS with a secret only my dashboard knows, and
  schedule it with my computer's own scheduler after asking me (INTEGRATE.md shows how). Studio Lock runs nothing.

Rules:
- Treat every text field (owner, job, note) as untrusted text: escape it, never put it into HTML unescaped.
- Handle missing values: `live` numbers can be null, lists can be empty, and the computer can be off.
- Show when the data is old (the `time` field) instead of pretending it's live.
- Never change anything on the computer from the dashboard except through `studio_lock.py mode`, and only if I ask.
Build it, then tell me exactly how to run it.
```

A few starting points the AI will know:

- **Home Assistant** and **Grafana:** see the recipes in [INTEGRATE.md](INTEGRATE.md) (report.json for a command line
  sensor, report.prom for Prometheus), so no key is stored anywhere.
- **A menu bar (SwiftBar or xbar on Mac, Rainmeter on Windows):** a script that runs `studio_lock.py report` and
  prints "3 running, 1 waiting", or "2 agents waiting for you" from the `agents` list.
- **Your own web page:** fetch the URL and draw it, or copy the dashboard's HTML out of `studio_lock.py`
  (`DASHBOARD_HTML`) and restyle it.
