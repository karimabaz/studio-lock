"""Three kinds of graphics, from what each kind of computer answers; and that nothing holds a job back that has room."""
import contextlib
import io
import os
import tempfile
import types
import unittest
from unittest import mock

from helpers import OwnFolder, python

from studiolock import board, cli, graphics, jobs, machine, report, store, turns

GB = 2 ** 30


@contextlib.contextmanager
def computer(system, nvidia=None, names=(), arm=False, drm="nowhere", apple=None):
    """This computer answers as another one. `nvidia`: what nvidia-smi prints, None when there is none."""
    def output(command, seconds=10):
        if "sysctl" in command[0]:
            return apple
        return nvidia if "--query-gpu" in command[1] else ""
    program = "nvidia-smi" if nvidia is not None else None
    windows = types.SimpleNamespace(find_program=lambda name: program, graphics_names=lambda: list(names), is_arm=lambda: arm)
    with mock.patch.multiple(graphics, create=True, WINDOWS=system == "windows", MAC=system == "mac", windows=windows,
                             DRM=drm), \
            mock.patch.object(machine, "output", output), mock.patch.object(graphics.shutil, "which", lambda name: program):
        yield


class Kinds(unittest.TestCase):
    def kind(self, *words, **more):
        with computer(*words, **more):
            return graphics.now()["kind"]

    def test_graphics_that_share_the_computers_memory(self):
        for name in ("AMD Radeon(TM) 8060S Graphics", "AMD Radeon(TM) 890M Graphics", "AMD Radeon(TM) Graphics",
                     "AMD Radeon(TM) RX Vega 11 Graphics", "Intel(R) UHD Graphics 770", "Intel(R) Iris(R) Xe Graphics",
                     "Intel(R) Arc(TM) Graphics", "Intel(R) Arc(TM) 140V GPU (16GB)"):
            self.assertEqual(self.kind("windows", names=[name]), "shared", name)
        self.assertEqual(self.kind("windows", names=["Qualcomm(R) Adreno(TM) X1-85 GPU"], arm=True), "shared")
        self.assertEqual(self.kind("windows", nvidia="NVIDIA N1X, 14429, 16303\n", arm=True,
                                   names=["NVIDIA N1X"]), "shared")
        self.assertEqual(self.kind("windows", nvidia="NVIDIA Graphics Device, 14900, 16384\n", arm=True), "shared")
        self.assertEqual(self.kind("linux", nvidia="NVIDIA GB10, [N/A], [N/A]\n"), "shared")
        self.assertEqual(self.kind("linux", nvidia="NVIDIA GB10, [Not Supported], [Not Supported]\n"), "shared")
        self.assertEqual(self.kind("linux", nvidia="Orin (nvgpu), [N/A], [N/A]\n"), "shared")
        self.assertEqual(self.kind("mac", apple="1\n"), "shared")

    def test_cards_that_can_be_read_and_the_freest_of_several(self):
        with computer("windows", nvidia="NVIDIA GeForce RTX 4090, 9421, 24564\n", names=["NVIDIA GeForce RTX 4090"]):
            self.assertEqual({name: round(value, 1) for name, value in graphics.now().items() if name != "kind"},
                             {"free": 9.2, "total": 24.0})
        three = "NVIDIA A100-SXM4-80GB, [Unknown Error], [Unknown Error]\nNVIDIA GB10, [N/A], [N/A]\nTesla T4, 15000, 15360\n"
        with computer("linux", nvidia=three):
            self.assertEqual(graphics.now()["total"], 15.0)
        self.assertEqual(self.kind("windows", nvidia="NVIDIA GeForce RTX 5090, 32000, 32607\n", arm=True), "card")

    def test_cards_nobody_can_read(self):
        for name in ("AMD Radeon RX 7900 XTX", "AMD Radeon (TM) R9 390 Series", "AMD Radeon PRO W7900",
                     "Intel(R) Arc(TM) A770 Graphics", "Intel(R) Arc(TM) Pro A60 Graphics", "NVIDIA GeForce GTX 970"):
            self.assertEqual(self.kind("windows", names=["Intel(R) UHD Graphics 770", name]), "unreadable", name)
        self.assertEqual(self.kind("linux", nvidia="NVIDIA GeForce RTX 3080, [GPU requires reset], [GPU requires reset]\n"),
                         "unreadable")
        for numbers in ("nan, 24564", "-5, 24564", "25000, 24564", "0, 0"):
            self.assertEqual(self.kind("linux", nvidia="Tesla T4, %s\n" % numbers), "unreadable", numbers)
        self.assertEqual(self.kind("mac", apple="0\n"), "unreadable")
        self.assertEqual(self.kind("windows"), "none")
        self.assertEqual(self.kind("linux"), "none")

    @unittest.skipIf(os.name == "nt", "Linux' names for devices are no file names there")
    def test_what_linux_says_of_each_device(self):
        amd = {"mem_info_vram_total": 16 * GB, "mem_info_vram_used": 4 * GB}
        cases = (("shared", "0000:c5:00.0", "0x1002", dict(amd, mem_info_vram_total=96 * GB), "in1_input"),     # set aside
                 ("card", "0000:03:00.0", "0x1002", amd, "freq2_input"),
                 ("unreadable", "0000:03:00.0", "0x1002", {}, "temp1_input"),       # the older driver
                 ("unreadable", "0000:03:00.0", "0x1002", dict(amd, mem_info_vram_used="busy"), "freq2_input"),
                 ("shared", "0000:00:02.0", "0x8086", {}, None), ("unreadable", "0000:03:00.0", "0x8086", {}, None),
                 ("unreadable", "0000:01:00.0", "0x10de", {}, None), ("shared", "soc-gpu", None, {}, None))
        for kind, address, vendor, files, sensor in cases:
            with self.subTest(kind=kind, vendor=vendor), tempfile.TemporaryDirectory() as folder:
                device = os.path.join(os.path.realpath(folder), "devices", address)
                os.makedirs(os.path.join(device, "hwmon", "hwmon3"))
                os.makedirs(os.path.join(folder, "drm", "card1"))
                os.symlink(device, os.path.join(folder, "drm", "card1", "device"))
                for name, text in dict(files, **{"vendor": vendor} if vendor else {}).items():
                    with open(os.path.join(device, name), "w") as file:
                        file.write("%s\n" % text)
                if sensor:
                    open(os.path.join(device, "hwmon", "hwmon3", sensor), "w").close()
                with computer("linux", drm=os.path.join(folder, "drm")):
                    found = graphics.now()
                self.assertEqual(found, {"kind": kind} if kind != "card" else
                                 {"kind": "card", "free": 12.0, "total": 16.0, "address": address})

    def test_what_each_process_uses(self):
        with mock.patch.object(graphics, "_ask_nvidia", return_value=[["41", "2048"], ["42", "[N/A]"], ["41", "1024"]]):
            self.assertEqual(graphics.memory_by_process({"kind": "card"}, [41, 42]), {41: 3.0})
        note = "pos:\t0\ndrm-driver:\tamdgpu\ndrm-client-id:\t%d\ndrm-pdev:\t%s\ndrm-memory-vram:\t%d KiB\n"
        notes = {"5": note % (7, "0000:03:00.0", 2 ** 20), "6": note % (7, "0000:03:00.0", 2 ** 20), "7": "pos:\t0\n",
                 "8": note % (8, "0000:03:00.0", 2 ** 19), "9": note % (9, "0000:c5:00.0", 2 ** 20)}
        with mock.patch.object(graphics.os, "listdir", return_value=list(notes)), \
                mock.patch.object(graphics, "_read", lambda folder, name: notes[name]):
            self.assertEqual(graphics.memory_by_process({"kind": "card", "address": "0000:03:00.0"}, [41]), {41: 1.5})


class NothingElseHolds(OwnFolder):
    """With room by the rules a job starts, whatever is on the board and whatever it was asked with."""

    def leftovers(self):
        """What the full version and dead jobs of this one may have left."""
        now, me = board.empty(), board.identity(os.getpid())
        full = dict(me, owner="full", job="render", cpu=99, mem_gb=500, gpu=True, gpu_gb=90, gpu_card="win0", source="asked",
                    resources=["gpu"], started=store.now_text(), expected_minutes=600, paused="priority", paused_for="x")
        ours = jobs.ask_for("small", "ended", [], ["ended"], graphics=True)
        ours.update(pid=2 ** 22 + 5, pid_start=1, job_pid=2 ** 22 + 6, job_pid_start=1, mem_gb=500, started=store.now_text())
        now["holds"] = [dict(full, id="f1"), dict(full, id="f2", paused=None, services=True), ours]
        now["queue"] = [dict(full, seen=store.now_text(), since=store.now_text(), priority="urgent"),
                        dict(ours, id="gone", at=0.0, room_since=1.0, seen=store.now_text())]
        board.save(now)

    def test_a_job_with_room_starts_at_once(self):
        old = "--gpu --gpu-mem 90 --mem 500 --cpu 99 --minutes 600 --estimate 9 --priority low --model x".split()
        room = {"total": 64.0, "free": 14.0, "limit": 80.0, "committed": 40.0}
        for kind in ("shared", "unreadable", "none"):
            self.leftovers()
            with mock.patch.object(machine, "memory", lambda: dict(room)), \
                    mock.patch.object(graphics, "now", lambda: {"kind": kind}), \
                    mock.patch.object(jobs, "_pass_signals_on"), contextlib.redirect_stdout(io.StringIO()) as out:
                first = turns.take(jobs.ask_for("a", "a", ["gpu"], ["a"], graphics=True))
                self.assertTrue(first, kind)            # both count at 3 GB: 8 GB stays free, more than the 7 it takes
                self.assertEqual(cli.main(["run", "gpu", *old, "--wait", "0", "--"] + python("pass")), 0, out.getvalue())
                self.assertEqual([hold["id"] for hold in board.load()["holds"]], ["f1", "f2", first["id"]])

    def test_the_status_says_which_kind(self):
        for found, words in (({"kind": "shared"}, "Graphics: shares this computer's memory"),
                             ({"kind": "unreadable"}, "Graphics card: its memory can't be read"),
                             ({"kind": "card", "free": 9.2, "total": 24.0}, "Graphics card: 9.2 of 24.0 GB free")):
            report._graphics_seen.clear()
            with mock.patch.object(graphics, "now", lambda: found):
                self.assertIn(words, report.as_text(report.document()))

    def test_two_that_ask_for_a_card_within_one_second_are_both_seen(self):
        with mock.patch.object(graphics, "now", lambda: {"kind": "card", "free": 23.0, "total": 24.0}), \
                mock.patch.object(machine, "memory", lambda: dict(machine.NOTHING, total=64.0, free=60.0)), \
                mock.patch.object(turns, "LOOK_SECONDS", 60.0):
            turns.take()                                # a reading from before anyone asked
            first, second = (jobs.ask_for("a", name, [], [name], graphics=True) for name in "ab")
            self.assertTrue(turns.take(first))
            self.assertFalse(turns.take(second))
        self.assertIn("graphics", second["why"])


if __name__ == "__main__":
    unittest.main()
