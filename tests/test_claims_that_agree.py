"""Claims that can both be true are not a conflict, on every surface that compares them.

Two ways a source says less than it seems to, and was read as saying more (audit 2026-12-22):

  * GCAT often knows a decay only to the month or the year: "1966 Jan", "2023?". The comparison
    took those for January 1 and for the first of the month, so 14 of the 3,554 decay-date
    conflicts were catalogs that agree ("1966 Jan" against "1966-01-30").
  * GCAT marks a probable status with a trailing "?". The resolver reads "R?" as R, reentered.
    The card did not find the code in its map and called it a disagreement with SATCAT's "D", and
    the Conflicts page left out "R?" against SATCAT's "+", which is one.

Every db test seeds real tables inside db_conn's transaction and rolls back.
"""

import datetime as dt
import sys
import warnings
from pathlib import Path

import pytest
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from api.routers import conflicts, satellites

from identity.normalize import dates_disagree
from quality import audit_report
from quality.report import _section_decay_date_conflicts, _section_status_disagreements
from tests.claimfix import seed_claim

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import build_graph  # noqa: E402

# Reserved synthetic NORAD ids for this file.
BASE = 971700000

# name: (norad offset, SATCAT status, SATCAT decay, GCAT status, GCAT DDate, Space-Track message)
CASES = {
    # IMP B, NORAD 889
    "month_holds_the_day": (1, "D", "1966-01-30", "R", "1966 Jan", None),
    "month_does_not": (2, "D", "1966-02-02", "R", "1966 Jan", None),
    "year_holds_the_day": (3, "D", "2023-05-04", "R", "2023?", None),
    "year_does_not": (4, "D", "2024-01-02", "R", "2023?", None),
    "two_days": (5, "D", "2020-01-05", "R", "2020 Jan  3", None),
    # the vague one agrees with both, and they do not agree with each other
    "third_source": (6, "D", "1966-01-30", "R", "1966 Jan", "1966-01-31"),
    # a decade is no date, so it cannot contradict one
    "decade": (7, "D", "2005-03-01", "R", "2000s?", None),
    "probably_reentered": (8, "D", "2005-03-01", "R?", "2005 Mar  1", None),
    "probably_reentered_but_active": (9, "+", None, "R?", "2005 Mar  1", None),
}
DATES_DISAGREE = {"month_does_not", "year_does_not", "two_days", "third_source"}
STATUSES_DISAGREE = {"probably_reentered_but_active"}


@pytest.mark.parametrize("values, disagree", [
    (["1966 Jan", "1966-01-30"], False),
    (["1966 Jan", "1966-02-02"], True),
    (["1966 Jan", "1965-12-31"], True),
    (["2023?", "2023-05-04"], False),
    (["2023?", "2024-01-01"], True),
    (["2024 Feb?", "2024-02-29"], False),
    (["2024 Apr?", "2024"], False),
    (["1957 Dec  1 1000?", "1957-12-01"], False),
    (["2020-01-03", "2020-01-05"], True),
    # each pair that includes the month agrees, and the two days do not
    (["1966 Jan", "1966-01-30", "1966-01-31"], True),
    # values that give no date say nothing against the others
    (["2000s?", "2005-03-01"], False),
    (["-", None, "2005-03-01"], False),
    ([dt.date(2020, 1, 3), "2020 Jan  3"], False),
    (["2020-01-03"], False),
    ([], False),
])
def test_dates_disagree_only_when_no_day_fits_them_all(values, disagree):
    assert dates_disagree(values) is disagree
    assert dates_disagree(reversed(values)) is disagree


@pytest.fixture
def seeded(db_conn):
    """{name: satellite_id} for CASES, seeded with the status map from identity/status_map.yml."""
    ids = {}
    try:
        with db_conn.cursor() as cur:
            build_graph.seed_status_map(db_conn)
            cur.execute(
                "INSERT INTO ingest_run (source, endpoint, started_at, finished_at, "
                "rows_ingested, bytes_downloaded, status) "
                "VALUES ('satcat', 'test', now(), now(), 1, 1, 'ok') RETURNING ingest_run_id")
            run = cur.fetchone()[0]
            for name, (n, sc_status, sc_decay, gc_status, gc_decay, message) in CASES.items():
                norad = str(BASE + n)
                cur.execute(
                    "INSERT INTO satellite (norad_id, canonical_name, object_type) "
                    "VALUES (%s, %s, 'PAYLOAD') RETURNING satellite_id",
                    (norad, f"ZZ TEST AGREE {name}"))
                sat = ids[name] = cur.fetchone()[0]
                seed_claim(cur, sat, "satcat", "status", sc_status, run, key=norad)
                if sc_decay:
                    seed_claim(cur, sat, "satcat", "decay_date", sc_decay, run, key=norad)
                seed_claim(cur, sat, "gcat", "status", gc_status, run, key=f"S{norad}")
                seed_claim(cur, sat, "gcat", "decay_date", gc_decay, run, key=f"S{norad}")
                if message:
                    seed_claim(cur, None, "spacetrack_decay", "decay_date", message, run, key=norad)
        yield db_conn, ids
    finally:
        db_conn.rollback()


def _names(ids, satellite_ids):
    by_id = {sat: name for name, sat in ids.items()}
    return {by_id[s] for s in satellite_ids if s in by_id}


@pytest.mark.db
def test_the_conflicts_page_lists_only_claims_that_cannot_both_be_true(seeded):
    conn, ids = seeded
    conn.row_factory = dict_row
    decay = conflicts._decay_conflict_rows(conn)
    status = conflicts._status_conflict_rows(conn)
    assert _names(ids, [r["satellite_id"] for r in decay]) == DATES_DISAGREE
    assert _names(ids, [r["satellite_id"] for r in status]) == STATUSES_DISAGREE
    row = next(r for r in status if r["satellite_id"] == ids["probably_reentered_but_active"])
    assert (row["satcat_status"], row["gcat_status"]) == ("ACTIVE", "DECAYED")


@pytest.mark.db
def test_the_card_agrees_with_the_conflicts_page(seeded):
    conn, ids = seeded
    conn.row_factory = dict_row
    found = {name: satellites.detail(sat, db=conn)["conflicts"] for name, sat in ids.items()}
    assert {name for name, attrs in found.items() if "decay_date" in attrs} == DATES_DISAGREE
    assert {name for name, attrs in found.items() if "status" in attrs} == STATUSES_DISAGREE


@pytest.mark.db
def test_the_reports_agree_with_the_conflicts_page(seeded):
    conn, _ids = seeded

    def mine(rows):
        numbers = {norad - BASE for norad, *_ in rows if norad and BASE < norad < BASE + 100}
        return {name for name, case in CASES.items() if case[0] in numbers}

    with conn.cursor() as cur:
        assert mine(_section_decay_date_conflicts(cur)[1]) == DATES_DISAGREE
        assert mine(_section_status_disagreements(cur)[1]) == STATUSES_DISAGREE
        # The audit prints both as a share of the objects two catalogs give a status for, so an
        # object that can be a conflict has to be in that number as well.
        conflicting, compared = audit_report._catalog_integrity(cur)["status"]
        cur.execute("DELETE FROM claim WHERE source = 'gcat' AND source_key = ANY(%s)",
                    ([f"S{BASE + CASES[name][0]}" for name in
                      ("probably_reentered", "probably_reentered_but_active")],))
        without = audit_report._catalog_integrity(cur)["status"]
    assert (conflicting - without[0], compared - without[1]) == (1, 2)
