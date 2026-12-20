"""One project under one name (coordinator's real-data check, Dec 20, 2026): names that differ only in letter case,
spaces or punctuation ("Doors of Time", "doors-of-time") are one project everywhere, shown under the spelling seen
most often; a card's commands and job names never carry another project-looking folder label ("lumin core:" on a
"Lumin Literacy Core" card). Made-up names only. Run: python -m unittest discover tests."""
import json
import os
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_reorder_click import Click, sl, ago  # noqa: E402
from test_v4_projects_combined import CAP, rel, run  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"


class Key(unittest.TestCase):
    def test_case_spaces_and_punctuation_make_no_new_project(self):
        keys = {sl.project_key(n) for n in ("Doors of Time", "doors-of-time", "doors_of_time", " DOORS  of time! ",
                                            "Doors.Of.Time")}
        self.assertEqual(keys, {"doorsoftime"})
        self.assertNotEqual(sl.project_key("Doors of Time"), sl.project_key("Doors of Time 2"))
        self.assertNotEqual(sl.project_key("Pals"), sl.project_key("Pals: The Race"))   # really different names
        self.assertTrue(sl.project_key("---"))                                           # never an empty key

    def test_the_most_common_spelling_is_shown(self):
        got = sl.project_spellings(["doors-of-time", "Doors of Time", "Doors of Time", "doors-of-time",
                                    "Doors of Time", None, "Kit"])
        self.assertEqual(got, {"doorsoftime": "Doors of Time", "kit": "Kit"})
        self.assertEqual(sl.project_spellings(["a-b", "A B"])["ab"], "A B")             # a tie: the one seen last

    def test_combinations_kept_before_this_change_still_apply(self):
        old = {"same_project": {"pals: the race": {"into": "Pals", "as": "Pals: The Race"}}}   # the old key's form
        combos = sl._combos_of(old)
        self.assertEqual(sl.project_name({"owner": "codex@race", "project": "Pals - The Race"}, combos), "Pals")


class Findings(unittest.TestCase):
    def setUp(self):
        sl._COMBOS.clear()
        self.addCleanup(sl._COMBOS.clear)

    def test_one_card_under_the_most_common_spelling(self):
        rows = [rel(i, "doors-of-time") for i in range(3)] + \
            [rel(10 + i, "claude@doors", "Doors of Time") for i in range(5)]
        got = sl.insights_findings(rows, [], [], [], CAP)
        self.assertEqual([f["project"] for f in got], ["Doors of Time"])
        self.assertIn("8 of 8 runs", got[0]["saw"])
        self.assertNotIn("doors-of-time", json.dumps(got))

    def test_commands_carry_no_folder_label(self):
        name, cmd = "Lumin Literacy Core", "lumin core: npm test"
        runs = [run(i, name, 5, cmd=cmd) for i in range(6)] + [run(10 + i, name, 30, ok=i > 4, cmd=cmd)
                                                               for i in range(6)]
        loop = {"cmd_key": cmd, "commit": "abc1234", "runs": 6, "passed": 1, "minutes": 60.0, "repeat_minutes": 50.0,
                "last": runs[-1]["end"], "project": name}
        got = sl.insights_findings([], runs, [loop], [], CAP)
        self.assertEqual({f["project"] for f in got}, {name})
        self.assertEqual(len(got), 2)
        for f in got:
            self.assertNotIn("lumin core", f["prompt"].lower())
            self.assertIn("npm test", f["prompt"])

    def test_job_names_carry_no_folder_label(self):
        r = {"project": os.path.join("work", "lumin core"), "owner": "claude@lumin core", "cmd_key": "lumin core: x"}
        self.assertEqual(sl._no_folder_label("lumin core: npm test", r), "npm test")
        self.assertEqual(sl._no_folder_label("verify: WO-8", r), "verify: WO-8")          # a name of its own stays
        self.assertEqual(sl._no_folder_label("lumin core: npm test"), "npm test")          # a command's own label
        rows = [rel(i, "claude@lumin core", job="lumin core: npm run build") for i in range(6)]
        got = sl.insights_findings(rows, [], [], [], CAP)
        self.assertEqual(len(got), 1)
        self.assertIn("Jobs: npm run build", got[0]["prompt"])


class Lists(Click):
    def history(self, rows):
        with open(os.path.join(self.home, "history.jsonl"), "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")
        sl._DASH_ROWS.clear()
        sl._COMBOS.clear()

    def test_priorities_and_history_list_one_name(self):
        rows = [{"kind": "released", "time": ago(900 - i), "owner": "doors-of-time", "job": "build", "type": "build",
                 "held_minutes": 3, "outcome": "ok"} for i in range(2)]
        rows += [{"kind": "released", "time": ago(600 - i), "owner": "claude@doors", "project": "Doors of Time",
                  "job": "build", "type": "build", "held_minutes": 3, "outcome": "ok"} for i in range(4)]
        rows.append({"kind": "released", "time": ago(10), "owner": "doors-of-time", "job": "build", "type": "build",
                     "held_minutes": 3, "outcome": "ok"})                    # the newest uses the rarer spelling
        self.history(rows)
        self.assertEqual([n for n, _ in sl.recent_projects()], ["Doors of Time"])
        log = sl.dashboard_log(days=7)
        self.assertEqual(log["projects"], ["Doors of Time"])
        self.assertEqual(sl.dashboard_log(days=7, project="doors-of-time")["total"], 7)
        self.assertEqual([p["project"] for p in sl.dashboard_details(7)["booked"]], ["Doors of Time"])


if __name__ == "__main__":
    unittest.main()
