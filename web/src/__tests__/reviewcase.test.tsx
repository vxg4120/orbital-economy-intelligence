// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { MemoryRouter, Route, Routes, useLocation, useNavigate, type NavigateFunction } from "react-router-dom";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { submitVerdict } from "../api/client";
import { ReviewCase } from "../views/ReviewCase";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const store = vi.hoisted(() => ({ label: {} as Record<number, object> }));
vi.mock("../api/client", async (original) => {
  const { default: all } = await import("../api/fixtures/review_cases.json");
  const real = await original<typeof import("../api/client")>();
  return {
    ...real,
    getReviewCase: async (id: number) => {
      const found = all.find((c) => c.case_id === id);
      if (!found) throw new real.ApiError("404 case not found for /review/cases", 404);
      return { ...found, ...store.label[id] };
    },
    getReviewCases: async () => ({ total: all.length, rows: all }),
    getReviewNext: async () => ({ next_case_id: 203 }),
    getSatelliteTrack: async () => null,
    submitVerdict: vi.fn(async () => ({ ok: true })),
  };
});

let host: HTMLDivElement;
let root: Root;
let address: string;
let go: NavigateFunction;
function Shell() {
  const at = useLocation();
  address = at.pathname + at.search;
  go = useNavigate();
  return (
    <Routes>
      <Route path="/review/:caseId" element={<ReviewCase />} />
      <Route path="*" element={null} />
    </Routes>
  );
}
const open = async (at: string) => {
  root = createRoot(host);
  await act(async () => root.render(<MemoryRouter initialEntries={[at]}><Shell /></MemoryRouter>));
};
const press = async (key: string, held: KeyboardEventInit = {}) => {
  const e = new KeyboardEvent("keydown", { key, bubbles: true, cancelable: true, ...held });
  await act(async () => void document.activeElement!.dispatchEvent(e));
  return e;
};
const note = () => host.querySelector<HTMLInputElement>('input[placeholder*="ote"]')!;
const type = (value: string) =>
  act(async () => {
    Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value")!.set!.call(note(), value);
    note().dispatchEvent(new Event("input", { bubbles: true }));
  });
const verdict = () => host.querySelector('.verdict-btn[aria-pressed="true"]')?.textContent;

beforeEach(() => {
  sessionStorage.clear();
  localStorage.setItem("oei_review_token", "test");
  store.label = {};
  vi.mocked(submitVerdict).mockClear();
  host = document.createElement("div");
  document.body.append(host);
});
afterEach(async () => {
  await act(async () => root.unmount());
  host.remove();
});

describe("the keyboard on a review case", () => {
  it("does not change the verdict when a designator is copied", async () => {
    await open("/review/206");
    await press("u");
    expect(verdict()).toContain("Unresolvable");
    const copy = await press("c", { ctrlKey: true });
    await press("c", { metaKey: true });
    await press("p", { ctrlKey: true });
    expect(verdict()).toContain("Unresolvable");
    expect(copy.defaultPrevented).toBe(false);
  });

  it("scrolls with Up and Down, and leaves Alt+Left to the browser", async () => {
    await open("/review/206");
    for (const e of [await press("ArrowDown"), await press("ArrowUp"), await press("ArrowLeft", { altKey: true })]) {
      expect(e.defaultPrevented).toBe(false);
    }
    expect(address).toBe("/review/206");
    await press("ArrowRight");
    expect(address).toBe("/review/207");
  });
});

describe("a case that does not exist", () => {
  // the API is not asked for a case that is no number
  it.each([["99999999", "Nothing in the catalog answers to that address."], ["foo", "No case “foo”."], ["1e3", "No case “1e3”."]])(
    "has a heading, and the way to the queue: %s",
    async (no, says) => {
      await open(`/review/${no}?type=status_conflict`);
      expect([...host.querySelectorAll("h1")].map((h) => h.textContent)).toEqual([`Case ${no}`]);
      expect(host.querySelector(".state")!.textContent).toBe(`Not found${says}`);
      const queue = [...host.querySelectorAll("a")].find((a) => a.textContent === "Queue")!;
      expect(queue.getAttribute("href")).toBe("/review?type=status_conflict");
    },
  );

  it("is not looked for first when it is no number", () => {
    root = createRoot(host);
    act(() => root.render(<MemoryRouter initialEntries={["/review/foo"]}><Shell /></MemoryRouter>));
    expect(host.querySelector(".state")!.textContent).toBe("Not foundNo case “foo”.");
  });
});

/** Looking something up in another case must not cost the reviewer what was typed in this one. */
describe("a verdict that is not submitted yet", () => {
  it("is still there after a visit to the next case, note and all", async () => {
    await open("/review/206");
    await press("u");
    await type("not in GCAT");
    await press("j");
    expect(address).toBe("/review/207");
    expect([verdict(), note().value]).toEqual([undefined, ""]);
    await press("k");
    expect(address).toBe("/review/206");
    expect(verdict()).toContain("Unresolvable");
    expect(note().value).toBe("not in GCAT");
  });

  it("is gone once it is submitted, or taken back", async () => {
    await open("/review/206");
    await press("u");
    await type("not in GCAT");
    await press("Enter");
    expect(vi.mocked(submitVerdict).mock.calls[0].slice(0, 2)).toEqual([
      206,
      { verdict: "unresolvable", corrected_answer: undefined, notes: "not in GCAT", overwrite: false },
    ]);
    expect(address).toBe("/review/203");
    await act(async () => go("/review/206"));
    expect([verdict(), note().value]).toEqual([undefined, ""]);
    await type("a");
    await type("");
    expect(sessionStorage.getItem("oei_review_drafts")).toBe("{}");
  });

  it("does not hide a label that somebody stored in the meantime", async () => {
    await open("/review/206");
    await press("u");
    await press("j");
    store.label[206] = { verdict: "correct", verdict_notes: "checked", labeled_at: "2026-12-22T09:00:00Z" };
    await press("k");
    expect(verdict()).toContain("Correct");
    expect(note().value).toBe("checked");
  });

});

/** A case is a stop on the way through the queue, so the way back is the page of the queue the
    reviewer came from, however many cases later. */
describe("the Queue link of a case", () => {
  const queue = () =>
    [...host.querySelectorAll("a")].find((a) => a.textContent!.trim() === "Queue")!.getAttribute("href");

  it("leads back to the filter and the page it was opened from, also some cases later", async () => {
    await open("/review/206?type=status_conflict&only=all&page=2");
    expect(queue()).toBe("/review?type=status_conflict&only=all&page=2");
    await press("j");
    expect(address).toBe("/review/207?type=status_conflict&only=all&page=2");
    await press("c");
    await press("Enter");
    expect(address).toBe("/review/203?type=status_conflict&only=all&page=2");
    expect(queue()).toBe("/review?type=status_conflict&only=all&page=2");
  });
});

/** The verdict buttons are on the screen from the start, so what they judge has to be as well. */
it("opens with the question and the answer that a verdict is about", async () => {
  await open("/review/206");
  const titles = [...host.querySelectorAll(".rc-grid .panel__title")].map((t) => t.textContent);
  expect(titles.slice(0, 2)).toEqual(["The question", "System answer"]);
  expect(titles).toContain("Claims");
});

/** Its head kept the grey bar of a page that is still loading, and the page had no heading. */
it("names a case that does not exist", async () => {
  await open("/review/999");
  expect(host.querySelector("[role=alert]")!.textContent).toContain("Not found");
  expect(host.querySelector("h1")?.textContent).toBe("Case 999");
  expect(host.querySelector(".skeleton")).toBeNull();
});

/** The amber rows are where a reviewer looks first, so each has to be a disagreement. */
describe("the claims of a case", () => {
  it("are flagged where the sources contradict each other, not where they spell one thing in two ways", async () => {
    // SATCAT's PAY and GCAT's "P ------C" are both a payload, and US beside NROC/CIA is a country
    // beside an agency: comparing the raw values flagged four of the five rows.
    await open("/review/206");
    const flagged = [...host.querySelectorAll("tr.is-conflict .claims__attr")].map((e) => e.textContent);
    expect(host.querySelectorAll(".claims__attr")).toHaveLength(5);
    expect(flagged).toEqual(["name", "status"]);
  });
});

it("asks for the review token by its name, not by its HTTP header's", async () => {
  localStorage.removeItem("oei_review_token");
  await open("/review/206");
  await press("c");
  await press("Enter");
  expect(submitVerdict).not.toHaveBeenCalled();
  expect(host.querySelector<HTMLInputElement>('input[type="password"]')!.placeholder).toBe("Review token");
});
