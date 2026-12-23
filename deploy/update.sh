#!/usr/bin/env bash
# Bring the server to what is on GitHub: both apps, their databases, Caddy's configuration and the
# figures of the bus pages. Safe to run again at any point, also after it stopped halfway.
#
#   ./update.sh          update both apps
#   ./update.sh --back   return both apps to the images they ran before the last update
#
# What can go wrong goes wrong while the old version still serves: first the new images are built, the
# Caddyfile is checked, the databases are changed, and each new app has to answer in a container of
# its own. Then the containers are replaced, which takes the two apps offline for some ten seconds,
# and the landing page for a moment when Caddy needs new settings. If an app does not answer after
# that, both go back to the version from before. Ctrl-C stops it at any point but that one, and it
# can be started again.
# README "Update after a git push" has the same steps by hand. What it says is kept in update.log.
set -uo pipefail
cd "$(dirname "$0")" || exit 1        # deploy/
exec < /dev/null                      # no step below may wait for the keyboard
trap '' HUP INT TERM                  # or stop when the connection is lost. Ctrl-C and kill: below
export GIT_REFLOG_ACTION=update.sh    # what git calls the pulls of this script in its log

DC="docker compose"
APPS="oei-api exo-api"
CADDYFILE="--config /etc/caddy/Caddyfile --adapter caddyfile"
QUIET_MINUTES=30                      # no update starts when a nightly does within this time
problems=                             # set when something is left to do by hand
views=                                # set when the database computes by the rules of the new version
replacing=                            # set when Caddy may have started with the file of the new version

say()  { printf '\n== %s\n' "$*"; }
warn() { printf '!! %s\n' "$*" >&2; problems=yes; }
stop() { printf '\n!! %s\n' "$*" >&2; exit 1; }
unchanged="Both apps still run the version from before."
nightly="The nightly refresh is running, which can take more than an hour. It is over when \
\`grep ===== refresh.log | tail -1\` says done."

# Cut off while it replaces containers, Docker leaves an app without one. It listens to Ctrl-C also
# when it was told not to, but Ctrl-C reaches only what belongs to the terminal.
out_of_reach() {
  trap '' INT TERM
  docker() { setsid --wait docker "$@"; }
}

# Caddy's file, the landing page and the nightly's script are used straight from the folder, so a pull
# changes them. When there is no update after all, the folder returns to the commit it was at. In
# `git pull && deploy/update.sh` the pull comes before this script, and it has to on a server without
# the script. So what was pulled by hand in the last ten minutes counts as a part of the update.
came_from() {   # from git's log, the newest first: 0f99176... HEAD@{1766455200} pull: Fast-forward
  local commit at by now
  now=$(date +%s)
  while read -r commit at by && [[ $by == pull* ]] && (( now - ${at//[!0-9]/} < 600 )); do :; done \
    < <(git -C .. log -g -100 --date=unix --format='%H %gd %gs')
  git -C .. rev-parse "${commit:-HEAD}"
}
code_back() {
  [ "$(git -C .. rev-parse HEAD)" != "$CAME_FROM" ] || return 0
  git -C .. update-index -q --refresh > /dev/null   # a file that was only touched is not in the way
  if ! git -C .. reset -q --keep "$CAME_FROM"; then
    echo "!! The code could not be returned to $CAME_FROM (see above)." >&2
    return
  fi
  echo "   The folder is back at ${CAME_FROM:0:7}, the commit from before."
  [ -e update.sh ] || echo "   That one has no update.sh yet. To bring it again and start it:" \
                           "cd $(cd .. && pwd) && git pull && deploy/update.sh"
}

# The figures of the bus pages are computed by views, and every version brings its own. A version
# from before does not install them by itself: its next nightly would compute by the newer rules.
install_views() {   # of the version that is called :latest
  $DC run --rm --no-deps -T oei-api python scripts/apply_metrics.py
}
views_back() {
  quietly install_views ||
    warn "The bus figures follow the newer rules until this works:" \
         "$DC run --rm --no-deps -T oei-api python scripts/apply_metrics.py"
}

# Every end without an update. The old version serves, which it says, so it looks. And Caddy's file and
# the settings of its container may be of two versions: the code was pulled by hand some time ago, or
# the update had come as far as Caddy. If the file needs a setting that the container lacks, Caddy
# would start again and again with the server, and all three sites would be away. So it gets the
# settings of its file, unless the file itself is wrong.
stop_here() {
  local app silent=
  out_of_reach
  code_back
  start_what_is_missing
  for app in $APPS; do
    wait_for "orbital-$app" 30 || silent+=" $app"
  done
  # shellcheck disable=SC2086
  $DC exec -T caddy caddy validate $CADDYFILE > /dev/null 2>&1 || {
    $DC run --rm --no-deps -T caddy caddy validate $CADDYFILE && $DC up -d --no-deps --no-build caddy
  } > /dev/null 2>&1 ||
    echo "!! Caddy could not start with its new file. Do not restart the server before an update works." >&2
  [ -z "$replacing" ] || reload_caddy ||
    echo "!! Caddy goes on with the configuration of the new version." >&2
  printf '\n!! %s\n' "$*" >&2
  [ -z "$silent" ] || echo "!! No answer from:$silent (see above)." >&2
  exit 1
}

# From the build on, too: what runs gets its name back, so that no later `docker compose up` starts
# what has just failed.
give_up() {
  local app
  out_of_reach
  for app in $APPS; do
    docker rm -f "orbital-$app-trial" > /dev/null 2>&1
    docker tag "orbital/$app:running" "orbital/$app:latest"
  done
  [ -z "$views" ] || views_back
  stop_here "$* $unchanged"
}

quietly() {   # what a command has to say is of interest only when it fails
  local out
  out=$("$@" 2>&1) || { printf '%s\n' "$out" >&2; return 1; }
}

one_at_a_time() {   # nightly-refresh.sh runs inside the containers that this replaces, and locks this too
  exec 9>> ./.server-lock
  if flock -n 9; then
    echo update > ./.server-lock
  elif [ "$(< ./.server-lock)" != nightly ]; then   # it builds from the folder, so that stays as it is
    stop "Another update is running. What it says is in update.log."
  fi
}
nightly_runs() {   # the second is one that a version of the script without the lock has started
  [ "$(< ./.server-lock)" = nightly ] || pgrep -f 'bash [^ ]*nightly-refresh\.sh' > /dev/null
}

minutes_to_nightly() {   # to 07:10 or 19:10 UTC (README, "Nightly refresh")
  local now
  now=$(date -u +'%H %M')
  echo $(( (430 + 720 - (10#${now% *} * 60 + 10#${now#* }) % 720) % 720 ))
}

get_code() {
  local repo before
  before=$(sha256sum update.sh)
  for repo in .. ../../exodossier; do   # git may tidy up in the background, which must not hold the lock
    git -C "$repo" pull -q --ff-only 9>&- ||
      stop_here "git could not update $repo (see above). $unchanged"
    git -C "$repo" log -1 --format='   now at %h, %s'
  done
  # bash goes on with the script it started
  [ "$before" = "$(sha256sum update.sh)" ] || LOGGED=yes exec bash ./update.sh
}

# An `up` that was cut off, by hand or with the machine, leaves containers that never started, one of
# them under a made-up name (83645b42cb89_orbital-oei-api). The next `up` would start that one as it
# is, and nothing here would find it.
clear_what_was_cut_off() {
  local name ours="label=com.docker.compose.project=orbital"
  for name in $(docker ps -a -f "$ours" -f status=created --format '{{.Names}}'); do
    docker rm "$name" > /dev/null
  done
  for name in $(docker ps -a -f "$ours" --format '{{.Names}}'); do
    [[ ! $name =~ ^[0-9a-f]{12}_ ]] || docker rename "$name" "${name#*_}"
  done
}

# Both apps have to run when this says so, and while it builds. One that has stopped starts as it is.
# One without a container, or that does not answer, is a trace of an update that was cut off, as by a
# power cut: it gets the version that ran before that. Before the first update only what was built
# last has a name.
start_what_is_missing() {
  local app
  clear_what_was_cut_off
  for app in $APPS; do
    [ "$(docker inspect -f '{{.State.Running}}' "orbital-$app" 2> /dev/null)" != true ] || continue
    echo "!! $app was not running, and is started." >&2
    docker start "orbital-$app" > /dev/null 2>&1 && wait_for "orbital-$app" 180 && continue
    ! known "orbital/$app:running" || docker tag "orbital/$app:running" "orbital/$app:latest"
    # shellcheck disable=SC2086
    quietly $DC up -d --no-deps --no-build "$app"
  done
}

image_of() { docker inspect -f '{{.Image}}' "orbital-$1" 2> /dev/null; }   # the id of what APP runs
known()    { docker image inspect "$1" > /dev/null 2>&1; }
# What is in an IMAGE. Its id does not tell: a build that finds nothing new gives it another one.
made_of()  {
  docker image inspect -f '{{.RootFS.Layers}} {{json .Config}}' "$1" 2> /dev/null |
    sed 's/"com.docker.compose.version":"[^"]*"//'
}

# The one that `docker commit` makes of a container has a layer more, with what was written since, and
# the container's own environment beside that of its image.
begins_like() {   # IMAGE IMAGE
  local what='{{json .Config.Cmd}} {{join .RootFS.Layers " "}}'
  local env='{{range .Config.Env}}{{println .}}{{end}}'
  [[ "$(docker image inspect -f "$what" "$1") " == "$(docker image inspect -f "$what" "$2") "* ]] &&
    ! grep -qvxFf <(docker image inspect -f "$env" "$1") <(docker image inspect -f "$env" "$2")
}

# Docker forgets an image when a build takes its name away, even one that a container runs. So it
# gets a second name before the build. A build by hand may have been there first. Then the image is
# made again from the container, unless that build found nothing new and made the same one.
keep_what_runs() {
  local app id
  for app in $APPS; do
    if ! id=$(image_of "$app"); then   # it could not be started just now
      known "orbital/$app:running" || docker tag "orbital/$app:latest" "orbital/$app:running" || return 1
    elif known "$id"; then
      docker tag "$id" "orbital/$app:running" || return 1
    else
      quietly docker commit "orbital-$app" "orbital/$app:running" || return 1
      ! begins_like "orbital/$app:running" "orbital/$app:latest" ||
        docker tag "orbital/$app:latest" "orbital/$app:running" || return 1
    fi
  done
}

is_new() { [ "$(made_of "orbital/$1:latest")" != "$(made_of "orbital/$1:running")" ]; }   # APP

runs_before() {   # both apps run what is called :before, and answer
  local app
  for app in $APPS; do
    [ "$(made_of "$(image_of "$app")")" = "$(made_of "orbital/$app:before")" ] || return 1
    answers "orbital-$app" || return 1
  done
}

# What runs becomes :before, of both apps, so that going back never mixes the versions of two days.
# One that does not answer is none to go back to.
name_the_way_back() {
  local app
  for app in $APPS; do
    wait_for "orbital-$app" 20 || ! known "orbital/$app:before" || {
      echo "   So the way back is the version before that one."
      return 0
    }
  done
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

is_down() {   # that CONTAINER has stopped or is gone, or Docker started it again three times by now
  local state
  state=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$1" 2> /dev/null) || return 0
  [ "${state% *}" = exited ] || [ "${state#* }" -ge 3 ]
}

wait_for() {   # the app in that CONTAINER, for so many SECONDS at most
  local said='' until=$(( SECONDS + $2 ))
  until answers "$1"; do
    if [ "$SECONDS" -ge "$until" ] || is_down "$1"; then
      echo "!! $1 does not answer. The end of its log:" >&2
      docker logs --tail 25 "$1" >&2
      return 1
    fi
    [ -n "$said" ] || echo "   waiting for $1, $2 seconds at most"
    said=yes
    sleep 2
  done
}

try_out() {   # the new APP beside the one that serves; no visitor gets to it
  local trial="orbital-$1-trial" ok=
  docker rm -f "$trial" > /dev/null 2>&1
  # shellcheck disable=SC2086
  quietly $DC run -d --no-deps --name "$trial" "$1" && wait_for "$trial" 180 && ok=yes
  docker rm -f "$trial" > /dev/null 2>&1
  [ -n "$ok" ]
}

replace_containers() {
  local app
  clear_what_was_cut_off
  $DC up -d --no-build || return 1
  for app in $APPS; do
    wait_for "orbital-$app" 180 || return 1
  done
  for app in $APPS; do   # and this is what runs from now on
    docker tag "orbital/$app:latest" "orbital/$app:running"
  done
}

go_back() {
  local app
  for app in $APPS; do
    docker tag "orbital/$app:before" "orbital/$app:latest" || return 1
  done
  replace_containers || return 1
  views_back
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
  CAME_FROM=${CAME_FROM:-$(came_from)}
  export CAME_FROM
  git -C .. update-ref -m "update.sh: started" HEAD HEAD   # so that no later run counts that pull too
  for app in $APPS; do
    docker image inspect "orbital/$app" > /dev/null || {
      code_back
      stop "Docker does not know orbital/$app on this machine (see above)."
    }
  done
  ! nightly_runs || stop_here "$nightly"
  left=$(minutes_to_nightly)
  [ "$left" -ge "$QUIET_MINUTES" ] ||
    stop_here "The nightly refresh starts in $left minutes and must not be cut off." \
              "Run this when it is over."
  [ "$(df --output=avail -BG . | tail -1 | tr -dc 0-9)" -ge 5 ] ||
    stop_here "Less than 5 GB of the disk is free, and a full one takes the database down (df -h)."

  trap 'stop_here "Stopped. $unchanged"' INT TERM

  say "1 of 7: the code"
  get_code

  say "2 of 7: building the new version, while the old one serves"
  start_what_is_missing
  keep_what_runs ||
    stop_here "Docker does not know an image that runs any more, because another one was built since." \
              "There would be no way back from this update. Start what was built, then run this again:" \
              "$DC up -d --no-build --force-recreate $APPS"
  trap 'give_up "Stopped."' INT TERM
  # shellcheck disable=SC2086
  $DC build $APPS || give_up "The images could not be built (see above)."
  # shellcheck disable=SC2086
  quietly $DC run --rm --no-deps -T caddy caddy validate $CADDYFILE ||
    give_up "Caddy would not start with the new caddy/Caddyfile (see above)."

  say "3 of 7: the databases"
  for app in $APPS; do
    echo "-- $app"
    $DC run --rm --no-deps -T "$app" python scripts/migrate.py --wait 900 | sed -u '/^skip /d' ||
      give_up "The database of $app could not be changed (see above)."
  done
  views=new
  install_views || give_up "The views of oei-api could not be replaced (see above)."

  say "4 of 7: a trial of the new version, beside the old one"
  for app in $APPS; do
    try_out "$app" || give_up "The new $app does not work (see above)."
    echo "   $app answers"
  done

  say "5 of 7: replacing the containers, which Ctrl-C does not stop"
  out_of_reach
  for app in $APPS; do
    if is_new "$app"; then
      new=yes
    else   # by the id it runs under: another one would be a reason to replace it
      docker tag "orbital/$app:running" "orbital/$app:latest"
    fi
  done
  [ -z "$new" ] || name_the_way_back ||
    give_up "The images that run could not be kept for a way back."
  replacing=yes
  if ! replace_containers; then
    [ -n "$new" ] ||
      stop_here "An app does not answer (its log is above), and it is the version that ran before."
    say "Going back to the version from before"
    go_back || stop_here "The version from before does not answer either. Its log: $DC logs --tail 50 $APPS"
    stop_here "The new version did not answer (its log is above). The one from before serves again."
  fi

  unset -f docker
  trap 'stop "Stopped. Both apps run the new version, and this again does the steps that are left."' INT TERM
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
  ! nightly_runs || stop "$nightly"
  trap 'stop "Stopped. Nothing has changed."' INT TERM
  { known orbital/oei-api:before && known orbital/exo-api:before; } ||
    stop "There is no version from before: no update has replaced one yet."
  ! runs_before || stop "Both apps run the version from before already. No older one is kept."
  say "Going back to the version from before the last update, which Ctrl-C does not stop"
  out_of_reach
  go_back || stop "It does not answer (see above)."
  [ -z "$problems" ] || stop "Both apps run the version from before, and what is marked !! above is left to do."
  say "Done. Both apps run the version from before."
  echo "The databases keep what the update has added, which that version can read. The next ./update.sh"
  echo "installs what is on GitHub by then, so put the repair there first."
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
# A build fails when it has no terminal to write to any more. tee goes on without one, and with -p
# also without the program that was reading along (ssh server update.sh).
echo "===== update.sh $* $(date -u +%FT%TZ) =====" >> update.log
main "$@" 2>&1 | tee -p -a update.log
exit "${PIPESTATUS[0]}"
