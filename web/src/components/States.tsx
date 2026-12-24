import { useEffect, useLayoutEffect, useRef, type ReactNode } from "react";
import type { AsyncState } from "../hooks/useApi";
import { underTopBar } from "../lib/topBar";

// ragged line lengths so a skeleton reads as text-shaped, not as a progress bar
const SKELETON_WIDTHS = [92, 78, 86, 64, 90, 72, 82, 58];

/** Loading state. With `rows`, a skeleton block about the height of what it replaces,
    so the page does not jump when data lands; without, the compact spinner. A `tall` one stands
    for the main part of a page, and what follows is left out until that is there (theme.css). */
export function Loading({
  label = "Fetching",
  rows,
  tall,
}: {
  label?: string;
  rows?: number;
  tall?: boolean;
}) {
  if (rows && rows > 0) {
    return (
      <div className={`state state--skeleton${tall ? " ahead" : ""}`} role="status" aria-live="polite">
        <span className="state__title">{label}…</span>
        {Array.from({ length: rows }, (_, i) => (
          <span
            key={i}
            className="skeleton"
            aria-hidden="true"
            style={{ width: `${SKELETON_WIDTHS[i % SKELETON_WIDTHS.length]}%` }}
          />
        ))}
      </div>
    );
  }
  return (
    <div className="state state--loading" role="status" aria-live="polite">
      <span className="spinner" aria-hidden="true" />
      <span className="state__title">{label}…</span>
    </div>
  );
}

const REASON_PHRASES = /^(bad request|unauthorized|forbidden|not found|method not allowed|not acceptable|request timeout|conflict|gone|payload too large|unprocessable (entity|content)|too many requests|internal server error|bad gateway|service unavailable|gateway timeout)$/i;

/** Fetch failures in visitor words. The raw message (it can quote an API path) moves
    to the title attribute; anything unrecognised is shown as-is. */
export function visitorMessage(raw: string): string | null {
  // Chrome "Failed to fetch", Firefox "NetworkError when attempting…", Safari "Load failed"
  if (/^(Failed to fetch|NetworkError\b|Load failed)/i.test(raw)) {
    return "The API did not answer. Check your connection, then retry.";
  }
  const timeout = /^No answer from the API within (\d+)s\b/.exec(raw);
  if (timeout) {
    return `The API took longer than ${timeout[1]} seconds to answer. It may be busy; retry in a moment.`;
  }
  if (/^not json\b.* for \//i.test(raw) || /unexpected token|json\.parse|not valid json/i.test(raw)) {
    return "The API answered with something that is not data. It may be restarting; retry in a moment.";
  }
  const status = /^(\d{3}) (.*) for \//.exec(raw);
  if (status) {
    const code = Number(status[1]);
    const text = status[2].trim();
    if (code === 404) return "Nothing in the catalog answers to that address.";
    if (code === 429) return "Too many requests at once. Wait a moment, then retry.";
    if (code >= 500) return "The API hit an error on its side. Retry in a moment.";
    // the API's own words when it gave any (a 422 names the bad parameter); the status otherwise
    return text && !REASON_PHRASES.test(text)
      ? `The API turned the request down: ${text}`
      : `The API turned the request down (status ${code}).`;
  }
  return null;
}

export function ErrorState({
  message,
  onRetry,
  focusRetry,
  main,
}: {
  message: string;
  onRetry?: () => void;
  /** Take the focus if it fell to the body: the error replaced a list whose pager or sort
      button the keyboard was on, so Enter retries instead of starting over from the top. */
  focusRetry?: boolean;
  /** It stands for the main part of a page, whose placeholder was a tall one. */
  main?: boolean;
}) {
  // Who has scrolled in that placeholder would see only what follows it, and no word of this.
  const box = useRef<HTMLDivElement>(null);
  useLayoutEffect(() => {
    if (main && box.current!.getBoundingClientRect().bottom < underTopBar()) window.scrollTo(0, 0);
  }, [main]);
  const friendly = visitorMessage(message);
  const retryRef = useRef<HTMLButtonElement>(null);
  useEffect(() => {
    if (focusRetry && document.activeElement === document.body) retryRef.current?.focus();
  }, [focusRetry]);
  // The API did answer: the object, operator or case does not exist. That is no lost signal, and
  // asking again changes nothing.
  if (/^404 /.test(message))
    return (
      <div ref={box} className="state" role="alert">
        <h2 className="state__title">Not found</h2>
        <span className="state__msg" title={message}>
          {friendly ?? message}
        </span>
      </div>
    );
  return (
    <div ref={box} className="state state--error" role="alert">
      <h2 className="state__title">Signal lost</h2>
      <span className="state__msg" title={friendly ? message : undefined}>
        {friendly ?? message}
      </span>
      {onRetry ? (
        <button ref={retryRef} className="btn" onClick={onRetry}>
          Retry
        </button>
      ) : null}
    </div>
  );
}

export function EmptyState({
  title,
  message,
  action,
}: {
  /** a node, so a title can echo the visitor's query in its own case (.state__q) */
  title: ReactNode;
  message?: ReactNode;
  /** a control that resolves the emptiness (clear a search), rendered under the message */
  action?: ReactNode;
}) {
  return (
    <div className="state">
      <h2 className="state__title">{title}</h2>
      {message ? <span className="state__msg">{message}</span> : null}
      {action ?? null}
    </div>
  );
}

/** Render children only once data resolves; otherwise the matching state.
    Every fetch in the app funnels through this so loading/error are uniform. */
export function Async<T>({
  state,
  loadingLabel,
  loadingRows,
  loadingTall,
  children,
}: {
  state: AsyncState<T>;
  loadingLabel?: string;
  /** skeleton lines while loading (see Loading); omit for the spinner */
  loadingRows?: number;
  loadingTall?: boolean;
  children: (data: T) => ReactNode;
}) {
  if (state.error)
    return (
      <ErrorState
        message={state.error}
        onRetry={state.reload}
        focusRetry={Boolean(state.keep)}
        main={loadingTall}
      />
    );
  if (state.loading && state.data === null)
    return <Loading label={loadingLabel} rows={loadingRows} tall={loadingTall} />;
  if (state.data === null) return <EmptyState title="No data" />;
  // a list that keeps its last page through a reload (useApi keep) renders inside one wrapper
  // that is there whether or not it is loading: the same element means the same subtree, so
  // the pager or sort button that fired the reload keeps the keyboard's focus. While it loads
  // the wrapper dims the page and makes it inert (theme.css .reloading).
  if (state.keep)
    return (
      <div
        className={state.loading ? "reloading" : undefined}
        aria-busy={state.loading || undefined}
        // pointer-events: none (theme.css) stops the mouse while the page loads; this stops the
        // keyboard the same way (Enter and Space arrive as a click), so a second press on Next
        // cannot page past the request in flight. Not `inert`: that would take the focus away
        // from the very button the wrapper exists to keep it on.
        onClickCapture={
          state.loading
            ? (e) => {
                e.preventDefault();
                e.stopPropagation();
              }
            : undefined
        }
      >
        {children(state.data)}
      </div>
    );
  return <>{children(state.data)}</>;
}
