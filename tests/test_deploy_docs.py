"""deploy/README.md is followed step by step on the server. Where a step repeats something that a
file next to it decides, the two are held together here."""

import inspect
import re
from pathlib import Path

import uvicorn.server

from scripts import build_bus

DEPLOY = Path(__file__).resolve().parents[1] / "deploy"
README = (DEPLOY / "README.md").read_text(encoding="utf-8")


def test_the_snapshot_step_commits_the_page_the_script_writes():
    page = re.search(r"^HTML=(\S+)$", (DEPLOY / "landing-snapshot.sh").read_text(), re.M)[1]
    assert re.findall(r"^git add (deploy/landing\S+)", README, re.M) == [f"deploy/{page}"]


def test_the_dns_steps_name_every_host_caddy_serves():
    sites = re.findall(r"^(\S*\{\$\w+\}) \{$", (DEPLOY / "caddy/Caddyfile").read_text(), re.M)
    # Before a domain move each app is a subdomain of the base domain (docker-compose.yml).
    base = {"{$BASE_DOMAIN}": "", "{$ORBITAL_DOMAIN}": "orbital.", "{$EXO_DOMAIN}": "exo."}
    prefixes = sorted(re.sub(r"\{\$\w+\}", lambda site: base[site[0]], site) for site in sites)

    records = re.findall(r"^(\S*)<yourdomain> +A +<box-ip>$", README, re.M)
    assert sorted(records) == prefixes
    bootstrap = (DEPLOY / "bootstrap.sh").read_text(encoding="utf-8")
    dns_step = re.search(r"^2\) DNS:.*?^3\)", bootstrap, re.M | re.S)[0]
    assert sorted(re.findall(r"(\S*)<BASE_DOMAIN>", dns_step)) == prefixes


def test_the_log_check_after_an_update_shows_when_the_container_is_done():
    # `up -d` returns at once, and the container may migrate for minutes after that. A check that
    # stays silent until then reads as "nothing to migrate".
    check = re.search(r"^docker compose logs .*oei-api \| grep -E '(.+?)'", README, re.M)[1]
    served = re.search(r'"(Uvicorn running on [^"]*)"', inspect.getsource(uvicorn.server))[1]
    unmigrated = re.search(r"echo '(!! .+?)'", (DEPLOY.parent / "Dockerfile").read_text())[1]

    for line in ("apply 0030_new.sql", "wait  another migration is running", unmigrated, served):
        assert re.search(check, line), line
    assert not re.search(check, "skip  0029_old.sql (already applied)")


def test_the_check_before_an_update_tells_a_running_nightly_from_a_finished_one():
    # An update replaces the containers the nightly runs in, and a nightly outlasts its window.
    check = re.search(r"`grep (\S+) refresh\.log \| tail -1`, run in `deploy/`, says `(\w+)`",
                      " ".join(README.split()))
    logged = re.findall(rf'^ *echo "({check[1]} .*)"$',
                        (DEPLOY / "nightly-refresh.sh").read_text(encoding="utf-8"), re.M)
    assert [check[2] in line.split() for line in logged] == [False, True]


def test_the_update_steps_rebuild_the_bus_figures_when_their_rules_change():
    # The pages explain the new rules as soon as the new code serves, while the figures wait for
    # the next bus build. Bus benchmarks v1.11 would have shown "100% disposal" beside the
    # sentence that no such figure exists before July 2031.
    update = README.split("**Update after a git push**")[1].split("\n### ")[0]
    metrics = next(b for b in re.split(r"\n- ", update) if b.startswith("**The views in `metrics/`**"))

    assert all(f"`{name}`" in metrics for name in build_bus.DEFINITIONS)
    assert "`docker compose exec -T oei-api python scripts/build_bus.py`" in metrics


def test_the_update_steps_send_a_changed_caddyfile_to_the_reload_sequence():
    # `up -d --build` replaces the containers whose image or settings changed. Caddy's folder is
    # mounted, so its container stays, and goes on with the configuration it read when it started.
    compose = (DEPLOY / "docker-compose.yml").read_text(encoding="utf-8")
    update = README.split("**Update after a git push**")[1].split("\n### ")[0]

    assert "- ./caddy:/etc/caddy" in compose
    assert "\n### Caddy configuration updates\n" in README
    assert '"Caddy configuration updates"' in " ".join(update.split())
