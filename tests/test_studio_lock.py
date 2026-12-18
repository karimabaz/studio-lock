"""Studio Lock 3 tests. Run: python -m unittest discover tests
Each test runs the real command line against a throwaway folder, with the machine's size and load pinned so results
don't depend on the computer running the tests."""
import json
import os
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.error
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "studio_lock.py")
sys.path.insert(0, os.path.join(HERE, ".."))
import studio_lock  # noqa: E402


class StudioLock(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-test-")
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", PATH="")  # no adb, no detection noise
        self.env.pop("STUDIO_LOCK_CONFIG", None)
        self.env.pop("STUDIO_LOCK_OWNER", None)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": {"keep_cores": 4, "keep_memory_gb": 16}, "resources": {
                "phone": {"note": "test phone"}, "comfyui": {"note": "images", "gpu": True, "processes": ["zz-none"]}}},
                f)
        self.pid = str(os.getpid())

    def cli(self, *args, env=None):
        p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True,
                           env=dict(self.env, **(env or {})), timeout=120)
        return p.returncode, p.stdout + p.stderr

    def cli_split(self, *args, env=None):
        """The same call, with stdout and stderr kept apart."""
        p = subprocess.run([sys.executable, SCRIPT] + list(args), capture_output=True, text=True,
                           env=dict(self.env, **(env or {})), timeout=120)
        return p.returncode, p.stdout, p.stderr

    def stale_board(self):
        """A board holding one booking whose process is long gone."""
        with open(os.path.join(self.home, "board.json"), "w") as f:
            json.dump({"version": 3, "queue": [], "down": {}, "holds": [{
                "id": "x", "owner": "gone", "job": "export", "type": "build", "resources": [], "cpu": 4,
                "mem_gb": 4, "gpu": False, "started": "2026-01-01T00:00:00+00:00", "expected_minutes": 30,
                "pid": 2 ** 22 + 9, "host": socket.gethostname()}]}, f)

    def claim(self, owner, job, *extra, env=None):
        return self.cli("claim", *extra, "--owner", owner, "--job", job, "--minutes", "30", "--pid", self.pid, env=env)

    def board(self):
        with open(os.path.join(self.home, "board.json")) as f:
            return json.load(f)

    def history(self):
        with open(os.path.join(self.home, "history.jsonl")) as f:
            return [json.loads(x) for x in f]

    def test_jobs_share_the_machine(self):
        for i in range(3):
            self.assertEqual(self.claim("a%d" % i, "tests", "--type", "test")[0], 0)
        code, out = self.claim("a3", "tests", "--type", "test")
        self.assertEqual(code, 75, out)
        self.assertIn("not enough room", out)

    def test_your_share_is_kept(self):
        roomy = {"STUDIO_LOCK_FAKE_LIVE": "cpu=10,avail=60,gpu=0"}
        self.assertEqual(self.claim("a", "big", "--mem", "40", env=roomy)[0], 0)
        self.assertEqual(self.claim("b", "more", "--mem", "10", env=roomy)[0], 75)

    def test_a_device_is_one_job_at_a_time(self):
        self.assertEqual(self.claim("a", "install", "phone", "--type", "install")[0], 0)
        code, out = self.claim("b", "logs", "phone", "--type", "install")
        self.assertEqual(code, 75)
        self.assertIn("phone is signed out by a", out)
        self.assertEqual(self.cli("release", "--owner", "a")[0], 0)
        self.assertEqual(self.claim("b", "logs", "phone", "--type", "install")[0], 0)

    def test_graphics_card_is_one_heavy_job(self):
        self.assertEqual(self.claim("a", "images", "comfyui", "--type", "ai")[0], 0)
        code, out = self.claim("b", "render", "--type", "render")
        self.assertEqual(code, 75)
        self.assertIn("graphics card is taken", out)
        self.assertEqual(self.claim("c", "screens", "--type", "capture")[0], 0)

    def test_naming_gpu_takes_the_graphics_card(self):
        self.assertEqual(self.claim("a", "images", "gpu", "--type", "capture")[0], 0)
        self.assertTrue(self.board()["holds"][0]["gpu"])
        code, out = self.claim("b", "render", "gpu", "--type", "capture")
        self.assertEqual(code, 75, out)
        self.assertIn("graphics card is taken", out)
        self.assertEqual(self.cli("release", "--owner", "a")[0], 0)
        self.assertEqual(self.claim("b", "render", "gpu", "--type", "capture")[0], 0)

    def test_mode_comes_first(self):
        self.cli("mode", "using")
        self.assertEqual(self.claim("a", "build", "--type", "build")[0], 75)
        self.assertEqual(self.claim("b", "screens", "--type", "capture")[0], 0)
        self.cli("mode", "paused")
        self.assertIn("paused", self.claim("c", "screens", "--type", "capture")[1])
        self.cli("mode", "normal")
        self.assertEqual(self.claim("a", "build", "--type", "build")[0], 0)

    def test_busy_computer_stops_heavy_jobs_only(self):
        hot = {"STUDIO_LOCK_FAKE_LIVE": "cpu=95,avail=40,gpu=0"}
        self.assertIn("busy right now", self.claim("a", "build", "--type", "build", env=hot)[1])
        self.assertEqual(self.claim("b", "screens", "--type", "capture", env=hot)[0], 0)

    def test_fair_turns(self):
        self.assertEqual(self.claim("a", "tests", "--cpu", "4")[0], 0)
        b = self.board()
        b["queue"].append({"owner": "old", "job": "export", "type": "build", "resources": [], "cpu": 8, "mem_gb": 8,
                           "gpu": False, "since": "2026-01-01T00:00:00+00:00", "seen": studio_lock.iso()})
        with open(os.path.join(self.home, "board.json"), "w") as f:
            json.dump(b, f)
        code, out = self.claim("b", "tests", "--cpu", "4")
        self.assertEqual(code, 75)
        self.assertIn("waiting behind old", out)
        self.assertEqual(self.claim("c", "tiny", "--cpu", "1", "--mem", "1")[0], 0)

    def test_a_crashed_job_frees_its_booking(self):
        self.assertEqual(self.cli("claim", "--owner", "gone", "--job", "x", "--minutes", "5", "--pid", str(2 ** 22 + 9),
                                  "--cpu", "12")[0], 0)
        code, out = self.claim("a", "tests", "--cpu", "4")
        self.assertEqual(code, 0, out)
        self.assertTrue(any(r["kind"] == "stale_cleared" for r in self.history()))

    def test_a_long_job_keeps_its_booking(self):
        b = {"version": 3, "queue": [], "down": {}, "holds": [{
            "id": "x", "owner": "slow", "job": "export", "type": "build", "resources": [], "cpu": 10, "mem_gb": 8,
            "gpu": False, "started": "2026-01-01T00:00:00+00:00", "expected_minutes": 30, "pid": int(self.pid),
            "host": socket.gethostname()}]}
        with open(os.path.join(self.home, "board.json"), "w") as f:
            json.dump(b, f)
        self.assertEqual(self.claim("a", "tests", "--cpu", "4")[0], 75)
        self.assertIn("past its estimate", self.cli("status")[1])

    def test_an_unreadable_board_is_never_wiped(self):
        with open(os.path.join(self.home, "board.json"), "w") as f:
            f.write('{"version": 3, "holds": [')
        code, out = self.claim("a", "tests")
        self.assertEqual(code, 75)
        self.assertNotIn("Traceback", out)
        with open(os.path.join(self.home, "board.json")) as f:
            self.assertEqual(f.read(), '{"version": 3, "holds": [')
        self.assertEqual(self.cli("reset-board")[0], 0)
        self.assertEqual(self.claim("a", "tests")[0], 0)

    def test_run_measures_releases_and_learns(self):
        for _ in range(3):
            code, out = self.cli("run", "--owner", "a", "--job", "unit tests 1.2.3", "--type", "test", "--minutes",
                                 "5", "--", sys.executable, "-c", "sum(range(2000000))")
            self.assertEqual(code, 0, out)
        rel = [r for r in self.history() if r["kind"] == "released"]
        self.assertTrue(all("avg_cores" in r and "peak_mem_gb" in r for r in rel))
        self.cli("run", "--owner", "a", "--job", "unit tests 1.2.4", "--type", "test", "--minutes", "5", "--",
                 sys.executable, "-c", "pass")
        self.assertEqual([r for r in self.history() if r["kind"] == "claimed"][-1]["cost_source"], "measured")
        code, _ = self.cli("run", "--owner", "a", "--job", "fails", "--minutes", "5", "--", sys.executable, "-c",
                           "raise SystemExit(3)")
        self.assertEqual(code, 3)
        self.assertEqual(self.board()["holds"], [])

    def test_parallel_bookings_never_overbook(self):
        procs = [subprocess.Popen([sys.executable, SCRIPT, "claim", "--owner", "o%d" % i, "--job", "j", "--minutes",
                                   "30", "--pid", self.pid, "--cpu", "4", "--mem", "2"], env=self.env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL) for i in range(8)]
        codes = sorted(p.wait(120) for p in procs)
        self.assertEqual(codes, [0, 0, 0] + [75] * 5)
        self.assertEqual(sum(h["cpu"] for h in self.board()["holds"]), 12)

    def test_down_and_up(self):
        self.cli("down", "phone", "--why", "unplugged")
        self.assertIn("phone is down", self.claim("a", "install", "phone")[1])
        self.cli("up", "phone")
        self.assertEqual(self.claim("a", "install", "phone")[0], 0)

    def test_old_slips_still_count(self):
        os.makedirs(os.path.join(self.home, "locks"))
        with open(os.path.join(self.home, "locks", "phone.lock"), "w") as f:
            json.dump({"owner": "v2-agent", "job": "old", "pid": int(self.pid), "host": socket.gethostname()}, f)
        self.assertIn("Studio Lock 1 or 2", self.claim("a", "install", "phone")[1])

    def test_report_stays_json_when_a_stale_booking_is_cleared(self):
        self.stale_board()
        for args in (("report",), ("status", "--json")):
            self.stale_board()
            code, out, err = self.cli_split(*args)
            self.assertEqual(code, 0, out + err)
            self.assertEqual(json.loads(out)["running"], [])  # a note on stdout would make this a ValueError
            self.assertIn("cleared a booking by gone", err)
        self.assertTrue(any(r["kind"] == "stale_cleared" for r in self.history()))

    def test_bad_numbers_are_refused_before_anything_is_booked(self):
        cases = [
            (("--minutes", "nan"), "--minutes"), (("--minutes", "-5"), "--minutes"),
            (("--minutes", "inf"), "--minutes"), (("--minutes", "ten"), "--minutes"),
            (("--minutes", "5", "--wait", "nan"), "--wait"), (("--minutes", "5", "--wait", "-1"), "--wait"),
            (("--minutes", "5", "--cpu", "0"), "--cpu"), (("--minutes", "5", "--mem", "0"), "--mem"),
            (("--minutes", "5", "--pid", "0"), "--pid"), (("--minutes", "5", "--pid", "abc"), "--pid"),
        ]
        for extra, flag in cases:
            args = ["claim", "--owner", "a", "--job", "x"]
            if "--pid" not in extra:
                args += ["--pid", self.pid]
            code, out = self.cli(*(args + list(extra)))
            self.assertEqual(code, 2, "%s: %s" % (extra, out))
            self.assertIn(flag, out)
            self.assertNotIn("Traceback", out)
        for args, flag in ((("dashboard", "--port", "70000"), "--port"), (("mode", "using", "--hours", "-1"), "--hours"),
                           (("mode", "using", "--hours", "0"), "--hours"), (("history", "--days", "0"), "--days"),
                           (("history", "--days", "-3"), "--days")):
            code, out = self.cli(*args)
            self.assertEqual(code, 2, "%s: %s" % (args, out))
            self.assertIn(flag, out)
            self.assertNotIn("Traceback", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, "board.json")))

    def test_report_schema(self):
        self.claim("a", "tests", "phone", "--type", "test")
        code, out = self.cli("report")
        s = json.loads(out)
        for k in ("studio_lock", "time", "host", "machine", "booked", "live", "mode", "running", "waiting",
                  "resources", "week"):
            self.assertIn(k, s)
        self.assertEqual(s["machine"]["budget_cores"], 12)
        self.assertEqual(s["running"][0]["resources"], ["phone"])
        self.assertEqual(next(d for d in s["resources"] if d["name"] == "phone")["held_by"]["owner"], "a")

    def test_dashboard_is_local_and_the_switch_needs_its_page(self):
        port = 18765 + os.getpid() % 1000
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--port", str(port)], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            base = "http://127.0.0.1:%d" % port
            for _ in range(50):
                try:
                    page = urllib.request.urlopen(base + "/", timeout=2).read().decode()
                    break
                except OSError:
                    time.sleep(0.1)
            self.assertIn("The bench", page)
            self.assertIn("running", json.loads(urllib.request.urlopen(base + "/api/status", timeout=5).read()))
            token = page.split('const TOKEN = "', 1)[1].split('"', 1)[0]

            def post(origin, tok):
                req = urllib.request.Request(base + "/api/mode", data=b'{"mode": "paused"}', method="POST",
                                             headers={"origin": origin, "x-studio-token": tok,
                                                      "content-type": "application/json"})
                try:
                    return urllib.request.urlopen(req, timeout=5).status
                except urllib.error.HTTPError as e:
                    return e.code
            self.assertEqual(post("http://evil.example", token), 403)
            self.assertEqual(post(base, "wrong"), 403)
            self.assertEqual(post(base, token), 200)
            with open(os.path.join(self.home, "mode.json")) as f:
                self.assertEqual(json.load(f)["mode"], "paused")
            req = urllib.request.Request(base + "/api/status", headers={"host": "attacker.example"})
            with self.assertRaises(urllib.error.HTTPError):
                urllib.request.urlopen(req, timeout=5)
        finally:
            p.terminate()
            p.wait(10)

    def test_dashboard_turns_down_malformed_switch_requests(self):
        port = 19765 + os.getpid() % 1000
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--port", str(port)], env=self.env,
                             stdout=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True)
        try:
            base = "http://127.0.0.1:%d" % port
            page = ""
            for _ in range(50):
                try:
                    page = urllib.request.urlopen(base + "/", timeout=2).read().decode()
                    break
                except OSError:
                    time.sleep(0.1)
            token = page.split('const TOKEN = "', 1)[1].split('"', 1)[0]

            def post(body, length=None):
                head = ("POST /api/mode HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: %s\r\nX-Studio-Token: %s\r\n"
                        "Content-Type: application/json\r\nContent-Length: %s\r\n\r\n" %
                        (port, base, token, len(body) if length is None else length))
                with socket.create_connection(("127.0.0.1", port), timeout=5) as s:
                    s.sendall((head + body).encode())
                    s.settimeout(5)
                    return s.recv(4096).split(b"\r\n", 1)[0]

            self.assertIn(b" 400 ", post("[]"))                  # a JSON list is not a request body
            self.assertIn(b" 400 ", post('"using"'))
            self.assertIn(b" 400 ", post("{}", length="abc"))     # content-length that is not a number
            self.assertIn(b" 400 ", post("{}", length="-5"))
            self.assertIn(b" 413 ", post("{}", length="999999999"))  # refused, not waited for
            self.assertIn(b" 200 ", post('{"mode": "paused"}'))   # the server is still serving
            with open(os.path.join(self.home, "mode.json")) as f:
                self.assertEqual(json.load(f)["mode"], "paused")
        finally:
            p.terminate()
            err = p.communicate(timeout=10)[1] or ""
        self.assertNotIn("Traceback", err)

    def test_parse_adb(self):
        out = "List of devices attached\nABC123 device usb:1-1 model:Pixel_9 device:x\nXYZ offline\n"
        self.assertEqual(studio_lock.parse_adb(out), [("ABC123", "Pixel_9")])

    def test_a_config_that_is_not_a_config_is_named(self):
        for content, expected in (("[]", "JSON object"),
                                  ('{"auto_detect": false, "resources": []}', "resources"),
                                  ('{"auto_detect": false, "resources": {"phone": "x"}}', "resources.phone"),
                                  ('{"auto_detect": false, "machine": []}', "machine")):
            with open(os.path.join(self.home, "config.json"), "w") as f:
                f.write(content)
            code, out = self.cli("status")
            self.assertNotEqual(code, 0, content)
            self.assertNotIn("Traceback", out)
            self.assertIn(expected, out)

    def test_a_misshapen_board_is_refused_and_left_alone(self):
        for holds in ("x", [1]):
            with open(os.path.join(self.home, "board.json"), "w") as f:
                json.dump({"version": 3, "holds": holds, "queue": [], "down": {}}, f)
            code, out = self.claim("a", "tests")
            self.assertEqual(code, 75, out)
            self.assertNotIn("Traceback", out)
            with open(os.path.join(self.home, "board.json")) as f:
                self.assertEqual(json.load(f)["holds"], holds)  # not wiped, not rewritten
            self.assertEqual(self.cli("reset-board")[0], 0)
        for bad in ({"version": 3, "holds": [], "queue": "x", "down": {}},
                    {"version": 3, "holds": [], "queue": [], "down": []}):
            with open(os.path.join(self.home, "board.json"), "w") as f:
                json.dump(bad, f)
            code, out = self.cli("down", "phone", "--why", "unplugged")
            self.assertEqual(code, 75, out)
            self.assertNotIn("Traceback", out)

    def test_a_closed_pipe_is_quiet(self):
        with open(os.path.join(self.home, "history.jsonl"), "w") as f:
            for i in range(4000):
                f.write(json.dumps({"time": studio_lock.iso(), "kind": "released", "owner": "owner-%04d" % i,
                                    "held_minutes": 5, "outcome": "ok"}) + "\n")
        p = subprocess.Popen([sys.executable, SCRIPT, "history", "--days", "14"], env=self.env,
                             stdout=subprocess.PIPE, stderr=subprocess.PIPE)
        assert p.stdout is not None and p.stderr is not None
        p.stdout.read(200)          # enough rows to fill the pipe once the reader is gone
        p.stdout.close()
        err = p.stderr.read()
        p.stderr.close()
        self.assertEqual(p.wait(30), 0)
        self.assertNotIn(b"BrokenPipeError", err)

    def test_history_as_json(self):
        self.assertEqual(self.claim("a", "tests", "phone", "--type", "test")[0], 0)
        self.assertEqual(self.cli("release", "--owner", "a")[0], 0)
        code, out, err = self.cli_split("history", "--days", "7", "--json")
        self.assertEqual(code, 0, out + err)
        w = json.loads(out)
        self.assertEqual(w["days"], 7)
        self.assertEqual(w["owners"]["a"]["jobs"], 1)
        self.assertIn("down_minutes", w)

    def test_add_and_remove(self):
        self.assertEqual(self.cli("add", "printer", "--note", "3D printer", "--process", "slicer")[0], 0)
        with open(os.path.join(self.home, "config.json")) as f:
            cfg = json.load(f)
        self.assertEqual(cfg["resources"]["printer"]["processes"], ["slicer"])
        self.assertEqual(self.cli("remove", "printer")[0], 0)

    def test_selftest(self):
        code, out = self.cli("selftest")
        self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
