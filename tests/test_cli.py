import io
import json
import os
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from pathlib import Path
from unittest import mock

from rikosd import __version__, cli
from rikosd.display import BusInfo
from rikosd.mock import MOCK_CAPABILITIES, MOCK_STATE

try:  # GUI deps are optional for the test suite
    from rikosd import gui as _gui  # noqa: F401

    HAS_GUI = True
except Exception:  # pragma: no cover - depends on installed packages
    HAS_GUI = False


class CliTestCase(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.dir = Path(self.tmp.name)
        self.config_file = self.dir / "rikosd.toml"
        env = mock.patch.dict(
            os.environ,
            {
                "XDG_RUNTIME_DIR": self.tmp.name,
                "RIKOSD_CONFIG": str(self.config_file),
                "RIKOSD_MOCK": "",
                "RIKOSD_BUS": "",
                "RIKOSD_DEBUG": "",
            },
        )
        env.start()
        self.addCleanup(env.stop)

    def run_cli(self, *argv):
        out, err = io.StringIO(), io.StringIO()
        with redirect_stdout(out), redirect_stderr(err):
            code = cli.main(list(argv))
        return code, out.getvalue(), err.getvalue()

    def run_json(self, *argv):
        code, out, err = self.run_cli(*argv)
        try:
            data = json.loads(out)
        except ValueError as exc:  # pragma: no cover - debugging aid
            self.fail(f"stdout is not JSON ({exc}): {out!r} stderr={err!r}")
        return code, data, err


class ParserTests(CliTestCase):
    def test_no_command_prints_help_and_returns_2(self):
        code, out, err = self.run_cli()
        self.assertEqual(code, 2)
        self.assertIn("usage: rikosd", out)
        self.assertIn("COMMAND", out)
        self.assertEqual(err, "")

    def test_help_and_version_flags_exit_zero(self):
        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--help"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn("examples:", out.getvalue())

        out = io.StringIO()
        with redirect_stdout(out), redirect_stderr(io.StringIO()):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--version"])
        self.assertEqual(ctx.exception.code, 0)
        self.assertIn(f"rikosd {__version__}", out.getvalue())

    def test_missing_subcommand_argument_is_usage_error(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["get"])
        self.assertEqual(ctx.exception.code, 2)
        self.assertIn("usage: rikosd get", err.getvalue())

    def test_bad_option_type_is_usage_error(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["watch", "--interval", "abc"])
        self.assertEqual(ctx.exception.code, 2)

    def test_global_options_before_and_after_subcommand(self):
        code, out, err = self.run_cli("--mock", "get", "brightness")
        self.assertEqual(code, 0, err)
        self.assertIn("95%", out)
        code, out, err = self.run_cli("get", "brightness", "--mock")
        self.assertEqual(code, 0, err)
        self.assertIn("95%", out)

    def test_rikosd_mock_env_enables_mock(self):
        with mock.patch.dict(os.environ, {"RIKOSD_MOCK": "1"}):
            code, out, err = self.run_cli("get", "brightness")
            self.assertEqual(code, 0, err)
            self.assertIn("95%", out)
            status_code, status_out, _ = self.run_cli("status")
            self.assertEqual(status_code, 0)
            self.assertIn("mock device", status_out)

    def test_missing_i2c_bus_returns_1_with_clean_error(self):
        code, out, err = self.run_cli("get", "brightness", "--bus", "9999")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("rikosd:", err)
        self.assertIn("/dev/i2c-9999", err)
        self.assertNotIn("Traceback", err)


class InfoStatusGetTests(CliTestCase):
    def test_info_text(self):
        code, out, err = self.run_cli("--mock", "info")
        self.assertEqual(code, 0, err)
        self.assertIn("RikOSD", out)
        self.assertIn("mock device (RTK 0x1920, /dev/i2c-9 emulated)", out)
        self.assertIn("EDID          : RTK (Realtek), product 0x1920, serial 0x01010101, made 2024", out)
        self.assertIn('Preferred mode: 1920x1080 @ 60.00 Hz, 344 x 195 mm (15.6")', out)
        self.assertIn("EDID version  : 1.3, 1 extension(s), gamma 2.20", out)
        self.assertIn("Capabilities  : prot(monitor) type(LCD) model(RTK) MCCS 2.2; cmd(s) 7; 28 declared VCP codes", out)
        self.assertIn("Controller    : RealTek (0x09)  [VCP 0xC8]", out)
        self.assertIn("Firmware      : 0.1  [VCP 0xC9]", out)
        self.assertIn("VCP version   : 2.2  [VCP 0xDF]", out)
        self.assertIn("Panel type    : LCD (active matrix)  [VCP 0xB6]", out)
        self.assertIn("Sub-pixel     : RGB vertical stripe  [VCP 0xB2]", out)
        self.assertIn("Color temp    : 6500 K (step 100 K)  [VCP 0x0C / 0x0B]", out)
        self.assertIn("OSD / buttons : OSD disabled, button events enabled", out)
        self.assertIn("Declared VCPs :", out)
        self.assertIn("Extra controls: volume (0x62), RGB black level (0x6C/0x6E/0x70) work but are undeclared", out)
        self.assertNotIn("Raw capabilities string:", out)
        self.assertNotIn(MOCK_CAPABILITIES, out)

    def test_info_raw_caps_and_json(self):
        code, out, err = self.run_cli("--mock", "info", "--raw-caps")
        self.assertEqual(code, 0, err)
        self.assertIn("Raw capabilities string:", out)
        self.assertIn(MOCK_CAPABILITIES, out)

        code, data, err = self.run_json("--mock", "info", "--json", "--refresh-caps")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["version"], __version__)
        self.assertTrue(data["mock"])
        self.assertIsNone(data["bus"])
        self.assertTrue(data["connection"].startswith("mock device"))
        self.assertEqual(data["edid"]["manufacturer_id"], "RTK")
        self.assertEqual(data["edid"]["product_code"], 0x1920)
        self.assertEqual(data["edid"]["preferred_timing"]["hactive"], 1920)
        self.assertEqual(data["edid"]["preferred_timing"]["vactive"], 1080)
        self.assertEqual(data["capabilities"]["raw"], MOCK_CAPABILITIES)
        self.assertEqual(data["capabilities"]["prot"], "monitor")
        self.assertEqual(data["capabilities"]["type"], "LCD")
        self.assertEqual(data["capabilities"]["model"], "RTK")
        self.assertEqual(data["capabilities"]["mccs_ver"], "2.2")
        self.assertIn(0x10, data["capabilities"]["vcp"])
        self.assertEqual(data["facts"]["controller"]["code"], "0xC8")
        self.assertEqual(data["facts"]["controller"]["text"], "RealTek (0x09)")
        self.assertEqual(data["facts"]["firmware"]["text"], "0.1")
        self.assertEqual(data["facts"]["osd_control"]["text"], "OSD disabled, button events enabled; host power control unsupported")
        self.assertEqual(data["color_temp_increment"], 100)

    def test_status_text(self):
        code, out, err = self.run_cli("--mock", "status")
        self.assertEqual(code, 0, err)
        self.assertIn("Monitor: mock device (RTK 0x1920, /dev/i2c-9 emulated)", out)
        self.assertIn("VCP    Control", out)
        lines = {line.split()[0]: line for line in out.splitlines() if line.startswith("0x")}
        self.assertIn("Brightness", lines["0x10"])
        self.assertIn("95%", lines["0x10"])
        self.assertNotIn("undeclared", lines["0x10"])
        self.assertIn("Volume", lines["0x62"])
        self.assertIn("14%", lines["0x62"])
        self.assertIn("undeclared", lines["0x62"])
        self.assertIn("Sharpness", lines["0x87"])
        self.assertIn("2 / 4", lines["0x87"])
        self.assertIn("User 1", lines["0x14"])
        self.assertIn("HDMI-1", lines["0x60"])
        self.assertIn("English", lines["0xCC"])
        self.assertIn("6500 K", lines["0x0C"])
        self.assertIn("DPM: On, DPMS: Off", lines["0xD6"])

    def test_status_all_json(self):
        code, data, err = self.run_json("--mock", "status", "--all", "--json")
        self.assertEqual(code, 0, err)
        self.assertIn("mock device", data["connection"])
        readings = {r["code"]: r for r in data["readings"]}
        for code in ("0x10", "0x12", "0x87", "0x62", "0x14", "0x16", "0x6C", "0x6E", "0x70", "0xCC", "0xC8", "0x0C"):
            self.assertIn(code, readings)
        bri = readings["0x10"]
        self.assertTrue(bri["supported"])
        self.assertTrue(bri["declared"])
        self.assertEqual(bri["value"], 95)
        self.assertEqual(bri["max"], 100)
        self.assertEqual(bri["text"], "95%")
        vol = readings["0x62"]
        self.assertFalse(vol["declared"])
        self.assertEqual(vol["text"], "14%")
        self.assertEqual(vol["raw"].split()[:3], ["6e", "88", "02"])
        # Default status (no --all) only includes CONTROL_KEYS.
        code, data, err = self.run_json("--mock", "status", "--json")
        self.assertEqual(code, 0, err)
        codes = [r["code"] for r in data["readings"]]
        self.assertEqual(len(codes), 15)
        self.assertIn("0x87", codes)
        self.assertNotIn("0xC8", codes)

    def test_get_brightness(self):
        code, out, err = self.run_cli("--mock", "get", "brightness")
        self.assertEqual(code, 0, err)
        self.assertIn("VCP 0x10 (Brightness): 95%  [current=95 max=100 type=continuous, declared]", out)

        code, out, err = self.run_cli("--mock", "get", "brightness", "--raw")
        self.assertEqual(code, 0, err)
        self.assertIn("raw: 6e 88 02 00 10 00 00 64 00 5f 9f", out)

        code, data, err = self.run_json("--mock", "get", "brightness", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["code"], "0x10")
        self.assertEqual(data["value"], 95)
        self.assertEqual(data["max"], 100)
        self.assertEqual(data["text"], "95%")
        self.assertTrue(data["supported"])
        self.assertTrue(data["declared"])
        self.assertEqual(data["raw"], "6e 88 02 00 10 00 00 64 00 5f 9f")

    def test_get_alias_hex_and_color_temp(self):
        code, out, err = self.run_cli("--mock", "get", "bri")
        self.assertEqual(code, 0, err)
        self.assertIn("95%", out)

        code, out, err = self.run_cli("--mock", "get", "0x0C")
        self.assertEqual(code, 0, err)
        self.assertIn("Color temperature", out)
        self.assertIn("6500 K", out)
        self.assertIn("[current=35 max=63 type=menu, declared]", out)

        code, out, err = self.run_cli("--mock", "get", "volume")
        self.assertEqual(code, 0, err)
        self.assertIn("undeclared", out)
        self.assertIn("14%", out)

    def test_get_unsupported_and_error(self):
        code, out, err = self.run_cli("--mock", "get", "0x74")
        self.assertEqual(code, 1)
        self.assertEqual(out, "")
        self.assertIn("0x74", err)
        self.assertIn("not supported by the display", err)

        code, data, err = self.run_json("--mock", "get", "0xc0", "--json")
        self.assertEqual(code, 1)
        self.assertFalse(data["supported"])
        self.assertIsNotNone(data["error"])
        self.assertIn("rikosd:", err)

        code, out, err = self.run_cli("--mock", "get", "0xc0")
        self.assertEqual(code, 1)
        self.assertIn("error:", err)

    def test_get_unknown_feature_returns_2(self):
        code, out, err = self.run_cli("--mock", "get", "not-a-feature")
        self.assertEqual(code, 2)
        self.assertIn("rikosd:", err)


class WriteCommandTests(CliTestCase):
    def test_set_brightness_text_and_json(self):
        code, out, err = self.run_cli("--mock", "set", "brightness", "80")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "Brightness (VCP 0x10) set to 80%")

        code, data, err = self.run_json("--mock", "set", "brightness", "70%", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["value"], 70)
        self.assertEqual(data["text"], "70%")

        code, data, err = self.run_json("--mock", "set", "brightness", "0x50", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["value"], 80)

        code, out, err = self.run_cli("--mock", "set", "volume", "30")
        self.assertEqual(code, 0, err)
        self.assertIn("Volume", out)
        self.assertIn("30%", out)

    def test_set_no_verify(self):
        code, out, err = self.run_cli("--mock", "set", "brightness", "88", "--no-verify")
        self.assertEqual(code, 0, err)
        self.assertIn("88%", out)

    def test_set_over_max_returns_2(self):
        code, out, err = self.run_cli("--mock", "set", "brightness", "150")
        self.assertEqual(code, 2)
        self.assertEqual(out, "")
        self.assertIn("exceeds maximum 100", err)

    def test_set_menu_labels_and_invalid(self):
        code, out, err = self.run_cli("--mock", "set", "color_preset", "6500 K")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "Color preset (VCP 0x14) set to 6500 K")

        code, data, err = self.run_json("--mock", "set", "color_preset", "user1", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["value"], 0x0B)
        self.assertEqual(data["text"], "User 1")

        code, out, err = self.run_cli("--mock", "set", "language", "German")
        self.assertEqual(code, 0, err)
        self.assertIn("German", out)

        code, out, err = self.run_cli("--mock", "set", "color_preset", "Disco")
        self.assertEqual(code, 2)
        self.assertIn("choices:", err)

        code, out, err = self.run_cli("--mock", "set", "color_preset", "0x03")
        self.assertEqual(code, 2)
        self.assertIn("choices:", err)

    def test_set_safety_blocks_dangerous_controls(self):
        for feature, value in (
            ("input_source", "HDMI-2"),
            ("input_source", "0x12"),
            ("power_mode", "5"),
            ("osd_control", "2"),
            ("color_temp", "40"),
            ("0x6d", "5"),
        ):
            code, out, err = self.run_cli("--mock", "set", feature, value)
            self.assertEqual(code, 3, f"{feature}={value}: {err}")
            self.assertIn("rikosd: blocked:", err, f"{feature}={value}")

    def test_set_force_allows_raw_and_restricted_writes(self):
        code, data, err = self.run_json("--mock", "set", "0x6d", "5", "--force", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["code"], "0x6D")
        self.assertEqual(data["value"], 5)
        self.assertFalse(data["declared"])

        code, data, err = self.run_json("--mock", "set", "color_preset", "0x03", "--force", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["value"], 3)

        code, data, err = self.run_json("--mock", "set", "color_temp", "40", "--force", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["value"], 40)

    def test_adjust(self):
        code, out, err = self.run_cli("--mock", "adjust", "brightness", "-5")
        self.assertEqual(code, 0, err)
        self.assertEqual(out.strip(), "Brightness (VCP 0x10) is now 90%")

        code, out, err = self.run_cli("--mock", "adjust", "brightness", "500")
        self.assertEqual(code, 0, err)
        self.assertIn("100%", out)

        code, out, err = self.run_cli("--mock", "adjust", "brightness", "-500")
        self.assertEqual(code, 0, err)
        self.assertIn("0%", out)

        code, out, err = self.run_cli("--mock", "adjust", "brightness", "0")
        self.assertEqual(code, 0, err)
        self.assertIn("95%", out)

        code, data, err = self.run_json("--mock", "adjust", "volume", "5", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["value"], 19)
        self.assertEqual(data["text"], "19%")

    def test_adjust_errors(self):
        code, out, err = self.run_cli("--mock", "adjust", "color_preset", "1")
        self.assertEqual(code, 2)
        self.assertIn("not a continuous control", err)

        code, out, err = self.run_cli("--mock", "adjust", "input_source", "1")
        self.assertEqual(code, 3)
        self.assertIn("blocked", err)

    def test_adjust_bad_delta_is_usage_error(self):
        err = io.StringIO()
        with redirect_stdout(io.StringIO()), redirect_stderr(err):
            with self.assertRaises(SystemExit) as ctx:
                cli.main(["--mock", "adjust", "brightness", "abc"])
        self.assertEqual(ctx.exception.code, 2)

    def test_save(self):
        code, out, err = self.run_cli("--mock", "save")
        self.assertEqual(code, 0, err)
        self.assertIn("Save-settings request sent", out)
        code, data, err = self.run_json("--mock", "save", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data, {"ok": True, "saved": True})


class MetadataCommandTests(CliTestCase):
    def test_controls_text_and_json(self):
        code, out, err = self.run_cli("--mock", "controls")
        self.assertEqual(code, 0, err)
        self.assertIn("Brightness", out)
        self.assertIn("needs --force", out)
        self.assertIn("read-only", out)

        code, data, err = self.run_json("--mock", "controls", "--json")
        self.assertEqual(code, 0, err)
        rows = {row["key"]: row for row in data}
        self.assertEqual(rows["brightness"]["code"], "0x10")
        self.assertEqual(rows["brightness"]["status"], "safe")
        self.assertTrue(rows["brightness"]["writable"])
        self.assertTrue(rows["brightness"]["declared"])
        self.assertFalse(rows["volume"]["declared"])
        self.assertEqual(rows["volume"]["status"], "safe")
        self.assertEqual(rows["input_source"]["status"], "needs --force")
        self.assertTrue(rows["input_source"]["dangerous"])
        self.assertEqual(rows["power_mode"]["status"], "needs --force")
        self.assertEqual(rows["color_temp"]["status"], "read-only")
        self.assertFalse(rows["color_temp"]["writable"])
        self.assertIn({"value": 11, "label": "User 1"}, rows["color_preset"]["values"])
        self.assertIn({"value": 5, "label": "6500 K"}, rows["color_preset"]["values"])

    def test_caps_text_and_json(self):
        code, out, err = self.run_cli("--mock", "caps")
        self.assertEqual(code, 0, err)
        lines = out.splitlines()
        self.assertEqual(lines[0], MOCK_CAPABILITIES)
        self.assertIn("protocol=monitor type=LCD model=RTK mccs_ver=2.2", out)
        self.assertIn("cmds: 01 02 03 07 0C E3 F3", out)
        self.assertIn("vcp (28):", out)
        self.assertIn("0x14  Color preset                values: 01 02 04 05 06 08 0B", out)

        code, data, err = self.run_json("--mock", "caps", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["raw"], MOCK_CAPABILITIES)
        self.assertEqual(data["prot"], "monitor")
        self.assertEqual(data["type"], "LCD")
        self.assertEqual(data["model"], "RTK")
        self.assertEqual(data["mccs_ver"], "2.2")
        self.assertEqual(data["cmds"], ["01", "02", "03", "07", "0C", "E3", "F3"])
        self.assertEqual(len(data["vcp"]), 28)
        self.assertEqual(data["vcp"]["0x14"], [1, 2, 4, 5, 6, 8, 11])
        self.assertEqual(data["vcp"]["0x10"], None)
        self.assertEqual(data["extras"], {"mswhql": "1", "asset_eep": "40"})

    def test_probe_selected_and_summary(self):
        code, out, err = self.run_cli("--mock", "probe", "0x10", "0x74", "0xc0")
        self.assertEqual(code, 0, err)
        self.assertIn("0x10", out)
        self.assertIn("ok", out)
        self.assertIn("95 / 100", out)
        self.assertIn("unsupported", out)
        self.assertIn("error", out)
        self.assertIn("1 supported, 1 unsupported, 1 error(s)", out)

        code, data, err = self.run_json("--mock", "probe", "0x10", "0xc0", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(data), 2)
        self.assertTrue(data[0]["ok"])
        self.assertTrue(data[0]["supported"])
        self.assertEqual(data[0]["value"], 95)
        self.assertFalse(data[1]["ok"])
        self.assertIn("error", data[1])

    def test_probe_all_and_all_errors(self):
        code, out, err = self.run_cli("--mock", "probe")
        self.assertEqual(code, 0, err)
        self.assertIn("0x10", out)
        self.assertIn("supported,", out)

        code, out, err = self.run_cli("--mock", "probe", "0xc0")
        self.assertEqual(code, 1)
        self.assertIn("error", out)

        code, out, err = self.run_cli("--mock", "probe", "not-a-code")
        self.assertEqual(code, 2)
        self.assertIn("rikosd:", err)

    def test_watch_text(self):
        with mock.patch("rikosd.cli.time.sleep", return_value=None):
            code, out, err = self.run_cli(
                "--mock", "watch", "--interval", "0.01", "--count", "2", "--codes", "brightness", "volume"
            )
        self.assertEqual(code, 0, err)
        self.assertIn("Watching 2 control(s) on mock device", out)
        self.assertIn("Brightness", out)
        self.assertIn("95%", out)
        self.assertIn("Volume", out)
        self.assertIn("14%", out)
        self.assertNotIn("->", out)

        with mock.patch("rikosd.cli.time.sleep", return_value=None):
            code, out, err = self.run_cli("--mock", "watch", "--interval", "0.01", "--count", "1")
        self.assertEqual(code, 0, err)
        self.assertIn("Watching 4 control(s)", out)

    def test_watch_json(self):
        with mock.patch("rikosd.cli.time.sleep", return_value=None):
            code, out, err = self.run_cli(
                "--mock", "watch", "--interval", "0.01", "--count", "2", "--codes", "brightness", "volume", "--json"
            )
        self.assertEqual(code, 0, err)
        lines = [json.loads(line) for line in out.splitlines() if line.strip()]
        self.assertEqual(len(lines), 1)
        self.assertEqual(lines[0]["event"], "snapshot")
        self.assertEqual([r["code"] for r in lines[0]["readings"]], ["0x10", "0x62"])

    def test_watch_argument_errors(self):
        code, out, err = self.run_cli("--mock", "watch", "--interval", "0")
        self.assertEqual(code, 2)
        self.assertIn("--interval must be positive", err)

        # Invalid feature names are rejected before any I2C access.
        code, out, err = self.run_cli("--bus", "9999", "watch", "--codes", "nonsense")
        self.assertEqual(code, 2)
        self.assertIn("unknown feature", err)
        self.assertNotIn("/dev/i2c-9999", err)

    def test_buses(self):
        fake_buses = [
            BusInfo(8, "/dev/i2c-8", "NVIDIA i2c adapter 0 at 0:00.0"),
            BusInfo(9, "/dev/i2c-9", "NVIDIA i2c adapter 6 at 1:00.0"),
        ]
        with mock.patch("rikosd.cli.list_i2c_buses", return_value=fake_buses):
            with mock.patch("os.access", side_effect=lambda p, m: p == "/dev/i2c-9"):
                code, out, err = self.run_cli("buses")
                self.assertEqual(code, 0, err)
                self.assertIn("i2c-8", out)
                self.assertIn("no access", out)
                self.assertIn("i2c-9", out)
                self.assertIn("rw", out)
                self.assertIn("NVIDIA i2c adapter 6 at 1:00.0", out)
                code, data, err = self.run_json("buses", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data[0], {"bus": 8, "path": "/dev/i2c-8", "adapter": "NVIDIA i2c adapter 0 at 0:00.0", "accessible": False})
        self.assertTrue(data[1]["accessible"])
        with mock.patch("rikosd.cli.list_i2c_buses", return_value=[]):
            code, out, err = self.run_cli("buses")
        self.assertEqual(code, 0, err)
        self.assertIn("No I2C adapters found", out)


class Tier0CommandTests(CliTestCase):
    def test_timing_text_raw_and_json(self):
        code, out, err = self.run_cli("--mock", "timing", "--raw")
        self.assertEqual(code, 0, err)
        self.assertIn("67.50 kHz", out)
        self.assertIn("60.00 Hz", out)
        self.assertIn("H+ V+", out)
        self.assertIn("raw: 6e 06 4e", out)

        code, data, err = self.run_json("--mock", "timing", "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(data["h_freq_khz"], 67.5)
        self.assertEqual(data["v_freq_hz"], 60.0)
        self.assertEqual(data["h_sync"], "+")
        self.assertEqual(data["v_sync"], "+")

    def test_probe_all_only_supported_save_and_diff(self):
        snap = self.config_file.parent / "base.json"
        code, out, err = self.run_cli(
            "--mock", "probe", "--all", "--only-supported", "--save", str(snap)
        )
        self.assertEqual(code, 0, err)
        self.assertTrue(snap.exists())
        self.assertIn("0x10", out)
        self.assertNotIn("0x74", out)  # unsupported filtered out
        self.assertIn("saved to", out)

        # No diff against itself.
        code, out, err = self.run_cli("--mock", "probe", "--all", "--diff", str(snap))
        self.assertEqual(code, 0, err)
        self.assertIn("No differences", out)

        # Modify brightness in the saved baseline to simulate a button press.
        import json as _json

        payload = _json.loads(snap.read_text())
        for row in payload["results"]:
            if row["code"] == "0x10":
                row["value"] = 80
        snap.write_text(_json.dumps(payload))

        code, out, err = self.run_cli("--mock", "probe", "0x10", "0x12", "--diff", str(snap))
        self.assertEqual(code, 0, err)
        self.assertIn("0x10", out)
        self.assertIn("80 / 100 -> 95 / 100", out)
        self.assertNotIn("removed", out)

        code, data, err = self.run_json("--mock", "probe", "0x10", "--diff", str(snap), "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual([d["code"] for d in data["diffs"]], ["0x10"])
        self.assertEqual(data["diffs"][0]["change"], "changed")

        # Omitting --all and explicit codes defaults to the baseline's codes.
        code, data, err = self.run_json("--mock", "probe", "--diff", str(snap), "--json")
        self.assertEqual(code, 0, err)
        self.assertEqual(len(data["results"]), 256)
        self.assertEqual([d["code"] for d in data["diffs"]], ["0x10"])

        # Invalid option combinations.
        code, _out, err = self.run_cli("--mock", "probe", "--all", "0x10")
        self.assertEqual(code, 2)
        code, _out, err = self.run_cli("--mock", "probe", "--attempts", "0")
        self.assertEqual(code, 2)

    def test_watch_new_control(self):
        # First poll returns initial snapshot (brightness=95, 0x02=1); second changes brightness to 80 & 0x02=2.
        from rikosd.features import FEATURES_BY_CODE
        from rikosd.monitor import Reading

        snap1 = {
            0x10: Reading(FEATURES_BY_CODE[0x10], 0x10, True, 95, 100),
            0x02: Reading(FEATURES_BY_CODE[0x02], 0x02, True, 1, 2),
        }
        snap2 = {
            0x10: Reading(FEATURES_BY_CODE[0x10], 0x10, True, 80, 100),
            0x02: Reading(FEATURES_BY_CODE[0x02], 0x02, True, 2, 2),
        }
        with mock.patch("rikosd.cli.time.sleep", return_value=None):
            with mock.patch("rikosd.monitor.Monitor.snapshot", side_effect=[snap1, snap2]):
                code, out, err = self.run_cli(
                    "--mock", "watch", "--interval", "0.01", "--count", "1",
                    "--codes", "brightness", "--new-control",
                )
        self.assertEqual(code, 0, err)
        self.assertIn("95% -> 80%", out)
        self.assertIn("New control value(s) present", out)

    def test_profile_lifecycle(self):
        code, out, err = self.run_cli("--mock", "--config", str(self.config_file), "profile", "list")
        self.assertEqual(code, 0, err)
        self.assertIn("No profiles defined", out)

        code, out, err = self.run_cli(
            "--mock", "--config", str(self.config_file),
            "profile", "save", "desk", "--controls", "brightness", "volume", "color_preset",
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Saved profile 'desk'", out)

        code, data, err = self.run_json(
            "--mock", "--config", str(self.config_file), "profile", "list", "--json"
        )
        self.assertEqual(code, 0, err)
        self.assertEqual(data[0]["name"], "desk")
        self.assertEqual(data[0]["source"], "profiles.json")
        self.assertEqual(data[0]["values"], {"brightness": 95, "volume": 14, "color_preset": "User 1"})

        code, out, err = self.run_cli(
            "--mock", "--config", str(self.config_file), "profile", "show", "desk"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("brightness", out)
        self.assertIn("User 1", out)

        code, out, err = self.run_cli(
            "--mock", "--config", str(self.config_file), "profile", "apply", "desk"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Applied profile desk", out)

        # Safety check: config profile with input_source is blocked without --force.
        self.config_file.write_text('[profiles.risky]\ninput_source = "HDMI-2"\n')
        code, _out, err = self.run_cli(
            "--mock", "--config", str(self.config_file), "profile", "apply", "risky"
        )
        self.assertEqual(code, 3)

        code, out, err = self.run_cli(
            "--mock", "--config", str(self.config_file), "profile", "delete", "desk"
        )
        self.assertEqual(code, 0, err)
        self.assertIn("Deleted profile 'desk'", out)

        code, _out, err = self.run_cli(
            "--mock", "--config", str(self.config_file), "profile", "delete", "desk"
        )
        self.assertEqual(code, 1)


class GuiCommandTests(CliTestCase):
    @unittest.skipUnless(HAS_GUI, "GTK4/libadwaita not available")
    def test_gui_forwards_options(self):
        self.config_file.write_text('[device]\nbus = 7\n')
        with mock.patch("rikosd.gui.run", return_value=7) as run:
            code, out, err = self.run_cli(
                "--mock", "--bus", "9", "--debug", "--config", str(self.config_file), "gui"
            )
        self.assertEqual(code, 7)
        self.assertEqual(out, "")
        self.assertEqual(err, "")
        run.assert_called_once()
        kwargs = run.call_args.kwargs
        self.assertEqual(kwargs["bus"], 9)
        self.assertTrue(kwargs["mock"])
        self.assertTrue(kwargs["debug"])
        self.assertEqual(kwargs["config"]["device"]["bus"], 7)
        self.assertEqual(kwargs["config_path"], str(self.config_file))


if __name__ == "__main__":
    unittest.main()
