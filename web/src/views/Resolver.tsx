import { Fragment, useEffect, useMemo, useState, type RefObject } from "react";
import { Link, useNavigate, useParams } from "react-router-dom";
import { MOCK, getSatellite, getSatelliteTrack, searchSatellites } from "../api/client";
import type {
  Assertion,
  Built,
  DockedCraft,
  Identifier,
  OwnershipSegment,
  SatelliteDetail,
  SearchResponse,
  StatusEvent,
} from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { useRevealDetail } from "../hooks/useRevealDetail";
import { useSearchBox } from "../hooks/useSearchBox";
import { satelliteTitle, useDocumentTitle } from "../seo";
import { fmtDate, fmtDateTime, fmtNum, fmtYear } from "../lib/format";
import { idIn } from "../lib/ids";
import { decayDate, longDate, operatorName, plural } from "../lib/stories";
import { Panel } from "../components/Panel";
import { ScrollList } from "../components/ScrollList";
import { StatusBadge } from "../components/StatusBadge";
import { SourceBadge } from "../components/SourceBadge";
import { OwnershipTimeline } from "../components/OwnershipTimeline";
import { LifeTrack } from "../components/LifeTrack";
import { Name } from "../components/Name";
import { Async, EmptyState, ErrorState, Loading } from "../components/States";

const EXAMPLES = [
  { id: 45440, label: "OneWeb L3-015 · changed owner in 2023" },
  { id: 23728, label: "Enhanced CRYSTAL 2105 · status conflict" },
  { id: 25544, label: "ISS (ZARYA)" },
  { id: 10321, label: "Voyager 1 · two names, one object" },
  // the catalog has no object without a NORAD number left; the offline data has
  ...(MOCK ? [{ id: 900001, label: "Analyst object · no NORAD" }] : []),
];

/** The search is all that this list keeps in the address. */
const HITS = { limit: 20 } as const;

/** What the results panel holds. The API stops at a page of hits, so the length of a list that was
    cut says nothing about the catalog. */
export function hitsLabel(found: SearchResponse | null): string {
  if (!found) return "";
  const n = found.results.length;
  return found.truncated ? `${n}+ hits, showing the first ${n}` : plural(n, "hit");
}

/** The catalogs number a satellite that left the station as a piece of the station's own launch and
    give it that date (released_from_iss in identity/normalize.py). */
export function releasedFromIss(cospar: string | null): boolean {
  return (cospar ?? "").startsWith("1998-067") && cospar !== "1998-067A";
}

/** When Space-Track expects the object down, and how old that prediction is, in the words of the
    page head (_prediction in api/entity_head.py). A date that has passed predicts nothing. */
export function reentryPrediction(
  p: SatelliteDetail["reentry_prediction"],
  today = new Date().toISOString().slice(0, 10),
): string | null {
  if (!p || p.predicted_date < today) return null;
  const issued = p.msg_epoch && longDate(new Date(p.msg_epoch).toISOString());
  const age = issued ? ` (prediction issued ${issued})` : "";
  return `Space-Track predicts reentry on ${longDate(p.predicted_date)}, ${fmtYear(p.predicted_date)}${age}.`;
}

/** The status is written down again every night, changed or not, so the nights that say the same
    become one entry. Its dates are the first and the last time it was seen, not the days on which
    the status began and ended. */
export function collapseStatusHistory(
  rows: StatusEvent[],
): { status: string; source: string; first: string; last: string }[] {
  const spans: ReturnType<typeof collapseStatusHistory> = [];
  // from the newest night back
  for (const h of [...rows].sort((a, b) => b.observed_at.localeCompare(a.observed_at))) {
    const day = fmtDate(h.observed_at);
    const span = spans[spans.length - 1];
    if (span?.status === h.canonical_status && span.source === h.source) span.first = day;
    else spans.push({ status: h.canonical_status, source: h.source, first: day, last: day });
  }
  return spans;
}

function groupBySource<T extends { source: string }>(items: T[]): [string, T[]][] {
  const map = new Map<string, T[]>();
  for (const it of items) {
    const arr = map.get(it.source) ?? [];
    arr.push(it);
    map.set(it.source, arr);
  }
  return Array.from(map.entries());
}

function groupByAttribute(items: Assertion[]): [string, Assertion[]][] {
  const map = new Map<string, Assertion[]>();
  for (const it of items) {
    const arr = map.get(it.attribute) ?? [];
    arr.push(it);
    map.set(it.attribute, arr);
  }
  return Array.from(map.entries());
}

export function Resolver() {
  const { satelliteId } = useParams<{ satelliteId: string }>();

  const list = useListParams(HITS);
  const box = useSearchBox(list.q, list.search, 180);
  // The hits stay while the next search is on its way, with what was searched for, so what is said
  // about them never describes the one that is still loading.
  const search = useApi<Found | null>(
    async () => (list.q.trim() ? { ...(await searchSatellites(list.q)), q: list.q } : null),
    [list.q],
    { keep: true },
  );

  const idNum = idIn(satelliteId);
  const detail = useApi<(SatelliteDetail & { asked: number }) | null>(
    async () => (idNum !== null ? { ...(await getSatellite(idNum)), asked: idNum } : null),
    [idNum],
  );
  // right after a pick it is still the satellite before, for one render
  const open = detail.data?.asked === idNum ? detail.data : null;
  const sat = open?.satellite;
  // A link from an older night can name a record that has been merged into another since. The API
  // answers with that one, and the address follows.
  const navigate = useNavigate();
  const survivor = sat && sat.satellite_id !== idNum ? list.href(`/resolver/${sat.satellite_id}`) : null;
  useEffect(() => {
    if (survivor) navigate(survivor, { replace: true });
  }, [survivor, navigate]);
  useDocumentTitle(sat ? satelliteTitle(sat.canonical_name, sat.norad_id, sat.cospar_id) : undefined);
  // while something is searched the card, or the word that there is none, opens beside the results,
  // and under them on a phone
  const opened = useRevealDetail({ id: satelliteId, ready: !search.loading && !detail.loading });
  // The page is about the one that is asked for: its card comes right after the search, and has the
  // whole width until somebody searches. So has the word that there is no such object, and nothing
  // moves when that comes instead.
  const about = satelliteId !== undefined;
  const alone = about && !list.q.trim();
  const missing = about && (idNum === null || /^404 /.test(detail.error ?? ""));
  // So the head of the search is left out when an object is opened alone. One that is there stays
  // while hits are picked and searches typed: without it everything moves up, and the second press
  // of a double click opened another satellite than the first.
  const [head, setHead] = useState<{ over?: string; shown: boolean }>({ shown: true });
  if (head.over !== satelliteId) setHead({ over: satelliteId, shown: !about || (head.shown && !alone) });
  // the name on the card is the heading of the page
  const card = idNum !== null && !detail.error;
  const Title = card ? "p" : "h1";

  return (
    <div className={`view fadein${about ? " view--open" : ""}`}>
      {head.shown ? (
        <header className={`vhead${card ? " vhead--aside" : ""}`}>
          <div>
            <Title className="vhead__title">Resolver</Title>
            <p className="vhead__desc">
              Search the resolved catalog, then read one object's full identity: every source's
              crosswalk, its temporal ownership, and where the sources disagree.
            </p>
          </div>
        </header>
      ) : card ? null : (
        <h1 className="sr-only">Resolver</h1>
      )}

      <form
        className="searchbar"
        role="search"
        onSubmit={(e) => {
          e.preventDefault();
          box.commit();
        }}
      >
        <span className="searchbar__prompt" aria-hidden="true">
          ⌕
        </span>
        <input
          ref={box.ref}
          type="search"
          name="q"
          enterKeyHint="search"
          value={box.draft}
          onChange={(e) => box.setDraft(e.target.value)}
          placeholder="Search by name, NORAD id, or COSPAR (e.g. Starlink, 25544, 1998-067A)"
          aria-label="Search objects by name, NORAD or COSPAR"
          autoComplete="off"
          spellCheck={false}
        />
      </form>

      <div className={alone ? undefined : "resolver-grid"}>
        {alone ? null : (
          <Panel
            title="Results"
            meta={<span role="status">{hitsLabel(search.data)}</span>}
            flush
          >
            <ResultsList
              q={list.q}
              found={search.data}
              loading={search.loading}
              error={search.error}
              reload={search.reload}
              activeId={idNum}
              to={(id) => list.href(`/resolver/${id}`)}
            />
          </Panel>
        )}

        <div className={`resolver-detail${about ? "" : " resolver-detail--idle"}`}>
          {!about ? (
            <EmptyState
              title="Select an object"
              message="Pick a search result to open its identity card."
            />
          ) : missing ? (
            <div ref={opened}>
              <EmptyState
                title="Not found"
                message={`No object with id “${satelliteId}”.`}
                // the number of a satellite in other catalogs is what an address is guessed with
                action={
                  alone ? (
                    <Link className="btn" to={`/resolver?q=${encodeURIComponent(satelliteId)}`}>
                      Search for it
                    </Link>
                  ) : null
                }
              />
            </div>
          ) : detail.error ? (
            <div ref={opened}>
              <ErrorState main message={detail.error} onRetry={detail.reload} />
            </div>
          ) : open === null ? (
            <CardAhead
              name={search.data?.results.find((r) => r.satellite_id === idNum)?.canonical_name}
            />
          ) : (
            <IdentityCard detail={open} heading={opened} />
          )}
        </div>
      </div>
    </div>
  );
}

/** The worked examples: the idle list, and the way back from a search that found nothing. */
function Examples() {
  return (
    <div className="results-empty">
      <span className="label">Try an example</span>
      <ul className="example-list">
        {EXAMPLES.map((e) => (
          <li key={e.id}>
            <Link to={`/resolver/${e.id}`}>{e.label}</Link>
          </li>
        ))}
      </ul>
    </div>
  );
}

/** What a search found, and what was searched for. */
export type Found = SearchResponse & { q: string };

export function ResultsList({
  q,
  found,
  loading,
  error,
  reload,
  activeId,
  to,
}: {
  /** what is asked for now */
  q: string;
  /** the last answer, which can still be the one to the search before */
  found: Found | null;
  loading: boolean;
  error: string | null;
  reload: () => void;
  activeId: number | null;
  /** where a result leads: its card, with the search kept beside it */
  to: (id: number) => string;
}) {
  if (!q.trim()) return <Examples />;
  // retyping the same query does not re-run the search, so a failure needs its Retry
  if (error) return <ErrorState message={error} onRetry={reload} />;
  // As high as a phone lets the list become (theme.css), so what is under it stays where it is. Above
  // an open card it is shorter: nobody can tell how many hits there will be.
  if (!found) return <Loading label="Searching" rows={activeId === null ? 13 : 4} />;
  return (
    <div className={loading ? "reloading" : undefined} aria-busy={loading || undefined}>
      {found.results.length === 0 ? (
        // Echo the query (in its own case: the title is uppercased), say which forms resolve, and put
        // the examples back — the placeholder that listed them is hidden once something is typed.
        <>
          <EmptyState
            title={
              <>
                No matches for <q className="state__q">{found.q}</q>
              </>
            }
            message="Search takes a name, a NORAD catalog number or a COSPAR designator — e.g. Starlink, 25544, 1998-067A."
          />
          <Examples />
        </>
      ) : (
        <ScrollList of={found.q}>
          {found.results.map((r) => (
            <li key={r.satellite_id}>
              <Link
                className={`result-row${activeId === r.satellite_id ? " is-active" : ""}`}
                aria-current={activeId === r.satellite_id ? "true" : undefined}
                to={to(r.satellite_id)}
              >
                <span className="result-row__name">{r.canonical_name}</span>
                <span className="result-row__meta">
                  {r.matched_name ? (
                    <span className="result-row__alias">also cataloged as {r.matched_name}</span>
                  ) : null}
                  <span className="num">{r.norad_id !== null ? r.norad_id : "—"}</span>
                  <span className="muted">
                    {` · ${r.operator_name ? operatorName(r.operator_name) : "unattributed"}`}
                  </span>
                </span>
                <StatusBadge status={r.canonical_status} />
              </Link>
            </li>
          ))}
        </ScrollList>
      )}
    </div>
  );
}

/** One source claim. GCAT's date is the end of a phase of the object's history, so when that
    phase did not end in a decay the row says so, because it sits under "decay_date". A decay
    date that the resolver set aside, because the object's element sets go on for more than
    thirty days after it, says that too. */
export function AssertionLine({ a }: { a: Assertion }) {
  return (
    <div className="assert-line">
      <SourceBadge source={a.source} />
      <span className="assert-val">
        {/* the blank keeps the code and its meaning apart where the text is read or copied */}
        {`${a.value} `}
        {a.meaning ? <span className="assert-mean">{a.meaning}</span> : null}
        {a.phase_end ? <span className="assert-note">end of a phase, not a decay</span> : null}
        {a.tracked_after ? <span className="assert-note">not used: tracked in orbit after this date</span> : null}
      </span>
      <span className="assert-when num">{fmtDate(a.observed_at)}</span>
    </div>
  );
}

/** Who holds the satellite today: the owner, and the partners of a joint one, each with a link to
    its fleet. */
export function Holders({
  segments,
  name,
  note,
}: {
  segments: OwnershipSegment[];
  name: string | null;
  /** what GCAT leaves open about them (owner_note in api/routers/satellites.py) */
  note?: string | null;
}) {
  if (!name) return <span className="dash">—</span>;
  const now = segments.filter((s) => s.valid_to === null);
  const owner = now.find((s) => s.role === "owner" && s.operator_name === name);
  const partners = now.filter((s) => s.role === "partner");
  const link = (s: OwnershipSegment) => (
    <Link to={`/operators/${s.operator_id}`}>{operatorName(s.operator_name)}</Link>
  );
  return (
    <>
      {owner ? link(owner) : operatorName(name)}
      {partners.length > 0 ? (
        <span className="kv__more">
          with{" "}
          {partners.map((p, i) => (
            <Fragment key={p.operator_id}>
              {i === 0 ? null : i === partners.length - 1 ? " and " : ", "}
              {link(p)}
            </Fragment>
          ))}
        </span>
      ) : null}
      {note ? <span className="kv__more">{note}</span> : null}
    </>
  );
}

/** Who built it, and on which bus: each leads to its page among the bus benchmarks. */
export function BuiltBy({ built }: { built: Built }) {
  const link = (slug: string | null, kind: string, name: string | null) =>
    slug ? <Link to={`/buses/${slug}?kind=${kind}`}>{name}</Link> : name;
  const doubt = (uncertain: boolean) => (uncertain ? ", uncertain in GCAT" : "");
  return (
    <>
      {built.maker_unit ? (
        <>
          {built.maker_unit}
          {doubt(built.maker_uncertain)}
          <span className="kv__more">
            counted under {link(built.maker_slug, "manufacturer", built.maker)}
          </span>
        </>
      ) : built.maker ? (
        <>
          {link(built.maker_slug, "manufacturer", built.maker)}
          {doubt(built.maker_uncertain)}
        </>
      ) : null}
      {built.bus ? (
        <span className={built.maker ? "kv__more" : undefined}>
          {built.maker ? "on " : null}
          {link(built.bus_slug, "bus", built.bus)}
          {doubt(built.bus_uncertain)}
        </span>
      ) : null}
    </>
  );
}

/** A station and what is docked to it, each with a link to the other's page. */
function Docked({ to, here }: { to?: DockedCraft | null; here?: DockedCraft[] }) {
  const link = (craft: DockedCraft) => <Link to={`/resolver/${craft.satellite_id}`}>{craft.name}</Link>;
  return (
    <>
      {to ? <p className="idhead__note">According to SATCAT, it is docked to {link(to)}.</p> : null}
      {here && here.length > 0 ? (
        <p className="idhead__note idhead__note--list">
          Docked to it, according to SATCAT:{" "}
          {here.map((craft, i) => (
            <Fragment key={craft.satellite_id}>
              {i === 0 ? null : ", "}
              {link(craft)}
            </Fragment>
          ))}
        </p>
      ) : null}
    </>
  );
}

/** The card until its satellite is there: the frame, and the name if anything knows it. */
function CardAhead({ name }: { name?: string }) {
  return (
    <div className="idcard stack ahead">
      <div className="idhead">
        <div>
          <Name name={name} className="idhead__name" />
          <div className="idhead__badges">
            <span className="badge">····</span>
          </div>
        </div>
        <div className="kv">
          {["NORAD", "COSPAR", "Operator", "Launch", "Decay"].map((k) => (
            <div className="kv__item" key={k}>
              <span className="kv__k">{k}</span>
              <span className="kv__v">····</span>
            </div>
          ))}
        </div>
      </div>
      <Loading label="Resolving object" rows={12} />
    </div>
  );
}

function IdentityCard({
  detail,
  heading,
}: {
  detail: SatelliteDetail;
  /** the ref of useRevealDetail */
  heading: RefObject<HTMLHeadingElement>;
}) {
  const s = detail.satellite;
  const conflicts = new Set(detail.conflicts);
  const names = detail.other_names ?? [];
  const prediction = reentryPrediction(detail.reentry_prediction);
  // passes are computed from an element set: most debris has none, and Voyager 1 passes over nobody.
  // One that went to the Moon has left its last one behind.
  const passes =
    s.canonical_status !== "DECAYED" && s.decay_date === null && !s.place && detail.latest_elements !== null;
  // the graph leaves the last owner's range open, and nobody has owned what burned up in 1988 since
  const gone =
    s.canonical_status === "DECAYED"
      ? { date: s.decay_date, said: s.decay_date === null ? "day unknown" : decayDate(s) }
      : null;
  const crosswalk = useMemo(() => groupBySource<Identifier>(detail.identifiers), [detail.identifiers]);
  const assertionGroups = useMemo(() => groupByAttribute(detail.assertions), [detail.assertions]);

  return (
    <div className="idcard stack">
      <div className="idhead">
        <div>
          <h1 ref={heading} className="idhead__name">
            {s.canonical_name}
          </h1>
          {names.length > 0 ? (
            <p className="idhead__aka">Also cataloged as {names.join(" and ")}</p>
          ) : null}
          <div className="idhead__badges">
            <StatusBadge status={s.canonical_status} />
            <span className="badge">{s.object_type}</span>
            {conflicts.size > 0 ? (
              <span className="badge badge--conflict">
                <span className="badge__glyph" aria-hidden="true" />
                {conflicts.size} conflicting {conflicts.size === 1 ? "attribute" : "attributes"}
              </span>
            ) : null}
          </div>
          {prediction ? <p className="idhead__note">{prediction}</p> : null}
          {s.ending ? (
            <p className="idhead__note">{s.ending}</p>
          ) : s.place ? (
            <p className="idhead__note">According to SATCAT, it {s.place}.</p>
          ) : null}
          <Docked to={detail.docked_to} here={detail.docked} />
          {passes && s.norad_id !== null ? (
            <p className="idhead__note">
              <Link to={`/reachability?norad=${s.norad_id}`}>See when it passes over you</Link>
            </p>
          ) : null}
        </div>
        <div className="kv">
          <div className="kv__item">
            <span className="kv__k">NORAD</span>
            <span className="kv__v">{s.norad_id !== null ? s.norad_id : <span className="dash">—</span>}</span>
          </div>
          <div className="kv__item">
            <span className="kv__k">COSPAR</span>
            <span className="kv__v">{s.cospar_id ?? <span className="dash">—</span>}</span>
          </div>
          <div className="kv__item">
            <span className="kv__k">Operator</span>
            <span className="kv__v">
              <Holders segments={detail.ownership} name={s.operator_name} note={s.owner_note} />
            </span>
          </div>
          <div className="kv__item">
            <span className="kv__k">Launch</span>
            <span className="kv__v">
              {fmtDate(s.launch_date)}
              {releasedFromIss(s.cospar_id) ? (
                <span className="kv__more">of the ISS, which released it later</span>
              ) : null}
            </span>
          </div>
          <div className="kv__item">
            <span className="kv__k">Decay</span>
            <span className="kv__v">{decayDate(s)}</span>
          </div>
          {detail.built ? (
            <div className="kv__item">
              <span className="kv__k">Built by</span>
              <span className="kv__v">
                <BuiltBy built={detail.built} />
              </span>
            </div>
          ) : null}
        </div>
      </div>

      <Panel
        title="Identifier crosswalk"
        meta={`object ${s.satellite_id} · ${detail.identifiers.length === 1 ? "1 id" : `${detail.identifiers.length} ids`} · by source`}
        flush
      >
        {crosswalk.length === 0 ? (
          <EmptyState title="No identifiers" />
        ) : (
          <div>
            {crosswalk.map(([source, ids]) => (
              <div className="crosswalk-src" key={source}>
                <div className="crosswalk-src__head">
                  <SourceBadge source={source} />
                  <span className="hint">{ids.length === 1 ? "1 id" : `${ids.length} ids`}</span>
                </div>
                {ids.map((id, i) => (
                  <div className="idpair" key={`${id.id_type}-${i}`}>
                    <span className="idpair__type">{id.id_type}</span>
                    <span className="idpair__val">{id.id_value}</span>
                    <span className="idpair__conf num">conf {fmtNum(id.confidence, 2)}</span>
                  </div>
                ))}
              </div>
            ))}
          </div>
        )}
      </Panel>

      <Panel
        title="Ownership timeline"
        meta={gone ? "the owner on record, up to its decay date" : "the owner on record, and since when"}
      >
        <OwnershipTimeline segments={detail.ownership} gone={gone} />
        {detail.ownership.length > 0 ? (
          <p className="hint">
            This shows a change of owner only where the site knows its date, so an earlier or a later owner can be
            missing.
          </p>
        ) : null}
      </Panel>

      <Panel title="Life track" meta="its altitude, day by day">
        <LifeTrackSection satelliteId={s.satellite_id} />
      </Panel>

      <div className="grid grid--2">
        <Panel title="Source assertions" meta="what each catalog says" flush>
          {assertionGroups.length === 0 ? (
            <EmptyState title="No assertions" />
          ) : (
            <div className="assert-list">
              {assertionGroups.map(([attr, rows]) => {
                const isConflict = conflicts.has(attr);
                return (
                  <div className={`assert-group${isConflict ? " is-conflict" : ""}`} key={attr}>
                    <div className="assert-group__head">
                      <span className="assert-attr">{attr.replace("_", " ")}</span>
                      {isConflict ? (
                        <span className="badge badge--conflict">
                          <span className="badge__glyph" aria-hidden="true" />
                          conflict
                        </span>
                      ) : null}
                    </div>
                    {rows.map((a, i) => (
                      <AssertionLine a={a} key={`${a.source}-${i}`} />
                    ))}
                  </div>
                );
              })}
            </div>
          )}
        </Panel>

        <Panel title="Status history" meta="latest first" flush>
          {detail.status_history.length === 0 ? (
            <EmptyState title="No status history" />
          ) : (
            <div className="assert-list">
              {collapseStatusHistory(detail.status_history).map((h, i) => (
                <div className="assert-line" key={i}>
                  <StatusBadge status={h.status} />
                  <span className="assert-val muted">
                    observed <span className="num">{h.first}</span>
                    {h.last === h.first ? null : <> to <span className="num">{h.last}</span></>}
                  </span>
                  <SourceBadge source={h.source} />
                </div>
              ))}
            </div>
          )}
        </Panel>
      </div>

      <Panel
        title={s.place && detail.latest_elements ? "Last orbit around Earth" : "Latest orbit"}
        meta={
          detail.latest_elements
            ? `element set of ${fmtDateTime(detail.latest_elements.epoch)}`
            : undefined
        }
      >
        {detail.latest_elements ? (
          // six cells, so that rows of three and of two both come out full
          <div className="orbit">
            <OrbitCell k="Perigee (km)" v={fmtNum(detail.latest_elements.perigee_km, 1)} />
            <OrbitCell k="Apogee (km)" v={fmtNum(detail.latest_elements.apogee_km, 1)} />
            <OrbitCell k="Inclination" v={`${fmtNum(detail.latest_elements.inclination, 3)}°`} />
            <OrbitCell k="Orbits per day" v={fmtNum(detail.latest_elements.mean_motion, 4)} />
            <OrbitCell k="Eccentricity" v={fmtNum(detail.latest_elements.eccentricity, 5)} />
            <OrbitCell k="Semi-major axis (km)" v={fmtNum(detail.latest_elements.semi_major_axis_km, 1)} />
          </div>
        ) : (
          <EmptyState
            title="No element set"
            message={
              s.place
                ? `An element set describes an orbit around Earth. According to SATCAT, this craft ${s.place}.`
                : "No GP elements on record. Element sets come from CelesTrak's list of active satellites and from Space-Track history since mid-2025 for eight operator fleets, so debris, rocket bodies, most inactive or reentered satellites, spacecraft that have left Earth orbit and classified objects whose elements are not published have none."
            }
          />
        )}
      </Panel>

      <Panel title="Merge audit" meta="no silent merges">
        {detail.merge_events.length === 0 ? (
          <span className="hint">No recorded merge events for this object.</span>
        ) : (
          <div className="stack stack--sm">
            {detail.merge_events.map((m, i) => (
              <MergeLine key={i} event={m} />
            ))}
          </div>
        )}
      </Panel>
    </div>
  );
}

/** One line of the merge audit. The details of nearly every event are the identifier that it tied
    to this object, so the line opens with it: folded away, all of a satellite's lines read the
    same but for the rule. Whatever else the resolver recorded stays behind the toggle. */
export function MergeLine({ event }: { event: SatelliteDetail["merge_events"][number] }) {
  const { source, id_type, id_value, ...rest } = event.details ?? {};
  const linked = [source, id_type, id_value].every((v) => typeof v === "string");
  return (
    <div className="footnote">
      {linked ? (
        <>
          <span className="mono-hi">{String(id_value)}</span> ({String(id_type)}, {String(source)}) ·
          rule {event.rule_fired}
        </>
      ) : (
        <>
          Rule <span className="mono-hi">{event.rule_fired}</span>
        </>
      )}
      {event.score !== null ? (
        <>
          {" "}
          · score <span className="num">{fmtNum(event.score, 3)}</span>
        </>
      ) : null}{" "}
      · <span className="num">{fmtDateTime(event.merged_at)}</span>
      <MergeDetails details={linked ? rest : (event.details ?? {})} />
    </div>
  );
}

/** A merge event's structured details as a key/value list behind a toggle, rather than the
    raw JSON string (escaped quotes and all) inline in the timeline. Nested values stay JSON,
    pretty-printed, so nothing the resolver recorded is hidden, only folded. */
function MergeDetails({ details }: { details: Record<string, unknown> }) {
  const entries = Object.entries(details);
  if (entries.length === 0) return null;
  return (
    <details className="merge-details">
      <summary className="muted">
        {entries.length} {entries.length === 1 ? "detail" : "details"}
      </summary>
      <dl className="kv-list">
        {entries.map(([k, v]) => (
          <div className="kv-list__row" key={k}>
            <dt className="mono-hi">{k}</dt>
            <dd className="num">
              {v !== null && typeof v === "object" ? JSON.stringify(v, null, 1) : String(v)}
            </dd>
          </div>
        ))}
      </dl>
    </details>
  );
}

function OrbitCell({ k, v }: { k: string; v: string }) {
  return (
    <div className="orbit__cell">
      <div className="orbit__k">{k}</div>
      <div className="orbit__v">{v}</div>
    </div>
  );
}

/** Fetches and renders the full LifeTrack for one object. A null-norad or history-less object
    resolves to an empty series and LifeTrack shows its own "no element-set history" state. */
function LifeTrackSection({ satelliteId }: { satelliteId: number }) {
  const track = useApi(() => getSatelliteTrack(satelliteId), [satelliteId]);
  return (
    <Async state={track} loadingLabel="Loading track">
      {(t) => <LifeTrack data={t} variant="full" />}
    </Async>
  );
}
