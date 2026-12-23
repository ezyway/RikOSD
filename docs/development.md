# Development

## Testing

```bash
scripts/test.sh          # unit tests, no hardware or display required
scripts/test.sh -v
```

The suite covers DDC/CI framing and timing, the mock device, feature/safety
rules, EDID parsing, the high-level monitor API, config handling, I2C/EDID
display helpers, the CLI, GUI helpers/worker, and the experimental boot
animation/firmware backend (synthetic Backup sector packaging, mock ISP
probe, manifest loading). Tests run against the mock
transport and temporary directories; the GUI test skips itself if
GTK4/libadwaita is unavailable. The same suite runs on Ubuntu in CI via
[`.github/workflows/tests.yml`](../.github/workflows/tests.yml).

Manual GUI smoke test:

```bash
./bin/rikosd --mock gui       # try every page without hardware
```

## Packaging checks

```bash
./scripts/build-release.sh --all                 # tarball, .deb, AppImage, Flatpak
./scripts/build-deb.sh                           # Linux packages individually
./scripts/build-appimage.sh                      # uses/downloads appimagetool into .tools/
./scripts/build-flatpak.sh                       # needs flatpak-builder + GNOME 50 runtime/SDK
desktop-file-validate packaging/dev.riktek.RikOSD.desktop
appstreamcli validate --no-net packaging/dev.riktek.RikOSD.metainfo.xml
```

All package builders keep generated artifacts in `dist/` (ignored by git) and
enforce the no-firmware-dump / no-`sectors/` leak check. Flatpak builds require
`flatpak` and `flatpak-builder` plus `org.gnome.Platform//50` and
`org.gnome.Sdk//50` (or edit `runtime-version` in the manifest).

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
  display.py               Bus discovery/probe, EDID lookup, controller identity
  config.py                TOML config, env vars, runtime paths and lock locations
  bootanim.py              24x7 Bank 5 delta-span VLC boot animation engine
  firmware.py              Safe firmware backend (dry-run, JEDEC/WP# guards, mock)
  gui_firmware.py          GTK4/libadwaita Firmware Lab & Boot Animation Studio tab
  gui.py                   GTK4/libadwaita controller app
  cli.py                   CLI parser and commands
  errors.py                Exception hierarchy
tests/                     unittest suite
scripts/                   setup-deps.sh, test.sh, build-release.sh, build-deb.sh,
                           build-appimage.sh, build-flatpak.sh, install-udev.sh,
                           install-user.sh, install-gnome-shortcuts.py
tools/firmware/            Offline 8051/VLC/dump inspectors, delta patcher, guarded ISP tools
packaging/                 udev rule, .desktop file, AppStream metainfo, flatpak manifest
assets/rikosd.svg          Scalable app icon (assets/rikosd-256.png for AppImage/Flatpak)
docs/                      Guides (installation, CLI, GUI, configuration, hardware, firmware, firmware-map, development)
docs/screenshots/          GUI screenshots used in the docs
captures/                  Raw EDID/DDC captures and ddcutil reference output
FINDINGS.md                Initial hardware/DDC findings
CONTRIBUTING.md            Contribution guide
LICENSE                    GNU General Public License v3.0
```

## Contributing

See [`CONTRIBUTING.md`](../CONTRIBUTING.md) for how to propose changes, run
tests and report hardware findings. Keep DDC/CI writes conservative — risky,
read-only or unknown VCP codes must stay behind `--force`.
