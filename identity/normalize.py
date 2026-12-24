"""Pure normalization primitives for the identity graph.

No DB, no I/O — table-driven, deterministic, unit-tested in isolation.
"""

from __future__ import annotations

import datetime as dt
import re
import unicodedata

# --- name normalization ------------------------------------------------------

_BRACKETED = re.compile(r"[\(\[\{][^\)\]\}]*[\)\]\}]")  # (v2), [+], {..}
_NONWORD = re.compile(r"[^\w\s]+", re.UNICODE)          # punctuation -> space
_ALPHA_DIGIT = re.compile(r"(?<=[^\W\d_])(?=\d)")        # starlink30042 -> starlink 30042
_DIGIT_ALPHA = re.compile(r"(?<=\d)(?=[^\W\d_])")        # 30042v -> 30042 v
_WS = re.compile(r"\s+")


def norm_name(s: str | None) -> str:
    """Canonicalize a satellite name for fuzzy matching.

    casefold -> drop bracketed suffixes -> punctuation to spaces -> split glued
    alpha/digit runs (unifies STARLINK-30042 / Starlink 30042 / STARLINK30042) ->
    collapse whitespace. Returns '' for empty/None input.
    """
    if not s:
        return ""
    s = str(s).casefold()
    s = _BRACKETED.sub(" ", s)
    s = _NONWORD.sub(" ", s)
    s = _ALPHA_DIGIT.sub(" ", s)
    s = _DIGIT_ALPHA.sub(" ", s)
    return _WS.sub(" ", s).strip()


# The combining character for each TeX accent mark. "\," is GCAT's own mark for a cedilla (TeX
# writes \c); the others are TeX's.
_TEX_ACCENTS = {
    "'": "\u0301", "`": "\u0300", "^": "\u0302", '"': "\u0308", "~": "\u0303", ",": "\u0327"}
_TEX_ACCENT = re.compile(r"""\\(['`^"~,])(?:\{([^\W\d_])\}|([^\W\d_]))""")


def tex_accents(s: str) -> str:
    """Write out the accents GCAT marks the way TeX does: F\\'ed\\'erale is Fédérale, and
    f\\"{u}r is für. A backslash that is not such a mark in front of a letter is left alone."""
    return _TEX_ACCENT.sub(
        lambda m: unicodedata.normalize("NFC", (m[2] or m[3]) + _TEX_ACCENTS[m[1]]), s)


def plain_name(name: str) -> str:
    """GCAT's spelling of a name as a reader expects it: accents in place of TeX marks, and no
    comma at the end, where GCAT cut off an address."""
    return tex_accents(name).rstrip(", ")


def gcat_org_name(org: dict) -> str:
    """The name of an organisation in GCAT's orgs.tsv: Name, but EName when Name is non-ASCII and
    an EName exists; fall back to the code."""
    name = org.get("name")
    if name and not name.isascii() and org.get("e_name"):
        name = org["e_name"]
    if not name:
        name = org.get("e_name") or org.get("short_name") or org["code"]
    return plain_name(name)


# --- COSPAR / international designator ----------------------------------------

# YYYY-NNNP(P)(P): 4-digit year, 1-3 digit launch number, 1-3 letter piece.
_COSPAR = re.compile(r"^\s*(\d{4})[-\s]?(\d{1,3})\s*([A-Za-z]{1,3})\s*$")


def gcat_catalog_number(jcat: str | None) -> int | None:
    """GCAT's S<n> is Satcat (NORAD) number n; other jcat families carry no number."""
    if not jcat or jcat[:1] != "S" or not jcat[1:].isdigit():
        return None
    return int(jcat[1:])


def norm_cospar(s: str | None) -> tuple[str | None, bool]:
    """Normalize a COSPAR/international designator to canonical ``YYYY-NNNP``.

    Returns ``(value, is_standard)``. SATCAT ``OBJECT_ID`` ('2023-054A') and GCAT
    piece strings both collapse to the same canonical string. Values that do not
    match the modern grammar (pre-1963 Greek-letter designators, junk) pass
    through upper-cased with ``is_standard=False`` so callers can still key on
    them without pretending they are clean.
    """
    if not s:
        return (None, False)
    raw = str(s).strip()
    if not raw:
        return (None, False)
    m = _COSPAR.match(raw)
    if not m:
        return (raw.upper(), False)
    year, num, piece = m.groups()
    return (f"{year}-{int(num):03d}{piece.upper()}", True)


# --- GCAT owner codes ---------------------------------------------------------


def gcat_owner_codes(value: str | None) -> list[str]:
    """The organisation codes in a GCAT owner value, in the order GCAT lists them. GCAT joins the
    owners of a shared satellite with "/" ('GSFC/ESA') and marks one it is unsure of with a
    trailing "?" ('NROC?'), which is not part of the code. A plain code gives itself."""
    parts = (part.strip().rstrip("?").strip() for part in (value or "").split("/"))
    return [code for code in parts if code]


# --- launched with something else ----------------------------------------------


def released_from_iss(cospar_id: str | None) -> bool:
    """Whether an object left the International Space Station. The catalogs number such a satellite
    as a piece of the station's own launch (1998-067A is the station) and give it that launch's
    date, 1998-11-20, so neither its launch date nor its time since then says how long it flew."""
    return (cospar_id or "").startswith("1998-067") and cospar_id != "1998-067A"


# --- orbital regime -----------------------------------------------------------

_GEO_LOW = 35786 - 500
_GEO_HIGH = 35786 + 500


def orbital_regime(perigee_km: float | None, apogee_km: float | None) -> str:
    """Classify an orbit as LEO | MEO | GEO | HEO | UNKNOWN from its altitudes.

    LEO: apogee < 2000 km. HEO: perigee < 2000 <= apogee (elliptical). GEO: both
    perigee and apogee inside 35786 +/- 500 km (near-circular geostationary band).
    MEO: everything else in between. UNKNOWN if either altitude is missing.
    """
    if perigee_km is None or apogee_km is None:
        return "UNKNOWN"
    try:
        p = float(perigee_km)
        a = float(apogee_km)
    except (TypeError, ValueError):
        return "UNKNOWN"
    if a < 2000:
        return "LEO"
    if p < 2000:  # and a >= 2000
        return "HEO"
    if _GEO_LOW <= p <= _GEO_HIGH and _GEO_LOW <= a <= _GEO_HIGH:
        return "GEO"
    return "MEO"


# --- object type --------------------------------------------------------------

# GCAT stores object type as a space-padded 12-byte SatType string whose *first* byte is the coarse
# class ('P      O', 'D  P', 'C  F', 'R3', 'PX-C---'); only byte 1 carries the class, so we key on
# the leading non-space character. That same key subsumes SATCAT's 'PAY'/'R/B'/'DEB'/'UNK' and the
# plain enum words 'PAYLOAD'/'ROCKET BODY'/'DEBRIS' (their first letters agree with the GCAT class).
# Source: GCAT SatType scheme, https://planet4589.org/space/gcat/web/intro/type.html (Byte 1: Coarse
# Type). Per-class decisions:
#   P  Payload            -> PAYLOAD      (incl. PX non-standard payloads, PA aliases, PH crewed)
#   S  Suborbital payload -> PAYLOAD      (sounding-rocket payload / reentry vehicle: still a payload)
#   R  Launch-vehicle stage -> ROCKET_BODY  (R1-R5; SATCAT 'R/B')
#   C  Component          -> DEBRIS       (separated subsystem hardware: fairing, adapter, deployer;
#                                          not a functioning payload -> debris-class, matching SATCAT)
#   D  Fragmentation debris -> DEBRIS     (SATCAT 'DEB')
#   X  Deleted            -> UNKNOWN      (catalog entry removed; no real object)
#   Z  Spurious           -> UNKNOWN      (tracking artifact; no real object)
_OBJECT_TYPE_BY_CLASS = {
    "P": "PAYLOAD",
    "S": "PAYLOAD",
    "R": "ROCKET_BODY",
    "C": "DEBRIS",
    "D": "DEBRIS",
    "X": "UNKNOWN",
    "Z": "UNKNOWN",
}


def canonical_object_type(s: str | None) -> str:
    """Map a source object-type code to PAYLOAD | ROCKET_BODY | DEBRIS | UNKNOWN.

    Whitespace is stripped before matching so GCAT's space-padded SatType codes ('P      O',
    'D  P', 'C  F', 'PX-C---') resolve on their leading coarse-type byte; SATCAT's 'PAY'/'R/B'/'DEB'
    and the plain enum words are covered by the same first-character key. Empty/unknown -> UNKNOWN.
    See _OBJECT_TYPE_BY_CLASS for the per-class rationale and the GCAT SatType source.
    """
    if not s:
        return "UNKNOWN"
    t = str(s).strip().upper()
    if not t:
        return "UNKNOWN"
    return _OBJECT_TYPE_BY_CLASS.get(t[0], "UNKNOWN")


# --- lenient date parsing (GCAT vague dates, UCS text, SATCAT DATE objects) ----

_MONTHS = {
    m.casefold(): i
    for i, m in enumerate(
        ["Jan", "Feb", "Mar", "Apr", "May", "Jun", "Jul", "Aug", "Sep", "Oct", "Nov", "Dec"],
        start=1,
    )
}
_ISO = re.compile(r"(\d{4})-(\d{1,2})-(\d{1,2})")
_TEXT_YMD = re.compile(r"(\d{4})\s+([A-Za-z]{3})\s+(\d{1,2})")
_TEXT_YM = re.compile(r"(\d{4})\s+([A-Za-z]{3})")
_MDY = re.compile(r"(\d{1,2})/(\d{1,2})/(\d{4})")
# Bare year, tolerating GCAT's trailing '?' uncertainty marker ('1971?' -> 1971). The full
# YMD/YM branches above already survive a trailing '?' because they use .search(); this keeps the
# bare-year branch consistent instead of silently dropping '1971?' to None. Decade forms ('2000s?')
# stay unparseable — the 's' breaks the anchor — because the specific year is genuinely ambiguous.
_YEAR_ONLY = re.compile(r"^\s*(\d{4})\s*\??\s*$")


def parse_date_loose(s) -> dt.date | None:
    """Best-effort parse of a date from SATCAT/GCAT/UCS forms; None if not parseable.

    Accepts ``datetime.date`` (SATCAT DATE columns) as-is, ISO 'YYYY-MM-DD',
    GCAT text 'YYYY Mon DD' / 'YYYY Mon' (day/month default to 1), US 'M/D/YYYY',
    and bare 'YYYY'. GCAT's trailing '?' uncertainty marker is tolerated on all of these
    (e.g. '1957 Dec  1 1000?', '1971?' -> the certain part). GCAT '-' sentinels, blanks, and
    genuinely-ambiguous decade forms ('2000s?') return None.
    """
    return _parse_date_and_precision(s)[0]


def has_day(s) -> bool:
    """Whether `s` parses to a date that gives its day: a date object, ISO 'YYYY-MM-DD',
    GCAT 'YYYY Mon DD' or US 'M/D/YYYY'. A month ('2024 May?') or a bare year ('2007?')
    parses to its first day, which is a placeholder rather than a day the source gave, so it
    returns False, and so does anything that does not parse."""
    return _parse_date_and_precision(s)[1] == "day"


def date_precision(s) -> str | None:
    """How much of its date a source gave: 'day', 'month' or 'year'; None if it does not parse."""
    return _parse_date_and_precision(s)[1]


def last_possible_day(s) -> dt.date | None:
    """The last day a source's date can mean: the date itself when it gives a day, the last day
    of the month for 'YYYY Mon', December 31 for a bare year. None if it does not parse."""
    d, precision = _parse_date_and_precision(s)
    if d is None or precision == "day":
        return d
    if precision == "year":
        return dt.date(d.year, 12, 31)
    first_of_next = dt.date(d.year + (d.month == 12), d.month % 12 + 1, 1)
    return first_of_next - dt.timedelta(days=1)


def dates_disagree(values) -> bool:
    """Whether the dates several sources give for one event cannot all be right. Each stands for
    every day it can mean, so '1966 Jan' agrees with '1966-01-30' and not with '1966-02-02', and
    they disagree when no day fits them all. A value that does not parse says nothing."""
    spans = [(first, last_possible_day(v)) for v in values if (first := parse_date_loose(v))]
    return bool(spans) and max(first for first, _ in spans) > min(last for _, last in spans)


def _parse_date_and_precision(s) -> tuple[dt.date | None, str | None]:
    """parse_date_loose's date and how much of it the source gave: 'day', 'month' or 'year',
    or (None, None) when it does not parse."""
    if s is None:
        return None, None
    if isinstance(s, dt.datetime):
        return s.date(), "day"
    if isinstance(s, dt.date):
        return s, "day"
    t = str(s).strip()
    if not t or t == "-":
        return None, None
    m = _ISO.search(t)
    if m:
        return _dated(_safe_date(int(m[1]), int(m[2]), int(m[3])), "day")
    m = _TEXT_YMD.search(t)
    if m and m[2].casefold() in _MONTHS:
        return _dated(_safe_date(int(m[1]), _MONTHS[m[2].casefold()], int(m[3])), "day")
    m = _TEXT_YM.search(t)
    if m and m[2].casefold() in _MONTHS:
        return _dated(_safe_date(int(m[1]), _MONTHS[m[2].casefold()], 1), "month")
    m = _MDY.search(t)
    if m:
        return _dated(_safe_date(int(m[3]), int(m[1]), int(m[2])), "day")
    m = _YEAR_ONLY.match(t)
    if m:
        return _dated(_safe_date(int(m[1]), 1, 1), "year")
    return None, None


def _dated(d: dt.date | None, precision: str) -> tuple[dt.date | None, str | None]:
    return (d, precision) if d is not None else (None, None)


def _safe_date(y: int, mo: int, d: int) -> dt.date | None:
    try:
        return dt.date(y, mo, d)
    except ValueError:
        return None
