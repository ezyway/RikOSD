"""Offline unit tests for tools/firmware/ (zero hardware or firmware dumps needed)."""

from __future__ import annotations

import hashlib
import json
import sys
import tempfile
import unittest
from pathlib import Path

FW_DIR = Path(__file__).resolve().parent.parent / "tools" / "firmware"
if str(FW_DIR) not in sys.path:
    sys.path.insert(0, str(FW_DIR))

import asm8051  # noqa: E402
import dis8051  # noqa: E402
import emu8051  # noqa: E402
import rtd_dump_inspect  # noqa: E402
import rtd_isp_read  # noqa: E402
import rtd_isp_write  # noqa: E402
import rtd_osd_vlc  # noqa: E402
import rtd_patcher  # noqa: E402


class _FakeBus:
    def __init__(self, regs: dict[int, int] | None = None) -> None:
        self.regs = dict(regs or {})
        self.writes: list[tuple[int, tuple[int, ...]]] = []

    def w(self, sub: int, *vals: int, retries: int = 5) -> bytes:
        del retries
        self.writes.append((sub, vals))
        if vals:
            self.regs[sub] = vals[0]
        return b""

    def r(self, sub: int, n: int = 1, retries: int = 5) -> bytes:
        del retries
        if sub == 0x60:
            return bytes([self.regs.get(0x60, 0) & ~1])
        return bytes([self.regs.get(sub, 0)] * n)


class Test8051Toolkit(unittest.TestCase):
    def test_assemble_disassemble_and_emulate(self) -> None:
        src = """
            MOV DPTR, #0xE4A1
            MOV A, #0x88
            MOVX @DPTR, A
            RET
        """
        code, labels, listing = asm8051.assemble(src, 0x5208)
        self.assertEqual(labels, {})
        self.assertGreaterEqual(len(listing), 4)
        self.assertEqual(code, bytes.fromhex("90 e4 a1 74 88 f0 22"))

        dis = dis8051.dis(code, 0, 4)
        self.assertIn("MOV DPTR,#E4A1h", dis[0])
        self.assertIn("MOV A,#88h", dis[1])
        self.assertIn("MOVX @DPTR,A", dis[2])
        self.assertIn("RET", dis[3])

        cpu = emu8051.CPU(code, 0x5208, {0xE4A1: 0x89})
        cpu.run(0x5208)
        self.assertEqual(cpu.x[0xE4A1], 0x88)


class TestVlcCodec(unittest.TestCase):
    def test_roundtrip_exact(self) -> None:
        raw = bytes((i * 37 + 13) & 0xFF for i in range(27 * 4))
        encoded = rtd_osd_vlc.encode_vlc(raw)
        decoded, total, ended = rtd_osd_vlc.decode_vlc(encoded)
        self.assertTrue(ended)
        self.assertEqual(total, len(encoded))
        self.assertEqual(decoded, raw)

    def test_rejects_truncated_stream(self) -> None:
        raw = b"\x00" * 27
        encoded = rtd_osd_vlc.encode_vlc(raw)
        with self.assertRaises(ValueError):
            rtd_osd_vlc.decode_vlc(encoded[:-1])


class TestDumpInspect(unittest.TestCase):
    def test_inspect_synthetic_512k_image(self) -> None:
        img = bytearray(b"\xFF" * 0x80000)
        img[0:3] = bytes.fromhex("02 1d 9b")
        # Mirror common bank marker into Bank 1
        img[0x10000:0x10200] = img[0:0x200]
        # Synthetic EDID base block at 0x22000 (RTK 0x1920, valid checksum)
        edid = bytearray(128)
        edid[0:8] = b"\x00\xff\xff\xff\xff\xff\xff\x00"
        # 'R'=18, 'T'=20, 'K'=11 -> (18<<10)|(20<<5)|11 = 0x4A8B
        edid[8:10] = bytes([0x4A, 0x8B])
        edid[10:12] = (0x1920).to_bytes(2, "little")
        edid[18:20] = bytes([1, 3])
        edid[127] = (-sum(edid[:127])) & 0xFF
        img[0x22000:0x22080] = edid
        # Synthetic caps string
        caps = b"(prot(monitor)model(RTK)mccs_ver(2.2))\x00"
        img[0x33522 : 0x33522 + len(caps)] = caps
        # One FlashDB record in Bank 7
        img[0x7B000:0x7B010] = bytes([0x04]) + b"\x00" * 15

        info = rtd_dump_inspect.inspect_image(bytes(img))
        self.assertEqual(info["size"], 0x80000)
        self.assertEqual(len(info["banks"]), 8)
        self.assertEqual(info["banks"][6]["ff_percent"], 100.0)
        self.assertEqual(info["edids"][0]["mfg"], "RTK")
        self.assertEqual(info["edids"][0]["product"], "0x1920")
        self.assertTrue(info["edids"][0]["cs0_ok"])
        self.assertEqual(info["caps"][0]["offset"], "0x33522")
        self.assertEqual(info["flashdb"]["records"], 1)


class TestPatcher(unittest.TestCase):
    def test_check_and_build_sectors(self) -> None:
        base = bytearray(b"\xFF" * 0x2000)
        base[0x1208] = 0x89
        old_sha = hashlib.sha256(bytes([0x89])).hexdigest()
        manifest = {
            "board": "Synthetic test board",
            "image_size": 0x2000,
            "all_features_sha256": "",
            "group_order": ["fix_7e"],
            "groups": {
                "fix_7e": [
                    {
                        "offset": 0x1208,
                        "length": 1,
                        "new": "88",
                        "sha256_old": old_sha,
                    }
                ]
            },
            "features": [
                {
                    "id": "fix_7e",
                    "default": True,
                    "requires": [],
                    "groups": ["fix_7e"],
                    "description": "Fix 0x7E length typo",
                }
            ],
        }
        with tempfile.TemporaryDirectory() as tmp:
            tpath = Path(tmp)
            backup = tpath / "backup.bin"
            backup.write_bytes(base)
            outdir = tpath / "out"
            self.assertTrue(rtd_patcher.cmd_check(manifest, backup))
            rtd_patcher.cmd_build(manifest, backup, outdir, set(), set())
            self.assertTrue((outdir / "patched.bin").is_file())
            self.assertEqual((outdir / "patched.bin").read_bytes()[0x1208], 0x88)
            self.assertTrue((outdir / "sectors" / "sector_01000_new.bin").is_file())
            self.assertTrue((outdir / "sectors" / "sector_01000_orig.bin").is_file())

            # Refuses non-empty sectors dir to preserve revert pairs
            with self.assertRaises(SystemExit):
                rtd_patcher.cmd_build(manifest, backup, outdir, set(), set())

            # Refuses wrong original bytes
            bad = bytearray(base)
            bad[0x1208] = 0x77
            backup.write_bytes(bad)
            self.assertFalse(rtd_patcher.cmd_check(manifest, backup))


class TestIspSafety(unittest.TestCase):
    def test_enter_and_resume_never_writes_6f_zero(self) -> None:
        bus = _FakeBus({0x6F: 0x00})
        val = rtd_isp_read.enter_isp(bus)
        self.assertEqual(val & 0x80, 0x80)
        rtd_isp_read.resume(bus)
        self.assertIn((0xEE, (0x02,)), bus.writes)
        self.assertNotIn((0x6F, (0x00,)), bus.writes)

    def test_common_read_jedec_encoding(self) -> None:
        bus = _FakeBus({0x67: 0x85, 0x68: 0x60, 0x69: 0x13})
        self.assertEqual(rtd_isp_read.jedec(bus), bytes([0x85, 0x60, 0x13]))

    def test_write_refuses_without_wp_gpio(self) -> None:
        parser = rtd_isp_write.build_parser()
        args = parser.parse_args(["--write", "unprotect-test"])
        with self.assertRaises(SystemExit) as ctx:
            rtd_isp_write.check_write_safety(args)
        self.assertIn("WP# GPIO pin is not hardcoded", str(ctx.exception))

        args_both = parser.parse_args(["--write", "--wp-gpio", "0xFE02", "--no-wp-gpio", "unprotect-test"])
        with self.assertRaises(SystemExit):
            rtd_isp_write.check_write_safety(args_both)

        args_ok = parser.parse_args(["--write", "--wp-gpio", "0xFE02", "unprotect-test"])
        self.assertEqual(rtd_isp_write.check_write_safety(args_ok), 0xFE02)

    def test_sector_helpers_and_dry_run(self) -> None:
        orig = b"\xFF" * 4096
        new = b"\x12" + b"\xFF" * 4095
        self.assertTrue(rtd_isp_write.fills_only(new, orig))
        self.assertEqual(rtd_isp_write.sector_state(orig, new, orig), "orig")
        self.assertEqual(rtd_isp_write.sector_state(new, new, orig), "new")
        partial = b"\x12" + b"\xFF" * 4095
        self.assertEqual(rtd_isp_write.sector_state(partial, b"\x12\x34" + b"\xFF" * 4094, orig), "interrupted")
        self.assertEqual(rtd_isp_write.sector_state(b"\x99" * 4096, new, orig), "other")

        with tempfile.TemporaryDirectory() as tmp:
            p_new = Path(tmp) / "new.bin"
            p_orig = Path(tmp) / "orig.bin"
            p_new.write_bytes(new)
            p_orig.write_bytes(orig)
            # Dry-run without --write must exit 0 without opening /dev/i2c-*
            rc = rtd_isp_write.main(["patch", "0x60000", str(p_new), str(p_orig)])
            self.assertEqual(rc, 0)


if __name__ == "__main__":
    unittest.main()
