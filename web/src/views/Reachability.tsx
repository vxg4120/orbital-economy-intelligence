import { Fragment, memo, useCallback, useEffect, useMemo, useRef, useState, type ClipboardEvent } from "react";
import { Link, useSearchParams } from "react-router-dom";
import { getReachability, getReachabilityPasses, searchSatellites } from "../api/client";
import type {
  FccLicense,
  ReachabilityPassesResponse,
  ReachabilityResponse,
  ReachabilityRf,
  SatelliteSummary,
  SatnogsTransmitter,
  VisibleSatellite,
} from "../api/types";
import { useApi, type AsyncState } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { useRevealDetail } from "../hooks/useRevealDetail";
import { useSearchBox } from "../hooks/useSearchBox";
import { DASH, fmtDateTime, fmtInt, fmtNum } from "../lib/format";
import {
  cameDown,
  compass,
  fmtDuration,
  fmtLocal,
  hasLanded,
  nextStep,
  parseCoord,
  parseNorad,
  passLine,
  readPasted,
  readSpot,
  sweepCount,
  SWEEP_STEPS,
  UNKNOWN_NUMBER,
  untilNextTurn,
  whyNoPasses,
  type Spot,
} from "../lib/reach";
import { decayDate, operatorName, plural } from "../lib/stories";
import { MoreButton } from "../components/MoreButton";
import { Panel } from "../components/Panel";
import { StatusBadge } from "../components/StatusBadge";
import { Async, EmptyState, ErrorState, Loading } from "../components/States";

const FLOORS = ["0", "10", "20", "30"] as const;
/** What the address holds of the sweep itself, the defaults first. */
const SWEEP = {
  limit: SWEEP_STEPS[0],
  filters: { min: ["10", "0", "20", "30"], rf: ["only", "all"] },
} as const;
const SWEEP_SECONDS = 60;
const PASS_WINDOW_HOURS = 24;
/** The satellite most people come for. */
const STATION = { norad: 25544, name: "ISS (ZARYA)" };
/** The station alone has some forty transmitters, and the sweep is below them. */
const TX_SHOWN = 6;

/** Hz from the API -> "437.800 MHz". */
function fmtMHz(hz: number | null | undefined): string {
  if (hz === null || hz === undefined) return DASH;
  return `${(hz / 1e6).toFixed(3)} MHz`;
}

/** The downlink a ground listener is most likely to actually hear: confirmed
    entries beat unconfirmed ones, then the lowest frequency wins (VHF/UHF gear
    is common; microwave is not). */
function primaryDownlink(sat: VisibleSatellite): SatnogsTransmitter | null {
  const withDown = sat.satnogs.filter((t) => t.downlink_low !== null);
  if (withDown.length === 0) return null;
  const confirmed = withDown.filter((t) => !t.unconfirmed);
  const pool = confirmed.length > 0 ? confirmed : withDown;
  return pool.reduce((best, t) =>
    (t.downlink_low ?? Infinity) < (best.downlink_low ?? Infinity) ? t : best,
  );
}

/** What a sweep is asked for, apart from the place. */
interface Asked {
  minElev: number;
  rf: ReachabilityRf;
  limit: number;
}

interface SweepState {
  data: ReachabilityResponse | null;
  /** what `data` answers: while a new floor is on the buttons, the old one's rows are on screen */
  asked: Asked;
  loading: boolean;
  error: string | null;
}

export function Reachability() {
  const [params, setParams] = useSearchParams();
  const list = useListParams(SWEEP);
  const minElev = Number(list.filters.min);
  const rf = list.filters.rf;
  const norad = parseNorad(params.get("norad"));

  // The two fields. An address that names a place fills them: on arrival, on Back, and when Sweep
  // writes the rounded place there.
  const latParam = params.get("lat");
  const lonParam = params.get("lon");
  const [latText, setLatText] = useState(latParam ?? "");
  const [lonText, setLonText] = useState(lonParam ?? "");
  useEffect(() => {
    if (latParam === null || lonParam === null) return;
    setLatText(latParam);
    setLonText(lonParam);
  }, [latParam, lonParam]);

  const typed = readSpot(latText, lonText);
  const lat = typed?.lat ?? null;
  const lon = typed?.lon ?? null;
  // Debounce the typed coordinates so a half-typed longitude never fires a sweep.
  const [spot, setSpot] = useState<Spot | null>(typed);
  const settle = useCallback((next: Spot | null) => {
    setSpot((cur) => (cur && next && cur.lat === next.lat && cur.lon === next.lon ? cur : next));
  }, []);
  useEffect(() => {
    if (lat === null || lon === null) {
      settle(null);
      return;
    }
    const t = setTimeout(() => settle({ lat, lon }), 450);
    return () => clearTimeout(t);
  }, [lat, lon, settle]);

  // The visitor's place is only ever written to the address by a press: on Sweep, or on a
  // satellite. A place that the browser reported or that was typed stays out of it until then.
  const withPlace = () => {
    const next = new URLSearchParams(params);
    for (const [name, value] of [["lat", lat], ["lon", lon]] as const) {
      if (value === null) next.delete(name);
      else next.set(name, String(value));
    }
    return next;
  };
  const kept = readSpot(latParam ?? "", lonParam ?? "");
  const inAddress = kept !== null && spot !== null && kept.lat === spot.lat && kept.lon === spot.lon;

  const locate = useRef<HTMLButtonElement>(null);
  const pick = (id: number) => {
    const next = withPlace();
    next.set("norad", String(id));
    settle(typed);
    // the same satellite again is not a step for Back to undo, but it is shown again
    setParams(next, { replace: next.toString() === params.toString() });
    // what is missing now is the place, and the panel above says so
    if (!typed) locate.current?.focus();
  };
  const unpick = () => {
    const next = new URLSearchParams(params);
    next.delete("norad");
    setParams(next);
  };
  const lookup = useApi(
    async () => (norad === null ? null : { norad, results: (await searchSatellites(String(norad))).results }),
    [norad],
  );
  // for one render after a pick this is still the answer to the satellite before it
  const answer = lookup.data?.norad === norad ? lookup.data : null;
  const looking = norad !== null && answer === null && lookup.error === null;
  const sat = answer?.results.find((r) => r.norad_id === norad) ?? null;
  // A satellite that came down, or that nobody has catalogued, has no passes over any place.
  const flies = answer === null || (sat !== null && !hasLanded(sat.decay_date));

  // The sweep keeps the previous rows on screen while a refresh is in flight;
  // useApi clears data on every run, which would blank the table each minute.
  const [limit, setLimit] = useState<number>(SWEEP.limit);
  const [sweep, setSweep] = useState<SweepState>({
    data: null,
    asked: { minElev, rf, limit },
    loading: false,
    error: null,
  });
  const [nonce, setNonce] = useState(0);
  const resweep = useCallback(() => setNonce((n) => n + 1), []);
  // What a screen reader hears: the count, when the visitor asked for something else. The sweep of
  // every minute is silent.
  const [said, setSaid] = useState("");
  const answered = useRef("");

  useEffect(() => {
    if (!spot) {
      setSweep((s) => ({ ...s, data: null, loading: false, error: null }));
      return;
    }
    let cancelled = false;
    const asked = { minElev, rf, limit };
    setSweep((s) => ({ ...s, loading: true, error: null }));
    getReachability(spot.lat, spot.lon, asked)
      .then((r) => {
        if (cancelled) return;
        setSweep({ data: r, asked, loading: false, error: null });
        const question = [spot.lat, spot.lon, minElev, rf, limit].join(" ");
        if (answered.current !== question) setSaid(sweepCount(r, minElev, limit));
        answered.current = question;
      })
      .catch((err: unknown) => {
        if (!cancelled) {
          setSweep((s) => ({
            ...s,
            loading: false,
            error: err instanceof Error ? err.message : "Request failed",
          }));
        }
      });
    return () => {
      cancelled = true;
    };
  }, [spot, minElev, rf, limit, nonce]);

  // 60 s auto-refresh with a visible countdown. A hidden tab skips the fetch and
  // keeps counting, so a backgrounded terminal does not keep hitting the API.
  const [countdown, setCountdown] = useState(SWEEP_SECONDS);
  const tickRef = useRef(SWEEP_SECONDS);
  useEffect(() => {
    if (!spot) return;
    tickRef.current = SWEEP_SECONDS;
    setCountdown(SWEEP_SECONDS);
    const id = setInterval(() => {
      tickRef.current -= 1;
      if (tickRef.current <= 0) {
        tickRef.current = SWEEP_SECONDS;
        if (!document.hidden) resweep();
      }
      setCountdown(tickRef.current);
    }, 1000);
    return () => clearInterval(id);
  }, [spot, minElev, rf, resweep]);

  const sweepAgain = () => {
    // the button stays enabled while a sweep is in flight (disabling it would drop the
    // keyboard's focus); the second press is ignored here instead
    if (sweep.loading) return;
    tickRef.current = SWEEP_SECONDS;
    setCountdown(SWEEP_SECONDS);
    resweep();
  };
  const sweepNow = () => {
    if (!typed) return;
    const next = withPlace();
    if (next.toString() !== params.toString()) setParams(next);
    // a press right after typing does not wait for the pause; the new place is its own sweep
    if (spot && spot.lat === typed.lat && spot.lon === typed.lon) sweepAgain();
    else settle(typed);
  };

  /** Whoever copies a place from a map has both numbers in one text. */
  const paste = (set: (text: string) => void) => (e: ClipboardEvent) => {
    const read = readPasted(e.clipboardData.getData("text"));
    if (!read) return;
    e.preventDefault();
    if (read.length === 1) return set(read[0]);
    setLatText(read[0]);
    setLonText(read[1]);
  };

  const [geoNote, setGeoNote] = useState<string | null>(null);
  const [locating, setLocating] = useState(false);
  const useMyLocation = () => {
    if (!("geolocation" in navigator)) {
      setGeoNote("This browser does not offer geolocation. Type coordinates in by hand.");
      return;
    }
    if (locating) return;
    setLocating(true);
    setGeoNote(null);
    navigator.geolocation.getCurrentPosition(
      (pos) => {
        setLocating(false);
        setLatText(pos.coords.latitude.toFixed(2));
        setLonText(pos.coords.longitude.toFixed(2));
      },
      (err) => {
        setLocating(false);
        setGeoNote(
          err.code === err.PERMISSION_DENIED
            ? "The browser did not share your location. No problem: type coordinates in by hand. Two decimals, about a kilometre, are all this page uses."
            : "Could not get a position fix. Type coordinates in by hand.",
        );
      },
      { enableHighAccuracy: false, timeout: 10_000, maximumAge: 60_000 },
    );
  };

  const badCoord =
    (latText.trim() !== "" && parseCoord(latText, 90) === null) ||
    (lonText.trim() !== "" && parseCoord(lonText, 180) === null);
  // The rows and the list that draws them stay the same between two sweeps, so the countdown does
  // not draw a thousand rows again every second.
  const rows = useMemo(
    () => (sweep.data ? [...sweep.data.visible].sort((a, b) => b.elevation_deg - a.elevation_deg) : []),
    [sweep.data],
  );
  const [selected, setSelected] = useState<number | null>(null);
  const toggle = useCallback((id: number) => setSelected((cur) => (cur === id ? null : id)), []);

  const { asked } = sweep;
  const count = sweep.data ? sweepCount(sweep.data, asked.minElev, asked.limit) : "";
  const step = sweep.data ? nextStep(asked.limit, sweep.data.visible_total) : null;

  // More rows go in above the button that asked for them, and the last of them take it away. The
  // focus goes on to the first new row, unless the visitor is elsewhere by then.
  const body = useRef<HTMLDivElement>(null);
  const more = useRef<HTMLButtonElement>(null);
  const grownFrom = useRef<number | null>(null);
  useEffect(() => {
    const from = grownFrom.current;
    if (from === null || rows.length <= from) return;
    grownFrom.current = null;
    if (document.activeElement !== document.body && document.activeElement !== more.current) return;
    body.current?.querySelectorAll<HTMLElement>(".reach-row__open")[from]?.focus({ preventScroll: true });
  }, [rows]);

  // The seconds are no work for a browser that translates the page: it would send them off one by one.
  const sweepMeta = sweep.data ? (
    <>
      {`${sweep.loading ? "sweeping · " : ""}${count} · computed ${fmtDateTime(
        sweep.data.computed_at,
      )} · ${fmtInt(sweep.data.candidates_screened)} screened · next in `}
      <span translate="no">{`${countdown}s`}</span>
    </>
  ) : spot ? (
    "first sweep"
  ) : (
    "waiting for an observer"
  );

  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">Reachability</h1>
          <p className="vhead__desc">
            Stand somewhere and ask what the sky offers. Give the terminal a spot on Earth and it
            computes the active satellites above your horizon right now, the radio layers each one
            carries, and when the satellite of your choice comes over next. The geometry comes from
            public GP element sets no more than 14 days old, which cover nearly every active
            satellite but almost no debris or rocket bodies, the transmitters come from SatNOGS, and
            the licensing context comes from FCC filings.
          </p>
        </div>
      </header>

      <Panel
        title="Observer"
        meta={spot ? `${spot.lat}, ${spot.lon}` : "no observer set"}
      >
        {norad !== null && !spot && flies ? (
          <p className="reach-line">
            Where are you? Set a place, and this page lists the passes of{" "}
            {sat?.canonical_name ?? `NORAD ${norad}`} over it in the next {PASS_WINDOW_HOURS} hours.
          </p>
        ) : null}
        <form
          className="reach-controls"
          onSubmit={(e) => {
            e.preventDefault();
            sweepNow();
          }}
        >
          <button
            ref={locate}
            type="button"
            className="btn btn--go"
            onClick={useMyLocation}
            aria-busy={locating || undefined}
          >
            {locating ? "Locating" : "Use my location"}
          </button>
          <label className="reach-coord">
            <span className="label">Lat</span>
            <input
              className="vinput"
              type="number"
              step="any"
              min={-90}
              max={90}
              value={latText}
              onChange={(e) => setLatText(e.target.value)}
              onPaste={paste(setLatText)}
              placeholder="34.05"
              aria-label="Latitude in decimal degrees"
              autoComplete="off"
            />
          </label>
          <label className="reach-coord">
            <span className="label">Lon</span>
            <input
              className="vinput"
              type="number"
              step="any"
              min={-180}
              max={180}
              value={lonText}
              onChange={(e) => setLonText(e.target.value)}
              onPaste={paste(setLonText)}
              placeholder="-118.24"
              aria-label="Longitude in decimal degrees"
              autoComplete="off"
            />
          </label>
          <div className="reach-floor">
            <span className="label" aria-hidden="true">
              Above
            </span>
            <div className="tabs tabs--sub" role="group" aria-label="Minimum elevation above the horizon">
              {FLOORS.map((e) => (
                <button
                  key={e}
                  type="button"
                  className={`tab${list.filters.min === e ? " is-active" : ""}`}
                  aria-pressed={list.filters.min === e}
                  title={`Only satellites at least ${e}° above the horizon`}
                  onClick={() => list.set({ filters: { min: e } })}
                >
                  {e}°
                </button>
              ))}
            </div>
          </div>
          <div className="tabs tabs--sub" role="group" aria-label="Which satellites">
            <button
              type="button"
              className={`tab${rf === "only" ? " is-active" : ""}`}
              aria-pressed={rf === "only"}
              title="Only satellites with a cataloged transmitter or FCC license"
              onClick={() => list.set({ filters: { rf: "only" } })}
            >
              With radio data
            </button>
            <button
              type="button"
              className={`tab${rf === "all" ? " is-active" : ""}`}
              aria-pressed={rf === "all"}
              title="Every active satellite with a public element set, radio-silent ones included. Debris, rocket bodies and most dead satellites have no element set here, so they never appear."
              onClick={() => list.set({ filters: { rf: "all" } })}
            >
              All active
            </button>
          </div>
          <button type="submit" className="btn" disabled={!typed} aria-busy={sweep.loading || undefined}>
            Sweep now
          </button>
        </form>
        {geoNote ? <p className="hint">{geoNote}</p> : null}
        {badCoord ? (
          <p className="hint">
            Coordinates are decimal degrees: latitude -90 to 90, longitude -180 to 180.
          </p>
        ) : null}
        {spot ? (
          <p className="hint">
            {inAddress
              ? "This place is in the address of the page, so a reload or a shared link brings it back."
              : "Sweep now also puts this place, to two decimals, into the address of the page, so that a reload or a shared link brings it back."}
          </p>
        ) : null}
      </Panel>

      <Panel
        title="Next passes"
        meta={norad === null ? "of one satellite" : undefined}
      >
        <NextPasses
          norad={norad}
          looking={looking}
          sat={sat}
          flies={flies}
          spot={spot}
          minElev={minElev}
          onPick={pick}
          onClear={unpick}
        />
      </Panel>

      <Panel title="Above you now" meta={sweepMeta} flush>
        <p className="sr-only" role="status">
          {said}
        </p>
        {!spot ? (
          <EmptyState
            title="No observer set"
            message="Use your location, or type a latitude and longitude, and the terminal will sweep the sky above it."
          />
        ) : sweep.error && sweep.data === null ? (
          <ErrorState message={sweep.error} onRetry={sweepAgain} />
        ) : sweep.loading && sweep.data === null ? (
          <Loading label="Sweeping the sky" />
        ) : sweep.data && rows.length === 0 ? (
          <EmptyState
            title="Quiet sky"
            message={`Nothing${asked.rf === "only" ? " with radio data on record" : ""} is above ${asked.minElev}° here right now. Low orbits move fast; check back in a minute or two, or lower the elevation floor.`}
          />
        ) : sweep.data ? (
          <div ref={body}>
            {sweep.error ? (
              <p className="conflict-headline">
                Last sweep failed ({sweep.error}); showing the previous result.
              </p>
            ) : null}
            <VisibleTable rows={rows} spot={spot} minElev={minElev} selected={selected} onSelect={toggle} />
            <div className="pager">
              <span className="num">{count}</span>
              <span className="pager__spacer" />
              {step ? (
                <button
                  ref={more}
                  type="button"
                  className="btn"
                  aria-busy={sweep.loading || undefined}
                  onClick={() => {
                    if (sweep.loading) return;
                    grownFrom.current = rows.length;
                    setLimit(step.limit);
                  }}
                >
                  {step.label}
                </button>
              ) : null}
            </div>
          </div>
        ) : null}
      </Panel>

      <footer className="reach-attrib hint">
        {sweep.data?.attribution ??
          "Transmitter data from SatNOGS DB (https://db.satnogs.org), CC BY-SA 4.0."}{" "}
        Orbit geometry is computed from public GP element sets. FCC entries are license context
        matched at the operator or constellation level, not proof of an active emission at your
        location.
      </footer>
    </div>
  );
}

/* ---- one satellite, chosen by name ---------------------------------------- */

/** What the search can say beyond its rows (api/routers/satellites.py). Both are optional: the
    name that matched when it is not the satellite's own, and whether there were more matches than
    it returns. */
type Hit = SatelliteSummary & { matched_name?: string | null };
type Found = { results: Hit[]; truncated?: boolean };

/** Choose any satellite, up or not, and read when it comes over. */
function NextPasses({
  norad,
  looking,
  sat,
  flies,
  spot,
  minElev,
  onPick,
  onClear,
}: {
  norad: number | null;
  /** the catalog is being asked for that number; then what it knows, or null */
  looking: boolean;
  sat: SatelliteSummary | null;
  /** false once it is known to have no passes over any place */
  flies: boolean;
  spot: Spot | null;
  minElev: number;
  onPick: (norad: number) => void;
  onClear: () => void;
}) {
  const [q, setQ] = useState("");
  const box = useSearchBox(q, setQ);
  const asked = q.trim();
  const found = useApi<Found>(
    () => (asked ? searchSatellites(asked, true) : Promise.resolve({ results: [] })),
    [asked],
  );
  const matches = found.data?.results ?? [];
  const flying = matches.filter((r) => r.norad_id !== null && !hasLanded(r.decay_date));
  // One that came down is behind those, unless it has exactly the name that was typed and none with
  // that name is up.
  const wanted = flying.length > 0 && hasLanded(matches[0].decay_date) ? matches[0] : null;
  const name = sat?.canonical_name ?? `NORAD ${norad}`;
  // While a place is missing there is nothing to read here, and what asks for it is above.
  const heading = useRevealDetail<HTMLHeadingElement>({
    id: norad,
    ready: !looking && (spot !== null || !flies),
  });

  const pick = (id: number) => {
    // emptied without box.clear(), which would open the keyboard of a phone over the answer
    box.setDraft("");
    setQ("");
    onPick(id);
  };

  return (
    <>
      <form
        className="reach-controls"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          const typed = parseNorad(box.draft);
          if (typed !== null) pick(typed);
          else if (flying.length === 1 && !wanted && box.draft.trim() === asked) pick(flying[0].norad_id!);
          else box.commit();
        }}
      >
        <div className="searchbar searchbar--inline">
          <span className="searchbar__prompt" aria-hidden="true">
            ⌕
          </span>
          <input
            ref={box.ref}
            type="search"
            enterKeyHint="search"
            value={box.draft}
            onChange={(e) => box.setDraft(e.target.value)}
            placeholder="Name, NORAD number or COSPAR id"
            aria-label="Choose a satellite by name, NORAD number or COSPAR id"
            autoComplete="off"
            spellCheck={false}
          />
        </div>
        {norad === STATION.norad ? null : (
          <button
            type="button"
            className="chip chip--clear"
            title="Passes of the International Space Station"
            onClick={() => pick(STATION.norad)}
          >
            {STATION.name}
          </button>
        )}
      </form>
      {asked ? <Matches asked={asked} found={found} flying={flying} wanted={wanted} onPick={pick} /> : null}

      {norad === null ? (
        asked ? null : (
          <p className="hint">
            Choose a satellite to see when it comes over in the next {PASS_WINDOW_HOURS} hours, also
            when it is not up now.
          </p>
        )
      ) : (
        <div className="reach-chosen">
          <div className="reach-chosen__head">
            <h3 ref={heading} className="reach-chosen__name">
              {name}
            </h3>
            {sat ? (
              <span className="hint">
                NORAD <span className="num">{norad}</span> ·{" "}
                <Link to={`/resolver/${sat.satellite_id}`}>identity card</Link>
              </span>
            ) : null}
            <button
              type="button"
              className="chip chip--clear"
              aria-label={`Clear ${name}`}
              onClick={() => {
                onClear();
                box.ref.current?.focus();
              }}
            >
              Clear
            </button>
          </div>
          {looking ? (
            <Loading label="Looking it up" rows={3} />
          ) : sat && hasLanded(sat.decay_date) ? (
            <p className="reach-line">{cameDown(name, decayDate(sat))}</p>
          ) : spot ? (
            <SatDetail key={norad} norad={norad} spot={spot} minElev={minElev} />
          ) : flies ? (
            <p className="reach-line">
              No place is set yet. With one, you read here when {name} rises, how high it gets and when
              it sets.
            </p>
          ) : (
            <p className="reach-line">{UNKNOWN_NUMBER}</p>
          )}
        </div>
      )}
    </>
  );
}

/** The satellites a search found. One that has come down is not offered, because it has no passes,
    but it is counted: the first two answers to "ISS" landed in the 1970s. `wanted` came down and is
    the one whose name was typed, so the line begins with it. */
function Matches({
  asked,
  found,
  flying,
  wanted,
  onPick,
}: {
  asked: string;
  found: AsyncState<Found>;
  flying: Hit[];
  wanted: Hit | null;
  onPick: (norad: number) => void;
}) {
  if (found.error) return <ErrorState message={found.error} onRetry={found.reload} />;
  if (found.loading || !found.data) return <Loading label="Searching" rows={3} />;
  const { results, truncated } = found.data;
  const landed = results.filter((r) => r !== wanted && hasLanded(r.decay_date));
  const unnumbered = results.length - landed.length - flying.length - (wanted ? 1 : 0);
  const gone = (r: Hit) => cameDown(r.matched_name ?? r.canonical_name, decayDate(r));
  let line: string;
  if (flying.length > 0) {
    line = wanted
      ? `${gone(wanted)} ${plural(flying.length, "other satellite")} to choose from.`
      : `${plural(flying.length, "satellite")} to choose from.`;
    // They come last, so when the list ends with one, those that are not in it have come down as well.
    if (truncated && landed.includes(results[results.length - 1]))
      line += ` The other matches have a decay date${unnumbered ? " or no NORAD number" : ""} and are not offered.`;
    else if (truncated) line += " There are more: add to the name, or type the NORAD number.";
    else if (landed.length > 0)
      line += ` ${plural(landed.length, "more match has a decay date and is", "more matches have a decay date and are")} not offered.`;
  } else if (landed.length === 1 && results.length === 1) {
    line = gone(landed[0]);
  } else if (landed.length > 0) {
    line = unnumbered
      ? `${plural(landed.length, "match has", "matches have")} a decay date and ${fmtInt(unnumbered)} no NORAD number`
      : `${truncated ? "All" : `All ${fmtInt(landed.length)}`} matches have a decay date in the catalogs`;
    line += ", so this page has no passes for them.";
  } else if (results.length > 0) {
    line = "What matches has no NORAD number, and passes are looked up by that number.";
  } else {
    line = `No match for “${asked}”. Try part of a name, a NORAD number such as 25544 or a COSPAR id such as 1998-067A.`;
  }
  return (
    <>
      <p className="hint" role="status">
        {line}
      </p>
      {flying.length > 0 ? (
        <ul className="results reach-results">
          {flying.map((r) => (
            <li key={r.satellite_id}>
              <button type="button" className="result-row" onClick={() => onPick(r.norad_id!)}>
                <span className="result-row__name">{r.canonical_name}</span>
                <span className="result-row__meta">
                  <span className="num">{r.norad_id}</span>
                  {r.matched_name && r.matched_name !== r.canonical_name ? (
                    <span className="muted"> · also {r.matched_name}</span>
                  ) : null}
                  <span className="muted"> · {r.operator_name ? operatorName(r.operator_name) : "unattributed"}</span>
                </span>
                <StatusBadge status={r.canonical_status} />
              </button>
            </li>
          ))}
        </ul>
      ) : null}
    </>
  );
}

/* ---- the sweep ------------------------------------------------------------ */

const VisibleTable = memo(function VisibleTable({
  rows,
  spot,
  minElev,
  selected,
  onSelect,
}: {
  rows: VisibleSatellite[];
  spot: Spot;
  minElev: number;
  selected: number | null;
  onSelect: (noradId: number) => void;
}) {
  return (
    <div className="table-wrap">
      <table className="dtable">
        <thead>
          <tr>
            <th>Satellite</th>
            <th className="is-num">Elev</th>
            <th className="is-num">Azimuth</th>
            <th className="is-num">Range km</th>
            <th>Radio</th>
          </tr>
        </thead>
        <tbody>
          {rows.map((v) => {
            const open = selected === v.norad_id;
            return (
              <Fragment key={v.norad_id}>
                <tr
                  className={`is-link reach-row${open ? " is-open" : ""}`}
                  onClick={() => onSelect(v.norad_id)}
                >
                  <td>
                    {/* what presses it, presses the row */}
                    <button type="button" className="reach-row__open" aria-expanded={open}>
                      <span className="mono-hi">{v.name}</span>
                      <span className="muted">{` · ${v.norad_id}`}</span>
                    </button>
                  </td>
                  <td className="is-num">{fmtNum(v.elevation_deg, 1)}°</td>
                  <td className="is-num">
                    {fmtNum(v.azimuth_deg, 1)}° <span className="muted">{compass(v.azimuth_deg)}</span>
                  </td>
                  <td className="is-num">{fmtNum(v.range_km, 0)}</td>
                  <td>
                    <RfSummary sat={v} />
                  </td>
                </tr>
                {open ? (
                  <tr className="reach-expand">
                    <td colSpan={5}>
                      <div className="reach-detail">
                        <SatDetail norad={v.norad_id} spot={spot} minElev={minElev} layers={v} />
                      </div>
                    </td>
                  </tr>
                ) : null}
              </Fragment>
            );
          })}
        </tbody>
      </table>
    </div>
  );
});

/** Compact RF cell: the primary SatNOGS downlink in MHz + mode, and the first
    FCC call sign as a chip. Either layer can be absent. */
function RfSummary({ sat }: { sat: VisibleSatellite }) {
  const main = primaryDownlink(sat);
  const extraTx = sat.satnogs.length - (main ? 1 : 0);
  const callSign = sat.fcc.length > 0 ? sat.fcc[0].call_sign.split(" / ")[0] : null;
  if (!main && callSign === null) return <span className="dash">{DASH}</span>;
  return (
    <span className="inline">
      {main ? (
        <span>
          <span className="num mono-hi">{fmtMHz(main.downlink_low)}</span>
          {main.mode ? <span className="muted"> {main.mode}</span> : null}
          {extraTx > 0 ? <span className="muted"> +{extraTx}</span> : null}
        </span>
      ) : null}
      {callSign !== null ? (
        <span className="chip" title={sat.fcc.map((f) => f.call_sign).join(", ")}>
          {callSign}
          {sat.fcc.length > 1 ? ` +${sat.fcc.length - 1}` : ""}
        </span>
      ) : null}
    </span>
  );
}

/** One satellite over one place: when it passes, and what it sends. A row of the sweep brings its
    radio layers along; for a satellite chosen by name they come with the passes. */
function SatDetail({
  norad,
  spot,
  minElev,
  layers,
}: {
  norad: number;
  spot: Spot;
  minElev: number;
  layers?: Pick<VisibleSatellite, "satnogs" | "fcc">;
}) {
  const passes = useApi(
    () => getReachabilityPasses(spot.lat, spot.lon, norad, { hours: PASS_WINDOW_HOURS, minElev }),
    [norad, spot.lat, spot.lon, minElev],
    // the schedule stays on screen while it is asked for again
    { keep: true, keepKey: [norad, spot.lat, spot.lon, minElev].join(" ") },
  );
  const { data, reload } = passes;
  useEffect(() => {
    if (!data) return;
    const t = setTimeout(reload, untilNextTurn(data.passes, Date.now()));
    return () => clearTimeout(t);
  }, [data, reload]);

  const why = passes.error ? whyNoPasses(passes.error) : null;
  const radio = layers ?? data;
  const [allTx, setAllTx] = useState(false);
  return (
    <div className="reach-detail__cols">
      <section>
        <div className="reach-detail__head">
          <span className="label">Pass schedule</span>
          <span className="hint">next {PASS_WINDOW_HOURS} hours</span>
        </div>
        {why ? (
          <p className="reach-line">{why}</p>
        ) : (
          <Async state={passes} loadingLabel="Computing passes">
            {(p) => <PassTable p={p} minElev={minElev} />}
          </Async>
        )}
      </section>

      {radio ? (
        <section>
          <div className="reach-detail__head">
            <span className="label">Transmitters · SatNOGS</span>
            <span className="hint">{fmtInt(radio.satnogs.length)} cataloged</span>
          </div>
          {radio.satnogs.length === 0 ? (
            <p className="hint">No community-cataloged transmitters for this object.</p>
          ) : (
            <div className="tx-list">
              {(allTx ? radio.satnogs : radio.satnogs.slice(0, TX_SHOWN)).map((t, i) => (
                <Transmitter key={i} t={t} />
              ))}
            </div>
          )}
          {radio.satnogs.length > TX_SHOWN ? (
            <MoreButton open={allTx} onToggle={() => setAllTx((all) => !all)}>
              {allTx ? `Show the first ${TX_SHOWN}` : `Show all ${fmtInt(radio.satnogs.length)} transmitters`}
            </MoreButton>
          ) : null}

          <div className="reach-detail__head" style={{ marginTop: 14 }}>
            <span className="label">FCC licensing</span>
            <span className="hint">{plural(radio.fcc.length, "match", "matches")}</span>
          </div>
          {radio.fcc.length === 0 ? (
            <p className="hint">No FCC license match on record.</p>
          ) : (
            <div className="tx-list">
              {radio.fcc.map((f, i) => (
                <FccEntry key={i} f={f} />
              ))}
            </div>
          )}
        </section>
      ) : null}
    </div>
  );
}

/** The schedule: what it comes down to in a sentence, then every pass. */
function PassTable({ p, minElev }: { p: ReachabilityPassesResponse; minElev: number }) {
  const tz = Intl.DateTimeFormat().resolvedOptions().timeZone;
  const rises = p.passes.length > 0 && !p.passes[0].always_up;
  return (
    <>
      <p className="reach-line">{passLine(p.passes, minElev, p.window_hours)}</p>
      {rises ? (
        <div className="table-wrap">
          <table className="dtable">
            <thead>
              <tr>
                <th>Rise</th>
                <th>Peak</th>
                <th className="is-num">Max elev</th>
                <th>Set</th>
                <th className="is-num">Length</th>
              </tr>
            </thead>
            <tbody>
              {p.passes.map((x) => (
                <tr key={x.peak}>
                  <td>
                    {x.in_progress ? <span className="chip">up now</span> : null}{" "}
                    <PassEdge iso={x.rise} azimuth={x.rise_azimuth_deg} beyond={x.up_at_start && "before"} />
                  </td>
                  <td>
                    <PassEdge iso={x.peak} after={x.rise} azimuth={x.peak_azimuth_deg} />
                  </td>
                  <td className="is-num">{fmtNum(x.peak_elevation_deg, 1)}°</td>
                  <td>
                    <PassEdge
                      iso={x.set}
                      after={x.rise}
                      azimuth={x.set_azimuth_deg}
                      beyond={x.up_at_end && "after"}
                    />
                  </td>
                  <td className="is-num">
                    {x.up_at_start || x.up_at_end ? "over " : ""}
                    {fmtDuration(x.duration_s)}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      ) : null}
      <p className="hint">
        {rises ? `Times are in your time zone (${tz}). ` : ""}
        {rises && minElev > 0 ? `Rise and set are when it crosses ${minElev} degrees. ` : ""}
        Computed from the element set of {fmtDateTime(p.element_epoch)}
        {rises ? "; the older it is, the further off the times can be" : ""}.
        {p.passes.length > 0
          ? " A pass is when a radio can reach it. To see it, the sky must be dark where you are while the sun still shines on the satellite."
          : ""}
      </p>
    </>
  );
}

/** A moment of a pass and the direction to look in. `after`: the rise, whose day is not repeated.
    `beyond`: the scan ends before the real rise or set, so the moment is only a bound and has no
    direction. */
function PassEdge({
  iso,
  after,
  azimuth,
  beyond,
}: {
  iso: string;
  after?: string;
  azimuth: number;
  beyond?: "before" | "after" | false;
}) {
  return (
    <>
      {beyond ? `${beyond} ` : ""}
      <span className="num">{fmtLocal(iso, after)}</span>
      {beyond ? null : (
        <span className="muted">
          {" "}
          {compass(azimuth)} {fmtNum(azimuth, 0)}°
        </span>
      )}
    </>
  );
}

export function Transmitter({ t }: { t: SatnogsTransmitter }) {
  const down = fmtMHz(t.downlink_low);
  // SatNOGS gives most single frequencies both ends of a range, and a real one can be narrower
  // than the three decimals shown
  const downEnd = t.downlink_high === null ? down : fmtMHz(t.downlink_high);
  return (
    <div className="tx">
      <div className="tx__head">
        <span className="tx__desc">{t.description}</span>
        {t.unconfirmed ? (
          <span className="badge badge--conflict" title="SatNOGS marks this entry unconfirmed">
            <span className="badge__glyph" aria-hidden="true" />
            unconfirmed
          </span>
        ) : null}
      </div>
      <div className="tx__freq num">
        {t.downlink_low !== null ? (
          <>
            down {down}
            {downEnd !== down ? ` to ${downEnd}` : ""}
          </>
        ) : (
          <span className="muted">no downlink listed</span>
        )}
        {t.uplink_low !== null ? <span className="muted"> · up {fmtMHz(t.uplink_low)}</span> : null}
      </div>
      <div className="hint">
        {t.type}
        {t.mode ? ` · ${t.mode}` : ""}
        {t.baud ? ` · ${fmtInt(Math.round(t.baud))} Bd` : ""}
        {t.service && t.service !== "Unknown" ? ` · ${t.service}` : ""}
        {" · "}
        <CitationLink citation={t.citation} />
      </div>
    </div>
  );
}

/** SatNOGS citations are free text; link only the ones that are URLs. */
function CitationLink({ citation }: { citation: string }) {
  if (/^https?:\/\//i.test(citation)) {
    let label = "source";
    try {
      label = new URL(citation).hostname.replace(/^www\./, "");
    } catch {
      /* malformed URL: keep the generic label */
    }
    return (
      <a href={citation} target="_blank" rel="noreferrer">
        {label}
      </a>
    );
  }
  return <span>{citation}</span>;
}

function FccEntry({ f }: { f: FccLicense }) {
  const meta = [
    f.service,
    f.grant_type,
    f.match_tier ? `matched at ${f.match_tier} level` : null,
  ].filter(Boolean);
  return (
    <div className="tx">
      <div className="tx__head">
        <span className="chip">{f.call_sign}</span>
        {f.licensee ? <span className="tx__desc">{f.licensee}</span> : null}
      </div>
      {f.frequency_range ? <p className="fcc-bands num">{f.frequency_range}</p> : null}
      {meta.length > 0 ? <div className="hint">{meta.join(" · ")}</div> : null}
    </div>
  );
}
