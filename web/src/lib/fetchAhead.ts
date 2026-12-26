import { pageAt } from "../pages";

/** Whoever points at a link to a page of this site, or reaches it with the keyboard, is likely to
    open it, and so with a row of a table, which opens the page of the first link in it. The page's
    script is fetched then, so it is there when they do. If that fails, nothing happens before the
    page is opened, and then it is tried again (lib/lazyView.tsx). */
export function fetchAhead(e: Event): void {
  const at = e.target instanceof Element ? e.target : null;
  const link = at?.closest("a") ?? at?.closest("tr[tabindex]")?.querySelector("a");
  if (link?.origin === window.location.origin) pageAt(link.pathname).View.load().catch(() => {});
}
