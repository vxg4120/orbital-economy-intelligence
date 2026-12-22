"""What a link to vibcreates.com shows, and where its own links lead: every page under
deploy/landing. The wording of the consulting pages is held by test_consulting_copy.py.

DB-free; it reads only the files.
"""

import re
import struct
from html import unescape
from pathlib import Path

import pytest

LANDING = Path(__file__).resolve().parents[1] / "deploy/landing"
CARD = LANDING.parent / "og-card/card.html"
# These are about the portfolio, which moved from the homepage to /lab/ and kept its own card.
PORTFOLIO = ("lab", "fun", "splitstep")
CONSULTING = sorted(p for p in LANDING.rglob("index.html")
                    if p.relative_to(LANDING).parts[0] not in PORTFOLIO)


def _name(path: Path) -> str:
    return str(path.relative_to(LANDING))


def _meta(html: str, attr: str, name: str) -> str:
    match = re.search(rf'<meta {attr}="{name}" content="([^"]*)"', html)
    return match[1] if match else ""


@pytest.mark.parametrize("path", CONSULTING, ids=_name)
def test_a_shared_link_shows_the_consulting_card(path):
    # og.png is the picture a chat or a feed shows for a link. The date in its URL is what makes
    # the networks fetch a new one, because they keep a picture by its URL.
    html = path.read_text(encoding="utf-8")
    assert _meta(html, "name", "twitter:card") == "summary_large_image"
    image = _meta(html, "property", "og:image")
    home = _meta((LANDING / "index.html").read_text(encoding="utf-8"), "property", "og:image")
    assert re.fullmatch(r"https://vibcreates\.com/og\.png\?v=\d{8}", image)
    assert image == home  # one card, one date
    for ld_image in re.findall(r'"image":"([^"]*og[^"]*)"', html):
        assert ld_image == image


def test_consulting_card_says_what_the_homepage_says():
    # Every line of the card is a line of the homepage. When the homepage's headline changes, this
    # fails: change deploy/og-card/card.html too, run render.sh and raise the ?v= date.
    card = re.sub(r"<style>.*?</style>", "", CARD.read_text(encoding="utf-8"), flags=re.S)
    lines = [unescape(t).strip() for t in re.findall(r">([^<>]+)<", card)]
    lines = [t for t in lines if t and t != "✦"]
    home = (LANDING / "index.html").read_text(encoding="utf-8")
    body = unescape(re.sub(r"<script.*?</script>|<[^>]+>", "", home[home.index("<body"):],
                           flags=re.S))
    assert re.search(r"<h1>([^<]+)</h1>", card)[1] in lines
    for line in lines:
        assert line in body, f"the homepage does not say {line!r}"


@pytest.mark.parametrize("name", PORTFOLIO)
def test_a_shared_portfolio_link_keeps_the_portfolio_card(name):
    html = (LANDING / name / "index.html").read_text(encoding="utf-8")
    images = re.findall(r'(?:og:image|twitter:image)" content="([^"]+)"', html)
    # one address on the page, with or without the date that render.sh asks for
    assert images and len(set(images)) == 1
    assert images[0].split("?v=")[0] == "https://vibcreates.com/og-lab.png"


@pytest.mark.parametrize("name", ["og.png", "og-lab.png"])
def test_share_cards_are_the_size_the_networks_expect(name):
    data = (LANDING / name).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (1200, 630)


def test_every_link_within_the_site_leads_somewhere():
    """To a page or file of this site, and to a place on one, in every page (the consulting pages'
    own test does not read the portfolio or the 404)."""
    for path in sorted(LANDING.rglob("*.html")):
        for href in re.findall(r'href="([/#][^"]*)"', path.read_text(encoding="utf-8")):
            url, _, anchor = href.partition("#")
            target = LANDING / url.partition("?")[0].lstrip("/") if url else path
            if target.is_dir():
                target = target / "index.html"
            assert target.exists(), f"{_name(path)}: {href} has no file behind it"
            if anchor:
                assert f'id="{anchor}"' in target.read_text(encoding="utf-8"), (
                    f"{_name(path)}: {href} names a place that is not on that page")


def test_404_page_sends_atlas_links_to_the_atlas():
    # The portfolio moved to /lab/ and the homepage became the consulting page. /fun/ and
    # /splitstep/ already send the same words there.
    html = (LANDING / "404.html").read_text(encoding="utf-8")
    links = {text: href for href, text in re.findall(r'<a [^>]*?href="([^"]+)"[^>]*>([^<]+)</a>', html)}
    assert links["back to the atlas"] == links["the atlas"] == "/lab/"
    assert links["the work"] == "/lab/#work"
