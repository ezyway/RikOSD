# Firmware Tooling (`tools/firmware/`)

Standalone tools for offline analysis, 8051 patching, OSD VLC assets, and
guarded ISP access on the **Riitek `RTK 0x1920`** (Realtek RTD2556-class scaler,
Puya `P25Q40`-class 512 KiB SPI flash, JEDEC `85 60 13`).

> **Keep all firmware images, derived `sectors/` folders, and decoded OEM
> logo PNGs strictly outside this repository** (e.g. `~/rikosd-dumps/`).
> See [`docs/firmware-map.md`](../../docs/firmware-map.md) for the mapped layout.

## Tools

| File | Access | Purpose |
|---|---|---|
| `rtd_dump_inspect.py` | Offline | Inspect a local dump: checksums (`sum16`/`sum32`/SHA-256), bank slack, bank-switch stubs, EDIDs, MCCS caps, Bank 7 FlashDB |
| `rtd_osd_vlc.py` | Offline | Inspect, decode, encode, and round-trip Realtek VLC OSD tile blobs (`--png` needs Pillow; keep PNGs outside git) |
| `asm8051.py` | Offline | Two-pass 8051 assembler for small firmware patches (MIT) |
| `dis8051.py` | Offline | Compact 0-based bank 8051 disassembler (`dis8051.py BACKUP.bin BANK:ADDR [COUNT]`, MIT) |
| `emu8051.py` | Offline | Minimal 8051 emulator for testing patch code with stubbed firmware calls (MIT) |
| `manifest.json` | Delta | Delta-only patches (`fix_7e`, OSD palettes, boot logos/animation, caps, EDID, OSD polish, `no_signal_black`) — new bytes + SHA-256 of originals only |
| `rtd_patcher.py` | Offline | Delta-only manifest checker & builder (`manifest.json` stores only new bytes + SHA-256 of expected originals, MIT) |
| `rtd_isp_read.py` | Live (read-only) | Read-only ISP `0x4A` JEDEC/SR1 reader and double-read flash dumper (20 ms NVIDIA yield, `i2c-bus-N.lock`, `0xEE <- 0x02` exit) |
| `rtd_isp_write.py` | Live (guarded) | 4 KiB sector writer — **dry-run by default**; requires `--write`, JEDEC `85 60 13`, and explicit `--wp-gpio` (or `--no-wp-gpio`) |

## Quick examples (offline, safe)

```bash
# Inspect your local backup (never commit it)
python3 tools/firmware/rtd_dump_inspect.py ~/rikosd-dumps/riitek-rtk1920-dump1.bin

# Disassemble the DDC/CI Get VCP 0x7E handler in Bank 5
python3 tools/firmware/dis8051.py ~/rikosd-dumps/riitek-rtk1920-dump1.bin 5:5208 10

# Inspect all 7 Bank 4 VLC OSD blobs and verify codec round-trip
python3 tools/firmware/rtd_osd_vlc.py inspect ~/rikosd-dumps/riitek-rtk1920-dump1.bin 0x42166 --count 7
python3 tools/firmware/rtd_osd_vlc.py roundtrip ~/rikosd-dumps/riitek-rtk1920-dump1.bin 0x43D6D

# Check / build a delta manifest (outputs stay outside git)
python3 tools/firmware/rtd_patcher.py --manifest /path/to/manifest.json check ~/rikosd-dumps/riitek-rtk1920-dump1.bin
```

## Safety gates in `rtd_isp_write.py`

1. **Dry-run by default:** `unprotect-test`, `patch`, and `patch-set` refuse
   to touch hardware unless `--write` is passed.
2. **Confirmed WP# GPIO pin required explicitly:** PCB800869 uses `FE02` and
   RTD2795 uses `1036`/`FE26`; Bank 1 disassembly (`1:E335` / `1:E2F9`)
   confirms **`0xFE1D`** (active-low: `0x00` protected, `0x01` writable) on
   `RTK 0x1920`. Mutating commands still require explicit
   `--wp-gpio 0xFE1D` (or `--no-wp-gpio`).
3. **No blind `0x35` (SR2) reads:** some SPI chips interpret `0x35` as quad-I/O
   mode and go dark until power-cycled. Pass `--sr2` only after verifying the
   exact flash datasheet.
4. **Full rollback & restoration:** verifies `ORIG`, checks erased blank state,
   verifies read-back, rolls back on failure, restores `SR1` (and WP# if set),
   and exits via `0xEE <- 0x02` (never `0x6F <- 0x00`).

## Attribution

- `asm8051.py`, `dis8051.py`, `emu8051.py`, and the base logic of
  `rtd_patcher.py` and `rtd_isp_write.py` are adapted from
  [`patapovich/pcb800869-rtd2556vd`](https://github.com/patapovich/pcb800869-rtd2556vd)
  under the **MIT License** — see [`LICENSE-pcb800869-MIT`](LICENSE-pcb800869-MIT).
- `rtd_isp_read.py`, `rtd_dump_inspect.py`, and `rtd_osd_vlc.py` are authored
  for RikOSD (GPL-3.0). No code was copied from repositories without an
  explicit license.
