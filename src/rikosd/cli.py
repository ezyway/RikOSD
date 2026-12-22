"""Command-line interface for RikOSD."""

from __future__ import annotations

import argparse
import json
import sys
import time
from pathlib import Path
from typing import Any

from . import APP_NAME, __version__
from .config import (
    all_profiles,
    delete_profile,
    load_config,
    profiles_path,
    resolve_bus,
    save_profile,
    validate_profile_name,
)
from .display import list_i2c_buses
from .errors import (
    ConfigError,
    DdcError,
    MonitorNotFoundError,
    PermissionDeniedError,
    RikosdError,
    SafetyError,
    TransportError,
    UnsupportedFeatureError,
    VerificationError,
)
from .features import (
    FEATURES,
    FEATURES_BY_CODE,
    FeatureSpec,
    parse_feature_token,
    safety_reason,
)
from .ipc import osd_message_for_reading, send_message, show_osd, toggle_osd_menu
from .monitor import CONTROL_KEYS, PROFILE_KEYS, Monitor, Reading

WATCH_DEFAULT_KEYS = ("brightness", "contrast", "volume", "sharpness")

EXAMPLES = """\
examples:
  rikosd info                          show EDID, controller and firmware facts
  rikosd status                        read all known controls
  rikosd get brightness                read one VCP feature
  rikosd set brightness 80             write a safe control (verified)
  rikosd adjust brightness -5 --osd    lower by 5 and pop the custom OSD
  rikosd set color_preset "6500 K"     menu features accept labels
  rikosd timing                        query live DDC/CI timing report (0x07)
  rikosd probe --all --save base.json  sweep all VCP codes and save baseline
  rikosd probe --all --diff base.json  spot codes changed by monitor buttons
  rikosd watch --osd --new-control     watch controls and pop custom OSD
  rikosd profile apply night --osd     apply a saved scene profile
  rikosd osd menu                      toggle the interactive floating OSD menu
  rikosd osd demo                      show sample OSD cards
  rikosd gui                           launch the GTK4 controller app
"""


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


def _common_parent() -> argparse.ArgumentParser:
    common = argparse.ArgumentParser(add_help=False)
    common.add_argument(
        "--bus",
        type=int,
        default=argparse.SUPPRESS,
        metavar="N",
        help="I2C bus number (/dev/i2c-N); default auto-detect",
    )
    common.add_argument(
        "--mock",
        action="store_true",
        default=argparse.SUPPRESS,
        help="use the built-in mock monitor (no hardware/I2C needed)",
    )
    common.add_argument(
        "--debug",
        action="store_true",
        default=argparse.SUPPRESS,
        help="log raw DDC/CI frames to stderr (or set RIKOSD_DEBUG=1)",
    )
    common.add_argument(
        "--json",
        dest="json_output",
        action="store_true",
        default=argparse.SUPPRESS,
        help="machine-readable JSON output",
    )
    common.add_argument(
        "--config",
        default=argparse.SUPPRESS,
        metavar="PATH",
        help="config file (default ~/.config/rikosd/config.toml)",
    )
    return common


def build_parser() -> argparse.ArgumentParser:
    common = _common_parent()
    parser = argparse.ArgumentParser(
        prog="rikosd",
        description=(
            "RikOSD - Linux DDC/CI controller and custom OSD for the Riitek "
            "RTK 0x1920 portable monitor."
        ),
        epilog=EXAMPLES,
        formatter_class=argparse.RawDescriptionHelpFormatter,
        parents=[common],
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    sub = parser.add_subparsers(dest="command", metavar="COMMAND")

    p = sub.add_parser("info", parents=[common], help="show monitor identity and firmware facts")
    p.add_argument("--raw-caps", action="store_true", help="also print the raw capabilities string")
    p.add_argument(
        "--refresh-caps",
        action="store_true",
        help="re-read the capabilities string live instead of using the 7-day cache",
    )
    p.set_defaults(func=cmd_info)

    p = sub.add_parser("status", parents=[common], help="read and display all known controls")
    p.add_argument(
        "--all",
        action="store_true",
        help="also show read-only identity VCPs and undeclared codes",
    )
    p.set_defaults(func=cmd_status)

    p = sub.add_parser("get", parents=[common], help="read one VCP feature")
    p.add_argument("feature", help="feature name (e.g. brightness) or hex VCP code (e.g. 0x10)")
    p.add_argument("--raw", action="store_true", help="show the raw response frame")
    p.set_defaults(func=cmd_get)

    p = sub.add_parser("set", parents=[common], help="write one VCP feature (verified)")
    p.add_argument("feature", help="feature name or hex VCP code")
    p.add_argument("value", help="value; menu features accept labels (e.g. '6500 K')")
    p.add_argument("--force", action="store_true", help="allow dangerous/unknown/read-only writes")
    p.add_argument("--no-verify", action="store_true", help="do not read back to verify")
    p.add_argument("--osd", action="store_true", help="pop the custom OSD with the new value")
    p.set_defaults(func=cmd_set)

    p = sub.add_parser(
        "adjust", parents=[common], help="adjust a continuous feature by a relative delta"
    )
    p.add_argument("feature", help="continuous feature name or hex VCP code")
    p.add_argument("delta", type=int, help="signed delta, e.g. -5 or +5")
    p.add_argument("--force", action="store_true", help="allow dangerous/unknown controls")
    p.add_argument("--no-verify", action="store_true", help="do not read back to verify")
    p.add_argument("--osd", action="store_true", help="pop the custom OSD with the new value")
    p.set_defaults(func=cmd_adjust)

    p = sub.add_parser("controls", parents=[common], help="list known features and safety rules")
    p.set_defaults(func=cmd_controls)

    p = sub.add_parser("caps", parents=[common], help="read and parse the MCCS capabilities string")
    p.set_defaults(func=cmd_caps)

    p = sub.add_parser(
        "timing", parents=[common], help="query the live DDC/CI timing report (opcode 0x07)"
    )
    p.add_argument("--raw", action="store_true", help="show the raw response frame")
    p.set_defaults(func=cmd_timing)

    p = sub.add_parser("probe", parents=[common], help="raw-probe VCP codes (read-only, tolerant)")
    p.add_argument(
        "codes",
        nargs="*",
        help="VCP codes/names to probe; omit to probe every known code",
    )
    p.add_argument(
        "--all",
        action="store_true",
        help="sweep the full 0x00..0xFF VCP range (defaults to --attempts 1)",
    )
    p.add_argument(
        "--attempts",
        type=int,
        default=None,
        help="max read attempts per code (default: 2, or 1 with --all)",
    )
    p.add_argument(
        "--only-supported",
        action="store_true",
        help="only print supported VCP codes (useful with --all)",
    )
    p.add_argument(
        "--save",
        default=None,
        metavar="PATH",
        help="save the probe snapshot as JSON for later comparison",
    )
    p.add_argument(
        "--diff",
        default=None,
        metavar="PATH",
        help="compare current results against a saved probe snapshot",
    )
    p.set_defaults(func=cmd_probe)

    p = sub.add_parser("watch", parents=[common], help="poll controls and print changes")
    p.add_argument(
        "--interval",
        type=float,
        default=1.0,
        help="seconds between polls (default 1.0)",
    )
    p.add_argument(
        "--count",
        type=int,
        default=0,
        help="stop after N polls (default 0 = run until Ctrl-C)",
    )
    p.add_argument(
        "--codes",
        nargs="+",
        default=None,
        help="features to watch (default: brightness contrast volume sharpness)",
    )
    p.add_argument(
        "--osd",
        action="store_true",
        help="pop the custom OSD card when a watched control changes",
    )
    p.add_argument(
        "--new-control",
        action="store_true",
        help="also poll VCP 0x02 (new control value) for physical button events",
    )
    p.set_defaults(func=cmd_watch)

    p = sub.add_parser("profile", parents=[common], help="manage and apply saved scene profiles")
    prof_sub = p.add_subparsers(dest="profile_command", metavar="SUBCOMMAND")
    prof_sub.required = True

    pr = prof_sub.add_parser("list", parents=[common], help="list available profiles")
    pr.set_defaults(func=cmd_profile_list)

    pr = prof_sub.add_parser("show", parents=[common], help="show one profile's settings")
    pr.add_argument("name", help="profile name")
    pr.set_defaults(func=cmd_profile_show)

    pr = prof_sub.add_parser("apply", parents=[common], help="apply a profile to the monitor")
    pr.add_argument("name", help="profile name")
    pr.add_argument("--force", action="store_true", help="allow dangerous/unknown/read-only writes")
    pr.add_argument("--no-verify", action="store_true", help="do not read back to verify")
    pr.add_argument("--osd", action="store_true", help="pop the custom OSD with the profile name")
    pr.set_defaults(func=cmd_profile_apply)

    pr = prof_sub.add_parser("save", parents=[common], help="save current monitor settings as a profile")
    pr.add_argument("name", help="profile name")
    pr.add_argument(
        "--controls",
        nargs="+",
        default=None,
        help="controls to capture (default: safe display, audio and color controls)",
    )
    pr.set_defaults(func=cmd_profile_save)

    pr = prof_sub.add_parser("delete", parents=[common], help="delete a saved profile from profiles.json")
    pr.add_argument("name", help="profile name")
    pr.set_defaults(func=cmd_profile_delete)

    p = sub.add_parser("save", parents=[common], help="ask the monitor to save current settings")
    p.set_defaults(func=cmd_save)

    p = sub.add_parser("buses", parents=[common], help="list I2C adapters and accessibility")
    p.set_defaults(func=cmd_buses)

    # -- osd ---------------------------------------------------------------
    p = sub.add_parser(
        "osd",
        parents=[common],
        help="control the custom OSD overlay daemon",
        description="Control the custom OSD overlay daemon (GTK3 on X11/XWayland).",
    )
    osd_sub = p.add_subparsers(dest="osd_command", metavar="SUBCOMMAND")
    osd_sub.required = True

    o = osd_sub.add_parser("serve", parents=[common], help="run the OSD daemon in the foreground")
    o.set_defaults(func=cmd_osd_serve)

    o = osd_sub.add_parser("ping", parents=[common], help="check whether the OSD daemon is running")
    o.set_defaults(func=cmd_osd_ping)

    o = osd_sub.add_parser("show", parents=[common], help="show one custom OSD card")
    o.add_argument("--title", default="RikOSD", help="title line")
    o.add_argument("--text", default="", help="value line")
    o.add_argument("--fraction", type=float, default=None, help="progress bar 0.0..1.0 (omit to hide)")
    o.add_argument("--icon", default="dialog-information-symbolic", help="icon theme name")
    o.add_argument("--accent", default=None, help="accent color #rrggbb")
    o.add_argument("--timeout", type=int, default=None, help="auto-hide after ms (min 250)")
    o.add_argument("--no-autostart", action="store_true", help="fail if the daemon is not running")
    o.set_defaults(func=cmd_osd_show)

    o = osd_sub.add_parser(
        "notify", parents=[common], help="show a feature's current value on the OSD"
    )
    o.add_argument("feature", help="feature name or hex code (e.g. brightness, volume)")
    o.set_defaults(func=cmd_osd_notify)

    o = osd_sub.add_parser("demo", parents=[common], help="cycle sample OSD cards")
    o.add_argument("--interval", type=float, default=1.15, help="seconds each card stays")
    o.add_argument("--timeout", type=int, default=1000, help="auto-hide ms per card")
    o.set_defaults(func=cmd_osd_demo)

    o = osd_sub.add_parser(
        "menu", parents=[common], help="toggle the interactive floating OSD menu"
    )
    menu_mode = o.add_mutually_exclusive_group()
    menu_mode.add_argument("--open", action="store_true", help="open the menu instead of toggling")
    menu_mode.add_argument("--close", action="store_true", help="close the menu if open")
    o.add_argument("--no-autostart", action="store_true", help="fail if the daemon is not running")
    o.set_defaults(func=cmd_osd_menu)

    o = osd_sub.add_parser("hide", parents=[common], help="hide the OSD immediately")
    o.set_defaults(func=cmd_osd_hide)

    o = osd_sub.add_parser("reload", parents=[common], help="reload config and reposition the OSD")
    o.set_defaults(func=cmd_osd_reload)

    o = osd_sub.add_parser("quit", parents=[common], help="stop the OSD daemon")
    o.set_defaults(func=cmd_osd_quit)

    # -- gui ---------------------------------------------------------------
    p = sub.add_parser("gui", parents=[common], help="launch the GTK4/libadwaita controller app")
    p.add_argument(
        "--page",
        choices=("controls", "color", "info", "explore", "firmware"),
        help="initial page to open (overrides RIKOSD_GUI_PAGE)",
    )
    p.set_defaults(func=cmd_gui)

    # -- fw (firmware lab & boot animation studio) -------------------------
    fw = sub.add_parser(
        "fw",
        help="guarded firmware inspection, patches and Bank 5 boot animation studio",
    )
    fw_sub = fw.add_subparsers(dest="fw_cmd", required=True)

    f = fw_sub.add_parser("status", parents=[common], help="read-only ISP probe (JEDEC/SR1/WP#)")
    f.set_defaults(func=cmd_fw_status)

    f = fw_sub.add_parser("inspect", parents=[common], help="inspect a local 512 KiB backup offline")
    f.add_argument("backup", nargs="?", help="backup .bin path (default: auto-detect in ~/rikosd-dumps)")
    f.set_defaults(func=cmd_fw_inspect)

    f = fw_sub.add_parser("manifest", parents=[common], help="list verified delta features in manifest.json")
    f.set_defaults(func=cmd_fw_manifest)

    f = fw_sub.add_parser(
        "bootanim",
        parents=[common],
        help="build, preview GIF, dry-run or flash a Bank 5 boot animation",
    )
    f.add_argument("--style", choices=("glider", "terminal", "pulse", "custom_gif"), default="glider")
    f.add_argument("--theme", choices=("linear", "matrix", "cyberpunk", "amber", "mono"), default="linear")
    f.add_argument("--title", default='RikHack 15.6"')
    f.add_argument("--badge1", default=">HACK")
    f.add_argument("--badge2", default="RTK::0x1920")
    f.add_argument("--status", default="hack the planet")
    f.add_argument("--hold-ms", type=int, default=1700)
    f.add_argument("--import", dest="import_path", default="", help="GIF or PNG source for --style custom_gif")
    f.add_argument("--no-palette-sync", action="store_true", help="do not update Bank 5 OSD palette (0x54000)")
    f.add_argument("--gif", default="", help="write animated GIF preview to this path")
    f.add_argument("--backup", default="", help="512 KiB backup path (default: auto-detect)")
    f.add_argument("--out-dir", default="", help="output directory for generated sectors/")
    f.add_argument("--write", action="store_true", help="flash to monitor (default is safe dry-run)")
    f.set_defaults(func=cmd_fw_bootanim)

    return parser


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------


class Options:
    def __init__(self, args: argparse.Namespace):
        self.args = args
        self.mock = bool(getattr(args, "mock", False))
        self.bus = getattr(args, "bus", None)
        self.debug = True if getattr(args, "debug", False) else None
        self.json = bool(getattr(args, "json_output", False))
        self.config_path = getattr(args, "config", None)
        self.config = load_config(self.config_path)
        self.bus = resolve_bus(self.bus, self.config)


def _print_json(obj: Any) -> None:
    print(json.dumps(obj, indent=2, default=str))


def _open(opts: Options) -> Monitor:
    return Monitor.open(
        bus=opts.bus,
        mock=opts.mock,
        debug=opts.debug,
        config=opts.config,
    )


def _exit_for_reading(reading: Reading) -> int:
    if reading.ok:
        return 0
    if reading.error:
        print(f"rikosd: {reading.name} (0x{reading.code:02X}): {reading.error}", file=sys.stderr)
    else:
        print(
            f"rikosd: {reading.name} (0x{reading.code:02X}) is not supported by the display",
            file=sys.stderr,
        )
    return 1


def _show_osd_for_reading(monitor: Monitor, reading: Reading, opts: Options) -> None:
    accent = opts.config.get("osd", {}).get("accent")
    kwargs = osd_message_for_reading(reading, monitor, accent=accent)
    reply = show_osd(**kwargs)
    if not reply.get("ok"):
        print(f"rikosd: warning: OSD failed: {reply.get('error', 'unknown error')}", file=sys.stderr)


# ---------------------------------------------------------------------------
# Commands
# ---------------------------------------------------------------------------


def cmd_info(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        info = monitor.info(refresh_caps=args.refresh_caps)
    inc = info["color_temp_increment"]
    edid = info["edid"]
    caps = info["capabilities"]
    facts: dict[str, Reading] = info["facts"]

    def fact(key: str) -> str:
        r = facts[key]
        if r.error and not r.supported:
            return f"error ({r.error})"
        if not r.supported:
            return "unsupported"
        return r.text(color_temp_increment=inc)

    facts_out = {
        key: {"code": f"0x{r.code:02X}", "name": r.name, "text": fact(key), "supported": r.supported}
        for key, r in facts.items()
    }
    if opts.json:
        _print_json(
            {
                "version": __version__,
                "connection": info["connection"],
                "bus": info["bus"],
                "mock": info["mock"],
                "edid": edid.to_dict() if edid else None,
                "capabilities": {
                    "raw": caps.raw,
                    "prot": caps.prot,
                    "type": caps.type,
                    "model": caps.model,
                    "mccs_ver": caps.mccs_ver,
                    "cmds": sorted(caps.cmds),
                    "vcp": sorted(caps.vcp),
                },
                "facts": facts_out,
                "color_temp_increment": inc,
            }
        )
        return 0

    print(f"{APP_NAME} {__version__} - monitor identity")
    print(f"  Connection    : {info['connection']}")
    if edid and edid.valid:
        print(
            f"  EDID          : {edid.manufacturer_id} ({edid.manufacturer_name}), "
            f"product 0x{edid.product_code:04X}, serial 0x{edid.serial_number:08X}, "
            f"made {edid.year}"
        )
        t = edid.preferred_timing
        if t is not None:
            size = f", {edid.width_mm} x {edid.height_mm} mm ({edid.size_inches}\")" if edid.size_inches else ""
            print(f"  Preferred mode: {t.label()}{size}")
        gamma = f"{edid.gamma:.2f}" if edid.gamma else "n/a"
        print(
            f"  EDID version  : {edid.edid_version}, {edid.extensions} extension(s), gamma {gamma}"
        )
    else:
        print("  EDID          : not available")
    if caps.raw:
        print(
            f"  Capabilities  : prot({caps.prot}) type({caps.type}) model({caps.model}) "
            f"MCCS {caps.mccs_ver}; cmd(s) {len(caps.cmds)}; {len(caps.vcp)} declared VCP codes"
        )
    else:
        print("  Capabilities  : could not be read")

    print(f"  Controller    : {fact('controller')}  [VCP 0xC8]")
    print(f"  Firmware      : {fact('firmware')}  [VCP 0xC9]")
    print(f"  VCP version   : {fact('vcp_version')}  [VCP 0xDF]")
    print(f"  Panel type    : {fact('panel_type')}  [VCP 0xB6]")
    print(f"  Sub-pixel     : {fact('subpixel_layout')}  [VCP 0xB2]")
    print(f"  H frequency   : {fact('h_freq')}  [VCP 0xAC]")
    print(f"  V frequency   : {fact('v_freq')}  [VCP 0xAE]")
    print(f"  Color temp    : {fact('color_temp')} (step {inc} K)  [VCP 0x0C / 0x0B]")
    print(f"  OSD / buttons : {fact('osd_control')}  [VCP 0xCA]")
    if caps.vcp:
        codes = " ".join(f"{c:02X}" for c in sorted(caps.vcp))
        print(f"  Declared VCPs : {codes}")
    print(
        "  Extra controls: volume (0x62), RGB black level (0x6C/0x6E/0x70) "
        "work but are undeclared"
    )
    if args.raw_caps and caps.raw:
        print("\nRaw capabilities string:")
        print(f"  {caps.raw}")
    return 0


def _format_status_line(r: Reading, inc: int) -> str:
    flags = []
    if r.error and not r.supported:
        flags.append("error")
    elif not r.supported:
        flags.append("unsupported")
    elif not r.declared:
        flags.append("undeclared")
    note = ""
    if r.error:
        note = f"  ({r.error})"
    return (
        f"0x{r.code:02X}  {r.name:<20} {r.text(color_temp_increment=inc):<24} "
        f"{r.max_value:>5}  {' '.join(flags)}{note}"
    ).rstrip()


def cmd_status(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        if args.all:
            tokens: tuple[Any, ...] = tuple(
                sorted({f.code for f in FEATURES} | {0x62, 0x6C, 0x6E, 0x70})
            )
        else:
            tokens = CONTROL_KEYS
        readings = monitor.status(tokens)
        inc = monitor.color_temp_increment
    if opts.json:
        _print_json({"connection": monitor.connection_label(), "readings": [r.to_dict(color_temp_increment=inc) for r in readings]})
        return 0
    print(f"Monitor: {monitor.connection_label()}")
    print(f"{'VCP':<6} {'Control':<20} {'Value':<24} {'Max':>5}  Notes")
    for r in readings:
        print(_format_status_line(r, inc))
    return 0


def cmd_get(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        reading = monitor.read(args.feature)
        inc = monitor.color_temp_increment
    if opts.json:
        _print_json(reading.to_dict(color_temp_increment=inc))
        return _exit_for_reading(reading)
    if reading.ok:
        parsed = (
            f"current={reading.value} max={reading.max_value} "
            f"type={'momentary' if reading.typecode == 1 else 'continuous' if reading.spec.is_continuous else 'menu'}"
        )
        declared = "declared" if reading.declared else "undeclared"
        print(
            f"VCP 0x{reading.code:02X} ({reading.name}): "
            f"{reading.text(color_temp_increment=inc)}  [{parsed}, {declared}]"
        )
    elif reading.error:
        print(
            f"VCP 0x{reading.code:02X} ({reading.name}): error: {reading.error}",
            file=sys.stderr,
        )
    else:
        print(
            f"VCP 0x{reading.code:02X} ({reading.name}): unsupported by display",
            file=sys.stderr,
        )
    if args.raw and reading.raw:
        print(f"  raw: {' '.join(f'{b:02x}' for b in reading.raw)}")
    return _exit_for_reading(reading)


def cmd_set(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        reading = monitor.set(args.feature, args.value, force=args.force, verify=not args.no_verify)
        inc = monitor.color_temp_increment
        if args.osd and reading.ok:
            _show_osd_for_reading(monitor, reading, opts)
    if opts.json:
        _print_json(reading.to_dict(color_temp_increment=inc))
    else:
        print(
            f"{reading.name} (VCP 0x{reading.code:02X}) set to "
            f"{reading.text(color_temp_increment=inc)}"
        )
    return 0


def cmd_adjust(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        reading = monitor.adjust(
            args.feature, args.delta, force=args.force, verify=not args.no_verify
        )
        inc = monitor.color_temp_increment
        if args.osd and reading.ok:
            _show_osd_for_reading(monitor, reading, opts)
    if opts.json:
        _print_json(reading.to_dict(color_temp_increment=inc))
    else:
        print(
            f"{reading.name} (VCP 0x{reading.code:02X}) is now "
            f"{reading.text(color_temp_increment=inc)}"
        )
    return 0


def cmd_controls(args: argparse.Namespace, opts: Options) -> int:
    rows = []
    for spec in FEATURES:
        reason = safety_reason(spec)
        status = "safe" if reason is None else ("read-only" if not spec.writable and not spec.dangerous else "needs --force")
        rows.append(
            {
                "code": f"0x{spec.code:02X}",
                "key": spec.key,
                "name": spec.name,
                "group": spec.group,
                "kind": spec.kind,
                "unit": spec.unit,
                "writable": spec.writable,
                "dangerous": spec.dangerous,
                "declared": spec.declared,
                "status": status,
                "values": [{"value": v, "label": label} for v, label in spec.values],
                "description": spec.description or spec.danger_note,
            }
        )
    if opts.json:
        _print_json(rows)
        return 0
    print(f"{'VCP':<6} {'Key':<20} {'Name':<22} {'Group':<8} {'Writable':<12} Notes")
    for row in rows:
        print(
            f"{row['code']:<6} {row['key']:<20} {row['name']:<22} {row['group']:<8} "
            f"{row['status']:<12} {row['description']}"
        )
    print("\nWrites to anything not marked 'safe' require --force. Raw hex codes are accepted anywhere a feature name is.")
    return 0


def cmd_caps(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        caps = monitor.capabilities(refresh=True)
    if opts.json:
        _print_json(
            {
                "raw": caps.raw,
                "prot": caps.prot,
                "type": caps.type,
                "model": caps.model,
                "mccs_ver": caps.mccs_ver,
                "cmds": [f"{c:02X}" for c in sorted(caps.cmds)],
                "vcp": {f"0x{c:02X}": caps.vcp[c] for c in sorted(caps.vcp)},
                "extras": caps.extras,
            }
        )
        return 0
    if not caps.raw:
        print("rikosd: could not read capabilities string", file=sys.stderr)
        return 1
    print(caps.raw)
    print()
    print(f"protocol={caps.prot} type={caps.type} model={caps.model} mccs_ver={caps.mccs_ver}")
    print("cmds: " + " ".join(f"{c:02X}" for c in sorted(caps.cmds)))
    print(f"vcp ({len(caps.vcp)}):")
    for code in sorted(caps.vcp):
        spec = FEATURES_BY_CODE.get(code)
        name = spec.name if spec else ""
        sub = caps.vcp[code]
        sub_text = ("  values: " + " ".join(f"{v:02X}" for v in sub)) if sub else ""
        print(f"  0x{code:02X}  {name:<26}{sub_text}")
    return 0


def cmd_timing(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        report = monitor.timing_report()
    if opts.json:
        _print_json(report.to_dict())
        return 0
    flags = []
    if report.out_of_range:
        flags.append("out-of-range")
    if report.unstable:
        flags.append("unstable")
    flag_text = ", ".join(flags) if flags else "ok"
    print(f"Timing report (DDC/CI opcode 0x07 -> 0x4E):")
    print(f"  H frequency : {report.h_freq_khz:.2f} kHz  (raw {report.h_freq_raw})")
    print(f"  V frequency : {report.v_freq_hz:.2f} Hz  (raw {report.v_freq_raw})")
    print(
        f"  Sync        : H{'+' if report.h_sync_positive else '-'} "
        f"V{'+' if report.v_sync_positive else '-'}  "
        f"(status 0x{report.status:02X}, {flag_text})"
    )
    if args.raw:
        print(f"  raw: {' '.join(f'{b:02x}' for b in report.raw)}")
    return 0


def _probe_targets(args: argparse.Namespace) -> list[Any]:
    if getattr(args, "all", False):
        return list(range(0x00, 0x100))
    if args.codes:
        return list(args.codes)
    codes: list[int] = sorted({f.code for f in FEATURES} | {0x62, 0x6C, 0x6E, 0x70})
    return codes


def _load_probe_snapshot(path_str: str) -> list[dict[str, Any]]:
    path = Path(path_str).expanduser()
    try:
        raw = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError) as exc:
        raise ValueError(f"cannot read probe snapshot {path}: {exc}") from exc
    if isinstance(raw, list):
        return [item for item in raw if isinstance(item, dict)]
    if isinstance(raw, dict) and isinstance(raw.get("results"), list):
        return [item for item in raw["results"] if isinstance(item, dict)]
    raise ValueError(f"invalid probe snapshot format in {path}")


def _save_probe_snapshot(path_str: str, connection: str, rows: list[dict[str, Any]]) -> Path:
    path = Path(path_str).expanduser()
    payload = {
        "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
        "connection": connection,
        "results": rows,
    }
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
    except OSError as exc:
        raise ValueError(f"cannot write probe snapshot {path}: {exc}") from exc
    return path


def _row_state(row: dict[str, Any]) -> str:
    if not row.get("ok"):
        return "error"
    return "supported" if row.get("supported") else "unsupported"


def diff_probe_results(
    baseline_rows: list[dict[str, Any]],
    current_rows: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Return differences between two probe result lists keyed by VCP code."""
    before = {str(r.get("code", "")).upper(): r for r in baseline_rows if r.get("code")}
    after = {str(r.get("code", "")).upper(): r for r in current_rows if r.get("code")}
    diffs: list[dict[str, Any]] = []
    for code_key in sorted(set(before) | set(after), key=lambda k: int(k, 16) if k.startswith("0X") else 0):
        old = before.get(code_key)
        new = after.get(code_key)
        if old is None and new is not None:
            diffs.append(
                {
                    "code": new["code"],
                    "name": new.get("name", ""),
                    "change": "added",
                    "old": None,
                    "new": {"state": _row_state(new), "value": new.get("value"), "max": new.get("max")},
                }
            )
            continue
        if new is None and old is not None:
            diffs.append(
                {
                    "code": old["code"],
                    "name": old.get("name", ""),
                    "change": "removed",
                    "old": {"state": _row_state(old), "value": old.get("value"), "max": old.get("max")},
                    "new": None,
                }
            )
            continue
        assert old is not None and new is not None
        old_sig = (_row_state(old), old.get("value"), old.get("max"))
        new_sig = (_row_state(new), new.get("value"), new.get("max"))
        if old_sig != new_sig:
            diffs.append(
                {
                    "code": new["code"],
                    "name": new.get("name", old.get("name", "")),
                    "change": "changed",
                    "old": {"state": old_sig[0], "value": old_sig[1], "max": old_sig[2]},
                    "new": {"state": new_sig[0], "value": new_sig[1], "max": new_sig[2]},
                }
            )
    return diffs


def cmd_probe(args: argparse.Namespace, opts: Options) -> int:
    if args.attempts is not None and args.attempts < 1:
        print("rikosd: --attempts must be >= 1", file=sys.stderr)
        return 2
    if args.all and args.codes:
        print("rikosd: cannot combine --all with explicit VCP codes", file=sys.stderr)
        return 2
    baseline_rows = _load_probe_snapshot(args.diff) if args.diff else None
    attempts = args.attempts if args.attempts is not None else (1 if args.all else 2)
    partial_diff = bool(baseline_rows is not None and not args.all and args.codes)
    if args.all:
        targets: list[Any] = list(range(0x00, 0x100))
    elif args.codes:
        targets = list(args.codes)
    elif baseline_rows is not None:
        targets = [row["code"] for row in baseline_rows if row.get("code")]
        if args.attempts is None and len(targets) > 64:
            attempts = 1
    else:
        targets = _probe_targets(args)
    results = []
    with _open(opts) as monitor:
        connection = monitor.connection_label()
        for token in targets:
            try:
                result = monitor.probe(token, attempts=attempts)
            except ValueError as exc:
                print(f"rikosd: {exc}", file=sys.stderr)
                return 2
            results.append(result)
    rows = [r.to_dict() for r in results]
    if args.save:
        _save_probe_snapshot(args.save, connection, rows)

    if baseline_rows is not None:
        diffs = diff_probe_results(baseline_rows, rows)
        if partial_diff:
            diffs = [d for d in diffs if d["change"] != "removed"]
        if opts.json:
            _print_json({"baseline": args.diff, "diffs": diffs, "results": rows})
        elif not diffs:
            print(f"No differences vs {args.diff} ({len(rows)} code(s) probed).")
        else:
            print(f"Differences vs {args.diff} ({len(diffs)} change(s)):")
            print(f"{'VCP':<6} {'Name':<24} {'Change':<10} Details")
            for d in diffs:
                old = d["old"]
                new = d["new"]
                if d["change"] == "added":
                    detail = f"-> {new['state']} ({new['value']} / {new['max']})"
                elif d["change"] == "removed":
                    detail = f"{old['state']} ({old['value']} / {old['max']}) -> (not probed)"
                elif old["state"] != new["state"]:
                    detail = f"{old['state']} -> {new['state']} ({new['value']} / {new['max']})"
                else:
                    detail = f"{old['value']} / {old['max']} -> {new['value']} / {new['max']}"
                print(f"{d['code']:<6} {d['name']:<24} {d['change']:<10} {detail}")
        return 0 if any(r.ok for r in results) else 1

    if opts.json:
        _print_json(rows)
    else:
        print(f"{'VCP':<6} {'Name':<24} {'State':<12} {'Value':<18} Raw")
        for r in results:
            if args.only_supported and not (r.ok and r.supported):
                continue
            if r.ok and r.supported:
                state = "ok"
                value = f"{r.value} / {r.max_value}"
            elif r.ok:
                state = "unsupported"
                value = "-"
            else:
                state = "error"
                value = (r.error or "")[:60]
            raw_hex = " ".join(f"{b:02x}" for b in r.raw) if r.raw else "-"
            print(f"0x{r.code:02X}  {r.name:<24} {state:<12} {value:<18} {raw_hex}")
        supported = sum(1 for r in results if r.ok and r.supported)
        unsupported = sum(1 for r in results if r.ok and not r.supported)
        errors = sum(1 for r in results if not r.ok)
        extra = f" (saved to {args.save})" if args.save else ""
        print(f"\n{supported} supported, {unsupported} unsupported, {errors} error(s){extra}")
    return 0 if any(r.ok for r in results) else 1


def cmd_watch(args: argparse.Namespace, opts: Options) -> int:
    if args.interval <= 0:
        print("rikosd: --interval must be positive", file=sys.stderr)
        return 2
    keys = list(args.codes) if args.codes else list(WATCH_DEFAULT_KEYS)
    # Validate feature names before touching the I2C bus so typos fail fast.
    parsed_codes: list[int] = []
    for key in keys:
        try:
            parsed_codes.append(parse_feature_token(key))
        except ValueError as exc:
            print(f"rikosd: {exc}", file=sys.stderr)
            return 2
    if args.new_control and 0x02 not in parsed_codes:
        keys.append("new_control_value")
    key_tuple = tuple(keys)
    with _open(opts) as monitor:
        inc = 100
        previous = monitor.snapshot(key_tuple)
        inc = monitor.color_temp_increment
        if not opts.json:
            print(
                f"Watching {len(key_tuple)} control(s) on {monitor.connection_label()} "
                f"every {args.interval:g}s (Ctrl-C to stop)",
                flush=True,
            )
            for r in previous.values():
                print(f"  {r.name:<20} {r.text(color_temp_increment=inc)}", flush=True)
        else:
            print(json.dumps({"event": "snapshot", "readings": [r.to_dict(color_temp_increment=inc) for r in previous.values()]}), flush=True)

        polls = 0
        try:
            while True:
                time.sleep(args.interval)
                current = monitor.snapshot(key_tuple)
                inc = monitor.color_temp_increment
                polls += 1
                stamp = time.strftime("%H:%M:%S")
                for code, r in current.items():
                    old = previous.get(code)
                    if old is None:
                        continue
                    if (old.ok, old.value, old.max_value) != (r.ok, r.value, r.max_value):
                        if opts.json:
                            print(
                                json.dumps(
                                    {
                                        "event": "change",
                                        "time": stamp,
                                        "code": f"0x{code:02X}",
                                        "name": r.name,
                                        "old": old.value,
                                        "new": r.value,
                                        "old_text": old.text(color_temp_increment=inc),
                                        "new_text": r.text(color_temp_increment=inc),
                                    }
                                ),
                                flush=True,
                            )
                        else:
                            print(
                                f"[{stamp}] {r.name} (0x{code:02X}): "
                                f"{old.text(color_temp_increment=inc)} -> {r.text(color_temp_increment=inc)}"
                                + ("  [error]" if r.error else ""),
                                flush=True,
                            )
                        if args.osd and r.ok:
                            _show_osd_for_reading(monitor, r, opts)
                previous = current
                if args.count and polls >= args.count:
                    break
        except KeyboardInterrupt:
            if not opts.json:
                print("\nStopped.", file=sys.stderr)
    return 0


# -- profile commands -------------------------------------------------------


def cmd_profile_list(args: argparse.Namespace, opts: Options) -> int:
    profiles = all_profiles(opts.config, cfg_file=opts.config_path)
    if opts.json:
        _print_json(
            [
                {"name": name, "source": source, "values": values}
                for name, (source, values) in profiles.items()
            ]
        )
        return 0
    if not profiles:
        print("No profiles defined yet. Capture one with: rikosd profile save <name>")
        return 0
    print(f"{'Profile':<18} {'Source':<15} Settings")
    for name, (source, values) in profiles.items():
        summary = ", ".join(f"{k}={v}" for k, v in values.items())
        print(f"{name:<18} {source:<15} {summary}")
    return 0


def cmd_profile_show(args: argparse.Namespace, opts: Options) -> int:
    name = validate_profile_name(args.name)
    profiles = all_profiles(opts.config, cfg_file=opts.config_path)
    entry = profiles.get(name)
    if entry is None:
        print(f"rikosd: unknown profile {name!r}", file=sys.stderr)
        return 1
    source, values = entry
    if opts.json:
        _print_json({"name": name, "source": source, "values": values})
        return 0
    print(f"Profile {name} ({source}):")
    for key, val in values.items():
        print(f"  {key:<20} {val}")
    return 0


def cmd_profile_apply(args: argparse.Namespace, opts: Options) -> int:
    name = validate_profile_name(args.name)
    profiles = all_profiles(opts.config, cfg_file=opts.config_path)
    entry = profiles.get(name)
    if entry is None:
        print(f"rikosd: unknown profile {name!r}", file=sys.stderr)
        return 1
    _source, values = entry
    with _open(opts) as monitor:
        results = monitor.apply_profile(values, force=args.force, verify=not args.no_verify)
        inc = monitor.color_temp_increment
    if args.osd:
        changed_count = sum(1 for _, changed in results if changed)
        detail = name if changed_count else f"{name} (already set)"
        reply = show_osd(
            title="Profile",
            value_text=detail,
            fraction=None,
            icon="preferences-desktop-display-symbolic",
            accent=opts.config.get("osd", {}).get("accent"),
        )
        if not reply.get("ok"):
            print(f"rikosd: warning: OSD failed: {reply.get('error', 'unknown error')}", file=sys.stderr)
    if opts.json:
        _print_json(
            {
                "profile": name,
                "applied": [
                    {**reading.to_dict(color_temp_increment=inc), "changed": changed}
                    for reading, changed in results
                ],
            }
        )
        return 0
    changed_count = sum(1 for _, changed in results if changed)
    print(f"Applied profile {name} ({changed_count} changed, {len(results) - changed_count} unchanged):")
    for reading, changed in results:
        tag = "updated" if changed else "unchanged"
        print(f"  {reading.name:<20} {reading.text(color_temp_increment=inc):<16} [{tag}]")
    return 0


def cmd_profile_save(args: argparse.Namespace, opts: Options) -> int:
    name = validate_profile_name(args.name)
    keys = tuple(args.controls) if args.controls else PROFILE_KEYS
    for key in keys:
        parse_feature_token(key)
    with _open(opts) as monitor:
        captured = monitor.capture_profile(keys)
    if not captured:
        print("rikosd: no supported controls read to save", file=sys.stderr)
        return 1
    dest = save_profile(name, captured, profiles_path(opts.config_path))
    if opts.json:
        _print_json({"name": name, "path": str(dest), "values": captured})
        return 0
    print(f"Saved profile {name!r} ({len(captured)} control(s)) to {dest}")
    return 0


def cmd_profile_delete(args: argparse.Namespace, opts: Options) -> int:
    name = validate_profile_name(args.name)
    dest = profiles_path(opts.config_path)
    removed = delete_profile(name, dest)
    if opts.json:
        _print_json({"name": name, "deleted": removed, "path": str(dest)})
        return 0 if removed else 1
    if removed:
        print(f"Deleted profile {name!r} from {dest}")
        return 0
    print(f"rikosd: profile {name!r} not found in {dest}", file=sys.stderr)
    return 1


def cmd_save(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        monitor.save_settings()
    if opts.json:
        _print_json({"ok": True, "saved": True})
    else:
        print("Save-settings request sent (DDC/CI opcode 0x0C).")
    return 0


def cmd_buses(args: argparse.Namespace, opts: Options) -> int:
    buses = list_i2c_buses()
    rows = []
    import os

    for bus in buses:
        accessible = os.access(bus.path, os.R_OK | os.W_OK)
        rows.append(
            {
                "bus": bus.bus,
                "path": bus.path,
                "adapter": bus.adapter,
                "accessible": accessible,
            }
        )
    if opts.json:
        _print_json(rows)
        return 0
    print(f"{'Bus':<7} {'Device':<14} {'Access':<10} Adapter")
    for row in rows:
        print(
            f"i2c-{row['bus']:<3} {row['path']:<14} "
            f"{'rw' if row['accessible'] else 'no access':<10} {row['adapter']}"
        )
    if not buses:
        print("No I2C adapters found under /sys/class/i2c-dev")
    print("\nIf the display bus shows 'no access', run: sudo scripts/install-udev.sh")
    return 0


# -- osd commands -----------------------------------------------------------


def cmd_osd_serve(args: argparse.Namespace, opts: Options) -> int:
    from . import osd

    return osd.serve(foreground=True)


def cmd_osd_ping(args: argparse.Namespace, opts: Options) -> int:
    reply = send_message({"cmd": "ping"}, autostart=False)
    if opts.json:
        _print_json(reply)
    elif reply.get("ok"):
        print(
            f"OSD daemon running: pid {reply.get('pid')}, version {reply.get('version')}, "
            f"visible={reply.get('visible')}, socket={reply.get('socket')}"
        )
    else:
        print(f"OSD daemon not running ({reply.get('error', 'no reply')})", file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_osd_show(args: argparse.Namespace, opts: Options) -> int:
    reply = show_osd(
        title=args.title,
        value_text=args.text,
        fraction=args.fraction,
        icon=args.icon,
        accent=args.accent,
        timeout_ms=args.timeout,
        autostart=not args.no_autostart,
    )
    if opts.json:
        _print_json(reply)
    elif reply.get("ok"):
        print("OSD shown.")
    else:
        print(f"rikosd: OSD failed: {reply.get('error', 'unknown error')}", file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_osd_notify(args: argparse.Namespace, opts: Options) -> int:
    with _open(opts) as monitor:
        reading = monitor.read(args.feature)
        if not reading.ok:
            return _exit_for_reading(reading)
        inc = monitor.color_temp_increment
        _show_osd_for_reading(monitor, reading, opts)
    if opts.json:
        _print_json({"ok": True, "reading": reading.to_dict(color_temp_increment=inc)})
    else:
        print(f"OSD: {reading.name} = {reading.text(color_temp_increment=inc)}")
    return 0


def cmd_osd_demo(args: argparse.Namespace, opts: Options) -> int:
    accent = opts.config.get("osd", {}).get("accent")
    cards = [
        ("Brightness", "95%", 0.95, "display-brightness-symbolic"),
        ("Volume", "14%", 0.14, "audio-volume-high-symbolic"),
        ("Contrast", "100%", 1.0, "video-display-symbolic"),
        ("Color preset", "User 1", None, "preferences-color-symbolic"),
        ("Sharpness", "2 / 4", 0.5, "applications-graphics-symbolic"),
    ]
    for title, text, fraction, icon in cards:
        reply = show_osd(
            title=title,
            value_text=text,
            fraction=fraction,
            icon=icon,
            accent=accent,
            timeout_ms=args.timeout,
        )
        if not reply.get("ok"):
            print(f"rikosd: OSD failed: {reply.get('error', 'unknown error')}", file=sys.stderr)
            return 1
        print(f"OSD: {title} = {text}", flush=True)
        time.sleep(max(0.2, args.interval))
    return 0


def cmd_osd_menu(args: argparse.Namespace, opts: Options) -> int:
    action = "open" if args.open else ("close" if args.close else "toggle")
    reply = toggle_osd_menu(
        action=action,
        mock=opts.mock,
        bus=opts.bus,
        autostart=not args.no_autostart,
    )
    if opts.json:
        _print_json(reply)
    elif reply.get("ok"):
        state = "open" if reply.get("menu_visible") else "closed"
        print(f"OSD menu {state}.")
    else:
        print(f"rikosd: OSD menu failed: {reply.get('error', 'unknown error')}", file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_osd_hide(args: argparse.Namespace, opts: Options) -> int:
    reply = send_message({"cmd": "hide"}, autostart=False)
    if opts.json:
        _print_json(reply)
    elif reply.get("ok"):
        print("OSD hidden.")
    else:
        print(f"rikosd: {reply.get('error', 'OSD daemon is not running')}", file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_osd_reload(args: argparse.Namespace, opts: Options) -> int:
    reply = send_message({"cmd": "reload"}, autostart=False)
    if opts.json:
        _print_json(reply)
    elif reply.get("ok"):
        print(f"OSD config reloaded: {json.dumps(reply.get('config', {}))}")
    else:
        print(f"rikosd: {reply.get('error', 'OSD daemon is not running')}", file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_osd_quit(args: argparse.Namespace, opts: Options) -> int:
    reply = send_message({"cmd": "quit"}, autostart=False)
    if opts.json:
        _print_json(reply)
    elif reply.get("ok"):
        print("OSD daemon stopped.")
    else:
        print(f"rikosd: {reply.get('error', 'OSD daemon is not running')}", file=sys.stderr)
    return 0 if reply.get("ok") else 1


def cmd_gui(args: argparse.Namespace, opts: Options) -> int:
    import os

    from . import gui

    if getattr(args, "page", None):
        os.environ["RIKOSD_GUI_PAGE"] = args.page
    return gui.run(
        bus=opts.bus,
        mock=opts.mock,
        debug=opts.debug,
        config=opts.config,
        config_path=opts.config_path,
    )


def _fw_bus(opts: Options) -> int:
    if opts.bus is not None:
        return int(opts.bus)
    return resolve_bus(None, opts.config) if not opts.mock else 9


def cmd_fw_status(args: argparse.Namespace, opts: Options) -> int:
    from . import firmware

    st = firmware.probe_isp(_fw_bus(opts), mock=opts.mock)
    payload = {
        "bus": st.bus,
        "jedec": st.jedec,
        "sr1": f"0x{st.sr1:02X}",
        "wp_gpio": f"0x{st.wp_gpio:04X}",
        "wp_value": f"0x{st.wp_value:02X}",
        "size": st.size,
        "mock": st.mock,
    }
    if opts.json:
        _print_json(payload)
    else:
        tag = "[mock] " if st.mock else ""
        print(
            f"{tag}ISP /dev/i2c-{st.bus}: JEDEC={st.jedec}  SR1=0x{st.sr1:02X}  "
            f"WP(0x{st.wp_gpio:04X})=0x{st.wp_value:02X}  size={st.size} B"
        )
    return 0


def cmd_fw_inspect(args: argparse.Namespace, opts: Options) -> int:
    from . import firmware

    bak = Path(args.backup).expanduser() if args.backup else firmware.find_default_backup()
    if bak is None:
        raise ConfigError("No backup found. Pass a path or place dump in ~/rikosd-dumps/.")
    info = firmware.inspect_dump(bak)
    if opts.json:
        _print_json(info)
    else:
        print(f"File: {bak}  ({info['size']} B, sum16={info['sum16']}, sha256={info['sha256'][:16]}…)")
        for b in info.get("banks", []):
            print(f"  Bank {b['bank']}: {b['ff_percent']:5.1f}% free  last={b['last_used']}")
        print(
            f"EDIDs: {len(info.get('edids', []))}  Caps: {len(info.get('caps', []))}  "
            f"FlashDB records: {info.get('flashdb', {}).get('records', 0)}"
        )
    return 0


def cmd_fw_manifest(args: argparse.Namespace, opts: Options) -> int:
    from . import firmware

    m = firmware.load_manifest()
    if opts.json:
        _print_json(m.get("features", []))
    else:
        print(f"Manifest: {m.get('board', '')}")
        for feat in m.get("features", []):
            dflt = " [default]" if feat.get("default") else ""
            print(f"  {feat['id']:22s}{dflt}  {feat.get('description', '')}")
    return 0


def cmd_fw_bootanim(args: argparse.Namespace, opts: Options) -> int:
    from . import bootanim, firmware

    cfg = bootanim.BootAnimConfig(
        style=args.style,
        theme=args.theme,
        title=args.title,
        badge1=args.badge1,
        badge2=args.badge2,
        status=args.status,
        hold_ms=args.hold_ms,
        import_path=args.import_path,
        sync_osd_palette=not args.no_palette_sync,
    )
    build = bootanim.build_bootanim(cfg)
    print(
        f"Boot animation '{cfg.style}' / '{cfg.theme}': "
        f"{build.frame_count} frames, {build.total_vlc_bytes:,} / {build.budget_bytes:,} B VLC, "
        f"{build.total_duration_ms / 1000:.2f}s total"
    )
    if args.gif:
        out_gif = Path(args.gif).expanduser()
        out_gif.parent.mkdir(parents=True, exist_ok=True)
        out_gif.write_bytes(build.gif_bytes)
        print(f"Saved animated GIF -> {out_gif}")

    bak_path = Path(args.backup).expanduser() if args.backup else firmware.find_default_backup()
    if bak_path is None:
        if args.write:
            raise ConfigError("No 512 KiB backup found. Pass --backup PATH before flashing.")
        return 0

    out_dir = Path(args.out_dir).expanduser() if args.out_dir else (firmware.DEFAULT_DUMP_DIR / "cli-bootanim-build")
    bak_bytes = bak_path.read_bytes()
    bus = _fw_bus(opts)
    addrs = bootanim.target_sector_addrs(include_palette=cfg.sync_osd_palette, include_hook=True)
    live = (
        firmware.read_live_sectors(bus, addrs, backup_fallback=bak_bytes, mock=opts.mock, log=print)
        if args.write
        else None
    )
    written = bootanim.package_bootanim_sectors(build, bak_bytes, out_dir, live_sectors=live)
    if not written:
        print("Monitor already matches this exact boot animation.")
        return 0
    firmware.flash_sector_dir(
        bus,
        out_dir / "sectors",
        wp_gpio=firmware.DEFAULT_WP_GPIO,
        dry_run=not args.write,
        mock=opts.mock,
        log=print,
    )
    return 0


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def main(argv: list[str] | None = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    if not getattr(args, "func", None):
        parser.print_help()
        return 2
    try:
        opts = Options(args)
    except RikosdError as exc:
        print(f"rikosd: {exc}", file=sys.stderr)
        return 2
    try:
        return int(args.func(args, opts) or 0)
    except SafetyError as exc:
        print(f"rikosd: blocked: {exc}", file=sys.stderr)
        return 3
    except PermissionDeniedError as exc:
        print(f"rikosd: {exc}", file=sys.stderr)
        return 1
    except (MonitorNotFoundError, UnsupportedFeatureError, VerificationError, TransportError, DdcError) as exc:
        print(f"rikosd: {exc}", file=sys.stderr)
        return 1
    except ConfigError as exc:
        print(f"rikosd: {exc}", file=sys.stderr)
        return 2
    except RikosdError as exc:
        print(f"rikosd: {exc}", file=sys.stderr)
        return 1
    except ValueError as exc:
        print(f"rikosd: {exc}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        return 0
    except KeyboardInterrupt:
        return 130


if __name__ == "__main__":  # pragma: no cover
    sys.exit(main())
