"""The server-written /starlink head and body (api/starlink_head.py).

The pure tests build the head from a payload shaped like /api/starlink's and render it into a
small inline shell; the lookup tests swap the database for stubs; the TestClient tests need the
built SPA at web/dist.
"""

import html as html_mod
import json
import os
import pathlib
import re
import warnings

import psycopg
import pytest

from api import cache, entity_head, seo, starlink_head
from api.routers import starlink

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_needs_spa = pytest.mark.skipif(
    # CI's web job, which builds it, sets REQUIRE_WEB_DIST: these fail there then, and do not skip
    not (_ROOT / "web" / "dist" / "index.html").exists() and not os.environ.get("REQUIRE_WEB_DIST"),
    reason="SPA not built at web/dist; catch-all mount is absent",
)
ROUTES = seo.load_routes(_ROOT / "web" / "public" / "seo-routes.json")
ORIGIN, SITE = ROUTES.origin, ROUTES.site_name
ROUTE_TITLE = seo.match(ROUTES, "/starlink").route.title

SHELL = """<!doctype html>
<html><head>
    <title>Orbital Economy Terminal</title>
    <meta name="description" content="root description" />
    <link rel="canonical" href="https://orbital.vibcreates.com/" />
    <meta property="og:title" content="Orbital Economy Terminal" />
    <meta property="og:description" content="root description" />
    <meta property="og:url" content="https://orbital.vibcreates.com/" />
    <meta name="twitter:title" content="Orbital Economy Terminal" />
    <meta name="twitter:description" content="root description" />
  </head><body><div id="root"></div></body></html>
"""

PAYLOAD = {
    "as_of": "2026-12-15", "in_orbit": 9123, "operational": 8871, "launched_total": 10544,
    "reentered_total": 1421, "year": 2026, "launched_ytd": 3012, "reentered_ytd": 702,
    "reentered_30d": 61, "first_launch": "2019-05-24",
    "monthly": [], "recent_launches": [], "recent_reentries": [],
}


def _attr(text, pattern):
    m = re.search(pattern, text, re.S)
    return m.group(1) if m else None


def _jsonld(text):
    m = re.search(r'<script type="application/ld\+json" data-entity>(.*?)</script>', text, re.S)
    return json.loads(m.group(1)) if m else None


def _body(text):
    return text[text.index('<div id="root">'):]


def _visible(text):
    """The prerendered body as text, tags dropped and entities decoded."""
    return html_mod.unescape(re.sub(r"<[^>]+>", " ", _body(text)))


def _render(payload=PAYLOAD):
    head = starlink_head.starlink_head(payload, ORIGIN, SITE)
    return seo.render_head(SHELL, "/starlink", "", ROUTES, head)


# ---- the head and body ---------------------------------------------------------------------


def test_the_title_and_description_carry_the_live_counts():
    out, status = _render()
    assert status == 200
    title = _attr(out, r"<title>(.*?)</title>")
    assert title == "Starlink satellites in orbit: 9,123 as of Dec 15, 2026"
    assert len(title) <= 65
    desc = _attr(out, r'name="description" content="([^"]*)"')
    assert desc.startswith("As of Dec 15, 2026, 9,123 Starlink satellites are in orbit, "
                           "10,544 have been launched since 2019 and 1,421 have reentered.")
    assert len(desc) <= 160
    assert _attr(out, r'property="og:title" content="([^"]*)"') == title
    canonical = _attr(out, r'<link rel="canonical" href="([^"]*)"')
    assert canonical == f"{ORIGIN}/starlink"
    # marked so the client (web/src/seo.ts) keeps the live head instead of the static entry
    assert _attr(out, r'<link rel="canonical"[^>]*data-entity="([^"]*)"') == "/starlink"


def test_the_body_answers_the_question_with_facts_faq_method_and_nav():
    out, _ = _render()
    body = _body(out)
    assert "<h1>How many Starlink satellites are in orbit?</h1>" in body
    text = _visible(out)
    assert ("As of Dec 15, 2026, 9,123 Starlink satellites are in orbit, out of 10,544 "
            "launched since May 24, 2019.") in text
    for fact in ("In orbit: 9,123", "Operational: 8,871", "Launched since May 24, 2019: 10,544",
                 "Reentered by Dec 15, 2026: 1,421", "Launched in 2026: 3,012",
                 "Reentered in the 30 days to Dec 15, 2026: 61"):
        assert fact in text, fact
    assert "not a SpaceX figure" in text
    assert text.count("?") >= 4  # the H1 plus the FAQ questions
    assert "Method" in text and "TINTIN" in text
    # the site nav still follows, and links the hub itself
    assert '<a href="/starlink">Starlink satellites in orbit</a>' in body
    assert '<a href="/">Overview</a>' in body
    assert body.count('class="prerender"') == 1
    # no en or em dashes in the copy
    assert "–" not in text and "—" not in text


def test_every_number_in_the_json_ld_is_in_the_visible_body():
    out, _ = _render()
    ld = _jsonld(out)
    graph = {node["@type"]: node for node in ld["@graph"]}
    assert set(graph) == {"Dataset", "FAQPage"}
    text = _visible(out)
    dataset = graph["Dataset"]
    assert dataset["url"] == f"{ORIGIN}/starlink"
    assert dataset["distribution"]["contentUrl"] == f"{ORIGIN}/api/starlink"
    assert dataset["temporalCoverage"] == "2019-05-24/2026-12-15"
    for v in dataset["variableMeasured"]:
        assert f"{v['name']}: {v['value']:,}" in text, v
    for q in graph["FAQPage"]["mainEntity"]:
        assert q["name"] in text
        assert q["acceptedAnswer"]["text"] in text
    numbers = set(re.findall(r"\d+(?:,\d{3})*", json.dumps(ld, ensure_ascii=False)))
    numbers -= {"2", "0"}  # schema.org URL fragments and the AGPL license URL ("agpl-3.0")
    for n in numbers:
        # a JSON value is a bare int; the body prints it with thousands separators
        shown = f"{int(n.replace(',', '')):,}"
        assert n in text or shown in text or n in "2026-12-15 2019-05-24", n


_FAQ_FIXTURE = _ROOT / "web" / "src" / "api" / "fixtures"


@pytest.mark.parametrize(("case", "operational"), [("with_status", True),
                                                   ("without_status", False)])
def test_the_faq_is_the_one_the_page_renders(case, operational):
    """The FAQPage must name only questions the rendered page shows. The SPA builds its FAQ with
    starlinkFaq (web/src/views/Starlink.tsx), and web/src/__tests__/starlink.test.tsx checks it
    against this same expected list, so the two sides cannot drift apart."""
    payload = json.loads((_FAQ_FIXTURE / "starlink.json").read_text())
    if not operational:
        payload["operational"] = None
    expected = json.loads((_FAQ_FIXTURE / "starlink_faq.json").read_text())[case]
    assert [{"q": q, "a": a} for q, a in starlink_head.faq(payload)] == expected
    # and the FAQPage in the head is exactly that list
    out, _ = seo.render_head(SHELL, "/starlink", "", ROUTES,
                             starlink_head.starlink_head(payload, ORIGIN, SITE))
    faq_page = next(n for n in _jsonld(out)["@graph"] if n["@type"] == "FAQPage")
    assert [{"q": e["name"], "a": e["acceptedAnswer"]["text"]}
            for e in faq_page["mainEntity"]] == expected


def test_without_status_data_the_operational_fact_is_left_out():
    out, _ = _render({**PAYLOAD, "operational": None})
    text = _visible(out)
    assert "Operational" not in text
    names = [v["name"] for v in _jsonld(out)["@graph"][0]["variableMeasured"]]
    assert "Operational" not in names


def test_a_catalog_without_starlink_keeps_the_route_head():
    empty = {**PAYLOAD, "in_orbit": 0, "launched_total": 0, "reentered_total": 0,
             "first_launch": None, "operational": None}
    assert starlink_head.starlink_head(empty, ORIGIN, SITE) is None


def test_every_value_is_escaped_in_the_body_and_the_json_ld(monkeypatch):
    monkeypatch.setattr(starlink_head, "QUESTION", 'How many <b>"Starlink"</b> & co?</script>')
    out, _ = _render()
    assert "<b>" not in _body(out)
    assert "&lt;b&gt;&quot;Starlink&quot;&lt;/b&gt; &amp; co?&lt;/script&gt;" in _body(out)
    script = re.search(r'<script type="application/ld\+json" data-entity>(.*?)</script>', out,
                       re.S).group(1)
    assert "<" not in script and ">" not in script and "&" not in script
    assert _jsonld(out)["@graph"][1]["mainEntity"][0]["name"].startswith("How many <b>")


# ---- the lookup ----------------------------------------------------------------------------


class _Conn:
    closed = False

    def close(self):
        self.closed = True


def test_lookup_builds_the_head_from_the_endpoint_payload(monkeypatch):
    conn = _Conn()
    monkeypatch.setattr(starlink, "cached_payload", lambda db: PAYLOAD if db is conn else None)
    head = entity_head.lookup("/starlink", {}, ORIGIN, SITE, connect=lambda: conn)
    assert isinstance(head, seo.EntityHead)
    assert head.title.endswith("9,123 as of Dec 15, 2026")
    assert conn.closed


def test_a_database_error_falls_back_to_the_route_head(monkeypatch):
    def down():
        raise psycopg.OperationalError("database is down")

    assert entity_head.lookup("/starlink", {}, ORIGIN, SITE, connect=down) is None

    conn = _Conn()

    def failing(db):
        raise psycopg.errors.QueryCanceled("statement timeout")

    monkeypatch.setattr(starlink, "cached_payload", failing)
    assert entity_head.lookup("/starlink", {}, ORIGIN, SITE, connect=lambda: conn) is None
    assert conn.closed
    out, status = seo.render_head(SHELL, "/starlink", "", ROUTES, None)
    assert status == 200
    assert _attr(out, r"<title>(.*?)</title>") == html_mod.escape(ROUTE_TITLE)


def test_with_the_warm_cache_on_the_head_never_opens_a_connection(monkeypatch):
    def never():
        raise AssertionError("opened a connection")

    cache.set_enabled(True)
    try:
        monkeypatch.setattr(starlink, "warm_payload", lambda: None)  # not computed yet
        assert entity_head.lookup("/starlink", {}, ORIGIN, SITE, connect=never) is None
        monkeypatch.setattr(starlink, "warm_payload", lambda: PAYLOAD)
        head = entity_head.lookup("/starlink", {}, ORIGIN, SITE, connect=never)
        assert head is not None and "9,123" in head.title
    finally:
        cache.set_enabled(False)


def test_peek_reads_the_warm_value_without_computing():
    calls = []
    wc = cache.WarmCache("t", lambda db: calls.append(db) or {"x": 1})
    assert wc.peek() is None and calls == []
    cache.set_enabled(True)
    try:
        wc._value, wc._has_value = {"x": 1}, True
        assert wc.peek() == {"x": 1}
    finally:
        cache.set_enabled(False)
    assert calls == []


# ---- through the app -----------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    from api.main import app

    monkeypatch.setattr(entity_head, "_connect", _Conn)
    return TestClient(app)


@_needs_spa
def test_the_page_is_served_with_the_live_head_and_body(client, monkeypatch):
    monkeypatch.setattr(starlink, "cached_payload", lambda db: PAYLOAD)
    r = client.get("/starlink")
    assert r.status_code == 200
    assert "<title>Starlink satellites in orbit: 9,123 as of Dec 15, 2026</title>" in r.text
    assert "<h1>How many Starlink satellites are in orbit?</h1>" in r.text
    assert _jsonld(r.text)["@graph"][0]["@type"] == "Dataset"
    assert r.headers.get("cache-control") == "no-cache"


def _down():
    raise psycopg.OperationalError("database is down")


@pytest.fixture
def client_without_database(monkeypatch):
    from api.main import app

    monkeypatch.setattr(entity_head, "_connect", _down)
    return TestClient(app)


@_needs_spa
def test_the_database_down_serves_the_route_head(client_without_database):
    r = client_without_database.get("/starlink")
    assert r.status_code == 200
    assert _attr(r.text, r"<title>(.*?)</title>") == html_mod.escape(ROUTE_TITLE)
    assert _jsonld(r.text) is None
    assert "<h1>Starlink satellites in orbit</h1>" in r.text
