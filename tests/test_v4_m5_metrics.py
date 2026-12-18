"""Studio Lock 4, milestone 5 part C: `studio_lock metrics` and `studio_lock export`, from a made-up history.
Run: python -m unittest discover tests."""
import contextlib
import datetime
import io
import json
import os
import subprocess
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl, ago  # noqa: E402,F401


def claimed(owner, job, waited, source="measured", minutes_ago=100, **more):
    return dict({"time": ago(minutes_ago), "kind": "claimed", "owner": owner, "job": job, "waited_minutes": waited,
            "cost_source": source, "cpu": 2, "mem_gb": 4}, **more)


def released(owner, job, held, outcome="ok", cpu=4, mem=8, avg=1.0, peak_mem=2.0, minutes_ago=90, **more):
    r = {"time": ago(minutes_ago), "kind": "released", "owner": owner, "job": job, "held_minutes": held,
         "outcome": outcome, "cpu": cpu, "mem_gb": mem, "resources": ["phone"], "type": "test"}
    if avg is not None:
        r.update(avg_cores=avg, peak_cores=avg * 2, peak_mem_gb=peak_mem)
    r.update(more)
    return r


def busy(owner, job, why):
    return {"time": ago(95), "kind": "busy", "owner": owner, "job": job, "why": why}


HISTORY = [
    claimed("alpha", "build 1", 0), released("alpha", "build 1", 10, avg=2.0, peak_mem=4.0),
    claimed("alpha", "build 2", 6, "default"),
    busy("alpha", "build 2", "not enough room in the shared memory: this job needs 8.0 GB"),
    busy("alpha", "build 2", "not enough room in the shared memory: this job needs 8.0 GB"),
    released("alpha", "build 2", 20, "failed", avg=1.0, peak_mem=1.0),
    claimed("beta", "ui test", 30, "measured"),
    busy("beta", "ui test", "phone is signed out by alpha for 'build 2' until about 14:00"),
    busy("beta", "ui test", "waiting behind alpha ('build 2'), which has waited 3 minutes"),
    released("beta", "ui test", 5, avg=None),
    claimed("beta", "lint", 12, "given"),
    busy("beta", "lint", "waiting behind alpha ('build 2'), which has waited 3 minutes"),
    busy("beta", "lint", "waiting behind gamma ('x'), which has waited 5 minutes"),
    released("beta", "lint", 2, "stopped", avg=None),
    {"time": ago(80), "kind": "guard_pause", "owner": "alpha", "job": "build 2", "why": "memory"},
    {"time": ago(79), "kind": "guard_resume", "owner": "alpha", "job": "build 2"},
    {"time": ago(78), "kind": "guard_relief", "tool": "x", "done": True},
    {"time": ago(77), "kind": "mode", "mode": "using"},                        # the person: never counted
    {"time": ago(77), "kind": "released", "owner": None, "job": "orphan"},
]


class Compute(unittest.TestCase):
    def test_the_fixed_numbers(self):
        m = sl.metrics_compute(HISTORY)
        c = sl._metric_row("all", m["combined"], "combined")
        self.assertEqual((c["jobs"], c["claimed"], c["waited_jobs"]), (4, 4, 3))
        self.assertEqual(c["minutes_waited"], 48.0)
        self.assertEqual(c["minutes_run"], 37.0)
        self.assertAlmostEqual(c["waiting_per_running_minute"], 48 / 37, places=2)
        self.assertEqual((c["failed_runs"], c["stopped_runs"]), (1, 1))
        self.assertEqual(c["longest_wait_minutes"], 30.0)
        self.assertEqual(c["busy_by_cause"], {"device_taken": 1, "queue": 2, "room": 1})   # repeats count once
        self.assertEqual(c["share_sized_by_learned_cost"], 0.5)
        self.assertEqual(c["guard_actions"], {"guard_pause": 1, "guard_resume": 1, "guard_relief": 1})

    def test_booked_against_used(self):
        c = sl._metric_row("all", sl.metrics_compute(HISTORY)["combined"], "combined")
        self.assertEqual(c["measured_jobs"], 2)
        self.assertEqual(c["booked_core_minutes"], 4 * 10 + 4 * 20)
        self.assertEqual(c["used_core_minutes"], 2.0 * 10 + 1.0 * 20)
        self.assertEqual(c["cores_used_of_booked"], round(40 / 120, 2))
        self.assertEqual(c["booked_gb_minutes"], 8 * 10 + 8 * 20)
        self.assertEqual(c["peak_gb_minutes"], 4.0 * 10 + 1.0 * 20)

    def test_per_owner_rows_and_guard_actions_by_owner(self):
        m = sl.metrics_compute(HISTORY)
        a, b = (sl._metric_row(n, m["groups"][n], "owner") for n in ("alpha", "beta"))
        self.assertEqual((a["jobs"], b["jobs"]), (2, 2))
        self.assertEqual(a["guard_actions"], {"guard_pause": 1, "guard_resume": 1})
        self.assertEqual(b["guard_actions"], {})
        self.assertEqual(b["longest_wait_minutes"], 30.0)
        self.assertNotIn("?", m["groups"])

    def test_room_was_there_but_it_waited(self):
        room = dict(avail_mb=9000, ask_mb=4096, cores_free=8, ask_cores=2, gpu_free=90)
        W = "waiting behind b ('x'), which has waited 3 minutes"
        rows = [dict(busy("a", "turn", W), wait_id="w1", **room), claimed("a", "turn", 7, wait_id="w1"),     # missed
                dict(busy("a", "night", "overnight jobs wait until tonight"), wait_id="w2", **room),
                claimed("a", "night", 20, wait_id="w2"),                                                       # missed
                dict(busy("a", "short", "not enough room in the shared memory"), wait_id="w3",
                     **dict(room, avail_mb=1000)), claimed("a", "short", 5, wait_id="w3"),                    # shortage
                dict(busy("a", "gfx", "the graphics card is taken by b"), wait_id="w4", ask_gpu=True,
                     **room),                                                                                  # graphics
                dict(busy("a", "cpu", "the computer is busy right now (processor at 95%)"), wait_id="w5", **room),
                dict(busy("a", "dev", "phone is signed out by b for 'x'"), wait_id="w6", **room),
                dict(busy("a", "pers", "the person at this computer paused new jobs"), wait_id="w7", **room),
                dict(busy("a", "lock", "lockdown: the glass is broken"), wait_id="w8", **room),
                dict(busy("a", "disk", "too little disk space"), wait_id="w9", **room),
                dict(busy("a", "cores", W), wait_id="w10", **dict(room, cores_free=1)),                       # cores
                dict(busy("a", "gpuwait", W), wait_id="w11", ask_gpu=True, **dict(room, gpu_free=10)),        # gpu
                dict(busy("a", "noinfo", W), wait_id="w12")]                                                  # old row
        c = sl._metric_row("all", sl.metrics_compute(rows)["combined"], "combined")
        self.assertEqual((c["missed_opportunities"]["jobs"], c["missed_opportunities"]["minutes"]), (2, 27.0))
        self.assertIn("turn", c["missed_opportunities"]["meaning"])

    def test_two_waits_of_one_job_are_two_waits(self):
        rows = [dict(busy("a", "same", "waiting behind b ('x')"), wait_id="w1"),
                dict(busy("a", "same", "waiting behind b ('x')"), wait_id="w2"),
                claimed("a", "same", 4, wait_id="w1"), claimed("a", "same", 6, wait_id="w2")]
        c = sl._metric_row("all", sl.metrics_compute(rows)["combined"], "combined")
        self.assertEqual(c["busy_by_cause"], {"queue": 2})

    def test_nothing_booked_is_never_compared_with_a_peak(self):
        rows = [released("a", "free", 10, cpu=0, mem=0, avg=3.0, peak_mem=5.0),
                released("a", "paid", 10, cpu=4, mem=8, avg=1.0, peak_mem=2.0)]
        c = sl._metric_row("all", sl.metrics_compute(rows)["combined"], "combined")
        self.assertEqual((c["booked_core_minutes"], c["used_core_minutes"]), (40.0, 10.0))
        self.assertEqual((c["booked_gb_minutes"], c["peak_gb_minutes"]), (80.0, 20.0))

    def test_runs_that_slept_or_were_disturbed_still_count_for_booked_against_used(self):
        r = released("a", "slept", 10, avg=None)
        r["measured_across_sleep"] = {"avg_cores": 2.0, "peak_mem_gb": 4.0}
        d = released("a", "hurt", 10, avg=None)
        d["measured_disturbed"] = {"avg_cores": 1.0, "peak_mem_gb": 2.0}
        c = sl._metric_row("all", sl.metrics_compute([r, d])["combined"], "combined")
        self.assertEqual(c["measured_jobs"], 2)
        self.assertEqual(c["used_core_minutes"], 30.0)

    def test_by_project_uses_the_project_field(self):
        rows = [released("a", "x", 5, project="site"), released("b", "y", 5, project="site"),
                released("b", "z", 5)]
        m = sl.metrics_compute(rows, "project")
        self.assertEqual(sorted(m["groups"]), ["b", "site"])
        self.assertEqual(m["groups"]["site"]["jobs"], 2)

    def test_old_rows_without_the_new_fields_still_read(self):
        c = sl._metric_row("all", sl.metrics_compute(HISTORY)["combined"], "combined")
        self.assertEqual(c["missed_opportunities"]["jobs"], 0)

    def test_every_cause_has_a_word(self):
        for why, cause in (("the graphics card is taken by a", "graphics"), ("the computer is busy right now (processor "
                           "at 90%)", "processor"), ("too little free memory right now (3 GB free)", "memory"),
                           ("phone is down: cable", "device_down"), ("the person at this computer paused new jobs",
                                                                        "person"),
                           ("a disk with too little space", "disk"), ("something odd", "other")):
            self.assertEqual(sl.busy_cause(why), cause, why)

    def test_an_empty_history_gives_zeros_and_nones(self):
        c = sl._metric_row("all", sl.metrics_compute([])["combined"], "combined")
        self.assertEqual((c["jobs"], c["minutes_waited"]), (0, 0.0))
        self.assertIsNone(c["waiting_per_running_minute"])
        self.assertIsNone(c["cores_used_of_booked"])
        self.assertIsNone(c["share_sized_by_learned_cost"])

    def test_bad_rows_never_break_it(self):
        junk = [{"kind": "released", "owner": "a", "held_minutes": "x", "cpu": "y"}, {"kind": "claimed", "owner": "a",
                "waited_minutes": None}, {"kind": "busy", "owner": "a"}, "text", 5]
        sl.metrics_compute([r for r in junk if isinstance(r, dict)])


class Commands(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        with open(os.path.join(self.home, "history.jsonl"), "w") as f:
            for r in HISTORY:
                f.write(json.dumps(r) + "\n")

    def out(self, *args):
        buf = io.StringIO()
        with contextlib.redirect_stdout(buf):
            code = sl.main(list(args))
        return code, buf.getvalue()

    def test_json_rows_all_carry_the_schema(self):
        code, text = self.out("metrics", "--json", "--days", "7")
        data = json.loads(text)
        self.assertEqual((code, data["schema"], data["days"], data["by"]), (0, 1, 7, "owner"))
        self.assertEqual([r["name"] for r in data["rows"]], ["all", "alpha", "beta"])
        self.assertTrue(all(r["schema"] == 1 for r in data["rows"]))
        self.assertEqual(data["rows"][0]["scope"], "combined")
        self.assertEqual(json.loads(self.out("metrics", "--json", "--by", "project")[1])["by"], "project")

    def test_the_words_version_reads_plainly(self):
        text = self.out("metrics")[1]
        self.assertIn("jobs 4 (1 failed, 1 stopped)", text)
        self.assertIn("told to wait by:", text)
        self.assertNotIn("\u2014", text)
        self.assertNotIn("\u2013", text)

    def test_it_runs_as_a_program_too(self):
        r = subprocess.run([sys.executable, SCRIPT, "metrics", "--json"], env=self.env, capture_output=True,
                           text=True, timeout=60)
        self.assertEqual(r.returncode, 0, r.stderr)
        self.assertEqual(json.loads(r.stdout)["rows"][0]["jobs"], 4)

    def test_the_days_window_is_honored(self):
        with open(os.path.join(self.home, "history.jsonl"), "a") as f:
            f.write(json.dumps(released("old", "ancient", 99, minutes_ago=60 * 24 * 40)) + "\n")
        names = [r["name"] for r in json.loads(self.out("metrics", "--json", "--days", "30")[1])["rows"]]
        self.assertNotIn("old", names)
        names = [r["name"] for r in json.loads(self.out("metrics", "--json", "--days", "60")[1])["rows"]]
        self.assertIn("old", names)

    def test_the_export_keeps_names_and_hides_secrets_and_times(self):
        month = sl.now().strftime("%Y-%m")
        with open(os.path.join(self.home, "history.jsonl"), "a") as f:
            f.write(json.dumps(released("alpha", "deploy --token=sk-abcdefghijklmnopqrstuvwxyz123456", 3,
                                        time=sl.iso())) + "\n")
            f.write(json.dumps({"time": sl.iso(), "kind": "presence", "state": "active"}) + "\n")
        dest = os.path.join(self.home, "out.json")
        code, text = self.out("export", "--month", month, "--out", dest)
        self.assertEqual(code, 0)
        with open(dest, encoding="utf-8") as f:
            raw = f.read()
        doc = json.loads(raw)
        self.assertEqual((doc["schema"], doc["month"], doc["kind"]), (1, month, "studio-lock-export"))
        self.assertIn("alpha", {j["owner"] for j in doc["jobs"]})
        self.assertIn("build 2", {j["job"] for j in doc["jobs"]})
        self.assertNotIn("sk-abcdefghijklmnopqrstuvwxyz123456", raw)
        self.assertNotIn("presence", raw)
        self.assertNotIn(sl.socket.gethostname() if len(sl.socket.gethostname()) > 4 else "\0", raw)
        self.assertTrue(all("time" not in j and "since" not in j for j in doc["jobs"]))
        self.assertEqual(doc["combined"]["schema"], 1)

    def test_the_export_replaces_home_folders_and_the_account_name(self):
        month = sl.now().strftime("%Y-%m")
        with open(os.path.join(self.home, "history.jsonl"), "a") as f:
            for job in (r"build C:\Users\Lamya\proj\app", "test /Users/lamya/code", "lint /home/lamya/x", "lamya deploy"):
                f.write(json.dumps(released("alpha", job, 3, time=sl.iso())) + "\n")
        dest = os.path.join(self.home, "out2.json")
        with mock.patch("getpass.getuser", return_value="lamya"):
            self.out("export", "--month", month, "--out", dest)
        with open(dest, encoding="utf-8") as f:
            raw = f.read()
        self.assertNotIn("Lamya", raw)
        self.assertNotIn("lamya", raw)
        jobs = {j["job"] for j in json.loads(raw)["jobs"]}
        self.assertIn("build ~\\proj\\app", jobs)
        self.assertIn("test ~/code", jobs)
        self.assertIn("<user> deploy", jobs)

    def test_a_wrong_month_is_refused_plainly(self):
        with self.assertRaises(SystemExit) as e:
            self.out("export", "--month", "December")
        self.assertIn("YYYY-MM", str(e.exception))

    def test_export_default_place_is_inside_the_home(self):
        month = sl.now().strftime("%Y-%m")
        self.out("export", "--month", month)
        self.assertTrue(os.path.isfile(os.path.join(self.home, "exports", "studio-lock-%s.json" % month)))


if __name__ == "__main__":
    unittest.main()


class ScrubHome(unittest.TestCase):
    def test_homes_with_spaces_wsl_and_network_shares(self):
        with mock.patch("getpass.getuser", return_value="Karim Baz"):
            f = sl.scrub_home
            self.assertEqual(f(r"cd C:\Users\Karim Baz\proj\app"), r"cd ~\proj\app")
            self.assertEqual(f("ls /mnt/c/Users/Karim Baz/x"), "ls ~/x")
            self.assertEqual(f(r"copy \\nas\Users\kbaz\docs"), r"copy ~\docs")
            self.assertEqual(f("claude@baz"), "claude@<user>")
            self.assertEqual(f("karim deploy"), "<user> deploy")
            self.assertEqual(f("tool /home/someone"), "tool ~")

    def test_the_exports_owner_field_is_scrubbed_too(self):
        self.assertIn("scrub_home(clip(r.get(\"owner\")", open(sl.__file__, encoding="utf-8").read())   # (redacted
        #                                                                     before it is cut to 60 characters)


class ProjectNames(unittest.TestCase):
    def test_a_home_folder_a_drive_root_and_a_personal_name_give_no_project(self):
        home = os.path.expanduser("~")
        self.assertIsNone(sl.project_of(home))
        self.assertIsNone(sl.project_of(os.path.abspath(os.sep)))
        d = __import__("tempfile").mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, d, True)
        mine = os.path.join(d, "karim-baz-site")
        os.makedirs(mine)
        sl._PROJECTS.clear()
        with mock.patch("getpass.getuser", return_value="Karim Baz"):
            self.assertIsNone(sl.project_of(mine))
            self.assertEqual(sl.project_of(os.path.join(d)), os.path.basename(d))
        sl._PROJECTS.clear()
