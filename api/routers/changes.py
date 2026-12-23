"""GET /api/changes -- what last night's catalog reads changed on the site.

The graph is rebuilt after every catalog read, and nothing on the site said so. The claim table
(docs/specs/assertion-model.md) records which values a catalog started and stopped giving, so the
newest read can be told as news: objects no catalog listed before, names and statuses that
changed, and objects no longer in orbit (the key ``reentered``, which also takes a landing on the
Moon and a breakup in orbit).

A row is there for something the site itself shows differently: the name, the status or the decay
date it shows now came with a claim that opened that night, and it showed something else before.
A name that changed only in case or punctuation is no change (SATCAT's STARLINK-38435 is GCAT's
Starlink 38435), nor is a second catalog confirming a reentry. For a status the resolver's own
record is read (satellite_status_history), because a new code need not change what the site shows:
SATCAT has two codes for active, and GCAT's word that an object came down goes before either.

* **The night.** Each feed is read about once a day, in one of two slots twelve hours apart, so a
  night is the newest read of SATCAT or GCAT and the newest read of every other feed within NIGHT
  of it. A feed last read on another night is left out, and ``feeds`` says so. ``since`` is the
  read each feed is compared with, known when a value was replaced: after an outage that is not
  the evening before.
* **Bulk.** A read that opened more than BULK_CLAIMS claims was a reload or a change of format, not
  a night's news, and is left out as well. An ordinary evening opens 9 to 200
  (docs/specs/assertion-model.md, on the table's growth).
* **Not told:** a value a catalog stopped giving without giving another. The claim that ended
  says no more than that.

One statement, so a build that commits meanwhile is read whole or not at all. On 728,000 planted
claims, as many as in production, a night of 450 costs 40 to 75 ms of processor time and the night
after a bulk reload 90, against 1.5 s when the tables are joined plainly. The reload itself costs
170, and a night just under BULK_CLAIMS in both catalogs 280, on the cache's own thread like every
refresh (api/cache.py).
"""

from __future__ import annotations

import datetime as dt
from collections import Counter
from collections.abc import Sequence

import psycopg
from fastapi import APIRouter, Depends
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from api import cache
from api.deps import optional_db
from api.routers.satellites import decay_precision

router = APIRouter(tags=["changes"])

# UCS is a frozen seed, never read again, so it has no news.
FEEDS = ("satcat", "gcat", "spacetrack_decay")
CATALOGS = ("satcat", "gcat")
# Longer than the twelve hours between the two slots, shorter than the day between two reads.
NIGHT = dt.timedelta(hours=18)
BULK_CLAIMS = 3000
LISTED = 10  # rows per group; the totals count them all

# night:   its newest read, and from when on a read belongs to it.
# feed:    each feed's newest read, and the last one that is no news any more (``told``): the one that
#          an earlier night has told, or else the one before the newest, or the newest itself when that
#          belongs to another night. ``since`` is the day of the one an earlier night has told.
# opened:  the claims the reads after that opened. The table has no index on its runs, but a claim
#          gets its number when it is recorded, so a read's claims all come after the feed's earlier
#          ones: starting there reads a few thousand rows of the primary key instead of the table.
# read:    how many each feed opened, from when on, and why it is left out, if it is.
# touched: the satellites a feed that counts gave a name, a status or a decay date, by v_claim.
# key:     the catalog keys of those satellites. Space-Track numbers objects as SATCAT does.
# said:    what the catalogs say, and said before, about them. 'new' opened that night, 'held' stood
#          until then, 'past' had ended already. What a bulk read opened is none of the three, nor is
#          what opened and ended between two of the reads that are told together.
# told:    the same as one list per satellite, whether a catalog gave it a new code, and whether GCAT's
#          until then said that it came down.
# shown:   for a satellite with a new code, the status the site shows, unless a bulk read gave it.
# before:  and the one it showed before, which is the newest that none of that night's reads gave.
# down:    unless that was GCAT's word that it came down, which goes before SATCAT's. When GCAT takes
#          that back, the resolver writes SATCAT's status with the time of SATCAT's last read, so it
#          can look older than it is. A word the resolver had set aside has no row here.
# The two OFFSET 0 keep the planner on the indexes, one probe per claim or key. Joined plainly it
# hashes the claim and identifier tables whole, which took seconds.
_CHANGES_SQL = """
WITH night AS (
    SELECT max(observed_at) AS at,
           CASE WHEN %(kept)s::jsonb IS NULL THEN max(observed_at) - %(night)s
                ELSE date_trunc('day', max(observed_at), 'UTC') END AS begins
    FROM claim_progress WHERE source = ANY(%(by)s)
),
feed AS MATERIALIZED (
    SELECT p.source, p.last_run, p.observed_at, t.as_of AS since,
           COALESCE(t.run, p.last_run -
               (p.observed_at BETWEEN night.begins AND night.at + %(night)s)::int) AS told
    FROM claim_progress p CROSS JOIN night
    LEFT JOIN LATERAL (
        SELECT run, as_of
        FROM jsonb_to_recordset(%(kept)s) AS t(night date, source text, run bigint, as_of date)
        WHERE t.source = p.source AND t.night < (night.at AT TIME ZONE 'UTC')::date
        ORDER BY t.night DESC LIMIT 1
    ) t ON true
    WHERE p.source = ANY(%(feeds)s)
),
opened AS MATERIALIZED (
    SELECT c.claim_id, c.source, c.attribute, c.observed_from
    FROM claim c
    JOIN feed f ON f.source = c.source AND c.first_run > f.told
    WHERE c.claim_id > (
        SELECT min(COALESCE((SELECT claim_id FROM claim
                             WHERE source = f.source AND first_run <= f.told
                             ORDER BY claim_id DESC LIMIT 1), 0))
        FROM feed f WHERE f.last_run > f.told)
),
read AS MATERIALIZED (
    SELECT f.source, f.last_run, f.told, f.observed_at, f.since, count(o.claim_id) AS opened,
           LEAST(min(o.observed_from), f.observed_at) AS begins,
           CASE WHEN f.last_run <= f.told THEN 'other_night'
                WHEN count(o.claim_id) > %(bulk)s THEN 'bulk' END AS left_out
    FROM feed f
    LEFT JOIN opened o ON o.source = f.source
    GROUP BY f.source, f.last_run, f.told, f.observed_at, f.since
),
touched AS MATERIALIZED (
    SELECT DISTINCT v.satellite_id
    FROM read r
    JOIN opened o ON o.source = r.source AND o.attribute IN ('name', 'status', 'decay_date')
    CROSS JOIN LATERAL (
        SELECT satellite_id FROM v_claim WHERE claim_id = o.claim_id OFFSET 0
    ) v
    WHERE r.left_out IS NULL
),
key AS MATERIALIZED (
    SELECT satellite_id, id_value,
           unnest(CASE source WHEN 'satcat' THEN ARRAY['satcat', 'spacetrack_decay']
                              ELSE ARRAY[source] END) AS source
    FROM satellite_identifier
    WHERE satellite_id = ANY(ARRAY(SELECT satellite_id FROM touched)) AND valid_to IS NULL
      AND (source, id_type) IN (('satcat', 'norad'), ('gcat', 'gcat_id'))
),
said AS MATERIALIZED (
    SELECT k.satellite_id, c.source, c.source_key, c.attribute, c.closed_run, c.observed_to,
           CASE c.attribute WHEN 'status' THEN m.canonical_status ELSE c.value END AS value,
           CASE WHEN c.first_run > r.told THEN 'new'
                WHEN c.closed_run IS NULL OR c.closed_run > r.told THEN 'held'
                ELSE 'past' END AS stood
    FROM key k
    JOIN read r ON r.source = k.source
    CROSS JOIN LATERAL (
        SELECT source, source_key, attribute, value, first_run, closed_run, observed_to FROM claim
        WHERE source = k.source AND source_key = k.id_value
          AND attribute IN ('name', 'status', 'decay_date')
        OFFSET 0
    ) c
    LEFT JOIN status_mapping m
        ON c.attribute = 'status' AND m.source = c.source
       -- GCAT marks an uncertain phase with a trailing "?" (identity/resolve.py, _canonical)
       AND m.source_value = btrim(rtrim(c.value, '?'))
    WHERE c.first_run <= r.told OR (r.left_out IS NULL AND c.closed_run IS NULL)
),
told AS (
    SELECT satellite_id, bool_or(stood = 'new' AND attribute = 'status') AS new_code,
           bool_or(stood = 'held' AND attribute = 'status' AND source = 'gcat' AND value = 'DECAYED')
               AS was_down,
           -- the greater of two keys comes last and counts, as in the resolver
           jsonb_agg(jsonb_build_array(stood, attribute, source, value) ORDER BY source_key) AS said
    FROM said GROUP BY satellite_id
)
SELECT (SELECT (at AT TIME ZONE 'UTC')::date FROM night) AS as_of,
       (SELECT jsonb_agg(jsonb_build_object(
                   'source', r.source, 'run', r.last_run,
                   'as_of', (r.observed_at AT TIME ZONE 'UTC')::date,
                   'since', CASE WHEN r.left_out IS NULL THEN COALESCE(r.since, (
                       -- a claim is closed with the time of the read before the one that closed it
                       SELECT (max(d.observed_to) AT TIME ZONE 'UTC')::date FROM said d
                       WHERE d.closed_run = r.last_run)) END,
                   'opened', r.opened,
                   'left_out', r.left_out))
        FROM read r) AS feeds,
       (SELECT jsonb_agg(jsonb_build_object(
                   'satellite_id', s.satellite_id, 'name', s.canonical_name,
                   'cospar_id', s.cospar_id, 'object_type', s.object_type,
                   'launch_date', s.launch_date, 'decay_date', s.decay_date,
                   'status', shown.canonical_status,
                   'status_was', COALESCE(down.canonical_status, before.canonical_status),
                   'said', t.said))
        FROM told t
        JOIN satellite s ON s.satellite_id = t.satellite_id
        LEFT JOIN LATERAL (
            SELECT canonical_status, source FROM satellite_status_history
            WHERE satellite_id = t.satellite_id AND t.new_code
            ORDER BY observed_at DESC, source LIMIT 1
        ) shown ON shown.source NOT IN (SELECT source FROM read WHERE left_out = 'bulk')
        LEFT JOIN LATERAL (
            SELECT canonical_status FROM satellite_status_history h
            WHERE satellite_id = t.satellite_id AND t.new_code
              AND observed_at < ALL (SELECT begins FROM read
                                     WHERE source = h.source AND last_run > told)
            ORDER BY observed_at DESC, source LIMIT 1
        ) before ON true
        LEFT JOIN LATERAL (
            SELECT canonical_status FROM satellite_status_history
            WHERE satellite_id = t.satellite_id AND t.new_code AND t.was_down
              AND source = 'gcat' AND canonical_status = 'DECAYED'
            LIMIT 1
        ) down ON true
       ) AS satellites
"""


def _letters(name: str) -> str:
    return "".join(ch for ch in name.casefold() if ch.isalnum())


def _down(said: dict, stood: str) -> bool:
    """Whether a claim that stood so says the object came down. GCAT's date is the end of a phase,
    which need not be a reentry, so from GCAT only the status counts."""
    return any(
        (attribute == "decay_date" and source != "gcat")
        or (attribute == "status" and value == "DECAYED")
        for (when, attribute, source), value in said.items()
        if when == stood
    )


def told(s: dict) -> dict[str, dict]:
    """The groups one satellite belongs to, each with its row there."""
    said = {
        (stood, attribute, source): value for stood, attribute, source, value in s["said"]
    }
    head = {k: s[k] for k in ("satellite_id", "name", "cospar_id", "object_type")}
    out = {}
    # Space-Track can tell of the end of an object before a catalog lists it
    listed = any(stood != "new" and source in CATALOGS for stood, _, source in said)
    if not listed:
        out["cataloged"] = head | {"launched": s["launch_date"]}
    else:
        # GCAT's name is shown before SATCAT's (identity/precedence.yml)
        was = said.get(("held", "name", "gcat")) or said.get(("held", "name", "satcat"))
        shown = s["name"] in (said.get(("new", "name", c)) for c in ("gcat", "satcat"))
        if shown and was and _letters(was) != _letters(s["name"]):
            out["renamed"] = head | {"was": was}
        # an object without a status is shown as unknown
        status, before = s["status"], s["status_was"]
        if status not in (None, "DECAYED", before or "UNKNOWN") and s["decay_date"] is None:
            out["status"] = head | {"status": status, "was": before}
    known = listed and _down(said, "held")
    if s["decay_date"] is not None and not known and (_down(said, "new") or _down(said, "held")):
        dates = [{"attribute": attribute, "value": value}
                 for stood, attribute, _, value in s["said"] if stood != "past"]
        out["reentered"] = head | {
            "date": s["decay_date"],
            "decay_precision": decay_precision(dt.date.fromisoformat(s["decay_date"]), dates),
        }
    return out


def first_rows(rows: Sequence[dict], n: int | None = LISTED) -> list[dict]:
    """The rows to list. Payloads come first, then the newest launch, and every launch gets a row
    before any gets a second, so that one launch of thirty Starlinks does not fill the list."""
    turns, taken = [], Counter()
    # piece A before B, and Z before AA
    for r in sorted(rows, key=lambda r: (len(r["cospar_id"] or ""), r["cospar_id"] or "", r["name"])):
        launch = (r["object_type"] != "PAYLOAD", (r["cospar_id"] or "")[:8])
        turns.append((*launch, taken[launch], r))
        taken[launch] += 1
    turns.sort(key=lambda t: t[1], reverse=True)  # the sorts are stable
    turns.sort(key=lambda t: (t[0], t[2]))
    return [r for *_, r in turns[:n]]


def last_down(rows: Sequence[dict], n: int | None = LISTED) -> list[dict]:
    """The reentries to list. They go by their date, newest first, and payloads first here too."""
    rows = sorted(rows, key=lambda r: r["name"])
    rows.sort(key=lambda r: r["date"], reverse=True)
    rows.sort(key=lambda r: r["object_type"] != "PAYLOAD")
    return rows[:n]


def _group(rows: Sequence[dict], listed: list[dict]) -> dict:
    payloads = sum(r["object_type"] == "PAYLOAD" for r in rows)
    return {"total": len(rows), "payloads": payloads, "rows": listed}


def build_changes(
    db: psycopg.Connection, kept: list[dict] | None = None, listed: int | None = LISTED
) -> dict:
    """The newest night. ``listed`` is how many rows of a group come along, None for all of them.

    ``kept`` is given for the nights that are kept (api/nights.py): the ``feeds`` of the last ones,
    each with the day of its ``night``. Then a night is the UTC day of the newest read of any feed,
    and has all that came after the reads that the one before it had told. A feed that none has told
    counts from that day on."""
    with db.cursor(row_factory=dict_row) as cur:
        cur.execute(_CHANGES_SQL, {
            "feeds": list(FEEDS), "by": list(CATALOGS if kept is None else FEEDS), "night": NIGHT,
            "bulk": BULK_CLAIMS, "kept": None if kept is None else Jsonb(kept)})
        found = cur.fetchone()

    groups: dict[str, list[dict]] = {k: [] for k in ("cataloged", "renamed", "status", "reentered")}
    for satellite in found["satellites"] or []:
        for group, row in told(satellite).items():
            groups[group].append(row)
    return {
        "as_of": found["as_of"].isoformat() if found["as_of"] else None,
        "feeds": sorted(found["feeds"] or [], key=lambda f: FEEDS.index(f["source"])),
        **{
            group: _group(rows, (last_down if group == "reentered" else first_rows)(rows, listed))
            for group, rows in groups.items()
        },
    }


_cache = cache.register("changes", build_changes)


@router.get("/changes")
def changes(db=Depends(optional_db)):
    """What last night's catalog reads changed: new objects, names, statuses and reentries."""
    return _cache.get(db)
