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
The moving-to-Shopify guide (/blog/move-to-shopify-without-losing-google-traffic/) may say Vib moved
Mattress Central from WordPress to Shopify and link the case study, but it carries no readout number
and no claim about what happened to the store's rankings or traffic. Its slug is hyphenated, so it
does not trip the "without losing google" wording rule the page text still follows.
The ChatGPT guide (/blog/chatgpt-recommend-your-store/) names no client and prints no statistic. The
Shopify, Google and Microsoft pages it rests on could not be opened from the machine it was written
on (OpenAI's were checked on 2026-12-22), so it paraphrases, links each page, and words second-hand
facts as reports. It promises no place in ChatGPT's answers, describes ChatGPT's ads the way OpenAI's
help page does, and sends readers to the free /chatgpt/ snapshot without adding anything that page does not offer.
DB-free; it reads only the files.
"""

import csv
import json
import os
import re
from datetime import date, datetime, timezone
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
MIGRATION = LANDING / "blog/move-to-shopify-without-losing-google-traffic/index.html"
CHATGPT_GUIDE = LANDING / "blog/chatgpt-recommend-your-store/index.html"
WRITING = LANDING / "blog/index.html"
CHECKUP = LANDING / "checkup/index.html"
TRACKING = LANDING / "tracking/index.html"
CHATGPT = LANDING / "chatgpt/index.html"
OFFER_PAGES = (CHECKUP, TRACKING, CHATGPT)
PAGES = (HOME, CASE, ARTICLE, SHOPPING, MIGRATION, CHATGPT_GUIDE, WRITING, *OFFER_PAGES)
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
# Also the figure dash, the horizontal bar and the minus sign, which read as a dash on the page.
DASH_LIKE = "[%s]" % "".join(chr(c) for c in (0x2012, 0x2013, 0x2014, 0x2015, 0x2212))
DASH_ENTITY = re.compile(r"&(?:mdash|ndash|horbar|minus|#821[0-3]|#8722|#x201[2-5]|#x2212);?", re.I)


def test_no_en_or_em_dash(page):
    """Checked in the raw HTML and in the decoded JSON-LD, where an escaped \\u2014 hides, and
    after decoding entities: &mdash; and &#8212; reach the reader as a dash all the same."""
    html, text = page
    assert not re.search(DASHES, html)
    assert not re.search(DASHES, json.dumps(_ld(html), ensure_ascii=False))
    assert not DASH_ENTITY.search(html), DASH_ENTITY.search(html)[0]
    for where in (unescape(html), text):
        assert not re.search(DASH_LIKE, where)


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
    for path in PAGES:
        for href in re.findall(r'href="(/[^"#?]*)', path.read_text(encoding="utf-8")):
            target = LANDING / href.lstrip("/")
            if href.endswith("/") or href == "/":
                target = target / "index.html"
            assert target.exists(), f"{path.name}: {href} has no file behind it"


def test_link_fragments_point_at_an_id_that_exists():
    """The short-version boxes and the nav jump to ids (#launch, /#contact): renaming a heading id
    or mistyping a link would leave the jump dead without breaking any page."""
    ids = {path: {attrs["id"] for _, attrs in _tags(path.read_text(encoding="utf-8")) if "id" in attrs}
           for path in PAGES}
    for path in PAGES:
        for href in re.findall(r'href="((?:/[^"#?]*)?#[^"]+)"', path.read_text(encoding="utf-8")):
            target_path, fragment = href.split("#", 1)
            if not target_path:
                target = path
            else:
                target = LANDING / target_path.lstrip("/") / "index.html"
            assert target in ids, f"{path.name}: {href} points outside the checked pages"
            assert fragment in ids[target], f"{path.name}: {href} has no id behind it"


def test_sitemap_lists_the_consulting_pages():
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    for loc in ("https://vibcreates.com/", f"https://vibcreates.com{CASE_PATH}",
                "https://vibcreates.com/blog/", "https://vibcreates.com/blog/shopify-ga4-discrepancy/",
                "https://vibcreates.com/lab/",
                "https://vibcreates.com/blog/google-shopping-free-listings/",
                "https://vibcreates.com/blog/move-to-shopify-without-losing-google-traffic/",
                "https://vibcreates.com/blog/chatgpt-recommend-your-store/",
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
        # UTC, as CI runs: a date that is today in UTC is still tomorrow on a Pacific laptop at night
        assert date.fromisoformat(lastmod) <= datetime.now(timezone.utc).date(), lastmod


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


@pytest.mark.parametrize("path", (CASE, ARTICLE, SHOPPING, MIGRATION, CHATGPT_GUIDE, WRITING, *OFFER_PAGES),
                         ids=("case", "article", "shopping", "migration", "chatgpt-guide", "writing", "checkup",
                              "tracking", "chatgpt"))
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


# "without losing Google", and the same promise with a word slipped in: "without losing your
# Google traffic", "without losing any rankings". Spaces only, so the hyphenated slug of the
# moving-to-Shopify guide does not match.
WITHOUT_LOSING = r"without losing (?:(?:your|any|its|their) )?(?:google|(?:google )?(?:traffic|rankings?))"


def test_no_rankings_held_claim(page):
    """Average position was about the same (11.8 to 11.7), but the searches behind it changed and
    Dec 1 to 11 was 12.2, so the pages say "about the same", never that rankings held."""
    html, _ = page
    assert not re.search(r"rankings held|held (its|their) (google )?rankings|held through|"
                         r"no drop|" + WITHOUT_LOSING, html, re.I)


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
    assert 'href="/blog/move-to-shopify-without-losing-google-traffic/"' in html
    assert 'href="/blog/chatgpt-recommend-your-store/"' in html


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
    r"held (its|their) (google )?rankings|held through|no drop|" + WITHOUT_LOSING, re.I)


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


# ---- the page that lists the articles -------------------------------------------------------------


def test_writing_page_lists_every_article_newest_first():
    """The footers' "Writing" opens /blog/, so an article missing there is one few readers find. An
    article has the same title, date and description there as in its own head."""
    listed = re.findall(r'<li>\s*<h2><a href="([^"]+)">([^<]+)</a></h2>\s*<p>([^<]+)</p>.*?<time '
                        r'datetime="([^"]+)">([^<]+)</time>', WRITING.read_text(encoding="utf-8"), re.S)
    articles = []
    for path in (LANDING / "blog").glob("*/index.html"):
        html = path.read_text(encoding="utf-8")
        shown = re.search(r'<time datetime="([^"]+)">([^<]+)</time>', html).groups()
        assert _ld(html)["datePublished"] == shown[0]
        articles.append((f"/blog/{path.parent.name}/", _ld(html)["headline"],
                         _meta(html, "name", "description"), *shown))
    assert sorted(listed) == sorted(articles)
    dates = [published for *_, published, _ in listed]
    assert dates == sorted(dates, reverse=True)


def test_writing_page_data_for_search_engines_matches_its_list():
    """The page says the same thing twice: in the list a visitor reads and in the JSON-LD a search
    engine reads. A new article added to one and not the other would pass the test above."""
    html = WRITING.read_text(encoding="utf-8")
    ld = _ld(html)
    posts = [(post["url"], post["headline"], post["datePublished"]) for post in ld["blogPost"]]
    articles = []
    for path in (LANDING / "blog").glob("*/index.html"):
        article = _ld(path.read_text(encoding="utf-8"))
        articles.append((f"https://vibcreates.com/blog/{path.parent.name}/", article["headline"],
                         article["datePublished"]))
    assert sorted(posts) == sorted(articles)
    dates = [published for *_, published in posts]
    assert dates == sorted(dates, reverse=True)
    # one description, in the three places that carry it
    description = _meta(html, "name", "description")
    assert ld["description"] == description == _meta(html, "property", "og:description")


def test_every_page_with_a_footer_leads_to_the_writing_page(page):
    html, _ = page
    if '<link rel="canonical" href="https://vibcreates.com/blog/"' not in html:
        assert '<a href="/blog/">Writing</a>' in html[html.index("<footer>"):]


# ---- the moving-to-Shopify article ----------------------------------------------------------------

MIGRATION_PATH = "/blog/move-to-shopify-without-losing-google-traffic/"
REDIRECT_TEMPLATE_PATH = "/downloads/redirect-map-template.csv"
REDIRECT_TEMPLATE = LANDING / REDIRECT_TEMPLATE_PATH.lstrip("/")
# Shopify's English help page says addresses that start with these cannot be redirected.
UNREDIRECTABLE = ("/apps", "/application", "/cart", "/carts", "/orders", "/services")
# Not on the English help page as far as search excerpts show, but listed in a reply on Shopify's
# forum and on some translated versions of the page. WooCommerce's main shop page sits at /shop/.
REPORTED_UNREDIRECTABLE = ("/shop",)
SHOP_THREAD = "https://community.shopify.com/t/how-can-i-redirect-the-automatically-created-shop-page-to-my-homepage/125520"


def test_migration_article_is_a_dated_article_by_vib():
    html = MIGRATION.read_text(encoding="utf-8")
    ld = _ld(html)
    assert ld["@type"] == "Article"
    assert ld["author"]["@id"] == "https://vibcreates.com/#vib"
    assert ld["author"]["name"] == "Vibhav Gupta"
    assert ld["datePublished"] == "2026-12-22"
    assert date.fromisoformat(ld["dateModified"]) >= date.fromisoformat(ld["datePublished"])
    assert ld["mainEntityOfPage"] == f"https://vibcreates.com{MIGRATION_PATH}"
    assert '<meta property="article:published_time" content="2026-12-22" />' in html
    assert '<time datetime="2026-12-22">' in html


def test_migration_article_title_fits_a_search_result():
    title = re.search(r"<title>(.*?)</title>", MIGRATION.read_text(encoding="utf-8"), re.S)[1]
    assert len(unescape(title)) <= 65, unescape(title)
    assert "Shopify" in title and "Google" in title


def test_migration_article_publisher_is_a_full_node():
    ld = _ld(MIGRATION.read_text(encoding="utf-8"))
    assert ld["publisher"]["@type"] == "Organization"
    assert ld["publisher"]["name"] == "vibcreates"


def test_migration_article_keeps_its_external_citations_as_links():
    html = MIGRATION.read_text(encoding="utf-8")
    for url in ("https://developers.google.com/search/docs/crawling-indexing/site-move-with-url-changes",
                "https://support.google.com/webmasters/answer/9370220",
                "https://support.google.com/webmasters/answer/7440203",
                "https://support.google.com/webmasters/answer/7451001",
                "https://support.google.com/webmasters/answer/9008080",
                "https://support.google.com/business/answer/6218037",
                "https://support.google.com/analytics/answer/15884203",
                "https://support.google.com/analytics/answer/16424072",
                "https://help.shopify.com/en/manual/online-store/menus-and-links/url-redirect",
                "https://help.shopify.com/en/manual/migrating-to-shopify/url-redirect",
                "https://help.shopify.com/en/manual/migrating-to-shopify/migrating-from-woocommerce",
                "https://help.shopify.com/en/manual/promoting-marketing/seo/find-site-map",
                "https://help.shopify.com/en/manual/online-store/themes/password-page",
                "https://help.shopify.com/en/manual/domains/add-a-domain/connecting-domains/connect-domain-manual",
                "https://woocommerce.com/document/permalinks/",
                "https://www.screamingfrog.co.uk/seo-spider/pricing/"):
        assert f'href="{url}"' in html, url
    # A few inline, beside the facts that carry weight, not only in the Sources list.
    body = html[html.index("<h1"):html.index("<h2>Sources</h2>")]
    for url in ("https://developers.google.com/search/docs/crawling-indexing/site-move-with-url-changes",
                "https://help.shopify.com/en/manual/online-store/menus-and-links/url-redirect",
                "https://support.google.com/webmasters/answer/9370220",
                SHOP_THREAD,
                "https://www.searchenginejournal.com/google-crawling-indexing-recovery-timing-ranges/591829/",
                "https://changelog.shopify.com/posts/legacy-customer-accounts-are-now-deprecated"):
        assert f'href="{url}"' in body, url
    # ... and every source cited inline is in the Sources list too.
    sources = html[html.index("<h2>Sources</h2>"):]
    for url in set(re.findall(r'href="(https?://[^"]+)"', body)) - {STORE_URL, "https://search.google.com/test/rich-results"}:
        assert f'href="{url}"' in sources, url


def test_migration_article_ends_with_a_tracked_email_cta():
    html = MIGRATION.read_text(encoding="utf-8")
    assert re.search(r'<a class="btn" href="mailto:[^"]+" data-cta="article-migration-checkup">', html)
    for href in ("/checkup/", "/tracking/", "/blog/shopify-ga4-discrepancy/"):
        assert f'href="{href}"' in html, href


def test_migration_article_quotes_no_help_page_wording():
    """The help pages could not be opened from here, so the article paraphrases them: any quote
    is a short menu or report label, never a sentence lifted from Google or Shopify."""
    html = MIGRATION.read_text(encoding="utf-8")
    text = _text(MIGRATION)
    assert text.count('"') % 2 == 0, "an unpaired quote would pair up the wrong stretches of text"
    long_quotes = {q for q in re.findall("[\"\u201c](.*?)[\"\u201d]", text) if len(q) >= 25}
    assert not long_quotes, long_quotes
    assert not re.search("[\u2018\u2019\u201c\u201d]", html), "curly quotes can hide a lifted sentence"
    assert not re.search(r"<(?:blockquote|q)\b", html, re.I)


KEPT_CLAIMS = re.compile(
    r"(?:kept|keeps|held|holds|saved|lost no|didn't lose|did not lose) (?:all |every |any )?"
    r"(?:of )?(?:its |their |the |his |her )?(?:google )?(?:rankings?|traffic|visits|clicks|positions?)|"
    r"(?:rankings?|traffic|positions?) (?:was |were |all )?(?:held|kept|stayed|unchanged|intact)", re.I)


def test_migration_article_promises_nothing_and_cites_no_client_numbers():
    """A how-to for store owners: no ranking or traffic promise, and no Mattress Central or
    CannMenus figure (the readout's consent covers the case study, not this guide). It tells
    the reader up front that nobody can promise a result."""
    html = MIGRATION.read_text(encoding="utf-8")
    text = _text(MIGRATION)
    for where in (text, " ".join(_head_snippets(html).values())):
        assert not _promises(where), _promises(where)
    for where in (text, _head_text(html)):
        assert not re.search(r"cann\s*menus", where, re.I)
        assert not set(re.findall(FIGURE, where)) & READOUT_FIGURES
        assert not KEPT_CLAIMS.search(where), KEPT_CLAIMS.search(where)[0]
    assert not re.search(r"mattress\s*central", _head_text(html), re.I)
    assert "Nobody can promise" in text
    assert "Google Analytics 4 (GA4) is the current version" in text


# On this page a traffic promise is naturally a denial ("you won't lose any traffic"), which the
# shared _promises() check lets through as a "no". So the guide gets its own list with no exemption
# for negatives. It stays on this page: the case study and the Shopping guide use some of these
# words honestly ("It won't guarantee sales"). A word list cannot be complete, so a person still
# reads new copy for promises it does not name.
TRAFFIC_PROMISES = re.compile(
    r"guarantee|"
    r"(?:won't|will not|don't|do not|never|no) (?:lose|drop|dip|loss)\w*\b[^.]{0,40}(?:traffic|rankings?|visits|clicks|sales)|"
    r"(?:traffic|rankings?|visits|clicks|sales) (?:will not|won't|did not|didn't|do not|don't) (?:drop|fall|dip|change)|"
    r"(?:will|you'll) keep (?:all |every )?(?:of )?your (?:google )?(?:traffic|rankings?|visits|clicks)|"
    r"(?:lose|loses|losing|lost) (?:no|zero) (?:google )?(?:traffic|rankings?|visits|clicks|sales)", re.I)


def test_migration_article_makes_no_traffic_promise_even_as_a_denial():
    html = MIGRATION.read_text(encoding="utf-8")
    for where in (_text(MIGRATION), _head_text(html)):
        match = TRAFFIC_PROMISES.search(where)
        assert not match, match[0]
    for promise in ("I guarantee you won't lose any Google traffic.", "Follow this and you won't lose any traffic.",
                    "Do this and your traffic will not drop.", "Follow this and you will keep all of your traffic.",
                    "At the last store I moved, search visits did not fall.", "Lose no traffic."):
        assert TRAFFIC_PROMISES.search(promise), promise
    assert re.search(WITHOUT_LOSING, "move without losing your Google traffic", re.I)
    assert re.search(WITHOUT_LOSING, "move without losing Google visibility", re.I)
    assert not re.search(WITHOUT_LOSING, MIGRATION_PATH, re.I)


# Every number the guide prints, so a new one (a client result, a made-up statistic) has to be
# added here on purpose: the byline date (22, 2026), the first 30 days, 301 and 404, the 500 free
# crawler addresses, the 1,000-row export, Search Console's 16 months, the 48 hours for a domain
# and its certificate, the ?p=123 example and the 4 of Google Analytics 4.
MIGRATION_NUMBERS = {"1,000", "123", "16", "2026", "22", "30", "301", "4", "404", "48", "500"}


def test_migration_article_prints_only_its_known_numbers():
    numbers = set(re.findall(r"(?<![A-Za-z])\d+(?:,\d{3})*(?:\.\d+)?%?", _text(MIGRATION)))
    assert numbers <= MIGRATION_NUMBERS, numbers - MIGRATION_NUMBERS


def test_migration_article_names_the_store_once_with_no_number_or_result():
    """The guide may say Vib did this move for Mattress Central and link the case study. It gives
    no number, date window or result for the store, and says nothing about what its rankings or
    traffic did: those live in the case study with their windows and caveats."""
    html = MIGRATION.read_text(encoding="utf-8")
    body = html[html.index("<main>"):html.index("</main>")]
    mentions = [p for p in re.findall(r"<(?:p|li|summary|td|h[1-6])\b[^>]*>(.*?)</(?:p|li|summary|td|h[1-6])>",
                                      body, re.S) if re.search(r"mattress\s*central", p, re.I)]
    assert len(mentions) == 1, mentions
    assert len(re.findall(r"mattress\s*central", _text(MIGRATION), re.I)) == 1
    para = mentions[0]
    assert _store_link(para) and f'href="{CASE_PATH}"' in para
    shown = unescape(re.sub(r"<[^>]+>", "", para))
    assert "an independent Los Angeles mattress and furniture store" in shown
    assert "from WordPress to Shopify" in shown
    assert not re.search(r"\d", shown), shown
    assert not re.search(r"rank|traffic|clicks|position|visits|percent|more often|grew|rose|lift", shown, re.I), shown
    # No date window either, spelled out or not ("in late October"). "May" only as the month.
    assert not re.search(r"\b(?:January|February|March|April|June|July|August|September|October|November|"
                         r"December|Jan|Feb|Mar|Apr|Jun|Jul|Aug|Sept?|Oct|Nov|Dec)\b|\bMay \d|\bin May\b", shown), shown
    assert not re.search(r"\b(?:late|early|mid)\b|\bweeks?\b|\bmonths?\b", shown, re.I), shown


def test_migration_article_explains_its_jargon_in_plain_words():
    """Store owners read this, so each term is explained where it first appears."""
    text = _text(MIGRATION)
    first = text.index("Search Console")
    assert text[first - len("Google "):].startswith(
        "Google Search Console (Google's free report on which searches show your site)")
    for term, explained in (("redirect", "A redirect is a forwarding address for a web page"),
                            ("301", "the kind called a 301"),
                            ("404", "page-not-found error, also called a 404"),
                            ("sitemap", "A sitemap is a file that lists a site's pages for search engines"),
                            ("crawler", "A crawler is a program that follows every link on a site"),
                            ("DNS", "DNS is the setting at your domain company")):
        start = text.index(explained)
        # the term's first use is inside its explanation, or in the sentence leading into it
        assert start - 60 <= text.index(term) <= start + len(explained), term
    assert text.index("A redirect is a forwarding address") < text.index("the kind called a 301")


def test_migration_article_leaves_out_what_could_not_be_confirmed():
    """Figures the research flagged as wrong for this case or unconfirmed stay out: the 180 days
    of the Change of Address page (a domain change, not a platform switch), a hop count for
    redirect chains (sources disagree), Shopify's redirect limits, a printed IP address (the
    admin shows the current one) and directory "NAP" advice Google never gave."""
    html = MIGRATION.read_text(encoding="utf-8")
    text = _text(MIGRATION)
    assert not re.search(r"\b180\b|\bhops?\b|100,000|20,000,000|\bNAP\b|\d+\.\d+\.\d+\.\d+", text)
    assert "generally for at least a year" in text
    assert "My own rule of thumb, not Google's" in text
    # Reported by store owners, not confirmed by Shopify: said as a report, with its source.
    for claim, source in (("question mark", "https://community.shopify.com/t/how-can-i-successfully-redirect-my-old-php-urls-to-new-shopify-urls/203489"),
                          ("drops the final slash", "https://community.shopify.com/t/url-mit-slash-endung-zu-shopify-url-weiterleiten/219757")):
        item = next(li for li in re.findall(r"<li>.*?</li>", html, re.S) if claim in li)
        assert "Store owners" in item and "report" in item and f'href="{source}"' in item, claim
    # /shop is not on the English help page: it is credited to the forum reply, never to the help page.
    item = next(li for li in re.findall(r"<li>.*?</li>", html, re.S) if "<code>/shop</code>" in li)
    listed, reported = item.split("<code>/shop</code>")[0], item.split("<code>/services</code>", 1)[1]
    assert all(f"<code>{prefix}</code>" in listed for prefix in UNREDIRECTABLE)
    assert "forum" in reported and f'href="{SHOP_THREAD}"' in reported
    assert "I haven't seen Shopify say" in item
    # Passwords: new Shopify stores sign customers in with an emailed code, so nobody sets one.
    assert "one-time code" in text and not re.search(r"set a new (?:one|password)", text)


def test_migration_article_is_linked_from_the_homepage_and_sitemap():
    home = HOME.read_text(encoding="utf-8")
    start = home.index('<div class="k">Recent work</div>')
    card = home[start:home.index("</section>", start)]
    assert f'href="{MIGRATION_PATH}"' in card
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    assert (f"<loc>https://vibcreates.com{MIGRATION_PATH}</loc><lastmod>2026-12-22</lastmod>") in sitemap


def test_migration_article_is_linked_from_the_case_study():
    """The case study's launch bullet points readers to the how-to, in a line with no figure,
    and the guide links back."""
    case = CASE.read_text(encoding="utf-8")
    line = next(li for li in re.findall(r"<li>.*?</li>", case, re.S) if MIGRATION_PATH in li)
    assert "A safe launch" in line
    assert not re.findall(FIGURE, line) and not re.search(r"\d", re.sub(r"<[^>]+>", "", line)), line
    assert f'href="{CASE_PATH}"' in MIGRATION.read_text(encoding="utf-8")


def test_migration_article_is_linked_from_the_related_pages():
    """The GA4 article and /tracking/ both mention the store's move to Shopify, so each points
    readers to the how-to. The link sits in its own paragraph with no figure and no store name:
    the guide is never paired with a Mattress Central result."""
    for path in (ARTICLE, TRACKING):
        html = path.read_text(encoding="utf-8")
        para = next(p for p in re.findall(r"<p\b[^>]*>.*?</p>", html, re.S) if MIGRATION_PATH in p)
        shown = unescape(re.sub(r"<[^>]+>", "", para))
        assert not re.search(r"\d", shown), shown
        assert not re.search(r"mattress\s*central", shown, re.I), shown

# ---- the ChatGPT guide ----------------------------------------------------------------------------

CHATGPT_GUIDE_PATH = "/blog/chatgpt-recommend-your-store/"
# The official help and documentation pages the guide rests on. OpenAI's were checked on 2026-12-22; the
# others could not be opened, so each fact is paraphrased and its page is linked for the reader.
CHATGPT_GUIDE_SOURCES = (
    "https://help.openai.com/en/articles/9237897-searching-the-web-with-chatgpt",
    "https://openai.com/index/introducing-chatgpt-search/",
    "https://openai.com/transparency-and-content-moderation/",
    "https://developers.openai.com/api/docs/bots",
    "https://openai.com/index/introducing-businesses-chatgpt/",
    "https://openai.com/business/businesses-in-chatgpt/",
    "https://help.openai.com/en/articles/20001635-setting-up-your-business-on-chatgpt",
    "https://openai.com/policies/businesses-in-chatgpt-terms/",
    "https://help.openai.com/en/articles/6825453-chatgpt-release-notes",
    "https://openai.com/index/testing-ads-in-chatgpt/",
    "https://help.openai.com/en/articles/20001047",
    "https://help.openai.com/en/articles/11128490-shopping-with-chatgpt-search",
    "https://help.openai.com/en/articles/20001241-shopping-from-shopify-merchants-in-chatgpt",
    "https://help.openai.com/en/articles/10093903-chatgpt-search-for-enterprise-and-edu",
    "https://help.shopify.com/en/manual/online-sales-channels/agentic-storefronts/chatgpt",
    "https://help.shopify.com/en/manual/shopify-catalog/requirements",
    "https://help.shopify.com/en/manual/online-sales-channels/agentic-storefronts/products",
    "https://changelog.shopify.com/posts/manage-whether-ai-agents-can-buy-your-products-for-shoppers-through-chatgpt",
    "https://help.shopify.com/en/manual/promoting-marketing/seo/editing-robots-txt",
    "https://help.shopify.com/en/manual/promoting-marketing/seo/find-site-map",
    "https://www.bing.com/webmasters/help/add-and-verify-site-12184f8b",
    "https://www.bing.com/forbusiness/help/syncGoogleBusinessProfile",
    "https://support.google.com/analytics/answer/9756891",
)
# Not official pages: press reporting and a third-party guide, each cited as a report.
YELP_REPORT = "https://finance.yahoo.com/media-advertising/articles/exclusive-yelp-deal-pushes-local-130005436.html"
UTM_WRITE_UP = "https://precisian.io/blog/en/posts/utm-source-chatgpt-com/"
ADS_HELP = "https://help.openai.com/en/articles/20001047"


def _guide_blocks(marker: str) -> list[str]:
    """The guide's paragraphs and list items that contain `marker`, as raw HTML."""
    html = CHATGPT_GUIDE.read_text(encoding="utf-8")
    return [block for block in re.findall(r"<(?:p|li)\b[^>]*>.*?</(?:p|li)>", html, re.S) if marker in block]


def test_chatgpt_guide_is_a_dated_article_by_vib():
    html = CHATGPT_GUIDE.read_text(encoding="utf-8")
    ld = _ld(html)
    assert ld["@type"] == "Article"
    assert ld["author"]["@id"] == "https://vibcreates.com/#vib"
    assert ld["author"]["name"] == "Vibhav Gupta"
    assert ld["datePublished"] == "2026-12-22"
    assert date.fromisoformat(ld["dateModified"]) >= date.fromisoformat(ld["datePublished"])
    assert ld["mainEntityOfPage"] == f"https://vibcreates.com{CHATGPT_GUIDE_PATH}"
    assert '<meta property="article:published_time" content="2026-12-22" />' in html
    assert '<time datetime="2026-12-22">' in html
    h1 = unescape(re.sub(r"<[^>]+>", "", re.search(r"<h1>(.*?)</h1>", html, re.S)[1]))
    assert h1 == ld["headline"] + "." == _meta(html, "property", "og:title") + "."


def test_chatgpt_guide_title_fits_a_search_result():
    """Its own search phrase: the free snapshot page already holds "How to show up in ChatGPT"."""
    title = re.search(r"<title>(.*?)</title>", CHATGPT_GUIDE.read_text(encoding="utf-8"), re.S)[1]
    assert len(unescape(title)) <= 65, unescape(title)
    assert "ChatGPT" in title and "Store" in title and "Recommended" in title
    assert "show up in ChatGPT" not in title


def test_chatgpt_guide_publisher_is_a_full_node():
    ld = _ld(CHATGPT_GUIDE.read_text(encoding="utf-8"))
    assert ld["publisher"]["@type"] == "Organization"
    assert ld["publisher"]["name"] == "vibcreates"


def test_chatgpt_guide_links_each_source_it_cites_and_the_snapshot():
    html = CHATGPT_GUIDE.read_text(encoding="utf-8")
    for url in (*CHATGPT_GUIDE_SOURCES, YELP_REPORT, UTM_WRITE_UP):
        assert f'href="{url}"' in html, url
    # Beside the fact it supports, not only in the Sources list.
    body = html[html.index("<h1"):html.index("<h2>Sources</h2>")]
    for url in (*CHATGPT_GUIDE_SOURCES, YELP_REPORT, UTM_WRITE_UP):
        assert f'href="{url}"' in body, url
    # ... and every source cited inline is in the Sources list too.
    sources = html[html.index("<h2>Sources</h2>"):]
    for url in set(re.findall(r'href="(https?://[^"]+)"', body)):
        assert f'href="{url}"' in sources, url
    # Only the pages the guide rests on: a source nobody cites in the text has no place in the list.
    cited = set(re.findall(r'href="(https?://[^"]+)"', sources))
    assert cited == {*CHATGPT_GUIDE_SOURCES, YELP_REPORT, UTM_WRITE_UP}, cited
    # The free snapshot is offered where the reader does the check, not only at the end.
    check = body[body.index('<h2 id="check">'):body.index('<h2 id="crawler">')]
    assert 'href="/chatgpt/"' in check


def test_chatgpt_guide_ends_with_a_tracked_snapshot_request():
    """One primary button, and it sends the same email the snapshot page's own buttons do."""
    html = CHATGPT_GUIDE.read_text(encoding="utf-8")
    requests = re.findall(r'<a class="btn" href="(mailto:[^"]+)" data-cta="article-chatgpt-snapshot">', html)
    assert len(requests) == 1
    on_offer_page = set(re.findall(r'<a class="btn" href="(mailto:[^"]+)" data-cta="[a-z0-9-]+">',
                                   CHATGPT.read_text(encoding="utf-8")))
    assert on_offer_page == set(requests)
    body = unquote(unescape(requests[0]))
    for field in ("Store name:", "Website:", "Area", "What you sell:"):
        assert field in body, field
    main = html[html.index("<main>"):html.index("</main>")]
    assert len(re.findall(r'<a class="btn"', main)) == 1
    for href in ("/checkup/", "/tracking/", "/chatgpt/", "/blog/shopify-ga4-discrepancy/",
                 "/blog/google-shopping-free-listings/"):
        assert f'href="{href}"' in main, href


def test_chatgpt_guide_offers_only_what_the_snapshot_page_offers():
    """The snapshot is free, by email, with no logins; the page states no delivery time and shows
    no sample, so the guide adds neither. Prices live on the offer pages, not here."""
    text = _text(CHATGPT_GUIDE)
    offer = _text(CHATGPT)
    for phrase in ("three practical things to fix", "No logins, no access to your accounts, no payment"):
        assert phrase in text, phrase
    assert "No logins, no access to your accounts, no payment." in offer
    assert "Three practical things to fix" in offer
    assert "free ChatGPT snapshot" in text
    assert "$" not in text
    assert not re.search(r"business days?|within \d+|\b(?:same|next) day\b|hours? later", text, re.I)
    assert not SAMPLE.search(text), SAMPLE.search(text)[0]


def test_chatgpt_guide_quotes_no_help_page_wording_and_no_chatgpt_answer():
    """The guide paraphrases the help pages, which change often. The example
    questions are templates with [placeholders], never an answer that names a store."""
    html = CHATGPT_GUIDE.read_text(encoding="utf-8")
    text = _text(CHATGPT_GUIDE)
    assert text.count('"') % 2 == 0, "an unpaired quote would pair up the wrong stretches of text"
    long_quotes = {q for q in re.findall("[\"\u201c](.*?)[\"\u201d]", text) if len(q) >= 25}
    assert not long_quotes, long_quotes
    assert not re.search("[\u2018\u2019\u201c\u201d]", html), "curly quotes can hide a lifted sentence"
    assert not re.search(r"<(?:blockquote|q)\b", html, re.I)
    for sentence in re.split(r"(?<=[.!])\s+", text):
        if "ChatGPT" in sentence:
            for quote in re.findall(r'"([^"]*)"', sentence):
                assert "[" in quote, quote
    questions = re.findall(r"<li>([^<]*\[[^<]*)</li>", html)
    assert len(questions) >= 2 and all(q.endswith("?") for q in questions), questions


def test_chatgpt_guide_makes_no_guarantee_and_cites_no_client():
    """No promise of a recommendation, a ranking, traffic or sales, in the text or the head: the
    words "guarantee" and "promise" appear only where the guide says nobody can. No client is
    named, and no client or survey figure is reused."""
    html = CHATGPT_GUIDE.read_text(encoding="utf-8")
    text = _text(CHATGPT_GUIDE)
    for where in (text, " ".join(_head_snippets(html).values())):
        assert not _promises(where), _promises(where)
    for sentence in re.split(r"(?<=[.!?])\s+", text):
        if re.search(r"guarantee|promise|for sure|certain to", sentence, re.I):
            assert NEGATED.search(sentence), sentence
    head = _head_text(html)
    assert not re.search(r"guarantee|promise", head, re.I)
    for where in (text, head):
        assert not re.search(r"mattress\s*central|cann\s*menus", where, re.I)
        assert not set(re.findall(FIGURE, where)) & (READOUT_FIGURES | BRIGHTLOCAL)
        assert not KEPT_CLAIMS.search(where), KEPT_CLAIMS.search(where)[0]
        assert not SOCIAL_PROOF.search(where), SOCIAL_PROOF.search(where)[0]
    assert "Nobody can promise that ChatGPT will recommend your store" in text
    assert "does not guarantee a better place in its answers or more sales" in text
    assert "It can't promise you a place in the answers, and neither can I." in text
    assert "Google Analytics 4 (GA4) is the current version" in text


def test_chatgpt_guide_describes_ads_the_way_openai_does():
    """A paid product exists: ads. The guide says so, beside OpenAI's own help page, and repeats
    OpenAI's position that an ad is labeled, apart from the answer and has no say over it."""
    (item,) = _guide_blocks("Paying for a recommendation")
    assert f'href="{ADS_HELP}"' in item
    shown = unescape(re.sub(r"<[^>]+>", "", item))
    for said in ("ChatGPT does have ads", "OpenAI's help page says", "labeled", "shown apart from the answer",
                 "ads do not influence ChatGPT's answers",
                 "advertisers have no ability to shape, rank or alter them", "You can't buy the answer."):
        assert said in shown, said
    # No rollout detail the sources disagree on: no country count, no later dates.
    assert not re.search(r"\bcountries\b|\bEurope\b|\bIndia\b|advertisers have used", _text(CHATGPT_GUIDE))


# Every number the guide prints, so a statistic cannot slip in: the byline date (22, 2026, and the
# year again in "as of December 2026"), the 24 hours OpenAI gives for a robots.txt change, and the
# 4 of Google Analytics 4.
CHATGPT_GUIDE_NUMBERS = {"2026", "22", "24", "4"}


def test_chatgpt_guide_prints_only_its_known_numbers():
    numbers = set(re.findall(r"(?<![A-Za-z])\d+(?:,\d{3})*(?:\.\d+)?%?", _text(CHATGPT_GUIDE)))
    assert numbers <= CHATGPT_GUIDE_NUMBERS, numbers - CHATGPT_GUIDE_NUMBERS
    assert "%" not in _text(CHATGPT_GUIDE)


def test_chatgpt_guide_explains_its_jargon_in_plain_words():
    """Store owners read this, so each term is explained where it first appears."""
    text = _text(CHATGPT_GUIDE)
    first = text.index("OpenAI")
    assert text[first:].startswith("OpenAI, the company that makes ChatGPT")
    first = text.index("Search Console")
    assert text[first - len("Google "):].startswith(
        "Google Search Console (Google's free report on which searches show your site)")
    first = text.index("Business Profile")
    assert text[first - len("Google "):].startswith(
        "Google Business Profile (your store's listing on Google Search and Maps)")
    for term, explained in (("crawler", "A crawler is a program that visits web pages and reads them"),
                            ("OAI-SearchBot", "The one that matters here is called OAI-SearchBot"),
                            ("robots.txt", "a small text file called robots.txt"),
                            ("GPTBot", "That's OpenAI's crawler for training its AI models"),
                            ("beta", "a beta, meaning it's still being tested"),
                            ("Business Hub", "a page called Business Hub"),
                            ("agentic", "agentic storefronts, its name for selling through AI assistants"),
                            ("product feed", "a product feed, a file that lists your products"),
                            ("structured data", "special code on product pages, called schema or structured data"),
                            ("sitemap", "your sitemap, the file that lists your site's pages"),
                            ("GA4", "Google Analytics 4 (GA4) is the current version of Google Analytics"),
                            ("utm_source", "adds a short label to the links people click: utm_source=chatgpt.com")):
        start = text.index(explained)
        # the term's first use is inside its explanation, or in the sentence leading into it
        assert start - 60 <= text.index(term) <= start + len(explained), term


def test_chatgpt_guide_words_what_could_not_be_confirmed_as_a_report():
    """Facts that rest on search excerpts or other people's posts are dated, hedged or credited,
    and the ones the research could not settle stay out."""
    text = _text(CHATGPT_GUIDE)
    assert "Everything here is as of December 2026" in text
    # The link label: quoted second-hand, and said to be unconfirmed.
    (para,) = _guide_blocks("utm_source=chatgpt.com</code>")
    assert "as other guides quote it" in para and "I couldn't confirm" in para
    assert f'href="{UTM_WRITE_UP}"' in para
    # The FAQ's address reportedly opens a different page since late 2026, so it is not linked.
    assert "articles/12627856" not in CHATGPT_GUIDE.read_text(encoding="utf-8")
    # Yelp's data deal is press reporting, credited to the outlet.
    (para,) = _guide_blocks("Axios reported")
    assert f'href="{YELP_REPORT}"' in para and "press reporting, not an OpenAI statement" in para
    # Bing is a guess, and said to be one.
    (para,) = _guide_blocks("names Bing outright")
    assert "sensible guess" in para
    assert "Nothing from OpenAI or Microsoft says a Bing listing puts a store into ChatGPT's answers" in para
    # Google's review policy forbids asking only happy customers.
    (para,) = _guide_blocks("On reviews:")
    assert "whatever they thought" in para and "happy" not in para
    for hedge in ("I haven't found an OpenAI page that explains why",
                  "That's my suggestion, not OpenAI's",
                  "That's my reasoning, not a rule OpenAI has published",
                  "I haven't found a price for claiming on OpenAI's pages",
                  "I haven't seen OpenAI say that ChatGPT reads it",
                  "I found no OpenAI page that says so",
                  "That one is new, so expect it to change"):
        assert hedge in text, hedge
    # Left out: sources contradict each other, or nothing official was found.
    assert not re.search(r"Foursquare|Instant Checkout|Apple Maps|Tripadvisor|llms\.txt|\bfee of\b|percent", text, re.I)
    assert not re.search(r"ChatGPT (?:uses|runs on|is powered by|relies on) Bing", text, re.I)
    assert not re.search(r"\b(?:most|half of|millions of|one in \w+) (?:shoppers|people|customers|consumers|americans)\b",
                         text, re.I)


def test_chatgpt_guide_is_linked_from_the_homepage_and_sitemap():
    home = HOME.read_text(encoding="utf-8")
    start = home.index('<div class="k">Recent work</div>')
    card = home[start:home.index("</section>", start)]
    assert f'href="{CHATGPT_GUIDE_PATH}"' in card
    sitemap = (LANDING / "sitemap.xml").read_text(encoding="utf-8")
    changed = _ld(CHATGPT_GUIDE.read_text(encoding="utf-8"))["dateModified"]
    assert f"<loc>https://vibcreates.com{CHATGPT_GUIDE_PATH}</loc><lastmod>{changed}</lastmod>" in sitemap


def test_chatgpt_guide_is_linked_from_the_snapshot_page():
    """The free snapshot is the done-for-you version of the guide's check, so the snapshot page
    points do-it-yourself readers to the guide. The link sits in its own paragraph, outside the
    FAQ (whose wording the FAQ markup repeats), with no figure and no store name."""
    html = CHATGPT.read_text(encoding="utf-8")
    para = next(p for p in re.findall(r"<p\b[^>]*>.*?</p>", html, re.S) if CHATGPT_GUIDE_PATH in p)
    assert "<details>" not in para and "45%" not in para
    shown = unescape(re.sub(r"<[^>]+>", "", para))
    assert not re.search(r"\d", shown), shown
    assert not re.search(r"mattress\s*central", shown, re.I), shown
    assert html.count(CHATGPT_GUIDE_PATH) == 1


class _Tables(HTMLParser):
    """For each <table>: whether it sits inside a div.scroll, and the scope of each of its <th>."""

    def __init__(self):
        super().__init__()
        self.divs: list[bool] = []
        self.tables: list[tuple[bool, list[str]]] = []
        self._open = False

    def handle_starttag(self, tag, attrs):
        attrs = dict(attrs)
        if tag == "div":
            self.divs.append("scroll" in (attrs.get("class") or "").split())
        elif tag == "table":
            self.tables.append((any(self.divs), []))
            self._open = True
        elif tag == "th" and self._open:
            self.tables[-1][1].append(attrs.get("scope") or "")

    def handle_endtag(self, tag):
        if tag == "div" and self.divs:
            self.divs.pop()
        elif tag == "table":
            self._open = False


def test_tables_sit_in_a_scroll_box_and_scope_their_headers(page):
    """html and body clip sideways overflow, so a table outside a .scroll box would be cut off at
    the screen edge on a phone with no way to reach the rest; and every header cell says whether
    it heads a column or a row, for screen readers."""
    html, _ = page
    parser = _Tables()
    parser.feed(html)
    for in_scroll_box, scopes in parser.tables:
        assert in_scroll_box
        assert scopes and all(scope in ("col", "row") for scope in scopes), scopes


def test_migration_example_table_stacks_on_a_phone():
    """Under 640px each row becomes a block, and each address cell prints its column label from
    data-label, since the header row is hidden there. The table also has a caption."""
    html = MIGRATION.read_text(encoding="utf-8")
    assert '<div class="scroll stack">' in html
    table = html[html.index("<table>"):html.index("</table>")]
    assert "<caption>" in table
    cells = re.findall(r"<td\b([^>]*)>", table)
    assert cells and all(re.search(r'data-label="Redirect (?:from|to)"', cell) for cell in cells)
    css = (LANDING / "css/site.css").read_text(encoding="utf-8")
    assert ".article .stack td::before{content:attr(data-label)" in css
    assert "white-space:nowrap" not in css[css.index(".article .scroll"):css.index(".stats{")]


def test_every_page_carries_the_homepage_ga4_id(page):
    """Each page has its own copy of the tracking snippet. When the GA4 id is filled in on the
    homepage it has to be filled in everywhere, or those pages send no lead events."""
    html, _ = page
    home_id = re.search(r'\bga4:\s*"([^"]*)"', HOME.read_text(encoding="utf-8"))[1]
    assert re.findall(r'\bga4:\s*"([^"]*)"', html) == [home_id]


def test_redirect_template_is_a_starter_sheet_the_article_offers_for_download():
    """Two columns under the labels of Shopify's redirect form, five rows of made-up addresses
    that Shopify could redirect, and the same rows shown in the article's example table. The
    article tells the reader to check the headings against Shopify's own sample file."""
    with REDIRECT_TEMPLATE.open(encoding="utf-8", newline="") as handle:
        rows = list(csv.reader(handle))
    assert rows[0] == ["Redirect from", "Redirect to"]
    examples = rows[1:]
    assert len(examples) == 5
    assert len({old for old, _ in examples}) == 5
    html = MIGRATION.read_text(encoding="utf-8")
    table = html[html.index("<table>"):html.index("</table>")]
    for old, new in examples:
        assert old.startswith("/") and new.startswith("/") and old != new
        assert "example" in old and "example" in new, (old, new)
        assert not old.startswith(UNREDIRECTABLE + REPORTED_UNREDIRECTABLE), old
        assert re.match(r"/(products|collections|pages|blogs)/", new), new
        assert f"<code>{old}</code>" in table and f"<code>{new}</code>" in table
    raw = REDIRECT_TEMPLATE.read_text(encoding="utf-8")
    assert not re.search(DASHES, raw) and "mattresscentral" not in raw.lower()
    assert html.count(f'<a href="{REDIRECT_TEMPLATE_PATH}" download>') == 2
    text = _text(MIGRATION)
    assert "Check the headings against Shopify's sample file." in text
    assert "rename my headings to match" in text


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
    for path in (CASE, ARTICLE, SHOPPING, MIGRATION, CHATGPT_GUIDE):
        html = path.read_text(encoding="utf-8")
        for href in ("/checkup/", "/tracking/", "/chatgpt/"):
            assert f'href="{href}"' in html, (path.name, href)
