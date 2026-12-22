"""The Recommendations tab (Dec 19, 2026): findings about the person's own projects and agents, ranked by measured
size, each with a ready-to-paste root cause prompt for that project's AI. Each kind shows only past its minimum
count; the prompt carries the measured context and never a full command line or anything sensitive; Studio Lock's
own rule ideas stay in internal_recommendations, off the page. Run: python -m unittest discover tests."""
import datetime
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

T0 = datetime.datetime(2026, 12, 18, 9).astimezone().timestamp()
CAP = {"processor": {"cores": 16}, "memory": {"total_gb": 64.0}}


def iso(t):
    return datetime.datetime.fromtimestamp(t).astimezone().isoformat()


def run(i, minutes, ok=True, project="shop", tool="gradle", context="quiet", signs=(), cmd="shop: ./gradlew test"):
    s = T0 + i * 3600
    return {"project": project, "pname": project, "tool": tool, "cmd_key": cmd, "commit": "abc1234", "start": s,
            "end": s + minutes * 60,
            "minutes": float(minutes), "peak": 2.0, "ok": ok, "signs": set(signs), "context": context}


def released(i, **more):
    r = {"kind": "released", "time": iso(T0 + i * 600), "owner": "codex@shop", "project": "shop", "agent": "codex",
         "job": "gradle test", "type": "test", "outcome": "ok", "held_minutes": 10.0}
    r.update(more)
    return r


def kinds(rows=(), runs=(), rep=(), segs=()):
    return sl.insights_findings(list(rows), list(runs), list(rep), list(segs), CAP)


class Kinds(unittest.TestCase):
    def test_long_runs_that_fail_far_more_often(self):
        runs = [run(i, 8) for i in range(6)] + [run(10 + i, 30, ok=i > 3) for i in range(6)]
        got = kinds(runs=runs)
        self.assertEqual([f["kind"] for f in got], ["long_runs_fail"])
        self.assertIn("splitting", got[0]["guess"])
        self.assertEqual(kinds(runs=[run(i, 8) for i in range(6)] + [run(10 + i, 30) for i in range(6)]), [])
        self.assertEqual(kinds(runs=[run(i, 8) for i in range(6)] + [run(10 + i, 30, ok=False) for i in range(4)]),
                         [])                                          # too few long runs

    def test_the_same_command_again_and_again(self):
        loop = {"cmd_key": "shop: ./gradlew test", "commit": "abc1234", "runs": 6, "passed": 1, "minutes": 60.0,
                "repeat_minutes": 50.0, "last": T0, "project": "shop"}
        got = kinds(rep=[loop])
        self.assertEqual([f["kind"] for f in got], ["same_commit_loop"])
        self.assertIn("loop", got[0]["guess"])
        self.assertEqual(kinds(rep=[dict(loop, runs=4)]), [])

    def test_memory_booked_far_above_use_or_peaks_above_it(self):
        over = [released(i, mem_gb=8.0, peak_mem_gb=1.0) for i in range(5)]
        self.assertEqual([f["kind"] for f in kinds(rows=over)], ["booked_far_above_use"])
        self.assertEqual(kinds(rows=over[:4]), [])
        under = [released(i, mem_gb=2.0, peak_mem_gb=4.0) for i in range(5)]
        self.assertEqual([f["kind"] for f in kinds(rows=under)], ["peaks_above_booking"])
        self.assertEqual(kinds(rows=[released(i, mem_gb=4.0, peak_mem_gb=3.5) for i in range(9)]), [])

    def test_programs_left_running(self):
        left = [{"kind": "leftover", "time": iso(T0 + i), "owner": "codex@shop", "job": "dev server", "pid": 100 + i,
                 "program": "node"} for i in range(2)]
        self.assertEqual([f["kind"] for f in kinds(rows=left)], ["left_running"])
        self.assertEqual(kinds(rows=left[:1]), [])

    def test_tests_that_fail_more_when_busy_or_memory_is_tight(self):
        runs = [run(i, 5, context="quiet") for i in range(6)] + [run(10 + i, 5, ok=i > 2, context="busy")
                                                                  for i in range(6)]
        self.assertEqual([f["kind"] for f in kinds(runs=runs)], ["fails_when_busy"])
        signed = [run(i, 5, ok=False, signs=["memory_pressure"]) for i in range(3)] + [run(9, 5)]
        got = kinds(runs=signed)
        self.assertEqual([f["kind"] for f in got], ["fails_when_busy"])
        self.assertIn("memory pressure 3", " ".join(got[0]["facts"]))
        self.assertEqual(kinds(runs=[run(i, 5, context=("busy", "quiet")[i % 2]) for i in range(12)]), [])

    def test_one_run_is_never_called_1_runs(self):
        runs = [run(i, 5, ok=i > 3, context="quiet", signs=["paging"] if i < 3 else ()) for i in range(6)] + \
            [run(10, 5, ok=False, context="busy", signs=["paging"])]
        got = kinds(runs=runs)
        self.assertEqual([f["kind"] for f in got], ["fails_when_busy"])
        self.assertIn("busy: 1 run, passed 0; while it was quiet: 6 runs, passed 2", got[0]["prompt"])

    def test_many_heavy_jobs_at_once_then_waits(self):
        claims, segs = [], []
        for b in range(2):
            t = T0 + b * 7200
            claims += [{"kind": "claimed", "time": iso(t + k * 60), "owner": "codex@shop", "project": "shop",
                        "job": "build %d" % k, "mem_gb": 8.0} for k in range(3)]
            segs.append((t + 120, t + 720, "memory", {}, ("other", t)))
        self.assertEqual([f["kind"] for f in kinds(rows=claims, segs=segs)], ["heavy_bursts"])
        self.assertEqual(kinds(rows=claims[:3], segs=segs), [])          # one burst only
        self.assertEqual(kinds(rows=claims), [])                         # nobody waited

    def test_time_guesses_far_from_measured(self):
        rows = [released(i, held_minutes=40.0, intake={"minutes": 10}) for i in range(5)]
        got = kinds(rows=rows)
        self.assertEqual([f["kind"] for f in got], ["estimates_off"])
        self.assertIn("4.0 times as long", got[0]["saw"])
        self.assertIn("typical real time: 40 minutes", got[0]["facts"][-1])
        self.assertEqual(kinds(rows=[released(i, held_minutes=12.0, intake={"minutes": 10}) for i in range(9)]), [])

    def test_biggest_first(self):
        rows = [released(i, mem_gb=8.0, peak_mem_gb=1.0) for i in range(5)]
        loop = {"cmd_key": "shop: ./gradlew test", "commit": "abc1234", "runs": 30, "passed": 1, "minutes": 9000.0,
                "repeat_minutes": 8000.0, "last": T0, "project": "shop"}
        got = kinds(rows=rows, rep=[loop])
        self.assertEqual([(f["rank"], f["kind"]) for f in got], [(1, "same_commit_loop"), (2, "booked_far_above_use")])


class Prompt(unittest.TestCase):
    def test_the_prompt_carries_the_measured_context_and_asks_to_check_first(self):
        runs = [run(i, 8) for i in range(6)] + [run(10 + i, 30, ok=i > 3) for i in range(6)]
        runs += [run(12 + i, 30, project="notes", tool="vitest", cmd="notes: npx vitest run") for i in range(2)]
        p = kinds(runs=runs)[0]["prompt"]
        rows = [{"kind": "machine", "time": iso(T0), "cores": 16, "total_memory_mb": 65536}]
        p = sl.insights_findings(rows, runs, [], [], CAP)[0]["prompt"]
        for x in ("What it measured in shop", "Tool: gradle", "Runs under 20 minutes: 6, passed 6", "Runs of 20 "
                  "minutes or more: 6, passed 2", "16 cores, 64 GB memory", "recorded them: ./gradlew test", "Also running at the same time: jobs of other projects",
                  "First check whether this is real", "how sure you are", "smallest safe change",
                  "Don't change Studio Lock or its settings", "not a diagnosis"):
            self.assertIn(x, p)

    def test_never_a_command_line_or_a_secret(self):
        secret = "ghp_" + "Zq7" * 12
        rows = [released(i, mem_gb=8.0, peak_mem_gb=1.0, job="build --token=%s" % secret,
                         command="gradle build --token=%s --password hunter2" % secret) for i in range(5)]
        f = kinds(rows=rows)[0]
        text = f["prompt"] + " ".join(f["facts"]) + f["saw"]
        self.assertNotIn(secret, text)
        self.assertNotIn("hunter2", text)
        self.assertNotIn("--password", text)


class Secrets(unittest.TestCase):
    def test_a_command_key_with_a_token_never_reaches_a_prompt(self):
        token = "gh" + "p_" + "Ab9" * 12
        cmd = "base: pytest --token=%s tests" % token
        runs = [run(i, 8, cmd=cmd) for i in range(6)] + [run(10 + i, 30, ok=i > 3, cmd=cmd) for i in range(6)]
        loop = {"cmd_key": cmd, "commit": "abc1234", "runs": 6, "passed": 1, "minutes": 60.0, "repeat_minutes": 50.0,
                "last": T0, "project": "shop"}
        got = kinds(runs=runs, rep=[loop])
        self.assertEqual(sorted(f["kind"] for f in got), ["long_runs_fail", "same_commit_loop"])
        for f in got:
            self.assertNotIn(token, f["prompt"] + json.dumps(f["facts"]))
            self.assertIn(": pytest --token=", f["prompt"])          # the command, without its folder label
            self.assertNotIn("base:", f["prompt"])


class MergedWho(unittest.TestCase):
    def test_the_merged_cards_names_are_cleaned_too(self):
        token = "gh" + "p_" + "Cd7" * 12
        runs = []
        for k, tool in enumerate(("gradle", "pytest --token=%s" % token)):
            runs += [run(100 * k + i, 5, tool=tool) for i in range(6)]
            runs += [run(100 * k + 10 + i, 30, ok=i > 4, tool=tool) for i in range(6)]
        got = kinds(runs=runs)
        self.assertEqual(len(got), 1)
        self.assertIn("and 1 more group", got[0]["size"])
        self.assertNotIn(token, json.dumps(got))
        self.assertTrue(any(x.startswith("pytest --token=*") for x in got[0]["facts"]))


class Page(unittest.TestCase):
    def test_the_tab_shows_findings_with_a_copy_button_and_never_studio_locks_own_rules(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("function renderRecs()"):page.index("function renderDetails()")]
        self.assertIn("insights.recommendations", js)
        self.assertNotIn("internal_recommendations", page)
        self.assertIn("Copy prompt", js)
        self.assertIn("What we saw", js)
        self.assertIn("Measured size", js)
        self.assertNotIn("Studio Lock's own rules", js)
        self.assertIn("The cause is a suggestion for your AI to check, not a certainty.", page)

    def test_the_insights_keep_both(self):
        from test_v4_measure import fixture
        rows, hours = fixture()
        doc = sl.insights_compute(rows, hours, 2, datetime.datetime(2026, 12, 18, 18).astimezone())
        self.assertIsInstance(doc["recommendations"], list)
        self.assertTrue(doc["internal_recommendations"])
        self.assertTrue(all("change" in x for x in doc["internal_recommendations"]))


if __name__ == "__main__":
    unittest.main()
