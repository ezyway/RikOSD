"""Stdlib-only checks for Linux packaging metadata and release scripts."""

from __future__ import annotations

import json
import unittest
import xml.etree.ElementTree as ET
from pathlib import Path

from rikosd import APP_ID

ROOT = Path(__file__).resolve().parent.parent


class TestPackagingMetadata(unittest.TestCase):
    def test_metainfo_and_desktop_match_app_id(self) -> None:
        meta = ET.parse(ROOT / "packaging" / "dev.riktek.RikOSD.metainfo.xml").getroot()
        self.assertEqual(meta.tag, "component")
        self.assertEqual(meta.findtext("id"), APP_ID)
        launchable = meta.find("launchable")
        self.assertIsNotNone(launchable)
        self.assertEqual(launchable.text, f"{APP_ID}.desktop")

        desktop = (ROOT / "packaging" / f"{APP_ID}.desktop").read_text(encoding="utf-8")
        self.assertIn("Exec=rikosd gui\n", desktop)
        self.assertIn(f"Icon={APP_ID}\n", desktop)
        self.assertIn("Exec=rikosd gui --page firmware\n", desktop)

        png = (ROOT / "assets" / "rikosd-256.png").read_bytes()
        self.assertTrue(png.startswith(b"\x89PNG\r\n\x1a\n"))

    def test_flatpak_manifest(self) -> None:
        text = (ROOT / "packaging" / "flatpak" / f"{APP_ID}.yml").read_text(encoding="utf-8")
        self.assertIn(f"app-id: {APP_ID}\n", text)
        self.assertIn("runtime: org.gnome.Platform\n", text)
        self.assertIn("command: rikosd\n", text)
        self.assertIn("--device=all", text)
        self.assertIn("dev.riktek.RikOSD.metainfo.xml", text)

    def test_build_scripts_executable(self) -> None:
        for name in ("build-release.sh", "build-deb.sh", "build-appimage.sh", "build-flatpak.sh"):
            path = ROOT / "scripts" / name
            self.assertTrue(path.is_file(), name)
            self.assertTrue(path.stat().st_mode & 0o111, name)

    def test_no_signal_black_manifest_feature(self) -> None:
        manifest = json.loads((ROOT / "tools" / "firmware" / "manifest.json").read_text())
        feats = {f["id"]: f for f in manifest["features"]}
        self.assertIn("no_signal_black", feats)
        self.assertIn("no_signal_black_bg", manifest["group_order"])
        edits = manifest["groups"]["no_signal_black_bg"]
        self.assertEqual(len(edits), 1)
        edit = edits[0]
        self.assertEqual(edit["offset"], 0x4A122)
        self.assertEqual(edit["length"], 1)
        self.assertEqual(edit["new"], "00")
        self.assertEqual(
            edit["sha256_old"],
            "a8100ae6aa1940d0b663bb31cd466142ebbdbd5187131b92d93818987832eb89",
        )


if __name__ == "__main__":
    unittest.main()
