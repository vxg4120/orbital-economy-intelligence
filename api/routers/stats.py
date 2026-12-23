"""GET /api/stats -- the Overview dashboard payload.

Headline counts, coverage percentages (mirroring quality/report.py section 6), the three conflict
counts, and the ingestion ledger (last run per source/endpoint/status, matching report.py's
section header). ``as_of`` is the day of the newest successful catalog pull, the same date
/api/stories gives; the footer of every view shows it. All read-only aggregates.
"""

from fastapi import APIRouter, Depends

from api import cache
from api.deps import optional_db
from api.routers.conflicts import (
    count_decay_conflicts,
    count_stale_owners,
    count_status_conflicts,
)
from api.routers.stories import _AS_OF_SQL
from identity.bus import METHODOLOGY_VERSION

router = APIRouter(tags=["stats"])


# On-orbit payloads + coverage denominators. Verbatim semantics from quality/report.py
# _section_coverage: on-orbit = PAYLOAD whose latest canonical status != DECAYED.
#
# with_2plus_ids is a count of identifier ROWS, kept here so that multi_source_pct means what
# it always meant for the clients that read it (the DQ report used to print the same count, and
# it now prints with_both_catalogs). It cannot fall below 100%: one SATCAT record alone writes
# three rows (norad, cospar, name_satcat). The Overview meter reads with_both_catalogs instead, which asks whether
# SATCAT and GCAT each hold an identifier for the payload (94.5% on 2026-11-13, when 1,128
# on-orbit payloads, nearly all launched since July 2026, had no GCAT row).
#
# in_orbit is every object type under the same status rule as on_orbit, so the Overview's
# cataloged-objects tile can say how much of the catalog is still up.
_COVERAGE_SQL = """
WITH latest_status AS (
    SELECT DISTINCT ON (satellite_id) satellite_id, canonical_status
    FROM satellite_status_history
    ORDER BY satellite_id, observed_at DESC
),
in_orbit AS (
    SELECT s.satellite_id, s.object_type
    FROM satellite s
    LEFT JOIN latest_status ls ON ls.satellite_id = s.satellite_id
    WHERE COALESCE(ls.canonical_status, 'UNKNOWN') != 'DECAYED'
),
on_orbit AS (
    SELECT satellite_id FROM in_orbit WHERE object_type = 'PAYLOAD'
),
with_operator AS (
    SELECT DISTINCT satellite_id FROM satellite_operator
    WHERE role = 'owner' AND valid_to IS NULL
),
with_status AS (
    SELECT satellite_id FROM latest_status WHERE canonical_status != 'UNKNOWN'
),
id_counts AS (
    SELECT satellite_id,
           count(*) AS n_ids,
           bool_or(source = 'satcat') AND bool_or(source = 'gcat') AS in_both_catalogs
    FROM satellite_identifier GROUP BY satellite_id
)
SELECT
    (SELECT count(*) FROM in_orbit) AS total_in_orbit,
    (SELECT count(*) FROM on_orbit) AS total_on_orbit,
    (SELECT count(*) FROM on_orbit oo JOIN with_operator wo
        ON wo.satellite_id = oo.satellite_id) AS with_operator,
    (SELECT count(*) FROM on_orbit oo JOIN with_status ws
        ON ws.satellite_id = oo.satellite_id) AS with_status,
    (SELECT count(*) FROM on_orbit oo JOIN id_counts ic
        ON ic.satellite_id = oo.satellite_id AND ic.n_ids >= 2) AS with_2plus_ids,
    (SELECT count(*) FROM on_orbit oo JOIN id_counts ic
        ON ic.satellite_id = oo.satellite_id AND ic.in_both_catalogs) AS with_both_catalogs
"""

# Last run per (source, normalized endpoint, status). Space-Track writes one ingest_run row PER
# 100-NORAD batch with the whole query URL as `endpoint` and a NULL status while in flight — left
# raw that floods the ledger with thousands of rows and leaks nulls the SPA crashes on. So:
#   * collapse spacetrack-style endpoints to their stable class name ('gp_history', 'decay') via
#     the `class/<name>` segment, falling back to the endpoint as-is for everything else;
#   * an in-flight row (status NULL) reads as 'running' if it started within 24h, else 'stale'
#     (killed/orphaned) — never a null;
#   * keep only the most recent run per (source, label, status) and cap the list at the 20
#     most-recently-active groups.
_INGEST_SQL = """
WITH normalized AS (
    SELECT
        source,
        COALESCE(substring(endpoint from 'class/([a-z_]+)'), endpoint) AS label,
        CASE
            WHEN status IS NOT NULL THEN status
            WHEN started_at >= now() - interval '24 hours' THEN 'running'
            ELSE 'stale'
        END AS status,
        started_at,
        finished_at,
        rows_ingested
    FROM ingest_run
),
last_per_group AS (
    SELECT DISTINCT ON (source, label, status)
        source, label, status, started_at, finished_at, rows_ingested
    FROM normalized
    ORDER BY source, label, status, started_at DESC NULLS LAST, finished_at DESC NULLS LAST
)
SELECT source, endpoint, status, finished_at, rows_ingested
FROM (
    SELECT source, label AS endpoint, status, finished_at, rows_ingested,
        COALESCE(finished_at, started_at) AS activity
    FROM last_per_group
    ORDER BY COALESCE(finished_at, started_at) DESC NULLS LAST
    LIMIT 20
) recent_groups
ORDER BY source, endpoint, status
"""


def _pct(numerator: int, denominator: int) -> float:
    if not denominator:
        return 0.0
    return round(100.0 * numerator / denominator, 1)


def _build_stats(db) -> dict:
    """Compute the whole Overview payload. Expensive (~8.9 s warm), so it is served from a cache.

    Kept separate from the route so the background refresher in api.cache can call it with its own
    connection rather than a request-scoped one.
    """
    with db.cursor() as cur:
        cur.execute(
            """
            SELECT
                (SELECT count(*) FROM satellite) AS satellites,
                (SELECT count(*) FROM operator) AS operators,
                (SELECT count(*) FROM satellite_identifier) AS identifier_rows,
                (SELECT count(*) FROM merge_log) AS merge_events,
                (SELECT count(*) FROM gp_elements) AS gp_elements
            """
        )
        totals = cur.fetchone()

        cur.execute(_COVERAGE_SQL)
        cov = cur.fetchone()

        cur.execute(_INGEST_SQL)
        ingest_runs = cur.fetchall()

        # Not derived from ingest_runs: that list is capped, so after a run of bad nights the
        # last good catalog pull can drop out of it.
        cur.execute(_AS_OF_SQL)
        as_of = cur.fetchone()["as_of"]

    total = cov["total_on_orbit"]
    return {
        "as_of": as_of.isoformat() if as_of else None,
        # every cataloged object, reentered ones included (in_orbit_objects is the live subset)
        "satellites": totals["satellites"],
        "in_orbit_objects": cov["total_in_orbit"],
        "on_orbit_payloads": total,
        "operators": totals["operators"],
        "identifier_rows": totals["identifier_rows"],
        "merge_events": totals["merge_events"],
        # every stored element set, all epochs, not one per object
        "gp_elements": totals["gp_elements"],
        "coverage": {
            "operator_pct": _pct(cov["with_operator"], total),
            "status_pct": _pct(cov["with_status"], total),
            "multi_source_pct": _pct(cov["with_2plus_ids"], total),
            "both_catalogs_pct": _pct(cov["with_both_catalogs"], total),
        },
        "conflicts": {
            "status": count_status_conflicts(db),
            "decay": count_decay_conflicts(db),
            "stale_owners": count_stale_owners(db),
        },
        # for the line under every page, which would otherwise ask for the whole methodology
        "bus_methodology": METHODOLOGY_VERSION,
        "ingest_runs": ingest_runs,
    }


_cache = cache.register("stats", _build_stats)


@router.get("/stats")
def get_stats(db=Depends(optional_db)):
    return _cache.get(db)
