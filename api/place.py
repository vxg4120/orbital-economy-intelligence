"""Where a craft is when it does not go around Earth alone, as SATCAT has it.

SATCAT files every object under the body it goes around (ORBIT_CENTER) and what it does there
(ORBIT_TYPE): the Roman telescope is at Earth's L2 point, Voyager 1 on its way out of the solar
system, a lander on the Moon. An element set describes an orbit around Earth, so none of them gets
a new one, and the last one of a craft that went to the Moon says where it was before it left. The
pages said no more than that there is none. A lander also has a decay date, and was counted among
the reentries.

A docked craft is filed under the NORAD number of what it is docked to, so its page can name the
station, and the station's page its visitors.

The codes are CelesTrak's: https://celestrak.org/satcat/satcat-format.php. One that is not listed
here says nothing, and neither does R/T, a craft that came back.
"""

from __future__ import annotations

_BODIES = {
    "SU": "the Sun", "ME": "Mercury", "VE": "Venus", "MO": "the Moon", "MA": "Mars",
    "JU": "Jupiter", "SA": "Saturn", "UR": "Uranus", "NE": "Neptune", "PL": "Pluto",
    "AS": "an asteroid", "CO": "a comet",
}
_POINTS = {
    **{f"EL{n}": f"is at Earth's L{n} point" for n in range(1, 6)},
    "EM": "is in the Earth-Moon system",
    "SS": "is on its way out of the solar system",
}
_CAME_DOWN = {"LAN": "landed on {}", "IMP": "hit {}"}

# SATCAT's newest word on satellite `s`.
PLACE_JOIN = """
LEFT JOIN LATERAL (
    SELECT r.orbit_center, r.orbit_type, r.decay_date FROM raw_satcat r
    WHERE r.norad_cat_id = s.norad_id ORDER BY r.ingest_run_id DESC LIMIT 1
) sc ON true
"""

# GCAT's key for the object with NORAD number s.norad_id: five digits up to 99999 and unpadded from
# 100000 on (lpad would cut S100123 down to S10012).
GCAT_KEY_SQL = """'S' || CASE WHEN s.norad_id < 100000 THEN lpad(s.norad_id::text, 5, '0')
                              ELSE s.norad_id::text END"""

# With that join, what satellite `s` is docked to, as satellite `host`.
HOST_JOIN = """
LEFT JOIN satellite host ON sc.orbit_type = 'DOC'
    AND host.norad_id = CASE WHEN sc.orbit_center ~ '^[0-9]{1,9}$' THEN sc.orbit_center::bigint END
"""

# Everything docked to the craft with the NORAD number %(norad_id)s, in the order of launch. A
# visitor that has left has a newer row, so only a craft's newest word counts, and one that is no
# longer in orbit is docked to nothing.
DOCKED_SQL = """
SELECT v.satellite_id, v.canonical_name AS name
FROM raw_satcat r
JOIN satellite v ON v.norad_id = r.norad_cat_id
LEFT JOIN mv_latest_satellite_status st ON st.satellite_id = v.satellite_id
WHERE r.orbit_type = 'DOC' AND r.orbit_center = %(norad_id)s::text
  AND r.ingest_run_id = (SELECT max(n.ingest_run_id) FROM raw_satcat n
                         WHERE n.norad_cat_id = r.norad_cat_id)
  AND r.norad_cat_id <> %(norad_id)s
  AND v.decay_date IS NULL AND st.canonical_status IS DISTINCT FROM 'DECAYED'
ORDER BY v.launch_date, v.norad_id
"""


def _in(codes) -> str:
    return "coalesce(sc.orbit_center IN ({}), false)".format(
        ", ".join(f"'{code}'" for code in codes))


# With that join, true for a satellite that is not around Earth, and for one that came down
# somewhere else. Neither is ever null.
AWAY_SQL = _in([*_BODIES, *_POINTS])
DOWN_ELSEWHERE_SQL = f"({_in(_BODIES)} AND coalesce(sc.orbit_type IN ('LAN', 'IMP'), false))"

# With that join, true for a satellite that has an end date because it broke up (C and E are GCAT's
# phases for a collision and an explosion), while SATCAT goes on listing its wreck in orbit. GCAT
# dates the breakup, so without this one counts as a payload that came down.
BROKE_UP_SQL = f"""(sc.decay_date IS NULL AND coalesce((
    SELECT rtrim(g.status, '? ') IN ('C', 'E') FROM raw_gcat_satcat g
    WHERE g.jcat = {GCAT_KEY_SQL} ORDER BY g.ingest_run_id DESC LIMIT 1), false))"""

# With that join, true for a satellite whose end is no reentry.
NO_REENTRY_SQL = f"({DOWN_ELSEWHERE_SQL} OR {BROKE_UP_SQL})"


def landing(center: str | None, kind: str | None) -> str | None:
    """What a craft did that came down on another body: "landed on the Moon", "hit Mars"."""
    if center in _BODIES and kind in _CAME_DOWN:
        return _CAME_DOWN[kind].format(_BODIES[center])
    return None


def place(center: str | None, kind: str | None) -> str | None:
    """Where a craft is, to complete "According to SATCAT, it ...". None for one around Earth."""
    if kind == "ORB" and center in _POINTS:
        return _POINTS[center]
    if kind == "ORB" and center in _BODIES:
        return f"is in orbit around {_BODIES[center]}"
    return landing(center, kind)
