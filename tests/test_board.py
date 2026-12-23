"""The board's file and its lock: damage, links, leftovers of a crash, and folders that may not be written."""
import os
import subprocess
import time
import unittest
from unittest import mock

from helpers import ROOT, OwnFolder, python

from studiolock import board, process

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


if __name__ == "__main__":
    unittest.main()
