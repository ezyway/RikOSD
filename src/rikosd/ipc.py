"""Client side of the OSD daemon IPC (newline-delimited JSON over a Unix socket)."""

from __future__ import annotations

import json
import os
import re
import socket
import subprocess
import sys
import time
from typing import Any

from .config import daemon_log_path, repo_root, runtime_dir, socket_path

_HEX_COLOR_RE = re.compile(r"^#[0-9a-fA-F]{6}$")


def entry_command(*args: str) -> list[str]:
    """Command line that re-invokes RikOSD (works from a checkout or installed)."""
    script = repo_root() / "bin" / "rikosd"
    if script.exists():
        return [sys.executable, str(script), *args]
    return [sys.executable, "-m", "rikosd", *args]


def child_env() -> dict[str, str]:
    env = os.environ.copy()
    src = str(repo_root() / "src")
    existing = env.get("PYTHONPATH", "")
    parts = [p for p in existing.split(os.pathsep) if p]
    if src not in parts:
        env["PYTHONPATH"] = os.pathsep.join([src, *parts])
    return env


def _connect(timeout: float = 0.5) -> socket.socket:
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(socket_path()))
    except Exception:
        sock.close()
        raise
    return sock


def _roundtrip(message: dict[str, Any], timeout: float = 0.5) -> dict[str, Any]:
    sock = _connect(timeout=timeout)
    try:
        payload = (json.dumps(message) + "\n").encode("utf-8")
        sock.sendall(payload)
        data = b""
        while b"\n" not in data and len(data) < 65536:
            chunk = sock.recv(4096)
            if not chunk:
                break
            data += chunk
        if not data:
            return {"ok": True}
        return json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
    finally:
        sock.close()


def daemon_running() -> bool:
    try:
        sock = _connect(timeout=0.25)
    except OSError:
        return False
    try:
        sock.sendall(b'{"cmd":"ping"}\n')
        data = sock.recv(4096)
        return b'"ok": true' in data or b'"ok":true' in data
    except OSError:
        return False
    finally:
        sock.close()


def autostart_daemon(*, wait: float = 3.0) -> bool:
    """Spawn the OSD daemon detached and wait until it answers ping."""
    runtime_dir()
    env = child_env()
    env.setdefault("DISPLAY", ":0")
    # The overlay needs X11 positioning; XWayland is fine, native Wayland is not.
    env["GDK_BACKEND"] = "x11"
    log_path = daemon_log_path()
    log_file = open(log_path, "ab")
    try:
        subprocess.Popen(
            entry_command("osd", "serve"),
            stdin=subprocess.DEVNULL,
            stdout=log_file,
            stderr=log_file,
            env=env,
            start_new_session=True,
            close_fds=True,
        )
    except OSError:
        return False
    finally:
        log_file.close()
    deadline = time.monotonic() + wait
    while time.monotonic() < deadline:
        if daemon_running():
            return True
        time.sleep(0.05)
    return False


def send_message(
    message: dict[str, Any],
    *,
    autostart: bool = True,
    timeout: float = 1.0,
) -> dict[str, Any]:
    """Send one command to the OSD daemon, starting it if needed."""
    try:
        return _roundtrip(message, timeout=timeout)
    except OSError:
        pass
    if not autostart:
        return {"ok": False, "error": "OSD daemon is not running"}
    if not autostart_daemon():
        log_tail = ""
        try:
            log_tail = daemon_log_path().read_text(errors="replace")[-400:].strip()
        except OSError:
            pass
        hint = f" (daemon log: {daemon_log_path()})"
        if log_tail:
            hint += f"\n{log_tail}"
        return {"ok": False, "error": f"could not start the OSD daemon{hint}"}
    try:
        return _roundtrip(message, timeout=timeout)
    except OSError as exc:
        return {"ok": False, "error": f"OSD daemon IPC failed: {exc}"}


def sanitize_color(value: Any, default: str = "#5ac8fa") -> str:
    if isinstance(value, str) and _HEX_COLOR_RE.match(value.strip()):
        return value.strip().lower()
    return default


def show_osd(
    *,
    title: str,
    value_text: str,
    fraction: float | None = None,
    icon: str = "emblem-system-symbolic",
    accent: str | None = None,
    timeout_ms: int | None = None,
    autostart: bool = True,
) -> dict[str, Any]:
    """Ask the OSD daemon to display a notification card."""
    message: dict[str, Any] = {
        "cmd": "show",
        "title": title,
        "text": value_text,
        "icon": icon,
    }
    if fraction is not None:
        message["fraction"] = max(0.0, min(1.0, float(fraction)))
    if accent is not None:
        message["accent"] = sanitize_color(accent, "#5ac8fa")
    if timeout_ms is not None:
        message["timeout_ms"] = int(timeout_ms)
    return send_message(message, autostart=autostart)


def osd_message_for_reading(reading, monitor, *, accent: str | None = None) -> dict[str, Any]:
    """Build a `show_osd` call for a Reading (used by CLI set/adjust/notify)."""
    spec = reading.spec
    fraction = reading.fraction()
    text = reading.text(color_temp_increment=monitor.color_temp_increment)
    return {
        "title": spec.name,
        "value_text": text,
        "fraction": fraction,
        "icon": spec.icon,
        "accent": accent,
    }


def toggle_osd_menu(
    *,
    action: str = "toggle",
    mock: bool = False,
    bus: int | None = None,
    autostart: bool = True,
) -> dict[str, Any]:
    """Ask the OSD daemon to open, close or toggle the interactive OSD menu."""
    message: dict[str, Any] = {"cmd": "menu", "action": action}
    if mock:
        message["mock"] = True
    if bus is not None:
        message["bus"] = int(bus)
    return send_message(message, autostart=autostart)
