"""Night by night: what the reads of the catalogs changed, kept for the page /changes and its feed.

GET /api/changes tells the newest night alone, and the claims it is made from do not say what the
site showed before. So a night cannot be told any more once another has followed it, unless it was
kept: ``keep`` does that at the end of every graph build (scripts/build_graph.py), with all its
rows, where the Overview lists the first ten.

* **A night is a day on which something was read**, by UTC. Each feed is read once a day, in one of
  two slots twelve hours apart, and the second slot of a day brings the night again with what it
  added. ``told_at`` moves only when the answer changed.
* **Every read is told once.** When SATCAT has the morning and GCAT the evening, the Overview still
  shows in the morning what GCAT brought the evening before. Here that belongs to the day before. A
  night has what came after the reads that the night before had told, by the numbers of the runs, so
  a read that no build told on its day (it failed, say) is told with the next.

``render_feed`` writes the last ones as an Atom feed, in the words of the page
(web/src/components/Stories.tsx), as does api/nights_head.py for whoever reads it without script. A
night without news has no entry in the feed. An entry goes by its day: its id is no address, so a
move of the site (scripts/set_origin.py) hands nothing out twice.
"""

from __future__ import annotations

import datetime as dt
import re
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
# A tag URI (RFC 4151) names a thing by a domain and a day on which it was its author's.
_ID = "tag:vibcreates.com,2026-12-23:orbital/changes"

FEEDS = {"satcat": "SATCAT", "gcat": "GCAT", "spacetrack_decay": "Space-Track's decay messages"}
_KINDS = {"ROCKET_BODY": "rocket body", "DEBRIS": "debris", "UNKNOWN": "type unknown"}
_GROUPS = {"cataloged": "Newly cataloged", "renamed": "Renamed", "status": "Status changed",
           "reentered": "Came down or broke up"}

# ---- keeping and reading -------------------------------------------------------------------------

# one of the last two is the night before, whether the newest one is told again or not
_LAST_FEEDS_SQL = """
SELECT COALESCE(jsonb_agg(feed || jsonb_build_object('night', n.as_of)), '[]') AS feeds
FROM (SELECT as_of, changes FROM catalog_night ORDER BY as_of DESC LIMIT 2) n
CROSS JOIN jsonb_array_elements(n.changes->'feeds') AS feed
"""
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
    with db.cursor(row_factory=dict_row) as cur:
        night = build_changes(db, cur.execute(_LAST_FEEDS_SQL).fetchone()["feeds"], listed=None)
        if night["as_of"]:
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


def _numbers(as_of: str, feeds: list[dict[str, Any]], totals: dict[str, int]) -> dict[str, Any]:
    return {"as_of": as_of, **totals,
            "reloaded": [f["source"] for f in feeds if f["left_out"] == "bulk"]}


def in_numbers(night: dict[str, Any]) -> dict[str, Any]:
    """A night on one line: its day, how many of each group, and the catalogs that were reloaded,
    which is no news and not counted."""
    return _numbers(night["as_of"], night["feeds"],
                    {group: night[group]["total"] for group in _GROUPS})


def list_nights(db: psycopg.Connection, limit: int = FEED_NIGHTS, offset: int = 0) -> dict[str, Any]:
    """The nights in numbers, newest first, and how many there are."""
    with db.cursor(row_factory=dict_row) as cur:
        total = cur.execute("SELECT count(*) AS n FROM catalog_night").fetchone()["n"]
        rows = cur.execute(_NUMBERS_SQL, (limit, offset)).fetchall()
    return {"total": total, "rows": [
        _numbers(row["as_of"].isoformat(), row["feeds"], {group: row[group] for group in _GROUPS})
        for row in rows]}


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
    return _join(told) if told else None


def in_words(numbers: dict[str, Any]) -> str:
    """The same for a list, which has a line for every night."""
    said = news(numbers) or "nothing listed"
    if reloaded := [FEEDS[source] for source in numbers["reloaded"]]:
        said += f" ({_join(reloaded)} reloaded)"
    return said


def changes_since(night: dict[str, Any]) -> str:
    """Since when these are the changes, if that is further back than the day before: a catalog did
    not answer for a day, or no build told what it said. "These are the changes since December 15.",
    or for one of several "From SATCAT these are the changes since December 15." The page says the
    same (``changesSince`` in web/src/components/Stories.tsx)."""
    read = [feed for feed in night["feeds"] if not feed["left_out"]]
    late: dict[str, list[str]] = {}
    for feed in read:
        if feed["since"] and _days(feed["since"], feed["as_of"]) > 1:
            late.setdefault(feed["since"], []).append(FEEDS[feed["source"]])
    said = [f"these are the changes since {day(since, night["as_of"])}" for since in late]
    if sum(map(len, late.values())) < len(read) or len(late) > 1:
        said = [f"from {_join(names)} {words}" for names, words in zip(late.values(), said, strict=True)]
    sentence = ", ".join(said)
    return f"{sentence[0].upper()}{sentence[1:]}." if said else ""


def _days(before: str, after: str) -> int:
    return (dt.date.fromisoformat(after) - dt.date.fromisoformat(before)).days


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
    """The rows of a night as HTML."""
    out = []
    for group, heading in _GROUPS.items():
        rows, total = night[group]["rows"], night[group]["total"]
        if rows:
            shown = f"{len(rows)} of {total:,}" if total > len(rows) else str(total)
            lines = "".join(_row(group, row, night["as_of"], origin) for row in rows)
            out.append(f"<h3>{heading}: {shown}</h3>\n<ul>\n{lines}</ul>\n")
    return "".join(out)


def left_out(night: dict[str, Any]) -> str:
    """Why a catalog is left out, if one is, as HTML."""
    out = [f"{FEEDS[feed["source"]]} changed {feed["opened"]:,} values at once. That is a reload "
           "rather than news, so none of it is listed."
           for feed in night["feeds"] if feed["left_out"] == "bulk"]
    others = [feed for feed in night["feeds"] if feed["left_out"] == "other_night"]
    for as_of in dict.fromkeys(feed["as_of"] for feed in others):
        names = [FEEDS[feed["source"]] for feed in others if feed["as_of"] == as_of]
        one = names == [FEEDS["satcat"]] or names == [FEEDS["gcat"]]
        out.append(f"{_join(names)} {"was" if one else "were"} last read on "
                   f"{day(as_of, night["as_of"])}, so nothing from {"it" if one else "them"} is listed.")
    return "".join(f"<p>{said}</p>\n" for said in out)


# ---- the feed ------------------------------------------------------------------------------------


# What XML 1.0 has no way to write, and ElementTree writes all the same. One such character in the
# name of an object, and no reader could read the feed for the thirty days that it is in there.
_NOT_XML = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")


def _add(parent: ET.Element, tag: str, text: str | None = None, **attributes: str) -> ET.Element:
    element = ET.SubElement(parent, tag, attributes)
    element.text = text and _NOT_XML.sub("", text)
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
        since = changes_since(night)
        _add(entry, "content", (f"<p>{since}</p>\n" if since else "")
             + lists(night, routes.origin) + left_out(night), type="html")
    return ET.tostring(feed, encoding="utf-8", xml_declaration=True)
