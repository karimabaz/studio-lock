"""The board's file and its lock: damage, links, leftovers of a crash, and folders that may not be written."""
import contextlib
import io
import json
import os
import subprocess
import time
import unittest
from unittest import mock

from helpers import ROOT, OwnFolder, python

from studiolock import board, cli, jobs, person, process, store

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


class Damage(OwnFolder):
    def write(self, holds=(), queue=()):
        with open(self.path("board.json"), "w") as file:
            json.dump({"version": 3, "holds": list(holds), "queue": list(queue), "down": {}}, file)

    def test_a_booking_without_an_id_is_damage_and_reset_board_mends_it(self):
        self.write(holds=[{"owner": "x", "job": "x"}])
        code, out = self.sl("run", "--", *python("pass"))
        self.assertEqual(code, 75)
        self.assertIn("is damaged, so nothing starts", out)
        with mock.patch.object(person, "says_yes", return_value=True), contextlib.redirect_stdout(io.StringIO()):
            self.assertFalse(cli.main(["reset-board"]))
        self.assertTrue(any(".damaged-" in name for name in os.listdir(self.home)))
        self.assertEqual(self.sl("run", "--", *python("pass"))[0], 0)

    def test_a_damaged_board_is_replaced_by_the_copy_of_the_last_change(self):
        self.popen("run", "phone", "--", *python(SLEEP, 30))
        self.until(lambda: any(hold.get("job_pid") for hold in self.board()["holds"]))
        for text in ("", "{", "\0" * 500, "[]"):
            with board.locked(), open(self.path("board.json"), "w") as file:
                file.write(text)
            self.assertEqual(self.sl("run", "phone", "--wait", 0, "--", *python("pass"))[0], 75)
            self.assertEqual(len(self.board()["holds"]), 1)

    def test_a_board_that_can_not_be_read_now_is_not_damaged(self):
        self.write(holds=[dict(board.identity(os.getpid()), id="x", owner="x", job="x")])
        with mock.patch.object(store, "read_text", side_effect=OSError(24, "Too many open files")):
            with self.assertRaises(board.BoardError) as raised:
                board.load()
        self.assertEqual(raised.exception.kind, "disk")
        self.assertEqual([name for name in os.listdir(self.home) if "damaged" in name], [])
        self.assertEqual(len(board.load()["holds"]), 1)

    def test_the_copy_is_on_the_disk_before_the_board_changes(self):
        done, fsync, replace = [], os.fsync, os.replace
        with mock.patch.object(os, "fsync", lambda number: done.append("on disk") or fsync(number)), \
                mock.patch.object(os, "replace", lambda *names: done.append(os.path.basename(names[1])) or replace(*names)):
            board.save(board.empty())
        self.assertEqual(done, ["on disk", "board.json.copy", "board.json"])

    def test_an_older_versions_waiting_job_without_an_id_is_no_trouble(self):
        """Studio Lock 3 and the full version 4 give an id to what runs, never to what waits."""
        self.write(queue=[{"owner": "x", "job": "x", "since": store.now_text(), "seen": store.now_text(), "resources": []}])
        for words in (("run", "--", *python("pass")), ("status",), ("start", "--", *python("pass"))):
            self.assertEqual(self.sl(*words)[0], 0, words)
        self.assertEqual([ask["owner"] for ask in self.board()["queue"]], ["x"])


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


@unittest.skipUnless(os.name == "nt", "how Windows answers")
class Windows(OwnFolder):
    def test_only_a_clear_answer_makes_a_process_gone(self):
        from studiolock import windows
        now, before = windows.start_time(os.getpid()), windows._computer_started() - 1
        self.assertGreater(now, windows._computer_started())
        for error, started, runs in ((87, now, False), (87, None, False), (5, now, True), (5, None, True), (5, before, False),
                                     (8, now, True), (8, before, True)):
            with mock.patch.object(windows, "kernel32", mock.Mock(wraps=windows.kernel32, OpenProcess=lambda *asked: None)), \
                    mock.patch.object(windows.ctypes, "get_last_error", lambda: error):
                self.assertEqual(process.is_running(4321, started), runs, (error, started))

    def test_an_exit_code_with_the_highest_bit_comes_through(self):
        crash = python("import os; os._exit(-1073741819)")      # 0xC0000005, an access violation
        self.assertEqual(subprocess.run(crash).returncode, 0xC0000005)
        self.assertEqual(self.sl("run", "--", *crash)[0], 0xC0000005)


if __name__ == "__main__":
    unittest.main()
