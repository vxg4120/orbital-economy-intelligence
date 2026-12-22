import type { ReviewCaseDetail, Verdict } from "../api/types";
import { readSession, writeSession } from "./session";

/** What the verdict bar holds before it is submitted. */
export interface CaseDraft {
  verdict: Verdict | null;
  corrected: string;
  notes: string;
}

/** A draft, with the label it was written over. */
type Kept = CaseDraft & { over: string | null };

const STORE = "oei_review_drafts";

function kept(): Record<string, Kept> {
  const all = readSession(STORE);
  return all && typeof all === "object" ? (all as Record<string, Kept>) : {};
}

/** A case nobody has touched: the reviewer's own past label if there is one, else the AI's
    suggestion (the bar marks it as one). */
function untouched(detail: ReviewCaseDetail): CaseDraft {
  return {
    verdict: detail.verdict ?? detail.dossier?.recommended_verdict ?? null,
    corrected: detail.corrected_answer ?? "",
    notes: detail.verdict_notes ?? "",
  };
}

/** What a case opens with: what was left on it earlier in this tab, or the case as it is. The
    verdict comes back with the note, because a note under another verdict than the one it was
    written for would be submitted with it. A draft written over a label that has changed since is
    not shown: it would hide the new label and overwrite it. */
export function openCase(detail: ReviewCaseDetail): CaseDraft {
  const draft = kept()[detail.case_id];
  return draft && draft.over === detail.labeled_at ? draft : untouched(detail);
}

/** Keep what is in the bar for as long as it differs from the untouched case. */
export function keepDraft(detail: ReviewCaseDetail, draft: CaseDraft): void {
  const { verdict, corrected, notes } = untouched(detail);
  const same = draft.verdict === verdict && draft.corrected === corrected && draft.notes === notes;
  if (same) dropDraft(detail.case_id);
  else writeSession(STORE, { ...kept(), [detail.case_id]: { ...draft, over: detail.labeled_at } });
}

export function dropDraft(caseId: number): void {
  const all = kept();
  if (!(caseId in all)) return;
  delete all[caseId];
  writeSession(STORE, all);
}
