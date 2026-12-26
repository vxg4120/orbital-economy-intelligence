"""Tests for metrics/caggs.sql + metrics/benchmark_views.sql (Task 5).

All DB-backed. Synthetic rows use norad ids in the reserved test range
920000001-929999999 and are inserted inside db_conn's transaction, which every test rolls back
in a finally block -- nothing is ever committed to the shared dev DB.
"""

import subprocess
import sys
import threading
import time
from datetime import date, timedelta
from pathlib import Path

import numpy as np
import psycopg
import pytest

from common.db import get_autocommit_conn, get_conn
from scripts import apply_metrics, build_bus, migrate
from tests.claimfix import seed_claim

REPO_ROOT = Path(__file__).resolve().parent.parent
APPLY_SCRIPT = REPO_ROOT / "scripts" / "apply_metrics.py"

# Reserved synthetic norad-id range for this task's db tests.
SAT_A = 920100001
SAT_B = 920100002

OP_ALPHA = "ZZ TEST OPERATOR ALPHA (test_metrics)"
OP_BETA = "ZZ TEST OPERATOR BETA (test_metrics)"
OP_TTO = "ZZ TEST OPERATOR TTO (test_metrics)"
OP_SK = "ZZ TEST OPERATOR SK (test_metrics)"

# Phase 2 view fixtures use their own reserved norads (distinct from SAT_A/SAT_B above).
SAT_KILLER = 920100010
SAT_TTO = 920100011
SAT_SK = 920100012

# Dynamic FUTURE dates: sat_daily is a real-time continuous aggregate, so uncommitted
# synthetic gp_elements rows are only visible in queries ABOVE the materialization
# watermark (which trails now() once any full refresh has run). Fixed past dates fall
# below the watermark and silently vanish from the view under rollback isolation.
_BASE = date.today() + timedelta(days=30)
DAY_1 = _BASE.isoformat()
DAY_2 = (_BASE + timedelta(days=1)).isoformat()
DAY_3 = (_BASE + timedelta(days=2)).isoformat()  # acquisition takes effect this day

# A run of consecutive FUTURE days for the time-to-operational orbit-raising fixture (same
# above-watermark reasoning as DAY_1..DAY_3): 3 raising days out of band, then stable days in band
# until day 99, because the view wants 90 days of history.
TTO_DAYS = [(_BASE + timedelta(days=i)).isoformat() for i in range(100)]


def _run_apply_metrics():
    return subprocess.run(
        [sys.executable, str(APPLY_SCRIPT)],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=True,
    )


@pytest.mark.db
def test_apply_metrics_is_idempotent(db_conn):
    """apply_metrics.py applies caggs + views cleanly, and re-running is a no-op success."""
    first = _run_apply_metrics()
    assert "applied caggs.sql" in first.stdout
    assert "applied benchmark_views.sql" in first.stdout

    second = _run_apply_metrics()
    assert "applied caggs.sql" in second.stdout
    assert "applied benchmark_views.sql" in second.stdout

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT materialized_only FROM timescaledb_information.continuous_aggregates "
            "WHERE view_name = 'sat_daily'"
        )
        row = cur.fetchone()
    assert row is not None, "sat_daily continuous aggregate was not created"
    assert row[0] is False, "sat_daily must have materialized_only=false (real-time aggregation)"


@pytest.mark.db
def test_the_version_from_before_a_new_column_puts_its_own_views_back(db_conn):
    """CREATE OR REPLACE VIEW takes no column away. After a version that has added one, neither
    `update.sh --back` nor the older version's nightly could install the views it computes by."""
    _run_apply_metrics()
    added = "v_deorbit_compliance", "v_bus_sat", "v_bus_benchmarks_bus"
    everything = "SELECT relname, pg_get_viewdef(oid) FROM pg_class WHERE relkind IN ('v', 'm') ORDER BY 1"
    with get_autocommit_conn() as conn:
        before = conn.execute(everything).fetchall()
        for view in added:
            conn.execute(f"CREATE OR REPLACE VIEW {view} AS SELECT v.*, 1 AS zz_added "
                         f"FROM ({dict(before)[view].rstrip(';')}) v")
        assert [name for name, now in conn.execute(everything) if "zz_added" in now] == sorted(added)
    _run_apply_metrics()
    with get_autocommit_conn() as conn:
        assert conn.execute(everything).fetchall() == before
        # one that reads them has its figures and its index again
        conn.execute("REFRESH MATERIALIZED VIEW CONCURRENTLY mv_bus_behavior_sat")


@pytest.fixture
def one_column_more(db_conn, monkeypatch):
    """The views as a newer version left them."""
    monkeypatch.setattr(apply_metrics, "LOCK_TIMEOUT", "50ms")
    monkeypatch.setattr(migrate, "RETRY_S", 0.02)
    _run_apply_metrics()
    with get_autocommit_conn() as conn:
        old = conn.execute("SELECT pg_get_viewdef('v_deorbit_compliance')").fetchone()[0]
        conn.execute("CREATE OR REPLACE VIEW v_deorbit_compliance AS SELECT v.*, 1 AS zz_added "
                     f"FROM ({old.rstrip(';')}) v")
        yield conn
    _run_apply_metrics()


def _has_it(conn):
    return conn.execute("SELECT count(*) FROM pg_attribute WHERE attname = 'zz_added' "
                        "AND attrelid = 'v_deorbit_compliance'::regclass").fetchone() == (1,)


@pytest.mark.db
def test_making_the_views_anew_leaves_the_old_ones_when_it_is_cut_off(one_column_more, monkeypatch):
    """The bus pages failed from then on, and no month was frozen: the nightly took the missing view
    for a database that has none of them."""
    statements = apply_metrics._statements
    monkeypatch.setattr(apply_metrics, "_statements", lambda sql: [*statements(sql), "SELECT 1 / 0"]
                        if "mv_bus_behavior_sat" in sql else statements(sql))
    with pytest.raises(psycopg.errors.DivisionByZero):
        apply_metrics.apply(one_column_more, build_bus.DEFINITIONS)
    assert _has_it(one_column_more)
    one_column_more.execute("SELECT 1 FROM v_bus_benchmarks_bus LIMIT 1")
    assert not one_column_more.execute("SELECT 1 FROM pg_namespace WHERE nspname = 'anew'").fetchone()


@pytest.mark.db
def test_nobody_waits_while_the_new_views_are_computed(one_column_more, monkeypatch):
    again, computed = migrate.again, []

    def reading(attempt, *args):
        if one_column_more.info.transaction_status == psycopg.pq.TransactionStatus.INTRANS:
            computed.append(one_column_more.execute("SELECT count(*) FROM pg_matviews "
                                                    "WHERE schemaname = 'anew'").fetchone()[0])
            with get_conn() as reader:
                reader.execute("SET lock_timeout = '50ms'")
                assert _has_it(reader)
                reader.execute("SELECT 1 FROM v_bus_benchmarks_bus LIMIT 1")
        return again(attempt, *args)
    monkeypatch.setattr(migrate, "again", reading)
    apply_metrics.apply(one_column_more, build_bus.DEFINITIONS)
    assert computed == [1] and not _has_it(one_column_more)


@pytest.mark.db
def test_a_page_and_the_new_views_do_not_wait_for_each_other(one_column_more, monkeypatch):
    """A page locks what it reads from the outermost view on. When they were dropped from the other
    end, the database threw one of the two out, mostly the page."""
    monkeypatch.setattr(apply_metrics, "LOCK_TIMEOUT", "10s")
    waits = ("SELECT count(*) FROM pg_locks "
             "WHERE relation = 'v_bus_benchmarks_bus'::regclass AND NOT granted")
    with get_conn() as page, get_autocommit_conn() as other:
        page.execute("COMMENT ON VIEW v_bus_benchmarks_bus IS NULL")   # locks it, and none that it reads
        run = threading.Thread(target=apply_metrics.apply,
                               args=(one_column_more, build_bus.DEFINITIONS))
        run.start()
        try:
            for _ in range(1000):
                if other.execute(waits).fetchone()[0]:
                    break
                time.sleep(0.01)
            page.execute("SET LOCAL lock_timeout = '200ms'")
            page.execute("SELECT 1 FROM v_bus_sat, v_deorbit_compliance LIMIT 1")
            assert run.is_alive()
        finally:
            page.rollback()
            run.join(20)
        assert not run.is_alive() and not _has_it(other)


@pytest.mark.db
def test_when_they_do_the_page_is_not_the_one_to_go(db_conn):
    """A page about one manufacturer reads the two rankings in an order of its own."""
    assert db_conn.execute("SELECT %s::interval < current_setting('deadlock_timeout')::interval / 2",
                           (apply_metrics.LOCK_TIMEOUT,)).fetchone() == (True,)


@pytest.mark.db
def test_who_reads_one_when_it_is_replaced_gets_the_old_or_the_new(
        one_column_more, monkeypatch, capsys):
    """A page that stays with one is waited for, and nothing is computed twice for that."""
    statements, read = apply_metrics._statements, []
    monkeypatch.setattr(apply_metrics, "_statements", lambda sql: read.append(sql) or statements(sql))
    with get_autocommit_conn() as reader, get_conn() as slow:
        reader.execute("SET statement_timeout = '20s'")   # it waits for ever if nobody gives way
        slow.execute("SELECT 1 FROM v_bus_sat LIMIT 1")
        run = threading.Thread(target=apply_metrics.apply,
                               args=(one_column_more, build_bus.DEFINITIONS))
        run.start()
        try:
            while run.is_alive():
                reader.execute("SELECT 1 FROM v_bus_benchmarks_bus LIMIT 1")
                if "wait " in capsys.readouterr().out:
                    slow.rollback()
        finally:
            slow.rollback()
            run.join(20)
        assert not run.is_alive() and not _has_it(reader)
    assert sum("CREATE MATERIALIZED VIEW" in sql for sql in read) == 1


@pytest.mark.db
def test_one_that_only_the_newer_version_has_goes_with_them(one_column_more):
    """It reads one of them, which could not be dropped otherwise."""
    one_column_more.execute("CREATE VIEW zz_newer AS SELECT count(*) FROM v_bus_sat")
    try:
        apply_metrics.apply(one_column_more, build_bus.DEFINITIONS)
        assert not _has_it(one_column_more)
        assert one_column_more.execute("SELECT to_regclass('zz_newer')").fetchone() == (None,)
    finally:
        one_column_more.execute("DROP VIEW IF EXISTS zz_newer")


@pytest.mark.db
def test_one_that_was_not_there_comes_with_them(one_column_more):
    """A version can add a view and change the columns of another."""
    one_column_more.execute("DROP VIEW v_bus_benchmarks_bus")
    apply_metrics.apply(one_column_more, build_bus.DEFINITIONS)
    assert not _has_it(one_column_more)
    one_column_more.execute("SELECT 1 FROM v_bus_benchmarks_bus LIMIT 1")


@pytest.fixture
def backup(db_conn, monkeypatch):
    """A session that has read a view and keeps it in use, as pg_dump does for its whole run."""
    monkeypatch.setattr(apply_metrics, "LOCK_TIMEOUT", "50ms")
    monkeypatch.setattr(migrate, "RETRY_S", 0.02)
    _run_apply_metrics()
    with get_conn() as conn:
        conn.execute("SELECT 1 FROM v_drag_daily LIMIT 1")
        yield conn
        conn.rollback()


@pytest.mark.db
def test_a_view_in_use_is_waited_for_and_its_readers_do_not_have_to(db_conn, backup, capsys):
    waits = ("SELECT count(*) FROM pg_locks "
             "WHERE relation = 'v_drag_daily'::regclass AND NOT granted")
    with get_autocommit_conn() as conn, get_autocommit_conn() as reader:
        run = threading.Thread(target=apply_metrics.apply, args=(conn, ["space_weather.sql"]))
        run.start()
        try:
            for _ in range(500):
                if reader.execute(waits).fetchone()[0]:
                    break
                time.sleep(0.01)
            reader.execute("SET statement_timeout = '2s'")
            for _ in range(20):
                reader.execute("SELECT 1 FROM v_drag_daily LIMIT 1")
            assert run.is_alive()
        finally:
            backup.rollback()
            run.join(20)
    assert not run.is_alive()
    said = capsys.readouterr().out
    assert said.count("wait  space_weather.sql: a view it replaces is in use") == 1
    assert "applied space_weather.sql" in said


@pytest.mark.db
def test_a_view_that_stays_in_use_ends_the_run(db_conn, backup, monkeypatch, capsys):
    monkeypatch.setattr(apply_metrics, "WAIT_S", 0.2)
    with get_autocommit_conn() as conn:
        conn.execute("SET statement_timeout = '5s'")
        with pytest.raises(psycopg.errors.LockNotAvailable):
            apply_metrics.apply(conn, ["space_weather.sql"])
    assert "applied" not in capsys.readouterr().out


@pytest.mark.db
def test_bus_build_brings_the_views_to_the_definitions_it_ships(db_conn):
    """A deploy brings a new METHODOLOGY_VERSION and leaves the views in the database as they
    were, so the next build published the old figures under the new version, and the first build
    of a month would have frozen them. The build re-applies the views first. Everything here
    happens in one transaction that is rolled back."""
    definition = "SELECT pg_get_viewdef('v_deorbit_compliance')"
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                _view_statement("v_deorbit_compliance").replace("'5 years'", "'50 years'")
            )
            assert "50 years" in cur.execute(definition).fetchone()[0]
            build_bus.apply_definitions(db_conn)
            assert "50 years" not in cur.execute(definition).fetchone()[0]
            # and it brings the ones that are missing
            cur.execute("DROP MATERIALIZED VIEW mv_bus_behavior_sat CASCADE")
            build_bus.apply_definitions(db_conn)
            cur.execute("SELECT 1 FROM v_bus_benchmarks_bus LIMIT 1")
    finally:
        db_conn.rollback()


def _seed_acquisition_fixture(cur):
    """Two fake satellites, one operator acquisition mid-window, 3 days each of GP data.

    SAT_A: owned by OP_ALPHA on DAY_1/DAY_2, transfers to OP_BETA on DAY_3 (the acquisition).
    SAT_B: owned by OP_ALPHA throughout, only DAY_1 data (also feeds the congestion-bin check
    with a second, differently-inclined object).
    """
    cur.execute(
        "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, launch_date) "
        "VALUES (%s, '2020-001A', 'ZZ TEST SAT A', 'PAYLOAD', '2020-01-01'), "
        "       (%s, '2020-002A', 'ZZ TEST SAT B', 'PAYLOAD', '2020-01-01') "
        "RETURNING norad_id, satellite_id",
        (SAT_A, SAT_B),
    )
    sat_ids = dict(cur.fetchall())

    cur.execute(
        "INSERT INTO operator (canonical_name, country, operator_class) "
        "VALUES (%s, 'US', 'commercial'), (%s, 'US', 'commercial') "
        "RETURNING canonical_name, operator_id",
        (OP_ALPHA, OP_BETA),
    )
    op_ids = dict(cur.fetchall())

    # Adjacent SCD2 rows that SHARE the split boundary (ALPHA.valid_to == BETA.valid_from == DAY_3),
    # exactly as identity/resolve.py writes an acquisition split. Under the (buggy) closed BETWEEN
    # DAY_3 matched BOTH rows (double-count); under the half-open [valid_from, valid_to) join it
    # belongs to exactly one operator -- the incoming BETA.
    cur.execute(
        "INSERT INTO satellite_operator "
        "(satellite_id, operator_id, role, valid_from, valid_to, source) VALUES "
        "(%s, %s, 'owner', %s, %s, 'test'), "  # SAT_A -> ALPHA, pre-acquisition [DAY_1, DAY_3)
        "(%s, %s, 'owner', %s, NULL, 'test'), "  # SAT_A -> BETA, post-acquisition [DAY_3, NULL)
        "(%s, %s, 'owner', %s, NULL, 'test')",  # SAT_B -> ALPHA, unchanged
        (
            sat_ids[SAT_A], op_ids[OP_ALPHA], DAY_1, DAY_3,
            sat_ids[SAT_A], op_ids[OP_BETA], DAY_3,
            sat_ids[SAT_B], op_ids[OP_ALPHA], DAY_1,
        ),
    )

    cur.execute(
        "INSERT INTO gp_elements "
        "(norad_id, epoch, mean_motion, eccentricity, inclination, source) VALUES "
        "(%s, %s, 15.5, 0.0004, 53.0, 'test'), "
        "(%s, %s, 15.5, 0.0004, 53.0, 'test'), "
        "(%s, %s, 15.5, 0.0004, 53.0, 'test'), "
        "(%s, %s, 14.2, 0.0010, 97.5, 'test')",
        (
            SAT_A, f"{DAY_1}T00:00:00Z",
            SAT_A, f"{DAY_2}T00:00:00Z",
            SAT_A, f"{DAY_3}T00:00:00Z",
            SAT_B, f"{DAY_1}T00:00:00Z",
        ),
    )
    return sat_ids, op_ids


@pytest.mark.db
def test_v_sat_operator_daily_attributes_days_by_ownership_window(db_conn):
    """The killer-chart mechanic: physics (sat_daily) is fixed, attribution flips at the
    acquisition date. Same object, same orbit, different operator before/after DAY_3."""
    try:
        with db_conn.cursor() as cur:
            _seed_acquisition_fixture(cur)

            cur.execute(
                "SELECT day::date, operator_name FROM v_sat_operator_daily "
                "WHERE norad_id = %s ORDER BY day",
                (SAT_A,),
            )
            rows = cur.fetchall()

        assert [r[0].isoformat() for r in rows] == [DAY_1, DAY_2, DAY_3]
        by_day = {r[0].isoformat(): r[1] for r in rows}
        assert by_day[DAY_1] == OP_ALPHA
        assert by_day[DAY_2] == OP_ALPHA
        assert by_day[DAY_3] == OP_BETA
        # Same underlying orbit throughout -- the attribution change is purely an identity-graph
        # fact, not a physics change (all three rows came from identical mean_motion/eccentricity
        # inputs above; sma_avg should be identical across the acquisition boundary).
        with db_conn.cursor() as cur:
            cur.execute(
                "SELECT DISTINCT sma_avg FROM v_sat_operator_daily WHERE norad_id = %s",
                (SAT_A,),
            )
            distinct_smas = cur.fetchall()
        assert len(distinct_smas) == 1, "physics aggregate must not change across the acquisition"
    finally:
        db_conn.rollback()


@pytest.mark.db
def test_v_sat_operator_daily_transition_day_attributes_single_owner(db_conn):
    """Half-open SCD2 boundary: on the exact split date (DAY_3), where ALPHA.valid_to ==
    BETA.valid_from, the satellite/day must be attributed to EXACTLY ONE operator -- the incoming
    BETA -- not double-counted under both. Guards the closed-BETWEEN regression."""
    try:
        with db_conn.cursor() as cur:
            _seed_acquisition_fixture(cur)

            cur.execute(
                "SELECT operator_name FROM v_sat_operator_daily "
                "WHERE norad_id = %s AND day::date = %s",
                (SAT_A, DAY_3),
            )
            rows = cur.fetchall()

        assert len(rows) == 1, f"transition day must yield exactly one owner row, got {rows}"
        assert rows[0][0] == OP_BETA, "boundary day belongs to the incoming operator"
    finally:
        db_conn.rollback()


@pytest.mark.db
@pytest.mark.graph
def test_v_congestion_exposure_returns_bins(db_conn):
    """Real-data invariants rather than the old synthetic fixture: since migration 0019 the
    view reads mv_latest_gp_element, and a materialization structurally cannot see an
    uncommitted fixture row (the same reason api caching is disabled under pytest — but a
    matview cannot be "disabled", so the test changes shape instead). What still gets gated:
    the view populates, its arithmetic invariants hold on every row, and a known LEO-dense
    operator actually appears."""
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT altitude_bin_50km, inclination_bin_5deg, bin_object_count, "
            "       operator_name, operator_object_count_in_bin, operator_exposure_contribution "
            "FROM v_congestion_exposure"
        )
        rows = cur.fetchall()
    assert len(rows) > 100, "exposure view went vacuous against live data"
    for alt_bin, inc_bin, bin_count, operator_name, op_count_in_bin, exposure in rows:
        assert isinstance(alt_bin, int)
        assert isinstance(inc_bin, int)
        assert bin_count >= op_count_in_bin > 0
        assert operator_name
        assert 0 < float(exposure) <= 1
    names = {r[3] for r in rows}
    assert any("SpaceX" in n or "OneWeb" in n for n in names), (
        "no known LEO-dense operator appears in the exposure field"
    )


def _view_statement(view_name: str) -> str:
    """The one CREATE OR REPLACE VIEW statement for view_name in metrics/benchmark_views.sql, with
    comments stripped the same way scripts/apply_metrics.py strips them before applying."""
    sql = (REPO_ROOT / "metrics" / "benchmark_views.sql").read_text()
    code_only = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    prefix = f"CREATE OR REPLACE VIEW {view_name} AS"
    matches = [stmt.strip() for stmt in code_only.split(";") if stmt.strip().startswith(prefix)]
    assert len(matches) == 1, f"expected one definition of {view_name}, found {len(matches)}"
    return matches[0]


@pytest.mark.db
def test_v_congestion_exposure_leaves_out_reentered_objects(db_conn):
    """Audit 2026-11-13: mv_latest_gp_element keeps an object's last element set after it
    decays, and this view binned every row of it. So an object that had already reentered still
    counted toward its bin's density, toward the catalog total and toward its operator's fleet
    size. The view now applies the same rule as GET /api/congestion: an object drops out when
    its recorded decay falls on or after the UTC day of its latest element set, and an element
    set newer than the decay date is kept, because then the decay date is the error.

    The view's own SELECT runs here as a TEMP view over TEMP tables, which shadow the real
    relations for this connection only, so the test seeds nothing in the shared database."""
    body = _view_statement("v_congestion_exposure").replace(
        "CREATE OR REPLACE VIEW", "CREATE TEMP VIEW", 1
    )
    try:
        with db_conn.cursor() as cur:
            # The session zone is west of UTC on purpose: 02:00 UTC on Nov 4 is still Nov 3
            # there, and the rule must compare UTC days.
            cur.execute("""
                SET LOCAL TIME ZONE 'America/Los_Angeles';
                CREATE TEMP TABLE mv_latest_gp_element (
                    norad_id bigint, epoch timestamptz, inclination float8,
                    perigee_km float8, apogee_km float8);
                CREATE TEMP TABLE satellite (
                    satellite_id bigint PRIMARY KEY, norad_id bigint UNIQUE, decay_date date);
                CREATE TEMP TABLE operator (operator_id bigint PRIMARY KEY, canonical_name text);
                CREATE TEMP TABLE satellite_operator (
                    satellite_id bigint, operator_id bigint, role text, valid_to date);
                INSERT INTO mv_latest_gp_element VALUES
                    (1, '2026-11-12 10:00+00', 53.0, 540, 560),  -- in orbit, no decay date
                    (2, '2026-11-12 10:00+00', 53.0, 540, 560),  -- in orbit, no decay date
                    (3, '2026-10-20 06:00+00', 53.0, 180, 200),  -- decayed after its last set
                    (4, '2026-11-12 10:00+00', 97.0, 540, 560),  -- decay date older than its set
                    (5, '2026-11-04 02:00+00', 97.0, 540, 560),  -- decay on the UTC day before
                    (6, '2026-11-03 06:00+00', 53.0, 150, 170);  -- decayed the same day
                INSERT INTO satellite VALUES
                    (1, 1, NULL), (2, 2, NULL), (3, 3, '2026-11-01'), (4, 4, '2021-03-18'),
                    (5, 5, '2026-11-03'), (6, 6, '2026-11-03');
                INSERT INTO operator VALUES (10, 'ALPHA'), (20, 'BETA');
                INSERT INTO satellite_operator VALUES
                    (1, 10, 'owner', NULL), (2, 10, 'owner', NULL), (3, 10, 'owner', NULL),
                    (4, 20, 'owner', NULL), (5, 20, 'owner', NULL), (6, 20, 'owner', NULL);
            """)
            cur.execute(body)
            cur.execute(
                "SELECT altitude_bin_50km, inclination_bin_5deg, bin_object_count, "
                "       bin_density_share::float8, operator_name, operator_object_count_in_bin, "
                "       operator_fleet_size::int, operator_exposure_contribution::float8 "
                "FROM v_congestion_exposure ORDER BY operator_name"
            )
            rows = cur.fetchall()
    finally:
        db_conn.rollback()

    # Objects 3 and 6 are gone, so four objects remain in two bins at 550 km. Each operator has
    # its whole remaining fleet of two in one bin that holds half of the field: 1.0 * 0.5.
    assert rows == [
        (11, 10, 2, 0.5, "ALPHA", 2, 2, 0.5),
        (11, 19, 2, 0.5, "BETA", 2, 2, 0.5),
    ]


def _seed_killer_fixture(cur):
    """One satellite whose TEMPORAL owner (SCD2) and NAIVE SATCAT owner code disagree -- the exact
    OneWeb->Eutelsat mechanic in miniature. Resolved current owner = BETA; SATCAT owner code
    'ZZOWNCODE' aliases to ALPHA. So temporal attribution credits BETA, naive-SATCAT credits ALPHA.
    """
    cur.execute(
        "INSERT INTO ingest_run (source, endpoint, started_at, finished_at, rows_ingested, "
        "bytes_downloaded, status) VALUES ('satcat', 'test', now(), now(), 1, 1, 'ok') "
        "RETURNING ingest_run_id"
    )
    run_id = cur.fetchone()[0]
    cur.execute(
        "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, launch_date) "
        "VALUES (%s, '2021-010A', 'ZZ TEST KILLER SAT', 'PAYLOAD', '2021-01-01') "
        "RETURNING satellite_id",
        (SAT_KILLER,),
    )
    sat_id = cur.fetchone()[0]
    cur.execute(
        "INSERT INTO operator (canonical_name, country, operator_class) "
        "VALUES (%s, 'US', 'commercial'), (%s, 'US', 'commercial') "
        "RETURNING canonical_name, operator_id",
        (OP_ALPHA, OP_BETA),
    )
    op = dict(cur.fetchall())
    cur.execute(
        "INSERT INTO satellite_operator "
        "(satellite_id, operator_id, role, valid_from, valid_to, source) "
        "VALUES (%s, %s, 'owner', %s, NULL, 'test')",
        (sat_id, op[OP_BETA], DAY_1),
    )
    cur.execute(
        "INSERT INTO operator_alias (operator_id, alias, source) VALUES (%s, 'ZZOWNCODE', 'satcat')",
        (op[OP_ALPHA],),
    )
    seed_claim(cur, sat_id, "satcat", "owner", "ZZOWNCODE", run_id, key=str(SAT_KILLER))
    cur.execute(
        "INSERT INTO gp_elements (norad_id, epoch, mean_motion, eccentricity, inclination, source) "
        "VALUES (%s, %s, 15.5, 0.0004, 53.0, 'test'), (%s, %s, 15.5, 0.0004, 53.0, 'test')",
        (SAT_KILLER, f"{DAY_1}T00:00:00Z", SAT_KILLER, f"{DAY_2}T00:00:00Z"),
    )


@pytest.mark.db
def test_v_killer_chart_temporal_and_naive_satcat_diverge(db_conn):
    """SPEC §12 acceptance: the same satellite is attributed to DIFFERENT operators by temporal
    identity resolution vs naive SATCAT owner codes -- the delta the killer chart visualizes."""
    try:
        with db_conn.cursor() as cur:
            _seed_killer_fixture(cur)
            cur.execute(
                "SELECT COALESCE(max(temporal_sats), 0), COALESCE(max(naive_satcat_sats), 0) "
                "FROM v_killer_chart WHERE operator_name = %s",
                (OP_BETA,),
            )
            beta_temporal, beta_naive = cur.fetchone()
            cur.execute(
                "SELECT COALESCE(max(temporal_sats), 0), COALESCE(max(naive_satcat_sats), 0) "
                "FROM v_killer_chart WHERE operator_name = %s",
                (OP_ALPHA,),
            )
            alpha_temporal, alpha_naive = cur.fetchone()
        # Resolved (SCD2) owner BETA is credited only by temporal attribution.
        assert beta_temporal >= 1 and beta_naive == 0
        # SATCAT owner code maps to ALPHA, credited only by the naive method.
        assert alpha_naive >= 1 and alpha_temporal == 0
    finally:
        db_conn.rollback()


@pytest.mark.db
def test_v_time_to_operational_measures_orbit_raising(db_conn):
    """A LEO payload spends 3 days in a lower insertion orbit (>15 km below its shell median, out of
    band) then stays in band; time-to-operational is the first day of that streak (launch + 3), not
    launch day and not the streak's 7th day."""
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, "
                "launch_date) VALUES (%s, '2026-011A', 'ZZ TEST TTO SAT', 'PAYLOAD', %s) "
                "RETURNING satellite_id",
                (SAT_TTO, TTO_DAYS[0]),
            )
            sat_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO operator (canonical_name, country, operator_class) "
                "VALUES (%s, 'US', 'commercial') RETURNING operator_id",
                (OP_TTO,),
            )
            op_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO satellite_operator "
                "(satellite_id, operator_id, role, valid_from, valid_to, source) "
                "VALUES (%s, %s, 'owner', %s, NULL, 'test')",
                (sat_id, op_id, TTO_DAYS[0]),
            )
            values, params = [], []
            for i, day in enumerate(TTO_DAYS):
                mean_motion = 15.7 if i < 3 else 15.5  # raising (sma ~6737) vs stable (sma ~6795)
                values.append("(%s, %s, %s, 0.0004, 53.0, 'test')")
                params += [SAT_TTO, f"{day}T00:00:00Z", mean_motion]
            cur.execute(
                "INSERT INTO gp_elements (norad_id, epoch, mean_motion, eccentricity, inclination, "
                "source) VALUES " + ", ".join(values),
                params,
            )
            cur.execute(
                "SELECT days_to_operational, operational_date FROM v_time_to_operational "
                "WHERE norad_id = %s",
                (SAT_TTO,),
            )
            row = cur.fetchone()
        assert row is not None, "a converging satellite must get a time-to-operational row"
        days, operational_date = row
        assert days == 3, f"operational on the first of the in-band days (launch+3), got {days}"
        assert operational_date.isoformat() == TTO_DAYS[3]
    finally:
        db_conn.rollback()


def _install_temp_view(cur, name: str) -> None:
    """The view's own SELECT as a TEMP view over the TEMP tables the test made. Those shadow the
    real relations for this connection only, so nothing is seeded in the shared database, and
    planted days keep their own dates (the real sat_daily shows uncommitted rows only above its
    watermark)."""
    cur.execute(_view_statement(name).replace("CREATE OR REPLACE VIEW", "CREATE TEMP VIEW", 1))


HISTORY_START, LAST_DAY = date(2024, 1, 1), date(2026, 12, 21)


def _days_to_operational(conn, satellites) -> dict[str, int]:
    """{satellite: days} as v_time_to_operational gives them for planted orbits. A satellite the
    view leaves out is not in the answer.

    satellites is [(name, operator, launch date, day of the first element set, [(day, km), ...])],
    and a sixth item may list the days without an element set. Days count from launch, the altitude
    runs in straight lines through the points and is level after the last one, and there is one row
    a day until LAST_DAY. One old satellite of somebody else opens the history on HISTORY_START."""
    satellites = [("old", "NOBODY", HISTORY_START, 0, [(0, 700)]), *satellites]
    try:
        with conn.cursor() as cur:
            cur.execute("""
                SET LOCAL TIME ZONE 'UTC';
                CREATE TEMP TABLE sat_daily (
                    norad_id bigint, day timestamptz, sma_avg float8, sma_stddev float8,
                    perigee_min float8, apogee_max float8, elset_count bigint);
                CREATE TEMP TABLE satellite (
                    satellite_id bigint, norad_id bigint, canonical_name text, object_type text,
                    launch_date date);
                CREATE TEMP TABLE operator (operator_id bigint, canonical_name text);
                CREATE TEMP TABLE satellite_operator (
                    satellite_id bigint, operator_id bigint, role text, valid_from date,
                    valid_to date);
            """)
            for i, (name, operator, launch, first, points, *missing) in enumerate(satellites):
                cur.execute(
                    "INSERT INTO satellite VALUES (%s, %s, %s, 'PAYLOAD', %s)", (i, i, name, launch)
                )
                cur.execute(
                    "INSERT INTO operator SELECT %s, %s WHERE NOT EXISTS "
                    "(SELECT 1 FROM operator WHERE canonical_name = %s)", (i, operator, operator)
                )
                cur.execute(
                    "INSERT INTO satellite_operator SELECT %s, operator_id, 'owner', %s, NULL "
                    "FROM operator WHERE canonical_name = %s", (i, launch, operator)
                )
                days = np.setdiff1d(np.arange(first, (LAST_DAY - launch).days + 1), missing)
                sma = 6378.137 + np.interp(days, *zip(*points))
                cur.execute(
                    "INSERT INTO sat_daily (norad_id, day, sma_avg) SELECT %s, %s::date + d, sma "
                    "FROM unnest(%s::int[], %s::float8[]) AS t (d, sma)",
                    (i, launch, days.tolist(), sma.tolist()),
                )
            # The daily view with each day's owner comes along, so that the answer rests on the
            # planted rows whichever of the two the view reads.
            _install_temp_view(cur, "v_sat_operator_daily")
            _install_temp_view(cur, "v_time_to_operational")
            cur.execute(
                "SELECT canonical_name, days_to_operational "
                "FROM v_time_to_operational JOIN satellite USING (satellite_id)"
            )
            return {name: days for name, days in cur.fetchall() if name != "old"}
    finally:
        conn.rollback()


# Climbs 6.25 km a day from day 10 and holds 550 km from day 50: within 15 km of it from day 48.
CLIMB_TO_550 = [(10, 300), (50, 550)]


@pytest.mark.db
def test_v_time_to_operational_needs_the_whole_climb_on_record(db_conn):
    """Two groups had a value that says nothing about them. Satellites that had been up for 636
    days when their first element set arrived showed 636, the day our history of them starts.
    Satellites launched two weeks ago showed 3, because the orbit they were released into was the
    only one they had. Neither is measured now, nor is one that has waited there for ten weeks.
    One seen from its second day on still is."""
    days = _days_to_operational(db_conn, [
        *((f"late {i}", "LATE", date(2024, 10, 23), 636, [(0, 496.7)]) for i in range(3)),
        *((f"new {i}", "NEW", date(2026, 12, 7), 3, [(0, 596)]) for i in range(3)),
        ("waiting for ten weeks", "WAITING", date(2026, 10, 12), 3, [(0, 596)]),
        *((f"seen {i}", "SEEN", date(2026, 7, 25), 2, CLIMB_TO_550) for i in range(3)),
    ])
    assert days == {"seen 0": 48, "seen 1": 48, "seen 2": 48}


@pytest.mark.db
def test_v_time_to_operational_measures_to_the_highest_orbit_held(db_conn):
    """The target was the median of the last 30 days. Starlinks that had held 550 km for months
    and were then lowered showed 307 to 451 days, the time until the lowering. The target is the
    highest orbit a satellite has held for 30 days, so a lowering changes nothing, and neither do
    the few days it spends where a higher release left it. The known cost is the last case: a
    satellite raised again later is measured to the higher orbit."""
    launch = date(2025, 7, 10)  # 529 days before the last day
    days = _days_to_operational(db_conn, [
        ("holds", "A", launch, 2, CLIMB_TO_550),
        ("lowered, then held", "B", launch, 2, [*CLIMB_TO_550, (200, 550), (230, 465)]),
        ("being lowered now", "C", launch, 2, [*CLIMB_TO_550, (489, 550), (529, 430)]),
        ("released higher", "D", launch, 2, [(8, 590), (24, 500)]),
        ("raised again", "E", launch, 2, [(10, 330), (40, 450), (110, 450), (135, 550)]),
    ])
    assert days == {
        "holds": 48, "lowered, then held": 48, "being lowered now": 48, "released higher": 22,
        "raised again": 132,
    }


@pytest.mark.db
def test_v_time_to_operational_needs_to_see_the_satellite_arrive(db_conn):
    """Our record has a hole from 11 to 19 July 2026. Satellites that a rideshare launch of 7 July
    had left in their working orbit all showed 14 days, the day the record resumed, and would have
    led the TTO column. An arrival counts only if the satellite was seen, or launched, in the week
    before it."""
    days = _days_to_operational(db_conn, [
        *((f"first seen after the hole {i}", "A", date(2026, 7, 7), 14, [(0, 592)])
          for i in range(3)),
        ("in the record twice before it", "B", date(2026, 6, 26), 11, [(0, 553)],
         [12, 13, *range(15, 25)]),
        ("climbed during it", "C", date(2026, 6, 12), 4, [(4, 300), (24, 419), (28, 419), (36, 465)],
         range(29, 39)),
        ("arrived just before it", "D", date(2026, 5, 30), 4, [(10, 300), (40, 465)],
         range(42, 52)),
        ("first seen in orbit on day 7", "E", date(2026, 9, 1), 7, [(0, 550)]),
        ("first seen in orbit on day 8", "F", date(2026, 9, 1), 8, [(0, 550)]),
    ])
    assert days == {"arrived just before it": 38, "first seen in orbit on day 7": 7}


@pytest.mark.db
def test_v_time_to_operational_does_not_start_over_on_a_missing_day(db_conn):
    """Many satellites have no element set on some days. Each such day started the count of seven
    in-band days again: XSD-50 was in its orbit the day after launch and showed 16 days, because
    days 7, 13 and 15 were missing. Only a day outside the band starts the count again."""
    days = _days_to_operational(db_conn, [
        ("in orbit from day 1", "A", date(2026, 8, 1), 1, [(0, 528)], [7, 13, 15]),
        ("climbed", "B", date(2026, 7, 25), 2, CLIMB_TO_550, [50, 52, 55]),
        ("left the band again", "C", date(2026, 7, 25), 2, [*CLIMB_TO_550, (51, 530), (52, 550)]),
    ])
    assert days == {"in orbit from day 1": 1, "climbed": 48, "left the band again": 52}


@pytest.mark.db
def test_v_time_to_operational_leaves_out_a_satellite_still_climbing(db_conn):
    """OneWeb releases near 613 km, waits there for some weeks and climbs to 1,218 km for half a
    year. The wait is an orbit held for 30 days, so on the way up it would count as the orbit
    reached and the satellite would show 0 days. It has no value until it holds the higher one."""
    launch, wait = date(2026, 6, 4), [(0, 613), (28, 613)]  # 200 days before the last day
    days = _days_to_operational(db_conn, [
        ("climbing without a stop", "A", launch, 0, [(0, 613), (460, 1217.7)]),
        ("waited, now climbing", "B", launch, 0, [*wait, (460, 1217.7)]),
        ("waited, arrived", "C", date(2025, 7, 10), 0, [*wait, (216, 1217.7)]),
    ])
    assert days == {"waited, arrived": 212}


@pytest.mark.db
def test_v_time_to_operational_leaves_out_an_orbit_outside_the_shell_band(db_conn):
    """A shell is a 50 km altitude bin, wider than the 30 km band around its median. A satellite
    that holds another orbit of the same bin only crosses the band on its way, so the day it
    entered the band is not an arrival."""
    launch = date(2026, 7, 25)
    days = _days_to_operational(db_conn, [
        *((f"at 550 km, {i}", "FLEET", launch, 2, CLIMB_TO_550) for i in range(3)),
        *((f"at 571 km, {i}", "FLEET", launch, 2, [(10, 351), (65, 571)]) for i in range(2)),
    ])
    assert days == {f"at 550 km, {i}": 48 for i in range(3)}


@pytest.mark.db
def test_v_station_keeping_operator_reports_p50(db_conn):
    """The per-operator station-keeping rollup returns a non-null p50 rolling-stddev for an ACTIVE
    payload with enough days to form a rolling window."""
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, "
                "launch_date) VALUES (%s, '2020-012A', 'ZZ TEST SK SAT', 'PAYLOAD', '2020-01-01') "
                "RETURNING satellite_id",
                (SAT_SK,),
            )
            sat_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO operator (canonical_name, country, operator_class) "
                "VALUES (%s, 'US', 'commercial') RETURNING operator_id",
                (OP_SK,),
            )
            op_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO satellite_operator "
                "(satellite_id, operator_id, role, valid_from, valid_to, source) "
                "VALUES (%s, %s, 'owner', %s, NULL, 'test')",
                (sat_id, op_id, DAY_1),
            )
            cur.execute(
                "INSERT INTO satellite_status_history "
                "(satellite_id, canonical_status, observed_at, source) "
                "VALUES (%s, 'ACTIVE', now(), 'test')",
                (sat_id,),
            )
            # The view reads status from mv_latest_satellite_status (migration 0025), which
            # cannot see this transaction's rows until refreshed; a plain (non-CONCURRENT)
            # refresh is transactional, so the rollback below undoes it too.
            cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
            # Three days with slightly varying sma so the rolling stddev is defined and non-zero.
            cur.execute(
                "INSERT INTO gp_elements (norad_id, epoch, mean_motion, eccentricity, inclination, "
                "source) VALUES (%s, %s, 15.50, 0.0004, 53.0, 'test'), "
                "(%s, %s, 15.51, 0.0004, 53.0, 'test'), (%s, %s, 15.52, 0.0004, 53.0, 'test')",
                (
                    SAT_SK, f"{DAY_1}T00:00:00Z",
                    SAT_SK, f"{DAY_2}T00:00:00Z",
                    SAT_SK, f"{DAY_3}T00:00:00Z",
                ),
            )
            cur.execute(
                "SELECT active_satellite_count, p50_station_keeping_km "
                "FROM v_station_keeping_operator WHERE operator_name = %s",
                (OP_SK,),
            )
            row = cur.fetchone()
        assert row is not None, "the ACTIVE seeded operator must appear in the rollup"
        active_count, p50 = row
        assert active_count >= 1
        assert p50 is not None and float(p50) >= 0.0
    finally:
        db_conn.rollback()


@pytest.mark.db
def test_v_deorbit_compliance_flags_late_deorbit(db_conn):
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO satellite "
                "(norad_id, cospar_id, canonical_name, object_type, launch_date, decay_date) "
                "VALUES (%s, '2015-003A', 'ZZ TEST SAT DECAYED', 'PAYLOAD', '2015-01-01', "
                "'2021-01-01') RETURNING satellite_id",
                (SAT_A + 1,),
            )
            satellite_id = cur.fetchone()[0]
            cur.execute(
                "INSERT INTO satellite_status_history "
                "(satellite_id, canonical_status, observed_at, source) VALUES "
                "(%s, 'ACTIVE', '2015-06-01T00:00:00Z', 'test'), "
                "(%s, 'DECAYED', '2021-06-01T00:00:00Z', 'test')",
                (satellite_id, satellite_id),
            )
            # Same reason as test_v_station_keeping_operator_reports_p50: the view's status
            # comes from the matview, refreshed inside this transaction and rolled back with it.
            cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")

            cur.execute(
                "SELECT elapsed_days, compliant FROM v_deorbit_compliance WHERE norad_id = %s",
                (SAT_A + 1,),
            )
            elapsed_days, compliant = cur.fetchone()

        assert elapsed_days > 365 * 5
        assert compliant is False
    finally:
        db_conn.rollback()


@pytest.mark.db
def test_v_deorbit_compliance_waits_until_the_five_years_are_over(db_conn):
    """Only a satellite that came down could have a verdict, and the status history is younger
    than five years, so every rate on the site read 100%. A verdict now needs the five years since
    the satellite was last seen ACTIVE to be over, and then one still in low Earth orbit has
    failed. The rule says nothing about one retired above it."""
    cases = [  # last seen ACTIVE, status now, reentry, last perigee, verdict
        ("6 years", "DECAYED", "3 years", 200, True),
        ("6 years", "DECAYED", "3 years", None, True),
        ("6 years", "INACTIVE", None, 780, False),
        ("6 years", "INACTIVE", None, 1999, False),
        ("7 years", "DECAYED", "1 year", 200, False),
        ("6 years", "INACTIVE", None, 36100, None),  # a graveyard above GEO
        ("6 years", "INACTIVE", None, None, None),  # no orbit on record
        ("2 months", "DECAYED", "1 month", 200, None),
        ("2 months", "INACTIVE", None, 780, None),
        (None, "DECAYED", "1 month", 200, None),  # never seen ACTIVE here
    ]
    try:
        with db_conn.cursor() as cur:
            cur.execute("""
                CREATE TEMP TABLE satellite (
                    satellite_id int, norad_id int, canonical_name text, decay_date date);
                CREATE TEMP TABLE satellite_status_history (
                    satellite_id int, canonical_status text, observed_at timestamptz);
                CREATE TEMP TABLE mv_latest_satellite_status (
                    satellite_id int, canonical_status text);
                CREATE TEMP TABLE mv_latest_gp_element (norad_id int, perigee_km float);
            """)
            for i, (active, status, reentry, perigee, _) in enumerate(cases):
                cur.execute(
                    "INSERT INTO satellite VALUES (%s, %s, 'ZZ', (now() - %s::interval)::date)",
                    (i, i, reentry),
                )
                cur.execute("INSERT INTO mv_latest_satellite_status VALUES (%s, %s)", (i, status))
                if perigee is not None:
                    cur.execute("INSERT INTO mv_latest_gp_element VALUES (%s, %s)", (i, perigee))
                cur.execute(
                    "INSERT INTO satellite_status_history SELECT %s, 'ACTIVE', now() - %s::interval"
                    " WHERE %s::interval IS NOT NULL", (i, active, active),
                )
            _install_temp_view(cur, "v_deorbit_compliance")
            cur.execute("SELECT compliant FROM v_deorbit_compliance ORDER BY satellite_id")
            verdicts = [row[0] for row in cur.fetchall()]
    finally:
        db_conn.rollback()
    assert verdicts == [case[-1] for case in cases]


@pytest.mark.db
def test_the_median_lifetime_leaves_out_what_the_iss_released(db_conn):
    """The catalogs give a satellite released from the station the station's launch date, so a
    cubesat that flew for months had lived for 28 years in its maker's median."""
    satellites = [  # COSPAR id, launch, decay
        ("2024-001A", "2024-01-01", "2026-01-01"),
        (None, "2024-01-01", "2025-01-01"),
        ("1998-067ZZ", "1998-11-20", "2026-11-03"),
        ("1998-067A", "1998-11-20", "2026-11-20"),  # the station itself
    ]
    try:
        build_bus.apply_definitions(db_conn)
        with db_conn.cursor() as cur:
            run = cur.execute(
                "INSERT INTO ingest_run (source, endpoint, started_at) "
                "VALUES ('gcat', 'test', now()) RETURNING ingest_run_id").fetchone()[0]
            for i, (cospar, launch, decay) in enumerate(satellites):
                sat_id = cur.execute(
                    "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, "
                    "launch_date, decay_date) VALUES (%s, %s, 'ZZ TEST CUBESAT', 'PAYLOAD', %s, %s)"
                    " RETURNING satellite_id", (SAT_A + 10 + i, cospar, launch, decay)).fetchone()[0]
                cur.execute(
                    "INSERT INTO satellite_status_history (satellite_id, canonical_status, "
                    "observed_at, source) VALUES (%s, 'DECAYED', now(), 'test')", (sat_id,))
                cur.execute(
                    "INSERT INTO satellite_bus (satellite_id, manufacturer_code, manufacturer_name,"
                    " manufacturer_slug, source_key, ingest_run_id) "
                    "VALUES (%s, 'ZZISS', 'ZZ Cubesat Maker', 'zz-cubesat-maker', %s, %s)",
                    (sat_id, f"S{SAT_A + 10 + i}", run))
            cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
            days = cur.execute(
                "SELECT cospar_id, lifetime_days FROM v_bus_sat "
                "WHERE manufacturer_slug = 'zz-cubesat-maker'").fetchall()
            row = cur.execute(
                "SELECT decayed_count, lifetime_n FROM v_bus_benchmarks_manufacturer "
                "WHERE manufacturer_slug = 'zz-cubesat-maker'").fetchone()
    finally:
        db_conn.rollback()
    assert dict(days) == {"2024-001A": 731, None: 366, "1998-067ZZ": None, "1998-067A": 10227}
    assert row == (4, 3)


@pytest.mark.db
def test_no_disposal_rate_while_the_status_history_is_younger_than_five_years(db_conn):
    """The leaderboard's side of the same rule, through the real views: a maker with one satellite
    that came down after being ACTIVE and one that died in orbit had a rate of 100%, n 1."""
    try:
        with db_conn.cursor() as cur:
            cur.execute(
                "INSERT INTO ingest_run (source, endpoint, started_at) "
                "VALUES ('gcat', 'test', now()) RETURNING ingest_run_id"
            )
            run = cur.fetchone()[0]
            for norad, decay, status in (
                (SAT_A + 2, date.today() - timedelta(days=30), "DECAYED"),
                (SAT_A + 3, None, "INACTIVE"),
            ):
                cur.execute(
                    "INSERT INTO satellite (norad_id, canonical_name, object_type, launch_date, "
                    "decay_date) VALUES (%s, 'ZZ TEST SAT RETIRED', 'PAYLOAD', '2024-01-01', %s) "
                    "RETURNING satellite_id",
                    (norad, decay),
                )
                sat_id = cur.fetchone()[0]
                cur.execute(
                    "INSERT INTO satellite_status_history "
                    "(satellite_id, canonical_status, observed_at, source) VALUES "
                    "(%s, 'ACTIVE', now() - interval '90 days', 'test'), "
                    "(%s, %s, now(), 'test')",
                    (sat_id, sat_id, status),
                )
                cur.execute(
                    "INSERT INTO satellite_bus (satellite_id, manufacturer_code, manufacturer_name,"
                    " manufacturer_slug, source_key, ingest_run_id) "
                    "VALUES (%s, 'ZZTEST', 'ZZ Test Maker', 'zz-test-maker', %s, %s)",
                    (sat_id, f"S{norad}", run),
                )
            # Plain refreshes are transactional, so the rollback below undoes them too.
            cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
            cur.execute("REFRESH MATERIALIZED VIEW mv_bus_behavior_sat")
            cur.execute(
                "SELECT fleet_total, decayed_count, disposal_n, disposal_compliance_pct "
                "FROM v_bus_benchmarks_manufacturer WHERE manufacturer_slug = 'zz-test-maker'"
            )
            row = cur.fetchone()
    finally:
        db_conn.rollback()
    assert row == (2, 1, 0, None)
