"""DB-backed resolver tests: precedence, status fall-through, and SCD2 temporal ownership."""

import datetime as dt
import sys
from pathlib import Path

import pytest

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / "scripts"))
import build_graph  # noqa: E402

from identity import resolve  # noqa: E402
from tests.claimfix import seed_claim  # noqa: E402

pytestmark = pytest.mark.db

OBS = dt.datetime(2023, 1, 1, tzinfo=dt.timezone.utc)


def _run(cur):
    cur.execute(
        "INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
        "VALUES ('satcat', 'test://t4', now(), now(), 'ok') RETURNING ingest_run_id"
    )
    return cur.fetchone()[0]


def _sat(cur, norad, launch=None):
    cur.execute(
        "INSERT INTO satellite (norad_id, canonical_name, launch_date) "
        "VALUES (%s, 'placeholder', %s) RETURNING satellite_id",
        (norad, launch),
    )
    return cur.fetchone()[0]


def _assert_row(cur, sat_id, attribute, value, source, run):
    # The resolver reads each source's current claim through a key that identifies the
    # satellite (v_current_claim, migration 0023).
    seed_claim(cur, sat_id, source, attribute, value, run, at=OBS)


def _operator_id(cur, name):
    cur.execute("SELECT operator_id FROM operator WHERE canonical_name = %s", (name,))
    return cur.fetchone()[0]


def test_scalar_precedence_honored_per_attribute(db_conn):
    build_graph.seed_status_map(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        sat = _sat(cur, 910000301)
        # name precedence [ucs, gcat, satcat] -> ucs wins
        _assert_row(cur, sat, "name", "Commercial Name", "ucs", run)
        _assert_row(cur, sat, "name", "GCAT Name", "gcat", run)
        _assert_row(cur, sat, "name", "SATCAT NAME", "satcat", run)
        # object_type precedence [gcat, satcat] -> gcat wins
        _assert_row(cur, sat, "object_type", "DEBRIS", "gcat", run)
        _assert_row(cur, sat, "object_type", "PAYLOAD", "satcat", run)
        # decay_date precedence [spacetrack_decay, satcat, gcat] -> satcat wins (spacetrack absent)
        _assert_row(cur, sat, "decay_date", "2024-01-01", "satcat", run)
        _assert_row(cur, sat, "decay_date", "2025 Feb 2", "gcat", run)

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT canonical_name, object_type, decay_date FROM satellite WHERE satellite_id=%s",
            (sat,),
        )
        name, obj_type, decay = cur.fetchone()
    assert name == "Commercial Name"
    assert obj_type == "DEBRIS"
    assert decay == dt.date(2024, 1, 1)
    db_conn.rollback()


def test_status_precedence_and_unknown_fallthrough(db_conn):
    build_graph.seed_status_map(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        # GCAT 'R' (DECAYED) is authoritative and wins over SATCAT '+'
        decayed = _sat(cur, 910000311)
        _assert_row(cur, decayed, "status", "R", "gcat", run)
        _assert_row(cur, decayed, "status", "+", "satcat", run)
        # GCAT 'O' maps to UNKNOWN -> falls through to SATCAT '+' (ACTIVE)
        active = _sat(cur, 910000312)
        _assert_row(cur, active, "status", "O", "gcat", run)
        _assert_row(cur, active, "status", "+", "satcat", run)

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT canonical_status, source FROM satellite_status_history WHERE satellite_id=%s",
            (decayed,),
        )
        assert cur.fetchone() == ("DECAYED", "gcat")
        cur.execute(
            "SELECT canonical_status, source FROM satellite_status_history WHERE satellite_id=%s",
            (active,),
        )
        assert cur.fetchone() == ("ACTIVE", "satcat")
    db_conn.rollback()


def test_unmapped_status_resolves_unknown_and_is_counted(db_conn):
    build_graph.seed_status_map(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        sat = _sat(cur, 910000321)
        _assert_row(cur, sat, "status", "ZZZ", "satcat", run)

    stats = resolve.resolve(db_conn)

    assert ("satcat", "ZZZ") in stats["unmapped_status"]
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT count(*) FROM satellite_status_history WHERE satellite_id=%s", (sat,)
        )
        assert cur.fetchone()[0] == 0, "unmapped status must not write a resolved history row"
    db_conn.rollback()


def test_a_status_lost_with_its_link_is_unknown_before_the_feed_runs_again(db_conn):
    """A retired link takes the satellite's claims away on a night its feed did not run, so the
    withdrawal is observed at the very time the old row was. The old row is corrected in place:
    a second row for that source and time cannot exist, and skipping it would leave the
    satellite reentered until the feed's next run. The same holds the other way round, for a link
    that is back before then."""
    build_graph.seed_status_map(db_conn)
    with db_conn.cursor() as cur:
        sat = _sat(cur, 910000371)
        _assert_row(cur, sat, "status", "R", "gcat", _run(cur))
        resolve.resolve(db_conn)
        cur.execute("UPDATE satellite_identifier SET valid_to = current_date "
                    "WHERE satellite_id = %s AND source = 'gcat'", (sat,))
        stats = resolve.resolve(db_conn)
        history = ("SELECT canonical_status, source, observed_at FROM satellite_status_history "
                   "WHERE satellite_id = %s")
        cur.execute(history, (sat,))
        assert cur.fetchall() == [("UNKNOWN", "gcat", OBS)]
        assert stats["status_withdrawn"] >= 1

        cur.execute("UPDATE satellite_identifier SET valid_to = NULL "
                    "WHERE satellite_id = %s AND source = 'gcat'", (sat,))
        resolve.resolve(db_conn)
        cur.execute(history, (sat,))
        assert cur.fetchall() == [("DECAYED", "gcat", OBS)]
    db_conn.rollback()


def test_an_owner_code_is_matched_by_case_first_and_an_operator_name_last(db_conn):
    """Within its own catalog's codes a claim takes the code spelled exactly like it before one
    that differs in case, and any of them before an operator that is merely named like it. The
    name still matches when no code does."""
    with db_conn.cursor() as cur:
        run = _run(cur)
        operators = {}
        for name, alias, source in (
            ("OEI Code Lower", "Zzqx", "gcat_orgs"), ("OEI Code Upper", "ZZQX", "gcat_orgs"),
            ("OEI Other Catalog", "ZZQX", "satcat_sources"), ("ZZQX", "ZZQX by name", "seed"),
        ):
            cur.execute("INSERT INTO operator (canonical_name) VALUES (%s) RETURNING operator_id",
                        (name,))
            operators[name] = cur.fetchone()[0]
            cur.execute("INSERT INTO operator_alias (operator_id, alias, source) "
                        "VALUES (%s, %s, %s)", (operators[name], alias, source))
        expected = {}
        for i, (source, value, name) in enumerate((
            ("gcat", "ZZQX", "OEI Code Upper"), ("gcat", "Zzqx", "OEI Code Lower"),
            ("gcat", "zzqx", "OEI Code Lower"),  # neither spelling: the older operator's code
            ("satcat", "zzqx", "OEI Other Catalog"), ("gcat", "zzqx by name", "ZZQX"),
            ("ucs", "ZZQX", "ZZQX"), ("ucs", "Zzqx", "ZZQX"),  # UCS writes names, not codes
        )):
            sat = _sat(cur, 910000361 + i, launch=dt.date(2020, 1, 1))
            _assert_row(cur, sat, "owner", value, source, run)
            expected[sat] = operators[name]

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute("SELECT satellite_id, operator_id FROM satellite_operator "
                    "WHERE satellite_id = ANY(%s)", (list(expected),))
        assert dict(cur.fetchall()) == expected
    db_conn.rollback()


def test_scd2_split_for_pre_acquisition_launch(db_conn):
    build_graph.seed_operators(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        oneweb = _operator_id(cur, "OneWeb")
        eutelsat = _operator_id(cur, "Eutelsat")
        sat = _sat(cur, 910000331, launch=dt.date(2020, 1, 1))  # before 2023-09-28 close
        _assert_row(cur, sat, "owner", "OneWeb", "gcat", run)

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT operator_id, valid_from, valid_to FROM satellite_operator "
            "WHERE satellite_id=%s ORDER BY valid_from",
            (sat,),
        )
        rows = cur.fetchall()
    assert rows == [
        (oneweb, dt.date(2020, 1, 1), dt.date(2023, 9, 28)),
        (eutelsat, dt.date(2023, 9, 28), None),
    ]
    db_conn.rollback()


def test_a_satellite_gone_before_the_takeover_stays_with_its_owner(db_conn):
    """The buyer gets what was still up on the day the deal closed. INTELSAT V F9 reentered in
    1984 and was shown as owned by SES, which bought Intelsat in 2025."""
    build_graph.seed_operators(db_conn)
    launch, deal = dt.date(2021, 2, 1), dt.date(2023, 9, 28)
    with db_conn.cursor() as cur:
        run = _run(cur)
        oneweb, eutelsat = _operator_id(cur, "OneWeb"), _operator_id(cur, "Eutelsat")
        kept = [(oneweb, launch, None)]
        handed_over = [(oneweb, launch, deal), (eutelsat, deal, None)]
        expected = {}
        for norad, decayed, periods in ((910000361, "2022-03-05", kept),
                                        (910000362, "2023-09-27", kept),
                                        (910000363, "2023-09-28", handed_over),
                                        (910000364, "2024-06-01", handed_over)):
            sat = _sat(cur, norad, launch=launch)
            _assert_row(cur, sat, "owner", "ONEWEB", "gcat", run)
            _assert_row(cur, sat, "decay_date", decayed, "satcat", run)
            expected[sat] = periods

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        for sat, periods in expected.items():
            cur.execute("SELECT operator_id, valid_from, valid_to FROM satellite_operator "
                        "WHERE satellite_id = %s ORDER BY valid_from", (sat,))
            assert cur.fetchall() == periods
    db_conn.rollback()


def test_scd2_single_row_for_post_acquisition_launch(db_conn):
    build_graph.seed_operators(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        oneweb = _operator_id(cur, "OneWeb")
        sat = _sat(cur, 910000341, launch=dt.date(2024, 1, 1))  # after the close date
        _assert_row(cur, sat, "owner", "OneWeb", "gcat", run)

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT operator_id, valid_from, valid_to FROM satellite_operator "
            "WHERE satellite_id=%s",
            (sat,),
        )
        rows = cur.fetchall()
    assert rows == [(oneweb, dt.date(2024, 1, 1), None)]
    db_conn.rollback()


def test_scd2_launch_exactly_on_split_date_is_single_row(db_conn):
    """The exact boundary the strict `<` exists to decide: launch_date == the M&A valid_from
    (2023-09-28). `launch < split` is False, so the else branch fires -> a single open-ended row,
    no pre/post split. Regression guard: flipping `<` to `<=` would silently split this instead."""
    build_graph.seed_operators(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        oneweb = _operator_id(cur, "OneWeb")
        sat = _sat(cur, 910000351, launch=dt.date(2023, 9, 28))  # exactly the close date
        _assert_row(cur, sat, "owner", "OneWeb", "gcat", run)

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT operator_id, valid_from, valid_to FROM satellite_operator "
            "WHERE satellite_id=%s ORDER BY valid_from",
            (sat,),
        )
        rows = cur.fetchall()
    assert rows == [(oneweb, dt.date(2023, 9, 28), None)]
    db_conn.rollback()


def test_scd2_launch_one_day_before_split_is_two_rows(db_conn):
    """One day before the split (2023-09-27) `launch < split` is True -> the pre/post split fires:
    OneWeb [launch, 2023-09-28), Eutelsat [2023-09-28, NULL). Pairs with the exact-boundary test to
    pin both sides of the strict comparison."""
    build_graph.seed_operators(db_conn)
    with db_conn.cursor() as cur:
        run = _run(cur)
        oneweb = _operator_id(cur, "OneWeb")
        eutelsat = _operator_id(cur, "Eutelsat")
        sat = _sat(cur, 910000352, launch=dt.date(2023, 9, 27))  # one day before the close
        _assert_row(cur, sat, "owner", "OneWeb", "gcat", run)

    resolve.resolve(db_conn)

    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT operator_id, valid_from, valid_to FROM satellite_operator "
            "WHERE satellite_id=%s ORDER BY valid_from",
            (sat,),
        )
        rows = cur.fetchall()
    assert rows == [
        (oneweb, dt.date(2023, 9, 27), dt.date(2023, 9, 28)),
        (eutelsat, dt.date(2023, 9, 28), None),
    ]
    db_conn.rollback()


def test_display_names_yml_is_well_formed():
    """Every override names its target by NORAD id, provides a non-empty name, and records the
    resolved name it replaces so the curation stays auditable."""
    import pathlib

    import yaml

    spec = yaml.safe_load(
        (pathlib.Path(__file__).parent.parent / "identity" / "display_names.yml").read_text()
    )
    entries = spec["display_names"]
    assert entries, "the override list exists to be used"
    ids = [e["norad_id"] for e in entries]
    assert len(ids) == len(set(ids)), "one override per object"
    for e in entries:
        assert isinstance(e["norad_id"], int)
        assert e["name"].strip()
        assert e["replaces"].strip()
        assert "—" not in e["name"]


@pytest.mark.db
def test_famous_objects_carry_curated_display_names(db_conn):
    """After a resolve run, the reachability and search surfaces must say 'ISS (Zarya)' and
    'NOAA-19', not '77KM No. 175-01' and \"NOAA N'\"."""
    from identity.resolve import _apply_display_name_overrides

    _apply_display_name_overrides(db_conn)
    with db_conn.cursor() as cur:
        cur.execute(
            "SELECT norad_id, canonical_name FROM satellite "
            "WHERE norad_id IN (25544, 33591, 28654)"
        )
        names = dict(cur.fetchall())
    db_conn.rollback()
    if not names:
        pytest.skip("famous objects not present in this database")
    assert names.get(25544) == "ISS (Zarya)"
    assert names.get(33591) == "NOAA-19"
    assert names.get(28654) == "NOAA-18"


@pytest.mark.db
def test_the_override_count_is_right_inside_a_pipeline(db_conn, tmp_path):
    """build_graph runs resolve() inside conn.pipeline(), where a cursor's rowcount reads -1
    until the results are synced. Summing rowcount printed "display name overrides: -8" in the
    2026-11-13 nightly logs. The count must be the rows that changed, in a pipeline or not."""
    from identity.resolve import _apply_display_name_overrides

    overrides = tmp_path / "display_names.yml"
    overrides.write_text(
        "display_names:\n"
        "  - {norad_id: 910000901, name: 'Curated Name', replaces: 'placeholder'}\n"
        "  - {norad_id: 910000902, name: 'placeholder', replaces: 'placeholder'}\n"
        "  - {norad_id: 910000903, name: 'Not In This Catalog', replaces: 'x'}\n"
    )
    try:
        with db_conn.cursor() as cur:
            _sat(cur, 910000901)
            _sat(cur, 910000902)
        with db_conn.pipeline():
            first = _apply_display_name_overrides(db_conn, overrides)
        with db_conn.pipeline():
            second = _apply_display_name_overrides(db_conn, overrides)
        with db_conn.cursor() as cur:
            cur.execute("SELECT canonical_name FROM satellite WHERE norad_id = 910000901")
            name = cur.fetchone()[0]
    finally:
        db_conn.rollback()
    # One name differed and changed; one already matched; one names no satellite here.
    assert first == 1
    assert second == 0
    assert name == "Curated Name"


@pytest.mark.db
def test_a_duplicate_override_resolves_to_the_last_entry_every_run(db_conn, tmp_path):
    """Two entries for one NORAD id must not flip the name between runs (a set-based UPDATE
    with both rows would apply whichever differs from the current name). The last one wins, as
    it did when each entry was its own UPDATE."""
    from identity.resolve import _apply_display_name_overrides

    overrides = tmp_path / "display_names.yml"
    overrides.write_text(
        "display_names:\n"
        "  - {norad_id: 910000904, name: 'First', replaces: 'placeholder'}\n"
        "  - {norad_id: 910000904, name: 'Second', replaces: 'placeholder'}\n"
    )
    names = []
    try:
        with db_conn.cursor() as cur:
            _sat(cur, 910000904)
        for _ in range(3):
            with db_conn.pipeline():
                _apply_display_name_overrides(db_conn, overrides)
            with db_conn.cursor() as cur:
                cur.execute("SELECT canonical_name FROM satellite WHERE norad_id = 910000904")
                names.append(cur.fetchone()[0])
    finally:
        db_conn.rollback()
    assert names == ["Second", "Second", "Second"]


@pytest.mark.db
def test_each_source_contributes_its_current_claim_and_the_greater_key_wins_a_tie(db_conn):
    """One open claim per (source, key, attribute); a satellite holding two keys for a source
    (merged objects) has two, and the greater key wins, as the old tie-break had it. A claim
    through a retired key is not the satellite's, and neither is a claim the feed no longer
    makes, even through a current key (the ledger kept its newest copy; the claim model does
    not: what a source currently says is the question). "Last observed" is when the feed last
    ran and still made the claim, not when the claim was first made."""
    later = OBS + dt.timedelta(days=400)
    try:
        with db_conn.cursor() as cur:
            first, run = _run(cur), _run(cur)
            sat = _sat(cur, 970000101)
            seed_claim(cur, sat, "satcat", "owner", "WAS", first, key="k1", at=OBS)
            cur.execute("UPDATE claim SET closed_run = %s, observed_to = observed_from "
                        "WHERE source = 'satcat' AND value = 'WAS'", (run,))
            seed_claim(cur, sat, "satcat", "owner", "NEW", run, key="k1", at=OBS)
            seed_claim(cur, sat, "gcat", "owner", "FROM-K1", first, key="k1", at=OBS)
            seed_claim(cur, sat, "gcat", "owner", "FROM-K2", first, key="k2", at=OBS)
            seed_claim(cur, sat, "gcat", "status", "GONE", first, key="k2", at=OBS)
            cur.execute("UPDATE claim SET closed_run = %s, observed_to = observed_from "
                        "WHERE source = 'gcat' AND value = 'GONE'", (run,))
            # GCAT ran again later and still made the owner claims: last observed moves on.
            seed_claim(cur, sat, "gcat", "name", "N", run, key="k2", at=later)
            seed_claim(cur, sat, "ucs", "owner", "STALE", run, key="k1", at=OBS)
            cur.execute("UPDATE satellite_identifier SET valid_to = '2026-10-01' "
                        "WHERE satellite_id = %s AND source = 'ucs'", (sat,))
            owners = resolve._assertions(db_conn, "owner")[sat]
            statuses = resolve._assertions(db_conn, "status").get(sat, {})
        assert owners == {"satcat": ("NEW", OBS), "gcat": ("FROM-K2", later)}
        assert statuses == {}
    finally:
        db_conn.rollback()


@pytest.mark.db
def test_a_gcat_phase_date_is_a_decay_only_under_a_decayed_phase(db_conn):
    """GCAT's DDate is the time a phase ended and Status the event that ended it: a reentry
    (R) date is a decay, so is a probable one (R?: GCAT's uncertainty mark, the phase
    unchanged), a grapple (GRP) date is not, and SATCAT's own decay date is taken as before.
    An object whose card was given a grapple date earlier (the ISS, 1998-12-06) has it
    retracted. The status is read on the same key as the date: a merged object whose greater
    key reentered keeps no date from its lesser, grappled key."""
    try:
        with db_conn.cursor() as cur:
            cur.execute("INSERT INTO status_mapping (source, source_value, canonical_status) "
                        "VALUES ('gcat', 'R', 'DECAYED'), ('gcat', 'GRP', 'UNKNOWN') "
                        "ON CONFLICT DO NOTHING")
            run = _run(cur)
            grappled, reentered, both, probably, merged = (
                _sat(cur, n) for n in (970000111, 970000112, 970000113, 970000114, 970000115))
            cur.execute("UPDATE satellite SET decay_date = '1998-12-06' WHERE satellite_id = %s",
                        (grappled,))
            seed_claim(cur, grappled, "gcat", "status", "GRP", run, key="S970000111")
            seed_claim(cur, grappled, "gcat", "decay_date", "1998 Dec  6 2347:02", run,
                       key="S970000111")
            seed_claim(cur, reentered, "gcat", "status", "R", run, key="S970000112")
            seed_claim(cur, reentered, "gcat", "decay_date", "2024 Mar  3", run, key="S970000112")
            seed_claim(cur, both, "gcat", "status", "GRP", run, key="S970000113")
            seed_claim(cur, both, "gcat", "decay_date", "2020 Jan  1", run, key="S970000113")
            seed_claim(cur, both, "satcat", "decay_date", "2025-05-05", run)
            seed_claim(cur, probably, "gcat", "status", "R?", run, key="S970000114")
            seed_claim(cur, probably, "gcat", "decay_date", "2023 Jul  1?", run, key="S970000114")
            # Two keys on one satellite: the greater key reentered with no date on it, the
            # lesser key (the only one with a date, so the one _assertions picks) was grappled.
            seed_claim(cur, merged, "gcat", "status", "GRP", run, key="S970000115")
            seed_claim(cur, merged, "gcat", "decay_date", "2019 May  5", run, key="S970000115")
            seed_claim(cur, merged, "gcat", "status", "R", run, key="S970000116")
        resolve._resolve_decay_date(db_conn, ["spacetrack_decay", "satcat", "gcat"])
        stats = {}
        resolve._resolve_status(db_conn, ["satcat", "gcat"], stats)
        with db_conn.cursor() as cur:
            cur.execute("SELECT satellite_id, decay_date FROM satellite WHERE satellite_id = ANY(%s) "
                        "ORDER BY 1", ([grappled, reentered, both, probably, merged],))
            assert cur.fetchall() == [(grappled, None), (reentered, dt.date(2024, 3, 3)),
                                      (both, dt.date(2025, 5, 5)), (probably, dt.date(2023, 7, 1)),
                                      (merged, None)]
            cur.execute("SELECT canonical_status FROM satellite_status_history WHERE satellite_id = %s",
                        (probably,))
            assert cur.fetchall() == [("DECAYED",)]
        assert ("gcat", "R?") not in stats["unmapped_status"]
    finally:
        db_conn.rollback()


@pytest.mark.db
def test_a_decay_message_both_catalogs_contradict_is_outvoted(db_conn, tmp_path):
    """A Space-Track decay message outranks SATCAT and GCAT, except when the two catalogs
    agree with each other and the message is more than a month from them (NORAD 48587 on
    2026-11-12: the message says 2024-01-07, both catalogs 2025-01-07). The ordinary spread of
    a few days keeps the message's precedence, and so does a message the catalogs do not
    jointly contradict: they disagree with each other, or only one of them has a date.

    Two more cases keep the message. A grappled object's GCAT date agrees with SATCAT, but the
    phase filter removes it before the rule runs, so it cannot outvote the message (with the
    rule first, the card would take SATCAT's date). A GCAT date that gives only a year
    ('2007?') parses to January 1, which agrees with SATCAT's 2006-12-31 by coincidence, so it
    does not vote. The stat names the outvoted satellite, and the build summary turns it into
    a NORAD id for the nightly log."""
    try:
        with db_conn.cursor() as cur:
            cur.execute("INSERT INTO status_mapping (source, source_value, canonical_status) "
                        "VALUES ('gcat', 'R', 'DECAYED'), ('gcat', 'GRP', 'UNKNOWN') "
                        "ON CONFLICT DO NOTHING")
            run = _run(cur)
            norads = (970000121, 970000122, 970000123, 970000124, 970000125, 970000126)
            typo, spread, split, lone, grappled, coarse = (_sat(cur, n) for n in norads)
            # (message, SATCAT, GCAT date, GCAT status on the same key)
            cases = {
                typo: ("2024-01-07", "2025-01-07", "2025 Jan  7 0055", "R"),
                spread: ("2024-04-09", "2024-03-29", "2024 Mar 29?", "R"),
                split: ("2024-01-07", "2025-01-07", "2025 Mar  1", "R"),
                lone: ("2024-01-07", "2025-01-07", None, None),
                grappled: ("2025-01-07", "2024-01-07", "2024 Jan  7", "GRP"),
                coarse: ("2007-03-01", "2006-12-31", "2007?", "R"),
            }
            for (sat, (message, satcat, gcat, status)), n in zip(cases.items(), norads):
                norad = str(n)
                seed_claim(cur, sat, "satcat", "decay_date", satcat, run, key=norad)
                if gcat is not None:
                    seed_claim(cur, sat, "gcat", "status", status, run, key=f"S{norad}")
                    seed_claim(cur, sat, "gcat", "decay_date", gcat, run, key=f"S{norad}")
                # a message reaches its satellite through the SATCAT NORAD link (v_claim)
                seed_claim(cur, None, "spacetrack_decay", "decay_date", message, run, key=norad)
        stats = {}
        resolve._resolve_decay_date(db_conn, ["spacetrack_decay", "satcat", "gcat"], stats)
        with db_conn.cursor() as cur:
            cur.execute("SELECT satellite_id, decay_date FROM satellite WHERE satellite_id = ANY(%s) "
                        "ORDER BY 1", (list(cases),))
            assert cur.fetchall() == [(typo, dt.date(2025, 1, 7)), (spread, dt.date(2024, 4, 9)),
                                      (split, dt.date(2024, 1, 7)), (lone, dt.date(2024, 1, 7)),
                                      (grappled, dt.date(2025, 1, 7)),
                                      (coarse, dt.date(2007, 3, 1))]
            # the outvoted message stays on the record
            cur.execute("SELECT value FROM v_current_claim WHERE satellite_id = %s "
                        "AND source = 'spacetrack_decay'", (typo,))
            assert cur.fetchall() == [("2024-01-07",)]
        # Only this test's typo is outvoted among its cases; a populated dev database may hold
        # real outvoted objects too (NORAD 48587), so the others are checked by absence.
        outvoted = stats["decay_messages_outvoted"]
        assert typo in outvoted
        assert not {spread, split, lone, grappled, coarse} & set(outvoted)
        summary = build_graph.summarize(db_conn, {}, stats, tmp_path / "no_review.csv")
        assert 970000121 in summary["decay_messages_outvoted"]
        assert not set(norads[1:]) & set(summary["decay_messages_outvoted"])
        assert len(summary["decay_messages_outvoted"]) == len(outvoted)
    finally:
        db_conn.rollback()
