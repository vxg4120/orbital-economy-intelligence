"""The nights the graph build kept (api/nights.py): GET /api/nights, GET /api/nights/{night} and
GET /changes.xml, the last ones as a feed.

The feed stands at the root rather than under /api, before the SPA's catch-all. It and the list in
the body of /changes (api/nights_head.py) are written on the timer of api/cache.py.
"""

import datetime as dt
import functools
import hashlib
import logging
from typing import Annotated, Any, NamedTuple

import psycopg
from fastapi import APIRouter, Depends, HTTPException, Query, Request, Response

from api import cache, nights, seo
from api.deps import get_db, optional_db

log = logging.getLogger(__name__)

router = APIRouter(tags=["changes"])
feed = APIRouter(tags=["changes"])


@router.get("/nights")
def list_nights(
    limit: Annotated[int, Query(ge=1, le=100)] = nights.FEED_NIGHTS,
    offset: Annotated[int, Query(ge=0, le=1_000_000)] = 0,
    db=Depends(get_db),
):
    """The nights that were kept, newest first, each with the size of its four groups."""
    return nights.list_nights(db, limit, offset)


@router.get("/nights/{night}")
def get_night(night: dt.date, db=Depends(get_db)):
    """One night with all its rows, in the form of /api/changes, and the days of its neighbours."""
    row = db.execute(nights.NIGHT_SQL, (night,)).fetchone()
    if row is None:
        raise HTTPException(status_code=404, detail="no such night")
    return row["changes"] | {k: row[k] for k in ("told_at", "earlier", "later")}


# ---- written ahead -------------------------------------------------------------------------------


class Written(NamedTuple):
    feed: bytes
    version: str
    newest: list[dict[str, Any]]  # the first page of /api/nights


@functools.cache
def routes() -> seo.Routes:
    return seo.load_routes()


def _write(db: psycopg.Connection) -> Written:
    text = nights.render_feed(nights.last_nights(db), routes())
    return Written(text, hashlib.sha256(text).hexdigest()[:16], nights.list_nights(db)["rows"])


written = cache.register("nights", _write)


@feed.api_route(nights.FEED_PATH, methods=["GET", "HEAD"], include_in_schema=False)
def get_feed(request: Request, db=Depends(optional_db)):
    """A reader asks every hour or so for what changes twice a day at most: it is told so in a
    line."""
    try:
        text, version, _ = written.get(db)
    except psycopg.Error as exc:
        log.warning("the kept nights could not be read (%s)", exc)
        return Response(status_code=503, headers={"retry-after": "600", "cache-control": "no-store"})
    headers = {"cache-control": "public, max-age=1800", "etag": f'"{version}"'}
    # the proxy adds how it packed the file to the version it sends on, so it need not be all of it
    if version in request.headers.get("if-none-match", ""):
        return Response(status_code=304, headers=headers)
    return Response(text, media_type="application/atom+xml", headers=headers)
