"""Temporary: test_twelve_at_once_each_run_exactly_once itself, many times; every other time beside busy processors."""
import os
import subprocess
import sys
import time
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "tests"))
from test_v4_ticket_start import Answered  # noqa: E402
bad, n = 0, int(sys.argv[1])
for i in range(n):
    busy = [subprocess.Popen([sys.executable, "-c", "while True: pass"]) for _ in range(6 * (i % 2))]
    t = time.time()
    try:
        got = unittest.TextTestRunner(stream=open(os.devnull, "w")).run(Answered("test_twelve_at_once_each_run_exactly_once"))
    finally:
        [p.kill() for p in busy]
    bad += not got.wasSuccessful()
    print("%d: %s in %.0f s" % (i + 1, "ok" if got.wasSuccessful() else "FAILED", time.time() - t), flush=True)
    for _, text in got.errors + got.failures:
        print(text, flush=True)
print("%d times, %d jobs each: %d failed" % (n, 12, bad))
sys.exit(bad > 0)
