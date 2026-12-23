import tempfile
import unittest
from pathlib import Path
from unittest import mock

from rikosd import display as D
from rikosd.errors import MonitorNotFoundError, PermissionDeniedError, TransportError
from rikosd.mock import MockTransport

CAPTURE = Path(__file__).resolve().parents[1] / "captures" / "edid-RTK-0x1920.bin"
class BusHelperTests(unittest.TestCase):
    def test_bus_info_reads_sysfs(self):
        real = Path.read_text
        with mock.patch.object(
            Path,
            "read_text",
            new=lambda self, *a, **k: "NVIDIA i2c adapter 6 at 1:00.0\n",
        ):
            info = D.bus_info(9)
        self.assertEqual(info.bus, 9)
        self.assertEqual(info.path, "/dev/i2c-9")
        self.assertEqual(info.adapter, "NVIDIA i2c adapter 6 at 1:00.0")
        # Missing sysfs file yields empty adapter, not an exception.
        with mock.patch.object(Path, "read_text", new=lambda self, *a, **k: (_ for _ in ()).throw(OSError())):
            info = D.bus_info(9)
        self.assertEqual(info.adapter, "")
        self.assertIs(Path.read_text, real)

    def test_list_i2c_buses(self):
        names = {
            "/sys/class/i2c-dev/i2c-9/name": "NVIDIA i2c adapter 6 at 1:00.0\n",
            "/sys/class/i2c-dev/i2c-8/name": "NVIDIA i2c adapter 0 at 0:00.0\n",
            "/sys/class/i2c-dev/i2c-0/name": "SMBus I801 adapter\n",
            "/sys/class/i2c-dev/bad/name": "ignored",
        }
        glob_paths = [
            "/sys/class/i2c-dev/i2c-9/name",
            "/sys/class/i2c-dev/i2c-0/name",
            "/sys/class/i2c-dev/i2c-8/name",
            "/sys/class/i2c-dev/bad/name",
        ]
        with mock.patch("rikosd.display.glob.glob", return_value=glob_paths):
            with mock.patch.object(
                Path, "read_text", new=lambda self, *a, **k: names[str(self)]
            ):
                with mock.patch(
                    "rikosd.display.os.path.exists",
                    side_effect=lambda p: p != "/dev/i2c-0",
                ):
                    buses = D.list_i2c_buses()
        self.assertEqual([b.bus for b in buses], [8, 9])
        self.assertEqual(buses[1].path, "/dev/i2c-9")
        self.assertEqual(buses[1].adapter, "NVIDIA i2c adapter 6 at 1:00.0")

    def test_probe_bus_realtek_and_unsupported(self):
        bus = D.BusInfo(9, "/dev/i2c-9", "nvidia")
        transport = MockTransport(state={0xC8: (0, 9)})
        with mock.patch("rikosd.display.I2CTransport", return_value=transport):
            self.assertEqual(D.probe_bus(bus), (True, 9))
        self.assertTrue(transport.closed)

        transport = MockTransport(state={})
        with mock.patch("rikosd.display.I2CTransport", return_value=transport):
            self.assertEqual(D.probe_bus(bus), (False, None))

    def test_probe_bus_errors(self):
        bus = D.BusInfo(8, "/dev/i2c-8", "nvidia")

        class SilentTransport:
            def write(self, data):
                pass

            def read(self, length):
                return bytes(length)

            def close(self):
                pass

        with mock.patch("rikosd.display.I2CTransport", return_value=SilentTransport()):
            self.assertEqual(D.probe_bus(bus, timeout_attempts=1), (False, None))

        with mock.patch(
            "rikosd.display.I2CTransport",
            side_effect=TransportError("Cannot open /dev/i2c-8: no such device", 19),
        ):
            self.assertEqual(D.probe_bus(bus), (False, None))

        with mock.patch(
            "rikosd.display.I2CTransport",
            side_effect=PermissionDeniedError("denied", 13),
        ):
            with self.assertRaises(PermissionDeniedError):
                D.probe_bus(bus)


class DetectBusTests(unittest.TestCase):
    candidates = [
        D.BusInfo(1, "/dev/i2c-1", "i915 gmbus"),
        D.BusInfo(8, "/dev/i2c-8", "nvidia"),
        D.BusInfo(9, "/dev/i2c-9", "nvidia"),
    ]

    def test_preferred_existing_and_missing(self):
        with mock.patch("rikosd.display.os.path.exists", return_value=True):
            with mock.patch("rikosd.display.bus_info", return_value=D.BusInfo(9, "/dev/i2c-9", "adapter")):
                self.assertEqual(D.detect_bus(9).bus, 9)
        with mock.patch("rikosd.display.os.path.exists", return_value=False):
            with self.assertRaises(MonitorNotFoundError):
                D.detect_bus(42)

    def test_no_candidates(self):
        with mock.patch("rikosd.display._candidate_buses", return_value=[]):
            with self.assertRaises(MonitorNotFoundError):
                D.detect_bus(None)

    def test_prefers_realtek_over_earlier_generic_display(self):
        calls = []

        def probe(bus, timeout_attempts=1):
            calls.append(bus.bus)
            return {1: (True, 0x05), 8: (True, 0x09), 9: (True, 0x09)}[bus.bus]

        with mock.patch("rikosd.display._candidate_buses", return_value=list(self.candidates)):
            with mock.patch("rikosd.display.probe_bus", side_effect=probe):
                result = D.detect_bus(None)
        self.assertEqual(result.bus, 8)
        self.assertEqual(calls, [1, 8])

    def test_fallback_to_generic_display(self):
        def probe(bus, timeout_attempts=1):
            return (bus.bus == 1, 0x05 if bus.bus == 1 else None)

        with mock.patch("rikosd.display._candidate_buses", return_value=list(self.candidates)):
            with mock.patch("rikosd.display.probe_bus", side_effect=probe):
                self.assertEqual(D.detect_bus(None).bus, 1)

    def test_all_permission_denied_raises_with_hint(self):
        def deny(bus, timeout_attempts=1):
            raise PermissionDeniedError(
                f"Cannot access /dev/i2c-{bus.bus}: permission denied.\nGrant access...", 13
            )

        with mock.patch("rikosd.display._candidate_buses", return_value=list(self.candidates)):
            with mock.patch("rikosd.display.probe_bus", side_effect=deny):
                with self.assertRaises(PermissionDeniedError) as ctx:
                    D.detect_bus(None)
        self.assertIn("i2c-1", str(ctx.exception))
        self.assertIn("permission denied", str(ctx.exception))

    def test_no_display_responds(self):
        with mock.patch("rikosd.display._candidate_buses", return_value=list(self.candidates)):
            with mock.patch("rikosd.display.probe_bus", return_value=(False, None)):
                with self.assertRaises(MonitorNotFoundError) as ctx:
                    D.detect_bus(None)
        msg = str(ctx.exception)
        self.assertIn("No DDC/CI display responded", msg)
        self.assertIn("i2c-1", msg)


class EdidDiscoveryTests(unittest.TestCase):
    def test_mock_edid_uses_capture(self):
        path, info = D.find_edid_for_mode(mock=True)
        self.assertEqual(path, str(CAPTURE))
        self.assertIsNotNone(info)
        self.assertTrue(info.valid)
        self.assertEqual(info.source, "captured EDID")
        self.assertEqual(info.manufacturer_id, "RTK")
        self.assertEqual(info.product_code, 0x1920)

    def test_sysfs_edid_ranking_and_invalid_files(self):
        capture = CAPTURE.read_bytes()
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            # Generic product code (not the RTK 0x1920) under an HDMI connector.
            generic = bytearray(capture)
            generic[10] = 0x21
            generic[11] = 0x19
            generic[127] = (0x100 - (sum(generic[:127]) % 256)) % 256
            (root / "card0-HDMI-A-1").mkdir()
            (root / "card0-HDMI-A-1" / "edid").write_bytes(bytes(generic))
            # A second RTK monitor on eDP (lower priority than HDMI).
            (root / "card0-eDP-1").mkdir()
            (root / "card0-eDP-1" / "edid").write_bytes(capture)
            # Invalid EDID file.
            (root / "card0-DP-1").mkdir()
            (root / "card0-DP-1" / "edid").write_bytes(b"\x00" * 128)

            paths = [
                str(root / "card0-HDMI-A-1" / "edid"),
                str(root / "card0-eDP-1" / "edid"),
                str(root / "card0-DP-1" / "edid"),
            ]
            with mock.patch("rikosd.display.glob.glob", return_value=paths):
                found_path, info = D.find_sysfs_edid()
        self.assertIsNotNone(info)
        self.assertTrue(info.valid)
        self.assertEqual(info.product_code, 0x1920)
        self.assertEqual(Path(found_path).parent.name, "card0-eDP-1")

    def test_no_valid_sysfs_edid(self):
        with mock.patch("rikosd.display.glob.glob", return_value=[]):
            self.assertEqual(D.find_sysfs_edid(), (None, None))


if __name__ == "__main__":
    unittest.main()
