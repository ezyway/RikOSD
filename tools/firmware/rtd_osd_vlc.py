#!/usr/bin/env python3
"""Codec for Realtek RTD prefix-coded VLC OSD tile blobs (offline, no hardware access).

Blob format (observed on RTK 0x1920 Bank 4 `0x42166`-`0x44DA9`):
- Bytes 0..7 : 16-entry nibble frequency map (high nibble first per byte)
- Bytes 8..9 : big-endian bitstream length in bytes
- Bytes 10.. : LSB-first prefix-coded nibble stream ending with `11111111`

Decoded bytes represent `12x18` 1-bpp tiles (`27` bytes/tile).

Usage:
  rtd_osd_vlc.py inspect BACKUP.bin OFFSET [--count 1]
  rtd_osd_vlc.py decode BACKUP.bin OFFSET OUT.bin [--png OUT.png] [--cols 16] [--scale 3]
  rtd_osd_vlc.py encode IN.bin OUT.bin
  rtd_osd_vlc.py roundtrip BACKUP.bin OFFSET
"""

from __future__ import annotations

import argparse
import sys
from collections import Counter
from pathlib import Path

TILE_BYTES = 27
PREFIX_CODES: tuple[tuple[str, int], ...] = (
    ("0", 0),
    ("100", 1),
    ("1010", 2),
    ("1011", 3),
    ("1100", 4),
    ("11010", 5),
    ("11011", 6),
    ("11100", 7),
    ("111010", 8),
    ("111011", 9),
    ("111100", 10),
    ("111101", 11),
    ("1111100", 12),
    ("1111101", 13),
    ("1111110", 14),
    ("11111110", 15),
)
END_CODE = "11111111"


def decode_vlc(blob: bytes) -> tuple[bytes, int, bool]:
    """Decode one VLC blob. Returns (raw_bytes, total_blob_len, saw_end_marker)."""
    if len(blob) < 10:
        raise ValueError("VLC blob shorter than 10-byte header")
    vmap: list[int] = []
    for byte in blob[:8]:
        vmap.append((byte >> 4) & 0xF)
        vmap.append(byte & 0xF)
    stream_len = (blob[8] << 8) | blob[9]
    if 10 + stream_len > len(blob):
        raise ValueError(f"truncated VLC stream: need {10 + stream_len} B, have {len(blob)} B")
    stream = blob[10 : 10 + stream_len]
    tree = {code: sym for code, sym in PREFIX_CODES}
    tree[END_CODE] = -1

    nibbles: list[int] = []
    cur = ""
    ended = False
    for byte in stream:
        for bit_idx in range(8):
            cur += "1" if (byte >> bit_idx) & 1 else "0"
            if cur in tree:
                sym = tree[cur]
                cur = ""
                if sym == -1:
                    ended = True
                    break
                nibbles.append(vmap[sym])
        if ended:
            break
    if len(nibbles) % 2:
        nibbles.append(0)
    out = bytes((nibbles[i] << 4) | nibbles[i + 1] for i in range(0, len(nibbles), 2))
    return out, 10 + stream_len, ended


def encode_vlc(raw: bytes, vmap: list[int] | None = None) -> bytes:
    """Encode raw tile bytes into an RTD VLC blob (optimal frequency map by default)."""
    nibbles: list[int] = []
    for byte in raw:
        nibbles.append((byte >> 4) & 0xF)
        nibbles.append(byte & 0xF)
    if vmap is None:
        freq = Counter(nibbles)
        order = sorted(range(16), key=lambda n: (-freq.get(n, 0), n))
        vmap = order
    if len(vmap) != 16 or sorted(vmap) != list(range(16)):
        raise ValueError("vmap must be a permutation of 0..15")
    inv = {nib: idx for idx, nib in enumerate(vmap)}
    code_of = {sym: code for code, sym in PREFIX_CODES}

    bits: list[int] = []
    for nib in nibbles:
        for ch in code_of[inv[nib]]:
            bits.append(1 if ch == "1" else 0)
    for ch in END_CODE:
        bits.append(1 if ch == "1" else 0)

    stream = bytearray()
    for i in range(0, len(bits), 8):
        val = 0
        for bit_idx, bit in enumerate(bits[i : i + 8]):
            if bit:
                val |= 1 << bit_idx
        stream.append(val)

    hdr = bytearray(10)
    for i in range(8):
        hdr[i] = ((vmap[i * 2] & 0xF) << 4) | (vmap[i * 2 + 1] & 0xF)
    hdr[8] = (len(stream) >> 8) & 0xFF
    hdr[9] = len(stream) & 0xFF
    return bytes(hdr) + bytes(stream)


def render_atlas_png(raw: bytes, out_path: Path, cols: int = 16, scale: int = 3) -> int:
    """Render decoded 12x18 1-bpp tiles to a PNG contact sheet (requires Pillow)."""
    from PIL import Image

    n_tiles = len(raw) // TILE_BYTES
    if n_tiles == 0:
        return 0
    tw, th, pad = 12, 18, 2
    rows = (n_tiles + cols - 1) // cols
    img = Image.new("RGB", (cols * (tw + pad) + pad, rows * (th + pad) + pad), (24, 30, 42))
    px = img.load()
    for t in range(n_tiles):
        gx = pad + (t % cols) * (tw + pad)
        gy = pad + (t // cols) * (th + pad)
        tile = raw[t * TILE_BYTES : (t + 1) * TILE_BYTES]
        for w in range(9):
            b0, b1, b2 = tile[w * 3 : w * 3 + 3]
            val = (b2 << 16) | (b1 << 8) | b0
            for r_off in range(2):
                y = gy + w * 2 + r_off
                for c in range(12):
                    on = (val >> (23 - (r_off * 12 + c))) & 1
                    px[gx + c, y] = (235, 245, 255) if on else (10, 14, 22)
    img.resize((img.width * scale, img.height * scale), Image.NEAREST).save(out_path)
    return n_tiles


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = p.add_subparsers(dest="cmd", required=True)

    pi = sub.add_parser("inspect", help="inspect contiguous VLC blob(s) in a local dump")
    pi.add_argument("backup", type=Path)
    pi.add_argument("offset")
    pi.add_argument("--count", type=int, default=1)

    pd = sub.add_parser("decode", help="decode one VLC blob to raw bytes (and optional PNG)")
    pd.add_argument("backup", type=Path)
    pd.add_argument("offset")
    pd.add_argument("out", type=Path)
    pd.add_argument("--png", type=Path, default=None)
    pd.add_argument("--cols", type=int, default=16)
    pd.add_argument("--scale", type=int, default=3)

    pe = sub.add_parser("encode", help="encode raw tile bytes into a VLC blob")
    pe.add_argument("infile", type=Path)
    pe.add_argument("outfile", type=Path)

    pr = sub.add_parser("roundtrip", help="decode then re-encode a blob and check byte match")
    pr.add_argument("backup", type=Path)
    pr.add_argument("offset")

    args = p.parse_args(argv)
    if args.cmd == "encode":
        raw = args.infile.read_bytes()
        enc = encode_vlc(raw)
        args.outfile.write_bytes(enc)
        print(f"encoded {len(raw)} B -> {len(enc)} B ({len(enc) - 10} B stream)")
        return 0

    data = args.backup.read_bytes()
    off = int(args.offset, 0)
    if args.cmd == "inspect":
        cur = off
        for idx in range(args.count):
            raw, total, ended = decode_vlc(data[cur:])
            vmap = data[cur : cur + 8].hex(" ")
            print(
                f"blob {idx + 1}: 0x{cur:05X}-0x{cur + total - 1:05X}  total={total} B  "
                f"stream={total - 10} B  tiles={len(raw) // TILE_BYTES}  "
                f"rem={len(raw) % TILE_BYTES}  ended={ended}  map={vmap}"
            )
            cur += total
        return 0
    if args.cmd == "decode":
        raw, total, ended = decode_vlc(data[off:])
        args.out.write_bytes(raw)
        print(f"decoded 0x{off:05X} ({total} B, ended={ended}) -> {len(raw)} B ({len(raw) // TILE_BYTES} tiles)")
        if args.png is not None:
            n = render_atlas_png(raw, args.png, cols=args.cols, scale=args.scale)
            print(f"rendered {n} tiles -> {args.png}")
        return 0
    raw, orig_total, ended = decode_vlc(data[off:])
    reenc = encode_vlc(raw)
    redec, new_total, re_ended = decode_vlc(reenc)
    ok = ended and re_ended and redec == raw
    print(
        f"roundtrip 0x{off:05X}: orig={orig_total} B reenc={new_total} B "
        f"raw={len(raw)} B match={'OK' if ok else 'FAIL'}"
    )
    return 0 if ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
