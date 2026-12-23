"""Studio Lock 4, dashboard integrations: Studio Lock runs no integration code; dashboards read it. The report as
JSON, Prometheus text and plain text, `report --out` written in one go, the two report files the background service
keeps fresh in Studio Lock's own home (`report --where`), and /api/report and /metrics on the local dashboard. Run:
python -m unittest discover tests. Each test uses a throwaway folder and stops every process it started."""
import contextlib
import datetime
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
    "studio_lock_gpu_booked", "studio_lock_jobs_running", "studio_lock_jobs_waiting", "studio_lock_jobs_asked_once",
    "studio_lock_jobs_paused",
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
        self.assertEqual(value(fams["studio_lock_cores_free"]), 12)    # v4's rules (the default): nothing kept
        self.assertEqual(value(fams["studio_lock_cores_kept"]), 0)     # aside, 16 budget, 4 booked
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_V4_OWNERS": "none"}):    # v3's rules: 16 cores, 4 kept:
            v3 = parse_prometheus(sl.report_prometheus(sl.shared_report(self.cfg)))   # 12 budget, 4 booked
        self.assertEqual(value(v3["studio_lock_cores_free"]), 8)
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
        self.assertIn("booked 0 of 16 cores", out)                     # v4's rules: no cores kept aside
        code, out = self.cli("report", "--format", "text", env={"STUDIO_LOCK_V4_OWNERS": "none"})
        self.assertIn("booked 0 of 12 cores", out)                     # v3's: 4 of 16 kept for the person
        code, out = self.cli("report")
        self.assertEqual(json.loads(out)["schema"], 1)                  # the default is still the JSON


class WrittenInOneGo(InHome):
    def test_out_replaces_the_file_through_a_temporary_one(self):
        dest = os.path.join(self.out, "studio_lock.prom")
        with open(dest, "w") as f:
            f.write("old")
        seen = []
        real_rename, real_retry = os.rename, sl.replace_retry

        def look():
            with open(dest) as f:
                seen.append(f.read())                    # until the rename, readers see the old file

        def by_fd(a, b, **k):
            look()
            return real_rename(a, b, **k)

        def by_name(a, b):
            look()
            return real_retry(a, b)
        with mock.patch.object(sl.os, "rename", by_fd), mock.patch.object(sl, "replace_retry", by_name):
            sl.write_out(dest, "new text\n")
        self.assertEqual(seen, ["old"])
        with open(dest) as f:
            self.assertEqual(f.read(), "new text\n")
        self.assertEqual(os.listdir(self.out), ["studio_lock.prom"])  # no temporary file left

    def test_a_failed_write_leaves_the_old_file_and_no_temporary(self):
        dest = os.path.join(self.out, "r.json")
        with open(dest, "w") as f:
            f.write("old")
        with mock.patch.object(sl, "replace_retry", side_effect=OSError("disk full")), \
                mock.patch.object(sl.os, "rename", side_effect=OSError("disk full")):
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

    def test_report_where_prints_paths_a_narrow_console_cant_show_as_utf8(self):
        home = os.path.join(self.out, "Zo\u00eb \u674e")
        os.makedirs(home)
        code, out = self.cli("report", "--where", env={"STUDIO_LOCK_HOME": home, "PYTHONIOENCODING": "cp1252"})
        self.assertEqual(code, 0, out)
        self.assertIn(os.path.join(home, "report.json"), out.splitlines())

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
        with open(script, "w", encoding="utf-8") as f:     # (the folder's name may not be ASCII)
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


class RedactBeforeCutting(InHome):
    """Fix round: a secret is redacted before any cut (the long-string rule needs the whole token)."""
    TOKEN = "Zq8vR2mN7xKp4LwT9bYc3HfJ6dGs1AeU5oPi"

    def test_redact_and_clip(self):
        long = "x " * 995 + "y" + self.TOKEN
        self.assertNotIn(self.TOKEN[:12], sl.redact(long))           # cut off at 2000 characters: still hidden
        owner = "agent-" + "a" * 24 + " " + self.TOKEN
        self.assertNotIn(self.TOKEN[:12], sl.clip(owner, 60))
        self.assertNotIn(self.TOKEN[:12], repr(sl._week(7, rows=[
            {"kind": "released", "owner": owner, "held_minutes": 5}])["owners"]))

    def test_an_owner_and_a_job_from_the_command_line(self):
        owner = "agent-" + "a" * 24 + " " + self.TOKEN
        job = "x" * 180 + " deploy " + self.TOKEN
        code, out = self.cli("run", "--owner", owner, "--job", job, "--minutes", "1", "--", sys.executable, "-c",
                             "pass")
        self.assertEqual(code, 0, out)
        code, out = self.cli("report")
        self.assertNotIn(self.TOKEN[:12], out)
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            jobs = [json.loads(x).get("job") for x in f if x.strip()]
        self.assertTrue([j for j in jobs if j and "deploy" in j])
        self.assertFalse([j for j in jobs if j and self.TOKEN[:12] in j])


class ReportFilesFixRound(InHome):
    def test_live_numbers_alone_are_written_at_most_once_a_minute(self):
        self.board()
        cpu = iter(range(1, 1000))
        with mock.patch.object(sl, "quick_live", lambda: {"cpu": float(next(cpu)), "avail_gb": 1.0, "gpu": None}):
            self.assertTrue(sl.refresh_report_files(self.cfg))
            self.assertFalse(sl.refresh_report_files(self.cfg))      # only the live reading moved
            sl._REPORT_FILES["written"] -= 61
            self.assertTrue(sl.refresh_report_files(self.cfg))

    def test_no_processor_sample_no_graphics_probe_no_reading_written(self):
        self.board(holds=[self.hold(6, id="h1", owner="web", job="render", gpu=True)])
        boom = mock.Mock(side_effect=AssertionError("a probe ran"))
        with mock.patch.object(sl, "gpu_percent", boom), mock.patch.object(sl, "cpu_percent", boom), \
                mock.patch.object(sl, "gpu_cards", boom), mock.patch.object(sl, "keep_reading", boom), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_LIVE": ""}):
            sl.refresh_report_files(self.cfg, force=True)
            sl.refresh_report_files(self.cfg, force=True)
        boom.assert_not_called()

    def test_windows_programs_start_without_a_window(self):
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl.subprocess, "run") as run:
            sl.run_quiet(["typeperf"], capture_output=True)
            sl.run_quiet(["x"], creationflags=0x4000)
        self.assertEqual(run.call_args_list[0].kwargs["creationflags"], 0x08000000)
        self.assertEqual(run.call_args_list[1].kwargs["creationflags"], 0x08000000 | 0x4000)
        with open(sl.__file__, encoding="utf-8") as f:
            self.assertEqual(f.read().count("subprocess.run("), 1)   # only inside run_quiet

    def test_a_clock_set_back_never_stops_the_refresh(self):
        sl._REPORT_FILES["t"] = time.time() + 3600
        with mock.patch.object(sl, "refresh_report_files") as refresh:
            sl.report_files_tick(self.cfg)
            sl._REPORT_FILES["thread"].join(5)
        refresh.assert_called_once()

    def test_a_planted_file_at_the_temporary_name_is_left_alone(self):
        self.board()
        rj = sl.report_files()[0]
        fixed = mock.Mock(hex="abcdef" + "0" * 26)
        planted = rj + ".tmp.%d.abcdef" % os.getpid()
        with open(planted, "w") as f:
            f.write("not mine")
        with mock.patch.object(sl.uuid, "uuid4", return_value=fixed):
            with self.assertRaises(OSError):
                sl.refresh_report_files(self.cfg, force=True)
        self.assertEqual(read(planted), "not mine")


class OutNeverOverStudioLocksFiles(InHome):
    def test_its_files_outside_the_home_are_refused(self):
        hist, cfg = os.path.join(self.out, "history.jsonl"), os.path.join(self.out, "config.json")
        for p in (hist, cfg):
            with open(p, "w") as f:
                f.write("keep")
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HISTORY": hist, "STUDIO_LOCK_CONFIG": cfg}):
            for p in (hist, cfg):
                with self.assertRaises(OSError):
                    sl.write_out(p, "x")
                self.assertEqual(read(p), "keep")

    @unittest.skipIf(os.name == "nt", "links")
    def test_a_link_or_hard_link_never_leads_into_them(self):
        hist = os.path.join(self.out, "history.jsonl")
        with open(hist, "w") as f:
            f.write("keep")
        os.link(hist, os.path.join(self.out, "twin"))
        os.symlink(self.home, os.path.join(self.out, "door"))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HISTORY": hist}):
            with self.assertRaises(OSError):
                sl.write_out(os.path.join(self.out, "twin"), "x")      # the same file by another name
            with self.assertRaises(OSError):
                sl.write_out(os.path.join(self.out, "door", "report.json"), "x")
            with self.assertRaises(OSError):
                sl.write_out(os.path.join(self.out, "door", "..", os.path.basename(self.home), "x.json"), "x")
        self.assertEqual(read(hist), "keep")

    @unittest.skipIf(os.name == "nt", "POSIX: everything inside the opened folder")
    def test_the_write_happens_inside_the_opened_folder(self):
        calls, real = [], os.open

        def spy(p, flags, *a, **k):
            calls.append((p, k.get("dir_fd")))
            return real(p, flags, *a, **k)
        with mock.patch.object(sl.os, "open", spy):
            sl.write_out(os.path.join(self.out, "r.prom"), "x")
        i = [c[0] for c in calls].index(os.path.realpath(self.out))
        self.assertTrue(calls[i + 1][0].startswith("r.prom.tmp."))
        self.assertIsNotNone(calls[i + 1][1])            # the temporary file: opened relative to that folder


MUST_REDACT = ["correct-horse-battery-staple-orange-violet-moon", "7c5nf8-iff6po-x48z4b-dfu2oj-n9dvr8-1286mu",
               "nuvjkjk-fiyrbpm-mqrqhlx-pbgetex-fzaasmk", "y9AouCb-EZduP1f-ms9rpzd-kjTomz9-ubBq18b",
               "41927768-a72d-4daf-af99-922540509058", ("tskey-" + "auth-" + "kFAKE" + "TEST" + "CNTRL-" + "00000000000000000000000000000"),
               "wss://relay.example.com/socket/q8ZtR3vXw9LmN2pKa7", "wss://relay.example.com/live/9f8e7d6c5b4a39281706"]


class JobIdentity(InHome):
    """Last round: a job's shown name is redacted, but two different jobs never collapse into one."""
    def test_names_that_redact_alike_stay_two_jobs(self):
        a, b = sl.job_name("deploy --token AAAA1111"), sl.job_name("deploy --token BBBB2222")
        self.assertTrue(a.startswith("deploy --token ***") and b.startswith("deploy --token ***"), (a, b))
        self.assertNotEqual(a, b)
        self.assertNotIn("AAAA1111", a)
        self.assertEqual(sl.job_name("deploy --token AAAA1111"), a)        # the same text: the same name
        self.assertEqual(sl.job_name("plain tests"), "plain tests")       # nothing redacted: nothing added
        self.assertNotEqual(sl.learn_keys("o", "build", a, None), sl.learn_keys("o", "build", b, None))

    def test_paths_and_dotted_names_stay_readable_and_secrets_do_not(self):
        for name in ("com.b7collective.reader.ReaderTestSuite", "tests/test_payment_gateway_v2_flow_end_to_end.py",
                     "src/main/java/com/b7collective/reader/reader-activity.kt"):
            self.assertEqual(sl.redact(name, names=True), name)
            self.assertEqual(sl.job_name(name), name)
        for secret in MUST_REDACT + ["a94a8fe5ccb19ba61c4c0873d391e987982fbbd3"]:
            self.assertNotIn(secret[-12:], sl.redact(secret, names=True), secret)
            self.assertNotIn(secret[-12:], sl.job_name("run " + secret), secret)

    def test_the_tag_survives_redaction_cuts_and_learning_keys(self):
        raw = "SECRETabcdefghijklmnopqrstuvwxyz1234567 rotate token"
        a = sl.job_name(raw)
        self.assertTrue(sl.JOB_TAG.search(a), a)
        self.assertEqual(sl.redact(a, names=True), a)               # a flag word before it never eats the tag
        self.assertEqual(sl.shown_job(a), a)
        self.assertEqual(sl.job_name(a), a)                         # idempotent: a ticket's name handed on
        for x in ("deploy --token AAAA1111", "x" * 300 + " --token Q", "plain tests", raw):
            self.assertEqual(sl.job_name(sl.job_name(x)), sl.job_name(x), x)
            self.assertEqual(sl.shown_job(sl.job_name(x)), sl.job_name(x), x)
        long_a, long_b = sl.job_name("y " * 60 + "--token AAAA"), sl.job_name("y " * 60 + "--token BBBB")
        self.assertNotEqual(sl.job_key(long_a), sl.job_key(long_b))       # the tag survives job_key's cut to 80
        self.assertNotEqual(sl.fingerprint("o", "build", long_a), sl.fingerprint("o", "build", long_b))
        self.assertTrue(sl.JOB_TAG.search(sl.clip(long_a, 30, names=True)))

    def test_a_default_name_with_nothing_hidden_gets_no_tag(self):
        self.assertEqual(sl.job_name("/usr/bin/python3 -c pass", shown="app: python# -c pass"), "app: python# -c pass")
        self.assertTrue(sl.JOB_TAG.search(sl.job_name("/usr/bin/python3 -c pass --token A",
                                                      shown="app: python# -c pass --token ***")))

    def test_run_with_no_job_keeps_paths_that_differ_in_hidden_pieces_apart(self):
        self.board(holds=[self.hold(60, id="hog", owner="big", job="hog")])
        for arg in ("./out/release-candidate-android-tv-build-one", "./out/release-candidate-android-tv-build-two",
                    "/home/u/vault/nuvjkjk-fiyrbpm-mqrqhlx-pbgetex-fzaasmk",
                    "/home/u/vault/qwhzkpe-rtbvnmx-lkjhgfd-poiuytr-mnbvcxz"):
            code, out = self.cli("run", "--owner", "a", "--minutes", "5", "--mem", "20", "--wait", "0", "--",
                                 sys.executable, "-c", "pass", arg)
            self.assertEqual(code, sl.BUSY, out)
        queue = [q for q in self.read_board()["queue"] if q.get("owner") == "a"]
        self.assertEqual(len(queue), 4, [q["job"] for q in queue])
        self.assertTrue(all(sl.JOB_TAG.search(q["job"]) for q in queue))

    def test_the_export_keeps_the_tag(self):
        job = sl.job_name("deploy " + "y " * 60 + "--token " + "A" * 20)
        self.assertTrue(sl.JOB_TAG.search(job))
        sl.log_event("released", owner="a", job=job, type="build", held_minutes=3, outcome="ok")
        dest = os.path.join(self.out, "e.json")
        with contextlib.redirect_stdout(io.StringIO()):
            sl.export_month(sl.iso()[:7], dest)
        with open(dest, encoding="utf-8") as f:
            got = json.load(f)["jobs"][0]["job"]
        self.assertTrue(sl.JOB_TAG.search(got), got)
        self.assertLessEqual(len(got), 80)

    def test_run_with_no_job_keeps_two_commands_apart(self):
        self.board(holds=[self.hold(60, id="hog", owner="big", job="hog")])     # nothing else fits
        for token in ("AAAA1111", "BBBB2222"):
            code, out = self.cli("run", "--owner", "a", "--minutes", "5", "--mem", "20", "--wait", "0", "--",
                                 sys.executable, "-c", "pass", "--token", token)
            self.assertEqual(code, sl.BUSY, out)
        queue = [q for q in self.read_board()["queue"] if q.get("owner") == "a"]
        self.assertEqual(len(queue), 2, queue)
        self.assertFalse([q for q in queue if "AAAA1111" in q["job"] or "BBBB2222" in q["job"]])

    def test_the_key_is_made_once_and_mended(self):
        p = os.path.join(self.home, "job-names.key")
        first = sl._job_tag_key()
        self.assertEqual(sl._job_tag_key(), first)
        if os.name != "nt":
            self.assertEqual(os.stat(p).st_mode & 0o777, 0o600)
        with open(p, "wb") as f:
            f.write(b"short")                                       # damaged: made again
        again = sl._job_tag_key()
        self.assertTrue(again and again != b"short" and len(again) == 64)
        with open(p, "rb") as f:
            self.assertEqual(f.read().strip(), again)               # what it returns is what is on disk
        self.assertTrue([n for n in os.listdir(self.home) if n.startswith("job-names.key.damaged.")])
        blocker = os.path.join(self.out, "a-file")
        with open(blocker, "w") as f:
            f.write("x")                                            # a key "inside" a file: can't be made
        with mock.patch.object(sl, "person_path", lambda n: os.path.join(blocker, n)), \
                mock.patch.object(sl, "log_event") as logged:
            sl._TAG_KEY["told"] = False
            self.assertIsNone(sl._job_tag_key())
            self.assertIsNone(sl._job_tag_key())
        self.assertEqual(len([c for c in logged.call_args_list if c.args[0] == "job_key_missing"]), 1)

    def test_two_waiting_jobs_whose_names_redact_alike_keep_two_places_in_line(self):
        self.board(holds=[self.hold(60, id="hog", owner="big", job="hog")])     # nothing else fits
        for token in ("AAAA1111aaaa2222bbbb3333cccc4444dddd", "EEEE5555ffff6666gggg7777hhhh8888iiii"):
            code, out = self.cli("claim", "--owner", "a", "--job", "build " + token, "--minutes", "5", "--pid",
                                 str(os.getpid()), "--mem", "20")
            self.assertEqual(code, sl.BUSY, out)
        queue = [q for q in self.read_board()["queue"] if q.get("owner") == "a"]
        self.assertEqual(len(queue), 2, queue)
        self.assertEqual(len({q["job"] for q in queue}), 2)
        self.assertFalse([q for q in queue if "AAAA1111" in q["job"] or "EEEE5555" in q["job"]])


class ReportFilesLastRound(InHome):
    def test_a_running_jobs_clock_alone_never_rewrites_them(self):
        h = self.hold(6, id="h1", owner="web", job="tests", started=sl.iso(sl.now() - datetime.timedelta(minutes=5)))
        self.board(holds=[h])
        self.assertTrue(sl.refresh_report_files(self.cfg))
        real = sl.minutes_since
        with mock.patch.object(sl, "minutes_since", lambda t: None if real(t) is None else real(t) + 4):
            self.assertFalse(sl.refresh_report_files(self.cfg))      # four minutes later: only its clock moved
        self.board(holds=[h, self.hold(2, id="h2", owner="art", job="render")])
        self.assertTrue(sl.refresh_report_files(self.cfg))           # a new job: rewritten

    def test_graphics_come_from_a_recent_reading_or_not_at_all(self):
        self.board(holds=[self.hold(6, id="h1", owner="web", job="render", gpu=True)])
        card = {"cards": [{"id": "nv0", "name": "card", "total_gb": 24.0, "used_gb": 3.0}], "unified": False}
        with mock.patch.dict(sl._GPU, {"v": card, "t": time.time() - 600}), \
                mock.patch.object(sl, "gpu_cards", side_effect=AssertionError("a graphics probe ran")):
            g = sl.shared_report(self.cfg, quick=True)["graphics"]
            self.assertEqual((g["cards"], g.get("graphics_stale")), ([], True))
        with mock.patch.dict(sl._GPU, {"v": card, "t": time.time() - 5}), \
                mock.patch.object(sl, "gpu_cards", side_effect=AssertionError("a graphics probe ran")):
            g = sl.shared_report(self.cfg, quick=True)["graphics"]
            self.assertEqual([c["id"] for c in g["cards"]], ["nv0"])
            self.assertNotIn("graphics_stale", g)

    def test_the_hourly_notice_survives_a_clock_set_back(self):
        sl._REPORT_FILES.update(told=time.time() + 10 ** 6, t=0.0)
        with mock.patch.object(sl, "refresh_report_files", side_effect=OSError("disk")), \
                mock.patch.object(sl, "log_event") as logged:
            sl.report_files_tick(self.cfg)
            sl._REPORT_FILES["thread"].join(5)
        self.assertTrue([c for c in logged.call_args_list if c.args[0] == "service_error"])


class ListsRedactBeforeCutting(InHome):
    TOKEN = "Zq8vR2mN7xKp4LwT9bYc3HfJ6dGs1AeU5oPi"

    def test_ticket_list(self):
        t = {"id": "t0123abcd", "state": "waiting", "owner": "agent " + self.TOKEN, "job": "deploy " + self.TOKEN,
             "created": sl.iso()}
        with mock.patch.object(sl, "all_tickets", return_value=[t]), mock.patch.object(sl, "ticket_check", lambda x: x):
            for js in (False, True):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    sl.ticket_command(mock.Mock(action="list", json=js, id=None), self.cfg)
                self.assertNotIn(self.TOKEN[:10], out.getvalue())

    def test_sweep(self):
        left = [{"pid": 4242, "program": "node", "owner": "a", "job": "deploy " + self.TOKEN, "idle_minutes": 3}]
        orphan = {4243: (1, 0, 0.1, "node server.js --api-key " + self.TOKEN + " --headless")}
        with mock.patch.object(sl, "proc_table", return_value=orphan), \
                mock.patch.object(sl, "leftovers_now", return_value=left), \
                mock.patch.object(sl, "leaks", return_value=[]):
            for js in (False, True):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    sl.sweep(js)
                self.assertNotIn(self.TOKEN[:10], out.getvalue())


def wrapped(x):
    """A must-redact string as it shows up in real commands: bare, in a path, after a dot, in an address without a
    scheme, before an extension."""
    if "://" in x:
        return [x]
    return [x, "./x/%s.txt" % x, "a.%s" % x, "host.tld/p/%s" % x, "/tmp/%s.txt" % x]


def core(x):
    """A fragment of the secret that must never show (its last 12 characters, or the path's last part's)."""
    return x.rstrip("/").split("/")[-1][-12:]


class SecretsWinEverywhere(InHome):
    """Each must-redact string, bare and wrapped, as a job name or in a command, never shows in job names, the
    history, the report, the report files, /metrics, ticket list, the sweep or the export."""
    ALL = [w for x in MUST_REDACT for w in wrapped(x)]

    def check(self, texts):
        for x in MUST_REDACT:
            for t in texts:
                self.assertNotIn(core(x), t, x)

    def test_every_surface_in_process(self):
        holds = [self.hold(2, id="h%d" % i, owner="a", job=sl.job_name("run " + w)) for i, w in enumerate(self.ALL)]
        holds += [self.hold(2, id="j%d" % i, owner="a", job=sl.job_name(w)) for i, w in enumerate(self.ALL)]
        self.board(holds=holds)
        texts = [h["job"] for h in holds]
        texts += [json.dumps(sl.shared_report(self.cfg)), sl.report_prometheus(sl.shared_report(self.cfg))]
        sl.refresh_report_files(self.cfg, force=True)
        texts += [read(p) for p in sl.report_files()]
        tickets = [{"id": "t%08x" % i, "state": "waiting", "owner": "a", "job": "run " + w, "created": sl.iso()}
                   for i, w in enumerate(self.ALL)]
        with mock.patch.object(sl, "all_tickets", return_value=tickets), \
                mock.patch.object(sl, "ticket_check", lambda x: x):
            for js in (False, True):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    sl.ticket_command(mock.Mock(action="list", json=js, id=None), self.cfg)
                texts.append(out.getvalue())
        table = {4000 + i: (1, 0, 0.1, "node --headless " + w) for i, w in enumerate(self.ALL)}
        with mock.patch.object(sl, "proc_table", return_value=table), \
                mock.patch.object(sl, "leftovers_now", return_value=[]), mock.patch.object(sl, "leaks", return_value=[]):
            for js in (False, True):
                with contextlib.redirect_stdout(io.StringIO()) as out:
                    sl.sweep(js)
                texts.append(out.getvalue())
        texts += [sl.cmd_fingerprint([sys.executable, "-c", "pass", w]) for w in self.ALL]
        self.check(texts)

    def test_every_surface_from_the_command_line(self):
        for i, x in enumerate(MUST_REDACT):
            w = wrapped(x)[i % len(wrapped(x))]
            code, out = self.cli("run", "--owner", "a", "--job", "deploy " + w, "--minutes", "1", "--", sys.executable,
                                 "-c", "pass")
            self.assertEqual(code, 0, out)
            code, out = self.cli("run", "--owner", "a", "--minutes", "1", "--", sys.executable, "-c", "pass", w)
            self.assertEqual(code, 0, out)
        texts = [read(os.path.join(self.home, "history.jsonl"))]
        for args in (("report",), ("report", "--format", "prometheus"), ("report", "--format", "text"),
                     ("status", "--json")):
            texts.append(self.cli(*args)[1])
        month = sl.iso()[:7]
        dest = os.path.join(self.out, "export.json")
        code, out = self.cli("export", "--month", month, "--out", dest)
        self.assertEqual(code, 0, out)
        texts.append(read(dest))
        self.check(texts)


class ModelNamesStayReadable(unittest.TestCase):
    def test_a_models_own_name_keeps_its_groups_and_a_code_does_not(self):
        for m in ("claude-opus-4-5", "gemini-2.5-pro-preview-06-05", "gpt-4o-mini-2024-07-18", "qwen3-coder-30b-a3b"):
            self.assertEqual(sl.agent_value(m), m)
        for code in ("nuvjkjk-fiyrbpm-mqrqhlx-pbgetex-fzaasmk", "correct-horse-battery-staple-orange"):
            self.assertEqual(sl.agent_value(code), "***")
        self.assertEqual(sl.redact("claude-opus-4-5-extra-words", names=True), "***")   # job names: the firm rule


class FuzzSecretShapes(InHome):
    """Random secrets of the shapes the rules name, embedded in random paths and dotted names (a fixed seed)."""
    def secret(self, rnd):
        lower = "abcdefghijklmnopqrstuvwxyz"
        mixed = lower + lower.upper() + "0123456789"
        kind = rnd.randrange(3)
        if kind == 0:                                   # 4 to 6 groups joined by "-"
            return "-".join("".join(rnd.choice(lower + "0123456789") for _ in range(rnd.randint(3, 8)))
                            for _ in range(rnd.randint(4, 6)))
        if kind == 1:                                   # 2 or 3 groups, 16+ characters, letters and digits
            while True:
                gs = ["".join(rnd.choice(mixed) for _ in range(rnd.randint(6, 10))) for _ in range(rnd.randint(2, 3))]
                joined = "".join(gs)
                if len(joined) >= 16 and re.search(r"\d", joined) and re.search(r"[A-Za-z]", joined):
                    return "-".join(gs)
        return "".join(rnd.choice(mixed) for _ in range(rnd.randint(24, 40)))   # one long run

    def test_no_fuzzed_secret_survives(self):
        import random
        rnd = random.Random(20261217)
        words = ["src", "tests", "app", "build", "com", "example", "reader", "home", "u", "vault", "tmp", "data"]
        exts = ["txt", "json", "py", "kt", "log", ""]
        for _ in range(3000):
            sec = self.secret(rnd)
            parts = [rnd.choice(words) for _ in range(rnd.randint(0, 3))] + [sec]
            sep = rnd.choice(["/", ".", "\\", "/"])
            text = sep.join(parts) + (("." + rnd.choice(exts)) if rnd.random() < 0.5 and exts else "")
            text = rnd.choice(["", "./", "/", "host.tld/p/", "a.", "KEY=", "u@"]) + text
            for out in (sl.redact(text, names=True), sl.redact(text), sl.job_name("run " + text),
                        sl.cmd_fingerprint([sys.executable, text])):
                self.assertNotIn(sec, out, text)
                self.assertNotIn(re.sub(r"\d+", "#", sec), out, text)
            j = sl.job_name("run " + text)
            self.assertEqual(sl.job_name(j), j, text)
            self.assertTrue(sl.JOB_TAG.search(j), (text, j))       # hidden: tagged


class FinalCheckOfAbeee5b(InHome):
    """The final check of abeee5b: each finding with a test that fails without its fix."""
    def test_f1_a_model_name_needs_a_separator_and_groups_that_read_like_a_models(self):
        for m in ("claude-opus-4-5", "claude-sonnet-4-5-20250929", "gpt-5", "gpt-4o-mini", "gemini-2.5-pro",
                  "llama-3.1-70b-instruct", "qwen2.5-coder-32b", "o1-mini", "o3", "qwen3-coder-30b-a3b",
                  "gemini-2.5-pro-preview-06-05", "deepseek-r1:671b", "mixtral-8x7b-instruct-v0.1"):
            self.assertEqual(sl.agent_value(m), m)
        for code, secret in (("claude-Xk9fQ2mZ7pL4wR8tY3aB5cD", "Xk9fQ2mZ7pL4wR8tY3aB5cD"),
                             ("glm-4:Ab3dEf6hIj9kLm2nOp5qRs8t", "Ab3dEf6hIj9kLm2nOp5qRs8t"),
                             ("sonnet:hunter2hunter2hunter2hunter", "hunter2hunter2"),
                             ("yikes-horse-battery-staple", "battery-staple"),
                             ("phial-cork-lamp-tree-moon", "lamp-tree-moon"),
                             ("o1-a1b2c3d4-e5f6-7890-abcd", "a1b2c3d4"),
                             ("command-Zx81-Kq92-Lm03-Pn44", "Kq92")):
            got = sl.agent_value(code)
            self.assertNotIn(secret, got, code)
            self.assertIn("***", got, code)
        self.assertIsNone(sl.MODEL_NAME.match("yikes-horse"))
        self.assertIsNone(sl.MODEL_NAME.match("phial-cork"))

    def test_f1_a_random_token_after_a_model_family_is_hidden_whole(self):
        import random
        import string
        rnd = random.Random(5517)
        families = ["claude", "gpt", "gemini", "llama", "qwen", "o3", "phi", "yi", "grok", "sonnet", "glm", "command"]
        for _ in range(3000):
            fam, sep = rnd.choice(families), rnd.choice(["-", "-", ":", "_", "."])
            tok = "".join(rnd.choice(string.ascii_letters + string.digits) for _ in range(rnd.randint(16, 34)))
            got = sl.agent_value(fam + sep + tok)
            self.assertIn(got, ("***", fam + sep + "***"), fam + sep + tok)

    def test_f2_key_assignments_and_values_after_a_secrets_name_hide(self):
        for text, secret in (("ENCRYPTION_KEY=s3cr3tv4lue", "s3cr3tv4lue"), ("SIGNING_KEY=abc", "abc"),
                             ("deploy KEY=hunter2", "hunter2"), ("deploy key=hunter2", "hunter2"),
                             ("setx DB_PASSWORD q1w2e3", "q1w2e3"), ("set -x DB_TOKEN q1w2e3", "q1w2e3"),
                             ("aws configure set aws_secret_access_key q1w2e3", "q1w2e3"),
                             ("setx ENCRYPTION_KEY q1w2e3", "q1w2e3"), ("set MY_PASSPHRASE q1w2e3", "q1w2e3"),
                             ("deploy --otp 918273", "918273"), ("smbclient //h/share -U karl%q1w2e3", "q1w2e3"),
                             ("lftp -u karl,q1w2e3 host", "q1w2e3"),
                             ('push {"passphrase": "q1w2e3 z9", "session": "zz8812"}', "q1w2e3"),
                             ('push {"passphrase": "q1w2e3 z9", "session": "zz8812"}', "zz8812")):
            self.assertNotIn(secret, sl.redact(text, names=True), text)
            j = sl.job_name(text)
            self.assertNotIn(secret, j, text)
            self.assertEqual(sl.job_name(j), j, text)
        for prose in ("sort key order", "update the api key docs", "raise the token limit", "test_auth_flow"):
            self.assertEqual(sl.hide_values_after_secret_names(prose), prose)
        self.assertEqual(sl.redact("sort key order", names=True), "sort key order")

    def test_f3_one_piece_of_16_to_23_mixing_letters_and_digits_hides(self):
        for text, secret in (("deploy Xk9fQ2mZ7pL4wR8tY3aB5", "Xk9fQ2mZ7pL4wR8tY3aB5"),
                             ("a1b2c3d4e5f6a7b8c9d0", "a1b2c3d4e5f6a7b8c9d0"),
                             ("a.wJalrXUtnFEMIK7MDENG.b", "wJalrXUtnFEMIK7MDENG")):
            self.assertNotIn(secret, sl.redact(text, names=True), text)
            self.assertNotIn(secret, sl.job_name(text), text)
        for name in ("tests/test_v4_payment_flow.py", "test_v4_payment_flow", "com.b7collective.reader.ReaderTest"):
            self.assertEqual(sl.redact(name, names=True), name)

    def test_f4_percent_encoded_and_quoted_values_hide(self):
        for text, secrets_ in (("https%3A%2F%2Fuser%3Ahunter2%40host", ["hunter2"]),
                               ("--token%3Ds3cr3tv4lue", ["s3cr3tv4lue"]), ("token%3Ds3cr3tv4lue", ["s3cr3tv4lue"]),
                               ("deploy '--token' 's3cr3tv4lue'", ["s3cr3tv4lue"]),
                               ('deploy --password "correct horse battery"', ["correct", "horse", "battery"])):
            for out in (sl.redact(text, names=True), sl.job_name(text)):
                for x in secrets_:
                    self.assertNotIn(x, out, text)
        for kept in ("ffmpeg -i img%03d.png out%5d.png", "date +%Y%m%d", "run 100%25 done"):
            self.assertEqual(sl.redact(kept, names=True), kept)

    def test_f5_a_name_cut_to_job_max_is_tagged(self):
        a, b = sl.job_name("x " * 120 + "alpha"), sl.job_name("x " * 120 + "bravo")
        self.assertTrue(sl.JOB_TAG.search(a) and sl.JOB_TAG.search(b), (a, b))
        self.assertNotEqual(a, b)
        self.assertLessEqual(len(a), sl.JOB_MAX)
        self.assertEqual(sl.job_name(a), a)
        self.assertEqual(sl.job_name("x " * 10), "x " * 10)          # short and plain: no tag

    def test_f6_a_good_key_written_meanwhile_is_never_moved_aside(self):
        p = os.path.join(self.home, "job-names.key")
        os.makedirs(self.home, exist_ok=True)
        with open(p, "wb") as f:
            f.write(b"damaged")
        good = b"ab" * 32
        real, calls = sl._key_file_bytes, []

        def reading(path):
            calls.append(path)
            if len(calls) == 12:                        # after the last damaged read, before the move: fixed
                tmp = path + ".fixed"
                with open(tmp, "wb") as f:
                    f.write(good)
                os.replace(tmp, path)
            return real(path)
        sl._TAG_KEY.update(key=None, id=None)
        with mock.patch.object(sl, "_key_file_bytes", reading), mock.patch.object(sl.time, "sleep", lambda s: None):
            self.assertEqual(sl._job_tag_key(), good)
        self.assertFalse([n for n in os.listdir(self.home) if n.startswith("job-names.key.damaged.")])

    def test_f6_the_key_is_read_once_while_its_file_stays_the_same(self):
        p = os.path.join(self.home, "job-names.key")
        first = sl.job_name("deploy --token q1w2e3")
        real, calls = sl._key_file_bytes, []
        with mock.patch.object(sl, "_key_file_bytes", lambda path: calls.append(path) or real(path)):
            for _ in range(5):
                self.assertEqual(sl.job_name("deploy --token q1w2e3"), first)
            self.assertEqual(calls, [])
            tmp = p + ".new"
            with open(tmp, "wb") as f:
                f.write(b"cd" * 32)
            os.replace(tmp, p)                          # a new key file: read again, once
            again = sl.job_name("deploy --token q1w2e3")
            self.assertNotEqual(again, first)
            self.assertEqual(len(calls), 1)

    def test_no_learned_cache_from_an_earlier_meaning_is_reused(self):
        """STATS_VERSION 10: 5 to 7 meant different rules on two branches; 8 and 9 redacted learning keys more
        loosely."""
        for v in (5, 6, 7, 8, 9):
            hp = os.path.join(self.home, "history.jsonl")
            if os.path.exists(hp):
                os.remove(hp)
            sl.log_event("released", owner="a", type="ai", job="chat", job_key="chat", held_minutes=2, outcome="ok",
                         peak_mem_gb=2.0, avg_cores=1, hold="h0")
            st = os.stat(hp)
            old = sl._stats_fresh()
            old["learn"] = {k: [[99.0, 1, 2, None, 0, None, None, None, False]] * 3
                            for k in sl.learn_keys("a", "ai", "chat", None)}
            with open(os.path.join(self.home, "history.stats.json"), "w", encoding="utf-8") as f:
                json.dump({"v": v, "size": st.st_size, "mtime": st.st_mtime, "ino": st.st_ino, "head_len": 0,
                           "head": "", "stats": old}, f)
            sl._STATS.clear()
            self.assertIsNone(sl.learned_v4("a", "ai", "chat", None), v)


FAKE40 = "wJalrXUtnFEMIK7MDENGbPxRfiCYEXAMPLEKEY00"     # a fake key, never a real one


class FinalCheckOfAd298cd(InHome):
    """The final check of ad298cd: each finding with a test that fails without its fix (fake values only)."""
    POWERSHELL = ["$env:DB_PASSWORD = 'q1w2e3r4'", '$env:GITHUB_TOKEN = "q1w2e3r4"', "$env:API_KEY = q1w2e3r4",
                  "API_KEY = q1w2e3r4", "--token = q1w2e3r4", "password : q1w2e3r4", "KEY = q1w2e3r4",
                  "DB_PASSWORD : q1w2e3r4", "setx DB_PASSWORD = q1w2e3r4"]

    def test_1_a_space_before_equals_or_colon_never_shows_the_value(self):
        for text in self.POWERSHELL:
            self.assertNotIn("q1w2e3r4", sl.redact(text, names=True), text)
            j = sl.job_name(text)
            self.assertNotIn("q1w2e3r4", j, text)
            self.assertEqual(sl.job_name(j), j, text)
            if re.search(r"[A-Z]_?(?:PASSWORD|TOKEN|KEY)|^KEY", text):   # the helper alone: names, never prose
                self.assertNotIn("q1w2e3r4", sl.hide_values_after_secret_names(text), text)
        self.assertEqual(sl.redact("$env:DB_PASSWORD = 'q1w2e3r4'", names=True), "$env:DB_PASSWORD = ***")

    def test_1_powershell_style_end_to_end_into_the_history(self):
        for text in self.POWERSHELL[:4]:
            code, out = self.cli("run", "--owner", "a", "--job", text, "--minutes", "1", "--", sys.executable, "-c",
                                 "pass")
            self.assertEqual(code, 0, out)
            code, out = self.cli("run", "--owner", "a", "--minutes", "1", "--", sys.executable, "-c", "pass", text)
            self.assertEqual(code, 0, out)
            self.assertNotIn("q1w2e3r4", out)
        history = read(os.path.join(self.home, "history.jsonl"))
        self.assertIn("DB_PASSWORD", history)                       # the names were stored: the values were not
        self.assertNotIn("q1w2e3r4", history)

    def test_2_decoding_never_shows_what_was_hidden_before_it(self):
        for text in ("deploy --token%3Dabc C:\\x\\Ab3dEf7hIj%2FKl9nOp1rSt",
                     "deploy --token%3Dabc Ab3dEf7hIj%2FKl9nOp1rSt", "x%2F--password%3Dq1w2e3r4"):
            for out in (sl.redact(text, names=True), sl.job_name(text)):
                self.assertNotIn("Ab3dEf7hIj", out, text)
                self.assertNotIn("Kl9nOp1rSt", out, text)
                self.assertNotIn("q1w2e3r4", out, text)
        self.assertEqual(sl.redact("https%3A%2F%2Fu%3Aq1w2e3r4%40host", names=True).count("q1w2e3r4"), 0)

    def test_3_a_key_split_by_backslashes_hides_and_windows_paths_stay_readable(self):
        for size in (8, 4):
            text = "deploy C:\\keys\\" + "\\".join(FAKE40[i:i + size] for i in range(0, 40, size))
            out = sl.job_name(text)
            self.assertNotIn(FAKE40[8:16], out, text)
            self.assertNotIn(FAKE40[24:32], out, text)
        for name in ("deploy C:\\Users\\Karim\\source\\repos\\lumin-reader\\build.ps1",
                     "type C:\\Users\\Karim\\AppData\\Local\\B7\\job-names.key",
                     "dotnet test C:\\B7Dev\\base\\tests\\Integration.Tests\\bin\\Release\\net8.0\\"
                     "Integration.Tests.dll",
                     "python C:\\B7Dev\\studio-lock\\tests\\test_v4_integrations.py",
                     "msbuild C:\\src\\MyCompany.Product.Core\\MyCompany.Product.Core.csproj",
                     "run \\\\server\\share\\builds\\nightly\\app-release.apk",
                     "deploy C:\\Program Files\\Android\\Android Studio\\bin\\studio64.exe"):
            self.assertEqual(sl.redact(name, names=True), name)
            self.assertEqual(sl.job_name(name), name)

    def test_4_a_smbclient_password_glued_to_u_hides(self):
        for text in ("smbclient -Uuser%q1w2e3r4 //h/s", "smbclient -U user%q1w2e3r4 //h/s",
                     "smbclient //h/s --user=user%q1w2e3r4"):
            self.assertNotIn("q1w2e3r4", sl.job_name(text), text)

    def test_5_tool_and_shell_forms_hide_their_value(self):
        for text in ("$pw = ConvertTo-SecureString 'q1w2e3r4' -AsPlainText -Force",
                     "[Environment]::SetEnvironmentVariable('DB_PASSWORD','q1w2e3r4')",
                     "[Environment]::SetEnvironmentVariable('MY_TOKEN', 'q1w2e3r4', 'User')",
                     "gh secret set FOO --body q1w2e3r4", "gh secret set FOO -b q1w2e3r4",
                     "kubectl create secret generic x --from-literal=pw=q1w2e3r4",
                     "openssl enc -k q1w2e3r4", "openssl enc -pass pass:q1w2e3r4", "zip -P q1w2e3r4 x.zip f",
                     "unzip -P q1w2e3r4 x.zip", "7z a -pq1w2e3r4 x.7z", "rar a -pq1w2e3r4 x",
                     "export SESSION_ID=q1w2e3r4", "export COOKIE=q1w2e3r4", '{"key":"q1w2e3r4"}',
                     "az AccountKey=q1w2e3r4", "git clone https://q1w2e3r4@github.com/x/y",
                     "jwt eyJhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxIn0.q1w2e3r4",
                     ("-----BEGIN RSA " + "PRIVATE KEY----- q1w2e3r4")):
            j = sl.job_name(text)
            self.assertNotIn("q1w2e3r4", j, text)
            self.assertEqual(sl.job_name(j), j, text)
        self.assertTrue(sl.job_name("gh secret set FOO --body q1w2e3r4").startswith("gh secret set FOO --body ***"))
        self.assertTrue(sl.job_name("kubectl create secret generic x --from-literal=pw=q1w2e3r4").startswith(
            "kubectl create secret generic x --from-literal=pw=***"))

    def test_6_model_names_read_whole_and_codes_in_their_shape_hide(self):
        for m in ("llama-4-maverick-17b-128e-instruct-fp8", "Qwen/Qwen3-Coder-480B-A35B-Instruct",
                  "meta-llama/Llama-3.3-70B-Instruct", "claude-haiku-4-5@20251001", "gpt-4.1-nano-2025-04-14",
                  "Qwen3-235B-A22B-Thinking-2507", "sonar-reasoning-pro", "o4-mini-deep-research",
                  "gemma2:27b-instruct-q4_0", "claude-3-5-sonnet-20241022", "gpt-oss-120b"):
            self.assertEqual(sl.agent_value(m), m)
        self.assertEqual(sl.agent_value("anthropic.claude-sonnet-4-5-20250929-v1:0"),
                         "anthropic.claude-sonnet-4-5-20250929-v1:0"[:sl.AGENT_FIELD_MAX])
        for code in ("gpt-1234-5678-9012-3456", "claude-12345678-1234-1234-1234-1234",
                     "gpt-QxKzWvTrPm-NbLkJhGf-DsAq",
                     "claude-a1b-c2d-e3f-g4h-i5j-k6l", "nova-1a-2b-3c-4d-5e-6f-7a-8b-9c",
                     "phi-Abcdefgh1-Abcdefgh2-Abcdefgh3", "claude-correct-horse-battery-staple",
                     "qwen-123456789012-123456789012-12"):
            self.assertEqual(sl.agent_value(code), "***", code)


class ReportFilesSettle(InHome):
    def test_a_waiting_jobs_score_and_the_cards_use_alone_never_rewrite_them(self):
        q = {"owner": "art", "job": "render", "type": "ai", "resources": [], "cpu": 0, "mem_gb": 2, "gpu": False,
             "since": sl.iso(), "seen": sl.iso(), "expected_minutes": 20}
        self.board(holds=[self.hold(60, id="hog", owner="big", job="hog")], queue=[q])
        self.assertTrue(sl.refresh_report_files(self.cfg))
        real = sl.shared_report

        def moved(cfg, quick=False):
            s = real(cfg, quick=quick)
            for w in s["waiting"]:
                w.update(score=w.get("score", 0) + 7.5, priority="waited longer", parts=[{"why": "x", "points": 9}])
            s["graphics"] = dict(s["graphics"], cards=[{"id": "nv0", "used_gb": 9.9}])
            return s
        sl._REPORT_FILES["last"]["graphics"] = {"cards": [{"id": "nv0"}], "unified": None}
        with mock.patch.object(sl, "shared_report", moved):
            self.assertFalse(sl.refresh_report_files(self.cfg))

    def test_the_service_reads_the_cards_once_a_minute_while_a_job_has_the_card(self):
        self.board(holds=[self.hold(6, id="h1", owner="web", job="render", gpu=True)])
        card = {"cards": [{"id": "nv0", "name": "card", "total_gb": 24.0, "used_gb": 3.0}], "unified": False}

        def read_cards(fresh=False):
            sl._GPU.update(t=time.time(), v=card)
            return card
        with mock.patch.dict(sl._GPU, {"t": 0.0, "v": None}), \
                mock.patch.object(sl, "gpu_cards", side_effect=read_cards) as cards:
            sl.graphics_for_report_files()
            sl.graphics_for_report_files()
            self.assertEqual(cards.call_count, 1)
            g = sl.shared_report(self.cfg, quick=True)["graphics"]
            self.assertEqual([c["id"] for c in g["cards"]], ["nv0"])
            self.assertIs(g["unified"], False)
        self.board()
        with mock.patch.dict(sl._GPU, {"t": 0.0, "v": None}), mock.patch.object(sl, "gpu_cards") as cards:
            sl.graphics_for_report_files()
        cards.assert_not_called()                                   # no job has the card: no probe

    def test_a_stale_reading_keeps_unified(self):
        self.board(holds=[self.hold(6, id="h1", owner="web", job="render", gpu=True)])
        with mock.patch.dict(sl._GPU, {"t": time.time() - 900, "v": {"cards": [], "unified": True}}):
            g = sl.shared_report(self.cfg, quick=True)["graphics"]
        self.assertEqual((g["cards"], g["unified"], g.get("graphics_stale")), ([], True, True))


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
        flat = " ".join(guide.split())
        for words in ("readable only by the person", "Ask the person in chat before creating a scheduled task",
                      "pythonw.exe", "/api/push/"):
            self.assertIn(words, flat)
        for words in ("writable only by", "permission prompt is the person's yes"):
            self.assertNotIn(words, flat)
        cron = [x for x in guide.splitlines() if x.strip().startswith("* * * * *")]
        self.assertEqual(len(cron), 1)
        self.assertIn("report.json", cron[0])                # the cron line is whole, on one line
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
