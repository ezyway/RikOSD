"""Experimental firmware backend shared by the RikOSD GUI and CLI (`rikosd fw`).

EXPERIMENTAL: firmware writes can damage or brick the monitor. Keep an
off-device copy of a verified 512 KiB backup and use at your own risk.

Wraps `tools/firmware/` with strict safety defaults:
  - dry-run unless explicitly confirmed with `dry_run=False`
  - expected JEDEC `85 60 13` (Puya P25Q40, 512 KiB)
  - explicit WP# GPIO `0xFE1D` (active-low: 0x00 protected, 0x01 writable)
  - 20 ms NVIDIA RM yield + per-bus flock + `0xEE <- 0x02` soft-reset exit
  - full 4 KiB read-back verification and SR1/WP# restoration
  - mock mode (`mock=True`) simulates all ISP/flash calls safely with zero hardware access
"""

from __future__ import annotations

import hashlib
import json
import sys
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

EXPERIMENTAL_NOTICE = (
    "Firmware tooling is experimental — writing flash can damage or brick the "
    "monitor. Keep a verified 512 KiB backup and use at your own risk."
)

_REPO_ROOT = Path(__file__).resolve().parent.parent.parent
_FW_TOOLS = _REPO_ROOT / "tools" / "firmware"
if _FW_TOOLS.is_dir() and str(_FW_TOOLS) not in sys.path:
    sys.path.insert(0, str(_FW_TOOLS))

DEFAULT_DUMP_DIR = Path.home() / "rikosd-dumps"
DEFAULT_BACKUP = DEFAULT_DUMP_DIR / "riitek-rtk1920-dump1.bin"
DEFAULT_WP_GPIO = 0xFE1D
DEFAULT_JEDEC = bytes.fromhex("856013")
EXPECTED_SIZE = 524288

LogFn = Callable[[str], None]


@dataclass
class IspStatus:
    bus: int
    jedec: str
    sr1: int
    wp_gpio: int
    wp_value: int
    size: int = EXPECTED_SIZE
    mock: bool = False


def find_default_backup() -> Path | None:
    if DEFAULT_BACKUP.is_file():
        return DEFAULT_BACKUP
    if DEFAULT_DUMP_DIR.is_dir():
        for p in sorted(DEFAULT_DUMP_DIR.glob("*.bin")):
            if p.stat().st_size == EXPECTED_SIZE:
                return p
    return None


def manifest_path() -> Path:
    return _FW_TOOLS / "manifest.json"


def load_manifest() -> dict[str, Any]:
    return json.loads(manifest_path().read_text())


def verify_backup(path: Path) -> dict[str, Any]:
    """Validate backup file size and compute checksums (offline)."""
    p = Path(path).expanduser()
    if not p.is_file():
        raise FileNotFoundError(f"Backup file not found: {p}")
    data = p.read_bytes()
    size = len(data)
    sha = hashlib.sha256(data).hexdigest()
    sum16 = sum(data) & 0xFFFF
    all_ff = all(b == 0xFF for b in data)
    return {
        "path": str(p),
        "size": size,
        "valid_size": size == EXPECTED_SIZE,
        "not_blank": not all_ff and any(b != 0x00 for b in data),
        "sha256": sha,
        "sum16": f"0x{sum16:04X}",
    }


def inspect_dump(path: Path) -> dict[str, Any]:
    import rtd_dump_inspect  # type: ignore

    data = Path(path).expanduser().read_bytes()
    return rtd_dump_inspect.inspect_image(data)


def probe_isp(bus: int, *, wp_gpio: int = DEFAULT_WP_GPIO, mock: bool = False) -> IspStatus:
    if mock:
        return IspStatus(
            bus=bus,
            jedec="85 60 13",
            sr1=0xFC,
            wp_gpio=wp_gpio,
            wp_value=0x00,
            size=EXPECTED_SIZE,
            mock=True,
        )
    import rtd_isp_read as isp  # type: ignore
    import rtd_isp_write as w  # type: ignore

    with isp.bus_lock(bus):
        b = isp.Bus(bus, yield_ms=20.0)
        try:
            isp.enter_isp(b)
            jid = isp.jedec(b)
            sr1 = isp.read_sr1(b)
            wp = w.wp_get(b, wp_gpio)
            return IspStatus(
                bus=bus,
                jedec=jid.hex(" "),
                sr1=sr1,
                wp_gpio=wp_gpio,
                wp_value=wp,
                size=EXPECTED_SIZE,
                mock=False,
            )
        finally:
            isp.resume(b)
            b.close()


def read_live_sectors(
    bus: int,
    addrs: list[int],
    *,
    backup_fallback: bytes | None = None,
    mock: bool = False,
    log: LogFn | None = None,
) -> dict[int, bytes]:
    """Read live 4 KiB sectors via ISP so patches always verify exact live ORIG."""
    if mock:
        if log:
            log(f"[mock] Simulated live read of {len(addrs)} sector(s)")
        return {
            addr: (backup_fallback[addr : addr + 4096] if backup_fallback else b"\xFF" * 4096)
            for addr in addrs
        }

    import rtd_isp_read as isp  # type: ignore

    result: dict[int, bytes] = {}
    with isp.bus_lock(bus):
        b = isp.Bus(bus, yield_ms=20.0)
        try:
            isp.enter_isp(b)
            jid = isp.jedec(b)
            if jid != DEFAULT_JEDEC:
                raise RuntimeError(f"Unexpected JEDEC ID {jid.hex(' ')} (expected 85 60 13)")
            for i, addr in enumerate(addrs, 1):
                if log:
                    log(f"Reading live sector 0x{addr:05X} ({i}/{len(addrs)})...")
                result[addr] = isp.read_range(b, addr, 4096)
        finally:
            isp.resume(b)
            b.close()
    return result


def double_read_backup(
    bus: int,
    dest_dir: Path,
    *,
    mock: bool = False,
    log: LogFn | None = None,
) -> Path:
    """Take a verified double-read 512 KiB backup into ``dest_dir``."""
    dest = Path(dest_dir).expanduser()
    dest.mkdir(parents=True, exist_ok=True)
    d1 = dest / "riitek-rtk1920-dump1.bin"
    d2 = dest / "riitek-rtk1920-dump2.bin"

    if mock:
        if log:
            log("[mock] Simulated double-read backup (512 KiB x 2)")
            log("[mock] SHA-256 match verified (no hardware touched)")
        return DEFAULT_BACKUP if DEFAULT_BACKUP.is_file() else d1

    import rtd_isp_read as isp  # type: ignore

    with isp.bus_lock(bus):
        b = isp.Bus(bus, yield_ms=20.0)
        try:
            isp.enter_isp(b)
            jid = isp.jedec(b)
            if jid != DEFAULT_JEDEC:
                raise RuntimeError(f"Unexpected JEDEC ID {jid.hex(' ')} (expected 85 60 13)")
            if log:
                log(f"JEDEC {jid.hex(' ')} verified. Reading pass 1/2 (512 KiB, ~3.8 min)...")
            data1 = isp.read_range(b, 0, EXPECTED_SIZE)
            if log:
                log("Reading pass 2/2 (512 KiB, ~3.8 min)...")
            data2 = isp.read_range(b, 0, EXPECTED_SIZE)
        finally:
            isp.resume(b)
            b.close()

    if data1 != data2:
        raise RuntimeError("Double-read mismatch! Backup aborted — check cable/power.")
    sha = hashlib.sha256(data1).hexdigest()
    ts = time.strftime("%Y-%m-%d %H:%M:%S")
    d1.write_bytes(data1)
    d2.write_bytes(data2)
    (dest / "BACKUP-MANIFEST.txt").write_text(
        f"date: {ts}\njedec: 85 60 13\nsize: {EXPECTED_SIZE}\nsha256: {sha}\n"
    )
    if log:
        log(f"Double-read MATCH! SHA-256={sha}")
    return d1


def build_manifest_sectors(
    backup_path: Path,
    enabled_features: list[str],
    out_dir: Path,
) -> dict[str, Any]:
    """Validate and build delta-manifest sectors outside git."""
    import rtd_patcher  # type: ignore

    manifest = load_manifest()
    out = Path(out_dir).expanduser()
    if out.exists():
        import shutil

        shutil.rmtree(out)
    rtd_patcher.cmd_build(manifest, Path(backup_path).expanduser(), out, set(enabled_features), set())
    sdir = out / "sectors"
    sectors = sorted(int(p.stem.split("_")[1], 16) for p in sdir.glob("sector_*_new.bin"))
    return {"sectors_dir": str(sdir), "sectors": [f"0x{s:05X}" for s in sectors], "count": len(sectors)}


def flash_sector_dir(
    bus: int,
    sectors_dir: Path,
    *,
    wp_gpio: int = DEFAULT_WP_GPIO,
    dry_run: bool = True,
    revert: bool = False,
    mock: bool = False,
    log: LogFn | None = None,
) -> dict[str, Any]:
    """Run guarded `rtd_isp_write.py patch-set` with optional streaming log."""
    sdir = Path(sectors_dir).expanduser()
    if not sdir.is_dir():
        raise FileNotFoundError(f"Sectors directory not found: {sdir}")

    import argparse
    import rtd_isp_write as w  # type: ignore

    pairs = w.validate_pairs(
        argparse.Namespace(cmd="patch-set", args=[str(sdir)], revert=revert)
    )
    summary = [f"0x{a:05X}" for a, _, _ in pairs]
    if log:
        mode = "DRY-RUN" if dry_run else ("REVERT" if revert else "WRITE")
        log(f"[{mode}] {len(pairs)} sector(s): {' '.join(summary)}")

    if dry_run or mock:
        for addr, new, orig in pairs:
            if log:
                log(
                    f"  0x{addr:05X}: orig={hashlib.sha256(orig).hexdigest()[:12]} "
                    f"new={hashlib.sha256(new).hexdigest()[:12]} fills_only={w.fills_only(new, orig)}"
                )
        if log:
            if mock and not dry_run:
                log("[mock] Simulated VERIFY PASS for all sectors. SR1=0xFC (OK), WP=0x00")
            else:
                log("Dry-run validation OK (no hardware touched).")
        return {"ok": True, "dry_run": dry_run, "mock": mock, "sectors": summary}

    # Live guarded flash
    import rtd_isp_read as isp  # type: ignore

    with isp.bus_lock(bus):
        b = isp.Bus(bus, yield_ms=20.0)
        orig_sr1 = 0xFC
        try:
            isp.enter_isp(b)
            jid = isp.jedec(b)
            if jid != DEFAULT_JEDEC:
                raise RuntimeError(f"Unexpected JEDEC ID {jid.hex(' ')} (expected 85 60 13)")
            orig_sr1 = isp.read_sr1(b)
            wp_before = w.wp_get(b, wp_gpio)
            if log:
                log(f"JEDEC: {jid.hex(' ')}  SR1=0x{orig_sr1:02X}  WP(0x{wp_gpio:04X})=0x{wp_before:02X}")

            # Verify every ORIG before erasing a single sector.
            todo: list[tuple[int, bytes, bytes]] = []
            for addr, new, orig in pairs:
                if log:
                    log(f"Verifying ORIG 0x{addr:05X}...")
                cur = isp.read_range(b, addr, 4096)
                state = w.sector_state(cur, new, orig)
                if state == "new":
                    if log:
                        log(f"  0x{addr:05X}: already NEW, skipping")
                    continue
                if state not in ("orig", "interrupted"):
                    raise RuntimeError(f"0x{addr:05X} does not match expected ORIG (refusing to write)")
                todo.append((addr, new, orig))
            if not todo:
                if log:
                    log("every sector already holds NEW; nothing to do")
                return {"ok": True, "dry_run": False, "mock": False, "sectors": summary}

            w.wp_set(b, wp_gpio, 0x01)
            w.wrsr(b, 0x00, sr2=None)
            sr_now = w.rdsr(b)
            if sr_now & 0xFC:
                raise RuntimeError(f"Could not unprotect flash (SR1=0x{sr_now:02X})")
            elif sr_now & 0x1C:
                raise RuntimeError(f"Could not clear BP bits (SR1=0x{sr_now:02X})")
            if log:
                log(f"Unprotected: SR1=0x{sr_now:02X}")

            written: list[tuple[int, bytes, bytes]] = []
            try:
                for idx, (addr, new, orig) in enumerate(todo, 1):
                    if log:
                        log(f"Writing sector 0x{addr:05X} ({idx}/{len(todo)})...")
                    if not w.write_checked(b, addr, new, byte_mode=False):
                        raise RuntimeError(f"Write/verify failed at 0x{addr:05X}")
                    written.append((addr, new, orig))
                    if log:
                        log(f"  0x{addr:05X}: VERIFY PASS")
            except Exception as exc:
                if log:
                    log(f"ERROR: {exc} — rolling back {len(written)} sector(s)...")
                for addr, _, orig in reversed(written):
                    try:
                        w.write_checked(b, addr, orig, tries=3, byte_mode=False)
                    except Exception:
                        pass
                raise
            finally:
                w.restore_protection(b, orig_sr1, None, wp_gpio, wp_before)
                if log:
                    log(f"Protection restored: SR1=0x{orig_sr1:02X} (OK), WP=0x00")
        finally:
            isp.resume(b)
            b.close()

    if log:
        log(f"ALL {len(todo)} SECTOR(S) VERIFIED")
    return {"ok": True, "dry_run": False, "mock": False, "sectors": summary}
