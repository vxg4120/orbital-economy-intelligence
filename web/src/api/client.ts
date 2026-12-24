/* =============================================================================
   API client. Real mode: fetch JSON from the FastAPI service under /api
   (dev-proxied to :8600, or same-origin when the SPA is served from web/dist).
   Mock mode (VITE_API_MOCK=1): resolve every request from the JSON fixtures in
   ./fixtures — no network — so the SPA is fully explorable before the API is up.

   The mock router mirrors the spec's query semantics (search matching, LIMIT/
   OFFSET pagination + total, id lookup) so views exercise the same code paths.
   ============================================================================= */

import type {
  DocketResponse,
  FilingsMethodology,
  AuditSummary,
  BusDetail,
  BusesResponse,
  BusGroup,
  BusHistory,
  BusMethodology,
  BusProvenanceResponse,
  BusRow,
  BusSort,
  ChangesResponse,
  CongestionResponse,
  EnvironmentResponse,
  FilingDocumentsResponse,
  FleetSatellite,
  PendingFilingsResponse,
  LifeTrack,
  NightResponse,
  NightsResponse,
  OperatorDetail,
  OperatorRow,
  OperatorSort,
  OperatorsResponse,
  Paginated,
  ReachabilityPassesResponse,
  ReachabilityResponse,
  ReachabilityRf,
  ReviewCaseDetail,
  ReviewCaseRow,
  ReviewCasesResponse,
  ReviewNextResponse,
  ReviewOnly,
  ReviewStats,
  ReviewStratum,
  SatelliteDetail,
  SatelliteSummary,
  SearchResponse,
  Stats,
  StatusConflictRow,
  StarlinkResponse,
  StoriesResponse,
  UpcomingReentries,
  DecayConflictRow,
  StaleOwnerRow,
  Verdict,
  VerdictResponse,
  VerdictSubmit,
} from "./types";

import statsFixture from "./fixtures/stats.json";
import searchFixture from "./fixtures/search.json";
import satelliteFixture from "./fixtures/satellite.json";
import conflictsStatusFixture from "./fixtures/conflicts_status.json";
import conflictsDecayFixture from "./fixtures/conflicts_decay.json";
import conflictsStaleFixture from "./fixtures/conflicts_stale.json";
import operatorsFixture from "./fixtures/operators.json";
import operatorDetailFixture from "./fixtures/operator_detail.json";
import operatorFleetFixture from "./fixtures/operator_fleet.json";
import congestionFixture from "./fixtures/congestion.json";
import environmentFixture from "./fixtures/environment.json";
import filingsFixture from "./fixtures/filings.json";
import filingDocumentsFixture from "./fixtures/filing_documents.json";
import filingDocketFixture from "./fixtures/filing_docket.json";
import filingsMethodologyFixture from "./fixtures/filings_methodology.json";
import reviewCasesFixture from "./fixtures/review_cases.json";
import trackFixture from "./fixtures/track.json";
import auditFixture from "./fixtures/audit_summary.json";
import busesFixture from "./fixtures/buses.json";
import busDetailFixture from "./fixtures/bus_detail.json";
import busMethodologyFixture from "./fixtures/bus_methodology.json";
import busProvenanceFixture from "./fixtures/bus_provenance.json";
import busHistoryFixture from "./fixtures/bus_history.json";
import reachabilityFixture from "./fixtures/reachability.json";
import reachabilityPassesFixture from "./fixtures/reachability_passes.json";
import storiesFixture from "./fixtures/stories.json";
import changesFixture from "./fixtures/changes.json";
import nightsFixture from "./fixtures/nights.json";
import starlinkFixture from "./fixtures/starlink.json";
import upcomingReentriesFixture from "./fixtures/reentries_upcoming.json";

import { naturalDir, type SortDir } from "../lib/busSort";
import { whileHere } from "../lib/leaving";
import { operatorName } from "../lib/stories";

export const MOCK = import.meta.env.VITE_API_MOCK === "1";

export class ApiError extends Error {
  constructor(
    message: string,
    readonly status: number,
  ) {
    super(message);
    this.name = "ApiError";
  }
}

/* ---- real transport ------------------------------------------------------- */
/** Upper bound on any GET. A request the API never answers (a cold cache warming a
    multi-second aggregate, a dropped connection) would otherwise leave the view on its
    loading state with no way out; past this the caller's Async state shows the error with a
    Retry control. Generous, because the slowest honest answers (a cold /api/stats) take ~10 s. */
export const REQUEST_TIMEOUT_MS = 30_000;

declare global {
  interface Window {
    /** What the page has asked for before any script of the app was there, by address. */
    firstData?: Record<string, Promise<Response>>;
  }
}

/** How long after the start of the visit an answer to that is still taken, in milliseconds. */
const FIRST_DATA_MS = 60_000;

/** fetch, or the answer to the same request if the page has sent it ahead (api/first_paint.py). An
    answer is good for one time: whoever asks again wants to know what holds now. */
function ask(url: string, init: RequestInit): Promise<Response> {
  const sent = typeof window === "undefined" ? undefined : window.firstData?.[url];
  if (!sent) return fetch(url, init);
  delete window.firstData![url];
  if (performance.now() > FIRST_DATA_MS) return fetch(url, init);
  // lost on the way, as on a phone between two cells: as if it had never been sent
  return sent.catch(() => fetch(url, init));
}

const realGet = <T,>(path: string, params?: Record<string, string | number>): Promise<T> =>
  whileHere(
    () => getOnce<T>(path, params),
    (error) => error instanceof ApiError && error.status >= 400,
  );

async function getOnce<T>(path: string, params: Record<string, string | number> = {}): Promise<T> {
  const wants = new URLSearchParams(Object.entries(params).map(([k, v]) => [k, String(v)])).toString();
  // no lone "?": what the page has asked for ahead is found by its address
  const qs = wants && `?${wants}`;
  const controller = new AbortController();
  const timer = setTimeout(() => controller.abort(), REQUEST_TIMEOUT_MS);
  // the signal ends a request of this one's own, but not one that the page has sent ahead
  const inTime = <R,>(answer: Promise<R>): Promise<R> =>
    Promise.race([
      answer,
      new Promise<never>((_, reject) =>
        controller.signal.addEventListener("abort", () => reject(controller.signal.reason)),
      ),
    ]);
  try {
    const res = await inTime(
      ask(`/api${path}${qs}`, {
        headers: { accept: "application/json" },
        signal: controller.signal,
      }),
    );
    if (!res.ok) {
      // the API's own words when it gave any (a 422 names the bad parameter); the status line
      // otherwise, which visitorMessage turns into a sentence
      let detail = `${res.status} ${res.statusText} for ${path}`;
      try {
        const j = (await inTime(res.json())) as { detail?: unknown };
        if (typeof j?.detail === "string") detail = `${res.status} ${j.detail} for ${path}`;
      } catch {
        /* non-JSON error body: keep the status line */
      }
      throw new ApiError(detail, res.status);
    }
    try {
      return (await inTime(res.json())) as T;
    } catch {
      // a proxy's HTML error page served with a 200, or a truncated body
      throw new ApiError(`Not JSON from the API for ${path}`, res.status);
    }
  } catch (err) {
    // whatever ailed the API then, the other answers from that moment say nothing of what holds when
    // somebody presses Retry
    delete window.firstData;
    if (controller.signal.aborted) {
      throw new ApiError(
        `No answer from the API within ${REQUEST_TIMEOUT_MS / 1000}s for ${path}`,
        0,
      );
    }
    throw err;
  } finally {
    clearTimeout(timer);
  }
}

/** POST JSON with optional extra headers (the review-token header). Errors carry the status so the
    caller can distinguish 401 (bad token) / 409 (already labeled) from a generic failure. */
async function realPost<T>(
  path: string,
  body: unknown,
  headers?: Record<string, string>,
): Promise<T> {
  const res = await fetch(`/api${path}`, {
    method: "POST",
    headers: { "content-type": "application/json", accept: "application/json", ...headers },
    body: JSON.stringify(body),
  });
  if (!res.ok) {
    let detail = `${res.status} ${res.statusText}`;
    try {
      const j = (await res.json()) as { detail?: string };
      if (j?.detail) detail = j.detail;
    } catch {
      /* non-JSON error body — keep the status line */
    }
    throw new ApiError(detail, res.status);
  }
  return (await res.json()) as T;
}

/* ---- mock transport ------------------------------------------------------- */
const MOCK_LATENCY_MS = 140;
const delay = <T>(value: T): Promise<T> =>
  new Promise((resolve) => setTimeout(() => resolve(value), MOCK_LATENCY_MS));

const searchRows = (searchFixture as SearchResponse).results;
const satelliteMap = satelliteFixture as unknown as Record<string, SatelliteDetail>;
const operatorRows = (operatorsFixture as OperatorsResponse).rows;
const operatorAliases: Record<string, string[]> = operatorsFixture.aliases;
const operatorDetailMap = operatorDetailFixture as unknown as Record<string, OperatorDetail>;
const operatorFleets: Record<string, FleetSatellite[]> = operatorFleetFixture;

const COSPAR_RE = /^\d{4}-\d{3}[a-z]{1,3}$/i;

const SEARCH_LIMIT = 20;
const SEARCH_TYPES = ["PAYLOAD", "UNKNOWN", "ROCKET_BODY", "DEBRIS"];

/** Names are compared as the API compares them: lower case, letters and digits only. */
const nameKey = (name: string) => name.replace(/[^A-Za-z0-9]+/g, "").toLowerCase();

/** A satellite's current names, the one it is shown by first. */
function namesOf(row: SatelliteSummary): string[] {
  const ids = satelliteMap[String(row.satellite_id)]?.identifiers ?? [];
  const current = (type: string) =>
    ids.filter((i) => i.id_type === type && i.valid_to === null).map((i) => i.id_value);
  return [row.canonical_name, ...current("name_satcat"), ...current("name_gcat")];
}

/** An exact name first, then the start of one, then the rest; payloads before the other types. A
    row says which name matched when it is not the one shown. With `inOrbitFirst` what came down is
    behind all of that, except the first with exactly that name when none with it is up. */
function mockNameSearch(q: string, inOrbitFirst: boolean): SatelliteSummary[] {
  const key = nameKey(q);
  if (!key) return [];
  const rank = (name: string) => {
    const at = nameKey(name).indexOf(key);
    return at < 0 ? 3 : at > 0 ? 2 : nameKey(name) === key ? 0 : 1;
  };
  return searchRows
    .map((row) => {
      const best = namesOf(row).reduce((a, b) => (rank(b) < rank(a) ? b : a));
      const down = inOrbitFirst && row.decay_date !== null;
      return { rank: rank(best), down, row: { ...row, matched_name: best === row.canonical_name ? null : best } };
    })
    .filter((hit) => hit.rank < 3)
    .sort(
      (a, b) =>
        a.rank - b.rank ||
        Number(a.down) - Number(b.down) ||
        SEARCH_TYPES.indexOf(a.row.object_type) - SEARCH_TYPES.indexOf(b.row.object_type) ||
        a.row.canonical_name.localeCompare(b.row.canonical_name) ||
        a.row.satellite_id - b.row.satellite_id,
    )
    .map((hit, i) => ({ row: hit.row, last: hit.down && (hit.rank > 0 || i > 0) }))
    .sort((a, b) => Number(a.last) - Number(b.last))
    .map((hit) => hit.row);
}

function mockSearch(q: string, inOrbitFirst: boolean): SearchResponse {
  const query = q.trim();
  let hits: SatelliteSummary[];
  if (/^\d+$/.test(query)) {
    hits = searchRows.filter((r) => r.norad_id !== null && String(r.norad_id) === query);
  } else if (COSPAR_RE.test(query)) {
    hits = searchRows.filter((r) => (r.cospar_id ?? "").toLowerCase() === query.toLowerCase());
  } else {
    hits = mockNameSearch(query, inOrbitFirst);
  }
  return {
    results: hits.slice(0, SEARCH_LIMIT).map((r) => ({ matched_name: null, ...r })),
    truncated: hits.length > SEARCH_LIMIT,
  };
}

const inDays = (n: number) => new Date(Date.now() + n * 86_400_000).toISOString();

function synthDetail(id: number): SatelliteDetail {
  const row = searchRows.find((r) => r.satellite_id === id);
  const satellite: SatelliteSummary = row ?? {
    satellite_id: id,
    norad_id: null,
    cospar_id: null,
    canonical_name: `OBJECT ${id}`,
    object_type: "UNKNOWN",
    launch_date: null,
    decay_date: null,
    operator_name: null,
    canonical_status: "UNKNOWN",
  };
  return {
    satellite: { ...satellite, decay_precision: satellite.decay_date ? "day" : null },
    other_names: [],
    // STARLINK-1007 is always ten days from coming down: a date in the fixtures would pass, and a
    // prediction whose date has passed is not shown
    reentry_prediction:
      id === 44713 ? { predicted_date: inDays(10).slice(0, 10), msg_epoch: inDays(-6) } : null,
    identifiers: [],
    ownership: [],
    status_history: [],
    assertions: [],
    conflicts: [],
    latest_elements: null,
    merge_events: [],
  };
}

// The fixtures keep the real corpus's totals but ship one page of rows, so a total taken from
// the fixture would offer pages the mock cannot fill and land on "Nothing on this page", a state
// that means the list shrank. The total counts the rows the mock can serve; the stat strip and
// the tab badges still show the snapshot's counts.
function paginate<Row>(all: Row[], limit: number, offset: number): Paginated<Row> {
  return { rows: all.slice(offset, offset + limit), total: all.length };
}

function sortOperators(rows: OperatorRow[], sort: OperatorSort): OperatorRow[] {
  const copy = [...rows];
  if (sort === "active") copy.sort((a, b) => b.fleet_active - a.fleet_active);
  else if (sort === "name")
    copy.sort((a, b) => operatorName(a.canonical_name).localeCompare(operatorName(b.canonical_name)));
  else copy.sort((a, b) => b.fleet_total - a.fleet_total);
  return copy;
}

function mockOperators(limit: number, offset: number, sort: OperatorSort, q: string): OperatorsResponse {
  const plain = (s: string) => s.normalize("NFD").replace(/[\u0300-\u036f]/g, "").toLowerCase();
  const needle = plain(q.trim());
  const has = (name: string) => plain(name).includes(needle);
  const rows = sortOperators(operatorRows, sort).flatMap<OperatorRow>((r) => {
    if (has(r.canonical_name) || has(operatorName(r.canonical_name))) return [{ ...r, matched_alias: null }];
    const alias = operatorAliases[r.operator_id]?.find(has);
    return alias ? [{ ...r, matched_alias: alias }] : [];
  });
  return {
    ...paginate(rows, limit, offset),
    with_fleet: rows.filter((r) => r.fleet_total > 0).length,
    with_on_orbit: rows.filter((r) => r.fleet_on_orbit > 0).length,
  };
}

function mockFleet(id: number, status: string, limit: number, offset: number): Paginated<FleetSatellite> {
  const owner = operatorRows.find((r) => r.operator_id === id)?.canonical_name;
  const fleet = operatorFleets[id] ?? searchRows.filter((s) => owner && s.operator_name === owner);
  const rows = fleet
    .filter((s) => !status || s.canonical_status === status)
    .sort((a, b) => (b.launch_date ?? "").localeCompare(a.launch_date ?? "") || a.satellite_id - b.satellite_id);
  return paginate(rows, limit, offset);
}

function synthOperatorDetail(id: number): OperatorDetail {
  const row = operatorRows.find((r) => r.operator_id === id);
  const { fleet_total = 0, fleet_on_orbit = 0, fleet_active = 0 } = row ?? {};
  // the league row's counts, split so that the page adds up as the API's does
  const counts = (all: Record<string, number>) =>
    Object.fromEntries(Object.entries(all).filter(([, n]) => n > 0));
  return {
    operator: {
      operator_id: id,
      canonical_name: row?.canonical_name ?? `OPERATOR ${id}`,
      country: row?.country ?? null,
      operator_class: row?.operator_class ?? null,
      fleet_total,
      fleet_on_orbit,
      fleet_active,
    },
    parents: [],
    children: [],
    fleet_by_status: counts({
      ACTIVE: fleet_active,
      UNKNOWN: fleet_on_orbit - fleet_active,
      DECAYED: fleet_total - fleet_on_orbit,
    }),
    fleet_by_regime: counts({ NO_ELEMENTS: fleet_on_orbit }),
    acquisitions: [],
    top_satellites: [],
  };
}

/* ---- mock bus benchmarks -------------------------------------------------- */
const busLeaderboards = busesFixture as unknown as Record<BusGroup, BusesResponse>;
const busDetailMap = busDetailFixture as unknown as Record<string, BusDetail>;

// Nulls sort to the tail in both directions, mirroring the API's NULLS LAST.
function busCmp(a: number | null, b: number | null, dir: 1 | -1): number {
  if (a === null && b === null) return 0;
  if (a === null) return 1;
  if (b === null) return -1;
  return dir * (a - b);
}

function sortBusRows(rows: BusRow[], sort: BusSort): BusRow[] {
  const copy = [...rows];
  const by: Partial<Record<BusSort, (a: BusRow, b: BusRow) => number>> = {
    fleet: (a, b) => b.fleet_total - a.fleet_total,
    on_orbit: (a, b) => b.fleet_on_orbit - a.fleet_on_orbit,
    active: (a, b) => b.fleet_active - a.fleet_active,
    tto: (a, b) => busCmp(a.median_days_to_operational, b.median_days_to_operational, 1),
    station_keeping: (a, b) => busCmp(a.p50_station_keeping_km, b.p50_station_keeping_km, 1),
    sk_share: (a, b) => busCmp(a.station_keeping_share_pct, b.station_keeping_share_pct, -1),
    decayed_share: (a, b) => busCmp(a.decayed_share_pct, b.decayed_share_pct, -1),
    lifetime: (a, b) => busCmp(a.median_lifetime_years, b.median_lifetime_years, -1),
    compliance: (a, b) => busCmp(a.disposal_compliance_pct, b.disposal_compliance_pct, -1),
    coverage: (a, b) => busCmp(a.gp_coverage_pct, b.gp_coverage_pct, -1),
    name: (a, b) => a.name.localeCompare(b.name),
  };
  copy.sort(by[sort] ?? by.fleet!);
  return copy;
}

function mockBuses(
  group: BusGroup,
  sort: BusSort,
  minN: number,
  limit: number,
  offset: number,
  q?: string,
  dir?: SortDir,
): BusesResponse {
  const base = busLeaderboards[group] ?? busLeaderboards.manufacturer;
  const needle = q?.trim().toLowerCase();
  const filtered = sortBusRows(
    base.rows.filter(
      (r) =>
        r.fleet_total >= minN &&
        (!needle || r.name.toLowerCase().includes(needle) || r.slug.toLowerCase().includes(needle)),
    ),
    sort,
  );
  // sortBusRows yields the key's natural order; an explicit opposite direction reverses it.
  const ordered = dir && dir !== naturalDir(sort) ? [...filtered].reverse() : filtered;
  return {
    rows: ordered.slice(offset, offset + limit),
    total: ordered.length,
    group,
    sort,
    dir: dir ?? naturalDir(sort),
    min_n: minN,
  };
}

function mockBusProvenance(
  slug: string,
  metric: string,
  limit: number,
  offset: number,
): BusProvenanceResponse {
  const fixture = busProvenanceFixture as unknown as BusProvenanceResponse;
  if (fixture.slug === slug && metric === fixture.metric) {
    return { ...fixture, rows: fixture.rows.slice(offset, offset + limit) };
  }
  // Synthesize receipts from the detail sample so every fixture group has some.
  const detail = busDetailMap[slug];
  if (!detail) throw new ApiError("no manufacturer or bus with that slug", 404);
  const rows = detail.satellites_sample.map((s) => ({
    satellite_id: s.satellite_id,
    norad_id: s.norad_id,
    cospar_id: s.cospar_id,
    canonical_name: s.canonical_name,
    canonical_status: s.canonical_status,
    value: s.canonical_status,
    bus_model: s.bus_model,
    manufacturer_name: s.manufacturer_name,
    source: s.source,
    source_key: s.source_key,
    ingest_run_id: s.ingest_run_id,
    rollup_source: s.rollup_source,
    bus_raw: s.bus_model,
    manufacturer_raw: s.manufacturer_name,
    bus_uncertain: s.bus_uncertain,
    manufacturer_uncertain: s.manufacturer_uncertain,
  }));
  return {
    kind: detail.kind,
    slug,
    name: detail.benchmark.name,
    metric,
    role: "prime",
    cohort: "fixture sample",
    rows: rows.slice(offset, offset + limit),
    total: detail.benchmark.fleet_total,
    methodology_version: (busMethodologyFixture as BusMethodology).version,
  };
}

/* ---- mock review store ---------------------------------------------------- */
// A mutable in-memory copy of the fixtures so labeling "sticks" for a mock session: progress
// meters climb, accuracy updates, and auto-advance walks the queue exactly like the real API.
// The real site has no use for them, and its script leaves them out.
const reviewStore: ReviewCaseDetail[] = MOCK
  ? structuredClone(reviewCasesFixture as unknown as ReviewCaseDetail[])
  : [];

const VERDICTS: Verdict[] = ["correct", "incorrect", "partial", "unresolvable"];
const STRATUM_ORDER = [
  "ambiguous_cospar", "rideshare_orphan", "missed_join_candidate", "owner_dispute",
  "status_conflict", "decay_conflict", "type_conflict", "stale_owner",
];

const byStableOrder = (a: ReviewCaseDetail, b: ReviewCaseDetail) =>
  a.case_type < b.case_type ? -1 : a.case_type > b.case_type ? 1 : a.case_id - b.case_id;

function mockReviewStats(): ReviewStats {
  const tally = new Map<string, Record<string, number>>();
  for (const c of reviewStore) {
    const row = tally.get(c.case_type) ?? { total: 0, dossiers: 0 };
    row.total += 1;
    if (c.dossier) row.dossiers += 1;
    if (c.verdict) row[c.verdict] = (row[c.verdict] ?? 0) + 1;
    tally.set(c.case_type, row);
  }
  const types = [...tally.keys()].sort((a, b) => {
    const ia = STRATUM_ORDER.indexOf(a);
    const ib = STRATUM_ORDER.indexOf(b);
    return (ia < 0 ? 99 : ia) - (ib < 0 ? 99 : ib) || (a < b ? -1 : 1);
  });
  const agg: Record<string, number> = { correct: 0, incorrect: 0, partial: 0, unresolvable: 0 };
  let aggTotal = 0;
  let aggDossiers = 0;
  const strata: ReviewStratum[] = types.map((t) => {
    const row = tally.get(t)!;
    const counts = Object.fromEntries(VERDICTS.map((v) => [v, row[v] ?? 0])) as Record<Verdict, number>;
    const labeled = VERDICTS.reduce((n, v) => n + counts[v], 0);
    for (const v of VERDICTS) agg[v] += counts[v];
    aggTotal += row.total;
    aggDossiers += row.dossiers;
    return { case_type: t, total: row.total, labeled, dossiers_ready: row.dossiers, ...counts };
  });
  const labeled = VERDICTS.reduce((n, v) => n + agg[v], 0);
  const gradable = labeled - agg.unresolvable;
  return {
    strata,
    overall: {
      case_type: "overall", total: aggTotal, labeled, dossiers_ready: aggDossiers,
      ...(agg as Record<Verdict, number>),
    },
    accuracy_so_far: gradable > 0 ? (agg.correct + 0.5 * agg.partial) / gradable : null,
  };
}

function mockReviewCases(
  type: string | undefined,
  only: ReviewOnly,
  limit: number,
  offset: number,
): ReviewCasesResponse {
  const filtered = reviewStore
    .filter((c) => (type ? c.case_type === type : true))
    .filter((c) =>
      only === "unlabeled" ? c.verdict === null : only === "labeled" ? c.verdict !== null : true,
    )
    .sort(byStableOrder);
  const rows: ReviewCaseRow[] = filtered.slice(offset, offset + limit).map((c) => ({
    case_id: c.case_id,
    case_type: c.case_type,
    subject_ref: c.subject_ref,
    question: c.question,
    verdict: c.verdict,
    labeled_at: c.labeled_at,
    has_dossier: c.dossier != null,
  }));
  return { rows, total: filtered.length };
}

function mockReviewNext(type: string | undefined, afterCaseId: number | undefined): ReviewNextResponse {
  const unlabeled = reviewStore
    .filter((c) => (type ? c.case_type === type : true))
    .filter((c) => c.verdict === null)
    .sort(byStableOrder);
  if (afterCaseId !== undefined) {
    const ref = reviewStore.find((c) => c.case_id === afterCaseId);
    if (ref) {
      const after = unlabeled.find(
        (c) => c.case_type > ref.case_type || (c.case_type === ref.case_type && c.case_id > ref.case_id),
      );
      if (after) return { next_case_id: after.case_id };
    }
  }
  return { next_case_id: unlabeled.length ? unlabeled[0].case_id : null };
}

function mockSubmitVerdict(id: number, body: VerdictSubmit): VerdictResponse {
  const c = reviewStore.find((x) => x.case_id === id);
  if (!c) throw new ApiError("case not found", 404);
  if (c.verdict !== null && !body.overwrite) throw new ApiError("case already labeled", 409);
  c.verdict = body.verdict;
  c.corrected_answer = body.corrected_answer ?? null;
  c.verdict_notes = body.notes ?? null;
  c.labeled_at = new Date().toISOString();
  return {
    ok: true,
    verdict: {
      case_type: c.case_type,
      subject_ref: c.subject_ref,
      verdict: c.verdict,
      corrected_answer: c.corrected_answer,
      verdict_notes: c.verdict_notes,
      labeled_at: c.labeled_at,
    },
  };
}

/* ---- public API ----------------------------------------------------------- */
// The topbar telemetry, the Overview and the colophon all ask for the stats on the same first
// render; later callers join the first caller's in-flight request instead of opening their own
// (a cold /api/stats takes seconds). The promise is dropped once it settles, so a reload still
// fetches fresh numbers.
let statsInFlight: Promise<Stats> | null = null;

export function getStats(): Promise<Stats> {
  if (!statsInFlight) {
    const request = MOCK ? delay(statsFixture as Stats) : realGet<Stats>("/stats");
    statsInFlight = request.finally(() => {
      statsInFlight = null;
    });
  }
  return statsInFlight;
}

/** `inOrbitFirst`: what has a past decay date comes behind every other match, except the first whose
    full name is `q` when none with that name is up. */
export function searchSatellites(q: string, inOrbitFirst = false): Promise<SearchResponse> {
  if (MOCK) return delay(mockSearch(q, inOrbitFirst));
  return realGet<SearchResponse>("/satellites/search", inOrbitFirst ? { q, in_orbit_first: "true" } : { q });
}

export function getSatellite(id: number): Promise<SatelliteDetail> {
  if (MOCK) return delay(satelliteMap[String(id)] ?? synthDetail(id));
  return realGet<SatelliteDetail>(`/satellites/${id}`);
}

export function getConflictsStatus(limit: number, offset: number): Promise<Paginated<StatusConflictRow>> {
  if (MOCK) {
    const f = conflictsStatusFixture as Paginated<StatusConflictRow>;
    return delay(paginate(f.rows, limit, offset));
  }
  return realGet<Paginated<StatusConflictRow>>("/conflicts/status", { limit, offset });
}

export function getConflictsDecay(limit: number, offset: number): Promise<Paginated<DecayConflictRow>> {
  if (MOCK) {
    const f = conflictsDecayFixture as Paginated<DecayConflictRow>;
    return delay(paginate(f.rows, limit, offset));
  }
  return realGet<Paginated<DecayConflictRow>>("/conflicts/decay", { limit, offset });
}

export function getConflictsStale(limit: number, offset: number): Promise<Paginated<StaleOwnerRow>> {
  if (MOCK) {
    const f = conflictsStaleFixture as Paginated<StaleOwnerRow>;
    return delay(paginate(f.rows, limit, offset));
  }
  return realGet<Paginated<StaleOwnerRow>>("/conflicts/stale-owners", { limit, offset });
}

export function getOperators(
  limit: number,
  offset: number,
  sort: OperatorSort,
  q = "",
): Promise<OperatorsResponse> {
  if (MOCK) return delay(mockOperators(limit, offset, sort, q));
  return realGet<OperatorsResponse>("/operators", { limit, offset, sort, ...(q ? { q } : {}) });
}

export function getOperator(id: number): Promise<OperatorDetail> {
  if (MOCK) return delay(operatorDetailMap[String(id)] ?? synthOperatorDetail(id));
  return realGet<OperatorDetail>(`/operators/${id}`);
}

/** The whole fleet, or one status of it, newest launch first. */
export function getOperatorSatellites(
  id: number,
  status: string,
  limit: number,
  offset: number,
): Promise<Paginated<FleetSatellite>> {
  if (MOCK) return delay(mockFleet(id, status, limit, offset));
  return realGet<Paginated<FleetSatellite>>(`/operators/${id}/satellites`, {
    limit,
    offset,
    ...(status ? { status } : {}),
  });
}

export function getCongestion(): Promise<CongestionResponse> {
  if (MOCK) return delay(congestionFixture as CongestionResponse);
  return realGet<CongestionResponse>("/congestion");
}

export function getEnvironment(days = 60): Promise<EnvironmentResponse> {
  if (MOCK) return delay(environmentFixture as unknown as EnvironmentResponse);
  return realGet<EnvironmentResponse>(`/environment?days=${days}`);
}

export function getPendingFilings(
  q = "",
  applicantSlug = "",
  limit = 50,
  offset = 0,
): Promise<PendingFilingsResponse> {
  if (MOCK) {
    // the fixture is the first 25 rows of its total, so only the rows are cut to the page
    const f = filingsFixture as unknown as PendingFilingsResponse;
    return delay({ ...f, rows: f.rows.slice(offset, offset + limit) });
  }
  const params = new URLSearchParams({ limit: String(limit), offset: String(offset) });
  if (q) params.set("q", q);
  if (applicantSlug) params.set("applicant_slug", applicantSlug);
  return realGet<PendingFilingsResponse>(`/filings/pending?${params.toString()}`);
}

export function getFilingDocuments(fileNumber: string): Promise<FilingDocumentsResponse> {
  if (MOCK) return delay(filingDocumentsFixture as unknown as FilingDocumentsResponse);
  return realGet<FilingDocumentsResponse>(
    `/filings/${encodeURIComponent(fileNumber)}/documents`,
  );
}

export function getFilingsMethodology(): Promise<FilingsMethodology> {
  if (MOCK) return delay(filingsMethodologyFixture as unknown as FilingsMethodology);
  return realGet<FilingsMethodology>(`/filings/methodology`);
}

export function getFilingDocket(callsign: string): Promise<DocketResponse> {
  if (MOCK) return delay(filingDocketFixture as unknown as DocketResponse);
  return realGet<DocketResponse>(`/filings/docket/${encodeURIComponent(callsign)}`);
}

export function getSatelliteTrack(id: number): Promise<LifeTrack> {
  if (MOCK) return delay(trackFixture as LifeTrack);
  return realGet<LifeTrack>(`/satellites/${id}/track`);
}

/** The landing's story facts (api/routers/stories.py), warm-cached server-side. */
export function getStories(): Promise<StoriesResponse> {
  if (MOCK) return delay(storiesFixture as unknown as StoriesResponse);
  return realGet<StoriesResponse>("/stories");
}

/** What the newest catalog reads changed (api/routers/changes.py), warm-cached server-side. */
export function getChanges(): Promise<ChangesResponse> {
  if (MOCK) return delay(changesFixture as ChangesResponse);
  return realGet<ChangesResponse>("/changes");
}

/** The same as a feed for a feed reader (api/routers/nights.py). The example data has none. */
export const CHANGES_FEED = MOCK ? null : "/changes.xml";

/** The nights that were kept, newest first, in numbers (api/routers/nights.py). */
export function getNights(limit: number, offset = 0): Promise<NightsResponse> {
  if (MOCK) {
    const { total, rows } = nightsFixture as NightsResponse;
    return delay({ total, rows: rows.slice(offset, offset + limit) });
  }
  return realGet<NightsResponse>("/nights", { limit, offset });
}

/** One of them, with all its rows. */
export async function getNight(day: string): Promise<NightResponse> {
  if (MOCK) return delay(mockNight(day));
  return realGet<NightResponse>(`/nights/${encodeURIComponent(day)}`);
}

/** The one night of the example data, cut to the numbers its list gives for the others. */
function mockNight(day: string): NightResponse {
  const { rows } = nightsFixture as NightsResponse;
  const at = rows.findIndex((n) => n.as_of === day);
  if (at < 0) throw new ApiError(`404 no such night for /nights/${day}`, 404);
  const c = changesFixture as ChangesResponse;
  const cut = <T extends { rows: unknown[] }>(group: T, total: number): T => ({
    ...group,
    total,
    payloads: total,
    rows: group.rows.slice(0, total),
  });
  return {
    as_of: day,
    told_at: `${day}T20:41:00Z`,
    earlier: rows[at + 1]?.as_of ?? null,
    later: rows[at - 1]?.as_of ?? null,
    // no catalog answered on the day before the oldest of them
    feeds: c.feeds.map((f) => ({ ...f, as_of: day, since: rows[at + 1]?.as_of ?? "2026-10-11" })),
    cataloged: cut(c.cataloged, rows[at].cataloged),
    renamed: cut(c.renamed, rows[at].renamed),
    status: cut(c.status, rows[at].status),
    reentered: cut(c.reentered, rows[at].reentered),
  };
}

/** The Starlink hub (api/routers/starlink.py): counts by name rule, as of the latest ingest. */
export function getStarlink(): Promise<StarlinkResponse> {
  if (MOCK) return delay(starlinkFixture as StarlinkResponse);
  return realGet<StarlinkResponse>("/starlink");
}

/** Space-Track's weekly 60-day reentry predictions (api/routers/reentries.py), warm-cached. */
export function getUpcomingReentries(): Promise<UpcomingReentries> {
  if (MOCK) return delay(upcomingReentriesFixture as UpcomingReentries);
  return realGet<UpcomingReentries>("/reentries/upcoming");
}

export function getAuditSummary(): Promise<AuditSummary> {
  if (MOCK) return delay(auditFixture as AuditSummary);
  return realGet<AuditSummary>("/audit/summary");
}

/* ---- bus benchmarks ------------------------------------------------------- */
export function getBuses(
  group: BusGroup,
  sort: BusSort,
  minN: number,
  limit: number,
  offset: number,
  q?: string,
  dir?: SortDir,
): Promise<BusesResponse> {
  if (MOCK) return delay(mockBuses(group, sort, minN, limit, offset, q, dir));
  const params: Record<string, string | number> = { group, sort, min_n: minN, limit, offset };
  if (q?.trim()) params.q = q.trim();
  if (dir) params.dir = dir;
  return realGet<BusesResponse>("/buses", params);
}

export function getBus(slug: string, kind?: BusGroup): Promise<BusDetail> {
  // the API has the methodology under the address that a cohort of that name would have
  if (slug === "methodology" || (MOCK && !busDetailMap[slug])) {
    return Promise.reject(new ApiError(`404 no manufacturer or bus with that slug for /buses/${slug}`, 404));
  }
  if (MOCK) return delay(busDetailMap[slug]);
  const params: Record<string, string | number> = {};
  if (kind) params.kind = kind;
  return realGet<BusDetail>(`/buses/${slug}`, params);
}

export function getBusProvenance(
  slug: string,
  metric: string,
  kind: BusGroup | undefined,
  limit: number,
  offset: number,
): Promise<BusProvenanceResponse> {
  if (MOCK) {
    try {
      return delay(mockBusProvenance(slug, metric, limit, offset));
    } catch (e) {
      return Promise.reject(e);
    }
  }
  const params: Record<string, string | number> = { metric, limit, offset };
  if (kind) params.kind = kind;
  return realGet<BusProvenanceResponse>(`/buses/${slug}/provenance`, params);
}

export function getBusHistory(slug: string, kind?: BusGroup): Promise<BusHistory> {
  if (MOCK) {
    const fixture = busHistoryFixture as unknown as BusHistory;
    if (fixture.slug === slug) return delay(fixture);
    const d = busDetailMap[slug];
    if (!d) return Promise.reject(new ApiError("no snapshots for that slug", 404));
    return delay({ kind: d.kind, slug, snapshots: [] });
  }
  const params: Record<string, string | number> = {};
  if (kind) params.kind = kind;
  return realGet<BusHistory>(`/buses/history/${slug}`, params);
}

export function getBusMethodology(): Promise<BusMethodology> {
  if (MOCK) return delay(busMethodologyFixture as BusMethodology);
  return realGet<BusMethodology>("/buses/methodology");
}

/* ---- review area ---------------------------------------------------------- */
export function getReviewStats(): Promise<ReviewStats> {
  if (MOCK) return delay(mockReviewStats());
  return realGet<ReviewStats>("/review/stats");
}

export function getReviewCases(
  type: string | undefined,
  only: ReviewOnly,
  limit: number,
  offset: number,
): Promise<ReviewCasesResponse> {
  if (MOCK) return delay(mockReviewCases(type, only, limit, offset));
  const params: Record<string, string | number> = { only, limit, offset };
  if (type) params.type = type;
  return realGet<ReviewCasesResponse>("/review/cases", params);
}

export function getReviewCase(id: number): Promise<ReviewCaseDetail> {
  if (MOCK) {
    const c = reviewStore.find((x) => x.case_id === id);
    if (!c) return Promise.reject(new ApiError("case not found", 404));
    return delay(structuredClone(c));
  }
  return realGet<ReviewCaseDetail>(`/review/cases/${id}`);
}

export function getReviewNext(
  type?: string,
  afterCaseId?: number,
): Promise<ReviewNextResponse> {
  if (MOCK) return delay(mockReviewNext(type, afterCaseId));
  const params: Record<string, string | number> = {};
  if (type) params.type = type;
  if (afterCaseId !== undefined) params.after_case_id = afterCaseId;
  return realGet<ReviewNextResponse>("/review/next", params);
}

export function submitVerdict(
  id: number,
  body: VerdictSubmit,
  token: string,
): Promise<VerdictResponse> {
  if (MOCK) {
    try {
      return delay(mockSubmitVerdict(id, body));
    } catch (e) {
      return Promise.reject(e);
    }
  }
  return realPost<VerdictResponse>(`/review/cases/${id}/verdict`, body, {
    "X-Review-Token": token,
  });
}

/* ---- reachability ---------------------------------------------------------- */
const reachabilityMock = reachabilityFixture as unknown as ReachabilityResponse;
const reachabilityPassesMock = reachabilityPassesFixture as unknown as Record<
  string,
  ReachabilityPassesResponse
>;

export interface ReachabilityOpts {
  minElev?: number;
  rf?: ReachabilityRf;
  limit?: number;
}

export interface ReachabilityPassesOpts {
  hours?: number;
  minElev?: number;
}

/** Mirrors the endpoint's query semantics (min_elev floor, rf filter, limit) and
    echoes the requested observer, so the view exercises real code paths offline. */
function mockReachability(lat: number, lon: number, opts: ReachabilityOpts): ReachabilityResponse {
  const minElev = opts.minElev ?? 10;
  const rf = opts.rf ?? "only";
  const limit = opts.limit ?? 50;
  const above = reachabilityMock.visible
    .filter((v) => v.elevation_deg >= minElev)
    .filter((v) => rf === "all" || v.satnogs.length > 0 || v.fcc.length > 0)
    .sort((a, b) => b.elevation_deg - a.elevation_deg);
  return {
    ...reachabilityMock,
    observer: { ...reachabilityMock.observer, lat, lon, min_elev: minElev },
    computed_at: new Date().toISOString(),
    visible_total: above.length,
    visible: above.slice(0, limit),
  };
}

/** The fixture's schedule, moved to now. A satellite in the sweep is up, so its first pass is half
    over, as in the API's answer; one picked by name comes over in twenty minutes. A satellite
    without a schedule of its own borrows the station's. */
function mockReachabilityPasses(
  lat: number,
  lon: number,
  norad: number,
  opts: ReachabilityPassesOpts,
): ReachabilityPassesResponse {
  const known = searchRows.find((r) => r.norad_id === norad);
  const up = reachabilityMock.visible.find((v) => v.norad_id === norad);
  // worded as realGet words the API's 404s
  const none = (why: string) => new ApiError(`404 ${why} for /reachability/passes`, 404);
  if (known?.decay_date) throw none(`${known.canonical_name} has a decay date in the catalogs (${known.decay_date})`);
  if (!known && !up) throw none("no satellite with that norad id");

  const minElev = opts.minElev ?? 10;
  const fixture = reachabilityPassesMock[String(norad)] ?? reachabilityPassesMock["25544"];
  const hours = opts.hours ?? fixture.window_hours;
  const now = Date.now();
  const first = fixture.passes[0];
  const shift = now + (up ? -first.duration_s / 2 : 20 * 60) * 1000 - Date.parse(first.rise);
  const move = (iso: string) => new Date(Date.parse(iso) + shift).toISOString();
  const inHours = (h: number) => new Date(now + h * 3_600_000).toISOString();
  return {
    norad_id: norad,
    name: up?.name ?? known?.canonical_name ?? fixture.name,
    observer: { ...fixture.observer, lat, lon, min_elev: minElev },
    window_hours: hours,
    element_epoch: up?.element_epoch ?? fixture.element_epoch,
    passes: fixture.passes
      .filter((p) => p.peak_elevation_deg >= minElev)
      .map((p) =>
        p.always_up
          ? { ...p, rise: inHours(0), peak: inHours(hours / 2), set: inHours(hours), in_progress: true }
          : {
              ...p,
              rise: move(p.rise),
              peak: move(p.peak),
              set: move(p.set),
              in_progress: Date.parse(p.rise) + shift <= now,
              always_up: false,
            },
      ),
    satnogs: up?.satnogs ?? [],
    fcc: up?.fcc ?? [],
    attribution: reachabilityMock.attribution,
  };
}

export function getReachability(
  lat: number,
  lon: number,
  opts: ReachabilityOpts = {},
): Promise<ReachabilityResponse> {
  if (MOCK) return delay(mockReachability(lat, lon, opts));
  const params: Record<string, string | number> = { lat, lon };
  if (opts.minElev !== undefined) params.min_elev = opts.minElev;
  if (opts.rf) params.rf = opts.rf;
  if (opts.limit !== undefined) params.limit = opts.limit;
  return realGet<ReachabilityResponse>("/reachability", params);
}

export function getReachabilityPasses(
  lat: number,
  lon: number,
  norad: number,
  opts: ReachabilityPassesOpts = {},
): Promise<ReachabilityPassesResponse> {
  if (MOCK) {
    try {
      return delay(mockReachabilityPasses(lat, lon, norad, opts));
    } catch (e) {
      return Promise.reject(e);
    }
  }
  const params: Record<string, string | number> = { lat, lon, norad };
  if (opts.hours !== undefined) params.hours = opts.hours;
  if (opts.minElev !== undefined) params.min_elev = opts.minElev;
  return realGet<ReachabilityPassesResponse>("/reachability/passes", params);
}
