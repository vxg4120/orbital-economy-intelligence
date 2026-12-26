"""What the API does while the database is away.

The routes behind the Overview, the Starlink page, the Conflicts lists and the reentry list serve
a value the process already holds (api/cache.py). Until 2026-12-22 each request still opened a
connection first, so a database restart turned every one of them into a 500 with the answer in
memory. Database-free: the cache is switched on, primed by hand, and every connect refused.
"""

import warnings

import psycopg
import pytest

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api import cache, deps
from api.main import app
from api.routers import nights

# Every route that only reads a warm cache, and the name its payload is registered under.
WARM_ROUTES = {
    "/api/stats": "stats",
    "/api/stories": "stories",
    "/api/starlink": "starlink",
    "/api/changes": "changes",
    "/api/audit/summary": "audit_summary",
    "/api/congestion": "congestion",
    "/api/reentries/upcoming": "reentries_upcoming",
}
WARM_LISTS = {
    "/api/conflicts/status": "conflicts_status",
    "/api/conflicts/stale-owners": "conflicts_stale_owners",
    "/api/conflicts/decay": "conflicts_decay",
}


@pytest.fixture
def database_away(monkeypatch):
    """The cache on, as in the served app, and no connection to be had."""

    def refuse(*_args, **_kwargs):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(cache, "_enabled", True)
    monkeypatch.setattr(deps, "get_conn", refuse)
    monkeypatch.setattr(cache, "get_conn", refuse)


@pytest.fixture
def prime(monkeypatch):
    def put(name, value):
        (warm,) = [c for c in cache._REGISTRY if c._name == name]
        monkeypatch.setattr(warm, "_value", value)
        monkeypatch.setattr(warm, "_has_value", True)

    return put


def _get(path):
    # a 500 as the visitor would see it, not as an exception in the test
    return TestClient(app, raise_server_exceptions=False).get(path)


@pytest.mark.parametrize("path, name", WARM_ROUTES.items())
def test_a_payload_in_memory_is_served_while_the_database_is_away(
    database_away, prime, path, name
):
    prime(name, {"held": name})
    r = _get(path)
    assert r.status_code == 200
    assert r.json() == {"held": name}


@pytest.mark.parametrize("path, name", WARM_LISTS.items())
def test_a_conflict_list_in_memory_is_paged_while_the_database_is_away(
    database_away, prime, path, name
):
    prime(name, [{"satellite_id": 1}, {"satellite_id": 2}, {"satellite_id": 3}])
    r = _get(path + "?limit=2&offset=1")
    assert r.status_code == 200
    assert r.json() == {"rows": [{"satellite_id": 2}, {"satellite_id": 3}], "total": 3}


def test_the_feed_in_memory_is_served_while_the_database_is_away(database_away, prime):
    """A reader that gets a 500 may ask again at once, and some give a feed up after a few."""
    assert _get("/changes.xml").status_code == 503  # not written yet
    prime("nights", nights.Written(b"<feed/>", "abc", []))
    r = _get("/changes.xml")
    assert (r.status_code, r.content, r.headers["etag"]) == (200, b"<feed/>", '"abc"')


def test_a_page_that_needs_the_database_still_says_it_failed(database_away):
    """Only the answers in memory outlive the database. Nothing else is papered over."""
    assert _get("/api/satellites/1").status_code == 500


# ---- with the cache off, the route computes on the connection the test planted its rows on -------


class _Request:
    """The part of a request optional_db reads: the app, for its dependency overrides."""

    def __init__(self, overrides):
        self.app = type("App", (), {"dependency_overrides": overrides})()


def test_an_overridden_get_db_reaches_the_warm_routes():
    """The endpoint tests plant rows through dependency_overrides[get_db]. Were that ignored,
    these routes would read the real database and the tests would check nothing."""
    planted = object()
    gen = deps.optional_db(_Request({deps.get_db: lambda: planted}))
    assert next(gen) is planted
    assert next(gen, "done") == "done"


def test_an_override_that_yields_is_closed_with_the_request():
    planted, closed = object(), []

    def override():
        try:
            yield planted
        finally:
            closed.append(True)

    gen = deps.optional_db(_Request({deps.get_db: override}))
    assert next(gen) is planted
    assert not closed
    gen.close()
    assert closed == [True]


def test_no_connection_is_none_and_not_an_error(monkeypatch):
    def refuse(*_args, **_kwargs):
        raise psycopg.OperationalError("connection refused")

    monkeypatch.setattr(deps, "get_conn", refuse)
    assert list(deps.optional_db(_Request({}))) == [None]
