"""The B7 kit edition (rollout/kit): Studio Lock 4 with the kit block, as the kit's shared file. Run: python -m unittest
discover tests. Each test uses a throwaway folder. Set STUDIO_LOCK_KIT_V3 to the internal kit's v3 file to also run
the kit's own v3 beside it."""
import contextlib
import importlib.util
import io
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, ".."))
SCRIPT = os.path.join(ROOT, "studio_lock.py")
KIT = os.path.join(ROOT, "rollout", "kit")


def load(name, p):
    spec = importlib.util.spec_from_file_location(name, p)
    m = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(m)
    return m


mk = load("make_kit_file", os.path.join(KIT, "make_kit_file.py"))


def kit_text(owners="B7 BASE"):
    with open(SCRIPT, encoding="utf-8", newline="") as f:
        v4 = f.read()
    with open(os.path.join(KIT, "kit_front.py"), encoding="utf-8", newline="") as f:
        return mk.build(v4, f.read(), owners)


# The route probes Studio Lock's address lookup (_local_addresses, phone_addresses) connects a UDP socket to: connect()
# only picks a route and sends nothing, and such a socket answers only that peer. Only these are skipped.
ROUTE_PROBES = (("192.0.2.1", 9), ("100.100.100.100", 9), ("2001:db8::1", 9), ("fd7a:115c:a1e0::53", 9))


def _proc_peer(ip, port):
    """An address and port as /proc/net/udp or udp6 writes it (each 32-bit word in this computer's byte order)."""
    import socket as so
    import struct
    raw = so.inet_pton(so.AF_INET6 if ":" in ip else so.AF_INET, ip)
    words = struct.unpack("=%dI" % (len(raw) // 4), raw)
    return "%s:%04X" % ("".join("%08X" % w for w in words), port)


def _netstat_peer(ip, port):
    return ("[%s]:%d" if ":" in ip else "%s:%d") % (ip, port)


def listening_ports(pids):
    """{pid: ["addr:port", ...]} for these processes that listen on TCP or hold a UDP port, or None where this computer
    can't tell (read from /proc on Linux, netstat on Windows)."""
    pids, found = {int(p) for p in pids}, {}
    if os.name == "nt":
        netstat = os.path.join(os.environ.get("SystemRoot") or r"C:\Windows", "System32", "netstat.exe")
        out = subprocess.run([netstat, "-ano"], capture_output=True, text=True, errors="replace", timeout=60).stdout
        for line in out.splitlines():
            f = line.split()
            if len(f) >= 4 and f[0] in ("TCP", "UDP") and f[-1].isdigit() and int(f[-1]) in pids and \
                    (f[0] == "UDP" and f[2] not in {_netstat_peer(*x) for x in ROUTE_PROBES} or
                     f[0] == "TCP" and f[3] == "LISTENING"):
                found.setdefault(int(f[-1]), []).append(f[1])
        return found
    if not os.path.isdir("/proc/net"):
        return None
    socks, probes = {}, {_proc_peer(*x) for x in ROUTE_PROBES}
    for name, listen_only in (("tcp", True), ("tcp6", True), ("udp", False), ("udp6", False)):
        try:
            with open("/proc/net/" + name) as f:
                for row in f.readlines()[1:]:
                    x = row.split()
                    if x[3] == "0A" if listen_only else x[2] not in probes:
                        socks[x[9]] = x[1]   # every UDP socket but a route probe (ROUTE_PROBES)
        except OSError:
            pass
    for p in pids:
        try:
            for fd in os.listdir("/proc/%d/fd" % p):
                link = os.readlink("/proc/%d/fd/%s" % (p, fd))
                if link.startswith("socket:[") and link[8:-1] in socks:
                    found.setdefault(p, []).append(socks[link[8:-1]])
        except OSError:
            pass
    return found


def tree_pids(root):
    """root and every process below it (Linux /proc; elsewhere just root)."""
    pids, kids = {root}, {}
    if os.path.isdir("/proc/self"):
        for d in os.listdir("/proc"):
            if d.isdigit():
                try:
                    with open("/proc/%s/stat" % d) as f:
                        kids.setdefault(int(f.read().rsplit(")", 1)[1].split()[1]), []).append(int(d))
                except (OSError, IndexError, ValueError):
                    pass
    todo = [root]
    while todo:
        for k in kids.get(todo.pop(), []):
            if k not in pids:
                pids.add(k)
                todo.append(k)
    return pids


class Build(unittest.TestCase):
    def test_everything_above_the_kit_block_is_studio_lock_4_unchanged(self):
        with open(SCRIPT, encoding="utf-8", newline="") as f:
            v4 = f.read().replace("\r\n", "\n")          # (a Windows checkout may have CRLF line endings)
        text = kit_text().replace("\r\n", "\n")
        self.assertTrue(text.startswith(v4[:-len(mk.TAIL)]))
        self.assertTrue(text.endswith(mk.KIT_TAIL))
        self.assertIn('if __name__ == "__main__":', text[-400:])        # a restart looks for its ending there
        self.assertIn(b"def v4_owner(", text.encode())                   # and knows it for Studio Lock 4
        compile(text, "kit", "exec")
        self.assertIn('KIT_V4_OWNERS = "*"', kit_text("*"))

    def test_windows_line_endings_are_kept(self):
        with open(SCRIPT, encoding="utf-8", newline="") as f:
            v4 = f.read().replace("\r\n", "\n").replace("\n", "\r\n")
        with open(os.path.join(KIT, "kit_front.py"), encoding="utf-8", newline="") as f:
            text = mk.build(v4, f.read())
        self.assertNotIn("\n", text.replace("\r\n", ""))
        self.assertTrue(text.endswith(mk.KIT_TAIL.replace("\n", "\r\n")))

    def test_a_file_that_doesnt_end_as_studio_lock_4_is_refused(self):
        with open(os.path.join(KIT, "kit_front.py"), encoding="utf-8") as f:
            front = f.read()
        with self.assertRaises(ValueError):
            mk.build("print('not studio lock')\n", front)
        with self.assertRaises(ValueError):
            mk.build(kit_text(), front, 'x" + "y')


class Words(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="studio-lock-kit-")
        cls.file = os.path.join(cls.dir, "studio_lock.py")
        with open(cls.file, "w", encoding="utf-8", newline="") as f:
            f.write(kit_text())
        cls.sl = load("studio_lock_kit", cls.file)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def test_the_kits_command_lines(self):
        k = self.sl.kit_argv
        run = ["--job", "gates", "--type", "test", "--minutes", "40"]
        self.assertEqual(k(["--for", "pc", "run"] + run + ["--", "npm", "test", "--for", "x"]),
                         ["run"] + run + ["--", "npm", "test", "--for", "x"])        # the job's own words untouched
        self.assertEqual(k(["--for", "phone", "run"] + run + ["--", "adb", "install"]),
                         ["run", "phone"] + run + ["--cpu", "1", "--mem", "1", "--", "adb", "install"])
        self.assertEqual(k(["--for=phone", "claim", "--job", "x", "--minutes", "5", "--pid", "9", "--mem", "3"]),
                         ["claim", "phone", "--job", "x", "--minutes", "5", "--pid", "9", "--mem", "3", "--cpu", "1"])
        self.assertEqual(k(["--for", "pc", "claim", "--job", "x", "--minutes", "5", "--pid", "9", "--cpu", "0"]),
                         ["claim", "--job", "x", "--minutes", "5", "--pid", "9", "--cpu", "1"])   # v3 took --cpu 0
        self.assertEqual(k(["run"] + run + ["npm", "test"]), ["run"] + run + ["--", "npm", "test"])   # no "--"
        self.assertEqual(k(["owner", "using", "--hours", "2"]), ["mode", "using", "--hours", "2"])
        self.assertEqual(k(["--for", "pc", "waits", "--days", "7"]), ["history", "--days", "7"])
        self.assertEqual(k(["--for", "phone", "down", "--why", "cable"]), ["down", "phone", "--why", "cable"])
        self.assertEqual(k(["up"]), ["up", "pc"])
        self.assertEqual(k(["version"]), ["--version"])
        self.assertEqual(k(["--for", "pc", "release", "--outcome", "failed"]), ["release", "--outcome", "failed"])
        with self.assertRaises(SystemExit):
            k(["report", "--url", "https://admin.b7collective.com/api/studio/report", "--every", "60"])

    def test_studio_lock_4s_own_words_pass_unchanged(self):
        for argv in (["run", "--owner", "a", "--", "x"], ["_runner", "abc", "--", "python", "-c", "pass"],
                     ["status", "--json"], ["down", "phone", "--why", "x"], ["mode", "normal"], ["revert-check"],
                     ["observe", "until", "72h"], ["break-glass"], ["--version"], []):
            self.assertEqual(self.sl.kit_argv(argv), argv)

    def test_places_come_from_the_kits_own_variables(self):
        env = {"STUDIO_DIR": "/k", "STUDIO_APP": "Lap Pals", "STUDIO_BOARD": "/k/b.json"}
        p = self.sl.kit_places(env)
        self.assertEqual(p["STUDIO_LOCK_BOARD"], "/k/b.json")
        self.assertEqual(p["STUDIO_LOCK_HISTORY"], os.path.join("/k", "studio_history.jsonl"))
        self.assertEqual(p["STUDIO_LOCK_OWNER_FILE"], os.path.join("/k", "studio_owner.json"))
        self.assertEqual(p["STUDIO_LOCK_HOME"], os.path.join("/k", "studio-lock-4"))
        self.assertEqual(p["STUDIO_LOCK_OWNER"], "Lap Pals")
        self.assertEqual(p["STUDIO_LOCK_V4_OWNERS"], "B7 BASE")
        self.assertEqual(int(p["STUDIO_LOCK_CORES"]), max(1, (os.cpu_count() or 2) // 2))   # the kit's count
        d = self.sl.kit_places({})
        self.assertEqual(d["STUDIO_LOCK_BOARD"], os.path.join("C:\\B7Dev", "studio_board.json"))
        self.assertEqual(d["STUDIO_LOCK_OWNER"], "B7 BASE")
        c = self.sl.kit_config(env)
        self.assertEqual(c["legacy_pc_sheet"], os.path.join("/k", "studio_lock.json"))
        self.assertEqual(c["resources"]["phone"]["legacy_sheet"], os.path.join("/k", "phone_lock.json"))
        self.assertEqual((c["machine"]["name"], c["machine"]["keep_cores"], c["machine"]["keep_memory_gb"]),
                         ("Studio PC", 4, 16.0))
        self.assertIs(c["auto_detect"], False)

    def test_a_tickets_runner_keeps_the_places_its_job_does_not(self):
        with mock.patch.dict(os.environ, {"STUDIO_DIR": self.dir}, clear=False):
            for k in ("STUDIO_LOCK_HOME", "STUDIO_LOCK_KIT_ADDED"):
                os.environ.pop(k, None)
            self.sl.KIT_ADDED.clear()
            self.sl.kit_defaults()
            self.sl.KIT_KEEP.append(1)
            try:
                self.assertEqual(self.sl.job_env()["STUDIO_LOCK_HOME"], os.path.join(self.dir, "studio-lock-4"))
            finally:
                self.sl.KIT_KEEP.pop()
            self.assertNotIn("STUDIO_LOCK_HOME", self.sl.job_env())
            self.sl.KIT_ADDED.clear()

    def test_the_kits_test_default(self):
        self.assertEqual(self.sl.TYPES["test"], (2, 6, False))

    def test_wait_log_rows_in_v3s_shape(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_OWNER": "Lap Pals", "STUDIO_KIND": "game"}):
            r = self.sl.kit_row("busy", {"owner": "Lap Pals", "job": "x", "type": "test", "resources": ["phone"],
                                         "resource": "phone", "why": "not enough room: needs 4 cores",
                                         "waiting_on_purpose": False})
        self.assertEqual({k: r[k] for k in ("app", "app_kind", "resource", "kind", "task_type", "cause", "by")},
                         {"app": "Lap Pals", "app_kind": "game", "resource": "phone", "kind": "busy",
                          "task_type": "test", "cause": "no_room_booked", "by": "builder"})
        self.assertNotIn("owner", r)
        self.assertNotIn("type", r)

    def test_a_memory_wait_is_logged_as_live_memory(self):
        """Studio Lock 4's memory wait ("waiting for memory: ...") gets v3's code, never "other"."""
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_OWNER": "B7 BASE"}):
            r = self.sl.kit_row("busy", {"owner": "B7 BASE", "job": "x", "type": "test", "resources": [],
                                         "why": "waiting for memory: starting now would leave 1.2 GB of memory free, "
                                                "below the 6.4 GB floor (10% of 64 GB or 4 GB, the larger); 9.6 GB "
                                                "is free now, this job may use 8.0 GB",
                                         "waiting_on_purpose": False})
        self.assertEqual(r["cause"], "live_memory")

    def test_a_job_never_inherits_what_the_kit_block_filled_in(self):
        with mock.patch.dict(os.environ, {"STUDIO_DIR": self.dir, "STUDIO_LOCK_OWNER": "mine"}, clear=False):
            for k in ("STUDIO_LOCK_BOARD", "STUDIO_LOCK_HOME", "STUDIO_LOCK_HISTORY", "STUDIO_LOCK_KIT_ADDED"):
                os.environ.pop(k, None)
            self.sl.KIT_ADDED.clear()
            self.sl.kit_defaults()
            self.assertEqual(os.environ["STUDIO_LOCK_BOARD"], os.path.join(self.dir, "studio_board.json"))
            env = self.sl.job_env()
            for k in ("STUDIO_LOCK_BOARD", "STUDIO_LOCK_HOME", "STUDIO_LOCK_HISTORY", "STUDIO_LOCK_KIT_ADDED"):
                self.assertNotIn(k, env)
            self.assertEqual(env["STUDIO_LOCK_OWNER"], "mine")           # set by someone else: kept
            self.assertTrue(os.path.isfile(os.path.join(self.dir, "studio-lock-4", "config.json")))
            self.sl.KIT_ADDED.clear()


class IntakeStudy(unittest.TestCase):
    """Karim's measurement study: the kit build starts with the Intake's routing off until 2027-01-01 (local date),
    then goes back to Studio Lock 4's default (on) by itself. The person's own choice wins over the date."""

    @classmethod
    def setUpClass(cls):
        cls.dir = tempfile.mkdtemp(prefix="studio-lock-kit-")
        cls.file = os.path.join(cls.dir, "studio_lock.py")
        with open(cls.file, "w", encoding="utf-8", newline="") as f:
            f.write(kit_text("*"))
        cls.sl = load("studio_lock_kit_intake", cls.file)

    @classmethod
    def tearDownClass(cls):
        shutil.rmtree(cls.dir, True)

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-kit-home-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(shutil.rmtree, self.home + "-private", True)
        env = {k: v for k, v in os.environ.items() if not k.startswith("STUDIO_LOCK")}
        env.update(STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_TESTING="1")
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.sl.make_private_folder(self.home + "-private")             # (made first: nothing of the shared moves in)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False}, f)
        self.sl._INTAKE_CFG.clear()
        self.sl._KIT_PRIVATE_INTAKE.clear()

    def on_day(self, day):
        sl = self.sl
        t = sl.datetime.datetime(day.year, day.month, day.day, 12, 0).astimezone()
        return mock.patch.object(sl, "now", lambda: t)

    def private_config(self, data):
        with open(os.path.join(self.home + "-private", "config.json"), "w") as f:
            json.dump(data, f)

    def test_off_before_the_date_and_on_from_it_by_itself(self):
        sl, date = self.sl, self.sl.datetime.date
        with self.on_day(date(2026, 12, 18)):
            self.assertFalse(sl.intake_routing_on())
            self.assertFalse(sl.intake_routing_on({}))
        with self.on_day(date(2026, 12, 31)):
            self.assertFalse(sl.intake_routing_on({}))
        with self.on_day(date(2027, 1, 1)):
            self.assertTrue(sl.intake_routing_on())
            self.assertTrue(sl.intake_routing_on({}))
        with self.on_day(date(2027, 3, 1)):
            self.assertTrue(sl.intake_routing_on({}))

    def test_the_shared_config_never_turns_it_on_during_the_study(self):
        sl = self.sl
        with open(os.path.join(self.home, "config.json"), "w") as f:      # agents can write the shared config
            json.dump({"auto_detect": False, "intake_routing": True}, f)
        with self.on_day(sl.datetime.date(2026, 12, 20)):
            self.assertFalse(sl.intake_routing_on())

    def test_the_persons_choice_wins_over_the_date(self):
        sl, date = self.sl, self.sl.datetime.date
        self.private_config({"intake_routing": True})                  # their private config: on, during the study
        with self.on_day(date(2026, 12, 20)):
            self.assertTrue(sl.intake_routing_on())
            self.assertTrue(sl.intake_routing_on({}))
        self.private_config({"intake_routing": False})                 # off, after the study
        sl._KIT_PRIVATE_INTAKE.clear()
        with self.on_day(date(2027, 2, 1)):
            self.assertFalse(sl.intake_routing_on({}))
        self.private_config({})
        with mock.patch.object(sl, "parent_agent", lambda: None):    # their signed `intake-routing on`
            sl.save_priorities({"settings": {"intake_routing": "on"}})
        with self.on_day(date(2026, 12, 20)):
            self.assertTrue(sl.intake_routing_on({}))
        with mock.patch.object(sl, "parent_agent", lambda: None):    # and `intake-routing off`
            sl.save_priorities({"settings": {"intake_routing": "off"}})
        with self.on_day(date(2027, 2, 1)):
            self.assertFalse(sl.intake_routing_on({}))


class KitBase(unittest.TestCase):
    """The kit edition on a kit board, through the kit's command line, as the launchers run it."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="studio-lock-kit-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = os.path.join(self.dir, "BASE", "studio_lock.py")
        os.makedirs(os.path.dirname(self.file))
        with open(self.file, "w", encoding="utf-8", newline="") as f:
            f.write(kit_text())
        self.env = {k: v for k, v in os.environ.items() if not k.startswith(("STUDIO_", "PHONE_LOCK"))}
        d = self.dir
        self.env.update(STUDIO_DIR=d, STUDIO_LOCK=os.path.join(d, "studio_lock.json"),
                        PHONE_LOCK=os.path.join(d, "phone_lock.json"), STUDIO_CORES="16", STUDIO_MEM_GB="64",
                        STUDIO_FAKE_LIVE="cpu=10,avail=40,gpu=0", STUDIO_LOCK_TESTING="1",
                        STUDIO_LOCK_WSL_FORWARD="0", STUDIO_LOCK_FAKE_DISK="free=500,total=1000",
                        STUDIO_LOCK_LOG=os.path.join(d, "waits.jsonl"), STUDIO_MY_HOLDS=os.path.join(d, "mine.json"))
        self.pid = str(os.getpid())

    def cli(self, *args, app=None, script=None):
        env = dict(self.env, **({"STUDIO_APP": app} if app else {}))
        p = subprocess.run([sys.executable, "-I", script or self.file] + list(args), capture_output=True,
                           encoding="utf-8", errors="replace", env=env, timeout=120, cwd=self.dir,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout + p.stderr

    def board(self):
        with open(os.path.join(self.dir, "studio_board.json"), encoding="utf-8") as f:
            return json.load(f)



class Kit(KitBase):
    def test_the_kits_commands_book_on_the_kits_board(self):
        code, out = self.cli("--for", "pc", "claim", "--job", "gates", "--minutes", "30", "--pid", self.pid,
                             "--cpu", "8", "--mem", "4", app="Real World Guardians")
        self.assertEqual(code, 0, out)
        h = self.board()["holds"][0]
        self.assertEqual((h["app"], h["owner"], h["task_type"], h["cpu"]), ("Real World Guardians",) * 2 +
                         ("other", 8))
        code, out = self.cli("--for", "pc", "claim", "--job", "export", "--minutes", "30", "--pid", self.pid,
                             "--cpu", "6", app="SchoolOpEx")
        self.assertEqual(code, 75, out)                                     # 8 of 12 shared cores booked
        self.assertTrue(os.path.isfile(os.path.join(self.dir, "studio-lock-4", "config.json")))
        code, out = self.cli("--for", "pc", "run", "--job", "quick", "--type", "test", "--minutes", "1", "--",
                             sys.executable, "-c", "import os; print(sorted(k for k in os.environ "
                             "if k.startswith('STUDIO_LOCK_')))")
        self.assertEqual(code, 0, out)
        self.assertNotIn("STUDIO_LOCK_BOARD", out)
        with open(os.path.join(self.dir, "studio_history.jsonl"), encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertIn("B7 BASE", {r.get("app") for r in rows if r.get("kind") == "released"})   # BASE by default
        code, out = self.cli("--for", "pc", "release", app="Real World Guardians")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.board()["holds"], [])
        code, out = self.cli("version", app="Lumin Literacy Core")
        self.assertIn("B7 kit edition", out)
        self.assertIn("Lumin Literacy Core", out)
        code, out = self.cli("--for", "phone", "down", "--why", "cable")
        self.assertEqual(code, 0, out)
        self.assertIn("logged as down", out)
        self.assertNotIn("phone", self.board()["down"])                     # v3's meaning: written down only

    def test_the_real_kit_v3_beside_it(self):
        kit = os.environ.get("STUDIO_LOCK_KIT_V3")
        if not kit or not os.path.isfile(kit):
            self.skipTest("set STUDIO_LOCK_KIT_V3 to the internal kit's v3 file to run this")
        code, out = self.cli("--for", "pc", "claim", "--job", "v3 job", "--minutes", "30", "--pid", self.pid,
                             "--cpu", "6", "--mem", "4", app="Palsadia: The Millennium Race", script=kit)
        self.assertEqual(code, 0, out)
        code, out = self.cli("--for", "pc", "claim", "--job", "v4 job", "--minutes", "30", "--pid", self.pid,
                             "--cpu", "6", "--mem", "30", app="B7 BASE")
        self.assertEqual(code, 0, out)
        h = next(h for h in self.board()["holds"] if h["app"] == "B7 BASE")
        self.assertEqual((h["cpu"], h["soft_cpu"]), (0, 6))                 # BASE first: its cores are soft
        code, out = self.cli("--for", "pc", "claim", "--job", "too much", "--minutes", "30", "--pid", self.pid,
                             "--cpu", "1", "--mem", "15", app="SchoolOpEx", script=kit)
        self.assertEqual(code, 75, out)                                     # 34 of 48 GB booked: v3 sees v4's memory
        code, out = self.cli("--for", "pc", "claim", "--job", "small", "--minutes", "30", "--pid", self.pid,
                             "--cpu", "6", "--mem", "4", app="SchoolOpEx", script=kit)
        self.assertEqual(code, 0, out)                                      # and the cores BASE left soft
        self.assertEqual(self.cli("--for", "pc", "release", app="SchoolOpEx", script=kit)[0], 0)
        code, out = self.cli("--for", "pc", "status", script=kit)
        self.assertIn("B7 BASE", out)
        self.assertEqual(self.cli("--for", "pc", "release", app="B7 BASE")[0], 0)
        self.assertEqual(self.cli("--for", "pc", "release", app="Palsadia: The Millennium Race")[0], 0)
        self.assertEqual(self.board()["holds"], [])


class KitV3Habits(KitBase):
    """What the kit's v3 agents rely on, kept by the kit block (the rollout review's should-fix list)."""

    def rows(self, name):
        try:
            with open(os.path.join(self.dir, name), encoding="utf-8") as f:
                return [json.loads(x) for x in f if x.strip()]
        except OSError:
            return []

    def sheet(self):
        try:
            with open(os.path.join(self.dir, "phone_lock.json"), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            return None

    def claim(self, app, *extra, res="pc"):
        return self.cli("--for", res, "claim", "--job", "%s job" % res, "--minutes", "30", "--pid", self.pid,
                        *extra, app=app)

    def test_a_phone_booking_keeps_v3s_phone_sheet(self):
        code, out = self.claim("Lap Pals", res="phone")
        self.assertEqual(code, 0, out)
        h = self.board()["holds"][0]
        self.assertEqual((h["resources"], h["cpu"], h["mem_gb"]), (["phone"], 0, 0.0))   # v3 rules: none of the PC
        self.assertEqual(h["phone_sheet"], self.sheet()["v4_token"])                   # sheet and booking tied
        s = self.sheet()
        self.assertEqual((s["app"], s["pid"], s["v4_hold"]), ("Lap Pals", int(self.pid), h["id"]))
        for k in ("app", "kind", "game", "job", "task_type", "by", "started", "expected_minutes", "machine"):
            self.assertIn(k, s)                                             # v3's sheet, as v3 writes it
        code, out = self.claim("Real World Guardians", res="phone")
        self.assertEqual(code, 75, out)                                     # one at a time, on v4 too
        self.assertEqual(self.sheet()["app"], "Lap Pals")
        self.assertEqual(self.cli("--for", "phone", "status")[0], 1)
        code, out = self.cli("--for", "phone", "release", app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertIsNone(self.sheet())                                     # cleared with the booking
        self.assertEqual(self.cli("--for", "phone", "status")[0], 0)

    def test_a_v3_phone_sheet_holds_v4_back(self):
        with open(os.path.join(self.dir, "phone_lock.json"), "w", encoding="utf-8") as f:
            json.dump({"app": "Old Agent", "kind": "game", "game": "Old Agent", "job": "install", "task_type":
                       "install", "by": "builder", "started": "2099-01-01T00:00:00+00:00", "expected_minutes": 10,
                       "pid": int(self.pid), "machine": "x"}, f)
        code, out = self.claim("Lap Pals", res="phone")
        self.assertEqual(code, 75, out)
        self.assertIn("Old Agent", out)
        self.assertEqual(self.sheet()["app"], "Old Agent")                  # never touched
        code, out = self.cli("--for", "phone", "status")
        self.assertEqual(code, 1, out)
        self.assertIn("Old Agent", out)

    def test_a_dead_v4_phone_booking_frees_the_sheet(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        code, out = self.cli("--for", "phone", "claim", "--job", "x", "--minutes", "5", "--pid", str(gone.pid),
                             app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.claim("Real World Guardians", res="phone")[0], 0)   # the dead one is cleared
        self.assertEqual(self.sheet()["app"], "Real World Guardians")

    def test_release_releases_a_booking_of_its_own_kind(self):
        self.assertEqual(self.claim("Lap Pals", res="pc")[0], 0)
        self.assertEqual(self.claim("Lap Pals", res="phone")[0], 0)
        self.assertEqual(self.cli("--for", "pc", "release", app="Lap Pals")[0], 0)
        self.assertEqual([h["resources"] for h in self.board()["holds"]], [["phone"]])
        code, out = self.cli("--for", "pc", "release", app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertIn("nothing to release", out)
        self.assertEqual(len(self.board()["holds"]), 1)                     # the phone's stays
        self.assertEqual(self.cli("--for", "phone", "release", app="Lap Pals")[0], 0)
        self.assertEqual(self.board()["holds"], [])

    def test_a_test_job_books_the_kits_two_cores(self):
        code, out = self.cli("--for", "pc", "claim", "--job", "gates", "--type", "test", "--minutes", "30",
                             "--pid", self.pid, app="SchoolOpEx")
        self.assertEqual(code, 0, out)
        h = self.board()["holds"][0]
        self.assertEqual((h["cpu"], h["mem_gb"]), (2, 6.0))

    def test_each_apps_wait_log_and_the_history_say_phone_for_a_phone_job(self):
        self.assertEqual(self.claim("Lap Pals", res="phone")[0], 0)
        self.assertEqual(self.claim("Real World Guardians", res="phone")[0], 75)
        self.assertEqual(self.cli("--for", "phone", "release", app="Lap Pals")[0], 0)
        log = self.rows("waits.jsonl")
        self.assertEqual([(r["app"], r["kind"], r["resource"]) for r in log],
                         [("Lap Pals", "claimed", "phone"), ("Real World Guardians", "busy", "phone"),
                          ("Lap Pals", "released", "phone")])
        for r in log:
            for k in ("time", "app_kind", "machine", "job", "by", "v", "task_type"):
                self.assertIn(k, r)
        self.assertEqual((log[1]["cause"], log[1]["holder"]), ("other", "Lap Pals"))   # as v3 wrote it
        hist = [r for r in self.rows("studio_history.jsonl") if r.get("kind") in ("claimed", "released")]
        self.assertEqual({r["resource"] for r in hist}, {"phone"})

    def test_a_job_naming_another_owner_still_goes_to_its_launchers_wait_log(self):
        cmd = [sys.executable, "-c", "import os; print('STUDIO_LOCK_KIT_NAMED' in os.environ)"]
        code, out = self.cli("run", "--owner", "codex@shop", "--job", "t", "--minutes", "1", "--", *cmd, app="Lap Pals")
        self.assertEqual(code, 0, out)                                      # never blocked
        self.assertIn("False", out)                                         # and the job itself sees nothing of it
        self.assertEqual(out.count("this job says --owner codex@shop, but Lap Pals started it"), 1, out)
        log = self.rows("waits.jsonl")
        self.assertEqual([(r["app"], r["kind"], r.get("named_owner")) for r in log],
                         [("Lap Pals", "claimed", "codex@shop"), ("Lap Pals", "released", "codex@shop")])
        hist = [r for r in self.rows("studio_history.jsonl") if r.get("kind") == "claimed"]
        self.assertEqual(hist[0]["owner"], "codex@shop")                    # the board and history: as it said
        code, out = self.cli("start", "--owner=codex@shop", "--job", "u", "--minutes", "1", "--", *cmd, app="Lap Pals")
        tid = out.split("ticket ")[1].split()[0].strip(".,:()")
        for _ in range(4):
            code, out = self.cli("ticket", "status", tid, "--wait", "30", app="Lap Pals")
            if code != 75:
                break
        self.assertEqual(code, 0, out)
        self.assertEqual([(r["app"], r["kind"], r["job"]) for r in self.rows("waits.jsonl")][2:],   # its runner too
                         [("Lap Pals", "claimed", "u"), ("Lap Pals", "released", "u")])
        code, out = self.cli("run", "--owner", "Lap Pals", "--job", "v", "--minutes", "1", "--", *cmd, app="Lap Pals")
        self.assertNotIn("this job says", out)
        self.assertNotIn("named_owner", self.rows("waits.jsonl")[-1])
        n = len(self.rows("waits.jsonl"))
        self.assertEqual(self.cli("run", "--owner", "codex@shop", "--job", "w", "--minutes", "1", "--", *cmd)[0], 0)
        self.assertEqual(len(self.rows("waits.jsonl")), n)                  # no launcher: BASE's log stays BASE's

    def test_down_and_up_are_written_down_only(self):
        code, out = self.cli("--for", "phone", "down", "--why", "cable", app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.claim("Lap Pals", res="phone")[0], 0)         # nothing held back, as in v3
        code, out = self.cli("--for", "phone", "up", app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertIn("after 0 minutes down", out)
        kinds = [(r["kind"], r["resource"]) for r in self.rows("studio_history.jsonl") if r["kind"] in ("down", "up")]
        self.assertEqual(kinds, [("down", "phone"), ("up", "phone")])
        self.assertEqual([r["kind"] for r in self.rows("waits.jsonl") if r["kind"] in ("down", "up")], ["down", "up"])

    def test_a_job_run_unbooked_never_gets_the_kits_places(self):
        self.assertEqual(self.cli("--for", "pc", "status")[0] in (0, 1), True)   # writes the config
        with open(os.path.join(self.dir, "studio-lock-4", "config.json"), "w") as f:
            f.write("{not json")
        code, out = self.cli("--for", "pc", "run", "--job", "x", "--minutes", "1", "--", sys.executable, "-c",
                             "import os; print('LEAK' if 'STUDIO_LOCK_BOARD' in os.environ else 'CLEAN')")
        self.assertIn("ran unbooked", out)
        self.assertEqual(code, 0, out)
        self.assertIn("CLEAN", out)

    def test_revert_check_names_studio_lock_4s_own_switch(self):
        self.assertEqual(self.cli("revert-check")[0], 0)
        self.assertEqual(self.cli("owner", "using")[0], 0)
        code, out = self.cli("revert-check")
        self.assertEqual(code, 1, out)
        self.assertIn("own switch file", out)
        self.assertIn("says using", out)
        shutil.copyfile(os.path.join(self.dir, "studio_owner.json"),       # what the coordinator does (no word
                        os.path.join(self.dir, "studio-lock-4", "mode.json"))   # typed): the person's latest choice
        self.assertEqual(self.cli("revert-check")[0], 1)                    # still "using": the person chose it
        with open(os.path.join(self.dir, "studio_owner.json"), "w") as f:   # the person, on v3, back to normal
            json.dump({"mode": "normal", "set": "2026-12-16T00:00:00+00:00", "by": "Karim", "until": None}, f)
        shutil.copyfile(os.path.join(self.dir, "studio_owner.json"), os.path.join(self.dir, "studio-lock-4",
                                                                                 "mode.json"))
        self.assertEqual(self.cli("revert-check")[0], 0)

    def test_a_tickets_runner_leaves_nothing_in_the_home_folder(self):
        home = os.path.join(self.dir, "userhome")
        os.makedirs(home)
        self.env.update(HOME=home, USERPROFILE=home)
        code, out = self.cli("start", "--owner", "B7 BASE", "--job", "t", "--minutes", "1", "--", sys.executable,
                             "-c", "print('ticket ran')")
        self.assertEqual(code, 0, out)
        tid = out.split("ticket ")[1].split()[0].strip(".,:()") if "ticket " in out else None
        self.assertTrue(tid, out)
        for _ in range(4):
            code, out = self.cli("ticket", "status", tid, "--wait", "30")
            if code != 75:
                break
        self.assertEqual(code, 0, out)
        self.assertFalse(os.path.exists(os.path.join(home, ".studio-lock")))

    def test_a_plain_release_frees_only_this_apps_claim_never_a_running_job(self):
        run = subprocess.Popen([sys.executable, "-I", self.file, "--for", "pc", "run", "--job", "long", "--minutes",
                                "5", "--", sys.executable, "-c", "import time; time.sleep(6)"],
                               env=dict(self.env, STUDIO_APP="Lap Pals"), cwd=self.dir, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, stdin=subprocess.DEVNULL)
        self.addCleanup(lambda: run.poll() is None and run.kill())
        for _ in range(100):
            if os.path.exists(os.path.join(self.dir, "studio_board.json")) and self.board()["holds"]:
                break
            time.sleep(0.1)
        code, out = self.cli("--for", "pc", "release", app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertIn("nothing to release", out)
        self.assertEqual([h["job"] for h in self.board()["holds"]], ["long"])         # the running job keeps it
        self.assertEqual(run.wait(60), 0)

    def test_the_release_hint_is_in_the_kits_words(self):
        code, out = self.claim("Real World Guardians")
        self.assertEqual(code, 0, out)
        self.assertIn("`--for pc release --hold ", out)
        self.assertNotIn("--owner", out)
        hold = out.split("--hold ")[1].split("`")[0]
        code, out = self.cli("--for", "pc", "release", "--hold", hold, app="Real World Guardians")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.board()["holds"], [])

    def test_a_stale_v3_sheet_is_cleared_the_v3_way_and_taken(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        with open(os.path.join(self.dir, "phone_lock.json"), "w", encoding="utf-8") as f:
            json.dump({"app": "Old Agent", "job": "install", "started": "2026-12-16T00:00:00+00:00",
                       "expected_minutes": 10, "pid": gone.pid, "machine": "x"}, f)
        code, out = self.claim("Lap Pals", res="phone")
        self.assertEqual(code, 0, out)
        self.assertEqual(self.sheet()["app"], "Lap Pals")
        self.assertIn("stale_cleared", [r["kind"] for r in self.rows("studio_history.jsonl")])

    def test_a_v3_phone_job_books_none_of_the_pc_and_skips_the_switch_as_v3_did(self):
        self.assertEqual(self.cli("owner", "paused")[0], 0)
        code, out = self.claim("Real World Guardians", res="phone")                  # v3 rules: as in v3
        self.assertEqual(code, 0, out)
        h = self.board()["holds"][0]
        self.assertEqual((h["cpu"], h["mem_gb"]), (0, 0.0))
        self.assertEqual(self.cli("--for", "phone", "release", app="Real World Guardians")[0], 0)
        code, out = self.claim("B7 BASE", res="phone")                               # Studio Lock 4's rules
        self.assertEqual(code, 75, out)
        self.assertIn("paused", out)
        self.assertIsNone(self.sheet())                                               # nothing left behind

    def test_a_sheet_v3_wrote_is_released_by_its_app_after_the_swap(self):
        with open(os.path.join(self.dir, "phone_lock.json"), "w", encoding="utf-8") as f:
            json.dump({"app": "Lap Pals", "job": "install", "started": "2099-01-01T00:00:00+00:00",
                       "expected_minutes": 10, "pid": int(self.pid), "machine": "x"}, f)
        code, out = self.cli("--for", "phone", "release", app="Real World Guardians")
        self.assertIn("nothing to release", out)
        self.assertIsNotNone(self.sheet())                                            # not another app's
        code, out = self.cli("--for", "phone", "release", app="Lap Pals")
        self.assertEqual(code, 0, out)
        self.assertIsNone(self.sheet())

    def test_claims_go_on_v3s_list_of_the_apps_claims(self):
        code, out = self.claim("SchoolOpEx")
        self.assertEqual(code, 0, out)
        hold = self.board()["holds"][0]["id"]
        with open(os.path.join(self.dir, "mine.json")) as f:
            self.assertEqual(json.load(f), [hold])
        self.assertEqual(self.cli("--for", "pc", "release", app="SchoolOpEx")[0], 0)
        with open(os.path.join(self.dir, "mine.json")) as f:
            self.assertEqual(json.load(f), [])
        kit = os.environ.get("STUDIO_LOCK_KIT_V3")
        if kit and os.path.isfile(kit):                                               # after a revert, v3 frees it
            self.assertEqual(self.claim("SchoolOpEx")[0], 0)
            code, out = self.cli("--for", "pc", "release", app="SchoolOpEx", script=kit)
            self.assertEqual(code, 0, out)
            self.assertEqual(self.board()["holds"], [])

    def test_history_rows_carry_v3s_fields(self):
        self.assertEqual(self.claim("SchoolOpEx", "--type", "test")[0], 0)
        row = next(r for r in self.rows("studio_history.jsonl") if r["kind"] == "claimed")
        for k in ("task_type", "machine", "app_kind", "by", "commit", "app", "resource"):
            self.assertIn(k, row)
        self.assertEqual(row["task_type"], "test")

    def test_an_unknown_for_exits_2_as_in_v3(self):
        code, out = self.cli("--for", "tablet", "status")
        self.assertEqual(code, 2, out)

    def test_phone_status_clears_a_half_written_studio_lock_4_sheet(self):
        with open(os.path.join(self.dir, "phone_lock.json"), "w", encoding="utf-8") as f:
            json.dump({"app": "Lap Pals", "job": "x", "started": "2026-12-16T00:00:00+00:00", "expected_minutes":
                       9999, "pid": int(self.pid), "machine": "x", "v4_token": "abc", "v4_hold": None}, f)
        code, out = self.cli("--for", "phone", "status")
        self.assertEqual(code, 0, out)
        self.assertIsNone(self.sheet())

    def test_with_phone_link_off_nothing_listens(self):
        """Phone link is off unless the person turns it on (no phones.json): the service, a run and its job, a
        waiting run and status open no port. The dashboard, when the person starts it, listens on 127.0.0.1 only."""
        import time
        self.assertFalse(os.path.exists(os.path.join(self.dir, "phones.json")))
        env = dict(self.env, STUDIO_APP="B7 BASE")
        quiet = dict(cwd=self.dir, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        procs = [subprocess.Popen([sys.executable, "-I", "-B", self.file, "service", "run", "--seconds", "8"], env=env,
                                  **quiet),
                 subprocess.Popen([sys.executable, "-I", "-B", self.file, "--for", "pc", "run", "--job", "busy",
                                   "--minutes", "5", "--", sys.executable, "-c", "import time; time.sleep(6)"],
                                  env=env, **quiet)]
        for p in procs:
            self.addCleanup(lambda p=p: p.poll() is None and p.kill())
        time.sleep(3)
        code, out = self.cli("--for", "pc", "status")
        self.assertNotIn("Traceback", out)
        seen = listening_ports(set().union(*[tree_pids(p.pid) for p in procs if p.poll() is None]))
        if seen is None:
            self.skipTest("this computer's open ports can't be read here")
        self.assertEqual(seen, {})
        for p in procs:
            p.wait(60)
        import socket
        with socket.socket() as s:                                          # a port nothing holds
            s.bind(("127.0.0.1", 0))
            port = s.getsockname()[1]
        # The dashboard: on this computer only. `dashboard` starts the page in a background process of its own and
        # returns once it serves; that process is found from its record and stopped here, so it never outlives the
        # test (left running, it held the port another test's dashboard then wanted).
        dash = subprocess.Popen([sys.executable, "-I", "-B", self.file, "dashboard", "--port", str(port)], env=env,
                                **quiet)
        self.addCleanup(lambda: dash.poll() is None and dash.kill())
        record = os.path.join(self.dir, "studio-lock-4", "dashboard-page.json")
        self.addCleanup(self.stop_page, record)
        seen = {}
        for _ in range(150):
            pids = set(tree_pids(dash.pid)) if dash.poll() is None else set()
            try:
                with open(record, encoding="utf-8") as f:
                    pids.add(int(json.load(f)["pid"]))
            except (OSError, ValueError, KeyError, TypeError):
                pass
            seen = listening_ports(pids) or {}
            if seen:
                break
            time.sleep(0.2)
        addrs = [a for v in seen.values() for a in v]
        self.assertTrue(addrs, "no dashboard listened on port %d (exit code %s)" % (port, dash.poll()))
        for a in addrs:                                                     # 127.0.0.1:port, never Phone link's
            self.assertIn(a.rsplit(":", 1)[0], ("127.0.0.1", "0100007F"), addrs)
            self.assertEqual(int(a.rsplit(":", 1)[1], 16 if os.name != "nt" else 10), port)

    @staticmethod
    def stop_page(record):
        """Stop the background dashboard page this test started (its pid is in its record)."""
        try:
            with open(record, encoding="utf-8") as f:
                pid = int(json.load(f)["pid"])
        except (OSError, ValueError, KeyError, TypeError):
            return
        import signal
        try:
            os.kill(pid, signal.SIGTERM)
        except OSError:
            pass

    def test_the_real_kit_v3_and_the_phone_both_ways(self):
        kit = os.environ.get("STUDIO_LOCK_KIT_V3")
        if not kit or not os.path.isfile(kit):
            self.skipTest("set STUDIO_LOCK_KIT_V3 to the internal kit's v3 file to run this")
        v3 = lambda *a, app: self.cli("--for", "phone", *a, app=app, script=kit)
        self.assertEqual(self.claim("Lap Pals", res="phone")[0], 0)                       # v4 books the phone
        code, out = v3("claim", "--job", "y", "--minutes", "5", "--pid", self.pid, app="Real World Guardians")
        self.assertEqual(code, 75, out)                                                   # v3 sees it
        self.assertEqual(v3("status", app="Real World Guardians")[0], 1)
        self.assertEqual(self.cli("--for", "phone", "release", app="Lap Pals")[0], 0)
        code, out = v3("claim", "--job", "y", "--minutes", "5", "--pid", self.pid, app="Real World Guardians")
        self.assertEqual(code, 0, out)                                                    # v3 books it
        code, out = self.claim("Lap Pals", res="phone")
        self.assertEqual(code, 75, out)                                                   # v4 sees it
        self.assertEqual(v3("release", app="Real World Guardians")[0], 0)
        self.assertEqual(self.claim("Lap Pals", res="phone")[0], 0)


class PhoneFailsClosed(unittest.TestCase):
    """The rollout's final review: a phone booking that can't be tied to its sheet is given back, never kept; and
    a plain release never drops another agent's Studio Lock 4 sheet that is mid-booking."""

    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="studio-lock-kit-")
        self.addCleanup(shutil.rmtree, self.dir, True)
        self.file = os.path.join(self.dir, "studio_lock.py")
        with open(self.file, "w", encoding="utf-8", newline="") as f:
            f.write(kit_text())
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STUDIO_", "PHONE_LOCK"))}
        env.update(STUDIO_DIR=self.dir, STUDIO_CORES="16", STUDIO_MEM_GB="64", STUDIO_FAKE_LIVE="cpu=10,avail=40,gpu=0",
                   STUDIO_LOCK_TESTING="1", STUDIO_LOCK_WSL_FORWARD="0", STUDIO_LOCK_FAKE_DISK="free=500,total=1000",
                   STUDIO_APP="Lap Pals", STUDIO_LOCK_LOG=os.path.join(self.dir, "waits.jsonl"),
                   STUDIO_MY_HOLDS=os.path.join(self.dir, "mine.json"),
                   PHONE_LOCK=os.path.join(self.dir, "phone_lock.json"),
                   STUDIO_LOCK=os.path.join(self.dir, "studio_lock.json"))
        patch = mock.patch.dict(os.environ, env, clear=True)
        patch.start()
        self.addCleanup(patch.stop)
        self.sl = load("studio_lock_kit_fc%d" % id(self), self.file)
        self.sl.kit_defaults()
        self.cfg = self.sl.load_config(self.sl.config_path())
        self.c = {"cpu": 1, "mem_gb": 1.0, "gpu": False, "source": "given"}

    def sheet(self):
        try:
            with open(os.path.join(self.dir, "phone_lock.json"), encoding="utf-8") as f:
                return json.load(f)
        except OSError:
            return None

    def holds(self):
        return self.sl.load_board()["holds"]

    def book(self, owner="Lap Pals"):
        with contextlib.redirect_stdout(io.StringIO()):
            return self.sl.try_book(self.cfg, owner, "install", 10, os.getpid(), "install", ["phone"], self.c, "claim")

    def test_a_board_that_cant_be_tied_gives_the_booking_back(self):
        sl, real = self.sl, self.sl.BoardLock
        state = {"booked": False, "failed": False}

        class OnceBusy(real):
            def __enter__(self):
                if state["booked"] and not state["failed"]:
                    state["failed"] = True                  # the one lock right after the booking: busy
                    raise sl.BoardError("the board stayed locked")
                return real.__enter__(self)
        orig = sl._v4_try_book

        def booked(*a, **k):
            got = orig(*a, **k)
            state["booked"] = True
            return got
        with mock.patch.object(sl, "BoardLock", OnceBusy), mock.patch.object(sl, "_v4_try_book", booked):
            ok, why = self.book()
        self.assertTrue(state["failed"])
        self.assertFalse(ok)
        self.assertIn("changing hands", why)
        self.assertNotIn("sheet", why)
        self.assertEqual(self.holds(), [])                  # never a booking without its sheet
        self.assertIsNone(self.sheet())
        ok, got = self.book()                               # and the next try books, tied
        self.assertTrue(ok, got)
        self.assertEqual(self.sheet()["v4_hold"], got["id"])
        self.assertEqual(self.holds()[0]["phone_sheet"], self.sheet()["v4_token"])

    def test_a_sheet_lost_after_the_booking_gives_the_booking_back(self):
        sl, orig = self.sl, self.sl._v4_try_book

        def booked_then_lost(*a, **k):
            got = orig(*a, **k)
            os.remove(os.path.join(self.dir, "phone_lock.json"))   # (v3 cleared it, say)
            return got
        with mock.patch.object(sl, "_v4_try_book", booked_then_lost):
            ok, why = self.book()
        self.assertFalse(ok)
        self.assertEqual(self.holds(), [])

    def test_a_plain_release_never_drops_a_sheet_mid_booking(self):
        sl, orig, seen = self.sl, self.sl._v4_try_book, {}

        def release_meanwhile(*a, **k):                     # another agent of the same app releases now
            with contextlib.redirect_stdout(io.StringIO()) as out:
                seen["argv"] = sl.kit_release(["release"], "phone")
            seen["out"] = out.getvalue()
            seen["sheet"] = self.sheet()
            return orig(*a, **k)
        with mock.patch.object(sl, "_v4_try_book", release_meanwhile):
            ok, got = self.book()
        self.assertIsNone(seen["argv"])
        self.assertIn("nothing to release", seen["out"])
        self.assertIsNotNone(seen["sheet"])                 # the booker's sheet stayed
        self.assertTrue(ok, got)
        self.assertEqual(self.sheet()["v4_hold"], got["id"])


class PortProbe(unittest.TestCase):
    @unittest.skipUnless(os.path.isdir("/proc/net"), "reads /proc")
    def test_only_the_route_probes_are_skipped(self):
        import socket
        with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe, \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as other, \
                socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as bound:
            probe.connect(("192.0.2.1", 9))
            other.connect(("127.0.0.1", 9))
            bound.bind(("127.0.0.1", 0))
            seen = listening_ports({os.getpid()}).get(os.getpid(), [])
        self.assertEqual(len(seen), 2, seen)                             # the connected one and the bound one
        self.assertEqual(_proc_peer("192.0.2.1", 9), "010200C0:0009" if sys.byteorder == "little" else
                         "C0000201:0009")
        self.assertEqual(_netstat_peer("2001:db8::1", 9), "[2001:db8::1]:9")


if __name__ == "__main__":
    unittest.main()
