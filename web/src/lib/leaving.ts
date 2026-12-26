/** How long the page that a reader sets out for may take before they count as still here. */
const AWAY_MS = 10_000;

let left = -Infinity;
let waiting: (() => void)[] = [];

if (typeof window !== "undefined") {
  const leave = () => void (left = performance.now());
  window.addEventListener("beforeunload", leave);
  window.addEventListener("pagehide", leave); // iPhones tell nothing before that
  // The browser has kept the page, and Back leads to it as it was.
  window.addEventListener("pageshow", (e) => {
    if (!e.persisted) return;
    left = -Infinity;
    waiting.splice(0).forEach((go) => go());
  });
}

/** What `get` fetches. Somebody who sets out for another page has Firefox and Safari stop at once
    whatever this one is still fetching. Nothing has failed then, and a page that says so says it as
    its last word. If they turn out to be still here (the link was a file, or they came back), it is
    fetched again. That holds for what got no answer: `answered` knows the errors that are one. */
export async function whileHere<T>(
  get: () => Promise<T>,
  answered: (error: unknown) => boolean = () => false,
): Promise<T> {
  for (;;) {
    try {
      return await get();
    } catch (error) {
      const wait = left + AWAY_MS - performance.now();
      if (wait <= 0 || answered(error)) throw error;
      await new Promise<void>((go) => {
        waiting.push(go);
        setTimeout(go, wait);
      });
    }
  }
}
