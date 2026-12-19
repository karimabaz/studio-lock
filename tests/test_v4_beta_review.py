"""Studio Lock 4.0.0-beta.1: fixes from the independent review of the release candidate (ba3b86d). Windows `run`
finds npm, npx and gradlew.bat as a shell would and never sends cmd.exe arguments it would misread (B1); the output
sweep never follows a link out of Studio Lock's home (B3); a job alone on a small computer is never held by the memory
floor (S1); only a ticket's own agent starts its output's 15-minute clock; one process_argv.
Run: python -m unittest tests.test_v4_beta_review"""
import os
import re
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
from test_v4_m2 import Base as ClaimBase  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

WIN = {"npm": "C:/nodejs/npm.CMD", "npx": "C:/nodejs/npx.cmd", "yarn": "C:/nodejs/yarn.cmd",
       "./gradlew": "C:/w/app/gradlew.BAT", "make": "C:/msys64/usr/bin/make.exe", "tool.com": "C:/x/tool.com"}


def old(p, seconds=30 * 86400):
    when = time.time() - seconds
    if os.path.islink(p):                               # the link itself (Windows' utime can't: links are skipped)
        os.utime(p, (when, when), follow_symlinks=False)
    else:
        os.utime(p, (when, when))


def write(p, data=b"x\n"):
    with open(p, "wb") as f:
        f.write(data)


class WindowsRun(unittest.TestCase):
    """B1: on Windows, Popen runs no shell and doesn't look a program up through PATHEXT. `run` starts a .cmd or .bat
    the way cross-spawn (github.com/moxystudio/node-cross-spawn) does; the expected command lines below are what its
    lib/parse.js and lib/util/escape.js build for the same input."""

    def nt(self, table=WIN):
        return (mock.patch.object(sl.os, "name", "nt"), mock.patch.object(sl, "win_program", lambda n: table.get(n)),
                mock.patch.dict(os.environ, {"COMSPEC": "C:\\WINDOWS\\system32\\cmd.exe"}))

    def test_sf2_a_bare_name_never_comes_from_the_current_folder(self):
        import tempfile
        root = tempfile.mkdtemp(prefix="studio-lock-win-")
        self.addCleanup(__import__("shutil").rmtree, root, True)
        repo, tools = os.path.join(root, "repo"), os.path.join(root, "tools")
        for d, names in ((repo, ("npm.cmd", "npm.exe", "git.exe", "gradlew.bat")), (tools, ("npm.cmd", "npx.cmd"))):
            os.makedirs(d)
            for n in names:
                open(os.path.join(d, n), "w").close()
        here = os.getcwd()
        os.chdir(repo)
        self.addCleanup(os.chdir, here)
        with mock.patch.dict(os.environ, {"PATH": os.pathsep.join([".", repo, tools]),
                                          "PATHEXT": ".COM;.EXE;.BAT;.CMD"}):
            self.assertEqual(sl.win_program("npm"), os.path.join(tools, "npm.cmd"))   # not the repo's npm.exe
            self.assertEqual(sl.win_program("npx.cmd"), os.path.join(tools, "npx.cmd"))
            self.assertIsNone(sl.win_program("git"))
            self.assertIsNone(sl.win_program("gradlew"))
            with mock.patch.dict(os.environ, {"PATHEXT": ".CMD;.EXE"}):
                self.assertEqual(sl.exe("npm", (".cmd", ".exe"), win=True), os.path.join(tools, "npm.cmd"))
            with mock.patch.object(sl.shutil, "which", lambda n: "WHICH:" + n):
                self.assertEqual(sl.win_program("./gradlew"), "WHICH:./gradlew")   # a path the agent wrote
        with open(sl.__file__, encoding="utf-8") as f:
            src = f.read()
        a = src.index("def win_refusal(cmd):")
        self.assertNotIn("shutil.which", src[a:src.index("def run_watched(")])   # run never looks up a bare name so

    def test_programs_are_found_as_a_shell_finds_them(self):
        a, b, c = self.nt()
        with a, b, c:
            self.assertEqual(sl.job_argv(["make", "-j8"]), ["C:/msys64/usr/bin/make.exe", "-j8"])
            self.assertEqual(sl.job_argv(["tool.com", "a&b"]), ["C:/x/tool.com", "a&b"])     # no shell: as is
            self.assertEqual(sl.job_argv(["missing", "x"]), ["missing", "x"])      # not found: exit 127, as before
            self.assertEqual(sl.job_argv(["npm", "test"]),
                             '"C:\\WINDOWS\\system32\\cmd.exe" /d /v:off /s /c "C:\\nodejs\\npm.CMD ^"test^""')
            self.assertEqual(sl.job_argv(["./gradlew", "assembleDebug"]),
                             '"C:\\WINDOWS\\system32\\cmd.exe" /d /v:off /s /c "C:\\w\\app\\gradlew.BAT ^"assembleDebug^""')
        if os.name != "nt":
            self.assertEqual(sl.job_argv(["npm", "test"]), ["npm", "test"])       # macOS and Linux: unchanged

    def test_cmd_metacharacters_are_escaped_as_cross_spawn_escapes_them(self):
        self.assertEqual(sl.win_escape_argument("a&b"), '^"a^&b^"')
        self.assertEqual(sl.win_escape_argument("%PATH%"), '^"^%PATH^%^"')
        self.assertEqual(sl.win_escape_argument('say "hi"'), '^"say^ \\^"hi\\^"^"')
        self.assertEqual(sl.win_escape_argument("c:\\dir\\"), '^"c:\\dir\\\\^"')     # a trailing backslash doubled
        self.assertEqual(sl.win_escape_argument('a\\"b'), '^"a\\\\\\^"b^"')          # \" becomes \\\"
        self.assertEqual(sl.win_escape_argument("(x)|y<z>!^"), '^"^(x^)^|y^<z^>^!^^^"')
        self.assertEqual(sl.win_escape_argument("x y", double=True), '^^^"x^^^ y^^^"')
        self.assertEqual(sl.win_escape_command("C:\\Program Files\\nodejs\\npm.cmd"),
                         "C:\\Program^ Files\\nodejs\\npm.cmd")
        table = dict(WIN, vitest="C:\\w\\app\\node_modules\\.bin\\vitest.cmd")
        a, b, c = self.nt(table)
        with a, b, c:                                    # a node_modules\.bin shim: escaped twice
            self.assertEqual(sl.job_argv(["vitest", "run"]), '"C:\\WINDOWS\\system32\\cmd.exe" /d /v:off /s /c '
                                                             '"C:\\w\\app\\node_modules\\.bin\\vitest.cmd ^^^"run^^^""')
            self.assertEqual(sl.job_argv(["npm", "run", "a&calc"]),
                             '"C:\\WINDOWS\\system32\\cmd.exe" /d /v:off /s /c "C:\\nodejs\\npm.CMD ^"run^" ^"a^&calc^""')
            self.assertIsNone(sl.win_refusal(["npm", "run", "a&b", "%X%", "!X!", "<in", "x|y", "(a)"]))

    def test_a_quote_or_line_break_for_a_batch_file_is_refused(self):
        a, b, c = self.nt()
        with a, b, c:
            for arg in ("two\r\nlines", "a\nb", "nul\x00", 'a" & calc & "b', 'say "hi"', '"'):
                why = sl.win_refusal(["npm", "run", arg])
                self.assertIn("run this command yourself", why, arg)
                with self.assertRaises(sl.RunRefused):
                    sl.job_argv(["npm", "run", arg])
                with self.assertRaises(OSError):         # every caller's "could not start" path catches it
                    sl.job_argv(["./gradlew", arg])
            self.assertIsNone(sl.win_refusal(["make", "a\nb", 'a" & calc & "b']))   # an .exe: no shell at all
            self.assertTrue(sl.job_argv(["npm", "x"]).startswith('"C:\\WINDOWS\\system32\\cmd.exe" /d /v:off /s /c '))

    def test_run_watched_starts_the_resolved_program(self):
        with mock.patch.object(sl, "job_argv", lambda cmd: [sys.executable, "-c", "raise SystemExit(7)"]):
            code, _ = sl.run_watched(["a-program-that-does-not-exist-here"])
        self.assertEqual(code, 7)

    def test_run_refuses_before_booking_and_the_unbooked_paths_resolve_too(self):
        said = []
        with mock.patch.object(sl, "win_refusal", lambda cmd: "npm.cmd is a batch file ... run this command "
                                                              "yourself"), \
                mock.patch.object(sl, "say", lambda text, **k: said.append((text, k))), \
                mock.patch.object(sl, "claim", side_effect=AssertionError("never booked")):
            self.assertEqual(sl.run_command({}, None, ["npm", "run", "a\nb"]), 127)
        self.assertEqual(said[0][1]["state"], "not_started")
        self.assertIn("run this command yourself", said[0][0])
        with open(sl.__file__, encoding="utf-8") as f:
            src = f.read()
        self.assertNotIn("subprocess.call(command,", src)
        self.assertEqual(src.count("subprocess.call(job_argv(command),"), 3)
        self.assertIn("node-cross-spawn", src)


class LinksNeverFollowed(Base):
    """B3: an agent able to write Studio Lock's home could aim out/ or tickets/ at another folder."""

    def setUp(self):
        super().setUp()
        self.in_home()
        self.victim = os.path.join(self.home + "-victim")
        os.makedirs(self.victim)
        self.addCleanup(__import__("shutil").rmtree, self.victim, True)
        self.keep = []
        for n in ("notes.txt", "123-abcdef12.stdout", "t1a2b3c4d.log", "t1a2b3c4d.json"):
            p = os.path.join(self.victim, n)
            write(p)
            old(p)
            self.keep.append(p)

    def dead_pid(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def assert_kept(self):
        for p in self.keep:
            self.assertTrue(os.path.exists(p), p)

    @unittest.skipIf(os.name == "nt", "making a link needs an administrator on Windows")
    def test_out_as_a_link_is_never_swept_or_written(self):
        os.symlink(self.victim, os.path.join(self.home, "out"))
        sl.prune_out_files()
        self.assert_kept()
        with self.assertRaises(OSError):
            sl._out_file("stdout")
        self.assertEqual(sorted(os.listdir(self.victim)), sorted(os.path.basename(p) for p in self.keep))
        r, w = os.pipe()                                 # a job's output still gets through, straight
        with os.fdopen(w, "w") as out, mock.patch.object(sl.sys, "stdout", out):
            code, _ = sl.run_watched([sys.executable, "-c", "print('still runs')"], v4=True,
                                     info={"owner": "a", "job": "j"})
        self.assertEqual(code, 0)
        os.close(r)
        self.assert_kept()

    def test_only_studio_locks_own_names_are_swept_and_never_a_link(self):
        out = os.path.join(self.home, "out")
        os.makedirs(out, exist_ok=True)
        dead = self.dead_pid()
        mine = os.path.join(out, "%d-0123abcd.stdout" % dead)
        other = [os.path.join(out, n) for n in ("notes.txt", "%d-0123abcd.stdout.bak" % dead, "%d-XYZ.stderr" % dead,
                                                "%d-0123abcd.log" % dead)]
        for p in [mine] + other:
            write(p)
            old(p)
        if os.name != "nt":
            planted = os.path.join(out, "%d-feedface.stderr" % dead)
            os.symlink(os.path.join(self.victim, "notes.txt"), planted)
            old(planted)
            other.append(planted)
        sl.prune_out_files()
        self.assertFalse(os.path.exists(mine))
        for p in other:
            self.assertTrue(os.path.lexists(p), p)
        self.assert_kept()

    @unittest.skipIf(os.name == "nt", "making a link needs an administrator on Windows")
    def test_tickets_as_a_link_is_never_swept(self):
        __import__("shutil").rmtree(os.path.join(self.home, "tickets"), True)
        os.symlink(self.victim, os.path.join(self.home, "tickets"))
        sl.prune_ticket_logs()
        try:
            os.remove(sl.path("tickets.pruned"))
        except OSError:
            pass
        sl.prune_tickets()
        self.assert_kept()

    def test_the_ticket_sweep_takes_only_ticket_files_and_never_a_link(self):
        d = os.path.join(self.home, "tickets")
        os.makedirs(d, exist_ok=True)
        strays = [os.path.join(d, n) for n in ("notes.txt", "backup.json", "t1a2b3c4d-old.log")]
        for p in strays:
            write(p)
            old(p, 30 * 86400)
        mine = sl.ticket_file("t00000ab1", "log")
        sl.write_json(sl.ticket_file("t00000ab1"), {"id": "t00000ab1", "state": "done", "owner": "a", "job": "j",
                                                     "created": sl.iso(), "host": socket.gethostname()})
        write(mine)
        old(mine, 30 * 86400)
        old(sl.ticket_file("t00000ab1"), 30 * 86400)
        if os.name != "nt":
            planted = os.path.join(d, "t00000ab2.log")
            os.symlink(os.path.join(self.victim, "notes.txt"), planted)
            old(planted, 30 * 86400)
            strays.append(planted)
        try:
            os.remove(sl.path("tickets.pruned"))
        except OSError:
            pass
        sl.prune_tickets()
        self.assertFalse(os.path.exists(mine))
        for p in strays:
            self.assertTrue(os.path.lexists(p), p)
        self.assert_kept()


class AloneBelowTheFloor(ClaimBase):
    """S1: a 6 GB computer's floor is 3.6 GB. With 5 GB free a 1.6 GB job would leave 3.4 GB: before, exit 75 for
    good, since nothing but the person's own programs could ever free that memory."""

    def small(self, **more):
        return dict({"STUDIO_LOCK_V4_OWNERS": "*", "STUDIO_LOCK_MEMORY_GB": "6", "STUDIO_LOCK_CORES": "4",
                     "STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=5,gpu=0"}, **more)

    def test_a_job_alone_starts_and_says_so(self):
        code, out = self.claim("a", "build", "--type", "build", "--mem", "1.6", env=self.small())
        self.assertEqual(code, 0, out)
        self.assertIn("No other Studio Lock job is booked or running on this computer, so it starts now even though "
                      "starting now would leave 3.4 GB of memory free, below the 3.6 GB floor", out)
        self.assertIn("the memory guard may pause it (never stop it)", out)
        self.assertTrue(self.board()["holds"][0]["floor_alone"])

    def test_nothing_changes_when_another_job_is_booked(self):
        code, out = self.claim("a", "build", "--type", "build", "--mem", "1.0", env=self.small())
        self.assertEqual(code, 0, out)
        self.assertNotIn("No other Studio Lock job", out)              # above the floor: an ordinary start
        self.age_holds()
        code, out = self.claim("b", "test", "--type", "test", "--mem", "1.6", env=self.small())
        self.assertEqual(code, 75, out)
        self.assertRegex(out, r"waiting for memory: starting now would leave \d\.\d GB of memory free, below the "
                              r"3\.6 GB floor")
        code, out = self.claim("c", "x", "--mem", "1.6", env=self.small(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,"
                                                                                               "commit=5,gpu=0"))
        self.assertEqual(code, 75, out)                                 # the commit limit too
        self.assertIn("of the commit limit free, below the 3.6 GB floor", out)

    def test_alone_with_the_commit_limit_short_it_starts_too(self):
        code, out = self.claim("a", "x", "--mem", "1.6", env=self.small(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,"
                                                                                               "commit=5,gpu=0"))
        self.assertEqual(code, 0, out)
        self.assertIn("No other Studio Lock job", out)

    def test_run_says_so_in_its_start_line(self):
        code, out = self.cli("run", "--owner", "a", "--mem", "1.6", "--", sys.executable, "-c", "pass",
                             env=self.small())
        self.assertEqual(code, 0, out)
        self.assertIn("No other Studio Lock job is booked or running on this computer", out)

    def test_the_decision_itself(self):
        self.in_home()
        os.environ.update(STUDIO_LOCK_V4_OWNERS="*", STUDIO_LOCK_MEMORY_GB="6")
        m = sl.machine(sl.load_config(os.path.join(self.home, "config.json")), v4=True)
        lv = {"cpu": 10.0, "avail_gb": 5.0, "gpu": 0.0, "pressure": "normal", "commit_free_gb": None, "disk": {}}
        c = {"cpu": 2, "mem_gb": 1.6, "gpu": False, "source": "given"}
        me = ("x", "y")
        self.assertIsNone(sl.refusal_v4({"holds": [], "queue": [], "down": {}}, me, c, [], lv, {}, {"mode": "normal"},
                                        m))
        elsewhere = {"id": "h9", "owner": "z", "job": "j", "host": "another-computer", "mem_gb": 1.0}
        self.assertIsNone(sl.refusal_v4({"holds": [elsewhere], "queue": [], "down": {}}, me, c, [], lv, {},
                                        {"mode": "normal"}, m))         # another computer's booking: still alone
        here = dict(elsewhere, host=socket.gethostname(), started=sl.iso(sl.now() - sl.datetime.timedelta(
            minutes=10)), pid=os.getpid(), pid_start=sl.pid_start(os.getpid()))
        why = sl.refusal_v4({"holds": [here], "queue": [], "down": {}}, me, c, [], lv, {}, {"mode": "normal"}, m)
        self.assertRegex(why or "", r"below the 3\.6 GB floor")
        self.assertIn("critical", sl.refusal_v4({"holds": [], "queue": [], "down": {}}, me, c, [],
                                                dict(lv, pressure="critical"), {}, {"mode": "normal"}, m))

    def test_alone_on_windows_the_commit_limit_must_still_cover_the_job(self):
        self.in_home()
        os.environ.update(STUDIO_LOCK_V4_OWNERS="*", STUDIO_LOCK_MEMORY_GB="6")
        m = sl.machine(sl.load_config(os.path.join(self.home, "config.json")), v4=True)
        empty, me, mode = {"holds": [], "queue": [], "down": {}}, ("x", "y"), {"mode": "normal"}
        c = {"cpu": 2, "mem_gb": 1.6, "gpu": False, "source": "given"}
        short = {"cpu": 10.0, "avail_gb": 40.0, "gpu": 0.0, "pressure": "normal", "commit_free_gb": 1.0, "disk": {}}
        with mock.patch.object(sl, "IS_WIN", True):
            why = sl.refusal_v4(empty, me, c, [], short, {}, mode, m)
            self.assertIn("the commit limit has 1.0 GB free and this job may use 1.6 GB", why or "")
            self.assertIsNone(sl.refusal_v4(empty, me, c, [], dict(short, commit_free_gb=2.0), {}, mode, m))
            self.assertIsNone(sl.refusal_v4(empty, me, c, [], dict(short, commit_free_gb=None), {}, mode, m))
        with mock.patch.object(sl, "IS_WIN", False):            # no commit limit to run out of elsewhere
            self.assertIsNone(sl.refusal_v4(empty, me, c, [], short, {}, mode, m))


class TicketReadOwner(Base):
    """Only the ticket's own agent reading its result starts the 15-minute clock on its output."""

    def test_another_reader_never_starts_the_clock(self):
        self.in_home()
        tid = "t00000cd1"
        sl.write_json(sl.ticket_file(tid), {"id": tid, "state": "done", "owner": "a", "job": "j",
                                             "created": sl.iso(), "host": socket.gethostname()})
        write(sl.ticket_file(tid, "log"))
        sl.ticket_read(tid, "b")
        sl.ticket_read(tid)
        self.assertFalse(os.path.exists(sl.ticket_file(tid, "read")))
        self.cli("ticket", "status", tid, "--owner", "b")
        self.cli("ticket", "log", tid, "--owner", "b")
        self.assertFalse(os.path.exists(sl.ticket_file(tid, "read")))
        self.cli("ticket", "status", tid, "--owner", "a")
        self.assertTrue(os.path.exists(sl.ticket_file(tid, "read")))


class OneProcessArgv(unittest.TestCase):
    def test_process_argv_is_defined_once_and_reads_this_process(self):
        with open(sl.__file__, encoding="utf-8") as f:
            self.assertEqual(len(re.findall(r"^def process_argv\(", f.read(), re.M)), 1)
        got = sl.process_argv(os.getpid())
        if sys.platform.startswith("linux"):
            with open("/proc/self/cmdline", "rb") as f:
                self.assertEqual(got, [x.decode() for x in f.read().split(b"\0")[:-1]])
        elif got is not None:
            self.assertTrue(got)


if __name__ == "__main__":
    unittest.main()
