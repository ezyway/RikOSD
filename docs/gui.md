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

- **Controls** — brightness, contrast, sharpness, volume sliders; OSD language
  combo; input source and power mode shown as locked rows (CLI `--force`
  only).
- **Color** — color preset combo plus quick preset pills, neutral RGB reset
  shortcut, read-only color temperature, RGB gain and RGB black level sliders.
- **Info** — EDID, controller, firmware, capabilities and undeclared features.
- **Explore** — raw VCP read and probe, raw write behind a confirmation
  dialog (uses `--force`), OSD preview buttons and a cycle demo.

## Behaviour

All DDC/CI work runs on one background worker thread with 180 ms slider
debounce, so the UI never blocks. The header has refresh and OSD buttons, and
a footer shows status/spinner. Slider changes are written over DDC/CI and
verified by read-back.

- On Wayland the GUI runs natively; set `RIKOSD_GUI_X11=1` to force
  `GDK_BACKEND=x11`.
- `RIKOSD_GUI_PAGE=controls|color|info|explore` selects the initial page.
- The app ID is `dev.riktek.RikOSD` and multiple windows are allowed
  (`NON_UNIQUE`).

See [Configuration](configuration.md#environment-variables) for all
environment variables and [Custom OSD](osd.md) for the overlay that backs the
OSD preview buttons.
