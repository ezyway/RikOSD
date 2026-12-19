"""RikOSD custom OSD overlay daemon.

GTK3 window rendered on X11 (XWayland under GNOME) so it can be positioned on
the portable monitor with absolute coordinates. Controlled over a Unix socket
by the CLI/GUI (see ipc.py) using newline-delimited JSON messages:

    {"cmd": "show", "title": "Brightness", "text": "95%",
     "fraction": 0.95, "icon": "display-brightness-symbolic",
     "accent": "#5ac8fa", "timeout_ms": 1600}
    {"cmd": "hide"} | {"cmd": "ping"} | {"cmd": "reload"} | {"cmd": "quit"}
"""

from __future__ import annotations

import fcntl
import json
import os
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, IO

from . import __version__
from .config import load_config, socket_path
from .display import MonitorGeometry, compute_osd_position, list_x_monitors, pick_x_monitor
from .ipc import sanitize_color

OSD_HEIGHT = 112
TOP_BAR_HEIGHT = 36

DEFAULT_ICON = "dialog-information-symbolic"
FALLBACK_ICONS = (
    "dialog-information-symbolic",
    "emblem-system-symbolic",
    "display-symbolic",
)


def _color_rgb(hex_color: str) -> tuple[int, int, int]:
    h = hex_color.lstrip("#")
    return int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16)


def _acquire_instance_lock(sock_path: Path) -> IO[str] | None:
    """Take an exclusive lock so only one OSD daemon can run per runtime dir.

    Returns the open lock file on success (keep it open for the process
    lifetime) or None if another daemon already holds the lock. The lock is
    released automatically by the kernel if the daemon exits or crashes.
    """
    lock_path = sock_path.with_name(sock_path.name + ".lock")
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    handle = open(lock_path, "a+")
    try:
        fcntl.flock(handle.fileno(), fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        handle.close()
        return None
    handle.seek(0)
    handle.truncate()
    handle.write(f"{os.getpid()}\n")
    handle.flush()
    return handle


def build_css(accent: str = "#5ac8fa") -> str:
    r, g, b = _color_rgb(accent)
    return f"""
window {{
    background-color: transparent;
}}
.osd-card {{
    background-color: rgba(11, 16, 26, 0.93);
    border: 1px solid rgba(255, 255, 255, 0.10);
    border-radius: 22px;
    padding: 18px 22px;
}}
.osd-icon-wrap {{
    background-color: rgba({r}, {g}, {b}, 0.18);
    border: 1px solid rgba({r}, {g}, {b}, 0.28);
    border-radius: 26px;
    min-width: 52px;
    min-height: 52px;
}}
.osd-icon-wrap image {{
    color: {accent};
    -gtk-icon-style: symbolic;
}}
.osd-title {{
    color: rgba(222, 233, 248, 0.74);
    font-family: Sans;
    font-size: 15px;
    font-weight: 600;
}}
.osd-value {{
    color: #ffffff;
    font-family: Sans;
    font-size: 23px;
    font-weight: 700;
}}
progressbar.osd-progress {{
    min-height: 9px;
}}
progressbar.osd-progress trough {{
    background-color: rgba(255, 255, 255, 0.13);
    border: none;
    border-radius: 5px;
    min-height: 9px;
}}
progressbar.osd-progress progress {{
    background-color: {accent};
    border: none;
    border-radius: 5px;
    min-height: 9px;
}}
"""


class OsdIpcServer(threading.Thread):
    """Unix-socket listener in a background thread; UI work is handed to GLib."""

    def __init__(self, daemon: "OsdDaemon", path: Path):
        super().__init__(name="rikosd-osd-ipc", daemon=True)
        self.daemon = daemon
        self.path = path
        self._stop_event = threading.Event()
        self._sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self._sock.settimeout(0.4)
        self._sock.bind(str(path))
        try:
            self._inode = os.stat(path).st_ino
        except OSError:
            self._inode = None
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
        self._sock.listen(8)

    def run(self) -> None:
        while not self._stop_event.is_set():
            try:
                conn, _ = self._sock.accept()
            except socket.timeout:
                continue
            except OSError:
                break
            try:
                with conn:
                    self._handle_connection(conn)
            except Exception as exc:  # keep serving even if one client misbehaves
                print(f"rikosd osd: client error: {exc}", file=sys.stderr, flush=True)

    def _handle_connection(self, conn: socket.socket) -> None:
        conn.settimeout(1.5)
        data = b""
        while b"\n" not in data and len(data) < 65536:
            try:
                chunk = conn.recv(4096)
            except socket.timeout:
                break
            if not chunk:
                break
            data += chunk
        if not data.strip():
            return
        try:
            message = json.loads(data.split(b"\n", 1)[0].decode("utf-8"))
        except (ValueError, UnicodeDecodeError) as exc:
            reply: dict[str, Any] = {"ok": False, "error": f"invalid JSON: {exc}"}
        else:
            if not isinstance(message, dict):
                reply = {"ok": False, "error": "message must be a JSON object"}
            else:
                reply = self.daemon.dispatch(message)
        try:
            conn.sendall((json.dumps(reply) + "\n").encode("utf-8"))
        except OSError:
            pass

    def stop(self) -> None:
        self._stop_event.set()
        try:
            self._sock.close()
        except OSError:
            pass
        try:
            # Only remove the socket if it is still the one we created; a
            # newer daemon may have replaced it after ours went stale.
            if self.path.exists() and (
                self._inode is None or os.stat(self.path).st_ino == self._inode
            ):
                self.path.unlink()
        except OSError:
            pass


class OsdDaemon:
    """The overlay window plus its message handling (all UI on main thread)."""

    def __init__(self, cfg: dict[str, Any] | None = None, *, make_server: bool = True):
        # Imports are local so the rest of RikOSD can be imported without GTK3.
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk

        self._Gtk = Gtk
        self._Gdk = Gdk
        self._GLib = GLib
        self.cfg = cfg or load_config()
        self.osd_cfg = self.cfg["osd"]
        self.width = int(self.osd_cfg.get("width", 472))
        self.height = OSD_HEIGHT
        self._accent = sanitize_color(self.osd_cfg.get("accent"), "#5ac8fa")
        self._visible = False
        self._fade_timer_id: int | None = None
        self._hide_timer_id: int | None = None
        self._position_timer_id: int | None = None
        self._fade_start = 0.0
        self._fade_from = 0.0
        self._fade_to = 0.0
        self._fade_duration = 1.0
        self._quitting = False
        self._server: OsdIpcServer | None = None
        self._loop: Any = None

        self._build_ui()

    # -- UI construction ---------------------------------------------------
    def _build_ui(self) -> None:
        Gtk = self._Gtk
        Gdk = self._Gdk

        self.window = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        self.window.set_title("RikOSD OSD")
        self.window.set_decorated(False)
        self.window.set_resizable(False)
        self.window.set_keep_above(True)
        self.window.set_skip_taskbar_hint(True)
        self.window.set_skip_pager_hint(True)
        self.window.set_accept_focus(False)
        self.window.set_focus_on_map(False)
        self.window.set_type_hint(Gdk.WindowTypeHint.NOTIFICATION)
        self.window.stick()
        self.window.set_default_size(self.width, self.height)
        screen = self.window.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            self.window.set_visual(visual)
        self.window.set_app_paintable(True)
        self.window.connect("delete-event", lambda *a: True)

        self._css = Gtk.CssProvider()
        Gtk.StyleContext.add_provider_for_screen(
            screen, self._css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )
        self._load_css(self._accent)

        self.card = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=16)
        self.card.get_style_context().add_class("osd-card")

        self.icon_wrap = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        self.icon_wrap.set_size_request(52, 52)
        self.icon_wrap.set_valign(Gtk.Align.CENTER)
        self.icon_wrap.set_halign(Gtk.Align.START)
        self.icon_wrap.get_style_context().add_class("osd-icon-wrap")
        self.icon = Gtk.Image.new_from_icon_name(DEFAULT_ICON, Gtk.IconSize.DIALOG)
        self.icon.set_pixel_size(28)
        self.icon.set_valign(Gtk.Align.CENTER)
        self.icon.set_halign(Gtk.Align.CENTER)
        self.icon_wrap.pack_start(self.icon, True, True, 0)

        right = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        right.set_valign(Gtk.Align.CENTER)
        right.set_hexpand(True)
        self.right_box = right
        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        self.title_label = Gtk.Label(label="")
        self.title_label.set_xalign(0.0)
        self.title_label.set_hexpand(True)
        self.title_label.get_style_context().add_class("osd-title")
        self.value_label = Gtk.Label(label="")
        self.value_label.set_xalign(1.0)
        self.value_label.get_style_context().add_class("osd-value")
        top.pack_start(self.title_label, True, True, 0)
        top.pack_end(self.value_label, False, False, 0)

        self.bar = Gtk.ProgressBar()
        self.bar.set_show_text(False)
        self.bar.set_no_show_all(True)
        self.bar.get_style_context().add_class("osd-progress")

        right.pack_start(top, False, False, 0)
        right.pack_start(self.bar, False, False, 0)
        self.card.pack_start(self.icon_wrap, False, False, 0)
        self.card.pack_start(right, True, True, 0)
        self.window.add(self.card)

    def _load_css(self, accent: str) -> None:
        self._css.load_from_data(build_css(accent).encode("utf-8"))

    def _apply_accent(self, accent: str) -> None:
        if accent != self._accent:
            self._accent = accent
            self._load_css(accent)

    def _resolve_icon(self, name: str) -> str:
        Gtk = self._Gtk
        theme = Gtk.IconTheme.get_default()
        if name and theme is not None and theme.has_icon(name):
            return name
        for candidate in FALLBACK_ICONS:
            if theme is None or theme.has_icon(candidate):
                return candidate
        return DEFAULT_ICON

    # -- positioning -------------------------------------------------------
    def _target_monitor(self) -> MonitorGeometry:
        preferred = self.osd_cfg.get("monitor") or "HDMI-1"
        monitors = list_x_monitors()
        mon = pick_x_monitor(monitors, preferred)
        if mon is not None:
            return mon
        screen = self.window.get_screen()
        return MonitorGeometry(
            name="screen",
            output="",
            x=0,
            y=0,
            width=screen.get_width(),
            height=screen.get_height(),
            primary=True,
        )

    def _position_window(self) -> None:
        mon = self._target_monitor()
        width = int(self.osd_cfg.get("width", 472))
        margin = int(self.osd_cfg.get("margin", 64))
        position = self.osd_cfg.get("position", "bottom-center")
        self.width = width
        x, y = compute_osd_position(
            mon, width, self.height, position=position, margin=margin
        )
        self.window.resize(width, self.height)
        self.window.move(x, y)

    # -- timers / fades ----------------------------------------------------
    def _cancel_fade(self) -> None:
        if self._fade_timer_id is not None:
            try:
                self._GLib.source_remove(self._fade_timer_id)
            except Exception:
                pass
            self._fade_timer_id = None

    def _cancel_hide_timer(self) -> None:
        if self._hide_timer_id is not None:
            try:
                self._GLib.source_remove(self._hide_timer_id)
            except Exception:
                pass
            self._hide_timer_id = None

    def _cancel_position_timer(self) -> None:
        if self._position_timer_id is not None:
            try:
                self._GLib.source_remove(self._position_timer_id)
            except Exception:
                pass
            self._position_timer_id = None

    def _start_fade(self, target: float, duration_ms: int) -> None:
        self._cancel_fade()
        self._fade_from = float(self.window.get_opacity()) if self._visible else 0.0
        self._fade_to = target
        self._fade_start = time.monotonic()
        self._fade_duration = float(max(1, duration_ms))
        self._fade_timer_id = self._GLib.timeout_add(16, self._fade_tick)

    def _fade_tick(self) -> bool:
        t = min(1.0, (time.monotonic() - self._fade_start) * 1000.0 / self._fade_duration)
        value = self._fade_from + (self._fade_to - self._fade_from) * t
        self.window.set_opacity(max(0.0, min(1.0, value)))
        if t >= 1.0:
            self._fade_timer_id = None
            if self._fade_to <= 0.0:
                self.window.hide()
                self._visible = False
            return False
        return True

    def _on_hide_timeout(self) -> bool:
        self._hide_timer_id = None
        if self._visible:
            self._start_fade(0.0, 240)
        return False

    def _reposition_idle(self) -> bool:
        self._position_timer_id = None
        if self._visible:
            self._position_window()
        return False

    # -- public UI actions (main thread) -----------------------------------
    def show_message(self, msg: dict[str, Any]) -> None:
        Gtk = self._Gtk

        title = str(msg.get("title") or "RikOSD")[:64]
        text = str(msg.get("text") or "")[:32]
        icon_name = self._resolve_icon(str(msg.get("icon") or DEFAULT_ICON))
        accent = sanitize_color(msg.get("accent"), self._accent)
        timeout_ms = msg.get("timeout_ms")
        if not isinstance(timeout_ms, (int, float)) or isinstance(timeout_ms, bool):
            timeout_ms = self.osd_cfg.get("hide_after_ms", 1600)
        timeout_ms = int(max(250, min(60000, timeout_ms)))

        self._apply_accent(accent)
        self.title_label.set_text(title)
        self.value_label.set_text(text)
        self.icon.set_from_icon_name(icon_name, Gtk.IconSize.DIALOG)
        self.icon.set_pixel_size(28)

        fraction = msg.get("fraction")
        has_bar = isinstance(fraction, (int, float)) and not isinstance(fraction, bool)
        self.right_box.set_spacing(10 if has_bar else 0)
        if has_bar:
            self.bar.set_no_show_all(False)
            self.bar.set_fraction(max(0.0, min(1.0, float(fraction))))
        else:
            self.bar.set_no_show_all(True)

        self._cancel_hide_timer()
        was_visible = self._visible
        if not was_visible:
            self._visible = True
            self.window.set_opacity(0.0)
            self.window.show_all()
            if not has_bar:
                self.bar.hide()
            else:
                self.bar.show()
            self._position_window()
            self._cancel_position_timer()
            self._position_timer_id = self._GLib.timeout_add(30, self._reposition_idle)
            self._start_fade(1.0, 140)
        else:
            if has_bar:
                self.bar.show()
            else:
                self.bar.hide()
            self._start_fade(1.0, 80)
            self.window.set_keep_above(True)
        self._hide_timer_id = self._GLib.timeout_add(timeout_ms, self._on_hide_timeout)

    def hide_now(self) -> None:
        self._cancel_hide_timer()
        self._cancel_fade()
        self._cancel_position_timer()
        self.window.set_opacity(0.0)
        self.window.hide()
        self._visible = False

    def reload_config(self) -> dict[str, Any]:
        self.cfg = load_config()
        self.osd_cfg = self.cfg["osd"]
        self._apply_accent(sanitize_color(self.osd_cfg.get("accent"), "#5ac8fa"))
        if self._visible:
            self._position_window()
            self.window.set_keep_above(True)
        return dict(self.osd_cfg)

    # -- message handling --------------------------------------------------
    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        cmd = str(msg.get("cmd") or "show").lower()
        if cmd in ("show", "notify"):
            self.show_message(msg)
            return {"ok": True, "visible": True}
        if cmd == "hide":
            self.hide_now()
            return {"ok": True, "visible": False}
        if cmd == "ping":
            return {
                "ok": True,
                "pid": os.getpid(),
                "version": __version__,
                "visible": self._visible,
                "socket": str(socket_path()),
            }
        if cmd == "reload":
            return {"ok": True, "config": self.reload_config()}
        if cmd in ("quit", "stop"):
            self._GLib.timeout_add(80, self.quit)
            return {"ok": True, "bye": True}
        return {"ok": False, "error": f"unknown OSD command {cmd!r}"}

    def dispatch(self, msg: dict[str, Any]) -> dict[str, Any]:
        """Called from the IPC thread: run handle_message on the GTK main loop."""
        done = threading.Event()
        holder: dict[str, Any] = {}

        def run() -> bool:
            try:
                holder["reply"] = self.handle_message(msg)
            except Exception as exc:  # pragma: no cover - defensive
                holder["reply"] = {"ok": False, "error": f"OSD error: {exc}"}
            finally:
                done.set()
            return False

        self._GLib.idle_add(run)
        if not done.wait(4.0):
            return {"ok": False, "error": "OSD UI did not respond in time"}
        return holder.get("reply", {"ok": True})

    # -- lifecycle ---------------------------------------------------------
    def attach_server(self, server: OsdIpcServer) -> None:
        self._server = server

    def attach_loop(self, loop: Any) -> None:
        self._loop = loop

    def quit(self) -> bool:
        if self._quitting:
            return False
        self._quitting = True
        self._cancel_hide_timer()
        self._cancel_fade()
        self._cancel_position_timer()
        if self._server is not None:
            self._server.stop()
        try:
            self.window.hide()
        except Exception:
            pass
        if self._loop is not None:
            self._loop.quit()
        else:
            self._Gtk.main_quit()
        return False


def _disable_wayland_backend() -> None:
    """The overlay needs absolute X11 positioning, so force the X11 GDK backend."""
    if os.environ.get("DISPLAY"):
        os.environ["GDK_BACKEND"] = "x11"
    elif os.path.exists("/tmp/.X11-unix/X0"):
        os.environ.setdefault("DISPLAY", ":0")
        os.environ["GDK_BACKEND"] = "x11"


def serve(foreground: bool = True) -> int:
    """Run the OSD daemon (blocks until quit)."""
    _disable_wayland_backend()
    if not os.environ.get("DISPLAY"):
        print(
            "rikosd osd: no X11 DISPLAY available; the overlay daemon needs X11/XWayland",
            file=sys.stderr,
        )
        return 1
    try:
        import gi

        gi.require_version("Gtk", "3.0")
        gi.require_version("Gdk", "3.0")
        from gi.repository import Gdk, GLib, Gtk
    except (ImportError, ValueError) as exc:
        print(f"rikosd osd: GTK3/PyGObject is required for the OSD: {exc}", file=sys.stderr)
        return 1

    if not Gtk.init_check(sys.argv[:1]):
        print("rikosd osd: cannot open X11 display", file=sys.stderr)
        return 1

    sock_path = socket_path()
    # Single instance per runtime dir: two clients autostarting at once must
    # not race each other into leaving an unreachable daemon behind.
    lock_file = _acquire_instance_lock(sock_path)
    if lock_file is None:
        print("rikosd osd: daemon already running", flush=True)
        return 0
    # We hold the lock, so any leftover socket file is stale (e.g. after a
    # crash or SIGKILL) and safe to replace.
    try:
        sock_path.unlink()
    except FileNotFoundError:
        pass
    except OSError as exc:
        lock_file.close()
        print(f"rikosd osd: cannot remove stale socket {sock_path}: {exc}", file=sys.stderr)
        return 1

    server: OsdIpcServer | None = None
    try:
        try:
            daemon = OsdDaemon()
            server = OsdIpcServer(daemon, sock_path)
        except Exception as exc:
            print(f"rikosd osd: cannot start on {sock_path}: {exc}", file=sys.stderr)
            return 1
        daemon.attach_server(server)
        loop = GLib.MainLoop()
        daemon.attach_loop(loop)
        server.start()

        def _on_signal(*_args: Any) -> bool:
            daemon.quit()
            return False

        for sig in (signal.SIGINT, signal.SIGTERM, signal.SIGHUP):
            try:
                GLib.unix_signal_add(GLib.PRIORITY_DEFAULT, sig, _on_signal)
            except Exception:
                pass

        print(f"rikosd osd: listening on {sock_path} (display {os.environ.get('DISPLAY')})", flush=True)
        try:
            loop.run()
        finally:
            server.stop()
        return 0
    finally:
        lock_file.close()
