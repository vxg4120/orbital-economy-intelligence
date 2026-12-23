"""Night by night: what the reads of the catalogs changed, kept for the page /changes and its feed.

GET /api/changes tells the newest night alone, and the claims it is made from do not say what the
site showed before. So a night cannot be told any more once another has followed it, unless it was
kept: ``keep`` does that at the end of every graph build (scripts/build_graph.py), with all its
rows, where the Overview lists the first ten.

* **Every read is told once.** The catalogs are read in one of two slots twelve hours apart. When
  SATCAT has the morning and GCAT the evening, the Overview still shows in the morning what GCAT
  brought the evening before. Here that belongs to the day before, which has told it.
* **A day is one night.** The second slot of a day brings its answer again with what it added.
  ``told_at`` moves only when the answer changed.

``render_feed`` writes the last ones as an Atom feed, in the words of the page
(web/src/components/Stories.tsx), as does api/nights_head.py for whoever reads it without script. A
night without news has no entry in the feed. An entry goes by its day: its id is no address, so a
move of the site (scripts/set_origin.py) hands nothing out twice.
"""

from __future__ import annotations

import datetime as dt
from html import escape
from typing import Any
from xml.etree import ElementTree as ET

import psycopg
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from api import seo
from api.routers.changes import LISTED, build_changes
from api.routers.satellites import decay_day
from api.share_card import _join

PATH = "/changes"
FEED_PATH = "/changes.xml"
FEED_NIGHTS = 30
# A tag URI (RFC 4151) names a thing by a domain and a year in which it was its author's.
_ID = "tag:vibcreates.com,2026:orbital/changes"

FEEDS = {"satcat": "SATCAT", "gcat": "GCAT", "spacetrack_decay": "Space-Track's decay messages"}
_KINDS = {"ROCKET_BODY": "rocket body", "DEBRIS": "debris", "UNKNOWN": "type unknown"}
_GROUPS = {"cataloged": "Newly cataloged", "renamed": "Renamed", "status": "Status changed",
           "reentered": "Came down or broke up"}

# ---- keeping and reading -------------------------------------------------------------------------

_BEFORE_SQL = "SELECT changes FROM catalog_night WHERE as_of < %s ORDER BY as_of DESC LIMIT 1"
_KEEP_SQL = """
INSERT INTO catalog_night AS kept (as_of, changes) VALUES (%s, %s)
ON CONFLICT (as_of) DO UPDATE SET changes = EXCLUDED.changes, told_at = now()
WHERE kept.changes <> EXCLUDED.changes
"""
# one night whole, and the days of the ones beside it
NIGHT_SQL = """
SELECT n.changes, n.told_at,
       (SELECT max(as_of) FROM catalog_night WHERE as_of < n.as_of) AS earlier,
       (SELECT min(as_of) FROM catalog_night WHERE as_of > n.as_of) AS later
FROM catalog_night n WHERE n.as_of = %s
"""
_LAST_SQL = "SELECT changes, told_at FROM catalog_night ORDER BY as_of DESC LIMIT %s"
_NUMBERS_SQL = f"""
SELECT as_of, changes->'feeds' AS feeds,
       {", ".join(f"(changes->'{group}'->>'total')::int AS {group}" for group in _GROUPS)}
FROM catalog_night ORDER BY as_of DESC LIMIT %s OFFSET %s
"""


def keep(db: psycopg.Connection) -> dict[str, Any]:
    """Keep the newest night, and return it. There is none before the first read."""
    night = build_changes(db, listed=None)
    if night["as_of"] is None:
        return night
    with db.cursor(row_factory=dict_row) as cur:
        before = cur.execute(_BEFORE_SQL, (night["as_of"],)).fetchone()
        if before:
            told = [feed["run"] for feed in before["changes"]["feeds"]]
            night = build_changes(db, told, listed=None)
        cur.execute(_KEEP_SQL, (night["as_of"], Jsonb(night)))
    return night


def last_nights(db: psycopg.Connection, n: int = FEED_NIGHTS) -> list[dict[str, Any]]:
    """The last nights, newest first: ``told_at``, and ``changes`` as GET /api/changes gives them."""
    with db.cursor(row_factory=dict_row) as cur:
        nights = cur.execute(_LAST_SQL, (n,)).fetchall()
    for night in nights:
        for group in _GROUPS:
            del night["changes"][group]["rows"][LISTED:]
    return nights


def _since(as_of: str, feeds: list[dict[str, Any]]) -> str | None:
    """The day of the read before, None when that is the day before. The catalogs are read once a
    day, so after a day without a read the next one brings the news of both."""
    before = max((f["since"] for f in feeds if f["since"] and not f["left_out"]), default=as_of)
    apart = dt.date.fromisoformat(as_of) - dt.date.fromisoformat(before)
    return before if apart.days > 1 else None


def in_numbers(night: dict[str, Any]) -> dict[str, Any]:
    """A night on one line: its day, the day it is compared with, and how many of each group."""
    return {"as_of": night["as_of"], "since": _since(night["as_of"], night["feeds"]),
            **{group: night[group]["total"] for group in _GROUPS}}


def list_nights(db: psycopg.Connection, limit: int = FEED_NIGHTS, offset: int = 0) -> dict[str, Any]:
    """The nights in numbers, newest first, and how many there are."""
    with db.cursor(row_factory=dict_row) as cur:
        total = cur.execute("SELECT count(*) AS n FROM catalog_night").fetchone()["n"]
        rows = cur.execute(_NUMBERS_SQL, (limit, offset)).fetchall()
    return {"total": total, "rows": [
        {"as_of": (as_of := row["as_of"].isoformat()), "since": _since(as_of, row["feeds"]),
         **{group: row[group] for group in _GROUPS}} for row in rows]}


# ---- the words -----------------------------------------------------------------------------------


def day(iso: str, beside: str = "") -> str:
    """"December 20", with the year unless the day beside it has the same."""
    d = dt.date.fromisoformat(iso)
    return f"{d:%B} {d.day}" + ("" if iso[:4] == beside[:4] else f", {d.year}")


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def news(numbers: dict[str, Any]) -> str | None:
    """"38 new objects and 2 changes of status", or None when nothing changed (``in_numbers``)."""
    told = [words for group, words in (
        ("cataloged", _count(numbers["cataloged"], "new object", "new objects")),
        ("renamed", _count(numbers["renamed"], "new name", "new names")),
        ("status", _count(numbers["status"], "change of status", "changes of status")),
        ("reentered", f"word of {_count(numbers["reentered"], "object", "objects")} "
                      "that came down or broke up"),
    ) if numbers[group]]
    if not told:
        return None
    since = numbers["since"]
    return _join(told) + (f" since {day(since, numbers["as_of"])}" if since else "")


def _row(group: str, row: dict[str, Any], as_of: str, origin: str) -> str:
    said = [row["cospar_id"], _KINDS.get(row["object_type"])]
    if group == "cataloged":
        said.append(row["launched"] and f"launched {day(row["launched"], as_of)}")
    elif group == "renamed":
        said.append(f"was {row["was"]}")
    elif group == "status":
        was = f"was {row["was"].lower()}" if row["was"] else "no status before"
        said.append(f"now {row["status"].lower()}, {was}")
    elif row["decay_precision"] == "day":
        said.append(day(row["date"], as_of))
    else:
        said.append(decay_day(dt.date.fromisoformat(row["date"]), row["decay_precision"]))
    return (f'<li><a href="{origin}/resolver/{row["satellite_id"]}">{escape(row["name"])}</a>: '
            f"{escape(", ".join(filter(None, said)))}</li>\n")


def lists(night: dict[str, Any], origin: str) -> str:
    """The rows of a night as HTML, and why a catalog is left out, if one is."""
    out = []
    for group, heading in _GROUPS.items():
        rows, total = night[group]["rows"], night[group]["total"]
        if rows:
            shown = f"{len(rows)} of {total:,}" if total > len(rows) else str(total)
            lines = "".join(_row(group, row, night["as_of"], origin) for row in rows)
            out.append(f"<h3>{heading}: {shown}</h3>\n<ul>\n{lines}</ul>\n")
    for feed in night["feeds"]:
        name = FEEDS[feed["source"]]
        if feed["left_out"] == "bulk":
            out.append(f"<p>{name} changed {feed["opened"]:,} values at once. That is a reload "
                       "rather than news, so none of it is listed.</p>\n")
        elif feed["left_out"] == "other_night":
            out.append(f"<p>The last read of {name} was on {day(feed["as_of"], night["as_of"])}, "
                       "so nothing from it is listed.</p>\n")
    return "".join(out)


# ---- the feed ------------------------------------------------------------------------------------


def _add(parent: ET.Element, tag: str, text: str | None = None, **attributes: str) -> ET.Element:
    element = ET.SubElement(parent, tag, attributes)
    element.text = text
    return element


def render_feed(nights: list[dict[str, Any]], routes: seo.Routes) -> bytes:
    page = seo.match(routes, PATH).route
    told = [(night["changes"], f"{night["told_at"].astimezone(dt.UTC):%Y-%m-%dT%H:%M:%SZ}", said)
            for night in nights if (said := news(in_numbers(night["changes"])))]
    feed = ET.Element("feed", {"xmlns": "http://www.w3.org/2005/Atom", "xml:lang": "en"})
    _add(feed, "id", _ID)
    _add(feed, "title", page.title)
    _add(feed, "subtitle", page.description)
    # every feed has a date, also one that is still empty
    _add(feed, "updated", max((at for _, at, _ in told),
                              default=f"{dt.datetime.now(dt.UTC):%Y-%m-%dT00:00:00Z}"))
    _add(feed, "link", rel="self", type="application/atom+xml", href=routes.origin + FEED_PATH)
    _add(feed, "link", rel="alternate", type="text/html", href=routes.origin + PATH)
    _add(feed, "icon", f"{routes.origin}/icon-192.png")
    _add(_add(feed, "author"), "name", routes.site_name)
    for night, at, said in told:
        entry = _add(feed, "entry")
        _add(entry, "id", f"{_ID}/{night["as_of"]}")
        _add(entry, "title", f"{day(night["as_of"])}: {said}")
        _add(entry, "updated", at)
        _add(entry, "link", rel="alternate", type="text/html",
             href=f"{routes.origin}{PATH}/{night["as_of"]}")
        _add(entry, "content", lists(night, routes.origin), type="html")
    return ET.tostring(feed, encoding="utf-8", xml_declaration=True)
