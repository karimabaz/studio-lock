"""Studio Lock 4: a real chip temperature on Karim's PC (Dec 17, 2026). On an APU (one graphics adapter, the
processor's own), the graphics die is read on every sample and named chip_c; every thermal zone is listed with its
passive limit; a resting level is kept in about 1 KB; and the bench uses the chip for heat rise. Windows only in real
use: these tests use the pinned heat readings and the decision functions, never a real driver.
Run: python -m unittest discover tests."""
import json
import os
import socket
import sys
import time
import unittest
from unittest import mock

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from test_v4_bench import BenchBase, readers, tiny  # noqa: E402
from test_v4_m3 import sl  # noqa: E402


class ChipHeat(BenchBase):
    def test_an_apu_is_read_on_every_sample_and_its_graphics_die_is_the_chip(self):
        self.assertEqual(sl.adapter_type(0b10001), {"render": True, "software": False, "hybrid_discrete": True,
                                                    "hybrid_integrated": False})
        v = sl.heat_apu_verdict(1, False, "AMD RYZEN AI MAX+ 395 w/ Radeon 8060S",
                                ["AMD Radeon(TM) 8060S Graphics"])
        self.assertEqual(v, {"always_on": True, "apu": True})
        self.assertIsNone(sl.heat_apu_verdict(2, False, "AMD Ryzen 9", ["AMD Radeon", "NVIDIA RTX"]))
        self.assertIsNone(sl.heat_apu_verdict(1, True, "Intel Core Ultra", ["NVIDIA"]))   # a hybrid laptop
        self.assertEqual(sl.heat_apu_verdict(1, False, "AMD Ryzen 9 7950X", ["NVIDIA GeForce RTX 4090"]),
                         {"always_on": True, "apu": False})                # one discrete card: awake, not the chip
        self.assertFalse(sl.heat_apu_verdict(1, False, "Intel Core i7", ["Intel(R) Arc(TM) A770"])["apu"])
        self.assertTrue(sl.heat_apu_verdict(1, False, "Intel Core Ultra 7", ["Intel(R) Arc(TM) Graphics"])["apu"])
        self.assertEqual(sl.KMTQAITYPE_ADAPTERTYPE, 15)
        with mock.patch.dict(os.environ, {"STUDIO_LOCK_FAKE_HEAT": "zone_c=98.1,gpu_c=61.5,apu=1"}):
            sl._HEAT.clear()
            h = sl.heat_reading(fresh=True, gpu=False)                   # no job booked the card: read anyway
        self.assertEqual((h["chip_c"], h["gpu_c"]), (61.5, 61.5))
        self.assertIn(("chip_c", "chip_c_peak"), sl.HEAT_PEAKS)

    def test_the_resting_summary_is_tiny_and_flags_a_fixed_zone(self):
        t0 = 1_800_000_000.0
        for i in range(30 * 60):                                        # 30 hours, once a minute
            sl._HEAT_REST.clear()
            chip = 45.0 + (i % 120) / 10.0                               # the chip moves 12 degrees
            self.assertTrue(sl.heat_rest_tick(reading={"zone_c": 98.1, "chip_c": chip, "src": []}, now_=t0 + 60 * i))
        size = os.path.getsize(os.path.join(self.home, "heat-rest.json"))
        self.assertLess(size, 1400)                                    # about 1 KB
        r = sl.heat_rest_summary(now_=t0 + 60 * 30 * 60)
        self.assertEqual((r["zone"]["min"], r["zone"]["max"]), (98.1, 98.1))
        self.assertLessEqual(r["zone"]["samples"], 24 * 60)
        self.assertTrue(r["fixed_zone"])
        self.board([self.hold(4)])                                      # a job runs: not resting, nothing sampled
        sl._HEAT_REST.clear()
        self.assertFalse(sl.heat_rest_tick(reading={"zone_c": 50.0, "src": []}, now_=t0 + 60 * 30 * 60 + 61))

    def test_heat_json_lists_every_zone_and_the_resting_level(self):
        sl.write_json(os.path.join(self.home, "heat-rest.json"), {"host": socket.gethostname(), "t": 0, "cur": None,
                                                                  "hours": [[int(time.time() // 3600),
                                                                             [98.1, 98.0, 98.1, 60],
                                                                             [44.0, 51.0, 63.0, 60]]]})
        code, out = self.cli("heat", "--json", env={"STUDIO_LOCK_FAKE_HEAT": "zone_c=98.1,gpu_c=61.5,apu=1,"
                                                                             "zones=CPUZ:98.1;GFXZ:52.0"})
        self.assertEqual(code, 0, out)
        d = json.loads(out)
        self.assertEqual(d["zones"], {"CPUZ": 98.1, "GFXZ": 52.0})
        self.assertEqual(d["readings"]["chip_c"], 61.5)
        self.assertTrue(d["resting"]["fixed_zone"])

    def test_the_bench_uses_the_chip_for_heat_rise_when_there_is_one(self):
        heat = lambda: {"zone_c": 98.1, "chip_c": 55.0, "gpu_c": 55.0, "src": ["thermal_zone", "d3dkmt"]}  # noqa
        code, res, _ = self.main(tiny(1), rounds=1, readers=dict(readers(), heat=heat), presence="away")
        self.assertEqual(res["heat_source"], "chip")
        self.assertEqual(res["rest"]["chip_c"], 55.0)
        self.assertTrue(all(r.get("heat_rise_source") == "chip" for r in res["runs"]))
        self.assertIn("Heat rise uses the chip temperature", sl.bench_card(res))


if __name__ == "__main__":
    unittest.main()
