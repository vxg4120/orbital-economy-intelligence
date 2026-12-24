"""GET /og/{page}.png -- the picture a shared link to that page previews with.

``page`` is the page's own path (/og/resolver/25544.png for /resolver/25544). The card is the one
in the page's head (api/entity_head.py), so it costs a database read only when the page has not
been asked for lately, and it is drawn on request (api/share_card.py). The head names it with
``?v=`` and the card's version, which changes when the card would look different; anything may
therefore keep a copy for a day.
"""

from __future__ import annotations

import functools
import threading
from collections import OrderedDict
from urllib.parse import urlsplit

import anyio
import anyio.to_thread
from anyio.lowlevel import RunVar
from fastapi import APIRouter, Request, Response
from fastapi.responses import RedirectResponse

from api import entity_head, seo, share_card

router = APIRouter(include_in_schema=False)

# Drawing one takes some 100 ms of a core. Two at a time leaves the rest of the machine to the
# pages while a crawler sweeps the cards, and gives up no threads the JSON endpoints use.
_THREADS = 2
_limiter: RunVar[anyio.CapacityLimiter] = RunVar("oei_share_limiter")


@functools.cache
def _routes() -> seo.Routes:
    return seo.load_routes()


class _Recent:
    """The last few cards drawn: one share is fetched by several scrapers within seconds."""

    def __init__(self, max_entries: int = 64):
        self._max = max_entries
        self._items: OrderedDict[str, bytes] = OrderedDict()
        self._lock = threading.Lock()

    def get(self, key: str) -> bytes | None:
        with self._lock:
            png = self._items.get(key)
            if png is not None:
                self._items.move_to_end(key)
            return png

    def put(self, key: str, png: bytes) -> None:
        with self._lock:
            self._items[key] = png
            while len(self._items) > self._max:
                self._items.popitem(last=False)

    def clear(self) -> None:
        with self._lock:
            self._items.clear()


recent = _Recent()


def _missing() -> Response:
    return Response("no such page\n", status_code=404, media_type="text/plain",
                    headers={"cache-control": "public, max-age=300"})


def _card(page: str, query: str, if_none_match: str | None) -> Response:
    routes = _routes()
    m = seo.match(routes, "/" + page)
    if m is None:
        return _missing()
    entity = entity_head.lookup(m.route.pattern, entity_head.named(m, query), routes.origin,
                                routes.site_name)
    if entity is seo.NOT_FOUND:
        return _missing()
    if isinstance(entity, seo.Moved):
        return RedirectResponse(f"{seo.CARD_PREFIX}{entity.path}.png", status_code=301)
    if entity is None or entity.card is None:
        # a page without a card of its own, or a database that could not be asked: the site's
        # card, and nobody should remember it
        return RedirectResponse("/og.png", status_code=302, headers={"cache-control": "no-store"})
    version = share_card.version(entity.card)
    headers = {"cache-control": "public, max-age=86400", "etag": f'"{version}"'}
    if if_none_match and version in if_none_match:
        return Response(status_code=304, headers=headers)
    png = recent.get(version)
    if png is None:
        png = share_card.draw(entity.card, urlsplit(routes.origin).netloc)
        recent.put(version, png)
    return Response(png, media_type="image/png", headers=headers)


@router.api_route(seo.CARD_PREFIX + "/{page:path}.png", methods=["GET", "HEAD"])
async def page_card(page: str, request: Request) -> Response:
    try:
        limiter = _limiter.get()
    except LookupError:
        limiter = anyio.CapacityLimiter(_THREADS)
        _limiter.set(limiter)
    return await anyio.to_thread.run_sync(
        _card, page, request.url.query, request.headers.get("if-none-match"), limiter=limiter
    )
