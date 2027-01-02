import base64
import unittest
from pathlib import Path

from web_panel import render_console


CONFIG = Path(__file__).resolve().parents[1] / "prbridge" / "config.yaml"


class PressRehearsalAppMetadataTest(unittest.TestCase):
    def test_brand_assets_are_embedded_in_panel_and_store_artwork_exists(self):
        root = CONFIG.parent.parent
        panel = render_console()
        for name in ("icon.svg", "favicon.ico"):
            self.assertIn(base64.b64encode((root / "web" / "brand" / name).read_bytes()), panel)
        for name in ("icon.png", "logo.png"):
            self.assertTrue((CONFIG.parent / name).read_bytes().startswith(b"\x89PNG\r\n\x1a\n"))

    def test_app_is_owned_and_has_no_legacy_identity(self):
        values = {}
        for line in CONFIG.read_text().splitlines():
            if ":" in line and not line.startswith(" "):
                key, value = line.split(":", 1)
                values[key] = value.strip().strip('"')
        self.assertEqual(values["name"], "Press Rehearsal")
        self.assertEqual(values["slug"], "press_rehearsal")
        self.assertEqual(values["version"], "1.0.5")
        self.assertEqual(values["description"], "Open the Press Rehearsal remote and PS5 controls in Home Assistant.")
        self.assertIn("kj-crash/press-rehearsal", values["url"])
        self.assertNotIn("ps5_booter", CONFIG.read_text())
