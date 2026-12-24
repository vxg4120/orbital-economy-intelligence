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

/** From here on `root` lives with a translator. React changes a page in the five ways that are replaced
    here, and nothing else in the app changes what is in `root`: all other changes are somebody else's. */
export function outliveTranslation(root: Node): void {
  const page = Node.prototype;
  const { appendChild, insertBefore, removeChild } = page;
  const textContent = Object.getOwnPropertyDescriptor(page, "textContent")!;
  const nodeValue = Object.getOwnPropertyDescriptor(page, "nodeValue")!;

  /** What others have put into the page. */
  const theirs = new WeakSet<Node>();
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
  /** When React has last changed something in a sentence, until its next translation. */
  const changed = new WeakMap<Node, number>();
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
    for (const { type, target, oldValue, addedNodes, removedNodes, nextSibling } of undone) {
      if (type === "characterData") nodeValue.set!.call(target, oldValue);
      addedNodes.forEach((node) => node.parentNode === target && removeChild.call(target, node));
      const next = nextSibling?.parentNode === target ? nextSibling : null;
      removedNodes.forEach((node) => insertBefore.call(target, node, next));
    }
    // what others had put there and taken away again before
    for (const { removedNodes } of undone)
      removedNodes.forEach((node) => theirs.has(node) && node.parentNode && removeChild.call(node.parentNode, node));
    renew(sentence);
  };
  const renew = (box: Node) => {
    for (const node of Array.from(box.childNodes)) {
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

  const hasOurs = (nodes: NodeList) => Array.from(nodes).some((node) => !theirs.has(node));
  const note = (records: MutationRecord[]) => {
    if (!records.length) return;
    const news = new Map<Node, MutationRecord[]>();
    for (const did of records) {
      const box = did.type === "childList" ? did.target : boxOf(did.target);
      const sentence = box && sentenceOf(box);
      if (!sentence) continue;
      did.removedNodes.forEach((node) => theirs.has(node) || boxes.set(node, box));
      did.addedNodes.forEach((node) => boxes.has(node) || theirs.add(node));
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
      if (!(changed.get(sentence)! > performance.now() - LATE_MS)) continue;
      changed.delete(sentence);
      restore(sentence);
    }
    observer.takeRecords();
  };
  const observer = new MutationObserver(note);
  observer.observe(root, { childList: true, characterData: true, characterDataOldValue: true, subtree: true });

  /** React changes something in `box`: `change` does it once the sentence is as React knows it. */
  const byReact = (box: Node | null, change: () => void) => {
    note(observer.takeRecords());
    const sentence = box && sentenceOf(box);
    // what is not in the page yet, nobody has seen
    if (!sentence?.isConnected) return change();
    restore(sentence);
    changed.set(sentence, performance.now());
    change();
    observer.takeRecords();
  };
  page.appendChild = function <T extends Node>(this: Node, node: T): T {
    byReact(this, () => appendChild.call(this, inPage(node)));
    return node;
  };
  page.insertBefore = function <T extends Node>(this: Node, node: T, before: Node | null): T {
    byReact(this, () => {
      const next = before && inPage(before);
      insertBefore.call(this, inPage(node), next?.parentNode === this ? next : null);
    });
    return node;
  };
  page.removeChild = function <T extends Node>(this: Node, node: T): T {
    byReact(this, () => inPage(node).parentNode === this && removeChild.call(this, inPage(node)));
    return node;
  };
  Object.defineProperty(page, "textContent", {
    ...textContent,
    set(this: Node, text: string | null) {
      byReact(this, () => textContent.set!.call(this, text));
    },
  });
  Object.defineProperty(page, "nodeValue", {
    ...nodeValue,
    set(this: Node, text: string | null) {
      const box = boxOf(inPage(this));
      byReact(box, () => {
        // the only text in a box is React's to change, whoever has put it there
        if (box && theirs.has(this)) textContent.set!.call(box, text);
        else nodeValue.set!.call(inPage(this), text);
      });
    },
  });
}
