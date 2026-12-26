// @vitest-environment jsdom
import { act, startTransition, Suspense, type ReactNode } from "react";
import { createPortal } from "react-dom";
import { createRoot } from "react-dom/client";
import { renderToStaticMarkup } from "react-dom/server";
import { afterEach, beforeEach, describe, expect, it, vi } from "vitest";
import { outliveTranslation } from "../lib/translated";
import main from "../main.tsx?raw";

(globalThis as { IS_REACT_ACT_ENVIRONMENT?: boolean }).IS_REACT_ACT_ENVIRONMENT = true;

// a translator works beside the page's scripts, so what the app replaces it does not get to see. But some
// are one of them: Google's is, in a page that Google serves
let within = false;
const { insertBefore, removeChild } = Node.prototype;
const { set: setText } = Object.getOwnPropertyDescriptor(Node.prototype, "nodeValue")!;
const { set: setContent } = Object.getOwnPropertyDescriptor(Node.prototype, "textContent")!;
const put = (box: Node, node: Node, before: Node | null) =>
  void (within ? box.insertBefore(node, before) : insertBefore.call(box, node, before));
const take = (node: Node) =>
  void (within ? node.parentNode!.removeChild(node) : removeChild.call(node.parentNode!, node));
const write = (text: Node, words: string, how: "nodeValue" | "textContent" = "nodeValue") =>
  void (within ? (text[how] = words) : (how === "nodeValue" ? setText : setContent)!.call(text, words));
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
  // it first writes the old words, and the new ones only when that is in the page
  const fill = (place: Element, words: string) => {
    const text = document.createTextNode(words.slice(1, -1));
    put(place, text, null);
    write(text, words, "textContent");
  };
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
        const isMoving = swaps && texts.length > 1;
        // the last words first
        for (let i = texts.length - 1; i >= 0; i--) {
          const piece = font();
          const home = places[i].parentElement!;
          const copy = home === places[0].parentElement ? piece : (home.cloneNode(false) as Element);
          put(places[isMoving ? 0 : i], isMoving ? copy : piece, null);
          if (isMoving && copy !== piece) put(copy, piece, null);
          fill(piece, answered[all.indexOf(texts[i])]);
        }
        texts.forEach(take);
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
        write(text, inOtherWords(words));
      }
    }
  };
  return asked.length ? answer : null;
};

const TRANSLATORS = [
  { like: "Chrome's", start: () => chrome(false), swaps: false },
  { like: "Chrome's, which changes the order of the words", start: () => chrome(true), swaps: true },
  { like: "Safari's", start: () => safari, swaps: false },
  { like: "Firefox's", start: () => firefox, swaps: false },
].flatMap((one) => [
  { by: "a browser", ...one, isWithin: false },
  { by: "a tool that is part of it and works", ...one, isWithin: true },
]);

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
  within = false;
  vi.restoreAllMocks();
  document.body.textContent = "";
});

describe.each(TRANSLATORS)("a page translated by $by like $like", ({ start, swaps, isWithin }) => {
  beforeEach(() => void (within = isWithin));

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

  it.each([
    ["a text among others", (n: number) => <p>There are {n} of them</p>],
    ["the only text of its box", (n: number) => <p>{`There are ${n} of them`}</p>],
  ])("shows what is right now, though it was translated only a moment ago: %s", (_what, page) => {
    const { box, show } = open();
    const by = start();
    for (const n of [1, 2, 3, 4]) {
      show(page(n));
      expect(box.textContent).toBe(`There are ${n} of them`);
      by(box)!(); // and nobody has heard of it yet when the next number comes
    }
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

  it("says nothing more where there is nothing left to say", async () => {
    const page = (n: number, more: string) => (
      <p>
        There are {n} rows<small>{more}</small>
      </p>
    );
    const { box, show } = open();
    show(page(1, ", all of them"));
    await translate(start(), box);
    show(page(1, ""));
    expect(words(box)).toBe("There are 1 rows");
    show(page(2, ""));
    expect(words(box)).toBe("There are 2 rows");
  });

  it("goes on when something comes or goes beside a translated text", async () => {
    const Others = () => " and others";
    const Line = ({ day, more }: { day?: string; more: boolean }) => (
      <p>
        Read on {day && <b>{day}</b>} from <a href="#a">the archive</a>
        {more ? <Others /> : null}.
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
    await Promise.resolve();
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
    let seed = 14;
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
          <small>{note || "no note"}</small> <b>{n}</b>
        </div>
        {n % 2 ? <p>an odd page</p> : "an even page"}
      </main>
    );
    const by = start();
    const page = open();
    const twin = open();
    let now = { n: 0, list: NAMES, more: true, note: "" };
    const change = () => {
      if (any(2)) {
        const list = NAMES.filter(() => any(3)).sort(() => any(3) - 1);
        now = { ...now, list, more: any(2) > 0, note: ["", "one", "two"][any(3)] };
      }
      now = { ...now, n: any(6) };
      page.show(<Page {...now} />); // before its twin: that would make the page listen first
      twin.show(<Page {...now} />);
    };
    const asked: (() => void)[] = []; // and not answered yet
    change();
    for (let step = 0; step < 400; step++) {
      const what = any(8);
      if (what < 1) change();
      else if (what < 4) {
        const answer = by(page.box);
        if (answer) asked.push(answer);
      } else if (asked.length) asked.splice(any(asked.length), 1)[0]();
      if (any(2)) change(); // before the page has heard of what a translator did
      await Promise.resolve();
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

  it("has elements in the place of a text, and a text in the place of elements", () => {
    const { box, show } = open();
    for (const page of [<p>none</p>, <p><b>one</b></p>, <p>two</p>, <p>{3}</p>, <p><i>f</i>our</p>, <p />]) {
      show(page);
      expect(box.childNodes).toHaveLength(1);
      expect(box.innerHTML).toBe(renderToStaticMarkup(page));
    }
  });

  it("hides a text behind what stands there until the rest has come, and shows it again", async () => {
    let come = () => {};
    let rest: Promise<void> | null = null;
    const Rest = () => {
      if (rest) throw rest;
      return null;
    };
    const Line = () => (
      <p>
        <Suspense fallback="on its way">
          There are {1} of them
          <Rest />
        </Suspense>
      </p>
    );
    const { box, show } = open();
    show(<Line />);
    expect(box.textContent).toBe("There are 1 of them");
    rest = new Promise((resolve) => (come = resolve));
    show(<Line />);
    expect(box.textContent).toBe("on its way");
    await act(async () => {
      rest = null;
      come();
    });
    expect(box.textContent).toBe("There are 1 of them");
  });

  it("does not bring back what has gone together with its component", async () => {
    const Others = () => " and others";
    const Line = ({ n }: { n: number }) => (
      <p>
        There are {n} of them{n === 1 && <Others />}
      </p>
    );
    const { box, show } = open();
    for (const n of [1, 2, 3]) {
      show(<Line n={n} />);
      await Promise.resolve();
    }
    expect(box.textContent).toBe("There are 3 of them");
  });

  it("does not bring back what has gone from where a portal had put it", async () => {
    const { box: elsewhere } = open();
    const Notes = ({ of }: { of: string[] }) => (
      <>
        {of.map((name) => (
          <i key={name}>{createPortal(<p>{name}</p>, elsewhere)}</i>
        ))}
      </>
    );
    const { show } = open();
    for (const of of [["one", "two"], ["two"], ["two", "three"]]) {
      show(<Notes of={of} />);
      await Promise.resolve();
      expect(elsewhere.innerHTML).toBe(of.map((name) => `<p>${name}</p>`).join(""));
    }
  });

  it("reads the words of a list once, however many of its rows change", async () => {
    const { box, show } = open();
    const rows = (of: number[]) => (
      <ul>
        {of.map((n) => (
          <li key={n}>row {n}</li>
        ))}
      </ul>
    );
    show(rows([1, 2, 3]));
    await Promise.resolve();
    const read = vi.fn();
    Object.defineProperty(box.firstChild, "textContent", { get: read });
    show(rows([9, 8, 7, 6, 3, 1]));
    await Promise.resolve();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("does not mind what is not where React left it", () => {
    const { box, show } = open();
    show([<p key={1}><b /><i /></p>, <p key={2} />]);
    const [{ children }, elsewhere] = [...box.children];
    const [one, two] = [...children];
    expect(elsewhere.removeChild(one)).toBe(one);
    expect(elsewhere.insertBefore(one, two)).toBe(one);
    expect(elsewhere.outerHTML).toBe("<p><b></b></p>");
  });
});

describe.each([
  ["", put],
  [" from within", (box: Node, node: Node) => void box.appendChild(node)],
])("what an extension has added to a page%s", (_how, add) => {
  /** "There are 1 of them", and a note behind it. */
  async function withNote() {
    const page = open();
    page.show(<p>There are {1} of them</p>);
    const note = document.createElement("span");
    note.append("a note");
    add(page.box.firstChild!, note, null);
    await Promise.resolve();
    return { ...page, note };
  }

  it("stays, and is the extension's to change", async () => {
    const { box, show, note } = await withNote();
    setText!.call(note.firstChild, "a better note");
    take(note);
    add(box.firstChild!, note, null);
    await Promise.resolve();
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them<span>a better note</span></p>");
  });

  it("stays, also when it is nothing but a text", async () => {
    const { box, show } = open();
    show(<p>There are {1} of them</p>);
    const note = document.createTextNode(", a note");
    add(box.firstChild!, note, null);
    await Promise.resolve();
    setText!.call(note, ", a better note");
    await Promise.resolve();
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them, a better note</p>");
  });

  it("stays when a translated text changes beside it", async () => {
    const { box, show, note } = await withNote();
    await translate(chrome(false), box);
    const [text] = textsIn(note);
    show(<p>There are {2} of them</p>);
    expect(words(box)).toBe("There are 2 of them a note");
    expect(textsIn(note)[0]).toBe(text);
  });

  it("gives way to the app's words where the app had none", async () => {
    const Line = ({ n, note }: { n: number; note: string }) => (
      <p>
        There are {n} of them<small>{note}</small>
      </p>
    );
    const { box, show } = open();
    show(<Line n={1} note="" />);
    add(box.querySelector("small")!, document.createTextNode("some"), null);
    await Promise.resolve();
    show(<Line n={1} note=", all here" />);
    await translate(chrome(false), box);
    show(<Line n={2} note=", all here" />);
    expect(box.innerHTML).toBe("<p>There are 2 of them<small>, all here</small></p>");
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

describe.each([false, true])("a text that an extension has marked (from within: %s)", (isWithin) => {
  beforeEach(() => void (within = isWithin));

  /** Puts an element around the first `letters` of a text, in one go. */
  const mark = (text: Text, letters = text.length) => {
    if (letters < text.length) text.splitText(letters);
    const around = document.createElement("mark");
    put(text.parentNode!, around, text);
    take(text);
    put(around, text, null);
  };

  it("is whole again when its sentence changes, though only its beginning was marked", async () => {
    const { box, show } = open();
    show(<p>There are {0} of them</p>);
    show(<p>There are {1} of them</p>);
    mark(textsIn(box)[0], 3);
    await Promise.resolve();
    expect(box.textContent).toBe("There are 1 of them");
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them</p>");
  });

  it("changes when it was marked again and again, one mark inside the other", async () => {
    const { box, show } = open();
    show(<p>There are {0} of them</p>);
    show(<p>There are {1} of them</p>);
    await Promise.resolve(); // React is through
    const [, one] = textsIn(box);
    for (let time = 0; time < 3; time++) {
      mark(one);
      await Promise.resolve();
      expect(box.textContent).toBe("There are 1 of them");
    }
    show(<p>There are {2} of them</p>);
    expect(box.innerHTML).toBe("<p>There are 2 of them</p>");
  });
});

describe("words that a tool marks which is part of the page, as Hypothesis is", () => {
  // step for step as its version 1.1772.0 does it
  const mark = (box: Node, words: string) => {
    let text = textsIn(box).find((one) => one.data.includes(words))!;
    const at = text.data.indexOf(words);
    if (at > 0) text = text.splitText(at);
    if (text.data.length > words.length) text.splitText(words.length);
    const around = document.createElement("hypothesis-highlight");
    text.parentNode!.replaceChild(around, text);
    around.appendChild(text);
    return around;
  };
  const unmark = (around: Element) => {
    for (const node of [...around.childNodes]) around.parentNode!.insertBefore(node, around);
    around.remove();
  };
  const Line = ({ n }: { n: number }) => (
    <p>
      <b>{n} changes</b>{" "}
      in papers released from May to June <i>2026</i>
    </p>
  );
  const line = (n: number) => `${n} changes in papers released from May to June 2026`;

  describe.each(["in papers released", "released", "from May to June"])("%s", (what) => {
    it("are where they were when the mark is taken away at once", async () => {
      const { box, show } = open();
      show(<Line n={70} />);
      unmark(mark(box, what));
      expect(words(box)).toBe(line(70));
      await Promise.resolve();
      show(<Line n={5} />);
      expect(words(box)).toBe(line(5));
    });

    it.each([true, false])("stay where they are, now and at the next change (heard of in between: %s)", async (heard) => {
      const hear = async () => void (heard && (await Promise.resolve()));
      const { box, show } = open();
      show(<Line n={70} />);
      show(<Line n={5} />);
      await Promise.resolve(); // React is through
      const around = mark(box, what);
      expect(words(box)).toBe(line(5));
      await Promise.resolve();
      expect(words(box)).toBe(line(5));
      expect(around.isConnected).toBe(true); // though its sentence had only just changed
      show(<Line n={7} />);
      expect(words(box)).toBe(line(7));
      const again = mark(box, what);
      await hear();
      unmark(again);
      expect(words(box)).toBe(line(7));
      await hear();
      show(<Line n={9} />);
      expect(words(box)).toBe(line(9));
    });
  });
});

describe.each([false, true])("a tool (from within: %s)", (isWithin) => {
  beforeEach(() => void (within = isWithin));

  // as many scripts do that put words in the place of others: in what is new, or everywhere again
  describe.each(["nodeValue", "textContent"] as const)("may write every text back, changed or not, as its %s", (how) => {
    it.each([false, true])("(everywhere: %s)", async (isEverywhere) => {
      const page = (n: number) => (
        <>
          <h2>
            All rows: <b>{n}</b>
          </h2>
          <p>
            There are <b>{n}</b> rows <i>today</i>
          </p>
          <p>And nothing else</p>
        </>
      );
      const { box, show } = open();
      let rounds = 0;
      const replace = (node: Node) =>
        (node.nodeType === 3 ? [node] : textsIn(node)).forEach((text) =>
          write(text, text.nodeValue!.replace("rows", "lines"), how),
        );
      const tool = new MutationObserver((records) => {
        // the two would go on for ever
        if (++rounds > 50) return tool.disconnect();
        if (isEverywhere) replace(box);
        else for (const { addedNodes } of records) addedNodes.forEach(replace);
      });
      show(page(1));
      tool.observe(box, { childList: true, subtree: true });
      replace(box);
      for (const n of [2, 3, 4]) {
        show(page(n));
        await vi.waitFor(() =>
          expect(box.textContent).toBe(`All lines: ${n}There are ${n} lines todayAnd nothing else`),
        );
      }
      tool.disconnect();
      expect(rounds).toBeLessThan(10);
    });
  });

  // as translators do that show nothing but the translation
  it.each(["nodeValue", "textContent"] as const)("may change its mind before anybody hears of it (%s)", (how) => {
    const page = (n: number) => <p>There are {n} rows</p>;
    const { box, show } = open();
    show(page(204));
    const rows = textsIn(box).find((text) => text.data === " rows")!;
    for (const word of [" lines", " rows"]) write(rows, word, how);
    show(page(19));
    expect(box.textContent).toBe("There are 19 rows");
  });

  it.each(["in the middle", "at the end"])("may write a word that stays as it is %s of its work", async (when) => {
    const page = (n: number) => (
      <p>
        There are {n} rows since <b>{2026}</b> in all
      </p>
    );
    const { box, show } = open();
    const shout = async () => {
      const p = box.querySelector("p")!;
      const all = Array.from(p.childNodes);
      const year = textsIn(p).find((text) => text.data === "2026")!;
      const words = textsIn(p).filter((text) => text !== year);
      all.forEach((node) => take(node));
      if (when === "in the middle") write(year, year.data);
      all.forEach((node) => put(p, node, null));
      for (const text of words) write(text, text.data.toUpperCase());
      if (when === "at the end") write(year, year.data);
      await Promise.resolve();
    };
    show(page(204));
    show(page(19));
    await Promise.resolve();
    // so soon after the change this may be a translation of what was there before
    await shout();
    expect(box.innerHTML).toBe("<p>There are 19 rows since <b>2026</b> in all</p>");
    await shout();
    expect(box.innerHTML).toBe("<p>THERE ARE 19 ROWS SINCE <b>2026</b> IN ALL</p>");
    show(page(20));
    expect(box.innerHTML).toBe("<p>There are 20 rows since <b>2026</b> in all</p>");
  });

  it("may be late twice, the first time at the very moment of the next change", async () => {
    const page = (n: number) => <p>There are {n} rows</p>;
    const { box, show } = open();
    const say = (words: string) => {
      Array.from(box.firstChild!.childNodes).forEach((node) => take(node));
      put(box.firstChild!, document.createTextNode(words), null);
    };
    show(page(204));
    show(page(19));
    await Promise.resolve();
    say("204 ROWS");
    show(page(20));
    await Promise.resolve();
    say("19 ROWS");
    await Promise.resolve();
    expect(box.textContent).toBe("There are 20 rows");
  });

  it("may be at work, soon after a change, while something changes that it has taken out", async () => {
    const page = (n: number, m: number) => (
      <>
        <p>There are {n} rows</p>
        <p>Of them {m} are new</p>
      </>
    );
    const { box, show } = open();
    show(page(204, 3));
    show(page(19, 3));
    await Promise.resolve();
    const [first, second] = Array.from(box.querySelectorAll("p"));
    for (const text of textsIn(first)) write(text, text.data.toUpperCase());
    take(second);
    show(page(19, 4));
    await Promise.resolve();
    expect(first.textContent).toBe("There are 19 rows");
    put(box, second, null);
    expect(second.textContent).toBe("Of them 4 are new");
  });

  describe("may show that it is at work before it puts its words in the place of ours", () => {
    /** Puts a sign into a box, and gives back what happens when the answer is there. */
    const begin = (place: Element) => {
      const ours = [...place.childNodes];
      const its = inOtherWords(place.textContent!);
      const sign = document.createElement("span");
      sign.append(document.createElement("i"));
      put(place, sign, null);
      return () => {
        if (!sign.isConnected) return;
        sign.textContent = its;
        ours.forEach((text) => text.parentNode && take(text));
      };
    };

    it("and the number changes later", async () => {
      const { box, show } = open();
      show(<p>There are {204} rows</p>);
      const answer = begin(box.querySelector("p")!);
      await Promise.resolve();
      answer();
      await Promise.resolve();
      expect(words(box)).toBe("There are 204 rows");
      show(<p>There are {19} rows</p>);
      expect(box.innerHTML).toBe("<p>There are 19 rows</p>");
    });

    it("and the number changes while it is", async () => {
      const page = (n: number) => (
        <p>
          <span>All rows:</span> <span>{n} of them</span>
        </p>
      );
      const { box, show } = open();
      show(page(204));
      const answers = [...box.querySelectorAll("span")].map(begin);
      await Promise.resolve();
      show(page(19));
      for (const answer of answers) {
        answer();
        await Promise.resolve();
      }
      expect(box.textContent).toBe("All rows: 19 of them");
    });
  });

  it("may mark a word, and nobody looks at its sentence again while it works elsewhere", async () => {
    const page = (n: number) => (
      <>
        <p>There are {n} rows</p>
        <p>And nothing else</p>
      </>
    );
    const { box, show } = open();
    show(page(204));
    show(page(19));
    await Promise.resolve();
    const [first, second] = Array.from(box.querySelectorAll("p"));
    const read = vi.fn(() => "There are 19 rows");
    Object.defineProperty(first, "textContent", { get: read });
    const rows = textsIn(first).find((text) => text.data === " rows")!;
    const around = document.createElement("mark");
    put(first, around, rows);
    take(rows);
    put(around, rows, null);
    await Promise.resolve();
    expect(read).toHaveBeenCalledTimes(1);
    write(textsIn(second)[0], "AND NOTHING ELSE");
    await Promise.resolve();
    expect(read).toHaveBeenCalledTimes(1);
  });

  it("may mark words again as soon as they change, and that stays", async () => {
    const page = (n: number) => <p>There are {n} rows</p>;
    const { box, show } = open();
    show(page(204));
    await Promise.resolve();
    let times = 0;
    const tool = new MutationObserver(() => {
      const rows = textsIn(box).find((text) => text.data === " rows")!;
      if (rows.parentElement!.localName === "mark") return;
      times++;
      const around = document.createElement("mark");
      put(rows.parentNode!, around, rows);
      take(rows);
      put(around, rows, null);
    });
    tool.observe(box, { childList: true, characterData: true, subtree: true });
    for (const n of [19, 20, 21]) {
      show(page(n));
      await vi.waitFor(() => expect(box.innerHTML).toBe(`<p>There are ${n}<mark> rows</mark></p>`));
    }
    tool.disconnect();
    expect(times).toBe(3);
  });

  it.each([
    [
      "a text of ours",
      (sentence: Element) => {
        for (const text of textsIn(sentence)) {
          const its = document.createElement("span");
          its.append(inOtherWords(text.data));
          put(sentence, its, text);
          write(text, "");
        }
      },
    ],
    [
      "an element of ours",
      (sentence: Element) => {
        const its = inOtherWords(sentence.textContent!);
        write(sentence, "", "textContent");
        put(sentence, document.createTextNode(its), null);
      },
    ],
  ])("may leave nothing in %s, and show its own words", async (_what, translateAll) => {
    const page = (n: number) => (
      <Suspense>
        <p>There are {n} rows</p>
      </Suspense>
    );
    const { box, show } = open();
    show(page(204));
    translateAll(box.querySelector("p")!);
    await Promise.resolve();
    expect(words(box)).toBe("There are 204 rows");
    show(page(19));
    expect(box.textContent).toBe("There are 19 rows");
  });

  it.each([
    ["in a text of ours", (ours: Node) => write(ours, "19")],
    [
      "in one of its own",
      (ours: Node) => {
        put(ours.parentNode!, document.createTextNode("19"), ours);
        take(ours);
      },
    ],
  ])("may say already what we are to say next, %s", async (_where, say) => {
    const page = (n: number, what: string) => (
      <p>
        There are <b>{n}</b> {what}
      </p>
    );
    const { box, show } = open();
    show(page(204, "rows"));
    say(box.querySelector("b")!.firstChild!);
    await Promise.resolve();
    show(page(19, "rows"));
    show(page(19, "lines"));
    expect(box.textContent).toBe("There are 19 lines");
  });
});

describe.each([false, true])("what a tool may do long after a change, or late (from within: %s)", (isWithin) => {
  let later = 0;
  const pass = (ms: number) => (later += ms);
  beforeEach(() => {
    within = isWithin;
    later = 0;
    const now = performance.now.bind(performance);
    vi.spyOn(performance, "now").mockImplementation(() => now() + later);
  });
  const heard = () => new Promise((done) => setTimeout(done));
  const page = (n: number) => <p>There are {n} rows</p>;
  const all = (box: Node) => box.textContent!.replace(/[«»]/g, "");

  it.each([
    ["a text among others", page, "There are 19 rows"],
    ["the only text of its box", (n: number) => <p>There are <b>{n}</b> rows</p>, "There are 19 rows"],
  ])("answer with the old number, which nobody translates: %s", async (_, draw, right) => {
    const { box, show } = open();
    show(draw(7));
    show(draw(204));
    const asked = textsIn(box).map((text) => [text, text.data] as const);
    show(draw(19));
    await heard();
    for (const [text, was] of asked) write(text, /^\d+$/.test(was) ? was : `«${was}»`);
    await heard();
    expect(box.textContent).toBe(right);
  });

  it("write the words of whole elements, of which one stays the same", async () => {
    const list = (n: number) => <p><span>All rows:</span> <b>{n}</b></p>;
    const { box, show } = open();
    show(list(204));
    pass(40_000);
    let rounds = 0;
    const fill = () => {
      if (rounds++ > 50) return;
      tool.disconnect();
      for (const one of box.querySelectorAll("span, b"))
        write(one, one.textContent!.replace("rows", "lines"), "textContent");
      tool.observe(box, { childList: true, characterData: true, subtree: true });
    };
    const tool = new MutationObserver(fill);
    fill();
    await heard();
    expect(box.textContent).toBe("All lines: 204");
    show(list(19));
    await heard();
    tool.disconnect();
    expect(box.textContent).toBe("All lines: 19");
    expect(rounds).toBeLessThan(10);
  });

  it("write … until the words are there, in a box that holds only a number", async () => {
    const { box, show } = open();
    show(<p>There are <b>{204}</b> rows</p>);
    pass(40_000);
    const wrote = new WeakMap<Text, string>();
    const say = (text: Text, what: string) => {
      wrote.set(text, what);
      write(text, what);
    };
    let rounds = 0;
    const go = async () => {
      const fresh = textsIn(box).filter((text) => wrote.get(text) !== text.data);
      if (!fresh.length || rounds++ > 50) return;
      const was = fresh.map((text) => text.data);
      fresh.forEach((text) => say(text, "…"));
      await heard();
      fresh.forEach((text, i) => say(text, /[a-z]/.test(was[i]) ? `«${was[i]}»` : was[i]));
    };
    const tool = new MutationObserver(() => void go());
    tool.observe(box, { childList: true, characterData: true, subtree: true });
    await go();
    for (let i = 0; i < 100; i++) await heard();
    tool.disconnect();
    expect(all(box)).toBe("There are 204 rows");
    expect(rounds).toBeLessThan(5);
  });

  it("give back the first words of texts that have changed since", async () => {
    const { box, show } = open();
    show(page(204));
    const said = new Map<Text, string>();
    const wrote = new Map<Text, string>();
    const go = () => {
      for (const text of textsIn(box).filter((one) => wrote.get(one) !== one.data)) {
        said.set(text, text.data);
        const its = /[a-z]/.test(text.data) ? `«${text.data}»` : text.data;
        wrote.set(text, its);
        write(text, its);
      }
    };
    const tool = new MutationObserver(go);
    tool.observe(box, { childList: true, characterData: true, subtree: true });
    go();
    await heard();
    show(page(19));
    for (let i = 0; i < 5; i++) await heard();
    expect(all(box)).toBe("There are 19 rows");
    tool.disconnect();
    said.forEach((was, text) => write(text, was));
    await heard();
    expect(box.textContent).toBe("There are 19 rows");
  });

  it("put the first nodes back, of which one has changed since", async () => {
    const { box, show } = open();
    show(page(204));
    pass(40_000);
    const p = box.firstChild!;
    const first = Array.from(p.childNodes);
    const its = document.createElement("span");
    its.append("«There are 204 rows»");
    first.forEach(take);
    put(p, its, null);
    await heard();
    pass(40_000);
    show(page(19));
    await heard();
    pass(40_000);
    Array.from(p.childNodes).forEach(take);
    first.forEach((node) => put(p, node, null));
    await heard();
    expect(box.textContent).toBe("There are 19 rows");
    show(page(20));
    expect(box.textContent).toBe("There are 20 rows");
  });

  it("empty a box that held a text, then nothing, then an element", async () => {
    const { box, show } = open();
    show(<p>Loading</p>);
    show(<p>{null}</p>);
    show(<p><b>{204} rows</b></p>);
    await heard();
    pass(40_000);
    write(box.firstChild!, "", "textContent");
    put(box.firstChild!, document.createTextNode("«204 rows»"), null);
    await heard();
    expect(box.textContent).toBe("«204 rows»");
    show(<p><b>{19} rows</b></p>);
    expect(box.textContent).toBe("19 rows");
  });

  it("take somebody's note out and put it in again", async () => {
    const { box, show } = open();
    show(page(204));
    const p = box.firstChild!;
    const note = document.createElement("span");
    note.append("a note");
    put(p, note, null);
    await heard();
    pass(40_000);
    const parts = Array.from(p.childNodes);
    parts.forEach(take);
    parts.forEach((node) => put(p, node, null));
    write(textsIn(p)[0], "THERE ARE ");
    await heard();
    show(page(19));
    expect(box.textContent).toBe("There are 19 rowsa note");
  });

  it("put a mark in one of our elements around it", async () => {
    const link = (n: number) => <p>See <a href="#x">{`${n} rows`}</a> here</p>;
    const { box, show } = open();
    show(link(204));
    await heard();
    pass(40_000);
    const p = box.firstChild!;
    const a = box.querySelector("a")!;
    const text = a.firstChild!;
    const mark = document.createElement("mark");
    put(a, mark, text);
    take(text);
    put(mark, text, null);
    await heard();
    const next = a.nextSibling;
    take(a);
    take(text);
    take(mark);
    put(a, text, null);
    put(p, mark, next);
    put(mark, a, null);
    await heard();
    show(link(19));
    expect(box.innerHTML).toBe('<p>See <a href="#x">19 rows</a> here</p>');
  });

  it("let words and elements change places, and back", async () => {
    const nested = (n: number) => <p>All <b><i>{`${n} rows`}</i></b> here</p>;
    const { box, show } = open();
    show(nested(204));
    await heard();
    pass(40_000);
    const p = box.firstChild!;
    const [b, i] = ["b", "i"].map((name) => box.querySelector(name)!);
    const text = i.firstChild!;
    take(text);
    take(i);
    put(p, i, b);
    take(b);
    put(i, b, null);
    put(b, text, null);
    await heard();
    expect(box.innerHTML).toBe("<p>All <i><b>204 rows</b></i> here</p>");
    take(b);
    take(text);
    put(p, b, i);
    take(i);
    put(b, i, null);
    put(i, text, null);
    await heard();
    show(nested(19));
    expect(box.innerHTML).toBe("<p>All <b><i>19 rows</i></b> here</p>");
  });

  it("change two texts for each other", async () => {
    const two = (n: number) => <p>There are <b>{`${n} rows`}</b> here</p>;
    const { box, show } = open();
    show(two(204));
    await heard();
    pass(40_000);
    const b = box.querySelector("b")!;
    const [rows, here] = [b.firstChild!, b.nextSibling!];
    take(rows);
    put(b.parentNode!, rows, null);
    take(here);
    put(b, here, null);
    await heard();
    for (const n of [19, 20]) {
      show(two(n));
      expect(box.innerHTML).toBe(`<p>There are <b>${n} rows</b> here</p>`);
    }
  });

  it("move an element into a box of its own, without the texts that were in it", async () => {
    const two = (n: number) => <p>There are <b>{n} rows</b> here</p>;
    const { box, show } = open();
    show(two(204));
    await heard();
    pass(40_000);
    const b = box.querySelector("b")!;
    const its = document.createElement("span");
    put(b.parentNode!, its, b);
    await heard();
    const first = Array.from(b.childNodes);
    put(b, document.createTextNode("«204 rows»"), first[0]);
    first.forEach(take);
    take(b);
    put(its, b, null);
    await heard();
    for (const n of [19, 20]) {
      show(two(n));
      expect(box.innerHTML).toBe(`<p>There are <b>${n} rows</b> here</p>`);
    }
  });

  it("take a translated sentence out of the page while it changes", async () => {
    const { box, show } = open();
    show(<div>{page(204)}</div>);
    await heard();
    pass(40_000);
    const p = box.querySelector("p")!;
    for (const text of textsIn(p)) {
      const its = document.createElement("font");
      its.append(inOtherWords(text.data));
      put(p, its, text);
      take(text);
    }
    await heard();
    const home = p.parentNode!;
    take(p);
    await heard();
    show(<div>{page(19)}</div>);
    await heard();
    put(home, p, null);
    await heard();
    expect(all(box)).toBe("There are 19 rows");
    show(<div>{page(20)}</div>);
    expect(box.textContent).toBe("There are 20 rows");
  });

  it("take a line out, let the app draw, and put it back at once", async () => {
    const line = (n: number, more: string) => <div><p>There are {n} rows {more}</p></div>;
    const { box, show } = open();
    show(line(204, "a"));
    show(line(19, "a"));
    await heard();
    const p = box.querySelector("p")!;
    const home = p.parentNode!;
    take(p);
    show(line(20, "a"));
    put(home, p, null);
    await heard();
    expect(box.textContent).toBe("There are 20 rows a");
    show(line(20, "b"));
    expect(box.textContent).toBe("There are 20 rows b");
  });
});

describe("a page that React has begun to draw anew, and has not", () => {
  it("is still the reader's, and a translator's", async () => {
    const Later = () => {
      throw new Promise(() => {});
    };
    const Line = ({ n }: { n: number }) => (
      <Suspense>
        <div>{n < 9 && <p>There are {n} of them</p>}</div>
        {n === 9 && <Later />}
      </Suspense>
    );
    const { box, show } = open();
    show(<Line n={1} />);
    act(() => startTransition(() => show(<Line n={9} />)));
    expect(box.innerHTML).toBe("<div><p>There are 1 of them</p></div>");
    within = true; // it works with the same calls as React, which had meant to take the line away
    await translate(chrome(false), box);
    show(<Line n={2} />);
    expect(box.innerHTML).toBe("<div><p>There are 2 of them</p></div>");
  });
});

describe("the app", () => {
  it("outlives a translation on every page", () => {
    expect(main).toContain("outliveTranslation(container);");
  });

  it.each(["appendChild", "insertBefore", "removeChild", "textContent", "nodeValue"])(
    "starts without this where somebody has locked %s",
    (name) => {
      const all = Object.getOwnPropertyDescriptors(Node.prototype) as PropertyDescriptorMap;
      const lock = "value" in all[name] ? { writable: false } : { configurable: false };
      const page = Object.defineProperties({}, { ...all, [name]: { ...all[name], ...lock } });
      const before = Object.getOwnPropertyDescriptors(page);
      vi.stubGlobal("Node", { prototype: page });
      try {
        outliveTranslation(document.createElement("div"));
      } finally {
        vi.unstubAllGlobals();
      }
      expect(Object.getOwnPropertyDescriptors(page)).toEqual(before);
    },
  );

  it("does not write into a page in a way that is not known here", () => {
    const views = import.meta.glob<string>(["../**/*.tsx", "!./**"], {
      query: "?raw",
      import: "default",
      eager: true,
    });
    expect(Object.keys(views)).toContain("../App.tsx");
    expect(Object.keys(views).filter((name) => /innerHTML/i.test(views[name]))).toEqual([]);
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
