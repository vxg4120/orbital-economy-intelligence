# Spec: Space-Track nightly top-up (gp_history and actual decays)

**Status:** active. Spec drafted 2026-10-16, proceeding; Vib: yes to Space-Track top-up and
decay landing.
**Owner:** Vib
**Repos touched:** space
**Last updated:** 2026-11-13

## Goal
The 12-month `gp_history` backfill was loaded once from the July seed (production's newest
`spacetrack_gp_history` element set was created 2026-07-08 22:56 UTC), and nothing in the
nightly has used the Space-Track credentials since, so the deep orbital history stopped in
July while CelesTrak kept adding two snapshots a day. This workstream adds one nightly step,
`scripts/spacetrack_topup.py`, that (1) keeps `gp_elements` current with every element set
Space-Track publishes for the benchmark fleet, and (2) lands Space-Track's actual-decay
messages in a raw table so that the resolver can later take `decay_date` from the source that
is authoritative for it. Both parts do nothing, cleanly, until Vib creates the account.

## Architecture decisions
- 2026-10-16 (Claude): **gp_history windows are incremental by CREATION_DATE and never
  overlap.** Each night asks for `CREATION_DATE/<cursor>--<now - 2 h>`, where the cursor
  (`spacetrack_cursor`, migration 0027) is the previous successful night's upper bound. The
  first night, with no cursor, starts 3 days back. Rejected: a rolling window such as
  `EPOCH > now-3d` (the first idea). Because: Space-Track's documentation limits `gp_history`
  to "1 / lifetime" and says "once you download an object's history, you need to store it on
  your own servers; do not download it again"; a rolling window downloads each element set
  three times. `CREATION_DATE` rather than `EPOCH`: it is the field the documentation names for
  "when the ephemerides was published", so a late-published element set with an old epoch is
  still picked up.
- 2026-10-16 (Claude): **Reuse the backfill rather than add a second path.** The top-up calls
  `scripts/backfill_gp_history.py`'s `BENCHMARK_OPERATORS`, `verify_operators`, `fleet_ids`,
  `make_plan`, `run_backfill` and `HourlyPacer`, and the client's `gp_history`, landing through
  `land_gp_history` (`gp_elements`, `source='spacetrack_gp_history'`, `ON CONFLICT (norad_id,
  epoch, source) DO NOTHING`, the backfill's key). The backfill has no datetime-window mode of
  its own (its windows are calendar months and its checkpoint is a file), so the top-up passes
  one datetime window and an in-memory checkpoint. `fleet_ids` gained an optional
  `decayed_after` (objects whose resolved decay date is before the window are skipped; the
  backfill passes nothing and is unchanged).
- 2026-10-16 (Claude): **The cursor advances only when every batch landed**, in the same
  commit as the ledger's 'ok'. A failed night leaves it put, and the next night asks for the
  same window again (rows already landed are skipped by the conflict key). That re-download is
  the one exception to "never twice", and only after a failure. An empty fleet, or a fleet of
  100+ ids with no rows at all, counts as a failure (review I-1, 2026-10-16).
- 2026-10-16 (Claude): **Fleet scope stays the benchmark fleet.** Measured on production
  2026-10-16: SpaceX 10,660, Eutelsat 708, Amazon 392, Planet Labs 130, Iridium 104, Spire
  57, ICEYE 35, Capella Space 9 NORAD ids, which is 126 requests of 100 ids. Rejected: a
  whole-catalog window query. Because: tens of thousands of objects the product does not read,
  and CelesTrak already lands the active catalog twice a day.
- 2026-10-16 (Claude): **Decays: one query a day for `MSG_TYPE` Historical, `MSG_EPOCH` in
  the last 30 days**, landed per run into `raw_spacetrack_decay` (a snapshot table on
  `SNAPSHOT_TABLES`, pruned like every raw_* table; since 2026-11-12 the prune also keeps every
  landing that is newer than the last one the claims step folded). Gate 23 hours, not
  `runlog.DAILY`'s 20, because the DECAY class is limited to 1 / day and a 20-hour gate can
  land two pulls within 24 hours. Predictions are not pulled (Open questions).
- 2026-10-16 (Claude): **The resolver is not wired yet; the raw table and
  `v_spacetrack_decay_actual` are.** `identity/precedence.yml` already ranks
  `spacetrack_decay` first for `decay_date`, but the resolver reads claims through
  `v_current_claim`, and a new claim source needs (a) a feed in `identity/claims.py`, (b) a
  branch in `v_claim`'s `id_type` CASE and its `si.source = c.source` join, since Space-Track
  keys are NORAD ids linked under source 'satcat', and (c) one value per key (an object can
  have several Historical messages, and `claim_open_uq` allows one open claim). Injecting the
  view straight into `_resolve_decay_date` would be smaller, but the satellite page would then
  show a decay date that no listed claim makes. Rejected for this branch: both. Because:
  changing `v_claim` touches every claim reader and needs a production plan check, and the
  shortcut breaks "disagreements are data". See the next-step acceptance criterion.
- 2026-10-16 (Claude): **`status` stays as it is.** `status_map.yml` makes GCAT's reentry
  phases authoritative for DECAYED and the status precedence is `[gcat, satcat, ucs]`; SATCAT's
  'D' follows Space-Track within days. A Space-Track status source would also need the
  explicit tiebreak that migration 0025 warns about (`mv_latest_satellite_status` orders by
  source name). Revisit only if the decay_date wiring shows status lagging.

## Constraints
- **Never exceed Space-Track's limits:** under 30 requests a minute and 300 an hour, account
  wide; `gp_history` once per element set; DECAY once a day. The client spaces requests 3 s
  apart (at most 20 a minute), the pacer caps a run at 250 an hour with retries counted, and a
  plan over 200 requests is refused before any request.
- **The gp_history window ends 2 hours before now** (`PUBLICATION_MARGIN`). An element set
  can become queryable after its CREATION_DATE; a window ending at "now" would move the cursor
  past such a set before it was visible, and it would never be fetched. Never shrink the margin
  to zero.
- **A window is only "done" when it could have returned data.** A fleet of zero ids, or a fleet
  of at least 100 ids (`EMPTY_WINDOW_MIN_IDS`) that returns no element set across the whole
  window, is an 'error' ledger row, the cursor stays put and the part exits non-zero.
- **One top-up at a time.** `main()` takes `pg_try_advisory_lock` on a fixed key when the
  credentials are set; a second run prints "another top-up is running; skipping" and exits 0.
- **No credentials, no requests.** Blank or unset `SPACETRACK_IDENTITY` or
  `SPACETRACK_PASSWORD`: one log line, exit 0, no database connection.
- **Never delete `gp_elements` rows.** The top-up only inserts, with `ON CONFLICT DO NOTHING`.
- **`raw_spacetrack_decay` follows docs/specs/raw-retention.md:** it is on `SNAPSHOT_TABLES`,
  and `v_spacetrack_decay_actual` takes the newest OK run. The claims step folds every OK
  landing that is newer than its `claim_progress.last_run`, oldest first, so the prune never
  drops a landing newer than that (`FOLDED_BY` in scripts/prune_snapshots.py).
- Do not run a manual `backfill_gp_history.py` while the nightly's `oei_spacetrack` step runs:
  the pacers are per process and the limits are per account.
- Unattended agents never set or change the production credentials, never trigger a live
  pull, and never move the cursor on production.

## Interfaces & dependencies
- `scripts/spacetrack_topup.py [--only gp|decay] [--dry-run]`: exit 0 on success or no
  credentials, 1 when either part failed (the other still runs). `--dry-run` prints tonight's
  window and request count and makes no request.
- `deploy/nightly-refresh.sh`: `step oei_spacetrack` runs between `oei_ingest_all` and
  `oei_build_graph`, passing the two variables from `deploy/.env`; failure prints
  `!! oei spacetrack top-up failed`, which ALERT_URL forwards.
- Migration 0027: `spacetrack_cursor`, `raw_spacetrack_decay`, `v_spacetrack_decay_actual`.
- `ingest/spacetrack_client.py`: new `query_ledgered(endpoint, query)`; throttle now runs
  before the pre-request hook (see the decision log).
- `ingest/spacetrack_decay.py`: `run(conn, client)`, `land_rows`, `parse_row`.
- Ledger rows (`ingest_run`, source 'spacetrack'): `gp_history_topup` (one per night, notes
  hold the window and request count), `gp_history` (one per batch, notes hold the URL, as the
  backfill writes), `decay` (one per pull, notes hold the query).
- Deploy: `scripts/` and `ingest/` are baked into the image; `deploy/` is bind-mounted. A
  rebuild (`docker compose up -d --build oei-api`) must come before the first nightly with the
  new step, or the step soft-fails until it does. Since 2026-12-22 the new container applies the
  migrations itself when it starts; before that they had to be run by hand after the rebuild.
- The exact queries (after `https://www.space-track.org`):
  - `/basicspacedata/query/class/gp_history/NORAD_CAT_ID/<100 ids>/CREATION_DATE/<since>--<through>/orderby/CREATION_DATE asc/format/json`,
    with `since` and `through` as `YYYY-MM-DDTHH:MM:SS` (UTC).
  - `/basicspacedata/query/class/decay/MSG_TYPE/Historical/MSG_EPOCH/%3Enow-30/orderby/NORAD_CAT_ID asc/format/json`.

## Edge cases
- **The July-to-October gap.** The first night starts 3 days back, so element sets created
  between 2026-07-08 22:56 and that start are not fetched by the nightly. Filling them is a
  deliberate one-off, outside the nightly windows, before or after the first night:
  `python scripts/backfill_gp_history.py --since 2026-07-08 --until <first night's start date>`
  (4 monthly windows x 126 batches, about 500 requests, about 2 hours at its 260-an-hour
  pace). Day-granular, so its last day overlaps the first nightly window by hours.
- **A gap over 30 days** (the nightly broken for a month) is refused with the backfill command
  and the cursor UPDATE that resumes it, rather than one oversized query.
- **Objects that join the fleet late.** A satellite that enters the graph after its first
  element sets were created (identity resolution lags a launch by a night or two) misses those
  element sets, since the window starts at the cursor. CelesTrak's twice-daily snapshots cover
  them; a periodic backfill run can fill them if it matters.
- **Datetime format in a CREATION_DATE range.** The backfill only ever sent dates. Space-Track
  returns CREATION_DATE as `YYYY-MM-DDTHH:MM:SS`, and the top-up sends the same form; this has
  not been tried live (no account). If the first live night returns an error stub or rejects
  the range, the ledger row is 'error' and the cursor stays put, so nothing is lost.
- **A decay window that excludes an old decay.** Objects whose message is older than 30 days
  fall out of `v_spacetrack_decay_actual`, but not out of the claims: every landing is folded
  into `spacetrack_decay_message`, which keeps each message ever seen, so the object keeps its
  Space-Track claim. A message is withdrawn only when a newer landing's window covers its epoch
  (with a day to spare for the clock difference) and it is missing; in the first fold on
  production all 177 such messages were superseded copies (same object, newer MSG_EPOCH), and
  no object lost its last message.
- **Gaps the local record cannot fill.** A nightly outage longer than 30 days loses the
  decay messages whose epochs fell in the gap (those objects fall back to SATCAT's date). The
  prune keeps every decay landing that is newer than the last one the claims step folded
  (`FOLDED_BY` in scripts/prune_snapshots.py), so a failed build_graph no longer costs any
  messages, because the next good night folds every landing it missed, oldest first. A night
  on which Space-Track briefly leaves messages out withdraws them and the next night reopens
  them: churn that heals itself. A snapshot with no surviving message at all
  records nothing (record() refuses an empty run), so the folds repeat until one does.
- **Several Historical messages per object.** The view keeps the lowest PRECEDENCE ("lower
  PRECEDENCE values indicate more recent data") and then the newest MSG_EPOCH.
- **HTTP 200 throttle stubs** are already retried and then raised by the client, so a
  throttled night is an error, never a silent empty window.

## Acceptance criteria
- [x] `DATABASE_URL=<migrated scratch db> pytest -q tests/test_spacetrack_topup.py` passes:
  no-op without credentials (four blank/partial combinations plus unset, no connection, no
  request), first window 3 days back then from the cursor, a 30-day gap refused, batching
  150+1 ids into 3 requests carrying the exact CREATION_DATE window, running twice adds no
  rows and the second window starts at the first's end, a second run within the day makes no
  request, a failed batch leaves the cursor put with an 'error' ledger row, an over-budget plan
  makes no request, decay rows land and the view keeps one per object, decay at most once a
  day, and on a fake clock 400 requests never exceed 20 in any minute or 250 in any hour.
- [x] `pytest -q tests/test_ingest_spacetrack.py tests/test_backfill_gp_history.py
  tests/test_prune_snapshots.py tests/test_ingest_gp.py` passes unchanged.
- [x] `bash -n deploy/nightly-refresh.sh` exits 0, and `grep -n "step oei_" deploy/nightly-refresh.sh`
  lists `oei_spacetrack` after `oei_ingest_all` and before `oei_build_graph`.
- [x] `SPACETRACK_IDENTITY= SPACETRACK_PASSWORD= python scripts/spacetrack_topup.py; echo $?`
  prints one line and `0`.
- [x] Deployed (orchestrator): after the rebuild and migration, with blank credentials,
  `grep -A1 "step oei_spacetrack\|spacetrack_topup" deploy/refresh.log | tail -3` shows the
  "not set; skipping" line and `exit 0`. Superseded on 2026-11-11: the credentials were set
  on the first night (2026-10-16), so production never ran blank; every step since exits 0.
- [x] First live night (after Vib pastes the credentials): `SELECT status, rows_ingested,
  notes FROM ingest_run WHERE source='spacetrack' AND endpoint IN ('gp_history_topup','decay')
  ORDER BY ingest_run_id DESC LIMIT 2` shows two 'ok' rows with rows_ingested > 0, and
  `SELECT through FROM spacetrack_cursor` is within an hour of that night's step.
  Measured 2026-11-11: ok rows on every night since 2026-10-16 (27 each for decay and
  gp_history_topup, the other 26 each are the 07:10 run's by-design `skipped_fresh`, no
  errors); last night 45,772 element sets and 414 decay messages. The cursor reads 17:11 for
  a 19:11 step, because the window ends at `now - 2 h` (review I-2); the criterion's "within
  an hour" predates that change and should read "within two hours and a few minutes".
- [x] Rate check on the first live night: `SELECT count(*), max(finished_at) - min(started_at)
  FROM ingest_run WHERE source='spacetrack' AND started_at > now() - interval '1 day'` is at
  most 250 requests over at least 3 s each. Measured 2026-11-11: 130 ledger rows in the last
  day; the step took 396 to 585 s for 126 batches, about 4.6 s each.
- [x] **Next step, resolver wiring:** `spacetrack_decay` is a claims feed (one value per NORAD
  id from the newest run, read through `v_claim` via the 'satcat' NORAD link), and a db test
  shows a satellite with SATCAT decay 2024-01-01 and a Space-Track actual decay 2024-01-02
  resolving to 2024-01-02, with the Space-Track claim listed on `/api/satellites/<id>`; an
  `EXPLAIN (ANALYZE, BUFFERS)` of `v_current_claim` on production is no slower than before by
  more than 10%. Done 2026-11-12 (migration 0028, identity/claims.py, tests/
  test_spacetrack_decay_claims.py, 11 tests, four mutants each caught). Timed on production
  inside a rolled-back transaction, old view against new, three runs each: status 249 vs 254 ms,
  decay_date 180 vs 178 ms, owner 274 vs 266 ms, satellite detail 22 vs 20 ms (noise).

## Open questions
- (Vib, MOVED 2026-11-19) **Predictions.** Now docs/specs/spacetrack-reentry-predictions.md.
  Correction: TIP is a class of its own (1 / hour); the 60-day predictions (1 / week) are the
  ones inside the DECAY class.
- (Vib, SETTLED 2026-11-19: not run) **The July gap backfill** (Edge cases). Nothing on the
  sites reads those element sets, and it would be about 500 live requests.
- (Claude, SETTLED 2026-11-12: snapshot, built locally by folding landings, no extra pull)
  **Window vs. snapshot for the decay feed.** A 30-day window makes the claims feed
  close a claim when its object ages out. Either the next step pulls every Historical message
  (one daily query of the whole decay history, still within 1 / day) so the feed is a real
  snapshot, or the claims writer learns that a windowed feed's absences are not retractions.
  The first is simpler; it needs one live measurement of the response size.
- (Claude) Space-Track response time for a 1-day window of 100 ids is unknown (the July
  backfill saw 120 s timeouts on month windows). The step log records the step's time on the
  first live night; if it is long, raise the batch size or run the step after the publish
  steps instead.

- (Claude, from the 2026-10-16 review, M-2) **Placement before the publish chain.** The
  step has no time limit and the client allows 300 s timeouts with retries, so a slow
  Space-Track night (126 batches) holds `build_graph` and every publish step for hours. Add a
  time budget to the step, or move it after the publish steps (the graph would then see the
  rows a night later).
- (Claude, from the 2026-10-16 review, M-3) **Retries re-send a query that may already have
  been served.** After a timeout, 5xx or throttle stub the client re-sends up to 3 times (30,
  60, 120 s backoff); for DECAY (1 / day) and gp_history (once per element set) the timed-out
  attempt may have counted, and an 'error' row does not block the 19:10 retry. Inherited from
  the client, and within the "only after a failure" exception; decide whether DECAY should
  retry at all.
- (Claude, from the 2026-10-16 review, M-5) **The decay view.** An OK run that landed 0 rows
  is invisible to `v_spacetrack_decay_actual`'s `latest` CTE, so the view keeps the previous
  run; a NORAD id with several current satcat links shows the lowest `satellite_id` only.
  Settle both with the resolver wiring.
- (Claude, from the 2026-10-16 review, M-7) **Test gaps.** The "second run within the day"
  test passes `now + 12h`, but the gate reads the database's `now()`, so it tests "right
  after"; the 07:10/19:10 cadence is reasoned (the review worked it through), not tested.
  `main()` with credentials (exit 1 when one part fails and the other runs, `--only`,
  `--dry-run`) is untested, and so is the real `fleet_ids(decayed_after=...)` SQL (the
  reviewer ran it by hand).

## Decision log & lessons learned
- 2026-10-16 (Claude): the brief proposed a rolling `EPOCH > now-3d` window; Space-Track's
  documentation (fetched 2026-10-16) limits gp_history to once per element set and DECAY to
  once a day, so the windows became cursor-based and the decay gate 23 hours. Lesson: read the
  provider's per-class limits before choosing a window, not only the global request caps.
- 2026-10-16 (Claude): the rate-limit test on a fake clock found 251 requests in one trailing
  hour under a 250 cap: the client called the pacer's hook before its own 3 s throttle, so a
  send was delayed after the pacer had timestamped it. The throttle now runs first. The July
  backfill ran at 260 an hour, so it never reached Space-Track's 300.
- 2026-10-16 (Claude): production's `spacetrack` ledger rows are all from the July backfill,
  with endpoint `gp_history` or (before the ledger-hygiene change) the full query URL; none use
  `gp_history_topup` or `decay`, so no old row can satisfy the new gates.
- 2026-10-16 (Claude): the Codex verify pass could not run: `codex exec` rejects both the
  configured model and `gpt-5.5` on the ChatGPT login ("model is not supported when using
  Codex with a ChatGPT account"). The branch has had a Claude self-review only; run the verify
  pass after `codex login` is fixed, before merge. The db tests ran on a RAM-backed scratch
  TimescaleDB (127.0.0.1:5446), because the shared scratch on 5439 had crashed when the
  Docker VM's disk filled (58 GB, 100%).
- 2026-10-16 (review, applied by Claude): I-1 (an empty fleet, or 100+ ids returning nothing,
  advanced the cursor and lost the window for good), I-2 (a window ending at `now` can skip an
  element set published after its CREATION_DATE; now ends at `now - 2 h`), M-1 (advisory lock)
  and M-6 (`{"Login":"Failed"}` raises once, clearly) are fixed on this branch with tests. The
  migration became 0027 (main's 0026 is `join_rule_jcat_number`).
- 2026-10-16 (review, M-4): each window's edge second is fetched twice, because Space-Track's
  `--` range is inclusive and `since` equals the previous `through`. An element set created in
  exactly that second is downloaded on both nights and `ON CONFLICT` absorbs it. Accepted.
- 2026-10-16 (review, M-8): after the throttle-first swap, `_last_request_at` is recorded
  before the pacer can sleep, so right after a pacer sleep the 3 s spacing comes from the
  pacer's sliding window, not the throttle. The fake-clock test shows at most 20 a minute;
  harmless, recorded so a future change to either keeps both bounds tested.
- 2026-11-11 (Claude, space-ed): the three live-night criteria are checked against production
  (above). The feed has run green every evening since 2026-10-16 and adds 7 to 10 minutes to
  the nightly, so the M-2 time-budget question is not urgent. The resolver wiring is the open
  next step; with the feed live, the window-versus-snapshot question decides its shape first.
- 2026-11-12 (Claude, space-ed): resolver wiring shipped. The first cut recorded each landing
  as a "windowed" feed (absent keys left open). An independent review found two real defects in
  that: a better message (lower PRECEDENCE) that aged out was replaced by a worse one still in
  the window, flipping the resolved date, and a message withdrawn inside the window could never
  be retracted, while it outranks SATCAT. Both come from treating one 30-day landing as the
  record. The fix is the snapshot option without a second pull: `spacetrack_decay_message`
  accumulates every message, folding OK landings oldest first (all retained ones on the first
  night), and the claim is the best surviving message per object, recorded as an ordinary
  snapshot so a withdrawal closes it and the resolver's retraction falls back to SATCAT. The
  choice gained a total order (`decay_date DESC` last) here and in `v_spacetrack_decay_actual`.
  Lesson: a feed that only ever sends a window is not a snapshot, and "absent" means different
  things inside and outside the window; keep the record locally rather than inferring it.
- 2026-11-12 (Claude): dry run of the first fold on production (rolled back): 996 messages from
  the five retained landings, 177 superseded, 626 objects claimed, all matched to a satellite;
  133 displayed decay dates change, 80 of them by one day. The largest: NORAD 48587, where
  Space-Track's correction message of 2026-10-19 says 2024-01-07 and SATCAT and GCAT say
  2025-01-07; Space-Track wins by precedence and the disagreement shows on the Conflicts page.
  Expected knock-ons: more decay-date conflicts on /conflicts and in /api/stats, and a
  `spacetrack_decay` row in the report's unmatched section. Status is not taken from
  Space-Track, so a fresh decay can show a date while SATCAT still says operational for a day
  or two. Open (M-5, unchanged): a NORAD id with several current satcat links gives the claim
  to every one of them through v_claim, while `v_spacetrack_decay_actual` shows the lowest.
- 2026-11-12 (review, second pass): no defects in the fold. Added a test for a withdrawn
  message that comes back (dropping the line that clears the withdrawal had passed every test)
  and tightened the revision and empty-landing tests. Recorded as edge cases rather than fixed:
  the outage and prune gaps above. Product question for Vib: NORAD 48587 shows that one
  Space-Track message outranks SATCAT and GCAT together; a plausibility rule (for example,
  prefer the catalogs when both agree and Space-Track differs by a year) is possible.
- 2026-11-12 (Claude, at Vib's "proceed how you see fit"): the NORAD 48587 question settled with
  a narrow rule rather than a change of precedence. Measured on production first: of 631 objects
  with a Space-Track date, 493 match SATCAT exactly; where SATCAT and GCAT agree to within a day
  and the message differs, there are 10 objects, nine of them 2 to 11 days apart (the ordinary
  spread between a message and the catalogs) and one, 48587, exactly 366 days apart, the same
  day a year early. `identity/resolve.py` now sets a message aside when SATCAT and GCAT agree to
  within `CATALOGS_AGREE_DAYS` (1) and the message is more than `MESSAGE_OUTLIER_DAYS` (30) from
  SATCAT; it runs after the GCAT phase filter, so only a GCAT decay date can outvote a message.
  The claim stays on the record and on /conflicts, and `decay_messages_outvoted` in the resolver
  stats counts the objects each night (1 expected). A corrected message from Space-Track would
  supersede the bad one through the fold, and the rule would then stop firing on its own.
- 2026-11-13 (Claude, from the review of 84691af): a correction to the entry above and a more
  precise account of its last sentence, checked against a fresh read-only measurement on
  production at 01:23 UTC, which still gives 631 objects with a Space-Track date and 493 that
  match SATCAT exactly. First, the count: where SATCAT and GCAT agree to within a day, the
  message differs from SATCAT on 88 objects, not 10. Of those, 78 are one day apart, nine are 2
  to 11 days apart and one, 48587, is 366 days apart, so the 10 counted only the objects two or
  more days apart. The rule's margin is unchanged, because the largest gap below the outlier is
  11 days and the threshold is 30, and the rule still fires on 48587 alone. Second, the
  recovery, which the entry above states correctly for a correction that arrives with
  PRECEDENCE 1 but which does not hold for every correction: `_SNAPSHOT_SQL` in
  identity/claims.py keeps, per object, the surviving message with the lowest PRECEDENCE, then
  the newest MSG_EPOCH, then the latest decay date. A correction therefore supersedes the bad
  message (PRECEDENCE 1, MSG_EPOCH 2026-10-19 17:25 UTC) only when it sorts ahead of it in that
  order, which in practice means a lower PRECEDENCE, or PRECEDENCE 1 with a newer MSG_EPOCH. On
  production every message whose SOURCE is `satcat` has PRECEDENCE 1 and every one whose SOURCE
  is `decay_msg` has PRECEDENCE 2 (834 and 174 rows), so a correction that arrives as a
  `decay_msg` message would lose to the bad one, and the card would keep the catalogs' date
  only because the rule keeps firing. The bad message is also withdrawn if a landing that
  starts before 2026-11-17 17:25 UTC (its MSG_EPOCH plus `_WITHDRAW_INSIDE`, 29 days) does not
  carry it; 48587 has no other message, so its claim would then close and the card would fall
  back to SATCAT's date. After that date no landing can withdraw it, so it stays the message
  that the `spacetrack_decay` snapshot picks for 48587, and its claim stays open, until a
  message that sorts ahead of it arrives. Its row in `spacetrack_decay_message` is never
  deleted either way.
- 2026-11-13 (Claude, from the same review): `decay_messages_outvoted` was computed and then
  dropped, because build_graph's summary copied only the keys it named, so the nightly count
  above reached no one. The resolver now records the outvoted satellites, and the identity
  graph build summary in refresh.log prints their count and NORAD ids on a `decay messages
  outvoted:` line, which shows 0 too. A second firing, or a drop to 0 after Space-Track corrects
  or withdraws the message, can therefore be seen by reading the log after a nightly. The line
  is not an alert, because the nightly forwards only lines that begin with `!!`. The rule also
  needs every date it compares to give a day (`has_day` in identity/normalize.py): GCAT's month
  or year alone ('2024 May?', '2007?') parses to its first day, which could agree with SATCAT by
  coincidence and outvote a message that falls inside that month or year, so such a GCAT date no
  longer votes. No object with a message had one after the phase filter on 2026-11-13, so
  nothing changes today. Tests now pin both thresholds at their boundaries, the order after the
  GCAT phase filter and the stat's path into the summary, and a test without the database
  covers the rule (tests/test_resolve_decay_rule.py).
- 2026-11-13 (Claude): the prune gap that the 2026-11-12 review recorded as an edge case is
  closed (space a033089, live on the box). The nightly prune drops a `raw_spacetrack_decay`
  landing only when its run is at or before `claim_progress.last_run` for `spacetrack_decay`
  (`FOLDED_BY` in scripts/prune_snapshots.py), so a landing that a failed build_graph never
  folded stays until a later night folds it. The Constraints and Edge cases above now say so,
  and docs/specs/raw-retention.md records the guard in its decision log.
