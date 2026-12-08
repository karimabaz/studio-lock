"""Tests for Studio Lock. Run from the repository folder: python -m unittest discover tests"""
import contextlib
import datetime
import io
import json
import os
import socket
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))
import studio_lock as sl  # noqa: E402


def run(*args):
    out = io.StringIO()
    with contextlib.redirect_stdout(out):
        code = sl.main(list(args))
    return code, out.getvalue()


class StudioLockTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        os.environ["STUDIO_LOCK_HOME"] = self.tmp.name
        os.environ.pop("STUDIO_LOCK_CONFIG", None)
        os.environ.pop("STUDIO_LOCK_OWNER", None)
        with open(os.path.join(self.tmp.name, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "wait_seconds": 0.05, "resources": {"gpu": {}, "test-device": {}}}, f)

    def tearDown(self):
        self.tmp.cleanup()

    def slip(self, name):
        return os.path.join(self.tmp.name, "locks", name + ".lock")

    def test_free_then_claim_then_release(self):
        self.assertEqual(run("status", "gpu")[0], 0)
        self.assertEqual(run("claim", "gpu", "--owner", "a", "--job", "j", "--minutes", "5", "--pid", str(os.getpid()))[0], 0)
        self.assertEqual(run("status", "gpu")[0], 1)
        run("release", "gpu", "--owner", "a")
        self.assertFalse(os.path.exists(self.slip("gpu")))

    def test_second_owner_is_blocked_and_cannot_release(self):
        run("claim", "gpu", "--owner", "a", "--job", "j", "--minutes", "5", "--pid", str(os.getpid()))
        code, out = run("claim", "gpu", "--owner", "b", "--job", "k", "--minutes", "5", "--no-wait")
        self.assertEqual(code, 2)
        self.assertIn("signed out by a", out)
        run("release", "gpu", "--owner", "b")
        self.assertTrue(os.path.exists(self.slip("gpu")))

    def test_claim_is_all_or_nothing(self):
        run("claim", "test-device", "--owner", "a", "--job", "j", "--minutes", "5", "--pid", str(os.getpid()))
        code, _ = run("claim", "gpu", "test-device", "--owner", "b", "--job", "k", "--minutes", "5", "--no-wait")
        self.assertEqual(code, 2)
        self.assertFalse(os.path.exists(self.slip("gpu")))  # b's half claim was given back

    def test_dead_process_slip_is_cleared(self):
        os.makedirs(os.path.dirname(self.slip("gpu")), exist_ok=True)
        with open(self.slip("gpu"), "w") as f:
            json.dump({"owner": "gone", "job": "crashed", "started": sl.now().isoformat(),
                       "expected_minutes": 5, "pid": 999999, "host": socket.gethostname()}, f)
        code, out = run("claim", "gpu", "--owner", "b", "--job", "k", "--minutes", "5", "--pid", str(os.getpid()), "--no-wait")
        self.assertEqual(code, 0)
        self.assertIn("cleared a stale slip", out)

    def test_overdue_slip_is_cleared(self):
        os.makedirs(os.path.dirname(self.slip("gpu")), exist_ok=True)
        old = (sl.now() - datetime.timedelta(hours=5)).isoformat()
        with open(self.slip("gpu"), "w") as f:
            json.dump({"owner": "elsewhere", "job": "long", "started": old,
                       "expected_minutes": 30, "pid": 1, "host": "another-computer"}, f)
        self.assertEqual(run("status", "gpu")[0], 0)

    def test_run_signs_back_in_even_when_the_command_fails(self):
        code, _ = run("run", "gpu", "--owner", "a", "--job", "j", "--minutes", "1", "--",
                      sys.executable, "-c", "import sys; sys.exit(3)")
        self.assertEqual(code, 3)
        self.assertFalse(os.path.exists(self.slip("gpu")))

    def test_waiting_claim_gets_it_after_release(self):
        run("claim", "gpu", "--owner", "a", "--job", "j", "--minutes", "5", "--pid", str(os.getpid()))
        code, out = run("claim", "gpu", "--owner", "b", "--job", "k", "--minutes", "5", "--timeout", "0.003")
        self.assertEqual(code, 2)
        self.assertIn("waiting", out)

    def test_bad_resource_name_is_refused(self):
        with self.assertRaises(SystemExit):
            run("status", "../etc")

    def test_status_json(self):
        code, out = run("status", "gpu", "--json")
        self.assertEqual(json.loads(out)["gpu"]["free"], True)


    def test_parse_adb(self):
        out = ("List of devices attached\n"
               "ABC123  device usb:1-1 product:x model:Pixel_9 device:y transport_id:1\n"
               "XYZ  unauthorized usb:1-2\n")
        self.assertEqual(sl.parse_adb(out), [("ABC123", "Pixel_9")])

    def test_detection_adds_but_never_overwrites_your_entries(self):
        cfg = os.path.join(self.tmp.name, "config.json")
        with open(cfg, "w") as f:
            json.dump({"resources": {"ollama": {"note": "mine", "processes": ["my-word"]}}}, f)
        fake = {"ollama": {"note": "found", "processes": ["ollama"], "auto": True},
                "phone-pixel-9": {"note": "Android", "adb_serial": "ABC123", "auto": True}}
        real = sl.detect
        sl.detect = lambda: fake
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                added, _ = sl.merge_detected(cfg)
        finally:
            sl.detect = real
        data = json.load(open(cfg))
        self.assertEqual(added, ["phone-pixel-9"])
        self.assertEqual(data["resources"]["ollama"]["note"], "mine")

    def test_add_a_tool_detection_missed(self):
        run("add", "my-renderer", "--process", "myrender", "--note", "A renderer")
        data = json.load(open(os.path.join(self.tmp.name, "config.json")))
        self.assertEqual(data["resources"]["my-renderer"]["processes"], ["myrender"])
        self.assertEqual(run("status", "my-renderer")[0], 0)


if __name__ == "__main__":
    unittest.main()
