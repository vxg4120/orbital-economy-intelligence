# Bus Benchmarks Methodology

**Version 1.11, updated 2026-12-22.**

This document is the normative definition of every number the Bus Benchmarks feature publishes
(the `/api/buses` endpoints, the BUSES view of the Orbital Terminal, and the `bus_benchmarks` /
`bus_detail` MCP tools). Any change to a metric definition, threshold, inclusion rule, or
attribution rule bumps the version here and in the API (`/api/buses/methodology` returns the
current version), and is recorded in the Changelog at the bottom. Monthly snapshots store the
version that produced them, so any published figure can be interpreted against the exact rules
that were in force when it was computed.

## 1. Purpose

Bus Benchmarks is an independent, provenance-tracked performance scoreboard for satellite buses
(spacecraft platforms), aggregated two ways: by manufacturer and by bus model. It answers
questions the trade press and procurement teams usually answer with anecdote: how large is a
platform's flown fleet, how quickly do its satellites reach their operational orbit, what share
of them actively hold station, how long do they live, and how do they end.

It is built entirely from public data, computes behavior from orbital element history rather
than from vendor claims, and publishes every definition, denominator and caveat. Where the data
cannot support a number, the number is absent and the coverage column says why.

## 2. Data sources

| Source | Role | Reference |
|---|---|---|
| GCAT satcat (Jonathan McDowell) | Bus model and manufacturer attribution per cataloged object (`Bus`, `Manufacturer` columns) | https://planet4589.org/space/gcat/ |
| GCAT orgs | Organization registry: resolves manufacturer codes to organizations, with class and parent hierarchy | https://planet4589.org/space/gcat/data/tables/orgs.html |
| GP element history (Space-Track, CelesTrak) | Orbital behavior: the daily semi-major-axis series behind the station-keeping and orbit-raising metrics (decay dates come from the identity graph in the next row) | https://celestrak.org/NORAD/elements/ and https://www.space-track.org |
| OEI identity graph | The satellite crosswalk (GCAT ids to canonical satellites), canonical status history, and resolved decay dates | this repository, `db/migrations/0004_identity.sql` |

GCAT is used under its license terms as the attribution source; the behavioral layer is computed
independently in this repository from GP element sets aggregated into the `sat_daily` daily
series (`metrics/caggs.sql`).

## 3. Inclusion criteria

* Payload objects only: GCAT object type beginning with `P`. Rocket stages and debris are
  excluded even where GCAT records a platform for them, because bus benchmarking is about
  spacecraft platforms.
* An object enters the benchmark when the latest OK GCAT snapshot attributes a bus model
  and/or a manufacturer to it, and the object resolves to a canonical satellite under the
  four-rule join described in section 4.1: by its permanent NORAD id when the row carries
  one, else by the catalog number its GCAT key names (`S<n>` is NORAD n), else through the
  COSPAR crosswalk to an anchored satellite, else as provisional slot occupancy. Neither of
  the catalogs' provisional keys is stable on fresh launches (GCAT renumbered 67 of 73
  Transporter-17 catalog ids against their pieces in one release, then re-identified 41 of 73
  slot occupants in another without moving any key), which is why the permanent id outranks
  every crosswalk and the join rule is published per row.
* Counting convention: this scoreboard counts spacecraft that have launched and been
  cataloged. It does not count buses that a manufacturer has built or delivered but that have
  not flown, and it does not count hosted payloads riding on someone else's bus as separate
  spacecraft. A manufacturer's own published total may therefore exceed the fleet shown here.
* Provisional identifications: a spacecraft that has not yet been assigned a permanent NORAD
  id is identified by the catalog provisionally, and that identification can change. Between
  the releases of 2026-07-21 and 2026-07-27, GCAT re-identified which satellite occupies 41 of
  the 73 Transporter-17 slots without moving any key. Fleet counts that include such objects
  are snapshot statements rather than settled ones. As of v1.5 the split is published:
  `provisional_n` counts such rows per cohort, each row carries its `join_rule`, and
  `state=anchored` serves anchored-only aggregations on request.
* Cohort floor: leaderboards default to cohorts of at least 5 satellites (`min_n=5`). The floor
  is a presentation-layer filter, configurable per request down to 1; the views themselves
  aggregate every cohort so the floor never changes stored numbers.

Build implementation: `identity/bus.py` (rules), `scripts/build_bus.py` (runner),
`db/migrations/0009_satellite_bus.sql` (schema).

## 4. Attribution and resolution rules

### 4.1 Manufacturer resolution

* GCAT's `Manufacturer` column carries an org code (for example `SPXS`, `CALT`). Codes resolve
  against the latest GCAT orgs snapshot (`raw_gcat_orgs`).
* Co-manufactured objects (`NPOL/KOMET`) attribute to the first-listed org. This is our
  convention and not a GCAT semantic, and earlier versions of this document wrongly presented it
  as one. GCAT does not document what the slash means or whether order is significant, and in the
  2026-07-27 snapshot 8 org pairs appear in both orders (`AEROAC/BALL` alongside `BALL/AEROAC`),
  which is not consistent with position encoding primacy. The full code list is preserved per
  satellite in `manufacturer_codes`, so a co-builder is recorded even when it is not credited,
  and the leaderboard consequently understates organizations that are frequently listed second.
  For the Terran Orbital group of codes the difference is 56 satellites credited against 79
  recorded, so the shortfall is real and measurable rather than hypothetical.
* Since v1.6 that shortfall is published rather than only acknowledged, as an **additive
  participation metric**. Every position in the joint-build string is expanded into a credit
  (`satellite_manufacturer_credit`, one row per satellite and credited cohort, recording the
  position and the number of builders named) and resolved through the exact same parent
  rollup and operator merge as the headline attribution, never through the operator name
  graph. The headline does not move: `fleet_total` remains a count of prime (first-listed)
  positions only, and `participated_total` appears on the detail payload only, never on the
  leaderboard, never in frozen snapshots, and never as a sort key. Each number reconciles
  against its own receipt set: the provenance endpoint's default `role=prime` returns exactly
  `fleet_total` rows, and `role=participated` returns exactly `participated_total` rows, each
  carrying the credited position. A `?` on a non-first token is a GCAT guess about who else
  was involved and is not promoted into a credit (19 such positions are currently dropped);
  the prime position keeps its row regardless, because the headline publishes
  `manufacturer_uncertain` rather than dropping uncertain attributions. Crediting every
  position raises Terran Orbital from 19 to 40 satellites, or from 56 to 79 counting its
  Tyvak subsidiary, and those are the defensible sentences: any percentage quoted from this
  feature must state which of those denominators it uses.
* A `?` marks the attribution uncertain in GCAT. On a compound value the marker attaches to the
  individual code (`RAYM?/GSFC`) rather than to the end of the string, so it is stripped per code.
  The marker is stripped for grouping and stored as a boolean flag (`manufacturer_uncertain`), so
  uncertain rows are counted but visibly flagged, never silently promoted to certain.
* After the GCAT rollup, an operator-identity layer merges cohorts whose rolled-up group codes
  resolve to the same organization in the platform's curated operator graph. The layer is
  strictly merge-only: it can join cohorts that are the same real-world company under different
  GCAT codes, and it structurally cannot split one, because it keys on the rolled-up group code
  rather than the leaf. When cohorts merge, the surviving slug and display name belong to the
  incumbent group code with the largest fleet, with ties broken by code order; that rule is a
  published-URL commitment, pinned by tests. Every slug the merge retires gets a permanent
  redirect recorded in `benchmark_slug_alias`, so `/buses/{old}` keeps serving the surviving
  cohort with an explicit `aliased_from` field, and the retired slug's frozen monthly series
  names its continuation. Group codes the operator graph does not recognize keep their incumbent
  cohort untouched.
* Every attributed satellite records how its catalog row was joined to its canonical
  identity, published per row as `join_rule` with four values. `anchored_norad` means the
  catalog row itself carries the permanent NORAD id, a key that has never been observed to
  move (the platform measures this nightly and publishes the measurement in its data quality
  report). `anchored_jcat_number` means the row carries no NORAD id but its GCAT key does:
  in GCAT's numbering the key `S<n>` is catalog number n, so the row attributes to the
  anchored satellite whose NORAD id is n, ahead of any COSPAR lookup, because on the
  ISS-deployed cubesats GCAT's piece letter is one off SATCAT's for the same object and a
  piece lookup lands on the deployment neighbour. `anchored_cospar` means the row reached an
  anchored satellite through the COSPAR crosswalk. `provisional_slot` means the satellite
  has no permanent id yet, so the attribution is a dated observation of slot occupancy rather
  than a settled identity.
  Provisional fleets stay on the leaderboard, counted per cohort in `provisional_n`, because
  they are the newest and most commercially interesting cohort and the catalogs' name-level
  attribution is stable even while slot assignments move; readers who want settled
  identifications only can pass `state=anchored`, which excludes provisional rows from the
  aggregation. A companion flag, `key_churn_observed`, marks joins that rode a key the
  platform's churn ledger has seen reassigned.
* Manufacturer rollup is undated, current-state attribution. A satellite is credited to the
  corporate group that owns the factory today, not the one that owned it on build day, because
  no build date exists in any source catalog and launch dates postdate builds by months to
  years. The build never reads the operator graph's dated relationship edges, whose dates are
  founding dates rather than acquisition dates.

### 4.2 Parent rollup (manufacturer grouping)

Manufacturer leaderboard rows are grouped at the corporate-group level, resolved as follows:

* Follow the GCAT orgs `Parent` chain upward from the attributed org, but only through parents
  whose GCAT `Class` is `B` (business). The walk stops before any non-business parent.
* Effect: plant-level subsidiaries roll up to their corporate group (Boeing El Segundo `BOES`
  rolls to Boeing `BOE`; Kuiper Systems `KUIP` rolls to Amazon `AMAZ`), while state design
  bureaus and academies do not collapse into ministries or space agencies (NPO PM stays NPO PM
  rather than becoming the Soviet ministry `MOM`; RKK Energiya does not become Roskosmos;
  Chinese academy-level manufacturers such as CALT and SAST stay at academy level rather than
  collapsing into CASC).
* Curated overrides: exactly one, `SPXS` (SpaceX Seattle, GCAT's code for the Starlink
  manufacturing works, which GCAT leaves unparented) rolls up to `SPX` (SpaceX). Satellites
  resolved through an override carry `rollup_source = 'gcat_orgs+override'`; the full traversal
  path from leaf code to group code is stored per satellite (`rollup_path`).
* Curated aliases (since v1.9, `identity/manufacturer_aliases.yml`): after the walk, sibling
  group codes that GCAT keeps separate by era or legal shell but that are one company join
  under an explicitly named survivor. The walk cannot make these joins because the codes share
  no business-class parent, and GCAT's own unified code column (`UCode`) is the evidence for
  them. Current entries: `NPOPMR` (NPO PM, Russian era) and `RESH` (ISS Reshetnev, the same
  Zheleznogorsk bureau since 2008) join `NPOPM`, displayed as "ISS Reshetnev (NPO PM)", Russia;
  `LAC` (Lockheed Aircraft, to 1995) joins `LM` (Lockheed Martin), the same works under the
  undated current-state rule. Rows rewritten this way carry `rollup_source = 'curated_alias'`
  and a `rollup_path` ending in the surviving code. Every retired slug is recorded in
  `benchmark_slug_alias` at build time, so the URL contract of section 4.1 holds unchanged.
  The same file corrects GCAT short names that are typos or truncations (`ONEWUS` "One Web"
  reads OneWeb; `ISAC` "ISRO SAC/Banga" reads ISRO Satellite Centre, Bangalore; `RESH`
  "Resehetnev ISS" reads ISS Reshetnev) at display only; the raw assertion is unchanged.
* Display names prefer the orgs short name, then the English name, then the native name.
  Cycle-guarded, depth-capped at 10.
* A manufacturer's country is the group org's state in GCAT, shown by name
  (`identity/countries.py`). A state code that table does not list is shown as GCAT writes it.

### 4.3 Bus model normalization

GCAT bus strings carry formatting variants; normalization is deliberately conservative:

* Whitespace collapsed and trimmed; a leading apostrophe (a GCAT name-formatting marker) is
  stripped.
* A trailing `?` (uncertain) is stripped and recorded as `bus_uncertain`.
* Placeholder values (`UNK`, `Unknown`, `TBA`, `None`) are dropped, not benchmarked as models.
* Casing and punctuation variants of the same model collapse to one entry keyed by a slug
  (lowercase, non-alphanumerics to `-`), displayed with the most common source spelling
  (`Corvus-Micro` and `Corvus Micro` merge). The `+` character is load-bearing in bus names
  (`BSS-702MP+` is a different variant from `BSS-702MP`) and is preserved in the key as
  `-plus`.
* Genuinely distinct variants are never merged: Starlink `V2M` and `V2MO` remain separate
  models. No family-level grouping is imposed beyond what the source string states, with one
  curated exception class (since v1.9): successive names of one platform. `FS-1300` and
  `LS-1300` fold into `SSL-1300`, displayed as "SSL-1300 (FS-1300 / LS-1300)", because they
  are the Loral 1300 bus under its Ford, SS/L and MDA-era names; its variants (`SSL-1300E`,
  `FS-1300HL`, ...) stay distinct. The retired slugs redirect via `benchmark_slug_alias`.

## 5. Metric definitions

All behavior metrics reuse the operator benchmark machinery in `metrics/benchmark_views.sql`
verbatim; the bus layer only re-aggregates the same per-satellite results by manufacturer and by
bus model (`metrics/bus_benchmarks.sql`). Every metric ships with its cohort size `n`.

### 5.1 Fleet size

`fleet_total` counts attributed payloads. `fleet_on_orbit` counts those whose latest canonical
status (from `satellite_status_history`) is not `DECAYED`; `fleet_active` counts status
`ACTIVE`. The same rule the platform's operator league table uses.

### 5.2 Median time to operational (`median_days_to_operational`, n = `tto_n`)

From `v_time_to_operational`: a LEO payload is deemed operational on the first day of its first
streak of 7 consecutive observed days within 15 km of its constellation shell's median
semi-major axis; the metric is days from launch to that day. A day outside that band ends a
streak; a day without an element set does not, because many satellites are not tracked every day.
A shell is the satellites of one operator in one 50 km altitude bin. Cohort restricted to shells
with at least 3 members, exactly like the per-operator rollup.

Since v1.11 a satellite counts only when its whole climb is on record:

* **Seen from the start.** Its first element set is at most 14 days after launch. For a satellite
  first seen later, the figure would be the day this history starts, not the day it arrived.
* **Tracked for at least 90 days.** Its last element set is at least 90 days after launch. A
  satellite launched last month looks settled wherever it waits before it climbs.
* **Measured to the highest orbit it has held.** That is the highest 30-day average over windows
  with at least 20 observed days in which the semi-major axis stayed within 15 km (the windows
  move in steps of five days). The latest orbit would be the wrong target: a fleet that is
  lowered after months in orbit would become operational on the day it was lowered.
* **Seen when it arrived.** It has an element set from the 7 days before the streak begins, or was
  launched in those days. Otherwise it arrived in a hole in the record, and the figure would be
  the day the record resumes. The record has such a hole from 11 to 19 July 2026: none of 58
  satellites checked has an element set from those days.

Three more have no value: a satellite that has held no orbit yet, one that now flies more than
15 km above every orbit it has held (it is still on its way up), and one whose own orbit is more
than 15 km from its shell's median (it only crosses the shell's band). Satellites without a value
are omitted, not counted as zero.

The first rule leaves most manufacturers without a figure. The element history starts at the end
of June 2025 for the eight fleets whose past year was loaded (SpaceX, Eutelsat, Amazon, Planet
Labs, Iridium, Spire, ICEYE and Capella Space) and on 7 July 2026 for all others, so nothing
launched more than two weeks before that can count. Satellites that share a rocket with many
others are often listed too late as well: ICEYE's of June and November 2025 had their first
element set 20 days or more after launch.

Four cases still read wrong. A satellite that is raised again later is measured to the higher
orbit. One that waits in a parking orbit for more than 90 days is measured to that orbit until
it climbs on. One that is released above its working orbit and stays there for a month is
measured to the release orbit. One that is released into its working orbit gets the day of its
first element set, which can be up to 7 days after launch.

### 5.3 Station-keeping share (`station_keeping_share_pct`, n = `sk_n`)

From `v_station_keeping_30d`: for each currently ACTIVE payload with GP history, take the
median of its rolling 30-day standard deviation of daily mean semi-major axis. A satellite
counts as station-keeping when that median is at or below 0.100 km, an empirically clean
separator between actively held orbits (Starlink medians near 0.04 km, OneWeb near 0.005 km)
and passively drifting spacecraft (Planet Doves near 0.7 km). The share is over `sk_n`, the
behavior-observed ACTIVE cohort, never over the whole fleet.

### 5.4 Station-keeping tightness (`p50_station_keeping_km`)

The cohort median of the same per-satellite medians, in km. Lower is tighter. Reported to 4
decimal places because the interesting differences are meters.

### 5.5 Decayed share and median lifetime (`decayed_share_pct`, `median_lifetime_years`, n = `lifetime_n`)

Decayed share is the fraction of the attributed fleet whose latest canonical status is
`DECAYED`. Median lifetime is the median of (decay date minus launch date) over decayed
payloads with both dates present. This is a survivor-censored statistic: satellites still
flying contribute nothing, so young fleets show short medians (early failures only) and the
number must be read together with `decayed_share_pct`.

Since v1.11 satellites released from the International Space Station are left out of the median.
The catalogs file them under the station's own launch of 20 November 1998, so a cubesat that flew
for a few months counted as having lived for decades.

### 5.6 Post-mission disposal, 5-year rule (`disposal_compliance_pct`, n = `disposal_n`)

From `v_deorbit_compliance`: for payloads whose latest status is `DECAYED` or `INACTIVE`,
compliant means the decay date falls within 5 years of the last observed ACTIVE status (the
FCC-style post-mission disposal rule). The rule is for low Earth orbit: a satellite that is still
up has failed it only when its last element set dips below 2,000 km. One that was retired to a
graveyard above GEO, or whose orbit is not on record, has no verdict.

Since v1.11 a satellite is judged only once those 5 years are over: compliant when it had
reentered by then, not compliant when no reentry by then is on record. Before, a satellite still
in orbit had no verdict at all, so every verdict was a pass and every published rate was 100%.
The status history behind the rule starts in July 2026, so every cohort publishes `n = 0` and no
rate until July 2031, which is the honest answer.

### 5.7 Behavior coverage (`gp_coverage_pct`, n = `gp_n`)

The share of the attributed fleet with at least one day in the `sat_daily` GP aggregate. This
is the denominator-honesty metric: every behavior metric above is computed only over observed
satellites, and this column says how large that slice is. Coverage is strongly LEO-biased
(the GP history backfill prioritized LEO); a GEO-heavy manufacturer with near-zero coverage has
near-zero behavior metrics not because its buses do nothing but because we do not observe them
yet.

### 5.8 Pending FCC applications (`pending_n`, informational, detail pages only)

The count of space-station applications filed with the FCC and not yet decided whose applicant
belongs to the same corporate group as the manufacturer cohort. An application is filed months
to years before launch, so this is the scoreboard's one forward-looking signal. A pending new
application can describe satellites that exist in no tracking catalog yet, while a pending
modification or special temporary authority can concern satellites that are already in orbit,
so the count is not a count of unlaunched satellites. It is informational rather than a benchmark metric: it
appears on detail payloads only, never on the leaderboard, never in frozen snapshots, and
never as a sort key, and it measures regulatory activity, not spacecraft or their behavior.

The join is a curated allowlist, not an inference. `identity/fcc_applicants.yml` maps FCC
Registration Numbers (FRN, the Commission's stable org-level identity) to cohort slugs, and an
application counts only when its applicant FRN is curated to the cohort, which is only done
where the same corporate group both builds satellites and files for its own systems (SpaceX,
Planet, Capella, Astranis, and about thirty others). Applicant is NOT builder in general:
incumbent operators who buy their spacecraft match no cohort and inherit nothing, and
operators whose builders are third parties are deliberately excluded. Every count reconciles
against its receipt set at `/api/filings/pending?applicant_slug={slug}`. Source: FCC IBFS
bulk data, public domain; "pending" is date-defined (filed, with no grant, denial, dismissal
or surrender date).

## 6. Known limitations and biases

**Manufacturers and bus models share one URL namespace.** `/buses/{slug}` resolves manufacturers
before bus models, and 29 slugs currently exist in both groupings. Where they collide the
manufacturer page is served, so `/buses/arrow` shows the Arrow Sci Tech manufacturer rather than
the ARROW bus model, which is the larger cohort of the two. The resolution order is fixed rather
than chosen per request, because changing it would relocate already published URLs. To keep the
shadowed cohort reachable, every detail response carries an `also_exists_as` field naming the
other cohort with the same slug and the URL that resolves it, the page links to it, and
`?kind=manufacturer` or `?kind=bus` pins the grouping explicitly. Each of the two has a canonical
address of its own: the plain one is the manufacturer's, and the bus model's has `?kind=bus`. A slug
is therefore a URL key, not an entity identifier, and it should not be treated as one.


* **LEO observation bias.** GP element history coverage is far deeper for LEO than GEO/MEO.
  Time-to-operational is LEO-only by construction. Compare GEO manufacturers on behavior
  metrics with care and always read `gp_coverage_pct` first.
* **Attribution completeness.** GCAT attributes a manufacturer to roughly 27,850 of about
  27,930 cataloged payloads in the current snapshot, and a bus model to about 27,500; the
  remainder are absent here. GCAT's own uncertainty markers are preserved per satellite.
* **Survivorship effects.** Lifetime medians are over decayed objects only; long-lived
  satellites still flying are censored. Fleets mid-deployment show deceptively low lifetimes.
* **Ambiguous variants.** Bus naming in the wild is messy. Normalization collapses only
  formatting variants; where GCAT distinguishes variants the benchmark does too, even when the
  industry sometimes lumps them.
* **Generic form factors.** Entries like `Cubesat 3U` aggregate many unrelated vehicles from
  many builders. They are kept (fleet counts are meaningful) and labeled with their most common
  manufacturer, but behavior metrics for them describe the population, not a product.
* **Never-prime co-builders have no page.** 79 organizations appear in joint-build strings
  but never in first position anywhere in the catalog, so they earn participation credits
  without earning a slug, a page, or a leaderboard row. This is a deliberate limitation:
  a slug is a published URL, and minting URLs for cohorts whose headline fleet is zero is the
  kind of change the URL-stability regime exists to prevent. Their credits exist in
  `satellite_manufacturer_credit` and are honestly recorded there, but no published surface
  currently displays them.
* **Status is resolved, not gospel.** On-orbit/decayed classification comes from the identity
  graph's canonical status resolution across catalogs; conflicts between sources exist and are
  surfaced in the platform's Conflicts view rather than hidden.

## 7. Update cadence and snapshots

The attribution and behavior layers rebuild twice a day, at 07:10 and 19:10 UTC, when the
production refresh (`deploy/nightly-refresh.sh`, despite its name) runs `scripts/build_bus.py`
after the identity graph rebuild. `scripts/daily_ingest.sh` runs the same steps for a local
checkout. The GCAT catalogs behind the attribution are pulled at most once a day, because their
ingest is gated to one pull in 20 hours, so the second run of a day usually rebuilds from the
same GCAT snapshot with newer orbital elements. On
the first refresh of each calendar month the full leaderboards are frozen into
`bus_benchmark_snapshots` keyed by (month, kind, slug) with insert-only semantics. The series is
served by `GET /api/buses/history/{slug}` with the methodology version that produced each row.

The precise guarantee, as of v1.4: **a month is captured in full by the first refresh of that
calendar month and never written again**, including for cohorts that first appear mid-month,
which simply wait for the next month's capture. Earlier behavior was weaker (insert-only per
key, so a cohort first seen mid-month appended itself into an already-frozen month with that
day's values, observable in the July 2026 capture: 2,650 rows on the 23rd and 3 more on the
27th). The July 2026 month retains those three appended rows as a documented artifact of the
old rule; from August 2026 onward each month is written exactly once.

The version stored with a month names the rules that produced its figures. Since v1.11 each build
first brings the benchmark views to the definitions of its own version, so the two cannot differ.

**July to November 2026 are short.** These five months leave out the satellites cataloged from
number 100000 on. GCAT lists those in a second file, which was not loaded here until 14 November
2026, when 1,309 satellites had no bus or manufacturer for that reason. SpaceX's fleet reads
12,835 in each of the five months and 13,665 in December 2026. The five months stay as they were
frozen, and the site marks them in the monthly record.

### 7.1 Retired cohorts

A cohort can stop resolving without merging into anything. The alias table cannot express that,
because an alias needs a survivor to point at, and here there is none: the cohort's objects simply
stop meeting the inclusion rule, most often because a cross-catalog disagreement moves an object
out of the payload-only scope, or because attribution changes.

Since v1.8, a slug that was published in the monthly archive, no longer resolves to a live cohort,
and has no alias, is **served from its last archived snapshot** rather than returning 404. The
response carries a `retired` block naming the last published month and the methodology version
that produced those figures, and the page states plainly that they are not current. Live sections
(constituents, orgs, satellite sample, coverage meters, provenance receipts) come back empty
rather than reconstructed, because they read live tables by slug and would otherwise be empty at
best or, worse, pick up whatever occupies those identifiers now.

The reason is the same one that makes the archive worth keeping: a published figure should stay
citable. Letting the URL 404 would quietly break that for exactly the cohorts whose history is
most interesting, which are the ones the catalogs changed their minds about.

**Worked example, and the first case.** `bus/saman` covered Saman-1, an Iranian orbital transfer
vehicle launched 2024-12-06 on Simorgh and decayed 2025-05-20. GCAT records it as object type
`P ?`, a payload with an uncertainty flag, and attributes bus `Saman` to manufacturer ISRC. The
resolved object type is `ROCKET_BODY`, and since this scoreboard includes payloads only, the
cohort left the live views while remaining in the 2026-07 and 2026-08 archives. Note that calling
an orbital transfer vehicle a rocket body is defensible, so this is a genuine cross-catalog
disagreement rather than an error to correct: overriding one catalog to make a slug resolve would
be this pipeline taking a side on precisely the kind of disagreement it exists to surface. The
retired-cohort rule keeps the URL honest without needing that question settled.

The nightly structural gate reports retired cohorts every run as an informational count rather
than failing on them, since the URL contract is intact. It still fails on a reference that
resolves nowhere at all, which in practice means a manufacturer slug embedded in a bus snapshot
that is neither live, nor aliased, nor itself archived.

## 8. Provenance statement

Every published number is traceable to source rows:

* Each satellite's attribution row carries its source (`gcat`), the source-native row key
  (`source_key` = GCAT jcat id) and the `ingest_run_id` of the snapshot it came from, and the
  raw bus and manufacturer claims are additionally recorded in the `claim` table (read through
  `v_current_claim`), following the identity layer's provenance pattern.
* Each rolled-up manufacturer records its resolution path (`rollup_path`) and whether a curated
  override participated (`rollup_source`).
* For any headline metric, `GET /api/buses/{slug}/provenance?metric=...` returns the exact
  constituent satellites with their per-satellite values and attribution provenance; the UI
  exposes this as the Receipts panel. The receipts total equals the headline number it backs.
* Behavior values derive from `sat_daily`, which is an aggregate of `gp_elements` rows each
  carrying their own ingest ledger entry.

## 9. Corrections and disputes

Operators and manufacturers can confirm or dispute an attribution by emailing
vibhavgupta2@gmail.com with the subject "Bus attribution: {name}". Every attribution published
today comes from GCAT, and no operator correction has been applied yet. The schema reserves the
value `operator_confirmed` for accepted corrections, but `identity/precedence.yml` has no bus or
manufacturer entry and `satellite_bus` is rebuilt from GCAT alone, so a recorded correction
would not yet outrank the catalog. A way to record an accepted correction so that it takes
precedence over the catalogs, with the original catalog claim kept visible, has not been built
yet, and this section will describe it when it exists.

## Changelog

* **v1.11 (2026-12-22).** Three metric definitions changed, and the monthly record gained a note.
  Time to operational (section 5.2) now counts only satellites whose climb is on record: first
  seen at most 14 days after launch, tracked for at least 90 days, seen in the week before they
  arrived, and measured to the highest orbit they have held for 30 days. The v1.10 rule compared
  the launch date with the first day of the whole table and took the latest orbit as the target.
  Satellites first seen long after launch therefore showed that delay (SAST a median of 638 days,
  Sitronics 624, Changguang 487), satellites launched two weeks earlier showed 3 days (OneWeb),
  and Starlinks lowered after months in orbit showed 307 to 451 days. A day without an element
  set also no longer starts the count of 7 days again, which had put arrivals days or weeks late:
  XSD-50 showed 16 days, but was in its orbit when first seen, the day after launch. Many
  manufacturers lose their figure.
  Post-mission disposal (section 5.6) now judges a satellite only once five years have passed
  since it was last seen ACTIVE, and one that is still up only in low Earth orbit, which the rule
  is about. Every published rate was 100%, and none can exist before July 2031.
  Median lifetime (section 5.5) leaves out satellites released from the International Space
  Station, whose launch date in the catalogs is the station's.
  The months frozen up to December 2026 keep the figures of the versions that froze them.
  The note is on July to November 2026, which leave out satellites cataloged from number 100000 on
  (section 7). No frozen row was changed.

* **v1.10 (2026-11-13), a disclosure correction with no version change.** An audit of the published site against
  the running system found these, and no metric definitions changed, so the version stays 1.10.
  Section 9 said that an accepted correction is recorded with source `operator_confirmed` and
  outranks the catalogs, which described a design that was never built: no precedence entry
  exists for bus or manufacturer, and no correction has been applied. Section 9 and the API's
  correction text now say only what is built. Section 7 said that the layers rebuild nightly,
  while production runs the refresh twice a day, at 07:10 and 19:10 UTC. Section 8 named the
  `source_assertion` table, while the bus and manufacturer claims are recorded in `claim`.
  Section 2 listed decay among the GP-derived metrics, while decay dates come from the identity
  graph. Section 5.8 now says that a pending modification or special temporary authority can
  concern a satellite that is already in orbit.

* **v1.10 (2026-10-16).** Attribution rule change (section 4.1, decided by the owner on
  2026-10-16 under docs/specs/gcat-sibling-links.md). A GCAT row with no NORAD id now
  attributes to the satellite whose NORAD id is its own key's number (`S<n>` is catalog
  number n), before the COSPAR crosswalk, and publishes `join_rule = 'anchored_jcat_number'`.
  Before, such a row took the lowest current anchored COSPAR link for its piece, and on the
  ISS-deployed cubesats of 1998-067 GCAT's piece letter is one off SATCAT's (`1998-067VR`
  where SATCAT says `VQ`), so the row could land on the deployment neighbour whenever the
  crosswalk held the neighbour's link. Measured on production on 2026-10-16 (read-only), the
  change moves no attribution: since the 2026-10-06 sibling-link correction the crosswalk
  already reaches the key's own satellite for all 557 NORAD-less rows the rule covers (24 of
  them 1998-067), so those rows change only their `join_rule` from `anchored_cospar` to
  `anchored_jcat_number`, and their attribution no longer depends on the crosswalk staying
  correct. Rows that carry a NORAD id are unchanged, and a NORAD-less row whose key number
  names no satellite falls through to the COSPAR crosswalk as before. No metric definitions
  changed.

* **v1.9 (2026-09-17).** Attribution rule addition: curated aliases (sections 4.2 and 4.3),
  from the 2026-09-16 site audit, which found the "one cohort per company" promise broken on
  the leaderboard. Three NPO PM rows (`NPOPM` SU, `NPOPMR` RU, `RESH` "Resehetnev ISS") are
  one Zheleznogorsk bureau by GCAT's own unified code and now publish as `npopm`, "ISS
  Reshetnev (NPO PM)"; `LAC` "Lockheed" and `LM` join as `lm`, "Lockheed Martin"; the
  `FS-1300` / `SSL-1300` / `LS-1300` bus rows are one Loral platform and publish as
  `ssl-1300`. Display-name corrections for `ONEWUS`, `ISAC` and `RESH` fix a typo and two
  truncations at display only. Retired slugs (`npopmr`, `resh`, `lac`, `fs-1300`,
  `ls-1300`) redirect permanently with `aliased_from` set, and their frozen series name
  their continuation. Rows resolved through an alias carry `rollup_source = 'curated_alias'`.
  No metric definitions changed.

* **v1.8 (2026-09-07).** Retired cohorts (section 7.1). A published slug that no longer resolves
  and did not merge is now served from its last archived snapshot with an explicit `retired`
  block, instead of 404ing; live sections come back empty rather than reconstructed. The nightly
  structural gate reports retirement as an informational count and fails only on a reference that
  resolves nowhere at all. First and currently only case: `bus/saman`, whose object type resolves
  to ROCKET_BODY against GCAT's uncertainty-flagged payload, taking the cohort out of the
  payload-only scope. No metric definitions changed, and no archived value was altered.

* **v1.7 (2026-08-03).** Forward signal: pending FCC applications on manufacturer detail
  pages (section 5.8). The IBFS ingest now lands applicant identity (organization name and
  FRN from the dump's address table; 100 percent of the 667 pending applications resolve),
  and a curated FRN-to-cohort allowlist joins applications to the cohorts whose corporate
  group filed them: 136 applications light up 32 builder cohorts, while operator-only
  applicants (Intelsat with 114 pending, Viasat, EchoStar, SES) correctly match nothing
  because applicant is not builder. Informational and detail-only: no leaderboard column, no
  snapshot key, no sort. Counts reconcile against `/api/filings/pending?applicant_slug=`
  receipts. No metric definitions changed.

* **v1.6 (2026-07-31).** Additive participation metric for joint builds. Every position in a
  co-manufactured satellite's builder string now earns a credit, resolved through the same
  rollup and operator merge as the headline attribution and stored in a per-satellite bridge
  table with its position. Manufacturer detail payloads gain `participated_total` (with
  `co_builder_credits`), and the provenance endpoint gains `role=participated`, whose receipt
  count reconciles to it exactly, as `role=prime` continues to reconcile to `fleet_total`.
  No published leaderboard number moved: `fleet_total` remains prime-position-only on every
  cohort, verified by a controlled before-and-after diff on identical data with an empty
  allowed-change list. On current data this records 876 co-builder credits across 904
  joint-build satellites; Terran Orbital reads 19 prime against 40 participated (56 against
  79 with its Tyvak subsidiary). A `?` on a non-first position keeps that credit out of the
  bridge (19 positions today). 79 never-prime organizations remain pageless by design (see
  section 6). No metric definitions changed.

* **v1.5 (2026-07-31).** Join provenance published per satellite: the resolver now joins by
  permanent NORAD id first, then by COSPAR crosswalk to anchored satellites, then records
  remaining rows as provisional slot occupancy, with the rule and a churn flag exposed on
  every row and `provisional_n` on every cohort. An opt-in `state=anchored` filter serves
  anchored-only aggregations; the default keeps provisional fleets visible and flagged. The
  NORAD-first rule also corrected seven attributions the crosswalk had been losing to
  duplicate COSPAR designations: six Starshield satellites (SpaceX moves from 12,829 to
  12,835) and one HawkEye-family satellite (Argotec moves from 14 to 15). This delivers the
  confirmed-versus-provisional split recorded as tracked work in v1.3. No metric definitions
  changed.

* **v1.4 (2026-07-29).** Attribution rule addition: an operator-identity merge layer now joins
  manufacturer cohorts whose rolled-up GCAT group codes resolve to the same organization in the
  curated operator graph. The layer is merge-only and keyed on group codes, so it cannot split a
  cohort. Its one effect on current data is the Planet family: `plabs` (Planet Labs, 106),
  `cosmog` (2) and `skybox` (2) merge into `plan`, whose fleet moves from 551 to 661; the three
  retired slugs redirect permanently via `benchmark_slug_alias` and their frozen series name
  `plan` as their continuation. No other cohort changed on any metric, verified by a controlled
  before-and-after diff on identical data. Also in this version: both leaderboard views now group
  by slug alone so one URL can never serve two cohorts (the defect behind the July `raym`
  archive row, which records the phantom `RAYM?` cohort from before the v1.2 fix rather than the
  real Raymond EL); and monthly snapshots are now written exactly once per month rather than
  insert-only per key. Metric definitions are unchanged.
* **v1.3 (2026-07-28).** Two disclosure corrections found by auditing this document against the
  running system, no metric definitions changed. Section 7 previously said a captured month is
  never added to, which is not what the code does: insert-only is enforced per key, so a cohort
  first seen mid-month is still inserted into that month. Section 6 now records that manufacturer
  and bus-model slugs share one URL namespace, that manufacturers win a collision, and that the
  shadowed cohort is advertised in the API response so no cohort is unreachable.
* **v1.2 (2026-07-28).** Two corrections, no metric definitions changed. First, GCAT's `?`
  uncertainty marker is now stripped per code rather than from the end of the whole string,
  because on a compound value GCAT marks the individual org. The previous rule left `RAYM?` as a
  resolved code, which matched no organization and then slugified onto the real `RAYM`, so one
  published URL served two different manufacturers and the frozen monthly archive could capture
  only one of them. Raymond EL moves from 3 to 4 satellites and the spurious cohort disappears.
  Second, this document previously stated that GCAT lists the prime contractor first on a
  co-manufactured object. That was our assumption presented as a catalog semantic, and it is not
  supported: GCAT does not document the slash, and 8 org pairs appear in both orders in the same
  snapshot. The first-listed convention still governs attribution, but it is now labeled as ours
  and its cost is quantified.
* **v1.1 (2026-07-27).** Attribution rule change: satellites now resolve by COSPAR piece
  designation first, with the GCAT catalog id as fallback. Found via the Apex Space fleet,
  where catalog-id matching dropped one Apex satellite from the fleet count and joined three
  others to the wrong canonical records. The justifying event is GCAT's 2026-07-10 release,
  which renumbered 67 of the 73 Transporter-17 catalog ids against pieces that held. A later
  release, 2026-07-27, moved no keys at all and instead re-identified the occupants of 41 of
  those 73 slots, which piece-first matching does not protect against and which no key-based
  rule can. The counting convention and the provisional-identification caveat in section 3
  were added in the same revision. No metric definitions changed.
* **v1.0 (2026-07-23).** Initial published methodology: GCAT-based attribution with
  business-class parent rollup and the single SPXS to SPX override; behavior metrics reusing
  SPEC 7.1/7.2/7.3 definitions with the 0.100 km station-keeping threshold; cohort floor
  n >= 5; monthly immutable snapshots; per-metric provenance endpoint; correction channel with
  `operator_confirmed` precedence.
