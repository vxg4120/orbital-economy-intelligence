/* =============================================================================
   Predicted reentries: what the page works out of Space-Track's weekly set
   (api/routers/reentries.py), apart from the markup.
   ============================================================================= */
import type { UpcomingReentries, UpcomingReentry } from "../api/types";
import { fmtInt } from "./format";
import { daysBetween, longDate, shortDate } from "./stories";

export type ReentryKind = "payload" | "rocket_body" | "debris" | "unknown";

/** One word for a row, and the word on the button that shows only those rows. */
export const KINDS: Record<ReentryKind, { one: string; many: string }> = {
  payload: { one: "Payload", many: "Payloads" },
  rocket_body: { one: "Rocket body", many: "Rocket bodies" },
  debris: { one: "Debris", many: "Debris" },
  unknown: { one: "Unknown", many: "Unknown type" },
};

/** An object the graph has not matched counts as unknown, as in the API's own counts. */
export function kindOf(x: UpcomingReentry): ReentryKind {
  const kind = (x.object_type ?? "").toLowerCase();
  return kind in KINDS ? (kind as ReentryKind) : "unknown";
}

/** A Starlink payload, by name, which is how the API counts them. A piece of one is debris. */
export function isStarlink(x: UpcomingReentry): boolean {
  return kindOf(x) === "payload" && (x.name ?? "").toLowerCase().startsWith("starlink");
}

const DAY_MS = 86_400_000;
const msOf = (day: string) => Date.parse(`${day}T00:00:00Z`);
const dayOf = (ms: number) => new Date(ms).toISOString().slice(0, 10);

/** The day the API counted from. It comes out of the answer and not off the visitor's clock, so
    the weeks and the ages agree with the rows, which that day cut. */
export function countedFrom(r: UpcomingReentries): string {
  return dayOf(msOf(r.predicted_through) - r.window_days * DAY_MS);
}

/** The last day the predictions speak about. Each set reaches a fixed number of days from the day
    it was issued, so nothing is known here of the last few days of the API's own window. */
export function coveredThrough(r: UpcomingReentries): string {
  if (r.as_of === null) return r.predicted_through;
  const reach = dayOf(msOf(r.as_of) + r.window_days * DAY_MS);
  return reach < r.predicted_through ? reach : r.predicted_through;
}

/** How far to trust a date. The usual rule for reentry forecasts: a fifth of the time left. */
export const HOW_SURE =
  "A date can be off by about a fifth of the time that is left: by a day or so for an object due in a week, by more than a week for one due in two months.";

/** The Monday of the week a day is in. */
export function weekOf(day: string): string {
  const ms = msOf(day);
  return dayOf(ms - ((new Date(ms).getUTCDay() + 6) % 7) * DAY_MS);
}

/** "Dec 22 to 27", "Dec 28 to Jan 3": a week's days, from `today` on in the week that is running,
    because the days before it hold no prediction. */
export function weekDates(monday: string, today: string): string {
  const first = monday < today ? today : monday;
  const last = dayOf(msOf(monday) + 6 * DAY_MS);
  if (first === last) return shortDate(last);
  const sameMonth = first.slice(0, 7) === last.slice(0, 7);
  return `${shortDate(first)} to ${sameMonth ? Number(last.slice(8)) : shortDate(last)}`;
}

/** "This week", "Next week", or null for the weeks that only their dates name. */
export function weekWord(monday: string, today: string): string | null {
  const weeks = Math.round(daysBetween(weekOf(today), monday) / 7);
  return weeks === 0 ? "This week" : weeks === 1 ? "Next week" : null;
}

/** Space-Track issues a set every Wednesday, and the site tries for 48 hours to get it. Past nine
    days a whole set is missing (docs/specs/spacetrack-reentry-predictions.md). */
const STALE_DAYS = 9;

/** Where the dates come from and how old they are. */
export function issuedLine(r: UpcomingReentries): string {
  const what = `These are predictions issued by Space-Track, not reentries. ${HOW_SURE}`;
  if (r.as_of === null) return `${what} When they were issued is not on record.`;
  const today = countedFrom(r);
  const age = daysBetween(r.as_of, today);
  const when =
    age <= 0
      ? "today"
      : age === 1
        ? `yesterday, on ${longDate(r.as_of)}`
        : `${fmtInt(age)} days ago, on ${longDate(r.as_of)}`;
  const newest = r.as_of;
  const older = r.rows.filter((x) => x.msg_epoch !== null && x.msg_epoch.slice(0, 10) < newest).length;
  // not "... on December 16. 21 objects are ...": after a day a figure reads as a decimal
  const only =
    older > 0
      ? ` Of the objects, ${fmtInt(older)} ${older === 1 ? "is" : "are"} only in an older set, as the last column shows.`
      : "";
  return `${what} The newest one here was issued ${when}.${only}`;
}

/** What to say when the weekly sets have stopped arriving, or null while they have not. */
export function staleLine(r: UpcomingReentries): string | null {
  if (r.as_of === null) return null;
  const age = daysBetween(r.as_of, countedFrom(r));
  if (age <= STALE_DAYS) return null;
  const gap = `Space-Track issues new predictions every week, and none has reached this site for ${fmtInt(age)} days.`;
  return r.rows.length === 0
    ? gap
    : `${gap} Objects may have come down since, and the dates below are less certain than usual.`;
}
