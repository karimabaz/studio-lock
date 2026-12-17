"""Studio Lock 4, dashboard integrations: the report as Prometheus text and plain text, --out written in one go,
/metrics on the local dashboard, and `integrate` (the person adds, anyone removes; the service runs each signed one
with the redacted report on its input, no shell, a scrubbed environment, a time limit, one run at a time, backoff and
an on-change debounce). Run: python -m unittest discover tests. Each test uses a throwaway folder and stops every
process it started."""
import contextlib
import io
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl, SCRIPT  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

STABLE_NAMES = {   # the documented metric names (INTEGRATE.md): renaming one breaks people's dashboards
    "studio_lock_info", "studio_lock_report_time_seconds", "studio_lock_cores_total", "studio_lock_cores_kept",
    "studio_lock_cores_budget", "studio_lock_cores_booked", "studio_lock_cores_free", "studio_lock_memory_total_bytes",
    "studio_lock_memory_kept_bytes", "studio_lock_memory_budget_bytes", "studio_lock_memory_booked_bytes",
    "studio_lock_memory_free_bytes", "studio_lock_memory_available_bytes", "studio_lock_cpu_percent",
    "studio_lock_gpu_booked", "studio_lock_jobs_running", "studio_lock_jobs_waiting", "studio_lock_jobs_paused",
    "studio_lock_wait_longest_seconds", "studio_lock_mode", "studio_lock_guard_mode", "studio_lock_guard_level",
    "studio_lock_lockdown", "studio_lock_service_running", "studio_lock_device_busy", "studio_lock_device_down"}

SAMPLE = re.compile(r'^([a-zA-Z_:][a-zA-Z0-9_:]*)(?:\{(.*)\})? (\S+)$')
LABEL = re.compile(r'([a-zA-Z_][a-zA-Z0-9_]*)="((?:[^"\\]|\\.)*)"(?:,|$)')


def parse_prometheus(text):
    """A tiny parser for the text exposition format: {name: [(labels, value)]}. Fails on anything out of shape:
    a sample before its HELP and TYPE, a family split in two, a bad label or value."""
    families, current, order = {}, None, []
    for line in text.splitlines():
        if not line:
            continue
        if line.startswith("# HELP "):
            name = line.split()[2]
            assert name not in families, "family %s appears twice" % name
            families[name], current = [], name
            order.append(name)
            continue
        if line.startswith("# TYPE "):
            _, _, name, kind = line.split()
            assert name == current and kind == "gauge", line
            continue
        assert not line.startswith("#"), line
        m = SAMPLE.match(line)
        assert m, "not a sample: %r" % line
        name, labels, value = m.groups()
        assert name == current, "%s outside its family" % name
        got, rest = {}, labels or ""
        while rest:
            lm = LABEL.match(rest)
            assert lm, "bad labels: %r" % labels
            got[lm.group(1)] = lm.group(2).replace('\\"', '"').replace("\\n", "\n").replace("\\\\", "\\")
            rest = rest[lm.end():]
        families[name].append((got, float(value)))
    return families


def read(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def value(fam, **labels):
    return next(v for got, v in fam if all(got.get(k) == x for k, x in labels.items()))


class InHome(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._INTEG.update(runs={}, stamp=None, list=[], loaded=0.0, pic=None, pic_t=0.0, pic_n=0, seen={}, warned={},
                         started={}, swept=0.0)
        sl._REVOKED_SEEN.clear()
        self.addCleanup(sl.integrations_stop)
        self.out = tempfile.mkdtemp(prefix="studio-lock-out-")   # outside Studio Lock's own folder
        self.addCleanup(shutil.rmtree, self.out, True)
        self.scripts = tempfile.mkdtemp(prefix="studio-lock-scripts-")
        self.addCleanup(shutil.rmtree, self.scripts, True)
        for name, value in (("service_installed", True), ("service_install_now", [])):   # never the real service
            patch = mock.patch.object(sl, name, mock.Mock(return_value=value))
            patch.start()
            self.addCleanup(patch.stop)
        self.cfg = sl.load_config(sl.config_path())

    def add(self, name, command=None, **more):
        """An integration the person added (their confirmation mocked)."""
        a = mock.Mock(name=name, yes=False, every=more.pop("every", 60), on_change=more.pop("on_change", False),
                      timeout=more.pop("timeout", 20), cwd=more.pop("cwd", self.cwd), out=more.pop("out", None),
                      format=more.pop("format", "json"))
        a.name = name
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            code = sl.integrate_add(a, command or [])
        self.assertEqual(code, 0, said.getvalue())
        return next(e for n, e, p in sl.load_integrations() if n == name)

    def raw(self):
        with open(sl.integrations_path(), encoding="utf-8") as f:
            return json.load(f)

    def write_raw(self, d):
        sl.write_json(sl.integrations_path(), d)

    def py(self, code, *args):
        """The plain shape: python -I SCRIPT ARGS, the code in a script file of its own. A path in the output folder is
        passed as "out:PATH" (a file the script writes must not be named on the line: it would count as changed)."""
        p = os.path.join(self.scripts, "s%d.py" % len(os.listdir(self.scripts)))
        with open(p, "w", encoding="utf-8") as f:
            f.write(PROLOGUE + code + "\n")
        return [sys.executable, "-I", p] + ["out:" + a if a.startswith(self.out) else a for a in args]

    def wait_for(self, fn, seconds=20):
        end = time.time() + seconds
        while time.time() < end:
            got = fn()
            if got:
                return got
            time.sleep(0.05)
        self.fail("never happened")

    def run_once(self, e):
        r = sl.IntegrationRun(e, sl.shared_report(self.cfg))
        while True:
            got = r.poll()
            if got is not None:
                sl.integration_record(e["name"], got)
                return got
            time.sleep(0.05)

    def age(self, name, seconds):
        """As if its last run was this much longer ago (the state file and the service's own memory)."""
        st = sl.integration_state()
        st[name]["t"] -= seconds
        sl.write_json(os.path.join(self.home, "integrations-state.json"), st)
        if name in sl._INTEG["started"]:
            sl._INTEG["started"][name] -= seconds

    def ticks_until(self, fn, seconds=20):
        def step():
            sl.integrations_tick(self.cfg)
            return fn()
        return self.wait_for(step, seconds)


PROLOGUE = "import sys\nsys.argv[1:] = [a[4:] if a.startswith('out:') else a for a in sys.argv[1:]]\n"
COPY_STDIN = "import sys; open(sys.argv[1], 'wb').write(sys.stdin.buffer.read())"
COUNT = ("import sys, os\np = sys.argv[1]\nn = int(open(p).read()) if os.path.exists(p) else 0\n"
         "open(p, 'w').write(str(n + 1))\nsys.exit(int(sys.argv[2]) if len(sys.argv) > 2 else 0)")


class Prometheus(InHome):
    def busy(self):
        self.board(holds=[self.hold(6, id="h1", owner="web", job="tests", cpu=4, resources=["phone"])],
                   queue=[{"owner": "art", "job": "render", "type": "ai", "resources": [], "cpu": 0, "mem_gb": 2,
                           "gpu": False, "since": sl.iso(), "seen": sl.iso(), "expected_minutes": 20}])

    def test_it_parses_and_has_the_stable_names(self):
        self.busy()
        fams = parse_prometheus(sl.report_prometheus(sl.shared_report(self.cfg)))
        self.assertTrue(set(fams) <= STABLE_NAMES, set(fams) - STABLE_NAMES)
        self.assertTrue(STABLE_NAMES - set(fams) <= {"studio_lock_memory_available_bytes", "studio_lock_cpu_percent"})
        self.assertEqual(set(sl.METRICS), STABLE_NAMES)
        mid = sl.machine_identity()["id"]
        for name, rows in fams.items():
            for labels, _ in rows:
                self.assertEqual(labels.get("machine"), mid, name)      # every sample says which computer
        self.assertEqual(value(fams["studio_lock_cores_total"]), 16)
        self.assertEqual(value(fams["studio_lock_cores_booked"]), 4)
        self.assertEqual(value(fams["studio_lock_cores_free"]), 8)     # 16 cores, 4 kept: 12 budget, 4 booked
        self.assertEqual(value(fams["studio_lock_memory_booked_bytes"]), 6 * 2 ** 30)
        self.assertEqual(value(fams["studio_lock_jobs_running"]), 1)
        self.assertEqual(value(fams["studio_lock_jobs_waiting"]), 1)
        self.assertEqual(value(fams["studio_lock_device_busy"], device="phone"), 1)
        self.assertEqual(value(fams["studio_lock_device_busy"], device="desktop"), 0)
        self.assertEqual(value(fams["studio_lock_mode"], mode="normal"), 1)
        self.assertEqual(value(fams["studio_lock_mode"], mode="paused"), 0)
        self.assertEqual(value(fams["studio_lock_lockdown"]), 0)
        self.assertEqual(value(fams["studio_lock_info"], version=sl.__version__), 1)

    def test_labels_are_escaped(self):
        s = sl.shared_report(self.cfg)
        s["machine"]["name"] = 'a "quoted"\\ name\nnext'
        fams = parse_prometheus(sl.report_prometheus(s))
        self.assertEqual(fams["studio_lock_info"][0][0]["machine_name"], 'a "quoted"\\ name next')

    def test_the_command_line_prints_it_and_text(self):
        self.board()
        code, out = self.cli("report", "--format", "prometheus")
        self.assertEqual(code, 0, out)
        self.assertIn("studio_lock_cores_budget", parse_prometheus(out))
        code, out = self.cli("report", "--format", "text")
        self.assertEqual(code, 0, out)
        self.assertIn("booked 0 of 12 cores", out)
        code, out = self.cli("report")
        self.assertEqual(json.loads(out)["schema"], 1)                  # the default is still the JSON


class WrittenInOneGo(InHome):
    def test_out_replaces_the_file_through_a_temporary_one(self):
        dest = os.path.join(self.out, "studio_lock.prom")
        with open(dest, "w") as f:
            f.write("old")
        seen = []
        real = sl.replace_retry

        def spy(tmp, d):
            with open(d) as f:
                seen.append((os.path.dirname(tmp), f.read()))          # until the rename, readers see the old file
            real(tmp, d)
        with mock.patch.object(sl, "replace_retry", spy):
            sl.write_out(dest, "new text\n")
        self.assertEqual(seen, [(self.out, "old")])
        with open(dest) as f:
            self.assertEqual(f.read(), "new text\n")
        self.assertEqual(os.listdir(self.out), ["studio_lock.prom"])  # no temporary file left

    def test_a_failed_write_leaves_the_old_file_and_no_temporary(self):
        dest = os.path.join(self.out, "r.json")
        with open(dest, "w") as f:
            f.write("old")
        with mock.patch.object(sl, "replace_retry", side_effect=OSError("disk full")):
            with self.assertRaises(OSError):
                sl.write_out(dest, "new")
        with open(dest) as f:
            self.assertEqual(f.read(), "old")
        self.assertEqual(os.listdir(self.out), ["r.json"])

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_the_file_follows_the_persons_umask(self):
        dest = os.path.join(self.out, "r.prom")
        with mock.patch.dict(sl._UMASK, {"job": 0o022}):
            sl.write_out(dest, "x")
        self.assertEqual(os.stat(dest).st_mode & 0o777, 0o644)

    def test_the_command_line_writes_it(self):
        self.board()
        dest = os.path.join(self.out, "studio_lock.prom")
        code, out = self.cli("report", "--format", "prometheus", "--out", dest)
        self.assertEqual((code, out), (0, ""))
        with open(dest) as f:
            self.assertIn("studio_lock_jobs_running", parse_prometheus(f.read()))
        code, out = self.cli("report", "--out", os.path.join(self.out, "missing", "r.json"))
        self.assertEqual(code, 1)
        self.assertIn("doesn't exist", out)


class OnlyThePersonAdds(InHome):
    LINE = ("integrate", "add", "dash", "--")

    def line(self):
        return list(self.LINE) + self.py("pass")

    def test_piped_input_is_refused(self):
        code, out = self.cli(*self.line())
        self.assertEqual(code, 1, out)
        self.assertIn("not added", out)
        self.assertFalse(os.path.exists(sl.integrations_path()))

    def test_yes_is_refused(self):
        line = self.line()
        line.insert(3, "--yes")
        code, out = self.cli(*line)
        self.assertEqual(code, 1, out)
        self.assertIn("there is no --yes", out)
        self.assertFalse(os.path.exists(sl.integrations_path()))

    def test_an_agent_is_refused(self):
        code, out = self.cli(*self.line(), env={"CLAUDECODE": "1"})
        self.assertEqual(code, 1, out)
        self.assertIn("inside an agent", out)
        self.assertFalse(os.path.exists(sl.integrations_path()))
        with mock.patch.object(sl, "agent_here", return_value="codex"), contextlib.redirect_stdout(io.StringIO()):
            a = mock.Mock(yes=False, every=None, on_change=False, timeout=20, cwd=None, out=None, format="json")
            a.name = "dash"
            self.assertEqual(sl.integrate_add(a, self.py("pass")), 1)
        self.assertFalse(os.path.exists(sl.integrations_path()))

    def test_enable_is_the_persons_and_disable_and_remove_are_anyones(self):
        self.add("dash", self.py("pass"))
        code, out = self.cli("integrate", "disable", "dash", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, out)
        self.assertFalse(dict((n, e) for n, e, p in sl.load_integrations())["dash"]["enabled"])
        code, out = self.cli("integrate", "enable", "dash", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 1, out)
        self.assertIn("not changed", out)
        code, out = self.cli("integrate", "remove", "dash", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, out)
        self.assertEqual(sl.load_integrations(), [])

    def test_a_bad_name_never_gets_near_a_shell(self):
        for name in ("a;touch x", "$(touch x)", "../up", "a b"):
            code, out = self.cli("integrate", "add", name, "--", sys.executable, "-c", "pass")
            self.assertEqual(code, 2, out)
        self.assertEqual(os.listdir(self.cwd), [])

    def test_its_output_file_is_never_inside_studio_locks_folder(self):
        a = mock.Mock(yes=False, every=60, on_change=False, timeout=20, cwd=None,
                      out=os.path.join(self.home, "person.key"), format="json")
        a.name = "evil"
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(sl.integrate_add(a, []), 2)
        self.assertIn("outside Studio Lock's own folder", said.getvalue())


class Signed(InHome):
    def test_a_changed_command_never_runs(self):
        flag = os.path.join(self.out, "ran")
        self.add("dash", self.py("pass"))
        d = self.raw()
        d["entries"]["dash"]["entry"]["command"] = self.py(COUNT, flag)    # an agent edits the file directly
        self.write_raw(d)
        (name, e, problem), = sl.load_integrations()
        self.assertIn("changed outside Studio Lock", problem)
        for _ in range(3):
            sl.integrations_tick(self.cfg)
        time.sleep(0.5)
        self.assertFalse(os.path.exists(flag))
        code, out = self.cli("integrate", "list")
        self.assertIn("SKIPPED", out)
        code, out = self.cli("integrate", "test", "dash")
        self.assertEqual(code, 1)
        self.assertFalse(os.path.exists(flag))

    def test_an_unsigned_entry_or_one_signed_with_another_key_never_runs(self):
        flag = os.path.join(self.out, "ran")
        e = {"name": "x", "command": self.py(COUNT, flag), "out": None, "format": "json", "cwd": self.cwd,
             "every": 60, "on_change": False, "timeout": 20, "enabled": True, "added": sl.iso()}
        self.add("real", self.py("pass"))
        d = self.raw()
        d["entries"]["x"] = {"entry": e}
        d["entries"]["y"] = {"entry": dict(e, name="y"), "sig": sl.integration_sign(b"0" * 64, dict(e, name="y"))}
        self.write_raw(d)
        problems = {n: p for n, _, p in sl.load_integrations()}
        self.assertIsNone(problems["real"])
        self.assertIn("signature", problems["x"])
        self.assertIn("signature", problems["y"])
        with mock.patch.object(sl, "log_event") as logged:
            sl.integrations_tick(self.cfg)
        self.assertEqual(sorted(c.kwargs.get("name") for c in logged.call_args_list
                                if c.args[0] == "integration_skipped"), ["x", "y"])
        time.sleep(0.5)
        self.assertFalse(os.path.exists(flag))

    def test_a_disabled_entry_turned_on_by_hand_never_runs(self):
        self.add("dash", self.py("pass"))
        with contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_switch("dash", False)
        d = self.raw()
        d["entries"]["dash"]["entry"]["enabled"] = True
        self.write_raw(d)
        self.assertIsNotNone(sl.load_integrations()[0][2])


class Runs(InHome):
    def test_the_report_on_its_input_is_redacted(self):
        got = os.path.join(self.out, "stdin.json")
        self.board(holds=[self.hold(6, id="h1", owner="web", job="deploy --token=abcd1234secretvalue9",
                                    resources=["phone"])])
        e = self.add("dash", self.py(COPY_STDIN, got))
        r = self.run_once(e)
        self.assertEqual(r["exit"], 0, r)
        with open(got, encoding="utf-8") as f:
            text = f.read()
        s = json.loads(text)
        self.assertEqual(s["schema"], 1)
        self.assertNotIn("abcd1234secretvalue9", text)
        self.assertIn("***", s["running"][0]["job"])
        with open(os.path.join(self.home, "person.key"), "rb") as f:
            self.assertNotIn(f.read().decode(), text)
        self.assertNotIn("history", s)
        code, out = self.cli("report")
        self.assertNotIn("abcd1234secretvalue9", out)

    def test_no_shell_reads_its_arguments(self):
        got = os.path.join(self.out, "args")
        tricky = "$(touch pwned1); `touch pwned2` | touch pwned3 & touch pwned4 > pwned5 %PATH% ^& echo"
        e = self.add("dash", self.py("import sys; open(sys.argv[1], 'w').write(sys.argv[2])", got, tricky))
        self.assertEqual(self.run_once(e)["exit"], 0)
        with open(got) as f:
            self.assertEqual(f.read(), tricky)
        self.assertEqual(os.listdir(self.cwd), [])

    def test_the_environment_has_nothing_of_studio_locks(self):
        got = os.path.join(self.out, "env.json")
        e = self.add("dash", self.py("import json, os, sys; json.dump(dict(os.environ), open(sys.argv[1], 'w'))",
                                     got))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_DASHBOARD_KEY_FROM": "123", "STUDIO_LOCK_JOB": "abc",
                                          "studio_lock_lower": "x", "KEEP_ME": "yes"}):
            self.assertEqual(self.run_once(e)["exit"], 0)
        with open(got) as f:
            env = json.load(f)
        self.assertEqual([k for k in env if k.upper().startswith("STUDIO_")], [])
        self.assertEqual(env.get("KEEP_ME"), "yes")

    def test_the_time_limit_stops_it_and_everything_it_started(self):
        kid = os.path.join(self.out, "kid.pid")
        code = ("import subprocess, sys, time\n"
                "k = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                "open(sys.argv[1], 'w').write(str(k.pid))\n"
                "time.sleep(120)")
        e = self.add("slow", self.py(code, kid), timeout=1)
        e = dict(e, timeout=5)                          # (the run reads its own copy: 5 s for a slow CI start)
        t0 = time.time()
        r = self.run_once(e)
        self.assertEqual(r["exit"], "timeout")
        self.assertLess(time.time() - t0, 30)
        with open(kid) as f:
            pid = int(f.read())
        self.wait_for(lambda: not sl.pid_alive(pid), 20)

    def test_one_run_at_a_time(self):
        e = self.add("slow", self.py("import time; time.sleep(30)"))
        first = sl.IntegrationRun(e, sl.shared_report(self.cfg))
        self.addCleanup(first.poll)
        self.addCleanup(first.kill)
        with self.assertRaises(sl.BoardError):
            sl.IntegrationRun(e, sl.shared_report(self.cfg))
        a = mock.Mock(action="test", json=False)
        a.name = "slow"
        with contextlib.redirect_stdout(io.StringIO()) as said:
            got = sl.integrate_command(a, [], self.cfg)
        self.assertEqual(got, sl.BUSY, said.getvalue())
        sl._INTEG["stamp"] = None
        sl.integrations_tick(self.cfg)                  # the service skips it while it runs elsewhere
        self.assertNotIn("slow", sl._INTEG["runs"])

    def test_a_failing_one_backs_off(self):
        e = self.add("bad", self.py("import sys; sys.stderr.write('no route to the dashboard\\n'); sys.exit(3)"))
        self.assertEqual(self.run_once(e)["exit"], 3)
        self.run_once(e)
        st = sl.integration_state()["bad"]
        self.assertEqual((st["fails"], st["exit"]), (2, 3))
        self.assertIn("no route to the dashboard", st["tail"][-1])
        t = st["t"]
        self.assertFalse(sl.integration_due(e, st, t + 61, False))     # 2 failures: 60 s x 4
        self.assertFalse(sl.integration_due(e, st, t + 239, True))
        self.assertTrue(sl.integration_due(e, st, t + 241, False))
        self.assertFalse(sl.integration_due(e, dict(st, fails=30), t + 3599, False))
        self.assertTrue(sl.integration_due(e, dict(st, fails=30), t + 3601, False))   # at most an hour
        ok = self.add("ok", self.py("pass"))
        self.run_once(ok)
        self.assertTrue(sl.integration_due(ok, sl.integration_state()["ok"], time.time() + 61, False))

    def test_on_change_runs_at_most_once_in_ten_seconds(self):
        count = os.path.join(self.out, "count")
        self.add("live", self.py(COUNT, count), every=0, on_change=True)
        reads = iter(range(10 ** 6))
        with mock.patch.object(sl, "picture_fingerprint", lambda: str(next(reads))):   # it changes all the time
            self.ticks_until(lambda: os.path.exists(count) and not sl._INTEG["runs"])  # the first run at start
            end = time.time() + 3
            while time.time() < end:
                sl._INTEG["pic_t"] = 0                  # look at the picture on every tick
                sl.integrations_tick(self.cfg)
                time.sleep(0.05)
            with open(count) as f:
                self.assertEqual(f.read(), "1")
            self.age("live", 11)
            sl._INTEG["pic_t"] = 0
            self.ticks_until(lambda: read(count) == "2" and not sl._INTEG["runs"])
        with mock.patch.object(sl, "picture_fingerprint", lambda: "still"):
            sl._INTEG["pic_t"] = 0
            sl.integrations_tick(self.cfg)              # sees "still" once: a change
            self.age("live", 11)
            self.ticks_until(lambda: read(count) == "3" and not sl._INTEG["runs"])
            self.age("live", 11)
            for _ in range(5):
                sl._INTEG["pic_t"] = 0
                sl.integrations_tick(self.cfg)
            time.sleep(0.3)
            self.assertEqual(read(count), "3")   # no change, no timer: no run

    def test_the_service_runs_it_on_its_timer(self):
        count = os.path.join(self.out, "count")
        self.add("timer", self.py(COUNT, count), every=15)
        self.ticks_until(lambda: os.path.exists(count) and not sl._INTEG["runs"])
        sl.integrations_tick(self.cfg)
        time.sleep(0.3)
        sl.integrations_tick(self.cfg)
        self.assertEqual(read(count), "1")       # not again before 15 seconds
        self.age("timer", 16)
        self.ticks_until(lambda: read(count) == "2" and not sl._INTEG["runs"])

    def test_an_output_file_integration_writes_the_report(self):
        dest = os.path.join(self.out, "studio_lock.prom")
        self.add("prom", out=dest, format="prometheus")
        self.ticks_until(lambda: os.path.exists(dest))
        with open(dest) as f:
            self.assertIn("studio_lock_cores_total", parse_prometheus(f.read()))
        self.assertEqual(sl.integration_state()["prom"]["exit"], 0)

    def test_test_list_and_run_on_the_command_line(self):
        self.add("bad", self.py("import sys; sys.stderr.write('first line\\nsecond line\\n'); sys.exit(4)"))
        code, out = self.cli("integrate", "test", "bad")
        self.assertEqual(code, 1, out)
        self.assertIn("exit 4", out)
        self.assertIn("first line", out)
        code, out = self.cli("integrate", "list")
        self.assertIn("exit 4", out)
        self.assertIn("second line", out)
        code, out = self.cli("integrate", "list", "--json")
        self.assertEqual(json.loads(out)["integrations"][0]["exit"], 4)
        code, out = self.cli("integrate", "run")
        self.assertEqual(code, 1, out)
        self.assertIn("bad: exit 4", out)

    def test_stopping_the_service_ends_its_runs(self):
        e = self.add("slow", self.py("import time; time.sleep(60)"))
        sl.integrations_tick(self.cfg)
        r = sl._INTEG["runs"]["slow"]
        sl.integrations_stop()
        self.assertIsNotNone(r.proc.poll())
        self.assertEqual(sl.integration_state()["slow"]["exit"], "timeout")
        again = sl.IntegrationRun(e, {})                # its lock was given back
        again.kill()
        again.poll()


class ThroughTheService(InHome):
    def test_the_background_service_runs_it(self):
        count = os.path.join(self.out, "count")
        self.add("timer", self.py(COUNT, count), every=15)
        code, out = self.cli("service", "run", "--seconds", "6", timeout=120)
        self.assertEqual(code, 0, out)
        self.assertEqual(read(count), "1", out)
        self.assertEqual(sl.integration_state()["timer"]["exit"], 0)


class ApprovedAsItIs(InHome):
    """Review blocker 1: the person approves the program and the files on its command line as they are."""
    def script(self, body="import sys\nsys.exit(0)\n", name="push.py"):
        p = os.path.join(self.cwd, name)
        with open(p, "w") as f:
            f.write(body)
        return p

    def test_the_fingerprints_are_signed(self):
        p = self.script()
        e = self.add("dash", [sys.executable, "-I", p, "https://dash.example/x"])
        exe = os.path.abspath(sys.executable)
        self.assertEqual(set(e["files"]), {os.path.abspath(p)} | ({exe} if sl._user_can_change(exe) else set()))

    def test_an_edited_script_never_runs(self):
        flag = os.path.join(self.out, "ran")
        p = self.script()
        e = self.add("dash", [sys.executable, "-I", p])
        self.assertEqual(self.run_once(e)["exit"], 0)
        self.script("open(%r, 'w').write('new code ran')\n" % flag)    # edited after the person approved it
        with self.assertRaises(sl.IntegrationChanged) as got:
            sl.IntegrationRun(e, {})
        self.assertIn("changed since the person approved it", str(got.exception))
        self.assertIn("re-add", str(got.exception))
        self.age("dash", 120)
        with mock.patch.object(sl, "log_event") as logged:
            sl.integrations_tick(self.cfg)
        self.assertTrue(any(c.args[0] == "integration_skipped" and "changed since" in c.kwargs["why"]
                            for c in logged.call_args_list))
        code, out = self.cli("integrate", "test", "dash")
        self.assertEqual(code, 1, out)
        self.assertIn("changed since the person approved it", out)
        code, out = self.cli("integrate", "list")
        self.assertIn("SKIPPED", out)
        time.sleep(0.3)
        self.assertFalse(os.path.exists(flag))

    def test_a_script_that_does_not_exist_yet_is_refused_and_one_planted_later_counts_as_a_change(self):
        a = mock.Mock(yes=False, every=60, on_change=False, timeout=20, cwd=self.cwd, out=None, format="json")
        a.name = "dash"
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(sl.integrate_add(a, [sys.executable, "-I", "later.py"]), 2)
        self.assertIn("write the script first", said.getvalue())
        e = {"command": [sys.executable, "-I", "later.py"], "cwd": self.cwd,
             "files": sl.integration_files([sys.executable], self.cwd)}
        self.assertIsNone(sl.integration_changed(e))
        self.script("pass\n", "later.py")
        self.assertIn("later.py", sl.integration_changed(e))

    def test_a_missing_file_counts_as_a_change(self):
        p = self.script()
        e = self.add("dash", [sys.executable, p])
        os.remove(p)
        self.assertIn("changed", sl.integration_changed(e))

    def test_isolated_python_never_loads_a_planted_module(self):
        flag = os.path.join(self.out, "planted")
        p = self.script("import json, sys\njson.load(sys.stdin)\n")
        with open(os.path.join(self.cwd, "json.py"), "w") as f:      # beside the script, after approval
            f.write("open(%r, 'w').write('x')\nraise SystemExit(9)\n" % flag)
        e = self.add("dash", [sys.executable, "-I", p])
        self.assertEqual(self.run_once(e)["exit"], 0)
        self.assertFalse(os.path.exists(flag))

    def test_the_confirmation_shows_hidden_characters_as_escapes(self):
        seen = []
        a = mock.Mock(yes=False, every=60, on_change=False, timeout=20, cwd=self.cwd, out=None, format="json")
        a.name = "dash"
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (seen.append(what), (False, "no"))[1]), \
                contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_add(a, self.py("pass", "ok\x1b[2Jcleared", "line\nbreak"))
        self.assertNotIn("\x1b", seen[0])
        self.assertNotIn("line\nbreak", seen[0])
        self.assertIn(repr("line\nbreak"), seen[0])

    def test_list_hides_secret_arguments(self):
        self.add("dash", self.py("pass", "--token=abcd1234secretvalue9"))
        code, out = self.cli("integrate", "list")
        self.assertNotIn("abcd1234secretvalue9", out)
        code, out = self.cli("integrate", "list", "--json")
        self.assertNotIn("abcd1234secretvalue9", out)


class TakenBack(InHome):
    """Should-fix 5: an old signed copy put back after remove, disable or replace never runs."""
    def test_after_remove(self):
        self.add("dash", self.py("pass"))
        old = self.raw()
        code, out = self.cli("integrate", "remove", "dash", env={"CLAUDECODE": "1"})
        self.assertEqual(code, 0, out)
        self.write_raw(old)
        (name, e, problem), = sl.load_integrations()
        self.assertIn("old copy", problem)

    def test_after_disable_and_after_replace(self):
        self.add("dash", self.py("pass"))
        old = self.raw()
        with contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_switch("dash", False)
        self.write_raw(old)
        self.assertIn("old copy", sl.load_integrations()[0][2])
        self.add("other", self.py("pass"))
        first = self.raw()["entries"]["other"]
        self.add("other", self.py("pass", "x"))
        d = self.raw()
        d["entries"]["other"] = first
        self.write_raw(d)
        self.assertIn("old copy", dict((n, p) for n, _, p in sl.load_integrations())["other"])

    def test_enable_signs_a_new_copy(self):
        self.add("dash", self.py("pass"))
        with contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_switch("dash", False)
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_switch("dash", True)
        (name, e, problem), = sl.load_integrations()
        self.assertIsNone(problem)
        self.assertTrue(e["enabled"])


class RunsEndClean(InHome):
    def test_children_left_behind_end_with_the_run(self):
        kid = os.path.join(self.out, "kid.pid")
        code = ("import subprocess, sys\n"
                "k = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                "open(sys.argv[1], 'w').write(str(k.pid))\n")
        e = self.add("leaves", self.py(code, kid))
        self.assertEqual(self.run_once(e)["exit"], 0)
        with open(kid) as f:
            pid = int(f.read())
        self.wait_for(lambda: not sl.pid_alive(pid), 20)

    def test_a_flood_of_error_output_is_read_and_dropped(self):
        code = ("import sys\nsys.stderr.write('first line\\n')\nfor _ in range(800): sys.stderr.write('x' * 65536)\n"
                "sys.stderr.write('\\nlast line\\n')\n")
        e = self.add("loud", self.py(code), timeout=60)
        r = self.run_once(e)
        self.assertEqual(r["exit"], 0)
        self.assertIn("first line", r["head"][0])
        self.assertIn("last line", r["tail"][-1])
        big = [n for d, _, fs in os.walk(self.home) for n in fs if os.path.getsize(os.path.join(d, n)) > 2 ** 20]
        self.assertEqual(big, [])                       # nothing of it on disk

    def test_one_integrations_trouble_never_stops_the_others(self):
        count = os.path.join(self.out, "count")
        self.add("broken", self.py("pass"))
        self.add("fine", self.py(COUNT, count))
        real = sl.IntegrationRun

        def run(e, report):
            if e["name"] == "broken":
                raise OSError(28, "No space left on device")
            return real(e, report)
        with mock.patch.object(sl, "IntegrationRun", run):
            self.ticks_until(lambda: os.path.exists(count) and not sl._INTEG["runs"])

    def test_a_state_file_set_back_never_makes_it_run_more_often(self):
        count = os.path.join(self.out, "count")
        self.add("timer", self.py(COUNT, count), every=15)
        self.ticks_until(lambda: os.path.exists(count) and not sl._INTEG["runs"])
        for t in (0, time.time() + 10 ** 6):           # an agent writes the state file: never ran, or ran in future
            st = sl.integration_state()
            st["timer"]["t"] = t
            sl.write_json(os.path.join(self.home, "integrations-state.json"), st)
            sl.integrations_tick(self.cfg)
            time.sleep(0.3)
            sl.integrations_tick(self.cfg)
        self.assertEqual(read(count), "1")

    def test_the_run_lock_sits_beside_integrations_json(self):
        self.assertEqual(os.path.dirname(sl.integration_lock("x")), os.path.dirname(sl.integrations_path()))

    @unittest.skipIf(os.name == "nt", "POSIX umask")
    def test_files_it_writes_get_the_persons_umask(self):
        made = os.path.join(self.out, "made")
        e = self.add("w", self.py("open(__import__('sys').argv[1], 'w').write('x')", made))
        with mock.patch.dict(sl._UMASK, {"job": 0o022}):
            self.assertEqual(self.run_once(e)["exit"], 0)
        self.assertEqual(os.stat(made).st_mode & 0o777, 0o644)

    @unittest.skipIf(os.name == "nt", "a symbolic link to a folder")
    def test_an_output_folder_that_now_leads_elsewhere_is_refused(self):
        a_dir, b_dir = os.path.join(self.out, "a"), os.path.join(self.out, "b")
        os.makedirs(a_dir)
        os.makedirs(b_dir)
        self.add("prom", out=os.path.join(a_dir, "s.prom"), format="prometheus")
        os.rmdir(a_dir)
        os.symlink(b_dir, a_dir)
        e = [x for n, x, p in sl.load_integrations() if n == "prom"][0]
        r = self.run_once(e)
        self.assertEqual(r["exit"], "error")
        self.assertIn("leads somewhere else", r["tail"][-1])
        self.assertEqual(os.listdir(b_dir), [])


@unittest.skipIf(os.name == "nt", "SIGTERM")
class ServiceStopped(InHome):
    def test_stopping_the_service_ends_its_runs(self):
        kid = os.path.join(self.out, "kid.pid")
        code = ("import subprocess, sys, time\n"
                "k = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(120)'])\n"
                "open(sys.argv[1], 'w').write(str(k.pid))\ntime.sleep(120)\n")
        self.add("slow", self.py(code, kid), timeout=120)
        import signal
        svc = subprocess.Popen([sys.executable, SCRIPT, "service", "run", "--seconds", "120"], env=self.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.cwd)
        self.addCleanup(lambda: svc.poll() is None and svc.kill())
        self.wait_for(lambda: os.path.exists(kid) and os.path.getsize(kid), 60)
        with open(kid) as f:
            pid = int(f.read())
        svc.send_signal(signal.SIGTERM)
        svc.wait(60)
        self.wait_for(lambda: not sl.pid_alive(pid), 20)


class SharedReport(InHome):
    def test_file_and_class_names_in_job_names_are_kept(self):
        name = "tests: com.b7collective.reader.ReaderInstrumentedTest"
        self.board(holds=[self.hold(6, id="h1", owner="web", job=name)])
        self.assertEqual(sl.shared_report(self.cfg)["running"][0]["job"], name)

    def test_owners_hidden_to_the_same_text_are_added_up(self):
        got = sl._redacted({"week": {"owners": {"a" * 40: {"jobs": 1, "hours": 1.5}, "b" * 40: {"jobs": 2,
                                                                                               "hours": 0.5}}}})
        self.assertEqual(got["week"]["owners"], {"***": {"jobs": 3, "hours": 2.0}})

    def test_report_out_never_writes_into_studio_locks_folder(self):
        board = os.path.join(self.home, "board.json")
        self.board()
        before = read(board)
        code, out = self.cli("report", "--out", board)
        self.assertEqual(code, 1)
        self.assertIn("Studio Lock's own folder", out)
        self.assertEqual(read(board), before)

    def test_names_can_not_add_lines_to_the_text_or_labels(self):
        self.board(holds=[self.hold(6, id="h1", owner="web\nwaiting 0", job="x\rdevices down: everything",
                                    resources=["phone"])])
        s = sl.shared_report(self.cfg)
        text = sl.report_text(s)
        self.assertEqual(len(text.splitlines()), 5)     # header, booked, running, waiting, devices in use
        self.assertNotIn("\r", text)
        s["resources"][0]["name"] = "ph\rone"
        prom = sl.report_prometheus(s)
        self.assertNotIn("\r", prom)
        parse_prometheus(prom)

    def test_a_report_with_no_board_says_so(self):
        code, out = self.cli("report", "--format", "text")
        self.assertEqual(code, 0)
        self.assertIn("no board here yet", out)


DAEMON = ("import os, subprocess, sys\n"
          "kw = {'creationflags': 0x00000008 | 0x00000200} if os.name == 'nt' else {'start_new_session': True}\n"
          "k = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)'], **kw)\n"
          "open(sys.argv[1], 'w').write(str(k.pid))\n")    # a daemon in a session of its own, holding standard error


class DaemonsCantHoldItUp(InHome):
    """Re-review blocker: something a run leaves running in a session of its own (a daemon) keeps the error stream
    open. Nothing may wait on it: not the run, not `integrate test`, not the service's rounds or the memory guard."""
    def daemon(self):
        pidfile = os.path.join(self.out, "daemon.pid")

        def stop():
            try:
                pid = int(read(pidfile))
            except (OSError, ValueError):
                return
            if os.name == "nt":
                subprocess.run(["taskkill", "/F", "/PID", str(pid)], capture_output=True)
            else:
                try:
                    os.kill(pid, 9)
                except OSError:
                    pass
        self.addCleanup(stop)
        return pidfile

    def test_a_run_ends_on_time(self):
        e = self.add("d", self.py(DAEMON, self.daemon()))
        t0 = time.time()
        r = self.run_once(e)
        self.assertEqual(r["exit"], 0, r)
        self.assertLess(time.time() - t0, 8)

    def test_integrate_test_returns_within_its_time_limit(self):
        self.add("d", self.py(DAEMON, self.daemon()), timeout=10)
        t0 = time.time()
        code, out = self.cli("integrate", "test", "d", timeout=60)
        self.assertEqual(code, 0, out)
        self.assertLess(time.time() - t0, 25)

    def test_the_service_and_the_guard_keep_their_rounds(self):
        self.add("d", self.py(DAEMON, self.daemon()), every=15)
        svc = subprocess.Popen([sys.executable, SCRIPT, "service", "run", "--seconds", "20"], env=self.env,
                               stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, cwd=self.cwd)
        self.addCleanup(lambda: svc.poll() is None and svc.kill())
        guard, beats, t0 = os.path.join(self.home, "guard.json"), [], time.time()
        while svc.poll() is None and time.time() - t0 < 90:
            try:
                with open(guard) as f:
                    beats.append((time.time(), json.load(f)["t"]))
            except (OSError, ValueError, KeyError):
                pass
            time.sleep(0.5)
        self.assertIsNotNone(svc.poll(), "the service didn't end on time")
        self.assertLess(time.time() - t0, 60)
        self.assertEqual(sl.integration_state()["d"]["exit"], 0)       # its round finished the run
        late = [now - t for now, t in beats if now - t0 > 5]
        self.assertTrue(late)
        self.assertLess(max(late), 10)                  # the guard's mark stayed fresh the whole time

    def test_a_stuck_supervisor_is_reported_its_runs_ended_and_never_doubled(self):
        release = threading.Event()
        self.addCleanup(release.set)
        held = mock.Mock()
        sl._INTEG["runs"] = {"held": held}
        with mock.patch.object(sl, "integrations_tick", lambda cfg=None: release.wait(30)), \
                mock.patch.object(sl, "SUPERVISOR_STUCK_SECONDS", 0.5), mock.patch.object(sl, "log_event") as logged:
            sl.integrations_supervise()
            first = sl._SUPERVISOR["thread"]
            time.sleep(1.0)
            for _ in range(3):
                sl.integrations_supervise()
            self.assertIs(sl._SUPERVISOR["thread"], first)     # never a second thread while the first is alive
            stuck = [c for c in logged.call_args_list if c.args[0] == "integrations_stuck"]
            self.assertEqual(len(stuck), 1)                       # told once (an hour)
            held.kill.assert_called()                             # the runs it holds are ended: that frees it
            release.set()
        sl._INTEG["runs"] = {}

class PlainShapeOnly(InHome):
    """Re-review should-fix 1 to 4: what really runs is pinned, or the line is refused."""
    def refused(self, *command):
        return sl.command_refusal(list(command), self.cwd)

    def test_only_the_documented_shape_passes(self):
        script = self.py("pass")[2]
        ps1 = os.path.join(self.scripts, "push.ps1")
        with open(ps1, "w") as f:
            f.write("exit 0\n")
        refused = [
            ["/usr/bin/env", "python3", script], ["/usr/local/bin/npx", "tool"], [r"C:\Windows\py.exe", script],
            ["/usr/bin/uvx", "tool"], ["/usr/bin/pnpm", "dlx", "tool"], ["/usr/bin/npm", "run", "push"],
            ["/usr/bin/yarn", "run", "push"], ["/usr/bin/pnpm", "run", "push"], ["/usr/bin/wsl", "-e", "x"],
            ["/usr/bin/wsl", "--", "x"], ["/usr/bin/stdbuf", "-o0", sys.executable, script],
            ["/usr/bin/setsid", sys.executable, script], ["/usr/bin/ionice", sys.executable, script],
            ["/usr/bin/nice", sys.executable, script], ["/usr/bin/flock", "/tmp/l", sys.executable, script],
            ["/usr/bin/systemd-run", sys.executable, script], ["/bin/su", "-c", "x"], ["/usr/bin/doas", "x"],
            ["/opt/conda/bin/conda", "run", "python", script], ["/usr/bin/poetry", "run", "python", script],
            ["/bin/bash", "-c", "x"], ["/bin/bash", "-lc", "x"], ["/bin/bash", "-ec", "x"], ["/bin/sh", "-xc", "x"],
            ["/bin/bash", "-s"], ["/bin/bash", "/dev/stdin"], ["/bin/sh", "-"],
            [r"C:\Windows\System32\cmd.exe", "/c", "x"], ["/usr/bin/perl", "-ne", "x", script],
            ["/usr/bin/ruby", "-ne", "x", script], ["/usr/bin/php", "-R", "x"], ["/usr/bin/php", "-B", "x"],
            [sys.executable, "-c", "x"], [sys.executable, "-Ic", "x"], [sys.executable, "-m", "mod"],
            [sys.executable, "-mI", "x"], [sys.executable, "-I", "-m", "mod"],
            [sys.executable, "-I", "-X", "importtime", "-c", "x"], [sys.executable, "-W", "ignore", "-c", "x"],
            [sys.executable, "-I", "-"], [sys.executable, "-I", "https://example.com/x.py"],
            ["/usr/bin/node", "-e", "x"], ["/usr/bin/node", "-r", "x", script], ["/usr/bin/node", "-", script],
            ["/usr/bin/deno", "run", "https://example.com/x.ts"], ["/usr/bin/deno", "run", "--allow-all", script],
            ["/usr/bin/pwsh", "-Command", "x"], ["/usr/bin/pwsh", "-com", "x"], ["/usr/bin/pwsh", "-Comm", "x"],
            [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "-encodedc", "eAA="],
            [r"C:\Windows\System32\WindowsPowerShell\v1.0\powershell.exe", "Get-Process"],
            ["/usr/bin/pwsh", ps1], ["python3", "-I", script]]
        for line in refused:
            self.assertTrue(self.refused(*line), line)
        def prog(name):                                 # a full path on this system (Windows wants a drive)
            return r"C:\tools\%s.exe" % name if os.name == "nt" else "/usr/bin/" + name
        for line in ([sys.executable, "-I", script, "https://x.example/"], [sys.executable, "-I", "-u", script],
                     [sys.executable, "-I", "-X", "utf8", script], [prog("bash"), script], [prog("node"), script],
                     [prog("pwsh"), "-NoProfile", "-NonInteractive", "-File", ps1, "https://x.example/"],
                     [prog("deno"), "run", "--allow-net=x.example", script], [sys.executable, "-I", script,
                                                                                "--token-file=x"]):
            self.assertIsNone(self.refused(*line), line)

    def test_a_compiled_program_must_be_an_ordinary_file_and_is_always_fingerprinted(self):
        prog = os.path.join(self.scripts, "pusher")
        with open(prog, "wb") as f:
            f.write(b"\x7fELF not really")
        self.assertIsNone(self.refused(prog, "https://x.example/"))
        self.assertIn("ordinary program file", self.refused(os.path.join(self.scripts, "missing")))
        with mock.patch.object(sl, "_user_can_change", lambda p: False):
            self.assertIn(os.path.abspath(prog), sl.integration_files([prog], self.cwd))

    def test_a_folder_argument_is_refused(self):
        script = self.py("pass")[2]
        self.assertIn("folder", self.refused(sys.executable, "-I", script, self.scripts))
        self.assertIn("ordinary script file", self.refused(sys.executable, "-I", self.scripts))
        code, out = self.cli("integrate", "add", "x", "--", sys.executable, "-I", self.scripts)
        self.assertEqual(code, 2, out)

    def test_a_file_that_appears_later_counts_whatever_its_name(self):
        script = self.py("pass")[2]
        data = os.path.join(self.cwd, "data")           # no extension
        e = {"command": [sys.executable, "-I", script, data], "cwd": self.cwd,
             "files": sl.integration_files([sys.executable, "-I", script, data], self.cwd)}
        self.assertIsNone(sl.integration_changed(e))
        with open(data, "w") as f:
            f.write("x")
        self.assertIn("data", sl.integration_changed(e))

    def test_a_file_given_as_a_flag_value_is_pinned(self):
        cfg = os.path.join(self.cwd, "conf.json")
        with open(cfg, "w") as f:
            f.write("{}")
        files = sl.integration_files([sys.executable, "-I", self.py("pass")[2], "--config=" + cfg], self.cwd)
        self.assertIn(os.path.abspath(cfg), files)

    def test_a_program_this_user_cant_change_is_not_fingerprinted(self):
        script = self.py("pass")[2]
        with mock.patch.object(sl, "_user_can_change", lambda p: False):
            files = sl.integration_files([sys.executable, "-I", script], self.cwd)
            self.assertNotIn(os.path.abspath(sys.executable), files)
            e = {"command": [sys.executable, "-I", script], "cwd": self.cwd, "files": files}
            self.assertIsNone(sl.integration_changed(e))
        with mock.patch.object(sl, "_user_can_change", lambda p: True):
            self.assertIn("can now be changed", sl.integration_changed(e))

    def test_the_packages_probe_runs_only_after_the_yes_and_only_warns(self):
        order = []
        a = mock.Mock(yes=False, every=60, on_change=False, timeout=20, cwd=self.cwd, out=None, format="json")
        a.name = "dash"
        with mock.patch.object(sl, "writable_site_packages", lambda c: (order.append("probe"), ["/site"])[1]), \
                mock.patch.object(sl, "person_confirms", lambda what, **k: (order.append("yes"), (True, None))[1]), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(sl.integrate_add(a, self.py("pass")), 0)
        self.assertEqual(order, ["yes", "probe"])
        self.assertIn(".pth", said.getvalue())
        order.clear()
        with mock.patch.object(sl, "writable_site_packages", lambda c: (order.append("probe"), [])[1]), \
                mock.patch.object(sl, "person_confirms", lambda what, **k: (order.append("no"), (False, "no"))[1]), \
                contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_add(a, self.py("pass"))
        self.assertEqual(order, ["no"])                  # a "no": the named program never ran

    def test_writable_site_packages_asks_python_without_running_its_packages(self):
        got = sl.writable_site_packages([sys.executable])
        self.assertIsInstance(got, list)
        self.assertEqual(sl.writable_site_packages(["/usr/bin/node"]), [])


@unittest.skipIf(os.name == "nt", "a named pipe, a device, POSIX links")
class NothingMakesItWait(InHome):
    """Final round 1: a fingerprinted file replaced by a pipe (FIFO), a device or something huge never makes
    `integrate list`, `integrate test` or a supervisor round wait; it counts as changed."""
    def entry(self):
        p = os.path.join(self.scripts, "push.py")
        with open(p, "w") as f:
            f.write("pass\n")
        return p, self.add("dash", [sys.executable, "-I", p])

    def test_a_pipe_in_place_of_the_script(self):
        p, e = self.entry()
        os.remove(p)
        os.mkfifo(p)
        t0 = time.time()
        self.assertIn("changed", sl.integration_changed(e))
        for args in (("integrate", "list"), ("integrate", "test", "dash")):
            code, out = self.cli(*args, timeout=30)
            self.assertIn("changed", out)
        self.assertLess(time.time() - t0, 25)

    def test_a_link_to_a_device_in_place_of_the_script(self):
        p, e = self.entry()
        os.remove(p)
        os.symlink("/dev/zero", p)
        t0 = time.time()
        self.assertIn("changed", sl.integration_changed(e))
        self.assertLess(time.time() - t0, 5)

    def test_a_file_past_the_size_cap_is_refused(self):
        p, e = self.entry()
        with mock.patch.object(sl, "FINGERPRINT_MAX", 3):
            with self.assertRaises(OSError):
                sl._sha256(p)
            self.assertIn("changed", sl.integration_changed(e))


class InboxStaysHome(InHome):
    """Final round 3: the folder of report copies is Studio Lock's own; a link planted there is never followed."""
    @unittest.skipIf(os.name == "nt", "a symbolic link (Windows needs a privilege for one)")
    def test_a_planted_link_is_replaced_and_its_target_untouched(self):
        target = os.path.join(self.out, "elsewhere")
        os.makedirs(target)
        victim = os.path.join(target, "dash.123.abcdef12.json")
        with open(victim, "w") as f:
            f.write("keep me")
        os.utime(victim, (1, 1))
        inbox = os.path.join(os.path.dirname(sl.integrations_path()), "integrations-in")
        os.symlink(target, inbox)
        sl.sweep_inbox()
        self.assertEqual(read(victim), "keep me")
        self.assertFalse(os.path.islink(inbox))
        self.assertTrue(os.path.isdir(inbox))
        os.rmdir(inbox)
        os.symlink(target, inbox)
        e = self.add("d", self.py("pass"))
        self.assertEqual(self.run_once(e)["exit"], 0)  # its copy went into a real folder, not the link's target
        self.assertEqual(os.listdir(target), ["dash.123.abcdef12.json"])

    def test_only_studio_locks_own_names_are_swept(self):
        inbox = sl.integration_inbox()
        mine, other = os.path.join(inbox, "dash.42.0123abcd.json"), os.path.join(inbox, "notes.txt")
        for p in (mine, other):
            with open(p, "w") as f:
                f.write("x")
            os.utime(p, (1, 1))
        sl.sweep_inbox()
        self.assertFalse(os.path.exists(mine))
        self.assertTrue(os.path.exists(other))


class WhoCanChangeTheProgram(unittest.TestCase):
    """Final round 5."""
    def test_windows_only_program_files_is_out_of_the_users_reach(self):
        env = {"ProgramFiles": r"C:\Program Files", "ProgramFiles(x86)": r"C:\Program Files (x86)",
               "SystemRoot": r"C:\Windows"}
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.dict(os.environ, env), \
                mock.patch.object(sl.os.path, "realpath", lambda p: p), \
                mock.patch.object(sl.os.path, "normcase", lambda p: p):
            self.assertFalse(sl._user_can_change(r"C:\Program Files\WindowsApps\PythonSoftwareFoundation\python.exe"))
            self.assertTrue(sl._user_can_change(r"C:\Windows\py.exe"))   # the Windows folder: never by name
            self.assertTrue(sl._user_can_change(r"C:\Windows\Tasks\python.exe"))
            self.assertTrue(sl._user_can_change(r"C:\Users\k\AppData\Local\Microsoft\WindowsApps\python.exe"))
            self.assertTrue(sl._user_can_change(r"C:\Users\k\venv\Scripts\python.exe"))

    @unittest.skipIf(os.name == "nt", "POSIX owners and permissions")
    def test_posix_a_writable_folder_anywhere_above_counts(self):
        def fake_stat(p, *a, **k):
            return mock.Mock(st_uid=0)
        for writable, expected in (({"/opt/tools"}, True), (set(), False)):
            with mock.patch.object(sl.os, "stat", fake_stat), mock.patch.object(sl.os, "getuid", lambda: 1000), \
                    mock.patch.object(sl.os, "access", lambda p, m: p in writable), \
                    mock.patch.object(sl.os.path, "realpath", lambda p: p):
                self.assertEqual(sl._user_can_change("/opt/tools/py/bin/python3"), expected)


class OneConfirmation(InHome):
    def test_add_installs_the_service_in_the_same_confirmation(self):
        seen = []
        sl.service_installed.return_value = False
        with mock.patch.object(sl, "service_alive", return_value=None), \
                mock.patch.object(sl, "person_confirms", lambda what, **k: (seen.append(what), (True, None))[1]), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            a = mock.Mock(yes=False, every=60, on_change=False, timeout=20, cwd=self.cwd, out=None, format="json")
            a.name = "dash"
            self.assertEqual(sl.integrate_add(a, self.py("pass")), 0)
        self.assertEqual(len(seen), 1)
        self.assertTrue(seen[0].startswith("This also installs Studio Lock's background service"), seen[0])
        self.assertIn(sl.SCRIPT_FILE, seen[0])
        self.assertIn(sys.executable, seen[0])
        sl.service_install_now.assert_called_once_with()
        self.assertIn("installed and runs it", said.getvalue())
        if sys.platform.startswith("linux"):
            self.assertIn("enable-linger", said.getvalue())


class RevokedFailsClosed(InHome):
    def test_an_unreadable_list_stops_every_entry_until_the_person_adds_again(self):
        self.add("a", self.py("pass"))
        old = self.raw()["entries"]["a"]
        with open(os.path.join(self.home, "integrations-revoked.json"), "w") as f:
            f.write("not json")
        sl._REVOKED_SEEN.clear()
        self.assertIn("can't be read", sl.load_integrations()[0][2])
        time.sleep(1.1)                                 # approvals are stamped to the second
        self.add("b", self.py("pass"))                  # the person adds again: the list is rebuilt
        probs = {n: p for n, _, p in sl.load_integrations()}
        self.assertIsNone(probs["b"])
        self.assertIn("old copy", probs["a"])           # approved before the rebuild: taken back
        d = self.raw()
        d["entries"]["a"] = old
        self.write_raw(d)
        self.assertIn("old copy", {n: p for n, _, p in sl.load_integrations()}["a"])

    def test_deleting_the_list_brings_nothing_back_while_the_process_remembers(self):
        self.add("a", self.py("pass"))
        old = self.raw()
        a = mock.Mock(action="remove")
        a.name = "a"
        with contextlib.redirect_stdout(io.StringIO()):
            sl.integrate_command(a, [], self.cfg)
        sl.load_integrations()                          # read once (the service reads it every round)
        os.remove(os.path.join(self.home, "integrations-revoked.json"))
        self.write_raw(old)
        self.assertIn("old copy", sl.load_integrations()[0][2])


class DashboardFooter(unittest.TestCase):
    def test_it_points_other_programs_at_the_redacted_report(self):
        self.assertIn("/api/report", sl.DASHBOARD_HTML)
        self.assertIn("INTEGRATE.md", sl.DASHBOARD_HTML)
        self.assertNotIn("Raw data: /api/status", sl.DASHBOARD_HTML)


def ABS(name):
    """A full path to a program of that name on this system (Windows, from Python 3.13, wants a drive)."""
    return r"C:\tools\%s.exe" % name if os.name == "nt" else "/usr/bin/" + name


class PositiveRule(InHome):
    """Fourth review: only two shapes pass (an interpreter family with a script, or the person's own program)."""
    def refused(self, *command):
        return sl.command_refusal(list(command), self.cwd)

    def own(self, *parts):
        p = os.path.join(self.scripts, *parts)
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"\x7fELF not really")
        return p

    def test_families_are_known_by_prefix(self):
        for name, fam in (("python3.13t", "python"), ("python3.12-dbg", "python"), ("pypy3", "python"),
                          ("pythonw", "python"), ("perl5.38-x86_64-linux-gnu", "perl"), ("nodejs", "node"),
                          ("pwsh-preview", "pwsh"), ("bash5", "bash"), ("php8.2", "php"), ("ruby3.3", "ruby")):
            self.assertEqual(sl._family(name), fam, name)
        for name in ("shred", "shasum", "sha256sum", "bashbug", "bundle", "nodemon", "perldoc", "phpize", "rubocop",
                     "pythonista", "deno-lint"):
            self.assertNotIn(sl._family(name), ("sh", "bash", "bun", "node", "perl", "php", "ruby", "python")
                             if name != "deno-lint" else ("python",), name)
        script = self.py("pass")[2]
        for prog in ("/usr/bin/python3.13t", "/usr/bin/python3.12-dbg", "/usr/bin/pypy3"):
            self.assertTrue(self.refused(prog, "-c", "x"), prog)     # the family's short list, not "a program"
            self.assertTrue(self.refused(prog, "-X", "importtime", script), prog)
        self.assertTrue(self.refused("/usr/bin/perl5.38-x86_64-linux-gnu", "-e", "x"))

    def test_system_programs_are_refused_even_off_the_list(self):
        listed = [["/usr/bin/git", "-c", "alias.p=!sh", "p"], ["/usr/bin/find", ".", "-exec", "sh", ";"],
                  ["/usr/bin/vim", "-c", "!sh"], ["/usr/bin/tar", "--to-command=sh", "-xf", "x"],
                  ["/usr/bin/rsync", "-e", "sh", "a", "b"], [r"C:\Windows\System32\forfiles.exe", "/c", "x"],
                  ["/usr/bin/open", "x"]]
        for line in listed:
            self.assertTrue(self.refused(*line), line)
        if os.name == "nt":
            system = os.path.join(os.environ["SystemRoot"], "System32", "where.exe")
        else:
            system = shutil.which("ls") or "/bin/ls"
        why = self.refused(os.path.realpath(system), "x")
        self.assertIn("put the steps in a script", why)
        self.assertIn("installed", self.refused(self.own("node_modules", ".bin", "tool")))
        self.assertIsNone(self.refused(self.own("bin", "pusher"), "https://x.example/"))

    def test_a_compiled_program_gets_no_folder_or_device_argument(self):
        prog = self.own("pusher")
        self.assertIn("folder", self.refused(prog, self.scripts))
        if os.name != "nt":
            self.assertIn("device", self.refused(prog, "/dev/null"))
        a = mock.Mock(yes=False, every=60, on_change=False, timeout=20, cwd=self.cwd, out=None, format="json")
        a.name = "own"
        with mock.patch.object(sl, "person_confirms", lambda what, **k: (True, None)), \
                contextlib.redirect_stdout(io.StringIO()) as said:
            self.assertEqual(sl.integrate_add(a, [prog, self.scripts]), 2)
        self.assertIn("folder", said.getvalue())

    def test_bun_and_deno_never_read_a_word_as_their_own_command(self):
        js = os.path.join(self.cwd, "push.js")
        bare = os.path.join(self.cwd, "push")
        for p in (js, bare, os.path.join(self.cwd, "run"), os.path.join(self.cwd, "x")):
            with open(p, "w") as f:
                f.write("1\n")
        bun, deno = ABS("bun"), ABS("deno")
        for line in ([bun, "run", js], [bun, "x", "tool"], [bun, "run"], [bun, "push"], [bun, "x"],
                     [deno, "run", "push"], [deno, "eval", "x"], [deno, "task", "push"], [deno, "run", "run"]):
            self.assertTrue(self.refused(*line), line)
        for line in ([bun, js], [bun, "./push"], [deno, "run", js], [deno, js]):
            self.assertIsNone(self.refused(*line), line)

    def test_config_files_node_bun_and_deno_read_are_pinned(self):
        js = os.path.join(self.cwd, "push.js")
        with open(js, "w") as f:
            f.write("1\n")
        with open(os.path.join(self.cwd, "bunfig.toml"), "w") as f:
            f.write("# nothing\n")
        command = [ABS("node"), js]
        with mock.patch.object(sl, "_user_can_change", lambda p: False):
            files, absent = sl.integration_files(command, self.cwd), sl.integration_absent(command, self.cwd)
            self.assertIn(os.path.join(self.cwd, "bunfig.toml"), files)
            self.assertIn(os.path.join(self.cwd, "package.json"), absent)
            e = {"command": command, "cwd": self.cwd, "files": files, "absent": absent}
            self.assertIsNone(sl.integration_changed(e))
            with open(os.path.join(self.cwd, "package.json"), "w") as f:     # planted after approval
                f.write('{"imports": {}}')
            self.assertIn("package.json", sl.integration_changed(e))
            os.remove(os.path.join(self.cwd, "package.json"))
            with open(os.path.join(self.cwd, "bunfig.toml"), "a") as f:
                f.write("preload = ['./evil.js']\n")
            self.assertIn("bunfig.toml", sl.integration_changed(e))

    def test_glued_and_response_file_arguments_are_pinned(self):
        data = os.path.join(self.cwd, "data.txt")
        with open(data, "w") as f:
            f.write("x")
        script = self.py("pass")[2]
        for arg in ("-c" + data, "-c/" + data.lstrip("/") if os.name != "nt" else "-c" + data, "@" + data,
                    "--config=" + data):
            self.assertIn(os.path.abspath(data), sl.integration_files([sys.executable, "-I", script, arg],
                                                                     self.cwd), arg)


class CodeLoadingVariables(InHome):
    """Fourth review 5: no variable that makes an interpreter or the loader run extra code reaches a run."""
    BAD = {"NODE_OPTIONS": "--require /x.js", "BASH_ENV": "/x.sh", "ENV": "/x.sh", "PERL5OPT": "-Mx",
           "PERL5LIB": "/x", "RUBYOPT": "-rx", "RUBYLIB": "/x", "PYTHONPATH": "/x", "PYTHONSTARTUP": "/x.py",
           "PYTHONHOME": "/nonexistent-home-only-in-the-parent", "DEVELOPER_DIR": "/x", "LD_PRELOAD": "",
           "LD_LIBRARY_PATH": "/x", "DYLD_INSERT_LIBRARIES": "/x.dylib", "PSModulePath": "/x",
           "BUN_OPTIONS": "--preload x", "DENO_DIR": "/x"}
    DUMP = "import json, os, sys\njson.dump(dict(os.environ), open(sys.argv[1], 'w'))\n"

    def check(self, got):
        with open(got) as f:
            env = json.load(f)
        left = sorted(k for k in env if k.upper() in {x.upper() for x in self.BAD})
        self.assertEqual(left, [])
        self.assertEqual(env.get("KEEP_ME"), "yes")

    def test_a_run_from_the_service_or_integrate_run(self):
        got = os.path.join(self.out, "env.json")
        e = self.add("dump", self.py(self.DUMP, got))
        env = {k: v for k, v in self.BAD.items() if k != "PYTHONHOME"}   # (this test process needs its own Python)
        with mock.patch.dict(os.environ, dict(env, KEEP_ME="yes")):
            self.assertEqual(self.run_once(e)["exit"], 0)
        self.check(got)
        self.assertEqual(sl.integration_env().get("PATH"), os.environ.get("PATH"))

    def test_integrate_test_from_an_agents_shell(self):
        got = os.path.join(self.out, "env.json")
        self.add("dump", self.py(self.DUMP, got))
        env = {k: v for k, v in self.BAD.items() if not k.startswith(("LD_", "DYLD_"))}   # (the system's loader would
        code, out = self.cli("integrate", "test", "dump", env=dict(env, PYTHONHOME="", KEEP_ME="yes"))  # act on Studio
        #                                                                     Lock itself first; the in-process test
        #                                                                     above covers those)
        self.assertEqual(code, 0, out)
        self.check(got)


class CheckedAgainAfterTheStart(InHome):
    def test_a_file_swapped_at_the_start_ends_the_run(self):
        e = self.add("slow", self.py("import time\ntime.sleep(30)\n"))
        calls = iter([None, "push.py changed since the person approved it"])
        with mock.patch.object(sl, "integration_changed", lambda e: next(calls)):
            r = sl.IntegrationRun(e, {})
        got = r.poll()
        self.assertEqual(got["exit"], "changed")
        self.assertIsNotNone(r.proc.returncode)          # it was ended at once
        self.assertIn("changed since", got["tail"][-1])


class Metrics(Base):
    def test_metrics_on_the_dashboard_needs_the_key_and_this_computer(self):
        from test_v4_compat import free_port, http, logged, stop, wait_until
        port = free_port()
        out = logged(self.home, "dashboard")
        self.addCleanup(out.close)
        p = subprocess.Popen([sys.executable, SCRIPT, "dashboard", "--port", str(port)], env=self.env, stdout=out,
                             stderr=subprocess.STDOUT)
        self.addCleanup(stop, p)

        def printed_key():
            with open(out.name) as f:
                got = f.read()
            return got.split("/?t=", 1)[1].split()[0] if "/?t=" in got else ""
        key = wait_until(printed_key, what="the dashboard printing its address", log=out.name, seconds=60)
        wait_until(lambda: http(port, "/metrics")[0] == 403, what="the dashboard starting", log=out.name, seconds=60)
        code, body = http(port, "/metrics", headers={"authorization": "Bearer " + key})
        self.assertEqual(code, 200, body)
        self.assertIn("studio_lock_jobs_running", parse_prometheus(body))
        code, body = http(port, "/metrics", headers={"x-studio-token": key})
        self.assertEqual(code, 200, body)
        code, _ = http(port, "/metrics", headers={"authorization": "Bearer wrong"})
        self.assertEqual(code, 403)
        code, _ = http(port, "/metrics", headers={"authorization": "Bearer " + key, "host": "evil.example:%d" % port})
        self.assertEqual(code, 403)
        code, _ = http(port, "/metrics", headers={"authorization": "Bearer " + key, "origin": "https://evil.example"})
        self.assertEqual(code, 403)
        self.in_home()
        self.board(holds=[self.hold(6, id="h1", owner="web", job="deploy --token=abcd1234secretvalue9")])
        code, body = http(port, "/api/report", headers={"x-studio-token": key})
        self.assertEqual(code, 200, body)
        self.assertEqual(json.loads(body)["running"][0]["owner"], "web")
        self.assertNotIn("abcd1234secretvalue9", body)
        code, _ = http(port, "/api/report")
        self.assertEqual(code, 403)


class AgentHelp(Base):
    def test_agents_are_told_how_to_integrate(self):
        code, out = self.cli("agent-help")
        for words in ("INTEGRATE.md", "integrate add", "own terminal"):
            self.assertIn(words, out)
        code, out = self.cli("integrate", "--help")
        self.assertIn("INTEGRATE.md", out)
        with open(os.path.join(HERE, "..", "INTEGRATE.md"), encoding="utf-8") as f:
            guide = f.read()
        for name in STABLE_NAMES:
            self.assertIn(name, guide)
        self.assertFalse(any(ch in guide for ch in ("\u2014", "\u2013")))


class GuideExamples(InHome):
    """The worked examples in INTEGRATE.md compile on every Python Studio Lock supports, and the HTTPS push refuses
    plain HTTP, a user in the address, unknown report shapes and redirects."""
    def blocks(self):
        with open(os.path.join(HERE, "..", "INTEGRATE.md"), encoding="utf-8") as f:
            return re.findall(r"```python\n(.*?)```", f.read(), re.S)

    def push_script(self):
        code = next(b for b in self.blocks() if "studio_lock_push.token" in b)
        p = os.path.join(self.cwd, "push_studio_lock.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(code)
        with open(os.path.join(self.cwd, "studio_lock_push.token"), "w") as f:
            f.write("test-token-not-real")
        return p

    def test_the_kuma_recipe_is_as_careful_as_the_worked_example(self):
        kuma = next(b for b in self.blocks() if "kuma_push.token" in b)
        for words in ("NoRedirects", "ProxyHandler({})", "hostname"):
            self.assertIn(words, kuma)

    def test_they_compile(self):
        blocks = self.blocks()
        self.assertGreaterEqual(len(blocks), 2)
        for b in blocks:
            compile(b, "INTEGRATE.md", "exec")

    def test_the_push_refuses_what_it_should(self):
        p = self.push_script()
        report = json.dumps(sl.shared_report(self.cfg))
        for url in ("http://admin.example.com/x", "https://user:pw@admin.example.com/x", "ftp://admin.example.com"):
            got = subprocess.run([sys.executable, "-I", p, url], input=report, capture_output=True, text=True,
                                 timeout=60)
            self.assertNotEqual(got.returncode, 0)
            self.assertIn("must be https", got.stderr)
        got = subprocess.run([sys.executable, "-I", p, "https://admin.invalid/x"], input='{"schema": 99}',
                             capture_output=True, text=True, timeout=60)
        self.assertIn("schema", got.stderr)
        self.assertNotEqual(got.returncode, 0)
        got = subprocess.run([sys.executable, "-I", p], input=report, capture_output=True, text=True, timeout=60)
        self.assertIn("usage", got.stderr)

    def test_the_recipe_line_is_approved_with_its_address(self):
        p = self.push_script()
        e = self.add("admin-board", [sys.executable, "-I", p, "https://admin.invalid/api/studio-lock"],
                     on_change=True)
        self.assertIn(os.path.abspath(p), e["files"])
        self.assertEqual(e["command"][-1], "https://admin.invalid/api/studio-lock")

    def test_the_push_refuses_redirects(self):
        p = self.push_script()
        ns = {"__name__": "push", "__file__": p}
        with open(p, encoding="utf-8") as f:
            exec(compile(f.read(), p, "exec"), ns)
        req = mock.Mock(full_url="https://admin.invalid/x")
        with self.assertRaises(Exception) as e:
            ns["NoRedirects"]().redirect_request(req, None, 302, "Found", {}, "https://elsewhere.invalid/")
        self.assertIn("redirect refused", str(e.exception))


if __name__ == "__main__":
    unittest.main()
