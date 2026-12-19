"""Studio Lock 4.0.0-beta.1: fixes from the independent review of the release candidate (ba3b86d). Windows `run`
finds npm, npx and gradlew.bat as a shell would and never sends cmd.exe arguments it would misread (B1); the output
sweep never follows a link out of Studio Lock's home (B3); a job alone on a small computer is never held by the memory
floor (S1); only a ticket's own agent starts its output's 15-minute clock; one process_argv.
Run: python -m unittest tests.test_v4_beta_review"""
import os
import re
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
from test_v4_m2 import Base as ClaimBase  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

WIN = {"npm": "C:/nodejs/npm.CMD", "npx": "C:/nodejs/npx.cmd", "yarn": "C:/nodejs/yarn.cmd",
       "./gradlew": "C:/w/app/gradlew.BAT", "make": "C:/msys64/usr/bin/make.exe", "tool.com": "C:/x/tool.com"}


def old(p, seconds=30 * 86400):
    when = time.time() - seconds
    os.utime(p, (when, when), follow_symlinks=False)


def write(p, data=b"x\n"):
    with open(p, "wb") as f:
        f.write(data)


class LinksNeverFollowed(Base):
    """B3: an agent able to write Studio Lock's home could aim out/ or tickets/ at another folder."""

    def setUp(self):
        super().setUp()
        self.in_home()
        self.victim = os.path.join(self.home + "-victim")
        os.makedirs(self.victim)
        self.addCleanup(__import__("shutil").rmtree, self.victim, True)
        self.keep = []
        for n in ("notes.txt", "123-abcdef12.stdout", "t1a2b3c4d.log", "t1a2b3c4d.json"):
            p = os.path.join(self.victim, n)
            write(p)
            old(p)
            self.keep.append(p)

    def dead_pid(self):
        p = subprocess.Popen([sys.executable, "-c", "pass"])
        p.wait()
        return p.pid

    def assert_kept(self):
        for p in self.keep:
            self.assertTrue(os.path.exists(p), p)

    @unittest.skipIf(os.name == "nt", "making a link needs an administrator on Windows")
    def test_out_as_a_link_is_never_swept_or_written(self):
        os.symlink(self.victim, os.path.join(self.home, "out"))
        sl.prune_out_files()
        self.assert_kept()
        with self.assertRaises(OSError):
            sl._out_file("stdout")
        self.assertEqual(sorted(os.listdir(self.victim)), sorted(os.path.basename(p) for p in self.keep))
        r, w = os.pipe()                                 # a job's output still gets through, straight
        with os.fdopen(w, "w") as out, mock.patch.object(sl.sys, "stdout", out):
            code, _ = sl.run_watched([sys.executable, "-c", "print('still runs')"], v4=True,
                                     info={"owner": "a", "job": "j"})
        self.assertEqual(code, 0)
        os.close(r)
        self.assert_kept()

    def test_only_studio_locks_own_names_are_swept_and_never_a_link(self):
        out = os.path.join(self.home, "out")
        os.makedirs(out, exist_ok=True)
        dead = self.dead_pid()
        mine = os.path.join(out, "%d-0123abcd.stdout" % dead)
        other = [os.path.join(out, n) for n in ("notes.txt", "%d-0123abcd.stdout.bak" % dead, "%d-XYZ.stderr" % dead,
                                                "%d-0123abcd.log" % dead)]
        for p in [mine] + other:
            write(p)
            old(p)
        if os.name != "nt":
            planted = os.path.join(out, "%d-feedface.stderr" % dead)
            os.symlink(os.path.join(self.victim, "notes.txt"), planted)
            old(planted)
            other.append(planted)
        sl.prune_out_files()
        self.assertFalse(os.path.exists(mine))
        for p in other:
            self.assertTrue(os.path.lexists(p), p)
        self.assert_kept()

    @unittest.skipIf(os.name == "nt", "making a link needs an administrator on Windows")
    def test_tickets_as_a_link_is_never_swept(self):
        __import__("shutil").rmtree(os.path.join(self.home, "tickets"), True)
        os.symlink(self.victim, os.path.join(self.home, "tickets"))
        sl.prune_ticket_logs()
        try:
            os.remove(sl.path("tickets.pruned"))
        except OSError:
            pass
        sl.prune_tickets()
        self.assert_kept()

    def test_the_ticket_sweep_takes_only_ticket_files_and_never_a_link(self):
        d = os.path.join(self.home, "tickets")
        os.makedirs(d, exist_ok=True)
        strays = [os.path.join(d, n) for n in ("notes.txt", "backup.json", "t1a2b3c4d-old.log")]
        for p in strays:
            write(p)
            old(p, 30 * 86400)
        mine = sl.ticket_file("t00000ab1", "log")
        sl.write_json(sl.ticket_file("t00000ab1"), {"id": "t00000ab1", "state": "done", "owner": "a", "job": "j",
                                                     "created": sl.iso(), "host": socket.gethostname()})
        write(mine)
        old(mine, 30 * 86400)
        old(sl.ticket_file("t00000ab1"), 30 * 86400)
        if os.name != "nt":
            planted = os.path.join(d, "t00000ab2.log")
            os.symlink(os.path.join(self.victim, "notes.txt"), planted)
            old(planted, 30 * 86400)
            strays.append(planted)
        try:
            os.remove(sl.path("tickets.pruned"))
        except OSError:
            pass
        sl.prune_tickets()
        self.assertFalse(os.path.exists(mine))
        for p in strays:
            self.assertTrue(os.path.lexists(p), p)
        self.assert_kept()


if __name__ == "__main__":
    unittest.main()
