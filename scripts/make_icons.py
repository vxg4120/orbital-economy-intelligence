"""Draw the icons that phones, bookmarks and link previews ask for, from web/public/favicon.svg:
``python scripts/make_icons.py``.

A browser's tab takes the SVG. A phone's home screen wants a PNG that fills its whole square,
because the phone cuts the corners itself, and whatever still asks for /favicon.ico gets three
small sizes in one file. Run it again when the SVG changes; tests/test_icons.py fails until it is.
"""

from __future__ import annotations

import math
import xml.etree.ElementTree as ET
from pathlib import Path

from PIL import Image, ImageDraw

PUBLIC = Path(__file__).resolve().parent.parent / "web" / "public"
# Drawn this much larger and scaled down, which is what smooths the edges.
OVERSAMPLE = 8
# A phone may cut a circle out of the square, and only the middle 80% is sure to stay.
INSIDE = 0.9
SQUARES = {"apple-touch-icon.png": 180, "icon-192.png": 192, "icon-512.png": 512}
SMALL = (48, 32, 16)


def _outline(shape: ET.Element, out: float = 0.0) -> list[tuple[float, float]]:
    """A circle or an ellipse as a polygon, turned as its transform says, or the curve that runs
    ``out`` units outside it (inside, when negative). 360 points are more than an icon can show."""
    cx, cy = float(shape.get("cx")), float(shape.get("cy"))
    rx = float(shape.get("rx") or shape.get("r"))
    ry = float(shape.get("ry") or shape.get("r"))
    turn = shape.get("transform") or ""
    angle = math.radians(float(turn.removeprefix("rotate(").split()[0])) if turn else 0.0
    if turn and [float(x) for x in turn.rstrip(")").split()[1:]] != [cx, cy]:
        raise ValueError(f"only a turn around the shape's own middle is drawn: {turn}")
    points = []
    for i in range(360):
        t = math.radians(i)
        away = math.hypot(ry * math.cos(t), rx * math.sin(t))
        x = (rx + out * ry / away) * math.cos(t)
        y = (ry + out * rx / away) * math.sin(t)
        points.append((cx + x * math.cos(angle) - y * math.sin(angle),
                       cy + x * math.sin(angle) + y * math.cos(angle)))
    return points


def draw(size: int, *, square: bool) -> Image.Image:
    """The icon at one size: the SVG as it is, or its plate over the whole square and the rest a
    little smaller."""
    root = ET.parse(PUBLIC / "favicon.svg").getroot()
    width = float(root.get("viewBox").split()[2])
    scale = size * OVERSAMPLE / width
    big = Image.new("RGBA", (size * OVERSAMPLE,) * 2, (0, 0, 0, 0))
    pen = ImageDraw.Draw(big)

    def at(x: float, y: float) -> tuple[float, float]:
        shrink = INSIDE if square else 1.0
        return tuple((width / 2 + (v - width / 2) * shrink) * scale for v in (x, y))

    for shape in root:
        kind = shape.tag.rpartition("}")[2]
        if kind == "rect":
            full = (0, 0, big.width - 1, big.height - 1)
            pen.rounded_rectangle(full, 0 if square else float(shape.get("rx")) * scale,
                                  shape.get("fill"))
        elif kind in ("circle", "ellipse"):
            if shape.get("fill") != "none":
                pen.polygon([at(x, y) for x, y in _outline(shape)], shape.get("fill"))
            if shape.get("stroke"):
                half = float(shape.get("stroke-width")) / 2
                band = Image.new("L", big.size, 0)
                for edge, ink in ((half, 255), (-half, 0)):
                    ImageDraw.Draw(band).polygon(
                        [at(x, y) for x, y in _outline(shape, edge)], ink)
                big.paste(shape.get("stroke"), mask=band)
        else:
            raise ValueError(f"no rule to draw <{kind}>")
    return big.resize((size, size), Image.Resampling.LANCZOS)


def main() -> int:
    small = [draw(size, square=False) for size in SMALL]
    small[0].save(PUBLIC / "favicon.ico", sizes=[i.size for i in small], append_images=small[1:])
    for name, size in SQUARES.items():
        draw(size, square=True).convert("RGB").save(PUBLIC / name, optimize=True)
    for name in ("favicon.ico", *SQUARES):
        print(f"{name}: {(PUBLIC / name).stat().st_size:,} bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
