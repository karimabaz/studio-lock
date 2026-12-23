# Put Studio Lock on a dashboard

This guide is for AI agents and the people they work for. If you are an AI agent and someone asked you to "integrate
Studio Lock into my dashboard", follow it from top to bottom.

**The rule:** Studio Lock never sends its data anywhere by itself (paired phones ask for it, as dashboards do) and runs no integration code. Dashboards read it. Pull is the
normal way; push is only for a dashboard that can't pull, and then the sending is a small script and a scheduled task
of the person's own, outside Studio Lock.

## What there is to read

- **`studio_lock report`** prints the report once: JSON by default, `--format prometheus` or `--format text`.
  `--out FILE` writes it to a file once, in one go (a temporary file, then a rename), never inside Studio Lock's own
  folder.
- **The report files.** `studio_lock report --where` prints two paths in Studio Lock's own folder: `report.json` (the
  JSON) and `report.prom` (the Prometheus text). The background service keeps them fresh: it rewrites them when who
  runs or waits, the devices, the switch or anything else in the report changed (checked every 10 seconds), and at
  least once a minute for the numbers that move on their own (processor, memory, disk, the graphics cards' use, and
  each job's minutes and place score), each in one go, so a reader never sees half a file. They are built from
  readings Studio Lock already has; while a job has the graphics card, the service reads the cards once a minute. If
  it has no recent reading, `graphics` lists no cards and says `"graphics_stale": true` (and still says whether the
  memory is shared, `unified`). Their place is fixed;
  nobody can point them somewhere else. They are private to the user (like every file of Studio Lock's), so a reader
  has to run as the same user as the agents. The service starts at login once the person installs it
  (`studio_lock service install`, at their own terminal); without it the files are missing or old, and each says when
  it was made (`time`, `studio_lock_report_time_seconds`).
- **The local dashboard's routes**, while `studio_lock dashboard` runs, on this computer only:
  `GET http://127.0.0.1:8765/api/report` (the JSON) and `GET http://127.0.0.1:8765/metrics` (Prometheus text). Both
  need the page's key, as `x-studio-token: KEY` or `Authorization: Bearer KEY` (it is in the address the dashboard
  prints), and they refuse any `Host` but `127.0.0.1:PORT` and `localhost:PORT` and any request another website's page
  makes. **The key is new each time the dashboard starts**, so anything that stores it stops working at the next start.
  A tool that needs it keeps it only in a file readable only by the person (`chmod 600` on Mac and Linux, an ACL for
  the user alone on Windows), never in a shared config, a log or version control.
  The page's own routes (`/api/status`, `/api/history`, `/api/insights`, `/api/why`, `/api/cleanup`,
  `/api/settings`) are unredacted and for the page only: other programs never read them.

## Step 1: pick the way

| The dashboard | Way | How |
|---|---|---|
| Prometheus and Grafana | Pull | Scrape `/metrics`, or let node_exporter's textfile collector read `report.prom` |
| Home Assistant on this computer | Pull | A command line sensor that runs `studio_lock report`, or reads `report.json` |
| Glance, Homepage, Uptime Kuma | Pull | Their custom JSON or file widgets reading `report.json`, or polling `/api/report` with the key header |
| A menu bar, Conky, a custom app on this computer | Pull | Run `studio_lock report` every 5 to 30 seconds, or read `report.json` |
| A hosted page, another computer, a phone, anything that can only receive | Push | A small script of the person's that reads `report.json` and posts it, run by the person's own scheduled task |

**Same user.** Studio Lock's folder belongs to the user the agents run as. A reader that runs as someone else (Home
Assistant Core and most collectors run as their own user) can't read the report files and gets an empty `report`
(it says "no board here yet" on standard error). Then either run the reader as that user, or add a scheduled task of
the person's that copies `report.prom` or `report.json` to where the reader looks.

## Pull recipes

Paths below are examples: use the real path to `studio_lock.py` and the ones `report --where` prints.

### Prometheus and Grafana

- **Through node_exporter's textfile collector** (`--collector.textfile.directory=DIR`): node_exporter usually runs
  as its own user and can't read Studio Lock's private folder, so a scheduled task of the person's copies
  `report.prom` into `DIR` every minute (see "Scheduling it" below; a copy needs no script: `cp`, or `copy` on
  Windows). windows_exporter's textfile collector and Telegraf's `file` input with
  `data_format = "prometheus"` read it the same way.
- **Scraping `/metrics`** works while the dashboard runs, with the key as a bearer token, until the next start.
- In Grafana: a bar gauge of `studio_lock_cores_booked` against `studio_lock_cores_budget`, a stat of
  `studio_lock_jobs_waiting`, and an alert on `time() - studio_lock_report_time_seconds > 300` (the computer or the
  service is down).

### Home Assistant on this computer (same user)

```yaml
command_line:
  - sensor:
      name: Studio Lock jobs waiting
      command: "python3 /home/me/studio_lock.py report"
      value_template: "{{ value_json.waiting | count }}"
      json_attributes: [booked, mode, running]
      scan_interval: 30
```

Or `command: "cat /home/me/.studio-lock/report.json"` (the path `report --where` prints), which costs nothing.

### Glance, Homepage and Uptime Kuma

Point their custom JSON or file widget at `report.json` when they run on this computer as the same user. Otherwise
they can poll `/api/report` with the header `x-studio-token: KEY` while the dashboard runs, knowing the key changes at
every start (keep it as above: in a file readable only by the person). When neither fits, push (below) into
something they already read, such as Uptime Kuma's push monitor (its own recipe is below).

## Push, only when a dashboard can't pull

The agent writes a small script in the person's own project that reads `report.json` and posts it, then schedules it
with the operating system's own scheduler. Say it plainly to the person:

- **This is the person's own scheduled task, outside Studio Lock.** Studio Lock never runs it, never knows about it,
  and has no command for it.
- **Ask the person in chat before creating a scheduled task**, even when your tool would approve it by itself. It is
  a change to the person's computer: show the exact files and command, and stop if they say no.
- Keep the script small: one file, standard library only, run with Python's `-I`; the address it posts to as an
  argument; its token in a file beside it, readable only by the person and out of version control; exit 0 when it
  worked; problems on standard error.

### The worked example: a hosted dashboard

This is the pattern B7's own admin board follows, and the one for any hosted dashboard: read `report.json`, POST it
over HTTPS to exactly the address on the command line, refuse redirects and plain HTTP, and read the token from
`studio_lock_push.token` beside the script. Save it in the person's project as `push_studio_lock.py`:

```python
#!/usr/bin/env python3
"""Send Studio Lock's report file to one dashboard over HTTPS: push_studio_lock.py URL REPORT_JSON. Run by the
person's own scheduled task, with python3 -I; exit 0 when the dashboard took it."""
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
    if len(sys.argv) != 3:
        sys.exit("push: usage: push_studio_lock.py https://HOST/PATH /path/to/report.json")
    target, report_file = sys.argv[1], sys.argv[2]
    url = urllib.parse.urlsplit(target)
    if url.scheme != "https" or not url.hostname or url.username or url.password:
        sys.exit("push: the url must be https://HOST/PATH, with no user or password in it")
    with open(os.path.join(HERE, "studio_lock_push.token"), encoding="utf-8") as f:
        token = f.read().strip()
    with open(report_file, "rb") as f:
        body = f.read(4 * 1024 * 1024)
    report = json.loads(body)
    if report.get("schema") != 1:
        sys.exit("push: a report schema this script doesn't know: %r" % report.get("schema"))
    opener = urllib.request.build_opener(NoRedirects, urllib.request.ProxyHandler({}))   # this host, no one else
    req = urllib.request.Request(target, data=body, method="POST", headers={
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

On the dashboard's side, the endpoint should accept only POST with JSON up to about 256 KB, compare the token in
constant time, keep the latest report per `machine.id`, show `time` so old data looks old, and escape every text field.

### Scheduling it (pick the one for the person's system)

Every minute is plenty: the file changes at most every 10 seconds. Use full paths.

- **Linux, a systemd user timer:** `~/.config/systemd/user/studio-lock-push.service` with
  `ExecStart=/usr/bin/python3 -I /home/me/dash/push_studio_lock.py https://admin.example.com/api/studio-lock
  /home/me/.studio-lock/report.json`, a matching `studio-lock-push.timer` with `OnUnitActiveSec=60` and
  `OnBootSec=60`, then `systemctl --user enable --now studio-lock-push.timer`.
- **macOS, a launchd agent:** `~/Library/LaunchAgents/com.example.studio-lock-push.plist` with the same
  `ProgramArguments` and `StartInterval` 60, then `launchctl bootstrap gui/$(id -u) THAT_FILE`.
- **Windows, Task Scheduler** (`pythonw.exe`, so no window opens each minute):

  ```
  schtasks /Create /TN "Studio Lock push" /SC MINUTE /MO 1 /TR "\"C:\Program Files\Python313\pythonw.exe\" -I C:\Users\me\dash\push_studio_lock.py https://admin.example.com/api/studio-lock C:\Users\me\.studio-lock\report.json"
  ```

- **cron** (one line):

  ```
  * * * * * /usr/bin/python3 -I /home/me/dash/push_studio_lock.py https://admin.example.com/api/studio-lock /home/me/.studio-lock/report.json
  ```

To stop it, remove the scheduled task; Studio Lock is not involved either way.

### Uptime Kuma's push monitor

A Push monitor takes a GET to its own URL, with its token in the path: `https://kuma.example.com/api/push/TOKEN`. Keep
the whole URL in a file beside the script, readable only by the person, and schedule the script like the one above.
It reports "down" while the glass is broken or a job has waited over 30 minutes:

```python
#!/usr/bin/env python3
"""Studio Lock to an Uptime Kuma push monitor: kuma_push.py REPORT_JSON (the push URL in kuma_push.url beside it).
Run by the person's own scheduled task, with python3 -I; talks only to that URL's host, with no redirects or proxy."""
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


class NoRedirects(urllib.request.HTTPRedirectHandler):
    def redirect_request(self, req, fp, code, msg, headers, newurl):
        raise urllib.error.HTTPError(req.full_url, code, "redirect refused", headers, fp)


with open(os.path.join(os.path.dirname(os.path.abspath(__file__)), "kuma_push.url"), encoding="utf-8") as f:
    push = f.read().strip()
u = urllib.parse.urlsplit(push)
if u.scheme != "https" or not u.hostname or "/api/push/" not in u.path:
    sys.exit("kuma: the push URL must be https://HOST/api/push/TOKEN")
with open(sys.argv[1], encoding="utf-8") as f:
    s = json.load(f)
longest = max([w.get("minutes") or 0 for w in s.get("waiting", [])] or [0])
bad = s.get("lockdown") or longest > 30
msg = "lockdown" if s.get("lockdown") else "%d running, %d waiting" % (len(s["running"]), len(s["waiting"]))
url = "%s://%s%s?%s" % (u.scheme, u.netloc, u.path, urllib.parse.urlencode({"status": "down" if bad else "up",
                                                                           "msg": msg}))
opener = urllib.request.build_opener(NoRedirects, urllib.request.ProxyHandler({}))
try:
    with opener.open(url, timeout=15) as r:
        sys.exit(0 if r.status == 200 and urllib.parse.urlsplit(r.geturl()).hostname == u.hostname else 1)
except (urllib.error.URLError, OSError) as e:
    sys.exit("kuma: %s" % getattr(e, "reason", e))
```

## The data

**Job names.** Anything in a job name that looks like a secret shows as `***`, and secrets win over readability.
Values go first: the value after a token, key, password, passphrase, session, cookie, signature, one-time code or
auth flag or name, with a space, `=` or `:` between them (`--token X`, `KEY=X`, `$env:DB_PASSWORD = 'X'`,
`setx DB_PASSWORD X`, `"key": "X"`); a quoted value whole (`--password "a b c"`); the password of a tool that takes
one its own way (`mysql -pX`, `sshpass -p X`, `smbclient -Uuser%X`, `lftp -u user,X`, `openssl -k X` or
`-pass pass:X`, `zip -P X`, `7z -pX`, `gh secret set NAME --body X`, `kubectl --from-literal=name=X`,
`ConvertTo-SecureString 'X'`, `[Environment]::SetEnvironmentVariable('DB_PASSWORD','X')`); a JWT, a pasted private
key and a token alone before `@` in an address. Text written with `%XX` is read decoded once more after all that
(`--token%3DX`). Then the name is read in pieces between `/`, `\`, `.`, `:`, `=`, `@` and spaces: a piece of 4 or
more groups joined by `-` (a passphrase, a recovery code, a key in groups, a UUID) is hidden whole, so is one of 2 or
3 groups that looks generated or mixes letters and digits over 16 or more characters, so is a piece with no `-` or
`_` of 16 or more characters that mixes letters and digits, and so is any run of 24 or more letters and digits, or of
32 or more characters of a key split by `/`, `\`, `.` or `-` (a path or a dotted name made of ordinary names stays).
The other pieces stay readable (`/home/u/vault/***`, `tests/test_checkout.py`, `C:\Users\Karim\source\build.ps1`).
Whenever anything in a name was hidden, or a name was cut to its 200 characters, a short tag follows it, like
`deploy --token *** [~kgkqez]`: made from the real name with a private key, it tells two jobs apart without showing
anything. Treat it as part of the name.

Known limits: these still show. A passphrase joined by `_` (`my_correct_horse_battery`); a letters-only piece under
24 characters; three or fewer letters-only words joined by `-`; a short key cut into pieces by `:`, `@` or spaces; a
short password with no flag or name before it (`deploy hunter2hunter`, `Tr0ub4dor&3`); a password given unquoted as
several words (`--password a b c`: only `a` is hidden); a value after a name that holds none of the words above
(`vault kv put secret/x value=X`, `--code X`, `PRIVATE=X`); a version-like word after a model's name
(`claude:hunter2`). Never put a secret in a job name or a command line; pass it in a file or the environment.

### JSON (`report`, `report.json`, `/api/report`)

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

Everything shared outside the person's own dashboard page (`report`, the report files, `/api/report`, `/metrics`) is
the same redacted report: anything in owners, job names, notes and reasons that looks like a secret (a token, a password, a long key) is
replaced by `***`. It never includes the history, `person.key`, a job's output or the dashboard's key. Treat every text
field as untrusted: escape it before putting it in a page.

### An agent that can't reach the board

An agent whose sandbox can't write Studio Lock's folder can't book, and nothing it tries reaches the board. Studio
Lock tells it so at once, never as busy: exit code `77`, `"state": "no_access"` with `--json`, and words naming the
folder, the error and the fix for that agent tool (Codex, Claude Code, Antigravity, Gemini CLI). `status` still shows
the board, read only, and its `--json` has `board_lock`: `state` (`free`, `held`, `stale`, `unnamed`, `unreadable`,
`no_access`, `stuck`), `why`, `pid`, `age_seconds`, `folder` and `can_write`. A lock nobody holds is never busy: when
the lock can't be taken though no live process holds it, the state is `board_stuck` (exit 75, worded without
"busy"). The refused process can't write the history either (its row would go in the folder it can't write), so for a
dashboard the sign is silence: `week.owners.NAME.last_seen` and `last_kind` in the report say when that owner's
agents last reached the board (any row: booked, released, told to wait). A project that says it keeps trying while its `last_seen` stays old is being
refused before it reaches the board.

### Prometheus metrics (`report --format prometheus`, `report.prom`, `/metrics`)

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
| `studio_lock_jobs_asked_once` | | Jobs whose agent asked and hasn't come back (not in the line, holding nobody up) |
| `studio_lock_jobs_paused` | | Jobs the memory guard paused |
| `studio_lock_wait_longest_seconds` | | How long the longest-waiting job has waited |
| `studio_lock_mode` | `mode` (`normal`, `using`, `paused`) | 1 for the current mode, 0 for the others |
| `studio_lock_guard_mode` | `mode` (`auto`, `ask`, `off`) | 1 for the guard's current setting |
| `studio_lock_guard_level` | `level` (`normal`, `tight`, `critical`) | 1 for memory's current level |
| `studio_lock_lockdown` | | 1 while the glass is broken |
| `studio_lock_service_running` | | 1 while the background service runs |
| `studio_lock_device_busy` | `device` | 1 while a job holds it |
| `studio_lock_device_down` | `device` | 1 while it is marked broken |


## Never

- Never write into Studio Lock's folder (`~/.studio-lock`, or `STUDIO_LOCK_HOME`), and never read anything there but
  `report.json` and `report.prom`. The rest is private and changes between versions.
- Never open the dashboard's port to the network (no port forwarding, no `0.0.0.0`, no tunnel). For a remote
  dashboard, push.
- Never print or log the dashboard's key, `person.key` or the dashboard's own token, and never put one in a shared
  config or version control. Where a tool needs the dashboard's key or a token, keep it only in a file readable only
  by the person (`chmod 600`, or an ACL for the user alone on Windows).
- Never point a widget or another program at the page's own routes (`/api/status`, `/api/history`,
  `/api/insights`, `/api/why`, `/api/cleanup`, `/api/settings`: unredacted).
- Never make Studio Lock itself call out or run anything for a dashboard. It has no such command.
- Never create a scheduled task without the person's yes, and never change the mode from a dashboard except through
  `python studio_lock.py mode`, and only if the person asks.

On WSL: Studio Lock's commands go to the Windows side (one board for the computer), so `report --where` prints Windows
paths; read them from WSL under `/mnt/c/...`, or set `STUDIO_LOCK_WSL_FORWARD=0` and run the service inside WSL.
