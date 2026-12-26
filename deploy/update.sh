#!/usr/bin/env bash
# Bring the server to what is on GitHub: both apps, their databases, Caddy's configuration and the
# figures of the bus pages. Safe to run again at any point, also after it stopped halfway.
#
#   ./update.sh          update both apps
#   ./update.sh --back   return both apps to what ran before the last update that brought something new
#
# What can go wrong goes wrong while the old version still serves: first the new images are built, the
# Caddyfile is checked, the databases are changed, and each new app has to answer in a container of
# its own. Then the containers are replaced, which takes the two apps offline for some ten seconds,
# and the landing page for a moment when Caddy needs new settings. If an app does not answer after
# that, both go back to the version from before. Ctrl-C stops it at any point but that one, and it
# can be started again. What a power cut has left half done, the next run undoes first.
# README "Update after a git push" has the same steps by hand. What it says is kept in update.log.
# shellcheck disable=SC2329  # `trap` calls some of the functions
set -uo pipefail
cd "$(dirname "$0")" || exit 1        # deploy/
exec < /dev/null                      # no step below may wait for the keyboard
trap '' HUP INT TERM                  # or stop when the connection is lost. Ctrl-C and kill: below
export GIT_REFLOG_ACTION=update.sh    # what git calls the pulls of this script in its log

DC="docker compose"
HERE="cd $PWD &&"                     # before a command that it prints: the reader may be elsewhere
APPS="oei-api exo-api"
CADDYFILE="--config /etc/caddy/Caddyfile --adapter caddyfile"
QUIET_MINUTES=30                      # no update starts when a nightly does within this time
problems=                             # set when something is left to do by hand
[ -n "${LOGGED:-}" ] || unset CAME_FROM STAGE   # which one script leaves to the next, and no shell to it
CODE=1 VIEWS=2 CONTAINERS=3           # how far an update can have come, and so what there is to undo
STAGE=${STAGE:-0}                     # how far this one has
unfinished=                           # or it is one before this, that nobody has undone: its note

say()  { printf '\n== %s\n' "$*"; }
warn() { printf '!! %s\n' "$*" >&2; problems=yes; }
stop() {
  [ -e update.sh ] || echo "   The folder has no update.sh now. To bring it again and start it:" \
                           "cd $(cd .. && pwd) && git pull && deploy/update.sh"
  printf '\n!! %s\n' "$*" >&2
  exit 1
}
unchanged="Both apps still run the version from before."
nightly="The nightly refresh is running, which can take more than an hour. It is over when \
\`grep ===== $PWD/refresh.log | tail -1\` says done."

# Cut off while it replaces containers, Docker leaves an app without one, and git leaves files of two
# versions when it writes them. A question that is cut off gets a wrong answer: that nothing runs, say.
# Both listen to Ctrl-C also when they were told not to, but Ctrl-C reaches only what belongs to the
# terminal.
out_of_reach() {
  trap '' INT TERM
  docker() { setsid --wait docker "$@"; }
}
within_reach() {   # Ctrl-C and `kill` do this from now on: a FUNCTION below
  unset -f docker
  # shellcheck disable=SC2064
  trap "$1" INT TERM
}
git() { setsid --wait git "$@"; }
out_of_reach

# Caddy's file, the landing page and the nightly's script are used straight from the folder, so a pull
# changes them. When there is no update after all, the folder returns to the commit it was at. In
# `git pull && deploy/update.sh` the pull comes before this script, and it has to on a server without
# the script. So what was pulled by hand in the last ten minutes counts as a part of the update,
# unless an app has got a container since: then somebody has put it in by hand as well.
#
# Git's log of the folder says where that was, the newest first:
#   0f99176... HEAD@{1766455200} pull: Fast-forward
# An update writes into it too: "from" where, and that it is "over". In a power cut, say, it does not
# get to the second. The next run finds that, unless somebody has put the folder at a commit of their
# own since. An "undo" or a "--back" that was cut off is one to finish: one app may run its version by
# then, and one the other. Once that is "named", :latest means it for both apps. What both run under
# this name later stays: it is that version, or a repair that somebody has put in by hand. It also
# stays when Docker has lost what ran before, because then there is nothing to bring back. An update
# by hand shows after an "over" too, and what that one had left is the way back from it. What git
# writes is on the disk half a minute later, which is too late in a power cut.
note() { git -C .. update-ref -m "update.sh: $*" HEAD HEAD && sync -f .; }
where_from() {
  local commit at by now worked='' lost=''
  now=$(date +%s)
  CAME_FROM=
  while read -r commit at by; do
    at=${at//[!0-9]/}
    [[ $by != pull* ]] || (( now - at >= 600 )) || made_since "$at" || continue
    CAME_FROM=${CAME_FROM:-$commit}
    case "$by" in
      "update.sh: "*"from "*)
        [ "${worked:-${by##* }}" = "${by##* }" ] || return   # that may have been the way back to it
        both_known running || lost=yes
        if [[ $lost || $by == *named* || ( -z $worked && $by == "update.sh: from "* ) ]] &&
             got_to_the_end "$at"; then
          ! nightly_runs || return   # its views have to wait, so all of it does
          [[ $lost || $by == *--back* ]] || name_the_way_back
          views_back
          this_serves
        else
          CAME_FROM=${by##* } STAGE=$CONTAINERS unfinished=$by   # nobody knows how far, so all of it
        fi
        return ;;
      "update.sh: over")
        ! put_in_by_hand "$at" || {
          name_both running before || stop_here "There would be no way back from the last update by hand."
          note over   # by the names alone the next run would take this one for the old version
        }
        return ;;
      update.sh:* | pull*) ;;   # a step of its own, or a pull that is undone with it
      *) worked=${worked:-$commit} ;;
    esac
  done < <(git -C .. log -g -100 --date=unix --format='%H %gd %gs')
  CAME_FROM=${CAME_FROM:-$(git -C .. rev-parse HEAD)}
}
come_to() { [ "$STAGE" -ge "$1" ] || STAGE=$1; }
room() { df --output=avail "-B$1" . | tail -1 | tr -dc 0-9; }   # on the disk, in G or M
code_is_back() { [ "$(git -C .. rev-parse HEAD)" = "$CAME_FROM" ]; }
code_back() {
  ! code_is_back || return 0
  [ "$(room M)" -ge 100 ] || {   # git would leave files of two versions, and refuse to go on from there
    echo "!! The disk is too full to return the code to $CAME_FROM." >&2
    return 1
  }
  git -C .. update-index -q --refresh > /dev/null   # a file that was only touched is not in the way
  if ! git -C .. reset -q --keep "$CAME_FROM"; then
    echo "!! The code could not be returned to $CAME_FROM (see above). This does it, and drops what was" \
         "changed there by hand: cd $(cd .. && pwd) && git reset --hard $CAME_FROM" >&2
    return 1
  fi
  echo "   The folder is back at ${CAME_FROM:0:7}, the commit from before."
}

# The figures of the bus pages are computed by views, and every version brings its own. A version
# from before does not install them by itself: its next nightly would compute by the newer rules.
install_views() {   # of the version that is called :latest
  $DC run --rm --no-deps -T oei-api python scripts/apply_metrics.py
}
views_back() {
  quietly install_views && return 0   # said in full: in a trap a mere `return` repeats what was before it
  warn "The bus figures follow the rules of another version until this works:" \
       "$HERE $DC run --rm --no-deps -T oei-api python scripts/apply_metrics.py"
  return 1
}

# What an update has done. The folder goes first, because the containers get their settings from
# there. What ran gets its name back, so that no later `docker compose up` starts what has just
# failed. It is over when all of that has worked. Until then every next run tries it again.
undo() {
  local app back=yes
  out_of_reach
  code_back || back=
  [ "$STAGE" -ge "$CODE" ] || return 0
  note "undo, from $CAME_FROM"
  for app in $APPS; do
    docker rm -f "orbital-$app-trial" > /dev/null 2>&1
  done
  # `docker system prune -a` leaves an image only the name that its container was made from. Where a
  # build has taken that name, the image itself is gone, and `up` would start the untried new one.
  # And what this run has just put in place is not what ran before.
  both_known running || { [[ $unfinished || $STAGE -lt $CONTAINERS ]] && keep_what_runs; } || {
    echo "!! Docker has lost the version from before, so both apps stay as they are." >&2
    return 1
  }
  name_both running latest || return 1   # or `up` would mix two versions
  note "undo, named, from $CAME_FROM"
  if [ -n "$unfinished" ]; then
    ! nightly_runs || return 1   # inside the containers, so they have to stay as they are
    echo "!! An earlier run was left unfinished. What ran before it comes back." >&2
  fi
  if [ "$STAGE" -ge "$CONTAINERS" ]; then
    clear_what_was_cut_off
    # shellcheck disable=SC2086
    quietly $DC up -d --no-build || back=
  fi
  [ "$STAGE" -lt "$VIEWS" ] || views_back || back=
  [ -n "$back" ] && note over
}

# Every end without an update. The old version serves, which it says, so it looks. And Caddy's file and
# the settings of its container may be of two versions: the code was pulled by hand some time ago, or
# the update had come as far as Caddy. If the file needs a setting that the container lacks, Caddy
# would start again and again with the server, and all three sites would be away. So it gets the
# settings of its file, unless the file itself is wrong.
stop_here() {
  local app patience=30 silent='' more=''
  undo ||
    more=$'\n'"!! Some of what an update has changed is not back yet. Run this again later, to finish that."
  start_what_is_missing
  [ "$STAGE" -lt "$CONTAINERS" ] || patience=180   # they have just started
  for app in $APPS; do
    wait_for "orbital-$app" "$patience" || silent+=" $app"
  done
  # shellcheck disable=SC2086
  $DC exec -T caddy caddy validate $CADDYFILE > /dev/null 2>&1 || {
    $DC run --rm --no-deps -T caddy caddy validate $CADDYFILE && $DC up -d --no-deps --no-build caddy
  } > /dev/null 2>&1 ||
    echo "!! Caddy could not start with its new file. Do not restart the server before an update works." >&2
  [ "$patience" = 30 ] || reload_caddy ||   # it may have started with the file of the new version
    echo "!! Caddy goes on with the configuration of the new version." >&2
  [ -z "$silent" ] || more+=$'\n'"!! No answer from:$silent (see above)."
  stop "$*$more"
}

give_up() { stop_here "$* $unchanged"; }

# What Ctrl-C and `kill` do, by how far it has come. Each is one word for `trap`: when the signal comes
# while bash reads a $( ), a quote in there can make it lose its place, and the script just ends. After
# the first of two $( ) in one command it always does that, or goes on as if nothing had been. So no
# command in here has two.
stopped()         { give_up "Stopped."; }
stopped_at_last() { stop "Stopped. Both apps run the new version. The next run does the steps that are left."; }
stopped_back()    { stop "Stopped. Both apps are as they were."; }

quietly() {   # what a command has to say is of interest only when it fails
  local out
  out=$("$@" 2>&1) || { printf '%s\n' "$out" >&2; return 1; }
}

one_at_a_time() {   # nightly-refresh.sh runs inside the containers that this replaces, and locks this too
  # the script that a pull has brought has it open, and opening it again would let a nightly in
  [ -n "${LOGGED:-}" ] || exec 9>> ./.server-lock
  if flock -n 9; then
    echo update > ./.server-lock
  elif [ "$(< ./.server-lock)" != nightly ]; then   # it builds from the folder, so that stays as it is
    stop "Another update is running. What it says is in $PWD/update.log."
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
  before=$(sha256sum update.sh 2> /dev/null)   # which a folder that has just returned may lack
  # What can take long is the fetch, and it writes none of the files, so Ctrl-C does stop that. And git
  # may tidy up in the background, which must not hold the lock.
  for repo in .. ../../exodossier; do
    { command git -C "$repo" fetch -q && git -C "$repo" merge -q --ff-only '@{upstream}'; } 9>&- ||
      give_up "git could not update $(cd "$repo" && pwd) (see above)."
    git -C "$repo" log -1 --format='   now at %h, %s'
  done
  sync -f .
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

# Both apps have to run when this says so, and while it builds, and so do the database and Caddy. What
# has stopped starts as it is. An app that does not answer then, or has no container, as after an `up`
# by hand that was cut off, gets the version that ran when this last looked. Before the first update
# only what was built last has a name.
start_what_is_missing() {
  local name
  clear_what_was_cut_off
  # shellcheck disable=SC2086
  for name in db $APPS caddy; do
    [ "$(docker inspect -f '{{.State.Running}}' "orbital-$name" 2> /dev/null)" != true ] || continue
    echo "!! $name was not running, and is started." >&2
    case "$name" in db | caddy)
      quietly $DC up -d --no-deps --no-build --no-recreate --wait "$name"
      continue ;;
    esac
    docker start "orbital-$name" > /dev/null 2>&1 && wait_for "orbital-$name" 180 && continue
    ! known "orbital/$name:running" || docker tag "orbital/$name:running" "orbital/$name:latest"
    quietly $DC up -d --no-deps --no-build "$name"
  done
}

image_of() { docker inspect -f '{{.Image}}' "orbital-$1" 2> /dev/null; }   # the id of what APP runs
known()    { docker image inspect "$1" > /dev/null 2>&1; }
both_known() { known "orbital/oei-api:$1" && known "orbital/exo-api:$1"; }   # by this NAME
name_both() {   # what both apps have under this NAME gets that other NAME too
  local app
  for app in $APPS; do
    docker tag "orbital/$app:$1" "orbital/$app:$2" || return 1
  done
}
# What is in an IMAGE. Its id does not tell: a build that finds nothing new gives it another one.
made_of()  {
  docker image inspect -f '{{.RootFS.Layers}} {{json .Config}}' "$1" 2> /dev/null |
    sed 's/"com.docker.compose.version":"[^"]*"//'
}

# An image of what the container of APP runs, under this NAME. Docker pauses the app for that, for
# some seconds on a busy machine, unless it is told not to, in words that it may drop some day.
image_from() {
  docker commit --pause=false "orbital-$1" "$2" 2> /dev/null || docker commit "orbital-$1" "$2"
}

# That one has a layer more, with what was written since, and the container's own environment beside
# that of its image.
begins_like() {   # IMAGE IMAGE
  local what='{{json .Config.Cmd}} {{join .RootFS.Layers " "}}'
  local env='{{range .Config.Env}}{{println .}}{{end}}' this that
  this=$(docker image inspect -f "$what" "$1")
  that=$(docker image inspect -f "$what" "$2")
  [[ "$this " == "$that "* ]] &&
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
      quietly image_from "$app" "orbital/$app:running" || return 1
      ! begins_like "orbital/$app:running" "orbital/$app:latest" ||
        docker tag "orbital/$app:latest" "orbital/$app:running" || return 1
    fi
  done
}

same() {   # two images: the same is in them
  local this
  this=$(made_of "$1")
  [ "$this" = "$(made_of "$2")" ]
}

runs() {   # APP has the image that is called this NAME
  local id again="orbital/$1:again" same=
  id=$(image_of "$1") || return 1
  if known "$id"; then
    same "$id" "orbital/$1:$2"
  else   # a build by hand has taken its name since, and may have made the same one
    image_from "$1" "$again" > /dev/null 2>&1 || return 1
    ! begins_like "$again" "orbital/$1:$2" || same=yes
    docker rmi "$again" > /dev/null
    [ -n "$same" ]
  fi
}
both_run() {   # both apps have the image that is called this NAME, and answer
  local app
  for app in $APPS; do
    runs "$app" "$1" || return 1
    wait_for "orbital-$app" 180 || return 1   # they may have started with the machine just now
  done
}
made_since() {   # TIME: the container of an app
  local app made since
  since=$(date -u -d "@$1" +%FT%TZ)
  for app in $APPS; do
    made=$(docker inspect -f '{{.Created}}' "orbital-$app" 2> /dev/null)
    [[ $made < $since ]] || return 0
  done
  return 1
}
put_in_by_hand() {   # since this TIME: an app runs something else than this script had left there
  local app
  both_known running && made_since "$1" || return 1
  for app in $APPS; do
    ! image_of "$app" > /dev/null || runs "$app" running || return 0
  done
  return 1
}
got_to_the_end() {   # the update of that TIME did, or somebody by hand after it: both run something newer
  local app
  both_known running || made_since "$1" || return 1
  for app in db $APPS; do   # what has stopped may be of that version too
    docker start "orbital-$app" > /dev/null 2>&1
  done
  both_run latest && ! { both_known running && both_run running; }
}

# What runs becomes :before, of both apps, so that going back never mixes the versions of two days.
# One that does not answer is none to go back to.
name_the_way_back() {
  local app from=running to=before
  for app in $APPS; do
    wait_for "orbital-$app" 20 || ! known "orbital/$app:before" || {
      echo "   So the way back is the version before that one."
      from=before to=running
      break
    }
  done
  name_both "$from" "$to"
}

answers() {   # the app in that CONTAINER serves, and reads its database
  local port=8600
  [[ $1 != *exo-api* ]] || port=8700
  docker exec "$1" python -c "
import urllib.request as u
for path in ('/api/health', '/api/stats'):
    u.urlopen('http://127.0.0.1:$port' + path, timeout=10).read()" > /dev/null 2>&1
}

# That CONTAINER has stopped or is gone, or Docker started it again three times since it had been so
# many TIMES. It may have crashed as often some weeks ago, and Docker counts from the day it was made.
is_down() {
  local state
  state=$(docker inspect -f '{{.State.Status}} {{.RestartCount}}' "$1" 2> /dev/null) || return 0
  [ "${state% *}" = exited ] || [ "${state#* }" -ge $(( $2 + 3 )) ]
}

wait_for() {   # the app in that CONTAINER, for so many SECONDS at most
  local said='' until=$(( SECONDS + $2 )) times
  times=$(docker inspect -f '{{.RestartCount}}' "$1" 2> /dev/null)
  until answers "$1"; do
    if [ "$SECONDS" -ge "$until" ] || is_down "$1" "$times"; then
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
}

this_serves() {   # what is called :latest, from now on
  # The note first: cut off between the two names, the next run would bring a mix of two versions back.
  # And none of them changes without it: by the names that run sees that this one got to the end.
  note over || {
    warn "Git could not write into its log that this is over (see above). Run this again, to finish it."
    return 1
  }
  name_both latest running
}

reload_caddy() {   # it reads its file when it starts, and `up` leaves a running Caddy alone
  local here there out
  here=$(sha256sum < caddy/Caddyfile)
  there=$($DC exec -T caddy sha256sum /etc/caddy/Caddyfile) || return 1
  if [ "${here%% *}" != "${there%% *}" ]; then
    echo "!! Caddy has another file mounted: $HERE $DC up -d --no-deps --force-recreate caddy" >&2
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
  [ -n "${CAME_FROM:-}" ] || where_from   # it is there when this is the script that a pull has brought
  export CAME_FROM STAGE
  for app in $APPS; do
    docker image inspect "orbital/$app" > /dev/null || {
      [ -n "$unfinished" ] || code_back   # or it goes with the apps, once Docker is there
      stop "Docker does not know orbital/$app on this machine (see above)."
    }
  done
  ! nightly_runs || stop_here "$nightly"
  left=$(minutes_to_nightly)
  [ "$left" -ge "$QUIET_MINUTES" ] ||
    stop_here "The nightly refresh starts in $left minutes and must not be cut off." \
              "Run this when it is over."
  [ "$(room G)" -ge 5 ] ||
    stop_here "Less than 5 GB of the disk is free, and a full one takes the database down (df -h)."

  if [ -n "$unfinished" ]; then
    undo
    code_is_back || stop "The folder may have files of two versions, so nothing is built from it."
    unfinished=
  fi
  problems=   # it goes on also when more of that did not work: what is new replaces all of it
  within_reach stopped
  start_what_is_missing
  if [ "$STAGE" -lt "$CODE" ] || ! both_known running; then   # or what ran before has its name
    keep_what_runs ||
      stop_here "Docker does not know an image that runs any more, because another one was built since." \
                "There would be no way back from this update. Start what was built, then run this again:" \
                "$HERE $DC up -d --no-build --force-recreate $APPS"
  fi

  say "1 of 7: the code"
  come_to "$CODE"
  note "from $CAME_FROM"
  get_code

  say "2 of 7: building the new version, while the old one serves"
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
  come_to "$VIEWS"
  install_views || give_up "The views of oei-api could not be replaced (see above)."

  say "4 of 7: a trial of the new version, beside the old one"
  for app in $APPS; do
    try_out "$app" || give_up "The new $app does not work (see above)."
    echo "   $app answers"
  done

  say "5 of 7: replacing the containers, which Ctrl-C does not stop"
  out_of_reach
  for app in $APPS; do
    if same "orbital/$app:latest" "orbital/$app:running"; then
      # by the id it runs under: another one would be a reason to replace it
      docker tag "orbital/$app:running" "orbital/$app:latest"
    else
      new=yes
    fi
  done
  [ -z "$new" ] || name_the_way_back ||
    give_up "The images that run could not be kept for a way back."
  come_to "$CONTAINERS"
  if ! replace_containers; then
    [ -n "$new" ] ||
      stop_here "An app did not answer (its log is above), and it is the version that ran before."
    say "Going back to the version from before"
    stop_here "The new version did not answer (its log is above). The one from before is back."
  fi
  this_serves

  within_reach stopped_at_last
  say "6 of 7: Caddy, and a look from outside"
  reload_caddy || warn "Caddy goes on with the configuration it had. README: Caddy configuration updates."
  look_from_outside || warn "An address does not answer as it should from outside (see above)."

  say "7 of 7: the figures of the bus pages, a minute or two"
  $DC exec -T oei-api python scripts/build_bus.py ||
    warn "The bus figures follow the old rules until this works:" \
         "$HERE $DC exec -T oei-api python scripts/build_bus.py"

  docker image prune -f --filter label=com.docker.compose.project=orbital > /dev/null
  [ -z "$problems" ] || stop "Both apps run the new version, and what is marked !! above is left to do."
  say "Done. Both apps run the new version."
  echo "What new data needs a refresh comes with the next nightly, or now: $PWD/nightly-refresh.sh"
  echo "If something is wrong with the new version: $PWD/update.sh --back"
}

back() {
  one_at_a_time
  within_reach stopped_back   # until it goes back, which begins a second or two later
  where_from
  problems=''   # its views may not work, but others replace them
  # What a `git pull` right before this has brought does not run yet, and is not wanted now.
  code_back || problems=yes
  if nightly_runs; then
    out_of_reach
    [[ $unfinished == *--back* ]] || stop_here "$nightly"
    clear_what_was_cut_off   # the next --back finishes this one; an app that is away comes back now
    # shellcheck disable=SC2086
    quietly $DC up -d --no-build --no-recreate
    stop "$nightly"
  fi
  [[ -z $unfinished || $unfinished == *--back* ]] ||
    stop_here "Both apps run what they ran before that update."
  both_known before ||
    stop_here "There is no version from before: no update has replaced one yet, or Docker has lost it."
  [ -n "$unfinished" ] || ! both_run before ||
    stop_here "Both apps run the version from before already. No older one is kept."
  say "Going back to the version from before the last update, which Ctrl-C does not stop"
  out_of_reach
  [ -n "$unfinished" ] || keep_what_runs   # or one before this did, and was cut off
  unfinished=''
  CAME_FROM=$(git -C .. rev-parse HEAD)   # so the folder stays where it is
  come_to "$CONTAINERS"
  note "--back, from $CAME_FROM"
  name_both before latest ||
    stop_here "The version from before could not be brought back (see above). The newer one stays."
  note "--back, named, from $CAME_FROM"
  replace_containers ||   # it lacks what the update has dropped, say
    stop_here "The version from before does not answer any more (its log is above)." \
              "The newer one is back."
  views_back
  this_serves
  [ -z "$problems" ] || stop "Both apps run the version from before, and what is marked !! above is left to do."
  say "Done. Both apps run the version from before."
  echo "The databases keep what the update has added, which that version can read. The next update.sh"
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
