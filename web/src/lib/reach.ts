/* =============================================================================
   Reachability: what the page works out of its own address and of the API's
   answers, apart from the markup.
   ============================================================================= */
import type { ReachabilityResponse, SatellitePass } from "../api/types";
import { fmtInt, fmtNum } from "./format";
import { longDate } from "./stories";

export interface Spot {
  lat: number;
  lon: number;
}

/** The place on the ground, to two decimals: about a kilometre, which moves a pass by less than a
    second. Nothing finer than that leaves the page, neither in a request nor in its address. */
export function roundDeg(deg: number): number {
  return Math.round(deg * 100) / 100 + 0; // + 0 makes -0 a 0
}

export function parseCoord(text: string, bound: number): number | null {
  const t = text.trim();
  if (!t) return null;
  const n = Number(t);
  return Number.isFinite(n) && Math.abs(n) <= bound ? n : null;
}

const ANGLE = String.raw`([+−-]?)(\d+(?:\.\d+)?)\s*°?\s*([NSEW]?)`;
/** One angle, or two with a space between them, or with a comma if the second has a point. */
const PASTED = new RegExp(String.raw`^\s*${ANGLE}(?:(?:[,;]?\s+|[,;](?=[+−-]?\d+\.))${ANGLE})?\s*$`, "i");

/** The latitude and the longitude in a text from a map or an encyclopedia, "52.52, 13.405" or
    "33.87° S 151.21° E", or one of them, "−33.87" with a real minus sign. A number field drops what
    it does not know, without a word: it makes one number of two, and loses the hemisphere. null for
    a number that it reads right, and for anything else: "52,52" is one number with a comma. */
export function readPasted(text: string): string[] | null {
  const found = PASTED.exec(text);
  if (!found) return null;
  const [, sign, lat, half, sign2, lon, half2] = found;
  const angle = (s: string, number: string, h: string) => (/[−-]/.test(s) || /[SW]/i.test(h) ? "-" : "") + number;
  if (lon) return [angle(sign, lat, half), angle(sign2, lon, half2)];
  const one = angle(sign, lat, half);
  return one === text.trim() ? null : [one];
}

/** The place two fields spell, or null while they do not spell one. */
export function readSpot(lat: string, lon: string): Spot | null {
  const a = parseCoord(lat, 90);
  const b = parseCoord(lon, 180);
  return a === null || b === null ? null : { lat: roundDeg(a), lon: roundDeg(b) };
}

/** A NORAD number out of the address (?norad=25544) or out of the search field; null for anything
    else. */
export function parseNorad(text: string | null): number | null {
  return text !== null && /^[1-9]\d{0,8}$/.test(text.trim()) ? Number(text) : null;
}

export const aboveFloor = (minElev: number): string =>
  minElev === 0 ? "above the horizon" : `above ${minElev} degrees`;

/** How much of the sky the list shows: "highest 60 of 336 above 10 degrees". An older API sends no
    total, and then a full page is all that is known. */
export function sweepCount(d: ReachabilityResponse, minElev: number, asked: number): string {
  const shown = d.visible.length;
  const total = d.visible_total ?? (shown < asked ? shown : null);
  const above = aboveFloor(minElev);
  if (total === null) return `highest ${fmtInt(shown)} ${above}`;
  if (total > shown) return `highest ${fmtInt(shown)} of ${fmtInt(total)} ${above}`;
  return `${total > 1 ? "all " : ""}${fmtInt(total)} ${above}`;
}

/** The list grows in steps: sixty rows are quick to read, a whole sky is about a thousand. The last
    one is the most the API gives (MAX_VISIBLE in api/routers/reachability.py). */
export const SWEEP_STEPS = [60, 200, 500, 2000] as const;

/** What the button under a cut list offers next, or null when there is no more to show. */
export function nextStep(limit: number, total: number | undefined): { limit: number; label: string } | null {
  const next = SWEEP_STEPS.find((n) => n > limit);
  if (total === undefined || total <= limit || next === undefined) return null;
  return {
    limit: next,
    label: total <= next ? `Show all ${fmtInt(total)}` : `Show the highest ${fmtInt(next)}`,
  };
}

/* ---- directions, times and lengths ---------------------------------------- */

const WINDS = [
  "N", "NNE", "NE", "ENE", "E", "ESE", "SE", "SSE",
  "S", "SSW", "SW", "WSW", "W", "WNW", "NW", "NNW",
];
/** 16-wind compass point for an azimuth in degrees. */
export function compass(azimuthDeg: number): string {
  const norm = ((azimuthDeg % 360) + 360) % 360;
  return WINDS[Math.round(norm / 22.5) % 16];
}

/** An instant in the visitor's own time: the seconds only when it is today, the day only when it
    is not. `after` is the moment named just before it: its day is not said twice. */
function localParts(iso: string, after?: string): { day: string | null; time: string } | null {
  const d = new Date(iso);
  if (Number.isNaN(d.getTime())) return null;
  const p = (x: number) => String(x).padStart(2, "0");
  const hm = `${p(d.getHours())}:${p(d.getMinutes())}`;
  const day = d.toDateString();
  if (day === new Date().toDateString()) return { day: null, time: `${hm}:${p(d.getSeconds())}` };
  if (after !== undefined && day === new Date(after).toDateString()) return { day: null, time: hm };
  return { day: `${d.toLocaleString("en-US", { month: "short" })} ${d.getDate()}`, time: hm };
}

/** "14:32:10" today, "Dec 23 06:31" on another day, "06:31" after a moment of that day. */
export function fmtLocal(iso: string, after?: string): string {
  const at = localParts(iso, after);
  return at === null ? iso : at.day ? `${at.day} ${at.time}` : at.time;
}

/** The same inside a sentence: "at 14:32:10", "on Dec 23 at 06:31". */
function atLocal(iso: string, after?: string): string {
  const at = localParts(iso, after);
  return at === null ? iso : at.day ? `on ${at.day} at ${at.time}` : `at ${at.time}`;
}

export function fmtDuration(seconds: number): string {
  // round once, then split: rounding the remainder on its own gave "6m 60s" for 419.6
  const total = Math.round(seconds);
  const two = (x: number) => String(x).padStart(2, "0");
  const m = Math.floor(total / 60);
  if (m >= 60) return `${Math.floor(m / 60)}h ${two(m % 60)}m`;
  return m > 0 ? `${m}m ${two(total % 60)}s` : `${total}s`;
}

/* ---- one satellite -------------------------------------------------------- */

/** The schedule in a sentence: is it up, and if not, when does it come. */
export function passLine(passes: SatellitePass[], minElev: number, hours: number): string {
  const [first, next] = passes;
  const above = aboveFloor(minElev);
  if (!first) return `No pass ${above} here in the next ${hours} hours.`;
  const highest = `${fmtNum(first.peak_elevation_deg, 1)}°`;
  if (first.always_up)
    return `It stays ${above} all day: from here it neither rises nor sets. Its highest point is ${highest} in the ${compass(first.peak_azimuth_deg)}.`;
  const set = first.up_at_end
    ? `is still up ${atLocal(first.set, first.rise)}`
    : `sets ${atLocal(first.set, first.rise)} in the ${compass(first.set_azimuth_deg)}`;
  if (first.in_progress) {
    const rose = first.up_at_start
      ? `it has been up since before ${fmtLocal(first.rise)}`
      : `it rose ${atLocal(first.rise)} in the ${compass(first.rise_azimuth_deg)}`;
    return `Up now: ${rose} and ${set}.${next ? ` It comes back ${atLocal(next.rise)}.` : ""}`;
  }
  return `Next pass: it rises ${atLocal(first.rise)} in the ${compass(first.rise_azimuth_deg)}, is highest ${atLocal(first.peak, first.rise)} (${highest}) and ${set}.`;
}

/** Milliseconds until the schedule reads differently, because a pass begins or ends. The page asks
    again then, so "up now" is never said of a pass that is over. With nothing to wait for it is an
    hour; with every time behind it, which is a clock that runs ahead of the server's, a minute. */
export function untilNextTurn(passes: SatellitePass[], now: number): number {
  if (passes.length === 0) return 3_600_000;
  const turns = passes.flatMap((p) => (p.always_up ? [p.set] : [p.rise, p.set]));
  const ahead = turns.map((t) => Date.parse(t) - now).filter((ms) => ms > 0);
  return ahead.length > 0 ? Math.min(...ahead) + 1000 : 60_000;
}

export const UNKNOWN_NUMBER = "No satellite in the catalog has this NORAD number.";

/** Why the API gives no passes for a satellite, in a visitor's words. Null when the request failed
    for some other reason. The words it looks for are the 404s of api/routers/reachability.py. */
export function whyNoPasses(error: string): string | null {
  const down = /^404 (.+) has a decay date in the catalogs \(([^()]+)\) for \//.exec(error);
  if (down) return cameDown(down[1], down[2]);
  if (error.startsWith("404 no fresh elements"))
    return "This site has no element set from the last 14 days for this satellite, so its passes cannot be worked out.";
  if (error.startsWith("404 no satellite")) return UNKNOWN_NUMBER;
  return null;
}

/** Whether a cataloged decay date means the satellite is down. The API leaves one with a date that
    is still to come in the sweep (api/routers/reachability.py), and so does this page. */
export function hasLanded(decayed: string | null): boolean {
  return decayed !== null && decayed <= new Date().toISOString().slice(0, 10);
}

/** Neither "reentered" nor "no longer in orbit": the catalogs give a decay date to a lander on the
    Moon as well, and to a satellite that broke up and whose wreck still passes over. Nor "decayed",
    because Space-Track gives the date days before a satellite's status changes. The date is as
    decayDate and the API write it: a day, or only the month or the year. */
export function cameDown(name: string, date: string): string {
  const said = /^\d{4}-\d\d-\d\d$/.test(date) ? `${longDate(date)}, ${date.slice(0, 4)}` : date;
  return `${name} has a decay date in the catalogs (${said}), so this page has no passes for it.`;
}
