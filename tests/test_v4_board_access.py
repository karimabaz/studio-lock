"""Studio Lock 4: a write the board's folder refuses is never a busy board (bug report, Dec 19, 2026: a Codex
builder whose sandbox couldn't write C:\\B7Dev was told "the board stayed locked for 30 seconds" for almost two hours,
while six other projects booked normally and no lock file existed). A refused write now answers NO ACCESS (exit 77,
state no_access) within a second or two, with what to do for the agent that ran it; a lock only a live process holds
is still BUSY; and status says why it can't name a holder. Run: python -m unittest discover tests."""
import contextlib
import errno
import io
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402

REAL_OPEN = os.open


@contextlib.contextmanager
def refused_for(folder, seconds):
    """Every new file in folder (lock and check files alike) is refused for `seconds` from the first try, then
    allowed: a sync or filter driver refusing new names for a moment."""
    folder = os.path.normcase(os.path.abspath(folder))
    start = {}

    def fake(p, flags, *a, **k):
        if os.path.normcase(os.path.dirname(os.path.abspath(str(p)))) == folder and flags & os.O_CREAT:
            t0 = start.setdefault("t", time.time())
            if time.time() - t0 < seconds:
                raise PermissionError(errno.EACCES, "Access is denied", str(p))
        return REAL_OPEN(p, flags, *a, **k)
    with mock.patch.object(sl.os, "open", fake):
        yield start


@contextlib.contextmanager
def refused(folder, times=None, probe=True, err=None):
    """New files in folder are refused (PermissionError, as Codex's Windows sandbox answers), every time or for the
    first `times` new files only (lock files and check files alike: on a slow computer Studio Lock starts checking
    after three refused lock files, and a refusal that clears must clear for its check files too, or it would last
    forever). probe=False lets Studio Lock's own check file through (a moment's refusal)."""
    folder = os.path.normcase(os.path.abspath(folder))
    count = {"lock": 0, "probe": 0}

    def fake(p, flags, *a, **k):
        here = os.path.normcase(os.path.dirname(os.path.abspath(str(p)))) == folder
        if here and flags & os.O_CREAT:
            kind = "probe" if "access-check" in os.path.basename(str(p)) else "lock"
            count[kind] += 1
            if kind == "probe" and not probe:
                return REAL_OPEN(p, flags, *a, **k)
            if times is None or count["lock"] + (count["probe"] if probe else 0) <= times:
                raise err or PermissionError(errno.EACCES, "Access is denied", str(p))
        return REAL_OPEN(p, flags, *a, **k)
    with mock.patch.object(sl.os, "open", fake):
        yield count


class BoardAccess(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl.READ_ONLY_STATUS.update(on=False, error=None)
        self.addCleanup(sl.READ_ONLY_STATUS.update, on=False, error=None)
        self.lock = os.path.join(self.home, "board.json.lock")

    def main(self, *args, agent=("codex", "the variable CODEX_THREAD_ID is set here")):
        out = io.StringIO()
        with mock.patch.object(sl, "agent_here", return_value=agent), contextlib.redirect_stdout(out), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_TESTING": "1"}):
            sl.OUT["json"] = False
            try:
                code = sl.main(list(args))
            finally:
                sl.OUT["json"] = False
        return code, out.getvalue()

    # ---------------------------------------------------------------- the lock itself

    def test_a_refused_write_with_no_lock_is_an_access_error_at_once_not_busy(self):
        t = time.time()
        with refused(self.home), mock.patch.object(sl, "agent_here", return_value=None):
            with self.assertRaises(sl.BoardError) as got:
                with sl.BoardLock(wait=30):
                    self.fail("the lock can't be taken in a folder that refuses every new file")
        self.assertLess(time.time() - t, 3.5)                   # about 2.5 s of checks, never the 30 s wait
        self.assertEqual(got.exception.kind, "access")
        text = str(got.exception)
        self.assertIn(self.home, text)
        self.assertIn("PermissionError", text)
        self.assertIn("not a busy board", text)
        self.assertNotIn("stayed locked", text)
        self.assertFalse(os.path.exists(self.lock))
        self.assertEqual([x for x in os.listdir(self.home) if ".new." in x or "access-check" in x], [])

    def test_a_moments_refusal_that_clears_still_takes_the_lock(self):
        with refused(self.home, times=5) as n:                  # Windows: pending delete, open elsewhere a moment
            with sl.BoardLock(wait=30) as lk:
                self.assertEqual(sl.BoardLock._read(self.lock), lk.token)
        self.assertGreaterEqual(n["lock"] + n["probe"], 6)      # all five refusals, then the try that worked
        self.assertFalse(os.path.exists(self.lock))

    def test_a_moments_refusal_that_clears_takes_the_lock_on_a_slow_computer_too(self):
        real = time.sleep                                       # a busy Mac: 50 ms naps take 200 ms, so the streak
        with mock.patch.object(sl.time, "sleep", lambda s: real(max(s, 0.2))):   # is long enough to start checking
            with refused(self.home, times=5) as n:
                with sl.BoardLock(wait=30) as lk:
                    self.assertEqual(sl.BoardLock._read(self.lock), lk.token)
        self.assertGreaterEqual(n["probe"], 1)                  # it did check the folder, and the check cleared
        self.assertGreaterEqual(n["lock"] + n["probe"], 6)
        self.assertFalse(os.path.exists(self.lock))

    def test_refusals_of_half_a_second_one_and_two_seconds_that_clear_still_take_the_lock(self):
        for seconds in (0.5, 1.0, 2.0):                          # a sync or filter driver; a sandbox never clears
            with refused_for(self.home, seconds), mock.patch.object(sl, "agent_here", return_value=None):
                with sl.BoardLock(wait=30) as lk:
                    self.assertEqual(sl.BoardLock._read(self.lock), lk.token, seconds)
            self.assertFalse(os.path.exists(self.lock))

    def test_a_check_file_refused_once_then_allowed_is_not_an_access_error(self):
        calls = []
        real = sl.folder_writable

        def once(folder):
            calls.append(folder)
            return (False, PermissionError(errno.EACCES, "denied")) if len(calls) == 1 else real(folder)
        with refused(self.home, times=8, probe=False), mock.patch.object(sl, "folder_writable", once):
            with sl.BoardLock(wait=30):
                pass
        self.assertGreaterEqual(len(calls), 2)

    def test_the_check_never_takes_longer_than_the_callers_wait(self):
        for wait, most in ((0, 0.6), (0.5, 1.1), (1, 1.6), (30, 3.5)):
            t = time.time()
            with refused(self.home), mock.patch.object(sl, "agent_here", return_value=None):
                with self.assertRaises(sl.BoardError) as got:
                    with sl.BoardLock(wait=wait):
                        pass
            self.assertEqual(got.exception.kind, "access", wait)
            self.assertLess(time.time() - t, most, wait)

    def test_a_refusal_that_clears_within_a_short_wait_gets_a_last_try(self):
        for wait, seconds in ((1, 0.6), (0.5, 0.3), (0, 0.0)):
            with refused_for(self.home, seconds), mock.patch.object(sl, "agent_here", return_value=None):
                with sl.BoardLock(wait=wait) as lk:
                    self.assertEqual(sl.BoardLock._read(self.lock), lk.token, wait)

    def test_an_old_empty_lock_that_cant_be_taken_is_stuck_not_a_hand_off(self):
        with open(self.lock, "w"):
            pass
        old = time.time() - 60
        os.utime(self.lock, (old, old))
        e = sl.BoardLock(wait=1)._gave_up(None, saw=True)
        self.assertEqual(e.kind, "stuck")
        os.utime(self.lock, None)                               # one being written right now: a hand-off
        self.assertEqual(sl.BoardLock(wait=1)._gave_up(None, saw=True).kind, "locked")

    def test_a_lock_that_changed_hands_as_the_wait_ended_is_busy_not_stuck(self):
        lk = sl.BoardLock(wait=30)
        e = lk._gave_up(None, saw=True)                         # the last try met a lock; it is free now
        self.assertEqual(e.kind, "locked")
        self.assertIn("changed hands", str(e))
        self.assertEqual(lk._gave_up(OSError(errno.EIO, "I/O error"), saw=None).kind, "stuck")

    def test_a_refusal_the_folder_check_doesnt_confirm_is_not_an_access_error(self):
        with refused(self.home, times=8, probe=False) as n:     # the check file goes through: only a moment's
            with sl.BoardLock(wait=30):
                pass
        self.assertGreaterEqual(n["probe"], 1)

    def test_a_lock_a_live_process_holds_is_still_busy_and_named(self):
        with open(self.lock, "w") as f:
            f.write("%d sometoken" % os.getpid())
        with self.assertRaises(sl.BoardError) as got:
            with sl.BoardLock(wait=0.5):
                pass
        self.assertEqual(got.exception.kind, "locked")
        self.assertIn("stayed locked", str(got.exception))
        self.assertIn("process %d holds it" % os.getpid(), str(got.exception))

    def test_a_live_holder_in_a_folder_this_process_cant_write_is_still_no_access(self):
        with open(self.lock, "w") as f:                          # waiting for it would never help
            f.write("%d sometoken" % os.getpid())
        with refused(self.home), mock.patch.object(sl, "agent_here", return_value=None):
            with self.assertRaises(sl.BoardError) as got:
                with sl.BoardLock(wait=30):
                    pass
        self.assertEqual(got.exception.kind, "access")

    def test_no_lock_and_no_live_holder_is_never_busy(self):
        err = OSError(errno.EIO, "I/O error")                    # not a refusal: the lock can't be made at all
        with refused(self.home, err=err), mock.patch.object(sl, "agent_here", return_value=None):
            with self.assertRaises(sl.BoardError) as got:
                with sl.BoardLock(wait=0.5):
                    pass
        self.assertEqual(got.exception.kind, "stuck")
        self.assertIn("no live process holds it", str(got.exception))
        self.assertIn("no lock file", str(got.exception))
        self.assertNotIn("stayed locked", str(got.exception))

    # ---------------------------------------------------------------- what an agent is told

    def test_codex_gets_its_own_words(self):
        t = sl.access_text("C:\\B7Dev", PermissionError(errno.EACCES, "Access is denied"),
                           here=("codex", "the variable CODEX_THREAD_ID is set here"))
        for w in ("Codex's sandbox", "C:\\B7Dev", "writable_roots under [sandbox_workspace_write]",
                  "~/.codex/config.toml", "folder Codex opened",
                  "trusted project", "approval step", "the way git is run", "not a busy board",
                  "Tell your person"):
            self.assertIn(w, t)
        claude = sl.access_text("/x", PermissionError(errno.EACCES, "denied"), here=("claude", "env"))
        self.assertIn("sandbox.filesystem.allowWrite", claude)
        self.assertIn("unsandboxed", claude)
        self.assertIn("write_file", sl.access_text("/x", PermissionError(), here=("antigravity", "env")))
        self.assertIn("SANDBOX_MOUNTS", sl.access_text("/x", PermissionError(), here=("gemini", "env")))
        other = sl.access_text("/x", PermissionError(), here=("an agent", "env"))
        self.assertIn("sandbox", other)
        nobody = sl.access_text("/x", PermissionError(), here=False)
        self.assertIn("write access to /x", nobody)
        for text in (t, claude, other, nobody):
            self.assertNotRegex(text, "[\u2013\u2014]")

    def test_run_from_codex_answers_no_access_77_not_busy_and_runs_nothing(self):
        marker = os.path.join(self.cwd, "ran")
        with refused(self.home):
            code, out = self.main("run", "--json", "--owner", "wtt", "--type", "test", "--job", "verify WO-8",
                                  "--minutes", "5", "--", sys.executable, "-c", "open(%r, 'w')" % marker)
        self.assertEqual(code, sl.NO_ACCESS)
        rows = [json.loads(x) for x in out.splitlines() if x.startswith("{")]
        self.assertEqual(rows[-1]["state"], "no_access")
        self.assertEqual(rows[-1]["exit_code"], 77)
        self.assertIn("Codex's sandbox", rows[-1]["message"])
        self.assertNotIn("BUSY", out)
        self.assertFalse(os.path.exists(marker))                # never run some other way

    def test_claim_start_and_release_answer_no_access(self):
        for args in (("claim", "--owner", "wtt", "--job", "v", "--minutes", "5", "--pid", self.pid),
                     ("start", "--owner", "wtt", "--type", "test", "--job", "v", "--minutes", "5", "--",
                      sys.executable, "-c", "pass"),
                     ("release", "--owner", "wtt")):
            with refused(self.home):
                code, out = self.main(args[0], "--json", *args[1:])
            self.assertEqual(code, sl.NO_ACCESS, args)
            self.assertEqual([json.loads(x) for x in out.splitlines() if x.startswith("{")][-1]["state"],
                             "no_access", args)

    def test_a_stuck_lock_is_said_without_the_word_busy(self):
        e = sl.BoardError("the board's lock couldn't be taken in 30 seconds, though no live process holds it: no "
                          "lock file. This is not a busy board", "stuck")
        with mock.patch.object(sl, "claim", side_effect=e):
            code, out = self.main("claim", "--json", "--owner", "wtt", "--job", "v", "--minutes", "5", "--pid",
                                  self.pid)
        row = [json.loads(x) for x in out.splitlines() if x.startswith("{")][-1]
        self.assertEqual((code, row["state"]), (sl.BUSY, "board_stuck"))
        self.assertTrue(row["message"].startswith("NOT BOOKED"))

    def test_wait_keeps_trying_through_a_stuck_board_until_its_deadline(self):
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        stuck = sl.BoardError("no live process holds it", "stuck")
        access = sl.BoardError("can't write", "access")
        with mock.patch.object(sl, "try_book", side_effect=[stuck, stuck, access]) as tb, \
                mock.patch.object(sl, "nap"), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sl.BoardError) as got:
                sl.claim(cfg, "wtt", "v", 5, os.getpid(), "test", [], wait=10)
        self.assertEqual((got.exception.kind, tb.call_count), ("access", 3))
        kinds = [r["kind"] for r in self.rows() if r.get("owner") == "wtt"]
        self.assertEqual((kinds.count("board_stuck"), kinds.count("busy")), (2, 0))   # waits by cause stay honest
        with mock.patch.object(sl, "try_book", side_effect=[stuck]), contextlib.redirect_stdout(io.StringIO()):
            with self.assertRaises(sl.BoardError) as got:                   # no --wait: said at once
                sl.claim(cfg, "wtt", "v", 5, os.getpid(), "test", [], wait=0)
        self.assertEqual(got.exception.kind, "stuck")

    def test_a_ticket_that_cant_write_the_folder_stops_with_no_access(self):
        access = sl.BoardError(sl.access_text(self.home, PermissionError(errno.EACCES, "denied"), here=False),
                               "access")
        t = {"id": "t0123abcd", "owner": "wtt", "job": "v", "minutes": 5, "runner_pid": os.getpid(), "type": "test",
             "resources": [], "state": "waiting"}
        with mock.patch.object(sl, "try_book", side_effect=access):
            self.assertEqual(sl.ticket_book(dict(t), {}, {})[0], False)       # the service: one more reason
            with self.assertRaises(sl.BoardError):
                sl.ticket_book(dict(t), {}, {}, raise_access=True)            # the runner: stop
        sl.save_ticket(dict(t))
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            self.assertEqual(sl._ticket_no_access(dict(t), str(access)), sl.NO_ACCESS)
        saved = sl.read_ticket(t["id"])
        self.assertEqual((saved["state"], saved["no_access"]), ("lost", True))
        self.assertEqual([(r["owner"], r["ticket"]) for r in self.rows("board_unwritable")], [("wtt", t["id"])])
        d = {"id": t["id"], "state": "lost", "no_access": True, "why": str(access)}
        self.assertEqual(sl.ticket_exit(d), sl.NO_ACCESS)
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            sl.say_ticket(d)
        self.assertIn("didn't run: NO ACCESS", out.getvalue())
        self.assertNotIn("start the job again", out.getvalue())

    def wsl_ticket(self, forward):
        """A ticket run from WSL with the Windows side played by `forward` (what _ticket_wsl returns)."""
        tid = "t0a1b2c3d"
        sl.save_ticket({"id": tid, "owner": "wsl-agent", "job": "v", "minutes": 5, "type": "test", "resources": [],
                        "state": "waiting", "since": sl.iso(), "created": sl.iso()})
        out = io.StringIO()
        with mock.patch.object(sl, "wsl_plan", return_value=(["py"], "s")), \
                mock.patch.object(sl, "_ticket_wsl", side_effect=forward), mock.patch.object(sl, "nap"), \
                contextlib.redirect_stdout(out):
            code = sl.run_ticket(tid, [sys.executable, "-c", "pass"])
        return code, sl.read_ticket(tid)

    def test_wsl_a_jobs_own_exit_77_is_its_result(self):
        code, t = self.wsl_ticket([77])                         # the job ran on this side and exited 77
        self.assertEqual((t["state"], t["exit_code"], t.get("no_access")), ("failed", 77, None))

    def test_wsl_a_windows_side_refused_for_access_falls_open_and_books_here(self):
        class P:                                                # the Windows side's claim answers 77
            stdout = io.BytesIO(b"studio_lock: NO ACCESS, nothing was done.\n")

            def wait(self):
                return 77
        with mock.patch.object(sl.subprocess, "Popen", return_value=P()), \
                mock.patch.object(sl, "_stand_in", return_value=(None, os.getpid())), \
                mock.patch.object(sl, "_end_stand_in"), contextlib.redirect_stdout(io.StringIO()):
            got = sl._wsl_run(["py"], "s", ["run", "--owner", "w", "--job", "j", "--minutes", "5", "--", "true"], 0)
        self.assertIsNone(got)                                  # today's behavior: the job is booked here
        access = sl.BoardError("can't write", "access")
        with mock.patch.object(sl, "try_book", side_effect=access):
            code, t = self.wsl_ticket([None])                   # booked here; this side refused too: said so
        self.assertEqual((code, t["state"], t["no_access"]), (sl.NO_ACCESS, "lost", True))

    # ---------------------------------------------------------------- status

    def test_status_says_why_it_cant_name_a_holder(self):
        self.assertEqual(sl.lock_state(self.lock)["why"], "no lock file")
        with open(self.lock, "w") as f:
            f.write("999999 gone")
        with mock.patch.object(sl, "pid_alive", return_value=False):
            st = sl.lock_state(self.lock)
        self.assertEqual((st["state"], st["why"]), ("stale", "its holder, process 999999, is gone"))
        with open(self.lock, "w") as f:
            f.write("")
        self.assertEqual(sl.lock_state(self.lock)["state"], "unnamed")
        real = open

        def deny(p, *a, **k):
            if str(p) == self.lock:
                raise PermissionError(errno.EACCES, "Access is denied", str(p))
            return real(p, *a, **k)
        with mock.patch("builtins.open", deny):
            st = sl.lock_state(self.lock)
        self.assertEqual(st["state"], "unreadable")
        self.assertIn("permission refused", st["why"])
        with open(self.lock, "w") as f:
            f.write("%d live" % os.getpid())
        self.assertEqual(sl.lock_state(self.lock)["why"], "process %d holds it" % os.getpid())

    def test_status_from_a_refused_sandbox_shows_the_board_and_answers_77(self):
        with refused(self.home):
            code, out = self.main("status")
        self.assertEqual(code, sl.NO_ACCESS)
        self.assertIn("BOARD, shown as read only: Studio Lock can't write its folder %s" % self.home, out)
        self.assertIn("Codex's sandbox", out)
        self.assertNotIn("BUSY", out)
        with refused(self.home):
            code, out = self.main("status", "--json")
        s = json.loads(out)
        self.assertEqual((code, s["board_lock"]["state"], s["board_lock"]["can_write"]), (77, "no_access", False))

    def test_status_names_a_live_holder_of_the_short_lock(self):
        with mock.patch.object(sl, "folder_writable", side_effect=AssertionError("no check file after a lock")):
            code, out = self.main("status", "--json")
        s = json.loads(out)
        self.assertEqual((s["board_lock"]["state"], s["board_lock"]["can_write"]), ("free", True))
        self.assertNotIn("board lock:", self.main("status")[1])

    # ---------------------------------------------------------------- where the dashboard sees it

    def test_each_owners_last_contact_with_the_board_is_in_the_week(self):
        sl.log_event("claimed", owner="where-to-turn", job="verify", hold="h1")
        sl.log_event("released", owner="where-to-turn", job="verify", hold="h1", held_minutes=2)
        sl.log_event("busy", owner="schoolopex", job="build", why="memory")
        sl._WEEK.clear()
        w = sl.week()["owners"]
        self.assertEqual(w["where-to-turn"]["last_kind"], "released")
        self.assertEqual(w["schoolopex"]["last_kind"], "busy")
        self.assertIsNotNone(sl.parse_time(w["where-to-turn"]["last_seen"]))

    def test_a_refused_try_is_recorded_where_the_history_can_still_be_written(self):
        elsewhere = os.path.join(self.cwd, "history.jsonl")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HISTORY": elsewhere}), refused(self.home), \
                mock.patch.object(sl, "agent_here", return_value=("codex", "env")):
            with self.assertRaises(sl.BoardError):
                with sl.BoardLock(wait=30):
                    pass
        with open(elsewhere, encoding="utf-8") as f:
            rows = [json.loads(x) for x in f]
        self.assertEqual([(r["kind"], r["agent"], r["folder"]) for r in rows],
                         [("board_unwritable", "codex", self.home)])


if __name__ == "__main__":
    unittest.main()
