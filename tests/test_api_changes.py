"""GET /api/changes: what last night's catalog reads changed (docs/specs/nightly-changes.md).

The rules that decide whether a satellite is news are pure and tested without a database. The rest
records nights with the project's own recorder (identity/claims.py) into temporary tables that
shadow the real ones, so it reads the same on an empty database and on a full one. The status rows
are planted as the resolver leaves them: one a read, stamped with the time of the read.
"""

import datetime as dt
import warnings

import pytest

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.deps import get_db
from api.main import app
from api.routers import changes
from api.routers.changes import first_rows, last_down, told
from identity import claims, resolve

# ---- what counts as a change ---------------------------------------------------------------------


def _satellite(said, name="Starlink 38435", decay_date=None, status=None, status_was=None):
    return {
        "satellite_id": 7, "name": name, "cospar_id": "2026-280B", "object_type": "PAYLOAD",
        "launch_date": "2026-12-18", "decay_date": decay_date, "status": status,
        "status_was": status_was, "said": said,
    }


def _groups(*said, **satellite):
    return set(told(_satellite(list(said), **satellite)))


def test_an_object_no_catalog_listed_before_is_newly_cataloged():
    (group, row), = told(_satellite([
        ["new", "name", "satcat", "STARLINK-38435"], ["new", "status", "satcat", "ACTIVE"],
    ], name="STARLINK-38435", status="ACTIVE")).items()
    assert group == "cataloged"
    assert row == {"satellite_id": 7, "name": "STARLINK-38435", "cospar_id": "2026-280B",
                   "object_type": "PAYLOAD", "launched": "2026-12-18"}


def test_the_second_catalog_to_list_an_object_does_not_make_it_new():
    assert _groups(["held", "name", "satcat", "STARLINK-38435"],
                   ["new", "name", "gcat", "Starlink 38435"]) == set()
    # and an object the catalogs had dropped is not new when it comes back
    assert _groups(["past", "name", "satcat", "STARLINK-38435"],
                   ["new", "name", "satcat", "STARLINK-38435"], name="STARLINK-38435") == set()


def test_a_new_name_is_a_change_only_when_it_is_the_one_shown():
    renamed = told(_satellite([
        ["held", "name", "satcat", "OBJECT B"], ["new", "name", "gcat", "Starlink 38435"],
    ]))
    assert renamed == {"renamed": {
        "satellite_id": 7, "name": "Starlink 38435", "cospar_id": "2026-280B",
        "object_type": "PAYLOAD", "was": "OBJECT B",
    }}
    # GCAT's name is shown before SATCAT's, so SATCAT renaming the object changes nothing here
    assert _groups(["held", "name", "gcat", "Starlink 38435"],
                   ["held", "name", "satcat", "OBJECT B"],
                   ["new", "name", "satcat", "STARLINK-38435"]) == set()
    # a curated name stays whatever the catalogs call the object (identity/display_names.yml)
    assert _groups(["held", "name", "gcat", "77KM No. 175-01"],
                   ["new", "name", "gcat", "77KM No.175-01 Zarya"], name="ISS (Zarya)") == set()


def test_what_the_name_was_is_the_name_the_site_showed():
    said = [["held", "name", "satcat", "OBJECT B"], ["held", "name", "gcat", "Unknown Payload B"],
            ["new", "name", "gcat", "Starlink 38435"]]
    assert told(_satellite(said))["renamed"]["was"] == "Unknown Payload B"


@pytest.mark.parametrize("was", ["STARLINK-38435", "Starlink-38435", "starlink 38435"])
def test_case_and_punctuation_are_not_a_new_name(was):
    assert _groups(["held", "name", "satcat", was],
                   ["new", "name", "gcat", "Starlink 38435"]) == set()


def test_a_status_is_news_when_the_site_shows_another_one():
    def status(now, was, **satellite):
        said = [["held", "name", "satcat", "STARLINK-38435"], ["new", "status", "satcat", now]]
        return told(_satellite(said, status=now, status_was=was, **satellite)).get("status")

    row = status("INACTIVE", "ACTIVE")
    assert (row["status"], row["was"]) == ("INACTIVE", "ACTIVE")
    # the first one it ever had
    assert status("ACTIVE", None)["was"] is None
    # taken back, and given again
    assert status("UNKNOWN", "ACTIVE")["was"] == "ACTIVE"
    assert status("ACTIVE", "UNKNOWN")["was"] == "UNKNOWN"
    # another code for the same status (SATCAT's + and X)
    assert status("ACTIVE", "ACTIVE") is None
    # an object without a status is shown as unknown
    assert status("UNKNOWN", None) is None
    # an object that came down is told as a reentry, by its date
    assert status("DECAYED", "ACTIVE") is None
    assert status("INACTIVE", "ACTIVE", decay_date="2026-12-20") is None


def test_the_first_word_of_a_reentry_is_news_and_the_second_is_not():
    known = ["held", "name", "satcat", "STARLINK-38435"]
    active = ["held", "status", "satcat", "ACTIVE"]
    message = ["new", "decay_date", "spacetrack_decay", "2026-12-20"]
    out = told(_satellite([known, active, message], decay_date="2026-12-20"))
    assert set(out) == {"reentered"} and out["reentered"]["date"] == "2026-12-20"

    # the night after: SATCAT closes its ACTIVE code and gives its own date for what we knew
    assert _groups(known, active, ["held", "decay_date", "spacetrack_decay", "2026-12-20"],
                   ["new", "status", "satcat", "DECAYED"],
                   ["new", "decay_date", "satcat", "2026-12-20"], decay_date="2026-12-20") == set()


def test_an_object_whose_end_came_before_a_catalog_listed_it_is_new_and_down():
    """There was no page to tell the end on when Space-Track's message came."""
    message = ["held", "decay_date", "spacetrack_decay", "2026-12-20"]
    listed = ["new", "name", "satcat", "OBJECT A"]
    assert _groups(message, listed, decay_date="2026-12-20") == {"cataloged", "reentered"}
    assert _groups(message, listed, ["new", "decay_date", "satcat", "2026-12-20"],
                   decay_date="2026-12-20") == {"cataloged", "reentered"}
    # the message was not believed, and the second catalog to list it has no more news
    assert _groups(message, listed) == {"cataloged"}
    assert _groups(message, ["held", "name", "satcat", "OBJECT A"],
                   ["new", "name", "gcat", "Object A"], decay_date="2026-12-20") == set()


def test_a_reentry_is_dated_no_more_exactly_than_a_catalog_does():
    """GCAT's "2026?" stood in the Overview's list as January 1, and on the satellite's page as
    2026 (review of 2026-12-23)."""
    def known(*dates, resolved):
        said = [["held", "name", "gcat", "USA 581"], ["new", "status", "gcat", "DECAYED"], *dates]
        return told(_satellite(said, decay_date=resolved))["reentered"]["decay_precision"]

    gcat = ["new", "decay_date", "gcat"]
    assert known([*gcat, "2026?"], resolved="2026-01-01") == "year"
    assert known([*gcat, "2026 Dec?"], resolved="2026-12-01") == "month"
    assert known([*gcat, "2026 Dec  1?"], resolved="2026-12-01") == "day"
    # what a catalog said before and has withdrawn since
    assert known([*gcat, "2026?"], ["past", "decay_date", "satcat", "2026-01-01"],
                 resolved="2026-01-01") == "year"
    # and one that it gave the night before still holds
    assert known([*gcat, "2026 Jan?"], ["held", "decay_date", "gcat", "2026-01-01"],
                 resolved="2026-01-01") == "day"


def test_a_date_the_site_does_not_show_is_no_reentry():
    known = ["held", "name", "satcat", "STARLINK-38435"]
    # still tracked more than a month later, so the resolver set the date aside
    assert _groups(known, ["new", "decay_date", "spacetrack_decay", "2026-11-01"]) == set()
    # GCAT dates the end of any phase, an object that docked as well as one that came down
    assert _groups(known, ["new", "decay_date", "gcat", "2026 Dec 20"],
                   decay_date="2026-12-20") == set()
    assert _groups(known, ["new", "decay_date", "gcat", "2026 Dec 20"],
                   ["new", "status", "gcat", "DECAYED"], decay_date="2026-12-20") == {"reentered"}


# ---- which rows are listed -----------------------------------------------------------------------


def _row(cospar_id, object_type="PAYLOAD", name="x"):
    return {"cospar_id": cospar_id, "object_type": object_type, "name": name}


def test_one_big_launch_does_not_fill_the_list():
    starlinks = [_row(f"2026-281{piece}") for piece in "ABCDEFGHJKLMNPQRSTUVWXYZ"]
    others = [_row("2026-279A"), _row("2026-280A"), _row("2026-280B")]
    listed = [r["cospar_id"] for r in first_rows(starlinks + others)]
    assert listed == ["2026-281A", "2026-280A", "2026-279A", "2026-281B", "2026-280B",
                      *(f"2026-281{piece}" for piece in "CDEFG")]


def test_payloads_come_before_debris_and_pieces_in_their_order():
    rows = [_row("2026-280C", "DEBRIS"), _row("1998-067YZ"), _row("1998-067ABC"),
            _row(None, name="unnumbered"), _row("2026-280B", "ROCKET_BODY"), _row("1998-067A")]
    assert [r["cospar_id"] for r in first_rows(rows)] == [
        "1998-067A", None, "1998-067YZ", "1998-067ABC", "2026-280B", "2026-280C"]


def test_reentries_go_by_their_date():
    def down(name, date, object_type="PAYLOAD"):
        return {"name": name, "date": date, "object_type": object_type}

    rows = [down("Falcon 9 stage", "2026-12-21", "ROCKET_BODY"), down("Starlink 2", "2026-12-19"),
            down("Starlink 9", "2026-12-20"), down("Starlink 1", "2026-12-19")]
    assert [r["name"] for r in last_down(rows)] == [
        "Starlink 9", "Starlink 1", "Starlink 2", "Falcon 9 stage"]


# ---- whole nights --------------------------------------------------------------------------------

EVENING = dt.datetime(2026, 12, 21, 19, 10, tzinfo=dt.UTC)
DAY = dt.timedelta(days=1)
SHADOWED = ("satellite", "satellite_identifier", "satellite_status_history", "claim",
            "claim_progress", "status_mapping")
SHOWN_AS = {"+": "ACTIVE", "-": "INACTIVE", "D": "DECAYED", "?": "UNKNOWN", "N": "UNKNOWN"}


class Nights:
    """Records catalog reads the way the nightly build does, into the shadow tables."""

    def __init__(self, conn):
        self.conn = conn
        self.run = 0
        self.resolved = False
        self.set_aside: dict[int, tuple] = {}
        self.says: dict[str, dict] = {source: {} for source in changes.FEEDS}

    def satellite(self, satellite_id, name, gcat=None, **columns):
        columns = {"satellite_id": satellite_id, "norad_id": satellite_id, "canonical_name": name,
                   "object_type": "PAYLOAD", "cospar_id": f"2026-280{'ABCDEFGHJK'[satellite_id % 10]}",
                   "launch_date": "2026-12-18", **columns}
        self.conn.execute(
            f"INSERT INTO satellite ({', '.join(columns)}) OVERRIDING SYSTEM VALUE "
            f"VALUES ({', '.join(['%s'] * len(columns))})", list(columns.values()))
        self.link(satellite_id, "norad", str(satellite_id), "satcat")
        if gcat:
            self.link(satellite_id, "gcat_id", gcat, "gcat")

    def link(self, satellite_id, id_type, value, source, ended=None):
        self.conn.execute(
            "INSERT INTO satellite_identifier (satellite_id, id_type, id_value, source, valid_to) "
            "VALUES (%s, %s, %s, %s, %s)", (satellite_id, id_type, value, source, ended))

    def shows(self, satellite_id, **columns):
        for column, value in columns.items():
            self.conn.execute(
                f"UPDATE satellite SET {column} = %s WHERE satellite_id = %s", (value, satellite_id))

    def status(self, satellite_id, status, at, source="satcat"):
        self.conn.execute(
            "INSERT INTO satellite_status_history (satellite_id, canonical_status, observed_at, "
            "source) VALUES (%s, %s, %s, %s)", (satellite_id, status, at, source))

    def read(self, source, at, said=None):
        """One read: what the feed said before, with `said` changed. None withdraws a value."""
        self.run += 1
        self.says[source] |= {(str(k), a): v for (k, a), v in (said or {}).items()}
        rows = [(k, a, v) for (k, a), v in self.says[source].items() if v is not None]
        claims.record(self.conn, source, self.run, at, rows)
        if self.resolved:
            resolve._resolve_status(self.conn, ["gcat", "satcat"], {}, self.set_aside)
            return
        for key, attribute, value in rows:
            # GCAT's phases leave the status to SATCAT, and what else it says a test plants itself
            if source == "satcat" and attribute == "status":
                self.status(key, SHOWN_AS[value], at)

    def payload(self):
        app.dependency_overrides[get_db] = lambda: self.conn
        try:
            response = TestClient(app).get("/api/changes")
        finally:
            app.dependency_overrides.pop(get_db, None)
        assert response.status_code == 200
        return response.json()


@pytest.fixture
def nights(db_conn):
    views = db_conn.execute(
        "SELECT v, pg_get_viewdef(v::regclass) FROM unnest(ARRAY['v_claim', 'v_current_claim']) v"
    ).fetchall()
    for table in SHADOWED:
        db_conn.execute(f"CREATE TEMP TABLE {table} (LIKE public.{table} INCLUDING ALL) ON COMMIT DROP")
    # read before the shadows existed, so their names are bare and now find them
    for view, definition in views:
        db_conn.execute(f"CREATE TEMP VIEW {view} AS {definition}")
    db_conn.execute(
        "INSERT INTO status_mapping (source, source_value, canonical_status) VALUES "
        "('satcat', '+', 'ACTIVE'), ('satcat', '-', 'INACTIVE'), ('satcat', 'D', 'DECAYED'), "
        "('satcat', '?', 'UNKNOWN'), ('satcat', 'N', 'UNKNOWN'), "  # N: made up, to say as little
        "('gcat', 'O', 'UNKNOWN'), ('gcat', 'R', 'DECAYED')")
    return Nights(db_conn)


def _names(group):
    return [r["name"] for r in group["rows"]]


@pytest.fixture
def two_evenings(nights):
    """An evening's catalogs, and the reads of the next one: one change of every kind."""
    nights.satellite(1, "Starlink 1", gcat="S1")
    nights.satellite(2, "OBJECT B")
    nights.satellite(3, "Starlink 3", gcat="S3")
    nights.satellite(4, "Starlink 4", gcat="S4")
    nights.satellite(8, "Kosmos 8", gcat="S8")
    nights.read("satcat", EVENING - DAY, {
        (1, "name"): "STARLINK-1", (1, "status"): "+", (2, "name"): "OBJECT B",
        (3, "name"): "STARLINK-3", (3, "status"): "+", (4, "name"): "STARLINK-4",
        (4, "status"): "+"})
    nights.read("gcat", EVENING - DAY, {
        ("S1", "name"): "Starlink 1", ("S1", "status"): "O", ("S3", "name"): "Starlink 3",
        ("S4", "name"): "Starlink 4", ("S4", "status"): "O", ("S8", "name"): "Kosmos 8"})
    nights.read("spacetrack_decay", EVENING - DAY, {(9, "decay_date"): "2026-11-30"})

    nights.satellite(5, "KUIPER-00459")
    nights.link(2, "gcat_id", "S2", "gcat")
    nights.shows(2, canonical_name="Hulianwang 2")
    nights.shows(4, decay_date="2026-12-20")
    nights.shows(8, decay_date="2026-12-19")
    nights.read("satcat", EVENING, {
        (3, "status"): "-", (5, "name"): "KUIPER-00459", (5, "status"): "+"})
    # GCAT is not sure of the day, which its "?" says, but the object is down
    nights.read("gcat", EVENING, {
        ("S2", "name"): "Hulianwang 2", ("S2", "status"): "O",
        ("S8", "status"): "R?", ("S8", "decay_date"): "2026 Dec 19?"})
    nights.read("spacetrack_decay", EVENING + dt.timedelta(minutes=5),
                {(4, "decay_date"): "2026-12-20"})
    return nights


@pytest.mark.db
def test_an_evening_is_told_by_what_changed_on_the_site(two_evenings):
    body = two_evenings.payload()
    assert body["as_of"] == "2026-12-21"
    assert body["feeds"] == [
        {"source": "satcat", "run": 4, "as_of": "2026-12-21", "since": "2026-12-20", "opened": 3,
         "left_out": None},
        # nothing of GCAT's was replaced, so there is no earlier read to name
        {"source": "gcat", "run": 5, "as_of": "2026-12-21", "since": None, "opened": 4,
         "left_out": None},
        {"source": "spacetrack_decay", "run": 6, "as_of": "2026-12-21", "since": None, "opened": 1,
         "left_out": None},
    ]
    assert body["cataloged"] == {"total": 1, "payloads": 1, "rows": [
        {"satellite_id": 5, "name": "KUIPER-00459", "cospar_id": "2026-280F",
         "object_type": "PAYLOAD", "launched": "2026-12-18"}]}
    assert body["renamed"]["rows"] == [
        {"satellite_id": 2, "name": "Hulianwang 2", "cospar_id": "2026-280C",
         "object_type": "PAYLOAD", "was": "OBJECT B"}]
    assert body["status"]["rows"] == [
        {"satellite_id": 3, "name": "Starlink 3", "cospar_id": "2026-280D",
         "object_type": "PAYLOAD", "status": "INACTIVE", "was": "ACTIVE"}]
    assert body["reentered"]["rows"] == [
        {"satellite_id": 4, "name": "Starlink 4", "cospar_id": "2026-280E",
         "object_type": "PAYLOAD", "date": "2026-12-20", "decay_precision": "day"},
        {"satellite_id": 8, "name": "Kosmos 8", "cospar_id": "2026-280J",
         "object_type": "PAYLOAD", "date": "2026-12-19", "decay_precision": "day"}]


@pytest.mark.db
def test_the_next_evening_does_not_tell_it_again(two_evenings):
    # SATCAT confirms the reentry Space-Track reported the evening before
    two_evenings.read("satcat", EVENING + DAY, {(4, "status"): "D", (4, "decay_date"): "2026-12-20"})
    two_evenings.read("gcat", EVENING + DAY)
    two_evenings.read("spacetrack_decay", EVENING + DAY)
    body = two_evenings.payload()
    assert body["as_of"] == "2026-12-22"
    assert {k: body[k]["total"] for k in ("cataloged", "renamed", "status", "reentered")} == {
        "cataloged": 0, "renamed": 0, "status": 0, "reentered": 0}
    assert [f["opened"] for f in body["feeds"]] == [2, 0, 0]


@pytest.mark.db
def test_a_bulk_reload_is_left_out_and_the_other_catalog_still_told(two_evenings, monkeypatch):
    """GCAT rewriting its names is not a night of renamed satellites, and an object only its
    reload mentions is not told as new. What SATCAT said that evening is, and an object SATCAT
    lists for the first time is new whatever the reload says of it."""
    monkeypatch.setattr(changes, "BULK_CLAIMS", 4)
    two_evenings.satellite(6, "Reloaded 6", gcat="S6")
    two_evenings.satellite(7, "Fresh 7", gcat="S7")
    for n in (1, 3, 4):
        two_evenings.shows(n, canonical_name=f"Starlink Block {n}")
    two_evenings.read("gcat", EVENING + DAY, {
        **{(f"S{n}", "name"): f"Starlink Block {n}" for n in (1, 3, 4)},
        ("S6", "name"): "Reloaded 6", ("S7", "name"): "Fresh 7"})
    two_evenings.read("satcat", EVENING + DAY, {(1, "status"): "-", (7, "name"): "FRESH 7"})
    two_evenings.read("spacetrack_decay", EVENING + DAY)
    body = two_evenings.payload()
    assert [(f["source"], f["opened"], f["left_out"]) for f in body["feeds"]] == [
        ("satcat", 2, None), ("gcat", 5, "bulk"), ("spacetrack_decay", 0, None)]
    assert _names(body["cataloged"]) == ["Fresh 7"]
    assert body["renamed"]["total"] == 0
    assert _names(body["status"]) == ["Starlink Block 1"]


@pytest.mark.db
def test_a_night_at_the_limit_is_no_reload_yet(two_evenings, monkeypatch):
    most = max(f["opened"] for f in two_evenings.payload()["feeds"])
    for limit, left_out in ((most, None), (most - 1, "bulk")):
        monkeypatch.setattr(changes, "BULK_CLAIMS", limit)
        feeds = two_evenings.payload()["feeds"]
        assert {f["left_out"] for f in feeds if f["opened"] == most} == {left_out}


@pytest.mark.db
def test_an_object_that_only_a_reload_lists_is_not_told(two_evenings, monkeypatch):
    """Not even when Space-Track had told of its end before."""
    monkeypatch.setattr(changes, "BULK_CLAIMS", 4)
    two_evenings.satellite(9, "Old 9", decay_date="2026-11-30")
    two_evenings.read("satcat", EVENING + DAY, {
        **{(n, "name"): f"SL {n}" for n in (1, 3, 4)}, (9, "name"): "OLD 9", (9, "status"): "D"})
    two_evenings.read("gcat", EVENING + DAY, {("S1", "status"): "OX"})
    body = two_evenings.payload()
    assert [f["left_out"] for f in body["feeds"]][:2] == ["bulk", None]
    assert body["cataloged"]["total"] == body["reentered"]["total"] == 0


@pytest.mark.db
def test_a_status_from_a_bulk_reload_is_not_told_for_the_other_catalogs_code(two_evenings, monkeypatch):
    monkeypatch.setattr(changes, "BULK_CLAIMS", 4)
    two_evenings.read("satcat", EVENING + DAY, {
        (1, "status"): "-", (4, "status"): "-", **{(n, "name"): f"SL {n}" for n in (1, 3, 4)}})
    two_evenings.read("gcat", EVENING + DAY, {("S1", "status"): "OX"})
    body = two_evenings.payload()
    assert [(f["source"], f["left_out"]) for f in body["feeds"]][:2] == [
        ("satcat", "bulk"), ("gcat", None)]
    assert body["status"]["total"] == 0


@pytest.mark.db
@pytest.mark.parametrize("days", [1, 3])
def test_a_catalog_read_on_another_night_is_left_out(two_evenings, days):
    """GCAT was last read a day or more before SATCAT. Its news is not this night's, not even
    about a satellite SATCAT has news of."""
    two_evenings.read("satcat", EVENING + days * DAY, {(1, "status"): "-", (2, "status"): "+"})
    body = two_evenings.payload()
    tonight = f"2026-12-{21 + days}"
    assert body["as_of"] == tonight
    assert [(f["source"], f["as_of"], f["left_out"]) for f in body["feeds"]] == [
        ("satcat", tonight, None), ("gcat", "2026-12-21", "other_night"),
        ("spacetrack_decay", "2026-12-21", "other_night")]
    assert body["renamed"]["total"] == body["reentered"]["total"] == 0
    assert _names(body["status"]) == ["Starlink 1", "Hulianwang 2"]
    # the read it is compared with, which after an outage is not the evening before
    assert body["feeds"][0]["since"] == "2026-12-21"


@pytest.mark.db
def test_decays_that_came_a_day_after_the_last_catalog_are_left_out(two_evenings):
    two_evenings.shows(4, decay_date="2026-12-21")
    two_evenings.read("spacetrack_decay", EVENING + DAY, {(4, "decay_date"): "2026-12-21"})
    body = two_evenings.payload()
    assert body["as_of"] == "2026-12-21"
    assert [(f["as_of"], f["left_out"]) for f in body["feeds"]] == [
        ("2026-12-21", None), ("2026-12-21", None), ("2026-12-22", "other_night")]
    assert "Starlink 4" not in _names(body["reentered"])


@pytest.mark.db
def test_the_two_slots_of_a_day_are_one_night(two_evenings):
    """SATCAT read in the morning slot, GCAT and the decays in the evening one before it."""
    two_evenings.read("satcat", EVENING + dt.timedelta(hours=12), {(1, "status"): "-"})
    body = two_evenings.payload()
    assert body["as_of"] == "2026-12-22"
    assert [f["left_out"] for f in body["feeds"]] == [None, None, None]
    assert [body[k]["total"] for k in ("status", "renamed", "reentered")] == [1, 1, 2]


@pytest.mark.db
def test_a_catalog_changing_its_own_name_says_what_it_was(nights):
    nights.satellite(1, "Starlink Block 1", gcat="S1")
    nights.read("satcat", EVENING - DAY, {(1, "name"): "OBJECT A", (1, "status"): "+"})
    nights.read("gcat", EVENING - DAY, {("S1", "name"): "Starlink 1"})
    nights.read("satcat", EVENING)
    nights.read("gcat", EVENING, {("S1", "name"): "Starlink Block 1"})
    body = nights.payload()
    (row,) = body["renamed"]["rows"]
    assert (row["name"], row["was"]) == ("Starlink Block 1", "Starlink 1")
    # and its status, which nobody touched, is not news
    assert body["status"]["total"] == 0


@pytest.mark.db
def test_a_satellite_goes_by_the_catalog_keys_it_has_now(nights):
    """Two GCAT entries found to be one satellite: the greater key speaks, as in the resolver.
    A key that has moved to another satellite no longer does."""
    nights.satellite(1, "Renamed", gcat="S10")
    nights.link(1, "gcat_id", "S11", "gcat")
    nights.link(1, "gcat_id", "S12", "gcat", ended="2026-12-01")
    nights.satellite(2, "Twelve", gcat="S12")
    nights.read("gcat", EVENING - DAY, {
        ("S10", "name"): "Ten", ("S11", "name"): "Eleven", ("S12", "name"): "Twelve"})
    nights.read("gcat", EVENING, {("S11", "name"): "Renamed"})
    (row,) = nights.payload()["renamed"]["rows"]
    assert (row["satellite_id"], row["was"]) == (1, "Eleven")


@pytest.mark.db
def test_a_status_is_compared_with_the_one_shown_the_evening_before(nights):
    nights.satellite(1, "STARLINK-1")
    told_by_night = []
    for night, code in enumerate("+-?N-+"):
        nights.read("satcat", EVENING + night * DAY,
                    {(1, "name"): "STARLINK-1", (1, "status"): code})
        told_by_night.append([(r["status"], r["was"]) for r in nights.payload()["status"]["rows"]])
    # its first night it is newly cataloged, and N says as little as "?"
    assert told_by_night == [
        [], [("INACTIVE", "ACTIVE")], [("UNKNOWN", "INACTIVE")], [], [("INACTIVE", "UNKNOWN")],
        [("ACTIVE", "INACTIVE")]]


@pytest.mark.db
def test_the_statuses_the_resolver_writes_are_told_apart_by_night(nights):
    """The other tests plant the status rows. These are the resolver's own, so that a change in how
    it stamps them is noticed here."""
    nights.resolved = True
    nights.satellite(1, "STARLINK-1", gcat="S1")
    told_by_night = []
    for night, code in enumerate("+-+"):
        nights.read("satcat", EVENING + night * DAY,
                    {(1, "name"): "STARLINK-1", (1, "status"): code})
        nights.read("gcat", EVENING + night * DAY + dt.timedelta(minutes=2), {("S1", "status"): "O"})
        told_by_night.append([(r["status"], r["was"]) for r in nights.payload()["status"]["rows"]])
    assert told_by_night == [[], [("INACTIVE", "ACTIVE")], [("ACTIVE", "INACTIVE")]]


@pytest.mark.db
def test_a_new_code_the_site_does_not_follow_is_no_news(nights):
    """GCAT's word that an object came down goes before any code of SATCAT's, date or no date. And
    a code that says nothing need not take the status back."""
    nights.satellite(1, "Kosmos 1", gcat="S1")
    nights.satellite(2, "Kosmos 2")
    nights.read("satcat", EVENING - DAY, {
        (1, "name"): "COSMOS 1", (1, "status"): "+", (2, "name"): "COSMOS 2", (2, "status"): "+"})
    nights.read("gcat", EVENING - DAY + dt.timedelta(minutes=2), {("S1", "status"): "R"})
    nights.status(1, "DECAYED", EVENING - DAY + dt.timedelta(minutes=2), "gcat")
    nights.read("satcat", EVENING, {(1, "status"): "-", (2, "status"): "?"})
    nights.read("gcat", EVENING + dt.timedelta(minutes=2))
    nights.status(1, "DECAYED", EVENING + dt.timedelta(minutes=2), "gcat")
    nights.conn.execute(
        "DELETE FROM satellite_status_history WHERE satellite_id = 2 AND observed_at = %s", (EVENING,))
    body = nights.payload()
    assert body["feeds"][0]["opened"] == 2
    assert body["status"]["total"] == 0


@pytest.mark.db
def test_an_object_gcat_puts_back_in_orbit_has_changed_its_status(nights):
    """GCAT was last read days before SATCAT's newest read, so its row is what stood until then."""
    nights.satellite(1, "Kosmos 1", gcat="S1")
    nights.read("gcat", EVENING - 5 * DAY, {("S1", "name"): "Kosmos 1", ("S1", "status"): "R"})
    nights.status(1, "DECAYED", EVENING - 5 * DAY, "gcat")
    nights.read("gcat", EVENING - 4 * DAY, {("S1", "status"): "O"})
    nights.status(1, "UNKNOWN", EVENING - 4 * DAY, "gcat")
    (row,) = nights.payload()["status"]["rows"]
    assert (row["status"], row["was"]) == ("UNKNOWN", "DECAYED")

    nights.read("satcat", EVENING, {(1, "status"): "+"})
    (row,) = nights.payload()["status"]["rows"]
    assert (row["status"], row["was"]) == ("ACTIVE", "UNKNOWN")


@pytest.mark.db
def test_a_reentry_that_was_withdrawn_is_news_when_a_catalog_reports_one(nights):
    """Space-Track took its message back on another night, so nothing stood when SATCAT spoke."""
    nights.satellite(1, "Starlink 1", decay_date="2026-12-20")
    nights.read("satcat", EVENING - 2 * DAY, {(1, "name"): "STARLINK-1", (1, "status"): "+"})
    nights.read("spacetrack_decay", EVENING - 2 * DAY,
                {(1, "decay_date"): "2026-12-18", (9, "decay_date"): "2026-11-30"})
    nights.read("spacetrack_decay", EVENING - DAY, {(1, "decay_date"): None})
    nights.read("satcat", EVENING, {(1, "status"): "D", (1, "decay_date"): "2026-12-20"})
    body = nights.payload()
    assert [r["date"] for r in body["reentered"]["rows"]] == ["2026-12-20"]


@pytest.mark.db
def test_a_catalog_read_twice_does_not_hide_the_other(nights):
    """The night's claims are looked for from the newest older claim on, and that of a catalog
    read again in between came after the other one's news."""
    nights.satellite(1, "Renamed", gcat="S1")
    nights.satellite(2, "STARLINK-2")
    nights.read("satcat", EVENING - DAY, {(1, "name"): "OBJECT A", (2, "name"): "STARLINK-2"})
    nights.read("gcat", EVENING - DAY, {("S1", "name"): "Unnamed payload"})
    nights.read("gcat", EVENING, {("S1", "name"): "Renamed"})
    nights.read("satcat", EVENING + dt.timedelta(hours=1), {(2, "status"): "+"})
    nights.read("satcat", EVENING + dt.timedelta(hours=12), {(2, "status"): "-"})
    body = nights.payload()
    assert (_names(body["renamed"]), _names(body["status"])) == (["Renamed"], ["STARLINK-2"])
    assert body["status"]["rows"][0]["was"] == "ACTIVE"


@pytest.mark.db
def test_only_ten_rows_are_listed_and_all_are_counted(nights):
    nights.satellite(1, "OLD 1")
    nights.read("satcat", EVENING - DAY, {(1, "name"): "OLD 1"})
    for n in range(100, 131):
        kind = "PAYLOAD" if n < 124 else "DEBRIS"
        nights.satellite(n, f"NEW {n}", object_type=kind, cospar_id=f"2026-{n}A")
    nights.read("satcat", EVENING, {(n, "name"): f"NEW {n}" for n in range(100, 131)})
    group = nights.payload()["cataloged"]
    assert (group["total"], group["payloads"], len(group["rows"])) == (31, 24, 10)
    assert _names(group) == [f"NEW {n}" for n in range(123, 113, -1)]


@pytest.mark.db
def test_a_database_no_catalog_was_read_into_has_no_night(nights):
    empty = {"total": 0, "payloads": 0, "rows": []}
    assert nights.payload() == {
        "as_of": None, "feeds": [], "cataloged": empty, "renamed": empty, "status": empty,
        "reentered": empty}
