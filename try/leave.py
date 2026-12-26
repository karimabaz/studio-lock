"""Programs that ask to leave the job object, and Studio Lock's own `start` from inside a running job."""
import json, os, subprocess, sys, tempfile, time
root = os.path.abspath(sys.argv[1]); lock = os.path.join(root, "studio_lock.py"); py = sys.executable
home = tempfile.mkdtemp(); env = dict(os.environ, STUDIO_LOCK_HOME=home); folder = tempfile.mkdtemp()
ask = os.path.join(folder, "ask.py")
open(ask, "w").write('''import subprocess, sys
try:
    print("leaves:", subprocess.run([sys.executable, "-c", "print(1)"], creationflags=0x01000000).returncode)
except OSError as error:
    print("may not leave:", error)
''')
print(root); print(subprocess.run([py, lock, "run", "--", py, ask], env=env, capture_output=True, text=True).stdout)
inner = os.path.join(folder, "inner.py"); mark = os.path.join(folder, "mark.txt")
open(inner, "w").write("import time; time.sleep(6); open(%r, 'w').write('done')" % mark)
outer = os.path.join(folder, "outer.py")
open(outer, "w").write("import subprocess, sys, time; print(subprocess.run([%r, %r, 'start', '--', %r, %r], capture_output=True, text=True).stdout); time.sleep(1)" % (py, lock, py, inner))
print(subprocess.run([py, lock, "run", "--", py, outer], env=env, capture_output=True, text=True).stdout)
time.sleep(12); print("the ticket's job outlived the job it was started from:", os.path.exists(mark))
for line in open(os.path.join(home, "history.jsonl"), encoding="utf-8"):
    row = json.loads(line); print({k: row.get(k) for k in ("kind", "job", "outcome", "exit_code", "held_minutes", "peak_mem_gb")})
