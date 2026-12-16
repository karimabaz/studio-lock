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
        sl._INTEG.update(runs={}, stamp=None, list=[], loaded=0.0, pic=None, pic_t=0.0, pic_n=0, seen={}, warned={})
        self.addCleanup(sl.integrations_stop)
        self.out = tempfile.mkdtemp(prefix="studio-lock-out-")   # outside Studio Lock's own folder
        self.addCleanup(shutil.rmtree, self.out, True)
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
        return [sys.executable, "-c", code] + list(args)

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

    def ticks_until(self, fn, seconds=20):
        def step():
            sl.integrations_tick(self.cfg)
            return fn()
        return self.wait_for(step, seconds)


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
        self.assertEqual(fams["studio_lock_info"][0][0]["machine_name"], 'a "quoted"\\ name\nnext')

    def test_the_command_line_prints_it_and_text(self):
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
            st = sl.integration_state()
            st["live"]["t"] -= 11                       # ten seconds on
            sl.write_json(os.path.join(self.home, "integrations-state.json"), st)
            sl._INTEG["pic_t"] = 0
            self.ticks_until(lambda: read(count) == "2" and not sl._INTEG["runs"])
        with mock.patch.object(sl, "picture_fingerprint", lambda: "still"):
            sl._INTEG["pic_t"] = 0
            sl.integrations_tick(self.cfg)              # sees "still" once: a change
            st = sl.integration_state()
            st["live"]["t"] -= 11
            sl.write_json(os.path.join(self.home, "integrations-state.json"), st)
            self.ticks_until(lambda: read(count) == "3" and not sl._INTEG["runs"])
            st = sl.integration_state()
            st["live"]["t"] -= 11
            sl.write_json(os.path.join(self.home, "integrations-state.json"), st)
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
        st = sl.integration_state()
        st["timer"]["t"] -= 16
        sl.write_json(os.path.join(self.home, "integrations-state.json"), st)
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
        code = next(b for b in self.blocks() if "push_config.json" in b)
        p = os.path.join(self.cwd, "push_studio_lock.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(code)
        with open(os.path.join(self.cwd, "studio_lock_push.token"), "w") as f:
            f.write("test-token-not-real")
        return p

    def config(self, url):
        with open(os.path.join(self.cwd, "push_config.json"), "w") as f:
            json.dump({"url": url, "token_file": "studio_lock_push.token"}, f)

    def test_they_compile(self):
        blocks = self.blocks()
        self.assertGreaterEqual(len(blocks), 2)
        for b in blocks:
            compile(b, "INTEGRATE.md", "exec")

    def test_the_push_refuses_what_it_should(self):
        p = self.push_script()
        report = json.dumps(sl.shared_report(self.cfg))
        for url in ("http://admin.example.com/x", "https://user:pw@admin.example.com/x", "ftp://admin.example.com"):
            self.config(url)
            got = subprocess.run([sys.executable, p], input=report, capture_output=True, text=True, timeout=60)
            self.assertNotEqual(got.returncode, 0)
            self.assertIn("must be https", got.stderr)
        self.config("https://admin.invalid/x")
        got = subprocess.run([sys.executable, p], input='{"schema": 99}', capture_output=True, text=True, timeout=60)
        self.assertIn("schema", got.stderr)
        self.assertNotEqual(got.returncode, 0)
        ns = {"__name__": "push", "__file__": p}
        with open(p, encoding="utf-8") as f:
            exec(compile(f.read(), p, "exec"), ns)
        req = mock.Mock(full_url="https://admin.invalid/x")
        with self.assertRaises(Exception) as e:
            ns["NoRedirects"]().redirect_request(req, None, 302, "Found", {}, "https://elsewhere.invalid/")
        self.assertIn("redirect refused", str(e.exception))


if __name__ == "__main__":
    unittest.main()
