# Spec: what changed last night

**Status:** built 2026-12-22 on branch `fix/overview`, not deployed yet
**Owner:** Vib
**Repos touched:** space
**Last updated:** 2026-12-22

## Goal
The refresh reads each catalog about once a day and rebuilds the graph, but nothing on the site
showed it, so a returning visitor saw much the same page. The claim table (assertion-model.md)
already records which values a catalog started and stopped giving. The Overview now tells the newest
reads as news, under "Latest launches": objects no catalog listed before, new names, changes of
status and objects that came down or broke up, each linked to its page.

## The rule
**A row is there for something the site itself shows differently.** A catalog gave a new value that
night, the page follows it, and the page showed something else before.

| Group | Listed when | Not listed |
|---|---|---|
| Newly cataloged | no catalog gave a name, status or decay date before | the second catalog to list an object |
| Renamed | the name shown opened that night and differs in letters or digits | STARLINK-38435 becoming Starlink 38435; a name from `display_names.yml`; a SATCAT name GCAT's stands before |
| Status changed | a catalog gave a new code, and the status shown is not the one shown before that night's reads | a second code for the same status (SATCAT's + and X); GCAT's phases in orbit, which say nothing about whether the object works; an object that came down |
| Came down or broke up | the site shows a decay date, and the first word of it came that night. Mostly reentries, but a landing on the Moon and a breakup in orbit have one too, so the panel does not say "reentered", and not "no longer in orbit" either: what is left of a satellite that broke up mostly still is | a second catalog confirming it; a date set aside because the object is still tracked (decay-tracked-after.md) |

- **The night** is the newest read of SATCAT or GCAT, with every feed read within 18 hours of it.
  The two slots are twelve hours apart, two reads of one feed about a day. A feed last read on
  another night is left out, and the panel says when that was.
- **Bulk.** A read that opened more than 3,000 claims is left out, and the panel says so. An ordinary
  evening opens 9 to 200.
- **After an outage** the title says "since" and the date of the read before, because the changes of
  all those days arrive at once.
- **The status** is compared in the resolver's own record (`satellite_status_history`, one row per
  satellite and read, stamped with the time of the read), not by the codes. So the panel agrees with
  the page whatever the resolver makes of a code that says nothing (SATCAT's "?").
- **Not told:** a value a catalog stopped giving without giving another.

## Interface
`GET /api/changes` (api/routers/changes.py, WarmCache name `changes`):
`as_of` (null before the first read), `feeds` (`source`, `as_of`, `since`, `opened`, `left_out`:
null, `bulk` or `other_night`), and the groups `cataloged`, `renamed`, `status`, `reentered`, each
with `total`, `payloads` and at most ten `rows`. Payloads come first, and every launch gets a row
before any gets a second, so that one launch of thirty Starlinks does not fill the list.

The panel (`WhatChanged` in web/src/components/Stories.tsx) shows five rows of each group and folds
the rest. It is left out while the API does not answer or no catalog has been read.

## Measured (2026-12-22, 717,000 planted claims against production's 730,000, processor time)
- An ordinary night of 450 claims: 40 ms. The night after a bulk reload: 125 ms. The reload itself,
  or a night just under the bulk limit in both catalogs: about 300 ms. These are with 2.95 million
  status rows, 41 for each satellite.
- The same question with plain joins: 1.5 s, because the planner hashes the claim and identifier
  tables whole. The statement instead starts at the feed's newest older claim (claim numbers follow
  the order of the reads) and probes the key indexes, so no index on `claim.first_run` is needed.

## Acceptance criteria
- [x] tests/test_api_changes.py: every row of the table above, two slots of a day, an outage, a bulk
  reload, a catalog read twice, merged and moved catalog keys, the resolver's own status rows, an
  empty database. 27 broken variants of the statement and the rules were tried, and each made a
  test fail.
- [x] web/src/__tests__/changes.test.tsx: titles, singular and plural, notes for feeds left out, the
  fold, and an Overview against an API without the endpoint.
- [ ] After the deploy: `/api/changes` names the newest reads, its counts match the `closed` and
  `opened` figures in the nightly log in size, and three rows of each group are right on their pages.
