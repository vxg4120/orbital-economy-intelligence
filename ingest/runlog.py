"""The politeness/ledger core. Every network pull in ingest/ goes through here.

`polite_get` is the single choke point: it checks the `ingest_run` ledger for a recent
successful pull of the same source+endpoint and skips (logging `skipped_fresh`) if one exists
within `min_interval`. Otherwise it performs the HTTP GET, tags the ingest_run row it created
with the response so the caller can finish the run once it knows how many rows it landed.

Callers are responsible for calling `finish_run(..., status="ok")` once they've parsed and
landed the payload — `polite_get` only owns the fetch, the skip check, and the error path.
"""

import datetime as dt
import time

import requests

USER_AGENT = "orbital-economy-intelligence/0.1 (portfolio project; polite; contact in repo)"
TIMEOUT_S = 120
# A host that does not accept the connection within this is down; waiting the full read timeout
# for it made each failed attempt cost two minutes.
CONNECT_TIMEOUT_S = 30

# A server error, a refused or dropped connection (including one dropped partway through the
# body) or a timeout is retried twice within the same run, after these waits. On 2026-11-13 at 19:11 UTC CelesTrak answered 500 to the GP and SupGP pulls, which had
# one attempt each, so the night's element sets were lost and an alert went out; the same URL
# answered 200 when checked 40 minutes later. A 4xx is never retried: CelesTrak answers 403 to a
# client it has blocked for pulling too often, and asking again would only extend the block.
RETRY_STATUSES = frozenset({500, 502, 503, 504})
RETRY_WAITS_S = (30, 120)
# ChunkedEncodingError is a connection reset partway through the body, the likeliest failure for
# the large GP, SATCAT and GCAT downloads; it is not a ConnectionError subclass.
_RETRY_ERRORS = (
    requests.ConnectionError,
    requests.Timeout,
    requests.exceptions.ChunkedEncodingError,
)
_sleep = time.sleep  # the tests record the waits instead of sleeping

# The interval for a feed that refreshes once a day. The nightly runs at 07:10 and 19:10 UTC and
# fresh_within counts from the last pull's finished_at, so a 24-hour interval left the same slot
# the next day "fresh" by the seconds the download took: satcat and GCAT refreshed every 36 hours
# (every third slot) until 2026-10-11. Anything between one slot (12 hours) and a day works;
# 20 hours leaves room for a late or slow run on either side.
DAILY = dt.timedelta(hours=20)

# A host that hangs costs a request its whole timeout, where one that refuses it costs nothing. The
# two FCC batches ask for one filing after another, so with their portal hanging they could hold the
# nightly, and the ExoDossier refresh behind it, for three and a half hours. A batch gives up on its
# host once the requests that failed have taken this long together.
MAX_LOST_S = 600
clock = time.monotonic  # the tests move it by hand

# A whole catalog grows by a few objects a day and hardly ever shrinks, so an answer this much
# smaller than the last good one was cut short, not edited at the source.
MAX_SHRINK = 0.05
# `ingest_all.py --accept-shrink` sets this, for the day a source really does drop that much.
accept_shrink = False


def start_run(conn, source: str, endpoint: str) -> int:
    """Open a new ingest_run row and return its id. Caller must eventually finish_run() it."""
    with conn.cursor() as cur:
        cur.execute(
            "INSERT INTO ingest_run (source, endpoint, started_at) "
            "VALUES (%s, %s, now()) RETURNING ingest_run_id",
            (source, endpoint),
        )
        run_id = cur.fetchone()[0]
    conn.commit()
    return run_id


def finish_run(
    conn,
    run_id: int,
    rows: int,
    bytes_dl: int,
    status: str,
    notes: str | None = None,
) -> None:
    """Close out an ingest_run row with its final outcome."""
    with conn.cursor() as cur:
        cur.execute(
            "UPDATE ingest_run SET finished_at = now(), rows_ingested = %s, "
            "bytes_downloaded = %s, status = %s, notes = %s WHERE ingest_run_id = %s",
            (rows, bytes_dl, status, notes, run_id),
        )
    conn.commit()


def fresh_within(conn, source: str, endpoint: str, interval: dt.timedelta) -> bool:
    """True if an `ok` run for this source+endpoint finished within `interval` of now."""
    with conn.cursor() as cur:
        cur.execute(
            "SELECT 1 FROM ingest_run WHERE source = %s AND endpoint = %s AND status = 'ok' "
            "AND finished_at >= now() - %s LIMIT 1",
            (source, endpoint, interval),
        )
        return cur.fetchone() is not None


def check_snapshot(conn, source: str, endpoint: str, rows: int) -> None:
    """Raise ValueError unless `rows` usable rows can be a whole snapshot of source+endpoint.

    A 200 answer proves nothing: an empty body and a file cut short arrive as 200 too. Landed as
    the newest ok run, such a file closes every claim its missing rows made, and the freshness
    gate then keeps the next slot from asking again. A loader calls this once it has read the
    rows and before it lands any, inside the try that closes the run `error`; whether the answer
    is a catalog file at all is for the loader to say, since only it knows the format.

    The size to compare with is the last ok run of the same endpoint that had rows: GP groups
    differ in size, and an ok run with none is what an empty answer left behind before 2026-12.
    """
    if not rows:
        raise ValueError("the answer holds no rows")
    with conn.cursor() as cur:
        cur.execute(
            "SELECT rows_ingested FROM ingest_run WHERE source = %s AND endpoint = %s "
            "AND status = 'ok' AND rows_ingested > 0 ORDER BY ingest_run_id DESC LIMIT 1",
            (source, endpoint),
        )
        last = cur.fetchone()
    if last is None or accept_shrink or rows >= last[0] * (1 - MAX_SHRINK):
        return
    raise ValueError(
        f"{rows} rows, against {last[0]} in the last good pull. That looks like a file cut short, "
        "so nothing was landed. If the catalog really did shrink, run ingest_all.py with "
        "--source and --accept-shrink"
    )


def polite_get(
    conn,
    source: str,
    endpoint: str,
    url: str,
    min_interval: dt.timedelta,
    **requests_kwargs,
):
    """GET `url`, but only if the source+endpoint pull isn't fresh.

    Returns the `requests.Response` on success, tagged with `.oei_run_id` (the ingest_run row
    this pull opened, which the caller finishes with the real row count), `.oei_bytes` (bytes
    downloaded) and `.oei_retries` (what each failed attempt hit, empty when the first one
    worked). Returns None if a fresh `ok` run already exists (a `skipped_fresh` row is logged
    for visibility, but no HTTP call is made). A server error or a connection failure is
    retried after each of RETRY_WAITS_S, all within the one run row; when the last attempt
    fails too, or on any other HTTP error, it raises and logs an `error` row.
    """
    parts = polite_get_parts(conn, source, endpoint, [url], min_interval, **requests_kwargs)
    return None if parts is None else parts[0]


def polite_get_parts(
    conn,
    source: str,
    endpoint: str,
    urls: list[str] | tuple[str, ...],
    min_interval: dt.timedelta,
    **requests_kwargs,
):
    """polite_get for a source that publishes one snapshot as several files, fetched in order
    under one ingest_run row, so the readers that take the newest run see all of it.

    GCAT has served its S catalog this way since the US catalog passed NORAD 99999 in July
    2026: satcat.tsv stops at S69999 and satcat100k.tsv holds S100000 onward. Returns the
    responses in `urls` order, each tagged like polite_get's (the shared `.oei_run_id`, its own
    `.oei_bytes` and `.oei_retries`), or None when the endpoint is fresh. Each part gets its own
    retries. When one part fails the run closes `error` and nothing is returned, so a caller
    can never land a partial snapshot; with more than one URL the error row names the part, and
    its byte count is what the earlier parts downloaded.
    """
    if fresh_within(conn, source, endpoint, min_interval):
        run_id = start_run(conn, source, endpoint)
        finish_run(conn, run_id, rows=0, bytes_dl=0, status="skipped_fresh")
        return None

    run_id = start_run(conn, source, endpoint)
    headers = dict(requests_kwargs.pop("headers", None) or {})
    headers.setdefault("User-Agent", USER_AGENT)
    parts = []
    for url in urls:
        retries: list[str] = []
        try:
            response = _get_with_retries(source, endpoint, url, headers, retries, requests_kwargs)
        except requests.RequestException as exc:
            note = str(exc)
            if retries:
                note = f"after {len(retries)} retries ({', '.join(retries)}): {note}"
            if len(urls) > 1:
                note = f"{url}: {note}"
            finish_run(
                conn, run_id, rows=0, bytes_dl=sum(p.oei_bytes for p in parts),
                status="error", notes=note[:2000],
            )
            raise
        response.oei_run_id = run_id
        response.oei_bytes = len(response.content)
        response.oei_retries = retries
        parts.append(response)
    return parts


def _get_with_retries(source, endpoint, url, headers, retries, requests_kwargs):
    """One GET with the retry policy above. Each failed attempt is appended to `retries`, which
    the caller reads for the error note when the last attempt fails too."""
    for wait in (*RETRY_WAITS_S, None):
        try:
            response = requests.get(
                url, timeout=(CONNECT_TIMEOUT_S, TIMEOUT_S), headers=headers, **requests_kwargs
            )
        except _RETRY_ERRORS as exc:
            if wait is None:
                raise
            retries.append(type(exc).__name__)
        else:
            if response.status_code not in RETRY_STATUSES or wait is None:
                response.raise_for_status()
                return response
            retries.append(f"HTTP {response.status_code}")
        print(f"[{source}] {endpoint}: {retries[-1]}, retrying in {wait}s", flush=True)
        _sleep(wait)
    raise AssertionError("unreachable: the last attempt returns or raises")
