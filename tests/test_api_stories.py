"""GET /api/stories: the landing's story facts (docs/specs/landing-stories.md).

The shape test is DB-marked and read-only (a GET through TestClient, nothing seeded). The rest
exercise the pure helpers that carry the honesty rules: which month the constellation series
stop at, which months are partial, and how country-level owners are kept out of the ranking.
"""

import datetime as dt
import warnings

import pytest
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

# TestClient's transport import emits a StarletteDeprecationWarning at import time; suppress it
# here so the module imports cleanly under `pytest -W error` (same as tests/test_api_stats.py).
with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.main import app
from api.routers.stories import (
    _MONTHLY_SQL,
    _NOTABLE_REENTRIES_SQL,
    _STORMS_SQL,
    _WINDOW_SQL,
    _build_stories,
    complete_through,
    gcat_day,
    is_partial,
    last_full_month,
    month_end,
    next_month_start,
    notable_reentry,
    pending_after,
    split_fleet,
    trim_series,
)
from tests.claimfix import seed_claim


@pytest.fixture
def client(db_conn):  # db_conn: skips when the dev DB is unreachable
    return TestClient(app)


@pytest.mark.db
@pytest.mark.graph
def test_stories_shape(client):
    r = client.get("/api/stories")
    assert r.status_code == 200
    body = r.json()

    assert set(body) >= {
        "as_of", "launches_monthly", "last_30d", "recent_launches", "reentries",
        "constellations", "attribution", "active_fleet", "storms",
    }
    dt.date.fromisoformat(body["as_of"])

    months = body["launches_monthly"]
    assert len(months) == 13
    assert [m["month"] for m in months] == sorted(m["month"] for m in months)
    assert months[-1]["month"] == body["as_of"][:7]
    assert all(not m["partial"] for m in months[:-1])
    for m in months:
        assert set(m) == {"month", "launched", "reentered", "partial"}

    assert set(body["last_30d"]) == {"launches", "payloads_launched", "payloads_reentered"}
    assert body["last_30d"]["payloads_launched"] >= body["last_30d"]["launches"]

    launches = body["recent_launches"]
    assert 0 < len(launches) <= 10
    for g in launches:
        assert set(g) >= {"launch_key", "date", "lead_name", "payloads", "objects", "owner",
                          "owner_attributed"}
        assert g["payloads"] >= 1 and g["objects"] >= g["payloads"]
        assert isinstance(g["owner_attributed"], bool)
    assert [g["date"] for g in launches] == sorted((g["date"] for g in launches), reverse=True)

    re = body["reentries"]
    assert re["window_days"] == 30
    assert re["payloads"] == body["last_30d"]["payloads_reentered"]
    assert re["starlink_v1"] <= re["starlink"] <= re["payloads"]
    assert len(re["notable"]) <= 8
    assert all(not n["name"].lower().startswith("starlink") for n in re["notable"])
    for n in re["notable"]:
        assert isinstance(n["deployed_from_iss"], bool)
        if n["released"] is not None:
            assert n["deployed_from_iss"] and n["released"] <= n["date"]

    keys = [c["key"] for c in body["constellations"]]
    assert keys == ["starlink", "oneweb", "kuiper", "qianfan", "guowang"]
    att = body["attribution"]
    assert set(att) == {"pending_payloads", "since", "complete_through"}
    for c in body["constellations"]:
        assert set(c) == {"key", "operator", "in_orbit_now", "added_12m", "series"}
        assert len(c["series"]) <= 24
        if c["series"]:
            assert c["series"][-1]["month"] == att["complete_through"]

    fleet = body["active_fleet"]
    assert len(fleet["top"]) <= 6
    assert fleet["total"] == sum(t["n"] for t in fleet["top"]) + fleet["country_only"] + fleet[
        "other"
    ]
    assert fleet["top"] == sorted(fleet["top"], key=lambda t: -t["n"])

    for s in body["storms"]:
        assert s["level"] in {"G1", "G2", "G3", "G4", "G5"}
        assert isinstance(s["kp_max"], float)


# ---- pure helpers ------------------------------------------------------------------------------


def _m(month, launched, attributed):
    return {"month": month, "launched": launched, "attributed": attributed}


def test_complete_through_stops_before_the_first_lagging_month():
    months = [
        _m("2026-05", 360, 338),
        _m("2026-06", 379, 373),
        _m("2026-07", 428, 240),  # 56%: GCAT has not attributed these yet
        _m("2026-08", 326, 1),
        _m("2026-09", 249, 5),
    ]
    assert complete_through(months) == "2026-06"


def test_complete_through_ignores_a_well_attributed_month_after_the_gap():
    # a later month that happens to pass must not extend the series across a lagging month,
    # because its month-end count would still be missing the earlier month's payloads
    months = [_m("2026-06", 100, 95), _m("2026-07", 100, 10), _m("2026-08", 20, 20)]
    assert complete_through(months) == "2026-06"


def test_complete_through_threshold_edge_and_empty_months():
    assert complete_through([_m("2026-01", 10, 8), _m("2026-02", 10, 7)]) == "2026-01"
    assert complete_through([_m("2026-01", 10, 9), _m("2026-02", 0, 0)]) == "2026-02"
    assert complete_through([_m("2026-01", 10, 1)]) is None
    assert complete_through([]) is None


def test_pending_after_counts_only_months_past_complete_through():
    months = [_m("2026-06", 379, 373), _m("2026-07", 428, 240), _m("2026-08", 326, 1)]
    assert pending_after(months, "2026-06") == (428 - 240) + (326 - 1)
    assert pending_after(months, None) == 6 + 188 + 325


def test_month_helpers():
    assert month_end("2026-02") == dt.date(2026, 2, 28)
    assert month_end("2024-02") == dt.date(2024, 2, 29)
    assert month_end("2026-12") == dt.date(2026, 12, 31)
    assert next_month_start("2026-06") == dt.date(2026, 7, 1)
    assert next_month_start("2026-12") == dt.date(2027, 1, 1)


def test_partial_month_flags():
    ref = dt.date(2026, 10, 16)
    assert is_partial("2026-10", ref) is True
    assert is_partial("2026-09", ref) is False
    # the month is whole once the reference date reaches its last day
    assert is_partial("2026-10", dt.date(2026, 10, 31)) is False
    assert is_partial("2026-11", ref) is True


def test_trim_series_keeps_the_newest_months_through_the_cutoff():
    rows = [{"month": f"2025-{m:02d}", "in_orbit": m} for m in range(1, 13)]
    kept = trim_series(rows, "2025-10", n=3)
    assert [r["month"] for r in kept] == ["2025-08", "2025-09", "2025-10"]
    assert trim_series(rows, None) == []


def test_split_fleet_keeps_country_placeholders_out_of_the_ranking():
    rows = [
        {"owner": "SpaceX", "attributed": True, "n": 600},
        {"owner": "United States", "attributed": False, "n": 150},
        {"owner": "Eutelsat", "attributed": True, "n": 100},
        {"owner": "Amazon", "attributed": True, "n": 50},
        {"owner": None, "attributed": False, "n": 25},
        {"owner": "Planet Labs", "attributed": True, "n": 75},
    ]
    out = split_fleet(rows, top_n=2)
    assert out["total"] == 1000
    assert [t["operator"] for t in out["top"]] == ["SpaceX", "Eutelsat"]
    assert out["top"][0]["pct"] == 60.0
    assert out["country_only"] == 175
    assert out["other"] == 125  # Amazon + Planet Labs


def test_last_full_month_never_claims_a_month_still_in_progress():
    ref = dt.date(2026, 10, 16)
    assert last_full_month("2026-10", ref) == "2026-09"
    assert last_full_month("2026-06", ref) == "2026-06"
    assert last_full_month(None, ref) is None
    assert last_full_month("2026-10", dt.date(2026, 10, 31)) == "2026-10"


# ---- ISS-deployed reentries (audit 2026-11-13) --------------------------------------------------


def test_gcat_day_reads_the_vague_date_formats():
    assert gcat_day("2026 Feb  3 1055") == dt.date(2026, 2, 3)
    assert gcat_day("2016 May 10?") == dt.date(2016, 5, 10)  # GCAT's uncertainty mark
    assert gcat_day("2023 Jan  3 1556:08") == dt.date(2023, 1, 3)
    for blank in (None, "", "-", "2026 Feb 30", "2026 Foo  3"):
        assert gcat_day(blank) is None


def _reentry(**over):
    row = {"satellite_id": 67633, "name": "LEOPARD", "date": dt.date(2026, 11, 3),
           "decay_precision": "day", "launched": dt.date(1998, 11, 20),
           "owner": "Kyushu Institute of Technology",
           "deployed_from_iss": True, "gcat_sdate": "2026 Feb  3 1055"}
    row.update(over)
    return row


def test_notable_reentry_carries_the_release_date_of_an_iss_deployed_satellite():
    """LEOPARD read "28.0 years up" because SATCAT dates it to Zarya's launch; GCAT says the
    station released it on 2026-02-03, 273 days before it reentered."""
    out = notable_reentry(_reentry())
    assert out["launched"] == "1998-11-20"  # the catalog's date is kept as it is
    assert out["deployed_from_iss"] is True
    assert out["released"] == "2026-02-03"
    assert (dt.date(2026, 11, 3) - dt.date.fromisoformat(out["released"])).days == 273


@pytest.mark.db
def test_the_latest_reentries_are_dated_no_more_exactly_than_the_catalogs_do(db_conn):
    """GCAT's "2996 Dec?" stood in the list as December 1, the day the graph keeps it as."""
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
                    "VALUES ('gcat', 'gcat_satcat', '2996-12-15', '2996-12-15', 'ok') "
                    "RETURNING ingest_run_id")
        run = cur.fetchone()["ingest_run_id"]
        for name, day, said in (("ZZVAGUE", "2996-12-01", "2996 Dec?"),
                                ("ZZEXACT", "2996-12-10", "2996 Dec 10")):
            cur.execute("INSERT INTO satellite (canonical_name, object_type, decay_date) "
                        "VALUES (%s, 'PAYLOAD', %s) RETURNING satellite_id", (name, day))
            seed_claim(cur, cur.fetchone()["satellite_id"], "gcat", "decay_date", said, run,
                       key=f"S{name}")
    listed = _build_stories(db_conn)["reentries"]["notable"]
    db_conn.rollback()
    assert [(r["name"], r["date"], r["decay_precision"]) for r in listed] == [
        ("ZZEXACT", "2996-12-10", "day"), ("ZZVAGUE", "2996-12-01", "month")]


def test_notable_reentry_release_date_only_for_iss_pieces_and_never_after_reentry():
    assert notable_reentry(_reentry(gcat_sdate=None))["released"] is None
    assert notable_reentry(_reentry(gcat_sdate="2026 Dec  1"))["released"] is None
    other = notable_reentry(_reentry(name="Swift", deployed_from_iss=False))
    assert other["deployed_from_iss"] is False and other["released"] is None


@pytest.mark.db
def test_notable_reentries_sql_reads_gcat_release_dates_for_iss_pieces_only(db_conn):
    """TEMP tables shadow the real ones for this connection only. The GCAT row for an ISS piece
    is found by its JCAT key and must carry the same NORAD number; a GCAT row that names no
    number, and any row for a satellite not deployed from the ISS, gives no release date."""
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        cur.execute("""
            CREATE TEMP TABLE satellite (
                satellite_id bigint, norad_id bigint, cospar_id text, canonical_name text,
                object_type text, launch_date date, decay_date date);
            CREATE TEMP TABLE operator (
                operator_id bigint, canonical_name text, operator_class text);
            CREATE TEMP TABLE satellite_operator (
                satellite_id bigint, operator_id bigint, role text, valid_to date,
                confidence numeric);
            CREATE TEMP TABLE raw_gcat_satcat (
                jcat text, norad_id bigint, extra jsonb, ingest_run_id bigint, status text);
            INSERT INTO satellite VALUES
                (1, 67687, '1998-067YD', 'LEOPARD', 'PAYLOAD', '1998-11-20', '2026-11-03'),
                (2, 66912, '1998-067XY', 'Foras Promineo', 'PAYLOAD', '1998-11-20', '2026-11-01'),
                (3, 28485, '2004-047A', 'Swift', 'PAYLOAD', '2004-11-20', '2026-11-04'),
                (4, 25544, '1998-067A', 'ISS (ZARYA)', 'PAYLOAD', '1998-11-20', '2026-11-02'),
                (5, 64001, '2025-001A', 'STARLINK-1', 'PAYLOAD', '2025-01-01', '2026-11-05');
        """)
        cur.executemany(
            "INSERT INTO raw_gcat_satcat (jcat, norad_id, extra, ingest_run_id) VALUES (%s, %s, %s, %s)",
            [
                ("S67687", 67687, Jsonb({"SDate": "2026 Jan  1"}), 8690),
                ("S67687", 67687, Jsonb({"SDate": "2026 Feb  3 1055"}), 8840),
                # An older run named the number; the newest no longer does, and it decides.
                ("S66912", 66912, Jsonb({"SDate": "2025 Nov 30 0800"}), 8690),
                ("S66912", None, Jsonb({"SDate": "2025 Dec  2 0950"}), 8840),
                ("S28485", 28485, Jsonb({"SDate": "2004 Nov 20 1836"}), 8840),
                ("S25544", 25544, Jsonb({"SDate": "1998 Nov 20 0640"}), 8840),
            ],
        )
        cur.execute(_NOTABLE_REENTRIES_SQL,
                    {"ref": dt.date(2026, 11, 12), "days": 30, "n": 8})
        rows = cur.fetchall()
    db_conn.rollback()

    got = {r["name"]: (r["deployed_from_iss"], r["gcat_sdate"]) for r in rows}
    assert got == {
        "LEOPARD": (True, "2026 Feb  3 1055"),  # the newest GCAT run wins
        "Foras Promineo": (True, None),  # its GCAT row names no NORAD number
        "Swift": (False, None),
        "ISS (ZARYA)": (False, None),  # 1998-067A is the station itself
    }
    assert [r["name"] for r in rows] == ["Swift", "LEOPARD", "ISS (ZARYA)", "Foras Promineo"]


@pytest.mark.db
def test_notable_reentries_sql_builds_the_jcat_of_a_six_digit_norad(db_conn):
    """GCAT renders S00001 to S99999 with five digits and S100000 onward unpadded, and Postgres
    lpad truncates, so 'S' || lpad('100123', 5, '0') is 'S10012'. An ISS piece catalogued after
    the July 2026 rollover must still find its own GCAT row."""
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        cur.execute("""
            CREATE TEMP TABLE satellite (
                satellite_id bigint, norad_id bigint, cospar_id text, canonical_name text,
                object_type text, launch_date date, decay_date date);
            CREATE TEMP TABLE operator (
                operator_id bigint, canonical_name text, operator_class text);
            CREATE TEMP TABLE satellite_operator (
                satellite_id bigint, operator_id bigint, role text, valid_to date,
                confidence numeric);
            CREATE TEMP TABLE raw_gcat_satcat (
                jcat text, norad_id bigint, extra jsonb, ingest_run_id bigint, status text);
            INSERT INTO satellite VALUES
                (1, 100123, '1998-067AB', 'ROLLOVER CUBESAT', 'PAYLOAD', '1998-11-20', '2026-11-03'),
                (2, 67687, '1998-067YD', 'LEOPARD', 'PAYLOAD', '1998-11-20', '2026-11-02');
        """)
        cur.executemany(
            "INSERT INTO raw_gcat_satcat (jcat, norad_id, extra, ingest_run_id) VALUES (%s, %s, %s, %s)",
            [
                ("S100123", 100123, Jsonb({"SDate": "2026 Aug  4 0900"}), 9140),
                ("S67687", 67687, Jsonb({"SDate": "2026 Feb  3 1055"}), 9140),
            ],
        )
        cur.execute(_NOTABLE_REENTRIES_SQL,
                    {"ref": dt.date(2026, 11, 12), "days": 30, "n": 8})
        rows = cur.fetchall()
    db_conn.rollback()

    assert {r["name"]: r["gcat_sdate"] for r in rows} == {
        "ROLLOVER CUBESAT": "2026 Aug  4 0900",
        "LEOPARD": "2026 Feb  3 1055",
    }


@pytest.mark.db
def test_a_breakup_in_orbit_is_no_reentry(db_conn):
    """GCAT dates the breakup of Intelsat 33e, and its wreck is still up there. One that broke up
    and whose wreck has come down since did reenter, on the day SATCAT gives."""
    ref = dt.date(2026, 11, 12)
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        cur.execute("""
            CREATE TEMP TABLE satellite (
                satellite_id bigint, norad_id bigint, cospar_id text, canonical_name text,
                object_type text, launch_date date, decay_date date);
            CREATE TEMP TABLE raw_gcat_satcat (
                jcat text, norad_id bigint, extra jsonb, ingest_run_id bigint, status text);
            CREATE TEMP TABLE raw_satcat (
                norad_cat_id bigint, orbit_center text, orbit_type text, decay_date date,
                ingest_run_id bigint);
            INSERT INTO satellite VALUES
                (1, 41748, '2016-053B', 'INTELSAT 33E', 'PAYLOAD', '2016-08-24', '2026-11-01'),
                (2, 100123, '2026-150A', 'COLLIDED', 'PAYLOAD', '2026-08-24', '2026-11-02'),
                (3, 43000, '2017-001A', 'WRECK CAME DOWN', 'PAYLOAD', '2017-01-01', '2026-11-03'),
                (4, 43001, '2017-001B', 'REENTERED', 'PAYLOAD', '2017-01-01', '2026-11-04'),
                (5, 43002, '2017-001C', 'NOT IN GCAT', 'PAYLOAD', '2017-01-01', '2026-11-05'),
                (6, 43003, '2017-001D', 'ONCE THOUGHT LOST', 'PAYLOAD', '2017-01-01', '2026-11-06');
            INSERT INTO raw_gcat_satcat (jcat, ingest_run_id, status) VALUES
                ('S41748', 1, 'O'), ('S41748', 2, 'E'), ('S100123', 2, 'C?'), ('S43000', 2, 'E'),
                ('S43001', 2, 'R'), ('S43003', 1, 'E'), ('S43003', 2, 'R');
            INSERT INTO raw_satcat VALUES
                (41748, 'EA', 'ORB', NULL, 1), (100123, 'EA', 'ORB', NULL, 1),
                (43000, 'EA', 'ORB', NULL, 1), (43000, 'EA', 'IMP', '2026-11-03', 2),
                (43001, 'EA', 'IMP', '2026-11-04', 1), (43002, 'EA', 'IMP', '2026-11-05', 1),
                (43003, 'EA', 'ORB', NULL, 1);
        """)
        cur.execute(_NOTABLE_REENTRIES_SQL, {"ref": ref, "days": 30, "n": 8})
        listed = [r["name"] for r in cur.fetchall()]
        cur.execute(_WINDOW_SQL, {"ref": ref, "days": 30})
        window = cur.fetchone()
        cur.execute(_MONTHLY_SQL, {"ref": ref, "scan": 2})
        months = {r["month"]: r["reentered"] for r in cur.fetchall()}
    db_conn.rollback()
    assert listed == ["ONCE THOUGHT LOST", "NOT IN GCAT", "REENTERED", "WRECK CAME DOWN"]
    assert window["payloads_reentered"] == months["2026-11"] == 4


# ---- a forecast is not a storm (audit 2026-12-22) -----------------------------------------------


@pytest.mark.db
@pytest.mark.parametrize("data_type, told", [
    ("OBS", True),  # observed
    ("INT", True),  # the solar flux was interpolated; the Kp behind the storm was measured
    ("PRD", False),  # CelesTrak's daily forecast
    ("PRM", False),  # CelesTrak's monthly forecast
])
def test_only_a_day_that_happened_can_be_told_as_a_storm(db_conn, data_type, told):
    """CelesTrak's file runs on past today with forecast days, and on a night when the space
    weather pull fails the reference day is still one of them. With Kp 5.3 forecast for it the
    Overview said "A G1 geomagnetic storm on December 22 was the strongest of the last 120
    days" about a day nobody had observed. Planted in an uncommitted landing, read through the
    real view."""
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
            "VALUES ('celestrak', 'space_weather', now(), now(), 'ok') RETURNING ingest_run_id"
        )
        run = cur.fetchone()["ingest_run_id"]
        cur.executemany(
            "INSERT INTO raw_celestrak_sw (sw_date, kp1, kp2, f107_data_type, ingest_run_id) "
            "VALUES (%s, %s, %s, %s, %s)",
            [
                (dt.date(2026, 12, 21), 20, 13, "OBS", run),
                (dt.date(2026, 12, 22), 53, 40, data_type, run),
            ],
        )
        cur.execute(_STORMS_SQL, {"ref": dt.date(2026, 12, 22), "days": 120})
        storms = cur.fetchall()
    db_conn.rollback()
    assert [(s["day"], s["level"], float(s["kp_max"])) for s in storms] == (
        [(dt.date(2026, 12, 22), "G1", 5.3)] if told else []
    )
