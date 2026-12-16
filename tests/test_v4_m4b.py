"""Studio Lock 4, milestone 4b (observe until, the open tool catalog, leak report and clean timing, disk, graphics
memory). Run: python -m unittest discover tests. Each test uses a throwaway folder and pins the machine's size and
load. No test installs a service or runs a real unload command."""
import datetime
import json
import os
import socket
import subprocess
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402,F401


def audit_rows(home):
    try:
        with open(os.path.join(home, "audit.jsonl"), encoding="utf-8") as f:
            return [json.loads(x) for x in f]
    except OSError:
        return []


class ObserveUntil(Base):
    def setUp(self):
        super().setUp()
        self.in_home()

    def settings(self, **s):
        with mock.patch.object(sl, "parent_agent", lambda: None):
            sl.save_priorities({"settings": s})

    def test_until_parses_hours_days_and_dates(self):
        t = sl.parse_time(sl.parse_until("72h"))
        self.assertAlmostEqual((t - sl.now()).total_seconds() / 3600, 72, delta=0.1)
        t = sl.parse_time(sl.parse_until("3d"))
        self.assertAlmostEqual((t - sl.now()).total_seconds() / 3600, 72, delta=0.1)
        ahead = (sl.now() + datetime.timedelta(days=2)).strftime("%Y-%m-%dT09:00")
        self.assertTrue(sl.parse_until(ahead).startswith(ahead))
        for bad in ("yesterday", "2001-01-01", "0", "1000d"):
            with self.assertRaises(ValueError):
                sl.parse_until(bad)

    def test_observes_until_then_goes_live_by_itself_and_writes_the_switch_down_once(self):
        self.settings(observe="until", observe_until=sl.iso(sl.now() + datetime.timedelta(hours=1)))
        self.assertTrue(sl.observing({}))
        code, out = self.cli("status")
        self.assertIn("It acts by itself from", out)
        self.settings(observe="until", observe_until=sl.iso(sl.now() - datetime.timedelta(minutes=1)))
        self.assertFalse(sl.observing({}))
        self.assertFalse(sl.observing({}))
        rows = [r for r in audit_rows(self.home) if r["action"] == "observe"]
        self.assertEqual(len(rows), 1, rows)                          # written down once, by whoever saw it first
        self.assertIn("ended as planned", rows[0]["what"])

    def test_the_config_can_set_it_too_but_the_persons_off_wins(self):
        later = sl.iso(sl.now() + datetime.timedelta(hours=5))
        self.assertTrue(sl.observing({"observe_until": later}))
        self.settings(observe="off")
        self.assertFalse(sl.observing({"observe_until": later}))
        self.settings(observe="on")
        self.assertTrue(sl.observing({"observe_until": sl.iso(sl.now() - datetime.timedelta(hours=1))}))

    def test_the_command_is_the_persons(self):
        with mock.patch.object(sl, "person_confirms", lambda what: (True, None)):
            self.assertEqual(sl.setting_command("observe", "until", sl.parse_until("2h")), 0)
        self.assertTrue(sl.observing({}))
        self.assertIn("observe becomes until", json.dumps(audit_rows(self.home)))
        code, out = self.cli("observe", "until")
        self.assertEqual(code, 2, out)                                # until needs a time
        code, out = self.cli("observe", "until", "3d")
        self.assertEqual(code, 1, out)                                # not at the person's own terminal: refused


class Catalog(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        sl._TOOLS.clear()
        self.addCleanup(sl._TOOLS.clear)

    def test_the_built_in_catalog_names_tools_and_their_kind(self):
        names = {t["name"] for t in sl.tools()}
        for n in ("ollama", "lm-studio", "llama-cpp", "vllm", "mlx", "koboldcpp", "text-generation-webui", "jan",
                  "gpt4all", "localai", "comfyui", "sd-webui", "invokeai", "fooocus", "sdnext", "whisper-cpp",
                  "faster-whisper", "kokoro", "chatterbox", "xtts", "piper", "rvc", "audiocraft", "blender", "trellis",
                  "hunyuan3d", "triposr", "ffmpeg", "handbrake", "resolve", "obs", "godot", "unity", "unreal", "gradle",
                  "xcode", "docker", "wsl"):
            self.assertIn(n, names)
        for t in sl.tools():
            self.assertIn(t["category"], sl.TOOL_CATEGORIES)
            for k in t["knobs"]:
                self.assertRegex(k, sl.KNOB_OK)
        self.assertEqual(sl.tool_of("/usr/local/bin/ollama serve")["friendly"], "Ollama")
        self.assertEqual(sl.tool_of("C:\\Apps\\Godot_v4.3-stable_win64.exe")["name"], "godot")
        self.assertEqual(sl.tool_of("python main.py --listen", ports=[8188])["name"], "comfyui")   # by its port
        self.assertIsNone(sl.tool_of("python main.py"))                # unknown programs are just measured
        self.assertEqual(sl.infer_type(["koboldcpp", "--model", "x.gguf"]), "ai")
        self.assertEqual(sl.infer_type(["HandBrakeCLI", "-i", "a.mkv"]), "render")
        self.assertIn("OMP_NUM_THREADS", sl.width_vars())              # the M4a width table lives here now
        self.assertEqual("VECLIB_MAXIMUM_THREADS" in sl.width_vars(), sys.platform == "darwin")

    def test_a_catalog_file_beside_the_config_extends_it_safely(self):
        sl.write_json(os.path.join(self.home, "catalog.json"), {"tools": [
            {"name": "mytool", "friendly": "My Tool", "category": "llm", "programs": ["mytool"], "ports": [7001],
             "knobs": ["MYTOOL_THREADS", "PATH", "LD_PRELOAD"], "list": ["mytool", "ps"],
             "unload": ["rm", "-rf", "x"]},
            {"name": "ollama", "friendly": "Ollama (ours)"},
            {"programs": "no name: skipped"}]})
        t = {x["name"]: x for x in sl.tools()}
        self.assertEqual(t["mytool"]["knobs"], ["MYTOOL_THREADS"])     # only worker counts
        self.assertIsNone(t["mytool"]["unload"])                       # only through its own program
        self.assertEqual(t["mytool"]["list"], ["mytool", "ps"])
        self.assertEqual(t["ollama"]["friendly"], "Ollama (ours)")
        self.assertEqual(t["ollama"]["unload"], ["ollama", "stop", "{model}"])   # the rest kept
        self.assertEqual(sl.tool_of("mytool serve")["name"], "mytool")
        code, out = self.cli("run", "--owner", "a", "--", *self.py(
            "import os; print('SEEN', os.environ.get('MYTOOL_THREADS'))"))
        self.assertIn("SEEN 12", out)                                  # its knob gets the job's width

    def relief(self, inflight=False, obs=False, cmd="ollama serve"):
        t = {4242: [1, 4242, 3.0, cmd, 5.0]}
        st = {"relief_cpu": {"ollama": [5.0, time.time() - 30], "lm-studio": [5.0, time.time() - 30]}}
        calls = []

        def run(c, **k):
            calls.append(list(c))
            return subprocess.CompletedProcess(c, 0, "NAME ID SIZE\nllama3:8b abc 5 GB\n", "")
        with mock.patch.object(sl, "tcp_info", lambda pids: {4242: {"listen": [11434], "conn": 0}}), \
                mock.patch.object(sl, "conn_on_ports", lambda ports: inflight), \
                mock.patch.object(sl.shutil, "which", lambda x: "/bin/" + x), \
                mock.patch.object(sl.subprocess, "run", run):
            sl._relief(t, {"holds": [], "queue": []}, st, obs, time.time())
        return calls

    def test_relief_unloads_only_an_idle_server_through_its_own_command(self):
        self.assertEqual(self.relief(), [["ollama", "ps"], ["ollama", "stop", "llama3:8b"]])
        self.assertEqual(self.relief(inflight=True), [])               # a request in flight: left alone
        self.assertEqual(self.relief(inflight=None), [])               # can't tell: left alone
        self.assertEqual(self.relief(obs=True), [["ollama", "ps"]])    # observe-only: written down, not done
        rows = audit_rows(self.home)
        self.assertEqual([(r["action"], r["done"]) for r in rows], [("relief", True), ("relief", False)])
        self.assertEqual(self.relief(cmd="LM Studio"), [["lms", "unload", "--all"]])


if __name__ == "__main__":
    unittest.main()
