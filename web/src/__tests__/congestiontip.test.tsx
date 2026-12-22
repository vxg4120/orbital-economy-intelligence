// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { expect, it, vi } from "vitest";
import { CongestionHeatmap } from "../components/CongestionHeatmap";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;
vi.mock("../hooks/useWidth", () => ({ useWidth: () => [() => {}, 330] }));

/** On a phone the count of a shell on the right of the map was written past the screen's edge. */
it("the count beside the pointer stays on the screen", async () => {
  window.innerWidth = 390;
  window.innerHeight = 844;
  const host = document.createElement("div");
  document.body.append(host);
  const root = createRoot(host);
  await act(async () =>
    root.render(<CongestionHeatmap bins={[{ alt_bin_km: 0, inc_bin_deg: 0, object_count: 3 }]} />),
  );
  const at = async (clientX: number, clientY: number) => {
    const cell = host.querySelector(".hm-cell")!;
    await act(async () => void cell.dispatchEvent(new MouseEvent("mouseover", { bubbles: true, clientX, clientY })));
    const { left, top } = host.querySelector<HTMLElement>(".hm-tip")!.style;
    await act(async () => void cell.dispatchEvent(new MouseEvent("mouseout", { bubbles: true })));
    return [left, top];
  };
  expect(await at(100, 300)).toEqual(["114px", "314px"]);
  expect(await at(328, 300)).toEqual(["240px", "314px"]);
  expect(await at(100, 840)).toEqual(["114px", "760px"]);
  await act(async () => root.unmount());
  host.remove();
});
