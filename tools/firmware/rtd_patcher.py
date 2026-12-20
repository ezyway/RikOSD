#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
# Adapted from patapovich/pcb800869-rtd2556vd (tools/rtd_patcher.py) — see LICENSE-pcb800869-MIT
"""Apply delta-only firmware manifests to YOUR OWN local RTD flash backup.

No vendor firmware image is distributed: a manifest JSON holds only the new
bytes and SHA-256 of the expected original bytes for each edit, so a backup
from any other firmware build is refused instead of corrupted.

Usage:
  rtd_patcher.py [--manifest FILE] list
  rtd_patcher.py [--manifest FILE] check BACKUP.bin
  rtd_patcher.py [--manifest FILE] build BACKUP.bin OUTDIR [--features a,b] [--exclude c,d]
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import sys
from pathlib import Path
from typing import Any

HERE = Path(__file__).resolve().parent
DEFAULT_MANIFEST = HERE / "manifest.json"
SECTOR = 0x1000


def load_manifest(path: Path) -> dict[str, Any]:
    with open(path, encoding="utf-8") as fh:
        return json.load(fh)


def sha256_hex(data: bytes | bytearray) -> str:
    return hashlib.sha256(bytes(data)).hexdigest()


def resolve_features(manifest: dict[str, Any], wanted: set[str]) -> set[str]:
    feats = {f["id"]: f for f in manifest["features"]}
    out: set[str] = set()
    stack = list(wanted)
    while stack:
        fid = stack.pop()
        if fid not in feats:
            raise SystemExit(f"unknown feature {fid!r} (see: rtd_patcher.py list)")
        if fid not in out:
            out.add(fid)
            stack.extend(feats[fid].get("requires", []))
    return out


def groups_of(manifest: dict[str, Any], features: set[str]) -> list[str]:
    wanted_groups = {
        g for f in manifest["features"] if f["id"] in features for g in f["groups"]
    }
    return [g for g in manifest["group_order"] if g in wanted_groups]


def apply_groups(
    manifest: dict[str, Any],
    img: bytearray,
    groups: list[str],
) -> dict[str, tuple[int, int, list[int]]]:
    later: list[tuple[int, int, int]] = []
    for i, g in enumerate(groups):
        for edit in manifest["groups"][g]:
            later.append((i, edit["offset"], edit["offset"] + edit["length"]))

    def later_covered(idx: int, off: int, length: int) -> set[int]:
        return {
            addr
            for j, s, t in later
            if j > idx and s < off + length and off < t
            for addr in range(max(s, off), min(t, off + length))
        }

    report: dict[str, tuple[int, int, list[int]]] = {}
    for i, g in enumerate(groups):
        applied = already = 0
        bad: list[int] = []
        for edit in manifest["groups"][g]:
            off, length = edit["offset"], edit["length"]
            cur = bytes(img[off : off + length])
            new = bytes.fromhex(edit["new"])
            if len(new) != length:
                raise SystemExit(
                    f"manifest error in group {g!r} at 0x{off:05X}: "
                    f"len(new)={len(new)} != {length}"
                )
            if cur == new:
                already += 1
            elif sha256_hex(cur) == edit["sha256_old"]:
                img[off : off + length] = new
                applied += 1
            else:
                covered = later_covered(i, off, length)
                if covered and all(
                    cur[a - off] == new[a - off]
                    for a in range(off, off + length)
                    if a not in covered
                ):
                    already += 1
                else:
                    bad.append(off)
        report[g] = (applied, already, bad)
    return report


def read_backup(path: Path, manifest: dict[str, Any]) -> bytearray:
    data = path.read_bytes()
    size = int(manifest["image_size"])
    if len(data) < size:
        raise SystemExit(f"{path} is {len(data)} B; manifest requires at least 0x{size:X} B")
    return bytearray(data[:size])


def cmd_list(manifest: dict[str, Any]) -> None:
    print(manifest["board"])
    print()
    for f in manifest["features"]:
        reqs = f.get("requires", [])
        req_txt = f" (needs: {', '.join(reqs)})" if reqs else ""
        print(f"{f['id']:<16}{req_txt}\n    {f['description']}\n")


def cmd_check(manifest: dict[str, Any], backup_path: Path) -> bool:
    base = read_backup(backup_path, manifest)
    print(f"backup {backup_path}, 0x{len(base):X} B, sha256={sha256_hex(base)[:16]}")
    ok_all = True
    rep = apply_groups(manifest, bytearray(base), manifest["group_order"])
    for f in manifest["features"]:
        bad = sum(len(rep[g][2]) for g in f["groups"])
        new_n = sum(rep[g][0] for g in f["groups"])
        done_n = sum(rep[g][1] for g in f["groups"])
        if bad:
            state = f"DOES NOT MATCH ({bad}/{bad + new_n + done_n} edits)"
            ok_all = False
        elif new_n == 0:
            state = "already in this backup"
        elif done_n:
            state = f"partly in this backup ({new_n} edits left)"
        else:
            state = f"can be applied ({new_n} edits)"
        print(f"  {f['id']:<16} {state}")
    expected_all = manifest.get("all_features_sha256")
    if expected_all:
        full = bytearray(base)
        apply_groups(manifest, full, manifest["group_order"])
        if sha256_hex(full) == expected_all:
            print("all features match the reference patched image hash")
        elif ok_all:
            print("note: all edits apply, but final hash differs from reference")
    return ok_all


def cmd_build(
    manifest: dict[str, Any],
    backup_path: Path,
    outdir: Path,
    features: set[str],
    exclude: set[str],
) -> None:
    base = read_backup(backup_path, manifest)
    want = set(features) if features else {
        f["id"] for f in manifest["features"] if f.get("default", True)
    }
    want -= exclude
    sel = resolve_features(manifest, want)
    missing = sel - want
    if exclude and (missing & exclude):
        raise SystemExit(
            f"excluded features are required by others: {', '.join(sorted(missing & exclude))}"
        )
    if missing:
        print(f"also included (required): {', '.join(sorted(missing))}")
    img = bytearray(base)
    rep = apply_groups(manifest, img, groups_of(manifest, sel))
    bad = {g: r[2] for g, r in rep.items() if r[2]}
    if bad:
        for g, offs in bad.items():
            print(f"  group {g}: {len(offs)} edit(s) do not match, first at 0x{offs[0]:05X}")
        raise SystemExit("backup does not match manifest original hashes; nothing written")

    sdir = outdir / "sectors"
    if sdir.is_dir() and os.listdir(sdir):
        raise SystemExit(f"{sdir} is not empty; choose a fresh OUTDIR so revert pairs are preserved")
    sdir.mkdir(parents=True, exist_ok=True)
    (outdir / "patched.bin").write_bytes(img)
    sectors: list[int] = []
    for off in range(0, len(img), SECTOR):
        if img[off : off + SECTOR] != base[off : off + SECTOR]:
            sectors.append(off)
            (sdir / f"sector_{off:05x}_new.bin").write_bytes(img[off : off + SECTOR])
            (sdir / f"sector_{off:05x}_orig.bin").write_bytes(base[off : off + SECTOR])
    lines = [
        f"features: {', '.join(f['id'] for f in manifest['features'] if f['id'] in sel)}",
        f"backup sha256:  {sha256_hex(base)}",
        f"patched sha256: {sha256_hex(img)}",
        f"changed sectors ({len(sectors)}): {' '.join(f'0x{s:05X}' for s in sectors)}",
        "",
        f"dry-run: python3 tools/firmware/rtd_isp_write.py patch-set {sdir}",
        f"revert:  python3 tools/firmware/rtd_isp_write.py patch-set {sdir} --revert --write --wp-gpio <PIN>",
    ]
    (outdir / "README.txt").write_text("\n".join(lines) + "\n", encoding="utf-8")
    print("\n".join(lines))
    print(f"\nKeep {outdir} OUTSIDE git — it contains firmware data derived from your backup.")


def main(argv: list[str] | None = None) -> int:
    p = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    p.add_argument("--manifest", type=Path, default=DEFAULT_MANIFEST, help="path to delta manifest JSON")
    p.add_argument("cmd", choices=["list", "check", "build"])
    p.add_argument("args", nargs="*")
    p.add_argument("--features", default="", help="comma-separated feature ids")
    p.add_argument("--exclude", default="", help="comma-separated feature ids to exclude")
    args = p.parse_args(argv)
    if not args.manifest.exists():
        raise SystemExit(f"manifest not found: {args.manifest}")
    manifest = load_manifest(args.manifest)
    if args.cmd == "list":
        cmd_list(manifest)
        return 0
    if args.cmd == "check":
        if len(args.args) != 1:
            p.error("check takes BACKUP.bin")
        return 0 if cmd_check(manifest, Path(args.args[0])) else 1
    if len(args.args) != 2:
        p.error("build takes BACKUP.bin OUTDIR")
    split = lambda s: {x.strip() for x in s.split(",") if x.strip()}
    cmd_build(manifest, Path(args.args[0]), Path(args.args[1]), split(args.features), split(args.exclude))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
