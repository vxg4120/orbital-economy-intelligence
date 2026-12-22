import type { Verdict } from "../api/types";
import { VERDICT_META } from "./reviewStrata";

export type CaseKey = Verdict | "submit" | "leave" | "note" | "previous" | "next";

/** What a key does on a review case; null leaves it to the browser.
    With Ctrl, Cmd or Alt it is always the browser's own: Ctrl+C to copy a designator must not pick
    "Correct", and Alt+Left goes back. An arrow with Shift extends a selection. Up and Down are not
    here because they scroll, and the evidence is longer than the window. */
export function caseKey(
  e: Pick<KeyboardEvent, "key" | "ctrlKey" | "metaKey" | "altKey" | "shiftKey">,
): CaseKey | null {
  if (e.ctrlKey || e.metaKey || e.altKey) return null;
  if (e.key === "Enter") return "submit";
  if (e.key === "Escape") return "leave";
  if (e.key === "ArrowLeft") return e.shiftKey ? null : "previous";
  if (e.key === "ArrowRight") return e.shiftKey ? null : "next";
  // a password manager filling the token field sends key events that carry no key
  const k = e.key?.toLowerCase();
  if (k === "n") return "note";
  if (k === "k") return "previous";
  if (k === "j") return "next";
  return VERDICT_META.find((m) => m.short === k)?.key ?? null;
}
