"""Content checks for the vibcreates.com consulting pages: the homepage, /work/ case studies and /blog/.

Like test_landing_copy.py, each test pins a claim rule so a later copy pass cannot quietly
reintroduce an overclaim. Every Mattress Central number comes from the December readout the owners
received (mc-december-readout.md, dated 2026-12-12: Oct 13-29 vs Oct 30-Dec 11 2026, plus Dec 1-11
2026); its consent section promised to use only numbers from that readout, each with its date window
and the seasonality note. CannMenus figures come from its 2024 deck (Semrush estimate).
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
from html.parser import HTMLParser
from pathlib import Path

import pytest

LANDING = Path(__file__).resolve().parents[1] / "deploy/landing"
HOME = LANDING / "index.html"
CASE = LANDING / "work/mattress-central-shopify/index.html"
ARTICLE = LANDING / "blog/shopify-ga4-discrepancy/index.html"
PAGES = (HOME, CASE, ARTICLE)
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
    for loc in ("https://vibcreates.com/", f"https://vibcreates.com{CASE_PATH}",
                "https://vibcreates.com/blog/shopify-ga4-discrepancy/", "https://vibcreates.com/lab/"):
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


def _meta(html: str, attr: str, name: str) -> str:
    match = re.search(rf'<meta {attr}="{name}" content="([^"]*)"', html)
    return match[1] if match else ""


def test_head_snippets_follow_the_headline_rule(page):
    """Search snippets and link cards are read without the page around them, so a lift there
    carries the same numbers, windows and caveat the body does."""
    html, _ = page
    for snippet in (_meta(html, "name", "description"), _meta(html, "property", "og:description")):
        assert snippet
        if "78%" in snippet:
            assert "9.6 to 17.1" in snippet and "Oct 13 to 29, 2026" in snippet
            assert "Oct 30 to Dec 11, 2026" in snippet and "season" in snippet


@pytest.mark.parametrize("path", (CASE, ARTICLE), ids=("case", "article"))
def test_meta_description_fits_a_search_snippet(path):
    """Google cuts snippets off at about 155 to 160 characters."""
    assert len(_meta(path.read_text(encoding="utf-8"), "name", "description")) <= 160


def test_every_primary_button_is_a_tracked_lead(page):
    """The generate_lead listener only sees a[data-cta]; a solid .btn is always a lead path."""
    html, _ = page
    for tag in re.findall(r'<a class="btn"[^>]*>', html):
        assert re.search(r'data-cta="[a-z0-9-]+"', tag), tag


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
)


def _ld(html: str) -> dict:
    return json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', html, re.S)[1])


def _head_snippets(html: str) -> dict[str, str]:
    """What search results and link cards show without the page around them: the <title>, the
    meta description, og:title, og:description (and any twitter: title or description) and the
    JSON-LD headline and top-level description."""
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


@pytest.mark.parametrize("path", (HOME, CASE, ARTICLE), ids=("home", "case", "article"))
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
    _, text = page
    assert not re.search(r"150,?000|150k", text, re.I)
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
