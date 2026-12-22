"""The icons that a phone, a bookmark or a link preview asks for: the page's head and the manifest
name files that exist, in the sizes they say, and every file is what favicon.svg draws today."""

from __future__ import annotations

import json
import re
import sys
from pathlib import Path

import pytest
from PIL import Image, ImageChops, ImageStat

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from scripts import make_icons  # noqa: E402

PUBLIC = ROOT / "web" / "public"
SHELL = (ROOT / "web" / "index.html").read_text(encoding="utf-8")
MANIFEST = json.loads((PUBLIC / "site.webmanifest").read_text(encoding="utf-8"))


def test_the_head_names_files_that_exist():
    links = re.findall(r'<link rel="([^"]*icon|manifest)"[^>]*href="/([^"]+)"', SHELL)
    assert links == [
        ("icon", "favicon.ico"),
        ("icon", "favicon.svg"),
        ("apple-touch-icon", "apple-touch-icon.png"),
        ("manifest", "site.webmanifest"),
    ]
    assert not [name for _, name in links if not (PUBLIC / name).is_file()]


def test_the_manifest_says_what_the_page_does():
    colour = re.search(r'<meta name="theme-color" content="([^"]+)"', SHELL).group(1)
    assert MANIFEST["theme_color"] == MANIFEST["background_color"] == colour
    site = json.loads((PUBLIC / "seo-routes.json").read_text(encoding="utf-8"))["site"]
    assert MANIFEST["name"] == site["name"]
    # the site must be able to move to another address without anybody thinking of this file
    assert "://" not in json.dumps(MANIFEST)
    for icon in MANIFEST["icons"]:
        with Image.open(PUBLIC / icon["src"].lstrip("/")) as picture:
            width, height = picture.size
        assert (icon["type"], icon["sizes"]) == ("image/png", f"{width}x{height}")


def _same(a: Image.Image, b: Image.Image) -> bool:
    """Another release of Pillow may smooth an edge a little differently."""
    off = ImageStat.Stat(ImageChops.difference(a.convert("RGBA"), b.convert("RGBA")))
    return a.size == b.size and max(off.mean) < 1


@pytest.mark.parametrize(("name", "size"), make_icons.SQUARES.items())
def test_a_phones_icon_is_todays_drawing_and_has_no_see_through_corner(name, size):
    with Image.open(PUBLIC / name) as picture:
        assert picture.mode == "RGB"
        assert _same(picture, make_icons.draw(size, square=True))


def test_the_old_format_holds_the_three_small_sizes():
    with Image.open(PUBLIC / "favicon.ico") as ico:
        assert ico.info["sizes"] == {(n, n) for n in make_icons.SMALL}
        for n in make_icons.SMALL:
            assert _same(ico.ico.getimage((n, n)), make_icons.draw(n, square=False))
