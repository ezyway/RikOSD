"""GTK4 + libadwaita controller application for RikOSD.

Four pages:
  Controls  - brightness, contrast, sharpness, volume, language
  Color     - color preset, color temperature, RGB gain / black level, shortcuts
  Info      - EDID, controller, firmware, capabilities
  Explore   - raw VCP read/probe/write, OSD preview cards

All DDC/CI work runs on a single background worker thread so the UI never
blocks; results are delivered back on the GTK main loop.
"""

from __future__ import annotations

import json
import os
import queue
import sys
import threading
import time
import traceback
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, __version__  # noqa: E402
from .cli import diff_probe_results  # noqa: E402
from .config import (  # noqa: E402
    all_profiles,
    delete_profile,
    load_config,
    profiles_path,
    save_profile,
    validate_profile_name,
)
from .errors import ConfigError, DdcError  # noqa: E402
from .features import (  # noqa: E402
    FEATURES_BY_CODE,
    FEATURES_BY_KEY,
    FeatureSpec,
    parse_feature_token,
)
from .ipc import show_osd  # noqa: E402
from .monitor import CONTROL_KEYS, PROFILE_KEYS, Monitor, ProbeResult, Reading  # noqa: E402
from .protocol import TimingReport, format_hex  # noqa: E402

SLIDER_CODES = (0x10, 0x12, 0x87, 0x62, 0x16, 0x18, 0x1A, 0x6C, 0x6E, 0x70)
COMBO_CODES = (0x14, 0xCC)
AUTO_SYNC_KEYS = ("brightness", "contrast", "sharpness", "volume", "color_preset", "new_control_value")
AUTO_SYNC_INTERVAL_MS = 2000
WRITE_BATCH_DELAY_MS = 320
WRITE_BATCH_RETRY_MS = 40

OSD_SAMPLES = (
    ("Brightness", "95%", 0.95, "display-brightness-symbolic"),
    ("Volume", "14%", 0.14, "audio-volume-high-symbolic"),
    ("Contrast", "100%", 1.0, "video-display-symbolic"),
    ("Color preset", "User 1", None, "preferences-color-symbolic"),
    ("Sharpness", "2 / 4", 0.5, "applications-graphics-symbolic"),
)


# ---------------------------------------------------------------------------
# Worker thread
# ---------------------------------------------------------------------------


class Worker:
    """Single background thread; jobs run in order, callbacks on GTK main loop."""

    def __init__(self) -> None:
        self._queue: "queue.Queue[tuple[Callable[[], Any], Callable[[Any, Exception | None], None] | None]]" = queue.Queue()
        self._thread = threading.Thread(target=self._loop, name="rikosd-gui-worker", daemon=True)
        self._thread.start()

    def submit(
        self,
        fn: Callable[[], Any],
        on_done: Callable[[Any, Exception | None], None] | None = None,
    ) -> None:
        self._queue.put((fn, on_done))

    def _loop(self) -> None:
        while True:
            fn, on_done = self._queue.get()
            try:
                result = fn()
                error: Exception | None = None
            except Exception as exc:  # delivered to the UI thread
                result = None
                error = exc
            if on_done is not None:
                GLib.idle_add(self._deliver, on_done, result, error)

    @staticmethod
    def _deliver(on_done, result, error) -> bool:
        try:
            on_done(result, error)
        except Exception:  # pragma: no cover - UI callback bug
            traceback.print_exc()
        return False


class WriteBatcher:
    """Coalesces rapid per-control edits into ordered batches with version guards.

    Prevents stale I2C read-backs from jumping sliders backwards while the user
    is still clicking or dragging, and collapses repeated edits to the same
    control into a single monitor write.
    """

    def __init__(self) -> None:
        self._pending: dict[int, tuple[int, int]] = {}  # code -> (value, version)
        self._in_flight: dict[int, int] = {}  # code -> version
        self._versions: dict[int, int] = {}  # code -> latest version

    def enqueue(self, code: int, value: int) -> int:
        ver = self._versions.get(code, 0) + 1
        self._versions[code] = ver
        self._pending[code] = (value, ver)
        return ver

    def has_pending(self) -> bool:
        return bool(self._pending)

    def pending_count(self) -> int:
        return len(self._pending)

    def in_flight_count(self) -> int:
        return len(self._in_flight)

    def is_dirty(self, code: int) -> bool:
        return code in self._pending or code in self._in_flight

    def take_batch(self) -> list[tuple[int, int, int]]:
        """Atomically pop all pending edits as [(code, value, version), ...]."""
        batch = [(code, val, ver) for code, (val, ver) in self._pending.items()]
        self._pending.clear()
        for code, _val, ver in batch:
            self._in_flight[code] = ver
        return batch

    def finish(self, code: int, version: int) -> bool:
        """Mark (code, version) done. Returns True iff no newer edit superseded it."""
        if self._in_flight.get(code) == version:
            del self._in_flight[code]
        return self._versions.get(code) == version

    def finish_batch(self, batch: list[tuple[int, int, int]]) -> set[int]:
        return {code for code, _val, ver in batch if self.finish(code, ver)}

    def clear_pending(self) -> None:
        self._pending.clear()


# ---------------------------------------------------------------------------
# Widgets
# ---------------------------------------------------------------------------


def format_control_value(spec: FeatureSpec, value: int, max_value: int) -> str:
    if spec.unit == "%":
        return f"{value}%"
    if spec.code == 0x87 and max_value:
        return f"{value} / {max_value}"
    if spec.unit:
        return f"{value} {spec.unit}"
    return str(value)


def slider_step_for_max(max_value: int) -> int:
    """Use 10-point steps for 0..100-style sliders, and 1 for small ranges (e.g. 0..4)."""
    return 10 if max_value >= 20 else 1


def format_profile_summary(values: dict[str, Any]) -> str:
    parts: list[str] = []
    for key, val in values.items():
        spec = FEATURES_BY_KEY.get(key)
        label = spec.name if spec else key
        if isinstance(val, int) and spec is not None and spec.unit == "%":
            parts.append(f"{label} {val}%")
        else:
            parts.append(f"{label} {val}")
    return " · ".join(parts)


def format_timing_h_overflow_note(h_freq_vcp: int, timing: TimingReport | None) -> str:
    if timing is None or timing.h_freq_raw <= 0:
        return ""
    h_hz = timing.h_freq_raw * 10
    if h_hz > 65535 and (h_hz % 65536) == h_freq_vcp:
        return f" (uint16 overflow: {h_hz} Hz mod 65536)"
    return ""


def filter_sweep_rows(
    rows: list[dict[str, Any]],
    *,
    show_unsupported: bool = False,
) -> list[dict[str, Any]]:
    if show_unsupported:
        return list(rows)
    return [r for r in rows if not r.get("ok") or r.get("supported")]


class SliderRow(Gtk.ListBoxRow):
    """A preferences row with title/subtitle, live value and a Gtk.Scale."""

    def __init__(
        self,
        spec: FeatureSpec,
        *,
        icon_name: str,
        on_change: Callable[[int, int], None],
    ) -> None:
        super().__init__()
        self.spec = spec
        self.on_change = on_change
        self._loading = False
        self._available = False
        self._max = 100
        self._step = slider_step_for_max(self._max)
        self.set_activatable(False)

        box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        box.set_margin_top(12)
        box.set_margin_bottom(12)
        box.set_margin_start(14)
        box.set_margin_end(14)

        top = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=12)
        icon = Gtk.Image.new_from_icon_name(icon_name)
        icon.set_valign(Gtk.Align.CENTER)
        top.append(icon)

        labels = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=2)
        labels.set_hexpand(True)
        title = Gtk.Label(label=spec.name, xalign=0.0)
        title.add_css_class("heading")
        labels.append(title)
        self.subtitle = Gtk.Label(label=spec.description or "", xalign=0.0)
        self.subtitle.add_css_class("caption")
        self.subtitle.add_css_class("dim-label")
        self.subtitle.set_visible(bool(spec.description))
        labels.append(self.subtitle)
        top.append(labels)

        self.value_label = Gtk.Label(label="--")
        self.value_label.set_xalign(1.0)
        self.value_label.set_valign(Gtk.Align.CENTER)
        self.value_label.add_css_class("heading")
        self.value_label.add_css_class("numeric")
        top.append(self.value_label)

        self.scale = Gtk.Scale.new_with_range(Gtk.Orientation.HORIZONTAL, 0, 100, 1)
        self.scale.set_hexpand(True)
        self.scale.set_draw_value(False)
        self.scale.set_increments(self._step, self._step)
        self.scale.set_sensitive(False)
        self.scale.connect("value-changed", self._on_scale_changed)

        self.minus_btn = Gtk.Button.new_from_icon_name("list-remove-symbolic")
        self.minus_btn.add_css_class("flat")
        self.minus_btn.set_valign(Gtk.Align.CENTER)
        self.minus_btn.set_tooltip_text(f"Decrease {spec.name.lower()} by {self._step}")
        self.minus_btn.set_sensitive(False)
        self.minus_btn.connect("clicked", lambda *_: self._nudge(-self._step))

        self.plus_btn = Gtk.Button.new_from_icon_name("list-add-symbolic")
        self.plus_btn.add_css_class("flat")
        self.plus_btn.set_valign(Gtk.Align.CENTER)
        self.plus_btn.set_tooltip_text(f"Increase {spec.name.lower()} by {self._step}")
        self.plus_btn.set_sensitive(False)
        self.plus_btn.connect("clicked", lambda *_: self._nudge(+self._step))

        scale_row = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        scale_row.append(self.minus_btn)
        scale_row.append(self.scale)
        scale_row.append(self.plus_btn)

        box.append(top)
        box.append(scale_row)
        self.set_child(box)

    def _nudge(self, delta: int) -> None:
        if not self._available:
            return
        cur = int(round(self.scale.get_value()))
        target = max(0, min(self._max, cur + delta))
        if target != cur:
            self.scale.set_value(target)

    def _on_scale_changed(self, _scale) -> None:
        if self._loading or not self._available:
            return
        value = int(round(self.scale.get_value()))
        self.value_label.set_text(format_control_value(self.spec, value, self._max))
        self.on_change(self.spec.code, value)

    def set_value_local(self, value: int) -> None:
        """Update the visual slider position immediately without triggering on_change."""
        if not self._available:
            return
        self._loading = True
        try:
            clamped = max(0, min(self._max, int(value)))
            self.scale.set_value(clamped)
            self.value_label.set_text(format_control_value(self.spec, clamped, self._max))
        finally:
            self._loading = False

    def set_reading(self, reading: Reading) -> None:
        self._loading = True
        try:
            if reading.ok:
                self._available = True
                max_value = reading.max_value if reading.max_value > 0 else 100
                if max_value != self._max:
                    self._max = max_value
                    self._step = slider_step_for_max(max_value)
                    self.scale.set_range(0, max_value)
                    self.scale.set_increments(self._step, self._step)
                    self.minus_btn.set_tooltip_text(f"Decrease {self.spec.name.lower()} by {self._step}")
                    self.plus_btn.set_tooltip_text(f"Increase {self.spec.name.lower()} by {self._step}")
                value = max(0, min(reading.value, max_value))
                self.scale.set_sensitive(True)
                self.minus_btn.set_sensitive(True)
                self.plus_btn.set_sensitive(True)
                if int(round(self.scale.get_value())) != value:
                    self.scale.set_value(value)
                self.value_label.set_text(format_control_value(self.spec, int(round(self.scale.get_value())), self._max))
                self.value_label.remove_css_class("dim-label")
            else:
                self._available = False
                self.scale.set_sensitive(False)
                self.minus_btn.set_sensitive(False)
                self.plus_btn.set_sensitive(False)
                self.value_label.set_text("--")
                self.value_label.add_css_class("dim-label")
        finally:
            self._loading = False

    def set_busy(self, busy: bool) -> None:
        # Keep the row usable while a write is in flight; only visually hint.
        self.scale.set_opacity(0.7 if busy else 1.0)


class RikosdWindow(Adw.ApplicationWindow):
    def __init__(
        self,
        app: Adw.Application,
        *,
        bus: int | None,
        mock: bool,
        debug: bool | None,
        config: dict[str, Any],
        config_path: str | None,
    ) -> None:
        super().__init__(application=app, title=APP_NAME)
        self.set_default_size(1080, 780)
        self.set_size_request(760, 560)
        self.bus = bus
        self.mock = mock
        self.debug = debug
        self.config = config
        self.config_path = config_path
        self.accent = config.get("osd", {}).get("accent", "#5ac8fa")
        self.monitor: Monitor | None = None
        self.worker = Worker()
        self.inc = 100
        self.readings: dict[int, Reading] = {}
        self._combo_guard: set[int] = set()
        self._osd_cycle_id: int | None = None
        self._osd_cycle_index = 0
        self._loading_count = 0
        self._auto_sync_id: int | None = None
        self._sync_in_flight = False
        self._latest_timing: TimingReport | None = None
        self._latest_info: dict[str, Any] | None = None
        self._sweep_rows: list[dict[str, Any]] = []
        self._sweep_baseline: list[dict[str, Any]] | None = None
        self._sweep_baseline_label = ""
        self._sweep_diffs: list[dict[str, Any]] = []
        self._sweep_running = False
        self._sweep_cancel = threading.Event()
        self._sweep_row_widgets: list[Gtk.Widget] = []
        self._profile_row_widgets: list[Gtk.Widget] = []
        self._batcher = WriteBatcher()
        self._batch_timer_id: int | None = None
        self._batch_in_flight = False
        self._batch_meta: dict[int, tuple[bool, bool, bool]] = {}  # code -> (announce, verbose, refresh_after)

        self.sliders: dict[int, SliderRow] = {}
        self.combos: dict[int, Adw.ComboRow] = {}
        self.combo_values: dict[int, list[int]] = {}
        self.info_rows: dict[str, Adw.ActionRow] = {}
        self.locked_rows: dict[int, Adw.ActionRow] = {}

        self._build_ui()
        self.connect("close-request", self._on_close)
        self.status_label.set_text("Connecting to monitor...")
        GLib.idle_add(self._initial_load)
        page = os.environ.get("RIKOSD_GUI_PAGE")
        if page:
            self.stack.set_visible_child_name(page)

    # -- UI construction ---------------------------------------------------
    def _build_ui(self) -> None:
        header = Adw.HeaderBar()

        self.stack = Adw.ViewStack()
        self.switcher = Adw.ViewSwitcher()
        self.switcher.set_policy(Adw.ViewSwitcherPolicy.WIDE)
        self.switcher.set_stack(self.stack)
        header.set_title_widget(self.switcher)

        self.refresh_button = Gtk.Button.new_from_icon_name("view-refresh-symbolic")
        self.refresh_button.set_tooltip_text("Re-read values from the monitor")
        self.refresh_button.connect("clicked", lambda *_: self.reload_all())
        header.pack_end(self.refresh_button)

        self.osd_button = Gtk.Button.new_from_icon_name("dialog-information-symbolic")
        self.osd_button.set_tooltip_text("Preview the custom OSD")
        self.osd_button.connect("clicked", lambda *_: self._osd_preview_current())
        header.pack_end(self.osd_button)

        self.banner = Adw.Banner(title="")
        self.banner.set_button_label("Retry")
        self.banner.connect("button-clicked", lambda *_: self.reload_all())
        self.banner.set_revealed(False)

        self.toast_overlay = Adw.ToastOverlay()
        self.toast_overlay.set_child(self.stack)
        self.toast_overlay.set_vexpand(True)

        content = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)
        content.append(self.banner)
        content.append(self.toast_overlay)

        status_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        status_box.set_margin_top(8)
        status_box.set_margin_bottom(8)
        status_box.set_margin_start(14)
        status_box.set_margin_end(14)
        self.spinner = Gtk.Spinner()
        self.spinner.set_visible(False)
        self.status_label = Gtk.Label(label="Starting...", xalign=0.0)
        self.status_label.set_hexpand(True)
        self.status_label.set_ellipsize(3)  # Pango.EllipsizeMode.END
        self.status_label.add_css_class("caption")
        self.status_label.add_css_class("dim-label")
        self.version_label = Gtk.Label(label=f"RikOSD {__version__}")
        self.version_label.add_css_class("caption")
        self.version_label.add_css_class("dim-label")
        status_box.append(self.spinner)
        status_box.append(self.status_label)
        status_box.append(self.version_label)

        toolbar = Adw.ToolbarView()
        toolbar.add_top_bar(header)
        toolbar.add_bottom_bar(status_box)
        toolbar.set_content(content)
        toolbar.add_css_class("rikosd-toolbar")

        self.set_content(toolbar)

        self.stack.add_titled_with_icon(
            self._build_controls_page(), "controls", "Controls", "video-display-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_color_page(), "color", "Color", "preferences-color-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_info_page(), "info", "Info", "emblem-system-symbolic"
        )
        self.stack.add_titled_with_icon(
            self._build_explore_page(), "explore", "Explore", "dialog-information-symbolic"
        )
        from .gui_firmware import FirmwarePage

        self._firmware_page = FirmwarePage(self)
        self.stack.add_titled_with_icon(
            self._firmware_page.widget, "firmware", "Firmware", "applications-engineering-symbolic"
        )

    def _make_slider_row(
        self, key: str, *, announce: bool = False
    ) -> SliderRow:
        spec = FEATURES_BY_KEY[key]

        def on_change(code: int, value: int) -> None:
            self._queue_set(code, value, announce=announce)

        row = SliderRow(spec, icon_name=spec.icon, on_change=on_change)
        self.sliders[spec.code] = row
        return row

    def _make_combo_row(self, key: str) -> Adw.ComboRow:
        spec = FEATURES_BY_KEY[key]
        row = Adw.ComboRow(title=spec.name, subtitle=spec.description)
        values = [v for v, _ in spec.values]
        labels = [label for _, label in spec.values]
        row.set_model(Gtk.StringList.new(labels))
        row.set_sensitive(False)
        self.combos[spec.code] = row
        self.combo_values[spec.code] = values
        row.connect("notify::selected", lambda r, _p, code=spec.code: self._on_combo_changed(code, r))
        return row

    def _make_action_row(
        self, title: str, subtitle: str = "", *, prop: bool = True
    ) -> Adw.ActionRow:
        row = Adw.ActionRow(title=title, subtitle=subtitle)
        if prop:
            row.add_css_class("property")
        try:
            row.set_subtitle_selectable(True)
        except Exception:
            pass
        return row

    def _build_controls_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        page.set_icon_name("video-display-symbolic")
        page.set_title("Controls")

        picture = Adw.PreferencesGroup()
        picture.set_title("Picture")
        picture.set_description("Changes are written over DDC/CI and verified by reading back.")
        picture.add(self._make_slider_row("brightness"))
        picture.add(self._make_slider_row("contrast"))
        picture.add(self._make_slider_row("sharpness"))
        page.add(picture)

        audio = Adw.PreferencesGroup()
        audio.set_title("Audio")
        audio.set_description("Monitor speakers. Volume works although the firmware does not declare it.")
        audio.add(self._make_slider_row("volume"))
        page.add(audio)

        settings = Adw.PreferencesGroup()
        settings.set_title("Monitor settings")
        settings.add(self._make_combo_row("language"))

        self.locked_rows[0x60] = self._make_action_row(
            "Input source",
            "Locked for safety - switching inputs can blank the display (CLI: --force)",
        )
        self.locked_rows[0x60].add_prefix(Gtk.Image.new_from_icon_name("video-display-symbolic"))
        settings.add(self.locked_rows[0x60])

        self.locked_rows[0xD6] = self._make_action_row(
            "Power mode",
            "Locked for safety - changing power mode can blank the display (CLI: --force)",
        )
        self.locked_rows[0xD6].add_prefix(Gtk.Image.new_from_icon_name("system-shutdown-symbolic"))
        settings.add(self.locked_rows[0xD6])

        save_row = self._make_action_row(
            "Save settings to monitor",
            "Send DDC/CI Save Settings (opcode 0x0C)",
            prop=False,
        )
        save_row.add_prefix(Gtk.Image.new_from_icon_name("document-save-symbolic"))
        self.save_settings_button = Gtk.Button(label="Save")
        self.save_settings_button.set_valign(Gtk.Align.CENTER)
        self.save_settings_button.connect("clicked", lambda *_: self._save_to_monitor())
        save_row.add_suffix(self.save_settings_button)
        settings.add(save_row)

        self.auto_sync_row = Adw.SwitchRow(
            title="Auto-sync hardware changes",
            subtitle="Poll physical button changes and VCP 0x02 every 2 s",
        )
        self.auto_sync_row.connect("notify::active", self._on_auto_sync_toggled)
        settings.add(self.auto_sync_row)
        page.add(settings)

        self.profiles_group = Adw.PreferencesGroup()
        self.profiles_group.set_title("Scene profiles")
        self.profiles_group.set_description(
            "Apply saved presets from config.toml and profiles.json. Only changed controls are written."
        )
        save_profile_btn = Gtk.Button(label="Save current...")
        save_profile_btn.add_css_class("flat")
        save_profile_btn.set_valign(Gtk.Align.CENTER)
        save_profile_btn.connect("clicked", lambda *_: self._on_save_profile_clicked())
        self.profiles_group.set_header_suffix(save_profile_btn)
        page.add(self.profiles_group)
        self._rebuild_profiles_group()
        return page

    def _build_color_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        page.set_icon_name("preferences-color-symbolic")
        page.set_title("Color")

        preset_group = Adw.PreferencesGroup()
        preset_group.set_title("Preset and temperature")
        preset_group.add(self._make_combo_row("color_preset"))

        self.color_temp_row = self._make_action_row("Color temperature", "Read-only (VCP 0x0C)")
        self.color_temp_row.add_prefix(Gtk.Image.new_from_icon_name("preferences-color-symbolic"))
        preset_group.add(self.color_temp_row)

        buttons = Gtk.FlowBox()
        buttons.set_selection_mode(Gtk.SelectionMode.NONE)
        buttons.set_row_spacing(6)
        buttons.set_column_spacing(6)
        buttons.set_max_children_per_line(8)
        buttons.set_margin_top(10)
        buttons.set_margin_bottom(10)
        buttons.set_margin_start(12)
        buttons.set_margin_end(12)
        neutral = Gtk.Button(label="Neutral RGB")
        neutral.set_tooltip_text("Set RGB gain to 50 and RGB black level to 80")
        neutral.add_css_class("pill")
        neutral.connect("clicked", lambda *_: self._reset_neutral_rgb())
        buttons.append(neutral)
        for value, label in FEATURES_BY_CODE[0x14].values:
            btn = Gtk.Button(label=label)
            btn.set_tooltip_text(f"Select color preset {label}")
            btn.add_css_class("pill")
            btn.connect("clicked", lambda _b, v=value: self._queue_set(0x14, v, announce=True, verbose=True))
            buttons.append(btn)
        preset_row = Gtk.ListBoxRow()
        preset_row.set_activatable(False)
        preset_row.set_child(buttons)
        preset_group.add(preset_row)
        page.add(preset_group)

        gain_group = Adw.PreferencesGroup()
        gain_group.set_title("White balance - RGB gain")
        gain_group.set_description("VCP 0x16 / 0x18 / 0x1A. Values are percentages of the reported maximum (100).")
        gain_group.add(self._make_slider_row("red_gain"))
        gain_group.add(self._make_slider_row("green_gain"))
        gain_group.add(self._make_slider_row("blue_gain"))
        page.add(gain_group)

        black_group = Adw.PreferencesGroup()
        black_group.set_title("RGB black level")
        black_group.set_description("VCP 0x6C / 0x6E / 0x70 - undeclared by the firmware but working (currently 80).")
        black_group.add(self._make_slider_row("red_black"))
        black_group.add(self._make_slider_row("green_black"))
        black_group.add(self._make_slider_row("blue_black"))
        page.add(black_group)
        return page

    def _build_info_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        page.set_icon_name("emblem-system-symbolic")
        page.set_title("Info")

        def group(title: str, keys: list[tuple[str, str]], description: str = "") -> Adw.PreferencesGroup:
            g = Adw.PreferencesGroup()
            g.set_title(title)
            if description:
                g.set_description(description)
            for key, label in keys:
                row = self._make_action_row(label, "-")
                g.add(row)
                self.info_rows[key] = row
            page.add(g)
            return g

        group(
            "Display (EDID)",
            [
                ("edid_manufacturer", "Manufacturer"),
                ("edid_product", "Product code"),
                ("edid_serial", "Serial number"),
                ("edid_made", "Manufactured"),
                ("edid_version", "EDID version"),
                ("edid_preferred", "Preferred mode"),
                ("edid_size", "Panel size"),
                ("edid_gamma", "Gamma"),
                ("edid_source", "EDID source"),
            ],
        )
        group(
            "Live timing report (opcode 0x07)",
            [
                ("timing_h_freq", "H frequency"),
                ("timing_v_freq", "V frequency"),
                ("timing_sync", "Sync polarity"),
                ("timing_status", "Status"),
                ("timing_raw", "Raw frame"),
            ],
            "Real-time timing queried via DDC/CI opcode 0x07 (reply 0x4E).",
        )
        group(
            "Controller and firmware",
            [
                ("controller", "Controller"),
                ("firmware", "Firmware level"),
                ("vcp_version", "VCP version"),
                ("panel_type", "Panel type"),
                ("subpixel", "Sub-pixel layout"),
                ("h_freq", "Horizontal frequency"),
                ("v_freq", "Vertical frequency"),
                ("color_temp", "Color temperature"),
                ("new_control", "New control value"),
                ("osd_control", "OSD / button control"),
            ],
            "Values reported by the Realtek scaler over DDC/CI (VCP reads).",
        )
        caps_group = group(
            "MCCS capabilities",
            [
                ("caps_model", "Model / protocol"),
                ("caps_mccs", "MCCS version"),
                ("caps_cmds", "Commands"),
                ("caps_vcp_count", "Declared VCP codes"),
                ("caps_vcp_list", "VCP list"),
                ("caps_raw", "Capabilities string"),
            ],
            "Read from the display; cached locally for 7 days.",
        )
        self.refresh_caps_button = Gtk.Button(label="Refresh live")
        self.refresh_caps_button.add_css_class("flat")
        self.refresh_caps_button.set_valign(Gtk.Align.CENTER)
        self.refresh_caps_button.connect("clicked", lambda *_: self._refresh_capabilities_live())
        caps_group.set_header_suffix(self.refresh_caps_button)
        group(
            "Working but undeclared",
            [("extra_controls", "Extra controls")],
        )
        if "extra_controls" in self.info_rows:
            self.info_rows["extra_controls"].set_subtitle(
                "Volume 0x62, RGB black level 0x6C / 0x6E / 0x70. "
                "Not in the capabilities string, yet they read and write correctly."
            )
        return page

    def _build_explore_page(self) -> Gtk.Widget:
        page = Adw.PreferencesPage()
        page.set_icon_name("dialog-information-symbolic")
        page.set_title("Explore")

        # --- raw read / probe ---
        read_group = Adw.PreferencesGroup()
        read_group.set_title("Raw VCP read / probe")
        read_group.set_description(
            "Read any VCP code (hex, e.g. 0xF1). Probe is more patient and reports "
            "broken or unsupported codes without failing."
        )
        read_row = Gtk.ListBoxRow()
        read_row.set_activatable(False)
        read_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        read_box.set_margin_top(10)
        read_box.set_margin_bottom(10)
        read_box.set_margin_start(12)
        read_box.set_margin_end(12)
        self.read_code_entry = Gtk.Entry()
        self.read_code_entry.set_placeholder_text("VCP code, e.g. 0xF1")
        self.read_code_entry.set_max_length(6)
        self.read_code_entry.set_width_chars(14)
        self.read_code_entry.set_hexpand(True)
        self.read_code_entry.connect("activate", lambda *_: self._on_read_raw())
        read_box.append(self.read_code_entry)
        self.read_button = Gtk.Button(label="Read")
        self.read_button.connect("clicked", lambda *_: self._on_read_raw())
        read_box.append(self.read_button)
        self.probe_button = Gtk.Button(label="Probe")
        self.probe_button.connect("clicked", lambda *_: self._on_read_raw(probe=True))
        read_box.append(self.probe_button)
        read_row.set_child(read_box)
        read_group.add(read_row)

        self.explore_result = Gtk.Label(label="Enter a VCP code and press Read.", xalign=0.0)
        self.explore_result.set_wrap(True)
        self.explore_result.set_selectable(True)
        self.explore_result.set_margin_top(2)
        self.explore_result.set_margin_bottom(2)
        self.explore_result.set_margin_start(14)
        self.explore_result.set_margin_end(14)
        self.explore_result.add_css_class("heading")
        self.explore_raw = Gtk.Label(label="", xalign=0.0)
        self.explore_raw.set_wrap(True)
        self.explore_raw.set_selectable(True)
        self.explore_raw.add_css_class("monospace")
        self.explore_raw.add_css_class("dim-label")
        self.explore_raw.set_margin_bottom(10)
        self.explore_raw.set_margin_start(14)
        self.explore_raw.set_margin_end(14)
        result_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=4)
        result_box.append(self.explore_result)
        result_box.append(self.explore_raw)
        result_row = Gtk.ListBoxRow()
        result_row.set_activatable(False)
        result_row.set_child(result_box)
        read_group.add(result_row)
        page.add(read_group)

        # --- raw write ---
        write_group = Adw.PreferencesGroup()
        write_group.set_title("Raw VCP write")
        write_group.set_description(
            "Writing an arbitrary VCP code bypasses safety checks. You will be asked "
            "to confirm. Prefer the Controls/Color pages for normal changes."
        )
        write_row = Gtk.ListBoxRow()
        write_row.set_activatable(False)
        write_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        write_box.set_margin_top(10)
        write_box.set_margin_bottom(10)
        write_box.set_margin_start(12)
        write_box.set_margin_end(12)
        self.write_code_entry = Gtk.Entry()
        self.write_code_entry.set_placeholder_text("VCP, e.g. 0x87")
        self.write_code_entry.set_max_length(6)
        self.write_code_entry.set_width_chars(8)
        write_box.append(self.write_code_entry)
        self.write_value_entry = Gtk.Entry()
        self.write_value_entry.set_placeholder_text("Value (dec or 0xNN)")
        self.write_value_entry.set_max_length(8)
        self.write_value_entry.set_width_chars(10)
        self.write_value_entry.set_hexpand(True)
        write_box.append(self.write_value_entry)
        self.write_button = Gtk.Button(label="Write...")
        self.write_button.add_css_class("destructive-action")
        self.write_button.connect("clicked", lambda *_: self._on_write_raw_clicked())
        write_box.append(self.write_button)
        write_row.set_child(write_box)
        write_group.add(write_row)
        page.add(write_group)

        # --- full VCP sweep & snapshot diff ---
        sweep_group = Adw.PreferencesGroup()
        sweep_group.set_title("VCP sweep and snapshot diff")
        sweep_group.set_description(
            "Scan 0x00..0xFF read-only, save a baseline, then press a monitor button "
            "and diff to spot what changed. Click any row to populate Raw Read/Write."
        )
        ctrl_row = Gtk.ListBoxRow()
        ctrl_row.set_activatable(False)
        ctrl_box = Gtk.FlowBox()
        ctrl_box.set_selection_mode(Gtk.SelectionMode.NONE)
        ctrl_box.set_row_spacing(6)
        ctrl_box.set_column_spacing(6)
        ctrl_box.set_max_children_per_line(6)
        ctrl_box.set_margin_top(10)
        ctrl_box.set_margin_bottom(8)
        ctrl_box.set_margin_start(12)
        ctrl_box.set_margin_end(12)

        self.sweep_button = Gtk.Button(label="Sweep all (0x00–0xFF)")
        self.sweep_button.add_css_class("suggested-action")
        self.sweep_button.connect("clicked", lambda *_: self._on_sweep_clicked())
        ctrl_box.append(self.sweep_button)

        self.sweep_save_btn = Gtk.Button(label="Save snapshot")
        self.sweep_save_btn.set_sensitive(False)
        self.sweep_save_btn.connect("clicked", lambda *_: self._on_pin_baseline())
        ctrl_box.append(self.sweep_save_btn)

        self.sweep_diff_btn = Gtk.Button(label="Sweep & diff")
        self.sweep_diff_btn.set_sensitive(False)
        self.sweep_diff_btn.connect("clicked", lambda *_: self._on_sweep_clicked(diff_mode=True))
        ctrl_box.append(self.sweep_diff_btn)

        self.sweep_export_btn = Gtk.Button(label="Export JSON...")
        self.sweep_export_btn.set_sensitive(False)
        self.sweep_export_btn.connect("clicked", lambda *_: self._on_export_snapshot())
        ctrl_box.append(self.sweep_export_btn)

        self.sweep_import_btn = Gtk.Button(label="Import JSON...")
        self.sweep_import_btn.connect("clicked", lambda *_: self._on_import_snapshot())
        ctrl_box.append(self.sweep_import_btn)

        self.sweep_show_unsupported = Gtk.CheckButton(label="Show unsupported")
        self.sweep_show_unsupported.connect("toggled", lambda *_: self._render_sweep_list())
        ctrl_box.append(self.sweep_show_unsupported)

        ctrl_row.set_child(ctrl_box)
        sweep_group.add(ctrl_row)

        prog_row = Gtk.ListBoxRow()
        prog_row.set_activatable(False)
        prog_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=6)
        prog_box.set_margin_top(4)
        prog_box.set_margin_bottom(10)
        prog_box.set_margin_start(14)
        prog_box.set_margin_end(14)
        self.sweep_progress = Gtk.ProgressBar()
        self.sweep_progress.set_visible(False)
        self.sweep_status = Gtk.Label(label="No sweep run yet.", xalign=0.0)
        self.sweep_status.add_css_class("caption")
        self.sweep_status.add_css_class("dim-label")
        self.sweep_status.set_wrap(True)
        prog_box.append(self.sweep_progress)
        prog_box.append(self.sweep_status)
        prog_row.set_child(prog_box)
        sweep_group.add(prog_row)

        self.sweep_list = Gtk.ListBox()
        self.sweep_list.set_selection_mode(Gtk.SelectionMode.NONE)
        self.sweep_list.add_css_class("boxed-list")
        self.sweep_list.connect("row-activated", self._on_sweep_row_activated)
        scroller = Gtk.ScrolledWindow()
        scroller.set_min_content_height(260)
        scroller.set_max_content_height(420)
        scroller.set_child(self.sweep_list)
        list_holder = Gtk.ListBoxRow()
        list_holder.set_activatable(False)
        list_holder.set_child(scroller)
        sweep_group.add(list_holder)
        page.add(sweep_group)

        # --- OSD preview ---
        osd_group = Adw.PreferencesGroup()
        osd_group.set_title("Custom OSD preview")
        osd_group.set_description(
            "Pops the RikOSD overlay on the portable monitor (the daemon starts "
            "automatically)."
        )
        osd_row = Gtk.ListBoxRow()
        osd_row.set_activatable(False)
        osd_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        osd_box.set_margin_top(10)
        osd_box.set_margin_bottom(10)
        osd_box.set_margin_start(12)
        osd_box.set_margin_end(12)
        for label, code in (
            ("Brightness", 0x10),
            ("Contrast", 0x12),
            ("Volume", 0x62),
            ("Sharpness", 0x87),
            ("Color preset", 0x14),
        ):
            btn = Gtk.Button(label=label)
            btn.add_css_class("pill")
            btn.connect("clicked", lambda _b, c=code: self._osd_preview_code(c))
            osd_box.append(btn)
        cycle = Gtk.Button(label="Cycle demo")
        cycle.add_css_class("pill")
        cycle.add_css_class("suggested-action")
        cycle.connect("clicked", lambda *_: self._cycle_osd())
        osd_box.append(cycle)
        osd_row.set_child(osd_box)
        osd_group.add(osd_row)
        page.add(osd_group)
        return page

    # -- status helpers ----------------------------------------------------
    def _toast(self, text: str, *, timeout: int = 3) -> None:
        toast = Adw.Toast(title=text)
        toast.set_timeout(timeout)
        self.toast_overlay.add_toast(toast)

    def _set_loading(self, loading: bool, text: str | None = None) -> None:
        if loading:
            self._loading_count += 1
        else:
            self._loading_count = max(0, self._loading_count - 1)
        busy = loading or self._loading_count > 0
        self.spinner.set_visible(busy)
        if busy:
            self.spinner.start()
        else:
            self.spinner.stop()
        if text is not None:
            self.status_label.set_text(text)
        self.refresh_button.set_sensitive(not busy)

    def _set_status(self, text: str) -> None:
        self.status_label.set_text(text)

    def _require_monitor(self) -> Monitor | None:
        if self.monitor is None:
            self._toast("Monitor is not connected yet")
            return None
        return self.monitor

    # -- data loading ------------------------------------------------------
    def _initial_load(self) -> bool:
        self.reload_all()
        return False

    def reload_all(self) -> None:
        if self._loading_count > 0:
            return
        self._set_loading(True, "Reading monitor...")

        def task():
            opened = False
            if self.monitor is None:
                self.monitor = Monitor.open(
                    bus=self.bus,
                    mock=self.mock,
                    debug=self.debug,
                    config=self.config,
                )
                opened = True
            caps = self.monitor.capabilities()
            readings = self.monitor.status(CONTROL_KEYS)
            info = self.monitor.info()
            new_ctrl = self.monitor.read(0x02)
            try:
                timing = self.monitor.timing_report()
            except DdcError:
                timing = None
            return opened, caps, readings, info, timing, new_ctrl

        self.worker.submit(task, self._on_loaded)

    def _on_loaded(self, result: Any, error: Exception | None) -> None:
        self._set_loading(False)
        if error is not None:
            self._set_status(f"Not connected: {error}")
            self.banner.set_title(f"Monitor not available: {error}")
            self.banner.set_revealed(True)
            if isinstance(error, DdcError):
                msg = str(error).splitlines()[0]
            else:
                msg = str(error)
            self._toast(msg, timeout=5)
            return
        opened, _caps, readings, info, timing, new_ctrl = result
        self.banner.set_revealed(False)
        self.inc = info.get("color_temp_increment", 100)
        self._latest_timing = timing
        self._latest_info = info
        info["timing"] = timing
        info["new_control"] = new_ctrl
        self._update_info_page(info)
        for reading in readings:
            self._store_reading(reading, respect_dirty=True)
        self._set_status_for_info(info)
        if opened:
            self._toast(f"Connected: {info['connection']}", timeout=2)

    def _set_status_for_info(self, info: dict[str, Any]) -> None:
        edid = info.get("edid")
        parts = [info["connection"]]
        if edid is not None and edid.valid:
            parts.append(
                f"{edid.manufacturer_id} 0x{edid.product_code:04X} {edid.preferred_timing.label() if edid.preferred_timing else ''}".strip()
            )
        if self.mock:
            parts.append("MOCK")
        self._set_status("  |  ".join(parts))

    # -- reading cache / widget updates -------------------------------------
    def _store_reading(self, reading: Reading, *, respect_dirty: bool = False) -> None:
        self.readings[reading.code] = reading
        code = reading.code
        if respect_dirty and self._batcher.is_dirty(code):
            return
        if code in self.sliders:
            self.sliders[code].set_reading(reading)
        elif code in self.combos:
            self._update_combo(code, reading)
        elif code == 0x0C:
            text = reading.text(color_temp_increment=self.inc) if reading.ok else "unavailable"
            self.color_temp_row.set_subtitle(f"{text}  -  read-only (VCP 0x0C)")
        elif code in self.locked_rows:
            row = self.locked_rows[code]
            if reading.ok:
                value_text = reading.text(color_temp_increment=self.inc)
                if code == 0x60:
                    row.set_subtitle(
                        f"{value_text}  -  locked for safety; switching inputs can blank the display"
                    )
                else:
                    row.set_subtitle(
                        f"{value_text}  -  locked for safety; changing power mode can blank the display"
                    )
            else:
                row.set_subtitle("unavailable")

    def _update_combo(self, code: int, reading: Reading) -> None:
        row = self.combos.get(code)
        if row is None:
            return
        self._combo_guard.add(code)
        try:
            if reading.ok:
                values = self.combo_values[code]
                if reading.value in values:
                    row.set_selected(values.index(reading.value))
                row.set_sensitive(True)
            else:
                row.set_sensitive(False)
        finally:
            self._combo_guard.discard(code)

    def _on_combo_changed(self, code: int, row: Adw.ComboRow) -> None:
        if code in self._combo_guard:
            return
        values = self.combo_values.get(code, [])
        idx = row.get_selected()
        if idx < 0 or idx >= len(values):
            return
        value = values[idx]
        cached = self.readings.get(code)
        if cached is not None and cached.ok and cached.value == value:
            return
        spec = FEATURES_BY_CODE.get(code)
        self._queue_set(code, value, announce=True, verbose=bool(spec and spec.name))

    def _update_info_page(self, info: dict[str, Any]) -> None:
        rows = self.info_rows
        edid = info.get("edid")
        if edid is not None and edid.valid:
            rows["edid_manufacturer"].set_subtitle(
                f"{edid.manufacturer_id} ({edid.manufacturer_name})"
            )
            rows["edid_product"].set_subtitle(f"0x{edid.product_code:04X} ({edid.product_code})")
            rows["edid_serial"].set_subtitle(f"0x{edid.serial_number:08X} ({edid.serial_number})")
            rows["edid_made"].set_subtitle(f"{edid.year}, week {edid.week}")
            rows["edid_version"].set_subtitle(
                f"{edid.edid_version}, {edid.extensions} extension block(s)"
            )
            t = edid.preferred_timing
            if t is not None:
                rows["edid_preferred"].set_subtitle(
                    f"{t.hactive}x{t.vactive} @ {t.refresh_rate:.2f} Hz, "
                    f"{t.pixel_clock_khz / 1000:.3f} MHz pixel clock"
                )
            if edid.size_inches:
                rows["edid_size"].set_subtitle(
                    f"{edid.width_mm} x {edid.height_mm} mm ({edid.size_inches}\")"
                )
            rows["edid_gamma"].set_subtitle(f"{edid.gamma:.2f}" if edid.gamma else "not specified")
            rows["edid_source"].set_subtitle(edid.source or "unknown")
        else:
            for key in (
                "edid_manufacturer",
                "edid_product",
                "edid_serial",
                "edid_made",
                "edid_version",
                "edid_preferred",
                "edid_size",
                "edid_gamma",
                "edid_source",
            ):
                rows[key].set_subtitle("not available")

        timing: TimingReport | None = info.get("timing")
        if timing is not None:
            flags = []
            if timing.out_of_range:
                flags.append("out-of-range")
            if timing.unstable:
                flags.append("unstable")
            rows["timing_h_freq"].set_subtitle(f"{timing.h_freq_khz:.2f} kHz  (raw {timing.h_freq_raw})")
            rows["timing_v_freq"].set_subtitle(f"{timing.v_freq_hz:.2f} Hz  (raw {timing.v_freq_raw})")
            rows["timing_sync"].set_subtitle(
                f"H{'+' if timing.h_sync_positive else '-'} V{'+' if timing.v_sync_positive else '-'}  (status 0x{timing.status:02X})"
            )
            rows["timing_status"].set_subtitle(", ".join(flags) if flags else "ok")
            rows["timing_raw"].set_subtitle(format_hex(timing.raw))
        else:
            for key in ("timing_h_freq", "timing_v_freq", "timing_sync", "timing_status", "timing_raw"):
                rows[key].set_subtitle("unavailable")

        facts: dict[str, Reading] = info.get("facts", {})
        info_keys = {
            "controller": "controller",
            "firmware": "firmware",
            "vcp_version": "vcp_version",
            "panel_type": "panel_type",
            "subpixel_layout": "subpixel",
            "h_freq": "h_freq",
            "v_freq": "v_freq",
            "color_temp": "color_temp",
            "osd_control": "osd_control",
        }
        for fact_key, row_key in info_keys.items():
            reading = facts.get(fact_key)
            if reading is None:
                text = "not available"
            elif reading.ok:
                text = reading.text(color_temp_increment=self.inc)
            elif reading.error:
                text = f"error: {reading.error}"
            else:
                text = "unsupported"
            if row_key == "color_temp" and reading is not None and reading.ok:
                text = f"{text} (step {self.inc} K)"
            if row_key == "h_freq" and reading is not None and reading.ok:
                text += format_timing_h_overflow_note(reading.value, timing)
            rows[row_key].set_subtitle(f"{text}   [VCP 0x{reading.code:02X}]" if reading else text)

        new_ctrl: Reading | None = info.get("new_control")
        if new_ctrl is not None and new_ctrl.ok:
            rows["new_control"].set_subtitle(f"{new_ctrl.text(color_temp_increment=self.inc)}   [VCP 0x02]")
        else:
            rows["new_control"].set_subtitle("unavailable   [VCP 0x02]")

        caps = info.get("capabilities")
        if caps is not None and caps.raw:
            rows["caps_model"].set_subtitle(
                f"prot={caps.prot or '?'}  type={caps.type or '?'}  model={caps.model or '?'}"
            )
            rows["caps_mccs"].set_subtitle(caps.mccs_ver or "unknown")
            rows["caps_cmds"].set_subtitle(" ".join(f"{c:02X}" for c in sorted(caps.cmds)) or "-")
            codes = sorted(caps.vcp)
            rows["caps_vcp_count"].set_subtitle(f"{len(codes)} codes")
            rows["caps_vcp_list"].set_subtitle(" ".join(f"{c:02X}" for c in codes))
            rows["caps_raw"].set_subtitle(caps.raw)
        else:
            for key in ("caps_model", "caps_mccs", "caps_cmds", "caps_vcp_count", "caps_vcp_list", "caps_raw"):
                rows[key].set_subtitle("not available")

    # -- writes (coalesced & batched) --------------------------------------
    def _schedule_batch_flush(self, delay_ms: int = WRITE_BATCH_DELAY_MS) -> None:
        if self._batch_timer_id is not None:
            GLib.source_remove(self._batch_timer_id)
        self._batch_timer_id = GLib.timeout_add(delay_ms, self._flush_write_batch)

    def _update_pending_status(self) -> None:
        pending = self._batcher.pending_count()
        if self._batch_in_flight:
            extra = f" ({pending} more queued)" if pending else ""
            self._set_status(f"Applying changes to monitor...{extra}")
        elif pending:
            noun = "change" if pending == 1 else "changes"
            self._set_status(f"Queued {pending} {noun} (batching)...")
        elif self._latest_info is not None:
            self._set_status_for_info(self._latest_info)

    def _queue_set(
        self,
        code: int,
        value: int,
        *,
        force: bool = False,
        announce: bool = False,
        verbose: bool = False,
        refresh_after: bool = False,
    ) -> None:
        monitor = self.monitor
        if monitor is None:
            self._toast("Monitor is not connected yet")
            if code in self.sliders:
                cached = self.readings.get(code)
                if cached is not None:
                    self.sliders[code].set_reading(cached)
            return
        if force:
            self._send_immediate_set(code, value, force=True, announce=announce, verbose=verbose, refresh_after=refresh_after)
            return
        if code in self.combos:
            values = self.combo_values.get(code, [])
            if value in values:
                row = self.combos[code]
                self._combo_guard.add(code)
                try:
                    row.set_selected(values.index(value))
                finally:
                    self._combo_guard.discard(code)
        self._batcher.enqueue(code, value)
        prev_ann, prev_verb, prev_ref = self._batch_meta.get(code, (False, False, False))
        self._batch_meta[code] = (prev_ann or announce, prev_verb or verbose, prev_ref or refresh_after)
        self._update_pending_status()
        # Always reset the trailing debounce window so rapid clicks batch into
        # one clean flush instead of stacking dozens of slow I2C writes.
        self._schedule_batch_flush(WRITE_BATCH_DELAY_MS)

    def _flush_write_batch(self) -> bool:
        self._batch_timer_id = None
        if self._batch_in_flight or not self._batcher.has_pending():
            return False
        monitor = self.monitor
        if monitor is None:
            self._batcher.clear_pending()
            self._batch_meta.clear()
            return False
        batch = self._batcher.take_batch()
        meta = {code: self._batch_meta.pop(code, (False, False, False)) for code, _v, _ver in batch}
        self._batch_in_flight = True
        self.spinner.set_visible(True)
        self.spinner.start()
        self._update_pending_status()

        plan = {code: val for code, val, _ver in batch}

        def task():
            # Single I2C lock hold; skips any control already at target value.
            return monitor.apply_profile(plan)

        def done(results: list[tuple[Reading, bool]] | None, error: Exception | None) -> None:
            self._batch_in_flight = False
            current_codes = self._batcher.finish_batch(batch)
            if self._loading_count == 0 and not self._batcher.has_pending():
                self.spinner.stop()
                self.spinner.set_visible(False)

            if error is not None:
                self._toast(f"Write batch failed: {error}", timeout=5)
                stale_codes = [code for code in current_codes]
                if stale_codes:
                    self._refresh_codes(stale_codes)
            else:
                refresh_extra: list[int] = []
                toasts: list[str] = []
                for reading, _changed in results or []:
                    self.readings[reading.code] = reading
                    if reading.code not in current_codes:
                        # A newer click/drag already superseded this value; do
                        # not snap the slider backwards.
                        continue
                    self._store_reading(reading, respect_dirty=True)
                    announce, verbose, refresh_after = meta.get(reading.code, (False, False, False))
                    if announce or verbose:
                        spec = FEATURES_BY_CODE.get(reading.code)
                        name = spec.name if spec else f"VCP 0x{reading.code:02X}"
                        toasts.append(f"{name}: {reading.text(color_temp_increment=self.inc)}")
                    if refresh_after or reading.code == 0x14:
                        refresh_extra.extend([0x0C, 0x16, 0x18, 0x1A, 0x6C, 0x6E, 0x70])
                    if reading.code == 0xCC:
                        refresh_extra.append(0xCC)
                if toasts:
                    self._toast("  ·  ".join(toasts), timeout=2)
                if refresh_extra:
                    self._refresh_codes(list(dict.fromkeys(refresh_extra)))

            self._update_pending_status()
            if self._batcher.has_pending() and self._batch_timer_id is None:
                self._schedule_batch_flush(WRITE_BATCH_RETRY_MS)

        self.worker.submit(task, done)
        return False

    def _send_immediate_set(
        self,
        code: int,
        value: int,
        *,
        force: bool = False,
        announce: bool = False,
        verbose: bool = False,
        refresh_after: bool = False,
    ) -> None:
        monitor = self.monitor
        if monitor is None:
            return
        spec = FEATURES_BY_CODE.get(code)
        name = spec.name if spec else f"VCP 0x{code:02X}"

        def task():
            return monitor.set(code, value, force=force)

        def done(reading: Reading | None, error: Exception | None) -> None:
            if error is not None:
                self._toast(f"{name}: {error}", timeout=5)
                self._refresh_codes([code])
                return
            assert reading is not None
            self._store_reading(reading, respect_dirty=True)
            if announce or verbose:
                self._toast(f"{name}: {reading.text(color_temp_increment=self.inc)}", timeout=2)
            if refresh_after:
                self._refresh_codes([0x0C, 0x16, 0x18, 0x1A, 0x6C, 0x6E, 0x70])

        self.worker.submit(task, done)

    def _reset_neutral_rgb(self) -> None:
        if self.monitor is None:
            self._toast("Monitor is not connected yet")
            return
        plan = (
            (0x16, 50),
            (0x18, 50),
            (0x1A, 50),
            (0x6C, 80),
            (0x6E, 80),
            (0x70, 80),
        )
        for code, value in plan:
            if code in self.sliders:
                self.sliders[code].set_value_local(value)
            self._batcher.enqueue(code, value)
            self._batch_meta[code] = (False, False, False)
        self._update_pending_status()
        self._schedule_batch_flush(WRITE_BATCH_DELAY_MS)
        self._toast("Queued neutral RGB (50 / 80)", timeout=2)

    def _refresh_codes(self, codes: list[int]) -> None:
        monitor = self.monitor
        if monitor is None:
            return

        def task():
            return monitor.read_many(codes)

        def done(readings: list[Reading] | None, error: Exception | None) -> None:
            if error is not None or readings is None:
                return
            self.inc = monitor.color_temp_increment
            for reading in readings:
                if reading.code in self.sliders or reading.code in self.combos or reading.code in (0x0C, 0x60, 0xD6):
                    self._store_reading(reading, respect_dirty=True)
                elif 0x6C <= reading.code <= 0x70 or reading.code in (0x16, 0x18, 0x1A):
                    self._store_reading(reading, respect_dirty=True)

        self.worker.submit(task, done)

    def _refresh_capabilities_live(self) -> None:
        monitor = self._require_monitor()
        if monitor is None:
            return
        self.refresh_caps_button.set_sensitive(False)
        self._set_loading(True, "Refreshing capabilities live...")

        def task():
            return monitor.capabilities(refresh=True)

        def done(caps, error) -> None:
            self._set_loading(False)
            self.refresh_caps_button.set_sensitive(True)
            if error is not None:
                self._toast(f"Capabilities refresh failed: {error}", timeout=5)
                return
            info = dict(self._latest_info or {})
            info["capabilities"] = caps
            self._latest_info = info
            self._update_info_page(info)
            self._toast(f"Refreshed {len(caps.vcp)} declared VCP code(s)", timeout=2)

        self.worker.submit(task, done)

    # -- scene profiles, save & auto-sync ----------------------------------
    def _rebuild_profiles_group(self) -> None:
        for widget in self._profile_row_widgets:
            self.profiles_group.remove(widget)
        self._profile_row_widgets.clear()
        profiles = all_profiles(self.config, cfg_file=self.config_path)
        if not profiles:
            empty = Adw.ActionRow(
                title="No profiles yet",
                subtitle="Click Save current... to capture your display, audio and color settings.",
            )
            empty.add_css_class("dim-label")
            self.profiles_group.add(empty)
            self._profile_row_widgets.append(empty)
            return
        for name, (source, values) in profiles.items():
            summary = format_profile_summary(values)
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(name),
                subtitle=GLib.markup_escape_text(f"{summary}  ({source})"),
            )
            apply_btn = Gtk.Button(label="Apply")
            apply_btn.set_valign(Gtk.Align.CENTER)
            apply_btn.connect("clicked", lambda _b, n=name: self._apply_profile(n))
            row.add_suffix(apply_btn)
            if source == "profiles.json":
                del_btn = Gtk.Button.new_from_icon_name("user-trash-symbolic")
                del_btn.add_css_class("flat")
                del_btn.set_valign(Gtk.Align.CENTER)
                del_btn.set_tooltip_text(f"Delete profile {name}")
                del_btn.connect("clicked", lambda _b, n=name: self._delete_profile(n))
                row.add_suffix(del_btn)
            self.profiles_group.add(row)
            self._profile_row_widgets.append(row)

    def _on_save_profile_clicked(self) -> None:
        if self._require_monitor() is None:
            return
        dialog = Adw.AlertDialog(
            heading="Save scene profile",
            body="Captures current safe display, audio and color settings to profiles.json.",
        )
        entry = Gtk.Entry()
        entry.set_placeholder_text("Profile name, e.g. night, coding, movie")
        entry.set_activates_default(True)
        dialog.set_extra_child(entry)
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("save", "Save")
        dialog.set_response_appearance("save", Adw.ResponseAppearance.SUGGESTED)
        dialog.set_default_response("save")
        dialog.set_close_response("cancel")

        def on_choose(dlg, result) -> None:
            try:
                response = dlg.choose_finish(result)
            except GLib.Error:
                return
            if response != "save":
                return
            try:
                name = validate_profile_name(entry.get_text())
            except ConfigError as exc:
                self._toast(str(exc), timeout=4)
                return
            self._capture_and_save_profile(name)

        dialog.choose(self, None, on_choose)

    def _capture_and_save_profile(self, name: str) -> None:
        monitor = self._require_monitor()
        if monitor is None:
            return
        self._set_loading(True, f"Saving profile {name}...")

        def task():
            captured = monitor.capture_profile(PROFILE_KEYS)
            if not captured:
                raise DdcError("no supported controls could be read")
            dest = save_profile(name, captured, profiles_path(self.config_path))
            return captured, dest

        def done(result, error) -> None:
            self._set_loading(False)
            if error is not None:
                self._toast(f"Save profile failed: {error}", timeout=5)
                return
            captured, _dest = result
            self._rebuild_profiles_group()
            self._toast(f"Saved profile {name!r} ({len(captured)} controls)", timeout=2)

        self.worker.submit(task, done)

    def _apply_profile(self, name: str) -> None:
        monitor = self._require_monitor()
        if monitor is None:
            return
        profiles = all_profiles(self.config, cfg_file=self.config_path)
        entry = profiles.get(name)
        if entry is None:
            self._toast(f"Unknown profile {name!r}", timeout=3)
            return
        _source, values = entry
        self._set_loading(True, f"Applying profile {name}...")

        def task():
            return monitor.apply_profile(values)

        def done(results, error) -> None:
            self._set_loading(False)
            if error is not None:
                self._toast(f"Profile {name}: {error}", timeout=5)
                return
            changed = 0
            for reading, was_changed in results or []:
                self._store_reading(reading)
                if was_changed:
                    changed += 1
            self._toast(f"Applied profile {name!r} ({changed} changed)", timeout=2)

        self.worker.submit(task, done)

    def _delete_profile(self, name: str) -> None:
        try:
            removed = delete_profile(name, profiles_path(self.config_path))
        except ConfigError as exc:
            self._toast(str(exc), timeout=4)
            return
        self._rebuild_profiles_group()
        if removed:
            self._toast(f"Deleted profile {name!r}", timeout=2)

    def _save_to_monitor(self) -> None:
        monitor = self._require_monitor()
        if monitor is None:
            return
        self.save_settings_button.set_sensitive(False)
        self._set_loading(True, "Saving settings to monitor...")

        def task():
            monitor.save_settings()

        def done(_res, error) -> None:
            self._set_loading(False)
            self.save_settings_button.set_sensitive(True)
            if error is not None:
                self._toast(f"Save settings failed: {error}", timeout=5)
                return
            self._toast("Sent Save Settings (opcode 0x0C)", timeout=2)

        self.worker.submit(task, done)

    def _on_auto_sync_toggled(self, row: Adw.SwitchRow, _param) -> None:
        if row.get_active():
            if self._auto_sync_id is None:
                self._auto_sync_id = GLib.timeout_add(AUTO_SYNC_INTERVAL_MS, self._auto_sync_tick)
            self._set_status("Auto-sync enabled (polling every 2 s)")
        elif self._auto_sync_id is not None:
            GLib.source_remove(self._auto_sync_id)
            self._auto_sync_id = None
            if self._latest_info is not None:
                self._set_status_for_info(self._latest_info)

    def _auto_sync_tick(self) -> bool:
        if not self.auto_sync_row.get_active():
            self._auto_sync_id = None
            return False
        if (
            self.monitor is None
            or self._loading_count > 0
            or self._sweep_running
            or self._sync_in_flight
            or self._batch_in_flight
            or self._batcher.has_pending()
        ):
            return True
        self._sync_in_flight = True
        monitor = self.monitor

        def task():
            return monitor.read_many(AUTO_SYNC_KEYS)

        def done(readings, error) -> None:
            self._sync_in_flight = False
            if error is not None or not readings:
                return
            changed_names: list[str] = []
            for reading in readings:
                if reading.code == 0x02:
                    if reading.ok and "new_control" in self.info_rows:
                        self.info_rows["new_control"].set_subtitle(
                            f"{reading.text(color_temp_increment=self.inc)}   [VCP 0x02]"
                        )
                    continue
                if self._batcher.is_dirty(reading.code):
                    continue
                prev = self.readings.get(reading.code)
                if reading.ok and (prev is None or prev.value != reading.value or prev.max_value != reading.max_value):
                    self._store_reading(reading, respect_dirty=True)
                    changed_names.append(f"{reading.name}={reading.text(color_temp_increment=self.inc)}")
            if changed_names:
                self._toast("Synced: " + ", ".join(changed_names), timeout=2)

        self.worker.submit(task, done)
        return True

    # -- explore page ------------------------------------------------------
    @staticmethod
    def _parse_code(text: str) -> int:
        raw = text.strip()
        if not raw:
            raise ValueError("enter a VCP code such as 0xF1")
        try:
            if raw.lower().startswith("0x"):
                code = int(raw, 16)
            elif len(raw) <= 2:
                code = int(raw, 16)
            else:
                code = int(raw, 10)
        except ValueError:
            raise ValueError(f"invalid VCP code {text!r}")
        if not 0 <= code <= 0xFF:
            raise ValueError("VCP code must be 0x00..0xFF")
        return code

    def _on_read_raw(self, probe: bool = False) -> None:
        monitor = self.monitor
        if monitor is None:
            self._toast("Monitor is not connected yet")
            return
        try:
            code = self._parse_code(self.read_code_entry.get_text())
        except ValueError as exc:
            self._toast(str(exc))
            return
        self.explore_result.set_text(f"Reading 0x{code:02X}...")
        self.explore_raw.set_text("")

        def task():
            if probe:
                result = monitor.probe(code)
                return ("probe", result)
            reading = monitor.read(code)
            return ("read", reading)

        def done(payload, error: Exception | None) -> None:
            if error is not None:
                self.explore_result.set_text(f"Error: {error}")
                return
            kind, obj = payload
            if kind == "probe":
                if obj.ok and obj.supported:
                    self.explore_result.set_text(
                        f"VCP 0x{obj.code:02X} ({obj.name}): supported, value {obj.value}, max {obj.max_value} "
                        f"({obj.elapsed_ms:.0f} ms{', declared' if obj.declared else ', undeclared'})"
                    )
                elif obj.ok:
                    self.explore_result.set_text(
                        f"VCP 0x{obj.code:02X} ({obj.name}): unsupported by display "
                        f"({obj.elapsed_ms:.0f} ms)"
                    )
                else:
                    self.explore_result.set_text(
                        f"VCP 0x{obj.code:02X} ({obj.name}): no valid response - {obj.error} "
                        f"({obj.elapsed_ms:.0f} ms)"
                    )
                self.explore_raw.set_text(
                    ("raw: " + " ".join(f"{b:02x}" for b in obj.raw)) if obj.raw else ""
                )
                return
            reading: Reading = obj
            if reading.ok:
                self.explore_result.set_text(
                    f"VCP 0x{reading.code:02X} ({reading.name}): {reading.text(color_temp_increment=self.inc)}   "
                    f"[current={reading.value}, max={reading.max_value}, "
                    f"{'declared' if reading.declared else 'undeclared'}]"
                )
                self.explore_raw.set_text("raw: " + " ".join(f"{b:02x}" for b in reading.raw))
                if reading.code in self.sliders or reading.code in self.combos or reading.code in (0x0C, 0x60, 0xD6):
                    self._store_reading(reading)
            elif reading.error:
                self.explore_result.set_text(
                    f"VCP 0x{reading.code:02X} ({reading.name}): error - {reading.error}"
                )
                self.explore_raw.set_text("")
            else:
                self.explore_result.set_text(
                    f"VCP 0x{reading.code:02X} ({reading.name}): unsupported by display"
                )
                self.explore_raw.set_text("")

        self.worker.submit(task, done)

    def _on_write_raw_clicked(self) -> None:
        monitor = self.monitor
        if monitor is None:
            self._toast("Monitor is not connected yet")
            return
        try:
            code = self._parse_code(self.write_code_entry.get_text())
            raw_value = self.write_value_entry.get_text().strip()
            if not raw_value:
                raise ValueError("enter a value (decimal or 0xNN)")
            try:
                value = int(raw_value, 0)
            except ValueError:
                raise ValueError(f"invalid value {raw_value!r}")
            if not 0 <= value <= 0xFFFF:
                raise ValueError("value must be 0..65535")
        except ValueError as exc:
            self._toast(str(exc))
            return
        spec = FEATURES_BY_CODE.get(code)
        name = spec.name if spec else f"VCP 0x{code:02X}"
        dialog = Adw.AlertDialog(
            heading=f"Write {name} = {value} (0x{value:04X})?",
            body=(
                f"This sends Set VCP 0x{code:02X} = {value} directly, bypassing the safety "
                "checks. A raw write to the wrong control can blank the display, change "
                "the input, or persist in monitor NVRAM.\n\nOnly continue if you know "
                "what this VCP code does."
            ),
        )
        dialog.add_response("cancel", "Cancel")
        dialog.add_response("write", "Write anyway")
        dialog.set_response_appearance("write", Adw.ResponseAppearance.DESTRUCTIVE)
        dialog.set_default_response("cancel")
        dialog.set_close_response("cancel")

        def on_choose(dlg, result) -> None:
            try:
                response = dlg.choose_finish(result)
            except GLib.Error:
                return
            if response == "write":
                self._do_raw_write(code, value)

        dialog.choose(self, None, on_choose)

    def _do_raw_write(self, code: int, value: int) -> None:
        monitor = self.monitor
        if monitor is None:
            return
        self.explore_result.set_text(f"Writing 0x{code:02X} = {value}...")
        self.explore_raw.set_text("")

        def task():
            return monitor.set(code, value, force=True)

        def done(reading: Reading | None, error: Exception | None) -> None:
            if error is not None:
                self.explore_result.set_text(f"Write 0x{code:02X} = {value} failed: {error}")
                self._toast(f"Write failed: {error}", timeout=5)
                self._refresh_on_raw_write(code)
                return
            assert reading is not None
            self.explore_result.set_text(
                f"Wrote VCP 0x{code:02X} = {value}; read back: "
                f"{reading.text(color_temp_increment=self.inc)}"
            )
            self.explore_raw.set_text("raw: " + " ".join(f"{b:02x}" for b in reading.raw))
            self._toast(f"VCP 0x{code:02X} set to {value}", timeout=2)
            self._refresh_on_raw_write(code)

        self.worker.submit(task, done)

    def _refresh_on_raw_write(self, code: int) -> None:
        if code in self.sliders or code in self.combos or code in (0x0C, 0x60, 0xD6):
            self._refresh_codes([code])

    # -- VCP sweep & snapshot diff -----------------------------------------
    def _set_sweep_controls_running(self, running: bool) -> None:
        self._sweep_running = running
        self.sweep_button.set_label("Cancel" if running else "Sweep all (0x00–0xFF)")
        self.sweep_diff_btn.set_sensitive((not running) and self._sweep_baseline is not None)
        self.sweep_save_btn.set_sensitive((not running) and bool(self._sweep_rows))
        self.sweep_export_btn.set_sensitive((not running) and bool(self._sweep_rows))
        self.sweep_import_btn.set_sensitive(not running)
        self.sweep_progress.set_visible(running)
        if running:
            self.sweep_progress.set_fraction(0.0)

    def _on_sweep_clicked(self, *, diff_mode: bool = False) -> None:
        if self._sweep_running:
            self._sweep_cancel.set()
            self.sweep_status.set_text("Cancelling sweep...")
            return
        monitor = self._require_monitor()
        if monitor is None:
            return
        if diff_mode and self._sweep_baseline is None:
            self._toast("Save or import a baseline snapshot first")
            return
        self._sweep_cancel.clear()
        self._set_sweep_controls_running(True)
        label = "Sweeping & diffing" if diff_mode else "Sweeping"
        self.sweep_status.set_text(f"{label} 0x00..0xFF...")

        def task():
            rows: list[dict[str, Any]] = []
            for code in range(0x100):
                if self._sweep_cancel.is_set():
                    return rows, True
                res: ProbeResult = monitor.probe(code, attempts=1)
                rows.append(res.to_dict())
                if code % 8 == 7 or code == 0xFF:
                    frac = (code + 1) / 256.0
                    GLib.idle_add(self._update_sweep_progress, frac, code + 1)
            return rows, False

        def done(payload, error) -> None:
            if error is not None:
                self._set_sweep_controls_running(False)
                self.sweep_status.set_text(f"Sweep failed: {error}")
                self._toast(f"Sweep failed: {error}", timeout=5)
                return
            rows, cancelled = payload
            self._sweep_rows = rows
            if diff_mode and self._sweep_baseline is not None and not cancelled:
                self._sweep_diffs = diff_probe_results(self._sweep_baseline, rows)
                self._render_sweep_list(diff_only=True)
                self.sweep_status.set_text(
                    f"Diff vs {self._sweep_baseline_label or 'baseline'}: {len(self._sweep_diffs)} change(s)"
                )
            else:
                self._sweep_diffs = []
                self._render_sweep_list(diff_only=False)
                supported = sum(1 for r in rows if r["ok"] and r["supported"])
                unsupported = sum(1 for r in rows if r["ok"] and not r["supported"])
                errors = sum(1 for r in rows if not r["ok"])
                prefix = f"Cancelled at {len(rows)}/256 — " if cancelled else ""
                self.sweep_status.set_text(
                    f"{prefix}{supported} supported, {unsupported} unsupported, {errors} error(s)"
                )
            self._set_sweep_controls_running(False)

        self.worker.submit(task, done)

    def _update_sweep_progress(self, fraction: float, count: int) -> bool:
        if self._sweep_running:
            self.sweep_progress.set_fraction(fraction)
            self.sweep_status.set_text(f"Probed {count} / 256 VCP codes...")
        return False

    def _on_pin_baseline(self) -> None:
        if not self._sweep_rows:
            return
        self._sweep_baseline = list(self._sweep_rows)
        self._sweep_baseline_label = time.strftime("%H:%M:%S")
        self.sweep_diff_btn.set_sensitive(True)
        self._toast(f"Pinned baseline snapshot ({self._sweep_baseline_label})", timeout=2)
        self.sweep_status.set_text(
            f"Baseline pinned at {self._sweep_baseline_label}. Press a monitor button, then click Sweep & diff."
        )

    def _on_export_snapshot(self) -> None:
        if not self._sweep_rows:
            return
        dlg = Gtk.FileDialog(title="Export VCP sweep snapshot")
        dlg.set_initial_name(f"rikosd-sweep-{time.strftime('%Y%m%d-%H%M%S')}.json")

        def on_done(dialog, result) -> None:
            try:
                gfile = dialog.save_finish(result)
            except GLib.Error:
                return
            path_str = gfile.get_path()
            if not path_str:
                return
            payload = {
                "saved_at": time.strftime("%Y-%m-%dT%H:%M:%S%z"),
                "connection": self.monitor.connection_label() if self.monitor else "unknown",
                "results": self._sweep_rows,
            }
            try:
                Path(path_str).write_text(json.dumps(payload, indent=2) + "\n", encoding="utf-8")
                self._toast(f"Exported {Path(path_str).name}", timeout=2)
            except OSError as exc:
                self._toast(f"Export failed: {exc}", timeout=5)

        dlg.save(self, None, on_done)

    def _on_import_snapshot(self) -> None:
        dlg = Gtk.FileDialog(title="Import VCP baseline snapshot")

        def on_done(dialog, result) -> None:
            try:
                gfile = dialog.open_finish(result)
            except GLib.Error:
                return
            path_str = gfile.get_path()
            if not path_str:
                return
            try:
                raw = json.loads(Path(path_str).read_text(encoding="utf-8"))
            except (OSError, ValueError) as exc:
                self._toast(f"Import failed: {exc}", timeout=5)
                return
            rows = raw if isinstance(raw, list) else raw.get("results") if isinstance(raw, dict) else None
            if not isinstance(rows, list):
                self._toast("Invalid snapshot JSON format", timeout=4)
                return
            self._sweep_baseline = [r for r in rows if isinstance(r, dict) and r.get("code")]
            self._sweep_baseline_label = Path(path_str).name
            self.sweep_diff_btn.set_sensitive(bool(self._sweep_baseline))
            self.sweep_status.set_text(
                f"Loaded baseline {self._sweep_baseline_label} ({len(self._sweep_baseline)} codes)."
            )
            self._toast(f"Loaded baseline {self._sweep_baseline_label}", timeout=2)

        dlg.open(self, None, on_done)

    def _render_sweep_list(self, *, diff_only: bool | None = None) -> None:
        for w in self._sweep_row_widgets:
            self.sweep_list.remove(w)
        self._sweep_row_widgets.clear()
        if diff_only is None:
            diff_only = bool(self._sweep_diffs)
        if diff_only:
            if not self._sweep_diffs:
                row = Adw.ActionRow(title="No differences found", subtitle="All probed VCP codes matched the baseline.")
                self.sweep_list.append(row)
                self._sweep_row_widgets.append(row)
                return
            for diff in self._sweep_diffs:
                old = diff["old"]
                new = diff["new"]
                if diff["change"] == "added":
                    sub = f"added -> {new['state']} ({new['value']} / {new['max']})"
                elif diff["change"] == "removed":
                    sub = f"removed ({old['state']} {old['value']} / {old['max']})"
                elif old["state"] != new["state"]:
                    sub = f"{old['state']} -> {new['state']} ({new['value']} / {new['max']})"
                else:
                    sub = f"{old['value']} / {old['max']} -> {new['value']} / {new['max']}"
                row = Adw.ActionRow(
                    title=GLib.markup_escape_text(f"{diff['code']}  {diff['name']}"),
                    subtitle=GLib.markup_escape_text(sub),
                )
                row.set_activatable(True)
                row._rikosd_code = diff["code"]  # type: ignore[attr-defined]
                self.sweep_list.append(row)
                self._sweep_row_widgets.append(row)
            return
        rows = filter_sweep_rows(
            self._sweep_rows,
            show_unsupported=self.sweep_show_unsupported.get_active(),
        )
        for item in rows:
            flags = []
            if not item.get("ok"):
                flags.append("error")
                sub = item.get("error") or "no valid response"
            elif item.get("supported"):
                if not item.get("declared"):
                    flags.append("undeclared")
                sub = f"value {item['value']} / {item['max']}"
                if item.get("raw"):
                    sub += f"  ·  {item['raw']}"
            else:
                flags.append("unsupported")
                sub = item.get("raw") or "unsupported"
            badge = f"  [{', '.join(flags)}]" if flags else ""
            row = Adw.ActionRow(
                title=GLib.markup_escape_text(f"{item['code']}  {item['name']}{badge}"),
                subtitle=GLib.markup_escape_text(sub),
            )
            row.set_activatable(True)
            row._rikosd_code = item["code"]  # type: ignore[attr-defined]
            self.sweep_list.append(row)
            self._sweep_row_widgets.append(row)

    def _on_sweep_row_activated(self, _listbox, row) -> None:
        code = getattr(row, "_rikosd_code", None)
        if code:
            self.read_code_entry.set_text(code)
            self.write_code_entry.set_text(code)
            self._toast(f"Selected {code} in Raw Read/Write", timeout=1)

    # -- OSD preview -------------------------------------------------------
    def _osd_preview_current(self) -> None:
        # Pick a sensible feature for the header button based on visible page.
        name = self.stack.get_visible_child_name()
        code = {"color": 0x14, "explore": 0x87}.get(name or "", 0x10)
        self._osd_preview_code(code)

    def _osd_preview_code(self, code: int) -> None:
        monitor = self.monitor
        spec = FEATURES_BY_CODE.get(code)
        if spec is None:
            return
        reading = self.readings.get(code)
        if reading is not None and reading.ok:
            fraction = reading.fraction()
            text = reading.text(color_temp_increment=self.inc)
        else:
            samples = {0x10: ("95%", 0.95), 0x12: ("100%", 1.0), 0x62: ("14%", 0.14), 0x87: ("2 / 4", 0.5), 0x14: ("User 1", None)}
            text, fraction = samples.get(code, ("", None))
        kwargs: dict[str, Any] = {
            "title": spec.name,
            "value_text": text,
            "fraction": fraction,
            "icon": spec.icon,
            "accent": self.accent,
            "autostart": True,
        }
        if monitor is not None and not monitor.mock:
            kwargs["autostart"] = True

        def task():
            return show_osd(**kwargs)

        def done(reply: dict[str, Any] | None, error: Exception | None) -> None:
            if error is not None:
                self._toast(f"OSD failed: {error}", timeout=4)
            elif not (reply or {}).get("ok"):
                self._toast(f"OSD failed: {(reply or {}).get('error', 'unknown error')}", timeout=4)

        self.worker.submit(task, done)

    def _cycle_osd(self) -> None:
        if self._osd_cycle_id is not None:
            GLib.source_remove(self._osd_cycle_id)
            self._osd_cycle_id = None
        self._osd_cycle_index = 0
        self._osd_cycle_step()

    def _osd_cycle_step(self) -> bool:
        cards = OSD_SAMPLES
        if self._osd_cycle_index >= len(cards):
            self._osd_cycle_id = None
            return False
        title, text, fraction, icon = cards[self._osd_cycle_index]
        self._osd_cycle_index += 1

        def task():
            return show_osd(
                title=title,
                value_text=text,
                fraction=fraction,
                icon=icon,
                accent=self.accent,
                timeout_ms=950,
                autostart=True,
            )

        def done(reply, error) -> None:
            if error is not None or not (reply or {}).get("ok"):
                msg = str(error) if error is not None else (reply or {}).get("error", "unknown error")
                self._toast(f"OSD failed: {msg}", timeout=4)
                if self._osd_cycle_id is not None:
                    GLib.source_remove(self._osd_cycle_id)
                    self._osd_cycle_id = None

        self.worker.submit(task, done)
        if self._osd_cycle_index < len(cards):
            self._osd_cycle_id = GLib.timeout_add(1150, self._osd_cycle_step)
        else:
            self._osd_cycle_id = None
        return False

    # -- shutdown ----------------------------------------------------------
    def _on_close(self, *_args) -> bool:
        self._sweep_cancel.set()
        if getattr(self, "_firmware_page", None) is not None:
            self._firmware_page.shutdown()
        if self._batch_timer_id is not None:
            try:
                GLib.source_remove(self._batch_timer_id)
            except Exception:
                pass
            self._batch_timer_id = None
        if self._auto_sync_id is not None:
            try:
                GLib.source_remove(self._auto_sync_id)
            except Exception:
                pass
            self._auto_sync_id = None
        if self._osd_cycle_id is not None:
            try:
                GLib.source_remove(self._osd_cycle_id)
            except Exception:
                pass
            self._osd_cycle_id = None

        pending_close = self._batcher.take_batch()
        monitor = self.monitor

        def task():
            if monitor is not None:
                if pending_close:
                    try:
                        monitor.apply_profile({c: v for c, v, _ver in pending_close})
                    except Exception:
                        pass
                monitor.close()

        self.worker.submit(task)
        return False


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------


def run(
    *,
    bus: int | None = None,
    mock: bool = False,
    debug: bool | None = None,
    config: dict[str, Any] | None = None,
    config_path: str | None = None,
) -> int:
    if os.environ.get("RIKOSD_GUI_X11"):
        os.environ.setdefault("GDK_BACKEND", "x11")
    try:
        Adw.init()
    except Exception:
        pass
    cfg = config if config is not None else load_config(config_path)
    app = Adw.Application(application_id=APP_ID, flags=Gio.ApplicationFlags.NON_UNIQUE)

    def on_activate(application: Adw.Application) -> None:
        win = RikosdWindow(
            application,
            bus=bus,
            mock=mock,
            debug=debug,
            config=cfg,
            config_path=config_path,
        )
        win.present()

    app.connect("activate", on_activate)
    try:
        return int(app.run([sys.argv[0]]))
    except KeyboardInterrupt:
        return 130
