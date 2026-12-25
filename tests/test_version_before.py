"""This version and the one before it share one folder while the person changes from one to the other, forward or back: each
reads whatever the other wrote, and jobs that wait or run with either get their turn and end as they should."""
import contextlib
import io
import json
import os
import subprocess
import tarfile
import unittest
import urllib.request

from helpers import PROGRAM, PYTHON, ROOT, SLEEP, OwnFolder, python

BEFORE = "89f62a08c9002a154717adc07e899025e3879f9a"     # 4.0.0-beta.6; at each release: the version people have by then
USE = """import sys, time
with open(sys.argv[1], "a", 1) as file:
    file.write("in\\n"); time.sleep(0.5); file.write("out\\n")"""


class SideBySide(OwnFolder):
    def setUp(self):
        super().setUp()
        got = subprocess.run(["git", "-C", ROOT, "archive", BEFORE, "studiolock", "studio_lock.py"], stdout=subprocess.PIPE,
                             stderr=subprocess.DEVNULL)
        if got.returncode:
            self.skipTest("the version before isn't in this copy of the repository")
        with tarfile.open(fileobj=io.BytesIO(got.stdout)) as files:
            files.extractall(self.path("before"))
        self.before = self.path("before", "studio_lock.py")

    def test_jobs_of_both_wait_run_and_end(self):
        log = self.path("log")
        for first, second in ((self.before, PROGRAM), (PROGRAM, self.before)):
            holder = self.popen("run", "phone", "--gpu", "--job", "holder", "--", *python(SLEEP, 4), program=first)
            self.until(lambda: any(hold.get("job_pid") for hold in self.board()["holds"]))
            waiting = [self.popen("run", "phone", "--gpu", "--job", "waits", "--wait", 5, "--", *python(USE, log), program=one)
                       for one in (first, second, first, second)]
            tickets = {}
            for one in (first, second):
                code, out = self.sl("start", "phone", "--json", "--job", "ticket", "--", *python(USE, log), one, program=one)
                self.assertEqual(code, 0, out)
                tickets[json.loads(out)["ticket"]] = one
            self.until(lambda: len(self.board()["queue"]) == 6)
            for one in (first, second):
                self.assertEqual([len(json.loads(self.sl("report", program=one)[1])[what]) for what in ("running", "waiting")],
                                 [1, 6])
            self.assertEqual([job.wait(120) for job in [holder] + waiting], [0] * 5)
            for ticket, made_by in tickets.items():     # each asked about by the other version
                other = second if made_by == first else first
                self.until(lambda: self.sl("ticket", "status", ticket, "--wait", 30, program=other)[0] == 0, 90)
            with open(log) as file:
                self.assertEqual(file.read().split(), ["in", "out"] * 6)
            os.remove(log)
            self.assertEqual((self.board()["holds"], self.board()["queue"]), ([], []))

    def test_each_reads_the_other_files(self):
        look = """import os, sys
sys.path.insert(0, sys.argv[1])
from studiolock import jobs, person, report, store
known = store.job_keys("x", "known")
if sys.argv[2] == "write":
    store.add_peak(known, 1.25)
    person.break_glass()
print([store.peaks(known)["memory"], person.switch()["mode"], len(report.finished(1)),
       bool(report.document()["lockdown"])])"""
        for first, second in ((self.path("before"), ROOT), (ROOT, self.path("before"))):
            said = [subprocess.run([PYTHON, "-c", look, folder, what], check=True, stdout=subprocess.PIPE).stdout
                    for folder, what in ((first, "write"), (second, "read"))]
            self.assertEqual(said[0], said[1])
            self.assertIn(b"1.25], 'glass', ", said[1])

    def test_each_opens_the_page_while_the_others_server_still_runs(self):
        for first, second in ((self.before, PROGRAM), (PROGRAM, self.before)):
            pids = []
            for program in (first, second):
                address = self.sl("page", "--address", program=program)[1].strip()
                with urllib.request.build_opener(urllib.request.ProxyHandler({})).open(address, timeout=10) as answer:
                    self.assertIn(b"Studio Lock", answer.read())
                with open(self.path("page.json")) as file:
                    pids.append(json.load(file)["pid"])
            for pid in pids:
                with contextlib.suppress(OSError):
                    os.kill(pid, 9)


if __name__ == "__main__":
    unittest.main()
