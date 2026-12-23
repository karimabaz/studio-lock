"""Studio Lock 4 on every machine people use (SUPPORT.md): NVIDIA chips that share the computer's memory (DGX Spark's
GB10, RTX Spark's N1X), Windows on Arm and x64 Python under emulation, Linux containers and slices with limits, Linux
systems without a systemd user manager, Windows Home, Apple Silicon desktops, and names and paths in any language.
Run: python -m unittest discover tests. Each test uses a throwaway folder; nvidia-smi's answers are pinned from what
NVIDIA documents for these machines and from real machines' output shape."""
import datetime
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
import xml.etree.ElementTree as ET
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, SCRIPT, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"   # the STUDIO_LOCK_FAKE_* readings count only in tests

GPU_Q = "--query-gpu=index,uuid,name,memory.total,memory.used,encoder.stats.sessionCount"
APPS_Q = "--query-compute-apps=pid,gpu_uuid,used_memory"
UTIL_Q = "--query-gpu=utilization.gpu"
GB10_UUID = "GPU-6f1a7c3e-2d94-4b8a-9e15-0c7d3a2b8f41"

# DGX Spark (GB10, DGX OS): no memory of its own, so nvidia-smi prints "[N/A]" for the size and use (the table says
# "Memory-Usage: Not Supported"), while it still lists the processes on the chip.
DGX_SPARK = {GPU_Q: "0, %s, NVIDIA GB10, [N/A], [N/A], 0\n" % GB10_UUID,
             APPS_Q: "48211, %s, [N/A]\n51007, %s, [N/A]\n" % (GB10_UUID, GB10_UUID),
             UTIL_Q: "96\n"}
# The same, where the driver says "[Not Supported]" for the fields instead.
DGX_SPARK_NOT_SUPPORTED = {GPU_Q: "0, %s, NVIDIA GB10, [Not Supported], [Not Supported], [N/A]\n" % GB10_UUID,
                           UTIL_Q: "[N/A]\n"}
# RTX Spark (N1X, Windows on Arm): NVML reports only the small dedicated carve-out of the shared memory as the size.
RTX_SPARK = {GPU_Q: "0, GPU-0b9e4d21-7c55-4f0a-a3e8-91d2c6f7b104, NVIDIA N1X, 16303, 1874, 0\n",
             UTIL_Q: "12\n"}
# An ordinary desktop card, and that card beside a chip whose memory can't be read.
CARD_UUID = "GPU-2a8c9e01-44b7-4d3e-8f60-5c1b7e9d2a36"
RTX_4090 = {GPU_Q: "0, %s, NVIDIA GeForce RTX 4090, 24564, 1532, 0\n" % CARD_UUID,
            APPS_Q: "4242, %s, 9216\n7777, %s, [N/A]\n" % (CARD_UUID, CARD_UUID),
            UTIL_Q: "[N/A]\n37\n"}


class NvidiaSharedMemory(Base):
    """DGX Spark and RTX Spark have no graphics memory of their own: unified, like Apple Silicon, not "no graphics"."""
    def setUp(self):
        super().setUp()
        self.in_home()
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("STUDIO_LOCK_FAKE_GPU", "STUDIO_LOCK_FAKE_GPU_PROCS", "STUDIO_LOCK_FAKE_ARCH"):
            os.environ.pop(k, None)

    def as_linux(self, fn, *args):
        """Read as a Linux machine would (no AMD cards from the machine running the tests). Only the readings are
        made under this pretense: on a real Windows the rest must stay Windows (os.kill(pid, 0) there is Ctrl+C)."""
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "linux"), \
                mock.patch("glob.glob", lambda pattern: []):
            return fn(*args)

    def smi(self, answers, arch=None):
        f = os.path.join(self.home, "nvidia-smi.json")
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(answers, fh)
        os.environ["STUDIO_LOCK_FAKE_NVIDIA_SMI"] = f
        os.environ.pop("STUDIO_LOCK_FAKE_ARCH", None)
        if arch:
            os.environ["STUDIO_LOCK_FAKE_ARCH"] = arch
        if arch:                                            # the caller pretends to be Windows
            return sl.gpu_cards(fresh=True)
        return self.as_linux(sl.gpu_cards, True)            # cached a few seconds: the calls after see this reading

    def test_dgx_spark_is_unified_memory_not_a_machine_without_graphics(self):
        g = self.smi(DGX_SPARK)
        self.assertEqual((g["cards"], g["unified"]), ([], True))
        self.assertEqual(g["encoders"], 1)                              # its encode engine still counts
        why, f = sl.graphics_fit({"holds": []}, {"gpu": True}, {})
        self.assertEqual((why, f), (None, {"gpu_shared": True}))        # graphics jobs share the chip

    def test_not_supported_reads_the_same(self):
        g = self.smi(DGX_SPARK_NOT_SUPPORTED)
        self.assertEqual((g["cards"], g["unified"], g["encoders"]), ([], True, 0))
        self.assertIsNone(self.as_linux(sl.gpu_percent))                # "[N/A]" is no reading, never a crash

    def test_rtx_spark_by_its_name_even_with_a_carve_out_size(self):
        g = self.smi(RTX_SPARK)
        self.assertEqual((g["cards"], g["unified"]), ([], True))        # the carve-out is no card to book

    def test_windows_on_arm_has_no_separate_cards(self):
        unknown = {GPU_Q: "0, GPU-1, NVIDIA Graphics Device, 16303, 1874, 0\n"}
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_encoders", lambda: 0), \
                mock.patch.object(sl, "_win_gpu_cards", lambda: self.fail("a carve-out read as a card")):
            g = self.smi(unknown, arch="arm64")
            self.assertEqual((g["cards"], g["unified"]), ([], True))
            g = self.smi(unknown, arch="arm64/x64")                     # x64 Python under emulation: the same
            self.assertEqual((g["cards"], g["unified"]), ([], True))

    def test_windows_on_arm_keeps_a_real_card(self):
        """Review: a real 16 GB or larger card, not named as a built-in chip, stays a card to book."""
        card = {GPU_Q: "0, GPU-7, NVIDIA GeForce RTX 5080, 16376, 410, 0\n"}
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "_win_encoders", lambda: 0), \
                mock.patch.object(sl, "_win_gpu_cards", lambda: self.fail("the registry read beside a card")):
            g = self.smi(card, arch="arm64")
            self.assertEqual(([c["id"] for c in g["cards"]], g["unified"]), (["nv0"], False))
            g = self.smi({GPU_Q: "0, GPU-8, NVIDIA N1X, 32768, 410, 0\n"}, arch="arm64")
            self.assertEqual((g["cards"], g["unified"]), ([], True))    # named as the built-in chip: shared
            for name in ("NVIDIA Graphics Device", "NVIDIA RTX Spark"):  # never a card by size alone
                g = self.smi({GPU_Q: "0, GPU-9, %s, 32768, 410, 0\n" % name}, arch="arm64")
                self.assertEqual((g["cards"], g["unified"]), ([], True), name)
            for name in ("NVIDIA RTX PRO 6000 Blackwell", "NVIDIA RTX A4000", "Quadro RTX 8000",
                         "NVIDIA RTX 2000E Ada Generation", "NVIDIA RTX 6000 Ada Generation", "NVIDIA TITAN RTX",
                         "NVIDIA GeForce GTX 1660 SUPER", "NVIDIA GeForce RTX 5090"):
                g = self.smi({GPU_Q: "0, GPU-9, %s, 16376, 410, 0\n" % name}, arch="arm64")
                self.assertEqual(len(g["cards"]), 1, name)

    def test_a_card_reporting_an_error_is_not_shared_memory(self):
        """Review: "[Unknown Error]" and the like are a card that can't be read now: the one-slot rule, never the
        shared-memory rules (which would let every graphics job start at once)."""
        for err in ("[Unknown Error]", "[GPU requires reset]", "[Insufficient Permissions]"):
            g = self.smi({GPU_Q: "0, GPU-3, NVIDIA GeForce RTX 3090, %s, %s, 0\n" % (err, err)})
            self.assertEqual((g["cards"], g["unified"]), ([], False), err)
            why, f = sl.graphics_fit({"holds": [{"owner": "b", "job": "train", "gpu": True, "gpu_shared": True,
                                                 "until": sl.iso()}]},
                                     {"gpu": True}, {})
            self.assertIn("taken by b", why)                            # one graphics job at a time
        for na in ("[N/A]", "N/A", "[Not Supported]"):
            g = self.smi({GPU_Q: "0, GPU-3, NVIDIA Graphics Device, %s, %s, 0\n" % (na, na)})
            self.assertTrue(g["unified"], na)

    def test_a_dgx_spark_job_books_graphics_shared(self):
        self.smi(DGX_SPARK)
        cfg = sl.load_config(os.path.join(self.home, "config.json"))
        c = sl.job_cost(cfg, "a", "ai", "chat", [], gpu=True)
        ok, h = sl.try_book(cfg, "a", "chat", 5, os.getpid(), "ai", [], c, "run")
        self.assertTrue(ok, h)
        self.assertTrue(h.get("gpu_shared"))
        b = sl.load_board()                                             # it has run its first minutes (job_fresh)
        for x in b["holds"]:
            x["started"] = sl.iso(sl.now() - datetime.timedelta(minutes=3))
        sl.write_json(sl.board_path(), b)
        c2 = sl.job_cost(cfg, "b", "ai", "voice", [], gpu=True)
        ok, h2 = sl.try_book(cfg, "b", "voice", 5, os.getpid(), "ai", [], c2, "run")
        self.assertTrue(ok, h2)                                         # a second graphics job shares it too

    def test_per_process_memory_never_parses_n_a(self):
        self.smi(DGX_SPARK)
        self.assertIsNone(self.as_linux(sl.gpu_procs, {48211, 51007}))  # nothing to read per card: no crash
        self.smi(RTX_4090)
        got = self.as_linux(sl.gpu_procs, {4242, 7777})
        self.assertEqual(got, {4242: {"nv0": 9.0}})                     # "[N/A]" (Windows' WDDM) is skipped
        self.assertEqual(self.as_linux(sl.gpu_percent), 37.0)           # the busiest chip that says

    def test_an_ordinary_card_and_a_mix(self):
        g = self.smi(RTX_4090)
        self.assertEqual([(c["id"], round(c["total_gb"], 1)) for c in g["cards"]], [("nv0", 24.0)])
        self.assertFalse(g["unified"])
        mix = {GPU_Q: RTX_4090[GPU_Q] + "1, GPU-9, NVIDIA GB10, [N/A], [N/A], 0\n"}
        g = self.smi(mix)
        self.assertEqual(([c["id"] for c in g["cards"]], g["unified"]), (["nv0"], False))   # the card is booked

    def test_status_on_a_dgx_spark(self):
        f = os.path.join(self.home, "nvidia-smi.json")
        with open(f, "w", encoding="utf-8") as fh:
            json.dump(DGX_SPARK, fh)
        code, out = self.cli("run", "--owner", "a", "--gpu", "--", sys.executable, "-c",
                             "import subprocess, sys; print(subprocess.run([sys.executable, %r, 'status'], "
                             "capture_output=True, text=True).stdout)" % SCRIPT,
                             env={"STUDIO_LOCK_FAKE_NVIDIA_SMI": f})
        self.assertEqual(code, 0, out)
        self.assertIn("graphics: unified memory, so graphics jobs share the chip", out)


class Arch(unittest.TestCase):
    def test_emulated_python_says_so(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_ARCH": "arm64/x64"}), \
                mock.patch.object(sl, "pinned_reading", lambda n: os.environ.get(n)):
            a = sl.native_arch()
            self.assertEqual(a, {"machine": "arm64", "python": "x64", "emulated": True})
            self.assertIn("x64 under emulation", sl.arch_text())
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_ARCH": "arm64"}), \
                mock.patch.object(sl, "pinned_reading", lambda n: os.environ.get(n)):
            self.assertEqual(sl.arch_text(), "arm64, Python runs natively")

    def test_32_bit_python_on_x64_windows_is_not_emulation(self):
        """Review: 32-bit Python on x64 Windows says "win32"; that is x86 running on x64 as Windows always has."""
        import ctypes

        class K:
            def __init__(self, *a, **k):
                def wow(h, proc, nat):
                    nat._obj.value = 0x8664
                    return True
                self.IsWow64Process2, self.GetCurrentProcess = wow, lambda: 0
        sl._ARCH.clear()
        self.addCleanup(sl._ARCH.clear)
        with mock.patch.object(sl, "IS_WIN", True), mock.patch("sysconfig.get_platform", lambda: "win32"), \
                mock.patch.object(ctypes, "WinDLL", K, create=True), \
                mock.patch.object(sl, "pinned_reading", lambda n: None):
            a = sl.native_arch()
        self.assertEqual(a, {"machine": "x64", "python": "x86", "emulated": False})

    def test_this_machine(self):
        """CI names what each runner really is (STUDIO_LOCK_EXPECT_ARCH="processor/Python"): the system is asked,
        so an x64 Python on Windows on Arm must still find the Arm processor."""
        sl._ARCH.clear()
        a = sl.native_arch()
        self.assertIn(a["machine"], ("x64", "arm64"))
        want = os.environ.get("STUDIO_LOCK_EXPECT_ARCH")
        if want:
            m, _, py = want.partition("/")
            self.assertEqual((a["machine"], a["python"], a["emulated"]), (m, py or m, bool(py) and py != m))
        if sys.platform == "darwin":
            self.assertEqual(a["machine"], "arm64")                     # Studio Lock 4 supports Apple Silicon only


def tree(root, files):
    for rel, text in files.items():
        p = os.path.join(root, rel.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)


GIB = 2 ** 30


class Cgroups(unittest.TestCase):
    """A container or slice with a limit is a smaller computer than /proc/meminfo says."""
    def setUp(self):
        self.root = tempfile.mkdtemp(prefix="studio-lock-cg-")
        self.addCleanup(shutil.rmtree, self.root, True)
        p1 = mock.patch.object(sl, "CG_ROOT", self.root)
        p2 = mock.patch.object(sl.sys, "platform", "linux")
        for p in (p1, p2):
            p.start()
            self.addCleanup(p.stop)

    def test_v2_container_with_limits(self):
        d = "/sys/fs/cgroup/system.slice/docker-1f2e.scope/"
        tree(self.root, {"/proc/self/cgroup": "0::/system.slice/docker-1f2e.scope\n",
                         d + "memory.max": str(8 * GIB), d + "memory.high": "max", d + "memory.current": str(3 * GIB),
                         d + "memory.stat": "anon %d\ninactive_file %d\n" % (2 * GIB, GIB),
                         d + "cpu.max": "200000 100000\n", "/sys/fs/cgroup/system.slice/memory.max": "max"})
        self.assertEqual(sl.cgroup_limits(), {"memory_gb": 8.0, "room_gb": 6.0, "cores": 2})
        self.assertEqual(sl.cgroup_memory(64.0, 40.0), (8.0, 6.0))
        with mock.patch.object(sl.os, "cpu_count", lambda: 16), \
                mock.patch.object(sl.os, "sched_getaffinity", lambda pid: set(range(16)), create=True):
            self.assertEqual(sl.usable_cores(), 2)
            with mock.patch.dict(os.environ):
                os.environ.pop("STUDIO_LOCK_CORES", None)
                self.assertEqual(sl.machine({"machine": {"memory_gb": 8}})["cores"], 2)

    def test_v2_namespaced_and_a_limit_above(self):
        tree(self.root, {"/proc/self/cgroup": "0::/\n", "/sys/fs/cgroup/memory.max": str(4 * GIB),
                         "/sys/fs/cgroup/cpu.max": "max 100000\n"})
        self.assertEqual(sl.cgroup_limits()["memory_gb"], 4.0)
        self.assertIsNone(sl.cgroup_limits()["cores"])
        os.remove(os.path.join(self.root, "sys", "fs", "cgroup", "memory.max"))
        d = "/sys/fs/cgroup/user.slice/user-1000.slice/"
        tree(self.root, {"/proc/self/cgroup": "0::/user.slice/user-1000.slice/session-3.scope\n",
                         d + "memory.max": str(6 * GIB), d + "session-3.scope/memory.max": "max"})
        self.assertEqual(sl.cgroup_limits()["memory_gb"], 6.0)          # the slice above limits it

    def test_a_parent_holding_the_limit_counts_everything_under_it(self):
        """Review: the room is the parent's limit less the parent's use (its siblings' too), not less this cgroup's
        own small use."""
        p = "/sys/fs/cgroup/kubepods.slice/pod7/"
        tree(self.root, {"/proc/self/cgroup": "0::/kubepods.slice/pod7/agent\n",
                         p + "memory.max": str(8 * GIB), p + "memory.current": str(7 * GIB),
                         p + "memory.stat": "inactive_file 0\n",
                         p + "agent/memory.max": "max", p + "agent/memory.current": str(GIB // 2),
                         p + "agent/memory.stat": "inactive_file 0\n"})
        self.assertEqual(sl.cgroup_limits(), {"memory_gb": 8.0, "room_gb": 1.0, "cores": None})
        self.assertEqual(sl.cgroup_memory(64.0, 40.0), (8.0, 1.0))
        tree(self.root, {p + "agent/memory.max": str(4 * GIB)})        # a tighter child limit, more room left there
        self.assertEqual(sl.cgroup_memory(64.0, 40.0), (4.0, 1.0))      # the parent still has only 1 GB left
        v1 = "/sys/fs/cgroup/memory/docker/"
        tree(self.root, {"/proc/self/cgroup": "12:memory:/docker/ab12\n0::/\n",
                         v1 + "memory.limit_in_bytes": str(10 * GIB), v1 + "memory.usage_in_bytes": str(9 * GIB),
                         v1 + "memory.stat": "total_inactive_file %d\n" % GIB,
                         v1 + "ab12/memory.limit_in_bytes": "9223372036854771712",
                         v1 + "ab12/memory.usage_in_bytes": str(GIB)})
        self.assertEqual(sl.cgroup_limits()["room_gb"], 2.0)            # v1: the parent's limit and use

    def test_v2_without_limits_changes_nothing(self):
        tree(self.root, {"/proc/self/cgroup": "0::/user.slice\n", "/sys/fs/cgroup/user.slice/memory.max": "max",
                         "/sys/fs/cgroup/user.slice/memory.current": str(GIB),
                         "/sys/fs/cgroup/user.slice/cpu.max": "max 100000"})
        self.assertEqual(sl.cgroup_limits(), {"memory_gb": None, "room_gb": None, "cores": None})
        self.assertEqual(sl.cgroup_memory(64.0, 40.0), (64.0, 40.0))
        self.assertEqual(sl.cgroup_memory(4.0, 1.0), (4.0, 1.0))

    def test_v1(self):
        tree(self.root, {"/proc/self/cgroup": "12:memory:/docker/ab12\n4:cpu,cpuacct:/docker/ab12\n0::/\n",
                         "/sys/fs/cgroup/memory/docker/ab12/memory.limit_in_bytes": str(12 * GIB),
                         "/sys/fs/cgroup/memory/docker/ab12/memory.usage_in_bytes": str(5 * GIB),
                         "/sys/fs/cgroup/memory/docker/ab12/memory.stat": "total_inactive_file %d\n" % GIB,
                         "/sys/fs/cgroup/cpu,cpuacct/docker/ab12/cpu.cfs_quota_us": "150000",
                         "/sys/fs/cgroup/cpu,cpuacct/docker/ab12/cpu.cfs_period_us": "100000"})
        self.assertEqual(sl.cgroup_limits(), {"memory_gb": 12.0, "room_gb": 8.0, "cores": 2})
        tree(self.root, {"/sys/fs/cgroup/memory/docker/ab12/memory.limit_in_bytes": "9223372036854771712",
                         "/sys/fs/cgroup/cpu,cpuacct/docker/ab12/cpu.cfs_quota_us": "-1"})
        self.assertEqual(sl.cgroup_limits(), {"memory_gb": None, "room_gb": None, "cores": None})

    def test_nothing_readable(self):
        self.assertEqual(sl.cgroup_limits(), {"memory_gb": None, "room_gb": None, "cores": None})
        tree(self.root, {"/proc/self/cgroup": "garbage\n0::/x\n", "/sys/fs/cgroup/x/memory.max": "lots"})
        self.assertEqual(sl.cgroup_limits()["memory_gb"], None)


class NoServiceManager(Base):
    """Containers (toolbox, distrobox, Docker), WSL without systemd and systems without systemd: the service is left
    out plainly, never a systemctl error."""
    def setUp(self):
        super().setUp()
        self.root = tempfile.mkdtemp(prefix="studio-lock-sys-")
        self.addCleanup(shutil.rmtree, self.root, True)
        for p in (mock.patch.object(sl, "PLATFORM_ROOT", self.root), mock.patch.object(sl, "IS_WIN", False),
                  mock.patch.object(sl.sys, "platform", "linux"), mock.patch.dict(os.environ)):
            p.start()
            self.addCleanup(p.stop)
        for k in ("container", "XDG_RUNTIME_DIR", "STUDIO_LOCK_FAKE_SERVICE_MANAGER"):
            os.environ.pop(k, None)
        os.environ["XDG_RUNTIME_DIR"] = "/run/user/4242"

    def test_why(self):
        with mock.patch.object(sl.shutil, "which", lambda n: None):
            self.assertEqual(sl.service_unavailable(), "this system doesn't run systemd")
            tree(self.root, {"/run/.containerenv": ""})
            self.assertIn("inside a container (toolbox, distrobox", sl.service_unavailable())
            os.remove(os.path.join(self.root, "run", ".containerenv"))
            tree(self.root, {"/proc/version": "Linux version 6.6.36.3-microsoft-standard-WSL2"})
            self.assertIn("WSL distribution runs without systemd", sl.service_unavailable())
        with mock.patch.object(sl.shutil, "which", lambda n: "/usr/bin/" + n):
            tree(self.root, {"/run/systemd/system/.keep": "", "/proc/version": "Linux version 6.8.0-generic"})
            self.assertIn("user manager isn't running", sl.service_unavailable())
            tree(self.root, {"/run/user/4242/systemd/private": ""})
            self.assertIsNone(sl.service_unavailable())
            tree(self.root, {"/run/.containerenv": ""})               # systemd inside the container: fine
            self.assertIsNone(sl.service_unavailable())
        for plat in ("darwin", "win32"):
            with mock.patch.object(sl.sys, "platform", plat), mock.patch.object(sl, "IS_WIN", plat == "win32"):
                self.assertIsNone(sl.service_unavailable())

    @unittest.skipUnless(sys.platform.startswith("linux"), "the systemd user service is Linux's")
    def test_install_falls_back_plainly(self):
        cfgdir = os.path.join(self.home, "xdg")
        code, out = self.cli("service", "install", env={"XDG_CONFIG_HOME": cfgdir, "container": "podman",
                                                         "STUDIO_LOCK_FAKE_SERVICE_MANAGER": "none"})
        self.assertEqual(code, sl.SERVICE_UNAVAILABLE, out)            # review: never 0, nothing was installed
        self.assertNotEqual(code, 0)
        self.assertIn("no background service was installed: this runs inside a container", out)
        self.assertIn("keep `studio_lock service run` open in a terminal on the host", out)
        self.assertNotIn("systemctl", out)
        self.assertFalse(os.path.exists(cfgdir))                       # nothing written that would never start
        code, out = self.cli("service", "install", "--dry-run", env={"XDG_CONFIG_HOME": cfgdir,
                                                                     "STUDIO_LOCK_FAKE_SERVICE_MANAGER": "none"})
        self.assertEqual(code, 0, out)
        self.assertIn("would write", out)                              # a dry run still shows the plan


class CoarseClock(Base):
    """Windows' file times tick about every 15 ms: two files written in one tick, of the same size, must still be told
    apart (a rotated history, phones.json written twice), or what was learned is lost."""
    def test_a_replaced_history_with_the_same_size_and_time_is_read_again(self):
        self.in_home()
        hp = os.path.join(self.home, "history.jsonl")

        def write(job):
            rows = [{"kind": "released", "time": "2026-12-17T01:00:00Z", "owner": "a", "type": "test", "job": job,
                     "job_key": sl.job_key(job), "held_minutes": 4, "avg_cores": 2.0, "peak_mem_gb": 3.0,
                     "outcome": "ok", "hold": "h%d" % i} for i in range(3)]
            tmp = hp + ".new"
            with open(tmp, "w", encoding="utf-8", newline="\n") as f:
                f.write("".join(json.dumps(r) + "\n" for r in rows))
            os.utime(tmp, ns=(1797470000000000000, 1797470000000000000))   # the same tick for both files
            os.replace(tmp, hp)
        write("job xx")
        sl._STATS.clear()
        self.assertIsNotNone(sl.learned_cost("a", "test", "job xx"))
        size = os.path.getsize(hp)
        write("job yy")                                                 # same length, same time, a new file
        self.assertEqual(os.path.getsize(hp), size)
        self.assertIsNotNone(sl.learned_cost("a", "test", "job yy"))
        self.assertEqual(sl.file_sig(hp)[:2], (1797470000000000000, size))


class FileTimesAhead(Base):
    """On Windows a file just written can carry a time a moment ahead of time.time(): the hourly ticket pruning still
    counts it as just done (a clock set back by more stays stale, as before)."""
    def test_pruning_stamp_a_moment_ahead(self):
        self.in_home()
        os.makedirs(os.path.join(self.home, "tickets"))
        stamp = os.path.join(self.home, "tickets.pruned")
        open(stamp, "w").close()
        p = sl.ticket_file("t000000e1")
        with open(p, "w") as f:
            json.dump({"id": "t000000e1", "state": "done"}, f)
        old = sl.time.time() - 9 * 86400
        os.utime(p, (old, old))
        ahead = sl.time.time() + 0.5
        os.utime(stamp, (ahead, ahead))
        sl.prune_tickets()
        self.assertTrue(os.path.exists(p))                              # pruned less than an hour ago
        far = sl.time.time() + 3600
        os.utime(stamp, (far, far))                                     # a clock set back an hour: prunes
        sl.prune_tickets()
        self.assertFalse(os.path.exists(p))


class RefusedBodies(Base):
    """The dashboard reads a refused request's small body before it answers: on Windows a connection closed with
    unread data is reset, and the page lost the answer ("An established connection was aborted")."""
    def test_a_refusal_waits_for_the_body_it_refuses(self):
        import socket
        import threading
        self.in_home()
        with socket.socket() as t:
            t.bind(("127.0.0.1", 0))
            port = t.getsockname()[1]
        server = sl.dashboard_server(sl.config_path(), port, "k" * 32, {"on": False})
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        c = socket.create_connection(("127.0.0.1", port), timeout=10)
        self.addCleanup(c.close)
        c.sendall(("POST /api/stop HTTP/1.1\r\nHost: 127.0.0.1:%d\r\nOrigin: http://127.0.0.1:%d\r\n"
                   "x-studio-token: %s\r\nContent-Type: application/json\r\nContent-Length: 2\r\n\r\n"
                   % (port, port, "k" * 32)).encode())
        c.settimeout(0.6)
        try:
            early = c.recv(100)
        except socket.timeout:
            early = b""
        self.assertEqual(early, b"")                                   # no answer while the body is unread
        c.settimeout(10)
        c.sendall(b"{}")
        got = b""
        while b"refused" not in got:
            chunk = c.recv(4096)
            if not chunk:
                break
            got += chunk
        self.assertIn(b" 403 ", got.split(b"\r\n")[0])
        self.assertIn(b"refused", got)


GIB_B = 2 ** 30


class FakeWinreg:
    """Windows' registry as _win_gpu_cards reads it: the display adapters' class key and each adapter's values."""
    HKEY_LOCAL_MACHINE = "HKLM"

    def __init__(self, adapters):
        self.adapters = adapters                       # [{"DriverDesc": ..., "HardwareInformation.qwMemorySize": n}]

    class Key:
        def __init__(self, v):
            self.v = v

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

    def OpenKey(self, k, sub):
        return self.Key(self.adapters if k == "HKLM" else self.adapters[int(sub)])

    def EnumKey(self, k, i):
        if i >= len(k.v):
            raise OSError("no more")
        return "%04d" % i

    def QueryValueEx(self, k, name):
        if name not in k.v:
            raise OSError(name)
        return k.v[name], 4


STRIX = "AMD Radeon(TM) 8060S Graphics"
LUID = "luid_0x00000000_0x0000D1F2_phys_0"


class StrixHalo(Base):
    """AMD's built-in graphics with a large carve-out (Strix Halo, Radeon 8060S, 96 GB of 128 set aside): the carve-
    out is booked like a card; what spills past it into the computer's memory counts as the job's memory."""
    def setUp(self):
        super().setUp()
        self.in_home()
        p = mock.patch.dict(os.environ)
        p.start()
        self.addCleanup(p.stop)
        for k in ("STUDIO_LOCK_FAKE_GPU", "STUDIO_LOCK_FAKE_GPU_PROCS", "STUDIO_LOCK_FAKE_GPU_SPILL"):
            os.environ.pop(k, None)

    def win_cards(self, adapters, dedicated):
        reg = FakeWinreg(adapters)
        counters = {r"\GPU Adapter Memory(*)\Dedicated Usage": dedicated}
        with mock.patch.dict(sys.modules, {"winreg": reg}), \
                mock.patch.object(sl, "pdh_values", lambda paths, gap=0.0: {p: counters.get(p) for p in paths}), \
                mock.patch.object(sl, "_win_encoders", lambda: 1):
            return sl._win_gpu_cards()

    def test_a_96_gb_carve_out_is_a_card_marked_built_in(self):
        os.environ["STUDIO_LOCK_FAKE_GPU_SPILL"] = "adapter:1.5"
        cards, small, enc = self.win_cards([{"DriverDesc": STRIX, "HardwareInformation.qwMemorySize": 96 * GIB_B}],
                                           {LUID: 3 * GIB_B})
        self.assertFalse(small)
        self.assertEqual(len(cards), 1)
        c = cards[0]
        self.assertEqual((c["name"], c["total_gb"], c["used_gb"]), (STRIX, 96.0, 3.0))
        self.assertEqual((c.get("apu"), c.get("carveout"), c.get("spill_gb")), (True, True, 1.5))
        cards, small, enc = self.win_cards([{"DriverDesc": "AMD Radeon RX 7900 XTX",
                                             "HardwareInformation.qwMemorySize": 24 * GIB_B}], {LUID: GIB_B})
        self.assertFalse(cards[0].get("apu"))                           # a card of its own: no carve-out
        cards, small, enc = self.win_cards([{"DriverDesc": STRIX, "HardwareInformation.qwMemorySize": GIB_B // 2}],
                                           {LUID: GIB_B})
        self.assertEqual((cards, small), ([], True))                    # Auto (512 MB): shared memory
        for name, own in (("Intel(R) UHD Graphics 770", False), ("Intel(R) Iris(R) Xe Graphics", False),
                          ("Intel(R) Arc(TM) 140V GPU (16GB)", False), ("Intel(R) Arc(TM) Graphics", False),
                          ("Intel(R) Arc(TM) A770 Graphics", True), ("Intel(R) Arc(TM) B580 Graphics", True),
                          ("Intel(R) Arc(TM) Pro A40 Graphics", True)):
            cards, small, enc = self.win_cards([{"DriverDesc": name, "HardwareInformation.qwMemorySize": 16 * GIB_B}],
                                               {LUID: GIB_B})
            self.assertEqual((len(cards), small), (1, False) if own else (0, True), name)

    def test_built_in_names(self):
        for name in (STRIX, "AMD Radeon(TM) 8050S Graphics", "AMD Radeon 890M Graphics", "AMD Radeon(TM) 880M",
                     "AMD Radeon 780M Graphics", "AMD Radeon(TM) 760M Graphics", "AMD Radeon(TM) Graphics",
                     "AMD Radeon(TM) Vega 8 Graphics", "AMD Radeon 610M Graphics", "AMD Radeon 610M",
                     "AMD Radeon(TM) 8040S Graphics", "AMD Radeon(TM) RX Vega 11 Graphics", "AMD Radeon 660M"):
            self.assertTrue(sl.AMD_APU_RX.search(name), name)
        for name in ("AMD Radeon RX 7900 XTX", "AMD Radeon PRO W7900", "AMD Radeon RX 9070 XT", "NVIDIA RTX 4090",
                     "AMD Radeon RX 6500M", "AMD Radeon RX Vega 56", "Radeon RX 7600M XT Graphics",
                     "AMD Radeon RX 7900M"):
            self.assertFalse(sl.AMD_APU_RX.search(name), name)

    def test_spill_is_never_added_to_the_jobs_memory(self):
        """Review: on Windows the job's peak is its commit, which WDDM's graphics allocations already raise: adding the
        shared counters again would count them twice. The spill is kept for status and the history only."""
        for i in range(3):
            sl.log_event("released", owner="a", type="ai", job="chat", job_key="chat", held_minutes=2,
                         peak_mem_gb=22.0, avg_cores=1, gpu_mem_gb=60.0, gpu_spill_gb=20.0, outcome="ok",
                         hold="h%d" % i)
        got = sl.learned_v4("a", "ai", "chat", None)
        self.assertEqual(got["mem_gb"], math.ceil((22.0 * 1.15 + 0.25) * 2) / 2)     # the measured peak alone

    def test_windows_graphics_jobs_record_their_peaks_side_by_side(self):
        """The job object's own peak commit (daemon growth apart) and the booked card's own dedicated peak."""
        smp = sl.Sampler()
        smp.gpu_read, smp.gpu_peak, smp.spill_read, smp.spill_peak, smp.ws_peak = True, 72.0, True, 1.5, 3.456
        smp.gpu_card_peak = {"win:a": 60.123, "win:b": 11.9}
        with mock.patch.object(sl, "IS_WIN", True):
            d = sl.graphics_diag(smp, 70.0, {"gpu": True, "gpu_card": "win:a"}, 2.25)
            self.assertEqual(d, {"diag_commit_gb": 70.0, "diag_daemon_growth_gb": 2.25, "diag_working_set_gb": 3.46,
                                 "diag_gpu_dedicated_gb": 60.12, "diag_gpu_shared_gb": 1.5})
            smp.gpu_card_peak = {"win:b": 11.9}
            d = sl.graphics_diag(smp, 70.0, {"gpu": True})                # booked none: the one card it used
            self.assertEqual((d["diag_gpu_dedicated_gb"], "diag_daemon_growth_gb" in d), (11.9, False))
            smp.gpu_peak, smp.spill_peak = 0.0, 0.0
            self.assertEqual(sl.graphics_diag(smp, 4.0, {"gpu": False}), {})   # not a graphics job
        smp.gpu_peak = 60.0
        with mock.patch.object(sl, "IS_WIN", False):
            self.assertEqual(sl.graphics_diag(smp, 70.0, {"gpu": True}), {})      # Windows only

    def test_no_setting_takes_graphics_memory_out_of_what_a_job_learns(self):
        """Coordinator: any adjustment waits for real data from the studio PC; a history row can't ask for one."""
        for i in range(3):
            sl.log_event("released", owner="a", type="ai", job="img", job_key="img", held_minutes=2, outcome="ok",
                         peak_mem_gb=64.0, avg_cores=1, gpu_mem_gb=60.0, gpu_in_commit_gb=60.0, hold="h%d" % i)
        self.assertEqual(sl.learned_v4("a", "ai", "img", None)["mem_gb"], math.ceil((64.0 * 1.15 + 0.25) * 2) / 2)
        self.assertFalse(hasattr(sl, "apu_commit_fields"))

    def test_a_learned_cache_from_before_is_folded_again(self):
        """STATS_VERSION 5: a cache from version 4 (whose learned memory may hold spill) is never reused."""
        os.makedirs(self.home, exist_ok=True)
        sl.log_event("released", owner="a", type="ai", job="chat", job_key="chat", held_minutes=2, outcome="ok",
                     peak_mem_gb=2.0, avg_cores=1, hold="h0")
        hp = os.path.join(self.home, "history.jsonl")
        st = os.stat(hp)
        old = sl._stats_fresh()
        old["learn"] = {k: [[99.0, 1, 2, None, 0, None, None, None, False]] * 3
                        for k in sl.learn_keys("a", "ai", "chat", None)}
        with open(os.path.join(self.home, "history.stats.json"), "w", encoding="utf-8") as f:
            json.dump({"v": 4, "size": st.st_size, "mtime": st.st_mtime, "ino": st.st_ino, "head_len": 0, "head": "",
                       "stats": old}, f)
        sl._STATS.clear()
        self.assertIsNone(sl.learned_v4("a", "ai", "chat", None))      # one real run: nothing learned yet

    def test_one_counter_query_per_sample(self):
        """Review: dedicated and shared graphics memory come from one counter query per sample."""
        calls = []

        def pdh(paths, gap=0.0):
            calls.append(tuple(paths))
            return {sl.GPU_DEDICATED_PROC: {"pid_4242_luid_0x0_0x1_phys_0": 2 * GIB_B},
                    sl.GPU_SPILL_PROC: {"pid_4242_luid_0x0_0x1_phys_0": GIB_B, "pid_9_luid_0x0_0x1_phys_0": GIB_B}}
        os.environ["STUDIO_LOCK_FAKE_GPU"] = "unified"
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl, "pdh_values", pdh), \
                mock.patch.object(sl, "_win_rss", lambda pid: 0.5):
            smp = sl.Sampler()
            smp.n, smp.win_pids = 1, lambda: [4242]
            smp.gpu_sample(None)
        self.assertEqual(calls, [(sl.GPU_DEDICATED_PROC, sl.GPU_SPILL_PROC)])
        self.assertEqual((smp.gpu_peak, smp.spill_peak, smp.ws_peak), (2.0, 1.0, 0.5))

    def test_the_sampler_reads_the_spill_even_with_a_small_carve_out(self):
        """S4: with Auto (everything shared, no card), the spill still counts: gpu_procs reads nothing there."""
        os.environ["STUDIO_LOCK_FAKE_GPU"] = "unified"
        os.environ["STUDIO_LOCK_FAKE_GPU_SPILL"] = "4242:30.5;4243:1.5;999:8;adapter:40"
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "linux"):
            smp = sl.Sampler()
            smp.n = 1
            smp.gpu_sample({4242, 4243})
        self.assertEqual((smp.spill_read, smp.spill_peak), (True, 32.0))

    def test_a_run_records_its_spill(self):
        code, out = self.cli("run", "--owner", "a", "--job", "chat", "--gpu", "--", sys.executable, "-c",
                             "import time; time.sleep(8)", env={"STUDIO_LOCK_FAKE_GPU": "unified",
                                                                "STUDIO_LOCK_FAKE_GPU_SPILL": "*:3.25"})
        self.assertEqual(code, 0, out)
        with open(os.path.join(self.home, "history.jsonl"), encoding="utf-8") as f:
            rel = [json.loads(x) for x in f if '"released"' in x]
        self.assertEqual(rel[-1].get("gpu_spill_gb"), 3.25, rel[-1])

    def test_status_and_selftest_say_it_plainly(self):
        card = {"id": "win:luid_0x00000000_0x0000D1F2", "name": STRIX, "total_gb": 96.0, "used_gb": 3.0,
                "src": "windows", "apu": True, "carveout": True, "spill_gb": 1.5}
        info = {"cards": [card], "unified": False, "encoders": 1}
        self.board(holds=[self.hold(4, gpu=True, gpu_card=card["id"], gpu_gb=40.0)])
        with mock.patch.object(sl, "gpu_cards", lambda fresh=False: info):
            text = sl.status_text(sl.load_config(sl.config_path()))[0]
        self.assertIn("(AMD Radeon(TM) 8060S Graphics, shares the computer's memory): 40.0 GB booked, 3.0 GB in use", text)
        self.assertIn("graphics: a built-in chip; its jobs use the 96 GB set aside for it first, then the computer's own "
                      "memory, so that is no limit: the memory rules decide (1.5 GB of it in use for graphics now)", text)
        os.environ["STUDIO_LOCK_FAKE_GPU_SPILL"] = "adapter:1.5"
        t = sl.graphics_memory_text(info, 31.6)                         # Windows reports what the carve-out leaves
        self.assertIn("96 GB set aside for graphics and 32 GB left for Windows and programs", t)
        self.assertIn("1.5 GB of graphics memory is in the computer's memory now", t)
        with mock.patch.object(sl, "IS_WIN", True):
            t = sl.graphics_memory_text({"cards": [], "unified": True, "encoders": 1}, 127.5)
        self.assertIn("a small carve-out, such as the firmware's Auto setting, sends it all there", t)


class ForwardedFromWsl(unittest.TestCase):
    """What a WSL `run` sends with its release: known measurements only, never a crash."""
    def send(self, measured, code=0):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_MEASURED": json.dumps({"exit_code": code,
                                                                              "measured": measured})}):
            return sl.forwarded_measurements()

    def test_a_huge_number_is_dropped_not_a_crash(self):
        huge = 10 ** 400                                                # json carries it; math.isfinite can't
        self.assertEqual(self.send({"peak_mem_gb": huge, "cpu_seconds": 4.5}), (0, {"cpu_seconds": 4.5}))
        self.assertEqual(self.send({"peak_mem_gb": 2 * 10 ** 15, "avg_cores": 1e300}), (0, None))
        self.assertEqual(self.send({"peak_mem_gb": 2.0}, code=huge), (None, {"peak_mem_gb": 2.0}))
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_MEASURED": '{"exit_code": 0, "measured": 7}'}):
            self.assertEqual(sl.forwarded_measurements(), (None, None))

    def test_shared_flags_pass_only_as_true(self):
        """A WSL job beside another on the same disk must not learn the shared growth as its own."""
        got = self.send({"disk_gb": 3.0, "disk_shared": True, "gpu_multi": True, "peak_mem_gb": 1.0})
        self.assertEqual(got, (0, {"disk_gb": 3.0, "disk_shared": True, "gpu_multi": True, "peak_mem_gb": 1.0}))
        got = self.send({"disk_shared": 1, "gpu_multi": "yes", "learn": True, "peak_mem_gb": 1.0})
        self.assertEqual(got, (0, {"peak_mem_gb": 1.0}))


class TicketsSayTheBookedCard(unittest.TestCase):
    def test_run_and_tickets_tell_the_sampler_the_same(self):
        import argparse
        import inspect
        a = argparse.Namespace(owner="a", job="j", task_type="ai")
        with mock.patch.object(sl, "gpu_worth_sampling", lambda *x: True):
            info = sl.run_info(a, {"id": "h1", "gpu": True, "gpu_card": "win:luid_x"}, None)
        self.assertEqual(info["gpu_card"], "win:luid_x")              # diag_gpu_dedicated_gb: the booked card's
        for fn in (sl.run_command, sl.run_ticket):
            self.assertIn("run_info(a, h,", inspect.getsource(fn), fn.__name__)


SOURCE = open(SCRIPT, encoding="utf-8").read()


class WindowsEditions(unittest.TestCase):
    """Windows 10 and 11, Home and Pro: nothing Studio Lock uses needs Pro, Group Policy or an administrator."""
    def test_nothing_needs_pro_or_an_administrator(self):
        for rx in (r"gpedit|secpol|gpupdate|Get-GPO", r"Hyper-?V|New-VM|WindowsSandbox|Containers-DisposableClient",
                   r"Enable-WindowsOptionalFeature|DISM|bcdedit|\bsc(\.exe)?\"?, *\"create",
                   r"HighestAvailable|/RU\b|\"runas\"|-Verb +RunAs", r"\bwmic\b"):
            self.assertIsNone(re.search(rx, SOURCE, re.I), rx)
        for fn in ("SetValueEx", "CreateKey", "DeleteKey", "DeleteValue"):
            self.assertNotIn("winreg." + fn, SOURCE)                    # the registry is only ever read

    def test_the_service_is_a_plain_users_task(self):
        with mock.patch.object(sl, "IS_WIN", True):
            p = sl.service_plan("C:\\h\\e.json")
        self.assertIn("<RunLevel>LeastPrivilege</RunLevel>", p["text"])
        self.assertNotIn("<Password>", p["text"])
        self.assertEqual(p["install"][0][:3], ["schtasks", "/Create", "/TN"])
        self.assertFalse([a for c in p["install"] for a in c if a.upper() in ("/RU", "/RP", "/RL")])

    def test_names_and_paths_in_any_language(self):
        """A Windows user named in another script, with spaces in every path (OneDrive and corporate homes)."""
        env = {"USERDOMAIN": "AzureAD", "USERNAME": "Zoë Ångström 李"}
        py = "C:\\Users\\Zoë Ångström 李\\AppData\\Local\\Programs\\Python\\Python313-arm64\\python.exe"
        with mock.patch.object(sl, "IS_WIN", True), mock.patch.dict(os.environ, env), \
                mock.patch.object(sl.sys, "executable", py), \
                mock.patch.object(sl, "SCRIPT_FILE", "C:\\Users\\Zoë Ångström 李\\OneDrive - Contoso\\Studio Lock\\"
                                                     "studio_lock.py"), \
                mock.patch.object(sl, "_real_exe", lambda: py), \
                mock.patch.object(sl, "_real_script", lambda: sl.SCRIPT_FILE):   # setup's real paths: POSIX here
            p = sl.service_plan("C:\\Users\\Zoë Ångström 李\\.studio-lock\\service-env.json")
        root = ET.fromstring(p["text"].encode("utf-16"))
        ns = "{http://schemas.microsoft.com/windows/2004/02/mit/task}"
        self.assertEqual(root.findtext(".//%sUserId" % ns), "AzureAD\\Zoë Ångström 李")
        self.assertEqual(root.findtext(".//%sCommand" % ns), py)
        args = root.findtext(".//%sArguments" % ns)
        self.assertIn('"C:\\Users\\Zoë Ångström 李\\OneDrive - Contoso\\Studio Lock\\studio_lock.py"', args)
        self.assertEqual(p["encoding"], "utf-16")                       # schtasks reads the file as UTF-16


class AppleSiliconDesktops(unittest.TestCase):
    """A Mac mini or Mac Studio has no battery and no lid: keep-awake and presence work as on a laptop."""
    def test_keep_awake_works_on_mains_power_only_machines(self):
        got = []

        class P:
            pid = 1

        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "darwin"), \
                mock.patch.object(sl.shutil, "which", lambda n: "/usr/bin/" + n), \
                mock.patch.object(sl.os.path, "exists", lambda p: True), \
                mock.patch.object(sl.subprocess, "Popen", lambda args, **k: got.append(args) or P()):
            sl.keep_awake(4321)
        self.assertEqual(got, [["/usr/bin/caffeinate", "-i", "-w", "4321"]])   # idle sleep: any Mac, any power
        self.assertIsNone(re.search(r"pmset|AppleSmartBattery|ExternalConnected|\bbattery\b", SOURCE, re.I))

    def test_idle_time_on_a_desktop(self):
        out = '    |   "HIDIdleTime" = 42000000000\n'
        with mock.patch.object(sl, "IS_WIN", False), mock.patch.object(sl.sys, "platform", "darwin"), \
                mock.patch.object(sl, "_fake_presence", lambda: (False, None)), \
                mock.patch.object(sl.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 0, out, "")):
            self.assertEqual(sl._idle_seconds(), 42.0)


if __name__ == "__main__":
    unittest.main()
