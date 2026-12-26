// @vitest-environment jsdom
import { act } from "react";
import { createRoot } from "react-dom/client";
import { describe, expect, it } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import { StaticRouter } from "react-router-dom/server";
import { DataTable, Pager, pastTheEnd } from "../components/DataTable";
import { Async } from "../components/States";
import css from "../theme.css?raw";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

const noop = () => {};

/** What a pager on this page asks for when its Prev is pressed, and then its Next. */
function presses(offset: number, total: number, shown: number): number[][] {
  const asked: number[] = [];
  const host = document.createElement("div");
  const root = createRoot(host);
  act(() =>
    root.render(<Pager offset={offset} limit={50} total={total} shown={shown} onOffset={(n) => asked.push(n)} />),
  );
  const answers = [...host.querySelectorAll("button")].map((button) => {
    act(() => button.click());
    return asked.splice(0);
  });
  act(() => root.unmount());
  return answers;
}

/** Chrome translates each head once. One whose text changed went back to English and stayed so. */
it("sorts a column without a change of the words in its head", () => {
  const head = (dir?: "asc" | "desc") => {
    const table = document.createElement("div");
    table.innerHTML = renderToStaticMarkup(
      <DataTable
        columns={[{ key: "fleet", header: "Fleet", sortable: true, render: () => null }]}
        rows={[]}
        rowKey={() => ""}
        sort={dir && { key: "fleet", dir }}
        onSort={noop}
      />,
    );
    const th = table.querySelector("th")!;
    return [th.getAttribute("aria-sort"), th.textContent, th.querySelectorAll(".sort-caret").length];
  };
  expect(head()).toEqual([null, "Fleet", 1]);
  expect(head("asc")).toEqual(["ascending", "Fleet", 1]);
  expect(head("desc")).toEqual(["descending", "Fleet", 1]);
  // theme.css draws the arrow
  const arrows = [...css.matchAll(/(\[aria-sort[^\]]*\])? \.sort-caret::after \{\s*content: "(.)"/g)];
  expect(arrows.map(([, of, arrow]) => [of, arrow])).toEqual([
    [undefined, "↕"],
    ['[aria-sort="ascending"]', "▲"],
    ['[aria-sort="descending"]', "▼"],
  ]);
});

/** The pager prints the range this page really covers; a page past the end (the list shrank
    since it was counted) says so instead of an inverted "51–50". */
describe("Pager", () => {
  it("ends the range where the page ends", () => {
    const html = renderToStaticMarkup(
      <Pager offset={50} limit={50} total={1435} shown={50} onOffset={noop} />,
    );
    expect(html).toContain("51–100 of 1,435");
  });
  it("names an empty page instead of printing an inverted range", () => {
    const html = renderToStaticMarkup(
      <Pager offset={50} limit={50} total={1435} shown={0} onOffset={noop} />,
    );
    expect(html).toContain("nothing on this page · 1,435 total");
    expect(html).not.toContain("51–50");
  });
  // an address can name a page past the end, and the rows of a page that is loading are not counted
  it("names it while it is still loading too", () => {
    const html = renderToStaticMarkup(<Pager offset={4450} limit={50} total={34} onOffset={noop} />);
    expect(html).toContain("nothing on this page · 34 total");
    expect(html).toContain('aria-disabled="true">Next ›');
  });
  it("prints 0–0 of 0 for an empty list", () => {
    const html = renderToStaticMarkup(<Pager offset={0} limit={50} total={0} shown={0} onOffset={noop} />);
    expect(html).toContain("0–0 of 0");
  });
  // the Prev just pressed to reach page one stays focusable while it goes inert: a control
  // disabled under the keyboard focus drops it to the body
  it("marks the end buttons aria-disabled, never disabled", () => {
    const first = renderToStaticMarkup(<Pager offset={0} limit={50} total={60} shown={50} onOffset={noop} />);
    expect(first).toContain('aria-disabled="true">‹ Prev');
    expect(first).toContain('<button class="btn">Next ›');
    expect(first).not.toContain(" disabled");
    const last = renderToStaticMarkup(<Pager offset={50} limit={50} total={60} shown={10} onOffset={noop} />);
    expect(last).toContain('<button class="btn">‹ Prev');
    expect(last).toContain('aria-disabled="true">Next ›');
  });
  // an aria-disabled button is still focusable and still fires onClick, so the handlers carry
  // the guard the disabled attribute used to provide
  it("ignores activation of an inert end button", () => {
    expect(presses(0, 60, 50)).toEqual([[], [50]]);
    expect(presses(50, 60, 10)).toEqual([[0], []]);
  });
  // a page number out of an old link can lie far past the end of a list that has shrunk
  it("goes back from past the end to the last page that has rows", () => {
    const back = (offset: number, total: number) => presses(offset, total, 0)[0];
    expect(back(4450, 34)).toEqual([0]);
    expect(back(4450, 170)).toEqual([150]);
    expect(back(200, 200)).toEqual([150]);
    expect(back(200, 0)).toEqual([0]);
  });
  it("names a page past the end only when the list still has rows", () => {
    expect(pastTheEnd(0, 1435)).toBe(true);
    expect(pastTheEnd(0, 0)).toBe(false);
    expect(pastTheEnd(14, 1435)).toBe(false);
  });
  it("makes Next inert on a page past the end", () => {
    const html = renderToStaticMarkup(<Pager offset={50} limit={50} total={1435} shown={0} onOffset={noop} />);
    expect(html).toContain('aria-disabled="true">Next ›');
    expect(html).toContain('<button class="btn">‹ Prev');
  });
});

/** A list refetching with useApi's `keep` stays on screen, dimmed and marked busy, so the pager
    that asked for the next page is never unmounted under the keyboard focus. */
describe("Async with a kept list", () => {
  const list = (rows: string[]) => (
    <ul>
      {rows.map((r) => (
        <li key={r}>{r}</li>
      ))}
    </ul>
  );
  it("keeps the previous rows mounted inside a busy wrapper while reloading", () => {
    const state = { data: ["row-a", "row-b"], loading: true, error: null, reload: noop, keep: true };
    const html = renderToStaticMarkup(<Async state={state}>{list}</Async>);
    expect(html).toContain('<div class="reloading" aria-busy="true">');
    expect(html).toContain("<li>row-a</li>");
  });
  it("renders the same wrapper, no longer busy, once the page lands (no remount under focus)", () => {
    const state = { data: ["row-a"], loading: false, error: null, reload: noop, keep: true };
    const html = renderToStaticMarkup(<Async state={state}>{list}</Async>);
    expect(html).toBe("<div><ul><li>row-a</li></ul></div>");
  });
  it("adds no wrapper to a one-shot fetch", () => {
    const state = { data: ["row-a"], loading: false, error: null, reload: noop };
    const html = renderToStaticMarkup(<Async state={state}>{list}</Async>);
    expect(html).toBe("<ul><li>row-a</li></ul>");
  });
  it("shows the loader, not a wrapper, when there is nothing to keep yet", () => {
    const state = { data: null, loading: true, error: null, reload: noop, keep: true };
    const html = renderToStaticMarkup(<Async state={state}>{list}</Async>);
    expect(html).not.toContain("reloading");
    expect(html).toContain("state--loading");
  });
});

/** The page of predicted reentries heads its rows week by week. */
describe("DataTable groups", () => {
  const columns = [{ key: "n", header: "N", render: (x: { n: number }) => x.n }, { key: "m", header: "M", render: () => "m" }];
  const rows = [{ n: 1 }, { n: 2 }, { n: 11 }];
  const table = (groups?: { key: (x: { n: number }) => string; heading: (run: { n: number }[]) => string }) =>
    renderToStaticMarkup(<DataTable columns={columns} rows={rows} rowKey={(x) => x.n} groups={groups} />);

  it("puts each run of rows under a heading that names it to a screen reader", () => {
    const html = table({ key: (x) => String(Math.floor(x.n / 10)), heading: (run) => `${run.length} from ${run[0].n}` });
    expect(html.match(/<tbody>/g)).toHaveLength(2);
    expect(html).toContain(
      '<tr class="dtable__group"><th colSpan="2" scope="rowgroup"><span>2 from 1</span></th></tr><tr><td>1</td>',
    );
    expect(html).toContain('<span>1 from 11</span></th></tr><tr><td>11</td>');
  });

  it("leaves a table without groups in one body", () => {
    expect(table().match(/<tbody>/g)).toHaveLength(1);
    expect(table()).not.toContain("dtable__group");
  });
});

/** A row was a click handler and nothing else: no new tab, no address to copy. */
describe("DataTable with rowTo", () => {
  const table = (rowTo?: (r: { id: number }) => string) =>
    renderToStaticMarkup(
      <StaticRouter location="/operators">
        <DataTable
          columns={[
            { key: "norad", header: "NORAD", num: true, render: (r: { id: number }) => r.id * 10 },
            { key: "name", header: "Object", render: (r) => <b>No. {r.id}</b> },
          ]}
          rows={[{ id: 1 }, { id: 2 }]}
          rowKey={(r) => r.id}
          onRowClick={noop}
          rowTo={rowTo}
        />
      </StaticRouter>,
    );
  it("makes the row's name a link, and no second stop for the keyboard", () => {
    const html = table((r) => `/operators/${r.id}?page=2`);
    expect(html.match(/<a [^>]*>/g)).toEqual([
      '<a class="dtable__to" tabindex="-1" href="/operators/1?page=2">',
      '<a class="dtable__to" tabindex="-1" href="/operators/2?page=2">',
    ]);
    expect(html).toContain('href="/operators/2?page=2"><b>No. 2</b></a>');
    expect(html.match(/<tr[^>]*tabindex="0"/g)).toHaveLength(2);
  });
  it("leaves the cells alone without an address", () => {
    expect(table()).not.toContain("<a ");
  });
});
