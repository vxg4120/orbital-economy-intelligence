"""Filing document harvest: number reconstruction, widget-tree extraction, API surface.

The harvest rides two undocumented-but-public interfaces (the ICFS portal's anonymous page
API and the api-prod.fcc.gov attachment gateway), so the tests pin OUR side of the contract:
the dashed-number reconstruction that selects which filing gets harvested (a silent mangle
here harvests the wrong filing's documents), and the field-keyed tree walk that must survive
ServiceNow reshuffling its widget layout.
"""

import itertools
import sys
import warnings

import pytest

from ingest import icfs_documents, runlog
from ingest.icfs_documents import dashed_file_number, extract_documents
from scripts import fetch_filing_documents
from tests.fixtures.dbutil import cleanup_since, run_id_baseline


def _client():
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient
    from api.main import app

    return TestClient(app)


def test_dashed_reconstruction_is_a_fixed_slice():
    assert dashed_file_number("SATMOD2025061100144") == "SAT-MOD-20250611-00144"
    assert dashed_file_number("SATLOA2025061800152") == "SAT-LOA-20250618-00152"
    # The slash-bearing type codes are 3 characters like every other: T/C, A/O.
    assert dashed_file_number("SATT/C2024010100001") == "SAT-T/C-20240101-00001"
    assert dashed_file_number("SATA/O2023123199999") == "SAT-A/O-20231231-99999"
    assert dashed_file_number(" satmod2025061100144 ") == "SAT-MOD-20250611-00144"


def test_dashed_reconstruction_refuses_unexpected_shapes():
    for bad in ("SATMOD202506110014", "SESMOD2025061100144", "SATMOD20250611001445", ""):
        with pytest.raises(ValueError):
            dashed_file_number(bad)


def test_extract_documents_walks_both_observed_node_shapes():
    """The attachment node appears both as actions{attachment_name,url} directly and as
    actions.links[{attachment_name,url}]; the date lives on the enclosing row as
    sys_created_on{display_value}. Field-keyed walking must find all, dedup on the download
    id, and strip query strings."""
    page = {"result": {"containers": [{"rows": [{"widgets": [{"data": {"all_data": [
        {
            "sys_created_on": {"display_value": "2025-06-25", "value": "2025-06-25"},
            "actions": {
                "display_value": "Download",
                "attachment_name": "Narrative.pdf",
                "url": "https://api-prod.fcc.gov/icfs-attachment/exp/api/v1/aaaa1111?x=1",
            },
        },
        {
            "sys_created_on": {"display_value": "2025-06-26"},
            "actions": {
                "isLink": True,
                "links": [
                    {"attachment_name": "Technical Attachment.pdf",
                     "url": "https://api-prod.fcc.gov/icfs-attachment/exp/api/v1/bbbb2222"},
                    # duplicate of the first doc under a second widget: dedup on sys_id
                    {"attachment_name": "Narrative.pdf",
                     "url": "https://api-prod.fcc.gov/icfs-attachment/exp/api/v1/aaaa1111"},
                ],
            },
        },
        {"actions": {"display_value": "HTML", "url": "/ibfs?id=schedule_s&sys_id=zz"}},
    ]}}]}]}]}}
    docs = {d["sys_id"]: d for d in extract_documents(page)}
    assert set(docs) == {"aaaa1111", "bbbb2222"}
    assert docs["aaaa1111"]["doc_name"] == "Narrative.pdf"
    assert docs["aaaa1111"]["doc_date"] == "2025-06-25"
    assert "?" not in docs["aaaa1111"]["download_url"]
    assert docs["bbbb2222"]["doc_date"] == "2025-06-26"


def test_extract_documents_empty_tree_yields_nothing():
    assert extract_documents({"result": {"containers": []}}) == []


def _stub_db_client():
    """A TestClient whose get_db yields a cursor that answers nothing.

    Routing is what these tests pin, so the handlers only need a cursor that does not raise.
    Keeping them database-free means the slash contract is guarded in CI, where the db-marked
    tests below are skipped."""
    from api.deps import get_db
    from api.main import app

    class _Row(dict):
        def __missing__(self, key):
            return 0

    class _Cursor:
        def __enter__(self):
            return self

        def __exit__(self, *exc):
            return False

        def execute(self, query, params=None):
            pass

        def fetchall(self):
            return []

        def fetchone(self):
            return _Row()

    class _Conn:
        def cursor(self):
            return _Cursor()

    client = _client()
    app.dependency_overrides[get_db] = _Conn
    try:
        yield client
    finally:
        app.dependency_overrides.pop(get_db, None)


def test_slash_bearing_file_numbers_and_callsigns_are_addressable():
    """T/C, A/O and L/A filings carry a literal slash, and so do some callsigns.

    uvicorn percent-decodes the path before Starlette matches it, so %2F cannot rescue a route
    whose converter is the default [^/]+: these were 404 on every form until the routes took
    the ':path' converter. 92 of the 2,726 file numbers reachable from the pending dockets are
    slash-bearing, 23 of them pending."""
    for client in _stub_db_client():
        for path, key, want in (
            ("/api/filings/SATT%2FC2025052000121/documents", "file_number", "SATT/C2025052000121"),
            ("/api/filings/SATT/C2025052000121/documents", "file_number", "SATT/C2025052000121"),
            ("/api/filings/SATT%2FC2025052000121/spec", "file_number", "SATT/C2025052000121"),
            ("/api/filings/docket/S2981%2F3070", "callsign", "S2981/3070"),
        ):
            response = client.get(path)
            assert response.status_code == 200, path
            assert response.json()[key] == want, path


def test_path_converter_does_not_shadow_the_sibling_routes():
    """The parameterized routes are declared before /methodology and /docket in the module, so
    a greedy converter could swallow them. It cannot: ':path' still requires the literal
    /documents or /spec suffix."""
    for client in _stub_db_client():
        for path in ("/api/filings/pending", "/api/filings/methodology", "/api/filings/docket/S3069"):
            assert client.get(path).status_code == 200, path


def test_path_converter_stays_shut_on_multi_segment_paths():
    """':path' alone would answer 200 for /api/filings/a/b/c/documents with a garbage file
    number. The one-slash pattern is what keeps a mistyped /api/* path an error, and an
    unharvested-but-well-formed number its documented empty inventory."""
    for client in _stub_db_client():
        assert client.get("/api/filings/a/b/c/documents").status_code == 422
        assert client.get("/api/filings//documents").status_code == 422
        assert client.get("/api/filings/docket/a/b/c").status_code == 422
        unharvested = client.get("/api/filings/SAT-LOA-1234/documents")
        assert unharvested.status_code == 200
        assert unharvested.json()["file_number"] == "SAT-LOA-1234"


@pytest.mark.db
def test_harvested_inventory_and_documents_endpoint_agree(db_conn):
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT file_number, count(*) FROM fcc_filing_document "
            "GROUP BY 1 ORDER BY count(*) DESC LIMIT 1"
        )
        row = cur.fetchone()
    if row is None:
        pytest.skip("no harvested documents in this database")
    fn, n = row
    client = _client()
    d = client.get(f"/api/filings/{fn}/documents").json()
    assert len(d["documents"]) == n
    assert all(doc["download_url"].startswith("https://api-prod.fcc.gov/icfs-attachment/")
               for doc in d["documents"])
    # Unharvested filings answer with an empty inventory, never a 404.
    r = client.get("/api/filings/SATLOA1999010100001/documents")
    assert r.status_code == 200 and r.json()["documents"] == []


@pytest.mark.db
@pytest.mark.graph
def test_pending_rows_carry_document_counts_and_cohort_slug(db_conn):
    client = _client()
    r = client.get("/api/filings/pending?applicant_slug=spx&limit=50").json()
    assert r["total"] > 0
    row = r["rows"][0]
    assert {"documents_n", "applicant_slug", "note_summary"} <= set(row)
    assert all(x["applicant_slug"] == "spx" for x in r["rows"])
    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM fcc_filing_document")
        harvested = cur.fetchone()[0]
    if harvested:
        assert any(x["documents_n"] > 0 for x in r["rows"]), \
            "harvest ran but no spx filing shows documents"


@pytest.mark.db
def test_curated_notes_surface_on_their_filings(db_conn):
    with db_conn.cursor() as cur:
        cur.execute("SELECT file_number, summary FROM fcc_filing_note LIMIT 1")
        row = cur.fetchone()
    if row is None:
        pytest.skip("no curated filing notes loaded in this database")
    fn, summary = row
    client = _client()
    d = client.get(f"/api/filings/{fn}/documents").json()
    assert d["analyst_note"] is not None and d["analyst_note"]["summary"] == summary


# ---------------------------------------------------------------------------------------------
# What a harvest writes to the ledger: the nightly's weekly gate and its alert both read it
# ---------------------------------------------------------------------------------------------


@pytest.fixture
def harvest(db_conn, monkeypatch):
    """harvest(portal, *argv) runs the script with `portal` as the FCC's answers: per filing, how
    many documents it holds, or None when the request fails. Returns the exit code and the
    ledger rows the run wrote."""
    baseline = run_id_baseline(db_conn)
    monkeypatch.setattr(icfs_documents.time, "sleep", lambda _s: None)
    # The curated notes are replaced on every run; leave whatever this database holds alone.
    monkeypatch.setattr(fetch_filing_documents, "load_notes", lambda _conn: 0)

    def run(portal, *argv):
        def fetch(_session, file_number):
            if portal[file_number] is None:
                raise RuntimeError("HTTP Error 503")
            return [
                {"sys_id": f"oeitest{file_number}{i}", "doc_name": "Narrative.pdf",
                 "doc_date": None, "download_url": "https://example.test/oeitest"}
                for i in range(portal[file_number])
            ]

        rows = ", ".join(f"('{file_number}')" for file_number in portal)
        monkeypatch.setattr(fetch_filing_documents, "_LINKED_SQL",
                            f"SELECT file_number FROM (VALUES {rows}) AS v (file_number)")
        monkeypatch.setattr(icfs_documents, "fetch_documents", fetch)
        monkeypatch.setattr(sys, "argv", ["fetch_filing_documents.py", *argv])
        code = fetch_filing_documents.main()
        with db_conn.cursor() as cur:
            cur.execute("SELECT endpoint, status, rows_ingested, notes FROM ingest_run "
                        "WHERE ingest_run_id > %s ORDER BY ingest_run_id", (baseline,))
            return code, cur.fetchall()

    yield run
    with db_conn.cursor() as cur:
        cur.execute("DELETE FROM fcc_filing_document WHERE sys_id LIKE 'oeitest%'")
    cleanup_since(db_conn, baseline)


def _portal(*documents):
    return {f"SATMOD20250611{90001 + i}": n for i, n in enumerate(documents)}


@pytest.mark.db
@pytest.mark.parametrize("portal, landed, why", [
    (_portal(None, None, None), 0, "3 of 3 filings failed"),
    (_portal(4, None, None), 4, "2 of 3 filings failed"),
    (_portal(0, 0, 0), 0, "no documents across 3 filings"),
], ids=["every request fails", "most requests fail", "the portal answers with nothing"])
def test_a_harvest_that_failed_is_an_error_not_a_weekly_success(
    harvest, capsys, portal, landed, why
):
    # Recorded ok with exit 0, a week with the portal down sent no alert, held the next harvest
    # back six days, and dated the methodology's "harvest" line with the day it failed.
    code, runs = harvest(portal)

    assert code == 1
    [(endpoint, status, rows, notes)] = runs
    assert (endpoint, status, rows) == ("icfs_documents", "error", landed)
    assert notes.startswith(why)
    assert why in capsys.readouterr().err


@pytest.mark.db
def test_a_harvest_with_a_few_failures_still_counts(harvest):
    code, runs = harvest(_portal(2, 1, None, None))

    assert code == 0
    [(endpoint, status, rows, _)] = runs
    assert (endpoint, status, rows) == ("icfs_documents", "ok", 3)


@pytest.mark.db
@pytest.mark.parametrize("argv", [
    ("--file-number", "SATMOD2025061190001"),
    ("--limit", "1"),
], ids=["one filing", "a capped run"])
def test_a_scoped_harvest_leaves_the_weekly_one_due(harvest, argv):
    # One filing fetched by hand used to be recorded as the full harvest, so the nightly skipped
    # every other filing for six days. A filing with no attachments is not a failure either.
    code, runs = harvest(_portal(0, 5, 5), *argv)

    assert code == 0
    assert [(r[0], r[1]) for r in runs] == [("icfs_documents_partial", "ok")]


@pytest.mark.db
def test_a_scoped_harvest_that_fails_says_so(harvest):
    code, runs = harvest(_portal(None, 5), "--file-number", "SATMOD2025061190001")

    assert code == 1
    assert [(r[0], r[1]) for r in runs] == [("icfs_documents_partial", "error")]


@pytest.mark.db
def test_a_harvest_with_no_filing_to_ask_about_is_not_a_failure(harvest, monkeypatch):
    monkeypatch.setattr(fetch_filing_documents, "_ALL_SQL",
                        "SELECT file_number FROM v_fcc_pending_applications WHERE false")
    code, runs = harvest(_portal(1), "--all")

    assert code == 0
    assert [(r[0], r[1]) for r in runs] == [("icfs_documents", "ok")]


@pytest.mark.db
@pytest.mark.parametrize("seconds, why", [
    (90, "the portal hung, 7 filings failed and 5 of 12 were not asked about"),
    (1, "12 of 12 filings failed"),
], ids=["hangs", "refuses at once"])
def test_a_portal_that_hangs_is_given_up_on(harvest, monkeypatch, seconds, why):
    # At 90 seconds a filing, a hanging portal held the nightly, and the ExoDossier refresh behind
    # it, for three and a half hours. One that refuses at once is still asked about every filing.
    monkeypatch.setattr(runlog, "clock", itertools.count(step=seconds).__next__)

    code, [(endpoint, status, _, notes)] = harvest(_portal(*[None] * 12))

    assert (code, endpoint, status) == (1, "icfs_documents", "error")
    assert notes.startswith(why)
