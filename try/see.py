"""What does Studio Lock measure for a job that uses 1 GB for 12 seconds, started in the ways agents start things?"""
import json, os, shutil, subprocess, sys, tempfile
here = os.path.dirname(os.path.abspath(__file__)); lock = os.path.join(os.path.dirname(here), "studio_lock.py")
py, eat = sys.executable.replace("\\", "/"), os.path.join(here, "eat.py").replace("\\", "/")
git = r"C:\Program Files\Git"
os.chdir(tempfile.mkdtemp())
open("package.json", "w").write(json.dumps({"scripts": {"eat": "node go.mjs"}}))
open("go.mjs", "w").write('import { spawnSync } from "node:child_process"; const r = spawnSync(%s, [%s, "1", "12"], { stdio: "inherit" }); process.exit(r.status);' % (json.dumps(py), json.dumps(eat)))
ways = {
    "plain": [py, eat, "1", "12"],
    "npm": ["npm", "run", "eat"],
    "npm -s": ["npm", "run", "-s", "eat"],
    "cmd /c npm": ["cmd", "/c", "npm run eat"],
    "powershell npm": ["powershell", "-NoProfile", "-Command", "npm run eat"],
}
for name, bash in (("bin/bash", git + r"\bin\bash.exe"), ("usr/bin/bash", git + r"\usr\bin\bash.exe")):
    ways[name + " exec"] = [bash, "-c", "'%s' '%s' 1 12" % (py, eat)]
    ways[name + " then"] = [bash, "-c", "'%s' '%s' 1 12 > log.txt 2>&1; echo done" % (py, eat)]
    ways[name + " npm"] = [bash, "-lc", "npm run eat > log.txt 2>&1; echo done"]
    ways[name + " pipe"] = [bash, "-lc", "npm run eat 2>&1 | tail -5"]
    ways[name + " &"] = [bash, "-c", "'%s' '%s' 1 12 & wait" % (py, eat)]
for name, command in ways.items():
    home = tempfile.mkdtemp()
    env = dict(os.environ, STUDIO_LOCK_HOME=home)
    done = subprocess.run([py, lock, "run", "--"] + command, env=env, capture_output=True, text=True, timeout=120)
    rows = []
    for folder, _, files in os.walk(home):
        rows += [json.loads(line) for file in files if file.endswith(".jsonl") for line in open(os.path.join(folder, file), encoding="utf-8")]
    row = [r for r in rows if r.get("kind") == "released"][-1:]
    print("%-22s exit %s  measured %s GB in %s min" % (name, done.returncode, row and row[0].get("peak_mem_gb"), row and row[0].get("held_minutes")), done.stderr[-200:].strip(), flush=True)
