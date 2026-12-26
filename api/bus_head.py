"""The server-written head and body of a page under /buses: a company that builds satellites, or a
model of satellite bus.

There are some 2,700 of them. Each had the head of the leaderboard, one title for all of them in a
search result, and a name that nobody has was a page like any other. What the head and the body say
now is what the page shows, from the same row of the same views: api/routers/buses.py finds it, by
its rules for a slug that a company and a bus share, for one that was merged into another, and for
one that only the monthly archive still holds. api/entity_head.py asks, and keeps the answer.

The canonical address of a page is the plain one, ``/buses/iceye``, if that opens it, whatever the
link said. A company goes before a bus of the same slug, which needs ``?kind=bus``. The address of a
slug that was merged goes on working and names the survivor's.
"""

from __future__ import annotations

import datetime as dt
import re
from decimal import ROUND_HALF_UP, Decimal
from html import escape
from typing import Any

import psycopg

from api import share_card
from api.routers import buses
from api.seo import EntityHead

PATH = "/buses"
WHAT = {"manufacturer": "Satellite manufacturer", "bus": "Satellite bus"}
# GCAT's "Unknown (US)" is on the board, and its page is about satellites and not about a company
UNNAMED = "Satellites without a named maker"
PARTS = 15  # of a maker's bus models, or of a bus model's makers
DESCRIPTION_BUDGET = 160  # what a result snippet shows, as in api/entity_head.py
_MEASURED = (("lifetime", "median_lifetime_years"),
             ("time to operational", "median_days_to_operational"),
             ("station-keeping", "station_keeping_share_pct"))
_SLUG = re.compile(r"[a-z0-9-]{1,100}")


def key(named: dict[str, str]) -> tuple[str, str | None] | None:
    """(slug, kind) of an address, None where it can name nothing. The API takes a kind that there
    is not for none at all, and so does the page."""
    slug, kind = named["slug"], named.get("kind")
    return (slug, kind if kind in WHAT else None) if _SLUG.fullmatch(slug) else None


def _resolve(conn: psycopg.Connection, slug: str, kind: str | None):
    """(kind, figures, what the archive knows of it) as the page opens it, or None."""
    if found := buses._find_group(conn, slug, kind):
        return found[0], found[1], None
    return buses._find_archived(conn, slug, kind)


def find(conn: psycopg.Connection, asked: tuple[str, str | None]) -> dict[str, Any] | None:
    slug, kind = asked
    if (this := _resolve(conn, slug, kind)) is None:
        return None
    kind_of, figures, archived = this
    name_of, live = figures["slug"], archived is None
    # what the plain address opens; without a kind that has just been asked
    plain = this if (slug, None) == (name_of, kind) else _resolve(conn, name_of, None)
    path = f"{PATH}/{name_of}"
    if plain is None or plain[0] != kind_of:
        path += f"?kind={kind_of}"
    with conn.cursor() as cur:
        return {
            "kind": kind_of, "path": path, "figures": figures, "archived": archived,
            # the page of figures from the archive has nothing of the live tables beside them
            "full_name": buses.full_name(cur, figures) if live else None,
            "parts": buses.constituents(cur, kind_of, name_of) if live else [],
            "other": buses._other_kind(conn, name_of, kind_of) if live else None,
        }


# ---- what it says ---------------------------------------------------------------------------


def _what(name: str, kind: str) -> str:
    return UNNAMED if kind == "manufacturer" and buses.unnamed(name) else WHAT[kind]


def bus_title(name: str, kind: str, site_name: str) -> str:
    """web/src/seo.ts busTitle writes the same string."""
    return f"{name} · {_what(name, kind)} · {site_name}"


def _month(archived: dict[str, Any]) -> str:
    return f"{dt.date.fromisoformat(archived['last_published_month']):%B %Y}"


def _count(n: int, one: str, many: str) -> str:
    return f"{n:,} {one if n == 1 else many}"


def _makers(row: dict[str, Any]) -> str:
    """Who builds a bus. A size of cubesat is built by hundreds, and named after none of them. The
    figures count "Unknown (US)" as one of them."""
    figures = row["figures"]
    first, many = figures.get("primary_manufacturer"), figures.get("manufacturer_count") or 0
    many -= sum(buses.unnamed(part["name"]) for part in row["parts"])
    if not first or buses.unnamed(first):
        return ""
    return f"by {first}" if many < 2 else f"from {many:,} manufacturers, most often {first}"


def lead(row: dict[str, Any]) -> str:
    """Who or what it is, and its fleet."""
    figures = row["figures"]
    name, total = figures["name"], int(figures["fleet_total"])
    payloads = _count(total, "cataloged payload", "cataloged payloads")
    fleet = (f"{int(figures['fleet_active']):,} active and "
             f"{int(figures['fleet_on_orbit']):,} still in orbit")
    if row["kind"] == "manufacturer":
        about = ", ".join(filter(None, (row["full_name"], figures.get("manufacturer_country"))))
        about = f" ({about})" if about else ""
        said = (f"{payloads} whose maker GCAT lists as unknown{about}: {fleet}." if buses.unnamed(name)
                else f"{name}{about} built {payloads}: {fleet}.")
    else:
        said = (f"{' '.join(filter(None, (name, 'is a satellite bus', _makers(row))))}, with "
                f"{payloads}: {fleet}.")
    if row["archived"]:
        return (f"As last published in {_month(row['archived'])}, and no longer current: {said}")
    return said


def bus_description(row: dict[str, Any]) -> str:
    """And which figures the page has, where they are known."""
    said = lead(row)
    known = [what for what, column in _MEASURED if row["figures"].get(column) is not None]
    tail = f" {share_card._join(known).capitalize()}, from public catalogs." if known else ""
    return said + tail if len(said) + len(tail) <= DESCRIPTION_BUDGET else said


def _rounded(value: Any, digits: int) -> str:
    """As the page rounds it: a median of days often ends in .5, which Python would round to the
    even number."""
    exact = Decimal(str(value)).quantize(Decimal(1).scaleb(-digits), ROUND_HALF_UP)
    return f"{exact:,}"


def facts(figures: dict[str, Any]) -> list[tuple[str, str]]:
    """The figures of the page with their denominators; one that no satellite qualifies for is left
    out."""
    out = [(label, f"{int(figures[column]):,}") for label, column in (
        ("Cataloged payloads", "fleet_total"), ("Still in orbit", "fleet_on_orbit"),
        ("Active in the catalogs", "fleet_active"))]
    if figures.get("decayed_count"):
        out.append(("Decayed", f"{int(figures['decayed_count']):,} "
                               f"({_rounded(figures['decayed_share_pct'], 1)}%)"))
    for label, column, digits, unit, n, whose in (
        ("Median lifetime of those that decayed", "median_lifetime_years", 1, " years", "lifetime_n",
         "over {} with both dates"),
        ("Median time from launch to operational", "median_days_to_operational", 0, " days", "tto_n",
         "over {} tracked since launch"),
        ("Station-keeping share", "station_keeping_share_pct", 1, "%", "sk_n",
         "of {} active ones with orbit data"),
    ):
        if figures.get(column) is not None:
            out.append((label, f"{_rounded(figures[column], digits)}{unit}, "
                               + whose.format(f"{int(figures[n]):,}")))
    return out


def body(row: dict[str, Any]) -> str:
    """For whoever reads the page without its script: the figures, and the way to its bus models or
    its makers."""
    figures, other = row["figures"], "bus" if row["kind"] == "manufacturer" else "manufacturer"
    figured = "".join(f"<li>{escape(label)}: {escape(said)}</li>" for label, said in facts(figures))
    parts = "".join(
        f'<li><a href="{escape(f"{PATH}/{part["slug"]}?kind={other}")}">{escape(part["name"])}</a>: '
        f"{_count(part['fleet_total'], 'payload', 'payloads')}, {part['fleet_on_orbit']:,} in orbit"
        "</li>" for part in row["parts"][:PARTS])
    if parts:
        parts = f"<h2>{'Bus models' if other == 'bus' else 'Manufacturers'}</h2>\n<ul>{parts}</ul>\n"
    if len(row["parts"]) > PARTS:
        parts += f"<p>These are the {PARTS} with the largest fleets, of {len(row['parts'])}.</p>\n"
    if namesake := row["other"]:
        parts += (f"<p>The {'bus model' if other == 'bus' else 'manufacturer'} "
                  f'<a href="{PATH}/{namesake["slug"]}?kind={other}">{escape(namesake["name"])}</a> '
                  "has its own page.</p>\n")
    return (f"<h1>{escape(figures['name'])}</h1>\n<p>{escape(lead(row))}</p>\n<ul>{figured}</ul>\n"
            f'{parts}<p><a href="{PATH}?kind={row["kind"]}">'
            f"{'Every manufacturer' if other == 'bus' else 'Every bus model'}</a>, with the method "
            "behind these figures</p>\n")


def head(row: dict[str, Any], origin: str, site_name: str) -> EntityHead:
    figures, kind = row["figures"], row["kind"]
    name, url = figures["name"], origin + row["path"]
    title, description = bus_title(name, kind, site_name), bus_description(row)
    about: dict[str, Any] = {"@type": "Thing", "@id": f"{url}#bus", "name": name}
    nobody = kind == "manufacturer" and buses.unnamed(name)
    if kind == "manufacturer":
        about |= {"@type": "Organization", "@id": f"{url}#organization"}
        if row["full_name"]:
            about["alternateName"] = row["full_name"]
    ld: dict[str, Any] = {
        "@context": "https://schema.org",
        "@type": "WebPage",
        "@id": url,
        "url": url,
        "name": title,
        "description": description,
        "isPartOf": {"@id": f"{origin}/#website"},
        **({} if nobody else {"about": about}),
    }
    return EntityHead(
        title, description, row["path"], ld, body=body(row), name=name,
        card=share_card.bus_card(
            _what(name, kind), figures, full_name=row["full_name"],
            makers=_makers(row) if kind == "bus" else None,
            archived=_month(row["archived"]) if row["archived"] else None))
