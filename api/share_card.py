"""The picture a shared link previews with, drawn from the numbers of the page it leads to.

Every page used to preview one screenshot of the Overview, whatever satellite was shared. The
pages that have a head of their own (api/entity_head.py, api/bus_head.py, api/starlink_head.py) now
have a card of their own too: a satellite with its orbit and Earth drawn to one scale, an operator,
a company that builds satellites or a satellite bus with its fleet as a hundred squares, the Starlink
count with its history. Every other page previews ``web/public/og.png``, which scripts/make_og.py
draws here.

``satellite_card``, ``operator_card``, ``bus_card`` and ``starlink_card`` are pure and decide what a
card says, from the same row or payload the head is made of; ``draw`` turns a card into a PNG and
decides nothing. ``version`` changes only when a card would look different, so a link preview is fetched
again when a value changes. The typefaces in ``fonts/`` are the ones the pages use.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import io
import json
import math
import pathlib
from dataclasses import asdict, dataclass
from functools import lru_cache

from PIL import Image, ImageDraw, ImageFont
from PIL.PngImagePlugin import PngInfo

from api.operator_names import display_name
from identity.normalize import released_from_iss

SIZE = (1200, 630)
DESIGN = 1  # part of every version: raise it when the drawing changes
EARTH_KM = 6378.137  # what the perigee and apogee heights are measured from

_FONTS = pathlib.Path(__file__).resolve().parent / "fonts"
_DISPLAY, _MONO, _MONO_BOLD = (
    "Fraunces-SemiBold.ttf", "JetBrainsMono-Regular.ttf", "JetBrainsMono-SemiBold.ttf",
)

# web/src/theme.css
VOID, RULE = "#09090a", "#35353b"
INK, DIM, FAINT = "#ece9e1", "#a8a49b", "#8e8a81"
SIGNAL, CONFLICT, OK = "#82b4e8", "#f5a524", "#35d07a"

# canonical status -> (what the card calls it, its colour)
STATUS = {
    "ACTIVE": ("Active", "#35d07a"),
    "PARTIAL": ("Partly operational", "#4bb8c9"),
    "SPARE": ("Spare", "#8595b0"),
    "INACTIVE": ("Inactive", "#78828f"),
    "GRAVEYARD": ("Graveyard orbit", "#9a8ce0"),
    "DECAYED": ("No longer in orbit", "#c06a54"),
    "UNKNOWN": ("Status unknown", "#626d7e"),
}
_ACTIVE, _IDLE, _GONE = "#35d07a", "#78828f", "#c06a54"
# How a satellite's time in orbit ended ("reentered", "landed on the Moon": the words of
# api/entity_head.py), by its first word -> the label over the date. Without it, the date is what
# the catalogs say.
_ENDED = {"reentered": "Reentered", "landed": "Landed", "hit": "Impact", "broke": "Broke up"}


def _ended(how: str | None) -> str | None:
    return _ENDED.get((how or "").split(" ")[0])


# the catalogs a card can name, in this order, and the prefix their claims carry
_CATALOGS = (("SATCAT", "satcat", "#4da6ff"), ("GCAT", "gcat", "#4bb8c9"),
             ("Space-Track", "spacetrack", "#8595b0"))
CATALOG_NAMES = tuple(name for name, _, _ in _CATALOGS)
_CATALOG_COLOR = {name: color for name, _, color in _CATALOGS}

_KIND = {"PAYLOAD": "payload", "ROCKET_BODY": "rocket body", "DEBRIS": "debris"}
# attribute -> its name in "The catalogs disagree on ...", in the order they are listed in
_NOTE_WORD = {"canonical_status": "status", "status": "status", "decay_date": "decay date",
              "owner": "owner", "launch_date": "launch date", "object_type": "object type",
              "cospar_id": "COSPAR id", "name": "name"}
_NOTE_CHARS = 75  # what the line holds, in a type whose characters are all the same width


@dataclass(frozen=True)
class Fact:
    label: str
    value: str
    unit: str
    said: str  # the same in words, for the picture's alt text


@dataclass(frozen=True)
class Orbit:
    """Heights above the surface. ``last_seen`` is set when the orbit is not one the satellite is
    known to be on today: the day of its last element set."""
    perigee_km: float
    apogee_km: float
    last_seen: str | None = None


@dataclass(frozen=True)
class Fleet:
    active: int
    idle: int
    gone: int


@dataclass(frozen=True)
class Trend:
    values: tuple[int, ...]
    start: str
    end: str


@dataclass(frozen=True)
class Card:
    title: str
    status: str
    status_color: str
    line: str
    facts: tuple[Fact, ...]
    note: str
    disagrees: bool
    catalogs: tuple[str, ...]
    figure: Orbit | Fleet | Trend | None


# ---- what a card says ------------------------------------------------------------------------

# An element set this much older than today no longer says where a satellite is.
STALE_AFTER = dt.timedelta(days=30)


def _day(d: dt.date) -> str:
    return f"{d:%b} {d.day}"


def _date(d: dt.date) -> str:
    return f"{_day(d)}, {d.year}"


def _join(words: list[str]) -> str:
    return words[0] if len(words) == 1 else ", ".join(words[:-1]) + " and " + words[-1]


def _note(conflicts: list[str], doubt: str | None = None) -> str:
    words = list(dict.fromkeys(_NOTE_WORD.get(a, a.replace("_", " ")) for a in sorted(
        conflicts, key=lambda a: (list(_NOTE_WORD).index(a) if a in _NOTE_WORD else 99, a))))
    if not words:
        return doubt or "No disagreement between the catalogs is recorded"
    # as many of them as fit on the line, on which a doubt comes first
    start = f"{doubt}, and the" if doubt else "The"
    for n in range(len(words), 0, -1):
        rest = [f"{len(words) - n} more"] if n < len(words) else []
        note = f"{start} catalogs disagree on its {_join([*words[:n], *rest])}"
        if len(note) <= _NOTE_CHARS:
            return note
    return doubt or note


def _orbit(row: dict, decayed: bool, today: dt.date) -> Orbit | None:
    perigee, apogee, epoch = (row.get(k) for k in ("perigee_km", "apogee_km", "elements_epoch"))
    if perigee is None or apogee is None or epoch is None:
        return None
    perigee, apogee = sorted((float(perigee), float(apogee)))
    if not (math.isfinite(perigee) and math.isfinite(apogee)) or perigee <= -EARTH_KM:
        return None
    day = epoch.date() if isinstance(epoch, dt.datetime) else epoch
    seen = _date(day) if decayed or today - day > STALE_AFTER else None
    return Orbit(round(perigee), round(apogee), seen)


def _end(day: dt.date, how: str | None, known: str | None) -> Fact:
    """The date a satellite's time in orbit ended, no more exactly than a catalog gives it."""
    label = _ended(how) or "Decay date"
    unit, when = {"month": (f"{day:%B}", f"in {day:%B} {day.year}"),
                  "year": ("day not known", f"in {day.year}")}.get(
                      known, (_day(day), f"on {_date(day)}"))
    said = f"{label.lower()} {when}" if _ended(how) else (
        f"no longer in orbit, with the decay date {when.split(' ', 1)[1]} in the catalogs")
    return Fact(label, str(day.year), unit, said)


def satellite_card(row: dict, conflicts: list[str], *, owner: str | None = None,
                   how: str | None = None, known: str | None = None, doubt: str | None = None,
                   where: str | None = None, today: dt.date | None = None) -> Card:
    """The card for one satellite, from the row its page head is made of and what the head reads
    from it: ``owner`` in the head's words, ``how`` its time in orbit ended, how exactly that day
    is ``known`` ("day", "month" or "year") and what there is to ``doubt`` about it, and ``where``
    it is if not around Earth (api/place.py). A doubt can stand where the catalogs do not
    contradict each other: SATCAT gives a rocket body no status that could."""
    today = today or dt.datetime.now(dt.UTC).date()
    status = (row.get("canonical_status") or "UNKNOWN").upper()
    label, color = STATUS.get(status, (status.capitalize(), STATUS["UNKNOWN"][1]))
    decayed = status == "DECAYED"
    if decayed and _ended(how):
        label = how[:1].upper() + how[1:]
    norad, cospar = row.get("norad_id"), row.get("cospar_id")
    launched, decay = row.get("launch_date"), row.get("decay_date")
    # around Earth, and so the past of a craft that is elsewhere
    orbit = _orbit(row, decayed or where is not None, today)
    facts = []
    if norad is not None:
        facts.append(Fact("NORAD id", str(norad), cospar or "", f"NORAD id {norad}"
                          + (f" and COSPAR id {cospar}" if cospar else "")))
    elif cospar:
        facts.append(Fact("COSPAR id", cospar, "no NORAD id yet",
                          f"COSPAR id {cospar} and no NORAD id yet"))
    from_iss = released_from_iss(cospar)
    if from_iss:  # its launch date is the station's
        facts.append(Fact("Released", "ISS", "from the station",
                          "released from the International Space Station"))
    elif launched:
        facts.append(Fact("Launched", str(launched.year), _day(launched),
                          f"launched {_date(launched)}"))
    if decayed and decay:
        facts.append(_end(decay, how, known))
        # not for a lander, which left its orbit on the way, nor for remains that stay up
        if (launched and not from_iss and decay >= launched and known == "day"
                and how in ("reentered", None)):
            days = (decay - launched).days
            n, unit = ((f"{days / 365.25:.1f}", "years") if days >= 730
                       else (f"{days:,}", "day" if days == 1 else "days"))
            facts.append(Fact("In orbit for", n, unit, f"in orbit for {n} {unit}"))
    elif orbit and not orbit.last_seen:
        facts += [Fact(name, f"{km:,}", "km up", f"{name.lower()} {km:,} km up")
                  for name, km in (("Perigee", orbit.perigee_km), ("Apogee", orbit.apogee_km))]
    kind = _KIND.get(row.get("object_type") or "", "object")
    sources = {str(c.get("source") or "") for c in row.get("claims") or []}
    return Card(
        title=row["canonical_name"],
        status=label,
        status_color=color,
        line=" · ".join(filter(None, (
            kind, owner, None if decayed or not where else where.removeprefix("is ")))),
        facts=tuple(facts[:4]),
        note=_note(conflicts, doubt),
        disagrees=bool(conflicts or doubt),
        catalogs=tuple(name for name, prefix, _ in _CATALOGS
                       if any(s.startswith(prefix) for s in sources)),
        figure=orbit,
    )


def operator_card(row: dict) -> Card:
    """The card for one operator, from the row its page head is made of. One without a class is a
    SATCAT owner code (api/entity_head.py, _is_owner_code) and not presented as a company."""
    total, up, active = (row.get(k) or 0 for k in ("fleet_total", "fleet_on_orbit", "fleet_active"))
    code, parent = row.get("operator_class") is None, row.get("parent_name")
    objects = "object" if total == 1 else "objects"
    facts = (Fact("Cataloged", f"{total:,}", objects, f"{total:,} cataloged {objects}"),
             Fact("In orbit", f"{up:,}", "today", f"{up:,} in orbit today"),
             Fact("Active", f"{active:,}", "in the catalogs",
                  f"{active:,} active in the catalogs")) if total else ()
    about = " · ".join(filter(None, (row.get("country"), row.get("operator_class"))))
    if code:
        about = "" if row.get("country") == row["canonical_name"] else row.get("country") or ""
        note = ("Objects matched only to this code, not to an operator" if total
                else "No object is matched only to this code today")
    elif parent:
        note = f"Part of {display_name(parent)}"
    elif total:
        note = "Fleet counted from one resolved record per satellite"
    else:
        note = "Owns no cataloged object today"
    return Card(
        title=display_name(row["canonical_name"]),
        status="SATCAT owner code" if code else "Satellite operator", status_color=SIGNAL,
        line=about,
        facts=facts, note=note, disagrees=False, catalogs=CATALOG_NAMES,
        figure=Fleet(active, max(up - active, 0), max(total - up, 0)) if total else None,
    )


FEW = 5  # satellites that a median takes at least on a card, as on the leaderboard


def bus_card(what: str, figures: dict, *, full_name: str | None = None, makers: str | None = None,
             archived: str | None = None) -> Card:
    """The card for a company that builds satellites or for a satellite bus (``what``), from the
    figures of its page: api/bus_head.py knows its full name, who builds the bus, and the month of
    figures that only the archive still has."""
    total, up, active = (int(figures[k]) for k in ("fleet_total", "fleet_on_orbit", "fleet_active"))
    payloads = "payload" if total == 1 else "payloads"
    days = figures.get("median_days_to_operational")
    facts = [Fact("Cataloged", f"{total:,}", payloads, f"{total:,} cataloged {payloads}"),
             Fact("In orbit", f"{up:,}", "today", f"{up:,} in orbit today"),
             Fact("Active", f"{active:,}", "in the catalogs", f"{active:,} active in the catalogs")]
    if archived:
        facts = [Fact(f.label, f.value, f"in {archived}" if f.unit != payloads else f.unit,
                      f.said.replace(" today", "")) for f in facts]
        note = f"Last published in {archived}, no longer current"
    elif days is not None and figures["tto_n"] >= FEW:
        # rounded as the page rounds it: 72.5 is 73, and 72 to Python
        note = (f"Median of {figures['tto_n']:,} satellites: operational "
                f"{int(float(days) + 0.5):,} days after launch")
    else:
        note = "Fleet counted from one resolved record per satellite"
    return Card(
        title=figures["name"], status=what, status_color=SIGNAL,
        line=makers or " · ".join(filter(None, (figures.get("manufacturer_country"), full_name))),
        facts=tuple(facts), note=note, disagrees=False, catalogs=CATALOG_NAMES,
        figure=Fleet(active, max(up - active, 0), max(total - up, 0)),
    )


def starlink_card(p: dict) -> Card:
    """The card for /starlink, from the payload /api/starlink serves."""
    as_of = dt.date.fromisoformat(p["as_of"])
    first = dt.date.fromisoformat(p["first_launch"])
    launched, reentered, month = p["launched_total"], p["reentered_total"], p["reentered_30d"]
    facts = [Fact("Launched", f"{launched:,}", f"since {first.year}",
                  f"{launched:,} launched since {first.year}"),
             Fact("Reentered", f"{reentered:,}", f"{month:,} in 30 days",
                  f"{reentered:,} reentered, {month:,} of them in the last 30 days")]
    if p.get("operational") is not None:
        facts.append(Fact("Active", f"{p['operational']:,}", "in the catalogs",
                          f"{p['operational']:,} active in the catalogs"))
    facts.append(Fact(f"In {p['year']}", f"{p['launched_ytd']:,}", "launched",
                      f"{p['launched_ytd']:,} launched in {p['year']}"))
    months = [m["in_orbit"] for m in p.get("monthly") or [] if m.get("in_orbit") is not None]
    return Card(
        title=f"{p['in_orbit']:,}", status="Starlink satellites in orbit", status_color=OK,
        line=_date(as_of), facts=tuple(facts),
        note="Counted from one resolved record per satellite, updated daily", disagrees=False,
        catalogs=CATALOG_NAMES,
        figure=Trend(tuple(months), str(first.year), str(as_of.year)) if len(months) > 1 else None,
    )


def alt(card: Card) -> str:
    """The card in words, for ``og:image:alt``."""
    about = ", ".join(filter(None, (card.status, *card.line.split(" · "))))
    count = card.title[:1].isdigit() and card.status_color == OK and " in orbit" in card.status
    if not (count or about[1:2].isupper()):  # SATCAT stays SATCAT in the middle of a sentence
        about = about[:1].lower() + about[1:]
    head = f"{card.title} {about}" if count else f"{card.title}: {about}"
    numbers = "; ".join(f.said for f in card.facts)
    return ". ".join(filter(None, (head, numbers[:1].upper() + numbers[1:], card.note))) + "."


def version(card: Card) -> str:
    text = json.dumps([DESIGN, type(card.figure).__name__, asdict(card)], sort_keys=True)
    return hashlib.sha256(text.encode()).hexdigest()[:10]


# ---- drawing ---------------------------------------------------------------------------------

_SS = 2  # drawn at twice the size and scaled down, so circles and hairlines come out smooth
_LEFT, _RIGHT = 64, 1136
_COLUMN = 700  # width of the text column when there is a figure beside it
_FIG_LEFT, _FIG_TOP, _GROUND = 800, 118, 430  # the figure's box; its caption goes below


@lru_cache(maxsize=64)
def _font(name: str, size: int) -> ImageFont.FreeTypeFont:
    return ImageFont.truetype(str(_FONTS / name), size * _SS)


class _Pen:
    """ImageDraw in card pixels, whatever the scale drawn at."""

    def __init__(self) -> None:
        self.image = Image.new("RGB", (SIZE[0] * _SS, SIZE[1] * _SS), VOID)
        self.d = ImageDraw.Draw(self.image)

    def width(self, text: str, font: str, size: int, spacing: float = 0) -> float:
        return _font(font, size).getlength(text) / _SS + spacing * max(len(text) - 1, 0)

    def text(self, x: float, y: float, text: str, font: str, size: int, fill: str,
             anchor: str = "ls", spacing: float = 0) -> None:
        f = _font(font, size)
        if spacing:
            if anchor[0] == "r":
                x -= self.width(text, font, size, spacing)
            elif anchor[0] == "m":
                x -= self.width(text, font, size, spacing) / 2
            for ch in text:
                self.d.text((x * _SS, y * _SS), ch, font=f, fill=fill, anchor="l" + anchor[1])
                x += f.getlength(ch) / _SS + spacing
            return
        self.d.text((x * _SS, y * _SS), text, font=f, fill=fill, anchor=anchor)

    def line(self, x0: float, y0: float, x1: float, y1: float, fill: str, w: float = 1) -> None:
        self.d.line([(x0 * _SS, y0 * _SS), (x1 * _SS, y1 * _SS)], fill=fill,
                    width=max(1, round(w * _SS)))

    def path(self, points: list[tuple[float, float]], fill: str, w: float) -> None:
        self.d.line([(x * _SS, y * _SS) for x, y in points], fill=fill,
                    width=max(1, round(w * _SS)), joint="curve")

    def area(self, points: list[tuple[float, float]], fill: str) -> None:
        self.d.polygon([(x * _SS, y * _SS) for x, y in points], fill=fill)

    def rect(self, x0: float, y0: float, x1: float, y1: float, fill: str) -> None:
        self.d.rectangle([x0 * _SS, y0 * _SS, x1 * _SS - 1, y1 * _SS - 1], fill=fill)

    def disc(self, cx: float, cy: float, r: float, fill: str | None = None,
             outline: str | None = None, w: float = 1) -> None:
        self.d.ellipse([(cx - r) * _SS, (cy - r) * _SS, (cx + r) * _SS, (cy + r) * _SS],
                       fill=fill, outline=outline, width=max(1, round(w * _SS)))

    def png(self, stamp: str = "") -> bytes:
        info = PngInfo()
        if stamp:
            info.add_text("card", stamp)
        out = io.BytesIO()
        self.image.reduce(_SS).save(out, "PNG", pnginfo=info)
        return out.getvalue()


def _fit(pen: _Pen, text: str, font: str, sizes: tuple[int, ...], width: float) -> int:
    for size in sizes:
        if pen.width(text, font, size) <= width:
            return size
    return sizes[-1]


def _wrap(pen: _Pen, text: str, font: str, size: int, width: float, lines: int) -> list[str]:
    """``text`` in at most ``lines`` lines, the last one cut with an ellipsis if it must be."""
    out, line = [], ""
    for word in text.split(" "):
        trial = f"{line} {word}".strip()
        if pen.width(trial, font, size) <= width or not line:
            line = trial
        else:
            out.append(line)
            line = word
    out.append(line)
    if len(out) > lines or pen.width(out[-1], font, size) > width:
        out = out[:lines]
        while pen.width(out[-1] + "…", font, size) > width and out[-1]:
            out[-1] = out[-1][:-1]
        out[-1] = out[-1].rstrip(" .,·") + "…"
    return out


def _mix(a: str, b: str, t: float) -> str:
    pa, pb = (tuple(int(c[i : i + 2], 16) for i in (1, 3, 5)) for c in (a, b))
    return "#" + "".join(f"{round(x + (y - x) * t):02x}" for x, y in zip(pa, pb, strict=True))


def _earth(pen: _Pen, cx: float, cy: float, r: float) -> None:
    """Earth engraved with parallels, brighter on the side the light comes from."""
    pen.disc(cx, cy, r, fill=_mix(VOID, SIGNAL, 0.16))
    if r > 14:
        gap = max(r / 9, 5)
        n = int(r / gap)
        for i in range(-n, n + 1):
            y = i * gap
            half = math.sqrt(max(r * r - y * y, 0))
            edge = cx + half * 0.25
            pen.line(cx - half, cy + y, edge, cy + y, _mix(VOID, SIGNAL, 0.6), 1.2)
            pen.line(edge, cy + y, cx + half, cy + y, _mix(VOID, SIGNAL, 0.28), 1.2)
    pen.disc(cx, cy, r, outline=_mix(VOID, SIGNAL, 0.8), w=1.6)


def _dashes(points: list[tuple[float, float]], on: float = 9) -> list[list[tuple[float, float]]]:
    """A closed path cut into dashes ``on`` long with gaps of the same length."""
    out, dash, run, drawing = [], [points[0]], 0.0, True
    for (x0, y0), (x1, y1) in zip(points, points[1:], strict=False):
        run += math.hypot(x1 - x0, y1 - y0)
        dash.append((x1, y1))
        if run >= on:
            if drawing:
                out.append(dash)
            dash, run, drawing = [(x1, y1)], 0.0, not drawing
    return out


def _caption(pen: _Pen, text: str) -> None:
    pen.text(_FIG_LEFT + (_RIGHT - _FIG_LEFT) / 2, _GROUND + 38, text, _MONO, 17, DIM, "ms")


def _draw_orbit(pen: _Pen, orbit: Orbit, color: str) -> None:
    """Earth and the orbit in its own plane, at one scale, Earth's centre in the focus."""
    rp, ra = EARTH_KM + orbit.perigee_km, EARTH_KM + orbit.apogee_km
    a, b = (rp + ra) / 2, math.sqrt(rp * ra)
    width, height = _RIGHT - _FIG_LEFT - 12, _GROUND - _FIG_TOP
    # Earth sticks out of a low orbit's far side never, but bounds the drawing with it
    k = min(width / (2 * a), height / (2 * max(b, EARTH_KM)))
    cx = _FIG_LEFT + (_RIGHT - _FIG_LEFT) / 2
    cy = _FIG_TOP + height / 2
    ex = cx + (a - rp) * k  # the focus: perigee is to the right
    _earth(pen, ex, cy, max(EARTH_KM * k, 3))
    path = [(cx + a * k * math.cos(math.radians(t)), cy - b * k * math.sin(math.radians(t)))
            for t in range(0, 361)]
    stroke = INK if orbit.last_seen is None else _mix(VOID, INK, 0.6)
    for piece in [path] if orbit.last_seen is None else _dashes(path):
        pen.path(piece, stroke, 2)
    x, y = path[128]
    pen.disc(x, y, 15, fill=_mix(VOID, color, 0.35))
    pen.disc(x, y, 7, fill=color)
    _caption(pen, "Its orbit and Earth, to scale" if orbit.last_seen is None
             else f"Last tracked {orbit.last_seen}")


def squares(fleet: Fleet) -> tuple[list[int], bool]:
    """How many squares each group gets, and whether a square is one object. Up to 100 objects
    each has its own; a larger fleet gets 100 squares by largest remainder, none for nothing and
    at least one for something."""
    groups = [fleet.active, fleet.idle, fleet.gone]
    total = sum(groups)
    if total <= 100:
        return groups, True
    exact = [g * 100 / total for g in groups]
    out = [max(int(x), 1) if g else 0 for x, g in zip(exact, groups, strict=True)]
    while sum(out) < 100:
        i = max(range(3), key=lambda j: exact[j] - out[j])
        out[i] += 1
    while sum(out) > 100:
        i = max(range(3), key=lambda j: out[j] - exact[j] if out[j] > 1 else -math.inf)
        out[i] -= 1
    return out, False


def _draw_fleet(pen: _Pen, fleet: Fleet) -> None:
    counts, each = squares(fleet)
    n = sum(counts)
    across = 10 if n > 30 else max(math.ceil(math.sqrt(n * 1.3)), 1)
    down = math.ceil(n / across)
    pitch = min(280 / across, 270 / down, 62)
    left = _FIG_LEFT + (_RIGHT - _FIG_LEFT - across * pitch) / 2
    top = _FIG_TOP - 2 + (270 - down * pitch) / 2
    colors = [c for c, m in zip((_ACTIVE, _IDLE, _GONE), counts, strict=True) for _ in range(m)]
    inset = pitch * 0.09
    for i, color in enumerate(colors):
        x, y = left + (i % across) * pitch, top + (i // across) * pitch
        pen.rect(x + inset, y + inset, x + pitch - inset, y + pitch - inset,
                 _mix(VOID, color, 0.85))
    labels = [(c, t) for c, t, m in zip(
        (_ACTIVE, _IDLE, _GONE), ("active", "not active", "gone"), counts, strict=True) if m]
    width = sum(18 + pen.width(t, _MONO, 16) for _, t in labels) + 20 * (len(labels) - 1)
    x = _FIG_LEFT + (_RIGHT - _FIG_LEFT - width) / 2
    for color, t in labels:
        pen.rect(x, _GROUND - 11, x + 11, _GROUND, color)
        pen.text(x + 18, _GROUND, t, _MONO, 16, DIM)
        x += 18 + pen.width(t, _MONO, 16) + 20
    _caption(pen, "One square is one object" if each else "One square is 1% of the fleet")


def _draw_trend(pen: _Pen, trend: Trend) -> None:
    left, right, top, base = _FIG_LEFT, _RIGHT, _FIG_TOP + 14, _GROUND - 8
    peak = max(trend.values) or 1
    step = (right - left - 8) / (len(trend.values) - 1)
    points = [(left + i * step, base - v / peak * (base - top))
              for i, v in enumerate(trend.values)]
    pen.area([(left, base), *points, (points[-1][0], base)], _mix(VOID, SIGNAL, 0.22))
    pen.path(points, SIGNAL, 3)
    pen.disc(*points[-1], 15, fill=_mix(VOID, OK, 0.35))
    pen.disc(*points[-1], 7, fill=OK)
    pen.line(left, base, right, base, RULE)
    pen.text(left, _GROUND + 20, trend.start, _MONO, 17, DIM)
    pen.text(right, _GROUND + 20, trend.end, _MONO, 17, DIM, "rs")


def _frame(pen: _Pen, catalogs: tuple[str, ...], host: str) -> None:
    """What every card has: the site's name and what it is, the catalogs, and its address."""
    pen.disc(_LEFT + 7, 58, 13, fill=_mix(VOID, OK, 0.25))
    pen.disc(_LEFT + 7, 58, 7, fill=OK)
    pen.text(_LEFT + 30, 67, "Orbital Economy Terminal", _DISPLAY, 28, INK)
    pen.text(_RIGHT, 66, "ONE RECORD PER SATELLITE", _MONO, 17, FAINT, "rs", spacing=1.6)
    pen.line(_LEFT, 92, _RIGHT, 92, RULE)
    pen.line(_LEFT, 500, _RIGHT, 500, RULE)
    x = _LEFT
    for name in catalogs:
        pen.rect(x, 572, x + 4, 596, _CATALOG_COLOR[name])
        pen.text(x + 14, 590, name, _MONO, 17, DIM)
        x += pen.width(name, _MONO, 17) + 38
    pen.text(_RIGHT, 590, host, _MONO, 19, SIGNAL, "rs")


def _draw_note(pen: _Pen, note: str, marked: bool) -> None:
    pen.rect(_LEFT, 520, _LEFT + 4, 548, CONFLICT if marked else RULE)
    text = _wrap(pen, note, _MONO, 23, _RIGHT - _LEFT - 24, 1)[0]
    pen.text(_LEFT + 20, 542, text, _MONO, 23, INK if marked else DIM)


def draw(card: Card, host: str) -> bytes:
    """The card as a PNG; ``host`` is where the site is served, printed at the bottom right."""
    pen = _Pen()
    _frame(pen, card.catalogs, host)

    column = _COLUMN if card.figure else _RIGHT - _LEFT
    hero = isinstance(card.figure, Trend)
    sizes = (132, 112) if hero else (92, 84, 76, 68, 60, 54, 48)
    size = _fit(pen, card.title, _DISPLAY, sizes, column)
    titles = _wrap(pen, card.title, _DISPLAY, size, column, 1 if hero else 2)
    y = 130 + size * 0.86
    for t in titles:
        pen.text(_LEFT, y, t, _DISPLAY, size, INK)
        y += size * 1.02
    y += (62 if hero else 52) - size * 1.02

    pen.disc(_LEFT + 7, y - 8, 7, fill=card.status_color)
    ink = card.status_color if card.status != STATUS["UNKNOWN"][0] else DIM
    pen.text(_LEFT + 26, y, card.status, _MONO_BOLD, 25, ink)
    after = _LEFT + 26 + pen.width(card.status, _MONO_BOLD, 25) + 18
    room = _LEFT + column - after
    # beside the status as many parts as fit there, and the others on a line of their own. A little
    # smaller if that keeps them together: "United States · commercial" is 4 px too long
    parts = card.line.split(" · ")
    side = next((s for s in (25, 23) if pen.width(card.line, _MONO, s) <= room), 25)
    n = next((n for n in range(len(parts), 0, -1)
              if pen.width(" · ".join(parts[:n]), _MONO, side) <= room), 0)
    pen.text(after, y, " · ".join(parts[:n]), _MONO, side, DIM)
    if parts[n:]:
        below = " · ".join(parts[n:])
        small = _fit(pen, below, _MONO, (23, 21, 19), column - 26)
        pen.text(_LEFT + 26, y + 34, _wrap(pen, below, _MONO, small, column - 26, 1)[0],
                 _MONO, small, DIM)

    # the facts of a row are read side by side, so the longest sets the size of all
    step, base = _COLUMN / 4, 416
    value = min((_fit(pen, f.value, _DISPLAY, (52, 46, 40, 34, 28), step - 18)
                 for f in card.facts), default=0)
    unit = min((_fit(pen, f.unit, _MONO, (17, 16, 15), step - 14) for f in card.facts), default=0)
    for i, f in enumerate(card.facts):
        x = _LEFT + i * step
        pen.text(x, base - 60, f.label.upper(), _MONO, 15, FAINT, spacing=0.6)
        pen.text(x, base, f.value, _DISPLAY, value, INK)
        pen.text(x, base + 28, f.unit, _MONO, unit, DIM)

    if isinstance(card.figure, Orbit):
        _draw_orbit(pen, card.figure, card.status_color)
    elif isinstance(card.figure, Fleet):
        _draw_fleet(pen, card.figure)
    elif isinstance(card.figure, Trend):
        _draw_trend(pen, card.figure)
    _draw_note(pen, card.note, card.disagrees)
    return pen.png()


def site_stamp(host: str) -> str:
    """What the committed web/public/og.png must have been drawn for; written into the file, so
    that a test can tell a card left behind by a new design or a move to another address."""
    return f"{DESIGN} {host}"


def draw_site(host: str) -> bytes:
    """The card for every page that has none of its own. It carries no count, so it is never out
    of date: the figure is Earth and the three orbits most satellites are near, to scale."""
    pen = _Pen()
    _frame(pen, CATALOG_NAMES, host)
    y = 218
    for t in ("What is happening", "in orbit"):
        pen.text(_LEFT, y, t, _DISPLAY, 74, INK)
        y += 80
    for t in ("Launches, reentries, who owns what, and where", "the catalogs disagree."):
        pen.text(_LEFT, y, t, _MONO, 23, DIM)
        y += 36
    cx, cy, k = 968, 284, 158 / (EARTH_KM + 35786)
    for km, name, color in ((35786, "geostationary", INK), (20200, "GPS", DIM)):
        r = (EARTH_KM + km) * k
        pen.disc(cx, cy, r, outline=_mix(VOID, color, 0.75), w=1.6)
        pen.text(cx, cy - r + (36 if km > 30000 else 24), name, _MONO, 16, color, "ms")
    _earth(pen, cx, cy, EARTH_KM * k)
    pen.disc(cx, cy, (EARTH_KM + 550) * k + 1.5, outline=OK, w=2)
    pen.text(cx, cy + EARTH_KM * k + 26, "Starlink", _MONO, 16, OK, "ms")
    _draw_note(pen, "Earth and three busy orbits, to scale", False)
    return pen.png(site_stamp(host))
