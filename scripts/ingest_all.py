#!/usr/bin/env python
"""CLI entry point for the ingestion layer.

Runs the loaders in politeness-safe order (satcat -> gcat -> gp -> supgp -> ucs), each wrapped
in its own try/except so one source failing doesn't stop the rest, then prints the resulting
ingest_run rows as a table.

Usage: python scripts/ingest_all.py [--source satcat|gp|gcat|ucs|supgp|all]

SATCAT, GCAT, GP, SatNOGS and the space weather refuse a file more than 5 percent smaller than the
last good one, since that is what a download cut short looks like. On the day one really does shrink
that much, check it at the source and land it with --source NAME --accept-shrink.
"""

import argparse
import pathlib
import sys

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from common.db import get_conn
from ingest import (
    celestrak_gp,
    celestrak_satcat,
    celestrak_sw,
    fcc_ssal,
    gcat_loader,
    ibfs,
    runlog,
    satnogs_db,
    supgp_crosstags,
    ucs_seed,
)

# The loaders that compare a pull with the last good one (runlog.check_snapshot).
_SIZE_CHECKED = ("satcat", "gcat", "gcat_orgs", "gp", "satnogs", "sw")

# Execution order (politeness-safe: cheapest/most-stable sources first).
_ORDER = ["satcat", "gcat", "gcat_orgs", "gp", "supgp", "ucs", "satnogs", "fcc_ssal", "ibfs",
          "sw"]

_RUNNERS = {
    "satcat": celestrak_satcat.run,
    "gcat": gcat_loader.run,
    # The org registry is the manufacturer rollup's input (parents, names, classes). It was
    # originally pulled only by the one-off enrichment build, which silently froze it while
    # every other source refreshed nightly; the ledger's freshness gate paces it like the rest.
    "gcat_orgs": gcat_loader.run_orgs,
    "gp": celestrak_gp.run,
    "supgp": supgp_crosstags.run,
    "ucs": ucs_seed.run,
    "satnogs": satnogs_db.run,
    "fcc_ssal": fcc_ssal.run,
    "ibfs": ibfs.run,
    "sw": celestrak_sw.run,
}


def _build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(description="Run OEI ingestion loaders.")
    parser.add_argument(
        "--source",
        choices=["satcat", "gp", "gcat", "gcat_orgs", "ucs", "supgp", "satnogs", "fcc_ssal",
                 "ibfs", "sw", "all"],
        default="all",
        help="Which loader to run (default: all, in politeness-safe order).",
    )
    parser.add_argument(
        "--accept-shrink",
        action="store_true",
        help="land a catalog far smaller than the last good one; needs --source "
        + ", ".join(_SIZE_CHECKED),
    )
    return parser


def _print_run_table(conn) -> None:
    with conn.cursor() as cur:
        cur.execute(
            "SELECT ingest_run_id, source, endpoint, status, rows_ingested, "
            "bytes_downloaded, started_at, finished_at "
            "FROM ingest_run ORDER BY ingest_run_id DESC LIMIT 20"
        )
        rows = cur.fetchall()
        columns = [desc.name for desc in cur.description]

    str_rows = [[str(v) for v in row] for row in rows]
    widths = [len(c) for c in columns]
    for row in str_rows:
        for i, v in enumerate(row):
            widths[i] = max(widths[i], len(v))

    def _fmt(vals):
        return " | ".join(v.ljust(widths[i]) for i, v in enumerate(vals))

    print(_fmt(columns))
    print("-+-".join("-" * w for w in widths))
    for row in str_rows:
        print(_fmt(row))


def main(argv: list[str] | None = None, conn=None) -> int:
    parser = _build_parser()
    args = parser.parse_args(argv)
    if args.accept_shrink and args.source not in _SIZE_CHECKED:
        parser.error(f"--accept-shrink needs --source with one of {', '.join(_SIZE_CHECKED)}")
    runlog.accept_shrink = args.accept_shrink
    sources = _ORDER if args.source == "all" else [args.source]

    owns_conn = conn is None
    conn = conn or get_conn()
    failed: list[str] = []
    try:
        for name in sources:
            try:
                _RUNNERS[name](conn)
            except Exception as exc:  # one source's failure must not stop the rest
                print(f"[ingest_all] {name} failed: {exc}", file=sys.stderr)
                failed.append(name)
                # A DB-level failure (as opposed to an HTTP error, which polite_get already
                # commits before raising) leaves the transaction aborted; without a rollback
                # every subsequent loader's first query would cascade-fail too.
                conn.rollback()
        _print_run_table(conn)
    finally:
        if owns_conn:
            conn.close()
    if failed:
        # Make a partially-failed ingest observable to cron/CI via a non-zero exit code — a
        # stderr line alone is invisible to a wrapper that only checks $?.
        print(f"[ingest_all] FAILED sources ({len(failed)}): {', '.join(failed)}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
