"""Studio Lock 4, milestone 1 (the compatibility floor). Run: python -m unittest discover tests
Each test uses a throwaway folder. Tests that need Studio Lock 3.0.0 load it from git (origin/main) when git and the
history are there, and skip otherwise."""
import importlib.util
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..")
SCRIPT = os.path.join(ROOT, "studio_lock.py")
sys.path.insert(0, ROOT)
import studio_lock  # noqa: E402


class Base(unittest.TestCase):
    def setUp(self):
        self.home = tempfile.mkdtemp(prefix="studio-lock-v4-")
        self.addCleanup(shutil.rmtree, self.home, True)
        self.env = dict(os.environ, STUDIO_LOCK_HOME=self.home, STUDIO_LOCK_CORES="16", STUDIO_LOCK_MEMORY_GB="64",
                        STUDIO_LOCK_FAKE_LIVE="cpu=10,avail=40,gpu=0", PATH="", STUDIO_LOCK_WSL_FORWARD="0")
        for k in ("STUDIO_LOCK_CONFIG", "STUDIO_LOCK_OWNER", "STUDIO_LOCK_BOARD", "STUDIO_LOCK_V4_OWNERS"):
            self.env.pop(k, None)
        with open(os.path.join(self.home, "config.json"), "w") as f:
            json.dump({"auto_detect": False, "machine": {"keep_cores": 4, "keep_memory_gb": 16}, "resources": {
                "phone": {"note": "test phone"}}}, f)
        self.pid = str(os.getpid())

    def cli(self, *args, env=None, script=SCRIPT):
        p = subprocess.run([sys.executable, script] + list(args), capture_output=True, text=True,
                           env=dict(self.env, **(env or {})), timeout=120)
        return p.returncode, p.stdout + p.stderr

    def claim(self, owner, job, *extra, env=None, script=SCRIPT):
        return self.cli("claim", *extra, "--owner", owner, "--job", job, "--minutes", "30", "--pid", self.pid,
                        env=env, script=script)

    def board(self):
        with open(os.path.join(self.home, "board.json"), encoding="utf-8") as f:
            return json.load(f)


class GraphicsCard(Base):
    def test_naming_gpu_as_a_resource_books_the_card(self):
        self.assertEqual(self.claim("a", "images", "gpu", "--cpu", "2", "--mem", "2")[0], 0)
        self.assertTrue(self.board()["holds"][0]["gpu"])
        code, out = self.claim("b", "render", "gpu", "--cpu", "2", "--mem", "2")
        self.assertEqual(code, 75, out)
        self.assertIn("graphics card is taken", out)


if __name__ == "__main__":
    unittest.main()
