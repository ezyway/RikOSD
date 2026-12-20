#!/usr/bin/env python3
"""Read-only SPI flash access for Realtek RTD scalers over DDC ISP (I2C 0x4A).

Register semantics match the Realtek EMCU map (FF60 COMMON_INST_EN,
FF61 COMMON_OP_CODE, FF64-66 FLASH_PROG_ISP0-2, FF67-69 COMMON_INST_READ_PORT0-2,
FF6A READ_OP_CODE, FF6F PROGRAM_INSTRUCTION, FF70 PROGRAM_DATA_PORT,
FFEE MCU_CLOCK_CONTROL). In ISP mode the I2C sub-address is the FFxx low byte.

Safety guarantees:
- Strictly read-only: never issues erase, program, WREN, WRSR, or 0x35 (SR2).
- Yields between I2C messages (default 20 ms) so proprietary NVIDIA drivers do
  not starve the compositor during long dumps.
- Cooperates with RikOSD's per-bus flock (`i2c-bus-<N>.lock`) when present.
- Exits ISP via MCU soft reset (`0xEE <- 0x02`), never `0x6F <- 0x00`.
- Exclusive file creation (`xb`) prevents overwriting existing backups.

Usage:
  rtd_isp_read.py [-b BUS] [--yield-ms 20] id
  rtd_isp_read.py [-b BUS] [--yield-ms 20] read ADDR LEN OUTFILE
  rtd_isp_read.py [-b BUS] [--yield-ms 20] dump OUT1 OUT2 [--size 0x80000]
"""

from __future__ import annotations

import argparse
import ctypes
import fcntl
import hashlib
import os
import sys
import time
from contextlib import contextmanager
from pathlib import Path
from typing import Iterator

I2C_RDWR = 0x0707
I2C_M_RD = 0x0001
ISP_ADDR = 0x4A
DEFAULT_SIZE = 0x80000  # 512 KiB (Puya P25Q40-class)


class _I2cMsg(ctypes.Structure):
    _fields_ = [
        ("addr", ctypes.c_uint16),
        ("flags", ctypes.c_uint16),
        ("len", ctypes.c_uint16),
        ("buf", ctypes.POINTER(ctypes.c_uint8)),
    ]


class _I2cRdwrData(ctypes.Structure):
    _fields_ = [
        ("msgs", ctypes.POINTER(_I2cMsg)),
        ("nmsgs", ctypes.c_uint32),
    ]


def _default_lock_path(bus_num: int) -> Path:
    xdg = os.environ.get("XDG_RUNTIME_DIR")
    base = Path(xdg) if xdg else Path(f"/tmp/rikosd-{os.getuid()}")
    return base / "rikosd" / f"i2c-bus-{bus_num}.lock"


@contextmanager
def bus_lock(bus_num: int, enabled: bool = True) -> Iterator[None]:
    """Acquire RikOSD's cooperative per-bus flock if enabled."""
    if not enabled:
        yield
        return
    path = _default_lock_path(bus_num)
    path.parent.mkdir(parents=True, exist_ok=True)
    fd = os.open(path, os.O_CREAT | os.O_RDWR, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX)
        yield
    finally:
        try:
            fcntl.flock(fd, fcntl.LOCK_UN)
        finally:
            os.close(fd)


class Bus:
    """Minimal Linux i2c-dev I2C_RDWR wrapper with compositor yield."""

    def __init__(self, bus_num: int, yield_ms: float = 20.0) -> None:
        self.bus_num = bus_num
        self.yield_s = max(0.0, yield_ms / 1000.0)
        self.fd = os.open(f"/dev/i2c-{bus_num}", os.O_RDWR)

    def close(self) -> None:
        if self.fd >= 0:
            os.close(self.fd)
            self.fd = -1

    def __enter__(self) -> "Bus":
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _pause(self) -> None:
        if self.yield_s > 0:
            time.sleep(self.yield_s)

    def xfer(self, addr: int, wr: bytes | list[int], rdlen: int = 0) -> bytes:
        wbuf = (ctypes.c_uint8 * len(wr))(*wr)
        msgs = [_I2cMsg(addr, 0, len(wr), wbuf)]
        rbuf = None
        if rdlen:
            rbuf = (ctypes.c_uint8 * rdlen)()
            msgs.append(_I2cMsg(addr, I2C_M_RD, rdlen, rbuf))
        arr = (_I2cMsg * len(msgs))(*msgs)
        data = _I2cRdwrData(arr, len(msgs))
        try:
            fcntl.ioctl(self.fd, I2C_RDWR, data)
        finally:
            self._pause()
        return bytes(rbuf) if rbuf is not None else b""

    def w(self, sub: int, *vals: int, retries: int = 5) -> bytes:
        for i in range(retries):
            try:
                return self.xfer(ISP_ADDR, [sub, *vals])
            except OSError:
                if i == retries - 1:
                    raise
                time.sleep(0.01)
        raise AssertionError("unreachable")

    def r(self, sub: int, n: int = 1, retries: int = 5) -> bytes:
        for i in range(retries):
            try:
                return self.xfer(ISP_ADDR, [sub], n)
            except OSError:
                if i == retries - 1:
                    raise
                time.sleep(0.01)
        raise AssertionError("unreachable")


def enter_isp(bus: Bus) -> int:
    """Enter ISP mode by setting 0x6F |= 0x80 and polling bit 7."""
    pre = bus.r(0x6F)[0]
    bus.w(0x6F, pre | 0x80, retries=50)
    for _ in range(50):
        val = bus.r(0x6F)[0]
        if val & 0x80:
            return val
        time.sleep(0.002)
    raise RuntimeError("ISP mode not acknowledged (reg 0x6F bit 7 never set)")


def resume(bus: Bus) -> None:
    """Leave ISP via MCU soft reset (0xEE <- 0x02). Never writes 0x6F <- 0x00."""
    try:
        bus.w(0xEE, 0x02)
    finally:
        time.sleep(0.5)


def common_read(bus: Bus, opcode: int, nbytes: int) -> bytes:
    """Execute a read-only SPI common instruction (type=010) and read 0x67..0x69."""
    if not (1 <= nbytes <= 3):
        raise ValueError("nbytes must be 1..3")
    en = (2 << 5) | (nbytes << 1)
    bus.w(0x60, en)
    bus.w(0x61, opcode)
    bus.w(0x60, en | 1)
    for _ in range(100):
        if not (bus.r(0x60)[0] & 0x01):
            return bytes(bus.r(0x67 + i)[0] for i in range(nbytes))
        time.sleep(0.001)
    raise RuntimeError(f"SPI read opcode 0x{opcode:02X} did not finish")


def jedec(bus: Bus) -> bytes:
    return common_read(bus, 0x9F, 3)


def read_sr1(bus: Bus) -> int:
    return common_read(bus, 0x05, 1)[0]


def read_range(
    bus: Bus,
    addr: int,
    length: int,
    *,
    block: int = 128,
    chunk: int = 1024,
) -> bytes:
    """Read `length` bytes starting at `addr` (crossing 64 KiB banks safely)."""
    data = bytearray()
    total = length
    while len(data) < total:
        cur = addr + len(data)
        bank_left = 0x10000 - (cur & 0xFFFF)
        span = min(bank_left, chunk, total - len(data))
        prev = (cur - 1) & 0xFFFFFF  # 0x70 pre-increments on read
        bus.w(0x64, (prev >> 16) & 0xFF)
        bus.w(0x65, (prev >> 8) & 0xFF)
        bus.w(0x66, prev & 0xFF)
        bus.w(0x6A, 0x03)
        bus.r(0x70, 1)  # dummy prime byte
        got = 0
        while got < span:
            n = min(block, span - got)
            data += bus.r(0x70, n)
            got += n
        print(f"\r{len(data)}/{total} bytes", end="", file=sys.stderr, flush=True)
    print(file=sys.stderr)
    return bytes(data)


def _write_readonly(path: Path, payload: bytes) -> None:
    with open(path, "xb") as fh:
        fh.write(payload)
    os.chmod(path, 0o444)


def sum16(data: bytes) -> int:
    return sum(data) & 0xFFFF


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("-b", "--bus", type=int, default=9, help="Linux /dev/i2c-N bus number (default: 9)")
    p.add_argument("--yield-ms", type=float, default=20.0, help="sleep per I2C message in ms (default: 20)")
    p.add_argument("--no-lock", action="store_true", help="skip RikOSD i2c-bus-N.lock")
    sub = p.add_subparsers(dest="cmd", required=True)

    sub.add_parser("id", help="read JEDEC ID and SR1 only")

    p_read = sub.add_parser("read", help="read ADDR LEN into a new read-only file")
    p_read.add_argument("addr", help="start flash address (e.g. 0x0)")
    p_read.add_argument("length", help="byte count (e.g. 0x1000)")
    p_read.add_argument("outfile", type=Path)
    p_read.add_argument("--block", type=int, default=128)
    p_read.add_argument("--chunk", type=int, default=1024)

    p_dump = sub.add_parser("dump", help="double-read full flash and verify identical SHA-256")
    p_dump.add_argument("out1", type=Path)
    p_dump.add_argument("out2", type=Path)
    p_dump.add_argument("--size", default=hex(DEFAULT_SIZE))
    p_dump.add_argument("--block", type=int, default=128)
    p_dump.add_argument("--chunk", type=int, default=1024)

    args = p.parse_args(argv)
    if args.cmd == "read" and args.outfile.exists():
        p.error(f"refusing to overwrite existing file: {args.outfile}")
    if args.cmd == "dump":
        for out in (args.out1, args.out2):
            if out.exists():
                p.error(f"refusing to overwrite existing file: {out}")

    with bus_lock(args.bus, enabled=not args.no_lock), Bus(args.bus, yield_ms=args.yield_ms) as bus:
        reg6f = enter_isp(bus)
        try:
            jid = jedec(bus)
            sr1 = read_sr1(bus)
            cap = 1 << jid[2] if 0x10 <= jid[2] <= 0x18 else 0
            print(f"ISP 0x6F=0x{reg6f:02X}  JEDEC={jid.hex(' ')}  SR1=0x{sr1:02X}  cap={cap} B")
            if args.cmd == "read":
                addr = int(args.addr, 0)
                length = int(args.length, 0)
                t0 = time.monotonic()
                buf = read_range(bus, addr, length, block=args.block, chunk=args.chunk)
                _write_readonly(args.outfile, buf)
                dt = time.monotonic() - t0
                print(
                    f"wrote {len(buf)} B in {dt:.1f}s -> {args.outfile} "
                    f"(sha256={hashlib.sha256(buf).hexdigest()}, sum16=0x{sum16(buf):04X})"
                )
            elif args.cmd == "dump":
                size = int(args.size, 0)
                t0 = time.monotonic()
                d1 = read_range(bus, 0, size, block=args.block, chunk=args.chunk)
                dt1 = time.monotonic() - t0
                _write_readonly(args.out1, d1)
                t1 = time.monotonic()
                d2 = read_range(bus, 0, size, block=args.block, chunk=args.chunk)
                dt2 = time.monotonic() - t1
                _write_readonly(args.out2, d2)
                sha1 = hashlib.sha256(d1).hexdigest()
                sha2 = hashlib.sha256(d2).hexdigest()
                print(f"pass 1: {dt1:.1f}s sha256={sha1} sum16=0x{sum16(d1):04X}")
                print(f"pass 2: {dt2:.1f}s sha256={sha2} sum16=0x{sum16(d2):04X}")
                if d1 != d2:
                    print("ERROR: dumps differ — DO NOT USE for patching!", file=sys.stderr)
                    return 2
                print("MATCH: double-read backups are byte-identical.")
        finally:
            resume(bus)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
