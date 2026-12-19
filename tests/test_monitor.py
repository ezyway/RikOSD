import unittest
from concurrent.futures import ThreadPoolExecutor

from rikosd.device import Timing
from rikosd.errors import DdcError, SafetyError, UnsupportedFeatureError
from rikosd.features import FEATURES_BY_CODE, spec_for
from rikosd.mock import MOCK_CAPABILITIES, MOCK_STATE
from rikosd.monitor import CONTROL_KEYS, INFO_FACT_CODES, Monitor


class MockMonitorTestCase(unittest.TestCase):
    def setUp(self):
        self.monitor = Monitor.open(mock=True, timing=Timing.instant())
        self.addCleanup(self.monitor.close)


class MonitorReadTests(MockMonitorTestCase):
    def test_connection_and_capabilities(self):
        self.assertTrue(self.monitor.mock)
        self.assertIn("mock", self.monitor.connection_label())
        caps = self.monitor.capabilities()
        self.assertEqual(caps.raw, MOCK_CAPABILITIES)
        self.assertEqual(len(caps.vcp), 28)
        self.assertTrue(caps.declared(0x10))
        self.assertFalse(caps.declared(0x62))
        # Cached on the Monitor instance
        self.assertIs(self.monitor.capabilities(), caps)

    def test_read_brightness(self):
        r = self.monitor.read("brightness")
        self.assertTrue(r.ok)
        self.assertEqual(r.code, 0x10)
        self.assertEqual(r.value, 95)
        self.assertEqual(r.max_value, 100)
        self.assertEqual(r.text(), "95%")
        self.assertTrue(r.declared)
        self.assertAlmostEqual(r.fraction(), 0.95)
        self.assertEqual(r.raw.hex(" "), "6e 88 02 00 10 00 00 64 00 5f 9f")
        d = r.to_dict()
        self.assertEqual(d["code"], "0x10")
        self.assertEqual(d["text"], "95%")
        self.assertTrue(d["supported"])

    def test_read_all_controls(self):
        readings = self.monitor.status()
        self.assertEqual([r.code for r in readings], [spec_for(key).code for key in CONTROL_KEYS])
        self.assertEqual(len(readings), len(CONTROL_KEYS))
        self.assertTrue(all(r.ok for r in readings))
        by_code = {r.code: r for r in readings}
        self.assertEqual(by_code[0x62].text(), "14%")
        self.assertFalse(by_code[0x62].declared)
        self.assertEqual(by_code[0x87].text(), "2 / 4")
        self.assertEqual(by_code[0x14].text(), "User 1")
        self.assertIsNone(by_code[0x14].fraction())
        self.assertEqual(by_code[0x0C].text(), "6500 K")
        self.assertEqual(by_code[0x60].text(), "HDMI-1")
        self.assertEqual(by_code[0xD6].text(), "DPM: On, DPMS: Off")

    def test_read_undeclared_and_unknown_codes(self):
        r = self.monitor.read(0x62)
        self.assertTrue(r.ok)
        self.assertFalse(r.declared)
        r = self.monitor.read(0x6D)
        self.assertFalse(r.supported)
        self.assertIsNone(r.error)
        self.assertEqual(r.text(), "unsupported")
        self.assertEqual(r.to_dict()["supported"], False)

    def test_read_broken_code_reports_error(self):
        r = self.monitor.read(0xC0)
        self.assertFalse(r.supported)
        self.assertIsNotNone(r.error)
        self.assertTrue(r.text().startswith("error:"))

    def test_read_many_with_unknown_token_raises(self):
        with self.assertRaises(ValueError):
            self.monitor.read("no-such-control")

    def test_color_temp_increment_absorbed(self):
        self.assertEqual(self.monitor.color_temp_increment, 100)
        self.monitor.read(0x0B)
        self.assertEqual(self.monitor.color_temp_kelvin(35), 6500)

    def test_probe(self):
        p = self.monitor.probe("brightness")
        self.assertTrue(p.ok and p.supported)
        self.assertEqual(p.value, 95)
        self.assertGreaterEqual(p.elapsed_ms, 0.0)
        self.assertEqual(p.raw.hex(" "), "6e 88 02 00 10 00 00 64 00 5f 9f")

        p = self.monitor.probe(0xFD)
        self.assertTrue(p.ok)
        self.assertFalse(p.supported)
        self.assertEqual(p.name, "VCP 0xFD")
        self.assertTrue(p.declared)  # 0xFD is declared in the caps string, but unsupported

        p = self.monitor.probe(0x6D)
        self.assertTrue(p.ok)
        self.assertFalse(p.supported)
        self.assertFalse(p.declared)  # undeclared and unsupported

        p = self.monitor.probe(0xC0)
        self.assertFalse(p.ok)
        self.assertIsNotNone(p.error)
        self.assertIn("error", p.to_dict())

    def test_info(self):
        info = self.monitor.info()
        self.assertTrue(info["mock"])
        self.assertEqual(info["capabilities"].raw, MOCK_CAPABILITIES)
        self.assertEqual(len(info["capabilities"].vcp), 28)
        edid = info["edid"]
        self.assertTrue(edid.valid)
        self.assertEqual(edid.manufacturer_id, "RTK")
        self.assertEqual(edid.product_code, 0x1920)
        self.assertEqual(edid.source, "captured EDID")
        facts = info["facts"]
        self.assertEqual(set(facts), {key for _code, key in INFO_FACT_CODES})
        self.assertEqual(facts["controller"].text(color_temp_increment=100), "RealTek (0x09)")
        self.assertEqual(facts["firmware"].text(), "0.1")
        self.assertEqual(facts["vcp_version"].text(), "2.2")
        self.assertEqual(facts["panel_type"].text(), "LCD (active matrix)")
        self.assertEqual(facts["subpixel_layout"].text(), "RGB vertical stripe")
        self.assertEqual(facts["v_freq"].text(), "60.00 Hz")
        self.assertEqual(facts["color_temp"].text(), "6500 K")
        self.assertIn("OSD disabled, button events enabled", facts["osd_control"].text())
        self.assertEqual(info["color_temp_increment"], 100)


class MonitorWriteTests(MockMonitorTestCase):
    def test_set_and_adjust_brightness(self):
        r = self.monitor.set("brightness", 80)
        self.assertEqual(r.value, 80)
        self.assertEqual(self.monitor.read("brightness").value, 80)

        r = self.monitor.adjust("brightness", -5)
        self.assertEqual(r.value, 75)
        self.assertEqual(r.text(), "75%")

        r = self.monitor.adjust("brightness", -500)
        self.assertEqual(r.value, 0)
        r = self.monitor.adjust("brightness", 500)
        self.assertEqual(r.value, 100)
        # Already at the limit: returns current reading without a new write
        writes_before = len(self.monitor.device.transport.writes)
        r = self.monitor.adjust("brightness", 5)
        self.assertEqual(r.value, 100)
        self.assertEqual(len(self.monitor.device.transport.writes), writes_before)

    def test_set_accepts_percent_and_hex_strings(self):
        self.assertEqual(self.monitor.set("brightness", "70%").value, 70)
        self.assertEqual(self.monitor.set("brightness", "0x50").value, 80)
        self.assertEqual(self.monitor.set(0x10, 65).value, 65)

    def test_set_rejects_over_max(self):
        with self.assertRaises(ValueError) as ctx:
            self.monitor.set("brightness", 120)
        self.assertIn("exceeds maximum", str(ctx.exception))
        self.assertEqual(self.monitor.read("brightness").value, 95)

    def test_set_no_verify_reads_back(self):
        r = self.monitor.set("brightness", 88, verify=False)
        self.assertEqual(r.value, 88)

    def test_menu_feature_by_label(self):
        r = self.monitor.set("color_preset", "6500 K")
        self.assertEqual(r.value, 0x05)
        self.assertEqual(r.text(), "6500 K")
        self.assertEqual(self.monitor.set("color_preset", "sRGB").value, 0x01)
        self.assertEqual(self.monitor.set("color_preset", "User 1").value, 0x0B)

    def test_menu_feature_rejects_unknown_label_or_code(self):
        with self.assertRaises(ValueError):
            self.monitor.set("color_preset", "Disco")
        with self.assertRaises(ValueError) as ctx:
            self.monitor.set("color_preset", 0x03)  # not in declared sub-values
        self.assertIn("allowed", str(ctx.exception))
        self.assertEqual(self.monitor.read("color_preset").value, 0x0B)

    def test_language_and_volume(self):
        self.assertEqual(self.monitor.set("language", "German").value, 0x04)
        self.assertEqual(self.monitor.set("language", "English").value, 0x02)
        self.assertEqual(self.monitor.set("volume", 30).value, 30)
        self.assertEqual(self.monitor.adjust("volume", 5).value, 35)

    def test_safety_blocks_dangerous_controls(self):
        for token, value in (
            ("input_source", 0x12),
            ("power_mode", 0x04),
            ("osd_control", 0x02),
            ("color_temp", 0x30),
            (0x6D, 5),
        ):
            with self.assertRaises(SafetyError, msg=f"{token}={value}"):
                self.monitor.set(token, value)
        # Nothing was written
        self.assertEqual(self.monitor.device.transport.writes, [])

    def test_force_allows_raw_writes(self):
        r = self.monitor.set(0x6D, 5, force=True)
        self.assertTrue(r.ok)
        self.assertEqual(r.value, 5)
        self.assertFalse(r.declared)
        # Now readable in the mock state
        r = self.monitor.read(0x6D)
        self.assertTrue(r.ok)
        self.assertEqual(r.value, 5)

    def test_force_allows_readonly_and_out_of_menu_writes(self):
        r = self.monitor.set("color_temp", 40, force=True)
        self.assertEqual(r.value, 40)
        r = self.monitor.set("color_preset", 0x03, force=True)
        self.assertEqual(r.value, 0x03)
        # Numeric strings outside the menu choices also need --force, and work with it.
        with self.assertRaises(ValueError):
            self.monitor.set("color_preset", "0x07")
        r = self.monitor.set("color_preset", "0x07", force=True)
        self.assertEqual(r.value, 0x07)
        with self.assertRaises(ValueError):
            self.monitor.set("color_preset", "Disco", force=True)

    def test_adjust_requires_continuous_safe_control(self):
        with self.assertRaises(ValueError):
            self.monitor.adjust("color_preset", 1)
        with self.assertRaises(SafetyError):
            self.monitor.adjust("input_source", 1)
        # Zero delta (or a delta that clamps to the current value) is a no-op.
        before = len(self.monitor.device.transport.writes)
        r = self.monitor.adjust("brightness", 0)
        self.assertEqual(r.value, 95)
        self.assertEqual(len(self.monitor.device.transport.writes), before)

    def test_unsupported_control_write(self):
        monitor = Monitor.open(mock=True, timing=Timing.instant())
        self.addCleanup(monitor.close)
        # 0x7E is an unknown VCP code, so safety blocks it without --force.
        with self.assertRaises(SafetyError):
            monitor.set("0x7E", 1)
        # 0x7E never answers a read (broken code), so even with --force the
        # pre-write read fails and nothing is sent to the monitor.
        with self.assertRaises(DdcError):
            monitor.set("0x7E", 1, force=True)
        self.assertEqual(monitor.device.transport.writes, [])

    def test_save_settings(self):
        self.monitor.save_settings()
        self.assertEqual(self.monitor.device.transport.requests[-1].hex(" "), "51 81 0c b2")

    def test_concurrent_writes_are_serialized(self):
        targets = list(range(10, 26))
        with ThreadPoolExecutor(max_workers=6) as pool:
            results = list(pool.map(lambda v: self.monitor.set("brightness", v), targets))
        self.assertEqual(sorted(r.value for r in results), targets)
        final = self.monitor.read("brightness").value
        self.assertIn(final, targets)
        self.assertEqual(self.monitor.device.transport.state[0x10], (100, final))

    def test_mock_state_untouched_by_reads(self):
        self.monitor.status()
        self.monitor.info()
        self.assertEqual(self.monitor.device.transport.writes, [])
        self.assertEqual(self.monitor.device.transport.state, MOCK_STATE)

    def test_timing_report(self):
        report = self.monitor.timing_report()
        self.assertAlmostEqual(report.h_freq_khz, 67.50)
        self.assertAlmostEqual(report.v_freq_hz, 60.00)
        self.assertTrue(report.h_sync_positive)
        self.assertTrue(report.v_sync_positive)

    def test_capture_and_apply_profile(self):
        captured = self.monitor.capture_profile(("brightness", "volume", "color_preset"))
        self.assertEqual(captured, {"brightness": 95, "volume": 14, "color_preset": "User 1"})

        # Applying the same profile skips writes completely.
        res = self.monitor.apply_profile(captured)
        self.assertEqual([changed for _r, changed in res], [False, False, False])
        self.assertEqual(self.monitor.device.transport.writes, [])

        # Mixed profile only writes changed controls.
        res = self.monitor.apply_profile({"brightness": 40, "volume": 14, "color_preset": "5000 K"})
        self.assertEqual([changed for _r, changed in res], [True, False, True])
        self.assertEqual(self.monitor.read("brightness").value, 40)
        self.assertEqual(self.monitor.read("color_preset").value, 0x04)

    def test_apply_profile_validates_all_before_writing(self):
        before = list(self.monitor.device.transport.writes)
        with self.assertRaises(SafetyError):
            self.monitor.apply_profile({"brightness": 30, "input_source": 0x12})
        self.assertEqual(self.monitor.device.transport.writes, before)

    def test_device_guard_uses_bus_lock_and_is_reentrant(self):
        import os
        import tempfile
        from pathlib import Path
        from unittest import mock

        monitor = Monitor.open(mock=True, timing=Timing.instant())
        self.addCleanup(monitor.close)
        monitor.mock = False
        monitor.bus = 99
        with tempfile.TemporaryDirectory() as tmp:
            lock_file = Path(tmp) / "i2c-bus-99.lock"
            with mock.patch("rikosd.monitor.bus_lock_path", return_value=lock_file):
                with monitor._device_guard():
                    self.assertTrue(lock_file.exists())
                    with monitor._device_guard():
                        self.assertEqual(monitor._bus_lock_depth, 2)
                    self.assertEqual(monitor._bus_lock_depth, 1)
                self.assertEqual(monitor._bus_lock_depth, 0)


if __name__ == "__main__":
    unittest.main()
