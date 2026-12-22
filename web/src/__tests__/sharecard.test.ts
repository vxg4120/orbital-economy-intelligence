// @vitest-environment jsdom
import { beforeEach, describe, expect, it } from "vitest";
import indexHtml from "../../index.html?raw";
import { applyRouteMeta, SITE_IMAGE, SITE_ORIGIN } from "../seo";

const content = (key: string) =>
  document.head.querySelector(`meta[property="${key}"], meta[name="${key}"]`)?.getAttribute("content");

/** The shell as the server sends it for a satellite: its own share card in the head, and the
    marker that names the path the head was written for (api/seo.py). */
function servedForSatellite() {
  document.head.innerHTML = /<head>(.*)<\/head>/s.exec(indexHtml)?.[1] ?? "";
  document.head.querySelector('link[rel="canonical"]')?.setAttribute("data-entity", "/resolver/25544");
  const card = `${SITE_ORIGIN}/og/resolver/25544.png?v=0123456789`;
  for (const key of ['property="og:image"', 'name="twitter:image"']) {
    document.head.querySelector(`meta[${key}]`)?.setAttribute("content", card);
  }
  for (const key of ['property="og:image:alt"', 'name="twitter:image:alt"']) {
    document.head.querySelector(`meta[${key}]`)?.setAttribute("content", "ISS (ZARYA): active.");
  }
  return card;
}

describe("the share card in the head", () => {
  let card: string;
  beforeEach(() => {
    card = servedForSatellite();
  });

  it("stays the satellite's on the page the server wrote it for", () => {
    applyRouteMeta("/resolver/25544");
    expect(content("og:image")).toBe(card);
    expect(content("twitter:image")).toBe(card);
    expect(content("og:image:alt")).toBe("ISS (ZARYA): active.");
  });

  it("is the site's own on every other page the visitor goes on to", () => {
    applyRouteMeta("/conflicts");
    for (const key of ["og:image", "twitter:image"]) {
      expect(content(key)).toBe(`${SITE_ORIGIN}${SITE_IMAGE.path}`);
      expect(content(`${key}:alt`)).toBe(SITE_IMAGE.alt);
    }
    // each tag once: the shell's was rewritten, not joined by a second
    expect(document.head.querySelectorAll('meta[property="og:image"]')).toHaveLength(1);
    expect(document.head.querySelectorAll('meta[name="twitter:image:alt"]')).toHaveLength(1);
  });
});

describe("index.html", () => {
  it("previews the card the route table names", () => {
    document.head.innerHTML = /<head>(.*)<\/head>/s.exec(indexHtml)?.[1] ?? "";
    for (const key of ["og:image", "twitter:image"]) {
      expect(content(key)).toBe(`${SITE_ORIGIN}${SITE_IMAGE.path}`);
      expect(content(`${key}:alt`)).toBe(SITE_IMAGE.alt);
    }
    expect(content("og:image:width")).toBe("1200");
    expect(content("og:image:height")).toBe("630");
  });
});
