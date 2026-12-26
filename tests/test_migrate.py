"""scripts/migrate.py as the image runs it: one runner at a time, waiting for a database that is
starting or busy, and never recording a file that did not run to its end.

Each test gets a migrations directory of its own and a scratch schema in the test database (the
runner's DATABASE_URL carries the search_path), so the real schema_migrations is never touched."""

import json
import os
import subprocess
import sys
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import psycopg
import pytest
from psycopg.conninfo import make_conninfo

from common import db
from scripts import migrate

ROOT = Path(__file__).resolve().parent.parent
SCHEMA = "oei_test_migrate"


@pytest.fixture
def scratch(db_conn, tmp_path, monkeypatch):
    """An empty schema, an empty migrations directory, and waits short enough for a test."""
    db_conn.execute(f"DROP SCHEMA IF EXISTS {SCHEMA} CASCADE")
    db_conn.execute(f"CREATE SCHEMA {SCHEMA}")
    db_conn.commit()
    monkeypatch.setenv(
        "DATABASE_URL", make_conninfo(db._database_url(), options=f"-c search_path={SCHEMA},public")
    )
    monkeypatch.setattr(migrate, "MIGRATIONS_DIR", tmp_path)
    monkeypatch.setattr(migrate, "LOCK_TIMEOUT", "50ms", raising=False)
    monkeypatch.setattr(migrate, "RETRY_S", 0.02, raising=False)
    yield tmp_path
    db_conn.rollback()
    db_conn.execute(f"DROP SCHEMA {SCHEMA} CASCADE")
    db_conn.commit()


@pytest.fixture
def run(scratch, monkeypatch):
    """run("--wait", "5") is `python scripts/migrate.py --wait 5`; returns its exit code."""
    def call(*argv):
        monkeypatch.setattr(sys, "argv", ["migrate.py", *argv])
        return migrate.main() or 0
    return call


@pytest.fixture
def session(scratch):
    """Another connection to the same schema, inside a transaction until commit()."""
    conn = db.get_conn()
    yield conn
    conn.close()


def _recorded(conn):
    names = [r[0] for r in conn.execute("SELECT filename FROM schema_migrations ORDER BY 1")]
    conn.commit()
    return names


def _after(seconds, action):
    timer = threading.Timer(seconds, action)
    timer.start()
    return timer


@pytest.mark.db
def test_two_runners_apply_each_file_once(scratch, run, session):
    # A second container starting, or a run by hand during a deploy. The concurrent index is the
    # case a runner queued in pg_advisory_lock would deadlock with: the build waits for every
    # older snapshot, and the queued statement holds one.
    (scratch / "0001_rows.sql").write_text(
        "CREATE TABLE rows (n int); SELECT pg_sleep(0.3); INSERT INTO rows VALUES (1);"
    )
    (scratch / "0002_index.sql").write_text("CREATE INDEX CONCURRENTLY rows_n ON rows (n);")
    (scratch / "0003_more.sql").write_text("INSERT INTO rows VALUES (2);")

    with ThreadPoolExecutor(2) as pool:
        codes = [f.result() for f in [pool.submit(run, "--wait", "20") for _ in range(2)]]

    assert codes == [0, 0]
    assert session.execute("SELECT array_agg(n ORDER BY n) FROM rows").fetchone()[0] == [1, 2]
    assert _recorded(session) == ["0001_rows.sql", "0002_index.sql", "0003_more.sql"]


@pytest.mark.db
@pytest.mark.parametrize("argv", [(), ("--wait", "0.3")], ids=["by hand", "waiting"])
def test_while_another_runner_works_nothing_is_applied(scratch, run, session, capsys, argv):
    (scratch / "0001_rows.sql").write_text("CREATE TABLE rows (n int);")
    session.execute("SELECT pg_advisory_lock(%s)", (migrate.LOCK_KEY,))

    assert run(*argv) == 1

    assert "another migration is running" in capsys.readouterr().err
    assert session.execute("SELECT to_regclass('rows')").fetchone()[0] is None


@pytest.mark.db
@pytest.mark.parametrize("argv", [(), ("--wait", "20")], ids=["by hand", "waiting"])
def test_a_table_in_use_is_waited_for(scratch, run, session, argv):
    # A long read holds the table for a second, which is many tries here. Each one has to undo the
    # first statement of the file again. By hand there is one try, which waits as long as it takes.
    (scratch / "0001_busy.sql").write_text("CREATE TABLE busy (n int);")
    run()
    (scratch / "0002_column.sql").write_text(
        "CREATE TABLE other (n int); ALTER TABLE busy ADD COLUMN m int;"
    )
    session.execute("SELECT * FROM busy")
    release = _after(1.0, session.commit)

    assert run(*argv) == 0

    release.join()
    assert _recorded(session) == ["0001_busy.sql", "0002_column.sql"]
    session.execute("SELECT m FROM busy")


@pytest.mark.db
def test_a_deadlock_with_a_reader_is_tried_again(scratch, run, session, monkeypatch):
    # The file has changed one table and waits for the next, and a transaction that has read that
    # one asks for the first. After a second PostgreSQL stops the one that waited longer: the file.
    monkeypatch.setattr(migrate, "LOCK_TIMEOUT", "20s")
    (scratch / "0001_tables.sql").write_text("CREATE TABLE one (n int); CREATE TABLE two (n int);")
    run()
    (scratch / "0002_columns.sql").write_text(
        "ALTER TABLE one ADD COLUMN m int; ALTER TABLE two ADD COLUMN m int;"
    )
    session.execute("SELECT * FROM two")

    def read_the_first_once_the_file_waits():
        waits = "SELECT count(*) FROM pg_locks WHERE relation = 'two'::regclass AND NOT granted"
        for _ in range(500):
            if session.execute(waits).fetchone()[0]:
                break
            time.sleep(0.02)
        session.execute("SELECT * FROM one")
        session.commit()

    reader = _after(0, read_the_first_once_the_file_waits)

    assert run("--wait", "20") == 0

    reader.join()
    assert _recorded(session) == ["0001_tables.sql", "0002_columns.sql"]


@pytest.mark.db
def test_a_file_that_never_got_its_lock_is_not_recorded(scratch, run, session):
    (scratch / "0001_busy.sql").write_text("CREATE TABLE busy (n int);")
    run()
    (scratch / "0002_column.sql").write_text(
        "CREATE TABLE other (n int); ALTER TABLE busy ADD COLUMN m int;"
    )
    session.execute("SELECT * FROM busy")

    with pytest.raises(psycopg.errors.LockNotAvailable):
        run("--wait", "0.3")

    session.commit()
    assert _recorded(session) == ["0001_busy.sql"]
    # The file ran as one transaction, as it always has, so its first statement is gone too.
    assert session.execute("SELECT to_regclass('other')").fetchone()[0] is None


@pytest.mark.db
def test_a_file_with_its_own_transactions_is_finished_before_it_is_recorded(scratch, run, session):
    # The timeout hits the second transaction, after the first one was committed, and leaves the
    # connection inside a failed transaction that would refuse the next try.
    (scratch / "0001_busy.sql").write_text("CREATE TABLE busy (n int);")
    run()
    (scratch / "0002_parts.sql").write_text(
        "BEGIN; CREATE TABLE IF NOT EXISTS first_part (n int); COMMIT;"
        "BEGIN; ALTER TABLE busy ADD COLUMN IF NOT EXISTS second_part int; COMMIT;"
    )
    session.execute("SELECT * FROM busy")
    release = _after(0.5, session.commit)

    assert run("--wait", "20") == 0

    release.join()
    assert _recorded(session) == ["0001_busy.sql", "0002_parts.sql"]
    session.execute("SELECT second_part FROM busy, first_part")


@pytest.mark.db
def test_an_index_build_cut_short_is_built_again(scratch, run, session):
    # CREATE INDEX CONCURRENTLY waits for open writes. Cut short there it leaves an index marked
    # invalid, which no query uses; IF NOT EXISTS then finds the name taken and skips the build,
    # and the file would be recorded with nothing but that behind it.
    (scratch / "0001_busy.sql").write_text("CREATE TABLE busy (n int);")
    run()
    (scratch / "0002_index.sql").write_text(
        "CREATE INDEX CONCURRENTLY IF NOT EXISTS busy_n ON busy (n);"
    )
    session.execute("INSERT INTO busy VALUES (1)")
    release = _after(0.5, session.commit)

    assert run("--wait", "20") == 0

    release.join()
    assert _recorded(session) == ["0001_busy.sql", "0002_index.sql"]
    valid = "SELECT indisvalid FROM pg_index WHERE indexrelid = 'busy_n'::regclass"
    assert session.execute(valid).fetchone()[0] is True


@pytest.mark.db
def test_a_runner_that_is_killed_leaves_nothing_of_its_file_behind(scratch, run, session):
    # `docker stop`, or a second deploy, while the container is still migrating. The database went
    # on without the runner and committed the file, nobody recorded it, and every start after that
    # failed on "already exists".
    (scratch / "0001_slow.sql").write_text(
        "CREATE TABLE slow (n int); SELECT pg_sleep(4); INSERT INTO slow VALUES (1);"
    )
    runner = subprocess.Popen(
        [sys.executable, "-c",
         "import pathlib, sys; from scripts import migrate;"
         "migrate.MIGRATIONS_DIR = pathlib.Path(sys.argv.pop()); migrate.main()", str(scratch)],
        cwd=ROOT, env=os.environ | {"PYTHONPATH": str(ROOT)},
    )
    in_the_file = "SELECT count(*) FROM pg_stat_activity WHERE query LIKE 'CREATE TABLE slow%'"
    for _ in range(200):
        if session.execute(in_the_file).fetchone()[0]:
            break
        session.commit()  # pg_stat_activity shows one transaction the same picture throughout
        time.sleep(0.05)
    else:
        pytest.fail("the runner never started the file")
    runner.kill()
    runner.wait()

    assert run("--wait", "20") == 0

    session.commit()
    assert session.execute("SELECT count(*) FROM slow").fetchone()[0] == 1
    assert _recorded(session) == ["0001_slow.sql"]


@pytest.mark.db
def test_a_file_that_fails_is_not_recorded_and_not_retried(scratch, run, session):
    (scratch / "0001_rows.sql").write_text("CREATE TABLE rows (n int);")
    (scratch / "0002_broken.sql").write_text("CREATE TABLE rows (n int);")
    (scratch / "0003_later.sql").write_text("CREATE TABLE later (n int);")
    started = time.monotonic()

    with pytest.raises(psycopg.errors.DuplicateTable) as failure:
        run("--wait", "20")

    assert time.monotonic() - started < 10
    assert "0002_broken.sql" in failure.value.__notes__
    assert _recorded(session) == ["0001_rows.sql"]


@pytest.mark.db
def test_a_database_that_is_still_starting_is_waited_for(scratch, run, session, monkeypatch):
    # After a reboot docker starts the containers in any order.
    (scratch / "0001_rows.sql").write_text("CREATE TABLE rows (n int);")
    answers = [psycopg.OperationalError("the database system is starting up")] * 2
    connect = db.get_autocommit_conn

    def starting():
        if answers:
            raise answers.pop()
        return connect()

    monkeypatch.setattr(migrate, "get_autocommit_conn", starting)
    with pytest.raises(psycopg.OperationalError):
        run()  # one try without --wait

    assert run("--wait", "20") == 0
    assert _recorded(session) == ["0001_rows.sql"]


# ---------------------------------------------------------------------------------------------
# The image's start command
# ---------------------------------------------------------------------------------------------


MIGRATE = "python scripts/migrate.py --wait 60"
SERVE = ("uvicorn api.main:app --host 0.0.0.0 --port 8600 --timeout-graceful-shutdown 3 "
         "--no-access-log")  # it would keep the places that visitors ask about


@pytest.fixture
def start(tmp_path):
    """``start(1, 0)`` runs the image's own CMD with stand-ins for its programs: the first
    migration exits with 1, the next with 0. The server stops once no exit code is left. Returns
    the commands in the order they ran, and what the container's log would hold."""
    def program(name, does):
        (tmp_path / name).write_text(f'#!/bin/sh\necho "{name} $*" >> ran\n{does}\n')
        (tmp_path / name).chmod(0o755)

    program("python", 'read -r code < exits; tail -n +2 exits > rest; mv rest exits; exit "$code"')
    program("sleep", "/bin/sleep 0.2")
    program("uvicorn", 'echo "$$" > pid; for _ in $(seq 100); do [ -s exits ] || break; '
                       "/bin/sleep 0.1; done\n/bin/sleep 0.5; exit 3")
    lines = (ROOT / "Dockerfile").read_text().splitlines()
    command = json.loads(next(ln for ln in lines if ln.startswith("CMD ")).removeprefix("CMD "))

    def run(*exits):
        (tmp_path / "exits").write_text("".join(f"{code}\n" for code in exits))
        # into a file: the loop that tries again may outlive the server by a moment, and a pipe
        # would stay open for as long
        with open(tmp_path / "log", "w") as log:
            server = subprocess.Popen(
                command, cwd=tmp_path, stderr=log,
                env={**os.environ, "PATH": f"{tmp_path}:{os.environ['PATH']}"})
            assert server.wait(timeout=60) == 3, "the container ends when the server does"
        # The server replaces the shell, so `docker stop` reaches it and it can finish its requests.
        assert (tmp_path / "pid").read_text().strip() == str(server.pid)
        return (tmp_path / "ran").read_text().splitlines(), (tmp_path / "log").read_text()

    return run


def test_the_image_migrates_and_then_serves(start):
    assert start(0) == ([MIGRATE, SERVE], "")


def test_the_image_serves_an_unmigrated_database_says_so_and_goes_on_trying(start):
    ran, log = start(1, 1, 0)
    assert ran[0] == MIGRATE and ran.count(SERVE) == 1
    # twice more, five minutes apart, and not again once it has worked
    assert [r for r in ran[1:] if r != SERVE] == ["sleep 300", MIGRATE] * 2
    assert log.startswith("!! the database was not migrated")
