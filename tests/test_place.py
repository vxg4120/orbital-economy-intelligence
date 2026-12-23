"""A craft that is not around Earth (api/place.py): what is said of it on its page, in the head of
that page and on its share card, that its operator's fleet has a group for it, and that a landing on
the Moon is not counted as a reentry. And one docked to a station: each names the other.

The db tests plant temp tables that shadow the real ones for this connection, and roll back.
"""

import datetime as dt
import warnings

import pytest
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from api import entity_head, share_card
    from api.routers import operators, satellites, stories

from api.place import (
    AWAY_SQL,
    DOCKED_SQL,
    DOWN_ELSEWHERE_SQL,
    HOST_JOIN,
    PLACE_JOIN,
    landing,
    place,
)

NIGHT = dt.date(2026, 12, 22)


@pytest.mark.parametrize("center, kind, said", [
    ("EL2", "ORB", "is at Earth's L2 point"),  # Roman, Webb
    ("EL1", "ORB", "is at Earth's L1 point"),  # SOHO
    ("EM", "ORB", "is in the Earth-Moon system"),
    ("SS", "ORB", "is on its way out of the solar system"),  # Voyager 1
    ("SU", "ORB", "is in orbit around the Sun"),
    ("MO", "ORB", "is in orbit around the Moon"),
    ("AS", "ORB", "is in orbit around an asteroid"),
    ("MO", "LAN", "landed on the Moon"),
    ("MA", "LAN", "landed on Mars"),
    ("AS", "IMP", "hit an asteroid"),  # DART
    # around Earth, landed on it, docked to the ISS, and back from the Moon
    ("EA", "ORB", None), ("EA", "LAN", None), ("25544", "DOC", None), ("MO", "R/T", None),
    ("EL1", "R/T", None),  # Genesis brought its samples home
    # nothing recorded, and codes nobody has explained
    (None, None, None), ("MO", None, None), ("ZZ", "ORB", None), ("MO", "ZZZ", None),
])
def test_what_satcat_says_of_a_craft_away_from_earth(center, kind, said):
    assert place(center, kind) == said
    assert landing(center, kind) == (said if said and not said.startswith("is ") else None)


@pytest.fixture
def db(db_conn):
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        for table in ("satellite", "operator", "operator_alias", "operator_relationship",
                      "satellite_operator", "satellite_status_history", "raw_satcat",
                      "mv_latest_satellite_status", "mv_latest_gp_element"):
            cur.execute(f"CREATE TEMP TABLE {table} "
                        f"(LIKE public.{table} INCLUDING DEFAULTS INCLUDING INDEXES)")
        cur.execute("INSERT INTO operator VALUES (1, 'Alpha', 'US', 'civil')")
        # SATCAT's word of an earlier night, and the newest
        for n, (name, decayed, was, now) in enumerate((
            ("ROMAN", None, ("EA", "ORB"), ("EL2", "ORB")),
            ("LANDER", dt.date(2026, 12, 3), ("MO", "ORB"), ("MO", "LAN")),
            ("CUBESAT", dt.date(2026, 12, 4), ("EA", "ORB"), ("EA", "ORB")),
            ("QUIET", dt.date(2026, 12, 5), (None, None), (None, None)),
            ("GEOSTATIONARY", None, ("EA", "ORB"), ("EA", "ORB")),
        ), 1):
            norad = 971900000 + n
            cur.execute("INSERT INTO satellite (satellite_id, norad_id, cospar_id, canonical_name,"
                        " object_type, launch_date, decay_date) "
                        "VALUES (%s, %s, %s, %s, 'PAYLOAD', '2026-08-30', %s)",
                        (n, norad, f"2026-199{'ABCDE'[n - 1]}", name, decayed))
            cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, "
                        "valid_from, source) VALUES (%s, 1, 'owner', '2026-08-30', 'test')", (n,))
            status = "DECAYED" if decayed else "ACTIVE"
            cur.execute("INSERT INTO satellite_status_history (satellite_id, canonical_status, "
                        "observed_at, source) VALUES (%s, %s, now(), 'satcat')", (n, status))
            cur.execute("INSERT INTO mv_latest_satellite_status VALUES (%s, %s, now(), 'satcat')",
                        (n, status))
            for run, (center, kind) in ((901, was), (902, now)):
                cur.execute("INSERT INTO raw_satcat (norad_cat_id, orbit_center, orbit_type, "
                            "ingest_run_id) VALUES (%s, %s, %s, %s)", (norad, center, kind, run))
    try:
        yield db_conn
    finally:
        db_conn.row_factory = None
        db_conn.rollback()


@pytest.mark.db
def test_the_database_tells_them_apart_as_the_words_do(db):
    centers = ("EL2", "EM", "SS", "SU", "MO", "AS", "EA", "25544", "ZZ", None)
    kinds = ("ORB", "LAN", "IMP", "DOC", "R/T", "ZZZ", None)
    with db.cursor() as cur:
        for center in centers:
            for kind in kinds:
                cur.execute("UPDATE raw_satcat SET orbit_center = %s, orbit_type = %s "
                            "WHERE norad_cat_id = 971900001 AND ingest_run_id = 902",
                            (center, kind))
                cur.execute(f"SELECT {AWAY_SQL} AS away, {DOWN_ELSEWHERE_SQL} AS down "
                            f"FROM satellite s {PLACE_JOIN} WHERE s.satellite_id = 1")
                row = cur.fetchone()
                assert row["down"] is (landing(center, kind) is not None), (center, kind)
                assert row["away"] is (place(center, "ORB") is not None), (center, kind)
        cur.execute("DELETE FROM raw_satcat")
        cur.execute(f"SELECT {AWAY_SQL} AS away, {DOWN_ELSEWHERE_SQL} AS down "
                    f"FROM satellite s {PLACE_JOIN} WHERE s.satellite_id = 1")
        assert cur.fetchone() == {"away": False, "down": False}


@pytest.mark.db
def test_the_page_of_a_craft_says_where_it_is(db):
    def said():
        return [satellites.detail(n, db=db)["satellite"]["place"] for n in (1, 2, 3, 4)]
    assert said() == ["is at Earth's L2 point", "landed on the Moon", None, None]
    assert [satellites.detail(n, db=db)["satellite"]["ending"] for n in (1, 2, 3)] == [
        None, "It landed on the Moon on 2026-12-03.", None]
    # the landing is in GCAT, and SATCAT still has the craft in orbit around the Moon
    with db.cursor() as cur:
        cur.execute("UPDATE raw_satcat SET orbit_type = 'ORB' WHERE orbit_type = 'LAN'")
    assert said() == ["is at Earth's L2 point", None, None, None]


@pytest.mark.db
def test_a_station_and_what_is_docked_to_it_name_each_other(db):
    """Satellite 5 is the station here. ROMAN and QUIET arrive, QUIET leaves again, and CUBESAT
    burned up while SATCAT still had it docked."""
    def docked(n):
        page = satellites.detail(n, db=db)
        return ((page["docked_to"] or {}).get("name"), [c["name"] for c in page["docked"]],
                page["satellite"]["place"])

    with db.cursor() as cur:
        cur.execute("UPDATE satellite SET decay_date = NULL WHERE satellite_id = 4")
        for norad, was, now in ((971900001, "EA", "971900005"), (971900004, "971900005", "EA"),
                                (971900003, "971900005", "971900005")):
            for run, host in ((901, was), (902, now)):
                cur.execute("UPDATE raw_satcat SET orbit_center = %s, orbit_type = %s "
                            "WHERE norad_cat_id = %s AND ingest_run_id = %s",
                            (host, "ORB" if host == "EA" else "DOC", norad, run))
    assert docked(5) == (None, ["ROMAN"], None)
    assert docked(1) == ("GEOSTATIONARY", [], None)
    assert docked(3) == docked(4) == docked(2)[:2] + (None,) == (None, [], None)
    with db.cursor() as cur:
        cur.execute(entity_head._SATELLITE_SQL, (1,))
        head = entity_head.satellite_head(cur.fetchone(), "https://example.org", "Site")
        assert "According to SATCAT, it is docked to GEOSTATIONARY." in head.description
        assert head.card.line == "payload · Alpha"  # around Earth, and so its orbit is today's
        # a number that is no craft of ours, and what is no number
        for center in ("971909999", "99999999999999999999", "-1", "", None):
            cur.execute("UPDATE raw_satcat SET orbit_center = %s WHERE norad_cat_id = 971900001",
                        (center,))
            cur.execute(f"SELECT host.satellite_id FROM satellite s {PLACE_JOIN} {HOST_JOIN} "
                        "WHERE s.satellite_id = 1")
            assert cur.fetchall() == [{"satellite_id": None}], center


@pytest.mark.db
def test_a_station_finds_its_visitors_through_the_index_of_migration_0034(db_conn):
    with db_conn.cursor() as cur:
        # Enough craft that it matters which index is read: of an empty table any is as good.
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at) "
                    "VALUES ('test', 'test', now()) RETURNING ingest_run_id")
        cur.execute(
            "INSERT INTO raw_satcat (norad_cat_id, ingest_run_id, orbit_center, orbit_type) "
            "SELECT 971000000 + n, %s, CASE WHEN n %% 500 = 0 THEN '25544' ELSE 'EA' END, "
            "CASE WHEN n %% 500 = 0 THEN 'DOC' ELSE 'ORB' END FROM generate_series(1, 5000) n",
            cur.fetchone())
        cur.execute("ANALYZE raw_satcat")
        cur.execute("EXPLAIN " + DOCKED_SQL, {"norad_id": 25544})
        plan = "\n".join(r[0] for r in cur.fetchall())
    db_conn.rollback()
    assert "raw_satcat_docked" in plan, plan


@pytest.mark.db
def test_so_do_the_head_of_its_page_and_its_share_card(db):
    def head(n):
        with db.cursor() as cur:
            cur.execute(entity_head._SATELLITE_SQL, (n,))
            return entity_head.satellite_head(cur.fetchone(), "https://example.org", "Site")

    roman, lander, cubesat = (head(n) for n in (1, 2, 3))
    assert "Status: active. According to SATCAT, it is at Earth's L2 point." in roman.description
    assert roman.card.line == "payload · Alpha · at Earth's L2 point"
    assert "It landed on the Moon on 2026-12-03." in lander.description
    assert "According to SATCAT" not in lander.description  # said already
    assert (lander.card.status, lander.card.line) == ("Landed on the Moon", "payload · Alpha")
    assert ("Landed", "2026") in [(f.label, f.value) for f in lander.card.facts]
    assert "SATCAT, it" not in cubesat.description and cubesat.card.line == "payload · Alpha"


def test_the_card_of_a_craft_that_left_shows_its_orbit_as_the_past():
    """A mission to the Moon circles Earth for weeks. Its card said "in orbit around the Moon" and
    drew that old orbit as the present one, "perigee 512 km up"."""
    row = {"canonical_name": "LUNAR ORBITER", "canonical_status": "ACTIVE", "norad_id": 971900009,
           "object_type": "PAYLOAD", "launch_date": dt.date(2026, 11, 20), "perigee_km": 512.0,
           "apogee_km": 65000.0, "elements_epoch": NIGHT - dt.timedelta(days=12)}
    away = share_card.satellite_card(row, [], where="is in orbit around the Moon", today=NIGHT)
    assert away.line == "payload · in orbit around the Moon"
    assert away.figure.last_seen == "Dec 10, 2026"
    assert [f.label for f in away.facts] == ["NORAD id", "Launched"]
    here = share_card.satellite_card(row, [], today=NIGHT)
    assert here.figure.last_seen is None
    assert [f.label for f in here.facts] == ["NORAD id", "Launched", "Perigee", "Apogee"]


@pytest.mark.db
def test_a_landing_on_the_moon_is_not_a_reentry(db):
    """The overview counted every decay date of a payload: a lander on the Moon has one."""
    with db.cursor() as cur:
        cur.execute(stories._WINDOW_SQL, {"ref": NIGHT, "days": 30})
        assert cur.fetchone()["payloads_reentered"] == 2
        cur.execute(stories._MONTHLY_SQL, {"ref": NIGHT, "scan": 6})
        months = {r["month"]: (r["launched"], r["reentered"]) for r in cur.fetchall()}
        assert (months["2026-08"], months["2026-12"]) == ((5, 0), (0, 2))
        cur.execute(stories._NOTABLE_REENTRIES_SQL, {"ref": NIGHT, "days": 30, "n": 8})
        assert [r["name"] for r in cur.fetchall()] == ["QUIET", "CUBESAT"]


@pytest.mark.db
def test_a_fleet_has_a_group_for_what_is_not_around_earth(db):
    fleet = operators.detail(1, db=db)
    assert fleet["fleet_by_regime"] == {"AWAY": 1, "NO_ELEMENTS": 1}
    assert sum(fleet["fleet_by_regime"].values()) == fleet["operator"]["fleet_on_orbit"] == 2
    # Element sets are orbits around Earth. The one that a craft left behind says where it was: it
    # kept a lunar orbiter among those in HEO for good.
    with db.cursor() as cur:
        cur.execute("INSERT INTO mv_latest_gp_element (norad_id, epoch, source, eccentricity, "
                    "perigee_km, apogee_km) VALUES (971900001, now(), 'test', 0.8, 512, 65000), "
                    "(971900005, now(), 'test', 0, 35780, 35790)")
    assert operators.detail(1, db=db)["fleet_by_regime"] == {"AWAY": 1, "GEO": 1}
