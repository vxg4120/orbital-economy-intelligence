import { useEffect } from "react";
import { matchPath } from "react-router-dom";
import seoRoutes from "../public/seo-routes.json";
import { fullDate, operatorName } from "./lib/stories";

/** What each route tells browsers, crawlers and share cards. The table itself lives in
 *  public/seo-routes.json so the API can read the same file from dist and write a correct head
 *  into the shell before any script runs (api/seo.py). This module is the client half: on every
 *  navigation it rewrites the head in place for the new location. */

export type RouteMeta = {
  /** A react-router pattern, in the same form App.tsx declares them. */
  pattern: string;
  end?: boolean;
  title: string;
  description: string;
  /** Query parameters that select a distinct entity and so belong in the canonical URL. */
  canonicalParams?: string[];
  /** True only for the catch-all: a dead link should not be indexed. */
  noindex?: boolean;
};

type SeoConfig = {
  site: {
    name: string;
    origin: string;
    description: string;
    /** The picture a link to a page without its own share card previews with. */
    image: { path: string; alt: string };
  };
  routes: RouteMeta[];
};

const CONFIG = seoRoutes as SeoConfig;

export const SITE_NAME = CONFIG.site.name;
export const SITE_ORIGIN = CONFIG.site.origin;
export const SITE_IMAGE = CONFIG.site.image;
export const ROUTE_META = CONFIG.routes;

const NOT_FOUND = ROUTE_META.find((m) => m.pattern === "*") ?? ROUTE_META[ROUTE_META.length - 1];

/** The entry for a pathname, decided by the same matcher the router uses so the table cannot
 *  drift from App.tsx on parameterised paths. The catch-all is the fallback. */
export function metaFor(pathname: string): RouteMeta {
  return (
    ROUTE_META.find(
      (m) => m.pattern !== "*" && matchPath({ path: m.pattern, end: m.end ?? true }, pathname),
    ) ?? NOT_FOUND
  );
}

/** The canonical URL: the public origin, the path with no trailing slash, and only those query
 *  parameters the route lists as selecting a distinct entity. */
export function canonicalFor(pathname: string, search = ""): string {
  const trimmed = pathname.replace(/\/+$/, "");
  const meta = metaFor(pathname);
  const params = new URLSearchParams(search);
  const kept = new URLSearchParams();
  for (const key of meta.canonicalParams ?? []) {
    const v = params.get(key);
    if (v) kept.set(key, v);
  }
  const query = kept.toString();
  return `${SITE_ORIGIN}${trimmed || "/"}${query ? `?${query}` : ""}`;
}

function setMeta(selector: string, attr: string, value: string, create: () => HTMLElement) {
  let el = document.head.querySelector<HTMLElement>(selector);
  if (!el) {
    el = create();
    document.head.appendChild(el);
  }
  el.setAttribute(attr, value);
}

function namedMeta(name: string) {
  return () => {
    const m = document.createElement("meta");
    m.name = name;
    return m;
  };
}

function propertyMeta(property: string) {
  return () => {
    const m = document.createElement("meta");
    m.setAttribute("property", property);
    return m;
  };
}

/** The server matches /resolver/25544/ as /resolver/25544 and marks the head with the latter,
 *  so a trailing slash on either side is not a different location. */
function samePath(a: string, b: string): boolean {
  const trim = (p: string) => (p.length > 1 ? p.replace(/\/+$/, "") || "/" : p);
  return trim(a) === trim(b);
}

/** Write one location's metadata into the document head.
 *
 *  A satellite's or an operator's deep link arrives with a head the server wrote for that entity
 *  (api/entity_head.py: its own title, description, canonical, JSON-LD, or a noindex when the id
 *  names nothing), marked with data-entity set to the path it was written for. While the location
 *  is still that path the head is left as it is, so a crawler that runs script reads the same
 *  head as one that does not; on the first navigation elsewhere the entity's JSON-LD and marker
 *  go and the route table takes over, and the site's share card replaces the entity's. */
export function applyRouteMeta(pathname: string, search = ""): void {
  const marked = document.head.querySelector("[data-entity]");
  if (marked && samePath(marked.getAttribute("data-entity") ?? "", pathname)) return;
  if (marked) {
    document.head
      .querySelectorAll('script[type="application/ld+json"][data-entity]')
      .forEach((el) => el.remove());
    document.head.querySelectorAll("[data-entity]").forEach((el) => el.removeAttribute("data-entity"));
  }

  const meta = metaFor(pathname);
  const canonical = canonicalFor(pathname, search);

  document.title = meta.title;
  setMeta('meta[name="description"]', "content", meta.description, namedMeta("description"));
  setMeta('meta[property="og:title"]', "content", meta.title, propertyMeta("og:title"));
  setMeta(
    'meta[property="og:description"]',
    "content",
    meta.description,
    propertyMeta("og:description"),
  );
  setMeta('meta[name="twitter:title"]', "content", meta.title, namedMeta("twitter:title"));
  setMeta(
    'meta[name="twitter:description"]',
    "content",
    meta.description,
    namedMeta("twitter:description"),
  );
  // the page left behind may have had a share card of its own
  const image = `${SITE_ORIGIN}${SITE_IMAGE.path}`;
  setMeta('meta[property="og:image"]', "content", image, propertyMeta("og:image"));
  setMeta('meta[property="og:image:alt"]', "content", SITE_IMAGE.alt, propertyMeta("og:image:alt"));
  setMeta('meta[name="twitter:image"]', "content", image, namedMeta("twitter:image"));
  setMeta('meta[name="twitter:image:alt"]', "content", SITE_IMAGE.alt, namedMeta("twitter:image:alt"));

  // A dead link gets no canonical and a noindex; everything else the reverse.
  const link = document.head.querySelector<HTMLLinkElement>('link[rel="canonical"]');
  const robots = document.head.querySelector('meta[name="robots"][data-route-meta]');
  if (meta.noindex) {
    link?.remove();
    document.head.querySelector('meta[property="og:url"]')?.remove();
    if (!robots) {
      const m = document.createElement("meta");
      m.name = "robots";
      m.content = "noindex";
      m.setAttribute("data-route-meta", "");
      document.head.appendChild(m);
    }
    return;
  }
  robots?.remove();
  setMeta('link[rel="canonical"]', "href", canonical, () => {
    const l = document.createElement("link");
    l.rel = "canonical";
    return l;
  });
  setMeta('meta[property="og:url"]', "content", canonical, propertyMeta("og:url"));
}

/** A satellite's tab title; api/entity_head.py satellite_title writes the same string into the
 *  server-rendered head, so the tab reads the same before and after the app takes over. */
export function satelliteTitle(
  name: string,
  norad: number | null | undefined,
  cospar?: string | null,
): string {
  if (norad !== null && norad !== undefined) return `${name} (NORAD ${norad}) · ${SITE_NAME}`;
  if (cospar) return `${name} (${cospar}) · ${SITE_NAME}`;
  return `${name} · ${SITE_NAME}`;
}

/** An operator's tab title; api/entity_head.py operator_title writes the same string. Without a
 *  class it is one of SATCAT's owner codes or a placeholder, and no satellite operator. */
export function operatorTitle(catalogName: string, operatorClass: string | null): string {
  const name = operatorName(catalogName);
  return operatorClass === null
    ? `${name} · ${SITE_NAME}`
    : `${name} · Satellite operator · ${SITE_NAME}`;
}

/** The tab title of a night; api/nights_head.py night_title writes the same string. */
export function nightTitle(day: string): string {
  return `What changed on ${fullDate(day)} · ${SITE_NAME}`;
}

/** A view that knows more than the route table (a resolved satellite's name, an operator, a bus
 *  cohort) narrows the tab title through here. RouteMeta writes the route title first on every
 *  navigation to another page, so the override only has to win within its own render; nothing is
 *  restored on the way out, and the share-card tags keep the route's generic copy. */
export function useDocumentTitle(override: string | undefined) {
  useEffect(() => {
    if (override) document.title = override;
  }, [override]);
}
