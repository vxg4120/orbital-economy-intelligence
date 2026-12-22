"""README.md is linked from the site's footer, so visitors read it. What it says that the code also
says is held to the code here, and the numbers that move every night are linked and not copied."""

import datetime as dt
import json
import re
from pathlib import Path

from ingest import celestrak_gp, celestrak_satcat, gcat_loader
from quality import report

ROOT = Path(__file__).resolve().parents[1]
README = (ROOT / "README.md").read_text(encoding="utf-8")


def test_the_view_list_is_the_route_table():
    routes = json.loads((ROOT / "web/public/seo-routes.json").read_text(encoding="utf-8"))["routes"]
    served = {route["pattern"].split("/:")[0] for route in routes} - {"*"}
    listed = re.findall(r"^- \*\*\w+ \(`(/\w*)`\)\*\*", README, re.M)
    assert sorted(listed) == sorted(served)


def test_numbers_that_move_every_night_are_not_copied():
    headline = README.split("## Headline numbers")[1].split("\n---")[0]
    assert "/api/stats" in headline
    assert not re.search(r"\d", headline)
    # The roadmap went on saying "~17 canonical operators" and "(~4%)" long after both were wrong.
    assert not re.search(r"~\d+%|~\d+ canonical", README)


def test_the_headline_names_fields_the_endpoint_has():
    headline = README.split("## Headline numbers")[1].split("\n---")[0]
    endpoint = (ROOT / "api/routers/stats.py").read_text(encoding="utf-8")
    fields = re.findall(r"\(`([a-z_.]+)`\)", headline)
    assert len(fields) >= 5
    for field in fields:
        assert all(f'"{part}"' in endpoint for part in field.split(".")), field


def test_the_pull_intervals_are_the_ones_in_the_code():
    def hours(interval: dt.timedelta) -> str:
        return f"{interval.total_seconds() / 3600:g}h"

    assert celestrak_satcat.MIN_INTERVAL == gcat_loader.MIN_INTERVAL
    assert (f"(GP {hours(celestrak_gp.MIN_INTERVAL)}, "
            f"SATCAT/GCAT {hours(celestrak_satcat.MIN_INTERVAL)})") in README


def test_the_report_and_the_build_are_described_by_what_they_print():
    """Both print a count and a few examples. A reader who was promised every row would take the
    ten in the file for all of them."""
    assert report.EXAMPLE_LIMIT == 10 and "with up to ten example rows" in README
    build = (ROOT / "scripts/build_graph.py").read_text(encoding="utf-8")
    assert 's["unmatched_owners"][:20]' in build and "up to 20 of them" in README
