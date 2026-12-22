# RikOSD

[![License: GPL-3.0](https://img.shields.io/badge/license-GPL--3.0-blue.svg)](LICENSE)
[![tests](https://github.com/ezyway/RikOSD/actions/workflows/tests.yml/badge.svg)](https://github.com/ezyway/RikOSD/actions/workflows/tests.yml)
[![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)](https://www.python.org/)
[![Platform: Linux](https://img.shields.io/badge/platform-Linux-lightgrey.svg)](docs/installation.md#requirements)

RikOSD is a Linux controller app, scriptable CLI and custom OSD overlay for
the **Riitek 15.6" 1080p portable monitor** (EDID `RTK` / product `0x1920`,
stock Realtek scaler firmware). It talks DDC/CI directly to `/dev/i2c-N` — no
`ddcutil` required at runtime. It also includes an optional, guarded
**Firmware Lab & Boot Animation Studio** for backing up, patching and
designing Bank 5 boot animations on verified hardware.

<img src="docs/screenshots/controls.png" width="560" alt="RikOSD Controls page showing brightness, contrast, sharpness and volume sliders">

## Highlights

- **GTK4 / libadwaita controller app** — Controls, Color, Info, Explore and
  Firmware pages with live sliders, presets and raw VCP read/probe/write.
- **Boot Animation Studio** — design 16-frame full-color `24×7` (`288×126 px`)
  Bank 5 boot animations (4 styles × 5 themes, custom GIF/PNG import, live
  playback, PNG/GIF preview, byte budget) and flash them with automatic live
  ORIG snapshots, read-back verification and rollback.
- **Firmware Lab** — safe backup probe/inspection, manifest-driven delta
  patches (`fix_7e`, OSD palette, EDID/caps, OSD polish) and one-click
  restore/revert, dry-run by default.
- **Scriptable CLI** — read, write (verified by read-back), adjust, probe and
  watch VCP controls, plus `rikosd fw status|inspect|manifest|bootanim`, with
  JSON output.
- **Custom OSD overlay daemon** — rounded cards with icons, progress bars,
  accent color and auto-hide.
- **Mock monitor** — try everything without hardware using `--mock`
  (including firmware dry-runs).
- **Safe by default** — risky or unknown VCP codes stay blocked behind
  `--force`; firmware writes are guarded by a verified 512 KiB backup, JEDEC
  `85 60 13`, `WP#` GPIO `0xFE1D`, live sector verification, soft-reset exit
  and explicit confirmation.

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
./bin/rikosd --mock fw status
./bin/rikosd fw manifest

# With the monitor connected:
./bin/rikosd buses
./bin/rikosd info
./bin/rikosd status
./bin/rikosd set brightness 80 --osd
./bin/rikosd adjust volume +5 --osd
./bin/rikosd osd demo
./bin/rikosd gui
./bin/rikosd gui --page firmware     # open Firmware tab directly

# Firmware lab / Boot Animation Studio (dry-run unless --write is passed):
./bin/rikosd fw status
./bin/rikosd fw inspect
./bin/rikosd fw bootanim --style glider --theme linear --gif bootanim.gif
./bin/rikosd fw bootanim --style pulse --theme matrix --out-dir ~/rikosd-dumps/my-anim
#   add --write to flash after reviewing the dry-run and confirming your backup
```

## Requirements and installation

Linux with `i2c-dev` and Python 3.11+ (no pip packages for the controller,
CLI, OSD, and firmware tooling). GUI/OSD additionally need PyGObject with
GTK 4, libadwaita and GTK 3, plus `xrandr`. Boot Animation Studio
and `rikosd fw bootanim` additionally need **Pillow** (`sudo apt install
python3-pil` or `pip install Pillow`); `rikosd fw status|inspect|manifest`
and the manifest patch/ISP tooling work without it, and the studio shows a
clear hint when Pillow is missing.

```bash
sudo scripts/install-udev.sh           # persistent /dev/i2c access for local sessions
scripts/install-user.sh                # optional: launcher, icon, systemd user OSD service
scripts/install-gnome-shortcuts.py     # optional: Super+Alt+Arrow hotkeys
```

### Release bundle

Build a clean portable tarball (`dist/rikosd-0.2.0-linux.tar.gz` + `.sha256`,
run directly with `./bin/rikosd` or run `scripts/install-user.sh` inside the
extracted directory). The builder checks that no firmware dumps or derived
`sectors/` are included:

```bash
./scripts/build-release.sh
```

Full details: [Installation guide](docs/installation.md).

## Documentation

| Guide | Contents |
|---|---|
| [Installation](docs/installation.md) | Requirements, release bundle, I2C permissions/udev, desktop integration, systemd, hotkeys |
| [CLI reference](docs/cli.md) | Commands, `fw` firmware/boot-animation CLI, exit codes, safety rules, capabilities cache |
| [GUI guide](docs/gui.md) | Pages (including Firmware Lab & Boot Animation Studio), screenshots, behaviour |
| [Custom OSD](docs/osd.md) | Daemon commands, positioning, socket protocol |
| [Configuration](docs/configuration.md) | `config.toml` keys, environment variables, runtime files |
| [Hardware notes](docs/hardware.md) | Tested hardware, verified VCP controls, limitations, firmware phase |
| [Firmware research](docs/firmware.md) | RTD2556/RTD2556T ISP paths, flash backup prep, teardown checklist |
| [Firmware memory map](docs/firmware-map.md) | Mapped 512 KiB `RTK 0x1920` banks, VCP tables, OSD assets, prior art (no dumps) |
| [Firmware tooling](tools/firmware/README.md) | Offline 8051/VLC/dump tools, delta patcher, guarded ISP scripts (no dumps) |
| [Development](docs/development.md) | Testing, project layout, contributing |

## Safety and license

Writes to risky, read-only or unknown VCP codes are refused unless `--force`
is passed. Day-to-day controller/CLI/OSD use is DDC/CI only; the optional
Firmware Lab / `rikosd fw bootanim --write` path is dry-run by default,
requires a verified 512 KiB backup, and flashes only after explicit
confirmation with live `ORIG` validation, read-back verification and
protection restore. Never commit firmware dumps, derived `sectors/`, or
decoded OEM logo assets. See [Safety rules](docs/cli.md#safety-rules) and
[Firmware tooling](tools/firmware/README.md).

RikOSD is free software under the **GNU GPL v3.0** — free for everyone to
use, modify and share. See [`LICENSE`](LICENSE) and
[`CONTRIBUTING.md`](CONTRIBUTING.md).
