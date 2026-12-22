"""Insights over a history that never rotates (Dec 21, 2026): the shared kit keeps every row for its weekly archive, so
the file grows by megabytes a day. Insights reads only the days it needs, from the end of the file, and works out each
thing once; its results are exactly what they were. The file itself is only read. Run: python -m unittest discover
tests."""
import datetime
import json
import os
import random
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402


def stamp(days):
    return (sl.now() - datetime.timedelta(days=days)).isoformat()


class Window(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def fill(self, days=40, per_day=60, pad=400):
        rows = []
        with open(sl.history_path(), "w", encoding="utf-8", newline="\n") as f:
            for i in range(days * per_day):
                r = {"time": stamp(days - i / float(per_day)), "kind": "busy", "v": "4", "n": i, "why": "x" * pad}
                rows.append(r)
                f.write(json.dumps(r) + "\n")
                if i % 97 == 0:
                    f.write("not a row \u00e9\n")
        return rows

    def full(self, days):
        """What reading every line gives."""
        since, out = sl.now() - datetime.timedelta(days=days), []
        with open(sl.history_path(), encoding="utf-8") as f:
            for line in f:
                try:
                    r = json.loads(line)
                except ValueError:
                    continue
                if sl.parse_time(r["time"]) >= since:
                    out.append(r["n"])
        return out

    def test_a_window_reads_the_same_rows_from_the_end_of_the_file_only(self):
        self.fill()
        size = os.path.getsize(sl.history_path())
        fixed = sl.now()
        real, read = open, [0]

        class Counting:
            def __init__(self, f):
                self.f = f

            def __enter__(self):
                return self

            def __exit__(self, *a):
                self.f.close()

            def __iter__(self):
                for line in self.f:
                    read[0] += len(line)
                    yield line

            def readline(self):
                line = self.f.readline()
                read[0] += len(line)
                return line

            def __getattr__(self, k):
                return getattr(self.f, k)
        for step in (1000, 32 * 1024, 1 << 20):
            for days in (0.2, 1, 7, 30, 39.5, 100):
                with mock.patch.object(sl, "HISTORY_STEP", step), mock.patch.object(sl, "now", lambda: fixed), \
                        mock.patch.object(sl, "open", lambda p, *a, **k: Counting(real(p, *a, **k)), create=True):
                    read[0] = 0
                    got = [r["n"] for r in sl.read_history(days=days, tail_bytes=64_000_000)]
                    n = read[0]
                    want = self.full(days)
                self.assertEqual(got, want, (step, days))
                if days <= 7 and step == 32 * 1024:
                    self.assertLess(n, size * (days + sl.HISTORY_SLACK_DAYS + 3) / 40 + 40 * step, (step, days, size))

    def test_the_byte_limit_and_rows_a_corrected_clock_wrote_still_count(self):
        rows = self.fill(days=10)
        with open(sl.history_path(), "a", encoding="utf-8") as f:           # the clock was 20 hours fast, then set right
            for i in range(300):
                f.write(json.dumps({"time": stamp(3 + 20 / 24.0), "n": 10000 + i, "why": "y" * 400}) + "\n")
        fixed = sl.now()                                                    # one moment for both answers: a row written
        with mock.patch.object(sl, "HISTORY_STEP", 4096), mock.patch.object(sl, "now", lambda: fixed):   # just 3 days
            got = {r["n"] for r in sl.read_history(days=3, tail_bytes=64_000_000)}
            self.assertEqual(got, {r["n"] for r in rows if sl.parse_time(r["time"]) >= sl.now() -
                                   datetime.timedelta(days=3)})
            few = sl.read_history(days=9, tail_bytes=50_000)                # as before: never past the limit
        self.assertLess(sum(len(json.dumps(r)) + 1 for r in few), 50_001)
        self.assertGreater(len(few), 50)

    def test_the_older_file_is_still_reached_into(self):
        with open(sl.history_path() + ".1", "w", encoding="utf-8") as f:
            f.write("".join(json.dumps({"time": stamp(2), "n": i}) + "\n" for i in range(5)))
        with open(sl.history_path(), "w", encoding="utf-8") as f:
            f.write(json.dumps({"time": stamp(0.1), "n": 9}) + "\n")
        self.assertEqual([r["n"] for r in sl.read_history(days=7)], [0, 1, 2, 3, 4, 9])

    def test_reading_never_changes_the_file(self):
        self.fill(days=3)
        with open(sl.history_path(), "rb") as f:
            before = f.read()
        sl.insights_report(7)
        with open(sl.history_path(), "rb") as f:
            self.assertEqual(f.read(), before)


class SameAnswers(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_the_overlap_count_is_the_plain_ones(self):
        rnd = random.Random(7)
        for _ in range(60):
            every = [{"pname": rnd.choice(["a", "b", "c", None, ""]), "start": s, "end": s + rnd.choice([0, 1, 5, 40])}
                     for s in (rnd.randrange(0, 60) for _ in range(rnd.randrange(1, 30)))]
            for y in every:                                     # insights leaves runs with no project out of both
                y["pname"] = y["pname"] or "d"
            runs = rnd.sample(every, rnd.randrange(1, len(every) + 1))
            plain = sum(1 for x in runs if any(y is not x and y["pname"] != x["pname"] and y["start"] < x["end"] and
                                               y["end"] > x["start"] for y in every))
            got = sl._overlaps(runs, every)
            self.assertEqual(got.split(" during ")[1].split()[0] if got else "0", str(plain))

    def test_what_is_kept_during_a_report_is_forgotten_after_it(self):
        row = {"owner": "claude@shop", "kind": "claimed"}
        with sl.reading_once():
            self.assertEqual(sl.project_name(row), "shop")
            with mock.patch.object(sl, "_combos_now", side_effect=AssertionError("asked the disk again")):
                self.assertEqual(sl.project_name(dict(row, owner="codex@Shop")), "Shop")
            token = "--token " + "abcdef0123456789" * 3
            self.assertIn("***", sl.redact(token))
            self.assertTrue(sl._ONCE.seen)
        self.assertIsNone(sl._ONCE.seen)
        with sl.priorities_lock():                              # the person combines two projects: seen at once
            d = dict(sl.load_priorities()["data"], same_project={"shop": {"into": "Store", "as": "shop"}})
            sl.save_priorities(d)
        self.assertEqual(sl.project_name(row), "Store")


if __name__ == "__main__":
    unittest.main()
