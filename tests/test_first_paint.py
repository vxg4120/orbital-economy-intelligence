"""The page as it is sent: its first requests, its drawing and its scripts (api/first_paint.py).

The unit tests run on made-up drawings. The last ones ask the app itself and need the built site
(``web/dist``); without it they are skipped, like those of test_seo_head.py. No database is
involved.
"""

import html
import json
import os
import pathlib
import re
import subprocess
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
    _drawn("/buses/:slug", ["/api/buses/:slug?kind=:kind"], "<h1>{name}</h1>"),
    _drawn("/review/:caseId", ["/api/review/cases/:caseId"], "<h1></h1>"),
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
    assert _asks(_page("/operators", "references=2")) == ["/api/stats"]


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
    # also where the drawing has no name to miss
    assert _shows(page) == _shows(_page("/review/9", found=False)) == "frame"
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
        ident = [*params.values()][-1] if params else None  # what a query says is ahead of it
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
    ("/", "What’s happening in orbit", "Overview", "page"),
    ("/conflicts?tab=decay", "Conflicts", "Conflicts", "head"),
    ("/operators/", "Operators", "Operators", "page"),
    ("/operators/1", "SpaceX", "Operators", "page"),
    ("/resolver/1", "SpaceX", "Resolver", "page"),
    ("/buses/1", "SpaceX", "Buses", "page"),
    ("/buses/1?kind=manufacturer", "SpaceX", "Buses", "head"),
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


@pytest.mark.parametrize("path, status, asks", [
    ("/operators/404", 404, ["/api/stats"]),
    ("/resolver/404", 404, ["/api/stats"]),
    ("/buses/404?kind=bus", 404, ["/api/stats"]),
    # the database has not answered: the app may have more luck
    ("/operators/2", 200, ["/api/operators/2", "/api/stats"]),
])
def test_the_built_site_shows_no_heading_that_it_is_not_sure_of(site, path, status, asks):
    page = site.get(path)
    assert (page.status_code, _shows(page.text), _asks(page.text)) == (status, "frame", asks)
    assert "firstName" not in page.text


# ---- what its two scripts do ---------------------------------------------------------------------

WEB = pathlib.Path(__file__).resolve().parent.parent / "web"
_BROWSER = r"""
const { JSDOM, VirtualConsole } = require("jsdom");
const fs = require("fs");
const [url, how] = process.argv.slice(1);
const page = fs.readFileSync(0, "utf8");
const errors = [], asked = [];
const said = new VirtualConsole();
said.on("jsdomError", (e) => /Not implemented/.test(e.message) || errors.push(e.message));
process.on("unhandledRejection", (e) => errors.push("nobody waits for: " + e.message));
const { window } = new JSDOM(page, { url, runScripts: "dangerously", virtualConsole: said,
  beforeParse(window) {
    if (how === "too old") window.Function = function () { throw new window.SyntaxError("?."); };
    // it has loaded the page anew a moment ago, and that was of no use
    if (how === "without the app") window.sessionStorage.setItem("oei_new_version", Date.now());
    window.fetch = (address, { cache, headers }) => {
      const ahead = !window.document.querySelector("link[rel=stylesheet], script[type=module]");
      asked.push([address, cache, headers.accept, ahead]);
      return Promise.reject(new Error("lost on the way"));
    };
    // a phone, with the open view far outside the strip
    const is = (what, number) => ({ get() { return this.matches(what) ? number : 0; } });
    Object.defineProperties(window.HTMLElement.prototype,
      { offsetLeft: is(".rail *", 500), offsetWidth: is(".rail *", 100) });
    Object.defineProperty(window.Element.prototype, "clientWidth", is(".rail", 390));
  },
});
// of the style sheet, what hides parts of a drawing
const sheet = fs.readdirSync("dist/assets").find((name) => /^index-.*\.css$/.test(name));
const rules = fs.readFileSync("dist/assets/" + sheet, "utf8")
  .match(/[^{}]*data-drawn[^{}]*{[^{}]*}/g);
window.document.head.append(Object.assign(window.document.createElement("style"),
  { textContent: rules.join("\n") }));
const shows = (el) => !el.children.length && el.textContent.trim() !== ""
  && window.getComputedStyle(el).visibility !== "hidden";
const root = window.document.getElementById("root");
const button = root.querySelector("button");
button?.click();
root.querySelector("main h1")?.click();
if (how === "without the app") {
  window.document.querySelector("script[type=module]").dispatchEvent(new window.Event("error"));
}
setTimeout(() => console.log(JSON.stringify({
  errors, asked, kept: Object.keys(window.firstData ?? {}),
  text: root.querySelector(".prerender") !== null, heading: root.querySelector("h1").textContent,
  shown: [...root.querySelectorAll(".view *")].filter(shows).map((el) => el.textContent),
  strip: root.querySelector(".rail")?.scrollLeft ?? null, name: window.firstName ?? null,
  pressed: button !== null && window.firstPress === button,
  says: root.querySelector("[role=alert]")?.textContent ?? null,
  scripts: [...window.document.querySelectorAll("link[rel=modulepreload]")]
    .filter((link) => typeof link.crossOrigin === "string")
    .map((link) => link.getAttribute("href")),
})), 20);
"""


def _in_a_browser(page: str, path: str, how: str = "as usual") -> dict:
    """What is there after the scripts in the page have run, and nothing of the app has."""
    done = subprocess.run(["node", "-e", _BROWSER, f"http://localhost{path}", how], input=page,
                          cwd=WEB, capture_output=True, text=True, timeout=60, check=True)
    return json.loads(done.stdout)


@pytest.mark.parametrize("path, pattern, heading", [
    ("/starlink", "/starlink", "How many Starlink satellites are in orbit?"),
    ("/operators/1", "/operators/:operatorId", "SpaceX"),
    ("/conflicts?tab=decay", "/conflicts", "Conflicts"),
])
def test_they_draw_the_page_and_ask_for_what_it_needs(site, path, pattern, heading):
    built = first_paint.pages()[pattern]
    ran = _in_a_browser(site.get(path).text, path)
    assert (ran["errors"], ran["text"], ran["heading"]) == ([], False, heading)
    assert ran["name"] == (heading if heading == "SpaceX" else None)
    assert ran["strip"] == 500 - (390 - 100) / 2  # the open view is in the middle, as in the app
    assert ran["scripts"] == built["scripts"]
    assert ran["pressed"]  # what a visitor presses before the app is there
    urls = [url.replace(":operatorId", "1") for url in built["asks"]]
    if "?" in path:  # what the plain address asks for
        urls = [url for url in urls if "?" not in url]
    # each is kept, also when it is lost, and none waits for the style sheet
    assert ran["asked"] == [[url, "no-store", "application/json", True] for url in urls]
    assert ran["kept"] == urls


def test_a_browser_that_cannot_run_the_app_keeps_the_text(site):
    ran = _in_a_browser(site.get("/starlink").text, "/starlink", "too old")
    assert (ran["errors"], ran["text"], ran["asked"]) == ([], True, [])


def test_a_page_whose_app_does_not_come_goes_back_to_the_text(site):
    ran = _in_a_browser(site.get("/starlink").text, "/starlink", "without the app")
    assert (ran["errors"], ran["text"]) == ([], True)
    assert ran["says"] == "This page did not load completely. Load it again"


def test_of_a_drawing_only_what_the_server_is_sure_of_is_to_be_seen(site):
    def shown(path):
        return _in_a_browser(site.get(path).text, path)["shown"]

    heading, lead, *more = shown("/conflicts")
    assert heading == "Conflicts" and "Status" in more
    assert shown("/conflicts?tab=decay") == [heading, lead]
    assert "SpaceX" in shown("/operators/1")
    assert shown("/operators/404") == []


def _with_imports(src: str, seen: set[str]) -> set[str]:
    if src not in seen:
        seen.add(src)
        code = (WEB / "dist" / src.lstrip("/")).read_text(encoding="utf-8")
        for other in re.findall(r'(?:from|import)"\./([^"]+\.js)"', code):
            _with_imports(f"/assets/{other}", seen)
    return seen


def test_every_page_asks_for_its_scripts_and_all_that_these_import(site):
    shell = (WEB / "dist" / "index.html").read_text(encoding="utf-8")
    script = re.search(r'<script type="module"[^>]* src="([^"]+)"', shell)
    # the drawing waits for the style sheet, which a server may send only after what is named first
    assert shell.index('<link rel="stylesheet"') < script.start()
    app = _with_imports(script[1], set())
    for path, page in first_paint.pages().items():
        assert set(page["scripts"]) == _with_imports(page["scripts"][0], set()) - app, path
