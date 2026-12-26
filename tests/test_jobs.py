"""Real jobs in real processes: each runs once, things go to one at a time, and nothing is left behind whoever dies."""
import hashlib
import json
import os
import signal
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

from helpers import NOTE, PROGRAM, PYTHON, ROOT, SLEEP, SMALL_COMPUTER, OwnFolder, python

from studiolock import board, cli, jobs, machine, person, process, report, store, tickets, turns

WINDOWS = os.name == "nt"
GROW = """import os, sys, time
kept, block = [], os.urandom(25 * 2 ** 20)              # nothing a system could squeeze
for step in range(int(sys.argv[1])):
    kept.append(bytearray(block)); time.sleep(float(sys.argv[2]))
time.sleep(float(sys.argv[3]))"""


class Running(OwnFolder):
    def test_a_job_keeps_its_own_output_and_exit_code(self):
        code, out = self.sl("run", "--", *python("print('hello'); raise SystemExit(7)"))
        self.assertEqual((code, out.strip()), (7, "hello"))
        row, = self.history()
        self.assertEqual((row["outcome"], row["exit_code"]), ("failed", 7))
        self.assertEqual(self.board()["holds"], [])

    def test_a_job_and_what_it_starts_run_below_normal_priority(self):
        """On Windows even a program that asks for normal priority."""
        show = "import ctypes; k = ctypes.windll.kernel32; print(k.GetPriorityClass(ctypes.c_void_p(-1)))" if WINDOWS else \
            "import os; print(os.nice(0))"
        start = "import subprocess, sys; subprocess.call([sys.executable, '-c', sys.argv[1]], creationflags=int(sys.argv[2]))"
        code, out = self.sl("run", "--", *python(start, show, 0x20 if WINDOWS else 0))
        self.assertEqual(code, 0, out)
        self.assertEqual(int(out), 0x4000 if WINDOWS else os.nice(0) + 5)

    def test_a_command_that_does_not_exist_leaves_nothing_booked(self):
        code, out = self.sl("run", "--", "no-such-program-here")
        self.assertEqual(code, 127)
        self.assertIn("could not be started", out)
        self.assertEqual(self.board()["holds"], [])

    def test_a_thing_goes_to_one_job_at_a_time_and_the_next_gets_it(self):
        log = self.path("log.txt")
        code = "import sys, time; f = open(sys.argv[1], 'a'); f.write('in\\n'); f.flush(); time.sleep(.4); f.write('out\\n')"
        jobs = [self.popen("run", "phone", "--job", "j%d" % n, "--wait", 2, "--", *python(code, log)) for n in range(4)]
        self.assertEqual([job.wait(60) for job in jobs], [0] * 4)
        with open(log) as file:
            self.assertEqual(file.read().split(), ["in", "out"] * 4)

    def test_busy_is_75_with_the_reason_and_nothing_ran(self):
        holder = self.popen("run", "phone", "--job", "holder", "--", *python(SLEEP, 30))
        self.until(lambda: self.board()["holds"])
        code, out = self.sl("run", "phone", "--wait", 0, "--", *python(NOTE, self.path("ran"), "x"))
        self.assertEqual(code, 75)
        self.assertIn("phone is in use by holder", out)
        self.assertFalse(os.path.exists(self.path("ran")))
        self.assertIsNone(holder.poll())

    def test_twelve_at_once_each_run_once(self):
        logs = [self.path("log-%d" % n) for n in range(12)]     # one each: Windows may lose one of two lines written at once
        jobs = [self.popen("run", "--job", "same", "--wait", 5, "--", *python(NOTE, log, "ran")) for log in logs]
        self.assertEqual([job.wait(120) for job in jobs], [0] * 12)
        for log in logs:
            with open(log) as file:
                self.assertEqual(file.read().split(), ["ran"])
        self.assertEqual(self.board()["holds"] + self.board()["queue"], [])

    def test_an_agent_that_left_holds_nobody_back_and_finds_its_place_again(self):
        self.popen("run", "phone", "--job", "holder", "--", *python(SLEEP, 3))
        self.until(lambda: self.board()["holds"])
        self.assertEqual(self.sl("run", "phone", "--job", "first", "--wait", 0, "--", *python("pass"))[0], 75)
        asked = self.board()["queue"][0]
        second = self.popen("run", "phone", "--job", "second", "--wait", 1, "--", *python(SLEEP, 3))
        self.until(lambda: any(hold["job"] == "second" for hold in self.board()["holds"]))
        again = self.popen("run", "phone", "--job", "first", "--wait", 1, "--", *python("pass"))
        self.until(lambda: any(ask["pid"] != asked["pid"] for ask in self.board()["queue"]))
        self.assertEqual([ask["since"] for ask in self.board()["queue"]], [asked["since"]])
        self.assertEqual([second.wait(30), again.wait(30)], [0, 0])

    def test_a_claim_held_all_day_is_no_running_job(self):
        me = board.identity(os.getpid())
        with board.locked():
            now = board.load()
            now["holds"].append(dict(me, id="day", owner="x", app="x", job="phone", type="other", task_type="other", mem_gb=6,
                                     resources=["phone"], started="2026-01-01T00:00:00+00:00", via="claim"))
            board.save(now)
        code, out = self.sl("run", "--wait", 0, "--", *python("pass"), program=SMALL_COMPUTER, PRETEND_GB="2.5")
        self.assertEqual(code, 0, out)

    def test_an_ask_from_inside_a_job_lends_nothing_to_the_same_ask_from_outside(self):
        """Tried inside a job first, it needs no room and passes the person's pause; the same command later is a new job."""
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        same = ["run", "phone", "--job", "same", "--wait", "0", "--"] + python("pass")
        self.assertEqual(self.sl("run", "--job", "around", "--", PYTHON, PROGRAM, *same)[0], 75)
        self.assertEqual(self.sl("release")[0], 0)
        person.set_switch("paused")
        code, out = self.sl(*same)
        self.assertEqual(code, 75)
        self.assertIn("paused", out)

    def test_a_job_shows_which_ai_tool_runs_it(self):
        marks = [mark for mark, _ in jobs.AGENTS]
        for mark, name in (("CODEX_THREAD_ID", "Codex"), ("ANTIGRAVITY_AGENT", "Antigravity"), (None, None)):
            with mock.patch.dict(os.environ, {mark: "1"} if mark else {}):
                for other in set(marks) - {mark}:
                    os.environ.pop(other, None)
                self.assertEqual(jobs.ask_for("x", "x")["agent"], name)
        code = self.sl("run", "--job", "marked", "--", *python("pass"), CODEX_THREAD_ID="1", CLAUDE_CODE_CHILD_SESSION="")[0]
        self.assertEqual((code, report.finished(1)[-1]["agent"]), (0, "Codex"))

    def test_up_clears_what_an_older_version_marked_as_down(self):
        with board.locked():
            now = board.load()
            now["down"]["phone"] = {"why": "unplugged", "since": store.now_text()}
            board.save(now)
        code, out = self.sl("run", "phone", "--wait", 0, "--", *python("pass"))
        self.assertEqual(code, 75)
        self.assertIn("phone is down: unplugged", out)
        self.assertEqual(self.sl("up", "phone")[0], 0)
        self.assertEqual(self.sl("run", "phone", "--wait", 0, "--", *python("pass"))[0], 0)

    def test_old_options_are_taken_without_a_word_and_swallow_no_thing(self):
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        old = ("--minutes", 5, "--type", "test", "--cpu", 2, "--mem", 4, "--priority", "low", "--agent", "x", "--overnight")
        for words in (("--pausable", "phone"), ("--pausable", "yes", "phone"), ("--pausable=no", "phone"), ("phone", "--pausable")):
            self.assertEqual(self.sl("run", *words, *old, "--wait", 0, "--", *python("pass"))[0], 75, words)
        code, out = self.sl("run", *old, "--pausable", "yes", "--", *python("print(1)"))
        self.assertEqual((code, out.split()), (0, ["1"]))

    def test_two_that_asked_at_the_very_same_moment_do_not_block_each_other(self):
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        asks = [jobs.ask_for("x", name, ["phone"], python(name)) for name in ("one", "two", "three")]
        for ask in asks:
            ask["at"] = asks[0]["at"]
            self.assertIsNone(turns.take(ask))
        self.assertEqual(self.sl("release")[0], 0)
        started = [ask["job"] for _ in range(3) for ask in asks if turns.take(ask)]
        self.assertEqual(len(started), 1)

    def test_moving_works_between_asks_of_the_same_moment_too(self):
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        asks = [jobs.ask_for("x", str(n), ["phone"], python(str(n))) for n in range(4)]
        for ask in asks:
            ask["at"] = asks[0]["at"]
            turns.take(ask)

        def line():
            return [ask["id"] for ask in turns.waiting(board.load())]
        for mine, before in ((3, 0), (0, 2), (1, 0), (2, 1)):
            wanted = line()
            mine, before = wanted[mine], wanted[before]
            wanted.remove(mine)
            wanted.insert(wanted.index(before), mine)
            turns.move(mine, before)
            for ask in asks:                            # everyone looks again: the order stays
                turns.take(ask)
            self.assertEqual(line(), wanted)

    def test_a_line_where_nothing_happens_only_reads(self):
        """However long it is, and though the reasons have new numbers at each look."""
        room = jobs.ask_for("x", "runs", [], python("runs"))
        self.assertTrue(turns.take(room))
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        asks = []
        for length in (2, 10, 45):
            while len(asks) < length:
                asks.append(jobs.ask_for("x", str(len(asks)), ["phone"] if len(asks) % 2 else [], python(str(len(asks)))))
                asks[-1]["mem_gb"] = 1e6
                turns.take(asks[-1])
            reading, reasons = turns.last_readings()[-1], set()
            for look in range(4):
                store.write_json(store.path("computer.json"), [dict(reading, time=time.time(), free=8.0 - look)])
                with mock.patch.object(store, "write_text", side_effect=AssertionError("a look wrote")), \
                        mock.patch.object(turns, "LOOK_SECONDS", 60.0), \
                        mock.patch.object(board, "locked", side_effect=AssertionError("a look took the lock")):
                    for ask in asks:
                        self.assertIsNone(turns.take(ask))
                reasons.add(asks[0]["why"])
            self.assertEqual(len(reasons), 4)
            waiting = report.document()["waiting"]
            self.assertEqual([one["name"] for one in waiting], [ask["id"] for ask in asks])
            self.assertIn("phone is in use by a claim", waiting[1]["why"])
            self.assertIn("GB is free", waiting[0]["why"])

    def test_who_still_waits_is_written_down_for_the_whole_line_at_once(self):
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        asks = [jobs.ask_for("x", str(n), ["phone"], python(str(n))) for n in range(5)]
        for ask in asks:
            turns.take(ask)
        now, long_ago = board.load(), "2020-01-01T00:00:00+00:00"
        for one in now["queue"]:
            one["seen"] = long_ago
        board.save(now)
        with mock.patch.object(board, "save", side_effect=board.save) as save:
            for ask in asks:
                turns.take(ask)
        self.assertEqual(save.call_count, 1)
        self.assertNotIn(long_ago, [one["seen"] for one in self.board()["queue"]])

    def test_of_two_that_return_for_one_job_together_only_the_first_gets_its_old_place(self):
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        gone, between, first, second = (jobs.ask_for("x", name, ["phone"], python(name)) for name in ("a", "b", "a", "a"))
        second["at"] += 1                               # (Windows' clock may give all four the same time)
        between["at"] = gone["at"] + 0.001
        turns.take(gone)
        turns.take(between)
        now = board.load()
        now["queue"][0].update(pid=2 ** 22 + 5, pid_start=1)        # the agent that asked first has left
        board.save(now)
        locked, came = board.locked, []

        def first_the_other(*words):                    # both have looked; the other one is quicker to the lock
            if not came:
                came.append(first)
                turns.take(first)
            return locked(*words)
        with mock.patch.object(turns, "LOOK_SECONDS", 60.0), mock.patch.object(board, "locked", side_effect=first_the_other):
            turns.take(second)
        self.assertEqual([ask["id"] for ask in turns.waiting(board.load())], [first["id"], between["id"], second["id"]])

    def test_a_program_that_is_stopped_holds_nobody_back_and_keeps_its_place(self):
        """Ctrl+Z, or a suspended agent: it lives, but doesn't take its turn."""
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        stopped, second, third = (jobs.ask_for("x", name, ["phone"], python(name)) for name in "abc")
        second["at"], third["at"] = stopped["at"] + 0.001, stopped["at"] + 0.002
        with mock.patch.multiple(turns, FROZEN_SECONDS=1.0, LOOK_SECONDS=0.1):
            for ask in (stopped, second, third):
                turns.take(ask)
            jobs.release(jobs.project(), everything=True)
            until, booking = time.monotonic() + 0.8, None
            while time.monotonic() < until:
                self.assertIsNone(turns.take(second))
                time.sleep(0.05)
            booking = self.until(lambda: turns.take(second), 5)
            waiting = report.document()["waiting"]
            self.assertEqual([one["name"] for one in waiting], [stopped["id"], third["id"]])
            self.assertIn("stopped answering", waiting[0]["why"])
            self.assertIsNone(turns.take(stopped))      # it goes on: not its turn now, but its old place again
            jobs._give_back(booking, "ok")
            time.sleep(0.2)
            self.assertIsNone(turns.take(third))
            self.assertTrue(turns.take(stopped))

    def test_one_who_looks_just_as_its_time_runs_out_still_gets_its_turn(self):
        """The 30 seconds may end between any two looks at the clock."""
        turns.take()
        reading = turns.last_readings()[-1]
        for looks_before in range(5):
            ask = jobs.ask_for("x", "x", [], python("pass"))
            over = [set()] * looks_before + [{ask["id"]}] * 9
            store.write_json(store.path("computer.json"), [dict(reading, time=time.time(), ready={ask["id"]: 0.0})])
            with mock.patch.object(turns, "LOOK_SECONDS", 60.0), mock.patch.object(turns, "_passed_over", side_effect=over):
                self.assertTrue(turns.take(ask))
            board.save(board.empty())

    def test_a_slow_computer_makes_nobody_lose_a_turn(self):
        """Nobody comes by for longer than a stopped program is waited for."""
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid())[0], 0)
        first, second = (jobs.ask_for("x", name, ["phone"], python(name)) for name in "ab")
        second["at"] = first["at"] + 0.001
        with mock.patch.multiple(turns, FROZEN_SECONDS=1.0, LOOK_SECONDS=0.1, READINGS_KEPT_SECONDS=0.5):
            turns.take(first)
            turns.take(second)
            jobs.release(jobs.project(), everything=True)
            self.assertIsNone(turns.take(second))
            time.sleep(1.5)
            self.assertIsNone(turns.take(second))
            self.assertTrue(turns.take(first))

    def test_a_busy_board_is_one_more_reason_to_wait(self):
        busy, ask = board.BoardError("another program is changing the board"), jobs.ask_for("x", "x", [], python("pass"))
        told = []
        with mock.patch.object(turns, "take", side_effect=[busy, busy, "the booking"]):
            self.assertEqual(jobs.wait_for_turn(ask, 60, told.append), "the booking")
        self.assertEqual(told, [str(busy)])
        for error, seconds in ((busy, 0), (board.BoardError("the board is damaged", "damaged"), 60)):
            with mock.patch.object(turns, "take", side_effect=error), self.assertRaises(board.BoardError):
                jobs.wait_for_turn(ask, seconds)

    def test_a_port_somebody_else_listens_on_is_not_given_out(self):
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            code, out = self.sl("run", "port-%d" % other.getsockname()[1], "--wait", 0, "--", *python("pass"))
        self.assertEqual(code, 75)
        self.assertIn("outside Studio Lock", out)

    def test_a_port_is_only_tried_by_the_holder_of_the_lock_and_not_by_everyone_every_time(self):
        """On Windows trying a port takes it for a moment, and the job that just got it would find it in use."""
        with socket.socket() as other:
            other.bind(("127.0.0.1", 0))
            other.listen()
            port = other.getsockname()[1]
            asks = [jobs.ask_for("x", str(n), ["port-%d" % port], python(str(n))) for n in range(45)]
            for ask in asks:
                turns.take(ask)
            os.remove(self.path("computer.json"))
            turns.take()                                # a new reading, which says that the port is in use
            with mock.patch.object(turns, "LOOK_SECONDS", 60.0), \
                    mock.patch.object(machine, "port_in_use", side_effect=AssertionError("a look tried the port")), \
                    mock.patch.object(board, "locked", side_effect=AssertionError("a look took the lock")):
                for ask in asks:
                    self.assertIsNone(turns.take(ask))
                    self.assertIn("outside Studio Lock", ask["why"])
                self.assertIn("outside Studio Lock", report.document()["waiting"][0]["why"])
        os.remove(self.path("computer.json"))
        in_use, tried_with = machine.port_in_use, []
        with mock.patch.object(machine, "port_in_use", lambda number: tried_with.append(
                os.path.exists(self.path("board.json.lock"))) or in_use(number)):
            self.assertEqual(len([ask for ask in asks if turns.take(ask)]), 1)
        self.assertEqual(set(tried_with), {True})


class Inside(OwnFolder):
    """A job's command may call Studio Lock itself: it never waits for the job around it."""

    def nested(self, *things):
        """run THING[0] -- run THING[1] -- ... -- print"""
        command = python("print('the innermost ran')")
        for thing in reversed(things):
            command = [PYTHON, PROGRAM, "run", thing, "--wait", "0", "--"] + command
        return command[2:]

    def test_for_a_thing_its_own_job_has_and_for_one_further_out(self):
        for things in (["phone", "phone"], ["phone", "port-47111", "phone"], ["a", "b", "c", "a", "b"]):
            code, out = self.sl(*self.nested(*things))
            self.assertEqual((code, out.strip()), (0, "the innermost ran"), things)

    def test_it_goes_on_while_the_person_paused_new_jobs(self):
        waits_then_asks = "import subprocess, sys, time; time.sleep(1); sys.exit(subprocess.call(sys.argv[1:]))"
        inner = [PYTHON, PROGRAM] + self.nested("port-47112")
        run = self.popen("run", "phone", "--", *python(waits_then_asks, *inner))
        self.until(lambda: self.board()["holds"])
        person.set_switch("paused")
        self.assertEqual(run.wait(30), 0)
        self.assertEqual(self.sl("run", "--wait", 0, "--", *python("pass"))[0], 75)


class WhoDies(OwnFolder):
    """The design's table: what happens when each of them dies."""

    def job_pid(self):
        return self.until(lambda: next((hold.get("job_pid") for hold in self.board()["holds"]), None))

    def free(self):
        return self.sl("run", "phone", "--wait", 0, "--", *python("pass"))[0] == 0

    def test_the_runner_dies_and_the_booking_lives_as_long_as_the_job(self):
        run = self.popen("run", "phone", "--", *python(SLEEP, 4))
        pid = self.job_pid()
        run.kill()
        run.wait()
        self.assertFalse(self.free())
        self.until(lambda: not process.is_running(pid))
        self.assertTrue(self.free())
        self.assertEqual(self.history()[0]["outcome"], "lost")

    def test_the_runner_dies_between_its_jobs_start_and_the_jobs_place_on_the_board(self):
        """The job then never runs, or runs with its booking: never beside the next one that gets the phone."""
        killed = """import os, signal, subprocess, sys, time
sys.path.insert(0, sys.argv.pop(1))
from studiolock import __main__, process, turns
name, runner, taken = turns.name_process, os.getpid(), sys.argv.pop(1)
def after_the_runner_was_killed(*words):
    if os.name == "nt":
        os._exit(9)
    os.kill(runner, signal.SIGKILL)
    while process.is_running(runner):
        time.sleep(0.01)
    if taken:
        subprocess.run([sys.executable, *taken.split("|")], check=True, stdout=subprocess.DEVNULL)
    name(*words)
turns.name_process = after_the_runner_was_killed
__main__.start()"""
        job = "import sys, time; f = open(sys.argv[1], 'a', 1); f.write('in\\n'); time.sleep(1); f.write('out\\n')"
        next_one = [PROGRAM, "run", "phone", "--wait", "1", "--"] + python(NOTE, self.path("log"), "next")
        for taken in ("", "|".join(next_one[:-3] + ["import sys; open(sys.argv[1], 'a').write('next\\n')", self.path("log")])):
            run = subprocess.Popen(python(killed, ROOT, taken, "run", "phone", "--", *python(job, self.path("log"))),
                                   stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            self.started.append(run)
            run.wait(60)
            self.assertEqual(self.sl(*next_one[1:])[0], 0)
            run.stdout.read()                           # until the job, if there is one, has ended too
            with open(self.path("log")) as file:
                log = file.read().split()
            os.remove(self.path("log"))
            self.assertIn(log, (["next", "next"],) if taken and not WINDOWS else (["in", "out", "next"], ["next"]))

    def test_a_paused_job_whose_runner_died_goes_on(self):
        run = self.popen("run", "--job", "held", "--", *python(SLEEP, 2))
        self.job_pid()
        with board.locked():
            now = board.load()
            hold = now["holds"][0]
            turns.pause(now, hold)
            board.save(now)
            run.kill()                                  # while the board is held, so its own look can't resume the job
            run.wait()
            time.sleep(3)
            self.assertTrue(process.is_running(hold["job_pid"], hold["job_pid_start"]), "it was not paused")
        self.until(lambda: self.sl("status")[0] in (0, 1) and not process.is_running(hold["job_pid"]), 30, "it stayed paused")

    def test_a_board_that_is_gone_leaves_no_job_paused(self):
        run = self.popen("run", "phone", "--", *python(SLEEP, 2))
        self.job_pid()
        with board.locked():
            now = board.load()
            turns.pause(now, now["holds"][0])
            board.save(board.empty())                   # what reset-board does
        self.until(lambda: run.poll() is not None, 20, "it stayed paused")

    def test_a_claim_ends_with_its_process(self):
        holder = subprocess.Popen(python(SLEEP, 30))
        self.started.append(holder)
        self.assertEqual(self.sl("claim", "phone", "--pid", holder.pid)[0], 0)
        self.assertFalse(self.free())
        holder.kill()
        holder.wait()
        self.assertTrue(self.free())
        self.assertEqual(self.history()[0]["outcome"], "ok")        # its usual end; "lost" is a job whose runner died

    def test_a_claim_that_got_busy_blocks_nobody(self):
        holder = self.popen("run", "phone", "--", *python(SLEEP, 2))
        self.until(lambda: self.board()["holds"])
        self.assertEqual(self.sl("claim", "phone", "--pid", os.getpid(), "--wait", 0)[0], 75)
        holder.wait()
        self.assertTrue(self.free(), "the claim nobody waits for holds the phone")

    def test_the_process_a_claim_waits_for_ends(self):
        self.popen("run", "phone", "--", *python(SLEEP, 60))
        self.until(lambda: self.board()["holds"])
        claimed = subprocess.Popen(python(SLEEP, 60))
        self.started.append(claimed)
        claim = self.popen("claim", "phone", "--pid", claimed.pid, "--wait", 5)
        self.until(lambda: self.board()["queue"])
        claimed.kill()
        claimed.wait()
        self.assertEqual(claim.wait(20), 2)
        self.assertIn(b"has ended, so nothing was booked", claim.stdout.read())
        self.assertEqual((len(self.board()["holds"]), self.board()["queue"]), (1, []))

    def test_a_process_id_used_again_is_not_the_old_process(self):
        me = board.identity(os.getpid())
        with board.locked():
            now = board.load()
            now["holds"].append(dict(me, pid_start=me["pid_start"] - 5, id="old", owner="x", app="x", job="old", type="other",
                                     task_type="other", resources=["phone"], mem_gb=1, started=store.now_text(), via="claim"))
            board.save(now)
        self.assertTrue(self.free())

    def test_a_computer_that_changed_its_name_still_knows_its_jobs(self):
        ended = subprocess.Popen(python("pass"))
        ended.wait()
        self.assertFalse(board.owner_lives({"pid": ended.pid, "host": "its-name-on-another-network"}))
        here = dict(board.identity(os.getpid()), id="x", host="its-name-on-another-network")
        self.assertTrue(board.owner_lives(here))
        child = subprocess.Popen(python(SLEEP, 30))
        self.started.append(child)
        self.assertIn(child.pid, turns.processes(dict(here, job_pid=child.pid, job_pid_start=process.start_time(child.pid))))

    def test_the_computer_started_again(self):
        if not board.boot():
            self.skipTest("start times never repeat on this system")
        self.assertFalse(board.owner_lives(dict(board.identity(os.getpid()), boot="another start-up")))

    def test_a_signal_never_goes_to_whoever_has_the_jobs_id_later(self):
        child = process.Child(python("pass"), turns.group_name("x"), dict(os.environ))
        child.wait()
        with mock.patch.object(process, "_look", return_value=1), \
                mock.patch.object(os, "kill") as kill:      # the id lives on as another process
            child.pass_on(signal.SIGTERM)
        kill.assert_not_called()

    @unittest.skipIf(WINDOWS, "Windows has no signal to pass on")
    def test_a_signal_to_end_reaches_the_job(self):
        run = self.popen("run", "--", *python(SLEEP, 30))
        pid = self.job_pid()
        run.send_signal(signal.SIGTERM)
        self.assertEqual(run.wait(20), 128 + signal.SIGTERM)
        self.assertFalse(process.is_running(pid))
        self.assertEqual(self.board()["holds"], [])


class Trouble(OwnFolder):
    """Studio Lock's own files fail while a job runs: the job goes on, keeps its booking and ends as it ended."""

    def run_here(self, command, started=lambda child: None):
        booking = jobs.wait_for_turn(jobs.ask_for("x", "job", ["phone"], command), 5)
        return booking, jobs.run(booking, command, started=started)

    def test_what_fails_after_the_start_neither_frees_the_booking_nor_changes_the_end(self):
        seen = []

        def started(child):
            seen.append(child)
            raise OSError(28, "the disk is full")
        with mock.patch.object(jobs, "_pass_signals_on", side_effect=OSError("no signals")):
            code = self.run_here(python("import sys, time; time.sleep(1); sys.exit(5)"), started)[1]
        self.assertEqual((code, len(seen)), (5, 1))
        self.assertFalse(process.is_running(seen[0].pid, seen[0].started))
        self.assertEqual((self.board()["holds"], self.history()[-1]["exit_code"]), ([], 5))

    def test_a_ticket_that_can_not_be_saved_waits_on_and_ends_right(self):
        """Its file refuses every save but the first while it waits and starts; the end is saved."""
        save, refusals = tickets._save, []

        def failing(ticket, tries=1):
            if tries == 1 and ticket["state"] in ("waiting", "running") and (ticket.get("why") or ticket.get("job_pid")):
                refusals.append(ticket["state"])
                raise OSError(28, "the disk is full")
            return save(ticket, tries)
        command = python(NOTE + "; sys.exit(3)", self.path("ran"), "x")
        self.popen("run", "phone", "--", *python(SLEEP, 2))
        self.until(lambda: self.board()["holds"])
        ask = jobs.ask_for("x", "job", ["phone"], command, "ticket")
        ticket = {"id": "t0123abcd", "state": "waiting", "ask": ask, "created": store.now_text(), "cwd": self.home}
        save(ticket)
        with mock.patch.object(tickets, "_save", failing), mock.patch.object(jobs, "_pass_signals_on"):
            tickets.runner(ticket["id"], command)
        self.assertEqual(refusals, ["waiting", "running"])
        found = tickets.read(ticket["id"])
        self.assertEqual((found["state"], found["exit_code"]), ("failed", 3))
        with open(self.path("ran")) as file:
            self.assertEqual(file.read(), "x\n")

    def test_a_job_that_can_not_be_put_on_the_board_never_runs(self):
        command = python(NOTE, self.path("ran"), "x")
        booking = jobs.wait_for_turn(jobs.ask_for("x", "job", ["phone"], command), 5)
        with mock.patch.object(turns, "name_process", side_effect=board.BoardError("busy")), \
                mock.patch.object(jobs, "_pass_signals_on"), self.assertRaises(jobs.NotNow):
            jobs.run(booking, command)
        self.assertEqual((os.path.exists(self.path("ran")), self.board()["holds"]), (False, []))

    def test_a_last_look_that_comes_late_does_not_bring_the_booking_back(self):
        take, looks, late = turns.take, [], []

        def slow(*more, **options):
            looks.append(1)
            if options.get("hold") and len(looks) > 2:   # this look began before the job ended and gets the board after it
                self.until(self.history)
                late.append(take(*more, **options))
                return None
            return take(*more, **options)
        with mock.patch.object(turns, "take", slow), mock.patch.object(turns, "due", return_value=True), \
                mock.patch.object(jobs, "_pass_signals_on"):
            self.run_here(python(SLEEP, 2))
            self.until(lambda: late)
        self.assertEqual(self.board()["holds"], [])


class Tickets(OwnFolder):
    def ticket(self, *command, things=()):
        code, out = self.sl("start", *things, "--json", "--", *command)
        self.assertEqual(code, 0, out)
        return json.loads(out)["ticket"]

    def hold_the_phone(self):
        self.popen("run", "phone", "--job", "holder", "--", *python(SLEEP, 60))
        self.until(lambda: self.board()["holds"])

    def test_it_runs_once_and_gives_the_jobs_exit_code(self):
        log = self.path("ran")
        name = self.ticket(*python(NOTE + "; print('done here'); raise SystemExit(5)", log, "x"))
        code, out = self.sl("ticket", "status", name, "--wait", 30)
        self.assertEqual(code, 5, out)
        self.assertIn("done here", out)
        with open(log) as file:
            self.assertEqual(file.read(), "x\n")

    def test_the_same_command_twice_is_one_ticket(self):
        command = python(NOTE + "; import time; time.sleep(2)", self.path("ran"), "x")
        starts = [self.popen("start", "--json", "--", *command) for _ in range(4)]
        names = {json.loads(start.communicate(timeout=60)[0].decode())["ticket"] for start in starts}
        self.assertEqual(len(names), 1)
        self.sl("ticket", "status", names.pop(), "--wait", 30)
        with open(self.path("ran")) as file:
            self.assertEqual(file.read(), "x\n")

    def test_a_job_that_outlived_its_runner_is_not_started_again(self):
        command = python(NOTE + "; import time; time.sleep(4)", self.path("ran"), "x")
        name = self.ticket(*command)
        self.until(lambda: os.path.exists(self.path("ran")))
        with open(self.path("tickets", name + ".json")) as file:
            runner = json.load(file)["runner_pid"]
        os.kill(runner, signal.SIGTERM if WINDOWS else signal.SIGKILL)
        self.until(lambda: not process.is_running(runner))
        self.assertEqual(self.ticket(*command), name)
        time.sleep(1)
        with open(self.path("ran")) as file:
            self.assertEqual(file.read(), "x\n")

    def test_a_runner_killed_before_it_wrote_the_job_down_does_not_run_it_again(self):
        """The board knows the job already, the ticket doesn't."""
        command = python(SLEEP, 60)
        job, now = self.popen(program="-c", *command[2:]), board.load()
        ask = jobs.ask_for("x", "x", [], command, "ticket")
        gone = {"runner_pid": 2 ** 22 + 5, "runner_start": 1}
        ticket = dict(gone, id="t0123abcd", state="waiting", owner="x", job="x", created=store.now_text(), ask=ask,
                      command_hash=store.hashed(json.dumps([os.getcwd(), command])))
        tickets._save(ticket)
        now["holds"].append(dict(ask, pid=gone["runner_pid"], pid_start=1, ticket=ticket["id"], job_pid=job.pid,
                                 job_pid_start=process.start_time(job.pid), **gone))
        board.save(now)
        self.assertIn("the job itself still runs", cli.ticket_words(tickets.read(ticket["id"])))
        again, new = tickets.start(jobs.ask_for("x", "x", [], command, "ticket"), command)
        self.assertEqual((again["id"], new), (ticket["id"], False))

    def test_a_ticket_started_inside_a_job_is_no_part_of_it_but_its_own_child_is(self):
        code = ("import subprocess, sys, time\nown = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'])\n"
                "open(sys.argv[1], 'w').write(str(own.pid))\nsubprocess.call(sys.argv[2:])\ntime.sleep(60)")
        for name in ("outer", "inner"):                 # known to be small, so the two fit any computer together
            self.sl("run", "--job", name, "--", *python("pass"))
        for between in ([], ["run", "--"], ["run", "port-47811", "--job", "between", "--"]):    # jobs inside jobs
            start = [PYTHON, PROGRAM, "start", "--job", "inner", "--"] + python(SLEEP, 60)
            self.popen("run", "--job", "outer", "--", *python(code, self.path("own"), *([PYTHON, PROGRAM] + between if between
                                                                                       else []), *start))
            inner = self.until(lambda: next((hold for hold in self.board()["holds"] if hold.get("ticket") and
                                             hold.get("job_pid")), None))
            time.sleep(1)
            outer = next(hold for hold in self.board()["holds"] if hold["job"] == "outer")
            with open(self.path("own")) as file:
                own = int(file.read())
            found = turns.processes(outer)
            process.stop(turns.processes(inner))
            process.stop(found)
            self.assertIn(own, found)
            self.assertEqual({inner["runner_pid"], inner["job_pid"]} & set(found), set(), between)
            self.until(lambda: not self.board()["holds"] or not self.sl("status")[0] and not self.board()["holds"])

    def test_nothing_kept_tells_the_command(self):
        """Neither its words nor a hash anyone could make of a guess."""
        command = python("import sys; print(len(sys.argv[1]))", "pin-4711081547110815")
        self.sl("ticket", "status", self.ticket(*command), "--wait", 30)
        guess = hashlib.sha256(json.dumps([os.getcwd(), command]).encode()).hexdigest()
        kept = 0
        for folder, _, names in os.walk(self.home):
            for name in names:
                with open(os.path.join(folder, name), "rb") as file:
                    text = file.read()
                kept += 1
                self.assertNotIn(b"4711081547110815", text, name)
                self.assertNotIn(guess[:20].encode(), text, name)
        self.assertGreater(kept, 4)

    def test_a_waiting_one_can_be_canceled_and_never_runs(self):
        self.hold_the_phone()
        name = self.ticket(*python(NOTE, self.path("ran"), "x"), things=["phone"])
        self.until(lambda: "phone is in use" in self.sl("ticket", "status", name)[1])
        self.assertEqual(self.sl("ticket", "status", name)[0], 75)
        self.assertEqual(self.sl("ticket", "cancel", name)[0], 0)
        self.assertFalse(os.path.exists(self.path("ran")))
        self.assertEqual(self.board()["queue"], [])

    def test_a_dead_runner_reads_as_lost_in_plain_words(self):
        self.hold_the_phone()
        name = self.ticket(*python("pass"), things=["phone"])
        with open(self.path("tickets", name + ".json")) as file:
            runner = json.load(file)["runner_pid"]
        os.kill(runner, signal.SIGTERM if WINDOWS else signal.SIGKILL)
        self.until(lambda: not process.is_running(runner))
        code, out = self.sl("ticket", "status", name)
        self.assertEqual(code, 1)
        self.assertIn("The job never ran", out)


class Memory(OwnFolder):
    """A real burst on a computer that pretends to have 4 GB: started all at once, these jobs need more than that."""

    def burst(self, count, *grow, learned=None):
        env = {"program": SMALL_COMPUTER, "PRETEND_GB": "4"}
        if learned:
            self.assertEqual(self.sl("run", "--job", "grow", "--", *python(GROW, *learned), **env)[0], 0)
        jobs = [self.popen("run", "--job", "grow", "--wait", 10, "--", *python(GROW, *grow), **env) for _ in range(count)]
        self.assertEqual([job.wait(300) for job in jobs], [0] * count)
        with open(self.path("pretend_free.txt")) as file:
            lowest = min(map(float, file))
        self.assertEqual(self.board()["holds"] + self.board()["queue"], [])
        return lowest

    def test_jobs_of_a_known_size_wait_until_they_fit(self):
        self.assertGreater(self.burst(8, 28, 0.01, 1, learned=(28, 0.01, 1)), 1.7)
        self.assertEqual(self.history("paused"), [])

    def test_jobs_never_seen_before_leave_enough_free(self):
        """They count at 0.5 GB there and take 0.7."""
        self.assertGreater(self.burst(6, 28, 0.01, 1), 0.6)

    def test_jobs_that_turn_out_far_bigger_are_paused_in_time_and_all_end(self):
        self.assertGreater(self.burst(8, 28, 0.2, 2, learned=(4, 0.01, 1)), 0.0)
        self.assertTrue(self.history("paused"))
        self.assertEqual(len(self.history("resumed")), len(self.history("paused")))


if __name__ == "__main__":
    sys.exit(unittest.main())
