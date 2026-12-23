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
again, for up to WAIT_S seconds. It gives up well before PostgreSQL, after a second, throws out one
of two that wait for each other. That would mostly be a page, which can read two of the views in
another order than they are replaced in.

CREATE OR REPLACE VIEW can only add columns, and only behind the others. So the version from before
an added one could not put its own view back (deploy/update.sh --back, and its nightly after that).
Then all views of that file and of those behind it are made anew: in a schema of their own first,
because mv_bus_behavior_sat, which reads three of them, takes a while to compute, and from there they
take the place of the old ones at once. It is one transaction, so a run that is cut off leaves the
old ones. What somebody has granted a role of their own on the old ones has to be granted again.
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
LOCK_TIMEOUT = "300ms"
WAIT_S = 900.0
CREATES = re.compile(r"CREATE (?:OR REPLACE )?((?:MATERIALIZED )?VIEW) (?:IF NOT EXISTS )?(\w+)").match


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
        conn.execute(statement)


def _apply_anew(conn, filenames: list[str], in_use: tuple) -> None:
    statements = [s for f in filenames for s in _statements((METRICS_DIR / f).read_text())]
    views = [made.groups() for made in map(CREATES, statements) if made]

    def take_their_place():
        with conn.transaction():
            # The outermost first, as whoever reads that one opens them, or the two could wait for
            # each other.
            for kind, name in reversed(views):
                conn.execute(f"DROP {kind} IF EXISTS public.{name} CASCADE")
            for kind, name in views:
                conn.execute(f"ALTER {kind} anew.{name} SET SCHEMA public")

    with conn.transaction():
        conn.execute("CREATE SCHEMA anew")
        conn.execute("SET LOCAL search_path = anew, public")
        for statement in statements:
            conn.execute(statement)
        migrate.again(take_their_place, *in_use)
        conn.execute("DROP SCHEMA anew")


def apply(conn, filenames: list[str]) -> None:
    deadline = time.monotonic() + WAIT_S
    conn.execute("SELECT set_config('lock_timeout', %s, false)", (LOCK_TIMEOUT,))
    left = filenames
    while left:
        in_use = deadline, migrate.IN_USE, f"{left[0]}: a view it replaces is in use"
        done = left[:1]
        try:
            migrate.again(lambda: _apply(conn, *done), *in_use)
        except psycopg.errors.InvalidTableDefinition:
            done = left
            migrate.again(lambda: _apply_anew(conn, done, in_use), *in_use)
        for filename in done:
            print(f"applied {filename}")
        left = left[len(done):]


def main() -> None:
    conn = get_autocommit_conn()
    try:
        apply(conn, METRICS_FILES)
    finally:
        conn.close()


if __name__ == "__main__":
    main()
