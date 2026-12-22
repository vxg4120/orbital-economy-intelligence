"""DB-backed matcher tests. Synthetic raw rows use the reserved NORAD range 910000001-919999999.

Nothing is committed; the db_conn fixture rolls back on close, so no synthetic row survives.
"""

import csv

import pytest

from identity import match

pytestmark = pytest.mark.db


def _new_run(cur, source, status="ok"):
    cur.execute(
        "INSERT INTO ingest_run (source, endpoint, started_at, finished_at, status) "
        "VALUES (%s, 'test://t4', now(), now(), %s) RETURNING ingest_run_id",
        (source, status),
    )
    return cur.fetchone()[0]


def _satcat(cur, run, norad, name, object_id, launch, perigee, apogee, owner="US",
            obj_type="PAYLOAD", ops="+"):
    cur.execute(
        "INSERT INTO raw_satcat (norad_cat_id, object_name, object_id, object_type, "
        "ops_status_code, owner, launch_date, perigee, apogee, ingest_run_id) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (norad, name, object_id, obj_type, ops, owner, launch, perigee, apogee, run),
    )


def _gcat(cur, run, jcat, norad, piece, name, launch, perigee=None, apogee=None, state=None):
    cur.execute(
        "INSERT INTO raw_gcat_satcat (jcat, norad_id, piece, name, pl_name, launch_date, "
        "perigee_km, apogee_km, state, ingest_run_id) "
        "VALUES (%s,%s,%s,%s,%s,%s,%s,%s,%s,%s)",
        (jcat, norad, piece, name, name, launch, perigee, apogee, state, run),
    )


def _ucs(cur, run, row_key, name, launch, norad=None, cospar=None, country=None):
    cur.execute(
        "INSERT INTO raw_ucs (row_key, name, norad_id, cospar_id, launch_date, "
        "country_operator, ingest_run_id) VALUES (%s,%s,%s,%s,%s,%s,%s)",
        (row_key, name, norad, cospar, launch, country, run),
    )


def _identifiers(cur, satellite_id):
    cur.execute(
        "SELECT id_type, id_value, source FROM satellite_identifier WHERE satellite_id = %s",
        (satellite_id,),
    )
    return {(t, v, s) for t, v, s in cur.fetchall()}


def _sat_id_by_norad(cur, norad):
    cur.execute("SELECT satellite_id FROM satellite WHERE norad_id = %s", (norad,))
    row = cur.fetchone()
    return row[0] if row else None


def test_deterministic_norad_and_cospar_linking(db_conn):
    with db_conn.cursor() as cur:
        srun = _new_run(cur, "satcat")
        _satcat(cur, srun, 910000001, "STARLINK-30042", "2023-054A", "2023-05-01", 540, 560)
        grun = _new_run(cur, "gcat")
        _gcat(cur, grun, "S00001", 910000001, "2023-054A", "Starlink 30042", "2023 May 1")
        _gcat(cur, grun, "S00002", None, "2023-060B", "Analyst Object", "2023 Jun 1")

    match.deterministic(db_conn)

    with db_conn.cursor() as cur:
        sat = _sat_id_by_norad(cur, 910000001)
        assert sat is not None
        ids = _identifiers(cur, sat)
        assert ("norad", "910000001", "satcat") in ids
        assert ("cospar", "2023-054A", "satcat") in ids
        assert ("name_satcat", "STARLINK-30042", "satcat") in ids
        assert ("gcat_id", "S00001", "gcat") in ids
        assert ("name_gcat", "Starlink 30042", "gcat") in ids
        # NORAD-less GCAT row linked by exact COSPAR into its own satellite
        cur.execute(
            "SELECT satellite_id FROM satellite_identifier "
            "WHERE id_type='cospar' AND id_value='2023-060B'"
        )
        cospar_sat = cur.fetchone()
        assert cospar_sat is not None
        assert ("gcat_id", "S00002", "gcat") in _identifiers(cur, cospar_sat[0])
    db_conn.rollback()


def test_cospar_ambiguity_links_lowest_satellite_id_and_is_counted(db_conn):
    """Finding #7: when a COSPAR maps to more than one satellite, a NORAD-less piece must resolve
    deterministically (lowest satellite_id, not run-dependent), and the ambiguity must be counted
    as a DQ signal in the build stats."""
    with db_conn.cursor() as cur:
        srun = _new_run(cur, "satcat")
        # Two DIFFERENT physical objects sharing one COSPAR -> that COSPAR maps to 2 satellites.
        _satcat(cur, srun, 910000401, "AMBIG-A", "2023-500A", "2023-05-01", 540, 560)
        _satcat(cur, srun, 910000402, "AMBIG-B", "2023-500A", "2023-05-01", 540, 560)
        grun = _new_run(cur, "gcat")
        # NORAD-less GCAT piece carrying the same standard COSPAR -> resolved via the COSPAR pass.
        _gcat(cur, grun, "G-AMBIG", None, "2023-500A", "Ambiguous Piece", "2023 May 1")

    stats = match.deterministic(db_conn)

    assert stats["ambiguous_cospar_links"] >= 1
    with db_conn.cursor() as cur:
        low = _sat_id_by_norad(cur, 910000401)
        high = _sat_id_by_norad(cur, 910000402)
        assert low < high
        cur.execute(
            "SELECT satellite_id FROM satellite_identifier "
            "WHERE id_type='gcat_id' AND id_value='G-AMBIG'"
        )
        assert cur.fetchone()[0] == low, "ambiguous COSPAR must resolve to the lowest satellite_id"
    db_conn.rollback()


def _card(cur, norad):
    """The satellite row's COSPAR id and launch date, and the COSPAR ids SATCAT gives it now."""
    cur.execute(
        "SELECT s.cospar_id, s.launch_date::text, "
        "       array(SELECT id_value FROM satellite_identifier si "
        "             WHERE si.satellite_id = s.satellite_id AND id_type = 'cospar' "
        "               AND source = 'satcat' AND valid_to IS NULL ORDER BY 1) "
        "FROM satellite s WHERE norad_id = %s",
        (norad,),
    )
    return cur.fetchone()


def test_a_corrected_cospar_id_and_launch_date_reach_the_satellite(db_conn):
    """The catalogs sort out a rideshare's pieces for days after the launch. The row kept the
    COSPAR id and launch date it was created with, and the old id stayed current beside the new
    one. SATCAT's newest snapshot now decides both, and an id it takes back is current again."""
    nights = [("2026-280A", "2026-12-01"), ("2026-281C", "2026-12-03"),
              (None, None),  # a blank is not a correction
              ("2026-280A", "2026-12-01")]
    cards = []
    with db_conn.cursor() as cur:
        for object_id, launch in nights:
            _satcat(cur, _new_run(cur, "satcat"), 910000501, "NEWSAT", object_id, launch, 540, 560)
            match.deterministic(db_conn)
            cards.append(_card(cur, 910000501))
        cur.execute(
            "SELECT event, rule_fired, details->>'id_value', details->>'superseded_by' "
            "FROM identity_event JOIN satellite USING (satellite_id) "
            "WHERE norad_id = 910000501 ORDER BY identity_event_id")
        events = cur.fetchall()
    assert cards == [("2026-280A", "2026-12-01", ["2026-280A"]),
                     ("2026-281C", "2026-12-03", ["2026-281C"]),
                     ("2026-281C", "2026-12-03", ["2026-281C"]),
                     ("2026-280A", "2026-12-01", ["2026-280A"])]
    assert events == [
        ("identifier_expired", "satcat_cospar_superseded", "2026-280A", "2026-281C"),
        ("identifier_revived", "norad_exact", "2026-280A", None),
        ("identifier_expired", "satcat_cospar_superseded", "2026-281C", "2026-280A")]
    db_conn.rollback()


def test_two_satellites_can_swap_their_cospar_pieces(db_conn):
    with db_conn.cursor() as cur:
        for first, second in (("2026-280A", "2026-280B"), ("2026-280B", "2026-280A")):
            run = _new_run(cur, "satcat")
            _satcat(cur, run, 910000502, "PIECE ONE", first, "2026-12-01", 540, 560)
            _satcat(cur, run, 910000503, "PIECE TWO", second, "2026-12-01", 540, 560)
            match.deterministic(db_conn)
        assert _card(cur, 910000502) == ("2026-280B", "2026-12-01", ["2026-280B"])
        assert _card(cur, 910000503) == ("2026-280A", "2026-12-01", ["2026-280A"])
    db_conn.rollback()


def test_gcat_fills_a_blank_cospar_id_or_launch_date_and_never_replaces_one(db_conn):
    """SATCAT keeps the last word: GCAT's dates can be a month or a year only, and its pieces
    differ from SATCAT's for objects released from the ISS."""
    with db_conn.cursor() as cur:
        _satcat(cur, _new_run(cur, "satcat"), 910000504, "BLANK", None, None, 540, 560)
        match.deterministic(db_conn)
        assert _card(cur, 910000504) == (None, None, [])
        _gcat(cur, _new_run(cur, "gcat"), "S910000504", 910000504, "2026-282B", "Blank", "2026 Dec")
        match.deterministic(db_conn)
        assert _card(cur, 910000504)[:2] == ("2026-282B", "2026-12-01")
        _satcat(cur, _new_run(cur, "satcat"), 910000504, "BLANK", "2026-282A", "2026-12-04",
                540, 560)
        match.deterministic(db_conn)
        assert _card(cur, 910000504) == ("2026-282A", "2026-12-04", ["2026-282A"])
    db_conn.rollback()


def test_probabilistic_true_positive_autolinks(db_conn, tmp_path):
    review = tmp_path / "review.csv"
    with db_conn.cursor() as cur:
        srun = _new_run(cur, "satcat")
        _satcat(cur, srun, 910000010, "STARLINK-30042", "2023-054A", "2023-05-01", 540, 560)
        urun = _new_run(cur, "ucs")
        _ucs(cur, urun, "UCS-TP", "Starlink 30042", "2023-05-03", country="USA")

    match.run_matchers(db_conn, review_csv=review)

    with db_conn.cursor() as cur:
        sat = _sat_id_by_norad(cur, 910000010)
        cur.execute(
            "SELECT confidence FROM satellite_identifier "
            "WHERE id_type='ucs_row' AND id_value='UCS-TP' AND satellite_id=%s",
            (sat,),
        )
        row = cur.fetchone()
        assert row is not None, "UCS row should auto-link to the Starlink satellite"
        assert 0.92 <= float(row[0]) <= 1.0
        cur.execute(
            "SELECT count(*) FROM merge_log WHERE rule_fired='name_fuzzy>=0.92' AND surviving_id=%s",
            (sat,),
        )
        assert cur.fetchone()[0] >= 1
    assert not review.exists(), "an auto-link must not land in the review queue"
    db_conn.rollback()


def test_probabilistic_true_negative_blocked_by_regime_gate(db_conn, tmp_path):
    review = tmp_path / "review.csv"
    with db_conn.cursor() as cur:
        srun = _new_run(cur, "satcat")
        # GEO comsat, identical normalized name to the LEO probe below
        _satcat(cur, srun, 910000020, "STARLINK-5", "2023-070A", "2023-01-01", 35786, 35786)
        grun = _new_run(cur, "gcat")
        # NORAD-less, non-standard piece -> probabilistic; LEO altitudes; near-identical name
        _gcat(cur, grun, "G-TN", None, "", "Starlink 5", "2023 Jan 2",
              perigee=540, apogee=560, state="US")

    match.run_matchers(db_conn, review_csv=review)

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM satellite_identifier WHERE id_value='G-TN'")
        assert cur.fetchone()[0] == 0, "regime mismatch must block the link"
    assert not review.exists()
    db_conn.rollback()


def test_probabilistic_borderline_goes_to_review_csv(db_conn, tmp_path):
    review = tmp_path / "review.csv"
    with db_conn.cursor() as cur:
        srun = _new_run(cur, "satcat")
        _satcat(cur, srun, 910000030, "ONEWEB-0012", "2023-080A", "2023-06-01", 1180, 1200,
                owner="UK")
        urun = _new_run(cur, "ucs")
        _ucs(cur, urun, "UCS-BORD", "OneWeb 0099", "2023-06-10", country="UK")

    match.run_matchers(db_conn, review_csv=review)

    with db_conn.cursor() as cur:
        cur.execute("SELECT count(*) FROM satellite_identifier WHERE id_value='UCS-BORD'")
        assert cur.fetchone()[0] == 0, "borderline score must NOT auto-link"
    assert review.exists(), "borderline match should be parked for human review"
    with review.open() as fh:
        rows = list(csv.DictReader(fh))
    assert len(rows) == 1
    score = float(rows[0]["score"])
    assert 0.75 <= score < 0.92, f"review score {score} outside the review band"
    db_conn.rollback()
