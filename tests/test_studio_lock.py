"""Studio Lock 3 tests. Run: python -m unittest discover tests
Each test runs the real command line against a throwaway folder, with the machine's size and load pinned so results
don't depend on the computer running the tests. Studio Lock 4's rules are the default since 4.0.0-beta.1; these tests
keep Studio Lock 3's rules on with STUDIO_LOCK_V4_OWNERS=none, the documented way back (docs/ROLLOUT.md)."""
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
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

HERE = os.path.dirname(os.path.abspath(__file__))
SCRIPT = os.path.join(HERE, "..", "studio_lock.py")
sys.path.insert(0, os.path.join(HERE, ".."))
import studio_lock  # noqa: E402


class StudioLock(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-test-")
        self.addCleanup(__import__("shutil").rmtree, self.home, True)
        self.addCleanup(__import__("shutil").rmtree, self.home + "-private", True)   # its private folder
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", PATH="",  # no adb, no detection noise
                        STUDIO_LOCK_V4_OWNERS="none")                            # Studio Lock 3's rules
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

    def test_mode_comes_first(self):
        self.cli("mode", "using")
        self.assertEqual(self.claim("a", "build", "--type", "build")[0], 75)
        self.assertEqual(self.claim("b", "screens", "--type", "capture")[0], 0)
        self.cli("mode", "paused")
        self.assertIn("paused", self.claim("c", "screens", "--type", "capture")[1])
        self.assertEqual(self.cli("mode", "normal", env=dict(self.env, CLAUDECODE="1"))[0], 1)  # only the person
        old = dict(os.environ)
        os.environ.update(self.env)
        try:
            studio_lock.set_mode("normal", by="the person")         # as the person's own terminal would
        finally:
            os.environ.clear()
            os.environ.update(old)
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
        with socket.socket() as s:                      # a port nothing holds (another test's dashboard may still
            s.bind(("127.0.0.1", 0))                    # hold one picked from this process's id)
            port = s.getsockname()[1]
        out = tempfile.NamedTemporaryFile("w+", suffix=".log", dir=self.home, delete=False)
        out.close()
        with open(out.name, "w") as f:
            p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--foreground", "--port", str(port)], env=self.env,
                                 stdout=f, stderr=subprocess.STDOUT)
        try:
            base = "http://127.0.0.1:%d" % port
            key, page = "", ""
            for _ in range(300):                        # the page's key, from the printed address
                with open(out.name) as f:
                    printed = f.read()
                if "/?t=" in printed:
                    key = printed.split("/?t=", 1)[1].split()[0]
                    try:
                        page = urllib.request.urlopen(base + "/?t=" + key, timeout=2).read().decode()
                        break
                    except OSError:
                        pass
                time.sleep(0.1)
            with open(out.name) as f:
                printed = f.read()
            self.assertIn("The bench", page, printed)
            for route, headers in (("/", {}), ("/?t=wrong", {}), ("/api/status", {}),
                                   ("/api/status", {"x-studio-token": "wrong"})):
                with self.assertRaises(urllib.error.HTTPError):      # every route needs the key
                    urllib.request.urlopen(urllib.request.Request(base + route, headers=headers), timeout=5)
            got = urllib.request.urlopen(urllib.request.Request(base + "/api/status", headers={
                "x-studio-token": key}), timeout=5).read()
            self.assertIn("running", json.loads(got))
            self.assertNotIn("idle_seconds", got.decode())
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

    def test_parse_adb(self):
        out = "List of devices attached\nABC123 device usb:1-1 model:Pixel_9 device:x\nXYZ offline\n"
        self.assertEqual(studio_lock.parse_adb(out), [("ABC123", "Pixel_9")])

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
