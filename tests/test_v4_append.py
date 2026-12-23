"""Files that several Studio Lock processes append to at the same moment (the history, the audit log, the hours file) keep
every row, whole. Run: python -m unittest discover tests."""
import errno
import json
import os
import shutil
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

WRITER = """import os, sys, time
sys.path.insert(0, %r)
import studio_lock as sl
me, rows, rotate = int(sys.argv[1]), int(sys.argv[2]), int(sys.argv[3])
if rotate:
    sl.HISTORY_ROTATE_BYTES = rotate
open(os.path.join(sl.home_dir(), "ready-%%d" %% me), "w").close()
while not os.path.exists(os.path.join(sl.home_dir(), "go")):
    pass
for i in range(rows):
    n = me * 1000 + i
    sl.log_event("probe", n=n, long="x" * (200000 if i == 5 and not rotate else 500))
    if not rotate:
        sl.audit("probe", "a line", n=n)
        sl._machine_append({"n": n})
    time.sleep(0.01)
""" % os.path.join(HERE, "..")


class Append(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def together(self, programs, rows, rotate=0):
        """Several programs that write their rows in step."""
        ps = [subprocess.Popen([sys.executable, "-c", WRITER, str(i), str(rows), str(rotate)], env=self.env)
              for i in range(programs)]
        try:
            end = time.monotonic() + 90
            while time.monotonic() < end and not all(
                    os.path.exists(os.path.join(self.home, "ready-%d" % i)) for i in range(programs)):
                time.sleep(0.05)
            with open(os.path.join(self.home, "go"), "w"):
                pass
            self.assertEqual([p.wait(120) for p in ps], [0] * programs)
        finally:
            for p in ps:
                if p.poll() is None:
                    p.kill()
                    p.wait()
        return sorted(p * 1000 + i for p in range(programs) for i in range(rows))

    def rows(self, *files):
        """The numbers of the rows, in the files that are there; a broken line fails here."""
        got, broken = [], []
        for p in files:
            if os.path.exists(p):
                with open(p, encoding="utf-8", errors="replace") as f:
                    for line in f:
                        try:
                            got.append(json.loads(line).get("n"))
                        except ValueError:
                            broken.append(line[:80])
        self.assertEqual(broken, [], "%d broken lines" % len(broken))
        return sorted(n for n in got if n is not None)

    def test_programs_writing_in_step_keep_every_row_whole(self):
        """History, audit log and hours file; one row of each program in the history is 200 KB long."""
        want = self.together(4, 40)
        for p in (sl.history_path(), sl.person_path("audit.jsonl"), sl.machine_files()[0]):
            with self.subTest(os.path.basename(p)):
                self.assertEqual(self.rows(p), want)

    def test_a_rotation_in_the_middle_loses_no_row(self):
        want = self.together(4, 40, rotate=70000)       # (one rotation of about 105 KB: only one older file is kept)
        self.assertTrue(os.path.exists(sl.history_path() + ".1"))
        self.assertEqual(self.rows(sl.history_path() + ".1", sl.history_path()), want)

    def test_it_rotates_while_another_process_has_it_open_for_a_row(self):
        sl.log_event("probe", n=1)
        fd = sl.append_fd(sl.history_path())            # another process, about to write
        try:
            with mock.patch.object(sl, "HISTORY_ROTATE_BYTES", 10):
                sl.log_event("probe", n=2)
            self.assertFalse(os.path.exists(sl.history_path()))
            os.write(fd, b'{"kind": "probe", "n": 3}\n')
        finally:
            os.close(fd)
        sl.log_event("probe", n=4)
        self.assertEqual(self.rows(sl.history_path() + ".1"), [1, 2, 3])
        self.assertEqual(self.rows(sl.history_path()), [4])

    def test_each_row_is_one_write(self):
        real, sizes = os.write, []

        def write(fd, data):
            sizes.append(len(data))
            return real(fd, data)
        with mock.patch.object(sl.os, "write", write):
            sl.log_event("probe", n=1, long="x" * 200000)
            sl.audit("probe", "a line")
            sl._machine_append({"n": 1})
        self.assertEqual(len(sizes), 3)
        self.assertGreater(sizes[0], 200000)

    def test_a_write_cut_short_is_finished(self):
        """A disk that is nearly full may take only a part of the row at first."""
        real, left = os.write, [7, 1]

        def short(fd, data):
            return real(fd, data[:left.pop(0)] if left else data)
        with mock.patch.object(sl.os, "write", short):
            sl.log_event("probe", n=1)
        self.assertEqual(left, [])
        sl.log_event("probe", n=2)
        self.assertEqual(self.rows(sl.history_path()), [1, 2])

    def test_one_rotated_just_as_it_was_opened_takes_the_row_all_the_same(self):
        """The history that was looked at is gone and a new one is there: the row goes into the new one."""
        sl.log_event("probe", n=1)
        real, moved = os.lstat, []

        def lstat(p, *a, **k):
            st = real(p, *a, **k)
            if os.fspath(p) == sl.history_path() and not moved:
                moved.append(1)
                shutil.copy(p, p + ".new")
                os.replace(p, p + ".1")
                os.replace(p + ".new", p)
            return st
        with mock.patch.object(sl.os, "lstat", lstat):
            sl.log_event("probe", n=2)
        self.assertEqual(moved, [1])
        self.assertEqual(self.rows(sl.history_path()), [1, 2])

    def test_without_a_working_ctypes_the_row_is_written_the_plain_way(self):
        for e in (ImportError("no _ctypes"), AttributeError("WinDLL"), TypeError("an integer is required"),
                  RuntimeError("anything else")):
            with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_append_fd", side_effect=e):
                sl.append_row(sl.history_path(), '{"n": 1}')
        self.assertEqual(self.rows(sl.history_path()), [1] * 4)
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(
                sl, "_win_append_fd", side_effect=PermissionError(13, "Permission denied")):
            self.assertRaises(PermissionError, sl.append_row, sl.history_path(), '{"n": 2}')   # a refusal stands
        self.assertEqual(self.rows(sl.history_path()), [1] * 4)

    @unittest.skipUnless(sl.IS_WIN, "Windows says it in its own way")
    def test_a_file_windows_refuses_is_a_permission_error_and_the_audit_line_goes_beside_the_board(self):
        self.assertTrue(sl.private_ready())
        own = sl.person_path("audit.jsonl")
        sl.audit("probe", "a line", n=1)
        os.chmod(own, 0o400)
        self.addCleanup(os.chmod, own, 0o600)
        with self.assertRaises(PermissionError) as e:
            sl.append_fd(own)
        self.assertIn(own, str(e.exception).replace("\\\\", "\\"))
        sl.audit("probe", "a line", n=2)
        self.assertEqual(self.rows(own), [1])
        self.assertEqual(self.rows(os.path.join(self.home, "audit.jsonl")), [2])

    def test_logging_never_breaks_the_job(self):
        for e in (PermissionError(13, "Permission denied"), OSError(errno.ENOSPC, "No space left on device"),
                  OSError(errno.ELOOP, "a link")):
            with mock.patch.object(sl, "append_fd", side_effect=e) as tried:
                sl.log_event("probe", n=1)
                sl.audit("probe", "a line")
            self.assertGreaterEqual(tried.call_count, 2)
            self.assertLessEqual(tried.call_count, 9)
        with mock.patch.object(sl.os, "write", side_effect=OSError(errno.ENOSPC, "No space left on device")):
            sl.log_event("probe", n=2)
        sl.log_event("probe", n=3)
        self.assertEqual(self.rows(sl.history_path()), [3])


if __name__ == "__main__":
    unittest.main()
