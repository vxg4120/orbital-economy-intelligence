/** JSON kept for as long as the tab is open (sessionStorage), so it outlives a reload and nothing
    else. Reading and writing can both throw (Safari with all cookies blocked, a sandboxed frame, a
    full store), and what is kept here is always a convenience, so a failure reads as "nothing
    kept". */
export function readSession(key: string): unknown {
  try {
    return JSON.parse(sessionStorage.getItem(key) ?? "null");
  } catch {
    return null;
  }
}

export function writeSession(key: string, value: unknown): void {
  try {
    sessionStorage.setItem(key, JSON.stringify(value));
  } catch {
    /* a convenience is lost, nothing else */
  }
}
