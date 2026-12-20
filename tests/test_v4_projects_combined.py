"""One project, one name (Dec 19, 2026): findings group by project_name, a card is about one project only and never
names another's commands, at most one card per project and kind, the prompt's machine line comes only from what was
read, plain wording, and the person's "Same project as..." combinations (signed, set only with their Yes) used by
priorities, Insights, Recommendations and History. Made-up names only. Run: python -m unittest discover tests."""
import datetime
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_reorder_click import Click, sl, ago  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

T0 = datetime.datetime(2026, 12, 18, 9).astimezone().timestamp()
CAP = {"processor": {"cores": 2}, "memory": {"total_gb": None}, "hours_sampled": 0}


def iso(t):
    return datetime.datetime.fromtimestamp(t).astimezone().isoformat()


def rel(i, owner, project=None, **more):
    r = {"kind": "released", "time": iso(T0 + i * 600), "owner": owner, "job": "build", "type": "build",
         "outcome": "ok", "held_minutes": 10.0, "mem_gb": 8.0, "peak_mem_gb": 1.0}
    if project is not None:
        r["project"] = project
    r.update(more)
    return r


def run(i, pname, minutes, ok=True, cmd=None, tool="pytest"):
    s = T0 + i * 3600
    return {"project": pname or "unknown", "pname": pname, "tool": tool, "cmd_key": cmd or "%s: pytest" % pname,
            "commit": "abc1234", "start": s, "end": s + minutes * 60, "minutes": float(minutes), "peak": 1.0,
            "ok": ok, "signs": set(), "context": "quiet"}


class Grouping(unittest.TestCase):
    def setUp(self):
        sl._COMBOS.clear()
        self.addCleanup(sl._COMBOS.clear)

    def find(self, rows=(), runs=(), rep=()):
        return sl.insights_findings(list(rows), list(runs), list(rep), [], CAP)

    def test_names_differing_by_case_or_spelling_are_one_project(self):
        rows = [rel(i, "antigravity@lumin-kit", "Lumin Kit") for i in range(3)] + \
            [rel(10 + i, "claude@lumin-kit", "lumin kit") for i in range(3)]
        got = self.find(rows)
        self.assertEqual(len(got), 1)
        self.assertEqual(sl.project_key(got[0]["project"]), "luminkit")
        self.assertIn("6 of 6 runs", got[0]["saw"])

    def test_unknown_projects_never_reach_the_page_and_a_prompt_names_one_project(self):
        runs = [run(i, None, 30, ok=False, cmd="pals: python -I gate.py") for i in range(6)] + \
            [run(10 + i, None, 5, cmd="kit: node fx.js") for i in range(6)]
        self.assertEqual(self.find(runs=runs), [])
        mixed = {"cmd_key": "x", "commit": "abc1234", "runs": 9, "passed": 1, "minutes": 90.0, "repeat_minutes": 80.0,
                 "last": T0, "project": None}
        self.assertEqual(self.find(rep=[mixed]), [])
        runs = [run(i, "Pals", 5, cmd="pals: python -I gate.py") for i in range(6)] + \
            [run(10 + i, "Pals", 30, ok=i > 4, cmd="pals: python -I gate.py") for i in range(6)] + \
            [run(10 + i, "Kit", 30, cmd="kit: node fx.js") for i in range(6)]
        got = self.find(runs=runs)
        text = json.dumps(got)
        self.assertEqual([f["project"] for f in got], ["Pals"])
        self.assertNotIn("kit", text.lower())
        self.assertIn("jobs of other projects", got[0]["prompt"])

    def test_one_card_per_project_and_kind(self):
        runs = []
        for k, tool in enumerate(("pytest", "gradle")):
            runs += [run(100 * k + i, "Pals", 5, tool=tool) for i in range(6)]
            runs += [run(100 * k + 10 + i, "Pals", 30, ok=i > 4, tool=tool) for i in range(6)]
        got = self.find(runs=runs)
        self.assertEqual(len(got), 1)
        self.assertIn("and 1 more group", got[0]["size"])
        self.assertEqual(got[0]["who"], "gradle, pytest")

    def test_the_machine_line_comes_only_from_readings(self):
        rows = [rel(i, "a@kit", "Kit") for i in range(5)]
        p = self.find(rows)[0]["prompt"]
        self.assertNotIn("; this computer", p)
        self.assertNotIn("?", p.split("Please:")[0])
        rows.append({"kind": "machine", "time": iso(T0), "cores": 12, "total_memory_mb": 32768})
        self.assertIn("this computer: 12 cores, 32 GB memory", self.find(rows)[0]["prompt"])

    def test_plain_wording(self):
        self.assertEqual((sl._dur(0.5), sl._dur(1.0), sl._dur(1.4), sl._dur(7), sl._dur(180)),
                         ("30 seconds", "1 minute", "1 minute", "7 minutes", "3.0 hours"))
        runs = [run(i, "Pals", 5) for i in range(6)] + [run(10 + i, "Pals", 30, ok=i > 4) for i in range(6)]
        self.assertTrue(self.find(runs=runs)[0]["saw"].startswith("Runs of 20 minutes or more in Pals"))


class Combine(Click):
    def history(self, rows):
        with open(os.path.join(self.home, "history.jsonl"), "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        sl._DASH_ROWS.clear()

    def seed(self):
        rows = []
        for i, (owner, project) in enumerate((("claude@pals", "Pals"), ("codex@race", "Pals: The Race"),
                                               ("antigravity@other", "Other"))):
            rows.append(dict({"kind": "released", "time": ago(600 + i), "owner": owner, "job": "build",
                              "type": "build", "held_minutes": 3, "outcome": "ok", "project": project}))
        self.history(rows)
        sl._COMBOS.clear()

    def grant(self):
        mine = self.session()
        self.box(say=True)
        self.assertEqual(self.ask(mine)[0], 200)
        return mine

    def names(self):
        return [p["name"] for p in self.call("/api/projects")[1]["projects"]]

    def test_combining_needs_the_persons_yes_and_is_used_everywhere(self):
        self.seed()
        self.assertEqual(sorted(self.names()), ["Other", "Pals", "Pals: The Race"])
        mine = self.session()
        body = {"project": "Pals: The Race", "same_as": "Pals"}
        self.assertEqual(self.call("/api/projects", body, mine)[0], 403)         # an agent's page key alone
        mine = self.grant()
        self.assertEqual(self.call("/api/projects", {"project": "Pals: The Race", "level": "high"}, mine)[0], 200)
        code, got = self.call("/api/projects", body, mine)
        self.assertEqual(code, 200, got)
        projects = self.call("/api/projects")[1]["projects"]
        pals = next(p for p in projects if p["name"] == "Pals")
        self.assertEqual((sorted(p["name"] for p in projects), pals["covers"], pals["level"]),
                         (["Other", "Pals"], ["Pals: The Race"], "high"))          # its level moved over
        self.assertEqual(sl.project_name({"owner": "codex@race", "project": "Pals: The Race"}), "Pals")
        self.assertEqual(sl.level_of({"owner": "codex@race", "project": "pals: the race"}, sl.load_priorities())[0],
                         "high")
        log = sl.dashboard_log(days=7)
        self.assertEqual(sorted(log["projects"]), ["Other", "Pals"])
        self.assertEqual(len(sl.dashboard_log(days=7, project="pals")["rows"]), 2)
        self.assertTrue(any("counts as Pals" in a.get("what", "") and a.get("by") == "the person"
                            for a in self.lines("audit.jsonl")))
        code, got = self.call("/api/projects", {"project": "Pals", "separate": "Pals: The Race"}, mine)
        self.assertEqual(code, 200, got)
        self.assertEqual(sorted(self.names()), ["Other", "Pals", "Pals: The Race"])

    def test_chains_end_on_the_last_name_and_the_broken_glass_refuses(self):
        self.seed()
        mine = self.grant()
        with mock.patch.object(sl, "lockdown", lambda: True):
            self.assertEqual(self.call("/api/projects", {"project": "Other", "same_as": "Pals"}, mine)[0], 409)
        self.assertEqual(sl.project_combos(), {})
        for a, b in (("Other", "Pals: The Race"), ("Pals: The Race", "Pals")):     # A into B, then B into C
            code, got = self.call("/api/projects", {"project": a, "same_as": b}, mine)
            self.assertEqual(code, 200, got)
        sl._COMBOS.clear()
        self.assertEqual(sl.project_name({"owner": "antigravity@other", "project": "Other"}), "Pals")
        self.assertEqual(sorted(self.names()), ["Pals"])
        loop = {"a": "B", "b": "A"}                                               # never round a loop
        self.assertIn(sl.combo_end(loop, "A"), ("A", "B"))
        self.assertEqual(sl.combo_end({"x": "Y", "y": "Z"}, "x"), "Z")

    def test_two_levels_for_one_project_resolve_the_same_way_everywhere(self):
        self.seed()
        d = sl.load_priorities()["data"]
        d["projects"] = {"Pals: The Race": "high", "pals the race": "low"}     # an older file: two keys, now one
        sl.save_priorities(d)
        sl._COMBOS.clear()
        row = {"owner": "codex@race", "project": "Pals: The Race"}
        self.assertEqual(sl.project_level(row, sl.load_priorities()["data"]), ("Pals: The Race", "high"))
        shown = dict(sl.recent_projects())
        self.assertEqual(shown["Pals: The Race"], "high")
        self.assertEqual(sl.level_of(dict(row, project="pals-the-race"), sl.load_priorities())[0], "high")

    def test_a_level_moves_to_the_end_of_a_chain(self):
        self.seed()
        d = sl.load_priorities()["data"]
        d["projects"] = {"Pals: The Race": "high", "Other": "urgent"}
        d["same_project"] = {sl.project_key("Pals: The Race"): {"into": "Pals", "as": "Pals: The Race"}}
        sl.save_priorities(d)
        sl._COMBOS.clear()
        code, got = sl.dashboard_project_combine({"project": "Other", "same_as": "Pals: The Race"})
        self.assertEqual(code, 200, got)
        d = sl.load_priorities()["data"]
        self.assertEqual(d["same_project"][sl.project_key("Other")]["into"], "Pals")     # the chain's end
        self.assertEqual(d["projects"].get("Pals"), "urgent")                            # Pals had none: it moves

    def test_an_agent_cant_add_a_combination_by_editing_the_file(self):
        self.seed()
        p = sl.person_path("priorities.json")
        sl.write_json(p, {"data": {"same_project": {"other": {"into": "Pals", "as": "Other"}}}, "sig": "0" * 64})
        sl._COMBOS.clear()
        self.assertEqual(sl.project_name({"owner": "antigravity@other", "project": "Other"}), "Other")

    def test_nothing_is_combined_until_the_person_does_it(self):
        self.seed()
        self.assertEqual(sl.project_combos(), {})
        self.assertTrue(all(not p["covers"] for p in self.call("/api/projects")[1]["projects"]))


class PageBits(unittest.TestCase):
    def test_the_tab_shows_the_biggest_eight_a_show_all_and_a_project_filter(self):
        page = sl.DASHBOARD_HTML
        js = page[page.index("let recAll = false"):page.index("function renderDetails()")]
        for x in ("SHOWN = 8", "Show all", "rec-project", "Math.min(SHOWN, all.length)"):
            self.assertIn(x, js)
        self.assertIn("Same project as...", page)
        self.assertIn("Also counts: ", page)


if __name__ == "__main__":
    unittest.main()
