"""GET /sitemap.xml and, past api.sitemap.CHUNK URLs, the numbered parts it indexes.

Mounted at the root rather than under /api, before the SPA's catch-all, so a crawler gets XML
and never the shell. The XML itself is built in api/sitemap.py.
"""

import functools

from fastapi import APIRouter, Depends, HTTPException, Response

from api import seo, sitemap
from api.deps import optional_db

router = APIRouter(tags=["seo"])

_HEADERS = {"cache-control": "public, max-age=3600"}


@functools.cache
def _routes() -> seo.Routes:
    return seo.load_routes()


def _xml(body: str | None) -> Response:
    if body is None:
        raise HTTPException(status_code=404, detail="no such sitemap")
    return Response(body, media_type="application/xml; charset=utf-8", headers=_HEADERS)


# HEAD too: validators, uptime checks and some crawlers probe with it, and Caddy's literal
# answered it before the app took the path over
@router.api_route("/sitemap.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_xml(db=Depends(optional_db)):
    routes = _routes()
    return _xml(sitemap.render(routes, sitemap.entries(routes, db)))


@router.api_route("/sitemap-{part}.xml", methods=["GET", "HEAD"], include_in_schema=False)
def sitemap_part(part: str, db=Depends(optional_db)):
    # a crawler's /sitemap-x.xml is a missing file (404), not a malformed request (422)
    if not part.isascii() or not part.isdigit() or len(part) > 6:
        raise HTTPException(status_code=404, detail="no such sitemap")
    routes = _routes()
    return _xml(sitemap.render(routes, sitemap.entries(routes, db), int(part)))
