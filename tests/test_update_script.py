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

# Every stand-in writes down its call, and the one that contains $BREAK fails. At the one that
# contains $CTRL_C somebody presses it, which reaches every program that has the terminal: the
# script, and a stand-in that belongs to it. Docker stops at that also when it was told not to.
# SIGNAL=TERM is `kill` instead.
CALLED = """#!/bin/bash
echo "${0##*/} $*" >> "$STATE/calls"
if [ -n "$BREAK" ] && [[ "${0##*/} $*" == *"$BREAK"* ]]; then echo "broken on purpose" >&2; exit 1; fi
if [ -n "$CTRL_C" ] && [[ "${0##*/} $*" == *"$CTRL_C"* ]]; then
  terminal=$(ps -o pgid= -p "$PPID"); mine=$(ps -o pgid= -p $$)
  kill "-${SIGNAL:-INT}" -- "-${terminal// /}"
  [ "$mine" != "$terminal" ] || exit 130
fi
"""
# The images, and what the containers run, are files with the id of an image and what is in it. What
# the containerd store of Docker does is done here too: an image without a name is gone, so that
# nothing can be asked of it by its id, and every build has an id of its own, also when it finds
# nothing new. A container does not answer when its image is in $DEAD, and the one that serves does
# not either when that is in $DEAD_LATER. With $HANGUP the connection is lost at every call.
# `up` replaces a container when its image has another id, as compose did until 5.3. Containers that
# were made and never started are in made/, and it starts one that was meant to take an app's place
# under the name it has. One that has stopped has "exited" behind its image.
DOCKER = CALLED + """
[ -z "$HANGUP" ] || kill -HUP "$PPID"
image() {   # the file of an image, by its id or its name
  if [[ $1 == sha256:* ]]; then grep -ls -- "^$1 " "$STATE"/images/* | head -1
  else ls "$STATE/images/$(sed 's/^orbital.//; /:/!s/$/:latest/' <<< "$1")" 2> /dev/null; fi | grep . ||
    { echo "No such image: $1" >&2; exit 1; }
}
case "$*" in
  "inspect -f {{.Image}} "*) cat "$STATE/runs/${4#orbital-}" | cut -d" " -f1 ; exit "${PIPESTATUS[0]}" ;;
  "inspect -f {{.State.Running}} "*)
    grep -q "" "$STATE/runs/${4#orbital-}" || exit 1
    ! grep -q " exited$" "$STATE/runs/${4#orbital-}" && echo true || echo false ;;
  "image inspect "*)
    file=$(image "${!#}") || exit 1
    if [[ $4 == *Config.Env* ]]; then
      echo "MADE_FOR=$(cut -d" " -f2 "$file")"; ! grep -q written-since "$file" || echo "DATABASE_URL=x"
    else cut -d" " -f2- "$file"; fi ;;
  "tag "*)
    file=$(image "$2") || exit 1
    [ "$file" -ef "$STATE/images/${3#orbital/}" ] || cp "$file" "$STATE/images/${3#orbital/}" ;;
  "commit orbital-"*)
    [ -z "$FORGOTTEN" ] || { echo "content digest sha256:43a8: not found" >&2; exit 1; }
    echo "sha256:$RANDOM $(cut -d" " -f2- "$STATE/runs/${2#orbital-}") written-since" \
      > "$STATE/images/${3#orbital/}" ;;
  "start orbital-"*) sed -i "s/ exited$//" "$STATE/runs/${2#orbital-}" ;;
  "ps "*"status=created"*) ls "$STATE/made" ;;
  "ps "*) ls "$STATE/made"; ls "$STATE/runs" | sed '/_/!s/^/orbital-/' ;;
  "rm "[!-]*) rm "$STATE/made/$2" ;;
  "rename "*) mv "$STATE/runs/$2" "$STATE/runs/${3#orbital-}" ;;
  "compose build oei-api exo-api")
    for app in oei-api exo-api; do
      echo "sha256:$RANDOM$RANDOM $(cat "$STATE/next/$app")" > "$STATE/images/$app:latest"
    done ;;
  "compose up "*" caddy") ;;
  "compose up "*)
    for app in oei-api exo-api; do
      [[ $* != *" --no-deps "* || $* == *" $app" ]] || continue
      [ ! -e "$STATE/runs/$app" ] || sed -i "s/ exited$//" "$STATE/runs/$app"
      for made in "$STATE"/made/*orbital-$app; do
        [ ! -e "$made" ] || { rm -f "$STATE/runs/$app"; mv "$made" "$STATE/runs/"; continue 2; }
      done
      [ "$(cut -d" " -f1 "$STATE/images/$app:latest")" = "$(cut -s -d" " -f1 "$STATE/runs/$app")" ] ||
        cp "$STATE/images/$app:latest" "$STATE/runs/$app"
    done ;;
  "compose run -d --no-deps --name orbital-"*) cp "$STATE/images/$7:latest" "$STATE/runs/${6#orbital-}" ;;
  "compose run "*" oei-api python scripts/apply_metrics.py")
    cut -d" " -f2 "$STATE/images/oei-api:latest" > "$STATE/views" ;;
  "rm -f orbital-"*) rm "$STATE/runs/${3#orbital-}" ;;
  "inspect -f {{.State.Status}} {{.RestartCount}} "*) echo "$STATUS" ;;
  "compose exec -T caddy printenv "*) echo "${6,,}.example" ;;
  "compose exec -T caddy sha256sum "*) sha256sum caddy/Caddyfile ;;
  "exec orbital-"*" python -c "*)
    dead=" $DEAD "; [[ $2 == *-trial ]] || dead+="$DEAD_LATER "
    [[ $dead != *" $(cut -d" " -f2 "$STATE/runs/${2#orbital-}") "* ]] ;;
esac
"""
GIT = CALLED + """
[ ! -e /proc/$$/fd/9 ] || [[ $* != *pull* ]] || echo "git could hold the lock" >> "$STATE/calls"
case "$*" in
  "-C .. rev-parse HEAD") cat "$STATE/commit" ;;
  "-C .. reset -q --keep "*) echo "$6" > "$STATE/commit" ;;
  "-C .. pull "*) echo new > "$STATE/commit"
    [ -z "$NEW_SCRIPT" ] || {
      echo 'echo "this is the new script, and the code was at $CAME_FROM"' > update.new
      mv update.new update.sh
    } ;;
esac
"""
STAND_INS = {
    "docker": DOCKER, "git": GIT, "curl": CALLED, "python3": CALLED,
    "sleep": "#!/bin/sh\n",
    "date": '#!/bin/bash\n[ "$*" = "-u +%H %M" ] || exec /usr/bin/date "$@"\necho "${NOW:-12 00}"\n',
    "df": '#!/bin/sh\necho Avail; echo " ${FREE:-40}G"\n',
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
        (self.state / "commit").write_text("old\n")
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
                                              "HANGUP", "NIGHTLY", "NEW_SCRIPT"), ""),
                             "STATUS": "exited 0", **env}, start_new_session=True,
            # as a terminal does: tests that run in the background have it ignored
            preexec_fn=lambda: signal.signal(signal.SIGINT, signal.SIG_DFL))
        self.calls = (self.state / "calls").read_text().splitlines()
        return done

    def serves(self):
        return [(self.state / "runs" / app).read_text().split()[1] for app in APPS]

    def would_start(self):
        """What `docker compose up` starts from now on."""
        return [(self.state / "images" / f"{app}:latest").read_text().split()[1] for app in APPS]

    def folder_and_views(self):
        """What the server uses beside the images: the commit of its folder, and whose views the
        database computes the bus figures by."""
        return [(self.state / name).read_text().strip() for name in ("commit", "views")]

    def called(self, part):
        return [i for i, call in enumerate(self.calls) if part in call]


OLD, NEW = (["old-oei-api", "old-exo-api"], ["new-oei-api", "new-exo-api"])
WITH_OLD, WITH_NEW = ["old", "old-oei-api"], ["new", "new-oei-api"]


@pytest.fixture
def server(tmp_path):
    return Server(tmp_path)


def test_everything_that_can_fail_comes_before_the_containers_are_replaced(server):
    done = server.run()
    assert (done.returncode, done.stderr) == (0, "")
    assert server.serves() == NEW and server.folder_and_views() == WITH_NEW
    assert not server.called("git could hold the lock")
    # nothing went wrong on the way, or was said by a program that should be quiet
    said = [line for line in done.stdout.splitlines() if not re.match(r"$|== \d of 7: |-- |   ", line)]
    assert said[0] == "== Done. Both apps run the new version."
    assert [line.split(" ")[0] for line in said[1:]] == ["What", "If"]
    # and it can be read again
    log = (server.deploy / "update.log").read_text().split("\n", 1)
    assert log[0].startswith("===== update.sh ") and log[1] == done.stdout
    steps = ["git -C .. pull -q --ff-only", "git -C ../../exodossier pull -q --ff-only",
             "docker tag sha256:1-oei-api orbital/oei-api:running", "compose build", "caddy validate",
             "oei-api python scripts/migrate.py --wait",
             "exo-api python scripts/migrate.py --wait", "scripts/apply_metrics.py",
             "docker exec orbital-oei-api-trial", "docker rm -f orbital-oei-api-trial",
             "docker exec orbital-exo-api-trial", "docker rm -f orbital-exo-api-trial",
             "docker tag orbital/oei-api:running orbital/oei-api:before", "compose up -d",
             "docker exec orbital-exo-api python", "caddy reload", "curl",
             "python3 ../scripts/check_landing.py https://base_domain.example", "scripts/build_bus.py"]
    order = [server.called(step)[-1] for step in steps]
    assert order == sorted(order)
    # none of the first ones may go through a container that still runs the old code, but to ask
    # whether that answers
    first = server.calls[:server.called("compose up -d")[0]]
    through = r"compose exec|exec orbital-\S+-api (?!python -c )"
    assert not [c for c in first if re.search(through, c)]


@pytest.mark.parametrize("broken", [
    "git -C .. pull", "git -C ../../exodossier pull", "compose build", "caddy validate",
    "oei-api python scripts/migrate.py", "exo-api python scripts/migrate.py", "apply_metrics.py",
    "compose run -d", "exo-api:before"])
def test_a_step_that_fails_before_that_leaves_the_old_version_alone(server, broken):
    done = server.run(BREAK=broken)
    assert done.returncode == 1
    assert "Both apps still run the version from before." in done.stdout
    assert "broken on purpose" in done.stdout  # what went wrong is there to read
    assert server.serves() == server.would_start() == OLD and not server.called("compose up")
    # Caddy's file, the landing page and the nightly's script are used straight from the folder
    assert server.folder_and_views() == WITH_OLD
    # the next run installs it, and knows the way back
    assert server.run().returncode == 0
    assert server.serves() == NEW and server.folder_and_views() == WITH_NEW
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


@pytest.mark.parametrize("built, back", [
    ("old-exo-api", "old-exo-api"),  # with nothing new, as after a second `up -d --build`
    ("built-by-hand", "old-exo-api written-since")])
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
    server.run(BREAK="git -C ../../exodossier pull")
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
    "git -C ../../exodossier pull", "compose build", "caddy validate",
    "exo-api python scripts/migrate.py", "scripts/apply_metrics.py",
    "compose run -d --no-deps --name orbital-exo-api-trial", "docker exec orbital-oei-api-trial"])
@pytest.mark.parametrize("signal", ["INT", "TERM"])
def test_ctrl_c_before_the_containers_are_replaced_leaves_everything_as_it_was(server, at, signal):
    done = server.run(CTRL_C=at, SIGNAL=signal)
    assert done.returncode == 1
    assert done.stdout.endswith("\n!! Stopped. Both apps still run the version from before.\n")
    assert server.serves() == server.would_start() == OLD and not server.called("compose up")
    assert server.folder_and_views() == WITH_OLD
    assert sorted(p.name for p in (server.state / "runs").iterdir()) == sorted(APPS)
    assert server.run().returncode == 0
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD


@pytest.mark.parametrize("signal", ["INT", "TERM"])
@pytest.mark.parametrize("at", [
    "tag orbital/exo-api:running orbital/exo-api:before", "compose up", "docker exec orbital-oei-api "])
def test_ctrl_c_while_they_are_replaced_waits(server, at, signal):
    """Docker would leave an app without a container."""
    assert server.run(CTRL_C=at, SIGNAL=signal).returncode == 0
    assert server.serves() == NEW
    at = at.replace("exo-api:running", "exo-api:before")
    assert server.run("--back", CTRL_C=at, SIGNAL=signal).returncode == 0
    assert server.serves() == OLD


def test_ctrl_c_before_it_goes_back_changes_nothing(server):
    server.run()
    done = server.run("--back", CTRL_C="image inspect")
    assert done.returncode == 1 and done.stdout == "\n!! Stopped. Nothing has changed.\n"
    assert server.serves() == server.would_start() == NEW


def test_ctrl_c_after_that_leaves_the_new_version(server):
    done = server.run(CTRL_C="build_bus.py")
    assert done.returncode == 1 and server.serves() == NEW
    assert "!! Stopped. Both apps run the new version, and this again does" in done.stdout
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
    {"NOW": "07 00"}, {"BREAK": "git -C .. pull"}, {"BREAK": "compose build"},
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
    assert server.run("--back", BREAK="compose up").returncode == 1
    # the names say that the version from before is in place, and it is not
    assert server.would_start() == OLD and server.serves() == NEW
    assert server.run("--back").returncode == 0
    assert server.serves() == OLD
    assert "already" in server.run("--back").stdout
    # and one that runs without answering is no reason to leave it at that
    assert server.run("--back", DEAD_LATER="old-exo-api").returncode == 1
    assert server.called("compose up")


@pytest.mark.parametrize("dead", NEW)
def test_a_new_version_that_does_not_answer_is_never_put_in_place(server, dead):
    done = server.run(DEAD=dead)
    assert done.returncode == 1
    assert server.serves() == server.would_start() == OLD and not server.called("compose up")
    app = dead.removeprefix("new-")
    assert f"The new {app} does not work (see above). Both apps still run" in done.stdout
    assert server.called(f"docker logs --tail 25 orbital-{app}-trial")
    # nothing of the trial stays
    assert sorted(p.name for p in (server.state / "runs").iterdir()) == sorted(APPS)


@pytest.mark.parametrize("dead", NEW)
def test_one_that_answers_only_in_the_trial_is_taken_back(server, dead):
    # Docker starts it again and again
    done = server.run(DEAD_LATER=dead, STATUS="restarting 3")
    assert done.returncode == 1
    assert server.serves() == OLD and server.folder_and_views() == WITH_OLD
    assert "The one from before serves again." in done.stdout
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
    assert done.returncode == 1 and "The one from before serves again." in done.stdout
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
    end = "it: ./update.sh --back" if serves == NEW else "The one from before serves again."
    assert (server.deploy / "update.log").read_text().rstrip().endswith(end.removeprefix("it: "))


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
    assert "!! The bus figures follow the newer rules until this works:" in done.stdout
    assert "Done." not in done.stdout


def test_when_neither_version_answers_it_says_so(server):
    done = server.run(DEAD_LATER="new-exo-api old-exo-api")
    assert done.returncode == 1
    assert "The version from before does not answer either." in done.stdout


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
    return any(server.called(part) for part in ("pull", "docker tag", "build", " run ", "up -d"))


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
    assert done.returncode == 1 and not server.calls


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
    assert f"  exec 9>> {lock}\n" in (ROOT / "deploy/update.sh").read_text()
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
    assert not at_night.calls and at_night.at() == at_night.new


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
        (self.bin / "git").write_text(CALLED + f'exec {shutil.which("git")} "$@"\n')
        script = (self.deploy / "update.sh").rename(tmp_path / "update.sh")
        shutil.copy(ROOT / "deploy/.gitignore", self.deploy)
        for repo in (self.space, tmp_path / "exodossier"):
            self.git(repo, "init", "-q", "-b", "main")
            self.git(repo, "add", ".")
            self.git(repo, "commit", "-q", "--allow-empty", "-m", "November")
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
        self.git(space, "commit", "-q", "-m", "Something new")
        return self.git(space, "rev-parse", "HEAD").strip()

    def pull(self, minutes_ago=0):
        """By hand."""
        self.git(self.space, "pull", "-q", GIT_COMMITTER_DATE=f"@{int(time.time()) - 60 * minutes_ago} +0000")

    def at(self):
        assert not self.git(self.space, "status", "--short")
        return self.git(self.space, "rev-parse", "HEAD").strip()


@pytest.fixture
def cloned(tmp_path):
    return Cloned(tmp_path)


@pytest.mark.parametrize("env", [
    {"NOW": "07 00"}, {"NIGHTLY": "yes"}, {"FREE": "4"}, {"BREAK": "docker image inspect orbital/oei-api"},
    {"BREAK": "git -C ../../exodossier pull"}, {"BREAK": "compose build"}, {"DEAD": "new-oei-api"},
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
    assert (f"   The folder is back at {cloned.november[:7]}, the commit from before.\n"
            "   That one has no update.sh yet. To bring it again and start it: "
            f"cd {cloned.space} && git pull && deploy/update.sh\n") in done.stdout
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


def test_what_was_pulled_by_hand_before_that_stays(cloned):
    """A new page of the landing site is live with the pull. An update that is refused later that day
    must not take it away."""
    cloned.pull(minutes_ago=11)
    lacks = "compose exec -T caddy caddy validate"
    done = cloned.run(NOW="07 00", BREAK=lacks)
    assert done.returncode == 1 and cloned.at() == cloned.new
    # and so Caddy gets the settings for its new file
    assert cloned.calls[-1] == "docker compose up -d --no-deps --no-build caddy"


def test_a_pull_that_brings_a_new_script_goes_on_with_that_one(server):
    done = server.run(NEW_SCRIPT="yes")
    # which still knows what to return to when it fails
    said = "\nthis is the new script, and the code was at old\n"
    assert done.returncode == 0 and done.stdout.endswith(said)
    assert not server.called("compose build")
    assert (server.deploy / "update.log").read_text().endswith(said)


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
