import { useEffect, useRef, useState } from "react";
import { useNavigate } from "react-router-dom";
import { getReviewCases, getReviewNext, getReviewStats } from "../api/client";
import type { ReviewOnly, ReviewStats, ReviewStratum } from "../api/types";
import { useApi } from "../hooks/useApi";
import { useListParams } from "../hooks/useListParams";
import { fmtDate, fmtInt, fmtPct } from "../lib/format";
import { orderStrata, QUEUE, stratumAccuracy, stratumLabel } from "../lib/reviewStrata";
import { Panel } from "../components/Panel";
import { Pager, pastTheEnd } from "../components/DataTable";
import { Async, EmptyState, visitorMessage } from "../components/States";
import { VerdictBadge } from "../components/VerdictBadge";

/** The span of days the cases were drawn on, served by /api/review/stats. It belongs on
    ReviewStats in api/types.ts; until it moves there it is optional, so the mock stats, which do
    not carry it, simply leave the sentence out. */
export type ReviewDrawn = { first: string | null; last: string | null };

/** One sentence that dates the queue: every case is a snapshot of the graph on its draw day. */
export function drawnSentence(drawn: ReviewDrawn | undefined): string | null {
  if (!drawn?.first || !drawn.last) return null;
  const first = fmtDate(drawn.first);
  const last = fmtDate(drawn.last);
  return first === last
    ? `Every case was drawn on ${first}, and each one shows the sources and the graph's answer as they stood that day.`
    : `The cases were drawn between ${first} and ${last}, and each one shows the sources and the graph's answer as they stood on the day it was drawn.`;
}
const ONLY_TABS: { key: ReviewOnly; label: string }[] = [
  { key: "unlabeled", label: "Unlabeled" },
  { key: "labeled", label: "Labeled" },
  { key: "all", label: "All" },
];

export function Review() {
  const navigate = useNavigate();
  const list = useListParams(QUEUE);
  const { offset, setOffset } = list;
  const type = list.filters.type || undefined;
  const only = list.filters.only;

  const stats = useApi(() => getReviewStats(), []);
  const drawn = drawnSentence((stats.data as (ReviewStats & { drawn?: ReviewDrawn }) | null)?.drawn);
  // keep: a page change dims the list in place instead of unmounting it with the pager; keyed by
  // the filter, so another queue (labeled, a stratum) opens with the loader, not this one's rows
  const page = useApi(() => getReviewCases(type, only, QUEUE.limit, offset), [type, only, offset], {
    keep: true,
    keepKey: `${type ?? ""}|${only}`,
  });
  const pickType = (t: string | undefined) => list.set({ filters: { type: t ?? "" } });
  // the chip that clears the kind goes with it: the words in its place take the focus, which would
  // fall to the body
  const cleared = useRef(false);
  const allKinds = useRef<HTMLSpanElement>(null);
  useEffect(() => {
    if (cleared.current) allKinds.current?.focus();
    cleared.current = false;
  }, [type]);

  const [startErr, setStartErr] = useState<string | null>(null);
  // the lookup's pending state: the button says what it is doing, and a second click while
  // it is in flight does not start a second lookup
  const [starting, setStarting] = useState(false);
  const startReviewing = async () => {
    if (starting) return;
    setStarting(true);
    setStartErr(null);
    try {
      const { next_case_id } = await getReviewNext(type);
      if (next_case_id !== null) {
        navigate(`/review/${next_case_id}${type ? `?type=${type}` : ""}`);
      } else {
        setStartErr(
          type ? `Nothing left to review in ${stratumLabel(type)}.` : "Nothing left to review.",
        );
      }
    } catch (e) {
      const raw = e instanceof Error ? e.message : "The API did not answer.";
      setStartErr(visitorMessage(raw) ?? raw);
    } finally {
      setStarting(false);
    }
  };

  const openCase = (caseId: number) => navigate(list.href(`/review/${caseId}`));

  return (
    <div className="view fadein">
      <header className="vhead">
        <div>
          <h1 className="vhead__title">Review</h1>
          <p className="vhead__desc">
            {stats.data ? `${fmtInt(stats.data.overall.total)} hard cases` : "Hard cases"}, each a
            decision the graph made about an object whose sources disagree. A person checks the
            decision and records a verdict, and the verdicts add up to an accuracy for each kind of
            mistake. Everyone can read the cases, but recording a verdict takes a review token.{" "}
            {drawn ? `${drawn} ` : null}
            {/* both, and theme.css shows the one for the device: the page is drawn before the app is
                there to ask it (firstPaint.tsx) */}
            <span className="with-touch">Open a case and pick a verdict.</span>
            <span className="with-keys">Open a case and press c, i, p or u for a verdict.</span>
          </p>
        </div>
        <div className="review-start">
          <button
            type="button"
            className="btn btn--go"
            onClick={startReviewing}
            aria-busy={starting || undefined}
          >
            {starting ? "Finding a case…" : "Start reviewing →"}
          </button>
          {startErr ? (
            <span className="hint" role="status">
              {startErr}
            </span>
          ) : null}
        </div>
      </header>

      <Async state={stats} loadingLabel="Loading progress">
        {(s) => <ProgressPanel stats={s} activeType={type} onPick={pickType} />}
      </Async>

      <Panel
        title="Cases"
        meta={
          <>
            {page.data ? `${fmtInt(page.data.total)} in filter` : ""}
            {stats.data && stats.data.overall.dossiers_ready > 0
              ? `${page.data ? " · " : ""}${fmtInt(stats.data.overall.dossiers_ready)} researched`
              : ""}
          </>
        }
        flush
      >
        <div className="review-filters">
          <div className="tabs tabs--sub">
            {ONLY_TABS.map((t) => (
              <button
                key={t.key}
                type="button"
                className={`tab${only === t.key ? " is-active" : ""}`}
                aria-pressed={only === t.key}
                onClick={() => list.set({ filters: { only: t.key } })}
              >
                {t.label}
              </button>
            ))}
          </div>
          {type ? (
            <button
              type="button"
              className="chip chip--clear"
              onClick={() => {
                cleared.current = true;
                pickType(undefined);
              }}
            >
              {stratumLabel(type)} ✕
            </button>
          ) : (
            <span ref={allKinds} tabIndex={-1} className="hint">
              All kinds
            </span>
          )}
        </div>
        <p className="hint" style={{ padding: "8px 14px 0" }}>
          Researched: an AI dossier is attached, nothing decided. Labeled: a human verdict is
          recorded. The bars above count labeled cases only.
        </p>

        <Async state={page} loadingLabel="Loading cases" loadingRows={10}>
          {(data) =>
            pastTheEnd(data.rows.length, data.total) ? (
              // a page past the end: the queue shrank under the visitor (anyone's label takes a
              // case out of the unlabeled queue), so say so and keep the way back
              <>
                <EmptyState
                  title="Nothing on this page"
                  message="The queue changed since it was counted. Go back a page."
                />
                <Pager offset={offset} limit={QUEUE.limit} total={data.total} shown={0} onOffset={setOffset} />
              </>
            ) : data.rows.length === 0 ? (
              <div className="state">
                <h2 className="state__title">Nothing here</h2>
                <span className="state__msg">
                  {only === "all" ? "No cases" : `No ${only} cases`}
                  {type ? ` in ${stratumLabel(type)}` : ""}.
                </span>
              </div>
            ) : (
              <>
                <ul className="case-list">
                  {data.rows.map((r) => (
                    <li key={r.case_id}>
                      <button className="case-row" onClick={() => openCase(r.case_id)}>
                        <span className="case-row__type" data-stratum={r.case_type}>
                          {stratumLabel(r.case_type)}
                        </span>
                        <span className="case-row__body">
                          <span className="case-row__subject num">
                            {r.subject_ref}
                            {r.has_dossier ? (
                              <span className="case-row__dot" title="AI research ready" role="img" aria-label="AI research ready" />
                            ) : null}
                          </span>
                          <span className="case-row__q">{r.question}</span>
                        </span>
                        {r.verdict ? (
                          <VerdictBadge verdict={r.verdict} />
                        ) : (
                          <span className="case-row__open" aria-hidden="true">
                            →
                          </span>
                        )}
                      </button>
                    </li>
                  ))}
                </ul>
                <Pager
                  offset={offset}
                  limit={QUEUE.limit}
                  total={data.total}
                  shown={page.loading ? undefined : data.rows.length}
                  onOffset={setOffset}
                />
              </>
            )
          }
        </Async>
      </Panel>
    </div>
  );
}

function ProgressPanel({
  stats,
  activeType,
  onPick,
}: {
  stats: ReviewStats;
  activeType: string | undefined;
  onPick: (type: string | undefined) => void;
}) {
  const strata = orderStrata(stats.strata);
  return (
    <Panel
      title="Progress by kind of case"
      meta={
        stats.accuracy_so_far !== null ? (
          <span className="acc-chip">
            accuracy so far <span className="num">{fmtPct(stats.accuracy_so_far * 100)}</span>
          </span>
        ) : (
          <span className="hint">0 labeled</span>
        )
      }
    >
      <div className="strata-grid">
        <StratumMeter
          label="All kinds"
          labeled={stats.overall.labeled}
          total={stats.overall.total}
          accuracy={stats.accuracy_so_far}
          active={activeType === undefined}
          onClick={() => onPick(undefined)}
        />
        {strata.map((s) => (
          <StratumMeter
            key={s.case_type}
            label={stratumLabel(s.case_type)}
            labeled={s.labeled}
            total={s.total}
            accuracy={accuracyFor(s)}
            active={activeType === s.case_type}
            onClick={() => onPick(s.case_type)}
          />
        ))}
      </div>
    </Panel>
  );
}

function accuracyFor(s: ReviewStratum): number | null {
  return stratumAccuracy(s);
}

function StratumMeter({
  label,
  labeled,
  total,
  accuracy,
  active,
  onClick,
}: {
  label: string;
  labeled: number;
  total: number;
  accuracy: number | null;
  active: boolean;
  onClick: () => void;
}) {
  const pct = total > 0 ? (labeled / total) * 100 : 0;
  const done = total > 0 && labeled >= total;
  return (
    <button
      type="button"
      className={`stratum-meter${active ? " is-active" : ""}`}
      aria-pressed={active}
      onClick={onClick}
    >
      <div className="stratum-meter__head">
        <span className="stratum-meter__label">{label}</span>
        {accuracy !== null ? (
          <span className="acc-chip acc-chip--sm">{fmtPct(accuracy * 100, 0)}</span>
        ) : null}
      </div>
      <div className="stratum-meter__track">
        <div
          className={`stratum-meter__fill${done ? " is-done" : ""}`}
          style={{ width: `${pct}%` }}
        />
      </div>
      <span className="stratum-meter__foot num">
        {fmtInt(labeled)} / {fmtInt(total)}
      </span>
    </button>
  );
}
