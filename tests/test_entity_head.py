"""Per-entity heads for satellite and operator deep links (api/entity_head.py).

The pure tests build heads from fixture rows shaped like the lookup statement's output and render
them into a small inline shell; the lookup tests swap the database for a stub connection; the
TestClient tests need the built SPA at web/dist; the db tests seed a satellite with conflicting
claims and an operator in a rolled-back transaction and read their heads back.
"""

import datetime as dt
import html as html_mod
import json
import os
import pathlib
import re
import warnings

import psycopg
import pytest
import yaml
from psycopg.rows import dict_row

from api import cache, entity_head, seo
from tests.claimfix import seed_claim

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

_ROOT = pathlib.Path(__file__).resolve().parent.parent
_needs_spa = pytest.mark.skipif(
    # CI's web job, which builds it, sets REQUIRE_WEB_DIST: these fail there then, and do not skip
    not (_ROOT / "web" / "dist" / "index.html").exists() and not os.environ.get("REQUIRE_WEB_DIST"),
    reason="SPA not built at web/dist; catch-all mount is absent",
)
ROUTES = seo.load_routes(_ROOT / "web" / "public" / "seo-routes.json")
ORIGIN, SITE = ROUTES.origin, ROUTES.site_name

SHELL = """<!doctype html>
<html><head>
    <title>Orbital Economy Terminal</title>
    <meta name="description" content="root description" />
    <link rel="canonical" href="https://orbital.vibcreates.com/" />
    <meta property="og:title" content="Orbital Economy Terminal" />
    <meta property="og:description" content="root description" />
    <meta property="og:url" content="https://orbital.vibcreates.com/" />
    <meta name="twitter:title" content="Orbital Economy Terminal" />
    <meta name="twitter:description" content="root description" />
  </head><body><div id="root"></div></body></html>
"""

# the map scripts/build_graph.py seeds, in the shape the lookup statement returns it
STATUS_MAP = [[source, code, entry["canonical"]] for source, codes in yaml.safe_load(
    (_ROOT / "identity" / "status_map.yml").read_text()).items() for code, entry in codes.items()]

ISS = {
    "satellite_id": 7, "norad_id": 25544, "cospar_id": "1998-067A",
    "canonical_name": "ISS (ZARYA)", "object_type": "PAYLOAD",
    "launch_date": dt.date(1998, 11, 20), "decay_date": None,
    "operator_id": 3, "operator_name": "NASA", "operator_class": "civil",
    "canonical_status": "ACTIVE", "claims": [], "gcat_decay_keys": [], "status_map": STATUS_MAP,
    "predicted_date": None, "msg_epoch": None,
}

SPACEX = {"operator_id": 3, "canonical_name": "SpaceX", "country": "US",
          "operator_class": "commercial", "fleet_total": 9876, "fleet_on_orbit": 8000,
          "fleet_active": 7500, "parent_name": None}


def _claim(source, attribute, value):
    """A claim as the lookup statement returns it, on the key its source files NORAD 25544 under."""
    return {"attribute": attribute, "source": source, "value": value,
            "source_key": "S25544" if source == "gcat" else "25544"}


def _gone(status=None, date=None, satcat="2020-01-02", resolved=dt.date(2020, 1, 2)):
    """A satellite the catalogs count as decayed: GCAT's status and date for it, SATCAT's date,
    and the date the resolver chose."""
    claims = [_claim("satcat", "status", "D")]
    if satcat:
        claims.append(_claim("satcat", "decay_date", satcat))
    if status:
        claims.append(_claim("gcat", "status", status))
    if date:
        claims.append(_claim("gcat", "decay_date", date))
    return {**ISS, "canonical_status": "DECAYED", "decay_date": resolved, "claims": claims,
            "gcat_decay_keys": ["S25544"]}


def _description(row):
    return entity_head.satellite_head(row, ORIGIN, SITE).description


def _attr(html, pattern):
    m = re.search(pattern, html, re.S)
    return m.group(1) if m else None


def _head(html):
    return {
        "title": _attr(html, r"<title>(.*?)</title>"),
        "description": _attr(html, r'name="description"\s+content="([^"]*)"'),
        "canonical": _attr(html, r'<link rel="canonical" href="([^"]*)"'),
        "og:title": _attr(html, r'property="og:title" content="([^"]*)"'),
        "og:url": _attr(html, r'property="og:url" content="([^"]*)"'),
        "twitter:description": _attr(html, r'name="twitter:description" content="([^"]*)"'),
        "robots": _attr(html, r'name="robots" content="([^"]*)"'),
        "marker": _attr(html, r'data-entity="([^"]*)"'),
    }


def _jsonld(html):
    m = re.search(r'<script type="application/ld\+json" data-entity>(.*?)</script>', html, re.S)
    return json.loads(m.group(1)) if m else None


# ---- satellite heads -----------------------------------------------------------------------


def test_a_satellite_title_carries_its_name_and_norad_id():
    # web/src/__tests__/seo.test.ts pins the client's satelliteTitle to these same strings
    assert entity_head.satellite_title(ISS, SITE) == (
        "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal")
    assert entity_head.satellite_title({**ISS, "norad_id": None, "cospar_id": "2026-123A",
                                        "canonical_name": "NEW OBJECT"}, SITE) == (
        "NEW OBJECT (2026-123A) · Orbital Economy Terminal")
    assert entity_head.satellite_title({**ISS, "norad_id": None, "cospar_id": None,
                                        "canonical_name": "NAMELESS"}, SITE) == (
        "NAMELESS · Orbital Economy Terminal")


def test_a_satellite_description_is_built_from_its_fields():
    head = entity_head.satellite_head(ISS, ORIGIN, SITE)
    assert head.description == (
        "ISS (ZARYA) (NORAD 25544, COSPAR 1998-067A) is a payload launched on 1998-11-20 and "
        "owned by NASA. Status: active. From SATCAT, GCAT and Space-Track.")
    assert head.canonical_path == "/resolver/7"


def test_descriptions_put_the_facts_first_and_the_boilerplate_only_where_it_fits():
    """Snippets show about 160 characters: the page's long blurb follows short facts, a short
    one follows longer facts, and facts that fill the budget alone are never cut."""
    bare = {**ISS, "canonical_name": "X", "cospar_id": None, "norad_id": None,
            "object_type": "PAYLOAD", "launch_date": None, "operator_name": None,
            "canonical_status": None}
    assert entity_head.satellite_head(bare, ORIGIN, SITE).description == (
        "X is a payload. Identifier crosswalk, ownership history and every source's claims, "
        "resolved from SATCAT, GCAT and Space-Track.")
    long_name = {**ISS, "canonical_name": "N" * 150}
    d = entity_head.satellite_head(long_name, ORIGIN, SITE).description
    assert d.startswith("N" * 150) and d.endswith("Status: active.")
    for row in (ISS, bare):
        assert len(entity_head.satellite_head(row, ORIGIN, SITE).description) <= (
            entity_head.DESCRIPTION_BUDGET)


def test_a_reentered_object_says_when_and_missing_fields_are_left_out():
    row = {**_gone("R", "2020 Jan  2"), "canonical_name": "OBJECT A", "cospar_id": None,
           "object_type": "DEBRIS", "launch_date": None, "operator_name": None,
           "operator_id": None}
    assert _description(row).startswith(
        "OBJECT A (NORAD 25544) is a debris object. It reentered on 2020-01-02. ")
    unknown = {**row, "object_type": "UNKNOWN", "canonical_status": "UNKNOWN", "norad_id": None}
    assert _description(unknown).startswith("OBJECT A is an object. Identifier crosswalk")


@pytest.mark.parametrize("status, sentence", [
    ("R", "It reentered on 2020-01-02."),
    ("R?", "It reentered on 2020-01-02."),
    ("D", "It reentered on 2020-01-02."),
    ("S", "It reentered on 2020-01-02."),
    ("AS", "It reentered on 2020-01-02."),
    ("AR", "It reentered on 2020-01-02."),
    ("AR IN", "It reentered on 2020-01-02."),
    ("L", "It landed on 2020-01-02."),
    ("AL", "It landed on 2020-01-02."),
    ("AL IN", "It landed on 2020-01-02."),
    ("C", "It broke up in orbit on 2020-01-02."),
    ("E", "It broke up in orbit on 2020-01-02."),
    ("E?", "It broke up in orbit on 2020-01-02."),
    # GCAT's last word on Curiosity and Perseverance is that they left for deep space
    ("DSO", "It is no longer in orbit (2020-01-02 in the catalogs)."),
    ("DSA", "It is no longer in orbit (2020-01-02 in the catalogs)."),
    ("LF", "It is no longer in orbit (2020-01-02 in the catalogs)."),
    ("F", "It is no longer in orbit (2020-01-02 in the catalogs)."),
    ("TX", "It is no longer in orbit (2020-01-02 in the catalogs)."),
    (None, "It is no longer in orbit (2020-01-02 in the catalogs)."),
])
def test_only_what_reentered_is_said_to_have_reentered(status, sentence):
    """Audit 2026-12-22 (api.A2, live.A1): every object that is counted as decayed "has reentered",
    the rovers on Mars and the landers on the Moon as well."""
    description = _description(_gone(status, "2020 Jan  2"))
    assert sentence in description
    assert ("reentered" in description) is ("reentered" in sentence)


def test_the_day_an_object_broke_up_is_not_the_day_it_came_down():
    # P78-1: destroyed by a missile in September 1985, and its largest piece decayed in 1992
    row = _gone("E?", "1985 Sep 13", "1992-07-20", dt.date(1992, 7, 20))
    assert "It is no longer in orbit (1992-07-20 in the catalogs)." in _description(row)


@pytest.mark.parametrize("status, doubt", [("C", ""), ("E?", " (uncertain in GCAT)")])
def test_a_wreck_that_is_still_tracked_has_not_left_orbit(status, doubt):
    # Fengyun 1C: hit by a missile in January 2007, and still in orbit in SATCAT
    row = _gone(status, "2007 Jan 11", None, dt.date(2007, 1, 11))
    broke_up = "It broke up in orbit on 2007-01-11"
    assert f"{broke_up}." in _description(row)  # SATCAT counts this one as decayed as well
    of_gcat = [c for c in row["claims"] if c["source"] == "gcat"]
    row["claims"] = [*of_gcat, _claim("satcat", "status", "-")]
    assert f"{broke_up}{doubt}, and SATCAT still lists it in orbit." in _description(row)
    row["claims"] = of_gcat  # SATCAT has never had it
    assert f"{broke_up}{doubt}." in _description(row)


_LISTED = "but SATCAT still lists it in orbit."


@pytest.mark.parametrize("status, gcat, satcat, resolved, sentence", [
    # NuLIoN, Enhanced CRYSTAL 2105 and HETE 2 in December 2026
    ("R", "2024 Oct 13", "+", dt.date(2024, 10, 13),
     f"It reentered on 2024-10-13 according to GCAT, {_LISTED}"),
    ("D", "2008 Nov 18?", "-", dt.date(2008, 11, 18),
     f"It reentered on 2008-11-18 (uncertain in GCAT), {_LISTED}"),
    ("R", "2025?", "-", dt.date(2025, 1, 1),
     f"It reentered in 2025 (uncertain in GCAT), {_LISTED}"),
    # a doubt about a date that the page does not give
    ("R", "2010 Q3?", "-", None, f"It reentered according to GCAT, {_LISTED}"),
    ("R?", "2010 Q3?", "-", None, f"It reentered (uncertain in GCAT), {_LISTED}"),
    ("L", "2024 Oct 13", "?", dt.date(2024, 10, 13),
     f"It landed on 2024-10-13 according to GCAT, {_LISTED}"),
    ("F", "2024 Oct 13?", "+", dt.date(2024, 10, 13),
     f"It is no longer in orbit (2024-10-13, uncertain in GCAT), {_LISTED}"),
    ("F", "2024 Oct 13", "+", dt.date(2024, 10, 13),
     f"It is no longer in orbit (2024-10-13 in the catalogs), {_LISTED}"),
    # SATCAT has never had it
    ("F?", None, None, None, "It is no longer in orbit (uncertain in GCAT)."),
    ("R", "2024 Oct 13", None, dt.date(2024, 10, 13), "It reentered on 2024-10-13."),
    ("R?", "2023?", None, dt.date(2023, 1, 1), "It reentered in 2023 (uncertain in GCAT)."),
])
def test_an_end_that_only_gcat_reports_is_told_as_that(status, gcat, satcat, resolved, sentence):
    """13 of 16 satellites whose status the catalogs dispute read "It reentered on 2008-11-18.",
    where GCAT itself puts a "?" and SATCAT has them in orbit (review of 2026-12-23)."""
    claims = [_claim("gcat", "status", status), _claim("gcat", "decay_date", gcat),
              _claim("satcat", "status", satcat)]
    row = {**ISS, "canonical_status": "DECAYED", "decay_date": resolved,
           "claims": [c for c in claims if c["value"]], "gcat_decay_keys": ["S25544"]}
    head = entity_head.satellite_head(row, ORIGIN, SITE)
    assert f" {sentence}" in head.description
    # said better than "The catalogs disagree on its status."
    assert "disagree" not in head.description
    assert head.card.note == (
        "SATCAT still lists it in orbit" if satcat
        else "Its end is uncertain in GCAT" if "uncertain" in sentence  # the how or the when
        else "No disagreement between the catalogs is recorded")


def test_a_message_of_space_track_confirms_the_end_before_satcat_does():
    row = {**ISS, "canonical_status": "DECAYED", "decay_date": dt.date(2024, 10, 13),
           "gcat_decay_keys": ["S25544"],
           "claims": [_claim("gcat", "status", "R?"), _claim("gcat", "decay_date", "2024 Oct?"),
                      _claim("satcat", "status", "+"),
                      _claim("spacetrack_decay", "decay_date", "2024-10-13")]}
    assert ("It reentered on 2024-10-13. The catalogs disagree on its status."
            in _description(row))


def test_satcats_own_word_on_a_lander_is_not_held_against_it():
    row = {**ISS, "canonical_status": "DECAYED", "orbit_center": "MO", "orbit_type": "LAN",
           "decay_date": dt.date(2024, 2, 22),
           "claims": [_claim("gcat", "status", "L?"), _claim("gcat", "decay_date", "2024 Feb 22"),
                      _claim("satcat", "status", "+")]}
    assert "It landed on the Moon on 2024-02-22. " in _description(row)
    # a date that is GCAT's alone keeps its mark
    row["claims"][1] = _claim("gcat", "decay_date", "2024 Feb 22?")
    assert "It landed on the Moon on 2024-02-22 (uncertain in GCAT). " in _description(row)


def test_a_rocket_body_that_satcat_lists_in_orbit_is_no_agreement():
    """SATCAT gives a rocket body or a piece of debris no status at all, so nothing contradicts
    GCAT's "exploded", and the picture said "No disagreement between the catalogs is recorded"
    under a page that says SATCAT still lists it in orbit (Ariane H8, NORAD 16615)."""
    row = {**ISS, "canonical_status": "DECAYED", "object_type": "ROCKET_BODY",
           "decay_date": dt.date(1986, 11, 13), "gcat_decay_keys": ["S25544"],
           "claims": [_claim("gcat", "status", "E"),
                      _claim("gcat", "decay_date", "1986 Nov 13 1940"),
                      _claim("satcat", "object_type", "R/B")]}
    head = entity_head.satellite_head(row, ORIGIN, SITE)
    said = "It broke up in orbit on 1986-11-13, and SATCAT still lists it in orbit."
    assert said in head.description
    assert (head.card.note, head.card.disagrees) == ("SATCAT still lists it in orbit", True)
    # and with the two names it has in the catalogs, which took the place of that on the picture
    row["claims"] += [_claim("gcat", "name", "Ariane H8 S/N T11"),
                      _claim("satcat", "name", "ARIANE 1 R/B")]
    head = entity_head.satellite_head(row, ORIGIN, SITE)
    assert said in head.description
    assert head.card.note == (
        "SATCAT still lists it in orbit, and the catalogs disagree on its name")


@pytest.mark.parametrize("status, gcat, satcat, resolved, sentence", [
    # SATCAT has these as decayed too, and no date, so GCAT's doubt about its own stands
    ("R?", "2023?", None, dt.date(2023, 1, 1), "It reentered in 2023 (uncertain in GCAT)."),
    ("R?", "2023", None, dt.date(2023, 1, 1), "It reentered in 2023."),
    ("R", "1966 Jun", None, dt.date(1966, 6, 1), "It reentered in June 1966."),
    ("L", "1966 Jun?", None, dt.date(1966, 6, 1), "It landed in June 1966 (uncertain in GCAT)."),
    ("TX", "2023?", None, dt.date(2023, 1, 1),
     "It is no longer in orbit (2023, uncertain in GCAT)."),
    ("F", "1966 Jun", None, dt.date(1966, 6, 1),
     "It is no longer in orbit (June 1966 in the catalogs)."),
    # SATCAT gives the day that GCAT does not
    ("R", "1966 Jan", "1966-01-30", dt.date(1966, 1, 30), "It reentered on 1966-01-30."),
    ("R", "1966 Jan", "1966-01-01", dt.date(1966, 1, 1), "It reentered on 1966-01-01."),
    ("R?", "1966 Jan 30?", "1966-01-30", dt.date(1966, 1, 30), "It reentered on 1966-01-30."),
])
def test_a_date_is_said_no_more_exactly_than_a_catalog_gives_it(status, gcat, satcat, resolved,
                                                                sentence):
    description = _description(_gone(status, gcat, satcat, resolved))
    assert sentence in description
    assert ("-01-01" in description) is ("-01-01" in sentence)
    assert "disagree" not in description


def test_an_object_that_is_gone_without_a_date_has_no_date():
    for status, sentence in (("R", "It reentered."), ("L", "It landed."),
                             ("E", "It broke up in orbit."), (None, "It is no longer in orbit.")):
        assert f" {sentence} " in _description(_gone(status, None, None, None)), status


VOYAGER = {**ISS, "satellite_id": 10321, "norad_id": 10321, "cospar_id": "1977-084A",
           "canonical_name": "Voyager 77-2", "launch_date": dt.date(1977, 9, 5),
           "canonical_status": "INACTIVE",
           "claims": [_claim("gcat", "name", "Voyager  77-2"),
                      _claim("satcat", "name", "VOYAGER 1")]}


def test_the_name_people_know_stands_beside_the_catalogs_own():
    head = entity_head.satellite_head(VOYAGER, ORIGIN, SITE)
    assert head.description.startswith(
        "Voyager 77-2 (NORAD 10321, COSPAR 1977-084A) is a payload launched on 1977-09-05 and "
        "owned by NASA. Also cataloged as VOYAGER 1. Status: inactive.")
    # said better than "The catalogs disagree on its name."
    assert "disagree" not in head.description
    assert head.jsonld["about"]["name"] == "Voyager 77-2"
    assert head.jsonld["about"]["alternateName"] == "VOYAGER 1"
    # the other disagreements stay
    claims = [*VOYAGER["claims"], _claim("satcat", "status", "+"), _claim("gcat", "status", "D")]
    assert "The catalogs disagree on its status." in _description({**VOYAGER, "claims": claims})


def test_a_curated_name_leaves_two_names_to_give():
    row = {**VOYAGER, "canonical_name": "Hubble Space Telescope",
           "claims": [_claim("gcat", "name", "Space Telescope"), _claim("satcat", "name", "HST"),
                      _claim("ucs", "name", "Hubble (HST, Space Telescope, 1990-037B)")]}
    head = entity_head.satellite_head(row, ORIGIN, SITE)
    assert " Also cataloged as HST and Space Telescope. " in head.description
    assert head.jsonld["about"]["alternateName"] == ["HST", "Space Telescope"]


def test_one_name_written_two_ways_is_not_given_twice():
    for shown, other in (("ISS (Zarya)", "ISS (ZARYA)"), ("NOAA-19", "NOAA 19"),
                         ("Starlink 30042", "STARLINK-30042")):
        row = {**ISS, "canonical_name": shown, "claims": [_claim("satcat", "name", other)]}
        head = entity_head.satellite_head(row, ORIGIN, SITE)
        assert "Also cataloged" not in head.description, other
        assert "alternateName" not in head.jsonld["about"], other
    # what stands in brackets can be the name people know
    row = {**ISS, "canonical_name": "Intelsat 1",
           "claims": [_claim("satcat", "name", "INTELSAT 1 (EARLY BIRD)")]}
    assert "Also cataloged as INTELSAT 1 (EARLY BIRD)." in _description(row)


def test_an_owner_is_called_what_its_own_page_calls_it():
    head = entity_head.satellite_head(
        {**ISS, "operator_name": "Zhongguo Weixing Wangluo Jituan YG"}, ORIGIN, SITE)
    assert "owned by China Satellite Network Group" in head.description
    assert head.jsonld["mentions"]["name"] == "China Satellite Network Group"
    assert head.card.line == "payload · China Satellite Network Group"


def test_a_joint_satellite_names_its_partners():
    """Only GCAT names partners, and not always all: it has no Canadian agency for the Webb."""
    joint = {**ISS, "partners": ["European Space Agency"]}
    assert "owned by NASA with European Space Agency (as GCAT lists them). " in _description(joint)
    assert "owned by NASA with European Space Agency and Alpha (as GCAT lists them). " in (
        _description({**joint, "partners": ["European Space Agency", "Alpha"]}))
    head = entity_head.satellite_head(joint, ORIGIN, SITE)
    assert head.card.line == "payload · NASA with European Space Agency"  # no room for the note
    assert head.jsonld["mentions"]["name"] == "NASA"


def test_an_owner_that_gcat_is_unsure_of_is_not_stated_as_a_fact():
    """GCAT writes "NROC?" for an owner it is not sure of. The code matched without the mark, and
    the page said "owned by National Reconnaissance Office" with nothing beside it."""
    def owned(value, **over):
        claims = [{"source": "gcat", "source_key": "S25544", "attribute": "owner", "value": value},
                  {"source": "satcat", "source_key": "25544", "attribute": "owner", "value": "US?"}]
        return entity_head.satellite_head({**ISS, "claims": claims, **over}, ORIGIN, SITE)
    doubtful = owned("NASA?")
    assert "owned by NASA (uncertain in GCAT). " in doubtful.description
    assert doubtful.card.line == "payload · NASA (uncertain in GCAT)"
    assert "owned by NASA. " in owned("NASA").description
    assert "with European Space Agency (one of them uncertain in GCAT). " in owned(
        "NASA/ESA?", partners=["European Space Agency"]).description
    # GCAT's code matched no organisation, and the owner shown is SATCAT's country
    fallen = owned("NIXX?", operator_name="United States", operator_class=None)
    assert "cataloged under United States. " in fallen.description


def test_a_satellite_that_left_the_station_was_not_launched_in_1998():
    """The catalogs give every satellite released from the ISS the station's own launch date."""
    cubesat = {**ISS, "canonical_name": "LEOPARD", "cospar_id": "1998-067YD", "norad_id": 67687,
               "canonical_status": "DECAYED", "decay_date": dt.date(2026, 11, 3)}
    head = entity_head.satellite_head(cubesat, ORIGIN, SITE)
    assert ("is a payload released from the International Space Station and owned by NASA. "
            in head.description)
    assert "1998-11-20" not in head.description
    facts = {f.label: (f.value, f.unit) for f in head.card.facts}
    assert facts["Released"] == ("ISS", "from the station")
    assert not {"Launched", "In orbit for"} & set(facts)
    assert "launched on 1998-11-20" in _description(ISS)  # the station itself


def test_a_country_or_a_placeholder_does_not_own_a_satellite():
    """Audit 2026-12-22 (api.A8): SATCAT's owner codes are mostly countries, and one of them is
    "To Be Determined". The class is set for every real organisation."""
    country = entity_head.satellite_head(
        {**ISS, "operator_name": "United States", "operator_class": None}, ORIGIN, SITE)
    assert ("is a payload launched on 1998-11-20 and cataloged under United States. "
            in country.description)
    assert "owned by" not in country.description and "mentions" not in country.jsonld
    for placeholder in ("To Be Determined", "Unknown"):
        head = entity_head.satellite_head(
            {**ISS, "operator_name": placeholder, "operator_class": None}, ORIGIN, SITE)
        assert "is a payload launched on 1998-11-20. Status: active." in head.description
        assert placeholder not in head.description and "mentions" not in head.jsonld
    assert entity_head.satellite_head(ISS, ORIGIN, SITE).jsonld["mentions"] == {
        "@type": "Organization", "name": "NASA", "url": f"{ORIGIN}/operators/3"}


def test_a_predicted_reentry_is_said_with_the_age_of_the_prediction():
    row = {**ISS, "predicted_date": dt.date(2027, 1, 5),
           "msg_epoch": dt.datetime(2026, 12, 16, 23, 30, tzinfo=dt.UTC)}
    # web/src/__tests__/resolver.test.tsx pins the card's line to the same words
    sentence = "Space-Track predicts reentry on January 5, 2027 (prediction issued December 16)."
    assert f" Status: active. {sentence}" in _description(row)
    # the day in UTC, whatever time zone the database session answers in
    elsewhere = row["msg_epoch"].astimezone(dt.timezone(dt.timedelta(hours=5)))
    assert sentence in _description({**row, "msg_epoch": elsewhere})
    assert "Space-Track predicts reentry on January 5, 2027. " in _description(
        {**row, "msg_epoch": None, "operator_name": None, "launch_date": None, "cospar_id": None})
    assert "predicts" not in _description({**row, "canonical_status": "DECAYED"})


def test_catalog_disagreements_are_named_with_the_resolver_badge_rules():
    claims = [
        {"attribute": "status", "source": "satcat", "value": "+", "source_key": "25544"},
        {"attribute": "status", "source": "gcat", "value": "D", "source_key": "S25544"},
        {"attribute": "decay_date", "source": "satcat", "value": "2020-01-01",
         "source_key": "25544"},
        {"attribute": "decay_date", "source": "gcat", "value": "2020 Jan  3",
         "source_key": "S25544"},
        # names that differ only in case are not a disagreement (satellites._conflict_key)
        {"attribute": "name", "source": "satcat", "value": "ISS (ZARYA)", "source_key": "25544"},
        {"attribute": "name", "source": "gcat", "value": "Iss (Zarya)", "source_key": "S25544"},
    ]
    row = {**ISS, "claims": claims, "gcat_decay_keys": ["S25544"]}
    assert "The catalogs disagree on its decay date and status." in (
        entity_head.satellite_head(row, ORIGIN, SITE).description)
    # a GCAT date on a key that did not end in a decay is a phase end, not a rival decay date
    row = {**row, "gcat_decay_keys": []}
    assert "The catalogs disagree on its status." in (
        entity_head.satellite_head(row, ORIGIN, SITE).description)


def test_a_satellite_head_is_written_into_the_shell():
    head = entity_head.satellite_head(ISS, ORIGIN, SITE)
    html, status = seo.render_head(SHELL, "/resolver/007", "utm_source=x", ROUTES, head)
    h = _head(html)
    assert status == 200
    assert h["title"] == h["og:title"] == "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal"
    assert h["description"] == h["twitter:description"]
    assert html_mod.unescape(h["description"]) == head.description
    # the canonical is the entity's own path, whatever spelling of the id was asked for
    assert h["canonical"] == h["og:url"] == f"{ORIGIN}/resolver/7"
    assert h["marker"] == "/resolver/007"
    assert h["robots"] is None
    ld = _jsonld(html)
    assert ld["@type"] == "WebPage" and ld["url"] == f"{ORIGIN}/resolver/7"
    assert ld["isPartOf"] == {"@id": f"{ORIGIN}/#website"}
    assert ld["about"]["identifier"] == [
        {"@type": "PropertyValue", "propertyID": "NORAD", "value": "25544"},
        {"@type": "PropertyValue", "propertyID": "COSPAR", "value": "1998-067A"}]
    assert ld["mentions"]["url"] == f"{ORIGIN}/operators/3"
    # crawlers that run no script read the entity's heading and description in #root
    assert "<h1>ISS (ZARYA) (NORAD 25544)</h1>" in html


def test_every_value_is_escaped_in_the_head_and_the_json_ld():
    evil = r'\1\u</script><script>alert(1)</script>"&<b>'  # what a pattern would replace, too
    head = entity_head.satellite_head(
        {**ISS, "canonical_name": evil, "operator_name": evil,
         "claims": [_claim("satcat", "name", f"{evil} 2")]}, ORIGIN, SITE)
    html, _ = seo.render_head(SHELL, "/resolver/7", "", ROUTES, head)
    assert "<script>alert(1)" not in html
    assert html.count("</script>") == 1  # the JSON-LD's own end tag, nothing else
    assert "&lt;/script&gt;" in _head(html)["title"]
    about = _jsonld(html)["about"]  # escaped for HTML, intact as JSON
    assert (about["name"], about["alternateName"]) == (evil, f"{evil} 2")


def test_an_id_that_names_nothing_is_a_404_noindex():
    html, status = seo.render_head(SHELL, "/resolver/999999", "", ROUTES, entity_head.NOT_FOUND)
    h = _head(html)
    assert status == 404
    assert h["robots"] == "noindex" and h["canonical"] is None and h["og:url"] is None
    assert h["title"] == f"Page not found · {SITE}"
    assert h["marker"] == "/resolver/999999"
    assert _jsonld(html) is None


def test_without_an_entity_the_route_head_is_unchanged():
    plain, status = seo.render_head(SHELL, "/resolver/7", "", ROUTES)
    assert (plain, status) == seo.render_head(SHELL, "/resolver/7", "", ROUTES, None)
    assert _head(plain)["title"] == f"Resolver · {SITE}" and _head(plain)["marker"] is None


# ---- operator heads ------------------------------------------------------------------------


def test_an_operator_head_reads_like_the_league_table():
    head = entity_head.operator_head({**SPACEX, "parent_name": "Holding Co"}, ORIGIN, SITE)
    assert head.title == "SpaceX · Satellite operator · Orbital Economy Terminal"
    assert head.description == (
        "SpaceX (US, commercial) owns 9,876 cataloged objects: 7,500 active and 8,000 still in "
        "orbit. Part of Holding Co. From SATCAT, GCAT and Space-Track.")
    assert head.jsonld["about"] == {
        "@type": "Organization", "@id": f"{ORIGIN}/operators/3#organization", "name": "SpaceX",
        "parentOrganization": {"@type": "Organization", "name": "Holding Co"}}
    shell, status = seo.render_head(SHELL, "/operators/3", "", ROUTES, head)
    assert status == 200 and _head(shell)["canonical"] == f"{ORIGIN}/operators/3"


def test_an_operator_with_no_fleet_says_so():
    row = {**SPACEX, "country": None, "fleet_total": 0, "fleet_on_orbit": 0, "fleet_active": 0}
    assert entity_head.operator_description(row).startswith(
        "SpaceX (commercial) owns no cataloged object today.")
    one = {**row, "fleet_total": 1, "fleet_on_orbit": 1, "fleet_active": 1}
    assert entity_head.operator_description(one).startswith(
        "SpaceX (commercial) owns 1 cataloged object: 1 active and 1 still in orbit.")


def test_an_owner_code_is_not_presented_as_a_company():
    """Audit 2026-12-22 (api.A8): an operator without a class is one of SATCAT's owner codes for a
    country, or a placeholder. Its page read "To Be Determined · Satellite operator" and "To Be
    Determined owns 50 cataloged objects", with an Organization of that name in the JSON-LD."""
    code = {**SPACEX, "operator_id": 3089, "canonical_name": "United States", "country": None,
            "operator_class": None, "fleet_total": 966, "fleet_on_orbit": 323, "fleet_active": 126}
    head = entity_head.operator_head(code, ORIGIN, SITE)
    # web/src/__tests__/seo.test.ts pins the client's operatorTitle to the same string
    assert head.title == "United States · Orbital Economy Terminal"
    assert head.description == (
        "966 cataloged objects could be matched only to the SATCAT owner code United States, not "
        "to an operator: 126 active and 323 still in orbit.")
    assert "about" not in head.jsonld
    assert "Organization" not in json.dumps(head.jsonld)
    assert head.jsonld["name"] == head.title and head.canonical_path == "/operators/3089"


def test_an_owner_code_counts_in_words_that_fit():
    code = {**SPACEX, "canonical_name": "Belgium", "country": None, "operator_class": None,
            "fleet_total": 1, "fleet_on_orbit": 0, "fleet_active": 0}
    assert entity_head.operator_description(code) == (
        "1 cataloged object could be matched only to the SATCAT owner code Belgium, not to an "
        "operator: 0 active and 0 still in orbit.")
    assert entity_head.operator_description({**code, "fleet_total": 0}) == (
        "No cataloged object is matched only to the SATCAT owner code Belgium today.")


def test_an_english_name_leads_and_the_catalogs_own_name_stays_findable():
    row = {**SPACEX, "canonical_name": "Zhongguo Weixing Wangluo Jituan YG", "country": "China",
           "operator_class": "civil", "fleet_total": 369, "fleet_on_orbit": 367,
           "fleet_active": 290, "parent_name": "Shanghai Yuanxin Weixing Keji YG"}
    head = entity_head.operator_head(row, ORIGIN, SITE)
    assert head.title == (
        "China Satellite Network Group · Satellite operator · Orbital Economy Terminal")
    assert head.description.startswith(
        "China Satellite Network Group (China, civil) owns 369 cataloged objects: 290 active and "
        "367 still in orbit. Part of Shanghai Spacesail Technologies.")
    about = head.jsonld["about"]
    assert about["name"] == "China Satellite Network Group"
    assert about["alternateName"] == "Zhongguo Weixing Wangluo Jituan YG"
    assert about["parentOrganization"]["name"] == "Shanghai Spacesail Technologies"
    assert "alternateName" not in entity_head.operator_head(SPACEX, ORIGIN, SITE).jsonld["about"]


# ---- the lookup ----------------------------------------------------------------------------


class _StubConn:
    def __init__(self, row, fail=False):
        self.row, self.fail, self.queries, self.closed = row, fail, [], 0

    def cursor(self):
        return self

    def __enter__(self):
        return self

    def __exit__(self, *_):
        pass

    def execute(self, sql, params):
        if self.fail:
            raise psycopg.OperationalError("database is down")
        self.queries.append(params)

    def fetchone(self):
        return self.row

    def close(self):
        self.closed += 1


SAT = "/resolver/:satelliteId?"


def _lookup(pattern, params, conn):
    return entity_head.lookup(pattern, params, ORIGIN, SITE, connect=lambda: conn)


def test_lookup_reads_one_row_by_id_and_closes_its_connection():
    conn = _StubConn(ISS)
    head = _lookup(SAT, {"satelliteId": "7"}, conn)
    assert isinstance(head, entity_head.EntityHead) and head.canonical_path == "/resolver/7"
    assert conn.queries == [(7,)] and conn.closed == 1
    missing = _StubConn(None)
    assert _lookup(SAT, {"satelliteId": "8"}, missing) is entity_head.NOT_FOUND
    assert missing.queries == [(8,), (8,)]  # the card, then the merge log
    op_missing = _StubConn(None)
    assert _lookup("/operators/:operatorId?", {"operatorId": "8"}, op_missing) is (
        entity_head.NOT_FOUND)
    assert op_missing.queries == [(8,)]  # operators are not merged: no second read


def test_a_merged_satellite_id_moves_to_its_survivor():
    class Merged(_StubConn):
        def execute(self, sql, params):
            super().execute(sql, params)
            self.row = {"satellite_id": 9} if "merge_log" in sql else None

    assert _lookup(SAT, {"satelliteId": "8"}, Merged(None)) == entity_head.Moved("/resolver/9")


def test_the_lookup_connection_is_time_limited(monkeypatch):
    seen = {}

    def fake_get_conn(**kwargs):
        seen.update(kwargs)
        return _StubConn(ISS)

    monkeypatch.setattr(entity_head, "get_conn", fake_get_conn)
    entity_head._connect()
    assert seen == {"connect_timeout": entity_head.CONNECT_TIMEOUT_S,
                    "options": f"-c statement_timeout={entity_head.STATEMENT_TIMEOUT_MS}"}


def test_lookup_refuses_ids_that_are_not_plain_numbers_without_a_query():
    conn = _StubConn(ISS)
    for raw in ("abc", "-1", "1e3", "0x10", "²", "1" * 19):
        assert _lookup(SAT, {"satelliteId": raw}, conn) is entity_head.NOT_FOUND, raw
    assert conn.queries == []


def test_lookup_leaves_other_routes_and_bare_lists_to_the_route_head():
    conn = _StubConn(ISS)
    assert _lookup(SAT, {}, conn) is None
    assert _lookup("/buses/:slug?", {"kind": "bus"}, conn) is None
    assert _lookup("/review/:caseId?", {"caseId": "1"}, conn) is None
    assert conn.queries == []


def test_a_database_error_falls_back_to_the_route_head():
    assert _lookup(SAT, {"satelliteId": "7"}, _StubConn(None, fail=True)) is None


def test_lookups_are_cached_including_misses(monkeypatch):
    monkeypatch.setattr(cache, "_enabled", True)
    entity_head.clear_cache()
    try:
        conn = _StubConn(ISS)
        first = _lookup(SAT, {"satelliteId": "7"}, conn)
        assert _lookup(SAT, {"satelliteId": "007"}, conn) is first
        missing = _StubConn(None)
        assert _lookup(SAT, {"satelliteId": "8"}, missing) is entity_head.NOT_FOUND
        assert _lookup(SAT, {"satelliteId": "8"}, missing) is entity_head.NOT_FOUND
        assert (conn.queries, missing.queries) == ([(7,)], [(8,), (8,)])
        monkeypatch.setattr(entity_head, "MAX_ENTRIES", 1)
        _lookup(SAT, {"satelliteId": "9"}, _StubConn(ISS))
        assert len(entity_head._cached) == 1
    finally:
        entity_head.clear_cache()


# ---- served by the app ---------------------------------------------------------------------


@pytest.fixture
def client(monkeypatch):
    from api.main import app

    rows = {7: ISS}
    merged = {6: {"satellite_id": 7}}  # 6 was merged into 7

    def connect():
        class Conn(_StubConn):
            def execute(self, sql, params):
                super().execute(sql, params)
                if "merge_log" in sql:
                    self.row = merged.get(params[0])
                elif "FROM satellite s" in sql:
                    self.row = rows.get(params[0])
                else:
                    self.row = SPACEX

        return Conn(None)

    monkeypatch.setattr(entity_head, "_connect", connect)
    return TestClient(app)


@_needs_spa
def test_a_satellite_deep_link_is_served_with_its_own_head(client):
    r = client.get("/resolver/7")
    assert r.status_code == 200
    h = _head(r.text)
    assert h["title"] == "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal"
    assert h["canonical"] == f"{ORIGIN}/resolver/7"
    assert _jsonld(r.text)["about"]["name"] == "ISS (ZARYA)"
    assert r.headers.get("cache-control") == "no-cache"


@_needs_spa
def test_an_operator_deep_link_is_served_with_its_own_head(client):
    r = client.get("/operators/3")
    assert r.status_code == 200
    assert _head(r.text)["title"] == "SpaceX · Satellite operator · Orbital Economy Terminal"


@_needs_spa
def test_a_merged_satellite_301s_to_its_survivor_with_the_query(client):
    r = client.get("/resolver/6?utm_source=x", follow_redirects=False)
    assert r.status_code == 301
    assert r.headers["location"] == "/resolver/7?utm_source=x"


@_needs_spa
def test_a_trailing_slash_is_served_the_entity_head_marked_for_the_bare_path(client):
    # web/src/seo.ts compares the marker with location.pathname ignoring a trailing slash
    r = client.get("/resolver/7/")
    assert r.status_code == 200
    assert _head(r.text)["canonical"] == f"{ORIGIN}/resolver/7"
    assert 'data-entity="/resolver/7"' in r.text


@_needs_spa
def test_the_kind_in_an_address_is_part_of_what_the_page_is_about(client, monkeypatch):
    asked = []
    monkeypatch.setattr(entity_head, "lookup", lambda *a: asked.append(a) and None)
    client.get("/buses/iceye?kind=bus&sort=name")
    client.get("/resolver/7?kind=bus")
    assert asked == [("/buses/:slug?", {"slug": "iceye", "kind": "bus"}, ORIGIN, SITE),
                     (SAT, {"satelliteId": "7"}, ORIGIN, SITE)]


@_needs_spa
def test_an_unknown_or_malformed_id_is_a_404_noindex(client):
    for path in ("/resolver/8", "/resolver/abc", "/operators/x"):
        r = client.get(path)
        assert r.status_code == 404, path
        assert _head(r.text)["robots"] == "noindex", path


@_needs_spa
def test_a_list_view_keeps_its_route_head(client):
    r = client.get("/resolver")
    assert r.status_code == 200
    assert _head(r.text)["title"] == f"Resolver · {SITE}"


@pytest.fixture
def client_without_database(monkeypatch):
    from api.main import app

    monkeypatch.setattr(entity_head, "_connect", lambda: _StubConn(None, fail=True))
    return TestClient(app)


@_needs_spa
def test_the_database_down_serves_the_route_head(client_without_database):
    r = client_without_database.get("/resolver/7")
    assert r.status_code == 200
    assert _head(r.text)["title"] == f"Resolver · {SITE}"


# ---- against a database --------------------------------------------------------------------


@pytest.fixture
def conn(db_conn):
    try:
        yield db_conn
    finally:
        db_conn.row_factory = None
        db_conn.rollback()


class _Borrowed:
    """The test's connection, lent to lookup without letting it close it."""

    def __init__(self, conn):
        self._conn = conn

    def cursor(self):
        return self._conn.cursor()

    def close(self):
        pass


@pytest.mark.db
def test_heads_from_the_lookup_statements_against_a_seeded_graph(conn):
    with conn.cursor() as cur:
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
                    "VALUES ('test', 'entity-head', now(), now(), 'ok') RETURNING ingest_run_id")
        run = cur.fetchone()[0]
        cur.execute(
            "INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, "
            "launch_date) VALUES (990000501, '2026-999A', 'TEST HEADSAT', 'PAYLOAD', "
            "'2026-01-02') RETURNING satellite_id")
        sat = cur.fetchone()[0]
        cur.execute("INSERT INTO satellite_status_history (satellite_id, canonical_status, "
                    "observed_at, source) VALUES (%s, 'ACTIVE', now(), 'satcat')", (sat,))
        cur.execute("INSERT INTO operator (canonical_name, country, operator_class) "
                    "VALUES ('Test Head Operator', 'US', 'commercial') RETURNING operator_id")
        op = cur.fetchone()[0]
        cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, "
                    "valid_from, source) VALUES (%s, %s, 'owner', '2026-01-01', 'test')",
                    (sat, op))
        # two partners, of which one has since become the owner
        cur.execute("INSERT INTO operator (canonical_name, operator_class) VALUES "
                    "('Test Head Partner', 'civil') RETURNING operator_id")
        cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, valid_from, "
                    "valid_to, source) VALUES (%s, %s, 'partner', '2026-01-01', NULL, 'test'), "
                    "(%s, %s, 'partner', '2026-01-01', '2026-02-01', 'test')",
                    (sat, cur.fetchone()[0], sat, op))
        cur.execute("INSERT INTO status_mapping (source, source_value, canonical_status) VALUES "
                    "('satcat', 'Xtest+', 'ACTIVE'), ('gcat', 'Xtest-', 'INACTIVE')")
        seed_claim(cur, sat, "satcat", "status", "Xtest+", run, key="990000501")
        seed_claim(cur, sat, "gcat", "status", "Xtest-", run, key="S990000501")
        cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
    conn.row_factory = dict_row

    head = entity_head.lookup(SAT, {"satelliteId": str(sat)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn))
    assert head.title == "TEST HEADSAT (NORAD 990000501) · Orbital Economy Terminal"
    assert head.description.startswith(
        "TEST HEADSAT (NORAD 990000501, COSPAR 2026-999A) is a payload launched on 2026-01-02 "
        "and owned by Test Head Operator with Test Head Partner (as GCAT lists them). "
        "Status: active. The catalogs disagree on its status.")

    head = entity_head.lookup("/operators/:operatorId?", {"operatorId": str(op)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn))
    assert head.description.startswith(
        "Test Head Operator (US, commercial) owns 1 cataloged object: 1 active and 1 still in "
        "orbit.")

    with conn.cursor() as cur:
        cur.execute("SELECT coalesce(max(satellite_id), 0) + 1000 AS id FROM satellite")
        missing = cur.fetchone()["id"]
    assert entity_head.lookup(SAT, {"satelliteId": str(missing)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn)) is entity_head.NOT_FOUND

    # merged twice (missing -> missing+1 -> sat), with a link row that is not a merge: the
    # survivor at the end of the chain that still exists
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO merge_log (surviving_id, merged_id, rule_fired) VALUES "
            "(%(a)s, %(a)s, 'link'), (%(b)s, %(a)s, 'test'), (%(s)s, %(b)s, 'test')",
            {"a": missing, "b": missing + 1, "s": sat})
    assert entity_head.lookup(SAT, {"satelliteId": str(missing)}, ORIGIN, SITE,
                              connect=lambda: _Borrowed(conn)) == (
        entity_head.Moved(f"/resolver/{sat}"))


@pytest.mark.db
def test_the_lookup_reads_the_other_name_the_owner_class_and_the_prediction(conn):
    today = dt.datetime.now(dt.UTC).date()
    soon, yesterday = today + dt.timedelta(days=20), today - dt.timedelta(days=1)
    sats = {}
    with conn.cursor() as cur:
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
                    "VALUES ('spacetrack', 'decay_60day', now(), now(), 'ok') "
                    "RETURNING ingest_run_id")
        run = cur.fetchone()[0]
        cur.execute("INSERT INTO operator (canonical_name) VALUES ('Test Head Country') "
                    "RETURNING operator_id")
        country = cur.fetchone()[0]
        for case, norad, predicted, decayed in (("soon", 990000511, soon, None),
                                                ("passed", 990000512, yesterday, None),
                                                ("down", 990000513, soon, yesterday)):
            cur.execute("INSERT INTO satellite (norad_id, canonical_name, object_type, decay_date) "
                        "VALUES (%s, 'Test Head 77-2', 'PAYLOAD', %s) RETURNING satellite_id",
                        (norad, decayed))
            sats[case] = sat = cur.fetchone()[0]
            cur.execute("INSERT INTO satellite_operator (satellite_id, operator_id, role, "
                        "valid_from, source) VALUES (%s, %s, 'owner', '2026-01-01', 'test')",
                        (sat, country))
            seed_claim(cur, sat, "satcat", "name", "TEST HEAD 1", run, key=str(norad))
            cur.execute("INSERT INTO raw_spacetrack_decay_prediction (norad_cat_id, msg_epoch, "
                        "decay_date, payload, ingest_run_id) VALUES (%s, now(), %s, '{}', %s)",
                        (norad, predicted, run))
    conn.row_factory = dict_row

    def description(case):
        return entity_head.lookup(SAT, {"satelliteId": str(sats[case])}, ORIGIN, SITE,
                                  connect=lambda: _Borrowed(conn)).description

    assert description("soon").startswith(
        "Test Head 77-2 (NORAD 990000511) is a payload cataloged under Test Head Country. Also "
        f"cataloged as TEST HEAD 1. Space-Track predicts reentry on {soon:%B} {soon.day}, "
        f"{soon.year} (prediction issued {today:%B} {today.day}).")
    assert "Also cataloged as TEST HEAD 1." in description("passed")
    assert "predicts" not in description("passed")
    assert "predicts" not in description("down")


@pytest.mark.db
def test_the_lookup_connection_carries_its_statement_timeout(db_conn):
    conn = entity_head._connect()
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW statement_timeout")
            assert cur.fetchone()["statement_timeout"] == (
                f"{entity_head.STATEMENT_TIMEOUT_MS}ms")
    finally:
        conn.close()
