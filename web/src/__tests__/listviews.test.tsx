// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { Conflicts } from "../views/Conflicts";
import { Filings } from "../views/Filings";
import { Review } from "../views/Review";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// Lists of the live site's length, one numbered row at a time.
vi.mock("../api/client", async (original) => {
  const never = () => new Promise(() => {});
  const list = (total: number, row: (n: number) => object) => async (limit: number, offset: number) => ({
    total,
    rows: Array.from({ length: Math.max(0, Math.min(limit, total - offset)) }, (_, i) => row(offset + i + 1)),
  });
  const conflict = (n: number) => ({ satellite_id: n, norad_id: n, canonical_name: `object ${n}` });
  const filings = list(1435, (n) => ({ filing_key: n, file_number: `SAT-${n}`, documents_n: 0 }));
  const cases = list(400, (n) => ({ case_id: n, case_type: "status_conflict", subject_ref: `norad:${n}` }));
  return {
    ...(await original<object>()),
    getStats: never,
    getConflictsStatus: list(34, conflict),
    getConflictsDecay: list(3554, conflict),
    getConflictsStale: list(170, conflict),
    getFilingsMethodology: never,
    getPendingFilings: (_q: string, _slug: string, limit: number, offset: number) => filings(limit, offset),
    getReviewStats: never,
    getReviewCases: (_type: string, _only: string, limit: number, offset: number) => cases(limit, offset),
  };
});

let host: HTMLDivElement;
let root: Root;
let go: NavigateFunction;
let address: string;
function Shell() {
  go = useNavigate();
  const at = useLocation();
  address = at.pathname + at.search;
  return (
    <Routes>
      <Route path="/conflicts" element={<Conflicts />} />
      <Route path="/filings" element={<Filings />} />
      <Route path="/review" element={<Review />} />
      <Route path="*" element={<p>elsewhere</p>} />
    </Routes>
  );
}
const open = async (at: string) => {
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter>));
};
const navigate = (to: string | number) => act(async () => (typeof to === "number" ? go(to) : go(to)));
const press = (text: string) =>
  act(async () => [...host.querySelectorAll("button")].find((b) => b.textContent!.includes(text))!.click());
const range = () => host.querySelector(".pager .num")?.textContent;

beforeEach(() => {
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

/** Working through a list means opening one row after another, so the page has to be there again
    after Back, after a reload, and for whoever is sent the link. */
describe("a list's page", () => {
  it.each([
    ["/conflicts?tab=decay", "51–100 of 3,554"],
    ["/filings?q=starlink", "101–200 of 1,435"],
    ["/review?only=all", "51–100 of 400"],
  ])("survives Back and a reload on %s", async (at, second) => {
    await open(at);
    await press("Next");
    expect(range()).toBe(second);
    await navigate("/resolver/45876");
    await navigate(-1);
    expect(range()).toBe(second);
    const link = address;
    await act(async () => root.unmount());
    await open(link);
    expect(range()).toBe(second);
  });

  it("goes back to the last page with rows from a page number far past the end", async () => {
    await open("/conflicts?page=90");
    expect(range()).toBe("nothing on this page · 34 total");
    await press("Prev");
    expect(range()).toBe("1–34 of 34");
  });

  it("starts over when the filter changes", async () => {
    await open("/review?only=all&page=3");
    await press("Labeled");
    expect(address).toBe("/review?only=labeled");
    expect(range()).toBe("1–50 of 400");
  });
});

/** Each conflict tab goes back to the page it was left on. */
describe("the pages of the conflict tabs", () => {
  it("are kept through a tab change, and through a visit to a satellite", async () => {
    await open("/conflicts?tab=decay");
    await press("Next");
    await press("Next");
    await press("Stale owners");
    expect(range()).toBe("1–50 of 170");
    await press("Next");
    await act(async () => host.querySelector<HTMLElement>("tr.is-link")!.click());
    expect(address).toBe("/resolver/51");
    await navigate(-1);
    expect(range()).toBe("51–100 of 170");
    await press("Decay dates");
    expect(range()).toBe("101–150 of 3,554");
    expect(address).toBe("/conflicts?tab=decay&page=3");
  });

  it("open at the first tab for an address without one, or with one that does not exist", async () => {
    await open("/conflicts?tab=nonsense");
    expect(range()).toBe("1–34 of 34");
    expect(host.querySelector(".tab.is-active")!.textContent).toBe("Status");
  });
});

describe("a row of the review queue", () => {
  it("takes the filter and the page along, so the case can lead back to them", async () => {
    await open("/review?type=status_conflict&only=all");
    await press("Next");
    await act(async () => host.querySelector<HTMLElement>(".case-row")!.click());
    expect(address).toBe("/review/51?type=status_conflict&only=all&page=2");
  });
});
