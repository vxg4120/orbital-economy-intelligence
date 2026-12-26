"""The server-written head and body of /changes and of each night's page under it.

What the page shows after its script has run, for whoever reads it without: search and AI crawlers,
link previews. The list links to the last thirty nights, a night to the ones beside it and to every
object it names, which is also how a crawler finds the page of a satellite the day it is cataloged.
The nights are the ones the graph build kept (api/nights.py). api/entity_head.py reads the row and
keeps the result.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from html import escape
from typing import Any

import psycopg

from api import cache
from api.nights import FEEDS, PATH, changes_since, day, in_numbers, in_words, left_out, lists, news
from api.routers import nights as warm
from api.seo import EntityHead, match
from api.share_card import _join

log = logging.getLogger(__name__)


def night_title(as_of: str, site_name: str) -> str:
    """web/src/seo.ts nightTitle writes the same string."""
    return f"What changed on {day(as_of)} · {site_name}"


def night_lead(night: dict[str, Any]) -> str:
    """What the page opens with (``changedLead`` in web/src/components/Stories.tsx), with the year:
    this is read on its own."""
    on = day(night["as_of"])
    read = [feed["source"] for feed in night["feeds"] if not feed["left_out"]]
    if said := news(in_numbers(night)):
        who = FEEDS[read[0]] if read == ["spacetrack_decay"] else "The catalogs"
        return f"{who} read on {on} brought {said}. {changes_since(night)}".rstrip()
    if read:
        return (f"{_join([FEEDS[source] for source in read])} brought no new object, name or status "
                f"on {on}, and nothing came down or broke up.")
    return f"Nothing is listed for {on}."  # left_out() says why


def night_head(row: dict[str, Any], origin: str, site_name: str) -> EntityHead:
    """``row`` is one of api.nights.NIGHT_SQL."""
    night = row["changes"]
    as_of = night["as_of"]
    title, lead = night_title(as_of, site_name), night_lead(night)
    path = f"{PATH}/{as_of}"
    ld = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": origin + path,
        "url": origin + path,
        "name": title,
        "description": lead,
        "datePublished": as_of,
        "dateModified": f"{row["told_at"]:%Y-%m-%d}",
        "isPartOf": {"@id": f"{origin}/#website"},
    }
    beside = [f'<a href="{PATH}/{other}">{day(other.isoformat())}</a>'
              for other in (row["earlier"], row["later"]) if other]
    objects = lists(night, "")
    body = (f"<h1>What changed on {day(as_of)}</h1>\n<p>{escape(lead)}</p>\n{left_out(night)}"
            + (f"<h2>Every object</h2>\n{objects}" if objects else "")
            + f'<p>{", ".join([*beside, f'<a href="{PATH}">every night</a>'])}</p>\n')
    return EntityHead(title, lead, path, ld, body=body, name=day(as_of))


def list_head(nights: list[dict[str, Any]], origin: str, title: str, description: str) -> EntityHead:
    """``nights`` are rows of GET /api/nights. The head is the one of the route table."""
    lines = "".join(f'<li><a href="{PATH}/{night["as_of"]}">{day(night["as_of"])}</a>'
                    f": {escape(in_words(night))}</li>\n" for night in nights)
    ld = {
        "@context": "https://schema.org",
        "@type": "CollectionPage",
        "@id": origin + PATH,
        "url": origin + PATH,
        "name": title,
        "description": description,
        "isPartOf": {"@id": f"{origin}/#website"},
    }
    body = f"<h1>What changed, night by night</h1>\n<p>{escape(description)}</p>\n<ul>\n{lines}</ul>\n"
    return EntityHead(title, description, PATH, ld, body=body)


def page_head(origin: str, site_name: str,
              connect: Callable[[], psycopg.Connection]) -> EntityHead | None:
    """The head of /changes with the last nights in its body, or None for the route's own: before
    the warm cache holds them, and when the database cannot be asked (as for /starlink)."""
    try:
        if cache.is_enabled():
            written = warm.written.peek()
        else:
            conn = connect()
            try:
                written = warm.written.get(conn)
            finally:
                conn.close()
    except (psycopg.Error, OSError) as exc:
        log.warning("the list of nights failed (%s); serving the route head", exc)
        return None
    if written is None or not written.newest:
        return None
    route = match(warm.routes(), PATH).route
    return list_head(written.newest, origin, route.title, route.description)
