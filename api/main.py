"""FastAPI application entrypoint. ``uvicorn api.main:app`` / ``TestClient(app)``.

Wires the per-domain routers under ``/api`` and, when a built SPA exists at ``web/dist``, serves
it statically at ``/`` for single-process demo mode. The static mount is added AFTER the API
routers so ``/api/*`` always wins the route match (the SPA only catches everything else).
"""

import contextlib
import pathlib

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from api import cache
from api.routers import (
    audit,
    buses,
    changes,
    conflicts,
    congestion,
    environment,
    filings,
    nights,
    operators,
    reachability,
    reentries,
    review,
    satellites,
    share,
    sitemap,
    starlink,
    stats,
    stories,
)


@contextlib.asynccontextmanager
async def _lifespan(_app: FastAPI):
    """Start the background refreshers for the whole-catalog aggregates (see api.cache).

    Each runs on its own daemon thread, so startup is never delayed by a first compute and the
    process still exits cleanly. Under pytest the caches are disabled by an autouse fixture, so
    the threads idle without affecting what the endpoint tests observe.
    """
    cache.start_all()
    yield


app = FastAPI(
    title="Orbital Economy Terminal API",
    description=(
        "JSON API over the satellite identity graph and fact layer. Every GET is read-only and "
        "parameterized; the one write, the token-guarded review verdict, is documented in "
        "api/routers/review.py."
    ),
    version="1.0.0",
    lifespan=_lifespan,
)

# Same policy as ExoDossier: any origin may read the catalog (GET only, no credentials), so a
# third-party page or agent that reads exo's API can read this one the same way.
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["GET", "OPTIONS"],
    allow_headers=["*"],
)


class HeadAsGet:
    """Answer HEAD on /api/ as GET would be answered, without the body.

    The API routes accept only GET, so HEAD fell through to the SPA's catch-all below, which 404s
    every /api/ path: an uptime monitor that probes /api/health with HEAD, as many do, saw a site
    that was down. The route runs as for GET and the server drops the body, because the scope it
    holds still says HEAD.
    """

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if (
            scope["type"] == "http"
            and scope["method"] == "HEAD"
            and scope["path"].startswith("/api/")
        ):
            scope = {**scope, "method": "GET"}
        await self.app(scope, receive, send)


app.add_middleware(HeadAsGet)

app.include_router(stats.router, prefix="/api")
app.include_router(satellites.router, prefix="/api")
app.include_router(conflicts.router, prefix="/api")
app.include_router(operators.router, prefix="/api")
app.include_router(buses.router, prefix="/api")
app.include_router(congestion.router, prefix="/api")
app.include_router(review.router, prefix="/api")
app.include_router(audit.router, prefix="/api")
app.include_router(reachability.router, prefix="/api")
app.include_router(filings.router, prefix="/api")
app.include_router(environment.router, prefix="/api")
app.include_router(stories.router, prefix="/api")
app.include_router(changes.router, prefix="/api")
app.include_router(starlink.router, prefix="/api")
app.include_router(reentries.router, prefix="/api")
app.include_router(nights.router, prefix="/api")
# /sitemap.xml at the root, before the SPA's catch-all below (the XML is built from the route
# table's origin, so a domain move cannot leave stale <loc>s behind), /changes.xml, and the pages'
# share cards
app.include_router(sitemap.router)
app.include_router(nights.feed)
app.include_router(share.router)


@app.get("/api/health", tags=["health"])
def health():
    """Liveness for uptime checks: the process is up and routing. It deliberately does not touch
    the database, so a probe stays cheap and a slow query can never make the service look down.
    Mirrors exodossier's /api/health so one monitor config covers both apps."""
    return {"status": "ok", "service": "oei-api"}


_WEB_DIST = pathlib.Path(__file__).resolve().parent.parent / "web" / "dist"
if (_WEB_DIST / "index.html").exists():
    # Imported lazily so the API has no hard dependency on the SPA being built.
    from urllib.parse import quote, unquote

    from fastapi.responses import HTMLResponse, RedirectResponse
    from fastapi.staticfiles import StaticFiles
    from starlette.concurrency import run_in_threadpool

    from api import entity_head, first_paint, seo

    # The shell and the route table are read once: every fallback response is a rewrite of
    # the same string, and a deploy ships a new image rather than editing dist in place.
    _SHELL = (_WEB_DIST / "index.html").read_text(encoding="utf-8")
    _ROUTES = seo.load_routes()
    first_paint.pages()  # read now as well: it names the files of the same build

    class _SpaStaticFiles(StaticFiles):
        """StaticFiles that falls back to the SPA shell so deep links survive hard refresh.

        The fallback is not the shell verbatim: api.seo rewrites its head for the requested
        path (title, description, canonical, social tags), and a path no route matches gets a
        noindex and a real 404 while the SPA still renders its NotFound view. api.first_paint adds
        the page as it looks before the app is there.

        Unknown ``/api/*`` paths are exempt: they keep their real 404 (a JSON error) instead of
        being swallowed into the SPA shell, so a mistyped/removed endpoint surfaces as an error
        rather than a 200 HTML body the JSON client can't parse.
        """

        async def get_response(self, path, scope):
            from starlette.exceptions import HTTPException as StarletteHTTPException

            # ``path`` is relative to the mount ('/'), so /api/nope -> 'api/nope'.
            is_api = path == "api" or path.startswith("api/")
            # Starlette normalises the mount root to "." before this call, so without this GET /
            # was the one shell served verbatim from web/dist (its build-time head, no cache
            # header) rather than rendered like every other path
            if not is_api and path in ("", ".", "index.html"):
                return await self._shell("", scope)
            try:
                response = await super().get_response(path, scope)
            except StarletteHTTPException as exc:
                if is_api or exc.status_code != 404:
                    raise
                return await self._shell(path, scope)
            if response.status_code == 404 and not is_api:
                response = await self._shell(path, scope)
            return response

        @staticmethod
        async def _shell(path, scope):
            query = scope.get("query_string", b"").decode("latin-1")
            asked = scope["raw_path"].decode("latin-1")
            if [unquote(part) for part in asked.removesuffix("/").split("/")] != (
                    f"/{path}".rstrip("/").split("/")):
                # //operators/1, say, or /index.html: StaticFiles finds a page there, and the app
                # would not. ``path`` has no slash at its start, so this stays on the site.
                tidy = quote("/" + path, safe=seo.PATH_SAFE + "/")
                return RedirectResponse(tidy + (f"?{query}" if query else ""), status_code=308)
            # the deep link of a satellite, an operator, a maker or a bus gets that entity's own
            # head (one cached read, off the event loop); every other path, and any lookup the
            # database cannot answer, gets its route's head
            m = seo.match(_ROUTES, "/" + path)
            entity = None
            if m is not None:
                entity = await run_in_threadpool(
                    entity_head.lookup, m.route.pattern, entity_head.named(m, query),
                    _ROUTES.origin, _ROUTES.site_name,
                )
            if isinstance(entity, seo.Moved):
                # a satellite merged into another: its old URL keeps its standing on the survivor
                return RedirectResponse(entity.path + (f"?{query}" if query else ""), status_code=301)
            body, status = seo.render_head(_SHELL, "/" + path, query, _ROUTES, entity)
            if m is None:
                # the page that says there is nothing here names the address as the browser has it
                name = asked
            else:
                name = entity.name if isinstance(entity, seo.EntityHead) else None
            body = first_paint.add(body, m, query, name, found=entity is not seo.NOT_FOUND)
            # never heuristically cached: a deploy renames the hashed assets the shell loads
            return HTMLResponse(body, status_code=status, headers={"cache-control": "no-cache"})

    app.mount("/", _SpaStaticFiles(directory=str(_WEB_DIST), html=True), name="spa")
