"""GET /api/starlink -- the Starlink hub: how many are in orbit, launched and reentered.

The /starlink page answers three questions people search for ("how many Starlink satellites are
in orbit", "... have been launched", "... have reentered"), and the server writes the answers
into the HTML it sends (api/starlink_head.py), so a crawler that runs no script reads the same
numbers this endpoint returns. Both read one warm-cached payload, so they never disagree.

Counting rule. A satellite counts as Starlink when it is a resolved satellite with
``object_type = 'PAYLOAD'`` whose ``canonical_name`` begins with ``STARLINK`` (case-insensitive)
and does not contain ``TINTIN``. ``canonical_name`` is the resolved name: the current name claim
picked by identity/precedence.yml (``name: [ucs, gcat, satcat]``; no UCS export is loaded in
production, so GCAT's name, else CelesTrak SATCAT's), with identity/display_names.yml applied
last (it renames no Starlink). Both catalogs spell every production Starlink with that prefix
("Starlink-1007", "STARLINK-11432 [DTC]" for the Direct-to-Cell satellites), so suffixed
variants count; rocket bodies and debris from Starlink launches are other object types and do
not. TINTIN A and B, the 2018 prototypes, are excluded by name should a catalog ever spell them
with the prefix. This is the same name test the Overview's reentry panel uses
(api/routers/stories.py, api/routers/reentries.py).

The rule reads names, not resolved owners, on purpose: GCAT, the source of company attribution,
has named no payload numbered past the 5-digit NORAD rollover (69999, reached about
2026-07-12), so newly launched Starlinks are owned in the graph by a country-level placeholder
until it catches up (see the docstring of api/routers/stories.py). CelesTrak SATCAT does name
them, so the name rule keeps the hub current. A satellite counts once a catalog names it; a
piece still cataloged as "OBJECT A" days after launch does not count yet.

Definitions, all relative to ``as_of`` (the newest successful SATCAT or GCAT pull, the rule
/api/stories uses): in orbit means launched on or before ``as_of`` with no decay date on or
before it; reentered means a decay date on or before it (decay dates resolve Space-Track decay
messages, then SATCAT, then GCAT). ``operational`` counts the in-orbit Starlinks whose latest
canonical status (mv_latest_satellite_status, as /api/stories' active fleet reads it) is
ACTIVE; it is null when none of them has a status at all.

The counts come from one grouped read of (launch_date, decay_date) pairs; everything else is
computed by the DB-free helpers below (tests/test_api_starlink.py). The four reads run in one
psycopg pipeline and the payload is served from the warm cache, like /api/stories.
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Iterable, Sequence

import psycopg
from fastapi import APIRouter, Depends

from api import cache
from api.deps import optional_db
from api.routers.satellites import with_precision
from api.routers.stories import _AS_OF_SQL, _run_all, is_partial, month_key

router = APIRouter(tags=["starlink"])

WINDOW_DAYS = 30  # reentered_30d: decay_date in (as_of - 30 days, as_of]
RECENT_LAUNCHES = 10
RECENT_REENTRIES = 10

# The counting rule in SQL (see the module docstring); is_starlink below is its Python twin and
# tests/test_api_starlink.py checks the two agree. %% is a literal % under psycopg parameters.
STARLINK_WHERE = """
    s.object_type = 'PAYLOAD'
    AND s.canonical_name ILIKE 'starlink%%'
    AND s.canonical_name NOT ILIKE '%%tintin%%'
"""

# Every Starlink as (launch_date, decay_date, n): a few thousand pairs at most, from which the
# totals, the year-to-date and 30-day counts and the monthly series are all computed.
_PAIRS_SQL = f"""
SELECT s.launch_date, s.decay_date, count(*) AS n
FROM satellite s
WHERE {STARLINK_WHERE}
GROUP BY s.launch_date, s.decay_date
"""

# In-orbit Starlinks by latest canonical status (migration 0025). ``with_status`` tells "no
# status data" (null) apart from "none active" (0).
_OPERATIONAL_SQL = f"""
SELECT count(ls.satellite_id) AS with_status,
       count(*) FILTER (WHERE ls.canonical_status = 'ACTIVE') AS active
FROM satellite s
LEFT JOIN mv_latest_satellite_status ls ON ls.satellite_id = s.satellite_id
WHERE {STARLINK_WHERE}
  AND s.launch_date <= %(ref)s
  AND (s.decay_date IS NULL OR s.decay_date > %(ref)s)
"""

# The newest launch groups, keyed by oei_launch_key on the COSPAR id (migration 0013) as the
# Overview's launch list keys them. oei_launch_key is evaluated per row (about 0.1 ms), so it is
# not run over every Starlink, and the work is done in two steps:
#   1. ``candidates`` keys only the rows from the n newest launch dates and ``picked`` keeps the
#      n newest keys by their newest piece (n groups have at most n newest dates between them).
#   2. ``members`` is every Starlink row with one of those keys, whatever its launch date. The
#      pieces of one launch need not share a launch_date: each satellite row takes the date of
#      the catalog that created it (identity/match.py), so a launch can straddle a day, and a
#      piece dated before the window would otherwise drop out of its group. The cheap test on
#      the COSPAR id's leading year keeps the per-row key off rows that cannot match.
# A group's date is its earliest piece's (as /api/stories dates it) and its payloads count every
# member; the lead is the lowest piece letter (A before B before AA).
_RECENT_LAUNCHES_SQL = f"""
WITH candidates AS (
    SELECT oei_launch_key(s.cospar_id) AS launch_key, s.launch_date
    FROM satellite s
    WHERE {STARLINK_WHERE}
      AND s.launch_date <= %(ref)s
      AND s.launch_date >= (
          SELECT min(d) FROM (
              SELECT DISTINCT s.launch_date AS d
              FROM satellite s
              WHERE {STARLINK_WHERE} AND s.launch_date <= %(ref)s
              ORDER BY d DESC
              LIMIT %(n)s
          ) newest)
),
picked AS (
    SELECT launch_key
    FROM candidates
    WHERE launch_key IS NOT NULL
    GROUP BY launch_key
    ORDER BY max(launch_date) DESC, launch_key DESC
    LIMIT %(n)s
),
members AS (
    SELECT s.satellite_id, s.canonical_name, s.cospar_id, s.launch_date,
           oei_launch_key(s.cospar_id) AS launch_key
    FROM satellite s
    WHERE {STARLINK_WHERE}
      AND s.launch_date <= %(ref)s
      AND left(btrim(s.cospar_id), 4) IN (SELECT left(launch_key, 4) FROM picked)
      AND oei_launch_key(s.cospar_id) IN (SELECT launch_key FROM picked)
),
groups AS (
    SELECT launch_key, min(launch_date) AS date, count(*) AS payloads
    FROM members
    GROUP BY launch_key
),
lead AS (
    SELECT DISTINCT ON (m.launch_key) m.launch_key, m.satellite_id, m.canonical_name
    FROM members m
    ORDER BY m.launch_key, length(m.cospar_id), m.cospar_id, m.satellite_id
)
SELECT g.date, g.payloads, l.satellite_id AS lead_satellite_id, l.canonical_name AS lead_name
FROM groups g
JOIN lead l ON l.launch_key = g.launch_key
ORDER BY g.date DESC, g.launch_key DESC
"""

_RECENT_REENTRIES_SQL = f"""
SELECT s.satellite_id, s.canonical_name AS name, s.norad_id, s.decay_date AS date,
       s.launch_date AS launched
FROM satellite s
WHERE {STARLINK_WHERE}
  AND s.decay_date <= %(ref)s
ORDER BY s.decay_date DESC, s.satellite_id DESC
LIMIT %(n)s
"""


# ---- pure helpers (DB-free; tests/test_api_starlink.py) ---------------------------------------


def is_starlink(name: str | None, object_type: str | None) -> bool:
    """The counting rule, as STARLINK_WHERE applies it in SQL."""
    low = (name or "").lower()
    return object_type == "PAYLOAD" and low.startswith("starlink") and "tintin" not in low


def months_between(first: str, last: str) -> list[str]:
    """Every 'YYYY-MM' from ``first`` through ``last``, oldest first."""
    year, mon = (int(x) for x in first.split("-"))
    out: list[str] = []
    while (key := f"{year:04d}-{mon:02d}") <= last:
        out.append(key)
        year, mon = (year + 1, 1) if mon == 12 else (year, mon + 1)
    return out


def starlink_counts(
    pairs: Iterable[tuple[dt.date | None, dt.date | None, int]],
    ref: dt.date,
    window_days: int = WINDOW_DAYS,
) -> dict:
    """Every count in the payload from (launch_date, decay_date, n) rows, as of ``ref``.

    A decay date after ``ref`` has not happened yet and reads as none; a launch date after
    ``ref`` (or none) keeps the row out of launched and in-orbit counts, though its reentry, if
    any, still counts as a reentry. The month-end in-orbit count uses
    in_orbit(E) = launched by E - launched by E and decayed by E, where a row leaves the series
    in the month of the later of its two dates, so it is exact for every month end, and the
    last (partial) month ends at ``ref`` itself.
    """
    window_start = ref - dt.timedelta(days=window_days)
    launched_m: Counter[str] = Counter()
    reentered_m: Counter[str] = Counter()
    departed_m: Counter[str] = Counter()
    launched_total = reentered_total = in_orbit = 0
    launched_ytd = reentered_ytd = reentered_window = 0
    first: dt.date | None = None
    for launch, decay, n in pairs:
        if decay is not None and decay > ref:
            decay = None
        if decay is not None:
            reentered_total += n
            reentered_m[month_key(decay)] += n
            if decay.year == ref.year:
                reentered_ytd += n
            if decay > window_start:
                reentered_window += n
        if launch is None or launch > ref:
            continue
        launched_total += n
        launched_m[month_key(launch)] += n
        first = launch if first is None else min(first, launch)
        if launch.year == ref.year:
            launched_ytd += n
        if decay is None:
            in_orbit += n
        else:
            departed_m[month_key(max(launch, decay))] += n

    monthly: list[dict] = []
    if first is not None:
        cum = 0
        for m in months_between(month_key(first), month_key(ref)):
            cum += launched_m[m] - departed_m[m]
            monthly.append({
                "month": m,
                "launched": launched_m[m],
                "reentered": reentered_m[m],
                "in_orbit": cum,
                "partial": is_partial(m, ref),
            })
    return {
        "in_orbit": in_orbit,
        "launched_total": launched_total,
        "reentered_total": reentered_total,
        "year": ref.year,
        "launched_ytd": launched_ytd,
        "reentered_ytd": reentered_ytd,
        "reentered_30d": reentered_window,
        "first_launch": first.isoformat() if first else None,
        "monthly": monthly,
    }


def operational_count(row: dict | None) -> int | None:
    """ACTIVE in-orbit Starlinks, or None when none of them carries a status at all."""
    if not row or not row["with_status"]:
        return None
    return row["active"]


# ---- compute ---------------------------------------------------------------------------------


def build_payload(ref: dt.date, pairs: Sequence[dict], operational: dict | None,
                  launches: Sequence[dict], reentries: Sequence[dict]) -> dict:
    counts = starlink_counts(((r["launch_date"], r["decay_date"], r["n"]) for r in pairs), ref)
    return {
        "as_of": ref.isoformat(),
        "in_orbit": counts["in_orbit"],
        "operational": operational_count(operational),
        "launched_total": counts["launched_total"],
        "reentered_total": counts["reentered_total"],
        "year": counts["year"],
        "launched_ytd": counts["launched_ytd"],
        "reentered_ytd": counts["reentered_ytd"],
        "reentered_30d": counts["reentered_30d"],
        "first_launch": counts["first_launch"],
        "monthly": counts["monthly"],
        "recent_launches": [
            {
                "date": r["date"].isoformat(),
                "payloads": r["payloads"],
                "lead_satellite_id": r["lead_satellite_id"],
                "lead_name": r["lead_name"],
            }
            for r in launches
        ],
        "recent_reentries": [
            {
                "satellite_id": r["satellite_id"],
                "name": r["name"],
                "norad_id": r["norad_id"],
                "date": r["date"].isoformat(),
                "decay_precision": r["decay_precision"],
                "launched": r["launched"].isoformat() if r["launched"] else None,
            }
            for r in reentries
        ],
    }


def _build_starlink(db: psycopg.Connection) -> dict:
    with db.cursor() as cur:
        cur.execute(_AS_OF_SQL)
        ref = cur.fetchone()["as_of"] or dt.datetime.now(dt.UTC).date()
    pairs, operational, launches, reentries = _run_all(
        db,
        [
            (_PAIRS_SQL, {}),
            (_OPERATIONAL_SQL, {"ref": ref}),
            (_RECENT_LAUNCHES_SQL, {"ref": ref, "n": RECENT_LAUNCHES}),
            (_RECENT_REENTRIES_SQL, {"ref": ref, "n": RECENT_REENTRIES}),
        ],
    )
    with db.cursor() as cur:
        with_precision(cur, reentries, "date")
    return build_payload(ref, pairs, operational[0] if operational else None, launches,
                         reentries)


_cache = cache.register("starlink", _build_starlink)


def cached_payload(db: psycopg.Connection) -> dict:
    """The payload /api/starlink serves (the server-rendered /starlink page reads it too)."""
    return _cache.get(db)


def warm_payload() -> dict | None:
    """The warm payload if one has been computed, without touching the database."""
    return _cache.peek()


@router.get("/starlink")
def get_starlink(db=Depends(optional_db)):
    return cached_payload(db)
