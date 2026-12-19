# Riitek 15.6" touchscreen portable monitor — initial findings

Date: 2026-12-19
Connection at capture time: laptop HDMI -> monitor mini-HDMI (no USB touch device enumerated).

## Link / connection

- DRM connector: `card0-HDMI-A-1` (NVIDIA GP107M / GTX 1050 Mobile, `nvidia` driver)
- Mode: 1920x1080 @ 60 Hz, DTD reports 344 mm x 195 mm
- HDMI audio present (stereo LPCM)
- DDC/CI I2C bus: `/dev/i2c-9` (`NVIDIA i2c adapter 6 at 1:00.0`)

## EDID (captured live via I2C and sysfs)

- Manufacturer: `RTK` (Realtek)
- Product code: `0x1920` (6432)
- Binary serial: `16843009` = `0x01010101` (Realtek SDK default)
- Product name / serial text: blank
- Manufacture date: 2024, week 0
- EDID 1.3, one CTA-861 extension (1080p/720p/1080i, 2ch LPCM, no HDR metadata)
- Files: `captures/edid-RTK-0x1920.bin`, `captures/edid-decode.txt`

## DDC/CI

- Controller mfg: RealTek (VCP 0xC8 sl=0x09), controller bytes 00 00 00
- Firmware level: 0.1 (VCP 0xC9)
- VCP version: 2.2 (VCP 0xDF)
- Capabilities string model: `RTK`, no model-specific MCCS file
- Captures: `captures/ddcutil-capabilities.txt`, `captures/ddcutil-probe.txt`, `captures/ddcutil-getvcp-all.txt`

### Working controls (read; brightness write verified 95 -> 50 -> 95)

| VCP | Control | Observed value | Notes |
|---|---|---|---|
| 0x10 | Brightness | 95 / 100 | write verified |
| 0x12 | Contrast | 100 / 100 | |
| 0x14 | Color preset | User 1 (0x0B) | values: 0x01 sRGB, 0x02 Native, 0x04 5000K, 0x05 6500K, 0x06 7500K, 0x08 9300K, 0x0B User 1 |
| 0x0C | Color temperature request | 6500 K (35 * 100K + 3000K) | read |
| 0x16/0x18/0x1A | RGB gain | 50 / 50 / 50 (max 100) | |
| 0x62 | Speaker volume | 14 | not declared in capabilities |
| 0x6C/0x6E/0x70 | RGB black level | 80 / 80 / 80 (max 100) | not declared in capabilities |
| 0x87 | Sharpness | 2 / 4 | |
| 0xCC | OSD language | English (0x02) | values: 0x01 zh-TW, 0x02 en, 0x03 fr, 0x04 de, 0x06 ja, 0x0A es, 0x0D zh-CN |
| 0x60 | Input source | HDMI-1 (0x11) | do not switch blindly; firmware advertises nonexistent VGA/DVI/DP/HDMI-2 sources |
| 0xD6 | Power mode | DPM On, DPMS Off | values 0x01, 0x04, 0x05 |
| 0xCA | OSD/Button control | sl=0x01, sh=0x00 | host power control unsupported; value is stock Realtek default |
| 0x52 | Active control | 0x00 | |
| 0xAC/0xAE | H/V frequency | 1964 (bogus-looking) / 60.00 Hz | |
| 0xB2/B6 | Subpixel / panel type | RGB vertical stripe / LCD | |
| 0xC6 | Application enable key | 0x005A | |
| 0xF1 | Manufacturer-specific | 0x0001 (mh=ff ml=ff sh=00 sl=01) | unknown meaning |

Unsupported/broken: 0xC0 usage time (returns malformed response), 0x7E trapezoid (timeout), no HDR/overdrive/aspect/OSD-timeout/gamma controls.

## Interpretation

- Strongly consistent with a stock generic Realtek RTD2556 / RTD2555-class scaler firmware.
- Exact scaler part, SPI flash and panel model still require opening the unit (or a successful ISP read).
- Touch controller is not on USB in the current HDMI-only hookup; plug in the touch USB cable / full-feature USB-C connection to inspect it.

## Next steps

1. Host-side custom OSD overlay using DDC/CI for real controls (safe, reversible). **Done:** see `README.md` — RikOSD provides the CLI, GTK4 controller app, GTK3 OSD daemon, and packaging/install scripts in this repository.
2. Firmware route: identify scaler + SPI flash + panel; full backup before any write. Community RTD tools target RTD2556/JG2555TB, with a Windows-only HDMI GFX-I2C ISP path on NVIDIA GPUs (`Dizi0/RTD-Firmwares`, `roufsweb/portable-display`). Treat ISP-over-HDMI as unverified on this exact unit until identified/backed up. Research notes, access paths, backup procedure and teardown checklist: [`docs/firmware.md`](docs/firmware.md) (research only; RikOSD does not implement ISP/flash tools).
3. Temporary I2C permissions (`chmod a+rw /dev/i2c-8 /dev/i2c-9`) reset on reboot; install a udev rule / i2c group for persistence with `sudo scripts/install-udev.sh`.
