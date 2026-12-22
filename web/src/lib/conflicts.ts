/* Single source of truth for the three conflict classes, shared by the Overview
   deep-link cards and the Conflicts tabs so the two views can never disagree on a
   tab slug. `key` is the ?tab= slug (and the ConflictTab union); `statsKey` maps
   to the matching field on Stats["conflicts"] — tsc flags any drift in either. */

import type { Stats } from "../api/types";

export type ConflictTab = "status" | "decay" | "stale";

export interface ConflictTabMeta {
  key: ConflictTab;
  statsKey: keyof Stats["conflicts"];
  tabLabel: string; // short label for the Conflicts tab button
  cardLabel: string; // longer label for the Overview deep-link card
  cardSub: string; // Overview card subtitle
  headline: string; // descriptive paragraph atop the Conflicts table
}

/** In tab order; the first is the one a plain /conflicts opens. */
export const CONFLICT_TABS: ConflictTabMeta[] = [
  {
    key: "status",
    statsKey: "status",
    tabLabel: "Status",
    cardLabel: "Status disagreements",
    cardSub: "SATCAT has it in orbit, GCAT does not",
    headline:
      "SATCAT still lists each of these objects as in orbit, whether active, inactive, partly operational or spare, while GCAT records that it has reentered or been destroyed. The resolver ranks GCAT first for status, so nearly every object listed here resolves to decayed. The exceptions are still tracked in orbit long after GCAT's date.",
  },
  {
    key: "decay",
    statsKey: "decay",
    tabLabel: "Decay dates",
    cardLabel: "Decay-date conflicts",
    cardSub: "The sources give different reentry dates",
    headline:
      "Objects whose reentry date differs from one source to another. The dates stand as each source writes them, and two ways to write one day, such as “1957 Dec 1 1000?” and “1957-12-01”, are no conflict.",
  },
  {
    key: "stale",
    statsKey: "stale_owners",
    tabLabel: "Stale owners",
    cardLabel: "Stale owners",
    cardSub: "SATCAT names a company that was bought",
    headline:
      "Objects that SATCAT still lists under a company that has since been bought. The graph files them under the buyer.",
  },
];
