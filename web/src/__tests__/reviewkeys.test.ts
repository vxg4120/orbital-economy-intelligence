import { describe, expect, it } from "vitest";
import { caseKey } from "../lib/reviewKeys";

const plain = { ctrlKey: false, metaKey: false, altKey: false, shiftKey: false };

/** What each key does on a case, and which ones belong to the browser. */
describe("caseKey", () => {
  it("maps the keys the page announces", () => {
    const keys = ["c", "I", "p", "u", "n", "j", "k", "ArrowRight", "ArrowLeft", "Enter", "Escape"];
    expect(keys.map((key) => caseKey({ ...plain, key }))).toEqual([
      "correct", "incorrect", "partial", "unresolvable", "note",
      "next", "previous", "next", "previous", "submit", "leave",
    ]);
  });
  it("leaves every key with Ctrl, Cmd or Alt to the browser", () => {
    for (const held of ["ctrlKey", "metaKey", "altKey"]) {
      for (const key of ["c", "p", "j", "k", "ArrowLeft", "Enter"]) {
        expect(caseKey({ ...plain, key, [held]: true })).toBeNull();
      }
    }
  });
  it("leaves scrolling, selecting and everything else alone", () => {
    for (const key of ["ArrowUp", "ArrowDown", "PageDown", " ", "Tab", "x"]) {
      expect(caseKey({ ...plain, key })).toBeNull();
    }
    expect(caseKey({ ...plain, shiftKey: true, key: "ArrowRight" })).toBeNull();
    // Chrome sends one of these when it fills a saved password into the token field
    expect(caseKey({ ...plain, key: undefined as unknown as string })).toBeNull();
  });
});
