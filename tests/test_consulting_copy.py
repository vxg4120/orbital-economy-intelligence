"""Content checks for the vibcreates.com consulting pages: the homepage, /work/ case studies, /blog/
and the offer pages (/checkup/, /tracking/ and the free /chatgpt/ snapshot).

Like test_landing_copy.py, each test pins a claim rule so a later copy pass cannot quietly
reintroduce an overclaim. Every Mattress Central number comes from the December readout the owners
received (mc-december-readout.md, dated 2026-12-12: Oct 13-29 vs Oct 30-Dec 11 2026, plus Dec 1-11
2026); its consent section promised to use only numbers from that readout, each with its date window
and the seasonality note. CannMenus figures come from its 2024 deck (Semrush estimate).
The offer pages use the homepage's prices word for word, carry Mattress Central only as readout
numbers with their windows (no counts of orders, taps or forms), cite no third-party figure the
plan doesn't (BrightLocal 2026 via DesignRush, on /chatgpt/ only), and show no sample snapshot.
They also claim no past work the readout doesn't record (no Google Maps work at Mattress Central),
say when the owner pays (in full, up front, by invoice), and promise no ranking or placement.
Naming: the readout asked the owners for consent to name the store; the owners' permission to be
named was confirmed by Vib on 2026-12-16. So the pages name Mattress Central and link its site, and
the case study lives at /work/mattress-central-shopify/. The owners' first names stay off every page.
The old anonymous URL (/work/la-mattress-store-shopify/) was listed in a sitemap with lastmod
2026-12-10 but was never deployed live (PR #2 is unmerged), so no redirect is needed; no page may
link it and the sitemap must not list it.
DB-free; it reads only the files.
"""

import json
import os
import re
import struct
from datetime import date
from html import unescape
from html.parser import HTMLParser
from pathlib import Path
from urllib.parse import unquote

import pytest

LANDING = Path(__file__).resolve().parents[1] / "deploy/landing"
HOME = LANDING / "index.html"
CASE = LANDING / "work/mattress-central-shopify/index.html"
ARTICLE = LANDING / "blog/shopify-ga4-discrepancy/index.html"
SHOPPING = LANDING / "blog/google-shopping-free-listings/index.html"
CHECKUP = LANDING / "checkup/index.html"
TRACKING = LANDING / "tracking/index.html"
CHATGPT = LANDING / "chatgpt/index.html"
CARD = LANDING.parent / "og-card/card.html"
OFFER_PAGES = (CHECKUP, TRACKING, CHATGPT)
PAGES = (HOME, CASE, ARTICLE, SHOPPING, *OFFER_PAGES)
CASE_PATH = "/work/mattress-central-shopify/"
OLD_CASE_PATH = "/work/la-mattress-store-shopify/"
STORE_URL = "https://mattresscentralstores.com/"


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


DASHES = "[%s]" % (chr(0x2013) + chr(0x2014))


def test_no_en_or_em_dash(page):
    """Checked in the raw HTML and in the decoded JSON-LD, where an escaped \\u2014 hides."""
    html, _ = page
    assert not re.search(DASHES, html)
    assert not re.search(DASHES, json.dumps(_ld(html), ensure_ascii=False))


class _Tags(HTMLParser):
    """Every start tag as (tag, attrs dict), whatever the attribute order."""

    def __init__(self):
        super().__init__()
        self.tags: list[tuple[str, dict[str, str]]] = []

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, {k: v or "" for k, v in attrs}))


def _tags(html: str) -> list[tuple[str, dict[str, str]]]:
    parser = _Tags()
    parser.feed(html)
    return parser.tags


def test_page_has_one_h1_and_no_skipped_heading_level(page):
    html, _ = page
    levels = [int(tag[1]) for tag, _ in _tags(html) if re.fullmatch(r"h[1-6]", tag)]
    assert levels.count(1) == 1 and levels[0] == 1, levels
    for before, after in zip(levels, levels[1:]):
        assert after <= before + 1, levels


def test_page_is_indexable_and_has_a_title_and_og_title(page):
    html, _ = page
    for tag, attrs in _tags(html):
        if tag == "meta" and attrs.get("name", "").lower() in ("robots", "googlebot"):
            assert "noindex" not in attrs.get("content", "").lower()
    assert re.search(r"<title>(.*?)</title>", html, re.S)[1].strip()
    assert _meta(html, "property", "og:title").strip()


@pytest.mark.parametrize("path", OFFER_PAGES, ids=("checkup", "tracking", "chatgpt"))
def test_offer_page_title_fits_a_search_result(path):
    """Google shows about 60 characters of a title; past 65 it cuts the keyword or brand off."""
    title = re.search(r"<title>(.*?)</title>", path.read_text(encoding="utf-8"), re.S)[1]
    assert len(unescape(title)) <= 65, unescape(title)


def test_canonical_matches_og_url(page):
    html, _ = page
    canonical = re.findall(r'<link rel="canonical" href="([^"]+)"', html)
    og_url = re.findall(r'<meta property="og:url" content="([^"]+)"', html)
    assert len(canonical) == 1 and canonical == og_url


def test_root_keeps_search_console_verification():
    """Search Console verifies vibcreates.com by reading the root page's head."""
    assert 'name="google-site-verification"' in HOME.read_text(encoding="utf-8")


def test_internal_links_resolve():
    """Every link to a page or file of this site, and to a place on one, in every page."""
    for path in sorted(LANDING.rglob("*.html")):
        for href in re.findall(r'href="([/#][^"]*)"', path.read_text(encoding="utf-8")):
            url, _, anchor = href.partition("#")
            target = LANDING / url.partition("?")[0].lstrip("/") if url else path
            if target.is_dir():
                target = target / "index.html"
            assert target.exists(), f"{path.relative_to(LANDING)}: {href} has no file behind it"
            if anchor:
                assert f'id="{anchor}"' in target.read_text(encoding="utf-8"), (
                    f"{path.relative_to(LANDING)}: {href} names a place that is not on that page")


def test_404_page_sends_atlas_links_to_the_atlas():
    # The portfolio moved to /lab/ and the homepage became the consulting page. /fun/ and
    # /splitstep/ already send the same words there.
    html = (LANDING / "404.html").read_text(encoding="utf-8")
    links = {text: href for href, text in re.findall(r'<a [^>]*?href="([^"]+)"[^>]*>([^<]+)</a>', html)}
    assert links["back to the atlas"] == links["the atlas"] == "/lab/"
    assert links["the work"] == "/lab/#work"


def test_sitemap_lists_the_consulting_pages():
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    for loc in ("https://vibcreates.com/", f"https://vibcreates.com{CASE_PATH}",
                "https://vibcreates.com/blog/shopify-ga4-discrepancy/", "https://vibcreates.com/lab/",
                "https://vibcreates.com/blog/google-shopping-free-listings/",
                "https://vibcreates.com/checkup/", "https://vibcreates.com/tracking/",
                "https://vibcreates.com/chatgpt/"):
        assert f"<loc>{loc}</loc>" in sitemap
    assert OLD_CASE_PATH not in sitemap


def test_sitemap_lists_every_page():
    """Every page under deploy/landing (except the 404) has a sitemap entry, and vice versa."""
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    all_locs = re.findall(r"<loc>([^<]+)</loc>", sitemap)
    assert len(all_locs) == len(set(all_locs)), "a page is listed twice"
    for loc in all_locs:
        assert loc.startswith("https://vibcreates.com/"), f"{loc} is not on https://vibcreates.com"
    locs = {loc.removeprefix("https://vibcreates.com") for loc in all_locs}
    pages = {"/" + "".join(f"{part}/" for part in p.parent.relative_to(LANDING).parts)
             for p in LANDING.rglob("index.html")}
    assert locs == pages


def test_sitemap_lastmod_is_not_in_the_future():
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    for lastmod in re.findall(r"<lastmod>([^<]+)</lastmod>", sitemap):
        assert date.fromisoformat(lastmod) <= date.today(), lastmod


def _meta(html: str, attr: str, name: str) -> str:
    match = re.search(rf'<meta {attr}="{name}" content="([^"]*)"', html)
    return match[1] if match else ""


def test_a_shared_link_shows_the_consulting_card(page):
    # og.png is the picture a chat or a feed shows for a link. The date in its URL is what makes
    # the networks fetch a new one, because they keep a picture by its URL.
    html, _ = page
    assert _meta(html, "name", "twitter:card") == "summary_large_image"
    image = _meta(html, "property", "og:image")
    assert re.fullmatch(r"https://vibcreates\.com/og\.png\?v=\d{8}", image)
    for ld_image in re.findall(r'"image":"([^"]*og[^"]*)"', html):
        assert ld_image == image


def test_consulting_card_says_what_the_homepage_says():
    # Every line of the card is a line of the homepage. When the homepage's headline changes, this
    # fails: change deploy/og-card/card.html too, run render.sh and raise the ?v= date.
    card = re.sub(r"<style>.*?</style>", "", CARD.read_text(encoding="utf-8"), flags=re.S)
    lines = [unescape(t).strip() for t in re.findall(r">([^<>]+)<", card)]
    lines = [t for t in lines if t and t != "✦"]
    home = _text(HOME)
    assert re.search(r"<h1>([^<]+)</h1>", card)[1] in home
    for line in lines:
        assert line in home, f"the homepage does not say {line!r}"


@pytest.mark.parametrize("name", ["lab", "fun", "splitstep"])
def test_a_shared_portfolio_link_keeps_the_portfolio_card(name):
    html = (LANDING / name / "index.html").read_text(encoding="utf-8")
    images = re.findall(r'(?:og:image|twitter:image)" content="([^"]+)"', html)
    assert images and set(images) == {"https://vibcreates.com/og-lab.png"}


@pytest.mark.parametrize("name", ["og.png", "og-lab.png"])
def test_share_cards_are_the_size_the_networks_expect(name):
    data = (LANDING / name).read_bytes()
    assert data[:8] == b"\x89PNG\r\n\x1a\n"
    assert struct.unpack(">II", data[16:24]) == (1200, 630)


def test_head_snippets_follow_the_headline_rule(page):
    """Search snippets and link cards are read without the page around them, so a lift there
    carries the same numbers, windows and caveat the body does."""
    html, _ = page
    for snippet in (_meta(html, "name", "description"), _meta(html, "property", "og:description")):
        assert snippet
        if "78%" in snippet:
            assert "9.6 to 17.1" in snippet and "Oct 13 to 29, 2026" in snippet
            assert "Oct 30 to Dec 11, 2026" in snippet and "season" in snippet


@pytest.mark.parametrize("path", (CASE, ARTICLE, SHOPPING, *OFFER_PAGES),
                         ids=("case", "article", "shopping", "checkup", "tracking", "chatgpt"))
def test_meta_description_fits_a_search_snippet(path):
    """Google cuts snippets off at about 155 to 160 characters."""
    assert len(_meta(path.read_text(encoding="utf-8"), "name", "description")) <= 160


def test_every_primary_button_is_a_tracked_lead(page):
    """The generate_lead listener only sees a[data-cta]; a solid .btn is always a lead path, and
    each one has its own data-cta so the hero, mid-page and footer requests stay apart."""
    html, _ = page
    ctas = []
    for tag, attrs in _tags(html):
        classes = attrs.get("class", "").split()
        if tag == "a" and "btn" in classes and "ghost" not in classes:
            assert re.fullmatch(r"[a-z0-9-]+", attrs.get("data-cta", "")), attrs
        if tag == "a" and "data-cta" in attrs:
            ctas.append(attrs["data-cta"])
    assert len(ctas) == len(set(ctas)), ctas


# ---- claim rules ------------------------------------------------------------------------------


def test_headline_lift_carries_its_windows(page):
    """+78% is non-branded clicks/day, 9.6 (Oct 13-29, 17 days) to 17.1 (Oct 30-Dec 11, 43 days),
    holiday season included."""
    _, text = page
    if "78%" not in text:
        return
    assert "9.6 to 17.1" in text
    assert "Oct 13 to 29, 2026" in text and "Oct 30 to Dec 11, 2026" in text
    assert "season" in text


def test_headline_lift_is_computed_from_the_readout():
    """17.1 / 9.6 = 1.781, so the lift is +78%; rounding it up to +80% overstates it."""
    assert round((17.1 / 9.6 - 1) * 100) == 78
    for path in (HOME, CASE):
        assert "78%" in _text(path)


# Figures from before the December readout, or never in it. The readout is what the owners
# approved, so none of these may come back.
RETIRED_FIGURES = (
    r"17\.3\b", r"\b11\.6\b", r"45,879", r"3,119", r"\b145 clicks", r"1\.09%", r"0\.69%",
    r"\b80%", r"Dec(ember)? 9\b", r"\b41 days", r"\b12\.6\b", r"2\.7x", r"\b79%",
    # the plan's GA4 build counts, never in the readout's consented numbers
    r"\b14 click", r"\b5 key events?", r"\bfive key events?",
)


def _ld(html: str) -> dict:
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])


def _head_snippets(html: str) -> dict[str, str]:
    """What search results and link cards show without the page around them: the <title>, the
    meta description, og:title, og:description (and any twitter: title or description) and the
    JSON-LD headline and description, plus the name, description and serviceType of every @graph
    node (the offer pages keep their Service there)."""
    ld = _ld(html)
    snippets = {
        "title": re.search(r"<title>(.*?)</title>", html, re.S)[1],
        "description": _meta(html, "name", "description"),
        "og:title": _meta(html, "property", "og:title"),
        "og:description": _meta(html, "property", "og:description"),
        "twitter:title": _meta(html, "name", "twitter:title"),
        "twitter:description": _meta(html, "name", "twitter:description"),
        "ld:headline": ld.get("headline", ""),
        "ld:description": ld.get("description", ""),
    }
    for i, node in enumerate(ld.get("@graph", [])):
        for field in ("headline", "name", "description", "serviceType"):
            if isinstance(node.get(field), str):
                snippets[f"ld:{node.get('@type')}[{i}]:{field}"] = node[field]
    return {key: value for key, value in snippets.items() if value}


def _head_text(html: str) -> str:
    """Every head string a crawler or link card can show, plus the whole JSON-LD block."""
    ld = re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1]
    return " ".join([*_head_snippets(html).values(), ld])


def test_no_retired_mattress_central_figure(page):
    """Checked in the body text and in the head (title, meta, og, twitter and JSON-LD), where the
    committed version once carried "up 80%" and "45,879 times"."""
    html, text = page
    for where, content in (("body", text), ("head", _head_text(html))):
        for pattern in RETIRED_FIGURES:
            assert not re.search(pattern, content), (where, pattern)


# Every percentage, decimal and thousands figure the Mattress Central readout
# (mc-december-readout.md, 2026-12-12) states, copied here because CI does not have the file.
# 78% is the one derived figure: 17.1 / 9.6, checked above.
READOUT_FIGURES = {
    # non-branded table, Oct 13-29 / Oct 30-Dec 11 / Dec 1-11 2026 (readout lines 35-40)
    "9.6", "17.1", "15.2", "1,118", "3,163", "4,270", "11.8", "11.7", "12.2",
    "0.86%", "0.54%", "0.36%",
    # guides, Oct 30-Dec 11 2026 (lines 51, 63-68)
    "48,500", "2,693", "5.0", "2,979", "7.0", "6,667", "7.3", "2,190", "5.6", "2,993", "16.7",
    # top non-branded searches, Oct 30-Dec 11 2026 (lines 73-77; 9.6 is also a position there)
    "16.3", "6.1", "6.4", "9.4",
    # guide examples and Shopping listings, Oct 30-Dec 11 2026 (lines 82, 90-92)
    "11,679", "5,252", "3,413", "1,117", "4.8",
    # GA4, Dec 1-11 2026 and Oct 30-Nov 30 2026 (line 96)
    "69,000", "2.4%", "4,000", "16,900",
    # derived
    "78%",
}


def test_case_study_figures_all_come_from_the_readout():
    text = _text(CASE)
    figures = re.findall(r"\d+(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|\d+%", text)
    assert figures
    assert set(figures) <= READOUT_FIGURES, set(figures) - READOUT_FIGURES


@pytest.mark.parametrize("path", PAGES, ids=lambda p: str(p.relative_to(LANDING)))
def test_head_figures_all_come_from_the_readout(path):
    """A figure in a search snippet or link card must be a readout figure too."""
    for where, snippet in _head_snippets(path.read_text(encoding="utf-8")).items():
        figures = set(re.findall(r"\d+(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|\d+%", snippet))
        assert figures <= READOUT_FIGURES, (where, figures - READOUT_FIGURES)


def test_homepage_figures_all_come_from_the_readout():
    proof = HOME.read_text(encoding="utf-8")
    start = proof.index('<div class="proof"')
    section = proof[start:proof.index("</section>", start)]
    figures = re.findall(r"\d+(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|\d+%", section)
    assert figures
    assert set(figures) <= READOUT_FIGURES, set(figures) - READOUT_FIGURES


@pytest.mark.skipif(not os.environ.get("MC_READOUT"),
                    reason="the client readout is private; set MC_READOUT to its path to check the allowlist")
def test_readout_figures_allowlist_matches_the_readout():
    readout = Path(os.environ["MC_READOUT"]).read_text(encoding="utf-8")
    for figure in READOUT_FIGURES - {"78%"}:
        assert figure in readout, figure


def test_no_unsourced_cannmenus_traffic_figure(page):
    """~150k/month was on the old portfolio page but is in no source we hold; the 2024 deck says
    80k+ organic users a month, a Semrush estimate."""
    html, text = page
    for where in (text, _head_text(html)):
        assert not re.search(r"150,?000|150k", where, re.I)
    if "80,000+" in text:
        assert "Semrush" in text


def test_private_revenue_total_is_not_published(page):
    """The client's GA4 revenue total stays private."""
    html, _ = page
    assert "12,959" not in html and "12959" not in html


def test_no_client_order_amount_is_published(page):
    """The owners agreed to be named, not to their order amounts: the readout promised no sales
    totals or order amounts without their OK on each one. None is recorded yet."""
    html, _ = page
    for amount in ("2,972", "2972", "6,817", "6817", "2,492", "2492", "$678"):
        assert amount not in html


def test_no_rankings_held_claim(page):
    """Average position was about the same (11.8 to 11.7), but the searches behind it changed and
    Dec 1 to 11 was 12.2, so the pages say "about the same", never that rankings held."""
    html, _ = page
    assert not re.search(r"rankings held|held (its|their) (google )?rankings|held through|"
                         r"no drop|without losing google", html, re.I)


def test_case_study_says_what_the_average_position_does_not_prove():
    text = _text(CASE)
    assert "doesn't prove every old ranking held" in text
    assert "Dec 1 to 11, 2026 was 12.2" in text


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


OWNER_FIRST_NAMES = (r"\bSev\b", r"\bVince\b")


def _store_link(html: str) -> bool:
    return bool(re.search(rf'<a href="{re.escape(STORE_URL)}" rel="noopener">', html))


def test_case_study_names_the_store_at_its_named_url():
    """Owners' permission to be named confirmed by Vib on 2026-12-16."""
    html = CASE.read_text(encoding="utf-8")
    ld = _ld(html)
    assert ld["mainEntityOfPage"] == f"https://vibcreates.com{CASE_PATH}"
    assert ld["about"] == {"@type": "Organization", "name": "Mattress Central", "url": STORE_URL}
    text = _text(CASE)
    assert "Mattress Central" in text
    assert "independent Los Angeles mattress and furniture store" in text
    assert _store_link(html)
    assert not (LANDING / OLD_CASE_PATH.strip("/")).exists()


def test_case_study_head_and_h1_name_the_store():
    """The search snippet and link card name the store too, not only the body: a copy pass must
    not make the title, meta, og or JSON-LD headline anonymous again."""
    html = CASE.read_text(encoding="utf-8")
    snippets = _head_snippets(html)
    for key in ("title", "description", "og:title", "og:description", "ld:headline"):
        assert "Mattress Central" in snippets.get(key, ""), key
    h1 = re.search(r"<h1[^>]*>(.*?)</h1>", html, re.S)[1]
    assert "Mattress Central" in re.sub(r"<[^>]+>", "", h1)


def test_homepage_names_the_store():
    html = HOME.read_text(encoding="utf-8")
    start = html.index('<div class="proof"')
    proof = html[start:html.index("</section>", start)]
    assert "Mattress Central" in proof and _store_link(proof) and f'href="{CASE_PATH}"' in proof
    start = html.index('<div class="k">Recent work</div>')
    card = html[start:html.index("</section>", start)]
    assert "Mattress Central" in card and _store_link(card) and f'href="{CASE_PATH}"' in card
    start = html.index('<section id="about">')
    about = html[start:html.index("</section>", start)]
    assert "Mattress Central" in about and f'href="{CASE_PATH}"' in about


def test_article_real_example_names_the_store():
    """The real example names the store after its h2, links the store and the case study, and keeps
    only readout numbers (each with its window) plus the seasonality note."""
    html = ARTICLE.read_text(encoding="utf-8")
    start = html.index('<h2 id="real-example">')
    section = html[start:html.index("<h2", start + 1)]
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]+>", "", section))
    assert "Mattress Central" in text
    assert "a Los Angeles mattress and furniture store I helped move to Shopify in late October 2026" in text
    assert _store_link(section) and f'href="{CASE_PATH}"' in section
    figures = re.findall(r"\d+(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|\d+%", text)
    assert figures
    assert set(figures) <= READOUT_FIGURES, set(figures) - READOUT_FIGURES
    for window in ("Dec 1 to 11, 2026", "Oct 30 to Nov 30, 2026", "Oct 30 to Dec 11, 2026"):
        assert window in text
    assert "holiday season" in text and "direction, not proof" in text
    # No purchase, tap or form counts and no order amounts.
    assert not re.search(r"\b\d+ (online )?(orders?|purchases?|phone taps|call taps|form sends)\b", text)
    assert "$" not in text


def test_no_page_links_the_old_anonymous_path():
    for path in LANDING.rglob("*"):
        if path.suffix in (".html", ".xml", ".txt"):
            assert OLD_CASE_PATH not in path.read_text(encoding="utf-8"), path


def test_owners_first_names_are_not_published():
    for path in LANDING.rglob("*.html"):
        html = path.read_text(encoding="utf-8")
        for name in OWNER_FIRST_NAMES:
            assert not re.search(name, html), (path, name)


def test_homepage_links_case_and_article():
    html = HOME.read_text(encoding="utf-8")
    assert f'href="{CASE_PATH}"' in html
    assert 'href="/blog/shopify-ga4-discrepancy/"' in html
    assert 'href="/blog/google-shopping-free-listings/"' in html


def test_homepage_work_card_makes_no_unwindowed_search_claim():
    """The work card sits outside the proof strip's fine print, so it carries no lift or position
    claim; the search numbers live in the proof strip and case study with their windows."""
    html = HOME.read_text(encoding="utf-8")
    start = html.index('<div class="k">Recent work</div>')
    card = re.sub(r"\s+", " ", html[start:html.index("</section>", start)])
    assert not re.search(r"position|more often|found it|clicks", card, re.I)
    assert "Oct 30 to Dec 11, 2026" in card


def test_case_study_does_not_overstate_the_launch_work():
    """The readout gives one redirect example and dates call and form tracking from Nov 23, 2026."""
    text = _text(CASE)
    assert not re.search(r"every old (WordPress )?address|ranking checkpoints|day one|from day|lead stages|before launch to count",
                         text, re.I)
    assert "Nov 23, 2026" in text and "Oct 30, 2026" in text
    assert not re.search(r"trade your rankings|started landing|kept building", text, re.I)


BANNED_TREND_CLAIMS = re.compile(
    r"started landing|kept building|more people finding|78% more people|rankings held|"
    r"held (its|their) (google )?rankings|held through|no drop|without losing google", re.I)


def test_no_page_claims_trends_the_readout_lacks(page):
    """The readout shows window averages, not a trend, and not more people: +78% is clicks per day.
    Checked in the raw HTML, so the head, JSON-LD and body of every page are covered."""
    html, _ = page
    match = BANNED_TREND_CLAIMS.search(re.sub(r"\s+", " ", html))
    assert not match, match[0]


def test_case_study_shows_its_caveats():
    text = _text(CASE)
    for figure in ("0.86% (Oct 13 to 29, 2026)", "0.54% (Oct 30 to Dec 11, 2026)",
                   "0.36% (Dec 1 to 11, 2026)"):
        assert figure in text
    assert "season, not the site" in text and "direction, not proof" in text
    assert "only sees online purchases" in text
    assert 'href="/blog/shopify-ga4-discrepancy/"' in CASE.read_text(encoding="utf-8")
    # The readout promised Google search numbers and the one Shopping order, with no sales
    # totals, so no purchase or call counts.
    assert not re.search(r"\b7 online purchases|\b14 phone taps", text)


# ---- the Shopify vs GA4 article ---------------------------------------------------------------


def test_article_is_a_dated_article_by_vib():
    html = ARTICLE.read_text(encoding="utf-8")
    ld = _ld(html)
    assert ld["@type"] == "Article"
    assert ld["author"]["@id"] == "https://vibcreates.com/#vib"
    assert ld["datePublished"] == "2026-12-16"
    assert ld["mainEntityOfPage"] == "https://vibcreates.com/blog/shopify-ga4-discrepancy/"
    assert "<title>Shopify vs GA4 Revenue Gap? 8 Causes + a 10-Minute Check" in html


def test_article_drops_the_draft_hold_note():
    text = _text(ARTICLE)
    assert "HOLD" not in text and "anonymized" not in text.lower()


def test_article_keeps_order_counts_out_of_the_real_example():
    """The real example uses the readout's GA4 visit figures, not its order counts."""
    text = _text(ARTICLE)
    assert "4 online orders" not in text and "2 of them" not in text


# Wording checked word for word against the live help pages (ib_sales_review.md, ib_sales_final.md).
# Anything else from a help page is paraphrased without quotation marks until someone checks it.
VERIFIED_QUOTES = {
    "when there are no other channel rules that match",
    "automated scripts, commercial price scrapers, or headless browsers",
    "generate unengaged traffic spikes",
}


def test_article_quotes_only_verified_help_page_wording():
    text = _text(ARTICLE)
    long_quotes = {q.strip(" ,.") for q in re.findall(r'"([^"]*)"', text) if len(q) >= 25}
    assert long_quotes <= VERIFIED_QUOTES, long_quotes - VERIFIED_QUOTES


def test_article_publisher_is_a_full_node():
    """Google does not follow @id across pages, so the publisher carries its own type and name."""
    html = ARTICLE.read_text(encoding="utf-8")
    ld = _ld(html)
    assert ld["publisher"]["@type"] == "Organization"
    assert ld["publisher"]["name"] == "vibcreates"


def test_article_keeps_its_external_citations_as_links():
    html = ARTICLE.read_text(encoding="utf-8")
    for url in ("https://help.shopify.com/en/manual/reports-and-analytics/discrepancies",
                "https://support.google.com/analytics/answer/14009635",
                "https://support.google.com/analytics/answer/11161109",
                "https://help.shopify.com/en/manual/reports-and-analytics/google-analytics/exclude-referrer-domains",
                "https://support.google.com/analytics/answer/10327750",
                "https://help.shopify.com/en/manual/reports-and-analytics/discrepancies/sales-discrepancies",
                "https://support.google.com/analytics/answer/9756891",
                "https://support.google.com/analytics/answer/9888366",
                "https://support.google.com/analytics/answer/18765056"):
        assert f'href="{url}"' in html


def test_article_ends_with_a_tracked_email_cta():
    html = ARTICLE.read_text(encoding="utf-8")
    assert re.search(r'<a class="btn" href="mailto:[^"]+" data-cta="[a-z0-9-]+">', html)


# ---- the free Google Shopping listings article ----------------------------------------------------

SHOPPING_PATH = "/blog/google-shopping-free-listings/"


def test_shopping_article_is_a_dated_article_by_vib():
    html = SHOPPING.read_text(encoding="utf-8")
    ld = _ld(html)
    assert ld["@type"] == "Article"
    assert ld["author"]["@id"] == "https://vibcreates.com/#vib"
    assert ld["author"]["name"] == "Vibhav Gupta"
    assert ld["datePublished"] == "2026-12-17"
    assert ld["mainEntityOfPage"] == f"https://vibcreates.com{SHOPPING_PATH}"
    assert '<meta property="article:published_time" content="2026-12-17" />' in html
    assert '<time datetime="2026-12-17">' in html


def test_shopping_article_title_fits_a_search_result():
    title = re.search(r"<title>(.*?)</title>", SHOPPING.read_text(encoding="utf-8"), re.S)[1]
    assert len(unescape(title)) <= 65, unescape(title)
    assert "Google Shopping" in title and "Free" in title


def test_shopping_article_publisher_is_a_full_node():
    ld = _ld(SHOPPING.read_text(encoding="utf-8"))
    assert ld["publisher"]["@type"] == "Organization"
    assert ld["publisher"]["name"] == "vibcreates"


def test_shopping_article_keeps_its_external_citations_as_links():
    html = SHOPPING.read_text(encoding="utf-8")
    for url in ("https://blog.google/products-and-platforms/products/shopping/its-now-free-to-sell-on-google/",
                "https://support.google.com/merchants/answer/13889434",
                "https://support.google.com/merchants/answer/17252069",
                "https://support.google.com/merchants/answer/7052112",
                "https://help.shopify.com/en/manual/online-sales-channels/marketplaces/google/requirements",
                "https://support.google.com/merchants/answer/13693394",
                "https://support.google.com/merchants/answer/12158480",
                "https://support.google.com/merchants/answer/15310605",
                "https://support.google.com/business/answer/13738641",
                "https://support.google.com/merchants/answer/12159029",
                "https://support.google.com/analytics/answer/11479699",
                "https://support.google.com/merchants/answer/15191080"):
        assert f'href="{url}"' in html, url


def test_shopping_article_ends_with_a_tracked_email_cta():
    html = SHOPPING.read_text(encoding="utf-8")
    assert re.search(r'<a class="btn" href="mailto:[^"]+" data-cta="[a-z0-9-]+">', html)
    for href in ("/checkup/", "/tracking/", "/blog/shopify-ga4-discrepancy/"):
        assert f'href="{href}"' in html, href


def test_shopping_article_quotes_no_help_page_wording():
    """The help pages could not be opened from here, so the article paraphrases them: any quote
    is a short menu or report label, never a sentence lifted from Google or Shopify."""
    html = SHOPPING.read_text(encoding="utf-8")
    text = _text(SHOPPING)
    long_quotes = {q for q in re.findall("[\"\u201c](.*?)[\"\u201d]", text) if len(q) >= 25}
    assert not long_quotes, long_quotes
    assert not re.search("[\u2018\u2019\u201c\u201d]", html), "curly quotes can hide a lifted sentence"
    assert not re.search(r"<(?:blockquote|q)\b", html, re.I)


def test_shopping_article_promises_nothing_and_cites_no_client_numbers():
    """A how-to for store owners: no ranking or placement promise, and no Mattress Central or
    CannMenus figure (the readout's consent covers the case study, not this guide)."""
    html = SHOPPING.read_text(encoding="utf-8")
    text = _text(SHOPPING)
    for where in (text, " ".join(_head_snippets(html).values())):
        assert not _promises(where), _promises(where)
    for where in (text, _head_text(html)):
        assert not re.search(r"mattress\s*central|cann\s*menus", where, re.I)
        assert not set(re.findall(FIGURE, where)) & READOUT_FIGURES
    assert "Google Analytics 4 (GA4) is the current version" in text


def test_shopping_article_is_linked_from_the_homepage_and_sitemap():
    home = HOME.read_text(encoding="utf-8")
    start = home.index('<div class="k">Recent work</div>')
    card = home[start:home.index("</section>", start)]
    assert f'href="{SHOPPING_PATH}"' in card
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    assert (f"<loc>https://vibcreates.com{SHOPPING_PATH}</loc><lastmod>2026-12-17</lastmod>") in sitemap


def test_shopping_article_is_linked_from_the_related_pages():
    """The case study, the GA4 article and /tracking/ all name free Shopping listings, so each
    points readers to the how-to; the case study link sits in a line with no readout figure."""
    for path in (CASE, ARTICLE, TRACKING):
        assert f'href="{SHOPPING_PATH}"' in path.read_text(encoding="utf-8"), path
    case = CASE.read_text(encoding="utf-8")
    line = next(li for li in re.findall(r"<li>.*?</li>", case, re.S) if SHOPPING_PATH in li)
    assert not re.findall(FIGURE, line), line


# ---- the offer pages: /checkup/, /tracking/ and the free /chatgpt/ snapshot --------------------

OFFER_IDS = ("checkup", "tracking", "chatgpt")
FIGURE = r"\d+(?:,\d{3})+(?:\.\d+)?%?|\d+\.\d+%?|\d+%"
# Comma figures that are offer prices, not statistics; every one is a homepage price.
PRICE_FIGURES = {"2,500", "1,200", "2,400"}
# The one third-party figure the plan allows, on /chatgpt/ only, with its source.
BRIGHTLOCAL = {"45%"}
DESIGNRUSH = "https://news.designrush.com/ai-local-business-discovery-website-strategy"


def _graph(html: str) -> dict[str, dict]:
    return {node["@type"]: node for node in _ld(html)["@graph"]}


def _homepage_card(title: str) -> str:
    """The homepage offer card whose heading reads `title`."""
    html = HOME.read_text(encoding="utf-8")
    for card in re.findall(r'<article class="offer[^"]*">(.*?)</article>', html, re.S):
        h3 = re.sub(r"<[^>]+>", "", re.search(r"<h3>(.*?)</h3>", card, re.S)[1])
        if unescape(h3) == title:
            return card
    raise AssertionError(f"no homepage card for {title}")


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_is_a_service_by_vibcreates(path):
    """One Service node per page, provided by the homepage's #service node (a full node, since
    Google does not follow @id across pages), at the page's own canonical URL."""
    html = path.read_text(encoding="utf-8")
    service = _graph(html)["Service"]
    canonical = re.search(r'<link rel="canonical" href="([^"]+)"', html)[1]
    assert service["url"] == canonical
    assert service["@id"] == canonical + "#offer"
    provider = service["provider"]
    assert provider["@id"] == "https://vibcreates.com/#service"
    assert provider["@type"] == "ProfessionalService" and provider["name"] == "vibcreates"
    assert provider["founder"]["@id"] == "https://vibcreates.com/#vib"
    offers = service["offers"] if isinstance(service["offers"], list) else [service["offers"]]
    assert offers and all(o["@type"] == "Offer" and o["priceCurrency"] == "USD" for o in offers)


def _faq_pairs(html: str) -> list[tuple[str, str]]:
    pairs = re.findall(r"<details><summary>(.*?)</summary><p>(.*?)</p></details>", html, re.S)
    return [(unescape(re.sub(r"<[^>]+>", "", q)), unescape(re.sub(r"<[^>]+>", "", a)))
            for q, a in pairs]


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_faq_schema_matches_the_visible_faq(path):
    """Google wants FAQ markup to repeat what the reader sees, word for word and in order."""
    html = path.read_text(encoding="utf-8")
    visible = _faq_pairs(html)
    assert 3 <= len(visible) <= 5
    marked = [(q["name"], q["acceptedAnswer"]["text"]) for q in _graph(html)["FAQPage"]["mainEntity"]]
    assert marked == visible


def test_offer_prices_match_the_homepage():
    """Prices are the homepage's, in the JSON-LD and the text; no page invents another figure."""
    home_prices = set(re.findall(r"\$\d[\d,]*", _text(HOME)))
    for path, title, prices in (
        (CHECKUP, "Website & Google Checkup", {"950", "2500", "650"}),
        (TRACKING, "Know What's Bringing Customers In", {"1200", "2400"}),
    ):
        html = path.read_text(encoding="utf-8")
        assert {o["price"] for o in _graph(html)["Service"]["offers"]} == prices
        card = _homepage_card(title)
        text = _text(path)
        for price in prices:
            shown = f"${int(price):,}"
            assert shown in card and shown in text, (path.name, shown)
        assert set(re.findall(r"\$\d[\d,]*", text)) <= home_prices
    assert _graph(CHATGPT.read_text(encoding="utf-8"))["Service"]["offers"]["price"] == "0"
    assert "$" not in _text(CHATGPT) and "free" in _text(CHATGPT).lower()


def test_checkup_credit_and_founding_terms_match_the_homepage():
    card = re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", _homepage_card("Website & Google Checkup"))))
    text = _text(CHECKUP)
    assert "Founding price of $650 for my first three stores" in card
    assert "Founding price of $650 for my first three stores" in text
    assert "booked within 30 days" in card and "booked within 30 days" in text
    assert "45-minute" in card and "45-minute" in text


def _mattress_central_section(html: str) -> str:
    """The visible text from the first mention of Mattress Central in the body to the next h2:
    the one place on an offer page where readout numbers may appear."""
    body = html[html.index("<main>"):]
    if "Mattress Central" not in body:
        return ""
    start = body.index("Mattress Central")
    end = body.find("<h2", start)
    section = body[start:end if end != -1 else None]
    return re.sub(r"\s+", " ", unescape(re.sub(r"<[^>]+>", "", section)))


DATE = re.compile(r"\b(Jan|Feb|Mar|Apr|May|Jun|Jul|Aug|Sep|Oct|Nov|Dec) \d{1,2}(?: to \d{1,2})?\b|\b20\d\d\b")


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_figures_are_readout_figures_or_prices(path):
    """Readout figures appear only beside Mattress Central and their windows, so a readout number
    (4.8 is a Shopping position) can't be reused as a rating or any other claim."""
    html = path.read_text(encoding="utf-8")
    text = _text(path)
    figures = set(re.findall(FIGURE, text))
    allowed = READOUT_FIGURES | PRICE_FIGURES | (BRIGHTLOCAL if path == CHATGPT else set())
    assert figures <= allowed, figures - allowed
    section = _mattress_central_section(html)
    outside = text.replace(section, " ") if section else text
    stray = set(re.findall(FIGURE, outside)) & READOUT_FIGURES
    assert not stray, stray
    if figures & BRIGHTLOCAL:
        para = next(p for p in re.findall(r"<p>(.*?)</p>", html, re.S) if "45%" in p)
        assert f'href="{DESIGNRUSH}"' in para
        para = unescape(re.sub(r"<[^>]+>", "", para))
        for needed in ("BrightLocal", "2026", "as reported by DesignRush", "one survey"):
            assert needed in para, needed


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_mattress_central_numbers_are_readout_figures_or_dates(path):
    """Inside the Mattress Central section every number, bare integers too, is a readout figure,
    a date, or a duration; a count such as "14 click-to-call" has no place there."""
    section = _mattress_central_section(path.read_text(encoding="utf-8"))
    rest = re.sub(r"\b\d+-minute\b", " ", DATE.sub(" ", section))
    numbers = set(re.findall(r"\d+(?:,\d{3})*(?:\.\d+)?%?", rest))
    assert numbers <= READOUT_FIGURES, numbers - READOUT_FIGURES


NUMBER = (r"(?:\d[\d,]*|one|two|three|four|five|six|seven|eight|nine|ten|eleven|twelve|thirteen|"
          r"fourteen|fifteen|sixteen|seventeen|eighteen|nineteen|twenty|dozens of|hundreds of)")
COUNTS = re.compile(
    rf"\b{NUMBER} (?:more |new |online |tracked |phone |call |contact[- ]form )?"
    r"(?:orders?|purchases?|sales|taps|calls|forms?|form sends|visits|sessions?|"
    r"click-to-calls?|clicks?-to-call|key events?|events?|conversions?|leads?|buyers?)\b", re.I)
# Social proof the readout and plan never give: counts of clients, ratings, "trusted by".
SOCIAL_PROOF = re.compile(
    rf"\b{NUMBER}\+? (?:happy |local |other |more |satisfied )?(?:stores|clients|customers|"
    r"businesses|owners|brands|reviews)\b|\brated \d|\b\d(?:\.\d)? stars?\b|out of 5\b|"
    r"trusted by|testimonial", re.I)


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_claims_no_clients_or_ratings(path):
    """The founding offer's "my first three stores" is the one allowed number before "stores"."""
    text = _text(path).replace("my first three stores", "")
    html = json.dumps(_ld(path.read_text(encoding="utf-8")), ensure_ascii=False)
    for where in (text, html.replace("first three stores", "")):
        match = SOCIAL_PROOF.search(where)
        assert not match, match[0]


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_publishes_no_mattress_central_counts(path):
    """Readout numbers only: no order amounts, and no counts of orders, purchases, taps or forms."""
    text = _text(path)
    undated = DATE.sub(" ", text)  # "Oct 30, 2026) Visits and orders" is a date, not a count
    assert not COUNTS.search(undated), COUNTS.search(undated)[0]
    if "Mattress Central" in text:
        assert _store_link(path.read_text(encoding="utf-8"))
        assert f'href="{CASE_PATH}"' in path.read_text(encoding="utf-8")


JARGON = re.compile(r"\bSSR\b|canonical|\bMCP\b|attribution|GA4 events?", re.I)
PROMISES = re.compile(
    r"guarantee|#1\b|will rank|number one|top of (?:google|chatgpt|the results)|first page|"
    r"page one|rank(?:s|ed)? (?:first|#?1|higher|on top)|top spot|\bin \d+ days|"
    r"get(?:s|ting)? you (?:to|on|onto|into|ranked)|promise(?:s|d)? (?:you )?(?:rank|results|sales|"
    r"more|top|first|placement)", re.I)
NEGATED = re.compile(r"can't|cannot|won't|nobody|no one|\bnot\b|never|wary", re.I)


def _promises(text: str) -> list[str]:
    """Sentences that make a promise: questions ("Will this get me to the top of Google?") and
    denials ("I can't promise rankings") are how the pages say no, so they don't count."""
    sentences = re.split(r"(?<=[.!?])\s+", text)
    return [s for s in sentences
            if PROMISES.search(s) and not s.rstrip().endswith("?") and not NEGATED.search(s)]


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_speaks_plainly_and_promises_nothing(path):
    """Store owners read these pages: no engineering jargon, no ranking or placement promise."""
    html = path.read_text(encoding="utf-8")
    text = _text(path)
    headlines = " ".join([*_head_snippets(html).values(),
                          *re.findall(r"<h[1-3][^>]*>(.*?)</h[1-3]>", html, re.S)])
    ld = json.dumps(_ld(html), ensure_ascii=False)
    for where in (text, headlines, ld):
        assert not _promises(where), _promises(where)
    for where in (text, headlines):
        match = JARGON.search(where)
        assert not match, match[0]
    if "GA4" in text:
        assert "GA4 is the current version" in text


def test_checkup_page_targets_an_seo_audit_search():
    html = CHECKUP.read_text(encoding="utf-8")
    snippets = _head_snippets(html)
    assert "SEO audit" in snippets["title"] + snippets["description"]
    h1 = re.sub(r"<[^>]+>", "", re.search(r"<h1>(.*?)</h1>", html, re.S)[1])
    assert unescape(h1) == "Website & Google Checkup for local stores and Shopify shops."
    text = _text(CHECKUP)
    for item in ("How you show up on Google and Google Maps", "What ChatGPT says",
                 "Whether your online sales match Google Analytics", "Your top three competitors",
                 "The top three fixes, done by me inside the fee"):
        assert item in text, item


def test_checkup_proof_carries_its_windows_and_caveat():
    text = _text(CHECKUP)
    assert "78%" in text and "9.6 to 17.1 a day" in text
    assert "9.6 a day before launch (Oct 13 to 29, 2026)" in text
    assert "17.1 a day after (Oct 30 to Dec 11, 2026)" in text
    assert "season, not the site" in text and "direction, not proof" in text
    assert "a launch project, not a checkup" in text
    assert "Proof from my last store" not in text  # a client's store, not Vib's


def test_checkup_proof_claims_no_maps_work_at_mattress_central():
    """The readout's "what was done" list has no Google Maps or Google listing work; listing posts,
    photos and call counts are only in its "things to do next". So the proof section can't say
    the launch was Maps work."""
    section = _mattress_central_section(CHECKUP.read_text(encoding="utf-8"))
    assert section
    assert not re.search(r"Maps|Business Profile|Google listing|reviews", section), section


def test_offer_pages_say_when_the_owner_pays():
    """Plan section 2: the Checkup and the tracking setup are 100% upfront."""
    for path in (CHECKUP, TRACKING):
        html = path.read_text(encoding="utf-8")
        text = _text(path)
        assert "Paid in full up front, by invoice, before I start." in text, path.name
        steps = re.search(r"<ol>(.*?)</ol>", html, re.S)[1]
        assert "paid in full before I start" in steps, path.name
        assert steps.index("paid in full") < steps.index("Access" if path == TRACKING else "give me access")


def test_offer_pages_show_the_price_in_the_hero():
    """A phone reader sees the price before the first section, in the homepage's figures."""
    for path, line in ((CHECKUP, "Fixed price: $950 for a local store, $2,500 for an ecommerce shop."),
                       (TRACKING, "Fixed price: $1,200 for a local store, $2,400 for an ecommerce shop.")):
        html = path.read_text(encoding="utf-8")
        hero = unescape(re.sub(r"<[^>]+>", "", html[html.index("<h1"):html.index("<h2")]))
        assert line in re.sub(r"\s+", " ", hero), path.name


def test_checkup_explains_search_console_and_the_ecommerce_extra():
    text = _text(CHECKUP)
    first = text.index("Google Search Console")
    assert text[first:].startswith("Google Search Console (Google's free report on which searches show your site")
    assert "crawl" not in text.lower()
    assert "check of every page on your site for broken links and missing titles" in text


def test_tracking_page_dates_what_mattress_central_tracks():
    """The readout dates purchases from launch (Oct 30, 2026) and taps and forms from Nov 23, 2026."""
    html = TRACKING.read_text(encoding="utf-8")
    text = _text(TRACKING)
    assert "Online purchases, from launch day (Oct 30, 2026)" in text
    assert "Taps on the phone number, from Nov 23, 2026" in text
    assert "Contact-form sends, from Nov 23, 2026" in text
    assert "real money on ads" in text
    assert 'href="/blog/shopify-ga4-discrepancy/"' in html
    for item in ("Every call tap, form and online sale tied to where it came from",
                 "Shopify sales matched to Google Analytics", "A one-page Monday dashboard",
                 "A check-in after 30 days"):
        assert item in text, item
    assert "For a new setup, tracking is usually live in the first week." in text


def test_no_page_says_every_call_without_saying_call_tap():
    """Website tracking counts taps on the phone number; calls from the Google listing, walk-ins
    and phone orders aren't seen, so "every call" overclaims wherever it appears."""
    for path in PAGES:
        html = path.read_text(encoding="utf-8")
        assert not re.search(r"every call(?! tap)", html, re.I), path


def test_tracking_page_explains_its_labels_in_plain_words():
    text = _text(TRACKING)
    first = text.index('"Unassigned"')
    assert text[first:].startswith('"Unassigned" (Google Analytics\' label for "we don\'t know where this came from")')
    assert "your Google listing's dashboard (Google calls it your Business Profile)" in text
    assert not re.search(r"(?<!your )Google Business Profile", text)


def test_tracking_page_says_who_does_the_work():
    text = _text(TRACKING)
    assert "You work with me directly, not an account manager." in text
    assert "I founded CannMenus, a data company that gets tens of thousands of Google visitors a month" in text


def test_chatgpt_snapshot_is_a_free_emailed_request_with_no_sample():
    html = CHATGPT.read_text(encoding="utf-8")
    text = _text(CHATGPT)
    requests = re.findall(r'<a class="btn" href="(mailto:[^"]+)" data-cta="[a-z0-9-]+">', html)
    assert requests
    for href in requests:
        body = unquote(unescape(href))
        for field in ("Store name:", "Website:", "Area", "What you sell:"):
            assert field in body, field
    assert 'href="/checkup/"' in html
    assert "no sample on this page on purpose" in text
    # no made-up answer: the page never quotes ChatGPT naming a store
    assert not SAMPLE.search(text), SAMPLE.search(text)[0]
    assert "How to show up in ChatGPT" in re.search(r"<title>(.*?)</title>", html)[1]


SAMPLE = re.compile(r"ChatGPT (?:said|says|told|tells|recommend(?:s|ed)?|name[sd]?|list(?:s|ed)?|"
                    r"suggest(?:s|ed)?|pick(?:s|ed)?|rank(?:s|ed)?|put|puts|chose)\b[^.!\"]{0,40}?\"?\b[A-Z]")
# Quoted Google Analytics labels the pages explain; any other quote near ChatGPT is a template.
UI_LABELS = {"Unassigned"}


@pytest.mark.parametrize("path", OFFER_PAGES, ids=OFFER_IDS)
def test_offer_page_quotes_no_chatgpt_answer(path):
    """A quote near ChatGPT is a question template with [placeholders], never a sample answer."""
    text = _text(path)
    assert not SAMPLE.search(text), SAMPLE.search(text)[0]
    for sentence in re.split(r"(?<=[.!])\s+", text):
        if "ChatGPT" in sentence:
            for quote in re.findall(r'"([^"]*)"', sentence):
                assert "[" in quote or quote in UI_LABELS, quote


def test_no_page_offers_to_fix_reviews(page):
    """Reviews are asked for and replied to, never "fixed": that reads as review manipulation."""
    html, _ = page
    assert not re.search(r"\bfix\w*\b[^.]{0,40}\breviews\b", html, re.I)


def test_offer_pages_are_linked_from_the_site():
    """Homepage offer cards link their pages, the hero CTA stays the checkup lead, and the case
    study and article point readers to the offers."""
    home = HOME.read_text(encoding="utf-8")
    assert 'href="/checkup/"' in _homepage_card("Website & Google Checkup")
    assert 'href="/tracking/"' in _homepage_card("Know What's Bringing Customers In")
    assert 'href="/chatgpt/"' in home
    assert '<a class="btn" href="#contact" data-cta="hero-checkup">' in home
    catalog = {o["name"]: o for o in next(n for n in _ld(home)["@graph"] if n["@type"] == "ProfessionalService")
               ["hasOfferCatalog"]["itemListElement"]}
    for name, slug in (("Website & Google Checkup", "checkup"), ("Know What's Bringing Customers In", "tracking")):
        assert catalog[name]["url"] == f"https://vibcreates.com/{slug}/"
        assert catalog[name]["itemOffered"] == {"@id": f"https://vibcreates.com/{slug}/#offer"}
    for path in (CASE, ARTICLE, SHOPPING):
        html = path.read_text(encoding="utf-8")
        for href in ("/checkup/", "/tracking/", "/chatgpt/"):
            assert f'href="{href}"' in html, (path.name, href)
