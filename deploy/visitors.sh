#!/usr/bin/env bash
# Who came to the sites, from Caddy's own JSON access logs. Free, zero third parties, and it
# works before any analytics account exists. Run on the box:
#
#   /root/apps/space/deploy/visitors.sh            # last 7 days
#   /root/apps/space/deploy/visitors.sh 30         # last 30 days
#
# The logs live inside the caddy container's /data volume (landing.log, orbital.log, exo.log,
# 25MiB x5 rotation). This reads them through docker compose and summarizes with the host's
# python3: unique visitors (by IP), where they came from (referers), what they read (paths),
# and a human/bot split by user agent. A feed is asked for by programs, every hour or so and
# whoever reads it, so those requests have a line of their own and count as neither. IPs are
# shown so you can look a visitor up, but nothing here leaves the box.
set -uo pipefail
cd "$(dirname "$0")"
DAYS="${1:-7}"

# The program rides in -c via command substitution so the PIPE keeps stdin: a heredoc into
# `python3 -` would replace stdin and silently discard the piped log data (found the hard way).
# Rotated logs are GZIPPED: caddy's roll_gzip defaults on and the Caddyfile never turns it off,
# so the first roll leaves orbital-<ts>.log.gz next to orbital.log. A plain `cat` of *.log* would
# feed DEFLATE bytes to python3, and it would die on the first one. Decompress by extension.
docker compose exec -T caddy sh -c '
  if command -v gzip >/dev/null 2>&1; then UNZIP="gzip -cd"; else UNZIP=cat; fi
  for f in /data/access/*.log*; do
    [ -f "$f" ] || continue
    case "$f" in
      *.gz) $UNZIP "$f" || echo "{\"unreadable_file\":\"$f\"}" ;;
      *)    cat "$f" || echo "{\"unreadable_file\":\"$f\"}" ;;
    esac
  done 2>/dev/null' | python3 -c "$(cat <<'PY'
import collections
import datetime as dt
import json
import re
import sys
import urllib.parse

days = int(sys.argv[1])
cutoff = dt.datetime.now(dt.timezone.utc) - dt.timedelta(days=days)

BOT_TOKENS = ("bot", "crawl", "spider", "slurp", "curl", "wget", "python-requests", "headless",
              "preview", "monitor", "probe", "scan", "gpt", "claude", "lighthouse")
# Paths no visitor to these sites ever asks for: a scanner hunting for secrets (/.env,
# /.git/config) or a WordPress or router admin page. Scanners send the user agent of a
# browser, so the path is the tell. No page on the three sites has a segment starting with a dot.
PROBE = re.compile(r"/\.|\.php$|^/wp-|^/cgi-bin|^/phpmyadmin", re.IGNORECASE)
FEEDS = ("/changes.xml", "/papers.xml")
# What a page loads for itself. Counted as read, it would push the pages out of the list.
LOADED = ("/assets", "/fonts", "/favicon", "/apple-touch-icon", "/icon-", "/site.webmanifest",
          "/css/", "/img/", "/api/", "/live/", "/og.png", "/og-lab.png")

per_host = collections.defaultdict(lambda: {
    "hits": 0, "ips": collections.Counter(), "paths": collections.Counter(),
    "referers": collections.Counter(), "agents": collections.Counter(), "bots": 0,
    "feed": collections.Counter(),
})

# Bytes, not text: one undecodable line (a rotated log that reached us still compressed)
# raises inside the iterator itself, outside any try, and kills the whole run. json.loads
# takes bytes, so nothing else here has to change.
unreadable = 0
unreadable_files = []

for line in sys.stdin.buffer:
    try:
        r = json.loads(line)
    except (json.JSONDecodeError, UnicodeDecodeError):
        unreadable += 1
        continue
    if r.get("unreadable_file"):
        # The reader could not open or decompress this one. Bytes that never arrive cannot be
        # counted as skipped lines, so the reader says so explicitly rather than letting the
        # next healthy file make the report look complete.
        unreadable_files.append(r["unreadable_file"])
        continue
    ts = dt.datetime.fromtimestamp(r.get("ts", 0), dt.timezone.utc)
    if ts < cutoff:
        continue
    req = r.get("request", {})
    # Scanners send `Host: vibcreates.com:443`, which would otherwise report as a 4th site.
    host = req.get("host", "?").split(":")[0]
    ua = (req.get("headers", {}).get("User-Agent") or [""])[0]
    ref = (req.get("headers", {}).get("Referer") or [""])[0]
    ip = req.get("client_ip") or req.get("remote_ip") or "?"
    h = per_host[host]
    h["hits"] += 1
    path = req.get("uri", "?").split("?")[0]
    # Decoded first, as Caddy matches it: /%2eenv is /.env.
    if any(t in ua.lower() for t in BOT_TOKENS) or PROBE.search(urllib.parse.unquote(path)):
        h["bots"] += 1
        continue
    if path in FEEDS:
        h["feed"][ua, ip] += 1
        continue
    h["ips"][ip] += 1
    if not path.startswith(LOADED):
        h["paths"][path] += 1
    # The host itself, not a substring: orbital.vibcreates.com contains vibcreates.com. By regex,
    # because urlsplit raises on a referrer like http://[bad and that would end the report.
    if ref and re.sub(r"^\w[\w+.-]*://([^/:?#]*).*", r"\1", ref.lower()) != host.lower():
        h["referers"][ref] += 1
    h["agents"][ua[:70]] += 1

if unreadable or unreadable_files:
    # Loud on purpose: a partial report looks exactly like a quiet week.
    if unreadable:
        print(f"WARNING: skipped {unreadable} unreadable line(s); a rotated log may have arrived compressed")
    for bad in unreadable_files:
        print(f"WARNING: {bad} could not be read, so the counts below are incomplete")

if not per_host:
    print(f"no requests in the last {days} day(s); logs began when this shipped")
    sys.exit(0)

for host in sorted(per_host):
    h = per_host[host]
    feed = sum(h["feed"].values())
    human = h["hits"] - h["bots"] - feed
    print(f"\n===== {host}: {h['hits']} requests, {human} human-ish, {h['bots']} bot, "
          f"{len(h['ips'])} unique visitors (last {days}d) =====")
    if feed:
        print(f"  the feed: {feed} requests by {len(h['feed'])} reader programs, not counted as visitors")
    print("  top visitors (IP, requests):")
    for ip, n in h["ips"].most_common(8):
        print(f"    {ip:<40} {n}")
    print("  came from:")
    for ref, n in h["referers"].most_common(6) or [("(direct or none)", human)]:
        print(f"    {ref[:70]:<70} {n}")
    print("  read:")
    for path, n in h["paths"].most_common(8):
        print(f"    {path[:70]:<70} {n}")
PY
)" "$DAYS"
