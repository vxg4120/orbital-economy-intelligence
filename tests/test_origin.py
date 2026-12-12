"""One origin for the app (scripts/set_origin.py).

``web/public/seo-routes.json`` holds the public origin; the shell in ``web/index.html`` carries
copies of it for crawlers that read the file before any script runs. A domain move is meant to
be one command, so these tests hold every copy to the table and run the switch both ways on a
scratch copy of the two files.
"""

import json
import re
import shutil

import pytest

from scripts import set_origin

ORIGIN = set_origin.current_origin()
FORMER = [o for o in set_origin.former_origins() if o != ORIGIN]
INDEX = set_origin.ROOT / "web" / "index.html"


def test_every_hardcoded_origin_in_web_and_api_agrees_with_the_table():
    assert set_origin.stray_urls(ORIGIN) == []


def test_the_shell_names_the_origin_in_every_tag_crawlers_read():
    shell = INDEX.read_text()
    for pattern in (
        r'<link rel="canonical" href="([^"]+)"',
        r'property="og:url" content="([^"]+)"',
        r'property="og:image" content="([^"]+)"',
        r'name="twitter:image" content="([^"]+)"',
    ):
        url = re.search(pattern, shell).group(1)
        assert url.startswith(ORIGIN + "/"), (pattern, url)
    ld = json.loads(re.search(r'<script type="application/ld\+json">(.*?)</script>', shell, re.S)
                    .group(1))
    by_type = {node["@type"]: node for node in ld["@graph"]}
    assert by_type["WebSite"]["@id"] == f"{ORIGIN}/#website"
    assert by_type["WebSite"]["url"] == f"{ORIGIN}/"
    assert by_type["Dataset"]["@id"] == f"{ORIGIN}/#dataset"
    for dist in by_type["Dataset"]["distribution"]:
        assert dist["contentUrl"].startswith(f"{ORIGIN}/api/"), dist
    # the author is a person on their own domain, the same before and after any move
    assert by_type["Person"]["@id"] == "https://vibcreates.com/#vib"
    assert by_type["WebSite"]["author"] == {"@id": "https://vibcreates.com/#vib"}


@pytest.fixture
def scratch(tmp_path, monkeypatch):
    """The two origin files copied under a scratch root, with the script pointed at them."""
    (tmp_path / "web" / "public").mkdir(parents=True)
    (tmp_path / "web" / "src").mkdir()
    (tmp_path / "api").mkdir()
    routes = tmp_path / "web" / "public" / "seo-routes.json"
    index = tmp_path / "web" / "index.html"
    shutil.copyfile(set_origin.ROUTES_FILE, routes)
    shutil.copyfile(INDEX, index)
    monkeypatch.setattr(set_origin, "ROOT", tmp_path)
    monkeypatch.setattr(set_origin, "ROUTES_FILE", routes)
    monkeypatch.setattr(set_origin, "ORIGIN_FILES", (routes, index))
    monkeypatch.setattr(set_origin, "SCAN_DIRS", (tmp_path / "web" / "src",
                                                  tmp_path / "web" / "public", tmp_path / "api"))
    monkeypatch.setattr(set_origin, "SCAN_FILES", (index,))
    return routes, index


def test_the_switch_moves_every_copy_and_back_again(scratch):
    routes, index = scratch
    before = (routes.read_bytes(), index.read_bytes())
    old_host = ORIGIN.removeprefix("https://")

    assert set_origin.main(["https://Moved-Origin.example/"]) == 0
    assert set_origin.current_origin() == "https://moved-origin.example"
    # the old host survives only in the table's record of former origins
    assert old_host not in index.read_text()
    assert old_host not in set_origin._FORMER.sub("", routes.read_text())
    shell = index.read_text()
    assert '<link rel="canonical" href="https://moved-origin.example/" />' in shell
    assert '"@id": "https://moved-origin.example/#website"' in shell
    assert '"@id": "https://vibcreates.com/#vib"' in shell
    assert set_origin.stray_urls("https://moved-origin.example") == []
    # a second run is a no-op
    assert set_origin.main(["https://moved-origin.example"]) == 0

    assert set_origin.former_origins() == [*FORMER, ORIGIN]

    # and back: every copy as it was, with the detour remembered as a former origin
    assert set_origin.main([ORIGIN]) == 0
    assert index.read_bytes() == before[1]
    assert set_origin._FORMER.sub("", routes.read_text()) == set_origin._FORMER.sub(
        "", before[0].decode())
    assert set_origin.former_origins() == [*FORMER, "https://moved-origin.example"]
    assert json.loads(routes.read_text())["site"]["origin"] == ORIGIN


def test_a_stray_copy_of_the_old_origin_is_caught(scratch):
    routes, _ = scratch
    assert set_origin.main(["https://moved-origin.example"]) == 0
    stray = set_origin.ROOT / "web" / "src" / "Share.tsx"
    stray.write_text(f'const share = "{ORIGIN}/resolver/1";\n')
    assert set_origin.stray_urls("https://moved-origin.example") == [
        ("web/src/Share.tsx", f"{ORIGIN}/resolver/1")
    ]
    assert set_origin.main(["--check"]) == 1


@pytest.mark.parametrize("bad", [
    "http://moved-origin.example", "moved-origin.example", "https://moved-origin.example/app",
    "https://moved-origin.example/?x=1", "https://localhost", "https://exa mple.org",
])
def test_an_origin_that_is_not_scheme_and_host_is_refused(bad, scratch):
    routes, _ = scratch
    before = routes.read_bytes()
    assert set_origin.main([bad]) == 2
    assert routes.read_bytes() == before
