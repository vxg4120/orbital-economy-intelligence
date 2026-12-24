"""What the list of pending filings reads (migration 0036): of each of the FCC's tables the newest
copy that was loaded to its end, and in it the satellite and the applicant of each filing."""

import pytest
from psycopg.rows import dict_row

from api.routers import filings

_FILING = """
INSERT INTO raw_ibfs_filings (ingest_run_id, file_number, callsign, subsystem_code, app_type_code,
                              date_filed, date_grant, applicant_address_key, frn)
VALUES (%s, %s, %s, %s, 'MOD', %s, %s, %s, %s)"""


@pytest.fixture
def fcc(db_conn):
    """Copies newer than any other: two from before, the one that counts, and one that broke off. The
    last run is of another source."""
    db_conn.row_factory = dict_row
    with db_conn.cursor() as cur:
        def run(status):
            cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, status) "
                        "VALUES ('t', 't', now(), %s) RETURNING ingest_run_id", (status,))
            return cur.fetchone()["ingest_run_id"]

        first, before, now, broken, _ = (run(s) for s in ("ok", "ok", "ok", "error", "ok"))
        for copy, name in ((before, "BEFORE"), (now, "NOW"), (broken, "BROKEN")):
            cur.executemany(_FILING, [
                (copy, name, "S2981", "SAT", "2025-06-01", None, 1, None),
                (copy, "NOCALL", None, "SAT", "2025-05-02", None, None, None),
                (copy, "NEW", "s2981", "SAT", "2025-05-01", None, 1, "own"),
                (copy, "OLDER", "S2981", "SAT", "2020-01-01", None, 2, "own"),
                (copy, "GRANTED", "S2981", "SAT", "2019-01-01", "2020-01-01", 1, None),
                (copy, "EARTH", "S2981", "SES", "2025-01-01", None, 1, None),
                (copy, "NODATE", "S2981", "SAT", None, None, 1, None),
            ])
        cur.executemany(
            "INSERT INTO raw_ibfs_space_stations (ingest_run_id, us_name, itu_name, orbit_location) "
            "VALUES (%s, %s, %s, %s)",
            [(before, "Before (S2981)", None, None), (broken, "Broken (S2981)", None, None),
             (now, "Two (S2981)", "USASAT-2", "99 W"), (now, "One (S2981)", "USASAT-2", None),
             (now, "S2981/3070", None, None)])
        # this copy has no addresses, so those from before give the names
        cur.executemany(
            "INSERT INTO raw_ibfs_addresses (ingest_run_id, address_key, name, frn) "
            "VALUES (%s, %s, %s, %s)",
            [(first, 1, "0 Inc.", "0"), (before, 1, "B Inc.", "b"), (before, 1, "A Inc.", "a"),
             (broken, 2, "C Inc.", "c")])
    yield db_conn
    db_conn.rollback()


@pytest.mark.db
def test_each_filing_has_its_satellite_and_its_applicant(fcc):
    answer = filings.pending(fcc, None, None, 50, 0)
    asked = ("file_number", "satellite_name", "itu_name", "orbit_location", "applicant_name",
             "applicant_frn")
    assert [tuple(row[key] for key in asked) for row in answer["rows"]] == [
        ("NOW", "One (S2981) / Two (S2981)", "USASAT-2", "99 W", "A Inc.", "a"),
        ("NOCALL", None, None, None, None, None),
        ("NEW", "One (S2981) / Two (S2981)", "USASAT-2", "99 W", "A Inc.", "a"),
        ("OLDER", "One (S2981) / Two (S2981)", "USASAT-2", "99 W", None, "own"),
    ]
    assert (answer["total"], str(answer["newest_filed"])) == (4, "2025-06-01")


@pytest.mark.db
def test_each_filing_says_what_else_is_filed_for_its_call_sign(fcc):
    rows = {row["file_number"]: row for row in filings.pending(fcc, None, None, 50, 0)["rows"]}
    asked = ("docket_filings_total", "docket_filings_pending", "docket_filings_granted")
    assert [rows["OLDER"][key] for key in asked] == [4, 2, 1]
    assert [rows["NOCALL"][key] for key in asked] == [None, None, None]
    docket = filings.docket("s2981", fcc)
    timeline = [row["file_number"] for row in docket["timeline"]]
    assert timeline == ["GRANTED", "OLDER", "NOW", "NODATE"]
    assert docket["summary"]["filings_total"] == 4
