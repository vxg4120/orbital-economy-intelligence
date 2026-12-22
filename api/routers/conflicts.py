"""Conflict endpoints -- the visible payoff of cross-source resolution.

Three conflict classes, each mirroring a section of quality/report.py exactly so the terminal and
the DQ report never disagree:
  * status      -- SATCAT vs GCAT canonical-status disagreement (report.py section 1)
  * decay       -- decay-*date* disagreement across sources, compared as the days each can mean,
                   so "1957 Dec  1 1000?" and "1957-12-01", or "1966 Jan" and "1966-01-30", are
                   NOT a conflict (report.py section 2)
  * stale-owners-- latest SATCAT owner resolves to a since-acquired company (report.py section 3)

The status/stale queries carry the deterministic tiebreakers (observed_at DESC, ingest_run_id
DESC, source_key) verbatim. The count_* helpers back the /api/stats conflict tallies.
"""

from fastapi import APIRouter, Depends, Query

from api import cache
from api.deps import optional_db
from identity.decay_claims import CURRENT_DECAY_CLAIMS_SQL
from identity.normalize import dates_disagree

router = APIRouter(prefix="/conflicts", tags=["conflicts"])


# --- status disagreements (report.py _section_status_disagreements + satellite_id) -----------
_STATUS_SQL = """
WITH satcat AS (
    -- Each source's current status claim per satellite (v_current_claim, migration 0023).
    SELECT DISTINCT ON (c.satellite_id) c.satellite_id, m.canonical_status
    FROM v_current_claim c
    JOIN status_mapping m ON m.source = 'satcat' AND m.source_value = c.value
    WHERE c.source = 'satcat' AND c.attribute = 'status'
    ORDER BY c.satellite_id, c.source_key
),
gcat AS (
    -- "R?" is R, probably: the resolver reads it as R (identity/resolve.py, _canonical)
    SELECT DISTINCT ON (c.satellite_id) c.satellite_id, m.canonical_status
    FROM v_current_claim c
    JOIN status_mapping m ON m.source = 'gcat' AND m.source_value = btrim(rtrim(c.value, '?'))
    WHERE c.source = 'gcat' AND c.attribute = 'status'
    ORDER BY c.satellite_id, c.source_key
),
disagree AS (
    SELECT
        s.satellite_id,
        s.norad_id,
        s.canonical_name,
        sc.canonical_status AS satcat_status,
        gc.canonical_status AS gcat_status
    FROM satcat sc
    JOIN gcat gc ON gc.satellite_id = sc.satellite_id
    JOIN satellite s ON s.satellite_id = sc.satellite_id
    WHERE sc.canonical_status <> gc.canonical_status
      AND sc.canonical_status <> 'UNKNOWN'
      AND gc.canonical_status <> 'UNKNOWN'
    ORDER BY s.norad_id NULLS LAST, s.satellite_id
)
"""

# --- stale post-M&A owners (report.py _section_stale_post_ma_owners + satellite_id) ----------
_STALE_SQL = """
WITH latest_satcat_owner AS (
    SELECT DISTINCT ON (satellite_id) satellite_id, value AS owner_raw
    FROM v_current_claim
    WHERE attribute = 'owner' AND source = 'satcat'
    ORDER BY satellite_id, source_key
),
owner_operator AS (
    SELECT lso.satellite_id, lso.owner_raw, oa.operator_id
    FROM latest_satcat_owner lso
    JOIN operator_alias oa
        ON oa.source = 'satcat' AND lower(oa.alias) = lower(lso.owner_raw)
),
stale AS (
    SELECT
        s.satellite_id,
        s.norad_id,
        s.canonical_name,
        oo.owner_raw AS catalog_owner,
        o_child.canonical_name AS resolved_operator,
        o_parent.canonical_name AS acquired_by,
        orl.valid_from AS acquisition_date
    FROM owner_operator oo
    JOIN satellite s ON s.satellite_id = oo.satellite_id
    JOIN operator o_child ON o_child.operator_id = oo.operator_id
    JOIN operator_relationship orl
        ON orl.child_id = oo.operator_id
       AND orl.relationship IN ('acquired_by', 'merged_into')
       AND orl.valid_from <= current_date
       AND (orl.valid_to IS NULL OR orl.valid_to > current_date)
       AND (s.decay_date IS NULL OR s.decay_date >= orl.valid_from)
    JOIN operator o_parent ON o_parent.operator_id = orl.parent_id
    ORDER BY s.norad_id NULLS LAST, s.satellite_id
)
"""

# --- decay-date claims (report.py _section_decay_date_conflicts, resolved to dates in Python) --
# Read through identity/decay_claims.py, so a GCAT phase-end date (a docking, a transfer, a
# departure to deep space) is not listed or compared as a decay date.
_DECAY_CLAIMS_SQL = f"""
SELECT s.satellite_id, s.norad_id, s.canonical_name, l.source, l.value
FROM ({CURRENT_DECAY_CLAIMS_SQL}) l
JOIN satellite s ON s.satellite_id = l.satellite_id
ORDER BY s.norad_id NULLS LAST, l.satellite_id, l.source
"""


def _decay_conflict_rows(db) -> list[dict]:
    """All satellites with a genuine cross-source decay-*date* disagreement, report.py order.

    Groups each satellite's per-source claims (already ordered) and keeps only the satellites
    whose dates no single day fits (identity/normalize.py, dates_disagree) -- so neither another
    format nor a date known only to the month reads as a conflict. Raw claims are preserved in
    sources_and_dates. A GCAT date counts only when it ended a phase in a decay
    (identity/decay_claims.py).
    """
    with db.cursor() as cur:
        cur.execute(_DECAY_CLAIMS_SQL)
        claims = cur.fetchall()

    per_sat: dict = {}
    for row in claims:
        entry = per_sat.setdefault(
            row["satellite_id"],
            {"satellite_id": row["satellite_id"], "norad_id": row["norad_id"],
             "canonical_name": row["canonical_name"], "claims": []},
        )
        entry["claims"].append((row["source"], row["value"]))

    rows = []
    for entry in per_sat.values():
        if dates_disagree(v for _, v in entry["claims"]):
            rows.append({
                "satellite_id": entry["satellite_id"],
                "norad_id": entry["norad_id"],
                "canonical_name": entry["canonical_name"],
                "sources_and_dates": "; ".join(f"{s}: {v}" for s, v in entry["claims"]),
            })
    return rows


def _status_conflict_rows(db) -> list[dict]:
    with db.cursor() as cur:
        cur.execute(_STATUS_SQL + "SELECT * FROM disagree ORDER BY norad_id NULLS LAST, satellite_id")
        return cur.fetchall()


def _stale_owner_rows(db) -> list[dict]:
    with db.cursor() as cur:
        cur.execute(_STALE_SQL + "SELECT * FROM stale ORDER BY norad_id NULLS LAST, satellite_id")
        return cur.fetchall()


# All three conflict queries only change at ingest time. Cache the complete ordered rows once
# per refresh, then derive both the count helpers and page totals from those same rows. Empty
# pages still carry the true total, without rerunning each expensive CTE for count and page.
_status_rows_cache = cache.register("conflicts_status", _status_conflict_rows)
_stale_rows_cache = cache.register("conflicts_stale_owners", _stale_owner_rows)
_decay_rows_cache = cache.register("conflicts_decay", _decay_conflict_rows)


def count_status_conflicts(db) -> int:
    return len(_status_rows_cache.get(db))


def count_stale_owners(db) -> int:
    return len(_stale_rows_cache.get(db))


def count_decay_conflicts(db) -> int:
    return len(_decay_rows_cache.get(db))


@router.get("/status")
def conflicts_status(
    db=Depends(optional_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
):
    all_rows = _status_rows_cache.get(db)
    return {"rows": all_rows[offset:offset + limit], "total": len(all_rows)}


@router.get("/stale-owners")
def conflicts_stale_owners(
    db=Depends(optional_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
):
    all_rows = _stale_rows_cache.get(db)
    return {"rows": all_rows[offset:offset + limit], "total": len(all_rows)}


@router.get("/decay")
def conflicts_decay(
    db=Depends(optional_db),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
):
    all_rows = _decay_rows_cache.get(db)
    return {"rows": all_rows[offset:offset + limit], "total": len(all_rows)}
