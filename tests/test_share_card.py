"""The picture a shared link previews with (api/share_card.py, api/routers/share.py).

The builders decide what a card says, so its wording is tested on fixture rows shaped like the
page heads' own statements. ``draw`` only places it, so the drawing is tested for what goes wrong
in a layout: a text past the margin or on top of another. No database: the endpoint's lookup is
replaced.
"""

import datetime as dt
import io
import itertools
import json
import pathlib
import re
import warnings
from urllib.parse import urlsplit

import pytest
from PIL import Image

from api import entity_head, seo, share_card, starlink_head
from api.routers import share
from api.share_card import Fleet, Orbit, Trend, alt, draw, squares, version

_ROOT = pathlib.Path(__file__).resolve().parent.parent
ROUTES = seo.load_routes(_ROOT / "web" / "public" / "seo-routes.json")
SHELL = (_ROOT / "web" / "index.html").read_text(encoding="utf-8")
IMAGE = json.loads((_ROOT / "web" / "public" / "seo-routes.json").read_text(
    encoding="utf-8"))["site"]["image"]
HOST = "terminal.test"
TODAY = dt.date(2026, 12, 22)
NOW = dt.datetime(2026, 12, 22, 3, 0, tzinfo=dt.UTC)

ISS = {
    "satellite_id": 7, "norad_id": 25544, "cospar_id": "1998-067A",
    "canonical_name": "ISS (ZARYA)", "object_type": "PAYLOAD",
    "launch_date": dt.date(1998, 11, 20), "decay_date": None, "operator_id": 3,
    "operator_name": "NASA", "canonical_status": "ACTIVE", "perigee_km": 413.2,
    "apogee_km": 419.8, "elements_epoch": NOW, "gcat_decay_keys": [], "status_map": [],
    "claims": [{"source": s, "source_key": "1", "attribute": "name", "value": "ISS"}
               for s in ("gcat", "satcat")],
}
SPACEX = {"operator_id": 3, "canonical_name": "SpaceX", "country": "US",
          "operator_class": "commercial", "fleet_total": 12690, "fleet_on_orbit": 9650,
          "fleet_active": 9400, "parent_name": None}
STARLINK = json.loads((_ROOT / "web/src/api/fixtures/starlink.json").read_text(encoding="utf-8"))


def _sat(conflicts=(), owner="NASA", how="reentered", known="day", doubt=None, **over):
    return share_card.satellite_card({**ISS, **over}, list(conflicts), owner=owner, how=how,
                                     known=known, doubt=doubt, today=TODAY)


def _op(**over):
    return share_card.operator_card({**SPACEX, **over})


def _shown(card):
    return [(f.label, f.value, f.unit) for f in card.facts]


# ---- what a card says --------------------------------------------------------------------------


def test_a_satellites_card_carries_its_own_numbers():
    card = _sat()
    assert (card.title, card.status, card.line) == ("ISS (ZARYA)", "Active", "payload · NASA")
    assert _shown(card) == [("NORAD id", "25544", "1998-067A"), ("Launched", "1998", "Nov 20"),
                            ("Perigee", "413", "km up"), ("Apogee", "420", "km up")]
    assert card.figure == Orbit(413, 420)
    assert card.catalogs == ("SATCAT", "GCAT")
    assert (card.note, card.disagrees) == (
        "No disagreement between the catalogs is recorded", False)
    assert alt(card) == (
        "ISS (ZARYA): active, payload, NASA. NORAD id 25544 and COSPAR id 1998-067A; launched "
        "Nov 20, 1998; perigee 413 km up; apogee 420 km up. No disagreement between the catalogs "
        "is recorded.")


def test_a_reentered_satellite_shows_how_long_it_was_up_and_no_current_orbit():
    card = _sat(canonical_status="DECAYED", launch_date=dt.date(2020, 1, 7),
                decay_date=dt.date(2026, 10, 16), perigee_km=141, apogee_km=150,
                elements_epoch=NOW - dt.timedelta(days=67))
    assert card.status == "Reentered"
    assert _shown(card)[1:] == [("Launched", "2020", "Jan 7"), ("Reentered", "2026", "Oct 16"),
                                ("In orbit for", "6.8", "years")]
    assert card.figure == Orbit(141, 150, "Oct 16, 2026")
    short = _sat(canonical_status="DECAYED", launch_date=dt.date(1957, 10, 4),
                 decay_date=dt.date(1958, 1, 4), perigee_km=None)
    assert _shown(short)[-1] == ("In orbit for", "92", "days")
    assert short.figure is None


@pytest.mark.parametrize("how, known, status, end, said", [
    ("landed", "day", "Landed", ("Landed", "1966", "Jun 2"), "landed on Jun 2, 1966"),
    ("landed", "month", "Landed", ("Landed", "1966", "June"), "landed in June 1966"),
    ("reentered", "year", "Reentered", ("Reentered", "1966", "day not known"),
     "reentered in 1966"),
    ("broke up in orbit", "day", "Broke up in orbit", ("Broke up", "1966", "Jun 2"),
     "broke up on Jun 2, 1966"),
    (None, "month", "No longer in orbit", ("Decay date", "1966", "June"),
     "no longer in orbit, with the decay date June 1966 in the catalogs"),
])
def test_a_card_says_what_became_of_it_no_more_exactly_than_it_is_known(
        how, known, status, end, said):
    card = _sat(canonical_status="DECAYED", launch_date=dt.date(1966, 5, 30),
                decay_date=dt.date(1966, 6, 2), how=how, known=known)
    assert card.status == status
    # the days between two dates are the time in orbit only for what came down on a known day
    assert _shown(card)[2:] == [end]
    assert said in alt(card)


def test_a_doubt_about_the_end_stands_where_the_catalogs_do_not_contradict_each_other():
    gone = {"canonical_status": "DECAYED", "decay_date": dt.date(1986, 11, 13),
            "how": "broke up in orbit", "doubt": "SATCAT still lists it in orbit"}
    card = _sat(**gone)
    assert (card.note, card.disagrees) == ("SATCAT still lists it in orbit", True)
    assert alt(card).endswith("; broke up on Nov 13, 1986. SATCAT still lists it in orbit.")
    # it comes first, and what else is in dispute stands behind it where the line has room for all
    assert _sat(["name"], **gone).note == (
        "SATCAT still lists it in orbit, and the catalogs disagree on its name")
    assert _sat(["name", "owner"], **gone).note == "SATCAT still lists it in orbit"


def test_a_satellite_gone_without_a_date_is_no_longer_in_orbit():
    card = _sat(canonical_status="DECAYED", how=None, known=None)
    assert (card.status, [f.label for f in card.facts]) == (
        "No longer in orbit", ["NORAD id", "Launched"])


def test_an_owner_is_told_in_the_heads_own_words():
    assert _sat(owner="cataloged under United States").line == (
        "payload · cataloged under United States")
    assert _sat(owner=None).line == "payload"


def test_an_old_element_set_is_not_shown_as_where_it_is():
    card = _sat(elements_epoch=NOW - dt.timedelta(days=31))
    assert card.figure == Orbit(413, 420, "Nov 21, 2026")
    assert [f.label for f in card.facts] == ["NORAD id", "Launched"]
    assert _sat(elements_epoch=NOW - dt.timedelta(days=30)).figure == Orbit(413, 420)


@pytest.mark.parametrize("over", [
    {"perigee_km": None}, {"apogee_km": None}, {"elements_epoch": None},
    {"perigee_km": float("nan")}, {"apogee_km": float("inf")}, {"perigee_km": -7000.0},
])
def test_an_orbit_that_cannot_be_drawn_is_left_out(over):
    assert _sat(**over).figure is None


def test_a_satellite_without_a_norad_id_says_so():
    card = _sat(norad_id=None, cospar_id="2026-311A")
    assert _shown(card)[0] == ("COSPAR id", "2026-311A", "no NORAD id yet")
    assert [f.label for f in _sat(norad_id=None, cospar_id=None).facts][0] == "Launched"


@pytest.mark.parametrize("country", ["United States", "United Kingdom"])
def test_an_operators_country_and_kind_stay_together(layout, country):
    """On the card of SpaceX "commercial" stood alone under "United States": the two were 4 px too
    long for their place beside the status."""
    drawn = [t for *_, t in layout(_op(country=country, operator_class="commercial"))]
    assert f"{country} · commercial" in drawn


def test_an_owner_too_long_to_stand_beside_the_status_gets_a_line_of_its_own(layout):
    """It was left out: the card of the James Webb Space Telescope named no owner at all."""
    def texts(owner, **over):
        return [t for *_, t in layout(_sat(owner=owner, **over))]
    webb = "NASA Goddard Space Flight Center with European Space Agency"
    assert {"payload", webb} <= set(texts(webb, perigee_km=None))
    assert "payload · NASA" in texts("NASA")
    # beside a drawn orbit there is room for less
    for owner in ("NASA Goddard Space Flight Center",
                  "Agenzia Spaziale Italiana with Ministero della Difesa"):  # COSMO-SkyMed 1
        assert {"payload", owner} <= set(texts(owner, canonical_status="INACTIVE"))
    assert any(t.startswith("Ministry of Defence") and t.endswith("…") for t in texts(_LONG))


def test_a_note_names_as_much_as_fits_on_its_line():
    assert _sat(["decay_date"]).note == "The catalogs disagree on its decay date"
    assert _sat(["decay_date", "status"]).note == (
        "The catalogs disagree on its status and decay date")
    assert _sat(["status", "decay_date", "owner", "launch_date", "object_type"]).note == (
        "The catalogs disagree on its status, decay date, owner and 2 more")
    assert _sat(["some_new_thing"]).note == "The catalogs disagree on its some new thing"
    for n in range(1, 8):
        for some in itertools.combinations(share_card._NOTE_WORD, n):
            for doubt in (None, "SATCAT still lists it in orbit", "Its end is uncertain in GCAT"):
                assert len(_sat(some, doubt=doubt).note) <= share_card._NOTE_CHARS


def test_an_operators_card_counts_its_fleet():
    card = _op()
    assert (card.status, card.line) == ("Satellite operator", "US · commercial")
    assert _shown(card) == [("Cataloged", "12,690", "objects"), ("In orbit", "9,650", "today"),
                            ("Active", "9,400", "in the catalogs")]
    assert card.figure == Fleet(9400, 250, 3040)
    assert _op(parent_name="IonQ").note == "Part of IonQ"
    empty = _op(fleet_total=0, fleet_on_orbit=0, fleet_active=0)
    assert (empty.facts, empty.figure, empty.note) == ((), None, "Owns no cataloged object today")


def test_an_owner_code_is_not_drawn_as_a_company():
    card = _op(canonical_name="United States", country="United States", operator_class=None,
               parent_name=None)
    assert (card.title, card.status, card.line) == ("United States", "SATCAT owner code", "")
    assert card.note == "Objects matched only to this code, not to an operator"
    assert alt(card).startswith("United States: SATCAT owner code. 12,690 cataloged objects; ")
    assert _op(operator_class=None, fleet_total=0).note == (
        "No object is matched only to this code today")


def test_an_operator_is_called_what_its_page_calls_it():
    guowang = "Zhongguo Weixing Wangluo Jituan YG"
    assert _op(canonical_name=guowang).title == "China Satellite Network Group"
    assert _op(parent_name=guowang).note == "Part of China Satellite Network Group"


def test_the_starlink_card_is_the_count():
    card = share_card.starlink_card(STARLINK)
    assert card.title == f"{STARLINK['in_orbit']:,}"
    assert card.figure == Trend(tuple(m["in_orbit"] for m in STARLINK["monthly"]), "2019", "2026")
    assert alt(card).startswith(
        f"{STARLINK['in_orbit']:,} Starlink satellites in orbit, Oct 16, 2026. "
        f"{STARLINK['launched_total']:,} launched since 2019; ")
    unknown = share_card.starlink_card({**STARLINK, "operational": None, "monthly": []})
    assert "Active" not in [f.label for f in unknown.facts]
    assert unknown.figure is None


def test_the_squares_of_a_fleet():
    assert squares(Fleet(8, 1, 8)) == ([8, 1, 8], True)
    assert squares(Fleet(100, 0, 0)) == ([100, 0, 0], True)
    assert squares(Fleet(9400, 250, 3040)) == ([74, 2, 24], False)
    # nothing that is there is rounded away, and nothing that is not is drawn
    assert squares(Fleet(12000, 1, 1)) == ([98, 1, 1], False)
    assert squares(Fleet(1, 0, 101)) == ([1, 0, 99], False)
    for groups in itertools.product((0, 1, 7, 50, 333, 9999), repeat=3):
        if any(groups):
            drawn, each = squares(Fleet(*groups))
            assert [bool(d) for d in drawn] == [bool(g) for g in groups]
            assert sum(drawn) == (sum(groups) if each else 100)
            assert min(drawn) >= 0


def test_the_version_changes_with_the_card():
    before = version(_sat())
    assert version(_sat(satellite_id=8, perigee_km=413.4)) == before  # a digit nobody sees
    assert version(_sat(perigee_km=414.6)) != before
    assert version(_sat(["owner"])) != before


# ---- where it puts it --------------------------------------------------------------------------


@pytest.fixture
def layout(monkeypatch):
    """layout(card) -> the boxes of every text the card draws, without drawing it."""
    boxes = []

    class Recorder(share_card._Pen):
        def text(self, x, y, text, font, size, fill, anchor="ls", spacing=0):
            width = self.width(text, font, size, spacing)
            left = x - {"l": 0, "m": width / 2, "r": width}[anchor[0]]
            boxes.append((left, y - size * 0.72, left + width, y + size * 0.02, text))

        def png(self, stamp=""):
            return b""

    monkeypatch.setattr(share_card, "_Pen", Recorder)

    def run(card):
        boxes.clear()
        draw(card, HOST)
        return list(boxes)

    run.boxes = boxes
    return run


def _collisions(boxes):
    out = [f"{t!r} runs from {x0:.0f} to {x1:.0f}" for x0, _, x1, _, t in boxes
           if x0 < share_card._LEFT - 1 or x1 > share_card._RIGHT + 1]
    for i, (ax0, ay0, ax1, ay1, a) in enumerate(boxes):
        for bx0, by0, bx1, by1, b in boxes[i + 1:]:
            if ax0 < bx1 and bx0 < ax1 and ay0 < by1 and by0 < ay1:
                out.append(f"{a!r} is on top of {b!r}")
    return out


_LONG = "Ministry of Defence of the Russian Federation, Space Forces Command"
_AWKWARD = {
    "low": lambda: _sat(),
    "geostationary": lambda: _sat(perigee_km=35780, apogee_km=35793),
    "out to the moon": lambda: _sat(perigee_km=106000, apogee_km=1375000),
    "inside the Earth": lambda: _sat(perigee_km=-300, apogee_km=200),
    "a long name": lambda: _sat(canonical_name="TIANGONG CARGO SPACECRAFT DEBRIS (CZ-7 Y8 UPPER)",
                                owner=_LONG),
    "a name in one word": lambda: _sat(canonical_name="W" * 60),
    "a long owner": lambda: _sat(owner=_LONG),
    "a country's object": lambda: _sat(
        owner="cataloged under Commonwealth of Independent States (former USSR)"),
    "nothing known": lambda: _sat(
        canonical_name="OBJECT A", norad_id=None, cospar_id=None, launch_date=None,
        owner=None, canonical_status=None, perigee_km=None, object_type=None, claims=[]),
    "a status of its own": lambda: _sat(canonical_status="SOMETHING_NEW_AND_LONG"),
    "reentered": lambda: _sat(canonical_status="DECAYED", decay_date=dt.date(2026, 12, 1)),
    "broken up in a year": lambda: _sat(canonical_status="DECAYED", how="broke up in orbit",
                                        known="year", decay_date=dt.date(2026, 1, 1)),
    "gone, nobody says how": lambda: _sat(canonical_status="DECAYED", how=None, known="month",
                                          decay_date=dt.date(2026, 9, 1)),
    "an ISS module's id": lambda: _sat(cospar_id="1998-067ABC", norad_id=270134),
    "an owner code": lambda: _op(canonical_name="Commonwealth of Independent States (former USSR)",
                                 country=None, operator_class=None),
    "a long operator": lambda: _op(canonical_name="European Organisation for the Exploitation of "
                                   "Meteorological Satellites", operator_class="government"),
    "an operator of one": lambda: _op(fleet_total=1, fleet_on_orbit=1, fleet_active=0),
    "an operator of none": lambda: _op(fleet_total=0, fleet_on_orbit=0, fleet_active=0),
    "a large fleet": lambda: _op(fleet_total=112690, fleet_on_orbit=109650, fleet_active=109400),
    "a long parent": lambda: _op(parent_name=_LONG + " and its subsidiaries"),
    "starlink": lambda: share_card.starlink_card(STARLINK),
    "many starlinks": lambda: share_card.starlink_card({
        **STARLINK, "in_orbit": 142000, "launched_total": 181234, "reentered_total": 139234,
        "reentered_30d": 1234, "operational": 141999, "launched_ytd": 12345}),
}


@pytest.mark.parametrize("card", _AWKWARD.values(), ids=_AWKWARD.keys())
def test_no_text_leaves_the_card_or_covers_another(layout, card):
    assert _collisions(layout(card())) == []


def test_a_name_cut_after_an_abbreviation_does_not_end_in_four_dots(layout):
    name = "Nizhegorodskiy natsional'niy issledovatel'skiy gos. univ. im. Lobacheskovo"
    drawn = [text for *_, text in layout(_op(canonical_name=name))]
    assert "issledovatel'skiy gos. univ. im…" in drawn


def test_the_facts_of_a_row_are_written_in_one_size(layout):
    card = _sat(norad_id=None, cospar_id="1998-067ABC")
    values = {f.value for f in card.facts}
    heights = {round(y1 - y0, 3) for _, y0, _, y1, text in layout(card) if text in values}
    assert len(card.facts) == 4 and len(heights) == 1


@pytest.mark.parametrize("card", _AWKWARD.values(), ids=_AWKWARD.keys())
def test_every_card_is_a_picture_of_the_size_the_head_declares(card):
    png = draw(card(), HOST)
    with Image.open(io.BytesIO(png)) as image:
        assert (image.format, image.size) == ("PNG", (1200, 630))
    assert len(png) < 300_000


def test_the_sites_own_card_fits(layout):
    share_card.draw_site(HOST)
    assert _collisions(layout.boxes) == []


def test_the_sites_own_card_is_in_place():
    for tag in ("og:image", "twitter:image"):
        assert f'"{tag}" content="{ROUTES.origin}{IMAGE["path"]}"' in SHELL
        assert f'"{tag}:alt" content="{IMAGE["alt"]}"' in SHELL
    # drawn by the design in api/share_card.py, for the address the site is at: if this fails, run
    # scripts/make_og.py
    with Image.open(_ROOT / "web" / "public" / "og.png") as picture:
        assert picture.size == (1200, 630)
        assert picture.info["card"] == share_card.site_stamp(urlsplit(ROUTES.origin).netloc)


def test_a_card_has_a_word_for_every_status():
    mapped = set(re.findall(r"\b(ACTIVE|PARTIAL|SPARE|INACTIVE|GRAVEYARD|DECAYED|UNKNOWN)\b", (
        _ROOT / "identity" / "status_map.yml").read_text(encoding="utf-8")))
    assert mapped == set(share_card.STATUS)


# ---- how it is served --------------------------------------------------------------------------


@pytest.fixture
def serving(monkeypatch):
    """serving(entity) -> a client of the app whose every page has this head. Nothing else in the
    endpoint reads the database, so none is needed."""
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")
        from fastapi.testclient import TestClient

    from api.main import app

    asked = []

    def serve(entity):
        def lookup(pattern, params, origin, site_name):
            asked.append((pattern, params))
            return entity

        monkeypatch.setattr(entity_head, "lookup", lookup)
        return TestClient(app, follow_redirects=False)

    serve.asked = asked
    share.recent.clear()
    return serve


def _head(row=ISS):
    return entity_head.satellite_head(row, ROUTES.origin, ROUTES.site_name)


def test_the_card_is_served_as_a_picture_anyone_may_keep(serving):
    api = serving(_head())
    r = api.get("/og/resolver/7.png?v=0123456789")
    assert serving.asked == [("/resolver/:satelliteId?", {"satelliteId": "7"})]
    assert (r.status_code, r.headers["content-type"]) == (200, "image/png")
    assert r.headers["cache-control"] == "public, max-age=86400"
    assert r.content.startswith(b"\x89PNG")
    again = api.get("/og/resolver/7.png", headers={"if-none-match": r.headers["etag"]})
    assert (again.status_code, again.content) == (304, b"")
    head = api.head("/og/resolver/7.png")
    assert (head.status_code, head.headers["etag"]) == (200, r.headers["etag"])
    # the page of a bus that has its slug from a company says so
    serving.asked.clear()
    api.get("/og/buses/iceye.png?kind=bus&v=0123456789")
    assert serving.asked == [("/buses/:slug?", {"slug": "iceye", "kind": "bus"})]


def test_a_card_is_drawn_once_however_often_it_is_fetched(serving, monkeypatch):
    drawn = []
    monkeypatch.setattr(share_card, "draw", lambda card, host: drawn.append(host) or b"\x89PNG")
    api = serving(_head())
    for _ in range(3):
        assert api.get("/og/resolver/7.png").status_code == 200
    assert drawn == [urlsplit(ROUTES.origin).netloc]


def test_a_card_follows_its_page(serving):
    """No such page, a satellite merged into another, a page or a database without a card."""
    assert serving(seo.NOT_FOUND).get("/og/resolver/1.png").status_code == 404
    assert serving(None).get("/og/no/such/page.png").status_code == 404
    r = serving(seo.Moved("/resolver/9")).get("/og/resolver/1.png")
    assert (r.status_code, r.headers["location"]) == (301, "/og/resolver/9.png")
    for page in ("resolver/7", "conflicts"):
        r = serving(None).get(f"/og/{page}.png")
        assert (r.status_code, r.headers["location"], r.headers["cache-control"]) == (
            302, "/og.png", "no-store")


@pytest.mark.parametrize("path, entity", [
    ("/resolver/7", lambda: _head()),
    ("/resolver/7", lambda: _head({**ISS, "canonical_name": 'A "quoted" <name>'})),
    ("/operators/3", lambda: entity_head.operator_head(SPACEX, ROUTES.origin, ROUTES.site_name)),
    ("/starlink",
     lambda: starlink_head.starlink_head(STARLINK, ROUTES.origin, ROUTES.site_name)),
], ids=["satellite", "awkward name", "operator", "starlink"])
def test_the_page_head_points_at_the_card_the_endpoint_serves(serving, path, entity):
    entity = entity()
    out, status = seo.render_head(SHELL, path, "", ROUTES, entity)
    assert status == 200

    def content(key):
        return re.search(rf'<meta (?:property|name)="{key}" content="([^"]*)"', out).group(1)

    url = f"{ROUTES.origin}/og{path}.png?v={version(entity.card)}"
    assert content("og:image") == content("twitter:image") == url
    assert content("og:image:alt") == content("twitter:image:alt")
    assert "<name>" not in content("og:image:alt")
    r = serving(entity).get(url.removeprefix(ROUTES.origin))
    assert (r.status_code, r.headers["etag"]) == (200, f'"{version(entity.card)}"')


def test_a_page_without_a_card_of_its_own_keeps_the_sites():
    for path in ("/conflicts", "/no/such/page"):
        out, _ = seo.render_head(SHELL, path, "", ROUTES)
        assert f'"og:image" content="{ROUTES.origin}{IMAGE["path"]}"' in out
