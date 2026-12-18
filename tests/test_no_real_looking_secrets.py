"""No file in the repo holds a string shaped like a real secret (Dec 17, 2026 lesson).

A made-up Tailscale key in a redaction test matched the real key format exactly, so GitHub's secret scanning
reported it as a possible leaked secret. Tests that need such values build them at run time from pieces
(see MUST_REDACT in test_v4_integrations.py), so no scanner ever sees a whole one in a file."""
import os
import re
import subprocess
import unittest

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))

# Shapes that providers' secret scanning treats as real. Add one whenever a scanner flags a new kind.
SHAPES = [
    ("Tailscale key", r"tskey-[a-z]+-[A-Za-z0-9]+CNTRL-[A-Za-z0-9]{10,}"),
    ("GitHub token", r"\b(?:ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{36}\b"),
    ("GitHub fine-grained token", r"\bgithub_pat_[A-Za-z0-9_]{60,}"),
    ("Stripe live key", r"\b[rs]k_live_[A-Za-z0-9]{16,}"),
    ("AWS access key", r"\bAKIA[0-9A-Z]{16}\b"),
    ("Slack token", r"\bxox[abposr]-[A-Za-z0-9-]{10,}"),
    ("OpenAI key", r"\bsk-(?:proj-)?[A-Za-z0-9_-]{40,}"),
    ("Anthropic key", r"\bsk-ant-[A-Za-z0-9_-]{20,}"),
    ("Google API key", r"\bAIza[0-9A-Za-z_-]{35}\b"),
    ("private key block", r"-----BEGIN (?:RSA |EC |OPENSSH |DSA )?PRIVATE KEY-----"),
]


def tracked_files():
    try:
        out = subprocess.run(["git", "ls-files", "-z"], cwd=ROOT, capture_output=True, check=True).stdout
        return [os.path.join(ROOT, p) for p in out.decode("utf-8", "replace").split("\0") if p]
    except (OSError, subprocess.CalledProcessError):
        found = []
        for d, dirs, files in os.walk(ROOT):
            dirs[:] = [x for x in dirs if x not in (".git", "node_modules", "__pycache__")]
            found += [os.path.join(d, f) for f in files]
        return found


class NoRealLookingSecrets(unittest.TestCase):
    def test_no_file_holds_a_string_shaped_like_a_real_secret(self):
        hits = []
        for p in tracked_files():
            try:
                with open(p, encoding="utf-8", errors="ignore") as f:
                    text = f.read()
            except OSError:
                continue
            for name, rx in SHAPES:
                for m in re.finditer(rx, text):
                    line = text.count("\n", 0, m.start()) + 1
                    hits.append("%s:%d looks like a real %s" % (os.path.relpath(p, ROOT), line, name))
        self.assertEqual(hits, [], "build made-up secrets at run time from pieces instead:\n" + "\n".join(hits))

    def test_each_shape_still_catches_what_it_is_for(self):
        samples = {"Tailscale key": "tskey-auth-" + "kAbc" + "CNTRL-" + "Z" * 20,
                   "AWS access key": "AKIA" + "A" * 16,
                   "private key block": "-----BEGIN " + "PRIVATE KEY-----"}
        for name, rx in SHAPES:
            if name in samples:
                self.assertRegex(samples[name], rx, name)


if __name__ == "__main__":
    unittest.main()
