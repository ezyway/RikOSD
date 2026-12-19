import unittest

from rikosd.errors import SafetyError
from rikosd.features import (
    FEATURES,
    FEATURES_BY_CODE,
    adhoc_spec,
    describe_value,
    parse_capabilities,
    parse_feature_token,
    parse_value,
    parse_value_for_set,
    safety_reason,
    spec_for,
    value_fraction,
)
from rikosd.mock import MOCK_CAPABILITIES

LIVE_CAPS = (
    "(prot(monitor)type(LCD)model(RTK)cmds(01 02 03 07 0C E3 F3)"
    "vcp(02 04 05 06 08 0B 0C 10 12 14(01 02 04 05 06 08 0B) 16 18 1A 52 "
    "60(01 03 04 0F 10 11 12) 87 AC AE B2 B6 C6 C8 CA CC(01 02 03 04 06 0A 0D) "
    "D6(01 04 05) DF FD FF)mswhql(1)asset_eep(40)mccs_ver(2.2))"
)


class FeatureTokenTests(unittest.TestCase):
    def test_names_aliases_and_hex(self):
        self.assertEqual(parse_feature_token("brightness"), 0x10)
        self.assertEqual(parse_feature_token("bri"), 0x10)
        self.assertEqual(parse_feature_token("0x10"), 0x10)
        self.assertEqual(parse_feature_token("10"), 0x10)
        self.assertEqual(parse_feature_token("F1"), 0xF1)
        self.assertEqual(parse_feature_token("osd_button"), 0xCA)
        self.assertEqual(parse_feature_token("reset_factory"), 0x04)
        self.assertEqual(parse_feature_token("reset_color"), 0x08)
        self.assertEqual(parse_feature_token("colour_preset"), 0x14)
        with self.assertRaises(ValueError):
            parse_feature_token("not-a-feature")
        with self.assertRaises(ValueError):
            parse_feature_token("")
        with self.assertRaises(ValueError):
            parse_feature_token(None)

    def test_spec_lookup(self):
        self.assertEqual(spec_for("brightness").code, 0x10)
        self.assertEqual(spec_for("0x62").key, "volume")
        self.assertIsNone(spec_for("nonsense"))
        unknown = adhoc_spec(0x6D)
        self.assertEqual(unknown.name, "VCP 0x6D")
        self.assertFalse(unknown.writable)


class ValueParsingTests(unittest.TestCase):
    def setUp(self):
        self.preset = FEATURES_BY_CODE[0x14]

    def test_menu_labels(self):
        for text, expected in (
            ("6500 K", 0x05),
            ("6500k", 0x05),
            ("User 1", 0x0B),
            ("user1", 0x0B),
            ("sRGB", 0x01),
            ("Native", 0x02),
            ("0x0B", 0x0B),
            ("5", 0x05),
        ):
            self.assertEqual(parse_value(text, self.preset), expected, text)
        with self.assertRaises(ValueError) as ctx:
            parse_value("Disco", self.preset)
        self.assertIn("User 1", str(ctx.exception))
        with self.assertRaises(ValueError):
            parse_value("0x03", self.preset)  # not an allowed preset

    def test_continuous_values(self):
        bri = FEATURES_BY_CODE[0x10]
        self.assertEqual(parse_value_for_set("75%", bri), 75)
        self.assertEqual(parse_value_for_set("70", bri), 70)
        self.assertEqual(parse_value_for_set("0x50", bri), 80)
        self.assertEqual(parse_value_for_set(0, bri), 0)
        with self.assertRaises(ValueError):
            parse_value_for_set("abc", bri)
        with self.assertRaises(ValueError):
            parse_value("-5", bri)
        with self.assertRaises(ValueError):
            parse_value("70000", bri)

    def test_raw_value_accepts_hex_or_decimal(self):
        self.assertEqual(parse_value("0x1234", None), 0x1234)
        self.assertEqual(parse_value("4660", None), 4660)
        with self.assertRaises(ValueError):
            parse_value("", None)


class DescribeValueTests(unittest.TestCase):
    def check(self, code, value, max_value=0, expected=None, **kw):
        spec = FEATURES_BY_CODE[code]
        text = describe_value(spec, value, max_value, **kw)
        self.assertEqual(text, expected if expected is not None else text)

    def test_continuous_and_menu(self):
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x10], 95, 100), "95%")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x12], 100, 100), "100%")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x87], 2, 4), "2 / 4")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x62], 14, 100), "14%")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x14], 0x0B), "User 1")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x14], 0x05), "6500 K")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x14], 0x7F), "0x7F")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x60], 0x11), "HDMI-1")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xCC], 0x02), "English")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xD6], 0x01), "DPM: On, DPMS: Off")

    def test_identity_values(self):
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x0C], 35, 63), "6500 K")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x0C], 35, 63, color_temp_increment=50), "4750 K")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x0B], 100), "100 K")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x02], 0x01), "No new control values")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x02], 0x02), "New control value(s) present")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0x02], 0xFF), "No user controls are present")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xC9], 0x0001), "0.1")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xC8], 0x09), "RealTek (0x09)")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xDF], 0x0202), "2.2")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xAE], 0x1770), "60.00 Hz")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xAC], 0x07AC), "1964 (reported)")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xC6], 0x005A), "0x005A")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xF1], 0x0001), "0x0001")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xB2], 1), "RGB vertical stripe")
        self.assertEqual(describe_value(FEATURES_BY_CODE[0xB6], 3), "LCD (active matrix)")
        self.assertEqual(
            describe_value(FEATURES_BY_CODE[0xCA], 0x0001),
            "OSD disabled, button events enabled; host power control unsupported",
        )

    def test_fraction(self):
        self.assertAlmostEqual(value_fraction(FEATURES_BY_CODE[0x10], 95, 100), 0.95)
        self.assertIsNone(value_fraction(FEATURES_BY_CODE[0x10], 5, 0))
        self.assertIsNone(value_fraction(FEATURES_BY_CODE[0x14], 5, 11))
        self.assertEqual(value_fraction(FEATURES_BY_CODE[0x10], 150, 100), 1.0)


class SafetyTests(unittest.TestCase):
    def test_safe_controls(self):
        for key in ("brightness", "contrast", "volume", "sharpness", "color_preset", "red_gain", "language"):
            self.assertIsNone(safety_reason(FEATURES_BY_CODE[parse_feature_token(key)]), key)

    def test_dangerous_and_readonly_controls(self):
        self.assertIn("blank the display", safety_reason(FEATURES_BY_CODE[0x60]))
        self.assertIn("power", safety_reason(FEATURES_BY_CODE[0xD6]))
        self.assertIn("not verified", safety_reason(FEATURES_BY_CODE[0xCA]))
        for reset_code in (0x04, 0x05, 0x06, 0x08):
            self.assertIn("reset", safety_reason(FEATURES_BY_CODE[reset_code]).lower())
        self.assertEqual(safety_reason(FEATURES_BY_CODE[0x0C]), "control is read-only")
        self.assertIn("unknown VCP code", safety_reason(adhoc_spec(0x6D)))
        self.assertEqual(safety_reason(None), "unknown VCP code")

    def test_every_feature_has_unique_key_and_code(self):
        codes = [f.code for f in FEATURES]
        keys = [f.key for f in FEATURES]
        self.assertEqual(len(codes), len(set(codes)))
        self.assertEqual(len(keys), len(set(keys)))


class CapabilitiesParserTests(unittest.TestCase):
    def assert_live_caps(self, caps):
        self.assertEqual(caps.raw, LIVE_CAPS)
        self.assertEqual(caps.prot, "monitor")
        self.assertEqual(caps.type, "LCD")
        self.assertEqual(caps.model, "RTK")
        self.assertEqual(caps.mccs_ver, "2.2")
        self.assertEqual(caps.cmds, {0x01, 0x02, 0x03, 0x07, 0x0C, 0xE3, 0xF3})
        self.assertEqual(len(caps.vcp), 28)
        self.assertTrue(caps.declared(0x10))
        self.assertFalse(caps.declared(0x62))
        self.assertEqual(caps.subvalues(0x14), [0x01, 0x02, 0x04, 0x05, 0x06, 0x08, 0x0B])
        self.assertEqual(caps.subvalues(0x60), [0x01, 0x03, 0x04, 0x0F, 0x10, 0x11, 0x12])
        self.assertEqual(caps.subvalues(0xCC), [0x01, 0x02, 0x03, 0x04, 0x06, 0x0A, 0x0D])
        self.assertEqual(caps.subvalues(0xD6), [0x01, 0x04, 0x05])
        self.assertIsNone(caps.subvalues(0x10))
        self.assertEqual(caps.extras.get("mswhql"), "1")
        self.assertEqual(caps.extras.get("asset_eep"), "40")

    def test_parse_live_capabilities(self):
        self.assert_live_caps(parse_capabilities(LIVE_CAPS))
        self.assert_live_caps(parse_capabilities("  " + LIVE_CAPS + "\n"))

    def test_mock_capabilities_identical(self):
        self.assertEqual(MOCK_CAPABILITIES, LIVE_CAPS)
        self.assert_live_caps(parse_capabilities(MOCK_CAPABILITIES))

    def test_empty_or_garbage(self):
        self.assertEqual(parse_capabilities("").raw, "")
        self.assertEqual(parse_capabilities("").vcp, {})
        caps = parse_capabilities("(((not valid")
        self.assertEqual(caps.vcp, {})
        caps = parse_capabilities("(prot(monitor)vcp(10 12(01 02)))")
        self.assertEqual(caps.prot, "monitor")
        self.assertEqual(caps.vcp, {0x10: None, 0x12: [1, 2]})


if __name__ == "__main__":
    unittest.main()
