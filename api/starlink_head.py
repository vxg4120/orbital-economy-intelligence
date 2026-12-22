"""The server-written head and body of /starlink, from the /api/starlink payload.

The page answers "how many Starlink satellites are in orbit" (and launched, and reentered), and
most of the readers that ask it never run script: search and AI crawlers, link unfurlers. So the
answer is written into the HTML the server sends: a title and description with the live count,
a Dataset and an FAQPage in JSON-LD, and a prerendered body (the H1 question, a one-sentence
answer, the facts, the FAQ and the method) inside the .prerender block React clears.

One source of numbers: everything here is built from the payload /api/starlink serves, read
from the same warm cache (api/routers/starlink.py), and every number in the JSON-LD also appears
in the visible body. The builders are pure and escape every value (html.escape for markup,
api.seo.jsonld_script for the JSON-LD); ``page_head`` is the only part that reads anything, and
any database error, a cold cache, or a catalog with no Starlink at all gives None: the route's
generic head, as an entity head falls back.
"""

from __future__ import annotations

import datetime as dt
import html
import logging
from collections.abc import Callable
from typing import Any

import psycopg

from api import cache
from api.routers import starlink
from api.seo import EntityHead
from api.share_card import starlink_card

log = logging.getLogger(__name__)

PATH = "/starlink"
QUESTION = "How many Starlink satellites are in orbit?"
DESCRIPTION_BUDGET = 160  # what a result snippet shows, as in api/entity_head.py
_TAIL = "From the resolved SATCAT and GCAT catalog."


def day(iso: str) -> str:
    """'2026-12-15' -> 'Dec 15, 2026'."""
    d = dt.date.fromisoformat(iso)
    return f"{d:%b} {d.day}, {d.year}"


def starlink_title(p: dict) -> str:
    return f"Starlink satellites in orbit: {p['in_orbit']:,} as of {day(p['as_of'])}"


def starlink_description(p: dict) -> str:
    facts = (f"As of {day(p['as_of'])}, {p['in_orbit']:,} Starlink satellites are in orbit, "
             f"{p['launched_total']:,} have been launched since {p['first_launch'][:4]} and "
             f"{p['reentered_total']:,} have reentered.")
    return f"{facts} {_TAIL}" if len(facts) + 1 + len(_TAIL) <= DESCRIPTION_BUDGET else facts


def faq(p: dict) -> list[tuple[str, str]]:
    """The questions and answers, worded once for the body and the FAQPage alike.

    The page the browser renders shows these same strings: web/src/views/Starlink.tsx
    ``starlinkFaq`` is a port of this function, and both are checked against one expected list,
    web/src/api/fixtures/starlink_faq.json (tests/test_starlink_head.py and
    web/src/__tests__/starlink.test.tsx), so the FAQPage never names a question the page does
    not show. Change the wording in both places and regenerate that file together."""
    as_of, year = day(p["as_of"]), p["year"]
    in_orbit = (f"{p['in_orbit']:,} as of {as_of}: every Starlink satellite launched by that "
                "date that has no recorded reentry on or before it.")
    if p["operational"] is not None:
        in_orbit += (f" Of those, {p['operational']:,} have an active latest status in the "
                     "catalogs (a catalog status, not a SpaceX figure).")
    since = f" from the first launch on {day(p['first_launch'])}" if p["first_launch"] else ""
    return [
        (QUESTION, in_orbit),
        ("How many Starlink satellites have been launched?",
         f"{p['launched_total']:,}{since} through {as_of}, {p['launched_ytd']:,} of them in "
         f"{year}."),
        ("How many Starlink satellites have reentered or fallen back to Earth?",
         f"{p['reentered_total']:,} had reentered the atmosphere by {as_of}: "
         f"{p['reentered_ytd']:,} in {year} and {p['reentered_30d']:,} in the 30 days to "
         f"{as_of}."),
        ("Which satellites count as Starlink here?",
         "Payloads whose catalog name begins with Starlink, Direct-to-Cell satellites "
         "included. A newly launched satellite counts once a catalog lists it under a Starlink "
         "name. The TINTIN prototypes are not counted, and neither are the rocket bodies and "
         "debris from Starlink launches."),
        ("Why does this count differ from other Starlink counts?",
         "This page counts payloads by name, through the latest catalog update. Counts that go "
         "by owner, such as the constellation race on the Overview, can count a new satellite "
         "only once a catalog names its owner, and that attribution lags behind new launches. "
         "Operator figures and other trackers can also differ in what they count as in orbit."),
    ]


def facts(p: dict) -> list[tuple[str, int, str | None]]:
    """(label, number, note) for the fact list; the Dataset's variableMeasured reads these."""
    as_of = day(p["as_of"])
    out: list[tuple[str, int, str | None]] = [("In orbit", p["in_orbit"], None)]
    if p["operational"] is not None:
        out.append(("Operational", p["operational"],
                    "latest catalog status is active, as GCAT or CelesTrak SATCAT report it; "
                    "a catalog status, not a SpaceX figure"))
    out += [
        (f"Launched since {day(p['first_launch'])}", p["launched_total"], None),
        (f"Reentered by {as_of}", p["reentered_total"], None),
        (f"Launched in {p['year']}", p["launched_ytd"], None),
        (f"Reentered in the 30 days to {as_of}", p["reentered_30d"], None),
    ]
    return out


def method(p: dict) -> str:
    return (
        f"The counts are read from this site's resolved satellite catalog, which merges "
        f"CelesTrak SATCAT and GCAT, as of {day(p['as_of'])}, the date of the newest catalog "
        "pull. A satellite counts as Starlink by its name rather than its recorded owner, "
        "because company attribution from GCAT lags for payloads cataloged after the July 2026 "
        "NORAD number rollover; a newly launched satellite counts once a catalog names it. A "
        "satellite is in orbit when it has launched and has no reentry date on or before the "
        "as-of date. Reentry dates come from Space-Track decay messages, then SATCAT, then GCAT."
    )


def starlink_body(p: dict) -> str:
    e = html.escape
    items = "".join(
        f"<li>{e(label)}: {n:,}" + (f" ({e(note)})" if note else "") + "</li>"
        for label, n, note in facts(p)
    )
    qa = "".join(f"<h3>{e(q)}</h3><p>{e(a)}</p>" for q, a in faq(p))
    answer = (f"As of {day(p['as_of'])}, {p['in_orbit']:,} Starlink satellites are in orbit, "
              f"out of {p['launched_total']:,} launched since {day(p['first_launch'])}.")
    return (
        f"<h1>{e(QUESTION)}</h1>"
        f"<p>{e(answer)}</p>"
        f"<ul>{items}</ul>"
        f"<h2>Questions</h2>{qa}"
        f"<h2>Method</h2><p>{e(method(p))} "
        f'The same numbers are served as JSON at <a href="/api/starlink">/api/starlink</a>.</p>'
    )


def starlink_head(p: dict, origin: str, site_name: str) -> EntityHead | None:
    """The page head for a payload, or None when the catalog holds no Starlink (a count of zero
    would be a claim the data cannot support)."""
    if not p.get("launched_total") or not p.get("first_launch"):
        return None
    title = starlink_title(p)
    description = starlink_description(p)
    url = origin + PATH
    dataset: dict[str, Any] = {
        "@type": "Dataset",
        "@id": f"{url}#dataset",
        "name": "Starlink satellites in orbit, launched and reentered",
        "description": description,
        "url": url,
        "isPartOf": {"@id": f"{origin}/#dataset"},
        "isAccessibleForFree": True,
        "license": "https://www.gnu.org/licenses/agpl-3.0.html",
        "dateModified": p["as_of"],
        "temporalCoverage": f"{p['first_launch']}/{p['as_of']}",
        "variableMeasured": [
            {"@type": "PropertyValue", "name": label, "value": n} for label, n, _ in facts(p)
        ],
        "distribution": {"@type": "DataDownload", "encodingFormat": "application/json",
                         "contentUrl": f"{origin}/api/starlink"},
    }
    faq_page = {
        "@type": "FAQPage",
        "@id": f"{url}#faq",
        "url": url,
        "mainEntity": [
            {"@type": "Question", "name": q,
             "acceptedAnswer": {"@type": "Answer", "text": a}}
            for q, a in faq(p)
        ],
    }
    ld = {"@context": "https://schema.org", "@graph": [dataset, faq_page]}
    return EntityHead(title, description, PATH, ld, body=starlink_body(p), card=starlink_card(p))


def page_head(origin: str, site_name: str,
              connect: Callable[[], psycopg.Connection]) -> EntityHead | None:
    """The /starlink head from the payload /api/starlink serves, or None for the route head.

    With the warm cache on (the served app) this never touches the database: it reads the warm
    value, and a cache that has not computed one yet gives the route head rather than holding
    the page. With caching off (tests) it computes on a ``connect()`` connection."""
    try:
        if cache.is_enabled():
            payload = starlink.warm_payload()
        else:
            conn = connect()
            try:
                payload = starlink.cached_payload(conn)
            finally:
                conn.close()
    except (psycopg.Error, OSError) as exc:
        log.warning("starlink head failed (%s); serving the route head", exc)
        return None
    if payload is None:
        return None
    return starlink_head(payload, origin, site_name)
