"""Temporary: twelve tickets at once, many times. Each job writes a file of its own (the truth) and then its line in one shared
file, exactly as test_twelve_at_once_each_run_exactly_once does. Says which of the two lost a job, with every record of it."""
import collections
import glob
import json
import os
import subprocess
import sys
import time

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))
from test_v4_ticket_start import Answered, SCRIPT, sl  # noqa: E402

JOB = ("import os; i = %d; open(%r + '.%%d.%%d' %% (i, os.getpid()), 'x').close(); "
       "fd = os.open(%r, os.O_WRONLY | os.O_APPEND | os.O_CREAT); n = os.write(fd, b'%d\\n'); "
       "open(%r + '.%%d.%%d' %% (i, os.getpid()), 'x').write('%%d at %%d' %% (n, os.lseek(fd, 0, 1)))")


def micro(rounds):
    """The shared file alone, without Studio Lock: twelve programs that write their line at the same moment."""
    import tempfile
    d, lost = tempfile.mkdtemp(), 0
    for r in range(rounds):
        f, at = os.path.join(d, "f%d" % r), time.time() + 1.5
        ps = [subprocess.Popen([sys.executable, "-c", "import os, time\nwhile time.time() < %r: pass\n"
                                "fd = os.open(%r, os.O_WRONLY | os.O_APPEND | os.O_CREAT); os.write(fd, b'%d\\n')" % (at, f, i)])
              for i in range(12)]
        [p.wait() for p in ps]
        with open(f) as x:
            got = x.read().split()
        lost += sorted(got) != sorted(map(str, range(12)))
    print("the shared file alone, no Studio Lock: lines lost in %d of %d rounds" % (lost, rounds), flush=True)


class Round(Answered):
    seen = collections.Counter()
    def runTest(self):
        own, f, wrote = (os.path.join(self.home, n) for n in ("own", "ran.txt", "wrote"))
        ps = [subprocess.Popen([sys.executable, SCRIPT, "start", "--owner", "o%d" % (i % 3), "--job", "j%d" % i, "--minutes", "1",
                                "--cpu", "1", "--mem", "1", "--"] + self.py(JOB % (i, own, f, i, wrote)), env=self.env,
                               cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT) for i in range(12)]
        said = [p.communicate(timeout=170)[0].decode("utf-8", "replace") for p in ps]
        end = time.monotonic() + 120
        while time.monotonic() < end and any(t["state"] in sl.TICKET_LIVE for t in self.tickets()):
            time.sleep(0.3)
        time.sleep(0.5)
        ts = self.tickets()
        ran = collections.Counter(int(os.path.basename(p).split(".")[1]) for p in glob.glob(glob.escape(own) + ".*"))
        with open(f, "rb") as x:
            raw = x.read()
        shared = collections.Counter(raw.decode().split())
        ok_own = all(ran[i] == 1 for i in range(12))
        ok_shared = all(shared[str(i)] == 1 for i in range(12)) and len(shared) == 12
        states = collections.Counter(t["state"] for t in ts)
        codes = [p.returncode for p in ps]
        type(self).seen["rounds"] += 1
        type(self).seen["jobs that never ran or ran twice"] += sum(ran[i] != 1 for i in range(12))
        type(self).seen["rounds where only the shared file lost a line"] += ok_own and not ok_shared
        type(self).seen["rounds with a ticket not done"] += dict(states) != {"done": 12}
        type(self).seen["rounds with a start that didn't end with 0"] += codes != [0] * 12
        if ok_own and ok_shared and dict(states) == {"done": 12} and codes == [0] * 12:
            return
        print("ROUND %d: codes %s states %s\n  own files: %s\n  shared file: %r" % (
            type(self).seen["rounds"], codes, dict(states), sorted(ran.elements()), raw), flush=True)
        for p in sorted(glob.glob(glob.escape(wrote) + ".*")):
            with open(p) as x:
                print("   %s wrote %s" % (os.path.basename(p), x.read()))
        for i in [i for i in range(12) if ran[i] != 1 or shared[str(i)] != 1]:
            print("  job %d started: %s" % (i, said[i].strip()[:400]))
            for t in [t for t in ts if t.get("job") == "j%d" % i]:
                print("  its ticket: " + json.dumps({k: t.get(k) for k in (
                    "id", "state", "why", "created", "started", "ended", "exit_code", "runner_pid", "job_pid", "hold", "minutes_ran")}))
                with open(os.path.join(self.home, "tickets", t["id"] + ".log"), encoding="utf-8", errors="replace") as x:
                    print("  its log: %r" % x.read()[-1500:])
                with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8", errors="replace") as x:
                    for row in x:
                        if t["id"] in row or '"j%d"' % i in row:
                            print("  history: " + row.strip()[:400])
        sys.stdout.flush()


if __name__ == "__main__":
    import unittest
    seconds, load = float(sys.argv[1]), int(sys.argv[2])
    micro(20)
    busy = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(load)]
    Round.seen, end, bad = collections.Counter(), time.monotonic() + seconds, 0
    try:
        while time.monotonic() < end:
            got = unittest.TextTestRunner(stream=open(os.devnull, "w")).run(Round())
            for _, text in got.errors + got.failures:
                print("ERROR in a round:\n" + text, flush=True)
    finally:
        [p.kill() for p in busy]
    print("load %d: %s" % (load, json.dumps(Round.seen)), flush=True)
