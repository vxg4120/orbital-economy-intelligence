// @vitest-environment jsdom
import { act } from "react";
import { createRoot, type Root } from "react-dom/client";
import { afterEach, beforeEach, describe, expect, it } from "vitest";
import { useApi, type AsyncState } from "../hooks/useApi";

// React warns unless the environment says it runs inside act()
(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

/** A loader whose answers the test settles by hand, one pending call at a time. */
function controlled() {
  const pending: { resolve: (v: string) => void; reject: (e: Error) => void }[] = [];
  const load = () =>
    new Promise<string>((resolve, reject) => {
      pending.push({ resolve, reject });
    });
  return { load, pending };
}

let host: HTMLDivElement;
let root: Root;
let last: AsyncState<string>;

function Probe(p: { load: () => Promise<string>; dep: number; keep?: boolean; keepKey?: unknown }) {
  last = useApi(p.load, [p.dep], { keep: p.keep, keepKey: p.keepKey });
  return null;
}

const render = (p: Parameters<typeof Probe>[0]) => act(() => root.render(<Probe {...p} />));
const settle = async (fn: () => void) => {
  await act(async () => {
    fn();
  });
};

beforeEach(() => {
  host = document.createElement("div");
  root = createRoot(host);
});
afterEach(() => act(() => root.unmount()));

/** The list-reload rules: a kept list keeps its rows through a page change, drops them when the
    list itself changes (a tab) or when a run fails, and a plain fetch never shows a previous
    identity's data under a new one. */
describe("useApi", () => {
  it("clears the previous result on a dep change when nothing is kept", async () => {
    const api = controlled();
    render({ load: api.load, dep: 1 });
    await settle(() => api.pending[0].resolve("page-1"));
    expect(last.data).toBe("page-1");
    render({ load: api.load, dep: 2 });
    expect(last.loading).toBe(true);
    expect(last.data).toBeNull();
  });

  it("keeps the rows through a page change and swaps them when the new page lands", async () => {
    const api = controlled();
    render({ load: api.load, dep: 1, keep: true, keepKey: "a" });
    await settle(() => api.pending[0].resolve("page-1"));
    render({ load: api.load, dep: 2, keep: true, keepKey: "a" });
    expect(last.loading).toBe(true);
    expect(last.data).toBe("page-1");
    await settle(() => api.pending[1].resolve("page-2"));
    expect(last.loading).toBe(false);
    expect(last.data).toBe("page-2");
  });

  it("drops the kept rows when the list changes (a new keepKey)", async () => {
    const api = controlled();
    render({ load: api.load, dep: 1, keep: true, keepKey: "a" });
    await settle(() => api.pending[0].resolve("tab-a"));
    render({ load: api.load, dep: 2, keep: true, keepKey: "b" });
    expect(last.loading).toBe(true);
    expect(last.data).toBeNull();
  });

  it("drops the kept rows when a run fails, so Retry starts from the loader", async () => {
    const api = controlled();
    render({ load: api.load, dep: 1, keep: true, keepKey: "a" });
    await settle(() => api.pending[0].resolve("page-1"));
    render({ load: api.load, dep: 2, keep: true, keepKey: "a" });
    await settle(() => api.pending[1].reject(new Error("boom")));
    expect(last.error).toBe("boom");
    expect(last.data).toBeNull();
    await act(async () => last.reload());
    expect(last.loading).toBe(true);
    expect(last.error).toBeNull();
    await settle(() => api.pending[2].resolve("page-2"));
    expect(last.data).toBe("page-2");
  });

  it("ignores an answer that lands after the deps moved on", async () => {
    const api = controlled();
    render({ load: api.load, dep: 1, keep: true, keepKey: "a" });
    render({ load: api.load, dep: 2, keep: true, keepKey: "a" });
    await settle(() => api.pending[1].resolve("page-2"));
    await settle(() => api.pending[0].resolve("page-1 (stale)"));
    expect(last.data).toBe("page-2");
  });
});
