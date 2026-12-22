"""What GET /api/satellites/{id} says for the card beside the claims: the names the catalogs file
the satellite under besides the one shown, how exactly its decay date is known, and when
Space-Track expects it to come down.

Every db test seeds real tables inside db_conn's transaction and rolls back.
"""

import datetime as dt
import warnings

import pytest
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from api.routers import satellites

from tests.claimfix import seed_claim

# Reserved synthetic NORAD id for this file.
NORAD = 971800001


@pytest.fixture
def card(db_conn):
    """card(names, dates, decay_date, status, predicted, owners, holders) -> the endpoint's answer
    for a satellite named "Voyager 77-2" with these claims ({source: value}), these resolved values
    and these holders [(role, the operator's class, the day it ended)]."""

    def build(names=(), dates=(), decay_date=None, status=None, predicted=None, owners=(),
              holders=()):
        with db_conn.cursor() as cur:
            cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, finished_at, "
                        "status) VALUES ('spacetrack', 'decay_60day', now(), now(), 'ok') "
                        "RETURNING ingest_run_id")
            run = cur.fetchone()[0]
            cur.execute("INSERT INTO satellite (norad_id, canonical_name, object_type, decay_date)"
                        " VALUES (%s, 'Voyager 77-2', 'PAYLOAD', %s) RETURNING satellite_id",
                        (NORAD, decay_date))
            sat = cur.fetchone()[0]
            for i, (role, kind, ended) in enumerate(holders):
                cur.execute("WITH o AS (INSERT INTO operator (canonical_name, operator_class) "
                            "VALUES (%s, %s) RETURNING operator_id) "
                            "INSERT INTO satellite_operator (satellite_id, operator_id, role, "
                            "valid_from, valid_to, source) "
                            "SELECT %s, operator_id, %s, '1977-09-05', %s, 'resolve' FROM o",
                            (f"ZZ Test Holder {i}", kind, sat, role, ended))
            for attribute, claims in (("name", names), ("decay_date", dates), ("owner", owners)):
                for source, value in dict(claims).items():
                    seed_claim(cur, sat, source, attribute, value, run,
                               key=f"S{NORAD}" if source == "gcat" else str(NORAD))
            if status:
                cur.execute("INSERT INTO satellite_status_history (satellite_id, canonical_status,"
                            " observed_at, source) VALUES (%s, %s, now(), 'gcat')", (sat, status))
            if predicted:
                cur.execute("INSERT INTO raw_spacetrack_decay_prediction (norad_cat_id, msg_epoch,"
                            " decay_date, payload, ingest_run_id) "
                            "VALUES (%s, '2026-12-16 18:00+00', %s, '{}', %s)",
                            (NORAD, predicted, run))
        db_conn.row_factory = dict_row
        return satellites.detail(sat, db=db_conn)

    try:
        yield build
    finally:
        db_conn.row_factory = None
        db_conn.rollback()


@pytest.mark.db
@pytest.mark.parametrize("names, others", [
    ({"satcat": "VOYAGER 1", "gcat": "Voyager 77-2"}, ["VOYAGER 1"]),
    ({"satcat": "VOYAGER 77 2", "gcat": "Voyager 77-2"}, []),
    # a curated name (identity/display_names.yml) stands in front of both catalogs' names, and
    # SATCAT's is the one people know
    ({"gcat": "Mariner  11", "satcat": "VOYAGER 1"}, ["VOYAGER 1", "Mariner 11"]),
    ({"gcat": "Voyager 1", "satcat": "VOYAGER-1"}, ["VOYAGER-1"]),
    # another list's description of it is no catalog's name for it
    ({"ucs": "Voyager 1 (Grand Tour, 1977-084A)"}, []),
    ({}, []),
])
def test_the_card_has_the_names_the_catalogs_file_it_under(card, names, others):
    assert card(names=names)["other_names"] == others


@pytest.mark.db
@pytest.mark.parametrize("gcat, holders, note", [
    ("NROC", [("owner", "government", None)], None),
    ("NROC?", [("owner", "government", None)], "uncertain in GCAT"),
    ("GSFC/ESA", [("owner", "civil", None), ("partner", "civil", None)], "as GCAT lists them"),
    ("GSFC/ESA?", [("owner", "civil", None), ("partner", "civil", None)],
     "one of them uncertain in GCAT"),
    # the partner has become the owner since
    ("SES/INTEL", [("owner", "commercial", None), ("partner", "commercial", "2025-07-17")], None),
    # GCAT's code is nobody's here, so the owner shown is SATCAT's country
    ("NIXX?", [("owner", None, None)], None),
    ("NROC?", [], None),
])
def test_the_card_says_what_gcat_leaves_open_about_the_owner(card, gcat, holders, note):
    body = card(owners={"gcat": gcat, "satcat": "US"}, holders=holders)
    assert body["satellite"]["owner_note"] == note
    assert all("operator_class" not in o for o in body["ownership"])


@pytest.mark.db
@pytest.mark.parametrize("dates, resolved, precision", [
    ({"gcat": "2023?"}, dt.date(2023, 1, 1), "year"),
    ({"gcat": "1966 Jun"}, dt.date(1966, 6, 1), "month"),
    ({"gcat": "1966 Jan", "satcat": "1966-01-30"}, dt.date(1966, 1, 30), "day"),
    ({"gcat": "1966 Jan", "satcat": "1966-01-01"}, dt.date(1966, 1, 1), "day"),
    # no claim gives this date any more: the next nightly will move it
    ({"gcat": "1966 Jan"}, dt.date(1970, 5, 1), "day"),
    ({"gcat": "1966 Jan"}, None, None),
])
def test_the_card_says_how_exactly_the_decay_date_is_known(card, dates, resolved, precision):
    satellite = card(dates=dates, decay_date=resolved)["satellite"]
    assert (satellite["decay_date"], satellite["decay_precision"]) == (resolved, precision)


@pytest.mark.db
@pytest.mark.parametrize("days, decayed, status, shown", [
    (14, None, "ACTIVE", True),
    (0, None, None, True),
    # its date has passed: as on the Overview's list, it is no prediction any more
    (-1, None, "ACTIVE", False),
    (14, dt.date(2026, 12, 1), "DECAYED", False),
    (14, None, "DECAYED", False),
])
def test_the_card_says_when_it_is_expected_to_come_down(card, days, decayed, status, shown):
    expected = dt.datetime.now(dt.UTC).date() + dt.timedelta(days=days)
    body = card(decay_date=decayed, status=status, predicted=expected)
    assert body["reentry_prediction"] == ({
        "predicted_date": expected,
        "msg_epoch": dt.datetime(2026, 12, 16, 18, tzinfo=dt.UTC),
    } if shown else None)
    assert not {"predicted_date", "msg_epoch"} & set(body["satellite"])


@pytest.mark.db
def test_an_object_nobody_expects_down_has_no_prediction(card):
    assert card(status="ACTIVE")["reentry_prediction"] is None
