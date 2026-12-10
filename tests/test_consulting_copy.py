"""Content checks for the vibcreates.com consulting pages: the homepage and /work/ case studies.

Like test_landing_copy.py, each test pins a claim rule so a later copy pass cannot quietly
reintroduce an overclaim. The numbers come from the Mattress Central Search Console and GA4 pulls
of 2026-12-10 (Oct 13-29 vs Oct 30-Dec 9 2026) and CannMenus's 2024 deck (Semrush estimate).
DB-free; it reads only the files.
"""

import json
import re
from html.parser import HTMLParser
from pathlib import Path

import pytest

LANDING = Path(__file__).resolve().parents[1] / "deploy/landing"
HOME = LANDING / "index.html"
CASE = LANDING / "work/la-mattress-store-shopify/index.html"
PAGES = (HOME, CASE)


class _Text(HTMLParser):
    """The text a reader sees: everything outside <script>, <style> and <head>."""

    def __init__(self):
        super().__init__()
        self.parts: list[str] = []
        self._skip = 0

    def handle_starttag(self, tag, attrs):
        if tag in ("script", "style", "head"):
            self._skip += 1

    def handle_endtag(self, tag):
        if tag in ("script", "style", "head") and self._skip:
            self._skip -= 1

    def handle_data(self, data):
        if not self._skip:
            self.parts.append(data)


def _text(path: Path) -> str:
    parser = _Text()
    parser.feed(path.read_text(encoding="utf-8"))
    return re.sub(r"\s+", " ", "".join(parser.parts))


@pytest.fixture(scope="module", params=PAGES, ids=lambda p: str(p.relative_to(LANDING)))
def page(request) -> tuple[str, str]:
    return request.param.read_text(encoding="utf-8"), _text(request.param)


# ---- structure --------------------------------------------------------------------------------


def test_json_ld_parses(page):
    html, _ = page
    blocks = re.findall(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)
    assert len(blocks) == 1
    json.loads(blocks[0])


def test_no_en_or_em_dash(page):
    html, _ = page
    assert not re.search("[%s]" % (chr(0x2013) + chr(0x2014)), html)


def test_canonical_matches_og_url(page):
    html, _ = page
    canonical = re.findall(r'<link rel="canonical" href="([^"]+)"', html)
    og_url = re.findall(r'<meta property="og:url" content="([^"]+)"', html)
    assert len(canonical) == 1 and canonical == og_url


def test_root_keeps_search_console_verification():
    """Search Console verifies vibcreates.com by reading the root page's head."""
    assert 'name="google-site-verification"' in HOME.read_text(encoding="utf-8")


def test_internal_links_resolve():
    for path in PAGES:
        for href in re.findall(r'href="(/[^"#?]*)', path.read_text(encoding="utf-8")):
            target = LANDING / href.lstrip("/")
            if href.endswith("/") or href == "/":
                target = target / "index.html"
            assert target.exists(), f"{path.name}: {href} has no file behind it"


def test_sitemap_lists_the_consulting_pages():
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    for loc in ("https://vibcreates.com/", "https://vibcreates.com/work/la-mattress-store-shopify/",
                "https://vibcreates.com/lab/"):
        assert f"<loc>{loc}</loc>" in sitemap


# ---- claim rules ------------------------------------------------------------------------------


def test_headline_lift_carries_its_windows(page):
    """+80% is non-branded clicks/day, 17 days before vs 41 after, holiday season included."""
    _, text = page
    if "+80%" not in text:
        return
    assert "9.6 to 17.3" in text
    assert "Oct 13 to 29, 2026" in text and "Oct 30 to Dec 9, 2026" in text
    assert "season" in text


def test_no_unsourced_cannmenus_traffic_figure(page):
    """~150k/month was on the old portfolio page but is in no source we hold; the 2024 deck says
    80k+ organic users a month, a Semrush estimate."""
    _, text = page
    assert not re.search(r"150,?000|150k", text, re.I)
    if "80,000+" in text:
        assert "Semrush" in text


def test_private_revenue_total_is_not_published(page):
    """The client's GA4 revenue total stays private; only the single Shopping order is shown."""
    html, _ = page
    assert "12,959" not in html and "12959" not in html


def test_ai_referral_count_is_not_a_claim(page):
    """106 AI-assistant sessions sit on an incomplete baseline (GA4 began Oct 19)."""
    _, text = page
    assert not re.search(r"\b106\b", text)


def test_no_hourly_rate_is_published(page):
    """New prospects see fixed prices only; the old $50/hr rate must never appear."""
    _, text = page
    assert not re.search(r"\$\d+\s*(/|per\s*)\s*(hr|hour)", text, re.I)


def test_no_guaranteed_rankings_or_ai_placement(page):
    _, text = page
    assert not re.search(r"guarantee(d)? (#?1|first|top|rank|placement)", text, re.I)


def test_client_is_anonymous_until_consent(page):
    """Mattress Central has not yet approved a named case study."""
    html, _ = page
    assert "Mattress Central" not in html
    assert "mattresscentral" not in html.lower()


def test_case_study_shows_its_caveats():
    text = _text(CASE)
    assert "1.09% to 0.69%" in text
    assert "only sees online purchases" in text
