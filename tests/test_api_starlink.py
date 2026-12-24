"""GET /api/starlink: the Starlink hub's counts (api/routers/starlink.py).

The pure tests cover the counting rule's Python twin and the helpers every count comes from
(month series, partial month, year to date, the 30-day window). The db tests shadow the tables
the endpoint reads with TEMP tables on one connection (as tests/test_api_stories.py does), so
they see only the rows they seed and roll back with nothing left behind.
"""

import datetime as dt
import warnings

import pytest
from psycopg.rows import dict_row

from api.deps import get_db
from api.routers.starlink import (
    STARLINK_WHERE,
    _build_starlink,
    build_payload,
    is_starlink,
    months_between,
    operational_count,
    starlink_counts,
)

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

D = dt.date
REF = D(2026, 12, 15)

# ---- the counting rule -------------------------------------------------------------------------

RULE_CASES = [
    ("STARLINK-1007", "PAYLOAD", True),
    ("Starlink-30042", "PAYLOAD", True),
    ("starlink v1.0-l1-1", "PAYLOAD", True),
    ("STARLINK-11432 [DTC]", "PAYLOAD", True),  # Direct-to-Cell, SATCAT's suffix
    ("Starlink DTC-3", "PAYLOAD", True),
    ("TINTIN A", "PAYLOAD", False),  # the 2018 prototypes
    ("STARLINK TINTIN B", "PAYLOAD", False),  # excluded even if a catalog prefixes them
    ("STARLINK-1007 DEB", "DEBRIS", False),  # debris is another object type
    ("FALCON 9 R/B", "ROCKET_BODY", False),
    ("STARLINK-1234", "UNKNOWN", False),
    ("ONEWEB-0012", "PAYLOAD", False),
    ("USA 350 (STARLINK SHELL)", "PAYLOAD", False),  # the name must begin with Starlink
    ("OBJECT A", "PAYLOAD", False),  # not named yet: counts once a catalog names it
    (None, "PAYLOAD", False),
]


@pytest.mark.parametrize(("name", "object_type", "expected"), RULE_CASES)
def test_the_counting_rule(name, object_type, expected):
    assert is_starlink(name, object_type) is expected


# ---- pure helpers ------------------------------------------------------------------------------


def test_months_between_covers_both_ends_and_crosses_years():
    assert months_between("2019-11", "2020-02") == ["2019-11", "2019-12", "2020-01", "2020-02"]
    assert months_between("2026-12", "2026-12") == ["2026-12"]
    assert months_between("2027-01", "2026-12") == []


def test_counts_month_series_runs_from_the_first_launch_to_the_reference_month():
    pairs = [
        (D(2019, 11, 11), None, 3),
        (D(2021, 1, 20), D(2026, 11, 16), 2),
        (D(2026, 12, 10), None, 2),
        (D(2019, 11, 11), D(2026, 12, 1), 1),
    ]
    c = starlink_counts(pairs, REF)
    months = [m["month"] for m in c["monthly"]]
    assert months[0] == "2019-11" and months[-1] == "2026-12"
    assert len(months) == 86 and months == sorted(months)
    by = {m["month"]: m for m in c["monthly"]}
    assert by["2019-11"] == {"month": "2019-11", "launched": 4, "reentered": 0, "in_orbit": 4,
                             "partial": False}
    assert by["2020-06"]["launched"] == 0 and by["2020-06"]["in_orbit"] == 4
    assert by["2021-01"]["in_orbit"] == 6
    assert by["2026-11"] == {"month": "2026-11", "launched": 0, "reentered": 2, "in_orbit": 4,
                             "partial": False}
    assert by["2026-12"] == {"month": "2026-12", "launched": 2, "reentered": 1, "in_orbit": 5,
                             "partial": True}
    # the partial month's count is the count at the reference date
    assert c["monthly"][-1]["in_orbit"] == c["in_orbit"] == 5
    assert c["first_launch"] == "2019-11-11"
    assert (c["launched_total"], c["reentered_total"]) == (8, 3)


def test_the_reference_month_is_complete_on_its_last_day():
    c = starlink_counts([(D(2026, 11, 2), None, 1)], D(2026, 11, 30))
    assert [m["partial"] for m in c["monthly"]] == [False]
    c = starlink_counts([(D(2026, 11, 2), None, 1)], D(2026, 11, 29))
    assert [m["partial"] for m in c["monthly"]] == [True]


def test_year_to_date_counts_the_reference_year_only():
    pairs = [
        (D(2025, 12, 31), None, 5),
        (D(2026, 1, 1), None, 2),
        (D(2025, 6, 1), D(2025, 12, 31), 3),
        (D(2025, 6, 1), D(2026, 1, 1), 4),
    ]
    c = starlink_counts(pairs, REF)
    assert c["year"] == 2026
    assert c["launched_ytd"] == 2
    assert c["reentered_ytd"] == 4


def test_the_30_day_window_excludes_its_start_and_includes_the_reference_date():
    pairs = [
        (D(2020, 1, 1), D(2026, 11, 15), 1),  # ref - 30 days: outside
        (D(2020, 1, 1), D(2026, 11, 16), 2),
        (D(2020, 1, 1), D(2026, 12, 15), 4),  # on the reference date: inside
        (D(2020, 1, 1), D(2026, 12, 16), 8),  # after it: has not happened, still in orbit
    ]
    c = starlink_counts(pairs, REF)
    assert c["reentered_30d"] == 6
    assert c["reentered_total"] == 7
    assert c["in_orbit"] == 8


def test_rows_without_a_launch_by_the_reference_date_are_not_launched():
    pairs = [
        (D(2027, 1, 3), None, 5),  # a launch date after the reference date
        (None, D(2026, 12, 1), 1),  # no launch date, but its reentry still counts
        (D(2026, 3, 1), None, 2),
    ]
    c = starlink_counts(pairs, REF)
    assert (c["launched_total"], c["in_orbit"], c["reentered_total"]) == (2, 2, 1)
    assert c["first_launch"] == "2026-03-01"
    assert c["monthly"][0]["month"] == "2026-03"


def test_an_empty_catalog_has_no_series_and_no_first_launch():
    c = starlink_counts([], REF)
    assert c["monthly"] == [] and c["first_launch"] is None and c["in_orbit"] == 0


def test_operational_is_null_without_status_data_and_zero_when_none_is_active():
    assert operational_count(None) is None
    assert operational_count({"with_status": 0, "active": 0}) is None
    assert operational_count({"with_status": 4, "active": 0}) == 0
    assert operational_count({"with_status": 4, "active": 3}) == 3


def test_payload_keys_are_the_contract():
    p = build_payload(REF, [], None, [], [])
    assert list(p) == [
        "as_of", "in_orbit", "operational", "launched_total", "reentered_total", "year",
        "launched_ytd", "reentered_ytd", "reentered_30d", "first_launch", "monthly",
        "recent_launches", "recent_reentries",
    ]


# ---- against a database --------------------------------------------------------------------

_SHADOW = """
CREATE TEMP TABLE satellite (
    satellite_id bigint, norad_id bigint, cospar_id text, canonical_name text,
    object_type text, launch_date date, decay_date date);
CREATE TEMP TABLE mv_latest_satellite_status (satellite_id bigint, canonical_status text);
CREATE TEMP TABLE v_current_claim (
    satellite_id bigint, source text, attribute text, value text);
INSERT INTO v_current_claim VALUES (2, 'gcat', 'decay_date', '2026 Dec?');
CREATE TEMP TABLE ingest_run (
    source text, endpoint text, status text, finished_at timestamptz);
INSERT INTO ingest_run VALUES
    ('celestrak', 'satcat_bulk', 'ok', '2026-12-15 07:20+00'),
    ('celestrak', 'satcat_bulk', 'failed', '2026-12-16 07:20+00'),
    ('noaa_swpc', 'kp', 'ok', '2026-12-17 07:20+00');
"""

SEED = [
    # id, norad, cospar, name, type, launched, decayed
    (1, 44713, "2019-074A", "STARLINK-1007", "PAYLOAD", D(2019, 11, 11), None),
    (2, 44714, "2019-074B", "Starlink-1008", "PAYLOAD", D(2019, 11, 11), D(2026, 12, 1)),
    (3, 70101, "2026-200A", "STARLINK-11432 [DTC]", "PAYLOAD", D(2026, 12, 10), None),
    (4, 70102, "2026-200B", "STARLINK-11433 [DTC]", "PAYLOAD", D(2026, 12, 10), None),
    (5, 43216, "2018-020B", "TINTIN A", "PAYLOAD", D(2018, 2, 22), D(2020, 9, 1)),
    (6, 43217, "2018-020C", "STARLINK TINTIN B", "PAYLOAD", D(2018, 2, 22), None),
    (7, 44800, "2019-074ZZ", "STARLINK-1007 DEB", "DEBRIS", D(2019, 11, 11), None),
    (8, 44799, "2019-074BM", "FALCON 9 R/B", "ROCKET_BODY", D(2019, 11, 11), D(2019, 12, 1)),
    (9, 44057, "2019-010A", "ONEWEB-0012", "PAYLOAD", D(2019, 2, 27), None),
    (10, 67001, "2026-001A", "STARLINK-30000", "PAYLOAD", D(2026, 1, 5), D(2026, 11, 10)),
    (11, 47001, "2021-005A", "STARLINK-2000", "PAYLOAD", D(2021, 1, 20), D(2026, 11, 15)),
    (12, 47002, "2021-005B", "STARLINK-2001", "PAYLOAD", D(2021, 1, 20), D(2026, 11, 16)),
    (13, None, "2027-001A", "STARLINK-9999", "PAYLOAD", D(2027, 1, 1), None),
    (14, 44715, "2019-074C", "STARLINK-1009", "PAYLOAD", D(2019, 11, 11), D(2027, 1, 1)),
]
STATUS = [(1, "ACTIVE"), (2, "ACTIVE"), (4, "ACTIVE"), (6, "ACTIVE"), (9, "ACTIVE"),
          (14, "UNKNOWN")]


@pytest.fixture
def seeded(db_conn):
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        cur.execute(_SHADOW)
        cur.executemany("INSERT INTO satellite VALUES (%s, %s, %s, %s, %s, %s, %s)", SEED)
        cur.executemany("INSERT INTO mv_latest_satellite_status VALUES (%s, %s)", STATUS)
    try:
        yield db_conn
    finally:
        db_conn.rollback()


EXPECTED = {
    "as_of": "2026-12-15",  # the newest ok catalog pull; a failed one and a non-catalog do not move it
    "in_orbit": 4,  # 1, 3, 4, 14 (its decay date is after as_of)
    "operational": 2,  # 1 and 4; 2 reads ACTIVE but has reentered, 6 is a TINTIN
    "launched_total": 8,
    "reentered_total": 4,  # 2, 10, 11, 12
    "year": 2026,
    "launched_ytd": 3,  # 3, 4, 10
    "reentered_ytd": 4,
    "reentered_30d": 2,  # 2 and 12; 11 reentered exactly 30 days before
    "first_launch": "2019-11-11",
    "recent_launches": [
        {"date": "2026-12-10", "payloads": 2, "lead_satellite_id": 3,
         "lead_name": "STARLINK-11432 [DTC]"},
        {"date": "2026-01-05", "payloads": 1, "lead_satellite_id": 10,
         "lead_name": "STARLINK-30000"},
        {"date": "2021-01-20", "payloads": 2, "lead_satellite_id": 11,
         "lead_name": "STARLINK-2000"},
        {"date": "2019-11-11", "payloads": 3, "lead_satellite_id": 1,
         "lead_name": "STARLINK-1007"},
    ],
    "recent_reentries": [
        {"satellite_id": 2, "name": "Starlink-1008", "norad_id": 44714, "date": "2026-12-01",
         "decay_precision": "month", "launched": "2019-11-11"},
        {"satellite_id": 12, "name": "STARLINK-2001", "norad_id": 47002,
         "date": "2026-11-16", "decay_precision": "day", "launched": "2021-01-20"},
        {"satellite_id": 11, "name": "STARLINK-2000", "norad_id": 47001,
         "date": "2026-11-15", "decay_precision": "day", "launched": "2021-01-20"},
        {"satellite_id": 10, "name": "STARLINK-30000", "norad_id": 67001,
         "date": "2026-11-10", "decay_precision": "day", "launched": "2026-01-05"},
    ],
}


@pytest.mark.db
def test_the_payload_from_seeded_rows(seeded):
    p = _build_starlink(seeded)
    monthly = p.pop("monthly")
    assert p == EXPECTED
    assert monthly[0]["month"] == "2019-11" and monthly[-1]["month"] == "2026-12"
    assert len(monthly) == 86
    by = {m["month"]: m for m in monthly}
    assert by["2019-11"] == {"month": "2019-11", "launched": 3, "reentered": 0, "in_orbit": 3,
                             "partial": False}
    assert by["2026-11"] == {"month": "2026-11", "launched": 0, "reentered": 3, "in_orbit": 3,
                             "partial": False}
    assert by["2026-12"] == {"month": "2026-12", "launched": 2, "reentered": 1, "in_orbit": 4,
                             "partial": True}


@pytest.mark.db
def test_the_endpoint_serves_the_payload(seeded):
    from api.main import app

    app.dependency_overrides[get_db] = lambda: seeded
    try:
        r = TestClient(app).get("/api/starlink")
    finally:
        app.dependency_overrides.pop(get_db, None)
    assert r.status_code == 200
    body = r.json()
    assert body["in_orbit"] == 4 and body["as_of"] == "2026-12-15"
    assert body["recent_launches"] == EXPECTED["recent_launches"]


@pytest.mark.db
def test_the_sql_rule_and_its_python_twin_agree(seeded):
    with seeded.cursor() as cur:
        cur.execute("CREATE TEMP TABLE rule_case (name text, object_type text)")
        cur.executemany("INSERT INTO rule_case VALUES (%s, %s)",
                        [(n, t) for n, t, _ in RULE_CASES])
        cur.execute(f"SELECT s.name, s.object_type, COALESCE(({STARLINK_WHERE}), false) AS hit "
                    "FROM (SELECT name AS canonical_name, name, object_type FROM rule_case) s",
                    {})
        rows = cur.fetchall()
    assert len(rows) == len(RULE_CASES)
    for r in rows:
        assert r["hit"] is is_starlink(r["name"], r["object_type"]), r


@pytest.mark.db
def test_a_launch_whose_pieces_carry_different_dates_stays_whole(db_conn):
    """The pieces of one launch can carry different launch dates (each satellite row takes the
    date of the catalog that created it). Ten launches fill the ten newest dates; the first
    launch's piece A is dated a day before every other date, so a window of the ten newest
    dates leaves it out. The group must still count all three pieces, take the earliest date and
    lead with piece A."""
    db_conn.row_factory = dict_row
    rows = []
    for i in range(10):
        day = D(2026, 11, 1 + 2 * i)
        for j, letter in enumerate("ABC"):
            sid = 3 * i + j + 1
            launched = D(2026, 10, 31) if (i, letter) == (0, "A") else day
            rows.append((sid, 70000 + sid, f"2026-{100 + i}{letter}", f"STARLINK-{sid}",
                         "PAYLOAD", launched, None))
    with db_conn.cursor() as cur:
        cur.execute(_SHADOW)
        cur.executemany("INSERT INTO satellite VALUES (%s, %s, %s, %s, %s, %s, %s)", rows)
    try:
        p = _build_starlink(db_conn)
    finally:
        db_conn.rollback()
    assert p["launched_total"] == 30
    launches = p["recent_launches"]
    assert len(launches) == 10
    assert sum(r["payloads"] for r in launches) == 30
    assert launches[-1] == {"date": "2026-10-31", "payloads": 3, "lead_satellite_id": 1,
                            "lead_name": "STARLINK-1"}
    assert launches[0] == {"date": "2026-11-19", "payloads": 3, "lead_satellite_id": 28,
                           "lead_name": "STARLINK-28"}
