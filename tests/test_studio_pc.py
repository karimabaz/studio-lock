"""The B7 studio PC: its launchers and words go on working, and a version can be changed, or changed back, while jobs run."""
import json
import os
import shutil
import subprocess
import unittest

from helpers import PYTHON, ROOT, OwnFolder, python

from studiolock import __version__, studio_pc

LAUNCHER = """import os, runpy, sys
SHARED = %r
os.environ["STUDIO_APP"], os.environ["STUDIO_KIND"] = %r, "professional"
sys.argv[0] = SHARED
runpy.run_path(SHARED, run_name="__main__")
"""                                                     # what each app has as its tools/studio_lock.py
SLEEP = "import sys, time; time.sleep(float(sys.argv[1])); print('slept')"
FULL = "origin/claude/full-v4-on-the-pc"                # the full version 4 as it is on the studio PC


def git_file(name):
    done = subprocess.run(["git", "-C", ROOT, "show", "%s:%s" % (FULL, name)], stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    return done.stdout if done.returncode == 0 else None


class Words(unittest.TestCase):
    def test_the_kits_words_become_studio_locks_own(self):
        for kit, own in (("--for pc run --job x --minutes 5 -- npm test", "run --job x --minutes 5 -- npm test"),
                         ("run --for phone --job x --minutes 5 ./go.sh --fast", "run phone --job x --minutes 5 -- ./go.sh --fast"),
                         ("--for=phone claim --job x --pid 7", "claim phone --job x --pid 7"),
                         ("owner paused --hours 2", "mode paused --hours 2"), ("waits --days 3", "history --days 3"),
                         ("version", "--version"), ("--for phone status", "_phone"),
                         ("--for phone down --why broken", "down phone --why broken"), ("down lab --why x", "down lab --why x"),
                         ("--for phone release", "release --thing phone"), ("--for pc release", "release --not-thing phone"),
                         ("run port-3000 -- a --for b", "run port-3000 -- a --for b"), ("status --json", "status --json")):
            self.assertEqual(" ".join(studio_pc.translate(kit.split())), own)


class OnThePC(OwnFolder):
    def setUp(self):
        super().setUp()
        self.shared = self.path("shared", "studio_lock.py")
        os.makedirs(self.path("shared"))
        with open(self.shared, "w") as file:            # the file every project calls until today
            file.write("print('the file from before')")
        self.put()
        self.put("--door", "before")
        self.put("--use", __version__, "--place", "studio_pc")
        with open(self.path("launcher.py"), "w") as file:
            file.write(LAUNCHER % (self.shared, "Palm Garden"))
        os.environ["STUDIO_DIR"] = self.path("B7Dev")
        del os.environ["STUDIO_LOCK_HOME"]

    def put(self, *words):
        subprocess.run([PYTHON, os.path.join(ROOT, "rollout", "put_in_place.py"), self.path("shared")] + list(words), check=True,
                       stdout=subprocess.DEVNULL)

    def app(self, *words, **more):
        return self.sl(*words, program=self.path("launcher.py"), **more)

    def board(self):
        try:
            with open(self.path("B7Dev", "studio_board.json"), encoding="utf-8") as file:
                return json.load(file)
        except (OSError, ValueError):
            return {"holds": [], "queue": []}

    def test_the_door_and_the_version_are_two_steps_and_both_go_back(self):
        shared, before = self.path("other"), "print('the file from before')"
        os.makedirs(shared)
        with open(os.path.join(shared, "studio_lock.py"), "w", newline="\r\n") as file:
            file.write(before + "\n")
        put = [PYTHON, os.path.join(ROOT, "rollout", "put_in_place.py"), shared]

        def step(*words):
            return subprocess.run(put + list(words), stdout=subprocess.PIPE, stderr=subprocess.STDOUT)

        def starts():
            return self.sl("--version", program=os.path.join(shared, "studio_lock.py"))[1].strip()
        self.assertEqual((step().returncode, starts()), (0, "the file from before"))
        refused = step("--use", __version__)                # it would change nothing, so it must not say it did
        self.assertNotEqual(refused.returncode, 0)
        self.assertIn(b"nothing changed", refused.stdout)
        self.assertEqual((step("--door", "before").returncode, starts()), (0, "the file from before"))
        self.assertNotEqual(step("--door", "again").returncode, 0)
        self.assertEqual((step("--use", __version__).returncode, starts()), (0, "studio_lock " + __version__))
        self.assertNotEqual(step("--use", "none").returncode, 0)
        self.assertEqual((step("--use", "before").returncode, starts()), (0, "the file from before"))
        os.remove(os.path.join(shared, "versions", "current.txt"))
        self.assertIn("no version is chosen", starts())

    def test_a_launchers_job_runs_on_the_shared_board_under_the_apps_name(self):
        look = "import json, os, sys; print(sorted(name for name in os.environ if name.startswith('STUDIO_LOCK')))"
        code, out = self.app("--for", "pc", "run", "--job", "check", "--minutes", "5", "--type", "test", "--cpu", "0", "--",
                             *python(look))
        self.assertEqual((code, out.strip()), (0, "['STUDIO_LOCK_GROUPS', 'STUDIO_LOCK_JOB']"), "a job inherited Studio Lock's own places")
        with open(self.path("B7Dev", "studio_history.jsonl")) as file:
            row = json.loads(file.readlines()[-1])
        self.assertEqual((row["app"], row["job"], row["outcome"]), ("Palm Garden", "check", "ok"))

    def test_the_phone_and_its_own_words(self):
        self.assertEqual(self.app("--for", "phone", "status")[0], 0)
        self.assertEqual(self.app("--for", "phone", "claim", "--job", "x", "--minutes", "5", "--pid", os.getpid())[0], 0)
        self.assertEqual(self.app("--for", "phone", "status")[0], 1)
        self.assertEqual(self.app("--for", "phone", "run", "--wait", "0", "--job", "y", "--minutes", "1", *python("pass"))[0], 75)
        self.app("--for", "pc", "release")
        self.assertEqual(self.app("--for", "phone", "status")[0], 1)
        self.app("--for", "phone", "release")
        self.assertEqual(self.app("--for", "phone", "status")[0], 0)

    @unittest.skipIf(os.name == "nt", "there the question would open on a real screen")
    def test_the_kits_owner_word_asks_like_mode_does(self):
        self.assertEqual(self.app("owner", "paused")[0], 0)
        code, out = self.app("--for", "pc", "owner")
        self.assertEqual((code, "is on paused" in out), (0, True), out)
        self.assertEqual(self.app("owner", "paused", "--hours", "0.0001")[0], 1)
        self.assertEqual(self.app("owner", "normal")[0], 1)
        self.assertEqual(self.app("run", "--wait", "0", "--job", "x", "--", *python("pass"))[0], 75)

    def test_a_ticket_from_a_launcher_runs_on_the_same_board(self):
        code, out = self.app("start", "phone", "--json", "--", *python(SLEEP, 1))
        self.assertEqual(code, 0, out)
        self.until(lambda: any(hold.get("ticket") for hold in self.board()["holds"]))
        code, out = self.app("ticket", "status", json.loads(out)["ticket"], "--wait", 30)
        self.assertEqual(code, 0, out)

    def test_a_job_keeps_running_when_the_version_changes_and_changes_back(self):
        program, front, make = (git_file(name) for name in ("studio_lock.py", "rollout/kit/kit_front.py",
                                                            "rollout/kit/make_kit_file.py"))
        if not program or not front or not make:
            self.skipTest("the full version isn't in this copy of the repository")
        for name, data in (("full.py", program), ("front.py", front), ("make.py", make)):
            with open(self.path(name), "wb") as file:
                file.write(data)
        subprocess.run([PYTHON, self.path("make.py"), "--v4", self.path("full.py"), "--front", self.path("front.py"), "--out",
                        self.path("kit.py"), "--owners", "*"], check=True, stdout=subprocess.DEVNULL)
        os.makedirs(self.path("shared", "versions", "4-full"))
        shutil.copyfile(self.path("kit.py"), self.path("shared", "versions", "4-full", "studio_lock.py"))
        words = ("--for", "phone", "run", "--wait", "0", "--job")
        for first, then in ((("4-full", ""), (__version__, "studio_pc")), ((__version__, "studio_pc"), ("4-full", ""))):
            self.put("--use", first[0], "--place", first[1])
            job = self.popen(*words, "long", "--minutes", "5", "--", *python(SLEEP, 8), program=self.path("launcher.py"))
            self.until(lambda: any(hold["job"] == "long" and hold.get("job_pid" if first[0] == __version__ else "id")
                                   for hold in self.board()["holds"]), 60)
            self.put("--use", then[0], "--place", then[1])
            code, out = self.app(*words, "second", "--minutes", "1", "--", *python("pass"))
            self.assertEqual(code, 75, "%s didn't see the job of %s: %s" % (then[0], first[0], out))
            self.assertEqual(job.wait(60), 0)
            self.assertIn(b"slept", job.stdout.read())
            self.assertEqual([hold for hold in self.board()["holds"] if hold["job"] == "long"], [])
            code, out = self.app(*words, "third", "--minutes", "1", "--", *python("pass"))
            self.assertEqual(code, 0, out)


if __name__ == "__main__":
    unittest.main()
