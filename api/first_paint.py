"""What the server sends of a page besides its head, so that it stands on the screen at once.

A browser shows nothing of the app until its scripts are there, and on a slow phone line that is a
black page for more than a second. Only then did the page ask the API for its data. The build
therefore draws every page as the app shows it before any answer is there, and writes that to
``web/dist/first-paint.json`` (``web/src/firstPaint.tsx``), with the scripts that the page needs and
the first things it asks the API for. ``add`` puts all three into the page that is sent:

- the requests, as a script ahead of the style sheet, because a script behind one waits for it.
  ``web/src/api/client.ts`` picks the answers up from ``window.firstData``. They pass by the
  browser's cache: on the way back to a page it would answer them with what it was told before,
  however old, and it holds a second request back while the first has no answer;
- the drawing, which takes the place of the text that is there for readers without script
  (``api/seo.py``). It comes as a script too, so that they are spared a page that does nothing for
  them. The page of a satellite, an operator, a maker, a bus or a night has its name in it. The app
  draws the same when it starts, nothing moves, and what a visitor has done in the meantime is not
  lost (``web/src/lib/takeOver.ts``);
- the page's own scripts, which the app would name only once it runs. The drawing's script asks for
  them, and it runs when the style sheet is there: asked for in the head they would share the line
  with it, and hold the drawing up.

Without the file (a build from before, the tests) the page is sent as it is.
"""

from __future__ import annotations

import html
import json
import pathlib
import re
from functools import lru_cache
from typing import Any
from urllib.parse import parse_qsl, quote

from api.seo import Match

_FILE = pathlib.Path(__file__).resolve().parent.parent / "web" / "dist" / "first-paint.json"

# The line of web/index.html that the requests take the place of, and the end of the prerendered
# text (api/seo.py), behind which the drawing goes.
REQUESTS = "<!-- first-paint -->"
ROOT_END = "<!-- /prerender --></div></div>"

# Where the drawing says what the page is about.
NAME = "{name}"

# Only where the app will run: index.html takes the class away in a browser without modules, which
# keeps the text.
_WITH_APP = 'if(document.documentElement.classList.contains("js"))'

# What a link carries for whoever counts visits. No page looks at it.
_MARKS = re.compile(r"utm_\w+|gclid|fbclid|msclkid|ref")


@lru_cache(maxsize=1)
def pages() -> dict[str, dict[str, Any]]:
    """What the build has drawn, by the page's pattern (web/src/pages.ts)."""
    try:
        drawn = json.loads(_FILE.read_text(encoding="utf-8"))
    except FileNotFoundError:
        return {}
    return {page["path"]: page for page in drawn}


def _pattern(match: Match | None) -> str:
    """The app's pattern for an address. The route table has one entry for a list and for the page
    of one of its items, ``/operators/:operatorId?``, and the app has two pages."""
    if match is None:
        return "*"
    parts = [part for part in match.route.pattern.split("/")
             if not part.endswith("?") or part[1:-1] in match.params]
    return "/".join(parts).replace("?", "") or "/"


def _literal(value: Any) -> str:
    """JSON that can stand in a <script>: nothing in it ends the element or opens a comment."""
    text = json.dumps(value, ensure_ascii=False, separators=(",", ":"))
    return text.replace("</", "<\\/").replace("<!--", "\\u003c!--")


def _encoded(value: str) -> str:
    return quote(value, safe="!*'()")  # as encodeURIComponent, with which the app writes it


def _urls(asks: list[str], params: dict[str, str], query: dict[str, str]) -> list[str]:
    """The asks of a page for one address."""
    urls = []
    for ask in asks:
        path, _, wants = ask.partition("?")
        pairs = [pair.split("=", 1) for pair in wants.split("&") if pair]
        if query and any(not value.startswith(":") for _, value in pairs):
            continue  # that is what the plain address asks for
        url = "/".join(_encoded(params[part[1:]]) if part.startswith(":") else part
                       for part in path.split("/"))
        asked = "&".join(f"{key}={_encoded(query[value[1:]]) if value.startswith(':') else value}"
                         for key, value in pairs
                         if not value.startswith(":") or value[1:] in query)
        urls.append(url + (f"?{asked}" if asked else ""))
    return urls


def _requests(urls: list[str]) -> str:
    return (
        f"<script>{_WITH_APP}{_literal(urls)}.forEach(function(url){{"
        "var data=window.firstData=window.firstData||{};"
        '(data[url]=fetch(url,{cache:"no-store",headers:{accept:"application/json"}}))'
        ".catch(function(){})"
        "})</script>"
    )


def _drawing(first: dict[str, Any], name: str | None, sure: str) -> str:
    drawn, known = first["html"], ""
    if NAME in drawn:
        if name is None:
            sure = "frame"
        else:
            known = f"window.firstName={_literal(name)};"
        drawn = drawn.replace(NAME, html.escape(name or ""))
    return (
        f"\n<script>{_WITH_APP}(function(root){{{known}root.dataset.drawn={_literal(sure)};"
        f"root.innerHTML={_literal(drawn)};{first['settle']};"
        "root.onclick=function(event){window.firstPress=event.target};"
        f"{_literal(first['scripts'])}.forEach(function(src){{"
        'var link=document.createElement("link");link.rel="modulepreload";'
        'link.crossOrigin="";link.href=src;document.head.append(link)})'
        '})(document.getElementById("root"))</script>'
    )


def add(page: str, match: Match | None, query_string: str = "", name: str | None = None,
        found: bool = True) -> str:
    """``page``, the shell with its head and text (``api/seo.py``), with what makes the first paint.

    ``match`` is what ``api.seo.match`` found for its address, ``name`` what the page calls what it
    is about, and ``found`` is false when there is no such thing. Of the drawing only what the server
    is sure of shows: all of it for a plain address, the page's head for one with a query, on which
    the rest may depend, and else the frame around the view (theme.css, ``data-drawn``)."""
    first = pages().get(_pattern(match))
    if first is None:
        return page
    query = {key: value for key, value in parse_qsl(query_string) if not _MARKS.fullmatch(key)}
    asks = first["asks"] if found else [ask for ask in first["asks"] if "/:" not in ask]
    params = match.params if match else {}
    page = page.replace(REQUESTS, _requests(_urls(asks, params, query)), 1)
    sure = "frame" if not found else "head" if query else "page"
    return page.replace(ROOT_END, ROOT_END + _drawing(first, name, sure), 1)
