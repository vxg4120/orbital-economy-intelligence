"""Bus Benchmarks: manufacturer and bus-model leaderboards over satellite_bus attribution.

Read-only endpoints over the views in metrics/bus_benchmarks.sql:

* GET /api/buses                      leaderboard (group=manufacturer|bus, sortable, cohort floor)
* GET /api/buses/methodology          versioned, structured metric definitions and caveats
* GET /api/buses/history/{slug}       immutable monthly snapshot series for one group
* GET /api/buses/{slug}               detail: headline metrics, constituents, sample, provenance
* GET /api/buses/{slug}/provenance    the receipts: per-satellite rows behind one headline metric

Every leaderboard number is traceable to source rows: the provenance endpoint lists the
constituent satellites with their per-satellite values and the GCAT row (source_key = jcat,
ingest_run_id) that asserted the attribution. Definitions are versioned; see
docs/BUS_BENCHMARKS_METHODOLOGY.md.
"""

import re

from fastapi import APIRouter, Depends, HTTPException, Query

from api.deps import get_db
from api.operator_names import ORG_JOIN, company_names
from identity.bus import METHODOLOGY_UPDATED, METHODOLOGY_VERSION
from identity.normalize import norm_name

router = APIRouter(prefix="/buses", tags=["buses"])

METHODOLOGY_DOC_URL = (
    "https://github.com/vxg4120/orbital-economy-intelligence"
    "/blob/main/docs/BUS_BENCHMARKS_METHODOLOGY.md"
)
# Says only what is built. No precedence entry for bus or manufacturer exists in
# identity/precedence.yml, satellite_bus is rebuilt from GCAT alone, and the 'operator_confirmed'
# value is reserved in the schema but carries no rows and has no path to a satellite yet
# (docs/specs/assertion-model.md). When that path exists, this text should say how it works.
CORRECTION_CHANNEL = (
    "Operators and manufacturers can confirm or dispute an attribution by emailing "
    "vibhavgupta2@gmail.com with the subject 'Bus attribution: {name}'. Every satellite's bus "
    "and manufacturer attribution shown here currently comes from GCAT, and no operator "
    "correction has been applied yet. A way to record an accepted correction so that it takes "
    "precedence over the catalogs has not been built yet."
)
REFRESH = (
    "The data refreshes twice a day, at 07:10 and 19:10 UTC. Each run pulls the latest orbital "
    "elements and rebuilds the bus attribution and behavior layers, and the catalogs behind the "
    "attribution are pulled at most once a day. Monthly leaderboard snapshots are frozen on the "
    "first refresh of each month and never rewritten."
)

_GROUPS = {
    "manufacturer": {
        "view": "v_bus_benchmarks_manufacturer",
        "slug_col": "manufacturer_slug",
        "name_col": "manufacturer_name",
    },
    "bus": {
        "view": "v_bus_benchmarks_bus",
        "slug_col": "bus_slug",
        "name_col": "bus_model",
    },
}

# Whitelisted sort keys -> (column, natural direction). Never interpolate user input directly:
# the column comes from this table and the direction from _order_by's own check. NULLS LAST on
# both directions, so a cohort with no value never leads the board whichever way it is read.
_SORTS = {
    "fleet": ("fleet_total", "DESC"),
    "on_orbit": ("fleet_on_orbit", "DESC"),
    "active": ("fleet_active", "DESC"),
    "tto": ("median_days_to_operational", "ASC"),
    "station_keeping": ("p50_station_keeping_km", "ASC"),
    "sk_share": ("station_keeping_share_pct", "DESC"),
    "decayed_share": ("decayed_share_pct", "DESC"),
    "lifetime": ("median_lifetime_years", "DESC"),
    "compliance": ("disposal_compliance_pct", "DESC"),
    "coverage": ("gp_coverage_pct", "DESC"),
    "name": ("name", "ASC"),
}


def _order_by(sort: str, direction: str | None) -> tuple[str, str]:
    """The ORDER BY fragment for a sort key, in its natural direction unless one is given.

    Returns (fragment, direction) so the payload can echo the direction actually applied."""
    spec = _SORTS.get(sort)
    if spec is None:
        raise HTTPException(status_code=422, detail=f"sort must be one of {sorted(_SORTS)}")
    column, natural = spec
    applied = (direction or natural).upper()
    if applied not in ("ASC", "DESC"):
        raise HTTPException(status_code=422, detail="dir must be 'asc' or 'desc'")
    return f"{column} {applied} NULLS LAST", applied.lower()

# Provenance metrics: per-satellite value column + cohort filter over v_bus_sat. The "of" note
# says which denominator the metric uses, so receipts are self-describing.
_PROVENANCE_METRICS = {
    "fleet": ("canonical_status", "TRUE", "all attributed payloads"),
    "on_orbit": ("canonical_status", "canonical_status <> 'DECAYED'", "latest status not DECAYED"),
    "active": ("canonical_status", "canonical_status = 'ACTIVE'", "latest status ACTIVE"),
    "decayed_share": ("canonical_status", "canonical_status = 'DECAYED'", "latest status DECAYED"),
    "lifetime": (
        "lifetime_days", "lifetime_days IS NOT NULL",
        "decayed payloads with launch and decay dates; value is lifetime in days",
    ),
    "tto": (
        "days_to_operational",
        "days_to_operational IS NOT NULL AND tto_shell_n >= 3",
        "LEO payloads tracked from launch to arrival and for at least 90 days, in shells with >= 3 "
        "members; value is days from launch",
    ),
    "station_keeping": (
        "sk_median_stddev_km", "sk_median_stddev_km IS NOT NULL",
        "ACTIVE payloads with GP history; value is median 30-day rolling sma stddev (km)",
    ),
    "sk_share": (
        "sk_median_stddev_km", "sk_median_stddev_km IS NOT NULL",
        "ACTIVE payloads with GP history; station-keeping when value <= 0.100 km",
    ),
    "compliance": (
        "disposal_compliant", "disposal_compliant IS NOT NULL",
        "retired payloads last seen ACTIVE at least 5 years ago",
    ),
    "coverage": (
        "gp_days", "gp_days > 0",
        "payloads with at least one day in the sat_daily behavior aggregate",
    ),
}

METHODOLOGY = {
    "version": METHODOLOGY_VERSION,
    "updated_at": METHODOLOGY_UPDATED,
    "title": "Bus benchmarks methodology",
    "doc_url": METHODOLOGY_DOC_URL,
    "purpose": (
        "An independent, provenance-tracked performance scoreboard for satellite buses "
        "(spacecraft platforms) by manufacturer and bus model, computed from public catalog "
        "and orbital element data."
    ),
    "data_sources": [
        {
            "name": "GCAT satcat (Jonathan McDowell)",
            "role": "bus model and manufacturer attribution per object",
            "url": "https://planet4589.org/space/gcat/",
        },
        {
            "name": "GCAT orgs",
            "role": "manufacturer org codes resolved to organizations, with parent hierarchy",
            "url": "https://planet4589.org/space/gcat/data/tables/orgs.html",
        },
        {
            "name": "GP element history (Space-Track / CelesTrak)",
            "role": "orbital behavior: station-keeping and orbit raising",
            "url": "https://celestrak.org/NORAD/elements/",
        },
    ],
    "inclusion": (
        "Payload objects only (GCAT object type P*), attributed via the identity graph "
        "crosswalk. Rocket stages and debris are excluded even where GCAT records a platform."
    ),
    "cohort_minimum": 5,
    "attribution": [
        "Manufacturer codes resolve against the latest GCAT orgs snapshot.",
        "Co-manufactured objects (A/B) attribute to the first-listed (prime) org; the full "
        "code list is preserved.",
        "Parent rollup follows the GCAT org Parent chain upward only through business-class "
        "(Class B) orgs, so plant-level subsidiaries roll up to their corporate group while "
        "state design bureaus do not collapse into ministries or space agencies.",
        "One curated override: SPXS (SpaceX Seattle) rolls up to SPX (SpaceX); rows using it "
        "carry rollup_source 'gcat_orgs+override'.",
        "Curated aliases (identity/manufacturer_aliases.yml) join sibling GCAT codes that are "
        "one company (NPOPM, NPOPMR and RESH publish as one ISS Reshetnev / NPO PM cohort; "
        "LAC joins LM as Lockheed Martin), fold successive names of one bus platform "
        "(FS-1300 and LS-1300 into SSL-1300), and correct GCAT short-name typos and "
        "truncations at display only. Rows resolved this way carry rollup_source "
        "'curated_alias'; retired slugs redirect permanently.",
        "Bus strings are normalized: whitespace collapsed, GCAT's trailing '?' uncertainty "
        "marker stripped and recorded, placeholder values dropped, casing variants collapsed "
        "to the most common spelling. Distinct variants (Starlink V2M vs V2MO) stay distinct.",
    ],
    "metrics": [
        {
            "key": "fleet",
            "label": "Fleet size",
            "definition": "Cataloged payloads attributed to the group; on-orbit means latest "
                          "canonical status is not DECAYED; active means status ACTIVE.",
            "source": "v_bus_benchmarks_* (fleet_total, fleet_on_orbit, fleet_active)",
        },
        {
            "key": "tto",
            "label": "Median time to operational",
            "definition": "Days from launch to the first of 7 observed days in a row within 15 km "
                          "of the constellation shell median sma, per v_time_to_operational. Only "
                          "satellites first seen at most 14 days after launch, tracked for at "
                          "least 90 days and seen in the week before they arrived count, each "
                          "measured to the highest orbit it has held for 30 days; cohort "
                          "restricted to shells with at least 3 members. A group with no value "
                          "has no satellite that qualifies.",
            "source": "v_time_to_operational (SPEC 7.2), rolled up per group",
        },
        {
            "key": "sk_share",
            "label": "Station-keeping share",
            "definition": "Share of behavior-observed ACTIVE payloads whose median 30-day "
                          "rolling sma stddev is at most 0.100 km, i.e. the orbit is actively "
                          "held rather than drifting.",
            "source": "v_station_keeping_30d (SPEC 7.1), per-satellite medians",
        },
        {
            "key": "station_keeping",
            "label": "Station-keeping tightness (p50)",
            "definition": "Cohort median of per-satellite median 30-day rolling sma stddev, in "
                          "km. Lower is tighter.",
            "source": "v_station_keeping_30d (SPEC 7.1)",
        },
        {
            "key": "decayed_share",
            "label": "Decayed share and median lifetime",
            "definition": "Share of the attributed fleet whose latest status is DECAYED, and "
                          "the median launch-to-decay lifetime (years) over decayed payloads "
                          "with both dates. Survivors are censored, not counted as zero. "
                          "Satellites released from the ISS are left out, because the catalogs "
                          "give them the station's launch date.",
            "source": "satellite + satellite_status_history via v_bus_sat",
        },
        {
            "key": "compliance",
            "label": "Post-mission disposal (5-year rule)",
            "definition": "Share of retired payloads in low Earth orbit that reentered within "
                          "5 years of last observed ACTIVE status (the FCC-style rule in "
                          "v_deorbit_compliance). "
                          "A satellite is judged only once those 5 years are over, and the "
                          "status history starts in July 2026, so no group has a value before "
                          "July 2031; n is always reported.",
            "source": "v_deorbit_compliance (SPEC 7.3)",
        },
        {
            "key": "coverage",
            "label": "GP coverage",
            "definition": "Share of the attributed fleet with at least one day of GP behavior "
                          "data in sat_daily. All behavior metrics are computed only over this "
                          "observed slice, which is LEO-biased.",
            "source": "sat_daily continuous aggregate",
        },
    ],
    "limitations": [
        "GP behavior observability is LEO-biased: the element history backfill covers LEO "
        "far better than GEO/MEO, so behavior metrics under-represent GEO manufacturers.",
        "GCAT bus and manufacturer attribution is itself incomplete and sometimes uncertain "
        "('?' markers); uncertainty flags are preserved per satellite.",
        "Survivorship effects: lifetime medians are computed over decayed objects only.",
        "Ambiguous bus variants exist; normalization collapses casing but never merges "
        "genuinely distinct variants.",
        "Generic form-factor entries (Cubesat 3U and similar) aggregate many unrelated "
        "vehicles and are labeled by their most common manufacturer.",
        "Time to operational needs the whole climb on record. The orbital history starts in July "
        "2026 for most fleets and a year earlier for eight of them, so satellites launched before "
        "that have no value. One that is raised again later is measured to the higher orbit.",
        "The monthly snapshots of July to November 2026 leave out satellites cataloged from "
        "number 100000 on, because GCAT lists those in a second file that was not loaded here "
        "until 14 November 2026. Frozen months are not rewritten.",
    ],
    "provenance_guarantee": (
        "Every number is traceable to source rows: each attribution carries (source, "
        "source_key = GCAT jcat, ingest_run_id) plus the claim table's records, and the "
        "per-metric provenance endpoint returns the exact constituent satellites behind any "
        "headline value."
    ),
    "correction_channel": CORRECTION_CHANNEL,
    "refresh": REFRESH,
}


def _group_spec(group: str) -> dict:
    spec = _GROUPS.get(group)
    if spec is None:
        raise HTTPException(status_code=422, detail=f"group must be one of {sorted(_GROUPS)}")
    return spec


def _called(cur, q: str) -> dict[str, str]:
    """The makers that a search finds by a name which the board does not list, each with that name:
    "Hughes" stands there as HEC."""
    cur.execute(
        "SELECT m.slug, m.listed, org.* FROM (SELECT manufacturer_slug AS slug, "
        "min(manufacturer_name) AS listed, min(manufacturer_group_code) AS code "
        "FROM satellite_bus WHERE manufacturer_slug IS NOT NULL GROUP BY 1) m "
        f"{ORG_JOIN.format(code='m.code')}"
    )
    found = {}
    for org in cur.fetchall():
        listed = org["listed"]
        names = [n for n in (listed, *company_names(listed, org)) if q.casefold() in n.casefold()]
        if names and names[0] != listed:
            found[org["slug"]] = names[0]
    return found


def leaderboard_rows(
    db, group: str, sort: str, min_n: int, limit: int, offset: int, q: str | None = None,
    state: str = "all", direction: str | None = None,
) -> dict:
    """Shared by the router and the MCP server. Returns {rows, total, group, sort, dir, min_n}.

    state='anchored' aggregates over anchored joins only, excluding provisional_slot rows.
    The default includes everything: provisional fleets are the newest and most interesting
    cohort, so they stay visible with their provisional_n flag rather than being withheld.
    direction reverses a sort key's natural order ('asc' or 'desc'); None keeps it.
    A row that a search found by a maker's name in full has that name (found_as). A search that
    finds nothing says how many the other board has (elsewhere).
    """
    _group_spec(group)
    order, applied_dir = _order_by(sort, direction)
    if state not in ("all", "anchored"):
        raise HTTPException(status_code=422, detail="state must be 'all' or 'anchored'")
    q = (q or "").strip()
    params: dict = {"min_n": min_n, "limit": limit, "offset": offset}
    if q:
        params["q"] = "%" + q.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_") + "%"

    def board(kind: str) -> str:
        slug_col, name_col = _GROUPS[kind]["slug_col"], _GROUPS[kind]["name_col"]
        view = _GROUPS[kind]["view"] + ("_anchored" if state == "anchored" else "")
        rows = (f"SELECT v.*, v.{slug_col} AS slug, v.{name_col} AS name "
                f"FROM {view} v WHERE v.fleet_total >= %(min_n)s")
        if q:
            rows += f" AND (v.{name_col} ILIKE %(q)s OR v.{slug_col} ILIKE %(q)s"
            rows += " OR v.manufacturer_slug = ANY(%(called)s))" if kind == "manufacturer" else ")"
        return rows

    with db.cursor() as cur:
        called = _called(cur, q) if q else {}
        params["called"] = list(called)

        def count(kind: str) -> int:
            cur.execute(f"SELECT count(*) AS total FROM ({board(kind)}) t", params)
            return cur.fetchone()["total"]

        total = count(group)
        cur.execute(f"{board(group)} ORDER BY {order}, slug LIMIT %(limit)s OFFSET %(offset)s", params)
        rows = cur.fetchall()
        if group == "manufacturer":
            rows = [row | {"found_as": called.get(row["slug"])} for row in rows]
        other = "bus" if group == "manufacturer" else "manufacturer"
        elsewhere = {"group": other, "total": count(other)} if q and not total else None
    return {"rows": rows, "total": total, "group": group, "sort": sort, "dir": applied_dir,
            "min_n": min_n, "state": state, "elsewhere": elsewhere}


def _find_group(db, slug: str, kind: str | None) -> tuple[str, dict, str | None] | None:
    """Resolve a slug to (kind, benchmark row, aliased_from); manufacturers win ties.

    When an attribution rule merges a cohort into another, its slug retires but stays a
    published URL, so a direct miss falls back to benchmark_slug_alias and serves the surviving
    cohort with aliased_from naming the slug the caller actually asked for. Direct hits always
    win, so a stale alias row can never shadow a live cohort.
    """
    kinds = [kind] if kind in _GROUPS else ["manufacturer", "bus"]
    with db.cursor() as cur:
        for k in kinds:
            spec = _GROUPS[k]
            cur.execute(
                f"SELECT v.*, v.{spec['slug_col']} AS slug, v.{spec['name_col']} AS name "
                f"FROM {spec['view']} v WHERE v.{spec['slug_col']} = %(slug)s",
                {"slug": slug},
            )
            row = cur.fetchone()
            if row is not None:
                return k, row, None
        for k in kinds:
            spec = _GROUPS[k]
            cur.execute(
                f"SELECT v.*, v.{spec['slug_col']} AS slug, v.{spec['name_col']} AS name "
                f"FROM benchmark_slug_alias a "
                f"JOIN {spec['view']} v ON v.{spec['slug_col']} = a.new_slug "
                f"WHERE a.kind = %(kind)s AND a.old_slug = %(slug)s",
                {"kind": k, "slug": slug},
            )
            row = cur.fetchone()
            if row is not None:
                return k, row, slug
    return None


def _find_archived(db, slug: str, kind: str | None) -> tuple[str, dict, dict] | None:
    """The last archived snapshot for a slug that no longer resolves live.

    A published cohort can stop resolving without merging into anything: the underlying objects
    can be reclassified out of the inclusion rule (Bus Benchmarks is payloads-only, so a
    spacecraft the catalogs disagree about can move to ROCKET_BODY and take its whole cohort with
    it), or a cohort can fall out of attribution entirely. benchmark_slug_alias cannot express
    that, because an alias needs a survivor to point at and there is none.

    Leaving those URLs to 404 would break the property the monthly archive exists to create: that
    a published figure stays citable. So the archive answers. The snapshot is immutable and
    insert-only, which is exactly what makes it safe to serve as history: it is what we published,
    unchanged, not a reconstruction.

    Returns (kind, benchmark, archive_meta). The benchmark is rebuilt from the snapshot's metrics
    blob plus the slug and display name, so it is shape-compatible with a live row.
    """
    kinds = [kind] if kind in _GROUPS else ["manufacturer", "bus"]
    with db.cursor() as cur:
        for k in kinds:
            cur.execute(
                "SELECT snapshot_month, display_name, metrics, methodology_version "
                "FROM bus_benchmark_snapshots WHERE kind = %(kind)s AND slug = %(slug)s "
                "ORDER BY snapshot_month DESC LIMIT 1",
                {"kind": k, "slug": slug},
            )
            row = cur.fetchone()
            if row is None:
                continue
            benchmark = dict(row["metrics"] or {})
            benchmark["slug"] = slug
            benchmark["name"] = row["display_name"]
            benchmark[_GROUPS[k]["slug_col"]] = slug
            benchmark[_GROUPS[k]["name_col"]] = row["display_name"]
            meta = {
                "last_published_month": row["snapshot_month"].isoformat()
                if hasattr(row["snapshot_month"], "isoformat") else str(row["snapshot_month"]),
                "methodology_version": row["methodology_version"],
            }
            return k, benchmark, meta
    return None


def _retired_payload(k: str, slug: str, benchmark: dict, meta: dict) -> dict:
    """A retired cohort's page: the archived figures, and an unambiguous statement of what they are.

    The live sections come back empty rather than reconstructed. Constituents, orgs, the satellite
    sample and the provenance receipts all read live tables by slug, and for a cohort that no
    longer resolves they would either be empty or, worse, silently pick up whatever occupies those
    identifiers now. An honest empty beats a plausible wrong, which is the same rule the extraction
    layer follows.
    """
    return {
        "kind": k,
        "benchmark": benchmark,
        "full_name": None,
        "constituents": [],
        "orgs": [],
        "satellites_sample": [],
        "participation": None,
        "pending_applications": None,
        "provenance": None,
        "also_exists_as": None,
        "aliased_from": None,
        "retired": {
            "is_retired": True,
            "last_published_month": meta["last_published_month"],
            "methodology_version": meta["methodology_version"],
            "explanation": (
                "This cohort was published in the monthly archive and no longer resolves to a "
                "live cohort, and it did not merge into another cohort, so there is no survivor "
                "to redirect to. The figures below are the last archived snapshot exactly as "
                "published, and they are not current. A cohort leaves the live views when its "
                "objects stop meeting the inclusion rule, most often because a cross-catalog "
                "disagreement moves an object out of the payload-only scope, or when attribution "
                "changes. Live sections are empty rather than reconstructed."
            ),
        },
        "correction_channel": CORRECTION_CHANNEL,
    }


def constituents(cur, kind: str, slug: str) -> list[dict]:
    """A maker's bus models, or the makers of a bus model, the largest fleet first."""
    if kind == "manufacturer":
        cur.execute(
            "SELECT bus_slug AS slug, bus_model AS name, count(*) AS fleet_total, "
            "count(*) FILTER (WHERE canonical_status <> 'DECAYED') AS fleet_on_orbit "
            "FROM v_bus_sat WHERE manufacturer_slug = %(slug)s AND bus_slug IS NOT NULL "
            "GROUP BY 1, 2 ORDER BY fleet_total DESC, slug",
            {"slug": slug},
        )
    else:
        cur.execute(
            "SELECT manufacturer_slug AS slug, manufacturer_name AS name, "
            "count(*) AS fleet_total, "
            "count(*) FILTER (WHERE canonical_status <> 'DECAYED') AS fleet_on_orbit "
            "FROM v_bus_sat WHERE bus_slug = %(slug)s AND manufacturer_slug IS NOT NULL "
            "GROUP BY 1, 2 ORDER BY fleet_total DESC, slug",
            {"slug": slug},
        )
    return cur.fetchall()


# "Boeing Company", "OHB System AG": what a company is in law, at the end of its name
_FORM = re.compile(r"(?:[\s,]+(?:inc|corp|corporation|co|company|ltd|limited|llc|plc|gmbh|ag|se|sa|sas|spa"
                   r"|srl|bv|nv|ab|as|oy|pty|pte)\b\.?)+\Z", re.IGNORECASE)


# GCAT's placeholders for a maker that it does not know: "Unknown (US)", UNKUS
_UNNAMED = re.compile(r"Unknown( \([\w-]+\))?")


def unnamed(name: str | None) -> bool:
    """Whether that is no maker's name. web/src/seo.ts asks the same."""
    return bool(name and _UNNAMED.fullmatch(name))


def full_name(cur, benchmark: dict) -> str | None:
    """A maker's name in full, which its page has beside the short one that the boards list: "HEC"
    says little. None where that tells nothing more, and for a bus model."""
    code, short = benchmark.get("manufacturer_group_code"), benchmark["name"]
    if not code or unnamed(short):
        return None
    cur.execute("SELECT org.short_name, org.name, org.e_name FROM (SELECT %s::text AS code) c "
                f"{ORG_JOIN.format(code='c.code')}", (code,))
    full = next(iter(company_names(short, cur.fetchone())), short)
    return None if norm_name(_FORM.sub("", full)) == norm_name(short) else full


def detail_payload(db, slug: str, kind: str | None = None) -> dict:
    found = _find_group(db, slug, kind)
    if found is None:
        # Live miss and no alias: a published slug may still be answerable from the archive.
        archived = _find_archived(db, slug, kind)
        if archived is not None:
            ak, abenchmark, ameta = archived
            return _retired_payload(ak, slug, abenchmark, ameta)
        raise HTTPException(status_code=404, detail="no manufacturer or bus with that slug")
    k, benchmark, aliased_from = found
    if aliased_from is not None:
        slug = benchmark["slug"]  # constituents/receipts read the surviving cohort
    slug_col = _GROUPS[k]["slug_col"]

    with db.cursor() as cur:
        parts = constituents(cur, k, slug)
        in_full = full_name(cur, benchmark)
        orgs = []
        if k == "manufacturer":
            cur.execute(
                "SELECT o.*, org.short_name, org.name, org.e_name FROM ("
                "SELECT manufacturer_code AS code, manufacturer_org_name AS org_name, "
                "       rollup_source, count(*) AS fleet_total "
                "FROM v_bus_sat WHERE manufacturer_slug = %(slug)s "
                "GROUP BY 1, 2, 3 ORDER BY fleet_total DESC, code LIMIT 15) o "
                f"{ORG_JOIN.format(code='o.code')} ORDER BY o.fleet_total DESC, o.code",
                {"slug": slug},
            )
            orgs = cur.fetchall()
            for org in orgs:  # "LMSC" beside the code LMSC says nothing
                own = {key: org.pop(key) for key in ("short_name", "name", "e_name")}
                org["org_name"] = next(iter(company_names(org["org_name"], own)), None)

        cur.execute(
            f"SELECT satellite_id, norad_id, cospar_id, canonical_name, canonical_status, "
            f"       launch_date, bus_model, manufacturer_name, gp_days, sk_median_stddev_km, "
            f"       days_to_operational, lifetime_days, "
            f"       source, source_key, ingest_run_id, rollup_source, "
            f"       bus_uncertain, manufacturer_uncertain "
            f"FROM v_bus_sat WHERE {slug_col} = %(slug)s "
            f"ORDER BY (canonical_status = 'ACTIVE') DESC, gp_days DESC, norad_id NULLS LAST "
            f"LIMIT 20",
            {"slug": slug},
        )
        satellites_sample = cur.fetchall()

        cur.execute(
            f"SELECT max(sb.ingest_run_id) AS ingest_run_id, max(sb.built_at) AS built_at, "
            f"       count(*) FILTER (WHERE sb.bus_uncertain OR sb.manufacturer_uncertain) "
            f"           AS uncertain_n "
            f"FROM satellite_bus sb JOIN v_bus_sat v USING (satellite_id) "
            f"WHERE v.{slug_col} = %(slug)s",
            {"slug": slug},
        )
        prov = cur.fetchone()

        participation = None
        if k == "manufacturer":
            # Additive-only participation metric (methodology v1.6): fleet_total stays
            # prime-position-only; this counts every satellite where the cohort holds ANY
            # position in GCAT's joint-build string. Detail payload only, by design: never on
            # the leaderboard, never in frozen snapshots, never a sort key.
            cur.execute(
                "SELECT count(*) AS participated, "
                "       count(*) FILTER (WHERE position > 1) AS co_builder "
                "FROM satellite_manufacturer_credit WHERE manufacturer_slug = %(slug)s",
                {"slug": slug},
            )
            part = cur.fetchone()
            participation = {
                "participated_total": part["participated"],
                "co_builder_credits": part["co_builder"],
                "note": (
                    "fleet_total credits the prime (first-listed) builder only; "
                    "participated_total additionally counts joint builds where this "
                    "manufacturer holds a non-first position"
                ),
                "receipts": f"/api/buses/{slug}/provenance?metric=fleet&role=participated",
            }

        pending_applications = None
        if k == "manufacturer":
            # Forward signal (methodology v1.7, informational): pending FCC applications
            # filed by this cohort's own corporate group, joined by curated applicant FRN.
            # Applicant is not builder in general, so operator-only cohorts stay null-signal
            # rather than inheriting their customers' filings.
            cur.execute(
                """
                SELECT count(*) AS pending_n, max(p.date_filed) AS latest_filed
                FROM v_fcc_pending_applications p
                JOIN fcc_applicant_link l ON l.frn = p.applicant_frn
                WHERE l.manufacturer_slug = %(slug)s
                """,
                {"slug": slug},
            )
            pend = cur.fetchone()
            if pend["pending_n"] > 0:
                cur.execute(
                    """
                    SELECT p.file_number, p.date_filed, p.satellite_name,
                           p.applicant_name, left(p.description, 200) AS description
                    FROM v_fcc_pending_applications p
                    JOIN fcc_applicant_link l ON l.frn = p.applicant_frn
                    WHERE l.manufacturer_slug = %(slug)s
                    ORDER BY p.date_filed DESC, p.file_number LIMIT 3
                    """,
                    {"slug": slug},
                )
                sample = cur.fetchall()
                pending_applications = {
                    "pending_n": pend["pending_n"],
                    "latest_filed": pend["latest_filed"],
                    "sample": sample,
                    "note": (
                        "pending FCC applications filed by this manufacturer's own corporate "
                        "group (curated applicant identity); informational, not a benchmark "
                        "metric"
                    ),
                    "receipts": f"/api/filings/pending?applicant_slug={slug}",
                }

    total = benchmark["fleet_total"]
    provenance = {
        "source": "gcat",
        "ingest_run_id": prov["ingest_run_id"],
        "built_at": prov["built_at"],
        "uncertain_attributions": prov["uncertain_n"],
        "methodology_version": METHODOLOGY_VERSION,
        "metric_coverage": {
            "gp_behavior": {"n": benchmark["gp_n"], "of": total},
            "station_keeping": {"n": benchmark["sk_n"], "of": total},
            "time_to_operational": {"n": benchmark["tto_n"], "of": total},
            "lifetime": {"n": benchmark["lifetime_n"], "of": benchmark["decayed_count"]},
            # Of the whole fleet: a satellite that died in orbit gets a verdict too.
            "disposal": {"n": benchmark["disposal_n"], "of": total},
        },
        "receipts": f"/api/buses/{slug}/provenance?metric=fleet",
    }
    return {
        "kind": k,
        "benchmark": benchmark,
        "full_name": in_full,
        "constituents": parts,
        "orgs": orgs,
        "satellites_sample": satellites_sample,
        "participation": participation,
        "pending_applications": pending_applications,
        "provenance": provenance,
        "also_exists_as": _other_kind(db, slug, k),
        # Set when the requested slug was retired by a cohort merge: the payload served is the
        # surviving cohort, and this names the slug the caller actually asked for.
        "aliased_from": aliased_from,
        "correction_channel": CORRECTION_CHANNEL,
    }


def _other_kind(db, slug: str, resolved_kind: str) -> dict | None:
    """The cohort of the OTHER kind that shares this slug, if one exists.

    Manufacturer and bus models share a single /buses/{slug} namespace and 29 slugs already
    collide, with manufacturers winning by default. Without this the losing cohort is addressable
    only by a reader who already knows to append ?kind=bus, so the ARROW bus model and its 666
    satellites had no reachable page while a 3-satellite manufacturer of the same name did. The
    resolution order is deliberately unchanged, because changing it would relocate published
    URLs; what changes is that the shadowed cohort is now discoverable from the page shadowing it.
    """
    other = "bus" if resolved_kind == "manufacturer" else "manufacturer"
    spec = _GROUPS[other]
    with db.cursor() as cur:
        cur.execute(
            f"SELECT v.{spec['name_col']} AS name, v.fleet_total "
            f"FROM {spec['view']} v WHERE v.{spec['slug_col']} = %(slug)s",
            {"slug": slug},
        )
        row = cur.fetchone()
    if row is None:
        return None
    return {
        "kind": other,
        "slug": slug,
        "name": row["name"],
        "fleet_total": row["fleet_total"],
        "url": f"/api/buses/{slug}?kind={other}",
    }


def provenance_rows(db, slug: str, metric: str, kind: str | None,
                    limit: int, offset: int, role: str = "prime") -> dict:
    found = _find_group(db, slug, kind)
    if found is None:
        raise HTTPException(status_code=404, detail="no manufacturer or bus with that slug")
    k, benchmark, aliased_from = found
    if aliased_from is not None:
        slug = benchmark["slug"]  # receipts must reconcile against the surviving cohort
    spec = _PROVENANCE_METRICS.get(metric)
    if spec is None:
        raise HTTPException(
            status_code=422, detail=f"metric must be one of {sorted(_PROVENANCE_METRICS)}")
    value_col, row_filter, cohort_note = spec
    slug_col = _GROUPS[k]["slug_col"]

    if role == "participated":
        # Participation receipts reconcile against participated_total the same way prime
        # receipts reconcile against fleet_total: count(rows) == the headline, exactly. The
        # role only widens the cohort (any credited position, via the bridge table); it is a
        # fleet-membership claim, so behavior metrics stay prime-only.
        if k != "manufacturer":
            raise HTTPException(
                status_code=422, detail="role=participated applies to manufacturer cohorts")
        if metric != "fleet":
            raise HTTPException(
                status_code=422, detail="role=participated supports metric=fleet only")
        cohort_note = "all payloads where this manufacturer holds any credited build position"
        base = (
            f"SELECT v.satellite_id, v.norad_id, v.cospar_id, v.canonical_name, "
            f"       v.canonical_status, v.{value_col} AS value, v.bus_model, "
            f"       v.manufacturer_name, v.source, v.source_key, v.ingest_run_id, "
            f"       v.rollup_source, v.bus_raw, v.manufacturer_raw, v.bus_uncertain, "
            f"       v.manufacturer_uncertain, "
            f"       c.position AS credit_position, c.arity AS credit_arity "
            f"FROM v_bus_sat v "
            f"JOIN satellite_manufacturer_credit c ON c.satellite_id = v.satellite_id "
            f"WHERE c.manufacturer_slug = %(slug)s AND ({row_filter})"
        )
    else:
        base = (
            f"SELECT satellite_id, norad_id, cospar_id, canonical_name, canonical_status, "
            f"       {value_col} AS value, bus_model, manufacturer_name, "
            f"       source, source_key, ingest_run_id, rollup_source, "
            f"       bus_raw, manufacturer_raw, bus_uncertain, manufacturer_uncertain "
            f"FROM v_bus_sat WHERE {slug_col} = %(slug)s AND ({row_filter})"
        )
    with db.cursor() as cur:
        cur.execute(f"SELECT count(*) AS total FROM ({base}) t", {"slug": slug})
        total = cur.fetchone()["total"]
        cur.execute(
            f"{base} ORDER BY norad_id NULLS LAST, satellite_id "
            f"LIMIT %(limit)s OFFSET %(offset)s",
            {"slug": slug, "limit": limit, "offset": offset},
        )
        rows = cur.fetchall()
    return {
        "kind": k,
        "slug": slug,
        "name": benchmark["name"],
        "metric": metric,
        "role": role,
        "cohort": cohort_note,
        "rows": rows,
        "total": total,
        "methodology_version": METHODOLOGY_VERSION,
    }


def history_rows(db, slug: str, kind: str | None = None) -> dict:
    kinds = [kind] if kind in _GROUPS else ["manufacturer", "bus"]
    with db.cursor() as cur:
        for k in kinds:
            cur.execute(
                "SELECT snapshot_month, display_name, metrics, methodology_version, created_at "
                "FROM bus_benchmark_snapshots WHERE kind = %(kind)s AND slug = %(slug)s "
                "ORDER BY snapshot_month",
                {"kind": k, "slug": slug},
            )
            rows = cur.fetchall()
            if rows:
                # A retired slug's frozen series ends at the merge; continued_as names the
                # surviving slug whose series carries on, so the level break is explainable.
                cur.execute(
                    "SELECT new_slug FROM benchmark_slug_alias "
                    "WHERE kind = %(kind)s AND old_slug = %(slug)s",
                    {"kind": k, "slug": slug},
                )
                alias = cur.fetchone()
                return {
                    "kind": k,
                    "slug": slug,
                    "snapshots": rows,
                    "continued_as": alias["new_slug"] if alias else None,
                }
    # No month of its own: a cohort that is new since the last one was frozen, or a slug that was
    # merged into another one before any was.
    if found := _find_group(db, slug, kind):
        kind, live, retired = found
        return {"kind": kind, "slug": slug, "snapshots": [],
                "continued_as": live["slug"] if retired else None}
    raise HTTPException(status_code=404, detail="no snapshots for that slug")


@router.get("")
def leaderboard(
    db=Depends(get_db),
    group: str = Query("manufacturer"),
    sort: str = Query("fleet"),
    min_n: int = Query(5, ge=1, le=100000),
    limit: int = Query(100, ge=1, le=200),
    offset: int = Query(0, ge=0, le=1_000_000),
    q: str | None = Query(None, max_length=80),
    state: str = Query("all", pattern="^(all|anchored)$"),
    dir: str | None = Query(None, pattern="^(asc|desc)$"),
):
    return leaderboard_rows(db, group, sort, min_n, limit, offset, q, state, dir)


# Static path routes must be declared before /{slug} so they win the route match.
@router.get("/methodology")
def methodology():
    return METHODOLOGY


@router.get("/history/{slug}")
def history(slug: str, db=Depends(get_db), kind: str | None = Query(None)):
    return history_rows(db, slug, kind)


@router.get("/{slug}")
def detail(slug: str, db=Depends(get_db), kind: str | None = Query(None)):
    return detail_payload(db, slug, kind)


@router.get("/{slug}/provenance")
def provenance(
    slug: str,
    db=Depends(get_db),
    metric: str = Query("fleet"),
    kind: str | None = Query(None),
    limit: int = Query(50, ge=1, le=500),
    offset: int = Query(0, ge=0, le=1_000_000),
    role: str = Query("prime", pattern="^(prime|participated)$"),
):
    return provenance_rows(db, slug, metric, kind, limit, offset, role)
