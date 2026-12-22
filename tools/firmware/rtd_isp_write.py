#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Adapted from patapovich/pcb800869-rtd2556vd (tools/rtd_isp_write.py) — see LICENSE-pcb800869-MIT
"""Guarded 4 KiB sector writer for Realtek RTD SPI flash over DDC ISP (I2C 0x4A).

Safety adaptations for Riitek RTK 0x1920 (Puya P25Q40-class, 512 KiB):
- Default expected JEDEC ID is `85 60 13` (override explicitly with `--jedec`).
- Every mutating command (`unprotect-test`, `patch`, `patch-set`) is DRY-RUN
  unless `--write` is passed.
- Does NOT assume a hardcoded WP# GPIO pin: mutating runs require either
  `--wp-gpio 0xFExx` (once confirmed from Bank 1 disassembly) or
  `--no-wp-gpio` (only if WP# is tied high on the board).
- Does NOT send opcode `0x35` (RDSR2) unless `--sr2` is explicitly passed
  (some SPI chips interpret `0x35` as enter-quad-I/O and go dark).
- Uses `rtd_isp_read.Bus` (20 ms NVIDIA RM yield + RikOSD bus lock) and exits
  via `0xEE <- 0x02` (never `0x6F <- 0x00`).
- Verifies `ORIG` before erasing, checks blank after erase, verifies read-back,
  rolls back written sectors on failure, and restores `SR1` (and WP# if used).
"""

from __future__ import annotations

import argparse
import hashlib
import os
import re
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent))
import rtd_isp_read as isp

SECTOR = 0x1000
PAGE = 0x100
DEFAULT_JEDEC = "856013"  # Puya P25Q40-class (512 KiB)


def cmd(bus: isp.Bus, en: int, op: int, data: tuple[int, ...] = ()) -> None:
    """Common SPI instruction: FF60=en, FF61=op, FF64..=data, go, poll bit 0."""
    bus.w(0x60, en)
    bus.w(0x61, op)
    for i, val in enumerate(data):
        bus.w(0x64 + i, val)
    bus.w(0x60, en | 1)
    for _ in range(500):
        if not (bus.r(0x60)[0] & 1):
            return
        time.sleep(0.001)
    raise RuntimeError(f"common instruction 0x{op:02X} did not finish")


def sreg_read(bus: isp.Bus, reg: int) -> int:
    bus.w(0xF4, reg)
    return bus.r(0xF5)[0]


def sreg_write(bus: isp.Bus, reg: int, val: int) -> None:
    bus.w(0xF4, reg)
    bus.w(0xF5, val)


def wp_get(bus: isp.Bus, wp_addr: int) -> int:
    hi, lo = (wp_addr >> 8) & 0xFF, wp_addr & 0xFF
    page = sreg_read(bus, 0x9F)
    sreg_write(bus, 0x9F, hi)
    val = sreg_read(bus, lo)
    sreg_write(bus, 0x9F, page)
    return val


def wp_set(bus: isp.Bus, wp_addr: int, val: int) -> None:
    hi, lo = (wp_addr >> 8) & 0xFF, wp_addr & 0xFF
    page = sreg_read(bus, 0x9F)
    sreg_write(bus, 0x9F, hi)
    sreg_write(bus, lo, val)
    sreg_write(bus, 0x9F, page)


def rdsr(bus: isp.Bus, op: int = 0x05) -> int:
    cmd(bus, 0x42, op)
    return bus.r(0x67)[0]


def wait_wip(bus: isp.Bus, timeout: float = 3.0) -> None:
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if not (rdsr(bus) & 1):
            return
        time.sleep(0.005)
    raise RuntimeError("flash busy (WIP) timeout")


def wrsr(bus: isp.Bus, sr1: int, sr2: int | None = None) -> None:
    if sr2 is None:
        cmd(bus, 0x68, 0x01, (sr1,))  # type=3 (write w/ WREN), nw=1 -> 0x68
    else:
        cmd(bus, 0x70, 0x01, (sr1, sr2))  # type=3, nw=2 -> 0x70
    wait_wip(bus)


def erase_sector(bus: isp.Bus, addr: int) -> None:
    cmd(bus, 0x20, 0x06)  # WREN
    bus.w(0x64, (addr >> 16) & 0xFF)
    bus.w(0x65, (addr >> 8) & 0xFF)
    bus.w(0x66, 0x00)
    bus.w(0x60, 0xB8)
    bus.w(0x61, 0x20)
    bus.w(0x60, 0xB9)
    for _ in range(500):
        if not (bus.r(0x60)[0] & 1):
            break
        time.sleep(0.001)
    else:
        raise RuntimeError("sector erase command did not finish")
    wait_wip(bus)


def program_page(bus: isp.Bus, addr: int, page: bytes, *, byte_mode: bool = False) -> None:
    bus.w(0x62, 0x06)
    bus.w(0x6D, 0x02)
    bus.w(0x71, 0xFF)
    bus.w(0x66, 0x00)
    bus.w(0x64, (addr >> 16) & 0xFF)
    bus.w(0x65, (addr >> 8) & 0xFF)
    for _ in range(500):
        if bus.r(0x6F)[0] & 0x10:
            break
        time.sleep(0.001)
    else:
        raise RuntimeError("page buffer not ready (0x6F bit 4)")
    if byte_mode:
        for b in page:
            bus.w(0x70, b)
    else:
        bus.xfer(isp.ISP_ADDR, [0x70, *page])
    bus.w(0x6F, bus.r(0x6F)[0] | 0x20)
    for _ in range(500):
        if not (bus.r(0x6F)[0] & 0x20):
            break
        time.sleep(0.001)
    else:
        raise RuntimeError("page program did not finish (0x6F bit 5)")
    wait_wip(bus)


def write_sector(bus: isp.Bus, addr: int, data: bytes, *, byte_mode: bool = False) -> bytes:
    erase_sector(bus, addr)
    if isp.read_range(bus, addr, SECTOR) != b"\xFF" * SECTOR:
        raise RuntimeError("sector not blank after erase")
    for off in range(0, SECTOR, PAGE):
        page = data[off : off + PAGE]
        if page != b"\xFF" * PAGE:
            program_page(bus, addr + off, page, byte_mode=byte_mode)
    return isp.read_range(bus, addr, SECTOR)


def interrupted(cur: bytes, data: bytes) -> bool:
    return all(c == 0xFF or c == d for c, d in zip(cur, data))


def sector_state(cur: bytes, new: bytes, orig: bytes) -> str:
    if cur == new:
        return "new"
    if cur == orig:
        return "orig"
    if interrupted(cur, new) or interrupted(cur, orig):
        return "interrupted"
    return "other"


def fills_only(new: bytes, orig: bytes) -> bool:
    return all(o == 0xFF for n, o in zip(new, orig) if n != o)


def validate_pairs(args: argparse.Namespace) -> list[tuple[int, bytes, bytes]]:
    if args.cmd == "patch":
        addr = int(args.args[0], 0)
        new = Path(args.args[1]).read_bytes()
        orig = Path(args.args[2]).read_bytes()
        if addr % SECTOR or len(new) != SECTOR or len(orig) != SECTOR:
            raise SystemExit("sector address must be 4 KiB aligned and both files exactly 4096 bytes")
        return [(addr, new, orig)]
    if args.cmd == "patch-set":
        directory = Path(args.args[0])
        pairs: list[tuple[int, bytes, bytes]] = []
        for entry in sorted(os.listdir(directory)):
            m = re.match(r"sector_([0-9a-fA-F]+)_new\.bin$", entry)
            if not m:
                continue
            addr = int(m.group(1), 16)
            orig_path = directory / f"sector_{m.group(1)}_orig.bin"
            if not orig_path.exists():
                raise SystemExit(f"{entry} has no matching {orig_path.name}")
            new = (directory / entry).read_bytes()
            orig = orig_path.read_bytes()
            if addr % SECTOR or len(new) != SECTOR or len(orig) != SECTOR:
                raise SystemExit(f"{entry}: must be 4 KiB aligned and both files exactly 4096 bytes")
            pairs.append((addr, orig, new) if args.revert else (addr, new, orig))
        if not pairs:
            raise SystemExit(f"no sector_XXXXX_new.bin / _orig.bin pairs in {directory}")
        pairs.sort(key=lambda x: (not fills_only(x[1], x[2]), x[0]))
        return pairs
    return []


def check_write_safety(args: argparse.Namespace) -> int | None:
    """Validate mandatory safety gates before any mutating command. Returns wp_addr or None."""
    if args.cmd == "status":
        return int(args.wp_gpio, 0) if args.wp_gpio else None
    if not args.write:
        return None
    if args.cmd in ("unprotect-test", "patch", "patch-set"):
        if args.wp_gpio is None and not args.no_wp_gpio:
            raise SystemExit(
                "REFUSING TO WRITE: WP# GPIO pin is not hardcoded for RTK 0x1920. "
                "Confirm the pin from Bank 1 disassembly first, then pass "
                "--wp-gpio 0xFExx (or --no-wp-gpio if hardware WP# is tied high)."
            )
        if args.wp_gpio is not None and args.no_wp_gpio:
            raise SystemExit("pass either --wp-gpio or --no-wp-gpio, not both")
    return int(args.wp_gpio, 0) if args.wp_gpio else None


def restore_protection(
    bus: isp.Bus,
    sr1: int,
    sr2: int | None,
    wp_addr: int | None,
    wp0: int | None,
) -> None:
    r1 = r2 = None
    try:
        wrsr(bus, sr1, sr2)
        r1 = rdsr(bus, 0x05)
        r2 = rdsr(bus, 0x35) if sr2 is not None else None
    except Exception as exc:  # noqa: BLE001
        print(f"could not restore SR: {exc}")
    wp_msg = "unchanged"
    if wp_addr is not None and wp0 is not None:
        try:
            wp_set(bus, wp_addr, wp0)
            wp_msg = f"0x{wp_get(bus, wp_addr):02X}"
        except Exception as exc:  # noqa: BLE001
            wp_msg = f"not restored ({exc})"
    ok = (r1 == sr1) and (sr2 is None or r2 == sr2)
    print(
        f"protection restored: SR1={'--' if r1 is None else f'0x{r1:02X}'} "
        f"SR2={'n/a' if sr2 is None else ('--' if r2 is None else f'0x{r2:02X}')} "
        f"({'OK' if ok else 'MISMATCH'}), WP={wp_msg}"
    )


def write_checked(bus: isp.Bus, addr: int, data: bytes, *, tries: int = 1, byte_mode: bool = False) -> bool:
    for _ in range(tries):
        try:
            got = write_sector(bus, addr, data, byte_mode=byte_mode)
            if got == data:
                return True
            bad = [i for i in range(SECTOR) if got[i] != data[i]]
            print(f"  VERIFY FAIL at 0x{addr:06X}: {len(bad)} bytes differ (first +0x{bad[0]:03X})")
        except (Exception, KeyboardInterrupt) as exc:  # noqa: BLE001
            print(f"  WRITE ERROR at 0x{addr:06X}: {exc or type(exc).__name__}")
    return False


def put_back(bus: isp.Bus, addr: int, orig: bytes, *, byte_mode: bool = False) -> bool:
    print(f"  restoring 0x{addr:06X} ...", flush=True)
    ok = write_checked(bus, addr, orig, tries=3, byte_mode=byte_mode)
    print("  RESTORE", "PASS" if ok else "FAIL")
    return ok


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-b", "--bus", type=int, default=9)
    p.add_argument("--yield-ms", type=float, default=20.0)
    p.add_argument("--no-lock", action="store_true")
    p.add_argument("--jedec", default=DEFAULT_JEDEC, help=f"expected 3-byte JEDEC hex (default: {DEFAULT_JEDEC})")
    p.add_argument("--write", action="store_true", help="actually modify flash (default is dry-run)")
    p.add_argument("--wp-gpio", default=None, help="scaler indirect WP# GPIO address (e.g. 0xFE02), confirmed per board")
    p.add_argument("--no-wp-gpio", action="store_true", help="skip WP# GPIO toggle (only if WP# is tied high)")
    p.add_argument("--sr2", action="store_true", help="read/write SR2 via opcode 0x35 (verify chip datasheet first)")
    p.add_argument("--byte-mode", action="store_true", help="write 0x70 one byte per I2C message (safer on i915)")
    p.add_argument("--revert", action="store_true", help="patch-set: swap NEW and ORIG")
    p.add_argument("cmd", choices=["status", "unprotect-test", "patch", "patch-set"])
    p.add_argument("args", nargs="*")
    return p


def main(argv: list[str] | None = None) -> int:
    p = build_parser()
    args = p.parse_args(argv)
    nargs = {"status": 0, "unprotect-test": 0, "patch": 3, "patch-set": 1}[args.cmd]
    if len(args.args) != nargs:
        p.error(f"{args.cmd} takes {nargs} argument(s)")
    expected_jid = bytes.fromhex(args.jedec.replace(" ", ""))
    if len(expected_jid) != 3:
        p.error("--jedec must be exactly 3 bytes (6 hex digits)")

    pairs = validate_pairs(args)
    if pairs:
        print(f"{len(pairs)} sector(s): {' '.join(f'0x{x[0]:05X}' for x in pairs)}")
        for addr, new, orig in pairs:
            print(
                f"  0x{addr:05X}: orig={hashlib.sha256(orig).hexdigest()[:12]} "
                f"new={hashlib.sha256(new).hexdigest()[:12]} fills_only={fills_only(new, orig)}"
            )

    wp_addr = check_write_safety(args)
    if args.cmd != "status" and not args.write:
        print("DRY RUN (no --write): inputs validated; hardware untouched. Pass --write only after verifying WP# & backup.")
        return 0

    keep_isp: list[int] = []
    with isp.bus_lock(args.bus, enabled=not args.no_lock), isp.Bus(args.bus, yield_ms=args.yield_ms) as bus:
        isp.enter_isp(bus)
        try:
            jid = isp.jedec(bus)
            print(f"JEDEC ID: {jid.hex(' ')} (expected: {expected_jid.hex(' ')})")
            sr1 = rdsr(bus, 0x05)
            sr2: int | None = None
            if jid == expected_jid and args.sr2:
                sr2 = rdsr(bus, 0x35)
                print(f"SR1=0x{sr1:02X}  SR2=0x{sr2:02X}  (BP={(sr1 >> 2) & 7}, SRP0={sr1 >> 7})")
            else:
                print(f"SR1=0x{sr1:02X}  (SR2 skipped; pass --sr2 only after confirming datasheet)")
            regs = {r: bus.r(r)[0] for r in (0x62, 0x63, 0x6D, 0x6F, 0x71)}
            print("regs " + " ".join(f"{k:02X}={v:02X}" for k, v in regs.items()))
            wp0: int | None = None
            if wp_addr is not None:
                wp0 = wp_get(bus, wp_addr)
                print(f"WP GPIO 0x{wp_addr:04X} = 0x{wp0:02X}")
            if args.cmd == "status":
                return 0
            if jid != expected_jid:
                raise SystemExit("unexpected JEDEC ID, refusing")

            todo: list[tuple[int, bytes, bytes]] = []
            for addr, new, orig in pairs:
                cur = isp.read_range(bus, addr, SECTOR)
                st = sector_state(cur, new, orig)
                if st == "new":
                    print(f"  0x{addr:05X}: already NEW")
                    continue
                if st == "other":
                    raise SystemExit(
                        f"  0x{addr:05X}: differs from both ORIG and NEW "
                        f"({hashlib.sha256(cur).hexdigest()[:16]}), refusing"
                    )
                if st == "interrupted":
                    print(f"  0x{addr:05X}: interrupted write detected, will rewrite")
                todo.append((addr, new, orig))
            if args.cmd != "unprotect-test" and not todo:
                print("every sector already holds NEW; nothing to do")
                return 0

            try:
                if wp_addr is not None:
                    wp_set(bus, wp_addr, 0x01)
                wrsr(bus, 0x00, sr2)
                u1 = rdsr(bus, 0x05)
                u2 = rdsr(bus, 0x35) if sr2 is not None else None
                print(f"unprotected: SR1=0x{u1:02X}" + (f" SR2=0x{u2:02X}" if u2 is not None else ""))
                if u1 & 0x1C:
                    raise SystemExit("could not clear BP bits, nothing erased")
                if args.cmd == "unprotect-test":
                    return 0
                done: list[tuple[int, bytes]] = []
                for idx, (addr, new, orig) in enumerate(todo, 1):
                    print(f"writing sector 0x{addr:06X} ({idx}/{len(todo)}) ...", flush=True)
                    if write_checked(bus, addr, new, byte_mode=args.byte_mode):
                        print("  VERIFY PASS")
                        done.append((addr, orig))
                        continue
                    print(f"sector 0x{addr:06X} failed: rolling back {len(done) + 1} sector(s)")
                    for raddr, rorig in [(addr, orig)] + done[::-1]:
                        if not put_back(bus, raddr, rorig, byte_mode=args.byte_mode):
                            keep_isp.append(raddr)
                    return 1
                print(f"ALL {len(todo)} SECTOR(S) VERIFIED")
            finally:
                restore_protection(bus, sr1, sr2, wp_addr, wp0)
        finally:
            if keep_isp:
                print(
                    f"\nUNKNOWN STATE IN SECTOR(S): {' '.join(f'0x{x:05X}' for x in keep_isp)}\n"
                    "Leaving scaler in ISP mode (MCU not restarted). Keep power on and rerun.",
                    file=sys.stderr,
                )
            else:
                isp.resume(bus)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
