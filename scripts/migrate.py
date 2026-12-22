"""Tiny migration runner.

Applies db/migrations/*.sql in filename order on an autocommit connection (TimescaleDB DDL like
create_hypertable and continuous aggregates cannot run inside a transaction block). Records
applied filenames in schema_migrations so re-runs are no-ops. Executes each file's full content in
a single execute() call — psycopg allows multiple statements per execute on autocommit
connections.

One runner works at a time. It holds an advisory lock from before it reads which files are applied
until the last one is recorded, so a second container or a run by hand cannot start the same file.

The image runs ``python scripts/migrate.py --wait 60`` before it serves, so that a new version
meets the schema it was written for. For up to that many seconds it tries again while the database
is starting, while another runner works, and when a table it has to change is in use (the nightly
rebuild, a long read): each try gives up after LOCK_TIMEOUT instead of queueing every reader of
that table behind it. Without --wait there is one try, and no limit on how long it waits for a
table.
"""

import argparse
import pathlib
import re
import sys
import time

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

import psycopg

from common.db import get_autocommit_conn

MIGRATIONS_DIR = pathlib.Path(__file__).resolve().parent.parent / "db" / "migrations"

CREATE_SCHEMA_MIGRATIONS = """
CREATE TABLE IF NOT EXISTS schema_migrations (
    filename    TEXT PRIMARY KEY,
    applied_at  TIMESTAMPTZ NOT NULL DEFAULT now()
);
"""

LOCK_KEY = 0x4F45495F4D4947  # "OEI_MIG" in ASCII: a private advisory lock id
LOCK_TIMEOUT = "10s"
RETRY_S = 1.0


class AnotherRunner(Exception):
    """Someone else holds the lock."""


def _again(attempt, deadline: float, retry_on, waiting: str):
    """``attempt()``, repeated while it raises ``retry_on`` and ``deadline`` has not passed."""
    told = False
    while True:
        try:
            return attempt()
        except retry_on as exc:
            if time.monotonic() >= deadline:
                raise
            if not told:
                reason = str(exc).strip().partition("\n")[0]
                print(f"wait  {waiting}" + (f" ({reason})" if reason else ""))
                told = True
            time.sleep(RETRY_S)


def _take_lock(conn) -> None:
    # Asked for again and again, never queued for: a session queued in pg_advisory_lock holds a
    # snapshot, and CREATE INDEX CONCURRENTLY in the runner that has the lock waits for it to end.
    if not conn.execute("SELECT pg_try_advisory_lock(%s)", (LOCK_KEY,)).fetchone()[0]:
        raise AnotherRunner


def migrate(wait_s: float = 0.0) -> None:
    deadline = time.monotonic() + wait_s
    conn = _again(get_autocommit_conn, deadline, psycopg.OperationalError,
                  "the database does not accept connections yet")
    try:
        # `docker stop` kills a runner that is in the middle of a file. The database would run that
        # file to its end and commit it with nobody left to record it, and the next runner would
        # start it again, so have the database look every second whether its client is still there.
        conn.execute("SET client_connection_check_interval = '1s'")
        _again(lambda: _take_lock(conn), deadline, AnotherRunner, "another migration is running")
        conn.execute(CREATE_SCHEMA_MIGRATIONS)
        applied = {row[0] for row in conn.execute("SELECT filename FROM schema_migrations")}

        migration_files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        if not migration_files:
            print("No migration files found.")
            return

        for path in migration_files:
            if path.name in applied:
                print(f"skip  {path.name} (already applied)")
                continue
            _again(lambda p=path: _apply(conn, p, LOCK_TIMEOUT if wait_s else None), deadline,
                   (psycopg.errors.LockNotAvailable, psycopg.errors.DeadlockDetected),
                   f"{path.name}: a table it changes is in use")
            print(f"apply {path.name}")
    finally:
        conn.close()


def _apply(conn, path: pathlib.Path, lock_timeout: str | None) -> None:
    """Run one file to its end, then record it. A file that stops partway is not recorded, so the
    next try or the next run starts it again from the top."""
    sql = path.read_text()
    if lock_timeout:
        # For every file and every try: a SET in the file before this one would still hold.
        conn.execute("SELECT set_config('lock_timeout', %s, false)", (lock_timeout,))
    try:
        _drop_unfinished_indexes(conn, sql)
        conn.execute(sql)
    except psycopg.Error as exc:
        exc.add_note(path.name)
        # A file with its own BEGIN leaves the connection inside the transaction that failed.
        conn.rollback()
        raise
    conn.execute("INSERT INTO schema_migrations (filename) VALUES (%s)", (path.name,))


def _drop_unfinished_indexes(conn, sql: str) -> None:
    """Drop what an interrupted CREATE INDEX CONCURRENTLY of this file left behind: an index that
    is marked invalid and that no query uses. IF NOT EXISTS would find its name taken and skip the
    build, and the file would be recorded without the index it is for."""
    unfinished = conn.execute(
        "SELECT i.indexrelid::regclass::text, c.relname "
        "FROM pg_index i JOIN pg_class c ON c.oid = i.indexrelid WHERE NOT i.indisvalid"
    ).fetchall()
    for index, name in unfinished:
        if re.search(rf"\b{re.escape(name)}\b", sql):
            conn.execute(f"DROP INDEX {index}")


def main() -> int:
    parser = argparse.ArgumentParser(description="Apply db/migrations to DATABASE_URL.")
    parser.add_argument("--wait", type=float, default=0.0, metavar="SECONDS",
                        help="keep trying this long while the database is starting or busy")
    try:
        migrate(parser.parse_args().wait)
    except AnotherRunner:
        print("another migration is running, so nothing was applied. Run this again once it has "
              "finished, or with --wait SECONDS to wait for it.", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
