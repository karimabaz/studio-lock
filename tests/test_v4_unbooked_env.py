"""A job that runs unbooked (Studio Lock's own trouble, a broken config, a full disk) gets the same environment as a
booked one: job_env(), never Studio Lock's own hand-offs. Run: python -m unittest discover tests."""
import json
import os
import subprocess
import sys
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests


class UnbookedJobEnvironment(Base):
    def test_a_broken_config_runs_the_job_with_job_env(self):
        with open(os.path.join(self.home, "config.json"), "w") as f:
            f.write("{not json")
        code, out = self.cli("run", "--owner", "a", "--job", "x", "--minutes", "1", "--", sys.executable, "-c",
                             "import os; print('LEAK' if 'STUDIO_LOCK_TICKET_NEXT' in os.environ else 'CLEAN')",
                             env={"STUDIO_LOCK_TICKET_NEXT": "abc"})
        self.assertIn("ran unbooked", out)
        self.assertEqual(code, 0, out)
        self.assertIn("CLEAN", out)


if __name__ == "__main__":
    unittest.main()
