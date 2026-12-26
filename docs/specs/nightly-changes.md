# Spec: what changed last night, and every night before

**Status:** the panel was built on 2026-12-22 (branch `fix/overview`), the kept nights, their pages and
the feed on 2026-12-23 (branch `feat/nights`); neither is deployed yet
**Owner:** Vib
**Repos touched:** space
**Last updated:** 2026-12-23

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
| Newly cataloged | neither SATCAT nor GCAT gave a name, status or decay date before | the second catalog to list an object |
| Renamed | the name shown opened that night and differs in letters or digits | STARLINK-38435 becoming Starlink 38435; a name from `display_names.yml`; a SATCAT name GCAT's stands before |
| Status changed | a catalog gave a new code, and the status shown is not the one shown before that night's reads | a second code for the same status (SATCAT's + and X); GCAT's phases in orbit, which say nothing about whether the object works; an object that came down |
| Came down or broke up | the site shows a decay date, and the first word of it came that night, or came before any catalog listed the object and the object is new. Mostly reentries, but a landing on the Moon and a breakup in orbit have one too, so the panel does not say "reentered", and not "no longer in orbit" either: what is left of a satellite that broke up mostly still is | a second catalog confirming it; a date set aside because the object is still tracked (decay-tracked-after.md) |

- **The night** is the newest read of SATCAT or GCAT, with every feed read within 18 hours of it.
  The two slots are twelve hours apart, two reads of one feed about a day. A feed last read on
  another night is left out, and the panel says when that was.
- **Bulk.** A read that opened more than 3,000 claims is left out, and the panel says so. An ordinary
  evening opens 9 to 200.
- **After an outage** the title says "since" and the date of the read before, because the changes of
  all those days arrive at once.
- **The status** is compared in the resolver's own record (`satellite_status_history`, one row per
  satellite and read, stamped with the time of the read), not by the codes. So the panel agrees with
  the page whatever the resolver makes of a code that says nothing (SATCAT's "?"). A reentry that
  GCAT takes back is a change from DECAYED also when SATCAT is read twelve hours later: the resolver
  then writes SATCAT's status with the time of SATCAT's last read, which is older than GCAT's word.
- **Not told:** a value a catalog stopped giving without giving another.

## Interface
`GET /api/changes` (api/routers/changes.py, WarmCache name `changes`):
`as_of` (null before the first read), `feeds` (`source`, `run`, `as_of`, `since`, `opened`,
`left_out`: null, `bulk` or `other_night`), and the groups `cataloged`, `renamed`, `status`, `reentered`, each
with `total`, `payloads` and at most ten `rows`. Payloads come first, and every launch gets a row
before any gets a second, so that one launch of thirty Starlinks does not fill the list.

The panel (`WhatChanged` in web/src/components/Stories.tsx) shows five rows of each group and folds
the rest. It is left out while the API does not answer or no catalog has been read. A link under it
leads to every night with all its objects.

## Every night, kept
The endpoint tells the newest night alone, and once the next one had followed it was gone for good:
the claims say when a catalog gave a value, and not what the site showed before. So the graph build
keeps each night as its last step (`_keep_night` in scripts/build_graph.py, `keep` in api/nights.py,
table `catalog_night` of migration 0035), in the form of `/api/changes` and with all its rows. When
that fails, the graph stands all the same, and a line with "!!" in the log says so, which the nightly
forwards.

- **A night is a day** (UTC) on which any of the three feeds was read, also the decay messages alone.
  The second slot of a day writes its night again, with what it added.
- **Every read is told once.** A night has, of each feed, all that came after the read that the last
  night before it had told, by the numbers of the runs. (With SATCAT in the morning and GCAT in the
  evening, the Overview still shows in the morning what GCAT brought the evening before.) So nothing
  is lost when a build or a download fails: the next night has it. Until 2026-12-23 a night had the
  newest read of each feed alone, and what came in a day before that and was not built was never told.
- **A night can be written any number of times** and says the same, because it starts from the night
  before and not from itself.
- **Nothing is filled in.** The first night is the one of the first build with this, and has the reads
  of its own day. Until then the page says that there is none yet.
- **After a day without a read** the page and the entry in the feed say since when these are the
  changes, for each feed that is further back than a day. That is said of the night and not of the
  news: an object that came down is often told days later. The list of nights does not say it.
- **A feed that was not read that day** is named with the day of its last read.
- **A reload is no quiet night.** The list names the catalog and shows a dash in place of a zero.
- **A record can be merged into another later.** A night goes on naming an object by the number it had
  then. `/resolver/<number>` and `GET /api/satellites/<number>` lead on to the record it went into, by
  `merge_log`, and the address follows.

| Address | What it gives |
|---|---|
| `/changes` | the nights by month, newest first, 30 to a page: how many of each group, and which catalog was reloaded |
| `/changes/2026-12-22` | one night with all its objects, and the nights beside it. A day without one answers 404 |
| `/changes.xml` | an Atom feed of the last 30 nights with the first ten rows of each group. A night without news has no entry |
| `GET /api/nights?limit=&offset=` | `total`, and the nights in numbers, with `reloaded` |
| `GET /api/nights/2026-12-22` | the night in the form of `/api/changes`, with `told_at` and the days `earlier` and `later`. In its `feeds`, `since` is the day of the read that the night before had told |

- **Without script** (api/nights_head.py): the head of a night's page is its news in a sentence, and
  its body lists every object with a link. So a crawler finds a satellite's page the day it is
  cataloged. The body of `/changes` links the last 30 nights, and each night the ones beside it. The
  sitemap has `/changes` alone.
- **The words** of the feed and of the heads are those of the page (`changedLead` in Stories.tsx and
  `news` in api/nights.py say the same, as do `nightTitle` in seo.ts and `night_title`).
- **An entry goes by its day**, not by its address
  (`tag:vibcreates.com,2026-12-23:orbital/changes/<day>`), so a move of the site hands nothing out
  twice. The date in it is one on which the domain was ours, and must never be changed. Its `updated`
  is the time at which the night last changed.

## Measured (2026-12-23, 728,000 planted claims as in production, processor time)
- An ordinary night of 450 claims: 40 to 75 ms for the Overview, and as much to keep it. Two reads
  that are told together: 55 to 75 ms. The night after a bulk reload: 90 ms. The reload itself:
  170 ms. A night just under the bulk limit in both catalogs: 280 ms. These are with 2.95 million
  status rows, 41 for each satellite.
- The same question with plain joins: 1.5 s, because the planner hashes the claim and identifier
  tables whole. The statement instead starts at the feed's newest older claim (claim numbers follow
  the order of the reads) and probes the key indexes, so no index on `claim.first_run` is needed.
- A year of kept nights, 40 to 80 objects each: 1 to 2 MB. The first page of the list takes 6 ms, the
  twelfth 34 ms, a night 2 ms, and the feed, which is written ahead every quarter of an hour, 10 ms.

## Acceptance criteria
- [x] tests/test_api_changes.py: every row of the table above, two slots of a day, an outage, a bulk
  reload, a catalog read twice, merged and moved catalog keys, the resolver's own status rows, an
  empty database.
- [x] web/src/__tests__/changes.test.tsx: titles, singular and plural, notes for feeds left out, the
  fold, and an Overview against an API without the endpoint.
- [x] tests/test_nights.py: what is kept and when, both slots of a day, a build without a new read, a
  build that fails, the list, a night and its neighbours, both heads, and the feed read back as XML.
  Eleven days in which every read and every build can fail, twelve times over: each change is told
  once. web/src/__tests__/nights.test.tsx: both pages, with nothing kept, with a wrong day, page by page.
- [x] 86 faults were put into the code of 2026-12-23, one at a time, 37 of them into the statement and
  its rules. 71 of the first 82 made a test fail, the other eleven were given one, and now each does.
- [x] Three programs make up eight days of catalogs, resolve them, and compare every night with the pages
  before and after it. In 240 such runs, 140 of them with one read in seven and one build in ten
  failing, they found nothing wrong.
- [ ] After the deploy: `/api/changes` names the newest reads, its counts match the `closed` and
  `opened` figures in the nightly log in size, and three rows of each group are right on their pages.
- [ ] After the first nightly with it: `/changes` lists that night, and `/changes.xml` has its entry.
