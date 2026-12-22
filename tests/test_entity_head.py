"""Per-entity heads for satellite and operator deep links (api/entity_head.py).

The pure tests build heads from fixture rows shaped like the lookup statement's output and render
them into a small inline shell; the lookup tests swap the database for a stub connection; the
TestClient tests need the built SPA at web/dist; the db tests seed a satellite with conflicting
claims and an operator in a rolled-back transaction and read their heads back.
"""

import datetime as dt
import html as html_mod
import json
import pathlib
import re
import warnings

import psycopg
import pytest
from psycopg.rows import dict_row

from api import cache, entity_head, seo
from tests.claimfix import seed_claim

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_needs_spa = pytest.mark.skipif(
    not (_ROOT / "web" / "dist" / "index.html").exists(),
    reason="SPA not built at web/dist; catch-all mount is absent",
)
ROUTES = seo.load_routes(_ROOT / "web" / "public" / "seo-routes.json")
ORIGIN, SITE = ROUTES.origin, ROUTES.site_name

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

STATUS_MAP = [["satcat", "+", "ACTIVE"], ["satcat", "D", "DECAYED"], ["gcat", "O", "UNKNOWN"],
              ["gcat", "D", "DECAYED"]]

ISS = {
    "satellite_id": 7, "norad_id": 25544, "cospar_id": "1998-067A",
    "canonical_name": "ISS (ZARYA)", "object_type": "PAYLOAD",
    "launch_date": dt.date(1998, 11, 20), "decay_date": None,
    "operator_id": 3, "operator_name": "NASA", "canonical_status": "ACTIVE",
    "claims": [], "gcat_decay_keys": [], "status_map": STATUS_MAP,
}

SPACEX = {"operator_id": 3, "canonical_name": "SpaceX", "country": "US",
          "operator_class": "commercial", "fleet_total": 9876, "fleet_on_orbit": 8000,
          "fleet_active": 7500, "parent_name": None}


def _attr(html, pattern):
    m = re.search(pattern, html, re.S)
    return m.group(1) if m else None


def _head(html):
    return {
        "title": _attr(html, r"<title>(.*?)</title>"),
        "description": _attr(html, r'name="description"\s+content="([^"]*)"'),
        "canonical": _attr(html, r'<link rel="canonical" href="([^"]*)"'),
        "og:title": _attr(html, r'property="og:title" content="([^"]*)"'),
        "og:url": _attr(html, r'property="og:url" content="([^"]*)"'),
        "twitter:description": _attr(html, r'name="twitter:description" content="([^"]*)"'),
        "robots": _attr(html, r'name="robots" content="([^"]*)"'),
        "marker": _attr(html, r'data-entity="([^"]*)"'),
    }


def _jsonld(html):
    m = re.search(r'<script type="application/ld\+json" data-entity>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


# ---- satellite heads -----------------------------------------------------------------------


def test_a_satellite_title_carries_its_name_and_norad_id():
    # web/src/__tests__/seo.test.ts pins the client's satelliteTitle to these same strings
    assert entity_head.satellite_title(ISS, SITE) == (
        "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal")
    assert entity_head.satellite_title({**ISS, "norad_id": None, "cospar_id": "2026-123A",
                                        "canonical_name": "NEW OBJECT"}, SITE) == (
        "NEW OBJECT (2026-123A) · Orbital Economy Terminal")
    assert entity_head.satellite_title({**ISS, "norad_id": None, "cospar_id": None,
                                        "canonical_name": "NAMELESS"}, SITE) == (
        "NAMELESS · Orbital Economy Terminal")


def test_a_satellite_description_is_built_from_its_fields():
    head = entity_head.satellite_head(ISS, ORIGIN, SITE)
    assert head.description == (
        "ISS (ZARYA) (NORAD 25544, COSPAR 1998-067A) is a payload launched on 1998-11-20 and "
        "owned by NASA. Status: active. From SATCAT, GCAT and Space-Track.")
    assert head.canonical_path == "/resolver/7"


def test_descriptions_put_the_facts_first_and_the_boilerplate_only_where_it_fits():
    """Snippets show about 160 characters: the page's long blurb follows short facts, a short
    one follows longer facts, and facts that fill the budget alone are never cut."""
    bare = {**ISS, "canonical_name": "X", "cospar_id": None, "norad_id": None,
            "object_type": "PAYLOAD", "launch_date": None, "operator_name": None,
            "canonical_status": None}
    assert entity_head.satellite_head(bare, ORIGIN, SITE).description == (
        "X is a payload. Identifier crosswalk, ownership history and every source's claims, "
        "resolved from SATCAT, GCAT and Space-Track.")
    long_name = {**ISS, "canonical_name": "N" * 150}
    d = entity_head.satellite_head(long_name, ORIGIN, SITE).description
    assert d.startswith("N" * 150) and d.endswith("Status: active.")
    for row in (ISS, bare):
        assert len(entity_head.satellite_head(row, ORIGIN, SITE).description) <= (
            entity_head.DESCRIPTION_BUDGET)


def test_a_reentered_object_says_when_and_missing_fields_are_left_out():
    row = {**ISS, "canonical_name": "OBJECT A", "cospar_id": None, "object_type": "DEBRIS",
           "launch_date": None, "operator_name": None, "operator_id": None,
           "canonical_status": "DECAYED", "decay_date": dt.date(2020, 1, 2)}
    assert entity_head.satellite_head(row, ORIGIN, SITE).description.startswith(
        "OBJECT A (NORAD 25544) is a debris object. It has reentered on 2020-01-02. ")
    unknown = {**row, "object_type": "UNKNOWN", "canonical_status": "UNKNOWN", "norad_id": None}
    assert entity_head.satellite_head(unknown, ORIGIN, SITE).description.startswith(
        "OBJECT A is an object. Identifier crosswalk")


def test_catalog_disagreements_are_named_with_the_resolver_badge_rules():
    claims = [
        {"attribute": "status", "source": "satcat", "value": "+", "source_key": "25544"},
        {"attribute": "status", "source": "gcat", "value": "D", "source_key": "S25544"},
        {"attribute": "decay_date", "source": "satcat", "value": "2020-01-01",
         "source_key": "25544"},
        {"attribute": "decay_date", "source": "gcat", "value": "2020 Jan  3",
         "source_key": "S25544"},
        # names that differ only in case are not a disagreement (satellites._conflict_key)
        {"attribute": "name", "source": "satcat", "value": "ISS (ZARYA)", "source_key": "25544"},
        {"attribute": "name", "source": "gcat", "value": "Iss (Zarya)", "source_key": "S25544"},
    ]
    row = {**ISS, "claims": claims, "gcat_decay_keys": ["S25544"]}
    assert "The catalogs disagree on its decay date and status." in (
        entity_head.satellite_head(row, ORIGIN, SITE).description)
    # a GCAT date on a key that did not end in a decay is a phase end, not a rival decay date
    row = {**row, "gcat_decay_keys": []}
    assert "The catalogs disagree on its status." in (
        entity_head.satellite_head(row, ORIGIN, SITE).description)


def test_a_satellite_head_is_written_into_the_shell():
    head = entity_head.satellite_head(ISS, ORIGIN, SITE)
    html, status = seo.render_head(SHELL, "/resolver/007", "utm_source=x", ROUTES, head)
    h = _head(html)
    assert status == 200
    assert h["title"] == h["og:title"] == "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal"
    assert h["description"] == h["twitter:description"]
    assert html_mod.unescape(h["description"]) == head.description
    # the canonical is the entity's own path, whatever spelling of the id was asked for
    assert h["canonical"] == h["og:url"] == f"{ORIGIN}/resolver/7"
    assert h["marker"] == "/resolver/007"
    assert h["robots"] is None
    ld = _jsonld(html)
    assert ld["@type"] == "WebPage" and ld["url"] == f"{ORIGIN}/resolver/7"
    assert ld["isPartOf"] == {"@id": f"{ORIGIN}/#website"}
    assert ld["about"]["identifier"] == [
        {"@type": "PropertyValue", "propertyID": "NORAD", "value": "25544"},
        {"@type": "PropertyValue", "propertyID": "COSPAR", "value": "1998-067A"}]
    assert ld["mentions"]["url"] == f"{ORIGIN}/operators/3"
    # crawlers that run no script read the entity's heading and description in #root
    assert "<h1>ISS (ZARYA) (NORAD 25544)</h1>" in html


def test_every_value_is_escaped_in_the_head_and_the_json_ld():
    evil = '</script><script>alert(1)</script>"&<b>'
    head = entity_head.satellite_head({**ISS, "canonical_name": evil, "operator_name": evil},
                                      ORIGIN, SITE)
    html, _ = seo.render_head(SHELL, "/resolver/7", "", ROUTES, head)
    assert "<script>alert(1)" not in html
    assert html.count("</script>") == 1  # the JSON-LD's own end tag, nothing else
    assert "&lt;/script&gt;" in _head(html)["title"]
    assert _jsonld(html)["about"]["name"] == evil  # escaped for HTML, intact as JSON


def test_an_id_that_names_nothing_is_a_404_noindex():
    html, status = seo.render_head(SHELL, "/resolver/999999", "", ROUTES, entity_head.NOT_FOUND)
    h = _head(html)
    assert status == 404
    assert h["robots"] == "noindex" and h["canonical"] is None and h["og:url"] is None
    assert h["title"] == f"Page not found · {SITE}"
    assert h["marker"] == "/resolver/999999"
    assert _jsonld(html) is None


def test_without_an_entity_the_route_head_is_unchanged():
    plain, status = seo.render_head(SHELL, "/resolver/7", "", ROUTES)
    assert (plain, status) == seo.render_head(SHELL, "/resolver/7", "", ROUTES, None)
    assert _head(plain)["title"] == f"Resolver · {SITE}" and _head(plain)["marker"] is None


# ---- operator heads ------------------------------------------------------------------------


def test_an_operator_head_reads_like_the_league_table():
    head = entity_head.operator_head({**SPACEX, "parent_name": "Holding Co"}, ORIGIN, SITE)
    assert head.title == "SpaceX · Satellite operator · Orbital Economy Terminal"
    assert head.description == (
        "SpaceX (US, commercial) owns 9,876 cataloged objects: 7,500 active and 8,000 still in "
        "orbit. Part of Holding Co. From SATCAT, GCAT and Space-Track.")
    assert head.jsonld["about"] == {
        "@type": "Organization", "@id": f"{ORIGIN}/operators/3#organization", "name": "SpaceX",
        "parentOrganization": {"@type": "Organization", "name": "Holding Co"}}
    shell, status = seo.render_head(SHELL, "/operators/3", "", ROUTES, head)
    assert status == 200 and _head(shell)["canonical"] == f"{ORIGIN}/operators/3"


def test_an_operator_with_no_fleet_says_so():
    row = {**SPACEX, "country": None, "fleet_total": 0, "fleet_on_orbit": 0, "fleet_active": 0}
    assert entity_head.operator_description(row).startswith(
        "SpaceX (commercial) owns no cataloged object today.")
    one = {**row, "fleet_total": 1, "fleet_on_orbit": 1, "fleet_active": 1}
    assert entity_head.operator_description(one).startswith(
        "SpaceX (commercial) owns 1 cataloged object: 1 active and 1 still in orbit.")


def test_an_owner_code_is_not_presented_as_a_company():
    """Audit 2026-12-22 (api.A8): an operator without a class is one of SATCAT's owner codes for a
    country, or a placeholder. Its page read "To Be Determined · Satellite operator" and "To Be
    Determined owns 50 cataloged objects", with an Organization of that name in the JSON-LD."""
    code = {**SPACEX, "operator_id": 3089, "canonical_name": "United States", "country": None,
            "operator_class": None, "fleet_total": 966, "fleet_on_orbit": 323, "fleet_active": 126}
    head = entity_head.operator_head(code, ORIGIN, SITE)
    # web/src/__tests__/seo.test.ts pins the client's operatorTitle to the same string
    assert head.title == "United States · Orbital Economy Terminal"
    assert head.description == (
        "966 cataloged objects could be matched only to the SATCAT owner code United States, not "
        "to an operator: 126 active and 323 still in orbit.")
    assert "about" not in head.jsonld
    assert "Organization" not in json.dumps(head.jsonld)
    assert head.jsonld["name"] == head.title and head.canonical_path == "/operators/3089"


def test_an_owner_code_counts_in_words_that_fit():
    code = {**SPACEX, "canonical_name": "Belgium", "country": None, "operator_class": None,
            "fleet_total": 1, "fleet_on_orbit": 0, "fleet_active": 0}
    assert entity_head.operator_description(code) == (
        "1 cataloged object could be matched only to the SATCAT owner code Belgium, not to an "
        "operator: 0 active and 0 still in orbit.")
    assert entity_head.operator_description({**code, "fleet_total": 0}) == (
        "No cataloged object is matched only to the SATCAT owner code Belgium today.")


def test_an_english_name_leads_and_the_catalogs_own_name_stays_findable():
    row = {**SPACEX, "canonical_name": "Zhongguo Weixing Wangluo Jituan YG", "country": "China",
           "operator_class": "civil", "fleet_total": 369, "fleet_on_orbit": 367,
           "fleet_active": 290, "parent_name": "Shanghai Yuanxin Weixing Keji YG"}
    head = entity_head.operator_head(row, ORIGIN, SITE)
    assert head.title == (
        "China Satellite Network Group · Satellite operator · Orbital Economy Terminal")
    assert head.description.startswith(
        "China Satellite Network Group (China, civil) owns 369 cataloged objects: 290 active and "
        "367 still in orbit. Part of Shanghai Spacecom.")
    about = head.jsonld["about"]
    assert about["name"] == "China Satellite Network Group"
    assert about["alternateName"] == "Zhongguo Weixing Wangluo Jituan YG"
    assert about["parentOrganization"]["name"] == "Shanghai Spacecom"
    assert "alternateName" not in entity_head.operator_head(SPACEX, ORIGIN, SITE).jsonld["about"]


# ---- the lookup ----------------------------------------------------------------------------


class _StubConn:
    def __init__(self, row, fail=False):
        self.row, self.fail, self.queries, self.closed = row, fail, [], 0

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, sql, params):
        if self.fail:
            raise psycopg.OperationalError("database is down")
        self.queries.append(params)

    def fetchone(self):
        return self.row

    def close(self):
        self.closed += 1


SAT = "/resolver/:satelliteId?"


def _lookup(pattern, params, conn):
    return entity_head.lookup(pattern, params, ORIGIN, SITE, connect=lambda: conn)


def test_lookup_reads_one_row_by_id_and_closes_its_connection():
    conn = _StubConn(ISS)
    head = _lookup(SAT, {"satelliteId": "7"}, conn)
    assert isinstance(head, entity_head.EntityHead) and head.canonical_path == "/resolver/7"
    assert conn.queries == [(7,)] and conn.closed == 1
    missing = _StubConn(None)
    assert _lookup(SAT, {"satelliteId": "8"}, missing) is entity_head.NOT_FOUND
    assert missing.queries == [(8,), (8,)]  # the card, then the merge log
    op_missing = _StubConn(None)
    assert _lookup("/operators/:operatorId?", {"operatorId": "8"}, op_missing) is (
        entity_head.NOT_FOUND)
    assert op_missing.queries == [(8,)]  # operators are not merged: no second read


def test_a_merged_satellite_id_moves_to_its_survivor():
    class Merged(_StubConn):
        def execute(self, sql, params):
            super().execute(sql, params)
            self.row = {"satellite_id": 9} if "merge_log" in sql else None

    assert _lookup(SAT, {"satelliteId": "8"}, Merged(None)) == entity_head.Moved("/resolver/9")


def test_the_lookup_connection_is_time_limited(monkeypatch):
    seen = {}

    def fake_get_conn(**kwargs):
        seen.update(kwargs)
        return _StubConn(ISS)

    monkeypatch.setattr(entity_head, "get_conn", fake_get_conn)
    entity_head._connect()
    assert seen == {"connect_timeout": entity_head.CONNECT_TIMEOUT_S,
                    "options": f"-c statement_timeout={entity_head.STATEMENT_TIMEOUT_MS}"}


def test_lookup_refuses_ids_that_are_not_plain_numbers_without_a_query():
    conn = _StubConn(ISS)
    for raw in ("abc", "-1", "1e3", "0x10", "²", "1" * 19):
        assert _lookup(SAT, {"satelliteId": raw}, conn) is entity_head.NOT_FOUND, raw
    assert conn.queries == []


def test_lookup_leaves_other_routes_and_bare_lists_to_the_route_head():
    conn = _StubConn(ISS)
    assert _lookup(SAT, {}, conn) is None
    assert _lookup("/buses/:slug?", {"slug": "x"}, conn) is None
    assert conn.queries == []


def test_a_database_error_falls_back_to_the_route_head():
    assert _lookup(SAT, {"satelliteId": "7"}, _StubConn(None, fail=True)) is None


def test_lookups_are_cached_including_misses(monkeypatch):
    monkeypatch.setattr(cache, "_enabled", True)
    entity_head.clear_cache()
    try:
        conn = _StubConn(ISS)
        first = _lookup(SAT, {"satelliteId": "7"}, conn)
        assert _lookup(SAT, {"satelliteId": "007"}, conn) is first
        missing = _StubConn(None)
        assert _lookup(SAT, {"satelliteId": "8"}, missing) is entity_head.NOT_FOUND
        assert _lookup(SAT, {"satelliteId": "8"}, missing) is entity_head.NOT_FOUND
        assert (conn.queries, missing.queries) == ([(7,)], [(8,), (8,)])
        monkeypatch.setattr(entity_head, "MAX_ENTRIES", 1)
        _lookup(SAT, {"satelliteId": "9"}, _StubConn(ISS))
        assert len(entity_head._cached) == 1
    finally:
        entity_head.clear_cache()


# ---- served by the app ---------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    from api.main import app

    rows = {7: ISS}
    merged = {6: {"satellite_id": 7}}  # 6 was merged into 7

    def connect():
        class Conn(_StubConn):
            def execute(self, sql, params):
                super().execute(sql, params)
                if "merge_log" in sql:
                    self.row = merged.get(params[0])
                elif "FROM satellite s" in sql:
                    self.row = rows.get(params[0])
                else:
                    self.row = SPACEX

        return Conn(None)

    monkeypatch.setattr(entity_head, "_connect", connect)
    return TestClient(app)


@_needs_spa
def test_a_satellite_deep_link_is_served_with_its_own_head(client):
    r = client.get("/resolver/7")
    assert r.status_code == 200
    h = _head(r.text)
    assert h["title"] == "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal"
    assert h["canonical"] == f"{ORIGIN}/resolver/7"
    assert _jsonld(r.text)["about"]["name"] == "ISS (ZARYA)"
    assert r.headers.get("cache-control") == "no-cache"


@_needs_spa
def test_an_operator_deep_link_is_served_with_its_own_head(client):
    r = client.get("/operators/3")
    assert r.status_code == 200
    assert _head(r.text)["title"] == "SpaceX · Satellite operator · Orbital Economy Terminal"


@_needs_spa
def test_a_merged_satellite_301s_to_its_survivor_with_the_query(client):
    r = client.get("/resolver/6?utm_source=x", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "/resolver/7?utm_source=x"


@_needs_spa
def test_a_trailing_slash_is_served_the_entity_head_marked_for_the_bare_path(client):
    # web/src/seo.ts compares the marker with location.pathname ignoring a trailing slash
    r = client.get("/resolver/7/")
    assert r.status_code == 200
    assert _head(r.text)["canonical"] == f"{ORIGIN}/resolver/7"


@_needs_spa
def test_an_unknown_or_malformed_id_is_a_404_noindex(client):
    for path in ("/resolver/8", "/resolver/abc", "/operators/x"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert _head(r.text)["robots"] == "noindex", path


@_needs_spa
def test_a_list_view_keeps_its_route_head(client):
    r = client.get("/resolver")
    assert r.status_code == 200
    assert _head(r.text)["title"] == f"Resolver · {SITE}"


@pytest.fixture
def client_without_database(monkeypatch):
    from api.main import app

    monkeypatch.setattr(entity_head, "_connect", lambda: _StubConn(None, fail=True))
    return TestClient(app)


@_needs_spa
def test_the_database_down_serves_the_route_head(client_without_database):
    r = client_without_database.get("/resolver/7")
    assert r.status_code == 200
    assert _head(r.text)["title"] == f"Resolver · {SITE}"


# ---- against a database --------------------------------------------------------------------


@pytest.fixture
def conn(db_conn):
    try:
        yield db_conn
    finally:
        db_conn.row_factory = None
        db_conn.rollback()


class _Borrowed:
    """The test's connection, lent to lookup without letting it close it."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return self._conn.cursor()

    def close(self):
        pass


@pytest.mark.db
def test_heads_from_the_lookup_statements_against_a_seeded_graph(conn):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
                    "VALUES ('test', 'entity-head', now(), now(), 'ok') RETURNING ingest_run_id")
        run = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, "
            "launch_date) VALUES (990000501, '2026-999A', 'TEST HEADSAT', 'PAYLOAD', "
            "'2026-01-02') RETURNING satellite_id")
        sat = cur.fetchone()[0]
        cur.execute("INSERT INTO satellite_status_history (satellite_id, canonical_status, "
                    "observed_at, source) VALUES (%s, 'ACTIVE', now(), 'satcat')", (sat,))
        cur.execute("INSERT INTO operator (canonical_name, country, operator_class) "
                    "VALUES ('Test Head Operator', 'US', 'commercial') RETURNING operator_id")
        op = cur.fetchone()[0]
        cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, "
                    "valid_from, source) VALUES (%s, %s, 'owner', '2026-01-01', 'test')",
                    (sat, op))
        cur.execute("INSERT INTO status_mapping (source, source_value, canonical_status) VALUES "
                    "('satcat', 'Xtest+', 'ACTIVE'), ('gcat', 'Xtest-', 'INACTIVE')")
        seed_claim(cur, sat, "satcat", "status", "Xtest+", run, key="990000501")
        seed_claim(cur, sat, "gcat", "status", "Xtest-", run, key="S990000501")
        cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
    conn.row_factory = dict_row

    head = entity_head.lookup(SAT, {"satelliteId": str(sat)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn))
    assert head.title == "TEST HEADSAT (NORAD 990000501) · Orbital Economy Terminal"
    assert head.description.startswith(
        "TEST HEADSAT (NORAD 990000501, COSPAR 2026-999A) is a payload launched on 2026-01-02 "
        "and owned by Test Head Operator. Status: active. The catalogs disagree on its status.")

    head = entity_head.lookup("/operators/:operatorId?", {"operatorId": str(op)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn))
    assert head.description.startswith(
        "Test Head Operator (US, commercial) owns 1 cataloged object: 1 active and 1 still in "
        "orbit.")

    with conn.cursor() as cur:
        cur.execute("SELECT coalesce(max(satellite_id), 0) + 1000 AS id FROM satellite")
        missing = cur.fetchone()["id"]
    assert entity_head.lookup(SAT, {"satelliteId": str(missing)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn)) is entity_head.NOT_FOUND

    # merged twice (missing -> missing+1 -> sat), with a link row that is not a merge: the
    # survivor at the end of the chain that still exists
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO merge_log (surviving_id, merged_id, rule_fired) VALUES "
            "(%(a)s, %(a)s, 'link'), (%(b)s, %(a)s, 'test'), (%(s)s, %(b)s, 'test')",
            {"a": missing, "b": missing + 1, "s": sat})
    assert entity_head.lookup(SAT, {"satelliteId": str(missing)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn)) == (
        entity_head.Moved(f"/resolver/{sat}"))


@pytest.mark.db
def test_the_lookup_connection_carries_its_statement_timeout(db_conn):
    conn = entity_head._connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW statement_timeout")
            assert cur.fetchone()["statement_timeout"] == (
                f"{entity_head.STATEMENT_TIMEOUT_MS}ms")
    finally:
        conn.close()
