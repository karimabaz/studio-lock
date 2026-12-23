"""What the tests share: a Studio Lock folder of their own, and ways to start the real program in it."""
import contextlib
import json
import os
import shutil
import subprocess
import sys
import tempfile
import time
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PROGRAM = os.path.join(ROOT, "studio_lock.py")
SMALL_COMPUTER = os.path.join(ROOT, "tests", "small_computer.py")
PYTHON = sys.executable
sys.path.insert(0, ROOT)
SLEEP = "import sys, time; time.sleep(float(sys.argv[1]))"      # code for python(): its first word is how long
NOTE = "import sys; open(sys.argv[1], 'a').write(sys.argv[2] + '\\n')"         # adds its second word to a file


class OwnFolder(unittest.TestCase):
    """Each test gets an empty Studio Lock folder; what it left running is ended afterwards."""

    def setUp(self):
        self.home = os.path.realpath(tempfile.mkdtemp(prefix="studio-lock-test-"))
        self.kept = dict(os.environ)
        for name in list(os.environ):
            if name.startswith("STUDIO_"):
                del os.environ[name]
        os.environ["STUDIO_LOCK_HOME"] = self.home
        self.started = []

    def tearDown(self):
        for child in self.started:
            with contextlib.suppress(OSError):
                child.kill()
            child.wait()
            for stream in (child.stdout, child.stderr):
                if stream:
                    stream.close()
        os.environ.clear()
        os.environ.update(self.kept)
        shutil.rmtree(self.home, ignore_errors=True)

    def path(self, *names):
        return os.path.join(self.home, *names)

    def popen(self, *words, program=PROGRAM, **env):
        child = subprocess.Popen([PYTHON, program] + [str(word) for word in words], stdout=subprocess.PIPE,
                                 stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL, env=dict(os.environ, **env))
        self.started.append(child)
        return child

    def sl(self, *words, program=PROGRAM, seconds=120, **env):
        """(exit code, what it printed) of one Studio Lock command."""
        child = self.popen(*words, program=program, **env)
        out = child.communicate(timeout=seconds)[0].decode("utf-8", "replace")
        return child.returncode, out

    def board(self):
        for _ in range(100):
            try:
                with open(self.path("board.json"), encoding="utf-8") as file:
                    return json.load(file)
            except (OSError, ValueError):
                time.sleep(0.02)
        return {"holds": [], "queue": [], "down": {}}

    def history(self, kind="released"):
        try:
            with open(self.path("history.jsonl"), encoding="utf-8") as file:
                return [row for row in map(json.loads, file) if row["kind"] == kind]
        except FileNotFoundError:
            return []

    def until(self, true, seconds=30, what="it never happened"):
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            found = true()
            if found:
                return found
            time.sleep(0.05)
        self.fail(what)


def python(code, *words):
    """A command that runs this Python code."""
    return [PYTHON, "-c", code] + [str(word) for word in words]
