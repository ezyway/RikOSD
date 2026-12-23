# Firmware research and backup prep

> **EXPERIMENTAL:** the Firmware Lab, Boot Animation Studio and `rikosd fw`
> tooling are experimental. Writing SPI flash can damage or brick the monitor.
> Keep an off-device copy of a verified 512 KiB backup and use these tools at
> your own risk. All firmware writes are dry-run by default unless explicitly
> confirmed.

> **Status (2026-12-23): backup, mapping, `fix_7e`, Linear/GitHub Dark OSD palette, caps/EDID upgrades, OSD polish, stock OSD restored, black no-signal background, and 16-frame Bank 5 delta-span boot animation all live-verified.**
> A byte-identical double-read 512 KiB SPI flash backup (`P25Q40`-class, JEDEC
> `85 60 13`, `SR1=0xFC`, `WP#` GPIO `0xFE1D`) was taken over HDMI ISP slave
> `0x4A` and is stored **outside git** in `~/rikosd-dumps/` (with an off-device
> copy). All live reversible patches are verified and protection-restored
> (`SR1=0xFC`, `WP=0x00`); the full table and `RikOS`/Bank 6 lessons learned
> live in [Firmware memory map](firmware-map.md). Day-to-day controller/CLI
> use is standard DDC/CI; the experimental Firmware Lab / `rikosd fw`
> commands wrap the guarded dry-run-by-default ISP and patch scripts documented in
> [Firmware tooling](../tools/firmware/README.md).

## What is known and unknown

Known from [EDID/DDC/CI captures](../FINDINGS.md) and `rikosd info`:

- EDID `RTK` `0x1920`, serial `0x01010101`, year 2024, 1920x1080 @ 60 Hz,
  EDID 1.3 + CTA-861.
- RealTek DDC controller `0x09` (`0xC8`), firmware `0.1` (`0xC9`), VCP `2.2`
  (`0xDF`), 28 declared VCPs.
- Behavior and menu values match a stock generic Realtek
  RTD2556/RTD2555-class scaler firmware.

Still **unconfirmed** until teardown or a read-only ISP probe:

| Item | Status |
|---|---|
| Scaler IC marking | Generic Realtek RTD2556 family suspected; exact part/suffix unknown |
| PCB / board | Silkscreen, revision and eDP lane count unknown |
| SPI flash | Part, JEDEC ID, capacity, package and write-protect wiring unknown |
| Panel | Label/model unknown; 1920x1080 60 Hz, 15.6" from EDID |
| Touch / buttons | Touch controller not enumerated in HDMI-only hookup; button board unknown |

## RTD2556 / RTD2556T architecture

The [RTD2556T-EDP-CG datasheet](http://rtddisplay.com/upload/20230718100045.pdf)
describes a monitor controller with an **industrial 8051 (MCS-51) core and
external serial flash**, HDMI 1.4 / DP 1.2 / DVI inputs, and eDP output
(30-pin 2-lane and 40-pin 4-lane options). Firmware resides in the external
SPI flash and is loaded by the 8051 MCU.

Community reverse engineering of **RTD2556 / JG2555TB** boards (PCB800860,
862, 863, 869 family) adds:

- Firmware images use Keil C51 8051 bank switching. Standard production
  images are 851,968 bytes (832 KiB) = 13 banks of 64 KiB; physical flash
  dumps are often 512 KiB or 1 MiB, with unused banks left as `0xFF`.
- One documented layout: bank 00 vectors/runtime, bank 01 video modes, bank 02
  OSD text + HDMI EDID + factory defaults, bank 03 scaler/filter tables, banks
  04–06 HDMI/eDP/I/O, bank 11 gamma/color tables. Treat this as
  reverse-engineering reference, not a confirmed map for this unit.
- ISP lives in the scaler silicon independently of firmware: it is reachable
  while the chip is powered, and the community notes that even a bad firmware
  image does not remove the ISP path.

Entering ISP halts/gates the 8051 MCU, so the display output stops; resetting
the scaler leaves ISP and reboots the monitor from flash. If the flash was not
modified, a power cycle should restore normal boot. This is still disruptive
to a live monitor session.

## ISP and programming access paths

These are the community-documented routes. **None is verified on this exact
unit yet.** Prefer read-only operations until the scaler, flash and backup are
understood.

### Community RTD ISP over DDC (`0x4A`)

The shared Realtek RTD ISP interface from [`awto-au/awto-ddc`](https://github.com/awto-au/awto-ddc)
and [`noobpwnftw/rtd_work`](https://github.com/noobpwnftw/rtd_work):

- 7-bit I2C slave `0x4A` (8-bit write/read `0x94`/`0x95`) on the display DDC
  pins.
- Enter ISP by writing `0x80` to register `0x6F` (ISP enable). SPI commands
  use registers `0x60`/`0x61`/`0x64`–`0x69`, with data through `0x70`;
  JEDEC ID is SPI opcode `0x9F`. Status register is read with `0x05`.
- Writes to `0x6F` need read-modify-write to preserve `isp_en` and status
  bits. Do not exit by writing `0x00` to `0x6F` (community notes report this
  hangs the board); exit via the MCU soft-reset bit in `0xEE` (write `0x02`),
  which reboots the monitor. A power cycle also resets the scaler.
- `awto-ddc` provides read-only identification and probe/dump scripts plus a
  dry-run-by-default sector flasher. Its authors tested on an RTD2795T with a
  1 MiB Macronix flash (JEDEC `C2 20 14`, scaler product code `0xCF2`); the
  scripts' scaler lookup table currently only lists that product code.
  Compatibility with RTD2556/this unit is **not confirmed**.
- `rtd_identify.py <bus> --no-isp` stays in DDC/CI and does not halt the MCU.
  The full `rtd_identify.py <bus>` enters one ISP session to read the scaler
  product code and SPI JEDEC/status, then resets the scaler — screen blanks
  and the monitor reboots. `rtd_isp_probe.py` can dump the SPI flash read-only.
- `rtd_flash_sector.py` defaults to dry-run and covers backup → unprotect →
  erase → program → verify → re-protect → reset, but is a **write** path. Do
  not use it before a verified backup and explicit approval.

### RTDCustomerTool via GPU `GFXI2C` (Windows)

Community guides ([`Dizi0/RTD-Firmwares`](https://github.com/Dizi0/RTD-Firmwares),
[`roufsweb/portable-display`](https://github.com/roufsweb/portable-display))
document Realtek **RTDCustomerTool V3.8** (`RTDTool.exe`) talking ISP over a
GPU's HDMI DDC channel with `Comm_GFXI2C.dll` — no programmer dongle:

- Access method `GFXI2C`; scaler `RTD2556` (or RTD2537T-CG); Graphics Manual →
  NVIDIA (or the active GPU vendor); Multi RT Monitor Select → **User Select**
  and pick the monitor's `\\.\DISPLAYn`. Leaving auto-detect can target the
  wrong display and fail with `Enter Isp Mode fail! ErrorCode:0xA`.
- ISP tab can read the flash (`Read Total`) or program a file; tested by the
  community mainly on RTD2556/JG2555TB boards. Windows-only, vendor-derived
  binaries, unverified on our board.
- The tool's dump/checksum logic is why community images carry a 4-hex-digit
  additive checksum in the filename. None of this has been run on our unit.

### RTDCustomerTool via USB programmer dongle

Hardware ISP dongles (CH341A, FT232H, FX2LP/Realtek USB-I2C) attach to the
monitor's HDMI or VGA DDC pins. [`wbcbz7/RTDTool-Comm-CH341A`](https://github.com/wbcbz7/RTDTool-Comm-CH341A)
provides a DLL shim for CH341A in programmer mode:

- Tested by its author on RTD2556VD portable monitors (e.g. ARZOPA A1S) and
  RTD2660/2662 boards; put `CH341DLL.DLL` next to `RTDTool.exe` and the comm
  DLL in `Comm/`. Community USB-I2C guides recommend 100 kHz for cable
  stability.
- HDMI wiring in that README: SCL pin 15, SDA pin 16, GND pin 17 / shield /
  2 / 5 / 8 / 11. VGA pins differ (SCL 15, SDA 12, GND 5–8, 10). Verify the
  actual board and never assume a random HDMI cable exposes DDC as expected.
- Supply the board from its specified DC input (12 V on PCB800869 boards in
  the community guide) and use HDMI 1 where documented.

### fwupd `realtek-scaler` foreground ISP (Linux)

The upstream [`fwupd` `realtek-scaler` plugin](https://github.com/fwupd/fwupd/tree/main/plugins/realtek-scaler)
uses the DRM connector's DDC channel:

- The scaler answers on 7-bit I2C addresses `0x37` (DDC/CI, vendor opcode
  `0x77`/sub-address `0x71`) and `0x1D` (foreground ISP, status `0x31`, cmd
  `0x33`, data `0x34`; 8-bit addresses `0x6E`/`0x3A`).
- Foreground mode selector `0x03`; firmware is streamed in 32-byte blocks
  with a trailing CRC, the project ID is checked before writing, then the
  scaler is reset (15 s wait).
- It is **quirk-gated**: the current quirk binds `DRM\VEN_DEL&DEV_C927`. This
  monitor enumerates as `DRM\VEN_RTK&DEV_1920` and is handled by `linux_display`.
  The host's fwupd is 2.1.6, older than this plugin (upstream 2.1.11+), and
  there is no firmware CAB for this monitor. Do not blindly add a quirk or
  flash an unrelated firmware.

### Offline SPI flash access

The most self-contained backup path once the unit is open is direct access to
the SPI NOR chip — a clip or, more reliably, desoldering:

- Read the chip marking/package and verify voltage and pinout first (3.3 V
  class NOR; never apply 5 V). A CH341A programmer with `flashrom` (or an
  equivalent SPI reader) can read it independently of the scaler and ISP
  protocol.
- Only read in the preparation stage. If a clip read is unstable or the bus is
  shared/back-powered, stop and desolder. Desoldering requires hot-air /
  rework skill and carries board-damage risk, so practice and ESD care matter.
- Offline access is also the recovery route if a firmware write ever fails and
  the software ISP path is unavailable.

## SPI flash and firmware layout notes

- Chip candidates seen on similar Realtek boards: Winbond `W25Qxx`, GigaDevice
  `GD25Qxx`, Macronix `MX25Lxx` (the `awto-ddc` test unit had a 1 MiB Macronix
  with JEDEC `C2 20 14`). Do not guess capacity from a firmware filename:
  JEDEC capacity byte `n` means `1 << n` bytes, and images can be much smaller
  than the physical flash.
- Community RTD2556/JG2555TB production images are model/panel/board-specific:
  832 KiB / 13-bank images, some 512 KiB images, and 1 MiB physical dumps with
  trailing `0xFF` banks are all documented. Bank offsets and default settings
  differ between firmware variants.
- **Never flash another board's firmware** just because it is also an RTD2556.
  Wrong panel timings, eDP lane count (30-pin 2-lane vs 40-pin 4-lane),
  backlight or power-sequencing configuration can fail to boot, blank the
  display, or drive the panel incorrectly. There is no known public stock
  image verified for the Riitek `RTK 0x1920` yet.
- SPI flash status registers may have block-protect (`BP`) bits and `SRP0`
  set; board `WP#` may be tied to a scaler GPIO. Community tools unprotect via
  the scaler and may need chip-specific handling. Unknown chips or unexpected
  status/erase behavior are a stop condition, not a reason to force writes.
- Firmware dumps in community repositories are third-party/vendor-derived and
  have unclear licensing. Do not add them to this GPL-3.0 repository.

## Backup procedure (required before any write)

1. **Teardown and identify** using the checklist below; record photos,
   markings, board revision, panel model and connector type.
2. **Choose a read path.** Prefer offline flash read once identified. A
   read-only ISP session is an alternative only after explicit go-ahead;
   expect the screen to blank and the monitor to reboot.
3. **Dump the full flash twice**, independently (reconnect/re-read for the
   second dump), capturing the JEDEC/ID log. With an offline programmer the
   read-only shape is:

   ```bash
   flashrom -p ch341a_spi -r riitek-dump1.bin
   flashrom -p ch341a_spi -r riitek-dump2.bin
   sha256sum riitek-dump1.bin riitek-dump2.bin
   ```

   The exact programmer flag depends on hardware; `flashrom` is not installed
   on the current host. If using `awto-ddc` instead, run only its read-only
   scripts (`rtd_identify.py <bus>`, then
   `rtd_isp_probe.py <bus> --enter-isp --dump out.bin`), never the sector
   flasher — and confirm they actually work with this scaler first.
4. **Validate before trusting the backup:** both dumps have the same size and
   identical SHA-256; the size matches the JEDEC capacity; content is not all
   `0x00`/`0xFF`; JEDEC ID, size, SHA-256, board/flash/panel markings and tool
   versions are recorded. If a clip read is inconsistent, stop and improve
   the connection or desolder — do not write.
5. **Keep multiple copies** off-device (e.g. original local copy plus an
   external/offline copy), unchanged and ideally read-only. Keep dumps out of
   this public git repository.
6. **Only then** consider an optional patch or reflash, with the exact matching
   board/panel/EDID configuration, checksum verification, read-back check and
   an explicit go-ahead. Matching restore backup at hand before any erase.

Current host readiness: `fwupd` 2.1.6 is too old for the `realtek-scaler`
plugin; `flashrom`, `ddcutil`, `edid-decode` and a CH341A are not on PATH (the
repo's optional `.tools/` unpack may cover `ddcutil`/`edid-decode`). The
`awto-ddc` scripts are not vendored here and would need a separate checkout.

## Teardown checklist

- [ ] Photograph all sides, labels, serial/model sticker before disassembly.
- [ ] Board silkscreen/model/revision (e.g. PCB800xxx), date codes, connectors.
- [ ] Scaler IC marking, package, crystal, nearby test points/headers.
- [ ] SPI flash IC marking, package (SOIC-8, WSON-8, …), pin 1, voltage,
      `WP#`/`HOLD#` routing and any test pads.
- [ ] eDP panel connector: 30-pin 2-lane vs 40-pin 4-lane; panel label, model
      and backlight connection; do not force or crease the flex.
- [ ] Buttons/keypad board, speakers, USB-C/mini-HDMI port wiring, USB hub.
- [ ] Touch controller marking/flex. It was not enumerated in the HDMI-only
      hookup; connect the USB touch cable or full-feature USB-C to inspect.
- [ ] ESD-safe workspace, labeled screws/connectors, no power while removing
      boards, and keep the panel face protected.

## Staged plan and stop gates

| Stage | Action | Gate before going further |
|---|---|---|
| 0. Research | This document; no hardware changes | Complete |
| 1. Teardown | Photos, markings, board/panel/flash identification | Scaler, flash, panel and board recorded |
| 2. Read-only probe | DDC-only info first; if approved, one ISP ID session for scaler + JEDEC/status | Hardware matches a documented path and display recovers after reset/power-cycle |
| 3. Full backup | Two independent matching dumps, JEDEC/logs, SHA-256, off-device copies | Mandatory gate before **any** write |
| 4. Optional change | Only with verified backup + exact board/panel match + checksums + explicit approval | Read-back verification and successful boot; otherwise restore backup |
| 5. Recovery | Re-enter ISP or use offline flash access; last resort is the community flash-line boot-race technique | Never needed so far; exact board research required before attempting |

Day-to-day RikOSD use is standard DDC/CI. The optional experimental firmware
tools remain separate from normal controls and require the gates above.

## Safety and recovery notes

- ISP mode halts the MCU and blanks the display. A reset or power cycle should
  restore normal boot while the flash is untouched. Do not exit ISP by writing
  `0x00` to `0x6F`; use the scaler reset pathway.
- Power loss, a wrong image or a failed erase can leave the board unable to
  boot until restored via ISP or an offline programmer. Have the backup and a
  recovery plan ready first.
- Never flash a firmware image without confirming it was built for this exact
  board/panel; an RTD2556-compatible dump from another monitor is not enough.
- Use only 3.3 V-class SPI tooling, avoid back-powering the board, and never
  clip a flash while the monitor is powered unless the procedure explicitly
  accounts for it.
- If the monitor misbehaves after any firmware experiment, stop and restore
  the original backup. The noobpwnftw note about shorting flash pins to
  prevent a valid boot and racing ISP is a last-resort community technique —
  high-risk and untested on this monitor.

## Community tools and sources

| Source | What it provides | Caveats for this unit |
|---|---|---|
| [RTD2556T-EDP-CG datasheet](http://rtddisplay.com/upload/20230718100045.pdf) | Official 8051 + external serial flash, input/output overview | PDF host is slow/flaky; part suffix still unconfirmed |
| [`awto-au/awto-ddc`](https://github.com/awto-au/awto-ddc) · [RTD protocol notes](https://github.com/awto-au/awto-ddc/blob/main/docs/reversing/realtek-rtd/README.md) | Python `rtd_identify.py`, `rtd_isp_probe.py`, `rtd_flash_sector.py`, read-only dump at `0x4A` | Tested on RTD2795T (1 MiB Macronix), not RTD2556; needs review before live use |
| [`Dizi0/RTD-Firmwares`](https://github.com/Dizi0/RTD-Firmwares) · [memory map](https://github.com/Dizi0/RTD-Firmwares/blob/main/docs/memory_map.md) · [flashing guide](https://github.com/Dizi0/RTD-Firmwares/blob/main/docs/flashing_guide.md) | RTDCustomerTool V3.8, `GFXI2C`/dongle workflows, 832 KiB bank layout, repair notes | Windows vendor binaries, community claims, model-specific firmware; no verified Riitek image |
| [`roufsweb/portable-display`](https://github.com/roufsweb/portable-display) | Origin of direct-GPU HDMI `GFXI2C` method and NVIDIA multi-monitor `ErrorCode:0xA` fix | Credit/reference; verify against actual RTDTool version |
| [`wbcbz7/RTDTool-Comm-CH341A`](https://github.com/wbcbz7/RTDTool-Comm-CH341A) | CH341A comm-DLL shim for RTDTool V3.8 with HDMI/VGA pinout | Tested on RTD2556VD/RTD266x boards; Windows DLLs, hardware wiring must be checked |
| [`fwupd` `realtek-scaler`](https://github.com/fwupd/fwupd/tree/main/plugins/realtek-scaler) | Upstream Linux foreground ISP (`0x37`/`0x1D`, 32-byte blocks, CRC, project ID) | Quirk-gated for other devices; not enabled for RTK `0x1920`; host fwupd too old |
| [`noobpwnftw/rtd_work`](https://github.com/noobpwnftw/rtd_work) | RTD2775QT/RTD2721C firmware RE, ISP register notes, FX2LP dongle, recovery discussion | Different scaler families; valuable protocol/recovery reference, not a ready RTD2556 tool |
| [`floppes/RTD266xFlash`](https://github.com/floppes/RTD266xFlash) | RTD266x ISP/flash programmer reference (Arduino + Linux) | Older RTD266x family; protocol concepts only |
