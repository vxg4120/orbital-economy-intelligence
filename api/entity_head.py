"""Per-entity document heads for the deep links worth sharing and indexing.

api/seo.py gives every path its route's generic head: /resolver/25544 and /resolver/1 both read
"Resolver · Orbital Economy Terminal" to a crawler or a share card. For the two entity routes
that carry most of the catalog, a satellite's Resolver card and an operator's page, this module
reads the entity and writes a head of its own: a title with the name (and NORAD id), a
description assembled from real fields (identifiers, type, launch date, owner, status, and the
attributes the catalogs disagree on), a canonical URL and a small JSON-LD block.

Cost: one statement per lookup, by primary key, on its own short read-only connection, and
the result (a miss included) is kept for ``TTL_S`` in a bounded in-process cache, so a crawler
walking the sitemap costs one read per entity per quarter hour. The data only moves when the
nightly rebuilds the graph.

Safety: every value goes through the same HTML escaping as the route heads, and the JSON-LD is
serialised with <, > and & escaped so no value can close its script element. An id that is not
a plain number, or names nothing, is ``NOT_FOUND``: the page is served with the not-found head,
a noindex and a 404, as an unknown path is. A database error is not a miss: the route's generic
head is served with a 200, as before this module existed.

Bus pages (/buses/:slug) keep their generic head: a cohort's numbers come from whole-catalog
benchmark views and a retired slug can alias or archive (api/routers/buses.py), which is not one
indexed read.
"""

from __future__ import annotations

import json
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

import psycopg
from psycopg.rows import dict_row

from api import cache
from api.routers.satellites import _comparable_claims, _conflict_attributes
from common.db import get_conn
from identity.decay_claims import GCAT_DECAY_KEYS_SQL

log = logging.getLogger(__name__)

TTL_S = 900.0
MAX_ENTRIES = 4096


@dataclass(frozen=True)
class EntityHead:
    title: str
    description: str
    canonical_path: str
    jsonld: dict


class _NotFound:
    def __repr__(self) -> str:
        return "NOT_FOUND"


NOT_FOUND = _NotFound()

# ---- satellite ------------------------------------------------------------------------------

# Everything the head needs in one statement: the resolved fields, the current owner, the latest
# status (the Resolver card's own ordering), and what the conflict badge is computed from (each
# source's current claim per attribute, the GCAT keys that ended in a decay, the status map).
_SATELLITE_SQL = f"""
SELECT s.satellite_id, s.norad_id, s.cospar_id, s.canonical_name, s.object_type,
       s.launch_date, s.decay_date,
       op.operator_id, op.operator_name,
       (SELECT ssh.canonical_status
          FROM satellite_status_history ssh
          WHERE ssh.satellite_id = s.satellite_id
          ORDER BY ssh.observed_at DESC, ssh.source LIMIT 1) AS canonical_status,
       (SELECT coalesce(json_agg(c), '[]'::json) FROM (
           SELECT DISTINCT ON (attribute, source) attribute, value, source, source_key
           FROM v_current_claim WHERE satellite_id = s.satellite_id
           ORDER BY attribute, source, source_key DESC) c) AS claims,
       (SELECT coalesce(array_agg(k.source_key), '{{}}')
          FROM ({GCAT_DECAY_KEYS_SQL}) k WHERE k.satellite_id = s.satellite_id) AS gcat_decay_keys,
       (SELECT coalesce(json_agg(json_build_array(source, source_value, canonical_status)),
                        '[]'::json)
          FROM status_mapping) AS status_map
FROM satellite s
LEFT JOIN LATERAL (
    SELECT so.operator_id, o.canonical_name AS operator_name
    FROM satellite_operator so JOIN operator o ON o.operator_id = so.operator_id
    WHERE so.satellite_id = s.satellite_id AND so.role = 'owner' AND so.valid_to IS NULL
    ORDER BY so.valid_from DESC LIMIT 1
) op ON true
WHERE s.satellite_id = %s
"""

_TYPE_WORDS = {"PAYLOAD": "payload", "ROCKET_BODY": "rocket body", "DEBRIS": "debris object"}
_ATTR_WORDS = {"decay_date": "decay date", "launch_date": "launch date",
               "object_type": "object type", "cospar_id": "COSPAR id"}


def satellite_title(row: dict, site_name: str) -> str:
    """'NAME (NORAD n) · Site'. web/src/seo.ts satelliteTitle writes the same string."""
    name = row["canonical_name"]
    if row.get("norad_id") is not None:
        return f"{name} (NORAD {row['norad_id']}) · {site_name}"
    if row.get("cospar_id"):
        return f"{name} ({row['cospar_id']}) · {site_name}"
    return f"{name} · {site_name}"


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def satellite_description(row: dict, conflicts: list[str]) -> str:
    ids = [f"NORAD {row['norad_id']}" if row.get("norad_id") is not None else None,
           f"COSPAR {row['cospar_id']}" if row.get("cospar_id") else None]
    ids = [i for i in ids if i]
    subject = row["canonical_name"] + (f" ({', '.join(ids)})" if ids else "")
    kind = _TYPE_WORDS.get(row.get("object_type") or "", "object")
    clauses = [f"launched on {row['launch_date']:%Y-%m-%d}" if row.get("launch_date") else None,
               f"owned by {row['operator_name']}" if row.get("operator_name") else None]
    clauses = [c for c in clauses if c]
    article = "an" if kind[0] in "aeiou" else "a"
    first = f"{subject} is {article} {kind}" + (f" {_join(clauses)}" if clauses else "") + "."
    sentences = [first]
    status = (row.get("canonical_status") or "").upper()
    if status == "DECAYED":
        when = f" on {row['decay_date']:%Y-%m-%d}" if row.get("decay_date") else ""
        sentences.append(f"It has reentered{when}.")
    elif status and status != "UNKNOWN":
        sentences.append(f"Status: {status.lower()}.")
    if conflicts:
        words = [_ATTR_WORDS.get(a, a.replace("_", " ")) for a in conflicts]
        sentences.append(f"The catalogs disagree on its {_join(words)}.")
    sentences.append("Identifier crosswalk, ownership history and every source's claims, "
                     "resolved from SATCAT, GCAT and Space-Track.")
    return " ".join(sentences)


def satellite_head(row: dict, origin: str, site_name: str) -> EntityHead:
    status_map = {(s, v): c for s, v, c in row.get("status_map") or []}
    claims = row.get("claims") or []
    conflicts = _conflict_attributes(
        _comparable_claims(claims, set(row.get("gcat_decay_keys") or [])), status_map)
    title = satellite_title(row, site_name)
    description = satellite_description(row, conflicts)
    path = f"/resolver/{row['satellite_id']}"
    url = origin + path
    identifiers = [{"@type": "PropertyValue", "propertyID": "NORAD", "value": str(row["norad_id"])}
                   ] if row.get("norad_id") is not None else []
    if row.get("cospar_id"):
        identifiers.append({"@type": "PropertyValue", "propertyID": "COSPAR",
                            "value": row["cospar_id"]})
    about: dict[str, Any] = {"@type": "Thing", "@id": f"{url}#object",
                             "name": row["canonical_name"]}
    if identifiers:
        about["identifier"] = identifiers
    ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": url,
        "url": url,
        "name": title,
        "description": description,
        "isPartOf": {"@id": f"{origin}/#website"},
        "about": about,
    }
    if row.get("operator_id") is not None and row.get("operator_name"):
        ld["mentions"] = {"@type": "Organization", "name": row["operator_name"],
                          "url": f"{origin}/operators/{row['operator_id']}"}
    return EntityHead(title, description, path, ld)


# ---- operator -------------------------------------------------------------------------------

# Fleet counts as the league table counts them (api/routers/operators.py): the current owned
# fleet joined to mv_latest_satellite_status, so the head and the table say the same numbers.
_OPERATOR_SQL = """
SELECT o.operator_id, o.canonical_name, o.country, o.operator_class,
       f.fleet_total, f.fleet_on_orbit, f.fleet_active,
       (SELECT p.canonical_name
          FROM operator_relationship orl JOIN operator p ON p.operator_id = orl.parent_id
          WHERE orl.child_id = o.operator_id
            AND orl.valid_from <= current_date
            AND (orl.valid_to IS NULL OR orl.valid_to > current_date)
          ORDER BY orl.valid_from DESC LIMIT 1) AS parent_name
FROM operator o
LEFT JOIN LATERAL (
    SELECT count(*) AS fleet_total,
           count(*) FILTER (
               WHERE COALESCE(ls.canonical_status, 'UNKNOWN') <> 'DECAYED') AS fleet_on_orbit,
           count(*) FILTER (WHERE ls.canonical_status = 'ACTIVE') AS fleet_active
    FROM (SELECT DISTINCT satellite_id FROM satellite_operator
          WHERE operator_id = o.operator_id AND role = 'owner' AND valid_to IS NULL) ow
    LEFT JOIN mv_latest_satellite_status ls ON ls.satellite_id = ow.satellite_id
) f ON true
WHERE o.operator_id = %s
"""


def operator_title(row: dict, site_name: str) -> str:
    """'NAME · Satellite operator · Site'. web/src/seo.ts operatorTitle writes the same string."""
    return f"{row['canonical_name']} · Satellite operator · {site_name}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def operator_description(row: dict) -> str:
    name = row["canonical_name"]
    facts = [row.get("country"), row.get("operator_class")]
    facts = [f for f in facts if f]
    subject = name + (f" ({', '.join(facts)})" if facts else "")
    total = row.get("fleet_total") or 0
    if total:
        first = (f"{subject} owns {_count(total, 'cataloged object', 'cataloged objects')}: "
                 f"{row.get('fleet_active') or 0:,} active and "
                 f"{row.get('fleet_on_orbit') or 0:,} still in orbit.")
    else:
        first = f"{subject} owns no cataloged object today."
    sentences = [first]
    if row.get("parent_name"):
        sentences.append(f"Part of {row['parent_name']}.")
    sentences.append("Fleet by status and orbital regime, ownership hierarchy and acquisition "
                     "history, resolved from SATCAT, GCAT and Space-Track.")
    return " ".join(sentences)


def operator_head(row: dict, origin: str, site_name: str) -> EntityHead:
    title = operator_title(row, site_name)
    description = operator_description(row)
    path = f"/operators/{row['operator_id']}"
    url = origin + path
    org: dict[str, Any] = {"@type": "Organization", "@id": f"{url}#organization",
                           "name": row["canonical_name"]}
    if row.get("parent_name"):
        org["parentOrganization"] = {"@type": "Organization", "name": row["parent_name"]}
    ld = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": url,
        "url": url,
        "name": title,
        "description": description,
        "isPartOf": {"@id": f"{origin}/#website"},
        "about": org,
    }
    return EntityHead(title, description, path, ld)


# ---- lookup ---------------------------------------------------------------------------------

# route pattern -> (param, SQL, head builder)
_ENTITY_ROUTES: dict[str, tuple[str, str, Callable[[dict, str, str], EntityHead]]] = {
    "/resolver/:satelliteId?": ("satelliteId", _SATELLITE_SQL, satellite_head),
    "/operators/:operatorId?": ("operatorId", _OPERATOR_SQL, operator_head),
}

_lock = threading.Lock()
_cached: OrderedDict[tuple[str, int], tuple[float, EntityHead | _NotFound]] = OrderedDict()


def clear_cache() -> None:
    with _lock:
        _cached.clear()


def _connect() -> psycopg.Connection:
    conn = get_conn()
    conn.row_factory = dict_row
    conn.read_only = True
    return conn


def lookup(pattern: str, params: dict[str, str], origin: str, site_name: str,
           connect: Callable[[], psycopg.Connection] | None = None
           ) -> EntityHead | _NotFound | None:
    """The head for an entity route's id: an EntityHead, NOT_FOUND, or None for "not an entity
    route, no id, or the database could not answer" (the generic route head applies)."""
    spec = _ENTITY_ROUTES.get(pattern)
    if spec is None:
        return None
    param, sql, build = spec
    raw = params.get(param)
    if raw is None:
        return None
    # what the API's int path parameter accepts, less signs and spaces; ids are BIGINT
    if not (raw.isascii() and raw.isdigit()) or len(raw) > 18:
        return NOT_FOUND
    key = (pattern, int(raw))
    now = time.monotonic()
    use_cache = cache.is_enabled()
    if use_cache:
        with _lock:
            hit = _cached.get(key)
            if hit is not None and hit[0] > now:
                _cached.move_to_end(key)
                return hit[1]
    try:
        conn = (connect or _connect)()
        try:
            with conn.cursor() as cur:
                cur.execute(sql, (key[1],))
                row = cur.fetchone()
        finally:
            conn.close()
    except (psycopg.Error, OSError) as exc:
        # one line, not a traceback: during an outage every deep link would log one
        log.warning("entity head lookup failed for %s %s (%s); serving the route head",
                    *key, exc)
        return None
    result = NOT_FOUND if row is None else build(row, origin, site_name)
    if use_cache:
        with _lock:
            _cached[key] = (now + TTL_S, result)
            _cached.move_to_end(key)
            while len(_cached) > MAX_ENTRIES:
                _cached.popitem(last=False)
    return result


def jsonld_script(data: dict) -> str:
    """A <script type="application/ld+json"> whose content cannot end the element early."""
    body = (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return f'<script type="application/ld+json" data-entity>{body}</script>'
