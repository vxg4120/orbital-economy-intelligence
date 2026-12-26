"""Satellite search and the deep identity card (the Resolver view's data).

Search dispatches on the shape of ``q``: a bare number is an exact NORAD lookup, a COSPAR-shaped
token is an exact designator lookup, anything else is looked for in every current name of every
satellite (_NAME_SEARCH_SQL). The detail endpoint assembles the full provenance picture for one
satellite: the identifier crosswalk, SCD2 ownership timeline, status history, latest per-source
assertions with the set of conflicting attributes flagged, the latest orbit line, and the
merge-audit footnote.

Resolved-status/current-operator semantics follow the deterministic ordering used across the
codebase (latest status by observed_at; current owner = role='owner', valid_to IS NULL).
"""

import re

from fastapi import APIRouter, Depends, HTTPException, Query
from fastapi.responses import RedirectResponse

from api.deps import get_db
from api.operator_names import ORG_JOIN, company_names, display_name
from api.place import DOCKED_SQL, HOST_JOIN, PLACE_JOIN, landing, place
from identity.decay_claims import GCAT_DECAY_KEYS_SQL, tracked_after
from identity.normalize import (
    canonical_object_type,
    date_precision,
    dates_disagree,
    gcat_org_name,
    gcat_owner_codes,
    norm_name,
    parse_date_loose,
    plain_name,
)


def gcat_phase(value: str) -> str:
    """GCAT's status code without its mark of doubt: "R?" is R, probably, and the resolver reads
    it as R (identity/resolve.py, _canonical). SATCAT's own "?" is a code and stays."""
    return value.rstrip("?").strip()


JOINT_NOTE = "as GCAT lists them"


def owner_note(claims: list[dict], partners: bool) -> str | None:
    """What to say beside an owner that GCAT names. It marks one it is unsure of with a "?"
    ("NROC?"), which is no part of the code (identity/normalize.py, gcat_owner_codes), and it is
    the only catalog that lists the partners of a joint satellite."""
    said = next((c["value"] for c in claims
                 if c["source"] == "gcat" and c["attribute"] == "owner"), None) or ""
    if partners:
        return "one of them uncertain in GCAT" if "?" in said else JOINT_NOTE
    return "uncertain in GCAT" if "?" in said else None


# The catalogs' own words for their type codes. GCAT's says more behind the first letter
# (identity/normalize.py, _OBJECT_TYPE_BY_CLASS).
_SATCAT_TYPES = {"PAY": "payload", "R/B": "rocket body", "DEB": "debris", "UNK": "unknown"}
_GCAT_TYPES = {
    "P": "payload", "S": "suborbital payload", "R": "rocket stage", "C": "component",
    "D": "debris", "X": "deleted entry", "Z": "spurious entry",
}


def claim_meaning(claim: dict, status_notes: dict, names: dict) -> str | None:
    """What the code in a claim stands for, None where the value is no code or says it already. A
    visitor read "O", "+", "P" and "SPXS" under "what each catalog says" and learned nothing.

    ``status_notes`` holds each status code's description from the catalog's documentation
    (identity/status_map.yml), which starts with its short name, and ``names`` the organisation
    behind (catalog, code)."""
    attr, source, value = claim["attribute"], claim["source"], str(claim["value"] or "").strip()
    said = None
    if attr == "status" and source in ("gcat", "satcat"):
        code = gcat_phase(value) if source == "gcat" else value
        note = status_notes.get((source, value)) or status_notes.get((source, code)) or ""
        said = re.sub(r"\s*\([^)]*\)$", "", re.split(r"[:.]", note, maxsplit=1)[0]).lower()
    elif attr == "object_type":
        said = _GCAT_TYPES.get(value[:1]) if source == "gcat" else _SATCAT_TYPES.get(value)
    elif attr in ("owner", "manufacturer"):
        codes = gcat_owner_codes(value) if source == "gcat" else [value]
        found = [names.get((source, code)) for code in codes]
        said = " with ".join(found) if all(found) else None
    elif attr == "bus" and value == "Unk":  # the only code among GCAT's names of buses
        said = "unknown"
    if not said or said.casefold() == value.casefold():
        return None
    # GCAT's mark of doubt; SATCAT's "?" is the code for unknown
    return f"{said}, uncertain" if source == "gcat" and "?" in value else said


def credited(org: dict) -> str:
    """The operator that a code for an owner or maker leads to, and before it the organisation the
    code stands for where that is another one. GCAT's PAN is PanAmSat, whose satellites this site
    counts under Intelsat, and the page explained the code as "Intelsat"."""
    operator = display_name(org["canonical_name"])
    theirs, *own = (norm_name(plain_name(org[key] or "")).replace(" ", "")
                    for key in ("canonical_name", "short_name", "name", "e_name"))
    own = [name for name in own if name]
    # one name within the other is one company: "Intelsat Ltd" is Intelsat
    if not own or any(name in theirs or theirs in name for name in own):
        return operator
    return f"{display_name(gcat_org_name(org))} (counted under {operator})"


def maker_unit(names: list[str], group: str | None) -> str | None:
    """The company that built a satellite, by the first of its ``names``, where the bus pages count
    it under another one: they credit today's corporate group, so a Lockheed satellite of 1965 read
    "Built by Lockheed Martin", a company of 1995. None where that says nothing new: a plant that
    has the group's name in front in one of its own, or the earlier name in "ISS Reshetnev (NPO
    PM)"."""
    if not names or not group:
        return None
    groups = [norm_name(name) for name in (group, *re.findall(r"\(([^()]+)\)", group))]
    if any(f"{norm_name(name)} ".startswith(f"{of} ") for name in names for of in groups):
        return None
    return names[0]


def _organisations(cur, claims: list[dict], maker: dict) -> dict:
    """The organisations behind the owner and maker codes in the claims, by (catalog, code). Each
    catalog's codes are looked up among its own: HCI is Hughes to GCAT and nobody to SATCAT. Most
    companies that build satellites own none, so they are no operator here, and are named by GCAT's
    list or, before that, by ``maker``, the name this page has for the one that built it."""
    codes = [code for c in claims if c["attribute"] in ("owner", "manufacturer")
             for code in (gcat_owner_codes(c["value"]) if c["source"] == "gcat" else [c["value"]])]
    if not codes:
        return {}
    cur.execute(
        "SELECT c.code, org.* FROM unnest(%s::text[]) AS c (code) "
        f"{ORG_JOIN.format(code='c.code')} "
        "WHERE coalesce(org.short_name, org.name, org.e_name, '') <> ''",
        (codes,),
    )
    listed = {("gcat", r["code"]): display_name(gcat_org_name(r)) for r in cur.fetchall()}
    cur.execute(
        "SELECT DISTINCT ON (catalog, alias) split_part(a.source, '_', 1) AS catalog, a.alias, "
        "       o.canonical_name, a.alias AS code, org.* "
        "FROM operator_alias a JOIN operator o ON o.operator_id = a.operator_id "
        f"{ORG_JOIN.format(code="a.alias AND a.source IN ('gcat', 'gcat_orgs')")} "
        "WHERE a.alias = ANY(%s) AND a.source IN ('gcat', 'gcat_orgs', 'satcat', 'satcat_sources') "
        "ORDER BY catalog, alias, a.source, a.operator_id",
        (codes,),
    )
    operators = {(r["catalog"], r["alias"]): credited(r) for r in cur.fetchall()}
    return listed | maker | operators


def _conflict_key(attr: str, source: str, value, status_map: dict):
    """The comparable form of one source claim, or None when the claim cannot disagree.

    Raw values are per-source vocabularies, so comparing them directly manufactures conflicts out
    of spelling: GCAT files object type 'P' where SATCAT files 'PAY', GCAT status 'O' (in orbit,
    which is a no-claim about operations) where SATCAT files '+' (active), and names differ only
    in case. The headline conflict machinery (routers/conflicts.py) has always compared canonical
    values with UNKNOWN excluded on both sides; this gives the per-satellite badge the same
    semantics instead of a stricter, noisier one.

    Returns None for values that carry no comparable claim: empty, canonicalized UNKNOWN, and
    SATCAT's owner field, whose vocabulary is jurisdiction-coarse ('US') rather than an
    organization identity (precedence.yml documents it as "coarse code") -- a country and a
    company are not rival claims about the same thing. Unmapped status codes stay comparable as
    tagged raw values, so a genuinely novel code still surfaces instead of vanishing.

    Decay dates are not compared here: a date known to the month agrees with every day in it, so
    no key can stand for it (_conflict_attributes).
    """
    if value is None:
        return None
    if attr == "object_type":
        canonical = canonical_object_type(value)
        return None if canonical == "UNKNOWN" else canonical
    if attr == "status":
        canonical = status_map.get((source, value))
        if canonical is None and source == "gcat":
            canonical = status_map.get((source, gcat_phase(value)))
        if canonical is None:
            return ("unmapped", " ".join(str(value).split()).upper())
        return None if canonical == "UNKNOWN" else canonical
    if attr == "name":
        return norm_name(value) or None
    if attr == "owner" and source == "satcat":
        return None
    return " ".join(str(value).split()).upper() or None


def _is_phase_end(a, gcat_decay_keys: set) -> bool:
    """Whether a claim is a GCAT date that ended a phase in something other than a decay."""
    return (a["attribute"] == "decay_date" and a["source"] == "gcat"
            and a["source_key"] not in gcat_decay_keys)


def _comparable_claims(assertions, gcat_decay_keys: set) -> list:
    """The claims that can disagree, in the order given. A GCAT decay_date claim is left out
    unless the status on its own GCAT key maps to DECAYED (identity/decay_claims.py): GCAT's
    DDate is the time a phase ended, so under a docking or a transfer it is not a decay date,
    and setting it against SATCAT's decay date badged a conflict that nobody claimed (the
    cubesat 40452: transferred into the ISS in February 2015, decayed that December)."""
    return [a for a in assertions if not _is_phase_end(a, gcat_decay_keys)]


def _conflict_attributes(assertions, status_map: dict) -> list[str]:
    """Attributes whose latest per-source claims disagree after canonicalization."""
    by_attr: dict[str, set] = {}
    for a in assertions:
        if a["attribute"] == "decay_date":
            continue
        key = _conflict_key(a["attribute"], a["source"], a["value"], status_map)
        if key is not None:
            by_attr.setdefault(a["attribute"], set()).add(key)
    conflicts = [attr for attr, keys in by_attr.items() if len(keys) > 1]
    if dates_disagree(a["value"] for a in assertions if a["attribute"] == "decay_date"):
        conflicts.append("decay_date")
    return sorted(conflicts)


def other_names(shown: str, claims) -> list[str]:
    """The names SATCAT and GCAT file a satellite under besides the one shown: VOYAGER 1 for the
    card that says Voyager 77-2. Two names are one when the conflict badge and the search both
    take them for one, so another case or hyphen is no other name, and one with "(EARLY BIRD)"
    behind it is: what stands in brackets is often the name people know."""
    given = {a["source"]: " ".join(str(a["value"]).split()) for a in claims
             if a["attribute"] == "name" and a["value"]}
    names, seen = [], {(norm_name(shown), _name_key(shown))}
    for name in filter(None, (given.get("satcat"), given.get("gcat"))):
        key = (norm_name(name), _name_key(name))
        if key not in seen:
            seen.add(key)
            names.append(name)
    return names


def decay_precision(decay_date, claims) -> str | None:
    """How exactly a satellite's decay date is known: "day", "month" or "year", None without a
    date. GCAT's "2023?" is kept as 2023-01-01, a day that no catalog names."""
    if decay_date is None:
        return None
    given = {date_precision(a["value"]) for a in claims
             if a["attribute"] == "decay_date" and parse_date_loose(a["value"]) == decay_date}
    return next((p for p in ("day", "month", "year") if p in given), "day")


def with_precision(cur, rows: list[dict], date: str = "decay_date") -> list[dict]:
    """``rows`` of satellites, each with the ``decay_precision`` its card has for the decay date
    under the key ``date``. Only the first day of a month can stand for all of it, so the claims
    are read for those dates alone."""
    claims: dict[int, list] = {r["satellite_id"]: [] for r in rows if r[date] and r[date].day == 1}
    if claims:
        cur.execute("SELECT satellite_id, attribute, value FROM v_current_claim "
                    "WHERE satellite_id = ANY(%s) AND attribute = 'decay_date'", (list(claims),))
        for claim in cur.fetchall():
            claims[claim["satellite_id"]].append(claim)
    for r in rows:
        r["decay_precision"] = decay_precision(r[date], claims.get(r["satellite_id"], []))
    return rows


def decay_day(decay_date, precision: str) -> str:
    """A decay date as exactly as it is known: "2007-01-11", "January 2007" or "2007"."""
    return {"day": f"{decay_date:%Y-%m-%d}", "month": f"{decay_date:%B %Y}",
            "year": f"{decay_date:%Y}"}[precision]


# What became of an object that counts as decayed, by GCAT's status for it (its "phases" page).
# SATCAT's D and our DECAYED stand for all of it: a satellite that burned up, a capsule that
# landed, a rover on Mars, and one that broke up, whose wreck can still be there.
_BROKE_UP = "broke up in orbit"
_ENDINGS = {**dict.fromkeys(("R", "D", "S", "AS", "AR", "AR IN"), "reentered"),
            **dict.fromkeys(("L", "AL", "AL IN"), "landed"),
            **dict.fromkeys(("C", "E"), _BROKE_UP)}


def _said_by(source: str, row: dict) -> dict:
    return {c["attribute"]: c["value"] for c in row.get("claims") or [] if c["source"] == source}


def how_it_ended(row: dict) -> str | None:
    """What became of a satellite that counts as decayed: on another body SATCAT says which, and
    otherwise GCAT's status tells."""
    elsewhere = landing(row.get("orbit_center"), row.get("orbit_type"))
    if elsewhere:
        return elsewhere
    gcat = _said_by("gcat", row)
    how = _ENDINGS.get(gcat_phase(gcat.get("status") or ""))
    # GCAT dates the breakup itself, and what was left can have come down years later
    if how == _BROKE_UP and dates_disagree([row.get("decay_date"), gcat.get("decay_date")]):
        return None
    return how


def gcat_alone(row: dict) -> tuple[bool, bool]:
    """What speaks against the end of an object that counts as decayed by GCAT's word: whether GCAT
    marks it or the date shown as uncertain ("R?", "2023?") and no other catalog gives it, and
    whether SATCAT still lists the object in orbit."""
    gcat, satcat = _said_by("gcat", row), _said_by("satcat", row)
    dated = any(c["attribute"] == "decay_date" and c["source"] != "gcat"
                for c in row.get("claims") or [])
    # SATCAT is also the one that says what stands on another body
    down = (dated or satcat.get("status") == "D"
            or landing(row.get("orbit_center"), row.get("orbit_type")) is not None)
    unsure = (not down and "?" in (gcat.get("status") or "")) or (
        not dated and row.get("decay_date") is not None and "?" in (gcat.get("decay_date") or ""))
    return unsure, bool(satcat) and not down


def ending(row: dict) -> str:
    """How a satellite's time in orbit ended, for its page and for the page's head: no more exactly
    than a catalog gives the date, and with what speaks against it. A wreck that SATCAT still
    tracks has not left orbit, and that is no contradiction."""
    how, day = how_it_ended(row), row.get("decay_date")
    unsure, listed = gcat_alone(row)
    known = decay_precision(day, row.get("claims") or [])
    when = decay_day(day, known) if known else None
    aside = ["uncertain in GCAT"] if unsure else []
    if how:
        said = how + (f" {'on' if known == 'day' else 'in'} {when}" if when else "")
    else:
        said = "is no longer in orbit"
        aside = ([when, *aside] if aside else [f"{when} in the catalogs"]) if when else aside
    said += f" ({', '.join(aside)})" if aside else ""
    if listed:
        said += (", and" if how == _BROKE_UP else
                 ", but" if unsure or not how else " according to GCAT, but")
        said += " SATCAT still lists it in orbit"
    return f"It {said}."


# When Space-Track expects a satellite `s` to come down (docs/specs/spacetrack-reentry-
# predictions.md), for its card and its page head. As on the Overview's list, a date that has
# passed predicts nothing any more, and an object that is down needs no prediction.
PREDICTION_JOIN = """
LEFT JOIN v_reentry_prediction_latest pr
       ON pr.norad_cat_id = s.norad_id AND s.decay_date IS NULL
      AND pr.predicted_date >= (now() AT TIME ZONE 'UTC')::date
"""

router = APIRouter(prefix="/satellites", tags=["satellites"])

_COSPAR_RE = re.compile(r"^\d{4}-\d{3}[A-Z]{1,3}$", re.IGNORECASE)

# Per-satellite resolved fields reused by search rows and the detail header. Correlated subqueries
# (bounded, one row each) keep NULL norad_id / missing owner / missing status graceful.
_RESOLVED_COLS = """
    s.satellite_id, s.norad_id, s.cospar_id, s.canonical_name, s.object_type,
    s.launch_date, s.decay_date,
    (SELECT o.canonical_name
       FROM satellite_operator so JOIN operator o ON o.operator_id = so.operator_id
       WHERE so.satellite_id = s.satellite_id AND so.role = 'owner' AND so.valid_to IS NULL
       ORDER BY so.valid_from DESC LIMIT 1) AS operator_name,
    (SELECT ssh.canonical_status
       FROM satellite_status_history ssh
       WHERE ssh.satellite_id = s.satellite_id
       ORDER BY ssh.observed_at DESC, ssh.source LIMIT 1) AS canonical_status
"""


SEARCH_LIMIT = 20

# How the search compares names: lower case, letters and digits only, so "NOAA-19", "NOAA 19" and
# "noaa19" are one name, and nothing in a key means anything to LIKE. Migration 0033 keeps a
# trigram index on exactly this expression, and the planner reads an expression index only for the
# same text: an edit here needs a migration that builds the indexes again.
_NAME_KEY_SQL = """regexp_replace(lower({} COLLATE "C"), '[^a-z0-9]+', '', 'g')"""


def _name_key(text: str) -> str:
    """_NAME_KEY_SQL for the text of a search. Letters outside ASCII go first, as they do there:
    the C collation has no lower case for them."""
    return re.sub(r"[^A-Za-z0-9]+", "", text).lower()


# Which of two equally good matches comes first.
_DOWN_SQL = "(%(in_orbit_first)s AND s.decay_date <= current_date) IS TRUE"
_EQUALS_SQL = f"""{_DOWN_SQL},
         array_position(ARRAY['PAYLOAD', 'UNKNOWN', 'ROCKET_BODY', 'DEBRIS'], s.object_type),
         s.canonical_name, s.satellite_id"""


# A card shows one name, GCAT's when GCAT has one, and people type the other: "Voyager 77-2" is
# VOYAGER 1 in SATCAT. So the search reads every current name. An exact name comes first, or
# STARLINK-1007 would sit behind STARLINK-10070 to 10079, and COSMOS 2251 among 1,700 pieces of
# COSMOS 2251 DEB. When the shown name matches as well as another it is the one that counts, so
# matched_name is set only where the row needs it to explain itself.
_NAME_SEARCH_SQL = f"""
WITH named AS MATERIALIZED (
    SELECT satellite_id, 0 AS place, canonical_name AS name,
           {_NAME_KEY_SQL.format("canonical_name")} AS key
    FROM satellite
    WHERE {_NAME_KEY_SQL.format("canonical_name")} LIKE %(pattern)s
    UNION ALL
    SELECT satellite_id, CASE id_type WHEN 'name_satcat' THEN 1 ELSE 2 END, id_value,
           {_NAME_KEY_SQL.format("id_value")}
    FROM satellite_identifier
    WHERE id_type IN ('name_satcat', 'name_gcat') AND valid_to IS NULL
      AND {_NAME_KEY_SQL.format("id_value")} LIKE %(pattern)s
),
best AS (
    SELECT DISTINCT ON (satellite_id) satellite_id, place, name,
           CASE WHEN key = %(key)s THEN 0 WHEN key LIKE %(prefix)s THEN 1 ELSE 2 END AS rank
    FROM named
    ORDER BY satellite_id, rank, place, name
)
SELECT {_RESOLVED_COLS}, CASE WHEN b.place > 0 THEN b.name END AS matched_name
FROM best b JOIN satellite s USING (satellite_id)
ORDER BY {_DOWN_SQL} AND s.satellite_id IS DISTINCT FROM (
             SELECT s.satellite_id FROM best b JOIN satellite s USING (satellite_id)
             WHERE b.rank = 0 ORDER BY {_EQUALS_SQL} LIMIT 1),
         b.rank, {_EQUALS_SQL}
LIMIT {SEARCH_LIMIT + 1}
"""


def _search_names(cur, q: str, in_orbit_first: bool) -> list:
    """Up to SEARCH_LIMIT + 1 satellites with a current name like ``q``, the best match first."""
    key = _name_key(q)
    if not key:
        return []
    # One or two letters hold no trigram, so looking for them anywhere in a name reads every name.
    # The start of a name has one, and the names that begin with them nearly always fill the list.
    patterns = [f"{key}%", f"%{key}%"] if len(key) < 3 else [f"%{key}%"]
    for pattern in patterns:
        cur.execute(_NAME_SEARCH_SQL, {"key": key, "prefix": f"{key}%", "pattern": pattern,
                                       "in_orbit_first": in_orbit_first})
        rows = cur.fetchall()
        # What is in orbit comes first, also where those letters are in the middle of its name.
        if len(rows) > SEARCH_LIMIT and not (in_orbit_first and rows[-1]["decay_date"]):
            break
    return rows


@router.get("/search")
def search(db=Depends(get_db), q: str = Query(..., min_length=1), in_orbit_first: bool = False):
    """The satellites ``q`` finds, at most SEARCH_LIMIT of them. ``truncated`` says that there are
    more, and a row's ``matched_name`` is the name that matched when it is not the one shown. With
    ``in_orbit_first`` a satellite whose decay date has passed comes behind every other one: the
    first twenty matches of "Progress" came down long ago, and three others are up. Only when ``q``
    is a full name, and of none that is up, the first that has it stays in front. One and not all,
    because rocket stages share theirs by the dozen."""
    q = q.strip()
    # str.isdigit() is true for "²" and "١", which int() rejects (a 500) or reads as another
    # number; a NORAD id is ASCII digits
    if re.fullmatch(r"[0-9]{1,18}", q):
        where, value = "s.norad_id = %s", int(q)
    elif _COSPAR_RE.match(q):
        where, value = "upper(s.cospar_id) = upper(%s)", q
    else:
        where = value = None
    with db.cursor() as cur:
        if where is None:
            rows = _search_names(cur, q, in_orbit_first)
        else:
            cur.execute(
                f"SELECT {_RESOLVED_COLS}, NULL::text AS matched_name FROM satellite s "
                f"WHERE {where} ORDER BY s.norad_id NULLS LAST, s.satellite_id "
                f"LIMIT {SEARCH_LIMIT + 1}",
                (value,),
            )
            rows = cur.fetchall()
        shown = with_precision(cur, rows[:SEARCH_LIMIT])
    return {"results": shown, "truncated": len(rows) > SEARCH_LIMIT}


# Downsample a long daily series into at most this many points (averaging consecutive rows into
# contiguous buckets) so the LifeTrack chart stays light no matter how many years a bird has flown.
_TRACK_CAP = 400


def _avg(values: list) -> float | None:
    nums = [v for v in values if v is not None]
    return sum(nums) / len(nums) if nums else None


def _track_point(day, sma, perigee, apogee, elsets) -> dict:
    return {
        "day": day.isoformat() if day is not None else None,
        "sma_km": round(sma, 3) if sma is not None else None,
        "perigee_km": round(perigee, 3) if perigee is not None else None,
        "apogee_km": round(apogee, 3) if apogee is not None else None,
        "elsets": int(elsets) if elsets is not None else 0,
    }


def _bucket_track(rows: list[dict]) -> list[dict]:
    """Ordered daily rows -> LifeTrack points, downsampled to <= _TRACK_CAP by averaging.

    When the series fits the cap it passes through untouched; when it is longer, rows are split into
    _TRACK_CAP contiguous buckets whose numeric fields are averaged (elsets summed) and whose day is
    the bucket's midpoint — preserving the curve's shape (plateau then decay) at a bounded cost.
    """
    n = len(rows)
    if n == 0:
        return []
    if n <= _TRACK_CAP:
        return [
            _track_point(r["day"], r["sma_avg"], r["perigee_min"], r["apogee_max"], r["elset_count"])
            for r in rows
        ]
    points: list[dict] = []
    for i in range(_TRACK_CAP):
        chunk = rows[i * n // _TRACK_CAP:(i + 1) * n // _TRACK_CAP]
        if not chunk:
            continue
        mid = chunk[len(chunk) // 2]["day"]
        points.append(
            _track_point(
                mid,
                _avg([r["sma_avg"] for r in chunk]),
                _avg([r["perigee_min"] for r in chunk]),
                _avg([r["apogee_max"] for r in chunk]),
                sum(r["elset_count"] or 0 for r in chunk),
            )
        )
    return points


# A satellite id that names nothing may have been merged into another by the nightly
# (identity/merge.py logs the merge, then deletes the shell). Its page was a 200, maybe indexed, in
# the sitemap and listed on a night's page, so it leads to the survivor rather than going 404, here
# and in api/entity_head.py. Follows a chain of merges (a survivor merged again later) to the last
# survivor that still exists. merge_log also records links, with surviving_id = merged_id; those are
# not merges. Runs only on a miss.
MERGED_SQL = """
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


def _merged_into(cur, satellite_id: int) -> int:
    """The satellite that the one of this id was merged into. An id that never was is a 404."""
    survivor = cur.execute(MERGED_SQL, (satellite_id,)).fetchone()
    if survivor is None:
        raise HTTPException(status_code=404, detail="satellite not found")
    return survivor["satellite_id"]


@router.get("/{satellite_id}/track")
def track(satellite_id: int, db=Depends(get_db)):
    """Daily orbit history (semi-major axis + perigee/apogee band) for one object, from ``sat_daily``.

    The series is keyed on the satellite's ``norad_id`` (always filter by NORAD first — sat_daily is
    multi-million-row) and ordered by day. A merged satellite leads to the track of its survivor, a
    missing one is a 404; a NULL-norad or history-less object returns an empty series (``norad_id``
    echoed, ``span_days`` 0) rather than an error, so the Resolver card and Review case screen
    render an honest "no element-set history" empty state.
    ``sma_km`` is the semi-major axis (radius from Earth centre); ``perigee_km``/``apogee_km`` are
    altitudes — the chart reconciles them by plotting sma as an altitude.
    """
    with db.cursor() as cur:
        cur.execute("SELECT norad_id FROM satellite WHERE satellite_id = %s", (satellite_id,))
        sat = cur.fetchone()
        if sat is None:
            return RedirectResponse(f"/api/satellites/{_merged_into(cur, satellite_id)}/track", 301)
        norad_id = sat["norad_id"]

        rows: list[dict] = []
        if norad_id is not None:
            cur.execute(
                "SELECT day::date AS day, sma_avg, perigee_min, apogee_max, elset_count "
                "FROM sat_daily WHERE norad_id = %s ORDER BY day",
                (norad_id,),
            )
            rows = cur.fetchall()

    span_days = (rows[-1]["day"] - rows[0]["day"]).days if len(rows) >= 2 else 0
    return {"norad_id": norad_id, "span_days": span_days, "points": _bucket_track(rows)}


@router.get("/{satellite_id}")
def detail(satellite_id: int, db=Depends(get_db)):
    with db.cursor() as cur:
        cur.execute(
            f"SELECT {_RESOLVED_COLS}, pr.predicted_date, pr.msg_epoch, "
            "       sc.orbit_center, sc.orbit_type, "
            "       host.satellite_id AS host_id, host.canonical_name AS host_name "
            f"FROM satellite s {PREDICTION_JOIN} {PLACE_JOIN} {HOST_JOIN} "
            "WHERE s.satellite_id = %s",
            (satellite_id,),
        )
        satellite = cur.fetchone()
        if satellite is None:
            return RedirectResponse(f"/api/satellites/{_merged_into(cur, satellite_id)}", 301)
        norad_id = satellite["norad_id"]
        # of one that is no longer in orbit, only where else it came down
        said = landing if satellite["canonical_status"] == "DECAYED" else place
        around = {key: satellite.pop(key) for key in ("orbit_center", "orbit_type")}
        satellite["place"] = said(*around.values())
        # what it is docked to, and what is docked to it
        host = {"satellite_id": satellite.pop("host_id"), "name": satellite.pop("host_name")}
        up = satellite["canonical_status"] != "DECAYED" and satellite["decay_date"] is None
        docked_to = host if up and host["satellite_id"] is not None else None
        docked = []
        if up and norad_id is not None:
            cur.execute(DOCKED_SQL, {"norad_id": norad_id})
            docked = cur.fetchall()
        prediction = {key: satellite.pop(key) for key in ("predicted_date", "msg_epoch")}
        # GCAT can count an object as down without knowing when
        if prediction["predicted_date"] is None or satellite["canonical_status"] == "DECAYED":
            prediction = None

        # Its maker and bus, each with a page of its own under /buses. From the table, not from
        # v_bus_sat: that view joins the behavior of every satellite with it.
        cur.execute(
            "SELECT manufacturer_name AS maker, manufacturer_slug AS maker_slug, "
            "       manufacturer_uncertain AS maker_uncertain, bus_model AS bus, bus_slug, "
            "       bus_uncertain, manufacturer_code, manufacturer_org_name, "
            "       org.short_name, org.name, org.e_name "
            f"FROM satellite_bus {ORG_JOIN.format(code='manufacturer_code')} "
            "WHERE satellite_id = %s",
            (satellite_id,),
        )
        built = cur.fetchone()
        maker = {}
        if built:
            org = {key: built.pop(key) for key in ("short_name", "name", "e_name")}
            names = company_names(built.pop("manufacturer_org_name"), org)
            maker = {("gcat", built.pop("manufacturer_code")): names[0] if names else None}
            built["maker_unit"] = maker_unit(names, built["maker"])

        cur.execute(
            "SELECT id_type, id_value, source, confidence, valid_from, valid_to "
            "FROM satellite_identifier WHERE satellite_id = %s "
            "ORDER BY id_type, source, id_value",
            (satellite_id,),
        )
        identifiers = cur.fetchall()

        cur.execute(
            "SELECT so.operator_id, o.canonical_name AS operator_name, so.role, "
            "       so.valid_from, so.valid_to, so.source, so.confidence, o.operator_class "
            "FROM satellite_operator so JOIN operator o ON o.operator_id = so.operator_id "
            "WHERE so.satellite_id = %s "
            "ORDER BY so.role, so.valid_from, so.valid_to NULLS LAST",
            (satellite_id,),
        )
        ownership = cur.fetchall()
        holders = set()  # who holds it now: (role, whether that is an organisation)
        for o in ownership:
            named = o.pop("operator_class") is not None
            if o["valid_to"] is None:
                holders.add((o["role"], named))

        cur.execute(
            "SELECT canonical_status, observed_at, source FROM satellite_status_history "
            "WHERE satellite_id = %s ORDER BY observed_at DESC, source",
            (satellite_id,),
        )
        status_history = cur.fetchall()

        # Each source's current claim per attribute, through the keys that currently identify
        # the satellite (v_current_claim, migration 0023). The response field stays observed_at
        # (the Resolver page's "last observed"): when the feed last made the claim.
        cur.execute(
            "SELECT DISTINCT ON (attribute, source) attribute, value, source, "
            "observed_to AS observed_at, source_key "
            "FROM v_current_claim WHERE satellite_id = %s "
            "ORDER BY attribute, source, source_key DESC",
            (satellite_id,),
        )
        assertions = cur.fetchall()
        # The GCAT keys of this satellite that ended in a decay, for the conflict badge below.
        cur.execute(
            f"SELECT k.source_key FROM ({GCAT_DECAY_KEYS_SQL}) k WHERE k.satellite_id = %s",
            (satellite_id,),
        )
        gcat_decay_keys = {r["source_key"] for r in cur.fetchall()}

        latest_elements = None
        if norad_id is not None:
            cur.execute(
                "SELECT epoch, semi_major_axis_km, apogee_km, perigee_km, inclination, "
                "       eccentricity, mean_motion "
                "FROM gp_elements WHERE norad_id = %s ORDER BY epoch DESC LIMIT 1",
                (norad_id,),
            )
            latest_elements = cur.fetchone()

        cur.execute(
            "SELECT rule_fired, score, merged_at, details FROM merge_log "
            "WHERE surviving_id = %s OR merged_id = %s ORDER BY merged_at, merge_id LIMIT 50",
            (satellite_id, satellite_id),
        )
        merge_events = cur.fetchall()

    with db.cursor() as cur:
        cur.execute("SELECT source, source_value, canonical_status, notes FROM status_mapping")
        codes = {(r["source"], r["source_value"]): r for r in cur.fetchall()}
        status_map = {key: r["canonical_status"] for key, r in codes.items()}
        status_notes = {key: r["notes"] for key, r in codes.items()}
        names = _organisations(cur, assertions, maker)
    conflicts = _conflict_attributes(_comparable_claims(assertions, gcat_decay_keys), status_map)
    satellite["decay_precision"] = decay_precision(satellite["decay_date"], assertions)
    # "Decayed" is all of these to the catalogs, and one of them is a wreck that is still up
    gone = {**satellite, **around, "claims": assertions}
    down = satellite["canonical_status"] == "DECAYED" and how_it_ended(gone)
    satellite["ending"] = ending(gone) if down else None
    # an owner that is no organisation is SATCAT's code for a country, so GCAT did not name it
    satellite["owner_note"] = (owner_note(assertions, ("partner", True) in holders)
                               if ("owner", True) in holders else None)
    latest_epoch = latest_elements["epoch"] if latest_elements else None
    for a in assertions:
        a["meaning"] = claim_meaning(a, status_notes, names)
        # The row sits under "decay_date" on the card, so the response says when it is not one,
        # and when the resolver set it aside because the object was tracked long after it.
        if _is_phase_end(a, gcat_decay_keys):
            a["phase_end"] = True
        elif a["attribute"] == "decay_date" and tracked_after(a["value"], latest_epoch):
            a["tracked_after"] = True
        del a["source_key"]  # read only to pair a GCAT date with its status; not in the response

    return {
        "satellite": satellite,
        "built": built,
        "other_names": other_names(satellite["canonical_name"], assertions),
        "docked_to": docked_to,
        "docked": docked,
        "reentry_prediction": prediction,
        "identifiers": identifiers,
        "ownership": ownership,
        "status_history": status_history,
        "assertions": assertions,
        "conflicts": conflicts,
        "latest_elements": latest_elements,
        "merge_events": merge_events,
    }
