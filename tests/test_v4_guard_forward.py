"""Studio Lock 4: the memory guard never leaves every job paused with no way forward (Dec 22, 2026). A paused job keeps
its memory, so two large first-time jobs could both be paused with memory still critical, and neither ever went on. One
goes on only while there is measured room: a job that never stops growing is held (fourth review, Dec 22, 2026).
Forward: real processes, paused and resumed for real; only the memory readings are simulated. Room: the guard's real look
on a model of a computer's memory and swap, hours in seconds.
Run: python -m unittest discover tests."""
import json
import os
import random
import sys
import time
import types
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m4 import Jobs, sl  # noqa: E402


SHORT = "cpu=10,avail=0.5,total=16"


class Forward(Jobs):
    def setUp(self):
        super().setUp()
        self.live(SHORT + ",room=8")                    # critical, and it stays so: paused jobs keep their memory; swap has room

    def state(self):
        return sl._read_json(os.path.join(self.home, "guard.json"), {})

    def look(self, holds, **st):
        """One look with every booked job growing 2 GB a minute, after 15 s of critical memory (what makes a pause)."""
        now, kept = time.time(), {k: v for k, v in self.state().items() if k not in ("t", "trees")}
        kept.update({"level": "critical", "bucket": 20, "last_pause": 0}, **st)
        sl.write_json(os.path.join(self.home, "guard.json"), dict(
            kept, t=now - 2, trees={h["id"]: [[now - 30, 1, -1.0]] for h in holds}))
        sl.guard_tick(force=True)
        return {x["hold"] for x in sl.paused_items()}

    def three(self):
        jobs = [self.job(owner=o) for o in ("a", "b", "c")]
        self.board(holds=[h for _, _, h in jobs])
        return jobs, [h for _, _, h in jobs]

    def test_the_last_job_still_running_is_never_paused_while_others_are(self):
        jobs, holds = self.three()
        self.assertEqual(len(self.look(holds)), 1)
        self.assertEqual(len(self.look(holds)), 2)
        for _ in range(3):                              # memory stays critical, the last one still grows
            paused = self.look(holds)
            self.assertEqual(len(paused), 2)
        p, f, h = next(j for j in jobs if j[2]["id"] not in paused)
        self.assertTrue(self.moving(f))

    def test_without_room_the_last_job_still_running_is_paused_too(self):
        jobs, holds = self.three()
        self.look(holds)
        self.assertEqual(len(self.look(holds)), 2)
        self.live(SHORT + ",room=1.9")
        self.assertEqual(len(self.look(holds)), 3)

    def test_one_spared_because_there_was_room_is_paused_when_it_is_gone_though_its_size_stands_still(self):
        jobs, holds = self.three()
        for _ in range(3):
            paused = self.look(holds)
        self.assertEqual(len(paused), 2)                # the third look spared the last one
        self.live(SHORT + ",room=1.9")                  # what it takes goes to swap now: its own size stops growing
        st = self.state()
        sl.write_json(os.path.join(self.home, "guard.json"), dict(st, t=time.time() - 2, bucket=0, trees={
            h["id"]: [[time.time() - 30, 1, 1e6]] for h in holds}))
        sl.guard_tick(force=True)
        self.assertEqual(len(sl.paused_items()), 3)

    def test_a_job_alone_can_still_be_paused(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.assertEqual(self.look([h]), {h["id"]})
        self.assertFalse(self.moving(f))

    def test_when_the_last_running_job_ends_a_paused_one_goes_on_though_memory_is_short(self):
        jobs, holds = self.three()
        self.look(holds)
        paused = self.look(holds)
        p, _, h = next(j for j in jobs if j[2]["id"] not in paused)
        p.kill()
        p.wait()
        left = [x for x in holds if x["id"] != h["id"]]
        self.board(holds=[dict(x, paused="memory") for x in left])
        self.assertEqual(len(self.look(left)), 2)       # not at once: memory may come back by itself
        self.assertEqual(len(self.look(left, alone_since=time.time() - sl.GUARD_ALONE_SECONDS + 20)), 2)
        still = self.look(left, alone_since=time.time() - sl.GUARD_ALONE_SECONDS - 1)
        self.assertEqual(len(still), 1)                 # one goes on, only one
        on = next(j for j in jobs if j[2]["id"] in {x["id"] for x in left} - still)
        self.assertTrue(self.moving(on[1]))
        self.assertGreater(self.state()["last_pause"], time.time() - 30)    # and gets time before another pause
        self.assertEqual(self.look(left), still)        # it is the last one running now: never paused again
        self.assertTrue(all(sl.pid_alive(j[0].pid) for j in jobs if j[0] is not p))    # nothing was ended

    def test_a_job_alone_paused_again_waits_longer_each_time_and_for_good_without_room(self):
        p, f, h = self.job()
        self.board(holds=[h])
        for wait in (120, 240, 480, 600, 600):
            self.assertEqual(self.look([h]), {h["id"]})
            self.assertEqual(self.look([h], alone_since=time.time() - wait + 20), {h["id"]}, wait)
            self.assertEqual(self.look([h], alone_since=time.time() - wait - 1), set(), wait)
        self.assertTrue(self.moving(f))
        self.live(SHORT + ",room=1.9")                  # the room it went on with is gone: paused at once, and it stays so
        self.assertEqual(self.look([h], bucket=0, last_pause=self.state()["last_pause"]), {h["id"]})
        self.assertFalse(self.moving(f))
        for hours in (1, 10, 100):
            self.assertEqual(self.look([h], alone_since=time.time() - hours * 3600), {h["id"]})

    def test_without_room_or_a_reading_of_it_the_page_and_status_say_so_and_it_goes_on_with_room(self):
        p, f, h = self.job()
        self.board(holds=[h])
        for live in (SHORT + ",room=1.9", SHORT):       # too little, and no reading at all
            self.live(live)
            self.look([h])
            self.assertEqual(self.look([h], alone_since=time.time() - 5000), {h["id"]})
            self.assertEqual([x["held"] for x in sl.guard_status()["paused"]], [sl.GUARD_NO_ROOM])
            self.assertEqual([x["held"] for x in sl.dashboard_rules()["paused"]], [sl.GUARD_NO_ROOM])   # Resume, Stop
            said = self.said()
            self.assertIn("There isn't enough memory for it to go on", said)
            self.assertIn("guard resume %s` or stop (the person decides)" % h["id"], said)
            self.assertNotIn("It resumes by itself", said)
        self.assertIn("x.held", sl.DASHBOARD_HTML)
        self.assertIn("j.paused_held", sl.DASHBOARD_HTML)
        self.live(SHORT + ",room=8")
        self.assertEqual(self.look([h], alone_since=time.time() - 5000), set())
        self.assertNotIn("There isn't enough memory", self.said())
        self.assertTrue(self.moving(f))

    def said(self):
        import subprocess
        return subprocess.run([sys.executable, sl.__file__, "status"], capture_output=True, text=True, encoding="utf-8",
                              env=dict(os.environ, PYTHONIOENCODING="utf-8")).stdout

    def test_the_room_is_measured_at_the_moment_it_is_let_go(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.look([h])
        real, seen = sl.guard_memory, []

        def memory():                                   # room at the start of the look, none a moment later
            seen.append(1)
            return dict(real(), room_gb=8.0 if len(seen) == 1 else 0.5)
        with mock.patch.object(sl, "guard_memory", memory):
            self.assertEqual(self.look([h], alone_since=time.time() - 5000), {h["id"]})
        self.assertGreater(len(seen), 1)

    def test_what_counts_as_room(self):
        G = {"total_gb": 16.0, "avail_gb": 1.0, "commit_free_gb": 5.0}
        for win, system, ms, swap, want in (
                (False, "linux", G, 7.0, 8.0), (False, "linux", G, None, None), (False, "linux", G, -1, None),
                (False, "linux", G, float("nan"), None), (False, "linux", dict(G, avail_gb=None), 7.0, None),
                (False, "linux", G, "7", None), (True, "win32", G, None, 5.0),
                (True, "win32", dict(G, commit_free_gb=None), 7.0, None), (False, "darwin", G, 7.0, 1.0)):
            with mock.patch.object(sl, "IS_WIN", win), mock.patch.object(sl.sys, "platform", system):
                self.assertEqual(sl.free_to_take(ms, swap), want, (system, ms, swap))
        for room, total, want in ((2.0, 16, True), (1.9, 16, False), (6.3, 64, False), (6.4, 64, True), (None, 16, False),
                                  (8.0, None, False), (8.0, 0, False), (float("nan"), 16, False)):
            self.assertIs(sl.guard_room({"room_gb": room, "total_gb": total}), want, (room, total))
        with mock.patch.dict(os.environ):               # and the real computer's own reading
            os.environ.pop("STUDIO_LOCK_FAKE_LIVE", None)
            got = sl.guard_memory()["room_gb"]
        self.assertTrue(got is None or 0 <= got < 2 ** 20, got)

    def test_short_dips_back_to_normal_never_start_the_wait_over(self):
        p, f, h = self.job()
        self.board(holds=[h])
        self.look([h])
        self.look([h])
        since = self.state()["alone_since"]
        self.live("cpu=10,avail=12,total=16")
        self.look([h], level="critical", bucket=0)
        self.assertEqual(self.state()["alone_since"], since)

    def test_ask_first_still_waits_for_the_person(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"guard": "ask"}})
        p, f, h = self.job()
        self.board(holds=[h])
        self.look([h])
        self.assertEqual(self.look([h], alone_since=time.time() - 5000), {h["id"]})
        self.assertFalse(self.moving(f))

    def test_a_job_starting_processes_without_end_is_paused_even_as_the_last_one_and_never_goes_on_while_memory_is_short(self):
        jobs = [self.job(owner=o) for o in ("a", "b")]
        holds = [h for _, _, h in jobs]
        self.board(holds=holds)
        paused = self.look(holds)
        last = next(h for h in holds if h["id"] not in paused)
        with mock.patch.object(sl, "RUNAWAY_PROCS", 0):
            self.assertEqual(len(self.look(holds)), 2)
        still = self.look(holds, alone_since=time.time() - 5000)
        self.assertEqual(still, {last["id"]})           # the ordinary job goes on first
        self.board(holds=[x for x in self.read_board()["holds"] if x["id"] == last["id"]])
        self.assertEqual(self.look([last], alone_since=time.time() - 5000), {last["id"]})   # this one not, with all the
        self.live(SHORT + ",room=12")                                                       # room there is
        self.assertEqual(self.look([last], alone_since=time.time() - 50000), {last["id"]})
        self.live("cpu=10,avail=1.4,total=16,room=12")  # and not while it is only tight
        self.assertEqual(self.look([last], bucket=0, alone_since=time.time() - 50000), {last["id"]})
        self.assertEqual([x["held"] for x in sl.guard_status()["paused"]], [sl.GUARD_NO_END])
        self.assertIn("it waits until memory is back to normal", self.said())
        self.assertFalse(self.moving(next(f for _, f, h in jobs if h is last)))

    def test_a_job_that_started_many_processes_resumes_like_any_other_when_memory_is_back_to_normal(self):
        p, f, h = self.job()
        self.board(holds=[h])
        told = []
        with mock.patch.object(sl, "RUNAWAY_PROCS", 0), mock.patch.object(sl, "notify", told.append):
            self.assertEqual(self.look([h]), {h["id"]})
        self.assertIn("It resumes by itself once memory is back to normal.", told[-1])
        self.assertTrue(sl.paused_items()[0]["runaway"])
        self.live("cpu=10,avail=12,total=16,room=20")
        calm = dict(level="normal", bucket=0, resumed=0)
        self.assertEqual(self.look([h], normal_since=time.time() - sl.GUARD_RESUME_SECONDS + 15, **calm), {h["id"]})
        self.assertIsNone(sl.guard_status()["paused"][0]["held"])        # the same wait as any other, nothing to click
        self.assertEqual(self.look([h], normal_since=time.time() - sl.GUARD_RESUME_SECONDS - 1, **calm), set())
        self.assertTrue(self.moving(f))


class PersonSays(Forward):
    """The person's Resume, Always allow or Stop holds from the moment it is given, whatever a guard read before it (fifth
    review, Dec 22, 2026: the service wrote its own older copy back, and the job ran on, shown as paused and unguarded)."""
    def setUp(self):
        super().setUp()
        sl._GUARD_OWN.clear()
        self.addCleanup(sl._GUARD_OWN.clear)
        self.live(SHORT)                                # no room: the list is written again when the page's sentence changes

    def paused_by_the_service(self, seconds, **job):
        p, f, h = self.job(**job)
        self.board(holds=[h])
        now = time.time()
        sl._GUARD_OWN["st"] = {"t": now - 2, "level": "critical", "bucket": 20, "last_pause": 0,
                               "trees": {h["id"]: [[now - 30, 1, -1.0]]}}
        self.tick()
        self.assertEqual([x["hold"] for x in sl.paused_items()], [h["id"]])
        for _ in range(seconds // 2):
            self.tick()
        return p, f, h

    def tick(self):
        self.assertIsNotNone(sl.guard_tick(force=True, service=True))

    def person(self, action, h):
        a = mock.Mock(action=action, id=h["id"], confirmed="the person")
        self.assertEqual(sl._run_quiet(sl.guard_command, a)[0], 0)

    def let_go(self, action, p, f, h):
        self.assertEqual((sl.paused_items(), sl._GUARD_OWN["paused"]), ([], []))
        self.assertEqual(sl._read_json(sl.person_path("paused.json"))["items"], [])
        b = {x["id"]: x for x in self.read_board()["holds"]}
        self.assertNotIn("paused", b.get(h["id"], {}))
        if action == "stop":
            self.assertIsNotNone(p.wait(20))
        else:
            self.assertTrue(self.moving(f))

    def test_between_two_looks_of_the_service(self):
        for action in ("resume", "allow", "stop"):
            for seconds in (0, 2, 4):
                with self.subTest(action=action, seconds=seconds):
                    sl._GUARD_OWN.clear()
                    p, f, h = self.paused_by_the_service(seconds)
                    self.person(action, h)
                    sl._GUARD_OWN["st"]["bucket"] = 0   # (it isn't paused anew at once)
                    self.tick()
                    self.let_go(action, p, f, h)
                    self.tick()
                    self.let_go(action, p, f, h)

    def test_between_the_read_and_the_write_of_one_look(self):
        for action in ("resume", "allow", "stop"):
            for seconds in (0, 2, 4):
                with self.subTest(action=action, seconds=seconds):
                    sl._GUARD_OWN.clear()
                    p, f, h = self.paused_by_the_service(seconds)
                    sl._GUARD_OWN["st"]["bucket"] = 0
                    self.live(SHORT + ",room=8" if seconds else SHORT)   # its sentence changes: the list is written
                    real, asked = sl.item_ended, []

                    def ended(x, t):                    # the service has read the list; the person answers now
                        got = real(x, t)
                        if not asked:
                            asked.append(1)
                            self.person(action, h)
                        return got

                    class Busy(sl.BoardLock):           # the shared lock is held: the service looks without it
                        def __init__(self, *a, **k):
                            if k.get("wait") == 1:
                                raise sl.BoardError("busy")
                            super().__init__(*a, **k)
                    with mock.patch.object(sl, "item_ended", ended), mock.patch.object(sl, "BoardLock", Busy):
                        self.tick()
                    self.assertTrue(asked)
                    self.let_go(action, p, f, h)
                    self.live(SHORT)
                    self.tick()
                    self.let_go(action, p, f, h)

    def test_it_is_guarded_again_after_a_resume(self):
        p, f, h = self.paused_by_the_service(2)
        self.person("resume", h)
        now = time.time()
        sl._GUARD_OWN["st"].update(bucket=20, last_pause=0, trees={h["id"]: [[now - 30, 1, -1.0]]})
        self.tick()                                     # it still grows: a new pause, not the old one back
        self.assertEqual([x["n"] for x in sl.paused_items()], [2])
        self.assertFalse(self.moving(f))

    def test_what_another_guard_resumed_isnt_brought_back_either(self):
        p, f, h = self.paused_by_the_service(0)
        old = list(sl._GUARD_OWN["paused"])
        self.live("cpu=10,avail=12,total=16,room=20")
        sl.write_json(os.path.join(self.home, "guard.json"), {"t": time.time() - 2, "level": "normal", "resumed": 0,
                                                              "normal_since": time.time() - 9000})
        sl.guard_tick(force=True)                       # a runner's own look
        self.assertEqual(sl.paused_items(), [])
        self.live(SHORT)
        sl._GUARD_OWN.update(paused=old)
        sl._GUARD_OWN["st"]["bucket"] = 0
        self.tick()
        self.let_go("resume", p, f, h)


for _name in [n for n in dir(Forward) if n.startswith("test_")]:   # (its helpers only)
    setattr(PersonSays, _name, None)


class Computer:
    """Memory and swap in GB, and jobs that grow while they run. A paused job keeps its memory; the system moves it to
    swap when others need room, and when nothing is paused the running one's own."""

    def __init__(self, ram, swap, other, jobs, room=True):
        self.t, self.ram, self.swap, self.other, self.jobs, self.room = 1.7e9, ram, swap, other, jobs, room
        self.least, self.out_of_memory = 1e9, None

    def second(self):
        for j in self.jobs:
            if self.t - 1.7e9 < j["start"] or j["done"] or j["paused"]:
                continue
            j["on"] = True
            j["ran"] += 1 / (1 + 4 * j["out"])          # its own pages come back slowly
            j["out"] = max(0.0, j["out"] - 0.15)
            j["mem"] = min(j["peak"], 0.2 + j["ran"] * j["rate"])
            if j["ran"] >= j["runs"]:
                j.update(done=True, on=False, mem=0.0, out=0.0)
        need = self.other + sum(j["mem"] - j["out"] for j in self.jobs) - (self.ram - 0.3)
        for j in sorted(self.jobs, key=lambda j: not j["paused"]):
            x = min(need, j["mem"] - j["out"], self.swap - sum(k["out"] for k in self.jobs))
            if x > 0:
                j["out"] += x
                need -= x
        if need > 0.3 and self.out_of_memory is None:
            self.out_of_memory = self.t - 1.7e9
        self.t += 1
        self.least = min(self.least, self.left())

    def free(self):
        return max(0.05, self.ram - self.other - sum(j["mem"] - j["out"] for j in self.jobs))

    def left(self):
        return self.free() + self.swap - sum(j["out"] for j in self.jobs)


class Room(unittest.TestCase):
    """The guard's real look, every 2 seconds, on that computer."""

    @staticmethod
    def job(name, peak, seconds=60, runs=300, start=0):
        return {"id": name, "pid": 500 + sum(map(ord, name)), "peak": peak, "rate": peak / seconds, "runs": runs,
                "start": start, "mem": 0.0, "out": 0.0, "ran": 0.0, "paused": False, "on": False, "done": False}

    def leak(self, gb_a_minute=2.0):
        return self.job("leak", 1e6, seconds=1e6 * 60 / gb_a_minute, runs=1e9)

    def run_on(self, jobs, seconds, **computer):
        c, files, host = Computer(jobs=jobs, **computer), {}, sl.socket.gethostname()
        by = {j["pid"]: j for j in jobs}
        names = {j["id"]: j for j in jobs}
        clock = types.SimpleNamespace(**{k: getattr(time, k) for k in dir(time) if not k.startswith("__")})
        clock.time, clock.monotonic, clock.sleep = lambda: c.t, lambda: c.t, lambda s: None

        def pause(pid, stop):
            by[pid]["paused"] = stop
            return True
        hold = lambda j: {"id": j["id"], "owner": j["id"] + "@x", "job": j["id"], "host": host, "via": "run",   # noqa: E731
                          "job_pid": j["pid"], "job_token": "t" * 32, "mem_gb": 1}
        with mock.patch.multiple(
                sl, time=clock, write_json=lambda p, d, *a, **k: files.__setitem__(p, json.dumps(d)),
                _read_json=lambda p, default=None: json.loads(files[p]) if p in files else default,
                load_priorities=lambda: {"data": {}, "ignored": None}, person_path=lambda n: n,
                setting=lambda n, pr=None: "auto" if n == "guard" else True, observing=lambda *a, **k: False,
                intake_routing_on=lambda *a: True, level_of=lambda h, pr: ("normal", ""), guard_allowed=lambda: set(),
                guard_memory=lambda: {"total_gb": c.ram, "avail_gb": c.free(), "pressure": None, "low": False,
                                      "swap_gb": sum(j["out"] for j in jobs), "room_gb": c.left() if c.room else None},
                load_board=lambda: {"holds": [hold(j) for j in jobs if j["on"]], "queue": [], "down": {}},
                hold_stale=lambda h: False, v4_owner=lambda o: True, notify=lambda t: None, audit=lambda *a, **k: None,
                log_event=lambda *a, **k: None, avail_mb=lambda: (c.free() * 1024, None), _relief_sample=lambda *a: None,
                RELIEF_MINUTES=1e9, proc_table=lambda: {j["pid"]: (1, 0, j["mem"] - j["out"], "x") for j in jobs
                                                       if j["on"] or j is jobs[0]},
                job_pids=lambda h, t: {h["job_pid"]: (1, "s")} if h["job_pid"] in t else {}, _win_rss=lambda p: (
                    by[p]["mem"] - by[p]["out"]), _suspend=pause, item_ended=lambda x, t: not names[x["hold"]]["on"],
                marked=lambda pids, tok, unread=None: set(pids), pid_start=lambda p: 1):
            while c.t - 1.7e9 < seconds and c.out_of_memory is None and not all(j["done"] for j in jobs):
                c.second()
                if int(c.t) % 2 == 0:
                    sl._guard_tick(True, False, None)
        return c

    def test_a_job_that_never_stops_growing_is_held_before_memory_is_gone(self):
        for swap, rate in ((0, 2.0), (8, 2.0), (4, 0.5), (8, 8.0)):
            with self.subTest(swap=swap, rate=rate):
                leak = self.leak(rate)
                c = self.run_on([leak], 9000, ram=16, swap=swap, other=5)
                self.assertIsNone(c.out_of_memory)
                self.assertGreater(c.least, 1.5 if swap else 0.1)   # (without swap: where the guard has always paused)
                self.assertTrue(leak["paused"])

    def test_beside_a_job_that_ends_the_other_one_finishes_and_it_is_held(self):
        for swap in (0, 8):
            with self.subTest(swap=swap):
                leak, five = self.leak(), self.job("five", 4.8, seconds=70, runs=600, start=60)
                c = self.run_on([leak, five], 9000, ram=16, swap=swap, other=5.2)
                self.assertIsNone(c.out_of_memory)
                self.assertTrue(five["done"])
                self.assertTrue(leak["paused"])
                self.assertGreater(c.least, 1.5 if swap else 0.1)

    def test_jobs_that_end_all_finish(self):
        two = [self.job("a", 12.8), self.job("b", 12.8, start=10)]
        self.assertIsNone(self.run_on(two, 3600, ram=32, swap=8, other=9).out_of_memory)
        self.assertTrue(all(j["done"] for j in two))
        six = [self.job("j%d" % i, 6.8, start=i * 8) for i in range(6)]
        self.assertIsNone(self.run_on(six, 7200, ram=16, swap=32, other=4).out_of_memory)
        self.assertTrue(all(j["done"] for j in six), [j["id"] for j in six if not j["done"]])

    def test_ten_random_mixes_finish(self):
        for seed in range(10):
            rnd = random.Random(seed)
            jobs = [self.job("m%d" % i, rnd.uniform(2, 8), seconds=rnd.uniform(30, 200), runs=rnd.uniform(200, 600),
                             start=rnd.randrange(300)) for i in range(6)]
            c = self.run_on(jobs, 20000, ram=16, swap=40, other=4)
            self.assertIsNone(c.out_of_memory, seed)
            self.assertTrue(all(j["done"] for j in jobs), (seed, [j["id"] for j in jobs if not j["done"]]))

    def test_without_a_reading_of_the_room_nothing_goes_on(self):
        two = [self.job("a", 12.8), self.job("b", 12.8, start=10)]
        c = self.run_on(two, 3600, ram=32, swap=8, other=9, room=False)
        self.assertIsNone(c.out_of_memory)
        self.assertEqual([j["paused"] for j in two], [True, True])
        leak = self.leak()
        self.assertIsNone(self.run_on([leak], 9000, ram=16, swap=8, other=5, room=False).out_of_memory)
        self.assertTrue(leak["paused"])


if __name__ == "__main__":
    unittest.main()
