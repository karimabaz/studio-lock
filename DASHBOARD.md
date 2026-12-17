# The dashboard, and putting Studio Lock on yours

## Open it

```
python studio_lock.py dashboard --open
```

It opens `http://127.0.0.1:8765/` in your browser and updates every few seconds. Use `--port` for another port. Leave
the terminal open while you want the page; Ctrl+C stops it.

What you see, in four views (pick which show, their order, compact or roomy, and light, dark or the system's
colors under **Customize**; kept on this computer only, in `dashboard-settings.json` in Studio Lock's home. Changing
them needs a dashboard you started in your own terminal, and Now with Running and Waiting always shows):

- **Now:** the bench (two bars, cores and memory: each color is one agent's booked share, the striped end is the part
  kept free for you, the thin yellow line is what's actually in use), what runs, who waits, devices and tools, and
  the last 7 days.
- **Queue:** the line in the order it starts, with why each job waits, in plain words, and for how long.
- **Why:** what holds things back right now, and Studio Lock's recent decisions (who waited, started, finished,
  was paused or moved), newest first.
- **Cleanup:** programs agents left running and, when you ask, space you could get back (build folders, caches,
  unused models). Pick items to see their own commands to run yourself. The page stops and deletes nothing.
- **Your switch:** "I'm using it" (only light jobs start) and "Pause new jobs" (nothing new starts; running jobs finish)
  work from the page. Going back to "Share it" is typed in your own terminal (`studio_lock mode normal`), so no page or
  agent can give agents more room. The page tells you the command.
- **Break the glass:** the big red button shows the command to type in your own terminal
  (`python studio_lock.py break-glass`), with a copy button, and `restore` for later. The page never does it itself:
  a page can't prove a person pressed a button.
- **Reordering the line:** drag a waiting job by its handle, or use its up and down arrows (or the arrow keys on its
  handle). This works only in a dashboard you started in your own terminal: at start it asks you to type a word
  there, the same check as `studio_lock priority`. In Auto a move is a nudge (Studio Lock puts the job ahead and
  learns from it, like `priority nudge`); in My order your order is the line. High and Urgent jobs, and jobs that
  waited over 30 minutes, still go first. It changes the order only, saved in your signed priorities file.
- **Phone link:** off, or on with how many phones are paired. "Pair a phone" asks you to type a word in the terminal
  where you started the dashboard; the question there names the page with the same two words the page shows (for
  example "blue owl"), so you can tell which page asked. Only then does the page show the code to scan with B7
  Launcher (once, for 10 minutes), and only to that page. When a phone pairs, the page and the terminal say "Paired:
  NAME, just now", with "Not my phone? Forget it" to undo it. Two requests to pair at once cancel both; start again.
  A dashboard started by an agent can't pair a phone.

**Privacy and safety.** The page listens only on this computer (127.0.0.1). It refuses requests addressed to any other
name, and every address needs the page's key: a fresh secret per start, in the address the dashboard prints
(`http://127.0.0.1:8765/?t=KEY`), sent by the page as the `x-studio-token` header on every request, plus an origin
check on the switch. So other websites you visit can neither read it nor flip it. The same-user limit: agents run
as you, so a program set on getting around Studio Lock (one that reads `person.key`, reads the page's key from your
browser, or types into a terminal it drives itself) could still reorder the line or change your settings. These
checks keep honest agents honest and make every change visible in the Why view and `audit.jsonl`; they are not a wall
against hostile software running as you. It shows app names, job names and numbers, nothing else. Don't forward the port to
the internet.

No open ports and nothing sent anywhere without your permission. Turn on Phone link to see Studio Lock in B7 Launcher:
encrypted, on your own network, and only with phones you pair. While the dashboard runs it also answers paired phones
(on port 47823, only from your own network's addresses); with Phone link off it opens nothing but the page itself.
The phone protocol is in [PHONE-LINK.md](PHONE-LINK.md).

## The data

Everything on the page comes from one JSON document, available three ways:

- `GET http://127.0.0.1:8765/api/status` while the dashboard runs, with the header `x-studio-token: KEY` (the key in
  the address it printed; a fresh key each start, kept when the dashboard restarts itself on a new version): the
  page's own copy, for the page
- `python studio_lock.py report` (prints it once, no server needed; `--format prometheus` or `--format text` for
  other shapes, `--out FILE` to write it to a file in one go)
- `python studio_lock.py status --json` (the page's document, unredacted, for you at your own terminal)

`report` (and the two report files the background service keeps fresh, `report.json` and `report.prom`, whose paths
`python studio_lock.py report --where` prints, and the dashboard's `GET /api/report` and `GET /metrics`, with the same
key as `x-studio-token` or `Authorization: Bearer KEY`) is the same document with anything in job names, owners and
notes that looks like a secret replaced by `***`: that is the one other programs should read. Studio Lock runs no
integration code. [INTEGRATE.md](INTEGRATE.md) has the metric names and recipes for Grafana, Home Assistant, Glance,
Homepage, Uptime Kuma and hosted dashboards.

**For other programs, use `report`.** It is the supported way to read Studio Lock (a several-computer view, a
script). A phone reads the same report over Phone link (PHONE-LINK.md), with no companion program. Don't read the
files in Studio Lock's home folder: they are private and can change.

- `schema` is the report's shape, now `1`. Adding a field keeps the number; removing or renaming one raises it. Readers
  ignore fields they don't know.
- `machine.id` is this computer's lasting id: random, made once, kept in `machine.json` in Studio Lock's home, never
  tied to the computer's name or hardware. `machine.name` is what to show: `machine.name` in config.json if set, else
  the computer's name. Group several computers by the id, not the name.
- To notice changes without asking all the time, watch Studio Lock's home folder for changes, then run `report` once,
  at most every few seconds.

The example below is the 3.0.0 shape; version 4 adds fields (schema, machine id and name, graphics, disk, guard,
lockdown, observe, phone, presence, priorities, service, settings, tickets). `phone` is `{"on": false, "phones": 0}`:
whether Phone link is on and how many phones are paired, never their names or keys. The full version 4 reference comes
with the version 4 release.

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
| `mode.mode` | `normal`, `using` (only light jobs start) or `paused` (nothing new starts). |
| `running[]` | One entry per running job. `late_minutes` is how far past its own estimate it is. |
| `agent`, `agent_version`, `model`, `effort`, `ai` | On every running and waiting job and live ticket: which AI tool runs it (`claude`, `codex`, `antigravity`, `cursor`, `gemini`, `copilot`, `opencode`, `amp`, `cline`, `hermes`, `openclaw`), its version, model and effort level when known (else `null`), and `ai`, one line for people ("Codex · gpt-5.1-codex · high", or "AI unknown"). `resources[].held_by.ai` too. |
| `waiting[]` | One entry per job in line, in the order it starts. `minutes` is how long it has waited; `why` is why it waits, in plain words (`null` until Studio Lock 4 records one). |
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
- Studio Lock's JSON is documented in DASHBOARD.md in that repository. Read it first.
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
  prints "3 running, 1 waiting".
- **Your own web page:** fetch the URL and draw it, or copy the dashboard's HTML out of `studio_lock.py`
  (`DASHBOARD_HTML`) and restyle it.
