import { leaving } from "./leaving";
import { readSession, writeSession } from "./session";

const KEPT = "oei_new_version";
const AGAIN_MS = 60_000;

/** True once this tab is on its way to the new version. */
export let reloading = false;

/** A deploy replaces every page's script, and a tab that was open before it still asks for the old
    ones. The page its reader is going to is there, in the new version, and the address already
    names it, so load that. Once a minute at most: a script that stays missing has to end at the
    fault panel, not in a loop, so a tab that cannot remember its last try does not try. Not while
    offline, where the browser's own error page would take the place of ours. And nobody is called
    back who is on the way to another page. */
export function loadNewVersion(reload: () => void = () => window.location.reload()): void {
  const last = readSession(KEPT);
  const now = Date.now();
  if (!navigator.onLine || leaving(AGAIN_MS)) return;
  if (typeof last === "number" && now - last < AGAIN_MS) return;
  writeSession(KEPT, now);
  if (readSession(KEPT) !== now) return;
  reloading = true;
  reload();
}
