"""The app's own sitemap, built from the route table's origin: GET /sitemap.xml.

Caddy used to answer /sitemap.xml for this host with a literal that spelled the origin out, so a
domain move could leave every <loc> pointing at the old host. The app now writes it from
``web/public/seo-routes.json``: every indexable section of the table (a route with no required
id and no ``noindex``, in table order, with the ``changefreq`` and ``priority`` the entry gives),
then the entity pages worth a crawler's time: every active payload's Resolver card, every
operator that owns at least one payload, and every company and bus model with enough payloads to be
on the leaderboards. Debris, rocket bodies and dead payloads stay out; they
are reachable from those pages, and tens of thousands of near-empty cards would only dilute the
crawl. So do the owners that are a country code or a placeholder and no operator.

A sitemap file holds at most 50,000 URLs. Past ``CHUNK`` the response becomes a sitemap index
naming ``/sitemap-1.xml`` .. ``/sitemap-N.xml``; below it, ``/sitemap.xml`` is the one urlset and
the numbered files 404.

The entity list comes from three reads, kept warm on the api.cache timer: it only moves
when the nightly rebuilds the graph.
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from xml.sax.saxutils import escape

import psycopg

from api import cache
from api.routers.buses import METHODOLOGY
from api.seo import Routes, section_paths

log = logging.getLogger(__name__)

CHUNK = 45_000
_NS = "http://www.sitemaps.org/schemas/sitemap/0.9"

# Active payloads: the satellites someone is likely to look up. Latest status per satellite from
# mv_latest_satellite_status (migration 0025, the Resolver card's ordering, refreshed right after
# the nightly graph build), so this is one join instead of a sort per satellite.
_ACTIVE_PAYLOADS_SQL = """
SELECT s.satellite_id
FROM satellite s
JOIN mv_latest_satellite_status ls ON ls.satellite_id = s.satellite_id
WHERE s.object_type = 'PAYLOAD' AND ls.canonical_status = 'ACTIVE'
ORDER BY s.satellite_id
"""

# Operators that currently own at least one payload, live or not: a fleet that reentered still
# has a history page worth reading (Swarm Technologies), an owner of only debris does not. An
# operator without a class is one of SATCAT's owner codes for a country, or a placeholder
# ("To Be Determined"): nobody searches for a satellite operator of that name.
_OPERATORS_SQL = """
SELECT DISTINCT so.operator_id
FROM satellite_operator so
JOIN satellite s ON s.satellite_id = so.satellite_id
JOIN operator o ON o.operator_id = so.operator_id
WHERE so.role = 'owner' AND so.valid_to IS NULL AND s.object_type = 'PAYLOAD'
  AND o.operator_class IS NOT NULL
ORDER BY so.operator_id
"""

# The addresses of the companies and the bus models as api/bus_head.py gives them out: a bus that
# shares its slug with a company, however small, has its kind in the address.
_BUSES_SQL = """
SELECT '/buses/' || manufacturer_slug
FROM v_bus_benchmarks_manufacturer WHERE fleet_total >= %(floor)s
UNION ALL
SELECT '/buses/' || b.bus_slug || CASE WHEN EXISTS (
    SELECT 1 FROM satellite_bus m WHERE m.manufacturer_slug = b.bus_slug) THEN '?kind=bus' ELSE '' END
FROM v_bus_benchmarks_bus b WHERE b.fleet_total >= %(floor)s
ORDER BY 1
"""


@dataclass(frozen=True)
class Entry:
    path: str
    changefreq: str | None = None
    priority: str | None = None


def entity_entries(db) -> list[Entry]:
    """The entity pages: active payloads, operators that own a payload, then companies and buses."""
    with db.cursor() as cur:
        cur.execute(_ACTIVE_PAYLOADS_SQL)
        sats = [_first(r) for r in cur.fetchall()]
        cur.execute(_OPERATORS_SQL)
        ops = [_first(r) for r in cur.fetchall()]
        cur.execute(_BUSES_SQL, {"floor": METHODOLOGY["cohort_minimum"]})
        buses = [_first(r) for r in cur.fetchall()]
    return ([Entry(f"/resolver/{i}", "weekly") for i in sats]
            + [Entry(f"/operators/{i}", "weekly") for i in ops]
            + [Entry(path, "weekly") for path in buses])


def _first(row):
    # dict rows from the request connection, tuples from a plain one
    return next(iter(row.values())) if isinstance(row, dict) else row[0]


_entities = cache.register("sitemap-entities", entity_entries)


def static_entries(routes: Routes) -> list[Entry]:
    """Every indexable section of the route table, in table order."""
    return [Entry(path, r.changefreq, r.priority) for r, path in section_paths(routes)]


def entries(routes: Routes, db) -> list[Entry]:
    """The sections, then the entity pages. ``db`` is None when no connection could be opened:
    a warm list is still served, and with none the sections alone, never a 500, so a crawler
    that arrives while the database is down still reads a valid sitemap."""
    try:
        found = _entities.get(db) if db is not None or cache.is_enabled() else []
    except psycopg.Error:
        log.warning("sitemap: database unavailable; serving the sections alone", exc_info=True)
        found = []
    return static_entries(routes) + found


def _urlset(origin: str, items: list[Entry]) -> str:
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', f'<urlset xmlns="{_NS}">']
    for e in items:
        parts.append(f"<url><loc>{escape(origin + e.path)}</loc>")
        if e.changefreq:
            parts.append(f"<changefreq>{escape(e.changefreq)}</changefreq>")
        if e.priority:
            parts.append(f"<priority>{escape(e.priority)}</priority>")
        parts.append("</url>")
    parts.append("</urlset>")
    return "".join(parts)


def _index(origin: str, n: int) -> str:
    parts = ['<?xml version="1.0" encoding="UTF-8"?>', f'<sitemapindex xmlns="{_NS}">']
    for i in range(1, n + 1):
        parts.append(f"<sitemap><loc>{escape(f'{origin}/sitemap-{i}.xml')}</loc></sitemap>")
    parts.append("</sitemapindex>")
    return "".join(parts)


def render(routes: Routes, items: list[Entry], part: int | None = None) -> str | None:
    """The XML for /sitemap.xml (``part`` None) or /sitemap-<part>.xml; None means 404."""
    chunks = [items[i:i + CHUNK] for i in range(0, len(items), CHUNK)] or [[]]
    if len(chunks) == 1:
        return _urlset(routes.origin, chunks[0]) if part is None else None
    if part is None:
        return _index(routes.origin, len(chunks))
    return _urlset(routes.origin, chunks[part - 1]) if 1 <= part <= len(chunks) else None
