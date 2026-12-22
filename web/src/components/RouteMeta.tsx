import { useEffect } from "react";
import { useLocation } from "react-router-dom";
import { applyRouteMeta, canonicalFor } from "../seo";

/** Renders nothing; keeps the document head in step with the location. Sits inside the router so
 *  every navigation, including the catch-all, lands on the right title, description, canonical
 *  URL and robots directive. The search string matters because some routes canonicalise on a
 *  query parameter (a bus slug can name a manufacturer or a bus model). What does not change the
 *  canonical URL, the page or the tab of a list, leaves the head alone: the view may have put the
 *  name of an open operator or bus in the title, and would not put it there twice. */
export function RouteMeta() {
  const { pathname, search } = useLocation();
  const canonical = canonicalFor(pathname, search);
  useEffect(() => {
    applyRouteMeta(pathname, search);
  }, [canonical]);
  return null;
}
