"""Per-entity document heads for the deep links worth sharing and indexing.

api/seo.py gives every path its route's generic head: /resolver/25544 and /resolver/1 both read
"Resolver · Orbital Economy Terminal" to a crawler or a share card. For the two entity routes
that carry most of the catalog, a satellite's Resolver card and an operator's page, this module
reads the entity and writes a head of its own: a title with the name (and NORAD id), a
description assembled from real fields (identifiers, type, launch date, owner, other names, status,
a predicted reentry, and the attributes the catalogs disagree on), a canonical URL, a small JSON-LD
block and the share card drawn from the same row (api/share_card.py).

Cost: one statement per lookup, by primary key, on its own short read-only connection (connect
and statement both time-limited; a timeout is a database error, below), and
the result (a miss included) is kept for ``TTL_S`` in a bounded in-process cache, so a crawler
walking the sitemap costs one read per entity per quarter hour. The data only moves when the
nightly rebuilds the graph.

Safety: every value goes through the same HTML escaping as the route heads, and the JSON-LD is
serialised with <, > and & escaped so no value can close its script element. An id that is not
a plain number, or names nothing, is ``NOT_FOUND``: the page is served with the not-found head,
a noindex and a 404, as an unknown path is. A satellite id the nightly merged into another is
``Moved``: a 301 to the survivor's card, so an indexed URL keeps its standing. A database
error is not a miss: the route's generic head is served with a 200, as before this module
existed.

One page route without an id also gets a head of its own through the same lookup: /starlink,
whose title, description, JSON-LD and prerendered body carry the live counts from the
/api/starlink warm cache (api/starlink_head.py; no per-request read, and the route head on any
database error or before the cache is warm).

Bus pages (/buses/:slug) keep their generic head: a cohort's numbers come from whole-catalog
benchmark views and a retired slug can alias or archive (api/routers/buses.py), which is not one
indexed read.
"""

from __future__ import annotations

import datetime as dt
import logging
import threading
import time
from collections import OrderedDict
from collections.abc import Callable
from typing import Any

import psycopg
from psycopg.rows import dict_row

from api import cache, share_card, starlink_head
from api.operator_names import display_name
from api.place import HOST_JOIN, PLACE_JOIN, landing, place
from api.routers.satellites import (
    JOINT_NOTE,
    PREDICTION_JOIN,
    _comparable_claims,
    _conflict_attributes,
    decay_precision,
    gcat_phase,
    other_names,
    owner_note,
)
from api.seo import NOT_FOUND, EntityHead, Moved, _NotFound, jsonld_script
from common.db import get_conn
from identity.decay_claims import GCAT_DECAY_KEYS_SQL
from identity.normalize import dates_disagree, released_from_iss

log = logging.getLogger(__name__)

TTL_S = 900.0
MAX_ENTRIES = 4096


# The result types live in api/seo.py, which renders them without importing the database layer;
# re-exported here because every caller of lookup() compares against them.
__all__ = ["NOT_FOUND", "EntityHead", "Moved", "jsonld_script", "lookup"]

# ---- satellite ------------------------------------------------------------------------------

# Everything the head needs in one statement: the resolved fields, the predicted reentry, the
# current owner, the latest status (the Resolver card's own ordering), and what the conflict badge
# is computed from (each source's current claim per attribute, the GCAT keys that ended in a
# decay, the status map).
_SATELLITE_SQL = f"""
SELECT s.satellite_id, s.norad_id, s.cospar_id, s.canonical_name, s.object_type,
       s.launch_date, s.decay_date, pr.predicted_date, pr.msg_epoch, op.operator_class,
       sc.orbit_center, sc.orbit_type, host.canonical_name AS docked_to,
       op.operator_id, op.operator_name,
       (SELECT coalesce(array_agg(o.canonical_name ORDER BY o.canonical_name), '{{}}')
          FROM satellite_operator so JOIN operator o ON o.operator_id = so.operator_id
          WHERE so.satellite_id = s.satellite_id AND so.role = 'partner'
            AND so.valid_to IS NULL) AS partners,
       el.perigee_km, el.apogee_km, el.epoch AS elements_epoch,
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
FROM satellite s {PREDICTION_JOIN} {PLACE_JOIN} {HOST_JOIN}
LEFT JOIN LATERAL (
    SELECT so.operator_id, o.canonical_name AS operator_name, o.operator_class
    FROM satellite_operator so JOIN operator o ON o.operator_id = so.operator_id
    WHERE so.satellite_id = s.satellite_id AND so.role = 'owner' AND so.valid_to IS NULL
    ORDER BY so.valid_from DESC LIMIT 1
) op ON true
LEFT JOIN mv_latest_gp_element el ON el.norad_id = s.norad_id
WHERE s.satellite_id = %s
"""

# A satellite id that names nothing may have been merged into another by the nightly
# (identity/merge.py logs the merge, then deletes the shell). Its page was a 200, maybe indexed
# and in the sitemap, so it redirects to the survivor rather than going 404. Follows a chain of
# merges (a survivor merged again later) to the last survivor that still exists. merge_log also
# records links, with surviving_id = merged_id; those are not merges. Runs only on a miss.
_MERGED_SQL = """
WITH RECURSIVE chain(id, depth) AS (
    SELECT * FROM (
        SELECT surviving_id, 1 FROM merge_log
        WHERE merged_id = %s AND surviving_id <> merged_id
        ORDER BY merged_at DESC, merge_id DESC LIMIT 1) first
    UNION ALL
    SELECT nxt.surviving_id, c.depth + 1
    FROM chain c CROSS JOIN LATERAL (
        SELECT surviving_id FROM merge_log
        WHERE merged_id = c.id AND surviving_id <> merged_id
        ORDER BY merged_at DESC, merge_id DESC LIMIT 1) nxt
    WHERE c.depth < 8
)
SELECT c.id AS satellite_id FROM chain c JOIN satellite s ON s.satellite_id = c.id
ORDER BY c.depth DESC LIMIT 1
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


# SATCAT's owner codes that name nobody
_NO_OWNER = ("To Be Determined", "Unknown")


def _owner(row: dict, owned_by: str = "owned by ", short: bool = False) -> str | None:
    """An owner without a class is one of SATCAT's owner codes, for a country or for nobody: the
    United States does not own the James Webb Space Telescope, SATCAT files it under them."""
    if not row.get("operator_name"):
        return None
    name = display_name(row["operator_name"])
    if row.get("operator_class"):
        partners = [display_name(p) for p in row.get("partners") or []]
        note = owner_note(row.get("claims") or [], bool(partners))
        if short and note == JOINT_NOTE:  # a share card's line holds the names or this
            note = None
        return (f"{owned_by}{name}" + (f" with {_join(partners)}" if partners else "")
                + (f" ({note})" if note else ""))
    return None if name in _NO_OWNER else f"cataloged under {name}"


# What became of an object that is no longer in orbit, by GCAT's status for it (its "phases"
# page). SATCAT's D and our DECAYED stand for all of it: a satellite that burned up, a capsule
# that landed, a rover on Mars.
_BROKE_UP = "broke up in orbit"
_ENDINGS = {**dict.fromkeys(("R", "D", "S", "AS", "AR", "AR IN"), "reentered"),
            **dict.fromkeys(("L", "AL", "AL IN"), "landed"),
            **dict.fromkeys(("C", "E"), _BROKE_UP)}


def _how_it_ended(row: dict) -> str | None:
    """What became of a satellite that is no longer in orbit: on another body SATCAT says which,
    and otherwise GCAT's status tells."""
    elsewhere = landing(row.get("orbit_center"), row.get("orbit_type"))
    if elsewhere:
        return elsewhere
    gcat = {c["attribute"]: c["value"] for c in row.get("claims") or [] if c["source"] == "gcat"}
    how = _ENDINGS.get(gcat_phase(gcat.get("status") or ""))
    # GCAT dates the breakup itself, and what was left can have come down years later
    if how == _BROKE_UP and dates_disagree([row.get("decay_date"), gcat.get("decay_date")]):
        return None
    return how


def _ending(row: dict) -> str:
    """How a satellite's time in orbit ended, no more exactly than a catalog gives the date."""
    how, day = _how_it_ended(row), row.get("decay_date")
    if day is None:
        return f"It {how or 'is no longer in orbit'}."
    known = decay_precision(day, row.get("claims") or [])
    when = {"day": f"{day:%Y-%m-%d}", "month": f"{day:%B %Y}", "year": f"{day:%Y}"}[known]
    if how is None:
        return f"It is no longer in orbit ({when} in the catalogs)."
    return f"It {how} {'on' if known == 'day' else 'in'} {when}."


def _prediction(row: dict) -> str | None:
    """web/src/views/Resolver.tsx reentryPrediction writes the same sentence on the card."""
    day, issued = row.get("predicted_date"), row.get("msg_epoch")
    if day is None:
        return None
    issued = issued and issued.astimezone(dt.UTC)
    age = f" (prediction issued {issued:%B} {issued.day})" if issued else ""
    return f"Space-Track predicts reentry on {day:%B} {day.day}, {day.year}{age}."


# Result snippets show roughly the first 160 characters. The entity's own facts come first and
# are never cut; the page's boilerplate follows only as far as it fits, in a short form if the
# long one does not.
DESCRIPTION_BUDGET = 160
_SHORT_TAIL = "From SATCAT, GCAT and Space-Track."


def _with_tail(facts: str, tail: str) -> str:
    for t in (tail, _SHORT_TAIL):
        if len(facts) + 1 + len(t) <= DESCRIPTION_BUDGET:
            return f"{facts} {t}"
    return facts


def satellite_description(row: dict, conflicts: list[str], names: list[str]) -> str:
    ids = [f"NORAD {row['norad_id']}" if row.get("norad_id") is not None else None,
           f"COSPAR {row['cospar_id']}" if row.get("cospar_id") else None]
    ids = [i for i in ids if i]
    subject = row["canonical_name"] + (f" ({', '.join(ids)})" if ids else "")
    kind = _TYPE_WORDS.get(row.get("object_type") or "", "object")
    if released_from_iss(row.get("cospar_id")):  # its launch date is the station's
        since = "released from the International Space Station"
    else:
        since = f"launched on {row['launch_date']:%Y-%m-%d}" if row.get("launch_date") else None
    clauses = [since, _owner(row)]
    clauses = [c for c in clauses if c]
    article = "an" if kind[0] in "aeiou" else "a"
    first = f"{subject} is {article} {kind}" + (f" {_join(clauses)}" if clauses else "") + "."
    sentences = [first]
    if names:
        sentences.append(f"Also cataloged as {_join(names)}.")
        conflicts = [a for a in conflicts if a != "name"]
    status = (row.get("canonical_status") or "").upper()
    if status == "DECAYED":
        sentences.append(_ending(row))
    else:
        if status and status != "UNKNOWN":
            sentences.append(f"Status: {status.lower()}.")
        sentences.append(_prediction(row))
        where = place(row.get("orbit_center"), row.get("orbit_type"))
        if row.get("docked_to"):
            where = f"is docked to {row['docked_to']}"
        if where:
            sentences.append(f"According to SATCAT, it {where}.")
    if conflicts:
        words = [_ATTR_WORDS.get(a, a.replace("_", " ")) for a in conflicts]
        sentences.append(f"The catalogs disagree on its {_join(words)}.")
    return _with_tail(" ".join(filter(None, sentences)),
                      "Identifier crosswalk, ownership history and every source's claims, "
                      "resolved from SATCAT, GCAT and Space-Track.")


def satellite_head(row: dict, origin: str, site_name: str) -> EntityHead:
    status_map = {(s, v): c for s, v, c in row.get("status_map") or []}
    claims = row.get("claims") or []
    conflicts = _conflict_attributes(
        _comparable_claims(claims, set(row.get("gcat_decay_keys") or [])), status_map)
    names = other_names(row["canonical_name"], claims)
    title = satellite_title(row, site_name)
    description = satellite_description(row, conflicts, names)
    path = f"/resolver/{row['satellite_id']}"
    url = origin + path
    identifiers = [{"@type": "PropertyValue", "propertyID": "NORAD", "value": str(row["norad_id"])}
                   ] if row.get("norad_id") is not None else []
    if row.get("cospar_id"):
        identifiers.append({"@type": "PropertyValue", "propertyID": "COSPAR",
                            "value": row["cospar_id"]})
    about: dict[str, Any] = {"@type": "Thing", "@id": f"{url}#object",
                             "name": row["canonical_name"]}
    if names:
        about["alternateName"] = names[0] if len(names) == 1 else names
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
    if row.get("operator_class") and row.get("operator_name"):
        ld["mentions"] = {"@type": "Organization", "name": display_name(row["operator_name"]),
                          "url": f"{origin}/operators/{row['operator_id']}"}
    card = share_card.satellite_card(
        row, conflicts, owner=_owner(row, owned_by="", short=True), how=_how_it_ended(row),
        known=decay_precision(row.get("decay_date"), claims),
        where=place(row.get("orbit_center"), row.get("orbit_type")))
    return EntityHead(title, description, path, ld, card=card)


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


def _is_owner_code(row: dict) -> bool:
    """An operator without a class is no organisation: it is one of SATCAT's owner codes for a
    country, or a placeholder such as "To Be Determined", and holds the objects that could not be
    matched to an operator."""
    return row.get("operator_class") is None


def operator_title(row: dict, site_name: str) -> str:
    """'NAME · Satellite operator · Site', and 'NAME · Site' for an owner code. web/src/seo.ts
    operatorTitle writes the same string."""
    name = display_name(row["canonical_name"])
    if _is_owner_code(row):
        return f"{name} · {site_name}"
    return f"{name} · Satellite operator · {site_name}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def operator_description(row: dict) -> str:
    name = display_name(row["canonical_name"])
    total = row.get("fleet_total") or 0
    state = (f"{row.get('fleet_active') or 0:,} active and "
             f"{row.get('fleet_on_orbit') or 0:,} still in orbit.")
    objects = _count(total, "cataloged object", "cataloged objects")
    if _is_owner_code(row):
        code = f"the SATCAT owner code {name}"
        return (f"{objects} could be matched only to {code}, not to an operator: {state}"
                if total else f"No cataloged object is matched only to {code} today.")
    facts = [f for f in (row.get("country"), row["operator_class"]) if f]
    subject = f"{name} ({', '.join(facts)})"
    sentences = [f"{subject} owns {objects}: {state}" if total
                 else f"{subject} owns no cataloged object today."]
    if row.get("parent_name"):
        sentences.append(f"Part of {display_name(row['parent_name'])}.")
    return _with_tail(" ".join(sentences),
                      "Fleet by status and orbital regime, ownership hierarchy and acquisition "
                      "history, resolved from SATCAT, GCAT and Space-Track.")


def operator_head(row: dict, origin: str, site_name: str) -> EntityHead:
    title = operator_title(row, site_name)
    description = operator_description(row)
    path = f"/operators/{row['operator_id']}"
    url = origin + path
    ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": url,
        "url": url,
        "name": title,
        "description": description,
        "isPartOf": {"@id": f"{origin}/#website"},
    }
    if not _is_owner_code(row):
        catalog_name = row["canonical_name"]
        name = display_name(catalog_name)
        org: dict[str, Any] = {"@type": "Organization", "@id": f"{url}#organization", "name": name}
        if name != catalog_name:
            org["alternateName"] = catalog_name
        if row.get("parent_name"):
            org["parentOrganization"] = {"@type": "Organization",
                                         "name": display_name(row["parent_name"])}
        ld["about"] = org
    return EntityHead(title, description, path, ld, card=share_card.operator_card(row))


# ---- lookup ---------------------------------------------------------------------------------

# route pattern -> (param, SQL, head builder, merged-id SQL and path prefix, or None)
_ENTITY_ROUTES: dict[
    str, tuple[str, str, Callable[[dict, str, str], EntityHead], tuple[str, str] | None]
] = {
    "/resolver/:satelliteId?": ("satelliteId", _SATELLITE_SQL, satellite_head,
                                (_MERGED_SQL, "/resolver/")),
    "/operators/:operatorId?": ("operatorId", _OPERATOR_SQL, operator_head, None),
}

# route pattern -> page head provider: a route with no id whose head carries live numbers
# (origin, site name, connect) -> EntityHead, or None for the route's generic head. The provider
# owns its caching (the /starlink head reads the /api/starlink warm cache).
_PAGE_ROUTES: dict[
    str, Callable[[str, str, Callable[[], psycopg.Connection]], EntityHead | None]
] = {
    starlink_head.PATH: starlink_head.page_head,
}

Result = EntityHead | Moved | _NotFound

_lock = threading.Lock()
_cached: OrderedDict[tuple[str, int], tuple[float, Result]] = OrderedDict()


def clear_cache() -> None:
    with _lock:
        _cached.clear()


# A head is not worth holding a page for: a connect that stalls (a paused container, a network
# hiccup) or a statement that runs long gives up and the generic route head is served, so a
# crawler walking the sitemap during a slow spell cannot pin the shared threadpool.
CONNECT_TIMEOUT_S = 2
STATEMENT_TIMEOUT_MS = 1500


def _connect() -> psycopg.Connection:
    conn = get_conn(connect_timeout=CONNECT_TIMEOUT_S,
                    options=f"-c statement_timeout={STATEMENT_TIMEOUT_MS}")
    conn.row_factory = dict_row
    conn.read_only = True
    return conn


def lookup(pattern: str, params: dict[str, str], origin: str, site_name: str,
           connect: Callable[[], psycopg.Connection] | None = None
           ) -> Result | None:
    """The head for an entity route's id: an EntityHead, Moved (a satellite merged into
    another; the caller redirects), NOT_FOUND, or None for "not an entity route, no id, or the
    database could not answer" (the generic route head applies). A page route with live
    numbers (/starlink) gets its provider's head, or None."""
    page = _PAGE_ROUTES.get(pattern)
    if page is not None:
        return page(origin, site_name, connect or _connect)
    spec = _ENTITY_ROUTES.get(pattern)
    if spec is None:
        return None
    param, sql, build, merged = spec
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
                survivor = None
                if row is None and merged is not None:
                    cur.execute(merged[0], (key[1],))
                    survivor = cur.fetchone()
        finally:
            conn.close()
    except (psycopg.Error, OSError) as exc:
        # one line, not a traceback: during an outage every deep link would log one
        log.warning("entity head lookup failed for %s %s (%s); serving the route head",
                    *key, exc)
        return None
    result: Result
    if row is not None:
        result = build(row, origin, site_name)
    elif survivor is not None:
        result = Moved(f"{merged[1]}{_first(survivor)}")
    else:
        result = NOT_FOUND
    if use_cache:
        with _lock:
            _cached[key] = (now + TTL_S, result)
            _cached.move_to_end(key)
            while len(_cached) > MAX_ENTRIES:
                _cached.popitem(last=False)
    return result


def _first(row):
    # dict rows from _connect, tuples from a plain connection
    return next(iter(row.values())) if isinstance(row, dict) else row[0]
