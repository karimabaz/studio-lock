"""Studio Lock 4, independent review of fix rounds C and D: each test keeps one finding or fix pinned. Run: python -m
unittest discover tests. Each test uses a throwaway folder; no test signals a process it didn't start."""
import json
import os
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import sl  # noqa: E402
from test_v4_m4 import Jobs  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


class RunnerHoldsTheBookingAfterTheJob(Jobs):
    """Finding 1: once the job ends, "pid" goes back to the run, so v3 and the kit never clear the booking while the
    run still measures and releases it."""
    def test_pid_goes_back_to_the_runner_when_the_job_ends(self):
        job = subprocess.Popen([sys.executable, "-c", "pass"])
        job.wait()
        self.board(holds=[self.hold(10, id="h1", pid=job.pid, job_pid=job.pid, runner_pid=os.getpid(),
                                    runner_start=sl.pid_start(os.getpid()))])
        sl.note_job_done("h1")
        h = self.read_board()["holds"][0]
        self.assertEqual(h["pid"], os.getpid())          # v3 sees a live pid: never stale_cleared in between


class DashboardKeyAcrossRestarts(Jobs):
    """Finding 2: on Windows the first starter restarts with the first name again, so the key is handed over under
    the name it came in with."""
    def test_a_handed_over_key_is_handed_on_under_the_same_name(self):
        key = "k" * 32
        sl.write_json(sl.private_file("dashboard.key.4242", None), {"key": key})     # the private folder
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_DASHBOARD_KEY_FROM": "4242"}):
            self.assertEqual(sl._dashboard_key_kept(), key)
        self.addCleanup(sl._DASH_KEY_SLOT.clear)
        self.assertEqual(sl._DASH_KEY_SLOT, ["4242"])
        self.assertFalse(os.path.exists(sl.private_file("dashboard.key.4242", None)))   # read once, removed

    def test_a_bad_name_or_key_is_ignored(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_DASHBOARD_KEY_FROM": "../x"}):
            self.assertEqual(sl._dashboard_key_kept(), "")
        sl.write_json(sl.private_file("dashboard.key.7", None), {"key": "short"})
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_DASHBOARD_KEY_FROM": "7"}):
            self.assertEqual(sl._dashboard_key_kept(), "")


class LockdownAndPause(Jobs):
    def test_an_unreadable_lockdown_file_counts_as_locked_down(self):
        with open(sl.person_path("lockdown.json"), "w") as f:
            f.write("{not json")
        self.assertTrue(sl.lockdown())
        self.assertTrue(sl.lockdown_refusal())

    def test_nothing_starts_unbooked_while_paused(self):
        with mock.patch.object(sl, "mode_now", return_value={"mode": "paused"}), \
                mock.patch.object(sl, "lockdown_refusal", return_value=None), mock.patch.object(sl, "say"):
            self.assertTrue(sl.glass_busy())
        with mock.patch.object(sl, "mode_now", return_value={"mode": "normal"}), \
                mock.patch.object(sl, "lockdown_refusal", return_value=None), mock.patch.object(sl, "say"):
            self.assertFalse(sl.glass_busy())


class Files(Jobs):
    @unittest.skipIf(os.name == "nt", "a named pipe on POSIX")
    def test_a_pipe_where_a_state_file_belongs_is_refused_not_waited_on(self):
        p = os.path.join(self.home, "mode.json")
        os.mkfifo(p)
        t0 = time.time()
        self.assertIsNone(sl._read_json(p))
        self.assertLess(time.time() - t0, 2)

    def test_a_huge_file_is_refused(self):
        p = os.path.join(self.home, "big.json")
        with open(p, "w") as f:
            f.write("{}")
        with self.assertRaises(OSError):
            sl.open_regular(p, 1).read()

    def test_an_unreadable_machine_id_is_never_replaced(self):
        first = sl.machine_identity()["id"]
        with mock.patch.object(sl, "open_regular", side_effect=PermissionError(13, "in use")):
            self.assertIsNone(sl.machine_identity()["id"])
        self.assertEqual(sl.machine_identity()["id"], first)


class ProcessorReading(Jobs):
    def test_a_recent_reading_is_reused_with_no_wait(self):
        sl._CPU_LAST[:] = []
        now = time.time()
        with mock.patch.object(sl, "_cpu_times", return_value=(200, 1000)), \
                mock.patch.object(sl, "_cpu_last", side_effect=[[now - 2, 100, 800], None]), \
                mock.patch.object(sl.time, "sleep") as slept:
            got = sl.cpu_percent()
        slept.assert_not_called()
        self.assertEqual(got, 50.0)                      # 100 idle of 200 ticks since the last reading

    def test_an_old_reading_means_a_fresh_sample(self):
        now = time.time()
        with mock.patch.object(sl, "_cpu_times", side_effect=[(100, 1000), (150, 1100)]), \
                mock.patch.object(sl, "_cpu_last", side_effect=[[now - 60, 0, 1], None]), \
                mock.patch.object(sl.time, "sleep") as slept:
            got = sl.cpu_percent()
        slept.assert_called_once()
        self.assertEqual(got, 50.0)


class QuietPipe(unittest.TestCase):
    def test_a_closed_pipe_after_the_work_keeps_its_exit_code(self):
        with mock.patch.object(sl, "main", return_value=75), \
                mock.patch.object(sl.sys.stdout, "flush", side_effect=BrokenPipeError()), \
                mock.patch.object(sl.os, "dup2"), mock.patch.object(sl.os, "open", return_value=99):
            self.assertEqual(sl.main_quiet_pipe(), 75)


class StatusIgnoresConfigObserve(Jobs):
    def test_status_warns_that_config_observe_no_longer_counts(self):
        cfg = os.path.join(self.home, "config.json")
        with open(cfg) as f:
            c = json.load(f)
        c["observe"] = True
        with open(cfg, "w") as f:
            json.dump(c, f)
        code, out = self.cli("status")
        self.assertIn("observe settings are ignored", out)


if __name__ == "__main__":
    unittest.main()
