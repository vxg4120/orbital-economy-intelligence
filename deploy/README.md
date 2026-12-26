# Orbital deploy — one small box, two stable apps

Runs both portfolio apps on a single always-on Hetzner box with real HTTPS domains,
replacing the laptop + ephemeral Cloudflare quick-tunnels (which flap whenever the
laptop's network drops).

```
                        Internet
                           │  (A records: DOMAIN, www., orbital., exo.)
                     ┌─────▼─────┐   ports 80/443
                     │   Caddy   │   automatic Let's Encrypt TLS
                     └──┬─────┬──┘
             orbital ───┘     └─── exo
              ┌──────────┐   ┌──────────┐
              │ oei-api  │   │ exo-api  │   FastAPI + built React SPA
              │  :8600   │   │  :8700   │
              └────┬─────┘   └────┬─────┘
                   └──────┬───────┘
                     ┌────▼────┐
                     │   db    │   TimescaleDB 2.28.2-pg17
                     │ oei+exo │   (single cluster, two databases)
                     └─────────┘
```

**Cost:** Hetzner CX33 (x86, 4 vCPU / 8 GB / 80 GB, $9.99/mo plus $0.60 for the IPv4, billed in USD before VAT; resized from CX23 at $6.49 on 2026-10-12 with `hcloud server change-type orbital cx33`, about a minute of downtime) · domain ≈ $10–12/yr.
Everything else (Caddy, Let's Encrypt, Docker) is free.

**Why one box:** the satellite app *requires* TimescaleDB at query time (a continuous
aggregate + compressed hypertable) and the data is ~3.9 GB — past every free managed
tier. Self-hosting the Timescale image on one VPS is both the cheapest and the simplest
stable option; splitting across serverless services wouldn't remove that DB cost.

---

## Files

| File | Purpose |
|------|---------|
| `docker-compose.yml` | db + oei-api + exo-api + caddy |
| `caddy/Caddyfile` | reverse proxy + auto-HTTPS for the landing page and both apps (hosts from `ORBITAL_DOMAIN` / `EXO_DOMAIN`) |
| `caddy/move/` | the redirects for moving an app to its own apex, imported only when `ORBITAL_MOVE` / `EXO_MOVE` is `on` (see [Domain move](#domain-move)) |
| `.env.example` | copy to `.env`, fill in secrets (gitignored) |
| `bootstrap.sh` | one-time box setup (Docker, clone repos) |
| `seed/dump-local.sh` | **on laptop** — dump oei + exo to `seed/*.dump` |
| `seed/restore-remote.sh` | **on box** — restore the dumps into the cluster |
| `update.sh` | **on box, after a git push**: update both apps, and go back when the new version does not answer |
| `nightly-refresh.sh` | cron job: refresh both catalogs twice a day (07:10 and 19:10 UTC) |
| `landing-snapshot.sh` | **before a landing deploy**: re-bake the landing's cached numbers from `/live/*`, then commit |

The two app images are built from `../Dockerfile` (space) and `../../exodossier/Dockerfile`,
so **both repos must be cloned as siblings** (`bootstrap.sh` does this):

```
~/apps/
  space/        deploy/   ← run compose from here
  exodossier/
```

---

## One-time rollout

### 1. Buy a domain (~$10–12/yr)
Any registrar (Porkbun, Cloudflare Registrar, and Namecheap are all cheap). A `.space`
TLD is thematic; `.dev`/`.app` are fine too. You need one domain — the apps live on
subdomains `orbital.` and `exo.`.

### 2. Create the Hetzner box
Hetzner Cloud → new project → **Add Server**:
- Location: Falkenstein, Nuremberg or Helsinki. The CX types are sold only there; Ashburn and
  Hillsboro have AMD types, at other prices.
- Image: **Ubuntu 24.04**.
- Type: **x86 → CX33** (4 vCPU / 8 GB / 80 GB; the price is under **Cost** above).
- SSH key: add yours (`cat ~/.ssh/id_ed25519.pub`; create with `ssh-keygen -t ed25519` if needed).
- Create. Note the public **IPv4**.

### 3. Point DNS
At your registrar (or Cloudflare DNS), add four **A records** → the box IPv4. The landing is on
the bare domain (many registrars write that as `@`) and `www`, the apps on the other two:

```
<yourdomain>           A   <box-ip>
www.<yourdomain>       A   <box-ip>
orbital.<yourdomain>   A   <box-ip>
exo.<yourdomain>       A   <box-ip>
```

If you use Cloudflare, set all four records to **DNS only (grey cloud)** for the first
boot so Caddy can complete the Let's Encrypt HTTP challenge; you can enable the proxy
(orange cloud) later.

### 4. Bootstrap the box
```bash
ssh root@<box-ip>
curl -fsSL https://raw.githubusercontent.com/vxg4120/orbital-economy-intelligence/main/deploy/bootstrap.sh | bash
# then edit secrets:
nano ~/apps/space/deploy/.env      # POSTGRES_PASSWORD, BASE_DOMAIN, ACME_EMAIL, (creds)
```
Generate a strong DB password with `openssl rand -hex 24`.

### 5. Seed the databases
On the **laptop** (with the local `oei-db` running):
```bash
cd ~/Development/repos/space/deploy
./seed/dump-local.sh
scp seed/oei.dump seed/exo.dump root@<box-ip>:~/apps/space/deploy/seed/
```
On the **box**:
```bash
cd ~/apps/space/deploy
docker compose up -d --build db      # start just the DB
./seed/restore-remote.sh             # restores oei (Timescale) + exo
```
Go on only after it prints `OK`. A line that starts with `!!` means that a dump was cut off on the
way or a step failed; the head of the script says how to start over.

### 6. Go live
```bash
docker compose up -d --build         # apis + caddy; TLS provisions in ~30s
```
Verify:
```bash
curl -s https://orbital.<domain>/api/stats | head
curl -s https://exo.<domain>/api/health
```
Open both in a browser — the SPAs load over real HTTPS.

### 7. Nightly refresh (cron)
```bash
crontab -e
# refresh both catalogs at 07:10 and 19:10 (matches the old cadence; trim to once if you like)
10 7,19 * * * /root/apps/space/deploy/nightly-refresh.sh
```
Logs land in `deploy/refresh.log`. Add `SPACETRACK_IDENTITY` / `SPACETRACK_PASSWORD` to
`.env` if you want the deep satellite history to keep advancing; without them the nightly
CelesTrak pull (current elements) still runs.

**Space-Track step (`oei_spacetrack`).** Between `oei_ingest_all` and `oei_build_graph`, the
nightly runs `scripts/spacetrack_topup.py`, which does two things at most once a day each:
it asks Space-Track's `gp_history` class for the element sets *created* since the last
successful night (the `spacetrack_cursor` table holds that mark; windows never overlap,
because Space-Track allows each element set to be downloaded once) for the benchmark fleet,
about 126 requests of 100 NORAD ids, and lands them in `gp_elements` as
`spacetrack_gp_history`; then it pulls the last 30 days of actual decays (`decay` class,
`MSG_TYPE` Historical) into `raw_spacetrack_decay`, read through `v_spacetrack_decay_actual`.
Requests are spaced 3 s apart and capped at 250 an hour, under Space-Track's 30 a minute and
300 an hour. With blank credentials the step prints one line and exits 0. `deploy/` is
bind-mounted but `scripts/` and `ingest/` are baked into the image, so the step needs
`docker compose up -d --build oei-api`, which also applies migration 0027, before it can run;
until then it soft-fails as `!! oei spacetrack top-up failed`. Spec:
`docs/specs/spacetrack-topup.md`.

**A refused catalog.** SATCAT, GCAT, the GP set, SatNOGS and the space weather are landed only when
the file has the expected shape and is no more than 5% smaller than the last good one. The build
takes back what the newest catalog no longer says, so a file cut short would wipe owners and decay
dates from the satellite pages. A refused file lands nothing and the site keeps the last good one,
and a space weather file must also reach at least as far as that did. The alert reads
`!! oei ingest_all failed`, as for any source that could not be pulled, the lines above it in
`refresh.log` say what was wrong, and the next nightly asks again. If the catalog really did shrink
that much, accept it once by hand (`--source gcat`, `gcat_orgs`, `gp`, `satnogs` or `sw` for the
others; the GP set no sooner than two hours after the refused pull, because CelesTrak answers an
earlier one with 403):

```bash
docker compose exec -T oei-api python scripts/ingest_all.py --source satcat --accept-shrink
```

The two FCC steps (`!! oei filing documents failed`, `!! oei schedule S specs failed`) fail in the
same way when more than half of the filings could not be fetched, or when the FCC hangs: after ten
minutes of requests that failed, the step gives up on the rest, so it cannot hold the nightly. They
are then due again at the next nightly, not six days later.

### 8. Retire the laptop demo
Once the box is verified, stop the laptop's tunnels/watchdog and repoint any shared links
to the new domains. The GitHub repos stay the durable code home.

---

## Operations

**Update after a git push**: one command on the box does all of it, for both apps:

```bash
~/apps/space/deploy/update.sh
```

On a box that has no such file yet, a pull brings it:
`cd ~/apps/space && git pull && deploy/update.sh`

While the old version serves, it pulls both repos, builds the images, checks the Caddyfile, changes
the databases and starts each new app once in a container of its own, where it has to answer. Then
it replaces the containers, which takes the two apps offline for some ten seconds, and waits until
both answer. The landing page is away for a moment too when Caddy has to get new settings, as it
does the first time. If an app does not answer, it puts the old version back. At the end it reloads
Caddy, looks at the three public addresses and rebuilds the figures of the bus pages. A line that
starts with `!!` says what went wrong and which version serves. It goes on when the connection to
the server is lost; `deploy/update.log` has what it said. Ctrl-C stops it, except in the seconds in
which it replaces the containers, and it can be run again at any point. It does not start while a
nightly runs, or within half an hour before one: the nightly runs inside the containers, so
replacing one stops it halfway. What is not running of the four containers gets started before it
builds, and also when it refuses.

The landing page, Caddy's file and the nightly's script are not in an image. The server uses them
straight from `~/apps/space`, so the landing page changes with the pull at the beginning. When there
is no update after all, because it was refused or went wrong, the folder returns to the commit it
was at. What was pulled by hand in the ten minutes before counts as a part of the update, and is
taken back with it, unless it has been put in since by the steps below. The first time that takes
`update.sh` away again: it says so, and the line above brings it back. Only when another update is
running does it leave the folder alone, because that one builds from there.

What an update that went wrong had changed in the tables of the databases by then stays, and the
version from before can read that. Its figures can differ until an update works: ExoDossier's version
of November counts more planets with a disputed status, because the new one says what two more of
NASA's words mean.

An update that a power cut or `kill -9` has ended is undone by the next `update.sh`, also when that
one refuses to start another: the folder, both apps with their settings and the bus pages' views go
back to the version from before. While a nightly runs only the folder does, which it says, and the
run after that does the rest. It finds such an update in git's own log of the folder, where
`git reflog` shows `update.sh: from ...` and no `update.sh: over` above it. It leaves everything as
it is when somebody has put the folder at a commit of their own since, when both apps run the new
version by then, and when they run a repair that was put in by the steps below.

`~/apps/space/deploy/update.sh --back` returns both apps to the images they ran before the last
update that brought something new, and the bus pages' views to the ones of that version. An update by
the steps below counts too, and several of them in a row count as one. The tables keep what the
update has added. The folder stays where it is, but a pull of the last ten minutes that neither this
script nor the steps below have put in is taken back here too. If the older version does not answer
any more, because the update has dropped a column or a setting that it needs, say, the newer one
returns. `docker system prune -a` deletes the older images, and with them this way back. Meant for
the hour in which the repair is made: the older code would build the bus figures by its own rules at
the next nightly. November's version of Orbital has no `/sitemap.xml` of its own, which was Caddy's.

The same steps by hand, outside the 07:10 and 19:10 UTC windows. A nightly can take more than an
hour. The last one is over when `grep ===== refresh.log | tail -1`, run in `deploy/`, says `done`:
```bash
cd ~/apps/space && git pull
cd ~/apps/exodossier && git pull
cd ~/apps/space/deploy && docker compose up -d --build
docker compose logs --since 10m oei-api | grep -E 'apply |wait |!!|Uvicorn running'
```

Do not stop the `up` line with Ctrl-C: it can leave an app without a container, and a second `up`
does not always repair that. `update.sh` does. Repeat the last line until it shows `Uvicorn
running`. Until then the container is still migrating and the orbital site is down. Each new
migration has an `apply` line; without one there was none.

The orbital container brings the schema up to date itself: on start it applies the new files in
`db/migrations` (`scripts/migrate.py --wait 60`) and then serves. One migration runs at a time, so
a second container or a run by hand never applies the same file twice. Stopping the container in
the middle of a file is safe too: the database undoes the file, and the next start runs it again.

- **`!! the database was not migrated`** in that log means the new code is serving the old schema.
  The lines above it say why, usually a table that stayed in use for the whole minute. The
  container tries again every five minutes until it works, and needs no restart then. When the
  same reason comes back each time, run it by hand with more patience:
  `docker compose exec -T oei-api python scripts/migrate.py --wait 900`
- **A slow migration** keeps the site down while it runs, because the old container has stopped by
  then. Apply such a one while the old version still serves, then run the `up` line above:
  `docker compose build oei-api && docker compose run --rm oei-api python scripts/migrate.py --wait 900`
- **`deploy/caddy/`** is read when Caddy starts, and the `up` line leaves a running Caddy alone.
  After a pull that changes that folder, run the checked sequence under "Caddy configuration
  updates" below.
- **The views in `metrics/`** are not migrations, and the image does not apply them. After a pull
  that changes that folder, run
  `docker compose exec -T oei-api python scripts/apply_metrics.py`. It replaces the plain views;
  a materialized one that already exists has to be dropped by hand first. The two files behind the
  bus pages (`benchmark_views.sql`, `bus_benchmarks.sql`) are installed by `scripts/build_bus.py`
  at every refresh. Until the next one the pages explain the new rules above figures that follow
  the old ones, so after a pull that changes either file run it once by hand, a minute or two:
  `docker compose exec -T oei-api python scripts/build_bus.py`
- **Rolling back:** `git revert` the change and run the `up` line again. Migrations only go
  forward. What one added stays, which the older code can read, though a row it added to a mapping
  counts there too; what one dropped or rewrote has to come back from a backup image or a dump.

**Logs:** `docker compose logs -f oei-api` (or `exo-api`, `caddy`, `db`). The requests to the sites
are in Caddy's access logs, which `deploy/visitors.sh` sums up.

Until December 2026 some of Caddy's logs kept the place that a visitor asked about on `/reachability`,
beside the visitor's address. To take the places out of what is there already, once, after the update,
in `deploy/` (the sites are away for some seconds, and `docker compose logs caddy` begins anew):

```bash
docker compose exec -T caddy sh -c 'cd /data/access && for f in orbital*.gz; do [ ! -e "$f" ] || gunzip "$f"; done; sed -E -i "s/(lat|lon)(=|%(25)*3d)[^&\"\\ ]*&?//gI" orbital*.log' && docker compose up -d --force-recreate caddy
```

### Disk and snapshot retention

Every ingest run lands a full copy of its source in the `raw_*` tables. The nightly's last oei
step, `scripts/prune_snapshots.py --apply`, keeps the newest 3 OK runs per table, the first
run of each month and every decay landing that the claims step has not folded yet, and deletes
the other finished runs, so the tables stop growing. The policy
and its reasons are in [docs/specs/raw-retention.md](../docs/specs/raw-retention.md). The
per-run assertion ledger, `source_assertion`, grew the same way (about 88 MB a day); it was
replaced by the `claim` table (one row per claim with its run range, 161 MB, see
[docs/specs/assertion-model.md](../docs/specs/assertion-model.md)) and renamed
`source_assertion_runs_20261012` on 2026-10-12. It was dropped on 2026-11-11 with the command
below (DROP returns the files at once, so no VACUUM was needed; disk went from 39% to 33%):

```bash
docker compose exec -T db psql -U oei -d oei -c 'DROP TABLE source_assertion_runs_20261012'
df -h /
```

#### Rolling the ledger back (before the drop)

The table was dropped on 2026-11-11, so this procedure is history. A rollback now starts from
a Hetzner backup image older than that date.

The renamed table is frozen at the rename and has no foreign key to `satellite`, so a week
of merges may leave rows pointing at deleted shells, and it holds no run after the rename.
Rolling back is therefore a procedure (rehearsed 2026-10-12 on a local copy), outside the
windows:

```bash
cd /root/apps/space && git revert --no-edit <the retirement merge> && cd deploy
docker compose up -d --build oei-api        # the dual writer and claim_is_current readers
docker compose exec -T db psql -U oei -d oei <<'SQL'
ALTER TABLE source_assertion_runs_20261012 RENAME TO source_assertion;
UPDATE source_assertion a SET satellite_id = NULL
 WHERE satellite_id IS NOT NULL
   AND NOT EXISTS (SELECT 1 FROM satellite s WHERE s.satellite_id = a.satellite_id);
ALTER TABLE source_assertion ADD CONSTRAINT source_assertion_satellite_id_fkey
  FOREIGN KEY (satellite_id) REFERENCES satellite;
DELETE FROM schema_migrations WHERE filename = '0024_ledger_retired.sql';
SQL
# then recreate claim_is_current from db/migrations/0022_linked_assertions.sql (the function
# body, unchanged) and run the next nightly: extract() fills the newest run idempotently.
```

The `exo` database lands copies the same way, and the nightly's last exo step runs exo's own
`scripts/prune_snapshots.py --apply` with the same policy (since 2026-10-09). Its one-time
compaction follows the ordered Rollout in the exodossier repo's `docs/specs/raw-retention.md`:
a verified laptop backup first, then `--compact` under `nohup` with a log, and the nightly step
only after that. The dry-run command below works for exo with `exo-api` in place of `oei-api`.
Exo's `source_assertion` is rebuilt from the newest runs every night, so it does not grow.

Deleting rows does not shrink the files. To return the space of a backlog to the OS, run the
one-time rewrite, outside the 07:10 and 19:10 UTC windows. Each table is locked while it is
rewritten, for seconds per table:

```bash
df -h /                                                                  # before
docker compose exec -T oei-api python scripts/prune_snapshots.py            # dry run: the plan
docker compose exec -T oei-api python scripts/prune_snapshots.py --compact  # rewrite
df -h /                                                                  # after
```

`--compact` only rewrites tables that still have droppable runs. If the nightly's `--apply`
has already deleted the backlog (it happened on 2026-10-01: 64 minutes of DELETE and VACUUM),
the dead space is inside the files and `--compact` reports nothing to drop. Then run
`VACUUM (FULL, ANALYZE) <table>` per table, largest first, under `nohup` with a log so a
dropped SSH session cannot interrupt it; each needs only its kept size as headroom and frees
its old file when it finishes (2026-10-01: all 13 tables in 35 s, 2.6 GB to 8.1 GB free).

Never run an ad-hoc `count(DISTINCT ...)` or a large sort against
`source_assertion_runs_20261012` (while it exists) or any other multi-GB table on the box:
Postgres spills the sort to disk, and on 2026-09-29 one such query filled the disk.

### Caddy configuration updates

Run these operator steps from `space/deploy`, outside the 07:10 and 19:10 UTC
nightly ingest windows. The `caddy/` directory is mounted read-only, rather than
the Caddyfile itself: replacing a single bound file through git or an editor can
leave the container reading its old inode even after a graceful reload.
See the [official image guidance](https://github.com/docker-library/docs/blob/master/caddy/README.md#-do-not-mount-the-caddyfile-directly-at-etccaddycaddyfile).

When first adopting the directory mount, recreate **only Caddy** so Docker picks
up the new mount (brief proxy interruption; existing TLS/config volumes persist):

```bash
docker compose up -d --no-deps --force-recreate caddy
```

For subsequent configuration updates, run this checked sequence; a successful
API image rebuild does not reload Caddy. The hash comparison also detects an old
single-file mount. Do not hide command failures behind unchecked `tail` pipelines.

```bash
(
  set -eu
  host_hash=$(sha256sum caddy/Caddyfile)
  mounted_hash=$(docker compose exec -T caddy sha256sum /etc/caddy/Caddyfile)
  test "${host_hash%% *}" = "${mounted_hash%% *}"
  docker compose exec -T caddy caddy validate --config /etc/caddy/Caddyfile --adapter caddyfile
  docker compose exec -T caddy caddy reload --config /etc/caddy/Caddyfile --adapter caddyfile
  python3 ../scripts/check_landing.py https://vibcreates.com
)
```

The read-only smoke check requires an unknown URL to return both HTTP 404 and the
styled recovery page. HTTP status alone, a direct `/404.html` request, or Caddyfile
validation does not establish that visitors receive the recovery page.

`caddy reload` re-reads the Caddyfile but not the container's environment. A change to a
Caddy variable in `.env` or `docker-compose.yml` (`BASE_DOMAIN`, `ORBITAL_DOMAIN`, `EXO_DOMAIN`,
`ORBITAL_MOVE`, `EXO_MOVE`) needs the container recreated, which `docker compose up -d caddy`
does whenever the rendered environment differs. The first deploy of the per-app domain
variables is such a change: a container started before them has no `ORBITAL_DOMAIN`, and
`caddy validate` in the sequence above fails with "server block without any key" instead of
reloading. Recreate Caddy for that deploy.

Orbital serves its own `/sitemap.xml` (`api/sitemap.py`), built from its origin, and Caddy
passes the path through; its `robots.txt` is Caddy's, with a `Sitemap:` line naming the host
that was asked. Exo's sitemap and `robots.txt` are still Caddy literals in exo's host block;
their `<loc>`s and `Sitemap:` line also name the host that was asked, so they follow an exo move
with no edit.

#### Handing exo's sitemap to its app

The exodossier branch `claude/domain-ready-seo` adds `/sitemap.xml` and `/robots.txt` to exo's
app (`api/routers/sitemap.py`). Once that is merged **and running on the box**, the literal can
go. Order matters: if Caddy stops answering those paths while the old exo-api still runs, the
app answers them with the SPA shell and a 200, which is what crawlers got before the literals.

```bash
cd ~/apps/exodossier && git pull && cd ~/apps/space/deploy
docker compose build exo-api && docker compose up -d exo-api
# both must print <?xml / User-agent before you go on
docker compose exec exo-api python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8700/sitemap.xml').read()[:5])"
docker compose exec exo-api python -c "import urllib.request as u; print(u.urlopen('http://127.0.0.1:8700/robots.txt').read()[:10])"
```

Only then, in a commit here: delete the `header /sitemap.xml` and `respond /sitemap.xml` lines
from exo's host block, and move the `respond /robots.txt` block out of the `(spa)` snippet into
orbital's host block; then reload Caddy with the sequence above.

### Domain move

Each app can move from its subdomain of `BASE_DOMAIN` to an apex of its own (likely
`orbitcensus.org` for orbital and `exodossier.org` for exo; the names below are examples) by
configuration alone. `vibcreates.com` and its landing stay where they are. Nothing redirects
until an app's `*_MOVE` flag is `on`, and the apps can move on different days; the steps are
per app, shown for orbital, with exo's names in brackets.

What moves where:

| | before | after |
|---|---|---|
| Caddy host block | `orbital.vibcreates.com` | `ORBITAL_DOMAIN` (`EXO_DOMAIN`) |
| old subdomain | serves the app | 301 to the same path and query on the new apex; the IndexNow key file still answers 200 (`caddy/move/orbital-on.caddy`) |
| `www.<new apex>` | (none) | 301 to the apex |
| app origin (canonical, og, JSON-LD, sitemap `<loc>`s) | `web/public/seo-routes.json` `site.origin` | set by `scripts/set_origin.py` in each repo |
| exo's links into orbital | `ORBITAL_ORIGIN` default | follows `ORBITAL_DOMAIN` (`docker-compose.yml`) |

**1. Buy the domain** at any registrar. Turn off any registrar parking, forwarding or
"email forwarding" records that would fight the A records.

**2. DNS, a day ahead.** Two A records to the box (`hcloud server ip orbital`, or the IPv4 the
existing `orbital` / `exo` records point at):

```
orbitcensus.org       A   <box-ip>
www.orbitcensus.org   A   <box-ip>
```

Leave the `orbital.vibcreates.com` and `exo.vibcreates.com` records in place for good: the
redirects live on them. Check `dig +short orbitcensus.org www.orbitcensus.org` answers the box
IP before going on; Caddy can only get the certificates once it does.

**3. Search Console, a day ahead.** Add the new apex as a **Domain** property
(`orbitcensus.org`) and verify it with the DNS TXT record it offers; a Domain property covers
`www` and both schemes. A **URL-prefix** property for `https://orbitcensus.org/` verifies by the
`google-site-verification` meta tag already in `web/index.html` (one token for the account), but
only once the new apex serves the app, so add that one after step 5 if wanted.

**4. The origin, on a branch.** In the app's repo:

```bash
python scripts/set_origin.py https://orbitcensus.org     # rewrites seo-routes.json + index.html
python scripts/set_origin.py --check                     # 0: every copy agrees
pytest -q -m "not db" tests/test_origin.py tests/test_seo_head.py tests/test_sitemap.py
git commit -am "Origin: https://orbitcensus.org"         # merge to main when ready to cut over
```

(exo has its own `scripts/set_origin.py`; run it there with `https://exodossier.org`.)
Merging this does nothing to the live site until the image is rebuilt in step 5.

**5. Cut over, outside the 07:10 and 19:10 UTC windows.** First save the old sitemap: once the
old host redirects, its `/sitemap.xml` 301s to the new one, which lists only new URLs, and the
old URL list is needed for IndexNow in step 7.

```bash
curl -s https://orbital.vibcreates.com/sitemap.xml > ~/old-orbital-sitemap.xml  # [exo.]
```

If it is a sitemap index (`<sitemapindex>`), save each `sitemap-N.xml` it names as well. Then on
the box, from `space/deploy`:

```bash
cd ~/apps/space && git pull && cd deploy
docker compose build oei-api                 # [exo: build exo-api after pulling ~/apps/exodossier]
# .env: set both lines together. The domain alone would leave the old subdomain unserved;
# the flag alone names the old host twice, which Caddy refuses.
#   ORBITAL_DOMAIN=orbitcensus.org            [EXO_DOMAIN=exodossier.org]
#   ORBITAL_MOVE=on                           [EXO_MOVE=on]
nano .env
docker compose up -d oei-api caddy           # [exo-api caddy]; recreates Caddy with the new env
docker compose logs --since 2m caddy | grep -E 'certificate obtained|error'
```

Caddy asks Let's Encrypt for `orbitcensus.org` and `www.orbitcensus.org` on start; until the
certificates land (seconds, once DNS is right) the redirect target fails TLS, so watch the log
line above before announcing anything.

**6. Verify** (each should print what its comment says):

```bash
curl -sI https://orbital.vibcreates.com/resolver/1?x=1 | grep -iE '^(HTTP|location)'
#   HTTP/2 301 / location: https://orbitcensus.org/resolver/1?x=1
curl -s  https://orbital.vibcreates.com/8772f058e23a0521b19e03d2f3b9b89c.txt   # the key, 200
curl -sI https://www.orbitcensus.org/operators | grep -i location               # the apex
curl -s  https://orbitcensus.org/ | grep -o '<link rel="canonical"[^>]*>'      # new origin
curl -s  https://orbitcensus.org/robots.txt                                    # Sitemap: new
curl -s  https://orbitcensus.org/sitemap.xml | head -c 300                     # new <loc>s
python3 ../scripts/check_landing.py https://vibcreates.com                     # landing intact
```

**7. Tell the search engines.**
- Google: in the **old subdomain's own URL-prefix property** (`https://orbital.vibcreates.com/`,
  verified by HTML tag on 2026-11-22; not a `vibcreates.com` Domain property, which would move the landing
  too), Settings → **Change of address** → pick the new property. It checks the 301s on a few
  URLs. Then submit `https://orbitcensus.org/sitemap.xml` in the new property. Do not resubmit
  the old property's sitemap: it now redirects to another host, and Change of Address plus the
  301s are what move the old URLs.
- Bing and the other IndexNow engines: POST the old URLs (the `<loc>`s in
  `~/old-orbital-sitemap.xml`, saved in step 5) with
  `"host": "orbital.vibcreates.com"` and the new ones with `"host": "orbitcensus.org"` to
  `https://api.indexnow.org/indexnow`, key `8772f058e23a0521b19e03d2f3b9b89c`, with
  `keyLocation` on the matching host (the key file answers on both). Bing Webmaster Tools also
  has a Site Move tool; use it if the old site is verified there.
- Links you control: the vibcreates.com landing (`deploy/landing`) and exo's satellite links
  still name the old host until they are updated; exo's follow `ORBITAL_DOMAIN` once its image
  reads `ORBITAL_ORIGIN`. The landing is its own change.

Keep the redirects for at least a year (Google asks for 180 days; there is no cost to keeping
them for good) and do not reuse the old subdomains for anything else.

**Rollback.** Before Change of Address is filed, put `.env` back (`ORBITAL_DOMAIN=` blank,
`ORBITAL_MOVE=off`), revert the origin commit (or `scripts/set_origin.py
https://orbital.vibcreates.com`), `docker compose build oei-api && docker compose up -d oei-api
caddy`. Browsers cache a 301 indefinitely, so visitors who already followed one keep going to
the new apex: keep its DNS pointing here, and if it must stop serving the app, give it a 301
back (a block like `move/orbital-on.caddy` with the hosts swapped). After Change of Address,
cancel it in the same Search Console screen before rolling back.

### Landing snapshot numbers

`landing/lab/index.html` carries hardcoded copies of the numbers its own script fetches from
`/live/orbital` and `/live/exo`. They are what the first paint, scrapers and a no-JS reader
see, and what a tile keeps when its platform is down. Nothing refreshes them automatically,
so re-bake them before any landing deploy and commit the result, from the repository root:

```bash
deploy/landing-snapshot.sh            # against https://$BASE_DOMAIN, or https://vibcreates.com
git add deploy/landing/lab/index.html && git commit -m "Landing: snapshot $(date -u +%F)"
```

It bakes whatever the live endpoints serve at that moment, so a deploy that itself changes
the data (a graph rebuild, a dedupe) ships numbers from before the change. When that
happens, run it once more after the deploy has settled and pull again.

**Backups:** Hetzner automatic backups are ON for `orbital` (since 2026-10-12, 20% of the server
price, window 02-06 UTC, seven rolling daily images of the whole disk, listed by
`hcloud image list --type backup`). They are crash-consistent: a restored Postgres reports
"database system was not properly shut down" and replays WAL, which took under a second in
the rehearsal. The `pgdata` volume holds all state. For a logical copy as well, re-run
`seed/dump-local.sh`-style dumps on the box against the `db` service.

**Restore rehearsal (done 2026-10-16, 9 minutes, under 2 cents):** restore to a SECOND server,
never over `orbital`, and neutralise the clone the moment SSH answers, because it boots as a
full copy of production with every container on `restart: unless-stopped`: it would pull every
feed from a second IP, page the ntfy topic with any `!!` line, and Caddy would start ACME for
the real hostnames against DNS that still points at `orbital` (failed validations count toward
Let's Encrypt's rate limit). So do not start the clone within 15 minutes of 07:10 or 19:10 UTC,
and run the ssh step straight after the create returns.

```bash
hcloud server create --name restore-rehearsal --type cx33 --location hel1 \
    --image <backup image id> --ssh-key vib-laptop          # ~1 min to boot
ssh root@<clone ip> 'crontab -r; cd /root/apps/space/deploy; docker compose stop caddy;
    sed -i "s/^ALERT_URL=.*/ALERT_URL=/" .env'               # no nightly, no alerts, no TLS
ssh root@<clone ip> 'docker logs orbital-db 2>&1 | grep -E "redo done|ready to accept"
    docker exec orbital-db psql -U oei -d oei -Atc "select count(*) from satellite"
    docker exec orbital-oei-api python -c "import urllib.request as u; print(u.urlopen(\"http://127.0.0.1:8600/api/stats\").read()[:80])"
    docker exec orbital-exo-api python -c "import urllib.request as u; print(u.urlopen(\"http://127.0.0.1:8700/api/stats\").read()[:80])"'
hcloud server delete restore-rehearsal                    # leave the account's backup images alone
```

Counts should match the nightly that ran just before the image's creation time (Hetzner
timestamps backups in the account's timezone). A real disaster recovery differs in
three ways: keep the crontab and ALERT_URL (the new box IS production now), leave Caddy
running, and repoint every DNS A record to the new IP: the bare domain, `www`, `orbital` and
`exo`, plus the new domain of an app that has moved (`ORBITAL_DOMAIN` and `EXO_DOMAIN` in `.env`).
The old server's certificates are in the image, so TLS resumes without a new issuance.

**TLS not issuing?** Check DNS resolves to the box (`dig orbital.<domain>`), ports 80/443
are open (Hetzner firewall off by default), and `docker compose logs caddy`.
