"""Applies metrics/*.sql (continuous aggregate + benchmark views) idempotently.

Runs on an autocommit connection: TimescaleDB continuous aggregates (CREATE MATERIALIZED VIEW
... WITH (timescaledb.continuous) and add_continuous_aggregate_policy) cannot run inside a
transaction block, same constraint as scripts/migrate.py. Unlike migrate.py there is no
schema_migrations-style tracking table here -- idempotency is baked into the SQL itself
(CREATE MATERIALIZED VIEW IF NOT EXISTS, CREATE OR REPLACE VIEW, if_not_exists => TRUE on the
refresh policy), so re-running this script is always safe and always applies both files.

Order matters: caggs.sql (sat_daily) must apply before benchmark_views.sql, whose views select
from sat_daily.

Unlike migrate.py's migrations (which never mix a cagg statement with anything else in one
file), caggs.sql contains both a CREATE MATERIALIZED VIEW ... WITH (timescaledb.continuous) and
an add_continuous_aggregate_policy() call. PostgreSQL implicitly wraps a multi-statement simple
query (several statements sent in one execute() call, semicolon-separated) in a transaction
block regardless of the client's autocommit setting -- and a continuous aggregate cannot be
created inside that implicit block either. So each file is split into individual statements and
executed one at a time, each its own simple query, each genuinely autocommitted.

Replacing a view takes it out of use for a moment. A backup (pg_dump) keeps the views in use for as
long as it runs, and whoever wants to read a view queues behind the statement that waits for it. So
a file whose view is in use gives up after LOCK_TIMEOUT, which lets the readers through, and starts
again, for up to WAIT_S seconds.

CREATE OR REPLACE VIEW can only add columns, and only behind the others. So the version from before
an added one could not put its own view back (deploy/update.sh --back, and its nightly after that).
Such a view is dropped first, and with it those that read it. They come back further down, here or in
the next file: mv_bus_behavior_sat, which reads three of the views, is computed again then.
"""

import pathlib
import re
import sys
import time

import psycopg

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from common.db import get_autocommit_conn
from scripts import migrate

METRICS_DIR = pathlib.Path(__file__).resolve().parent.parent / "metrics"
METRICS_FILES = ["caggs.sql", "benchmark_views.sql", "bus_benchmarks.sql", "space_weather.sql"]
LOCK_TIMEOUT = "2s"
WAIT_S = 900.0


def _statements(sql: str) -> list[str]:
    """Split a SQL file into individual statements on top-level semicolons.

    Strips `--` line comments first (a prose comment can itself contain a semicolon, e.g. a
    sentence break -- that must not be mistaken for a statement boundary), then splits the
    remaining code on ';'. Naive but safe here: none of our metrics SQL contains '--' or ';'
    inside string literals or dollar-quoted bodies.
    """
    code_only = "\n".join(line.split("--", 1)[0] for line in sql.splitlines())
    return [stmt.strip() for stmt in code_only.split(";") if stmt.strip()]


def _apply(conn, filename: str) -> None:
    for statement in _statements((METRICS_DIR / filename).read_text()):
        try:
            conn.execute(statement)
        except psycopg.errors.InvalidTableDefinition:
            view = re.match(r"CREATE OR REPLACE VIEW (\w+)", statement)[1]
            with conn.transaction():
                conn.execute(f"DROP VIEW {view} CASCADE")
                conn.execute(statement)


def apply(conn, filenames: list[str]) -> None:
    deadline = time.monotonic() + WAIT_S
    conn.execute("SELECT set_config('lock_timeout', %s, false)", (LOCK_TIMEOUT,))
    for filename in filenames:
        migrate.again(lambda f=filename: _apply(conn, f), deadline, migrate.IN_USE,
                      f"{filename}: a view it replaces is in use")
        print(f"applied {filename}")


def main() -> None:
    conn = get_autocommit_conn()
    try:
        apply(conn, METRICS_FILES)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
