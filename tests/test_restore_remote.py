"""deploy/seed/restore-remote.sh, run for real with a stand-in `docker` on the PATH.

The next documented step after its "OK" puts the site online, so it must not say OK over a dump
that was cut off on the way or a restore that failed halfway."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/seed/restore-remote.sh"

# Records every call, and fails the one that contains $BREAK. While $SETTING_UP exists the database
# volume is new and still being set up: a temporary server answers on the socket, and not on TCP.
DOCKER = """#!/bin/bash
echo "$*" >> "$CALLS"
if [ -e "$SETTING_UP" ] && [[ "$*" == *" -h "* || "$*" == *"psql"* ]]; then
  echo "FATAL:  the database system is shutting down" >&2
  exit 1
fi
if [ -n "$BREAK" ] && [[ "$*" == *"$BREAK"* ]]; then
  echo "error: could not read from input file: end of file" >&2
  exit 1
fi
"""


@pytest.fixture
def restore(tmp_path):
    """restore("<part of a docker call>") runs the script with that call failing."""
    seed = tmp_path / "deploy/seed"
    seed.mkdir(parents=True)
    shutil.copy(SCRIPT, seed)
    for name in ("oei.dump", "exo.dump"):
        (seed / name).write_bytes(b"PGDMP")
    docker = tmp_path / "bin/docker"
    docker.parent.mkdir()
    docker.write_text(DOCKER)
    docker.chmod(0o755)
    calls = tmp_path / "calls"
    setting_up = tmp_path / "setting-up"

    def run(broken: str = "", new_volume: bool = False):
        if new_volume:  # ready by the time the script has slept once
            setting_up.touch()
            sleep = docker.parent / "sleep"
            sleep.write_text('#!/bin/sh\nrm "$SETTING_UP"\n')
            sleep.chmod(0o755)
        done = subprocess.run(
            ["bash", str(seed / SCRIPT.name)], capture_output=True, text=True, timeout=30,
            env={"PATH": f"{docker.parent}:{os.environ['PATH']}", "CALLS": str(calls),
                 "BREAK": broken, "SETTING_UP": str(setting_up)},
        )
        return done, calls.read_text().splitlines()
    return run


def test_two_whole_dumps_are_restored(restore):
    done, calls = restore()
    assert done.returncode == 0, done.stderr
    assert "OK. Now: docker compose up -d" in done.stdout
    for name in ("oei", "exo"):
        assert any(f"pg_restore -U oei -d {name} " in call for call in calls)


def test_a_volume_that_is_still_being_set_up_is_waited_for(restore):
    # The runbook starts the database on the line before this script. Its first start sets the
    # volume up with a temporary server, which was taken for the database and then went away.
    done, _ = restore(new_volume=True)
    assert done.returncode == 0, done.stderr


@pytest.mark.parametrize("name", ["oei", "exo"])
def test_a_dump_that_was_cut_off_is_refused_before_anything_is_touched(restore, name):
    done, calls = restore(f"pg_restore -f /dev/null /tmp/{name}.dump")
    assert done.returncode == 1
    assert "OK." not in done.stdout
    assert f"!! seed/{name}.dump is cut off or damaged" in done.stderr
    assert not any("psql" in call or "pg_restore -U" in call for call in calls)


def test_the_stored_views_are_filled_once_everything_else_is_there(restore):
    # On its own way through, pg_restore fills them while TimescaleDB hides its compressed chunks
    # and before the planner knows how large a table is: they lacked the older element sets, and
    # one view of a copy with 1,000 satellites was still not filled after nine minutes.
    _, calls = restore()
    steps = ["-L /tmp/oei.tables", "timescaledb_post_restore", "ANALYZE", "-L /tmp/oei.views"]
    order = [next(i for i, call in enumerate(calls) if step in call) for step in steps]
    assert order == sorted(order)


@pytest.mark.parametrize("broken", [
    "cp seed/exo.dump", "pg_restore -l /tmp/oei.dump", "timescaledb_pre_restore",
    "-L /tmp/oei.tables", "timescaledb_post_restore", "ANALYZE", "-L /tmp/oei.views",
    "CREATE DATABASE exo", "pg_restore -U oei -d exo", "FROM satellite", "FROM candidate",
])
def test_a_step_that_fails_never_ends_in_ok(restore, broken):
    done, _ = restore(broken)
    assert done.returncode == 1
    assert "OK." not in done.stdout
    assert "!!" in done.stderr


def test_a_failed_restore_leaves_restoring_mode(restore):
    # Until post_restore runs, TimescaleDB keeps its background jobs and hypertable code off.
    _, calls = restore("pg_restore -U oei -d oei")
    assert any("timescaledb_post_restore" in call for call in calls)
