"""Bus Benchmarks build CLI.

Brings the benchmark views to the definitions of this version, rebuilds satellite_bus from the
latest OK GCAT snapshot (identity/bus.py), refreshes the behavior materialized view backing the
views, and freezes the current month's leaderboard snapshot (first run of each month wins; later
runs insert nothing). The 'bus' and 'manufacturer' claims behind each row are recorded by the
graph build (identity/claims.py).

Runs after scripts/build_graph.py in the daily cycle: attribution joins through the
satellite_identifier crosswalk the graph build maintains. Safe to re-run at any time.
"""

from __future__ import annotations

import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from common.db import get_autocommit_conn, get_conn  # noqa: E402
from identity import bus  # noqa: E402
from scripts import apply_metrics  # noqa: E402

# The files that define the published figures, which METHODOLOGY_VERSION (identity/bus.py) numbers.
DEFINITIONS = ["benchmark_views.sql", "bus_benchmarks.sql"]


def apply_definitions(conn) -> None:
    """Re-apply the view definitions this version ships. A database without the metrics layer is
    left without it.

    The version number arrives with a deploy, but the views only change when somebody runs
    scripts/apply_metrics.py. Without this the first build after a deploy would publish the old
    figures under the new version, and at the turn of a month it would freeze them that way."""
    # It asks for sat_daily, which nothing here drops. A view that can be missing would never return,
    # because without it the database would seem to have none of them.
    if conn.execute("SELECT to_regclass('sat_daily') IS NOT NULL").fetchone()[0]:
        apply_metrics.apply(conn, DEFINITIONS)


def main() -> None:
    # On a connection of its own, before the build: a replaced view stays locked for its readers
    # until the transaction ends, and the build's is a long one.
    conn = get_autocommit_conn()
    try:
        apply_definitions(conn)
    finally:
        conn.close()

    conn = get_conn()
    try:
        stats = bus.build(conn)
        refreshed = bus.refresh_behavior_matview(conn)
        snapshots = bus.snapshot_benchmarks(conn)
        conn.commit()
    finally:
        conn.close()

    print("=== bus attribution build summary ===")
    print(f"attributed satellites:   {stats['attributed']}")
    print(f"  with bus model:        {stats['with_bus']}")
    print(f"  with manufacturer:     {stats['with_manufacturer']}")
    print(f"distinct bus models:     {stats['bus_models']}")
    print(f"distinct manufacturers:  {stats['manufacturers']}")
    print(
        "parent rollups:          "
        f"{stats['rolled_up']} via gcat_orgs, {stats['rolled_up_override']} via override, "
        f"{stats['curated_alias_rows']} via curated alias, "
        f"{stats['unresolved_codes']} unresolved codes"
    )
    print(
        "participation credits:   "
        f"{stats['credit_rows']} rows, {stats['co_builder_credits']} co-builder credits "
        f"across {stats['joint_build_satellites']} joint-build satellites"
    )
    print(f"behavior matview:        {'refreshed' if refreshed else 'absent (run make metrics)'}")
    for kind, n in snapshots.items():
        state = "views absent" if n is None else f"{n} rows inserted"
        print(f"snapshot [{kind}]:        {state}")


if __name__ == "__main__":
    main()
