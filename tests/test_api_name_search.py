"""The name search of /api/satellites/search finds a satellite by any of its current names.

The graph shows one name per satellite, which is GCAT's whenever GCAT has one ("Voyager 77-2",
"Strela-2M No. 61L"). The search used to read that name only, so "Voyager 1", "COSMOS 2251",
"JWST" and every STARLINK number got "No matches" although the card prints them (audit
2026-12-22, api.A1). Every test plants its own names inside db_conn's transaction and rolls back;
the names start with an invented word, so a populated database adds nothing to the answers.
"""

import warnings
from pathlib import Path

import pytest
from fastapi import FastAPI
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.deps import get_db
from api.routers import satellites
from tests.claimfix import seed_claim

MIGRATION = (Path(__file__).resolve().parent.parent
             / "db" / "migrations" / "0033_satellite_name_search.sql")
INDEXES = ["satellite_name_trgm", "satellite_identifier_name_trgm"]


@pytest.fixture
def client(db_conn):
    db_conn.row_factory = dict_row
    app = FastAPI()
    app.include_router(satellites.router, prefix="/api")
    app.dependency_overrides[get_db] = lambda: db_conn
    yield TestClient(app)
    db_conn.rollback()


@pytest.fixture
def plant(db_conn):
    """Plant a satellite: the name it shows, then its names in the two catalogs."""
    def _plant(shown, satcat=None, gcat=None, object_type="PAYLOAD", satcat_until=None):
        with db_conn.cursor(row_factory=dict_row) as cur:
            cur.execute("INSERT INTO satellite (canonical_name, object_type) VALUES (%s, %s) "
                        "RETURNING satellite_id", (shown, object_type))
            sat = cur.fetchone()["satellite_id"]
            for source, name, until in (("satcat", satcat, satcat_until), ("gcat", gcat, None)):
                if name:
                    cur.execute(
                        "INSERT INTO satellite_identifier "
                        "(satellite_id, id_type, id_value, source, valid_to) "
                        "VALUES (%s, %s, %s, %s, %s)", (sat, f"name_{source}", name, source, until))
        return sat
    return _plant


def _search(client, q, **more):
    r = client.get("/api/satellites/search", params={"q": q, **more})
    assert r.status_code == 200, r.text
    return r.json()


def _ids(body):
    return [row["satellite_id"] for row in body["results"]]


@pytest.mark.db
def test_a_row_says_how_exactly_its_decay_date_is_known(client, plant, db_conn):
    """Reachability prints the date from here: "January 1, 2025" for a satellite of which GCAT
    knows the year only."""
    year, day, up = (plant(f"Zzvoyager {n}") for n in (1, 2, 3))
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, status) "
                    "VALUES ('gcat', 'satcat.tsv', now(), 'ok') RETURNING ingest_run_id")
        run = cur.fetchone()["ingest_run_id"]
        for sat, value in ((year, "2025?"), (day, "2025 Jan  1")):
            cur.execute("UPDATE satellite SET decay_date = '2025-01-01' WHERE satellite_id = %s",
                        (sat,))
            seed_claim(cur, sat, "gcat", "decay_date", value, run, key=f"Szz{sat}")
    rows = _search(client, "zzvoyager")["results"]
    assert {r["satellite_id"]: r["decay_precision"] for r in rows} == {
        year: "year", day: "day", up: None}


@pytest.mark.db
@pytest.mark.parametrize("q", ["Zzvoyager 1", "ZZVOYAGER-1", "zzvoyager1", "  zzvoyager   1 "])
def test_the_name_people_know_finds_the_satellite(client, plant, q):
    sat = plant("Zzvoyager 77-2", satcat="ZZVOYAGER 1", gcat="Zzvoyager 77-2")
    body = _search(client, q)
    assert _ids(body) == [sat]
    # The row shows the resolved name, so it says which name matched.
    assert body["results"][0]["canonical_name"] == "Zzvoyager 77-2"
    assert body["results"][0]["matched_name"] == "ZZVOYAGER 1"


@pytest.mark.db
def test_no_other_name_is_given_when_the_shown_one_matches_as_well(client, plant):
    """NOAA-19 and NOAA 19 are one name to the search, so the row has nothing to explain."""
    sat = plant("ZZNOAA-19", satcat="ZZNOAA 19", gcat="ZZNOAA-19")
    for q in ("zznoaa 19", "ZZNOAA-19", "zznoaa19", "zznoaa"):
        body = _search(client, q)
        assert _ids(body) == [sat], q
        assert body["results"][0]["matched_name"] is None, q


@pytest.mark.db
def test_an_exact_name_comes_first_then_a_prefix_then_the_rest(client, plant):
    """About 1,700 pieces are cataloged as COSMOS 2251 DEB, and STARLINK-10070 to 10079 all begin
    with STARLINK-1007. Within a rank, satellites come before rocket bodies and debris."""
    contains = plant("Zzreplica of Zzcosmos 2251", satcat="ZZREPLICA")
    debris = [plant(f"Zzstrela 61L debris {i:02d}", satcat="ZZCOSMOS 2251 DEB",
                    object_type="DEBRIS") for i in range(3)]
    stage = plant("Zzstrela 61L stage", satcat="ZZCOSMOS 2251 R/B", object_type="ROCKET_BODY")
    longer = plant("Zzstrela 99", satcat="ZZCOSMOS 22510")
    exact = plant("Zzstrela 61L", satcat="ZZCOSMOS 2251")
    body = _search(client, "zzcosmos 2251")
    assert _ids(body) == [exact, longer, stage, *debris, contains]
    assert body["results"][0]["matched_name"] == "ZZCOSMOS 2251"


@pytest.mark.db
def test_a_name_a_catalog_has_dropped_finds_nothing(client, plant):
    plant("Zzkept 1", satcat="ZZDROPPED 1", satcat_until="2026-01-01")
    assert _search(client, "zzdropped 1") == {"results": [], "truncated": False}


@pytest.mark.db
def test_the_answer_says_when_there_is_more_than_it_holds(client, plant):
    """Twenty rows used to be all the page knew, and it printed "20 hits" (audit api.A11)."""
    for i in range(20):
        plant(f"Zzdragon {i:02d}", satcat=f"ZZDRAGON CRS-{i}")
    body = _search(client, "zzdragon")
    assert len(body["results"]) == 20 and body["truncated"] is False
    last = plant("Zzdragon 99")
    body = _search(client, "zzdragon")
    assert len(body["results"]) == 20 and body["truncated"] is True
    assert last not in _ids(body)
    assert _search(client, "zzdragon 9")["truncated"] is False


@pytest.mark.db
def test_a_search_of_one_or_two_letters_still_finds_a_name_that_only_contains_them(client, plant):
    inside = plant("Zzseaqx")
    first = plant("Qxzz")
    ids = _ids(_search(client, "qx"))
    assert first in ids and inside in ids
    assert ids.index(first) < ids.index(inside)


@pytest.mark.db
def test_what_is_in_orbit_can_come_first(client, plant, db_conn):
    """Reachability said "All 20 matches count as decayed" of "Progress" while three of them were
    docked to the ISS: the twenty that came first had all come down (review of 2026-12-23)."""
    def came_down(sat, day="1985-06-01"):
        db_conn.execute("UPDATE satellite SET decay_date = %s WHERE satellite_id = %s", (day, sat))
        return sat

    gone = [came_down(plant(f"Zzprogress {n}")) for n in range(100, 121)]
    # a date still to come takes nothing out of orbit
    up = [plant("Zzprogress MS-464"), came_down(plant("Zzprogress MS-465"), "2999-01-01"),
          plant("Old Zzprogress")]
    assert _ids(_search(client, "zzprogress")) == gone[:20]
    body = _search(client, "zzprogress", in_orbit_first=True)
    assert _ids(body) == up + gone[:17] and body["truncated"] is True
    # two letters look for the start of a name, and that would leave one out
    gone = [came_down(plant(f"Qx{n}")) for n in range(100, 121)]
    inside = plant("Zzseaqx")
    assert inside not in _ids(_search(client, "qx"))
    assert inside in _ids(_search(client, "qx", in_orbit_first=True))


@pytest.mark.db
def test_but_the_one_with_exactly_that_name_is_first_also_when_it_came_down(client, plant, db_conn):
    """Twenty satellites whose names begin with "Starlink-53" took its place on Reachability, and
    nothing said that Starlink-53 had come down (review of 2026-12-23). Of two with that very name
    the one in orbit is first: the catalog has two that are called ISS, one of them gone in 1992."""
    gone = plant("Zzstarlink-53", satcat="ZZSTARLINK 53")
    db_conn.execute("UPDATE satellite SET decay_date = '1985-06-01' WHERE satellite_id = %s",
                    (gone,))
    longer = [plant(f"Zzstarlink-53{n}") for n in range(30, 51)]
    assert _ids(_search(client, "zzstarlink-53", in_orbit_first=True)) == [gone, *longer[:19]]
    namesake = plant("Zzstarlink 53")
    assert _ids(_search(client, "zzstarlink 53", in_orbit_first=True)) == [namesake, *longer[:19]]


@pytest.mark.db
def test_a_name_that_dozens_have_does_not_hide_what_is_in_orbit(client, plant, db_conn):
    """Rocket stages share their name. More than twenty with exactly that one had come down and
    filled the list, and the page said of all the others that they had come down as well."""
    stages = [plant(f"Zzstage {n}", satcat="ZZDELTA R/B", object_type="ROCKET_BODY")
              for n in range(10, 35)]
    db_conn.execute("UPDATE satellite SET decay_date = '1985-06-01' WHERE satellite_id = ANY(%s)",
                    (stages,))
    longer = [plant(f"Zzstage {n}", satcat=f"ZZDELTA R/B({n})") for n in (1, 2)]
    body = _search(client, "zzdelta r/b", in_orbit_first=True)
    assert _ids(body) == [stages[0], *longer, *stages[1:18]] and body["truncated"] is True
    up = plant("Zzstage 99", satcat="ZZDELTA R/B", object_type="ROCKET_BODY")
    assert _ids(_search(client, "zzdelta r/b", in_orbit_first=True)) == [
        up, *longer, *stages[:17]]


@pytest.mark.db
@pytest.mark.parametrize("q", ["%", "_", "--", "  ", "()"])
def test_a_search_without_a_letter_or_digit_finds_nothing(client, plant, q):
    plant("Zzpercent 100% (test) a_b")
    assert _search(client, q) == {"results": [], "truncated": False}


@pytest.mark.db
def test_a_number_and_a_cospar_id_are_still_looked_up_as_such(client, db_conn):
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO satellite (norad_id, cospar_id, canonical_name) "
                    "VALUES (971600001, '2097-901A', 'Zzlookup') RETURNING satellite_id")
        sat = cur.fetchone()["satellite_id"]
    for q in ("971600001", "2097-901a"):
        body = _search(client, q)
        assert _ids(body) == [sat], q
        assert body["truncated"] is False
        assert body["results"][0]["matched_name"] is None


@pytest.mark.db
def test_the_search_reads_the_indexes_of_migration_0033(db_conn):
    """The planner takes an expression index only for the very same expression, so an edit to one
    of the two texts would leave every search reading 215,000 names, unnoticed."""
    with db_conn.cursor() as cur:
        # Enough names that an index is worth reading at all.
        cur.execute(
            "WITH sat AS (INSERT INTO satellite (canonical_name) "
            "SELECT 'Zzplain ' || n FROM generate_series(1, 3000) n RETURNING satellite_id) "
            "INSERT INTO satellite_identifier (satellite_id, id_type, id_value, source) "
            "SELECT satellite_id, 'name_satcat', 'ZZPLAIN-' || satellite_id, 'satcat' FROM sat")
        for index in INDEXES:  # new rows wait in a list that makes reading the index cost more
            cur.execute("SELECT gin_clean_pending_list(%s)", (index,))
        cur.execute("ANALYZE satellite, satellite_identifier")
        cur.execute("EXPLAIN " + satellites._NAME_SEARCH_SQL,
                    {"key": "zzvoyager1", "prefix": "zzvoyager1%", "pattern": "%zzvoyager1%",
                     "in_orbit_first": True})
        plan = "\n".join(r[0] for r in cur.fetchall())
    db_conn.rollback()
    assert [index for index in INDEXES if index in plan] == INDEXES, plan


@pytest.mark.db
def test_migration_0033_can_run_again(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(MIGRATION.read_text())
    db_conn.rollback()
