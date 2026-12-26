# Orbital Economy Intelligence

**A satellite identity graph: the entity-resolution, taxonomy, and provenance layer that answers
"which physical object is this, who owns it right now, and what state is it in" across every public
catalog that disagrees about the answer — with market analytics riding on top.**

Everyone treats orbital data as a physics problem. This project treats it as a master-data problem.
One satellite is a NORAD number in Space-Track, a COSPAR designator, a commercial name like
*Starlink-30042*, an ITU filing called *USASAT-NGSO-3B*, and a stale owner code in SATCAT. The
identity graph builds the crosswalk — with temporal ownership (SCD Type 2), a canonical status
taxonomy, and per-attribute provenance — then runs operator-vs-operator analytics on top. It is the
same SKU-normalization problem solved commercially at CannMenus, repointed at low Earth orbit.

**The identity graph is the product; the metrics are the demo.**

---

## Headline numbers

The graph is rebuilt twice a day, so its numbers are not copied here. The
[Overview](https://orbital.vibcreates.com/) shows them, and
[`/api/stats`](https://orbital.vibcreates.com/api/stats) serves them as JSON:

- **Canonical satellites** (`satellites`): every cataloged object, reentered ones included, resolved
  across CelesTrak SATCAT and Jonathan McDowell's GCAT by deterministic NORAD / COSPAR matching.
- **Payloads in both catalogs** (`coverage.both_catalogs_pct`): the share of on-orbit payloads that
  are listed in both SATCAT and GCAT, so they carry identifiers from two independent catalogs. Most
  of the rest are the newest launches, which GCAT has not added yet.
- **Status disagreements** (`conflicts.status`), where SATCAT still lists an object as
  ACTIVE/INACTIVE while GCAT has already recorded its reentry or breakup (DECAYED). *Nobody agrees
  on what state a satellite is in.*
- **Decay-date conflicts** (`conflicts.decay`) across sources, compared on parsed dates and not on
  string formatting. A GCAT date counts only when it ended a phase of the object's history in a
  decay, so the date of a docking or of a transfer into the ISS is not compared.
- **Stale post-M&A owners** (`conflicts.stale_owners`): objects the catalog still credits to a
  company that has since been acquired, such as Intelsat (now SES) or Inmarsat (now Viasat).
  *Nobody agrees on who owns a satellite.*
- **Merge events** (`merge_events`): the audited links and merges in `merge_log`. No silent merges,
  ever.

Every one of those is a live SQL query against the graph. For a build of your own, `make report`
writes the coverage, the count of each disagreement with up to ten example rows, and the merges by
rule to [`docs/reports/dq_report.md`](docs/reports/dq_report.md); the copy in this repository says at
its top when it was made.

---

## Architecture: two layers

```
+--------------------------------------------------------------+
|  SURFACE: Superset dashboards / DQ report / optional MCP srv  |
+--------------------------------------------------------------+
|  METRICS: continuous aggregates + operator benchmark views    |
+--------------------------------------------------------------+
|  FACT LAYER (time series): gp_elements hypertable (OMM data)  |
+--------------------------------------------------------------+
|  IDENTITY GRAPH (dimensions): satellite, identifiers,         |
|  operators + hierarchy, temporal ownership, status taxonomy,  |
|  source assertions + conflict resolution + merge audit log    |
+--------------------------------------------------------------+
|  RAW: per-source landing tables + ingest_run ledger           |
+--------------------------------------------------------------+
```

The graph is the dimension layer; element sets are facts keyed by `norad_id` and joined to identity
*at query time*. It is a star schema with slowly-changing dimensions — and operator attribution
lives in a view *above* the physics aggregate (`v_sat_operator_daily` range-joins `satellite_operator`
by validity window), so identity churn from an acquisition never invalidates the underlying orbital
math.

---

## Why BIGINT everywhere (the post-69999 tell)

The 5-digit satellite catalog exhausts at **69999** (reached mid-2026). New objects get 6-to-9-digit
catalog numbers, and **the legacy fixed-width TLE format cannot represent them**. Two consequences,
baked in from line one:

- **`BIGINT` for every NORAD id column. No exceptions.** A migration test asserts `data_type = 'bigint'`
  for every column named like `%norad%` across the whole schema.
- **Never parse legacy TLE.** All element sets are ingested as **CCSDS OMM** (Orbit Mean-Elements
  Message) via `FORMAT=json`; derived orbital quantities (semi-major axis, apogee, perigee) are
  Postgres generated columns off `mean_motion`/`eccentricity`, never scraped from TLE line noise.

This dates the project as post-rollover-native.

## Politeness is enforced in code, not by convention

CelesTrak's rate limits are enforced per-IP, not advisory (GP updates every 2h; >100 MB/day trips a
firewall; Space-Track suspends accounts for hammering). So every network pull goes through one choke
point — `ingest/runlog.py::polite_get` — and every pull writes a row to the **`ingest_run` ledger**
with `bytes_downloaded`, `rows_ingested`, and a status of `ok | skipped_fresh | error`:

- A pull is **skipped** (`skipped_fresh`, zero HTTP) if a successful run for the same
  `source + endpoint` finished within that source's minimum interval (GP 2h, SATCAT/GCAT 20h).
- A polite `User-Agent` identifies the project on every request.
- `GROUP=active` is never pulled alongside a subgroup like `starlink` (a subset) in the same cycle.

The ledger is a feature to showcase, not plumbing to hide: the DQ report opens with it, and the
politeness gate is proven live — a second `ingest_all` run in a row logs `skipped_fresh` rows
and makes zero network calls. (During this build, GP's 2h enforcement returned a real `403` on an
early re-pull attempt — the ledger recorded it as `error`, exactly as designed.)

## The identity graph

`identity/` is the centerpiece: **normalize → match → merge → assertions → resolve.**

- **Normalize** (`normalize.py`): pure, table-driven rules — name canonicalization
  (`STARLINK-30042` / `Starlink 30042` / `STARLINK30042` → `starlink 30042`), COSPAR designators to
  `YYYY-NNNP`, orbital-regime classification, and lenient date parsing for GCAT's vague
  `1957 Dec  1 1000?` style dates.
- **Match** (`match.py`): a deterministic pass (exact NORAD, then exact COSPAR) followed by a
  probabilistic pass for name-only rows (`difflib` name similarity gated by launch-date proximity,
  orbital-regime consistency, and country consistency; auto-link ≥ 0.92, a review band 0.75–0.92
  parked in a human-review CSV). Thresholds and weights are config (`match_config.yml`), not code.
- **Merge** (`merge.py`): the only writer of the crosswalk + `merge_log`. **Every** link and merge is
  audited with its rule and score — there are no silent writes anywhere in `identity/`.
- **Claims** (`claims.py`): each source's claim about `owner | status | decay_date |
  object_type | name` (and GCAT's `bus | manufacturer`) is recorded once in `claim` with the
  runs it held for, *before* resolution; `v_current_claim` is what each source says now.
- **Resolve** (`resolve.py`): applies per-attribute precedence (`precedence.yml`) to pick a winner
  into the dimension tables; losers stay queryable in `v_current_claim`. **Disagreements are data,
  not errors.** Status flows through a `status_mapping` table seeded from source documentation;
  owners resolve to operators with **temporal ownership** — when an operator was acquired
  (OneWeb→Eutelsat, Inmarsat→Viasat, Intelsat→SES), a pre-acquisition launch produces two
  `satellite_operator` rows (child until the deal, parent after).

### Deliberate deviations from the spec DDL (applied on purpose)

1. A claim is keyed by `source_key TEXT NOT NULL`, the source-native object key (SATCAT NORAD
   id, GCAT JCAT id, UCS row hash), not by `satellite_id`: the views join it to the satellite
   through the current crosswalk link, so matching and merging are order-independent and a claim
   made before its object is matched is never an orphan.
2. `claim.first_run` and `closed_run` are real FKs to `ingest_run` — every claim is traceable to the
   exact pulls that opened and closed it. (The per-run copy of every claim, `source_assertion`,
   was replaced by this table on 2026-10-07; docs/specs/assertion-model.md.)
3. Claim recording lives in `identity/claims.py` reading the raw landing tables, not inside the
   network loaders. Clean boundary: `ingest/` is network + landing, `identity/` is semantics.

---

## Orbital Economy Terminal (frontend)

A read-only **mission-control terminal** over the identity graph — the interview demo that makes the
resolution layer *visible*: crosswalks, provenance, temporal ownership, and the disagreements between
catalogs, not just headline totals. A FastAPI JSON service (`api/`, every query parameterized and
LIMIT-bounded; every GET read-only, the one write being the token-guarded review verdict) reads the live graph through the existing `common/db.py`, and a
Vite + React + TypeScript SPA (`web/`) renders it as a dark, monospace instrument. In single-process
demo mode the API serves the built SPA at `/`, so the whole terminal runs from one port.

**The views:**

- **Overview (`/`)**: data stories about what is happening in orbit: launches and reentries over the last 30 days, what the newest catalog reads changed, who owns the active fleet today, the constellation race and space weather, then the graph under the hood: stat tiles, coverage meters, open conflicts, the ingest-run ledger and the congestion field.
- **Starlink (`/starlink`)**: how many Starlink satellites are in orbit, how many have been launched and how many have reentered, counted from the resolved catalog, with the monthly build-out and the latest launches and reentries.
- **Resolver (`/resolver`)**: search any object by name, NORAD, or COSPAR and read its full identity card: identifier crosswalk grouped by source, the SCD2 ownership timeline, the daily orbit life track, status history, and conflicting assertions flagged amber. For a craft that is not around Earth it says where SATCAT has it: the Roman and Webb telescopes at Earth's L2 point, Voyager 1 on its way out of the solar system.
- **Conflicts (`/conflicts`)**: the DQ report made browsable: status disagreements, decay-date conflicts, and stale post-M&A owners, each row deep-linking into the resolver.
- **Operators (`/operators`)**: every operator ranked by fleet, with a search by name or catalog code and a panel for each: parents and children, the fleet by status and by regime, how crowded its orbits are, acquisition history, every satellite in the fleet, and the full orbital-congestion field.
- **Review (`/review`)**: the arbitration workbench for the hard identity cases the graph resolved under conflicting sources; a recorded verdict turns coverage into per-failure-mode accuracy. Keyboard-first.
- **Buses (`/buses`)**: provenance-tracked benchmarks per manufacturer and per bus model (fleet, time to operational, station-keeping, lifetime, disposal), with receipts down to the source rows and the versioned methodology.
- **Reachability (`/reachability`)**: nearly every active satellite above a spot on Earth right now, computed from each one's latest element set when that set is no more than 14 days old, the transmitters each one carries (SatNOGS), and the next passes of any satellite you name.
- **Filings (`/filings`)**: pending FCC space-station applications from IBFS bulk data and harvested ICFS documents: mostly the pre-launch pipeline of satellites that exist in no tracking catalog yet, although a modification or a special temporary authority can concern a satellite that is already in orbit.
- **Reentries (`/reentries`)**: every object that Space-Track predicts will reenter in the next 60 days, week by week, with its type, its owner and the date the prediction was issued.
- **Changes (`/changes`)**: night by night what the newest reads of SATCAT, GCAT and Space-Track changed: new objects, new names, changes of status, and what came down or broke up. Each night has a page with all its objects, and an Atom feed (`/changes.xml`) brings the news to a feed reader.

```bash
make fe            # build the SPA, then serve the API + app from one process
# then open http://localhost:8600
```

Screenshots below:

![Orbital Economy Terminal — Overview](docs/img/terminal-overview.png)

![Orbital Economy Terminal — Resolver: OneWeb L1-001 with its SCD2 ownership transfer to Eutelsat](docs/img/terminal-resolver.png)

![Orbital Economy Terminal — Conflicts: SATCAT vs GCAT status disagreements](docs/img/terminal-conflicts.png)

![Orbital Economy Terminal — Operator league table](docs/img/terminal-operators.png)

---

## Quickstart

```bash
# 1. Environment: venv + TimescaleDB (pg17) container + schema
make venv         # python3 -m venv .venv && pip install -r requirements-dev.txt
make up           # docker compose up -d, waits for the db healthcheck
make migrate      # apply db/migrations/*.sql

# 2. Ingest (one polite pull per endpoint; re-runs skip via the freshness gate)
.venv/bin/python scripts/ingest_all.py          # satcat, gcat, gp, supgp, ucs (ucs skips w/o a file)

# 3. Build the identity graph on the real data (~45s for the full ~70k-object catalog)
.venv/bin/python scripts/build_graph.py

# 4. Metrics layer + regenerate the Data Quality & Conflict Report
make metrics report

# Housekeeping
make test         # full pytest suite (unit + db); migrate AND `make metrics` first, as CI does
make lint         # ruff
```

`DATABASE_URL` defaults to `postgresql://oei:oei@localhost:5433/oei` (port 5433 avoids clashing with
a local Postgres). Tests marked `@pytest.mark.db` skip cleanly when the database is unreachable; no
test ever touches the network (HTTP is mocked with fixtures). CI (`.github/workflows/ci.yml`) runs
ruff + the network-free unit tests, then a database job that migrates a `timescaledb:latest-pg17`
service container, applies the metrics layer (`scripts/apply_metrics.py`; the bus and benchmark
views live there, not in the migrations), runs the full suite, and uploads a DQ report built from
the synthetic fixtures. A last job builds the Docker image, starts it with its own command on an
empty database and runs the nightly's steps in it, because that image is what the server runs.

> **Note:** `make test` expects a freshly-migrated (empty) database — the db-backed tests self-isolate
> via reserved id ranges and transaction rollback, which assumes a clean ledger. Run the live
> ingest/build against your working database; reset it (`make migrate` on a fresh volume, or truncate)
> before running the suite.

---

## Data sources and attribution

The public repo ships **code, schema, and derived aggregates/reports only** — never raw source dumps.
`data/` is gitignored.

- **CelesTrak** (SATCAT bulk CSV, GP OMM JSON, Supplemental GP): attribution required; bulk data is
  not re-hosted here. See <https://celestrak.org/>.
- **GCAT — General Catalog of Artificial Space Objects**, Jonathan C. McDowell,
  <https://planet4589.org/space/gcat>. Licensed **CC-BY 4.0**; cite the author. GCAT is the scholarly
  "second opinion" — its own object ids, its own status/phase taxonomy, and often better ownership
  attribution than SATCAT. The disagreements between the two are the seed corpus for the conflict
  report.
- **UCS Satellite Database** — frozen since **May 2023**. The loader (`ingest/ucs_seed.py`) and its
  place in `identity/precedence.yml` are kept for a historical operator seed, but no UCS export is
  loaded in production, so no live value comes from UCS and the public copy does not claim it.
- **Space-Track**: the user agreement restricts redistribution — **no raw Space-Track dumps live in
  this repo.** The `spacetrack_client` batches queries with `CREATION_DATE` windows and backoff for
  the Phase 2 history backfill; ingest once into the local database, then query only your own copy.

---

## Roadmap

- **Phase 1 (done — this repo):** the identity graph + Data Quality & Conflict Report. Every on-orbit
  payload resolves to a canonical satellite with provenance; conflict report generated with real
  numbers; `merge_log` non-empty and auditable.
- **Phase 2:** fact-layer depth. Daily GP ingestion + `gp_history` backfill for a benchmark operator
  set into the `gp_elements` hypertable; light up the four operator metrics (station-keeping
  tightness, time-to-operational, FCC 5-year deorbit compliance, congestion exposure). The killer
  chart: a metric that visibly changes when temporal ownership is applied vs. naive SATCAT owner codes.
- **Phase 3:** surface. Superset dashboards, README screenshots, DQ report refreshed in CI; optionally
  an **MCP server over the identity graph** (`resolve_satellite`, `operator_fleet`,
  `benchmark_operators`, `conflicts_for_object`).
- **Curation backlog (open):** every owner that GCAT or SATCAT names becomes an operator by itself,
  so coverage is no longer the gap (`coverage.operator_pct` in `/api/stats`). What still needs a
  person is `identity/operator_seed.yml`: the acquisitions, mergers and other names that the
  catalogs do not record, and the company where SATCAT gives only a country. The build prints how many
  owner values matched no operator, and up to 20 of them.
- **Stretch — "same engine, different sky":** point the resolution engine at the NASA Exoplanet
  Archive vs. exoplanet.eu, where the two archives famously disagree on the confirmed-planet count.

---

## License

Copyright (c) 2026 Vibhav Gupta. The code and derived aggregates in this repository are licensed
under the **GNU Affero General Public License v3.0** — see [`LICENSE`](LICENSE) for the full text and
[`LICENSING.md`](LICENSING.md) for the rationale (open-source and auditable, with AGPL §13's
network-use copyleft to deter free-riders; sole copyright is preserved to allow future commercial
dual-licensing). Data is **not** in this repository and is not relicensed here — each source keeps
its own terms (see attribution above). The repo ships the engine and the derived reports; you bring
your own polite pulls.
