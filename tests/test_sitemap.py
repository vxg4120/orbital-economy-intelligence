"""The app-served sitemap (api/sitemap.py, GET /sitemap.xml).

The pure tests build the XML from the real route table in web/public with a stub entity list;
the endpoint tests swap the database for a stub that returns fixed ids; the db tests seed a few
satellites and operators in a rolled-back transaction and read the entity list back.
"""

import pathlib
import warnings
import xml.etree.ElementTree as ET

import psycopg
import pytest
from psycopg.rows import dict_row

from api import cache, seo, sitemap
from api.routers.sitemap import optional_db

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

_PUBLIC_ROUTES = pathlib.Path(__file__).resolve().parent.parent / "web" / "public" / "seo-routes.json"
ROUTES = seo.load_routes(_PUBLIC_ROUTES)
ORIGIN = ROUTES.origin
NS = {"sm": "http://www.sitemaps.org/schemas/sitemap/0.9"}


def _urls(xml):
    root = ET.fromstring(xml)
    assert root.tag == f"{{{NS['sm']}}}urlset"
    return [
        (u.findtext("sm:loc", namespaces=NS), u.findtext("sm:changefreq", namespaces=NS),
         u.findtext("sm:priority", namespaces=NS))
        for u in root.findall("sm:url", NS)
    ]


def test_the_sections_are_the_ones_caddy_served_with_the_same_hints():
    """The literal Caddy answered with until the app served its own, origin aside, and the pages
    that came after it."""
    xml = sitemap.render(ROUTES, sitemap.static_entries(ROUTES))
    assert _urls(xml) == [
        (f"{ORIGIN}/", "daily", "1.0"),
        (f"{ORIGIN}/starlink", "daily", "0.8"),
        (f"{ORIGIN}/resolver", "daily", None),
        (f"{ORIGIN}/conflicts", "daily", None),
        (f"{ORIGIN}/operators", "daily", None),
        (f"{ORIGIN}/review", "weekly", None),
        (f"{ORIGIN}/buses", "daily", None),
        (f"{ORIGIN}/reachability", "daily", None),
        (f"{ORIGIN}/filings", "daily", None),
        (f"{ORIGIN}/reentries", "daily", None),
        (f"{ORIGIN}/changes", "daily", None),
    ]


def test_every_loc_follows_the_table_origin():
    """A domain move rewrites seo-routes.json and nothing else; the sitemap follows."""
    moved = seo.Routes("https://orbitcensus.org", ROUTES.site_name, ROUTES.routes,
                       ROUTES.not_found)
    items = sitemap.static_entries(moved) + [sitemap.Entry("/resolver/1", "weekly")]
    locs = [loc for loc, _, _ in _urls(sitemap.render(moved, items))]
    assert locs and all(loc.startswith("https://orbitcensus.org/") for loc in locs)
    assert "https://orbitcensus.org/resolver/1" in locs


def test_entity_urls_follow_the_sections():
    items = sitemap.static_entries(ROUTES) + [sitemap.Entry("/resolver/7", "weekly"),
                                              sitemap.Entry("/operators/3", "weekly")]
    urls = _urls(sitemap.render(ROUTES, items))
    assert urls[-2:] == [(f"{ORIGIN}/resolver/7", "weekly", None),
                         (f"{ORIGIN}/operators/3", "weekly", None)]


def test_locs_are_xml_escaped():
    xml = sitemap.render(ROUTES, [sitemap.Entry("/buses/a?kind=bus&x=<1>")])
    assert "&amp;x=&lt;1&gt;" in xml
    assert _urls(xml) == [(f"{ORIGIN}/buses/a?kind=bus&x=<1>", None, None)]


def test_past_the_chunk_size_the_sitemap_becomes_an_index(monkeypatch):
    monkeypatch.setattr(sitemap, "CHUNK", 3)
    items = [sitemap.Entry(f"/resolver/{i}") for i in range(7)]
    root = ET.fromstring(sitemap.render(ROUTES, items))
    assert root.tag == f"{{{NS['sm']}}}sitemapindex"
    assert [s.findtext("sm:loc", namespaces=NS) for s in root.findall("sm:sitemap", NS)] == [
        f"{ORIGIN}/sitemap-1.xml", f"{ORIGIN}/sitemap-2.xml", f"{ORIGIN}/sitemap-3.xml"]
    parts = [_urls(sitemap.render(ROUTES, items, n)) for n in (1, 2, 3)]
    assert [len(p) for p in parts] == [3, 3, 1]
    assert [loc for p in parts for loc, _, _ in p] == [f"{ORIGIN}/resolver/{i}" for i in range(7)]
    assert sitemap.render(ROUTES, items, 0) is None
    assert sitemap.render(ROUTES, items, 4) is None


def test_under_the_chunk_size_there_are_no_numbered_parts():
    assert sitemap.render(ROUTES, [sitemap.Entry("/")], 1) is None


def test_the_chunk_size_stays_under_the_protocol_limit():
    assert sitemap.CHUNK <= 50_000


# ---- the endpoint --------------------------------------------------------------------------


class _StubDB:
    """Answers the three entity reads in order: satellite ids, operator ids, then the addresses of
    companies and buses."""

    def __init__(self, sats, ops, buses=()):
        self._results = [[{"satellite_id": i} for i in sats], [{"operator_id": i} for i in ops],
                         [{"path": path} for path in buses]]

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, *_):
        pass

    def fetchall(self):
        return self._results.pop(0)


@pytest.fixture
def client_with():
    from api.main import app

    def make(sats=(), ops=(), buses=(), db=None):
        # db: a stand-in connection, or "down" for no connection at all
        db = db or _StubDB(sats, ops, buses)
        app.dependency_overrides[optional_db] = lambda: None if db == "down" else db
        return TestClient(app)

    yield make
    app.dependency_overrides.pop(optional_db, None)


def test_the_app_serves_xml_with_sections_and_entities(client_with):
    r = client_with(sats=[25544], ops=[7], buses=["/buses/iceye?kind=bus"]).get("/sitemap.xml")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/xml; charset=utf-8"
    locs = [loc for loc, _, _ in _urls(r.text)]
    assert locs[0] == f"{ORIGIN}/"
    assert locs[-3:] == [f"{ORIGIN}/resolver/25544", f"{ORIGIN}/operators/7",
                         f"{ORIGIN}/buses/iceye?kind=bus"]


def test_numbered_parts_404_unless_the_sitemap_is_chunked(client_with, monkeypatch):
    assert client_with().get("/sitemap-1.xml").status_code == 404
    assert client_with().get("/sitemap-x.xml").status_code == 404
    monkeypatch.setattr(sitemap, "CHUNK", 6)
    client = client_with(sats=[1])  # 11 sections + 1 entity: two parts
    assert ET.fromstring(client.get("/sitemap.xml").text).tag.endswith("sitemapindex")
    assert len(_urls(client_with(sats=[1]).get("/sitemap-2.xml").text)) == 6
    assert client_with(sats=[1]).get("/sitemap-3.xml").status_code == 404


def test_head_is_answered_like_get(client_with):
    """Validators and uptime checks probe with HEAD; a GET-only route would let it fall through
    to the SPA's not-found shell."""
    r = client_with(sats=[25544]).head("/sitemap.xml")
    assert r.status_code == 200
    assert r.headers["content-type"] == "application/xml; charset=utf-8"
    assert client_with().head("/sitemap-1.xml").status_code == 404


def test_with_the_cache_on_no_request_connection_is_opened(monkeypatch):
    """The warm list never reads the request connection, so none is opened: a warm sitemap
    costs no connect and an outage cannot hold it up."""
    from api import deps

    monkeypatch.setattr(cache, "_enabled", True)
    monkeypatch.setattr(deps, "get_conn", lambda: pytest.fail("must not connect"))
    assert list(deps.optional_db(request=None)) == [None]


def test_with_the_database_down_the_sections_are_still_served(client_with):
    r = client_with(db="down").get("/sitemap.xml")
    assert r.status_code == 200
    assert [loc for loc, _, _ in _urls(r.text)] == [
        f"{ORIGIN}{e.path}" for e in sitemap.static_entries(ROUTES)]


def test_a_failing_entity_read_is_not_a_500(client_with):
    class _Down(_StubDB):
        def execute(self, *_):
            raise psycopg.OperationalError("database is down")

    r = client_with(db=_Down((), ())).get("/sitemap.xml")
    assert r.status_code == 200
    assert len(_urls(r.text)) == len(sitemap.static_entries(ROUTES))


# ---- the entity list against a database ----------------------------------------------------


@pytest.fixture
def conn(db_conn):
    try:
        yield db_conn
    finally:
        db_conn.row_factory = None
        db_conn.rollback()


def _sat(cur, norad, object_type, status):
    cur.execute(
        "INSERT INTO satellite (norad_id, canonical_name, object_type) VALUES (%s, %s, %s) "
        "RETURNING satellite_id",
        (norad, f"TEST {norad}", object_type),
    )
    sat = cur.fetchone()[0]
    cur.execute(
        "INSERT INTO satellite_status_history (satellite_id, canonical_status, observed_at, "
        "source) VALUES (%s, %s, now(), 'satcat')",
        (sat, status),
    )
    return sat


def _owner(cur, name, sats, opclass="commercial"):
    cur.execute("INSERT INTO operator (canonical_name, operator_class) VALUES (%s, %s) "
                "RETURNING operator_id", (name, opclass))
    op = cur.fetchone()[0]
    for sat in sats:
        cur.execute(
            "INSERT INTO satellite_operator (satellite_id, operator_id, role, valid_from, source) "
            "VALUES (%s, %s, 'owner', '2020-01-01', 'test')",
            (sat, op),
        )
    return op


@pytest.mark.db
def test_active_payloads_and_payload_owners_are_listed_and_the_long_tail_is_not(conn):
    with conn.cursor() as cur:
        live = _sat(cur, 990000001, "PAYLOAD", "ACTIVE")
        dead = _sat(cur, 990000002, "PAYLOAD", "DECAYED")
        debris = _sat(cur, 990000003, "DEBRIS", "ACTIVE")
        body = _sat(cur, 990000004, "ROCKET_BODY", "INACTIVE")
        fleet = _owner(cur, "Test Sitemap Fleet Co", [live])
        history = _owner(cur, "Test Sitemap Reentered Co", [dead])
        junk = _owner(cur, "Test Sitemap Debris Co", [debris, body])
        cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
    conn.row_factory = dict_row
    paths = {e.path for e in sitemap.entity_entries(conn)}
    assert f"/resolver/{live}" in paths
    for sat in (dead, debris, body):
        assert f"/resolver/{sat}" not in paths
    assert {f"/operators/{fleet}", f"/operators/{history}"} <= paths
    assert f"/operators/{junk}" not in paths


@pytest.mark.db
def test_an_owner_code_is_not_offered_to_search_engines(conn):
    """Audit 2026-12-22 (api.A8): the sitemap listed "To Be Determined" and "United States" with
    the operators. An operator without a class is an owner code of SATCAT's, not an operator."""
    with conn.cursor() as cur:
        live = _sat(cur, 990000011, "PAYLOAD", "ACTIVE")
        country = _sat(cur, 990000012, "PAYLOAD", "ACTIVE")
        fleet = _owner(cur, "Test Sitemap Fleet Co", [live])
        code = _owner(cur, "Test Sitemap Owner Code", [country], opclass=None)
        cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
    conn.row_factory = dict_row
    paths = {e.path for e in sitemap.entity_entries(conn)}
    assert f"/operators/{fleet}" in paths and f"/operators/{code}" not in paths
    # the satellite is real, whoever owns it
    assert f"/resolver/{country}" in paths
