"""Studio Lock 4: phone emulators and the iOS Simulator are heavy shared things. Their memory is counted, they are
never paused or stopped, a booted one is a device one job uses at a time, and the leftovers report shows them with
their memory. Run: python -m unittest discover tests. Each test uses a throwaway folder and fake process lists."""
import os
import sys
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402
os.environ["STUDIO_LOCK_TESTING"] = "1"

SIM_ROOT = ("/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Resources/bin/launchd_sim "
            "/Users/k/Library/Developer/CoreSimulator/Devices/1a2b3c4d-1111-2222-3333-444455556666/data/var/run/x.plist")
SIM_APP = ("/Library/Developer/CoreSimulator/Volumes/iOS_22A/Library/Developer/CoreSimulator/Profiles/Runtimes/"
           "iOS 18.0.simruntime/Contents/Resources/RuntimeRoot/System/Library/CoreServices/SpringBoard.app/SpringBoard")
SERVICE = ("/Library/Developer/PrivateFrameworks/CoreSimulator.framework/Versions/A/XPCServices/"
           "com.apple.CoreSimulator.CoreSimulatorService.xpc/Contents/MacOS/com.apple.CoreSimulator.CoreSimulatorService")
EMU = "/opt/android/emulator/qemu/linux-x86_64/qemu-system-x86_64 -netdelay none -avd Pixel_7_API_35"


class Recognized(unittest.TestCase):
    def test_every_simulator_process_and_the_emulator(self):
        self.assertEqual(sl.daemon_name(SIM_ROOT), "simulator")
        self.assertEqual(sl.daemon_name(SIM_APP), "simulator")
        self.assertEqual(sl.daemon_name(EMU), "emulator")
        self.assertEqual(sl.daemon_name("qemu-system-x86_64.exe"), "emulator")
        self.assertIsNone(sl.daemon_name("python3 test_simulator_math.py"))
        self.assertIsNone(sl.daemon_name("/Applications/PowerWash Simulator.app/Contents/MacOS/PowerWash"))

    def test_the_tools_that_drive_them(self):
        with mock.patch.object(sl, "proc_table", return_value={}), mock.patch.object(sl, "disk_state", return_value=None):
            for cmd, want in ((["npx", "cap", "run", "android"], {"emulator", "simulator"}),
                              (["flutter", "test", "integration_test"], {"emulator", "simulator"}),
                              (["xcrun", "simctl", "boot", "iPhone 16"], {"simulator"}),
                              (["xcodebuild", "test", "-scheme", "App"], {"simulator"}),
                              (["adb", "install", "-r", "app.apk"], {"adb", "emulator"})):
                self.assertTrue(want <= sl.Sampler(cmd).uses, cmd)

    def test_booted_simulators_from_simctl(self):
        out = ('{"devices": {"com.apple.CoreSimulator.SimRuntime.iOS-18-0": [{"udid": "AB-1", "name": "iPhone 16", '
               '"state": "Booted"}, {"udid": "CD-2", "name": "iPad", "state": "Shutdown"}]}}')
        self.assertEqual(sl.parse_simctl(out), [("AB-1", "iPhone 16")])
        self.assertEqual(sl.parse_simctl("not json"), [])


class Devices(Base):
    def test_a_running_emulator_is_its_own_device(self):
        self.in_home()
        with mock.patch.object(sl, "adb_devices", return_value=[("emulator-5554", "sdk_gphone64_x86_64"),
                                                                 ("emulator-5556", "sdk_gphone64_x86_64"),
                                                                 ("R58M123", "SM_S911B")]), \
                mock.patch.object(sl, "emulator_avd", side_effect=lambda s: {"emulator-5554": "Pixel_7_API_35",
                                                                             "emulator-5556": "Tablet_API_35"}[s]), \
                mock.patch.object(sl, "simulators", return_value=[("AB12CD34-1", "iPhone 16"),
                                                                  ("EF56AB78-2", "iPhone 16")]), \
                mock.patch.object(sl, "ios_devices", return_value=[]), \
                mock.patch.object(sl, "list_processes", return_value=[]):
            found = sl.detect()
        self.assertEqual(found["emulator-pixel-7-api-35"]["adb_serial"], "emulator-5554")   # two emulators of one
        self.assertEqual(found["emulator-tablet-api-35"]["adb_serial"], "emulator-5556")    # model stay two
        self.assertEqual(found["phone-sm-s911b"]["adb_serial"], "R58M123")
        self.assertEqual(found["simulator-iphone-16-ab12cd34"]["sim_udid"], "AB12CD34-1")   # two of one model too
        self.assertEqual(found["simulator-iphone-16-ef56ab78"]["sim_udid"], "EF56AB78-2")

    def test_an_emulator_on_a_new_port_keeps_its_device(self):
        self.in_home()
        cp = os.path.join(self.home, "config.json")
        for serial in ("emulator-5554", "emulator-5560"):
            with mock.patch.object(sl, "detect", return_value={"emulator-pixel-7": {
                    "note": "Android emulator (Pixel_7).", "adb_serial": serial, "auto": True}}):
                sl.merge_detected(cp, quiet=True)
        self.assertEqual(sl.load_config(cp)["resources"]["emulator-pixel-7"]["adb_serial"], "emulator-5560")


class NeverPaused(Base):
    """The guard and Break the glass act only on a job's own proven processes, never an emulator or Simulator it
    booted (or anything under one)."""
    def test_emulator_and_simulator_are_left_out(self):
        token = sl.job_token()
        t = {500: [1, 500, 0.5, "flutter test integration_test", 1.0],
             501: [500, 500, 2.5, EMU, 5.0], 502: [501, 500, 0.1, "crashpad_handler", 0.1],
             503: [500, 500, 0.3, SIM_ROOT, 1.0], 504: [503, 500, 0.4, SIM_APP, 1.0],
             505: [500, 500, 0.2, "dart test_runner", 1.0]}
        h = {"job_pid": 500, "job_token": token}
        with mock.patch.object(sl, "marked", side_effect=lambda pids, tok, unread=None: set(pids)), \
                mock.patch.object(sl, "pid_start", return_value=None), \
                mock.patch.object(sl, "IS_WIN", False):     # the tree rule (Windows reads its job object first)
            got = sl.job_pids(h, t)
        self.assertEqual(sorted(got), [500, 505])


class Report(Base):
    def test_booted_ones_are_listed_with_their_memory_and_never_stopped(self):
        self.in_home()
        t = {100: [1, 100, 0.0, "launchd", 1.0], 150: [100, 150, 0.02, SERVICE, 1.0],
             200: [150, 200, 0.05, SIM_ROOT, 1.0], 201: [200, 200, 0.4, SIM_APP, 1.0], 202: [200, 200, 0.3, SIM_APP, 1.0],
             300: [100, 300, 2.5, EMU, 9.0], 301: [300, 300, 0.1, "crashpad_handler", 0.1]}
        with mock.patch.object(sl, "tcp_info", return_value={}), mock.patch.object(sl, "_win_rss", return_value=None):
            got = [x for x in sl.leaks(t) if x["class"] == "emulator"]
        self.assertEqual(sorted(x["pid"] for x in got), [200, 300])     # one row each, the root only
        sim = next(x for x in got if x["pid"] == 200)
        emu = next(x for x in got if x["pid"] == 300)
        self.assertIn("1A2B3C4D-1111-2222-3333-444455556666", sim["note"])
        self.assertIn("Pixel_7_API_35", emu["what"])
        if not sl.IS_WIN:
            self.assertAlmostEqual(sim["memory_gb"], 0.75)
            self.assertAlmostEqual(emu["memory_gb"], 2.6)


if __name__ == "__main__":
    unittest.main()
