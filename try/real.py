"""Do real browsers and Godot still start inside a job, which may not be left now?"""
import glob, os, subprocess, sys, tempfile, urllib.request, zipfile
root = os.path.abspath(sys.argv[1]); lock = os.path.join(root, "studio_lock.py"); py = sys.executable
work = os.environ["RUNNER_TEMP"]; os.chdir(work)
env = dict(os.environ, STUDIO_LOCK_HOME=tempfile.mkdtemp())
def go(name, *command):
    for way, start in (("alone", []), ("in a job", [py, lock, "run", "--job", name, "--"])):
        try:
            done = subprocess.run(start + list(command), env=env, capture_output=True, text=True, timeout=240)
            print("%-28s %-9s exit %s %s" % (name, way, done.returncode, (done.stdout + done.stderr).strip()[-160:].replace("\n", " / ")), flush=True)
        except Exception as error:
            print(name, way, repr(error)[:200], flush=True)
if not os.path.exists("node_modules"):
    subprocess.run("npm init -y >NUL && npm i -s playwright && npx playwright install chromium firefox webkit", shell=True, check=True, stdout=subprocess.DEVNULL)
open("open.cjs", "w").write('''const p = require("playwright"); (async () => { const b = await p[process.argv[2]].launch({ headless: process.argv[3] !== "shown" });
const page = await b.newPage(); await page.setContent("<h1>hello</h1>"); console.log(await page.textContent("h1"), b.version()); await b.close(); })().catch((e) => { console.log(e.message); process.exit(1); });''')
node = subprocess.run("where node", shell=True, capture_output=True, text=True).stdout.split("\n")[0].strip()
for browser in ("chromium", "firefox", "webkit"):
    for how in ("hidden", "shown"):
        go(browser + " " + how, node, "open.cjs", browser, how)
try:
    if not glob.glob("Godot*console.exe"):
        urllib.request.urlretrieve("https://github.com/godotengine/godot/releases/download/4.4.1-stable/Godot_v4.4.1-stable_win64.exe.zip", "godot.zip")
        zipfile.ZipFile("godot.zip").extractall(".")
    godot = os.path.abspath(glob.glob("Godot*console.exe")[0])
    open("t.gd", "w").write('extends SceneTree\nfunc _init():\n\tvar out = []\n\tvar code = OS.execute("cmd", ["/c", "echo child"], out)\n\tvar pid = OS.create_process("cmd", ["/c", "echo made"])\n\tprint("execute ", code, " ", out, " create_process ", pid > 0)\n\tquit(0)\n')
    go("godot runs a child", godot, "--headless", "--script", os.path.abspath("t.gd"))
except Exception as error:
    print("godot", repr(error)[:300])
go("git bash background", r"C:\Program Files\Git\bin\bash.exe", "-lc", "sleep 1 & git --version; wait; echo over")
go("powershell start-process", "powershell", "-NoProfile", "-Command", "(Start-Process cmd -ArgumentList '/c exit 3' -Wait -PassThru).ExitCode")
