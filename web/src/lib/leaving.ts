/** How long the page that a reader sets out for may take before they count as still here. */
const AWAY_MS = 10_000;

let left = -Infinity;
let waiting: (() => void)[] = [];

if (typeof window !== "undefined") {
  window.addEventListener("beforeunload", () => (left = performance.now()));
  // The browser has kept the page, and Back leads to it as it was.
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    left = -Infinity;
    waiting.splice(0).forEach((go) => go());
  });
}

/** Whether the reader set out for another page less than `ms` ago. */
export const leaving = (ms = AWAY_MS): boolean => performance.now() - left < ms;

/** What `get` fetches. Somebody who sets out for another page has Firefox and Safari stop at once
    whatever this one is still fetching. Nothing has failed then, and a page that says so says it as
    its last word. If they turn out to be still here (the link was a file, or they came back), it is
    fetched again. */
export async function whileHere<T>(get: () => Promise<T>): Promise<T> {
  try {
    return await get();
  } catch (error) {
    if (!leaving()) throw error;
    await new Promise<void>((go) => {
      waiting.push(go);
      setTimeout(go, AWAY_MS);
    });
    return get();
  }
}
