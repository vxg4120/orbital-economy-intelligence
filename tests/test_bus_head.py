"""The heads of the pages under /buses (api/bus_head.py): a company that builds satellites, a model
of satellite bus.

The pure tests write a head from figures as the views give them; the db tests plant a few satellites
with their makers in a rolled-back transaction and ask for their pages by address, as the app does.
"""

import datetime as dt
import html as html_mod
import json
import re
from decimal import Decimal

import pytest
from fastapi import HTTPException
from psycopg.rows import dict_row

from api import bus_head, entity_head, seo, share_card, sitemap
from api.routers import buses

ROUTES = seo.load_routes()
ORIGIN, SITE = ROUTES.origin, ROUTES.site_name
SHELL = """<!doctype html>
<html><head>
    <title>Orbital Economy Terminal</title>
    <meta name="description" content="root description" />
    <link rel="canonical" href="https://orbital.vibcreates.com/" />
    <meta property="og:image" content="https://orbital.vibcreates.com/og.png" />
  </head><body><div id="root"></div></body></html>
"""

# a row of v_bus_benchmarks_manufacturer, and one of v_bus_benchmarks_bus
HUGHES = {
    "slug": "hec", "name": "HEC", "manufacturer_group_code": "HEC",
    "manufacturer_country": "United States", "fleet_total": 1194, "fleet_on_orbit": 150,
    "fleet_active": 6, "decayed_count": 1044, "decayed_share_pct": Decimal("87.4"),
    "lifetime_n": 1040, "median_lifetime_years": Decimal("12.25"),
    "tto_n": 7, "median_days_to_operational": 72.5,
    "sk_n": 5, "station_keeping_share_pct": Decimal("80.0"),
}
CUBESAT = {
    "slug": "cubesat-3u", "name": "Cubesat 3U", "primary_manufacturer": "Planet",
    "manufacturer_count": 270, "fleet_total": 1536, "fleet_on_orbit": 457, "fleet_active": 391,
    "decayed_count": 0, "decayed_share_pct": Decimal("0.0"), "lifetime_n": 0,
    "median_lifetime_years": None, "tto_n": 0, "median_days_to_operational": None,
    "sk_n": 0, "station_keeping_share_pct": None,
}
HS_601 = {"slug": "hs-601", "name": "HS-601", "fleet_total": 1, "fleet_on_orbit": 0}


def _maker(archived=None, full_name="Hughes Electronics Corp.", parts=(HS_601,), other=None,
           **figures):
    return {"kind": "manufacturer", "path": "/buses/hec", "figures": {**HUGHES, **figures},
            "archived": archived, "full_name": full_name, "parts": list(parts), "other": other}


def _bus(archived=None, parts=(), path="/buses/cubesat-3u", other=None, **figures):
    return {"kind": "bus", "path": path, "figures": {**CUBESAT, **figures}, "archived": archived,
            "full_name": None, "parts": list(parts), "other": other}


AUGUST = {"last_published_month": "2026-08-01", "methodology_version": "1.6"}


# ---- what it says ---------------------------------------------------------------------------


def test_a_page_is_called_what_it_is_about():
    head = bus_head.head(_maker(), ORIGIN, SITE)
    assert (head.title, head.name) == ("HEC · Satellite manufacturer · Orbital Economy Terminal", "HEC")
    head = bus_head.head(_bus(), ORIGIN, SITE)
    assert (head.title, head.name) == ("Cubesat 3U · Satellite bus · Orbital Economy Terminal",
                                       "Cubesat 3U")


def test_a_maker_that_nobody_names_is_no_company():
    """GCAT files what it does not know the maker of under "Unknown (US)"."""
    row = _maker(name="Unknown (US)", full_name=None)
    head = bus_head.head(row, ORIGIN, SITE)
    # web/src/seo.ts busTitle writes the same (web/src/__tests__/seo.test.ts)
    assert head.title == "Unknown (US) · Satellites without a named maker · Orbital Economy Terminal"
    assert bus_head.lead(row) == ("1,194 cataloged payloads whose maker GCAT lists as unknown "
                                  "(United States): 6 active and 150 still in orbit.")
    assert bus_head.lead(_maker(name="Unknown", full_name=None, manufacturer_country=None)
                         ).startswith("1,194 cataloged payloads whose maker GCAT lists as unknown: 6 ")
    assert "about" not in head.jsonld
    assert (head.card.status, head.card.line) == ("Satellites without a named maker", "United States")
    for name in ("Unknown (US)", "Unknown (I-EU)", "Unknown"):
        assert buses.unnamed(name), name
    for name in ("Unknown Worlds", "The Unknown (US)", "UNK", "", None):
        assert not buses.unnamed(name), name


def test_a_model_is_by_no_maker_that_nobody_names():
    for many in (1, 3):
        row = _bus(name="Adv ORION", primary_manufacturer="Unknown (US)", manufacturer_count=many)
        assert bus_head.lead(row).startswith("Adv ORION is a satellite bus, with 1,536 ")
        assert bus_head.head(row, ORIGIN, SITE).card.line == ""


def test_nor_does_it_count_as_one():
    parts = [{**HS_601, "name": name} for name in ("Unknown (US)", "Boeing", "Unknown")]
    row = _bus(name="HS-376", primary_manufacturer="Boeing", manufacturer_count=3, parts=parts)
    assert bus_head.lead(row).startswith("HS-376 is a satellite bus by Boeing, with ")
    assert bus_head.head(row, ORIGIN, SITE).card.line == "by Boeing"
    row["figures"]["manufacturer_count"] = 5
    assert "from 3 manufacturers, most often Boeing" in bus_head.lead(row)


def test_a_description_promises_only_figures_that_there_are():
    def tail(**figures):
        row = _maker(full_name=None, manufacturer_country=None, fleet_total=8, **figures)
        return bus_head.bus_description(row).removeprefix(bus_head.lead(row)).strip()

    none = {"median_lifetime_years": None, "median_days_to_operational": None,
            "station_keeping_share_pct": None}
    assert tail() == "Lifetime, time to operational and station-keeping, from public catalogs."
    assert tail(**{**none, "median_lifetime_years": 3.1}) == "Lifetime, from public catalogs."
    assert tail(**{**none, "median_days_to_operational": 40, "station_keeping_share_pct": 0}) == (
        "Time to operational and station-keeping, from public catalogs.")
    assert tail(**none) == ""


@pytest.mark.parametrize("row, said", [
    (_maker(), "HEC (Hughes Electronics Corp., United States) built 1,194 cataloged payloads: 6 "
               "active and 150 still in orbit."),
    (_maker(full_name=None), "HEC (United States) built 1,194 cataloged payloads: 6 active and 150 "
                             "still in orbit."),
    (_maker(full_name=None, manufacturer_country=None, fleet_total=1, fleet_on_orbit=1),
     "HEC built 1 cataloged payload: 6 active and 1 still in orbit."),
    # hundreds build a size of cubesat, and it is named after none of them
    (_bus(), "Cubesat 3U is a satellite bus from 270 manufacturers, most often Planet, with 1,536 "
             "cataloged payloads: 391 active and 457 still in orbit."),
    (_bus(name="A2100", primary_manufacturer="Lockheed Martin", manufacturer_count=1),
     "A2100 is a satellite bus by Lockheed Martin, with 1,536 cataloged payloads: 391 active and "
     "457 still in orbit."),
    (_bus(name="A2100", primary_manufacturer=None, manufacturer_count=0),
     "A2100 is a satellite bus, with 1,536 cataloged payloads: 391 active and 457 still in orbit."),
    (_bus(AUGUST, name="Saman", primary_manufacturer="ISRC", manufacturer_count=1, fleet_total=1,
          fleet_on_orbit=0, fleet_active=0),
     "As last published in August 2026, and no longer current: Saman is a satellite bus by ISRC, "
     "with 1 cataloged payload: 0 active and 0 still in orbit."),
])
def test_the_fleet_is_said_in_a_sentence(row, said):
    assert bus_head.lead(row) == said
    # a search result shows some 160 characters: the facts come first and whole
    described = bus_head.bus_description(row)
    assert described.startswith(said)
    assert described == said or len(described) <= 160


def test_the_figures_are_the_pages_with_their_denominators():
    assert bus_head.facts(HUGHES) == [
        ("Cataloged payloads", "1,194"), ("Still in orbit", "150"), ("Active in the catalogs", "6"),
        ("Decayed", "1,044 (87.4%)"),
        ("Median lifetime of those that decayed", "12.3 years, over 1,040 with both dates"),
        # 72.5 is 73 on the page, and 72 to Python
        ("Median time from launch to operational", "73 days, over 7 tracked since launch"),
        ("Station-keeping share", "80.0%, of 5 active ones with orbit data")]
    # what no satellite qualifies for is not said, and the archive has its numbers from JSON
    assert bus_head.facts(CUBESAT) == [
        ("Cataloged payloads", "1,536"), ("Still in orbit", "457"),
        ("Active in the catalogs", "391")]
    stored = json.loads(json.dumps(HUGHES, default=float))
    assert bus_head.facts(stored) == bus_head.facts(HUGHES)


def test_a_reader_without_script_gets_the_figures_and_the_way_on():
    body = bus_head.head(_maker(), ORIGIN, SITE).body
    assert body.startswith("<h1>HEC</h1>\n<p>HEC (Hughes Electronics Corp., United States) built ")
    assert "<li>Decayed: 1,044 (87.4%)</li>" in body
    assert ('<h2>Bus models</h2>\n<ul><li><a href="/buses/hs-601?kind=bus">HS-601</a>: 1 payload, 0 '
            "in orbit</li></ul>") in body
    assert '<a href="/buses?kind=manufacturer">Every manufacturer</a>' in body
    maker = {"slug": "plan", "name": "Planet", "fleet_total": 1200, "fleet_on_orbit": 1100}
    body = bus_head.head(_bus(parts=[maker]), ORIGIN, SITE).body
    assert ('<h2>Manufacturers</h2>\n<ul><li><a href="/buses/plan?kind=manufacturer">Planet</a>: '
            "1,200 payloads, 1,100 in orbit</li></ul>") in body
    assert '<a href="/buses?kind=bus">Every bus model</a>' in body
    alone = bus_head.head(_bus(), ORIGIN, SITE).body
    assert "<h2>" not in alone and "its own page" not in alone
    # a size of cubesat has some 270 makers
    for makers, said in ((15, None), (16, "These are the 15 with the largest fleets, of 16.")):
        body = bus_head.head(_bus(parts=[maker] * makers), ORIGIN, SITE).body
        assert body.count(">Planet</a>") == 15 and ("largest" in body) == bool(said)
        assert said is None or f"</ul>\n<p>{said}</p>" in body
    # 29 slugs are those of a company and of a bus
    body = bus_head.head(_maker(other={"slug": "hec", "name": "HE&C"}), ORIGIN, SITE).body
    assert ('<p>The bus model <a href="/buses/hec?kind=bus">HE&amp;C</a> has its own page.</p>'
            ) in body
    body = bus_head.head(_bus(other={"slug": "cubesat-3u", "name": "C3"}), ORIGIN, SITE).body
    assert 'The manufacturer <a href="/buses/cubesat-3u?kind=manufacturer">C3</a> has' in body


def test_a_company_is_an_organisation_and_a_bus_a_thing():
    ld = bus_head.head(_maker(), ORIGIN, SITE).jsonld
    assert (ld["@type"], ld["url"]) == ("WebPage", f"{ORIGIN}/buses/hec")
    assert ld["about"] == {"@type": "Organization", "@id": f"{ORIGIN}/buses/hec#organization",
                           "name": "HEC", "alternateName": "Hughes Electronics Corp."}
    assert "alternateName" not in bus_head.head(_maker(full_name=None), ORIGIN, SITE).jsonld["about"]
    assert bus_head.head(_bus(), ORIGIN, SITE).jsonld["about"] == {
        "@type": "Thing", "@id": f"{ORIGIN}/buses/cubesat-3u#bus", "name": "Cubesat 3U"}


def test_what_the_catalogs_call_it_is_text_wherever_it_stands():
    name = '</script><b>"A&B"'
    part = {**HS_601, "name": name}
    row = _maker(name=name, full_name=name, parts=[part])
    page, _ = seo.render_head(SHELL, "/buses/hec", "", ROUTES, bus_head.head(row, ORIGIN, SITE))
    assert page.count("</script>") == page.count("<script") == 1 and "<b>" not in page
    assert html_mod.unescape(re.search("<title>(.*?)</title>", page)[1]).startswith(name)


def test_its_card_has_the_fleet_and_who_builds_it():
    def shown(card):
        return card.title, card.status, card.line, [(f.value, f.unit) for f in card.facts], card.note

    assert shown(bus_head.head(_maker(), ORIGIN, SITE).card) == (
        "HEC", "Satellite manufacturer", "United States · Hughes Electronics Corp.",
        [("1,194", "payloads"), ("150", "today"), ("6", "in the catalogs")],
        "Median of 7 satellites: operational 73 days after launch")
    # one satellite is no median
    few = bus_head.head(_maker(tto_n=4), ORIGIN, SITE).card
    assert few.note == "Fleet counted from one resolved record per satellite"
    card = bus_head.head(_bus(), ORIGIN, SITE).card
    assert shown(card) == (
        "Cubesat 3U", "Satellite bus", "from 270 manufacturers, most often Planet",
        [("1,536", "payloads"), ("457", "today"), ("391", "in the catalogs")],
        "Fleet counted from one resolved record per satellite")
    assert card.figure == share_card.Fleet(391, 66, 1079)
    # figures of August are not those of today
    card = bus_head.head(_bus(AUGUST, fleet_total=1, fleet_on_orbit=1, fleet_active=0), ORIGIN,
                         SITE).card
    assert shown(card)[3:] == (
        [("1", "payload"), ("1", "in August 2026"), ("0", "in August 2026")],
        "Last published in August 2026, no longer current")
    assert "today" not in share_card.alt(card)


@pytest.mark.parametrize("named, key", [
    ({"slug": "spx"}, ("spx", None)),
    ({"slug": "iceye", "kind": "bus"}, ("iceye", "bus")),
    ({"slug": "iceye", "kind": "manufacturer"}, ("iceye", "manufacturer")),
    ({"slug": "iceye", "kind": "satellite"}, ("iceye", None)),  # as the API reads it
    ({"slug": "SPX"}, None), ({"slug": "a b"}, None), ({"slug": "a\x00"}, None),
    ({"slug": "a\n"}, None), ({"slug": "ü"}, None), ({"slug": "a" * 101}, None),
])
def test_an_address_names_a_slug_and_perhaps_a_kind(named, key):
    assert bus_head.key(named) == key


# ---- the address ----------------------------------------------------------------------------


def _render(row, path, query=""):
    return seo.render_head(SHELL, path, query, ROUTES, bus_head.head(row, ORIGIN, SITE))[0]


def test_a_bus_that_shares_its_slug_has_its_kind_in_every_address():
    page = _render(_bus(path="/buses/iceye?kind=bus"), "/buses/iceye", "kind=bus&sort=name&utm_x=1")
    assert (f'<link rel="canonical" href="{ORIGIN}/buses/iceye?kind=bus" '
            'data-entity="/buses/iceye?kind=bus" />') in page
    card = re.search(r'og:image" content="([^"]+)"', page)[1]
    assert re.fullmatch(re.escape(f"{ORIGIN}/og/buses/iceye.png?kind=bus&amp;v=") + "[0-9a-f]{10}", card)


def test_the_head_says_which_address_it_was_written_for():
    """web/src/seo.ts leaves it alone there, and only there."""
    page = _render(_maker(), "/buses/hec", "kind=manufacturer")
    assert (f'href="{ORIGIN}/buses/hec" data-entity="/buses/hec?kind=manufacturer"') in page
    assert f'href="{ORIGIN}/buses/hec" data-entity="/buses/hec"' in _render(_maker(), "/buses/hec")
    page, status = seo.render_head(SHELL, "/buses/no", "kind=bus", ROUTES, seo.NOT_FOUND)
    assert status == 404 and 'data-entity="/buses/no?kind=bus"' in page


# ---- against a database ---------------------------------------------------------------------


def _satellite(cur, norad, maker, name, bus, model, status):
    cur.execute("INSERT INTO satellite (norad_id, canonical_name, object_type) VALUES "
                "(%s, %s, 'PAYLOAD') RETURNING satellite_id", (norad, f"TEST {norad}"))
    sat = cur.fetchone()
    sat = sat["satellite_id"] if isinstance(sat, dict) else sat[0]
    cur.execute("INSERT INTO satellite_status_history (satellite_id, canonical_status, "
                "observed_at, source) VALUES (%s, %s, now(), 'satcat')", (sat, status))
    cur.execute(
        "INSERT INTO satellite_bus (satellite_id, bus_raw, bus_model, bus_slug, "
        "manufacturer_raw, manufacturer_code, manufacturer_codes, manufacturer_org_name, "
        "manufacturer_group_code, manufacturer_name, manufacturer_slug, "
        "manufacturer_country, rollup_source, source_key, ingest_run_id) VALUES "
        "(%s, %s, %s, %s, %s, %s, %s, %s, %s, %s, %s, 'Testland', 'leaf', %s, "
        "(SELECT max(ingest_run_id) FROM ingest_run))",
        (sat, model, model, bus, *[maker.upper()] * 2, [maker.upper()], name, maker.upper(),
         name, maker, f"S{norad}"))


@pytest.fixture
def world(db_conn):
    """Satellites 1 to 5 of ZZ Works (its full name in GCAT's list) on the bus "ZZ Star", the sixth
    on a bus called as ZZ Works' own slug; and one of another company on "ZZ Star"."""
    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
                    "VALUES ('test', 'bus-head', now(), now(), 'ok') RETURNING ingest_run_id")
        run = cur.fetchone()[0]
        cur.execute("INSERT INTO raw_gcat_orgs (code, short_name, name, ingest_run_id) VALUES "
                    "('ZZW', 'ZZ Works', 'ZZ Satellite Works of Test City', %s)", (run,))
        for i, (maker, name, bus, model, status) in enumerate((
                *[("zzw", "ZZ Works", "zz-star", "ZZ Star", "ACTIVE")] * 4,
                ("zzw", "ZZ Works", "zz-star", "ZZ Star", "DECAYED"),
                ("zzw", "ZZ Works", "zzw", "ZZW", "INACTIVE"),
                ("zzo", "ZZ Other", "zz-star", "ZZ Star", "ACTIVE"))):
            _satellite(cur, 990000700 + i, maker, name, bus, model, status)
        cur.execute("INSERT INTO benchmark_slug_alias (kind, old_slug, new_slug, reason) VALUES "
                    "('bus', 'zz-old-star', 'zz-star', 'test')")
        for kind, slug, name, figures in (
                ("bus", "zz-gone", "ZZ Gone", CUBESAT), ("bus", "zzo", "ZZ Gone", CUBESAT),
                # under the name that the company's code has in the live tables
                ("manufacturer", "zz-closed", "ZZ Works", {**HUGHES, "manufacturer_group_code": "ZZW"})):
            cur.execute(
                "INSERT INTO bus_benchmark_snapshots (snapshot_month, kind, slug, display_name, "
                "metrics, methodology_version) VALUES ('2026-08-01', %s, %s, %s, %s, '1.6')",
                (kind, slug, name, json.dumps({k: v for k, v in figures.items() if k not in ("slug", "name")},
                                        default=float)))
        cur.execute("REFRESH MATERIALIZED VIEW mv_latest_satellite_status")
    db_conn.row_factory = dict_row
    try:
        yield db_conn
    finally:
        db_conn.row_factory = None
        db_conn.rollback()


@pytest.fixture
def ask(world):
    class Lent:
        """The test's connection, which lookup must not close."""
        cursor = world.cursor
        close = staticmethod(lambda: None)

    def ask(address):
        path, _, query = address.partition("?")
        m = seo.match(ROUTES, path)
        return entity_head.lookup(m.route.pattern, entity_head.named(m, query), ORIGIN, SITE, Lent)
    return ask


@pytest.mark.db
@pytest.mark.parametrize("address, path, said", [
    ("/buses/zzw", "/buses/zzw", "ZZ Works (ZZ Satellite Works of Test City, Testland) built 6 "
                                 "cataloged payloads: 4 active and 5 still in orbit."),
    ("/buses/zz-star", "/buses/zz-star", "ZZ Star is a satellite bus from 2 manufacturers, most "
     "often ZZ Works, with 6 cataloged payloads: 5 active and 5 still in orbit."),
    # the plain address of a page, if it opens it, whatever the link said
    ("/buses/zzw?kind=manufacturer", "/buses/zzw", "ZZ Works ("),
    ("/buses/zz-star?kind=bus&sort=name", "/buses/zz-star", "ZZ Star is a satellite bus"),
    ("/buses/zzw?kind=bus", "/buses/zzw?kind=bus", "ZZW is a satellite bus by ZZ Works, with 1 "),
    # merged into another, whose page it is
    ("/buses/zz-old-star", "/buses/zz-star", "ZZ Star is a satellite bus"),
    ("/buses/zz-old-star?kind=bus", "/buses/zz-star", "ZZ Star is a satellite bus"),
    # only the archive has it, and once a company has its slug
    ("/buses/zz-gone", "/buses/zz-gone", "As last published in August 2026, and no longer current: "
     "ZZ Gone is a satellite bus from 270 manufacturers"),
    ("/buses/zzo", "/buses/zzo", "ZZ Other (Testland) built 1 cataloged payload: 1 active and 1 "),
    ("/buses/zzo?kind=bus", "/buses/zzo?kind=bus", "As last published in August 2026"),
])
def test_every_address_leads_to_one_page(ask, address, path, said):
    head = ask(address)
    assert head.canonical_path == path
    assert head.description.startswith(said)
    assert ask(head.canonical_path) == head


@pytest.mark.db
def test_the_head_says_what_the_page_shows(ask, world):
    """One number for a fleet, in the search result and on the page."""
    for slug, kind in (("zzw", None), ("zzw", "bus"), ("zz-star", None), ("zz-gone", None),
                       ("zzo", "bus"), ("zz-closed", None)):
        page = buses.detail_payload(world, slug, kind)
        head = ask(f"/buses/{slug}" + (f"?kind={kind}" if kind else ""))
        assert head.name == page["benchmark"]["name"]
        assert f"{page['benchmark']['fleet_total']:,} cataloged payload" in head.description
        for part in page["constituents"]:
            assert f">{part['name']}</a>: {part['fleet_total']} payload" in head.body
        assert head.jsonld["about"].get("alternateName") == page["full_name"]
        assert (page["full_name"] or "") in head.description
        assert ("<h2>" in head.body) == bool(page["constituents"])
        assert ("has its own page" in head.body) == bool(page["also_exists_as"]) == (slug == "zzw")


@pytest.mark.db
def test_what_a_maker_builds_and_who_builds_a_model(world):
    """The parts' own numbers: how many there were, and how many of them have not come down."""
    def parts(slug):
        return [(p["name"], p["fleet_total"], p["fleet_on_orbit"])
                for p in buses.detail_payload(world, slug)["constituents"]]

    with world.cursor() as cur:  # on no bus that anybody names
        _satellite(cur, 990000709, "zzw", "ZZ Works", None, None, "ACTIVE")
    assert parts("zzw") == [("ZZ Star", 5, 4), ("ZZW", 1, 1)]
    assert parts("zz-star") == [("ZZ Works", 5, 4), ("ZZ Other", 1, 1)]
    # the page says how many there are and shows them all when asked, so none is left out here
    with world.cursor() as cur:
        for i in range(16):
            _satellite(cur, 990000710 + i, "zzw", "ZZ Works", f"zz-{i}", f"ZZ {i}", "ACTIVE")
            _satellite(cur, 990000730 + i, f"zz{i}", f"ZZ Maker {i}", "zz-star", "ZZ Star", "ACTIVE")
    assert len(parts("zzw")) == len(parts("zz-star")) == 18


@pytest.mark.db
def test_a_page_without_a_frozen_month_has_an_empty_record(world):
    """One that nobody has is a 404; the page of a new maker said the same of its monthly record."""
    def record(slug, kind=None):
        answer = buses.history_rows(world, slug, kind)
        assert answer["slug"] == slug
        return (answer["kind"], [str(s["snapshot_month"]) for s in answer["snapshots"]],
                *([answer["continued_as"]] if answer["continued_as"] else []))

    assert record("zz-gone") == ("bus", ["2026-08-01"])
    assert record("zz-old-star") == ("bus", [], "zz-star")  # merged before a month was frozen
    assert record("zzw") == ("manufacturer", [])
    assert record("zzw", "bus") == record("zz-star") == ("bus", [])
    for nobody in (("zz-nobody",), ("zz-star", "manufacturer")):
        with pytest.raises(HTTPException) as refused:
            record(*nobody)
        assert refused.value.status_code == 404


@pytest.mark.db
def test_a_name_that_nobody_has_is_no_page(ask):
    for address in ("/buses/zz-nobody", "/buses/zz-star?kind=manufacturer", "/buses/ZZW",
                    "/buses/zz-gone?kind=manufacturer", "/buses/zzw%00"):
        assert ask(address) is seo.NOT_FOUND, address
    assert ask("/buses") is None and ask("/buses?kind=bus") is None  # the lists


@pytest.mark.db
def test_a_company_has_its_full_name_where_that_says_more(world):
    def full(name, listed):
        with world.cursor() as cur:
            cur.execute("UPDATE raw_gcat_orgs SET name = %s, short_name = %s WHERE code = 'ZZW'",
                        (name, listed))
            return buses.full_name(cur, {"manufacturer_group_code": "ZZW", "name": listed})

    assert full("ZZ Satellite Works", "ZZW") == "ZZ Satellite Works"
    for formal in ("ZZ Works", "ZZ Works, Inc.", "ZZ Works Co., Ltd.", "zz-works GmbH", None):
        assert full(formal, "ZZ Works") is None, formal
    for more in ("ZZ Works Seattle", "ZZ Co Works", "ZZ Works Ltd Seattle"):
        assert full(more, "ZZ Works") == more
    with world.cursor() as cur:  # a name that this site gives it, one GCAT does not list, a bus
        assert buses.full_name(cur, {"manufacturer_group_code": "ZZW", "name": "ZZ by hand"}) is None
        assert buses.full_name(cur, {"manufacturer_group_code": "ZZNO", "name": "ZZ No"}) is None
        assert buses.full_name(cur, {"name": "ZZ Star"}) is None
    assert full("Unknown maker (US)", "Unknown (US)") is None  # GCAT's word for nobody


@pytest.mark.db
def test_the_board_can_leave_out_satellites_that_are_not_in_a_catalog_for_sure(world):
    """?state=anchored: one that has a place in a launch, but no number yet, may be another."""
    with world.cursor() as cur:
        cur.execute("UPDATE satellite_bus SET join_rule = 'provisional_slot' WHERE source_key = 'S990000700'")
    for state, fleet in (("all", 6), ("anchored", 5)):
        for group, name, slug in (("manufacturer", "ZZ Works", "zzw"), ("bus", "ZZ Star", "zz-star")):
            board = buses.leaderboard_rows(world, group, "fleet", 1, 50, 0, slug, state)
            assert [r["fleet_total"] for r in board["rows"] if r["name"] == name] == [fleet], state


@pytest.mark.db
def test_the_board_finds_a_maker_by_its_name_in_full(world):
    """It lists GCAT's short names, "HEC", and whoever looked for Hughes found nothing."""
    def board(q, group="manufacturer", min_n=1):
        found = buses.leaderboard_rows(world, group, "fleet", min_n, 50, 0, q)
        assert found["total"] == len(found["rows"])
        return [(r["name"], r.get("found_as")) for r in found["rows"]], found["elsewhere"]

    works = [("ZZ Works", "ZZ Satellite Works of Test City")]
    assert board("works of test CITY ") == (works, None)
    # where the short name shows why it is there, no other is given
    assert board("zz works") == ([("ZZ Works", None)], None)
    assert ("ZZ Works", None) in board("zz ")[0]
    # it has built six
    assert board("works of test city", min_n=6) == (works, None)
    assert board("works of test city", min_n=7) == ([], {"group": "bus", "total": 0})
    # what the other board has
    assert board("zz star") == ([], {"group": "bus", "total": 1})
    assert board("works of test city", "bus") == ([], {"group": "manufacturer", "total": 1})
    assert board("zz nowhere") == ([], {"group": "bus", "total": 0})
    for q in ("zz_works", "zz%works", "wor\\ks", "works_of"):  # each sign stands for itself
        assert board(q) == ([], {"group": "bus", "total": 0}), q
    whole = buses.leaderboard_rows(world, "manufacturer", "fleet", 10**6, 50, 0, " ")
    assert (whole["rows"], whole["elsewhere"]) == ([], None)  # nobody has searched
    # in English, where the pages have an English name for it
    with world.cursor() as cur:
        cur.execute("UPDATE raw_gcat_orgs SET name = 'Zhongguo Weixing Wangluo Jituan YG' "
                    "WHERE code = 'ZZW'")
    assert board("satellite network gr") == ([("ZZ Works", "China Satellite Network Group")], None)
    assert board("wangluo") == ([("ZZ Works", "Zhongguo Weixing Wangluo Jituan YG")], None)


@pytest.mark.db
def test_the_sitemap_lists_what_is_on_the_boards(world, ask):
    listed = {e.path for e in sitemap.entity_entries(world) if e.path.startswith("/buses/zz")}
    assert listed == {"/buses/zzw", "/buses/zz-star"}  # and none with fewer than five
    with world.cursor() as cur:
        cur.execute("UPDATE satellite_bus SET bus_slug = 'zzo', bus_model = 'ZZO' "
                    "WHERE bus_slug = 'zz-star'")
    listed = {e.path for e in sitemap.entity_entries(world) if e.path.startswith("/buses/zz")}
    assert listed == {"/buses/zzw", "/buses/zzo?kind=bus"}  # a company of one satellite has the slug
    for path in listed:
        assert ask(path).canonical_path == path


def test_the_month_of_an_archived_figure_is_said_in_words():
    assert bus_head._month({"last_published_month": dt.date(2026, 8, 1).isoformat()}) == "August 2026"
