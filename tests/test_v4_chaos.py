"""Studio Lock 4, pre-launch bug and chaos review: each test keeps one finding fixed. Run: python -m unittest discover
tests. Each test uses a throwaway folder and pins the machine's size and load; no test signals a process it didn't
start."""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import SCRIPT, sl  # noqa: E402
from test_v4_m4 import Jobs  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


class TheJobHoldsTheBooking(Jobs):
    """Finding 1: v3 and the kit check a booking's "pid". A v4 run's booking names its job there, so a run process
    that dies while its job goes on never frees the room the job still uses."""
    def test_once_the_job_starts_pid_is_the_job_and_the_run_is_the_runner(self):
        self.board(holds=[self.hold(10, id="h1", pid=os.getpid(), pid_start=sl.pid_start(os.getpid()))])
        p = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(30)"])
        self.addCleanup(p.wait)
        self.addCleanup(p.kill)
        sl.note_job("h1", p.pid, sl.job_token())
        h = self.read_board()["holds"][0]
        self.assertEqual((h["pid"], h["job_pid"], h["runner_pid"]), (p.pid, p.pid, os.getpid()))
        self.assertTrue(sl.release_ok(h))                  # the run still releases its own booking

    def test_a_finished_job_stays_booked_while_its_run_measures_it(self):
        gone = subprocess.Popen([sys.executable, "-c", "pass"])
        gone.wait()
        h = self.hold(10, pid=gone.pid, job_pid=gone.pid, runner_pid=os.getpid(),
                      runner_start=sl.pid_start(os.getpid()))
        self.assertIsNone(sl.hold_stale(h))                 # nit 7: the release row (and what it learned) is written


class UrgentRoomIsForTheUrgentJob(Jobs):
    """Finding 4: a job paused for the person's urgent work frees its room for that job only."""
    def test_a_paused_job_counts_nothing_only_for_the_job_it_was_paused_for(self):
        h = self.hold(40, paused="priority", paused_for="tUrgent1")
        self.assertEqual(sl.counted_mem(h, me=("person", "render", "tUrgent1")), 0.0)
        self.assertEqual(sl.counted_mem(h, me={"owner": "person", "job": "render", "ticket": "tUrgent1"}), 0.0)
        self.assertEqual(sl.counted_mem(h, me=("agent", "tests")), 40.0)
        self.assertEqual(sl.counted_mem(h), 40.0)
        self.assertEqual(sl.counted_mem(self.hold(40, paused="priority")), 0.0)   # an older board: as before


@unittest.skipIf(os.name == "nt", "pausing by signal")
class PausedListDamaged(Jobs):
    """Finding 5: a paused list cut off mid-write is rebuilt from the bookings, never emptied (which left the job
    frozen for good)."""
    def test_a_damaged_list_is_rebuilt_and_the_job_resumes(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        sl.guard_tick(force=True)
        self.assertFalse(self.moving(f))
        with open(os.path.join(self.home, "paused.json"), "w") as x:
            x.write('{"items": [{"hold": "h')             # cut off mid-write
        self.live("cpu=10,avail=40,total=64")
        sl.guard_tick(force=True)
        self.assertTrue(sl.paused_item(h["id"]))           # rebuilt from the booking, still paused for now
        self.seed(level="normal", normal_since=time.time() - 40)
        sl.guard_tick(force=True)
        self.assertTrue(self.moving(f))                    # and resumed once memory is back

    def test_the_clock_set_back_never_keeps_a_job_paused(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.live("cpu=10,avail=1,total=64")
        self.seed(level="critical", bucket=20)
        sl.guard_tick(force=True)
        self.assertFalse(self.moving(f))
        self.live("cpu=10,avail=40,total=64")
        future = time.time() + 7200                       # finding 6: saved times two hours ahead of the clock
        self.seed(level="normal", normal_since=future, resumed=future)
        sl.guard_tick(force=True)
        with open(os.path.join(self.home, "guard.json")) as x:
            st = json.load(x)
        self.assertLessEqual(st["normal_since"], time.time())
        self.seed(level="normal", normal_since=time.time() - 40)
        sl.guard_tick(force=True)
        self.assertTrue(self.moving(f))


class SmallOnes(Jobs):
    def test_a_ticket_reads_lost_even_when_the_disk_is_full(self):
        t = {"id": "t0123abcd", "state": "running", "owner": "a", "job": "j", "runner_pid": 999999,
             "runner_start": 1, "host": None}
        with mock.patch.object(sl, "save_ticket", side_effect=OSError(28, "No space left on device")):
            self.assertEqual(sl.ticket_check(t)["state"], "lost")   # finding 3: no traceback

    def test_the_final_result_is_retried_through_a_full_disk(self):
        calls = []

        def save(t):
            calls.append(1)
            if len(calls) < 3:
                raise OSError(28, "No space left on device")
        with mock.patch.object(sl, "save_ticket", side_effect=save), mock.patch.object(sl.time, "sleep"):
            sl.save_ticket_final({"id": "t0123abcd"})
        self.assertEqual(len(calls), 3)

    def test_a_board_with_nan_is_refused_as_corrupt(self):
        self.assertFalse(sl.board_shape_ok({"holds": [{"id": "h", "cpu": float("nan")}], "queue": [], "down": {}}))
        self.assertFalse(sl.board_shape_ok({"holds": [{"id": "h", "mem_gb": float("inf")}], "queue": [],
                                            "down": {}}))

    @unittest.skipIf(os.name == "nt", "a POSIX signal")
    def test_a_job_ended_by_a_signal_exits_128_plus_n(self):
        code, out = self.cli("run", "--owner", "a", "--job", "killed", "--minutes", "1", "--", sys.executable, "-c",
                             "import os, signal; os.kill(os.getpid(), signal.SIGTERM)")
        self.assertEqual(code, 128 + 15, out)                # finding 10: never 241

    @unittest.skipIf(os.name == "nt", "process groups")
    def test_an_agents_job_has_its_own_process_group(self):
        out = os.path.join(self.home, "pgid")
        code, said = self.cli("run", "--owner", "a", "--job", "group", "--minutes", "1", "--", sys.executable, "-c",
                              "import os; open(%r, 'w').write('%%d %%d' %% (os.getpgrp(), os.getpid()))" % out)
        self.assertEqual(code, 0, said)
        with open(out) as x:
            pgid, pid = map(int, x.read().split())
        self.assertEqual(pgid, pid)                         # finding 2: no SIGHUP when the agent leaves


if __name__ == "__main__":
    unittest.main()
