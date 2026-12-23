# Hardware notes

## Tested on

- Riitek 15.6" 1080p portable monitor (EDID `RTK` `0x1920`, stock Realtek
  scaler firmware, RealTek DDC controller `0x09`).
- NVIDIA GTX 1050 Mobile (`nvidia` 580 drivers), HDMI, `/dev/i2c-9`.
- Debian/Ubuntu, Python 3.14, PyGObject, GTK 4 + libadwaita, GTK 3, GNOME
  Wayland + XWayland.

The VCP table and safety rules are tuned for this firmware. Other
Realtek-based portable monitors may share many controls but are untested —
use `--mock`, `rikosd caps` and `rikosd probe` to explore them safely.

Initial hardware/DDC findings are documented in
[`FINDINGS.md`](../FINDINGS.md); raw captures are in
[`captures/`](../captures).

## Verified controls on this monitor

| VCP | Control | Observed | Notes |
|---|---|---|---|
| `0x10` | Brightness | `100 / 100` % | safe write verified |
| `0x12` | Contrast | `100 / 100` % | |
| `0x87` | Sharpness | `2 / 4` | |
| `0x62` | Volume | `14 / 100` % | undeclared in capabilities |
| `0x14` | Color preset | User 1 (`0x0B`) | sRGB, Native, 5000K, 6500K, 7500K, 9300K, User 1 |
| `0x0C` | Color temperature | 6500 K (`35`, max `63`) | read-only; 3000 K + value × 100 K |
| `0x16/0x18/0x1A` | RGB gain | `50 / 100` | |
| `0x6C/0x6E/0x70` | RGB black level | `80 / 100` | undeclared in capabilities |
| `0xCC` | OSD language | English (`0x02`) | zh-TW, en, fr, de, ja, es, zh-CN |
| `0x60` | Input source | HDMI-1 (`0x11`) | locked behind `--force` |
| `0xD6` | Power mode | DPM On, DPMS Off | locked behind `--force` |
| `0xCA` | OSD/button control | `0x0001` | locked behind `--force` |

Unsupported/broken on this unit: `0xC0` (malformed response reusing stale
buffer), `0x7E` (firmware hardcodes length `0x89` instead of `0x88` — see
[Firmware memory map](firmware-map.md#get-vcp-ccase-table-0x55073-36-entries)),
`0xFD`/`0xFF` unsupported. Note: `0xAC` encodes H-frequency in Hz split across
`max` (high 16 bits) and `current` (low 16 bits), e.g. `(1 << 16) | 1964 =
67500 Hz`. Identity reads (`0xC8` RealTek `0x09`, `0xC9` firmware `0.1`, `0xDF`
VCP `2.2`, `0xB6` LCD, `0xB2` RGB vertical stripe, panel type, etc.) are shown
by `rikosd info` and `status --all`.

## Limitations and notes

- The monitor's internal OSD/firmware is unchanged; the factory OSD is what
  the monitor's own buttons bring up (VCP `0xCA` reports OSD disabled, button
  events enabled).
- Stock firmware declares only 28 VCPs and the capabilities read is slow
  (~2 s, 10-char fragments), hence the on-disk cache. It also declares
  nonexistent inputs for `0x60`.
- Volume (`0x62`) and RGB black levels (`0x6C/0x6E/0x70`) work but are absent
  from the advertised capabilities.
- GUI requires GTK 4 + libadwaita. CLI-only usage has no GUI dependencies.
- Touchscreen input was not enumerated in the HDMI-only hookup; connect the
  USB touch cable or use a full-feature USB-C connection to inspect it.
- `/dev/i2c-*` permissions are temporary until the udev rule is installed
  ([Installation](installation.md#permissions)).

## Firmware phase (experimental, live-verified 2026-12-23)

> **EXPERIMENTAL:** firmware writes can damage or brick the monitor. Keep an
> off-device copy of a verified 512 KiB backup and use these tools at your own
> risk.

Backup, memory map, `WP#` (`0xFE1D`), `fix_7e`, Linear/GitHub Dark OSD palette,
EDID/caps upgrades, OSD polish, black no-signal/sleep background
(`no_signal_black`), and the 16-frame full-color `24×7` (`288×126 px`) Bank 5
delta-span boot animation are all live-verified; stock
OSD is restored, and dumps/derived `sectors/` stay outside git
(`~/rikosd-dumps/`). RikOSD ships the **experimental** guarded tooling via
`rikosd fw` and the GUI **Firmware** tab (dry-run by default, verified backup
required, JEDEC `85 60 13`, `WP#` `0xFE1D`, live ORIG verification, read-back
verify, rollback and `SR1`/`WP#` restore). Details:
[Firmware research](firmware.md), [Firmware memory map](firmware-map.md), and
[Firmware tooling](../tools/firmware/README.md).

Still useful for completeness:

1. Photograph and identify the scaler marking, SPI flash package/part number,
   panel label, touch controller/flex and button board.
2. Keep multiple copies of the verified double-read 512 KiB flash backup.
3. Treat unverified third-party ISP tools/community images as off-limits for
   flashing on this unit.
4. Day-to-day controller/CLI use remains standard DDC/CI with no firmware
   writes; Boot Animation Studio works in **Bank 5** (Bank 6 execution via
   `0:022C`/`0:1A60` did not run on live hardware).
