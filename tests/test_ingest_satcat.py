"""CelesTrak SATCAT bulk CSV loader tests: header-name parsing + full land-into-DB round trip."""

import datetime as dt
from pathlib import Path

import pytest
import responses

from ingest import celestrak_satcat, runlog
from scripts import ingest_all
from tests.fixtures.dbutil import cleanup_since, run_id_baseline

FIXTURE = Path(__file__).parent / "fixtures" / "satcat_sample.csv"


@pytest.fixture
def clean_db(db_conn):
    baseline = run_id_baseline(db_conn)
    yield db_conn
    cleanup_since(db_conn, baseline)


def test_parse_rows_types_by_header_name_and_nulls_empty_strings():
    rows = celestrak_satcat.parse_rows(FIXTURE.read_text())

    assert len(rows) == 5

    active = next(r for r in rows if r["norad_cat_id"] == 900000001)
    assert active["object_name"] == "OEI-TEST-SAT-1"
    assert active["launch_date"] == dt.date(2020, 1, 5)
    assert active["decay_date"] is None  # empty string -> NULL
    assert active["period"] == pytest.approx(95.2)
    assert isinstance(active["norad_cat_id"], int)

    decayed = next(r for r in rows if r["norad_cat_id"] == 900000003)
    assert decayed["decay_date"] == dt.date(2022, 3, 15)
    assert decayed["ops_status_code"] == "D"

    sparse = next(r for r in rows if r["norad_cat_id"] == 900000004)
    assert sparse["owner"] is None
    assert sparse["ops_status_code"] is None
    assert sparse["launch_site"] is None
    assert sparse["rcs"] is None


@pytest.mark.db
@responses.activate
def test_run_lands_rows_into_raw_satcat(clean_db, monkeypatch, tmp_path):
    responses.add(
        responses.GET,
        celestrak_satcat.URL,
        body=FIXTURE.read_text(),
        status=200,
    )
    monkeypatch.setattr(celestrak_satcat, "DATA_DIR", tmp_path)  # avoid touching repo data/
    # Unique endpoint so the real 'satcat_bulk' freshness ledger row on the shared dev DB never
    # skips this pull; cleanup_since removes the run + rows afterwards.
    monkeypatch.setattr(celestrak_satcat, "ENDPOINT", "satcat_bulk_test_lands")

    n = celestrak_satcat.run(clean_db)

    assert n == 5
    with clean_db.cursor() as cur:
        cur.execute(
            "SELECT norad_cat_id, object_name, decay_date, ingest_run_id FROM raw_satcat "
            "WHERE norad_cat_id BETWEEN 900000001 AND 900000005 ORDER BY norad_cat_id"
        )
        rows = cur.fetchall()
    assert [r[0] for r in rows] == [900000001, 900000002, 900000003, 900000004, 900000005]
    assert rows[2][2] == dt.date(2022, 3, 15)
    run_id = rows[0][3]

    with clean_db.cursor() as cur:
        cur.execute("SELECT status, rows_ingested FROM ingest_run WHERE ingest_run_id = %s", (run_id,))
        status, rows_ingested = cur.fetchone()
    assert status == "ok"
    assert rows_ingested == 5


@pytest.mark.db
@responses.activate
def test_run_skips_when_fresh(clean_db, monkeypatch, tmp_path):
    monkeypatch.setattr(celestrak_satcat, "DATA_DIR", tmp_path)
    monkeypatch.setattr(celestrak_satcat, "ENDPOINT", "satcat_bulk_test_fresh")
    responses.add(responses.GET, celestrak_satcat.URL, body=FIXTURE.read_text(), status=200)

    first = celestrak_satcat.run(clean_db)
    assert first == 5
    assert len(responses.calls) == 1

    second = celestrak_satcat.run(clean_db)
    assert second == 0
    assert len(responses.calls) == 1  # no new HTTP call on the fresh re-run


@pytest.mark.db
@responses.activate
def test_run_still_finishes_ok_when_raw_file_save_fails(clean_db, monkeypatch):
    """Finding #8: a raw-file save failure after rows land must NOT orphan the ingest_run (leaving
    status NULL). The run is finished 'ok' before the best-effort save, so the ledger stays
    consistent with the committed rows."""
    monkeypatch.setattr(celestrak_satcat, "ENDPOINT", "satcat_bulk_test_savefail")
    responses.add(responses.GET, celestrak_satcat.URL, body=FIXTURE.read_text(), status=200)

    def _boom(_text):
        raise OSError("disk full")

    monkeypatch.setattr(celestrak_satcat, "_save_raw_file", _boom)

    n = celestrak_satcat.run(clean_db)  # must not raise

    assert n == 5
    with clean_db.cursor() as cur:
        cur.execute(
            "SELECT status, rows_ingested FROM ingest_run "
            "WHERE endpoint = 'satcat_bulk_test_savefail' ORDER BY ingest_run_id DESC LIMIT 1"
        )
        status, rows_ingested = cur.fetchone()
    assert status == "ok"  # not NULL/orphaned
    assert rows_ingested == 5


# ---------------------------------------------------------------------------------------------
# A 200 answer that is not a whole catalog
# ---------------------------------------------------------------------------------------------

HEADER = FIXTURE.read_text().splitlines()[0]
ENDPOINT_GUARDED = "satcat_bulk_test_guard"


def _file(rows: int, header: str = HEADER) -> str:
    """A SATCAT file of `rows` objects with the published columns."""
    lines = [
        f"OEI-TEST-SAT-{i},2020-001A,{900000100 + i},PAYLOAD,+,US,2020-01-05,AFETR,,95.2,53.05,"
        "560,550,10.5,,EA,ORB"
        for i in range(rows)
    ]
    return "\n".join([header, *lines]) + "\n"


ERROR_PAGE = """<!DOCTYPE html>
<html lang="en">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Service unavailable</title>
"""
NOT_A_CATALOG = {
    "cut short after two rows": _file(2),
    # All eight rows are there, so the size says nothing: the last one stops at `,PAYLO`.
    "cut short inside its last row": _file(8)[: _file(8).rindex("AD,+,US")],
    "only the header": HEADER + "\n",
    "an empty body": "",
    "an error page": ERROR_PAGE,
    "a status column that went missing": _file(8, HEADER.replace("OPS_STATUS_CODE", "OPS_STATUS")),
}


@pytest.fixture
def satcat_answers(clean_db, monkeypatch, tmp_path):
    """answers(body) makes `body` the next SATCAT download, a day after the one before it."""
    monkeypatch.setattr(celestrak_satcat, "DATA_DIR", tmp_path)
    monkeypatch.setattr(celestrak_satcat, "ENDPOINT", ENDPOINT_GUARDED)

    def answers(body):
        with clean_db.cursor() as cur:
            cur.execute(
                "UPDATE ingest_run SET finished_at = finished_at - interval '1 day' "
                "WHERE endpoint = %s", (ENDPOINT_GUARDED,)
            )
        clean_db.commit()
        responses.replace(responses.GET, celestrak_satcat.URL, body=body, status=200)

    responses.add(responses.GET, celestrak_satcat.URL, body="", status=200)
    return answers


def _ledger(conn):
    """The newest run of the guarded endpoint, and how many rows it landed."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT r.status, r.rows_ingested, r.notes, "
            "(SELECT count(*) FROM raw_satcat s WHERE s.ingest_run_id = r.ingest_run_id) "
            "FROM ingest_run r WHERE r.endpoint = %s ORDER BY r.ingest_run_id DESC LIMIT 1",
            (ENDPOINT_GUARDED,),
        )
        return cur.fetchone()


@pytest.mark.db
@pytest.mark.parametrize("body", NOT_A_CATALOG.values(), ids=NOT_A_CATALOG.keys())
@responses.activate
def test_an_answer_that_is_not_a_whole_catalog_is_refused(clean_db, satcat_answers, body):
    # Landed, a file like these became the newest good catalog: the claims step closed every claim
    # the missing rows used to make, nothing said so, and the next slot was skipped as fresh.
    satcat_answers(_file(8))
    assert celestrak_satcat.run(clean_db) == 8
    satcat_answers(body)

    with pytest.raises(ValueError):
        celestrak_satcat.run(clean_db)

    status, rows, notes, landed = _ledger(clean_db)
    assert (status, rows, landed) == ("error", 0, 0)
    assert notes
    # The next slot has to ask again rather than call this one fresh.
    assert not runlog.fresh_within(
        clean_db, "celestrak", ENDPOINT_GUARDED, celestrak_satcat.MIN_INTERVAL
    )


@pytest.mark.db
@responses.activate
def test_a_refused_catalog_fails_the_nightly_step(clean_db, satcat_answers, capsys):
    satcat_answers(_file(8))
    assert ingest_all.main(["--source", "satcat"], conn=clean_db) == 0
    satcat_answers(_file(2))

    assert ingest_all.main(["--source", "satcat"], conn=clean_db) == 1

    # What the operator reads in refresh.log after the alert: both counts, and the way past it.
    err = capsys.readouterr().err
    assert "satcat failed: 2 rows, against 8" in err
    assert "--accept-shrink" in err


@pytest.mark.db
@responses.activate
def test_a_catalog_that_really_shrank_can_be_accepted_by_hand(
    clean_db, satcat_answers, monkeypatch
):
    monkeypatch.setattr(runlog, "accept_shrink", False)  # main() sets it; put it back after
    satcat_answers(_file(8))
    celestrak_satcat.run(clean_db)
    satcat_answers(_file(2))

    assert ingest_all.main(["--source", "satcat", "--accept-shrink"], conn=clean_db) == 0
    assert _ledger(clean_db)[0::3] == ("ok", 2)
    # From then on the smaller catalog is the one to compare with, and no flag is needed.
    satcat_answers(_file(2))
    assert ingest_all.main(["--source", "satcat"], conn=clean_db) == 0
