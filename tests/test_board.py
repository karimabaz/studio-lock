"""The board's file and its lock: damage, links, leftovers of a crash, and folders that may not be written."""
import contextlib
import io
import os
import subprocess
import time
import unittest
from unittest import mock

from helpers import ROOT, OwnFolder, python

from studiolock import board, cli, jobs, process, store

NOTE = "import sys; open(sys.argv[1], 'a').write('x')"
SLEEP = "import sys, time; time.sleep(float(sys.argv[1]))"


class Lock(OwnFolder):
    def touch(self, name, text=""):
        with open(self.path(name), "w") as file:
            file.write(text)

    def test_a_leftover_of_a_crash_never_keeps_the_board_locked_while_a_job_runs(self):
        self.touch("board.json.lock.break")
        self.popen("run", "--", *python(SLEEP, 30))
        self.until(lambda: any(hold.get("job_pid") for hold in self.board()["holds"]), 10)
        begun = time.monotonic()
        with board.locked(wait=5):
            pass
        self.assertLess(time.monotonic() - begun, 3)

    def test_a_lock_that_would_not_go_is_removed_by_the_next_look(self):
        refuse, remove = [True], os.remove

        def refusing(name, *more):
            if refuse and str(name).endswith("board.json.lock"):
                raise PermissionError(13, "open elsewhere")
            return remove(name, *more)
        with mock.patch.object(os, "remove", refusing):
            with board.locked():
                pass
            self.assertTrue(os.path.exists(self.path("board.json.lock")))
            refuse.clear()
            with board.locked(wait=5):
                pass
        self.assertFalse(os.path.exists(self.path("board.json.lock")))

    def test_the_lock_of_a_dead_process_is_taken_and_of_a_live_one_never(self):
        ended = subprocess.Popen(python("pass"))
        ended.wait()
        self.touch("board.json.lock", "%d abc" % ended.pid)
        with board.locked(wait=5):
            pass
        self.touch("board.json.lock", "%d abc %s" % (os.getpid(), process.start_time(os.getpid())))
        os.utime(self.path("board.json.lock"), (1, 1))   # however old it is
        with self.assertRaises(board.BoardError):
            with board.locked(wait=1):
                pass

    def test_forty_changes_from_four_programs_are_all_there(self):
        code = ("import sys; sys.path.insert(0, sys.argv[1])\nfrom studiolock import board\nfor n in range(10):\n"
                "    with board.locked():\n        now = board.load(); now['down'][sys.argv[2] + str(n)] = {}; board.save(now)")
        writers = [subprocess.Popen(python(code, ROOT, name)) for name in "abcd"]
        self.assertEqual([writer.wait(60) for writer in writers], [0] * 4)
        self.assertEqual(len(self.board()["down"]), 40)


class Refused(OwnFolder):
    """Studio Lock's own files can't be made or read: plain words and the right exit code, never a traceback."""

    def command(self, error, words=("run", "--")):
        out = io.StringIO()
        with mock.patch.object(store, "create", side_effect=error), contextlib.redirect_stdout(out):
            code = cli.main(list(words) + (python(NOTE, self.path("ran")) if "--" in words else []))
        self.assertFalse(os.path.exists(self.path("ran")))
        return code, out.getvalue()

    def test_a_sandbox_gets_no_access_before_and_after_the_first_files_are_there(self):
        for error in (PermissionError(13, "Permission denied"), OSError(30, "Read-only file system")):
            for words in (("run", "--"), ("start", "--"), ("claim", "phone", "--pid", str(os.getpid())), ("status",)):
                code, out = self.command(error, words)
                self.assertEqual(code, 77, words)
                self.assertIn("NO ACCESS", out)

    def test_any_other_trouble_with_the_files_is_75_and_nothing_ran(self):
        code, out = self.command(OSError(28, "No space left on device"))
        self.assertEqual(code, 75)
        self.assertIn("No space left on device. Nothing ran", out)

    def test_after_the_job_ran_its_own_exit_code_is_the_answer(self):
        out = io.StringIO()
        with mock.patch.object(jobs, "_give_back", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch.object(jobs, "_pass_signals_on"), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["run", "--"] + python("raise SystemExit(4)")), 4)


if __name__ == "__main__":
    unittest.main()
