"""Assertion -> dimension resolver. Precedence is config (precedence.yml), not code.

For each satellite and attribute the resolver applies the per-attribute source precedence and
writes the winner to the dimension tables; losing claims stay queryable in the claim table
("disagreements are data, not errors"). Status resolves through the status_mapping table with a
fall-through on UNKNOWN, and owners resolve to operators with SCD2 temporal ownership (the
OneWeb->Eutelsat split). No commit — the caller owns the transaction.
"""

from __future__ import annotations

from collections import defaultdict
from pathlib import Path

import yaml

from identity.decay_claims import tracked_after
from identity.normalize import (
    canonical_object_type,
    gcat_owner_codes,
    has_day,
    parse_date_loose,
)

_PRECEDENCE_DEFAULT = Path(__file__).with_name("precedence.yml")
_DISPLAY_NAMES_DEFAULT = Path(__file__).with_name("display_names.yml")


def load_precedence(path=None) -> dict:
    with open(path or _PRECEDENCE_DEFAULT) as fh:
        return yaml.safe_load(fh)


def _assertions(conn, attribute):
    """Return {satellite_id: {source: (value, observed_to)}} for one attribute: each source's
    current claim per satellite (v_current_claim, migration 0023), the claim reached through a
    key that currently identifies the satellite, last observed when the feed was.

    Until 2026-10-05 this fetched every retained run's copy of every claim (7.4M rows per
    attribute) and kept the last by dict overwrite: the nightly's swap storm. A satellite with
    two keys for one source (merged objects) has two current claims; the greater key wins, as
    the old tie-break had it.
    """
    out: dict[int, dict[str, tuple]] = defaultdict(dict)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT DISTINCT ON (satellite_id, source) satellite_id, source, value, observed_to "
            "FROM v_current_claim WHERE attribute = %s "
            "ORDER BY satellite_id, source, source_key DESC",
            (attribute,),
        )
        for sat_id, source, value, observed_to in cur.fetchall():
            out[sat_id][source] = (value, observed_to)
    return out


def _pick(by_source: dict, order: list[str]):
    """First (source, value, observed_at) present in precedence order, else None."""
    for src in order:
        if src in by_source:
            value, observed = by_source[src]
            return src, value, observed
    return None


# --- scalar attributes --------------------------------------------------------


def _resolve_name(conn, order) -> None:
    data = _assertions(conn, "name")
    with conn.cursor() as cur:
        for sat_id, by_source in data.items():
            picked = _pick(by_source, order)
            if picked and picked[1]:
                cur.execute(
                    "UPDATE satellite SET canonical_name = %s, updated_at = now() "
                    "WHERE satellite_id = %s",
                    (picked[1], sat_id),
                )


def _apply_display_name_overrides(conn, path=None) -> int:
    """Curated display names, applied last so they win over any precedence outcome.

    GCAT names some famous spacecraft by article number or pre-launch designation (the ISS is
    '77KM No. 175-01', NOAA-19 is "NOAA N'"), which the name precedence then faithfully serves
    to users. The overrides in display_names.yml are keyed by NORAD id and each records the
    name it replaces, so the curation is auditable; the underlying assertions stay untouched.
    Returns the number of rows updated this run.

    The count comes from the rows the UPDATE returns, not from cursor.rowcount: build_graph
    runs resolve() inside conn.pipeline(), where rowcount reads -1 until the results are
    synced, and summing it printed "display name overrides: -8" in the nightly log.
    """
    with open(path or _DISPLAY_NAMES_DEFAULT) as fh:
        spec = yaml.safe_load(fh) or {}
    # One name per NORAD id, the last entry winning as it did when each entry was its own
    # UPDATE. tests/test_identity_resolve.py rejects a duplicate in the real file; this keeps a
    # duplicate that slips through from flipping the name between runs.
    names = {e["norad_id"]: e["name"] for e in spec.get("display_names") or []}
    if not names:
        return 0
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE satellite s SET canonical_name = o.name, updated_at = now() "
            "FROM unnest(%(norad)s::bigint[], %(name)s::text[]) AS o(norad_id, name) "
            "WHERE s.norad_id = o.norad_id AND s.canonical_name IS DISTINCT FROM o.name "
            "RETURNING s.satellite_id",
            {"norad": list(names), "name": list(names.values())},
        )
        return len(cur.fetchall())


def _resolve_object_type(conn, order) -> None:
    data = _assertions(conn, "object_type")
    with conn.cursor() as cur:
        for sat_id, by_source in data.items():
            picked = _pick(by_source, order)
            if picked:
                cur.execute(
                    "UPDATE satellite SET object_type = %s, updated_at = now() "
                    "WHERE satellite_id = %s",
                    (canonical_object_type(picked[1]), sat_id),
                )


def _gcat_ddate_is_decay(conn) -> dict[int, bool]:
    """Per satellite, whether GCAT's DDate on its decay claim is an end of life. GCAT's DDate
    is the time a phase ended and Status names the event that ended it: for a reentry or
    landing (status_map.yml maps it to DECAYED) that is the decay date, but for a grapple,
    docking, attachment or renaming it is that event's date, and resolving it as a decay put
    1998-12-06 (Zarya's grapple by Unity, GCAT status GRP) on the ISS card until 2026-10-07.
    The status is the one on the same GCAT key as the decay claim _assertions picks (the
    greatest key with one), since a satellite holding two GCAT keys can hold two phases."""
    mapping = _status_mapping(conn)
    with conn.cursor() as cur:
        cur.execute(
            """
            SELECT DISTINCT ON (si.satellite_id) si.satellite_id, st.value
            FROM claim d
            JOIN claim st ON st.source = 'gcat' AND st.source_key = d.source_key
                         AND st.attribute = 'status' AND st.closed_run IS NULL
            JOIN satellite_identifier si
              ON si.source = 'gcat' AND si.id_type = 'gcat_id' AND si.id_value = d.source_key
             AND si.valid_to IS NULL
            WHERE d.source = 'gcat' AND d.attribute = 'decay_date' AND d.closed_run IS NULL
            ORDER BY si.satellite_id, d.source_key DESC
            """
        )
        return {sat: _canonical(mapping, "gcat", status) == "DECAYED"
                for sat, status in cur.fetchall()}


# A Space-Track decay message is set aside when both catalogs contradict it: SATCAT and GCAT
# agree with each other to within CATALOGS_AGREE_DAYS and the message is more than
# MESSAGE_OUTLIER_DAYS from SATCAT. On 2026-11-12 this held for one object of 631, NORAD 48587,
# whose correction message of 2026-10-19 says 2024-01-07 where both catalogs say 2025-01-07: the
# same day a year early. The next largest gap where the catalogs agree was 11 days, the ordinary
# spread between a message and the catalogs, and those messages keep their precedence. The
# message's claim stays on the record and on the Conflicts page; only the card's date changes.
CATALOGS_AGREE_DAYS = 1
MESSAGE_OUTLIER_DAYS = 30


def _contradicted_by_catalogs(by_source: dict) -> bool:
    """Whether both catalogs contradict the message (the rule above). Every date compared must
    give a day. GCAT sometimes gives only a month or a year, which parses to its first day, so
    it could agree with SATCAT by coincidence and outvote a message that falls inside that month
    or year; such a GCAT date does not vote, and the message keeps its precedence."""
    sources = ("spacetrack_decay", "satcat", "gcat")
    if not set(sources) <= by_source.keys():
        return False
    values = [by_source[s][0] for s in sources]
    if not all(has_day(v) for v in values):
        return False
    st, sc, gc = (parse_date_loose(v) for v in values)
    return (abs((sc - gc).days) <= CATALOGS_AGREE_DAYS
            and abs((st - sc).days) > MESSAGE_OUTLIER_DAYS)


def _latest_epochs(conn) -> dict[int, object]:
    """Per satellite, the epoch of its latest element set. Read from mv_latest_gp_element, which
    the nightly refreshes after this build, so it is one ingest (twelve hours) behind the
    element table: nothing against a rule that asks for more than thirty days."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT s.satellite_id, e.epoch FROM mv_latest_gp_element e "
            "JOIN satellite s ON s.norad_id = e.norad_id"
        )
        return dict(cur.fetchall())


def _resolve_decay_date(conn, order, stats=None) -> dict[int, set[str]]:
    """Resolve each satellite's decay date. Returns {satellite_id: sources} for the decay claims
    set aside because the object was tracked long after them (identity/decay_claims.py,
    tracked_after), which _resolve_status needs: a source whose decay date the tracking
    contradicts does not get to call the object decayed either."""
    data = _assertions(conn, "decay_date")
    is_decay = _gcat_ddate_is_decay(conn)
    phase_dates = [sat for sat, by_source in data.items()
                   if "gcat" in by_source and not is_decay.get(sat, False)]
    for sat in phase_dates:
        del data[sat]["gcat"]
        if not data[sat]:
            del data[sat]
    # after the phase filter, so only a GCAT date that is a decay can outvote a message
    outvoted = [sat for sat, by_source in data.items() if _contradicted_by_catalogs(by_source)]
    for sat in outvoted:
        del data[sat]["spacetrack_decay"]
    if stats is not None:
        # The satellite ids, not only a count: scripts/build_graph.py prints their NORAD ids in
        # the nightly's build summary, so a second firing can be seen in refresh.log.
        stats["decay_messages_outvoted"] = sorted(outvoted)
    # Last, so the two rules above see every claim. Any source's claim can be set aside: on
    # 2026-11-20 all twelve that were set aside were GCAT's.
    epochs = _latest_epochs(conn)
    set_aside: dict[int, set[str]] = {}
    for sat, by_source in data.items():
        stale = {src for src, (value, _observed) in by_source.items()
                 if tracked_after(value, epochs.get(sat))}
        if stale:
            set_aside[sat] = stale
    for sat, stale in set_aside.items():
        for src in stale:
            del data[sat][src]
        if not data[sat]:
            del data[sat]  # the retraction below then clears a date resolved on an earlier night
    if stats is not None:
        stats["decay_dates_tracked_after"] = sorted(set_aside)
    with conn.cursor() as cur:
        for sat_id, by_source in data.items():
            picked = _pick(by_source, order)
            if not picked:
                continue
            d = parse_date_loose(picked[1])
            if d is not None:
                cur.execute(
                    "UPDATE satellite SET decay_date = %s, updated_at = now() "
                    "WHERE satellite_id = %s",
                    (d, sat_id),
                )
        # Retraction: a date resolved earlier from a claim no source currently makes for this
        # satellite (its only decay claim came through a since-retired sibling key: one case on
        # production, 2026-10-06; or a GCAT phase date that is not a decay) would otherwise
        # stay on the card forever.
        cur.execute(
            "UPDATE satellite SET decay_date = NULL, updated_at = now() "
            "WHERE decay_date IS NOT NULL AND NOT (satellite_id = ANY(%s))",
            (list(data.keys()),),
        )
    return set_aside


# --- status -------------------------------------------------------------------


def _status_mapping(conn) -> dict[tuple[str, str], str]:
    with conn.cursor() as cur:
        cur.execute("SELECT source, source_value, canonical_status FROM status_mapping")
        return {(s, v): c for s, v, c in cur.fetchall()}


def _canonical(mapping: dict, src: str, value: str) -> str | None:
    """The canonical status for a source value, or None when unmapped. GCAT marks an uncertain
    phase with a trailing "?" (R? = reentered, probably; 13 objects on 2026-10-07): the phase
    is the same, so the lookup retries without it."""
    canonical = mapping.get((src, value))
    if canonical is None and src == "gcat" and value.endswith("?"):
        canonical = mapping.get((src, value.rstrip("?").strip()))
    return canonical


# Readers take the newest row of satellite_status_history, so a status no source gives any more has
# to be followed by a row that says so, or the old one stands: a satellite SATCAT had stopped
# calling operational stayed in the active fleet, and an object GCAT had put back in orbit stayed
# reentered. The row carries the source of the status it takes back and the time that feed was last
# read. When the feed has not run since (a retired link took the claim away), that is the old
# row's own time, and the old row is corrected. A satellite with no history gets no row.
_WITHDRAWN_STATUS_SQL = """
INSERT INTO satellite_status_history (satellite_id, canonical_status, observed_at, source)
SELECT s.satellite_id, 'UNKNOWN', greatest(p.observed_at, newest.observed_at), newest.source
FROM satellite s
CROSS JOIN LATERAL (
    SELECT h.canonical_status, h.observed_at, h.source
    FROM satellite_status_history h
    WHERE h.satellite_id = s.satellite_id
    ORDER BY h.observed_at DESC, h.source
    LIMIT 1
) newest
JOIN claim_progress p ON p.source = newest.source
WHERE newest.canonical_status <> 'UNKNOWN'
  AND NOT EXISTS (SELECT 1 FROM unnest(%s::bigint[]) AS resolved(satellite_id)
                  WHERE resolved.satellite_id = s.satellite_id)
ON CONFLICT (satellite_id, observed_at, source)
DO UPDATE SET canonical_status = EXCLUDED.canonical_status
RETURNING satellite_id
"""


def _resolve_status(conn, order, stats, decay_set_aside=None) -> None:
    """Resolve canonical status, falling through UNKNOWN so GCAT's physical phase yields to
    SATCAT's operational code; unmapped source values resolve to UNKNOWN and are counted. A
    satellite whose sources all fell through gets an UNKNOWN row if an earlier night gave it a
    status (_WITHDRAWN_STATUS_SQL).

    decay_set_aside is _resolve_decay_date's return: a source whose decay date was set aside
    because the object is still tracked does not vote DECAYED, and the status falls through to
    the next source. Without this GCAT, which leads the precedence, kept NORAD 56915 DECAYED
    with no decay date while SATCAT had it operational at 482 km.

    The DECAYED rows that source resolved on earlier nights are retracted as well. Readers take
    the newest row of satellite_status_history, and the fall-through source's row is not always
    newer (SATCAT loads before GCAT, and on a night neither is pulled no time moves at all),
    while an object with nothing to fall through to gets no new row. Left in place, the old
    DECAYED row would stay the answer. The claims themselves are untouched."""
    decay_set_aside = decay_set_aside or {}
    mapping = _status_mapping(conn)
    data = _assertions(conn, "status")
    unmapped = set()
    resolved = []
    with conn.cursor() as cur:
        for sat_id, by_source in data.items():
            winner = None
            for src in order:
                if src not in by_source:
                    continue
                value, observed = by_source[src]
                canonical = _canonical(mapping, src, value)
                if canonical is None:
                    unmapped.add((src, value))
                    continue  # unmapped -> UNKNOWN, keep looking
                if canonical == "UNKNOWN":
                    continue  # fall through to the next source
                if canonical == "DECAYED" and src in decay_set_aside.get(sat_id, ()):
                    continue  # the tracking contradicts this source's decay
                winner = (canonical, src, observed)
                break
            if winner is None:
                continue  # everything UNKNOWN/unmapped -> nothing to write but a withdrawal
            canonical, src, observed = winner
            # A row for this read of the feed can be there already, and wrong: the withdrawal an
            # earlier build wrote for a code that has a mapping since, or a link that is back.
            cur.execute(
                "INSERT INTO satellite_status_history AS h (satellite_id, canonical_status, "
                "observed_at, source) VALUES (%s, %s, %s, %s) "
                "ON CONFLICT (satellite_id, observed_at, source) DO UPDATE "
                "SET canonical_status = EXCLUDED.canonical_status "
                "WHERE h.canonical_status <> EXCLUDED.canonical_status",
                (sat_id, canonical, observed, src),
            )
            resolved.append(sat_id)
        for sat_id, sources in decay_set_aside.items():
            cur.execute(
                "DELETE FROM satellite_status_history WHERE satellite_id = %s "
                "AND source = ANY(%s) AND canonical_status = 'DECAYED'",
                (sat_id, sorted(sources)),
            )
    # Last, because it reads what the two loops leave, and on a cursor of its own: in the build's
    # pipeline a cursor that still has writes queued returns the reply to one of those. The rows
    # are counted as they come back, because rowcount reads -1 there.
    with conn.cursor() as cur:
        cur.execute(_WITHDRAWN_STATUS_SQL, (resolved,))
        stats["status_withdrawn"] = len(cur.fetchall())
    stats["unmapped_status"] = sorted(unmapped)
    stats["status_resolved"] = len(resolved)


# --- owner -> operator (SCD2) -------------------------------------------------


# The operator_alias sources that hold each catalog's own owner codes, the curated ones
# (operator_seed.yml) before those identity/enrich_operators.py files from the catalogs' own lists.
_OWN_CODES = {"gcat": ("gcat", "gcat_orgs"), "satcat": ("satcat", "satcat_sources")}


def _owner_lookups(conn) -> dict[str | None, list[tuple[dict, dict]]]:
    """Where each catalog's owner values are looked up, in order: its own codes, then operator
    names (canonical names and the seed's free-text aliases). Each step is a pair of maps to
    operator_id, by exact spelling and by casefolded spelling.

    One table for every name and code, names first, credited ten US Missile Defense Agency
    satellites (GCAT code MDA) to a Canadian company from the night a satellite of the company,
    whose name is MDA, appeared. The other catalog's codes are never tried: the two use the same
    letters for different owners (SATCAT's SKOR is South Korea). A source that writes names rather
    than codes (UCS; the key None) is looked up among the names, then among GCAT's spellings."""
    aliases: dict[str, list[tuple[str, int]]] = defaultdict(list)
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 'name', canonical_name, operator_id FROM operator "
            "UNION ALL SELECT source, alias, operator_id FROM operator_alias ORDER BY 1, 3, 2"
        )
        for source, alias, oid in cur.fetchall():
            aliases[source].append((alias, oid))

    def step(*sources) -> tuple[dict, dict]:
        exact: dict[str, int] = {}
        folded: dict[str, int] = {}
        for source in sources:
            for alias, oid in aliases[source]:
                exact.setdefault(alias, oid)
                folded.setdefault(alias.casefold(), oid)
        return exact, folded

    names = step("name", "seed")
    out: dict[str | None, list[tuple[dict, dict]]] = {
        catalog: [step(*sources), names] for catalog, sources in _OWN_CODES.items()}
    out[None] = [names, step("gcat_orgs")]
    return out


def _find_operator(steps, value: str) -> int | None:
    value = value.strip()
    for exact, folded in steps:
        oid = exact.get(value, folded.get(value.casefold()))
        if oid is not None:
            return oid
    return None


def _owner_operators(lookups, source: str, value: str) -> list[int]:
    """The operators an owner claim names, the one that gets the credit first; empty when it
    matches none.

    GCAT gives some satellites two owners ("GSFC/ESA" for JWST) or a doubtful one ("NROC?"). Such
    a value matches nothing as a whole, so it is taken apart and the first code that matches an
    operator gets the credit. Crediting the first-listed organisation is a convention of ours, as
    in identity/bus.py: GCAT does not document what the order means. The others are its partners.
    The claim itself is left as GCAT wrote it, and the satellite's card shows it."""
    steps = lookups.get(source, lookups[None])
    whole = _find_operator(steps, value)
    if whole is not None:
        return [whole]
    codes = gcat_owner_codes(value) if source == "gcat" else []
    found = (_find_operator(steps, code) for code in codes)
    return list(dict.fromkeys(oid for oid in found if oid is not None))


def _country_level_operators(conn) -> set[int]:
    """The operators with no class: a SATCAT owner code for a country or a placeholder, not an
    organisation (api/routers/stories.py reads a null class the same way)."""
    with conn.cursor() as cur:
        cur.execute("SELECT operator_id FROM operator WHERE operator_class IS NULL")
        return {row[0] for row in cur.fetchall()}


def _relationship_map(conn) -> dict[int, tuple[int, object]]:
    """child operator_id -> (parent operator_id, valid_from) for acquisitions/mergers."""
    out: dict[int, tuple[int, object]] = {}
    with conn.cursor() as cur:
        cur.execute(
            "SELECT child_id, parent_id, valid_from FROM operator_relationship "
            "WHERE relationship IN ('acquired_by', 'merged_into') ORDER BY valid_from"
        )
        for child, parent, valid_from in cur.fetchall():
            out.setdefault(child, (parent, valid_from))  # earliest valid_from wins
    return out


def _lifetimes(conn) -> dict[int, tuple]:
    """satellite_id -> (launch_date, decay_date), the decay date as this run resolved it."""
    with conn.cursor() as cur:
        cur.execute("SELECT satellite_id, launch_date, decay_date FROM satellite")
        return {sid: (launch, decay) for sid, launch, decay in cur.fetchall()}


def _resolve_owner(conn, order, stats) -> None:
    """Resolve each satellite's owner by source precedence and write its ownership periods, and the
    partners of a joint satellite beside them.

    A GCAT owner that matches no operator falls through to SATCAT's code, usually a country.
    Those satellites are counted with their GCAT values, because the card then names a country
    although GCAT knows the owner, and coverage still reads as complete."""
    lookups = _owner_lookups(conn)
    country_level = _country_level_operators(conn)
    rel = _relationship_map(conn)
    lifetimes = _lifetimes(conn)
    data = _assertions(conn, "owner")
    unmatched = set()
    fell_to_country = []
    resolved = 0
    joint = 0
    with conn.cursor() as cur:
        for sat_id, by_source in data.items():
            named = []
            missed = {}
            for src in order:
                if src not in by_source:
                    continue
                value = by_source[src][0]
                named = _owner_operators(lookups, src, value)
                if named:
                    break
                missed[src] = value
            if not named:
                unmatched.update(list(missed.values())[:1])  # the most trusted source's value
                continue
            operator_id, *others = named
            if "gcat" in missed and operator_id in country_level:
                fell_to_country.append(missed["gcat"])
            partners = [other for other in others if other not in country_level]
            if _write_owner(cur, sat_id, operator_id, partners, *lifetimes[sat_id], rel):
                resolved += 1
                joint += bool(partners)
    stats["unmatched_owners"] = sorted(unmatched)
    stats["gcat_owner_fell_to_country"] = {
        "satellites": len(fell_to_country), "values": sorted(set(fell_to_country))}
    stats["operator_resolved"] = resolved
    stats["joint_satellites"] = joint


def _write_owner(cur, sat_id, operator_id, partners, launch, decay, rel) -> bool:
    """Write the satellite's ownership periods: its owner from launch on and, when that owner was
    taken over, the buyer from the day the deal closed. A satellite that had come down by then
    never belonged to the buyer (INTELSAT V F9 reentered in 1984, SES bought Intelsat in 2025),
    so it keeps the one period. api/routers/conflicts.py and the two reports in quality/ draw the
    line for a stale owner at the same place.

    A partner gets a row of its own, role 'partner', from launch on. Every count on the site reads
    the role 'owner', so a joint satellite is still counted once. A partner that buys the owner is
    the owner from that day and no partner any more."""
    cur.execute(
        "DELETE FROM satellite_operator WHERE satellite_id = %s AND source = 'resolve' "
        "AND role IN ('owner', 'partner')",
        (sat_id,),
    )
    if launch is None:
        return False  # cannot time-bound ownership without a launch date
    parent_id, split = rel.get(operator_id, (None, None))
    if not (split and launch < split and (decay is None or decay >= split)):
        parent_id = split = None
    _insert_role(cur, sat_id, operator_id, "owner", launch, split)
    if split:
        _insert_role(cur, sat_id, parent_id, "owner", split, None)
    for partner_id in partners:
        _insert_role(cur, sat_id, partner_id, "partner", launch,
                     split if partner_id == parent_id else None)
    return True


def _insert_role(cur, sat_id, operator_id, role, valid_from, valid_to) -> None:
    cur.execute(
        """
        INSERT INTO satellite_operator
            (satellite_id, operator_id, role, valid_from, valid_to, source, confidence)
        VALUES (%s, %s, %s, %s, %s, 'resolve', 1.00)
        ON CONFLICT (satellite_id, operator_id, role, valid_from) DO NOTHING
        """,
        (sat_id, operator_id, role, valid_from, valid_to),
    )


# --- entry point --------------------------------------------------------------


def resolve(conn, precedence_path=None) -> dict:
    """Resolve every attribute for every matched satellite. Returns coverage/DQ stats."""
    prec = load_precedence(precedence_path)
    stats: dict = {}
    _resolve_name(conn, prec["name"])
    _resolve_object_type(conn, prec["object_type"])
    decay_set_aside = _resolve_decay_date(conn, prec["decay_date"], stats)
    _resolve_status(conn, prec["status"], stats, decay_set_aside)
    _resolve_owner(conn, prec["owner"], stats)
    stats["display_name_overrides"] = _apply_display_name_overrides(conn)
    return stats
