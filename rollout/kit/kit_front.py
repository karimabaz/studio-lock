# ================================================================ The B7 kit edition: Studio Lock 4 as the kit's file
# This block is not part of Studio Lock 4 itself. rollout/kit/make_kit_file.py puts it, unchanged, just above the
# last lines of studio_lock.py to make the B7 kit's shared file (kit/studio_lock.py, run by every app's launcher on the
# studio PC). Everything above it is Studio Lock 4 exactly as released. It does three things and nothing else:
#   1. Places: the kit keeps its board, history and switch in C:\B7Dev (or STUDIO_DIR and the kit's own variables);
#      Studio Lock 4 is pointed at those same files, so v3 and v4 agents share one board. Its own files (tickets, the
#      person's settings, the audit log) go in C:\B7Dev\studio-lock-4. Only variables nobody set are filled in, and
#      they are taken out of every job's environment again, so a job never inherits them.
#   2. The kit's command line: `--for pc|phone`, `owner using|paused|normal`, `waits`, `version` and the app's name
#      from its launcher (STUDIO_APP) become Studio Lock 4's own words. A Studio Lock 4 command line passes unchanged.
#   3. The rollout's gate: only the apps in KIT_V4_OWNERS get Studio Lock 4's new rules for who starts when; every
#      other app gets exactly the v3 rules. STUDIO_LOCK_V4_OWNERS, when set, wins.
#   4. The kit's v3 habits kept, so v3 and v4 agents agree while both run and a revert is safe: the phone's sheet
#      (phone_lock.json) is written and cleared for every v4 phone booking, a "test" job books the kit's 2 cores, a
#      phone job books 1 core and 1 GB unless it says more, `--for X release` releases a booking of X, `--for X down`
#      and `up` only write it down, `--for phone status` answers for the phone, and each app's wait log
#      (STUDIO_LOCK_LOG) gets its rows in v3's shape, also for a job whose --owner isn't the app's own name.

KIT_EDITION = "B7 kit edition 3"
KIT_NAMED = "STUDIO_LOCK_KIT_NAMED"    # the --owner a job gave that isn't its launcher's app (kit_named_owner)
KIT_V4_OWNERS = "B7 BASE"              # "BASE first". Every chat: "*" (rollout/ROLLOUT.md)
KIT_DIR_DEFAULT = r"C:\B7Dev"
KIT_ADDED = set()                      # the variables this block filled in (taken out of jobs' environments)
KIT_KEEP = []                          # set while a ticket's runner (a Studio Lock, not a job) is started
KIT_PHONE = {"token": None, "need": False, "v3": False}   # the phone sheet this process books with right now
KIT_FORM = {}                          # "res": pc or phone when the command line is the kit's own
KIT_CACHE = {}
TYPES["test"] = (2, 6, False)          # the kit's default for a test job (v3 3.0.2: tests averaged about 2 cores)
_KIT_VALUE_FLAGS = {"--job", "--minutes", "--wait", "--type", "--cpu", "--mem", "--pid", "--hold", "--outcome",
                    "--hours", "--days", "--why", "--url", "--every", "--owner", "--config"}


def kit_places(env=None):
    """{variable: value} for the Studio Lock 4 variables the kit's own variables (or its defaults) decide."""
    env = os.environ if env is None else env
    d = env.get("STUDIO_DIR") or KIT_DIR_DEFAULT
    return {"STUDIO_LOCK_BOARD": env.get("STUDIO_BOARD") or os.path.join(d, "studio_board.json"),
            "STUDIO_LOCK_HISTORY": env.get("STUDIO_HISTORY") or os.path.join(d, "studio_history.jsonl"),
            "STUDIO_LOCK_OWNER_FILE": env.get("STUDIO_OWNER") or os.path.join(d, "studio_owner.json"),
            "STUDIO_LOCK_HOME": os.path.join(d, "studio-lock-4"),
            "STUDIO_LOCK_OWNER": env.get("STUDIO_APP") or "B7 BASE",
            "STUDIO_LOCK_V4_OWNERS": KIT_V4_OWNERS,
            # the kit counts physical cores (half of what Windows reports); both must see one budget
            "STUDIO_LOCK_CORES": env.get("STUDIO_CORES") or str(max(1, (os.cpu_count() or 2) // 2)),
            "STUDIO_LOCK_MEMORY_GB": env.get("STUDIO_MEM_GB") or "",
            "STUDIO_LOCK_FAKE_LIVE": env.get("STUDIO_FAKE_LIVE") or ""}   # the kit's tests (counts only in tests)


def kit_config(env=None):
    """The config Studio Lock 4 gets on the studio PC: the kit's share for Karim (4 cores, 16 GB), the kit's two
    older sheets (v2's whole-PC sheet and the phone's), the machine's name, and no detection (nothing new to wait for
    in the first days)."""
    env = os.environ if env is None else env
    d = env.get("STUDIO_DIR") or KIT_DIR_DEFAULT
    return {"auto_detect": False,
            "machine": {"name": "Studio PC", "keep_cores": int(env.get("STUDIO_OWNER_CORES") or 4),
                        "keep_memory_gb": float(env.get("STUDIO_OWNER_MEM_GB") or 16)},
            "legacy_pc_sheet": env.get("STUDIO_LOCK") or os.path.join(d, "studio_lock.json"),
            "resources": {"phone": {"note": "The test phone (the kit's --for phone).",
                                    "legacy_sheet": env.get("PHONE_LOCK") or os.path.join(d, "phone_lock.json")}}}


def kit_defaults():
    """Fill in only what nobody set, and write the kit's config once if there is none yet."""
    places = kit_places()
    told = os.environ.get("STUDIO_LOCK_KIT_ADDED", "").split(",")     # filled in by this block in a process that
    KIT_ADDED.update(k for k in told if k in places and os.environ.get(k))   # started this one (a restart)
    for k, v in places.items():
        if v and not os.environ.get(k):
            os.environ[k] = v
            KIT_ADDED.add(k)
    os.environ["STUDIO_LOCK_KIT_ADDED"] = ",".join(sorted(KIT_ADDED))
    cp = config_path()
    if not os.path.exists(cp):
        try:
            os.makedirs(os.path.dirname(cp) or ".", exist_ok=True)
            tmp = "%s.kit.%d" % (cp, os.getpid())
            with open(tmp, "w", encoding="utf-8") as f:
                json.dump(kit_config(), f, indent=1)
            try:
                os.link(tmp, cp)                        # only if still missing: never over one written meanwhile
            except OSError:
                if not os.path.exists(cp):
                    os.replace(tmp, cp)
            finally:
                if os.path.exists(tmp):
                    os.remove(tmp)
        except OSError:
            pass                                        # Studio Lock 4's own defaults still work


def kit_argv(argv):
    """The kit's command line in Studio Lock 4's words. A Studio Lock 4 command line comes back unchanged."""
    argv = list(argv)
    cut = argv.index("--") if "--" in argv else len(argv)
    head, tail, res = [], argv[cut:], None
    i = 0
    while i < cut:
        a = argv[i]
        if a == "--for" and i + 1 < cut:
            res, i = argv[i + 1], i + 2
            continue
        if a.startswith("--for="):
            res, i = a.split("=", 1)[1], i + 1
            continue
        head.append(a)
        i += 1
    cmd, at = subcommand(head)
    if cmd is None:
        return head + tail
    if cmd == "owner":                                  # Karim's switch (loosening it is still the person's alone)
        head[at] = "mode"
    elif cmd == "waits":
        head[at] = "history"
    elif cmd == "version":
        head[at:at + 1] = ["--version"]
    elif cmd == "report" and any(x.split("=")[0] in ("--url", "--every") for x in head):
        raise SystemExit("studio_lock: Studio Lock 4 never sends anything over the network, so `report --url` and "
                         "`--every` are gone; `report` prints the status as JSON for anything that wants it")
    elif cmd in ("down", "up") and not _kit_positionals(head, at):
        head.insert(at + 1, res or "pc")                # (kit_main writes these down only, as v3 did)
    elif cmd in ("run", "claim") and res == "phone":
        head.insert(at + 1, "phone")
        for flag in ("--cpu", "--mem"):                 # v3's phone sheet booked none of the PC: a little here
            if not any(x == flag or x.startswith(flag + "=") for x in head):
                head += [flag, "1"]
    if cmd in ("run", "claim"):                         # v3 took --cpu 0; Studio Lock 4 books at least 1 core
        head = ["1" if j > 0 and head[j - 1] == "--cpu" and x == "0" else "--cpu=1" if x == "--cpu=0" else x
                for j, x in enumerate(head)]
    if cmd == "run" and not tail:                       # the kit also took the command without "--"
        j = at + 1
        while j < len(head):
            if head[j] in _KIT_VALUE_FLAGS:
                j += 2
            elif head[j].startswith("-") or head[j] == "phone" and j == at + 1:
                j += 1
            else:
                head, tail = head[:j], ["--"] + head[j:]
                break
    return head + tail


def _kit_strip_for(argv):
    """The command line before any "--", without the kit's --for."""
    head, out, skip = (argv[:argv.index("--")] if "--" in argv else argv), [], False
    for a in head:
        if skip:
            skip = False
        elif a == "--for":
            skip = True
        elif not a.startswith("--for="):
            out.append(a)
    return out


def kit_for(argv):
    """The kit's --for (pc or phone), or None."""
    head = argv[:argv.index("--")] if "--" in argv else argv
    for i, a in enumerate(head):
        if a == "--for" and i + 1 < len(head):
            return head[i + 1]
        if a.startswith("--for="):
            return a.split("=", 1)[1]
    return None


def _kit_positionals(head, at):
    """The words after the subcommand that are neither options nor an option's value."""
    out, j = [], at + 1
    while j < len(head):
        if head[j] in _KIT_VALUE_FLAGS:
            j += 2
            continue
        if not head[j].startswith("-"):
            out.append(head[j])
        j += 1
    return out


_v4_job_env = job_env


def job_env(token=None, width=None, cache=None):
    """Studio Lock 4's job environment, without the places this block filled in (a job never inherits them). A
    ticket's runner is Studio Lock itself: it keeps them (and its compiled copy stays in Studio Lock 4's folder).
    `cache`: the sandbox's moved cache folders, passed on as Studio Lock 4 takes them."""
    env = _v4_job_env(token, width, cache=cache)
    if KIT_KEEP:
        return env
    for k in list(KIT_ADDED) + ["STUDIO_LOCK_KIT_ADDED", KIT_NAMED]:
        env.pop(k, None)
    return env


_v4_spawn_runner = spawn_runner


def spawn_runner(t, command):
    KIT_KEEP.append(1)
    try:
        return _v4_spawn_runner(t, command)
    finally:
        KIT_KEEP.pop()


# ---------------------------------------------------------------- the phone's sheet, as v3 keeps it

def kit_phone_sheet(cfg=None):
    """The phone's sheet (the kit's phone_lock.json), or None."""
    if "phone" not in KIT_CACHE or cfg is not None:
        try:
            cfg = cfg or load_config(config_path())
            KIT_CACHE["phone"] = ((cfg.get("resources") or {}).get("phone") or {}).get("legacy_sheet")
        except (SystemExit, Exception):
            KIT_CACHE["phone"] = None
    return KIT_CACHE["phone"]


def _kit_sheet(p):
    try:
        with open(p, encoding="utf-8") as f:
            s = json.load(f)
        return s if isinstance(s, dict) else {"unreadable": True}
    except FileNotFoundError:
        return None
    except (OSError, ValueError):
        return {"unreadable": True}


def _kit_put_sheet(p, s, replace=False):
    """Write the sheet whole (it never exists half-written). Without replace, only if there is none: v3's place."""
    tmp = "%s.v4.%d.%s" % (p, os.getpid(), uuid.uuid4().hex[:6])
    try:
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(s, f)
        if replace:
            replace_retry(tmp, p)
        elif IS_WIN:
            os.rename(tmp, p)                           # FileExistsError if there is a sheet
        else:
            os.link(tmp, p)
        return True
    except OSError:
        return False
    finally:
        if os.path.exists(tmp):
            _remove_quiet(tmp)


def _kit_drop_sheet(p, expect):
    """Remove the sheet only if it is still the one judged: moved aside first, compared, then removed, or put back
    (v3's clear_stale)."""
    aside = "%s.stale.%d" % (p, os.getpid())
    try:
        os.rename(p, aside)
    except OSError:
        return False
    if _kit_sheet(aside) == expect:
        _remove_quiet(aside)
        return True
    try:
        if IS_WIN:
            os.rename(aside, p)
        else:
            os.link(aside, p)
    except OSError:
        pass                                            # a new sheet took its place meanwhile: that one stands
    finally:
        if os.path.exists(aside):
            _remove_quiet(aside)
    return False


def _kit_v3_stale(s):
    """v3's stale_reason: its process is gone, or it is an hour past its estimate. Never a sheet being written."""
    if not isinstance(s, dict) or s.get("unreadable"):
        return False
    if not pid_alive(s.get("pid")):
        return True
    held = minutes_since(s.get("started"))
    try:
        return held is not None and held > float(s.get("expected_minutes") or 0) + 60
    except (TypeError, ValueError):
        return False


def _kit_sheet_hold(s, b):
    """The board's booking a Studio Lock 4 sheet belongs to (same id and same token), or None."""
    if not isinstance(s, dict) or not s.get("v4_hold"):
        return None
    return next((h for h in b["holds"] if h.get("id") == s["v4_hold"] and h.get("phone_sheet") == s.get("v4_token")),
                None)


def kit_sheet_tidy(b, p=None):
    """Drop a Studio Lock 4 sheet whose booking is gone, or whose booker stopped halfway (2 minutes, no booking)."""
    p = p or kit_phone_sheet()
    s = _kit_sheet(p) if p else None
    if isinstance(s, dict) and s.get("v4_token") and (
            s.get("v4_hold") and _kit_sheet_hold(s, b) is None or
            not s.get("v4_hold") and (minutes_since(s.get("started")) or 0) > 2):
        _kit_drop_sheet(p, s)


_v4_legacy_sheet = legacy_sheet


def legacy_sheet(p, mirror_ok=False):
    """Studio Lock 4's reading of an older sheet, for the phone's: free only if it is the sheet this process holds
    while it books, or a Studio Lock 4 sheet whose booking is on the board (the board says who holds it). Any other
    sheet that v3 wouldn't call stale holds the phone, even one that vanished a moment ago (a phone booking needs the
    sheet in hand: see try_book)."""
    if p != kit_phone_sheet():
        return _v4_legacy_sheet(p, mirror_ok)
    s = _kit_sheet(p)
    if isinstance(s, dict) and s.get("v4_token"):
        if s["v4_token"] == KIT_PHONE["token"]:
            return None
        try:
            if _kit_sheet_hold(s, load_board()):
                return None
        except BoardError:
            pass
    why = _v4_legacy_sheet(p, mirror_ok)
    if why is None and KIT_PHONE["need"] and not KIT_PHONE["token"]:
        return "the phone's sign-out sheet is changing hands"
    return why


_v4_mode_now = mode_now


def mode_now():
    """The person's switch; a v3 phone job (see try_book) never looked at it, so it doesn't here either."""
    return {"mode": "normal", "set": None, "until": None} if KIT_PHONE["v3"] else _v4_mode_now()


_v4_try_book = try_book


def try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, *a, **k):
    """Studio Lock 4's booking, plus the phone's sheet for a phone booking. The sheet is taken first, exclusively (a
    stale one is cleared the v3 way and taken again), and the booking is made only with the sheet in hand; the sheet
    then carries the booking's id and the booking the sheet's token. A phone-only booking by an app still on the v3
    rules books none of the PC and skips the room check and the switch, as v3's phone sheet did."""
    p = kit_phone_sheet(cfg) if "phone" in (names or []) else None
    if not p:
        ok, got = _v4_try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, *a, **k)
        if ok and via == "claim":
            kit_remember(got.get("id"))
        return ok, got
    v3_phone = list(names) == ["phone"] and not v4_owner(owner)
    if v3_phone:
        c = dict(c, cpu=0, mem_gb=0.0, gpu=False)
    token = secrets.token_hex(8)
    sheet = {"app": owner, "kind": os.environ.get("STUDIO_KIND", "professional"), "game": owner, "job": job,
             "task_type": task_type, "by": os.environ.get("STUDIO_LOCK_BY", "builder"), "started": iso(),
             "expected_minutes": minutes, "pid": pid, "machine": socket.gethostname(), "commit": None,
             "v4_token": token, "v4_hold": None}
    mine = _kit_put_sheet(p, sheet)
    if not mine:
        cur = _kit_sheet(p)
        try:
            board = load_board()
        except BoardError:
            board = None
        live = _kit_sheet_hold(cur, board) if board is not None else True
        if live not in (None, True) and hold_stale(live):
            live = None                                 # its booking's process is gone too: cleared next
        if cur is not None and _kit_v3_stale(cur) and live is None and _kit_drop_sheet(p, cur):
            log_event("stale_cleared", owner=cur.get("app") or cur.get("game"), job=cur.get("job"),
                      resource="phone", why="its sheet's process is gone or it is an hour past its estimate")
            mine = _kit_put_sheet(p, sheet)
    KIT_PHONE.update(token=token if mine else None, need=True, v3=v3_phone)
    try:
        ok, got = _v4_try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, *a, **k)
    except BaseException:
        if mine:
            _kit_drop_sheet(p, sheet)
        raise
    finally:
        KIT_PHONE.update(token=None, need=False, v3=False)
    if not ok:
        if mine:
            _kit_drop_sheet(p, sheet)
        return ok, got
    tied = False
    if mine:
        try:
            with BoardLock(wait=10):
                b = load_board()
                for h in b["holds"]:
                    if h.get("id") == got.get("id"):
                        h["phone_sheet"] = token
                        tied = True
                if tied:
                    save_board(b)
        except BoardError:
            tied = False
    if tied and _kit_sheet(p) == sheet and _kit_put_sheet(p, dict(sheet, v4_hold=got.get("id")), replace=True):
        got["phone_sheet"] = token
        return ok, got
    # Fail closed: a booking whose sheet isn't ours, or that couldn't be tied to it, is given back at once (a later
    # tidy would otherwise drop the sheet while the booking lives, and a v3 agent could take the phone).
    release(owner, got.get("id"), outcome="stopped", quiet=True, extra={"why": "kit_phone_sheet", "learn": False})
    if mine and _kit_sheet(p) == sheet:
        _kit_drop_sheet(p, sheet)
    return False, "the phone's sign-out sheet is changing hands"


_v4_tidy = tidy


def tidy(b, activity=False):
    _v4_tidy(b, activity)
    try:
        kit_sheet_tidy(b)
    except Exception as e:                              # the sheet never breaks a booking
        log_event("kit_sheet_skipped", why="%s: %s" % (type(e).__name__, e))


def kit_my_holds():
    """v3's list of this app's claims (STUDIO_MY_HOLDS, or BASE's own beside the shared file)."""
    return os.environ.get("STUDIO_MY_HOLDS") or (
        os.path.join(os.path.dirname(SCRIPT_FILE), ".studio_lock_holds.json")
        if os.environ.get("STUDIO_APP") in (None, "", "B7 BASE") else None)


def kit_remember(hold_id, add=True):
    """v3's remember_hold: Studio Lock 4's claims go on the app's own list too, so after a revert v3's plain
    `--for pc release` still finds them."""
    p = kit_my_holds()
    if not p or not hold_id:
        return
    try:
        with open(p, encoding="utf-8") as f:
            mine = json.load(f)
        mine = [x for x in mine if isinstance(x, str)] if isinstance(mine, list) else []
    except (OSError, ValueError):
        mine = []
    mine = [h for h in mine if h != hold_id] + ([hold_id] if add else [])
    try:
        with open(p, "w", encoding="utf-8") as f:
            json.dump(mine[-20:], f)
    except OSError:
        pass


# ---------------------------------------------------------------- each app's wait log, in v3's shape

KIT_LOGGED = ("busy", "claimed", "released", "stale_cleared", "down", "up")
KIT_CAUSES = (("Karim paused", "paused"), ("Karim is using", "person_using"), ("held whole by", "v2_whole_hold"),
              ("a v2 app just took", "v2_whole_hold"), ("not enough room", "no_room_booked"),
              ("the graphics slot", "gpu_slot"), ("a heavy graphics program", "gpu_outside"),
              ("the graphics chip is busy", "gpu_busy_outside"), ("the PC is busy right now", "live_cpu"),
              ("too little free memory", "live_memory"), ("waiting behind", "fair_turn"),
              # Studio Lock 4's words for the same reasons v3 had a code for
              ("the person at this computer paused", "paused"), ("the person at this computer is using",
                                                                  "person_using"),
              ("the whole computer is held by", "v2_whole_hold"), ("the graphics card is taken", "gpu_slot"),
              ("the graphics card is busy outside", "gpu_busy_outside"),
              ("the computer is busy right now", "live_cpu"), ("waiting for memory", "live_memory"))


def kit_wait_log():
    """This app's wait log: what its launcher set, or BASE's own (beside the shared file), as v3 kept it."""
    if os.environ.get("STUDIO_LOCK_LOG"):
        return os.environ["STUDIO_LOCK_LOG"]
    if os.environ.get("STUDIO_APP") in (None, "", "B7 BASE"):
        return os.path.join(os.path.dirname(SCRIPT_FILE), ".cache", "log-wt", "docs", "metrics", "waits.jsonl")
    return None


def kit_commit():
    if "commit" not in KIT_CACHE:
        try:
            KIT_CACHE["commit"] = subprocess.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                                                 text=True, timeout=10).stdout.strip() or None
        except (OSError, subprocess.TimeoutExpired):
            KIT_CACHE["commit"] = None
    return KIT_CACHE["commit"]


def kit_fields(kind, row):
    """v3's fields for a row of this app's: task_type, machine, app_kind, by, and the commit for a claim or release."""
    out = {"machine": socket.gethostname()}
    if row.get("type") and not row.get("task_type"):
        out["task_type"] = row["type"]
    if row.get("owner") == os.environ.get("STUDIO_LOCK_OWNER"):
        out.update(app_kind=os.environ.get("STUDIO_KIND", "professional"), by=os.environ.get("STUDIO_LOCK_BY",
                                                                                             "builder"))
        if kind in ("claimed", "released"):
            out["commit"] = kit_commit()
    return out


def kit_row(kind, row):
    """One of this app's rows in v3's wait-log shape."""
    app = os.environ.get("STUDIO_LOCK_OWNER") or row.get("owner")
    out = {"time": iso(), "app": app, "app_kind": os.environ.get("STUDIO_KIND", "professional"),
           "machine": socket.gethostname(), "resource": row.get("resource") or "pc", "kind": kind,
           "job": row.get("job"), "by": os.environ.get("STUDIO_LOCK_BY", "builder"), "v": 4}
    out.update({x: v for x, v in row.items() if x not in ("owner", "type", "resources", "host", "app", "resource",
                                                           "job", "time", "kind")})
    if row.get("type"):
        out["task_type"] = row["type"]
    if kind in ("busy", "claimed", "released") and row.get("owner") not in (None, app):
        out["named_owner"] = row["owner"]               # the job gave another name than its app's (kit_named_owner)
    if kind == "busy":
        why = str(row.get("why") or "")
        out["cause"] = next((c for w, c in KIT_CAUSES if why.startswith(w)), "board_busy" if "board" in why else
                            "other")
        if out["resource"] == "phone":                  # v3: who held the phone
            s = _kit_sheet(kit_phone_sheet()) if kit_phone_sheet() else None
            out["holder"] = (s or {}).get("app") or (s or {}).get("game")
    if kind in ("claimed", "released"):
        out["commit"] = kit_commit()
        if kind == "claimed" and not out.get("cmd_key"):
            try:
                h = next((h for h in load_board()["holds"] if h.get("id") == row.get("hold")), {})
                out["cmd_key"] = h.get("cmd_key")
            except BoardError:
                out["cmd_key"] = None
    if kind == "stale_cleared":
        out["holder"] = row.get("owner")
    return out


_v4_log_event = log_event


def log_event(kind, **row):
    """Studio Lock 4's history row with v3's fields where known (a phone job's says resource "phone"), and this
    app's own rows in its wait log."""
    if isinstance(row.get("resources"), list) and "phone" in row["resources"]:
        row.setdefault("resource", "phone")
    if kind in KIT_LOGGED:
        try:
            row = dict(kit_fields(kind, row), **row)
        except Exception:
            pass
    _v4_log_event(kind, **row)
    if kind not in KIT_LOGGED or kind not in ("stale_cleared", "down", "up") and \
            row.get("owner") not in (os.environ.get("STUDIO_LOCK_OWNER"), os.environ.get(KIT_NAMED) or None):
        return
    try:
        p = kit_wait_log()
        if p:
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(kit_row(kind, row)) + "\n")
    except (OSError, TypeError, ValueError):
        pass


_v4_say = say


def say(text, **data):
    """Studio Lock 4's line for the agent; a kit agent's release hint in the kit's own words (an app's name with
    spaces would break `release --owner NAME`)."""
    if KIT_FORM.get("res"):
        text = re.sub(r"`release --owner .+? --hold ([0-9a-f]+)`",
                      lambda m: "`--for %s release --hold %s`" % (KIT_FORM["res"], m.group(1)), text)
    return _v4_say(text, **data)


# ---------------------------------------------------------------- the kit's own commands, as v3 meant them

def kit_down_up(cmd, res, why):
    """`--for X down --why ...` and `up`: written down (history and wait log), as v3 did; nothing is held back."""
    app = os.environ.get("STUDIO_LOCK_OWNER")
    if cmd == "down":
        log_event("down", owner=app, resource=res, why=why)
        print("studio_lock (%s): logged as down: %s. Down counts as busy: do ready work, and say it once at the top "
              "of your report if only Karim can fix it. Run \"up\" when it works again." % (res, why))
        return 0
    last = None
    for r in read_history(days=30):
        if r.get("resource") == res and r.get("kind") in ("down", "up") and (r.get("app") or r.get("owner")) == app:
            last = r
    mins = minutes_since(last.get("time")) if last and last.get("kind") == "down" else None
    log_event("up", owner=app, resource=res, down_minutes=round(mins, 1) if mins is not None else None)
    print("studio_lock (%s): logged as working again%s" % (res, "" if mins is None else
                                                            " after %.0f minutes down" % mins))
    return 0


def kit_phone_status():
    """`--for phone status`: free (exit 0) or busy and why (exit 1), as v3 answered for the phone."""
    try:
        cfg = load_config(config_path())
        b = load_board()
        kit_sheet_tidy(b)                               # a half-written or ended Studio Lock 4 sheet first
    except BoardError as e:
        print("studio_lock (phone): busy, %s" % e)
        return 1
    held = [h for h in b["holds"] if "phone" in (h.get("resources") or []) and not hold_stale(h)]
    if held:
        h = held[0]
        why = "held by %s for %r since %s" % (h.get("owner"), h.get("job"), h.get("started"))
    else:
        why = legacy_holders(cfg, ["phone"])
    if not why and (b.get("down") or {}).get("phone"):
        why = "marked down: %s" % ((b["down"]["phone"] or {}).get("why") if isinstance(b["down"]["phone"], dict)
                                   else b["down"]["phone"])
    print("studio_lock (phone): %s" % ("free" if not why else "busy, " + why))
    return 0 if not why else 1


def kit_release(argv, res):
    """`--for X release` without --hold: this app's newest claim of X (pc: one that doesn't name the phone), like
    v3's list of the app's claims. Never a job Studio Lock runs (its run releases it). With no claim of the phone on
    the board, a phone sheet of this app's is released the v3 way. None: done here (said what happened)."""
    head = argv[:argv.index("--")] if "--" in argv else argv
    if any(x in ("--hold", "--all", "--owner") or x.startswith(("--hold=", "--owner=")) for x in head):
        return argv
    owner = os.environ.get("STUDIO_LOCK_OWNER")
    try:
        b = load_board()
    except BoardError:
        return argv
    mine = [h for h in b["holds"] if h.get("owner") == owner and h.get("via") == "claim" and
            ("phone" in (h.get("resources") or [])) == (res == "phone")]
    pick = sorted(mine, key=lambda h: str(h.get("started")))[-1:]
    if pick:
        at = subcommand(argv)[1]
        KIT_FORM["released"] = pick[0]["id"]
        return argv[:at + 1] + ["--hold", pick[0]["id"]] + argv[at + 1:]
    p = kit_phone_sheet() if res == "phone" else None
    s = _kit_sheet(p) if p else None
    if isinstance(s, dict) and (s.get("app") or s.get("game")) == owner and not s.get("v4_token") and \
            _kit_drop_sheet(p, s):                      # a sheet v3 wrote for this app (never a v4 one, booked or not)
        log_event("released", owner=owner, job=s.get("job"), resource="phone", type=s.get("task_type"),
                  outcome="ok", expected_minutes=s.get("expected_minutes"),
                  held_minutes=round(minutes_since(s.get("started")) or 0, 1))
        print("studio_lock: released")
        return None
    print("studio_lock (%s): no claim by %s on the board; nothing to release" % (res, owner))
    return None


_v4_revert_check = revert_check


def revert_check():
    """Studio Lock 4's revert-check, plus its own switch file. Studio Lock 3 never reads mode.json (it reads the
    kit's studio_owner.json, which Studio Lock 4 writes too), so a "using" or "paused" left there changes nothing on
    Studio Lock 3, but it would come back with the next Studio Lock 4 (the stricter of the two files counts)."""
    import contextlib
    import io
    buf = io.StringIO()
    with contextlib.redirect_stdout(buf):
        code = _v4_revert_check()
    m = _read_mode(path("mode.json"))
    if m.get("mode") == "normal":
        print(buf.getvalue(), end="")
        return code
    lines = [x for x in buf.getvalue().splitlines() if x.startswith("  - ")]
    print("studio_lock: before swapping back to Studio Lock 3:")
    for x in lines + ["  - Studio Lock 4's own switch file (%s) says %s. Studio Lock 3 never reads it, so nothing "
                      "changes at the swap; before Studio Lock 4 comes back, copy the kit's switch file (%s, the "
                      "person's latest choice) over it" % (path("mode.json"), m.get("mode"), owner_file())]:
        print(x)
    return 1


# The measurement study (Karim, Dec 18): admission and scheduling stay as they are until the study ends, so on this
# install the AI Intake Form's routing starts off and goes back to Studio Lock 4's default (on) by itself on
# KIT_INTAKE_STUDY_ENDS (this computer's local date); nobody has to run a command. The person's own choice wins over
# the date either way: their signed `studio_lock intake-routing on|off`, or "intake_routing" in their private config.
# The shared config (agents can write it) never turns routing on during the study.
KIT_INTAKE_STUDY_ENDS = datetime.date(2027, 1, 1)
_KIT_PRIVATE_INTAKE = {}
_v4_intake_routing_on = intake_routing_on


def kit_intake_study(today=None):
    """True until the study's end date (local), then False for good."""
    return (today or now().date()) < KIT_INTAKE_STUDY_ENDS


def kit_person_intake(cfg=None, pr=None):
    """The person's own choice about the Intake's routing: True (on), False (off), or None (they made none)."""
    try:
        v = ((pr or load_priorities())["data"].get("settings") or {}).get("intake_routing")
        if v in ("on", "off"):
            return v == "on"
    except Exception:
        pass
    if cfg is not None and cfg.get("intake_routing") is False:
        return False
    try:                                                # their private config, read as written (never the shared one)
        pp = private_config_path() if private_ready() else None
        st = os.stat(pp) if pp and os.path.isfile(pp) else None
        key = (pp, st.st_mtime_ns, st.st_size) if st else None
    except Exception:
        key = None
    if key is None:
        return None
    if _KIT_PRIVATE_INTAKE.get("key") != key:
        try:
            got = raw_config(key[0]).get("intake_routing")
        except (SystemExit, Exception):
            got = None
        _KIT_PRIVATE_INTAKE.update(key=key, v=got if isinstance(got, bool) else None)
    return _KIT_PRIVATE_INTAKE.get("v")


def intake_routing_on(cfg=None, pr=None):
    """Studio Lock 4's answer, except that while the study runs and the person made no choice, routing is off."""
    person = kit_person_intake(cfg, pr)
    if person is not None:
        return person
    if kit_intake_study():
        return False
    return _v4_intake_routing_on(cfg, pr)


def kit_named_owner(argv, cmd):
    """A job started through an app's launcher (STUDIO_APP) that names another --owner: its rows go to that app's wait
    log all the same (they were missing there), with the name it gave beside the app's, and one short line says so.
    The job itself runs exactly as it was asked to. The name is noted for the job's ticket runner too, never for the
    job."""
    try:
        app, named = os.environ.get("STUDIO_APP"), option(argv[:argv.index("--")] if "--" in argv else argv, "--owner")
        if cmd not in ("run", "start", "claim", "release") or not app or not named or named in (
                app, os.environ.get("STUDIO_LOCK_OWNER")):
            if cmd in ("run", "start", "claim", "release"):
                os.environ.pop(KIT_NAMED, None)
            return
        told, os.environ[KIT_NAMED] = os.environ.get(KIT_NAMED) == named, named
        if cmd != "release" and not told:
            print("studio_lock: this job says --owner %s, but %s started it, so it is in %s's wait log too." % (
                clean_label(named), clean_label(app), clean_label(app)), file=sys.stderr, flush=True)
    except Exception:                                   # a note never stops a job
        pass


def kit_main(original):
    """Run Studio Lock 4 on the kit's command line. A restart onto a changed file keeps the kit's own words, so a
    revert to the kit's v3 file is never handed a command line only Studio Lock 4 knows."""
    safe_output()                                       # a folder name cp1252 can't show never crashes a line
    kit_defaults()
    res = kit_for(original)
    if res is not None and res not in ("pc", "phone"):  # v3's own answer to an unknown --for
        print("usage: studio_lock.py [-h] [--for {phone,pc}] ...\nstudio_lock.py: error: argument --for: invalid "
              "choice: %r (choose from 'phone', 'pc')" % res, file=sys.stderr)
        return 2
    argv = kit_argv(original)
    cmd = subcommand(argv)[0]
    kit_form = res is not None or "--owner" not in argv
    if kit_form:
        KIT_FORM["res"] = res or "pc"
    kit_named_owner(argv, cmd)
    plain = _kit_strip_for(original)
    if cmd in ("down", "up") and not _kit_positionals(plain, subcommand(plain)[1] or 0) and (
            cmd == "up" or option(argv, "--why")):
        return kit_down_up(cmd, res or "pc", option(argv, "--why") or "")
    if cmd == "status" and res == "phone":
        return kit_phone_status()
    if cmd == "release" and kit_form:
        argv = kit_release(argv, res or "pc")
        if argv is None:
            return 0
        if KIT_FORM.get("released"):
            kit_remember(KIT_FORM["released"], add=False)
    if "--version" in (argv[:argv.index("--")] if "--" in argv else argv):
        print("Studio Lock %s (%s), shared file %s, for %s" % (__version__, KIT_EDITION, SCRIPT_FILE,
                                                               os.environ.get("STUDIO_LOCK_OWNER")))
        return 0
    lean_start(original)
    restartable(original)
    oa = getattr(sys, "orig_argv", None)                # Studio Lock 4 reads the interpreter's own flags (-I) off
    if oa and len(oa) > len(original):                  # the front of this, so it must end with what main() reads
        sys.orig_argv = oa[:len(oa) - len(original)] + argv
    sys.argv[1:] = argv
    return main_quiet_pipe()


