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

    def test_a_slow_loader_keeps_other_model_loaders_out_longer(self):
        h = self.running("model", gpu_card="nv0", gpu_gb=0.5, gpu_guess="ai", gpu_seen=0.0, gpu_seen_at=ago(5))
        self.put([h])
        self.assertFalse(self.book("another", kind="ai")[0])
        self.assertTrue(self.book("shots")[0])                      # a small kind of job starts beside it
        self.put([dict(h, started=ago(11))])
        self.assertTrue(self.book("another", kind="ai")[0])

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
    def test_an_idle_guess_shrinks_after_two_minutes(self):
        self.put([self.running("model", gpu_card="nv0", gpu_gb=18.0, gpu_guess="ai")])
        s = self.sampler("model")
        self.assertEqual(self.read(s, 0)["gpu_gb"], 18.0)
        self.assertEqual(self.read(s, 0, 1)["gpu_gb"], 18.0)        # one minute: too early
        self.assertFalse(self.book("known", intake={"gpu_mem_gb": 8.0})[0])
        self.assertEqual(self.read(s, 0, 2.1)["gpu_gb"], 0.5)
        self.assertTrue(self.book("known", intake={"gpu_mem_gb": 8.0})[0])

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
        h = self.read(s, 0, 2.1)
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

    def test_a_big_job_waiting_for_a_phone_or_memory_leaves_the_card(self):
        phone = self.running("tap", gpu=False, resources=["phone"])
        self.put([phone], [self.big(resources=["phone"])])
        ok, h = self.ask()
        self.assertTrue(ok, h)
        self.put([phone], [self.big()])                             # the card is all it waits for: it goes first
        self.assertTrue(self.ask()[0])                              # 18 and 1 fit together
        self.put([phone], [self.big(gpu_gb=21.0)])
        self.assertFalse(self.ask()[0])
        self.put([phone], [self.big(gpu_gb=21.0, mem_gb=50.0)])     # it waits for memory: only memory is held for it
        self.assertNotIn("graphics", self.ask()[1])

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


if __name__ == "__main__":
    unittest.main()
