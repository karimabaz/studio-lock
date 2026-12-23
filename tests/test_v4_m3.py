"""Studio Lock 4, milestone 3 (tickets, priorities, the overnight lane, stuck jobs, the MCP shim, help).
Run: python -m unittest discover tests. Each test uses a throwaway folder and pins the machine's size and load."""
import contextlib
import datetime
import io
import json
import os
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import time
import unittest
from unittest import mock
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.abspath(os.path.join(HERE, "..", "studio_lock.py"))
sys.path.insert(0, os.path.join(HERE, ".."))
import studio_lock as sl  # noqa: E402

AGENT_VARS = [k for k in os.environ if k.startswith(("CLAUDE", "CODEX_", "GEMINI_", "CURSOR_", "OPENCODE"))]


def ago(minutes):
    return sl.iso(sl.now() - datetime.timedelta(minutes=minutes))


class Base(unittest.TestCase):
    def private(self, name):
        """A path in this home's private folder, made as Studio Lock makes it (for this user alone) if missing."""
        d = self.home + "-private"
        if not os.path.isdir(d):
            sl.make_private_folder(d)
        return os.path.join(d, name)

    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-m3-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.addCleanup(shutil.rmtree, self.home + "-private", True)   # its private folder
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", STUDIO_LOCK_WSL_FORWARD="0",
                        STUDIO_LOCK_V4_OWNERS="*")
        for k in ["STUDIO_LOCK_CONFIG", "STUDIO_LOCK_OWNER", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_HISTORY"] + AGENT_VARS:
            self.env.pop(k, None)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": {"keep_cores": 4, "keep_memory_gb": 16},
                       "resources": {"phone": {}}}, f)
        self.cwd = os.path.join(self.home, "app")
        os.makedirs(self.cwd)
        self.addCleanup(self.stop_runners)

    def stop_runners(self):
        """Tests never leave a runner (or its job) behind."""
        for t in self.tickets():
            for k in ("runner_pid", "job_pid"):
                if t.get(k) and t.get("state") in sl.TICKET_LIVE:
                    try:
                        if os.name == "nt":
                            subprocess.run(["taskkill", "/F", "/T", "/PID", str(t[k])], capture_output=True)
                        else:
                            os.kill(t[k], 9)
                    except OSError:
                        pass

    def tickets(self):
        d = os.path.join(self.home, "tickets")
        out = []
        for n in (os.listdir(d) if os.path.isdir(d) else []):
            if n.endswith(".json"):
                try:
                    out.append(self.read_json("tickets", n))   # (one Windows refuses for a moment isn't a ticket gone)
                except (FileNotFoundError, ValueError):
                    pass
        return out

    def cli(self, *args, env=None, timeout=120):
        p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, encoding="utf-8",
                           errors="replace", env=dict(self.env, **(env or {})), timeout=timeout, cwd=self.cwd,
                           stdin=subprocess.DEVNULL)
        return p.returncode, p.stdout + p.stderr

    def in_home(self):
        patch = mock.patch.dict(os.environ, {k: v for k, v in self.env.items() if k.startswith("STUDIO_LOCK")})
        patch.start()
        self.addCleanup(patch.stop)

    def board(self, holds=(), queue=()):
        with sl.BoardLock(os.path.join(self.home, "board.json.lock")):      # never under a runner's save
            sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "down": {}, "holds": list(holds),
                                                                  "queue": list(queue)})

    def hold(self, mem, **more):
        """A running booking. Its peak is a measured one (cost_source "measured"), and its process (this test's) uses
        far less now, so Studio Lock 4 counts the rest of its peak as still to come: the measured stand-in for a big
        job taking its memory (never slower, Dec 17: a booking alone is never a reason to wait)."""
        return dict({"id": "big", "owner": "other", "job": "export", "type": "build", "resources": [], "cpu": 0,
                     "mem_gb": mem, "gpu": False, "started": ago(10), "expected_minutes": 30, "pid": os.getpid(),
                     "host": socket.gethostname(), "cost_source": "measured"}, **more)

    def read_json(self, *names):
        for attempt in range(20):                        # Windows refuses a read while a runner replaces the file
            try:
                with open(os.path.join(self.home, *names), encoding="utf-8") as f:
                    return json.load(f)
            except PermissionError:
                if attempt == 19:
                    raise
                time.sleep(0.1)

    def ticket(self, tid):
        return self.read_json("tickets", tid + ".json")

    def read_board(self):
        return self.read_json("board.json")

    def ticket_id(self, out):
        import re
        m = re.search(r"ticket (t[0-9a-f]{8})", out)
        self.assertTrue(m, out)
        return m.group(1)

    def py(self, code):
        return [sys.executable, "-c", code]


class Tickets(Base):
    def test_start_runs_by_itself_and_reports(self):
        code, out = self.cli("start", "--owner", "a", "--", *self.py("print('hello from the job'); raise SystemExit(3)"))
        self.assertEqual(code, 0, out)
        tid = self.ticket_id(out)
        code, out = self.cli("ticket", "status", tid, "--wait", "40")
        if code == 75:                                   # a slow machine: one more call
            code, out = self.cli("ticket", "status", tid, "--wait", "40")
        self.assertEqual(code, 3, out)                   # the job's own exit code
        self.assertIn("failed (exit 3)", out)
        self.assertIn("hello from the job", out)         # the last lines come with it
        code, out = self.cli("ticket", "log", tid)
        self.assertIn("hello from the job", out)
        t = self.ticket(tid)
        self.assertEqual((t["state"], t["exit_code"], os.path.realpath(t["cwd"])), ("failed", 3,
                                                                                    os.path.realpath(self.cwd)))
        self.assertNotIn("env", t)                       # the environment is never stored
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            self.assertNotIn(self.home, json.dumps([r for r in map(json.loads, f) if r["kind"] == "ticket"]))
        code, out = self.cli("ticket", "status", tid, "--json")
        self.assertEqual(json.loads(out.splitlines()[0])["ticket_state"], "failed")

    def test_a_wait_is_bounded(self):
        self.board(holds=[self.hold(47)])
        code, out = self.cli("start", "--owner", "a", "--mem", "4", "--", *self.py("pass"))
        tid = self.ticket_id(out)
        t0 = time.time()
        code, out = self.cli("ticket", "status", tid, "--wait", "2")
        self.assertEqual(code, 75, out)                  # not finished: ask again
        self.assertLess(time.time() - t0, 15)
        self.assertIn("waiting", out)
        self.assertIn("Next:", out)

    def test_run_ticket_keeps_its_place_and_starts_when_room_frees(self):
        self.board(holds=[self.hold(47)])
        job = self.py("open('done.txt', 'w').write('ok')")
        code, out = self.cli("run", "--ticket", "--owner", "a", "--job", "build it", "--minutes", "1", "--mem", "4",
                             "--", *job)
        self.assertEqual(code, 75, out)
        self.assertIn("Queued as ticket", out)
        self.assertIn("Don't run the same command again", out)
        tid = self.ticket_id(out)
        code, out = self.cli("run", "--ticket", "--owner", "a", "--job", "build it", "--minutes", "1", "--mem",
                             "4", "--", *job)
        self.assertEqual(self.ticket_id(out), tid)       # the same command is never queued twice
        self.assertIn("already waiting", out)
        q = [q for q in self.read_board()["queue"] if q.get("ticket") == tid]
        self.assertEqual(len(q), 1)
        self.assertEqual(len(self.read_board()["queue"]), 1)
        self.board()                                     # the big job ends
        code, out = self.cli("ticket", "status", tid, "--wait", "40")
        if code == 75:
            code, out = self.cli("ticket", "status", tid, "--wait", "40")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(os.path.join(self.cwd, "done.txt")))
        self.assertEqual(self.read_board()["holds"], [])

    def test_the_runner_outlives_the_agent(self):
        mark = os.path.join(self.home, "survived")
        job = self.py("import time; time.sleep(2); open(%r, 'w').close()" % mark)
        agent = [sys.executable, SCRIPT, "start", "--owner", "a", "--mem", "1", "--"] + job
        kw = dict(start_new_session=True) if os.name != "nt" else {}
        p = subprocess.Popen(agent, env=self.env, cwd=self.cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT,
                             **kw)
        out = p.communicate(timeout=60)[0].decode("utf-8", "replace")
        self.assertEqual(p.returncode, 0, out)
        tid = self.ticket_id(out)
        t = None
        for _ in range(100):                             # its runner and job are up
            t = self.ticket(tid)
            if t.get("job_pid"):
                break
            time.sleep(0.1)
        if os.name != "nt":
            try:
                os.killpg(p.pid, signal.SIGKILL)         # the agent's whole process group is stopped
            except OSError:
                pass
        else:
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(p.pid)], capture_output=True)
        code, out = self.cli("ticket", "status", tid, "--wait", "40")
        self.assertEqual(code, 0, out)
        self.assertTrue(os.path.exists(mark))

    def test_a_runner_that_dies_is_noticed_and_frees_its_place(self):
        self.board(holds=[self.hold(47)])
        code, out = self.cli("start", "--owner", "a", "--mem", "4", "--", *self.py("pass"))
        tid = self.ticket_id(out)
        t = None
        for _ in range(100):
            t = self.ticket(tid)
            if t.get("runner_pid") and any(q.get("ticket") == tid for q in self.read_board()["queue"]):
                break
            time.sleep(0.1)
        if os.name == "nt":
            subprocess.run(["taskkill", "/F", "/PID", str(t["runner_pid"])], capture_output=True)
        else:
            os.kill(t["runner_pid"], 9)
        time.sleep(0.5)
        code, out = self.cli("ticket", "status", tid)
        self.assertEqual(code, 1, out)
        self.assertIn("lost", out)
        self.cli("status")
        self.assertFalse(any(q.get("ticket") == tid for q in self.read_board()["queue"]))

    def test_cancel_a_waiting_ticket_never_a_running_one(self):
        self.board(holds=[self.hold(47)])
        code, out = self.cli("start", "--owner", "a", "--mem", "4", "--", *self.py("pass"))
        tid = self.ticket_id(out)
        code, out = self.cli("ticket", "cancel", tid, "--owner", "a")     # its owner (security 16)
        self.assertEqual(code, 0, out)
        code, out = self.cli("ticket", "status", tid, "--wait", "20")
        self.assertIn("canceled", out)
        self.assertFalse(any(q.get("ticket") == tid for q in self.read_board()["queue"]))
        self.board()
        code, out = self.cli("start", "--owner", "a", "--mem", "1", "--", *self.py("import time; time.sleep(8)"))
        tid = self.ticket_id(out)
        for _ in range(100):
            if self.cli("ticket", "status", tid)[1].find("running") >= 0:
                break
            time.sleep(0.2)
        code, out = self.cli("ticket", "cancel", tid, "--owner", "a")
        self.assertEqual(code, 1)
        self.assertIn("never stops a running job", out)


    def test_a_ticket_never_stores_the_command(self):
        code, out = self.cli("start", "--owner", "a", "--", *self.py("import sys; print('got', sys.argv[1])"),
                             "--api-key=supersecretvalue1")
        tid = self.ticket_id(out)
        for _ in range(3):
            code, out = self.cli("ticket", "status", tid, "--wait", "40")
            if code != 75:
                break
        self.assertEqual(code, 0, out)
        self.assertIn("got --api-key=supersecretvalue1", out)            # the job got the real command
        with open(os.path.join(self.home, "tickets", tid + ".json"), encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("supersecretvalue1", raw)
        self.assertIn("--api-key=***", self.ticket(tid)["command"])


    def test_logs_are_capped_and_dead_tickets_pruned(self):
        self.in_home()
        p = sl.ticket_file("t0000abcd", "log")
        with open(p, "wb") as f:
            f.write(b"a" * 5000 + b"END")
        self.assertTrue(sl.cap_log(p, most=1000, keep=100))
        self.assertEqual(os.path.getsize(p), 0)
        self.assertTrue(sl.log_bytes("t0000abcd").endswith(b"END"))
        dead = subprocess.Popen(self.py("pass"))
        dead.wait()
        sl.save_ticket({"id": "t0000abce", "state": "waiting", "owner": "a", "job": "x", "runner_pid": dead.pid,
                        "host": socket.gethostname(), "created": ago(10)})
        sl.prune_tickets()
        self.assertEqual(self.ticket("t0000abce")["state"], "lost")


    def test_a_revert_to_v3_never_strands_a_waiting_runner(self):
        self.in_home()
        self.assertTrue(sl.needs_v4(["_runner", "t12345678", "--", "make"]))
        self.assertTrue(sl.needs_v4(["run", "--", "make"]))                              # zero flags
        self.assertTrue(sl.needs_v4(["run", "--owner", "a", "--job", "j", "--minutes", "5", "--overnight"]))
        v3ok = ["run", "--owner", "a", "--job", "j", "--minutes", "5", "--wait", "9", "--", "make"]
        self.assertFalse(sl.needs_v4(v3ok))
        old = os.path.join(self.home, "old_v3.py")
        with open(old, "w") as f:
            f.write('x = 1\nif __name__ == "__main__":\n    pass\n')
        saved = dict(sl._restart)
        self.addCleanup(sl._restart.update, saved)
        with mock.patch.object(sl, "SCRIPT_FILE", old):
            for argv, ok in ((["_runner", "t12345678", "--", "make"], False), (v3ok, True)):
                sl._restart.update(argv=argv, stamp=(0, 0), seen=sl._file_stamp(), bad=None)
                self.assertEqual(sl.script_changed(), ok, argv)


    def test_a_lost_ticket_whose_job_runs_is_never_started_again(self):
        self.in_home()
        dead = subprocess.Popen(self.py("pass"))
        dead.wait()
        job = subprocess.Popen(self.py("import time; time.sleep(30)"))
        self.addCleanup(job.kill)
        sl.save_ticket({"id": "t0000abcf", "state": "running", "owner": "a", "job": "x", "runner_pid": dead.pid,
                        "job_pid": job.pid, "job_pid_start": sl.pid_start(job.pid), "host": socket.gethostname(),
                        "created": ago(5)})
        code, out = self.cli("ticket", "status", "t0000abcf")
        self.assertEqual(code, 75, out)
        self.assertIn("still running. Don't start it again", out)
        self.assertNotIn("start the job again", out)


    def test_small_ticket_rules(self):
        self.in_home()
        cmd = self.py("print(1)")
        runner = subprocess.Popen(self.py("import time; time.sleep(60)"))
        self.addCleanup(runner.wait)
        self.addCleanup(runner.kill)
        sl.save_ticket({"id": "t0000abd0", "state": "waiting", "owner": "a", "job": "x", "runner_pid": runner.pid,
                        "runner_start": sl.pid_start(runner.pid), "host": socket.gethostname(), "created": sl.iso(),
                        "command_hash": sl.command_hash(cmd, self.cwd)})
        code, out = self.cli("run", "--owner", "a", "--", *cmd)
        self.assertEqual(code, 75, out)                  # its ticket waits: a plain run never makes a second copy
        self.assertIn("already waiting as ticket t0000abd0", out)
        code, out = self.cli("start", "--owner", "a", "--minutes", "999", "--", *self.py("print(2)"))
        self.assertNotEqual(code, 0)
        self.assertIn("at most 240 minutes", out)
        other = os.path.join(self.home, "elsewhere")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_BOARD": os.path.join(other, "board.json")}), \
                mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"mode": "my-order"})
        self.assertTrue(os.path.exists(os.path.join(other + "-private", "priorities.json")))   # follows the board

    def test_a_ticket_booking_carries_its_jobs_pid(self):
        code, out = self.cli("start", "--owner", "a", "--", *self.py("import time; time.sleep(4)"))
        tid = self.ticket_id(out)
        for _ in range(100):
            t = self.ticket(tid)
            if t.get("job_pid") and (self.read_board()["holds"] or [{}])[0].get("job_pid"):
                break
            time.sleep(0.1)
        h = self.read_board()["holds"][0]
        self.assertEqual(h["pid"], t["job_pid"])          # what v3 and the kit check
        self.assertEqual(h["runner_pid"], t["runner_pid"])


class TurnOrder(Base):
    def test_the_queue_decides_not_whoever_asks_first(self):
        self.in_home()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"lumin": "high"}, "mode": "my-order"})
        q = {"owner": "lumin", "job": "release build", "type": "build", "resources": [], "cpu": 0, "mem_gb": 10,
             "gpu": False, "since": ago(1), "seen": sl.iso(), "expected_minutes": 20}
        self.board(holds=[self.hold(15)], queue=[q])
        code, out = self.cli("claim", "--owner", "other-agent", "--job", "long render", "--minutes", "60", "--pid",
                             str(os.getpid()), "--mem", "10")
        self.assertEqual(code, 75, out)                  # it fits, but a job ahead in line wouldn't fit beside it
        self.assertIn("waiting behind lumin ('release build'), ahead in line", out)
        self.assertIn("High (owner lumin, set by you) (+20.0)", out)
        sl.save_priorities({"owners": {"lumin": "high"}})                   # Auto: the planner agrees
        self.assertEqual(self.cli("claim", "--owner", "other-agent", "--job", "long render", "--minutes", "60",
                                  "--pid", str(os.getpid()), "--mem", "10")[0], 75)
        code, out = self.cli("claim", "--owner", "lumin", "--job", "release build", "--minutes", "20", "--pid",
                             str(os.getpid()), "--mem", "10", "--type", "build")
        self.assertEqual(code, 0, out)

    def test_a_job_ahead_whose_agent_left_is_not_waited_for(self):
        q = {"owner": "gone", "job": "x", "type": "build", "resources": [], "cpu": 0, "mem_gb": 10, "gpu": False,
             "since": ago(5), "seen": ago(10), "expected_minutes": 2, "waiting_on_purpose": True}
        self.board(holds=[self.hold(15)], queue=[q])
        code, out = self.cli("claim", "--owner", "me", "--job", "y", "--minutes", "60", "--pid", str(os.getpid()),
                             "--mem", "10")
        self.assertEqual(code, 0, out)

    def test_fair_turns_beat_any_priority(self):
        self.in_home()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        old = {"owner": "patient", "job": "a", "since": ago(40), "seen": sl.iso(), "mem_gb": 1}
        vip = {"owner": "vip", "job": "b", "since": ago(1), "seen": sl.iso(), "mem_gb": 1}
        night = {"owner": "n", "job": "c", "since": ago(90), "seen": sl.iso(), "lane": "overnight", "mem_gb": 1}
        rows = sl.ranked([vip, night, old], sl.load_priorities())
        self.assertEqual([r[0]["owner"] for r in rows], ["patient", "vip", "n"])
        self.assertIn("a fair turn", sl.explain(rows[0][2]))


    def test_one_arbiter_so_two_waiters_never_hold_each_other_up(self):
        a = {"owner": "a", "job": "unit tests", "type": "test", "resources": [], "cpu": 0, "mem_gb": 14, "gpu": False,
             "since": ago(20), "seen": sl.iso(), "expected_minutes": 10}
        b = {"owner": "b", "job": "quick", "type": "other", "resources": [], "cpu": 0, "mem_gb": 14, "gpu": False,
             "since": ago(1), "seen": sl.iso(), "expected_minutes": 1, "waiting_on_purpose": True}
        self.board(holds=[self.hold(12)], queue=[a, b])     # each fits alone, not both
        got = [self.cli("claim", "--owner", o, "--job", j, "--minutes", m, "--pid", str(os.getpid()), "--mem", "14",
                        "--type", t, *w)[0]
               for o, j, m, t, w in (("a", "unit tests", "10", "test", ()), ("b", "quick", "1", "other",
                                                                             ("--wait", "0.01")))]
        self.assertIn(0, got)                            # one of them starts; neither waits for the other forever


    def test_a_job_ahead_that_cannot_start_now_is_not_waited_for(self):
        self.in_home()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"mode": "my-order"})
        a = {"owner": "a", "job": "render", "type": "render", "resources": [], "cpu": 0, "mem_gb": 21, "gpu": True,
             "since": ago(20), "seen": sl.iso(), "expected_minutes": 30}
        self.board(holds=[self.hold(24)], queue=[a])
        code, out = self.cli("claim", "--owner", "b", "--job", "build", "--minutes", "5", "--pid", str(os.getpid()),
                             "--mem", "6", env={"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=40,gpu=90"})
        self.assertEqual(code, 0, out)                   # a waits for the busy graphics card anyway
        self.board(holds=[self.hold(24)], queue=[dict(a, gpu=False)])
        sl.set_mode("using")
        code, out = self.cli("claim", "--owner", "b", "--job", "lint", "--minutes", "5", "--pid", str(os.getpid()),
                             "--mem", "4", "--cpu", "2")
        self.assertEqual(code, 0, out)                   # light jobs still start while the person uses the computer


class Priorities(Base):
    def test_every_score_is_explained(self):
        q = {"owner": "a", "job": "unit", "type": "test", "since": ago(12), "waiting_on_purpose": True,
             "expected_minutes": 4, "ready_by": sl.iso(sl.now() + datetime.timedelta(minutes=10))}
        parts = dict(sl.score_parts(q, {"data": {}}, sl.Knowledge(), {"a": 1.0, "b": 9.0}, {}))
        self.assertAlmostEqual(parts["waiting 12 min"], 3.0, places=1)
        self.assertEqual(parts["blocks an agent"], 5.0)
        self.assertIn("short, about 4 min", parts)
        self.assertIn("a test that may fail, so the news should come early", parts)
        self.assertGreater(parts["a used less than most this week"], 0)
        self.assertTrue(any(k.startswith("ready by") for k in parts))
        text = sl.explain(sl.score_parts(q, {"data": {}}, None, {}, {}))
        self.assertIn("waiting 12 min (+3.0), blocks an agent (+5.0)", text)

    def test_levels_most_specific_first(self):
        pr = {"data": {"owners": {"a": "high"}, "types": {"test": "low"}, "jobs": {"t12345678": "urgent"},
                       "hours": {"0-24": "low"}}}
        self.assertEqual(sl.level_of({"owner": "a", "type": "test"}, pr)[0], "high")
        self.assertEqual(sl.level_of({"owner": "b", "type": "test"}, pr)[0], "low")
        self.assertEqual(sl.level_of({"owner": "a", "ticket": "t12345678"}, pr)[0], "urgent")
        self.assertEqual(sl.level_of({"owner": "a", "level": "low"}, pr), ("low", "set by its agent"))
        self.assertEqual(sl.level_of({"owner": "z", "level": "urgent"}, {"data": {}})[0], "normal")  # forged
        q = {"owner": "a", "job": "render", "since": ago(3)}
        pr = {"data": {"jobs": {"render": "urgent", sl.handle(q): "high"}}}
        self.assertEqual(sl.level_of(q, pr)[0], "high")                 # by its shown name
        copy = {"owner": "a", "job": "render", "since": ago(1)}         # an agent copying owner and job name
        self.assertEqual(sl.level_of(copy, pr)[0], "normal")            # gets neither

    def test_agents_cannot_raise_a_priority(self):
        code, out = self.cli("run", "--priority", "high", "--", *self.py("pass"))
        self.assertEqual(code, 2)
        self.assertIn("High and Urgent are the person's", out)
        code, out = self.cli("priority", "set", "owner", "me", "urgent")        # no terminal here
        self.assertEqual(code, 1)
        self.assertIn("not changed", out)
        code, out = self.cli("priority", "set", "owner", "me", "urgent", env={"CLAUDECODE": "1"})
        self.assertIn("looks like an agent's shell: the variable CLAUDECODE is set here (CLAUDECODE=1)", out)
        self.assertFalse(os.path.exists(os.path.join(self.home + "-private", "priorities.json")))

    def test_a_hand_edited_file_is_ignored(self):
        self.in_home()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"a": "low"}})
        self.assertEqual(sl.load_priorities()["data"], {"owners": {"a": "low"}})
        p = os.path.join(self.home + "-private", "priorities.json")
        with open(p) as f:
            d = json.load(f)
        d["data"]["owners"]["a"] = "urgent"
        with open(p, "w") as f:
            json.dump(d, f)
        pr = sl.load_priorities()
        self.assertEqual(pr["data"], {})
        self.assertIn("changed outside Studio Lock", pr["ignored"])
        if os.name != "nt":
            self.assertEqual(os.stat(os.path.join(self.home + "-private", "person.key")).st_mode & 0o777, 0o600)

    @unittest.skipIf(os.name == "nt", "a POSIX terminal")
    def test_the_person_confirms_at_the_terminal(self):
        import pty
        import threading
        master, slave = pty.openpty()
        self.addCleanup(os.close, master)
        self.addCleanup(os.close, slave)
        name = os.ttyname(slave)
        seen = []

        def person(answer):
            buf = b""
            while b"Enter" not in buf:
                buf += os.read(master, 1024)
            seen.append(buf)
            word = buf.split(b"Type ")[1].split()[0]
            os.write(master, (answer or word.decode()).encode() + b"\n")
        for answer, ok in ((None, True), ("wrong", False)):
            th = threading.Thread(target=person, args=(answer,), daemon=True)
            th.start()
            with mock.patch.object(sl, "agent_here", lambda: None), \
                    mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": self.home}):   # its audit line: this home
                got = sl.person_confirms("owner x becomes high", tty=name, seconds=10, check_terminal=False)
            th.join(5)
            self.assertEqual(got[0], ok, got)
        self.assertIn(b"owner x becomes high", seen[0])

    def test_nudges_teach_bounded_and_fading_and_offer_a_rule_once(self):
        self.in_home()
        lesson = lambda days: {"time": ago(days * 1440), "a": ["lumin", "test", "morning"],
                               "b": ["base", "build", "morning"]}
        th = sl.nudge_strengths({"nudges": [lesson(0)] * 50})
        self.assertLessEqual(max(abs(v) for v in th.values()), sl.NUDGE_CAP)      # bounded
        fresh = sl.nudge_strengths({"nudges": [lesson(0)]})["lumin|test|morning"]
        old = sl.nudge_strengths({"nudges": [lesson(10)]})["lumin|test|morning"]
        self.assertGreater(fresh, old * 2)                                        # fades over two weeks
        self.assertEqual(sl.nudge_strengths({"nudges": [lesson(30)]}), {})
        self.assertEqual(sl.rule_offers({"nudges": [lesson(0)] * 2}), [])
        offers = sl.rule_offers({"nudges": [lesson(0)] * 3})
        self.assertEqual([o["kind"] for o in offers], ["owner", "type"])
        self.assertIn("priority set owner lumin high", offers[0]["text"])
        self.assertEqual(sl.rule_offers({"nudges": [lesson(0)] * 3 + [
            {"time": sl.iso(), "a": ["base", "x", "y"], "b": ["lumin", "x", "y"]}]})[0]["kind"], "type")
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"nudges": [lesson(0)] * 3})
        code, out = self.cli("status")
        self.assertIn("idea: you moved owner lumin's jobs ahead of base's 3 times", out)
        code, out = self.cli("status")
        self.assertNotIn("idea:", out)                                             # offered once
        q = {"owner": "lumin", "type": "test", "job": "x"}
        with mock.patch.object(sl, "hour_bucket", lambda t=None: "morning"):
            parts = dict(sl.score_parts(q, sl.load_priorities(), None, {}, sl.nudge_strengths(
                sl.load_priorities()["data"])))
        self.assertTrue(any(k.startswith("from your nudges") for k in parts), parts)

    def test_a_nudge_moves_one_job_ahead_now(self):
        a = {"owner": "a", "job": "slow", "since": ago(3), "expected_minutes": 60}
        b = {"owner": "b", "job": "quick", "since": ago(2), "expected_minutes": 2, "waiting_on_purpose": True}
        pr = {"data": {"pins": [{"time": sl.iso(), "a": sl.handle(a), "b": sl.handle(b)}]}}
        rows = sl.ranked([a, b], pr)
        self.assertEqual(rows[0][0]["owner"], "a")
        self.assertIn("moved ahead of b 'quick' by you", sl.explain(rows[0][2]))
        self.assertEqual(sl.ranked([a, b], {"data": {"mode": "my-order"}})[0][0]["owner"], "a")  # first come


class Overnight(Base):
    def test_the_gate(self):
        lv, normal = {"cpu": 5}, {"mode": "normal"}
        b = {"holds": [], "queue": [], "down": {}}
        self.assertIn("you are at the computer", sl.overnight_refusal(b, {"state": "active"}, lv, normal))
        self.assertIsNone(sl.overnight_refusal(b, {"state": "away"}, lv, normal))
        self.assertIsNone(sl.overnight_refusal(b, {"state": "unknown"}, lv, normal))
        self.assertIn("idle", sl.overnight_refusal(b, {"state": "unknown"}, {"cpu": 60}, normal))
        day = {"holds": [self.hold(1)], "queue": [], "down": {}}
        self.assertIn("idle", sl.overnight_refusal(day, {"state": "unknown"}, lv, normal))
        self.assertIsNone(sl.overnight_refusal(day, {"state": "away"}, lv, normal))
        night = {"holds": [self.hold(1, lane="overnight", started=ago(3))], "queue": [], "down": {}}
        self.assertIn("one start every 10 minutes", sl.overnight_refusal(night, {"state": "away"}, lv, normal))
        self.assertIn("paused", sl.overnight_refusal(b, {"state": "away"}, lv, {"mode": "paused"}))

    @unittest.skipUnless(sys.platform.startswith("linux"), "Linux reports no presence, so idle decides")
    def test_overnight_jobs_never_hold_up_daytime_jobs(self):
        code, out = self.cli("claim", "--overnight", "--owner", "n", "--job", "nightly", "--minutes", "30",
                             "--pid", str(os.getpid()), "--mem", "10")
        self.assertEqual(code, 0, out)
        code, out = self.cli("claim", "--overnight", "--owner", "n", "--job", "nightly 2", "--minutes", "30",
                             "--pid", str(os.getpid()), "--mem", "10")
        self.assertEqual(code, 75)
        self.assertIn("one start every 10 minutes", out)
        b = self.read_board()
        b["queue"][0]["since"] = ago(45)                 # long waiting, but overnight: no fair turn over day jobs
        for h in b["holds"]:
            h["started"] = ago(5)                        # the nightly job is past its first minutes (job_fresh)
        sl.write_json(os.path.join(self.home, "board.json"), b)
        self.assertEqual(self.cli("claim", "--owner", "day", "--job", "d", "--minutes", "5", "--pid",
                                  str(os.getpid()), "--mem", "30")[0], 0)


    def test_an_overnight_entry_never_looks_like_a_fair_turn_to_v3(self):
        self.in_home()
        self.board(holds=[self.hold(40)])
        c = {"cpu": 2, "mem_gb": 20, "gpu": False, "source": "given"}
        first = ago(45)
        ok, why = sl.try_book(sl.load_config(os.path.join(self.home, "config.json")), "n", "render", 30, os.getpid(),
                              "render", [], c, "ticket", extra={"lane": "overnight", "since": first})
        self.assertFalse(ok)
        q = self.read_board()["queue"][0]
        self.assertLess(sl.minutes_since(q["since"]), 1)          # what v3 and the kit read
        self.assertEqual(q["queued"], first)                      # what Studio Lock 4 reads
        self.assertGreater(sl.minutes_since(sl.queued_at(q)), 40)


class Output(Base):
    def test_a_slow_reader_gets_all_of_the_output(self):
        p = subprocess.Popen([sys.executable, SCRIPT, "run", "--owner", "a", "--", *self.py(
            "import sys; sys.stdout.write('x' * 2000000 + chr(10) + 'THE END' + chr(10))")], stdout=subprocess.PIPE,
            stderr=subprocess.DEVNULL, env=self.env, cwd=self.cwd, stdin=subprocess.DEVNULL)
        time.sleep(4)                                    # the reader is slow: the job ends long before it reads
        out = p.stdout.read()
        p.wait(60)
        self.assertIn(b"THE END", out)
        self.assertGreaterEqual(out.count(b"x"), 2000000)


class KeepAwake(Base):
    def test_the_hold_ends_with_the_job(self):
        job = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(1)"])
        fake = None
        if sys.platform.startswith("linux"):              # a stand-in systemd-inhibit: drops its options, runs the rest
            fake = os.path.join(self.home, "systemd-inhibit")
            with open(fake, "w") as f:
                f.write("#!/bin/sh\nshift 4\nexec \"$@\"\n")
            os.chmod(fake, 0o755)
        real = shutil.which
        with mock.patch.object(sl.shutil, "which", lambda n: fake if n == "systemd-inhibit" else real(n)):
            h = sl.keep_awake(job.pid)
        if os.name == "nt":
            self.assertEqual(h, "win")
            sl.release_awake(h)
            job.wait()
            return
        self.assertIsNotNone(h)
        job.wait()
        h.wait(20)                                        # it ends by itself with the job, even if nobody releases it
        self.assertIsNotNone(h.returncode)

    def test_wsl_jobs_keep_windows_awake_through_the_stand_in(self):
        compile(sl.WSL_STAND_IN_AWAKE, "stand-in", "exec")
        self.assertIn("SetThreadExecutionState(0x80000001)", sl.WSL_STAND_IN_AWAKE)
        seen = []

        def stand_in(py, stdin, awake=False):
            seen.append(awake)
            raise OSError("stop here")
        with mock.patch.object(sl, "_stand_in", stand_in), mock.patch.dict(os.environ, {
                "STUDIO_LOCK_V4_OWNERS": "a", "STUDIO_LOCK_HOME": self.home}):
            for owner in ("a", "b"):
                with self.assertRaises(OSError):
                    sl._wsl_run(["py"], "s", ["run", "--owner", owner, "--job", "j", "--minutes", "5", "--", "x"], 0)
        self.assertEqual(seen, [True, False])

    def test_pausable_is_recorded(self):
        code, out = self.cli("claim", "--overnight", "--owner", "n", "--job", "nightly", "--minutes", "30", "--pid",
                             str(os.getpid()), "--mem", "1", env={"STUDIO_LOCK_FAKE_LIVE": "cpu=5,avail=40,gpu=0"})
        b = self.read_board()
        self.assertIs((b["holds"] or b["queue"])[0]["pausable"], True, out)
        self.board(holds=[self.hold(47)])
        code, out = self.cli("start", "--pausable", "--owner", "a", "--mem", "4", "--", *self.py("pass"))
        self.assertIs(self.ticket(self.ticket_id(out))["pausable"], True)


class Stuck(Base):
    def test_flagged_never_stopped_and_memory_reconsidered(self):
        self.in_home()
        h = self.hold(20, pid=4242, via="claim")
        t = {4242: [1, 4242, 3.0, "agent job", 10.0]}
        with mock.patch.object(sl, "proc_table", lambda: t), mock.patch.object(sl, "IS_WIN", False):
            sl.note_activity({"holds": [h]})
            self.assertNotIn("idle_since", h)
            h["cpu_seen"][1] = ago(5)                     # five minutes later, no processor used
            sl.note_activity({"holds": [h]})
        self.assertIn("idle_since", h)
        self.assertEqual(h["mem_now_gb"], 3.0)
        self.assertIsNone(sl.stuck_info(h, {}))
        h["idle_since"], h["idle_clock"] = ago(25), None
        self.assertEqual(sl.stuck_info(h, {}), {"idle_minutes": 25, "start_beside": False})
        self.assertEqual(sl.counted_mem(h), 20)
        self.assertEqual(sl.stuck_info(h, {}, beside=20)["start_beside"], True)
        self.assertEqual(sl.counted_mem(h, beside=20), 3.0)
        t[4242][4] = 40.0
        h["cpu_seen"][1] = ago(2)
        with mock.patch.object(sl, "proc_table", lambda: t), mock.patch.object(sl, "IS_WIN", False):
            sl.note_activity({"holds": [h]})
        self.assertNotIn("idle_since", h)                 # working again

    def test_status_says_so(self):
        self.board(holds=[self.hold(20, idle_since=ago(30), cpu_seen=[1.0, sl.iso()])])
        code, out = self.cli("status")
        self.assertIn("likely stuck: almost no processor for 30 min", out)
        self.assertIn("never stops it", out)
        s = json.loads(self.cli("status", "--json")[1])
        self.assertEqual(s["running"][0]["likely_stuck"]["idle_minutes"], 30)


class Mcp(Base):
    def test_the_shim(self):
        msgs = [{"jsonrpc": "2.0", "id": 1, "method": "initialize", "params": {"protocolVersion": "2024-11-05"}},
                {"jsonrpc": "2.0", "method": "notifications/initialized"},
                {"jsonrpc": "2.0", "id": 2, "method": "tools/list"},
                {"jsonrpc": "2.0", "id": 3, "method": "tools/call", "params": {"name": "start_job", "arguments": {
                    "command": [sys.executable, "-c", "print('via mcp')"], "owner": "m"}}},
                {"jsonrpc": "2.0", "id": 4, "method": "tools/call", "params": {"name": "start_job", "arguments": {
                    "command": ["x"], "priority": "urgent"}}},
                {"jsonrpc": "2.0", "id": 5, "method": "tools/call", "params": {"name": "status", "arguments": {}}}]
        p = subprocess.run([sys.executable, SCRIPT, "mcp"], input="\n".join(json.dumps(m) for m in msgs) + "\nx\n",
                           capture_output=True, encoding="utf-8", env=self.env, cwd=self.cwd, timeout=120)
        out = [json.loads(x) for x in p.stdout.splitlines()]
        self.assertEqual([o.get("id") for o in out], [1, 2, 3, 4, 5, None])   # every line is JSON-RPC
        self.assertEqual(out[0]["result"]["protocolVersion"], "2024-11-05")
        self.assertEqual(sorted(t["name"] for t in out[1]["result"]["tools"]),
                         ["job_status", "release", "start_job", "status"])
        self.assertFalse(out[2]["result"]["isError"])
        tid = json.loads(out[2]["result"]["content"][0]["text"].splitlines()[-1])["id"]
        self.assertTrue(out[3]["result"]["isError"])
        self.assertIn("only low or normal", out[3]["result"]["content"][0]["text"])
        p = subprocess.run([sys.executable, SCRIPT, "mcp"], input=json.dumps(
            {"jsonrpc": "2.0", "id": 9, "method": "tools/call", "params": {"name": "job_status", "arguments": {
                "ticket": tid, "wait_seconds": 40}}}) + "\n", capture_output=True, encoding="utf-8", env=self.env,
            cwd=self.cwd, timeout=120)
        d = json.loads(json.loads(p.stdout)["result"]["content"][0]["text"].splitlines()[-1])
        self.assertEqual((d["state"], d["exit"]), ("done", 0), d)
        self.assertIn("via mcp", d["tail"])


class Help(Base):
    def test_help_is_enough_for_an_agent(self):
        code, out = self.cli("--help")
        for words in ("run --ticket", "ticket status ID --wait 40", "75", "agent-help"):
            self.assertIn(words, out)
        self.assertNotIn("_runner", out)
        for sub, words in (("start", "Returns at once (exit 0)"), ("ticket", "at most 40 seconds"),
                           ("run", "Exit 75 means busy"), ("priority", "Agents can't change these")):
            code, out = self.cli(sub, "--help")
            self.assertIn(words, " ".join(out.split()), sub)
        code, out = self.cli("agent-help")
        for words in ("run -- <command>", "Do NOT run the same command again", "High and Urgent"):
            self.assertIn(words, out)
        for f in (SCRIPT,):
            text = open(f, encoding="utf-8").read()
            self.assertFalse(any(ch in text for ch in ("\u2014", "\u2013")))


if __name__ == "__main__":
    unittest.main()
