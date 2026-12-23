"""Studio Lock 4: an accepted ticket has a runner, or its agent is told at once (Dec 22, 2026). Some shells on Windows
end everything they started when they close (a job object). A runner Windows kept inside one died with it before its first
word, and the ticket read "its runner never started" a minute later. Run: python -m unittest discover tests."""
import argparse
import os
import subprocess
import sys
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, Base, sl  # noqa: E402


class Answered(Base):
    """What `start` says follows what its runner did."""

    def setUp(self):
        super().setUp()
        self.in_home()
        old = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old)

    def start(self, job="j", **more):
        a = argparse.Namespace(owner="o", job=job, minutes=5, task_type="other", resources=[], cpu=None, mem=None,
                               gpu=False, priority=None, overnight=False, pausable=False, ready_by=None, origin=None, **more)
        said = []
        with mock.patch.object(sl, "say", lambda text, **k: said.append((text, k))):
            t = sl.start_ticket(sl.load_config(sl.config_path()), a, [sys.executable, "-c", "pass", job], None)
        return t, said

    def rows(self, kind):
        with open(sl.history_path(), encoding="utf-8") as f:
            return [r for r in map(sl.json.loads, f) if r["kind"] == kind]

    def test_a_runner_that_ends_at_once_is_said_at_once(self):
        with mock.patch.object(sl, "self_command", lambda *a, **k: [sys.executable, "-c", "raise SystemExit(7)"]):
            t0 = time.monotonic()
            t, said = self.start()
        self.assertLess(time.monotonic() - t0, sl.RUNNER_SEEN_SECONDS)
        self.assertEqual((t["state"], len(said), said[0][1]["state"]), ("lost", 1, "not_started"))
        self.assertIn("its runner ended at once (exit code 7) and nothing ran", said[0][0])
        self.assertIn("studio_lock run", said[0][0])
        self.assertNotIn("Queued", said[0][0])
        self.assertEqual(sl.read_ticket(t["id"])["state"], "lost")
        row = self.rows("ticket_lost")[-1]
        self.assertEqual((row["ticket"], row["runner_seen"], row["runner_exit"]), (t["id"], False, 7))
        with mock.patch.object(sl, "self_command", lambda *a, **k: [sys.executable, "-c", "raise SystemExit(7)"]), \
                mock.patch.object(sl, "claim", lambda *a, **k: None), mock.patch.object(sl, "say", lambda *a, **k: None):
            a = argparse.Namespace(owner="o", job="k", minutes=5, task_type="other", resources=[], cpu=None, mem=None,
                                   gpu=False, priority=None, overnight=False, pausable=False, ready_by=None, origin=None,
                                   ticket=True, wait=0)
            self.assertEqual(sl.run_command(sl.load_config(sl.config_path()), a, [sys.executable, "-c", "pass"]), 75)

    def test_queued_is_said_only_once_the_runner_answered_and_nobody_waits_for_it(self):
        when, runner = {}, subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)

        def spawn(t, command):
            def answer():
                time.sleep(1.5)
                try:                                    # another `start` isn't held up meanwhile
                    with sl.BoardLock(sl.path("tickets.lock"), wait=0):
                        when["free"] = True
                except sl.BoardError:
                    when["free"] = False
                now = sl.read_ticket(t["id"])
                now["runner_pid"] = runner.pid
                sl.save_ticket(now)
                when["answered"] = time.monotonic()
            threading.Thread(target=answer).start()
            return mock.Mock(poll=lambda: None)
        with mock.patch.object(sl, "spawn_runner", spawn):
            t, said = self.start()
        self.assertGreaterEqual(time.monotonic(), when["answered"])
        self.assertTrue(when["free"])
        self.assertEqual((len(said), said[0][1]["state"], t["runner_pid"]), (1, "ticket", runner.pid))
        self.assertNotIn("this shell", said[0][0])

    def test_a_runner_that_hasnt_answered_is_never_called_queued(self):
        """Not after the whole wait, and with --wait 0 after a short one."""
        for short in (False, True):
            spawned = []
            with mock.patch.object(sl, "RUNNER_SEEN_SHORT" if short else "RUNNER_SEEN_SECONDS", 0.5), mock.patch.object(
                    sl, "spawn_runner", lambda t, c: spawned.append(t["id"]) or mock.Mock(poll=lambda: None)):
                t0 = time.monotonic()
                t, said = self.start("j%s" % short, wait_none=short)
            self.assertLess(time.monotonic() - t0, 10)
            self.assertEqual((spawned, len(said), said[0][1]["state"]), ([t["id"]], 1, "ticket_unanswered"))
            self.assertNotIn("Queued", said[0][0])
            self.assertIn("hasn't answered yet", said[0][0])
            self.assertIn("ticket status %s` in a minute" % t["id"], said[0][0])
            self.assertEqual(sl.read_ticket(t["id"])["state"], "waiting")

    def test_wait_0_is_told_apart_from_no_wait(self):
        for args, short in (([], False), (["--wait", "0"], True), (["--wait", "2"], False)):
            seen = []
            with mock.patch.object(sl, "start_ticket", lambda cfg, a, *x, **k: seen.append((a.wait_none, a.wait))), \
                    mock.patch.object(sl, "service_autostart", lambda *a: None), mock.patch("sys.stdout"):
                sl.main(["start", "--owner", "o"] + args + ["--"] + self.py("pass"))
            self.assertEqual(seen, [(short, 2 if "2" in args else 0)])

    def test_one_that_dies_with_its_shell_reads_lost_at_the_first_look_with_the_reason(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        for limits, kept in ((sl.JOB_KILLS, True), (sl.JOB_KILLS | 0x800, True), (0, False), (0x20, False), (0x3000, False), (-1, False),
                             (None, False), ("x", False)):
            with mock.patch.object(sl, "spawn_runner", lambda t, c, n=limits: sl.save_ticket(dict(
                    t, runner_pid=gone.pid, runner_start=1, runner_job=n)) or mock.Mock(poll=lambda: None)):
                t, said = self.start("j%s" % limits)
            self.assertEqual("this shell ends what it started" in said[0][0], kept, limits)
            self.assertEqual("studio_lock run" in said[0][0], kept)
            code, out = self.cli("ticket", "status", t["id"])                # a moment later, not a minute
            self.assertIn("is lost", out)
            self.assertEqual("Windows ends it together with the shell" in out, kept, out)
            self.assertIn("run the job with `studio_lock run -- ...` and wait", out)   # `start` again could go round for ever
            self.assertNotIn("studio_lock start", out)
            row = self.rows("ticket_lost")[-1]
            self.assertEqual((row["runner_seen"], row.get("runner_job")), (True, limits))

    def test_twelve_at_once_each_run_exactly_once(self):
        """Each run makes a file of its own (never one shared file: Windows appends by a seek and then a write, so one
        job's line can cover another's)."""
        ps = [subprocess.Popen([sys.executable, SCRIPT, "start", "--owner", "o%d" % (i % 3), "--job", "j%d" % i,
                                "--minutes", "1", "--cpu", "1", "--mem", "1", "--"] + self.py(
                                    "import os; os.close(os.open(%r + str(os.getpid()), os.O_WRONLY | os.O_CREAT | os.O_EXCL))"
                                    % os.path.join(self.home, "ran-%d-" % i)), env=self.env, cwd=self.cwd,
                               stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for i in range(12)]
        said = [p.communicate(timeout=170)[0].decode("utf-8", "replace") for p in ps]
        self.assertEqual([p.returncode for p in ps], [0] * 12, said)
        self.assertEqual(len([1 for t in self.tickets() if t.get("runner_pid")]), 12)   # answered before "Queued"
        end = time.monotonic() + 120
        while time.monotonic() < end and any(t["state"] in sl.TICKET_LIVE for t in self.tickets()):
            time.sleep(0.5)
        ran = sorted(int(n.split("-")[1]) for n in os.listdir(self.home) if n.startswith("ran-"))
        self.assertEqual(ran, list(range(12)), self.records())
        self.assertEqual([t["state"] for t in self.tickets()], ["done"] * 12, self.records())

    def records(self):
        """Every ticket and its log, for a failure's message."""
        out = []
        for t in self.tickets():
            try:
                with open(os.path.join(self.home, "tickets", t["id"] + ".log"), encoding="utf-8", errors="replace") as f:
                    log = f.read()[-1500:]
            except OSError as e:
                log = str(e)
            out.append("%s %s: %s\n%s" % (t.get("job"), t["id"], {k: t.get(k) for k in (
                "state", "why", "created", "started", "ended", "exit_code", "runner_pid", "job_pid")}, log))
        return "\n".join([""] + out)

    def test_one_lost_while_its_job_ran_is_never_sent_back_to_start(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        with mock.patch.object(sl, "spawn_runner", lambda t, c: sl.save_ticket(dict(
                t, state="running", runner_pid=gone.pid, runner_start=1, job_pid=gone.pid, job_pid_start=1)) or mock.Mock(
                    poll=lambda: None)):
            t, _ = self.start()
        code, out = self.cli("ticket", "status", t["id"])
        self.assertIn("lost its runner while its job ran", out)
        self.assertIn("Only if the output shows it didn't finish, run the job with `studio_lock run -- ...` and wait", out)
        self.assertNotIn("start it again", out)


SECRET = "Xq7-made-up"                       # no known kind of secret: only the command line itself gives it away


class OnceOnly(Base):
    """Real command lines through main(), each with one thing going wrong after the runner was started: the job runs once."""

    def setUp(self):
        super().setUp()
        self.in_home()
        old = os.getcwd()
        os.chdir(self.cwd)
        self.addCleanup(os.chdir, old)
        self.f = os.path.join(self.home, "ran")
        self.job = self.py("open(%r, 'a').write('x')" % self.f) + ["--token", SECRET, "plain-" + SECRET]
        self.other = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(600)"])
        self.addCleanup(self.other.wait)
        self.addCleanup(self.other.kill)
        self.busy()

    def busy(self):
        """Someone else has the phone: `run --ticket` makes a ticket."""
        if os.path.exists(self.f):
            os.remove(self.f)
        self.board(holds=[self.hold(1, resources=["phone"], pid=self.other.pid)])

    def main(self, *args):
        import contextlib
        import io
        out = io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(out):
            code = sl.main(list(args))
        return code, out.getvalue()

    def ticket_run(self):
        return self.main(
            "run", "phone", "--owner", "o", "--job", "j", "--minutes", "1", "--cpu", "1", "--mem", "1", "--ticket", "--",
            *self.job)

    def times(self):
        """How often the job ran, once the phone is free and no ticket lives any more."""
        self.board()
        end = time.monotonic() + 90
        while time.monotonic() < end and any(t["state"] in sl.TICKET_LIVE for t in self.tickets()):
            time.sleep(0.3)
        time.sleep(0.5)
        try:
            with open(self.f) as f:
                return len(f.read())
        except OSError:
            return 0

    def test_a_ticket_refused_for_a_moment_is_still_listed(self):
        """The helper these tests wait with: Windows refuses a ticket while its runner replaces it."""
        import builtins
        os.makedirs(os.path.join(self.home, "tickets"), exist_ok=True)
        with open(os.path.join(self.home, "tickets", "t0000000a.json"), "w") as f:
            f.write('{"id": "t0000000a", "state": "waiting"}')
        real, left = open, [2]

        def refused(p, *a, **k):
            if str(p).endswith("t0000000a.json") and left[0]:
                left[0] -= 1
                raise PermissionError(13, "Permission denied")
            return real(p, *a, **k)
        with mock.patch.object(builtins, "open", refused):
            self.assertEqual([t["state"] for t in self.tickets()], ["waiting"])

    def nothing_told(self, *outputs):
        with open(sl.history_path(), encoding="utf-8") as f:
            history = f.read()
        for text in outputs + (history,):
            self.assertNotIn(SECRET, text)
        self.assertNotIn("ran_unbooked", history)

    def test_a_first_process_slower_than_the_wait(self):
        real = sl.self_command
        slow = lambda argv, *a, **k: [sys.executable, "-c", "import subprocess, sys, time; time.sleep(4); "    # noqa: E731
                                      "sys.exit(subprocess.call(sys.argv[1:]))"] + real(argv, *a, **k)
        with mock.patch.object(sl, "self_command", slow), mock.patch.object(sl, "RUNNER_SEEN_SECONDS", 1.0):
            code, out = self.ticket_run()
        self.assertEqual(code, 75, out)
        self.assertIn("hasn't answered yet", out)
        self.nothing_told(out)
        self.assertEqual(self.times(), 1)
        self.nothing_told()

    def test_a_line_that_cant_be_written(self):
        """Once, or never again (a closed or a full pipe); and the same when the ticket is there already."""
        for fails in (1, 99):
            with self.subTest(fails=fails):
                real, left = sl.say, [fails]

                def say(text, **k):
                    if ("ticket" in text or "Queued" in text) and left[0]:
                        left[0] -= 1
                        raise OSError(28, "No space left on device")
                    return real(text, **k)
                with mock.patch.object(sl, "say", say):
                    self.assertEqual(self.ticket_run()[0], 75)
                    left[0] = fails
                    self.assertEqual(self.ticket_run()[0], 75)               # "this command is already waiting"
                self.assertEqual(self.times(), 1)
                self.nothing_told()
                self.busy()

    def test_a_real_closed_pipe(self):
        r, w = os.pipe()
        os.close(r)
        p = subprocess.Popen([sys.executable, SCRIPT, "run", "phone", "--owner", "o", "--job", "j", "--minutes", "1", "--cpu",
                              "1", "--mem", "1", "--ticket", "--"] + self.job, env=self.env, cwd=self.cwd, stdout=w,
                             stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        os.close(w)
        err = p.communicate(timeout=120)[1].decode("utf-8", "replace")
        self.assertEqual(self.times(), 1)
        self.nothing_told(err)

    @unittest.skipIf(sl.IS_WIN, "POSIX pipes that don't block")
    def test_a_real_full_pipe(self):
        import fcntl
        r, w = os.pipe()
        self.addCleanup(os.close, r)
        fcntl.fcntl(w, fcntl.F_SETFL, os.O_NONBLOCK)
        try:
            while True:
                os.write(w, b"." * 4096)
        except BlockingIOError:
            pass
        p = subprocess.Popen([sys.executable, SCRIPT, "run", "phone", "--owner", "o", "--job", "j", "--minutes", "1", "--cpu",
                              "1", "--mem", "1", "--ticket", "--"] + self.job, env=self.env, cwd=self.cwd, stdout=w,
                             stderr=subprocess.PIPE, stdin=subprocess.DEVNULL)
        os.close(w)
        err = p.communicate(timeout=120)[1].decode("utf-8", "replace")
        self.assertEqual(self.times(), 1)
        self.nothing_told(err)

    def test_every_other_error_after_the_start(self):
        """Closing the log, giving the lock back, looking at the ticket, and one no line here expects."""
        class Lock(sl.BoardLock):
            def __exit__(self, *e):
                super().__exit__(*e)
                if self.path.endswith("tickets.lock"):
                    raise why[0]
        why = [None]
        boom = subprocess.TimeoutExpired(self.job, 30)
        close = os.close

        def closes(fd):
            close(fd)
            if sys._getframe(1).f_code.co_name == "spawn_runner":
                raise OSError(28, "No space left on device")
        cases = [("log", mock.patch.object(sl.os, "close", closes)),
                 ("look", mock.patch.object(sl, "_runner_seen", side_effect=boom)),
                 ("words", mock.patch.object(sl, "runner_kept", side_effect=boom))]
        for e in (OSError(28, "x"), sl.BoardError("full", "disk"), sl.BoardError("no", "access"), boom):
            cases.append(("lock %s" % type(e).__name__, (e, Lock)))
        for name, patch in cases:
            with self.subTest(name):
                if isinstance(patch, tuple):
                    why[0], patch = patch[0], mock.patch.object(sl, "BoardLock", patch[1])
                with patch:
                    code, out = self.ticket_run()
                self.assertEqual(code, 75, out)
                self.assertRegex(out, "Queued as ticket t|Ticket t.* was made")   # and the agent knows of it
                self.assertNotIn("already", out)         # start_ticket itself ended well: no safety net was needed
                self.assertEqual(self.times(), 1, out)
                self.nothing_told(out)
                self.busy()

    def test_a_broken_config_while_its_ticket_waits(self):
        """`run` with a broken config runs the job without a booking, but never one that a ticket has: with and without
        --owner. Without a ticket it still runs."""
        config = os.path.join(self.home, "config.json")
        with open(config) as f:
            good = f.read()
        for owner in (["--owner", "o"], []):
            with self.subTest(owner=owner):
                self.busy()
                again = ["run", "phone"] + owner + ["--job", "j", "--minutes", "1", "--cpu", "1", "--mem", "1"]
                code, out = self.main(*again + ["--ticket", "--"] + self.job)
                self.assertEqual(code, 75, out)
                self.assertIn("Queued as ticket", out)
                end = time.monotonic() + 60             # its runner has read the config
                while time.monotonic() < end and not any(t["state"] == "waiting" and t.get("cost") for t in self.tickets()):
                    time.sleep(0.1)
                with open(config, "w") as f:
                    f.write("{not json")
                with mock.patch.object(sl.subprocess, "call", side_effect=AssertionError("a second run")):
                    code, out = self.main(*again + ["--"] + self.job)
                self.assertEqual(code, 75, out)
                self.assertIn("already waiting as ticket", out)
                self.assertNotIn("unbooked", out)
                with open(config, "w") as f:
                    f.write(good)
                self.assertEqual(self.times(), 1)
                self.nothing_told(out)
        os.remove(self.f)
        with open(config, "w") as f:
            f.write("{not json")
        with mock.patch.object(sl.subprocess, "call", return_value=0) as ran:
            code, out = self.main("run", "--owner", "o", "--job", "j", "--minutes", "1", "--", *self.job)
        self.assertEqual((code, ran.call_count), (0, 1), out)
        self.assertIn("ran unbooked because the config can't be used", out)
        self.nothing_told(out)

    def test_before_the_start_nothing_ran_and_it_says_so(self):
        """An error of any kind as the runner is started: 75, no run, and no command line in what is said or kept."""
        for e in (subprocess.TimeoutExpired(self.job, 30), OSError(2, "No such file or directory", "plain-" + SECRET),
                  ValueError("bad argument: plain-%s" % SECRET)):
            with self.subTest(type(e).__name__), mock.patch.object(sl, "spawn_runner", side_effect=e):
                self.busy()
                code, out = self.ticket_run()
                self.assertEqual(code, 75, out)
                self.assertIn("its runner didn't start", out)
                self.assertEqual(self.times(), 0)
                self.nothing_told(out, *[sl.json.dumps(dict(t, command="")) for t in self.tickets()])

    def test_studio_locks_own_trouble_before_a_ticket_still_runs_the_job_without_telling_its_command(self):
        for e in (subprocess.TimeoutExpired(self.job, 30), RuntimeError("got %r" % (self.job,))):
            with self.subTest(type(e).__name__), mock.patch.object(sl, "claim", side_effect=e):
                code, out = self.ticket_run()
                self.assertEqual(code, 0, out)
                self.assertIn("ran unbooked because Studio Lock hit an error (%s" % type(e).__name__, out)
                self.assertNotIn(SECRET, out)
                with open(sl.history_path(), encoding="utf-8") as f:
                    self.assertNotIn(SECRET, f.read())
        with open(self.f) as f:
            self.assertEqual(f.read(), "xx")

    def test_an_error_nobody_caught_prints_no_command(self):
        code = ("import sys; sys.argv = ['x', 'run', '--owner', 'o', '--'] + %r\nsys.path.insert(0, %r)\n"
                "import studio_lock as sl, subprocess\n"
                "def boom(*a, **k): raise subprocess.TimeoutExpired(sys.argv[5:], 3)\n"
                "sl.load_config = boom\nsys.exit(sl.main_quiet_pipe())" % (self.job, os.path.dirname(SCRIPT)))
        p = subprocess.run([sys.executable, "-c", code], env=self.env, cwd=self.cwd, stdout=subprocess.PIPE,
                           stderr=subprocess.STDOUT, timeout=60)
        out = p.stdout.decode("utf-8", "replace")
        self.assertEqual(p.returncode, 1, out)
        self.assertIn("took longer than 3 seconds", out)
        self.assertNotIn(SECRET, out)

    def test_what_an_error_says(self):
        self.addCleanup(sl.job_words, [])
        sl.job_words(["my tool", "--token", SECRET, "x"])
        for e, want in ((subprocess.TimeoutExpired(["/a/b/npm", SECRET], 3), "TimeoutExpired: npm took longer than 3 seconds"),
                        (subprocess.TimeoutExpired("C:\\x\\npm.cmd " + SECRET, 3),
                         "TimeoutExpired: npm.cmd took longer than 3 seconds"),
                        (subprocess.CalledProcessError(2, ["git", SECRET]),
                         "CalledProcessError: git ended with exit code 2"),
                        (OSError(13, "Permission denied", "/home/someone/.studio-lock/tickets/a-long-name.json"),
                         "PermissionError: [Errno 13] Permission denied: '/home/someone/.studio-lock/tickets/a-long-name.json'"),
                        (OSError(2, "No such file or directory", SECRET),
                         "FileNotFoundError: No such file or directory (about something in the job's own command)"),
                        (KeyError(SECRET), "KeyError: details hidden (about something in the job's own command)")):
            self.assertEqual(sl.error_text(e), want)
            self.assertEqual(sl.error_text(e, kind=False), want.split(": ", 1)[1])
        for w in ("C:\\Users\\someone\\a job.txt", "it's " + SECRET, "both ' and \" " + SECRET, "two\nlines", "a\ttab"):
            sl.job_words(["tool", w])
            for e in (OSError(2, "No such file or directory", w), KeyError(w), ValueError("bad: %r" % w), ValueError(w)):
                for text in (sl.error_text(e), sl.error_text(e, kind=False)):
                    self.assertIn("(about something in the job's own command)", text)
                    self.assertNotIn(w, text)
                    self.assertNotIn(repr(w)[1:-1], text)

    def test_a_lost_tickets_row_holds_no_word_of_the_command(self):
        with mock.patch.object(sl, "self_command", lambda *a, **k: [sys.executable, "-c", "raise SystemExit(7)"]):
            self.ticket_run()
        with open(sl.history_path(), encoding="utf-8") as f:
            rows = [x for x in map(sl.json.loads, f) if x["kind"] in ("ticket", "ticket_lost")]
        self.assertEqual([x["kind"] for x in rows], ["ticket", "ticket_lost"])
        for x in rows:
            self.assertNotIn("command", x)
            self.assertNotIn("cwd", x)
            for w in self.job[1:]:
                self.assertNotIn(sl.json.dumps(w)[1:-1], sl.json.dumps(x))

    def test_through_wsl_an_error_after_the_start_never_runs_it_here_again(self):
        ran, stand = [], mock.Mock(stdin=mock.Mock())
        claimed = mock.Mock(stdout=__import__("io").BytesIO(b"studio_lock: booked (booking ab12)\n"), wait=lambda: 0)

        def run_watched(command, on_start=None, **k):
            ran.append(1)
            if starts:
                on_start(1)
            raise OSError(5, "Input/output error")
        for starts, want in ((True, 1), (False, None)):
            claimed.stdout = __import__("io").BytesIO(b"studio_lock: booked (booking ab12)\n")
            with mock.patch.object(sl, "_stand_in", lambda *a, **k: (stand, 5)), mock.patch.object(
                    sl.subprocess, "Popen", lambda *a, **k: claimed), mock.patch.object(sl, "run_watched", run_watched), \
                    mock.patch.object(sl.subprocess, "call", lambda *a, **k: 0), mock.patch("sys.stdout"):
                self.assertEqual(sl.wsl_forward(["run", "--owner", "o", "--job", "j", "--minutes", "1", "--"] + self.job,
                                                (["python.exe"], "C:\\x.py")), want)
        self.assertEqual(len(ran), 2)


GATE = "import subprocess, sys; sys.stdin.readline(); sys.exit(subprocess.call(sys.argv[1:]))"


@unittest.skipUnless(sl.IS_WIN, "Windows' job objects")
class ShellThatEndsItsChildren(Base):
    """Real shells in real job objects, as agent tools make them."""
    KILLS, LETS_OUT = 0x2000, 0x800

    def job(self, limits):
        import ctypes
        from ctypes import wintypes
        k = ctypes.WinDLL("kernel32", use_last_error=True)
        k.CreateJobObjectW.restype = wintypes.HANDLE
        k.SetInformationJobObject.argtypes = [wintypes.HANDLE, ctypes.c_int, ctypes.c_void_p, wintypes.DWORD]
        k.AssignProcessToJobObject.argtypes = [wintypes.HANDLE, wintypes.HANDLE]
        k.CloseHandle.argtypes = [wintypes.HANDLE]
        j, info = k.CreateJobObjectW(None, None), (ctypes.c_ulonglong * 18)()
        info[2] = limits
        self.assertTrue(k.SetInformationJobObject(j, 9, ctypes.byref(info), ctypes.sizeof(info)))
        return k, j

    def start_in(self, *limits, py=sys.executable):
        """`start` from a shell in these job objects, outermost first; they close as it ends."""
        f = os.path.join(self.home, "ran")
        p = subprocess.Popen([sys.executable, "-c", GATE, py, SCRIPT, "start", "--owner", "a", "--job", "x",
                              "--minutes", "1", "--cpu", "1", "--mem", "1", "--"] + self.py(
                                  "import time; time.sleep(3); open(%r, 'w').close()" % f), env=self.env, cwd=self.cwd,
                             stdin=subprocess.PIPE, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        made = [self.job(n) for n in limits]
        for k, j in made:
            self.assertTrue(k.AssignProcessToJobObject(j, int(p._handle)))
        out = p.communicate(b"\n", timeout=120)[0].decode("utf-8", "replace")
        for k, j in reversed(made):
            k.CloseHandle(j)
        return p.returncode, out, f

    def test_a_virtual_environments_own_job_object_is_no_warning(self):
        """Its python.exe starts the real Python inside a job object of its own (0x3000)."""
        d = os.path.join(self.home, "venv")
        subprocess.run([sys.executable, "-m", "venv", "--without-pip", d], check=True, capture_output=True, timeout=120)
        py = os.path.join(d, "Scripts", "python.exe")
        code, out, f = self.start_in(py=py)
        self.assertEqual(code, 0, out)
        self.assertNotIn("this shell ends", out)
        tid = self.ticket_id(out)
        self.assertEqual(self.cli("ticket", "status", tid, "--wait", "40")[0], 0)
        self.assertTrue(os.path.exists(f))
        limits = self.ticket(tid)["runner_job"]
        sys.stderr.write("\nthe limits of the runner's job object in a venv: %s\n" % (hex(limits) if limits else limits))
        self.assertEqual(limits & 0x3000, 0x3000)        # it really was in one
        os.remove(f)
        code, out, f = self.start_in(self.KILLS | self.LETS_OUT, py=py)     # and that one inside an agent's shell: it runs,
        tid = self.ticket_id(out)                                        # or the first look says it is lost, never neither
        code, out = self.cli("ticket", "status", tid, "--wait", "40")
        sys.stderr.write("a venv inside a shell that lets go only who asks: %s\n" % self.ticket(tid)["state"])
        self.assertTrue(code == 0 and os.path.exists(f) or "is lost" in out and "studio_lock run -- ..." in out, out)

    def test_kept_inside_it_is_said_and_read_as_lost_at_the_first_look(self):
        for limits in ((self.KILLS,), (self.KILLS, self.KILLS | self.LETS_OUT)):   # the outer one keeps it in all the same
            with self.subTest(limits=limits):
                code, out, f = self.start_in(*limits)
                self.assertIn("this shell ends what it started when it closes", out)
                tid = self.ticket_id(out)
                time.sleep(1)
                code, out = self.cli("ticket", "status", tid)
                self.assertIn("is lost", out)
                self.assertIn("Windows ends it together with the shell", out)
                self.assertIn("studio_lock run -- ...", out)
                time.sleep(4)
                self.assertFalse(os.path.exists(f))

    def test_a_shell_that_lets_it_out_or_ends_nothing_runs_it_and_says_nothing_more(self):
        for limits in ((), (0,), (0x20,), (self.KILLS | self.LETS_OUT,)):
            with self.subTest(limits=limits):
                code, out, f = self.start_in(*limits)
                self.assertEqual(code, 0, out)
                self.assertNotIn("this shell ends", out)
                self.assertEqual(self.cli("ticket", "status", self.ticket_id(out), "--wait", "40")[0], 0)
                self.assertTrue(os.path.exists(f))
                os.remove(f)


if __name__ == "__main__":
    unittest.main()
