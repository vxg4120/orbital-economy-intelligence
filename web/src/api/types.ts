/* =============================================================================
   API DTOs — transcribed verbatim from the spec's "API contract (v1)" section
   (docs/superpowers/specs/2026-07-08-frontend-design.md). This file is the ONLY
   source of API shapes for the SPA; views never invent ad-hoc shapes. Field
   names must match the contract exactly — the API (Task F1) produces these.

   Dates arrive as ISO strings ("YYYY-MM-DD" for DATE, RFC3339 for TIMESTAMPTZ)
   or null. NORAD ids are BIGINT and may be null (analyst objects) — every view
   renders null gracefully.
   ============================================================================= */

export type CanonicalStatus =
  | "ACTIVE"
  | "PARTIAL"
  | "SPARE"
  | "INACTIVE"
  | "GRAVEYARD"
  | "DECAYED"
  | "UNKNOWN";

export type ObjectType = "PAYLOAD" | "ROCKET_BODY" | "DEBRIS" | "UNKNOWN";

/* ---- GET /api/stats ---- */
export interface IngestRun {
  source: string;
  endpoint: string;
  // ok | skipped_fresh | error | running | stale — and null for a row still in flight (the API
  // normalizes NULL to running/stale, but the type stays nullable so the SPA never trusts it).
  status: string | null;
  finished_at: string | null;
  rows_ingested: number | null;
}

export interface Stats {
  // day of the newest successful catalog pull, null when there is none; optional while an older
  // API is deployed
  as_of?: string | null;
  satellites: number; // every cataloged object, reentered ones included
  // objects whose latest status is not DECAYED; optional while an older API is deployed
  in_orbit_objects?: number;
  on_orbit_payloads: number;
  operators: number;
  identifier_rows: number;
  merge_events: number;
  gp_elements: number; // every stored element set, all epochs
  coverage: {
    operator_pct: number;
    status_pct: number;
    // identifier ROWS >= 2, which one SATCAT record always meets; kept for older clients
    multi_source_pct: number;
    // on-orbit payloads that both SATCAT and GCAT list; optional while an older API is deployed
    both_catalogs_pct?: number;
  };
  conflicts: {
    status: number;
    decay: number;
    stale_owners: number;
  };
  /** the version of the bus benchmarks' methodology, for the line under every page */
  bus_methodology?: string;
  ingest_runs: IngestRun[];
}

/** How exactly a decay date is known: GCAT's "2023?" is kept as 2023-01-01. */
export type DecayPrecision = "day" | "month" | "year" | null;

/* ---- GET /api/satellites/search ---- */
export interface SatelliteSummary {
  satellite_id: number;
  norad_id: number | null;
  cospar_id: string | null;
  canonical_name: string;
  object_type: ObjectType | string;
  launch_date: string | null;
  decay_date: string | null;
  operator_name: string | null;
  canonical_status: CanonicalStatus | string | null;
  /** On a search row: the name that matched, when it is not the one shown; absent from an older
      API. */
  matched_name?: string | null;
  /** How exactly decay_date is known; absent from an older API. */
  decay_precision?: DecayPrecision;
  /** On the card: what GCAT leaves open about the owner it names; absent from an older API. */
  owner_note?: string | null;
  /** On the card: what SATCAT has a craft doing that is not around Earth, to complete "it ..." ("is
      at Earth's L2 point", "landed on the Moon"); absent from an older API. */
  place?: string | null;
  /** On the card of one that counts as decayed: the sentence about how its time in orbit ended ("It
      reentered on 2026-10-16."), null when no catalog says it; absent from an older API. */
  ending?: string | null;
}

export interface SearchResponse {
  results: SatelliteSummary[];
  /** more satellites match than there are rows; absent from an older API */
  truncated?: boolean;
}

/* ---- GET /api/satellites/{id} ---- */
export interface Identifier {
  id_type: string;
  id_value: string;
  source: string;
  confidence: number;
  valid_from: string | null;
  valid_to: string | null;
}

export interface OwnershipSegment {
  operator_id: number;
  operator_name: string;
  role: string; // owner | partner
  valid_from: string | null;
  valid_to: string | null;
  source: string;
  confidence: number;
}

export interface StatusEvent {
  canonical_status: CanonicalStatus | string;
  observed_at: string;
  source: string;
}

export interface Assertion {
  attribute: string;
  value: string;
  source: string;
  observed_at: string;
  /** What the value stands for when it is a code: "in orbit" for GCAT's O, "SpaceX" for SPXS. */
  meaning?: string | null;
  /** Present and true on a GCAT decay_date claim whose phase ended in something other than a
      decay (a docking, a transfer, a departure to deep space). The date is not a decay date. */
  phase_end?: boolean;
  /** Present and true on a decay_date claim the resolver set aside: the object's latest
      element set is dated more than thirty days after the date. */
  tracked_after?: boolean;
}

export interface LatestElements {
  epoch: string;
  semi_major_axis_km: number | null;
  apogee_km: number | null;
  perigee_km: number | null;
  inclination: number | null;
  eccentricity: number | null;
  mean_motion: number;
}

export interface MergeEvent {
  rule_fired: string;
  score: number | null;
  merged_at: string;
  details: Record<string, unknown> | null;
}

export interface ReentryPrediction {
  predicted_date: string;
  msg_epoch: string | null; // when Space-Track issued it
}

/** Who built a satellite and on which bus, as GCAT has it. The slugs lead to /buses. */
export interface Built {
  maker: string | null;
  /** the company GCAT names, where the bus pages count it under another one (`maker`); absent from
      an older API */
  maker_unit?: string | null;
  maker_slug: string | null;
  maker_uncertain: boolean;
  bus: string | null;
  bus_slug: string | null;
  bus_uncertain: boolean;
}

export interface DockedCraft {
  satellite_id: number;
  name: string;
}

export interface SatelliteDetail {
  satellite: SatelliteSummary;
  /** the station SATCAT has it docked to, and what SATCAT has docked to it, in the order of
      launch; both absent from an older API */
  docked_to?: DockedCraft | null;
  docked?: DockedCraft[];
  /** null for debris, rocket stages and satellites that GCAT names no maker for; absent from an
      older API */
  built?: Built | null;
  /** the names SATCAT and GCAT have for it besides the one shown; absent from an older API */
  other_names?: string[];
  /** null for an object that is down, or that nobody expects down; absent from an older API */
  reentry_prediction?: ReentryPrediction | null;
  identifiers: Identifier[];
  ownership: OwnershipSegment[];
  status_history: StatusEvent[];
  assertions: Assertion[];
  conflicts: string[]; // attributes with cross-source disagreement
  latest_elements: LatestElements | null;
  merge_events: MergeEvent[];
}

/* ---- GET /api/conflicts/* ---- */
export interface Paginated<Row> {
  rows: Row[];
  total: number;
}

export interface StatusConflictRow {
  satellite_id: number;
  norad_id: number | null;
  canonical_name: string;
  satcat_status: string;
  gcat_status: string;
}

export interface DecayConflictRow {
  satellite_id: number;
  norad_id: number | null;
  canonical_name: string;
  sources_and_dates: string;
}

export interface StaleOwnerRow {
  satellite_id: number;
  norad_id: number | null;
  canonical_name: string;
  catalog_owner: string;
  resolved_operator: string;
  acquired_by: string;
  acquisition_date: string | null;
}

/* ---- GET /api/operators ---- */
export interface OperatorRow {
  operator_id: number;
  canonical_name: string;
  country: string | null;
  operator_class: string | null;
  parent_name: string | null;
  fleet_total: number;
  fleet_on_orbit: number;
  fleet_active: number;
  /** Under a search: the other name or code that found the operator, null when one of the names
      on the page did. Absent from an API that predates the search. */
  matched_alias?: string | null;
}

export interface OperatorsResponse extends Paginated<OperatorRow> {
  // operators owning at least one cataloged object, reentered ones included; total counts
  // every operator, or every one a search found
  with_fleet?: number;
  // operators owning at least one object not recorded as decayed (the On-orbit column's rule)
  with_on_orbit?: number;
}
export type OperatorSort = "fleet" | "active" | "name";

/* ---- GET /api/operators/{id} ---- */
export interface OperatorRef {
  operator_id: number;
  canonical_name: string;
  relationship?: string;
  valid_from?: string | null;
  valid_to?: string | null;
}

export interface Acquisition {
  child?: string;
  parent?: string;
  relationship: string;
  valid_from: string | null;
  valid_to: string | null;
}

/** An object of an operator's fleet: GET /api/operators/{id}/satellites. */
export type FleetSatellite = Omit<SatelliteSummary, "operator_name">;

export interface OperatorDetail {
  // The API returns the operator header plus its current fleet counts (the spec
  // leaves the sub-shape open; these three are always present — reconciled in F3).
  operator: {
    operator_id: number;
    canonical_name: string;
    country: string | null;
    operator_class: string | null;
    fleet_total: number;
    fleet_on_orbit: number;
    fleet_active: number;
  };
  parents: OperatorRef[];
  children: OperatorRef[];
  /** The whole fleet, reentered objects included: adds up to fleet_total. */
  fleet_by_status: Record<string, number>;
  /** Only what is still in orbit: LEO, MEO, GEO, HEO, AWAY (not around Earth) and NO_ELEMENTS add up
      to fleet_on_orbit. */
  fleet_by_regime: Record<string, number>;
  acquisitions: Acquisition[];
  /** Twenty objects, for a page loaded before the fleet had its own endpoint. */
  top_satellites: Omit<FleetSatellite, "launch_date" | "decay_date">[];
  /** Shared shells in the congestion field (docs/specs/congestion-exposure.md). Null when none
      of the operator's objects is in the field; absent from an API that predates it. */
  congestion?: OperatorCongestion | null;
  /** Joint satellites that another operator owns, twelve of them at most: no count above includes
      them. Absent from an API that predates it. */
  partner_in?: { total: number; rows: JointSatellite[] };
}

export interface JointSatellite {
  satellite_id: number;
  norad_id: number | null;
  canonical_name: string;
  owner_id: number | null;
  owner_name: string | null;
  canonical_status: string;
}

/** Averages are per object of the operator's in the field: how many other tracked objects share
    the 50 km by 5 degree shell it sits in. own + others = neighbours; others includes
    unattributed (objects with no owner on record). */
export interface OperatorCongestion {
  fleet_in_field: number;
  shells: number;
  neighbours_per_satellite: number;
  own_per_satellite: number;
  others_per_satellite: number;
  unattributed_per_satellite: number;
  top_neighbours: { operator_id: number; canonical_name: string; per_satellite: number }[];
  /** The shell holding the most of its objects; among ties, the most crowded. */
  main_shell: {
    alt_km_from: number;
    alt_km_to: number;
    inc_deg_from: number;
    inc_deg_to: number;
    operator_objects: number;
    objects: number;
    /** Shells holding as many of its objects as this one (1 when it is the only one). */
    tied_shells: number;
    /** Of those, the shells holding as many objects in all as this one. */
    tied_crowded_shells: number;
  };
  /** The view's documented score: (neighbours + 1) / field_objects. */
  exposure_score: number;
  field_objects: number;
}

/* ---- GET /api/satellites/{id}/track (the LifeTrack series) ----
   One daily orbit sample. sma_km is the semi-major axis (radius from Earth centre); perigee_km /
   apogee_km are altitudes — the chart plots sma as an altitude so the perigee..apogee band brackets
   it. A history-less or null-norad object returns points: []. */
export interface LifeTrackPoint {
  day: string; // YYYY-MM-DD
  sma_km: number | null;
  perigee_km: number | null;
  apogee_km: number | null;
  elsets: number;
}

export interface LifeTrack {
  norad_id: number | null;
  span_days: number;
  points: LifeTrackPoint[];
}

/* ---- GET /api/audit/summary (the Overview audit strip) ---- */
export interface KuiperMilestone {
  at_shell: number;
  raising: number;
  deorbited: number;
  other?: number; // above the shell or without an orbit yet, so the parts add up; absent from an older API
  deployed_total: number;
  deployed_last_30d: number; // trailing-30-day deployment rate (feeds the FE deadline projection)
  deployed_by_deadline?: number; // launched on or before the deadline: settles the obligation
  required: number; // 1,616, the FCC 50% obligation per DA 26-553
  deadline: string; // YYYY-MM-DD
}

export interface LingeringRow {
  operator: string;
  count: number;
  avg_alt_km: number;
}

export interface AuditSummary {
  kuiper_milestone: KuiperMilestone;
  lingering_leaderboard: LingeringRow[];
  active_but_decaying: number; // ACTIVE, 15 km below its early orbit, falling over 0.25 km a fortnight
}

/* ---- GET /api/congestion ---- */
export interface CongestionBin {
  alt_bin_km: number;
  inc_bin_deg: number;
  object_count: number;
}

/** One of the five shells that hold the most, with the operator that has the most objects in it:
    null when none of them has an owner on record. */
export interface FullShell extends CongestionBin {
  operator_id: number | null;
  operator_name: string | null;
  operator_objects: number | null;
}

export interface CongestionResponse {
  bins: CongestionBin[];
  /** Absent from an API that predates it. */
  fullest?: FullShell[];
}

/* =============================================================================
   Review area — the gold_case arbitration workbench (api/routers/review.py).
   The read DTOs mirror the router's responses; the evidence shape mirrors the
   packet scripts/build_gold_queue.py writes into gold_case.evidence (JSONB).
   ============================================================================= */

export type Verdict = "correct" | "incorrect" | "partial" | "unresolvable";

/* ---- GET /api/review/stats ---- */
export interface ReviewStratum {
  case_type: string;
  total: number;
  labeled: number;
  dossiers_ready: number; // AI-research dossiers landed for this stratum (grows over time)
  correct: number;
  incorrect: number;
  partial: number;
  unresolvable: number;
}

export interface ReviewStats {
  strata: ReviewStratum[];
  overall: ReviewStratum & { total: number; labeled: number };
  accuracy_so_far: number | null;
}

/* ---- GET /api/review/cases ---- */
export type ReviewOnly = "unlabeled" | "labeled" | "all";

export interface ReviewCaseRow {
  case_id: number;
  case_type: string;
  subject_ref: string;
  question: string;
  verdict: Verdict | null;
  labeled_at: string | null;
  has_dossier: boolean; // an AI-research dossier exists for this case
}

export interface ReviewCasesResponse {
  rows: ReviewCaseRow[];
  total: number;
}

/* ---- GET /api/review/next ---- */
export interface ReviewNextResponse {
  next_case_id: number | null;
}

/* ---- evidence JSONB (per stratum; see build_gold_queue.satellite_evidence) ---- */
export interface GoldAssertion {
  attribute: string;
  value: string;
  source: string;
  observed_at: string | null;
}

export interface GoldIdentifier {
  id_type: string;
  id_value: string;
  source: string;
  confidence: number;
}

export interface GoldOwnerSegment {
  operator: string | null;
  role: string;
  valid_from: string | null;
  valid_to: string | null;
  source: string;
}

export interface GoldResolved {
  status: string | null;
  status_source: string | null;
  owner: string | null;
  owner_history: GoldOwnerSegment[];
}

/** One satellite's full evidence packet. The stratum-specific conflict blocks are optional and
    carry the already-canonicalized values (e.g. status_conflict.satcat_canonical). */
export interface GoldSatelliteEvidence {
  satellite_id: number;
  norad_id: number | null;
  cospar_id: string | null;
  jcat: string | null;
  canonical_name: string | null;
  object_type: string | null;
  launch_date: string | null;
  decay_date: string | null;
  perigee_km: number | null;
  apogee_km: number | null;
  orbital_regime: string | null;
  identifiers: GoldIdentifier[];
  assertions: GoldAssertion[];
  resolved: GoldResolved;
  owner_dispute?: Record<string, unknown>;
  status_conflict?: Record<string, unknown>;
  decay_conflict?: Record<string, unknown>;
  type_conflict?: Record<string, unknown>;
  stale_owner?: Record<string, unknown>;
  missed_join?: Record<string, unknown> & { candidate?: GoldSatelliteEvidence };
}

/** ambiguous_cospar cases carry no single satellite — they hold the cluster instead. */
export interface GoldCosparEvidence {
  cospar: string;
  n_satellites: number;
  satellites: GoldSatelliteEvidence[];
}

export type GoldEvidence = GoldSatelliteEvidence | GoldCosparEvidence;

export function isCosparEvidence(ev: GoldEvidence): ev is GoldCosparEvidence {
  return Array.isArray((ev as GoldCosparEvidence).satellites);
}

/* ---- AI-research dossier (gold_dossier; LEFT-JOINed onto the case detail) ----
   Written by research agents over time — present for some cases, null for others; that absence is
   expected, not an error. The human reviewer stays the adjudicator; this is a suggestion. */
export type DossierConfidence = "high" | "medium" | "low";

export interface DossierEvidence {
  claim: string;
  source_name: string;
  url: string;
}

export interface Dossier {
  recommended_verdict: Verdict;
  recommended_answer: string | null;
  confidence: DossierConfidence;
  summary: string; // plain-language explainer: what is going on + why this call
  evidence: DossierEvidence[];
  caveats: string | null;
  researched_at: string;
  agent_model: string | null;
}

/* ---- GET /api/review/cases/{id} ---- */
export interface ReviewCaseDetail {
  case_id: number;
  case_type: string;
  satellite_id: number | null;
  subject_ref: string;
  question: string;
  system_answer: string;
  evidence: GoldEvidence;
  verdict: Verdict | null;
  corrected_answer: string | null;
  verdict_notes: string | null;
  labeled_at: string | null;
  dossier: Dossier | null;
}

/* ---- POST /api/review/cases/{id}/verdict ---- */
export interface VerdictSubmit {
  verdict: Verdict;
  corrected_answer?: string;
  notes?: string;
  overwrite?: boolean;
}

export interface VerdictResponse {
  ok: boolean;
  verdict: {
    case_type: string;
    subject_ref: string;
    verdict: Verdict;
    corrected_answer: string | null;
    verdict_notes: string | null;
    labeled_at: string | null;
  };
}

/* ---- GET /api/buses (Bus Benchmarks) ----
   One leaderboard row per manufacturer group or bus model. Numeric metric fields are null when
   the underlying cohort is empty (behavior-unobserved fleets); every metric ships with its n. */
export type BusGroup = "manufacturer" | "bus";
export type BusSort =
  | "fleet"
  | "on_orbit"
  | "active"
  | "tto"
  | "station_keeping"
  | "sk_share"
  | "decayed_share"
  | "lifetime"
  | "compliance"
  | "coverage"
  | "name";

export interface BusRow {
  slug: string;
  name: string;
  manufacturer_country?: string | null; // manufacturer rows
  /** manufacturer rows of a search: the longer name that it found, "Hughes …" for HEC */
  found_as?: string | null;
  org_count?: number;
  bus_model_count?: number;
  primary_manufacturer?: string | null; // bus rows
  primary_manufacturer_slug?: string | null;
  manufacturer_count?: number;
  fleet_total: number;
  fleet_on_orbit: number;
  fleet_active: number;
  decayed_count: number;
  decayed_share_pct: number | null;
  lifetime_n: number;
  median_lifetime_years: number | null;
  tto_n: number;
  median_days_to_operational: number | null;
  sk_n: number;
  station_keeping_share_pct: number | null;
  p50_station_keeping_km: number | null;
  disposal_n: number;
  disposal_compliance_pct: number | null;
  gp_n: number;
  gp_coverage_pct: number | null;
}

export interface BusesResponse extends Paginated<BusRow> {
  group: BusGroup;
  sort: string;
  dir?: "asc" | "desc"; // the direction actually applied (the key's natural one when unsent)
  min_n: number;
  /** for a search that finds nothing: how many the other board has */
  elsewhere?: { group: BusGroup; total: number } | null;
}

/* ---- GET /api/buses/{slug} ---- */
export interface BusConstituent {
  slug: string | null;
  name: string | null;
  fleet_total: number;
  fleet_on_orbit: number;
}

export interface BusOrgRef {
  code: string;
  org_name: string | null;
  rollup_source: string | null;
  fleet_total: number;
}

export interface BusSatellite {
  satellite_id: number;
  norad_id: number | null;
  cospar_id: string | null;
  canonical_name: string;
  canonical_status: string;
  launch_date: string | null;
  bus_model: string | null;
  manufacturer_name: string | null;
  gp_days: number;
  sk_median_stddev_km: number | null;
  days_to_operational: number | null;
  lifetime_days: number | null;
  source: string;
  source_key: string;
  ingest_run_id: number;
  rollup_source: string | null;
  bus_uncertain: boolean;
  manufacturer_uncertain: boolean;
}

export interface BusMetricCoverage {
  n: number;
  of: number;
}

export interface BusProvenanceSummary {
  source: string;
  ingest_run_id: number | null;
  built_at: string | null;
  uncertain_attributions: number;
  methodology_version: string;
  metric_coverage: Record<string, BusMetricCoverage>;
  receipts: string;
}

/** Additive participation metric (methodology v1.6): manufacturer cohorts only, null for
 *  bus models. fleet_total stays prime-position-only; participated_total also counts joint
 *  builds where the cohort holds a non-first position. Detail payload only, by design. */
export interface BusParticipation {
  participated_total: number;
  co_builder_credits: number;
  note: string;
  receipts: string;
}

/** Forward signal (methodology v1.7, informational): pending FCC applications filed by the
 *  cohort's own corporate group, joined by curated applicant FRN. Null for bus models, for
 *  cohorts with no filings, and for operator-only applicants (applicant is not builder). */
export interface BusPendingApplications {
  pending_n: number;
  latest_filed: string | null;
  sample: {
    file_number: string;
    date_filed: string | null;
    satellite_name: string | null;
    applicant_name: string | null;
    description: string | null;
  }[];
  note: string;
  receipts: string;
}

export interface BusDetail {
  kind: BusGroup;
  benchmark: BusRow & Record<string, unknown>;
  /** the manufacturer's name in full, where that says more than the one in `benchmark` */
  full_name?: string | null;
  constituents: BusConstituent[];
  orgs: BusOrgRef[];
  satellites_sample: BusSatellite[];
  participation: BusParticipation | null;
  pending_applications: BusPendingApplications | null;
  /** Null on a retired cohort: live receipts cannot be offered for a cohort that no longer
   *  resolves, and a link that resolved to something else would be worse than none. */
  provenance: BusProvenanceSummary | null;
  /** What else has this slug: the bus model called as a manufacturer is, or the other way round. */
  also_exists_as?: { kind: BusGroup; slug: string; name: string; fleet_total: number } | null;
  /** Set when the requested slug retired into another cohort by a merge; names the slug asked
   *  for, while the payload is the survivor's. */
  aliased_from?: string | null;
  /**
   * Set when the slug was published, no longer resolves live, and did NOT merge into anything,
   * so there is no survivor to redirect to. The benchmark shown is the last archived snapshot
   * exactly as published and is not current; the live sections come back empty rather than
   * reconstructed.
   */
  retired?: {
    is_retired: boolean;
    last_published_month: string;
    methodology_version: string;
    explanation: string;
  } | null;
  correction_channel: string;
}

/* ---- GET /api/buses/{slug}/provenance ---- */
export interface BusReceiptRow {
  satellite_id: number;
  norad_id: number | null;
  cospar_id: string | null;
  canonical_name: string;
  canonical_status: string;
  value: string | number | boolean | null;
  bus_model: string | null;
  manufacturer_name: string | null;
  source: string;
  source_key: string;
  ingest_run_id: number;
  rollup_source: string | null;
  bus_raw: string | null;
  manufacturer_raw: string | null;
  bus_uncertain: boolean;
  manufacturer_uncertain: boolean;
  /** Present on role=participated receipts only: where in the joint-build string the
   *  credit sits (1 = prime) and how many builders the string named. */
  credit_position?: number;
  credit_arity?: number;
}

export interface BusProvenanceResponse {
  kind: BusGroup;
  slug: string;
  name: string;
  metric: string;
  role: "prime" | "participated";
  cohort: string;
  rows: BusReceiptRow[];
  total: number;
  methodology_version: string;
}

/* ---- GET /api/filings/pending ---- */
export interface PendingFiling {
  filing_key: number;
  file_number: string;
  callsign: string | null;
  app_type_code: string | null;
  status_code: string | null;
  status_date: string | null;
  last_action: string | null;
  date_filed: string | null;
  date_last_update: string | null;
  satellite_name: string | null;
  itu_name: string | null;
  orbit_location: string | null;
  description: string | null;
  applicant_name: string | null;
  applicant_frn: string | null;
  /** Bus Benchmarks cohort whose corporate group filed this (curated FRN link), else null. */
  applicant_slug: string | null;
  /** Harvested ICFS attachment count (0 when the filing is outside the harvested scope). */
  documents_n: number;
  note_summary: string | null;
  note_key_points: string[] | null;
  note_source_doc: string | null;
  note_source_pages: string | null;
  /**
   * Schedule S summary, parsed deterministically from the filing's own FCC-generated Tech Report
   * and served only after each value was re-checked against the page it cites. Null throughout
   * when the filing has no Schedule S, which is a coverage fact rather than an error: the form is
   * present for 65 of the 136 filings with a harvested document inventory.
   */
  spec_orbit_type: string | null;
  spec_network_name: string | null;
  spec_total_satellites: number | null;
  spec_planes_n: number | null;
  /** Mean altitude range across planes. Excludes lunar sentinels; see spec_implausible_n. */
  spec_alt_min_km: number | null;
  spec_alt_max_km: number | null;
  spec_incl_min_deg: number | null;
  spec_incl_max_deg: number | null;
  /**
   * Planes whose filed apogee is outside 150-50,000 km. Not a parse error: Schedule S has no field
   * for a translunar trajectory, so lunar applicants file sentinels (Intuitive Machines and
   * Lockheed file 1 km; Astrobotic files 99,999 km). They are excluded from the altitude range and
   * counted here so the exclusion is visible instead of silent.
   */
  spec_implausible_n: number | null;
  /**
   * Docket summary: how many filings share this callsign, granted and pending. Null when the
   * filing carries no callsign, which is a fact about the filing, not a gap. A docket is a
   * timeline, never a supersession chain (concurrent pending MODs on one authorization are the
   * normal case), and specs are never merged across a docket's filings.
   */
  docket_filings_pending: number | null;
  docket_filings_granted: number | null;
  docket_filings_total: number | null;
  docket_pending_amendments: number | null;
}

export interface DocketFiling {
  file_number: string;
  app_type_code: string | null;
  date_filed: string | null;
  status_code: string | null;
  date_grant: string | null;
  date_deny: string | null;
  date_dismiss: string | null;
  date_surrender: string | null;
  is_pending: boolean;
  /** True when this filing's own validated Schedule S extraction exists. Never inherited. */
  spec_available: boolean;
}

export interface FilingsMethodology {
  title: string;
  version: string;
  as_of: string;
  /** The living definitions on GitHub (docs/FCC_FILINGS_METHODOLOGY.md). */
  doc_url: string;
  purpose: string;
  data_sources: { name: string; role: string; url: string }[];
  pipeline: string[];
  coverage: Record<string, string | number>;
  docket_model: { model: string; why: string; scale: string };
  caveats: string[];
  no_llm: string;
}

export interface DocketResponse {
  callsign: string;
  summary: {
    callsign: string;
    filings_total: number;
    filings_pending: number;
    filings_granted: number;
    pending_amendments: number;
    first_filed: string | null;
    last_filed: string | null;
  } | null;
  timeline: DocketFiling[];
  note: string;
}

export interface PendingFilingsResponse {
  rows: PendingFiling[];
  total: number;
  newest_filed: string | null;
  note: string;
}

export interface FilingDocument {
  file_number: string;
  doc_name: string;
  doc_date: string | null;
  download_url: string;
  fetched_at: string;
}

export interface FilingDocumentsResponse {
  file_number: string;
  documents: FilingDocument[];
  analyst_note: {
    summary: string;
    key_points: string[] | null;
    source_doc: string | null;
    source_pages: string | null;
    noted_at: string;
  } | null;
  source: string;
}

/* ---- GET /api/environment ---- */
export interface EnvironmentRow {
  day: string;
  kp_max: number | null;
  ap_avg: number | null;
  ap_max: number | null;
  f107_obs: number | null;
  f107_obs_center81: number | null;
  /** OBS = observed, INT = interpolated, PRD = CelesTrak prediction (never carries drag). */
  f107_data_type: string | null;
  storm_level: string | null;
  sats_observed: number | null;
  /** Fleet-wide median one-day SMA change (meters) over LEO consecutive-day element pairs;
   *  maneuver-robust by construction. Null on withheld days (<500 pairs) and forward rows. */
  median_dsma_m: number | null;
  p10_dsma_m: number | null;
  p90_dsma_m: number | null;
}

export interface EnvironmentResponse {
  rows: EnvironmentRow[];
  latest_observed: {
    day: string;
    kp_max: number | null;
    ap_avg: number | null;
    ap_max: number | null;
    storm_level: string | null;
    f107_obs: number | null;
    f107_obs_center81: number | null;
  } | null;
  worst_drag_day: {
    day: string;
    storm_level: string | null;
    kp_max: number | null;
    ap_avg: number | null;
    sats_observed: number | null;
    median_dsma_m: number | null;
  } | null;
  note: string;
  attribution: string;
}

/* ---- GET /api/buses/history/{slug} ---- */
export interface BusSnapshot {
  snapshot_month: string;
  display_name: string;
  metrics: Record<string, number | string | null>;
  methodology_version: string;
  created_at: string;
}

export interface BusHistory {
  kind: BusGroup;
  slug: string;
  snapshots: BusSnapshot[];
}

/* ---- GET /api/buses/methodology ---- */
export interface BusMethodologyMetric {
  key: string;
  label: string;
  definition: string;
  source: string;
}

export interface BusMethodology {
  version: string;
  updated_at: string;
  title: string;
  doc_url: string;
  purpose: string;
  data_sources: { name: string; role: string; url: string }[];
  inclusion: string;
  cohort_minimum: number;
  attribution: string[];
  metrics: BusMethodologyMetric[];
  limitations: string[];
  provenance_guarantee: string;
  correction_channel: string;
  refresh: string;
}

/* =============================================================================
   Reachability: "stand here, what can I receive". Two endpoints: a live sweep
   of everything above an observer's horizon, and the pass schedule for one
   object. Frequencies arrive in Hz (render as MHz, 3 decimals); timestamps are
   ISO UTC; fcc.frequency_range is a multi-line band list (render preserving
   line breaks); satnogs.citation is free text and only sometimes a URL.
   ============================================================================= */

export type ReachabilityRf = "only" | "all";

export interface ReachabilityObserver {
  lat: number;
  lon: number;
  alt_m: number;
  min_elev: number;
}

/** One SatNOGS DB transmitter entry (CC BY-SA 4.0; keep the attribution line). */
export interface SatnogsTransmitter {
  description: string;
  type: string;
  downlink_low: number | null;
  downlink_high: number | null;
  uplink_low: number | null;
  mode: string | null;
  baud: number | null;
  service: string | null;
  citation: string;
  unconfirmed: boolean;
}

/** One FCC license match; match_tier says how it matched (e.g. constellation). */
export interface FccLicense {
  call_sign: string;
  licensee: string | null;
  service: string | null;
  frequency_range: string | null;
  grant_type: string | null;
  match_tier: string;
}

/* ---- GET /api/reachability ---- */
export interface VisibleSatellite {
  norad_id: number;
  name: string;
  elevation_deg: number;
  azimuth_deg: number;
  range_km: number;
  element_epoch: string;
  satnogs: SatnogsTransmitter[];
  fcc: FccLicense[];
}

export interface ReachabilityResponse {
  observer: ReachabilityObserver;
  computed_at: string;
  candidates_screened: number;
  // everything above the floor, of which `visible` holds the highest; absent from an older API
  visible_total?: number;
  visible: VisibleSatellite[];
  attribution: string;
}

/* ---- GET /api/reachability/passes ---- */
export interface SatellitePass {
  rise: string;
  rise_azimuth_deg: number;
  peak: string;
  peak_elevation_deg: number;
  peak_azimuth_deg: number;
  set: string;
  set_azimuth_deg: number;
  duration_s: number;
  // The flags are absent from an older API, whose first pass began at the request.
  in_progress?: boolean; // up now, so the rise and maybe the peak lie in the past
  always_up?: boolean; // never below the floor: rise and set are the edges of the window
  up_at_start?: boolean; // up since before the scan began: `rise` is the start of the scan
  up_at_end?: boolean; // still up when the scan ended: `set` is the end of the scan
}

export interface ReachabilityPassesResponse {
  norad_id: number;
  name: string;
  observer: ReachabilityObserver;
  window_hours: number;
  element_epoch: string;
  passes: SatellitePass[];
  satnogs: SatnogsTransmitter[];
  fcc: FccLicense[];
  attribution: string;
}

/* ---- GET /api/stories (docs/specs/landing-stories.md) ----
   Facts only: counts, dates and names. The landing phrases them (lib/stories.ts). */
export interface StoriesMonth {
  month: string; // YYYY-MM
  launched: number; // payloads
  reentered: number; // payloads
  partial: boolean; // the month has not ended yet
}

export interface StoriesLaunch {
  launch_key: string; // YYYY-NNN, oei_launch_key of the COSPAR id
  date: string;
  lead_name: string;
  lead_satellite_id: number;
  payloads: number;
  objects: number; // payloads plus rocket bodies and debris cataloged with the launch
  owner: string | null; // the most common current owner, as cataloged
  owner_attributed: boolean; // false: the owner is only a country-level placeholder
  owners: number; // distinct owners among the payloads
}

export interface StoriesReentry {
  satellite_id: number;
  name: string;
  date: string;
  decay_precision?: DecayPrecision; // of the date; absent from an older API
  launched: string | null; // as cataloged: Zarya's 1998-11-20 for every ISS-deployed satellite
  owner: string | null;
  // COSPAR 1998-067 other than A; optional while an older API is deployed
  deployed_from_iss?: boolean;
  released?: string | null; // the day the station released it, per GCAT's SDate
}

/** One Space-Track 60-day reentry prediction (api/routers/reentries.py). A prediction, never a
    decay: the resolver and the decay dates do not read it. */
export interface UpcomingReentry {
  norad_id: number;
  satellite_id: number | null; // null for an object the graph has not matched yet
  name: string | null;
  object_type: string | null; // PAYLOAD, ROCKET_BODY, DEBRIS, UNKNOWN; null when unmatched
  owner: string | null;
  owner_id?: number | null; // the owner's operator id; absent from an older API
  predicted_date: string;
  msg_epoch: string | null; // when Space-Track issued the prediction
}

export interface UpcomingReentries {
  as_of: string | null; // the newest prediction's issue date; null before the first pull
  pulled_at: string | null;
  window_days: number;
  predicted_through: string;
  counts: {
    payload: number;
    rocket_body: number;
    debris: number;
    unknown: number;
    starlink: number; // payloads whose name starts with "Starlink"
  };
  rows: UpcomingReentry[]; // payloads first, then by predicted date
}

export interface StoriesConstellation {
  key: "starlink" | "oneweb" | "kuiper" | "qianfan" | "guowang";
  operator: string;
  in_orbit_now: number; // payloads in orbit today that carry this company owner
  added_12m: number; // payloads launched in the 12 months ending at complete_through
  series: { month: string; in_orbit: number }[]; // month-ends through complete_through
}

export interface StoriesResponse {
  as_of: string;
  launches_monthly: StoriesMonth[];
  last_30d: { launches: number; payloads_launched: number; payloads_reentered: number };
  recent_launches: StoriesLaunch[];
  reentries: {
    window_days: number;
    payloads: number;
    starlink: number; // name match: "Starlink..."
    starlink_v1: number; // name match: "Starlink V1.0..."
    notable: StoriesReentry[];
  };
  constellations: StoriesConstellation[];
  attribution: {
    pending_payloads: number;
    since: string | null;
    complete_through: string | null;
  };
  active_fleet: {
    total: number;
    top: { operator: string; n: number; pct: number }[];
    country_only: number; // owner only a SATCAT country or placeholder code, or none on record
    other: number;
  };
  storms: { day: string; level: string; kp_max: number }[]; // newest first
}

/* ---- GET /api/changes (docs/specs/nightly-changes.md) ----
   What the newest catalog reads changed on this site, against the reads before them. */
export interface ChangesFeed {
  source: "satcat" | "gcat" | "spacetrack_decay";
  run?: number; // the number of its newest read; an API of before nights were kept has none
  as_of: string; // the UTC day of that read
  since: string | null; // the day of the read it is compared with; null when that is not known
  opened: number; // values it had not given before
  left_out: "bulk" | "other_night" | null; // why the groups hold nothing from it; null: they do
}

export interface ChangedObject {
  satellite_id: number;
  name: string;
  cospar_id: string | null;
  object_type: string; // PAYLOAD, ROCKET_BODY, DEBRIS, UNKNOWN
}

export interface ChangesGroup<T extends ChangedObject> {
  total: number;
  payloads: number;
  rows: T[]; // payloads first; at most ten, except on the page of a night
}

export type CatalogedObject = ChangedObject & { launched: string | null };
export type RenamedObject = ChangedObject & { was: string };
export type StatusChange = ChangedObject & { status: string; was: string | null };
export type ReenteredObject = ChangedObject & {
  date: string;
  decay_precision?: DecayPrecision; // of the date; absent from an older API
};

export interface ChangesResponse {
  as_of: string | null; // null before the first catalog read
  feeds: ChangesFeed[];
  cataloged: ChangesGroup<CatalogedObject>; // no catalog listed them before
  renamed: ChangesGroup<RenamedObject>;
  status: ChangesGroup<StatusChange>;
  reentered: ChangesGroup<ReenteredObject>;
}

/** GET /api/nights/{as_of}: a night the graph build kept, with all its rows. */
export interface NightResponse extends ChangesResponse {
  as_of: string;
  told_at: string; // when what it says last changed
  earlier: string | null; // the days of the nights beside it
  later: string | null;
}

/** One line of GET /api/nights: how many of each group. */
export interface NightInNumbers {
  as_of: string;
  reloaded: ChangesFeed["source"][]; // catalogs that changed all at once: not news, so not counted
  cataloged: number;
  renamed: number;
  status: number;
  reentered: number;
}

export interface NightsResponse {
  total: number;
  rows: NightInNumbers[]; // newest first
}

/* ---- GET /api/starlink (api/routers/starlink.py) ----
   The Starlink hub. A Starlink satellite is a PAYLOAD whose name starts with "Starlink"
   (TINTIN prototypes excluded), not a SpaceX-owned payload: the name rule keeps counting
   through launches the catalogs have not attributed to an owner yet. */
export interface StarlinkMonth {
  month: string; // YYYY-MM
  launched: number;
  reentered: number;
  in_orbit: number; // at month end, or at as_of for the partial month
  partial: boolean; // the month has not ended yet
}

export interface StarlinkLaunch {
  date: string;
  payloads: number;
  lead_satellite_id: number;
  lead_name: string;
}

export interface StarlinkReentry {
  satellite_id: number;
  name: string;
  norad_id: number | null;
  date: string;
  decay_precision?: DecayPrecision; // of the date; absent from an older API
  launched: string | null;
}

export interface StarlinkResponse {
  as_of: string;
  in_orbit: number; // launched <= as_of and not reentered by as_of
  operational: number | null; // of those, latest canonical status ACTIVE; null when unavailable
  launched_total: number;
  reentered_total: number;
  year: number; // calendar year of as_of
  launched_ytd: number;
  reentered_ytd: number;
  reentered_30d: number; // decay date in (as_of - 30 days, as_of]
  first_launch: string | null;
  monthly: StarlinkMonth[]; // first launch month through as_of's month, oldest first
  recent_launches: StarlinkLaunch[]; // newest first, up to 10
  recent_reentries: StarlinkReentry[]; // newest first, up to 10
}
