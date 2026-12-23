# Contributing to RikOSD

Thanks for helping improve RikOSD! Bug reports, hardware reports for other
Realtek-based portable monitors, and pull requests are all welcome.

## Getting started

```bash
git clone https://github.com/ezyway/RikOSD.git
cd RikOSD
scripts/test.sh                 # no hardware or display needed
./bin/rikosd --mock gui         # try the app without a monitor
```

Requirements and setup are listed in the
[installation guide](docs/installation.md#requirements). The CLI and tests
need only Python 3.11+; the GUI additionally needs PyGObject with GTK 4 and
libadwaita.

## Before opening a pull request

- Run `scripts/test.sh` and make sure every test passes. Add or update tests
  for behaviour you change.
- Keep changes consistent with the existing modules in `src/rikosd/` and the
  `unittest` suite in `tests/`.
- Do not make hardware writes harder to undo: dangerous, read-only or unknown
  VCP codes must stay behind the explicit `--force` gate, and normal writes
  should keep verifying by reading back.
- Test hardware-related changes with `--mock` when you can, and say which
  monitor, bus and GPU/driver you tested against when opening the PR.
- Update `README.md` and `FINDINGS.md` when behaviour or VCP knowledge
  changes.

## Reporting hardware findings

If you try RikOSD on another monitor:

- Include the output of `./bin/rikosd info --raw-caps`, `./bin/rikosd buses`
  and `./bin/rikosd status --all`.
- Mention the monitor model, EDID manufacturer/product code, GPU/driver and
  connection type (HDMI/DisplayPort/USB-C).
- Never include unrelated personal data from your capture files.

## Safety

Normal RikOSD use is standard DDC/CI only. Firmware tooling is experimental:
writing flash can damage or brick the monitor, so any change to it must keep
dry-run defaults, verified-backup gates and the JEDEC/WP#/restore safeguards,
and documentation must keep the experimental warning prominent.

## License

By contributing, you agree that your contributions are licensed under the
GNU General Public License v3.0 (see [`LICENSE`](LICENSE)).
