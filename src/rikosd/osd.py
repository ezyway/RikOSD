"""RikOSD custom OSD overlay daemon.

GTK3 window rendered on X11 (XWayland under GNOME) so it can be positioned on
the portable monitor with absolute coordinates. Controlled over a Unix socket
by the CLI/GUI (see ipc.py) using newline-delimited JSON messages:

    {"cmd": "show", "title": "Brightness", "text": "95%",
     "fraction": 0.95, "icon": "display-brightness-symbolic",
     "accent": "#5ac8fa", "timeout_ms": 1600}
    {"cmd": "menu", "action": "toggle", "mock": false, "bus": 9}
    {"cmd": "hide"} | {"cmd": "ping"} | {"cmd": "reload"} | {"cmd": "quit"}
"""

from __future__ import annotations

import fcntl
import json
import os
import queue
import signal
import socket
import sys
import threading
import time
from pathlib import Path
from typing import Any, Callable, IO

from . import __version__
from .config import all_profiles, load_config, socket_path
from .display import MonitorGeometry, compute_osd_position, list_x_monitors, pick_x_monitor
from .features import FEATURES_BY_KEY, FeatureSpec, describe_value
from .ipc import sanitize_color
from .monitor import Monitor

OSD_HEIGHT = 112
TOP_BAR_HEIGHT = 36
MENU_WIDTH = 440
MENU_HEIGHT = 380

# (feature key, default step size for continuous controls)
MENU_CONTROLS: tuple[tuple[str, int], ...] = (
    ("brightness", 5),
    ("contrast", 5),
    ("sharpness", 1),
    ("volume", 5),
    ("color_preset", 1),
)

DEFAULT_ICON = "dialog-information-symbolic"
FALLBACK_ICONS = (
    "dialog-information-symbolic",
    "emblem-system-symbolic",
    "display-symbolic",
)


def step_menu_value(
    spec: FeatureSpec,
    current_value: int,
    max_value: int,
    direction: int,
    step: int = 5,
) -> int:
    """Compute the next value when stepping a menu control left/right."""
    sign = 1 if direction >= 0 else -1
    if spec.is_menu and spec.values:
        allowed = list(spec.allowed_values)
        if not allowed:
            return current_value
        if current_value in allowed:
            idx = (allowed.index(current_value) + sign) % len(allowed)
            return allowed[idx]
        return allowed[0] if sign > 0 else allowed[-1]
    upper = max_value if max_value > 0 else 100
    delta = max(1, int(step)) * sign
    return max(0, min(upper, current_value + delta))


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
.osd-menu-card {{
    background-color: rgba(11, 16, 26, 0.95);
    border: 1px solid rgba(255, 255, 255, 0.14);
    border-radius: 22px;
    padding: 18px 20px;
}}
.osd-menu-header {{
    color: #ffffff;
    font-family: Sans;
    font-size: 16px;
    font-weight: 700;
}}
.osd-menu-status {{
    color: rgba(222, 233, 248, 0.72);
    font-family: Sans;
    font-size: 12px;
}}
.osd-menu-row {{
    background-color: rgba(255, 255, 255, 0.04);
    border: 1px solid rgba(255, 255, 255, 0.06);
    border-radius: 14px;
    padding: 10px 12px;
}}
.osd-menu-row-selected {{
    background-color: rgba({r}, {g}, {b}, 0.16);
    border: 1px solid rgba({r}, {g}, {b}, 0.60);
}}
.osd-menu-label {{
    color: #eaf2ff;
    font-family: Sans;
    font-size: 14px;
    font-weight: 600;
}}
.osd-menu-val {{
    color: #ffffff;
    font-family: Sans;
    font-size: 14px;
    font-weight: 700;
}}
button.osd-menu-btn {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.09);
    color: #ffffff;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 10px;
    min-width: 34px;
    min-height: 32px;
    padding: 2px 8px;
    font-weight: 700;
}}
button.osd-menu-btn:hover {{
    background-color: rgba({r}, {g}, {b}, 0.30);
    border-color: rgba({r}, {g}, {b}, 0.55);
}}
button.osd-menu-profile {{
    background-image: none;
    background-color: rgba(255, 255, 255, 0.07);
    color: #eaf2ff;
    border: 1px solid rgba(255, 255, 255, 0.12);
    border-radius: 12px;
    padding: 5px 12px;
    font-size: 12px;
    font-weight: 600;
}}
button.osd-menu-profile:hover {{
    background-color: rgba({r}, {g}, {b}, 0.28);
    border-color: rgba({r}, {g}, {b}, 0.55);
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

        # Interactive floating OSD menu (built lazily on first `cmd: menu`).
        self._menu_window: Any = None
        self._menu_visible = False
        self._menu_mock = False
        self._menu_bus: int | None = None
        self._menu_selected = 0
        self._menu_rows: list[dict[str, Any]] = []
        self._menu_profiles_box: Any = None
        self._menu_status_label: Any = None
        self._menu_write_timers: dict[str, int] = {}
        self._menu_queue: "queue.Queue[tuple[Callable[[], Any], Callable[[Any, Exception | None], None] | None]] | None" = None
        self._menu_worker: threading.Thread | None = None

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
        self.width = int(self.osd_cfg.get("width", 472))
        self._apply_accent(sanitize_color(self.osd_cfg.get("accent"), "#5ac8fa"))
        if self._visible:
            self._position_window()
            self.window.set_keep_above(True)
        if getattr(self, "_menu_window", None) is not None:
            self._rebuild_menu_profiles()
            if self._menu_visible:
                self._position_menu_window()
        return dict(self.osd_cfg)

    # -- interactive OSD menu ----------------------------------------------
    def _ensure_menu_worker(self) -> None:
        if self._menu_worker is not None and self._menu_worker.is_alive():
            return
        self._menu_queue = queue.Queue()

        def worker_loop() -> None:
            assert self._menu_queue is not None
            while True:
                item = self._menu_queue.get()
                if item is None:  # type: ignore[comparison-overlap]
                    break
                fn, on_done = item
                try:
                    result = fn()
                    err: Exception | None = None
                except Exception as exc:
                    result = None
                    err = exc
                if on_done is not None:
                    self._GLib.idle_add(self._deliver_menu_result, on_done, result, err)

        self._menu_worker = threading.Thread(target=worker_loop, name="rikosd-osd-menu", daemon=True)
        self._menu_worker.start()

    @staticmethod
    def _deliver_menu_result(
        on_done: Callable[[Any, Exception | None], None],
        result: Any,
        error: Exception | None,
    ) -> bool:
        try:
            on_done(result, error)
        except Exception as exc:
            print(f"rikosd osd: menu callback error: {exc}", file=sys.stderr, flush=True)
        return False

    def _submit_menu_job(
        self,
        fn: Callable[[], Any],
        on_done: Callable[[Any, Exception | None], None] | None = None,
    ) -> None:
        self._ensure_menu_worker()
        assert self._menu_queue is not None
        self._menu_queue.put((fn, on_done))

    def _open_menu_monitor(self) -> Monitor:
        return Monitor.open(
            bus=self._menu_bus,
            mock=self._menu_mock,
            config=self.cfg,
        )

    def _build_menu_ui(self) -> None:
        Gtk = self._Gtk
        Gdk = self._Gdk

        win = Gtk.Window(type=Gtk.WindowType.TOPLEVEL)
        win.set_title("RikOSD Menu")
        win.set_decorated(False)
        win.set_resizable(False)
        win.set_keep_above(True)
        win.set_skip_taskbar_hint(True)
        win.set_skip_pager_hint(True)
        win.set_accept_focus(True)
        win.set_focus_on_map(True)
        win.set_type_hint(Gdk.WindowTypeHint.DIALOG)
        win.stick()
        win.set_default_size(MENU_WIDTH, MENU_HEIGHT)
        screen = win.get_screen()
        visual = screen.get_rgba_visual()
        if visual is not None:
            win.set_visual(visual)
        win.set_app_paintable(True)
        win.connect("delete-event", lambda *a: (self.close_menu() or True))
        win.connect("key-press-event", self._on_menu_key)

        card = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=10)
        card.get_style_context().add_class("osd-menu-card")

        header = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        title = Gtk.Label(label="RikOSD Controls")
        title.set_xalign(0.0)
        title.set_hexpand(True)
        title.get_style_context().add_class("osd-menu-header")
        refresh_btn = Gtk.Button(label="↻")
        refresh_btn.get_style_context().add_class("osd-menu-btn")
        refresh_btn.set_tooltip_text("Refresh values")
        refresh_btn.set_can_focus(False)
        refresh_btn.connect("clicked", lambda *a: self._refresh_menu())
        close_btn = Gtk.Button(label="×")
        close_btn.get_style_context().add_class("osd-menu-btn")
        close_btn.set_tooltip_text("Close (Esc)")
        close_btn.set_can_focus(False)
        close_btn.connect("clicked", lambda *a: self.close_menu())
        header.pack_start(title, True, True, 0)
        header.pack_end(close_btn, False, False, 0)
        header.pack_end(refresh_btn, False, False, 0)
        card.pack_start(header, False, False, 0)

        self._menu_rows = []
        for idx, (key, step) in enumerate(MENU_CONTROLS):
            spec = FEATURES_BY_KEY[key]
            row_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
            row_box.get_style_context().add_class("osd-menu-row")

            event_box = Gtk.EventBox()
            event_box.add(row_box)
            event_box.connect("button-press-event", lambda _w, _e, i=idx: self._select_menu_row(i))

            top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
            icon = Gtk.Image.new_from_icon_name(self._resolve_icon(spec.icon), Gtk.IconSize.BUTTON)
            icon.set_pixel_size(18)
            label = Gtk.Label(label=spec.name)
            label.set_xalign(0.0)
            label.set_hexpand(True)
            label.get_style_context().add_class("osd-menu-label")

            minus_btn = Gtk.Button(label="−")
            minus_btn.get_style_context().add_class("osd-menu-btn")
            minus_btn.set_can_focus(False)
            minus_btn.connect("clicked", lambda _w, i=idx: self._step_menu_row(i, -1))

            val_label = Gtk.Label(label="--")
            val_label.set_width_chars(8)
            val_label.set_xalign(0.5)
            val_label.get_style_context().add_class("osd-menu-val")

            plus_btn = Gtk.Button(label="+")
            plus_btn.get_style_context().add_class("osd-menu-btn")
            plus_btn.set_can_focus(False)
            plus_btn.connect("clicked", lambda _w, i=idx: self._step_menu_row(i, +1))

            top.pack_start(icon, False, False, 0)
            top.pack_start(label, True, True, 0)
            top.pack_start(minus_btn, False, False, 0)
            top.pack_start(val_label, False, False, 0)
            top.pack_start(plus_btn, False, False, 0)
            row_box.pack_start(top, False, False, 0)

            bar = None
            if spec.is_continuous:
                bar = Gtk.ProgressBar()
                bar.set_show_text(False)
                bar.get_style_context().add_class("osd-progress")
                row_box.pack_start(bar, False, False, 0)

            card.pack_start(event_box, False, False, 0)
            self._menu_rows.append(
                {
                    "spec": spec,
                    "step": step,
                    "box": row_box,
                    "value_label": val_label,
                    "bar": bar,
                    "value": 0,
                    "max": 100 if spec.is_continuous else 0,
                    "supported": False,
                }
            )

        self._menu_profiles_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        self._menu_profiles_box.set_no_show_all(True)
        card.pack_start(self._menu_profiles_box, False, False, 2)

        hint = Gtk.Label(label="↑/↓ select · ←/→ adjust · R refresh · Esc close")
        hint.set_xalign(0.0)
        hint.get_style_context().add_class("osd-menu-status")
        self._menu_status_label = hint
        card.pack_start(hint, False, False, 0)

        win.add(card)
        self._menu_window = win
        self._rebuild_menu_profiles()
        self._update_menu_selection()

    def _rebuild_menu_profiles(self) -> None:
        Gtk = self._Gtk
        box = getattr(self, "_menu_profiles_box", None)
        if box is None:
            return
        for child in list(box.get_children()):
            box.remove(child)
        profiles = all_profiles(self.cfg)
        if not profiles:
            box.hide()
            return
        for name in list(profiles)[:5]:
            btn = Gtk.Button(label=name)
            btn.get_style_context().add_class("osd-menu-profile")
            btn.set_can_focus(False)
            btn.connect("clicked", lambda _w, n=name: self._apply_menu_profile(n))
            box.pack_start(btn, True, True, 0)
            btn.show()
        box.show()

    def _update_menu_selection(self) -> None:
        for idx, row in enumerate(self._menu_rows):
            ctx = row["box"].get_style_context()
            if idx == self._menu_selected:
                ctx.add_class("osd-menu-row-selected")
            else:
                ctx.remove_class("osd-menu-row-selected")

    def _select_menu_row(self, index: int) -> None:
        if 0 <= index < len(self._menu_rows):
            self._menu_selected = index
            self._update_menu_selection()

    def _position_menu_window(self) -> None:
        if self._menu_window is None:
            return
        mon = self._target_monitor()
        alloc = self._menu_window.get_allocation()
        width = max(MENU_WIDTH, int(alloc.width or MENU_WIDTH))
        height = max(MENU_HEIGHT, int(alloc.height or MENU_HEIGHT))
        margin = int(self.osd_cfg.get("margin", 64))
        x, y = compute_osd_position(mon, width, height, position="center", margin=margin)
        self._menu_window.move(x, y)

    def _render_menu_row(self, row: dict[str, Any]) -> None:
        spec: FeatureSpec = row["spec"]
        if not row["supported"]:
            row["value_label"].set_text("--")
            if row["bar"] is not None:
                row["bar"].set_fraction(0.0)
            return
        row["value_label"].set_text(describe_value(spec, row["value"], row["max"]))
        if row["bar"] is not None:
            upper = row["max"] if row["max"] > 0 else 100
            row["bar"].set_fraction(max(0.0, min(1.0, row["value"] / upper)))

    def _set_menu_status(self, text: str) -> None:
        if self._menu_status_label is not None:
            self._menu_status_label.set_text(text)

    def _refresh_menu(self) -> None:
        self._set_menu_status("Reading monitor settings…")
        keys = [k for k, _ in MENU_CONTROLS]

        def work():
            with self._open_menu_monitor() as monitor:
                return monitor.read_many(keys)

        def done(readings, error) -> None:
            if error is not None:
                self._set_menu_status(f"Read failed: {error}")
                return
            by_code = {r.code: r for r in readings}
            for row in self._menu_rows:
                spec: FeatureSpec = row["spec"]
                r = by_code.get(spec.code)
                if r is not None and r.ok:
                    row["supported"] = True
                    row["value"] = r.value
                    row["max"] = r.max_value
                else:
                    row["supported"] = False
                self._render_menu_row(row)
            label = "mock" if self._menu_mock else "live"
            self._set_menu_status(f"↑/↓ select · ←/→ adjust · R refresh · Esc close ({label})")

        self._submit_menu_job(work, done)

    def _step_menu_row(self, index: int, direction: int) -> None:
        if not (0 <= index < len(self._menu_rows)):
            return
        self._select_menu_row(index)
        row = self._menu_rows[index]
        if not row["supported"]:
            return
        spec: FeatureSpec = row["spec"]
        target = step_menu_value(spec, row["value"], row["max"], direction, step=row["step"])
        if target == row["value"]:
            return
        row["value"] = target
        self._render_menu_row(row)

        old_timer = self._menu_write_timers.pop(spec.key, None)
        if old_timer is not None:
            try:
                self._GLib.source_remove(old_timer)
            except Exception:
                pass

        def commit(key=spec.key, val=target, row_ref=row) -> bool:
            self._menu_write_timers.pop(key, None)

            def work():
                with self._open_menu_monitor() as monitor:
                    return monitor.set(key, val)

            def done(reading, error) -> None:
                if error is not None:
                    self._set_menu_status(f"Write failed ({key}): {error}")
                    return
                row_ref["value"] = reading.value
                row_ref["max"] = reading.max_value
                self._render_menu_row(row_ref)
                self._set_menu_status(f"{reading.name} = {reading.text()}")

            self._submit_menu_job(work, done)
            return False

        self._menu_write_timers[spec.key] = self._GLib.timeout_add(120, commit)

    def _apply_menu_profile(self, name: str) -> None:
        profiles = all_profiles(self.cfg)
        entry = profiles.get(name)
        if entry is None:
            return
        _source, values = entry
        self._set_menu_status(f"Applying profile {name}…")

        def work():
            with self._open_menu_monitor() as monitor:
                return monitor.apply_profile(values)

        def done(_results, error) -> None:
            if error is not None:
                self._set_menu_status(f"Profile {name} failed: {error}")
                return
            self._refresh_menu()

        self._submit_menu_job(work, done)

    def _on_menu_key(self, _widget: Any, event: Any) -> bool:
        Gdk = self._Gdk
        key = event.keyval
        if key in (Gdk.KEY_Escape, Gdk.KEY_q, Gdk.KEY_Q):
            self.close_menu()
            return True
        if key in (Gdk.KEY_Up, Gdk.KEY_k, Gdk.KEY_K):
            self._select_menu_row((self._menu_selected - 1) % len(self._menu_rows))
            return True
        if key in (Gdk.KEY_Down, Gdk.KEY_j, Gdk.KEY_J):
            self._select_menu_row((self._menu_selected + 1) % len(self._menu_rows))
            return True
        if key in (Gdk.KEY_Left, Gdk.KEY_h, Gdk.KEY_H, Gdk.KEY_minus, Gdk.KEY_KP_Subtract):
            self._step_menu_row(self._menu_selected, -1)
            return True
        if key in (Gdk.KEY_Right, Gdk.KEY_l, Gdk.KEY_L, Gdk.KEY_plus, Gdk.KEY_equal, Gdk.KEY_KP_Add):
            self._step_menu_row(self._menu_selected, +1)
            return True
        if key in (Gdk.KEY_r, Gdk.KEY_R):
            self._refresh_menu()
            return True
        return False

    def open_menu(self, *, mock: bool = False, bus: int | None = None) -> None:
        self._menu_mock = bool(mock)
        self._menu_bus = bus if isinstance(bus, int) and not isinstance(bus, bool) else None
        if self._visible:
            self.hide_now()
        if self._menu_window is None:
            self._build_menu_ui()
        else:
            self._rebuild_menu_profiles()
        self._menu_visible = True
        self._menu_window.show_all()
        if self._menu_profiles_box is not None and not all_profiles(self.cfg):
            self._menu_profiles_box.hide()
        self._position_menu_window()
        self._menu_window.present()
        self._refresh_menu()

    def close_menu(self) -> None:
        self._menu_visible = False
        if self._menu_window is not None:
            try:
                self._menu_window.hide()
            except Exception:
                pass

    # -- message handling --------------------------------------------------
    def handle_message(self, msg: dict[str, Any]) -> dict[str, Any]:
        cmd = str(msg.get("cmd") or "show").lower()
        if cmd in ("show", "notify"):
            self.show_message(msg)
            return {"ok": True, "visible": True}
        if cmd == "menu":
            action = str(msg.get("action") or "toggle").lower()
            if action == "close" or (action == "toggle" and self._menu_visible):
                self.close_menu()
                return {"ok": True, "menu_visible": False}
            if action in ("open", "toggle"):
                self.open_menu(mock=bool(msg.get("mock", False)), bus=msg.get("bus"))
                return {"ok": True, "menu_visible": True}
            return {"ok": False, "error": f"unknown menu action {action!r}"}
        if cmd == "hide":
            self.hide_now()
            self.close_menu()
            return {"ok": True, "visible": False}
        if cmd == "ping":
            return {
                "ok": True,
                "pid": os.getpid(),
                "version": __version__,
                "visible": self._visible,
                "menu_visible": self._menu_visible,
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
        for timer_id in list(getattr(self, "_menu_write_timers", {}).values()):
            try:
                self._GLib.source_remove(timer_id)
            except Exception:
                pass
        menu_window = getattr(self, "_menu_window", None)
        if menu_window is not None:
            try:
                menu_window.hide()
            except Exception:
                pass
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
