"""The graph build over consecutive nights: what each satellite's card says when the catalogs name
two owners, reuse a code, or change their minds.

Every test lands small synthetic snapshots and runs the real build_graph.run_pipeline, some of
them two nights in a row, because most of what is pinned here only went wrong on the second night.
Nothing is committed (db_conn rolls back). NORAD ids are in the identity tests' reserved range.
"""

import datetime as dt
import sys
from functools import partial
from pathlib import Path

import pytest
import yaml

REPO_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(REPO_ROOT / "scripts"))
import build_graph  # noqa: E402

from identity import enrich_operators  # noqa: E402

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
    only that one: EchoStar keeps its own codes, and a name that one of them shares with HCI."""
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
    with monkeypatch.context() as patched:
        patched.setattr(build_graph, "seed_operators",
                        partial(build_graph.seed_operators, path=old_seed))
        patched.setattr(enrich_operators, "enrich",
                        partial(enrich_operators.enrich, operator_seed_path=old_seed))
        _night(db_conn, tmp_path, 1, **night)
    assert _owner(db_conn, 910001031) == "EchoStar"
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
