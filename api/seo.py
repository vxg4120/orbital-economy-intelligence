"""Per-route document metadata for the SPA shell, written server-side.

The server sends the same ``index.html`` for every path, and the scrapers behind share cards and
most search crawlers never run the script that would fix the head up. So the shell's title,
description, canonical URL and social tags are rewritten here, per request, from the same table
the client reads: ``web/public/seo-routes.json`` (copied to ``web/dist`` by Vite). An unmatched
path gets a ``noindex`` and a real 404 while the SPA still renders its own NotFound view.

The matcher mirrors react-router's ``matchPath``: static segments compare case-insensitively, a
trailing slash is optional, ``:name`` takes one segment and ``:name?`` may be absent. The
canonical URL is the pattern regenerated with the matched params, so static segments come out
exactly as the pattern spells them and ids keep their case.
"""

from __future__ import annotations

import html
import json
import pathlib
import re
from dataclasses import dataclass, field
from urllib.parse import parse_qs, quote, urlencode

from api import share_card

_ROOT = pathlib.Path(__file__).resolve().parent.parent / "web"
_ROUTE_FILES = (_ROOT / "dist" / "seo-routes.json", _ROOT / "public" / "seo-routes.json")


@dataclass(frozen=True)
class Route:
    pattern: str
    title: str
    description: str
    end: bool = True
    noindex: bool = False
    canonical_params: tuple[str, ...] = ()
    # for the app's sitemap (api/sitemap.py); absent leaves the tag out
    changefreq: str | None = None
    priority: str | None = None


@dataclass(frozen=True)
class Routes:
    origin: str
    site_name: str
    routes: tuple[Route, ...]
    not_found: Route | None = None


@dataclass(frozen=True)
class Match:
    route: Route
    params: dict[str, str] = field(default_factory=dict)


def load_routes(path: pathlib.Path | None = None) -> Routes:
    """Read the route table from dist, or from public when the SPA is not built (tests)."""
    candidates = (path,) if path else _ROUTE_FILES
    for p in candidates:
        if p is not None and p.exists():
            return parse_routes(json.loads(p.read_text(encoding="utf-8")))
    raise FileNotFoundError(f"no seo-routes.json at {[str(p) for p in candidates]}")


def parse_routes(data: dict) -> Routes:
    routes: list[Route] = []
    not_found: Route | None = None
    for r in data["routes"]:
        route = Route(
            pattern=r["pattern"],
            title=r["title"],
            description=r["description"],
            end=r.get("end", True),
            noindex=bool(r.get("noindex", False)),
            canonical_params=tuple(r.get("canonicalParams", ())),
            changefreq=r.get("changefreq"),
            priority=r.get("priority"),
        )
        if route.pattern == "*":
            not_found = route
        else:
            routes.append(route)
    site = data["site"]
    return Routes(
        origin=site["origin"].rstrip("/"),
        site_name=site["name"],
        routes=tuple(routes),
        not_found=not_found,
    )


_PARAM = re.compile(r"^:(\w+)(\?)?$")


def _compile(pattern: str, end: bool) -> re.Pattern[str]:
    parts: list[str] = []
    for seg in pattern.strip("/").split("/"):
        if seg == "":
            continue
        m = _PARAM.match(seg)
        if m:
            name, optional = m.group(1), m.group(2)
            parts.append(f"(?:/(?P<{name}>[^/]+))?" if optional else f"/(?P<{name}>[^/]+)")
        else:
            parts.append("/" + re.escape(seg))
    body = "".join(parts) or ""
    tail = r"/?\Z" if end else r"(?:/|\Z)"  # not $, which overlooks a line break at the end
    return re.compile("^" + body + tail, re.IGNORECASE)


def match(routes: Routes, path: str) -> Match | None:
    """The first route whose pattern matches ``path``, with its params, or None."""
    if not path.startswith("/"):
        path = "/" + path
    for route in routes.routes:
        m = _compile(route.pattern, route.end).match(path)
        if m:
            params = {k: v for k, v in m.groupdict().items() if v is not None}
            return Match(route, params)
    return None


def _generate_path(pattern: str, params: dict[str, str]) -> str:
    out: list[str] = []
    for seg in pattern.strip("/").split("/"):
        if seg == "":
            continue
        m = _PARAM.match(seg)
        if not m:
            out.append(seg)
        elif m.group(1) in params:
            # percent-encoded the way the browser encodes location.pathname, which the client
            # takes as its canonical as-is: the WHATWG path percent-encode set leaves these
            # sub-delimiters bare (space, quotes, #, ?, {, } and non-ASCII still encode)
            out.append(quote(params[m.group(1)], safe=PATH_SAFE))
    return "/" + "/".join(out)


# What a browser leaves literal in a path (WHATWG URL, path percent-encode set); % stays out
# because the ASGI path arrives decoded, so a literal % re-encodes to %25 as the browser kept it.
PATH_SAFE = "!$&'()*+,;=:@[]^|"


def kept_params(m: Match, query_string: str | bytes = "") -> dict[str, str]:
    """The query parameters that have a say in what the page is about: the ones its route
    canonicalises on. ``/buses/iceye`` is a company and ``/buses/iceye?kind=bus`` its satellite."""
    if not m.route.canonical_params or not query_string:
        return {}
    if isinstance(query_string, bytes):
        query_string = query_string.decode("latin-1")
    q = parse_qs(query_string, keep_blank_values=False)
    return {key: q[key][0] for key in m.route.canonical_params if q.get(key)}


def canonical_for(routes: Routes, m: Match, query_string: str = "") -> str:
    """Origin plus the regenerated path, plus only the query parameters the route canonicalises on."""
    kept = kept_params(m, query_string)
    return (routes.origin + _generate_path(m.route.pattern, m.params)
            + (f"?{urlencode(kept)}" if kept else ""))


def section_paths(routes: Routes) -> list[tuple[Route, str]]:
    """Every indexable section of the table, in table order, with its path: a route with no
    required id and no ``noindex`` (the app's sitemap, api/sitemap.py, lists these)."""
    out: list[tuple[Route, str]] = []
    for r in routes.routes:
        if r.noindex or any(_PARAM.match(seg) and not seg.endswith("?")
                            for seg in r.pattern.strip("/").split("/")):
            continue
        out.append((r, _generate_path(r.pattern, {})))
    return out


# ---- entity heads ---------------------------------------------------------------------------
# What api/entity_head.py hands render_head for an entity route's id. Defined here, not there,
# so this renderer stays free of the database layer that module reads through.


@dataclass(frozen=True)
class EntityHead:
    title: str
    description: str
    canonical_path: str  # with a query where the path alone is something else's (/buses)
    jsonld: dict
    # Optional prerendered body for the page (HTML the builder has already escaped), written
    # into the .prerender block in place of the route's heading and description; the site nav
    # still follows it. A page with live numbers (/starlink, api/starlink_head.py) sets it so
    # what a crawler reads in the body is what the head and the JSON-LD say.
    body: str | None = None
    # Its own share card (api/share_card.py), served at CARD_PREFIX + canonical_path + ".png" by
    # api/routers/share.py; without one the page previews the site's og.png.
    card: share_card.Card | None = None
    # What the page calls what it is about, for its heading (api/first_paint.py).
    name: str | None = None


@dataclass(frozen=True)
class Moved:
    """The id was merged into another entity: a permanent redirect to the survivor's path."""
    path: str


class _NotFound:
    def __repr__(self) -> str:
        return "NOT_FOUND"


NOT_FOUND = _NotFound()

Entity = EntityHead | Moved | _NotFound | None


def jsonld_script(data: dict) -> str:
    """A <script type="application/ld+json"> whose content cannot end the element early."""
    body = (json.dumps(data, ensure_ascii=False, separators=(",", ":"))
            .replace("<", "\\u003c").replace(">", "\\u003e").replace("&", "\\u0026"))
    return f'<script type="application/ld+json" data-entity>{body}</script>'


# ---- head rewriting -------------------------------------------------------------------------

_TITLE = re.compile(r"<title>.*?</title>", re.S)
_CANONICAL = re.compile(r'<link\s+rel="canonical"[^>]*>\s*', re.S)
_ROBOTS = re.compile(r'<meta\s+name="robots"[^>]*data-route-meta[^>]*>\s*', re.S)


def _meta_re(attr: str, key: str) -> re.Pattern[str]:
    return re.compile(rf'(<meta\s+{attr}="{re.escape(key)}"\s+content=")[^"]*(")', re.S)


_META = {
    "description": _meta_re("name", "description"),
    "twitter:title": _meta_re("name", "twitter:title"),
    "twitter:description": _meta_re("name", "twitter:description"),
    "og:title": _meta_re("property", "og:title"),
    "og:description": _meta_re("property", "og:description"),
    "og:url": _meta_re("property", "og:url"),
    "og:image": _meta_re("property", "og:image"),
    "og:image:alt": _meta_re("property", "og:image:alt"),
    "twitter:image": _meta_re("name", "twitter:image"),
    "twitter:image:alt": _meta_re("name", "twitter:image:alt"),
}
CARD_PREFIX = "/og"


def card_path(entity: EntityHead) -> str:
    """Where the entity's share card is, with its version, so that a changed card is fetched."""
    path, _, query = entity.canonical_path.partition("?")
    return (f"{CARD_PREFIX}{path}.png?" + (f"{query}&" if query else "")
            + f"v={share_card.version(entity.card)}")


_OG_URL_TAG = re.compile(r'<meta\s+property="og:url"[^>]*>\s*', re.S)


def _set(shell: str, key: str, value: str) -> str:
    return _META[key].sub(lambda m: m.group(1) + html.escape(value, quote=True) + m.group(2), shell)


def render_head(
    shell: str, path: str, query_string: str = "", routes: Routes | None = None,
    entity: Entity = None,
) -> tuple[str, int]:
    """The shell with its head rewritten for ``path``: (html, status).

    A matched route gets its title, description, canonical and social tags. An unmatched path
    gets the not-found title and description, no canonical, no og:url, a ``noindex`` and a 404.

    ``entity`` is what api/entity_head.py found for an entity route's id, if anything: an
    EntityHead replaces the route's title and description with the entity's own, pins the
    canonical to the entity's path, adds its JSON-LD and names its share card; NOT_FOUND serves the not-found head
    with a 404, as for an unmatched path. Either way the canonical link (or the robots tag)
    carries ``data-entity`` set to the requested path, with the query parameters that pick the
    entity, which tells the client (web/src/seo.ts)
    that this head was written for that location, so it leaves the head alone until the user
    navigates elsewhere. None keeps the route's head, and so does Moved, which the caller
    answers with a redirect before rendering anything (api/main.py).
    """
    if routes is None:
        routes = load_routes()
    m = match(routes, path)
    if m is None:
        return _not_found(shell, routes), 404
    # the path as the browser's location.pathname spells it, which the client compares
    written_for = quote(path, safe=PATH_SAFE + "/")
    if kept := kept_params(m, query_string):
        written_for += f"?{urlencode(kept)}"
    marker = f' data-entity="{html.escape(written_for, quote=True)}"'
    if entity is NOT_FOUND:
        return _not_found(shell, routes, marker=marker), 404

    if isinstance(entity, EntityHead):
        title, description = entity.title, entity.description
    else:
        entity = None
        title, description = m.route.title, m.route.description
    out = _apply_text(shell, title, description)
    out = _fill_root(out, routes, title, description,
                     inner=entity.body if entity is not None else None)
    out = _ROBOTS.sub("", out)
    if m.route.noindex:
        # a matched route the table keeps out of the index: served, but with no canonical and
        # the robots tag, as the client does for the same entry
        out = _CANONICAL.sub("", out)
        out = _OG_URL_TAG.sub("", out)
        out = out.replace(
            "</head>", '<meta name="robots" content="noindex" data-route-meta />\n  </head>', 1
        )
        return out, 200
    if entity is not None:
        canonical = routes.origin + entity.canonical_path
    else:
        canonical = canonical_for(routes, m, query_string)
        marker = ""
    esc = html.escape(canonical, quote=True)
    out = _CANONICAL.sub(f'<link rel="canonical" href="{esc}"{marker} />\n    ', out, count=1)
    out = _set(out, "og:url", canonical)
    if entity is not None:
        out = out.replace("</head>", f"{jsonld_script(entity.jsonld)}\n  </head>", 1)
        if entity.card is not None:
            image, alt = routes.origin + card_path(entity), share_card.alt(entity.card)
            for tag in ("og:image", "twitter:image"):
                out = _set(_set(out, tag, image), f"{tag}:alt", alt)
    return out, 200


def _not_found(shell: str, routes: Routes, marker: str = "") -> str:
    nf = routes.not_found
    title = nf.title if nf else f"Page not found · {routes.site_name}"
    desc = nf.description if nf else "Nothing resolves at this address."
    out = _apply_text(shell, title, desc)
    out = _fill_root(out, routes, title, desc)
    out = _CANONICAL.sub("", out)
    out = _OG_URL_TAG.sub("", out)
    out = _ROBOTS.sub("", out)
    return out.replace(
        "</head>", f'<meta name="robots" content="noindex" data-route-meta{marker} />\n  </head>', 1
    )


def _apply_text(shell: str, title: str, description: str) -> str:
    out = _TITLE.sub(lambda _m: f"<title>{html.escape(title)}</title>", shell, count=1)
    out = _set(out, "description", description)
    out = _set(out, "og:title", title)
    out = _set(out, "og:description", description)
    out = _set(out, "twitter:title", title)
    out = _set(out, "twitter:description", description)
    return out


# ---- body prerendering ----------------------------------------------------------------------
# Crawlers that run no script (most AI crawlers, link unfurlers, plain HTTP readers) saw an empty
# <div id="root">. It is filled with the route's heading, its description and a link to every
# indexable section. Where the app will run, the shell hides it (index.html) and the drawn page
# takes its place (api/first_paint.py), so people never see it; what a crawler reads is
# what the route's head already says, so the two never disagree.

_ROOT_DIV = re.compile(
    r'<div id="root"(?P<attrs>[^>]*)>\s*(?:<div class="prerender">.*?<!-- /prerender --></div>)?'
    r"\s*</div>",
    re.S,
)


def _heading(routes: Routes, title: str) -> str:
    suffix = f" · {routes.site_name}"
    return title[: -len(suffix)] if title.endswith(suffix) else title


def _fill_root(shell: str, routes: Routes, title: str, description: str,
               inner: str | None = None) -> str:
    """Fill #root with the heading and description (or ``inner``, prerendered HTML the caller
    has already escaped) and the site nav."""
    links = []
    for r in routes.routes:
        # a route that needs an id has no page of its own to link to
        if r.noindex or any(_PARAM.match(seg) and not seg.endswith("?")
                            for seg in r.pattern.strip("/").split("/")):
            continue
        path = _generate_path(r.pattern, {})
        label = "Overview" if path == "/" else _heading(routes, r.title)
        links.append(f'<li><a href="{html.escape(path, quote=True)}">{html.escape(label)}</a></li>')
    if inner is None:
        inner = (f"<h1>{html.escape(_heading(routes, title))}</h1>"
                 f"<p>{html.escape(description)}</p>")
    nav = (f'<nav aria-label="{html.escape(routes.site_name, quote=True)}">'
           f'<ul>{"".join(links)}</ul></nav>')
    block = ('<div id="root"{attrs}><div class="prerender">' + inner + nav
             + "<!-- /prerender --></div></div>")
    return _ROOT_DIV.sub(lambda m: block.replace("{attrs}", m.group("attrs"), 1), shell, count=1)
