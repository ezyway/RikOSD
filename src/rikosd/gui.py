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

import os
import queue
import sys
import threading
import traceback
from dataclasses import dataclass
from typing import Any, Callable

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, Gio, GLib, Gtk  # noqa: E402

from . import APP_ID, APP_NAME, __version__  # noqa: E402
from .config import load_config  # noqa: E402
from .errors import DdcError  # noqa: E402
from .features import (  # noqa: E402
    FEATURES_BY_CODE,
    FEATURES_BY_KEY,
    FeatureSpec,
    parse_feature_token,
)
from .ipc import show_osd  # noqa: E402
from .monitor import CONTROL_KEYS, Monitor, Reading  # noqa: E402

SLIDER_CODES = (0x10, 0x12, 0x87, 0x62, 0x16, 0x18, 0x1A, 0x6C, 0x6E, 0x70)
COMBO_CODES = (0x14, 0xCC)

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


class SliderRow(Gtk.ListBoxRow):
    """A preferences row with title/subtitle, live value and a Gtk.Scale."""

    def __init__(
        self,
        spec: FeatureSpec,
        *,
        icon_name: str,
        on_change: Callable[[int, int], None],
        debounce_ms: int = 180,
    ) -> None:
        super().__init__()
        self.spec = spec
        self.on_change = on_change
        self.debounce_ms = debounce_ms
        self._loading = False
        self._available = False
        self._debounce_id: int | None = None
        self._max = 100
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
        self.scale.set_increments(1, 5)
        self.scale.set_sensitive(False)
        self.scale.connect("value-changed", self._on_scale_changed)

        box.append(top)
        box.append(self.scale)
        self.set_child(box)

    def _on_scale_changed(self, _scale) -> None:
        if self._loading or not self._available:
            return
        value = int(round(self.scale.get_value()))
        self.value_label.set_text(format_control_value(self.spec, value, self._max))
        self._queue_commit()

    def _queue_commit(self) -> None:
        if self._debounce_id is not None:
            GLib.source_remove(self._debounce_id)
        self._debounce_id = GLib.timeout_add(self.debounce_ms, self._fire_commit)

    def _fire_commit(self) -> bool:
        self._debounce_id = None
        if self._available:
            self.on_change(self.spec.code, int(round(self.scale.get_value())))
        return False

    def set_reading(self, reading: Reading) -> None:
        self._loading = True
        try:
            if reading.ok:
                self._available = True
                max_value = reading.max_value if reading.max_value > 0 else 100
                if max_value != self._max:
                    self._max = max_value
                    self.scale.set_range(0, max_value)
                value = max(0, min(reading.value, max_value))
                self.scale.set_sensitive(True)
                self.scale.set_value(value)
                self.value_label.set_text(format_control_value(self.spec, int(round(self.scale.get_value())), self._max))
                self.value_label.remove_css_class("dim-label")
            else:
                self._available = False
                self.scale.set_sensitive(False)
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
        self.set_default_size(980, 760)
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
        page.add(settings)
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

        buttons = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=8)
        buttons.set_margin_top(10)
        buttons.set_margin_bottom(10)
        buttons.set_margin_start(12)
        buttons.set_margin_end(12)
        neutral = Gtk.Button(label="Neutral RGB")
        neutral.set_tooltip_text("Set RGB gain to 50 and RGB black level to 80")
        neutral.add_css_class("pill")
        neutral.connect("clicked", lambda *_: self._reset_neutral_rgb())
        buttons.append(neutral)
        for label, value in (("sRGB", 0x01), ("6500 K", 0x05), ("User 1", 0x0B)):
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
                ("osd_control", "OSD / button control"),
            ],
            "Values reported by the Realtek scaler over DDC/CI (VCP reads).",
        )
        group(
            "MCCS capabilities",
            [
                ("caps_model", "Model / protocol"),
                ("caps_mccs", "MCCS version"),
                ("caps_cmds", "Commands"),
                ("caps_vcp_count", "Declared VCP codes"),
                ("caps_vcp_list", "VCP list"),
                ("caps_raw", "Capabilities string"),
            ],
            "Read from the display; cached locally for 7 days (rikosd caps refreshes).",
        )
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
            return opened, caps, readings, info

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
        opened, _caps, readings, info = result
        self.banner.set_revealed(False)
        self.inc = info.get("color_temp_increment", 100)
        self._update_info_page(info)
        for reading in readings:
            self._store_reading(reading)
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
    def _store_reading(self, reading: Reading) -> None:
        self.readings[reading.code] = reading
        code = reading.code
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

        facts: dict[str, Reading] = info.get("facts", {})
        labels = {
            "controller": "Controller",
            "firmware": "Firmware level",
            "vcp_version": "VCP version",
            "panel_type": "Panel type",
            "subpixel_layout": "Sub-pixel layout",
            "h_freq": "Horizontal frequency",
            "v_freq": "Vertical frequency",
            "color_temp": "Color temperature",
            "osd_control": "OSD / button control",
        }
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
            rows[row_key].set_subtitle(f"{text}   [VCP 0x{reading.code:02X}]" if reading else text)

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

    # -- writes ------------------------------------------------------------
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
        spec = FEATURES_BY_CODE.get(code)
        name = spec.name if spec else f"VCP 0x{code:02X}"

        def task():
            reading = monitor.set(code, value, force=force)
            return reading

        def done(reading: Reading | None, error: Exception | None) -> None:
            if error is not None:
                self._toast(f"{name}: {error}", timeout=5)
                self._refresh_codes([code])
                return
            assert reading is not None
            self._store_reading(reading)
            text = reading.text(color_temp_increment=self.inc)
            if announce or verbose:
                self._toast(f"{name}: {text}", timeout=2)
            if refresh_after or code == 0x14:
                self._refresh_codes([0x0C, 0x16, 0x18, 0x1A, 0x6C, 0x6E, 0x70])
            if code == 0xCC:
                self._refresh_codes([0xCC])

        self.worker.submit(task, done)

    def _reset_neutral_rgb(self) -> None:
        monitor = self.monitor
        if monitor is None:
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

        def task():
            results = []
            for code, value in plan:
                results.append(monitor.set(code, value))
            return results

        def done(results: list[Reading] | None, error: Exception | None) -> None:
            if error is not None:
                self._toast(f"Neutral RGB failed: {error}", timeout=5)
            else:
                for reading in results or []:
                    self._store_reading(reading)
                self._toast("RGB gain set to 50 and black level to 80", timeout=2)

        self.worker.submit(task, done)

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
                    self._store_reading(reading)
                elif 0x6C <= reading.code <= 0x70 or reading.code in (0x16, 0x18, 0x1A):
                    self._store_reading(reading)

        self.worker.submit(task, done)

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
        if self._osd_cycle_id is not None:
            try:
                GLib.source_remove(self._osd_cycle_id)
            except Exception:
                pass
            self._osd_cycle_id = None

        def task():
            if self.monitor is not None:
                self.monitor.close()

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
