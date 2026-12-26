"""deploy/update.sh, run for real with stand-ins for docker, git and the other programs it asks.

It is what brings both sites to a new version, so what matters is which version serves after it, in
particular after each step that can fail."""

import fcntl
import os
import re
import shutil
import signal
import subprocess
import time
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[1]
APPS = ("oei-api", "exo-api")
CONTAINERS = ["caddy", "db", "exo-api", "oei-api"]

# Every stand-in writes down its call, and those that contain $BREAK fail, or with $ONCE the first of
# them. At one that contains $CTRL_C somebody presses it, which reaches all that has the terminal: the
# script, and a stand-in that belongs to it: "that was cut off". Docker and git stop at that also when
# they were told not to. SIGNAL=TERM is `kill` instead, and SIGNAL=KILL a power cut: nothing goes on,
# that call included.
CALLED = """#!/bin/bash
echo "${0##*/} $*" >> "$STATE/calls"
if [ -n "$BREAK" ] && [[ "${0##*/} $*" == *"$BREAK"* ]] &&
  { [ -z "$ONCE" ] || [ "$(grep -cF -- "$BREAK" "$STATE/calls")" = 1 ]; }; then echo "broken on purpose" >&2; exit 1; fi
if [ -n "$CTRL_C" ] && [[ "${0##*/} $*" == *"$CTRL_C"* ]]; then
  terminal=$(ps -o pgid= -p "$PPID"); mine=$(ps -o pgid= -p $$)
  [[ $mine != "$terminal" ]] || echo "that was cut off" >> "$STATE/calls"
  kill "-${SIGNAL:-INT}" -- "-${terminal// /}"
  [[ $mine != "$terminal" && $SIGNAL != KILL ]] || exit 130
fi
"""
# The images, and what the containers run, are files with the id of an image and what is in it. What
# the containerd store of Docker does is done here too: an image without a name is gone, so that
# nothing can be asked of it by its id, and every build has an id of its own, also when it finds
# nothing new. A container does not answer when its image is in $DEAD, and the one that serves does
# not either when that is in $DEAD_LATER. With $HANGUP the connection is lost at every call.
# `up` replaces a container when its image has another id, as compose did until 5.3. Containers that
# were made and never started are in made/, and it starts one that was meant to take an app's place
# under the name it has. One that has stopped has "exited" behind its image. The settings that `up`
# gives them are those of the commit that the folder is at. With $OWN_SETTINGS a version answers only
# with the settings of its commit, also in a trial if that says "always". Without the database no app
# answers, and no script works. With $SLOW_UP it takes more than a second, as the real one always does.
DOCKER = CALLED + """
[ -z "$HANGUP" ] || kill -HUP "$PPID"
database() { grep -qsv " exited$" "$STATE/runs/db"; }
started() {   # the file of a container is as old as the container
  local made; made=$(stat -c @%.9Y "$1") && sed -i "s/ exited$//" "$1" && touch -d "$made" "$1"
}
image() {   # the file of an image, by its id or its name
  if [[ $1 == sha256:* ]]; then grep -ls -- "^$1 " "$STATE"/images/* | head -1
  else ls "$STATE/images/$(sed 's/^orbital.//; /:/!s/$/:latest/' <<< "$1")" 2> /dev/null; fi | grep . ||
    { echo "No such image: $1" >&2; exit 1; }
}
case "$*" in
  "inspect -f {{.Image}} "*) cat "$STATE/runs/${4#orbital-}" | cut -d" " -f1 ; exit "${PIPESTATUS[0]}" ;;
  "inspect -f {{.Created}} "*) date -u -r "$STATE/runs/${4#orbital-}" +%FT%T.%NZ ;;
  "inspect -f {{.State.Running}} "*)
    grep -q "" "$STATE/runs/${4#orbital-}" || exit 1
    ! grep -q " exited$" "$STATE/runs/${4#orbital-}" && echo true || echo false ;;
  "image inspect "*)
    file=$(image "${!#}") || exit 1
    case "$4" in   # its environment, what is in it without that, or all of it
      *Config.Env*) echo PATH=/bin; grep -o "ENV=.*" "$file"; ! grep -q written-since "$file" || echo DATABASE_URL=x ;;
      *Config.Cmd*) cut -d" " -f2- "$file" | sed "s/ ENV=.*//" ;;
      *) cut -d" " -f2- "$file" ;;
    esac ;;
  "tag "*)
    file=$(image "$2") || exit 1
    [ "$file" -ef "$STATE/images/${3#orbital/}" ] || cp "$file" "$STATE/images/${3#orbital/}" ;;
  "commit "*)   # it pauses the app, unless it is told not to, which it may not know some day
    if [ "$2" != --pause=false ]; then echo "$2" >> "$STATE/paused"
    elif [ -n "$OLD_WORDS" ]; then echo "unknown flag: --pause" >&2; exit 125
    else shift; fi
    [ -z "$FORGOTTEN" ] || { echo "content digest sha256:43a8: not found" >&2; exit 1; }
    echo "sha256:$RANDOM $(cut -d" " -f2- "$STATE/runs/${2#orbital-}") written-since" \
      > "$STATE/images/${3#orbital/}"; echo "Docker says: sha256:43a8" ;;
  "rmi orbital/"*) rm "$STATE/images/${2#orbital/}"; echo "Docker says: Untagged: $2" ;;
  "start orbital-"*) started "$STATE/runs/${2#orbital-}" ;;
  "ps "*"status=created"*) ls "$STATE/made" ;;
  "ps "*) ls "$STATE/made"; ls "$STATE/runs" | sed '/_/!s/^/orbital-/' ;;
  "rm "[!-]*) rm "$STATE/made/$2" ;;
  "rename "*) mv "$STATE/runs/$2" "$STATE/runs/${3#orbital-}" ;;
  "compose build oei-api exo-api")
    for app in oei-api exo-api; do
      echo "sha256:$RANDOM$RANDOM $(cat "$STATE/next/$app")" > "$STATE/images/$app:latest"
    done ;;
  "compose up "*" caddy" | "compose up "*" db") echo "sha256:0 ${!#}" > "$STATE/runs/${!#}" ;;
  "compose up "*)
    [ -z "$SLOW_UP" ] || command -p sleep 1.1
    [[ $* == *" --no-deps "* ]] || { echo "sha256:0 db" > "$STATE/runs/db"; echo "sha256:0 caddy" > "$STATE/runs/caddy"; }
    [[ $* == *" --no-recreate" ]] || cp "$STATE/commit" "$STATE/settings"
    for app in oei-api exo-api; do
      [[ $* != *" --no-deps "* || $* == *" $app" ]] || continue
      [ ! -e "$STATE/runs/$app" ] || started "$STATE/runs/$app"
      [[ $* != *" --no-recreate" || ! -e "$STATE/runs/$app" ]] || continue
      for made in "$STATE"/made/*orbital-$app; do
        [ ! -e "$made" ] || { rm -f "$STATE/runs/$app"; mv "$made" "$STATE/runs/"; continue 2; }
      done
      [ "$(cut -d" " -f1 "$STATE/images/$app:latest")" = "$(cut -s -d" " -f1 "$STATE/runs/$app")" ] ||
        cp "$STATE/images/$app:latest" "$STATE/runs/$app"
    done ;;
  "compose run -d --no-deps --name orbital-"*) cp "$STATE/images/$7:latest" "$STATE/runs/${6#orbital-}" ;;
  "compose run "*" oei-api python scripts/apply_metrics.py")
    database && cut -d" " -f2 "$STATE/images/oei-api:latest" > "$STATE/views" ;;
  "compose run "*" python scripts/migrate.py "*) database ;;
  "rm -f orbital-"*) rm "$STATE/runs/${3#orbital-}" ;;
  "inspect -f {{.State.Status}} {{.RestartCount}} "*) echo "$STATUS" ;;
  "inspect -f {{.RestartCount}} "*) echo "${RESTARTED:-0}" ;;
  "compose exec -T caddy printenv "*) echo "${6,,}.example" ;;
  "compose exec -T caddy sha256sum "*) sha256sum caddy/Caddyfile ;;
  "exec orbital-"[dc]*) exit 127 ;;   # there is no python in those
  "exec orbital-"*" python -c "*)
    ! grep -q " exited$" "$STATE/runs/${2#orbital-}" || exit 1
    [ "$2" != "$BUSY" ] || [ -e "$STATE/asked" ] || { touch "$STATE/asked"; exit 1; }
    version=$(cut -d" " -f2 "$STATE/runs/${2#orbital-}"); dead=" $DEAD "; settings=commit
    [[ $2 == *-trial ]] || { dead+="$DEAD_LATER "; settings=settings; }
    database && [[ $dead != *" $version "* ]] && {
      [ -z "$OWN_SETTINGS" ] || [[ "$settings $OWN_SETTINGS" == "commit later" ]] ||
        [[ $version == $(cat "$STATE/$settings")-* ]]
    } ;;
esac
"""
# Cut off while it writes files, git leaves some of the old commit and some of the new, and refuses to
# go anywhere from there. Seen in 18 of 60 tries with the real one, and 4,000 files.
GIT = """#!/bin/bash
trap '[[ $* == *" fetch "* ]] || echo half > "$STATE/commit"; exit 130' INT TERM
""" + CALLED + """
[ ! -e /proc/$$/fd/9 ] || [[ $* != *" fetch "* && $* != *" merge "* ]] ||
  echo "git could hold the lock" >> "$STATE/calls"
case "$*" in
  "-C .. rev-parse HEAD") cat "$STATE/commit" ;;
  "-C .. reset -q --keep "*) ! grep half "$STATE/commit" || exit 1; echo "$6" > "$STATE/commit" ;;
  "-C .. merge "*) echo new > "$STATE/commit"
    [ -z "$NEW_SCRIPT" ] || {
      echo 'echo "this is the new script, and the code was at $CAME_FROM"' > update.new
      mv update.new update.sh
    } ;;
esac
"""
STAND_INS = {
    "docker": DOCKER, "git": GIT, "curl": CALLED, "python3": CALLED, "sync": CALLED,
    "sleep": "#!/bin/sh\n",
    "date": """#!/bin/bash
case "$*" in
  "-u +%H %M") echo "${NOW:-12 00}" ;;
  +%s) echo $(( $(/usr/bin/date +%s) + ${LATER:-0} )) ;;
  *) exec /usr/bin/date "$@" ;;
esac
""",
    "df": '#!/bin/sh\necho Avail; [ "$2" = -BM ] && echo " ${ROOM:-40000}M" || echo " ${FREE:-40}G"\n',
    "pgrep": '#!/bin/sh\n[ -n "$NIGHTLY" ]\n',
}


class Server:
    """A box that runs old images of both apps, with newer code on GitHub."""

    def __init__(self, tmp_path):
        self.deploy, self.state, self.bin = (tmp_path / p for p in ("space/deploy", "state", "bin"))
        for folder in (self.deploy / "caddy", tmp_path / "exodossier", self.bin,
                       *(self.state / d for d in ("images", "runs", "made", "next"))):
            folder.mkdir(parents=True)
        shutil.copy(ROOT / "deploy/update.sh", self.deploy)
        (self.deploy / "caddy/Caddyfile").write_text("{}\n")
        for place in ("commit", "settings"):
            (self.state / place).write_text("old\n")
        for name in ("db", "caddy"):
            (self.state / "runs" / name).write_text(f"sha256:0 {name}\n")
        (self.state / "views").write_text("old-oei-api\n")
        for app in APPS:
            (self.state / "images" / f"{app}:latest").write_text(f"sha256:1-{app} old-{app}\n")
            (self.state / "runs" / app).write_text(f"sha256:1-{app} old-{app}\n")
            self.push(app, f"new-{app}")
        for name, text in STAND_INS.items():
            (self.bin / name).write_text(text)
            (self.bin / name).chmod(0o755)

    def push(self, app, image):
        """What the code on GitHub is built to from now on."""
        (self.state / "next" / app).write_text(f"{image}\n")

    def run(self, *args, reader=None, **env):
        self.calls = []
        (self.state / "calls").write_text("")
        command = ["bash", str(self.deploy / "update.sh"), *args]
        if reader:
            command = ["bash", "-c", f'"$@" | {reader}; exit "${{PIPESTATUS[0]}}"', "", *command]
        done = subprocess.run(
            command, capture_output=True, text=True,
            timeout=60, env={"PATH": f"{self.bin}:{os.environ['PATH']}", "STATE": str(self.state),
                             **dict.fromkeys(("BREAK", "CTRL_C", "DEAD", "DEAD_LATER", "FORGOTTEN",
                                              "HANGUP", "NIGHTLY", "NEW_SCRIPT", "OWN_SETTINGS",
                                              "SLOW_UP", "BUSY", "ONCE", "OLD_WORDS"), ""),
                             "STATUS": "exited 0", **env}, start_new_session=True,
            # as a terminal does: tests that run in the background have it ignored
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        self.calls = (self.state / "calls").read_text().splitlines()
        if args != ("--help",):
            # who reads it may be in any folder: `cd ~/apps/space && git pull && deploy/update.sh`,
            # which the guide gives, leaves them in ~/apps/space
            said = done.stdout.replace(f"cd {self.deploy} && docker compose ", "")
            assert not re.findall(
                r"docker compose .*|(?<!\S)[^/\s]\S*(?:refresh\.sh|\.log|update\.sh --back)\b", said)
            assert "Docker says" not in done.stdout + done.stderr
        return done

    def serves(self):
        return [(self.state / "runs" / app).read_text().split()[1] for app in APPS]

    def would_start(self):
        """What `docker compose up` starts from now on."""
        return [(self.state / "images" / f"{app}:latest").read_text().split()[1] for app in APPS]

    def beside_them(self):
        """What the server uses beside the images: the commit of its folder, the one that the
        containers got their settings from, and whose views the database computes the bus figures by."""
        return [(self.state / name).read_text().strip() for name in ("commit", "settings", "views")]

    def up(self, *apps):
        """`docker compose up` by hand."""
        for app in apps:
            shutil.copy(self.state / "images" / f"{app}:latest", self.state / "runs" / app)
        shutil.copy(self.state / "commit", self.state / "settings")

    def called(self, part):
        return [i for i, call in enumerate(self.calls) if part in call]


OLD, NEW = (["old-oei-api", "old-exo-api"], ["new-oei-api", "new-exo-api"])
WITH_OLD, WITH_NEW = ["old", "old", "old-oei-api"], ["new", "new", "new-oei-api"]


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def test_everything_that_can_fail_comes_before_the_containers_are_replaced(server):
    done = server.run()
    assert (done.returncode, done.stderr) == (0, "")
    assert server.serves() == NEW and server.beside_them() == WITH_NEW
    assert not server.called("git could hold the lock")
    # nothing went wrong on the way, or was said by a program that should be quiet
    said = [line for line in done.stdout.splitlines() if not re.match(r"$|== \d of 7: |-- |   ", line)]
    assert said[0] == "== Done. Both apps run the new version."
    assert [line.split(" ")[0] for line in said[1:]] == ["What", "If"]
    # and it can be read again
    log = (server.deploy / "update.log").read_text().split("\n", 1)
    assert log[0].startswith("===== update.sh ") and log[1] == done.stdout
    steps = ["docker tag sha256:1-oei-api orbital/oei-api:running", "update-ref -m update.sh: from old ",
             "git -C .. fetch", "git -C .. merge -q --ff-only @{upstream}",
             "git -C ../../exodossier fetch", "git -C ../../exodossier merge -q --ff-only @{upstream}",
             "compose build", "caddy validate",
             "oei-api python scripts/migrate.py --wait",
             "exo-api python scripts/migrate.py --wait", "scripts/apply_metrics.py",
             "docker exec orbital-oei-api-trial", "docker rm -f orbital-oei-api-trial",
             "docker exec orbital-exo-api-trial", "docker rm -f orbital-exo-api-trial",
             "docker tag orbital/oei-api:running orbital/oei-api:before", "compose up -d",
             "docker exec orbital-exo-api python", "update-ref -m update.sh: over ",
             "docker tag orbital/oei-api:latest orbital/oei-api:running", "caddy reload", "curl",
             "python3 ../scripts/check_landing.py https://base_domain.example", "scripts/build_bus.py"]
    order = [server.called(step)[-1] for step in steps]
    assert order == sorted(order)
    # none of the first ones may go through a container that still runs the old code, but to ask
    # whether that answers
    first = server.calls[:server.called("compose up -d")[0]]
    through = r"compose exec|exec orbital-\S+-api (?!python -c )"
    assert not [c for c in first if re.search(through, c)]


@pytest.mark.parametrize("broken", [
    "git -C .. fetch", "git -C .. merge", "git -C ../../exodossier fetch",
    "git -C ../../exodossier merge", "compose build", "caddy validate",
    "oei-api python scripts/migrate.py", "exo-api python scripts/migrate.py", "apply_metrics.py",
    "compose run -d", "exo-api:before"])
def test_a_step_that_fails_before_that_leaves_the_old_version_alone(server, broken):
    done = server.run(BREAK=broken)
    assert done.returncode == 1
    assert "Both apps still run the version from before." in done.stdout
    assert "broken on purpose" in done.stdout  # what went wrong is there to read
    assert server.serves() == server.would_start() == OLD and not server.called("compose up")
    # Caddy's file, the landing page and the nightly's script are used straight from the folder
    assert server.beside_them() == WITH_OLD
    # and git's two folders are not called ".." and "../../exodossier", as they are from there
    folder = "exodossier" if "exodossier" in broken else "space"
    assert ("git" in broken) == (f"!! git could not update {server.deploy.parents[1]}/{folder} (" in done.stdout)
    # the next run installs it, and knows the way back
    assert server.run().returncode == 0
    assert server.serves() == NEW and server.beside_them() == WITH_NEW
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


@pytest.mark.parametrize("built, back", [
    ("old-exo-api", "old-exo-api"),  # with nothing new, as after a second `up -d --build`
    ("built-by-hand", "old-exo-api written-since"),
    ("old-exo-api ENV=new", "old-exo-api written-since")])  # another line in its environment alone
def test_an_image_that_docker_has_forgotten_is_made_again_first(server, built, back):
    """A build by hand has taken the name of the one that runs."""
    (server.state / "images/exo-api:latest").write_text(f"sha256:2 {built}\n")
    assert server.run().returncode == 0
    assert server.serves() == NEW
    # what is there to go back to is what ran, not what was built and never started
    assert (server.state / "images/exo-api:before").read_text().split(" ", 1)[1] == f"{back}\n"
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


def test_caddy_could_start_again_after_an_update_that_failed(server):
    """Its file is the new one from the pull on, and its container has the old settings."""
    lacks = "compose exec -T caddy caddy validate"
    done = server.run(DEAD="new-exo-api", BREAK=lacks)
    assert done.returncode == 1 and server.serves() == OLD
    assert server.calls[-1] == "docker compose up -d --no-deps --no-build caddy"
    assert "do not restart" not in done.stdout.lower()
    # one that can is left alone
    server.run(DEAD="new-exo-api")
    assert not server.called("compose up")
    # and one that could not with the new settings either is not stopped for them
    done = server.run(BREAK="caddy validate")
    assert not server.called("compose up")
    assert "Do not restart the server before an update works." in done.stdout
    # the first of the two pulls brings its file
    server.run(BREAK="git -C ../../exodossier fetch")
    assert server.called(lacks)


@pytest.mark.parametrize("dead", ["new-exo-api", "new-exo-api old-exo-api"])
def test_nor_does_it_lack_one_that_the_new_version_has_dropped(cloned, dead):
    """By then it has the settings of the new version, and the file goes back."""
    cloned.pull()
    done = cloned.run(DEAD_LATER=dead, BREAK="compose exec -T caddy caddy validate")
    assert done.returncode == 1 and cloned.at() == cloned.november
    returned, settings, reloaded = (cloned.called(part)[-1] for part in (
        "git -C .. reset", "compose up -d --no-deps --no-build caddy", "caddy reload"))
    assert returned < settings < reloaded


def test_the_tool_that_built_an_image_makes_no_difference(server):
    """The label with its version does, when the server has got a newer one since."""
    label = 'x "com.docker.compose.version":"%s"\n'
    for place in ("images/oei-api:latest", "runs/oei-api"):
        (server.state / place).write_text("sha256:1 old-oei-api " + label % "5.3.0")
    server.push("oei-api", "old-oei-api " + (label % "5.7.1").strip())
    server.push("exo-api", "old-exo-api")
    assert server.run().returncode == 0
    assert "There is no version from before" in server.run("--back").stdout


def test_without_a_way_back_nothing_starts(server):
    (server.state / "images/exo-api:latest").write_text("sha256:2 built-by-hand\n")
    done = server.run(FORGOTTEN="yes")
    assert done.returncode == 1 and not server.called("compose build")
    assert server.serves() == OLD
    assert done.stdout.endswith("docker compose up -d --no-build --force-recreate oei-api exo-api\n")


@pytest.mark.parametrize("at", [
    "git -C .. fetch", "git -C .. merge", "git -C ../../exodossier fetch", "compose build", "caddy validate",
    "exo-api python scripts/migrate.py", "scripts/apply_metrics.py",
    "compose run -d --no-deps --name orbital-exo-api-trial", "docker exec orbital-oei-api-trial"])
@pytest.mark.parametrize("signal", ["INT", "TERM"])
def test_ctrl_c_before_the_containers_are_replaced_leaves_everything_as_it_was(server, at, signal):
    done = server.run(CTRL_C=at, SIGNAL=signal)
    assert done.returncode == 1
    assert done.stdout.endswith("\n!! Stopped. Both apps still run the version from before.\n")
    # it waits neither for a slow network nor for a build, but for git to write its files
    assert bool(server.called("that was cut off")) == (" merge" not in at)
    assert server.serves() == server.would_start() == OLD and not server.called("compose up")
    assert server.beside_them() == WITH_OLD
    assert sorted(p.name for p in (server.state / "runs").iterdir()) == CONTAINERS
    assert server.run().returncode == 0
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


@pytest.mark.parametrize("signal", ["INT", "TERM"])
@pytest.mark.parametrize("at", [
    "tag orbital/exo-api:running orbital/exo-api:before", "compose up", "docker exec orbital-oei-api "])
def test_ctrl_c_while_they_are_replaced_waits(server, at, signal):
    """Docker would leave an app without a container."""
    assert server.run(CTRL_C=at, SIGNAL=signal).returncode == 0
    assert server.serves() == NEW and not server.called("that was cut off")
    at = at.replace("exo-api:running", "exo-api:before")
    assert server.run("--back", CTRL_C=at, SIGNAL=signal).returncode == 0
    assert server.serves() == OLD and not server.called("that was cut off")


def test_ctrl_c_while_the_folder_returns_waits_too(server):
    """A second one, by somebody in a hurry."""
    done = server.run(CTRL_C="git -C .. reset", BREAK="compose build")
    assert done.returncode == 1 and server.beside_them() == WITH_OLD


def test_ctrl_c_before_it_goes_back_changes_nothing(server):
    server.run()
    done = server.run("--back", CTRL_C="image inspect")
    assert done.returncode == 1 and done.stdout == "\n!! Stopped. Both apps are as they were.\n"
    assert server.serves() == server.would_start() == NEW


def test_ctrl_c_after_that_leaves_the_new_version(server):
    done = server.run(CTRL_C="build_bus.py")
    assert done.returncode == 1 and server.serves() == NEW
    assert "!! Stopped. Both apps run the new version. The next run does the steps " in done.stdout
    assert "Done." not in done.stdout


def test_what_was_cut_off_in_the_middle_is_put_right(server):
    """The machine went down, or somebody stopped an `up` by hand, while it replaced the containers:
    one app has no container, and the ones that were to come never started."""
    assert server.run(BREAK="compose up").returncode == 1  # which has kept what ran
    (server.state / "runs/exo-api").unlink()
    (server.state / "made/orbital-exo-api").write_text("sha256:7 new-exo-api\n")
    (server.state / "made/83645b42cb89_orbital-oei-api").write_text("sha256:8 new-oei-api\n")
    assert server.run().returncode == 0
    assert server.serves() == NEW and not [*(server.state / "made").iterdir()]
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


def stopped(app):
    app.write_text(app.read_text().rstrip() + " exited\n")


@pytest.mark.parametrize("cut_off, start", [
    (Path.unlink, "docker compose up -d --no-deps --no-build exo-api"),
    (stopped, "docker start orbital-exo-api")], ids=["without a container", "with one that has stopped"])
@pytest.mark.parametrize("env", [
    {"NOW": "07 00"}, {"BREAK": "git -C .. fetch"}, {"BREAK": "compose build"},
    {"DEAD": "new-exo-api"}], ids=lambda env: " ".join(env.values()))
def test_that_goes_for_a_next_one_that_does_not_get_so_far(server, cut_off, start, env):
    """It says that both apps run, so both have to."""
    server.run(BREAK="compose up")
    cut_off(server.state / "runs/exo-api")
    done = server.run(**env)
    assert done.returncode == 1 and server.serves() == server.would_start() == OLD
    assert "exited" not in (server.state / "runs/exo-api").read_text()
    assert done.stdout.count("!! exo-api was not running, and is started.\n") == 1
    # what serves goes on
    assert server.calls[server.called(start)[-1]] == start
    assert len(server.called("compose up")) == ("up" in start)
    # and it is not left to visitors to find out for the ten minutes of a build
    assert not server.called("compose build") or server.called(start) < server.called("compose build")


@pytest.mark.parametrize("went", [Path.unlink, stopped])
@pytest.mark.parametrize("name", ["db", "caddy"])
def test_the_database_and_caddy_have_to_run_too(server, name, went):
    """An update brings them new settings now and then, and may be cut off while it does."""
    container = server.state / "runs" / name
    for env in {"NOW": "07 00"}, {"BREAK": "compose build"}, {}:
        went(container)
        done = server.run(**env)
        assert done.returncode == (1 if env else 0)
        assert done.stdout.count(f"!! {name} was not running, and is started.\n") == 1
        assert container.read_text() == f"sha256:0 {name}\n"
        assert "No answer from" not in done.stdout
        # and as it was: the new settings come with the new version
        assert server.calls[server.called("compose up")[0]].endswith(f" --no-recreate --wait {name}")
    assert server.serves() == NEW


def test_when_nothing_runs_the_database_comes_first(server):
    """No app answers without it, and none is replaced for that."""
    for name in CONTAINERS:
        stopped(server.state / "runs" / name)
    done = server.run(NOW="07 00")
    started = re.findall(r"^!! (\S+) was not running, and is started\.$", done.stdout, re.M)
    assert started == ["db", "oei-api", "exo-api", "caddy"]
    assert "does not answer" not in done.stdout and server.serves() == OLD
    assert not [call for call in server.calls if "compose up" in call and "-api" in call]


def test_one_without_a_container_gets_what_ran_and_not_what_was_to_come(server):
    """The machine went down in the middle, before anything could go back."""
    server.run(BREAK="compose up")
    (server.state / "images/exo-api:latest").write_text("sha256:7 new-exo-api\n")
    (server.state / "runs/exo-api").unlink()
    server.run(NOW="07 00")
    assert server.serves() == server.would_start() == OLD


@pytest.mark.parametrize("env, why", [
    ({"NOW": "07 00", "BREAK": "compose up"}, "broken on purpose"),
    ({"NOW": "07 00", "DEAD_LATER": "old-exo-api"}, "orbital-exo-api does not answer."),
    # where it tries at the beginning and at the end
    ({"BREAK": "compose build", "DEAD_LATER": "old-exo-api"}, "orbital-exo-api does not answer.")])
def test_when_it_cannot_be_started_that_is_there_to_read(server, env, why):
    server.run(BREAK="compose up")
    stopped(server.state / "runs/exo-api")
    if "NOW" in env:
        (server.state / "runs/exo-api").unlink()
    done = server.run(**env)
    assert why in done.stdout
    assert done.stdout.endswith("\n!! No answer from: exo-api (see above).\n")


def test_it_does_not_say_that_an_app_runs_when_docker_starts_it_again_and_again(server):
    """Which is what the update was meant to repair, say."""
    done = server.run(DEAD_LATER="old-exo-api", BREAK="compose build", STATUS="restarting 3")
    assert done.stdout.endswith("Both apps still run the version from before.\n"
                                "!! No answer from: exo-api (see above).\n")
    assert not server.called("compose up")


def test_one_that_crashed_some_weeks_ago_is_given_time(server):
    """Docker goes on counting from there."""
    done = server.run(BUSY="orbital-exo-api", RESTARTED="3", STATUS="running 3", BREAK="compose build")
    assert "   waiting for orbital-exo-api, 30 seconds at most\n" in done.stdout
    assert "does not answer" not in done.stdout and "No answer from" not in done.stdout


@pytest.mark.parametrize("went", [Path.unlink, stopped])
def test_an_app_that_went_away_later_comes_back_as_it_was(server, went):
    """Not in the version from before the last update, beside the other one in the new version."""
    for args, version in ((), NEW), (("--back",), OLD):
        assert server.run(*args).returncode == 0
        went(server.state / "runs/exo-api")
        assert server.run(NOW="07 00").returncode == 1
        assert server.serves() == server.would_start() == version


def test_one_that_was_installed_by_hand_since_does_too(server):
    server.run()
    (server.state / "images/exo-api:latest").write_text("sha256:3 by-hand\n")
    (server.state / "runs/exo-api").write_text("sha256:3 by-hand exited\n")
    server.run(NOW="07 00")
    assert server.serves() == server.would_start() == ["new-oei-api", "by-hand"]


@pytest.mark.parametrize("env", [{"NOW": "07 00"}, {"BREAK": "compose build"}])
def test_but_not_a_version_that_did_not_answer(server, env):
    """The machine went down while an update was on its way back from it."""
    assert server.run(DEAD_LATER="new-exo-api").returncode == 1
    (server.state / "runs/exo-api").write_text("sha256:4 new-exo-api exited\n")
    done = server.run(DEAD_LATER="new-exo-api", **env)
    assert server.serves() == server.would_start() == OLD
    assert "No answer from" not in done.stdout


def test_an_app_without_a_container_before_the_first_update(server):
    """Only what was built last has a name then, and that is what `up` would start."""
    (server.state / "runs/exo-api").unlink()
    done = server.run(NOW="07 00")
    assert "!! exo-api was not running, and is started.\n" in done.stdout
    assert server.serves() == OLD
    # or when nothing can start it: that is no reason not to repair it with the update
    (server.state / "runs/exo-api").unlink()
    done = server.run(BREAK="compose up -d --no-deps --no-build exo-api")
    assert done.returncode == 0 and server.serves() == NEW
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


def test_a_container_with_a_made_up_name_gets_its_own_back(server):
    """Which is what a second `up` by hand leaves after one that was cut off."""
    runs = server.state / "runs"
    (runs / "oei-api").rename(runs / "83645b42cb89_orbital-oei-api")
    assert server.run().returncode == 0
    assert server.serves() == NEW


def test_going_back_can_be_finished_after_it_was_cut_off(server):
    server.run()
    # the names say that the version from before is in place, and it is not
    for app in APPS:
        images = server.state / "images"
        shutil.copy(images / f"{app}:before", images / f"{app}:latest")
    assert server.would_start() == OLD and server.serves() == NEW
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD
    assert "already" in server.run("--back").stdout
    # and one that runs without answering is no reason to leave it at that
    assert server.run("--back", DEAD_LATER="old-exo-api").returncode == 1
    assert server.called("compose up")


@pytest.mark.parametrize("env", [{"DEAD_LATER": "old-exo-api"}, {"OWN_SETTINGS": "always"}],
                         ids=lambda env: " ".join(env))
def test_a_version_from_before_that_does_not_run_any_more(server, env):
    """The update has dropped a column or a setting that it needs, say."""
    server.run()
    done = server.run("--back", STATUS="restarting 3", **env)
    assert done.returncode == 1
    assert "!! The version from before does not answer any more" in done.stdout
    assert server.serves() == server.would_start() == NEW and server.beside_them() == WITH_NEW
    # which goes for one that was installed by hand since as well
    for place in ("images/exo-api:latest", "runs/exo-api"):
        (server.state / place).write_text("sha256:3 new-by-hand\n")
    server.run("--back", STATUS="restarting 3", **env)
    assert server.serves() == server.would_start() == ["new-oei-api", "new-by-hand"]
    done = server.run("--back", STATUS="restarting 3", DEAD_LATER="old-exo-api new-by-hand")
    assert done.stdout.endswith("\n!! No answer from: exo-api (see above).\n")


def test_every_version_gets_its_own_settings(server):
    """They are in docker-compose.yml, and an update may bring another one. A setting that it drops or
    renames is one that the older version needs."""
    done = server.run(DEAD_LATER="new-exo-api", OWN_SETTINGS="always", STATUS="restarting 3")
    assert done.returncode == 1 and "The one from before is back." in done.stdout
    assert server.serves() == OLD and server.beside_them() == WITH_OLD
    # which goes for the container that brings the views back, too
    server.run(DEAD="new-exo-api")
    assert server.called("git -C .. reset")[-1] < server.called("apply_metrics.py")[-1]
    # and for one that the machine has cut off before
    (server.state / "runs/exo-api").unlink()
    server.run(DEAD="new-exo-api", OWN_SETTINGS="always", STATUS="restarting 3")
    assert server.serves() == OLD and server.beside_them() == WITH_OLD


def test_an_app_that_does_not_run_with_new_settings_gets_the_ones_from_before(server):
    """When there is nothing new but them."""
    for app in APPS:
        server.push(app, f"old-{app}")
    for when, why in ("always", "The new oei-api does not work"), ("later", "An app did not answer"):
        done = server.run(OWN_SETTINGS=when, STATUS="restarting 3")
        assert done.returncode == 1 and done.stdout.splitlines()[-1].startswith(f"!! {why} (")
        assert server.serves() == OLD and server.beside_them() == WITH_OLD


@pytest.mark.parametrize("dead", NEW)
def test_a_new_version_that_does_not_answer_is_never_put_in_place(server, dead):
    done = server.run(DEAD=dead)
    assert done.returncode == 1
    assert server.serves() == server.would_start() == OLD and not server.called("compose up")
    app = dead.removeprefix("new-")
    assert f"The new {app} does not work (see above). Both apps still run" in done.stdout
    assert server.called(f"docker logs --tail 25 orbital-{app}-trial")
    # nothing of the trial stays
    assert sorted(p.name for p in (server.state / "runs").iterdir()) == CONTAINERS


@pytest.mark.parametrize("dead", NEW)
def test_one_that_answers_only_in_the_trial_is_taken_back(server, dead):
    # Docker starts it again and again
    done = server.run(DEAD_LATER=dead, STATUS="restarting 3")
    assert done.returncode == 1
    assert server.serves() == OLD and server.beside_them() == WITH_OLD
    assert done.stdout.endswith("(its log is above). The one from before is back.\n")
    assert server.called(f"docker logs --tail 25 orbital-{dead.removeprefix('new-')}")
    # so there is nothing left to go back from
    done = server.run("--back")
    assert done.returncode == 1 and server.serves() == OLD
    assert "Both apps run the version from before already." in done.stdout


def test_a_version_that_does_not_answer_is_none_to_go_back_to(server):
    """One that an update by hand, say, has put in place."""
    server.run()
    for place in ("images/exo-api:latest", "runs/exo-api"):
        (server.state / place).write_text("sha256:5 hangs\n")
    server.push("exo-api", "hangs-too")
    done = server.run(DEAD_LATER="hangs hangs-too")
    assert done.returncode == 1 and "The one from before is back." in done.stdout
    assert "orbital-exo-api does not answer. The end of its log:" in done.stdout
    assert server.serves() == OLD


def test_a_lost_connection_does_not_stop_it_halfway(server):
    assert server.run(HANGUP="yes").returncode == 0
    assert server.serves() == NEW


@pytest.mark.parametrize("dead, serves", [("", NEW), ("new-exo-api", OLD)])
def test_it_does_not_need_anybody_to_read_along(server, dead, serves):
    """`ssh server update.sh` writes into a pipe, which breaks when the connection does."""
    server.run(reader="head -1", DEAD_LATER=dead)
    assert server.serves() == serves
    end = f"{server.deploy}/update.sh --back" if serves == NEW else "The one from before is back."
    assert (server.deploy / "update.log").read_text().rstrip().endswith(end)


def test_going_back_brings_the_older_views_along(server):
    """Which compute the bus figures. The older version does not install its own by itself, and its
    nightly would publish the figures of the newer one under its own number."""
    server.run()
    assert server.run("--back").returncode == 0
    assert (server.state / "views").read_text() == "old-oei-api\n"
    assert server.called("apply_metrics.py") > server.called("compose up")  # the sites come first
    # when that fails the older version serves all the same, and it says what is left to do
    server.run()
    done = server.run("--back", BREAK="apply_metrics.py")
    assert done.returncode == 1 and server.serves() == OLD
    assert "!! The bus figures follow the rules of another version until this works:" in done.stdout
    assert "Done." not in done.stdout


def test_when_neither_version_answers_it_says_so(server):
    done = server.run(DEAD_LATER="new-exo-api old-exo-api")
    assert done.returncode == 1
    assert done.stdout.endswith("The one from before is back.\n!! No answer from: exo-api (see above).\n")
    # it is the one that starts again and again, so all that belongs to it is there
    assert server.would_start() == OLD and server.beside_them() == WITH_OLD


def test_an_app_with_nothing_new_goes_on_without_a_break(server):
    server.run()
    server.push("exo-api", "newer-exo-api")
    before = {app: (server.state / "runs" / app).read_text() for app in APPS}
    server.run()
    assert server.serves() == ["new-oei-api", "newer-exo-api"]
    assert (server.state / "runs/oei-api").read_text() == before["oei-api"]


def test_without_anything_new_there_is_no_version_to_go_back_to(server):
    server.run()
    server.push("exo-api", "newer-exo-api")
    server.run()
    assert server.serves() == ["new-oei-api", "newer-exo-api"]
    # the database is down, say: going back would install the version of two updates ago
    done = server.run(DEAD_LATER="newer-exo-api")
    assert done.returncode == 1
    assert "it is the version that ran before" in done.stdout
    assert server.serves() == ["new-oei-api", "newer-exo-api"]


def test_going_back_returns_both_apps_to_one_moment(server):
    assert "There is no version from before" in server.run("--back").stdout
    server.run()
    server.push("exo-api", "newer-exo-api")
    server.run()
    server.run()  # with nothing new, which must not make the newest version the one from before
    done = server.run("--back")
    assert done.returncode == 0
    assert server.serves() == NEW


def test_a_version_that_nobody_saw_is_not_the_one_to_go_back_to(server):
    server.run()
    server.push("exo-api", "dead-exo-api")
    assert server.run(DEAD="dead-exo-api").returncode == 1
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


@pytest.mark.parametrize("broken", ["caddy reload", "curl", "check_landing.py", "build_bus.py"])
def test_what_is_left_to_do_is_said_and_the_new_version_stays(server, broken):
    done = server.run(BREAK=broken)
    assert done.returncode == 1
    assert server.serves() == NEW
    assert "Both apps run the new version, and what is marked !! above is left to do." in done.stdout
    assert "Done." not in done.stdout


def test_caddy_with_an_old_file_mounted_is_not_reloaded(server):
    docker = server.bin / "docker"
    docker.write_text(docker.read_text().replace("sha256sum caddy/Caddyfile", "echo 'other  -'"))
    done = server.run()
    assert "--force-recreate caddy" in done.stdout and not server.called("caddy reload")


def begun(server):
    return any(server.called(part) for part in (" fetch ", "docker tag", "build", " run ", "up -d"))


def test_it_keeps_clear_of_the_nightly(server):
    def refused(**env):
        done = server.run(**env)
        assert not begun(server) or done.returncode == 0
        return done.returncode == 1
    assert refused(NIGHTLY="yes")
    # it takes ten minutes, and the nightly starts at 07:10 and 19:10
    assert [refused(NOW=now) for now in ("06 40", "06 41", "07 10", "07 11", "18 40", "19 09")] == [
        False, True, True, False, False, True]
    done = server.run("--back", NIGHTLY="yes")
    assert done.returncode == 1 and not begun(server)


def test_it_starts_only_once(server):
    # who had it stays in there, and the last one was a nightly
    (server.deploy / ".server-lock").write_text("nightly\n")
    server.run()
    with open(server.deploy / ".server-lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        for args in (), ("--back",):
            done = server.run(*args)
            assert done.returncode == 1 and not server.calls
            assert "Another update is running." in done.stdout
    assert server.run().returncode == 0


def test_the_nightly_waits_for_the_same_lock():
    nightly = (ROOT / "deploy/nightly-refresh.sh").read_text()
    lock = re.search(r"^exec 9>> (\S+)\nflock -w \d+ 9 ", nightly, re.M)[1]
    assert f" exec 9>> {lock}\n" in (ROOT / "deploy/update.sh").read_text()
    assert nightly.index("flock") < nightly.index("$DC exec")
    assert lock.removeprefix("./") in (ROOT / "deploy/.gitignore").read_text().split()


# The docker of a nightly: its first step takes as long as the test wants.
SLOW = """#!/bin/bash
[[ $* != *" oei-api python scripts/ingest_all.py" ]] || { touch "$STATE/begun"; until [ -e "$STATE/go" ]; do sleep .05; done; }
"""


@pytest.fixture
def at_night(cloned, tmp_path):
    """The real nightly-refresh.sh in the middle of its work, started from the folder."""
    programs = tmp_path / "nightly"
    programs.mkdir()
    (programs / "docker").write_text(SLOW)
    (programs / "docker").chmod(0o755)
    shutil.copy(ROOT / "deploy/nightly-refresh.sh", tmp_path)
    (tmp_path / "nightly-refresh.sh").rename(cloned.deploy / "nightly-refresh.sh")
    running = subprocess.Popen(["bash", cloned.deploy / "nightly-refresh.sh"], env={
        "PATH": f"{programs}:{os.environ['PATH']}", "STATE": str(cloned.state)})
    try:
        for _ in range(200):
            if (cloned.state / "begun").exists():
                break
            time.sleep(.05)
        (cloned.deploy / "nightly-refresh.sh").unlink()  # git would find it in the way of a pull
        yield cloned
    finally:
        (cloned.state / "go").touch()
        assert running.wait(timeout=20) == 0


def test_the_nightly_needs_nothing_of_the_folder(at_night):
    """So a pull by hand is taken back also when the lock says that one runs, as it does from the
    second update on. Caddy's new file would stay beside a container without its settings."""
    at_night.pull()
    done = at_night.run()
    assert done.returncode == 1 and "\n!! The nightly refresh is running, " in done.stdout
    assert at_night.at() == at_night.november and at_night.serves() == OLD
    at_night.pull()
    assert "The nightly refresh is running, " in at_night.run("--back").stdout
    assert at_night.at() == at_night.november and at_night.serves() == OLD


def test_a_nightly_that_waits_does_not_start_when_the_script_changes(cloned):
    """The new script opened the lock again, which lets it go for a moment."""
    cloned.pull()
    script = cloned.github / "space/deploy/update.sh"
    script.write_text(script.read_text() + "# newer\n")
    cloned.commit("{ newer }\n")
    git = cloned.bin / "git"
    git.write_text(git.read_text().replace("exit $code\n", """
[[ $* != "-C .. merge "* ]] || {
  ( flock 9; echo "the nightly begins" >> "$STATE/calls" ) 9>> .server-lock > /dev/null 2>&1 &
  /usr/bin/sleep .3
}
exit $code
"""))
    done = cloned.run()
    assert done.returncode == 0 and done.stdout.count("== 1 of 7") == 2   # the second by the new script
    for _ in range(100):
        if "the nightly begins" in (calls := (cloned.state / "calls").read_text()):
            break
        time.sleep(.05)
    assert calls.index("the nightly begins") > calls.index("build_bus.py")


def test_another_update_does(cloned):
    """It builds from there, and returns it to the right commit itself."""
    (cloned.deploy / ".server-lock").write_text("update\n")
    cloned.pull()
    with open(cloned.deploy / ".server-lock") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        done = cloned.run()
    assert "\n!! Another update is running." in done.stdout
    assert cloned.at() == cloned.new and not cloned.calls


def test_a_full_disk_stops_it(server):
    done = server.run(FREE="4")
    assert done.returncode == 1 and "Less than 5 GB" in done.stdout
    assert not begun(server)


def test_where_docker_does_not_have_the_apps_it_only_says_why(server):
    """On a laptop, say, or for a user who may not speak to Docker."""
    for app in APPS:
        done = server.run(BREAK=f"docker image inspect orbital/{app}")
        assert done.returncode == 1 and server.called("docker ") == server.called("docker image inspect ")
        assert done.stdout.endswith(
            f"broken on purpose\n\n!! Docker does not know orbital/{app} on this machine (see above).\n")


class Cloned(Server):
    """The same box with the real git. Its folder is at a commit that had no update.sh yet."""

    def __init__(self, tmp_path):
        super().__init__(tmp_path)
        self.space, self.github = self.deploy.parent, tmp_path / "github"
        git = shutil.which("git")
        (self.bin / "git").write_text(CALLED + f"""{git} "$@"; code=$?
{git} -C '{self.space}' log -1 --format=%s > "$STATE/commit"; exit $code
""")
        script = (self.deploy / "update.sh").rename(tmp_path / "update.sh")
        shutil.copy(ROOT / "deploy/.gitignore", self.deploy)
        for repo in (self.space, tmp_path / "exodossier"):
            self.git(repo, "init", "-q", "-b", "main")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-q", "--allow-empty", "-m", "old")
            github = self.github / repo.name
            self.git(tmp_path, "clone", "-q", repo, github)
            self.git(repo, "remote", "add", "origin", github)
            self.git(repo, "fetch", "-q")
            self.git(repo, "branch", "-q", "-u", "origin/main")
        shutil.copy(script, self.github / "space/deploy")
        self.november, self.new = self.at(), self.commit("{ new }\n")

    def git(self, repo, *args, **env):
        return subprocess.run(
            ["git", "-C", repo, *args], check=True, capture_output=True, text=True,
            env={**os.environ, "GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_NOSYSTEM": "1",
                 **{f"GIT_{who}_{what}": f"{what.lower()}@localhost"
                    for who in ("AUTHOR", "COMMITTER") for what in ("NAME", "EMAIL")}, **env}).stdout

    def commit(self, caddyfile):
        """Something new on GitHub."""
        space = self.github / "space"
        (space / "deploy/caddy/Caddyfile").write_text(caddyfile)
        self.git(space, "add", ".")
        self.git(space, "commit", "-q", "-m", caddyfile.strip("{} \n"))
        return self.git(space, "rev-parse", "HEAD").strip()

    def pull(self, minutes_ago=0):
        """By hand."""
        self.git(self.space, "pull", "-q", GIT_COMMITTER_DATE=f"@{int(time.time()) - 60 * minutes_ago} +0000")
        (self.state / "commit").write_text(self.git(self.space, "log", "-1", "--format=%s"))

    def days_pass(self):
        """Three. All that has happened here is so much older now."""
        log = self.space / ".git/logs/HEAD"
        log.write_text(re.sub(r"(?<=> )\d+", lambda at: str(int(at[0]) - 3 * 86400), log.read_text()))
        for app in APPS:
            file = self.state / "runs" / app
            os.utime(file, (file.stat().st_mtime - 3 * 86400,) * 2)

    def at(self):
        assert not self.git(self.space, "status", "--short")
        return self.git(self.space, "rev-parse", "HEAD").strip()


@pytest.fixture
def cloned(tmp_path):
    return Cloned(tmp_path)


@pytest.mark.parametrize("env", [
    {"NOW": "07 00"}, {"NIGHTLY": "yes"}, {"FREE": "4"}, {"BREAK": "docker image inspect orbital/oei-api"},
    {"BREAK": "git -C ../../exodossier fetch"}, {"BREAK": "compose build"}, {"DEAD": "new-oei-api"},
    {"CTRL_C": "compose build"}, {"DEAD_LATER": "new-oei-api"},
    {"DEAD_LATER": "new-oei-api old-oei-api"}], ids=lambda env: " ".join(env.values()))
def test_the_first_update_when_there_is_none_after_all(cloned, env):
    """The pull that brought the script came before it. Without the way back Caddy's new file stays
    beside a container that lacks its settings, and all three sites are gone at the next restart."""
    cloned.pull()
    assert cloned.at() == cloned.new
    done = cloned.run(**env)
    assert done.returncode == 1 and cloned.serves() == OLD
    assert cloned.at() == cloned.november
    assert (cloned.deploy / "caddy/Caddyfile").read_text() == "{}\n"
    # which has taken the script away again
    assert not (cloned.deploy / "update.sh").exists()
    assert f"   The folder is back at {cloned.november[:7]}, the commit from before.\n" in done.stdout
    assert ("   The folder has no update.sh now. To bring it again and start it: "
            f"cd {cloned.space} && git pull && deploy/update.sh\n\n!! ") in done.stdout
    cloned.pull()
    assert cloned.run().returncode == 0
    assert cloned.serves() == NEW and cloned.at() == cloned.new


def test_that_goes_for_one_without_a_new_version_too(cloned):
    """When only the landing page is new, say, and the database is down."""
    for app in APPS:
        cloned.push(app, f"old-{app}")
    cloned.pull()
    done = cloned.run(DEAD_LATER="old-exo-api")
    assert done.returncode == 1 and "it is the version that ran before" in done.stdout
    assert cloned.at() == cloned.november
    # and Caddy, which may have read the newer file by then, reads this one
    assert cloned.called("caddy reload")[-1] > cloned.called("git -C .. reset")[-1]


def test_several_pulls_by_hand_are_one_step_back(cloned):
    cloned.pull()
    cloned.commit("{ newer }\n")
    cloned.pull()
    assert cloned.run(NOW="07 00").returncode == 1
    assert cloned.at() == cloned.november


def test_a_pull_that_rebased_is_taken_back_to_the_commit_of_the_server(cloned):
    """`git config pull.rebase true`, with a commit that is only there."""
    cloned.git(cloned.space, "commit", "-q", "--allow-empty", "-m", "Only here")
    own = cloned.at()
    cloned.git(cloned.space, "pull", "-q", "--rebase")
    assert cloned.at() not in (own, cloned.new)
    assert cloned.run(NOW="07 00").returncode == 1
    assert cloned.at() == own


def test_a_file_that_was_only_touched_is_not_in_the_way(cloned):
    cloned.pull()
    later = time.time() + 2
    os.utime(cloned.deploy / "caddy/Caddyfile", (later, later))
    done = cloned.run(NOW="07 00")
    assert "could not be returned" not in done.stdout and cloned.at() == cloned.november
    # one that was changed is
    cloned.pull()
    (cloned.deploy / "caddy/Caddyfile").write_text("{ by hand }\n")
    assert "!! The code could not be returned to" in cloned.run(NOW="07 00").stdout
    assert (cloned.deploy / "caddy/Caddyfile").read_text() == "{ by hand }\n"


def test_without_room_on_the_disk_the_folder_waits(cloned):
    """Git would write some of the older files, find no room for the rest, and refuse to go on from
    there. The next run built what it found and said "Done. Both apps run the new version."."""
    cloned.pull()
    done = cloned.run(BREAK="compose build", ROOM="99")
    assert "\n!! The disk is too full to return the code to " in done.stdout and LATER in done.stdout
    assert cloned.at() == cloned.new and cloned.serves() == OLD
    assert cloned.run(NOW="07 00", ROOM="100").returncode == 1
    assert cloned.at() == cloned.november


def test_nothing_is_built_from_a_folder_that_could_not_go_back(cloned):
    """The power went while git wrote the older files."""
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    (cloned.deploy / "caddy/Caddyfile").write_text("{ ne")
    done = cloned.run()
    assert done.returncode == 1 and not cloned.called("compose build")
    assert done.stdout.endswith("\n!! The folder may have files of two versions, so nothing is built from it.\n")
    # what it says to do about it brings the folder back, and the next run the rest
    command = re.search(r"by hand: (cd .*)$", done.stdout, re.M)[1]
    subprocess.run(["bash", "-c", command], check=True, capture_output=True)
    assert cloned.at() == cloned.november
    cloned.pull()   # for the script
    assert CUT_OFF in cloned.run(NOW="07 00").stdout
    all_is(cloned, OLD, WITH_OLD)
    cloned.pull()
    assert cloned.run().returncode == 0
    all_is(cloned, NEW, WITH_NEW)


def test_what_git_writes_is_on_the_disk_before_the_next_step(cloned):
    """It gets there half a minute later by itself. A power cut before that left empty files, and a
    folder that no git command could use. And no note, so that nothing was undone."""
    cloned.pull()
    assert cloned.run().returncode == 0 and cloned.run("--back").returncode == 0
    cloned.pull()
    assert cloned.run().returncode == 0
    written = cloned.called("git -C .. update-ref") + cloned.called("git -C ../../exodossier log -1")
    assert len(written) == 3 and [cloned.calls[at + 1] for at in written] == ["sync -f ."] * 3


def test_a_pull_that_was_taken_back_is_not_what_to_return_to(cloned):
    """Later, when it is no part of the update any more."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    cloned.pull()
    for later in "0", "900":
        assert cloned.run(NOW="07 00", LATER=later).returncode == 1
        assert cloned.at() == cloned.new


def half_replaced(server):
    """Where an `up` that is cut off leaves them: one app replaced, and the other one removed."""
    server.up("oei-api")
    (server.state / "runs/exo-api").unlink()
    shutil.copy(server.state / "images/exo-api:latest", server.state / "made/orbital-exo-api")


CUT_OFF = "!! An earlier run was left unfinished. What ran before it comes back.\n"
LATER = "\n!! Some of what an update has changed is not back yet. Run this again later, to finish that.\n"


def all_is(server, apps, beside):
    assert server.serves() == server.would_start() == apps and server.beside_them() == beside
    assert sorted(p.name for p in (server.state / "runs").iterdir()) == CONTAINERS
    assert not [*(server.state / "made").iterdir()]


@pytest.mark.parametrize("at", [
    "git -C .. merge", "git -C ../../exodossier fetch", "compose build", "caddy validate",
    "scripts/apply_metrics.py", "docker exec orbital-exo-api-trial",
    "tag orbital/exo-api:running orbital/exo-api:before", "compose up"])
def test_an_update_that_was_cut_off_is_undone_by_the_next_run(cloned, at):
    """The machine went down, say. The next run is refused, and so the last one to change anything."""
    cloned.pull()
    assert cloned.run(CTRL_C=at, SIGNAL="KILL").returncode < 0
    if at == "compose up":
        half_replaced(cloned)
    done = cloned.run(NOW="07 00")
    assert done.returncode == 1 and done.stdout.count(CUT_OFF) == 1
    all_is(cloned, OLD, WITH_OLD)
    assert cloned.at() == cloned.november
    # that was all of it
    cloned.pull()
    assert CUT_OFF not in cloned.run(NOW="07 00").stdout
    cloned.pull()
    assert cloned.run().returncode == 0
    all_is(cloned, NEW, WITH_NEW)


@pytest.mark.parametrize("signal", ["INT", "TERM"])
@pytest.mark.parametrize("at", [
    "git -C .. log", "docker image inspect orbital/oei-api:running", "tag orbital/oei-api:running", "compose up",
    "apply_metrics.py", "git -C .. reset"])
def test_ctrl_c_does_not_cut_that_off(cloned, at, signal):
    """Nor the questions that tell what there is to undo. It would stop with one app of each version, and
    say that all is as before."""
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    done = cloned.run(CTRL_C=at, SIGNAL=signal, NOW="07 00")
    assert cloned.called(at) and done.stdout.count(CUT_OFF) == 1
    assert not cloned.called("that was cut off")
    all_is(cloned, OLD, WITH_OLD)


@pytest.mark.parametrize("args, env, code", [
    ((), {}, 0), ((), {"BREAK": "compose build"}, 1), (("--back",), {}, 1)])
def test_that_goes_for_every_next_run(cloned, args, env, code):
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    done = cloned.run(*args, **env)
    assert done.returncode == code and CUT_OFF in done.stdout
    all_is(cloned, *((OLD, WITH_OLD) if code else (NEW, WITH_NEW)))
    if not code:
        assert cloned.run("--back").returncode == 0
        assert cloned.serves() == OLD


@pytest.mark.parametrize("env", [
    {"NIGHTLY": "yes"}, {"BREAK": "reset -q --keep"}, {"BREAK": "tag orbital/oei-api:running"},
    {"BREAK": "tag orbital/exo-api:running"}, {"BREAK": "docker tag"}, {"BREAK": "compose up"},
    {"BREAK": "apply_metrics.py"}], ids=lambda env: " ".join(env.values()))
def test_it_is_undone_later_when_that_does_not_work(cloned, env):
    """The app without a container gets one all the same, and that is not a repair by hand."""
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    done = cloned.run(**{"NOW": "07 00", "SLOW_UP": "yes", **env})
    assert LATER in done.stdout
    assert cloned.at() == (cloned.new if "reset" in env.get("BREAK", "") else cloned.november)
    # the nightly runs inside the containers, and with one of the names `up` would make a mix
    if "NIGHTLY" in env or "tag" in env.get("BREAK", ""):
        assert cloned.serves()[0] == NEW[0]
    cloned.pull()
    done = cloned.run(NOW="07 00")
    assert CUT_OFF in done.stdout and LATER not in done.stdout
    all_is(cloned, OLD, WITH_OLD)


@pytest.mark.parametrize("app", APPS)
def test_nor_is_what_up_starts_before_both_have_their_names_back(cloned, app):
    """It is a mix of two versions, or the one that failed."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    for name in APPS:
        cloned.push(name, f"newer-{name}")
    done = cloned.run(DEAD="newer-exo-api", BREAK=f"docker tag orbital/{app}:running")
    assert LATER in done.stdout and cloned.serves() == NEW
    cloned.up(*APPS)
    assert cloned.serves() != NEW
    assert CUT_OFF in cloned.run(NOW="07 00").stdout
    all_is(cloned, NEW, WITH_NEW)


@pytest.mark.parametrize("at", [
    "reset -q --keep", "update.sh: undo, from", "tag orbital/oei-api:running",
    "tag orbital/exo-api:running", "update.sh: undo, named", "compose up", "apply_metrics.py",
    "update.sh: over"])
@pytest.mark.parametrize("replaced", APPS)
@pytest.mark.parametrize("minutes_ago", [0, 11])
def test_nor_does_a_second_power_cut_leave_two_versions(cloned, replaced, at, minutes_ago):
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    cloned.up(replaced)
    assert cloned.run(NOW="07 00", CTRL_C=at, SIGNAL="KILL").returncode < 0
    cloned.pull(minutes_ago)
    assert CUT_OFF in cloned.run(NOW="07 00").stdout
    all_is(cloned, OLD, WITH_OLD)


@pytest.mark.parametrize("env", [{"NOW": "07 00"}, {"BREAK": "compose build"}, {}],
                         ids=lambda env: " ".join(env.values()))
def test_nor_does_the_pull_that_brings_the_script_again(cloned, env):
    """A run that is refused by the nightly says how to bring it. That pull counted as somebody's work
    in the folder after ten minutes, and the two versions as what ran before."""
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    assert cloned.run(NIGHTLY="yes").returncode == 1
    assert cloned.serves() == [NEW[0], OLD[1]] and not (cloned.deploy / "update.sh").exists()
    cloned.pull()
    assert CUT_OFF in cloned.run(LATER="6000", **env).stdout
    all_is(cloned, *((OLD, WITH_OLD) if env else (NEW, WITH_NEW)))
    if not env:
        assert cloned.run("--back").returncode == 0 and cloned.serves() == OLD


def test_nor_does_an_image_that_lost_its_name(cloned):
    """`docker system prune -a`, to make room, leaves an image only the name that its container has."""
    cloned.pull()
    cloned.run(CTRL_C="compose build", SIGNAL="KILL")
    for app in APPS:
        (cloned.state / f"images/{app}:running").unlink()
    assert LATER not in cloned.run(NOW="07 00").stdout
    all_is(cloned, OLD, WITH_OLD)
    cloned.pull()
    assert cloned.run().returncode == 0 and cloned.run("--back").returncode == 0
    assert cloned.serves() == OLD


@pytest.mark.parametrize("env", [{"NOW": "07 00"}, {}], ids=["refused", "not refused"])
def test_an_app_whose_image_is_lost_is_left_running(cloned, env):
    """After the build that name belongs to the new image, so the prune takes the old one itself, and
    `docker commit` does not make it again. `up` would have started the new one, before its trial."""
    cloned.pull()
    cloned.run(CTRL_C="docker exec orbital-exo-api-trial", SIGNAL="KILL")
    for app in APPS:
        (cloned.state / f"images/{app}:running").unlink()
    done = cloned.run(BREAK="docker commit", **env)
    assert done.returncode == 1 and LATER in done.stdout
    assert "!! Docker has lost the version from before, so both apps stay as they are.\n" in done.stdout
    assert cloned.serves() == OLD and cloned.at() == cloned.november
    assert not cloned.called("compose build") and "exo-api-trial" not in os.listdir(cloned.state / "runs")
    if not env:   # what it says to do about it
        assert (f"run this again: cd {cloned.deploy} && docker compose up -d --no-build --force-recreate "
                "oei-api exo-api") in done.stdout
        cloned.up(*APPS)
        cloned.pull()
        assert cloned.run().returncode == 0
        all_is(cloned, NEW, WITH_NEW)


@pytest.mark.parametrize("words", ["", "old"], ids=["", "a Docker without those words"])
def test_an_app_is_not_paused_to_look_at_it(cloned, words):
    """Only Orbital had something new, and somebody put that in by hand. The build had made
    ExoDossier's image again under another id, so Docker knows the one that runs no more, and the
    script makes an image of what runs to compare the two. In a rehearsal it was away for 5 seconds."""
    cloned.pull()
    (cloned.state / "next/exo-api").write_text(f"{OLD[1]}\n")
    cloned.run(CTRL_C="docker exec orbital-oei-api-trial", SIGNAL="KILL")
    cloned.days_pass()
    for app in APPS:
        (cloned.state / f"images/{app}:running").unlink()
    cloned.pull()
    cloned.up("oei-api")
    assert cloned.run(NOW="07 00", OLD_WORDS=words).returncode == 1
    assert cloned.called("docker commit --pause=false orbital-exo-api")
    assert (cloned.state / "paused").exists() == bool(words)
    assert cloned.at() == cloned.new and cloned.serves() == [NEW[0], OLD[1]]


def test_what_was_just_put_in_place_is_not_what_ran_before(cloned):
    """Docker does not find the older version's name when the new one has to go. The new one got that
    name, so the app that does not answer stayed, and the undo counted as over."""
    cloned.pull()
    assert cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    cloned.push("exo-api", "newer-exo-api")
    done = cloned.run(DEAD_LATER="newer-exo-api", BREAK="docker image inspect orbital/exo-api:running")
    assert done.returncode == 1 and LATER in done.stdout
    assert "!! Docker has lost the version from before, so both apps stay as they are.\n" in done.stdout
    assert cloned.run(NOW="07 00", DEAD_LATER="newer-exo-api").returncode == 1
    assert cloned.serves() == cloned.would_start() == NEW


def test_before_docker_has_started_nothing_is_undone(cloned):
    """The folder alone went back, without a note. The run after that found both apps at the new
    version, and left them with the settings of the old one."""
    cloned.pull()
    cloned.run(CTRL_C="update.sh: over", SIGNAL="KILL")
    assert "Docker does not know orbital/oei-api" in cloned.run(BREAK="docker ").stdout
    cloned.run(NOW="07 00")
    all_is(cloned, NEW, WITH_NEW)


@pytest.mark.parametrize("dead", [False, True])
@pytest.mark.parametrize("broken", ["compose up", "apply_metrics.py"])
@pytest.mark.parametrize("first", [True, False])   # which brings the script again, and starts that
def test_but_an_update_does_not_wait_for_that(cloned, first, broken, dead):
    """Nothing of the older version may work any more. It is the one to return to all the same."""
    cloned.pull()
    apps, beside, newer, with_newer = OLD, WITH_OLD, NEW, WITH_NEW
    if not first:
        assert cloned.run().returncode == 0
        cloned.commit("{ newer }\n")
        apps, beside, newer, with_newer = NEW, WITH_NEW, [f"newer-{app}" for app in APPS], ["newer"] * 2 + [
            "newer-oei-api"]
        for app, image in zip(APPS, newer, strict=True):
            cloned.push(app, image)
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    done = cloned.run(BREAK=broken, ONCE="yes", DEAD=newer[1] if dead else "")
    assert "broken on purpose" in done.stdout and LATER not in done.stdout
    assert done.stdout.count(CUT_OFF) == 1
    assert done.returncode == (1 if dead else 0)
    all_is(cloned, *((apps, beside) if dead else (newer, with_newer)))
    if broken == "compose up":   # the one that is missing starts before the build, not after it
        assert "!! exo-api was not running, and is started.\n" in done.stdout.partition("== 2 of 7")[0]
    if not dead:
        assert cloned.run("--back").returncode == 0 and cloned.serves() == apps


def test_ctrl_c_reaches_the_build_after_that(cloned):
    cloned.pull()
    assert cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    done = cloned.run(CTRL_C="compose build")
    assert CUT_OFF in done.stdout and "\n!! Stopped. Both apps still run the version " in done.stdout
    assert cloned.called("that was cut off")


@pytest.mark.parametrize("env, by_hand", [
    ({"CTRL_C": "update.sh: over", "SIGNAL": "KILL"}, False), ({"BREAK": "update.sh: over"}, False),
    ({"CTRL_C": "docker exec orbital-oei-api-trial", "SIGNAL": "KILL"}, True)])
@pytest.mark.parametrize("busy", ["", "orbital-exo-api"])   # it has just started with the machine
def test_one_that_got_to_the_end_is_not_undone(cloned, env, by_hand, busy):
    """Also when git could not note that, or when somebody has brought it there since, with the steps
    of the README."""
    cloned.pull()
    done = cloned.run(**env)
    if "BREAK" in env:
        assert done.returncode == 1 and "\n!! Git could not write into its log that this is over" in done.stdout
        assert done.stdout.endswith("\n!! Both apps run the new version, and what is marked !! above is left to do.\n")
    if by_hand:
        (cloned.state / "runs/oei-api-trial").unlink()
        cloned.up(*APPS)
    (cloned.state / "asked").unlink(missing_ok=True)
    for _ in range(2):
        assert "What ran before" not in cloned.run(NOW="07 00", BUSY=busy, STATUS="running 0").stdout
        all_is(cloned, NEW, WITH_NEW)
    assert cloned.at() == cloned.new
    # and the way back is the same
    assert cloned.run("--back").returncode == 0
    assert cloned.serves() == OLD


def test_somebody_who_finished_it_goes_one_version_back(cloned):
    """Not to the one that an earlier update had left as the way back."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    for app in APPS:
        cloned.push(app, f"newer-{app}")
    cloned.run(CTRL_C="docker exec orbital-exo-api-trial", SIGNAL="KILL")
    cloned.up(*APPS)
    assert cloned.run("--back").returncode == 0
    assert cloned.serves() == NEW


def test_the_views_that_a_nightly_keeps_waiting_come_later(cloned):
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.run("--back", CTRL_C="scripts/apply_metrics.py", SIGNAL="KILL")
    assert cloned.run(NIGHTLY="yes").returncode == 1
    assert cloned.serves() == OLD and cloned.beside_them()[2] == NEW[0]
    cloned.run(NOW="07 00")
    assert cloned.beside_them()[2] == OLD[0]


@pytest.mark.parametrize("args", [(), ("--back",)])
def test_what_does_not_work_before_the_next_one_is_not_left_to_do_after_it(cloned, args):
    """The views of the version that serves, say. The next version brings its own."""
    cloned.pull()
    cloned.run(CTRL_C="update.sh: over", SIGNAL="KILL")
    done = cloned.run(*args, BREAK="apply_metrics.py", ONCE="yes")
    assert "\n!! The bus figures follow the rules of another version" in done.stdout
    assert done.returncode == 0 and "left to do" not in done.stdout


def test_nor_is_one_after_which_somebody_has_worked_in_the_folder(cloned):
    cloned.pull()
    cloned.run(CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    cloned.git(cloned.space, "commit", "-q", "--allow-empty", "-m", "Only here")
    own = cloned.at()
    assert CUT_OFF not in cloned.run(NOW="07 00").stdout
    assert cloned.at() == own
    # one that is taken back is none
    cloned.git(cloned.space, "reset", "-q", "--hard", cloned.november)
    shutil.copy(ROOT / "deploy/update.sh", cloned.deploy)
    assert CUT_OFF in cloned.run(NOW="07 00").stdout
    assert cloned.serves() == OLD


BACK = OLD, ["new", "new", "old-oei-api"]


@pytest.mark.parametrize("at, then, end", [
    ("compose up", (), (NEW, WITH_NEW)), ("compose up", ("--back",), BACK),
    ("scripts/apply_metrics.py", (), BACK), ("scripts/apply_metrics.py", ("--back",), BACK)])
def test_going_back_that_was_cut_off_is_undone_or_finished(cloned, at, then, end):
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.run("--back", CTRL_C=at, SIGNAL="KILL")
    if at == "compose up":
        half_replaced(cloned)
    done = cloned.run(*then, NOW="07 00")
    all_is(cloned, *end)
    assert (CUT_OFF in done.stdout) == (end[0] == NEW)
    # and the way forth and back is the same
    assert cloned.run("--back").returncode == (1 if end is BACK else 0)
    all_is(cloned, *BACK)


@pytest.mark.parametrize("between", ["", "a git reset", "an app that needs longer", "a second power cut"])
def test_the_next_one_does_not_bring_the_newer_version_back(cloned, between):
    """It said that both apps ran the version from before already, and then they did not any more."""
    assert cloned.pull() or cloned.run().returncode == 0
    views = {"CTRL_C": "scripts/apply_metrics.py", "SIGNAL": "KILL"}
    assert cloned.run("--back", **views).returncode < 0
    if between == "a git reset":
        cloned.git(cloned.space, "reset", "-q", "--hard", cloned.new)
    if between == "a second power cut":
        assert cloned.run("--back", **views).returncode < 0
    slow = {"BUSY": "orbital-exo-api", "STATUS": "restarting 3"} if "longer" in between else {}
    (cloned.state / "asked").unlink(missing_ok=True)
    cloned.run("--back", **slow)
    all_is(cloned, *BACK)


@pytest.mark.parametrize("by_hand", [False, True])
@pytest.mark.parametrize("args, end", [((), (NEW, WITH_NEW)), (("--back",), BACK)])
def test_nor_is_a_version_put_together_when_it_was_cut_off_between_the_names(cloned, args, end, by_hand):
    """`docker compose up -d` by hand starts one app in the older version then."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.run("--back", CTRL_C="tag orbital/exo-api:before", SIGNAL="KILL")
    assert cloned.would_start() == [OLD[0], NEW[1]]
    if by_hand:
        cloned.up(*APPS)
    cloned.run(*args, NOW="07 00")
    all_is(cloned, *end)


@pytest.mark.parametrize("ctrl_c", ["", "compose up"])
@pytest.mark.parametrize("at", ["tag orbital/exo-api:before", "compose up", "scripts/apply_metrics.py"])
def test_a_nightly_does_not_undo_going_back(cloned, at, ctrl_c):
    """The next --back finishes it. Until then an app that is away comes back, and the folder is where
    it was before the pull. Ctrl-C does not get to the containers there either."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.run("--back", CTRL_C=at, SIGNAL="KILL")
    if at == "compose up":
        half_replaced(cloned)
    cloned.commit("{ newer }\n")
    cloned.pull()
    done = cloned.run("--back", NIGHTLY="yes", CTRL_C=ctrl_c)
    assert done.returncode == 1 and "The nightly refresh is running, " in done.stdout
    assert bool(cloned.called("compose up")) == ("metrics" not in at)
    assert not cloned.called("that was cut off")
    assert cloned.at() == cloned.new and cloned.serves() == (NEW if "tag" in at else OLD)
    cloned.run("--back")
    all_is(cloned, *BACK)


@pytest.mark.parametrize("before, said", [
    (dict(BREAK="compose build"), "There is no version from before"),
    (dict(DEAD_LATER="new-exo-api"), "Both apps run the version from before already.")])
def test_a_way_back_that_there_is_not_leaves_the_folder_as_it_was(cloned, before, said):
    """`git pull && deploy/update.sh --back`, after a first update that failed. Caddy's new file stayed
    beside a container without its settings, and would have taken all three sites away at a restart."""
    cloned.pull()
    assert cloned.run(**before).returncode == 1
    cloned.pull()
    done = cloned.run("--back")
    assert done.returncode == 1 and said in done.stdout and cloned.at() == cloned.november
    all_is(cloned, OLD, WITH_OLD)


def test_going_back_that_can_not_be_finished_is_undone(cloned):
    """`docker system prune -a` came between the power cut and the next try."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.run("--back", CTRL_C="compose up", SIGNAL="KILL")
    half_replaced(cloned)
    for app in APPS:
        (cloned.state / f"images/{app}:before").unlink()
    done = cloned.run("--back")
    assert done.returncode == 1 and "There is no version from before" in done.stdout
    all_is(cloned, NEW, WITH_NEW)


def test_a_pull_right_before_going_back_is_not_wanted(cloned):
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    cloned.pull()
    assert cloned.run("--back").returncode == 0
    assert cloned.at() == cloned.new
    all_is(cloned, *BACK)


def test_when_that_cannot_be_taken_back_it_is_left_to_do(cloned):
    """It said "Done"."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.commit("{ newer }\n")
    cloned.pull()
    (cloned.deploy / "caddy/Caddyfile").write_text("{ by hand }\n")
    done = cloned.run("--back")
    assert cloned.serves() == cloned.would_start() == OLD and "!! The code could not be returned" in done.stdout
    assert done.returncode == 1 and done.stdout.endswith("what is marked !! above is left to do.\n")


def by_hand(cloned, version, *apps, minutes_ago=3):
    """An update of these apps by the steps of the README. Only a pull in this folder is in its log."""
    if cloned.at() != cloned.git(cloned.github / "space", "rev-parse", "HEAD").strip():
        cloned.pull(minutes_ago)
    for app in apps:
        cloned.push(app, f"{version}-{app}")
        (cloned.state / f"images/{app}:latest").write_text(f"sha256:9-{app} {version}-{app}\n")
    cloned.up(*apps)


def undone_in_part(cloned):
    """An update failed, a part of its undo as well, and the version that failed is taken off GitHub."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.push("exo-api", "newer-exo-api")
    cloned.commit("{ newer }\n")
    assert LATER in cloned.run(BREAK="apply_metrics.py").stdout and cloned.serves() == NEW
    cloned.push("exo-api", "new-exo-api")
    cloned.days_pass()


REFUSED = pytest.mark.parametrize("env", [{"NOW": "07 00"}, {"BREAK": "compose build"}, {}],
                                  ids=lambda env: " ".join(env.values()))


@REFUSED
@pytest.mark.parametrize("what, minutes_ago", [
    ("", 9), ("", 11), ("after a git reset", 9), ("built twice", 11), ("exo-api has stopped", 11),
    ("all has stopped", 11)])
def test_a_repair_by_hand_is_not_undone(cloned, what, minutes_ago, env):
    """The next run finished that undo, some days later, and also when it was refused."""
    undone_in_part(cloned)
    if "reset" in what:   # which is what an undo says when the folder cannot return
        cloned.git(cloned.space, "reset", "-q", "--hard", cloned.new)
    repaired = cloned.commit("{ repaired }\n")
    by_hand(cloned, "repaired", *APPS, minutes_ago=minutes_ago)
    if "twice" in what:   # and compose sees that nothing is new, so what runs has no name any more
        for app in APPS:
            (cloned.state / f"images/{app}:latest").write_text(f"sha256:10-{app} repaired-{app}\n")
    for name in CONTAINERS if "all" in what else ["exo-api"] if "stopped" in what else []:
        stopped(cloned.state / "runs" / name)
    done = cloned.run(**env)
    assert CUT_OFF not in done.stdout and done.returncode == (1 if env else 0)
    assert cloned.serves() == cloned.would_start() == ["repaired-oei-api", "repaired-exo-api"]
    assert (cloned.state / "views").read_text() == "repaired-oei-api\n"
    assert cloned.at() == repaired and not [*(cloned.state / "images").glob("*:again")]
    # and the way back is the version before the repair
    assert cloned.run("--back").returncode == 0 and cloned.serves() == NEW


@REFUSED
@pytest.mark.parametrize("repaired", APPS)
def test_nor_is_one_of_a_single_app(cloned, repaired, env):
    """The other one is that from before the update."""
    undone_in_part(cloned)
    by_hand(cloned, "repaired", repaired)
    done = cloned.run(**env)
    assert CUT_OFF not in done.stdout and done.returncode == (1 if env else 0)
    assert cloned.serves() == cloned.would_start() == [
        app.replace(f"new-{repaired}", f"repaired-{repaired}") for app in NEW]
    assert cloned.run("--back").returncode == 0 and cloned.serves() == NEW


@REFUSED
@pytest.mark.parametrize("lost", [("oei-api",), ("exo-api",), APPS], ids=" ".join)
@pytest.mark.parametrize("older", [False, True])   # there was an update before that one
def test_nor_is_one_after_docker_has_lost_the_version_from_before(cloned, older, lost, env):
    """No undo could finish without it. The next run after the repair took the folder back, and said
    that what ran before was back too."""
    assert cloned.pull() or not older or cloned.run().returncode == 0
    for app in APPS:
        cloned.push(app, f"newer-{app}")
    cloned.commit("{ newer }\n")
    cloned.pull()
    cloned.run(CTRL_C="docker exec orbital-exo-api-trial", SIGNAL="KILL")
    for app in lost:
        (cloned.state / f"images/{app}:running").unlink()
    assert LATER in cloned.run(BREAK="docker commit", NOW="07 00").stdout
    cloned.days_pass()
    repaired = cloned.commit("{ repaired }\n")
    by_hand(cloned, "repaired", *APPS)
    done = cloned.run(**env)
    assert CUT_OFF not in done.stdout and done.returncode == (1 if env else 0)
    assert "docker commit" not in done.stdout
    assert cloned.serves() == cloned.would_start() == ["repaired-oei-api", "repaired-exo-api"]
    assert (cloned.state / "views").read_text() == "repaired-oei-api\n" and cloned.at() == repaired
    # the way back is one that both apps ran on the same day, if there is any
    done = cloned.run("--back")
    assert (cloned.serves() == OLD) if older else ("There is no version from before" in done.stdout)


@pytest.mark.parametrize("args, env", [
    ((), {"NOW": "07 00"}), ((), {"BREAK": "compose build"}), (("--back",), {}),
    (("--back",), {"NIGHTLY": "yes"})])
def test_nor_does_an_update_by_hand_lose_its_folder(cloned, args, env):
    """Its pull was some minutes ago, and would count as a part of this one otherwise."""
    by_hand(cloned, "new", *APPS)
    done = cloned.run(*args, **env)
    assert done.returncode == 1 and "The folder is back" not in done.stdout
    assert cloned.serves() == NEW and cloned.at() == cloned.new


def test_so_it_can_come_back_with_its_settings(cloned):
    """When the version from before does not run any more. Both apps were down after that."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.days_pass()
    cloned.commit("{ newer }\n")
    by_hand(cloned, "newer", *APPS)
    done = cloned.run("--back", OWN_SETTINGS="always", STATUS="restarting 3", DEAD_LATER="new-oei-api")
    assert done.returncode == 1 and "The newer one is back." in done.stdout
    assert "No answer" not in done.stdout
    all_is(cloned, ["newer-oei-api", "newer-exo-api"], ["newer", "newer", "newer-oei-api"])


@pytest.mark.parametrize("dead", [{}, {"DEAD_LATER": "newer-exo-api newer-oei-api", "STATUS": "restarting 3"}],
                         ids=["", "dead"])
@pytest.mark.parametrize("between", [None, {"NOW": "07 00"}, {}], ids=["", "refused", "goes through"])
@pytest.mark.parametrize("apps", [("oei-api",), ("exo-api",), APPS], ids=" ".join)
def test_the_way_back_from_it_is_what_ran_before_it(cloned, apps, between, dead):
    """And not what ran before the last update by the script, which can be weeks older."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.days_pass()
    by_hand(cloned, "newer", *apps)
    if between is not None:   # which finds nothing new
        cloned.run(**between, **dead)
        assert cloned.serves() == [f"newer-{app}" if app in apps else f"new-{app}" for app in APPS]
    assert cloned.run("--back", **dead).returncode == 0
    assert cloned.serves() == cloned.would_start() == NEW
    # and with nothing by hand since then there is none that is older
    assert "already" in cloned.run("--back").stdout and cloned.serves() == NEW


@pytest.mark.parametrize("at", [
    "docker image inspect orbital/oei-api:running", "docker image inspect orbital/exo-api:running",
    "docker inspect -f {{.Created}} orbital-oei-api", "docker inspect -f {{.Image}} orbital-oei-api",
    "docker image inspect -f {{.RootFS.Layers}}", "docker image inspect -f {{json .Config.Cmd}}"])
@pytest.mark.parametrize("args, env", [(("--back",), {}), ((), {}), ((), {"NOW": "07 00"})],
                         ids=["--back", "", "refused"])
@pytest.mark.parametrize("signal", ["INT", "TERM"])
def test_ctrl_c_does_not_answer_for_docker(cloned, args, env, at, signal):
    """Cut off in the first second, it had not said that somebody put this version in by hand. And
    `--back` did not stop there, but went on to the version before the one before."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.days_pass()
    by_hand(cloned, "newer", *APPS)
    if "Config.Cmd" in at:   # which it asks when another build has taken the name of what runs
        for app in APPS:
            (cloned.state / f"images/{app}:latest").write_text(f"sha256:10-{app} newer-{app}\n")
    newer = cloned.serves()
    done = cloned.run(*args, CTRL_C=at, SIGNAL=signal, **env)
    assert cloned.called(at)
    if args:   # an update stops only when it knows what there is to undo
        assert done.returncode == 1 and not done.stderr
        # bash says itself that a command was killed, since 5.3 with the command behind it
        said = re.sub(r"\ATerminated( +docker .*)?\n", "", done.stdout)
        assert said == "\n!! Stopped. Both apps are as they were.\n"
    assert cloned.serves() == cloned.would_start() == newer
    assert cloned.run("--back").returncode == 0
    all_is(cloned, NEW, WITH_NEW)


@pytest.mark.parametrize("what", ["", "built again", "cut off"])
def test_a_container_that_is_only_new_is_no_update_by_hand(cloned, what):
    """It got a setting from `.env`, say, or the build found nothing new. The way back is still the
    version before the update."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.days_pass()
    if what == "built again":
        for app in APPS:
            (cloned.state / f"images/{app}:latest").write_text(f"sha256:9-{app} new-{app}\n")
    cloned.up(*APPS)
    if what == "cut off":
        (cloned.state / "runs/exo-api").unlink()
    assert cloned.run(NOW="07 00").returncode == 1
    assert cloned.run("--back").returncode == 0
    all_is(cloned, *BACK)


@pytest.mark.parametrize("env", [{"CTRL_C": f"docker tag {tag}", "SIGNAL": "KILL"} for tag in (
    "orbital/oei-api:running orbital/oei-api:before", "orbital/exo-api:running orbital/exo-api:before",
    "sha256:9-oei-api orbital/oei-api:running", "sha256:9-exo-api orbital/exo-api:running",
    "orbital/oei-api:before orbital/oei-api:latest", "orbital/exo-api:before orbital/exo-api:latest")] + [
    {"BREAK": "orbital/oei-api:running orbital/oei-api:before"},
    {"BREAK": "orbital/exo-api:running orbital/exo-api:before"},
    {"BREAK": "orbital/oei-api:before orbital/oei-api:latest"},
    {"BREAK": "orbital/exo-api:before orbital/exo-api:latest"}], ids=lambda env: " ".join(env.values()))
def test_also_when_the_first_try_did_not_get_there(cloned, env):
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.days_pass()
    by_hand(cloned, "newer", *APPS)
    newer = cloned.serves()
    assert cloned.run("--back", **env).returncode != 0 and cloned.serves() == newer
    if "BREAK" in env:
        assert cloned.would_start() == newer
    assert cloned.run("--back").returncode == 0
    assert cloned.serves() == cloned.would_start() == NEW


def test_nor_does_that_lose_the_newer_version(cloned):
    """Which has to return when the one from before does not run any more."""
    assert cloned.pull() or cloned.run().returncode == 0
    cloned.run("--back", CTRL_C="scripts/apply_metrics.py", SIGNAL="KILL")
    assert cloned.serves() == OLD
    done = cloned.run("--back", STATUS="restarting 3", DEAD_LATER="old-exo-api")
    assert done.returncode == 1 and "The newer one is back." in done.stdout
    all_is(cloned, NEW, WITH_NEW)


def test_a_pull_by_hand_is_taken_back_once(cloned):
    cloned.pull()
    assert cloned.run().returncode == 0
    # both within ten minutes of that pull: the version that serves is the one to return to
    for _ in range(2):
        assert "The folder is back" not in cloned.run(BREAK="compose build").stdout
        assert cloned.at() == cloned.new
    newer = cloned.commit("{ newer }\n")
    done = cloned.run(BREAK="compose build")
    assert f"   The folder is back at {cloned.new[:7]}, the commit from before.\n\n!! " in done.stdout
    assert cloned.at() == cloned.new
    # which goes for the habit too
    cloned.pull()
    assert cloned.at() == newer
    cloned.run(NOW="19 00")
    assert cloned.at() == cloned.new
    assert cloned.run().returncode == 0 and cloned.at() == newer


def test_the_variables_of_somebodys_shell_do_not_matter(cloned):
    cloned.pull()
    shell = {"STAGE": "production", "CAME_FROM": "here"}
    done = cloned.run(NOW="07 00", **shell)
    assert done.returncode == 1 and "integer" not in done.stdout and cloned.at() == cloned.november
    cloned.pull()
    assert cloned.run(**shell).returncode == 0
    all_is(cloned, NEW, WITH_NEW)


@pytest.mark.parametrize("args, env", [
    ((), {"NOW": "07 00"}), (("--back",), {}), (("--back",), {"NIGHTLY": "yes"})])
def test_what_was_pulled_by_hand_before_that_stays(cloned, args, env):
    """A new page of the landing site is live with the pull. An update that is refused later that day
    must not take it away."""
    cloned.pull(minutes_ago=11)
    lacks = "compose exec -T caddy caddy validate"
    done = cloned.run(*args, BREAK=lacks, **env)
    assert done.returncode == 1 and cloned.at() == cloned.new
    # and so Caddy gets the settings for its new file
    assert cloned.calls[-1] == "docker compose up -d --no-deps --no-build caddy"


def test_and_when_the_version_from_before_runs_already(cloned):
    cloned.pull()
    assert cloned.run(DEAD_LATER="new-exo-api").returncode == 1
    cloned.pull(minutes_ago=11)
    done = cloned.run("--back", BREAK="compose exec -T caddy caddy validate")
    assert "already" in done.stdout and cloned.at() == cloned.new
    assert cloned.calls[-1] == "docker compose up -d --no-deps --no-build caddy"


def test_a_pull_that_brings_a_new_script_goes_on_with_that_one(server):
    done = server.run(NEW_SCRIPT="yes")
    # which still knows what to return to when it fails
    said = "\nthis is the new script, and the code was at old\n"
    assert done.returncode == 0 and done.stdout.endswith(said)
    assert not server.called("compose build")
    assert (server.deploy / "update.log").read_text().endswith(said)


def test_no_command_has_two_answers_in_it():
    """Ctrl-C in the first of two `$( )` made bash lose its place. The script ended there, or went on
    as if the question had been answered."""
    script = re.sub(r"\\\n\s*", " ", (ROOT / "deploy/update.sh").read_text())
    assert not [line for line in script.splitlines() if not line.lstrip().startswith("#")
                and len(re.findall(r"\$\((?!\()", line.partition("   # ")[0])) > 1]


def test_it_explains_itself(server):
    done = server.run("--help")
    assert done.returncode == 2 and not server.calls
    assert "./update.sh --back" in done.stdout


def test_the_guide_gives_the_command_and_the_same_steps_by_hand():
    script = (ROOT / "deploy/update.sh").read_text()
    readme = (ROOT / "deploy/README.md").read_text()
    update = readme.split("**Update after a git push**")[1].split("\n### ")[0]
    assert "\n~/apps/space/deploy/update.sh\n" in update
    in_words = " ".join(update.split())
    assert "`~/apps/space/deploy/update.sh --back`" in in_words
    by_hand = {*re.findall(r"scripts/\w+\.py", update)}
    assert by_hand == {*re.findall(r"python (scripts/\w+\.py)", script)}
    assert "`update.sh`" in readme.split("## Files")[1].split("\n---")[0]
    # the two times of the nightly are 430 minutes after midnight and noon
    assert re.search(r"^10 7,19 \* \* \* ", readme, re.M) and "(430 + 720 - " in script
    assert "QUIET_MINUTES=30" in script and "half an hour" in in_words
