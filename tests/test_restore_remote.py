"""deploy/seed/restore-remote.sh, run for real with a stand-in `docker` on the PATH.

The next documented step after its "OK" puts the site online, so it must not say OK over a dump
that was cut off on the way or a restore that failed halfway."""

import os
import shutil
import subprocess
from pathlib import Path

import pytest

SCRIPT = Path(__file__).resolve().parents[1] / "deploy/seed/restore-remote.sh"

# Records every call, and fails the one that contains $BREAK.
DOCKER = """#!/bin/bash
echo "$*" >> "$CALLS"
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

    def run(broken: str = ""):
        done = subprocess.run(
            ["bash", str(seed / SCRIPT.name)], capture_output=True, text=True, timeout=30,
            env={"PATH": f"{docker.parent}:{os.environ['PATH']}", "CALLS": str(calls),
                 "BREAK": broken},
        )
        return done, calls.read_text().splitlines()
    return run


def test_two_whole_dumps_are_restored(restore):
    done, calls = restore()
    assert done.returncode == 0, done.stderr
    assert "OK. Now: docker compose up -d" in done.stdout
    for name in ("oei", "exo"):
        assert any(f"pg_restore -U oei -d {name} " in call for call in calls)


@pytest.mark.parametrize("name", ["oei", "exo"])
def test_a_dump_that_was_cut_off_is_refused_before_anything_is_touched(restore, name):
    done, calls = restore(f"pg_restore -f /dev/null /tmp/{name}.dump")
    assert done.returncode == 1
    assert "OK." not in done.stdout
    assert f"!! seed/{name}.dump is cut off or damaged" in done.stderr
    assert not any("psql" in call or "pg_restore -U" in call for call in calls)


@pytest.mark.parametrize("broken", [
    "cp seed/exo.dump", "timescaledb_pre_restore", "pg_restore -U oei -d oei",
    "timescaledb_post_restore", "CREATE DATABASE exo", "pg_restore -U oei -d exo",
    "FROM satellite", "FROM candidate",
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
