"""Contract + known-data tests for /api/buses (Bus Benchmarks)."""

import json
import pathlib
import warnings

import pytest

with warnings.catch_warnings():
    warnings.simplefilter("ignore")
    from fastapi.testclient import TestClient

from api.main import app
from api.routers import buses, filings

FIXTURES = pathlib.Path(__file__).parents[1] / "web" / "src" / "api" / "fixtures"

_LEADERBOARD_ROW_KEYS = {
    "slug", "name", "fleet_total", "fleet_on_orbit", "fleet_active",
    "decayed_count", "decayed_share_pct", "lifetime_n", "median_lifetime_years",
    "tto_n", "median_days_to_operational", "sk_n", "station_keeping_share_pct",
    "p50_station_keeping_km", "disposal_n", "disposal_compliance_pct",
    "gp_n", "gp_coverage_pct",
}


@pytest.fixture
def client(db_conn):
    return TestClient(app)


@pytest.mark.db
@pytest.mark.graph
def test_leaderboard_shape_ordering_and_cohort_floor(client):
    r = client.get("/api/buses?limit=10&sort=fleet&min_n=5")
    assert r.status_code == 200
    body = r.json()
    assert body["total"] > 0
    assert body["group"] == "manufacturer" and body["min_n"] == 5
    rows = body["rows"]
    assert 0 < len(rows) <= 10
    for row in rows:
        assert _LEADERBOARD_ROW_KEYS <= set(row)
        assert row["fleet_total"] >= 5, "min_n floor must hold"
        assert row["fleet_total"] >= row["fleet_on_orbit"] >= row["fleet_active"]
        # Behavior metrics are computed over an observed slice never larger than the fleet.
        assert row["gp_n"] <= row["fleet_total"]
        assert row["sk_n"] <= row["fleet_total"]
    fleets = [row["fleet_total"] for row in rows]
    assert fleets == sorted(fleets, reverse=True)


@pytest.mark.db
@pytest.mark.parametrize("group", ["manufacturer", "bus"])
def test_whole_board_never_serves_on_orbit_above_fleet(client, group):
    """Every row of every page, both groupings, down to n>=1: fleet >= on-orbit >= active and
    every percentage within 0..100 (the audit's morning Glonass row, ON-ORBIT 507 > FLEET 505,
    is the regression case; the first-page check above covers ten rows, this covers all)."""
    offset, seen = 0, 0
    while True:
        body = client.get(f"/api/buses?group={group}&min_n=1&limit=200&offset={offset}").json()
        for row in body["rows"]:
            assert row["fleet_total"] >= row["fleet_on_orbit"] >= row["fleet_active"] >= 0, row["slug"]
            assert row["fleet_on_orbit"] + row["decayed_count"] == row["fleet_total"], row["slug"]
            for col in ("decayed_share_pct", "station_keeping_share_pct",
                        "disposal_compliance_pct", "gp_coverage_pct"):
                assert row[col] is None or 0 <= row[col] <= 100, (row["slug"], col)
        seen += len(body["rows"])
        offset += 200
        if not body["rows"] or offset >= body["total"]:
            break
    assert seen == body["total"]


@pytest.mark.db
@pytest.mark.graph
def test_leaderboard_bus_group_and_min_n(client):
    r = client.get("/api/buses?group=bus&limit=10&min_n=50")
    assert r.status_code == 200
    rows = r.json()["rows"]
    assert rows, "there are bus models with cohorts >= 50"
    for row in rows:
        assert row["fleet_total"] >= 50
        assert "primary_manufacturer" in row


@pytest.mark.db
def test_leaderboard_rejects_bad_params(client):
    assert client.get("/api/buses?sort=bogus").status_code == 422
    assert client.get("/api/buses?group=bogus").status_code == 422
    assert client.get("/api/buses?limit=999").status_code == 422
    assert client.get("/api/buses?min_n=0").status_code == 422
    assert client.get("/api/buses?dir=sideways").status_code == 422


@pytest.mark.db
@pytest.mark.graph
def test_leaderboard_direction_can_be_reversed(client):
    """A column header click on the active column reverses the board (audit minor 11); the
    API contract behind it is an explicit dir that flips the key's natural order."""
    down = client.get("/api/buses?limit=20&sort=fleet").json()
    up = client.get("/api/buses?limit=20&sort=fleet&dir=asc&min_n=1").json()
    assert down["dir"] == "desc" and up["dir"] == "asc"
    fleets_up = [row["fleet_total"] for row in up["rows"]]
    assert fleets_up == sorted(fleets_up)
    assert fleets_up[0] <= down["rows"][0]["fleet_total"]
    # NULLS LAST holds in both directions: a cohort with no value never leads the board.
    top = client.get("/api/buses?limit=1&sort=tto&dir=desc").json()["rows"]
    assert not top or top[0]["median_days_to_operational"] is not None


@pytest.mark.db
def test_methodology_is_versioned_and_complete(client):
    r = client.get("/api/buses/methodology")
    assert r.status_code == 200
    m = r.json()
    assert m["version"] and m["updated_at"] and m["doc_url"].startswith("https://")
    assert m["cohort_minimum"] == 5
    metric_keys = {x["key"] for x in m["metrics"]}
    assert {"fleet", "tto", "sk_share", "decayed_share", "compliance", "coverage"} <= metric_keys
    assert m["provenance_guarantee"]
    # The channel says only what is built: attribution comes from GCAT, and no correction path
    # outranks it yet, so the reserved 'operator_confirmed' source must not be promised.
    assert "GCAT" in m["correction_channel"]
    assert "operator_confirmed" not in m["correction_channel"]
    assert "twice a day" in m["refresh"] and "Nightly" not in m["refresh"]
    assert m["limitations"], "known limitations must be stated"
    # Site-wide copy rule: no em dashes anywhere in the methodology payload.
    assert "\u2014" not in r.text


@pytest.mark.parametrize(("name", "served"), [
    ("bus_methodology", buses.METHODOLOGY),
    ("filings_methodology", filings._METHODOLOGY),
])
def test_the_demo_shows_the_methodology_that_the_site_serves(name, served):
    """The web app's demo mode and its tests read a copy. It kept two old definitions of the bus
    figures after the metrics had changed."""
    assert json.loads((FIXTURES / f"{name}.json").read_text()) == served


@pytest.mark.db
@pytest.mark.graph
def test_detail_of_top_manufacturer(client):
    top = client.get("/api/buses?limit=1&sort=fleet").json()["rows"][0]
    r = client.get(f"/api/buses/{top['slug']}")
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "manufacturer"
    assert body["benchmark"]["slug"] == top["slug"]
    assert body["constituents"], "top manufacturer must expose constituent bus models"
    assert body["orgs"], "manufacturer detail must expose constituent GCAT orgs"
    assert 0 < len(body["satellites_sample"]) <= 20
    for sat in body["satellites_sample"]:
        assert {"satellite_id", "canonical_name", "source", "source_key",
                "ingest_run_id"} <= set(sat)
    prov = body["provenance"]
    assert prov["source"] == "gcat" and prov["methodology_version"]
    for key in ("gp_behavior", "station_keeping", "time_to_operational", "disposal"):
        cov = prov["metric_coverage"][key]
        assert 0 <= cov["n"] <= max(cov["of"], body["benchmark"]["fleet_total"])
    assert "vibhavgupta2@gmail.com" in body["correction_channel"]


@pytest.mark.db
@pytest.mark.graph
def test_detail_of_top_bus_model(client):
    top = client.get("/api/buses?group=bus&limit=1&sort=fleet").json()["rows"][0]
    r = client.get(f"/api/buses/{top['slug']}?kind=bus")
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "bus"
    assert body["constituents"], "bus detail must expose constituent manufacturers"


@pytest.mark.db
def test_detail_unknown_slug_is_404(client):
    assert client.get("/api/buses/zz-no-such-slug").status_code == 404


@pytest.mark.db
@pytest.mark.graph
def test_provenance_receipts_reconcile_with_headline(client):
    top = client.get("/api/buses?limit=1&sort=fleet").json()["rows"][0]
    r = client.get(f"/api/buses/{top['slug']}/provenance?metric=fleet&limit=5")
    assert r.status_code == 200
    body = r.json()
    # The receipts total must equal the headline number it backs: full traceability.
    assert body["total"] == top["fleet_total"]
    assert body["methodology_version"]
    for row in body["rows"]:
        assert row["source"] == "gcat"
        assert row["source_key"], "every receipt row carries its GCAT source row key"
        assert row["ingest_run_id"] is not None

    r = client.get(f"/api/buses/{top['slug']}/provenance?metric=station_keeping&limit=5")
    assert r.status_code == 200
    assert r.json()["total"] == top["sk_n"]

    assert client.get(f"/api/buses/{top['slug']}/provenance?metric=bogus").status_code == 422


@pytest.mark.db
@pytest.mark.graph
def test_history_returns_snapshots(client):
    top = client.get("/api/buses?limit=1&sort=fleet").json()["rows"][0]
    r = client.get(f"/api/buses/history/{top['slug']}")
    if r.status_code == 404:
        pytest.skip("no snapshot captured yet in this build")
    body = r.json()
    assert body["snapshots"]
    for snap in body["snapshots"]:
        assert snap["methodology_version"]
        assert snap["metrics"]["fleet_total"] >= 1


@pytest.mark.db
@pytest.mark.graph
def test_view_has_manufacturer_cohorts_of_5_plus(db_conn):
    """The benchmark view itself (not just the API) yields real cohorts at the default floor."""
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*), max(fleet_total) FROM v_bus_benchmarks_manufacturer "
            "WHERE fleet_total >= 5"
        )
        n, max_fleet = cur.fetchone()
    assert n > 0, "expected manufacturers with cohort >= 5"
    assert max_fleet >= 5


@pytest.mark.db
@pytest.mark.graph
def test_leaderboard_search_finds_small_fleets(client):
    """q matches name or slug case-insensitively and pairs with min_n=1 to surface small fleets."""
    r = client.get("/api/buses?q=Apex&min_n=1")
    assert r.status_code == 200
    body = r.json()
    slugs = [row["slug"] for row in body["rows"]]
    assert "apex" in slugs, "Apex Space (fleet 4) must be findable by search"
    for row in body["rows"]:
        assert "apex" in (row["name"] + row["slug"]).lower()
    # The cohort floor still applies to search results when set.
    r5 = client.get("/api/buses?q=apex&min_n=5")
    assert r5.status_code == 200
    assert all(row["fleet_total"] >= 5 for row in r5.json()["rows"])


@pytest.mark.db
@pytest.mark.graph
def test_leaderboard_search_bus_group(client):
    r = client.get("/api/buses?group=bus&q=aries&min_n=1")
    assert r.status_code == 200
    assert "aries" in [row["slug"] for row in r.json()["rows"]]


@pytest.mark.db
def test_leaderboard_search_escapes_like_wildcards(client):
    """A literal % or _ in q must not act as a SQL wildcard."""
    r = client.get("/api/buses?q=%25&min_n=1")
    assert r.status_code == 200
    assert r.json()["total"] == 0
    r = client.get("/api/buses?q=____&min_n=1")
    assert r.status_code == 200
    for row in r.json()["rows"]:
        assert "____" in (row["name"] + row["slug"]).lower()


@pytest.mark.db
@pytest.mark.graph
def test_shadowed_cohort_is_discoverable_from_the_page_that_shadows_it(client):
    """Manufacturers and bus models share one /buses/{slug} namespace and manufacturers win.

    29 slugs collide today. The worst is 'arrow', where a 3-satellite manufacturer occupies the
    URL and a 666-satellite bus model has no reachable page of its own. Resolution order stays as
    it is, because changing it would relocate published URLs, so the requirement is that the
    shadowed cohort is reachable from the one shadowing it.
    """
    r = client.get("/api/buses/arrow")
    assert r.status_code == 200
    body = r.json()
    assert body["kind"] == "manufacturer"
    other = body["also_exists_as"]
    assert other is not None, "the shadowed bus model must be advertised"
    assert other["kind"] == "bus" and other["slug"] == "arrow"
    assert other["fleet_total"] > body["benchmark"]["fleet_total"]
    # And the advertised URL must actually resolve to that cohort.
    r2 = client.get(other["url"].replace("/api/buses", "/api/buses"))
    assert r2.status_code == 200
    assert r2.json()["kind"] == "bus"
    assert r2.json()["benchmark"]["fleet_total"] == other["fleet_total"]


@pytest.mark.db
@pytest.mark.graph
def test_every_colliding_slug_advertises_its_twin(client, db_conn):
    """No cohort may be unreachable. Checked across the whole collision set, not one example."""
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT manufacturer_slug FROM v_bus_benchmarks_manufacturer "
            "WHERE manufacturer_slug IS NOT NULL "
            "INTERSECT SELECT bus_slug FROM v_bus_benchmarks_bus WHERE bus_slug IS NOT NULL"
        )
        colliding = [r[0] for r in cur.fetchall()]
    assert colliding, "expected the shared-namespace collisions this test exists to cover"
    for slug in colliding:
        body = client.get(f"/api/buses/{slug}").json()
        assert body["also_exists_as"] is not None, f"{slug} shadows a cohort without advertising it"


@pytest.mark.db
@pytest.mark.graph
def test_non_colliding_slug_advertises_nothing(client):
    assert client.get("/api/buses/apex").json()["also_exists_as"] is None
