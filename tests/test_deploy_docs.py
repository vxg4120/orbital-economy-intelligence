"""deploy/README.md is followed step by step on the server. Where a step repeats something that a
file next to it decides, the two are held together here."""

import re
from pathlib import Path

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
