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
#      (STUDIO_LOCK_LOG) gets its rows in v3's shape.

KIT_EDITION = "B7 kit edition 2"
KIT_V4_OWNERS = "B7 BASE"              # "BASE first". Every chat: "*" (rollout/ROLLOUT.md)
KIT_DIR_DEFAULT = r"C:\B7Dev"
KIT_ADDED = set()                      # the variables this block filled in (taken out of jobs' environments)
KIT_KEEP = []                          # set while a ticket's runner (a Studio Lock, not a job) is started
KIT_PHONE = {"token": None}            # the phone sheet this process is booking with right now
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


def job_env(token=None, width=None):
    """Studio Lock 4's job environment, without the places this block filled in (a job never inherits them). A
    ticket's runner is Studio Lock itself: it keeps them (and its compiled copy stays in Studio Lock 4's folder)."""
    env = _v4_job_env(token, width)
    if KIT_KEEP:
        return env
    for k in list(KIT_ADDED) + ["STUDIO_LOCK_KIT_ADDED"]:
        env.pop(k, None)
    return env


_v4_spawn_runner = spawn_runner


def spawn_runner(t, command):
    KIT_KEEP.append(1)
    try:
        return _v4_spawn_runner(t, command)
    finally:
        KIT_KEEP.pop()


class _KitSubprocess(object):
    """The subprocess module, except that `call` without env= starting a job (not a Studio Lock) gives it job_env().
    Studio Lock 4's fail-open paths ("ran unbooked") start the job that way; once Studio Lock 4 passes env= there
    itself (rollout/core-patches/unbooked-job-env.patch), this changes nothing."""
    def __getattr__(self, name):
        return getattr(_KIT_SUBPROCESS, name)

    def call(self, args, *a, **k):
        if "env" not in k and not (isinstance(args, (list, tuple)) and SELF_BOOT in args):
            k["env"] = job_env()
        return _KIT_SUBPROCESS.call(args, *a, **k)


_KIT_SUBPROCESS = subprocess
subprocess = _KitSubprocess()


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
        _remove_quiet(tmp) if os.path.exists(tmp) else None


def _kit_drop_sheet(p, expect):
    """Remove the sheet only if it is still the one expected (moved aside first, as v3 clears a stale one)."""
    aside = "%s.v4gone.%d" % (p, os.getpid())
    try:
        os.rename(p, aside)
    except OSError:
        return False
    if _kit_sheet(aside) == expect:
        _remove_quiet(aside)
        return True
    try:
        _kit_put_sheet(p, _kit_sheet(aside) or {})     # someone else's after all: put it back
    finally:
        _remove_quiet(aside)
    return False


_v4_legacy_sheet = legacy_sheet


def legacy_sheet(p, mirror_ok=False):
    """Studio Lock 4's reading of an older sheet, except a phone sheet written for a Studio Lock 4 booking: the one
    this process is booking with right now, or one whose booking is on the board (the board says who holds it)."""
    s = _kit_sheet(p) if p == kit_phone_sheet() else None
    if isinstance(s, dict) and s.get("v4_token"):
        if s["v4_token"] == KIT_PHONE["token"]:
            return None
        try:
            if s.get("v4_hold") and s["v4_hold"] in {h.get("id") for h in load_board()["holds"]}:
                return None
        except BoardError:
            pass
    return _v4_legacy_sheet(p, mirror_ok)


_v4_try_book = try_book


def try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, *a, **k):
    """Studio Lock 4's booking, plus the phone's sheet for a phone booking: taken first (only one booker of either
    version gets it), kept for the booking with its id, removed again if the booking didn't happen."""
    p = kit_phone_sheet(cfg) if "phone" in (names or []) else None
    if not p:
        return _v4_try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, *a, **k)
    token = secrets.token_hex(8)
    sheet = {"app": owner, "kind": os.environ.get("STUDIO_KIND", "professional"), "game": owner, "job": job,
             "task_type": task_type, "by": os.environ.get("STUDIO_LOCK_BY", "builder"), "started": iso(),
             "expected_minutes": minutes, "pid": pid, "machine": socket.gethostname(), "commit": None,
             "v4_token": token, "v4_hold": None}
    mine = _kit_put_sheet(p, sheet)
    KIT_PHONE["token"] = token if mine else None
    try:
        ok, got = _v4_try_book(cfg, owner, job, minutes, pid, task_type, names, c, via, *a, **k)
    except BaseException:
        if mine:
            _kit_drop_sheet(p, sheet)
        raise
    finally:
        KIT_PHONE["token"] = None
    if not ok:
        if mine:
            _kit_drop_sheet(p, sheet)
        return ok, got
    booked = dict(sheet, v4_hold=got.get("id"))
    now_s = _kit_sheet(p)
    if mine and now_s == sheet or not mine and (now_s is None or not now_s.get("unreadable") and
                                                _v4_legacy_sheet(p) is None):
        _kit_put_sheet(p, booked, replace=True)         # ours, or a stale one Studio Lock 4 booked past
    return ok, got


_v4_tidy = tidy


def tidy(b, activity=False):
    _v4_tidy(b, activity)
    try:
        p = kit_phone_sheet()
        s = _kit_sheet(p) if p else None
        if isinstance(s, dict) and s.get("v4_token") and (
                s.get("v4_hold") and s["v4_hold"] not in {h.get("id") for h in b["holds"]} or
                not s.get("v4_hold") and (minutes_since(s.get("started")) or 0) > 2):
            _kit_drop_sheet(p, s)                       # its booking ended (or a booker stopped halfway)
    except Exception as e:                              # the sheet never breaks a booking
        log_event("kit_sheet_skipped", why="%s: %s" % (type(e).__name__, e))


# ---------------------------------------------------------------- each app's wait log, in v3's shape

KIT_LOGGED = ("busy", "claimed", "released", "stale_cleared", "down", "up")
KIT_CAUSES = (("Karim paused", "paused"), ("Karim is using", "person_using"), ("held whole by", "v2_whole_hold"),
              ("the whole computer is held by", "v2_whole_hold"), ("not enough room", "no_room_booked"),
              ("the graphics", "gpu_slot"), ("a heavy graphics program", "gpu_outside"),
              ("the computer is busy", "live_cpu"), ("the PC is busy", "live_cpu"),
              ("too little free memory", "live_memory"), ("the memory guard", "live_memory"),
              ("waiting behind", "fair_turn"), ("letting", "fair_turn"), ("phone is signed out", "phone"),
              ("the person", "paused"), ("paused", "paused"), ("using", "person_using"))


def kit_wait_log():
    """This app's wait log: what its launcher set, or BASE's own (beside the shared file), as v3 kept it."""
    if os.environ.get("STUDIO_LOCK_LOG"):
        return os.environ["STUDIO_LOCK_LOG"]
    if not os.environ.get("STUDIO_APP") or os.environ.get("STUDIO_APP") == "B7 BASE":
        return os.path.join(os.path.dirname(SCRIPT_FILE), ".cache", "log-wt", "docs", "metrics", "waits.jsonl")
    return None


def kit_commit():
    if "commit" not in KIT_CACHE:
        try:
            KIT_CACHE["commit"] = _KIT_SUBPROCESS.run(["git", "rev-parse", "--short", "HEAD"], capture_output=True,
                                                      text=True, timeout=10).stdout.strip() or None
        except (OSError, _KIT_SUBPROCESS.TimeoutExpired):
            KIT_CACHE["commit"] = None
    return KIT_CACHE["commit"]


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
    if kind == "busy":
        why = str(row.get("why") or "")
        out["cause"] = next((c for w, c in KIT_CAUSES if why.startswith(w)), "board_busy" if "board" in why else
                            "other")
    if kind in ("claimed", "released"):
        out["commit"] = kit_commit()
    if kind == "stale_cleared":
        out["holder"] = row.get("owner")
    return out


_v4_log_event = log_event


def log_event(kind, **row):
    """Studio Lock 4's history row (a phone job's says resource "phone", as v3's did), and this app's own rows
    in its wait log."""
    if isinstance(row.get("resources"), list) and "phone" in row["resources"]:
        row.setdefault("resource", "phone")
    _v4_log_event(kind, **row)
    if kind not in KIT_LOGGED or kind not in ("stale_cleared", "down", "up") and \
            row.get("owner") != os.environ.get("STUDIO_LOCK_OWNER"):
        return
    try:
        p = kit_wait_log()
        if p:
            os.makedirs(os.path.dirname(p) or ".", exist_ok=True)
            with open(p, "a", encoding="utf-8") as f:
                f.write(json.dumps(kit_row(kind, row)) + "\n")
    except (OSError, TypeError, ValueError):
        pass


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
    except BoardError as e:
        print("studio_lock (phone): busy, %s" % e)
        return 1
    held = [h for h in b["holds"] if "phone" in (h.get("resources") or []) and not hold_stale(h)]
    why = None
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
    """`--for X release` without --hold: this app's newest booking of X (pc: one that doesn't name the phone),
    claims first, as v4 picks among them. None: nothing of X is booked (said, and nothing released)."""
    head = argv[:argv.index("--")] if "--" in argv else argv
    if any(x in ("--hold", "--all", "--owner") or x.startswith(("--hold=", "--owner=")) for x in head):
        return argv
    owner = os.environ.get("STUDIO_LOCK_OWNER")
    try:
        b = load_board()
    except BoardError:
        return argv
    mine = [h for h in b["holds"] if h.get("owner") == owner and
            ("phone" in (h.get("resources") or [])) == (res == "phone")]
    claims = [h for h in mine if h.get("via") == "claim"]
    pick = sorted(claims or mine, key=lambda h: str(h.get("started")))[-1:]
    if not pick:
        print("studio_lock (%s): no booking for %s on the board; nothing to release" % (res, owner))
        return None
    at = subcommand(argv)[1]
    return argv[:at + 1] + ["--hold", pick[0]["id"]] + argv[at + 1:]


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


def kit_main(original):
    """Run Studio Lock 4 on the kit's command line. A restart onto a changed file keeps the kit's own words, so a
    revert to the kit's v3 file is never handed a command line only Studio Lock 4 knows."""
    kit_defaults()
    argv = kit_argv(original)
    cmd, res = subcommand(argv)[0], kit_for(original)
    kit_form = res is not None or "--owner" not in argv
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


