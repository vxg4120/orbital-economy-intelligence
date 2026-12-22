"""Contract + internal-consistency tests for GET /api/audit/summary (the Overview audit strip).

DB-marked: a FastAPI TestClient runs against the live dev DB (read-only), computing the three
auditor headline numbers live. Assertions are on shape + internal consistency, not exact counts
(which move with each ingest), so the tests stay honest as the data grows.
"""

import datetime as dt
import warnings

import pytest
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.main import app
from api.routers import audit


@pytest.fixture
def client(db_conn):  # db_conn: skips the whole module when the dev DB is unreachable
    return TestClient(app)


@pytest.mark.db
def test_audit_summary_shape(client):
    r = client.get("/api/audit/summary")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"kuiper_milestone", "lingering_leaderboard", "active_but_decaying"}


@pytest.mark.db
def test_kuiper_milestone_internally_consistent(client):
    km = client.get("/api/audit/summary").json()["kuiper_milestone"]
    assert {"at_shell", "raising", "deorbited", "other", "deployed_total", "deployed_last_30d",
            "deployed_by_deadline", "required", "deadline"} <= set(km)
    # DA 26-553 para. 3: 1,616 by 2026-07-30, half of the 3,232 left after the 2024 modification.
    assert km["required"] == 1616
    assert km["deadline"] == "2026-07-30"
    for key in ("at_shell", "raising", "deorbited", "other", "deployed_total",
                "deployed_last_30d"):
        assert isinstance(km[key], int) and km[key] >= 0
    # Every deployed satellite is in exactly one part, so the parts add up to the headline.
    # (Until 2026-12-22 this allowed "no more than", and the live tile was 24 short of 459.)
    assert (
        km["at_shell"] + km["raising"] + km["deorbited"] + km["other"] == km["deployed_total"]
    )
    # What was in orbit on the deadline is a fixed subset of what has been launched at all.
    assert 0 <= km["deployed_by_deadline"] <= km["deployed_total"]
    # The real build is nowhere near the 1,616 obligation -- that gap IS the thesis.
    assert km["deployed_total"] < km["required"]


@pytest.mark.db
@pytest.mark.graph
def test_lingering_leaderboard_nonempty_and_shaped(client):
    rows = client.get("/api/audit/summary").json()["lingering_leaderboard"]
    assert rows, "the lingering leaderboard should have at least one benchmark operator"
    assert len(rows) <= 6
    prev = None
    for row in rows:
        assert {"operator", "count", "avg_alt_km"} <= set(row)
        assert isinstance(row["operator"], str) and row["operator"]
        assert isinstance(row["count"], int) and row["count"] > 0
        assert isinstance(row["avg_alt_km"], (int, float)) and row["avg_alt_km"] > 500
        if prev is not None:
            assert row["count"] <= prev, "leaderboard must be ordered by count descending"
        prev = row["count"]


@pytest.mark.db
@pytest.mark.graph
def test_active_but_decaying_positive(client):
    n = client.get("/api/audit/summary").json()["active_but_decaying"]
    assert isinstance(n, int)
    assert n > 0, "the catalog-active / physics-decaying count is the headline number"


@pytest.mark.db
def test_deadline_count_is_what_was_in_orbit_on_the_deadline(db_conn):
    """deployed_by_deadline counts the fleet that was in orbit on the FCC date: launched on or
    before it and not reentered by it. A satellite that came down before the deadline (the two
    2023 Kuiper protoflights, and four production satellites in 2026) cannot count toward a
    milestone that is judged on satellites launched and operational that day (DA 26-553 para. 12),
    and a launch after the deadline counts toward progress but never toward the verdict.

    Planted under a reserved operator name in an uncommitted transaction, so it runs on an empty
    database and never touches the real Amazon fleet."""
    op = "zz_test_kuiper_op"
    rows = [
        # (norad_id, launch_date, decay_date)
        (940000101, "2023-10-06", "2024-09-29"),  # came down long before the deadline
        (940000102, "2025-06-23", "2026-07-28"),  # came down two days before it
        (940000103, "2025-06-23", None),  # still up: counts
        (940000104, "2026-07-30", None),  # launched on the day: counts
        (940000105, "2025-09-25", "2026-08-15"),  # came down after it: counts
        (940000106, "2026-08-01", None),  # launched after it: progress only
    ]
    with db_conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            "INSERT INTO operator (canonical_name) VALUES (%s) RETURNING operator_id", (op,)
        )
        op_id = cur.fetchone()["operator_id"]
        for norad, launched, decayed in rows:
            cur.execute(
                "INSERT INTO satellite (norad_id, canonical_name, object_type, launch_date, "
                "decay_date) VALUES (%s, %s, 'PAYLOAD', %s, %s) RETURNING satellite_id",
                (norad, f"ZZ TEST {norad}", launched, decayed),
            )
            sid = cur.fetchone()["satellite_id"]
            cur.execute(
                "INSERT INTO satellite_operator (satellite_id, operator_id, role, valid_from, "
                "source) VALUES (%s, %s, 'owner', %s, 'test')",
                (sid, op_id, launched),
            )
        cur.execute(
            audit._KUIPER_SQL,
            {"op": op, "lo": audit._KUIPER_SHELL_LO, "hi": audit._KUIPER_SHELL_HI,
             "deadline": audit.KUIPER_DEADLINE},
        )
        k = cur.fetchone()
    db_conn.rollback()
    assert k["deployed_total"] == 6
    assert k["deployed_by_deadline"] == 3


# ---- a fall, not a wobble (audit 2026-12-22) ----------------------------------------------------


def _shadow_decay_tables(cur):
    """TEMP tables that shadow the three relations _DECAYING_SQL reads, for this connection only.
    sat_daily is a continuous aggregate, which an uncommitted element set would not reach."""
    cur.execute("""
        CREATE TEMP TABLE sat_daily (norad_id bigint, day timestamptz, sma_avg double precision);
        CREATE TEMP TABLE satellite (satellite_id bigint PRIMARY KEY, norad_id bigint);
        CREATE TEMP TABLE satellite_status_history (
            satellite_id bigint, canonical_status text, observed_at timestamptz);
    """)


def _plant_orbit(cur, sat_id, before, after, status="ACTIVE"):
    """300 days of daily means ending 2026-12-20: 7000 km for the first 200, then ``before`` and
    ``after`` as the means of the last two 14-day windows (a daily wobble of 15 m around each)."""
    last = dt.date(2026, 12, 20)
    rows = []
    for back in range(300):
        level = after if back < 14 else before if back < 100 else 7000.0
        rows.append((sat_id, last - dt.timedelta(days=back),
                     level + (0.015 if back % 2 else -0.015)))
    cur.executemany("INSERT INTO sat_daily VALUES (%s, %s, %s)", rows)
    cur.execute("INSERT INTO satellite VALUES (%s, %s)", (sat_id, sat_id))
    cur.execute("INSERT INTO satellite_status_history VALUES (%s, %s, now())", (sat_id, status))


# Two 14-day means, in km, and whether that is an orbit still coming down. The held ones and the
# slow sinkers are the sizes measured on live satellites on 2026-12-22.
@pytest.mark.db
@pytest.mark.parametrize("before, after, counted", [
    (6923.0, 6922.991, 0),  # lowered 77 km on purpose, then held: 9 m lower by chance
    (6923.0, 6923.009, 0),  # the same, 9 m higher by chance
    (6923.0, 6922.881, 0),  # held, at the largest drift seen in one (119 m)
    (6923.0, 6922.23, 1),  # sinking 0.77 km a fortnight, the slowest real descent found
    (6923.0, 6890.0, 1),  # sinking fast
    (7000.0, 7000.0, 0),  # never lowered
    (7000.0, 6999.23, 0),  # sinking, but still within 15 km of where it began
], ids=["held-lower", "held-higher", "held-drifting", "sinking-slowly", "sinking-fast",
        "never-lowered", "just-began"])
def test_decaying_counts_a_fall_and_not_a_wobble(db_conn, before, after, counted):
    """The Overview's "catalog says active, physics says decaying" read 2,207 on 2026-12-22 and
    counted Starlinks that SpaceX had lowered once and holds in place: any difference between the
    last two 14-day means passed, a few metres included, so noise decided."""
    with db_conn.cursor(row_factory=dict_row) as cur:
        _shadow_decay_tables(cur)
        _plant_orbit(cur, 1, before, after)
        cur.execute(audit._DECAYING_SQL)
        n = cur.fetchone()["n"]
    db_conn.rollback()
    assert n == counted


@pytest.mark.db
def test_decaying_counts_only_what_the_catalog_calls_active(db_conn):
    with db_conn.cursor(row_factory=dict_row) as cur:
        _shadow_decay_tables(cur)
        _plant_orbit(cur, 1, 6923.0, 6890.0)
        _plant_orbit(cur, 2, 6923.0, 6890.0, status="DECAYED")
        _plant_orbit(cur, 3, 6923.0, 6890.0, status="INACTIVE")
        cur.execute(audit._DECAYING_SQL)
        n = cur.fetchone()["n"]
    db_conn.rollback()
    assert n == 1


# ---- the Kuiper parts add up (audit 2026-12-22) -------------------------------------------------


@pytest.mark.db
def test_kuiper_parts_add_up_to_what_was_deployed(db_conn, monkeypatch):
    """The tile said 459 deployed, and at shell 388, raising 41 and deorbited 6, which is 435. A
    satellite that has just reached the shell is still raising until its two-week mean settles
    there; one above the shell, or with no element set yet, is "other". TEMP tables shadow the
    relations the fleet is read from, and the two other panels are not under test here."""
    fleet = [
        # (id, status, latest mean altitude or None, trailing two-week mean or None)
        (1, "ACTIVE", 630.0, 630.2),  # settled in the shell
        (2, "ACTIVE", 629.0, None),  # in the shell, with no two-week mean to say otherwise
        (3, "ACTIVE", 628.0, 583.0),  # reached the shell days ago
        (4, "ACTIVE", 640.0, 651.0),  # came down into the shell days ago
        (5, "ACTIVE", 480.0, 475.0),  # still climbing
        (6, None, 455.0, None),  # still climbing, no status on record
        (7, "ACTIVE", 662.0, 661.0),  # above the shell
        (8, None, None, None),  # launched yesterday, no element set yet
        (9, "DECAYED", 210.0, 260.0),  # reentered
        (10, "DECAYED", None, None),  # reentered without an element set
    ]
    monkeypatch.setattr(audit, "_LINGERING_SQL", "SELECT 1 WHERE false")
    monkeypatch.setattr(audit, "_DECAYING_SQL", "SELECT 0 AS n")
    with db_conn.cursor() as cur:
        cur.execute("""
            CREATE TEMP TABLE operator (operator_id bigint, canonical_name text);
            CREATE TEMP TABLE operator_relationship (child_id bigint, parent_id bigint);
            CREATE TEMP TABLE satellite (
                satellite_id bigint, norad_id bigint, object_type text, launch_date date,
                decay_date date);
            CREATE TEMP TABLE satellite_operator (
                satellite_id bigint, operator_id bigint, role text);
            CREATE TEMP TABLE satellite_status_history (
                satellite_id bigint, canonical_status text, observed_at timestamptz);
            CREATE TEMP TABLE mv_latest_gp_element (
                norad_id bigint, perigee_km double precision, apogee_km double precision);
            CREATE TEMP TABLE sat_daily (
                norad_id bigint, day timestamptz, perigee_min double precision,
                apogee_max double precision);
            INSERT INTO operator VALUES (1, 'Amazon');
        """)
        for sat_id, status, alt, trail in fleet:
            cur.execute("INSERT INTO satellite VALUES (%s, %s, 'PAYLOAD', '2026-06-01', NULL)",
                        (sat_id, sat_id))
            cur.execute("INSERT INTO satellite_operator VALUES (%s, 1, 'owner')", (sat_id,))
            if status is not None:
                cur.execute("INSERT INTO satellite_status_history VALUES (%s, %s, now())",
                            (sat_id, status))
            if alt is not None:
                cur.execute("INSERT INTO mv_latest_gp_element VALUES (%s, %s, %s)",
                            (sat_id, alt - 1, alt + 1))
            if trail is not None:
                cur.execute("INSERT INTO sat_daily VALUES (%s, '2026-12-20', %s, %s)",
                            (sat_id, trail - 1, trail + 1))
    db_conn.row_factory = dict_row
    km = audit._build_summary(db_conn)["kuiper_milestone"]
    db_conn.rollback()

    assert km["deployed_total"] == 10
    assert (km["at_shell"], km["raising"], km["deorbited"], km["other"]) == (2, 4, 2, 2)
