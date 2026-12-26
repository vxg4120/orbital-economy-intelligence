"""The nights the graph build keeps (api/nights.py): GET /api/nights, /changes.xml and the heads of
/changes (docs/specs/nightly-changes.md).

The nights are recorded as in tests/test_api_changes.py, into temporary tables that shadow the real
ones. What is written from a kept night (the feed, the heads) is tested without a database.
"""

import datetime as dt
import json
import pathlib
import random
import re
import warnings
from html import escape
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
    for n in range(1, 13):
        kept.satellite(n, f"OLD {n}", decay_date=f"2026-12-{n:02}")
    kept.read("satcat", EVENING - DAY, {(n, "name"): f"OLD {n}" for n in range(1, 13)})
    if before == "one before":
        kept_nights.keep(kept.conn)
    for n in range(100, 131):
        kept.satellite(n, f"NEW {n}", cospar_id=f"2026-{n}A")
    kept.read("satcat", EVENING, {
        **{(n, "name"): f"NEW {n}" for n in range(100, 131)},
        **{(n, "decay_date"): f"2026-12-{n:02}" for n in range(1, 13)}})
    kept_nights.keep(kept.conn)

    night, changes = kept.conn.execute(
        "SELECT as_of, changes FROM catalog_night ORDER BY as_of DESC").fetchone()
    assert night.isoformat() == changes["as_of"] == "2026-12-21"
    shown = kept.payload()
    for group, total in (("cataloged", 31), ("reentered", 12)):
        rows = changes[group]["rows"]
        assert changes[group]["total"] == len(rows) == total and rows[:10] == shown[group]["rows"]
        changes[group]["rows"] = rows[:10]
    # and otherwise it is what the Overview was given, which does not know when the read before was
    # unless a value was replaced
    assert [f.pop("since") for f in changes["feeds"]] == [before == "one before" and "2026-12-20" or None]
    assert [f.pop("since") for f in shown["feeds"]] == [None]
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


def _told(conn):
    """{day: the names of all objects that its night has}."""
    return {day.isoformat(): {row["name"] for group in ("cataloged", "renamed", "status", "reentered")
                              for row in changes[group]["rows"]}
            for day, changes in conn.execute("SELECT as_of, changes FROM catalog_night")}


@pytest.fixture
def listed(kept):
    """Objects that the catalogs have listed for days. They were last read on December 20."""
    ids = range(1, 81)
    for n in ids:
        kept.satellite(n, f"Sat {n}", gcat=f"S{n}")
    for at in (EVENING - 2 * DAY, EVENING - DAY):
        kept.read("satcat", at, {
            **{(n, "name"): f"SAT {n}" for n in ids}, **{(n, "status"): "+" for n in ids}})
        kept.read("gcat", at, {(f"S{n}", "name"): f"Sat {n}" for n in ids})
        kept.read("spacetrack_decay", at, {(90, "decay_date"): "2026-11-30"})
    return kept


def _down(nights, n, at):  # noqa: F811
    """Space-Track's word that one of them came down."""
    nights.shows(n, decay_date="2026-12-20")
    nights.read("spacetrack_decay", at, {(n, "decay_date"): "2026-12-20"})


@pytest.mark.db
def test_what_no_build_told_on_its_day_is_told_with_the_next(listed):
    """SATCAT is read in the morning, the others in the evening, and one evening the build fails. The
    next morning told what they had brought, and the evening after it wrote its own in place of that
    (review of 2026-12-23)."""
    conn = listed.conn
    kept_nights.keep(conn)
    listed.read("gcat", EVENING, {("S1", "name"): "Sat One"})
    listed.shows(1, canonical_name="Sat One")
    _down(listed, 2, EVENING)

    listed.read("satcat", EVENING + HALF_A_DAY, {(3, "status"): "-"})
    kept_nights.keep(conn)
    assert _told(conn) == {"2026-12-20": set(), "2026-12-22": {"Sat One", "Sat 2", "Sat 3"}}

    listed.read("gcat", EVENING + DAY, {("S4", "name"): "Sat Four"})
    listed.shows(4, canonical_name="Sat Four")
    _down(listed, 5, EVENING + DAY)
    for _ in range(2):  # and once more, with nothing new
        night = kept_nights.keep(conn)
        assert _told(conn)["2026-12-22"] == {"Sat One", "Sat 2", "Sat 3", "Sat Four", "Sat 5"}
    assert [f["since"] for f in night["feeds"]] == ["2026-12-20"] * 3

    listed.read("satcat", EVENING + DAY + HALF_A_DAY, {(6, "status"): "-"})
    kept_nights.keep(conn)
    assert _told(conn)["2026-12-23"] == {"Sat 6"}


@pytest.mark.db
def test_a_day_on_which_no_catalog_answers_has_the_night_of_the_decays(listed):
    """With the night of the last catalog they took the place of the ones that had been told there."""
    conn = listed.conn
    kept_nights.keep(conn)
    morning = EVENING - HALF_A_DAY  # of December 21
    listed.read("satcat", morning, {(1, "status"): "-"})
    _down(listed, 2, morning)
    listed.read("gcat", EVENING)
    kept_nights.keep(conn)
    assert _told(conn)["2026-12-21"] == {"Sat 1", "Sat 2"}

    _down(listed, 3, morning + DAY)
    night = kept_nights.keep(conn)
    assert _told(conn) == {"2026-12-20": set(), "2026-12-21": {"Sat 1", "Sat 2"}, "2026-12-22": {"Sat 3"}}
    assert [f["left_out"] for f in night["feeds"]] == ["other_night", "other_night", None]
    # the slot of the evening is told with it
    listed.read("satcat", EVENING + DAY, {(4, "status"): "-"})
    kept_nights.keep(conn)
    assert _told(conn)["2026-12-22"] == {"Sat 3", "Sat 4"}


@pytest.mark.db
@pytest.mark.parametrize("zone", ["UTC", "Pacific/Kiritimati"])
def test_the_first_night_has_the_reads_of_its_day(listed, zone):
    """The Overview still shows what came the evening before. In the evening the next reads take its
    place, and a night that has told something cannot take it back. The day is that of UTC, whatever
    the clock of the database."""
    conn = listed.conn
    conn.execute(f"SET LOCAL TIME ZONE '{zone}'")
    _down(listed, 1, EVENING)
    listed.read("satcat", EVENING + HALF_A_DAY, {(2, "status"): "-"})
    assert _names_of(listed.payload()) == {"Sat 1", "Sat 2"}
    night = kept_nights.keep(conn)
    assert _told(conn) == {"2026-12-22": {"Sat 2"}}
    assert [(f["as_of"], f["left_out"]) for f in night["feeds"]] == [
        ("2026-12-22", None), ("2026-12-20", "other_night"), ("2026-12-21", "other_night")]

    _down(listed, 3, EVENING + DAY)
    kept_nights.keep(conn)
    assert _told(conn) == {"2026-12-22": {"Sat 2", "Sat 3"}}


def _names_of(night):
    return {row["name"] for group in ("cataloged", "renamed", "status", "reentered")
            for row in night[group]["rows"]}


@pytest.mark.db
def test_two_reads_told_together_are_told_by_what_is_left_of_them(listed):
    """One name went and came back, one object was listed under a first name, one went at once."""
    conn = listed.conn
    kept_nights.keep(conn)
    for n in (101, 102):
        listed.satellite(n, f"Sat {n}")
    listed.read("satcat", EVENING, {
        (1, "status"): "-", (2, "status"): "-", (101, "name"): "OBJECT A", (102, "name"): "OBJECT B"})
    listed.read("satcat", EVENING + DAY, {
        (1, "status"): "+", (2, "status"): "D", (3, "status"): "-", (101, "name"): "Sat 101",
        (102, "name"): None})
    night = kept_nights.keep(conn)
    assert [r["name"] for r in night["cataloged"]["rows"]] == ["Sat 101"]
    assert [(r["name"], r["status"], r["was"]) for r in night["status"]["rows"]] == [
        ("Sat 3", "INACTIVE", "ACTIVE")]
    assert night["renamed"]["total"] == night["reentered"]["total"] == 0


@pytest.mark.db
def test_a_reload_that_no_build_told_is_left_out_with_the_reads_beside_it(listed, monkeypatch):
    monkeypatch.setattr("api.routers.changes.BULK_CLAIMS", 10)
    conn = listed.conn
    kept_nights.keep(conn)
    listed.read("gcat", EVENING, {(f"S{n}", "status"): "O" for n in range(1, 21)})
    listed.read("gcat", EVENING + DAY, {("S1", "name"): "Sat One"})
    listed.shows(1, canonical_name="Sat One")
    listed.read("satcat", EVENING + DAY, {(2, "status"): "-"})
    night = kept_nights.keep(conn)
    assert [f["left_out"] for f in night["feeds"]] == [None, "bulk", "other_night"]
    assert _told(conn)["2026-12-22"] == {"Sat 2"}


@pytest.mark.db
@pytest.mark.parametrize("gcat_first", [True, False])
@pytest.mark.parametrize("believed", [True, False])
def test_a_reentry_that_gcat_takes_back_is_a_change_of_status(kept, gcat_first, believed):
    """The status is SATCAT's again, and has the time of SATCAT's last read. When that was before
    GCAT's, a night had told it, so it did not look new. A reentry that the resolver had set aside,
    because the object is still tracked, was never shown."""
    kept.resolved, kept.set_aside = True, {} if believed else {1: ("gcat",)}
    kept.satellite(1, "Sat 1", gcat="S1")
    for day, phase in enumerate("ORROO"):
        evening = EVENING + day * DAY
        reads = [("gcat", {("S1", "name"): "Sat 1", ("S1", "status"): phase}),
                 ("satcat", {(1, "name"): "SAT 1", (1, "status"): "+"})]
        for at, read in zip((evening - HALF_A_DAY, evening), reads[::1 if gcat_first else -1],
                            strict=True):
            kept.read(read[0], at, read[1])
            night = kept_nights.keep(kept.conn)
            told = [(r["status"], r["was"]) for r in night["status"]["rows"]]
            taken_back = day == 3 and (gcat_first or at == evening)
            assert told == ([("ACTIVE", "DECAYED")] if taken_back and believed else [])
    assert len(_told(kept.conn)) == 5


@pytest.mark.db
def test_a_change_is_told_once_beside_a_reentry_that_was_set_aside(kept):
    """GCAT has an object down that is still tracked, so no page ever said so. SATCAT's change of its
    status is told the evening it comes, and not again when GCAT takes its word back."""
    kept.resolved, kept.set_aside = True, {1: ("gcat",)}
    kept.satellite(1, "Sat 1", gcat="S1")
    told = []
    for slot, source, said in ((0, "satcat", {(1, "name"): "SAT 1", (1, "status"): "-"}),
                               (1, "gcat", {("S1", "name"): "Sat 1", ("S1", "status"): "R"}),
                               (2, "satcat", {(1, "status"): "+"}),
                               (3, "gcat", {("S1", "status"): "O"}), (4, "satcat", {})):
        if slot == 3:
            kept.set_aside = {}
        kept.read(source, EVENING + slot * HALF_A_DAY, said)
        night = kept_nights.keep(kept.conn)
        told.append([(r["status"], r["was"]) for r in night["status"]["rows"]])
    assert told == [[], [], [("ACTIVE", "INACTIVE")], [], []]


@pytest.mark.db
def test_a_status_was_what_the_page_showed_and_not_what_a_catalog_claimed(kept):
    """GCAT took a reentry back. Later SATCAT claims one, which is set aside because the object is
    still tracked, and withdraws it. The page has not said "decayed" since GCAT took it back."""
    kept.resolved = True
    kept.satellite(1, "Sat 1", gcat="S1")
    told = []
    for day, (phase, code) in enumerate(["O+", "R+", "O+", "OD", "O-"]):
        kept.read("gcat", EVENING + day * DAY - HALF_A_DAY, {
            ("S1", "name"): "Sat 1", ("S1", "status"): phase})
        kept.set_aside = {1: ("satcat",)} if code == "D" else {}
        kept.read("satcat", EVENING + day * DAY, {(1, "name"): "SAT 1", (1, "status"): code})
        night = kept_nights.keep(kept.conn)
        told.append([(r["status"], r["was"]) for r in night["status"]["rows"]])
    assert told == [
        [], [], [("ACTIVE", "DECAYED")], [("UNKNOWN", "ACTIVE")], [("INACTIVE", "UNKNOWN")]]


@pytest.mark.db
@pytest.mark.parametrize("seed", range(12))
def test_whatever_fails_every_change_is_told_once(listed, seed):
    """Eleven days with the feeds in slots of their own, where every read and every build can fail.
    Each read that lands changes one object. A night has what came since the night before."""
    chance = random.Random(seed)
    due = {source: EVENING + chance.randrange(2) * HALF_A_DAY for source in listed.says}
    kept_nights.keep(listed.conn)
    n, expected, waiting = 0, {}, set()
    for slot in range(22):
        at = EVENING + slot * HALF_A_DAY
        for source in due:
            if at < due[source] or chance.random() < 0.2:
                continue  # it is not its turn, or it fails and is due again in the next slot
            n, day, due[source] = n + 1, at.astimezone(dt.UTC).date().isoformat(), at + DAY
            waiting.add(f"Sat {n}")
            if source == "spacetrack_decay":
                _down(listed, n, at)
            elif source == "satcat":
                listed.read(source, at, {(n, "status"): "-"})
            else:
                listed.read(source, at, {(f"S{n}", "status"): "R"})
                listed.shows(n, decay_date="2026-12-20")
        if chance.random() < 0.8:
            kept_nights.keep(listed.conn)
            if waiting:
                expected.setdefault(day, set()).update(waiting)
                waiting.clear()
        assert {day: names for day, names in _told(listed.conn).items() if names} == expected
    assert n > 20 and len(expected) > 5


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
    assert (newest["as_of"], first["as_of"]) == ("2026-12-24", "2026-12-21")
    night, = two_evenings.conn.execute("SELECT changes FROM catalog_night ORDER BY as_of DESC").fetchone()
    assert [f["since"] for f in night["feeds"]] == ["2026-12-21", None, None]
    assert kept_nights.changes_since(night) == "These are the changes since December 21."


@pytest.mark.db
def test_the_build_says_what_it_kept(kept, two_evenings):  # noqa: F811
    assert build_graph._keep_night(two_evenings.conn) == (
        "night kept:              2026-12-21, 1 new object, 1 new name, 1 change of status and "
        "word of 2 objects that came down or broke up")
    two_evenings.read("satcat", EVENING + DAY)
    assert build_graph._keep_night(two_evenings.conn) == (
        "night kept:              2026-12-22, nothing listed")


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
    def night(as_of, *n):
        return dict(zip(("as_of", "reloaded", "cataloged", "renamed", "status", "reentered"),
                        (as_of, [], *n), strict=True))

    rows = [night("2026-12-24", 0, 0, 1, 0), night("2026-12-22", 0, 0, 0, 0),
            night("2026-12-21", 1, 1, 1, 2)]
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
        "December 24, 2026: 1 change of status",
        "December 21, 2026: 1 new object, 1 new name, 1 change of status and word of 2 objects that "
        "came down or broke up"]

    conn = app.dependency_overrides[get_db]()
    monkeypatch.setattr(conn, "close", lambda: None)

    def head(**params):
        return entity_head.lookup("/changes/:night?", params, ORIGIN, ROUTES.site_name,
                                  connect=lambda: conn)

    assert '<a href="/changes/2026-12-22">December 22, 2026</a>: nothing listed</li>' in head().body
    assert '<a href="/changes/2026-12-24">December 24, 2026</a>: 1 change of status</li>' in head().body
    night = head(night="2026-12-21")
    assert night.title == f"What changed on December 21, 2026 · {ROUTES.site_name}"
    assert '<a href="/resolver/8">Kosmos 8</a>: 2026-280J, December 19</li>' in night.body
    assert '<a href="/changes/2026-12-22">December 22, 2026</a>' in night.body
    assert head(night="2026-12-23") is seo.NOT_FOUND


@pytest.mark.db
def test_the_feed_and_the_list_have_the_last_thirty(client, monkeypatch):
    conn = app.dependency_overrides[get_db]()
    monkeypatch.setattr(conn, "close", lambda: None)
    conn.execute("DELETE FROM catalog_night")
    days = [f"2026-12-{day:02}" for day in range(31, 0, -1)]
    for day in days:
        conn.execute("INSERT INTO catalog_night (as_of, changes) VALUES (%s, %s)",
                     (day, json.dumps(_night(day, renamed=[_object(was="OBJECT B")]))))
    entries = ET.fromstring(client.get("/changes.xml").content).findall(f"{ATOM}entry")
    assert [e.findtext(f"{ATOM}id")[-10:] for e in entries] == days[:30]
    body = entity_head.lookup("/changes/:night?", {}, ORIGIN, ROUTES.site_name, connect=lambda: conn).body
    assert re.findall(r'href="/changes/([^"]+)"', body) == days[:30]
    assert client.get("/api/nights?limit=1&offset=30").json()["rows"][0]["as_of"] == days[30]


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
    assert newest.findtext(f"{ATOM}id") == "tag:vibcreates.com,2026-12-23:orbital/changes/2026-10-16"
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


@pytest.mark.parametrize(("since", "said"), [
    (("2026-10-15", "2026-10-15", "2026-10-15"), ""),
    ((None, None, None), ""),
    (("2026-10-14", "2026-10-14", "2026-10-14"), "These are the changes since October 14."),
    (("2025-12-30", "2025-12-30", "2025-12-30"), "These are the changes since December 30, 2025."),
    (("2026-10-15", "2026-10-12", "2026-10-15"), "From GCAT these are the changes since October 12."),
    (("2026-10-12", "2026-10-15", "2026-10-12"),
     "From SATCAT and Space-Track's decay messages these are the changes since October 12."),
    (("2026-10-12", "2026-10-10", "2026-10-12"),
     "From SATCAT and Space-Track's decay messages these are the changes since October 12, "
     "from GCAT these are the changes since October 10.")])
def test_a_night_says_since_when_these_are_the_changes(since, said):
    """web/src/__tests__/changes.test.tsx has the same sentences."""
    night = _night()
    for feed, day in zip(night["feeds"], since, strict=True):
        feed["since"] = day
    assert kept_nights.changes_since(night) == said
    _, (entry,) = _feed(night)
    assert ([_lines(entry)[0]] == [said]) == bool(said)
    assert _head(night).description.endswith(said or "broke up.")
    for feed in night["feeds"]:  # what is not told does not date the rest
        if feed["since"] != "2026-10-14":
            feed["left_out"] = "bulk"
    if said.startswith("From"):
        assert kept_nights.changes_since(night) == ""


def test_a_line_names_the_catalogs_that_were_reloaded():
    night = _night(renamed=[_object(was="X")])
    satcat, gcat, _ = night["feeds"]
    assert kept_nights.in_words(kept_nights.in_numbers(night)) == "1 new name"
    gcat["left_out"] = "bulk"
    assert kept_nights.in_words(kept_nights.in_numbers(night)) == "1 new name (GCAT reloaded)"
    satcat["left_out"] = "bulk"
    numbers = kept_nights.in_numbers(night | {"renamed": {"total": 0}})
    assert numbers["reloaded"] == ["satcat", "gcat"]
    assert kept_nights.in_words(numbers) == "nothing listed (SATCAT and GCAT reloaded)"


def test_the_news_in_numbers():
    def news(cataloged=0, renamed=0, status=0, reentered=0):
        return kept_nights.news({"cataloged": cataloged, "renamed": renamed, "status": status,
                                 "reentered": reentered})

    assert news() is None
    assert news(cataloged=1204) == "1,204 new objects"
    assert news(1, 1, 1, 1) == ("1 new object, 1 new name, 1 change of status and word of 1 object "
                                "that came down or broke up")
    assert news(renamed=2, status=3) == "2 new names and 3 changes of status"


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


def test_a_character_that_xml_does_not_have_costs_itself_and_not_the_feed():
    """One of them in a name, and no reader could read the feed for as long as it was in there."""
    wrong = "".join(map(chr, [*range(9), 11, 12, *range(14, 32), 0xfffe, 0xffff]))
    _, (entry,) = _feed(_night(renamed=[_object(name=f"Sat{wrong} 7", was="Ünïcode \U0001f6f0\t")]))
    assert _lines(entry)[1] == "Sat 7: 2026-280B, was Ünïcode \U0001f6f0\t"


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
        "Space-Track's decay messages were last read on October 13, so nothing from them is listed."]
    night["feeds"][1].update(left_out="other_night", as_of="2026-10-13")
    _, (entry,) = _feed(night)
    assert _lines(entry)[2:] == ["GCAT and Space-Track's decay messages were last read on October 13, "
                                 "so nothing from them is listed."]
    night["feeds"][2]["as_of"] = "2026-10-12"
    _, (entry,) = _feed(night)
    assert _lines(entry)[2:] == [
        "GCAT was last read on October 13, so nothing from it is listed.",
        "Space-Track's decay messages were last read on October 12, so nothing from them is listed."]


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


@pytest.fixture
def reader():
    """Somebody who asks for the feed. What the answer is made of is made up below, so these tests
    have no database, and none is asked for."""
    return TestClient(app)


def test_a_reader_that_has_the_file_is_told_so_in_a_line(reader, written):
    first = reader.get("/changes.xml")
    assert (first.status_code, first.content) == (200, written.feed)
    assert first.headers["content-type"] == "application/atom+xml"
    assert first.headers["cache-control"] == "public, max-age=1800"
    etag = first.headers["etag"]
    for known in (etag, f"W/{etag}", etag.replace('"', "") + '-gzip"', f'"other", {etag}'):
        again = reader.get("/changes.xml", headers={"if-none-match": known})
        assert (again.status_code, again.content) == (304, b"")
        assert again.headers["etag"] == etag
    assert reader.get("/changes.xml", headers={"if-none-match": '"other"'}).status_code == 200


def test_a_reader_may_ask_for_the_head_alone(reader, written):
    head = reader.head("/changes.xml")
    assert (head.status_code, head.content) == (200, b"")
    assert int(head.headers["content-length"]) == len(written.feed)


def test_every_page_says_where_the_feed_is():
    """A reader is given the address of the site and looks for this line there."""
    shell = (pathlib.Path(__file__).parents[1] / "web" / "index.html").read_text(encoding="utf-8")
    (link,) = re.findall(r"<link\s[^>]*\balternate\b[^>]*>", shell)
    assert dict(re.findall(r'([a-z]+)="([^"]*)"', link)) == {
        "rel": "alternate", "type": "application/atom+xml", "href": kept_nights.FEED_PATH,
        "title": f"{ROUTES.site_name} · what changed, night by night"}


def test_the_feed_says_when_it_cannot_be_written(reader):
    def down():
        raise psycopg.OperationalError("no database")

    class Conn:
        cursor = staticmethod(lambda **_: down())

    app.dependency_overrides[optional_db] = lambda: Conn()
    try:
        response = reader.get("/changes.xml")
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
    assert re.findall(r"<(h\d)>(.*?)</\1>", head.body)[:3] == [
        ("h1", "What changed on October 16, 2026"), ("h2", "Every object"),
        ("h3", "Newly cataloged: 10 of 38")]
    assert "launched October 13</li>" in head.body and 'href="/resolver/' in head.body
    assert ('<p><a href="/changes/2026-10-15">October 15, 2026</a>, '
            '<a href="/changes">every night</a></p>') in head.body


def test_a_night_of_the_decay_messages_alone_speaks_of_no_catalog():
    night = _night(reentered=[_object(date="2026-10-15", decay_precision="day")])
    for feed in night["feeds"][:2]:
        feed.update(left_out="other_night", as_of="2026-10-15")
    head = _head(night)
    assert head.description == ("Space-Track's decay messages read on October 16, 2026 brought word of "
                                "1 object that came down or broke up.")
    assert "<p>SATCAT and GCAT were last read on October 15, so nothing from them is listed.</p>" in head.body


def test_a_quiet_night_speaks_only_for_the_catalogs_that_were_read():
    quiet = _night(cataloged=[])
    nothing = "brought no new object, name or status on October 16, 2026, and nothing came down or broke up."
    assert _head(quiet).description == f"SATCAT, GCAT and Space-Track's decay messages {nothing}"
    satcat, gcat, decays = quiet["feeds"]
    gcat |= {"left_out": "bulk", "opened": 5214}
    head = _head(quiet)
    assert head.description == f"SATCAT and Space-Track's decay messages {nothing}"
    assert f"<p>{escape(head.description)}</p>\n<p>GCAT changed 5,214 values at once" in head.body
    assert "<h2>" not in head.body
    satcat["left_out"] = decays["left_out"] = "other_night"
    assert _head(quiet).description == "Nothing is listed for October 16, 2026."


def test_the_list_links_to_the_nights(written):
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
