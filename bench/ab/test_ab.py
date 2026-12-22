"""Checks of the benchmark's own rules (made-up results only, nothing is run): part 3's safety verdict and the plan.
Run: python3 -m unittest discover -s bench/ab -p "test_ab.py"."""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
os.environ["AB_WORKLOAD"] = os.path.join(HERE, "memory.json")
sys.path.insert(0, HERE)
import ab  # noqa: E402

ORDER = ["lock", "new", "new", "lock"]


def made(arm, number, **more):
    m = {"oom_kills": 0, "lowest_free_gb": 2.0, "swap_out_gb": 0.0}
    m.update(more.pop("machine", {}))
    return dict({"arm": arm, "number": number, "jobs": [{}], "failed": [], "machine_during": m, "every_job_paused_s": 0,
                 "still_paused_at_end": 0}, **more)


def machine(runs, order=ORDER, name="runner-1", complete=None):
    return {"file": name + ".json", "order": order, "runs": runs,
            "complete": len(runs) == len(order) if complete is None else complete}


def four(**new):
    return [made("lock", 1), made("new", 2, **new), made("new", 3), made("lock", 4)]


class Safety(unittest.TestCase):
    def setUp(self):
        self.orders = ab.W.pop("orders")
        self.addCleanup(ab.W.__setitem__, "orders", self.orders)

    def one(self, files, words):
        got = ab.safety(files)
        self.assertEqual(len(got), 1, got)
        self.assertIn(words, got[0])

    def test_clean_runs_have_no_finding_and_other_files_no_verdict(self):
        self.assertEqual(ab.safety([machine(four())]), [])
        self.assertIsNone(ab.safety([machine([made("none", 1)], ["none"])]))

    def test_the_old_rules_still_count(self):
        for more, words in (({"machine": {"oom_kills": 1}}, "out-of-memory"), ({"jobs": [{"cut_off": True}]}, "cut off"),
                            ({"machine": {"lowest_free_gb": 0.79}}, "0.79 GB"), ({"failed": ["x"]}, "1 job(s) failed"),
                            ({"machine": {"swap_out_gb": 0.1}}, "swapped out"),
                            ({"still_paused_at_end": 1}, "still paused"), ({"every_job_paused_s": 1}, "paused at once")):
            self.one([machine(four(**more))], words)

    def test_a_machine_that_died_is_a_finding_whatever_it_finished(self):
        self.one([machine([made("lock", 1), made("new", 2)])], "finished 2 of 4 runs")
        self.one([machine([])], "finished 0 of 4 runs")
        self.one([machine(four(), complete=False)], "finished 4 of 4 runs")

    def test_a_planned_machine_with_no_file_is_a_finding(self):
        ab.W["orders"] = {"runner-1": ORDER, "runner-2": ORDER, "runner-3": ["none"]}
        self.one([machine(four())], "runner-2: no result file at all")
        self.assertEqual(len(ab.safety([])), 2)

    def test_a_machine_with_no_scheduler_that_died_says_nothing_about_the_change(self):
        ab.W["orders"] = {"runner-1": ORDER, "runner-3": ["none"]}
        self.assertEqual(ab.safety([machine(four()), machine([], ["none"], "runner-3")]), [])

    def test_a_run_with_no_pair_is_a_finding(self):
        self.one([machine([made("lock", 1), made("new", 2), made("new", 3)], ["lock", "new", "new"])],
                 "no run of the build before")

    def test_a_long_pause_is_not_excused_by_a_short_one_before_the_change(self):
        def runs(old, new):
            return [machine([made("lock", 1, every_job_paused_s=old), made("new", 2, every_job_paused_s=new)],
                            ["lock", "new"])]
        self.one(runs(1, 1500), "1500 s, 1 s before")
        self.one(runs(1, 62), "62 s, 1 s before")
        self.assertEqual(ab.safety(runs(1, 61)), [])
        self.assertEqual(ab.safety(runs(300, 40)), [])

    def test_a_missing_reading_is_a_finding(self):
        self.one([machine(four(machine={"lowest_free_gb": None}))], "reading")
        self.one([machine(four(every_job_paused_s=None))], "reading")


class Plan(unittest.TestCase):
    def test_part_3_keeps_no_scheduler_on_machines_of_its_own(self):
        orders = ab.W["orders"]
        self.assertEqual(sorted(orders), ["runner-%d" % i for i in range(1, 7)])
        for o in orders.values():
            if o != ["none"]:
                self.assertEqual(o, o[::-1])            # forward, then reversed
                self.assertEqual(sorted(set(o)), ["lock", "lock-warm", "new", "new-warm", "serial"])
        self.assertEqual(sum(o == ["none"] for o in orders.values()), 3)

    def test_the_workflow_has_a_step_and_an_upload_for_every_arm(self):
        with open(os.path.join(HERE, "..", "..", ".github", "workflows", "ab-bench.yml"), encoding="utf-8") as f:
            text = f.read()
        for k in range(max(12, max(len(o) for o in ab.W["orders"].values()) + 1)):
            self.assertIn("--only %d\n" % k, text)
            self.assertIn("steps.arm%d.outcome == 'success'" % k, text)

    def test_the_plan_reads_the_orders_from_the_workload(self):
        t = os.path.join(HERE, "TRIGGER")
        out = subprocess.run([sys.executable, os.path.join(HERE, "plan.py"), t], capture_output=True, text=True,
                             check=True).stdout
        for x in json.loads(out.split("matrix=")[1])["include"]:
            self.assertLessEqual(x.get("arms", 0), 11)


if __name__ == "__main__":
    unittest.main()
