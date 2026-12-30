"""The rules, one case for each line of the design's section 4. Pure functions: no files, no processes."""
import unittest

import helpers  # noqa: F401
from studiolock import rules


def ask(name, size=1.0, names=(), **more):
    return dict({"id": name, "title": name, "names": list(names), "size": size, "inside": False, "card": None,
                 "waited": 0}, **more)


def runs(name="r", size=1.0, used=1.0, age=600.0, **more):
    return dict({"id": name, "size": size, "used": used, "age": age, "started": 0, "paused": False, "paused_for": 0.0,
                 "card": None, "card_used": 0.0, "grew": 0.0}, **more)


def computer(free=30.0, **more):
    return dict({"free": free, "cushion": 6.0, "committed": None, "limit": None, "card": None}, **more)


def decide(line, running=(), seen=None, taken=None, person="normal"):
    """{id: why it waits, or None}."""
    answers = rules.decide(line, list(running), seen or computer(), taken or {}, person)
    return {name: answer and answer.why for name, answer in answers.items()}


class WhoStarts(unittest.TestCase):
    def starts(self, answer):
        self.assertIsNone(answer)

    def waits(self, answer, words):
        self.assertIn(words, answer or "it started")

    def test_first_match_wins_in_the_order_of_the_design(self):
        line = [ask("big", 100, waited=1800), ask("me", 9, ["phone"])]
        full = computer(10, committed=95, limit=100)
        taken = {"phone": "in use by x"}
        self.waits(decide(line, [runs()], full, taken, "glass")["me"], "broke the glass")
        self.waits(decide(line, [runs()], full, taken, "paused")["me"], "paused new jobs")
        self.waits(decide(line, [runs()], full, taken)["me"], "phone is in use by x")
        self.waits(decide(line, [runs()], full)["me"], "goes first: big")
        self.waits(decide(line[1:], [runs()], full)["me"], "95.0 of the 100.0 GB")
        self.waits(decide(line[1:], [runs()], computer(10))["me"], "Needs 9.0 GB of memory. 10.0 GB is free")
        self.starts(decide(line[1:], [runs()], computer(30))["me"])

    def test_the_cushion_stays_free(self):
        self.starts(decide([ask("a", 4)], [runs()], computer(10))["a"])
        self.waits(decide([ask("a", 4.1)], [runs()], computer(10))["a"], "always stays free")

    def test_the_reason_reads_like_sentences(self):
        young = runs(size=4, used=1, age=5)
        self.assertEqual(decide([ask("a", 3)], [young], computer(6.8, cushion=2.0))["a"],
                         "Needs 3.0 GB of memory. 6.8 GB is free, but 3.0 GB of it is kept for jobs that run already and 2 GB "
                         "always stays free. Smaller jobs may go first for another 30 minutes")
        self.assertEqual(decide([ask("a", 3, waited=9999)], [runs()], computer(4.0, cushion=2.0))["a"],
                         "Needs 3.0 GB of memory. 4.0 GB is free, but 2 GB always stays free. Nothing goes before it now")

    def test_what_a_young_job_has_not_used_yet_is_kept_back(self):
        young = runs(size=8, used=2, age=59)
        self.waits(decide([ask("a", 4)], [young], computer(15.9))["a"], "6.0 GB of it is kept for jobs that run already")
        self.starts(decide([ask("a", 4)], [dict(young, age=61)], computer(15.9))["a"])

    def test_two_that_fit_one_by_one_do_not_start_together_when_both_do_not_fit(self):
        answers = decide([ask("a", 5), ask("b", 5)], [runs()], computer(12))
        self.starts(answers["a"])
        self.waits(answers["b"], "5.0 GB of it is kept")

    def test_alone_it_starts_whatever_its_size_but_not_past_the_commit_limit(self):
        self.starts(decide([ask("a", 500)], [], computer(1))["a"])
        self.waits(decide([ask("a", 1)], [], computer(1, committed=93, limit=100))["a"], "promised")

    def test_a_job_that_waits_for_a_thing_holds_nobody_back(self):
        answers = decide([ask("a", 1, ["phone"]), ask("b", 1)], [runs()], taken={"phone": "in use by x"})
        self.waits(answers["a"], "phone")
        self.starts(answers["b"])

    def test_smaller_jobs_may_pass_one_that_does_not_fit_for_thirty_minutes_and_it_says_so(self):
        answers = decide([ask("big", 50, waited=1799), ask("small", 1)], [runs()])
        self.waits(answers["big"], "Smaller jobs may go first for another 1 minute")
        self.starts(answers["small"])
        answers = decide([ask("big", 50, waited=1800), ask("small", 0.1)], [runs()])
        self.waits(answers["big"], "Nothing goes before it now")
        self.waits(answers["small"], "goes first: big")

    def test_a_job_that_waits_for_a_thing_only_never_starts_the_thirty_minutes(self):
        line = [ask("phone", 1, ["phone"], waited=99999), ask("big", 50), ask("none", 1, card=5)]
        answers = rules.decide(line, [runs(card=9)], computer(card={"free": 1.0, "total": 24.0}), {"phone": "in use"})
        self.assertEqual([answers[name].for_room for name in ("phone", "big", "none")], [False, True, False])

    def test_two_big_jobs_in_a_steady_stream_of_small_ones_both_get_their_turn(self):
        """An hour and a half of modelled time: small jobs of three minutes come all the time, and fill the computer."""
        waiting, going, started, small = [["big one", 30, 0], ["big two", 30, 0]], [], {}, 0
        for minute in range(90):
            going = [one for one in going if one[2] > minute]
            while sum(name.startswith("small") for name, _, _ in waiting) < 5:
                small += 1
                waiting.append(["small %d" % small, 4, minute])
            free = 40 - sum(size for _, size, _ in going)
            answers = decide([ask(name, size, waited=60 * (minute - since)) for name, size, since in waiting],
                             [runs(name, size, size) for name, size, _ in going], computer(free))
            for one in [one for one in waiting if answers[one[0]] is None]:
                waiting.remove(one)
                going.append([one[0], one[1], minute + 3])
                started[one[0]] = minute
        self.assertLess(started["big one"], 40)
        self.assertLess(started["big two"], 45)
        self.assertGreater(small, 100)

    def test_one_thing_goes_to_one_job(self):
        answers = decide([ask("a", 1, ["phone"]), ask("b", 1, ["phone"])])
        self.starts(answers["a"])
        self.waits(answers["b"], "phone")

    def test_while_the_person_uses_it_only_small_jobs_start_and_big_ones_hold_nobody_back(self):
        answers = decide([ask("a", 9), ask("b", 4)], [runs()], person="using")
        self.waits(answers["a"], "using the computer")
        self.starts(answers["b"])

    def test_a_job_inside_a_running_one_needs_only_its_things(self):
        self.starts(decide([ask("a", 50), ask("b", 50, ["phone"], inside=True)], [runs()])["b"])
        self.waits(decide([ask("b", 1, ["phone"], inside=True)], [runs()], taken={"phone": "in use"})["b"], "phone")

    def test_the_person_holds_new_jobs_but_not_the_inside_of_a_running_one(self):
        inside = [ask("b", 50, ["phone"], inside=True)]
        self.starts(decide(inside, [runs()], person="paused")["b"])
        self.starts(decide(inside, [runs()], person="using")["b"])
        self.waits(decide(inside, [runs()], person="glass")["b"], "broke the glass")

    def test_memory_that_cannot_be_read_stops_nobody(self):
        self.starts(decide([ask("a", 50)], [runs()], computer(None))["a"])


class Growing(unittest.TestCase):
    """A 16 GB computer, as measured: 4.26 GB free, two jobs known at 0.23 GB ask, and four others are far over their size."""

    def start(self, grew, free=4.26, **more):
        others = [runs(str(number), size=0.23, used=1.5, grew=rise, **more) for number, rise in enumerate(grew)]
        return decide([ask("a", 0.23), ask("b", 0.23)], others, computer(free, cushion=2.0))

    def test_what_a_job_over_its_size_still_grows_is_kept_back(self):
        self.assertIn("4.5 GB of it is kept", self.start((0.8, 0.7, 0.8, 0.0))["a"])
        self.assertIn("0.6 GB of it is kept", self.start((0.06, 0, 0, 0), free=2.5)["a"])
        self.assertEqual(self.start((0.0, 0.0, 0.0, 0.005)), {"a": None, "b": None})
        within = [runs("within", size=2.0, used=1.5, grew=0.8)]
        self.assertIsNone(decide([ask("a", 0.23)], within, computer(4.26, cushion=2.0))["a"])


class GraphicsCard(unittest.TestCase):
    def decide(self, card, others, free=12.0):
        return decide([ask("a", 1, card=card)], [runs(card=other, card_used=used, age=age, name=str(i)) for
                                                 i, (other, used, age) in enumerate(others)],
                      computer(card={"free": free, "total": 24.0}))["a"]

    def test_a_measured_job_starts_when_it_fits_beside_what_young_ones_still_take(self):
        self.assertIsNone(self.decide(10, [(6, 6, 10)]))
        self.assertIn("graphics", self.decide(10, [(6, 2, 10)]))

    def test_an_unknown_one_needs_half_the_card_and_no_other_unknown_young_one(self):
        self.assertIsNone(self.decide("?", [(4, 4, 999)]))
        self.assertIn("half the card", self.decide("?", [(4, 4, 999)], free=11.0))
        self.assertIn("unknown", self.decide("?", [("?", 0, 10)], free=20.0))

    def test_waiting_for_the_card_holds_nobody_back(self):
        answers = decide([ask("a", 1, card=20), ask("b", 1)], [runs(card=20, card_used=20)],
                         computer(card={"free": 3.0, "total": 24.0}))
        self.assertIsNone(answers["b"])


class Sizes(unittest.TestCase):
    def test_a_job_counts_at_the_highest_of_its_last_three_peaks_or_at_what_the_computer_allows(self):
        self.assertEqual(rules.size_of([9.0, 1.0, 2.5, 2.0], 16), 2.5)
        self.assertEqual([rules.size_of([], gb) for gb in (None, 55.65, 24, 16, 8, 2)], [3, 3, 3, 2, 1, 0.5])

    def test_the_cushion_is_a_tenth_between_two_and_eight(self):
        self.assertEqual([rules.cushion(gb) for gb in (4, 16, 55.65, 64, 256)], [2, 2, 6, 7, 8])


class LastResort(unittest.TestCase):
    def act(self, running, free, commit=(None, None, None), total=55.65):
        return rules.last_resort(running, [{"free": f, "commit_left": c} for f, c in zip(free, commit)], total)

    def test_what_counts_as_short_and_as_enough_on_each_size_of_computer(self):
        for total, short, enough in ((4, 0.6, 1.1), (8, 1.2, 1.7), (16, 1.5, 2.0), (32, 1.5, 2.0), (55.65, 1.5, 3.0),
                                     (128, 2.0, 4.0)):
            self.assertEqual([round(gb, 2) for gb in rules.short_and_enough(total)], [short, enough], total)
        jobs = [runs("a", grew=0.3), runs("b", grew=0.1)]
        self.assertEqual(self.act(jobs, (2, 1.7, 1.45), total=16), ("pause", ["a"]))
        self.assertIsNone(self.act(jobs, (2, 1.7, 1.55), total=16))

    def test_it_pauses_growing_jobs_fastest_first_and_leaves_one(self):
        jobs = [runs("a", grew=0.5), runs("b", grew=0.9), runs("c", grew=0.0)]
        self.assertEqual(self.act(jobs, (3, 2, 1.4)), ("pause", ["b", "a"]))
        self.assertEqual(self.act(jobs[:2], (3, 2, 1.4)), ("pause", ["b"]))

    def test_it_pauses_no_more_than_it_must(self):
        jobs = [runs("a", grew=0.05), runs("b", grew=0.9), runs("c", grew=0.06)]
        self.assertEqual(self.act(jobs, (3, 2, 1.4)), ("pause", ["b"]))

    def test_never_while_there_is_memory_or_it_does_not_fall_or_for_one_job(self):
        jobs = [runs("a", grew=0.5), runs("b", grew=0.9)]
        self.assertIsNone(self.act(jobs, (4, 3.5, 3)))
        self.assertIsNone(self.act(jobs, (1.35, 1.3, 1.4)))
        self.assertIsNone(self.act(jobs[:1], (3, 2, 1.4)))
        self.assertIsNone(self.act([runs("a", grew=0.0), runs("b", grew=0.0)], (3, 2, 1.4)))

    def test_it_acts_early_when_memory_would_be_gone_within_two_readings(self):
        self.assertEqual(self.act([runs("a", grew=2), runs("b", grew=2)], (16, 12, 8)), None)
        self.assertEqual(self.act([runs("a", grew=2), runs("b", grew=2.1)], (16, 12, 7.9)), ("pause", ["b"]))

    def test_a_small_computer_acts_four_readings_ahead(self):
        jobs = [runs("a", grew=0.5), runs("b", grew=0.4)]
        self.assertEqual(self.act(jobs, (5.4, 4.4, 3.4), total=16), ("pause", ["a"]))
        self.assertIsNone(self.act(jobs, (5.4, 4.4, 3.4), total=55.65))
        self.assertIsNone(self.act(jobs, (6.4, 5.4, 4.4), total=16))

    def test_when_memory_is_short_one_small_job_that_ends_hides_no_climb(self):
        jobs = [runs("a", grew=0.3), runs("b", grew=0.1)]
        self.assertEqual(self.act(jobs, (1.73, 1.86, 1.44), total=16), ("pause", ["a"]))
        self.assertIsNone(self.act(jobs, (1.3, 1.2, 1.4), total=16))
        self.assertIsNone(self.act(jobs, (3.73, 3.86, 3.44), total=16))

    def test_the_commit_limit_counts_too(self):
        jobs = [runs("a", grew=0.5), runs("b", grew=0.9)]
        self.assertEqual(self.act(jobs, (9, 9, 9), (3, 2, 1.4))[0], "pause")

    def test_it_resumes_the_oldest_when_memory_is_calm_or_30_seconds_passed_or_nothing_else_runs(self):
        held = [runs("new", paused=True, started=2), runs("old", paused=True, started=1)]
        self.assertEqual(self.act(held + [runs("x")], (3.1, 3.2, 3.2)), ("resume", ["old"]))
        self.assertIsNone(self.act(held + [runs("x")], (1, 2.5, 2.5)))
        self.assertIsNone(self.act(held + [runs("x")], (6, 5, 4)))
        self.assertIsNone(self.act(held + [runs("x")], (6, 4, 4.1)))      # one small job ended while the others still grow
        self.assertIsNone(self.act(held + [runs("x")], (9, 9, 9), (6, 4, 4.1)))
        self.assertEqual(self.act(held + [runs("x")], (20, 19.95, 19.9), (30, 29.92, 29.95)), ("resume", ["old"]))
        self.assertIsNone(self.act(held + [runs("x")], (20.3, 20.15, 20)))              # slow, but it does fall
        self.assertIsNone(self.act([dict(held[1], paused_for=29), runs("x")], (1, 1, 1)))
        self.assertEqual(self.act([dict(held[1], paused_for=31), runs("x")], (1, 1, 1)), ("resume", ["old"]))
        self.assertEqual(self.act(held, (1, 1, 1)), ("resume", ["old"]))


if __name__ == "__main__":
    unittest.main()
