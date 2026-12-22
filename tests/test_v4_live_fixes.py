"""Studio Lock 4, fixes to the file live on the studio PC (f1d6101, Dec 17, 2026), from an independent review: jobs
that just started count at their booking until their first reading, a paused job's room goes only to the job it was
paused for and only as much as it really uses, a v3 agent's long waiter is not starved, a claimed job keeps the
one-reading processor gate at the desk, and every job Studio Lock starts on Windows is held below normal priority.
Run: python -m unittest discover tests."""
import ctypes
import os
import socket
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402


def running_since(minutes=10):
    """A running job's start, past its first minutes (job_fresh, the release candidate's review: until then a job
    counts at its booking even with a small first reading)."""
    import datetime
    return sl.iso(sl.now() - datetime.timedelta(minutes=minutes))


def hold(i, mem, owner=None, job=None, **more):
    h = {"id": "h%d" % i, "owner": owner or "agent-%d" % i, "job": job or "job %d" % i, "type": "test",
         "resources": [], "cpu": 0, "soft_cpu": 4, "mem_gb": mem, "gpu": False, "started": running_since(),
         "expected_minutes": 60, "pid": os.getpid(), "pid_start": sl.pid_start(os.getpid()),
         "host": socket.gethostname(), "cost_source": "given", "via": "claim"}
    h.update(more)
    return h


def fresh(i, mem, owner=None, job=None, **more):
    """A job that just started: no reading of its own yet. cpu_seen keeps note_activity from reading it in this
    test (it reads a booking at most once a minute), so the claim below sees it as it was a moment after start."""
    return hold(i, mem, owner, job, cpu_seen=[0.0, sl.iso()], **dict({"started": sl.iso()}, **more))


LV = {"cpu": 10.0, "gpu": 0.0, "pressure": "normal", "commit_free_gb": None, "disk": {}}
MODE = {"mode": "normal"}


class Fixes(Base):
    def put_board(self, holds, queue=()):
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": holds, "queue": list(queue),
                                                              "down": {}})

    def m(self, **more):
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        return dict(sl.machine(cfg, v4=True), **more)

    # ---------------------------------------------------------------- 1. fresh jobs count at their booking

    def test_four_jobs_that_just_started_count_at_their_booking_until_their_first_reading(self):
        """Four 8 GB jobs started a moment ago, none read yet, 25.5 GB free: a fifth 8 GB job waits, and the wait
        names the numbers and says why. Once readings show they use little, it starts."""
        self.in_home()
        env = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=25.5,gpu=0")
        self.put_board([fresh(i, 8.0, None, "t%d" % i) for i in range(1, 5)])
        code, out = self.claim("c", "fifth", "--mem", "8", env=env)
        self.assertEqual(code, 75, out)
        self.assertIn("25.5 GB is free now, this job may use 8.0 GB", out)
        self.assertIn("32.0 GB is counted for 4 jobs that just started", out)
        self.assertIn("at their booking until their first reading", out)
        settled = [hold(i, 8.0, None, "t%d" % i, mem_now_gb=0.5, cpu_seen=[0.0, sl.iso()]) for i in range(1, 5)]
        self.put_board(settled)
        code, out = self.claim("c", "fifth", "--mem", "8", env=env)
        self.assertEqual(code, 0, out)                  # 25.5 - 6.4 floor = 19.1 GB: no measured peak to come
        self.put_board([dict(h, cost_source="measured") for h in settled])
        code, out = self.claim("c", "fifth again", "--mem", "8", env=env)
        self.assertEqual(code, 0, out)                  # measured: only the largest 7.5 GB to come is kept

    def test_fresh_jobs_add_up_but_settled_peaks_never_do(self):
        self.in_home()
        lv = dict(LV, avail_gb=40.0)
        b = {"holds": [fresh(1, 6.0), fresh(2, 4.0, cost_source="default"),
                       hold(3, 8.0, cost_source="measured", mem_now_gb=1.0),
                       hold(4, 8.0, cost_source="measured", mem_now_gb=2.0)], "queue": [], "down": {}}
        b["holds"][1]["started"] = b["holds"][0]["started"]   # one moment for both, also when a second passes in between
        r = sl.memory_room(self.m(), lv, b, None, ("x", "y"))
        self.assertEqual(r["fresh_gb"], 10.0)            # 6 + 4: each just-started job at its booking, summed
        self.assertEqual(r["settled_gb"], 7.0)           # only the largest still to come (8 - 1), never 7 + 6
        self.assertEqual(r["room_gb"], round(40.0 - 6.4 - 10.0 - 7.0, 2))
        old = sl.minutes_since
        with mock.patch.object(sl, "minutes_since", lambda t: 5.0 if t == b["holds"][0]["started"] else old(t)):
            self.assertEqual(sl.memory_room(self.m(), lv, b, None, ("x", "y"))["fresh"], [])   # past its first minutes

    # ---------------------------------------------------------------- 2. a paused job's room

    def paused(self, **more):
        return hold(1, 16.0, "low", "overnight", paused="priority", paused_for="vip\nrelease", mem_now_gb=1.0,
                    cpu_seen=[0.0, sl.iso()], **more)

    def test_a_paused_jobs_room_goes_only_to_the_job_it_was_paused_for_and_only_what_it_uses(self):
        self.in_home()
        lv = dict(LV, avail_gb=10.0)
        b = {"holds": [self.paused()], "queue": [], "down": {}}
        with mock.patch.object(sl, "swap_ok", lambda: True):
            other = sl.memory_room(self.m(), lv, b, None, ("c", "unrelated"))
            vip = sl.memory_room(self.m(), lv, b, None, ("vip", "release"))
            words = sl.room_words(vip, 8.0)
        self.assertAlmostEqual(other["room_gb"], 3.6)    # 10 - 6.4, never 10 + 16 - 6.4 = 19.6
        self.assertAlmostEqual(vip["room_gb"], 4.6)      # its own: what the paused job really uses (1 GB)
        self.assertIn("10.0 GB is free now", words)      # "free now" is the measured number only
        self.assertIn("1.0 GB more can come back from jobs paused so this one can start", words)

    def test_an_unrelated_job_never_starts_on_a_paused_jobs_booking(self):
        self.in_home()
        os.environ.update(STUDIO_LOCK_V4_OWNERS="*", STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=10,gpu=0")
        self.put_board([self.paused(pid=os.getpid())])
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        c = {"cpu": 2, "mem_gb": 8.0, "gpu": False, "source": "given"}
        with mock.patch.object(sl, "swap_ok", lambda: True):     # in this process, so the pretend swap counts
            ok, why = sl.try_book(cfg, "c", "unrelated", 10, os.getpid(), "test", [], c, "claim")
        self.assertFalse(ok, why)
        self.assertIn("10.0 GB is free now, this job may use 8.0 GB", why)

    def test_making_room_counts_what_pausing_really_gives_back(self):
        self.in_home()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        pr = sl.load_priorities()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"
        h = hold(1, 16.0, "low", "overnight", pausable=True, job_pid=os.getpid(), mem_now_gb=1.0)
        b = {"holds": [h], "queue": [], "down": {}}
        me = {"owner": "vip", "job": "release", "mem_gb": 8.0, "gpu": False, "resources": []}
        c = {"cpu": 2, "mem_gb": 8.0, "gpu": False, "source": "given"}
        with mock.patch.object(sl, "swap_ok", lambda: True):
            m = sl.live_memory_m(self.m(), dict(LV, avail_gb=10.0), b, me)
            self.assertIsNone(sl.room_to_make(b, me, c, m, pr))   # pausing frees 1 GB, it needs 4.4: no pause
            b["holds"][0]["mem_now_gb"] = 12.0
            self.assertEqual([x["id"] for x in sl.room_to_make(b, me, c, m, pr)], ["h1"])   # 12 GB would do

    # ---------------------------------------------------------------- 3. a v3 agent's long waiter

    def v3_case(self, elder_more=(), c_more=(), names=(), avail=40.0, holds=()):
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "b7 base"
        old = sl.iso(sl.now() - sl.datetime.timedelta(minutes=31))
        elder = dict({"owner": "lap pals", "job": "build", "type": "build", "resources": [], "cpu": 4, "mem_gb": 2.0,
                      "gpu": False, "since": old, "seen": sl.iso(), "host": socket.gethostname()}, **dict(elder_more))
        b = {"holds": list(holds), "queue": [elder], "down": {}}
        c = dict({"cpu": 4, "mem_gb": 2.0, "gpu": False, "source": "given"}, **dict(c_more))
        return sl.refusal_v4(b, ("b7 base", "test"), c, list(names), dict(LV, avail_gb=avail), {}, MODE, self.m())

    def test_a_v3_agents_fair_turn_holds_only_for_what_this_start_would_take(self):
        """Dec 18 review: a v3 job that has waited its fair turn holds a new heavy v4 start only when that start
        would take what it waits for (measured room for both, the graphics card, a device), and the wait names it."""
        self.in_home()
        self.assertIsNone(self.v3_case())                       # plenty of measured room, nothing shared: no hold
        why = self.v3_case(elder_more={"mem_gb": 20.0}, c_more={"mem_gb": 12.0}, avail=30.0)
        self.assertTrue(why.startswith("waiting behind lap pals ('build'), which has waited 31 minutes; "), why)
        self.assertIn("this job may use 12.0 GB and the job that has waited longer 20.0 GB", why)
        why = self.v3_case(elder_more={"gpu": True}, c_more={"gpu": True})
        self.assertIn("it needs the graphics card, which this job would take (Studio Lock 3 books it", why)
        self.assertNotIn("GB", why)
        why = self.v3_case(elder_more={"resources": ["phone"]}, names=["phone"])
        self.assertIn("it needs phone, which this job would take", why)
        self.assertIsNone(self.v3_case(elder_more={"gpu": True}))           # graphics this job doesn't need
        self.assertIsNone(self.v3_case(elder_more={"resources": ["phone"]}))  # a device this job doesn't need
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "b7 base"
        light = {"mem_gb": 1.0, "cpu": 1}
        self.assertIsNone(self.v3_case(elder_more={"gpu": True}, c_more=dict(light, gpu=False)))
        young = sl.iso(sl.now() - sl.datetime.timedelta(minutes=5))
        self.assertIsNone(self.v3_case(elder_more={"gpu": True, "since": young}, c_more={"gpu": True}))

    def test_a_v3_job_waiting_for_something_else_holds_nothing(self):
        """Its own wait is for a device that is signed out, or a graphics card another job holds, that this job
        doesn't need: holding this job would be a wait with no measured reason."""
        self.in_home()
        printer = hold(1, 2.0, "other", "print", resources=["printer"])
        tight = {"mem_gb": 20.0}
        self.assertIsNotNone(self.v3_case(elder_more=dict(tight, resources=["printer"]), c_more={"mem_gb": 12.0},
                                          avail=30.0))           # the printer is free: the room is what it waits for
        self.assertIsNone(self.v3_case(elder_more=dict(tight, resources=["printer"]), c_more={"mem_gb": 12.0},
                                       avail=30.0, holds=[printer]))
        self.assertIsNone(self.v3_case(elder_more={"resources": ["printer", "phone"], "gpu": True},
                                       c_more={"gpu": True}, names=["phone"], holds=[printer]))
        card = hold(2, 2.0, "other", "render", gpu=True)
        self.assertIsNone(self.v3_case(elder_more=dict(tight, gpu=True), c_more={"mem_gb": 12.0}, avail=30.0,
                                       holds=[card]))

    def test_a_fair_turn_memory_wait_says_this_jobs_own_number(self):
        self.in_home()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"
        old = sl.iso(sl.now() - sl.datetime.timedelta(minutes=31))
        elder = {"owner": "a", "job": "big", "type": "build", "resources": [], "cpu": 4, "mem_gb": 12.0,
                 "gpu": False, "since": old, "seen": sl.iso(), "host": socket.gethostname()}
        why = sl.refusal_v4({"holds": [], "queue": [elder], "down": {}}, ("b", "test"),
                            {"cpu": 4, "mem_gb": 6.0, "gpu": False, "source": "given"}, [], dict(LV, avail_gb=20.0),
                            {}, MODE, self.m())
        self.assertIn("this job may use 6.0 GB and the job that has waited longer 12.0 GB", why)
        self.assertNotIn("this job may use 18.0 GB", why)

    # ---------------------------------------------------------------- 5. priority: claims and the Windows job object

    def test_at_the_desk_a_claim_waits_on_one_busy_reading_and_a_run_does_not(self):
        self.in_home()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"
        m = self.m(present=True, busy_cpu=sl.PRESENT_BUSY_CPU)
        c = {"cpu": 8, "mem_gb": 4.0, "gpu": False, "source": "given"}
        lv = dict(LV, cpu=97.0, avail_gb=40.0)
        b = {"holds": [], "queue": [], "down": {}}
        why = sl.refusal_v4(b, ("a", "x"), c, [], lv, {}, MODE, m, claim=True)
        self.assertEqual(why, "the computer is busy right now (processor at 97%%; a claimed job runs at its agent's "
                              "own priority; you are at the computer, so new jobs wait above %d%%)" % m["busy_cpu"])
        self.assertNotIn("you are at the computer", sl.neutral(why))
        self.assertIsNone(sl.refusal_v4(b, ("a", "x"), c, [], lv, {}, MODE, m))   # a run: one reading never holds it
        away = self.m(present=False)
        self.assertIsNone(sl.refusal_v4(b, ("a", "x"), c, [], lv, {}, MODE, away, claim=True))   # away: never
        here = self.v4(STUDIO_LOCK_FAKE_LIVE="cpu=97,avail=40,gpu=0,idle=0")
        code, out = self.claim("a", "build", "--type", "build", env=here)
        self.assertEqual(code, 75, out)
        self.assertIn("a claimed job runs at its agent's own priority", out)

    def fake_kernel(self, query_ok=True, set_ok=True, existing=0x2000):
        calls = []

        def query(job, cls, ref, size, ret):
            calls.append(("query", cls))
            if query_ok:
                ref._obj.LimitFlags = existing
            return int(query_ok)

        def set_info(job, cls, ref, size):
            calls.append(("set", cls, ref._obj.LimitFlags, ref._obj.PriorityClass))
            if set_ok == "raise":
                raise OSError("refused")
            return int(set_ok)

        def create(attrs, name):
            calls.append(("create", name))
            return 7

        def assign(job, proc):
            calls.append(("assign",))
            return 1

        k = mock.Mock()
        k.QueryInformationJobObject, k.SetInformationJobObject = query, set_info
        k.CreateJobObjectW, k.AssignProcessToJobObject = create, assign
        return k, calls

    def test_the_job_object_holds_every_process_below_normal_and_keeps_its_other_limits(self):
        k, calls = self.fake_kernel()
        self.assertTrue(sl._win_job_below_normal(k, 7))
        self.assertEqual(calls, [("query", 2), ("set", 2, 0x2000 | 0x20, 0x4000)])
        k, calls = self.fake_kernel(query_ok=False)
        self.assertTrue(sl._win_job_below_normal(k, 7))
        self.assertEqual(calls[-1], ("set", 2, 0x20, 0x4000))
        for bad in (False, "raise"):
            k, calls = self.fake_kernel(set_ok=bad)
            self.assertFalse(sl._win_job_below_normal(k, 7))   # refused: said, never raised

    def test_a_job_starts_below_normal_and_a_refusal_never_fails_it(self):
        self.in_home()
        for set_ok in (True, False, "raise"):
            k, calls = self.fake_kernel(set_ok=set_ok)
            resumed = []
            nt = mock.Mock()
            nt.NtResumeProcess = lambda h: resumed.append(calls[-1]) or 0
            p = mock.Mock(_handle=5)

            def windll(name, use_last_error=False):
                return k if name == "kernel32" else nt
            with mock.patch.object(ctypes, "WinDLL", windll, create=True):
                self.assertEqual(sl._win_job_start(p, "0123456789abcdef"), 7)
            self.assertEqual(resumed, [calls[-1]])      # resumed once, after the priority limit was asked for
            self.assertEqual(calls[-1][:2], ("set", 2))
            self.assertEqual(calls[-1][3], 0x4000)
            p.kill.assert_not_called()                  # never stopped for this
        rows = [r for r in self.rows("priority_skipped")]
        self.assertEqual(len(rows), 2)                  # the two refusals are written down


class ArbiterNote(Base):
    """The measured memory note goes only on a wait whose reason is memory."""

    def test_the_memory_note_only_on_a_memory_wait(self):
        self.in_home()
        os.environ.update(STUDIO_LOCK_V4_OWNERS="*", STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,total=64,gpu=0")
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"vip": "urgent"}})
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        then = sl.iso(sl.now() - sl.datetime.timedelta(minutes=1))
        vip = {"owner": "vip", "job": "release", "type": "build", "resources": [], "cpu": 0, "mem_gb": 20,
               "gpu": False, "since": then, "seen": sl.iso(), "expected_minutes": 20}
        big = hold(1, 10.0, "other", "export", cost_source="measured", mem_now_gb=0.0, cpu_seen=[0.0, sl.iso()])
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": [big], "queue": [vip],
                                                              "down": {}})
        c = {"cpu": 2, "mem_gb": 6, "gpu": False, "source": "given"}
        ok, why = sl.try_book(cfg, "b", "tests", 5, os.getpid(), "test", [], c, "claim")
        self.assertFalse(ok)
        self.assertIn("vip", why)
        self.assertIn("; measured: 23.6 GB of memory free above the 6.4 GB floor", why)   # 6 + 20 > 23.6: memory
        port = dict(vip, mem_gb=1.0, resources=["port:8080"])
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": [big], "queue": [port],
                                                              "down": {}})
        ok, why = sl.try_book(cfg, "b", "serve", 5, os.getpid(), "test", ["port:8080"], c, "claim")
        self.assertFalse(ok)
        self.assertIn("vip", why)
        self.assertNotIn("measured:", why)               # it waits for the port, not for memory


if __name__ == "__main__":
    unittest.main()
