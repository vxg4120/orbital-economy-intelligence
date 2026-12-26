"""Real Caddy routing checks; set CADDY_BIN to a local binary to enable."""

import http.client
import json
import os
import re
import shutil
import socket
import subprocess
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

import pytest

from scripts.check_landing import check_landing, fetch

ROOT = Path(__file__).resolve().parents[1]
BUNDLE = "/assets/index-vraI7x54.js"
SHELL = b"<!doctype html><title>shell</title>"


@pytest.fixture
def landing(tmp_path):
    binary = os.environ.get("CADDY_BIN") or shutil.which("caddy")
    if not binary:
        pytest.skip("set CADDY_BIN for real Caddy integration checks")

    class Upstream(BaseHTTPRequestHandler):
        """Answers like the real SPA server (api/main.py): an unknown /api/* path keeps its 404,
        a built bundle is served, an untidy path is sent to the tidy one, and every other path
        gets the SPA shell with a 200, including a bundle that is not there."""

        def do_GET(self):
            if self.path.startswith("/api/"):
                # An upstream response must retain its body/status, unlike a file-server miss.
                status, ctype, body = 404, "application/json", b'"upstream missing"'
            elif self.path == BUNDLE:
                status, ctype, body = 200, "text/javascript; charset=utf-8", b"export {};"
            else:
                status, ctype, body = 200, "text/html; charset=utf-8", SHELL
            path, _, query = self.path.partition("?")
            if untidy := path.endswith("%2F"):
                status, body = 308, b""
            self.send_response(status)
            if untidy:
                self.send_header("Location", f"{path.removesuffix('%2F')}?{query}")
            self.send_header("Content-Type", ctype)
            self.send_header("ETag", '"stub"')
            # Starlette sends none today; one it adds later must not survive on a bundle.
            self.send_header("Cache-Control", "no-cache")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    # Reserve four distinct ephemeral ports while constructing the local-only config.
    sockets = []
    for _ in range(4):
        sock = socket.socket()
        sock.bind(("127.0.0.1", 0))
        sockets.append(sock)
    ports = [sock.getsockname()[1] for sock in sockets]
    site = tmp_path / "landing"
    shutil.copytree(ROOT / "deploy/landing", site)
    config = (ROOT / "deploy/caddy/Caddyfile").read_text()
    config = config.replace(
        "email {$ACME_EMAIL}",
        "admin off\n\tauto_https off\n\tpersist_config off\n\tskip_install_trust",
    )
    for host, port in zip(
        ("www.{$BASE_DOMAIN}", "{$ORBITAL_DOMAIN}", "{$EXO_DOMAIN}"), ports[1:]
    ):
        config = config.replace(host, f"http://127.0.0.1:{port}")
    base_url = f"http://127.0.0.1:{ports[0]}"
    config = config.replace("{$BASE_DOMAIN}", base_url)
    config = config.replace("/srv/landing", str(site))
    config = config.replace("/data/access", str(tmp_path / "logs"))
    config = config.replace("oei-api:8600", f"127.0.0.1:{upstream.server_port}")
    config = config.replace("exo-api:8700", "127.0.0.1:1")
    caddyfile = tmp_path / "Caddyfile"
    caddyfile.write_text(config)
    # the domain-move imports resolve next to the Caddyfile; the flags stay unset, so "off"
    shutil.copytree(ROOT / "deploy/caddy/move", tmp_path / "move")
    env = {
        **{k: v for k, v in os.environ.items() if not k.endswith("_MOVE")},
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
    }
    for sock in sockets:
        sock.close()
    with (tmp_path / "caddy.log").open("w") as log:
        process = subprocess.Popen(
            [binary, "run", "--config", str(caddyfile), "--adapter", "caddyfile"],
            stdout=log, stderr=log, env=env,
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail((tmp_path / "caddy.log").read_text())
                try:
                    fetch(base_url + "/")
                    break
                except URLError:
                    time.sleep(0.05)
            else:
                pytest.fail("Caddy did not start within 5 seconds")
            yield base_url, site, f"http://127.0.0.1:{ports[2]}", f"http://127.0.0.1:{ports[3]}"
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            upstream.shutdown()
            upstream.server_close()
            thread.join(timeout=5)


def test_styled_404_and_normal_pages(landing):
    check_landing(landing[0])


def test_upstream_response_and_connection_failure_keep_status(landing):
    base_url, *_ = landing
    status, body, _ = fetch(base_url + "/live/orbital")
    assert status == 404
    assert body == b'"upstream missing"'
    status, body, _ = fetch(base_url + "/live/exo")
    assert status == 502
    assert b"Not on the chart" not in body


def test_missing_recovery_asset_does_not_report_success(landing):
    base_url, site, *_ = landing
    (site / "404.html").unlink()
    status, _, _ = fetch(base_url + "/unknown-with-no-recovery-asset")
    assert status == 404
    with pytest.raises(RuntimeError):
        check_landing(base_url)


@pytest.mark.parametrize("name", ["lab/index.html", "css/site.css", "og.png", "og-lab.png"])
def test_a_file_missing_after_a_deploy_does_not_report_success(landing, name):
    # The files whose loss the homepage itself does not show: the second page, the stylesheet of
    # the consulting pages, and the pictures that a chat or a feed fetches for a shared link.
    base_url, site, *_ = landing
    (site / name).unlink()
    with pytest.raises(RuntimeError):
        check_landing(base_url)


def _get(url):
    """(status, body, headers) for any status."""
    try:
        response = urlopen(url, timeout=15)
    except HTTPError as error:
        response = error
    with response:
        return response.status, response.read(), response.headers


def test_only_fonts_are_kept_without_asking(landing):
    """Without a Cache-Control a browser keeps a file for about a tenth of its age, so after a
    deploy a returning visitor got the new page with the old stylesheet. Only a font never changes
    under its name, and only one that is there: the 404 page for a missing one must not be kept."""
    base_url, *_ = landing
    for path in ("/", "/checkup/", "/css/site.css", "/img/portrait.jpg", "/og.png?v=20261222"):
        status, _, headers = _get(base_url + path)
        assert status == 200, path
        assert headers.get_all("Cache-Control") == ["no-cache"], path
        assert headers["ETag"], path  # what turns the question into a 304
    for path in ("/no-such-page", "/fonts/no-such-font.woff2"):
        status, body, headers = _get(base_url + path)
        assert status == 404 and b"Not on the chart" in body, path
        assert headers.get_all("Cache-Control") == ["no-cache"], path
    _, _, headers = _get(base_url + "/fonts/Fraunces-var.woff2")
    assert headers.get_all("Cache-Control") == ["public, max-age=31536000, immutable"]


def test_spa_hosts_answer_probes_and_robots_before_the_proxy(landing):
    """The SPA upstream answers every unknown path with the shell and a 200, so a scanner's
    /.env read as found and a crawler's robots.txt was HTML. exo's upstream is down in this
    fixture, so a pass there proves Caddy answers on its own."""
    _, _, orbital, exo = landing
    for host in (orbital, exo):
        for probe in ("/.env", "/.git/config", "/wp-login.php", "/x/.aws/credentials"):
            status, body, _ = _get(host + probe)
            assert (status, body) == (404, b""), (host, probe)
        status, body, headers = _get(host + "/robots.txt")
        assert status == 200
        assert headers["Content-Type"].startswith("text/plain")
        # the sitemap line names the host the crawler asked ({host} carries no port)
        assert body.decode().splitlines() == [
            "User-agent: *", "Allow: /", "", "Sitemap: https://127.0.0.1/sitemap.xml"
        ]
    # A deep link still reaches the SPA, and a dot inside a segment is not a probe.
    for path in ("/satellites/25544", "/operators/st.engineering"):
        status, body, _ = _get(orbital + path)
        assert (status, body) == (200, SHELL), path


def test_orbital_sitemap_comes_from_the_app_and_exo_keeps_its_literal(landing):
    """orbital's sitemap is built by the app from its route table (api/sitemap.py), so Caddy
    passes it through; exo's app serves none yet, so Caddy still answers with its literal."""
    _, _, orbital, exo = landing
    for path in ("/sitemap.xml", "/sitemap-2.xml"):
        status, body, _ = _get(orbital + path)
        assert (status, body) == (200, SHELL), path  # the stub upstream answered
    status, body, headers = _get(exo + "/sitemap.xml")
    assert status == 200
    assert headers["Content-Type"] == "application/xml; charset=utf-8"
    assert body.startswith(b'<?xml version="1.0" encoding="UTF-8"?><urlset')
    # the <loc>s name the host that was asked, so an exo move needs no edit here
    assert f"<loc>https://{exo.removeprefix('http://').split(':')[0]}/</loc>".encode() in body
    assert b"vibcreates.com" not in body


def _logged(log, path):
    """The access log's line about the request for this path, which has nothing of the place."""
    for _ in range(100):
        text = log.read_text() if log.exists() else ""
        lines = [line for line in map(json.loads, text.splitlines())
                 if line["request"]["uri"].partition("?")[0] == path]
        if lines:
            assert "51.477928" not in text and "-0.001545" not in text
            return lines[-1]
        time.sleep(0.05)
    pytest.fail("the request never reached the access log")


def test_the_log_does_not_keep_the_place_a_visitor_asked_about(landing):
    """/reachability has the visitor's place in its address, so its requests and their Referer
    carry it, and the access log holds the visitor's IP address in the same line."""
    _, site, orbital, _ = landing
    request = Request(orbital + "/api/reachability?lat=51.477928&lon=-0.001545&min_elevation=10",
                      headers={"Referer": orbital + "/reachability?lat=51.477928&lon=-0.001545&norad=25544"})
    assert _get(request)[0] == 404  # what the stub answers for every /api/ path
    logged = _logged(site.parent / "logs/orbital.log", "/api/reachability")["request"]
    assert logged["uri"] == "/api/reachability?min_elevation=10"
    assert logged["headers"]["Referer"] == [orbital + "/reachability?norad=25544"]


@pytest.mark.parametrize(("asked", "path"), [
    ("%3Flat=51.477928&lon=-0.001545&norad=25544", "/reachability%3Fnorad=25544"),
    ("%3Flat%3D51.477928%26lon%3D-0.001545", "/reachability%3F"),
    ("%253Flat%253D51.477928%2526lon%253D-0.001545", "/reachability%253F"),
    ("?Lat=51.477928&LON=-0.001545&q=%zz", "/reachability"),
])
def test_nor_the_place_in_a_link_that_a_program_has_mangled(landing, asked, path):
    _, site, orbital, _ = landing
    host = orbital.removeprefix("http://")
    _host_get(int(host.split(":")[1]), host, f"/reachability{asked}")
    _logged(site.parent / "logs/orbital.log", path)


def test_the_log_does_not_keep_the_place_that_a_redirect_repeats(landing):
    """The app sends an address that ends in an encoded slash to the one without, place and all."""
    _, site, orbital, _ = landing
    host, asked = orbital.removeprefix("http://"), "?lat=51.477928&lon=-0.001545&norad=25544"
    status, _, headers = _host_get(int(host.split(":")[1]), host, f"/reachability%2F{asked}")
    assert (status, headers["Location"]) == (308, f"/reachability{asked}")
    logged = _logged(site.parent / "logs/orbital.log", "/reachability%2F")
    assert logged["resp_headers"]["Location"] == ["/reachability?norad=25544"]


def test_caddys_own_log_does_not_keep_it_either_when_the_app_is_away(landing):
    """exo's app is down in this fixture, and each request to it is an error in Caddy's own log."""
    _, site, _, exo = landing
    host = exo.removeprefix("http://")
    asked = "/reachability?lat=51.477928&lon=-0.001545&norad=25544"
    assert _host_get(int(host.split(":")[1]), host, asked)[0] == 502
    log = site.parent / "caddy.log"
    for _ in range(100):
        if "norad=25544" in (text := log.read_text()):
            assert "51.477928" not in text and "-0.001545" not in text
            return
        time.sleep(0.05)
    pytest.fail("Caddy said nothing about it")


def test_only_a_real_bundle_is_cached_for_a_year(landing):
    """Bundles are content-hashed, so a year of caching can never serve a stale one. But a
    missing bundle comes back as the SPA shell with a 200; cached immutably under its hashed
    name, that shell would break any rollback that brings the name back."""
    _, _, orbital, _ = landing
    status, body, headers = _get(orbital + BUNDLE)
    assert (status, body) == (200, b"export {};")
    # get_all: a single-value lookup would hide a header sent twice.
    assert headers.get_all("Cache-Control") == ["public, max-age=31536000, immutable"]
    assert headers.get_all("Content-Type") == ["text/javascript; charset=utf-8"]
    assert headers.get_all("ETag") == ['"stub"']

    status, body, headers = _get(orbital + "/assets/index-DEADBEEF.js")
    assert (status, body) == (404, b"")
    assert headers.get_all("Cache-Control") == ["no-store"]

    status, _, headers = _get(orbital + "/")
    assert status == 200
    assert headers.get_all("Cache-Control") == ["no-cache"]  # the shell, as the app sent it


# ---- the domain move ---------------------------------------------------------------------------
# deploy/caddy/move/<app>-on.caddy holds the redirects for moving an app to its own apex, and the
# Caddyfile imports it only when <APP>_MOVE=on. This runs the real files with both flags on, the
# apps on new apexes and BASE_DOMAIN standing in for vibcreates.com, and every site on one port:
# Caddy picks the site from the Host header.

KEY = "/8772f058e23a0521b19e03d2f3b9b89c.txt"


@pytest.fixture
def moved(tmp_path):
    binary = os.environ.get("CADDY_BIN") or shutil.which("caddy")
    if not binary:
        pytest.skip("set CADDY_BIN for real Caddy integration checks")

    class Upstream(BaseHTTPRequestHandler):
        """The app: the IndexNow key file at the root, and the SPA shell for everything else."""

        def do_GET(self):
            body = KEY.strip("/").removesuffix(".txt").encode() if self.path == KEY else SHELL
            self.send_response(200)
            self.send_header("Content-Type", "text/plain" if self.path == KEY else "text/html")
            self.end_headers()
            self.wfile.write(body)

        def log_message(self, *_):
            pass

    upstream = ThreadingHTTPServer(("127.0.0.1", 0), Upstream)
    thread = threading.Thread(target=upstream.serve_forever, daemon=True)
    thread.start()
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]

    shutil.copytree(ROOT / "deploy/caddy", tmp_path / "caddy")
    for path in (tmp_path / "caddy").rglob("*"):
        if not path.is_file():
            continue
        text = path.read_text()
        text = text.replace(
            "email {$ACME_EMAIL}",
            "admin off\n\tauto_https off\n\tpersist_config off\n\tskip_install_trust",
        )
        # every site address (a line that opens a block on a {$VAR} host) served over plain HTTP
        text = re.sub(r"^(\S*\{\$\w+\}) \{$", rf"http://\1:{port} {{", text, flags=re.M)
        text = text.replace("/srv/landing", str(ROOT / "deploy/landing"))
        text = text.replace("/data/access", str(tmp_path / "logs"))
        for upstream_host in ("oei-api:8600", "exo-api:8700"):
            text = text.replace(upstream_host, f"127.0.0.1:{upstream.server_port}")
        path.write_text(text)
    env = {
        **os.environ,
        "BASE_DOMAIN": "vibcreates.test",
        "ORBITAL_DOMAIN": "orbitcensus.test",
        "EXO_DOMAIN": "exodossier.test",
        "ORBITAL_MOVE": "on",
        "EXO_MOVE": "on",
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
    }
    sock.close()
    with (tmp_path / "caddy.log").open("w") as log:
        process = subprocess.Popen(
            [binary, "run", "--config", str(tmp_path / "caddy/Caddyfile"), "--adapter", "caddyfile"],
            stdout=log, stderr=log, env=env,
        )
        try:
            for _ in range(100):
                if process.poll() is not None:
                    pytest.fail((tmp_path / "caddy.log").read_text())
                try:
                    _host_get(port, "orbitcensus.test", "/")
                    break
                except OSError:
                    time.sleep(0.05)
            else:
                pytest.fail("Caddy did not start within 5 seconds")
            yield port
        finally:
            process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait()
            upstream.shutdown()
            upstream.server_close()
            thread.join(timeout=5)


def _host_get(port, host, path):
    """(status, body, headers) for one request to a named site, redirects NOT followed."""
    conn = http.client.HTTPConnection("127.0.0.1", port, timeout=15)
    try:
        conn.request("GET", path, headers={"Host": host})
        response = conn.getresponse()
        return response.status, response.read(), response.headers
    finally:
        conn.close()


def test_moved_apps_serve_on_their_new_apex(moved):
    for host in ("orbitcensus.test", "exodossier.test"):
        status, body, _ = _host_get(moved, host, "/satellites/25544")
        assert (status, body) == (200, SHELL), host


def test_the_old_subdomains_301_to_the_same_path_and_query_on_the_new_apex(moved):
    for old, new in (("orbital.vibcreates.test", "orbitcensus.test"),
                     ("exo.vibcreates.test", "exodossier.test")):
        for path in ("/", "/resolver/25544", "/buses/x?kind=bus&utm_source=y", "/sitemap.xml"):
            status, _, headers = _host_get(moved, old, path)
            assert status == 301, (old, path)
            assert headers["Location"] == f"https://{new}{path}", (old, path)


def test_the_log_of_the_old_subdomain_does_not_keep_the_place_either(moved, tmp_path):
    asked = "/reachability?lat=51.477928&lon=-0.001545&norad=25544"
    status, _, headers = _host_get(moved, "orbital.vibcreates.test", asked)
    assert (status, headers["Location"]) == (301, f"https://orbitcensus.test{asked}")
    logged = _logged(tmp_path / "logs/orbital-legacy.log", "/reachability")
    assert logged["request"]["uri"] == "/reachability?norad=25544"
    assert logged["resp_headers"]["Location"] == ["https://orbitcensus.test/reachability?norad=25544"]


def test_the_indexnow_key_still_answers_on_the_old_subdomains(moved):
    for old in ("orbital.vibcreates.test", "exo.vibcreates.test"):
        status, body, _ = _host_get(moved, old, KEY)
        assert (status, body) == (200, b"8772f058e23a0521b19e03d2f3b9b89c"), old


def test_www_on_a_new_apex_redirects_to_the_apex(moved):
    for apex in ("orbitcensus.test", "exodossier.test"):
        status, _, headers = _host_get(moved, f"www.{apex}", "/operators/7?x=1")
        assert status == 301
        assert headers["Location"] == f"https://{apex}/operators/7?x=1"


def test_the_landing_host_is_untouched_by_a_move(moved):
    status, body, _ = _host_get(moved, "vibcreates.test", "/")
    assert status == 200 and b"<html" in body.lower()


def test_a_moved_exo_sitemap_literal_names_the_new_apex(moved):
    status, body, _ = _host_get(moved, "exodossier.test", "/sitemap.xml")
    assert status == 200
    assert b"<loc>https://exodossier.test/</loc>" in body


# ---- the move switches refuse a mistake ----------------------------------------------------------

def _adapt(tmp_path, **env):
    """(exit code, stderr) of `caddy adapt` on the real files with today's hosts and ``env``."""
    binary = os.environ.get("CADDY_BIN") or shutil.which("caddy")
    if not binary:
        pytest.skip("set CADDY_BIN for real Caddy integration checks")
    shutil.copytree(ROOT / "deploy/caddy", tmp_path / "caddy")
    full = {
        **{k: v for k, v in os.environ.items() if not k.endswith(("_MOVE", "_DOMAIN"))},
        "BASE_DOMAIN": "vibcreates.com",
        "ACME_EMAIL": "ops@example.com",
        "ORBITAL_DOMAIN": "orbital.vibcreates.com",
        "EXO_DOMAIN": "exo.vibcreates.com",
        "XDG_DATA_HOME": str(tmp_path / "data"),
        "XDG_CONFIG_HOME": str(tmp_path / "config"),
        **env,
    }
    done = subprocess.run(
        [binary, "adapt", "--config", str(tmp_path / "caddy/Caddyfile"), "--adapter", "caddyfile"],
        capture_output=True, text=True, env=full, timeout=30,
    )
    return done.returncode, done.stderr


def test_todays_hosts_with_both_switches_off_adapt(tmp_path):
    assert _adapt(tmp_path, ORBITAL_MOVE="off", EXO_MOVE="off")[0] == 0


@pytest.mark.parametrize("flag", ["ORBITAL_MOVE", "EXO_MOVE"])
def test_a_move_switched_on_while_the_domain_is_still_the_old_host_is_refused(tmp_path, flag):
    """The 301 block and the app block would both claim the old host: Caddy refuses the config
    rather than serve a redirect loop."""
    code, err = _adapt(tmp_path, **{flag: "on"})
    assert code != 0
    assert "ambiguous site definition" in err


def test_a_move_switch_that_is_neither_on_nor_off_is_refused(tmp_path):
    code, err = _adapt(tmp_path, ORBITAL_MOVE="yes")
    assert code != 0
    assert "File to import not found" in err and "move/orbital-yes.caddy" in err
