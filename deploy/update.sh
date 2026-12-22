#!/usr/bin/env bash
# Bring the server to what is on GitHub: both apps, their databases, Caddy's configuration and the
# figures of the bus pages. Safe to run again at any point, also after it stopped halfway.
#
#   ./update.sh          update both apps
#   ./update.sh --back   return both apps to the images they ran before the last update
#
# What can go wrong goes wrong while the old version still serves: first the new images are built, the
# Caddyfile is checked, the databases are changed, and each new app has to answer in a container of
# its own. Then the containers are replaced, which takes the two apps offline for some ten seconds.
# If one does not answer after that, both go back to the version from before.
# README "Update after a git push" has the same steps by hand. What it says is kept in update.log.
set -uo pipefail
cd "$(dirname "$0")" || exit 1        # deploy/
exec < /dev/null                      # no step below may wait for the keyboard
trap '' HUP                           # or stop when the connection to the server is lost

DC="docker compose"
APPS="oei-api exo-api"
CADDYFILE="--config /etc/caddy/Caddyfile --adapter caddyfile"
QUIET_MINUTES=30                      # no update starts when a nightly does within this time
problems=                             # set when something is left to do by hand

say()  { printf '\n== %s\n' "$*"; }
warn() { printf '!! %s\n' "$*" >&2; problems=yes; }
stop() { printf '\n!! %s\n' "$*" >&2; exit 1; }
unchanged="Both apps still run the version from before."

# After the build, while the old version still serves: what runs gets its name back, so that no later
# `docker compose up` starts what has just failed.
give_up() {
  local app
  for app in $APPS; do
    docker tag "orbital/$app:running" "orbital/$app:latest"
  done
  stop "$* $unchanged"
}

quietly() {   # what a command has to say is of interest only when it fails
  local out
  out=$("$@" 2>&1) || { printf '%s\n' "$out" >&2; return 1; }
}

one_at_a_time() {   # nightly-refresh.sh runs inside the containers that this replaces
  exec 9>> ./.server-lock
  # pgrep finds a nightly that a version of the script without the lock has started
  if ! flock -n 9 || pgrep -f 'bash [^ ]*nightly-refresh\.sh' > /dev/null; then
    stop "The nightly refresh or another update is running. The nightly can take more than an hour;" \
         "it is over when \`grep ===== refresh.log | tail -1\` says done."
  fi
}

minutes_to_nightly() {   # to 07:10 or 19:10 UTC (README, "Nightly refresh")
  local now
  now=$(date -u +'%H %M')
  echo $(( (430 + 720 - (10#${now% *} * 60 + 10#${now#* }) % 720) % 720 ))
}

get_code() {
  local repo before
  before=$(sha256sum update.sh)
  for repo in .. ../../exodossier; do
    git -C "$repo" pull -q --ff-only || stop "git could not update $repo (see above). $unchanged"
    git -C "$repo" log -1 --format='   now at %h, %s'
  done
  # bash goes on with the script it started
  [ "$before" = "$(sha256sum update.sh)" ] || LOGGED=yes exec bash ./update.sh
}

runs()    { docker inspect -f '{{.Image}}' "orbital-$1"; }   # the id of the image of a container
# What is in an image. Its id does not tell: a build that finds nothing new gives it another one.
made_of() { docker image inspect -f '{{.RootFS.Layers}} {{json .Config}}' "orbital/$1"; }

# Docker forgets an image when a build takes its name away, even one that a container runs. So it
# gets a second name before the build.
keep_what_runs() {
  local app
  for app in $APPS; do
    docker tag "$(runs "$app")" "orbital/$app:running" || return 1
  done
}

same() {   # both apps are the same under the two TAGs
  local app
  for app in $APPS; do
    [ "$(made_of "$app:$1")" = "$(made_of "$app:$2")" ] || return 1
  done
}

# What runs becomes :before, of both apps, so that going back never mixes the versions of two days.
name_the_way_back() {
  local app
  for app in $APPS; do
    docker tag "orbital/$app:running" "orbital/$app:before" || return 1
  done
}

answers() {   # the app in that CONTAINER serves, and reads its database
  local port=8600
  [[ $1 != *exo-api* ]] || port=8700
  docker exec "$1" python -c "
import urllib.request as u
for path in ('/api/health', '/api/stats'):
    u.urlopen('http://127.0.0.1:$port' + path, timeout=10).read()" > /dev/null 2>&1
}

is_down() {   # that CONTAINER has stopped, or Docker had to start it again three times by now
  local state
  state=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$1")
  [ "${state% *}" = exited ] || [ "${state#* }" -ge 3 ]
}

wait_for() {   # the app in that CONTAINER, for three minutes at most
  local until=$(( SECONDS + 180 ))
  until answers "$1"; do
    if [ "$SECONDS" -ge "$until" ] || is_down "$1"; then
      echo "!! $1 does not answer. The end of its log:" >&2
      docker logs --tail 25 "$1" >&2
      return 1
    fi
    sleep 2
  done
}

try_out() {   # the new APP beside the one that serves; no visitor gets to it
  local trial="orbital-$1-trial" ok=
  docker rm -f "$trial" > /dev/null 2>&1
  # shellcheck disable=SC2086
  quietly $DC run -d --no-deps --name "$trial" "$1" && wait_for "$trial" && ok=yes
  docker rm -f "$trial" > /dev/null 2>&1
  [ -n "$ok" ]
}

replace_containers() {
  local app
  $DC up -d --no-build || return 1
  for app in $APPS; do
    wait_for "orbital-$app" || return 1
  done
}

go_back() {
  local app
  for app in $APPS; do
    docker tag "orbital/$app:before" "orbital/$app:latest" || return 1
  done
  replace_containers
}

reload_caddy() {   # it reads its file when it starts, and `up` leaves a running Caddy alone
  local here there out
  here=$(sha256sum < caddy/Caddyfile)
  there=$($DC exec -T caddy sha256sum /etc/caddy/Caddyfile) || return 1
  if [ "${here%% *}" != "${there%% *}" ]; then
    echo "!! Caddy has another file mounted: $DC up -d --no-deps --force-recreate caddy" >&2
    return 1
  fi
  for _ in $(seq 10); do   # a Caddy that `up` has just started needs a moment
    # shellcheck disable=SC2086
    out=$($DC exec -T caddy caddy reload $CADDYFILE 2>&1) && return 0
    sleep 2
  done
  echo "$out" >&2
  return 1
}

look_from_outside() {   # as a visitor does, through Caddy
  local name host
  for name in ORBITAL_DOMAIN EXO_DOMAIN; do
    host=$($DC exec -T caddy printenv "$name") || return 1
    curl -fsS -m 30 --retry 5 --retry-all-errors --retry-delay 3 -o /dev/null \
      "https://$host/api/stats" || return 1
    echo "   https://$host answers"
  done
  host=$($DC exec -T caddy printenv BASE_DOMAIN) || return 1
  quietly python3 ../scripts/check_landing.py "https://$host" || return 1
  echo "   https://$host answers"
}

update() {
  local app left new=
  one_at_a_time
  left=$(minutes_to_nightly)
  [ "$left" -ge "$QUIET_MINUTES" ] ||
    stop "The nightly refresh starts in $left minutes and must not be cut off. Run this when it is over."
  runs oei-api > /dev/null || stop "Docker does not know orbital-oei-api on this machine."
  [ "$(df --output=avail -BG . | tail -1 | tr -dc 0-9)" -ge 5 ] ||
    stop "Less than 5 GB of the disk is free, and a full one takes the database down (df -h)."

  say "1 of 7: the code"
  get_code

  say "2 of 7: building the new version, while the old one serves"
  keep_what_runs ||
    stop "Docker does not know an image that runs any more, because another one was built since. There" \
         "would be no way back from this update. Start what was built, then run this again: $DC up -d"
  # shellcheck disable=SC2086
  $DC build $APPS || give_up "The images could not be built (see above)."
  # shellcheck disable=SC2086
  quietly $DC run --rm --no-deps -T caddy caddy validate $CADDYFILE ||
    give_up "Caddy would not start with the new caddy/Caddyfile (see above)."

  say "3 of 7: the databases"
  for app in $APPS; do
    echo "-- $app"
    $DC run --rm --no-deps -T "$app" python scripts/migrate.py --wait 900 | sed '/^skip /d' ||
      give_up "The database of $app could not be changed (see above)."
  done
  $DC run --rm --no-deps -T oei-api python scripts/apply_metrics.py ||
    give_up "The views of oei-api could not be replaced (see above)."

  say "4 of 7: a trial of the new version, beside the old one"
  for app in $APPS; do
    try_out "$app" || give_up "The new $app does not work (see above)."
    echo "   $app answers"
  done

  say "5 of 7: replacing the containers"
  if ! same latest running; then
    new=yes
    name_the_way_back || give_up "The images that run could not be kept for a way back."
  fi
  if ! replace_containers; then
    [ -n "$new" ] || stop "An app does not answer (its log is above), and it is the version that ran before."
    say "Going back to the version from before"
    go_back || stop "The version from before does not answer either. Its log: $DC logs --tail 50 $APPS"
    stop "The new version did not answer (its log is above). The one from before serves again."
  fi

  say "6 of 7: Caddy, and a look from outside"
  reload_caddy || warn "Caddy goes on with the configuration it had. README: Caddy configuration updates."
  look_from_outside || warn "An address does not answer as it should from outside (see above)."

  say "7 of 7: the figures of the bus pages, a minute or two"
  $DC exec -T oei-api python scripts/build_bus.py ||
    warn "The bus figures follow the old rules until $DC exec -T oei-api python scripts/build_bus.py works."

  docker image prune -f --filter label=com.docker.compose.project=orbital > /dev/null
  [ -z "$problems" ] || stop "Both apps run the new version, and what is marked !! above is left to do."
  say "Done. Both apps run the new version."
  echo "What new data needs a refresh comes with the next nightly, or now: ./nightly-refresh.sh"
  echo "If something is wrong with the new version: ./update.sh --back"
}

back() {
  one_at_a_time
  { made_of oei-api:before && made_of exo-api:before; } > /dev/null 2>&1 ||
    stop "There is no version from before: no update has replaced one yet."
  ! same before latest || stop "Both apps run the version from before already. No older one is kept."
  say "Going back to the version from before the last update"
  go_back || stop "It does not answer (see above)."
  say "Done. Both apps run the version from before."
  echo "The databases stay as they are, which that version can read. The next ./update.sh installs"
  echo "what is on GitHub by then, so put the repair there first."
}

main() {
  case "${1:-}" in
    "") update ;;
    --back) back ;;
    *) sed -n '2,6s/^# \{0,1\}//p' update.sh; exit 2 ;;
  esac
}

if [ -n "${LOGGED:-}" ]; then   # by the script that a pull has just replaced with this one
  main "$@"
  exit
fi
# A build fails when it has no terminal to write to any more. tee goes on without one.
echo "===== update.sh $* $(date -u +%FT%TZ) =====" >> update.log
main "$@" 2>&1 | tee -a update.log
exit "${PIPESTATUS[0]}"
