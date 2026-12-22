"""Draw web/public/og.png, the picture a link to any page without its own share card previews with:
``python scripts/make_og.py``.

It holds no count that could go out of date. Run it again when the drawing (api/share_card.py) or
the site's address (scripts/set_origin.py) changes; tests/test_share_card.py fails until it is.
After a new drawing also raise the ``?v=`` of ``site.image`` in web/public/seo-routes.json and in
web/index.html, so that link previews fetch it.
"""

from __future__ import annotations

import sys
from pathlib import Path
from urllib.parse import urlsplit

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

from api import seo, share_card  # noqa: E402


def main() -> int:
    out = ROOT / "web" / "public" / "og.png"
    out.write_bytes(share_card.draw_site(urlsplit(seo.load_routes().origin).netloc))
    print(f"{out.relative_to(ROOT)}: {out.stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
