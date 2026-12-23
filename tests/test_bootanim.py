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

    def test_no_signal_packaging_and_helper_emulation(self) -> None:
        import sys
        from pathlib import Path as _P

        fw_dir = str(_P(__file__).resolve().parent.parent / "tools" / "firmware")
        if fw_dir not in sys.path:
            sys.path.insert(0, fw_dir)
        import emu8051  # type: ignore

        # Verify NOSIG_PAL_HELPER selects Palette 0 ONLY for popup IDs {0, 1, 2, 8}.
        helper = firmware.NOSIG_PAL_HELPER
        base = firmware.NOSIG_PAL_HELPER_ADDR
        for pid in range(0x10):
            called: list[int] = []

            class _Sim(emu8051.CPU):
                def run(self, entry, max_steps=1000):
                    pc = entry
                    self.push(0xFF)
                    self.push(0xFF)
                    while pc != 0xFFFF:
                        if pc == 0xDBB4:
                            called.append(0xDBB4)
                            hi = self.pop()
                            lo = self.pop()
                            pc = (hi << 8) | lo
                            continue
                        if pc == 0x0BE0:
                            called.append(0x0BE000 | self.R(7))
                            hi = self.pop()
                            lo = self.pop()
                            pc = (hi << 8) | lo
                            continue
                        idx = pc - base
                        op = helper[idx]
                        b1 = helper[idx + 1] if idx + 1 < len(helper) else 0
                        b2 = helper[idx + 2] if idx + 2 < len(helper) else 0
                        rel = lambda b: b - 256 if b > 127 else b
                        if op == 0x12:
                            r = pc + 3
                            self.push(r & 0xFF)
                            self.push(r >> 8)
                            pc = (b1 << 8) | b2
                        elif op == 0x90:
                            self.dptr = (b1 << 8) | b2
                            pc += 3
                        elif op == 0xE0:
                            self.A = self.x.get(self.dptr, 0)
                            pc += 1
                        elif op == 0xB4:
                            self.cy = 1 if self.A < b1 else 0
                            pc += 3 + (rel(b2) if self.A != b1 else 0)
                        elif op == 0x80:
                            pc += 2 + rel(b1)
                        elif op == 0x40:
                            pc += 2 + (rel(b1) if self.cy else 0)
                        elif op == 0x7F:
                            self.setR(7, b1)
                            pc += 2
                        elif op == 0x02:
                            pc = (b1 << 8) | b2
                        elif op == 0x22:
                            hi = self.pop()
                            lo = self.pop()
                            pc = (hi << 8) | lo
                        else:
                            raise AssertionError(f"unexpected op {op:02X} at {pc:04X}")

            _Sim(b"", 0, {0xE331: pid}).run(base)
            if pid in (0, 1, 2, 8):
                self.assertEqual(called, [0xDBB4, 0x0BE000], f"pid={pid}")
            else:
                self.assertEqual(called, [0xDBB4], f"pid={pid}")

        # Verify packaging writes exact RGB to 4:FF00, hooks 4:A121, writes ONLY Palette 0
        # (leaves Palette 1 untouched), and preserves 0:FF00..0:FFD2!
        bak = bytearray(b"\xAA" * firmware.EXPECTED_SIZE)
        bak[0x54090:0x540C0] = bytes(range(48))  # sentinel Palette 1
        bak[0x0FF00:0x0FFD3] = b"\x55" * 0xD3    # sentinel bootanim caller
        cfg = firmware.NoSignalConfig(
            screen_rgb=(0x12, 0x34, 0x56),
            osd_override=True,
            osd_bg_rgb=(0x00, 0x00, 0x00),
            osd_fg_rgb=(0xFF, 0xFF, 0xFF),
        )
        with tempfile.TemporaryDirectory() as tmp:
            out = _P(tmp) / "ns"
            written = firmware.package_no_signal_sectors(cfg, bytes(bak), out)
            self.assertEqual(written, [0x0D000, 0x0F000, 0x4A000, 0x4F000, 0x54000])
            s4f = (out / "sectors" / "sector_4f000_new.bin").read_bytes()
            self.assertEqual(s4f[0xF00:0xF06], bytes([0x7F, 0x12, 0x7D, 0x34, 0x7B, 0x56]))
            s4a = (out / "sectors" / "sector_4a000_new.bin").read_bytes()
            self.assertEqual(s4a[0x121:0x126], bytes([0x02, 0xFF, 0x00, 0x00, 0x00]))
            s0f = (out / "sectors" / "sector_0f000_new.bin").read_bytes()
            self.assertEqual(s0f[0xF00:0xFD3], b"\x55" * 0xD3)
            self.assertEqual(s0f[0xFD3 : 0xFD3 + len(helper)], helper)
            s54 = (out / "sectors" / "sector_54000_new.bin").read_bytes()
            self.assertEqual(s54[0x090:0x0C0], bytes(range(48)))
            self.assertEqual(s54[0x060:0x063], bytes([0, 0, 0]))
            self.assertEqual(s54[0x063:0x066], bytes([255, 255, 255]))
            self.assertEqual(s54[0x06C:0x06F], bytes([0, 0, 0]))  # index 4 = black
            self.assertEqual(s54[0x072:0x075], bytes([0, 0, 0]))  # index 6 = black

        # Also verify bootanim preserves 0:FFD3..0:FFFF and Palette 0!
        if bootanim.has_pillow():
            b = bootanim.build_bootanim(bootanim.BootAnimConfig(style="pulse", theme="linear", hold_ms=400))
            bak2 = bytearray(bak)
            bak2[0x0FFD3:0x0FFEA] = helper
            bak2[0x54060:0x54090] = firmware.build_no_signal_palette()
            with tempfile.TemporaryDirectory() as tmp:
                out2 = _P(tmp) / "ba"
                bootanim.package_bootanim_sectors(b, bytes(bak2), out2)
                s0f2 = (out2 / "sectors" / "sector_0f000_new.bin").read_bytes()
                self.assertEqual(s0f2[0xFD3:0xFEA], helper)
                s542 = (out2 / "sectors" / "sector_54000_new.bin").read_bytes()
                self.assertEqual(s542[0x060:0x090], firmware.build_no_signal_palette())


if __name__ == "__main__":
    unittest.main()
