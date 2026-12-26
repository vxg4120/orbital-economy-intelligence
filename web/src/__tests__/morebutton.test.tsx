// @vitest-environment jsdom
import { act, useState } from "react";
import { createRoot } from "react-dom/client";
import { expect, it } from "vitest";
import { MoreButton } from "../components/MoreButton";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const ROW_PX = 30;
function List() {
  const [all, setAll] = useState(false);
  return (
    <>
      <ul>{Array.from({ length: all ? 269 : 15 }, (_, i) => <li key={i} />)}</ul>
      <MoreButton open={all} onToggle={() => setAll(!all)}>
        {all ? "Show the first 15" : "Show all 269"}
      </MoreButton>
    </>
  );
}

/** The rows went from above the window, and the button that was pressed with them: 3,463 px. */
it("stays where it was when the rows above it go, and lets those that come push it down", async () => {
  const host = document.body.appendChild(document.createElement("div"));
  const root = createRoot(host);
  await act(async () => root.render(<List />));
  const button = host.querySelector("button")!;
  let y = 200;
  const at = () => 400 + ROW_PX * host.querySelectorAll("li").length - y;
  button.getBoundingClientRect = () => ({ top: at() }) as DOMRect;
  window.scrollBy = ((_: number, by: number) => void (y += by)) as typeof window.scrollBy;
  const press = () => act(async () => button.click());

  await press();
  expect([button.textContent, button.getAttribute("aria-expanded"), y]).toEqual(["Show the first 15", "true", 200]);
  y = at() - 500; // on to its end
  const stood = at();
  await press();
  expect([button.textContent, button.getAttribute("aria-expanded"), at()]).toEqual(["Show all 269", "false", stood]);
  await press(); // and once more, from there
  expect(at()).toBe(stood + ROW_PX * 254);
  await act(async () => root.unmount());
  host.remove();
});
