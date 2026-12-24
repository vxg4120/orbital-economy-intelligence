import { useLocation } from "react-router-dom";
import { subjectOf } from "../seo";

declare global {
  // eslint-disable-next-line no-var
  var firstName: string | undefined;
}

/** What the page that was opened is about, where the server has said so (api/first_paint.py). */
const opened =
  typeof window === "undefined" ? undefined : subjectOf(window.location.pathname, window.location.search);

/** The name of what a page is about, as the page's heading. It stands there as soon as anything knows
    it: the answer itself, the list it was picked from (`name`), or the server, which sends it with
    the page that is opened first. Until then there is a gap in its place. */
export function Name({ name, className = "vhead__title" }: { name?: string | null; className?: string }) {
  const { pathname, search } = useLocation();
  // the build draws the page for any name (firstPaint.tsx), and has no window
  const here = opened === undefined || opened === subjectOf(pathname, search);
  const known = name || (here ? globalThis.firstName : undefined);
  return known ? (
    <h1 className={className}>{known}</h1>
  ) : (
    <h1 className={className} data-arriving>
      <span className="skeleton skeleton--name" aria-hidden="true" />
    </h1>
  );
}
