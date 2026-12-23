# Changelog

All notable changes to RikOSD are documented in this file.

The format follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and
this project adheres to [Semantic Versioning](https://semver.org/).

## [0.3.0] - 2026-12-23

### Added
- **No-Signal Screen & OSD Studio** (GUI `Firmware` tab, Step 3):
  - Live simulated monitor preview showing the selected full-screen background
    color and centered `NO SIGNAL` popup box.
  - 6 one-click presets: *Pure Black + White Text*, *Midnight Obsidian*,
    *Cool Slate*, *Deep Forest*, *Dark Crimson*, and *Stock Blue*.
  - Real `Gtk.ColorDialogButton` color pickers for the full-screen no-signal
    background (`CR6D` 24-bit RGB via Bank 4 `4:A121 → 4:FF00`), OSD box
    background, and OSD text color.
  - Dedicated **Palette 0 (`0x54060`)** override switch that applies custom
    colors (default pure black BG / white text) **only** to No-Signal, No-Cable,
    Out-of-Range, and Power-Saving popups (`0x00`/`0x01`/`0x02`/`0x05`/`0x08`)
    via a 23-byte Bank 0 helper at `0:FFD3` (zero overlap with the `0:FF00`–
    `0:FFD2` boot animation hook). Normal OSD menus, source banners, and the
    boot animation remain untouched on Palette 1 (`0x54090`).
  - One-click **Stock Default** button to revert to stock blue (`#0000FF`) with
    normal Palette 1.
- **One-click picture defaults button** on the GUI `Controls` page
  (`Restore picture defaults` → `Defaults`): atomically sets Brightness `80%`,
  Contrast `80%`, Sharpness `2/4`, RGB gain `50/50/50`, and RGB black level
  `80/80/80`.
- **CLI `rikosd fw nosignal`** subcommand (`--screen`, `--osd-bg`, `--osd-fg`,
  `--no-osd-override`, `--backup`, `--out-dir`, `--write`), dry-run by default.
- 8051 emulation test covering `NOSIG_PAL_HELPER` across all popup IDs
  `0x00`–`0x0F`, Palette 0/1 isolation, and `0:FFD3` preservation.
- Documented `CR6D` arbitrary RGB setter and Palette 0 no-signal helper in
  `docs/firmware-map.md`, `docs/gui.md`, and `docs/cli.md`.

### Fixed
- **`rikosd fw` I2C bus auto-detection**: `_fw_bus()` now calls `detect_bus()`
  when no bus is pinned in `config.toml` instead of failing with
  `/dev/i2c-None`.
- **Boot animation packaging safety**: `bootanim.py` now preserves
  `0:FFD3..0:FFFF` (`nosig_pal`) and Palette 0 (`0x54060`) when re-flashing
  boot animations or syncing the active Palette 1 theme.

### Verified on hardware
- Flashed pure-black no-signal background (`#000000`) + black-BG / white-text
  No-Signal OSD (`#000000` / `#FFFFFF`) across `0x0D000`, `0x0F000`, `0x4A000`,
  `0x4F000`, and `0x54000` (`VERIFY PASS`, `SR1=0xFC`, `WP=0x00`).

## [0.2.0] - 2026-12-23

### Added
- **Experimental Firmware Lab & Boot Animation Studio** (GUI `Firmware` tab +
  `rikosd fw {status,inspect,manifest,bootanim}` CLI).
- Clean-room `24×7` (`288×126 px`, `168` tiles) Bank 5 delta-span VLC boot
  animation engine (`src/rikosd/bootanim.py`) with 5 themes, 4 styles, custom
  GIF/PNG import, live animated preview, and GIF export.
- `no_signal_black` manifest patch (`4:A122: FF → 00`).
- Linux distribution packaging: `.deb`, AppImage, Flatpak manifest, portable
  tarball, AppStream metadata, and `pyproject.toml`.

### Changed
- Removed legacy custom host OSD daemon; firmware tools are marked experimental
  with dry-run defaults and explicit confirmations.

### Fixed
- Restored `FeatureSpec.icon` used by GUI slider rows.

## [0.1.0] - 2026-12-19

### Added
- Direct Linux `/dev/i2c-N` DDC/CI controller CLI, GTK4/libadwaita GUI
  (`Controls`, `Color`, `Info`, `Explore`), mock monitor (`--mock`), udev
  rules, desktop integration, and initial `RTK 0x1920` findings.
