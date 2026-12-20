# RikOSD

[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![tests](https://github.com/ezyway/RikOSD/actions/workflows/tests.yml/badge.svg)](https://github.com/ezyway/RikOSD/actions/workflows/tests.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Platform: Linux](https://img.shields.io/badge/platform-Linux-lightgrey.svg)](docs/installation.md#requirements)

RikOSD is a Linux controller app, scriptable CLI and custom OSD overlay for
the **Riitek 15.6" 1080p portable monitor** (EDID `RTK` / product `0x1920`,
stock Realtek scaler firmware). It talks DDC/CI directly to `/dev/i2c-N` — no
`ddcutil` required at runtime.

<img src="docs/screenshots/controls.png" width="560" alt="RikOSD Controls page showing brightness, contrast, sharpness and volume sliders">

## Highlights

- **GTK4 / libadwaita controller app** — Controls, Color, Info and Explore
  pages with live sliders, presets and raw VCP read/probe/write.
- **Scriptable CLI** — read, write (verified by read-back), adjust, probe and
  watch VCP controls, with JSON output.
- **Custom OSD overlay daemon** — rounded cards with icons, progress bars,
  accent color and auto-hide.
- **Mock monitor** — try everything without hardware using `--mock`.
- **Safe by default** — risky or unknown VCP codes stay blocked behind
  `--force`; firmware is never touched.

Tested on the Riitek `RTK 0x1920` over HDMI (NVIDIA, GNOME Wayland/XWayland,
Python 3.14). Other Realtek-based portable monitors may share many controls;
see [Hardware notes](docs/hardware.md). Initial findings live in
[`FINDINGS.md`](FINDINGS.md) and [`captures/`](captures).

## Quick start

```bash
# Try without hardware:
./bin/rikosd --mock info
./bin/rikosd --mock set brightness 80
./bin/rikosd --mock gui

# With the monitor connected:
./bin/rikosd buses
./bin/rikosd info
./bin/rikosd status
./bin/rikosd set brightness 80 --osd
./bin/rikosd adjust volume +5 --osd
./bin/rikosd osd demo
./bin/rikosd gui
```

## Requirements and installation

Linux with `i2c-dev` and Python 3.11+ (no pip packages). GUI/OSD additionally
need PyGObject with GTK 4, libadwaita and GTK 3, plus `xrandr`.

```bash
sudo scripts/install-udev.sh           # persistent /dev/i2c access for local sessions
scripts/install-user.sh                # optional: launcher, icon, systemd user OSD service
scripts/install-gnome-shortcuts.py     # optional: Super+Alt+Arrow hotkeys
```

Full details: [Installation guide](docs/installation.md).

## Documentation

| Guide | Contents |
|---|---|
| [Installation](docs/installation.md) | Requirements, I2C permissions/udev, desktop integration, systemd, hotkeys |
| [CLI reference](docs/cli.md) | Commands, exit codes, safety rules, capabilities cache |
| [GUI guide](docs/gui.md) | Pages, screenshots, behaviour |
| [Custom OSD](docs/osd.md) | Daemon commands, positioning, socket protocol |
| [Configuration](docs/configuration.md) | `config.toml` keys, environment variables, runtime files |
| [Hardware notes](docs/hardware.md) | Tested hardware, verified VCP controls, limitations, firmware phase |
| [Firmware research](docs/firmware.md) | RTD2556/RTD2556T ISP paths, flash backup prep, teardown checklist |
| [Firmware memory map](docs/firmware-map.md) | Mapped 512 KiB `RTK 0x1920` banks, VCP tables, OSD assets, prior art (no dumps) |
| [Firmware tooling](tools/firmware/README.md) | Offline 8051/VLC/dump tools, delta patcher, guarded ISP scripts (no dumps) |
| [Development](docs/development.md) | Testing, project layout, contributing |

## Safety and license

Writes to risky, read-only or unknown VCP codes are refused unless `--force`
is passed; RikOSD uses only standard DDC/CI and never flashes firmware. See
[Safety rules](docs/cli.md#safety-rules).

RikOSD is free software under the **GNU GPL v3.0** — free for everyone to
use, modify and share. See [`LICENSE`](LICENSE) and
[`CONTRIBUTING.md`](CONTRIBUTING.md).
