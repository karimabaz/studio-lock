"""Studio Lock 4, milestone 5 part C: every connected device is found by itself (cameras, capture cards, audio,
controllers, VR, MIDI, printers, iPhones). Each OS's command output is mocked; one smoke test per OS runs the real
thing on that OS (CI shows its cost). Run: python -m unittest discover tests."""
import json
import os
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_m3 import Base, sl  # noqa: E402,F401


def slurp(p):
    with open(p, encoding="utf-8") as f:
        return f.read()


def tree(root, files, links=()):
    """Make a small made-up /sys, /proc and /dev under root."""
    for rel, text in files.items():
        p = os.path.join(root, rel.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        with open(p, "w") as f:
            f.write(text)
    for rel, target in links:
        p = os.path.join(root, rel.lstrip("/"))
        os.makedirs(os.path.dirname(p), exist_ok=True)
        os.symlink(os.path.join(root, target.lstrip("/")), p)


class Names(unittest.TestCase):
    def test_kinds_from_names(self):
        k = sl.hw_kind
        self.assertEqual(k("HD Pro Webcam C920", "camera"), "camera")
        self.assertEqual(k("Cam Link 4K", "camera"), "capture-card")
        self.assertEqual(k("OBS Virtual Camera", "camera"), None)
        self.assertEqual(k("Scarlett Solo USB", "audio"), "audio")
        self.assertEqual(k("Launchpad Mini", "audio"), "midi")
        self.assertEqual(k("Xbox Wireless Controller", "hid"), "controller")
        self.assertEqual(k("HID-compliant mouse", "hid"), None)
        self.assertEqual(k("Bluetooth USB Host Controller", "usb"), None)
        self.assertEqual(k("Meta Quest 3", "usb"), "vr")
        self.assertEqual(k("HP LaserJet 1018", "printer"), "printer")
        self.assertEqual(k("Microsoft Print to PDF", "printer"), None)
        self.assertEqual(k("iPhone", "usb"), "iphone")

    def test_product_names_carry_no_person_and_no_serial(self):
        with mock.patch.object(sl.socket, "gethostname", return_value="karims-desktop"):
            self.assertEqual(sl.hw_product("Microphone (Yeti Stereo Microphone)"), "Yeti Stereo Microphone")
            self.assertNotIn("Karim", sl.hw_product("Karim's AirPods Pro"))
            self.assertNotIn("A1B2C3D4E5F6", sl.hw_product("Camera A1B2C3D4E5F6 HD"))
            self.assertNotIn("karims", sl.hw_product("karims-desktop Microphone").lower())
        self.assertEqual(sl.hw_product("Logitech(R) Webcam C920"), "Logitech Webcam C920")
        self.assertLessEqual(len(sl.hw_product("x" * 200)), 40)


@unittest.skipIf(os.name == "nt", "a made-up Linux tree needs symlinks and colons in names")
class Linux(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.root = os.path.join(self.home, "fs")
        usb = "/sys/devices/pci0/usb1/1-2"
        usb2 = "/sys/devices/pci0/usb1/1-3"
        usb3 = "/sys/devices/pci0/usb1/1-4"
        files = {
            usb + "/idVendor": "046d\n", usb + "/idProduct": "082d\n", usb + "/serial": "SERIAL-SECRET-123\n",
            usb + "/product": "HD Pro Webcam C920\n",
            usb + "/1-2:1.0/bInterfaceClass": "0e\n",
            usb2 + "/idVendor": "2b7e\n", usb2 + "/idProduct": "0001\n", usb2 + "/product": "Cam Link 4K\n",
            usb3 + "/idVendor": "2833\n", usb3 + "/idProduct": "0137\n", usb3 + "/product": "Oculus Quest 2\n",
            "/sys/devices/pci0/usb1/1-5/idVendor": "03f0\n", "/sys/devices/pci0/usb1/1-5/idProduct": "0001\n",
            "/sys/devices/pci0/usb1/1-5/product": "LJ 1018\n", "/sys/devices/pci0/usb1/1-5/1-5:1.0/bInterfaceClass":
            "07\n",
            "/sys/devices/pci0/usb1/1-6/idVendor": "05ac\n", "/sys/devices/pci0/usb1/1-6/idProduct": "12a8\n",
            "/sys/devices/pci0/usb1/1-6/product": "iPhone\n", "/sys/devices/pci0/usb1/1-6/serial": "00008110-ABC\n",
            "/sys/devices/pci0/usb1/1-7/idVendor": "1235\n", "/sys/devices/pci0/usb1/1-7/idProduct": "8211\n",
            "/sys/devices/pci0/usb1/1-7/product": "Scarlett Solo USB\n",
            "/sys/class/video4linux/video0/name": "HD Pro Webcam C920\n",
            "/sys/class/video4linux/video0/index": "0\n",
            "/sys/class/video4linux/video1/name": "HD Pro Webcam C920\n",
            "/sys/class/video4linux/video1/index": "1\n",          # its metadata node: skipped
            "/sys/class/video4linux/video2/name": "Cam Link 4K\n", "/sys/class/video4linux/video2/index": "0\n",
            "/sys/class/video4linux/video3/name": "bcm2835-codec-decode\n",
            "/sys/class/video4linux/video3/index": "0\n",
            "/sys/devices/platform/codec/x": "",
            "/proc/asound/cards": " 0 [PCH            ]: HDA-Intel - HDA Intel PCH\n                      HDA Intel PCH"
                                   " at 0xf7e00000 irq 130\n 1 [USB            ]: USB-Audio - Scarlett Solo USB\n"
                                   "                      Focusrite Scarlett Solo USB at usb-0000-1-7\n"
                                   " 2 [NVidia         ]: HDA-Intel - HDA NVidia HDMI\n                      x\n",
            "/dev/snd/midiC1D0": "",
            "/sys/class/input/js0/device/name": "Xbox Wireless Controller\n",
            "/sys/class/input/js0/device/uniq": "aa:bb:cc:dd:ee:ff\n",
        }
        links = [("/sys/class/video4linux/video0/device", usb + "/1-2:1.0"),
                 ("/sys/class/video4linux/video1/device", usb + "/1-2:1.0"),
                 ("/sys/class/video4linux/video2/device", usb2),
                 ("/sys/class/video4linux/video3/device", "/sys/devices/platform/codec"),
                 ("/sys/class/sound/card1/device", "/sys/devices/pci0/usb1/1-7")]
        tree(self.root, files, links)
        # the sysfs folders are looked up by name, so the usb folders appear under the bus folder
        for n in ("1-2", "1-3", "1-4", "1-5", "1-6", "1-7"):
            os.makedirs(os.path.join(self.root, "sys/bus/usb/devices"), exist_ok=True)
            os.symlink(os.path.join(self.root, "sys/devices/pci0/usb1", n),
                       os.path.join(self.root, "sys/bus/usb/devices", n))
        os.symlink(os.path.join(self.root, "sys/devices/pci0/usb1/1-2/1-2:1.0"),
                   os.path.join(self.root, "sys/bus/usb/devices/1-2:1.0"))
        os.symlink(os.path.join(self.root, "sys/devices/pci0/usb1/1-5/1-5:1.0"),
                   os.path.join(self.root, "sys/bus/usb/devices/1-5:1.0"))
        for patch in (mock.patch.object(sl, "HW_ROOT", self.root), mock.patch.object(sl.sys, "platform", "linux"),
                      mock.patch.object(sl, "IS_WIN", False)):
            patch.start()
            self.addCleanup(patch.stop)

    def test_everything_on_a_linux_box_is_found(self):
        got = sl._hw_linux()
        kinds = sorted((d["kind"], d["name"]) for d in got)
        self.assertEqual(kinds, [("audio", "HDA Intel PCH"), ("audio", "Scarlett Solo USB"), ("camera", "HD Pro Webcam C920"),
                                 ("capture-card", "Cam Link 4K"), ("controller", "Xbox Wireless Controller"),
                                 ("iphone", "iPhone"), ("midi", "Scarlett Solo USB"), ("printer", "LJ 1018"),
                                 ("vr", "Oculus Quest 2")])

    def test_stable_names_and_no_serial_anywhere(self):
        first = sl.hardware_devices(fresh=True)
        self.assertIn("camera-hd-pro-webcam-c920", first)
        self.assertIn("capture-card-cam-link-4k", first)
        self.assertIn("vr-oculus-quest-2", first)
        self.assertIn("printer-lj-1018", first)
        self.assertIn("iphone-iphone", first)
        again = sl.hardware_devices(fresh=True)
        self.assertEqual(sorted(first), sorted(again))
        stored = slurp(os.path.join(self.home, "hardware.json")) + json.dumps(first)
        for secret in ("SERIAL-SECRET-123", "00008110", "aa:bb:cc"):
            self.assertNotIn(secret, stored)
        for e in first.values():
            self.assertTrue(e["auto"] and e["hw"] and len(e["hw_id"]) == 8)

    def test_two_of_one_model_get_a_short_tag_each(self):
        raw = [{"kind": "camera", "name": "Webcam C920", "id": "usb:a"},
               {"kind": "camera", "name": "Webcam C920", "id": "usb:b"}]
        with mock.patch.object(sl, "_hw_linux", return_value=raw):
            names = sorted(sl.hardware_devices(fresh=True))
        self.assertEqual(len(names), 2)
        self.assertTrue(all(n.startswith("camera-webcam-c920-") and len(n) == len("camera-webcam-c920-") + 4
                            for n in names))

    def test_the_answer_is_cached_for_a_few_minutes(self):
        with mock.patch.object(sl, "_hw_linux", return_value=[]) as scan:
            sl.hardware_devices()
            sl.hardware_devices()
            sl.hardware_devices()
        self.assertEqual(scan.call_count, 1)
        with mock.patch.object(sl, "_hw_linux", return_value=[]) as scan:
            sl.hardware_devices(fresh=True)
        self.assertEqual(scan.call_count, 1)
        with mock.patch.object(sl, "_hw_linux", return_value=[]) as scan, \
                mock.patch.object(sl.time, "time", return_value=time.time() + sl.HW_CACHE_SECONDS + 5):
            sl.hardware_devices()
        self.assertEqual(scan.call_count, 1)

    def test_an_error_means_fewer_devices_and_one_log_line(self):
        sl.hardware_devices(fresh=True)                             # a good look first
        with mock.patch.object(sl, "_hw_linux", side_effect=OSError("boom")):
            for _ in range(3):
                got = sl.hardware_devices(fresh=True)               # the last known list is kept
                self.assertIn("camera-hd-pro-webcam-c920", got)
        rows = [json.loads(x) for x in slurp(os.path.join(self.home, "history.jsonl")).splitlines()]
        self.assertEqual(len([r for r in rows if r["kind"] == "hardware_skipped"]), 1)
        self.assertIsNone(sl.hardware_connected({"hw_id": "x"}))    # unknown while the look is failing

    def test_detect_never_raises_when_the_scan_does(self):
        with mock.patch.object(sl, "hardware_devices", side_effect=RuntimeError("x")), \
                mock.patch.object(sl, "list_processes", return_value=[]), \
                mock.patch.object(sl, "adb_devices", return_value=[]), \
                mock.patch.object(sl, "simulators", return_value=[]), \
                mock.patch.object(sl, "ios_devices", return_value=[]):
            self.assertIsInstance(sl.detect(), dict)

    def test_the_switch_turns_it_off(self):
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_NO_HARDWARE": "1"}):
            self.assertEqual(sl.hardware_devices(fresh=True), {})

    def test_lookup_cost_on_a_small_tree_is_tiny(self):
        t = time.time()
        sl._hw_linux()
        self.assertLess(time.time() - t, 0.5)


class Mac(unittest.TestCase):
    PROFILER = {
        "SPCameraDataType": [{"_name": "FaceTime HD Camera", "spcamera_unique-id": "0x8020000005ac8514"},
                             {"_name": "Cam Link 4K", "spcamera_unique-id": "0x1"}],
        "SPAudioDataType": [{"_name": "coreaudio_device", "_items": [
            {"_name": "MacBook Pro Microphone", "coreaudio_device_input": 1,
             "coreaudio_device_transport": "coreaudio_device_type_builtin"},
            {"_name": "MacBook Pro Speakers", "coreaudio_device_output": 2,
             "coreaudio_device_transport": "coreaudio_device_type_builtin"},
            {"_name": "Scarlett Solo USB", "coreaudio_device_input": 2, "coreaudio_device_output": 2,
             "coreaudio_device_transport": "coreaudio_device_type_usb"},
            {"_name": "Karim's iPhone Microphone", "coreaudio_device_input": 1,
             "coreaudio_device_transport": "coreaudio_device_type_continuity"},
            {"_name": "BlackHole 2ch", "coreaudio_device_input": 2}]}],
        "SPUSBDataType": [{"_name": "USB31Bus", "_items": [
            {"_name": "USB3.0 Hub", "_items": [
                {"_name": "Xbox Wireless Controller", "serial_num": "SECRETSERIAL1", "vendor_id": "0x045e"},
                {"_name": "Launchpad Mini", "serial_num": "LP1", "vendor_id": "0x1235"}]},
            {"_name": "iPhone", "serial_num": "00008110SECRET", "vendor_id": "apple_vendor_id"},
            {"_name": "Meta Quest 3", "serial_num": "QUESTSERIAL", "vendor_id": "0x2833"},
            {"_name": "Apple Internal Keyboard / Trackpad"},
            {"_name": "Bluetooth USB Host Controller"}]}]}
    DEVICECTL = {"result": {"devices": [
        {"identifier": "ID-1", "deviceProperties": {"name": "Karim's iPhone"},
         "hardwareProperties": {"marketingName": "iPhone 15 Pro", "udid": "00008130-SECRET", "deviceType": "iPhone",
                                "reality": "physical"}, "connectionProperties": {"tunnelState": "connected"}},
        {"identifier": "ID-2", "hardwareProperties": {"marketingName": "iPad", "udid": "U2", "deviceType": "iPad"},
         "connectionProperties": {"tunnelState": "disconnected"}},
        {"identifier": "ID-3", "hardwareProperties": {"marketingName": "Apple Watch", "deviceType": "appleWatch"},
         "connectionProperties": {"tunnelState": "connected"}}]}}

    def test_profiler_output_becomes_devices(self):
        got = sl.parse_profiler(self.PROFILER, with_iphones=True)
        names = sorted((d["kind"], d["name"]) for d in got)
        self.assertEqual(names, [("audio", "MacBook Pro Microphone"),
                                 ("audio", "Scarlett Solo USB"), ("camera", "FaceTime HD Camera"),
                                 ("capture-card", "Cam Link 4K"), ("controller", "Xbox Wireless Controller"),
                                 ("iphone", "iPhone"), ("midi", "Launchpad Mini"), ("vr", "Meta Quest 3")])
        kinds = {n for _, n in names}
        self.assertNotIn("BlackHole 2ch", kinds)
        self.assertNotIn("MacBook Pro Speakers", kinds)
        self.assertNotIn("Bluetooth USB Host Controller", kinds)
        self.assertNotIn("Apple Internal Keyboard / Trackpad", kinds)
        self.assertIn(("controller", "Xbox Wireless Controller"), names)
        self.assertIn(("vr", "Meta Quest 3"), names)
        self.assertIn(("midi", "Launchpad Mini"), names)

    def test_devicectl_lists_only_connected_phones_and_never_the_name_given_to_them(self):
        self.assertEqual(sl.parse_devicectl(self.DEVICECTL), [("iPhone 15 Pro", "00008130-SECRET")])
        self.assertEqual(sl.parse_devicectl({}), [])
        self.assertEqual(sl.parse_devicectl({"result": {"devices": "x"}}), [])

    def test_a_mac_look_uses_the_profiler_and_devicectl_and_hashes_everything(self):
        home = __import__("tempfile").mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home, True)

        def fake_run(cmd, **kw):
            if "devicectl" in cmd:
                with open(cmd[cmd.index("--json-output") + 1], "w") as f:
                    json.dump(self.DEVICECTL, f)
                return mock.Mock(stdout="", returncode=0)
            return mock.Mock(stdout=json.dumps(self.PROFILER), returncode=0)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": home}), \
                mock.patch.object(sl.sys, "platform", "darwin"), \
                mock.patch.object(sl.shutil, "which", side_effect=lambda x: "/usr/bin/" + x), \
                mock.patch.object(sl.subprocess, "run", side_effect=fake_run):
            got = sl.hardware_devices(fresh=True)
        self.assertIn("iphone-iphone-15-pro", got)
        self.assertEqual([n for n in got if n.startswith("iphone")], ["iphone-iphone-15-pro"])   # no USB twin
        self.assertIn("camera-facetime-hd-camera", got)
        self.assertFalse([n for n in got if "karim" in n.lower()])
        text = json.dumps(got) + slurp(os.path.join(home, "hardware.json"))
        for secret in ("SECRET", "SERIAL"):
            self.assertNotIn(secret, text)
        self.assertNotIn("Karim", text)
        self.assertFalse(os.path.exists(os.path.join(home, "devicectl.json")))


class Windows(unittest.TestCase):
    ROWS = [("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D&MI_00\\7&1&0&0000"),
            ("Camera", "OBS Virtual Camera", "ROOT\\CAMERA\\0000"),
            ("Camera", "Cam Link 4K", "USB\\VID_0FD9&PID_0066\\5&2"),
            ("AudioEndpoint", "Microphone (Yeti Stereo Microphone)", "SWD\\MMDEVAPI\\{0.0.1.00000000}.{abc}"),
            ("AudioEndpoint", "Speakers (Realtek(R) Audio)", "SWD\\MMDEVAPI\\{0.0.0.00000000}.{def}"),
            ("MEDIA", "Focusrite USB Audio", "USB\\VID_1235&PID_8211\\SERIALNUMBER1"),
            ("MEDIA", "Realtek High Definition Audio", "HDAUDIO\\FUNC_01"),
            ("MEDIA", "Launchpad Mini MIDI", "USB\\VID_1235&PID_0036\\1"),
            ("HIDClass", "HID-compliant game controller", "HID\\VID_045E&PID_0B13\\7&2"),
            ("HIDClass", "Xbox Wireless Controller", "HID\\VID_045E&PID_0B13\\7&3"),
            ("HIDClass", "HID-compliant mouse", "HID\\VID_046D\\1"),
            ("XboxComposite", "Xbox Composite Device", "USB\\VID_045E&PID_0B12\\9"),
            ("Printer", "EPSON XP-440 Series", "USB\\VID_04B8&PID_1\\X1"),
            ("PrintQueue", "Microsoft Print to PDF", "SWD\\PRINTENUM\\PRINTQUEUES"),
            ("USB", "Oculus Rift S", "USB\\VID_2833&PID_0051\\2"),
            ("System", "ACPI Fixed Feature Button", "ACPI_HAL\\X")]

    def test_present_devices_are_classified(self):
        got = sl.classify_pnp(self.ROWS)
        by = sorted((d["kind"], d["name"]) for d in got)
        self.assertIn(("camera", "HD Pro Webcam C920"), by)
        self.assertIn(("capture-card", "Cam Link 4K"), by)
        self.assertIn(("audio", "Microphone (Yeti Stereo Microphone)"), by)
        self.assertIn(("audio", "Focusrite USB Audio"), by)
        self.assertIn(("midi", "Launchpad Mini MIDI"), by)
        self.assertIn(("controller", "Xbox Wireless Controller"), by)
        self.assertIn(("printer", "EPSON XP-440 Series"), by)
        self.assertIn(("vr", "Oculus Rift S"), by)
        names = [n for _, n in by]
        for gone in ("OBS Virtual Camera", "Speakers (Realtek(R) Audio)", "HID-compliant mouse",
                     "Microsoft Print to PDF", "Realtek High Definition Audio", "ACPI Fixed Feature Button"):
            self.assertNotIn(gone, names)

    def test_pnputil_text_is_read_when_the_setup_api_is_not(self):
        text = ("Microsoft PnP Utility\n\nInstance ID:                USB\\VID_046D&PID_082D\\1\n"
                "Device Description:         HD Pro Webcam C920\nClass Name:                 Camera\n"
                "Status:                     Started\n\nInstance ID:                ACPI\\X\n"
                "Device Description:         Thing\nClass Name:                 System\n")
        rows = sl.parse_pnputil(text)
        self.assertEqual(rows[0], ("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D\\1"))
        self.assertEqual(sl.parse_pnputil(""), [])
        self.assertEqual(sl.parse_pnputil("Leistungsstarkes Dienstprogramm"), [])   # another language: fewer devices

    def test_a_windows_look_falls_back_and_hashes(self):
        home = __import__("tempfile").mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home, True)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": home}), \
                mock.patch.object(sl, "IS_WIN", True), mock.patch.object(sl.sys, "platform", "win32"), \
                mock.patch.object(sl, "_win_pnp_rows", return_value=self.ROWS):
            got = sl.hardware_devices(fresh=True)
        self.assertIn("camera-hd-pro-webcam-c920", got)
        self.assertIn("audio-yeti-stereo-microphone", got)
        self.assertNotIn("SERIALNUMBER1", slurp(os.path.join(home, "hardware.json")))


class Lifecycle(Base):
    def setUp(self):
        super().setUp()
        self.in_home()
        self.cp = os.path.join(self.home, "config.json")
        self.raw = [{"kind": "camera", "name": "Webcam C920", "id": "a"}]
        patch = [mock.patch.object(sl, "list_processes", return_value=[]),
                 mock.patch.object(sl, "adb_devices", return_value=[]),
                 mock.patch.object(sl, "simulators", return_value=[]),
                 mock.patch.object(sl, "ios_devices", return_value=[]),
                 mock.patch.object(sl, "CATALOG", [])]
        for p in patch:
            p.start()
            self.addCleanup(p.stop)

    def merge(self, raw, later=0):
        with mock.patch.object(sl, "_hw_linux", return_value=raw), mock.patch.object(sl.sys, "platform", "linux"), \
                mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl.time, "time", return_value=time.time() + later):
            return sl.merge_detected(self.cp, quiet=True, fresh=True)

    def hid(self):
        return next(e["hw_id"] for e in sl.load_config(self.cp)["resources"].values() if e.get("hw"))

    def days_of_looks(self, raw, hours, start=0):
        """One look an hour, `hours` times, each its own successful scan."""
        for i in range(hours):
            self.merge(raw, later=start + 3600 * (i + 1))

    def test_a_new_device_is_added_and_a_gone_one_is_kept_then_forgotten(self):
        self.assertEqual(self.merge(self.raw)[0], ["camera-webcam-c920"])
        hid = self.hid()
        self.days_of_looks([], 5)                                    # gone for five hours: still listed
        self.assertIn("camera-webcam-c920", sl.load_config(self.cp)["resources"])
        self.assertFalse(sl.hardware_connected({"hw_id": hid}))
        self.days_of_looks([], 80, 5 * 3600)                         # missing across 80 more good looks: forgotten
        self.assertNotIn("camera-webcam-c920", sl.load_config(self.cp)["resources"])

    def test_a_computer_that_was_off_for_days_forgets_nothing_at_its_first_look(self):
        self.merge(self.raw)
        self.merge([], later=5 * 24 * 3600)                          # switched on five days later: one look
        self.merge([], later=5 * 24 * 3600 + 400)
        self.assertIn("camera-webcam-c920", sl.load_config(self.cp)["resources"])

    def test_a_second_identical_device_never_renames_the_first(self):
        self.merge(self.raw)
        first = sl.load_config(self.cp)["resources"]["camera-webcam-c920"]["hw_id"]
        two = self.raw + [{"kind": "camera", "name": "Webcam C920", "id": "b"}]
        self.assertEqual(len(self.merge(two, later=400)[0]), 1)
        res = sl.load_config(self.cp)["resources"]
        self.assertEqual(res["camera-webcam-c920"]["hw_id"], first)  # the first keeps its name and its id
        self.assertEqual(len([n for n in res if n.startswith("camera-webcam-c920")]), 2)
        self.merge(two, later=800)                                   # and again: nothing more added
        self.assertEqual(len([n for n, e in sl.load_config(self.cp)["resources"].items() if e.get("hw")]), 2)

    def test_a_device_plugged_in_elsewhere_keeps_its_name_and_gets_the_new_id(self):
        self.merge(self.raw)
        old = sl.load_config(self.cp)["resources"]["camera-webcam-c920"]["hw_id"]
        self.merge([{"kind": "camera", "name": "Webcam C920", "id": "other-port"}], later=400)
        res = sl.load_config(self.cp)["resources"]
        self.assertEqual([n for n, e in res.items() if e.get("hw")], ["camera-webcam-c920"])
        self.assertNotEqual(res["camera-webcam-c920"]["hw_id"], old)

    def test_a_removed_found_device_stays_removed(self):
        self.merge(self.raw)
        with mock.patch.object(sl, "_hw_linux", return_value=self.raw), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False):
            sl.main(["--config", self.cp, "remove", "camera-webcam-c920"])
        self.assertEqual(self.merge(self.raw, later=400)[0], [])
        self.assertNotIn("camera-webcam-c920", sl.load_config(self.cp)["resources"])

    def test_booking_commands_never_scan(self):
        with mock.patch.object(sl, "_hw_linux", side_effect=AssertionError("scanned")), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False):
            self.assertEqual(sl.merge_detected(self.cp, quiet=True, scan=False), ([], []))
        self.merge(self.raw)                                         # a look made elsewhere is used
        with mock.patch.object(sl, "_hw_linux", side_effect=AssertionError("scanned")), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl.time, "time", return_value=time.time() + 10 * sl.HW_CACHE_SECONDS):
            self.assertIn("camera-webcam-c920", sl.hardware_devices(scan=False))

    def test_only_one_process_scans_at_a_time(self):
        lock = os.path.join(self.home, "hardware.lock")
        open(lock, "w").close()
        with mock.patch.object(sl, "_hw_linux", side_effect=AssertionError("scanned")), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False):
            self.assertEqual(sl.hw_scan(fresh=True), [])
        old = time.time() - 1000
        os.utime(lock, (old, old))                                   # a dead scan's lock is taken over
        with mock.patch.object(sl, "_hw_linux", return_value=self.raw), mock.patch.object(sl.sys, "platform",
                                                                                         "linux"), \
                mock.patch.object(sl, "IS_WIN", False):
            self.assertEqual(len(sl.hw_scan(fresh=True)), 1)
        self.assertFalse(os.path.exists(lock))

    def test_the_hash_is_salted_per_install(self):
        self.merge(self.raw)
        a = self.hid()
        salt = json.loads(slurp(os.path.join(self.home, "hardware.json")))["salt"]
        self.assertEqual(len(salt), 16)
        os.remove(os.path.join(self.home, "hardware.json"))          # a new install: another salt, another hash
        os.remove(os.path.join(self.home, "config.json")) if os.path.exists(self.cp) else None
        self.merge(self.raw)
        self.assertNotEqual(self.hid(), a)

    def test_a_booked_device_is_never_forgotten(self):
        self.merge(self.raw)
        self.board(holds=[{"id": "h1", "owner": "a", "job": "j", "resources": ["camera-webcam-c920"],
                           "started": sl.iso(), "expected_minutes": 30, "cpu": 1, "mem_gb": 1, "type": "other",
                           "pid": os.getpid()}])
        self.days_of_looks([], 90)
        self.assertIn("camera-webcam-c920", sl.load_config(self.cp)["resources"])

    def test_a_device_the_person_wrote_is_never_touched(self):
        with open(self.cp, "w") as f:
            json.dump({"auto_detect": False, "resources": {"camera-webcam-c920": {"note": "mine"}}}, f)
        self.days_of_looks([], 90)
        self.assertEqual(sl.load_config(self.cp)["resources"]["camera-webcam-c920"], {"note": "mine"})

    def test_a_failed_look_forgets_nothing(self):
        self.merge(self.raw)
        with mock.patch.object(sl, "_hw_linux", side_effect=OSError("x")), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.object(sl.time, "time", return_value=time.time() + sl.HW_FORGET_SECONDS * 5):
            for _ in range(3):
                sl.merge_detected(self.cp, quiet=True, fresh=True)
        self.assertIn("camera-webcam-c920", sl.load_config(self.cp)["resources"])

    def test_the_config_can_turn_hardware_off(self):
        with open(self.cp, "w") as f:
            json.dump({"auto_detect": True, "detect_hardware": False, "resources": {}}, f)
        self.assertEqual(self.merge(self.raw)[0], [])

    def test_a_booking_is_not_slowed_or_failed_by_the_look(self):
        with mock.patch.object(sl, "_hw_linux", side_effect=RuntimeError("bad")), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False):
            r = sl.merge_detected(self.cp, quiet=True)
        self.assertEqual(r, ([], []))


C = "{11111111-aaaa-bbbb-cccc-000000000001}"


class OneUnitOneDevice(unittest.TestCase):
    """B1: a webcam with a microphone, an audio interface, a wired pad and a printer each give one device."""
    def kinds(self, rows):
        return sorted((d["kind"], d["name"]) for d in sl.hw_pick(sl.classify_pnp(rows)))

    def test_a_c920_is_one_camera(self):
        rows = [("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D&MI_00\\7&1", C),
                ("MEDIA", "USB Audio Device", "USB\\VID_046D&PID_082D&MI_02\\7&2", C),
                ("AudioEndpoint", "Microphone (HD Pro Webcam C920)", "SWD\\MMDEVAPI\\{0.0.1}.{a}", C),
                ("AudioEndpoint", "Microphone (HD Pro Webcam C920)", "SWD\\MMDEVAPI\\{0.0.1}.{b}", C)]
        self.assertEqual(self.kinds(rows), [("camera", "HD Pro Webcam C920")])

    def test_an_audio_interface_is_one_device_even_without_a_container(self):
        rows = [("MEDIA", "Focusrite USB Audio", "USB\\VID_1235&PID_8211\\SN1"),
                ("MEDIA", "Scarlett Solo USB MIDI", "USB\\VID_1235&PID_8211&MI_03\\SN1"),
                ("AudioEndpoint", "Microphone (Scarlett Solo USB)", "SWD\\MMDEVAPI\\{0.0.1}.{c}", "")]
        got = self.kinds(rows[:2])
        self.assertEqual(len(got), 1)
        self.assertEqual(got[0][0], "audio")

    def test_a_wired_xbox_pad_is_one_controller_and_the_named_entry_wins(self):
        rows = [("XnaComposite", "Xbox 360 Controller for Windows", "USB\\VID_045E&PID_028E\\1", ""),
                ("HIDClass", "HID-compliant game controller", "HID\\VID_045E&PID_028E&IG_00\\2", ""),
                ("HIDClass", "Xbox Wireless Controller", "HID\\VID_045E&PID_028E&IG_01\\3", "")]
        self.assertEqual(self.kinds(rows), [("controller", "Xbox 360 Controller for Windows")])

    def test_a_printer_is_one_device_and_a_network_queue_is_another(self):
        rows = [("Printer", "EPSON XP-440 Series", "USB\\VID_04B8&PID_1\\X1", C),
                ("PrintQueue", "EPSON XP-440 Series (Copy 1)", "SWD\\PRINTENUM\\Q1", C),
                ("PrintQueue", "Brother HL-L2350DW", "SWD\\PRINTENUM\\Q2", "")]
        self.assertEqual(sorted(n for _, n in self.kinds(rows)), ["Brother HL-L2350DW", "EPSON XP-440 Series"])

    def test_without_a_container_the_parent_device_node_joins_a_units_entries(self):
        par = "USB\\VID_046D&PID_082D\\SERIAL1"
        rows = [("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D&MI_00\\7&1", "", par),
                ("MEDIA", "USB Audio Device", "USB\\VID_046D&PID_082D&MI_02\\7&2", "", par)]
        self.assertEqual(len(self.kinds(rows)), 1)
        two = [rows[0], ("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D&MI_00\\7&9", "",
                         "USB\\VID_046D&PID_082D\\SERIAL2")]
        self.assertEqual(len(self.kinds(two)), 2)                     # same VID/PID, two units

    def test_a_wave_3_is_one_microphone_not_two_capture_cards(self):
        rows = [("MEDIA", "Elgato Wave:3", "USB\\VID_0FD9&PID_007D\\A", C),
                ("AudioEndpoint", "Microphone (Elgato Wave:3)", "SWD\\MMDEVAPI\\{0.0.1}.{d}", C)]
        self.assertEqual([k for k, _ in self.kinds(rows)], ["audio"])

    def test_two_identical_units_stay_two_when_windows_gives_each_its_container(self):
        c2 = "{11111111-aaaa-bbbb-cccc-000000000002}"
        rows = [("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D&MI_00\\7&1", C),
                ("Camera", "HD Pro Webcam C920", "USB\\VID_046D&PID_082D&MI_00\\7&9", c2)]
        self.assertEqual(len(self.kinds(rows)), 2)

    def test_the_machines_own_container_does_not_glue_things_together(self):
        z = "{00000000-0000-0000-ffff-ffffffffffff}"
        rows = [("Camera", "Integrated Camera", "USB\\VID_13D3&PID_5666\\1", z),
                ("AudioEndpoint", "Microphone Array (Realtek Audio)", "SWD\\MMDEVAPI\\{0.0.1}.{e}", z)]
        self.assertEqual(len(self.kinds(rows)), 2)

    def test_linux_and_mac_units_with_two_faces_are_one_device(self):
        raw = [{"kind": "camera", "name": "Cam", "id": "usb:1", "rank": 0},
               {"kind": "audio", "name": "Cam", "id": "usb:1", "rank": 1}]
        self.assertEqual([d["kind"] for d in sl.hw_pick(raw)], ["camera"])


class PersonalNames(unittest.TestCase):
    def test_the_reviewers_cases(self):
        f = sl.hw_product
        with mock.patch.object(sl.socket, "gethostname", return_value="DESKTOP-9K2"), \
                mock.patch("getpass.getuser", return_value="Lamya Baz"):
            self.assertEqual(f("Lamya Baz's MacBook Pro Microphone"), "MacBook Pro Microphone")
            self.assertEqual(f("AirPods de Lamya"), "AirPods")
            self.assertEqual(f("iPad (Sophia)", "iphone"), "iPad")
            self.assertEqual(f("Microphone (LAMYA)"), "Microphone")
            self.assertEqual(f("Meta Quest 3 (Sophia)"), "Meta Quest 3")
            self.assertEqual(f("Camera SN 1234567"), "Camera")
            self.assertEqual(f("S/N 12345678"), "")
            self.assertEqual(f("Baz Webcam"), "Webcam")                 # a word of a user name with a space
            self.assertEqual(f("Webcam 12345678"), "Webcam")
            self.assertEqual(f("Webcam #A1 stuff"), "Webcam")
            self.assertEqual(f("Apple iPhone 15 (Lamya)"), "iPhone 15")
            self.assertEqual(f("Microphone (Yeti Stereo Microphone)"), "Yeti Stereo Microphone")
            self.assertEqual(f("Microphone (C920)"), "C920")

    def test_a_blank_name_falls_back_to_the_kind_in_the_list(self):
        with mock.patch.object(sl, "_hw_linux", return_value=[{"kind": "camera", "name": "S/N 12345678", "id": "x"}]), \
                mock.patch.object(sl.sys, "platform", "linux"), mock.patch.object(sl, "IS_WIN", False), \
                mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": __import__("tempfile").mkdtemp()}):
            self.assertEqual(list(sl.hardware_devices(fresh=True)), ["camera-camera"])


class Classes(unittest.TestCase):
    def test_virtual_first_and_the_new_virtuals(self):
        k = sl.hw_kind
        self.assertIsNone(k("Oculus Virtual Audio Device", "audio"))
        self.assertIsNone(k("Steam Streaming Microphone", "audio"))
        self.assertIsNone(k("Phone Link Camera", "camera"))
        self.assertEqual(k("Elgato Wave:3", "audio"), "audio")           # a microphone, not a capture card
        self.assertEqual(k("Elgato Cam Link 4K", "camera"), "capture-card")
        self.assertEqual(k("Apple iPhone", "usb"), "iphone")
        self.assertEqual(k("Apple iPad", "usb"), "iphone")

    def test_image_class_needs_a_camera_name(self):
        rows = [("Image", "Canon LiDE 400 Scanner", "USB\\VID_04A9&PID_1\\1", ""),
                ("Image", "USB Webcam", "USB\\VID_1&PID_2\\1", "")]
        self.assertEqual([d["name"] for d in sl.classify_pnp(rows)], ["USB Webcam"])


class MacHostData(unittest.TestCase):
    def test_the_new_usb_host_list_is_read_and_not_doubled(self):
        item = {"_name": "Meta Quest 3", "vendor_id": "0x2833", "serial_number": "Q1"}
        old = {"SPUSBDataType": [{"_name": "bus", "_items": [dict(item, serial_num="Q1")]}]}
        new = {"SPUSBHostDataType": [{"_name": "bus", "_items": [item]}]}
        self.assertEqual([d["kind"] for d in sl.hw_pick(sl.parse_profiler(new))], ["vr"])
        both = sl.parse_profiler(dict(old, **new))
        self.assertEqual(len(sl.hw_pick(both)), 1)

    def test_the_profiler_asks_for_the_host_list_and_falls_back(self):
        calls = []

        def run(cmd, **kw):
            calls.append(cmd)
            return mock.Mock(stdout="" if "SPUSBHostDataType" in cmd else json.dumps({"SPCameraDataType": []}),
                             returncode=0)
        with mock.patch.object(sl.subprocess, "run", side_effect=run), \
                mock.patch.object(sl.shutil, "which", return_value=None):
            sl._hw_mac()
        self.assertIn("SPUSBHostDataType", calls[0])
        self.assertNotIn("SPUSBHostDataType", calls[1])


class IphoneOnce(Base):
    def test_no_second_phone_from_idevice_id_when_hardware_is_on(self):
        self.in_home()
        with mock.patch.object(sl, "list_processes", return_value=[]), mock.patch.object(sl, "adb_devices",
                                                                                         return_value=[]), \
                mock.patch.object(sl, "simulators", return_value=[]), mock.patch.object(sl, "CATALOG", []), \
                mock.patch.object(sl, "ios_devices", return_value=["00008130-SECRETUDID"]), \
                mock.patch.object(sl, "hardware_devices", return_value={}):
            on = sl.detect()
            off = sl.detect(hardware=False)
        self.assertEqual(on, {})
        self.assertEqual(len(off), 1)


@unittest.skipUnless(os.name == "nt", "Windows setup API")
class SetupTypesOnce(unittest.TestCase):
    def test_looks_add_no_pointer_types(self):
        import ctypes
        cache = getattr(ctypes, "_pointer_type_cache", None)
        if cache is None:
            self.skipTest("this Python keeps pointer types on the class (nothing to leak)")
        sl._win_pnp_rows()
        n = len(cache)
        for _ in range(30):
            sl._win_pnp_rows()
        self.assertEqual(len(cache), n)
        self.assertIs(sl._win_setup(), sl._win_setup())


class DetectClocks(Base):
    def test_each_config_has_its_own_clock(self):
        self.in_home()
        a, b = os.path.join(self.home, "config.json"), os.path.join(self.home, "other.json")
        self.assertTrue(sl.detect_due(a))
        self.assertTrue(sl.detect_due(b))
        self.assertFalse(sl.detect_due(a))
        self.assertFalse(sl.detect_due(b))
        self.assertTrue(sl.detect_due(a, "book"))                        # booking commands keep a clock of their own


class RealThisOS(unittest.TestCase):
    """Runs the real look on whatever OS this is (the CI matrix covers Linux, macOS and Windows): it must finish
    quickly, never raise, and store nothing but hashes. The time shows in the CI log."""
    def test_a_real_look(self):
        home = __import__("tempfile").mkdtemp()
        self.addCleanup(__import__("shutil").rmtree, home, True)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_HOME": home}):
            t = time.time()
            got = sl.hardware_devices(fresh=True)
            took = time.time() - t
            t2 = time.time()
            sl.hardware_devices()
            cached = time.time() - t2
        print("\n[hardware look on %s: %.3f s, cached %.4f s, %d devices: %s]" % (
            sys.platform, took, cached, len(got), ", ".join(sorted(got))[:200]))
        self.assertLess(took, 30)
        self.assertLess(cached, 0.5)
        self.assertIsInstance(got, dict)
        for name, e in got.items():
            self.assertTrue(sl.NAME_OK.match(name), name)


if __name__ == "__main__":
    unittest.main()


class MacTwoCameras(unittest.TestCase):
    def test_two_identical_cameras_stay_two_and_a_unique_name_joins_its_microphone(self):
        data = {"SPCameraDataType": [{"_name": "USB Webcam", "spcamera_unique-id": "A"},
                                     {"_name": "USB Webcam", "spcamera_unique-id": "B"},
                                     {"_name": "FaceTime HD Camera", "spcamera_unique-id": "C"}],
                "SPAudioDataType": [{"_items": [
                    {"_name": "USB Webcam", "coreaudio_device_input": 1, "coreaudio_device_transport": "usb"},
                    {"_name": "FaceTime HD Camera", "coreaudio_device_input": 1,
                     "coreaudio_device_transport": "coreaudio_device_type_usb"}]}]}
        got = sl.hw_pick(sl.parse_profiler(data))
        self.assertEqual(sorted((d["kind"], d["name"]) for d in got),
                         [("audio", "USB Webcam"), ("camera", "FaceTime HD Camera"), ("camera", "USB Webcam"),
                          ("camera", "USB Webcam")])        # the microphone of two like cameras is its own


class IgnoreList(Base):
    def test_remove_says_it_is_ignored_and_unignore_brings_it_back(self):
        self.in_home()
        cp = os.path.join(self.home, "config.json")
        with open(cp, "w") as f:
            json.dump({"auto_detect": False, "resources": {"camera-x": {"auto": True, "hw": "camera",
                                                                         "hw_id": "abcd1234"}}}, f)
        code, out = self.cli("remove", "camera-x")
        self.assertIn("won't come back", out)
        self.assertEqual(sl.raw_config(cp)["ignored_hw"], {"abcd1234": "camera-x"})
        code, out = self.cli("unignore", "camera-x")
        self.assertEqual(sl.raw_config(cp)["ignored_hw"], {})
        self.assertIn("added again", out)
        self.assertIn("isn't ignored", self.cli("unignore", "nothing")[1])


class ForgetTakesTheLock(Base):
    def test_no_counting_while_another_process_scans(self):
        self.in_home()
        with open(os.path.join(self.home, "hardware.json"), "w") as f:
            json.dump({"os": sys.platform, "at": time.time(), "found": []}, f)
        open(os.path.join(self.home, "hardware.lock"), "w").close()
        res = {"camera-x": {"auto": True, "hw": "camera", "hw_id": "x"}}
        self.assertEqual(sl.forget_gone(res, set(), set()), [])
        self.assertNotIn("counted_at", json.load(open(os.path.join(self.home, "hardware.json"))))
