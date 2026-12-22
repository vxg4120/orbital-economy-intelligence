#!/usr/bin/env bash
# Run on the BOX from the deploy/ dir, after `docker compose up -d db` (healthy)
# and after copying oei.dump + exo.dump into deploy/seed/.
# Restores the satellite DB with Timescale pre/post_restore (hypertable + cagg),
# then the vanilla exo DB.
#
# For a new, empty database volume. There two whole dumps restore without a single error, so
# any error stops the script: a database that lost its indexes or half its tables must not go
# online, and its row counts can look right. Over databases that are already filled every
# object fails with "already exists". To start over, empty the volume first; this deletes BOTH
# databases:  docker compose down && docker volume rm orbital_pgdata
set -euo pipefail
cd "$(dirname "$0")/.."               # deploy/
DC="docker compose"
D=seed

fail() { echo "!! $*" >&2; exit 1; }
trap 'echo "!! stopped at line $LINENO: the restore is not complete, do not start the site on it" >&2' ERR

for name in oei exo; do
  [ -f "$D/$name.dump" ] || fail "missing $D/$name.dump"
done

# Asked over TCP: the first start of a new volume sets it up with a temporary server that answers
# on the socket only and is shut down again when it is done.
echo "Waiting for db…"
until $DC exec -T db pg_isready -h 127.0.0.1 -U oei -d oei >/dev/null 2>&1; do sleep 2; done

echo "== Reading both dumps to the end =="
# Before either database is touched. A dump that was cut off on the way still opens, and only
# fails after its tables, before its indexes.
for name in oei exo; do
  $DC cp "$D/$name.dump" "db:/tmp/$name.dump"
  $DC exec -T db pg_restore -f /dev/null "/tmp/$name.dump" \
    || fail "$D/$name.dump is cut off or damaged. Nothing was restored; copy it to the box again."
done

echo "== Restoring oei (Timescale) =="
# In two parts, with the contents of the stored views in the second. pg_restore would fill those on
# its way through. In restoring mode TimescaleDB hides its compressed chunks, so they would lack
# every older element set, and before an ANALYZE the planner does not know how large a table is: on a
# copy with 1,000 satellites, filling mv_bus_behavior_sat was still going after nine minutes instead
# of taking a second.
$DC exec -T db sh -c "pg_restore -l /tmp/oei.dump > /tmp/oei.list &&
  sed '/MATERIALIZED VIEW DATA/d' /tmp/oei.list > /tmp/oei.tables &&
  sed -n '/MATERIALIZED VIEW DATA/p' /tmp/oei.list > /tmp/oei.views"
into_oei="pg_restore -U oei -d oei --no-owner --no-privileges"
$DC exec -T db psql -U oei -d oei -c "SELECT public.timescaledb_pre_restore();"
restored=yes
$DC exec -T db $into_oei -L /tmp/oei.tables /tmp/oei.dump || restored=no
# Also after a failure, or the database stays in restoring mode.
$DC exec -T db psql -U oei -d oei -c "SELECT public.timescaledb_post_restore();"
[ $restored = yes ] || fail "oei was not restored whole (see above). Do not start the site on it."
$DC exec -T db psql -U oei -d oei -c "ANALYZE"
$DC exec -T db $into_oei -L /tmp/oei.views /tmp/oei.dump
$DC exec -T db rm -f /tmp/oei.dump

echo "== Restoring exo (vanilla) =="
$DC exec -T db psql -U oei -d oei -tc "SELECT 1 FROM pg_database WHERE datname='exo'" | grep -q 1 \
  || $DC exec -T db psql -U oei -d oei -c "CREATE DATABASE exo"
$DC exec -T db pg_restore -U oei -d exo --no-owner --no-privileges /tmp/exo.dump
$DC exec -T db rm -f /tmp/exo.dump

echo "== Sanity =="
$DC exec -T db psql -U oei -d oei -tAc "SELECT 'oei satellites = '||count(*) FROM satellite"
$DC exec -T db psql -U oei -d exo -tAc "SELECT 'exo candidates = '||count(*) FROM candidate"
echo "OK. Now: docker compose up -d"
