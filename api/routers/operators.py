"""Operator league table, per-operator detail and fleet list (the Operators view's data).

Fleet counts are over the CURRENT owned fleet (role='owner', valid_to IS NULL) joined to each
satellite's latest canonical status: on-orbit = status != DECAYED, active = status ACTIVE.
The league lists EVERY operator in the graph, including the ones holding no current fleet
(acquired shells, holding companies, orgs known only as manufacturers), so its total is the
same number the header's OPERATORS counter shows (count of the operator table); with_fleet
says how many of them own at least one cataloged object, and with_on_orbit how many of those
still own one in orbit. A fleet counts reentered objects, debris and rocket bodies too, so
with_fleet alone overstates who has anything up: on 2026-11-13, 413 of its 1,392 operators had
nothing left in orbit (Swarm Technologies, fleet 111, on-orbit 0). Zero-fleet operators sort
last under the default fleet order. ``q`` narrows the league to the operators a name finds, and
the three counts then count those.
The detail endpoint adds the MSO hierarchy (parents/children/acquisitions from
operator_relationship), the fleet by status, the fleet in orbit by orbital regime, and the
operator's shared shells in the congestion field (api/routers/congestion.py, from
v_congestion_exposure). The fleet endpoint lists every object the operator owns, newest launch
first. All of them read the latest status from the one place, so a tab lists as many objects as
the chart, the tiles and the league row count.
"""

import re
import unicodedata

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import get_db
from api.operator_names import ENGLISH_NAMES
from api.place import AWAY_SQL, PLACE_JOIN
from api.routers.congestion import operator_exposure

router = APIRouter(prefix="/operators", tags=["operators"])

_SORTS = {
    "fleet": "fleet_total DESC, operator_id",
    "active": "fleet_active DESC, operator_id",
    # by the name the page prints
    "name": "COALESCE(en.english, canonical_name), operator_id",
}

# Current owned fleet per operator, joined to latest status. The shared CTE feeds both the
# paged SELECT and a separate count(*) so the pagination total is stable at any offset (a
# windowed count(*) OVER() vanishes to 0 once OFFSET passes the last row).
# Latest status comes from mv_latest_satellite_status (migration 0025), refreshed by the nightly
# right after build_graph. The live DISTINCT ON sorted all 4.95M history rows, 5.3 s per query
# and so 12.7 s per request; the view gives identical counts for all 1,480 operators on
# production (checked 2026-11-19) in 0.1 s.
_LEAGUE_CTE = """
WITH latest_status AS (
    SELECT satellite_id, canonical_status FROM mv_latest_satellite_status
),
owned AS (
    SELECT DISTINCT operator_id, satellite_id
    FROM satellite_operator WHERE role = 'owner' AND valid_to IS NULL
),
agg AS (
    -- count(ow.satellite_id) rather than count(*): an operator with no owned satellite still
    -- yields one row from the LEFT JOIN, and that row must count as a fleet of zero, not one.
    SELECT
        o.operator_id, o.canonical_name, o.country, o.operator_class,
        count(ow.satellite_id) AS fleet_total,
        count(ow.satellite_id) FILTER (
            WHERE COALESCE(ls.canonical_status, 'UNKNOWN') <> 'DECAYED') AS fleet_on_orbit,
        count(ow.satellite_id) FILTER (WHERE ls.canonical_status = 'ACTIVE') AS fleet_active
    FROM operator o
    LEFT JOIN owned ow ON ow.operator_id = o.operator_id
    LEFT JOIN latest_status ls ON ls.satellite_id = ow.satellite_id
    GROUP BY o.operator_id
)
"""

# The English name a page prints in place of a transliterated one (api/operator_names.py).
_ENGLISH_NAME_SQL = """
LEFT JOIN unnest(%(catalog_names)s::text[], %(english_names)s::text[]) AS en (catalog, english)
       ON en.catalog = agg.canonical_name
"""

# An accent on its own, as NFD sets it apart from its letter. Postgres reads this pattern as well.
_ACCENTS = r"[\u0300-\u036f]"


def _has(name: str) -> str:
    """SQL for: this name contains the search, whatever the accents. GCAT leaves them out of nearly
    every name (Technische Universitat Berlin) and writes them in a few, and readers do either."""
    return f"regexp_replace(normalize({name}, NFD), '{_ACCENTS}', '', 'g') ILIKE %(contains)s"


# A search also reads every other spelling and code the catalogs have for the operator.
_MATCH_SQL = f"""
WHERE ({_has("agg.canonical_name")}
       OR {_has("en.english")}
       OR EXISTS (SELECT 1 FROM operator_alias a
                  WHERE a.operator_id = agg.operator_id AND {_has("a.alias")}))
"""

# The alias that found an operator neither of its printed names would have, so a reader who types
# "hughes" is told why EchoStar is there.
_MATCHED_ALIAS_SQL = f"""
CASE WHEN {_has("agg.canonical_name")} OR {_has("en.english")} THEN NULL
     ELSE (SELECT a.alias FROM operator_alias a
             WHERE a.operator_id = agg.operator_id AND {_has("a.alias")}
             ORDER BY length(a.alias), a.alias LIMIT 1)
END
"""

_LEAGUE_PAGE_SQL = _LEAGUE_CTE + """
SELECT
    agg.*,
    {matched_alias} AS matched_alias,
    (SELECT p.canonical_name
       FROM operator_relationship orl JOIN operator p ON p.operator_id = orl.parent_id
       WHERE orl.child_id = agg.operator_id
         AND orl.valid_from <= current_date
         AND (orl.valid_to IS NULL OR orl.valid_to > current_date)
       ORDER BY orl.valid_from DESC LIMIT 1) AS parent_name
FROM agg
{english}
{match}
ORDER BY {order}
LIMIT %(limit)s OFFSET %(offset)s
"""

_LEAGUE_COUNT_SQL = _LEAGUE_CTE + (
    "SELECT count(*) AS total, count(*) FILTER (WHERE fleet_total > 0) AS with_fleet, "
    "count(*) FILTER (WHERE fleet_on_orbit > 0) AS with_on_orbit FROM agg"
)


@router.get("")
def league_table(
    db=Depends(get_db),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
    sort: str = Query("fleet"),
    q: str = Query(""),
):
    order = _SORTS.get(sort)
    if order is None:
        raise HTTPException(status_code=422, detail=f"sort must be one of {sorted(_SORTS)}")
    q = q.replace("\0", "").strip()  # Postgres text cannot hold a NUL
    q = re.sub(_ACCENTS, "", unicodedata.normalize("NFD", q))
    # "%" or "_" in a name means that character, not "everything" (as in satellites.search)
    esc = q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
    params = {
        "catalog_names": list(ENGLISH_NAMES), "english_names": list(ENGLISH_NAMES.values()),
        "contains": f"%{esc}%", "limit": limit, "offset": offset,
    }
    match = _MATCH_SQL if q else ""
    page = _LEAGUE_PAGE_SQL.format(english=_ENGLISH_NAME_SQL, match=match, order=order,
                                   matched_alias=_MATCHED_ALIAS_SQL if q else "NULL")
    with db.cursor() as cur:
        cur.execute(_LEAGUE_COUNT_SQL + _ENGLISH_NAME_SQL + match, params)
        counts = cur.fetchone()
        cur.execute(page, params)
        rows = cur.fetchall()
    return {
        "rows": rows,
        "total": counts["total"],
        "with_fleet": counts["with_fleet"],
        "with_on_orbit": counts["with_on_orbit"],
    }


# One operator's current owned fleet, each object with its latest status: from the same view as the
# league, so the page a row opens counts what the row counted.
_FLEET_CTE = """
WITH fleet AS (
    SELECT s.satellite_id, s.norad_id, s.cospar_id, s.canonical_name, s.object_type,
           s.launch_date, s.decay_date,
           COALESCE(ls.canonical_status, 'UNKNOWN') AS canonical_status
    FROM (SELECT DISTINCT satellite_id FROM satellite_operator
          WHERE operator_id = %(operator_id)s AND role = 'owner' AND valid_to IS NULL) o
    JOIN satellite s ON s.satellite_id = o.satellite_id
    LEFT JOIN mv_latest_satellite_status ls ON ls.satellite_id = o.satellite_id
)
"""

# The fleet in orbit by regime, from the latest element set of each object. Only objects in orbit:
# the last elements of a satellite outlive it, so SpaceX read 11,927 in LEO with 11,219 up. The
# shape of the orbit decides and not its mean altitude, which called Molniya orbits (500 by 39,800
# km) MEO and geostationary satellites retired a few hundred km above the belt HEO. LEO stays
# under 2,000 km. HEO crosses that height, or is so elongated (eccentricity 0.2 and more) that no
# one altitude describes it. Of the rest, MEO lies more than 500 km below the belt, and GEO is the
# belt and everything above it, the graveyard included.
# identity.normalize.orbital_regime is not this: it compares objects across catalogs, keeps GEO to
# within 500 km of the belt on both sides, and calls a satellite retired above that MEO.
_REGIME_SQL = _FLEET_CTE + """
SELECT CASE WHEN e.apogee_km < 2000 THEN 'LEO'
            WHEN e.perigee_km < 2000 OR e.eccentricity >= 0.2 THEN 'HEO'
            WHEN (e.perigee_km + e.apogee_km) / 2.0 < 35286 THEN 'MEO'
            ELSE 'GEO' END AS regime,
       count(*) AS n
FROM fleet f JOIN mv_latest_gp_element e ON e.norad_id = f.norad_id
WHERE f.canonical_status <> 'DECAYED' AND e.perigee_km IS NOT NULL AND e.apogee_km IS NOT NULL
GROUP BY 1
"""

# Those around the Moon, the Sun or another body. An element set describes an orbit around Earth,
# so none of them has one.
_AWAY_SQL = _FLEET_CTE + f"""
SELECT count(*) AS n
FROM fleet s {PLACE_JOIN}
WHERE s.canonical_status <> 'DECAYED' AND {AWAY_SQL}
  AND NOT EXISTS (SELECT 1 FROM mv_latest_gp_element e WHERE e.norad_id = s.norad_id
                  AND e.perigee_km IS NOT NULL AND e.apogee_km IS NOT NULL)
"""

# The joint satellites that another organization owns and this one is a partner in: GCAT gives JWST
# to "GSFC/ESA". They are the owner's fleet, so no count of this page includes them.
_PARTNER_SQL = """
SELECT s.satellite_id, s.norad_id, s.canonical_name,
       ow.operator_id AS owner_id, ow.canonical_name AS owner_name,
       COALESCE(ls.canonical_status, 'UNKNOWN') AS canonical_status,
       count(*) OVER () AS total
FROM (SELECT DISTINCT satellite_id FROM satellite_operator
      WHERE operator_id = %(operator_id)s AND role = 'partner' AND valid_to IS NULL) p
JOIN satellite s ON s.satellite_id = p.satellite_id
LEFT JOIN LATERAL (
    SELECT o.operator_id, o.canonical_name
    FROM satellite_operator so JOIN operator o ON o.operator_id = so.operator_id
    WHERE so.satellite_id = p.satellite_id AND so.role = 'owner' AND so.valid_to IS NULL
    ORDER BY so.valid_from DESC LIMIT 1) ow ON true
LEFT JOIN mv_latest_satellite_status ls ON ls.satellite_id = p.satellite_id
ORDER BY (ls.canonical_status = 'DECAYED') NULLS FIRST, s.launch_date DESC NULLS LAST,
         s.satellite_id
LIMIT 12
"""

# The canonical taxonomy (db/migrations/0004_identity.sql, status_mapping).
_STATUSES = ("ACTIVE", "PARTIAL", "SPARE", "INACTIVE", "GRAVEYARD", "DECAYED", "UNKNOWN")


@router.get("/{operator_id}")
def detail(operator_id: int, db=Depends(get_db)):
    with db.cursor() as cur:
        cur.execute(
            "SELECT operator_id, canonical_name, country, operator_class "
            "FROM operator WHERE operator_id = %s",
            (operator_id,),
        )
        operator = cur.fetchone()
        if operator is None:
            raise HTTPException(status_code=404, detail="operator not found")

        cur.execute(
            "SELECT orl.parent_id AS operator_id, p.canonical_name, orl.relationship, "
            "       orl.valid_from, orl.valid_to "
            "FROM operator_relationship orl JOIN operator p ON p.operator_id = orl.parent_id "
            "WHERE orl.child_id = %s ORDER BY orl.valid_from, orl.relationship",
            (operator_id,),
        )
        parents = cur.fetchall()

        cur.execute(
            "SELECT orl.child_id AS operator_id, c.canonical_name, orl.relationship, "
            "       orl.valid_from, orl.valid_to "
            "FROM operator_relationship orl JOIN operator c ON c.operator_id = orl.child_id "
            "WHERE orl.parent_id = %s ORDER BY orl.valid_from, orl.relationship",
            (operator_id,),
        )
        children = cur.fetchall()

        # Acquisition history: M&A edges either direction, counterpart named as child/parent.
        cur.execute(
            "SELECT c.canonical_name AS child, p.canonical_name AS parent, orl.relationship, "
            "       orl.valid_from, orl.valid_to "
            "FROM operator_relationship orl "
            "JOIN operator c ON c.operator_id = orl.child_id "
            "JOIN operator p ON p.operator_id = orl.parent_id "
            "WHERE orl.relationship IN ('acquired_by', 'merged_into') "
            "  AND (orl.child_id = %s OR orl.parent_id = %s) "
            "ORDER BY orl.valid_from",
            (operator_id, operator_id),
        )
        acquisitions = cur.fetchall()

        cur.execute(
            _FLEET_CTE + "SELECT canonical_status AS status, count(*) AS n FROM fleet "
            "GROUP BY 1 ORDER BY 2 DESC, 1",
            {"operator_id": operator_id},
        )
        fleet_by_status = {r["status"]: r["n"] for r in cur.fetchall()}

        cur.execute(_REGIME_SQL, {"operator_id": operator_id})
        fleet_by_regime = {r["regime"]: r["n"] for r in cur.fetchall()}
        cur.execute(_AWAY_SQL, {"operator_id": operator_id})
        away = cur.fetchone()["n"]

        # A page loaded before the fleet endpoint existed still reads this sample.
        cur.execute(
            _FLEET_CTE + "SELECT satellite_id, norad_id, cospar_id, canonical_name, object_type, "
            "canonical_status FROM fleet "
            "ORDER BY (canonical_status = 'ACTIVE') DESC, norad_id NULLS LAST, satellite_id "
            "LIMIT 20",
            {"operator_id": operator_id},
        )
        top_satellites = cur.fetchall()

        cur.execute(_PARTNER_SQL, {"operator_id": operator_id})
        joint = cur.fetchall()
        partner_in = {"total": joint[0]["total"] if joint else 0,
                      "rows": [{k: v for k, v in r.items() if k != "total"} for r in joint]}

    fleet_total = sum(fleet_by_status.values())
    operator["fleet_total"] = fleet_total
    operator["fleet_on_orbit"] = sum(
        n for st, n in fleet_by_status.items() if st != "DECAYED")
    operator["fleet_active"] = fleet_by_status.get("ACTIVE", 0)

    # Objects in orbit with no element set fall outside the four regimes. Some are not around Earth;
    # surface the remainder as well, so that the regimes add up to the fleet in orbit.
    if away:
        fleet_by_regime["AWAY"] = away
    unclassified = operator["fleet_on_orbit"] - sum(fleet_by_regime.values())
    if unclassified > 0:
        fleet_by_regime["NO_ELEMENTS"] = unclassified

    return {
        "operator": operator,
        "parents": parents,
        "children": children,
        "fleet_by_status": fleet_by_status,
        "fleet_by_regime": fleet_by_regime,
        "acquisitions": acquisitions,
        "top_satellites": top_satellites,
        "partner_in": partner_in,
        # Shared shells in the congestion field (docs/specs/congestion-exposure.md); None when
        # none of the operator's objects is in the field.
        "congestion": operator_exposure(db, operator_id),
    }


@router.get("/{operator_id}/satellites")
def fleet(
    operator_id: int,
    db=Depends(get_db),
    status: str | None = Query(None),
    limit: int = Query(50, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
):
    """The whole current fleet, reentered objects included, newest launch first. A rocket carries
    up to a hundred of them, so satellite_id settles the order within a launch day and no page
    repeats or skips one."""
    if status is not None and status not in _STATUSES:
        raise HTTPException(status_code=422, detail=f"status must be one of {sorted(_STATUSES)}")
    where = "" if status is None else "WHERE canonical_status = %(status)s"
    params = {"operator_id": operator_id, "status": status, "limit": limit, "offset": offset}
    with db.cursor() as cur:
        cur.execute("SELECT 1 FROM operator WHERE operator_id = %(operator_id)s", params)
        if cur.fetchone() is None:
            raise HTTPException(status_code=404, detail="operator not found")
        cur.execute(f"{_FLEET_CTE} SELECT count(*) AS total FROM fleet {where}", params)
        total = cur.fetchone()["total"]
        cur.execute(
            f"{_FLEET_CTE} SELECT * FROM fleet {where} "
            "ORDER BY launch_date DESC NULLS LAST, satellite_id LIMIT %(limit)s OFFSET %(offset)s",
            params,
        )
        return {"rows": cur.fetchall(), "total": total}
