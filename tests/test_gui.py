import unittest

try:
    from rikosd import gui
    from rikosd.features import FEATURES_BY_CODE, FeatureSpec

    HAS_GUI = True
except Exception as _exc:  # pragma: no cover - depends on installed packages
    gui = None
    HAS_GUI = False
    _IMPORT_ERROR = str(_exc)


@unittest.skipUnless(HAS_GUI, "GTK4/libadwaita not available")
class GuiHelperTests(unittest.TestCase):
    def test_parse_code(self):
        parse = gui.RikosdWindow._parse_code
        self.assertEqual(parse("0xf1"), 0xF1)
        self.assertEqual(parse("0XF1"), 0xF1)
        self.assertEqual(parse("F1"), 0xF1)
        self.assertEqual(parse("f1"), 0xF1)
        self.assertEqual(parse(" 0x10 "), 0x10)
        self.assertEqual(parse("10"), 0x10)  # short tokens are hex, like the CLI
        self.assertEqual(parse("241"), 241)  # longer tokens are decimal
        self.assertEqual(parse("0x00"), 0)
        self.assertEqual(parse("0xFF"), 255)
        for bad in ("", "   ", "0x100", "256", "gg", "-1", "0x", "0xGG", "300"):
            with self.assertRaises(ValueError, msg=bad):
                parse(bad)

    def test_format_control_value(self):
        fmt = gui.format_control_value
        self.assertEqual(fmt(FEATURES_BY_CODE[0x10], 95, 100), "95%")
        self.assertEqual(fmt(FEATURES_BY_CODE[0x12], 100, 100), "100%")
        self.assertEqual(fmt(FEATURES_BY_CODE[0x62], 14, 100), "14%")
        self.assertEqual(fmt(FEATURES_BY_CODE[0x87], 2, 4), "2 / 4")
        self.assertEqual(fmt(FEATURES_BY_CODE[0x87], 0, 0), "0")
        unit_spec = FeatureSpec(
            code=0x99, key="test", name="Test", group="info", kind="continuous", unit="Hz"
        )
        self.assertEqual(fmt(unit_spec, 60, 100), "60 Hz")
        no_unit = FeatureSpec(
            code=0x98, key="test2", name="Test 2", group="info", kind="continuous"
        )
        self.assertEqual(fmt(no_unit, 7, 10), "7")

    def test_code_sets_reference_known_features(self):
        for code in gui.SLIDER_CODES:
            self.assertIn(code, FEATURES_BY_CODE)
        for code in gui.COMBO_CODES:
            self.assertIn(code, FEATURES_BY_CODE)
        self.assertEqual(len(gui.OSD_SAMPLES), 5)
        self.assertIsNone(gui.OSD_SAMPLES[3][2])  # color preset has no progress bar

    def test_worker_runs_jobs_in_order(self):
        import gi

        gi.require_version("GLib", "2.0")
        from gi.repository import GLib

        results = []
        loop = GLib.MainLoop()
        worker = gui.Worker()

        def job(n):
            return n * 2

        def on_done(result, error):
            results.append((result, error))
            if len(results) >= 3:
                loop.quit()

        worker.submit(lambda: job(1), on_done)
        worker.submit(lambda: job(2), on_done)
        worker.submit(lambda: (_ for _ in ()).throw(RuntimeError("boom")), on_done)
        GLib.timeout_add(3000, loop.quit)
        loop.run()
        self.assertEqual([r[0] for r in results], [2, 4, None])
        self.assertIsNone(results[0][1])
        self.assertIsNone(results[1][1])
        self.assertIsInstance(results[2][1], RuntimeError)


if __name__ == "__main__":
    unittest.main()
