"""Unit tests for rikosd.bootanim and rikosd.firmware (no hardware required)."""

from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from rikosd import bootanim, firmware


class TestBootAnim(unittest.TestCase):
    def test_glider_terminal_pulse_builds(self) -> None:
        if not bootanim.has_pillow():
            self.skipTest("Pillow not installed")
        for style in ("glider", "terminal", "pulse"):
            cfg = bootanim.BootAnimConfig(
                style=style,
                theme="linear",
                title="Test 15.6",
                badge1=">DEV",
                badge2="RTK::1920",
                status="ready",
                hold_ms=500,
            )
            b = bootanim.build_bootanim(cfg)
            self.assertGreaterEqual(b.frame_count, 5)
            self.assertLessEqual(b.total_vlc_bytes, bootanim.B5_BUDGET)
            self.assertLessEqual(len(b.b0_code), 256)
            self.assertEqual(len(b.b5_mem), 0x5000)
            self.assertEqual(len(b.palette_bytes), 48)
            self.assertTrue(b.gif_bytes.startswith(b"GIF8"))
            self.assertEqual(len(b.preview_frames_png), b.frame_count)

    def test_package_sectors_synthetic_backup(self) -> None:
        if not bootanim.has_pillow():
            self.skipTest("Pillow not installed")
        cfg = bootanim.BootAnimConfig(style="pulse", theme="matrix", hold_ms=400)
        b = bootanim.build_bootanim(cfg)
        bak = bytes(b"\xFF" * 524288)
        with tempfile.TemporaryDirectory() as tmp:
            out = Path(tmp) / "build"
            written = bootanim.package_bootanim_sectors(b, bak, out)
            self.assertIn(0x0D000, written)
            self.assertIn(0x0F000, written)
            self.assertIn(0x54000, written)
            self.assertIn(0x5B000, written)
            s0d = (out / "sectors" / "sector_0d000_new.bin").read_bytes()
            self.assertEqual(s0d[0x89E:0x8A1], bytes([0x02, 0xFF, 0x00]))
            # Verify mock flash dry-run succeeds cleanly
            res = firmware.flash_sector_dir(9, out / "sectors", dry_run=True, mock=True)
            self.assertTrue(res["ok"])


class TestFirmwareBackend(unittest.TestCase):
    def test_mock_isp_and_manifest(self) -> None:
        st = firmware.probe_isp(9, mock=True)
        self.assertTrue(st.mock)
        self.assertEqual(st.jedec, "85 60 13")
        self.assertEqual(st.sr1, 0xFC)
        m = firmware.load_manifest()
        ids = {f["id"] for f in m["features"]}
        self.assertIn("fix_7e", ids)
        self.assertIn("osd_palette_linear", ids)
        self.assertIn("no_signal_black", ids)


if __name__ == "__main__":
    unittest.main()
