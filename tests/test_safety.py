"""What the files give away, whom Studio Lock touches, and that it never writes through a link. One test for each promise."""
import os
import re
import subprocess
import sys
import unittest
from unittest import mock

from helpers import NOTE, SLEEP, OwnFolder, python

from studiolock import board, machine, process, store, tickets


class Files(OwnFolder):
    def link(self, name, target):
        try:
            os.symlink(target, self.path(name))
        except OSError:
            self.skipTest("this account may not make links")

    def test_no_link_is_followed(self):
        mine = self.path("something-of-the-persons")
        with open(mine, "w") as file:
            file.write("[1]")
        for name in ("history.jsonl", "sizes.json", "board.json"):
            self.link(name, mine)
        self.assertIsNone(store.read_json(self.path("sizes.json")))
        store.write_json(self.path("sizes.json"), {})
        store.add_history("test")
        board.save(board.empty())
        with open(mine) as file:
            self.assertEqual(file.read(), "[1]")
        self.assertFalse(os.path.islink(self.path("sizes.json")) or os.path.islink(self.path("board.json")))
        os.mkdir(self.path("elsewhere"))
        self.link("tickets", self.path("elsewhere"))
        self.assertIn("no ticket can be kept", self.sl("start", "--", *python("pass"))[1])
        self.assertEqual(os.listdir(self.path("elsewhere")), [])

    @unittest.skipIf(os.name == "nt", "there the user's own folder keeps others out")
    def test_every_file_is_for_this_user_alone(self):
        before = os.umask(0)
        try:
            self.sl("run", "--", *python("pass"))
            self.sl("start", "--", *python("pass"))
            self.sl("mode", "paused")
        finally:
            os.umask(before)
        for folder, folders, names in os.walk(self.home):
            for name in folders + names:
                self.assertEqual(os.lstat(os.path.join(folder, name)).st_mode & 0o077, 0, name)
        self.assertTrue(os.path.exists(self.path("tickets")))

    def test_no_secret_stays_in_a_name(self):
        for secret in ("ghp_abcdefghijklmnopqrstuvwx1234", "sk-proj-abcdefghijklmnop", "--token hunter2secret",
                       "PASSWORD=hunter2secret", "https://me:hunter2secret@host/x", "Authorization: hunter2secret"):
            self.sl("run", "--job", "deploy " + secret, "--", *python("pass"))
        with open(self.path("history.jsonl")) as file:
            text = file.read()
        self.assertEqual(text.count("deploy"), 6)
        for part in ("hunter2secret", "abcdefghijklmnop"):
            self.assertNotIn(part, text)


class Whom(OwnFolder):
    def test_a_process_that_ended_is_gone_though_nobody_collected_it(self):
        child = self.popen("--version")
        started = process.start_time(child.pid)
        self.assertTrue(process.is_running(child.pid, started))
        self.until(lambda: not process.is_running(child.pid, started))
        self.assertIsNone(child.returncode)

    @unittest.skipUnless(sys.platform == "darwin", "how a Mac answers")
    def test_the_mac_says_the_same_as_its_own_tools(self):
        parent, kb = map(int, subprocess.check_output(["/bin/ps", "-o", "ppid=,rss=", "-p", str(os.getpid())]).split())
        table, memory = process.table(), machine.memory()
        self.assertEqual(table[os.getpid()][0], parent)
        self.assertAlmostEqual(table[os.getpid()][1], kb / 2 ** 20, delta=0.02)
        self.assertIn(1, table)                         # the system's own processes too
        text = subprocess.check_output(["/usr/bin/vm_stat"]).decode()
        page, *pages = [int(re.search(words + r"\D*(\d+)", text).group(1)) for words in
                        ("page size of", "Pages free", "Pages inactive", "Pages speculative")]
        self.assertAlmostEqual(memory["free"], page * sum(pages) / 2 ** 30, delta=0.3)
        self.assertEqual(memory["total"], int(subprocess.check_output(["/usr/sbin/sysctl", "-n", "hw.memsize"])) / 2 ** 30)
    def test_only_the_very_process_is_paused_or_stopped(self):
        child = subprocess.Popen(python(SLEEP, 1))
        self.started.append(child)
        another = {child.pid: process.start_time(child.pid) - 1}        # an earlier process that had this id
        self.assertEqual(process.pause(another), {})
        process.stop(another)
        self.assertEqual(child.wait(20), 0)

    @unittest.skipUnless(os.path.exists("/proc/self/stat"), "how Linux answers")
    def test_a_process_nobody_can_look_at_now_still_runs_but_is_never_touched(self):
        me = board.identity(os.getpid())
        for error, runs in ((OSError(24, "Too many open files"), True), (PermissionError(13, "no"), True),
                            (FileNotFoundError(2, "no such file"), False), (ProcessLookupError(3, "no such process"), False)):
            with mock.patch.object(process, "_linux_fields", side_effect=error), \
                    mock.patch.object(os, "kill") as kill:
                self.assertEqual(board.owner_lives(me), runs, error)
                self.assertEqual(process.pause({me["pid"]: me["pid_start"]}), {})
                kill.assert_not_called()

    def test_a_start_up_that_can_not_be_read_is_not_another_one(self):
        entry = dict(board.identity(os.getpid()), boot="this start-up")
        with mock.patch.object(board, "boot", return_value=None):
            self.assertTrue(board.owner_lives(entry))

    def test_a_second_runner_of_a_ticket_runs_nothing(self):
        """Whatever went wrong before: the job runs for whoever makes the "once" file, and for nobody after."""
        from studiolock import jobs
        command = python(NOTE, self.path("ran"), "x")
        store.write_json(self.path("tickets", "t0123abcd.json"), {"id": "t0123abcd", "state": "waiting", "cwd": self.home,
                         "created": store.now_text(), "ask": jobs.ask_for("x", "job", [], command, "ticket")})
        os.close(store.create(self.path("tickets", "t0123abcd.once")))
        tickets.runner("t0123abcd", command)
        self.assertFalse(os.path.exists(self.path("ran")))


if __name__ == "__main__":
    unittest.main()
