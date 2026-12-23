"""GTK4 / libadwaita Firmware Lab & Boot Animation Studio page for RikOSD (EXPERIMENTAL).

Guided 4-step workflow:
  1. Hardware & Backup      - detect/verify 512 KiB backup, Probe ISP, Inspect, Double-Read
  2. Boot Animation Studio  - live animated preview, style/theme/text editor, GIF import/export, Flash
  3. Firmware Patches       - toggle verified manifest.json features, dry-run, flash
  4. Restore & Activity Log - flash/revert any sectors/ folder, live console output
"""

from __future__ import annotations

import shutil
from pathlib import Path
from typing import Any

import gi

gi.require_version("Gtk", "4.0")
gi.require_version("Adw", "1")
gi.require_version("Gdk", "4.0")

from gi.repository import Adw, Gdk, GLib, Gtk  # noqa: E402

from . import bootanim, firmware  # noqa: E402


def _make_swatch_hex(rgb: tuple[int, int, int]) -> str:
    return f"#{rgb[0]:02X}{rgb[1]:02X}{rgb[2]:02X}"


class FirmwarePage:
    """Encapsulates the Firmware Lab & Boot Animation Studio tab."""

    def __init__(self, win: Any) -> None:
        self.win = win
        self.widget = Gtk.Box(orientation=Gtk.Orientation.VERTICAL)

        self._backup_path: Path | None = firmware.find_default_backup()
        self._current_build: bootanim.BootAnimBuild | None = None
        self._anim_timer_id: int | None = None
        self._anim_index = 0
        self._anim_playing = True
        self._feature_checks: dict[str, Gtk.Switch] = {}
        self._last_sectors_dir: Path | None = None
        self._import_path: str = ""

        self._build()
        GLib.idle_add(self._auto_init)

    # ------------------------------------------------------------------
    # Construction
    # ------------------------------------------------------------------

    def _build(self) -> None:
        banner = Adw.Banner(
            title=(
                "EXPERIMENTAL firmware tools: writing flash can damage or brick the monitor. "
                "Keep a verified 512 KiB backup; all writes are dry-run by default."
            )
        )
        banner.set_revealed(True)
        self.widget.append(banner)

        page = Adw.PreferencesPage()
        page.set_title("Firmware")
        page.set_icon_name("applications-engineering-symbolic")

        # ── Step 1: Hardware & Backup ──────────────────────────────────
        g1 = Adw.PreferencesGroup()
        g1.set_title("1 · Hardware &amp; Backup")
        g1.set_description(
            "Verify your local 512 KiB backup and ISP connection before making changes. "
            "All backups and build outputs stay outside git in ~/rikosd-dumps/."
        )

        self._backup_row = Adw.ActionRow(title="Local backup", subtitle="Searching ~/rikosd-dumps/…")
        self._backup_row.set_use_markup(False)
        self._backup_row.set_subtitle_selectable(True)
        btn_pick_bak = Gtk.Button(label="Choose…")
        btn_pick_bak.set_valign(Gtk.Align.CENTER)
        btn_pick_bak.connect("clicked", self._on_pick_backup)
        self._backup_row.add_suffix(btn_pick_bak)
        g1.add(self._backup_row)

        self._isp_row = Adw.ActionRow(title="ISP Status (0x4A)", subtitle="Not probed yet — click Probe ISP")
        self._isp_row.set_use_markup(False)
        self._isp_row.set_subtitle_selectable(True)
        btn_box1 = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        btn_box1.set_valign(Gtk.Align.CENTER)
        btn_probe = Gtk.Button(label="Probe ISP")
        btn_probe.connect("clicked", self._on_probe_isp)
        btn_inspect = Gtk.Button(label="Inspect Dump")
        btn_inspect.connect("clicked", self._on_inspect_dump)
        btn_dump = Gtk.Button(label="New Backup…")
        btn_dump.connect("clicked", self._on_new_backup)
        btn_box1.append(btn_probe)
        btn_box1.append(btn_inspect)
        btn_box1.append(btn_dump)
        self._isp_row.add_suffix(btn_box1)
        g1.add(self._isp_row)

        page.add(g1)

        # ── Step 2: Boot Animation Studio ──────────────────────────────
        g2 = Adw.PreferencesGroup()
        g2.set_title("2 · Boot Animation Studio")
        g2.set_description(
            "Design, preview, and flash a 24×7 (288×126 px) full-color boot animation "
            "into Bank 5 (0x5B000–0x5FFFF). Stock OSD stays completely untouched."
        )

        # Live preview card
        prev_row = Adw.PreferencesRow()
        prev_row.set_activatable(False)
        prev_box = Gtk.Box(orientation=Gtk.Orientation.VERTICAL, spacing=8)
        prev_box.set_margin_top(12)
        prev_box.set_margin_bottom(12)
        prev_box.set_margin_start(12)
        prev_box.set_margin_end(12)

        self._preview_pic = Gtk.Picture()
        self._preview_pic.set_can_shrink(True)
        self._preview_pic.set_content_fit(Gtk.ContentFit.CONTAIN)
        self._preview_pic.set_size_request(-1, 220)
        self._preview_pic.add_css_class("card")
        prev_box.append(self._preview_pic)

        budget_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=10)
        self._budget_bar = Gtk.LevelBar()
        self._budget_bar.set_min_value(0.0)
        self._budget_bar.set_max_value(1.0)
        self._budget_bar.set_hexpand(True)
        self._budget_bar.set_valign(Gtk.Align.CENTER)
        self._budget_lbl = Gtk.Label(label="Budget: not built yet")
        self._budget_lbl.add_css_class("caption")
        self._budget_lbl.add_css_class("dim-label")
        self._btn_play = Gtk.ToggleButton(label="Pause")
        self._btn_play.set_active(True)
        self._btn_play.connect("toggled", self._on_toggle_play)
        budget_box.append(self._budget_bar)
        budget_box.append(self._budget_lbl)
        budget_box.append(self._btn_play)
        prev_box.append(budget_box)

        prev_row.set_child(prev_box)
        g2.add(prev_row)

        # Style & Theme selectors
        self._style_keys = list(bootanim.STYLES.keys())
        self._style_row = Adw.ComboRow(title="Animation style")
        self._style_row.set_model(Gtk.StringList.new([bootanim.STYLES[k] for k in self._style_keys]))
        self._style_row.connect("notify::selected", self._on_style_changed)
        g2.add(self._style_row)

        self._import_row = Adw.ActionRow(title="Custom GIF / PNG source", subtitle="No file selected")
        self._import_row.set_use_markup(False)
        self._import_row.set_visible(False)
        btn_import = Gtk.Button(label="Import…")
        btn_import.set_valign(Gtk.Align.CENTER)
        btn_import.connect("clicked", self._on_pick_import)
        self._import_row.add_suffix(btn_import)
        g2.add(self._import_row)

        self._theme_keys = list(bootanim.THEMES.keys())
        self._theme_row = Adw.ComboRow(title="Color theme")
        self._theme_row.set_model(
            Gtk.StringList.new([str(bootanim.THEMES[k]["label"]) for k in self._theme_keys])
        )
        self._theme_row.connect("notify::selected", lambda *_: self._refresh_swatches())
        self._swatch_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=4)
        self._swatch_box.set_valign(Gtk.Align.CENTER)
        self._theme_row.add_suffix(self._swatch_box)
        g2.add(self._theme_row)
        self._refresh_swatches()

        self._sync_pal_row = Adw.SwitchRow(
            title="Sync theme to stock OSD palette",
            subtitle="Also updates Bank 5 palette (0x54000) so menus match the boot animation",
        )
        self._sync_pal_row.set_active(True)
        g2.add(self._sync_pal_row)

        # Editable text fields
        self._entry_title = Adw.EntryRow(title="Title")
        self._entry_title.set_text('RikHack 15.6"')
        g2.add(self._entry_title)

        self._entry_badge1 = Adw.EntryRow(title="Badge 1 / Line A")
        self._entry_badge1.set_text(">HACK")
        g2.add(self._entry_badge1)

        self._entry_badge2 = Adw.EntryRow(title="Badge 2 / Line B")
        self._entry_badge2.set_text("RTK::0x1920")
        g2.add(self._entry_badge2)

        self._entry_status = Adw.EntryRow(title="Status / Tagline")
        self._entry_status.set_text("hack the planet")
        g2.add(self._entry_status)

        self._hold_row = Adw.SpinRow.new_with_range(200, 8000, 100)
        self._hold_row.set_title("Final hold (ms)")
        self._hold_row.set_value(1700)
        g2.add(self._hold_row)

        # Action bar row
        act_row = Adw.ActionRow(title="Actions", subtitle="Preview updates locally; flashing always verifies read-back")
        act_row.set_use_markup(False)
        act_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        act_box.set_valign(Gtk.Align.CENTER)

        btn_gen = Gtk.Button(label="Preview")
        btn_gen.connect("clicked", self._on_generate_preview)
        btn_gif = Gtk.Button(label="Export GIF")
        btn_gif.connect("clicked", self._on_export_gif)
        btn_dry = Gtk.Button(label="Dry-Run")
        btn_dry.connect("clicked", lambda *_: self._on_flash_bootanim(dry_run=True))
        btn_flash = Gtk.Button(label="Flash Animation…")
        btn_flash.add_css_class("suggested-action")
        btn_flash.connect("clicked", lambda *_: self._on_flash_bootanim(dry_run=False))

        act_box.append(btn_gen)
        act_box.append(btn_gif)
        act_box.append(btn_dry)
        act_box.append(btn_flash)
        act_row.add_suffix(act_box)
        g2.add(act_row)

        page.add(g2)

        # ── Step 3: Verified Firmware Patches ──────────────────────────
        g3 = Adw.PreferencesGroup()
        g3.set_title("3 · Firmware Patches (manifest.json)")
        g3.set_description(
            "Toggle delta-only patches verified against your local backup SHA-256."
        )

        try:
            manifest = firmware.load_manifest()
            for feat in manifest.get("features", []):
                fid = feat["id"]
                row = Adw.ActionRow(
                    title=fid,
                    subtitle=GLib.markup_escape_text(str(feat.get("description", ""))),
                )
                row.set_use_markup(False)
                row.set_subtitle_lines(2)
                sw = Gtk.Switch()
                sw.set_valign(Gtk.Align.CENTER)
                sw.set_active(bool(feat.get("default", False)))
                row.add_suffix(sw)
                self._feature_checks[fid] = sw
                g3.add(row)
        except Exception as exc:
            err_row = Adw.ActionRow(title="Could not load manifest.json", subtitle=str(exc))
            err_row.set_use_markup(False)
            g3.add(err_row)

        p_act = Adw.ActionRow(title="Patch actions", subtitle="Builds sectors outside git in ~/rikosd-dumps/gui-manifest-build/")
        p_act.set_use_markup(False)
        p_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        p_box.set_valign(Gtk.Align.CENTER)
        btn_pcheck = Gtk.Button(label="Check Backup")
        btn_pcheck.connect("clicked", self._on_check_manifest)
        btn_pdry = Gtk.Button(label="Build & Dry-Run")
        btn_pdry.connect("clicked", lambda *_: self._on_flash_manifest(dry_run=True))
        btn_pflash = Gtk.Button(label="Flash Selected…")
        btn_pflash.add_css_class("destructive-action")
        btn_pflash.connect("clicked", lambda *_: self._on_flash_manifest(dry_run=False))
        p_box.append(btn_pcheck)
        p_box.append(btn_pdry)
        p_box.append(btn_pflash)
        p_act.add_suffix(p_box)
        g3.add(p_act)

        page.add(g3)

        # ── Step 4: Restore / Revert & Activity Log ────────────────────
        g4 = Adw.PreferencesGroup()
        g4.set_title("4 · Restore, Revert &amp; Activity Log")
        g4.set_description("Flash or revert any saved sectors/ folder (e.g. restore-stock-osd/sectors).")

        self._restore_row = Adw.ActionRow(title="Sectors folder", subtitle="None selected")
        self._restore_row.set_use_markup(False)
        self._restore_row.set_subtitle_selectable(True)
        r_box = Gtk.Box(orientation=Gtk.Orientation.HORIZONTAL, spacing=6)
        r_box.set_valign(Gtk.Align.CENTER)
        btn_rpick = Gtk.Button(label="Choose…")
        btn_rpick.connect("clicked", self._on_pick_sectors_dir)
        btn_rdry = Gtk.Button(label="Dry-Run")
        btn_rdry.connect("clicked", lambda *_: self._on_flash_custom_dir(dry_run=True, revert=False))
        btn_rrev = Gtk.Button(label="Revert…")
        btn_rrev.add_css_class("destructive-action")
        btn_rrev.connect("clicked", lambda *_: self._on_flash_custom_dir(dry_run=False, revert=True))
        r_box.append(btn_rpick)
        r_box.append(btn_rdry)
        r_box.append(btn_rrev)
        self._restore_row.add_suffix(r_box)
        g4.add(self._restore_row)

        log_row = Adw.PreferencesRow()
        log_row.set_activatable(False)
        scroll = Gtk.ScrolledWindow()
        scroll.set_min_content_height(150)
        scroll.set_max_content_height(260)
        self._log_view = Gtk.TextView()
        self._log_view.set_editable(False)
        self._log_view.set_monospace(True)
        self._log_view.set_wrap_mode(Gtk.WrapMode.WORD_CHAR)
        self._log_view.set_margin_top(6)
        self._log_view.set_margin_bottom(6)
        self._log_view.set_margin_start(8)
        self._log_view.set_margin_end(8)
        self._log_buf = self._log_view.get_buffer()
        scroll.set_child(self._log_view)
        log_row.set_child(scroll)
        g4.add(log_row)

        page.add(g4)
        self.widget.append(page)

    # ------------------------------------------------------------------
    # Helpers
    # ------------------------------------------------------------------

    def _log(self, line: str) -> None:
        def _append() -> bool:
            end = self._log_buf.get_end_iter()
            self._log_buf.insert(end, line + "\n")
            mark = self._log_buf.create_mark(None, self._log_buf.get_end_iter(), False)
            self._log_view.scroll_mark_onscreen(mark)
            return False

        GLib.idle_add(_append)

    def _toast(self, msg: str) -> None:
        if hasattr(self.win, "_toast"):
            self.win._toast(msg)
        else:
            self._log(msg)

    def _bus_num(self) -> int:
        if self.win.bus is not None:
            return int(self.win.bus)
        if self.win.monitor is not None and getattr(self.win.monitor, "bus", None) is not None:
            return int(self.win.monitor.bus)
        return 9

    def _auto_init(self) -> bool:
        if self._backup_path:
            self._verify_backup_async(self._backup_path)
        else:
            self._backup_row.set_subtitle("No 512 KiB backup found — choose one or click New Backup…")
        if bootanim.has_pillow():
            self._on_generate_preview()
        else:
            self._budget_lbl.set_text("Install Pillow to enable Boot Animation Studio")
            self._log("Tip: pip install Pillow  (or sudo apt install python3-pil)")
        return False

    def _refresh_swatches(self) -> None:
        while (child := self._swatch_box.get_first_child()) is not None:
            self._swatch_box.remove(child)
        idx = self._theme_row.get_selected()
        if idx < 0 or idx >= len(self._theme_keys):
            return
        colors = bootanim.THEMES[self._theme_keys[idx]]["colors"]
        for ci in (0, 6, 4, 5, 2, 1):
            dot = Gtk.Label(label="●")
            dot.set_markup(f'<span foreground="{_make_swatch_hex(colors[ci])}">●</span>')
            self._swatch_box.append(dot)

    def _on_style_changed(self, *_args) -> None:
        idx = self._style_row.get_selected()
        is_gif = idx >= 0 and self._style_keys[idx] == "custom_gif"
        self._import_row.set_visible(is_gif)

    def _current_config(self) -> bootanim.BootAnimConfig:
        s_idx = max(0, self._style_row.get_selected())
        t_idx = max(0, self._theme_row.get_selected())
        return bootanim.BootAnimConfig(
            style=self._style_keys[s_idx],
            theme=self._theme_keys[t_idx],
            title=self._entry_title.get_text(),
            badge1=self._entry_badge1.get_text(),
            badge2=self._entry_badge2.get_text(),
            status=self._entry_status.get_text(),
            hold_ms=int(self._hold_row.get_value()),
            import_path=self._import_path,
            sync_osd_palette=self._sync_pal_row.get_active(),
        )

    def _stop_anim(self) -> None:
        if self._anim_timer_id is not None:
            try:
                GLib.source_remove(self._anim_timer_id)
            except Exception:
                pass
            self._anim_timer_id = None

    def _start_anim(self) -> None:
        self._stop_anim()
        if not self._current_build or not self._current_build.preview_frames_png:
            return
        self._anim_index = 0
        self._show_anim_frame()

    def _show_anim_frame(self) -> bool:
        b = self._current_build
        if not b or not b.preview_frames_png:
            self._anim_timer_id = None
            return False
        idx = self._anim_index % len(b.preview_frames_png)
        data = b.preview_frames_png[idx]
        try:
            tex = Gdk.Texture.new_from_bytes(GLib.Bytes.new(data))
            self._preview_pic.set_paintable(tex)
        except Exception as exc:
            self._log(f"Preview render error: {exc}")
            self._anim_timer_id = None
            return False
        delay = max(60, int(b.preview_delays_ms[idx]))
        self._anim_index = (idx + 1) % len(b.preview_frames_png)
        if self._anim_playing and len(b.preview_frames_png) > 1:
            self._anim_timer_id = GLib.timeout_add(delay, self._show_anim_frame)
        else:
            self._anim_timer_id = None
        return False

    def _on_toggle_play(self, btn: Gtk.ToggleButton) -> None:
        self._anim_playing = btn.get_active()
        btn.set_label("Pause" if self._anim_playing else "Play")
        if self._anim_playing:
            self._start_anim()
        else:
            self._stop_anim()

    def _confirm_flash(self, title: str, body: str, on_confirm) -> None:
        dlg = Adw.AlertDialog(heading=title, body=body)
        dlg.add_response("cancel", "Cancel")
        dlg.add_response("flash", "Flash Now")
        dlg.set_response_appearance("flash", Adw.ResponseAppearance.DESTRUCTIVE)
        dlg.set_default_response("cancel")
        dlg.set_close_response("cancel")

        def _on_resp(_d, resp: str) -> None:
            if resp == "flash":
                on_confirm()

        dlg.connect("response", _on_resp)
        dlg.present(self.win)

    # ------------------------------------------------------------------
    # Step 1 handlers
    # ------------------------------------------------------------------

    def _on_pick_backup(self, *_args) -> None:
        dlg = Gtk.FileDialog(title="Select 512 KiB Firmware Backup")

        def _done(d, res):
            try:
                f = d.open_finish(res)
                path = Path(f.get_path())
                self._backup_path = path
                self._verify_backup_async(path)
            except Exception:
                pass

        dlg.open(self.win, None, _done)

    def _verify_backup_async(self, path: Path) -> None:
        def task():
            return firmware.verify_backup(path)

        def done(res, err):
            if err:
                self._backup_row.set_subtitle(f"Error: {err}")
                return
            ok = res["valid_size"] and res["not_blank"]
            tag = "OK" if ok else "INVALID"
            self._backup_row.set_subtitle(
                f"[{tag}] {res['path']} · {res['size']//1024} KiB · sha256={res['sha256'][:16]}…"
            )
            self._log(f"Backup [{tag}]: {res['path']} ({res['sum16']}, sha256={res['sha256'][:16]}…)")

        self.win.worker.submit(task, done)

    def _on_probe_isp(self, *_args) -> None:
        bus = self._bus_num()
        mock = bool(self.win.mock)
        self._isp_row.set_subtitle("Probing ISP 0x4A…")
        self._log(f"Probing ISP 0x4A on /dev/i2c-{bus} (mock={mock})…")

        def task():
            return firmware.probe_isp(bus, mock=mock)

        def done(res: firmware.IspStatus | None, err):
            if err or res is None:
                self._isp_row.set_subtitle(f"Probe failed: {err}")
                self._log(f"ISP probe error: {err}")
                return
            prefix = "[mock] " if res.mock else ""
            msg = f"{prefix}JEDEC {res.jedec} · SR1=0x{res.sr1:02X} · WP(0x{res.wp_gpio:04X})=0x{res.wp_value:02X}"
            self._isp_row.set_subtitle(msg)
            self._log(msg)

        self.win.worker.submit(task, done)

    def _on_inspect_dump(self, *_args) -> None:
        if not self._backup_path:
            self._toast("Choose a backup file first.")
            return
        path = self._backup_path
        self._log(f"Inspecting {path}…")

        def task():
            return firmware.inspect_dump(path)

        def done(info: dict[str, Any] | None, err):
            if err or info is None:
                self._log(f"Inspect failed: {err}")
                return
            lines = [
                f"Size: {info['size']} B · sum16={info['sum16']} · sha256={info['sha256'][:16]}…",
                f"EDIDs: {len(info.get('edids', []))} · Caps: {len(info.get('caps', []))} · FlashDB records: {info.get('flashdb', {}).get('records', 0)}",
            ]
            for b in info.get("banks", []):
                lines.append(f"  Bank {b['bank']}: {b['ff_percent']:5.1f}% free (last={b['last_used']})")
            self._log("\n".join(lines))
            dlg = Adw.AlertDialog(heading="Dump Inspection", body="\n".join(lines))
            dlg.add_response("ok", "Close")
            dlg.present(self.win)

        self.win.worker.submit(task, done)

    def _on_new_backup(self, *_args) -> None:
        bus = self._bus_num()
        mock = bool(self.win.mock)
        dest = firmware.DEFAULT_DUMP_DIR

        def do_backup():
            self._log(f"Starting double-read backup into {dest}…")

            def task():
                return firmware.double_read_backup(bus, dest, mock=mock, log=self._log)

            def done(path: Path | None, err):
                if err:
                    self._log(f"Backup failed: {err}")
                    self._toast(f"Backup failed: {err}")
                    return
                if path:
                    self._backup_path = path
                    self._verify_backup_async(path)
                    self._toast("Double-read backup verified!")

            self.win.worker.submit(task, done)

        self._confirm_flash(
            "Take double-read SPI backup?",
            f"Reads 512 KiB twice over /dev/i2c-{bus} ISP 0x4A (~7.5 min total) "
            f"and saves into {dest}. Screen will blank briefly during ISP read.",
            do_backup,
        )

    # ------------------------------------------------------------------
    # Step 2 handlers (Boot Animation Studio)
    # ------------------------------------------------------------------

    def _on_pick_import(self, *_args) -> None:
        dlg = Gtk.FileDialog(title="Import GIF or PNG")

        def _done(d, res):
            try:
                f = d.open_finish(res)
                self._import_path = f.get_path()
                self._import_row.set_subtitle(self._import_path)
                self._on_generate_preview()
            except Exception:
                pass

        dlg.open(self.win, None, _done)

    def _on_generate_preview(self, *_args) -> None:
        cfg = self._current_config()
        if cfg.style == "custom_gif" and not cfg.import_path:
            self._toast("Select a GIF or PNG file first.")
            return
        self._budget_lbl.set_text("Building…")

        def task():
            return bootanim.build_bootanim(cfg)

        def done(build: bootanim.BootAnimBuild | None, err):
            if err or build is None:
                self._budget_lbl.set_text(f"Build error: {err}")
                self._log(f"Boot animation error: {err}")
                return
            self._current_build = build
            frac = min(1.0, build.total_vlc_bytes / build.budget_bytes)
            self._budget_bar.set_value(frac)
            self._budget_lbl.set_text(
                f"{build.total_vlc_bytes:,} / {build.budget_bytes:,} B ({frac*100:.0f}%) · "
                f"{build.frame_count} frames · {build.total_duration_ms/1000:.2f}s"
            )
            self._log(
                f"Built boot animation '{cfg.style}' / '{cfg.theme}': "
                f"{build.frame_count} frames, {build.total_vlc_bytes:,} B VLC, "
                f"{build.total_duration_ms/1000:.2f}s"
            )
            self._start_anim()

        self.win.worker.submit(task, done)

    def _on_export_gif(self, *_args) -> None:
        if not self._current_build:
            self._toast("Generate a preview first.")
            return
        dlg = Gtk.FileDialog(title="Export Animated GIF")
        dlg.set_initial_name("rikosd-bootanim.gif")
        gif_data = self._current_build.gif_bytes

        def _done(d, res):
            try:
                f = d.save_finish(res)
                out = Path(f.get_path())
                out.write_bytes(gif_data)
                self._log(f"Exported GIF -> {out} ({len(gif_data):,} B)")
                self._toast(f"Saved {out.name}")
            except Exception:
                pass

        dlg.save(self.win, None, _done)

    def _on_flash_bootanim(self, *, dry_run: bool) -> None:
        if not self._backup_path or not self._backup_path.is_file():
            self._toast("Select a valid 512 KiB backup in Step 1 first.")
            return
        cfg = self._current_config()
        bus = self._bus_num()
        mock = bool(self.win.mock)
        bak_path = self._backup_path
        out_dir = firmware.DEFAULT_DUMP_DIR / "gui-bootanim-build"

        def execute() -> None:
            def task():
                build = bootanim.build_bootanim(cfg)
                bak = bak_path.read_bytes()
                addrs = bootanim.target_sector_addrs(
                    include_palette=cfg.sync_osd_palette, include_hook=True
                )
                live = (
                    None
                    if dry_run
                    else firmware.read_live_sectors(
                        bus, addrs, backup_fallback=bak, mock=mock, log=self._log
                    )
                )
                written = bootanim.package_bootanim_sectors(build, bak, out_dir, live_sectors=live)
                if not written:
                    return {"build": build, "msg": "Monitor already matches this exact boot animation."}
                res = firmware.flash_sector_dir(
                    bus,
                    out_dir / "sectors",
                    wp_gpio=firmware.DEFAULT_WP_GPIO,
                    dry_run=dry_run,
                    mock=mock,
                    log=self._log,
                )
                return {"build": build, "res": res, "written": written}

            def done(out, err):
                if err:
                    self._log(f"Boot animation flash error: {err}")
                    self._toast(f"Error: {err}")
                    return
                if out and out.get("build"):
                    self._current_build = out["build"]
                if "msg" in out:
                    self._log(out["msg"])
                    self._toast(out["msg"])
                elif dry_run:
                    self._toast("Dry-run validation passed!")
                else:
                    self._toast("Boot animation flashed & verified!")

            self.win.worker.submit(task, done)

        if dry_run:
            execute()
        else:
            mode = " [MOCK]" if mock else ""
            self._confirm_flash(
                f"Flash boot animation{mode}?",
                f"Writes Bank 5 animation ({cfg.style} / {cfg.theme}) into "
                f"0x0F000 + 0x5B000–0x5F000"
                + (" + palette 0x54000" if cfg.sync_osd_palette else "")
                + f" on /dev/i2c-{bus}.\n\n"
                "Live ORIG sectors are snapshotted automatically for rollback, "
                "WP# 0xFE1D is restored, and every 4 KiB sector is read-back verified.",
                execute,
            )

    # ------------------------------------------------------------------
    # Step 3 handlers (Manifest patches)
    # ------------------------------------------------------------------

    def _selected_features(self) -> list[str]:
        return [fid for fid, sw in self._feature_checks.items() if sw.get_active()]

    def _on_check_manifest(self, *_args) -> None:
        if not self._backup_path:
            self._toast("Choose a backup file first.")
            return
        bak = self._backup_path

        def task():
            import rtd_patcher  # type: ignore

            return rtd_patcher.cmd_check(firmware.load_manifest(), bak)

        def done(ok, err):
            if err:
                self._log(f"Manifest check error: {err}")
                return
            msg = "All manifest groups checked against backup." if ok else "Some manifest edits did not match backup (see CLI)."
            self._log(msg)
            self._toast(msg)

        self.win.worker.submit(task, done)

    def _on_flash_manifest(self, *, dry_run: bool) -> None:
        if not self._backup_path:
            self._toast("Choose a backup file first.")
            return
        feats = self._selected_features()
        if not feats:
            self._toast("Enable at least one feature switch.")
            return
        bak = self._backup_path
        bus = self._bus_num()
        mock = bool(self.win.mock)
        out_dir = firmware.DEFAULT_DUMP_DIR / "gui-manifest-build"

        def execute():
            def task():
                info = firmware.build_manifest_sectors(bak, feats, out_dir)
                self._log(f"Built {info['count']} sector(s): {' '.join(info['sectors'])}")
                return firmware.flash_sector_dir(
                    bus,
                    Path(info["sectors_dir"]),
                    dry_run=dry_run,
                    mock=mock,
                    log=self._log,
                )

            def done(_res, err):
                if err:
                    self._log(f"Manifest flash error: {err}")
                    self._toast(f"Error: {err}")
                    return
                self._toast("Dry-run passed!" if dry_run else "Manifest patches flashed & verified!")

            self.win.worker.submit(task, done)

        if dry_run:
            execute()
        else:
            self._confirm_flash(
                f"Flash {len(feats)} manifest feature(s)?",
                f"Features: {', '.join(feats)}\n"
                f"Target: /dev/i2c-{bus}, WP# 0xFE1D, full read-back verify & SR1 restore.",
                execute,
            )

    # ------------------------------------------------------------------
    # Step 4 handlers (Restore / Revert)
    # ------------------------------------------------------------------

    def _on_pick_sectors_dir(self, *_args) -> None:
        dlg = Gtk.FileDialog(title="Select sectors/ folder")

        def _done(d, res):
            try:
                f = d.select_folder_finish(res)
                self._last_sectors_dir = Path(f.get_path())
                self._restore_row.set_subtitle(str(self._last_sectors_dir))
            except Exception:
                pass

        dlg.select_folder(self.win, None, _done)

    def _on_flash_custom_dir(self, *, dry_run: bool, revert: bool) -> None:
        if not self._last_sectors_dir:
            self._toast("Choose a sectors/ folder first.")
            return
        sdir = self._last_sectors_dir
        bus = self._bus_num()
        mock = bool(self.win.mock)

        def execute():
            def task():
                return firmware.flash_sector_dir(
                    bus, sdir, dry_run=dry_run, revert=revert, mock=mock, log=self._log
                )

            def done(_res, err):
                if err:
                    self._log(f"Sector operation failed: {err}")
                    self._toast(f"Error: {err}")
                    return
                self._toast("Dry-run OK!" if dry_run else "Completed & verified!")

            self.win.worker.submit(task, done)

        if dry_run:
            execute()
        else:
            label = "Revert" if revert else "Flash"
            self._confirm_flash(
                f"{label} sectors from folder?",
                f"Folder: {sdir}\nBus: /dev/i2c-{bus} · WP# 0xFE1D · Full read-back verify.",
                execute,
            )

    def shutdown(self) -> None:
        self._stop_anim()
