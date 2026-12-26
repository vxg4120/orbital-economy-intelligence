import { useLayoutEffect, useRef, type ReactNode } from "react";
import { useLocation } from "react-router-dom";
import { keepPlaceIn, placeIn } from "../hooks/useRouteScroll";

type Props = {
  /** What it lists. Another search, or another page, is another list, which begins at its first row. */
  of: string;
  className?: string;
  children: ReactNode;
};

/** A list that scrolls in a box of its own (.results). As the window's place does, the place in it
    belongs to the history entry: the way back from the fortieth row leads to the fortieth row. */
export const ScrollList = (list: Props) => <Box key={list.of} {...list} />;

function Box({ of, className = "results", children }: Props) {
  const entry = useLocation();
  const box = useRef<HTMLUListElement>(null);
  useLayoutEffect(() => {
    // an entry that is new takes the list as it stands: a hit that is picked opens beside it
    box.current!.scrollTop = placeIn(entry, of) ?? box.current!.scrollTop;
    keepPlaceIn(entry, of, box.current!.scrollTop);
  }, [entry, of]);
  return (
    <ul ref={box} className={className} onScroll={(e) => keepPlaceIn(entry, of, e.currentTarget.scrollTop)}>
      {children}
    </ul>
  );
}
