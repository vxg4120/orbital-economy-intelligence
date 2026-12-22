"""Ledger core tests: polite_get's fetch/skip/error contract. Network mocked with `responses`,
DB assertions marked `db`."""

import datetime as dt

import pytest
import requests
import responses

from ingest import runlog
from tests.fixtures.dbutil import cleanup_since, run_id_baseline

URL = "https://example.test/oei-ingest-fixture"


@pytest.fixture
def clean_db(db_conn):
    baseline = run_id_baseline(db_conn)
    yield db_conn
    cleanup_since(db_conn, baseline)


@pytest.fixture(autouse=True)
def slept(monkeypatch):
    """polite_get waits between retries; the tests record the waits instead of sleeping. A
    regression to unbounded retries fails here instead of hanging the suite, since `responses`
    replays the last registered response forever."""
    waits = []

    def record(seconds):
        waits.append(seconds)
        if len(waits) > 10:
            raise AssertionError("polite_get kept retrying")

    monkeypatch.setattr(runlog, "_sleep", record)
    return waits


@pytest.mark.db
@responses.activate
def test_polite_get_on_fresh_endpoint_fetches_and_logs_ok(clean_db):
    responses.add(responses.GET, URL, body="hello world", status=200)

    resp = runlog.polite_get(clean_db, "testsrc", "ep1", URL, dt.timedelta(hours=1))

    assert resp is not None
    assert resp.text == "hello world"
    assert resp.oei_bytes == len(b"hello world")
    assert len(responses.calls) == 1
    assert responses.calls[0].request.headers["User-Agent"] == runlog.USER_AGENT

    # The caller (a loader) finishes the run once it knows the landed row count.
    runlog.finish_run(clean_db, resp.oei_run_id, rows=3, bytes_dl=resp.oei_bytes, status="ok")

    with clean_db.cursor() as cur:
        cur.execute(
            "SELECT status, rows_ingested, bytes_downloaded, source, endpoint "
            "FROM ingest_run WHERE ingest_run_id = %s",
            (resp.oei_run_id,),
        )
        status, rows_ingested, bytes_dl, source, endpoint = cur.fetchone()
    assert status == "ok"
    assert rows_ingested == 3
    assert bytes_dl == len(b"hello world")
    assert source == "testsrc"
    assert endpoint == "ep1"


@pytest.mark.db
@responses.activate
def test_polite_get_skips_fresh_pull_with_zero_http_calls(clean_db):
    responses.add(responses.GET, URL, body="hello world", status=200)

    first = runlog.polite_get(clean_db, "testsrc", "ep2", URL, dt.timedelta(hours=1))
    runlog.finish_run(clean_db, first.oei_run_id, rows=1, bytes_dl=first.oei_bytes, status="ok")
    assert len(responses.calls) == 1

    second = runlog.polite_get(clean_db, "testsrc", "ep2", URL, dt.timedelta(hours=1))

    assert second is None
    assert len(responses.calls) == 1  # no new HTTP call made

    with clean_db.cursor() as cur:
        cur.execute(
            "SELECT status FROM ingest_run WHERE source = %s AND endpoint = %s "
            "ORDER BY ingest_run_id DESC LIMIT 1",
            ("testsrc", "ep2"),
        )
        (status,) = cur.fetchone()
    assert status == "skipped_fresh"


@pytest.mark.db
@responses.activate
def test_polite_get_http_error_logs_error_and_raises(clean_db):
    responses.add(responses.GET, URL, body="server exploded", status=500)

    with pytest.raises(requests.HTTPError):
        runlog.polite_get(clean_db, "testsrc", "ep3", URL, dt.timedelta(hours=1))
    # A server error that persists through every retry is still the night's error.
    assert len(responses.calls) == 1 + len(runlog.RETRY_WAITS_S)

    with clean_db.cursor() as cur:
        cur.execute(
            "SELECT status FROM ingest_run WHERE source = %s AND endpoint = %s "
            "ORDER BY ingest_run_id DESC LIMIT 1",
            ("testsrc", "ep3"),
        )
        (status,) = cur.fetchone()
    assert status == "error"


@pytest.mark.db
def test_fresh_within_false_when_no_prior_run(clean_db):
    assert runlog.fresh_within(clean_db, "testsrc", "never-pulled", dt.timedelta(hours=1)) is False


@pytest.mark.db
def test_fresh_within_ignores_non_ok_runs(clean_db):
    run_id = runlog.start_run(clean_db, "testsrc", "ep4")
    runlog.finish_run(clean_db, run_id, rows=0, bytes_dl=0, status="error")
    assert runlog.fresh_within(clean_db, "testsrc", "ep4", dt.timedelta(hours=1)) is False


@pytest.mark.db
def test_a_daily_feed_pulled_at_yesterdays_slot_is_due_again_today(clean_db):
    # The nightly's two slots are 12 hours apart and fresh_within counts from finished_at, so a
    # full day's interval left yesterday's slot "fresh" by the seconds the download took and the
    # feed refreshed every third slot. The daily interval has to call that pull stale, and a pull
    # from the other slot today fresh.
    run_id = runlog.start_run(clean_db, "testsrc", "ep5")
    runlog.finish_run(clean_db, run_id, rows=1, bytes_dl=1, status="ok")
    with clean_db.cursor() as cur:
        cur.execute(
            "UPDATE ingest_run SET started_at = now() - interval '24 hours', "
            "finished_at = now() - interval '23 hours 59 minutes 30 seconds' "
            "WHERE ingest_run_id = %s",
            (run_id,),
        )
    assert runlog.fresh_within(clean_db, "testsrc", "ep5", runlog.DAILY) is False
    with clean_db.cursor() as cur:
        cur.execute(
            "UPDATE ingest_run SET started_at = now() - interval '12 hours', "
            "finished_at = now() - interval '11 hours 59 minutes' WHERE ingest_run_id = %s",
            (run_id,),
        )
    assert runlog.fresh_within(clean_db, "testsrc", "ep5", runlog.DAILY) is True


def test_every_daily_feed_fits_between_one_nightly_slot_and_a_day():
    from ingest import (
        celestrak_satcat,
        fcc_ssal,
        gcat_loader,
        satnogs_db,
        supgp_crosstags,
        ucs_seed,
    )

    for module in (celestrak_satcat, fcc_ssal, gcat_loader, satnogs_db, supgp_crosstags, ucs_seed):
        assert dt.timedelta(hours=12) < module.MIN_INTERVAL < dt.timedelta(hours=24), module.__name__


def _last_run(conn, endpoint):
    with conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) OVER (), status, notes FROM ingest_run "
            "WHERE source = 'testsrc' AND endpoint = %s ORDER BY ingest_run_id DESC LIMIT 1",
            (endpoint,),
        )
        return cur.fetchone()


@pytest.mark.db
@responses.activate
def test_a_transient_server_error_is_retried_within_the_same_run(clean_db, slept):
    # 2026-11-13 19:11 UTC: CelesTrak answered 500 to gp.php and supplemental/, both pulls
    # failed on their one attempt, the night's element sets were lost and an alert went out.
    # By 19:50 the same URL answered 200.
    responses.add(responses.GET, URL, body="busy", status=500)
    responses.add(responses.GET, URL, body="hello world", status=200)

    resp = runlog.polite_get(clean_db, "testsrc", "ep6", URL, dt.timedelta(hours=1))

    assert resp.text == "hello world"
    assert len(responses.calls) == 2
    assert slept == [runlog.RETRY_WAITS_S[0]]
    assert resp.oei_retries == ["HTTP 500"]
    runlog.finish_run(clean_db, resp.oei_run_id, rows=1, bytes_dl=resp.oei_bytes, status="ok")
    runs, status, _ = _last_run(clean_db, "ep6")
    assert (runs, status) == (1, "ok")  # one ledger row for the pull, not one per attempt


@pytest.mark.db
@responses.activate
def test_a_connection_failure_is_retried(clean_db, slept):
    responses.add(responses.GET, URL, body=requests.ConnectionError("Network is unreachable"))
    responses.add(responses.GET, URL, body="hello world", status=200)

    resp = runlog.polite_get(clean_db, "testsrc", "ep7", URL, dt.timedelta(hours=1))

    assert resp.text == "hello world"
    assert slept == [runlog.RETRY_WAITS_S[0]]
    assert resp.oei_retries == ["ConnectionError"]
    # The connect timeout is short and the read timeout keeps room for the large downloads.
    assert responses.calls[0].request.req_kwargs["timeout"] == (
        runlog.CONNECT_TIMEOUT_S, runlog.TIMEOUT_S
    )


@pytest.mark.db
@responses.activate
def test_a_connection_dropped_partway_through_the_body_is_retried(clean_db, slept):
    # A reset after the headers raises ChunkedEncodingError ("IncompleteRead(10 bytes read, 990
    # more expected)"), which is not a ConnectionError; it is the likeliest failure for the
    # large GP, SATCAT and GCAT downloads.
    responses.add(
        responses.GET, URL, body=requests.exceptions.ChunkedEncodingError("IncompleteRead")
    )
    responses.add(responses.GET, URL, body="hello world", status=200)

    resp = runlog.polite_get(clean_db, "testsrc", "ep10", URL, dt.timedelta(hours=1))

    assert resp.text == "hello world"
    assert resp.oei_retries == ["ChunkedEncodingError"]


@pytest.mark.db
@responses.activate
def test_a_host_that_never_connects_fails_after_the_retries(clean_db, slept):
    for _ in range(3):
        responses.add(responses.GET, URL, body=requests.ConnectTimeout("timed out"))

    with pytest.raises(requests.ConnectTimeout):
        runlog.polite_get(clean_db, "testsrc", "ep11", URL, dt.timedelta(hours=1))

    assert slept == list(runlog.RETRY_WAITS_S)
    runs, status, notes = _last_run(clean_db, "ep11")
    assert (runs, status) == (1, "error")
    assert "after 2 retries (ConnectTimeout, ConnectTimeout)" in notes


@pytest.mark.db
@responses.activate
def test_retries_are_bounded_and_named_in_the_error_row(clean_db, slept):
    for _ in range(5):
        responses.add(responses.GET, URL, body="down", status=503)

    with pytest.raises(requests.HTTPError):
        runlog.polite_get(clean_db, "testsrc", "ep8", URL, dt.timedelta(hours=1))

    assert len(responses.calls) == 1 + len(runlog.RETRY_WAITS_S)
    assert slept == list(runlog.RETRY_WAITS_S)
    runs, status, notes = _last_run(clean_db, "ep8")
    assert (runs, status) == (1, "error")
    assert "503" in notes and "after 2 retries" in notes


@pytest.mark.db
@responses.activate
def test_a_client_error_is_never_retried(clean_db, slept):
    # CelesTrak answers 403 to a client it has blocked for pulling too often (seen twice in the
    # nightly log); asking again would only extend the block. A 4xx is the answer, not a fault.
    responses.add(responses.GET, URL, body="forbidden", status=403)

    with pytest.raises(requests.HTTPError):
        runlog.polite_get(clean_db, "testsrc", "ep9", URL, dt.timedelta(hours=1))

    assert len(responses.calls) == 1
    assert slept == []


def test_the_retry_budget_is_small():
    # Two retries, waits well under the twelve hours between nightly slots, and a connect
    # timeout short enough that a dead host costs minutes, not a quarter of an hour.
    assert len(runlog.RETRY_WAITS_S) == 2
    assert sum(runlog.RETRY_WAITS_S) <= 300
    assert runlog.CONNECT_TIMEOUT_S <= 30
    assert runlog.RETRY_STATUSES == {500, 502, 503, 504}



URL_PART2 = "https://example.test/oei-ingest-fixture-part2"


@pytest.mark.db
@responses.activate
def test_polite_get_parts_fetches_every_part_under_one_run(clean_db):
    # GCAT serves its S catalog as two files since NORAD passed 99999 (satcat.tsv stops at
    # S69999, satcat100k.tsv starts at S100000); the readers take one run as the snapshot.
    responses.add(responses.GET, URL, body="part one", status=200)
    responses.add(responses.GET, URL_PART2, body="part three", status=200)

    parts = runlog.polite_get_parts(
        clean_db, "testsrc", "ep20", [URL, URL_PART2], dt.timedelta(hours=1)
    )

    assert [p.text for p in parts] == ["part one", "part three"]
    assert [p.oei_bytes for p in parts] == [len(b"part one"), len(b"part three")]
    assert len({p.oei_run_id for p in parts}) == 1
    assert [p.oei_retries for p in parts] == [[], []]
    runlog.finish_run(clean_db, parts[0].oei_run_id, rows=2, bytes_dl=18, status="ok")
    runs, status, _ = _last_run(clean_db, "ep20")
    assert (runs, status) == (1, "ok")


@pytest.mark.db
@responses.activate
def test_polite_get_parts_skips_every_part_when_fresh(clean_db):
    responses.add(responses.GET, URL, body="part one", status=200)
    responses.add(responses.GET, URL_PART2, body="part three", status=200)
    first = runlog.polite_get_parts(
        clean_db, "testsrc", "ep21", [URL, URL_PART2], dt.timedelta(hours=1)
    )
    runlog.finish_run(clean_db, first[0].oei_run_id, rows=2, bytes_dl=18, status="ok")

    second = runlog.polite_get_parts(
        clean_db, "testsrc", "ep21", [URL, URL_PART2], dt.timedelta(hours=1)
    )

    assert second is None
    assert len(responses.calls) == 2
    _, status, _ = _last_run(clean_db, "ep21")
    assert status == "skipped_fresh"


@pytest.mark.db
@responses.activate
def test_a_later_part_gets_its_own_retries(clean_db, slept):
    responses.add(responses.GET, URL, body="part one", status=200)
    responses.add(responses.GET, URL_PART2, body="busy", status=500)
    responses.add(responses.GET, URL_PART2, body="part three", status=200)

    parts = runlog.polite_get_parts(
        clean_db, "testsrc", "ep22", [URL, URL_PART2], dt.timedelta(hours=1)
    )

    assert [p.text for p in parts] == ["part one", "part three"]
    assert [p.oei_retries for p in parts] == [[], ["HTTP 500"]]
    assert slept == [runlog.RETRY_WAITS_S[0]]


@pytest.mark.db
@responses.activate
def test_a_failed_part_fails_the_run_and_names_its_url(clean_db, slept):
    responses.add(responses.GET, URL, body="part one", status=200)
    responses.add(responses.GET, URL_PART2, body="gone", status=404)

    with pytest.raises(requests.HTTPError):
        runlog.polite_get_parts(
            clean_db, "testsrc", "ep23", [URL, URL_PART2], dt.timedelta(hours=1)
        )

    assert len(responses.calls) == 2  # a 4xx is never retried
    runs, status, notes = _last_run(clean_db, "ep23")
    assert (runs, status) == (1, "error")
    assert notes.startswith(f"{URL_PART2}: ")
    with clean_db.cursor() as cur:
        cur.execute("SELECT bytes_downloaded FROM ingest_run WHERE endpoint = 'ep23' "
                    "ORDER BY ingest_run_id DESC LIMIT 1")
        assert cur.fetchone()[0] == len("part one")  # the part that did download


def _ok_run(conn, endpoint, rows, source="testsrc"):
    run_id = runlog.start_run(conn, source, endpoint)
    runlog.finish_run(conn, run_id, rows=rows, bytes_dl=1, status="ok")


@pytest.mark.db
def test_a_snapshot_may_be_a_little_smaller_than_the_last_one(clean_db):
    _ok_run(clean_db, "ep30", 100)

    runlog.check_snapshot(clean_db, "testsrc", "ep30", 95)
    with pytest.raises(ValueError, match="94 rows, against 100"):
        runlog.check_snapshot(clean_db, "testsrc", "ep30", 94)


@pytest.mark.db
def test_an_empty_snapshot_is_refused_on_the_first_pull_too(clean_db):
    with pytest.raises(ValueError, match="no rows"):
        runlog.check_snapshot(clean_db, "testsrc", "ep31", 0)
    # With nothing to compare against, any other size is accepted.
    runlog.check_snapshot(clean_db, "testsrc", "ep31", 1)


@pytest.mark.db
def test_a_snapshot_is_compared_with_the_last_good_run_that_had_rows(clean_db):
    # An ok run with 0 rows is what an empty answer left in the ledger before this check, and an
    # error or skipped run says nothing about the size of the catalog.
    _ok_run(clean_db, "ep32", 60)
    _ok_run(clean_db, "ep32", 100)
    _ok_run(clean_db, "ep32", 0)
    for status in ("error", "skipped_fresh"):
        run_id = runlog.start_run(clean_db, "testsrc", "ep32")
        runlog.finish_run(clean_db, run_id, rows=3, bytes_dl=0, status=status)
    _ok_run(clean_db, "ep33", 9000)
    _ok_run(clean_db, "ep32", 9000, source="othersrc")

    with pytest.raises(ValueError, match="80 rows, against 100"):
        runlog.check_snapshot(clean_db, "testsrc", "ep32", 80)
    runlog.check_snapshot(clean_db, "testsrc", "ep32", 100)
