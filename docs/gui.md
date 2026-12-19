# GUI guide

RikOSD includes a GTK4 + libadwaita controller app (`dev.riktek.RikOSD`).

```bash
./bin/rikosd gui            # real monitor (auto-detected bus)
./bin/rikosd --mock gui     # try without hardware
```

## Screenshots

| Controls | Color |
|---|---|
| ![Controls page](screenshots/controls.png) | ![Color page](screenshots/color.png) |
| **Info** | **Explore** |
| ![Info page](screenshots/info.png) | ![Explore page](screenshots/explore.png) |

![Custom OSD card showing Brightness 95%](screenshots/osd.png)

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
  click row to fill raw read/write), and existing OSD preview buttons.

## Behaviour

All DDC/CI work runs on one background worker thread. Rapid slider/button/combo
changes are coalesced into a single batched write (320 ms trailing delay) with
per-control version guards, so spamming controls updates the UI immediately
without queuing stale writes or snapping sliders backwards. Uncommitted edits
flush on close. The header has refresh and OSD buttons, and a footer shows
status/spinner. Slider changes are written over DDC/CI and verified by
read-back.

- On Wayland the GUI runs natively; set `RIKOSD_GUI_X11=1` to force
  `GDK_BACKEND=x11`.
- `RIKOSD_GUI_PAGE=controls|color|info|explore` selects the initial page.
- The app ID is `dev.riktek.RikOSD` and multiple windows are allowed
  (`NON_UNIQUE`).

See [Configuration](configuration.md#environment-variables) for all
environment variables and [Custom OSD](osd.md) for the overlay that backs the
OSD preview buttons.
