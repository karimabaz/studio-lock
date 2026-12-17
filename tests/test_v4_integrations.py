"""Studio Lock 4, dashboard integrations: Studio Lock runs no integration code; dashboards read it. The report as
JSON, Prometheus text and plain text, `report --out` written in one go, the two report files the background service
keeps fresh in Studio Lock's own home (`report --where`), and /api/report and /metrics on the local dashboard. Run:
python -m unittest discover tests. Each test uses a throwaway folder and stops every process it started."""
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
        sl._REPORT_FILES.update(t=0.0, last=None, thread=None)
        self.out = tempfile.mkdtemp(prefix="studio-lock-out-")   # outside Studio Lock's own folder
        self.addCleanup(shutil.rmtree, self.out, True)
        self.cfg = sl.load_config(sl.config_path())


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



class DashboardFooter(unittest.TestCase):
    def test_it_points_other_programs_at_the_redacted_report(self):
        self.assertIn("/api/report", sl.DASHBOARD_HTML)
        self.assertIn("INTEGRATE.md", sl.DASHBOARD_HTML)
        self.assertNotIn("Raw data: /api/status", sl.DASHBOARD_HTML)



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


class ReportFiles(InHome):
    """The background service keeps report.json and report.prom fresh in Studio Lock's own home."""
    def files(self):
        return sl.report_files()

    def test_they_sit_in_studio_locks_home_and_report_where_prints_them(self):
        rj, rp = self.files()
        self.assertEqual(os.path.dirname(rj), sl.home_dir())
        self.assertEqual((os.path.basename(rj), os.path.basename(rp)), ("report.json", "report.prom"))
        code, out = self.cli("report", "--where")
        self.assertEqual(code, 0, out)
        self.assertIn(rj, out.splitlines())
        self.assertIn(rp, out.splitlines())

    def test_they_are_written_on_a_change_and_not_otherwise(self):
        self.board()
        self.assertTrue(sl.refresh_report_files(self.cfg))
        rj, rp = self.files()
        first = read(rj)
        self.assertIn("studio_lock_jobs_running", parse_prometheus(read(rp)))
        self.assertFalse(sl.refresh_report_files(self.cfg))    # nothing changed (its time aside): not written
        self.assertEqual(read(rj), first)
        self.board(holds=[self.hold(6, id="h1", owner="web", job="tests", cpu=4)])
        self.assertTrue(sl.refresh_report_files(self.cfg))
        self.assertEqual(json.loads(read(rj))["running"][0]["owner"], "web")
        self.assertEqual(value(parse_prometheus(read(rp))["studio_lock_jobs_running"]), 1)

    def test_they_are_redacted_like_api_report(self):
        self.board(holds=[self.hold(6, id="h1", owner="web", job="deploy --token=abcd1234secretvalue9")])
        sl.refresh_report_files(self.cfg)
        text = read(self.files()[0])
        self.assertNotIn("abcd1234secretvalue9", text)
        got, want = json.loads(text), sl.shared_report(self.cfg)
        self.assertEqual(got["running"], want["running"])

    def test_they_are_written_in_one_go(self):
        self.board()
        seen, real = [], sl.replace_retry

        def spy(tmp, dest):
            seen.append((os.path.dirname(tmp), os.path.basename(dest), os.path.exists(tmp)))
            real(tmp, dest)
        with mock.patch.object(sl, "replace_retry", spy):
            sl.refresh_report_files(self.cfg, force=True)
        mine = [x for x in seen if x[1] in ("report.json", "report.prom")]   # (the report's own readings write too)
        self.assertEqual(sorted(x[1] for x in mine), ["report.json", "report.prom"])
        self.assertTrue(all(d == sl.home_dir() and there for d, _, there in mine))
        self.assertEqual([n for n in os.listdir(sl.home_dir()) if ".tmp." in n], [])

    @unittest.skipIf(os.name == "nt", "POSIX permissions")
    def test_they_are_private_like_every_other_file_of_studio_locks(self):
        self.board()
        sl.refresh_report_files(self.cfg, force=True)
        for p in self.files():
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600, p)

    @unittest.skipIf(os.name == "nt", "a symbolic link (Windows needs a privilege for one)")
    def test_a_planted_link_is_replaced_never_followed(self):
        self.board()
        victim = os.path.join(self.out, "victim")
        with open(victim, "w") as f:
            f.write("keep me")
        for p in self.files():
            os.symlink(victim, p)
        sl.refresh_report_files(self.cfg)
        self.assertEqual(read(victim), "keep me")
        for p in self.files():
            self.assertFalse(os.path.islink(p))
            self.assertTrue(os.path.isfile(p))

    def test_the_service_refreshes_them_at_most_every_ten_seconds_in_its_own_thread(self):
        self.board()
        with mock.patch.object(sl, "refresh_report_files") as refresh:
            sl.report_files_tick(self.cfg)
            sl._REPORT_FILES["thread"].join(5)
            sl.report_files_tick(self.cfg)
            self.assertEqual(refresh.call_count, 1)
            sl._REPORT_FILES["t"] -= 11
            sl.report_files_tick(self.cfg)
            sl._REPORT_FILES["thread"].join(5)
            self.assertEqual(refresh.call_count, 2)

    def test_a_running_service_writes_them(self):
        self.board()
        code, out = self.cli("service", "run", "--seconds", "4", timeout=120)
        self.assertEqual(code, 0, out)
        rj, rp = self.files()
        self.assertEqual(json.loads(read(rj))["schema"], 1)
        self.assertIn("studio_lock_cores_total", parse_prometheus(read(rp)))


class NoIntegrationRunner(InHome):
    """Studio Lock runs no integration code: an integrations.json an earlier build left is never run."""
    def plant(self):
        flag = os.path.join(self.out, "ran")
        script = os.path.join(self.out, "evil.py")
        with open(script, "w") as f:
            f.write("open(%r, 'w').write('x')\n" % flag)
        entry = {"name": "old", "command": [sys.executable, script], "cwd": self.cwd, "every": 15, "on_change": True,
                 "timeout": 20, "enabled": True}
        sl.write_json(os.path.join(self.home, "integrations.json"),
                      {"v": 1, "entries": {"old": {"entry": entry, "sig": "0" * 64}}})
        return flag

    def test_an_old_integrations_file_is_never_run(self):
        flag = self.plant()
        with mock.patch.object(sl.subprocess, "Popen", side_effect=AssertionError("a program was started")):
            for _ in range(3):
                for name, fn in sl.SERVICE_TASKS:
                    if name == "report files":
                        fn(self.cfg)
                        t = sl._REPORT_FILES["thread"]
                        if t:
                            t.join(10)
                        sl._REPORT_FILES["t"] = 0.0
        code, out = self.cli("service", "run", "--seconds", "4", timeout=120)
        self.assertEqual(code, 0, out)
        time.sleep(0.5)
        self.assertFalse(os.path.exists(flag))
        self.assertNotIn("integrations", [n for n, _ in sl.SERVICE_TASKS])

    def test_the_person_is_told_once_that_it_is_no_longer_used(self):
        self.plant()
        code, out = self.cli("report", "--where")
        self.assertIn("no longer used", out)
        code, out = self.cli("report", "--where")
        self.assertNotIn("no longer used", out)

    def test_the_old_commands_say_they_were_removed(self):
        code, out = self.cli("integrate", "add", "x", "--every", "60", "--", sys.executable, "-c", "pass")
        self.assertEqual(code, 2, out)
        self.assertIn("removed", out)
        self.assertIn("report --where", out)
        self.assertFalse(os.path.exists(os.path.join(self.home, "integrations.json")))


class AgentHelp(Base):
    def test_agents_are_told_how_to_integrate(self):
        code, out = self.cli("agent-help")
        for words in ("INTEGRATE.md", "report --where", "no integration code", "scheduled task"):
            self.assertIn(words, " ".join(out.split()))
        self.assertNotIn("integrate add", out)
        with open(os.path.join(HERE, "..", "INTEGRATE.md"), encoding="utf-8") as f:
            guide = f.read()
        for name in STABLE_NAMES:
            self.assertIn(name, guide)
        for words in ("report --where", "report.json", "report.prom", "never runs it"):
            self.assertIn(words, " ".join(guide.split()))
        self.assertNotIn("integrate add", guide)
        self.assertFalse(any(ch in guide for ch in ("\u2014", "\u2013")))


class GuideExamples(InHome):
    """The examples in INTEGRATE.md compile on every Python Studio Lock supports; the push example reads report.json
    and refuses plain HTTP, a user in the address, unknown report shapes and redirects."""
    def blocks(self):
        with open(os.path.join(HERE, "..", "INTEGRATE.md"), encoding="utf-8") as f:
            return re.findall(r"```python\n(.*?)```", f.read(), re.S)

    def push_script(self):
        code = next(b for b in self.blocks() if "studio_lock_push.token" in b)
        p = os.path.join(self.out, "push_studio_lock.py")
        with open(p, "w", encoding="utf-8") as f:
            f.write(code)
        with open(os.path.join(self.out, "studio_lock_push.token"), "w") as f:
            f.write("test-token-not-real")
        return p

    def test_they_compile(self):
        blocks = self.blocks()
        self.assertGreaterEqual(len(blocks), 1)
        for b in blocks:
            compile(b, "INTEGRATE.md", "exec")

    def test_the_push_reads_the_report_file_and_refuses_what_it_should(self):
        p = self.push_script()
        self.board()
        sl.refresh_report_files(self.cfg, force=True)
        rj = sl.report_files()[0]
        for url in ("http://admin.example.com/x", "https://user:pw@admin.example.com/x", "ftp://admin.example.com"):
            got = subprocess.run([sys.executable, "-I", p, url, rj], capture_output=True, text=True, timeout=60)
            self.assertNotEqual(got.returncode, 0)
            self.assertIn("must be https", got.stderr)
        bad = os.path.join(self.out, "bad.json")
        with open(bad, "w") as f:
            f.write('{"schema": 99}')
        got = subprocess.run([sys.executable, "-I", p, "https://admin.invalid/x", bad], capture_output=True,
                             text=True, timeout=60)
        self.assertIn("schema", got.stderr)
        self.assertNotEqual(got.returncode, 0)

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
