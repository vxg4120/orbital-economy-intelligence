"""Entity resolution: deterministic (NORAD, COSPAR) then probabilistic (name/launch/regime).

Reads the latest OK snapshot per source from the raw landing tables, creates/updates
``satellite`` rows, and writes the ``satellite_identifier`` crosswalk via identity.merge.link
(so every link is audited in merge_log). Borderline probabilistic matches are parked in a
human-review CSV instead of being linked. No commit here — the caller owns the transaction.
"""

from __future__ import annotations

import csv
from difflib import SequenceMatcher
from pathlib import Path

import yaml

from identity import merge
from identity.normalize import (
    gcat_catalog_number,
    norm_cospar,
    norm_name,
    orbital_regime,
    parse_date_loose,
)

_CONFIG_DEFAULT = Path(__file__).with_name("match_config.yml")
_REVIEW_DEFAULT = Path("data/review/match_review.csv")

_REVIEW_HEADER = [
    "probe_source",
    "probe_key",
    "probe_name",
    "candidate_satellite_id",
    "candidate_name",
    "score",
    "name_sim",
    "launch_days",
    "regime_probe",
    "regime_candidate",
]

# Loose country canonicalization so "USA"/"US"/"United States" don't read as a mismatch.
_COUNTRY = {
    "US": "US", "USA": "US", "UNITED STATES": "US",
    "UK": "UK", "GBR": "UK", "UNITED KINGDOM": "UK",
    "PRC": "CN", "CN": "CN", "CHINA": "CN",
    "CIS": "RU", "RU": "RU", "RUS": "RU", "RUSSIA": "RU", "USSR": "RU",
    "FR": "FR", "FRA": "FR", "FRANCE": "FR",
    "JPN": "JP", "JP": "JP", "JAPAN": "JP",
    "CA": "CA", "CAN": "CA", "CANADA": "CA",
    "IND": "IN", "IN": "IN", "INDIA": "IN",
    "LUXE": "LU", "LUXEMBOURG": "LU",
    "FIN": "FI", "FINLAND": "FI",
}


def _country_code(s: str | None) -> str | None:
    if not s:
        return None
    return _COUNTRY.get(str(s).strip().upper())


def _latest_run(conn, table: str) -> int | None:
    with conn.cursor() as cur:
        cur.execute(
            f"SELECT max(r.ingest_run_id) FROM {table} r "
            "JOIN ingest_run i ON i.ingest_run_id = r.ingest_run_id WHERE i.status = 'ok'"
        )
        return cur.fetchone()[0]


def _upsert_norad(cur, norad, cospar, name, obj_type, launch) -> int:
    cur.execute(
        """
        INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, launch_date)
        VALUES (%s, %s, %s, %s, %s)
        ON CONFLICT (norad_id) DO UPDATE SET updated_at = now()
        RETURNING satellite_id
        """,
        (norad, cospar, name or str(norad), obj_type or "UNKNOWN", launch),
    )
    return cur.fetchone()[0]


def _create_satellite(cur, cospar, name, obj_type, launch) -> int:
    cur.execute(
        """
        INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, launch_date)
        VALUES (NULL, %s, %s, %s, %s)
        RETURNING satellite_id
        """,
        (cospar, name or cospar or "UNKNOWN", obj_type or "UNKNOWN", launch),
    )
    return cur.fetchone()[0]


def _find_by_norad(cur, norad: int | None) -> int | None:
    if norad is None:
        return None
    cur.execute("SELECT satellite_id FROM satellite WHERE norad_id = %s", (norad,))
    row = cur.fetchone()
    return row[0] if row else None


def _find_by_cospar(cur, cospar: str) -> tuple[int | None, bool]:
    """Return (satellite_id, ambiguous). A COSPAR can map to more than one satellite (48 such on
    the live catalog); pick the lowest satellite_id deterministically so a NORAD-less piece is
    never linked to an arbitrary (run-dependent) physical object, and flag the ambiguity so the
    build can count it as a DQ signal."""
    # valid_to IS NULL: an identifier the churn pass expired must stop resolving here in the
    # same commit it stops resolving everywhere else, or the matcher would quietly re-link
    # through a key the ledger already declared contaminated.
    cur.execute(
        "SELECT satellite_id FROM satellite_identifier "
        "WHERE id_type = 'cospar' AND id_value = %s AND valid_to IS NULL "
        "ORDER BY satellite_id LIMIT 2",
        (cospar,),
    )
    rows = cur.fetchall()
    if not rows:
        return None, False
    return rows[0][0], len(rows) > 1


# --- deterministic passes -----------------------------------------------------


def deterministic(conn) -> dict:
    """NORAD-exact then COSPAR-exact linking across the latest snapshot of each source.

    Returns DQ stats: ``ambiguous_cospar_links`` = number of NORAD-less pieces linked via a COSPAR
    that resolves to more than one satellite (a data-quality signal, not a hard error)."""
    _deterministic_satcat(conn)
    _deterministic_gcat_norad(conn)
    _deterministic_ucs_norad(conn)
    ambiguous = _cospar_pass(conn)
    return {"ambiguous_cospar_links": ambiguous}


def _bulk_upsert_satellites_by_norad(cur, stage_table: str, *, corrects: bool) -> None:
    """Create/refresh a satellite row for every NORAD in a staging table in one statement.

    A new row takes the staged name (or the NORAD id) and object type (or UNKNOWN); both are
    resolved again every night from the claim table (identity/resolve.py). The COSPAR id and the
    launch date have no claims, so this statement is the only place that can correct them: with
    ``corrects`` the staged value replaces the stored one, without it the staged value only fills
    a blank. SATCAT corrects and GCAT fills, because GCAT's dates can be a month or a year only.
    A blank never replaces a value. The staging table must expose columns ``norad, cospar, name,
    obj_type, launch``.

    ``DISTINCT ON (norad)`` collapses rows that share a NORAD id (GCAT registers several JCAT
    pieces under one Satcat number): a single INSERT ... ON CONFLICT DO UPDATE cannot touch the
    same target row twice, and one representative row per object is all a norad-keyed dimension
    needs."""
    first, then = ("EXCLUDED", "satellite") if corrects else ("satellite", "EXCLUDED")
    cur.execute(
        f"""
        INSERT INTO satellite (norad_id, cospar_id, canonical_name, object_type, launch_date)
        SELECT DISTINCT ON (norad)
               norad, cospar, COALESCE(name, norad::text), COALESCE(obj_type, 'UNKNOWN'), launch
        FROM {stage_table}
        ORDER BY norad
        ON CONFLICT (norad_id) DO UPDATE SET
            cospar_id = COALESCE({first}.cospar_id, {then}.cospar_id),
            launch_date = COALESCE({first}.launch_date, {then}.launch_date),
            updated_at = now()
        """
    )


def _bulk_link_by_norad(cur, stage_table, id_type, value_expr, source, rule) -> None:
    """Attach one identifier per staged NORAD row and log exactly the links actually created.

    The identifier insert is ON CONFLICT DO NOTHING (idempotent); ``RETURNING`` yields only the
    rows that were genuinely inserted, and ``merge_log`` is written for exactly those. This is the
    same "no silent link, no duplicate audit row on re-run" invariant as ``merge.link``, done
    set-based over the whole snapshot instead of one network round-trip per identifier —
    ``value_expr`` is a trusted SQL expression over the ``st``-aliased staging table."""
    cur.execute(
        f"""
        WITH ins AS (
            INSERT INTO satellite_identifier
                (satellite_id, id_type, id_value, source, confidence)
            SELECT s.satellite_id, %(id_type)s, {value_expr}, %(source)s, 1.00
            FROM {stage_table} st
            JOIN satellite s ON s.norad_id = st.norad
            WHERE ({value_expr}) IS NOT NULL
            ON CONFLICT (id_type, id_value, source, satellite_id) DO NOTHING
            RETURNING satellite_id, id_type, id_value, source
        )
        INSERT INTO merge_log (surviving_id, merged_id, rule_fired, score, details)
        SELECT satellite_id, satellite_id, %(rule)s, 1.000,
               jsonb_build_object('id_type', id_type, 'id_value', id_value, 'source', source)
        FROM ins
        """,
        {"id_type": id_type, "source": source, "rule": rule},
    )
    # Resurrection, as merge.link does one row at a time: a link retired because the catalog
    # moved the key (churn.expire_moved_gcat_keys) comes back when the snapshot anchors it here
    # again, otherwise ON CONFLICT DO NOTHING would leave the right link retired for good.
    cur.execute(
        f"""
        WITH revived AS (
            UPDATE satellite_identifier si SET valid_to = NULL
            FROM {stage_table} st
            JOIN satellite s ON s.norad_id = st.norad
            WHERE si.satellite_id = s.satellite_id AND si.id_type = %(id_type)s
              AND si.id_value = ({value_expr}) AND si.source = %(source)s
              AND si.valid_to IS NOT NULL
            RETURNING si.satellite_id, si.id_type, si.id_value, si.source
        )
        INSERT INTO identity_event (satellite_id, event, rule_fired, details)
        SELECT satellite_id, 'identifier_revived', %(rule)s,
               jsonb_build_object('id_type', id_type, 'id_value', id_value, 'source', source)
        FROM revived
        """,
        {"id_type": id_type, "source": source, "rule": rule},
    )


def _retire_superseded_cospar(cur, run: int) -> None:
    """Retire every SATCAT COSPAR id that the newest snapshot has replaced with another one for
    the same NORAD number, with an identity_event each. The links above only ever add, so a
    corrected piece letter left the satellite with two current COSPAR ids, and a catalog row
    without a NORAD number could still be matched to it by the wrong one. If SATCAT goes back to
    an id, _bulk_link_by_norad revives its link."""
    cur.execute(
        """
        WITH retired AS (
            UPDATE satellite_identifier si
            SET valid_to = (SELECT started_at::date FROM ingest_run WHERE ingest_run_id = %(run)s)
            FROM _stage_satcat st
            JOIN satellite s ON s.norad_id = st.norad
            WHERE si.satellite_id = s.satellite_id AND si.id_type = 'cospar'
              AND si.source = 'satcat' AND si.valid_to IS NULL AND si.id_value <> st.cospar
            RETURNING si.satellite_id, si.id_value, st.cospar AS superseded_by
        )
        INSERT INTO identity_event (satellite_id, event, rule_fired, ingest_run_id, details)
        SELECT satellite_id, 'identifier_expired', 'satcat_cospar_superseded', %(run)s,
               jsonb_build_object('id_type', 'cospar', 'id_value', id_value, 'source', 'satcat',
                                  'superseded_by', superseded_by)
        FROM retired
        """,
        {"run": run},
    )


def _deterministic_satcat(conn) -> None:
    """NORAD-exact linking of the whole SATCAT snapshot, set-based: COPY the normalized rows into
    a temp table, then create satellites and link norad/cospar/name in a handful of statements
    instead of ~4 round-trips per object (which is minutes on the ~70k-row live catalog)."""
    run = _latest_run(conn, "raw_satcat")
    if run is None:
        return
    with conn.cursor() as cur:
        cur.execute(
            "SELECT norad_cat_id, object_id, object_name, object_type, launch_date "
            "FROM raw_satcat WHERE ingest_run_id = %s",
            (run,),
        )
        staged = [
            (norad, norm_cospar(object_id)[0], name, obj_type, launch)
            for norad, object_id, name, obj_type, launch in cur.fetchall()
        ]
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE _stage_satcat "
            "(norad bigint, cospar text, name text, obj_type text, launch date) ON COMMIT DROP"
        )
        with cur.copy(
            "COPY _stage_satcat (norad, cospar, name, obj_type, launch) FROM STDIN"
        ) as cp:
            for rec in staged:
                cp.write_row(rec)
        _bulk_upsert_satellites_by_norad(cur, "_stage_satcat", corrects=True)
        _bulk_link_by_norad(cur, "_stage_satcat", "norad", "st.norad::text", "satcat", "norad_exact")
        _bulk_link_by_norad(cur, "_stage_satcat", "cospar", "st.cospar", "satcat", "norad_exact")
        _retire_superseded_cospar(cur, run)
        _bulk_link_by_norad(cur, "_stage_satcat", "name_satcat", "st.name", "satcat", "norad_exact")
        cur.execute("DROP TABLE _stage_satcat")


def _deterministic_gcat_norad(conn) -> None:
    """NORAD-exact linking of every GCAT row that carries a Satcat (NORAD) number, set-based
    (same COPY-then-link shape as the SATCAT pass; ~69k rows on the live catalog)."""
    run = _latest_run(conn, "raw_gcat_satcat")
    if run is None:
        return
    with conn.cursor() as cur:
        cur.execute(
            "SELECT jcat, norad_id, piece, object_type, name, pl_name, launch_date "
            "FROM raw_gcat_satcat WHERE ingest_run_id = %s AND norad_id IS NOT NULL",
            (run,),
        )
        staged = [
            (norad, jcat, norm_cospar(piece)[0], pl_name or name, obj_type,
             parse_date_loose(launch))
            for jcat, norad, piece, obj_type, name, pl_name, launch in cur.fetchall()
        ]
    with conn.cursor() as cur:
        cur.execute(
            "CREATE TEMP TABLE _stage_gcat "
            "(norad bigint, jcat text, cospar text, name text, obj_type text, launch date) "
            "ON COMMIT DROP"
        )
        with cur.copy(
            "COPY _stage_gcat (norad, jcat, cospar, name, obj_type, launch) FROM STDIN"
        ) as cp:
            for rec in staged:
                cp.write_row(rec)
        _bulk_upsert_satellites_by_norad(cur, "_stage_gcat", corrects=False)
        _bulk_link_by_norad(cur, "_stage_gcat", "gcat_id", "st.jcat", "gcat", "norad_exact")
        _bulk_link_by_norad(cur, "_stage_gcat", "name_gcat", "st.name", "gcat", "norad_exact")
        _bulk_link_by_norad(cur, "_stage_gcat", "cospar", "st.cospar", "gcat", "norad_exact")
        cur.execute("DROP TABLE _stage_gcat")


def _deterministic_ucs_norad(conn) -> None:
    run = _latest_run(conn, "raw_ucs")
    if run is None:
        return
    with conn.cursor() as cur:
        cur.execute(
            "SELECT row_key, norad_id, cospar_id, name, launch_date "
            "FROM raw_ucs WHERE ingest_run_id = %s AND norad_id IS NOT NULL",
            (run,),
        )
        rows = cur.fetchall()
    for row_key, norad, cospar_id, name, launch in rows:
        cospar, _ = norm_cospar(cospar_id)
        with conn.cursor() as cur:
            sat_id = _upsert_norad(cur, norad, cospar, name, None, parse_date_loose(launch))
        merge.link(conn, sat_id, {"id_type": "ucs_row", "id_value": row_key,
                                  "source": "ucs"}, "norad_exact", 1.000)
        if cospar:
            merge.link(conn, sat_id, {"id_type": "cospar", "id_value": cospar,
                                      "source": "ucs"}, "norad_exact", 1.000)


def _cospar_pass(conn) -> int:
    """Link NORAD-less rows whose normalized COSPAR is standard and already known/creatable.

    Returns the count of links made against an ambiguous COSPAR (one mapping to >1 satellite)."""
    ambiguous = 0
    grun = _latest_run(conn, "raw_gcat_satcat")
    if grun is not None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT jcat, piece, object_type, name, pl_name, launch_date "
                "FROM raw_gcat_satcat WHERE ingest_run_id = %s AND norad_id IS NULL",
                (grun,),
            )
            rows = cur.fetchall()
        for jcat, piece, obj_type, name, pl_name, launch in rows:
            cospar, standard = norm_cospar(piece)
            with conn.cursor() as cur:
                # The key's own number first, whatever the piece says: S<n> is catalog number
                # n, and for the ISS-deployed cubesats GCAT's piece letter is off by one from
                # SATCAT's, so a piece lookup lands on the neighbour. churn.expire_moved_gcat_keys
                # anchors by the same number; linking by it here keeps the two from undoing
                # each other nightly, and _probes leaves these rows to this pass.
                sat_id, rule = _find_by_norad(cur, gcat_catalog_number(jcat)), "jcat_number"
                is_ambiguous = False
                if sat_id is None:
                    if not (cospar and standard):
                        continue
                    sat_id, is_ambiguous = _find_by_cospar(cur, cospar)
                    rule = "cospar_exact"
                if sat_id is None:
                    sat_id = _create_satellite(cur, cospar, pl_name or name,
                                               obj_type, parse_date_loose(launch))
            ambiguous += is_ambiguous
            if cospar and standard:
                merge.link(conn, sat_id, {"id_type": "cospar", "id_value": cospar,
                                          "source": "gcat"}, rule, 1.000)
            merge.link(conn, sat_id, {"id_type": "gcat_id", "id_value": jcat,
                                      "source": "gcat"}, rule, 1.000)

    urun = _latest_run(conn, "raw_ucs")
    if urun is not None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT row_key, cospar_id, name, launch_date FROM raw_ucs "
                "WHERE ingest_run_id = %s AND norad_id IS NULL AND cospar_id IS NOT NULL",
                (urun,),
            )
            rows = cur.fetchall()
        for row_key, cospar_id, name, launch in rows:
            cospar, standard = norm_cospar(cospar_id)
            if not (cospar and standard):
                continue
            with conn.cursor() as cur:
                sat_id, is_ambiguous = _find_by_cospar(cur, cospar)
                if sat_id is None:
                    sat_id = _create_satellite(cur, cospar, name, None,
                                               parse_date_loose(launch))
            ambiguous += is_ambiguous
            merge.link(conn, sat_id, {"id_type": "cospar", "id_value": cospar,
                                      "source": "ucs"}, "cospar_exact", 1.000)
            merge.link(conn, sat_id, {"id_type": "ucs_row", "id_value": row_key,
                                      "source": "ucs"}, "cospar_exact", 1.000)
    return ambiguous


# --- probabilistic pass -------------------------------------------------------


def _candidate_profiles(conn) -> list[dict]:
    """Profiles for probabilistic candidates, drawn from the SATCAT snapshot (has altitudes)."""
    run = _latest_run(conn, "raw_satcat")
    if run is None:
        return []
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT si.satellite_id, r.object_name, r.launch_date, r.perigee, r.apogee, r.owner
            FROM raw_satcat r
            JOIN satellite_identifier si
              ON si.id_type = 'norad' AND si.source = 'satcat'
             AND si.id_value = r.norad_cat_id::text
            WHERE r.ingest_run_id = %s
            """,
            (run,),
        )
        rows = cur.fetchall()
    profiles = []
    for sat_id, name, launch, perigee, apogee, owner in rows:
        profiles.append(
            {
                "satellite_id": sat_id,
                "name": name,
                "norm": norm_name(name),
                "launch": parse_date_loose(launch),
                "regime": orbital_regime(perigee, apogee),
                "country": _country_code(owner),
            }
        )
    return profiles


def _probes(conn) -> list[dict]:
    """NORAD-less, COSPAR-less rows from GCAT and UCS that need fuzzy resolution."""
    probes: list[dict] = []
    grun = _latest_run(conn, "raw_gcat_satcat")
    if grun is not None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT jcat, piece, name, pl_name, launch_date, perigee_km, apogee_km, state "
                "FROM raw_gcat_satcat WHERE ingest_run_id = %s AND norad_id IS NULL",
                (grun,),
            )
            for jcat, piece, name, pl_name, launch, perigee, apogee, state in cur.fetchall():
                cospar, standard = norm_cospar(piece)
                if cospar and standard:
                    continue  # handled by the COSPAR pass
                if _find_by_norad(cur, gcat_catalog_number(jcat)) is not None:
                    continue  # handled by the COSPAR pass's key-number rule
                nm = pl_name or name
                probes.append(
                    {
                        "source": "gcat",
                        "id_type": "gcat_id",
                        "id_value": jcat,
                        "name": nm,
                        "norm": norm_name(nm),
                        "launch": parse_date_loose(launch),
                        "regime": orbital_regime(perigee, apogee),
                        "country": _country_code(state),
                    }
                )
    urun = _latest_run(conn, "raw_ucs")
    if urun is not None:
        with conn.cursor() as cur:
            cur.execute(
                "SELECT row_key, name, launch_date, country_operator FROM raw_ucs "
                "WHERE ingest_run_id = %s AND norad_id IS NULL AND cospar_id IS NULL",
                (urun,),
            )
            for row_key, name, launch, country in cur.fetchall():
                probes.append(
                    {
                        "source": "ucs",
                        "id_type": "ucs_row",
                        "id_value": row_key,
                        "name": name,
                        "norm": norm_name(name),
                        "launch": parse_date_loose(launch),
                        "regime": "UNKNOWN",
                        "country": _country_code(country),
                    }
                )
    return probes


def _score(probe: dict, cand: dict, weights: dict, window_days: int):
    """Return (score, name_sim, launch_days) or None if a hard consistency gate rejects."""
    # Regime gate: both known and different -> impossible match (GEO comsat vs LEO cubesat).
    if probe["regime"] != "UNKNOWN" and cand["regime"] != "UNKNOWN":
        if probe["regime"] != cand["regime"]:
            return None
    # Country gate: both confidently known and different -> reject.
    if probe["country"] and cand["country"] and probe["country"] != cand["country"]:
        return None

    name_sim = SequenceMatcher(None, probe["norm"], cand["norm"]).ratio()

    parts: list[tuple[float, float]] = [(weights["name"], name_sim)]  # (weight, signal)

    launch_days = None
    if probe["launch"] and cand["launch"]:
        launch_days = abs((probe["launch"] - cand["launch"]).days)
        if launch_days > window_days:
            return None  # launch-window gate
        parts.append((weights["launch"], 1.0 - launch_days / window_days))

    if probe["regime"] != "UNKNOWN" and cand["regime"] != "UNKNOWN":
        parts.append((weights["regime"], 1.0 if probe["regime"] == cand["regime"] else 0.0))

    total_w = sum(w for w, _ in parts)
    score = sum(w * s for w, s in parts) / total_w  # redistribute over available signals
    return (score, name_sim, launch_days)


def probabilistic(conn, config: dict, review_csv: Path) -> dict:
    """Fuzzy-resolve leftover probes; auto-link, park for review, or leave unmatched."""
    weights = config["weights"]
    auto = config["thresholds"]["auto_link"]
    low = config["thresholds"]["review_low"]
    window = config["launch_window_days"]

    profiles = _candidate_profiles(conn)
    stats = {"auto_links": 0, "review_rows": 0, "unmatched": 0}
    review_rows: list[list] = []

    for probe in _probes(conn):
        best = None
        for cand in profiles:
            scored = _score(probe, cand, weights, window)
            if scored is None:
                continue
            if best is None or scored[0] > best[0]:
                best = (scored[0], scored[1], scored[2], cand)
        if best is None:
            stats["unmatched"] += 1
            continue
        score, name_sim, launch_days, cand = best
        if score >= auto:
            merge.link(
                conn,
                cand["satellite_id"],
                {"id_type": probe["id_type"], "id_value": probe["id_value"],
                 "source": probe["source"], "confidence": round(score, 2)},
                "name_fuzzy>=0.92",
                round(score, 3),
                details={"probe": probe["name"], "candidate": cand["name"],
                         "name_sim": round(name_sim, 3)},
            )
            stats["auto_links"] += 1
        elif score >= low:
            review_rows.append(
                [probe["source"], probe["id_value"], probe["name"], cand["satellite_id"],
                 cand["name"], round(score, 3), round(name_sim, 3),
                 "" if launch_days is None else launch_days, probe["regime"], cand["regime"]]
            )
            stats["review_rows"] += 1
        else:
            stats["unmatched"] += 1

    if review_rows:
        _append_review(review_csv, review_rows)
    return stats


def _append_review(path: Path, rows: list[list]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    new = not path.exists()
    with path.open("a", newline="") as fh:
        writer = csv.writer(fh)
        if new:
            writer.writerow(_REVIEW_HEADER)
        writer.writerows(rows)


def load_config(config_path=None) -> dict:
    with open(config_path or _CONFIG_DEFAULT) as fh:
        return yaml.safe_load(fh)


def run_matchers(conn, config_path=None, review_csv=None) -> dict:
    """Full matcher: deterministic passes then the probabilistic pass. Returns combined stats
    (probabilistic stats plus the deterministic passes' ``ambiguous_cospar_links`` DQ count)."""
    config = load_config(config_path)
    det_stats = deterministic(conn)
    stats = probabilistic(conn, config, Path(review_csv or _REVIEW_DEFAULT))
    stats.update(det_stats)
    return stats
