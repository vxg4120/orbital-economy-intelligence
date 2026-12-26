/* Browsers translate pages, and React does not expect it. Chrome's translator takes each text out of
   the page and puts an element of its own there, Safari's puts another text there, and Firefox's makes
   one text of several. React goes on working with the texts that it made. One that changed was not on
   the screen any more, so a translated "204 rows" stayed when a filter left 19; and what came or went
   beside such a text threw an error that took the whole page down.

   So what a translator does to a sentence is noted, and undone just before React changes something in
   that sentence. What React shows is right then, and the translator translates it again. */

/** This soon after a change of a sentence, its first translation may still be one of what was there
    before: nobody can see when the translator has read it, and Chrome's does not look again. */
const LATE_MS = 30_000;

/** What stands inside a sentence. Everything else begins and ends one. */
const INLINE = /^(A|ABBR|B|BIG|CITE|DFN|EM|FONT|I|LABEL|Q|S|SMALL|SPAN|STRONG|SUB|SUP|TT|U|VAR)$/;

/** A part of React's own account of a page. There can be two of one thing: what is, and what is to be. */
type Fiber = {
  tag: number;
  type: unknown;
  return: Fiber | null;
  alternate: Fiber | null;
  flags: number;
  deletions: Fiber[] | null;
  memoizedProps: { children?: unknown } | string | null;
};
const PLACEMENT = 2;
const UPDATE = 4;
const CONTENT_RESET = 32;
const PORTAL = 4;
/** What <Suspense> puts around all that stands in it. */
const OFFSCREEN = 22;

/** From here on `root` lives with a translator. React changes a page in the five ways that are replaced
    here, and nothing else in the app changes what is in `root`: all other changes are somebody else's.
    (React has a sixth way, `dangerouslySetInnerHTML`. The app does without it.) */
export function outliveTranslation(root: Node): void {
  const page = Node.prototype;
  const five = ["appendChild", "insertBefore", "removeChild", "textContent", "nodeValue"];
  // Has somebody locked one of them? The app has to start all the same, and does without this.
  const isOpen = (own?: PropertyDescriptor) => own?.configurable && own.writable !== false;
  if (!five.every((name) => isOpen(Object.getOwnPropertyDescriptor(page, name)))) return;
  const { appendChild, insertBefore, removeChild } = page;
  const textContent = Object.getOwnPropertyDescriptor(page, "textContent")!;
  const nodeValue = Object.getOwnPropertyDescriptor(page, "nodeValue")!;

  /** React's account of a node, if React has made it, or is to fill it. */
  const accountOf = (node: Node) =>
    Object.entries(node).find(([key]) => /^__react(Fiber|Container)/.test(key))?.[1] as Fiber | undefined;
  /* Tools that are part of the page make the same calls as React: Hypothesis does, and so does Google's
     translator in a page that Google serves. But React does nothing that does not stand in its account. */

  /** Is it React that puts a node somewhere in the page, or takes it out? It flags the one and lists the
      other: the node, or a component around it. An element goes with all that is in it, but for what a
      portal has put elsewhere. */
  const isReactAt = (node: Node) => {
    let isElsewhere = false;
    for (let own: Fiber | null | undefined = accountOf(node); own; own = own.return) {
      const both = [own, own.alternate];
      if (both.some((one) => one && one.flags & PLACEMENT)) return true;
      const above = [own.return, own.return?.alternate];
      if (both.some((one) => one && above.some((box) => box?.deletions?.includes(one)))) return true;
      isElsewhere ||= own.return?.tag === PORTAL;
      if (typeof own.return?.type === "string" && !isElsewhere) return false;
    }
    return false;
  };
  /** Is it React that writes this into a node? It writes what its account says, or empties the node. */
  const isReactIn = (node: Node | null, text: string | null) => {
    const own = node && accountOf(node);
    return [own, own?.alternate].some((one) => {
      if (!one) return false;
      const says = typeof one.memoizedProps === "string" ? one.memoizedProps : one.memoizedProps?.children;
      if (text === "") return says === "" || isEmptied(one);
      // the account goes on saying what React has written, and its other half what was there before
      return typeof says !== "object" && text === String(says) && (!!(one.flags & UPDATE) || isHidden(one));
    });
  };
  /** React has written what its account said: who writes that again is somebody else. */
  const isWritten = (node: Node | null) => {
    const own = node && accountOf(node);
    for (const one of [own, own?.alternate]) if (one) one.flags &= ~(UPDATE | CONTENT_RESET);
  };
  /** React empties the box of the app before the app comes, an element for what comes into it next, and a
      text to hide it for a while: one that stands in <Suspense> itself, and in no element there. */
  const isEmptied = (own: Fiber) => {
    return !own.return || !!(own.flags & CONTENT_RESET) || isHidden(own);
  };
  const isHidden = (own: Fiber) => {
    let up = typeof own.memoizedProps === "string" ? own.return : null;
    while (up && up.tag !== OFFSCREEN && typeof up.type !== "string") up = up.return;
    return up?.tag === OFFSCREEN;
  };

  /** What others have put into the page. */
  const theirs = new WeakSet<Node>();
  /** What of it came without a word. Some translators first show that they are at work: the translation
      comes into that later, and only then do they take ours away. */
  const signs = new WeakSet<Node>();
  /** Where something belongs that others have taken out. */
  const boxes = new WeakMap<Node, Node>();
  const boxOf = (node: Node) => boxes.get(node) ?? node.parentNode;
  /** The box that holds the whole sentence. None for what is in something of theirs. */
  const sentenceOf = (box: Node): Node | null => {
    if (theirs.has(box)) return null;
    const outer = INLINE.test(box.nodeName) && boxOf(box);
    return outer ? sentenceOf(outer) : box;
  };
  /** What others have done to a sentence, in this order. */
  const notes = new WeakMap<Node, MutationRecord[]>();
  /** When React has last changed something in a sentence, and what it says since: until its next
      translation. */
  const changed = new WeakMap<Node, { at: number; says?: string | null }>();
  /** Those of them whose words nobody has read yet. That is done once, when React is through: it changes
      a long list row by row, and all of it can be one sentence. */
  const unread = new Set<Node>();
  const read = () => {
    heard(observer.takeRecords()); // what a translator has done by now is not what React says
    for (const sentence of unread) {
      const last = changed.get(sentence);
      if (last) last.says = sentence.textContent;
    }
    unread.clear();
  };
  /** The text in the page that stands for one of React's, and the other way around. */
  const standIns = new WeakMap<Node, Node>();
  const originals = new WeakMap<Node, Node>();
  const inPage = (node: Node) => standIns.get(originals.get(node) ?? node) ?? node;

  /** A sentence as React knows it, but of new texts. Chrome's translator does not touch a text twice,
      and what it has asked about the old ones comes to nothing. */
  const restore = (sentence: Node) => {
    const undone = notes.get(sentence)?.reverse();
    if (!undone) return;
    notes.delete(sentence);
    suspects.delete(sentence);
    const isGone = (node: Node) => theirs.has(node) && !sentence.contains(node);
    // what others had put there and taken away again before
    const gone = undone.flatMap(({ removedNodes }) => Array.from(removedNodes).filter(isGone));
    for (const { type, target, oldValue, addedNodes, removedNodes, nextSibling } of undone) {
      if (type === "characterData") nodeValue.set!.call(target, oldValue);
      addedNodes.forEach((node) => node.parentNode === target && removeChild.call(target, node));
      const next = nextSibling?.parentNode === target ? nextSibling : null;
      // what of theirs is around ours now was in it before
      removedNodes.forEach((node) => node.contains(target) || insertBefore.call(target, node, next));
    }
    for (const node of gone) if (node.parentNode) removeChild.call(node.parentNode, node);
    renew(sentence);
  };
  const renew = (box: Node) => {
    for (const node of Array.from(box.childNodes)) {
      if (signs.has(node)) removeChild.call(box, node);
      if (theirs.has(node)) continue;
      if (INLINE.test(node.nodeName)) renew(node);
      if (node.nodeType !== 3) continue;
      const original = originals.get(node) ?? node;
      const standIn = node.cloneNode();
      standIns.set(original, standIn);
      originals.set(standIn, original);
      insertBefore.call(box, standIn, node);
      removeChild.call(box, node);
    }
  };

  const hasWords = (node: Node) => /\S/.test(textContent.get!.call(node));
  const hasOurs = (nodes: NodeList) => Array.from(nodes).some((node) => !theirs.has(node));
  /** Without what has changed nothing: some scripts write every text back, changed or not. */
  const real = (records: MutationRecord[]) => {
    const later = new Map<Node, string | null>();
    const isReal = ({ type, target, oldValue }: MutationRecord) => {
      if (type !== "characterData") return true;
      const became = later.has(target) ? later.get(target) : nodeValue.get!.call(target);
      later.set(target, oldValue);
      return became !== oldValue;
    };
    return records.reverse().filter(isReal).reverse();
  };
  const note = (all: MutationRecord[]) => {
    const records = real(all);
    if (!records.length) return;
    // First of all whose is what, and where ours belongs: a text can be cut and then taken out in one go,
    // and only the later record says where that was.
    for (const { target, addedNodes, removedNodes } of records) {
      if (accountOf(target)) removedNodes.forEach((node) => boxes.has(node) || boxes.set(node, target));
      addedNodes.forEach((node) => {
        if (boxes.has(node) || accountOf(node)) return;
        theirs.add(node);
        if (!hasWords(node)) signs.add(node);
      });
    }
    const news = new Map<Node, MutationRecord[]>();
    for (const did of records) {
      if (did.type === "characterData" && theirs.has(did.target)) continue;
      const box = did.type === "childList" ? did.target : boxOf(did.target);
      const sentence = box && sentenceOf(box);
      if (!sentence) continue;
      const more = news.get(sentence);
      if (more) more.push(did);
      else news.set(sentence, [did]);
    }
    for (const [sentence, more] of news) {
      const known = notes.get(sentence);
      if (known) known.push(...more);
      // some extensions only add something of their own: that is in nobody's way
      else if (more.some((did) => did.type === "characterData" || hasOurs(did.removedNodes))) notes.set(sentence, more);
      else continue;
      suspects.add(sentence);
    }
  };
  /** Sentences in which others have just worked. Soon after a change of React's, what they have put there may
      be a translation of what was there before. */
  const suspects = new Set<Node>();
  /** That is undone once everybody is through. A translator that is part of the page may have to write a
      name, which stays as it is, in the middle of a sentence. */
  const heard = (records: MutationRecord[]) => {
    note(records);
    for (const sentence of suspects) {
      const last = changed.get(sentence);
      // who has only marked some of the words has not translated them
      if (!last || last.at < performance.now() - LATE_MS || last.says === sentence.textContent) continue;
      changed.delete(sentence);
      restore(sentence);
    }
    suspects.clear();
    observer.takeRecords();
  };
  const observer = new MutationObserver(heard);
  observer.observe(root, { childList: true, characterData: true, characterDataOldValue: true, subtree: true });

  /** Does a text say this already, and nobody else has had a hand in it? Then it is not React that writes
      it, but one of those scripts. */
  const isOldNews = (node: Node, text: string | null) => {
    if (text !== nodeValue.get!.call(node) || theirs.has(node)) return false;
    const box = boxOf(node);
    const sentence = box && sentenceOf(box);
    return !(sentence && notes.get(sentence)?.some(({ target }) => target === node));
  };

  /** React changes something in `box`: `change` does it once the sentence is as React knows it. */
  const byReact = (box: Node | null, change: () => void) => {
    if (!unread.size) queueMicrotask(read); // before anybody else hears of the change
    note(observer.takeRecords());
    const sentence = box && sentenceOf(box);
    if (sentence) restore(sentence);
    change();
    // what is not in the page yet, nobody has seen
    if (!sentence?.isConnected) return void observer.takeRecords();
    changed.set(sentence, { at: performance.now() });
    unread.add(sentence);
    observer.takeRecords();
  };
  page.appendChild = function <T extends Node>(this: Node, node: T): T {
    if (!isReactAt(node)) return appendChild.call(this, node) as T;
    byReact(this, () => appendChild.call(this, inPage(node)));
    return node;
  };
  page.insertBefore = function <T extends Node>(this: Node, node: T, before: Node | null): T {
    if (!isReactAt(node) && (!before || before.parentNode === this))
      return insertBefore.call(this, node, before) as T;
    byReact(this, () => {
      const next = before && inPage(before);
      insertBefore.call(this, inPage(node), next?.parentNode === this ? next : null);
    });
    return node;
  };
  page.removeChild = function <T extends Node>(this: Node, node: T): T {
    if (!isReactAt(node) && node.parentNode === this) return removeChild.call(this, node) as T;
    byReact(this, () => inPage(node).parentNode === this && removeChild.call(this, inPage(node)));
    return node;
  };
  Object.defineProperty(page, "textContent", {
    ...textContent,
    set(this: Node, text: string | null) {
      const only = this.firstChild;
      const isText = (node: Node | null) => node?.nodeType === 3;
      // into a lone text React writes itself: these words are somebody else's, the same or not
      if (isText(this) || (text && isText(only) && only === this.lastChild) || !isReactIn(this, text))
        return void textContent.set!.call(this, text);
      isWritten(this);
      byReact(this, () => textContent.set!.call(this, text));
    },
  });
  Object.defineProperty(page, "nodeValue", {
    ...nodeValue,
    set(this: Node, text: string | null) {
      // the only text of an element has no account of its own: it is the element that is to say this
      const into = isReactIn(this, text) ? this : this.parentNode;
      if (!isReactIn(into, text)) return void nodeValue.set!.call(this, text);
      note(observer.takeRecords()); // it may have been taken out just now
      if (isOldNews(inPage(this), text)) return void nodeValue.set!.call(inPage(this), text);
      isWritten(into);
      if (into === this)
        return byReact(boxOf(inPage(this)), () => {
          nodeValue.set!.call(inPage(this), text);
          // some translators keep the first text, and put it back when their reader asks for it
          if (inPage(this) !== this) nodeValue.set!.call(this, text);
        });
      byReact(into, () => {
        // unless what React has seen in there was somebody else's
        if (this.parentNode === into && !theirs.has(this)) nodeValue.set!.call(this, text);
        else textContent.set!.call(into, text);
      });
    },
  });
}
