"""Request-scoped database dependencies.

Yields a psycopg connection from the existing ``common.db.get_conn`` helper, configured for this
API's needs: rows as dicts (so routers read columns by name) and the transaction marked READ ONLY
so the read-only contract is enforced by Postgres itself, not just by convention. The connection
is closed (rolling back its read-only transaction) when the request finishes.
"""

import inspect
from collections.abc import Iterator

import psycopg
from fastapi import Request
from psycopg.rows import dict_row

from api import cache
from common.db import get_conn


def get_db() -> Iterator[psycopg.Connection]:
    conn = get_conn()
    try:
        conn.row_factory = dict_row
        # Applied to the transaction the first SELECT opens; belt-and-suspenders against writes.
        conn.read_only = True
        yield conn
    finally:
        conn.close()


def optional_db(request: Request) -> Iterator[psycopg.Connection | None]:
    """The connection for a route that only reads a warm cache (api/cache.py), or None.

    With the cache on, WarmCache.get never reads the request's connection, so none is opened: a
    warm payload costs no connect and is still served while the database restarts. With the cache
    off (under pytest) the route computes on this connection, so it is the one get_db would give,
    a dependency override included: the endpoint tests plant their rows through one, and a route
    that ignored it would read the real database instead. None too when no connection can be
    opened (api.sitemap.entries then serves what it can rather than a 500).
    """
    if cache.is_enabled():
        yield None
        return
    source = request.app.dependency_overrides.get(get_db, get_db)()
    if not inspect.isgenerator(source):  # an override that returns the connection itself
        yield source
        return
    try:
        conn = next(source)
    except psycopg.OperationalError:
        yield None
        return
    try:
        yield conn
    finally:
        source.close()


def get_write_db() -> Iterator[psycopg.Connection]:
    """A SEPARATE writable connection for the single mutating route (the gold-verdict write).

    Kept apart from ``get_db`` on purpose: the read-only contract on every other endpoint must never
    be weakened to accommodate the one writer. The route owns the commit; on any unhandled error the
    open transaction is rolled back as the connection closes, so a failed write is never half-applied.
    """
    conn = get_conn()
    try:
        conn.row_factory = dict_row
        yield conn
    finally:
        conn.close()
