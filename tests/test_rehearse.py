"""The rollout rehearsal (tools/rehearse.py) runs end to end and passes: against Studio Lock 3.0.0 from git here, and
against the B7 kit's v3 file too when STUDIO_LOCK_KIT_V3 names it. Run: python -m unittest discover tests. It takes
about four minutes (both gates) and works only in its own folder in the system's temporary folder."""
import json
import os
import re
import shutil
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
REHEARSE = os.path.join(HERE, "..", "tools", "rehearse.py")


class Rehearsal(unittest.TestCase):
    def rehearse(self, *args):
        env = {k: v for k, v in os.environ.items() if not k.startswith(("STUDIO_", "PHONE_LOCK"))}
        env["PYTHONIOENCODING"] = "utf-8"       # read back as UTF-8: the result's path may hold any letters (on
                                                # Windows a pipe is the code page, which writes "?" for them)
        p = subprocess.run([sys.executable, REHEARSE, "--no-board"] + list(args), capture_output=True,
                           encoding="utf-8", errors="replace", env=env, timeout=2400, stdin=subprocess.DEVNULL)
        out = p.stdout + p.stderr
        m = re.search(r"Result: (.+result\.json)", out)
        if m and os.path.isfile(m.group(1)):
            with open(m.group(1), encoding="utf-8") as f:
                result = json.load(f)
            self.addCleanup(shutil.rmtree, os.path.dirname(m.group(1)), True)
        else:
            result = {}
        if "no Studio Lock 3 file" in out:
            self.skipTest("Studio Lock 3.0.0 is not in this checkout's git history")
        failed = "\n".join(x for x in out.splitlines() if x.lstrip().startswith("FAIL") and "FAILED" not in x)
        self.assertEqual(p.returncode, 0, "failed checks:\n%s\n\n%s" % (failed, out[-6000:]))   # the failed
        self.assertTrue(result.get("ok"), "failed checks:\n%s\n\n%s" % (failed, out[-6000:]))   # rows first
        self.assertGreaterEqual(len(result["rows"]), 70)               # both gates
        return result

    def test_against_studio_lock_3(self):
        r = self.rehearse()
        self.assertEqual(r["gates"], ["base", "all"])
        self.assertFalse(any(i["kit"] for i in r["info"].values()))

    def test_against_the_kits_v3(self):
        kit = os.environ.get("STUDIO_LOCK_KIT_V3")
        if not kit or not os.path.isfile(kit):
            self.skipTest("set STUDIO_LOCK_KIT_V3 to the internal kit's v3 file to run this")
        r = self.rehearse("--v3", kit)
        self.assertTrue(all(i["kit"] for i in r["info"].values()))


if __name__ == "__main__":
    unittest.main()
