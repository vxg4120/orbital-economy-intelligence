// @vitest-environment jsdom
import { act, type ReactNode } from "react";
import { createRoot } from "react-dom/client";
import { afterEach, describe, expect, it, vi } from "vitest";
import { outliveTranslation } from "../lib/translated";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// a translator works beside the page's scripts, so what the app replaces it does not get to see
const { insertBefore, removeChild } = Node.prototype;
const { set: setText } = Object.getOwnPropertyDescriptor(Node.prototype, "nodeValue")!;
const put = (box: Node, node: Node, before: Node | null) => void insertBefore.call(box, node, before);
const take = (node: Node) => void removeChild.call(node.parentNode!, node);
outliveTranslation(document.body);

/** «A translation» of a text, which can be told from the text and turned back. */
const inOtherWords = (text: string) => `«${text.trim()}»`;
const textsIn = (box: Node) => {
  const walk = document.createTreeWalker(box, NodeFilter.SHOW_TEXT);
  const texts: Text[] = [];
  while (walk.nextNode()) if (walk.currentNode.nodeValue!.trim()) texts.push(walk.currentNode as Text);
  return texts;
};

/** A translator reads the page, and does something there when its answer comes. */
type Translator = (page: Node) => (() => void) | null;

/** The sentences of a page: the box that holds it, and those of its texts that `isNew`. */
function sentences(page: Node, isNew: (text: Text) => boolean): [Node, Text[]][] {
  const found = new Map<Node, Text[]>();
  for (const text of textsIn(page).filter(isNew)) {
    const box = text.parentElement!.closest(":not(a, b, em, small, span, font)")!;
    found.set(box, [...(found.get(box) ?? []), text]);
  }
  return [...found];
}

/** Chrome's, as its script does it (translate.googleapis.com, December 2026): an element in the place of
    each text, and where words change places also copies of the links and the like, with nothing left
    in the first ones. It takes each text once and never looks whether it has changed. */
const chrome = (swaps: boolean): Translator => {
  const taken = new WeakSet<Node>();
  const font = () => document.createElement("font");
  return (page) => {
    const asked = sentences(page, (text) => !taken.has(text) && !text.parentElement!.closest("font"));
    const answers = asked.map(([box, texts]) => [box, texts, texts.map((text) => inOtherWords(text.data))] as const);
    asked.forEach(([, texts]) => texts.forEach((text) => taken.add(text)));
    const answer = () => {
      for (const [box, all, answered] of answers) {
        const texts = all.filter((text) => box.contains(text));
        const places = texts.map((text) => {
          const place = font();
          put(text.parentNode!, place, text);
          return place;
        });
        texts.forEach(take);
        if (!swaps || texts.length < 2) {
          places.forEach((place, i) => {
            place.append(font());
            place.firstElementChild!.append(answered[all.indexOf(texts[i])]);
          });
          continue;
        }
        // the last words first
        for (let i = texts.length - 1; i >= 0; i--) {
          const piece = font();
          piece.append(answered[all.indexOf(texts[i])]);
          const home = places[i].parentElement!;
          const copy = home === places[0].parentElement ? piece : (home.cloneNode(false) as Element);
          if (copy !== piece) copy.append(piece);
          put(places[0], copy, null);
        }
      }
    };
    return asked.length ? answer : null;
  };
};

/** Safari's: another text in the place of each, and the links and the like out and in again. It does
    nothing where a text has changed since. */
const safari: Translator = (page) => {
  const asked = sentences(page, (text) => !text.data.startsWith("«")).map(
    ([box, texts]) => [box, texts, texts.map((text) => text.data)] as const,
  );
  const answer = () => {
    for (const [box, texts, was] of asked) {
      if (texts.some((text, i) => text.data !== was[i] || !box.contains(text))) continue;
      const parts = [...box.childNodes];
      for (const text of texts) {
        put(text.parentNode!, document.createTextNode(inOtherWords(text.data)), text);
        take(text);
      }
      for (const part of parts) {
        if (part.nodeType !== 1 || !part.textContent!.startsWith("«")) continue;
        const next = part.nextSibling;
        take(part);
        put(box, part, next);
      }
    }
  };
  return asked.length ? answer : null;
};

/** Firefox's: it goes on with the texts that are there, and makes one of several that stand together. */
const firefox: Translator = (page) => {
  const asked = sentences(page, (text) => !text.data.startsWith("«")).map(
    ([box, texts]) => [box, texts, texts.map((text) => text.data)] as const,
  );
  const answer = () => {
    for (const [box, texts, was] of asked) {
      if (texts.some((text, i) => text.data !== was[i] || !box.contains(text))) continue;
      for (const text of texts) {
        if (!text.parentNode) continue;
        let words = text.data;
        while (text.nextSibling?.nodeType === 3) {
          words += text.nextSibling.nodeValue;
          take(text.nextSibling);
        }
        setText!.call(text, inOtherWords(words));
      }
    }
  };
  return asked.length ? answer : null;
};

const TRANSLATORS: [string, () => Translator, boolean?][] = [
  ["Chrome's", () => chrome(false)],
  ["Chrome's, which changes the order of the words", () => chrome(true), true],
  ["Safari's", () => safari],
  ["Firefox's", () => firefox],
];

/** What a reader sees, turned back: the words and signs that a page has when nobody translates it. */
const words = (box: Node, inAnyOrder = false) => {
  const found = textsIn(box).flatMap((text) => text.data.match(/[a-z]+|\d+|[^\s\w«»]/gi) ?? []);
  return (inAnyOrder ? found.sort() : found).join(" ");
};

function open() {
  const box = document.body.appendChild(document.createElement("div"));
  const root = createRoot(box);
  return { box, show: (page: ReactNode) => act(() => root.render(page)) };
}
/** Until there is nothing left to translate. */
async function translate(by: Translator, box: Node) {
  for (let round = 1; ; round++) {
    const answer = by(box);
    if (!answer) return round - 1;
    if (round > 9) throw new Error("the translator never comes to an end");
    answer();
    await Promise.resolve(); // here the page hears of it
  }
}

afterEach(() => {
  vi.restoreAllMocks();
  document.body.textContent = "";
});

describe.each(TRANSLATORS)("a page translated by a browser like %s", (_name, start, swaps) => {
  const Download = ({ rows }: { rows: number }) => (
    <button>
      Download the list ({rows} rows)
    </button>
  );

  it("shows the number that is right now", async () => {
    const { box, show } = open();
    show(<Download rows={204} />);
    const by = start();
    await translate(by, box);
    expect(box.textContent).toContain("«");
    show(<Download rows={19} />);
    expect(box.textContent).toBe("Download the list (19 rows)");
    await translate(by, box);
    expect(box.textContent).toContain("«");
    expect(words(box, true)).toBe("( ) 19 Download list rows the");
  });

  it("is translated in one go when nothing has changed in it", async () => {
    const { box, show } = open();
    show(<Download rows={204} />);
    expect(await translate(start(), box)).toBe(1);
  });

  it("shows the right words each time when they are all that a box holds", async () => {
    const Note = ({ text }: { text: string }) => (
      <p>
        Note: <small>{text}</small>
      </p>
    );
    const { box, show } = open();
    const by = start();
    for (const text of ["one", "two", "three", "four"]) {
      show(<Note text={text} />);
      expect(box.textContent).toBe(`Note: ${text}`);
      await translate(by, box);
      expect(words(box, true)).toBe(`: Note ${text}`);
    }
  });

  it("goes on when something comes or goes beside a translated text", async () => {
    const Line = ({ day, more }: { day?: string; more: boolean }) => (
      <p>
        Read on {day && <b>{day}</b>} from <a href="#a">the archive</a>
        {more ? " and others" : null}.
      </p>
    );
    const { box, show } = open();
    show(<Line more />);
    const by = start();
    await translate(by, box);
    show(<Line more day="Monday" />);
    expect(box.textContent).toBe("Read on Monday from the archive and others.");
    await translate(by, box);
    show(<Line more={false} />);
    expect(box.textContent).toBe("Read on  from the archive.");
    expect(box.querySelectorAll("a, b")).toHaveLength(1);
    show(<></>);
    expect(box.childNodes).toHaveLength(0);
  });

  it("lets a list be sorted anew", async () => {
    const List = ({ of }: { of: string[] }) => (
      <div>
        {of.map((name) => (
          <span key={name}>{name} </span>
        ))}
        {of.length} in all
      </div>
    );
    const { box, show } = open();
    show(<List of={["one", "two", "three"]} />);
    const by = start();
    await translate(by, box);
    show(<List of={["three", "one", "four"]} />);
    expect(box.textContent).toBe("three one four 3 in all");
  });

  it("does not show a translation of what was there before", async () => {
    const { box, show } = open();
    show(<Download rows={204} />);
    const by = start();
    const answer = by(box)!;
    show(<Download rows={19} />);
    answer();
    await Promise.resolve();
    expect(box.textContent).toBe("Download the list (19 rows)");
    // and is translated all the same
    await translate(by, box);
    expect(box.textContent).toContain("«");
    expect(words(box, true)).toBe("( ) 19 Download list rows the");
  });

  it("shows what a page shows that nobody translates, whatever happens when", async () => {
    // the numbers that decide, the same in every run
    let seed = 7;
    const any = (n: number) => {
      seed = (seed * 48271) % 2147483647;
      return seed % n;
    };
    const NAMES = ["alpha", "beta", "gamma", "delta", "epsilon"];
    const Page = ({ n, list, more, note }: { n: number; list: string[]; more: boolean; note: string }) => (
      <main>
        <h1>Page {n}</h1>
        <p>
          {more && <b>New: </b>}
          Download {n} rows{more ? " now" : null}, or <a href="#all">all {n + 1} of them</a>
          {note && <em> ({note})</em>}. {note}
        </p>
        <ul>
          {list.map((name) => (
            <li key={name}>
              <a href={`#${name}`}>row {name}</a> of {n}
            </li>
          ))}
        </ul>
        <div>
          {list.map((name) => (
            <span key={name}>{name}, </span>
          ))}
          <small>{note || "no note"}</small>
        </div>
        {n % 2 ? <p>an odd page</p> : "an even page"}
      </main>
    );
    const by = start();
    const page = open();
    const twin = open();
    const change = () => {
      const list = NAMES.filter(() => any(3)).sort(() => any(3) - 1);
      const next = <Page n={any(6)} list={list} more={any(2) > 0} note={["", "one", "two"][any(3)]} />;
      twin.show(next);
      page.show(next);
    };
    const asked: (() => void)[] = []; // and not answered yet
    change();
    for (let step = 0; step < 400; step++) {
      const what = any(5);
      if (what < 2) change();
      else if (what < 3) {
        const answer = by(page.box);
        if (answer) asked.push(answer);
      } else if (asked.length) asked.splice(any(asked.length), 1)[0]();
      if (any(4)) await Promise.resolve();
      else change(); // before the page has heard of what a translator did
      expect(words(page.box, swaps)).toBe(words(twin.box, swaps));
    }
    for (const answer of asked) {
      answer();
      await Promise.resolve();
    }
    await translate(by, page.box);
    expect(words(page.box, swaps)).toBe(words(twin.box, swaps));
    expect(textsIn(page.box).every((text) => text.data.startsWith("«"))).toBe(true);
  });
});

describe("a reader who goes back to the original words", () => {
  it("sees the right ones, then and later", async () => {
    const { box, show } = open();
    show(<p>There are {1} of them</p>);
    await translate(chrome(false), box);
    // each text comes back to where the translator has put its own
    for (const font of box.querySelectorAll("p > font")) {
      put(font.parentNode!, document.createTextNode(font.textContent!.replace(/[«»]/g, " ")), font);
      take(font);
    }
    await Promise.resolve();
    expect(words(box)).toBe("There are 1 of them");
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them</p>");
  });
});

describe("a page that nobody translates", () => {
  it("keeps its texts", () => {
    const { box, show } = open();
    show(<p>There are {1} of them</p>);
    const texts = [...box.firstChild!.childNodes];
    show(<p>There are {2} of them</p>);
    expect(box.textContent).toBe("There are 2 of them");
    expect([...box.firstChild!.childNodes]).toEqual(texts);
  });

  it("does not mind what is not where React left it", () => {
    const [box, there, gone] = ["p", "b", "i"].map((name) => document.createElement(name));
    expect(box.insertBefore(there, gone)).toBe(there);
    expect(box.removeChild(gone)).toBe(gone);
    expect(box.outerHTML).toBe("<p><b></b></p>");
  });
});

describe("what an extension has added to a page", () => {
  /** "There are 1 of them", and a note behind it. */
  async function withNote() {
    const page = open();
    page.show(<p>There are {1} of them</p>);
    const note = document.createElement("span");
    note.append("a note");
    put(page.box.firstChild!, note, null);
    await Promise.resolve();
    return { ...page, note };
  }

  it("stays, and is the extension's to change", async () => {
    const { box, show, note } = await withNote();
    setText!.call(note.firstChild, "a better note");
    take(note);
    put(box.firstChild!, note, null);
    await Promise.resolve();
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them<span>a better note</span></p>");
  });

  it("stays when a translated text changes beside it", async () => {
    const { box, show, note } = await withNote();
    await translate(chrome(false), box);
    const [text] = textsIn(note);
    show(<p>There are {2} of them</p>);
    expect(words(box)).toBe("There are 2 of them a note");
    expect(textsIn(note)[0]).toBe(text);
  });

  it("does not come back once the extension has taken it away", async () => {
    const { box, show, note } = await withNote();
    await translate(chrome(false), box);
    take(note);
    await Promise.resolve();
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them</p>");
  });
});

describe("a sentence that was translated long after it had changed", () => {
  it("stays as it is: nothing older can still be on its way", async () => {
    const { box, show } = open();
    show(<p>There are {1} of them</p>);
    const by = chrome(false);
    await translate(by, box);
    show(<p>There are {2} of them</p>);
    const now = performance.now();
    vi.spyOn(performance, "now").mockReturnValue(now + 31_000);
    expect(await translate(by, box)).toBe(1);
    expect(box.textContent).toContain("«2»");
  });
});
