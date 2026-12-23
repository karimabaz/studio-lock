"""Sharing the graphics card (Dec 23, 2026): a graphics job of a size nobody knows books a first need until its own use
is measured, a booking follows what its job really uses, one job can ask for the card alone, and what waits is held
back only by what really keeps it. Run: python -m unittest discover tests. Every number here is made up."""
import datetime
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_gpu_hotfix import GraphicsBase, ago, sl  # noqa: E402


class Share(GraphicsBase):
    def heavy_board(self, *holds, queue=()):
        self.put(list(holds), list(queue))

    def big(self, minutes=45, seen=1, **more):
        """A big graphics job whose process waits."""
        return self.waiting("big", minutes, seen, **dict(dict(gpu=True, gpu_gb=18.0, wait_pid=os.getpid(),
                                                              wait_pid_start=sl.pid_start(os.getpid())), **more))

    def sampler(self, hold, **more):
        s = sl.Sampler(["x"])
        s.gpu_job, s.hold, s.gpu_card = True, hold, "nv0"
        for k, v in more.items():
            setattr(s, k, v)
        return s

    def read(self, s, gb, minutes_later=0.0):
        """One graphics reading of the job's own process, `minutes_later` after the last growth."""
        s.n = 1
        if minutes_later:
            s.gpu_grew = time.time() - 60 * minutes_later
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU_PROCS": "77:nv0:%s" % gb}):
            s.gpu_sample({77}, 6)
        return self.board()["holds"][0]

    # ---- a first need, and never two unknown jobs loading together
    def test_the_first_need_is_a_share_of_the_card_by_type(self):
        for kind, gb in (("ai", 18.0), ("render", 12.0), ("test", 6.0)):
            self.put()
            ok, h = self.book("new", kind=kind)
            self.assertTrue(ok, h)
            self.assertEqual((h["gpu_gb"], h["gpu_guess"], h["gpu_by"]), (gb, kind, "asked"))

    def test_unknown_jobs_arriving_together_never_load_together(self):
        self.put()
        self.assertTrue(self.book("one")[0])
        ok, why = self.book("two")
        self.assertFalse(ok)
        self.assertIn("isn't known yet", why)
        ok, h = self.book("said", intake={"gpu_mem_gb": 2.0})       # one that says its size shares right away
        self.assertTrue(ok, h)
        self.assertIsNone(h.get("gpu_guess"))

    def test_a_guess_that_loads_most_of_the_card_keeps_the_next_one_out(self):
        self.put([self.running("model", gpu_card="nv0", gpu_gb=21.0, gpu_guess="ai", gpu_seen=18.0,
                               gpu_seen_at=ago(4))])
        self.cards("nv0:24:19:Card")
        ok, why = self.book("another", kind="ai")
        self.assertFalse(ok)
        self.assertIn("a first guess", why)

    def test_a_slow_loader_keeps_other_unknown_jobs_out_for_ten_minutes(self):
        for kind in ("ai", "test"):
            h = self.running("model", gpu_card="nv0", gpu_gb=0.5, gpu_guess=kind, gpu_seen=0.0, gpu_seen_at=ago(5))
            for other in ("ai", "test"):
                self.put([h])                                       # 5 minutes and nothing on the card yet
                self.assertFalse(self.book("another", kind=other)[0], (kind, other))
                self.put([dict(h, started=ago(11))])
                self.assertTrue(self.book("another", kind=other)[0], (kind, other))
            self.put([h])
            self.assertTrue(self.book("known", intake={"gpu_mem_gb": 2.0})[0])
        self.heavy("sketch", 3, 0.3)                                # this owner's other tests are all small
        self.put([h])
        self.assertTrue(self.book("shots")[0])

    def test_bookings_not_yet_on_the_card_count(self):
        self.cards("nv0:24:12:Card")                                # 12 GB used by other programs
        self.put([self.running("a", gpu_card="nv0", gpu_gb=6.0, gpu_seen=0.0, gpu_seen_at=ago(1))])
        ok, why = self.book("b", intake={"gpu_mem_gb": 5.0})        # 12 + 6 + 5 of 24, 2.4 kept
        self.assertFalse(ok)
        self.assertIn("not enough graphics memory", why)
        self.put([self.running("a", gpu_card="nv0", gpu_gb=6.0, gpu_used0=12.0, started=ago(0))])
        self.assertFalse(self.book("b", intake={"gpu_mem_gb": 5.0})[0])

    def test_a_guess_without_a_reading_counts_for_what_the_card_shows(self):
        h = self.running("claimed", via="claim", gpu_card="nv0", gpu_gb=18.0, gpu_guess="ai", gpu_used0=1.0)
        self.cards("nv0:24:3:Card")
        self.put([h])
        self.assertFalse(self.book("known", intake={"gpu_mem_gb": 8.0})[0])     # 5 minutes: still its first need
        self.put([dict(h, started=ago(11))])
        self.assertTrue(self.book("known", intake={"gpu_mem_gb": 8.0})[0])
        self.cards("nv0:24:15:Card")
        self.put([dict(h, started=ago(11))])
        self.assertFalse(self.book("known", intake={"gpu_mem_gb": 8.0})[0])

    # ---- B: the booking follows what the job really uses
    def test_a_guess_becomes_what_was_measured(self):
        self.put([self.running("model", gpu_card="nv0", gpu_gb=18.0, gpu_guess="ai")])
        s = self.sampler("model")
        self.assertEqual(self.read(s, 0)["gpu_gb"], 18.0)
        self.assertEqual(self.read(s, 0, 1)["gpu_gb"], 18.0)        # one minute: too early
        self.assertFalse(self.book("known", intake={"gpu_mem_gb": 8.0})[0])
        self.assertEqual(self.read(s, 0, 9)["gpu_gb"], 18.0)        # still at nothing: it may be slow to load
        self.assertEqual(self.read(s, 0, 10.1)["gpu_gb"], 0.5)
        self.assertTrue(self.book("known", intake={"gpu_mem_gb": 8.0})[0])
        self.put([self.running("model", gpu_card="nv0", gpu_gb=18.0, gpu_guess="ai")])
        s = self.sampler("model")
        self.read(s, 3.0)
        self.assertEqual(self.read(s, 3.0, 2.1)["gpu_gb"], 4.0)     # it loaded and stood still for 2 minutes

    def test_use_that_grows_later_raises_the_booking(self):
        self.put([self.running("model", gpu_card="nv0", gpu_gb=0.5)])
        s = self.sampler("model")
        self.read(s, 0)
        h = self.read(s, 12.0)
        self.assertEqual((h["gpu_gb"], h["gpu_seen"]), (14.5, 12.0))
        self.cards("nv0:24:13:Card")
        self.assertFalse(self.book("known", intake={"gpu_mem_gb": 8.0})[0])

    def test_no_reading_is_not_zero_use(self):
        self.cards("nv0:24:1:Card")
        self.put([self.running("client", gpu_card="nv0", gpu_gb=18.0, gpu_guess="ai", gpu_used0=1.0)])
        s = self.sampler("client", gpu_used0=1.0)
        self.read(s, 0)
        self.cards("nv0:24:15:Card")                                # the card fills; its own processes show nothing
        h = self.read(s, 0, 10.1)
        self.assertEqual((h["gpu_gb"], h.get("gpu_seen")), (18.0, None))
        self.assertTrue(s.gpu_doubt)
        self.heavy("server job", 3, 0.0)
        c = sl.job_cost(self.cfg, "a", "test", "server job", [], gpu=True, command=["ollama", "run", "m"])
        self.assertNotIn("gpu_gb", c)                               # a shared server did the work

    def test_the_alone_booking_never_shrinks(self):
        self.put()
        ok, h = self.book("bench", intake={"gpu_alone": True})
        self.assertTrue(ok, h)
        self.assertEqual((h["gpu_alone"], h["gpu_whole"], h["gpu_gb"]), (True, True, 24.0))    # (older builds too)
        h = self.read(self.sampler(h["id"], gpu_grew=0.0, gpu_told=0.0), 0, 5)
        self.assertEqual(h["gpu_gb"], 24.0)
        ok, why = self.book("small", intake={"gpu_mem_gb": 0.5})
        self.assertFalse(ok)
        self.assertIn("taken by", why)

    def test_alone_waits_for_the_others_and_is_only_ever_asked_for(self):
        self.put([self.running(gpu_card="nv0", gpu_gb=0.5)])
        self.assertIn("taken by", self.book("bench", intake={"gpu_alone": True})[1])
        for text in ("unified", "none"):
            self.cards(text)
            self.put([self.running(gpu_shared=True)])
            self.assertIn("taken by", self.book("bench", intake={"gpu_alone": True})[1])
            self.put()
            self.assertTrue(self.book("bench", intake={"gpu_alone": True})[0])
            self.assertIn("taken by", self.book("small")[1])
        a = sl.intake_from(mock.Mock(spec=["gpu_mem"], gpu_mem=sl._gpu_mem("ALL")))[0]
        self.assertEqual(a, {"gpu_alone": True})
        self.assertEqual(sl._gpu_mem("2.5"), 2.5)

    # ---- who decided, and from what
    def test_one_reading_never_makes_a_graphics_job(self):
        self.heavy("bake", 2, 0.0)
        self.heavy("bake", 1, 5.0)
        c = sl.job_cost(self.cfg, "a", "test", "bake", [])
        self.assertFalse(c["gpu"])
        self.assertEqual(sl.job_cost(self.cfg, "a", "test", "bake", [], gpu=True)["gpu_gb"], 5.0)    # asked: booked
        self.heavy("bake", 1, 5.0)
        c = sl.job_cost(self.cfg, "a", "test", "bake", [])
        self.assertEqual((c["gpu"], c["gpu_by"]), (True, "learned"))

    def test_a_hidden_script_name_is_no_evidence(self):
        for i in range(3):
            sl.log_event("released", owner="a", type="build", job="job %s" % "xyz"[i], job_key="job %s" % "xyz"[i],
                         cmd_key="app: node ***.js", held_minutes=4, peak_mem_gb=1, avg_cores=1, gpu_mem_gb=9.0)
        self.assertIsNone(sl.learned_gpu("b", "test", "other", "app: node ***.js")[0])

    def test_the_booking_says_who_decided(self):
        for _ in range(3):
            sl.log_event("released", owner="a", type="test", job="t", job_key="t", held_minutes=4, peak_mem_gb=2,
                         avg_cores=1)
        c = sl.job_cost(self.cfg, "a", "test", "t", [], gpu=True)
        self.assertIn("what the agent asked for (graphics); the learned peak of 3 runs of this job (cores, memory)",
                      c["basis"])
        self.assertEqual(sl.job_cost(self.cfg, "a", "ai", "m", [])["gpu_by"], "type")
        self.assertNotIn("asked", sl.job_cost(self.cfg, "a", "ai", "m", [])["basis"])
        self.assertIsNone(sl.job_cost(self.cfg, "a", "test", "t", []).get("gpu_by"))

    def test_version_3s_rules_never_learn_from_the_whole_card_either(self):
        for _ in range(3):
            sl.log_event("released", owner="a", type="test", job="t", job_key="t", held_minutes=4, peak_mem_gb=2,
                         avg_cores=1, gpu_max=90, gpu_mem_gb=0.0)
        self.assertEqual(sl.learned_cost("a", "test", "t")[2], False)

    # ---- held back only by what really keeps the big job
    def ask(self, job="small", **more):
        with mock.patch.object(sl, "is_light", lambda c: False):
            return self.book(job, **dict(dict(intake={"gpu_mem_gb": 1.0}), **more))

    def test_small_jobs_let_the_card_empty_for_a_big_one(self):
        shots = self.running("shots", gpu_card="nv0", gpu_gb=5.0, gpu_seen=4.0, gpu_seen_at=ago(4))
        self.cards("nv0:24:5:Card")
        self.put([shots], [self.big()])
        ok, why = self.ask()
        self.assertFalse(ok)
        self.assertIn("waiting behind", why)

    def test_another_programs_use_of_the_card_holds_nobody(self):
        shots = self.running("shots", gpu_card="nv0", gpu_gb=5.0, gpu_seen=0.3, gpu_seen_at=ago(4))
        self.cards("nv0:24:14:Card")                                # nearly all of it another program's
        self.put([shots], [self.big()])
        ok, h = self.ask()
        self.assertTrue(ok, h)

    def test_a_big_job_waiting_for_a_phone_leaves_the_card(self):
        phone = self.running("tap", gpu=False, resources=["phone"])
        self.put([phone], [self.big(resources=["phone"])])
        ok, h = self.ask()
        self.assertTrue(ok, h)
        self.put([phone], [self.big()])                             # the card is all it waits for: it goes first
        self.assertTrue(self.ask()[0])                              # 18 and 1 fit together
        self.put([phone], [self.big(gpu_gb=21.0)])
        self.assertFalse(self.ask()[0])

    def test_an_agent_that_asks_every_20_minutes_gets_a_contested_device(self):
        self.put()
        t0, at, ends = sl.now(), [0], None
        with mock.patch.object(sl, "now", lambda: t0 + datetime.timedelta(minutes=at[0])), \
                mock.patch.object(sl, "awake_minutes_since", lambda t, clock=None: sl.minutes_since(t)):
            for at[0] in range(0, 200):
                if ends == at[0]:
                    sl.write_json(os.path.join(self.home, "board.json"), dict(sl.load_board(), holds=[]))
                if at[0] % 20 == 3 and self.book("slow asker", owner="w", gpu=False, names=["phone"], cpu=8)[0]:
                    break
                if self.book("tap test %d" % (at[0] // 6), gpu=False, names=["phone"], cpu=8)[0]:
                    ends = at[0] + 6
            else:
                self.fail("it never got the phone")
        self.assertLessEqual(at[0], 85)
        self.assertTrue(sl.waiter_gone(self.waiting("j", 90, 31, ask_gap=20)))
        self.assertFalse(sl.waiter_gone(self.waiting("j", 90, 29, ask_gap=20)))
        self.assertTrue(sl.waiter_gone(self.waiting("j", 90, 31, ask_gap=50)))      # one long gap never idles a device

    def test_a_job_too_big_for_the_free_card_waits_for_the_card_it_fits(self):
        self.cards("nv0:24:12:A,nv1:8:0:B")
        self.put([self.running(gpu_card="nv0", gpu_gb=12.0, gpu_seen=11.0, gpu_seen_at=ago(4))])
        ok, why = self.book("model", intake={"gpu_mem_gb": 12.0})
        self.assertFalse(ok)
        self.assertNotIn("learned", why)                            # nothing was learned: it says where the size is from
        self.assertTrue(self.book("small", intake={"gpu_mem_gb": 4.0})[0])

    # ---- a built-in chip: the part set aside for it is no wall
    def test_a_built_in_chip_never_says_its_set_aside_part_is_full(self):
        self.cards("win0:8:8:Radeon 8060S:apu")
        self.put([self.running(gpu_card="win0", gpu_gb=7.0, gpu_guess="ai")])
        for i in range(3):                                          # sizes nobody knows: no trial, no share of 8 GB
            ok, h = self.book("new %s" % "abc"[i])
            self.assertTrue(ok, h)
            self.assertEqual((h["gpu_gb"], h["mem_gb"]), (1.0, 2.0))    # what doesn't fit books the computer's memory
        ok, h = self.book("model", kind="ai", intake={"gpu_mem_gb": 20.0})
        self.assertTrue(ok, h)
        ok, why = self.book("more", kind="ai", intake={"gpu_mem_gb": 30.0})
        self.assertFalse(ok)
        self.assertIn("waiting for memory", why)
        self.assertNotIn("graphics memory", why)
        text = sl.status_text(self.cfg)[0]
        self.assertIn("graphics chip win0 (Radeon 8060S, shares the computer's memory)", text)
        self.assertNotIn("8 GB)", text)
        self.assertIn("taken by", self.book("bench", intake={"gpu_alone": True})[1])

    def test_a_built_in_chip_on_linux_books_its_graphics_on_top_of_the_jobs_memory(self):
        for _ in range(3):
            sl.log_event("released", owner="a", type="ai", job="chat", job_key="chat", held_minutes=4, peak_mem_gb=5.0,
                         avg_cores=1, gpu_mem_gb=12.0)              # 6 GB of memory and 14.5 GB of graphics are booked
        for text, mem in (("win0:8:0:Radeon 8060S:apu", 6.0), ("card0:8:0:AMD graphics:apu-linux", 12.5)):
            self.cards(text)
            self.put()
            c = sl.job_cost(self.cfg, "a", "ai", "chat", [], gpu=True)
            ok, h = sl.try_book(self.cfg, "a", "chat", 5, os.getpid(), "ai", [], c, "run")
            self.assertTrue(ok, h)
            self.assertEqual((h["gpu_gb"], h["mem_gb"], h["gpu_over_gb"]), (14.5, mem, mem - 6.0))
        now = dict(h, started=ago(9), mem_now_gb=4.0, cost_source="measured")
        self.assertEqual(sl.memory_coming({"holds": [now]})[0][2], 2.0)     # its own memory
        self.assertEqual(sl.gpu_to_come({"holds": [now]}), 6.5)             # its graphics: 8 of 14.5 GB fit the chip
        self.assertEqual(sl.gpu_to_come({"holds": [dict(now, gpu_seen=14.5)]}), 0.0)    # all of it is there
        self.assertEqual(sl.gpu_to_come({"holds": [dict(now, started=ago(11))]}), 0.0)
        self.assertEqual(sl.gpu_to_come({"holds": [dict(now, gpu_in_mem=True)]}), 0.0)  # Windows: in its own memory

    def test_the_driver_says_whether_a_linux_amd_card_is_built_in(self):
        if os.name == "nt":
            self.skipTest("Linux's own interface")
        import fcntl
        dev = os.path.join(self.home, "device")
        os.makedirs(os.path.join(dev, "drm", "renderD128"))
        os.makedirs(os.path.join(dev, "power"))
        null, real = os.path.join(self.home, "node"), os.open
        open(null, "w").close()
        state, asked = {"flag": 1, "deny": False}, []

        def ioctl(fd, code, arg):
            asked.append((code,) + __import__("struct").unpack("=QII16x", arg)[1:])
            if state["deny"]:
                raise PermissionError(13, "no")
            import ctypes
            ctypes.memmove(__import__("struct").unpack("=QII16x", arg)[0] + 136, bytes([state["flag"]]), 1)

        def ask(cpu="AMD RYZEN AI MAX+ 395 w/ Radeon 8060S", power="active", count=1):
            sl._APU.clear()
            with open(os.path.join(dev, "power", "runtime_status"), "w") as f:
                f.write(power + "\n")
            with mock.patch.object(sl, "bench_processor", lambda: cpu), mock.patch.object(fcntl, "ioctl", ioctl), \
                    mock.patch.object(sl, "_linux_amd_count", lambda: count), \
                    mock.patch.object(sl.os, "open", lambda p, *a: real(null if str(p).startswith("/dev/dri/") else p,
                                                                        *a)):
                return sl._linux_amd_apu(dev)
        self.assertTrue(ask())
        self.assertEqual(asked, [(0x40206445, 144, 0x16)])
        state["flag"] = 0
        self.assertFalse(ask())                                     # a card of its own beside the built-in chip
        state["deny"] = True
        self.assertEqual((ask(), ask(count=2)), (True, False))      # may not ask: the only AMD graphics, or unknown
        n = len(asked)
        self.assertEqual((ask(cpu="AMD Ryzen 9 7950X 16-Core Processor"), ask(cpu=None), ask(power="suspended")),
                         (False, False, False))
        self.assertEqual(len(asked), n)                             # nothing is asked, so no sleeping card is woken

    def test_one_heavy_run_among_eleven_doesnt_size_every_new_job(self):
        for i in range(12):
            sl.log_event("released", owner="a", type="test", job="t%s" % "abcdefghijkl"[i], held_minutes=4,
                         job_key="t%s" % "abcdefghijkl"[i], peak_mem_gb=11.0 if i == 7 else 4.0, avg_cores=1)
        self.assertEqual(sl.learned_v4("a", "test", "new", None)["mem_gb"], 5.0)
        for i in range(12):                                         # its own runs: the last 10, as before
            sl.log_event("released", owner="a", type="test", job="own", job_key="own", held_minutes=4,
                         peak_mem_gb=11.0 if i in (3, 4) else 4.0, avg_cores=1)
        self.assertEqual(sl.learned_v4("a", "test", "own", None)["mem_gb"], 13.0)

    def chip_job(self, **more):
        """A 14 GB graphics job of 2 GB of memory of its own, booked on a full built-in chip, just started."""
        self.cards("win0:8:8:Radeon 8060S:apu")
        self.put()
        c = sl.job_cost(self.cfg, "a", "ai", "model", [], mem=2.0, gpu=True, intake={"gpu_mem_gb": 14.0})
        ok, h = sl.try_book(self.cfg, "a", "model", 5, os.getpid(), "ai", [], c, "run")
        self.assertTrue(ok, h)
        b = sl.load_board()
        b["holds"][0].update(more)
        return sl.memory_room(sl.machine(self.cfg, v4=True), {"avail_gb": 40.0}, b), b["holds"][0]

    def test_what_just_started_isnt_counted_twice_on_a_built_in_chip(self):
        r, h = self.chip_job()
        self.assertEqual((h["mem_gb"], h["gpu_over_gb"], h["gpu_in_mem"]), (16.0, 14.0, False))
        self.assertEqual((r["fresh_gb"], r["graphics_gb"], r["coming_gb"]), (16.0, 0.0, 16.0))      # its booking, once
        r, h = self.chip_job(started=ago(5), mem_now_gb=2.0)                # settled, its graphics still to load
        self.assertEqual((r["fresh_gb"], r["graphics_gb"], r["coming_gb"]), (0.0, 14.0, 14.0))
        r, h = self.chip_job(started=ago(5), mem_now_gb=2.0, gpu_seen=14.0)
        self.assertEqual(r["coming_gb"], 0.0)

    def test_a_measured_jobs_graphics_isnt_counted_twice_on_a_built_in_chip(self):
        for _ in range(3):                                          # Windows: its measured peak holds its graphics
            sl.log_event("released", owner="a", type="ai", job="model", job_key="model", held_minutes=4,
                         peak_mem_gb=15.0, avg_cores=1, gpu_mem_gb=8.0)
        r, h = self.chip_job()
        self.assertTrue(h["gpu_in_mem"])
        self.assertEqual((r["graphics_gb"], r["coming_gb"]), (0.0, h["mem_gb"]))
        r, h = self.chip_job(started=ago(5), mem_now_gb=2.0)
        self.assertEqual(r["graphics_gb"], 0.0)

    def test_graphics_memory_past_the_chips_part_counts_as_the_jobs_use(self):
        self.put([self.running("model", gpu_card="nv0", gpu_gb=6.0, gpu_guess="ai", gpu_in_mem=False)])
        s = self.sampler("model")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU_SPILL": "77:5.5"}):
            h = self.read(s, 7.5)
            self.assertEqual((h["gpu_seen"], h["gpu_gb"]), (13.0, 15.5))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_GPU_SPILL": "77:9.5"}):     # only the shared part grew
            self.assertEqual(self.read(s, 7.5)["gpu_seen"], 17.0)

    def test_an_old_reading_of_the_cards_is_never_believed(self):
        v = {"cards": [dict(id="nv0", name="Card", total_gb=24.0, used_gb=2.0)], "unified": False, "encoders": 1}
        p = os.path.join(self.home, "graphics.json")
        with mock.patch.object(sl, "_fake_gpu", lambda: None), mock.patch.dict(sl._GPU, clear=True):
            for age, more, seconds, good in ((3, {}, 10, True), (60, {}, 10, False), (-60, {}, 10, False),
                                             (60, {}, None, True), (3, {"host": "elsewhere"}, 10, False),
                                             (3, {"v": {"cards": [{"id": "nv0"}]}}, 10, False)):
                sl.write_json(p, dict({"t": time.time() - age, "host": sl.socket.gethostname(), "v": v}, **more))
                got = sl.gpu_recent(seconds)
                self.assertEqual(bool(got), good, (age, more, seconds))
            sl._GPU.update(t=time.time() - 60, v=v)                 # this process's own old one neither
            os.remove(p)
            self.assertIsNone(sl.gpu_recent(10))

    def test_what_a_job_waits_for_that_may_be_gone_all_day(self):
        e = self.waiting("big", 90, 1, resources=["phone"])
        hog = self.running("hog", gpu=False, resources=["phone"])
        b = {"holds": [dict(hog, started=ago(31))], "down": {}}
        self.assertTrue(sl.device_kept(b, e, [], {}))
        self.assertFalse(sl.device_kept(b, e, ["phone"], {}))       # this job needs the phone too: the line decides
        self.assertFalse(sl.device_kept({"holds": [dict(hog, started=ago(29))], "down": {}}, e, [], {}))
        self.assertFalse(sl.device_kept({"holds": [], "down": {}}, e, [], {}))
        self.assertTrue(sl.device_kept({"holds": [], "down": {"phone": {"why": "cable"}}}, e, [], {}))
        self.assertTrue(sl.device_kept({"holds": [], "down": {}}, dict(
            e, why="phone is in use without a booking by: adb"), [], {}))
        enc = [self.running("cut", gpu=False, resources=["encoder"], started=ago(50))]
        self.assertTrue(sl.device_kept({"holds": enc, "down": {}}, dict(e, resources=["encoder"]), [], {"encoders": 1}))
        self.assertFalse(sl.device_kept({"holds": enc, "down": {}}, dict(e, resources=["encoder"]), [],
                                        {"encoders": 2}))           # another encoder is free

    def test_an_intel_chip_alone_on_linux_shares_the_computers_memory(self):
        real, glob = open, "/sys/class/drm/card0/device"
        for path, vendor, shared in (("0000:00:02.0", "0x8086", True), ("0000:03:00.0", "0x8086", False),
                                     ("0000:00:02.0", "0x1002", False)):
            with mock.patch("glob.glob", lambda p: [] if "vram" in p else [glob]), \
                    mock.patch.object(sl.os.path, "realpath", lambda p, *a, **k: "/sys/devices/" + path), \
                    mock.patch("builtins.open", lambda p, *a, **k: __import__("io").StringIO(vendor + "\n")
                               if str(p).endswith("/vendor") else real(p, *a, **k)):
                self.assertEqual(sl._linux_intel_only(), shared, (path, vendor))

    # ---- the cards are read once, before the board is locked and the plan starts
    def test_a_decision_reads_the_cards_once_and_never_inside_the_plan(self):
        self.put([self.running(gpu_card="nv0", gpu_gb=1.0)], [self.waiting("q%d" % i, 5, 0.1, gpu=True, gpu_gb=1.0)
                                                              for i in range(6)])
        real, inside, reads = sl.gpu_cards, [], []

        class Lock(sl.BoardLock):
            def __enter__(self):
                got = super().__enter__()
                inside.append(1)
                return got

            def __exit__(self, *x):
                inside.pop()
                return super().__exit__(*x)

        def fake():
            reads.append(bool(inside))
            return {"cards": [dict(id="nv0", name="Card", total_gb=24.0, used_gb=1.0)], "unified": False,
                    "encoders": 1}
        with mock.patch.object(sl, "_fake_gpu", fake), mock.patch.object(sl, "BoardLock", Lock):
            ok, got = self.book("plain", gpu=False)
            self.assertTrue(ok, got)
            self.assertEqual(reads, [False])
            self.put([], [self.waiting("q", 5, 0.1, resources=["encoder"])])    # an encoder job waits
            self.book("plain two", gpu=False)
        self.assertEqual(reads, [False, False])
        self.assertIs(sl.gpu_cards, real)

    def test_a_plan_on_a_slow_computer_keeps_the_best_order_found_in_time(self):
        jobs = [dict(id=str(i), owner="a", job=str(i), type="test", cpu=1, mem_gb=9.0, gpu=False, resources=[],
                     waited=1.0, blocked=False, dur=float(9 - i), weight=1.0) for i in range(6)]
        m = {"budget_cores": 10 ** 6, "budget_memory_gb": 10.0}
        real = sl.simulate

        def slow(*a, **k):
            time.sleep(0.004)
            return real(*a, **k)
        for n in (6, 5):
            waiting = jobs[:n] + ([dict(jobs[0], id="6%d" % i) for i in range(8)] if n == 5 else [])
            t = time.perf_counter()
            with mock.patch.object(sl, "simulate", slow):
                order = sl.best_order(waiting, [], m)[0]
            self.assertLess(time.perf_counter() - t, sl.PLANNER_BUDGET_SECONDS)
            self.assertEqual(sorted(w["id"] for w in order), sorted(w["id"] for w in waiting))
            self.assertEqual(order[0]["dur"], min(w["dur"] for w in waiting))       # the quick order at least

    def test_a_narrower_run_still_books_its_graphics_past_the_chips_part(self):
        self.cards("win0:8:8:Radeon 8060S:apu")
        self.put([self.running(gpu_card="win0", gpu_gb=8.0)])
        with mock.patch.object(sl, "intake_flex", lambda *a: (2, 1.5)), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=16,gpu=0"}):
            c = sl.job_cost(self.cfg, "a", "ai", "model", [], mem=6.0, gpu=True, intake={"gpu_mem_gb": 7.5, "flex": 2,
                                                                                        "mem_gb": 6.0})
            ok, h = sl.try_book(self.cfg, "a", "model", 5, os.getpid(), "ai", [], c, "run",
                                extra={"intake": {"gpu_mem_gb": 7.5, "flex": 2}})
        self.assertTrue(ok, h)
        self.assertEqual((h.get("flex_width"), h["mem_gb"]), (2, 9.0))

    # ---- shown apart
    def test_who_asked_once_is_shown_apart_and_not_counted(self):
        self.put([], [self.waiting("left", 66, 40), self.waiting("here", 5, 0.2)])
        s = sl.snapshot(self.cfg)
        self.assertEqual(([j["job"] for j in s["waiting"]], [j["job"] for j in s["asked_once"]]), (["here"], ["left"]))
        self.assertEqual(s["waiting"][0]["position"], 1)
        text = sl.status_text(self.cfg)[0]
        self.assertIn("hasn't come back", text)
        self.assertEqual(text.count("  waiting  #"), 1)
        r = sl.shared_report(self.cfg)
        for name in ("studio_lock_jobs_waiting", "studio_lock_jobs_asked_once"):
            self.assertRegex(sl.report_prometheus(r), r"(?m)^%s\{[^}]*\} 1$" % name)
        self.assertIn("waiting 1;", sl.report_text(r))
        self.assertIn("asked once, not back 1;", sl.report_text(r))
        self.assertEqual(len(json.loads(json.dumps(sl.phone_report(self.cfg)))["asked_once"]), 1)


class Stream(Share):
    """Jobs arriving over modelled time through the real job_cost, try_book and gpu_note, on a modelled card, chip and
    memory: what one look at a board can't show (a job that never starts, a device that idles, a card that fills up)."""
    for _n in [_n for _n in dir(Share) if _n.startswith("test_")]:
        locals()[_n] = None                                 # only the streams here, never Share's tests again
    del _n

    def play(self, jobs, card=24.0, outside=1.0, memory=40.0, chip=False, hours=4.0, until=None):
        """`jobs`: dicts with at, name, mins and, as needed, gb (memory), gfx (graphics it takes), lag (minutes until it
        does), said (--gpu-mem), kind, names, asks (how often it asks before it leaves), every (minutes between asks).
        Returns ({name: minutes waited}, the most the card held, the least memory free)."""
        t0, at, run, wait, started = sl.now(), [0.0], {}, [], {}
        jobs = sorted((dict(dict(gb=1.0, gfx=0.0, lag=0.0, said=None, cpu=4, kind="test", names=(), asks=None, every=1.0,
                                 next=0.0), **j) for j in jobs), key=lambda j: j["at"])
        most, least = outside, memory

        def state():
            used, free = outside, memory
            for j in run.values():
                gfx = j["gfx"] if at[0] - j["t"] >= j["lag"] else 0.0
                fits = max(0.0, min(gfx, card - used)) if chip else gfx
                used, free = used + fits, free - (gfx - fits) - j["gb"]
            return used, free

        def pins():
            used, free = state()
            os.environ["STUDIO_LOCK_FAKE_GPU"] = "nv0:%s:%s:Card%s" % (card, min(card, used), ":apu" if chip else "")
            os.environ["STUDIO_LOCK_FAKE_LIVE"] = "cpu=10,avail=%s,gpu=0" % max(0.1, free)
        with mock.patch.dict(os.environ), mock.patch.object(sl, "memory_fall", lambda now: 0.0), \
                mock.patch.object(sl, "note_activity", lambda b: None), \
                mock.patch.object(sl, "now", lambda: t0 + datetime.timedelta(minutes=at[0])), \
                mock.patch.object(sl, "awake_minutes_since", lambda t, clock=None: sl.minutes_since(t)):
            self.put()
            while at[0] < 60 * hours and (jobs or wait or run) and until not in started:
                b = sl.load_board()
                for h in list(b["holds"]):
                    j = run[h["id"]]
                    if at[0] - j["t"] >= j["mins"]:
                        b["holds"].remove(h)
                        del run[h["id"]]
                    else:
                        h["mem_now_gb"] = j["gb"]
                sl.write_json(os.path.join(self.home, "board.json"), b)
                for i, j in run.items():
                    if j["gfx"]:
                        s = j["sampler"]
                        s.gpu_peak = max(s.gpu_peak, j["gfx"] if at[0] - j["t"] >= j["lag"] else 0.0)
                        with mock.patch.object(sl.time, "time", lambda: 1e9 + 60 * at[0]):
                            sl.gpu_note(s)
                while jobs and jobs[0]["at"] <= at[0]:
                    wait.append(jobs.pop(0))
                for j in list(wait):
                    if at[0] < j["next"]:
                        continue
                    pins()
                    j["next"] = at[0] + j["every"]
                    c = sl.job_cost(self.cfg, j["name"][:3], j["kind"], j["name"], list(j["names"]), mem=j["gb"], cpu=j["cpu"],
                                    gpu=bool(j["gfx"]), intake={"gpu_mem_gb": j["said"]} if j["said"] else {})
                    ok, h = sl.try_book(self.cfg, j["name"][:3], j["name"], j["mins"], os.getpid(), j["kind"],
                                        list(j["names"]), c, "run", blocked=j["asks"] is None)
                    if ok:
                        wait.remove(j)
                        started[j["name"]] = at[0] - j["at"]
                        run[h["id"]] = dict(j, t=at[0], sampler=self.sampler(h["id"], gpu_grew=1e9 + 60 * at[0]))
                    elif j["asks"] is not None:
                        j["asks"] -= 1
                        if not j["asks"]:
                            wait.remove(j)                  # its agent left; its place in line is still on the board
                used, free = state()
                most, least = max(most, used), min(least, free)
                at[0] += 0.5
        return started, most, least

    def test_a_job_that_needs_the_card_and_much_memory_gets_both(self):
        """The review of Dec 23: each was given away while it waited for the other, so it never started."""
        for card, need, names in ((24.0, 18.0, ()), (8.0, 6.0, ()), (24.0, 18.0, ("phone",))):
            jobs = [dict(at=30.0, name="big", mins=20, gb=20.0, gfx=need - 1, said=need, names=names)]
            jobs += [dict(at=2.0 * i, name="sm%d %d" % (i % 3, i), mins=11, gfx=1.8, said=2.0) for i in range(80)]
            jobs += [dict(at=3.0 * i + 0.5, name="pl%d %d" % (i % 3, i), mins=9, gb=8.0) for i in range(50)]
            if names:
                jobs += [dict(at=3.0 * i + 1, name="ph%d %d" % (i % 3, i), mins=5, names=names) for i in range(50)]
            started, most, _ = self.play(jobs, card=card, outside=0.5, until="big")
            self.assertLessEqual(started.get("big", 999), 90, (card, names))
            self.assertLessEqual(most, card)

    def test_a_phone_signed_out_all_day_idles_neither_the_card_nor_the_memory(self):
        """The second review of Dec 23: after an hour the empty card was kept for a job that waited for such a phone."""
        for chip, gb, gfx, kind, other in ((False, 1.5, 0.3, "test", dict(gfx=0.5)), (
                True, 1.5, 0.3, "ai", dict(gfx=0.5, kind="ai")), (False, 30.0, 0.0, "test", dict(gb=8.0))):
            jobs = [dict(at=0.0, name="hog", mins=200, names=("phone",)),
                    dict(at=1.0, name="big", mins=20, names=("phone",), gb=gb, gfx=gfx, kind=kind)]
            jobs += [dict(dict(at=4.0 + 4 * i, name="un%d %d" % (i % 4, i), mins=6), **other) for i in range(55)]
            started = self.play(jobs, card=8.0 if chip else 24.0, chip=chip)[0]
            slow = [n for n in started if n[:2] == "un" and started[n] > 25]
            self.assertEqual((len(started), slow), (57, []), (chip, gb))
            self.assertLessEqual(started["big"], 199 + 30)          # the phone came free after 200 minutes

    def test_a_phone_that_light_jobs_keep_taking_still_comes_to_the_big_job(self):
        jobs = [dict(at=36.0 * i, name="ph%d %d" % (i % 3, i), mins=40, names=("phone",), cpu=1) for i in range(6)]
        jobs += [dict(at=5.0, name="big", mins=20, gb=20.0, gfx=17.0, said=18.0, names=("phone",))]
        jobs += [dict(at=2.0 * i, name="sm%d %d" % (i % 3, i), mins=11, gfx=1.8, said=2.0) for i in range(90)]
        jobs += [dict(at=3.0 * i + 0.5, name="pl%d %d" % (i % 3, i), mins=9, gb=8.0) for i in range(60)]
        self.assertLessEqual(self.play(jobs, until="big")[0].get("big", 999), 100)

    def test_small_graphics_jobs_never_wait_behind_a_model_of_unknown_size_on_a_built_in_chip(self):
        jobs = [dict(at=2.0 * i, name="ai%d %d" % (i % 4, i), kind="ai", mins=10, gb=2.0, gfx=3.0, lag=3.0)
                for i in range(45)]
        jobs += [dict(at=3.0 * i + 1, name="sm%d %d" % (i % 3, i), mins=5, gfx=0.5) for i in range(30)]
        started = self.play(jobs, card=8.0, outside=1.5, chip=True, hours=1.7)[0]
        small = [started.get(j["name"]) for j in jobs if j["name"][:2] == "sm"]
        self.assertEqual((max(x for x in small if x is not None), small.count(None)), (0.0, 0))

    def test_an_agent_that_left_holds_a_turn_half_an_hour_at_most(self):
        jobs = [dict(at=0.0, name="tap 0", mins=100, names=("phone",)),
                dict(at=1.0, name="gone", mins=5, names=("phone",), asks=2, every=50.0)]
        jobs += [dict(at=95.0 + 5 * i, name="tap %d" % (i + 1), mins=4, names=("phone",)) for i in range(6)]
        started = self.play(jobs)[0]                        # it asked at 1 and 51 minutes, then never again
        self.assertNotIn("gone", started)
        self.assertLessEqual(started["tap 1"], 5.5)         # the phone is free at 100: 49 minutes after it last asked
        jobs[0]["mins"] = 60
        started = self.play(jobs + [dict(at=59.0, name="early", mins=4, names=("phone",))])[0]
        self.assertTrue(20 <= started["early"] <= 23, started)      # at 60 its turn still holds: until 81

    def test_jobs_slow_to_load_never_fill_the_card(self):
        for kind, gfx in (("ai", 14.0), ("test", 14.0), ("ai", 20.0)):
            jobs = [dict(at=0.25 * i, name="mo%d" % i, kind=kind, mins=12, gfx=gfx, lag=6.0) for i in range(6)]
            _, most, _ = self.play(jobs)
            self.assertLessEqual(most, 24.0, (kind, gfx))
        jobs = [dict(at=0.25 * i, name="mo%d" % i, kind="ai", mins=12, gfx=14.0, lag=6.0) for i in range(3)]
        jobs += [dict(at=3 + 2.5 * i, name="kn%d" % i, mins=10, gfx=3.0, said=3.0) for i in range(10)]
        self.assertLessEqual(self.play(jobs, outside=5.0)[1], 24.0)     # jobs of a known size beside it neither

    def test_graphics_on_a_built_in_chip_never_uses_the_memory_up(self):
        for lag, said in ((1.0, None), (5.0, None), (5.0, 14.0)):
            jobs = [dict(at=0.25 * i, name="mo%d" % i, kind="ai", mins=20, gb=2.0, gfx=14.0, lag=lag, said=said)
                    for i in range(8)]
            started, _, least = self.play(jobs, card=8.0, outside=1.5, memory=45.0, chip=True)
            self.assertEqual(len(started), 8)
            self.assertGreaterEqual(least, 0.0, (lag, said))


if __name__ == "__main__":
    unittest.main()
