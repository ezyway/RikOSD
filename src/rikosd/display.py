"""Monitor discovery: I2C bus, EDID, controller identity and X11 geometry."""

from __future__ import annotations

import glob
import os
import re
import subprocess
from dataclasses import dataclass
from pathlib import Path

from .config import repo_root
from .device import DdcDevice, Timing
from .edid import EdidInfo, parse_edid
from .errors import (
    DdcError,
    MonitorNotFoundError,
    PermissionDeniedError,
    TransportError,
)
from .transport import I2CTransport, permission_hint

NVIDIA_DRM_ROOT = Path("/sys/class/drm")


@dataclass
class BusInfo:
    bus: int
    path: str
    adapter: str = ""
    mock: bool = False


@dataclass
class MonitorGeometry:
    name: str
    output: str
    x: int
    y: int
    width: int
    height: int
    primary: bool = False

    @property
    def center(self) -> tuple[int, int]:
        return (self.x + self.width // 2, self.y + self.height // 2)


# ---------------------------------------------------------------------------
# I2C bus discovery
# ---------------------------------------------------------------------------

_DISPLAY_ADAPTER_HINTS = (
    "nvidia i2c",
    "i915 gmbus",
    "amdgpu",
    "radeon",
    "ddc",
    "drm",
)


def list_i2c_buses() -> list[BusInfo]:
    buses: list[BusInfo] = []
    for name_path in sorted(glob.glob("/sys/class/i2c-dev/i2c-*/name")):
        devdir = os.path.basename(os.path.dirname(name_path))
        try:
            bus_num = int(devdir.split("-", 1)[1])
        except (IndexError, ValueError):
            continue
        try:
            adapter = Path(name_path).read_text(errors="replace").strip()
        except OSError:
            adapter = ""
        path = f"/dev/{devdir}"
        if os.path.exists(path):
            buses.append(BusInfo(bus=bus_num, path=path, adapter=adapter))
    buses.sort(key=lambda b: b.bus)
    return buses


def bus_info(bus: int) -> BusInfo:
    path = f"/sys/class/i2c-dev/i2c-{bus}/name"
    try:
        adapter = Path(path).read_text(errors="replace").strip()
    except OSError:
        adapter = ""
    return BusInfo(bus=bus, path=f"/dev/i2c-{bus}", adapter=adapter)


def _candidate_buses() -> list[BusInfo]:
    all_buses = list_i2c_buses()
    preferred = [
        b
        for b in all_buses
        if any(hint in b.adapter.lower() for hint in _DISPLAY_ADAPTER_HINTS)
    ]
    rest = [b for b in all_buses if b not in preferred]
    return preferred + rest


def probe_bus(bus: BusInfo, timeout_attempts: int = 1) -> tuple[bool, int | None]:
    """Check whether a DDC/CI display answers on a bus.

    Returns (responds, controller_mfg_code). May raise PermissionDeniedError.
    """
    device: DdcDevice | None = None
    transport: I2CTransport | None = None
    try:
        transport = I2CTransport(bus.path)
        device = DdcDevice(
            transport,
            bus=bus.bus,
            timing=Timing(
                write_to_read=0.05,
                post_read=0.005,
                post_write=0.05,
                retry_delay=0.04,
                max_attempts=timeout_attempts,
                verify_attempts=1,
            ),
        )
        resp = device.query_vcp(0xC8, attempts=timeout_attempts)
        if resp.supported:
            return True, resp.current_value & 0xFF
        return False, None
    except PermissionDeniedError:
        raise
    except (DdcError, OSError):
        return False, None
    finally:
        if device is not None:
            device.close()
        elif transport is not None:
            transport.close()


def detect_bus(preferred: int | None = None) -> BusInfo:
    """Find the I2C bus of the DDC/CI monitor.

    Prefers Realtek controllers (mfg code 0x09) and falls back to any
    DDC/CI-responsive display.
    """
    if preferred is not None:
        path = f"/dev/i2c-{preferred}"
        if not os.path.exists(path):
            raise MonitorNotFoundError(f"I2C device {path} does not exist")
        return bus_info(preferred)

    candidates = _candidate_buses()
    if not candidates:
        raise MonitorNotFoundError(
            "No I2C adapters found under /sys/class/i2c-dev"
        )

    fallback: BusInfo | None = None
    denied: list[tuple[BusInfo, PermissionDeniedError]] = []
    errors: list[str] = []
    for bus in candidates:
        try:
            responds, mfg = probe_bus(bus)
        except PermissionDeniedError as exc:
            denied.append((bus, exc))
            errors.append(f"i2c-{bus.bus}: permission denied")
            continue
        if responds:
            if mfg == 0x09:  # RealTek
                return bus
            if fallback is None:
                fallback = bus
        else:
            errors.append(f"i2c-{bus.bus} ({bus.adapter or 'unknown'}): no display")

    if fallback is not None:
        return fallback
    if denied and len(denied) == len(candidates):
        # Include the suggested command from the first denial.
        raise denied[0][1]
    detail = "; ".join(errors[:6])
    raise MonitorNotFoundError(
        "No DDC/CI display responded on any I2C bus"
        + (f" ({detail})" if detail else "")
    )


# ---------------------------------------------------------------------------
# EDID discovery
# ---------------------------------------------------------------------------


def find_sysfs_edid() -> tuple[str | None, EdidInfo | None]:
    candidates: list[tuple[str, str, EdidInfo]] = []
    for path in sorted(glob.glob("/sys/class/drm/card*-*/edid")):
        connector = Path(path).parent.name
        try:
            data = Path(path).read_bytes()
        except OSError:
            continue
        if len(data) < 128 or data[:8] != bytes([0, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0xFF, 0]):
            continue
        info = parse_edid(data, source=path)
        if info.valid:
            candidates.append((path, connector, info))
    if not candidates:
        return None, None

    def rank(item: tuple[str, str, EdidInfo]) -> tuple[int, int, str]:
        path, connector, info = item
        rt_match = info.manufacturer_id == "RTK" and info.product_code == 0x1920
        is_hdmi = "HDMI" in connector.upper()
        return (0 if rt_match else 1, 0 if is_hdmi else 1, path)

    candidates.sort(key=rank)
    path, _connector, info = candidates[0]
    return path, info


def find_edid_for_mode(mock: bool = False) -> tuple[str | None, EdidInfo | None]:
    if mock:
        captured = Path(repo_root()) / "captures" / "edid-RTK-0x1920.bin"
        if captured.exists():
            data = captured.read_bytes()
            info = parse_edid(data, source=str(captured))
            info.source = "captured EDID"
            return str(captured), info
        return None, None
    return find_sysfs_edid()


# ---------------------------------------------------------------------------
# X11 monitor geometry (for placing the overlay on the portable monitor)
# ---------------------------------------------------------------------------

_XRANDR_MONITOR_RE = re.compile(
    r"^\s*\d+:\s+([+*]*)(\S+)\s+(\d+)/\d+x(\d+)/\d+\+(-?\d+)\+(-?\d+)(?:\s+(\S+))?"
)


def list_x_monitors(display: str | None = None) -> list[MonitorGeometry]:
    env = os.environ.copy()
    if display:
        env["DISPLAY"] = display
    else:
        env.setdefault("DISPLAY", ":0")
    try:
        proc = subprocess.run(
            ["xrandr", "--listmonitors"],
            capture_output=True,
            text=True,
            timeout=3,
            env=env,
            check=False,
        )
    except (OSError, subprocess.TimeoutExpired):
        return []
    if proc.returncode != 0:
        return []
    monitors: list[MonitorGeometry] = []
    for line in proc.stdout.splitlines():
        m = _XRANDR_MONITOR_RE.match(line)
        if not m:
            continue
        flags, name, width, height, x, y, output = m.groups()
        monitors.append(
            MonitorGeometry(
                name=name,
                output=output or name,
                x=int(x),
                y=int(y),
                width=int(width),
                height=int(height),
                primary="*" in (flags or ""),
            )
        )
    return monitors


def pick_x_monitor(
    monitors: list[MonitorGeometry], preferred: str | None = "HDMI-1"
) -> MonitorGeometry | None:
    if not monitors:
        return None
    if preferred:
        for mon in monitors:
            if preferred in (mon.name, mon.output):
                return mon
    for mon in monitors:
        if "HDMI" in mon.name.upper():
            return mon
    for mon in monitors:
        if not mon.primary:
            return mon
    return monitors[-1]


def compute_osd_position(
    monitor: MonitorGeometry,
    width: int,
    height: int,
    *,
    position: str = "bottom-center",
    margin: int = 64,
) -> tuple[int, int]:
    """Return top-left coordinates for an overlay of size width x height."""
    pos = (position or "bottom-center").lower()
    if pos == "bottom-right":
        x = monitor.x + monitor.width - width - margin
        y = monitor.y + monitor.height - height - margin
    elif pos == "bottom-left":
        x = monitor.x + margin
        y = monitor.y + monitor.height - height - margin
    elif pos == "top-center":
        x = monitor.x + (monitor.width - width) // 2
        y = monitor.y + margin
    elif pos == "top-left":
        x = monitor.x + margin
        y = monitor.y + margin
    elif pos == "top-right":
        x = monitor.x + monitor.width - width - margin
        y = monitor.y + margin
    elif pos == "center":
        x = monitor.x + (monitor.width - width) // 2
        y = monitor.y + (monitor.height - height) // 2
    else:  # bottom-center (default)
        x = monitor.x + (monitor.width - width) // 2
        y = monitor.y + monitor.height - height - margin
    # Keep the card on the target monitor.
    x = max(monitor.x, min(x, monitor.x + monitor.width - width))
    y = max(monitor.y, min(y, monitor.y + monitor.height - height))
    return x, y
