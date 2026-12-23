"""The page as it is sent: its first requests, its drawing and its scripts (api/first_paint.py).

The unit tests run on made-up drawings. The last ones ask the app itself and need the built site
(``web/dist``); without it they are skipped, like those of test_seo_head.py. No database is
involved.
"""

import html
import json
import os
import re
import warnings

import pytest

from api import first_paint, seo

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

PAGE = """<!doctype html>
<html><head>
<!-- first-paint -->
<title>Orbital Economy Terminal</title>
</head><body><div id="root"></div></body></html>"""
ROUTES = seo.load_routes()


def _drawn(path: str, asks: list[str], drawing: str, scripts: tuple[str, ...] = ()) -> dict:
    return {"path": path, "asks": [*asks, "/api/stats"], "html": drawing,
            "scripts": list(scripts), "settle": "(function(){})()"}


DRAWN = [
    _drawn("/", ["/api/stories"], "<h1>What’s new</h1>", ("/assets/O-1.js",)),
    _drawn("/operators", ["/api/operators?limit=100&sort=fleet"], "<h1>Operators</h1>"),
    _drawn("/operators/:operatorId", ["/api/operators/:operatorId"], "<h1>{name}</h1>"),
    _drawn("/buses/:slug", ["/api/buses/:slug?kind=:kind"], "<h1></h1>"),
    _drawn("*", [], "<h1>Nothing here</h1><p>{name}</p>"),
]


@pytest.fixture
def drawn(tmp_path, monkeypatch):
    file = tmp_path / "first-paint.json"
    file.write_text(json.dumps(DRAWN), encoding="utf-8")
    monkeypatch.setattr(first_paint, "_FILE", file)
    first_paint.pages.cache_clear()
    yield file
    first_paint.pages.cache_clear()


def _shell(path: str) -> str:
    return seo.render_head(PAGE, path, "", ROUTES)[0]


def _page(path: str, query: str = "", **about) -> str:
    return first_paint.add(_shell(path), seo.match(ROUTES, path), query, **about)


def _literal_after(page: str, start: str):
    """The JSON that follows ``start``, read as a browser reads the script."""
    text = page[page.index(start) + len(start):]
    return json.JSONDecoder().raw_decode(text.replace("<\\/", "</"))[0]


def _asks(page: str) -> list[str]:
    return _literal_after(page, 'if(document.documentElement.classList.contains("js"))')


def _drawing(page: str) -> str:
    return _literal_after(page, "root.innerHTML=")


def _shows(page: str) -> str:
    """How much of the drawing is to be seen: the page, its head or the frame (theme.css)."""
    return _literal_after(page, "root.dataset.drawn=")


# ---- what is sent --------------------------------------------------------------------------------


def test_the_page_brings_its_requests_its_drawing_and_its_scripts(drawn):
    page = _page("/")
    assert _asks(page) == ["/api/stories", "/api/stats"]
    assert (_drawing(page), _shows(page)) == ("<h1>What’s new</h1>", "page")
    assert '["/assets/O-1.js"].forEach' in page
    # the requests are ahead of all that they would have to wait for, and the drawing takes the
    # place of the text for readers without script, which it leaves alone
    assert page.index("fetch(") < page.index("<title>")
    # on the way back to a page the browser would answer from its cache, however old that is
    assert 'fetch(url,{cache:"no-store",' in page
    assert page.index('<div class="prerender">') < page.index("root.innerHTML=")
    assert page.count("<script>") == page.count("</script>") == 2


def test_a_page_that_is_not_drawn_is_sent_as_it_is(drawn):
    assert _page("/filings") == _shell("/filings")
    drawn.unlink()
    first_paint.pages.cache_clear()
    assert _page("/") == _shell("/")


def test_an_unknown_address_gets_the_page_that_says_so(drawn):
    page = _page("/no/such/page", name="/no/such/page")
    assert (_drawing(page), _shows(page)) == ("<h1>Nothing here</h1><p>/no/such/page</p>", "page")
    assert _asks(page) == ["/api/stats"]


def test_a_list_and_the_page_of_one_of_its_items_are_two(drawn):
    """One entry of the route table, /operators/:operatorId?, and two pages of the app."""
    assert _drawing(_page("/operators")) == _drawing(_page("/operators/")) == "<h1>Operators</h1>"
    assert _drawing(_page("/operators/7", name="SpaceX")) == "<h1>SpaceX</h1>"
    # the head-start of a route's words is not that route
    assert _drawing(_page("/operatorsx", name="/operatorsx")).startswith("<h1>Nothing here</h1>")


# ---- what is asked for ---------------------------------------------------------------------------


@pytest.mark.parametrize("ident, asked", [
    ("7", "7"),
    ("Ås & co", "%C3%85s%20%26%20co"),
    ("a!*()'~b", "a!*()'~b"),
    ("50%", "50%25"),
    ('"</script><script>', "%22%3C%2Fscript%3E%3Cscript%3E"),
    ('"];alert(1);["', "%22%5D%3Balert(1)%3B%5B%22"),
])
def test_an_item_is_asked_for_as_the_page_writes_it(drawn, ident, asked):
    """The app writes it with encodeURIComponent (web/src/api/client.ts), and an answer under
    another spelling would never be found."""
    match = seo.Match(seo.match(ROUTES, "/operators/7").route, {"operatorId": ident})
    page = first_paint.add(_shell("/operators/7"), match, name="x")
    assert _asks(page) == [f"/api/operators/{asked}", "/api/stats"]
    assert page.count("<script>") == 2


@pytest.mark.parametrize("query, asked", [
    ("", "/api/buses/spx"),
    ("kind=bus", "/api/buses/spx?kind=bus"),
    ("kind=a%26b&sort=pmd5", "/api/buses/spx?kind=a%26b"),
    ("sort=pmd5", "/api/buses/spx"),
])
def test_a_parameter_of_the_address_goes_along(drawn, query, asked):
    assert _asks(_page("/buses/spx", query)) == [asked, "/api/stats"]


def test_what_only_the_plain_address_asks_for_is_not_asked_for_with_a_query(drawn):
    plain = ["/api/operators?limit=100&sort=fleet", "/api/stats"]
    assert _asks(_page("/operators")) == plain
    assert _asks(_page("/operators", "q=space")) == ["/api/stats"]
    # what a link carries for whoever counts visits is no query to the page
    marks = "utm_source=x&utm_medium=y&fbclid=1&gclid=2&msclkid=3&ref=hn"
    assert _asks(_page("/operators", marks)) == plain
    assert _asks(_page("/operators", marks + "&page=2")) == ["/api/stats"]


# ---- how much of it shows ------------------------------------------------------------------------


def test_only_what_the_server_is_sure_of_shows(drawn):
    assert _shows(_page("/operators")) == "page"
    assert _shows(_page("/operators", "utm_source=x")) == "page"
    # the list goes by the query, its heading does not
    assert _shows(_page("/operators", "q=space")) == "head"
    assert _shows(_page("/operators/7", "q=space", name="SpaceX")) == "head"


def test_a_page_whose_name_is_not_known_keeps_its_heading_back(drawn):
    """The database did not answer, so the page may be there and may not."""
    page = _page("/operators/7")
    assert _shows(page) == "frame"
    assert first_paint.NAME not in page and "firstName" not in page
    assert _asks(page) == ["/api/operators/7", "/api/stats"]


def test_a_page_of_nothing_is_not_asked_for(drawn):
    page = _page("/operators/999", found=False)
    assert _shows(page) == "frame"
    assert _asks(page) == ["/api/stats"]


def test_a_name_is_text_wherever_it_stands(drawn):
    name = "</script><!--<b>\\n\\1 & \"{name}\"'"
    page = _page("/operators/7", name=name)
    assert page.count("<script>") == page.count("</script>") == 2
    assert page.count("<!--") == page.count("-->")
    assert _literal_after(page, "window.firstName=") == name
    assert "<h1>&lt;/script&gt;&lt;!--&lt;b&gt;\\n\\1 &amp; &quot;" in _drawing(page)


def test_a_page_without_a_place_for_a_name_is_not_told_one(drawn):
    assert "firstName" not in _page("/operators", name="Operators")


# ---- the built site ------------------------------------------------------------------------------


@pytest.fixture
def site(monkeypatch):
    """The app with the built site. CI's web job builds it and sets REQUIRE_WEB_DIST, so there a
    missing build fails these tests instead of skipping them."""
    if not first_paint._FILE.exists() and not os.environ.get("REQUIRE_WEB_DIST"):
        pytest.skip("web/dist/first-paint.json absent; build the web first")
    from api import entity_head
    from api.main import app

    def lookup(pattern, params, origin, site_name):
        ident = next(iter(params.values()), None)
        if ident == "404":
            return seo.NOT_FOUND
        if ident == "1" or pattern.startswith("/changes"):
            return seo.EntityHead("SpaceX", "", "/operators/1", {}, name="SpaceX")
        return None

    monkeypatch.setattr(entity_head, "lookup", lookup)
    first_paint.pages.cache_clear()
    return TestClient(app)


def test_the_built_site_draws_every_page(site):
    pages = {p["path"]: p for p in json.loads(first_paint._FILE.read_text(encoding="utf-8"))}
    # the pages of the app are those of the route table (web/src/__tests__/firstpaint.test.tsx)
    for route in (*ROUTES.routes, ROUTES.not_found):
        match = seo.Match(route, {}) if route.pattern != "*" else None
        assert first_paint._pattern(match) in pages, route.pattern
    for path, page in pages.items():
        assert page["scripts"] and page["asks"][-1] == "/api/stats"
        # a case to review has its heading in its answer
        assert page["html"].count('<h1 class="') == (path != "/review/:caseId"), path
        for src in page["scripts"]:
            assert site.get(src).status_code == 200


@pytest.mark.parametrize("path, heading, view, shows", [
    ("/", "What's happening in orbit", "Overview", "page"),
    ("/conflicts?tab=decay", "Conflicts", "Conflicts", "head"),
    ("/operators/", "Operators", "Operators", "page"),
    ("/operators/1", "SpaceX", "Operators", "page"),
    ("/resolver/1", "SpaceX", "Resolver", "page"),
    ("/changes/2026-12-12", "What changed on SpaceX", "Changes", "page"),
    ("/no/such/page", "Page not found", "NotFound", "page"),
])
def test_the_built_site_is_served_with_it(site, path, heading, view, shows):
    page = site.get(path).text
    said = html.unescape(re.sub(r"<!--.*?-->", "", _drawing(page)))
    assert re.search(rf'<h1 class="(vhead__title|idhead__name)">{heading}</h1>', said)
    assert re.search(rf'\["/assets/{view}-[^"]+\.js"', page)
    assert _shows(page) == shows
    assert _asks(page)[-1] == "/api/stats"
    assert first_paint.REQUESTS not in page and first_paint.NAME not in page


def test_the_built_site_names_the_address_that_is_unknown(site):
    page = site.get("/no/such%20page%3Cb%3E?q=1")
    assert page.status_code == 404
    assert "/no/such%20page%3Cb%3E" in _drawing(page.text)


@pytest.mark.parametrize("path", ["/operators/404", "/operators/2", "/resolver/404"])
def test_the_built_site_shows_no_heading_that_it_is_not_sure_of(site, path):
    page = site.get(path).text
    assert _shows(page) == "frame"
    assert "firstName" not in page
