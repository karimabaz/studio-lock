"""Studio Lock 4: the AI Intake Form (design approved Dec 17, 2026). The fields (all optional, never a reason to
refuse), the layered estimates and their blend, the claim floor, model-file sizes (sizes only), trust up and down,
the whole-project hold and its 30-minute bound, nothing waiting forever, --flex, --pausable no, the person's pinned
size, the insights, and the study rule: with intake_routing off nothing about admission or order changes, and what
the routing would have done is written down.
Run: python -m unittest discover tests. Each test uses a throwaway folder."""
import datetime
import json
import os
import socket
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl, ago, SCRIPT  # noqa: E402

ROOT = os.path.abspath(os.path.join(HERE, ".."))


def released(owner, job, peak, minutes=10.0, typ="build", **more):
    return dict({"time": sl.iso(), "kind": "released", "owner": owner, "job": job, "type": typ, "peak_mem_gb": peak,
                 "held_minutes": minutes, "outcome": "ok", "mem_gb": peak}, **more)


def blocker(**more):
    """Another project's job, waiting, whose AI says its whole project waits on it."""
    return dict({"owner": "codex@other", "job": "build all", "type": "build", "resources": [], "mem_gb": 20.0,
                 "gpu": False, "cpu": 0, "soft_cpu": 4, "expected_minutes": 300, "waiting_on_purpose": False,
                 "host": socket.gethostname(), "project": "other", "since": ago(5), "seen": sl.iso(),
                 "intake": {"blocking": "project"}, "agent_info": {"agent": "codex"}}, **more)


class IntakeBase(Base):
    def history(self, rows):
        with open(os.path.join(self.home, "history.jsonl"), "a", encoding="utf-8") as f:
            for r in rows:
                f.write(json.dumps(r) + "\n")

    def rows(self, kind=None):
        p = os.path.join(self.home, "history.jsonl")
        if not os.path.exists(p):
            return []
        with open(p, encoding="utf-8") as f:
            out = [json.loads(x) for x in f if x.strip()]
        return [r for r in out if kind is None or r.get("kind") == kind]

    def routing_off(self):
        with open(self.private("config.json"), "w", encoding="utf-8") as f:
            json.dump({"intake_routing": False}, f)

    def m(self):
        return sl.machine(sl.load_config(os.path.join(self.home, "config.json")), v4=True)

    def claim(self, job, *extra, env=None, minutes="40", owner="claude@app"):
        return self.cli("claim", "--owner", owner, "--job", job, "--minutes", minutes, "--pid", str(os.getpid()),
                        *extra, env=env)


class Fields(IntakeBase):
    def ns(self, **kw):
        import argparse
        base = dict(mem=None, gpu_mem=None, minutes=None, flex=None, estimate=None, blocking=None, pausable=None,
                    model_file=None, ready_by=None, report_agent=None, report_model=None, report_effort=None,
                    resources=[])
        base.update(kw)
        a = argparse.Namespace(**base)
        sl.pausable_flag(a)
        return a

    def test_every_field_is_read_and_kept_as_numbers_and_short_words(self):
        a = self.ns(mem=6.0, gpu_mem=2.5, minutes=12.0, flex=4, estimate="measured", blocking="project",
                    pausable="no", ready_by="2026-12-18T17:00", report_agent="codex", report_model="m",
                    report_effort="high")
        d, notes = sl.intake_from(a)
        self.assertEqual(notes, [])
        self.assertEqual({k: d[k] for k in ("mem_gb", "gpu_mem_gb", "minutes", "flex", "estimate", "blocking",
                                           "pausable")},
                         {"mem_gb": 6.0, "gpu_mem_gb": 2.5, "minutes": 12.0, "flex": 4, "estimate": "measured",
                          "blocking": "project", "pausable": "no"})
        self.assertEqual(sl.intake_given(d), [k for k in sl.INTAKE_FORM if k != "model_files"])
        kept = sl.intake_entry(d)
        self.assertNotIn("agent", kept)                 # the agent fields are kept where they always were
        self.assertIs(a.pausable, False)

    def test_pausable_alone_yes_no_and_a_device_after_the_flag(self):
        self.assertIs(self.ns(pausable=True).pausable, True)
        self.assertIsNone(self.ns(pausable=True).pausable_said)       # the older flag alone: not the form
        self.assertEqual(self.ns(pausable="yes").pausable_said, "yes")
        a = self.ns(pausable="phone")
        self.assertEqual((a.pausable, a.resources), (True, ["phone"]))
        self.assertIsNone(self.ns().pausable)

    def test_model_files_are_read_by_size_only_and_a_missing_path_is_noted(self):
        d = tempfile.mkdtemp(prefix="sl-model-", dir=self.home)
        f1 = os.path.join(d, "a.gguf")
        with open(f1, "wb") as f:
            f.truncate(3 * 2 ** 30)                     # sparse: 3 GB in size, nothing written
        folder = os.path.join(d, "hf")
        os.makedirs(folder)
        with open(os.path.join(folder, "w.safetensors"), "wb") as f:
            f.truncate(2 ** 30)
        opened = []
        real_open = open

        def spy(p, *a, **k):
            if str(p).startswith(d):
                opened.append(p)
            return real_open(p, *a, **k)
        with mock.patch("builtins.open", spy):
            got, notes = sl.intake_from(self.ns(model_file=[f1, folder, os.path.join(d, "nope.gguf")]))
        self.assertEqual(opened, [])                    # never opened, only sized
        self.assertAlmostEqual(got["model_gb"], 4.0, places=2)
        self.assertEqual((got["model_files"], got["model_missing"]), (2, 1))
        self.assertIn("model file 3 of 3 was not found", notes[0])
        self.assertNotIn(d, json.dumps([got, notes]))    # no path is kept or said

    def test_the_reply_names_what_was_missing_and_nothing_is_refused(self):
        code, out = self.cli("run", "--owner", "claude@app", "--blocking", "step", "--estimate", "guess", "--",
                             sys.executable, "-c", "print('ok')")
        self.assertEqual(code, 0, out)
        self.assertIn("intake: got --estimate, --blocking; not given: --mem, --gpu-mem, --minutes", out)
        self.assertIn("every field is optional", out)
        code, out = self.cli("run", "--owner", "claude@app", "--", sys.executable, "-c", "print('ok')")
        self.assertEqual(code, 0, out)
        self.assertNotIn("intake:", out)                # a zero-flag run stays as quiet as before
        code, out = self.cli("run", "--json", "--owner", "claude@app", "--flex", "2", "--", sys.executable, "-c",
                             "print('ok')")
        line = next(json.loads(x) for x in out.splitlines() if '"state": "intake"' in x)
        self.assertIn("mem_gb", line["missing"])
        self.assertEqual(line["given"], ["flex"])

    def test_the_mcp_tool_takes_the_same_fields_and_checks_them(self):
        names = set(sl.MCP_TOOLS[0]["inputSchema"]["properties"])
        self.assertTrue({"mem_gb", "gpu_mem_gb", "minutes", "estimate", "model_files", "blocking", "flex",
                         "pausable", "ready_by", "agent", "model", "effort"} <= names)
        got = sl.mcp_intake({"mem_gb": 4, "blocking": "step", "pausable": "no", "model_files": ["x"]})
        self.assertEqual(got, {"mem": 4.0, "blocking": "step", "pausable": "no", "model_file": ["x"]})
        for bad in ({"mem_gb": -1}, {"mem_gb": True}, {"blocking": "all"}, {"flex": 0}, {"model_files": "x"}):
            with self.assertRaises(ValueError):
                sl.mcp_intake(bad)

    def test_a_ticket_keeps_the_form_and_pausable_no(self):
        code, out = self.cli("start", "--owner", "claude@app", "--pausable", "no", "--blocking", "project", "--mem",
                             "1", "--", sys.executable, "-c", "print('ok')")
        self.assertEqual(code, 0, out)
        t = self.tickets()[0]
        self.assertEqual((t["intake"]["blocking"], t["pausable_no"], t["pausable"]), ("project", True, False))

    def test_setup_texts_and_agent_help_teach_every_field(self):
        for text in (sl.SETUP_GUIDE, sl.AGENT_HELP):
            for flag in ("--mem", "--gpu-mem", "--minutes", "--estimate", "--model-file", "--blocking", "--flex",
                         "--pausable", "--ready-by", "--agent", "--model", "--effort"):
                self.assertIn(flag, text)
        for p in ("skills/studio-lock/SKILL.md", "docs/AGENTS-block.md"):
            with open(os.path.join(ROOT, p), encoding="utf-8") as f:
                self.assertIn("The AI Intake Form", f.read())
        old = sl.setup_whole_text("skill", guide=sl.SETUP_GUIDE_V3.format(how="python3 /x/studio_lock.py"))
        self.assertTrue(sl.setup_is_template("skill", old))   # yesterday's text is still recognized (and refreshed)
        self.assertNotIn("\u2014", sl.SETUP_GUIDE + sl.AGENT_HELP)


class Estimates(IntakeBase):
    def est(self, form=None, owner="claude@app", job="assemble", typ="build", project="app", agent="claude",
            tool=None, old=4.0):
        return sl.intake_estimate(owner, typ, job, None, project, agent, tool, form or {}, self.m(), old_mem=old)

    def test_no_history_and_no_claim_books_exactly_as_before(self):
        self.in_home()
        e = self.est(old=4.0)
        self.assertEqual((e["gb"], e["source"]), (4.0, "default"))
        e = self.est({"mem_gb": 3.0})
        self.assertEqual((e["gb"], e["source"]), (3.0, "given"))   # a claim with no record stands as it is

    def test_this_exact_job_stands_on_its_own_with_three_runs(self):
        self.in_home()
        self.history([released("claude@app", "assemble", 6.0) for _ in range(3)])
        e = self.est(old=8.0)
        want = sl.learned_v4("claude@app", "build", "assemble", None)["mem_gb"]
        self.assertEqual((e["gb"], e["source"], e["layers"]["exact"]), (want, "measured", want))

    def test_one_run_of_this_job_is_blended_with_the_layer_below_by_count(self):
        self.in_home()
        self.history([released("claude@app", "assemble", 2.0)])
        e = self.est(old=8.0)
        self.assertAlmostEqual(e["gb"], (1 * 2.0 + sl.INTAKE_K * 8.0) / (1 + sl.INTAKE_K), places=2)

    def test_similar_jobs_same_project_type_and_tool(self):
        self.in_home()
        rows = [released("codex@app", "test %d" % i, 2.0, typ="test", project="app", tool="pytest")
                for i in range(4)]                       # another AI's runs in this project (not this owner's)
        self.history(rows)
        e = self.est(job="new suite", typ="test", tool="pytest", old=6.0)
        local = sl._hi([2.0] * 4)
        self.assertEqual(e["layers"]["similar"], local)
        self.assertAlmostEqual(e["gb"], round((4 * local + sl.INTAKE_K * 6.0) / (4 + sl.INTAKE_K), 2), places=2)
        self.assertEqual(e["source"], "similar")
        other = self.est(job="new suite", typ="test", tool="jest", old=6.0)   # another tool: not similar
        self.assertNotIn("similar", other["layers"])

    def test_the_model_size_fit_is_this_computers_own_after_three_runs(self):
        self.in_home()
        e = self.est({"model_gb": 8.0}, typ="ai", old=2.0)
        self.assertAlmostEqual(e["layers"]["default"], 1.2 * 8.0 + 1.0)   # the shipped fit first
        self.history([released("claude@app", "llm %d" % i, 2 * gb + 0.5, typ="ai", intake={"model_gb": gb})
                      for i, gb in enumerate((2.0, 4.0, 8.0))])
        a, b, n = sl.model_fit()
        self.assertEqual(n, 3)
        self.assertAlmostEqual(a, 2.0, places=3)
        self.assertAlmostEqual(b, 0.5, places=3)
        e = self.est({"model_gb": 6.0}, job="llm new", typ="ai", old=2.0)
        self.assertAlmostEqual(e["layers"]["model"], 12.5, places=2)

    def test_a_claim_is_corrected_by_that_ais_record_in_this_project(self):
        self.in_home()
        self.history([released("claude@app", "j%d" % i, 6.0, agent="claude", project="app",
                               intake={"mem_gb": 3.0}) for i in range(3)])     # it claims half of what it uses
        e = self.est({"mem_gb": 4.0}, job="fresh one")
        self.assertEqual(e["ratio"], 2.0)
        self.assertEqual(e["layers"]["claim"], 8.0)
        other = self.est({"mem_gb": 4.0}, job="fresh one", agent="codex")    # another AI keeps its own record
        self.assertEqual(other["layers"]["claim"], 4.0)

    def test_a_claim_never_pushes_below_what_was_measured_for_this_job(self):
        self.in_home()
        self.history([released("claude@app", "assemble", 6.0) for _ in range(3)])
        measured = sl.learned_v4("claude@app", "build", "assemble", None)["mem_gb"]
        e = self.est({"mem_gb": 1.0, "estimate": "measured"})
        self.assertEqual(e["gb"], measured)
        up = self.est({"mem_gb": 20.0})                  # a claim above it pulls up
        self.assertGreater(up["gb"], measured)
        self.history([released("claude@app", "partial", 5.0)])
        e = self.est({"mem_gb": 1.0}, job="partial")
        self.assertGreaterEqual(e["gb"], 5.0)            # one run is a measurement too

    def test_shipped_defaults_rows_need_their_minimum_count(self):
        self.in_home()
        rows = {"build": {"n": 2, "mem_gb": 3.0, "minutes": 5}, "build|gradle": {"n": 9, "mem_gb": 5.0,
                                                                                "minutes": 7}}
        with mock.patch.dict(sl.INTAKE_DEFAULTS, rows=rows):
            self.assertEqual(sl.shipped_default("build", "gradle", self.m())[:3], (5.0, 7, 9))
            self.assertEqual(sl.shipped_default("build", None, self.m())[2], 0)   # 2 runs: the type default

    def test_minutes_blend_and_the_peak_time_is_learned(self):
        self.in_home()
        self.history([released("claude@app", "assemble", 3.0, minutes=20.0, peak_share=0.8) for _ in range(3)])
        e = self.est({"minutes": 10.0})
        self.assertEqual(e["peak_share"], 0.8)
        self.assertEqual(e["exact_minutes"], 20.0)
        self.assertTrue(10.0 < e["minutes"] < 20.0)


class Trust(IntakeBase):
    def test_trust_goes_up_with_claims_that_held_and_down_with_broken_ones(self):
        self.in_home()
        t0, n0 = sl.trust_of("codex", "other")
        self.assertEqual((t0, n0), (0.75, 0))
        claimed = lambda held: {"time": sl.iso(), "kind": "claimed", "owner": "codex@other", "job": "x",  # noqa
                                "agent": "codex", "project": "other", "blocking": "project", "blocking_held": held}
        self.history([claimed(True), claimed(True)])
        up, _ = sl.trust_of("codex", "other")
        self.assertGreater(up, t0)
        self.history([claimed(False), claimed(False), claimed(False)])
        down, n = sl.trust_of("codex", "other")
        self.assertLess(down, sl.TRUST_GOOD)
        self.assertEqual(n, 5)

    def test_other_work_in_the_same_project_breaks_the_claim(self):
        b = {"queue": [blocker()], "holds": []}
        mine = {"owner": "codex@other", "job": "lint", "project": "other", "agent_info": {"agent": "codex"}}
        self.assertFalse(sl.intake_blocking_note(b, dict(mine, project="elsewhere")))
        self.assertFalse(sl.intake_blocking_note(b, dict(mine, agent_info={"agent": "claude"}, owner="claude@x")))
        self.assertTrue(sl.intake_blocking_note(b, mine))
        self.assertTrue(b["queue"][0]["blocking_broken"])
        h = dict(b["queue"][0], id="h1")
        self.assertEqual(sl.intake_log_fields(h)["blocking_held"], False)

    def test_the_weight_is_blocking_level_times_trust(self):
        self.in_home()
        q = blocker(waiting_on_purpose=True)
        self.assertAlmostEqual(sl.intake_factor(q), (1 + 4 * 0.75) / sl.BLOCKED_WEIGHT)
        self.assertEqual(sl.intake_factor(dict(q, intake={})), 1.0)
        self.assertEqual(sl.intake_factor(dict(q, intake={"blocking": "none"}, waiting_on_purpose=False)), 1.0)


class Hold(IntakeBase):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.c = {"cpu": 4, "mem_gb": 20.0, "gpu": False}
        self.mm = dict(self.m(), room={"room_gb": 33.6})
        self.pr = sl.load_priorities()

    def entry(self, **more):
        return dict({"owner": "claude@app", "job": "long one", "project": "app", "expected_minutes": 40,
                     "since": sl.iso(), "mem_gb": 20.0}, **more)

    def hold(self, q, e=None):
        return sl.intake_hold_refusal({"queue": [q], "holds": []}, e or self.entry(), self.c, [], self.mm, self.pr)

    def test_a_whole_project_blocker_holds_a_new_long_start_that_would_take_its_room(self):
        why = self.hold(blocker())
        self.assertIn("holding new long starts", why)
        self.assertIn("at most 25 more minutes", why)

    def test_the_hold_is_bounded_and_nothing_waits_forever(self):
        self.assertIsNone(self.hold(blocker(since=ago(31))))                 # the blocker's 30 minutes are up
        self.assertIsNone(self.hold(blocker(), self.entry(since=ago(31))))   # this job has waited 30: never again
        self.assertIsNone(self.hold(blocker(), self.entry(expected_minutes=5)))   # short starts go on
        self.assertIsNone(self.hold(blocker(seen=ago(10))))                  # its agent is gone
        self.assertIsNone(self.hold(blocker(project="app")))                 # the same project
        self.assertIsNone(self.hold(blocker(mem_gb=2.0)))                    # both fit: no reason to hold
        self.assertIsNone(self.hold(blocker(intake={"blocking": "step"})))

    def test_low_trust_never_holds(self):
        self.history([{"time": sl.iso(), "kind": "claimed", "owner": "codex@other", "job": "x", "agent": "codex",
                       "project": "other", "blocking": "project", "blocking_held": False}] * 3)
        self.assertIsNone(self.hold(blocker()))

    def test_the_person_wins(self):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"owners": {"claude@app": "high"}})
        self.assertIsNone(sl.intake_hold_refusal({"queue": [blocker()], "holds": []}, self.entry(), self.c, [],
                                                 self.mm, sl.load_priorities()))

    def test_end_to_end_on_it_holds_off_it_starts_and_writes_what_it_would_have_done(self):
        hold_running = {"id": "r1", "owner": "x", "job": "running", "type": "build", "resources": [], "cpu": 0,
                        "mem_gb": 1.0, "gpu": False, "started": ago(10), "expected_minutes": 30, "pid": os.getpid(),
                        "host": socket.gethostname(), "cost_source": "given"}
        self.board(holds=[hold_running], queue=[blocker()])
        code, out = self.claim("long one", "--mem", "20", "--type", "build")
        self.assertEqual(code, 75, out)
        self.assertIn("holding new long starts", out)
        self.assertEqual(self.read_board()["holds"][0]["id"], "r1")          # running work is never touched
        self.assertEqual([r["what"] for r in self.rows("intake_did")], ["hold"])
        self.routing_off()
        self.board(holds=[hold_running], queue=[blocker()])
        code, out = self.claim("long one", "--mem", "20", "--type", "build")
        self.assertEqual(code, 0, out)
        self.assertEqual([r["what"] for r in self.rows("intake_would")], ["hold"])


class StudyRule(IntakeBase):
    """intake_routing off: the same decisions and the same bookings with and without the new fields."""

    def decide(self, *fields, board=None, history=None):
        self.board(**(board or {}))
        code, out = self.claim("job a", "--mem", "6", *fields)
        b = self.read_board()
        mem = next((h["mem_gb"] for h in b["holds"] if h["job"] == "job a"), None)
        return code, mem

    def test_off_means_no_admission_or_order_change(self):
        self.routing_off()
        self.history([released("claude@app", "job a", 9.0) for _ in range(3)])   # measured above the claim
        fields = ("--blocking", "project", "--estimate", "measured", "--flex", "2", "--pausable", "no",
                  "--gpu-mem", "1", "--minutes", "40")
        scenarios = [{}, {"queue": [blocker()]}, {"queue": [blocker(mem_gb=60.0)]},
                     {"holds": [self.hold(30.0, cost_source="measured", mem_now_gb=1.0, started=ago(10))]}]
        for sc in scenarios:
            plain = self.decide(board=sc)
            with_form = self.decide(*fields, board=sc)
            self.assertEqual(plain, with_form, sc)
        claimed = self.rows("claimed")[-1]
        self.assertEqual(claimed["intake_est"]["routing"], "off")
        self.assertEqual(claimed["mem_gb"], 6.0)                             # the old booking: the claim
        self.assertGreaterEqual(claimed["intake_est"]["gb"], 9.0)             # the new one, recorded beside it
        self.assertEqual(claimed["intake_est"]["old_gb"], 6.0)

    def test_off_writes_down_an_order_the_weights_would_change(self):
        self.routing_off()
        self.board(queue=[blocker(expected_minutes=100)])   # by the older weights this 40-minute job goes first
        code, out = self.claim("long one", "--mem", "20", "--type", "build")
        self.assertEqual(code, 0, out)
        would = self.rows("intake_would")
        self.assertEqual([r["what"] for r in would], ["wait"])
        self.assertIn("letting codex@other", would[0]["why"])

    def test_on_the_claim_floor_sizes_the_booking(self):
        self.history([released("claude@app", "job a", 9.0) for _ in range(3)])
        code, out = self.claim("job a", "--mem", "6")
        self.assertEqual(code, 0, out)
        h = self.read_board()["holds"][0]
        self.assertGreaterEqual(h["mem_gb"], 9.0)
        self.assertEqual(h["expect_peak_gb"], h["mem_gb"])

    def test_the_setting_is_the_persons(self):
        self.in_home()
        self.assertTrue(sl.intake_routing_on({}))
        self.assertFalse(sl.intake_routing_on({"intake_routing": False}))
        with open(os.path.join(self.home, "config.json"), "w") as f:   # the shared config: agents can write it
            json.dump({"auto_detect": False, "intake_routing": False}, f)
        self.private("x")
        self.assertIsNot(sl.load_config(os.path.join(self.home, "config.json")).get("intake_routing"), False)
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": {"intake_routing": "off"}})
        self.assertFalse(sl.intake_routing_on({}))


class FlexPausablePin(IntakeBase):
    def widths(self, peak_per_core=1.0, width=16):
        return [released("claude@app", "wide", peak_per_core * width, width=width) for _ in range(3)]

    def test_flex_runs_narrower_to_fit_now_only_while_on(self):
        self.history(self.widths())                                     # 16 GB at 16 wide: 4 GB at 4 wide
        env = {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=25,gpu=0"}        # 25 - 6.4 floor: room 18.6 GB
        keeper = self.hold(0.5, owner="keeper", id="keep", cost_source="given")   # not alone (S1)
        self.board(holds=[keeper])
        code, out = self.claim("wide", "--flex", "4", env=env)
        self.assertEqual(code, 0, out)                                  # its learned 19 GB doesn't fit; 4 wide does
        h = [x for x in self.read_board()["holds"] if x["owner"] != "keeper"][0]
        self.assertEqual(h["flex_width"], 4)
        self.assertLess(h["mem_gb"], 10)
        self.in_home()
        self.assertEqual(sl.job_width(sl.load_config(os.path.join(self.home, "config.json")), h)["n"], 4)
        self.board(holds=[keeper])
        self.routing_off()
        code, out = self.claim("wide", "--flex", "4", env=env)
        self.assertEqual(code, 75, out)
        self.assertEqual([r["what"] for r in self.rows("intake_would")], ["flex"])

    def test_pausable_no_is_paused_last_while_on(self):
        self.in_home()
        a = {"id": "a", "owner": "x", "job": "a", "pausable_no": True, "mem_gb": 4}
        b = {"id": "b", "owner": "y", "job": "b", "mem_gb": 4}
        rate = {"a": 2.0, "b": 0.5}.get
        pr = sl.load_priorities()
        self.assertIs(sl.guard_pick([a, b], lambda h: rate(h["id"]), pr, routed=False), a)   # fastest growing
        self.assertIs(sl.guard_pick([a, b], lambda h: rate(h["id"]), pr, routed=True), b)
        self.assertIs(sl.guard_pick([a], lambda h: rate(h["id"]), pr, routed=True), a)   # never stopped instead

    def test_the_persons_pinned_size_wins(self):
        self.history([released("claude@app", "job p", 9.0) for _ in range(3)])
        code, out = self.cli("start", "--owner", "claude@app", "--job", "job p", "--mem", "100", "--", sys.executable,
                             "-c", "import time; time.sleep(30)")
        self.assertEqual(code, 0, out)
        tid = self.tickets()[0]["id"]
        self.in_home()
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"sizes": {tid: 2.0}})
        pr = sl.load_priorities()
        self.assertEqual(sl.pinned_size(pr, {"ticket": tid}), 2.0)
        self.assertIsNone(sl.pinned_size(pr, {"ticket": "t00000000", "owner": "o", "job": "job p"}))


class Coming(IntakeBase):
    def test_a_settled_job_counts_its_intake_peak_only_when_set(self):
        self.in_home()
        h = self.hold(10.0, cost_source="similar", mem_now_gb=2.0, started=ago(10))
        b = {"holds": [h], "queue": []}
        self.assertEqual(sl.memory_coming(b), [])                       # off (no expect_peak_gb): as before
        b["holds"][0]["expect_peak_gb"] = 8.0
        self.assertEqual(sl.memory_coming(b)[0][2], 6.0)


class Insights(IntakeBase):
    def test_the_intake_section(self):
        rows = [released("claude@app", "a", 4.0, minutes=60.0, agent="claude", project="app", mem_gb=6.0,
                         intake={"mem_gb": 2.0, "minutes": 30.0},
                         intake_est={"gb": 5.0, "old_gb": 6.0, "layers": {"claim": 2.0, "default": 6.0}},
                         peak_share=0.5),
                {"kind": "claimed", "owner": "codex@other", "agent": "codex", "project": "other",
                 "blocking": "project", "blocking_held": True, "waited_minutes": 12.0},
                {"kind": "claimed", "owner": "codex@other", "agent": "codex", "project": "other",
                 "blocking": "step", "waited_minutes": 3.0},
                {"kind": "intake_would", "what": "hold", "wait_id": "w1"},
                {"kind": "intake_would", "what": "hold", "wait_id": "w1"},
                {"kind": "intake_would", "what": "start", "wait_id": "w2"}]
        d = sl.insights_compute(rows, [], 14)["intake"]
        self.assertEqual(d["booked_unused_gb_hours"], {"total": 2.0, "by_agent": {"claude": 2.0}})
        self.assertEqual(d["estimate_accuracy"]["by_layer"]["claim"], {"runs": 1, "median_error_pct": 50.0,
                                                                        "under_share": 1.0})
        self.assertEqual(d["estimate_accuracy"]["by_agent"]["claude"]["mem_actual_to_claimed"], 2.0)
        self.assertEqual(d["estimate_accuracy"]["by_agent"]["claude"]["minutes_actual_to_claimed"], 2.0)
        self.assertEqual(d["old_vs_new"]["old_unused_gb_hours"], 2.0)
        self.assertEqual(d["old_vs_new"]["new_unused_gb_hours"], 1.0)
        self.assertEqual(d["blocked_minutes"]["by_project"]["other"], {"step": 3.0, "project": 12.0, "jobs": 2})
        self.assertEqual(d["blocking_claims"]["by_agent"], {"codex": {"held": 1, "broken": 0}})
        self.assertEqual(d["would"], {"hold": 1, "start": 1})
        self.assertEqual(d["peak_share_median"], 0.5)

    def test_metrics_doc_names_every_new_field(self):
        with open(os.path.join(ROOT, "docs", "METRICS.md"), encoding="utf-8") as f:
            doc = f.read()
        for x in ("intake_est", "blocking_held", "peak_share", "intake_would", "intake.old_vs_new",
                  "intake.booked_unused_gb_hours", "intake.blocked_minutes.by_project", "intake.would",
                  "flex_width", "intake_routing"):
            self.assertIn(x, doc)

    def test_build_defaults_keeps_aggregates_only(self):
        sys.path.insert(0, os.path.join(ROOT, "tools"))
        import build_defaults
        rows = [dict(released("secret-owner@SecretProject", "secret job %d" % i, 2.0 + i, typ="test",
                              tool="pytest", project="SecretProject", cmd_key="secret cmd"))
                for i in range(6)] + [released("o", "j", 1.0, typ="render")]
        t = build_defaults.build(rows, min_count=5)
        self.assertEqual(sorted(t["rows"]), ["test", "test|pytest"])
        self.assertEqual(t["rows"]["test"]["n"], 6)
        self.assertNotIn("ecret", json.dumps(t))
        path = os.path.join(self.home, "s.py")
        with open(path, "w") as f:
            f.write("x = 1\nINTAKE_DEFAULTS = {\"rows\": {}}\ny = 2\n")
        build_defaults.write(path, t)
        ns = {}
        with open(path, encoding="utf-8") as f:
            exec(f.read(), ns)
        self.assertEqual(ns["INTAKE_DEFAULTS"]["rows"]["test"]["n"], 6)


if __name__ == "__main__":
    unittest.main()


class ReviewFixes(IntakeBase):
    """The independent review of 58b867d: S3, N1, N2, N9 and the insights wording."""
    def setUp(self):
        super().setUp()
        self.in_home()

    def test_a_model_path_never_reaches_the_network(self):
        """S3: \\\\host\\share, //host/share, \\\\.\\pipe\\x and links out to them are refused before any stat."""
        d = tempfile.mkdtemp(prefix="sl-model-", dir=self.home)
        f1 = os.path.join(d, "a.gguf")
        with open(f1, "wb") as f:
            f.truncate(2 ** 30)
        links = {}
        for name, to in (("ok", f1), ("rel", "a.gguf"), ("share", "//host/share/m.gguf"),
                         ("shared_dir", "//host/share"), ("pipe", "\\\\.\\pipe\\x")):
            links[name] = os.path.join(d, name)
            os.symlink(to, links[name])
        seen, real_stat, real_lstat = [], os.stat, os.lstat

        def spy(real):
            def go(p, *a, **k):
                seen.append(str(p))
                return real(p, *a, **k)
            return go
        with mock.patch.object(sl.os, "stat", spy(real_stat)), mock.patch.object(sl.os, "lstat", spy(real_lstat)):
            for p in ("//host/share/m.gguf", "\\\\host\\share\\m.gguf", "\\\\.\\pipe\\x", "\\\\?\\UNC\\h\\s\\m",
                      links["share"], links["pipe"], os.path.join(links["shared_dir"], "m.gguf")):
                self.assertIsNone(sl.model_size_gb(p), p)
            self.assertAlmostEqual(sl.model_size_gb(links["ok"]), 1.0, places=3)
            self.assertAlmostEqual(sl.model_size_gb(links["rel"]), 1.0, places=3)
        self.assertFalse([p for p in seen if p.startswith(("//", "\\\\"))], seen)   # never looked at, not even once
        got, notes = sl.intake_from(Fields.ns(self, model_file=["//host/share/m.gguf", f1]))
        self.assertEqual((got["model_files"], got["model_missing"]), (1, 1))
        self.assertIn("not a local path", notes[0])
        loop = os.path.join(d, "loop")                  # a link to itself: refused, never a hang
        os.symlink(loop, loop)
        self.assertIsNone(sl.model_size_gb(loop))
        folder = os.path.join(d, "hf")                  # a link to a folder inside a model folder isn't walked
        os.makedirs(folder)
        with open(os.path.join(folder, "w.safetensors"), "wb") as f:
            f.truncate(2 ** 29)
        os.symlink(d, os.path.join(folder, "up"))
        self.assertAlmostEqual(sl.model_size_gb(folder), 0.5, places=3)

    def test_on_windows_only_drive_letter_paths_on_local_drives(self):
        with mock.patch.object(sl, "IS_WIN", True):
            for p in ("\\\\.\\pipe\\x", "\\\\server\\share\\m", "//server/share/m", "relative\\m.gguf", "C:m.gguf",
                      "\\m.gguf", "/m.gguf", ""):
                self.assertTrue(sl._network_path(p), p)
            import ctypes

            class K:
                kind = 3

                def GetDriveTypeW(self, root):
                    return self.kind
            k = K()
            with mock.patch.object(ctypes, "windll", mock.Mock(kernel32=k), create=True):
                self.assertFalse(sl._network_path("C:\\models\\m.gguf"))
                k.kind = 4                              # a mapped network drive
                self.assertTrue(sl._network_path("Z:\\models\\m.gguf"))

    def test_the_study_rerun_writes_nothing_and_keeps_its_own_plan(self):
        """N2: the study's second look never writes planner_fallback rows or replaces the real plan."""
        b = {"queue": [], "holds": []}
        args = (b, ("me", "export"), "other", {"cpu": 2, "mem_gb": 2, "gpu": False}, [], 10, False,
                sl.Knowledge(), {"budget_cores": 12, "budget_memory_gb": 48.0})
        sl._FALLBACK.clear()
        with mock.patch.object(sl, "fingerprint", mock.Mock(side_effect=RuntimeError("boom"))):
            self.assertIsNone(sl.planner_refusal(*args, study=True))
            self.assertEqual(self.rows("planner_fallback"), [])
            self.assertIsNone(sl.planner_refusal(*args))
        self.assertEqual(len(self.rows("planner_fallback")), 1)
        self.assertIsNot(sl._PLAN_STUDY, sl._PLAN)
        with open(sl.__file__, encoding="utf-8") as f:
            self.assertIn("alt = arbiter(b, routed=True, study=True)", f.read())

    def test_would_rows_are_kept_once_per_wait_across_processes(self):
        """N1: the last write is stamped on the board's queue entry, so another process doesn't write it again."""
        entry = {"owner": "a", "job": "build", "wait_id": "w1"}
        stamp = {}
        sl._WOULD.clear()
        sl.intake_would("start", entry, "x", q=None, stamp=stamp)
        self.assertEqual(len(self.rows("intake_would")), 1)
        self.assertIn("intake_would:start", stamp["intake_logged"])
        q = dict(entry, **stamp)                        # the board's entry as saved
        sl._WOULD.clear()                               # another process: nothing in its memory
        sl.intake_would("start", entry, "x", q=q, stamp={})
        self.assertEqual(len(self.rows("intake_would")), 1)
        sl.intake_would("wait", entry, "x", q=q, stamp={})          # another kind of would is its own
        self.assertEqual(len(self.rows("intake_would")), 2)
        old = dict(q, intake_logged={"intake_would:start": sl.iso(sl.now() - datetime.timedelta(minutes=
                                                                                                sl.INTAKE_WOULD_MINUTES + 1))})
        sl._WOULD.clear()
        sl.intake_would("start", entry, "x", q=old, stamp={})
        self.assertEqual(len(self.rows("intake_would")), 3)

    def test_commit_percent_has_one_decimal(self):
        """N9."""
        self.assertIn("(90.9%, over the 85% mark)", sl.commit_numbers(
            {"commit_used_gb": 58.2, "commit_limit_gb": 64.0}, 85))

    def test_the_insights_command_never_says_bypass(self):
        import contextlib
        import io
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            sl.insights(1)
        out = buf.getvalue()
        self.assertIn("heavy load outside Studio Lock's measured jobs (includes claims and the agents' own tools)",
                      out)
        self.assertNotIn("bypass", out.lower())
