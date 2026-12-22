"""The graph build over consecutive nights: what each satellite's card says when the catalogs name
two owners, reuse a code, or change their minds.

Every test lands small synthetic snapshots and runs the real build_graph.run_pipeline, some of
them two nights in a row, because most of what is pinned here only went wrong on the second night.
Nothing is committed (db_conn rolls back). NORAD ids are in the identity tests' reserved range.
"""

import datetime as dt
import select
import sys
from functools import partial
from pathlib import Path

import psycopg
import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import build_graph  # noqa: E402

from identity import bus, enrich_operators  # noqa: E402

pytestmark = pytest.mark.db

FIRST_NIGHT = dt.datetime(2026, 12, 1, 7, 10, tzinfo=dt.UTC)
_TABLES = {"satcat": "raw_satcat", "gcat": "raw_gcat_satcat", "orgs": "raw_gcat_orgs"}


def _night(conn, tmp_path, number, **feeds) -> dict:
    """Land one OK snapshot per feed named (rows are dicts of the raw table's columns) and run the
    build. Each night is loaded at its own time: now() stands still inside a transaction, and the
    status history is keyed by when a feed was loaded."""
    at = FIRST_NIGHT + dt.timedelta(days=number - 1)
    with conn.cursor() as cur:
        for feed, rows in feeds.items():
            cur.execute(
                "INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
                "VALUES (%s, 'test://nights', %s, %s, 'ok') RETURNING ingest_run_id",
                ("celestrak" if feed == "satcat" else "gcat", at, at),
            )
            run = cur.fetchone()[0]
            for row in rows:
                row = {**row, "ingest_run_id": run, "loaded_at": at}
                cur.execute(
                    f"INSERT INTO {_TABLES[feed]} ({', '.join(row)}) "
                    f"VALUES ({', '.join(['%s'] * len(row))})",
                    list(row.values()),
                )
    return build_graph.run_pipeline(conn, review_csv=tmp_path / "review.csv")


def _satcat(norad, owner="US", **columns) -> dict:
    return {"norad_cat_id": norad, "object_name": f"OBJECT {norad}", "object_id": None,
            "object_type": "PAY", "ops_status_code": "+", "owner": owner,
            "launch_date": "2020-01-01", **columns}


def _gcat(norad, owner=None, **columns) -> dict:
    return {"jcat": f"S{norad}", "norad_id": norad, "object_type": "P", "name": f"Object {norad}",
            "launch_date": "2020 Jan  1", "status": "O", "owner": owner, **columns}


def _org(code, name, state="US", org_class="C", **columns) -> dict:
    return {"code": code, "name": name, "short_name": name, "state_code": state,
            "org_type": "O", "org_class": org_class, **columns}


def _owner(conn, norad) -> str | None:
    """The canonical name of the satellite's current owner, as its card shows it."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT o.canonical_name FROM satellite s "
            "JOIN satellite_operator so ON so.satellite_id = s.satellite_id "
            " AND so.role = 'owner' AND so.valid_to IS NULL "
            "JOIN operator o ON o.operator_id = so.operator_id WHERE s.norad_id = %s",
            (norad,),
        )
        rows = cur.fetchall()
    assert len(rows) <= 1, rows
    return rows[0][0] if rows else None


# --- which organisation an owner code names ------------------------------------------------------


def test_a_joint_gcat_owner_goes_to_the_first_listed_org_that_resolves(db_conn, tmp_path):
    """GCAT gives JWST two owners, "GSFC/ESA". Looked up as one string that matched nothing, so
    the owner came from SATCAT's code and the card said "United States" (2,057 objects on
    2026-12-20). A code seen only inside a joint value still gets its operator, a trailing "?" is
    GCAT's uncertainty mark and not part of the code, and an org GCAT does not describe passes
    the credit to the next one listed."""
    orgs = [_org("GSFC", "NASA Goddard Space Flight Center"),
            _org("ESA", "European Space Agency", state="I-ESA")]
    summary = _night(
        db_conn, tmp_path, 1,
        orgs=orgs,
        satcat=[_satcat(n) for n in range(910001001, 910001006)],
        gcat=[_gcat(910001001, "GSFC/ESA"), _gcat(910001002, "ZZXXXX?/ESA"),
              _gcat(910001003, "GSFC?"), _gcat(910001004, "ZZXXXX/ZZYYYY?"),
              _gcat(910001005, "ZZXXXX/ZZYYYY?")],
    )
    assert _owner(db_conn, 910001001) == "NASA Goddard Space Flight Center"
    assert _owner(db_conn, 910001002) == "European Space Agency"
    assert _owner(db_conn, 910001003) == "NASA Goddard Space Flight Center"
    # Nothing GCAT names here is an org, so SATCAT's country code is all that is left, and the
    # build says how many satellites that happened to instead of reporting full coverage.
    assert _owner(db_conn, 910001004) == "United States"
    assert summary["gcat_owner_fell_to_country"] == {
        "satellites": 2, "values": ["ZZXXXX/ZZYYYY?"]}
    with db_conn.cursor() as cur:
        # The claim keeps GCAT's own string: the split decides the credit, not what GCAT said.
        cur.execute(
            "SELECT c.value FROM v_current_claim c JOIN satellite s USING (satellite_id) "
            "WHERE s.norad_id = 910001001 AND c.source = 'gcat' AND c.attribute = 'owner'")
        assert cur.fetchall() == [("GSFC/ESA",)]
    db_conn.rollback()


def _periods(conn, norad) -> list[tuple]:
    """(role, name, from, to) of every ownership row the build wrote for the satellite."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT so.role, o.canonical_name, so.valid_from, so.valid_to FROM satellite s "
            "JOIN satellite_operator so USING (satellite_id) JOIN operator o USING (operator_id) "
            "WHERE s.norad_id = %s ORDER BY so.role, so.valid_from, o.canonical_name", (norad,))
        return cur.fetchall()


def test_the_other_owners_of_a_joint_satellite_are_its_partners(db_conn, tmp_path):
    """Each organisation GCAT lists is named once: the first as owner, the rest as partners. A
    code that is only a country, and one GCAT does not describe, name no partner. The next night
    writes the same rows again, and takes a partner off that GCAT no longer lists."""
    orgs = [_org("GSFC", "NASA Goddard Space Flight Center"), _org("NOAA", "NOAA"),
            _org("ESA", "European Space Agency", state="I-ESA"),
            _org("ZZLAND", "Test Country", org_class="ZZ")]
    satellites = {910001071: "GSFC/ESA", 910001072: "ZZXXXX/ESA?/GSFC/ESA",
                  910001073: "ESA/ZZLAND", 910001074: "GSFC"}
    satcat = [_satcat(n) for n in satellites]
    summary = _night(db_conn, tmp_path, 1, orgs=orgs, satcat=satcat,
                     gcat=[_gcat(n, owner) for n, owner in satellites.items()])
    launch = dt.date(2020, 1, 1)
    goddard, esa = "NASA Goddard Space Flight Center", "European Space Agency"
    joint = [("owner", goddard, launch, None), ("partner", esa, launch, None)]
    assert _periods(db_conn, 910001071) == joint
    assert _periods(db_conn, 910001072) == [
        ("owner", esa, launch, None), ("partner", goddard, launch, None)]
    assert _periods(db_conn, 910001073) == [("owner", esa, launch, None)]
    assert _periods(db_conn, 910001074) == [("owner", goddard, launch, None)]
    assert summary["joint_satellites"] == 2

    _night(db_conn, tmp_path, 2, orgs=orgs, satcat=satcat,
           gcat=[_gcat(910001071, "GSFC/ESA"), _gcat(910001072, "NOAA/GSFC"),
                 _gcat(910001073, "ESA"), _gcat(910001074, "GSFC")])
    assert _periods(db_conn, 910001071) == joint
    assert _periods(db_conn, 910001072) == [
        ("owner", "NOAA", launch, None), ("partner", goddard, launch, None)]


def test_a_partner_that_buys_the_owner_is_the_owner_from_then_on(db_conn, tmp_path):
    """The card must not say "SES, with SES"."""
    orgs = [_org("ZZOLD", "Test Old Owner", org_class="B"),
            _org("ZZBUY", "Test Buyer", org_class="B")]
    feeds = {"orgs": orgs, "satcat": [_satcat(910001081)],
             "gcat": [_gcat(910001081, "ZZOLD/ZZBUY")]}
    _night(db_conn, tmp_path, 1, **feeds)
    with db_conn.cursor() as cur:
        cur.execute(
            "INSERT INTO operator_relationship (parent_id, child_id, relationship, valid_from, "
            "source) SELECT p.operator_id, c.operator_id, 'acquired_by', '2024-07-01', 'test' "
            "FROM operator p, operator c "
            "WHERE p.canonical_name = 'Test Buyer' AND c.canonical_name = 'Test Old Owner'")
        assert cur.rowcount == 1
    _night(db_conn, tmp_path, 2, **feeds)
    launch, deal = dt.date(2020, 1, 1), dt.date(2024, 7, 1)
    assert _periods(db_conn, 910001081) == [
        ("owner", "Test Old Owner", launch, deal), ("owner", "Test Buyer", deal, None),
        ("partner", "Test Buyer", launch, deal)]


def test_a_gcat_code_is_not_hidden_by_an_operator_named_like_it(db_conn, tmp_path):
    """GCAT's code MDA is the US Missile Defense Agency; the Canadian company named "MDA" has the
    code MDABC2. With names and codes in one table, names first, the agency's ten satellites moved
    to the company the night after the company's first satellite appeared."""
    agency, company = (_org("MDA", "Missile Defense Agency", org_class="D"),
                       _org("MDABC2", "MDA", state="CA", org_class="B"))
    _night(db_conn, tmp_path, 1, orgs=[agency, company],
           satcat=[_satcat(910001011)], gcat=[_gcat(910001011, "MDA")])
    assert _owner(db_conn, 910001011) == "Missile Defense Agency"
    for night in (2, 3):
        _night(db_conn, tmp_path, night, orgs=[agency, company],
               satcat=[_satcat(910001011), _satcat(910001012, "CA")],
               gcat=[_gcat(910001011, "MDA"), _gcat(910001012, "MDABC2")])
        assert _owner(db_conn, 910001011) == "Missile Defense Agency"
        assert _owner(db_conn, 910001012) == "MDA"
    db_conn.rollback()


def test_a_satcat_code_is_not_read_as_a_gcat_code(db_conn, tmp_path):
    """The two catalogs use the same letters for different owners: SATCAT's SKOR is South Korea,
    whatever GCAT files under it. Each claim is looked up among its own catalog's codes."""
    _night(db_conn, tmp_path, 1, orgs=[_org("SKOR", "ZZ Skorpion Test Works", org_class="B")],
           satcat=[_satcat(910001021, "SKOR"), _satcat(910001022)],
           gcat=[_gcat(910001022, "SKOR")])
    assert _owner(db_conn, 910001021) == "Republic of Korea"
    assert _owner(db_conn, 910001022) == "ZZ Skorpion Test Works"
    db_conn.rollback()


def _aliases(conn, operator, source) -> set[str]:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT alias FROM operator_alias JOIN operator USING (operator_id) "
            "WHERE canonical_name = %s AND source = %s", (operator, source))
        return {row[0] for row in cur.fetchall()}


def test_hughes_communications_satellites_leave_echostar_on_the_night_after_migration_0030(
        db_conn, tmp_path, monkeypatch):
    """Night 1 runs the seed as it was, with HCI among EchoStar's codes, and leaves the aliases
    that production holds. Migration 0030 and the corrected seed then move the satellite, and
    only that one: EchoStar keeps its own codes, and a name that one of them shares with HCI.

    A rollback runs the old seed once more. The migration counts as applied by then, so after the
    next deploy the corrected seed has to move the satellite back on its own."""
    seed = yaml.safe_load((REPO_ROOT / "identity" / "operator_seed.yml").read_text())
    [echostar] = [op for op in seed["operators"] if op["name"] == "EchoStar"]
    echostar["gcat_codes"].append("HCI")
    seed["operators"] = [op for op in seed["operators"] if "Hughes Comm" not in op["name"]]
    old_seed = tmp_path / "old_seed.yml"
    old_seed.write_text(yaml.safe_dump(seed))
    night = {
        "orgs": [
            _org("HCI", "Hughes Communications Inc.", org_class="B", short_name="Hughes"),
            _org("HNS", "Hughes Network Systems", org_class="B", short_name="Hughes"),
        ],
        "satcat": [_satcat(910001031), _satcat(910001032)],
        "gcat": [_gcat(910001031, "HCI"), _gcat(910001032, "HNS")],
    }
    with db_conn.cursor() as cur:
        # A populated database may have been built since: take HCI back from its new operator.
        cur.execute("DELETE FROM operator_alias USING operator o "
                    "WHERE operator_alias.operator_id = o.operator_id "
                    "AND o.canonical_name = 'Hughes Communications Inc.'")

    def old_night(number):
        with monkeypatch.context() as patched:
            patched.setattr(build_graph, "seed_operators",
                            partial(build_graph.seed_operators, path=old_seed))
            patched.setattr(enrich_operators, "enrich",
                            partial(enrich_operators.enrich, operator_seed_path=old_seed))
            _night(db_conn, tmp_path, number, **night)
        assert _owner(db_conn, 910001031) == "EchoStar"

    old_night(1)
    assert {"HCI", "Hughes Communications Inc."} <= _aliases(db_conn, "EchoStar", "gcat_orgs")

    migration = (REPO_ROOT / "db/migrations/0030_hughes_communications.sql").read_text()
    for number in (2, 3):  # the migration is harmless to run again
        with db_conn.cursor() as cur:
            cur.execute(migration)
        _night(db_conn, tmp_path, number, **night)
        assert _owner(db_conn, 910001031) == "Hughes Communications Inc."
        assert _owner(db_conn, 910001032) == "EchoStar"
        assert "HCI" not in _aliases(db_conn, "EchoStar", "gcat")
        assert _aliases(db_conn, "EchoStar", "gcat_orgs") >= {"HNS", "Hughes"}
        assert not {"HCI", "Hughes Communications Inc."} & _aliases(db_conn, "EchoStar",
                                                                    "gcat_orgs")

    old_night(4)
    _night(db_conn, tmp_path, 5, **night)
    assert _owner(db_conn, 910001031) == "Hughes Communications Inc."
    assert _owner(db_conn, 910001032) == "EchoStar"
    db_conn.rollback()


def test_an_organisation_known_only_by_its_satcat_code_has_a_class(db_conn, tmp_path):
    """The rest of the site takes an operator without a class for a country or a placeholder.
    Seven of SATCAT's codes name organisations that no GCAT name matches, so Arabsat's satellites
    counted as known only by country. The rows already stored get a class and keep their ids; a
    country and a placeholder still have none."""
    classes = {"AB": "commercial", "ABS": "commercial", "AC": "commercial", "EUME": "civil",
               "NICO": "commercial", "RASC": "commercial", "SEAL": "commercial",
               "JPN": None, "FGER": None, "TBD": None, "ISS": None}

    def operators() -> dict[str, tuple[int, str | None]]:
        with db_conn.cursor() as cur:
            cur.execute("SELECT a.alias, o.operator_id, o.operator_class FROM operator_alias a "
                        "JOIN operator o USING (operator_id) "
                        "WHERE a.source = 'satcat_sources' AND a.alias = ANY(%s)", (list(classes),))
            return {code: (operator_id, opclass) for code, operator_id, opclass in cur.fetchall()}

    satcat = [_satcat(910001061 + i, code) for i, code in enumerate(classes)]
    _night(db_conn, tmp_path, 1, satcat=satcat)
    first = operators()
    with db_conn.cursor() as cur:  # as production holds them
        cur.execute("UPDATE operator SET operator_class = NULL WHERE operator_id = ANY(%s)",
                    ([operator_id for operator_id, _ in first.values()],))
    _night(db_conn, tmp_path, 2, satcat=satcat)
    second = operators()
    assert {code: opclass for code, (_, opclass) in second.items()} == classes
    assert {code: operator_id for code, (operator_id, _) in second.items()} \
        == {code: operator_id for code, (operator_id, _) in first.items()}
    db_conn.rollback()


def test_an_operator_and_a_manufacturer_name_their_country(db_conn, tmp_path):
    """Both pages printed GCAT's state code ("ArkEdge · J") beside a few countries that were
    spelled out. A code identity/countries.py does not list is shown as it is."""
    orgs = [_org("ZZKAI", "ZZ Kaisha", state="J", org_class="B"),
            _org("ZZNEW", "ZZ Newland Space", state="XQZ", org_class="B")]
    _night(db_conn, tmp_path, 1, orgs=orgs, satcat=[_satcat(910001081), _satcat(910001082)],
           gcat=[_gcat(910001081, "ZZKAI", manufacturer="ZZKAI"),
                 _gcat(910001082, "ZZNEW", manufacturer="ZZNEW")])
    bus.build(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT sb.manufacturer_slug, sb.manufacturer_country, o.country FROM satellite_bus sb "
            "JOIN satellite_operator so ON so.satellite_id = sb.satellite_id "
            "JOIN operator o ON o.operator_id = so.operator_id "
            "WHERE sb.manufacturer_slug IN ('zzkai', 'zznew') AND so.valid_to IS NULL ORDER BY 1")
        assert cur.fetchall() == [("zzkai", "Japan", "Japan"), ("zznew", "XQZ", "XQZ")]
    db_conn.rollback()


# --- what a later night corrects -----------------------------------------------------------------


def test_a_satellite_first_seen_without_a_launch_date_gets_its_owner_later(db_conn, tmp_path):
    """Ownership starts at the launch, so a satellite without a launch date has no owner. The
    date was only ever written when the row was created: one that arrived blank stayed blank,
    and the satellite stayed without an owner whatever the catalogs said afterwards."""
    orgs = [_org("ZZACME", "ZZ Acme Orbital", org_class="B")]
    _night(db_conn, tmp_path, 1, orgs=orgs,
           satcat=[_satcat(910001041, launch_date=None)],
           gcat=[_gcat(910001041, "ZZACME", launch_date=None)])
    assert _owner(db_conn, 910001041) is None
    _night(db_conn, tmp_path, 2, orgs=orgs,
           satcat=[_satcat(910001041, launch_date="2026-12-01", object_id="2026-280A")],
           gcat=[_gcat(910001041, "ZZACME", launch_date="2026 Dec  1", piece="2026-280A")])
    assert _owner(db_conn, 910001041) == "ZZ Acme Orbital"
    with db_conn.cursor() as cur:
        cur.execute("SELECT cospar_id, launch_date FROM satellite WHERE norad_id = 910001041")
        assert cur.fetchone() == ("2026-280A", dt.date(2026, 12, 1))
    db_conn.rollback()


def _statuses(conn, norad) -> list[tuple[str, str]]:
    """(status, source) rows of the satellite's history, in the order every reader picks from:
    the first one is the status on its card."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT h.canonical_status, h.source FROM satellite_status_history h "
            "JOIN satellite s USING (satellite_id) WHERE s.norad_id = %s "
            "ORDER BY h.observed_at DESC, h.source", (norad,))
        return cur.fetchall()


def test_a_status_its_source_takes_back_becomes_unknown(db_conn, tmp_path):
    """Readers take the newest row of the status history, so when no source gives a status any
    more, writing nothing left the old one standing: a satellite SATCAT stopped calling
    operational stayed in the active fleet, and an object GCAT put back in orbit stayed
    reentered. The withdrawal is now a row of its own."""
    question, reentered, blanked, satcat_only, control, never = range(910001051, 910001057)

    def night(number, gcat, **satcat):
        """SATCAT gives each satellite named its status and the others none. GCAT gives `gcat`
        to reentered and control, has the others in orbit, and does not list satcat_only."""
        rows = {"question": question, "reentered": reentered, "blanked": blanked,
                "satcat_only": satcat_only, "control": control, "never": never}
        _night(
            db_conn, tmp_path, number,
            satcat=[_satcat(n, ops_status_code=satcat.get(name)) for name, n in rows.items()],
            gcat=[_gcat(n, status="O") for n in (question, blanked, never)]
            + [_gcat(n, status=gcat, decay_date="2026 Nov 20" if gcat == "R" else None)
               for n in (reentered, control)],
        )

    night(1, "R", question="+", blanked="+", satcat_only="+", control="+", never="?")
    assert _statuses(db_conn, question) == [("ACTIVE", "satcat")]
    assert _statuses(db_conn, reentered) == [("DECAYED", "gcat")]
    assert _statuses(db_conn, control) == [("DECAYED", "gcat")]

    for number in (2, 3):  # a second night with nothing new to say adds no row
        night(number, "O", question="?", control="+", never="?")
        assert _statuses(db_conn, question) == [("UNKNOWN", "satcat"), ("ACTIVE", "satcat")]
        assert _statuses(db_conn, reentered) == [("UNKNOWN", "gcat"), ("DECAYED", "gcat")]
        assert _statuses(db_conn, blanked) == [("UNKNOWN", "satcat"), ("ACTIVE", "satcat")]
        assert _statuses(db_conn, satcat_only) == [("UNKNOWN", "satcat"), ("ACTIVE", "satcat")]
        # SATCAT still says it is operational, so there is a status to fall back on.
        assert _statuses(db_conn, control)[0] == ("ACTIVE", "satcat")
        # An object that never had a status has nothing to take back.
        assert _statuses(db_conn, never) == []

    night(4, "O", question="+", control="+", never="?")
    assert _statuses(db_conn, question)[0] == ("ACTIVE", "satcat")
    db_conn.rollback()


def test_a_status_that_is_back_before_the_feed_runs_again_is_shown(db_conn, tmp_path):
    """The build runs twice a day and each feed is read once, so every second build finds the
    withdrawal of the one before it in the place its own row belongs in. A code SATCAT starts to
    use has no mapping yet and makes the satellite unknown. Adding the mapping, which is what the
    summary's list of unmapped codes is for, showed nothing until SATCAT was read again."""
    _night(db_conn, tmp_path, 1, satcat=[_satcat(910001057)])
    summary = _night(db_conn, tmp_path, 2, satcat=[_satcat(910001057, ops_status_code="N")])
    assert ("satcat", "N") in summary["unmapped_status"]
    assert _statuses(db_conn, 910001057) == [("UNKNOWN", "satcat"), ("ACTIVE", "satcat")]

    with db_conn.cursor() as cur:
        cur.execute("INSERT INTO status_mapping (source, source_value, canonical_status) "
                    "VALUES ('satcat', 'N', 'INACTIVE')")
    _night(db_conn, tmp_path, 2)
    assert _statuses(db_conn, 910001057) == [("INACTIVE", "satcat"), ("ACTIVE", "satcat")]
    db_conn.rollback()


class _FullSizeCursor(psycopg.Cursor):
    """In a pipeline, sends nothing until the replies to all it has sent are back. A build of
    70,000 satellites always gets into that state and one of ten never does."""

    def execute(self, query, params=None, **options):
        pgconn = self.connection.pgconn
        if pgconn.pipeline_status:
            pgconn.send_flush_request()
            pgconn.flush()
            select.select([pgconn.socket], [], [], 0.05)
        return super().execute(query, params, **options)


def test_a_full_size_build_reads_the_right_reply(db_conn, tmp_path):
    """resolve() queues its writes in a pipeline and reads a few results in between. A cursor used
    for both is handed the reply to one of its writes as soon as that is back, so the count of
    withdrawn statuses stopped the build on a catalog of 70,000 satellites and on no smaller one."""
    first, second = _satcat(910001091), _satcat(910001092)
    _night(db_conn, tmp_path, 1, satcat=[first, second])
    db_conn.cursor_factory = _FullSizeCursor
    summary = _night(db_conn, tmp_path, 2, satcat=[{**first, "ops_status_code": None}, second])
    assert summary["status_withdrawn"] == 1
    db_conn.rollback()
