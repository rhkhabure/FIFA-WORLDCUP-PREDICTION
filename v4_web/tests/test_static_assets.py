"""Fonts and icons are self-hosted, and the icon subset covers every icon used."""

import re
import sys
import unittest
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(WEB / "scripts"))

from subset_icons import used_icons

SUBSET_CSS = WEB / "static" / "vendor" / "tabler" / "tabler-icons-subset.css"


class StaticAssetTests(unittest.TestCase):
    def test_no_third_party_font_or_icon_hosts(self):
        for path in (WEB / "templates").rglob("*.html"):
            text = path.read_text(encoding="utf-8")
            for host in ("fonts.googleapis.com", "fonts.gstatic.com", "cdn.jsdelivr.net"):
                self.assertNotIn(host, text, f"{path.name} loads from {host}")

    def test_every_used_icon_is_in_the_subset(self):
        css = SUBSET_CSS.read_text(encoding="utf-8")
        subset = set(re.findall(r"\.ti-([a-z0-9-]+):before", css))
        missing = sorted(used_icons() - subset)
        self.assertEqual(missing, [], "re-run scripts/subset_icons.py (see its docstring)")

    def test_local_assets_exist(self):
        for rel in ("vendor/fonts/fonts.css", "vendor/fonts/Inter-400-latin.woff2",
                    "vendor/tabler/fonts/tabler-icons-subset.woff2"):
            self.assertTrue((WEB / "static" / rel).is_file(), rel)
        fonts_css = (WEB / "static" / "vendor" / "fonts" / "fonts.css").read_text(encoding="utf-8")
        for name in re.findall(r"url\(([^)]+)\)", fonts_css):
            self.assertTrue((WEB / "static" / "vendor" / "fonts" / name).is_file(), name)


if __name__ == "__main__":
    unittest.main()
