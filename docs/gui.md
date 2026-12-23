# GUI guide

RikOSD includes a GTK4 + libadwaita controller app (`dev.riktek.RikOSD`).

```bash
./bin/rikosd gui            # real monitor (auto-detected bus)
./bin/rikosd --mock gui     # try without hardware

./bin/rikosd gui --page firmware   # open Firmware Lab & Boot Animation Studio directly
```

## Screenshots

| Controls | Color |
|---|---|
| ![Controls page](screenshots/controls.png) | ![Color page](screenshots/color.png) |
| **Info** | **Explore** |
| ![Info page](screenshots/info.png) | ![Explore page](screenshots/explore.png) |

## Pages

- **Controls** — brightness, contrast, sharpness and volume sliders with
  `−`/`+` step buttons (10-point steps for 0–100 sliders, 1 for sharpness); OSD language combo; locked rows for input source and
  power mode (CLI `--force` only); **Save settings to monitor** (`0x0C`);
  **Auto-sync hardware changes** toggle (polls physical button changes and VCP
  `0x02` every 2 s); and **Scene profiles** (apply, save current, delete).
- **Color** — color preset combo plus quick pills for every preset (`sRGB`,
  `Native`, `5000 K`, `6500 K`, `7500 K`, `9300 K`, `User 1`), neutral RGB
  reset shortcut, read-only color temperature, RGB gain and RGB black level
  sliders with fine `−`/`+` buttons.
- **Info** — EDID, **live timing report** (`0x07` → `0x4E`, with `uint16`
  overflow note for VCP `0xAC`), controller/firmware/`0x02` new control value,
  capabilities with a **Refresh live** button, and undeclared features.
- **Explore** — raw VCP read and probe, raw write behind a confirmation
  dialog (uses `--force`), **full `0x00`–`0xFF` VCP sweep & snapshot diff**
  (progress bar, cancel, pin baseline, export/import JSON, filter unsupported,
  click row to fill raw read/write).
- **Firmware** (`rikosd gui --page firmware`) — **EXPERIMENTAL** guarded
  **Firmware Lab & Boot Animation Studio** with a prominent warning banner and
  a five-step workflow:
  1. **Hardware & Backup** — auto-detects the 512 KiB dump in
     `~/rikosd-dumps/`, shows SHA-256/size validation, `Choose…` for another
     backup, read-only `Probe ISP` (JEDEC `85 60 13`, `SR1`, `WP# 0xFE1D`),
     `Inspect Dump`, and `New Backup…` (verified double-read).
  2. **Boot Animation Studio** — live animated PNG preview of a 16-frame
     full-color `24×7` (`288×126 px`) Bank 5 animation; choose `glider`,
     `terminal`, `pulse`, or `custom_gif` (import GIF/PNG), 5 color themes
     with swatches (`linear`, `matrix`, `cyberpunk`, `amber`, `mono`), edit
     title/badges/status/final hold, optionally sync the Bank 5 OSD palette
     (active Palette 1 `0x54090`, leaving Palette 0 reserved for No-Signal),
     watch the Bank 5 byte budget level bar, `Preview`, `Export GIF`,
     `Dry-Run`, and `Flash Animation…` (writes `0x0F000` + `0x5B000`–`0x5F000`
     and optionally `0x54000`, with live ORIG snapshot, confirmation, read-back
     verification and rollback).
  3. **No-Signal Screen & OSD** — live simulated monitor preview showing the
     full-screen background color and centered `"NO SIGNAL"` box; 6 one-click
     presets (`Pure Black + White Text`, `Midnight Obsidian`, `Cool Slate`,
     `Deep Forest`, `Dark Crimson`, `Stock Blue`), real color pickers for the
     screen background (`CR6D` via `4:A121 → 4:FF00`), OSD box background, and
     OSD text color, plus a switch that assigns a dedicated **Palette 0
     (`0x54060`)** to No-Signal / Power-Saving popups only (leaving normal OSD
     menus and the boot animation on Palette 1). `Dry-Run` and
     `Flash No-Signal…`.
  4. **Firmware Patches (`manifest.json`)** — toggle verified delta features
     (`fix_7e`, `osd_palette_linear`, `no_signal_black`, `caps_expose_hidden`,
     `edid_identity`, `osd_polish`, …), `Check Backup`, `Build & Dry-Run`,
     `Flash Selected…`.
  5. **Restore, Revert & Activity Log** — pick any `sectors/` directory
     (for example `restore-stock-osd/sectors`), `Dry-Run`, `Revert…`, and read
     the live monospace activity log.

  Firmware operations are **experimental**: writing flash can damage or brick
  the monitor, so keep an off-device copy of a verified 512 KiB backup.
  Firmware operations are dry-run unless you pass the explicit confirmation
  dialog; every write verifies JEDEC/WP#, checks live `ORIG` sectors before
  erasing, verifies read-back, and restores `SR1`/`WP#` (soft-reset exit via
  `0xEE <- 0x02`). `--mock` exercises the whole flow without touching
  hardware. Boot Animation Studio requires Pillow (`python3-pil`); the page
  shows a hint and keeps the other firmware steps usable without it.

## Behaviour

All DDC/CI work runs on one background worker thread. Rapid slider/button/combo
changes are coalesced into a single batched write (320 ms trailing delay) with
per-control version guards, so spamming controls updates the UI immediately
without queuing stale writes or snapping sliders backwards. Uncommitted edits
flush on close. The header has a refresh button, and a footer shows
status/spinner. Slider changes are written over DDC/CI and verified by
read-back.

- On Wayland the GUI runs natively; set `RIKOSD_GUI_X11=1` to force
  `GDK_BACKEND=x11`.
- `RIKOSD_GUI_PAGE=controls|color|info|explore|firmware` or `rikosd gui
  --page <page>` selects the initial page.
- The app ID is `dev.riktek.RikOSD` and multiple windows are allowed
  (`NON_UNIQUE`).

See [Configuration](configuration.md#environment-variables) for all
environment variables and [Hardware notes](hardware.md) for verified controls.
