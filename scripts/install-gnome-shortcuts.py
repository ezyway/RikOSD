#!/usr/bin/env python3
"""Register optional GNOME keyboard shortcuts for RikOSD.

Default bindings (Super+Alt+arrow keys):
    <Super><Alt>Up     brightness +5 with OSD
    <Super><Alt>Down   brightness -5 with OSD
    <Super><Alt>Right  volume +5 with OSD
    <Super><Alt>Left   volume -5 with OSD

Usage:
    scripts/install-gnome-shortcuts.py            install
    scripts/install-gnome-shortcuts.py --uninstall
    scripts/install-gnome-shortcuts.py --print

Uses GSettings (org.gnome.settings-daemon.plugins.media-keys custom-keybindings)
and only touches its own /rikosd-* entries.
"""

from __future__ import annotations

import argparse
import shlex
import sys
from pathlib import Path

MEDIA_KEYS_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys"
CUSTOM_SCHEMA = "org.gnome.settings-daemon.plugins.media-keys.custom-keybinding"
BASE_PATH = "/org/gnome/settings-daemon/plugins/media-keys/custom-keybindings/"

REPO_ROOT = Path(__file__).resolve().parents[1]
LAUNCHER = REPO_ROOT / "bin" / "rikosd"


def shortcuts():
    exe = shlex.quote(str(LAUNCHER))
    return [
        ("brightness-up", "RikOSD: Brightness up", "<Super><Alt>Up", f"{exe} adjust brightness +5 --osd"),
        ("brightness-down", "RikOSD: Brightness down", "<Super><Alt>Down", f"{exe} adjust brightness -5 --osd"),
        ("volume-up", "RikOSD: Volume up", "<Super><Alt>Right", f"{exe} adjust volume +5 --osd"),
        ("volume-down", "RikOSD: Volume down", "<Super><Alt>Left", f"{exe} adjust volume -5 --osd"),
    ]


def entry_path(name: str) -> str:
    return f"{BASE_PATH}rikosd-{name}/"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    group = parser.add_mutually_exclusive_group()
    group.add_argument("--uninstall", action="store_true", help="remove RikOSD shortcuts")
    group.add_argument("--print", action="store_true", dest="print_only", help="only show the bindings")
    args = parser.parse_args(argv)

    entries = shortcuts()
    if args.print_only:
        for name, label, binding, _command in entries:
            print(f"{name}: {label}  [{binding}]")
        return 0

    try:
        import gi

        gi.require_version("Gio", "2.0")
        from gi.repository import Gio
    except Exception as exc:
        print(f"install-gnome-shortcuts: PyGObject/Gio is required: {exc}", file=sys.stderr)
        return 1

    source = Gio.SettingsSchemaSource.get_default()
    if source is None or source.lookup(CUSTOM_SCHEMA, True) is None:
        print(
            "install-gnome-shortcuts: GNOME media-keys custom keybinding schema not found "
            "(is this a GNOME desktop?)",
            file=sys.stderr,
        )
        return 1

    settings = Gio.Settings.new(MEDIA_KEYS_SCHEMA)
    current = list(settings.get_strv("custom-keybindings"))
    ours = {entry_path(name): (name, label, binding, command) for name, label, binding, command in entries}

    if args.uninstall:
        remaining = [path for path in current if path not in ours]
        for path in ours:
            item = Gio.Settings.new_with_path(CUSTOM_SCHEMA, path)
            for key in ("name", "command", "binding"):
                item.reset(key)
        settings.set_strv("custom-keybindings", remaining)
        Gio.Settings.sync()
        print("Removed RikOSD GNOME shortcuts.")
        return 0

    merged = list(current)
    for path in ours:
        if path not in merged:
            merged.append(path)

    existing_conflicts = []
    for path, (name, label, binding, command) in ours.items():
        item = Gio.Settings.new_with_path(CUSTOM_SCHEMA, path)
        current_binding = item.get_string("binding")
        current_command = item.get_string("command")
        if (
            path in current
            and current_binding
            and current_binding != binding
            and not current_command.startswith(shlex.quote(str(LAUNCHER)))
        ):
            existing_conflicts.append(f"{path} already has binding {current_binding!r}")
        item.set_string("name", label)
        item.set_string("command", command)
        item.set_string("binding", binding)

    if existing_conflicts:
        for line in existing_conflicts:
            print(f"install-gnome-shortcuts: warning: {line}", file=sys.stderr)

    settings.set_strv("custom-keybindings", merged)
    Gio.Settings.sync()
    print("Installed RikOSD GNOME shortcuts:")
    for name, _label, binding, command in entries:
        print(f"  {binding:<20} {command}")
    print("They take effect immediately; adjust them in Settings -> Keyboard -> Custom Shortcuts.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
