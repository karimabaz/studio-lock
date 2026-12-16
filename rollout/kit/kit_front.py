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

KIT_EDITION = "B7 kit edition 1"
KIT_V4_OWNERS = "B7 BASE"              # "BASE first". Every chat: "*" (rollout/ROLLOUT.md)
KIT_DIR_DEFAULT = r"C:\B7Dev"
KIT_ADDED = set()                      # the variables this block filled in (taken out of jobs' environments)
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
        head.insert(at + 1, res or "pc")                # the kit's down and up name no resource: --for says which
    elif cmd in ("run", "claim") and res == "phone":
        head.insert(at + 1, "phone")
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
    """Studio Lock 4's job environment, without the places this block filled in (a job never inherits them)."""
    env = _v4_job_env(token, width)
    for k in list(KIT_ADDED) + ["STUDIO_LOCK_KIT_ADDED"]:
        env.pop(k, None)
    return env


def kit_main(original):
    """Run Studio Lock 4 on the kit's command line. A restart onto a changed file keeps the kit's own words, so a
    revert to the kit's v3 file is never handed a command line only Studio Lock 4 knows."""
    kit_defaults()
    argv = kit_argv(original)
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


