#!/usr/bin/env python3
"""Offline inspector for Realtek RTD2556-class SPI flash backups (zero I/O to hardware).

Summarizes checksums, bank utilization/free slack, common-bank mirror length,
8051 vectors & Keil bank-switch stubs, EDID blocks (if present), MCCS
capabilities strings, and Bank 7 FlashDB record IDs.

Usage:
  rtd_dump_inspect.py BACKUP.bin [--json]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

BANK_SIZE = 0x10000
EDID_MAGIC = b"\x00\xff\xff\xff\xff\xff\xff\x00"


def _common_prefix_len(a: bytes, b: bytes) -> int:
    limit = min(len(a), len(b))
    for i in range(limit):
        if a[i] != b[i]:
            return i
    return limit


def _decode_edid_header(block: bytes) -> dict[str, Any]:
    mfg_raw = (block[8] << 8) | block[9]
    mfg = "".join(
        chr(((mfg_raw >> shift) & 0x1F) + 64) for shift in (10, 5, 0)
    )
    prod = int.from_bytes(block[10:12], "little")
    serial = int.from_bytes(block[12:16], "little")
    ext_count = block[126]
    c0 = sum(block[:128]) & 0xFF
    c1 = (sum(block[128:256]) & 0xFF) if (ext_count >= 1 and len(block) >= 256) else None
    return {
        "mfg": mfg,
        "product": f"0x{prod:04X}",
        "serial": f"0x{serial:08X}",
        "version": f"{block[18]}.{block[19]}",
        "ext_blocks": ext_count,
        "cs0_ok": c0 == 0,
        "cs1_ok": (c1 == 0) if c1 is not None else None,
    }


def _find_edids(data: bytes) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    pos = 0
    while True:
        pos = data.find(EDID_MAGIC, pos)
        if pos < 0:
            break
        if pos + 128 <= len(data) and (sum(data[pos : pos + 128]) & 0xFF) == 0:
            info = _decode_edid_header(data[pos : pos + 256])
            info["offset"] = f"0x{pos:05X}"
            found.append(info)
            pos += 128
        else:
            pos += 8
    return found


def _find_caps(data: bytes) -> list[dict[str, Any]]:
    found: list[dict[str, Any]] = []
    pos = 0
    marker = b"(prot(monitor)"
    while True:
        pos = data.find(marker, pos)
        if pos < 0:
            break
        end = data.find(b"\x00", pos)
        if end < 0 or end - pos > 1024:
            pos += len(marker)
            continue
        text = data[pos:end].decode("ascii", errors="replace")
        found.append({"offset": f"0x{pos:05X}", "length": len(text), "text": text})
        pos = end + 1
    return found


def _find_bank_stubs(bank0: bytes) -> dict[str, int]:
    """Count `LJMP 0x01xx` bank-switch trampolines in common bank."""
    counts: dict[str, int] = {}
    for stub in range(0x01C0, 0x0240, 0x12):
        pat = bytes([0x02, (stub >> 8) & 0xFF, stub & 0xFF])
        n = bank0[0x0240:0x2166].count(pat)
        if n:
            counts[f"0x{stub:04X}"] = n
    return counts


def _summarize_flashdb(data: bytes, start: int = 0x7B000, end: int = 0x7C400) -> dict[str, Any] | None:
    if len(data) < end:
        return None
    region = data[start:end]
    if region.count(0xFF) == len(region):
        return None
    ids: dict[str, int] = {}
    blank = 0
    for off in range(0, len(region), 16):
        rec = region[off : off + 16]
        if rec == b"\xFF" * 16:
            blank += 1
        else:
            key = f"0x{rec[0]:02X}"
            ids[key] = ids.get(key, 0) + 1
    return {
        "range": f"0x{start:05X}-0x{end - 1:05X}",
        "records": sum(ids.values()),
        "blank_slots": blank,
        "ids": dict(sorted(ids.items())),
    }


def inspect_image(data: bytes) -> dict[str, Any]:
    nbanks = (len(data) + BANK_SIZE - 1) // BANK_SIZE
    banks: list[dict[str, Any]] = []
    bank0 = data[: min(len(data), BANK_SIZE)]
    for b in range(nbanks):
        start = b * BANK_SIZE
        chunk = data[start : start + BANK_SIZE]
        ff = chunk.count(0xFF)
        last = len(chunk) - 1
        while last >= 0 and chunk[last] == 0xFF:
            last -= 1
        common_match = _common_prefix_len(bank0, chunk) if b > 0 else None
        banks.append(
            {
                "bank": b,
                "start": f"0x{start:05X}",
                "end": f"0x{start + len(chunk) - 1:05X}",
                "ff_percent": round(ff * 100.0 / len(chunk), 1) if chunk else 0.0,
                "last_non_ff": f"0x{start + last:05X}" if last >= 0 else None,
                "sum16": f"0x{sum(chunk) & 0xFFFF:04X}",
                "common_match": f"0x{common_match:04X}" if common_match is not None and common_match > 0x100 else None,
            }
        )
    reset_vec = data[:3].hex(" ") if len(data) >= 3 else ""
    return {
        "size": len(data),
        "sha256": hashlib.sha256(data).hexdigest(),
        "sum16": f"0x{sum(data) & 0xFFFF:04X}",
        "sum32": f"0x{sum(data) & 0xFFFFFFFF:08X}",
        "reset_bytes": reset_vec,
        "banks": banks,
        "bank_stubs": _find_bank_stubs(bank0) if len(bank0) >= 0x2166 else {},
        "edids": _find_edids(data),
        "caps": _find_caps(data),
        "flashdb": _summarize_flashdb(data),
    }


def _print_report(info: dict[str, Any]) -> None:
    print(f"Size   : {info['size']} B (0x{info['size']:X})")
    print(f"SHA-256: {info['sha256']}")
    print(f"sum16  : {info['sum16']}   sum32: {info['sum32']}   reset: {info['reset_bytes']}")
    print("\nBanks:")
    for b in info["banks"]:
        cm = f" common={b['common_match']}" if b["common_match"] else ""
        last = b["last_non_ff"] or "(empty)"
        print(
            f"  Bank {b['bank']}: {b['start']}-{b['end']}  FF={b['ff_percent']:5.1f}%  "
            f"last={last:<9}  sum16={b['sum16']}{cm}"
        )
    if info["bank_stubs"]:
        print("\nBank-switch trampolines:", ", ".join(f"{k}:{v}" for k, v in info["bank_stubs"].items()))
    if info["edids"]:
        print(f"\nEDID blocks ({len(info['edids'])}):")
        for e in info["edids"]:
            print(
                f"  {e['offset']}: {e['mfg']} {e['product']} ser={e['serial']} "
                f"v{e['version']} ext={e['ext_blocks']} cs0={'ok' if e['cs0_ok'] else 'BAD'} "
                f"cs1={e['cs1_ok']}"
            )
    if info["caps"]:
        print(f"\nMCCS capabilities ({len(info['caps'])}):")
        for c in info["caps"]:
            print(f"  {c['offset']} ({c['length']} B): {c['text']}")
    if info["flashdb"]:
        f = info["flashdb"]
        print(f"\nFlashDB {f['range']}: {f['records']} records, {f['blank_slots']} blank slots, IDs={f['ids']}")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("backup", type=Path, help="local flash backup file (kept outside git)")
    p.add_argument("--json", action="store_true", help="emit JSON report")
    args = p.parse_args(argv)
    if not args.backup.is_file():
        print(f"file not found: {args.backup}", file=sys.stderr)
        return 1
    info = inspect_image(args.backup.read_bytes())
    if args.json:
        print(json.dumps(info, indent=2))
    else:
        _print_report(info)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
