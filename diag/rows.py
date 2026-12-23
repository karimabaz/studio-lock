"""Temporary: how many history rows survive when several programs log at the same moment (log_event as it is)."""
import json
import os
import subprocess
import sys
import tempfile
import time

LIB = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..")
for programs, rows, pause in ((12, 50, 0.0), (12, 20, 0.05), (4, 20, 0.05), (2, 20, 0.05)):
    home = tempfile.mkdtemp()
    code = ("import sys, time; sys.path.insert(0, %r); import studio_lock as sl\nwhile time.time() < %r: pass\n"
            "for i in range(%d): sl.log_event('probe', n=int(sys.argv[1]) * 1000 + i); time.sleep(%r)" % (
                LIB, time.time() + 12, rows, pause))
    ps = [subprocess.Popen([sys.executable, "-c", code, str(n)], env=dict(os.environ, STUDIO_LOCK_HOME=home))
          for n in range(programs)]
    [p.wait() for p in ps]
    got, broken = set(), 0
    with open(os.path.join(home, "history.jsonl"), encoding="utf-8", errors="replace") as f:
        for line in f:
            try:
                got.add(json.loads(line)["n"])
            except (ValueError, KeyError, TypeError):
                broken += 1
    print("%d programs, %d rows each, %.2f s apart: %d of %d rows kept, %d broken lines" % (
        programs, rows, pause, len(got), programs * rows, broken), flush=True)
