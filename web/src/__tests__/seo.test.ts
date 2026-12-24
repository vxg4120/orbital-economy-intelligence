import { describe, expect, it } from "vitest";
import indexHtml from "../../index.html?raw";
import seoRoutes from "../../public/seo-routes.json";
import {
  applyRouteMeta,
  busTitle,
  canonicalFor,
  metaFor,
  nightTitle,
  operatorTitle,
  ROUTE_META,
  satelliteTitle,
  SITE_NAME,
  SITE_ORIGIN,
} from "../seo";

/** The route table drives the tab title, the share tags and the server-rendered head (api/seo.py
    reads the same JSON), so it has to agree with the paths App.tsx serves. */
describe("route table", () => {
  it("has one entry per view App.tsx routes, plus the catch-all", () => {
    const patterns = ROUTE_META.map((m) => m.pattern);
    for (const p of [
      "/",
      "/resolver/:satelliteId?",
      "/conflicts",
      "/operators/:operatorId?",
      "/review/:caseId?",
      "/buses/:slug?",
      "/reachability",
      "/filings",
      "/starlink",
      "/reentries",
      "/changes/:night?",
      "*",
    ]) {
      expect(patterns).toContain(p);
    }
  });
  it("gives every indexable route a title that names the site and a description", () => {
    // one name everywhere: the plate, the colophon and every tab title say Terminal
    expect(SITE_NAME).toBe("Orbital Economy Terminal");
    for (const m of ROUTE_META) {
      expect(m.title.endsWith(SITE_NAME)).toBe(true);
      expect(m.description.length).toBeGreaterThan(40);
    }
    expect(metaFor("/nope").noindex).toBe(true);
  });
  it("describes the landing as the story page it is, not with the site's catalog line", () => {
    expect(metaFor("/").description).not.toBe(seoRoutes.site.description);
  });
});

/** The static shell carries hand-copied duplicates of the root entry, and the server rewrites
    only some of them per route (never og:site_name or the JSON-LD name), so the file has to
    agree with the table: this is what holds "one name everywhere" and the root description. */
describe("index.html", () => {
  const root = metaFor("/");
  const content = (key: string) =>
    new RegExp(`<meta\\s+(?:name|property)="${key}"\\s+content="([^"]*)"`, "s").exec(indexHtml)?.[1];
  it("titles the shell with the root entry and names the site in og:site_name", () => {
    expect(/<title>([^<]*)<\/title>/.exec(indexHtml)?.[1]).toBe(root.title);
    expect(content("og:title")).toBe(root.title);
    expect(content("twitter:title")).toBe(root.title);
    expect(content("og:site_name")).toBe(SITE_NAME);
    expect(indexHtml).toContain(`"@type": "WebSite"`);
    expect(indexHtml).toContain(`"name": "${SITE_NAME}"`);
  });
  it("carries the root description in all three description metas", () => {
    expect(content("description")).toBe(root.description);
    expect(content("og:description")).toBe(root.description);
    expect(content("twitter:description")).toBe(root.description);
  });
});

describe("metaFor", () => {
  it("resolves a deep link to its view's entry", () => {
    expect(metaFor("/resolver/25544").pattern).toBe("/resolver/:satelliteId?");
    expect(metaFor("/resolver").pattern).toBe("/resolver/:satelliteId?");
    expect(metaFor("/buses/spx").pattern).toBe("/buses/:slug?");
  });
  it("falls back to the catch-all for an unknown path or an extra segment", () => {
    expect(metaFor("/resolver/25544/extra").noindex).toBe(true);
    expect(metaFor("/nope").title).toMatch(/not found/i);
  });
});

describe("canonicalFor", () => {
  it("drops the trailing slash and every query parameter the route does not canonicalise on", () => {
    expect(canonicalFor("/resolver/25544/", "?utm_source=x")).toBe(`${SITE_ORIGIN}/resolver/25544`);
    expect(canonicalFor("/")).toBe(`${SITE_ORIGIN}/`);
  });
  it("keeps the kind parameter on a bus slug, because slugs collide across kinds", () => {
    expect(canonicalFor("/buses/spx", "?kind=manufacturer&tab=x")).toBe(
      `${SITE_ORIGIN}/buses/spx?kind=manufacturer`,
    );
    expect(canonicalFor("/buses/spx", "")).toBe(`${SITE_ORIGIN}/buses/spx`);
  });
});

/** The tab titles a satellite and an operator page set once their data loads. The server writes
    the same strings into the head before any script runs (api/entity_head.py, pinned by
    tests/test_entity_head.py), so the two must not drift. */
describe("entity titles", () => {
  it("names a satellite with its NORAD id, or its COSPAR id when it has none", () => {
    expect(satelliteTitle("ISS (ZARYA)", 25544, "1998-067A")).toBe(
      "ISS (ZARYA) (NORAD 25544) · Orbital Economy Terminal",
    );
    expect(satelliteTitle("NEW OBJECT", null, "2026-123A")).toBe(
      "NEW OBJECT (2026-123A) · Orbital Economy Terminal",
    );
    expect(satelliteTitle("NAMELESS", null, null)).toBe("NAMELESS · Orbital Economy Terminal");
  });
  it("names an operator as a satellite operator, in English where the page does", () => {
    expect(operatorTitle("SpaceX", "commercial")).toBe(
      "SpaceX · Satellite operator · Orbital Economy Terminal",
    );
    expect(operatorTitle("Zhongguo Weixing Wangluo Jituan YG", "civil")).toBe(
      "China Satellite Network Group · Satellite operator · Orbital Economy Terminal",
    );
  });
  it("says of a company and of a bus what it is, whichever has the name", () => {
    // api/bus_head.py bus_title writes the same (tests/test_bus_head.py)
    expect(busTitle("HEC", "manufacturer")).toBe("HEC · Satellite manufacturer · Orbital Economy Terminal");
    expect(busTitle("Cubesat 3U", "bus")).toBe("Cubesat 3U · Satellite bus · Orbital Economy Terminal");
    // GCAT's placeholders for a maker that it does not know
    for (const name of ["Unknown (US)", "Unknown (I-EU)", "Unknown"]) {
      expect(busTitle(name, "manufacturer")).toBe(
        `${name} · Satellites without a named maker · Orbital Economy Terminal`,
      );
    }
    expect(busTitle("Unknown Worlds", "manufacturer")).toContain("· Satellite manufacturer ·");
    expect(busTitle("Unknown (US)", "bus")).toContain("· Satellite bus ·");
  });
  it("dates a night in full", () => {
    // api/nights_head.py night_title writes the same (tests/test_nights.py)
    expect(nightTitle("2026-12-02")).toBe("What changed on December 2, 2026 · Orbital Economy Terminal");
  });
  it("does not call an owner code a satellite operator", () => {
    expect(operatorTitle("United States", null)).toBe("United States · Orbital Economy Terminal");
  });
});

/** A minimal document head: elements keyed by the selectors applyRouteMeta asks for. */
function fakeDocument(elements: Record<string, Record<string, string>>) {
  const calls: string[] = [];
  const els = new Map<string, { attrs: Record<string, string>; removed: boolean }>();
  for (const [sel, attrs] of Object.entries(elements)) els.set(sel, { attrs: { ...attrs }, removed: false });
  const wrap = (sel: string) => {
    const el = els.get(sel);
    if (!el || el.removed) return null;
    return {
      getAttribute: (k: string) => el.attrs[k] ?? null,
      setAttribute: (k: string, v: string) => {
        calls.push(`set ${sel} ${k}`);
        el.attrs[k] = v;
      },
      removeAttribute: (k: string) => {
        calls.push(`unmark ${sel}`);
        delete el.attrs[k];
      },
      remove: () => {
        calls.push(`remove ${sel}`);
        el.removed = true;
      },
    };
  };
  const doc = {
    title: "server title",
    head: {
      querySelector: (sel: string) => {
        if (sel === "[data-entity]") {
          const hit = [...els.keys()].find((k) => !els.get(k)!.removed && "data-entity" in els.get(k)!.attrs);
          return hit ? wrap(hit) : null;
        }
        return wrap(sel);
      },
      querySelectorAll: (sel: string) => {
        if (sel === "[data-entity]") {
          return [...els.keys()].filter((k) => !els.get(k)!.removed && "data-entity" in els.get(k)!.attrs).map(wrap);
        }
        return wrap(sel) ? [wrap(sel)] : [];
      },
      appendChild: () => calls.push("append"),
    },
  };
  return { doc, els, calls };
}

describe("applyRouteMeta over a server-written entity head", () => {
  const head = (marker: string) => ({
    'meta[name="description"]': { content: "entity description" },
    'meta[property="og:title"]': { content: "entity" },
    'meta[property="og:description"]': { content: "entity" },
    'meta[name="twitter:title"]': { content: "entity" },
    'meta[name="twitter:description"]': { content: "entity" },
    'meta[property="og:image"]': { content: "entity" },
    'meta[property="og:image:alt"]': { content: "entity" },
    'meta[name="twitter:image"]': { content: "entity" },
    'meta[name="twitter:image:alt"]': { content: "entity" },
    'link[rel="canonical"]': { href: `${SITE_ORIGIN}/resolver/25544`, "data-entity": marker },
    'meta[property="og:url"]': { content: `${SITE_ORIGIN}/resolver/25544` },
    'script[type="application/ld+json"][data-entity]': { "data-entity": "" },
  });

  it("leaves the head alone while the location is the one it was written for", () => {
    const { doc, calls } = fakeDocument(head("/resolver/25544"));
    const saved = globalThis.document;
    globalThis.document = doc as unknown as Document;
    try {
      applyRouteMeta("/resolver/25544");
    } finally {
      globalThis.document = saved;
    }
    expect(doc.title).toBe("server title");
    expect(calls).toEqual([]);
  });

  it("treats a trailing slash on the location as the same path", () => {
    // /resolver/25544/ is served with the head the server wrote for /resolver/25544
    const { doc, calls } = fakeDocument(head("/resolver/25544"));
    const saved = globalThis.document;
    globalThis.document = doc as unknown as Document;
    try {
      applyRouteMeta("/resolver/25544/");
    } finally {
      globalThis.document = saved;
    }
    expect(doc.title).toBe("server title");
    expect(calls).toEqual([]);
  });

  it("tells a company from the bus that has its slug", () => {
    // [the address in the marker, the open one, whether the head is that one's]
    const bus = "/buses/iceye?kind=bus";
    for (const [marker, pathname, search, stays] of [
      [bus, "/buses/iceye", "?kind=bus", true],
      [bus, "/buses/iceye/", "?sort=name&kind=bus&page=2", true],
      [bus, "/buses/iceye", "?kind=manufacturer", false],
      [bus, "/buses/iceye", "", false],
      ["/buses/iceye", "/buses/iceye", "?sort=name", true],
      ["/buses/iceye", "/buses/iceye", "?kind=bus", false],
      // a parameter that no page goes by
      ["/resolver/25544", "/resolver/25544", "?kind=bus", true],
    ] as const) {
      const { doc, calls } = fakeDocument(head(marker));
      const saved = globalThis.document;
      globalThis.document = doc as unknown as Document;
      try {
        applyRouteMeta(pathname, search);
      } finally {
        globalThis.document = saved;
      }
      expect([marker, pathname + search, calls.length === 0]).toEqual([marker, pathname + search, stays]);
    }
  });

  it("drops the entity's JSON-LD and marker and writes the route head on the way out", () => {
    const { doc, els, calls } = fakeDocument(head("/resolver/25544"));
    const saved = globalThis.document;
    globalThis.document = doc as unknown as Document;
    try {
      applyRouteMeta("/conflicts");
    } finally {
      globalThis.document = saved;
    }
    expect(calls).toContain('remove script[type="application/ld+json"][data-entity]');
    expect(els.get('link[rel="canonical"]')!.attrs).toEqual({ href: `${SITE_ORIGIN}/conflicts` });
    expect(doc.title).toBe(metaFor("/conflicts").title);
    expect(els.get('meta[name="description"]')!.attrs.content).toBe(metaFor("/conflicts").description);
  });
});
