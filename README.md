# RikOSD

[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![tests](https://github.com/ezyway/RikOSD/actions/workflows/tests.yml/badge.svg)](https://github.com/ezyway/RikOSD/actions/workflows/tests.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Platform: Linux](https://img.shields.io/badge/platform-Linux-lightgrey.svg)](#requirements)

Linux controller app and custom OSD overlay for the **Riitek 15.6" 1080p
portable monitor** (EDID `RTK` / product `0x1920`, stock Realtek scaler
firmware). It talks DDC/CI directly to `/dev/i2c-N` — no `ddcutil` needed at
runtime — and provides:

- a **CLI** for reading, setting, watching and probing VCP controls,
- a **GTK4 / libadwaita controller app** (Controls, Color, Info, Explore),
- a **custom OSD overlay daemon** (GTK3 on X11/XWayland) with rounded cards,
  progress bars, icons and auto-hide,
- a **mock monitor** so everything can be tried without hardware.

Initial hardware/DDC findings are documented in [`FINDINGS.md`](FINDINGS.md);
raw captures are in [`captures/`](captures).

> This is the host-side phase. Monitor firmware is untouched. See
> [Firmware / teardown phase](#firmware--teardown-phase) for what comes next.

---

## Screenshots

| Controls | Color |
|---|---|
| ![Controls page](docs/screenshots/controls.png) | ![Color page](docs/screenshots/color.png) |
| **Info** | **Explore** |
| ![Info page](docs/screenshots/info.png) | ![Explore page](docs/screenshots/explore.png) |

![Custom OSD card showing Brightness 95%](docs/screenshots/osd.png)

---

## Quick start

```bash
# Everything works without the monitor using the built-in mock:
./bin/rikosd --mock info
./bin/rikosd --mock status
./bin/rikosd --mock set brightness 80
./bin/rikosd --mock gui

# With the monitor connected:
./bin/rikosd buses                 # list I2C adapters and access
./bin/rikosd info                  # EDID, controller, firmware, capabilities
./bin/rikosd status                # current values of all controls
./bin/rikosd get brightness
./bin/rikosd set brightness 80 --osd
./bin/rikosd adjust brightness -5 --osd
./bin/rikosd osd demo              # show sample OSD cards on the monitor
./bin/rikosd gui                   # launch the controller app
```

### Requirements

- Linux with `i2c-dev`, and read/write access to the monitor's `/dev/i2c-N`
  (see [Permissions](#permissions)).
- Python **3.11+** (uses `tomllib`; tested with 3.14). No pip packages are
  required.
- GUI/OSD: PyGObject with GTK 4, libadwaita 1 and GTK 3
  (`python3-gi`, `gir1.2-gtk-4.0`, `gir1.2-adw-1`, `gir1.2-gtk-3.0`) plus
  `xrandr` for OSD positioning. The CLI and tests work without them.
- Optional reference tools: `ddcutil` and `edid-decode`. They are **not**
  invoked by RikOSD; `scripts/setup-deps.sh` unpacks them into `.tools/` for
  manual comparison without root (run with
  `PATH=$PWD/.tools/usr/bin:$PATH LD_LIBRARY_PATH=$PWD/.tools/usr/lib/x86_64-linux-gnu`).

### Tested on

- Riitek 15.6" 1080p portable monitor (EDID `RTK` `0x1920`, stock Realtek
  scaler firmware, RealTek DDC controller `0x09`).
- NVIDIA GTX 1050 Mobile (`nvidia` 580 drivers), HDMI, `/dev/i2c-9`.
- Debian/Ubuntu, Python 3.14, PyGObject, GTK 4 + libadwaita, GTK 3, GNOME
  Wayland + XWayland.

The VCP table and safety rules are tuned for this firmware. Other
Realtek-based portable monitors may share many controls but are untested —
use `--mock`, `rikosd caps` and `rikosd probe` to explore them safely.

---

## Permissions

`/dev/i2c-*` is normally root-only or accessible only to the active local
session via logind ACLs. `rikosd buses` shows which adapters are accessible.

Install the persistent udev rule (gives local sessions a `uaccess` ACL and a
group fallback for headless setups):

```bash
sudo scripts/install-udev.sh      # installs /etc/udev/rules.d/60-rikosd-i2c.rules
./bin/rikosd buses                # reconnect the monitor or re-login if needed
sudo scripts/install-udev.sh --uninstall
```

The rule is in [`packaging/60-rikosd-i2c.rules`](packaging/60-rikosd-i2c.rules).
Until it is installed, a temporary `sudo chmod a+rw /dev/i2c-9` works but is
reset on reboot or reconnect.

If the bus is not passed with `--bus N`, `RIKOSD_BUS=N` or
`[device] bus = N` in the config, RikOSD auto-detects the display bus by
probing adapters for VCP `0xC8` (RealTek controller, observed `0x09`) and
falls back to the first adapter where any DDC/CI feature answers.

---

## CLI

```
rikosd [--bus N] [--mock] [--debug] [--json] [--config PATH] COMMAND ...
```

Global options may be given before or after the subcommand.

| Command | Purpose |
|---|---|
| `info [--raw-caps] [--refresh-caps]` | EDID, controller, firmware, panel facts and parsed capabilities |
| `status [--all]` | Read all known controls (`--all` adds identity VCPs and undeclared codes) |
| `get FEATURE [--raw]` | Read one VCP feature (name/alias or hex code) |
| `set FEATURE VALUE [--force] [--no-verify] [--osd]` | Write one VCP feature, verify by reading back |
| `adjust FEATURE DELTA [--force] [--no-verify] [--osd]` | Relative change for continuous controls, clamped to range |
| `controls` | List known features, value labels and safety status |
| `caps` | Read and parse the MCCS capabilities string (always live) |
| `probe [CODES ...]` | Raw read-only probe of VCP codes (default: every known code) |
| `watch [--interval S] [--count N] [--codes ...]` | Poll controls and print changes (one JSON line per event with `--json`) |
| `save` | Send the "save current settings" VCP command |
| `buses` | List I2C adapters and accessibility |
| `osd ...` | Control the OSD overlay daemon (`serve`, `ping`, `show`, `notify`, `demo`, `hide`, `reload`, `quit`) |
| `gui` | Launch the GTK4/libadwaita controller app |

Feature arguments accept names or aliases (`brightness`, `bri`, `contrast`,
`volume`, `sharpness`, `color_preset`, `language`, `input_source`,
`power_mode`, `osd_control`, `color_temp`, `red_gain`, `red_black`, …) or hex
VCP codes (`0x10`, `10`). Menu features accept labels or hex values:

```bash
./bin/rikosd set color_preset "6500 K"
./bin/rikosd set color_preset user1
./bin/rikosd set language German
./bin/rikosd adjust volume +5          # clamped at 0..100
./bin/rikosd adjust brightness 5       # plain integers are deltas too
./bin/rikosd probe 0x10 0xc0 0xf1
./bin/rikosd get brightness --json
./bin/rikosd set brightness 80 --osd   # also pops the custom OSD card
```

### Exit codes

| Code | Meaning |
|---|---|
| `0` | Success |
| `1` | DDC/CI or transport failure (no display, unsupported feature, OSD failure) |
| `2` | Usage or argument error (bad feature name, value out of range, bad label) |
| `3` | Refused by a safety rule (use `--force` to override where allowed) |

### Safety rules

Writes are blocked with exit code `3` unless `--force` is passed for:

- **Input source** (`0x60`) — switching can blank the display; the stock
  firmware also advertises nonexistent VGA/DVI/DP/HDMI-2 sources.
- **Power mode** (`0xD6`) — can blank or sleep the display.
- **OSD / button control** (`0xCA`) — stock Realtek default `0x0001`
  (host power control unsupported).
- **Color temperature request** (`0x0C`) — treated as read-only.
- **Unknown / undeclared raw VCP codes** — e.g. `set 0x6d 5 --force`.

Even with `--force`, a failing Get VCP read aborts before anything is written.
Safe write paths are verified by reading the value back after the monitor's
~220 ms busy window (retries included); `--no-verify` skips the read-back.

### Verified controls on this monitor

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

Unsupported/broken on this unit: `0xC0` (malformed response), `0x7E`
(timeout), `0xFD`/`0xFF` unsupported. Identity reads (`0xC8` RealTek `0x09`,
`0xC9` firmware `0.1`, `0xDF` VCP `2.2`, `0xB6` LCD, `0xB2` RGB vertical
stripe, panel type, etc.) are shown by `rikosd info` and `status --all`.

### Capabilities cache

Reading the capabilities string on this stock firmware takes ~2 s (10-byte
fragments). RikOSD caches the parsed string for 7 days in
`$XDG_RUNTIME_DIR/rikosd/caps-bus-N.json`. `rikosd caps` and
`rikosd info --refresh-caps` always read live.

---

## GUI

```bash
./bin/rikosd gui            # real monitor (auto-detected bus)
./bin/rikosd --mock gui     # try without hardware
```

GTK4 + libadwaita app (`dev.riktek.RikOSD`) with four pages:

- **Controls** — brightness, contrast, sharpness, volume sliders; OSD language
  combo; input source and power mode shown as locked rows (CLI `--force`
  only).
- **Color** — color preset combo plus quick preset pills, neutral RGB reset
  shortcut, read-only color temperature, RGB gain and RGB black level sliders.
- **Info** — EDID, controller, firmware, capabilities and undeclared features.
- **Explore** — raw VCP read and probe, raw write behind a confirmation
  dialog (uses `--force`), OSD preview buttons and a cycle demo.

All DDC/CI work runs on one background worker thread with 180 ms slider
debounce, so the UI never blocks; the header has refresh and OSD buttons, and
a footer shows status/spinner. `RIKOSD_GUI_PAGE=controls|color|info|explore`
selects the initial page. On Wayland the GUI runs natively; set
`RIKOSD_GUI_X11=1` to force `GDK_BACKEND=x11`.

---

## Custom OSD

The OSD is a transparent, always-on-top GTK3 card rendered on X11/XWayland
so it can be positioned on the portable monitor with absolute coordinates.
It is a daemon controlled over a Unix socket
(`$XDG_RUNTIME_DIR/rikosd/osd.sock`, mode `0600`, newline-delimited JSON).

```bash
./bin/rikosd osd demo                       # cycle sample cards
./bin/rikosd osd show --title "Input" --text "HDMI-1"
./bin/rikosd --mock osd notify volume       # card for a feature's current value
./bin/rikosd adjust brightness -5 --osd     # write + pop OSD
./bin/rikosd osd ping | hide | reload | quit
./bin/rikosd osd serve                      # run daemon in the foreground
```

`show`/`notify`/`--osd` auto-start the daemon if it is not running (unless
`--no-autostart`). Cards fade in/out and auto-hide after `hide_after_ms`
(default 1600 ms; `--timeout` overrides per card). Progress bars are hidden
for menu features such as color preset.

### Configuration

`~/.config/rikosd/config.toml` (or `--config PATH` / `$RIKOSD_CONFIG`); all
keys are optional:

```toml
[device]
# bus = 9                  # I2C bus number; default auto-detect

[osd]
monitor = "HDMI-1"         # preferred xrandr monitor/output name
position = "bottom-center" # bottom-center|bottom-right|bottom-left|top-center|top-right|center
margin = 64                # px from monitor edges (0..1000)
hide_after_ms = 1600       # auto-hide delay (300..30000)
accent = "#5ac8fa"         # #rrggbb accent used by icons/progress bar
width = 472                # card width in px (320..720)
```

Invalid values print a warning and fall back to defaults (`load_config(...,
strict=True)` raises `ConfigError` internally). `./bin/rikosd osd reload`
reloads the config in the running daemon and repositions/re-renders the OSD.

### Positioning

The daemon parses `xrandr --listmonitors`, prefers the monitor whose name or
output matches `[osd] monitor` (default `HDMI-1`), then falls back to any HDMI
monitor, then a non-primary monitor, then the last monitor — and clamps the
window position to that monitor's geometry.

### Environment variables

| Variable | Effect |
|---|---|
| `RIKOSD_BUS` | Default I2C bus number (`--bus` wins) |
| `RIKOSD_MOCK` | `1/true/yes/on` enables the mock monitor |
| `RIKOSD_DEBUG` | `1/true/yes` logs raw DDC/CI frames to stderr |
| `RIKOSD_CONFIG` | Config file path |
| `RIKOSD_GUI_PAGE` | Initial GUI page (`controls`, `color`, `info`, `explore`) |
| `RIKOSD_GUI_X11` | Force the GUI onto X11 (`GDK_BACKEND=x11`) |
| `XDG_RUNTIME_DIR` | Socket, cache and daemon log location (`rikosd/` inside) |

### OSD socket protocol

Each connection sends one JSON object plus `\n` and receives one JSON object
reply:

```json
{"cmd": "show", "title": "Brightness", "text": "95%", "fraction": 0.95,
 "icon": "display-brightness-symbolic", "accent": "#5ac8fa", "timeout_ms": 1600}
```

Other commands: `{"cmd": "hide"}`, `{"cmd": "ping"}`, `{"cmd": "reload"}`,
`{"cmd": "quit"}`.

---

## Desktop integration

```bash
scripts/install-user.sh                 # ~/.local/bin/rikosd, app launcher, icon, systemd user unit
scripts/install-user.sh --no-service    # skip the systemd user unit
scripts/install-user.sh --uninstall
```

This is user-level only (no root). It installs:

- `~/.local/bin/rikosd` symlink to this checkout,
- `~/.local/share/applications/dev.riktek.RikOSD.desktop` and
  `~/.local/share/icons/hicolor/scalable/apps/dev.riktek.RikOSD.svg`,
- `~/.config/systemd/user/rikosd-osd.service` (enabled for the next graphical
  login; start now with `systemctl --user start rikosd-osd.service`).

The session integration assets live in [`packaging/`](packaging/).

### Hotkeys

CLI hotkey examples for any desktop/WM:

```bash
rikosd adjust brightness -5 --osd
rikosd adjust brightness +5 --osd
rikosd adjust volume -5 --osd
rikosd adjust volume +5 --osd
```

On GNOME, `scripts/install-gnome-shortcuts.py` registers those four commands
on `Super+Alt+Arrow` keys through GSettings, touching only its own
`/rikosd-*` entries:

```bash
scripts/install-gnome-shortcuts.py --print
scripts/install-gnome-shortcuts.py
scripts/install-gnome-shortcuts.py --uninstall
```

---

## Testing

```bash
scripts/test.sh          # 187 unit tests, no hardware or display required
scripts/test.sh -v
```

The suite covers DDC/CI framing and timing, the mock device, feature/safety
rules, EDID parsing, the high-level monitor API, config handling, I2C/xrandr
display helpers, OSD IPC/socket server (including single-instance locking and
clean shutdown), the CLI, and GUI helpers/worker.
Tests run against the mock transport and temporary directories; the GUI test
skips itself if GTK4/libadwaita is unavailable.

Manual GUI/OSD smoke tests:

```bash
./bin/rikosd --mock gui       # try every page without hardware
./bin/rikosd osd demo         # cycle sample OSD cards on the monitor
```

---

## Project layout

```
bin/rikosd                 Launcher (works straight from a checkout)
src/rikosd/
  protocol.py              DDC/CI frame builders/parsers and checksums
  transport.py             Linux i2c-dev I2C_RDWR ioctl transport (ctypes)
  mock.py                  Mock transport + mock monitor state/capabilities
  device.py                Low-level DDC/CI client (retries, timing, debug)
  features.py              VCP feature table, aliases, labels, safety rules, caps parser
  edid.py                  EDID parser and fact extraction
  monitor.py               High-level Monitor API (read/set/adjust/probe/status/info)
  display.py               Bus discovery/probe, EDID lookup, xrandr geometry/OSD positioning
  config.py                TOML config, env vars, runtime paths, socket/log locations
  ipc.py                   OSD IPC client, autostart, message shaping
  osd.py                   GTK3 OSD overlay daemon + Unix-socket server
  gui.py                   GTK4/libadwaita controller app
  cli.py                   CLI parser and commands
  errors.py                Exception hierarchy
tests/                     unittest suite
scripts/                   setup-deps.sh, test.sh, install-udev.sh, install-user.sh,
                           install-gnome-shortcuts.py
packaging/                 udev rule, .desktop file, systemd user service
assets/rikosd.svg          App icon
docs/screenshots/          GUI and OSD screenshots used in this README
captures/                  Raw EDID/DDC captures and ddcutil reference output
FINDINGS.md                Initial hardware/DDC findings
LICENSE                    GNU General Public License v3.0
```

---

## Limitations and notes

- The custom OSD is a **host-side overlay**. The monitor's internal OSD/firmware
  is unchanged; the factory OSD is still what the monitor's own buttons bring
  up (VCP `0xCA` reports OSD disabled, button events enabled).
- Stock firmware declares only 28 VCPs and the capabilities read is slow
  (~2 s, 10-char fragments), hence the on-disk cache. It also declares
  nonexistent inputs for `0x60`.
- Volume (`0x62`) and RGB black levels (`0x6C/0x6E/0x70`) work but are absent
  from the advertised capabilities.
- The OSD overlay needs an X server or XWayland; native Wayland cannot
  position windows absolutely. The GUI itself works under Wayland.
- GUI requires GTK 4 + libadwaita; OSD requires GTK 3. CLI-only usage has no
  GUI dependencies.
- Touchscreen input was not enumerated in the HDMI-only hookup; connect the
  USB touch cable or use a full-feature USB-C connection to inspect it.
- `/dev/i2c-*` permissions are temporary until the udev rule is installed.

## Firmware / teardown phase

Planned next stage, only after physical teardown and identification:

1. Photograph and identify the scaler marking, SPI flash package/part number,
   panel label, touch controller/flex and button board.
2. Obtain a **full flash backup** before any write; verify the read against
   the flash ID/known data.
3. Treat ISP-over-HDMI tools (e.g. Windows-only RTD2556/JG2555TB-oriented
   tools) as unverified on this unit until identification and backup succeed.
4. Keep the host-side controller usable throughout — it only uses standard
   DDC/CI and makes no persistent firmware changes.

---

## Contributing

Issues and pull requests are welcome. Run `scripts/test.sh` before sending a
change; `--mock` covers the CLI, GUI and OSD without hardware. Please keep
DDC/CI writes conservative — dangerous, read-only or unknown VCP codes must
stay behind `--force`. See [`CONTRIBUTING.md`](CONTRIBUTING.md) for details.

## License

Copyright (C) 2026 Sreyas C.V

RikOSD is free software: you can redistribute it and/or modify it under the
terms of the GNU General Public License as published by the Free Software
Foundation, either version 3 of the License, or (at your option) any later
version.

RikOSD is distributed in the hope that it will be useful, but WITHOUT ANY
WARRANTY; without even the implied warranty of MERCHANTABILITY or FITNESS FOR
A PARTICULAR PURPOSE. See [`LICENSE`](LICENSE) for the full text of the GNU
General Public License v3.0.
