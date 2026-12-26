"""English names for operators whose catalog name few readers would recognise or think to type.

GCAT files a Chinese company under its transliterated name, so the owner of the Guowang satellites
is "Zhongguo Weixing Wangluo Jituan YG" in the graph. The pages print the English name first and
the catalog's own name after it. The API needs the same table to find an operator by the name on
the page (api/routers/operators.py) and to write that name into the served head
(api/entity_head.py). Two names of CelesTrak's list of owner codes are misspelt there ("Morroco",
"theExploitation"); the graph keeps them as its keys (identity/satcat_owner_codes.yml), and the
table spells them right.

An operator has the name it uses in English itself, else a translation, and in brackets the short
form it is known by. Years in brackets tell two records of one organisation apart. A record that is
the parent of others has none, because its name stands beside theirs ("part of Embratel"), and they
can be of another time. A name whose English form could not be found stays as the catalog has it.

The table is ``web/public/operator-names.json``, catalog name to English name, because that is the
one place both sides can read, as with ``seo-routes.json``: the web build sees nothing outside
``web/``, and the image keeps nothing of ``web/`` but ``web/dist``, into which Vite copies
``public``. web/src/lib/stories.ts reads it for the pages. Without the file every operator keeps
its catalog name.

The companies that built the satellites are further down: the bus tables hold a short name for each.
"""

import json
import logging
import pathlib

from identity.normalize import gcat_org_name, plain_name

log = logging.getLogger(__name__)

_WEB = pathlib.Path(__file__).resolve().parent.parent / "web"
_FILES = (_WEB / "dist" / "operator-names.json", _WEB / "public" / "operator-names.json")


def _load() -> dict[str, str]:
    for path in _FILES:
        if path.exists():
            return json.loads(path.read_text(encoding="utf-8"))
    log.warning("no operator-names.json at %s; operators keep their catalog names",
                [str(p) for p in _FILES])
    return {}


ENGLISH_NAMES = _load()


def display_name(canonical: str) -> str:
    """The name a page leads with."""
    return ENGLISH_NAMES.get(canonical, canonical)


# With this, `org` has GCAT's names for the organisation with a code, from its newest list. A few
# there have a code and no name.
ORG_JOIN = """
LEFT JOIN LATERAL (
    SELECT g.short_name, g.name, g.e_name FROM raw_gcat_orgs g
    WHERE g.code = {code} ORDER BY g.ingest_run_id DESC LIMIT 1
) org ON true
"""


def company_names(listed: str | None, org: dict) -> list[str]:
    """All names of the company behind a maker's code, the one to show first. ``listed`` is what
    the bus tables have for it: GCAT's short name, which can be an abbreviation that says nothing
    more than the code ("LMSC"), so the full one goes before it, in English where the table above
    or GCAT itself has that, or a name that identity/manufacturer_aliases.yml gives it, which
    stays."""
    gcats = [(org.get(key) or "").strip() for key in ("short_name", "name", "e_name")]
    first = []
    if listed and listed in gcats:
        full = gcat_org_name(org)
        first = [ENGLISH_NAMES.get(full) or plain_name(gcats[2]), full]
    names = [*first, *(plain_name(n) for n in (listed, *gcats) if n)]
    return list(dict.fromkeys(filter(None, names)))
