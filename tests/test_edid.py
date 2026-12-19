import unittest
from pathlib import Path

from rikosd.edid import parse_edid, parse_edid_file

CAPTURE = Path(__file__).resolve().parents[1] / "captures" / "edid-RTK-0x1920.bin"


class EdidTests(unittest.TestCase):
    def setUp(self):
        self.data = CAPTURE.read_bytes()
        self.info = parse_edid(self.data, source="test")

    def test_capture_file_shape(self):
        self.assertEqual(len(self.data) % 128, 0)
        self.assertEqual(len(self.data), 256)

    def test_identity(self):
        info = self.info
        self.assertTrue(info.valid)
        self.assertEqual(info.manufacturer_id, "RTK")
        self.assertEqual(info.manufacturer_name, "Realtek")
        self.assertEqual(info.product_code, 0x1920)
        self.assertEqual(info.serial_number, 0x01010101)
        self.assertEqual(info.week, 0)
        self.assertEqual(info.year, 2024)
        self.assertEqual(info.edid_version, "1.3")
        self.assertEqual(info.extensions, 1)
        self.assertEqual(info.product_name, "")
        self.assertAlmostEqual(info.gamma, 2.2, places=2)

    def test_preferred_timing_and_size(self):
        info = self.info
        self.assertEqual((info.width_mm, info.height_mm), (344, 195))
        self.assertEqual(info.size_inches, 15.6)
        t = info.preferred_timing
        self.assertIsNotNone(t)
        self.assertEqual((t.hactive, t.vactive), (1920, 1080))
        self.assertEqual(t.pixel_clock_khz, 148500)
        self.assertEqual((t.h_total, t.v_total), (2200, 1125))
        self.assertAlmostEqual(t.refresh_rate, 60.0, places=2)
        self.assertEqual((t.width_mm, t.height_mm), (344, 195))
        self.assertEqual(t.label(), "1920x1080 @ 60.00 Hz")

    def test_range_limits(self):
        info = self.info
        self.assertEqual((info.min_vfreq, info.max_vfreq), (48, 60))
        self.assertEqual((info.min_hfreq_khz, info.max_hfreq_khz), (84, 84))
        self.assertEqual(info.max_pixel_clock_mhz, 190)

    def test_summary_and_dict(self):
        text = self.info.summary()
        self.assertIn("RTK 0x1920", text)
        self.assertIn("1920x1080 @ 60.00 Hz", text)
        self.assertIn("344x195 mm", text)
        data = self.info.to_dict()
        self.assertEqual(data["size_inches"], 15.6)
        self.assertEqual(data["preferred_timing"]["hactive"], 1920)

    def test_invalid_data(self):
        self.assertFalse(parse_edid(b"").valid)
        self.assertFalse(parse_edid(b"\x00" * 128).valid)
        self.assertFalse(parse_edid(self.data[:100]).valid)
        bad = bytearray(self.data[:128])
        bad[-1] ^= 0xFF  # break base block checksum
        info = parse_edid(bytes(bad))
        self.assertFalse(info.valid)
        self.assertEqual(info.manufacturer_id, "RTK")  # still parsed best-effort

    def test_parse_file(self):
        info = parse_edid_file(str(CAPTURE))
        self.assertTrue(info.valid)
        self.assertEqual(info.source, str(CAPTURE))
        self.assertFalse(parse_edid_file("/nonexistent/edid.bin").valid)


if __name__ == "__main__":
    unittest.main()
