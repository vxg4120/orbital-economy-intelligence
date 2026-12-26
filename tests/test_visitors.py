"""deploy/visitors.sh's summarizer, fed synthetic Caddy access-log lines.

The summarizer is a Python program embedded in the shell script (so the box needs nothing but
python3). These tests lift it out and run it on stdin, with no box and no docker.
"""

import json
import re
import subprocess
import sys
import time
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "deploy" / "visitors.sh"


def _summarize(lines, days=7):
    program = re.search(r"<<'PY'\n(.*?)\nPY\n", SCRIPT.read_text(), re.S).group(1)
    result = subprocess.run(
        [sys.executable, "-c", program, str(days)],
        input="\n".join(lines).encode(), capture_output=True, check=True,
    )
    return result.stdout.decode()


def _line(uri, ip="203.0.113.7", ua="Mozilla/5.0 (Macintosh; Intel Mac OS X 14_5)",
          host="orbital.vibcreates.com", ref=None):
    headers = {"User-Agent": [ua]} | ({"Referer": [ref]} if ref else {})
    return json.dumps({"ts": time.time(), "request": {
        "host": host, "uri": uri, "client_ip": ip, "headers": headers,
    }})


def test_scanner_paths_count_as_bots_whatever_the_user_agent():
    """A scanner sends a browser's user agent and asks for files no visitor ever wants; before
    this, each one counted as a human visitor and its probes topped the reading list."""
    probes = ["/.env", "/.git/config", "/wp-login.php", "/wp-admin/setup-config.php",
              "/x/.aws/credentials", "/cgi-bin/luci", "/phpmyadmin/", "/%2eenv", "/cgi-bin"]
    lines = [_line(p, ip="198.51.100.9") for p in probes]
    lines += [_line("/satellites/25544"), _line("/operators/st.engineering")]
    out = _summarize(lines)
    assert "11 requests, 2 human-ish, 9 bot, 1 unique visitors" in out
    assert "198.51.100.9" not in out
    assert "/.env" not in out and "/wp-login.php" not in out
    assert "/operators/st.engineering" in out


def test_a_bot_user_agent_still_counts_as_a_bot():
    out = _summarize([_line("/", ua="Mozilla/5.0 (compatible; Googlebot/2.1)"), _line("/")])
    assert "2 requests, 1 human-ish, 1 bot, 1 unique visitors" in out


def test_a_visit_from_a_sister_site_is_not_taken_for_a_click_on_the_same_site():
    """The name of each app contains the name of the landing, and the test was "is the name of
    this site in the referrer"."""
    out = _summarize([
        _line("/", host="vibcreates.com", ref="https://orbital.vibcreates.com/about"),
        _line("/checkup/", host="vibcreates.com", ref="https://vibcreates.com/?a=1"),
        _line("/lab/", host="vibcreates.com", ref="https://vibcreates.com"),
        _line("/fun/", host="vibcreates.com", ref="https://example.org/?to=vibcreates.com"),
        _line("/tracking/", host="vibcreates.com", ref="http://[bad"),  # must not end the report
    ])
    came_from = out.split("came from:")[1].split("read:")[0]
    assert re.findall(r"^    (\S+)", came_from, re.M) == [
        "https://orbital.vibcreates.com/about", "https://example.org/?to=vibcreates.com",
        "http://[bad"]


def test_the_reading_list_holds_pages_and_not_what_a_page_loads():
    """Each page brings its stylesheet, pictures and API calls along. They filled the eight lines
    and pushed the pages out."""
    loaded = ["/css/site.css", "/img/portrait.jpg", "/og.png?v=20261222", "/og-lab.png",
              "/live/orbital", "/api/stats", "/api/operators?limit=25", "/assets/index-x.js",
              "/fonts/Fraunces-var.woff2", "/favicon.ico", "/apple-touch-icon-precomposed.png",
              "/icon-192.png", "/site.webmanifest"]
    out = _summarize([_line(u) for u in loaded * 3] + [_line("/conflicts"), _line("/")])
    assert re.findall(r"^    (\S+)", out.split("read:")[1], re.M) == ["/conflicts", "/"]


def test_a_program_that_reads_the_feed_is_no_visitor():
    """It asks every hour, for years, and most send a name without "bot" in it. One of them would
    have been the site's most faithful visitor, and the feed its most read page."""
    reader = {"ip": "192.0.2.4", "ua": "Feedly/1.0 (+http://www.feedly.com/fetcher.html; 3 subscribers)"}
    out = _summarize([_line("/changes.xml", **reader)] * 24 + [
        _line("/changes.xml?from=x", ip="192.0.2.5", ua="NetNewsWire (RSS Reader)"),
        _line("/papers.xml", host="exo.vibcreates.com", **reader),
        _line("/changes.xml", ua="curl/8.5"), _line("/changes"), _line("/satellites/25544")])
    exo, orbital = out.split("===== orbital")
    assert "28 requests, 2 human-ish, 1 bot, 1 unique visitors" in orbital
    assert "the feed: 25 requests by 2 reader programs, not counted as visitors" in orbital
    assert "192.0.2.4" not in out and "/changes.xml" not in out
    assert "1 requests, 0 human-ish, 0 bot, 0 unique visitors" in exo and "the feed: 1 requests" in exo


def test_no_comment_in_the_program_has_an_apostrophe():
    """The program rides inside $(cat <<'PY' ...), and bash 3.2 (macOS) scans that heredoc for
    quotes. The code's quotes come in pairs, but one apostrophe in a comment ("a browser's")
    leaves a quote open and breaks the whole script there. Checked statically, because the
    bash on a CI runner is newer and parses it anyway."""
    program = re.search(r"<<'PY'\n(.*?)\nPY\n", SCRIPT.read_text(), re.S).group(1)
    comments = [line.split("#", 1)[1] for line in program.splitlines() if "#" in line]
    assert not [c for c in comments if "'" in c]


def test_the_script_parses():
    subprocess.run(["bash", "-n", str(SCRIPT)], check=True)
