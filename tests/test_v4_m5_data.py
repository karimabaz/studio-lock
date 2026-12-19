"""Studio Lock 4, milestone 5 part C: the numbers the history keeps for the Studio PC data week (schema, project,
room at decision time, predictions, guard effect, overrides, the machine row, agent and via). Small numbers only; old
rows without them stay readable. Run: python -m unittest discover tests."""
import json
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402,F401


class Rows(Base):
    def rows(self, kind=None):
        p = os.path.join(self.home, "history.jsonl")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            out = [json.loads(x) for x in f]
        return [r for r in out if kind is None or r["kind"] == kind]

    def project(self):
        d = os.path.join(self.home, "proj", "sub")
        os.makedirs(d)
        os.makedirs(os.path.join(self.home, "proj", ".git"))
        return d

    def test_every_row_carries_a_schema(self):
        self.cli("claim", "--owner", "claude@app", "--job", "x", "--minutes", "5", "--pid", str(os.getpid()))
        self.assertTrue(self.rows())
        self.assertTrue(all(r.get("schema") == 1 for r in self.rows()))

    def test_a_claim_and_its_release_carry_project_agent_and_via(self):
        self.cwd = self.project()
        self.cli("claim", "--owner", "claude@app", "--job", "x", "--minutes", "5", "--pid", str(os.getpid()))
        self.cli("release", "--owner", "claude@app")
        c, r = self.rows("claimed")[0], self.rows("released")[0]
        for row in (c, r):
            self.assertEqual((row["project"], row["agent"]), ("proj", "claude"))
        self.assertEqual((c["via"], r["via"]), ("claim", "claim"))
        self.assertTrue(c["wait_id"].startswith("w"))
        self.assertEqual(c["wait_id"], r["wait_id"])
        self.assertIn("avail_mb", c)
        self.assertIn("queue_depth", c)
        self.assertNotIn("ask_mb", c)                                    # the ask is for busy rows

    def test_a_folder_without_git_is_named_by_itself_never_by_a_path(self):
        d = os.path.join(self.home, "loose")
        os.makedirs(d)
        self.assertEqual(sl.project_of(d), "loose")

    def test_a_busy_row_says_what_room_there_was_and_what_was_asked(self):
        self.board(holds=[self.hold(0.5, owner="keeper", cost_source="given")])   # not alone (S1)
        code, out = self.cli("claim", "--owner", "a", "--job", "big", "--minutes", "5", "--mem", "60",
                             "--pid", str(os.getpid()))
        busy = self.rows("busy")[0]
        self.assertEqual(code, 75, out)
        self.assertEqual(busy["ask_mb"], int(57.6 * 1024))    # the ask, capped to the memory less its floor
        self.assertEqual(busy["avail_mb"], 40 * 1024)
        self.assertEqual(busy["queue_depth"], 0)
        self.assertIn("cores_free", busy)
        self.assertTrue(busy["wait_id"])
        self.assertEqual(busy["schema"], 1)

    def test_the_wait_id_stays_the_same_across_tries_and_into_the_claim(self):
        self.board(holds=[self.hold(47)])
        for _ in range(2):
            self.cli("claim", "--owner", "a", "--job", "j", "--minutes", "5", "--mem", "8", "--pid", str(os.getpid()))
        ids = {r["wait_id"] for r in self.rows("busy")}
        self.assertEqual(len(ids), 1)
        self.board(queue=self.read_board()["queue"])                       # the big job ends; the line stays
        self.cli("claim", "--owner", "a", "--job", "j", "--minutes", "5", "--mem", "8", "--pid", str(os.getpid()))
        self.assertEqual(self.rows("claimed")[-1]["wait_id"], ids.pop())

    def test_a_ticket_row_has_its_id_as_wait_id_and_the_origin(self):
        self.board(holds=[self.hold(47)])
        job = self.py("pass")
        code, out = self.cli("run", "--ticket", "--owner", "a", "--job", "tj", "--minutes", "1", "--mem", "4",
                             "--", *job)
        t = self.rows("ticket")[0]
        self.assertEqual((t["wait_id"], t["via"], t["schema"]), (self.ticket_id(out), "ticket", 1))
        self.assertIn("project", t)

    def test_plan_note_gives_a_predicted_wait_on_the_room_numbers(self):
        b = {"queue": [1, 2], "holds": []}
        sl.PLAN_NOTE["wait"] = 12.34
        try:
            f = sl.room_snapshot(b, {"avail_gb": 2, "commit_free_gb": 3, "gpu": 40}, 10, {"mem_gb": 1, "cpu": 2}, "w1")
        finally:
            sl.PLAN_NOTE["wait"] = None
        self.assertEqual((f["avail_mb"], f["commit_free_mb"], f["queue_depth"], f["gpu_free"], f["cores_free"]),
                         (2048, 3072, 2, 60, 10))
        self.assertEqual(f["predicted_wait_minutes"], 12.3)

    def test_the_machine_row_is_once_a_day_and_on_change(self):
        self.in_home()
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        with mock.patch.object(sl, "gpu_cards", return_value={"cards": [{"name": "Card", "total_gb": 8}]}):
            sl.log_machine_row(cfg)
            sl.log_machine_row(cfg)
            self.assertEqual(len(self.rows("machine")), 1)
            m = self.rows("machine")[0]
            self.assertEqual((m["gpu_model"], m["gpu_vram_mb"], len(m["host_id"])), ("Card", 8192, 32))
            self.assertNotIn(sl.socket.gethostname(), m["host_id"])
            with mock.patch.object(sl, "_mem", return_value=(128.0, 100.0)):
                sl.log_machine_row(cfg)
            self.assertEqual(len(self.rows("machine")), 2)

    def test_down_and_up_say_who_and_what_it_touched(self):
        self.board(holds=[self.hold(5, resources=["phone"], id="h1")])
        self.cli("down", "phone", "--why", "cable")
        self.cli("up", "phone")
        d, u = self.rows("down")[0], self.rows("up")[0]
        self.assertIn(d["by"], ("person", "agent"))
        self.assertEqual(d["affected"], ["h1"])
        self.assertEqual(u["by"], d["by"])

    def test_a_guard_row_has_memory_numbers(self):
        self.in_home()
        mb, pressure = sl.avail_mb()
        self.assertTrue(mb is None or mb > 0)

    def test_agent_is_not_guessed_from_the_logging_process_for_another_owner(self):
        with mock.patch.dict(os.environ, {"CLAUDECODE": "1", "CLAUDE_CODE_SESSION_ID": "s1"}):
            self.assertIsNone(sl.agent_of("plainowner"))
            self.assertEqual(sl.agent_of("plainowner", own=True), "claude")
            self.assertEqual(sl.agent_of("codex@app"), "codex")

    def test_a_reader_takes_old_rows(self):
        old = [{"time": sl.iso(), "kind": "released", "owner": "a", "job": "x", "held_minutes": 3, "outcome": "ok"}]
        w = sl._week(7, old)
        self.assertEqual(w["owners"]["a"]["jobs"], 1)
        self.assertEqual(sl.metrics_compute(old)["combined"]["jobs"], 1)


if __name__ == "__main__":
    unittest.main()
