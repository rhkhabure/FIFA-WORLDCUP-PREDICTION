"""Subset the Tabler icon font to the icons the site uses (plan P1).

The full Tabler webfont is ~780 KB of woff2 plus ~200 KB of CSS for ~5,000
icons; the site uses a few dozen. This scans templates, static CSS and Python
for ``ti-<name>`` classes, keeps only those glyphs, and writes:

  static/vendor/tabler/tabler-icons-subset.css
  static/vendor/tabler/fonts/tabler-icons-subset.woff2

Needs fonttools + brotli (installed in .venv-train, not the app):
    .venv-train/Scripts/python v4_web/scripts/subset_icons.py
Run scripts/vendor_fonts.py first. Re-run whenever a new icon is used; the
test tests/test_static_assets.py fails if a used icon is missing.
"""

from __future__ import annotations

import hashlib
import re
import sys
from pathlib import Path

WEB = Path(__file__).resolve().parents[1]
TABLER = WEB / "static" / "vendor" / "tabler"
SCAN = [WEB / "templates", WEB / "routes", WEB / "static"]
ICON = re.compile(r"\bti-([a-z0-9]+(?:-[a-z0-9]+)*)\b")


def used_icons() -> set[str]:
    names: set[str] = set()
    files = [p for d in SCAN for p in d.rglob("*") if p.suffix in {".html", ".py", ".css", ".js"}
             and "vendor" not in p.parts]
    files += list(WEB.glob("*.py"))
    for path in files:
        names.update(ICON.findall(path.read_text(encoding="utf-8", errors="ignore")))
    return names


def icon_codepoints(css: str) -> dict[str, str]:
    """``ti-name`` -> escaped codepoint (e.g. ``\\ea60``) from the full CSS."""
    return {m.group(1): m.group(2) for m in re.finditer(
        r'\.ti-([a-z0-9-]+):before\s*\{\s*content:\s*"(\\[0-9a-fA-F]+)"', css)}


def main() -> int:
    from fontTools import subset

    css = (TABLER / "tabler-icons.min.css").read_text(encoding="utf-8")
    codes = icon_codepoints(css)
    wanted = sorted(used_icons())
    missing = [n for n in wanted if n not in codes]
    keep = [n for n in wanted if n in codes]
    if missing:
        print(f"not Tabler icons (ignored): {missing}")
    unicodes = [int(codes[n][1:], 16) for n in keep]

    options = subset.Options()
    options.flavor = "woff2"
    options.layout_features = []
    font = subset.load_font(str(TABLER / "fonts" / "tabler-icons.ttf"), options)
    # Tabler's ligature tables are malformed for fontTools; the site uses
    # codepoints (CSS content), not ligatures, so drop them.
    for table in ("GSUB", "GPOS", "GDEF"):
        if table in font:
            del font[table]
    subsetter = subset.Subsetter(options)
    subsetter.populate(unicodes=unicodes)
    subsetter.subset(font)
    out_font = TABLER / "fonts" / "tabler-icons-subset.woff2"
    subset.save_font(font, str(out_font), options)

    base = re.search(r"\.ti\{[^}]*\}", css).group(0)
    rules = "".join(f'.ti-{n}:before{{content:"{codes[n]}"}}' for n in keep)
    (TABLER / "tabler-icons-subset.css").write_text(
        "/* Tabler Icons 2.47.0 (MIT), subset by scripts/subset_icons.py: "
        f"{len(keep)} icons */\n"
        '@font-face{font-family:"tabler-icons";font-style:normal;font-weight:400;'
        'font-display:block;src:url("./fonts/tabler-icons-subset.woff2?v='
        + hashlib.sha1(out_font.read_bytes()).hexdigest()[:10] + '") format("woff2")}'
        f"{base}{rules}\n", encoding="utf-8")
    print(f"{len(keep)} icons -> {out_font.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    sys.exit(main())
