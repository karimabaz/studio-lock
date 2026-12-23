"""Temporary: test_v4_append many times, on the code in the folder named (this one by default)."""
import collections
import os
import sys
import unittest

sys.path.insert(0, os.path.abspath(os.path.join(sys.argv[2] if len(sys.argv) > 2 else ".", "tests")))
import test_v4_append  # noqa: E402
print("code:", test_v4_append.sl.__file__)
count = collections.Counter()
for _ in range(int(sys.argv[1])):
    got = unittest.TextTestRunner(stream=open(os.devnull, "w")).run(unittest.defaultTestLoader.loadTestsFromModule(test_v4_append))
    count["tests run"] += got.testsRun
    count["skipped"] += len(got.skipped)
    for t, text in got.errors + got.failures:
        count["FAILED " + str(t).split(" (")[0] + " " + str(t).split(")")[-1]] += 1
        if sum(count.values()) - count["tests run"] < 12:
            print(text[-700:], flush=True)
print(dict(count))
# again, with the refusal test
# and with every test
