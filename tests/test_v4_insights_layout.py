"""Insights reads at a glance and fits the window (Dec 19, 2026): the measured cards flow in independent columns (no
holes beside a tall card), tables scroll inside their card instead of widening the page, run size is a table, and the
AI Intake Form card counts every run that carried an AI's form, with rows shaped like the ones real history holds.
Run: python -m unittest discover tests."""
import datetime
import json
import os
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


def released(i, **more):
    t = datetime.datetime(2026, 12, 19, 9).astimezone() + datetime.timedelta(minutes=7 * i)
    r = {"kind": "released", "time": t.isoformat(), "owner": "antigravity@schoolhub", "agent": "antigravity",
         "job": "gradle test", "type": "test", "mem_gb": 6.0, "peak_mem_gb": 2.5, "outcome": "ok"}
    r.update(more)
    return r


class Intake(unittest.TestCase):
    def test_runs_shaped_like_real_history_are_counted(self):
        rows = [released(i, held_minutes=10.0, intake={"minutes": 8, "gpu_mem_gb": 0},
                         intake_est={"minutes": 9, "gb": 3.0, "layers": {"similar": 2.8}}) for i in range(5)]
        rows += [released(10 + i, wall_seconds=600, intake={"minutes": 5, "gpu_mem_gb": 0}) for i in range(3)]
        rows += [released(20, intake={"gpu_mem_gb": 0})]                  # a form with nothing to compare
        it = sl.insights_intake(rows)
        a = it["estimate_accuracy"]["by_agent"]["antigravity"]
        self.assertEqual(a["minutes_claims"], 8)                          # wall clock counts where held is missing
        self.assertEqual(it["runs_with_form"], 9)
        self.assertEqual(it["runs_with_estimate"], 5)
        self.assertIn("similar", it["estimate_accuracy"]["by_layer"])

    def test_graphics_memory_claims(self):
        rows = [released(i, held_minutes=4.0, peak_gpu_mb=3072, intake={"gpu_mem_gb": 4}) for i in range(3)]
        a = sl.insights_intake(rows)["estimate_accuracy"]["by_agent"]["antigravity"]
        self.assertEqual((a["gpu_claims"], a["gpu_actual_to_claimed"]), (3, 0.75))

    def test_the_card_never_says_nothing_when_forms_exist(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("function intakeCard(it)"):page.index("/* booked but unused */")]
        self.assertIn("it.runs_with_form", js)
        self.assertIn("by_layer", js)


class Layout(unittest.TestCase):
    def test_cards_flow_with_the_window(self):
        page = sl.DASHBOARD_HTML
        self.assertIn(".ins.flow { display: block; columns: 3 360px;", page)
        self.assertIn("break-inside: avoid", page)
        self.assertIn("column-span: all", page)
        self.assertIn('el("div", "ins flow")', page)
        self.assertIn(".tabwrap { overflow-x: auto;", page)
        self.assertIn("max-width: 1680px", page)
        self.assertIn("repeat(auto-fit, minmax(min(100%,", page)

    def test_columns_end_level(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("function flowSplit(h, n)"):page.index("let packT = 0;")]
        for x in ("Math.min(3,", "(360 + gap)", "bestSpread", "flow-col", 'classList.contains("wide")'):
            self.assertIn(x, js)
        self.assertIn('addEventListener("resize"', page)
        self.assertIn(".ins.flow > .flow-cols { display: flex;", page)    # the columns sit side by side

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_cards_keep_reading_order_where_the_columns_still_end_level(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("function flowSplit(h, n)"):page.index("function packFlow(grid)")]
        cases = [([300, 300, 300, 300], 2), ([300, 250, 280, 270, 260, 290], 3), ([800, 100, 100, 100, 100, 100], 2),
                 ([400, 120, 380, 90, 300, 110, 250], 3), ([900, 900, 100, 100], 2)]
        out = subprocess.run(["node", "-e", js + "\nconsole.log(JSON.stringify(%s.map(([h, n]) => flowSplit(h, n))))"
                              % json.dumps(cases)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout)
        for (h, n), pick in zip(cases, got):
            sums = [sum(x for x, c in zip(h, pick) if c == k) for k in range(n)]
            self.assertLessEqual(max(sums) - min(sums), max(60, self.most_level(h, n) + 0.5), (h, pick))
        self.assertEqual(got[0], [0, 0, 1, 1])                         # down the first column, then the next
        self.assertEqual(got[2], [0, 1, 1, 1, 1, 1])
        self.assertEqual(got[1], sorted(got[1]))                       # in order where it stays level
        self.assertNotEqual(got[4], sorted(got[4]))                    # not when that would leave a big gap

    @unittest.skipUnless(shutil.which("node"), "needs node")
    def test_one_column_fewer_where_a_tall_card_would_leave_a_hole_and_never_another_order(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("function flowSplit(h, n)"):page.index("let packT = 0;")]
        # Cards as measured at 1280 wide: [height in 3 columns, height in 2]. A stand-in for the page's elements.
        stub = """
const classes = () => { const s = new Set(); return { add: (x) => s.add(x), remove: (x) => s.delete(x), contains: (x) => s.has(x) }; };
let count = 0;
const node = (name) => { const e = { name, dataset: {}, classList: classes(), children: [],
  append(...x) { for (const c of x) { if (c.up) c.up.children = c.up.children.filter((y) => y !== c); c.up = e; e.children.push(c); } },
  replaceChildren(...x) { for (const c of e.children) c.up = null; e.children = []; if (name === "row") count = x.length; e.append(...x); } }; return e; };
const el = (tag, cls) => node(cls === "flow-cols" ? "row" : "col");
const getComputedStyle = () => ({ columnGap: "22px" });
const run = (hs, width) => { const grid = node("grid"); grid.clientWidth = width;
  const cards = hs.map((h, i) => { const c = node(i); Object.defineProperty(c, "offsetHeight", { get: () => h[count === 3 ? 0 : 1] }); return c; });
  grid.append(...cards); grid.querySelectorAll = () => { const out = []; const walk = (e) => { for (const c of e.children) typeof c.name === "number" ? out.push(c) : walk(c); }; walk(grid); return out; };
  const shape = () => (grid.children[0].children || []).map((c) => c.children.map((x) => x.name));
  packFlow(grid); const one = shape(); packFlow(grid); return [one, shape()]; };
"""
        cases = [([[234, 234], [460, 330], [560, 487], [480, 349], [850, 727]], 1240),      # a tall table: 2 columns
                 ([[300, 250], [300, 250], [300, 250]], 1240),                               # level as it is: 3
                 ([[300, 290], [320, 300], [400, 900]], 1240)]                                # 2 wouldn't be better: 3
        out = subprocess.run(["node", "-e", js + stub + "console.log(JSON.stringify(%s.map(([h, w]) => run(h, w))))" %
                              json.dumps(cases)], capture_output=True, text=True, timeout=60)
        self.assertEqual(out.returncode, 0, out.stderr)
        got = json.loads(out.stdout)
        self.assertEqual(got[0][0], [[0, 1, 2], [3, 4]])                 # and in reading order
        self.assertEqual([len(x[0]) for x in got], [2, 3, 3])
        for first, again in got:
            self.assertEqual(first, again)                               # a resize never shuffles them

    @staticmethod
    def most_level(h, n):
        import itertools
        return min(max(s) - min(s) for p in itertools.product(range(n), repeat=len(h))
                   for s in [[sum(x for x, c in zip(h, p) if c == k) for k in range(n)]])

    def test_run_size_is_a_table_with_the_long_words_folded_away(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("/* run size: information only */"):page.index("/* the AI Intake Form */")]
        self.assertIn('"ho-tab rs-tab"', js)
        self.assertIn('el("details", "more")', js)
        self.assertNotIn('el("td", null, g.sweet_spot.length.text)', js)
        self.assertNotIn("Agents: studio_lock insights --run-size.", js)


if __name__ == "__main__":
    unittest.main()
