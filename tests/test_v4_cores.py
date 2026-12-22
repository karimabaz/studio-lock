"""Studio Lock 4: every job gets every core, and the operating system shares them (docs/CORES.md, Dec 22, 2026). A job
narrowed by a crowd kept its few cores after the crowd was gone, and cores sat idle. Also here: a smaller first guess of
memory on small computers, and the next turn as soon as a booking ends. Run: python -m unittest discover tests."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m2 import Base, sl  # noqa: E402
from test_v4_rc_review import LV, history, hold, runs  # noqa: E402


class Board(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        os.environ["STUDIO_LOCK_V4_OWNERS"] = "*"

    def put(self, holds, queue=()):
        sl.write_json(os.path.join(self.home, "board.json"), {"version": 3, "holds": holds, "queue": list(queue),
                                                              "down": {}})


class Cores(Board):
    def crowd(self, mem, **more):
        me = hold(1, mem, 0.0, owner="me", job="build it", type="build", cost_source="measured", **more)
        self.put([me] + [hold(i, 4.0, 5.0, mem_now_gb=4.0) for i in (2, 3, 4)])
        return me

    def width(self, h, avail):
        with mock.patch.object(sl, "live_v4", lambda **k: dict(LV, avail_gb=avail)):
            return sl.job_width({}, h)

    def test_a_job_let_in_with_its_full_width_peak_is_never_narrowed_by_a_second_reading(self):
        """The benchmark's coin toss: prometheus-test ran 1 of 4 cores wide in half the warm runs."""
        history(self.home, runs("me", "build it", 3.0, width=16))
        need = sl.learned_v4("me", "build", "build it", None)["mem_gb"]
        me = self.crowd(need)
        self.assertEqual(self.width(me, 6.5)["n"], 16)      # almost nothing above the 6.4 GB floor a moment later

    def test_a_learned_peak_that_fits_neither_its_booking_nor_the_free_memory_still_divides_the_cores(self):
        history(self.home, runs("me", "build it", 3.0, width=4))            # about 12 GB at 16 cores
        me = self.crowd(4.0)
        self.assertEqual(self.width(me, 6.4 + 8.0)["n"], 4)
        w = self.width(me, 6.4 + 20.0)
        self.assertEqual((w["n"], w["full_by_room"]), (16, True))

    def test_a_peak_measured_at_full_width_beats_one_multiplied_up_from_a_narrow_run(self):
        history(self.home, runs("me", "build it", 3.0, n=2, width=16) + runs("me", "build it", 3.0, n=2, width=2))
        self.assertEqual(sl.learned_peak_at("me", "build", "build it", None, 16, 4), 4.0)     # was 28 GB
        self.assertEqual(self.width(self.crowd(4.0), 6.5)["n"], 16)

    def test_narrow_runs_alone_are_still_multiplied_up(self):
        history(self.home, runs("me", "build it", 3.0, width=2))
        self.assertEqual(sl.learned_peak_at("me", "build", "build it", None, 16, 4), 28.0)

    def test_flex_still_narrows(self):
        me = self.crowd(4.0, flex_width=3)
        self.assertEqual(self.width(me, 60.0)["n"], 3)


class FirstGuess(unittest.TestCase):
    def test_at_most_a_quarter_of_the_memory_and_as_before_from_32_gb(self):
        def guess(kind, gb):
            return sl.type_default(kind, {"memory_gb": gb})[1]
        self.assertEqual([guess("build", gb) for gb in (4, 7, 16, 32, 64)], [1.0, 1.8, 4.0, 8, 8])
        self.assertEqual([guess("test", gb) for gb in (4, 7, 16, 32, 64)], [1.0, 1.8, 4.0, 6, 6])
        self.assertEqual([guess("ai", gb) for gb in (16, 32, 64)], [24.0, 24, 24])      # graphics jobs: as before
        self.assertEqual([guess("render", gb) for gb in (16, 32, 64)], [12.0, 12, 12])


class NextTurn(Board):
    def test_a_booking_that_ended_brings_the_next_turn_pass_forward_only_while_something_waits(self):
        q = {"owner": "b", "job": "next", "type": "test", "resources": [], "cpu": 0, "mem_gb": 1.0, "gpu": False,
             "since": sl.iso(), "seen": sl.iso(), "expected_minutes": 5}
        self.put([hold(1, 1.0), hold(2, 1.0)], [q])
        ids = sl.turn_board()[0]
        self.assertEqual(ids, {"h1", "h2"})
        self.assertFalse(sl.turn_freed(ids))                # nothing ended
        self.put([hold(2, 1.0)], [q])
        self.assertTrue(sl.turn_freed(ids))
        self.put([hold(2, 1.0)])
        self.assertFalse(sl.turn_freed(ids))                # nobody waits
        self.assertFalse(sl.turn_freed(set()))

    def test_a_board_that_cant_be_read_changes_nothing(self):
        with mock.patch.object(sl, "load_board", side_effect=sl.BoardError("no", "unreadable")):
            self.assertIsNone(sl.turn_board())
            self.assertFalse(sl.turn_freed({"h1"}))


if __name__ == "__main__":
    unittest.main()
