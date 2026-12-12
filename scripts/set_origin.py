"""Switch the app's public origin in one command: python scripts/set_origin.py https://new.domain

The origin lives in ``web/public/seo-routes.json`` (``site.origin``): the server-written head
(api/seo.py), the client-side head (web/src/seo.ts) and the app-served sitemap all read it from
there. The static shell, ``web/index.html``, carries hand-copied duplicates of it (canonical,
og:url, og:image, twitter:image and the JSON-LD ids and URLs) because crawlers read that file
before any script runs. This rewrites every copy in both files at once and then checks that no
other absolute URL under web/ or api/ names the old host; tests/test_origin.py runs the same
check on every CI run, so a copy added later cannot drift.

The author entity, https://vibcreates.com/#vib, is not the app's origin and is never rewritten.

``--check`` changes nothing: it prints the current origin and exits 1 if any copy disagrees.
"""

from __future__ import annotations

import argparse
import json
import pathlib
import re
import sys
from urllib.parse import urlsplit

ROOT = pathlib.Path(__file__).resolve().parent.parent
ROUTES_FILE = ROOT / "web" / "public" / "seo-routes.json"
# the files that hold copies of the origin; seo-routes.json is the source, index.html the shell
ORIGIN_FILES = (ROUTES_FILE, ROOT / "web" / "index.html")
# where a stray copy could hide: the SPA source, its static files and the API
SCAN_DIRS = (ROOT / "web" / "src", ROOT / "web" / "public", ROOT / "api")
SCAN_FILES = (ROOT / "web" / "index.html",)
SCAN_SUFFIXES = {".ts", ".tsx", ".js", ".json", ".html", ".py", ".css", ".txt", ".svg", ".xml"}
# The person behind the site: a separate entity on its own domain, the same before and after a
# move. Absolute URLs on this domain are allowed only in these forms.
AUTHOR_URLS = ("https://vibcreates.com", "https://vibcreates.com/", "https://vibcreates.com/#vib")
AUTHOR_DOMAIN = "vibcreates.com"

_URL = re.compile(r"https?://[A-Za-z0-9.-]+(?::\d+)?[^\s\"'<>`)]*")


def current_origin() -> str:
    return json.loads(ROUTES_FILE.read_text(encoding="utf-8"))["site"]["origin"].rstrip("/")


def normalise(origin: str) -> str:
    """``https://host`` with no path, query, fragment or trailing slash, or ValueError."""
    parts = urlsplit(origin.strip())
    if parts.scheme != "https" or not parts.hostname:
        raise ValueError(f"origin must be https://<host>: {origin!r}")
    if parts.path not in ("", "/") or parts.query or parts.fragment or parts.username:
        raise ValueError(f"origin must be scheme and host only: {origin!r}")
    host = parts.hostname.lower()
    if not re.fullmatch(r"[a-z0-9]([a-z0-9-]*[a-z0-9])?(\.[a-z0-9]([a-z0-9-]*[a-z0-9])?)+", host):
        raise ValueError(f"not a host name: {host!r}")
    return f"https://{host}" + (f":{parts.port}" if parts.port else "")


def _scanned_files():
    yield from SCAN_FILES
    for d in SCAN_DIRS:
        for p in sorted(d.rglob("*")):
            if p.is_file() and p.suffix in SCAN_SUFFIXES and "__pycache__" not in p.parts:
                yield p


def stray_urls(origin: str) -> list[tuple[str, str]]:
    """(file, url) for every absolute URL under web/ and api/ that names a host of ours but
    does not start with ``origin``: a copy of an old origin, an http:// copy of this one, or a
    subdomain of the author's domain that is not the origin. Third-party URLs are not ours and
    are left alone."""
    origin_host = urlsplit(origin).hostname
    out: list[tuple[str, str]] = []
    for path in _scanned_files():
        text = path.read_text(encoding="utf-8", errors="replace")
        for url in _URL.findall(text):
            host = (urlsplit(url).hostname or "").lower()
            ours = host in (origin_host, AUTHOR_DOMAIN) or host.endswith("." + AUTHOR_DOMAIN)
            if not ours:
                continue
            if url in AUTHOR_URLS:
                continue
            if url == origin or url.startswith(origin + "/") or url.startswith(origin + "?"):
                continue
            out.append((str(path.relative_to(ROOT)), url))
    return out


def rewrite(old: str, new: str) -> dict[str, int]:
    """Replace every copy of ``old`` with ``new`` in the origin files: {file: replacements}."""
    pattern = re.compile(re.escape(old) + r"(?=[/\"'?#<\s]|$)")
    counts: dict[str, int] = {}
    for path in ORIGIN_FILES:
        text = path.read_text(encoding="utf-8")
        updated, n = pattern.subn(new, text)
        if n:
            path.write_text(updated, encoding="utf-8")
        counts[str(path.relative_to(ROOT))] = n
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("origin", nargs="?", help="the new origin, e.g. https://orbitcensus.org")
    parser.add_argument("--check", action="store_true", help="verify only; change nothing")
    args = parser.parse_args(argv)

    old = current_origin()
    if args.check or not args.origin:
        stray = stray_urls(old)
        print(f"origin: {old}")
        for file, url in stray:
            print(f"  disagrees: {file}: {url}")
        return 1 if stray else 0

    try:
        new = normalise(args.origin)
    except ValueError as exc:
        print(exc, file=sys.stderr)
        return 2
    if new == old:
        print(f"origin is already {old}; nothing to do")
        return 0
    counts = rewrite(old, new)
    for file, n in counts.items():
        print(f"{file}: {n} replaced")
    stray = stray_urls(new)
    for file, url in stray:
        print(f"  still disagrees: {file}: {url}", file=sys.stderr)
    if stray:
        return 1
    print(f"origin: {old} -> {new}. Rebuild the image so web/dist carries it "
          "(docker compose up -d --build oei-api).")
    return 0


if __name__ == "__main__":
    sys.exit(main())
