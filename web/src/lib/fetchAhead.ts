import { pageAt } from "../pages";

/** Whoever points at a link to a page of this site, or reaches it with the keyboard, is likely to
    open it. Its script is fetched then, so the page is there when they do. If that fails, nothing
    happens before the page is opened, and then it is tried again (lib/lazyView.ts). */
export function fetchAhead(e: Event): void {
  const link = e.target instanceof Element ? e.target.closest("a") : null;
  if (link?.origin === window.location.origin) pageAt(link.pathname).View.load().catch(() => {});
}
