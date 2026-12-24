"""Tests for the RF layer: geometry, loaders, join build, and the reachability API.

The geometry test is the load-bearing one. It validates the entire propagation chain (element
construction, SGP4, TEME to ECEF rotation, topocentric transform) against physics that cannot
be wrong: a satellite in a geostationary-period equatorial orbit positioned over a known
longitude must appear near zenith at ~35,786 km to an observer directly beneath it, and below
the horizon to an observer on the opposite side of the planet. No fixture data, no network.
"""

import datetime as dt
import math
import warnings

import psycopg
import pytest
import responses

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.deps import get_db
from api.main import app
from api.routers import reachability as rch
from ingest import fcc_ssal, satnogs_db
from tests.fixtures.dbutil import cleanup_since, run_id_baseline


def _gso_row_over_longitude(lon_deg: float, epoch: dt.datetime) -> dict:
    """Mean elements for a circular, equatorial, geosynchronous-period orbit whose subpoint at
    `epoch` is `lon_deg`. In TEME at epoch, the satellite's right ascension equals GMST + lon;
    with inclination ~0 we place it via RAAN and set argp = mean anomaly = 0."""
    jd, fr = rch._epoch_to_sgp4(epoch)
    import numpy as np

    gmst_deg = math.degrees(rch._gmst_rad(np.array([jd + fr]))[0])
    return {
        "norad_id": 99999,
        "epoch": epoch,
        "mean_motion": 1.0027379,  # rev/day: geosynchronous period
        "eccentricity": 0.0001,
        "inclination": 0.01,
        "ra_of_asc_node": (gmst_deg + lon_deg) % 360.0,
        "arg_of_pericenter": 0.0,
        "mean_anomaly": 0.0,
        "bstar": 0.0,
    }


def test_geometry_chain_places_gso_at_zenith():
    epoch = dt.datetime(2026, 7, 29, 12, 0, 0, tzinfo=dt.timezone.utc)
    lon = -100.0
    sat = rch._build_satrec(_gso_row_over_longitude(lon, epoch))
    import numpy as np
    from sgp4.api import SatrecArray

    jd, fr = rch._epoch_to_sgp4(epoch)
    err, r_teme, _ = SatrecArray([sat]).sgp4(np.array([jd]), np.array([fr]))
    assert err[0][0] == 0
    # Observer on the equator directly beneath: near-zenith, near-GEO range.
    az, el, rng = rch._az_el_range(r_teme[0], np.array([jd + fr]), 0.0, lon, 0.0)
    assert el[0] > 85.0, f"expected near-zenith, got elevation {el[0]:.2f}"
    assert abs(rng[0] - 35786) < 600, f"expected ~GEO range, got {rng[0]:.0f} km"
    # Observer on the opposite side of the planet: far below the horizon.
    antipode = ((lon + 180.0) + 180.0) % 360.0 - 180.0
    az2, el2, rng2 = rch._az_el_range(r_teme[0], np.array([jd + fr]), 0.0, antipode, 0.0)
    assert el2[0] < -60.0
    # An observer 45 degrees of longitude away still sees it, but low.
    az3, el3, _ = rch._az_el_range(r_teme[0], np.array([jd + fr]), 0.0, lon + 45, 0.0)
    assert 30.0 < el3[0] < 45.0


def test_gso_elevation_falls_with_observer_latitude():
    """Monotonic physics check: the same GEO bird sits lower in the sky the further north you
    stand, and disappears near the pole."""
    epoch = dt.datetime(2026, 7, 29, 0, 0, 0, tzinfo=dt.timezone.utc)
    sat = rch._build_satrec(_gso_row_over_longitude(0.0, epoch))
    import numpy as np
    from sgp4.api import SatrecArray

    jd, fr = rch._epoch_to_sgp4(epoch)
    _, r_teme, _ = SatrecArray([sat]).sgp4(np.array([jd]), np.array([fr]))
    els = []
    for lat in (0.0, 30.0, 60.0, 85.0):
        _, el, _ = rch._az_el_range(r_teme[0], np.array([jd + fr]), lat, 0.0, 0.0)
        els.append(float(el[0]))
    assert els[0] > els[1] > els[2] > els[3]
    assert els[3] < 0.0, "a GEO satellite is below the horizon from 85 degrees north"


def test_satnogs_parse_rows_coerces_and_ignores_unknown_keys():
    pages = [[
        {
            "uuid": "abc", "norad_cat_id": 25544, "sat_id": "XSKZ", "description": "Mode V APRS",
            "type": "Transceiver", "status": "active", "alive": True,
            "downlink_low": 145825000, "uplink_low": 145825000, "mode": "AFSK", "baud": 1200.0,
            "service": "Amateur", "citation": "https://example.org", "iaru_coordination": "N/A",
            "frequency_violation": False, "unconfirmed": False,
            "updated": "2024-01-01T00:00:00Z",
            "some_future_api_field": "ignored",
        },
        {"uuid": "def", "norad_cat_id": None, "updated": "not a date"},
    ]]
    rows = satnogs_db.parse_rows(pages)
    assert len(rows) == 2
    assert rows[0]["norad_cat_id"] == 25544
    assert rows[0]["updated"].year == 2024
    assert "some_future_api_field" not in rows[0]
    assert rows[1]["updated"] is None  # unparseable degrades to NULL, never raises


@pytest.mark.db
@responses.activate
def test_half_a_transmitter_list_is_refused(db_conn, monkeypatch, tmp_path):
    # Landed, it would take the radio links of every satellite in the missing half off the site.
    baseline = run_id_baseline(db_conn)
    monkeypatch.setattr(satnogs_db, "ENDPOINT", "transmitters_test")
    monkeypatch.setattr(satnogs_db, "MIN_INTERVAL", dt.timedelta(0))
    monkeypatch.setattr(satnogs_db, "DATA_DIR", tmp_path)
    try:
        for kept in (40, 20, 0):
            responses.add(responses.GET, satnogs_db.URL, status=200,
                          json=[{"uuid": f"oei-test-{i}"} for i in range(kept)])
        assert satnogs_db.run(db_conn) == 40
        with pytest.raises(ValueError, match="20 rows, against 40"):
            satnogs_db.run(db_conn)
        with pytest.raises(ValueError, match="no rows"):
            satnogs_db.run(db_conn)
    finally:
        db_conn.rollback()
        cleanup_since(db_conn, baseline)


def test_ssal_parse_rows_finds_header_and_skips_section_rows():
    import io

    from openpyxl import Workbook

    wb = Workbook()
    ws = wb.active
    ws.append(["FCC Approved Space Station List"])  # title junk above the header
    ws.append([])
    ws.append(["Orbital Location", "Satellite Name", "Call Sign", "Licensee or Grantee",
               "Administration", "Service", "Frequency Range", "Date In-orbit and Operating",
               "Grant Type", "Notes"])
    ws.append(["103 W.L.", "SES-3", "S2811", "SES Americom", "USA", "FSS",
               "3700-4200 MHz (s-E)", "2011", "License", None])
    ws.append(["NGSO", None, None, None, None, None, None, None, None, None])  # section row
    ws.append([None, "SPACEX GEN-2", "S3069", "Space Exploration Holdings", "USA", "FSS",
               "10.7-12.7 GHz (s-E)", "2023", "License", "NGSO system"])
    buf = io.BytesIO()
    wb.save(buf)
    rows = fcc_ssal.parse_rows(buf.getvalue())
    assert len(rows) == 2
    assert rows[0]["call_sign"] == "S2811"
    assert rows[0]["frequency_range"] == "3700-4200 MHz (s-E)"
    assert rows[1]["satellite_name"] == "SPACEX GEN-2"
    assert rows[1]["licensee"] == "Space Exploration Holdings"


def test_ssal_parse_rows_raises_without_header():
    import io

    from openpyxl import Workbook

    wb = Workbook()
    wb.active.append(["nothing", "useful", "here"])
    buf = io.BytesIO()
    wb.save(buf)
    with pytest.raises(ValueError):
        fcc_ssal.parse_rows(buf.getvalue())


@pytest.mark.db
def test_reachability_endpoint_contract(db_conn):
    """Contract over live data: parameters validate, geometry fields are sane, RF layers are
    lists, and the SatNOGS attribution is always present (CC BY-SA requires it)."""
    client = TestClient(app)
    assert client.get("/api/reachability?lat=91&lon=0").status_code == 422
    r = client.get("/api/reachability?lat=34.05&lon=-118.24&min_elev=5")
    assert r.status_code == 200
    body = r.json()
    assert "attribution" in body and "SatNOGS" in body["attribution"]
    if not body["visible"]:
        pytest.skip("no RF-carrying satellite above LA right now with fresh elements")
    top = body["visible"][0]
    assert 5.0 <= top["elevation_deg"] <= 90.0
    assert 0.0 <= top["azimuth_deg"] < 360.0
    assert 200.0 < top["range_km"] < 60000.0
    assert isinstance(top["satnogs"], list) and isinstance(top["fcc"], list)
    assert top["satnogs"] or top["fcc"], "rf=only must mean at least one RF layer is non-empty"


@pytest.mark.db
def test_passes_endpoint_contract(db_conn):
    client = TestClient(app)
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT norad_id FROM gp_elements WHERE epoch >= now() - interval '7 days' "
            "AND norad_id IS NOT NULL ORDER BY epoch DESC LIMIT 1"
        )
        row = cur.fetchone()
    if row is None:
        pytest.skip("no fresh GP elements in this database")
    r = client.get(f"/api/reachability/passes?lat=34.05&lon=-118.24&norad={row[0]}&hours=24")
    assert r.status_code == 200
    body = r.json()
    assert body["norad_id"] == row[0]
    for p in body["passes"]:
        assert p["rise"] <= p["peak"] <= p["set"]
        assert p["peak_elevation_deg"] >= 10.0
        assert p["duration_s"] >= 30
    assert client.get("/api/reachability/passes?lat=0&lon=0&norad=999999999").status_code == 404


# ---------------------------------------------------------------------------------------------
# a sky of our own
# ---------------------------------------------------------------------------------------------

LON = -74.0
LEO = 15.2  # rev/day, about 480 km up: a pass over the zenith lasts seven minutes above 10 degrees


class Sky:
    """TEMP tables that shadow the catalog on one connection, which the API is given in place of
    its own: nothing is written to the shared database, and nothing in it is overhead here."""

    def __init__(self, conn):
        self.conn = conn
        self.client = TestClient(app)
        conn.row_factory = psycopg.rows.dict_row
        conn.execute("""
            CREATE TEMP TABLE satellite (LIKE satellite INCLUDING DEFAULTS);
            CREATE TEMP TABLE gp_elements (LIKE gp_elements);
            CREATE TEMP TABLE raw_satnogs_transmitters
                (LIKE raw_satnogs_transmitters INCLUDING DEFAULTS);
            CREATE TEMP TABLE satellite_fcc_authorization
                (LIKE satellite_fcc_authorization INCLUDING DEFAULTS);
            CREATE TEMP TABLE ingest_run (LIKE ingest_run INCLUDING DEFAULTS);
            CREATE TEMP TABLE v_current_claim (LIKE v_current_claim);
            CREATE TEMP VIEW mv_latest_gp_element AS
                SELECT DISTINCT ON (norad_id) * FROM gp_elements ORDER BY norad_id, epoch DESC;
            INSERT INTO ingest_run (ingest_run_id, source, endpoint, started_at, status)
                VALUES (1, 'satnogs', 'transmitters', now(), 'ok');
        """)

    def plant(self, norad, overhead, *, mean_motion=LEO, lon=LON, name=None, decayed=None,
              transmitter=False, epoch=None):
        """One satellite on an equatorial orbit that stands in the zenith over (0, lon) at
        `overhead`. `epoch` dates its element set when that is not the same moment."""
        row = {**_gso_row_over_longitude(lon, overhead), "norad_id": norad,
               "mean_motion": mean_motion, "epoch": epoch or overhead}
        # the orbit turns on its own axis in the days between the two, so ask where the satellite
        # is at `overhead` and move it along the orbit by what is missing
        jd, fr = rch._epoch_to_sgp4(overhead)
        (x, y, _), wanted = rch._build_satrec(row).sgp4(jd, fr)[1], row["ra_of_asc_node"]
        row["mean_anomaly"] = (wanted - math.degrees(math.atan2(y, x))) % 360.0
        self.conn.execute(
            "INSERT INTO satellite (satellite_id, norad_id, canonical_name, object_type, "
            "decay_date, anchor_state) VALUES (%s, %s, %s, 'PAYLOAD', %s, 'anchored')",
            (norad, norad, name or f"TEST {norad}", decayed))
        columns = ", ".join(row)
        self.conn.execute(
            f"INSERT INTO gp_elements ({columns}, source) VALUES "
            f"({', '.join(['%s'] * len(row))}, 'celestrak_gp')", list(row.values()))
        if transmitter:
            self.conn.execute(
                "INSERT INTO raw_satnogs_transmitters (uuid, norad_cat_id, status, description, "
                "ingest_run_id) VALUES (%s, %s, 'active', 'beacon', 1)", (f"u{norad}", norad))
        return row

    def sweep(self, **params):
        rch._cache.clear()  # the candidates of the sweep before this plant
        return self.client.get("/api/reachability", params={"lat": 0, "lon": LON, **params})

    def passes(self, norad, **params):
        return self.client.get("/api/reachability/passes",
                               params={"lat": 0, "lon": LON, "norad": norad, **params})


@pytest.fixture
def sky(db_conn):
    app.dependency_overrides[get_db] = lambda: db_conn
    try:
        yield Sky(db_conn)
    finally:
        app.dependency_overrides.pop(get_db, None)
        rch._cache.clear()
        db_conn.row_factory = None
        db_conn.rollback()


def _utcnow() -> dt.datetime:
    return dt.datetime.now(dt.timezone.utc)


def _when(iso: str) -> dt.datetime:
    return dt.datetime.fromisoformat(iso)


def _elevation(row: dict, moment: dt.datetime) -> float:
    """The elevation over (0, LON), asked of the propagator directly, one moment at a time."""
    jd, fr = rch._epoch_to_sgp4(moment)
    err, r_teme, _ = rch._build_satrec(row).sgp4(jd, fr)
    assert err == 0
    import numpy as np

    return float(rch._az_el_range(np.array([r_teme]), np.array([jd + fr]), 0.0, LON, 0.0)[1][0])


@pytest.mark.db
def test_a_pass_that_is_half_over_keeps_its_real_rise_and_peak(sky):
    """The page opens a schedule from a satellite that is overhead, so its first pass has begun
    already. The scan used to begin at the request, and printed the request as the rise, the
    direction of the moment as the direction it rose in, and the best that was left as the peak."""
    asked = _utcnow()
    zenith = asked - dt.timedelta(seconds=120)
    row = sky.plant(700001, zenith)
    first = sky.passes(700001).json()["passes"][0]

    assert first["in_progress"] is True and first["always_up"] is False
    # it stood in the zenith two minutes ago
    assert abs((_when(first["peak"]) - zenith).total_seconds()) <= 1.5
    assert first["peak_elevation_deg"] > 88.0
    # it came up in the west (an equatorial orbit runs east), three to four minutes before that
    rise, set_ = _when(first["rise"]), _when(first["set"])
    assert 180 < (zenith - rise).total_seconds() < 260
    assert abs(first["rise_azimuth_deg"] - 270.0) < 1.0
    assert abs(first["set_azimuth_deg"] - 90.0) < 1.0
    assert first["duration_s"] == (set_ - rise).total_seconds()
    # to the second: up at the rise and at the set, down a second before and a second after
    second = dt.timedelta(seconds=1)
    assert _elevation(row, rise) >= 10.0 > _elevation(row, rise - second)
    assert _elevation(row, set_) >= 10.0 > _elevation(row, set_ + second)


@pytest.mark.db
def test_a_pass_that_is_still_up_when_the_window_closes_keeps_its_real_set(sky):
    zenith = _utcnow() + dt.timedelta(hours=1)
    row = sky.plant(700001, zenith)
    last = sky.passes(700001, hours=1).json()["passes"][-1]

    assert last["in_progress"] is False
    assert abs((_when(last["peak"]) - zenith).total_seconds()) <= 1.5
    assert _when(last["set"]) > zenith + dt.timedelta(minutes=3)
    assert _elevation(row, _when(last["set"]) + dt.timedelta(seconds=1)) < 10.0


@pytest.mark.db
def test_only_passes_that_touch_the_window_are_listed(sky):
    """The scan begins one orbit early and ends one orbit late. What it meets there and is over
    by now, or has not begun when the window closes, is not part of the answer."""
    asked = _utcnow()
    sky.plant(700001, asked - dt.timedelta(minutes=10))  # set six minutes ago
    passes = sky.passes(700001, hours=2).json()["passes"]

    assert len(passes) == 1, "one orbit later it is up again, once in two hours"
    assert _when(passes[0]["rise"]) > asked
    assert passes[0]["in_progress"] is False


@pytest.mark.db
def test_a_geostationary_satellite_is_always_up_and_does_not_rise_or_set(sky):
    sky.plant(700001, _utcnow() - dt.timedelta(days=1), mean_motion=1.0027379)
    passes = sky.passes(700001).json()["passes"]

    assert len(passes) == 1
    assert passes[0]["always_up"] is True and passes[0]["in_progress"] is True
    assert passes[0]["peak_elevation_deg"] > 85.0
    # the times are the window's own, for a page that does not know the flag
    rise, peak, set_ = (_when(passes[0][k]) for k in ("rise", "peak", "set"))
    assert rise <= peak <= set_
    assert abs((set_ - rise).total_seconds() - 86400) <= 60


@pytest.mark.db
def test_a_satellite_up_since_before_the_scan_says_so(sky):
    """A satellite a little below the geostationary ring drifts over the sky for days. It rose
    before the scan began, so its first time is the start of the scan and not a rise."""
    asked = _utcnow()
    # 36 degrees a day eastward: from the zenith to the horizon takes about two days
    sky.plant(700001, asked - dt.timedelta(hours=40), mean_motion=1.1)
    first = sky.passes(700001).json()["passes"][0]

    assert first["up_at_start"] is True and first["up_at_end"] is False
    assert first["always_up"] is False and first["in_progress"] is True
    assert asked < _when(first["set"]) < asked + dt.timedelta(hours=24)


@pytest.mark.db
def test_a_satellite_that_came_down_is_neither_listed_nor_given_passes(sky):
    """Its last element set stays young for two weeks after the landing, and the propagator goes
    on flying it (Suomi NPP was second highest in the sky ten days after it came down)."""
    now = _utcnow()
    today = now.date()
    zenith = now + dt.timedelta(seconds=30)
    last_set = now - dt.timedelta(days=5)
    for norad, decayed in ((700001, today - dt.timedelta(days=5)), (700002, today), (700003, None)):
        sky.plant(norad, zenith, epoch=last_set, decayed=decayed, transmitter=True, name="CAPSULE")
    for rf in ("only", "all"):
        body = sky.sweep(rf=rf).json()
        assert [v["norad_id"] for v in body["visible"]] == [700003], rf
        assert body["candidates_screened"] == 1

    gone = sky.passes(700001)
    assert gone.status_code == 404
    # nor that it reentered or left orbit: a lander on the Moon has a decay date, and so has a wreck;
    # nor that it "counts as decayed": after a message of Space-Track its card still says "active"
    day = today - dt.timedelta(days=5)
    assert gone.json()["detail"] == f"CAPSULE has a decay date in the catalogs ({day})"
    assert sky.passes(700003).status_code == 200


@pytest.mark.db
@pytest.mark.parametrize("gcat, decayed, said", [
    ("2025?", dt.date(2025, 1, 1), "2025"),  # HETE 2, which "came down on January 1"
    ("2022 Apr?", dt.date(2022, 4, 1), "April 2022"),
    ("2022 Apr  1", dt.date(2022, 4, 1), "2022-04-01"),
])
def test_the_date_it_came_down_is_no_more_exact_than_the_catalogs(sky, gcat, decayed, said):
    now = _utcnow()
    sky.plant(700001, now, epoch=now - dt.timedelta(days=20), decayed=decayed, name="CAPSULE")
    sky.conn.execute("INSERT INTO v_current_claim (satellite_id, source, attribute, value) "
                     "VALUES (700001, 'gcat', 'decay_date', %s)", (gcat,))
    assert sky.passes(700001).json()["detail"] == (
        f"CAPSULE has a decay date in the catalogs ({said})")


@pytest.mark.db
def test_passes_say_why_there_are_none_to_compute(sky):
    now = _utcnow()
    sky.plant(700001, now, epoch=now - dt.timedelta(days=20))
    old = sky.passes(700001)
    assert (old.status_code, old.json()["detail"]) == (404, "no fresh elements for that norad id")
    unknown = sky.passes(700002)
    assert (unknown.status_code, unknown.json()["detail"]) == (
        404, "no satellite with that norad id")


@pytest.mark.db
def test_the_sweep_counts_everything_above_the_floor_not_only_the_rows_it_returns(sky):
    now = _utcnow()
    # a ring of geostationary satellites: in the zenith, then 20 degrees of longitude further each
    for i in range(5):
        sky.plant(700001 + i, now, mean_motion=1.0027379, lon=LON + 20.0 * i,
                  transmitter=(i % 2 == 0))
    everything = sky.sweep(rf="all", min_elev=0).json()
    assert [v["norad_id"] for v in everything["visible"]] == [700001 + i for i in range(5)]
    assert everything["visible_total"] == 5

    cut = sky.sweep(rf="all", min_elev=0, limit=1).json()
    assert [v["norad_id"] for v in cut["visible"]] == [700001]
    assert cut["visible_total"] == 5
    # the floor and the radio filter both change the count
    assert sky.sweep(rf="all", min_elev=30, limit=1).json()["visible_total"] == 3
    assert sky.sweep(rf="only", min_elev=0, limit=1).json()["visible_total"] == 3


@pytest.mark.db
def test_an_empty_catalog_gets_the_same_answer_as_an_empty_sky(sky):
    """Nothing to screen used to be a shorter answer: no computed_at, no count, no floor."""
    empty = sky.sweep()
    assert empty.status_code == 200
    # one satellite, on the other side of the planet
    sky.plant(700001, _utcnow(), mean_motion=1.0027379, lon=LON + 180.0, transmitter=True)
    quiet = sky.sweep()
    assert (empty.json()["visible"], empty.json()["visible_total"]) == ([], 0)
    assert (quiet.json()["visible"], quiet.json()["visible_total"]) == ([], 0)
    assert set(empty.json()) - {"note"} == set(quiet.json())
    assert empty.json()["observer"] == quiet.json()["observer"]


def test_a_pass_reads_the_same_whenever_it_is_asked_for():
    """The scan's steps used to be counted from the request, so the same pass had another rise and
    another peak 43 seconds later (76.3 degrees, then 46.7)."""
    now = dt.datetime(2026, 12, 22, 6, 39, 13, 250000, tzinfo=dt.timezone.utc)
    zenith = now + dt.timedelta(seconds=100)
    row = {**_gso_row_over_longitude(LON, zenith), "mean_motion": LEO}
    answers = [
        rch._pass_windows(row, now + dt.timedelta(seconds=s), 24, 0.0, LON, 0.0, 10.0)
        for s in (0, 43, 160)
    ]
    for passes in answers:
        assert passes[0] | {"in_progress": None} == answers[0][0] | {"in_progress": None}
    assert abs((_when(answers[0][0]["peak"]) - zenith).total_seconds()) <= 1.0


def test_an_orbit_the_propagator_gives_up_on_has_no_passes_after_that():
    """SGP4 reports an error once the drag has brought an object down, and leaves no position."""
    now = dt.datetime(2026, 12, 22, 6, 0, tzinfo=dt.timezone.utc)
    row = {**_gso_row_over_longitude(LON, now), "mean_motion": 16.45, "bstar": 0.02}
    passes = rch._pass_windows(row, now, 72, 0.0, LON, 0.0, 10.0)
    assert passes and passes[0]["in_progress"] is True
    assert _when(passes[-1]["set"]) < now + dt.timedelta(hours=24)
