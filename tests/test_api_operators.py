"""Contract + known-data tests for /api/operators and /api/operators/{id} (Task F1).

The tests from "planted graphs" on run on TEMP tables that shadow the real ones, so every expected
number is worked out by hand and they mean the same on an empty database and on a full one.
"""

import warnings

import pytest
from fastapi import FastAPI
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.deps import get_db
from api.main import app
from api.routers import operators

_LEAGUE_ROW_KEYS = {"operator_id", "canonical_name", "country", "operator_class", "parent_name",
                    "fleet_total", "fleet_on_orbit", "fleet_active"}


@pytest.fixture
def client(db_conn):
    return TestClient(app)


@pytest.mark.db
@pytest.mark.graph
def test_league_table_shape_and_ordering(client):
    r = client.get("/api/operators?limit=10&sort=fleet")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] > 0
    rows = body["rows"]
    assert 0 < len(rows) <= 10
    for row in rows:
        assert _LEAGUE_ROW_KEYS <= set(row)
        assert row["fleet_total"] >= row["fleet_on_orbit"] >= row["fleet_active"]
    # sort=fleet -> descending fleet_total.
    fleets = [row["fleet_total"] for row in rows]
    assert fleets == sorted(fleets, reverse=True)


@pytest.mark.db
def test_whole_league_never_serves_on_orbit_above_fleet(client):
    """Every operator row on every page: fleet >= on-orbit >= active >= 0."""
    offset, seen = 0, 0
    while True:
        body = client.get(f"/api/operators?limit=200&offset={offset}").json()
        for row in body["rows"]:
            assert row["fleet_total"] >= row["fleet_on_orbit"] >= row["fleet_active"] >= 0, (
                row["operator_id"])
        seen += len(body["rows"])
        offset += 200
        if not body["rows"] or offset >= body["total"]:
            break
    assert seen == body["total"]


@pytest.mark.db
@pytest.mark.graph
def test_league_total_equals_the_header_operator_count(client, db_conn):
    """The header's OPERATORS counter is count(*) of the operator table; the league used to
    count only operators holding a current fleet, so the two disagreed on every page (audit
    major 4: 1,443 in the header against 1,390 in the pager). One number, one query."""
    body = client.get("/api/operators?limit=1").json()
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM operator")
        operators = cur.fetchone()[0]
    assert body["total"] == operators
    assert 0 < body["with_fleet"] <= body["total"]
    # owning a cataloged object is not the same as having one up: reentered fleets count above
    assert 0 < body["with_on_orbit"] <= body["with_fleet"]
    # Zero-fleet operators exist, sort last, and count as zero rather than one.
    last = client.get(f"/api/operators?limit=1&offset={body['total'] - 1}").json()["rows"]
    assert last and last[0]["fleet_total"] >= 0
    if body["with_fleet"] < body["total"]:
        assert last[0]["fleet_total"] == 0
        assert last[0]["fleet_on_orbit"] == 0 and last[0]["fleet_active"] == 0


@pytest.mark.db
def test_sort_by_name_and_bad_sort(client):
    assert client.get("/api/operators?limit=5&sort=name").status_code == 200
    assert client.get("/api/operators?sort=bogus").status_code == 422
    assert client.get("/api/operators?limit=201").status_code == 422


@pytest.mark.db
@pytest.mark.graph
def test_detail_of_top_operator(client):
    top = client.get("/api/operators?limit=1&sort=fleet").json()["rows"][0]
    r = client.get(f"/api/operators/{top['operator_id']}")
    assert r.status_code == 200
    body = r.json()

    for key in ("operator", "parents", "children", "fleet_by_status", "fleet_by_regime",
                "acquisitions", "top_satellites"):
        assert key in body

    op = body["operator"]
    assert op["operator_id"] == top["operator_id"]
    assert op["fleet_total"] > 0
    assert body["fleet_by_status"], "top operator must have a non-empty status breakdown"
    assert body["fleet_by_regime"], "top operator must have a non-empty regime breakdown"
    assert body["top_satellites"], "top operator must list fleet members"
    assert len(body["top_satellites"]) <= 20
    for key in ("parents", "children", "acquisitions", "top_satellites"):
        assert isinstance(body[key], list)


@pytest.mark.db
def test_detail_exposes_mso_hierarchy(client):
    # Find a league operator that has a current parent, then verify the detail wires the edge.
    parented = None
    for offset in range(0, 1400, 200):
        rows = client.get(f"/api/operators?limit=200&offset={offset}").json()["rows"]
        parented = next((row for row in rows if row["parent_name"]), None)
        if parented:
            break
    if parented is None:
        pytest.skip("no operator with a current parent in this build")

    body = client.get(f"/api/operators/{parented['operator_id']}").json()
    assert body["parents"], "operator with a parent_name must expose it in detail.parents"
    parent_names = {p["canonical_name"] for p in body["parents"]}
    assert parented["parent_name"] in parent_names
    for p in body["parents"]:
        assert {"operator_id", "canonical_name", "relationship", "valid_from", "valid_to"} <= set(p)


@pytest.mark.db
def test_detail_unknown_id_is_404(client):
    assert client.get("/api/operators/999999999").status_code == 404


@pytest.mark.db
@pytest.mark.graph
def test_total_is_stable_past_last_row(client):
    # Regression: an offset beyond the last operator must still report the true total (not 0) and
    # return an empty page -- the windowed count(*) OVER() used to collapse once the page emptied.
    true_total = client.get("/api/operators?limit=1&offset=0").json()["total"]
    assert true_total > 0
    beyond = client.get(f"/api/operators?limit=50&offset={true_total + 500}").json()
    assert beyond["rows"] == []
    assert beyond["total"] == true_total


# ---- planted graphs ------------------------------------------------------------------------

_PLANTED_TABLES = ("operator", "operator_alias", "operator_relationship", "satellite",
                   "satellite_operator", "mv_latest_satellite_status", "mv_latest_gp_element")

ALPHA, BETA, EMPTY = 1, 2, 3


@pytest.fixture
def planted(db_conn):
    """The tables the router reads, empty, for this connection only. LIKE copies the real
    columns, so a column the router needs and the schema lacks still fails here, and whatever the
    database holds stays out of the numbers."""
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        for table in _PLANTED_TABLES:
            cur.execute(f"CREATE TEMP TABLE {table} "
                        f"(LIKE public.{table} INCLUDING DEFAULTS INCLUDING INDEXES)")
    app = FastAPI()
    app.include_router(operators.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db_conn
    try:
        yield db_conn, TestClient(app)
    finally:
        db_conn.rollback()


def _operators(cur, *rows):
    for operator_id, name, country, opclass in rows:
        cur.execute("INSERT INTO operator VALUES (%s, %s, %s, %s)",
                    (operator_id, name, country, opclass))


def _satellite(cur, n, owner, status, orbit=None, launched=None, name=None):
    """One owned satellite, with its latest status and, given (perigee, apogee) in km, elements."""
    cur.execute("INSERT INTO satellite (satellite_id, norad_id, canonical_name, object_type, "
                "launch_date) VALUES (%s, %s, %s, 'PAYLOAD', %s)",
                (n, 990000000 + n, name or f"SAT {n}", launched))
    cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, valid_from, "
                "source) VALUES (%s, %s, 'owner', '2020-01-01', 'test')", (n, owner))
    if status is not None:
        cur.execute("INSERT INTO mv_latest_satellite_status VALUES (%s, %s, now(), 'gcat')",
                    (n, status))
    if orbit is not None:
        perigee, apogee = orbit
        eccentricity = (apogee - perigee) / (2 * (6378.137 + (perigee + apogee) / 2))
        cur.execute("INSERT INTO mv_latest_gp_element (norad_id, epoch, source, eccentricity, "
                    "perigee_km, apogee_km) VALUES (%s, now(), 'test', %s, %s, %s)",
                    (990000000 + n, eccentricity, perigee, apogee))


@pytest.mark.db
@pytest.mark.parametrize("orbit,regime", [
    ((540, 560), "LEO"),
    ((1400, 1420), "LEO"),
    ((666, 39688), "HEO"),      # Arktika-M 1, "MEO" by its mean altitude
    ((1672, 38683), "HEO"),     # Arktika-M 2
    ((1145, 39245), "HEO"),     # an early-warning satellite
    ((500, 39800), "HEO"),      # Molniya
    ((24000, 47000), "HEO"),    # a Tundra orbit never comes near 2,000 km
    ((250, 35800), "HEO"),      # left in its transfer orbit
    ((8060, 8080), "MEO"),
    ((20180, 20200), "MEO"),
    ((35780, 35795), "GEO"),
    ((32600, 38970), "GEO"),    # inclined and a little elongated, like QZSS
    ((36176, 36229), "GEO"),    # W3A, retired above the belt and "HEO" by its mean altitude
    ((36326, 36441), "GEO"),    # W1, the same
])
def test_a_regime_is_named_by_the_shape_of_the_orbit(planted, orbit, regime):
    """Audit 2026-12-22 (api.A6): the regime came from the mean altitude alone, so Roskosmos's two
    Arktika-M satellites were "MEO" and Eutelsat's retired ones "HEO"."""
    db, client = planted
    with db.cursor() as cur:
        _operators(cur, (ALPHA, "Alpha", None, "commercial"))
        _satellite(cur, 1, ALPHA, "ACTIVE", orbit)
    assert client.get(f"/api/operators/{ALPHA}").json()["fleet_by_regime"] == {regime: 1}


@pytest.mark.db
def test_regimes_add_up_to_the_fleet_in_orbit(planted):
    """SpaceX showed 11,927 satellites in LEO with 11,219 in orbit: the last elements of a
    satellite outlive it."""
    db, client = planted
    with db.cursor() as cur:
        _operators(cur, (ALPHA, "Alpha", None, "commercial"))
        _satellite(cur, 1, ALPHA, "ACTIVE", (540, 560))
        _satellite(cur, 2, ALPHA, "INACTIVE", (36326, 36441))
        _satellite(cur, 3, ALPHA, None, (666, 39688))   # no status on record is not reentered
        _satellite(cur, 4, ALPHA, "ACTIVE")             # in orbit, no elements
        _satellite(cur, 5, ALPHA, "DECAYED", (180, 200))
        _satellite(cur, 6, ALPHA, "DECAYED")
    body = client.get(f"/api/operators/{ALPHA}").json()
    assert body["fleet_by_regime"] == {"LEO": 1, "GEO": 1, "HEO": 1, "NO_ELEMENTS": 1}
    assert body["fleet_by_status"] == {"ACTIVE": 2, "INACTIVE": 1, "UNKNOWN": 1, "DECAYED": 2}
    counts = {k: body["operator"][k] for k in ("fleet_total", "fleet_on_orbit", "fleet_active")}
    assert counts == {"fleet_total": 6, "fleet_on_orbit": 4, "fleet_active": 2}
    assert sum(body["fleet_by_regime"].values()) == counts["fleet_on_orbit"]


@pytest.mark.db
def test_a_fleet_that_is_all_down_has_no_regime(planted):
    db, client = planted
    with db.cursor() as cur:
        _operators(cur, (ALPHA, "Alpha", None, "commercial"))
        _satellite(cur, 1, ALPHA, "DECAYED", (180, 200))
    assert client.get(f"/api/operators/{ALPHA}").json()["fleet_by_regime"] == {}


@pytest.mark.db
def test_the_league_and_the_detail_count_one_fleet_the_same(planted):
    """Both read the latest status from mv_latest_satellite_status, so the row a reader clicks
    and the page it opens say the same numbers."""
    db, client = planted
    with db.cursor() as cur:
        _operators(cur, (ALPHA, "Alpha", None, "commercial"))
        for n, status in enumerate(["ACTIVE", "ACTIVE", "SPARE", "DECAYED", None], start=1):
            _satellite(cur, n, ALPHA, status)
    keys = ("fleet_total", "fleet_on_orbit", "fleet_active")
    row = client.get("/api/operators").json()["rows"][0]
    operator = client.get(f"/api/operators/{ALPHA}").json()["operator"]
    assert [row[k] for k in keys] == [operator[k] for k in keys] == [5, 4, 2]
