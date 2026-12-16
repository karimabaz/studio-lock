# Put Studio Lock on a dashboard

This guide is for people and for their AI agents. If you are an AI agent and someone asked you to "integrate Studio
Lock into my dashboard", follow it from top to bottom: pick pull or push (step 1), build the small piece on the
dashboard's side, and hand the person the one line only they can run.

**The rule that shapes everything:** Studio Lock never sends anything anywhere by itself. It opens no port beyond this
computer and makes no network call. A dashboard either **reads** Studio Lock (pull), or gets the report from a
**program the person chose** that Studio Lock hands it to (push). Any network call is that program's.

## Step 1: pull or push?

| Your dashboard | Use | How |
|---|---|---|
| Runs on this same computer and can run a command or read a file (Grafana with Prometheus, Home Assistant on this computer, a menu bar, Conky, a custom app) | **Pull** | `studio_lock report` (JSON, Prometheus or text), or a file kept fresh with `--out` |
| Runs on this same computer and can only fetch a URL (Glance, Homepage) | **Pull** | the local dashboard's `/api/status` or `/metrics`, with its key (see the limits below) |
| Runs anywhere else: a cloud or hosted admin page, another computer, a phone, Uptime Kuma on a server | **Push** | a small script in the person's dashboard project, registered with `integrate add` |

Not sure? Use push. It works for every dashboard, including one on this computer.

## Pull: the dashboard reads Studio Lock

```
python studio_lock.py report                                  JSON (the shape is below and in DASHBOARD.md)
python studio_lock.py report --format prometheus              Prometheus text exposition (metric names below)
python studio_lock.py report --format text                    a few plain lines
python studio_lock.py report --format prometheus --out FILE   written to FILE in one go (temporary file, then rename)
```

`--out` never leaves a half-written file: a reader sees the old report or the new one. The file gets the permissions
your own shell gives new files (your umask), so a collector running as another user can read it when your umask
allows (`umask 022`: readable by everyone on this computer).

**Keep a file fresh without cron.** The person can let Studio Lock's background service write the file every minute:

```
python studio_lock.py integrate add prom --out /var/lib/node_exporter/textfile/studio_lock.prom --format prometheus
```

(The person types this in their own terminal and confirms it; see "Who may do what" below. Without the service, a
scheduled task can run `report --out` instead.)

**The local dashboard's URLs.** While `python studio_lock.py dashboard` runs, it answers on this computer only:

- `GET http://127.0.0.1:8765/api/status`: the JSON report.
- `GET http://127.0.0.1:8765/metrics`: the Prometheus text.

Both need the page's key, sent as `x-studio-token: KEY` or `Authorization: Bearer KEY` (the key is in the address the
dashboard prints). Limits, by design: the key is new each time the dashboard starts, the page refuses any `Host` but
`127.0.0.1:PORT` and `localhost:PORT`, and it listens on 127.0.0.1 only, so a tool inside a container (Docker's bridge
network) can't reach it. For anything lasting, use the file or push.

## Push: Studio Lock hands the report to a program the person chose

1. **Write a small script in the person's dashboard project** (not in Studio Lock's folder). It reads the report as
   JSON on standard input and does what the dashboard needs: usually one HTTPS POST. Rules for the script:
   - exit 0 when it worked and anything else when it didn't (Studio Lock then waits longer between tries: 2, 4, 8 times
     the interval, up to an hour);
   - write problems to standard error (the last lines show in `integrate list`; never print a secret there);
   - finish within 20 seconds (or the `--timeout` given), or it is stopped with everything it started;
   - read its own secret (the dashboard's token) from a file in its own project or from the system's keychain, never
     from Studio Lock, and keep that file out of version control.
2. **Ask the person to run the `integrate add` line in their own terminal.** An agent can't: Studio Lock asks the
   person to type a word it shows, at this computer's own terminal. Give them the exact line, with full paths:

   ```
   python /path/to/studio_lock.py integrate add my-dashboard -- python3 /path/to/dashboard/push_studio_lock.py
   ```

   Options: `--every SECONDS` (default 60, at least 15), `--on-change` (also when who runs or waits, a device, the
   mode or a lockdown changes; at most once every 10 seconds; `--every 0 --on-change` for changes only), `--timeout
   SECONDS` (default 20, at most 300), `--cwd DIR` (where it runs; default the folder you ran `add` in).
3. **Check it:** `python studio_lock.py integrate test my-dashboard` runs it once now and shows its exit code and the
   first lines of its error output. `python studio_lock.py integrate list` shows each integration, its last run and
   its last lines.
4. **Make sure something runs it:** Studio Lock's background service runs integrations. The person installs it once
   with `python studio_lock.py service install`. Without the service, a scheduled task (Task Scheduler, cron,
   launchd) can run `python studio_lock.py integrate run`, which runs each one once.

How a run works: Studio Lock's service starts the command with no shell (the words exactly as given, so nothing in
them is ever read by a shell), at low priority, in its folder, with the report on standard input. Its environment is
the service's own minus every `STUDIO_*` variable. Its standard output is thrown away; the last few lines of its
standard error are kept (with anything that looks like a secret hidden). Two runs of the same integration never
overlap. A run never touches a booking: jobs start and finish the same with or without integrations.

### Who may do what

| Command | Who | Why |
|---|---|---|
| `integrate add NAME -- COMMAND...` or `--out FILE` | the person, at their own terminal | it hands the report to a program, or writes a file |
| `integrate enable NAME` | the person, at their own terminal | the same |
| `integrate disable NAME`, `integrate remove NAME` | anyone, agents included | sending less is always allowed |
| `integrate list`, `integrate test NAME`, `integrate run` | anyone | they run only what the person approved |

Each integration is stored in `integrations.json` in Studio Lock's folder, signed with the person's key
(`person.key`, made when the person first confirms something). An entry whose signature doesn't match (an agent wrote
or changed the file directly) is skipped with a warning and never runs. **The honest limit:** the key is an ordinary
file of the person's, so a program running as the same user that sets out to read it can still forge an entry, as
with the person's signed priorities. The signature stops mistakes and naive instructions, not a determined program
running as you.

## The data

### JSON (`report`, standard input of a push integration, `/api/status`)

The full field list is in [DASHBOARD.md](DASHBOARD.md). The parts most dashboards need:

| Field | Meaning |
|---|---|
| `schema` | The report's shape, now `1`. Adding a field keeps it; removing or renaming one raises it. Ignore fields you don't know. |
| `time` | When the report was made (ISO 8601). Show it, and show old data as old. |
| `machine.id`, `machine.name` | This computer's lasting random id (group computers by it) and the name to show. |
| `machine.budget_cores`, `machine.budget_memory_gb` | What agents may book. |
| `booked.cores`, `booked.memory_gb`, `booked.gpu` | What running jobs have booked. |
| `live.cpu_percent`, `live.free_memory_gb` | What the computer is doing now (`null` when unknown). |
| `mode.mode` | `normal`, `using` (only light jobs start) or `paused` (nothing new starts). |
| `running[]`, `waiting[]` | One entry per job: `owner`, `job`, `type`, `cpu`, `memory_gb`, `minutes`. |
| `resources[]` | Devices and tools: `name`, `held_by` (`null` when free), `down` (why, or `null`). |
| `guard`, `lockdown`, `service.running` | The memory guard, a broken-glass lockdown, the background service. |

Everything shared outside the person's own dashboard page (`report`, `/metrics`, integrations) is the same redacted
report: anything in owners, job names, notes and reasons that looks like a secret (a token, a password, a long key) is
replaced by `***`. It never includes the history, `person.key`, a job's output or the dashboard's key. Treat every text
field as untrusted: escape it before putting it in a page.

### Prometheus metrics (`report --format prometheus`, `/metrics`)

Every metric is a gauge with a `machine` label (the report's `machine.id`). These names are stable.

| Metric | Labels | Meaning |
|---|---|---|
| `studio_lock_info` | `machine_name`, `host`, `version` | Always 1 |
| `studio_lock_report_time_seconds` | | When the report was made (Unix time); alert when it gets old |
| `studio_lock_cores_total` | | Cores on this computer |
| `studio_lock_cores_kept` | | Cores always kept free for the person |
| `studio_lock_cores_budget` | | Cores agents can book |
| `studio_lock_cores_booked` | | Cores booked by running jobs |
| `studio_lock_cores_free` | | Budget minus booked, never below 0 |
| `studio_lock_memory_total_bytes` | | Memory on this computer |
| `studio_lock_memory_kept_bytes` | | Memory always kept free for the person |
| `studio_lock_memory_budget_bytes` | | Memory agents can book |
| `studio_lock_memory_booked_bytes` | | Memory booked by running jobs |
| `studio_lock_memory_free_bytes` | | Budget minus booked, never below 0 |
| `studio_lock_memory_available_bytes` | | Available right now (missing when unknown) |
| `studio_lock_cpu_percent` | | Processor use now, 0 to 100 (missing when unknown) |
| `studio_lock_gpu_booked` | | 1 when a running job has the graphics card |
| `studio_lock_jobs_running` | | Jobs running |
| `studio_lock_jobs_waiting` | | Jobs waiting |
| `studio_lock_jobs_paused` | | Jobs the memory guard paused (they resume by themselves) |
| `studio_lock_wait_longest_seconds` | | How long the longest-waiting job has waited |
| `studio_lock_mode` | `mode` (`normal`, `using`, `paused`) | 1 for the current mode, 0 for the others |
| `studio_lock_guard_mode` | `mode` (`auto`, `ask`, `off`) | 1 for the guard's current setting |
| `studio_lock_guard_level` | `level` (`normal`, `tight`, `critical`) | 1 for memory's current level |
| `studio_lock_lockdown` | | 1 while the glass is broken |
| `studio_lock_service_running` | | 1 while the background service runs |
| `studio_lock_device_busy` | `device` | 1 while a job holds it |
| `studio_lock_device_down` | `device` | 1 while it is marked broken |

## Recipes

Paths below are examples: use the real path to `studio_lock.py` and to the person's project.

### Grafana, through Prometheus and node_exporter (this computer)

Turn on node_exporter's textfile collector (`--collector.textfile.directory=/var/lib/node_exporter/textfile`), make
sure the person can write to that folder, then the person runs:

```
python3 /home/me/studio_lock.py integrate add prom --out /var/lib/node_exporter/textfile/studio_lock.prom --format prometheus
```

In Grafana: a bar gauge of `studio_lock_cores_booked` against `studio_lock_cores_budget`, a stat of
`studio_lock_jobs_waiting`, and an alert on `time() - studio_lock_report_time_seconds > 300` (the computer or the
service is down). On Windows, windows_exporter's textfile collector reads `*.prom` files the same way. Telegraf reads
the same file with its `file` input and `data_format = "prometheus"`.

### Home Assistant on this computer

A command line sensor (Home Assistant has to be able to run Python on this computer, so not Home Assistant OS):

```yaml
command_line:
  - sensor:
      name: Studio Lock jobs waiting
      command: "python3 /home/me/studio_lock.py report"
      value_template: "{{ value_json.waiting | count }}"
      json_attributes: [booked, mode, running]
      scan_interval: 30
```

### Home Assistant anywhere else (push)

A script in the person's Home Assistant folder that sets a sensor through Home Assistant's REST API
(`POST /api/states/sensor.studio_lock`, with a long-lived access token read from a file of its own). Use the worked
example below with that URL and send `{"state": <jobs waiting>, "attributes": {...}}` built from the report.

### Glance or Homepage (this computer only)

Their `custom-api` (Glance) and `customapi` (Homepage) widgets can read `http://127.0.0.1:8765/api/status` with the
header `x-studio-token: KEY` while `studio_lock dashboard` runs. The widget must run on this computer itself (not in a
container's own network) and the key changes each time the dashboard starts. If that doesn't suit, push to a dashboard
that accepts data instead.

### Uptime Kuma (push)

Create a Push monitor; Kuma gives a push URL with a token in it. A script that reports "down" while the glass is
broken or a job has waited over 30 minutes:

```python
#!/usr/bin/env python3
"""Studio Lock to an Uptime Kuma push monitor. The push URL lives in kuma_push_url.txt beside this script."""
import json
import os
import sys
import urllib.parse
import urllib.request

here = os.path.dirname(os.path.abspath(__file__))
with open(os.path.join(here, "kuma_push_url.txt"), encoding="utf-8") as f:
    push = f.read().strip()
s = json.load(sys.stdin)
longest = max([w.get("minutes") or 0 for w in s.get("waiting", [])] or [0])
bad = s.get("lockdown") or longest > 30
msg = "lockdown" if s.get("lockdown") else "%d running, %d waiting" % (len(s["running"]), len(s["waiting"]))
url = "%s?%s" % (push.split("?")[0], urllib.parse.urlencode({"status": "down" if bad else "up", "msg": msg}))
if not url.startswith("https://"):
    sys.exit("kuma: the push URL must start with https://")
with urllib.request.urlopen(url, timeout=15) as r:
    sys.exit(0 if r.status == 200 else 1)
```

Then the person runs `python3 /path/to/studio_lock.py integrate add kuma --every 60 -- python3 /path/to/kuma_push.py`.

### A web app on this computer

Run the command from the app's server every 5 to 30 seconds and serve the result to its own page (Node shown):

```js
const { execFile } = require("node:child_process");
function studioLock() {
  return new Promise((ok, fail) => execFile("python3", ["/home/me/studio_lock.py", "report"], { timeout: 15000 },
    (err, out) => (err ? fail(err) : ok(JSON.parse(out)))));
}
```

### A remote or hosted dashboard (the worked example)

This is how B7's own admin board gets the Studio tab's data, and the pattern for any hosted dashboard: a script that
POSTs the report over HTTPS to exactly one configured host, refuses redirects and plain HTTP, and reads its token from
a file. Put it in the dashboard's project as `push_studio_lock.py`, with `push_config.json` beside it:

```json
{"url": "https://admin.example.com/api/studio-lock", "token_file": "studio_lock_push.token"}
```

```python
#!/usr/bin/env python3
"""Send Studio Lock's report (on standard input) to one dashboard over HTTPS. Registered with
`studio_lock integrate add`; exit 0 when the dashboard took it."""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


def main():
    with open(os.path.join(HERE, "push_config.json"), encoding="utf-8") as f:
        cfg = json.load(f)
    url = urllib.parse.urlsplit(cfg["url"])
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        sys.exit("push: the url must be https://HOST/PATH, with no user or password in it")
    with open(os.path.join(HERE, cfg["token_file"]), encoding="utf-8") as f:
        token = f.read().strip()
    body = sys.stdin.buffer.read()
    report = json.loads(body)
    if report.get("schema") != 1:
        sys.exit("push: a report schema this script doesn't know: %r" % report.get("schema"))
    opener = urllib.request.build_opener(NoRedirects, urllib.request.ProxyHandler({}))   # this host, no one else
    req = urllib.request.Request(cfg["url"], data=body, method="POST", headers={
        "content-type": "application/json", "authorization": "Bearer " + token})
    try:
        with opener.open(req, timeout=15) as r:
            if urllib.parse.urlsplit(r.geturl()).hostname != url.hostname or not 200 <= r.status < 300:
                sys.exit("push: the dashboard answered %s" % r.status)
    except urllib.error.HTTPError as e:
        sys.exit("push: the dashboard answered %s %s" % (e.code, e.reason))
    except (urllib.error.URLError, OSError) as e:
        sys.exit("push: couldn't reach the dashboard: %s" % getattr(e, "reason", e))


if __name__ == "__main__":
    main()
```

Then the person runs, in their own terminal:

```
python /path/to/studio_lock.py integrate add admin-board --on-change -- python3 /path/to/dashboard/push_studio_lock.py
```

On the dashboard's side, the endpoint should: accept only POST with JSON up to about 256 KB, compare the token in
constant time, keep the latest report per `machine.id`, show `time` so old data looks old, and escape every text field.

## Never

- Never read or write the files in Studio Lock's folder (`~/.studio-lock`, or `STUDIO_LOCK_HOME`). They are private and
  change between versions; `report` is the supported way in.
- Never open the dashboard's port to the network (no port forwarding, no `0.0.0.0`, no tunnel). For a remote
  dashboard, push.
- Never store, print or log the dashboard's key, `person.key` or the dashboard's own token, and never put a token in
  the `integrate add` line (it is shown in `integrate list`): read it from a file.
- Never make Studio Lock itself call out. The sending is the person's program's job, added by the person.
- Never run `integrate add` or `integrate enable` for the person, or try to get around the word they type. If it is
  refused, give them the line and stop.
- Never change the mode from a dashboard except through `python studio_lock.py mode`, and only if the person asks.

On WSL: Studio Lock's commands go to the Windows side (one board for the computer), so give `integrate add` Windows
paths and a Windows program, or set `STUDIO_LOCK_WSL_FORWARD=0` and run the service inside WSL.
