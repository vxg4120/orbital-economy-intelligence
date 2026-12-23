import { useEffect, useRef, useState } from "react";

/**
 * A search input over a query that lives in the address (useListParams: `list.q`, `list.search`).
 * What is typed is a draft. It is committed after a short pause, so nobody has to know to press
 * Enter, and at once by `commit()` for those who do.
 *
 *     const box = useSearchBox(list.q, list.search);
 *     <form onSubmit={(e) => { e.preventDefault(); box.commit(); }}>
 *       <input ref={box.ref} name="q" value={box.draft} onChange={(e) => box.setDraft(e.target.value)} />
 *
 * The name is for an Enter before the app is there (firstPaint.tsx): the browser itself then opens
 * the page with ?q=, and the list reads it from there.
 *
 * When the address changes from outside (Back, a cleared filter) the box follows it, and a commit
 * that was still waiting is dropped.
 */
export function useSearchBox(q: string, search: (q: string) => void, pauseMs = 250) {
  const ref = useRef<HTMLInputElement>(null);
  const [draft, setDraft] = useState(q);
  // what the address holds as far as the box knows, so its own commit coming back is not taken for
  // a change from outside: letters typed in the meantime would be lost
  const committed = useRef(q);

  const send = (value: string) => {
    if (value === committed.current) return;
    committed.current = value;
    search(value);
  };
  // the timer outlives the render it was set in, and must call that moment's search
  const latest = useRef(send);
  latest.current = send;

  useEffect(() => {
    if (draft === committed.current) return;
    const timer = setTimeout(() => latest.current(draft), pauseMs);
    return () => clearTimeout(timer);
  }, [draft, pauseMs]);

  useEffect(() => {
    if (q === committed.current) return;
    committed.current = q;
    setDraft(q);
  }, [q]);

  return {
    ref,
    draft,
    setDraft,
    commit: () => send(draft),
    /** Empty the box. The button that does it often goes with the search it clears, so the box
        takes the focus and it does not fall to the body. */
    clear: () => {
      setDraft("");
      send("");
      ref.current?.focus();
    },
  };
}
