"""The board's file and its lock: damage, links, leftovers of a crash, and folders that may not be written."""
import contextlib
import io
import json
import os
import shutil
import subprocess
import tempfile
import threading
import time
import unittest
from unittest import mock

from helpers import NOTE, PYTHON, ROOT, SLEEP, OwnFolder, python

from studiolock import board, cli, jobs, machine, person, process, store, tickets, turns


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
    """Studio Lock's own files can't be made: it keeps the line and gives no permission, so jobs run all the same."""
    ERRORS = (PermissionError(13, "Permission denied"), OSError(30, "Read-only file system"), OSError(28, "No space left on device"))

    def command(self, error, *words):
        """One command while nothing can be made; `error` may be a function that makes files, or refuses to."""
        out = io.StringIO()
        with mock.patch.object(store, "create", side_effect=error), mock.patch.object(jobs, "REFUSED_SECONDS", 0.5), \
                contextlib.redirect_stdout(out):
            code = cli.main(list(words) + (python(NOTE, self.path("ran"), "x") if "--" in words else []))
        return code, out.getvalue()

    def times_ran(self):
        with contextlib.suppress(FileNotFoundError), open(self.path("ran")) as file:
            return len(file.readlines())
        return 0

    def test_a_job_runs_once_before_and_after_the_first_files_are_there(self):
        for files_there in (False, True):
            for error in self.ERRORS:
                for words in (("run", "--"), ("start", "--"), ("run", "phone", "--ticket", "--")):
                    before = self.times_ran()
                    code, out = self.command(error, *words)
                    self.assertEqual((code, self.times_ran() - before), (0, 1), (words, out))
                    self.assertIn(error.strerror, out)
                    self.assertEqual(out.count("runs all the same"), 1, out)
            self.assertEqual(self.sl("run", "--", *python("pass"))[0], 0)
        self.assertEqual((self.board()["holds"], self.board()["queue"]), ([], []))

    def test_its_own_exit_code_is_the_answer(self):
        with mock.patch.object(store, "create", side_effect=self.ERRORS[0]), contextlib.redirect_stdout(io.StringIO()):
            self.assertEqual(cli.main(["run", "--"] + python("raise SystemExit(4)")), 4)

    def test_it_still_waits_for_what_others_use_and_for_the_person(self):
        self.popen("run", "phone", "--", *python(SLEEP, 60))
        self.until(lambda: any(hold.get("job_pid") for hold in self.board()["holds"]))
        code, out = self.command(self.ERRORS[0], "run", "phone", "--wait", "0", "--")
        self.assertEqual((code, self.times_ran()), (75, 0), out)
        self.assertIn("phone is in use by", out)
        for free, answer in ((3.0, 75), (24.0, 0)):     # and for room, whatever this computer has
            with mock.patch.object(turns, "last_readings", return_value=[]), \
                    mock.patch.object(machine, "memory", lambda: dict(machine.NOTHING, total=32.0, free=free)):
                self.assertEqual(self.command(self.ERRORS[0], "run", "--wait", "0", "--")[0], answer, free)
        for mode in ("paused", "glass"):
            with mock.patch("studiolock.person.switch", return_value={"mode": mode, "set": None, "until": None}):
                self.assertEqual(self.command(self.ERRORS[0], "run", "--wait", "0", "--")[0], 75, mode)
        self.assertEqual(self.times_ran(), 1)

    def test_files_that_cant_be_read_either_stop_no_job(self):
        self.assertEqual(self.sl("run", "--", *python("pass"))[0], 0)
        with mock.patch.object(store, "read_text", side_effect=self.ERRORS[0]):
            for words in (("run", "--"), ("start", "--")):
                self.assertEqual(self.command(self.ERRORS[0], *words)[0], 0)
        self.assertEqual(self.times_ran(), 2)

    def for_seconds(self, seconds, error, only=""):
        """A stand-in for store.create that refuses this long, for files with `only` in their path."""
        make, began = store.create, []

        def create(file_path):
            began.append(time.monotonic())
            if only in file_path and time.monotonic() - began[0] < seconds:
                raise error
            return make(file_path)
        return create

    def test_a_refusal_that_passes_costs_no_place_where_others_would_clash(self):
        for error, names, via, wait in ((self.ERRORS[0], ["phone"], "run", 60), (self.ERRORS[0], ["phone"], "run", 0),
                                        (self.ERRORS[2], [], "run", 60), (self.ERRORS[2], [], "ticket", 60)):
            ask = jobs.ask_for("x", "x", names, python("pass"), via=via)
            with mock.patch.object(store, "create", self.for_seconds(4, error)):
                booking = tickets._wait({"id": "t00000000"}, ask) if via == "ticket" else jobs.wait_for_turn(ask, wait)
            self.assertNotIn("unwritten", booking)
            self.assertIn(ask["id"], [hold["id"] for hold in self.board()["holds"]])
            with board.locked():
                board.save(board.empty())

    def test_one_that_stood_in_line_goes_on_trying(self):
        holder = self.popen("run", "phone", "--", *python(SLEEP, 6))
        self.until(lambda: any(hold.get("job_pid") for hold in self.board()["holds"]))
        ask, make, stood = jobs.ask_for("x", "x", ["phone"], python("pass")), store.create, []

        def create(file_path):
            if stood and time.monotonic() - stood[0] < 5:
                raise self.ERRORS[0]
            return make(file_path)
        with mock.patch.object(store, "create", create):
            booking = jobs.wait_for_turn(ask, 60, lambda why: stood.append(time.monotonic()))
        self.assertNotIn("unwritten", booking)
        self.assertEqual(holder.wait(30), 0)

    def test_start_never_makes_a_second_copy(self):
        command = python(SLEEP, 30)
        first = json.loads(self.sl("start", "--json", "--", *command)[1])["ticket"]
        out = io.StringIO()
        with mock.patch.object(store, "create", side_effect=self.ERRORS[0]), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["start", "--json", "--"] + command), 0)
        self.assertEqual(json.loads(out.getvalue())["ticket"], first)
        self.sl("ticket", "cancel", first)

    def test_start_without_room_for_the_ticket_runs_the_job(self):
        code, out = self.command(self.for_seconds(1e9, self.ERRORS[2], os.path.join("tickets", "")), "start", "--")
        self.assertEqual((code, self.times_ran()), (0, 1), out)
        self.assertIn("no ticket can be kept", out)
        self.assertEqual(tickets.every(), [])

    def test_breaking_the_glass_ends_it_too(self):
        self.assertEqual(self.sl("run", "--", *python("pass"))[0], 0)
        turned = threading.Timer(3, lambda: open(person._glass_file(), "w").close())
        turned.start()
        began = time.monotonic()
        with mock.patch.object(store, "create", side_effect=self.ERRORS[0]), contextlib.redirect_stdout(io.StringIO()):
            self.assertNotEqual(cli.main(["run", "--"] + python(SLEEP, 60)), 0)
        self.assertLess(time.monotonic() - began, 30)

    def test_a_claim_says_that_nothing_was_booked(self):
        code, out = self.command(self.ERRORS[0], "claim", "phone", "--pid", str(os.getpid()))
        self.assertEqual(code, 77)
        self.assertIn("NO ACCESS", out)
        self.assertIn("Go on without it", out)

    def test_a_folder_the_system_itself_keeps_closed(self):
        """The real thing, not a stand-in: an access list on Windows, a folder without the right to write elsewhere."""
        self.assertEqual(self.sl("run", "--", *python("pass"))[0], 0)
        note = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, note, True)
        if os.name == "nt":
            who = subprocess.check_output(["whoami"], text=True).strip()
            subprocess.check_call(["icacls", self.home, "/deny", who + ":(OI)(CI)(WD,AD,WEA,WA,DE,DC)"], stdout=subprocess.DEVNULL)
        elif os.getuid() == 0:
            self.skipTest("nothing is closed to this user")
        else:
            os.chmod(self.home, 0o500)
        try:
            for words in (("run",), ("start",)):
                code, out = self.sl(*words, "--", *python(NOTE, os.path.join(note, "ran"), "x"))
                self.assertEqual(code, 0, out)
                self.assertIn("runs all the same", out)
            with open(os.path.join(note, "ran")) as file:
                self.assertEqual(len(file.readlines()), 2)
        finally:
            if os.name == "nt":
                subprocess.call(["icacls", self.home, "/remove:d", who], stdout=subprocess.DEVNULL)
            else:
                os.chmod(self.home, 0o700)

    def test_after_the_job_ran_its_own_exit_code_is_the_answer(self):
        out = io.StringIO()
        with mock.patch.object(jobs, "_give_back", side_effect=PermissionError(13, "Permission denied")), \
                mock.patch.object(jobs, "_pass_signals_on"), contextlib.redirect_stdout(out):
            self.assertEqual(cli.main(["run", "--"] + python("raise SystemExit(4)")), 4)


@unittest.skipUnless(os.name == "nt", "how Windows answers")
class Windows(OwnFolder):
    def test_only_a_clear_answer_makes_a_process_gone(self):
        from studiolock import windows
        now, before = windows.start_time(os.getpid()), windows._computer_started() - 2 * windows.CLOCK_MARGIN
        self.assertGreater(now, windows._computer_started())
        for error, started, runs in ((87, now, False), (87, None, False), (5, now, True), (5, None, True), (5, before, False),
                                     (5, before + 1.5 * windows.CLOCK_MARGIN, True), (8, now, True), (8, before, True)):
            with mock.patch.object(windows, "kernel32", mock.Mock(wraps=windows.kernel32, OpenProcess=lambda *asked: None)), \
                    mock.patch.object(windows.ctypes, "get_last_error", lambda: error):
                self.assertEqual(process.is_running(4321, started), runs, (error, started))

    def test_an_exit_code_with_the_highest_bit_comes_through(self):
        crash = python("import os; os._exit(-1073741819)")      # 0xC0000005, an access violation
        self.assertEqual(subprocess.run(crash).returncode, 0xC0000005)
        self.assertEqual(self.sl("run", "--", *crash)[0], 0xC0000005)

    def test_what_git_bash_starts_is_measured_too(self):
        """npm there is a script: it hands over to another program and ends, so nothing points back to the job."""
        folder = os.path.dirname(shutil.which("git") or "")             # Git's cmd, bin or mingw64/bin
        bash = next(filter(os.path.exists, (os.path.join(folder, *up, "bin", "bash.exe") for up in ([".."], ["..", ".."]))), None)
        if not bash:
            self.skipTest("Git Bash isn't here")
        with open(self.path("npm"), "w", newline="\n") as file:
            file.write("#!/bin/sh\nexec '%s' '%s'\n" % (PYTHON.replace("\\", "/"), self.path("eat.py").replace("\\", "/")))
        with open(self.path("eat.py"), "w") as file:
            file.write("import time; block = bytearray(b'x' * (400 * 2 ** 20)); time.sleep(5)")
        script = self.path("npm").replace("\\", "/")
        self.assertEqual(self.sl("run", "--", bash, "-lc", "'%s' 2>&1 | tail -5" % script)[0], 0)
        self.assertGreater(self.history()[-1]["peak_mem_gb"], 0.35)


if __name__ == "__main__":
    unittest.main()
