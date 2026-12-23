"""The nights the graph build keeps (api/nights.py): GET /api/nights, /changes.xml and the heads of
/changes (docs/specs/nightly-changes.md).

The nights are recorded as in tests/test_api_changes.py, into temporary tables that shadow the real
ones. What is written from a kept night (the feed, the heads) is tested without a database.
"""

import datetime as dt
import json
import pathlib
import warnings
from xml.etree import ElementTree as ET

import psycopg
import pytest
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api import cache, entity_head, nights_head, seo
from api import nights as kept_nights
from api.deps import get_db, optional_db
from api.main import app
from api.routers import nights as router
from scripts import build_graph
from tests.test_api_changes import DAY, EVENING, nights, two_evenings  # noqa: F401 (fixtures)

ROUTES = seo.load_routes()
ORIGIN = ROUTES.origin
ATOM = "{http://www.w3.org/2005/Atom}"
HALF_A_DAY = dt.timedelta(hours=12)
FIXTURES = pathlib.Path(__file__).resolve().parent.parent / "web" / "src" / "api" / "fixtures"


# ---- keeping them --------------------------------------------------------------------------------


@pytest.fixture
def kept(nights):  # noqa: F811
    nights.conn.execute("CREATE TEMP TABLE catalog_night (LIKE public.catalog_night INCLUDING ALL) "
                        "ON COMMIT DROP")
    return nights


def _kept(conn):
    """{day: (new objects, new names, changes of status, down)} of the nights that were kept."""
    return {r["as_of"]: tuple(r[g] for g in ("cataloged", "renamed", "status", "reentered"))
            for r in kept_nights.list_nights(conn)["rows"]}


@pytest.mark.db
@pytest.mark.parametrize("before", ["no night before", "one before"])
def test_a_night_is_kept_with_all_its_rows(kept, before):
    kept.satellite(1, "OLD 1")
    kept.read("satcat", EVENING - DAY, {(1, "name"): "OLD 1"})
    if before == "one before":
        kept_nights.keep(kept.conn)
    for n in range(100, 131):
        kept.satellite(n, f"NEW {n}", cospar_id=f"2026-{n}A")
    kept.read("satcat", EVENING, {(n, "name"): f"NEW {n}" for n in range(100, 131)})
    kept_nights.keep(kept.conn)

    night, changes = kept.conn.execute(
        "SELECT as_of, changes FROM catalog_night ORDER BY as_of DESC").fetchone()
    assert night.isoformat() == changes["as_of"] == "2026-12-21"
    shown = kept.payload()
    assert (changes["cataloged"]["total"], len(changes["cataloged"]["rows"])) == (31, 31)
    assert changes["cataloged"]["rows"][:10] == shown["cataloged"]["rows"]
    # and otherwise it is what the Overview was given
    changes["cataloged"]["rows"] = changes["cataloged"]["rows"][:10]
    assert changes == shown


@pytest.mark.db
def test_nothing_is_kept_before_the_first_read(kept):
    assert kept_nights.keep(kept.conn)["as_of"] is None
    assert _kept(kept.conn) == {}


@pytest.mark.db
def test_every_read_is_told_once(kept, two_evenings):  # noqa: F811
    """GCAT and the decays are read in the evening and SATCAT, from then on, in the morning. The
    Overview still shows in the morning what came the evening before. The night does not."""
    conn = two_evenings.conn
    kept_nights.keep(conn)
    assert _kept(conn) == {"2026-12-21": (1, 1, 1, 2)}

    two_evenings.read("satcat", EVENING + HALF_A_DAY, {(1, "status"): "-"})
    shown = two_evenings.payload()
    assert [shown[g]["total"] for g in ("renamed", "status", "reentered")] == [1, 1, 2]
    night = kept_nights.keep(conn)
    assert _kept(conn) == {"2026-12-22": (0, 0, 1, 0), "2026-12-21": (1, 1, 1, 2)}
    assert [f["left_out"] for f in night["feeds"]] == [None, "other_night", "other_night"]

    # the evening adds what GCAT has now, and what the morning brought is still told
    two_evenings.shows(1, canonical_name="Starlink Block 1")
    two_evenings.read("gcat", EVENING + DAY, {("S1", "name"): "Starlink Block 1"})
    two_evenings.read("spacetrack_decay", EVENING + DAY)
    night = kept_nights.keep(conn)
    assert _kept(conn) == {"2026-12-22": (0, 1, 1, 0), "2026-12-21": (1, 1, 1, 2)}
    assert [f["left_out"] for f in night["feeds"]] == [None, None, None]

    # and the next morning has no more than its own read
    two_evenings.read("satcat", EVENING + DAY + HALF_A_DAY, {(1, "status"): "+"})
    kept_nights.keep(conn)
    assert _kept(conn) == {"2026-12-23": (0, 0, 1, 0), "2026-12-22": (0, 1, 1, 0),
                           "2026-12-21": (1, 1, 1, 2)}


@pytest.mark.db
def test_what_a_reload_brought_is_no_news_the_night_after(kept, two_evenings, monkeypatch):  # noqa: F811
    monkeypatch.setattr("api.routers.changes.BULK_CLAIMS", 4)
    names = {(f"S{n}", "name"): f"Starlink Block {n}" for n in (1, 3, 4)}
    two_evenings.read("gcat", EVENING + DAY, {
        **names, ("S1", "status"): "OX", ("S3", "status"): "OX"})
    for n in (1, 3, 4):
        two_evenings.shows(n, canonical_name=f"Starlink Block {n}")
    kept_nights.keep(two_evenings.conn)
    two_evenings.read("satcat", EVENING + DAY + HALF_A_DAY, {(1, "status"): "-"})
    kept_nights.keep(two_evenings.conn)
    assert _kept(two_evenings.conn) == {"2026-12-23": (0, 0, 1, 0), "2026-12-22": (0, 0, 0, 0)}


@pytest.mark.db
def test_a_night_is_told_again_only_when_something_changed(kept, two_evenings):  # noqa: F811
    """The second slot of a day, and a build by hand, bring the same night once more."""
    conn = two_evenings.conn
    kept_nights.keep(conn)
    before = dt.datetime(2026, 12, 21, 20, 0, tzinfo=dt.UTC)
    conn.execute("UPDATE catalog_night SET told_at = %s", (before,))
    told_at = "SELECT told_at FROM catalog_night"

    kept_nights.keep(conn)
    assert conn.execute(told_at).fetchall() == [(before,)]
    two_evenings.shows(2, canonical_name="Hulianwang Digui 2")
    kept_nights.keep(conn)
    ((after,),) = conn.execute(told_at).fetchall()
    assert after > before


@pytest.mark.db
def test_a_day_without_a_read_is_told_with_the_next(kept, two_evenings):  # noqa: F811
    kept_nights.keep(two_evenings.conn)
    two_evenings.read("satcat", EVENING + 3 * DAY, {(1, "status"): "-"})
    kept_nights.keep(two_evenings.conn)
    newest, first = kept_nights.list_nights(two_evenings.conn)["rows"]
    assert (newest["as_of"], newest["since"]) == ("2026-12-24", "2026-12-21")
    assert kept_nights.news(newest) == "1 change of status since December 21"
    assert first["since"] is None


@pytest.mark.db
def test_the_build_says_what_it_kept(kept, two_evenings):  # noqa: F811
    assert build_graph._keep_night(two_evenings.conn) == (
        "night kept:              2026-12-21, 1 new object, 1 new name, 1 change of status and "
        "word of 2 objects that came down or broke up")
    two_evenings.read("satcat", EVENING + DAY)
    assert build_graph._keep_night(two_evenings.conn) == (
        "night kept:              2026-12-22, nothing changed")


@pytest.mark.db
def test_a_night_that_cannot_be_kept_costs_a_line_and_not_the_build(db_conn, monkeypatch, capsys):
    """The graph is committed before the night is kept, and the build ends well all the same."""
    order = []

    class Conn:
        def __getattr__(self, name):
            return getattr(db_conn, name)

        def commit(self):
            order.append("committed")

        def close(self):
            order.append("closed")

    def broken(conn):
        order.append("kept")
        conn.execute("SELECT * FROM no_such_table")

    monkeypatch.setattr(build_graph, "get_conn", Conn)
    monkeypatch.setattr(build_graph, "run_pipeline", lambda conn: {})
    monkeypatch.setattr(build_graph, "_print_summary", lambda summary: None)
    monkeypatch.setattr(kept_nights, "keep", broken)
    build_graph.main()
    assert order == ["committed", "kept", "closed"]
    (line,) = capsys.readouterr().out.splitlines()
    assert line.startswith("!! night kept:              none (UndefinedTable(")
    # and the connection goes on working
    assert db_conn.execute("SELECT 1").fetchone() == (1,)


@pytest.mark.db
def test_the_build_says_so_when_there_is_no_night_yet(kept):
    assert build_graph._keep_night(kept.conn).endswith("none, no catalog has been read yet")


# ---- GET /api/nights -----------------------------------------------------------------------------


@pytest.fixture
def client(kept, two_evenings):  # noqa: F811
    """Three nights: the evening of December 21, a quiet one, and one after a day without a read."""
    conn = two_evenings.conn
    kept_nights.keep(conn)
    two_evenings.read("satcat", EVENING + DAY)
    kept_nights.keep(conn)
    two_evenings.read("satcat", EVENING + 3 * DAY, {(1, "status"): "-"})
    kept_nights.keep(conn)
    conn.row_factory = dict_row
    for of in (get_db, optional_db):
        app.dependency_overrides[of] = lambda: conn
    yield TestClient(app)
    for of in (get_db, optional_db):
        app.dependency_overrides.pop(of, None)


@pytest.mark.db
def test_the_list_has_the_nights_in_numbers(client):
    def night(as_of, since, *n):
        return dict(zip(("as_of", "since", "cataloged", "renamed", "status", "reentered"),
                        (as_of, since, *n), strict=True))

    rows = [night("2026-12-24", "2026-12-22", 0, 0, 1, 0), night("2026-12-22", None, 0, 0, 0, 0),
            night("2026-12-21", None, 1, 1, 1, 2)]
    assert client.get("/api/nights").json() == {"total": 3, "rows": rows}
    assert client.get("/api/nights?limit=1&offset=1").json() == {"total": 3, "rows": rows[1:2]}
    assert client.get("/api/nights?offset=3").json() == {"total": 3, "rows": []}
    for wrong in ("limit=0", "limit=101", "offset=-1"):
        assert client.get(f"/api/nights?{wrong}").status_code == 422


@pytest.mark.db
def test_a_night_has_its_rows_and_its_neighbours(client):
    night = client.get("/api/nights/2026-12-22").json()
    assert (night["as_of"], night["earlier"], night["later"]) == (
        "2026-12-22", "2026-12-21", "2026-12-24")
    first = client.get("/api/nights/2026-12-21").json()
    assert (first["earlier"], first["later"]) == (None, "2026-12-22")
    last = client.get("/api/nights/2026-12-24").json()
    assert (last["earlier"], last["later"]) == ("2026-12-22", None)
    assert [r["name"] for r in first["reentered"]["rows"]] == ["Starlink 4", "Kosmos 8"]
    assert dt.datetime.fromisoformat(first["told_at"]).tzinfo


@pytest.mark.db
@pytest.mark.parametrize(("day", "status"), [
    ("2026-12-23", 404), ("2020-01-01", 404), ("yesterday", 422), ("2026-12-32", 422)])
def test_a_day_without_a_night_is_not_found(client, day, status):
    assert client.get(f"/api/nights/{day}").status_code == status


@pytest.mark.db
def test_the_feed_and_the_pages_are_written_from_the_same_nights(client, monkeypatch):
    entries = ET.fromstring(client.get("/changes.xml").content).findall(f"{ATOM}entry")
    # the quiet one has none
    assert [e.findtext(f"{ATOM}title") for e in entries] == [
        "December 24, 2026: 1 change of status since December 22",
        "December 21, 2026: 1 new object, 1 new name, 1 change of status and word of 2 objects that "
        "came down or broke up"]

    conn = app.dependency_overrides[get_db]()
    monkeypatch.setattr(conn, "close", lambda: None)

    def head(**params):
        return entity_head.lookup("/changes/:night?", params, ORIGIN, ROUTES.site_name,
                                  connect=lambda: conn)

    assert '<a href="/changes/2026-12-22">December 22, 2026</a>: nothing listed' in head().body
    night = head(night="2026-12-21")
    assert night.title == f"What changed on December 21, 2026 · {ROUTES.site_name}"
    assert '<a href="/resolver/8">Kosmos 8</a>: 2026-280J, December 19</li>' in night.body
    assert '<a href="/changes/2026-12-22">December 22, 2026</a>' in night.body
    assert head(night="2026-12-23") is seo.NOT_FOUND


# ---- the feed ------------------------------------------------------------------------------------


def _night(as_of="2026-10-16", **groups):
    """The evening of the web app's example data, or a quiet one with the groups given."""
    night = json.loads((FIXTURES / "changes.json").read_text())
    if groups:
        for group in ("cataloged", "renamed", "status", "reentered"):
            rows = groups.get(group, [])
            night[group] = {"total": len(rows), "payloads": len(rows), "rows": rows}
    for feed in night["feeds"]:
        feed.update(as_of=as_of, since=(dt.date.fromisoformat(as_of) - DAY).isoformat())
    return night | {"as_of": as_of}


def _object(**row):
    return {"satellite_id": 7, "name": "Starlink 7", "cospar_id": "2026-280B",
            "object_type": "PAYLOAD", **row}


def _feed(*nights, routes=ROUTES):  # noqa: F811
    at = dt.datetime(2026, 10, 16, 21, 30, 5, tzinfo=dt.timezone(dt.timedelta(hours=2)))
    feed = ET.fromstring(kept_nights.render_feed(
        [{"changes": night, "told_at": at - n * DAY} for n, night in enumerate(nights)], routes))
    return feed, feed.findall(f"{ATOM}entry")


def _lines(entry):
    """The headings, rows and sentences of an entry, without their markup."""
    content = ET.fromstring(f"<div>{entry.findtext(f"{ATOM}content")}</div>")
    return ["".join(e.itertext()) for e in content.iter() if e.tag in ("h3", "li", "p")]


def _links(element):
    return {e.get("rel"): e.get("href") for e in element.findall(f"{ATOM}link")}


def test_an_entry_goes_by_its_day_and_leads_to_it():
    feed, (newest, before) = _feed(_night(), _night("2026-10-15"))
    assert feed.findtext(f"{ATOM}title") == f"What changed, night by night · {ROUTES.site_name}"
    assert feed.findtext(f"{ATOM}updated") == newest.findtext(f"{ATOM}updated")
    assert feed.findtext(f"{ATOM}author/{ATOM}name") == ROUTES.site_name
    assert _links(feed) == {"self": f"{ORIGIN}/changes.xml", "alternate": f"{ORIGIN}/changes"}
    assert newest.findtext(f"{ATOM}id") == "tag:vibcreates.com,2026:orbital/changes/2026-10-16"
    assert newest.findtext(f"{ATOM}updated") == "2026-10-16T19:30:05Z"  # told at 21:30 in UTC+2
    assert _links(newest) == {"alternate": f"{ORIGIN}/changes/2026-10-16"}
    assert before.findtext(f"{ATOM}updated") == "2026-10-15T19:30:05Z"


def test_an_entry_says_what_the_page_says():
    _, (entry,) = _feed(_night())
    assert entry.findtext(f"{ATOM}title") == (
        "October 16, 2026: 38 new objects, 3 new names, 3 changes of status and word of 4 objects "
        "that came down or broke up")
    lines = _lines(entry)
    assert [line for line in lines if ": " in line and "20" not in line] == [
        "Newly cataloged: 10 of 38", "Renamed: 3", "Status changed: 3", "Came down or broke up: 4"]
    assert "STARLINK-38435: 2026-232A, launched October 13" in lines
    assert "NEONSAT-02: 2026-229A, was OBJECT A" in lines
    assert "Starlink V1.0-L1-2: 2019-074B, now inactive, was active" in lines
    assert "STARLINK-40083: 2026-225A, now active, no status before" in lines
    assert "Falcon 9 Stage 2: 2026-224B, rocket body, October 15" in lines
    content = entry.find(f"{ATOM}content")
    assert content.get("type") == "html" and f'<a href="{ORIGIN}/resolver/' in content.text


def test_a_night_is_compared_with_the_newest_read_before_it():
    night = _night()
    satcat, gcat, decays = night["feeds"]
    satcat["since"], gcat["since"], decays["since"] = "2026-10-12", "2026-10-13", None
    assert kept_nights.in_numbers(night)["since"] == "2026-10-13"
    gcat["left_out"] = "bulk"  # what is not told does not date the rest
    assert kept_nights.in_numbers(night)["since"] == "2026-10-12"
    satcat["left_out"] = "other_night"
    assert kept_nights.in_numbers(night)["since"] is None


def test_the_news_in_numbers():
    def news(cataloged=0, renamed=0, status=0, reentered=0, since=None):
        return kept_nights.news({"as_of": "2027-01-02", "since": since, "cataloged": cataloged,
                                 "renamed": renamed, "status": status, "reentered": reentered})

    assert news() is None
    assert news(cataloged=1204) == "1,204 new objects"
    assert news(1, 1, 1, 1) == ("1 new object, 1 new name, 1 change of status and word of 1 object "
                                "that came down or broke up")
    assert news(renamed=2, since="2026-12-30") == "2 new names since December 30, 2026"


def test_a_move_of_the_site_moves_the_links_and_not_the_ids():
    moved = seo.Routes("https://orbitcensus.org", ROUTES.site_name, ROUTES.routes, ROUTES.not_found)
    (was,), (now,) = _feed(_night())[1], _feed(_night(), routes=moved)[1]
    assert was.findtext(f"{ATOM}id") == now.findtext(f"{ATOM}id")
    assert _links(now)["alternate"] == "https://orbitcensus.org/changes/2026-10-16"
    assert ORIGIN not in ET.tostring(now, encoding="unicode")


def test_the_year_is_given_where_it_is_another():
    old = _object(name="SL-4 R/B", object_type="ROCKET_BODY", launched="1978-11-03")
    _, (entry,) = _feed(_night(cataloged=[old, _object(launched=None, cospar_id=None)]))
    assert _lines(entry)[1:] == ["SL-4 R/B: 2026-280B, rocket body, launched November 3, 1978",
                                 "Starlink 7: "]


@pytest.mark.parametrize(("date", "known", "text"), [
    ("2026-10-01", "day", "October 1"), ("2025-12-30", "day", "December 30, 2025"),
    ("2026-10-01", "month", "October 2026"), ("2026-01-01", "year", "2026")])
def test_what_came_down_is_dated_as_exactly_as_it_is_known(date, known, text):
    _, (entry,) = _feed(_night(reentered=[_object(date=date, decay_precision=known)]))
    assert _lines(entry)[1] == f"Starlink 7: 2026-280B, {text}"


def test_a_name_cannot_break_the_page_it_is_written_into():
    _, (entry,) = _feed(_night(renamed=[_object(name="<b>A & B</b>", was='"C" <D>')]))
    assert _lines(entry)[1] == '<b>A & B</b>: 2026-280B, was "C" <D>'
    assert "<b>" not in entry.findtext(f"{ATOM}content")


def test_a_night_without_news_has_no_entry_and_a_catalog_left_out_is_named():
    quiet = _night(cataloged=[])
    assert _feed(quiet)[1] == []
    night = _night(cataloged=[_object(launched="2026-10-14")])
    night["feeds"][1].update(left_out="bulk", opened=144052)
    night["feeds"][2].update(left_out="other_night", as_of="2026-10-13")
    _, (entry,) = _feed(night)
    assert _lines(entry)[2:] == [
        "GCAT changed 144,052 values at once. That is a reload rather than news, so none of it is "
        "listed.",
        "The last read of Space-Track's decay messages was on October 13, so nothing from it is "
        "listed."]


def test_a_feed_without_a_night_is_a_feed():
    feed, entries = _feed()
    assert entries == [] and feed.findtext(f"{ATOM}updated").endswith("T00:00:00Z")


def test_the_feed_lists_ten_of_a_group():
    class Stub:
        def cursor(self, **_):
            return self

        def __enter__(self):
            return self

        def __exit__(self, *_):
            pass

        def execute(self, sql, args):
            assert args == (kept_nights.FEED_NIGHTS,)
            return self

        def fetchall(self):
            rows = [_object(launched="2026-10-14", satellite_id=n) for n in range(25)]
            return [{"changes": _night(cataloged=rows), "told_at": EVENING}]

    _, (entry,) = _feed(kept_nights.last_nights(Stub())[0]["changes"])
    assert len(_lines(entry)) == 11 and _lines(entry)[0] == "Newly cataloged: 10 of 25"


# ---- GET /changes.xml ----------------------------------------------------------------------------


@pytest.fixture
def written(monkeypatch):
    """The warm cache with one night in it, as it is while the site runs, and no database."""
    text = kept_nights.render_feed([{"changes": _night(), "told_at": EVENING}], ROUTES)
    value = router.Written(text, "0123456789abcdef", [kept_nights.in_numbers(_night())])
    monkeypatch.setattr(cache, "_enabled", True)
    monkeypatch.setattr(router.written, "_value", value)
    monkeypatch.setattr(router.written, "_has_value", True)
    return value


def test_a_reader_that_has_the_file_is_told_so_in_a_line(written):
    client = TestClient(app)
    first = client.get("/changes.xml")
    assert (first.status_code, first.content) == (200, written.feed)
    assert first.headers["content-type"] == "application/atom+xml"
    assert first.headers["cache-control"] == "public, max-age=1800"
    etag = first.headers["etag"]
    for known in (etag, f"W/{etag}", etag.replace('"', "") + '-gzip"', f'"other", {etag}'):
        again = client.get("/changes.xml", headers={"if-none-match": known})
        assert (again.status_code, again.content) == (304, b"")
        assert again.headers["etag"] == etag
    assert client.get("/changes.xml", headers={"if-none-match": '"other"'}).status_code == 200


def test_a_reader_may_ask_for_the_head_alone(written):
    head = TestClient(app).head("/changes.xml")
    assert (head.status_code, head.content) == (200, b"")
    assert int(head.headers["content-length"]) == len(written.feed)


def test_the_feed_says_when_it_cannot_be_written():
    def down():
        raise psycopg.OperationalError("no database")

    class Conn:
        cursor = staticmethod(lambda **_: down())

    app.dependency_overrides[optional_db] = lambda: Conn()
    try:
        response = TestClient(app).get("/changes.xml")
    finally:
        app.dependency_overrides.pop(optional_db, None)
    assert response.status_code == 503
    assert (response.headers["retry-after"], response.headers["cache-control"]) == ("600", "no-store")


# ---- the heads -----------------------------------------------------------------------------------


def _head(night, **beside):
    row = {"changes": night, "told_at": EVENING, "earlier": None, "later": None, **beside}
    return nights_head.night_head(row, ORIGIN, ROUTES.site_name)


def test_a_night_has_a_head_of_its_own():
    head = _head(_night(), earlier=dt.date(2026, 10, 15))
    assert head.title == f"What changed on October 16, 2026 · {ROUTES.site_name}"
    assert head.description == (
        "The catalogs read on October 16, 2026 brought 38 new objects, 3 new names, 3 changes of "
        "status and word of 4 objects that came down or broke up.")
    assert head.canonical_path == "/changes/2026-10-16" and head.card is None
    assert (head.jsonld["datePublished"], head.jsonld["dateModified"]) == ("2026-10-16", "2026-12-21")
    assert "<h1>What changed on October 16, 2026</h1>" in head.body
    assert "launched October 13</li>" in head.body and 'href="/resolver/' in head.body
    assert ('<p><a href="/changes/2026-10-15">October 15, 2026</a>, '
            '<a href="/changes">every night</a></p>') in head.body


def test_a_quiet_night_speaks_only_for_the_catalogs_that_were_read():
    quiet = _night(cataloged=[])
    nothing = "brought no new object, name or status on October 16, 2026, and nothing came down or broke up."
    assert _head(quiet).description == f"SATCAT, GCAT and Space-Track's decay messages {nothing}"
    satcat, gcat, decays = quiet["feeds"]
    gcat |= {"left_out": "bulk", "opened": 5214}
    head = _head(quiet)
    assert head.description == f"SATCAT and Space-Track's decay messages {nothing}"
    assert "GCAT changed 5,214 values at once" in head.body
    satcat["left_out"] = decays["left_out"] = "other_night"
    assert _head(quiet).description == "Nothing is listed for October 16, 2026."


def test_the_list_links_to_every_night(written):
    head = entity_head.lookup("/changes/:night?", {}, ORIGIN, ROUTES.site_name, connect=None)
    route = seo.match(ROUTES, "/changes").route
    assert (head.title, head.description) == (route.title, route.description)
    assert head.canonical_path == "/changes"
    assert '<li><a href="/changes/2026-10-16">October 16, 2026</a>: 38 new objects, ' in head.body


def test_the_list_keeps_the_route_head_until_there_is_a_night(monkeypatch):
    def lookup(connect=None):
        return entity_head.lookup("/changes/:night?", {}, ORIGIN, ROUTES.site_name, connect=connect)

    def down():
        raise psycopg.OperationalError("no database")

    assert lookup(down) is None
    monkeypatch.setattr(cache, "_enabled", True)
    monkeypatch.setattr(router.written, "_has_value", False)
    assert lookup() is None  # not warm yet
    monkeypatch.setattr(router.written, "_has_value", True)
    monkeypatch.setattr(router.written, "_value", router.Written(b"", "", []))
    assert lookup() is None  # nothing kept yet


@pytest.mark.parametrize("raw", ["20261222", "2026-W52-2", "2026-12-32", "26-12-22", "x", "7"])
def test_an_address_that_is_no_day_is_not_found_without_a_query(raw):
    def never():
        raise AssertionError("asked the database")

    assert entity_head.lookup("/changes/:night?", {"night": raw}, ORIGIN, ROUTES.site_name,
                              connect=never) is seo.NOT_FOUND
