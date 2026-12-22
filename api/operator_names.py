"""English names for operators whose catalog name few readers would recognise or think to type.

GCAT files a Chinese company under its transliterated name, so the owner of the Guowang satellites
is "Zhongguo Weixing Wangluo Jituan YG" in the graph. The pages print the English name first and
the catalog's own name after it. The API needs the same table to find an operator by the name on
the page (api/routers/operators.py) and to write that name into the served head
(api/entity_head.py). Two names of CelesTrak's list of owner codes are misspelt there ("Morroco",
"theExploitation"); the graph keeps them as its keys (identity/satcat_owner_codes.yml), and the
table spells them right.

The table is ``web/public/operator-names.json``, catalog name to English name, because that is the
one place both sides can read, as with ``seo-routes.json``: the web build sees nothing outside
``web/``, and the image keeps nothing of ``web/`` but ``web/dist``, into which Vite copies
``public``. web/src/lib/stories.ts reads it for the pages. Without the file every operator keeps
its catalog name.
"""

import json
import logging
import pathlib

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
