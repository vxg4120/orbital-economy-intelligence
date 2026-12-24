"""App-level wiring tests for api/main.py — the SPA catch-all vs. real /api 404s (Task F3).

The SPA fallback (index.html for unmatched paths) is only mounted when a built SPA exists at
web/dist; these tests are skipped otherwise so a clean checkout without a frontend build still
passes. When the mount IS present, unknown /api/* paths must keep their real JSON 404 rather than
being swallowed into the 200 HTML shell (which the JSON client can't parse).
"""

import os
import pathlib
import warnings

import pytest

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.main import app

_WEB_DIST = pathlib.Path(__file__).resolve().parent.parent / "web" / "dist"
# CI's web job builds the SPA and sets REQUIRE_WEB_DIST, so there a missing build fails these
# tests instead of skipping them.
_needs_spa = pytest.mark.skipif(
    not (_WEB_DIST / "index.html").exists() and not os.environ.get("REQUIRE_WEB_DIST"),
    reason="SPA not built at web/dist; catch-all mount is absent",
)


@pytest.fixture
def client():
    return TestClient(app)


@_needs_spa
def test_unknown_api_path_keeps_real_404_json(client):
    r = client.get("/api/nope")
    assert r.status_code == 404
    assert r.headers["content-type"].startswith("application/json")
    # A JSON error body, not the SPA's HTML shell.
    assert not r.text.lstrip().startswith("<")

    # Extra path segments on a real route are unmatched too -> still a real 404, not the shell.
    deep = client.get("/api/satellites/25544/extra")
    assert deep.status_code == 404


@_needs_spa
def test_spa_deep_link_still_serves_index_html(client):
    # a case to review: a deep link whose head never needs the database. A satellite's or an
    # operator's id is looked up for its own head, and 404s when it names nothing
    # (tests/test_entity_head.py), so its status depends on what the database holds.
    r = client.get("/review/1")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("text/html")
    assert r.text.lstrip().startswith("<")


def test_health_is_a_cheap_liveness_probe(client):
    """/api/health answers without a database so an uptime monitor can poll it freely, and it
    names the service so one monitor config can tell the two apps apart."""
    r = client.get("/api/health")
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "service": "oei-api"}


def test_head_is_answered_like_get_on_the_api(client):
    """Uptime monitors and link checkers probe with HEAD. The API routes accept only GET, so it
    fell through to the SPA's catch-all, which 404s every /api/ path, and /api/health, the
    endpoint kept for such checks, read as a site that is down (audit 2026-12-22)."""
    r = client.head("/api/health")
    assert r.status_code == 200
    assert r.headers["content-type"].startswith("application/json")
    assert r.content == b""
    # a path that is not there stays not there
    assert client.head("/api/nope").status_code == 404
    # and the scope the server holds is left alone: it is what makes it drop the body
    assert client.get("/api/health").json() == {"status": "ok", "service": "oei-api"}


def test_head_is_rewritten_for_the_api_only():
    """The pages and the sitemap answer HEAD themselves, and nothing but HEAD is touched."""
    import asyncio

    from api.main import HeadAsGet

    seen = []

    async def inner(scope, _receive, _send):
        seen.append(scope.get("method"))

    def pass_through(**scope):
        before = dict(scope)
        asyncio.run(HeadAsGet(inner)(scope, None, None))
        assert scope == before, "the caller's scope was changed"
        return seen.pop()

    assert pass_through(type="http", method="HEAD", path="/api/stats") == "GET"
    assert pass_through(type="http", method="GET", path="/api/stats") == "GET"
    assert pass_through(type="http", method="POST", path="/api/review/verdict") == "POST"
    assert pass_through(type="http", method="HEAD", path="/") == "HEAD"
    assert pass_through(type="http", method="HEAD", path="/sitemap.xml") == "HEAD"
    assert pass_through(type="lifespan") is None


@_needs_spa
@pytest.mark.parametrize("asked, page", [
    ("//operators/1", "/operators/1"),
    ("/operators//1?fleet_page=2", "/operators/1?fleet_page=2"),
    ("/operators/1%2F", "/operators/1"),
    ("/operators%2F1", "/operators/1"),
    ("/index.html", "/"),
    ("//", "/"),
    ("//elsewhere.example/x", "/elsewhere.example/x"),
    ("/a%20b//c%3Fd", "/a%20b/c%3Fd"),
])
def test_an_address_that_only_the_server_would_know_is_sent_to_its_page(client, asked, page):
    """StaticFiles tidies it up and found the page, with its title and a 200. The app reads the
    address as it is, and put "Page not found" there."""
    r = client.get(f"http://testserver{asked}", follow_redirects=False)
    assert (r.status_code, r.headers["location"]) == (308, page)


@_needs_spa
@pytest.mark.parametrize("asked", [
    "/", "/operators", "/operators/", "/buses/50%25", "/buses/a%5Cb", "/x%FF", "/%E2%82%AC/",
    "/operators%0A"])
def test_no_other_is_sent_anywhere(client, asked):
    assert client.get(f"http://testserver{asked}", follow_redirects=False).status_code in (200, 404)


@_needs_spa
def test_a_line_break_at_the_end_is_a_part_of_the_address(client):
    """The app takes it for one as well."""
    assert client.get("/filings%0A").status_code == 404
