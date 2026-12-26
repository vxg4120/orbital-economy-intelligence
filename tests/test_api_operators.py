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
from api.operator_names import display_name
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
                   "satellite_operator", "mv_latest_satellite_status", "mv_latest_gp_element",
                   "raw_satcat", "v_current_claim")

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
def test_a_partner_sees_the_joint_satellites_and_does_not_count_them(planted):
    """GCAT gives JWST to "GSFC/ESA". ESA's page names it with its owner; its fleet does not grow,
    and a partnership that ended when the partner bought the owner is not listed."""
    db, client = planted
    with db.cursor() as cur:
        _operators(cur, (ALPHA, "Alpha", None, "civil"), (BETA, "Beta", None, "civil"))
        for n, status in ((1, "DECAYED"), (2, "ACTIVE"), (3, None), (4, "ACTIVE")):
            _satellite(cur, n, ALPHA, status, launched=f"202{n}-01-01")
        cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, valid_from, "
                    "valid_to, source) VALUES (1, 2, 'partner', '2020-01-01', NULL, 'resolve'), "
                    "(2, 2, 'partner', '2020-01-01', NULL, 'resolve'), "
                    "(3, 2, 'partner', '2020-01-01', NULL, 'resolve'), "
                    "(4, 2, 'partner', '2020-01-01', '2024-07-01', 'resolve')")
    beta = client.get(f"/api/operators/{BETA}").json()
    assert beta["operator"]["fleet_total"] == 0 and beta["fleet_by_status"] == {}
    assert beta["partner_in"]["total"] == 3
    assert [r["satellite_id"] for r in beta["partner_in"]["rows"]] == [3, 2, 1]  # what is up first
    assert beta["partner_in"]["rows"][1] == {
        "satellite_id": 2, "norad_id": 990000002, "canonical_name": "SAT 2", "owner_id": ALPHA,
        "owner_name": "Alpha", "canonical_status": "ACTIVE"}
    alpha = client.get(f"/api/operators/{ALPHA}").json()
    assert alpha["operator"]["fleet_total"] == 4
    assert alpha["partner_in"] == {"total": 0, "rows": []}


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


# ---- the whole fleet -----------------------------------------------------------------------


def _fleet(cur):
    _operators(cur, (ALPHA, "Alpha", None, "commercial"), (BETA, "Beta", None, "commercial"),
               (EMPTY, "Empty", None, "commercial"))
    # planted out of order; 3, 1 and 5 share a launch day, 7 has no date
    _satellite(cur, 3, ALPHA, "ACTIVE", launched="2026-03-01")
    _satellite(cur, 1, ALPHA, "DECAYED", launched="2026-03-01")
    _satellite(cur, 7, ALPHA, None)
    _satellite(cur, 2, ALPHA, "ACTIVE", launched="2019-05-24")
    _satellite(cur, 5, ALPHA, "ACTIVE", launched="2026-03-01")
    _satellite(cur, 4, ALPHA, "INACTIVE", launched="2026-11-30")
    _satellite(cur, 9, BETA, "ACTIVE", launched="2026-12-01")
    # formerly ALPHA's
    _satellite(cur, 8, BETA, "ACTIVE", launched="2026-12-02")
    cur.execute("INSERT INTO satellite_operator VALUES (8, 1, 'owner', '2019-01-01', "
                "'2020-01-01', 'test')")
    cur.execute("INSERT INTO satellite_operator VALUES (9, 1, 'manufacturer', '2019-01-01', "
                "NULL, 'test')")


@pytest.mark.db
def test_the_whole_fleet_is_listed_newest_launch_first(planted):
    db, client = planted
    with db.cursor() as cur:
        _fleet(cur)
    body = client.get(f"/api/operators/{ALPHA}/satellites").json()
    assert body["total"] == 6
    assert [r["satellite_id"] for r in body["rows"]] == [4, 1, 3, 5, 2, 7]
    assert body["rows"][0] == {
        "satellite_id": 4, "norad_id": 990000004, "cospar_id": None, "canonical_name": "SAT 4",
        "object_type": "PAYLOAD", "launch_date": "2026-11-30", "decay_date": None,
        "decay_precision": None, "canonical_status": "INACTIVE"}
    assert body["rows"][-1]["canonical_status"] == "UNKNOWN", "no status on record"


@pytest.mark.db
def test_a_fleet_says_how_exactly_each_decay_date_is_known(planted):
    """GCAT gives HETE 2 the year 2025 and no more, and the list said "decay date 2025-01-01"."""
    db, client = planted
    with db.cursor() as cur:
        _fleet(cur)
        for n, day, claims in ((1, "2025-01-01", {"gcat": "2025?"}),
                               (2, "2022-04-01", {"gcat": "2022 Apr?"}),
                               (3, "2022-04-01", {"gcat": "2022 Apr", "satcat": "2022-04-01"}),
                               (5, "2022-04-02", {"gcat": "2022 Apr  2"})):
            cur.execute("UPDATE satellite SET decay_date = %s WHERE satellite_id = %s", (day, n))
            for source, value in claims.items():
                cur.execute("INSERT INTO v_current_claim (satellite_id, source, attribute, value) "
                            "VALUES (%s, %s, 'decay_date', %s)", (n, source, value))
    rows = client.get(f"/api/operators/{ALPHA}/satellites").json()["rows"]
    assert {r["satellite_id"]: r["decay_precision"] for r in rows} == {
        1: "year", 2: "month", 3: "day", 5: "day", 4: None, 7: None}


@pytest.mark.db
def test_fleet_pages_neither_repeat_nor_skip_a_satellite(planted):
    """Sixty satellites go up on one rocket, so a page can end in the middle of a launch day."""
    db, client = planted
    with db.cursor() as cur:
        _fleet(cur)
    pages = [client.get(f"/api/operators/{ALPHA}/satellites?limit=2&offset={offset}").json()
             for offset in (0, 2, 4, 6)]
    assert [[r["satellite_id"] for r in p["rows"]] for p in pages] == [[4, 1], [3, 5], [2, 7], []]
    assert {p["total"] for p in pages} == {6}


@pytest.mark.db
def test_each_status_of_a_fleet_lists_as_many_as_the_chart_counts(planted):
    db, client = planted
    with db.cursor() as cur:
        _fleet(cur)
    by_status = client.get(f"/api/operators/{ALPHA}").json()["fleet_by_status"]
    assert by_status == {"ACTIVE": 3, "DECAYED": 1, "INACTIVE": 1, "UNKNOWN": 1}
    for status, n in by_status.items():
        body = client.get(f"/api/operators/{ALPHA}/satellites?status={status}").json()
        assert body["total"] == len(body["rows"]) == n, status
        assert {r["canonical_status"] for r in body["rows"]} == {status}
    none = client.get(f"/api/operators/{ALPHA}/satellites?status=GRAVEYARD").json()
    assert none == {"rows": [], "total": 0}


@pytest.mark.db
def test_a_fleet_list_refuses_what_it_does_not_know(planted):
    db, client = planted
    with db.cursor() as cur:
        _fleet(cur)
    assert client.get(f"/api/operators/{EMPTY}/satellites").json() == {"rows": [], "total": 0}
    assert client.get("/api/operators/404/satellites").status_code == 404
    for bad in ("status=bogus", "status=active", "limit=0", "limit=201", "offset=-1"):
        assert client.get(f"/api/operators/{ALPHA}/satellites?{bad}").status_code == 422, bad


# ---- finding an operator -------------------------------------------------------------------

SPACESAIL, SATNET = 10, 11


def _names(cur):
    _operators(
        cur, (ALPHA, "SpaceX", "United States", "commercial"),
        (BETA, "EchoStar", "United States", "commercial"),
        (EMPTY, "100% Orbital_Works", None, "commercial"),
        (SPACESAIL, "Shanghai Yuanxin Weixing Keji YG", "China", "commercial"),
        (SATNET, "Zhongguo Weixing Wangluo Jituan YG", "China", "civil"))
    cur.execute("INSERT INTO operator_alias VALUES (%s, 'SPXS', 'gcat_orgs'), "
                "(%s, 'Starlink', 'seed'), (%s, 'SpaceX Starlink', 'seed'), "
                "(%s, 'Hughes Network Systems', 'seed'), (%s, 'Hughes', 'seed')",
                (ALPHA, ALPHA, ALPHA, BETA, BETA))
    _satellite(cur, 1, ALPHA, "ACTIVE")
    _satellite(cur, 2, ALPHA, "ACTIVE")
    _satellite(cur, 3, SPACESAIL, "DECAYED")


def _found(client, q, **params):
    body = client.get("/api/operators", params={"q": q, **params}).json()
    return [r["canonical_name"] for r in body["rows"]]


@pytest.mark.db
def test_an_operator_is_found_by_its_name_its_aliases_and_its_english_name(planted):
    """Audit 2026-12-22 (web.enh2): 1,483 operators in pages of 100 and no search. The Overview
    says "China Satellite Network Group" where the catalog says "Zhongguo Weixing Wangluo"."""
    db, client = planted
    with db.cursor() as cur:
        _names(cur)
    assert _found(client, "spacex") == ["SpaceX"]
    assert _found(client, "  SpaceX ") == ["SpaceX"]
    assert _found(client, "starlink") == ["SpaceX"]
    assert _found(client, "spxs") == ["SpaceX"]
    assert _found(client, "satellite network") == ["Zhongguo Weixing Wangluo Jituan YG"]
    assert _found(client, "weixing") == [
        "Shanghai Yuanxin Weixing Keji YG", "Zhongguo Weixing Wangluo Jituan YG"]
    assert _found(client, "shanghai spacesail") == ["Shanghai Yuanxin Weixing Keji YG"]
    assert _found(client, "no such operator") == []


@pytest.mark.db
def test_a_search_counts_its_matches_and_keeps_sort_and_pages(planted):
    db, client = planted
    with db.cursor() as cur:
        _names(cur)
    body = client.get("/api/operators?q=weixing&limit=1&offset=1").json()
    assert (body["total"], body["with_fleet"], body["with_on_orbit"]) == (2, 1, 0)
    assert [r["operator_id"] for r in body["rows"]] == [SATNET]
    whole = client.get("/api/operators").json()
    assert whole["total"] == 5
    for blank in ("", "   "):
        assert client.get("/api/operators", params={"q": blank}).json() == whole


@pytest.mark.db
def test_the_name_sort_follows_the_name_the_page_prints(planted):
    """China Satellite Network Group belongs under C, whatever the catalog calls it."""
    db, client = planted
    with db.cursor() as cur:
        _names(cur)
    rows = client.get("/api/operators?sort=name").json()["rows"]
    assert [display_name(r["canonical_name"]) for r in rows] == [
        "100% Orbital_Works", "China Satellite Network Group", "EchoStar",
        "Shanghai Spacesail Technologies", "SpaceX"]


@pytest.mark.db
def test_a_search_takes_its_letters_as_they_are(planted):
    db, client = planted
    with db.cursor() as cur:
        _names(cur)
    assert _found(client, "%") == _found(client, "_") == ["100% Orbital_Works"]
    assert _found(client, "\\") == []
    # Postgres text cannot hold a NUL, and the driver raises on one
    assert client.get("/api/operators?q=space%00x").status_code == 200


@pytest.mark.db
@pytest.mark.parametrize("q", ["Universität Berlin", "universita\u0308t berlin", "bölkow", "Bolkow"])
def test_accents_do_not_count_in_a_search(planted, q):
    """GCAT leaves the accents out of nearly every name and writes them in a few, and a reader may
    do either. The second spelling is how a Mac can send an accent: as a sign of its own."""
    db, client = planted
    with db.cursor() as cur:
        _operators(cur, (ALPHA, "Technische Universitat Berlin", "Germany", "academic"),
                   (BETA, "Messerschmitt-Bölkow-Blohm GMbH (MBB)", "Germany", "commercial"),
                   (EMPTY, "Berlin Space Technologies", "Germany", "commercial"))
        # the spelling that a renamed operator had before
        cur.execute("INSERT INTO operator_alias VALUES (%s, %s, 'gcat_orgs')",
                    (BETA, r'Messerschmitt-B\"olkow-Blohm GMbH (MBB)'))
    rows = client.get("/api/operators", params={"q": q}).json()["rows"]
    assert [(r["operator_id"], r["matched_alias"]) for r in rows] == [
        (ALPHA if "berlin" in q.lower() else BETA, None)]


@pytest.mark.db
def test_a_hit_by_another_name_says_which(planted):
    """A reader who types "hughes" and gets EchoStar has to be told why."""
    db, client = planted
    with db.cursor() as cur:
        _names(cur)

    def alias(q):
        return {r["canonical_name"]: r["matched_alias"]
                for r in client.get("/api/operators", params={"q": q}).json()["rows"]}

    assert alias("hughes") == {"EchoStar": "Hughes"}
    assert alias("spacex") == {"SpaceX": None}, "its own name matches"
    assert alias("spacesail") == {"Shanghai Yuanxin Weixing Keji YG": None}, "its English name does"
    assert alias("") == dict.fromkeys(
        ("SpaceX", "EchoStar", "100% Orbital_Works", "Shanghai Yuanxin Weixing Keji YG",
         "Zhongguo Weixing Wangluo Jituan YG"))
