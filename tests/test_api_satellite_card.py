"""What GET /api/satellites/{id} says for the card beside the claims: the names the catalogs file
the satellite under besides the one shown, how exactly its decay date is known, when Space-Track
expects it to come down, who built it, and what the codes in the claims stand for.

Every db test seeds real tables inside db_conn's transaction and rolls back.
"""

import datetime as dt
import pathlib
import warnings

import pytest
import yaml
from psycopg.rows import dict_row

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

    from api.main import app
    from api.routers import buses, satellites

from api.deps import get_db
from api.operator_names import ENGLISH_NAMES, company_names, display_name
from tests.claimfix import seed_claim

# Reserved synthetic NORAD id for this file.
NORAD = 971800001


@pytest.fixture
def card(db_conn):
    """card(names, dates, codes, decay_date, status, predicted, owners, holders, maker) -> the
    endpoint's answer for a satellite named "Voyager 77-2" with these claims ({source: value}; codes
    are of the status), these resolved values, these holders [(role, the operator's class, the day
    it ended)] and this maker's code."""

    def build(names=(), dates=(), codes=(), decay_date=None, status=None, predicted=None,
              owners=(), holders=(), maker=None):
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
            for attribute, claims in (("name", names), ("decay_date", dates), ("status", codes),
                                      ("owner", owners),
                                      ("manufacturer", {"gcat": maker} if maker else {})):
                for source, value in dict(claims).items():
                    seed_claim(cur, sat, source, attribute, value, run,
                               key=f"S{NORAD}" if source == "gcat" else str(NORAD))
            if maker:
                cur.execute("INSERT INTO satellite_bus (satellite_id, bus_model, bus_slug, "
                            "bus_uncertain, manufacturer_code, manufacturer_org_name, "
                            "manufacturer_name, manufacturer_slug, source_key, ingest_run_id) "
                            "VALUES (%s, 'Zz-1', 'zz-1', true, %s, 'ZZ Maker, Works 2', "
                            "        'ZZ Maker', 'zzm', 'S1', %s)",
                            (sat, maker.split("/")[0], run))  # the first of a joint build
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
@pytest.mark.parametrize("status, codes, dates, ending", [
    ("DECAYED", {"gcat": "R", "satcat": "D"}, {"gcat": "2007 Jan 11", "satcat": "2007-01-11"},
     "It reentered on 2007-01-11."),
    ("DECAYED", {"gcat": "L", "satcat": "D"}, {"satcat": "2007-01-11"}, "It landed on 2007-01-11."),
    # a wreck: decayed to this site, and in orbit to SATCAT
    ("DECAYED", {"gcat": "C", "satcat": "-"}, {"gcat": "2007 Jan 11"},
     "It broke up in orbit on 2007-01-11, and SATCAT still lists it in orbit."),
    # and the element sets of Iridium 33 are younger than the day it broke up
    ("INACTIVE", {"gcat": "C", "satcat": "-"}, {"gcat": "2007 Jan 11"}, None),
    ("DECAYED", {"gcat": "R", "satcat": "+"}, {"gcat": "2007 Jan 11?"},
     "It reentered on 2007-01-11 (uncertain in GCAT), but SATCAT still lists it in orbit."),
    # the badge and the date are on the card already, and no catalog says more
    ("DECAYED", {"satcat": "D"}, {"satcat": "2007-01-11"}, None),
    ("DECAYED", {"gcat": "E", "satcat": "D"}, {"gcat": "1985 Sep 13", "satcat": "2007-01-11"}, None),
    ("ACTIVE", {"gcat": "O", "satcat": "+"}, {}, None),
])
def test_the_card_says_how_its_time_in_orbit_ended(card, status, codes, dates, ending):
    day = dt.date(2007, 1, 11) if dates else None
    answer = card(codes=codes, dates=dates, decay_date=day, status=status)
    assert answer["satellite"]["ending"] == ending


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
def test_the_number_of_a_merged_record_leads_to_the_one_it_went_into(card, db_conn):
    """A kept night goes on naming a satellite by the number it had then."""
    sat = card()["satellite"]["satellite_id"]
    gone = sat + 1000
    # merged twice, and one row that is a link and no merge (tests/test_entity_head.py has the rest)
    db_conn.execute("INSERT INTO merge_log (surviving_id, merged_id, rule_fired) VALUES "
                    "(%(a)s, %(a)s, 'link'), (%(b)s, %(a)s, 'test'), (%(s)s, %(b)s, 'test')",
                    {"a": gone, "b": gone + 1, "s": sat})
    app.dependency_overrides[get_db] = lambda: db_conn
    try:
        client = TestClient(app)
        for of in ("", "/track"):
            moved = client.get(f"/api/satellites/{gone}{of}", follow_redirects=False)
            assert (moved.status_code, moved.headers["location"]) == (301, f"/api/satellites/{sat}{of}")
            assert client.get(f"/api/satellites/{gone + 2}{of}").status_code == 404
        assert client.get(f"/api/satellites/{gone}").json()["satellite"]["norad_id"] == NORAD
        assert client.get(f"/api/satellites/{gone}/track").json()["norad_id"] == NORAD
    finally:
        app.dependency_overrides.pop(get_db, None)


@pytest.mark.db
def test_an_object_nobody_expects_down_has_no_prediction(card):
    assert card(status="ACTIVE")["reentry_prediction"] is None


_STATUS_MAP = yaml.safe_load(
    (pathlib.Path(satellites.__file__).parents[2] / "identity" / "status_map.yml").read_text())
NOTES = {(source, code): meaning["notes"]
         for source, codes in _STATUS_MAP.items() for code, meaning in codes.items()}
NAMES = {("gcat", "SPXS"): "SpaceX", ("gcat", "GSFC"): "NASA Goddard Space Flight Center",
         ("gcat", "ESA"): "European Space Agency", ("gcat", "NROC"): "National Reconnaissance Office",
         ("gcat", "ONEWEB"): "OneWeb", ("satcat", "US"): "United States"}


def _meaning(source, attribute, value):
    return satellites.claim_meaning(
        {"source": source, "attribute": attribute, "value": value}, NOTES, NAMES)


@pytest.mark.parametrize("source, attribute, value, meaning", [
    ("satcat", "status", "+", "operational"),
    ("satcat", "status", "P", "partially operational"),
    ("satcat", "status", "X", "extended mission"),
    ("satcat", "status", "?", "unknown"),  # SATCAT's code, not a mark of doubt
    ("gcat", "status", "O", "in orbit"),
    ("gcat", "status", "OX", "in orbit (probably) but lost"),
    ("gcat", "status", "AO IN", "attached inside"),
    ("gcat", "status", "R", "reentered"),
    ("gcat", "status", "R?", "reentered, uncertain"),
    ("gcat", "status", "ZZZ", None),  # a code nobody described yet
    ("satcat", "object_type", "PAY", "payload"),
    ("satcat", "object_type", "R/B", "rocket body"),
    ("gcat", "object_type", "P      T m", "payload"),
    ("gcat", "object_type", "R2", "rocket stage"),
    ("gcat", "object_type", "C  F", "component"),
    ("satcat", "owner", "US", "United States"),
    ("gcat", "owner", "SPXS", "SpaceX"),
    ("gcat", "owner", "GSFC/ESA", "NASA Goddard Space Flight Center with European Space Agency"),
    ("gcat", "owner", "NROC?", "National Reconnaissance Office, uncertain"),
    ("gcat", "owner", "ONEWEB", None),  # says it already
    ("gcat", "owner", "GSFC/ZZQ", None),  # half an answer would hide the other half
    ("satcat", "owner", "SPXS", None),  # GCAT's code means nothing in SATCAT
    ("gcat", "manufacturer", "SPXS?", "SpaceX, uncertain"),
    ("gcat", "bus", "SPXS", None),
    ("gcat", "bus", "Unk", "unknown"),
    ("satcat", "name", "P", None),
    ("satcat", "decay_date", "2021-02-18", None),
    ("satcat", "status", None, None),
])
def test_a_code_in_a_claim_says_what_it_stands_for(source, attribute, value, meaning):
    """The page listed "O", "+", "P" and "SPXS" under "what each catalog says"."""
    assert _meaning(source, attribute, value) == meaning


@pytest.mark.parametrize("key", [k for k in NOTES if k[0] != "ucs"], ids=" ".join)
def test_every_status_code_has_short_words_of_its_own(key):
    """The words come from the notes of identity/status_map.yml, so a note begins with a name."""
    said = _meaning(key[0], "status", key[1]) or key[1].lower()  # LEASE says it already
    assert len(said) <= 40 and said == said.lower() and not said.endswith((" ", "-", "("))
    assert " " in said or len(said) > 3


@pytest.mark.db
def test_the_card_names_the_owners_behind_each_catalogs_codes(card, db_conn):
    """Each catalog's code among its own: the same letters can be two owners."""
    with db_conn.cursor() as cur:
        for name, code, source in (("ZZ Test Agency", "ZZT1", "gcat_orgs"),
                                   ("ZZ Test Land", "ZZT1", "satcat_sources"),
                                   ("ZZ Test Seeded", "ZZT2", "gcat"),
                                   ("ZZ Test Enriched", "ZZT2", "gcat_orgs")):
            cur.execute("WITH o AS (INSERT INTO operator (canonical_name) VALUES (%s) "
                        "RETURNING operator_id) INSERT INTO operator_alias (operator_id, alias, "
                        "source) SELECT operator_id, %s, %s FROM o", (name, code, source))
    answer = card(owners={"gcat": "ZZT1/ZZT2?", "satcat": "ZZT1"})
    assert {a["source"]: a["meaning"] for a in answer["assertions"]} == {
        "gcat": "ZZ Test Agency with ZZ Test Seeded, uncertain", "satcat": "ZZ Test Land"}


@pytest.mark.db
def test_a_makers_page_and_the_card_give_the_companys_full_name(card, db_conn):
    """The page of Lockheed Martin listed "LMSC · LMSC", a code and an abbreviation of it."""
    with db_conn.cursor() as cur:
        cur.execute("WITH r AS (INSERT INTO ingest_run (source, endpoint, started_at, status) "
                    "VALUES ('gcat', 'orgs.tsv', now(), 'ok') RETURNING ingest_run_id) "
                    "INSERT INTO raw_gcat_orgs (code, short_name, name, ingest_run_id) "
                    "SELECT 'ZZM', 'ZZ Maker, Works 2', 'ZZ Second Works of the Maker', "
                    "ingest_run_id FROM r")
    answer = card(maker="ZZM")
    assert [a["meaning"] for a in answer["assertions"]] == ["ZZ Second Works of the Maker"]

    def listed():
        return [(o["code"], o["org_name"], o["fleet_total"])
                for o in buses.detail_payload(db_conn, "zzm", "manufacturer")["orgs"]]

    assert listed() == [("ZZM", "ZZ Second Works of the Maker", 1)]
    # one that GCAT lists by its code alone
    with db_conn.cursor() as cur:
        cur.execute("UPDATE raw_gcat_orgs SET short_name = '', name = NULL WHERE code = 'ZZM'")
        cur.execute("UPDATE satellite_bus SET manufacturer_org_name = '' "
                    "WHERE manufacturer_code = 'ZZM'")
    assert listed() == [("ZZM", None, 1)]
    nameless = satellites.detail(answer["satellite"]["satellite_id"], db=db_conn)
    assert (nameless["built"]["maker"], nameless["built"]["maker_unit"]) == ("ZZ Maker", None)
    assert [a["meaning"] for a in nameless["assertions"]] == [None]


@pytest.mark.db
def test_the_card_says_who_built_it(card):
    answer = card(maker="ZZM")
    assert answer["built"] == {
        "maker": "ZZ Maker", "maker_slug": "zzm", "maker_uncertain": False,
        "bus": "Zz-1", "bus_slug": "zz-1", "bus_uncertain": True, "maker_unit": None}
    assert [a["meaning"] for a in answer["assertions"]] == ["ZZ Maker, Works 2"]


@pytest.mark.parametrize("org, group, unit", [
    # the bus pages credit today's group, and Lockheed Martin began in 1995
    (["Lockheed"], "Lockheed Martin", "Lockheed"),
    (["Lockheed Missiles and Space Co", "LMSC"], "Lockheed Martin", "Lockheed Missiles and Space Co"),
    (["SS/L"], "Loral Corp", "SS/L"),
    (["Spacecom"], "Space", "Spacecom"),  # not one of Space's plants
    # a plant of the group is the group's, by whichever name, and so is the name it had before
    (["Boeing/El Segundo"], "Boeing", None),
    (["Lockheed Martin Space Systems (Denver)", "LMSS Denver"], "Lockheed Martin", None),
    (["SpaceX Seattle"], "SpaceX", None),
    (["NPO PM"], "ISS Reshetnev (NPO PM)", None),
    (["ISS Reshetnev"], "ISS Reshetnev (NPO PM)", None),
    (["SpaceX"], "SpaceX", None),
    ([], "SpaceX", None),
    ([], None, None),
])
def test_the_card_names_the_company_that_built_it_not_only_its_group(org, group, unit):
    assert satellites.maker_unit(org, group) == unit


@pytest.mark.parametrize("listed, own, names", [
    # beside the code LMSC, "LMSC" says nothing
    ("LMSC", ("LMSC", "Lockheed Missiles and Space Co", None), ["Lockheed Missiles and Space Co", "LMSC"]),
    ("OEI-B", ("OEI-B", "Рос Тест", "Roskosmos Test Org"), ["Roskosmos Test Org", "OEI-B", "Рос Тест"]),
    ("A\\'ero", ("A\\'ero", "A\\'erospatiale, ", ""), ["Aérospatiale", "Aéro"]),
    # GCAT has the English name of many whose own is in another language
    ("ZzK", ("ZzK", "Zz Keji Gongsi", "Zz Technology Company"),
     ["Zz Technology Company", "Zz Keji Gongsi", "ZzK"]),
    # one that this site gives it stays
    ("ISRO Satellite Centre, Bangalore", ("ISAC", "ISRO Space Applications Centre", None),
     ["ISRO Satellite Centre, Bangalore", "ISAC", "ISRO Space Applications Centre"]),
    ("Zz", (None, None, None), ["Zz"]),  # GCAT's list has it no more
    (None, (None, None, None), []),
    # a code and no name, and one whose full name is a blank
    ("", ("", None, " "), []),
    ("Zz", ("Zz", " ", None), ["Zz"]),
])
def test_a_maker_goes_by_its_full_name(listed, own, names):
    org = dict(zip(("short_name", "name", "e_name"), own, strict=True))
    assert company_names(listed, org) == names


def test_a_maker_goes_by_its_english_name_as_an_operator_does(monkeypatch):
    """A page named the same company "Weixing Gongsi" as the maker and in English as the owner."""
    monkeypatch.setitem(ENGLISH_NAMES, "Zz Weixing Gongsi", "Zz Satellite Company")
    org = {"short_name": "ZzW", "name": "Zz Weixing Gongsi", "e_name": None}
    assert company_names("ZzW", org) == ["Zz Satellite Company", "Zz Weixing Gongsi", "ZzW"]
    assert company_names("ZzW", org | {"e_name": "Zz Sat Co"})[0] == "Zz Satellite Company"
    assert company_names("Zz of Test City", org)[0] == "Zz of Test City"  # one that this site gives it
    sold = {"canonical_name": "Zz Group", "code": "ZZT3", **org}
    assert satellites.credited(sold) == "Zz Satellite Company (counted under Zz Group)"
    # the catalog's name for a company is one of its names, so this is no other one
    assert satellites.credited(sold | {"canonical_name": "Zz Weixing Gongsi"}) == "Zz Satellite Company"


@pytest.mark.parametrize("operator, own, said", [
    ("Intelsat", ("PanAmSat", "PanAmSat Corp", None), "PanAmSat Corp (counted under Intelsat)"),
    ("Planet Labs", (None, "Skybox Imaging", None), "Skybox Imaging (counted under Planet Labs)"),
    ("Dassault", ("A\\'ero", "A\\'erospatiale, ", ""), "Aérospatiale (counted under Dassault)"),
    ("Intelsat", ("Intelsat US", "Intelsat Corp", None), "Intelsat"),
    ("OneWeb", ("One Web", "One Web Ltd", None), "OneWeb"),
    # any of its names will do: the short one of the National Reconnaissance Office is NRO
    ("National Reconnaissance Office", ("NRO", "National Reconnaissance Office", None),
     "National Reconnaissance Office"),
    ("NASA Goddard Space Flight Center", ("GSFC", "Goddard Space Flight Center", None),
     "NASA Goddard Space Flight Center"),
    ("Orbital (OSC)", ("OSC", "Orbital", None), "Orbital (OSC)"),  # one of two with that name
    # the page's name for it is the English one
    ("Zhongguo Weixing Wangluo Jituan YG", ("China SatNet", "Zhongguo Weixing Wangluo Jituan YG", None),
     display_name("Zhongguo Weixing Wangluo Jituan YG")),
    ("United States", (None, None, None), "United States"),  # SATCAT's code
])
def test_an_owner_code_says_which_organisation_it_stands_for(operator, own, said):
    org = dict(zip(("short_name", "name", "e_name"), own, strict=True))
    assert satellites.credited({"canonical_name": operator, "code": "ZZT3", **org}) == said


@pytest.mark.db
def test_the_card_takes_the_organisations_name_from_gcats_newest_list(card, db_conn):
    with db_conn.cursor() as cur:
        cur.execute("WITH o AS (INSERT INTO operator (canonical_name) VALUES ('ZZ Test Buyer') "
                    "RETURNING operator_id) INSERT INTO operator_alias (operator_id, alias, source) "
                    "SELECT operator_id, 'ZZT3', s FROM o, unnest(ARRAY['gcat_orgs', 'satcat']) s")
        for name in ("ZZ Old Spelling", "ZZ Test Sold"):
            cur.execute("WITH r AS (INSERT INTO ingest_run (source, endpoint, started_at, status) "
                        "VALUES ('gcat', 'orgs.tsv', now(), 'ok') RETURNING ingest_run_id) "
                        "INSERT INTO raw_gcat_orgs (code, short_name, ingest_run_id) "
                        "SELECT 'ZZT3', %s, ingest_run_id FROM r", (name,))
    answer = card(owners={"gcat": "ZZT3", "satcat": "ZZT3"})
    assert {a["source"]: a["meaning"] for a in answer["assertions"]} == {
        "gcat": "ZZ Test Sold (counted under ZZ Test Buyer)", "satcat": "ZZ Test Buyer"}


@pytest.mark.db
@pytest.mark.parametrize("maker, meaning", [
    ("ZZM", "Test Missiles and Space Co"),
    ("ZZM/ZZP", "Test Missiles and Space Co with Test Partner"),  # none of them is an operator
    ("ZZM/ZZQ", None),
])
def test_the_card_has_the_full_names_from_gcats_newest_list(card, db_conn, monkeypatch, maker, meaning):
    monkeypatch.setitem(ENGLISH_NAMES, "Zz Hezuo", "Test Partner")
    with db_conn.cursor() as cur:
        for name in ("ZZ Old Spelling", "Test Missiles and Space Co"):
            cur.execute("WITH r AS (INSERT INTO ingest_run (source, endpoint, started_at, status) "
                        "VALUES ('gcat', 'orgs.tsv', now(), 'ok') RETURNING ingest_run_id) "
                        "INSERT INTO raw_gcat_orgs (code, short_name, name, ingest_run_id) "
                        "SELECT o.*, ingest_run_id FROM r, (VALUES ('ZZM', 'ZZ Maker, Works 2', %s), "
                        "('ZZP', 'TP', 'Zz Hezuo'), ('ZZQ', '', NULL)) o", (name,))
    answer = card(maker=maker)
    # by its short name it is a plant of the group's
    assert answer["built"]["maker"] == "ZZ Maker" and answer["built"]["maker_unit"] is None
    assert [a["meaning"] for a in answer["assertions"]] == [meaning]


@pytest.mark.db
def test_a_card_without_a_maker_says_nothing_about_one(card):
    assert card()["built"] is None
